"""阶段 3 Task 6 测试：``bubble/paper.py`` 可选风控接入 + 部分卖出。

覆盖三块：

1. 可选字段与兼容：``BookConfig.risk`` / ``book.json["risk"]`` 快照、
   ``PaperState`` 三个可选风控字段 / ``state.json`` 仅在启用时写出、旧账本
   9 键 state 与旧 CSV 表头/旧事件字段不变、init 的 ``risk_config`` 与 CLI 的
   ``--risk-config``（只出现在 ``init``，不新增子命令）。
2. ``step_paper_day`` 风控语义：仅用截断到 t 的 index/breadth（含 total）；
   预热 ``insufficient`` 只禁买；``reduce``/``clear`` 目标与部分卖；固定
   reduce 目标、latch 仅在真的生成风控卖单（shares > target）时置位、
   空仓触发不置位、每日 latch 原规则；owner_spec 退出/止损/止盈优先级；
   **T 日收盘**部分卖、T+1、停牌/跌停 ``expired``、次日按风险态重新生成/重试、
   恢复 normal 后不再强制。阶段 4 起不再有次日开盘 pending；非空 pending 输入
   显式拒绝。
3. ``init_book``/``run_book``/CLI 集成：风控快照落盘且不被后续改配置影响、
   风控启用时沿用 stage 2 账本对账与 FIFO 晋级、错误事件硬失败、noop 字节不变。

全程离线：纯内存合成帧 + ``tmp_path`` + monkeypatch 的假 ``fetch_daily``；
不读写真实 ``data/paper`` / ``data/derived``，不联网。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest

import bubble.paper as paper_mod
from bubble.cost import DEFAULT_PARAMS, trade_cost
from bubble.paper import (
    EQUITY_COLUMNS,
    ORDER_COLUMNS,
    TRADE_COLUMNS,
    BookConfig,
    DayData,
    PaperState,
    _validate_state,
    init_book,
    load_book,
    load_state,
    run_book,
    status_book,
    step_paper_day,
    unhandled_error_events,
)
from bubble.paper import run as paper_cli_run
from bubble.promotion import PromotionConfig
from bubble.risk import (
    RISK_LEVELS,
    RiskConfig,
    RiskThresholds,
    load_risk_config,
    risk_config_from_dict,
    risk_config_to_dict,
    risk_reduce_target,
)
from bubble.scenario import ScenarioConfig
from bubble.signal import SignalSpec

# --------------------------------------------------------------- 公共常量

N_DAYS = 80
DATES = pd.bdate_range("2024-01-02", periods=N_DAYS)
TRIGGER_IDX = 65  # 第 65 行（0-based）为默认触发/恢复测试日
DAY0 = f"{DATES[0]:%Y-%m-%d}"

SPEC_PATH = "stages/risk-demo.signal.json"
OWNER_PATH = "stages/risk-owner.signal.json"

# 场景窗口 MA20 + K=2：指数单日 -3.2% 后仍站在 MA20 上方，A/B/C/D 可保持真
# （bull 日触发风控 → stage entry 仍全真 → latch 不会被当日解除规则清掉）。
SCENARIO = ScenarioConfig(
    index_ma_window=20,
    breadth_up_threshold=100,
    limit_down_threshold=50,
    false_reversal_lookback_days=2,
)
DEFAULT_STAGE_MAP: dict[str, str | None] = {
    "bull": SPEC_PATH,
    "oscillation": None,
    "bear": None,
    "insufficient": None,
}

# 与 config/risk_rules.json 当前默认值一致的显式快照；测试不依赖生产配置文件被
# Task 8 校准后的数值，保持行为断言稳定。
RISK_DICT: dict[str, Any] = {
    "reduce": {
        "ret_1d_max": -0.03,
        "ret_5d_max": -0.05,
        "drawdown_60d_max": -0.10,
        "limit_down_count_min": 200,
        "limit_down_ratio_min": 0.05,
        "vol_20d_ann_min": 0.35,
    },
    "clear": {
        "ret_1d_max": -0.05,
        "ret_5d_max": -0.08,
        "drawdown_60d_max": -0.15,
        "limit_down_count_min": 500,
        "limit_down_ratio_min": 0.10,
        "vol_20d_ann_min": 0.50,
    },
    "ma_window": 20,
    "warmup_days": 60,
    "recovery_days": 5,
    "reduce_fraction": 0.5,
    "index_code": "sh000001",
}
RISK_CFG: RiskConfig = risk_config_from_dict(RISK_DICT)

# 账本 run 集成时间轴（140 个工作日；前 130 天充当预热）
N_RUN_DAYS = 140
RUN_DATES = pd.bdate_range("2023-08-01", periods=N_RUN_DAYS)
FIRST_RUN_IDX = 130
RUN_SNAPSHOT = pd.Timestamp("2024-02-29")

LAX_SCENARIO_RUN: dict[str, Any] = {
    "index_ma_window": 20,
    "breadth_up_threshold": 100,
    "limit_down_threshold": 50,
    "false_reversal_lookback_days": 2,
}
LAX_PROMOTION_RUN: dict[str, Any] = {
    "min_trading_days": 0,
    "min_closed_trades": 0,
    "max_drawdown": 1.0,
    "min_annual_over_drawdown": 0.0,
    "min_total_return": 0.0,
}


def _ds(i: int) -> str:
    """直接 step 测试的第 i 个合成日（YYYY-MM-DD）。"""
    return f"{DATES[i]:%Y-%m-%d}"


def _rds(i: int) -> str:
    """账本 run 集成测试的第 i 个合成日（YYYY-MM-DD）。"""
    return f"{RUN_DATES[i]:%Y-%m-%d}"


# =============================================================== 直接 step 夹具


def _spec(**overrides: Any) -> SignalSpec:
    params: dict[str, Any] = {
        "name": "risk-demo",
        "formula": None,
        "entry_timing": "收盘",
        "signal_depends_on_close": True,
        "entry": ("close > ma(close, 2)",),
        "exit": ("close < ma(close, 2)",),
        "stop_loss": (),
        "take_profit_condition": "high >= 999999",
        "take_profit_price": None,
        "stop_loss_price": None,
        "unevaluated_rules": (),
        "notes": "",
    }
    params.update(overrides)
    return SignalSpec(**params)


def _specs(*, owner: SignalSpec | None = None) -> dict[str, SignalSpec]:
    """stage spec（entry 真、exit 假、无盘中止盈止损）与可选 owner spec。"""
    if owner is None:
        owner = _spec(name="risk-owner", exit=("close > 999999",))
    return {SPEC_PATH: _spec(), OWNER_PATH: owner}


def _book(
    *,
    risk: RiskConfig | None = RISK_CFG,
    scenario: ScenarioConfig | None = None,
    stage_map: dict[str, str | None] | None = None,
) -> BookConfig:
    return BookConfig(
        book_id="risk-demo-book",
        status="unvalidated",
        code="sh600000",
        index_code="sh000001",
        spec_path=SPEC_PATH,
        initial_capital=100_000.0,
        stage_map=dict(DEFAULT_STAGE_MAP if stage_map is None else stage_map),
        scenario_config=SCENARIO if scenario is None else scenario,
        promotion=PromotionConfig(),
        created_date=DAY0,
        risk=risk,
    )


def _stock(
    closes: list[float],
    *,
    opens: list[float] | None = None,
    volumes: list[float] | None = None,
) -> pd.DataFrame:
    """合成个股日线：默认 open=前收、high/low 由 open/close 推出、量恒正。"""
    closes = [float(c) for c in closes]
    n = len(closes)
    prev = [float("nan")] + closes[:-1]
    if opens is None:
        opens = [closes[0]] + closes[:-1]
    opens = [float(v) for v in opens]
    highs = [max(o, c) for o, c in zip(opens, closes)]
    lows = [min(o, c) for o, c in zip(opens, closes)]
    vols = [100_000.0] * n if volumes is None else [float(v) for v in volumes]
    return pd.DataFrame({
        "date": list(DATES[:n]),
        "open": opens,
        "high": highs,
        "low": lows,
        "close": closes,
        "volume": vols,
        "prev_close": prev,
    })


def _market(
    n: int = N_DAYS,
    *,
    closes: list[float] | None = None,
    downs: list[int] | None = None,
    ups: list[int] | None = None,
    total: int | list[int] = 5000,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """指数（MA20 上行）与广度帧；downs/ups/total 可逐日指定。"""
    if closes is None:
        closes = [3000.0 + 20.0 * i for i in range(n)]
    down_list = [5] * n if downs is None else [int(v) for v in downs]
    up_list = [2000] * n if ups is None else [int(v) for v in ups]
    total_list = (
        [int(total)] * n if isinstance(total, int) else [int(v) for v in total]
    )
    index = pd.DataFrame({
        "date": list(DATES[:n]),
        "market_close": [float(c) for c in closes],
    })
    breadth = pd.DataFrame({
        "date": list(DATES[:n]),
        "up_count": up_list,
        "limit_down_count": down_list,
        "total": total_list,
    })
    return index, breadth


def _bull_drop_closes(n: int = N_DAYS, trigger: int = TRIGGER_IDX) -> list[float]:
    """持续上行（MA20 上方）→ 第 trigger 日 -3.2%（仅触发 reduce）→ 逐日 +0.8%。

    已用 ``compute_risk_frame``/``evaluate_scenario_frame`` 核对：第 trigger 行
    raw=reduce（ret_1d）、recovery_ok=False、场景仍为 bull；trigger+1..+5 均
    raw=normal、recovery_ok=True、场景 bull；第 trigger+5 行 calm 满 5 → normal。
    """
    closes = [3000.0 + 20.0 * i for i in range(n)]
    closes[trigger] = closes[trigger - 1] * (1.0 - 0.032)
    for i in range(trigger + 1, n):
        closes[i] = closes[i - 1] * 1.008
    return closes


def _limit_pattern(n: int = N_DAYS, overrides: dict[int, int] | None = None) -> list[int]:
    downs = [5] * n
    for idx, value in (overrides or {}).items():
        downs[idx] = value
    return downs


def _rising_stock(n: int = N_DAYS) -> pd.DataFrame:
    return _stock([10.0 + 0.02 * i for i in range(n)])


def _step(
    book: BookConfig,
    state: PaperState,
    stock: pd.DataFrame,
    index: pd.DataFrame,
    breadth: pd.DataFrame,
    i: int,
    specs: dict[str, SignalSpec] | None = None,
    *,
    full: bool = False,
):
    if full:
        day = DayData(trade_date=DATES[i], stock=stock, index=index, breadth=breadth)
    else:
        day = DayData(
            trade_date=DATES[i],
            stock=stock.iloc[: i + 1].copy(),
            index=index.iloc[: i + 1].copy(),
            breadth=breadth.iloc[: i + 1].copy(),
        )
    return step_paper_day(book, state, day, _specs() if specs is None else specs)


def _events_of(out: Any, event_type: str) -> list[dict]:
    return [event for event in out.events if event["type"] == event_type]


def _flat(
    *,
    cash: float = 100_000.0,
    risk_level: str | None = "normal",
    risk_target_shares: int | None = None,
    risk_calm_days: int = 0,
    latch: bool = False,
    pending_order: dict | None = None,
) -> PaperState:
    return PaperState(
        cash=cash,
        shares=0,
        risk_level=risk_level,
        risk_target_shares=risk_target_shares,
        risk_calm_days=risk_calm_days,
        latch=latch,
        pending_order=pending_order,
    )


def _holding(
    shares: int = 1000,
    *,
    cash: float = 50_000.0,
    buy_date: str | None = None,
    owner_spec: str | None = OWNER_PATH,
    risk_level: str | None = "normal",
    risk_target_shares: int | None = None,
    risk_calm_days: int = 0,
    latch: bool = False,
    pending_order: dict | None = None,
) -> PaperState:
    return PaperState(
        cash=cash,
        shares=shares,
        buy_date=_ds(60) if buy_date is None else buy_date,
        owner_spec=owner_spec,
        pending_order=pending_order,
        risk_level=risk_level,
        risk_target_shares=risk_target_shares,
        risk_calm_days=risk_calm_days,
        latch=latch,
    )


def _sell_cost(price: float, shares: int) -> float:
    return float(
        trade_cost(
            {"side": "sell", "price": float(price), "shares": int(shares)},
            DEFAULT_PARAMS,
        )["total"]
    )


def _pending_sell(
    order_date: str,
    *,
    reason: str = "risk_reduce",
    shares: int | None = None,
    spec_path: str = OWNER_PATH,
) -> dict[str, Any]:
    order: dict[str, Any] = {
        "order_date": order_date,
        "side": "sell",
        "reason": reason,
        "spec_path": spec_path,
    }
    if shares is not None:
        order["shares"] = int(shares)
    return order


# =============================================================== 1. 可选字段 / 兼容


def test_bookconfig_risk_is_optional_and_type_validated() -> None:
    legacy = _book(risk=None)
    assert legacy.risk is None
    book = _book(risk=RISK_CFG)
    assert book.risk == RISK_CFG
    # 默认构造（不传 risk）也是 None：旧调用方完全兼容
    default = BookConfig(
        book_id="x",
        status="unvalidated",
        code="sh600000",
        index_code="sh000001",
        spec_path=SPEC_PATH,
        initial_capital=100_000.0,
        stage_map={"bull": None},
        scenario_config=SCENARIO,
        promotion=PromotionConfig(),
        created_date=DAY0,
    )
    assert default.risk is None
    for bad in ("bad", {"reduce": {}}, 123, []):
        with pytest.raises(ValueError, match="risk"):
            _book(risk=bad)  # type: ignore[arg-type]


def test_paperstate_risk_fields_defaults_and_validation() -> None:
    state = PaperState(cash=1000.0)
    assert state.risk_level is None
    assert state.risk_target_shares is None
    assert state.risk_calm_days == 0

    # 合法组合：None/normal/insufficient 无目标；reduce 可有目标（含 0）；
    # clear 目标必须为 0；calm 仅在 reduce/clear 可非零。
    _validate_state(PaperState(cash=1.0))
    _validate_state(PaperState(cash=1.0, risk_level="normal"))
    _validate_state(PaperState(cash=1.0, risk_level="insufficient"))
    _validate_state(PaperState(cash=1.0, risk_level="normal", risk_calm_days=0))
    _validate_state(
        PaperState(cash=1.0, risk_level="reduce", risk_target_shares=500, risk_calm_days=2)
    )
    _validate_state(
        PaperState(cash=1.0, risk_level="reduce", risk_target_shares=0, risk_calm_days=0)
    )
    _validate_state(
        PaperState(cash=1.0, risk_level="clear", risk_target_shares=0, risk_calm_days=4)
    )

    bad_states = [
        (PaperState(cash=1.0, risk_level="moon"), "risk_level"),
        (PaperState(cash=1.0, risk_level=1), "risk_level"),  # type: ignore[arg-type]
        (PaperState(cash=1.0, risk_level="normal", risk_target_shares=100), "risk_target_shares"),
        (PaperState(cash=1.0, risk_level="insufficient", risk_target_shares=0), "risk_target_shares"),
        (PaperState(cash=1.0, risk_level="normal", risk_calm_days=1), "risk_calm_days"),
        (PaperState(cash=1.0, risk_level="reduce"), "risk_target_shares"),
        (PaperState(cash=1.0, risk_level="clear"), "risk_target_shares"),
        (PaperState(cash=1.0, risk_level="clear", risk_target_shares=100), "risk_target_shares"),
        (PaperState(cash=1.0, risk_level="reduce", risk_target_shares=-100), "risk_target_shares"),
        (PaperState(cash=1.0, risk_level="reduce", risk_target_shares=100.0), "risk_target_shares"),  # type: ignore[arg-type]
        (PaperState(cash=1.0, risk_level="reduce", risk_target_shares=True), "risk_target_shares"),  # type: ignore[arg-type]
        (PaperState(cash=1.0, risk_level="reduce", risk_target_shares=100, risk_calm_days=-1), "risk_calm_days"),
        (PaperState(cash=1.0, risk_level="reduce", risk_target_shares=100, risk_calm_days=True), "risk_calm_days"),  # type: ignore[arg-type]
        (PaperState(cash=1.0, risk_target_shares=100), "risk_target_shares"),
        (PaperState(cash=1.0, risk_calm_days=1), "risk_calm_days"),
    ]
    for bad, pattern in bad_states:
        with pytest.raises(ValueError, match=pattern):
            _validate_state(bad)


# =============================================================== 2. 账本 IO / CLI 夹具


def _write_run_spec(path: Path) -> Path:
    payload = {
        "name": "risk-paper-demo",
        "entry_timing": "收盘",
        "signal_depends_on_close": True,
        "entry": ["close > ma(close, 2)"],
        "exit": ["close < ma(close, 2)"],
        "stop_loss": [],
        "take_profit": {"condition": "high >= 999999"},
        "unevaluated_rules": [],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _run_stock_frame(closes: list[float], volumes: list[float] | None = None) -> pd.DataFrame:
    """run 集成用个股帧（前复权直给）：open=close-0.05，量默认恒正。"""
    assert len(closes) == N_RUN_DAYS
    close = pd.Series([float(v) for v in closes], dtype="float64")
    open_ = close - 0.05
    high = pd.concat([open_, close], axis=1).max(axis=1) + 0.03
    low = pd.concat([open_, close], axis=1).min(axis=1) - 0.03
    prev_close = close.shift(1)
    prev_close.iloc[0] = close.iloc[0]
    return pd.DataFrame({
        "date": RUN_DATES,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": [1_000_000.0] * N_RUN_DAYS if volumes is None else [float(v) for v in volumes],
        "prev_close": prev_close,
        "source": "baostock",
        "snapshot_date": RUN_SNAPSHOT,
        "adjust_available": True,
        "is_st": False,
    })


def _run_index_frame(closes: list[float]) -> pd.DataFrame:
    assert len(closes) == N_RUN_DAYS
    close = pd.Series([float(v) for v in closes], dtype="float64")
    prev_close = close.shift(1)
    prev_close.iloc[0] = close.iloc[0]
    return pd.DataFrame({
        "date": RUN_DATES,
        "open": close,
        "high": close + 5.0,
        "low": close - 5.0,
        "close": close,
        "volume": 1_000_000.0,
        "prev_close": prev_close,
        "source": "baostock",
        "snapshot_date": RUN_SNAPSHOT,
        "adjust_available": True,
        "is_st": False,
    })


def _run_bull_drop_index_closes() -> list[float]:
    """账本 run 集成指数：上行 → 第 132 日 -3.2%（并叠加 250 跌停）→ +0.8%。"""
    closes = [3000.0 + 20.0 * i for i in range(N_RUN_DAYS)]
    closes[132] = closes[131] * (1.0 - 0.032)
    for i in range(133, N_RUN_DAYS):
        closes[i] = closes[i - 1] * 1.008
    return closes


def _setup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    index_closes: list[float] | None = None,
    downs: list[int] | None = None,
    stock_closes: list[float] | None = None,
    stock_volumes: list[float] | None = None,
    totals: list[int] | None = None,
    risk_dict: dict[str, Any] | None = None,
) -> SimpleNamespace:
    """建好临时配置/广度/风控规则文件，并注入假 ``fetch_daily``。"""
    spec_file = _write_run_spec(tmp_path / "demo.signal.json")
    cfg = tmp_path / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "state_machine.json").write_text(
        json.dumps(
            {
                "bull": str(spec_file),
                "oscillation": None,
                "bear": None,
                "insufficient": None,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (cfg / "scenario_rules.json").write_text(
        json.dumps(LAX_SCENARIO_RUN), encoding="utf-8"
    )
    (cfg / "promotion.json").write_text(
        json.dumps(LAX_PROMOTION_RUN), encoding="utf-8"
    )
    risk_path = tmp_path / "risk_rules.json"
    risk_path.write_text(
        json.dumps(RISK_DICT if risk_dict is None else risk_dict, ensure_ascii=False),
        encoding="utf-8",
    )
    if stock_closes is None:
        stock_closes = [10.0 + 0.02 * i for i in range(N_RUN_DAYS)]
    if index_closes is None:
        index_closes = [3000.0 + 20.0 * i for i in range(N_RUN_DAYS)]
    if downs is None:
        downs = [5] * N_RUN_DAYS
    if totals is None:
        totals = [5000] * N_RUN_DAYS
    stock = _run_stock_frame(stock_closes, stock_volumes)
    index = _run_index_frame(index_closes)
    breadth = tmp_path / "breadth.csv"
    pd.DataFrame({
        "date": RUN_DATES,
        "up_count": [2000] * N_RUN_DAYS,
        "limit_down_count": [int(v) for v in downs],
        "total": [int(v) for v in totals],
    }).to_csv(breadth, index=False)
    online = tmp_path / "breadth_online.csv"  # 不存在：只看历史表
    paper_root = tmp_path / "paper"
    cache_dir = tmp_path / "cache"
    calls: list[dict[str, Any]] = []

    def fake_fetch_daily(
        code: str,
        start: str,
        end: str,
        *,
        asset: str = "auto",
        source: str = "auto",
        cache_dir: Any = None,
        refresh: bool = False,
        validate: bool = True,
    ) -> pd.DataFrame:
        calls.append({
            "code": code,
            "start": start,
            "end": end,
            "asset": asset,
            "source": source,
            "cache_dir": cache_dir,
            "refresh": refresh,
            "validate": validate,
        })
        frame = stock if asset == "auto" else index
        mask = (frame["date"] >= pd.Timestamp(start)) & (
            frame["date"] <= pd.Timestamp(end)
        )
        return frame.loc[mask].reset_index(drop=True)

    monkeypatch.setattr(paper_mod, "fetch_daily", fake_fetch_daily)
    return SimpleNamespace(
        tmp=tmp_path,
        spec=spec_file,
        cfg=cfg,
        risk=risk_path,
        breadth=breadth,
        online=online,
        paper_root=paper_root,
        cache_dir=cache_dir,
        calls=calls,
        stock=stock,
        index=index,
        stock_closes=stock_closes,
    )


def _run_init(
    env: SimpleNamespace,
    book_id: str = "rbook",
    *,
    risk: Any = "default",
    today: str | None = "2024-02-01",
) -> BookConfig:
    risk_value: Any
    if risk == "default":
        risk_value = env.risk
    else:
        risk_value = risk
    return init_book(
        env.paper_root,
        book_id,
        code="sh600000",
        spec_path=env.spec,
        capital=100_000.0,
        config_dir=env.cfg,
        today=today,
        risk_config=risk_value,
    )


def _run(
    env: SimpleNamespace, book_id: str = "rbook", date: str | None = None
) -> dict[str, Any]:
    return run_book(
        env.paper_root,
        book_id,
        date=date,
        breadth_history=env.breadth,
        breadth_online=env.online,
        cache_dir=env.cache_dir,
    )


def _read_events(book_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (book_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _cli_run_args(env: SimpleNamespace) -> list[str]:
    return [
        "--paper-root",
        str(env.paper_root),
        "--cache-dir",
        str(env.cache_dir),
        "--breadth-history",
        str(env.breadth),
        "--breadth-online",
        str(env.online),
    ]


# =============================================================== 3. 兼容性 / 持久化


def test_init_book_without_risk_keeps_legacy_book_and_state_json_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _setup(tmp_path, monkeypatch)
    book = _run_init(env, "legacy", risk=None)
    assert book.risk is None
    book_dir = env.paper_root / "unvalidated" / "legacy"
    book_payload = _read_json(book_dir / "book.json")
    assert "risk" not in book_payload
    state_payload = _read_json(book_dir / "state.json")
    assert set(state_payload) == {
        "cash",
        "shares",
        "buy_date",
        "owner_spec",
        "pending_order",
        "scenario",
        "previous_scenario",
        "streak",
        "latch",
    }
    assert state_payload["cash"] == 100_000.0
    state = load_state(book_dir)
    assert (state.risk_level, state.risk_target_shares, state.risk_calm_days) == (
        None,
        None,
        0,
    )
    # CSV 表头仍为旧 7 / 6 / 6 列
    assert (
        (book_dir / "equity.csv").read_text(encoding="utf-8").strip()
        == ",".join(EQUITY_COLUMNS)
    )
    assert (
        (book_dir / "trades.csv").read_text(encoding="utf-8").strip()
        == ",".join(TRADE_COLUMNS)
    )
    assert (
        (book_dir / "orders.csv").read_text(encoding="utf-8").strip()
        == ",".join(ORDER_COLUMNS)
    )


def test_init_book_with_risk_config_writes_snapshot_and_state_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _setup(tmp_path, monkeypatch)
    book = _run_init(env, "r1")
    assert book.risk == RISK_CFG
    book_dir = env.paper_root / "unvalidated" / "r1"

    book_payload = _read_json(book_dir / "book.json")
    assert book_payload["risk"] == risk_config_to_dict(RISK_CFG)
    assert book_payload["risk"] == RISK_DICT

    state_payload = _read_json(book_dir / "state.json")
    assert set(state_payload) == {
        "cash",
        "shares",
        "buy_date",
        "owner_spec",
        "pending_order",
        "scenario",
        "previous_scenario",
        "streak",
        "latch",
        "risk_level",
        "risk_target_shares",
        "risk_calm_days",
    }
    assert state_payload["risk_level"] == "insufficient"
    assert state_payload["risk_target_shares"] is None
    assert state_payload["risk_calm_days"] == 0

    # CSV 表头仍不变（风控不新增列；状态由 state.json / events 呈现）
    assert (
        (book_dir / "equity.csv").read_text(encoding="utf-8").strip()
        == "date,cash,market_value,equity,index_close,scenario,stage"
    )
    assert (
        (book_dir / "trades.csv").read_text(encoding="utf-8").strip()
        == "date,side,price,shares,cost,reason"
    )
    assert (
        (book_dir / "orders.csv").read_text(encoding="utf-8").strip()
        == "order_date,exec_date,side,shares,status,reason"
    )

    # 读回无损
    loaded_book = load_book(book_dir)
    assert loaded_book == book
    assert loaded_book.risk == RISK_CFG
    loaded_state = load_state(book_dir)
    assert loaded_state == PaperState(
        cash=100_000.0, risk_level="insufficient", risk_target_shares=None, risk_calm_days=0
    )

    # status_book 展示（启用时含 risk 快照与风控字段；严格 JSON 可序列化）
    info = status_book(env.paper_root, "r1")
    assert info["book"]["risk"] == RISK_DICT
    assert info["state"]["risk_level"] == "insufficient"
    assert info["state"]["risk_target_shares"] is None
    assert info["state"]["risk_calm_days"] == 0
    json.dumps(info, ensure_ascii=False, allow_nan=False)


def test_init_book_accepts_risk_config_object_paths_and_rejects_bad(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _setup(tmp_path, monkeypatch)

    by_object = _run_init(env, "obj", risk=RISK_CFG)
    assert by_object.risk == RISK_CFG
    by_path = _run_init(env, "path", risk=env.risk)
    assert by_path.risk == RISK_CFG
    by_str = _run_init(env, "str", risk=str(env.risk))
    assert by_str.risk == RISK_CFG

    # 坏类型 / 不存在 / 坏 JSON → ValueError，且不留下账本目录
    for bad_id, bad_value in [
        ("bad-type", 123),
        ("bad-dict", {"reduce": {}, "clear": {}}),
        ("bad-list", ["config/risk_rules.json"]),
        ("missing-path", env.tmp / "no-such-risk.json"),
    ]:
        with pytest.raises(ValueError):
            _run_init(env, bad_id, risk=bad_value)
        assert not (env.paper_root / "unvalidated" / bad_id).exists(), bad_id

    malformed = env.tmp / "bad-risk.json"
    malformed.write_text("{not-json", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON"):
        _run_init(env, "bad-json", risk=malformed)
    assert not (env.paper_root / "unvalidated" / "bad-json").exists()

    # 结构不合法的规则文件（缺键）→ ValueError 且点名 risk 路径
    broken = copy.deepcopy(RISK_DICT)
    del broken["reduce"]["ret_1d_max"]
    broken_path = env.tmp / "broken-risk.json"
    broken_path.write_text(json.dumps(broken), encoding="utf-8")
    with pytest.raises(ValueError, match="ret_1d_max"):
        _run_init(env, "broken", risk=broken_path)
    assert not (env.paper_root / "unvalidated" / "broken").exists()


def test_load_book_old_without_risk_key_and_null_and_bad_risk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _setup(tmp_path, monkeypatch)
    _run_init(env, "compat")
    book_dir = env.paper_root / "unvalidated" / "compat"
    path = book_dir / "book.json"
    original = _read_json(path)

    # 旧 book.json 无 risk 键 → risk=None（不启用风控）
    payload = dict(original)
    payload.pop("risk")
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    assert load_book(book_dir).risk is None

    # 显式 null 同样视为不启用
    payload["risk"] = None
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    assert load_book(book_dir).risk is None

    # 非对象 / 缺键 / 非法值 → ValueError 点名 risk
    for bad in ("bad", [], {}, {"reduce": {}}):
        payload["risk"] = bad
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(ValueError, match="risk"):
            load_book(book_dir)

    # 未知键仍按原严格键集拒绝
    payload["risk"] = original["risk"]
    payload["unknown_extra"] = 1
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="多余|unknown_extra"):
        load_book(book_dir)


def test_load_state_optional_risk_fields_and_corruption_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _setup(tmp_path, monkeypatch)
    _run_init(env, "s1")
    book_dir = env.paper_root / "unvalidated" / "s1"
    path = book_dir / "state.json"
    original = _read_json(path)

    # 仅 risk_level（其余缺省）→ normal 合法，target/calm 取默认
    minimal = {k: v for k, v in original.items() if not k.startswith("risk_")}
    minimal["risk_level"] = "normal"
    path.write_text(json.dumps(minimal), encoding="utf-8")
    state = load_state(book_dir)
    assert (state.risk_level, state.risk_target_shares, state.risk_calm_days) == (
        "normal",
        None,
        0,
    )

    # 只给 risk_level="reduce" 而无目标 → 违反状态一致性
    minimal["risk_level"] = "reduce"
    path.write_text(json.dumps(minimal), encoding="utf-8")
    with pytest.raises(ValueError, match="risk_target_shares"):
        load_state(book_dir)

    # 非法字段值逐项点名
    for key, bad_value, pattern in [
        ("risk_level", "moon", "risk_level"),
        ("risk_target_shares", -100, "risk_target_shares"),
        ("risk_calm_days", -1, "risk_calm_days"),
    ]:
        bad = copy.deepcopy(original)
        bad[key] = bad_value
        path.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(ValueError, match=pattern):
            load_state(book_dir)

    # 旧 9 键 state.json（无任何 risk 字段）→ 兼容读入，风控字段取默认
    legacy = {k: v for k, v in original.items() if not k.startswith("risk_")}
    path.write_text(json.dumps(legacy), encoding="utf-8")
    legacy_state = load_state(book_dir)
    assert legacy_state.risk_level is None
    assert legacy_state.risk_target_shares is None
    assert legacy_state.risk_calm_days == 0

    # 未知键仍拒绝
    extra = dict(legacy)
    extra["nope"] = 1
    path.write_text(json.dumps(extra), encoding="utf-8")
    with pytest.raises(ValueError, match="多余|nope"):
        load_state(book_dir)


def test_cli_risk_config_flag_only_on_init_and_subcommands_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    env = _setup(tmp_path, monkeypatch)
    parser = paper_mod.build_parser()
    command_actions = [a for a in parser._actions if a.dest == "command"]
    assert command_actions and set(command_actions[0].choices) == {
        "init",
        "run",
        "status",
        "promote",
        "ack-error",
    }
    subparsers = {
        action.dest: action for action in parser._actions if action.dest == "command"
    }[ "command" ].choices
    assert "--risk-config" in subparsers["init"].format_help()
    for name in ("run", "status", "promote", "ack-error"):
        assert "--risk-config" not in subparsers[name].format_help(), name

    # CLI init --risk-config：落盘快照 + state 风控字段
    rc = paper_cli_run(
        [
            "init",
            "--book",
            "cliris",
            "--code",
            "sh600031",
            "--spec",
            "stages/尾盘绝技.signal.json",
            "--paper-root",
            str(env.paper_root),
            "--risk-config",
            str(env.risk),
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "账本已创建" in out and "cliris" in out
    assert "风控规则：已启用" in out
    book_dir = env.paper_root / "unvalidated" / "cliris"
    assert _read_json(book_dir / "book.json")["risk"] == RISK_DICT
    assert _read_json(book_dir / "state.json")["risk_level"] == "insufficient"
    assert load_book(book_dir).risk == RISK_CFG

    # 坏 risk-config → rc=2，不创建目录
    rc_bad = paper_cli_run(
        [
            "init",
            "--book",
            "clibad",
            "--code",
            "sh600031",
            "--spec",
            "stages/尾盘绝技.signal.json",
            "--paper-root",
            str(env.paper_root),
            "--risk-config",
            str(env.tmp / "missing-risk.json"),
        ]
    )
    assert rc_bad == 2
    assert "错误：" in capsys.readouterr().err
    assert not (env.paper_root / "unvalidated" / "clibad").exists()


# =============================================================== 4. step 级风控语义

RISK_METRIC_KEYS = {
    "market_close",
    "ret_1d",
    "ret_5d",
    "drawdown_60d",
    "ma",
    "vol_20d_ann",
    "up_ratio",
    "limit_down_ratio",
}
LEGACY_RUN_KEYS = {
    "date",
    "type",
    "scenario",
    "stage",
    "A",
    "B",
    "C",
    "D",
    "entry_all",
    "unevaluated_rules",
}
LEGACY_ORDER_GENERATED_KEYS = {
    "date",
    "type",
    "order_date",
    "side",
    "reason",
    "spec_path",
}


def test_legacy_risk_off_step_same_day_close_and_total_not_required() -> None:
    """旧书（risk=None）不要求 breadth.total；T 日收盘买入，事件/委托/状态形状不变。"""
    index, breadth = _market()
    breadth = breadth.drop(columns=["total"])
    book = _book(risk=None)
    out = _step(book, _flat(risk_level=None), _rising_stock(), index, breadth, TRIGGER_IDX)

    # 不再生成次日 pending；首日/空仓 + entry 全真 → T 日收盘价买入并成交
    assert out.state.pending_order is None
    assert out.state.shares > 0 and out.state.buy_date == _ds(TRIGGER_IDX)
    assert out.state.owner_spec == SPEC_PATH
    assert out.state.latch is False
    assert out.state.risk_level is None
    assert out.state.risk_target_shares is None
    assert out.state.risk_calm_days == 0
    price = 10.0 + 0.02 * TRIGGER_IDX
    assert len(out.trades) == 1
    trade = out.trades[0]
    assert trade["date"] == _ds(TRIGGER_IDX)
    assert trade["side"] == "buy" and trade["reason"] == "entry"
    assert trade["price"] == pytest.approx(price)
    assert trade["shares"] == out.state.shares
    buy_cost = float(
        trade_cost({"side": "buy", "price": price, "shares": out.state.shares})["total"]
    )
    assert trade["cost"] == pytest.approx(buy_cost)
    assert out.state.cash == pytest.approx(
        100_000.0 - out.state.shares * price - buy_cost
    )
    assert out.orders == [{
        "order_date": _ds(TRIGGER_IDX),
        "exec_date": _ds(TRIGGER_IDX),
        "side": "buy",
        "shares": out.state.shares,
        "status": "filled",
        "reason": "entry",
    }]
    run = _events_of(out, "run")[0]
    assert set(run) == LEGACY_RUN_KEYS
    assert not any(key.startswith("risk") for key in run)
    gen = _events_of(out, "order_generated")[0]
    assert set(gen) == LEGACY_ORDER_GENERATED_KEYS
    assert gen == {
        "date": _ds(TRIGGER_IDX),
        "type": "order_generated",
        "order_date": _ds(TRIGGER_IDX),
        "side": "buy",
        "reason": "entry",
        "spec_path": SPEC_PATH,
    }
    filled = _events_of(out, "order_filled")
    assert len(filled) == 1
    assert filled[0]["order_date"] == filled[0]["date"] == _ds(TRIGGER_IDX)
    assert filled[0]["side"] == "buy" and filled[0]["shares"] == out.state.shares
    assert _events_of(out, "order_expired") == []
    assert not any(event["type"].startswith("risk_") for event in out.events)
    assert set(out.equity_row) == {
        "date",
        "cash",
        "market_value",
        "equity",
        "index_close",
        "scenario",
        "stage",
    }


def test_risk_enabled_requires_breadth_total_and_rejects_bad_total() -> None:
    book = _book()
    stock = _rising_stock()
    index, breadth = _market()

    with pytest.raises(ValueError, match="total"):
        _step(book, _flat(), stock, index, breadth.drop(columns=["total"]), TRIGGER_IDX)

    for bad_total in (float("nan"), 0, -1):
        bad = breadth.copy()
        bad["total"] = bad["total"].astype("float64")
        bad.loc[TRIGGER_IDX, "total"] = bad_total
        with pytest.raises(ValueError, match="total"):
            _step(book, _flat(), stock, index, bad, TRIGGER_IDX)


def test_insufficient_warmup_blocks_buy_and_emits_block_event() -> None:
    n = 30
    day = 25
    index, breadth = _market(n=n)
    stock = _stock([10.0 + 0.02 * i for i in range(n)])
    book = _book()
    state = _flat(risk_level=None)  # 新账本/旧 state 无风控字段 → 初始 None 也接受

    out = _step(book, state, stock, index, breadth, day)

    assert out.state.shares == 0
    assert out.state.pending_order is None  # 预热不足只禁买
    assert out.state.risk_level == "insufficient"
    assert out.state.risk_target_shares is None
    assert out.state.risk_calm_days == 0
    assert out.state.latch is False
    assert _events_of(out, "risk_trigger") == []
    assert _events_of(out, "risk_recover") == []
    assert _events_of(out, "order_generated") == []
    blocks = _events_of(out, "risk_block_buy")
    assert blocks == [
        {
            "date": _ds(day),
            "type": "risk_block_buy",
            "risk_level": "insufficient",
            "stage": SPEC_PATH,
            "reason": "risk_state",
        }
    ]
    run = _events_of(out, "run")[0]
    assert run["risk_level"] == "insufficient"
    assert run["risk_raw_level"] == "insufficient"
    assert run["risk_reasons"] == []
    assert run["risk_target_shares"] is None
    assert run["risk_calm_days"] == 0
    assert set(run["risk_metrics"]) == RISK_METRIC_KEYS
    assert run["risk_metrics"]["market_close"] == pytest.approx(3000.0 + 20.0 * day)
    assert run["risk_metrics"]["drawdown_60d"] is None  # 60 日窗口未成形 → None（严格 JSON 可序列化）
    json.dumps(out.events, ensure_ascii=False, allow_nan=False)


def test_insufficient_allows_owner_exit_and_intrabar_take_profit() -> None:
    n = 30
    day = 25
    index, breadth = _market(n=n)
    stock = _stock([10.0 + 0.02 * i for i in range(n)])
    book = _book()
    price = 10.0 + 0.02 * day

    # 1) owner_spec 的 exit 条件照旧全卖（原因取 owner 原原因）→ T 日收盘成交
    owner_exit = _spec(name="risk-owner", exit=("close > 0",))
    state = _holding(
        1000, buy_date=_ds(5), owner_spec=OWNER_PATH, risk_level="insufficient"
    )
    out = _step(book, state, stock, index, breadth, day, specs=_specs(owner=owner_exit))
    assert out.state.pending_order is None
    assert out.state.shares == 0
    assert out.state.buy_date is None and out.state.owner_spec is None
    assert out.trades == [{
        "date": _ds(day),
        "side": "sell",
        "price": price,
        "shares": 1000,
        "cost": _sell_cost(price, 1000),
        "reason": "exit",
    }]
    assert out.orders == [{
        "order_date": _ds(day),
        "exec_date": _ds(day),
        "side": "sell",
        "shares": 1000,
        "status": "filled",
        "reason": "exit",
    }]
    assert out.state.risk_level == "insufficient"
    assert out.state.latch is False
    assert _events_of(out, "risk_trigger") == []
    assert _events_of(out, "risk_recover") == []
    assert _events_of(out, "risk_block_buy") == []
    gen = _events_of(out, "order_generated")[0]
    assert gen == {
        "date": _ds(day),
        "type": "order_generated",
        "order_date": _ds(day),
        "side": "sell",
        "reason": "exit",
        "spec_path": OWNER_PATH,
        "risk_level": "insufficient",
    }
    filled = _events_of(out, "order_filled")
    assert len(filled) == 1 and filled[0]["reason"] == "exit"
    assert filled[0]["order_date"] == filled[0]["date"] == _ds(day)
    assert filled[0]["price"] == pytest.approx(price)

    # 2) 盘中止盈照旧成交清仓（insufficient 只禁买、不禁卖），并置 latch=True
    owner_tp = _spec(name="risk-owner", take_profit_price="open * 0.5")
    state2 = _holding(
        1000, buy_date=_ds(5), owner_spec=OWNER_PATH, risk_level="insufficient"
    )
    out2 = _step(book, state2, stock, index, breadth, day, specs=_specs(owner=owner_tp))
    assert out2.state.shares == 0
    assert out2.state.buy_date is None and out2.state.owner_spec is None
    assert out2.state.risk_level == "insufficient"
    assert out2.state.latch is True
    assert out2.state.pending_order is None
    assert out2.orders == []
    tp_fill = price - 0.02  # open(day) = prev close = 10.0 + 0.02*(day-1)
    assert len(out2.trades) == 1
    assert out2.trades[0]["reason"] == "take_profit_price"
    assert out2.trades[0]["price"] == pytest.approx(tp_fill)
    assert out2.trades[0]["date"] == _ds(day)
    intrabar = _events_of(out2, "intrabar_exit")
    assert len(intrabar) == 1 and intrabar[0]["kind"] == "take_profit"
    assert intrabar[0]["price"] == pytest.approx(tp_fill)
    assert intrabar[0]["trigger_price"] == pytest.approx(tp_fill * 0.5)
    assert _events_of(out2, "risk_trigger") == []
    assert _events_of(out2, "risk_block_buy") == []  # latch 已压住买入


def test_reduce_trigger_on_bull_day_sets_target_partial_order_and_latch() -> None:
    index, breadth = _market(closes=_bull_drop_closes())
    stock = _rising_stock()
    book = _book()
    state = _holding(1000, risk_level="normal")

    out = _step(book, state, stock, index, breadth, TRIGGER_IDX)

    # 触发日当天 T 日收盘价卖出 500 股（不再等次日开盘）
    price = 10.0 + 0.02 * TRIGGER_IDX
    sell_cost = _sell_cost(price, 500)
    assert out.trades == [{
        "date": _ds(TRIGGER_IDX),
        "side": "sell",
        "price": price,
        "shares": 500,
        "cost": sell_cost,
        "reason": "risk_reduce",
    }]
    assert out.orders == [{
        "order_date": _ds(TRIGGER_IDX),
        "exec_date": _ds(TRIGGER_IDX),
        "side": "sell",
        "shares": 500,
        "status": "filled",
        "reason": "risk_reduce",
    }]
    assert out.state.shares == 500
    assert out.state.cash == pytest.approx(50_000.0 + 500 * price - sell_cost)
    assert out.state.buy_date == _ds(60)
    assert out.state.owner_spec == OWNER_PATH
    assert out.state.risk_level == "reduce"
    assert out.state.risk_target_shares == 500
    assert out.state.risk_calm_days == 0
    assert out.state.latch is True
    assert out.state.pending_order is None
    assert _events_of(out, "risk_trigger") == [
        {
            "date": _ds(TRIGGER_IDX),
            "type": "risk_trigger",
            "from": "normal",
            "level": "reduce",
            "raw_level": "reduce",
            "reasons": ["ret_1d"],
            "target": 500,
            "metrics": _events_of(out, "risk_trigger")[0]["metrics"],
        }
    ]
    trigger = _events_of(out, "risk_trigger")[0]
    assert set(trigger["metrics"]) == RISK_METRIC_KEYS
    assert trigger["metrics"]["ret_1d"] == pytest.approx(-0.032)
    assert trigger["metrics"]["vol_20d_ann"] == pytest.approx(0.131, abs=0.01)
    assert _events_of(out, "risk_recover") == []
    assert _events_of(out, "risk_block_buy") == []

    gen = _events_of(out, "order_generated")
    assert gen == [
        {
            "date": _ds(TRIGGER_IDX),
            "type": "order_generated",
            "order_date": _ds(TRIGGER_IDX),
            "side": "sell",
            "reason": "risk_reduce",
            "spec_path": OWNER_PATH,
            "risk_level": "reduce",
            "risk_reduce": True,
            "shares": 500,
        }
    ]
    filled = _events_of(out, "order_filled")
    assert len(filled) == 1
    assert filled[0]["order_date"] == filled[0]["date"] == _ds(TRIGGER_IDX)
    assert filled[0]["side"] == "sell"
    assert filled[0]["shares"] == 500
    assert filled[0]["price"] == pytest.approx(price)
    assert filled[0]["reason"] == "risk_reduce"
    assert _events_of(out, "order_expired") == []
    # 事件次序：场景 → 风控评估 → 当日委托生成 → 成交 → 成交事件 → run → bonus
    assert [event["type"] for event in out.events] == [
        "scenario", "risk_trigger", "order_generated", "order_filled",
        "trade", "run", "bonus",
    ]
    run = _events_of(out, "run")[0]
    assert run["scenario"] == "bull"
    assert run["stage"] == SPEC_PATH
    assert run["risk_level"] == "reduce"
    assert run["risk_raw_level"] == "reduce"
    assert run["risk_reasons"] == ["ret_1d"]
    assert run["risk_target_shares"] == 500
    assert run["risk_calm_days"] == 0
    assert run["risk_metrics"]["ret_1d"] == pytest.approx(-0.032)
    # 风控卖单在 T 日收盘执行；equity 行结构不变（收盘盯市含当日卖出后现金）
    assert set(out.equity_row) == {
        "date",
        "cash",
        "market_value",
        "equity",
        "index_close",
        "scenario",
        "stage",
    }


def test_partial_sell_fills_same_day_close_and_fixed_target_holds() -> None:
    index, breadth = _market(closes=_bull_drop_closes())
    stock = _rising_stock()
    book = _book()
    state65 = _holding(1000, risk_level="normal")

    out65 = _step(book, state65, stock, index, breadth, TRIGGER_IDX)
    assert out65.state.pending_order is None

    # 触发日 T 日收盘按实际委托股数 500 卖出；现金/成本/股数/owner/buy_date 正确
    price = 10.0 + 0.02 * TRIGGER_IDX
    cost = _sell_cost(price, 500)
    assert out65.trades == [
        {
            "date": _ds(TRIGGER_IDX),
            "side": "sell",
            "price": price,
            "shares": 500,
            "cost": cost,
            "reason": "risk_reduce",
        }
    ]
    assert out65.orders == [
        {
            "order_date": _ds(TRIGGER_IDX),
            "exec_date": _ds(TRIGGER_IDX),
            "side": "sell",
            "shares": 500,
            "status": "filled",
            "reason": "risk_reduce",
        }
    ]
    assert out65.state.cash == pytest.approx(50_000.0 + 500 * price - cost)
    assert out65.state.shares == 500
    assert out65.state.buy_date == _ds(60)
    assert out65.state.owner_spec == OWNER_PATH
    assert out65.state.risk_level == "reduce"
    assert out65.state.risk_target_shares == 500
    assert out65.state.risk_calm_days == 0
    assert out65.state.latch is True  # 当日仍是 bull 且 entry 全真 → 原规则保留 latch
    assert out65.state.pending_order is None
    filled = _events_of(out65, "order_filled")
    assert len(filled) == 1 and filled[0]["shares"] == 500 and filled[0]["reason"] == "risk_reduce"
    assert filled[0]["order_date"] == filled[0]["date"] == _ds(TRIGGER_IDX)
    assert _events_of(out65, "order_expired") == []
    assert _events_of(out65, "order_generated")[0]["order_date"] == _ds(TRIGGER_IDX)

    # 风险态持续：目标固定为 500（不按剩余 500 重算成 200）；不再生成新卖单
    state = out65.state
    for i in range(66, 71):
        out = _step(book, state, stock, index, breadth, i)
        assert out.state.shares == 500
        assert out.state.pending_order is None
        assert out.trades == [] and out.orders == []
        assert _events_of(out, "order_generated") == []
        if i < 70:
            assert out.state.risk_level == "reduce"
            assert out.state.risk_calm_days == i - 65
            assert out.state.risk_target_shares == 500
            assert _events_of(out, "risk_recover") == []
        state = out.state

    # 第 70 行：连续 5 日恢复条件满足 → normal；持有中无新委托；latch 仍按原规则
    assert state.risk_level == "normal"
    assert state.risk_target_shares is None
    assert state.risk_calm_days == 0
    assert state.latch is True
    assert state.pending_order is None
    run70 = _events_of(out, "run")[0]
    assert run70["risk_level"] == "normal"
    assert run70["risk_target_shares"] is None
    assert run70["risk_calm_days"] == 0


@pytest.mark.parametrize(
    "held,target,sell_shares",
    [(100, 0, 100), (300, 100, 200), (500, 200, 300), (800, 400, 400), (1000, 500, 500)],
)
def test_reduce_target_mapping_by_held_shares(
    held: int, target: int, sell_shares: int
) -> None:
    assert risk_reduce_target(held, 0.5) == target
    index, breadth = _market(closes=_bull_drop_closes())
    stock = _rising_stock()
    state = _holding(held, risk_level="normal")
    out = _step(_book(), state, stock, index, breadth, TRIGGER_IDX)
    assert out.state.risk_level == "reduce"
    assert out.state.risk_target_shares == target
    assert out.state.latch is True
    assert out.state.pending_order is None
    # 差额部分卖在 T 日收盘执行：剩余股数 == 固定目标
    price = 10.0 + 0.02 * TRIGGER_IDX
    cost = _sell_cost(price, sell_shares)
    assert out.state.shares == target
    assert out.state.cash == pytest.approx(50_000.0 + sell_shares * price - cost)
    assert out.trades == [{
        "date": _ds(TRIGGER_IDX),
        "side": "sell",
        "price": price,
        "shares": sell_shares,
        "cost": cost,
        "reason": "risk_reduce",
    }]
    assert out.orders == [{
        "order_date": _ds(TRIGGER_IDX),
        "exec_date": _ds(TRIGGER_IDX),
        "side": "sell",
        "shares": sell_shares,
        "status": "filled",
        "reason": "risk_reduce",
    }]
    if target > 0:
        assert out.state.buy_date == _ds(60)
        assert out.state.owner_spec == OWNER_PATH
    else:
        assert out.state.buy_date is None and out.state.owner_spec is None
    gen = _events_of(out, "order_generated")[0]
    assert gen["shares"] == sell_shares and gen["risk_reduce"] is True
    assert gen["order_date"] == _ds(TRIGGER_IDX)


def test_reduce_target_zero_uses_risk_reduce_and_full_sell_semantics() -> None:
    index, breadth = _market(closes=_bull_drop_closes())
    stock = _rising_stock()
    book = _book()
    state65 = _holding(100, risk_level="normal")
    out65 = _step(book, state65, stock, index, breadth, TRIGGER_IDX)
    price = 10.0 + 0.02 * TRIGGER_IDX
    cost = _sell_cost(price, 100)
    assert out65.state.risk_target_shares == 0
    assert out65.state.pending_order is None
    # target=0 的 risk_reduce 即全卖：当日 T 日收盘按实际股数成交并清仓
    assert out65.orders == [
        {
            "order_date": _ds(TRIGGER_IDX),
            "exec_date": _ds(TRIGGER_IDX),
            "side": "sell",
            "shares": 100,
            "status": "filled",
            "reason": "risk_reduce",
        }
    ]
    assert out65.trades == [
        {
            "date": _ds(TRIGGER_IDX),
            "side": "sell",
            "price": price,
            "shares": 100,
            "cost": cost,
            "reason": "risk_reduce",
        }
    ]
    assert out65.state.cash == pytest.approx(50_000.0 + 100 * price - cost)
    assert out65.state.shares == 0
    assert out65.state.buy_date is None
    assert out65.state.owner_spec is None
    assert out65.state.risk_level == "reduce"
    assert out65.state.risk_target_shares == 0
    assert out65.state.risk_calm_days == 0
    assert out65.state.latch is True  # bull + entry 全真 → 原规则保留 latch
    assert _events_of(out65, "risk_block_buy") == []  # 卖单日不写 block（当日决策时有持仓）

    # 次一交易日：已空仓、风险仍 reduce；latch=True 压住买入 → 无 block、无新委托
    out66 = _step(book, out65.state, stock, index, breadth, 66)
    assert out66.state.shares == 0
    assert out66.state.risk_level == "reduce"
    assert out66.state.risk_target_shares == 0
    assert out66.state.risk_calm_days == 1
    assert out66.state.latch is True
    assert out66.state.pending_order is None
    assert out66.trades == [] and out66.orders == []
    assert _events_of(out66, "risk_block_buy") == []


def test_reduce_upgrades_to_clear_and_clear_stays_clear_until_recovery() -> None:
    downs = _limit_pattern(overrides={65: 250, 66: 600, 67: 250})
    index, breadth = _market(downs=downs)
    stock = _rising_stock()
    book = _book()
    state = _holding(1000, risk_level="normal")

    # 第 65 行 limit_down=250 → reduce；oscillation（stage=None）→ 当日收盘卖 500 股后
    # latch 按原规则当日清除
    price65 = 10.0 + 0.02 * 65
    cost65 = _sell_cost(price65, 500)
    out65 = _step(book, state, stock, index, breadth, 65)
    assert out65.state.risk_level == "reduce"
    assert out65.state.risk_target_shares == 500
    assert out65.state.latch is False
    assert out65.state.pending_order is None
    assert out65.state.shares == 500
    assert out65.trades == [{
        "date": _ds(65),
        "side": "sell",
        "price": price65,
        "shares": 500,
        "cost": cost65,
        "reason": "risk_reduce",
    }]
    assert out65.orders == [{
        "order_date": _ds(65),
        "exec_date": _ds(65),
        "side": "sell",
        "shares": 500,
        "status": "filled",
        "reason": "risk_reduce",
    }]
    assert out65.state.cash == pytest.approx(50_000.0 + 500 * price65 - cost65)

    # 第 66 行 limit_down=600 → 升级 clear；剩余 500 股在 T 日收盘按 risk_clear 清仓
    price66 = 10.0 + 0.02 * 66
    cost66 = _sell_cost(price66, 500)
    out66 = _step(book, out65.state, stock, index, breadth, 66)
    assert [t["shares"] for t in out66.trades] == [500]
    assert out66.trades[0]["reason"] == "risk_clear"
    assert out66.trades[0]["date"] == _ds(66)
    assert out66.trades[0]["price"] == pytest.approx(price66)
    assert out66.trades[0]["cost"] == pytest.approx(cost66)
    assert out66.orders == [{
        "order_date": _ds(66),
        "exec_date": _ds(66),
        "side": "sell",
        "shares": 500,
        "status": "filled",
        "reason": "risk_clear",
    }]
    assert out66.state.shares == 0
    assert out66.state.buy_date is None and out66.state.owner_spec is None
    assert out66.state.cash == pytest.approx(
        50_000.0 + 500 * price65 - cost65 + 500 * price66 - cost66
    )
    assert out66.state.risk_level == "clear"
    assert out66.state.risk_target_shares == 0
    assert out66.state.risk_calm_days == 0
    assert out66.state.latch is False  # oscillation（stage=None）→ 当日解除
    assert out66.state.pending_order is None
    trigger = _events_of(out66, "risk_trigger")
    assert len(trigger) == 1
    assert trigger[0]["from"] == "reduce"
    assert trigger[0]["level"] == "clear"
    assert trigger[0]["raw_level"] == "clear"
    assert trigger[0]["reasons"] == ["limit_down_count", "limit_down_ratio"]
    assert trigger[0]["target"] == 0
    assert set(trigger[0]["metrics"]) == RISK_METRIC_KEYS
    gen66 = _events_of(out66, "order_generated")[0]
    assert gen66 == {
        "date": _ds(66),
        "type": "order_generated",
        "order_date": _ds(66),
        "side": "sell",
        "reason": "risk_clear",
        "spec_path": OWNER_PATH,
        "risk_level": "clear",
        "also_owner_exit": False,
    }
    filled66 = _events_of(out66, "order_filled")
    assert len(filled66) == 1
    assert filled66[0]["order_date"] == filled66[0]["date"] == _ds(66)
    assert filled66[0]["reason"] == "risk_clear"
    assert filled66[0]["shares"] == 500
    assert filled66[0]["price"] == pytest.approx(price66)

    # 第 67 行 raw 只剩 reduce：clear 不降级，calm 清零；已空仓 → 无委托无成交
    out67 = _step(book, out66.state, stock, index, breadth, 67)
    assert out67.trades == [] and out67.orders == []
    assert out67.state.shares == 0
    assert out67.state.risk_level == "clear"
    assert out67.state.risk_target_shares == 0
    assert out67.state.risk_calm_days == 0
    assert out67.state.latch is False
    assert out67.state.pending_order is None
    assert _events_of(out67, "risk_trigger") == []
    assert _events_of(out67, "risk_recover") == []
    assert _events_of(out67, "order_generated") == []
    assert _events_of(out67, "risk_block_buy") == []  # oscillation 日 stage=None，无买入候选

    # 第 68..71 行：raw normal + 收盘>MA20，但 clear 只按连续 calm 恢复
    state = out67.state
    for i in range(68, 73):
        out = _step(book, state, stock, index, breadth, i)
        assert out.state.pending_order is None
        if i < 72:
            assert out.state.risk_level == "clear"
            assert out.state.risk_target_shares == 0
            assert out.state.risk_calm_days == i - 67
            assert out.trades == [] and out.orders == []
            assert _events_of(out, "risk_trigger") == []
            assert _events_of(out, "risk_recover") == []
            assert _events_of(out, "order_generated") == []
            blocks = _events_of(out, "risk_block_buy")
            assert blocks == [
                {
                    "date": _ds(i),
                    "type": "risk_block_buy",
                    "risk_level": "clear",
                    "stage": SPEC_PATH,
                    "reason": "risk_state",
                }
            ]
        state = out.state

    # 第 72 行：第 5 个 calm 日 → normal；空仓 + latch 已清 → 恢复当日即收盘买入
    assert state.risk_level == "normal"
    assert state.risk_target_shares is None
    assert state.risk_calm_days == 0
    assert state.pending_order is None
    price72 = 10.0 + 0.02 * 72
    bought72 = out.state.shares
    assert bought72 > 0 and bought72 % 100 == 0
    assert out.state.buy_date == _ds(72)
    assert out.state.owner_spec == SPEC_PATH
    assert out.trades == [{
        "date": _ds(72),
        "side": "buy",
        "price": price72,
        "shares": bought72,
        "cost": float(
            trade_cost({"side": "buy", "price": price72, "shares": bought72})["total"]
        ),
        "reason": "entry",
    }]
    assert out.orders == [{
        "order_date": _ds(72),
        "exec_date": _ds(72),
        "side": "buy",
        "shares": bought72,
        "status": "filled",
        "reason": "entry",
    }]
    assert _events_of(out, "risk_recover") == [
        {"date": _ds(72), "type": "risk_recover", "from": "clear", "to": "normal"}
    ]
    assert _events_of(out, "risk_block_buy") == []
    gen72 = _events_of(out, "order_generated")[0]
    assert gen72 == {
        "date": _ds(72),
        "type": "order_generated",
        "order_date": _ds(72),
        "side": "buy",
        "reason": "entry",
        "spec_path": SPEC_PATH,
        "risk_level": "normal",
    }
    filled72 = _events_of(out, "order_filled")
    assert len(filled72) == 1
    assert filled72[0]["order_date"] == filled72[0]["date"] == _ds(72)
    assert filled72[0]["shares"] == bought72
    assert filled72[0]["side"] == "buy"


def test_flat_account_risk_trigger_does_not_latch_and_blocks_buy_until_recovery() -> None:
    index, breadth = _market(closes=_bull_drop_closes())
    stock = _rising_stock()
    book = _book()
    state = _flat(risk_level="normal", latch=False)

    out65 = _step(book, state, stock, index, breadth, 65)
    assert out65.state.shares == 0
    assert out65.state.risk_level == "reduce"
    assert out65.state.risk_target_shares == 0
    assert out65.state.risk_calm_days == 0
    assert out65.state.latch is False  # 空仓触发不置 latch
    assert out65.state.pending_order is None
    assert out65.trades == [] and out65.orders == []
    trigger65 = _events_of(out65, "risk_trigger")[0]
    assert trigger65["level"] == "reduce"
    assert trigger65["from"] == "normal"
    assert trigger65["target"] == 0
    assert trigger65["reasons"] == ["ret_1d"]
    assert _events_of(out65, "risk_block_buy") == [
        {
            "date": _ds(65),
            "type": "risk_block_buy",
            "risk_level": "reduce",
            "stage": SPEC_PATH,
            "reason": "risk_state",
        }
    ]

    state = out65.state
    for i in range(66, 71):
        out = _step(book, state, stock, index, breadth, i)
        if i < 70:
            assert out.state.risk_level == "reduce"
            assert out.state.risk_target_shares == 0
            assert out.state.risk_calm_days == i - 65
            assert out.state.latch is False
            assert out.state.pending_order is None
            assert out.trades == [] and out.orders == []
            assert _events_of(out, "risk_trigger") == []
            assert _events_of(out, "risk_recover") == []
            assert _events_of(out, "order_generated") == []
            assert _events_of(out, "risk_block_buy") == [
                {
                    "date": _ds(i),
                    "type": "risk_block_buy",
                    "risk_level": "reduce",
                    "stage": SPEC_PATH,
                    "reason": "risk_state",
                }
            ]
        state = out.state

    assert state.risk_level == "normal"
    assert state.risk_target_shares is None
    assert state.risk_calm_days == 0
    assert state.latch is False
    assert state.pending_order is None
    # 恢复 normal 当日空仓 + entry 全真 → 立即按 T 日收盘价买入并成交
    price70 = 10.0 + 0.02 * 70
    bought70 = state.shares
    assert bought70 > 0 and bought70 % 100 == 0
    assert state.buy_date == _ds(70)
    assert state.owner_spec == SPEC_PATH
    assert out.trades == [{
        "date": _ds(70),
        "side": "buy",
        "price": price70,
        "shares": bought70,
        "cost": float(
            trade_cost({"side": "buy", "price": price70, "shares": bought70})["total"]
        ),
        "reason": "entry",
    }]
    assert out.orders == [{
        "order_date": _ds(70),
        "exec_date": _ds(70),
        "side": "buy",
        "shares": bought70,
        "status": "filled",
        "reason": "entry",
    }]
    assert _events_of(out, "risk_recover") == [
        {"date": _ds(70), "type": "risk_recover", "from": "reduce", "to": "normal"}
    ]
    assert _events_of(out, "risk_block_buy") == []
    assert _events_of(out, "risk_trigger") == []
    assert _events_of(out, "order_generated")[0]["order_date"] == _ds(70)
    assert _events_of(out, "order_generated")[0]["risk_level"] == "normal"
    filled70 = _events_of(out, "order_filled")
    assert len(filled70) == 1
    assert filled70[0]["order_date"] == filled70[0]["date"] == _ds(70)


def test_clear_from_normal_on_flat_account_does_not_latch_or_retrigger() -> None:
    index, breadth = _market(downs=_limit_pattern(overrides={65: 600, 66: 600}))
    stock = _rising_stock()
    book = _book()
    out65 = _step(book, _flat(risk_level="normal"), stock, index, breadth, 65)
    assert out65.state.shares == 0
    assert out65.state.risk_level == "clear"
    assert out65.state.risk_target_shares == 0
    assert out65.state.risk_calm_days == 0
    assert out65.state.latch is False
    assert out65.state.pending_order is None
    assert out65.trades == [] and out65.orders == []
    trigger = _events_of(out65, "risk_trigger")[0]
    assert trigger["from"] == "normal"
    assert trigger["level"] == "clear"
    assert trigger["target"] == 0
    assert trigger["reasons"] == ["limit_down_count", "limit_down_ratio"]
    # 当日 stage=None（oscillation）→ 无买入候选，不写 risk_block_buy
    assert _events_of(out65, "risk_block_buy") == []

    out66 = _step(book, out65.state, stock, index, breadth, 66)
    assert out66.state.risk_level == "clear"
    assert out66.state.risk_target_shares == 0
    assert out66.state.risk_calm_days == 0
    assert out66.state.latch is False
    assert out66.state.pending_order is None
    assert _events_of(out66, "risk_trigger") == []
    assert _events_of(out66, "risk_recover") == []


def test_latch_cleared_during_risk_then_buy_allowed_on_recovery() -> None:
    closes = [10.0 + 0.02 * i for i in range(N_DAYS)]
    closes[66] = closes[65] - 0.05  # entry 假: close < ma(close, 2)
    closes[67] = closes[66] + 0.10  # entry 真
    for i in range(68, N_DAYS):
        closes[i] = closes[i - 1] + 0.02
    stock = _stock(closes)
    index, breadth = _market(closes=_bull_drop_closes())
    book = _book()
    # 风险态已持续（calm=3）且历史风险卖单曾置 latch=True；当前空仓
    state = _flat(risk_level="reduce", risk_target_shares=0, risk_calm_days=3, latch=True)

    out66 = _step(book, state, stock, index, breadth, 66)
    assert out66.state.risk_level == "reduce"
    assert out66.state.risk_target_shares == 0
    assert out66.state.risk_calm_days == 4
    assert out66.state.latch is False  # stage entry 不全真 → 原规则解除 latch
    assert out66.state.pending_order is None
    assert _events_of(out66, "risk_block_buy") == []  # entry 假 → 无买入候选，不写 blocked

    out67 = _step(book, out66.state, stock, index, breadth, 67)
    assert out67.state.risk_level == "normal"
    assert out67.state.risk_target_shares is None
    assert out67.state.risk_calm_days == 0
    assert out67.state.latch is False
    assert out67.state.pending_order is None
    price67 = closes[67]
    bought67 = out67.state.shares
    assert bought67 > 0 and bought67 % 100 == 0
    assert out67.state.buy_date == _ds(67)
    assert out67.state.owner_spec == SPEC_PATH
    assert out67.trades == [{
        "date": _ds(67),
        "side": "buy",
        "price": price67,
        "shares": bought67,
        "cost": float(
            trade_cost({"side": "buy", "price": price67, "shares": bought67})["total"]
        ),
        "reason": "entry",
    }]
    assert out67.orders == [{
        "order_date": _ds(67),
        "exec_date": _ds(67),
        "side": "buy",
        "shares": bought67,
        "status": "filled",
        "reason": "entry",
    }]
    assert _events_of(out67, "risk_recover") == [
        {"date": _ds(67), "type": "risk_recover", "from": "reduce", "to": "normal"}
    ]
    assert _events_of(out67, "risk_block_buy") == []


def test_latch_stays_true_through_recovery_until_entry_becomes_false() -> None:
    closes = [10.0 + 0.02 * i for i in range(N_DAYS)]
    closes[72] = closes[71] - 0.05  # entry 假一天 → 清 latch
    closes[73] = closes[72] + 0.10  # 次日 entry 再真 → 才可买
    for i in range(74, N_DAYS):
        closes[i] = closes[i - 1] + 0.02
    stock = _stock(closes)
    index, breadth = _market(closes=_bull_drop_closes())
    book = _book()
    state = _holding(100, risk_level="normal", latch=False)

    price65 = 10.0 + 0.02 * 65
    cost65 = _sell_cost(price65, 100)
    out65 = _step(book, state, stock, index, breadth, 65)
    assert out65.state.risk_target_shares == 0
    assert out65.state.pending_order is None
    # 100 股在触发日 T 日收盘按 risk_reduce 全部卖出 → 空仓；latch 仍 True
    assert out65.trades == [{
        "date": _ds(65),
        "side": "sell",
        "price": price65,
        "shares": 100,
        "cost": cost65,
        "reason": "risk_reduce",
    }]
    assert out65.orders == [{
        "order_date": _ds(65),
        "exec_date": _ds(65),
        "side": "sell",
        "shares": 100,
        "status": "filled",
        "reason": "risk_reduce",
    }]
    assert out65.state.shares == 0
    assert out65.state.buy_date is None and out65.state.owner_spec is None
    assert out65.state.cash == pytest.approx(50_000.0 + 100 * price65 - cost65)
    assert out65.state.risk_level == "reduce"
    assert out65.state.risk_target_shares == 0
    assert out65.state.risk_calm_days == 0
    assert out65.state.latch is True
    assert out65.state.pending_order is None
    assert _events_of(out65, "order_filled")[0]["order_date"] == _ds(65)
    assert _events_of(out65, "order_expired") == []

    state = out65.state
    for i in range(66, 74):
        out = _step(book, state, stock, index, breadth, i)
        if i == 66:
            # 已空仓，但 latch 仍 True（stage bull & entry 全真）→ 不买、不记 block
            assert out.state.shares == 0
            assert out.state.buy_date is None and out.state.owner_spec is None
            assert out.state.cash == pytest.approx(50_000.0 + 100 * price65 - cost65)
            assert out.trades == [] and out.orders == []
            assert out.state.risk_level == "reduce"
            assert out.state.risk_target_shares == 0
            assert out.state.risk_calm_days == 1
            assert out.state.latch is True
            assert out.state.pending_order is None
            assert _events_of(out, "risk_block_buy") == []  # latch 已压住，不算风控压制
        elif i in (67, 68, 69):
            assert out.state.risk_level == "reduce"
            assert out.state.risk_calm_days == i - 65
            assert out.state.latch is True
            assert out.state.pending_order is None
            assert _events_of(out, "risk_block_buy") == []
        elif i == 70:
            assert out.state.risk_level == "normal"
            assert out.state.risk_target_shares is None
            assert out.state.risk_calm_days == 0
            assert out.state.latch is True
            assert out.state.pending_order is None  # 恢复 normal 但 latch 仍 True → 继续压住
            assert _events_of(out, "risk_recover") == [
                {"date": _ds(70), "type": "risk_recover", "from": "reduce", "to": "normal"}
            ]
            assert _events_of(out, "risk_block_buy") == []
        elif i == 71:
            assert out.state.risk_level == "normal"
            assert out.state.latch is True
            assert out.state.pending_order is None
            assert _events_of(out, "order_generated") == []
        elif i == 72:
            assert out.state.latch is False  # entry 不全真 → 原规则解除
            assert out.state.pending_order is None
            assert _events_of(out, "order_generated") == []
        elif i == 73:
            assert out.state.latch is False
            assert out.state.risk_level == "normal"
            assert out.state.pending_order is None
            price73 = closes[73]
            bought73 = out.state.shares
            assert bought73 > 0 and bought73 % 100 == 0
            assert out.state.buy_date == _ds(73)
            assert out.state.owner_spec == SPEC_PATH
            assert out.trades == [{
                "date": _ds(73),
                "side": "buy",
                "price": price73,
                "shares": bought73,
                "cost": float(
                    trade_cost({"side": "buy", "price": price73, "shares": bought73})["total"]
                ),
                "reason": "entry",
            }]
            assert out.orders == [{
                "order_date": _ds(73),
                "exec_date": _ds(73),
                "side": "buy",
                "shares": bought73,
                "status": "filled",
                "reason": "entry",
            }]
        state = out.state


@pytest.mark.parametrize(
    "owner_overrides,expected_reason",
    [
        ({"exit": ("close > 0",)}, "exit"),
        ({"exit": ("close > 999999",), "stop_loss": ("close > 0",)}, "stop_loss"),
        ({"exit": ("close > 999999",), "take_profit_condition": "close > 0"}, "take_profit"),
    ],
)
def test_owner_exit_priority_under_reduce(
    owner_overrides: dict[str, Any], expected_reason: str
) -> None:
    index, breadth = _market(closes=_bull_drop_closes())
    stock = _rising_stock()
    owner = _spec(name="risk-owner", **owner_overrides)
    state = _holding(1000, risk_level="normal", owner_spec=OWNER_PATH)
    out = _step(_book(), state, stock, index, breadth, TRIGGER_IDX, specs=_specs(owner=owner))

    assert out.state.risk_level == "reduce"
    assert out.state.risk_target_shares == 500
    # owner 全退优先：T 日收盘卖全部、原因取原 owner 原因、order_generated 无 shares 差额字段
    price = 10.0 + 0.02 * TRIGGER_IDX
    cost = _sell_cost(price, 1000)
    assert out.state.pending_order is None
    assert out.state.shares == 0
    assert out.state.buy_date is None and out.state.owner_spec is None
    assert out.state.cash == pytest.approx(50_000.0 + 1000 * price - cost)
    assert out.trades == [{
        "date": _ds(TRIGGER_IDX),
        "side": "sell",
        "price": price,
        "shares": 1000,
        "cost": cost,
        "reason": expected_reason,
    }]
    assert out.orders == [{
        "order_date": _ds(TRIGGER_IDX),
        "exec_date": _ds(TRIGGER_IDX),
        "side": "sell",
        "shares": 1000,
        "status": "filled",
        "reason": expected_reason,
    }]
    gen = _events_of(out, "order_generated")[0]
    assert "shares" not in gen
    assert gen == {
        "date": _ds(TRIGGER_IDX),
        "type": "order_generated",
        "order_date": _ds(TRIGGER_IDX),
        "side": "sell",
        "reason": expected_reason,
        "spec_path": OWNER_PATH,
        "risk_level": "reduce",
        "risk_reduce": True,
        "owner_exit_reason": expected_reason,
    }
    # 当日 bull 且 entry 全真；shares(1000) > target(500) 的风控卖单已生成 → latch=True
    assert out.state.latch is True
    assert _events_of(out, "order_filled")[0]["order_date"] == _ds(TRIGGER_IDX)
    assert _events_of(out, "risk_trigger")[0]["target"] == 500


def test_owner_exit_priority_under_clear_and_clear_without_owner() -> None:
    index, breadth = _market(downs=_limit_pattern(overrides={65: 600}))
    stock = _rising_stock()
    book = _book()

    # clear + owner exit：原因仍为 risk_clear，事件附 also_owner_exit=true
    owner_exit = _spec(name="risk-owner", exit=("close > 0",))
    state = _holding(1000, risk_level="normal", owner_spec=OWNER_PATH)
    out = _step(book, state, stock, index, breadth, TRIGGER_IDX, specs=_specs(owner=owner_exit))
    assert out.state.risk_level == "clear"
    assert out.state.risk_target_shares == 0
    price = 10.0 + 0.02 * TRIGGER_IDX
    cost = _sell_cost(price, 1000)
    # clear 在触发日 T 日收盘全卖；原因取 risk_clear，order_generated 无 shares 字段
    assert out.state.pending_order is None
    assert out.state.shares == 0
    assert out.state.buy_date is None and out.state.owner_spec is None
    assert out.state.cash == pytest.approx(50_000.0 + 1000 * price - cost)
    assert out.trades == [{
        "date": _ds(65),
        "side": "sell",
        "price": price,
        "shares": 1000,
        "cost": cost,
        "reason": "risk_clear",
    }]
    assert out.orders == [{
        "order_date": _ds(65),
        "exec_date": _ds(65),
        "side": "sell",
        "shares": 1000,
        "status": "filled",
        "reason": "risk_clear",
    }]
    gen = _events_of(out, "order_generated")[0]
    assert "shares" not in gen
    assert gen == {
        "date": _ds(65),
        "type": "order_generated",
        "order_date": _ds(65),
        "side": "sell",
        "reason": "risk_clear",
        "spec_path": OWNER_PATH,
        "risk_level": "clear",
        "also_owner_exit": True,
        "owner_exit_reason": "exit",
    }
    assert _events_of(out, "risk_trigger")[0]["target"] == 0
    # 当日为 oscillation（stage=None）→ 置位后按原规则当日解除（记录口径）
    assert out.state.latch is False

    # clear 无 owner exit：同样 risk_clear，also_owner_exit=false
    state2 = _holding(1000, risk_level="normal", owner_spec=OWNER_PATH)
    out2 = _step(book, state2, stock, index, breadth, TRIGGER_IDX, specs=_specs())
    assert out2.state.pending_order is None
    assert out2.state.shares == 0
    assert out2.trades == [{
        "date": _ds(65),
        "side": "sell",
        "price": price,
        "shares": 1000,
        "cost": cost,
        "reason": "risk_clear",
    }]
    gen2 = _events_of(out2, "order_generated")[0]
    assert gen2 == {
        "date": _ds(65),
        "type": "order_generated",
        "order_date": _ds(65),
        "side": "sell",
        "reason": "risk_clear",
        "spec_path": OWNER_PATH,
        "risk_level": "clear",
        "also_owner_exit": False,
    }
    assert out2.orders == [{
        "order_date": _ds(65),
        "exec_date": _ds(65),
        "side": "sell",
        "shares": 1000,
        "status": "filled",
        "reason": "risk_clear",
    }]
    assert out2.state.latch is False


def test_owner_exit_at_reduce_target_does_not_set_latch() -> None:
    """shares <= 固定目标时 owner 退出只是原 owner 卖单，不满足 shares>target 的置位条件。"""
    index, breadth = _market(closes=_bull_drop_closes())
    stock = _rising_stock()
    owner_exit = _spec(name="risk-owner", exit=("close > 0",))
    state = _holding(
        500,
        risk_level="reduce",
        risk_target_shares=500,
        risk_calm_days=2,
        latch=False,
        owner_spec=OWNER_PATH,
    )
    out = _step(_book(), state, stock, index, breadth, 66, specs=_specs(owner=owner_exit))
    assert out.state.risk_level == "reduce"
    assert out.state.risk_target_shares == 500
    assert out.state.risk_calm_days == 3
    price66 = 10.0 + 0.02 * 66
    cost66 = _sell_cost(price66, 500)
    assert out.state.pending_order is None
    assert out.state.shares == 0
    assert out.state.buy_date is None and out.state.owner_spec is None
    assert out.state.cash == pytest.approx(50_000.0 + 500 * price66 - cost66)
    assert out.trades == [{
        "date": _ds(66),
        "side": "sell",
        "price": price66,
        "shares": 500,
        "cost": cost66,
        "reason": "exit",
    }]
    assert out.orders == [{
        "order_date": _ds(66),
        "exec_date": _ds(66),
        "side": "sell",
        "shares": 500,
        "status": "filled",
        "reason": "exit",
    }]
    gen = _events_of(out, "order_generated")[0]
    assert gen["reason"] == "exit"
    assert gen["risk_level"] == "reduce"
    assert gen["risk_reduce"] is True
    assert gen["owner_exit_reason"] == "exit"
    assert "shares" not in gen
    assert out.state.latch is False  # 没有实际需要卖出的风险差额 → 不置 latch

    # 次日已空仓：风险仍在 reduce → 目标转为 0 且继续禁买；写 risk_block_buy
    out67 = _step(_book(), out.state, stock, index, breadth, 67, specs=_specs(owner=owner_exit))
    assert out67.state.shares == 0
    assert out67.state.buy_date is None and out67.state.owner_spec is None
    assert out67.state.risk_level == "reduce"
    assert out67.state.risk_target_shares == 0
    assert out67.state.risk_calm_days == 4
    assert out67.state.pending_order is None
    assert out67.trades == [] and out67.orders == []
    assert len(_events_of(out67, "risk_block_buy")) == 1
    assert _events_of(out67, "order_generated") == []


@pytest.mark.parametrize("mode", ["suspended", "limit_down"])
def test_failed_risk_sell_expires_and_retries_next_day(mode: str) -> None:
    closes = [10.0 + 0.02 * i for i in range(N_DAYS)]
    volumes = [100_000.0] * N_DAYS
    if mode == "suspended":
        volumes[65] = 0.0  # 触发日停牌 → 当日收盘风控卖单 expired
    else:
        # 触发日收盘跌停：close[65] <= prev_close(close[64]) * (1 - 9.7%)
        closes[65] = closes[64] * (1.0 - 0.10)
    stock = _stock(closes, volumes=volumes)
    index, breadth = _market(closes=_bull_drop_closes())
    book = _book()
    # stage entry 恒真、owner exit 恒假：隔离「风控卖单被拦截 → 次日重评重试」路径
    specs = {
        SPEC_PATH: _spec(entry=("close > 0",), exit=("close > 999999",)),
        OWNER_PATH: _spec(name="risk-owner", exit=("close > 999999",)),
    }

    out65 = _step(
        book, _holding(1000, risk_level="normal"), stock, index, breadth, 65, specs
    )
    # 触发日 T 日收盘风控卖单被停牌/跌停拦截：expired（0 股、不记成交），持仓/现金不变
    assert out65.trades == []
    assert out65.orders == [{
        "order_date": _ds(65),
        "exec_date": _ds(65),
        "side": "sell",
        "shares": 0,
        "status": "expired",
        "reason": "limit_up_or_suspended",
    }]
    assert out65.state.shares == 1000
    assert out65.state.cash == pytest.approx(50_000.0)
    assert out65.state.buy_date == _ds(60)
    assert out65.state.owner_spec == OWNER_PATH
    assert out65.state.risk_level == "reduce"
    assert out65.state.risk_target_shares == 500
    assert out65.state.risk_calm_days == 0
    assert out65.state.latch is True  # 已生成 shares>target 的风控卖单 → 置 latch
    assert out65.state.pending_order is None
    assert _events_of(out65, "risk_trigger")[0]["target"] == 500
    gen65 = _events_of(out65, "order_generated")[0]
    assert gen65["order_date"] == _ds(65)
    assert gen65["shares"] == 500
    assert gen65["risk_reduce"] is True
    expired65 = _events_of(out65, "order_expired")
    assert expired65 == [{
        "date": _ds(65),
        "type": "order_expired",
        "order_date": _ds(65),
        "side": "sell",
        "reason": "limit_up_or_suspended",
        "order_reason": "risk_reduce",
    }]
    assert _events_of(out65, "order_filled") == []

    # 次日风险仍未恢复且 shares(1000) > target(500) → 收盘重评重新生成新卖单并当日成交
    out66 = _step(book, out65.state, stock, index, breadth, 66, specs)
    price = closes[66]
    cost = _sell_cost(price, 500)
    assert out66.orders == [{
        "order_date": _ds(66),
        "exec_date": _ds(66),
        "side": "sell",
        "shares": 500,
        "status": "filled",
        "reason": "risk_reduce",
    }]
    assert out66.trades == [{
        "date": _ds(66),
        "side": "sell",
        "price": price,
        "shares": 500,
        "cost": cost,
        "reason": "risk_reduce",
    }]
    assert out66.state.shares == 500
    assert out66.state.buy_date == _ds(60)
    assert out66.state.owner_spec == OWNER_PATH
    assert out66.state.cash == pytest.approx(50_000.0 + 500 * price - cost)
    assert out66.state.risk_level == "reduce"
    assert out66.state.risk_target_shares == 500
    assert out66.state.risk_calm_days == 1
    assert out66.state.latch is True
    assert out66.state.pending_order is None
    gen66 = _events_of(out66, "order_generated")[0]
    assert gen66["order_date"] == _ds(66)
    assert gen66["shares"] == 500
    assert gen66["risk_reduce"] is True
    assert _events_of(out66, "order_expired") == []

    # 第 3 日：已到固定目标 500 → 不再卖、不买；目标不按剩余股数重算
    out67 = _step(book, out66.state, stock, index, breadth, 67, specs)
    assert out67.trades == [] and out67.orders == []
    assert out67.state.shares == 500
    assert out67.state.risk_level == "reduce"
    assert out67.state.risk_target_shares == 500
    assert out67.state.risk_calm_days == 2
    assert out67.state.pending_order is None


def test_expired_risk_sell_not_retried_when_state_recovers() -> None:
    closes = [10.0 + 0.02 * i for i in range(N_DAYS)]
    volumes = [100_000.0] * N_DAYS
    volumes[66] = 0.0  # 第 66 日停牌 → 当日风控卖单 expired
    stock = _stock(closes, volumes=volumes)
    index, breadth = _market(closes=_bull_drop_closes())
    state = _holding(
        1000,
        risk_level="reduce",
        risk_target_shares=500,
        risk_calm_days=3,
        latch=True,
    )
    # 第 66 日：raw normal + 恢复条件满足 → calm 3→4，仍 reduce；shares>target → 卖单被停牌拦截
    out66 = _step(_book(), state, stock, index, breadth, 66)
    assert out66.trades == []
    assert out66.orders == [{
        "order_date": _ds(66),
        "exec_date": _ds(66),
        "side": "sell",
        "shares": 0,
        "status": "expired",
        "reason": "limit_up_or_suspended",
    }]
    assert out66.state.shares == 1000
    assert out66.state.cash == pytest.approx(50_000.0)
    assert out66.state.buy_date == _ds(60)
    assert out66.state.owner_spec == OWNER_PATH
    assert out66.state.risk_level == "reduce"
    assert out66.state.risk_target_shares == 500
    assert out66.state.risk_calm_days == 4
    assert out66.state.latch is True
    assert out66.state.pending_order is None
    assert _events_of(out66, "risk_trigger") == []
    assert _events_of(out66, "order_generated")[0]["reason"] == "risk_reduce"
    assert _events_of(out66, "order_generated")[0]["order_date"] == _ds(66)
    assert _events_of(out66, "order_expired")[0]["order_reason"] == "risk_reduce"

    # 第 67 日：第 5 个 calm 日 → normal；被拦的卖单当日作废、不再强制卖（不顺延）
    out67 = _step(_book(), out66.state, stock, index, breadth, 67)
    assert out67.trades == [] and out67.orders == []
    assert out67.state.shares == 1000
    assert out67.state.cash == pytest.approx(50_000.0)
    assert out67.state.buy_date == _ds(60)
    assert out67.state.owner_spec == OWNER_PATH
    assert out67.state.risk_level == "normal"
    assert out67.state.risk_target_shares is None
    assert out67.state.risk_calm_days == 0
    assert out67.state.latch is True  # 原 latch 按原规则：bull & entry 全真 → 保留
    assert out67.state.pending_order is None
    assert _events_of(out67, "risk_trigger") == []
    assert _events_of(out67, "risk_recover") == [
        {"date": _ds(67), "type": "risk_recover", "from": "reduce", "to": "normal"}
    ]
    assert _events_of(out67, "order_generated") == []
    assert _events_of(out67, "order_expired") == []


def test_sell_t_plus_one_expires_then_next_day_close_sell() -> None:
    closes = [10.0 + 0.02 * i for i in range(N_DAYS)]
    stock = _stock(closes)
    index, breadth = _market(closes=_bull_drop_closes())
    book = _book()
    owner_exit = _spec(name="risk-owner", exit=("close > 0",))
    specs = _specs(owner=owner_exit)

    # 今日刚买入 → T+1 不可卖：owner exit 卖单当日 expired，持仓/现金不变
    state = _holding(
        1000,
        buy_date=_ds(66),
        risk_level="normal",
        owner_spec=OWNER_PATH,
    )
    out = _step(book, state, stock, index, breadth, 66, specs)
    assert out.trades == []
    assert out.orders == [{
        "order_date": _ds(66),
        "exec_date": _ds(66),
        "side": "sell",
        "shares": 0,
        "status": "expired",
        "reason": "t_plus_one",
    }]
    assert out.state.shares == 1000
    assert out.state.buy_date == _ds(66)
    assert out.state.owner_spec == OWNER_PATH
    assert out.state.cash == pytest.approx(50_000.0)
    assert out.state.latch is False
    assert out.state.pending_order is None
    assert out.state.risk_level == "normal"
    assert out.state.risk_target_shares is None
    assert out.state.risk_calm_days == 0
    assert _events_of(out, "order_generated")[0]["reason"] == "exit"
    assert _events_of(out, "order_expired") == [{
        "date": _ds(66),
        "type": "order_expired",
        "order_date": _ds(66),
        "side": "sell",
        "reason": "t_plus_one",
        "order_reason": "exit",
    }]
    assert _events_of(out, "order_filled") == [] and _events_of(out, "trade") == []

    # 次一交易日 T+1 解除：重新求值（exit 仍真）并按当日收盘价全部卖出
    out67 = _step(book, out.state, stock, index, breadth, 67, specs)
    price67 = closes[67]
    cost67 = _sell_cost(price67, 1000)
    assert out67.orders == [{
        "order_date": _ds(67),
        "exec_date": _ds(67),
        "side": "sell",
        "shares": 1000,
        "status": "filled",
        "reason": "exit",
    }]
    assert out67.trades == [{
        "date": _ds(67),
        "side": "sell",
        "price": price67,
        "shares": 1000,
        "cost": cost67,
        "reason": "exit",
    }]
    assert out67.state.shares == 0
    assert out67.state.buy_date is None and out67.state.owner_spec is None
    assert out67.state.cash == pytest.approx(50_000.0 + 1000 * price67 - cost67)
    assert out67.state.pending_order is None
    assert out67.state.risk_level == "normal"
    assert _events_of(out67, "order_expired") == []


def test_non_null_pending_order_is_rejected_in_risk_path() -> None:
    """风控/部分卖出旧 pending（含 shares）一律显式拒绝，不执行、不静默清空。"""
    index, breadth = _market(closes=_bull_drop_closes())
    stock = _rising_stock()
    book = _book()
    old_pending = [
        _pending_sell(_ds(64), shares=500),  # 旧版 reduce 差额部分卖
        _pending_sell(_ds(64), reason="risk_clear"),
        _pending_sell(_ds(64), reason="exit", spec_path=SPEC_PATH),
        {
            "order_date": _ds(64),
            "side": "buy",
            "reason": "entry",
            "spec_path": SPEC_PATH,
        },
    ]
    for pending in old_pending:
        state = _holding(1000, pending_order=pending)
        with pytest.raises(ValueError) as excinfo:
            _step(book, state, stock, index, breadth, 65)
        message = str(excinfo.value)
        assert "pending_order" in message
        assert "新建账本" in message
        assert state.pending_order == pending
        assert state.shares == 1000 and state.cash == 50_000.0

    # 空仓 + 旧买单 pending 同样拒绝
    with pytest.raises(ValueError, match="pending_order"):
        _step(
            book,
            _flat(risk_level="normal", pending_order=old_pending[3]),
            stock,
            index,
            breadth,
            65,
        )

    # 旧 pending.shares 的非法值（0/负/浮点/bool/字符串/None/超持股）统一先按 pending 拒绝
    for bad in (0, -100, 1.5, True, "500", None, 2000):
        pending = _pending_sell(_ds(64), shares=500)
        pending["shares"] = bad
        with pytest.raises(ValueError, match="pending_order"):
            _step(book, _holding(1000, pending_order=pending), stock, index, breadth, 65)


def test_intrabar_take_profit_then_risk_updates_without_forced_sell() -> None:
    """盘中止盈先成交清仓；随后风控仍按当日数据评级，但不再强制卖/不生成委托。"""
    index, breadth = _market(closes=_bull_drop_closes())
    stock = _rising_stock()
    owner = _spec(name="risk-owner", take_profit_price="open * 0.5")
    state = _holding(1000, risk_level="normal", owner_spec=OWNER_PATH)
    out = _step(_book(), state, stock, index, breadth, TRIGGER_IDX, specs=_specs(owner=owner))

    open65 = 10.0 + 0.02 * (TRIGGER_IDX - 1)
    cost = _sell_cost(open65, 1000)
    assert out.state.shares == 0
    assert out.state.buy_date is None and out.state.owner_spec is None
    assert out.trades == [{
        "date": _ds(TRIGGER_IDX),
        "side": "sell",
        "price": open65,
        "shares": 1000,
        "cost": cost,
        "reason": "take_profit_price",
    }]
    assert len(_events_of(out, "intrabar_exit")) == 1
    intrabar = _events_of(out, "intrabar_exit")[0]
    assert intrabar["kind"] == "take_profit"
    assert intrabar["price"] == pytest.approx(open65)
    assert intrabar["trigger_price"] == pytest.approx(open65 * 0.5)
    assert out.state.latch is True  # 盘中止盈置位；当日 bull & entry 全真 → 保留
    assert out.orders == []
    assert out.state.pending_order is None  # 已空仓：不再强制卖
    assert out.state.risk_level == "reduce"
    assert out.state.risk_target_shares == 0
    assert out.state.risk_calm_days == 0
    trigger = _events_of(out, "risk_trigger")
    assert len(trigger) == 1 and trigger[0]["target"] == 0 and trigger[0]["level"] == "reduce"
    assert _events_of(out, "order_generated") == []
    assert _events_of(out, "risk_block_buy") == []  # latch=True 已压住买入


def test_risk_uses_truncated_frames_and_ignores_future_rows() -> None:
    closes = _bull_drop_closes()
    index, breadth = _market(closes=closes)
    future_index = index.copy()
    future_index.loc[66:, "market_close"] = 1000.0
    future_breadth = breadth.copy()
    future_breadth.loc[66:, "limit_down_count"] = 600
    stock = _rising_stock()
    book = _book()
    state = _holding(1000, risk_level="normal")

    truncated = _step(book, state, stock, index, breadth, 65)
    full = _step(book, state, stock, index=index, breadth=breadth, i=65, full=True)
    mutated_full = _step(
        book, state, stock, future_index, future_breadth, 65, full=True
    )

    assert truncated.state.risk_level == "reduce"
    assert truncated.state.risk_target_shares == 500
    assert truncated.state.pending_order is None
    # 同日风控卖单已在 65 日收盘成交 500 股（未来行若泄漏会改变仓位/成交）
    assert truncated.state.shares == 500
    assert len(truncated.trades) == 1
    assert truncated.trades[0]["date"] == _ds(65)
    assert truncated.trades[0]["side"] == "sell"
    assert truncated.trades[0]["shares"] == 500
    assert truncated.trades[0]["reason"] == "risk_reduce"
    assert len(truncated.orders) == 1
    assert truncated.orders[0]["order_date"] == _ds(65)
    assert truncated.orders[0]["exec_date"] == _ds(65)
    assert full.state == truncated.state
    assert mutated_full.state == truncated.state
    assert full.trades == truncated.trades and mutated_full.trades == truncated.trades
    assert full.orders == truncated.orders and mutated_full.orders == truncated.orders
    assert full.equity_row == truncated.equity_row
    assert mutated_full.equity_row == truncated.equity_row
    assert mutated_full.events == truncated.events


# =============================================================== 5. run_book / CLI 集成


def test_run_book_risk_end_to_end_partial_sell_retry_clear_and_fifo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    downs = [5] * N_RUN_DAYS
    downs[132] = 250  # -3.2% 且 250 家跌停 → reduce（触发日）
    downs[138] = 600  # 600 家跌停 → clear
    volumes = [1_000_000.0] * N_RUN_DAYS
    volumes[132] = 0.0  # 触发日停牌 → 风控部分卖单当日 expired，次日重评重试
    env = _setup(
        tmp_path,
        monkeypatch,
        index_closes=_run_bull_drop_index_closes(),
        downs=downs,
        stock_volumes=volumes,
    )
    _run_init(env, "rbook")
    book_dir = env.paper_root / "unvalidated" / "rbook"
    closes = env.stock_closes
    spec_path = str(env.spec)

    results: dict[int, dict[str, Any]] = {}
    states: dict[int, PaperState] = {}
    for i in range(130, 140):
        results[i] = _run(env, "rbook", date=_rds(i))
        states[i] = load_state(book_dir)

    # --- 第 130 日：风控 normal；空仓 + bull entry 全真 → T 日收盘买入 7900 股
    r130 = results[130]
    assert r130["noop"] is False
    assert r130["dates"] == [_rds(130)]
    assert r130["risk_enabled"] is True
    assert r130["risk_level"] == "normal"
    assert r130["risk_target_shares"] is None
    assert r130["risk_calm_days"] == 0
    bought = r130["shares"]
    assert bought == 7900
    buy_price = closes[130]
    buy_cost = float(
        trade_cost({"side": "buy", "price": buy_price, "shares": bought})["total"]
    )
    assert r130["trades"] == [{
        "date": _rds(130),
        "side": "buy",
        "price": buy_price,
        "shares": bought,
        "cost": buy_cost,
        "reason": "entry",
    }]
    assert r130["orders"] == [{
        "order_date": _rds(130),
        "exec_date": _rds(130),
        "side": "buy",
        "shares": bought,
        "status": "filled",
        "reason": "entry",
    }]
    assert r130["pending_order"] is None
    state130 = states[130]
    assert state130.buy_date == _rds(130)
    assert state130.owner_spec == spec_path
    assert state130.latch is False
    assert state130.cash == pytest.approx(100_000.0 - bought * buy_price - buy_cost)

    # --- 第 131 日：持有；无委托无成交
    r131 = results[131]
    assert r131["shares"] == bought
    assert r131["trades"] == [] and r131["orders"] == []
    assert r131["risk_level"] == "normal"
    assert r131["pending_order"] is None

    expected_target = risk_reduce_target(bought, 0.5)
    expected_sell = bought - expected_target
    assert expected_target == 3900
    assert expected_sell == 4000

    # --- 第 132 日：-3.2% + 250 跌停 → reduce；停牌 → 4000 股部分卖当日 expired
    r132 = results[132]
    assert r132["risk_level"] == "reduce"
    assert r132["risk_target_shares"] == expected_target
    assert r132["risk_calm_days"] == 0
    assert r132["shares"] == bought
    assert r132["trades"] == []
    assert r132["orders"] == [{
        "order_date": _rds(132),
        "exec_date": _rds(132),
        "side": "sell",
        "shares": 0,
        "status": "expired",
        "reason": "limit_up_or_suspended",
    }]
    assert r132["pending_order"] is None
    state132 = states[132]
    assert state132.risk_level == "reduce"
    assert state132.risk_target_shares == expected_target
    assert state132.latch is False  # 当日 oscillation → stage=None → 原规则当日清 latch
    assert state132.buy_date == _rds(130)
    assert state132.owner_spec == spec_path

    # --- 第 133 日：恢复交易；风险仍 reduce 且 shares>target → 重评生成新卖单并当日收盘成交 4000 股
    r133 = results[133]
    price133 = closes[133]
    cost133 = _sell_cost(price133, expected_sell)
    assert r133["orders"] == [{
        "order_date": _rds(133),
        "exec_date": _rds(133),
        "side": "sell",
        "shares": expected_sell,
        "status": "filled",
        "reason": "risk_reduce",
    }]
    assert r133["trades"] == [{
        "date": _rds(133),
        "side": "sell",
        "price": price133,
        "shares": expected_sell,
        "cost": cost133,
        "reason": "risk_reduce",
    }]
    assert r133["shares"] == expected_target
    assert r133["risk_level"] == "reduce"
    assert r133["risk_target_shares"] == expected_target
    assert r133["risk_calm_days"] == 1
    assert r133["pending_order"] is None
    state133 = states[133]
    assert state133.buy_date == _rds(130)
    assert state133.owner_spec == spec_path
    assert state133.latch is True  # 当日 bull & entry 全真，且生成了 shares>target 的风控卖单

    # --- 第 134/135/136 日：风险态延续、目标固定不重算；已到目标不再卖也不买
    for i in (134, 135, 136):
        r = results[i]
        assert r["shares"] == expected_target
        assert r["risk_level"] == "reduce"
        assert r["risk_target_shares"] == expected_target
        assert r["risk_calm_days"] == i - 132
        assert r["trades"] == [] and r["orders"] == []
        assert r["pending_order"] is None

    # --- 第 137 日：连续 5 个 calm 日 → normal，恢复事件；持仓中无新委托
    r137 = results[137]
    assert r137["risk_level"] == "normal"
    assert r137["risk_target_shares"] is None
    assert r137["risk_calm_days"] == 0
    assert r137["shares"] == expected_target
    assert r137["pending_order"] is None
    assert r137["trades"] == [] and r137["orders"] == []

    # --- 第 138 日：600 跌停 → clear；剩余 3900 股在 T 日收盘按 risk_clear 全卖
    r138 = results[138]
    price138 = closes[138]
    cost138 = _sell_cost(price138, expected_target)
    assert r138["risk_level"] == "clear"
    assert r138["risk_target_shares"] == 0
    assert r138["risk_calm_days"] == 0
    assert r138["shares"] == 0
    assert r138["pending_order"] is None
    assert r138["orders"] == [{
        "order_date": _rds(138),
        "exec_date": _rds(138),
        "side": "sell",
        "shares": expected_target,
        "status": "filled",
        "reason": "risk_clear",
    }]
    assert r138["trades"] == [{
        "date": _rds(138),
        "side": "sell",
        "price": price138,
        "shares": expected_target,
        "cost": cost138,
        "reason": "risk_clear",
    }]
    state138 = states[138]
    assert state138.buy_date is None and state138.owner_spec is None
    assert state138.risk_level == "clear"
    assert state138.risk_target_shares == 0
    assert state138.risk_calm_days == 0
    assert state138.latch is False  # oscillation（stage=None）→ 当日解除
    assert state138.pending_order is None

    # --- 第 139 日：空仓 + 风险仍 clear → 禁买并写 risk_block_buy；无委托无成交
    r139 = results[139]
    assert r139["trades"] == [] and r139["orders"] == []
    assert r139["shares"] == 0
    assert r139["risk_level"] == "clear"
    assert r139["risk_target_shares"] == 0
    assert r139["risk_calm_days"] == 1
    assert r139["pending_order"] is None
    state139 = states[139]
    assert state139.latch is False
    assert state139.buy_date is None and state139.owner_spec is None

    # --- 全量对账：成交 3 笔、委托 4 行（order_date=exec_date 同日）、现金恒等式
    all_trades = [t for i in range(130, 140) for t in results[i]["trades"]]
    assert [
        (t["date"], t["side"], t["shares"], t["reason"]) for t in all_trades
    ] == [
        (_rds(130), "buy", bought, "entry"),
        (_rds(133), "sell", expected_sell, "risk_reduce"),
        (_rds(138), "sell", expected_target, "risk_clear"),
    ]
    expected_cash = 100_000.0 - (bought * buy_price + buy_cost)
    expected_cash += expected_sell * price133 - cost133
    expected_cash += expected_target * price138 - cost138
    assert r139["cash"] == pytest.approx(expected_cash)

    all_orders = [o for i in range(130, 140) for o in results[i]["orders"]]
    assert [
        (o["order_date"], o["exec_date"], o["side"], o["shares"], o["status"], o["reason"])
        for o in all_orders
    ] == [
        (_rds(130), _rds(130), "buy", bought, "filled", "entry"),
        (_rds(132), _rds(132), "sell", 0, "expired", "limit_up_or_suspended"),
        (_rds(133), _rds(133), "sell", expected_sell, "filled", "risk_reduce"),
        (_rds(138), _rds(138), "sell", expected_target, "filled", "risk_clear"),
    ]

    # --- 事件流：trigger / recover / block_buy / 同日 order 事件 / run.risk_level
    events = _read_events(book_dir)
    assert [e for e in events if e["type"] == "error"] == []
    triggers = [e for e in events if e["type"] == "risk_trigger"]
    assert [
        (e["date"], e["from"], e["level"], e["raw_level"], e["target"]) for e in triggers
    ] == [
        (_rds(132), "normal", "reduce", "reduce", expected_target),
        (_rds(138), "normal", "clear", "clear", 0),
    ]
    assert "ret_1d" in triggers[0]["reasons"]
    assert "limit_down_count" in triggers[0]["reasons"]
    assert triggers[1]["reasons"] == ["limit_down_count", "limit_down_ratio"]
    assert set(triggers[0]["metrics"]) == RISK_METRIC_KEYS
    recovers = [e for e in events if e["type"] == "risk_recover"]
    assert recovers == [
        {"date": _rds(137), "type": "risk_recover", "from": "reduce", "to": "normal"}
    ]
    blocks = [e for e in events if e["type"] == "risk_block_buy"]
    assert blocks == [{
        "date": _rds(139),
        "type": "risk_block_buy",
        "risk_level": "clear",
        "stage": spec_path,
        "reason": "risk_state",
    }]
    run_events = [e for e in events if e["type"] == "run"]
    assert [e["date"] for e in run_events] == [_rds(i) for i in range(130, 140)]
    assert [e["risk_level"] for e in run_events] == [
        "normal",
        "normal",
        "reduce",
        "reduce",
        "reduce",
        "reduce",
        "reduce",
        "normal",
        "clear",
        "clear",
    ]
    for event in run_events:
        assert set(event["risk_metrics"]) == RISK_METRIC_KEYS
        assert isinstance(event["risk_reasons"], list)
        json.dumps(event, ensure_ascii=False, allow_nan=False)

    # 订单事件：order_generated 与 order_filled/order_expired 同日；重试按当日新卖单记录
    generated = [e for e in events if e["type"] == "order_generated"]
    assert [(e["date"], e["side"], e["reason"]) for e in generated] == [
        (_rds(130), "buy", "entry"),
        (_rds(132), "sell", "risk_reduce"),
        (_rds(133), "sell", "risk_reduce"),
        (_rds(138), "sell", "risk_clear"),
    ]
    assert all(e["order_date"] == e["date"] for e in generated)
    assert generated[1]["shares"] == expected_sell
    assert generated[1]["risk_reduce"] is True
    assert generated[2]["shares"] == expected_sell
    assert generated[3]["also_owner_exit"] is False
    filled_events = [e for e in events if e["type"] == "order_filled"]
    assert [
        (e["date"], e["order_date"], e["side"], e["shares"], e["reason"])
        for e in filled_events
    ] == [
        (_rds(130), _rds(130), "buy", bought, "entry"),
        (_rds(133), _rds(133), "sell", expected_sell, "risk_reduce"),
        (_rds(138), _rds(138), "sell", expected_target, "risk_clear"),
    ]
    expired_events = [e for e in events if e["type"] == "order_expired"]
    assert expired_events == [{
        "date": _rds(132),
        "type": "order_expired",
        "order_date": _rds(132),
        "side": "sell",
        "reason": "limit_up_or_suspended",
        "order_reason": "risk_reduce",
    }]

    # --- 落盘：book.json 快照、state.json 风控字段、state.pending_order=null、CSV 表头/行数
    book_payload = _read_json(book_dir / "book.json")
    assert book_payload["risk"] == RISK_DICT
    assert book_payload["last_run_date"] == _rds(139)
    assert book_payload["trading_days"] == 10
    state_payload = _read_json(book_dir / "state.json")
    assert set(state_payload) == {
        "cash",
        "shares",
        "buy_date",
        "owner_spec",
        "pending_order",
        "scenario",
        "previous_scenario",
        "streak",
        "latch",
        "risk_level",
        "risk_target_shares",
        "risk_calm_days",
    }
    assert state_payload["pending_order"] is None
    assert state_payload["risk_level"] == "clear"
    assert state_payload["risk_target_shares"] == 0
    assert state_payload["risk_calm_days"] == 1
    assert state_payload["shares"] == 0
    assert state_payload["cash"] == pytest.approx(r139["cash"])
    final_state = states[139]
    assert final_state.risk_level == "clear"
    assert final_state.risk_target_shares == 0
    assert final_state.pending_order is None
    assert final_state.latch is False
    assert final_state.buy_date is None and final_state.owner_spec is None

    equity_df = pd.read_csv(book_dir / "equity.csv")
    assert list(equity_df.columns) == list(EQUITY_COLUMNS)
    assert len(equity_df) == 10
    trades_df = pd.read_csv(book_dir / "trades.csv")
    assert list(trades_df.columns) == list(TRADE_COLUMNS)
    assert len(trades_df) == 3
    orders_df = pd.read_csv(book_dir / "orders.csv")
    assert list(orders_df.columns) == list(ORDER_COLUMNS)
    assert len(orders_df) == 4
    assert list(orders_df["order_date"]) == list(orders_df["exec_date"])
    assert list(orders_df["status"]) == ["filled", "expired", "filled", "filled"]

    # --- stage 2 FIFO 晋级评估：一笔买入拆两次卖出 → 2 笔完整平仓
    info = status_book(env.paper_root, "rbook")
    assert info["promotion"] is not None
    assert info["promotion"]["metrics"]["closed_trades"] == 2
    assert info["state"]["risk_level"] == "clear"
    assert info["state"]["pending_order"] is None
    json.dumps(info, ensure_ascii=False, allow_nan=False)

    # --- 同日 noop 幂等：所有文件字节不变，结果仍带风险摘要
    snapshot = {p.name: p.read_bytes() for p in book_dir.iterdir() if p.is_file()}
    again = _run(env, "rbook", date=_rds(139))
    assert again["noop"] is True
    assert again["dates"] == []
    assert again["risk_enabled"] is True
    assert again["risk_level"] == "clear"
    assert again["risk_target_shares"] == 0
    assert again["risk_calm_days"] == 1
    assert again["pending_order"] is None
    after = {p.name: p.read_bytes() for p in book_dir.iterdir() if p.is_file()}
    assert after == snapshot


def test_run_book_flat_account_risk_blocks_buys_then_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    downs = [5] * N_RUN_DAYS
    downs[130] = 250  # 首日空仓触发 reduce；stage=None（oscillation）→ 无买入候选
    env = _setup(tmp_path, monkeypatch, downs=downs)
    _run_init(env, "flatbook")
    book_dir = env.paper_root / "unvalidated" / "flatbook"
    spec_path = str(env.spec)

    results: dict[int, dict[str, Any]] = {}
    for i in range(130, 137):
        results[i] = _run(env, "flatbook", date=_rds(i))

    # 首日空仓触发：目标 0、不置 latch、不生成委托
    r130 = results[130]
    assert r130["risk_level"] == "reduce"
    assert r130["risk_target_shares"] == 0
    assert r130["risk_calm_days"] == 0
    assert r130["shares"] == 0
    assert r130["pending_order"] is None
    assert r130["orders"] == [] and r130["trades"] == []
    assert load_state(book_dir).latch is False

    # 第 131..134 日：bull + entry 全真但风险 reduce → 每日至多一条 risk_block_buy，无买单
    for i in range(131, 135):
        r = results[i]
        assert r["shares"] == 0
        assert r["risk_level"] == "reduce"
        assert r["risk_target_shares"] == 0
        assert r["risk_calm_days"] == i - 130
        assert r["pending_order"] is None
        assert r["orders"] == [] and r["trades"] == []
        assert load_state(book_dir).latch is False

    # 第 135 日：calm 满 5 → normal；空仓 + latch=false + entry 全真 → 恢复当日即收盘买入
    r135 = results[135]
    assert r135["risk_level"] == "normal"
    assert r135["risk_target_shares"] is None
    assert r135["risk_calm_days"] == 0
    price135 = env.stock_closes[135]
    bought135 = r135["shares"]
    assert bought135 > 0 and bought135 % 100 == 0
    assert r135["pending_order"] is None
    assert r135["trades"] == [{
        "date": _rds(135),
        "side": "buy",
        "price": price135,
        "shares": bought135,
        "cost": float(
            trade_cost({"side": "buy", "price": price135, "shares": bought135})["total"]
        ),
        "reason": "entry",
    }]
    assert r135["orders"] == [{
        "order_date": _rds(135),
        "exec_date": _rds(135),
        "side": "buy",
        "shares": bought135,
        "status": "filled",
        "reason": "entry",
    }]

    # 第 136 日：持有，无新委托/成交；风险保持 normal
    r136 = results[136]
    assert r136["shares"] == bought135
    assert r136["trades"] == [] and r136["orders"] == []
    assert r136["risk_level"] == "normal"
    assert r136["pending_order"] is None

    events = _read_events(book_dir)
    triggers = [e for e in events if e["type"] == "risk_trigger"]
    assert [(e["date"], e["from"], e["level"], e["target"]) for e in triggers] == [
        # 新启用风控的账本 init 状态为 insufficient（未评估/预热），首日直接评级
        (_rds(130), "insufficient", "reduce", 0)
    ]
    recovers = [e for e in events if e["type"] == "risk_recover"]
    assert recovers == [
        {"date": _rds(135), "type": "risk_recover", "from": "reduce", "to": "normal"}
    ]
    blocks = [e for e in events if e["type"] == "risk_block_buy"]
    assert [e["date"] for e in blocks] == [_rds(i) for i in range(131, 135)]
    assert {(e["risk_level"], e["stage"], e["reason"]) for e in blocks} == {
        ("reduce", spec_path, "risk_state")
    }
    generated = [
        (e["date"], e["side"], e["reason"])
        for e in events
        if e["type"] == "order_generated"
    ]
    assert generated == [(_rds(135), "buy", "entry")]
    filled = [e for e in events if e["type"] == "order_filled"]
    assert len(filled) == 1
    assert filled[0]["date"] == filled[0]["order_date"] == _rds(135)
    assert filled[0]["side"] == "buy" and filled[0]["shares"] == bought135
    assert load_state(book_dir).pending_order is None
    assert load_state(book_dir).risk_level == "normal"
    assert load_state(book_dir).risk_target_shares is None


def test_run_book_risk_warmup_config_extends_history_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    risk_dict = copy.deepcopy(RISK_DICT)
    risk_dict["warmup_days"] = 100  # 默认 120 自然日窗口仅约 80+ 交易日 → 必须扩窗
    env = _setup(tmp_path, monkeypatch, risk_dict=risk_dict)
    book = _run_init(env, "warm")
    assert book.risk is not None and book.risk.warmup_days == 100
    book_dir = env.paper_root / "unvalidated" / "warm"

    result = _run(env, "warm", date=_rds(130))
    # 扩窗后风险在第 130 日已过 100 行预热 → normal（若沿用 120 日窗口会一直 insufficient）
    assert result["risk_level"] == "normal"
    assert result["risk_target_shares"] is None
    assert result["pending_order"] is None
    bought = result["shares"]
    assert bought > 0 and bought % 100 == 0
    assert result["orders"] == [{
        "order_date": _rds(130),
        "exec_date": _rds(130),
        "side": "buy",
        "shares": bought,
        "status": "filled",
        "reason": "entry",
    }]
    assert len(result["trades"]) == 1
    assert result["trades"][0]["price"] == pytest.approx(env.stock_closes[130])
    assert _read_json(book_dir / "state.json")["risk_level"] == "normal"
    index_calls = [call for call in env.calls if call["asset"] == "index"]
    assert len(index_calls) == 1
    assert pd.Timestamp(index_calls[0]["start"]) < (
        pd.Timestamp(_rds(130)) - pd.Timedelta(days=120)
    )
    # 风控快照记录了自定义 warmup_days
    assert _read_json(book_dir / "book.json")["risk"]["warmup_days"] == 100
    assert [e for e in _read_events(book_dir) if e["type"] == "risk_trigger"] == []


def test_risk_book_total_nonpositive_hard_fails_while_legacy_tolerates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    totals = [5000] * N_RUN_DAYS
    totals[130] = 0  # 非正 total：阶段 2 账本不读 total，风控必须硬失败
    env = _setup(tmp_path, monkeypatch, totals=totals)

    # 旧账本（未启用风控）照旧可跑（旧行为不在本次改变）
    _run_init(env, "legacy", risk=None)
    legacy = _run(env, "legacy", date=_rds(130))
    assert legacy["noop"] is False
    assert "risk_enabled" not in legacy
    assert "risk_level" not in legacy
    assert legacy["pending_order"] is None
    assert legacy["shares"] > 0 and len(legacy["trades"]) == 1

    # 风控账本：total=0 → run 硬失败，写一条 error 事件，不推进任何账本/CSV/状态
    _run_init(env, "riskbook")
    book_dir = env.paper_root / "unvalidated" / "riskbook"
    with pytest.raises(ValueError, match="total"):
        _run(env, "riskbook", date=_rds(130))

    events = _read_events(book_dir)
    unhandled = unhandled_error_events(events)
    assert len(unhandled) == 1
    assert unhandled[0]["type"] == "error"
    assert unhandled[0]["stage"] == "run"
    assert unhandled[0]["date"] == _rds(130)
    assert "total" in unhandled[0]["message"]
    assert not any(e["type"] == "run" for e in events)
    assert (
        (book_dir / "equity.csv").read_text(encoding="utf-8").strip()
        == ",".join(EQUITY_COLUMNS)
    )
    assert load_book(book_dir).last_run_date is None
    assert load_book(book_dir).trading_days == 0
    state = load_state(book_dir)
    assert state.cash == 100_000.0 and state.shares == 0
    assert state.risk_level == "insufficient"


def test_run_book_uses_book_risk_snapshot_not_reloaded_config_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _setup(tmp_path, monkeypatch, index_closes=_run_bull_drop_index_closes())
    _run_init(env, "snap")
    book_dir = env.paper_root / "unvalidated" / "snap"

    # 建账后把磁盘上的规则改为“随便就 clear”的极端值：存量账本必须继续用 book.json 快照
    hostile = copy.deepcopy(RISK_DICT)
    hostile["reduce"]["limit_down_count_min"] = 0
    hostile["clear"]["limit_down_count_min"] = 0
    env.risk.write_text(json.dumps(hostile), encoding="utf-8")

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("run_book 不应重新读取 risk 规则文件；应使用 book.risk 快照")

    monkeypatch.setattr(paper_mod, "load_risk_config", _boom)
    result = _run(env, "snap", date=_rds(130))
    assert result["risk_level"] == "normal"  # 若误读 hostile 配置会是 clear
    assert result["pending_order"] is None
    # 仍按正常信号在 T 日收盘买入 7900 股（而非被 hostile 配置强制卖出/清仓）
    assert result["shares"] == 7900
    assert result["orders"] == [{
        "order_date": _rds(130),
        "exec_date": _rds(130),
        "side": "buy",
        "shares": 7900,
        "status": "filled",
        "reason": "entry",
    }]
    assert load_book(book_dir).risk == RISK_CFG
    assert [e for e in _read_events(book_dir) if e["type"] == "risk_trigger"] == []


def test_cli_risk_init_run_status_smoke(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    env = _setup(tmp_path, monkeypatch)
    # CLI init 没有 --config-dir（保持既有子命令/参数集）；用 tmp 宽松配置的账本
    # 由 init_book 建好后，经 CLI run/status 验证启用风控时的运行与展示。
    _run_init(env, "clirun")

    rc_run = paper_cli_run(
        [
            "run",
            "--book",
            "clirun",
            "--date",
            _rds(130),
            *_cli_run_args(env),
        ]
    )
    assert rc_run == 0
    run_out = capsys.readouterr().out
    assert "运行完成" in run_out
    assert "成交：1 笔" in run_out
    assert "下一委托：无" in run_out
    assert "不生成次日委托" in run_out
    assert "风控：normal" in run_out

    rc_status = paper_cli_run(
        ["status", "--book", "clirun", "--paper-root", str(env.paper_root)]
    )
    assert rc_status == 0
    status_out = capsys.readouterr().out
    assert "风控状态：normal" in status_out
    assert "晋级评估" in status_out

    book_dir = env.paper_root / "unvalidated" / "clirun"
    assert _read_json(book_dir / "book.json")["risk"] == RISK_DICT
    assert _read_json(book_dir / "state.json")["risk_level"] == "normal"
    events = _read_events(book_dir)
    run_events = [e for e in events if e["type"] == "run"]
    assert len(run_events) == 1 and run_events[0]["risk_level"] == "normal"


def test_risk_enabled_accepts_legacy_state_without_risk_fields() -> None:
    """旧 state.json 无风控字段（risk_level=None）在启用风控的账本上从 None 起评。"""
    index, breadth = _market(closes=_bull_drop_closes())
    stock = _rising_stock()
    state = _holding(1000, risk_level=None)
    out = _step(_book(), state, stock, index, breadth, TRIGGER_IDX)
    assert out.state.risk_level == "reduce"
    assert out.state.risk_target_shares == 500
    assert out.state.latch is True
    trigger = _events_of(out, "risk_trigger")[0]
    assert trigger["from"] is None
    assert trigger["level"] == "reduce"
    assert trigger["target"] == 500
    # 无风控字段的旧 state 从 None 起评；触发 reduce 后当日收盘卖 500 股
    assert out.state.pending_order is None
    assert out.state.shares == 500
    assert len(out.trades) == 1 and out.trades[0]["reason"] == "risk_reduce"
    assert out.trades[0]["shares"] == 500
    assert out.orders == [{
        "order_date": _ds(TRIGGER_IDX),
        "exec_date": _ds(TRIGGER_IDX),
        "side": "sell",
        "shares": 500,
        "status": "filled",
        "reason": "risk_reduce",
    }]
    assert _events_of(out, "order_generated")[0]["shares"] == 500


def test_book_risk_config_parameters_flow_into_step_decision() -> None:
    """reduce_fraction / recovery_days 取 book.risk 快照，不写死 0.5 / 5。"""
    custom_dict = copy.deepcopy(RISK_DICT)
    custom_dict["reduce_fraction"] = 0.25
    custom_dict["recovery_days"] = 2
    custom = risk_config_from_dict(custom_dict)
    index, breadth = _market(closes=_bull_drop_closes())
    stock = _rising_stock()
    book = _book(risk=custom)

    out65 = _step(book, _flat(risk_level="normal"), stock, index, breadth, 65)
    assert out65.state.risk_level == "reduce"
    assert out65.state.risk_target_shares == 0
    assert out65.state.pending_order is None

    out66 = _step(book, out65.state, stock, index, breadth, 66)
    assert out66.state.risk_level == "reduce"
    assert out66.state.risk_calm_days == 1
    assert out66.state.pending_order is None
    assert _events_of(out66, "risk_block_buy")

    out67 = _step(book, out66.state, stock, index, breadth, 67)
    assert out67.state.risk_level == "normal"
    assert out67.state.risk_target_shares is None
    assert out67.state.pending_order is None
    price67 = 10.0 + 0.02 * 67
    bought67 = out67.state.shares
    assert bought67 > 0 and bought67 % 100 == 0
    assert out67.state.buy_date == _ds(67)
    assert out67.trades == [{
        "date": _ds(67),
        "side": "buy",
        "price": price67,
        "shares": bought67,
        "cost": float(
            trade_cost({"side": "buy", "price": price67, "shares": bought67})["total"]
        ),
        "reason": "entry",
    }]
    assert out67.orders == [{
        "order_date": _ds(67),
        "exec_date": _ds(67),
        "side": "buy",
        "shares": bought67,
        "status": "filled",
        "reason": "entry",
    }]
    assert _events_of(out67, "risk_recover") == [
        {"date": _ds(67), "type": "risk_recover", "from": "reduce", "to": "normal"}
    ]

    # reduce_fraction=0.25：持有 400 股 → 目标 300、差额卖 100
    out = _step(
        book,
        _holding(400, risk_level="normal"),
        stock,
        index,
        breadth,
        65,
    )
    assert out.state.risk_target_shares == risk_reduce_target(400, 0.25) == 300
    assert out.state.pending_order is None
    assert out.state.shares == 300
    assert out.orders == [{
        "order_date": _ds(65),
        "exec_date": _ds(65),
        "side": "sell",
        "shares": 100,
        "status": "filled",
        "reason": "risk_reduce",
    }]
    assert out.trades == [{
        "date": _ds(65),
        "side": "sell",
        "price": 10.0 + 0.02 * 65,
        "shares": 100,
        "cost": _sell_cost(10.0 + 0.02 * 65, 100),
        "reason": "risk_reduce",
    }]
    assert _events_of(out, "order_generated")[0]["shares"] == 100
