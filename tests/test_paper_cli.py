"""阶段 2 Task 6 测试：账本存取与 CLI（``bubble/paper.py`` 追加的 IO/CLI 部分）。

全程离线：``tmp_path`` 充当 ``paper_root`` / 配置目录 / 缓存目录；通过
``monkeypatch`` 注入 ``bubble.paper.fetch_daily`` 的假实现；不读写真实
``data/paper`` 与 ``data/derived/breadth_online.csv``。
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest

import bubble.paper as paper_mod
from bubble.cost import trade_cost
from bubble.formula import EXISTING_DEPENDENCIES, EXTERNAL_DEPENDENCIES
from bubble.paper import (
    STATUSES,
    BookConfig,
    ack_error,
    find_book,
    init_book,
    load_book,
    load_state,
    promote_book,
    run_book,
    status_book,
    unhandled_error_events,
)
from bubble.paper import run as paper_cli_run

# 140 个工作日：足够覆盖 ext_start = target - 120 自然日的覆盖校验与 30+ 天预热；
# 第 125 天为首次运行日，之后第 126..136 天可用于补跑 / 上限测试。
N_DAYS = 140
ALL_DATES = pd.bdate_range("2024-01-02", periods=N_DAYS)
FIRST_RUN_IDX = 125
SNAPSHOT = pd.Timestamp("2024-07-31")
CLOSE_STEP = 0.15  # 每日收盘涨幅（足够覆盖双边成本，使 2 日即可满足宽松晋级）

LAX_SCENARIO: dict[str, Any] = {
    "index_ma_window": 2,
    "breadth_up_threshold": 100,
    "limit_down_threshold": 50,
    "false_reversal_lookback_days": 2,
}
STRICT_PROMOTION: dict[str, Any] = {
    "min_trading_days": 60,
    "min_closed_trades": 5,
    "max_drawdown": 0.15,
    "min_annual_over_drawdown": 1.0,
    "min_total_return": 0.0,
}
# 宽松门槛：只保留"总收益>0、年化超额>0、回撤<=1.0、卡玛>=0"这些固定条件
LAX_PROMOTION: dict[str, Any] = {
    "min_trading_days": 0,
    "min_closed_trades": 0,
    "max_drawdown": 1.0,
    "min_annual_over_drawdown": 0.0,
    "min_total_return": 0.0,
}


def _ds(i: int) -> str:
    return f"{ALL_DATES[i]:%Y-%m-%d}"


# --------------------------------------------------------------- 合成夹具


def write_spec(path: Path) -> Path:
    payload = {
        "name": "paper-demo",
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


def make_stock_frame(code: str = "sh600000") -> pd.DataFrame:
    """合成统一列日线：收盘每日 +0.15 上升（覆盖成本后仍有浮盈）；开盘较收盘低 0.30。

    阶段 4 起 paper 在 T 日收盘成交，首日收盘买入后次一交易日上涨即可产生浮盈。
    """
    n = N_DAYS
    close = pd.Series([10.0 + CLOSE_STEP * i for i in range(n)], dtype="float64")
    open_ = close - 0.30
    high = close + 0.05
    low = open_ - 0.05
    prev_close = close.shift(1)
    prev_close.iloc[0] = close.iloc[0]
    return pd.DataFrame({
        "date": ALL_DATES,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": 1_000_000.0,
        "prev_close": prev_close,
        "source": "baostock",
        "snapshot_date": SNAPSHOT,
        "adjust_available": True,
        "is_st": False,
    })


def make_index_frame() -> pd.DataFrame:
    """合成指数日线：每日 +1.0 稳步上行（A 恒真；D 在预热后恒真）。"""
    close = pd.Series([3000.0 + 1.0 * i for i in range(N_DAYS)], dtype="float64")
    prev_close = close.shift(1)
    prev_close.iloc[0] = close.iloc[0]
    return pd.DataFrame({
        "date": ALL_DATES,
        "open": close,
        "high": close + 5.0,
        "low": close - 5.0,
        "close": close,
        "volume": 1_000_000.0,
        "prev_close": prev_close,
        "source": "baostock",
        "snapshot_date": SNAPSHOT,
        "adjust_available": True,
        "is_st": False,
    })


def write_breadth(path: Path, dates: Any = None) -> Path:
    d = ALL_DATES if dates is None else pd.to_datetime(list(dates))
    pd.DataFrame({
        "date": d,
        "up_count": 2000,
        "limit_down_count": 5,
        "total": 5000,
    }).to_csv(path, index=False)
    return path


def make_config_dir(
    parent: Path,
    name: str,
    spec_path: Path,
    *,
    scenario: dict[str, Any] | None = None,
    promotion: dict[str, Any] | None = None,
) -> Path:
    cfg = parent / name
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "state_machine.json").write_text(
        json.dumps(
            {
                "bull": str(spec_path),
                "oscillation": None,
                "bear": None,
                "insufficient": None,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (cfg / "scenario_rules.json").write_text(
        json.dumps(scenario or LAX_SCENARIO), encoding="utf-8"
    )
    (cfg / "promotion.json").write_text(
        json.dumps(promotion or STRICT_PROMOTION), encoding="utf-8"
    )
    return cfg


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    spec = write_spec(tmp_path / "demo.signal.json")
    cfg_lax = make_config_dir(
        tmp_path, "config_lax", spec, promotion=LAX_PROMOTION
    )
    cfg_strict = make_config_dir(
        tmp_path, "config_strict", spec, promotion=STRICT_PROMOTION
    )
    breadth = write_breadth(tmp_path / "breadth.csv")
    online = tmp_path / "breadth_online.csv"  # 不存在：load_combined_breadth 只看历史表
    paper_root = tmp_path / "paper"
    cache_dir = tmp_path / "cache"
    stock = make_stock_frame()
    index = make_index_frame()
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
        spec=spec,
        cfg_lax=cfg_lax,
        cfg_strict=cfg_strict,
        breadth=breadth,
        online=online,
        paper_root=paper_root,
        cache_dir=cache_dir,
        calls=calls,
        stock=stock,
        index=index,
    )


def _init(
    env: SimpleNamespace,
    book_id: str = "b1",
    *,
    cfg: Path | None = None,
    status: str = "unvalidated",
    today: str | None = "2024-07-01",
    capital: float = 100_000.0,
) -> BookConfig:
    return init_book(
        env.paper_root,
        book_id,
        code="sh600000",
        spec_path=env.spec,
        capital=capital,
        status=status,
        config_dir=cfg if cfg is not None else env.cfg_lax,
        today=today,
    )


def _run(env: SimpleNamespace, book_id: str = "b1", **kwargs: Any) -> dict:
    return run_book(
        env.paper_root,
        book_id,
        breadth_history=env.breadth,
        breadth_online=env.online,
        cache_dir=env.cache_dir,
        **kwargs,
    )


def _read_events(book_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (book_dir / "events.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]


# --------------------------------------------------------------- init


def test_init_creates_files_and_rejects_duplicate(env: SimpleNamespace) -> None:
    book = _init(env)
    assert isinstance(book, BookConfig)
    assert book.book_id == "b1"
    assert book.status == "unvalidated"
    assert book.code == "sh600000"
    assert book.index_code == "sh000001"
    assert book.spec_path == str(env.spec)
    assert book.initial_capital == 100_000.0
    assert book.created_date == "2024-07-01"
    assert book.last_run_date is None
    assert book.trading_days == 0
    assert book.promoted_at is None
    assert book.stage_map == {
        "bull": str(env.spec),
        "oscillation": None,
        "bear": None,
        "insufficient": None,
    }
    # 场景配置来自 config_dir/scenario_rules.json（无 formula 时默认 sh000001）
    assert book.scenario_config.index_ma_window == 2
    assert book.scenario_config.breadth_up_threshold == 100
    assert book.scenario_config.limit_down_threshold == 50
    assert book.scenario_config.false_reversal_lookback_days == 2

    book_dir = env.paper_root / "unvalidated" / "b1"
    assert book_dir.is_dir()
    for name in (
        "book.json",
        "state.json",
        "equity.csv",
        "trades.csv",
        "orders.csv",
        "events.jsonl",
    ):
        assert (book_dir / name).is_file(), name

    assert (book_dir / "events.jsonl").read_text(encoding="utf-8") == ""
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

    state = load_state(book_dir)
    assert state.cash == 100_000.0
    assert state.shares == 0
    assert state.buy_date is None
    assert state.owner_spec is None
    assert state.pending_order is None
    assert state.scenario is None
    assert state.previous_scenario is None
    assert state.streak == 0
    assert state.latch is False

    state_json = json.loads((book_dir / "state.json").read_text(encoding="utf-8"))
    assert set(state_json) == {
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
    assert state_json["cash"] == 100_000.0

    loaded = load_book(book_dir)
    assert loaded == book

    # 同一状态重复创建
    with pytest.raises(ValueError, match="已存在"):
        _init(env)
    # 跨状态同名目录（validated / pending_live）→ 拒绝
    for other in ("validated", "pending_live"):
        dup = env.paper_root / other / "b1"
        dup.mkdir(parents=True)
        with pytest.raises(ValueError, match="已存在"):
            _init(env)
        shutil.rmtree(dup)

    # 状态目录互相隔离：同名不同 book_id 可共存
    other_book = _init(env, "b2")
    assert other_book.book_id == "b2"
    assert (env.paper_root / "unvalidated" / "b2").is_dir()


def test_init_rejects_bad_id_capital_and_status(env: SimpleNamespace) -> None:
    bad_ids = ["", "-abc", "_abc", "a b", "a/b", "../evil", "x" * 65, "中文"]
    for bad in bad_ids:
        with pytest.raises(ValueError, match="book_id"):
            _init(env, bad)
    # 64 字符合法
    ok = _init(env, "a" * 64)
    assert ok.book_id == "a" * 64

    for bad_capital in (0, -1.0, float("nan"), float("inf"), True, "100000"):
        with pytest.raises(ValueError):
            init_book(
                env.paper_root,
                "capbad",
                code="sh600000",
                spec_path=env.spec,
                capital=bad_capital,  # type: ignore[arg-type]
                config_dir=env.cfg_lax,
                today="2024-07-01",
            )
    assert not (env.paper_root / "unvalidated" / "capbad").exists()

    with pytest.raises(ValueError):
        _init(env, "badstatus", status="live")

    # 信号定义不存在 → ValueError
    with pytest.raises(ValueError, match="不存在"):
        init_book(
            env.paper_root,
            "nospec",
            code="sh600000",
            spec_path=env.tmp / "missing.signal.json",
            config_dir=env.cfg_lax,
        )


def test_init_formula_spec_uses_calibration_and_default_config(
    tmp_path: Path,
) -> None:
    """默认 config/state_machine.json + 尾盘绝技（带 formula）→ index_code/阈值取口径。"""
    paper_root = tmp_path / "paper"
    book = init_book(
        paper_root,
        "realcfg",
        code="sh600031",
        spec_path="stages/尾盘绝技.signal.json",
        capital=50_000.0,
        today="2024-07-01",
    )
    assert book.index_code == "sh000001"
    assert book.scenario_config.index_ma_window == 5
    assert book.scenario_config.breadth_up_threshold == 1800
    assert book.scenario_config.limit_down_threshold == 15
    assert book.scenario_config.false_reversal_lookback_days == 5
    assert book.stage_map == {
        "bull": "stages/尾盘绝技.signal.json",
        "oscillation": None,
        "bear": None,
        "insufficient": None,
    }
    assert book.promotion.min_trading_days == 60
    assert (paper_root / "unvalidated" / "realcfg" / "book.json").is_file()


def test_init_formula_spec_overrides_index_and_thresholds(
    tmp_path: Path,
) -> None:
    """spec.formula 非空：index_code 与两个广度阈值取公式口径覆盖值。"""
    formula_path = tmp_path / "demo.formula.json"
    formula_path.write_text(
        json.dumps(
            {
                "开仓前提": "演示开仓前提",
                "买入条件": "演示买入条件",
                "止损条件": "演示止损条件",
                "平仓条件": "演示平仓条件",
                "止盈条件": "演示止盈条件",
                "entry_timing": "收盘",
                "signal_depends_on_close": True,
                "calibration": {
                    "index_code": "sz399001",
                    "breadth_up_threshold": 1200,
                    "limit_down_threshold": 8,
                },
                "data_dependencies": (
                    list(EXISTING_DEPENDENCIES) + list(EXTERNAL_DEPENDENCIES)
                ),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    spec_path = tmp_path / "formula.signal.json"
    spec_path.write_text(
        json.dumps(
            {
                "name": "formula-demo",
                "formula": str(formula_path),
                "entry_timing": "收盘",
                "signal_depends_on_close": True,
                "entry": ["close > ma(close, 2)"],
                "exit": ["close < ma(close, 2)"],
                "stop_loss": [],
                "take_profit": {"condition": "high >= 999999"},
                "unevaluated_rules": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    cfg = make_config_dir(
        tmp_path, "config_formula", spec_path, promotion=STRICT_PROMOTION
    )
    book = init_book(
        tmp_path / "paper",
        "fb1",
        code="sh600000",
        spec_path=spec_path,
        config_dir=cfg,
        today="2024-07-01",
    )
    assert book.index_code == "sz399001"
    assert book.scenario_config.breadth_up_threshold == 1200
    assert book.scenario_config.limit_down_threshold == 8
    # 其余场景键仍来自 config_dir/scenario_rules.json
    assert book.scenario_config.index_ma_window == 2
    assert book.scenario_config.false_reversal_lookback_days == 2


def test_init_rejects_bad_state_machine_template(env: SimpleNamespace) -> None:
    bad_cfg = env.tmp / "config_bad"
    bad_cfg.mkdir()
    (bad_cfg / "scenario_rules.json").write_text(
        json.dumps(LAX_SCENARIO), encoding="utf-8"
    )
    (bad_cfg / "promotion.json").write_text(
        json.dumps(STRICT_PROMOTION), encoding="utf-8"
    )
    # 缺少键
    (bad_cfg / "state_machine.json").write_text(
        json.dumps({"bull": None}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="state_machine"):
        _init(env, "badcfg", cfg=bad_cfg)
    # 非 null 路径不存在
    (bad_cfg / "state_machine.json").write_text(
        json.dumps(
            {
                "bull": "stages/does-not-exist.signal.json",
                "oscillation": None,
                "bear": None,
                "insufficient": None,
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="不存在"):
        _init(env, "badcfg", cfg=bad_cfg)


# --------------------------------------------------------------- run


def test_run_one_day_and_idempotent(env: SimpleNamespace) -> None:
    _init(env)
    d1 = _ds(FIRST_RUN_IDX)
    result = _run(env, date=d1)
    assert result["noop"] is False
    assert result["book_id"] == "b1"
    assert result["dates"] == [d1]
    assert result["scenario"] == "bull"
    assert result["stage"] == str(env.spec)
    # 首日即可在 T 日收盘买入；不再"首日只生成次日委托"
    assert result["shares"] > 0
    assert result["shares"] % 100 == 0
    assert result["cash"] >= 0.0 and result["cash"] < 100_000.0
    close1 = 10.0 + CLOSE_STEP * FIRST_RUN_IDX
    assert len(result["trades"]) == 1
    trade = result["trades"][0]
    assert trade["date"] == d1
    assert trade["side"] == "buy" and trade["reason"] == "entry"
    assert trade["price"] == pytest.approx(close1)
    assert trade["shares"] == result["shares"]
    expected_cost = trade_cost(
        {"side": "buy", "price": close1, "shares": result["shares"]}
    )["total"]
    assert trade["cost"] == pytest.approx(expected_cost)
    assert result["cash"] == pytest.approx(
        100_000.0 - result["shares"] * close1 - expected_cost
    )
    assert result["equity"] == pytest.approx(
        result["cash"] + result["shares"] * close1
    )
    assert result["equity"] < 100_000.0  # 首日收盘买入成本
    assert result["orders"] == [{
        "order_date": d1,
        "exec_date": d1,
        "side": "buy",
        "shares": result["shares"],
        "status": "filled",
        "reason": "entry",
    }]
    assert result["pending_order"] is None
    assert result["events_count"] > 0

    # fetch 调用：个股 asset="auto" + 指数 asset="index"，validate=False
    assert len(env.calls) == 2
    assert env.calls[0]["code"] == "sh600000"
    assert env.calls[0]["asset"] == "auto"
    assert env.calls[1]["code"] == "sh000001"
    assert env.calls[1]["asset"] == "index"
    for call in env.calls:
        assert call["validate"] is False
        assert call["source"] == "auto"
        assert call["start"] == "2024-02-26"  # target 2024-06-25 - 120 天
        assert call["end"] == d1
        assert Path(call["cache_dir"]) == env.cache_dir

    book_dir = env.paper_root / "unvalidated" / "b1"
    book = load_book(book_dir)
    assert book.last_run_date == d1
    assert book.trading_days == 1
    state = load_state(book_dir)
    assert state.scenario == "bull"
    assert state.pending_order is None
    assert state.shares == result["shares"]
    assert state.buy_date == d1
    assert state.owner_spec == str(env.spec)
    assert state.cash == pytest.approx(result["cash"])
    assert state.latch is False

    equity_rows = pd.read_csv(book_dir / "equity.csv")
    assert len(equity_rows) == 1
    assert equity_rows.iloc[0]["date"] == d1
    assert equity_rows.iloc[0]["scenario"] == "bull"
    assert equity_rows.iloc[0]["stage"] == str(env.spec)
    assert float(equity_rows.iloc[0]["cash"]) == pytest.approx(result["cash"])
    assert float(equity_rows.iloc[0]["market_value"]) == pytest.approx(
        result["shares"] * close1
    )
    assert float(equity_rows.iloc[0]["equity"]) == pytest.approx(result["equity"])

    events = [
        json.loads(line)
        for line in (book_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert sum(1 for e in events if e["type"] == "run") == 1
    assert [e["type"] for e in events] == [
        "scenario", "order_generated", "order_filled", "trade", "run", "bonus",
    ]
    filled = [e for e in events if e["type"] == "order_filled"]
    assert len(filled) == 1
    assert filled[0]["date"] == filled[0]["order_date"] == d1
    assert filled[0]["side"] == "buy" and filled[0]["shares"] == result["shares"]
    assert [e for e in events if e["type"] == "order_expired"] == []

    snapshot = {p.name: p.read_bytes() for p in book_dir.iterdir()}
    again = _run(env, date=d1)
    assert again["noop"] is True
    assert again["dates"] == []
    assert again["last_run_date"] == d1
    assert again["book_id"] == "b1"
    assert {p.name: p.read_bytes() for p in book_dir.iterdir()} == snapshot


def test_run_without_date_uses_today_and_latest_common_day(
    env: SimpleNamespace,
) -> None:
    _init(env)
    # today 指向周六 2024-06-22：有效目标日取 <= today 的最近共同交易日 2024-06-21
    result = _run(env, today="2024-06-22")
    assert result["noop"] is False
    assert result["dates"] == ["2024-06-21"]
    assert load_book(env.paper_root / "unvalidated" / "b1").last_run_date == "2024-06-21"
    # 同日（周末）再次运行 → 有效目标日等于 last_run_date → noop
    again = _run(env, today="2024-06-22")
    assert again["noop"] is True
    assert again["last_run_date"] == "2024-06-21"


def test_run_default_date_reports_target_covered(env: SimpleNamespace) -> None:
    # 数据覆盖到目标日（today=交易日 2024-06-25）→ target_covered True
    _init(env, "covered")
    covered = _run(env, "covered", today=_ds(FIRST_RUN_IDX))
    assert covered["noop"] is False
    assert covered["target_covered"] is True
    assert covered["dates"] == [_ds(FIRST_RUN_IDX)]
    assert covered["data_end"] == _ds(FIRST_RUN_IDX)
    assert covered["requested_date"] == _ds(FIRST_RUN_IDX)

    # today=2024-06-22（周六）而数据只到 2024-06-21（周五）→ 回落到旧交易日，
    # summary 必须显式标记 target_covered False（数据陈旧可见）
    _init(env, "stale")
    stale = _run(env, "stale", today="2024-06-22")
    assert stale["noop"] is False
    assert stale["target_covered"] is False
    assert stale["dates"] == ["2024-06-21"]
    assert stale["data_end"] == "2024-06-21"
    assert stale["requested_date"] == "2024-06-22"
    # 同日再次运行 → noop 仍保留 target_covered False 与日期信息
    again = _run(env, "stale", today="2024-06-22")
    assert again["noop"] is True
    assert again["target_covered"] is False
    assert again["data_end"] == "2024-06-21"
    assert again["requested_date"] == "2024-06-22"


def test_run_book_passes_cache_dir_none_through(env: SimpleNamespace) -> None:
    _init(env)
    result = run_book(
        env.paper_root,
        "b1",
        date=_ds(FIRST_RUN_IDX),
        breadth_history=env.breadth,
        breadth_online=env.online,
        # 故意省略 cache_dir（默认 None）：必须原样透传给 fetch，不得替换成项目默认缓存目录
    )
    assert result["noop"] is False
    assert len(env.calls) == 2
    for call in env.calls:
        assert call["cache_dir"] is None

    _init(env, "b2")
    env.calls.clear()
    result2 = run_book(
        env.paper_root,
        "b2",
        date=_ds(FIRST_RUN_IDX),
        cache_dir=None,
        breadth_history=env.breadth,
        breadth_online=env.online,
    )
    assert result2["noop"] is False
    assert len(env.calls) == 2
    for call in env.calls:
        assert call["cache_dir"] is None


def test_run_rejects_invalid_date_and_backwards(env: SimpleNamespace) -> None:
    _init(env)
    with pytest.raises(ValueError):
        _run(env, date="2024/06/25")
    with pytest.raises(ValueError):
        _run(env, date="20240699")
    _run(env, date=_ds(FIRST_RUN_IDX))
    with pytest.raises(ValueError, match="不允许倒退重跑"):
        _run(env, date=_ds(FIRST_RUN_IDX - 1))
    # 请求日期晚于最新数据 → 硬失败（落在覆盖容差内 / 远超数据的未来）
    with pytest.raises(ValueError, match="数据尚未覆盖到请求日期"):
        _run(env, date="2024-07-17")
    with pytest.raises(ValueError, match="数据尚未覆盖到请求日期"):
        _run(env, date="2024-12-31")
    book = load_book(env.paper_root / "unvalidated" / "b1")
    assert book.last_run_date == _ds(FIRST_RUN_IDX)
    assert book.trading_days == 1


def test_run_catch_up_two_days(env: SimpleNamespace) -> None:
    _init(env)
    first = _run(env, date=_ds(FIRST_RUN_IDX))
    assert first["dates"] == [_ds(FIRST_RUN_IDX)]
    # 首日收盘买入，随后两日续涨持有（无新委托/成交）
    assert len(first["trades"]) == 1 and first["trades"][0]["side"] == "buy"
    held = first["shares"]
    assert held > 0

    # 跳过第 126 天，直接跑第 127 天 → 自动补跑第 126、127 两天
    second = _run(env, date=_ds(FIRST_RUN_IDX + 2))
    assert second["noop"] is False
    assert second["dates"] == [_ds(FIRST_RUN_IDX + 1), _ds(FIRST_RUN_IDX + 2)]
    assert second["scenario"] == "bull"
    assert second["trades"] == [] and second["orders"] == []
    assert second["shares"] == held
    assert second["equity"] > 100_000.0
    assert second["pending_order"] is None

    book_dir = env.paper_root / "unvalidated" / "b1"
    book = load_book(book_dir)
    assert book.last_run_date == _ds(FIRST_RUN_IDX + 2)
    assert book.trading_days == 3

    equity_df = pd.read_csv(book_dir / "equity.csv")
    assert list(equity_df["date"]) == [
        _ds(FIRST_RUN_IDX),
        _ds(FIRST_RUN_IDX + 1),
        _ds(FIRST_RUN_IDX + 2),
    ]
    trades_df = pd.read_csv(book_dir / "trades.csv")
    assert len(trades_df) == 1
    assert trades_df.iloc[0]["date"] == _ds(FIRST_RUN_IDX)
    assert trades_df.iloc[0]["side"] == "buy"
    assert list(trades_df.columns) == [
        "date",
        "side",
        "price",
        "shares",
        "cost",
        "reason",
    ]
    orders_df = pd.read_csv(book_dir / "orders.csv")
    assert len(orders_df) == 1
    assert orders_df.iloc[0]["order_date"] == _ds(FIRST_RUN_IDX)
    assert orders_df.iloc[0]["exec_date"] == _ds(FIRST_RUN_IDX)
    assert orders_df.iloc[0]["status"] == "filled"
    assert list(orders_df.columns) == [
        "order_date",
        "exec_date",
        "side",
        "shares",
        "status",
        "reason",
    ]
    events = [
        json.loads(line)
        for line in (book_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert sum(1 for e in events if e["type"] == "run") == 3

    # 补跑完成后同日期重跑 → noop
    again = _run(env, date=_ds(FIRST_RUN_IDX + 2))
    assert again["noop"] is True
    assert again["last_run_date"] == _ds(FIRST_RUN_IDX + 2)


def test_hard_failure_missing_breadth_does_not_advance(
    env: SimpleNamespace,
) -> None:
    _init(env)
    _run(env, date=_ds(FIRST_RUN_IDX))
    book_dir = env.paper_root / "unvalidated" / "b1"

    # 广度表缺少第 FIRST_RUN_IDX+1 天
    write_breadth(env.breadth, dates=ALL_DATES[: FIRST_RUN_IDX + 1])
    before = {p.name: p.read_bytes() for p in book_dir.iterdir()}
    events_before = _read_events(book_dir)
    with pytest.raises(ValueError, match=_ds(FIRST_RUN_IDX + 1)):
        _run(env, date=_ds(FIRST_RUN_IDX + 1))
    # 硬失败：不推进 last_run_date、不追加 equity/trades/orders/state/book 行；
    # 仅向 events.jsonl 追加恰好一条 error 事件（Important 2）
    after = {p.name: p.read_bytes() for p in book_dir.iterdir()}
    for name in ("book.json", "state.json", "equity.csv", "trades.csv", "orders.csv"):
        assert after[name] == before[name], name
    assert not (book_dir / ".lock").exists()
    events_after = _read_events(book_dir)
    new_events = events_after[len(events_before):]
    assert len(new_events) == 1
    assert new_events[0]["type"] == "error"
    assert new_events[0]["stage"] == "run"
    assert new_events[0]["date"] == _ds(FIRST_RUN_IDX + 1)
    assert _ds(FIRST_RUN_IDX + 1) in new_events[0]["message"]
    book = load_book(book_dir)
    assert book.last_run_date == _ds(FIRST_RUN_IDX)
    assert book.trading_days == 1
    assert len(pd.read_csv(book_dir / "equity.csv")) == 1
    assert (book_dir / "events.jsonl").read_bytes().startswith(before["events.jsonl"])

    # 补齐广度后重跑成功
    write_breadth(env.breadth)
    result = _run(env, date=_ds(FIRST_RUN_IDX + 1))
    assert result["noop"] is False
    assert result["dates"] == [_ds(FIRST_RUN_IDX + 1)]
    assert load_book(book_dir).last_run_date == _ds(FIRST_RUN_IDX + 1)
    assert load_book(book_dir).trading_days == 2


def test_hard_failure_index_fetch_names_index(env: SimpleNamespace) -> None:
    _init(env)
    orig_fetch = paper_mod.fetch_daily

    def short_index_fetch(code: str, start: str, end: str, **kwargs: Any):
        frame = orig_fetch(code, start, end, **kwargs)
        if kwargs.get("asset") == "index":
            # 指数只返回最近 2 天：既不满足 ext_start 覆盖，也不是"指数"内容问题
            return frame.iloc[-2:].reset_index(drop=True)
        return frame

    paper_mod.fetch_daily = short_index_fetch
    try:
        with pytest.raises(ValueError) as excinfo:
            _run(env, date=_ds(FIRST_RUN_IDX))
    finally:
        paper_mod.fetch_daily = orig_fetch
    msg = str(excinfo.value)
    assert "指数" in msg and "sh000001" in msg
    book = load_book(env.paper_root / "unvalidated" / "b1")
    assert book.last_run_date is None
    assert book.trading_days == 0


def test_catch_up_limit_10_days(env: SimpleNamespace) -> None:
    _init(env)
    _run(env, date=_ds(FIRST_RUN_IDX))

    # 第 126..136 共 11 个交易日 > 上限 10 天
    with pytest.raises(ValueError, match="超过单次补跑上限 10 天") as excinfo:
        _run(env, date=_ds(FIRST_RUN_IDX + 11))
    assert "11" in str(excinfo.value)
    book_dir = env.paper_root / "unvalidated" / "b1"
    book = load_book(book_dir)
    assert book.last_run_date == _ds(FIRST_RUN_IDX)
    assert book.trading_days == 1
    assert len(pd.read_csv(book_dir / "equity.csv")) == 1

    # 恰好 10 天（126..135）允许补跑
    result = _run(env, date=_ds(FIRST_RUN_IDX + 10))
    assert result["noop"] is False
    assert result["dates"] == [
        _ds(FIRST_RUN_IDX + k) for k in range(1, 11)
    ]
    book = load_book(book_dir)
    assert book.last_run_date == _ds(FIRST_RUN_IDX + 10)
    assert book.trading_days == 11
    assert len(pd.read_csv(book_dir / "equity.csv")) == 11


def test_run_rejects_cache_plus_refresh(env: SimpleNamespace) -> None:
    _init(env)
    with pytest.raises(ValueError, match="cache"):
        _run(env, date=_ds(FIRST_RUN_IDX), data_source="cache", refresh=True)
    assert env.calls == []


def test_run_refuses_frozen_book(env: SimpleNamespace) -> None:
    _init(env)
    book_dir = env.paper_root / "unvalidated" / "b1"
    payload = json.loads((book_dir / "book.json").read_text(encoding="utf-8"))
    payload["promoted_at"] = "2024-07-01"
    (book_dir / "book.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="冻结"):
        _run(env, date=_ds(FIRST_RUN_IDX))
    assert env.calls == []


# --------------------------------------------------------------- status / promote


def test_status_and_promote_require_confirm_and_threshold(
    env: SimpleNamespace,
) -> None:
    _init(env, "strict", cfg=env.cfg_strict)
    book_dir = env.paper_root / "unvalidated" / "strict"

    # 尚无净值记录
    info0 = status_book(env.paper_root, "strict")
    assert info0["book"]["book_id"] == "strict"
    assert info0["book"]["status"] == "unvalidated"
    assert info0["state"]["cash"] == 100_000.0
    assert info0["last_equity"] is None
    assert info0["promotion"] is None
    assert info0["note"] == "尚无净值记录"
    assert info0["events_tail"] == []
    json.dumps(info0, ensure_ascii=False, allow_nan=False)

    # 空净值账本不能晋级（即使有 --confirm）
    with pytest.raises(ValueError, match="尚无净值记录"):
        promote_book(
            env.paper_root, "strict", to="validated", confirm=True, today="2024-07-10"
        )

    # 跑 2 天：第 125 天首日收盘买入，第 126 天续涨后权益 > 初始资金，但远未达严格晋级门槛
    _run(env, "strict", date=_ds(FIRST_RUN_IDX))
    second = _run(env, "strict", date=_ds(FIRST_RUN_IDX + 1))
    assert second["shares"] > 0
    assert second["equity"] > 100_000.0

    info = status_book(env.paper_root, "strict")
    assert info["last_equity"]["date"] == _ds(FIRST_RUN_IDX + 1)
    assert info["last_equity"]["equity"] == pytest.approx(second["equity"])
    assert info["last_equity"]["scenario"] == "bull"
    assert info["state"]["shares"] == second["shares"]
    assert info["promotion"] is not None
    assert info["promotion"]["passed"] is False
    assert info["promotion"]["failures"]
    assert info["promotion"]["metrics"]["trading_days"] == 2
    # metrics 中的 inf 已净化成字符串，严格 JSON 可序列化
    assert info["promotion"]["metrics"]["annual_over_drawdown"] == "inf"
    json.dumps(info, ensure_ascii=False, allow_nan=False)
    assert any(e["type"] == "run" for e in info["events_tail"])

    # 无 --confirm → 拒绝（无论指标是否达标）
    with pytest.raises(ValueError, match="--confirm"):
        promote_book(
            env.paper_root, "strict", to="validated", confirm=False, today="2024-07-10"
        )
    with pytest.raises(ValueError, match="--confirm"):
        promote_book(env.paper_root, "strict", to="validated", today="2024-07-10")

    # 有 --confirm 但指标未达标 → 列出失败项
    with pytest.raises(ValueError) as excinfo:
        promote_book(
            env.paper_root, "strict", to="validated", confirm=True, today="2024-07-10"
        )
    message = str(excinfo.value)
    assert "晋级条件未满足" in message
    assert "交易日数不达标" in message
    assert "完整平仓笔数不达标" in message

    # 非法目标 / 非法迁移
    with pytest.raises(ValueError):
        promote_book(env.paper_root, "strict", to="bogus", confirm=True)
    with pytest.raises(ValueError, match="状态迁移"):
        promote_book(
            env.paper_root, "strict", to="pending_live", confirm=True, today="2024-07-10"
        )

    # 未发生复制 / 冻结
    assert not (env.paper_root / "validated" / "strict").exists()
    assert load_book(book_dir).promoted_at is None
    assert load_book(book_dir).status == "unvalidated"


def test_promote_copies_and_freezes_and_pending_live_refuses_run(
    env: SimpleNamespace,
) -> None:
    _init(env, "lax", cfg=env.cfg_lax)
    src = env.paper_root / "unvalidated" / "lax"
    _run(env, "lax", date=_ds(FIRST_RUN_IDX))
    second = _run(env, "lax", date=_ds(FIRST_RUN_IDX + 1))
    assert second["shares"] > 0
    assert second["equity"] > 100_000.0

    info = status_book(env.paper_root, "lax")
    assert info["promotion"]["passed"] is True, info["promotion"]["failures"]
    json.dumps(info, ensure_ascii=False, allow_nan=False)

    # 无 --confirm 拒绝
    with pytest.raises(ValueError, match="--confirm"):
        promote_book(env.paper_root, "lax", to="validated")
    # 不能跳级 unvalidated -> pending_live
    with pytest.raises(ValueError, match="状态迁移"):
        promote_book(env.paper_root, "lax", to="pending_live", confirm=True)

    # unvalidated -> validated 成功：复制快照 + 冻结原账本
    promoted = promote_book(
        env.paper_root, "lax", to="validated", confirm=True, today="2024-07-10"
    )
    dst = env.paper_root / "validated" / "lax"
    assert promoted["book_id"] == "lax"
    assert promoted["from"] == "unvalidated"
    assert promoted["to"] == "validated"
    assert Path(promoted["dst"]) == dst
    assert dst.is_dir()
    assert promoted["metrics"]["trading_days"] == 2
    json.dumps(promoted, ensure_ascii=False, allow_nan=False)

    copy_book = load_book(dst)
    assert copy_book.status == "validated"
    assert copy_book.promoted_at is None
    assert copy_book.last_run_date == _ds(FIRST_RUN_IDX + 1)
    # 快照携带完整台账内容
    assert (dst / "equity.csv").read_bytes() == (src / "equity.csv").read_bytes()
    assert (dst / "trades.csv").read_bytes() == (src / "trades.csv").read_bytes()
    assert (dst / "orders.csv").read_bytes() == (src / "orders.csv").read_bytes()
    # 复制体的 events.jsonl 追加 promoted 事件（含净化后的 metrics）
    copy_events = [
        json.loads(line)
        for line in (dst / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    promoted_events = [e for e in copy_events if e["type"] == "promoted"]
    assert len(promoted_events) == 1
    assert promoted_events[0]["date"] == "2024-07-10"
    assert promoted_events[0]["from"] == "unvalidated"
    assert promoted_events[0]["to"] == "validated"
    assert promoted_events[0]["metrics"]["trading_days"] == 2
    assert promoted_events[0]["metrics"]["annual_over_drawdown"] == "inf"

    # 原账本冻结（status / 路径不变）
    frozen = load_book(src)
    assert frozen.promoted_at == "2024-07-10"
    assert frozen.status == "unvalidated"
    assert frozen.last_run_date == _ds(FIRST_RUN_IDX + 1)

    # find_book / status 解析到活跃的 validated 快照
    found_dir, found_status = find_book(env.paper_root, "lax")
    assert found_dir == dst
    assert found_status == "validated"
    assert status_book(env.paper_root, "lax")["book"]["status"] == "validated"

    # 目标状态与当前相同 → 状态迁移非法
    with pytest.raises(ValueError, match="状态迁移"):
        promote_book(env.paper_root, "lax", to="validated", confirm=True)
    # 目标目录已存在 → 拒绝
    (env.paper_root / "pending_live" / "lax").mkdir(parents=True)
    with pytest.raises(ValueError, match="已存在"):
        promote_book(env.paper_root, "lax", to="pending_live", confirm=True)
    shutil.rmtree(env.paper_root / "pending_live" / "lax")

    # 快照可继续运行（validated 是活跃账本），原冻结账本保持不变
    third = _run(env, "lax", date=_ds(FIRST_RUN_IDX + 2))
    assert third["noop"] is False
    assert third["dates"] == [_ds(FIRST_RUN_IDX + 2)]
    assert load_book(dst).trading_days == 3
    assert load_book(src).trading_days == 2

    # validated -> pending_live：复制并冻结各层原账本
    promoted2 = promote_book(
        env.paper_root, "lax", to="pending_live", confirm=True, today="2024-07-11"
    )
    dst2 = env.paper_root / "pending_live" / "lax"
    assert promoted2["from"] == "validated"
    assert promoted2["to"] == "pending_live"
    assert Path(promoted2["dst"]) == dst2
    assert load_book(dst2).status == "pending_live"
    assert load_book(dst2).promoted_at is None
    assert load_book(dst2).trading_days == 3
    assert load_book(dst).promoted_at == "2024-07-11"
    assert load_book(src).promoted_at == "2024-07-10"

    # pending_live 不运行
    with pytest.raises(ValueError, match="待实盘账本不运行"):
        _run(env, "lax", date=_ds(FIRST_RUN_IDX + 3))
    assert load_book(dst2).last_run_date == _ds(FIRST_RUN_IDX + 2)
    assert not load_book(dst2).promoted_at

    # pending_live 不可再晋级
    with pytest.raises(ValueError, match="状态迁移"):
        promote_book(env.paper_root, "lax", to="pending_live", confirm=True)


def test_promote_pending_live_enforces_threshold_and_empty_gate(
    env: SimpleNamespace,
) -> None:
    """validated -> pending_live 同样必须过晋级门槛（空净值 / 指标不达标均拒绝）。"""
    # 通过函数参数建 validated 账本（CLI 不再暴露 --status），使用严格门槛
    _init(env, "vstrict", cfg=env.cfg_strict, status="validated")
    vdir = env.paper_root / "validated" / "vstrict"
    assert (vdir / "book.json").is_file()

    # 空净值：无 confirm 拒绝；有 confirm 也因"尚无净值记录"拒绝
    with pytest.raises(ValueError, match="--confirm"):
        promote_book(env.paper_root, "vstrict", to="pending_live")
    with pytest.raises(ValueError, match="尚无净值记录"):
        promote_book(
            env.paper_root, "vstrict", to="pending_live", confirm=True, today="2024-07-10"
        )
    assert not (env.paper_root / "pending_live" / "vstrict").exists()
    assert load_book(vdir).promoted_at is None

    # 跑 2 天后仍不满足严格门槛 → pending_live 拒绝并列出失败项
    _run(env, "vstrict", date=_ds(FIRST_RUN_IDX))
    _run(env, "vstrict", date=_ds(FIRST_RUN_IDX + 1))
    with pytest.raises(ValueError) as excinfo:
        promote_book(
            env.paper_root, "vstrict", to="pending_live", confirm=True, today="2024-07-10"
        )
    message = str(excinfo.value)
    assert "晋级条件未满足" in message
    assert "交易日数不达标" in message
    assert "完整平仓笔数不达标" in message
    # 失败后未复制、未冻结
    assert not (env.paper_root / "pending_live" / "vstrict").exists()
    assert load_book(vdir).promoted_at is None
    assert load_book(vdir).status == "validated"


def test_promote_pending_live_rejects_error_event_after_validated(
    env: SimpleNamespace,
) -> None:
    """已晋级 validated 的账本若在后续运行中出现 error 事件，不得晋级 pending_live。"""
    _init(env, "verr", cfg=env.cfg_lax)
    _run(env, "verr", date=_ds(FIRST_RUN_IDX))
    _run(env, "verr", date=_ds(FIRST_RUN_IDX + 1))
    promote_book(
        env.paper_root, "verr", to="validated", confirm=True, today="2024-07-10"
    )
    vdir = env.paper_root / "validated" / "verr"
    with (vdir / "events.jsonl").open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(
            json.dumps(
                {"date": _ds(FIRST_RUN_IDX + 1), "type": "error", "message": "模拟运行错误"},
                ensure_ascii=False,
            )
            + "\n"
        )
    with pytest.raises(ValueError, match="未处理错误事件") as excinfo:
        promote_book(
            env.paper_root, "verr", to="pending_live", confirm=True, today="2024-07-11"
        )
    assert "晋级条件未满足" in str(excinfo.value)
    assert not (env.paper_root / "pending_live" / "verr").exists()
    assert load_book(vdir).promoted_at is None
    assert load_book(vdir).status == "validated"


def test_promote_rejects_error_event_gate(env: SimpleNamespace) -> None:
    _init(env, "errgate", cfg=env.cfg_lax)
    _run(env, "errgate", date=_ds(FIRST_RUN_IDX))
    _run(env, "errgate", date=_ds(FIRST_RUN_IDX + 1))
    src = env.paper_root / "unvalidated" / "errgate"
    assert status_book(env.paper_root, "errgate")["promotion"]["passed"] is True

    with (src / "events.jsonl").open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(
            json.dumps(
                {"date": _ds(FIRST_RUN_IDX + 1), "type": "error", "message": "模拟未处理错误"},
                ensure_ascii=False,
            )
            + "\n"
        )
    with pytest.raises(ValueError, match="未处理错误事件") as excinfo:
        promote_book(
            env.paper_root, "errgate", to="validated", confirm=True, today="2024-07-10"
        )
    assert "晋级条件未满足" in str(excinfo.value)
    assert not (env.paper_root / "validated" / "errgate").exists()
    assert load_book(src).promoted_at is None


# --------------------------------------------------------------- CLI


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


def test_cli_run_error_returns_2(
    env: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = paper_cli_run(["run", "--book", "missing", *_cli_run_args(env)])
    assert rc == 2
    captured = capsys.readouterr()
    assert "错误：" in captured.err

    _init(env)
    # --data-source cache + --refresh 互斥：在取数前拒绝
    rc2 = paper_cli_run(
        [
            "run",
            "--book",
            "b1",
            "--data-source",
            "cache",
            "--refresh",
            *_cli_run_args(env),
        ]
    )
    assert rc2 == 2
    captured2 = capsys.readouterr()
    assert "错误：" in captured2.err and "cache" in captured2.err
    assert env.calls == []

    # argparse 缺必填参数仍为 SystemExit(2)
    with pytest.raises(SystemExit) as excinfo:
        paper_cli_run(["run"])
    assert excinfo.value.code == 2

    # CLI init 不暴露 --status（brief 未列出；避免绕过晋级直接建 validated/pending_live）
    with pytest.raises(SystemExit) as excinfo_init:
        paper_cli_run(
            [
                "init",
                "--book",
                "sneaky",
                "--code",
                "sh600000",
                "--spec",
                "stages/尾盘绝技.signal.json",
                "--status",
                "validated",
                "--paper-root",
                str(env.paper_root),
            ]
        )
    assert excinfo_init.value.code == 2
    assert not (env.paper_root / "validated" / "sneaky").exists()
    assert not (env.paper_root / "unvalidated" / "sneaky").exists()


def _patch_paper_today(monkeypatch: pytest.MonkeyPatch, day: dt.date) -> None:
    """把 ``bubble.paper`` 内 ``dt.date.today()`` 固定到 ``day``（仅测 CLI 默认日期）。"""

    class _FixedDate(dt.date):
        @classmethod
        def today(cls) -> dt.date:
            return cls(day.year, day.month, day.day)

    fake_dt = SimpleNamespace(date=_FixedDate, datetime=dt.datetime)
    monkeypatch.setattr(paper_mod, "dt", fake_dt)


def test_cli_run_warns_when_default_date_data_stale(
    env: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # today=2024-06-22（周六），数据只到 2024-06-21（周五）→ 成功但向 stderr 告警
    _init(env, "cli-stale")
    _patch_paper_today(monkeypatch, dt.date(2024, 6, 22))
    rc = paper_cli_run(["run", "--book", "cli-stale", *_cli_run_args(env)])
    assert rc == 0
    captured = capsys.readouterr()
    assert "运行完成" in captured.out
    assert "告警：最新数据只到 2024-06-21（请求至 2024-06-22）" in captured.err
    assert "可能是非交易日或数据尚未更新" in captured.err
    assert "2024-06-21" in captured.out

    # 同日再次运行（noop）仍输出告警
    rc2 = paper_cli_run(["run", "--book", "cli-stale", *_cli_run_args(env)])
    assert rc2 == 0
    captured2 = capsys.readouterr()
    assert "无操作" in captured2.out
    assert "告警：最新数据只到 2024-06-21（请求至 2024-06-22）" in captured2.err

    # 数据覆盖到目标日（today=2024-06-25 交易日）→ 不告警
    _init(env, "cli-covered")
    _patch_paper_today(monkeypatch, dt.date(2024, 6, 25))
    rc3 = paper_cli_run(["run", "--book", "cli-covered", *_cli_run_args(env)])
    assert rc3 == 0
    captured3 = capsys.readouterr()
    assert "运行完成" in captured3.out
    assert "2024-06-25" in captured3.out
    assert "告警" not in captured3.err


def test_cli_init_run_status_promote_smoke(
    env: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    # CLI init（显式传递 tmp 配置不可行时使用项目默认配置 + 项目内真实 spec）
    rc_init = paper_cli_run(
        [
            "init",
            "--book",
            "cli-real",
            "--code",
            "sh600031",
            "--spec",
            "stages/尾盘绝技.signal.json",
            "--capital",
            "50000",
            "--paper-root",
            str(env.paper_root),
        ]
    )
    assert rc_init == 0
    out = capsys.readouterr().out
    assert "账本已创建" in out and "cli-real" in out
    assert (env.paper_root / "unvalidated" / "cli-real" / "book.json").is_file()
    # 同 book_id 重复 init → CLI 返回 2
    rc_dup = paper_cli_run(
        [
            "init",
            "--book",
            "cli-real",
            "--code",
            "sh600031",
            "--spec",
            "stages/尾盘绝技.signal.json",
            "--paper-root",
            str(env.paper_root),
        ]
    )
    assert rc_dup == 2

    # 使用宽松配置的账本走 CLI run/status/promote 全流程
    _init(env, "cli1", cfg=env.cfg_lax)
    rc_run = paper_cli_run(
        [
            "run",
            "--book",
            "cli1",
            "--date",
            _ds(FIRST_RUN_IDX),
            *_cli_run_args(env),
        ]
    )
    assert rc_run == 0
    run_out = capsys.readouterr().out
    assert "运行完成" in run_out
    assert _ds(FIRST_RUN_IDX) in run_out
    assert "bull" in run_out
    assert "成交：1 笔" in run_out
    assert "下一委托：无" in run_out
    assert "不生成次日委托" in run_out

    # 同日期再跑 → noop，返回 0
    rc_noop = paper_cli_run(
        [
            "run",
            "--book",
            "cli1",
            "--date",
            _ds(FIRST_RUN_IDX),
            *_cli_run_args(env),
        ]
    )
    assert rc_noop == 0
    assert "无操作" in capsys.readouterr().out

    # 再跑一天，产生浮盈后 status / promote
    rc_run2 = paper_cli_run(
        [
            "run",
            "--book",
            "cli1",
            "--date",
            _ds(FIRST_RUN_IDX + 1),
            *_cli_run_args(env),
        ]
    )
    assert rc_run2 == 0
    capsys.readouterr()

    rc_status = paper_cli_run(
        ["status", "--book", "cli1", "--paper-root", str(env.paper_root)]
    )
    assert rc_status == 0
    status_out = capsys.readouterr().out
    assert "账本 cli1" in status_out
    assert "晋级评估：达标" in status_out

    # 未带 --confirm 的 promote → 2
    rc_promote_fail = paper_cli_run(
        [
            "promote",
            "--book",
            "cli1",
            "--to",
            "validated",
            "--paper-root",
            str(env.paper_root),
        ]
    )
    assert rc_promote_fail == 2
    assert "--confirm" in capsys.readouterr().err

    rc_promote = paper_cli_run(
        [
            "promote",
            "--book",
            "cli1",
            "--to",
            "validated",
            "--confirm",
            "--paper-root",
            str(env.paper_root),
        ]
    )
    assert rc_promote == 0
    promote_out = capsys.readouterr().out
    assert "unvalidated -> validated" in promote_out
    assert str(env.paper_root / "validated" / "cli1") in promote_out

    # 新账本尚无净值时 status 仍返回 0
    _init(env, "cli-empty", cfg=env.cfg_lax)
    rc_empty = paper_cli_run(
        ["status", "--book", "cli-empty", "--paper-root", str(env.paper_root)]
    )
    assert rc_empty == 0
    assert "尚无净值记录" in capsys.readouterr().out


def test_paper_module_main_entry(env: SimpleNamespace) -> None:
    assert callable(paper_mod.main)
    assert callable(paper_mod.build_parser)
    # python -m bubble.paper 的 parser 子命令齐全
    parser = paper_mod.build_parser()
    actions = [a for a in parser._actions if a.dest == "command"]
    assert actions and set(actions[0].choices) == {
        "init",
        "run",
        "status",
        "promote",
        "ack-error",
    }
    # STATUSES 未被改动
    assert STATUSES == ("unvalidated", "validated", "pending_live")


# --------------------------------------------------------------- 阶段 2 最终审查修复


def test_qfq_anchor_saved_updated_daily_and_old_book_compatible(
    env: SimpleNamespace,
) -> None:
    """每个成功运行日更新 qfq_anchor；旧 book.json 无该字段 → None；noop 不写 error。"""
    _init(env)
    d1 = _ds(FIRST_RUN_IDX)
    d2 = _ds(FIRST_RUN_IDX + 1)
    book_dir = env.paper_root / "unvalidated" / "b1"

    _run(env, date=d1)
    book1 = load_book(book_dir)
    assert book1.qfq_anchor is not None
    assert book1.qfq_anchor["date"] == d1
    assert book1.qfq_anchor["close_qfq"] == pytest.approx(
        10.0 + CLOSE_STEP * FIRST_RUN_IDX
    )
    payload = json.loads((book_dir / "book.json").read_text(encoding="utf-8"))
    assert payload["qfq_anchor"] == {
        "date": d1,
        "close_qfq": pytest.approx(10.0 + CLOSE_STEP * FIRST_RUN_IDX),
    }
    assert not any(e["type"] == "error" for e in _read_events(book_dir))

    # 同日 noop：不是错误、不新增 error 事件、anchor 不变
    events_before = _read_events(book_dir)
    noop = _run(env, date=d1)
    assert noop["noop"] is True
    assert _read_events(book_dir) == events_before
    assert load_book(book_dir).qfq_anchor == book1.qfq_anchor

    # 次日成功：anchor 逐日更新为 d2 与其 qfq 收盘
    _run(env, date=d2)
    book2 = load_book(book_dir)
    assert book2.qfq_anchor is not None
    assert book2.qfq_anchor["date"] == d2
    assert book2.qfq_anchor["close_qfq"] == pytest.approx(
        10.0 + CLOSE_STEP * (FIRST_RUN_IDX + 1)
    )

    # 兼容旧 book.json：没有 qfq_anchor 字段 → load_book 得到 None
    payload2 = json.loads((book_dir / "book.json").read_text(encoding="utf-8"))
    payload2.pop("qfq_anchor")
    (book_dir / "book.json").write_text(
        json.dumps(payload2, ensure_ascii=False), encoding="utf-8"
    )
    assert load_book(book_dir).qfq_anchor is None


def test_qfq_anchor_drift_guard_blocks_run(env: SimpleNamespace) -> None:
    """历史前复权价整体缩放（疑似除权除息）→ day2 硬失败且不推进、无新行。"""
    _init(env)
    d1 = _ds(FIRST_RUN_IDX)
    d2 = _ds(FIRST_RUN_IDX + 1)
    book_dir = env.paper_root / "unvalidated" / "b1"
    _run(env, date=d1)
    anchor_before = load_book(book_dir).qfq_anchor
    events_before = _read_events(book_dir)

    # 把 d2 之前所有历史价格整体 ×0.5 模拟除权（d1 的 qfq 收盘随之减半）
    mask = env.stock["date"] < pd.Timestamp(d2)
    for col in ("open", "high", "low", "close", "prev_close"):
        env.stock.loc[mask, col] = env.stock.loc[mask, col].astype("float64") * 0.5

    with pytest.raises(
        ValueError, match="前复权基准变动/疑似除权除息，需人工处理"
    ) as excinfo:
        _run(env, date=d2)
    assert "前复权收盘价" in str(excinfo.value)

    book = load_book(book_dir)
    assert book.last_run_date == d1
    assert book.trading_days == 1
    assert book.qfq_anchor == anchor_before
    assert len(pd.read_csv(book_dir / "equity.csv")) == 1
    assert not (book_dir / ".lock").exists()

    new_events = _read_events(book_dir)[len(events_before):]
    assert len(new_events) == 1
    error = new_events[0]
    assert error["type"] == "error"
    assert error["stage"] == "run"
    assert error["date"] == d2
    assert "前复权基准变动/疑似除权除息，需人工处理" in error["message"]


def test_qfq_anchor_missing_date_raises(env: SimpleNamespace) -> None:
    """锚定日在当前 qfq 帧中缺行 → ValueError 点名日期，且记 error 事件。"""
    _init(env)
    d1 = _ds(FIRST_RUN_IDX)
    d2 = _ds(FIRST_RUN_IDX + 1)
    book_dir = env.paper_root / "unvalidated" / "b1"
    _run(env, date=d1)
    payload = json.loads((book_dir / "book.json").read_text(encoding="utf-8"))
    payload["qfq_anchor"] = {"date": "2024-01-02", "close_qfq": 10.0}
    (book_dir / "book.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="锚定日 2024-01-02") as excinfo:
        _run(env, date=d2)
    assert "缺失" in str(excinfo.value)
    assert load_book(book_dir).last_run_date == d1
    errors = [e for e in _read_events(book_dir) if e["type"] == "error"]
    assert len(errors) == 1 and errors[0]["date"] == d2


def test_hard_failure_error_event_status_promote_and_ack_flow(
    env: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    """硬失败写一条 error → status/promote 一致拒绝 → ack-error → 可晋级；再失败再未处理。"""
    _init(env, "errflow", cfg=env.cfg_lax)
    d1 = _ds(FIRST_RUN_IDX)
    d2 = _ds(FIRST_RUN_IDX + 1)
    d3 = _ds(FIRST_RUN_IDX + 2)
    d4 = _ds(FIRST_RUN_IDX + 3)
    book_dir = env.paper_root / "unvalidated" / "errflow"
    _run(env, "errflow", date=d1)
    _run(env, "errflow", date=d2)

    info0 = status_book(env.paper_root, "errflow")
    assert info0["unhandled_errors"] == []
    assert info0["promotion"]["passed"] is True
    assert info0["promotion"]["numeric_passed"] is True
    assert len(info0["promotion"]["checks"]) == 7
    assert info0["promotion"]["checks"][-1] == {
        "key": "no_unhandled_errors",
        "label": "无未处理错误事件",
        "passed": True,
        "actual": 0,
        "threshold": 0,
    }
    json.dumps(info0, ensure_ascii=False, allow_nan=False)

    # 硬失败：广度缺 d3
    write_breadth(env.breadth, dates=ALL_DATES[: FIRST_RUN_IDX + 2])
    protected = ("book.json", "state.json", "equity.csv", "trades.csv", "orders.csv")
    before = {name: (book_dir / name).read_bytes() for name in protected}
    events_before = _read_events(book_dir)
    calls_before = len(env.calls)
    with pytest.raises(ValueError, match=d3):
        _run(env, "errflow", date=d3)
    assert len(env.calls) > calls_before
    for name in protected:
        assert (book_dir / name).read_bytes() == before[name], name
    assert not (book_dir / ".lock").exists()
    new_events = _read_events(book_dir)[len(events_before):]
    assert len(new_events) == 1
    error = new_events[0]
    assert error["type"] == "error"
    assert error["stage"] == "run"
    assert error["date"] == d3
    assert "广度" in error["message"]
    book = load_book(book_dir)
    assert book.last_run_date == d2
    assert book.trading_days == 2
    assert len(pd.read_csv(book_dir / "equity.csv")) == 2

    # status：第 7 项 + passed False + numeric_passed 保留 + failures 提示 ack-error
    info1 = status_book(env.paper_root, "errflow")
    assert len(info1["unhandled_errors"]) == 1
    assert info1["unhandled_errors"][0]["message"] == error["message"]
    promotion = info1["promotion"]
    assert promotion["passed"] is False
    assert promotion["numeric_passed"] is True
    assert [c["key"] for c in promotion["checks"]] == [
        "trading_days",
        "closed_trades",
        "total_return",
        "excess_annual",
        "max_drawdown",
        "annual_over_drawdown",
        "no_unhandled_errors",
    ]
    assert all(c["passed"] is True for c in promotion["checks"][:6])
    assert promotion["checks"][-1] == {
        "key": "no_unhandled_errors",
        "label": "无未处理错误事件",
        "passed": False,
        "actual": 1,
        "threshold": 0,
    }
    assert any(
        "未处理错误事件" in failure and "ack-error" in failure
        for failure in promotion["failures"]
    )
    json.dumps(info1, ensure_ascii=False, allow_nan=False)

    rc_status = paper_cli_run(
        ["status", "--book", "errflow", "--paper-root", str(env.paper_root)]
    )
    assert rc_status == 0
    status_out = capsys.readouterr().out
    assert "未处理错误事件：1 条" in status_out
    assert "ack-error" in status_out
    assert d3 in status_out

    # promote 被拒：列出 error 的 date/message
    with pytest.raises(ValueError, match="未处理错误事件") as excinfo:
        promote_book(
            env.paper_root, "errflow", to="validated", confirm=True, today="2024-07-10"
        )
    assert d3 in str(excinfo.value)
    assert "广度" in str(excinfo.value)
    assert not (env.paper_root / "validated" / "errflow").exists()

    # CLI ack-error：追加 error_ack，返回 0，status/promote 恢复
    rc_ack = paper_cli_run(
        ["ack-error", "--book", "errflow", "--paper-root", str(env.paper_root)]
    )
    assert rc_ack == 0
    ack_out = capsys.readouterr().out
    assert "已确认 1 条" in ack_out
    events_after_ack = _read_events(book_dir)
    assert events_after_ack[-1]["type"] == "error_ack"
    assert len(events_after_ack[-1]["date"]) == 10
    assert unhandled_error_events(events_after_ack) == []
    info2 = status_book(env.paper_root, "errflow")
    assert info2["unhandled_errors"] == []
    assert info2["promotion"]["passed"] is True
    assert info2["promotion"]["numeric_passed"] is True
    assert info2["promotion"]["checks"][-1]["passed"] is True

    # 再次 ack（无未处理错误）：幂等、不追加事件
    ack_again = ack_error(env.paper_root, "errflow", today="2024-07-11")
    assert ack_again["acked"] == 0
    assert _read_events(book_dir) == events_after_ack

    # 晋级成功；复制体不残留 .lock
    promoted = promote_book(
        env.paper_root, "errflow", to="validated", confirm=True, today="2024-07-10"
    )
    assert promoted["from"] == "unvalidated"
    vdir = env.paper_root / "validated" / "errflow"
    assert not (vdir / ".lock").exists()
    assert not (book_dir / ".lock").exists()

    # validated 账本继续运行 d3 成功；d4 再失败 → 又出现未处理 error
    write_breadth(env.breadth)
    ok = _run(env, "errflow", date=d3)
    assert ok["noop"] is False and ok["dates"] == [d3]
    assert load_book(vdir).last_run_date == d3
    write_breadth(env.breadth, dates=ALL_DATES[: FIRST_RUN_IDX + 3])
    with pytest.raises(ValueError, match=d4):
        _run(env, "errflow", date=d4)
    info3 = status_book(env.paper_root, "errflow")
    assert info3["book"]["status"] == "validated"
    assert info3["promotion"]["passed"] is False
    assert len(info3["unhandled_errors"]) == 1
    assert info3["unhandled_errors"][0]["date"] == d4
    assert info3["promotion"]["checks"][-1]["passed"] is False


def test_unhandled_error_events_definition() -> None:
    events = [
        {"date": "2024-01-02", "type": "error", "message": "old"},
        {"date": "2024-01-03", "type": "error_ack"},
        {"date": "2024-01-04", "type": "error", "message": "new"},
        {"date": "2024-01-05", "type": "run"},
    ]
    assert [e["message"] for e in unhandled_error_events(events)] == ["new"]
    # 无 ack：全部 error 都算未处理
    assert len(unhandled_error_events(events[:1])) == 1
    # 最后一次 ack 之后无 error → 空
    assert unhandled_error_events(events[:2]) == []
    assert unhandled_error_events([]) == []


def test_ack_error_without_errors_is_noop(
    env: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    _init(env, "clean")
    book_dir = env.paper_root / "unvalidated" / "clean"
    rc = paper_cli_run(
        ["ack-error", "--book", "clean", "--paper-root", str(env.paper_root)]
    )
    assert rc == 0
    assert "无需确认" in capsys.readouterr().out
    assert _read_events(book_dir) == []
    assert not (book_dir / ".lock").exists()


def test_run_consistency_self_check_rejects_corrupted_ledger(
    env: SimpleNamespace,
) -> None:
    """equity.csv 与 book.last_run_date/trading_days 不一致 → 取数前拒绝并记 error。"""
    # 情形 1：last_run_date 为空但 equity.csv 已有数据行
    _init(env, "bad1")
    bdir1 = env.paper_root / "unvalidated" / "bad1"
    with (bdir1 / "equity.csv").open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(f"{_ds(0)},100000.0,0.0,100000.0,3000.0,bull,\n")
    calls_before = len(env.calls)
    with pytest.raises(
        ValueError, match="账本不一致（可能上次写入中断），需人工核对"
    ):
        _run(env, "bad1", date=_ds(FIRST_RUN_IDX))
    assert len(env.calls) == calls_before
    assert load_book(bdir1).last_run_date is None
    assert not (bdir1 / ".lock").exists()
    errs1 = [e for e in _read_events(bdir1) if e["type"] == "error"]
    assert len(errs1) == 1 and errs1[0]["stage"] == "run"
    assert "账本不一致" in errs1[0]["message"]

    # 情形 2：equity.csv 行数 != trading_days
    _init(env, "bad2")
    bdir2 = env.paper_root / "unvalidated" / "bad2"
    _run(env, "bad2", date=_ds(FIRST_RUN_IDX))
    payload = json.loads((bdir2 / "book.json").read_text(encoding="utf-8"))
    payload["trading_days"] = 2
    (bdir2 / "book.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    calls_before = len(env.calls)
    with pytest.raises(
        ValueError, match="账本不一致（可能上次写入中断），需人工核对"
    ):
        _run(env, "bad2", date=_ds(FIRST_RUN_IDX + 1))
    assert len(env.calls) == calls_before
    assert load_book(bdir2).last_run_date == _ds(FIRST_RUN_IDX)

    # 情形 3：equity.csv 末行日期 != last_run_date
    _init(env, "bad3")
    bdir3 = env.paper_root / "unvalidated" / "bad3"
    _run(env, "bad3", date=_ds(FIRST_RUN_IDX))
    eq = pd.read_csv(bdir3 / "equity.csv")
    eq.loc[eq.index[-1], "date"] = _ds(FIRST_RUN_IDX - 1)
    eq.to_csv(bdir3 / "equity.csv", index=False)
    calls_before = len(env.calls)
    with pytest.raises(
        ValueError, match="账本不一致（可能上次写入中断），需人工核对"
    ):
        _run(env, "bad3", date=_ds(FIRST_RUN_IDX + 1))
    assert len(env.calls) == calls_before


def test_load_state_and_run_reject_old_pending_order(env: SimpleNamespace) -> None:
    """旧 state.json 带非空 pending_order（次日开盘委托）→ 加载/校验显式报错。"""
    _init(env)
    book_dir = env.paper_root / "unvalidated" / "b1"
    state_path = book_dir / "state.json"
    payload = json.loads(state_path.read_text(encoding="utf-8"))
    old_pending = {
        "order_date": _ds(FIRST_RUN_IDX),
        "side": "buy",
        "reason": "entry",
        "spec_path": str(env.spec),
    }
    payload["pending_order"] = old_pending
    state_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(ValueError) as excinfo:
        load_state(book_dir)
    message = str(excinfo.value)
    assert "pending_order" in message
    assert "新建账本" in message
    assert "次日开盘" in message

    # status_book 同样经 load_state 校验 → 明确拒绝，不静默当作无委托
    with pytest.raises(ValueError, match="pending_order"):
        status_book(env.paper_root, "b1")

    # run 在取数/推进前拒绝：不 fetch、不写任何台账、不改变 book/state/CSV
    calls_before = len(env.calls)
    events_before = (book_dir / "events.jsonl").read_bytes()
    with pytest.raises(ValueError, match="pending_order"):
        _run(env, date=_ds(FIRST_RUN_IDX))
    assert len(env.calls) == calls_before
    assert load_book(book_dir).last_run_date is None
    assert load_book(book_dir).trading_days == 0
    assert len(pd.read_csv(book_dir / "equity.csv")) == 0
    assert not (book_dir / ".lock").exists()
    # state.json 保留原样：未被静默清空 pending、未被当作新规则运行
    assert json.loads(state_path.read_text(encoding="utf-8"))["pending_order"] == old_pending
    # 失败发生在 load_state（run inner try 之前）：不追加 error 事件、事件流字节不变
    assert (book_dir / "events.jsonl").read_bytes() == events_before
    assert [e for e in _read_events(book_dir) if e["type"] == "error"] == []


def test_promote_rejects_old_pending_state_without_copy_or_freeze(
    env: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    """旧 state.pending_order 非空：promote 在评估/复制前显式拒绝，不复制不冻结。"""
    _init(env, "oldpend", cfg=env.cfg_lax)
    _run(env, "oldpend", date=_ds(FIRST_RUN_IDX))
    _run(env, "oldpend", date=_ds(FIRST_RUN_IDX + 1))
    src = env.paper_root / "unvalidated" / "oldpend"
    dst_validated = env.paper_root / "validated" / "oldpend"
    state_path = src / "state.json"
    original_state = state_path.read_bytes()
    original_book = (src / "book.json").read_bytes()
    original_events = (src / "events.jsonl").read_bytes()
    payload = json.loads(original_state.decode("utf-8"))
    old_pending = {
        "order_date": _ds(FIRST_RUN_IDX),
        "side": "sell",
        "reason": "exit",
        "spec_path": str(env.spec),
    }
    payload["pending_order"] = old_pending
    state_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    tampered_state = state_path.read_bytes()

    def _assert_pending_error(message: str) -> None:
        assert "pending_order" in message
        assert "次日开盘" in message
        assert "新建账本" in message

    # unvalidated -> validated：直接调用 promote_book 拒绝，无目标目录/无冻结/文件不变
    with pytest.raises(ValueError) as excinfo:
        promote_book(
            env.paper_root, "oldpend", to="validated", confirm=True, today="2024-07-10"
        )
    _assert_pending_error(str(excinfo.value))
    assert not dst_validated.exists()
    assert load_book(src).promoted_at is None
    assert load_book(src).status == "unvalidated"
    assert (src / "book.json").read_bytes() == original_book
    assert state_path.read_bytes() == tampered_state
    assert (src / "events.jsonl").read_bytes() == original_events
    assert not (src / ".lock").exists()

    # CLI promote 同样拒绝并返回 2，不复制/不冻结
    rc = paper_cli_run(
        [
            "promote",
            "--book",
            "oldpend",
            "--to",
            "validated",
            "--confirm",
            "--paper-root",
            str(env.paper_root),
        ]
    )
    assert rc == 2
    captured = capsys.readouterr()
    assert "错误：" in captured.err
    _assert_pending_error(captured.err)
    assert not dst_validated.exists()
    assert load_book(src).promoted_at is None
    assert (src / "events.jsonl").read_bytes() == original_events

    # 恢复合法 state 后正常晋级仍可用（回归正常路径）
    state_path.write_bytes(original_state)
    promoted = promote_book(
        env.paper_root, "oldpend", to="validated", confirm=True, today="2024-07-10"
    )
    assert promoted["from"] == "unvalidated" and promoted["to"] == "validated"
    assert dst_validated.is_dir()
    assert load_book(src).promoted_at == "2024-07-10"
    assert load_book(dst_validated).status == "validated"

    # validated -> pending_live 也必须在 load_state 拒绝旧 pending：无 pending_live/不冻结
    validated_state = (dst_validated / "state.json").read_bytes()
    validated_book = (dst_validated / "book.json").read_bytes()
    validated_events = (dst_validated / "events.jsonl").read_bytes()
    vpayload = json.loads(validated_state.decode("utf-8"))
    vpayload["pending_order"] = old_pending
    (dst_validated / "state.json").write_text(
        json.dumps(vpayload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    dst_live = env.paper_root / "pending_live" / "oldpend"
    with pytest.raises(ValueError) as excinfo2:
        promote_book(
            env.paper_root, "oldpend", to="pending_live", confirm=True, today="2024-07-11"
        )
    _assert_pending_error(str(excinfo2.value))
    assert not dst_live.exists()
    assert load_book(dst_validated).promoted_at is None
    assert (dst_validated / "book.json").read_bytes() == validated_book
    assert (dst_validated / "events.jsonl").read_bytes() == validated_events
    assert not (dst_validated / ".lock").exists()

    # 恢复后 validated -> pending_live 正常；原 validated 冻结
    (dst_validated / "state.json").write_bytes(validated_state)
    promoted_live = promote_book(
        env.paper_root, "oldpend", to="pending_live", confirm=True, today="2024-07-11"
    )
    assert promoted_live["from"] == "validated" and promoted_live["to"] == "pending_live"
    assert dst_live.is_dir()
    assert load_book(dst_validated).promoted_at == "2024-07-11"
    assert load_book(dst_live).status == "pending_live"


def test_book_lock_conflict_and_release(env: SimpleNamespace) -> None:
    """锁文件存在 → 拒绝且不 fetch/不写事件；成功与失败后均清理本进程锁。"""
    _init(env, "locked")
    book_dir = env.paper_root / "unvalidated" / "locked"
    lock = book_dir / ".lock"
    lock.write_text("pid=999\n", encoding="utf-8")
    lock_before = lock.read_bytes()
    events_before = (book_dir / "events.jsonl").read_bytes()

    with pytest.raises(
        ValueError, match="账本正被另一个进程使用（锁文件"
    ) as excinfo:
        _run(env, "locked", date=_ds(FIRST_RUN_IDX))
    assert str(lock) in str(excinfo.value)
    assert env.calls == []
    assert lock.read_bytes() == lock_before  # 不删除他人持有的锁
    assert (book_dir / "events.jsonl").read_bytes() == events_before  # 不写 error

    # promote / ack-error 同样受锁保护，且不写事件、不复制
    with pytest.raises(ValueError, match="账本正被另一个进程使用"):
        promote_book(
            env.paper_root, "locked", to="validated", confirm=True, today="2024-07-10"
        )
    with pytest.raises(ValueError, match="账本正被另一个进程使用"):
        ack_error(env.paper_root, "locked", today="2024-07-10")
    assert not (env.paper_root / "validated" / "locked").exists()
    assert (book_dir / "events.jsonl").read_bytes() == events_before

    # 人工确认后删除残留锁 → 正常运行并释放锁
    lock.unlink()
    result = _run(env, "locked", date=_ds(FIRST_RUN_IDX))
    assert result["noop"] is False
    assert not lock.exists()

    # 失败（广度缺日）后锁也必须被清理
    write_breadth(env.breadth, dates=ALL_DATES[: FIRST_RUN_IDX + 1])
    with pytest.raises(ValueError, match=_ds(FIRST_RUN_IDX + 1)):
        _run(env, "locked", date=_ds(FIRST_RUN_IDX + 1))
    assert not lock.exists()


def test_init_rejects_spec_mismatch_with_stage_map(tmp_path: Path) -> None:
    spec = write_spec(tmp_path / "a.signal.json")
    other = write_spec(tmp_path / "b.signal.json")
    cfg = make_config_dir(tmp_path, "cfg_mismatch", spec)
    with pytest.raises(ValueError, match="stage_map") as excinfo:
        init_book(
            tmp_path / "paper",
            "m1",
            code="sh600000",
            spec_path=other,
            config_dir=cfg,
            today="2024-07-01",
        )
    assert "不一致" in str(excinfo.value)
    assert "实际执行的是 stage_map" in str(excinfo.value)
    assert not (tmp_path / "paper" / "unvalidated" / "m1").exists()

    # bull 为 null：只校验 --spec 本身可用即可建账
    cfg_null = tmp_path / "cfg_null"
    cfg_null.mkdir()
    (cfg_null / "state_machine.json").write_text(
        json.dumps(
            {"bull": None, "oscillation": None, "bear": None, "insufficient": None}
        ),
        encoding="utf-8",
    )
    (cfg_null / "scenario_rules.json").write_text(
        json.dumps(LAX_SCENARIO), encoding="utf-8"
    )
    (cfg_null / "promotion.json").write_text(
        json.dumps(LAX_PROMOTION), encoding="utf-8"
    )
    book = init_book(
        tmp_path / "paper",
        "m2",
        code="sh600000",
        spec_path=other,
        config_dir=cfg_null,
        today="2024-07-01",
    )
    assert book.stage_map["bull"] is None
    assert book.spec_path == str(other)


def test_backwards_date_rejected_before_fetch_with_error_event(
    env: SimpleNamespace,
) -> None:
    _init(env)
    d1 = _ds(FIRST_RUN_IDX)
    d2 = _ds(FIRST_RUN_IDX + 1)
    book_dir = env.paper_root / "unvalidated" / "b1"
    _run(env, date=d2)
    calls_before = len(env.calls)
    with pytest.raises(ValueError, match="不允许倒退重跑"):
        _run(env, date=d1)
    assert len(env.calls) == calls_before  # 不再先 fetch
    assert load_book(book_dir).last_run_date == d2
    assert not (book_dir / ".lock").exists()
    errors = [e for e in _read_events(book_dir) if e["type"] == "error"]
    assert len(errors) == 1
    assert errors[0]["stage"] == "run"
    assert errors[0]["date"] == d1
    assert "不允许倒退重跑" in errors[0]["message"]
