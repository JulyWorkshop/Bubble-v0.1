"""阶段 2 Task 7 测试：连续 5 个交易日离线回放 + 整段回测对账。

覆盖三件事：

1. ``test_five_day_unattended_replay``：合成日线（135 天预热 + 连续 5 个待跑
   交易日，中间安排一日转熊）上连续 5 次 ``run_book(date=第 i 天)``，验证账本
   逐日推进、场景切换事件、权益/成交/委托/状态落盘，以及第 5 天重跑为
   ``noop`` 且所有文件字节不变。
2. ``test_empty_position_on_non_bull_day_has_no_orders``：非牛市日即使 entry
   表达式全真也不产生买单；持仓中切熊市不产生卖单，只有建仓时登记的
   ``owner_spec`` 的 ``exit`` 条件触发后才于 **T 日收盘**卖出。
3. ``test_reconcile_with_engine_on_simple_case``：同一份合成数据分别走
   ``run_book`` 逐日回放（5 天）与 ``evaluate_signals`` + ``engine.run_backtest``
   整段回测（均为 T 日收盘成交），逐笔核对成交 ``date/side/price/shares``
   与逐日/最终权益。

离线约束：全程用 ``tmp_path`` 充当 ``paper_root`` / 配置目录 / 缓存目录 / 广度表，
通过 ``monkeypatch`` 注入 ``bubble.paper.fetch_daily`` 假实现；不联网、不读写真实
``data/paper`` 与 ``data/derived``。

合成时间轴说明：``run_book`` 的预热起点 ``ext_start = 目标日 - max(120, ...)
自然日``，``validate_coverage`` 只容忍首日落后 7 天，故日线必须从目标日前
120 自然日之前开始。这里取 140 个工作日（2023-08-01 起），最后 5 天为待跑
交易日；其前 135 天全部充当预热（远超 brief 要求的 35 天预热）。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest

import bubble.paper as paper_mod
from bubble.adjust import build_qfq_prices
from bubble.cost import DEFAULT_PARAMS, make_cost_hook
from bubble.engine import run_backtest
from bubble.paper import init_book, load_book, load_state, run_book
from bubble.signal import evaluate_expression, evaluate_signals, load_signal_spec

# --------------------------------------------------------------- 时间轴常量
# 140 个工作日：预热 135 天 + 连续 5 个待跑交易日（FIRST_RUN_IDX..FIRST_RUN_IDX+4）
N_DAYS = 140
ALL_DATES = pd.bdate_range("2023-08-01", periods=N_DAYS)
FIRST_RUN_IDX = N_DAYS - 5
PREHEAT_LAST = FIRST_RUN_IDX - 1
SNAPSHOT = pd.Timestamp("2024-02-29")

# 小窗口 / 低阈值场景配置：index 单调上行时 A 恒真、D 在预热后恒真，
# 广度 up_count=2000 >= 100 → B 真，limit_down_count=5 < 50 → C 真 → 牛市。
# 把某日 up_count 压到 50（< 100 → B 假）即可精确地把该日翻成熊市
# （A∧B∧¬C 才是震荡市，故调 B 才能得到 bear）。
LAX_SCENARIO: dict[str, Any] = {
    "index_ma_window": 2,
    "breadth_up_threshold": 100,
    "limit_down_threshold": 50,
    "false_reversal_lookback_days": 2,
}
PROMOTION_CFG: dict[str, Any] = {
    "min_trading_days": 60,
    "min_closed_trades": 5,
    "max_drawdown": 0.15,
    "min_annual_over_drawdown": 1.0,
    "min_total_return": 0.0,
}
UP_OK = 2000  # >= 100 → B 真
UP_LOW = 50  # < 100 → B 假 → 熊市（其余条件均为真时）
DOWN_OK = 5  # < 50 → C 真


def _ds(i: int) -> str:
    return f"{ALL_DATES[i]:%Y-%m-%d}"


# --------------------------------------------------------------- 合成数据夹具


def _write_spec(
    path: Path, *, take_profit_condition: str = "high >= 999999"
) -> Path:
    """写一份最小内联 SignalSpec（无 formula 依赖；timing 逐字 ``收盘``）。"""
    payload = {
        "name": "replay-demo",
        "entry_timing": "收盘",
        "signal_depends_on_close": True,
        "entry": ["close > ma(close, 2)"],
        "exit": ["close < ma(close, 2)"],
        "stop_loss": [],
        "take_profit": {"condition": take_profit_condition},
        "unevaluated_rules": [],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _make_config_dir(parent: Path, name: str, spec_path: Path) -> Path:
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
        json.dumps(LAX_SCENARIO), encoding="utf-8"
    )
    (cfg / "promotion.json").write_text(
        json.dumps(PROMOTION_CFG), encoding="utf-8"
    )
    return cfg


def _stock_frame(
    closes: list[float],
    *,
    opens: list[float] | None = None,
    highs: list[float] | None = None,
    lows: list[float] | None = None,
) -> pd.DataFrame:
    """统一列合成日线（前复权直给：adjust_available=True，价格原样作 *_qfq）。

    缺省：open = close - 0.05，high = max(open, close) + 0.03，
    low = min(open, close) - 0.03，volume 恒为正（不停牌），is_st 恒假。
    """
    assert len(closes) == N_DAYS
    close = pd.Series([float(v) for v in closes], dtype="float64")
    open_ = (
        pd.Series([float(v) for v in opens], dtype="float64")
        if opens is not None
        else close - 0.05
    )
    both = pd.concat([open_, close], axis=1)
    high = (
        pd.Series([float(v) for v in highs], dtype="float64")
        if highs is not None
        else both.max(axis=1) + 0.03
    )
    low = (
        pd.Series([float(v) for v in lows], dtype="float64")
        if lows is not None
        else both.min(axis=1) - 0.03
    )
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


def _make_index_frame() -> pd.DataFrame:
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


def _write_breadth(
    path: Path,
    *,
    up_counts: list[int] | None = None,
    limit_downs: list[int] | None = None,
) -> Path:
    pd.DataFrame({
        "date": ALL_DATES,
        "up_count": up_counts if up_counts is not None else [UP_OK] * N_DAYS,
        "limit_down_count": (
            limit_downs if limit_downs is not None else [DOWN_OK] * N_DAYS
        ),
        "total": 5000,
    }).to_csv(path, index=False)
    return path


def _stage_text(series: pd.Series) -> list[str]:
    """把 equity.csv 的 stage 列转成文本列表（空 stage 读回为 NaN → ""）。

    不用 ``fillna("")``：pandas 3.1 对 float64 列以 str 填充会发 Pandas4Warning，
    在 ``-W error`` 下会升级成异常。
    """
    return ["" if pd.isna(value) else str(value) for value in series]


def _read_events(book_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (book_dir / "events.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]


def _setup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    stock: pd.DataFrame,
    index: pd.DataFrame,
    up_counts: list[int] | None = None,
    limit_downs: list[int] | None = None,
    take_profit_condition: str = "high >= 999999",
) -> SimpleNamespace:
    """建好临时配置 / 广度表 / 缓存目录，并注入假 ``fetch_daily``。"""
    spec = _write_spec(
        tmp_path / "demo.signal.json",
        take_profit_condition=take_profit_condition,
    )
    cfg = _make_config_dir(tmp_path, "config", spec)
    breadth = _write_breadth(
        tmp_path / "breadth.csv", up_counts=up_counts, limit_downs=limit_downs
    )
    online = tmp_path / "breadth_online.csv"  # 不存在：load_combined_breadth 只看历史表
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
        spec=spec,
        cfg=cfg,
        breadth=breadth,
        online=online,
        paper_root=paper_root,
        cache_dir=cache_dir,
        calls=calls,
    )


def _init(env: SimpleNamespace, book_id: str, *, capital: float = 100_000.0) -> Any:
    return init_book(
        env.paper_root,
        book_id,
        code="sh600000",
        spec_path=env.spec,
        capital=capital,
        config_dir=env.cfg,
        today="2024-02-01",
    )


def _run(env: SimpleNamespace, book_id: str, **kwargs: Any) -> dict[str, Any]:
    kwargs.setdefault("breadth_history", env.breadth)
    return run_book(
        env.paper_root,
        book_id,
        breadth_online=env.online,
        cache_dir=env.cache_dir,
        **kwargs,
    )


# =============================================================== 1. 五日回放


def test_five_day_unattended_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """连续 5 次 ``run_book(date=第 i 天)``：逐日落盘、场景切换、重跑 noop。"""
    # 个股每日 +0.02 缓升 → 牛市日 entry 恒真（start 10.0，open = close - 0.05）
    closes = [10.0 + 0.02 * i for i in range(N_DAYS)]
    stock = _stock_frame(closes)
    index = _make_index_frame()
    # 第 3 个运行日（FIRST_RUN_IDX+2）up_count=50 → B 假 → 熊市；其余运行日全为牛市
    up_counts = [UP_OK] * N_DAYS
    up_counts[FIRST_RUN_IDX + 2] = UP_LOW
    env = _setup(
        tmp_path, monkeypatch, stock=stock, index=index, up_counts=up_counts
    )
    _init(env, "replay")

    run_days = [_ds(FIRST_RUN_IDX + k) for k in range(5)]
    results = []
    for day in run_days:
        res = _run(env, "replay", date=day)
        assert res["noop"] is False
        assert res["dates"] == [day]
        results.append(res)

    # 逐日摘要：场景 bull, bull, bear, bull, bull；stage 仅在牛市非空
    assert [r["scenario"] for r in results] == [
        "bull",
        "bull",
        "bear",
        "bull",
        "bull",
    ]
    assert [r["stage"] for r in results] == [
        str(env.spec),
        str(env.spec),
        None,
        str(env.spec),
        str(env.spec),
    ]
    # D1（bull）首日即可在 T 日收盘买入；不再生成次日开盘委托
    assert results[0]["pending_order"] is None
    assert len(results[0]["trades"]) == 1
    buy_trade = results[0]["trades"][0]
    assert buy_trade["date"] == run_days[0]
    assert buy_trade["side"] == "buy" and buy_trade["reason"] == "entry"
    assert buy_trade["price"] == pytest.approx(closes[FIRST_RUN_IDX])
    buy_shares = results[0]["shares"]
    assert buy_shares > 0 and buy_shares % 100 == 0
    assert buy_trade["shares"] == buy_shares
    assert results[0]["orders"] == [{
        "order_date": run_days[0],
        "exec_date": run_days[0],
        "side": "buy",
        "shares": buy_shares,
        "status": "filled",
        "reason": "entry",
    }]
    assert results[0]["equity"] < 100_000.0  # 首日收盘买入成本
    # D2/D3（熊市）/D4/D5：持仓穿越牛→熊切换不产生任何卖单或成交（exit 恒假）
    for res in results[1:]:
        assert res["trades"] == [] and res["orders"] == []
        assert res["shares"] == buy_shares
        assert res["pending_order"] is None

    # ---- 账本文件 ----
    book_dir = env.paper_root / "unvalidated" / "replay"
    assert {p.name for p in book_dir.iterdir() if p.is_file()} == {
        "book.json",
        "state.json",
        "equity.csv",
        "trades.csv",
        "orders.csv",
        "events.jsonl",
    }
    book = load_book(book_dir)
    assert book.last_run_date == run_days[-1]
    assert book.trading_days == 5
    assert book.promoted_at is None

    # equity.csv 恰 5 行、日期连续（预热历史不计入账本）
    equity_df = pd.read_csv(book_dir / "equity.csv")
    assert len(equity_df) == 5
    assert list(equity_df["date"]) == run_days
    assert run_days == [_ds(i) for i in range(FIRST_RUN_IDX, FIRST_RUN_IDX + 5)]
    assert list(equity_df["scenario"]) == [
        "bull",
        "bull",
        "bear",
        "bull",
        "bull",
    ]
    assert _stage_text(equity_df["stage"]) == [
        str(env.spec),
        str(env.spec),
        "",
        str(env.spec),
        str(env.spec),
    ]
    assert equity_df["equity"].to_numpy() == pytest.approx(
        (equity_df["cash"] + equity_df["market_value"]).to_numpy()
    )
    assert results[-1]["equity"] == pytest.approx(float(equity_df["equity"].iloc[-1]))
    assert results[0]["equity"] < 100_000.0
    assert results[-1]["equity"] > 100_000.0

    # events.jsonl：5 条 run 事件 + scenario 首次进入与两次切换 + D1/D2 委托/成交
    events = _read_events(book_dir)
    run_events = [e for e in events if e["type"] == "run"]
    assert len(run_events) == 5
    assert [e["date"] for e in run_events] == run_days
    for pos in (0, 1, 3, 4):
        event = run_events[pos]
        assert event["scenario"] == "bull"
        assert event["stage"] == str(env.spec)
        assert event["A"] is True and event["B"] is True
        assert event["C"] is True and event["D"] is True
        assert event["entry_all"] is True
    bear_event = run_events[2]
    assert bear_event["scenario"] == "bear"
    assert bear_event["A"] is True and bear_event["B"] is False
    assert bear_event["C"] is True and bear_event["D"] is True
    assert bear_event["stage"] is None and bear_event["entry_all"] is None

    scenario_events = [
        (e["date"], e["from"], e["to"])
        for e in events
        if e["type"] == "scenario"
    ]
    assert scenario_events == [
        (run_days[0], None, "bull"),
        (run_days[2], "bull", "bear"),
        (run_days[3], "bear", "bull"),
    ]
    generated = [
        (e["date"], e["side"], e["reason"])
        for e in events
        if e["type"] == "order_generated"
    ]
    assert generated == [(run_days[0], "buy", "entry")]

    # trades.csv / orders.csv 各 1 行（D1 当日收盘成交，order_date=exec_date）
    trades_df = pd.read_csv(book_dir / "trades.csv")
    assert len(trades_df) == 1
    trade_row = trades_df.iloc[0]
    assert trade_row["date"] == run_days[0]
    assert trade_row["side"] == "buy" and trade_row["reason"] == "entry"
    assert int(trade_row["shares"]) == buy_shares
    assert float(trade_row["price"]) == pytest.approx(
        closes[FIRST_RUN_IDX]
    )
    assert float(trade_row["cost"]) > 0.0

    orders_df = pd.read_csv(book_dir / "orders.csv")
    assert len(orders_df) == 1
    order_row = orders_df.iloc[0]
    assert (
        order_row["order_date"],
        order_row["exec_date"],
        order_row["side"],
        order_row["status"],
        order_row["reason"],
    ) == (run_days[0], run_days[0], "buy", "filled", "entry")
    assert int(order_row["shares"]) == buy_shares

    # state.json 合法：严格 JSON（无 NaN/inf）且键集固定，load_state 校验通过
    raw_state = json.loads((book_dir / "state.json").read_text(encoding="utf-8"))
    json.dumps(raw_state, ensure_ascii=False, allow_nan=False)
    assert set(raw_state) == {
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
    state = load_state(book_dir)
    assert state.scenario == "bull"
    assert state.previous_scenario == "bull"
    assert state.streak == 2  # D4、D5 连续两日 bull
    assert state.shares == buy_shares
    assert state.buy_date == run_days[0]
    assert state.owner_spec == str(env.spec)
    assert state.pending_order is None
    assert state.latch is False
    assert float(raw_state["cash"]) == pytest.approx(
        float(equity_df["cash"].iloc[-1])
    )

    # ---- 第 5 天重跑：noop 且所有台账文件字节不变 ----
    snapshot = {p.name: p.read_bytes() for p in book_dir.iterdir() if p.is_file()}
    again = _run(env, "replay", date=run_days[-1])
    assert again["noop"] is True
    assert again["book_id"] == "replay"
    assert again["dates"] == []
    assert again["last_run_date"] == run_days[-1]
    assert again["trades"] == [] and again["orders"] == []
    after = {p.name: p.read_bytes() for p in book_dir.iterdir() if p.is_file()}
    assert after == snapshot
    assert load_book(book_dir).trading_days == 5


# =============================================================== 2. 空仓/切熊


def test_empty_position_on_non_bull_day_has_no_orders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """非牛市日 entry 全真也不买；持仓切熊不卖，直到 owner_spec 条件触发。"""
    # 预热 135 天每日 -0.02 单调下行（close < ma(close,2)，entry 恒假，exit 恒真），
    # 尾部 5 天手工定价：
    #   D1 12.70（↑ entry 真）→ 当日收盘买
    #   D2 12.90（↑ exit 假，继续持有）
    #   D3 13.10（↑ exit 假，且当日转熊：不因场景切换卖）
    #   D4 12.80（↓ exit 真 → 当日收盘卖出，仍熊市）
    #   D5 13.05（↑ entry 真，但已空仓且熊市 stage=None → 不买入）
    closes = [12.50 + 0.02 * (PREHEAT_LAST - i) for i in range(N_DAYS)]
    tail_close = {
        FIRST_RUN_IDX + 0: 12.70,
        FIRST_RUN_IDX + 1: 12.90,
        FIRST_RUN_IDX + 2: 13.10,
        FIRST_RUN_IDX + 3: 12.80,
        FIRST_RUN_IDX + 4: 13.05,
    }
    for idx, value in tail_close.items():
        closes[idx] = value
    stock = _stock_frame(closes)
    index = _make_index_frame()
    # 主广度表：D3、D4、D5 up_count=50 → B 假 → 熊市；D1、D2 为牛市
    up_counts = [UP_OK] * N_DAYS
    up_counts[FIRST_RUN_IDX + 2] = UP_LOW
    up_counts[FIRST_RUN_IDX + 3] = UP_LOW
    up_counts[FIRST_RUN_IDX + 4] = UP_LOW
    env = _setup(
        tmp_path, monkeypatch, stock=stock, index=index, up_counts=up_counts
    )
    # 另一张全天熊市的广度表（供"空仓 + 非牛市日"账本使用）
    breadth_bear = _write_breadth(
        tmp_path / "breadth_always_bear.csv", up_counts=[UP_LOW] * N_DAYS
    )

    days = [_ds(FIRST_RUN_IDX + k) for k in range(5)]
    # 直接对合成日线求表达式真值，作为"entry/exit 确实为真（假）"的对照
    close_cols = {"close": stock["close"]}
    entry_truth = evaluate_expression("close > ma(close, 2)", close_cols)
    exit_truth = evaluate_expression("close < ma(close, 2)", close_cols)
    assert bool(entry_truth.iloc[FIRST_RUN_IDX + 0]) is True  # 12.70 > 12.60
    assert bool(entry_truth.iloc[FIRST_RUN_IDX + 1]) is True  # 12.90 > 12.80
    assert bool(exit_truth.iloc[FIRST_RUN_IDX + 2]) is False  # 13.10 > 13.00
    assert bool(exit_truth.iloc[FIRST_RUN_IDX + 3]) is True  # 12.80 < 12.95
    assert bool(entry_truth.iloc[FIRST_RUN_IDX + 4]) is True  # 13.05 > 12.925

    # ---- (a) 空仓 + 非牛市日：entry 全真也不产生买单 ----
    _init(env, "bear-only")
    for k in range(2):
        part_a = _run(
            env, "bear-only", date=days[k], breadth_history=breadth_bear
        )
        assert part_a["noop"] is False
        assert part_a["dates"] == [days[k]]
        assert part_a["scenario"] == "bear" and part_a["stage"] is None
        assert part_a["trades"] == [] and part_a["orders"] == []
        assert part_a["pending_order"] is None
        assert part_a["shares"] == 0
        assert part_a["equity"] == pytest.approx(100_000.0)

    bear_dir = env.paper_root / "unvalidated" / "bear-only"
    assert len(pd.read_csv(bear_dir / "orders.csv")) == 0
    assert len(pd.read_csv(bear_dir / "trades.csv")) == 0
    bear_equity = pd.read_csv(bear_dir / "equity.csv")
    assert list(bear_equity["date"]) == days[:2]
    assert list(bear_equity["scenario"]) == ["bear", "bear"]
    assert _stage_text(bear_equity["stage"]) == ["", ""]
    bear_events = _read_events(bear_dir)
    assert [
        e for e in bear_events if e["type"] in ("order_generated", "order_filled", "trade")
    ] == []
    bear_runs = [e for e in bear_events if e["type"] == "run"]
    assert [e["date"] for e in bear_runs] == days[:2]
    for event in bear_runs:
        assert event["scenario"] == "bear"
        assert event["B"] is False and event["A"] is True
        assert event["stage"] is None and event["entry_all"] is None
    bear_state = load_state(bear_dir)
    assert bear_state.shares == 0
    assert bear_state.pending_order is None
    assert bear_state.scenario == "bear"

    # ---- (b) 持仓中切熊市：不因场景切换卖，直到 owner_spec 的 exit 触发当日收盘卖 ----
    _init(env, "owner")
    r1 = _run(env, "owner", date=days[0])
    assert r1["scenario"] == "bull" and r1["stage"] == str(env.spec)
    assert r1["pending_order"] is None
    assert len(r1["trades"]) == 1
    buy = r1["trades"][0]
    assert buy["side"] == "buy" and buy["date"] == days[0]
    assert buy["price"] == pytest.approx(closes[FIRST_RUN_IDX])
    held = r1["shares"]
    assert held > 0 and held % 100 == 0 and buy["shares"] == held
    assert r1["orders"] == [{
        "order_date": days[0],
        "exec_date": days[0],
        "side": "buy",
        "shares": held,
        "status": "filled",
        "reason": "entry",
    }]
    assert r1["equity"] < 100_000.0

    # D2（bull）：close 12.90 > ma2 12.80 → exit 假，继续持有
    r2 = _run(env, "owner", date=days[1])
    assert r2["scenario"] == "bull"
    assert r2["trades"] == [] and r2["orders"] == []
    assert r2["shares"] == held and r2["pending_order"] is None

    # D3：切熊市（bull → bear），仍持仓；exit 假（13.10 > ma2 13.00）→ 无卖单/成交/委托
    r3 = _run(env, "owner", date=days[2])
    assert r3["scenario"] == "bear" and r3["stage"] is None
    assert r3["trades"] == [] and r3["orders"] == []
    assert r3["shares"] == held and r3["pending_order"] is None

    # D4：仍在熊市，owner_spec 的 exit 触发（不依赖 stage 映射）→ 当日收盘价卖出
    r4 = _run(env, "owner", date=days[3])
    assert r4["scenario"] == "bear" and r4["stage"] is None
    assert len(r4["trades"]) == 1
    sell = r4["trades"][0]
    assert sell["date"] == days[3] and sell["side"] == "sell"
    assert sell["shares"] == held and sell["reason"] == "exit"
    assert sell["price"] == pytest.approx(closes[FIRST_RUN_IDX + 3])
    assert r4["shares"] == 0 and r4["pending_order"] is None
    assert r4["orders"] == [{
        "order_date": days[3],
        "exec_date": days[3],
        "side": "sell",
        "shares": held,
        "status": "filled",
        "reason": "exit",
    }]
    assert r4["cash"] > 0.0

    # D5：清仓后仍熊市（stage=None）→ 即使 entry 为真也不买；无委托无成交
    r5 = _run(env, "owner", date=days[4])
    assert r5["scenario"] == "bear" and r5["stage"] is None
    assert r5["trades"] == [] and r5["orders"] == []
    assert r5["shares"] == 0 and r5["pending_order"] is None

    owner_dir = env.paper_root / "unvalidated" / "owner"
    trades_df = pd.read_csv(owner_dir / "trades.csv")
    assert list(trades_df["side"]) == ["buy", "sell"]
    assert list(trades_df["date"]) == [days[0], days[3]]
    assert list(trades_df["reason"]) == ["entry", "exit"]
    orders_df = pd.read_csv(owner_dir / "orders.csv")
    assert list(orders_df["order_date"]) == [days[0], days[3]]
    assert list(orders_df["exec_date"]) == [days[0], days[3]]
    assert list(orders_df["side"]) == ["buy", "sell"]
    assert list(orders_df["status"]) == ["filled", "filled"]
    owner_equity = pd.read_csv(owner_dir / "equity.csv")
    assert list(owner_equity["date"]) == days
    assert list(owner_equity["scenario"]) == ["bull", "bull", "bear", "bear", "bear"]
    owner_state = load_state(owner_dir)
    assert owner_state.shares == 0
    assert owner_state.cash > 0.0
    assert owner_state.pending_order is None
    assert owner_state.scenario == "bear"
    owner_events = _read_events(owner_dir)
    # 全程仅 2 次 order_generated：D1 买（entry）、D4 卖（exit）；D3 切熊当日无委托
    generated = [
        (e["date"], e["side"], e["reason"])
        for e in owner_events
        if e["type"] == "order_generated"
    ]
    assert generated == [(days[0], "buy", "entry"), (days[3], "sell", "exit")]
    filled = [
        (e["date"], e["order_date"], e["side"], e["reason"])
        for e in owner_events
        if e["type"] == "order_filled"
    ]
    assert filled == [
        (days[0], days[0], "buy", "entry"),
        (days[3], days[3], "sell", "exit"),
    ]
    assert [e for e in owner_events if e["type"] == "order_expired"] == []
    switched = [
        (e["date"], e["from"], e["to"])
        for e in owner_events
        if e["type"] == "scenario"
    ]
    assert switched == [
        (days[0], None, "bull"),
        (days[2], "bull", "bear"),
    ]


# =============================================================== 3. 引擎对账


def test_reconcile_with_engine_on_simple_case(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同一合成数据：``run_book`` 5 日逐日回放 vs ``run_backtest`` 整段回测对账。

    双方均为阶段 4 口径：T 日收盘价成交、T+1、无次日 pending。覆盖范围声明：
    **仅覆盖无停牌 / 涨跌停阻塞且成本不触发手数差的样本**——volume 恒为正、
    收盘价相对前收涨跌幅 < 3%（远离 ±9.7% 主板阈值）、spec 不设
    ``take_profit_price`` / ``stop_loss_price`` 且 ``take_profit_condition`` 恒假，
    因此纸面账本"含买入成本后现金不为负的最大整手"（``paper._buy_cost``）与
    ``engine._buy`` 的 ``floor(cash / (price * 100)) * 100`` 给出相同手数
    （见下方手数说明）。
    """
    # 预热 135 天：close 每日 -0.027 单调下行 → close < ma(close,2)，entry 恒假，
    # evaluate_signals 状态机在预热段始终 position=False（signal 全 0）→ 整段
    # 回测与"新账本只从 D1 起跑"的纸面账本在 D1 收盘决策前同为 100% 现金、空仓。
    closes = [12.30 + 0.027 * (PREHEAT_LAST - i) for i in range(N_DAYS)]
    opens = [c - 0.05 for c in closes]
    highs = [c + 0.03 for c in closes]
    lows = [min(o, c) - 0.03 for o, c in zip(opens, closes)]
    # 尾部 5 天手工定价（全部在 T 日收盘成交；D1..D5 signal = [1, 0, 0, 1, 0]）：
    #   D1 12.53 > ma2 12.415 → entry 真 → 收盘买 7900 股
    #   D2 12.30 < ma2 12.415 → exit 真 → 收盘卖 7900 股
    #   D3 12.18 < ma2 12.24  → 空仓且 entry 假 → 无交易
    #   D4 12.20 > ma2 12.19  → entry 真 → 收盘买 7900 股（现金 97,347.82 足够）
    #   D5 12.05 < ma2 12.125 → exit 真 → 收盘卖 7900 股
    tail_closes = {
        FIRST_RUN_IDX + 0: 12.53,
        FIRST_RUN_IDX + 1: 12.30,
        FIRST_RUN_IDX + 2: 12.18,
        FIRST_RUN_IDX + 3: 12.20,
        FIRST_RUN_IDX + 4: 12.05,
    }
    for idx, value in tail_closes.items():
        closes[idx] = value
        opens[idx] = value - 0.05
        highs[idx] = max(opens[idx], value) + 0.03
        lows[idx] = min(opens[idx], value) - 0.03
    stock = _stock_frame(closes, opens=opens, highs=highs, lows=lows)
    index = _make_index_frame()
    env = _setup(tmp_path, monkeypatch, stock=stock, index=index)
    _init(env, "reconcile")

    days = [_ds(FIRST_RUN_IDX + k) for k in range(5)]
    paper_results = [_run(env, "reconcile", date=day) for day in days]
    # 场景恒 bull（config 小窗口 / 低阈值），5 天都走 bull 分支
    assert [r["scenario"] for r in paper_results] == ["bull"] * 5
    assert [r["dates"] for r in paper_results] == [[day] for day in days]
    assert all(r["pending_order"] is None for r in paper_results)

    book_dir = env.paper_root / "unvalidated" / "reconcile"
    paper_trades = pd.read_csv(book_dir / "trades.csv")
    paper_records = [
        (
            str(row["date"]),
            str(row["side"]),
            float(row["price"]),
            int(row["shares"]),
        )
        for _, row in paper_trades.iterrows()
    ]

    # ---- 引擎侧：按 paper.run_book 的工作帧口径重建整段回测输入 ----
    spec = load_signal_spec(env.spec)
    assert spec.entry_timing == "收盘"
    assert spec.signal_depends_on_close is True
    assert spec.take_profit_price is None and spec.stop_loss_price is None
    target_ts = ALL_DATES[FIRST_RUN_IDX + 4]
    # paper.run_book：ext_start = target - max(120, required_total*2+10) 自然日；
    # required_total = max(required_lookback(spec)=1, scenario_warmup=2+2+5=9)
    # → max(120, 28) = 120 天
    ext_start_ts = target_ts - pd.Timedelta(days=120)
    qfq = build_qfq_prices(stock).copy()
    qfq["date"] = pd.to_datetime(qfq["date"]).astype("datetime64[ns]")
    mask = (qfq["date"] >= ext_start_ts) & (qfq["date"] <= target_ts)
    sub = (
        qfq.loc[mask]
        .sort_values("date", kind="mergesort")
        .reset_index(drop=True)
    )
    close_qfq = sub["close_qfq"].astype("float64")
    prev_close_qfq = close_qfq.shift(1)  # 同 paper._build_stock_full：裁剪后帧上 shift
    stock_work = pd.DataFrame({
        "date": sub["date"],
        "open": sub["open_qfq"].astype("float64"),
        "high": sub["high_qfq"].astype("float64"),
        "low": sub["low_qfq"].astype("float64"),
        "close": close_qfq,
        "volume": sub["volume"].astype("float64"),
        "prev_close": prev_close_qfq,
        "board": "main",
    })
    index_work = pd.DataFrame({
        "date": pd.to_datetime(index["date"]).astype("datetime64[ns]"),
        "market_close": index["close"].astype("float64"),
    })
    breadth_df = pd.read_csv(env.breadth)
    breadth_df["date"] = pd.to_datetime(breadth_df["date"]).astype("datetime64[ns]")
    breadth_work = breadth_df[["date", "up_count", "limit_down_count"]].copy()

    sig = evaluate_signals(
        stock_work, spec, market=index_work, breadth=breadth_work
    )
    sig_day = pd.to_datetime(sig["date"]).dt.strftime("%Y-%m-%d")
    sig_by_day = dict(zip(sig_day, sig["signal"].astype(int)))
    # 预热段 signal 全 0（无持仓带入）；D1..D5 = [1, 0, 0, 1, 0]
    assert all(v == 0 for k, v in sig_by_day.items() if k < days[0])
    assert [sig_by_day[d] for d in days] == [1, 0, 0, 1, 0]

    engine_df = pd.DataFrame({
        "date": pd.to_datetime(sig["date"]).astype("datetime64[ns]"),
        "open_qfq": sig["open"].astype("float64"),
        "high_qfq": sig["high"].astype("float64"),
        "low_qfq": sig["low"].astype("float64"),
        "close_qfq": sig["close"].astype("float64"),
        "signal": sig["signal"].astype(int),
        "volume": sig["volume"].astype("float64"),
        "prev_close_qfq": sig["prev_close"].astype("float64"),
        "board": sig["board"],
    })
    stage = SimpleNamespace(entry_timing="收盘", exit_timing="收盘")
    engine_result = run_backtest(
        engine_df,
        stage,
        signal_depends_on_close=True,
        cost_hook=make_cost_hook(DEFAULT_PARAMS),
        initial_capital=100_000.0,
    )
    engine_records = [
        (
            f"{pd.Timestamp(t['date']):%Y-%m-%d}",
            str(t["side"]),
            float(t["price"]),
            int(t["shares"]),
        )
        for t in engine_result.trades
    ]

    # ---- 逐笔成交一致（有序）：4 笔（D1 买、D2 卖、D4 买、D5 卖），均为当日收盘价 ----
    assert len(paper_records) == 4
    assert paper_records == engine_records
    assert [(day, side) for day, side, _, _ in paper_records] == [
        (days[0], "buy"),
        (days[1], "sell"),
        (days[3], "buy"),
        (days[4], "sell"),
    ]
    assert [price for _, _, price, _ in paper_records] == pytest.approx(
        [12.53, 12.30, 12.20, 12.05]
    )
    # 手数说明（为什么两口径同手数，成本不触发减手）：
    # * D1 首次买入：capital=100000、收盘价 12.53 → floor(100000/1253)=79 手 =
    #   7900 股；成交额 98,987 + 买入成本 396.9379 = 99,383.9379 ≤ 100000 →
    #   纸面最大整手 == engine 手数；
    # * D4 二次买入：D2 卖出后现金 97,347.8254、收盘价 12.20 → 79 手 = 7900 股
    #   （成交额 96,380 + 成本 386.4838 = 96,766.4838 ≤ 97,347.8254）。
    assert [shares for _, _, _, shares in paper_records] == [7900, 7900, 7900, 7900]
    assert [shares for _, _, _, shares in engine_records] == [7900, 7900, 7900, 7900]

    # ---- 逐日与最终权益一致（paper 第 i 天收盘盯市 == engine 同日 daily_equity）----
    equity_df = pd.read_csv(book_dir / "equity.csv")
    assert list(equity_df["date"]) == days
    engine_daily = engine_result.daily_equity.copy()
    engine_daily["day"] = pd.to_datetime(engine_daily["date"]).dt.strftime(
        "%Y-%m-%d"
    )
    engine_daily = engine_daily.set_index("day")
    for _, row in equity_df.iterrows():
        eng = engine_daily.loc[row["date"]]
        assert float(row["equity"]) == pytest.approx(
            float(eng["equity"]), rel=1e-12, abs=1e-6
        )
        assert float(row["cash"]) == pytest.approx(
            float(eng["cash"]), rel=1e-12, abs=1e-6
        )
        assert float(row["market_value"]) == pytest.approx(
            float(eng["market_value"]), rel=1e-12, abs=1e-6
        )
    assert paper_results[-1]["equity"] == pytest.approx(
        engine_result.final_amount, rel=1e-12, abs=1e-6
    )
    assert paper_results[-1]["shares"] == int(
        engine_daily.loc[days[-1], "shares"]
    ) == 0
    assert paper_results[-1]["cash"] == pytest.approx(
        float(engine_daily.loc[days[-1], "cash"]), rel=1e-12, abs=1e-6
    )

    # ---- 委托行：order_date=exec_date=成交日；无次日委托 ----
    orders_df = pd.read_csv(book_dir / "orders.csv")
    assert len(orders_df) == 4
    assert list(orders_df["order_date"]) == [days[0], days[1], days[3], days[4]]
    assert list(orders_df["exec_date"]) == [days[0], days[1], days[3], days[4]]
    assert list(orders_df["side"]) == ["buy", "sell", "buy", "sell"]
    assert list(orders_df["status"]) == ["filled"] * 4
    assert list(orders_df["reason"]) == ["entry", "exit", "entry", "exit"]
    assert list(orders_df["shares"]) == [7900, 7900, 7900, 7900]
    raw_state = json.loads((book_dir / "state.json").read_text(encoding="utf-8"))
    assert raw_state["pending_order"] is None
    assert load_state(book_dir).pending_order is None
