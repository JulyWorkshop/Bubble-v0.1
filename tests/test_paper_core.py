"""bubble.paper 纯函数内核（数据类 + ``step_paper_day``）单元测试。

纯内存合成日线 / 指数 / 广度帧，离线运行，不读写真实 ``data/paper`` 目录、不联网。

阶段 4（2026-12-21）起旧 Stage 2 迁移为**同日收盘成交**：不再有次日开盘委托；
盘中只保留 ``take_profit_price`` 止盈（``max(open, tp)``），``stop_loss_price``
不再成交；owner exit/stop/take_profit_condition、风控卖单与 entry 均在 T 日
收盘价执行。``state.pending_order`` 保留 9 键兼容但新运行恒为 ``None``。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from bubble.cost import trade_cost
from bubble.engine import LIMIT_THRESHOLDS
from bubble.paper import (
    PAPER_ROOT,
    PROJECT_ROOT,
    STATUSES,
    BookConfig,
    DayData,
    PaperState,
    StepOutput,
    _can_trade,
    step_paper_day,
)
from bubble.patterns import detect_patterns
from bubble.promotion import PromotionConfig
from bubble.scenario import SCENARIOS, ScenarioConfig
from bubble.signal import SignalSpec

DAY0 = "2024-01-02"
N_ROWS = 25
DATES = pd.bdate_range(DAY0, periods=N_ROWS)

SPEC_PATH = "stages/demo.signal.json"
OTHER_PATH = "stages/other.signal.json"

# 小窗口 / 低阈值：第 0~2 行 insufficient（D 回看不足），第 3 行起可由广度/指数控制牛熊
CONFIG = ScenarioConfig(
    index_ma_window=2,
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


# --------------------------------------------------------------- 构造助手


def _ds(i: int) -> str:
    """第 i 个合成交易日的 ``YYYY-MM-DD`` 字符串。"""
    return f"{DATES[i]:%Y-%m-%d}"


def _book(
    stage_map: dict[str, str | None] | None = None,
    *,
    config: ScenarioConfig | None = None,
    capital: float = 100_000.0,
) -> BookConfig:
    return BookConfig(
        book_id="demo",
        status="unvalidated",
        code="sh600000",
        index_code="sh000001",
        spec_path=SPEC_PATH,
        initial_capital=capital,
        stage_map=dict(DEFAULT_STAGE_MAP if stage_map is None else stage_map),
        scenario_config=CONFIG if config is None else config,
        promotion=PromotionConfig(),
        created_date=DAY0,
    )


def _spec(**overrides: Any) -> SignalSpec:
    """brief 中的简单 SignalSpec；默认 entry=close>ma(close,2)、exit=close<ma(close,2)，
    take_profit_condition 设为恒假以便各用例单独控制止盈条件。"""
    params: dict[str, Any] = {
        "name": "demo",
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


SPECS: dict[str, SignalSpec] = {SPEC_PATH: _spec()}


def _market(
    n: int = N_ROWS,
    *,
    up: int | list[int] | None = None,
    down: int | list[int] | None = None,
    index_closes: list[float] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """指数（持续上行 → A 真且 D 真）与广度帧；up/down 可为标量或逐日列表。"""
    closes = index_closes if index_closes is not None else [3000.0 + i for i in range(n)]
    ups = [200] * n if up is None else ([up] * n if isinstance(up, int) else list(up))
    downs = [5] * n if down is None else ([down] * n if isinstance(down, int) else list(down))
    index = pd.DataFrame({
        "date": list(DATES[:n]),
        "market_close": [float(c) for c in closes],
    })
    breadth = pd.DataFrame({
        "date": list(DATES[:n]),
        "up_count": [int(v) for v in ups],
        "limit_down_count": [int(v) for v in downs],
        "total": [5000] * n,
    })
    return index, breadth


def _stock(
    closes: list[float],
    *,
    opens: list[float] | None = None,
    highs: list[float] | None = None,
    lows: list[float] | None = None,
    volumes: list[float] | None = None,
    prev_closes: list[float] | None = None,
    board: str | list[str] | None = None,
) -> pd.DataFrame:
    """合成个股日线；默认 open=前收、prev_close=close.shift(1)（首行 NaN）、量恒正。"""
    closes = [float(c) for c in closes]
    n = len(closes)
    prev = (
        [float("nan")] + closes[:-1]
        if prev_closes is None
        else [float(v) for v in prev_closes]
    )
    if opens is None:
        opens = [closes[0]] + closes[:-1]
    opens = [float(v) for v in opens]
    highs = (
        [max(o, c) for o, c in zip(opens, closes)]
        if highs is None
        else [float(v) for v in highs]
    )
    lows = (
        [min(o, c) for o, c in zip(opens, closes)]
        if lows is None
        else [float(v) for v in lows]
    )
    vols = [100_000.0] * n if volumes is None else [float(v) for v in volumes]
    data: dict[str, Any] = {
        "date": list(DATES[:n]),
        "open": opens,
        "high": highs,
        "low": lows,
        "close": closes,
        "volume": vols,
        "prev_close": prev,
    }
    if board is not None:
        data["board"] = [board] * n if isinstance(board, str) else list(board)
    return pd.DataFrame(data)


def _flat_stock(close: float = 10.0, n: int = N_ROWS) -> pd.DataFrame:
    """恒定价格个股帧（open=high=low=close=close，量恒正）。"""
    return _stock([close] * n)


def _day(
    stock: pd.DataFrame,
    index: pd.DataFrame,
    breadth: pd.DataFrame,
    i: int,
    *,
    full: bool = False,
) -> DayData:
    """构造第 i 个交易日的 DayData；默认把三帧裁剪到 ≤ 当日（扩展历史到当日）。"""
    if full:
        return DayData(trade_date=DATES[i], stock=stock, index=index, breadth=breadth)
    return DayData(
        trade_date=DATES[i],
        stock=stock.iloc[: i + 1].copy(),
        index=index.iloc[: i + 1].copy(),
        breadth=breadth.iloc[: i + 1].copy(),
    )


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
) -> StepOutput:
    return step_paper_day(
        book,
        state,
        _day(stock, index, breadth, i, full=full),
        SPECS if specs is None else specs,
    )


def _events_of(out: StepOutput, event_type: str) -> list[dict]:
    return [event for event in out.events if event["type"] == event_type]


def _initial(cash: float = 100_000.0) -> PaperState:
    return PaperState(cash=cash)


# --------------------------------------------------------------- 常量与数据类


def test_module_constants_and_dataclasses():
    assert STATUSES == ("unvalidated", "validated", "pending_live")
    assert PROJECT_ROOT == Path(__file__).resolve().parent.parent
    assert PAPER_ROOT == PROJECT_ROOT / "data" / "paper"
    assert SCENARIOS == ("bull", "oscillation", "bear", "insufficient")

    book = _book()
    assert book.book_id == "demo" and book.status == "unvalidated"
    assert book.last_run_date is None and book.trading_days == 0
    assert book.promoted_at is None
    # frozen：不可变
    with pytest.raises(Exception):
        book.status = "validated"  # type: ignore[misc]
    # stage_map 是副本：外部修改不影响账本
    stage_map = {"bull": SPEC_PATH, "bear": None}
    book2 = _book(stage_map)
    stage_map["bear"] = SPEC_PATH
    assert book2.stage_map == {"bull": SPEC_PATH, "bear": None}

    # BookConfig 校验
    with pytest.raises(ValueError, match="status"):
        BookConfig(
            book_id="x", status="bad", code="sh600000", index_code="sh000001",
            spec_path=SPEC_PATH, initial_capital=100000.0,
            stage_map={"bull": None}, scenario_config=CONFIG,
            promotion=PromotionConfig(), created_date=DAY0,
        )
    with pytest.raises(ValueError, match="initial_capital"):
        BookConfig(
            book_id="x", status="unvalidated", code="sh600000", index_code="sh000001",
            spec_path=SPEC_PATH, initial_capital=0.0,
            stage_map={"bull": None}, scenario_config=CONFIG,
            promotion=PromotionConfig(), created_date=DAY0,
        )
    with pytest.raises(ValueError, match="trading_days"):
        BookConfig(
            book_id="x", status="unvalidated", code="sh600000", index_code="sh000001",
            spec_path=SPEC_PATH, initial_capital=100.0,
            stage_map={"bull": None}, scenario_config=CONFIG,
            promotion=PromotionConfig(), created_date=DAY0, trading_days=-1,
        )
    with pytest.raises(ValueError, match="scenario_config"):
        BookConfig(
            book_id="x", status="unvalidated", code="sh600000", index_code="sh000001",
            spec_path=SPEC_PATH, initial_capital=100.0,
            stage_map={"bull": None}, scenario_config="bad",  # type: ignore[arg-type]
            promotion=PromotionConfig(), created_date=DAY0,
        )
    with pytest.raises(ValueError, match="stage_map"):
        BookConfig(
            book_id="x", status="unvalidated", code="sh600000", index_code="sh000001",
            spec_path=SPEC_PATH, initial_capital=100.0,
            stage_map={"bull": 123},  # type: ignore[dict-item]
            scenario_config=CONFIG, promotion=PromotionConfig(), created_date=DAY0,
        )

    state = PaperState(cash=1000.0)
    assert (state.shares, state.buy_date, state.owner_spec) == (0, None, None)
    assert state.pending_order is None and state.scenario is None
    assert state.previous_scenario is None and state.streak == 0 and state.latch is False


# --------------------------------------------------------------- 1. 首日收盘买入


def test_first_day_close_buy_and_cash_never_negative():
    closes = [10.0 + 0.05 * i for i in range(N_ROWS)]
    stock = _stock(closes)
    index, breadth = _market()
    book = _book()

    t = 3  # 第 0~2 行 insufficient；第 3 行起 bull；首日即可收盘成交
    out = _step(book, _initial(), stock, index, breadth, t)
    price = closes[t]
    assert out.state.scenario == "bull"
    assert out.state.pending_order is None  # 不再生成次日委托
    assert out.state.shares > 0
    assert out.state.shares % 100 == 0
    assert out.state.cash >= 0.0
    assert out.state.buy_date == _ds(t)
    assert out.state.owner_spec == SPEC_PATH
    assert out.state.latch is False

    assert len(out.trades) == 1
    trade = out.trades[0]
    assert set(trade) == {"date", "side", "price", "shares", "cost", "reason"}
    assert trade["date"] == _ds(t)
    assert trade["side"] == "buy"
    assert trade["price"] == pytest.approx(price)
    assert trade["shares"] == out.state.shares
    assert trade["reason"] == "entry"
    expected_cost = trade_cost(
        {"side": "buy", "price": price, "shares": trade["shares"]}
    )["total"]
    assert trade["cost"] == pytest.approx(expected_cost)
    assert out.state.cash == pytest.approx(
        100_000.0 - trade["shares"] * price - expected_cost
    )

    # 最大整手：再多 1 手（含成本）就买不起
    more = trade["shares"] + 100
    more_cost = trade_cost({"side": "buy", "price": price, "shares": more})["total"]
    assert more * price + more_cost > 100_000.0

    assert len(out.orders) == 1
    order = out.orders[0]
    assert set(order) == {
        "order_date", "exec_date", "side", "shares", "status", "reason"
    }
    assert order == {
        "order_date": _ds(t),
        "exec_date": _ds(t),
        "side": "buy",
        "shares": trade["shares"],
        "status": "filled",
        "reason": "entry",
    }
    generated = _events_of(out, "order_generated")
    assert generated == [{
        "date": _ds(t),
        "type": "order_generated",
        "order_date": _ds(t),
        "side": "buy",
        "reason": "entry",
        "spec_path": SPEC_PATH,
    }]
    filled = _events_of(out, "order_filled")
    assert filled == [{
        "date": _ds(t),
        "type": "order_filled",
        "order_date": _ds(t),
        "side": "buy",
        "price": price,
        "shares": trade["shares"],
        "cost": expected_cost,
        "reason": "entry",
    }]
    assert _events_of(out, "trade") == [{
        "date": _ds(t),
        "type": "trade",
        "side": "buy",
        "price": price,
        "shares": trade["shares"],
        "cost": expected_cost,
        "reason": "entry",
    }]
    assert _events_of(out, "order_expired") == []
    # 同日事件次序：场景 → 生成 → 成交 → 成交事件 → run → bonus
    assert [event["type"] for event in out.events] == [
        "scenario", "order_generated", "order_filled", "trade", "run", "bonus",
    ]
    assert out.equity_row["cash"] == pytest.approx(out.state.cash)
    assert out.equity_row["market_value"] == pytest.approx(out.state.shares * price)
    assert out.equity_row["equity"] == pytest.approx(
        out.state.cash + out.state.shares * price
    )


# --------------------------------------------------------------- 2. 涨停买入作废且不顺延


def test_limit_up_blocks_buy_and_expires():
    closes = [10.0, 10.05, 10.1, 10.15, 10.2]
    # 第 5 行收盘恰为涨停价：prev_close(10.2) * (1 + 0.097) → 买入被拦截
    limit_close = closes[4] * (1.0 + LIMIT_THRESHOLDS["main"])
    closes.append(limit_close)
    closes.append(11.25)  # 第 6 行恢复正常涨幅，entry 仍为真 → 当日重评并收盘买入
    closes.extend(11.25 + 0.05 * (k + 1) for k in range(N_ROWS - len(closes)))
    stock = _stock(closes)
    index, breadth = _market()
    book = _book()

    out = _step(book, _initial(), stock, index, breadth, 5)
    assert out.trades == []
    assert out.state.shares == 0
    assert out.state.cash == pytest.approx(100_000.0)
    assert out.state.latch is False
    assert out.state.pending_order is None  # 被拦截的买单不顺延、不挂次日
    assert out.orders == [{
        "order_date": _ds(5),
        "exec_date": _ds(5),
        "side": "buy",
        "shares": 0,
        "status": "expired",
        "reason": "limit_up_or_suspended",
    }]
    generated = _events_of(out, "order_generated")
    assert generated == [{
        "date": _ds(5),
        "type": "order_generated",
        "order_date": _ds(5),
        "side": "buy",
        "reason": "entry",
        "spec_path": SPEC_PATH,
    }]
    expired = _events_of(out, "order_expired")
    assert expired == [{
        "date": _ds(5),
        "type": "order_expired",
        "order_date": _ds(5),
        "side": "buy",
        "reason": "limit_up_or_suspended",
        "order_reason": "entry",
    }]
    assert _events_of(out, "order_filled") == []
    assert _events_of(out, "trade") == []
    assert [event["type"] for event in out.events] == [
        "scenario", "order_generated", "order_expired", "run", "bonus",
    ]

    # 第 6 日重新求值 entry 全真 → 生成并**当日**成交的新买单（不是旧单顺延）
    out6 = _step(book, out.state, stock, index, breadth, 6)
    assert out6.state.pending_order is None
    assert len(out6.trades) == 1 and out6.trades[0]["side"] == "buy"
    assert out6.trades[0]["date"] == _ds(6)
    assert out6.trades[0]["price"] == pytest.approx(closes[6])
    assert out6.state.shares == out6.trades[0]["shares"] > 0
    assert out6.orders == [{
        "order_date": _ds(6),
        "exec_date": _ds(6),
        "side": "buy",
        "shares": out6.trades[0]["shares"],
        "status": "filled",
        "reason": "entry",
    }]
    generated6 = _events_of(out6, "order_generated")
    assert len(generated6) == 1 and generated6[0]["order_date"] == _ds(6)
    assert _events_of(out6, "order_expired") == []


# --------------------------------------------------------------- 3. T+1 与同日收盘卖出


def test_t_plus_one_and_same_day_close_sell():
    closes = [10.0, 10.05, 10.1, 10.3, 10.2, 10.1] + [
        10.0 - 0.02 * (i + 1) for i in range(N_ROWS - 6)
    ]
    stock = _stock(closes)
    index, breadth = _market()
    book = _book()

    # 第 3 日（bull、entry 全真）收盘买入；买入当日绝不卖出
    out3 = _step(book, _initial(), stock, index, breadth, 3)
    assert out3.state.pending_order is None
    assert len(out3.trades) == 1 and out3.trades[0]["side"] == "buy"
    bought = out3.trades[0]["shares"]
    assert bought > 0 and bought % 100 == 0
    assert out3.trades[0]["price"] == pytest.approx(closes[3])
    assert out3.trades[0]["date"] == _ds(3)
    assert out3.state.shares == bought
    assert out3.state.buy_date == _ds(3)
    assert out3.state.owner_spec == SPEC_PATH
    assert [t for t in out3.trades if t["side"] == "sell"] == []
    assert out3.orders == [{
        "order_date": _ds(3),
        "exec_date": _ds(3),
        "side": "buy",
        "shares": bought,
        "status": "filled",
        "reason": "entry",
    }]

    # 第 4 日：close 10.2 < ma(close,2)=10.25 → owner exit 当日收盘卖出全部
    cash_before = out3.state.cash
    out4 = _step(book, out3.state, stock, index, breadth, 4)
    assert out4.state.pending_order is None
    sell_price = closes[4]
    assert len(out4.trades) == 1
    sell = out4.trades[0]
    assert sell["date"] == _ds(4)
    assert sell["side"] == "sell"
    assert sell["price"] == pytest.approx(sell_price)
    assert sell["shares"] == bought
    assert sell["reason"] == "exit"
    sell_cost = trade_cost(
        {"side": "sell", "price": sell_price, "shares": bought}
    )["total"]
    assert sell["cost"] == pytest.approx(sell_cost)
    assert out4.state.shares == 0
    assert out4.state.buy_date is None
    assert out4.state.owner_spec is None
    assert out4.state.cash == pytest.approx(cash_before + bought * sell_price - sell_cost)
    assert out4.orders == [{
        "order_date": _ds(4),
        "exec_date": _ds(4),
        "side": "sell",
        "shares": bought,
        "status": "filled",
        "reason": "exit",
    }]
    assert _events_of(out4, "order_generated") == [{
        "date": _ds(4),
        "type": "order_generated",
        "order_date": _ds(4),
        "side": "sell",
        "reason": "exit",
        "spec_path": SPEC_PATH,
    }]
    filled = _events_of(out4, "order_filled")
    assert filled == [{
        "date": _ds(4),
        "type": "order_filled",
        "order_date": _ds(4),
        "side": "sell",
        "price": sell_price,
        "shares": bought,
        "cost": sell_cost,
        "reason": "exit",
    }]
    assert _events_of(out4, "trade") == [{
        "date": _ds(4),
        "type": "trade",
        "side": "sell",
        "price": sell_price,
        "shares": bought,
        "cost": sell_cost,
        "reason": "exit",
    }]
    assert [event["type"] for event in out4.events] == [
        "order_generated", "order_filled", "trade", "run", "bonus",
    ]


def test_same_day_buy_cannot_be_sold_until_next_day():
    """T+1：买入当日即使 exit 表达式恒真也不卖；次一交易日才按收盘价卖。"""
    closes = [10.0, 10.05, 10.1, 10.15, 10.2, 10.25] + [
        10.25 + 0.05 * (i + 1) for i in range(N_ROWS - 6)
    ]
    stock = _stock(closes)
    index, breadth = _market()
    book = _book()
    specs = {SPEC_PATH: _spec(
        entry=("close > 0",), exit=("close > 0",), stop_loss=(),
    )}

    out3 = _step(book, _initial(), stock, index, breadth, 3, specs)
    assert out3.state.pending_order is None
    assert [t["side"] for t in out3.trades] == ["buy"]
    assert out3.state.shares > 0 and out3.state.buy_date == _ds(3)
    assert [e for e in out3.events if e["type"] in ("order_generated", "order_filled")][
        0
    ]["side"] == "buy"
    assert len(_events_of(out3, "order_generated")) == 1
    assert len(_events_of(out3, "trade")) == 1

    out4 = _step(book, out3.state, stock, index, breadth, 4, specs)
    assert out4.state.pending_order is None
    assert len(out4.trades) == 1 and out4.trades[0]["side"] == "sell"
    assert out4.trades[0]["date"] == _ds(4)
    assert out4.trades[0]["price"] == pytest.approx(closes[4])
    assert out4.trades[0]["shares"] == out3.state.shares
    assert out4.state.shares == 0 and out4.state.buy_date is None
    assert out4.orders == [{
        "order_date": _ds(4),
        "exec_date": _ds(4),
        "side": "sell",
        "shares": out3.state.shares,
        "status": "filled",
        "reason": "exit",
    }]


# --------------------------------------------------------------- 4. 熊市不强制卖出 / 只禁新开仓


def test_scenario_bear_does_not_force_sell_but_blocks_new_buy():
    closes = [10.0, 10.05, 10.1, 10.3, 10.5, 10.7, 10.9, 10.0, 10.5] + [
        10.5 + 0.05 * (i - 8) for i in range(9, N_ROWS)
    ]
    stock = _stock(closes)
    up = [200] * 5 + [50] * (N_ROWS - 5)  # 第 5 行起广度转弱 → 熊市
    index, breadth = _market(up=up)
    book = _book()
    spec = _spec(
        exit=("close > 999999",),           # 恒假
        stop_loss=("close < ma(close, 2)",),
        take_profit_condition="high >= 999999",  # 恒假
    )
    specs = {SPEC_PATH: spec}

    # 第 3 日（牛）：entry 全真 → 当日收盘买入；owner 条件全假 → 持有
    out3 = _step(book, _initial(), stock, index, breadth, 3, specs)
    assert out3.state.scenario == "bull"
    assert len(out3.trades) == 1 and out3.trades[0]["side"] == "buy"
    assert out3.trades[0]["date"] == _ds(3)
    assert out3.trades[0]["price"] == pytest.approx(closes[3])
    held = out3.state.shares
    assert held > 0 and held % 100 == 0
    assert out3.state.owner_spec == SPEC_PATH
    assert out3.state.buy_date == _ds(3)
    assert out3.state.pending_order is None
    assert out3.orders == [{
        "order_date": _ds(3),
        "exec_date": _ds(3),
        "side": "buy",
        "shares": held,
        "status": "filled",
        "reason": "entry",
    }]

    # 第 4 日（牛）：持有，owner 条件全假 → 无委托无成交
    out4 = _step(book, out3.state, stock, index, breadth, 4, specs)
    assert out4.state.scenario == "bull"
    assert out4.state.shares == held
    assert out4.orders == [] and out4.trades == []
    assert out4.state.pending_order is None

    # 第 5、6 日（熊）：场景切熊不产生卖单；owner 条件仍全假 → 继续持有
    out5 = _step(book, out4.state, stock, index, breadth, 5, specs)
    assert out5.state.scenario == "bear"
    assert out5.state.pending_order is None
    assert out5.orders == [] and out5.trades == []
    assert out5.state.shares == held
    assert out5.state.owner_spec == SPEC_PATH
    run5 = _events_of(out5, "run")[0]
    assert run5["scenario"] == "bear" and run5["stage"] is None
    assert run5["entry_all"] is None
    assert _events_of(out5, "order_generated") == []

    out6 = _step(book, out5.state, stock, index, breadth, 6, specs)
    assert out6.state.scenario == "bear"
    assert out6.state.pending_order is None
    assert out6.orders == [] and out6.trades == []
    assert out6.state.shares == held

    # 第 7 日（熊）：owner_spec 的 stop_loss（close<ma2）为真 → 才生成卖单
    out7 = _step(book, out6.state, stock, index, breadth, 7, specs)
    assert out7.state.scenario == "bear"
    assert out7.state.pending_order is None
    # 止损条件在 T 日收盘求值 → 当日收盘价成交（不再有盘中止损价/次日开盘）
    assert len(out7.trades) == 1
    sell7 = out7.trades[0]
    assert sell7["date"] == _ds(7)
    assert sell7["side"] == "sell"
    assert sell7["price"] == pytest.approx(closes[7])
    assert sell7["shares"] == held
    assert sell7["reason"] == "stop_loss"
    assert out7.state.shares == 0
    assert out7.state.buy_date is None and out7.state.owner_spec is None
    assert out7.orders == [{
        "order_date": _ds(7),
        "exec_date": _ds(7),
        "side": "sell",
        "shares": held,
        "status": "filled",
        "reason": "stop_loss",
    }]
    gen7 = _events_of(out7, "order_generated")
    assert gen7 == [{
        "date": _ds(7),
        "type": "order_generated",
        "order_date": _ds(7),
        "side": "sell",
        "reason": "stop_loss",
        "spec_path": SPEC_PATH,
    }]
    assert len(_events_of(out7, "order_filled")) == 1
    assert len(_events_of(out7, "trade")) == 1
    # 熊市连续第 3 天：streak 递增且无 scenario 切换事件（切换事件已在第 5 日发出）
    assert out7.state.streak == 3
    assert _events_of(out7, "scenario") == []
    assert out7.state.previous_scenario == "bear"

    # 第 8 日（熊）：空仓后即使 entry 表达式为真也不允许新开仓
    # （第 8 日 close=10.5 > ma(close,2)=10.25，但熊市 stage=None → 不生成买单）
    out8 = _step(book, out7.state, stock, index, breadth, 8, specs)
    assert out8.trades == [] and out8.orders == []
    assert out8.state.shares == 0
    assert out8.state.buy_date is None
    assert out8.state.owner_spec is None
    assert out8.state.scenario == "bear"
    assert out8.state.pending_order is None
    run8 = _events_of(out8, "run")[0]
    assert run8["stage"] is None and run8["entry_all"] is None
    assert _events_of(out8, "order_generated") == []


# --------------------------------------------------------------- 5. 盘中止盈 / stop_loss_price 弃用 / latch


def test_take_profit_intraday_ignores_stop_loss_price_and_latch():
    closes = [10.0, 10.05, 10.1, 10.3, 10.6, 11.0, 11.3, 11.0, 11.5] + [
        11.5 + 0.05 * (i - 8) for i in range(9, N_ROWS)
    ]
    opens = [closes[0]] + closes[:-1]
    highs = [max(o, c) for o, c in zip(opens, closes)]
    lows = [min(o, c) for o, c in zip(opens, closes)]
    # 第 3 行（买入当日）：故意让盘中价越过止盈/旧止损价 → T+1 不触发盘中止盈
    highs[3], lows[3] = 12.0, 9.0
    # 第 5 行（买入次日）：open=10.6，旧止损价 10.07、止盈价 11.13；
    # low=9.54<=10.07 且 high=11.66>=11.13 → 仅止盈成交（旧止损价被忽略）
    highs[5], lows[5] = 11.66, 9.54
    stock = _stock(closes, opens=opens, highs=highs, lows=lows)
    index, breadth = _market()
    book = _book()
    spec = _spec(
        exit=("close > 999999",),
        stop_loss=(),
        take_profit_condition="high >= 999999",
        take_profit_price="open * 1.05",
        stop_loss_price="open * 0.95",
    )
    specs = {SPEC_PATH: spec}

    # 第 3 日首日收盘买入；当日 high/low 越价也不触发盘中止盈（买入前空仓 + T+1）
    out3 = _step(book, _initial(), stock, index, breadth, 3, specs)
    bought = out3.trades[0]["shares"]
    assert len(out3.trades) == 1 and out3.trades[0]["side"] == "buy"
    assert out3.trades[0]["price"] == pytest.approx(10.3)
    assert out3.state.buy_date == _ds(3)
    assert out3.state.latch is False
    assert out3.state.shares == bought
    assert out3.state.pending_order is None
    assert _events_of(out3, "intrabar_exit") == []

    # 第 4 日（T+1 可卖但未触及止盈）：持有，无委托无成交
    out4 = _step(book, out3.state, stock, index, breadth, 4, specs)
    assert out4.trades == [] and out4.orders == []
    assert out4.state.shares == bought
    assert out4.state.pending_order is None
    assert _events_of(out4, "intrabar_exit") == []

    # 第 5 日：high>=tp → 按 max(open, tp)=11.13 成交；low<=sl 不产生盘中止损
    cash_after_buy = out3.state.cash
    out5 = _step(book, out4.state, stock, index, breadth, 5, specs)
    tp_price = 10.6 * 1.05
    assert len(out5.trades) == 1
    sell = out5.trades[0]
    assert sell["side"] == "sell"
    assert sell["price"] == pytest.approx(tp_price)  # max(open, tp) = tp
    assert sell["price"] == pytest.approx(11.13)
    assert sell["shares"] == bought
    assert sell["reason"] == "take_profit_price"
    sell_cost = trade_cost(
        {"side": "sell", "price": tp_price, "shares": bought}
    )["total"]
    assert sell["cost"] == pytest.approx(sell_cost)
    assert out5.state.shares == 0
    assert out5.state.buy_date is None
    assert out5.state.owner_spec is None
    assert out5.state.cash == pytest.approx(cash_after_buy + bought * tp_price - sell_cost)
    assert out5.state.latch is True
    assert out5.state.pending_order is None
    assert out5.orders == []  # 盘中止盈是盘中离场，不产生委托行
    intrabar = _events_of(out5, "intrabar_exit")
    assert intrabar == [{
        "date": _ds(5),
        "type": "intrabar_exit",
        "kind": "take_profit",
        "price": tp_price,
        "shares": bought,
        "cost": sell_cost,
        "trigger_price": tp_price,
        "reason": "take_profit_price",
    }]
    assert _events_of(out5, "trade") == [{
        "date": _ds(5),
        "type": "trade",
        "side": "sell",
        "price": tp_price,
        "shares": bought,
        "cost": sell_cost,
        "reason": "take_profit_price",
    }]
    assert [event["type"] for event in out5.events] == [
        "intrabar_exit", "trade", "run", "bonus",
    ]
    assert _events_of(out5, "order_generated") == []

    # 第 6 日 entry 仍全真（close 11.3 > ma2 11.15）→ latch 阻止当日收盘买入
    out6 = _step(book, out5.state, stock, index, breadth, 6, specs)
    assert out6.state.latch is True
    assert out6.state.pending_order is None
    assert out6.trades == [] and out6.orders == []

    # 第 7 日 entry 不全真（close 11.0 < ma2 11.15）→ 解除 latch
    out7 = _step(book, out6.state, stock, index, breadth, 7, specs)
    assert out7.state.latch is False
    assert out7.state.pending_order is None

    # 第 8 日 entry 重新全真且 latch 已解除 → 当日收盘买入并成交
    out8 = _step(book, out7.state, stock, index, breadth, 8, specs)
    assert out8.state.latch is False
    assert out8.state.pending_order is None
    assert len(out8.trades) == 1 and out8.trades[0]["side"] == "buy"
    assert out8.trades[0]["date"] == _ds(8)
    assert out8.trades[0]["price"] == pytest.approx(closes[8])
    assert out8.state.shares == out8.trades[0]["shares"] > 0
    assert out8.state.buy_date == _ds(8)
    assert out8.orders == [{
        "order_date": _ds(8),
        "exec_date": _ds(8),
        "side": "buy",
        "shares": out8.trades[0]["shares"],
        "status": "filled",
        "reason": "entry",
    }]


def test_stop_loss_price_does_not_execute_and_close_stop_loss_sells():
    closes = [10.0, 10.05, 10.1, 10.3, 10.6, 10.9, 10.5] + [
        10.5 + 0.05 * (i - 6) for i in range(7, N_ROWS)
    ]
    opens = [closes[0]] + closes[:-1]
    highs = [max(o, c) for o, c in zip(opens, closes)]
    lows = [min(o, c) for o, c in zip(opens, closes)]
    # 第 5 行：open=10.6 → 旧止损价 10.07、止盈价 11.13；
    # low=9.5<=10.07 但 high=11.0<11.13 → 旧盘中止损价触发也不卖
    highs[5], lows[5] = 11.0, 9.5
    stock = _stock(closes, opens=opens, highs=highs, lows=lows)
    index, breadth = _market()
    book = _book()
    specs = {SPEC_PATH: _spec(
        exit=("close > 999999",),
        stop_loss=("close < ma(close, 2)",),
        take_profit_condition="high >= 999999",
        take_profit_price="open * 1.05",
        stop_loss_price="open * 0.95",
    )}

    out3 = _step(book, _initial(), stock, index, breadth, 3, specs)
    bought = out3.state.shares
    assert bought > 0 and out3.state.buy_date == _ds(3)
    out4 = _step(book, out3.state, stock, index, breadth, 4, specs)
    assert out4.trades == [] and out4.orders == []
    assert out4.state.shares == bought

    # 第 5 日：low <= stop_loss_price(10.07)，但收盘 close 10.9 未触发 stop_loss 条件 → 不卖
    out5 = _step(book, out4.state, stock, index, breadth, 5, specs)
    assert out5.trades == [] and out5.orders == []
    assert out5.state.shares == bought
    assert out5.state.latch is False
    assert out5.state.pending_order is None
    assert _events_of(out5, "intrabar_exit") == []
    assert _events_of(out5, "order_generated") == []

    # 第 6 日：close 10.5 < ma2 10.7 → stop_loss 条件为真 → T 日收盘价卖出
    out6 = _step(book, out5.state, stock, index, breadth, 6, specs)
    assert len(out6.trades) == 1
    sell = out6.trades[0]
    assert sell["date"] == _ds(6)
    assert sell["side"] == "sell"
    assert sell["price"] == pytest.approx(closes[6])
    assert sell["shares"] == bought
    assert sell["reason"] == "stop_loss"
    assert out6.state.shares == 0 and out6.state.buy_date is None
    assert out6.state.pending_order is None
    assert out6.orders == [{
        "order_date": _ds(6),
        "exec_date": _ds(6),
        "side": "sell",
        "shares": bought,
        "status": "filled",
        "reason": "stop_loss",
    }]
    assert _events_of(out6, "intrabar_exit") == []
    assert _events_of(out6, "order_generated")[0]["reason"] == "stop_loss"


def test_take_profit_blocked_by_limit_down_or_suspension_and_open_gap_fill():
    index, breadth = _market()
    book = _book()
    spec = _spec(
        exit=("close > 999999",),
        stop_loss=(),
        take_profit_condition="high >= 999999",
        take_profit_price="volume * 0.0 + 10.5",
    )
    specs = {SPEC_PATH: spec}

    def _holding_state() -> PaperState:
        return PaperState(
            cash=50_000.0, shares=1000, buy_date=_ds(3), owner_spec=SPEC_PATH
        )

    # (a) 开盘/成交价跌停：open=9.0，tp=8.9 → fill=max(9.0,8.9)=9.0 处于跌停价，
    #     `_can_trade` 拦截，不成交、不置 latch、不产生委托
    stock_a = _stock([10.0] * N_ROWS, opens=[10.0] * N_ROWS, highs=[10.5] * N_ROWS,
                     lows=[8.9] * N_ROWS)
    stock_a.loc[5, "open"] = 9.0
    stock_a.loc[5, "high"] = 10.5
    stock_a.loc[5, "low"] = 8.9
    out_a = _step(book, _holding_state(), stock_a, index, breadth, 5,
                  {SPEC_PATH: _spec(exit=("close > 999999",), stop_loss=(),
                                    take_profit_condition="high >= 999999",
                                    take_profit_price="volume * 0.0 + 8.9")})
    assert out_a.trades == [] and out_a.orders == []
    assert out_a.state.shares == 1000 and out_a.state.latch is False
    assert out_a.state.pending_order is None
    assert _events_of(out_a, "intrabar_exit") == []
    assert _events_of(out_a, "order_expired") == []

    # (b) 停牌（volume=0）且 high>=tp → 止盈被拦截，不顺延、不置 latch
    vols = [100_000.0] * N_ROWS
    vols[5] = 0.0
    stock_b = _stock([10.0] * N_ROWS, highs=[10.6] * N_ROWS, lows=[9.9] * N_ROWS,
                     volumes=vols)
    out_b = _step(book, _holding_state(), stock_b, index, breadth, 5, specs)
    assert out_b.trades == [] and out_b.orders == []
    assert out_b.state.shares == 1000 and out_b.state.latch is False
    assert _events_of(out_b, "intrabar_exit") == []

    # (c) 高开跳空：open=10.8 > tp=10.5 且 high=11.0>=tp → 成交价 max(open,tp)=10.8
    stock_c = _stock([10.0] * N_ROWS, opens=[10.0] * N_ROWS, highs=[10.6] * N_ROWS,
                     lows=[9.9] * N_ROWS)
    stock_c.loc[5, "open"] = 10.8
    stock_c.loc[5, "high"] = 11.0
    stock_c.loc[5, "low"] = 10.7
    out_c = _step(book, _holding_state(), stock_c, index, breadth, 5, specs)
    assert len(out_c.trades) == 1
    trade = out_c.trades[0]
    assert trade["date"] == _ds(5)
    assert trade["side"] == "sell"
    assert trade["price"] == pytest.approx(10.8)
    assert trade["shares"] == 1000
    assert trade["reason"] == "take_profit_price"
    assert out_c.state.shares == 0 and out_c.state.buy_date is None
    # 平盘下 stage entry（close > ma2）不全真 → 盘中止盈置位的 latch 按原规则当日解除
    assert out_c.state.latch is False
    assert out_c.state.pending_order is None
    intrabar = _events_of(out_c, "intrabar_exit")
    assert len(intrabar) == 1
    assert intrabar[0]["kind"] == "take_profit"
    assert intrabar[0]["price"] == pytest.approx(10.8)
    assert intrabar[0]["trigger_price"] == pytest.approx(10.5)


def test_take_profit_skips_position_bought_today():
    """T+1：buy_date == today 的持仓即便 high >= tp 也不触发盘中止盈。"""
    index, breadth = _market()
    book = _book()
    specs = {SPEC_PATH: _spec(
        exit=("close > 999999",), stop_loss=(),
        take_profit_condition="high >= 999999",
        take_profit_price="volume * 0.0 + 10.0",
    )}
    state = PaperState(
        cash=50_000.0, shares=1000, buy_date=_ds(5), owner_spec=SPEC_PATH
    )
    stock = _stock(
        [10.0] * N_ROWS,
        highs=[10.5] * N_ROWS,
        lows=[9.5] * N_ROWS,
    )
    out = _step(book, state, stock, index, breadth, 5, specs)
    assert out.trades == [] and out.orders == []
    assert out.state.shares == 1000
    assert out.state.buy_date == _ds(5)
    assert out.state.owner_spec == SPEC_PATH
    assert out.state.latch is False
    assert out.state.pending_order is None
    assert _events_of(out, "intrabar_exit") == []
    assert _events_of(out, "order_generated") == []
    assert _events_of(out, "trade") == []


# --------------------------------------------------------------- 6. 停牌 / 跌停阻止卖出


def test_suspended_and_limit_down_block_sell():
    index, breadth = _market()
    book = _book()
    owner_spec = _spec(
        exit=("close > 0",),
        stop_loss=(),
        take_profit_condition="high >= 999999",
    )
    specs = {SPEC_PATH: owner_spec}

    def _held_state() -> PaperState:
        return PaperState(
            cash=50_000.0,
            shares=1000,
            buy_date=_ds(3),
            owner_spec=SPEC_PATH,
            scenario="bull",
            streak=1,
        )

    # (a) 停牌：volume = 0
    vols = [100_000.0] * N_ROWS
    vols[6] = 0.0
    stock_susp = _flat_stock().assign(volume=vols)
    state_a = _held_state()
    out_a = _step(book, state_a, stock_susp, index, breadth, 6, specs)
    assert out_a.trades == []
    assert out_a.orders == [{
        "order_date": _ds(6),
        "exec_date": _ds(6),
        "side": "sell",
        "shares": 0,
        "status": "expired",
        "reason": "limit_up_or_suspended",
    }]
    assert out_a.state.shares == 1000
    assert out_a.state.buy_date == _ds(3)
    assert out_a.state.owner_spec == SPEC_PATH
    assert out_a.state.cash == pytest.approx(50_000.0)
    assert out_a.state.latch is False
    assert out_a.state.pending_order is None
    assert _events_of(out_a, "order_generated")[0]["order_date"] == _ds(6)
    assert _events_of(out_a, "order_expired") == [{
        "date": _ds(6),
        "type": "order_expired",
        "order_date": _ds(6),
        "side": "sell",
        "reason": "limit_up_or_suspended",
        "order_reason": "exit",
    }]
    assert _events_of(out_a, "order_filled") == []
    assert _events_of(out_a, "trade") == []

    # 被拦截的卖单不顺延：第 7 日恢复交易后按当日新信号重新生成并当日收盘成交
    out_a7 = _step(book, out_a.state, _flat_stock(), index, breadth, 7, specs)
    assert out_a7.orders == [{
        "order_date": _ds(7),
        "exec_date": _ds(7),
        "side": "sell",
        "shares": 1000,
        "status": "filled",
        "reason": "exit",
    }]
    assert len(out_a7.trades) == 1
    assert out_a7.trades[0]["date"] == _ds(7)
    assert out_a7.trades[0]["price"] == pytest.approx(10.0)
    assert out_a7.state.shares == 0
    assert out_a7.state.pending_order is None
    assert _events_of(out_a7, "order_expired") == []
    assert _events_of(out_a7, "order_generated")[0]["order_date"] == _ds(7)

    # (b) 收盘跌停：close = 9.0 <= prev_close(10.0) * (1 - 0.097) = 9.03
    closes = [10.0] * N_ROWS
    closes[6] = 9.0
    stock_down = _stock(closes)
    out_b = _step(book, _held_state(), stock_down, index, breadth, 6, specs)
    assert out_b.trades == []
    assert out_b.orders == [{
        "order_date": _ds(6),
        "exec_date": _ds(6),
        "side": "sell",
        "shares": 0,
        "status": "expired",
        "reason": "limit_up_or_suspended",
    }]
    assert out_b.state.shares == 1000
    assert out_b.state.pending_order is None
    assert len(_events_of(out_b, "order_expired")) == 1

    # (c) 对照：正常收盘（close=10.0、量正）→ 当日收盘卖出成交
    out_c = _step(book, _held_state(), _flat_stock(), index, breadth, 6, specs)
    assert len(out_c.trades) == 1 and out_c.trades[0]["side"] == "sell"
    assert out_c.trades[0]["date"] == _ds(6)
    assert out_c.trades[0]["price"] == pytest.approx(10.0)
    assert out_c.trades[0]["shares"] == 1000
    assert out_c.state.shares == 0
    assert out_c.orders == [{
        "order_date": _ds(6),
        "exec_date": _ds(6),
        "side": "sell",
        "shares": 1000,
        "status": "filled",
        "reason": "exit",
    }]


# --------------------------------------------------------------- 7. 板块涨跌停阈值


def test_board_thresholds():
    index, breadth = _market()
    book = _book()

    def _buy_day(board: str | None, price: float) -> StepOutput:
        closes = [10.0] * N_ROWS
        closes[6] = price
        stock = _stock(closes, board=board)
        return _step(book, _initial(), stock, index, breadth, 6)

    def _sell_day(board: str | None, price: float) -> StepOutput:
        closes = [10.0] * N_ROWS
        closes[6] = price
        stock = _stock(closes, board=board)
        state = PaperState(
            cash=50_000.0,
            shares=1000,
            buy_date=_ds(3),
            owner_spec=SPEC_PATH,
        )
        specs = {SPEC_PATH: _spec(
            exit=("close > 0",), stop_loss=(),
            take_profit_condition="high >= 999999",
        )}
        return _step(book, state, stock, index, breadth, 6, specs)

    main_thr = LIMIT_THRESHOLDS["main"]
    st_thr = LIMIT_THRESHOLDS["ST"]
    assert (main_thr, st_thr) == (0.097, 0.05)
    assert LIMIT_THRESHOLDS["创业板"] == 0.20 and LIMIT_THRESHOLDS["科创板"] == 0.20

    # ---- 买入侧 ----
    # main 边界：close == prev * (1 + 9.7%) → 涨停，不成交（缺省 board 列按主板）
    for board in (None, "main"):
        out = _buy_day(board, 10.0 * (1.0 + main_thr))
        assert out.trades == []
        assert out.state.pending_order is None
        assert out.orders[0]["status"] == "expired"
        assert out.orders[0]["reason"] == "limit_up_or_suspended"
        assert (out.orders[0]["order_date"], out.orders[0]["exec_date"]) == (
            _ds(6), _ds(6),
        )

    # main：+6% 未到涨停 → 成交
    out = _buy_day("main", 10.0 * 1.06)
    assert len(out.trades) == 1 and out.trades[0]["side"] == "buy"
    assert out.trades[0]["price"] == pytest.approx(10.6)
    assert out.orders[0]["status"] == "filled"
    assert out.orders[0]["exec_date"] == out.orders[0]["order_date"] == _ds(6)
    assert out.state.pending_order is None

    # ST：+5% 即涨停（边界与超过都拦截），+4% 成交
    out = _buy_day("ST", 10.0 * (1.0 + st_thr))
    assert out.trades == [] and out.orders[0]["reason"] == "limit_up_or_suspended"
    out = _buy_day("ST", 10.0 * 1.06)
    assert out.trades == [] and out.orders[0]["reason"] == "limit_up_or_suspended"
    out = _buy_day("ST", 10.0 * 1.04)
    assert len(out.trades) == 1 and out.trades[0]["price"] == pytest.approx(10.4)

    # 创业板 / 科创板：20% 阈值
    out = _buy_day("创业板", 10.0 * 1.10)
    assert len(out.trades) == 1 and out.orders[0]["status"] == "filled"
    out = _buy_day("创业板", 10.0 * 1.21)
    assert out.trades == [] and out.orders[0]["reason"] == "limit_up_or_suspended"
    out = _buy_day("科创板", 10.0 * 1.25)
    assert out.trades == [] and out.orders[0]["reason"] == "limit_up_or_suspended"
    out = _buy_day("科创板", 10.0 * 1.15)
    assert len(out.trades) == 1 and out.orders[0]["status"] == "filled"

    # ---- 卖出侧 ----
    # main：close == prev * (1 - 9.7%) → 跌停，不成交；正常价成交
    out = _sell_day("main", 10.0 * (1.0 - main_thr))
    assert out.trades == [] and out.orders[0]["reason"] == "limit_up_or_suspended"
    assert out.state.shares == 1000
    assert (out.orders[0]["order_date"], out.orders[0]["exec_date"]) == (
        _ds(6), _ds(6),
    )
    assert out.state.pending_order is None
    out = _sell_day("main", 9.5)
    assert len(out.trades) == 1 and out.trades[0]["price"] == pytest.approx(9.5)
    assert out.trades[0]["date"] == _ds(6)
    assert out.state.shares == 0

    # ST：-5% 即跌停（-5% 边界拦截），-6% 也拦截
    out = _sell_day("ST", 10.0 * (1.0 - st_thr))
    assert out.trades == [] and out.orders[0]["reason"] == "limit_up_or_suspended"
    assert out.state.shares == 1000
    # 同一价格 9.5 对主板（阈值 9.7%）可成交、对 ST（阈值 5%）被拦截
    out = _sell_day("main", 10.0 * (1.0 - st_thr))
    assert len(out.trades) == 1 and out.state.shares == 0


# --------------------------------------------------------------- 8. 事件：run / bonus


def test_events_contain_run_rules_and_bonus():
    closes = [10.0, 10.05, 10.1, 10.2, 10.6] + [
        10.6 + 0.05 * (i - 4) for i in range(5, N_ROWS)
    ]
    opens = [closes[0]] + closes[:-1]
    opens[3] = 10.5  # 第 3 行阴线：open 10.5 → close 10.2
    opens[4] = 10.2  # 第 4 行阳线：open 10.2 <= 前收 10.2，close 10.6 >= 前开 10.5 → 阳包阴
    stock = _stock(closes, opens=opens)
    index, breadth = _market()
    book = _book()
    rules = ("规则甲：缺分时数据，无法判定", "规则乙：需盘口数据，无法判定")
    specs = {SPEC_PATH: _spec(unevaluated_rules=rules)}

    out = _step(book, _initial(), stock, index, breadth, 4, specs)

    run_events = _events_of(out, "run")
    assert len(run_events) == 1
    run = run_events[0]
    assert set(run) == {
        "date", "type", "scenario", "stage", "A", "B", "C", "D",
        "entry_all", "unevaluated_rules",
    }
    assert run["date"] == _ds(4)
    assert run["type"] == "run"
    assert run["scenario"] == "bull"
    assert run["stage"] == SPEC_PATH
    for key in ("A", "B", "C", "D"):
        assert run[key] is True, key  # bull 日四条前提全部成立且为原生 bool
    assert run["entry_all"] is True
    assert run["unevaluated_rules"] == list(rules)

    bonus_events = _events_of(out, "bonus")
    assert len(bonus_events) == 1
    bonus = bonus_events[0]
    assert set(bonus) == {
        "date", "type", "bullish_engulfing", "harami", "harami_cross", "bonus_score",
    }
    assert bonus["date"] == _ds(4)
    assert bonus["type"] == "bonus"
    assert bonus["bullish_engulfing"] is True
    assert bonus["harami"] is False
    assert bonus["harami_cross"] is False
    assert bonus["bonus_score"] == 1
    assert type(bonus["bullish_engulfing"]) is bool
    assert type(bonus["harami"]) is bool
    assert type(bonus["harami_cross"]) is bool
    assert type(bonus["bonus_score"]) is int

    # 首次运行：场景从 None 进入 bull → 发 scenario 事件
    scenario_events = _events_of(out, "scenario")
    assert scenario_events == [{
        "date": _ds(4),
        "type": "scenario",
        "from": None,
        "to": "bull",
        "streak": 1,
    }]
    assert out.state.scenario == "bull"
    assert out.state.previous_scenario is None
    assert out.state.streak == 1

    # 全部输出可 JSON 序列化（无 Timestamp / pd.NA / numpy 标量）
    payload = {
        "trades": out.trades,
        "orders": out.orders,
        "events": out.events,
        "equity_row": out.equity_row,
    }
    round_trip = json.loads(json.dumps(payload, ensure_ascii=False, allow_nan=False))
    assert round_trip == payload
    assert set(out.equity_row) == {
        "date", "cash", "market_value", "equity", "index_close", "scenario", "stage",
    }
    assert out.equity_row["date"] == _ds(4)
    assert out.equity_row["scenario"] == "bull"
    assert out.equity_row["stage"] == SPEC_PATH
    assert out.equity_row["index_close"] == pytest.approx(3004.0)
    # 首日 bull + entry 全真 → T 日收盘价买入；现金/市值/权益同步变化
    assert out.state.pending_order is None
    assert len(out.trades) == 1 and out.trades[0]["side"] == "buy"
    assert out.trades[0]["date"] == _ds(4)
    assert out.trades[0]["price"] == pytest.approx(closes[4])
    assert out.trades[0]["shares"] == out.state.shares > 0
    assert out.equity_row["cash"] == pytest.approx(out.state.cash)
    assert out.equity_row["cash"] < 100_000.0
    assert out.equity_row["market_value"] == pytest.approx(
        out.state.shares * closes[4]
    )
    assert out.equity_row["equity"] == pytest.approx(
        out.state.cash + out.state.shares * closes[4]
    )
    assert out.equity_row["equity"] < 100_000.0  # 首日买入成本
    assert [event["type"] for event in out.events] == [
        "scenario", "order_generated", "order_filled", "trade", "run", "bonus",
    ]


def test_insufficient_scenario_has_no_stage_and_null_conditions():
    stock = _stock([10.0 + 0.05 * i for i in range(N_ROWS)])
    index, breadth = _market()
    out = _step(_book(), _initial(), stock, index, breadth, 1)

    run = _events_of(out, "run")[0]
    assert run["scenario"] == "insufficient"
    assert run["stage"] is None
    assert run["entry_all"] is None
    # 第 1 行：MA2 已成形（A 有定义）、B/C 恒有定义、D 回看不足 → None
    assert run["A"] is True
    assert run["B"] is True
    assert run["C"] is True
    assert run["D"] is None
    assert out.state.scenario == "insufficient"
    assert out.state.pending_order is None
    assert out.equity_row["scenario"] == "insufficient"
    assert out.equity_row["stage"] == ""
    # 数据不足时即使 stage_map 给 insufficient 配了 spec 也按空仓（stage=None）
    book = _book({"bull": SPEC_PATH, "insufficient": SPEC_PATH})
    out2 = _step(book, _initial(), stock, index, breadth, 1)
    assert _events_of(out2, "run")[0]["stage"] is None
    assert out2.state.pending_order is None


# --------------------------------------------------------------- 9. 入参不被修改 / 未来行被忽略


def test_inputs_not_mutated_and_future_rows_ignored():
    # 今日 = 第 5 行；第 6 行起为"未来"：价格/指数/广度全部与今日无关，且最后一行
    # 构造出与今日不同的阳包阴形态，若未忽略未来行会污染 bonus 事件。
    base_closes = [10.0, 10.05, 10.1, 10.2, 10.3, 10.4]
    future_closes = [9.0 - 0.1 * k for k in range(18)]  # 第 6~23 行：9.0 → 7.3
    last_close = [8.0]  # 第 24 行：8.0 > 前开 7.4 → 阳包阴（未来行）
    closes = base_closes + future_closes + last_close
    assert len(closes) == N_ROWS
    stock = _stock(closes)
    market_closes = [3000.0 + i for i in range(6)] + [1000.0 - 10.0 * i for i in range(19)]
    index, breadth = _market(
        up=[200] * 6 + [0] * 19, down=[5] * 6 + [500] * 19, index_closes=market_closes
    )
    # 证明未来最后一行确实构成阳包阴（否则测试无区分力）
    assert bool(detect_patterns(stock).iloc[-1]["bullish_engulfing"]) is True

    book = _book()
    trunc = (stock.iloc[:6].copy(), index.iloc[:6].copy(), breadth.iloc[:6].copy())
    stock_t, index_t, breadth_t = trunc

    state4 = _step(book, _initial(), stock_t, index_t, breadth_t, 4)
    assert state4.state.pending_order is None
    assert state4.state.shares > 0 and state4.state.buy_date == _ds(4)
    assert len(state4.trades) == 1 and state4.trades[0]["side"] == "buy"
    assert state4.trades[0]["price"] == pytest.approx(10.3)

    stock_full_before = stock.copy(deep=True)
    index_full_before = index.copy(deep=True)
    breadth_full_before = breadth.copy(deep=True)
    state_before = copy.deepcopy(state4.state)

    out_trunc = _step(book, state4.state, stock_t, index_t, breadth_t, 5)
    # 传入含未来行的完整帧（DayData 不裁剪，由 step 自己过滤）
    out_full = step_paper_day(book, state4.state, _day(stock, index, breadth, 5, full=True), SPECS)

    # 输出一致（仅使用 <= trade_date 的行）
    assert out_full.state == out_trunc.state
    assert out_full.trades == out_trunc.trades
    assert out_full.orders == out_trunc.orders
    assert out_full.events == out_trunc.events
    assert out_full.equity_row == out_trunc.equity_row
    # 首日买入已在第 4 日收盘成交；第 5 日仅持有（exit/stop 恒假）→ 无成交无委托
    assert out_trunc.trades == [] and out_trunc.orders == []
    assert out_trunc.state.pending_order is None
    assert out_trunc.state.shares == state4.state.shares
    assert out_full.equity_row["index_close"] == pytest.approx(3005.0)
    # bonus 取今日（第 5 行）形态（全假/0），而非未来最后一行（阳包阴/1）
    bonus = _events_of(out_full, "bonus")[0]
    assert bonus == {
        "date": _ds(5),
        "type": "bonus",
        "bullish_engulfing": False,
        "harami": False,
        "harami_cross": False,
        "bonus_score": 0,
    }

    # 输入帧不被修改
    pd.testing.assert_frame_equal(stock, stock_full_before)
    pd.testing.assert_frame_equal(index, index_full_before)
    pd.testing.assert_frame_equal(breadth, breadth_full_before)
    # 输入 state 不被修改（pending_order 恒为 None）
    assert state4.state == state_before
    assert state4.state.pending_order is None
    assert state4.trades[0]["date"] == _ds(4)
    assert state4.trades[0]["side"] == "buy"
    assert state4.trades[0]["price"] == pytest.approx(10.3)

    # 乱序输入（含未来行）同样被排序后正确处理，且不改输入顺序
    stock_shuf = stock.sample(frac=1.0, random_state=11).reset_index(drop=True)
    index_shuf = index.sample(frac=1.0, random_state=12).reset_index(drop=True)
    breadth_shuf = breadth.sample(frac=1.0, random_state=13).reset_index(drop=True)
    stock_shuf_before = stock_shuf.copy(deep=True)
    index_shuf_before = index_shuf.copy(deep=True)
    breadth_shuf_before = breadth_shuf.copy(deep=True)
    out_shuf = _step(
        book,
        state4.state,
        stock_shuf,
        index_shuf,
        breadth_shuf,
        5,
        full=True,
    )
    assert out_shuf.state == out_trunc.state
    assert out_shuf.trades == out_trunc.trades
    assert out_shuf.orders == out_trunc.orders
    assert out_shuf.events == out_trunc.events
    assert out_shuf.equity_row == out_trunc.equity_row
    pd.testing.assert_frame_equal(stock_shuf, stock_shuf_before)
    pd.testing.assert_frame_equal(index_shuf, index_shuf_before)
    pd.testing.assert_frame_equal(breadth_shuf, breadth_shuf_before)


# --------------------------------------------------------------- 10. 旧 pending_order 显式拒绝


def test_non_null_pending_order_is_rejected():
    """新运行不再读取/执行/生成 pending_order；任何非空旧 pending 明确 ValueError。"""
    stock = _flat_stock()
    index, breadth = _market()
    book = _book()

    old_orders = [
        # 旧版次日开盘买单（形状完全合法，也必须拒绝）
        {
            "order_date": _ds(4), "side": "buy",
            "reason": "entry", "spec_path": SPEC_PATH,
        },
        # 旧版次日开盘全卖单
        {
            "order_date": _ds(4), "side": "sell",
            "reason": "exit", "spec_path": SPEC_PATH,
        },
        # 旧版风控 reduce 部分卖单（带 shares）
        {
            "order_date": _ds(4), "side": "sell",
            "reason": "risk_reduce", "spec_path": SPEC_PATH, "shares": 500,
        },
        # 旧版风控 clear 卖单
        {
            "order_date": _ds(4), "side": "sell",
            "reason": "risk_clear", "spec_path": SPEC_PATH,
        },
    ]
    for pending in old_orders:
        state = _initial()
        state.pending_order = dict(pending)
        with pytest.raises(ValueError) as excinfo:
            _step(book, state, stock, index, breadth, 5)
        message = str(excinfo.value)
        assert "pending_order" in message
        assert "None" in message
        assert "新建账本" in message
        assert "次日开盘" in message  # 提示旧语义已取消
        # 拒绝发生在任何成交/状态推进之前，输入对象未被修改
        assert state.pending_order == pending
        assert state.shares == 0 and state.cash == 100_000.0

    # 即使处于 preheat/无 spec 的日子，只要输入 state 带旧 pending 也先拒绝
    state = _initial()
    state.pending_order = {
        "order_date": "2024-01-05", "side": "buy",
        "reason": "entry", "spec_path": "stages/missing.signal.json",
    }
    with pytest.raises(ValueError, match="pending_order"):
        _step(book, state, stock, index, breadth, 0)

    # 非 Mapping 的 pending 仍以 pending_order 字段名报错
    state = _initial()
    state.pending_order = ["bad"]  # type: ignore[assignment]
    with pytest.raises(ValueError, match="pending_order"):
        _step(book, state, stock, index, breadth, 5)


def test_missing_or_duplicate_trade_date_row_raises():
    stock = _stock([10.0 + 0.02 * i for i in range(N_ROWS)])
    index, breadth = _market()
    book = _book()
    today = DATES[5]
    today_str = _ds(5)

    # 个股缺当日行
    with pytest.raises(ValueError) as excinfo:
        _step(book, _initial(), stock.iloc[:5], index, breadth, 5)
    assert "stock" in str(excinfo.value) and today_str in str(excinfo.value)

    # 指数缺当日行
    with pytest.raises(ValueError) as excinfo:
        step_paper_day(
            book,
            _initial(),
            DayData(today, stock.iloc[:6].copy(), index.iloc[:4].copy(), breadth.iloc[:6].copy()),
            SPECS,
        )
    assert "index" in str(excinfo.value) and today_str in str(excinfo.value)

    # 广度缺当日行
    with pytest.raises(ValueError) as excinfo:
        step_paper_day(
            book,
            _initial(),
            DayData(today, stock.iloc[:6].copy(), index.iloc[:6].copy(), breadth.iloc[:4].copy()),
            SPECS,
        )
    assert "breadth" in str(excinfo.value) and today_str in str(excinfo.value)

    # 当日重复行（各帧）
    stock_dup = pd.concat([stock, stock.iloc[[5]]], ignore_index=True)
    with pytest.raises(ValueError) as excinfo:
        step_paper_day(
            book,
            _initial(),
            DayData(today, stock_dup, index, breadth),
            SPECS,
        )
    assert "stock" in str(excinfo.value) and today_str in str(excinfo.value)

    index_dup = pd.concat([index, index.iloc[[5]]], ignore_index=True)
    with pytest.raises(ValueError) as excinfo:
        step_paper_day(
            book,
            _initial(),
            DayData(today, stock, index_dup, breadth),
            SPECS,
        )
    assert "index" in str(excinfo.value) and today_str in str(excinfo.value)

    breadth_dup = pd.concat([breadth, breadth.iloc[[5]]], ignore_index=True)
    with pytest.raises(ValueError) as excinfo:
        step_paper_day(
            book,
            _initial(),
            DayData(today, stock, index, breadth_dup),
            SPECS,
        )
    assert "breadth" in str(excinfo.value) and today_str in str(excinfo.value)

    # 历史区间内重复日期（非当日）也拒绝
    stock_hist_dup = pd.concat([stock, stock.iloc[[3]]], ignore_index=True)
    with pytest.raises(ValueError) as excinfo:
        step_paper_day(book, _initial(), DayData(today, stock_hist_dup, index, breadth), SPECS)
    assert "stock" in str(excinfo.value) and _ds(3) in str(excinfo.value)


def test_missing_spec_key_raises_naming_path():
    stock = _stock([10.0 + 0.05 * i for i in range(N_ROWS)])
    index, breadth = _market()
    missing_path = "stages/no-such.signal.json"

    # 1) stage_map 指向的 spec 缺失（bull 日）
    book = _book({"bull": missing_path, "bear": None})
    with pytest.raises(ValueError) as excinfo:
        _step(book, _initial(), stock, index, breadth, 4)
    assert missing_path in str(excinfo.value)

    # 2) 持仓中 owner_spec 缺失
    state = PaperState(
        cash=50_000.0,
        shares=1000,
        buy_date=_ds(3),
        owner_spec=OTHER_PATH,
    )
    with pytest.raises(ValueError) as excinfo:
        _step(_book(), state, stock, index, breadth, 5)
    assert OTHER_PATH in str(excinfo.value)

    # 3) 旧 pending_order 的 spec_path 不再作为 specs 依赖加载；非空 pending 一律先拒绝
    state = _initial()
    state.pending_order = {
        "order_date": _ds(4), "side": "buy", "reason": "entry", "spec_path": OTHER_PATH,
    }
    with pytest.raises(ValueError, match="pending_order") as excinfo:
        _step(_book(), state, stock, index, breadth, 5)
    assert "新建账本" in str(excinfo.value)

    state = PaperState(
        cash=50_000.0,
        shares=1000,
        buy_date=_ds(3),
        owner_spec=SPEC_PATH,
        pending_order={
            "order_date": _ds(4), "side": "sell", "reason": "exit", "spec_path": OTHER_PATH,
        },
    )
    with pytest.raises(ValueError, match="pending_order") as excinfo:
        _step(_book(), state, stock, index, breadth, 5)
    assert "新建账本" in str(excinfo.value)

    # 4) specs 值不是 SignalSpec → ValueError 点名路径
    with pytest.raises(ValueError) as excinfo:
        _step(_book(), _initial(), stock, index, breadth, 4, {SPEC_PATH: "not-a-spec"})  # type: ignore[dict-item]
    assert SPEC_PATH in str(excinfo.value)


# --------------------------------------------------------------- 11. 表达式求值校验


def test_price_expression_nan_or_non_numeric_raises():
    # 第 2 行即进入 bull（W=2、K=1）：ma(close, 5) 在仅 3 行时未成形 → NaN
    config = ScenarioConfig(
        index_ma_window=2,
        breadth_up_threshold=100,
        limit_down_threshold=50,
        false_reversal_lookback_days=1,
    )
    book = _book(config=config)
    stock = _stock([10.0, 10.1, 10.2])
    index, breadth = _market(n=3)

    # 先确认第 2 行确实判定为 bull（否则测不到价格表达式）
    base = _step(book, _initial(), stock, index, breadth, 2)
    assert base.state.scenario == "bull"
    assert _events_of(base, "run")[0]["stage"] == SPEC_PATH

    bad_expr = "ma(close, 5) * 0.9"
    specs = {SPEC_PATH: _spec(stop_loss_price=bad_expr)}
    with pytest.raises(ValueError) as excinfo:
        _step(book, _initial(), stock, index, breadth, 2, specs)
    assert bad_expr in str(excinfo.value)
    assert _ds(2) in str(excinfo.value)

    # 止盈价表达式结果为布尔（非数值）→ ValueError 点名表达式
    bool_expr = "close > 5"
    specs2 = {SPEC_PATH: _spec(take_profit_price=bool_expr)}
    with pytest.raises(ValueError) as excinfo:
        _step(book, _initial(), stock, index, breadth, 2, specs2)
    assert bool_expr in str(excinfo.value)

    # 引用不允许的列 → evaluate_expression 抛 ValueError 点名表达式与列
    specs3 = {SPEC_PATH: _spec(entry=("total > 0",))}
    with pytest.raises(ValueError) as excinfo:
        _step(book, _initial(), stock, index, breadth, 2, specs3)
    assert "total" in str(excinfo.value)


def test_bool_expression_today_nan_raises():
    """布尔条件引用的列今日（或 lookback 尾部窗口内）为 NaN 必须硬失败。

    ``signal.evaluate_expression`` 会把 NaN 比较强制为 False，因此若不在求值前
    校验被引用列的缺失，今日 high/low 缺失或预热不足会被静默当作条件不成立，
    可能吞掉止损/离场条件。
    """
    closes = [10.0 + 0.05 * i for i in range(N_ROWS)]
    index, breadth = _market()

    # (a) 今日 high=NaN 且 entry=("high > ma(high, 2)",) → 不得静默当作 False
    highs = [c + 0.1 for c in closes]
    highs[5] = float("nan")
    stock_high_nan = _stock(closes, highs=highs)
    specs_entry = {SPEC_PATH: _spec(entry=("high > ma(high, 2)",))}
    with pytest.raises(ValueError) as excinfo:
        _step(_book(), _initial(), stock_high_nan, index, breadth, 5, specs_entry)
    message = str(excinfo.value)
    assert "high > ma(high, 2)" in message
    assert "列 'high'" in message
    assert _ds(5) in message

    # (b) 今日 low=NaN + 持仓 owner_spec 的 stop_loss=("low < ma(low, 2)",)
    #     → 不得吞掉止损条件
    lows = [c - 0.1 for c in closes]
    lows[5] = float("nan")
    stock_low_nan = _stock(closes, lows=lows)
    specs_stop = {
        SPEC_PATH: _spec(
            exit=("close > 999999",),
            stop_loss=("low < ma(low, 2)",),
        )
    }
    state = PaperState(
        cash=50_000.0, shares=1000, buy_date=_ds(3), owner_spec=SPEC_PATH
    )
    with pytest.raises(ValueError) as excinfo:
        _step(_book(), state, stock_low_nan, index, breadth, 5, specs_stop)
    message = str(excinfo.value)
    assert "low < ma(low, 2)" in message
    assert "列 'low'" in message
    assert _ds(5) in message

    # (c) 今日无缺失但 lookback 尾部窗口内（昨日第 4 行）high=NaN → 同样报错并点名缺失日期
    highs_tail = [c + 0.1 for c in closes]
    highs_tail[4] = float("nan")
    stock_tail_nan = _stock(closes, highs=highs_tail)
    with pytest.raises(ValueError) as excinfo:
        _step(_book(), _initial(), stock_tail_nan, index, breadth, 5, specs_entry)
    message = str(excinfo.value)
    assert "high > ma(high, 2)" in message
    assert "列 'high'" in message
    assert _ds(4) in message


def test_bool_expression_insufficient_warmup_raises():
    """历史不足（ma(close,20) 仅 5 行）必须显式报错；历史充足时正常求值。"""
    short_stock = _stock([10.0 + 0.05 * i for i in range(5)])
    short_index, short_breadth = _market(n=5)
    specs = {SPEC_PATH: _spec(entry=("close > ma(close, 20)",))}
    with pytest.raises(ValueError) as excinfo:
        _step(_book(), _initial(), short_stock, short_index, short_breadth, 4, specs)
    message = str(excinfo.value)
    assert "close > ma(close, 20)" in message
    assert "预热不足" in message
    assert "close" in message
    assert _ds(4) in message

    # 正向对照：同一表达式在 25 行历史下正常求值（entry 全真 → 当日收盘买入）
    long_stock = _stock([10.0 + 0.05 * i for i in range(N_ROWS)])
    index, breadth = _market()
    out = _step(_book(), _initial(), long_stock, index, breadth, N_ROWS - 1, specs)
    assert out.state.scenario == "bull"
    run = _events_of(out, "run")[0]
    assert run["entry_all"] is True
    assert out.state.pending_order is None
    assert len(out.trades) == 1 and out.trades[0]["side"] == "buy"
    assert out.trades[0]["date"] == _ds(N_ROWS - 1)
    assert out.trades[0]["price"] == pytest.approx(10.0 + 0.05 * (N_ROWS - 1))
    assert out.state.shares == out.trades[0]["shares"] > 0
    assert out.state.buy_date == _ds(N_ROWS - 1)
    assert out.orders == [{
        "order_date": _ds(N_ROWS - 1),
        "exec_date": _ds(N_ROWS - 1),
        "side": "buy",
        "shares": out.trades[0]["shares"],
        "status": "filled",
        "reason": "entry",
    }]


# --------------------------------------------------------------- 12. 卖单原因优先级


def test_sell_reason_priority_exit_then_stop_then_take_profit():
    stock = _flat_stock()
    index, breadth = _market()
    book = _book()

    def _holding_state() -> PaperState:
        return PaperState(
            cash=50_000.0,
            shares=1000,
            buy_date=_ds(3),
            owner_spec=SPEC_PATH,
        )

    always_true = "close < 9999999"
    always_false = "close > 9999999"
    tp_true = "high >= 0"

    cases = [
        # (exit, stop_loss, tp_cond, expected_reason)
        ((always_true,), (always_true,), tp_true, "exit"),
        ((always_false,), (always_true,), tp_true, "stop_loss"),
        ((always_false,), (always_false,), tp_true, "take_profit"),
        ((always_false,), (always_false,), "high >= 9999999", None),
    ]
    for exit_expr, stop_expr, tp_expr, expected in cases:
        specs = {
            SPEC_PATH: _spec(
                exit=exit_expr,
                stop_loss=stop_expr,
                take_profit_condition=tp_expr,
            )
        }
        out = _step(book, _holding_state(), stock, index, breadth, 5, specs)
        assert out.state.pending_order is None
        assert out.state.latch is False
        if expected is None:
            assert out.state.shares == 1000
            assert out.trades == [] and out.orders == []
            assert _events_of(out, "order_generated") == []
            assert _events_of(out, "order_filled") == []
        else:
            # 任一 owner 离场条件在 T 日收盘为真 → T 日收盘价全卖
            assert len(out.trades) == 1
            sell = out.trades[0]
            assert sell["date"] == _ds(5)
            assert sell["side"] == "sell"
            assert sell["price"] == pytest.approx(10.0)
            assert sell["shares"] == 1000
            assert sell["reason"] == expected
            assert out.state.shares == 0
            assert out.state.buy_date is None and out.state.owner_spec is None
            assert out.orders == [{
                "order_date": _ds(5),
                "exec_date": _ds(5),
                "side": "sell",
                "shares": 1000,
                "status": "filled",
                "reason": expected,
            }]
            assert _events_of(out, "order_generated") == [{
                "date": _ds(5),
                "type": "order_generated",
                "order_date": _ds(5),
                "side": "sell",
                "reason": expected,
                "spec_path": SPEC_PATH,
            }]
            filled = _events_of(out, "order_filled")
            assert len(filled) == 1
            assert filled[0]["order_date"] == _ds(5)
            assert filled[0]["side"] == "sell"
            assert filled[0]["reason"] == expected
            assert filled[0]["shares"] == 1000
            assert filled[0]["price"] == pytest.approx(10.0)
            assert _events_of(out, "intrabar_exit") == []


# --------------------------------------------------------------- 13. 卖出委托 T+1 / 资金不足 / 脏状态


def test_sell_t_plus_one_and_cash_insufficient_and_bad_state():
    stock = _flat_stock()
    index, breadth = _market()
    book = _book()
    owner_exit = _spec(
        exit=("close > 0",), stop_loss=(),
        take_profit_condition="high >= 999999",
    )
    specs = {SPEC_PATH: owner_exit}

    # 卖单遇 T+1（buy_date == today）→ 当日 expired / t_plus_one，持仓与现金不变
    state = PaperState(
        cash=50_000.0,
        shares=1000,
        buy_date=_ds(5),
        owner_spec=SPEC_PATH,
    )
    out = _step(book, state, stock, index, breadth, 5, specs)
    assert out.trades == []
    assert out.orders == [{
        "order_date": _ds(5),
        "exec_date": _ds(5),
        "side": "sell",
        "shares": 0,
        "status": "expired",
        "reason": "t_plus_one",
    }]
    assert out.state.shares == 1000
    assert out.state.buy_date == _ds(5)
    assert out.state.owner_spec == SPEC_PATH
    assert out.state.cash == pytest.approx(50_000.0)
    assert out.state.latch is False
    assert out.state.pending_order is None
    expired = _events_of(out, "order_expired")
    assert expired == [{
        "date": _ds(5),
        "type": "order_expired",
        "order_date": _ds(5),
        "side": "sell",
        "reason": "t_plus_one",
        "order_reason": "exit",
    }]
    assert _events_of(out, "order_generated")[0]["reason"] == "exit"
    assert _events_of(out, "order_filled") == []
    assert _events_of(out, "trade") == []

    # 次一交易日 T+1 解除 → 重新求值（exit 仍真）并按当日收盘价卖出
    out6 = _step(book, out.state, stock, index, breadth, 6, specs)
    assert out6.orders == [{
        "order_date": _ds(6),
        "exec_date": _ds(6),
        "side": "sell",
        "shares": 1000,
        "status": "filled",
        "reason": "exit",
    }]
    assert len(out6.trades) == 1
    assert out6.trades[0]["date"] == _ds(6)
    assert out6.trades[0]["price"] == pytest.approx(10.0)
    assert out6.trades[0]["shares"] == 1000
    assert out6.state.shares == 0
    assert out6.state.pending_order is None
    assert _events_of(out6, "order_expired") == []

    # 买单现金不足 1 手 → 当日 expired / cash_insufficient，现金不变
    rising = _stock([10.0 + 0.05 * i for i in range(N_ROWS)])
    state = _initial(cash=500.0)
    out = _step(book, state, rising, index, breadth, 5)
    assert out.trades == []
    assert out.orders == [{
        "order_date": _ds(5),
        "exec_date": _ds(5),
        "side": "buy",
        "shares": 0,
        "status": "expired",
        "reason": "cash_insufficient",
    }]
    assert out.state.shares == 0
    assert out.state.cash == pytest.approx(500.0)
    assert out.state.pending_order is None
    assert _events_of(out, "order_generated")[0]["reason"] == "entry"
    assert _events_of(out, "order_expired") == [{
        "date": _ds(5),
        "type": "order_expired",
        "order_date": _ds(5),
        "side": "buy",
        "reason": "cash_insufficient",
        "order_reason": "entry",
    }]

    # 持仓中带入旧 pending 买入委托 → 显式 ValueError（不再按旧规则执行）
    state = PaperState(
        cash=50_000.0,
        shares=1000,
        buy_date=_ds(3),
        owner_spec=SPEC_PATH,
        pending_order={
            "order_date": _ds(5),
            "side": "buy",
            "reason": "entry",
            "spec_path": SPEC_PATH,
        },
    )
    with pytest.raises(ValueError, match="pending_order"):
        _step(book, state, stock, index, breadth, 5)


# --------------------------------------------------------------- 15. 场景 streak / 切换事件


def test_scenario_streak_and_change_events():
    stock = _flat_stock()  # 恒定 10.0：entry/exit 恒假，不产生任何委托
    up = [200] * 5 + [50] + [200] * (N_ROWS - 6)
    index, breadth = _market(up=up)
    book = _book()

    out3 = _step(book, _initial(), stock, index, breadth, 3)
    assert out3.state.scenario == "bull"
    assert out3.state.previous_scenario is None
    assert out3.state.streak == 1
    assert _events_of(out3, "scenario") == [{
        "date": _ds(3), "type": "scenario", "from": None, "to": "bull", "streak": 1,
    }]

    # 连续第 2 天 bull：streak+1、previous=bull、无 scenario 事件
    out4 = _step(book, out3.state, stock, index, breadth, 4)
    assert out4.state.scenario == "bull"
    assert out4.state.previous_scenario == "bull"
    assert out4.state.streak == 2
    assert _events_of(out4, "scenario") == []

    # 第 5 天转熊：切换事件 from bull → bear、streak 归 1
    out5 = _step(book, out4.state, stock, index, breadth, 5)
    assert out5.state.scenario == "bear"
    assert out5.state.previous_scenario == "bull"
    assert out5.state.streak == 1
    assert _events_of(out5, "scenario") == [{
        "date": _ds(5), "type": "scenario", "from": "bull", "to": "bear", "streak": 1,
    }]

    # 第 6 天回牛：切换事件 from bear → bull
    out6 = _step(book, out5.state, stock, index, breadth, 6)
    assert out6.state.scenario == "bull"
    assert out6.state.previous_scenario == "bear"
    assert out6.state.streak == 1
    assert _events_of(out6, "scenario") == [{
        "date": _ds(6), "type": "scenario", "from": "bear", "to": "bull", "streak": 1,
    }]

    # 第 7 天仍牛：streak=2，无事件
    out7 = _step(book, out6.state, stock, index, breadth, 7)
    assert out7.state.streak == 2
    assert _events_of(out7, "scenario") == []

    # 全程无交易、无委托（恒定价格下 entry/exit 恒假）
    for out in (out3, out4, out5, out6, out7):
        assert out.trades == [] and out.orders == []
        assert out.state.pending_order is None
        assert out.state.shares == 0


# --------------------------------------------------------------- 16. 输入校验（帧 / 状态 / 撮合边界）


def test_frame_and_state_validation_errors():
    stock = _flat_stock()
    index, breadth = _market()
    book = _book()
    today = DATES[5]

    def _run(stock_frame=stock, index_frame=index, breadth_frame=breadth, state=None, i=5):
        return _step(
            book,
            _initial() if state is None else state,
            stock_frame,
            index_frame,
            breadth_frame,
            i,
        )

    # 非 DataFrame
    with pytest.raises(ValueError, match="stock"):
        step_paper_day(book, _initial(), DayData(today, "bad", index, breadth), SPECS)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="book"):
        step_paper_day("bad", _initial(), _day(stock, index, breadth, 5), SPECS)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="state"):
        step_paper_day(book, {"cash": 1.0}, _day(stock, index, breadth, 5), SPECS)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="day"):
        step_paper_day(book, _initial(), {"trade_date": today}, SPECS)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="specs"):
        step_paper_day(book, _initial(), _day(stock, index, breadth, 5), ["bad"])  # type: ignore[arg-type]

    # 缺必需列
    with pytest.raises(ValueError, match="stock") as excinfo:
        _run(stock_frame=stock.drop(columns=["prev_close"]))
    assert "prev_close" in str(excinfo.value)
    with pytest.raises(ValueError, match="index") as excinfo:
        _run(index_frame=index.drop(columns=["market_close"]))
    assert "market_close" in str(excinfo.value)
    with pytest.raises(ValueError, match="breadth") as excinfo:
        _run(breadth_frame=breadth.drop(columns=["limit_down_count"]))
    assert "limit_down_count" in str(excinfo.value)

    # 个股数值列非数值 / 布尔
    bad_stock = stock.assign(close=["x"] * N_ROWS)
    with pytest.raises(ValueError, match="close"):
        _run(stock_frame=bad_stock)
    bad_bool = stock.assign(volume=[True] * N_ROWS)
    with pytest.raises(ValueError, match="volume"):
        _run(stock_frame=bad_bool)
    # 数值型 date（如 20240105）拒绝
    bad_date = stock.assign(date=list(range(N_ROWS)))
    with pytest.raises(ValueError, match="date"):
        _run(stock_frame=bad_date)

    # 今日 close 为 NaN → 无法盯市
    nan_close = [10.0] * N_ROWS
    nan_close[5] = float("nan")
    with pytest.raises(ValueError, match="close") as excinfo:
        _run(stock_frame=_stock(nan_close))
    assert _ds(5) in str(excinfo.value)

    # 状态字段非法
    for bad_state, pattern in [
        (PaperState(cash=-1.0), "cash"),
        (PaperState(cash=1000.0, shares=-100), "shares"),
        (PaperState(cash=1000.0, shares=100.0), "shares"),  # type: ignore[arg-type]
        (PaperState(cash=1000.0, latch=1), "latch"),  # type: ignore[arg-type]
        (PaperState(cash=1000.0, scenario="moon"), "scenario"),
        (PaperState(cash=1000.0, shares=1000, buy_date=_ds(3), owner_spec=None), "owner_spec"),
        (PaperState(cash=1000.0, shares=1000, buy_date=None, owner_spec=SPEC_PATH), "buy_date"),
        (PaperState(cash=1000.0, pending_order=["bad"]), "pending_order"),  # type: ignore[arg-type]
        (
            PaperState(cash=1000.0, pending_order={
                "order_date": "2024-01-05", "side": "buy",
                "reason": "entry", "spec_path": SPEC_PATH,
            }),
            "pending_order",
        ),
        (PaperState(cash=1000.0, streak=-1), "streak"),
    ]:
        with pytest.raises(ValueError, match=pattern):
            _run(state=bad_state)

    # trade_date 非法
    with pytest.raises(ValueError, match="trade_date"):
        step_paper_day(
            book, _initial(), DayData(pd.NaT, stock, index, breadth), SPECS  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="trade_date"):
        step_paper_day(
            book, _initial(), DayData(20240105, stock, index, breadth), SPECS  # type: ignore[arg-type]
        )


def test_can_trade_close_price_and_prev_close_validation():
    index, breadth = _market()
    book = _book()
    rising = [10.0 + 0.05 * i for i in range(N_ROWS)]
    owner_exit = {SPEC_PATH: _spec(
        exit=("close > 0",), stop_loss=(),
        take_profit_condition="high >= 999999",
    )}

    # 前收价 NaN（volume 正常）→ 收盘买入/卖出的涨跌停判定均 ValueError 点名 prev_close
    prev = [float("nan")] + [10.0] * (N_ROWS - 1)
    prev[5] = np.nan
    stock_nan_prev = _stock(rising, prev_closes=prev)
    with pytest.raises(ValueError, match="prev_close"):
        _step(book, _initial(), stock_nan_prev, index, breadth, 5)
    holding = PaperState(
        cash=50_000.0, shares=1000, buy_date=_ds(3), owner_spec=SPEC_PATH
    )
    with pytest.raises(ValueError, match="prev_close"):
        _step(book, holding, stock_nan_prev, index, breadth, 5, owner_exit)

    # 停牌（volume=0）先于前收价校验：即使 prev_close 为 NaN 也只判为不可交易 → expired
    vols = [100_000.0] * N_ROWS
    vols[5] = 0.0
    prev_all_nan_at_5 = [float("nan")] + [10.0] * (N_ROWS - 1)
    prev_all_nan_at_5[5] = np.nan
    stock_susp = _stock(
        rising,
        highs=[c + 0.1 for c in rising],
        lows=[c - 0.1 for c in rising],
        volumes=vols,
        prev_closes=prev_all_nan_at_5,
    )
    out = _step(book, _initial(), stock_susp, index, breadth, 5)
    assert out.trades == []
    assert out.orders[0]["status"] == "expired"
    assert out.orders[0]["reason"] == "limit_up_or_suspended"
    assert out.state.cash == pytest.approx(100_000.0)
    assert out.state.pending_order is None

    # 盘中止盈成交价 max(open, tp) 为 NaN（volume 正常）→ ValueError 点名成交价格
    nan_open = [10.0] * N_ROWS
    nan_open[5] = np.nan
    stock_nan_tp = _stock(
        [10.0] * N_ROWS,
        opens=nan_open,
        highs=[10.5] * N_ROWS,
        lows=[9.5] * N_ROWS,
    )
    tp_specs = {SPEC_PATH: _spec(
        exit=("close > 999999",), stop_loss=(),
        take_profit_condition="high >= 999999",
        take_profit_price="volume * 0.0 + 10.0",
    )}
    with pytest.raises(ValueError, match="成交价格"):
        _step(book, holding, stock_nan_tp, index, breadth, 5, tp_specs)

    # _can_trade 私有助手直接校验（board 缺省按主板；open_row 可补齐字段）
    assert _can_trade(10.5, True, prev_close=10.0, volume=100.0, board=None) is True
    assert _can_trade(10.97, True, prev_close=10.0, volume=100.0, board="main") is False
    assert _can_trade(10.5, True, prev_close=10.0, volume=100.0, board="ST") is False
    assert _can_trade(9.5, False, prev_close=10.0, volume=100.0, board="ST") is False
    assert _can_trade(9.5, False, prev_close=10.0, volume=100.0, board="main") is True
    assert _can_trade(
        10.5, True, open_row={"prev_close": 10.0, "volume": 100.0, "board": "main"}
    ) is True
    assert _can_trade(
        10.5, True, open_row={"prev_close": 10.0, "volume": 0.0, "board": "main"}
    ) is False
    with pytest.raises(ValueError, match="成交价格"):
        _can_trade(float("nan"), True, prev_close=10.0, volume=100.0, board="main")
    with pytest.raises(ValueError, match="prev_close"):
        _can_trade(10.0, True, prev_close=float("nan"), volume=100.0, board="main")
