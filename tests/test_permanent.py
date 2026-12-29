"""永久组合纯函数内核（Task 3）离线测试。

全部使用合成行情与内存状态：不联网、不读写 ``data/portfolio/``。
测试覆盖：配置派生/校验、日初计息、首日/贡献日投入与现金目标地板、
宽类 15%–35% 边界（严格比较）、月末 12 个月计数、次日开盘完整再平衡
（先卖后买 / 缺口降序 / 整手 / T+1 / 停牌 / 涨跌停 / 成本）、FIFO lot、
输出列/事件/JSON 可序列化、纯函数与 65+ 交易日跨月完整流程。
"""

from __future__ import annotations

import copy
import json
import math
from dataclasses import FrozenInstanceError

import pandas as pd
import pytest

from bubble.cost import DEFAULT_PARAMS, trade_cost
from bubble.permanent import (
    ASSET_CLASS_BY_CODE,
    BROAD_CLASSES,
    CASHFLOW_COLUMNS,
    DEFAULT_CONFIG_PATH,
    EQUITY_COLUMNS,
    ETF_CODES,
    LOT_SIZE,
    ORDER_COLUMNS,
    PERMANENT_ROOT,
    PROJECT_ROOT,
    TRADE_COLUMNS,
    DayData,
    PermanentConfig,
    PermanentState,
    StepOutput,
    load_permanent_config,
    step_permanent_day,
)

# 四只 ETF 的合成开盘/收盘价（单位：元/份），覆盖高价债 ETF 与低价股 ETF。
DEFAULT_PRICES = {"510880": 3.0, "510300": 4.0, "511010": 100.0, "518880": 5.0}

TOTAL_TARGETS = {
    "510880": 0.125,
    "510300": 0.075,
    "511010": 0.25,
    "518880": 0.25,
    "cash": 0.25,
    "active": 0.05,
}


# ---------------------------------------------------------------------------
# 测试辅助
# ---------------------------------------------------------------------------


def make_config(**overrides) -> PermanentConfig:
    """构造默认总口径配置；overrides 直接传给 PermanentConfig。"""
    kwargs: dict = {"total_targets": dict(TOTAL_TARGETS)}
    kwargs.update(overrides)
    return PermanentConfig(**kwargs)


def make_bars(
    prices=DEFAULT_PRICES,
    *,
    closes=None,
    prev_closes=None,
    volumes=None,
    tradestatus=None,
) -> dict[str, dict]:
    """为四只 ETF 构造行情 bar；未指定的字段回落到 open。"""
    if isinstance(prices, (int, float)):
        prices = {code: float(prices) for code in ETF_CODES}
    bars: dict[str, dict] = {}
    for code in ETF_CODES:
        o = float(prices[code])
        c = float(closes[code]) if closes and code in closes else o
        p = float(prev_closes[code]) if prev_closes and code in prev_closes else o
        v = volumes[code] if volumes and code in volumes else 100000.0
        t = tradestatus[code] if tradestatus and code in tradestatus else 1
        bars[code] = {
            "open": o,
            "high": max(o, c),
            "low": min(o, c),
            "close": c,
            "prev_close": p,
            "volume": v,
            "tradestatus": t,
        }
    return bars


def make_day(
    trade_date="2025-01-02",
    bars=None,
    *,
    is_first_day: bool = False,
    is_contribution_day: bool = False,
    is_month_end: bool = False,
    cash_yield_rate: float = 0.0,
) -> DayData:
    return DayData(
        trade_date=pd.Timestamp(trade_date),
        bars=make_bars() if bars is None else bars,
        is_first_day=is_first_day,
        is_contribution_day=is_contribution_day,
        is_month_end=is_month_end,
        cash_yield_rate=cash_yield_rate,
    )


def lot(buy_date: str, shares: int, cost: float) -> dict:
    return {"buy_date": buy_date, "shares": int(shares), "cost": float(cost)}


def make_state(
    *,
    cash: float = 0.0,
    lots: dict[str, list[dict]] | None = None,
    months: int = 0,
    pending: list[dict] | None = None,
) -> PermanentState:
    positions = {code: [] for code in ETF_CODES}
    for code, items in (lots or {}).items():
        positions[code] = [dict(item) for item in items]
    return PermanentState(
        cash=float(cash),
        positions=positions,
        pending_orders=copy.deepcopy(list(pending or [])),
        months_outside_band=int(months),
    )


def rebalance_intent(
    order_date: str = "2025-01-31", months: int = 12, max_wait: int = 12
) -> dict:
    return {
        "intent": "full_rebalance",
        "order_date": order_date,
        "reason": "months_outside_band_reached_max_wait",
        "months_outside_band": months,
        "max_wait_months": max_wait,
    }


def fee(side: str, price: float, shares: int) -> float:
    return float(
        trade_cost(
            {"side": side, "price": float(price), "shares": int(shares)},
            DEFAULT_PARAMS,
        )["total"]
    )


def buy_outflow(price: float, shares: int) -> float:
    return shares * price + fee("buy", price, shares)


def sell_inflow(price: float, shares: int) -> float:
    return shares * price - fee("sell", price, shares)


def target_shares(config: PermanentConfig, equity_open: float, prices) -> dict[str, int]:
    """按 §10.3 开盘目标股数公式计算（floor 整手）。"""
    if isinstance(prices, (int, float)):
        prices = {code: float(prices) for code in ETF_CODES}
    return {
        code: int(
            math.floor(config.core_targets[code] * equity_open / (float(prices[code]) * LOT_SIZE) + 1e-9)
        )
        * LOT_SIZE
        for code in ETF_CODES
    }


def events_of(out: StepOutput, event_type: str) -> list[dict]:
    return [e for e in out.events if e["type"] == event_type]


def types_of(out: StepOutput) -> list[str]:
    return [e["type"] for e in out.events]


def held(state: PermanentState, code: str) -> int:
    return sum(int(item["shares"]) for item in state.positions.get(code, []))


def _same_state(a: PermanentState, b: PermanentState) -> bool:
    """比较两个状态（对 NaN 现金也安全，用于“报错不改输入”断言）。"""
    cash_equal = a.cash == b.cash or (
        isinstance(a.cash, float)
        and isinstance(b.cash, float)
        and math.isnan(a.cash)
        and math.isnan(b.cash)
    )
    return (
        cash_equal
        and a.positions == b.positions
        and a.pending_orders == b.pending_orders
        and a.months_outside_band == b.months_outside_band
    )


def assert_json_safe(out: StepOutput) -> None:
    """所有输出都必须可严格 JSON 序列化（无 NaN / inf）。"""
    payload = {
        "state": {
            "cash": out.state.cash,
            "positions": out.state.positions,
            "pending_orders": out.state.pending_orders,
            "months_outside_band": out.state.months_outside_band,
        },
        "trades": out.trades,
        "orders": out.orders,
        "events": out.events,
        "cashflows": out.cashflows,
        "equity_row": out.equity_row,
    }
    json.dumps(payload, allow_nan=False, ensure_ascii=False)


def boundary_state(stock: float, bond: float, gold: float, cash: float, *, months: int = 0):
    """以 1.0 元收盘价构造宽类市值（元）对应的状态。"""
    s880 = (int(round(stock)) // 200) * 100
    s300 = int(round(stock)) - s880
    lots = {
        "510880": [lot("2024-01-02", s880, float(s880))] if s880 else [],
        "510300": [lot("2024-01-02", s300, float(s300))] if s300 else [],
        "511010": [lot("2024-01-02", int(round(bond)), float(bond))] if bond else [],
        "518880": [lot("2024-01-02", int(round(gold)), float(gold))] if gold else [],
    }
    return make_state(cash=float(cash), lots=lots, months=months)


# ---------------------------------------------------------------------------
# 常量 / 配置
# ---------------------------------------------------------------------------


def test_public_constants_and_column_order():
    assert PROJECT_ROOT == DEFAULT_CONFIG_PATH.parent.parent
    assert DEFAULT_CONFIG_PATH == PROJECT_ROOT / "config" / "permanent_portfolio.json"
    assert PERMANENT_ROOT == PROJECT_ROOT / "data" / "portfolio" / "permanent"
    assert ETF_CODES == ("510880", "510300", "511010", "518880")
    assert BROAD_CLASSES == ("stock", "bond", "gold", "cash")
    assert LOT_SIZE == 100
    assert ASSET_CLASS_BY_CODE == {
        "510880": "stock",
        "510300": "stock",
        "511010": "bond",
        "518880": "gold",
    }
    assert EQUITY_COLUMNS == (
        "date",
        "cash",
        "stock_value",
        "bond_value",
        "gold_value",
        "equity",
        "stock_weight",
        "bond_weight",
        "gold_weight",
        "cash_weight",
    )
    assert TRADE_COLUMNS == (
        "date",
        "code",
        "asset_class",
        "side",
        "price",
        "shares",
        "cost",
        "reason",
    )
    assert ORDER_COLUMNS == (
        "order_date",
        "exec_date",
        "code",
        "asset_class",
        "side",
        "shares",
        "status",
        "reason",
    )
    assert CASHFLOW_COLUMNS == ("date", "kind", "amount")


def test_dataclass_shapes_and_defaults():
    cfg = PermanentConfig(total_targets=dict(TOTAL_TARGETS))
    assert cfg.core_share == 0.95
    assert cfg.band_low == 0.15
    assert cfg.band_high == 0.35
    assert cfg.max_wait_months == 12
    assert cfg.monthly_total == 5000.0
    assert cfg.cash_fallback_annual_yield == 0.015
    assert cfg.index_code == "sh000001"
    assert cfg.etf_codes == ETF_CODES
    assert cfg.initial_capital == 0.0
    with pytest.raises(FrozenInstanceError):
        cfg.core_share = 0.9  # type: ignore[misc]

    state = PermanentState()
    assert state.cash == 0.0
    assert state.positions == {}
    assert state.pending_orders == []
    assert state.months_outside_band == 0

    day = DayData(trade_date=pd.Timestamp("2025-01-02"), bars=make_bars())
    assert day.is_first_day is False
    assert day.is_contribution_day is False
    assert day.is_month_end is False
    assert day.cash_yield_rate == 0.0
    with pytest.raises(FrozenInstanceError):
        day.is_month_end = True  # type: ignore[misc]


def test_shipped_config_loads_and_derives_internal_core_weights():
    cfg = load_permanent_config()
    assert dict(cfg.total_targets) == TOTAL_TARGETS
    assert cfg.core_share == 0.95
    assert cfg.band_low == 0.15
    assert cfg.band_high == 0.35
    assert cfg.max_wait_months == 12
    assert cfg.monthly_total == 5000.0
    assert cfg.cash_fallback_annual_yield == 0.015
    assert cfg.index_code == "sh000001"
    assert cfg.etf_codes == ETF_CODES
    assert cfg.initial_capital == 0.0

    # 派生：总口径 / 95%，不是把 12.5% 直接当执行权重。
    assert cfg.active_share == pytest.approx(0.05)
    assert cfg.monthly_core == pytest.approx(4750.0)
    assert set(cfg.core_targets) == set(ETF_CODES) | {"cash"}
    assert cfg.core_targets["510880"] == pytest.approx(0.125 / 0.95, abs=1e-15)
    assert cfg.core_targets["510300"] == pytest.approx(0.075 / 0.95, abs=1e-15)
    assert cfg.core_targets["511010"] == pytest.approx(0.25 / 0.95, abs=1e-15)
    assert cfg.core_targets["518880"] == pytest.approx(0.25 / 0.95, abs=1e-15)
    assert cfg.core_targets["cash"] == pytest.approx(0.25 / 0.95, abs=1e-15)
    assert sum(cfg.core_targets.values()) == pytest.approx(1.0, abs=1e-12)
    assert list(cfg.core_targets) == list(ETF_CODES) + ["cash"]

    broad = cfg.core_broad_targets
    assert list(broad) == list(BROAD_CLASSES)
    assert broad["stock"] == pytest.approx(0.20 / 0.95, abs=1e-15)
    assert broad["bond"] == pytest.approx(0.25 / 0.95, abs=1e-15)
    assert broad["gold"] == pytest.approx(0.25 / 0.95, abs=1e-15)
    assert broad["cash"] == pytest.approx(0.25 / 0.95, abs=1e-15)
    assert sum(broad.values()) == pytest.approx(1.0, abs=1e-12)


def test_shipped_config_file_is_canonical_json():
    raw = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    assert raw["total_targets"] == TOTAL_TARGETS
    assert raw["core_share"] == 0.95
    assert raw["band_low"] == 0.15
    assert raw["band_high"] == 0.35
    assert raw["max_wait_months"] == 12
    assert raw["monthly_total"] == 5000.0
    assert raw["cash_fallback_annual_yield"] == 0.015
    assert raw["index_code"] == "sh000001"
    assert raw["etf_codes"] == list(ETF_CODES)
    assert raw["initial_capital"] == 0.0


def test_load_config_accepts_explicit_path_and_omitted_defaults(tmp_path):
    path = tmp_path / "permanent.json"
    path.write_text(json.dumps({"total_targets": TOTAL_TARGETS}), encoding="utf-8")
    cfg = load_permanent_config(path)
    assert cfg.core_share == 0.95
    assert cfg.band_low == 0.15
    assert cfg.band_high == 0.35
    assert cfg.max_wait_months == 12
    assert cfg.monthly_total == 5000.0
    assert cfg.cash_fallback_annual_yield == 0.015
    assert cfg.index_code == "sh000001"
    assert cfg.etf_codes == ETF_CODES
    assert cfg.initial_capital == 0.0

    custom = {
        "total_targets": TOTAL_TARGETS,
        "monthly_total": 1234.0,
        "initial_capital": 95000.0,
        "band_low": 0.10,
        "band_high": 0.40,
        "max_wait_months": 6,
        "cash_fallback_annual_yield": 0.02,
        "index_code": "sh000300",
    }
    path.write_text(json.dumps(custom), encoding="utf-8")
    cfg2 = load_permanent_config(str(path))
    assert cfg2.monthly_total == 1234.0
    assert cfg2.monthly_core == pytest.approx(1234.0 * 0.95)
    assert cfg2.initial_capital == 95000.0
    assert cfg2.band_low == 0.10 and cfg2.band_high == 0.40
    assert cfg2.max_wait_months == 6
    assert cfg2.cash_fallback_annual_yield == 0.02
    assert cfg2.index_code == "sh000300"


def test_config_to_dict_round_trips_through_json(tmp_path):
    cfg = make_config(monthly_total=1000.0, initial_capital=500.0)
    payload = cfg.to_dict()
    assert payload["total_targets"] == TOTAL_TARGETS
    assert payload["etf_codes"] == list(ETF_CODES)
    assert "core_targets" not in payload  # 派生字段不落盘，避免与总口径不一致
    path = tmp_path / "cfg.json"
    path.write_text(json.dumps(payload, allow_nan=False), encoding="utf-8")
    assert load_permanent_config(path) == cfg


@pytest.mark.parametrize(
    "mutate",
    [
        lambda t: t.update({"510880": 0.13}),  # sum = 1.005
        lambda t: t.update({"cash": 0.24}),  # sum = 0.99
        lambda t: t.update({"cash": 0.25 + 1e-8}),  # 超出 1e-9 容差
    ],
)
def test_config_rejects_bad_target_sums(mutate):
    targets = dict(TOTAL_TARGETS)
    mutate(targets)
    with pytest.raises(ValueError, match="sum|1.0|合计|sum"):
        make_config(total_targets=targets)


def test_config_allows_sum_within_1e_9_tolerance():
    targets = dict(TOTAL_TARGETS)
    targets["cash"] = 0.25 - 1e-10
    cfg = make_config(total_targets=targets)
    assert sum(cfg.total_targets.values()) == pytest.approx(1.0, abs=1e-9)
    assert sum(cfg.core_targets.values()) == pytest.approx(1.0, abs=1e-9)


@pytest.mark.parametrize("active", [0.06, 0.04, 0.0])
def test_config_rejects_active_share_not_matching_core_share(active):
    targets = dict(TOTAL_TARGETS)
    targets["active"] = active
    targets["cash"] = round(0.25 + (0.05 - active), 12)
    with pytest.raises(ValueError, match="active"):
        make_config(total_targets=targets)


@pytest.mark.parametrize("core_share", [0.0, -0.1, 1.0, 1.2, float("nan"), float("inf")])
def test_config_rejects_invalid_core_share(core_share):
    with pytest.raises(ValueError, match="core_share"):
        make_config(core_share=core_share)


@pytest.mark.parametrize(
    "etf_codes",
    [
        ("510880", "510880", "511010", "518880"),
        ("510880", "510300", "511010", "588880"),
        ("510880", "510300", "511010", "cash"),
        (),
        "510880",
    ],
)
def test_config_rejects_bad_etf_codes(etf_codes):
    with pytest.raises(ValueError):
        make_config(etf_codes=etf_codes)


def test_config_rejects_missing_or_extra_target_keys():
    targets = dict(TOTAL_TARGETS)
    targets.pop("active")
    with pytest.raises(ValueError, match="total_targets"):
        make_config(total_targets=targets)

    targets = dict(TOTAL_TARGETS)
    targets["bond"] = 0.0
    with pytest.raises(ValueError, match="total_targets"):
        make_config(total_targets=targets)

    targets = dict(TOTAL_TARGETS)
    targets.pop("518880")
    with pytest.raises(ValueError, match="total_targets"):
        make_config(total_targets=targets)


@pytest.mark.parametrize(
    "code,value",
    [
        ("510880", 0.0),
        ("510300", -0.01),
        ("511010", float("nan")),
        ("518880", float("inf")),
        ("cash", 0.0),
        ("active", 0.0),
        ("510880", True),
        ("510880", "0.125"),
    ],
)
def test_config_rejects_non_positive_or_non_finite_weights(code, value):
    targets = dict(TOTAL_TARGETS)
    targets[code] = value
    with pytest.raises(ValueError):
        make_config(total_targets=targets)


def test_config_rejects_total_targets_not_mapping():
    with pytest.raises(ValueError, match="total_targets"):
        PermanentConfig(total_targets=[("510880", 0.125)])  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "overrides",
    [
        {"band_low": -0.01},
        {"band_low": 0.35, "band_high": 0.35},
        {"band_low": 0.40, "band_high": 0.30},
        {"band_high": 1.01},
        {"band_low": float("nan")},
        {"max_wait_months": 0},
        {"max_wait_months": 1.5},
        {"max_wait_months": True},
        {"monthly_total": -1.0},
        {"monthly_total": float("nan")},
        {"monthly_total": float("inf")},
        {"initial_capital": -1.0},
        {"initial_capital": float("nan")},
        {"cash_fallback_annual_yield": -0.001},
        {"cash_fallback_annual_yield": float("inf")},
        {"index_code": ""},
        {"index_code": 123},
    ],
)
def test_config_rejects_invalid_bands_wait_amounts_and_index(overrides):
    with pytest.raises(ValueError):
        make_config(**overrides)


@pytest.mark.parametrize(
    "payload",
    [
        "{not valid json",
        "[]",
        json.dumps({"total_targets": TOTAL_TARGETS, "unexpected": 1}),
        json.dumps({"core_share": 0.95}),
        json.dumps({"total_targets": TOTAL_TARGETS, "etf_codes": "510880"}),
        json.dumps({"total_targets": TOTAL_TARGETS, "monthly_total": "5000"}),
        json.dumps({"total_targets": TOTAL_TARGETS, "max_wait_months": 12.0}),
        json.dumps({"total_targets": []}),
    ],
)
def test_load_config_rejects_malformed_or_non_schema_json(tmp_path, payload):
    path = tmp_path / "bad.json"
    path.write_text(payload, encoding="utf-8")
    with pytest.raises(ValueError):
        load_permanent_config(path)


def test_load_config_propagates_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_permanent_config(tmp_path / "does-not-exist.json")


# ---------------------------------------------------------------------------
# 日初计息 / 首日 / 贡献日
# ---------------------------------------------------------------------------


def test_cash_yield_accrues_on_prior_cash_at_start_of_day():
    cfg = make_config()
    state = make_state(cash=1000.0)
    day = make_day("2025-01-02", cash_yield_rate=0.01)
    out = step_permanent_day(cfg, state, day)

    assert out.state.cash == pytest.approx(1010.0)
    assert out.trades == []
    assert out.orders == []
    assert out.cashflows == []
    assert types_of(out) == ["cash_yield"]
    event = out.events[0]
    assert event == {
        "date": "2025-01-02",
        "type": "cash_yield",
        "rate": 0.01,
        "cash_before": 1000.0,
        "amount": 10.0,
        "cash_after": 1010.0,
    }
    assert out.equity_row["cash"] == pytest.approx(1010.0)
    assert out.equity_row["equity"] == pytest.approx(1010.0)
    assert out.equity_row["cash_weight"] == pytest.approx(1.0)
    assert out.equity_row["stock_weight"] == 0.0
    assert_json_safe(out)


def test_cash_yield_is_applied_before_contribution_and_target_floor():
    """日初先对旧现金 1000 计息 10，再加 4750；目标现金按 5760 计算。"""
    cfg = make_config()
    state = make_state(cash=1000.0)
    day = make_day("2025-01-02", is_first_day=True, is_contribution_day=True, cash_yield_rate=0.01)
    out = step_permanent_day(cfg, state, day)

    # E_open = 1000*1.01 + 4750 = 5760；target_cash = 5760*0.25/0.95 = 1515.789...
    equity_open = 5760.0
    target_cash = cfg.core_targets["cash"] * equity_open
    assert out.cashflows == [{"date": "2025-01-02", "kind": "contribution", "amount": 4750.0}]
    # 计息在贡献前：cash_before=1000，而不是 5750。
    yield_events = events_of(out, "cash_yield")
    assert len(yield_events) == 1
    assert yield_events[0]["cash_before"] == pytest.approx(1000.0)
    assert yield_events[0]["amount"] == pytest.approx(10.0)

    # 目标缺口（按 E_open=5760）：518880=1515.79 > 510880=757.89 > 510300=454.74；
    # 511010 目标 1515.79 不足一手（100 份=10000 元）。
    assert [(t["code"], t["shares"]) for t in out.trades] == [
        ("518880", 300),
        ("510880", 200),
        ("510300", 100),
    ]
    expected_cash = 5760.0 - buy_outflow(5.0, 300) - buy_outflow(3.0, 200) - buy_outflow(4.0, 100)
    assert out.state.cash == pytest.approx(expected_cash)
    assert out.state.cash >= target_cash
    # 若把计息放在贡献后，E_open 会是 5817.5，510300 的目标缺口 484.79 仍买 100 份；
    # 用 518880 的目标缺口区分：E=5760 时 1515.79 -> 300 份，E=5817.5 时 1530.9 -> 300 份，
    # 故额外断言 target_cash 基准。
    assert target_cash == pytest.approx((5760.0 * 0.25) / 0.95)
    assert out.equity_row["cash"] == pytest.approx(expected_cash)
    assert_json_safe(out)


def test_zero_start_first_day_without_initial_capital_records_no_initial_cashflow():
    cfg = make_config()
    state = make_state()
    day = make_day("2025-01-02", is_first_day=True, is_contribution_day=False)
    out = step_permanent_day(cfg, state, day)

    assert out.cashflows == []
    assert out.trades == []
    assert out.orders == []
    assert out.events == []
    assert out.state.cash == 0.0
    assert out.equity_row == {
        "date": "2025-01-02",
        "cash": 0.0,
        "stock_value": 0.0,
        "bond_value": 0.0,
        "gold_value": 0.0,
        "equity": 0.0,
        "stock_weight": 0.0,
        "bond_weight": 0.0,
        "gold_weight": 0.0,
        "cash_weight": 0.0,
    }
    assert_json_safe(out)


def test_zero_start_contribution_invests_by_target_gap_with_whole_lots():
    """0 起点首月：4750 先留足现金目标 1250，再按缺口降序买整手。"""
    cfg = make_config()
    state = make_state()
    day = make_day(
        "2025-01-02", is_first_day=True, is_contribution_day=True
    )
    out = step_permanent_day(cfg, state, day)

    assert out.cashflows == [{"date": "2025-01-02", "kind": "contribution", "amount": 4750.0}]
    assert types_of(out) == ["contribution", "trade", "trade"]
    # 缺口：511010=1250（不足一手，跳过）> 518880=1250（自定顺序在后）
    #       > 510880=625 > 510300=375（不足一手）。518880 与 511010 并列，511010 先但买不起。
    assert [(t["code"], t["side"], t["shares"], t["price"], t["reason"]) for t in out.trades] == [
        ("518880", "buy", 200, 5.0, "contribution_buy"),
        ("510880", "buy", 200, 3.0, "contribution_buy"),
    ]
    assert out.trades[0]["cost"] == pytest.approx(fee("buy", 5.0, 200))
    assert out.trades[1]["cost"] == pytest.approx(fee("buy", 3.0, 200))
    # 最低佣金 5 元：1000 元成交额按 3‰ 只有 3 元 → 取 5 元；买入无印花税。
    assert out.trades[0]["cost"] == pytest.approx(
        5.0 + 1000.0 * DEFAULT_PARAMS.transfer_fee_rate + 1000.0 * DEFAULT_PARAMS.slippage_rate
    )
    assert out.trades[1]["cost"] == pytest.approx(
        5.0 + 600.0 * DEFAULT_PARAMS.transfer_fee_rate + 600.0 * DEFAULT_PARAMS.slippage_rate
    )
    expected_cash = 4750.0 - buy_outflow(5.0, 200) - buy_outflow(3.0, 200)
    assert out.state.cash == pytest.approx(expected_cash)
    target_cash = cfg.core_targets["cash"] * 4750.0
    assert target_cash == pytest.approx(1250.0)
    assert out.state.cash >= target_cash

    # 持仓：四只 ETF 均出现；只有成交的两只有 lot。
    assert list(out.state.positions) == list(ETF_CODES)
    assert out.state.positions["518880"] == [
        {"buy_date": "2025-01-02", "shares": 200, "cost": pytest.approx(buy_outflow(5.0, 200))}
    ]
    assert out.state.positions["510880"] == [
        {"buy_date": "2025-01-02", "shares": 200, "cost": pytest.approx(buy_outflow(3.0, 200))}
    ]
    assert out.state.positions["510300"] == []
    assert out.state.positions["511010"] == []
    assert out.state.pending_orders == []
    assert out.state.months_outside_band == 0
    assert out.orders == []

    row = out.equity_row
    assert list(row) == list(EQUITY_COLUMNS)
    assert row["date"] == "2025-01-02"
    assert row["cash"] == pytest.approx(expected_cash)
    assert row["stock_value"] == pytest.approx(600.0)
    assert row["bond_value"] == 0.0
    assert row["gold_value"] == pytest.approx(1000.0)
    assert row["equity"] == pytest.approx(expected_cash + 1600.0)
    assert row["stock_weight"] == pytest.approx(600.0 / row["equity"])
    assert row["gold_weight"] == pytest.approx(1000.0 / row["equity"])
    assert row["cash_weight"] == pytest.approx(expected_cash / row["equity"])
    assert row["stock_weight"] + row["bond_weight"] + row["gold_weight"] + row["cash_weight"] == pytest.approx(1.0)
    assert_json_safe(out)


def test_initial_capital_is_not_added_twice_and_is_invested_on_first_day():
    cfg = make_config(initial_capital=100000.0)
    state = make_state(cash=100000.0)
    day = make_day("2025-01-02", is_first_day=True)
    out = step_permanent_day(cfg, state, day)

    assert out.cashflows == [{"date": "2025-01-02", "kind": "initial", "amount": 100000.0}]
    assert events_of(out, "initial")[0]["amount"] == 100000.0
    assert events_of(out, "initial")[0]["cash_after"] == pytest.approx(100000.0)
    assert all(t["reason"] == "initial_buy" for t in out.trades)
    # 没有把 initial 再加一次：现金 + 买入成交额 + 费用 == 100000。
    spent = sum(t["shares"] * t["price"] + t["cost"] for t in out.trades)
    assert out.state.cash + spent == pytest.approx(100000.0)
    assert out.state.cash < 100000.0
    target_cash = cfg.core_targets["cash"] * 100000.0
    assert out.state.cash >= target_cash
    assert_json_safe(out)


def test_initial_capital_first_day_buys_target_gaps_in_order_and_respects_cash_floor():
    """95000 元首日建仓：缺口降序、并列按固定顺序；成本使最后一腿少买 1 手。"""
    cfg = make_config(initial_capital=95000.0)
    state = make_state(cash=95000.0)
    prices = {"510880": 12.5, "510300": 7.5, "511010": 125.0, "518880": 125.0}
    day = make_day("2025-01-02", make_bars(prices), is_first_day=True)
    out = step_permanent_day(cfg, state, day)

    equity_open = 95000.0
    target_cash = cfg.core_targets["cash"] * equity_open
    assert target_cash == pytest.approx(25000.0)
    # 目标缺口：511010=25000, 518880=25000（并列，511010 先）, 510880=12500, 510300=7500。
    # 510300 目标 1000 份，但扣完成本后现金不得低于 25000，只能买 900 份。
    assert [(t["code"], t["shares"]) for t in out.trades] == [
        ("511010", 200),
        ("518880", 200),
        ("510880", 1000),
        ("510300", 900),
    ]
    assert out.trades[3]["shares"] == 900 < target_shares(cfg, equity_open, prices)["510300"]

    expected_trades = [
        ("511010", 200, 125.0),
        ("518880", 200, 125.0),
        ("510880", 1000, 12.5),
        ("510300", 900, 7.5),
    ]
    expected_cash = 95000.0
    for code, shares, price in expected_trades:
        expected_cash -= buy_outflow(price, shares)
    assert out.state.cash == pytest.approx(expected_cash)
    assert out.state.cash >= target_cash
    # 现金地板紧约束：再买 1 手 510300（753.0075 元）就会跌破目标现金。
    assert out.state.cash - 25000.0 < buy_outflow(7.5, 100)
    assert out.state.cash - 25000.0 == pytest.approx(472.3075)

    # 全部成交为 initial_buy，先现金目标后买入，无卖单。
    assert all(t["reason"] == "initial_buy" and t["side"] == "buy" for t in out.trades)
    assert out.orders == []
    assert types_of(out) == ["initial"] + ["trade"] * 4
    assert_json_safe(out)


def test_initial_capital_must_already_be_seeded_in_state_cash():
    cfg = make_config(initial_capital=1000.0)
    with pytest.raises(ValueError, match="initial_capital|initial"):
        step_permanent_day(cfg, make_state(cash=0.0), make_day("2025-01-02", is_first_day=True))
    with pytest.raises(ValueError, match="initial_capital|initial"):
        step_permanent_day(cfg, make_state(cash=999.0), make_day("2025-01-02", is_first_day=True))
    # 已足额种子：不报错，且只作为现金流记录一次（不再加钱）。
    out = step_permanent_day(
        cfg, make_state(cash=1000.0), make_day("2025-01-02", is_first_day=True)
    )
    assert out.cashflows == [{"date": "2025-01-02", "kind": "initial", "amount": 1000.0}]
    spent = sum(t["shares"] * t["price"] + t["cost"] for t in out.trades)
    assert out.state.cash + spent == pytest.approx(1000.0)


def test_initial_and_contribution_same_day_records_both_and_adds_only_contribution():
    cfg = make_config(initial_capital=95000.0)
    state = make_state(cash=95000.0)
    prices = {"510880": 12.5, "510300": 7.5, "511010": 125.0, "518880": 125.0}
    day = make_day(
        "2025-01-02", make_bars(prices), is_first_day=True, is_contribution_day=True
    )
    out = step_permanent_day(cfg, state, day)

    assert out.cashflows == [
        {"date": "2025-01-02", "kind": "initial", "amount": 95000.0},
        {"date": "2025-01-02", "kind": "contribution", "amount": 4750.0},
    ]
    assert types_of(out)[:2] == ["initial", "contribution"]
    # 两笔都在首日：交易 reason 记 initial_buy，且总资金 99750 只被扣一次成本。
    assert all(t["reason"] == "initial_buy" for t in out.trades)
    equity_open = 99750.0
    target_cash = cfg.core_targets["cash"] * equity_open
    spent = sum(t["shares"] * t["price"] + t["cost"] for t in out.trades)
    assert out.state.cash + spent == pytest.approx(99750.0)
    assert out.state.cash >= target_cash


def test_contribution_uses_only_monthly_core_4750_not_total_5000():
    cfg = make_config()
    prices = {"510880": 1000.0, "510300": 1000.0, "511010": 1000.0, "518880": 1000.0}
    state = make_state(cash=100000.0)
    day = make_day("2025-02-03", make_bars(prices), is_contribution_day=True)
    out = step_permanent_day(cfg, state, day)

    assert out.cashflows == [{"date": "2025-02-03", "kind": "contribution", "amount": 4750.0}]
    assert out.state.cash == pytest.approx(104750.0)
    assert out.trades == []  # 每手 10 万元，缺口均不足一手
    assert out.equity_row["equity"] == pytest.approx(104750.0)
    assert events_of(out, "contribution")[0]["amount"] == 4750.0
    assert_json_safe(out)


def test_contribution_does_not_buy_when_cash_is_not_above_target_cash_floor():
    """持仓 10 万、现金 0：新钱 4750 后现金 4750 <= 目标 27565.79 → 一分不买、不卖。"""
    cfg = make_config()
    state = make_state(
        cash=0.0,
        lots={"510880": [lot("2024-01-02", 10000, 100000.0)]},
        months=3,
    )
    bars = make_bars({"510880": 10.0, "510300": 10.0, "511010": 10.0, "518880": 10.0})
    day = make_day("2025-02-03", bars, is_contribution_day=True)
    out = step_permanent_day(cfg, state, day)

    equity_open = 100000.0 + 4750.0
    target_cash = cfg.core_targets["cash"] * equity_open
    assert target_cash > 4750.0
    assert out.state.cash == pytest.approx(4750.0)
    assert out.trades == []
    assert out.orders == []
    assert types_of(out) == ["contribution"]
    assert out.cashflows == [{"date": "2025-02-03", "kind": "contribution", "amount": 4750.0}]
    # 非月末：不更新越界计数，也不因越界而卖。
    assert out.state.months_outside_band == 3
    assert_json_safe(out)


def test_contribution_buys_by_gap_desc_and_tie_breaks_by_fixed_etf_order():
    """现金 95000 + 月供 4750：E=99750，四个缺口均可买；并列 511010 先于 518880。"""
    cfg = make_config()
    state = make_state(cash=95000.0)
    prices = {"510880": 12.5, "510300": 7.5, "511010": 125.0, "518880": 125.0}
    day = make_day("2025-02-03", make_bars(prices), is_contribution_day=True)
    out = step_permanent_day(cfg, state, day)

    assert [(t["code"], t["shares"]) for t in out.trades] == [
        ("511010", 200),
        ("518880", 200),
        ("510880", 1000),
        ("510300", 1000),
    ]
    expected_cash = 99750.0 - sum(
        buy_outflow(price, shares)
        for _, shares, price in [
            ("511010", 200, 125.0),
            ("518880", 200, 125.0),
            ("510880", 1000, 12.5),
            ("510300", 1000, 7.5),
        ]
    )
    assert out.state.cash == pytest.approx(expected_cash)
    target_cash = cfg.core_targets["cash"] * 99750.0
    assert out.state.cash >= target_cash
    assert all(t["reason"] == "contribution_buy" for t in out.trades)
    assert out.orders == []
    assert_json_safe(out)


def test_contribution_skips_gap_below_one_lot_silently():
    """现金 4750 + 月供 4750 → E=9500：511010/518880 缺口 2500 不足一手(12500)，跳过。"""
    cfg = make_config()
    state = make_state(cash=4750.0)
    prices = {"510880": 12.5, "510300": 7.5, "511010": 125.0, "518880": 125.0}
    day = make_day("2025-02-03", make_bars(prices), is_contribution_day=True)
    out = step_permanent_day(cfg, state, day)

    assert [(t["code"], t["shares"]) for t in out.trades] == [("510880", 100), ("510300", 100)]
    assert events_of(out, "trade_skipped") == []
    assert out.orders == []
    assert out.state.cash == pytest.approx(
        9500.0 - buy_outflow(12.5, 100) - buy_outflow(7.5, 100)
    )
    assert out.state.cash >= cfg.core_targets["cash"] * 9500.0
    assert_json_safe(out)


def test_contribution_skips_affordable_gap_when_cash_floor_leaves_too_little():
    """E=17950、现金 4750，目标现金 4723.68，只多 26 元：两腿都买不起一手 → trade_skipped。"""
    cfg = make_config()
    state = make_state(
        cash=0.0,
        lots={"511010": [lot("2024-01-02", 13200, 13200.0)]},
    )
    prices = {"510880": 12.5, "510300": 7.5, "511010": 1.0, "518880": 125.0}
    bars = make_bars(prices)
    day = make_day("2025-02-03", bars, is_contribution_day=True)
    out = step_permanent_day(cfg, state, day)

    equity_open = 13200.0 + 4750.0
    target_cash = cfg.core_targets["cash"] * equity_open
    assert out.state.cash == pytest.approx(4750.0)
    assert out.state.cash > target_cash
    assert out.trades == []
    skipped = events_of(out, "trade_skipped")
    assert [(e["code"], e["intended_shares"], e["reason"], e["side"]) for e in skipped] == [
        ("510880", 100, "insufficient_cash", "buy"),
        ("510300", 100, "insufficient_cash", "buy"),
    ]
    assert out.orders == []
    assert_json_safe(out)


def test_contribution_blocked_by_suspension_and_limit_up_records_skips_and_buys_rest():
    cfg = make_config()
    state = make_state(cash=4750.0)
    # E=9500，目标现金 2500，可花 7000；缺口：518880=2500(500 份), 510880=1250(400 份), 510300=750(100 份)
    bars = make_bars({"510880": 3.291, "510300": 4.0, "511010": 100.0, "518880": 5.0})
    bars["510880"]["prev_close"] = 3.0  # open == prev*1.097 恰好涨停 → 买不可成交
    bars["518880"]["volume"] = 0.0  # 停牌
    day = make_day("2025-02-03", bars, is_contribution_day=True)
    out = step_permanent_day(cfg, state, day)

    assert types_of(out) == [
        "contribution",
        "trade_skipped",  # 518880 suspended
        "trade_skipped",  # 510880 limit_up
        "trade",  # 510300 filled
    ]
    skipped = events_of(out, "trade_skipped")
    # 按涨停开盘价 3.291 计算，510880 目标缺口 1250 元只够 3 手（300 份）。
    assert [(e["code"], e["intended_shares"], e["reason"]) for e in skipped] == [
        ("518880", 500, "suspended"),
        ("510880", 300, "limit_up"),
    ]
    assert [(t["code"], t["shares"], t["price"]) for t in out.trades] == [("510300", 100, 4.0)]
    assert out.trades[0]["cost"] == pytest.approx(fee("buy", 4.0, 100))
    # 现金 4750 + 贡献 4750 = 9500；只成交 510300 100 份（405.404 元）。
    assert out.state.cash == pytest.approx(9500.0 - buy_outflow(4.0, 100))
    assert out.orders == []
    assert_json_safe(out)


def test_contribution_buy_allowed_just_below_limit_up():
    cfg = make_config()
    state = make_state(cash=4750.0)
    bars = make_bars({"510880": 3.290, "510300": 4.0, "511010": 100.0, "518880": 5.0})
    bars["510880"]["prev_close"] = 3.0  # 3.290 < 3.0*1.097=3.291 → 可买
    day = make_day("2025-02-03", bars, is_contribution_day=True)
    out = step_permanent_day(cfg, state, day)

    filled = [t["code"] for t in out.trades]
    assert "510880" in filled
    assert events_of(out, "trade_skipped") == []
    assert_json_safe(out)


@pytest.mark.parametrize(
    "volume,tradestatus",
    [(0.0, 1), (-1.0, 1), (float("nan"), 1), (None, 1), (100000.0, 0), (100000.0, "0")],
)
def test_suspension_detection_variants_for_contribution_buy(volume, tradestatus):
    """volume<=0 / NaN / None，或 tradestatus=0（含字符串 "0"）→ 停牌不可买。"""
    cfg = make_config()
    state = make_state(cash=4750.0)
    bars = make_bars()
    bars["510880"]["volume"] = volume
    bars["510880"]["tradestatus"] = tradestatus
    day = make_day("2025-02-03", bars, is_contribution_day=True)
    out = step_permanent_day(cfg, state, day)

    assert "510880" not in [t["code"] for t in out.trades]
    skipped = events_of(out, "trade_skipped")
    assert [(e["code"], e["reason"]) for e in skipped] == [("510880", "suspended")]
    # 其余两只仍成交：E=9500，目标缺口 518880=2500（5 手）、510300=750（1 手），预算 7000。
    assert [(t["code"], t["shares"]) for t in out.trades] == [("518880", 500), ("510300", 100)]
    assert out.state.cash == pytest.approx(9500.0 - buy_outflow(5.0, 500) - buy_outflow(4.0, 100))
    assert out.state.cash >= cfg.core_targets["cash"] * 9500.0
    assert_json_safe(out)


def test_contribution_never_sells_overweight_assets():
    """持仓极重（黄金 94%）、现金 1000；贡献 4750 后现金仍低于目标 → 不买也不卖。"""
    cfg = make_config()
    state = make_state(
        cash=1000.0,
        lots={"518880": [lot("2024-01-02", 10000, 50000.0)]},
        months=11,
    )
    bars = make_bars({"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0})
    day = make_day("2025-02-03", bars, is_contribution_day=True, is_month_end=False)
    out = step_permanent_day(cfg, state, day)

    assert out.trades == [] and out.orders == []
    assert out.state.cash == pytest.approx(5750.0)
    assert held(out.state, "518880") == 10000
    assert out.state.months_outside_band == 11
    assert types_of(out) == ["contribution"]
    assert_json_safe(out)


# ---------------------------------------------------------------------------
# 日初计息 × 完整再平衡（开盘权益）
# ---------------------------------------------------------------------------


def test_cash_yield_is_applied_before_full_rebalance_equity_open():
    """现金 1000 先计息成 1010；E_open=1010+100*3.6=1370 → 黄金目标 100 份（不卖）。"""
    cfg = make_config()
    state = make_state(
        cash=1000.0,
        lots={"518880": [lot("2024-01-02", 100, 300.0)]},
        months=12,
        pending=[rebalance_intent("2025-01-31", 12)],
    )
    bars = make_bars({"510880": 1.0, "510300": 1.0, "511010": 1.0, "518880": 3.6})
    day = make_day("2025-02-03", bars, cash_yield_rate=0.01)
    out = step_permanent_day(cfg, state, day)

    equity_open = 1010.0 + 100 * 3.6  # 1370
    target_cash = cfg.core_targets["cash"] * equity_open
    targets = target_shares(cfg, equity_open, {
        "510880": 1.0, "510300": 1.0, "511010": 1.0, "518880": 3.6
    })
    # 若未先计息（E=1360），黄金目标会是 0 份并卖出 100 份。
    assert targets == {"510880": 100, "510300": 100, "511010": 300, "518880": 100}
    assert target_shares(cfg, 1360.0, {
        "510880": 1.0, "510300": 1.0, "511010": 1.0, "518880": 3.6
    })["518880"] == 0

    assert out.trades[0]["side"] == "buy"  # 没有卖单；第一笔就是买入
    assert all(t["side"] == "buy" for t in out.trades)
    assert all(o["side"] == "buy" for o in out.orders)
    assert "518880" not in [o["code"] for o in out.orders]
    assert held(out.state, "518880") == 100
    assert out.state.positions["518880"] == [lot("2024-01-02", 100, 300.0)]
    assert [(t["code"], t["shares"], t["price"]) for t in out.trades] == [
        ("511010", 300, 1.0),
        ("510880", 100, 1.0),
        ("510300", 100, 1.0),
    ]
    expected_cash = 1010.0 - buy_outflow(1.0, 300) - buy_outflow(1.0, 100) - buy_outflow(1.0, 100)
    assert out.state.cash == pytest.approx(expected_cash)
    assert out.state.cash >= target_cash
    assert events_of(out, "cash_yield")[0]["cash_after"] == pytest.approx(1010.0)
    assert_json_safe(out)


# ---------------------------------------------------------------------------
# 月末边界检查 / 12 个月计数
# ---------------------------------------------------------------------------


def test_band_edges_exactly_15_and_35_are_inside():
    """四类恰在 15%/35% 边界：严格越界才算，边界上视为未越界并清零计数。"""
    state = boundary_state(stock=1500, bond=1500, gold=3500, cash=3500, months=4)
    out = step_permanent_day(
        make_config(), state, make_day("2025-01-31", make_bars(1.0), is_month_end=True)
    )
    row = out.equity_row
    assert row["stock_weight"] == 0.15
    assert row["bond_weight"] == 0.15
    assert row["gold_weight"] == 0.35
    assert row["cash_weight"] == 0.35
    assert out.state.months_outside_band == 0
    assert out.state.pending_orders == []
    assert types_of(out) == ["month_end_check"]
    assert out.events[0]["outside_band"] is False
    assert out.events[0]["breaches"] == []
    assert out.events[0]["previous_months_outside_band"] == 4
    assert events_of(out, "boundary_breach") == []
    assert events_of(out, "rebalance_triggered") == []
    assert_json_safe(out)


def test_stock_band_uses_combined_510880_and_510300_value():
    """股票=510880+510300 合计 35% 在边界内；单看 510300 只有 10%（若按单只算会误判）。"""
    lots = {
        "510880": [lot("2024-01-02", 2500, 2500.0)],
        "510300": [lot("2024-01-02", 1000, 1000.0)],
        "511010": [lot("2024-01-02", 2000, 2000.0)],
        "518880": [lot("2024-01-02", 3000, 3000.0)],
    }
    state = make_state(cash=1500.0, lots=lots, months=5)
    out = step_permanent_day(
        make_config(), state, make_day("2025-01-31", make_bars(1.0), is_month_end=True)
    )
    assert out.equity_row["stock_value"] == pytest.approx(3500.0)
    assert out.equity_row["stock_weight"] == pytest.approx(0.35)
    assert out.state.months_outside_band == 0
    assert out.events[0]["outside_band"] is False
    assert events_of(out, "boundary_breach") == []


@pytest.mark.parametrize(
    "stock,bond,gold,cash,expected",
    [
        (3600, 2000, 2900, 1500, [("stock", "above_max")]),
        (1400, 2000, 3000, 3600, [("stock", "below_min"), ("cash", "above_max")]),
        (2000, 3600, 2900, 1500, [("bond", "above_max")]),
        (2000, 1400, 3000, 3600, [("bond", "below_min"), ("cash", "above_max")]),
        (2000, 2000, 3600, 2400, [("gold", "above_max")]),
        (2000, 2000, 1400, 4600, [("gold", "below_min"), ("cash", "above_max")]),
        (2000, 2000, 2000, 4000, [("cash", "above_max")]),
        (3600, 2200, 2800, 1400, [("stock", "above_max"), ("cash", "below_min")]),
    ],
)
def test_strict_breach_detection_for_each_broad_class(stock, bond, gold, cash, expected):
    state = boundary_state(stock=stock, bond=bond, gold=gold, cash=cash, months=4)
    out = step_permanent_day(
        make_config(), state, make_day("2025-01-31", make_bars(1.0), is_month_end=True)
    )
    assert out.state.months_outside_band == 5
    assert out.state.pending_orders == []  # 5 < 12，不触发
    check = out.events[0]
    assert check["type"] == "month_end_check"
    assert check["outside_band"] is True
    assert check["previous_months_outside_band"] == 4
    assert check["months_outside_band"] == 5
    assert [(b["asset_class"], b["kind"]) for b in check["breaches"]] == expected
    breaches = events_of(out, "boundary_breach")
    assert [(b["asset_class"], b["kind"]) for b in breaches] == expected
    for b in breaches:
        assert b["band_low"] == 0.15 and b["band_high"] == 0.35
        assert b["months_outside_band"] == 5
        assert b["weight"] == pytest.approx(out.equity_row[f"{b['asset_class']}_weight"])
    assert events_of(out, "rebalance_triggered") == []
    assert out.trades == [] and out.orders == []
    assert_json_safe(out)


def test_months_outside_only_updates_on_month_end():
    state = boundary_state(stock=3600, bond=2000, gold=2900, cash=1500, months=3)
    out = step_permanent_day(
        make_config(), state, make_day("2025-01-15", make_bars(1.0), is_month_end=False)
    )
    assert out.state.months_outside_band == 3
    assert out.events == []
    assert out.state.pending_orders == []


def test_months_outside_increments_and_resets_when_back_inside():
    cfg = make_config()
    bars = make_bars(1.0)
    # 越界：stock 36% > 35%
    out1 = step_permanent_day(
        cfg,
        boundary_state(stock=3600, bond=2000, gold=2900, cash=1500, months=0),
        make_day("2025-01-31", bars, is_month_end=True),
    )
    assert out1.state.months_outside_band == 1
    assert out1.state.pending_orders == []
    out2 = step_permanent_day(
        cfg,
        boundary_state(stock=3600, bond=2000, gold=2900, cash=1500, months=1),
        make_day("2025-02-28", bars, is_month_end=True),
    )
    assert out2.state.months_outside_band == 2
    assert out2.state.pending_orders == []
    # 回到边界内（stock 35%、cash 15% 恰在边界）→ 清零。
    out3 = step_permanent_day(
        cfg,
        boundary_state(stock=3500, bond=2000, gold=3000, cash=1500, months=2),
        make_day("2025-03-31", bars, is_month_end=True),
    )
    assert out3.state.months_outside_band == 0
    assert out3.state.pending_orders == []
    assert out3.events[0]["outside_band"] is False
    assert out3.events[0]["previous_months_outside_band"] == 2
    # 再次越界从 1 重新开始。
    out4 = step_permanent_day(
        cfg,
        boundary_state(stock=3600, bond=2000, gold=2900, cash=1500, months=0),
        make_day("2025-04-30", bars, is_month_end=True),
    )
    assert out4.state.months_outside_band == 1
    assert out4.state.pending_orders == []


def test_outside_month_end_at_count_11_does_not_trigger():
    state = boundary_state(stock=3600, bond=2000, gold=2900, cash=1500, months=10)
    out = step_permanent_day(
        make_config(), state, make_day("2025-01-31", make_bars(1.0), is_month_end=True)
    )
    assert out.state.months_outside_band == 11
    assert out.state.pending_orders == []
    assert events_of(out, "rebalance_triggered") == []
    assert types_of(out) == ["month_end_check", "boundary_breach"]


def test_twelfth_consecutive_outside_month_end_sets_full_rebalance_pending_intent():
    cfg = make_config()
    bars = make_bars(1.0)
    # 第 1~11 个月末：计数逐月累加，不生成 pending。
    for month in range(1, 12):
        state = boundary_state(stock=3600, bond=2000, gold=2900, cash=1500, months=month - 1)
        out = step_permanent_day(
            cfg, state, make_day(f"2025-{month:02d}-28", bars, is_month_end=True)
        )
        assert out.state.months_outside_band == month
        assert out.state.pending_orders == []
        assert events_of(out, "rebalance_triggered") == []

    # 第 12 个连续越界月末：生成次日开盘的完整再平衡 intent（不含股数/价格，届时按开盘算）。
    state = boundary_state(stock=3600, bond=2000, gold=2900, cash=1500, months=11)
    out = step_permanent_day(cfg, state, make_day("2025-12-31", bars, is_month_end=True))
    assert out.state.months_outside_band == 12
    assert out.state.pending_orders == [
        {
            "intent": "full_rebalance",
            "order_date": "2025-12-31",
            "reason": "months_outside_band_reached_max_wait",
            "months_outside_band": 12,
            "max_wait_months": 12,
        }
    ]
    assert "shares" not in out.state.pending_orders[0]
    assert "price" not in out.state.pending_orders[0]
    assert types_of(out) == [
        "month_end_check",
        "boundary_breach",
        "rebalance_triggered",
    ]
    triggered = events_of(out, "rebalance_triggered")[0]
    assert triggered == {
        "date": "2025-12-31",
        "type": "rebalance_triggered",
        "order_date": "2025-12-31",
        "months_outside_band": 12,
        "max_wait_months": 12,
        "reason": "months_outside_band_reached_max_wait",
    }
    # 当日仍无成交（收盘判定、次日开盘执行）。
    assert out.trades == [] and out.orders == []
    assert_json_safe(out)


def test_inside_at_12_months_resets_and_never_triggers():
    state = boundary_state(stock=3500, bond=2000, gold=3000, cash=1500, months=12)
    out = step_permanent_day(
        make_config(), state, make_day("2025-12-31", make_bars(1.0), is_month_end=True)
    )
    assert out.state.months_outside_band == 0
    assert out.state.pending_orders == []
    assert types_of(out) == ["month_end_check"]
    assert events_of(out, "rebalance_triggered") == []


def test_count_already_at_12_and_still_outside_retriggers_next_month_end():
    state = boundary_state(stock=3600, bond=2000, gold=2900, cash=1500, months=12)
    out = step_permanent_day(
        make_config(), state, make_day("2025-01-31", make_bars(1.0), is_month_end=True)
    )
    assert out.state.months_outside_band == 13
    assert len(out.state.pending_orders) == 1
    assert out.state.pending_orders[0]["months_outside_band"] == 13
    assert out.state.pending_orders[0]["order_date"] == "2025-01-31"
    assert len(events_of(out, "rebalance_triggered")) == 1


def test_zero_equity_month_end_is_not_a_breach():
    out = step_permanent_day(
        make_config(), make_state(), make_day("2025-01-31", make_bars(), is_month_end=True)
    )
    assert out.state.months_outside_band == 0
    assert out.state.pending_orders == []
    assert types_of(out) == ["month_end_check"]
    check = out.events[0]
    assert check["outside_band"] is False
    assert check["breaches"] == []
    assert check["weights"] == {"stock": 0.0, "bond": 0.0, "gold": 0.0, "cash": 0.0}
    assert out.equity_row["equity"] == 0.0
    assert_json_safe(out)


# ---------------------------------------------------------------------------
# 次日开盘完整再平衡
# ---------------------------------------------------------------------------


def test_full_rebalance_uses_open_equity_targets_sells_first_then_buys_by_gap():
    cfg = make_config()
    initial_state = make_state(
        cash=1000.0,
        lots={"518880": [lot("2024-01-02", 10000, 50000.0)]},
        months=12,
        pending=[rebalance_intent("2025-01-31", 12)],
    )
    snapshot = copy.deepcopy(initial_state)
    opens = {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0}
    closes = {"510880": 2.2, "510300": 3.1, "511010": 100.5, "518880": 9.5}
    bars = make_bars(opens, closes=closes)
    day = make_day("2025-02-03", bars)
    out = step_permanent_day(cfg, initial_state, day)

    equity_open = 1000.0 + 10000 * 10.0  # 101000
    target_cash = cfg.core_targets["cash"] * equity_open
    targets = target_shares(cfg, equity_open, opens)
    assert targets == {"510880": 6600, "510300": 2600, "511010": 200, "518880": 2600}
    assert target_cash == pytest.approx(26578.94736842105)

    # 卖：固定顺序中仅 518880 超配（10000-2600=7400）。买：缺口 511010=20000 > 510880=13200 > 510300=7800。
    assert [(t["code"], t["side"], t["shares"], t["price"], t["reason"]) for t in out.trades] == [
        ("518880", "sell", 7400, 10.0, "rebalance_sell"),
        ("511010", "buy", 200, 100.0, "rebalance_buy"),
        ("510880", "buy", 6600, 2.0, "rebalance_buy"),
        ("510300", "buy", 2600, 3.0, "rebalance_buy"),
    ]
    for t in out.trades:
        assert list(t) == list(TRADE_COLUMNS)
        assert t["date"] == "2025-02-03"
        assert t["asset_class"] == ASSET_CLASS_BY_CODE[t["code"]]
        assert t["shares"] % LOT_SIZE == 0
        assert t["cost"] == pytest.approx(fee(t["side"], t["price"], t["shares"]))
    # 显式核对默认成本口径：卖出含印花税；买入无印花税；佣金 = max(成交额*3‰, 5)。
    assert out.trades[0]["cost"] == pytest.approx(
        74000.0
        * (
            DEFAULT_PARAMS.commission_rate
            + DEFAULT_PARAMS.stamp_duty_rate
            + DEFAULT_PARAMS.transfer_fee_rate
            + DEFAULT_PARAMS.slippage_rate
        )
    )
    assert out.trades[1]["cost"] == pytest.approx(
        20000.0
        * (
            DEFAULT_PARAMS.commission_rate
            + DEFAULT_PARAMS.transfer_fee_rate
            + DEFAULT_PARAMS.slippage_rate
        )
    )

    expected_cash = (
        1000.0
        + sell_inflow(10.0, 7400)
        - buy_outflow(100.0, 200)
        - buy_outflow(2.0, 6600)
        - buy_outflow(3.0, 2600)
    )
    assert out.state.cash == pytest.approx(expected_cash)
    assert out.state.cash >= target_cash

    # 订单：order_date=月末判定日，exec_date=今日；先卖后买。
    assert out.orders == [
        {
            "order_date": "2025-01-31",
            "exec_date": "2025-02-03",
            "code": "518880",
            "asset_class": "gold",
            "side": "sell",
            "shares": 7400,
            "status": "filled",
            "reason": "rebalance_sell",
        },
        {
            "order_date": "2025-01-31",
            "exec_date": "2025-02-03",
            "code": "511010",
            "asset_class": "bond",
            "side": "buy",
            "shares": 200,
            "status": "filled",
            "reason": "rebalance_buy",
        },
        {
            "order_date": "2025-01-31",
            "exec_date": "2025-02-03",
            "code": "510880",
            "asset_class": "stock",
            "side": "buy",
            "shares": 6600,
            "status": "filled",
            "reason": "rebalance_buy",
        },
        {
            "order_date": "2025-01-31",
            "exec_date": "2025-02-03",
            "code": "510300",
            "asset_class": "stock",
            "side": "buy",
            "shares": 2600,
            "status": "filled",
            "reason": "rebalance_buy",
        },
    ]
    for o in out.orders:
        assert list(o) == list(ORDER_COLUMNS)

    # 事件顺序：每条腿 order_generated → order_filled → trade。
    assert types_of(out) == ["order_generated", "order_filled", "trade"] * 4
    generated = events_of(out, "order_generated")
    assert [(e["code"], e["side"], e["planned_shares"], e["reason"]) for e in generated] == [
        ("518880", "sell", 7400, "full_rebalance"),
        ("511010", "buy", 200, "full_rebalance"),
        ("510880", "buy", 6600, "full_rebalance"),
        ("510300", "buy", 2600, "full_rebalance"),
    ]
    filled = events_of(out, "order_filled")
    assert [(e["code"], e["side"], e["shares"]) for e in filled] == [
        ("518880", "sell", 7400),
        ("511010", "buy", 200),
        ("510880", "buy", 6600),
        ("510300", "buy", 2600),
    ]
    assert all(e["order_date"] == "2025-01-31" for e in generated + filled)
    trade_events = events_of(out, "trade")
    assert [(e["code"], e["side"], e["shares"]) for e in trade_events] == [
        ("518880", "sell", 7400),
        ("511010", "buy", 200),
        ("510880", "buy", 6600),
        ("510300", "buy", 2600),
    ]
    # 新状态：pending 清空、计数不重置；FIFO 卖掉旧 lot 的 7400 份，成本按比例保留 2600/10000。
    assert out.state.pending_orders == []
    assert out.state.months_outside_band == 12
    assert out.state.positions["518880"] == [
        {"buy_date": "2024-01-02", "shares": 2600, "cost": pytest.approx(13000.0)}
    ]
    assert out.state.positions["511010"] == [
        {"buy_date": "2025-02-03", "shares": 200, "cost": pytest.approx(buy_outflow(100.0, 200))}
    ]
    assert out.state.positions["510880"] == [
        {"buy_date": "2025-02-03", "shares": 6600, "cost": pytest.approx(buy_outflow(2.0, 6600))}
    ]
    assert out.state.positions["510300"] == [
        {"buy_date": "2025-02-03", "shares": 2600, "cost": pytest.approx(buy_outflow(3.0, 2600))}
    ]

    # 收盘盯市用 close，不用 open；再平衡目标只用 open。
    row = out.equity_row
    assert list(row) == list(EQUITY_COLUMNS)
    assert row["date"] == "2025-02-03"
    assert row["cash"] == pytest.approx(expected_cash)
    assert row["stock_value"] == pytest.approx(6600 * 2.2 + 2600 * 3.1)
    assert row["bond_value"] == pytest.approx(200 * 100.5)
    assert row["gold_value"] == pytest.approx(2600 * 9.5)
    equity_close = expected_cash + 6600 * 2.2 + 2600 * 3.1 + 200 * 100.5 + 2600 * 9.5
    assert row["equity"] == pytest.approx(equity_close)
    assert row["stock_weight"] == pytest.approx((6600 * 2.2 + 2600 * 3.1) / equity_close)
    assert row["bond_weight"] == pytest.approx(200 * 100.5 / equity_close)
    assert row["gold_weight"] == pytest.approx(2600 * 9.5 / equity_close)
    assert row["cash_weight"] == pytest.approx(expected_cash / equity_close)

    assert out.cashflows == []
    # 纯函数：传入状态/待办未被修改，输出不与输入共享引用。
    assert initial_state == snapshot
    out.state.positions["518880"][0]["shares"] = 1
    out.state.pending_orders.append({"intent": "x"})
    assert initial_state == snapshot
    assert_json_safe(out)


def test_rebalance_buy_legs_limited_by_actual_cash_when_other_sell_is_blocked():
    """511010 卖腿停牌被拒：不假设其回款；510300 目标 2900 份只能买 2600 份。"""
    cfg = make_config()
    state = make_state(
        cash=1000.0,
        lots={
            "518880": [lot("2024-01-02", 8000, 80000.0)],
            "511010": [lot("2024-01-02", 300, 30000.0)],
        },
        months=12,
        pending=[rebalance_intent("2025-01-31", 12)],
    )
    opens = {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0}
    bars = make_bars(opens)
    bars["511010"]["volume"] = 0.0  # 债券卖腿停牌
    out = step_permanent_day(cfg, state, make_day("2025-02-03", bars))

    equity_open = 1000.0 + 8000 * 10.0 + 300 * 100.0  # 111000
    target_cash = cfg.core_targets["cash"] * equity_open
    targets = target_shares(cfg, equity_open, opens)
    assert targets == {"510880": 7300, "510300": 2900, "511010": 200, "518880": 2900}

    # 订单顺序：卖腿按固定顺序（511010 先于 518880）；买腿按缺口降序（510880 14600 > 510300 8700）。
    assert [(o["code"], o["side"], o["shares"], o["status"], o["reason"]) for o in out.orders] == [
        ("511010", "sell", 0, "expired", "suspended"),
        ("518880", "sell", 5100, "filled", "rebalance_sell"),
        ("510880", "buy", 7300, "filled", "rebalance_buy"),
        ("510300", "buy", 2600, "filled", "rebalance_buy"),
    ]
    assert [(t["code"], t["side"], t["shares"]) for t in out.trades] == [
        ("518880", "sell", 5100),
        ("510880", "buy", 7300),
        ("510300", "buy", 2600),
    ]
    # 510300 被现金地板削减：计划 2900 → 实成 2600；若把被拒债券卖款 10000 当成到账会买满 2900。
    gen = {e["code"]: e for e in events_of(out, "order_generated") if e["side"] == "buy"}
    assert gen["510300"]["planned_shares"] == 2900
    expired = events_of(out, "order_expired")
    assert len(expired) == 1
    assert expired[0]["code"] == "511010" and expired[0]["reason"] == "suspended"
    assert expired[0]["planned_shares"] == 100 and expired[0]["side"] == "sell"
    assert expired[0]["order_reason"] == "full_rebalance"
    assert "511010" not in [t["code"] for t in out.trades]

    expected_cash = (
        1000.0
        + sell_inflow(10.0, 5100)
        - buy_outflow(2.0, 7300)
        - buy_outflow(3.0, 2600)
    )
    assert out.state.cash == pytest.approx(expected_cash)
    assert out.state.cash >= target_cash
    # 现金地板紧约束：余量约 70 元，远小于 1 手 510300（约 305 元）。
    assert 0.0 <= out.state.cash - target_cash < buy_outflow(3.0, 100)
    # 若假设债券回款 9954.9 元，510300 会买满 2900 份；实际没有。
    assert held(out.state, "510300") == 2600
    assert held(out.state, "511010") == 300
    assert held(out.state, "518880") == 2900
    assert out.state.positions["518880"] == [
        {"buy_date": "2024-01-02", "shares": 2900, "cost": pytest.approx(29000.0)}
    ]
    assert out.state.positions["511010"] == [lot("2024-01-02", 300, 30000.0)]
    assert out.state.pending_orders == []
    assert out.state.months_outside_band == 12
    assert_json_safe(out)


def test_blocked_sell_does_not_assume_proceeds_and_all_buy_legs_expire():
    cfg = make_config()
    state = make_state(
        cash=1000.0,
        lots={"518880": [lot("2024-01-02", 10000, 50000.0)]},
        months=12,
        pending=[rebalance_intent("2025-01-31", 12)],
    )
    opens = {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0}
    bars = make_bars(opens)
    bars["518880"]["volume"] = 0.0  # 卖腿停牌
    out = step_permanent_day(cfg, state, make_day("2025-02-03", bars))

    target_cash = cfg.core_targets["cash"] * 101000.0
    assert out.trades == []
    assert out.state.cash == 1000.0
    assert held(out.state, "518880") == 10000
    assert out.state.positions["518880"] == [lot("2024-01-02", 10000, 50000.0)]
    assert out.state.pending_orders == []
    assert out.state.months_outside_band == 12
    # 4 条腿全部 expired：卖出停牌，买入因现金 1000 < 目标现金 26579 而一手都买不起。
    assert [(o["code"], o["side"], o["shares"], o["status"], o["reason"]) for o in out.orders] == [
        ("518880", "sell", 0, "expired", "suspended"),
        ("511010", "buy", 0, "expired", "insufficient_cash"),
        ("510880", "buy", 0, "expired", "insufficient_cash"),
        ("510300", "buy", 0, "expired", "insufficient_cash"),
    ]
    assert out.state.cash < target_cash
    assert types_of(out) == ["order_generated", "order_expired"] * 4
    generated = events_of(out, "order_generated")
    assert [(e["code"], e["side"], e["planned_shares"]) for e in generated] == [
        ("518880", "sell", 7400),
        ("511010", "buy", 200),
        ("510880", "buy", 6600),
        ("510300", "buy", 2600),
    ]
    expired = events_of(out, "order_expired")
    assert [(e["code"], e["side"], e["planned_shares"], e["reason"]) for e in expired] == [
        ("518880", "sell", 7400, "suspended"),
        ("511010", "buy", 200, "insufficient_cash"),
        ("510880", "buy", 6600, "insufficient_cash"),
        ("510300", "buy", 2600, "insufficient_cash"),
    ]
    assert events_of(out, "order_filled") == []
    assert_json_safe(out)


def test_rebalance_buys_blocked_at_limit_up_keep_sale_proceeds_in_cash():
    cfg = make_config()
    state = make_state(
        cash=1000.0,
        lots={"518880": [lot("2024-01-02", 10000, 50000.0)]},
        months=12,
        pending=[rebalance_intent("2025-01-31", 12)],
    )
    opens = {"510880": 2.194, "510300": 3.291, "511010": 109.7, "518880": 10.0}
    prev = {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0}
    bars = make_bars(opens, prev_closes=prev)
    out = step_permanent_day(cfg, state, make_day("2025-02-03", bars))

    targets = target_shares(cfg, 101000.0, opens)
    assert targets == {"510880": 6000, "510300": 2400, "511010": 200, "518880": 2600}
    # 卖单正常成交（涨停不影响卖出），但三个买腿都在涨停价 → expired limit_up。
    assert [(o["code"], o["side"], o["shares"], o["status"], o["reason"]) for o in out.orders] == [
        ("518880", "sell", 7400, "filled", "rebalance_sell"),
        ("511010", "buy", 0, "expired", "limit_up"),
        ("510880", "buy", 0, "expired", "limit_up"),
        ("510300", "buy", 0, "expired", "limit_up"),
    ]
    assert [(t["code"], t["side"], t["shares"]) for t in out.trades] == [("518880", "sell", 7400)]
    cash = 1000.0 + sell_inflow(10.0, 7400)
    assert out.state.cash == pytest.approx(cash)
    assert out.state.cash >= cfg.core_targets["cash"] * 101000.0
    assert held(out.state, "518880") == 2600
    assert held(out.state, "510880") == 0
    assert held(out.state, "511010") == 0
    assert held(out.state, "510300") == 0
    expired = events_of(out, "order_expired")
    assert [(e["code"], e["planned_shares"], e["reason"]) for e in expired] == [
        ("511010", 200, "limit_up"),
        ("510880", 6000, "limit_up"),
        ("510300", 2400, "limit_up"),
    ]
    assert_json_safe(out)


def test_sell_blocked_at_limit_down_boundary_and_allowed_just_above():
    cfg = make_config()
    state_template = make_state(
        cash=1000.0,
        lots={"518880": [lot("2024-01-02", 10000, 50000.0)]},
        months=12,
        pending=[rebalance_intent("2025-01-31", 12)],
    )

    # 跌停边界：sell 可成交当且仅当 open > prev_close*(1-0.097)。9.03 == 9.03 → 不可卖。
    bars_blocked = make_bars(
        {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 9.03},
        prev_closes={"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0},
    )
    out_blocked = step_permanent_day(
        cfg, copy.deepcopy(state_template), make_day("2025-02-03", bars_blocked)
    )
    assert out_blocked.orders[0]["code"] == "518880"
    assert out_blocked.orders[0]["side"] == "sell"
    assert out_blocked.orders[0]["status"] == "expired"
    assert out_blocked.orders[0]["reason"] == "limit_down"
    assert out_blocked.trades == []
    assert held(out_blocked.state, "518880") == 10000
    assert out_blocked.state.cash == 1000.0

    # 略高于跌停价：9.031 > 9.03 → 可卖。
    opens_ok = {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 9.031}
    bars_ok = make_bars(
        opens_ok,
        prev_closes={"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0},
    )
    out_ok = step_permanent_day(cfg, copy.deepcopy(state_template), make_day("2025-02-03", bars_ok))
    targets = target_shares(cfg, 1000.0 + 10000 * 9.031, opens_ok)
    expected_excess = 10000 - targets["518880"]
    assert expected_excess == 7400
    assert out_ok.trades[0]["side"] == "sell"
    assert out_ok.trades[0]["code"] == "518880"
    assert out_ok.trades[0]["shares"] == expected_excess
    assert out_ok.trades[0]["price"] == 9.031
    assert out_ok.orders[0]["status"] == "filled"
    assert held(out_ok.state, "518880") == targets["518880"]
    target_cash = cfg.core_targets["cash"] * (1000.0 + 10000 * 9.031)
    assert out_ok.state.cash >= target_cash
    assert_json_safe(out_ok)


@pytest.mark.parametrize(
    "volume,tradestatus",
    [(0.0, 1), (-5.0, 1), (float("nan"), 1), (None, 1), (100000.0, 0), (100000.0, "0")],
)
def test_sell_blocked_by_suspension_variants(volume, tradestatus):
    cfg = make_config()
    state = make_state(
        cash=1000.0,
        lots={"518880": [lot("2024-01-02", 10000, 50000.0)]},
        months=12,
        pending=[rebalance_intent("2025-01-31", 12)],
    )
    bars = make_bars(
        {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0},
        volumes={"518880": volume},
        tradestatus={"518880": tradestatus},
    )
    out = step_permanent_day(cfg, state, make_day("2025-02-03", bars))
    assert out.orders[0]["code"] == "518880"
    assert out.orders[0]["status"] == "expired"
    assert out.orders[0]["reason"] == "suspended"
    assert out.trades == []
    assert out.state.cash == 1000.0
    assert held(out.state, "518880") == 10000


def test_sell_order_sequence_follows_fixed_etf_order_not_gap():
    cfg = make_config()
    state = make_state(
        cash=1000.0,
        lots={
            "518880": [lot("2024-01-02", 8000, 80000.0)],
            "511010": [lot("2024-01-02", 400, 40000.0)],
        },
        months=12,
        pending=[rebalance_intent("2025-01-31", 12)],
    )
    opens = {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0}
    out = step_permanent_day(cfg, state, make_day("2025-02-03", make_bars(opens)))
    targets = target_shares(cfg, 121000.0, opens)
    assert targets == {"510880": 7900, "510300": 3100, "511010": 300, "518880": 3100}
    # 固定顺序 510880→510300→511010→518880：两笔超配卖单先 511010 后 518880，再按缺口买。
    assert [(t["code"], t["side"], t["shares"]) for t in out.trades] == [
        ("511010", "sell", 100),
        ("518880", "sell", 4900),
        ("510880", "buy", 7900),
        ("510300", "buy", 3100),
    ]
    assert [(o["code"], o["side"], o["shares"], o["status"]) for o in out.orders] == [
        ("511010", "sell", 100, "filled"),
        ("518880", "sell", 4900, "filled"),
        ("510880", "buy", 7900, "filled"),
        ("510300", "buy", 3100, "filled"),
    ]
    expected_cash = (
        1000.0
        + sell_inflow(100.0, 100)
        + sell_inflow(10.0, 4900)
        - buy_outflow(2.0, 7900)
        - buy_outflow(3.0, 3100)
    )
    assert out.state.cash == pytest.approx(expected_cash)
    assert out.state.cash >= cfg.core_targets["cash"] * 121000.0
    assert held(out.state, "511010") == 300
    assert held(out.state, "518880") == 3100
    assert_json_safe(out)


def test_rebalance_target_shares_use_next_open_equity_not_month_end_close():
    """月末收盘 10 元触发；次日开盘 20 元 → E_open=150000，黄金目标 1900 份、卖 3100 份（非 2400）。"""
    cfg = make_config()
    state = make_state(
        cash=50000.0,
        lots={"518880": [lot("2024-01-02", 5000, 50000.0)]},
        months=12,
        pending=[rebalance_intent("2025-01-31", 12)],
    )
    opens = {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 20.0}
    prev = {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0}
    out = step_permanent_day(cfg, state, make_day("2025-02-03", make_bars(opens, prev_closes=prev)))

    equity_open = 50000.0 + 5000 * 20.0  # 150000
    targets = target_shares(cfg, equity_open, opens)
    assert targets == {"510880": 9800, "510300": 3900, "511010": 300, "518880": 1900}
    # 若错用月末收盘价 10 计算：E=100000、黄金目标 2600、卖 2400。实现必须卖 3100。
    assert target_shares(
        cfg, 50000.0 + 5000 * 10.0, {**opens, "518880": 10.0}
    )["518880"] == 2600
    sell = out.trades[0]
    assert (sell["code"], sell["side"], sell["shares"], sell["price"]) == ("518880", "sell", 3100, 20.0)
    assert held(out.state, "518880") == 1900
    assert out.orders[0]["order_date"] == "2025-01-31"
    assert out.orders[0]["exec_date"] == "2025-02-03"
    # 买入按缺口：511010 30000 > 510880 19600 > 510300 11700。
    assert [(t["code"], t["shares"], t["price"]) for t in out.trades[1:]] == [
        ("511010", 300, 100.0),
        ("510880", 9800, 2.0),
        ("510300", 3900, 3.0),
    ]
    cash = (
        50000.0
        + sell_inflow(20.0, 3100)
        - buy_outflow(100.0, 300)
        - buy_outflow(2.0, 9800)
        - buy_outflow(3.0, 3900)
    )
    assert out.state.cash == pytest.approx(cash)
    target_cash = cfg.core_targets["cash"] * equity_open
    assert out.state.cash >= target_cash
    # 各 ETF 已买满 target_shares（无剩余缺口），剩余现金来自整手向下取整；不再超额买入。
    assert held(out.state, "510880") == targets["510880"]
    assert held(out.state, "510300") == targets["510300"]
    assert held(out.state, "511010") == targets["511010"]
    assert out.state.cash - target_cash == pytest.approx(cash - target_cash)
    assert out.state.cash - target_cash > buy_outflow(3.0, 100)
    assert_json_safe(out)


def test_contribution_on_month_end_only_sets_pending_then_next_open_rebalances():
    cfg = make_config()
    state = make_state(
        cash=1000.0,
        lots={"518880": [lot("2024-01-02", 10000, 50000.0)]},
        months=11,
    )
    bars = make_bars({"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0})
    day = make_day("2025-01-31", bars, is_contribution_day=True, is_month_end=True)
    out = step_permanent_day(cfg, state, day)

    # 开盘：现金 1000 + 贡献 4750 = 5750 ≤ 目标现金 27828.95 → 不买不卖。
    assert out.cashflows == [{"date": "2025-01-31", "kind": "contribution", "amount": 4750.0}]
    assert out.trades == [] and out.orders == []
    assert out.state.cash == pytest.approx(5750.0)
    # 收盘：黄金 100000/105750=94.56% > 35%；现金 5.44% < 15% → 首次达到 12 → pending。
    assert out.state.months_outside_band == 12
    assert out.state.pending_orders == [
        {
            "intent": "full_rebalance",
            "order_date": "2025-01-31",
            "reason": "months_outside_band_reached_max_wait",
            "months_outside_band": 12,
            "max_wait_months": 12,
        }
    ]
    assert types_of(out) == [
        "contribution",
        "month_end_check",
        "boundary_breach",
        "boundary_breach",
        "boundary_breach",
        "boundary_breach",
        "rebalance_triggered",
    ]
    check = events_of(out, "month_end_check")[0]
    # 仅持黄金 + 现金：股票 0%、债券 0%、现金 5.44% 均 <15%，黄金 94.56% >35%。
    assert [(b["asset_class"], b["kind"]) for b in check["breaches"]] == [
        ("stock", "below_min"),
        ("bond", "below_min"),
        ("gold", "above_max"),
        ("cash", "below_min"),
    ]
    assert_json_safe(out)

    # 次日开盘执行：E_open = 5750 + 100000 = 105750，黄金目标 2700 份 → 卖 7300 份。
    day2 = make_day("2025-02-03", bars)
    out2 = step_permanent_day(cfg, out.state, day2)
    targets = target_shares(cfg, 105750.0, {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0})
    assert targets == {"510880": 6900, "510300": 2700, "511010": 200, "518880": 2700}
    assert [(t["code"], t["side"], t["shares"]) for t in out2.trades] == [
        ("518880", "sell", 7300),
        ("511010", "buy", 200),
        ("510880", "buy", 6900),
        ("510300", "buy", 2700),
    ]
    assert out2.orders[0]["order_date"] == "2025-01-31"
    assert out2.orders[0]["exec_date"] == "2025-02-03"
    assert out2.state.pending_orders == []
    assert out2.state.months_outside_band == 12  # 开盘执行不重置等待计数
    assert out2.cashflows == []
    assert_json_safe(out2)


def test_rebalance_at_open_runs_before_same_day_contribution_cashflow():
    """pending 与贡献同日：先按 E_open=101000 再平衡，再记 4750 并按新权益投低配。"""
    cfg = make_config()
    state = make_state(
        cash=1000.0,
        lots={"518880": [lot("2024-01-02", 10000, 50000.0)]},
        months=12,
        pending=[rebalance_intent("2025-01-31", 12)],
    )
    opens = {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0}
    out = step_permanent_day(
        cfg, state, make_day("2025-02-03", make_bars(opens), is_contribution_day=True)
    )

    # 再平衡按 101000（不含当日 4750）：黄金目标 2600 份、卖 7400 份。
    assert ("518880", "sell", 7400) in [(t["code"], t["side"], t["shares"]) for t in out.trades]
    assert out.cashflows == [{"date": "2025-02-03", "kind": "contribution", "amount": 4750.0}]
    assert [e["type"] for e in out.events[:12]] == ["order_generated", "order_filled", "trade"] * 4
    assert types_of(out)[12:] == ["contribution", "trade", "trade", "trade"]

    # 再平衡后现金 33501.85；+4750=38251.85；持仓开盘市值 67000 → E=105251.85，目标现金 27697.86。
    rebalance_cash = (
        1000.0
        + sell_inflow(10.0, 7400)
        - buy_outflow(100.0, 200)
        - buy_outflow(2.0, 6600)
        - buy_outflow(3.0, 2600)
    )
    assert rebalance_cash == pytest.approx(33501.85)
    cash_after_contrib = rebalance_cash + 4750.0
    equity_open = cash_after_contrib + 6600 * 2.0 + 2600 * 3.0 + 200 * 100.0 + 2600 * 10.0
    target_cash = cfg.core_targets["cash"] * equity_open
    # 缺口：510880 648.93、518880 1697.86、510300 509.36（511010 目标 7697.86 不足一手）。
    contrib_trades = [t for t in out.trades if t["reason"] == "contribution_buy"]
    assert [(t["code"], t["shares"]) for t in contrib_trades] == [
        ("518880", 100),
        ("510880", 300),
        ("510300", 100),
    ]
    final_cash = cash_after_contrib - sum(
        buy_outflow(t["price"], t["shares"]) for t in contrib_trades
    )
    assert out.state.cash == pytest.approx(final_cash)
    assert final_cash >= target_cash
    assert held(out.state, "518880") == 2700
    assert held(out.state, "510880") == 6900
    assert held(out.state, "510300") == 2700
    assert_json_safe(out)


# ---------------------------------------------------------------------------
# 失败不再自动重试；仅下一个月末仍越界且 count>=12 才重试
# ---------------------------------------------------------------------------


def test_failed_rebalance_is_not_retried_on_next_day():
    cfg = make_config()
    state = make_state(
        cash=1000.0,
        lots={"518880": [lot("2024-01-02", 10000, 50000.0)]},
        months=12,
        pending=[rebalance_intent("2025-01-31", 12)],
    )
    opens = {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0}
    bars_blocked = make_bars(opens)
    bars_blocked["518880"]["volume"] = 0.0
    out1 = step_permanent_day(cfg, state, make_day("2025-02-03", bars_blocked))
    assert out1.trades == []
    assert out1.state.pending_orders == []

    # 次日正常行情：没有 pending，不自动重试；也不是月末，不检查/不重新生成。
    out2 = step_permanent_day(cfg, out1.state, make_day("2025-02-04", make_bars(opens)))
    assert out2.orders == []
    assert out2.trades == []
    assert out2.events == []
    assert out2.cashflows == []
    assert out2.state.pending_orders == []
    assert out2.state.cash == pytest.approx(1000.0)
    assert out2.state.months_outside_band == 12
    assert held(out2.state, "518880") == 10000
    assert_json_safe(out2)


def test_still_outside_next_month_end_retriggers_and_executes_following_open():
    cfg = make_config()
    state = make_state(
        cash=1000.0,
        lots={"518880": [lot("2024-01-02", 10000, 50000.0)]},
        months=12,
        pending=[rebalance_intent("2025-01-31", 12)],
    )
    opens = {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0}
    bars_blocked = make_bars(opens)
    bars_blocked["518880"]["volume"] = 0.0
    out1 = step_permanent_day(cfg, state, make_day("2025-02-03", bars_blocked))
    out2 = step_permanent_day(cfg, out1.state, make_day("2025-02-04", make_bars(opens)))
    assert out2.state.months_outside_band == 12
    assert out2.state.pending_orders == []

    # 下一个月末仍越界（黄金约 99%）：count 12 → 13，重新生成 pending。
    out3 = step_permanent_day(
        cfg, out2.state, make_day("2025-02-28", make_bars(opens), is_month_end=True)
    )
    assert out3.state.months_outside_band == 13
    assert out3.state.pending_orders == [
        {
            "intent": "full_rebalance",
            "order_date": "2025-02-28",
            "reason": "months_outside_band_reached_max_wait",
            "months_outside_band": 13,
            "max_wait_months": 12,
        }
    ]
    # 仅持黄金 + 现金：四类中 stock/bond/cash 低于 15%，gold 高于 35% → 4 条 boundary_breach。
    assert [(e["type"], e.get("months_outside_band")) for e in out3.events] == [
        ("month_end_check", 13),
        ("boundary_breach", 13),
        ("boundary_breach", 13),
        ("boundary_breach", 13),
        ("boundary_breach", 13),
        ("rebalance_triggered", 13),
    ]
    assert out3.trades == [] and out3.orders == []

    # 次一交易日开盘完整调回目标（按当日开盘价/权益）：E=101000，卖 7400 黄金。
    out4 = step_permanent_day(cfg, out3.state, make_day("2025-03-03", make_bars(opens)))
    assert out4.state.pending_orders == []
    assert out4.state.months_outside_band == 13
    assert out4.orders[0]["order_date"] == "2025-02-28"
    assert out4.orders[0]["exec_date"] == "2025-03-03"
    assert [(t["code"], t["side"], t["shares"]) for t in out4.trades] == [
        ("518880", "sell", 7400),
        ("511010", "buy", 200),
        ("510880", "buy", 6600),
        ("510300", "buy", 2600),
    ]
    assert held(out4.state, "518880") == 2600
    assert_json_safe(out4)


# ---------------------------------------------------------------------------
# FIFO / T+1
# ---------------------------------------------------------------------------


def test_fifo_sell_consumes_earliest_lots_and_allocates_cost_basis():
    cfg = make_config()
    state = make_state(
        cash=1000.0,
        lots={
            "518880": [
                lot("2024-01-02", 3000, 24000.0),
                lot("2024-06-03", 4000, 36000.0),
                lot("2025-01-15", 2000, 19000.0),
            ]
        },
        months=12,
        pending=[rebalance_intent("2025-01-31", 12)],
    )
    opens = {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0}
    out = step_permanent_day(cfg, state, make_day("2025-02-03", make_bars(opens)))

    equity_open = 1000.0 + 9000 * 10.0  # 91000
    targets = target_shares(cfg, equity_open, opens)
    assert targets == {"510880": 5900, "510300": 2300, "511010": 200, "518880": 2300}
    sold = 9000 - targets["518880"]
    assert sold == 6700
    sell = out.trades[0]
    assert (sell["code"], sell["side"], sell["shares"]) == ("518880", "sell", 6700)
    assert sell["cost"] == pytest.approx(fee("sell", 10.0, 6700))
    # FIFO：先吃完 2024-01-02 的 3000（成本 24000），再吃 2024-06-03 的 3700/4000
    # （成本 36000*3700/4000=33300，剩 300 份成本 2700）；2025-01-15 的 2000 份不动。
    assert out.state.positions["518880"] == [
        {"buy_date": "2024-06-03", "shares": 300, "cost": pytest.approx(2700.0)},
        {"buy_date": "2025-01-15", "shares": 2000, "cost": pytest.approx(19000.0)},
    ]
    assert held(out.state, "518880") == 2300
    # 新买入 lot 的 buy_date 是执行日。
    for code in ("511010", "510880", "510300"):
        assert len(out.state.positions[code]) == 1
        assert out.state.positions[code][0]["buy_date"] == "2025-02-03"
    cash = (
        1000.0
        + sell_inflow(10.0, 6700)
        - buy_outflow(100.0, targets["511010"])
        - buy_outflow(2.0, targets["510880"])
        - buy_outflow(3.0, targets["510300"])
    )
    assert out.state.cash == pytest.approx(cash)
    assert out.state.cash >= cfg.core_targets["cash"] * equity_open
    assert_json_safe(out)


def test_t_plus_one_blocks_selling_today_lot_entirely():
    cfg = make_config()
    exec_date = "2025-02-03"
    state = make_state(
        cash=1000.0,
        lots={"518880": [lot(exec_date, 10000, 50000.0)]},  # 今日买入
        months=12,
        pending=[rebalance_intent("2025-01-31", 12)],
    )
    opens = {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0}
    out = step_permanent_day(cfg, state, make_day(exec_date, make_bars(opens)))

    assert out.trades == []
    assert out.state.positions["518880"] == [lot(exec_date, 10000, 50000.0)]
    assert out.state.cash == 1000.0
    assert [(o["code"], o["side"], o["shares"], o["status"], o["reason"]) for o in out.orders] == [
        ("518880", "sell", 0, "expired", "t_plus_one"),
        ("511010", "buy", 0, "expired", "insufficient_cash"),
        ("510880", "buy", 0, "expired", "insufficient_cash"),
        ("510300", "buy", 0, "expired", "insufficient_cash"),
    ]
    gen = events_of(out, "order_generated")
    assert [(e["code"], e["side"], e["planned_shares"]) for e in gen] == [
        ("518880", "sell", 7400),
        ("511010", "buy", 200),
        ("510880", "buy", 6600),
        ("510300", "buy", 2600),
    ]
    expired = events_of(out, "order_expired")
    assert expired[0]["code"] == "518880"
    assert expired[0]["reason"] == "t_plus_one"
    assert expired[0]["planned_shares"] == 7400
    assert out.state.pending_orders == []
    assert_json_safe(out)


def test_t_plus_one_limits_sell_to_older_lots_and_buys_to_actual_cash():
    """旧 lot 3000（可卖）+ 今日 lot 7000（不可卖）：超配 7400 只卖 3000 → 现金仅 30864.70。"""
    cfg = make_config()
    exec_date = "2025-02-03"
    state = make_state(
        cash=1000.0,
        lots={
            "518880": [
                lot("2024-01-02", 3000, 15000.0),
                lot(exec_date, 7000, 35000.0),
            ]
        },
        months=12,
        pending=[rebalance_intent("2025-01-31", 12)],
    )
    opens = {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0}
    out = step_permanent_day(cfg, state, make_day(exec_date, make_bars(opens)))

    # 计划卖 7400，但 T+1 只允许 3000 → 一笔 3000 成交；旧 lot 被吃完，今日 lot 原样保留。
    assert out.state.positions["518880"] == [lot(exec_date, 7000, 35000.0)]
    assert held(out.state, "518880") == 7000
    cash_after_sell = 1000.0 + sell_inflow(10.0, 3000)
    assert cash_after_sell == pytest.approx(30864.7)
    target_cash = cfg.core_targets["cash"] * 101000.0

    # 预算 = 30864.70-26578.95=4285.75：511010 一手买不起；510880 买 2100 份；510300 买不起。
    assert [(o["code"], o["side"], o["shares"], o["status"], o["reason"]) for o in out.orders] == [
        ("518880", "sell", 3000, "filled", "rebalance_sell"),
        ("511010", "buy", 0, "expired", "insufficient_cash"),
        ("510880", "buy", 2100, "filled", "rebalance_buy"),
        ("510300", "buy", 0, "expired", "insufficient_cash"),
    ]
    assert [(t["code"], t["side"], t["shares"]) for t in out.trades] == [
        ("518880", "sell", 3000),
        ("510880", "buy", 2100),
    ]
    gen = events_of(out, "order_generated")
    assert [(e["code"], e["side"], e["planned_shares"]) for e in gen] == [
        ("518880", "sell", 7400),
        ("511010", "buy", 200),
        ("510880", "buy", 6600),
        ("510300", "buy", 2600),
    ]
    filled = events_of(out, "order_filled")
    assert [(e["code"], e["shares"]) for e in filled] == [("518880", 3000), ("510880", 2100)]
    expected_cash = cash_after_sell - buy_outflow(2.0, 2100)
    assert out.state.cash == pytest.approx(expected_cash)
    assert out.state.cash >= target_cash
    assert out.state.positions["510880"] == [
        {"buy_date": exec_date, "shares": 2100, "cost": pytest.approx(buy_outflow(2.0, 2100))}
    ]
    assert out.state.pending_orders == []
    assert_json_safe(out)


# ---------------------------------------------------------------------------
# pending intent 校验
# ---------------------------------------------------------------------------


def test_pending_order_date_must_be_strictly_before_today():
    cfg = make_config()
    opens = {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0}
    bars = make_bars(opens)
    for bad_date in ("2025-02-03", "2025-02-04"):  # 同日 / 未来日都不合法
        state = make_state(
            cash=1000.0,
            lots={"518880": [lot("2024-01-02", 10000, 50000.0)]},
            months=12,
            pending=[rebalance_intent(bad_date, 12)],
        )
        with pytest.raises(ValueError, match="order_date|before|早于"):
            step_permanent_day(cfg, state, make_day("2025-02-03", bars))
    # 更早的日期合法（core 不掌握交易日历，无法校验是否“紧邻上一交易日”）。
    state = make_state(
        cash=1000.0,
        lots={"518880": [lot("2024-01-02", 10000, 50000.0)]},
        months=12,
        pending=[rebalance_intent("2025-02-02", 12)],
    )
    out = step_permanent_day(cfg, state, make_day("2025-02-03", bars))
    assert out.state.pending_orders == []
    assert out.orders[0]["order_date"] == "2025-02-02"
    assert out.orders[0]["exec_date"] == "2025-02-03"
    assert len(out.trades) == 4


@pytest.mark.parametrize(
    "pending",
    [
        [{"intent": "buy", "order_date": "2025-01-31"}],
        [{"order_date": "2025-01-31"}],
        [{"intent": "full_rebalance"}],
        [{"intent": "full_rebalance", "order_date": "not-a-date"}],
        [{"intent": "full_rebalance", "order_date": 20250131}],
        [{"intent": "full_rebalance", "order_date": None}],
        ["full_rebalance"],
        [None],
        "full_rebalance",
        [rebalance_intent("2025-01-31", 12), rebalance_intent("2025-01-31", 12)],
    ],
)
def test_invalid_pending_orders_raise_value_error_without_mutating_state(pending):
    cfg = make_config()
    state = make_state(
        cash=1000.0,
        lots={"518880": [lot("2024-01-02", 10000, 50000.0)]},
        months=12,
    )
    state.pending_orders = pending  # type: ignore[assignment]
    snapshot = copy.deepcopy(state)
    with pytest.raises(ValueError):
        step_permanent_day(cfg, state, make_day("2025-02-03", make_bars()))
    assert state == snapshot
    assert _same_state(state, snapshot)


# ---------------------------------------------------------------------------
# 输入校验（状态 / 行情 / 日期）
# ---------------------------------------------------------------------------


def _bad_state(case: str) -> PermanentState:
    state = make_state(
        cash=1000.0,
        lots={"518880": [lot("2024-01-02", 1000, 5000.0)]},
        months=0,
    )
    if case == "cash_negative":
        state.cash = -1.0
    elif case == "cash_nan":
        state.cash = float("nan")
    elif case == "cash_inf":
        state.cash = float("inf")
    elif case == "cash_str":
        state.cash = "1000"  # type: ignore[assignment]
    elif case == "months_negative":
        state.months_outside_band = -1
    elif case == "months_float":
        state.months_outside_band = 1.5  # type: ignore[assignment]
    elif case == "months_bool":
        state.months_outside_band = True
    elif case == "positions_not_mapping":
        state.positions = []  # type: ignore[assignment]
    elif case == "unknown_code":
        state.positions["999999"] = [lot("2024-01-02", 100, 100.0)]
    elif case == "lots_not_list":
        state.positions["510880"] = "oops"  # type: ignore[assignment]
    elif case == "lot_not_mapping":
        state.positions["510880"] = ["oops"]  # type: ignore[list-item]
    elif case == "lot_missing_cost":
        state.positions["510880"] = [{"buy_date": "2024-01-02", "shares": 100}]
    elif case == "lot_missing_buy_date":
        state.positions["510880"] = [{"shares": 100, "cost": 100.0}]
    elif case == "lot_bad_buy_date":
        state.positions["510880"] = [lot("not-a-date", 100, 100.0)]
    elif case == "lot_shares_not_lot":
        state.positions["510880"] = [lot("2024-01-02", 150, 150.0)]
    elif case == "lot_shares_zero":
        state.positions["510880"] = [lot("2024-01-02", 0, 0.0)]
    elif case == "lot_shares_negative":
        state.positions["510880"] = [lot("2024-01-02", -100, 100.0)]
    elif case == "lot_shares_float":
        state.positions["510880"] = [{"buy_date": "2024-01-02", "shares": 100.0, "cost": 100.0}]
    elif case == "lot_cost_negative":
        state.positions["510880"] = [lot("2024-01-02", 100, -1.0)]
    elif case == "lot_cost_nan":
        state.positions["510880"] = [lot("2024-01-02", 100, float("nan"))]
    elif case == "lot_cost_inf":
        state.positions["510880"] = [lot("2024-01-02", 100, float("inf"))]
    elif case == "pending_not_list":
        state.pending_orders = "full_rebalance"  # type: ignore[assignment]
    else:  # pragma: no cover
        raise AssertionError(case)
    return state


@pytest.mark.parametrize(
    "case",
    [
        "cash_negative",
        "cash_nan",
        "cash_inf",
        "cash_str",
        "months_negative",
        "months_float",
        "months_bool",
        "positions_not_mapping",
        "unknown_code",
        "lots_not_list",
        "lot_not_mapping",
        "lot_missing_cost",
        "lot_missing_buy_date",
        "lot_bad_buy_date",
        "lot_shares_not_lot",
        "lot_shares_zero",
        "lot_shares_negative",
        "lot_shares_float",
        "lot_cost_negative",
        "lot_cost_nan",
        "lot_cost_inf",
        "pending_not_list",
    ],
)
def test_invalid_state_rejected_with_value_error(case):
    state = _bad_state(case)
    snapshot = copy.deepcopy(state)
    with pytest.raises(ValueError):
        step_permanent_day(make_config(), state, make_day("2025-01-02", make_bars()))
    # 无论错误发生在哪个字段，输入状态都不能被部分修改（NaN 现金按同值处理）。
    assert _same_state(state, snapshot)


def _bad_bars(case: str):
    bars = make_bars()
    if case == "missing_code":
        bars.pop("518880")
    elif case == "bar_not_mapping":
        bars["510880"] = 5  # type: ignore[assignment]
    elif case == "open_missing":
        del bars["510880"]["open"]
    elif case == "open_none":
        bars["510880"]["open"] = None
    elif case == "open_nan":
        bars["510880"]["open"] = float("nan")
    elif case == "open_zero":
        bars["510880"]["open"] = 0.0
    elif case == "open_negative":
        bars["510880"]["open"] = -1.0
    elif case == "open_inf":
        bars["510880"]["open"] = float("inf")
    elif case == "close_missing":
        del bars["510880"]["close"]
    elif case == "close_nan":
        bars["510880"]["close"] = float("nan")
    elif case == "close_zero":
        bars["510880"]["close"] = 0.0
    elif case == "prev_missing":
        del bars["510880"]["prev_close"]
    elif case == "prev_nan":
        bars["510880"]["prev_close"] = float("nan")
    elif case == "prev_zero":
        bars["510880"]["prev_close"] = 0.0
    elif case == "volume_missing":
        del bars["510880"]["volume"]
    elif case == "volume_inf":
        bars["510880"]["volume"] = float("inf")
    elif case == "volume_str":
        bars["510880"]["volume"] = "abc"
    elif case == "tradestatus_missing":
        del bars["510880"]["tradestatus"]
    elif case == "tradestatus_two":
        bars["510880"]["tradestatus"] = 2
    elif case == "tradestatus_half":
        bars["510880"]["tradestatus"] = 0.5
    elif case == "tradestatus_nan":
        bars["510880"]["tradestatus"] = float("nan")
    elif case == "tradestatus_none":
        bars["510880"]["tradestatus"] = None
    elif case == "tradestatus_str":
        bars["510880"]["tradestatus"] = "yes"
    else:  # pragma: no cover
        raise AssertionError(case)
    return bars


@pytest.mark.parametrize(
    "case",
    [
        "missing_code",
        "bar_not_mapping",
        "open_missing",
        "open_none",
        "open_nan",
        "open_zero",
        "open_negative",
        "open_inf",
        "close_missing",
        "close_nan",
        "close_zero",
        "prev_missing",
        "prev_nan",
        "prev_zero",
        "volume_missing",
        "volume_inf",
        "volume_str",
        "tradestatus_missing",
        "tradestatus_two",
        "tradestatus_half",
        "tradestatus_nan",
        "tradestatus_none",
        "tradestatus_str",
    ],
)
def test_invalid_or_missing_bar_fields_hard_fail_even_on_non_trade_day(case):
    """非交易日也会校验四只 ETF 的全部行情；缺行/NaN 不得静默当 0/False。"""
    bars = _bad_bars(case)
    day = DayData(trade_date=pd.Timestamp("2025-01-02"), bars=bars)
    with pytest.raises(ValueError):
        step_permanent_day(make_config(), make_state(cash=1000.0), day)


def test_bars_not_mapping_and_missing_all_codes_rejected():
    day = DayData(trade_date=pd.Timestamp("2025-01-02"), bars=[])  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        step_permanent_day(make_config(), make_state(), day)
    day2 = DayData(trade_date=pd.Timestamp("2025-01-02"), bars={})
    with pytest.raises(ValueError):
        step_permanent_day(make_config(), make_state(), day2)


def test_nan_or_none_volume_is_valid_suspension_on_non_trade_day():
    for value in (float("nan"), None, 0.0):
        bars = make_bars()
        for code in ETF_CODES:
            bars[code]["volume"] = value
        out = step_permanent_day(
            make_config(), make_state(cash=500.0), make_day("2025-01-02", bars)
        )
        assert out.state.cash == pytest.approx(500.0)
        assert out.trades == [] and out.events == []
        assert_json_safe(out)


def test_invalid_trade_date_rejected():
    bad_dates = [
        pd.NaT,
        "not-a-date",
        pd.Timestamp("2025-01-02", tz="UTC"),
        None,
    ]
    for bad in bad_dates:
        day = DayData(trade_date=bad, bars=make_bars())  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            step_permanent_day(make_config(), make_state(), day)


def test_trade_timestamp_is_normalized_to_calendar_date_strings():
    cfg = make_config()
    state = make_state(cash=4750.0)
    day = make_day("2025-02-03 15:00:00", is_contribution_day=True)
    out = step_permanent_day(cfg, state, day)
    assert out.equity_row["date"] == "2025-02-03"
    assert out.cashflows[0]["date"] == "2025-02-03"
    assert all(t["date"] == "2025-02-03" for t in out.trades)
    assert all(item["buy_date"] == "2025-02-03" for items in out.state.positions.values() for item in items)


def test_config_and_state_wrong_types_rejected():
    day = make_day("2025-01-02")
    with pytest.raises(TypeError):
        step_permanent_day({"total_targets": TOTAL_TARGETS}, make_state(), day)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        step_permanent_day(make_config(), {"cash": 0.0}, day)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        step_permanent_day(make_config(), make_state(), {"trade_date": "2025-01-02"})  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 现金收益参数 / 固定本金 / 日期边界
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rate", [float("nan"), float("inf"), float("-inf"), -1.0, -1.5, "0.01", None]
)
def test_invalid_cash_yield_rate_rejected(rate):
    with pytest.raises(ValueError):
        step_permanent_day(
            make_config(), make_state(cash=1000.0), make_day("2025-01-02", cash_yield_rate=rate)
        )


def test_negative_cash_yield_rate_above_minus_one_is_allowed():
    out = step_permanent_day(
        make_config(), make_state(cash=1000.0), make_day("2025-01-02", cash_yield_rate=-0.1)
    )
    assert out.state.cash == pytest.approx(900.0)
    event = events_of(out, "cash_yield")[0]
    assert event["amount"] == pytest.approx(-100.0)
    assert event["cash_after"] == pytest.approx(900.0)


def test_cash_yield_event_absent_when_rate_zero_or_prior_cash_zero():
    out_zero_rate = step_permanent_day(
        make_config(), make_state(cash=1000.0), make_day("2025-01-02", cash_yield_rate=0.0)
    )
    assert events_of(out_zero_rate, "cash_yield") == []
    assert out_zero_rate.events == []
    assert out_zero_rate.state.cash == 1000.0

    # 日初现金为 0：计息金额 0，不产生 cash_yield 事件；当天贡献 4750 后才开始投入。
    out_zero_cash = step_permanent_day(
        make_config(), make_state(cash=0.0), make_day("2025-01-02", cash_yield_rate=0.01)
    )
    assert out_zero_cash.state.cash == 0.0
    assert out_zero_cash.events == []
    assert out_zero_cash.cashflows == []


def test_fixed_capital_branch_monthly_total_zero():
    """monthly_total=0：仅首日 initial_capital 入金并投入；后续贡献标记不记 0 元现金流、不投闲置现金。"""
    cfg = make_config(monthly_total=0.0, initial_capital=95000.0)
    prices = {"510880": 12.5, "510300": 7.5, "511010": 125.0, "518880": 125.0}
    state = make_state(cash=95000.0)
    out = step_permanent_day(
        cfg,
        state,
        make_day("2025-01-02", make_bars(prices), is_first_day=True, is_contribution_day=True),
    )
    assert out.cashflows == [{"date": "2025-01-02", "kind": "initial", "amount": 95000.0}]
    assert all(t["reason"] == "initial_buy" for t in out.trades)
    assert [(t["code"], t["shares"]) for t in out.trades] == [
        ("511010", 200),
        ("518880", 200),
        ("510880", 1000),
        ("510300", 900),
    ]

    # 后续月份的“贡献日”标记：monthly_core=0 → 不记现金流入、不触发投入（即使有闲置现金）。
    state2 = make_state(cash=50000.0)
    out2 = step_permanent_day(
        cfg, state2, make_day("2025-02-03", make_bars(prices), is_contribution_day=True)
    )
    assert out2.cashflows == []
    assert out2.trades == []
    assert out2.events == []
    assert out2.state.cash == 50000.0
    assert_json_safe(out2)


def test_position_keys_missing_from_input_state_are_emitted_as_empty_lists():
    state = PermanentState(
        cash=500.0,
        positions={"518880": [lot("2024-01-02", 100, 500.0)]},
        pending_orders=[],
        months_outside_band=0,
    )
    out = step_permanent_day(
        make_config(), state, make_day("2025-01-02", make_bars(1.0))
    )
    assert list(out.state.positions) == list(ETF_CODES)
    assert out.state.positions["518880"] == [lot("2024-01-02", 100, 500.0)]
    assert out.state.positions["510880"] == []
    assert out.state.positions["510300"] == []
    assert out.state.positions["511010"] == []
    assert out.state.cash == 500.0
    assert out.state.pending_orders == []


# ---------------------------------------------------------------------------
# 纯函数 / 确定性 / JSON 序列化
# ---------------------------------------------------------------------------


def test_step_is_pure_deterministic_and_outputs_json_native_types():
    cfg = make_config()
    state = make_state(
        cash=1000.0,
        lots={"518880": [lot("2024-01-02", 10000, 50000.0)]},
        months=11,
    )
    snapshot = copy.deepcopy(state)
    bars = make_bars(
        {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0},
        closes={"510880": 2.1, "510300": 3.1, "511010": 100.0, "518880": 10.5},
    )
    day = make_day(
        "2025-01-31",
        bars,
        is_contribution_day=True,
        is_month_end=True,
        cash_yield_rate=0.0005,
    )
    out1 = step_permanent_day(cfg, state, day)
    out2 = step_permanent_day(cfg, copy.deepcopy(state), day)

    assert state == snapshot  # 输入未被修改
    assert out1.state == out2.state
    assert out1.trades == out2.trades
    assert out1.orders == out2.orders
    assert out1.events == out2.events
    assert out1.cashflows == out2.cashflows
    assert out1.equity_row == out2.equity_row
    assert out1.state is not state
    assert out1.state.positions["518880"][0] is not state.positions["518880"][0]
    assert out1.state.pending_orders is not state.pending_orders

    # 忙碌日：计息 + 贡献（现金仍低于目标，不买不卖）→ 月末越界 11→12 → 触发 pending。
    assert types_of(out1) == [
        "cash_yield",
        "contribution",
        "month_end_check",
        "boundary_breach",  # stock 0% < 15%
        "boundary_breach",  # bond 0% < 15%
        "boundary_breach",  # gold ~94.8% > 35%
        "boundary_breach",  # cash ~5.2% < 15%
        "rebalance_triggered",
    ]
    assert out1.cashflows == [{"date": "2025-01-31", "kind": "contribution", "amount": 4750.0}]
    assert out1.state.cash == pytest.approx((1000.0 * 1.0005) + 4750.0)
    assert out1.state.months_outside_band == 12
    assert len(out1.state.pending_orders) == 1
    assert out1.trades == [] and out1.orders == []
    assert_json_safe(out1)

    # native 类型检查（JSON 编码后类型仍应保持）。
    assert isinstance(out1.state.cash, float)
    assert isinstance(out1.state.months_outside_band, int)
    assert isinstance(out1.cashflows[0]["date"], str)
    assert isinstance(out1.cashflows[0]["kind"], str)
    assert isinstance(out1.cashflows[0]["amount"], float)
    assert isinstance(out1.equity_row["date"], str)
    assert all(isinstance(out1.equity_row[c], float) for c in EQUITY_COLUMNS if c != "date")

    # 修改输出状态不影响输入。
    out1.state.positions["518880"][0]["shares"] = 1
    out1.state.pending_orders.clear()
    assert state == snapshot
    assert out2.state.months_outside_band == 12


def test_busy_trade_day_rows_and_events_are_strict_json():
    """一次完整再平衡 + 同日贡献：逐行检查列顺序、native 类型、严格 JSON。"""
    cfg = make_config()
    state = make_state(
        cash=1000.0,
        lots={"518880": [lot("2024-01-02", 10000, 50000.0)]},
        months=12,
        pending=[rebalance_intent("2025-01-31", 12)],
    )
    opens = {"510880": 2.0, "510300": 3.0, "511010": 100.0, "518880": 10.0}
    out = step_permanent_day(
        cfg,
        state,
        make_day("2025-02-03", make_bars(opens), is_contribution_day=True),
    )
    for t in out.trades:
        assert list(t) == list(TRADE_COLUMNS)
        assert isinstance(t["shares"], int) and not isinstance(t["shares"], bool)
        assert isinstance(t["price"], float) and isinstance(t["cost"], float)
        assert isinstance(t["date"], str)
    for o in out.orders:
        assert list(o) == list(ORDER_COLUMNS)
        assert isinstance(o["shares"], int)
        assert o["status"] in ("filled", "expired")
        assert isinstance(o["order_date"], str) and isinstance(o["exec_date"], str)
    for cf in out.cashflows:
        assert list(cf) == list(CASHFLOW_COLUMNS)
    assert list(out.equity_row) == list(EQUITY_COLUMNS)
    text = json.dumps(
        {
            "state": {
                "cash": out.state.cash,
                "positions": out.state.positions,
                "pending_orders": out.state.pending_orders,
                "months_outside_band": out.state.months_outside_band,
            },
            "trades": out.trades,
            "orders": out.orders,
            "events": out.events,
            "cashflows": out.cashflows,
            "equity_row": out.equity_row,
        },
        allow_nan=False,
        sort_keys=True,
    )
    assert "NaN" not in text and "Infinity" not in text
    assert_json_safe(out)


# ---------------------------------------------------------------------------
# 65 个交易日跨 13 个月完整流程（0 依赖真实数据）
# ---------------------------------------------------------------------------


def _build_13_months() -> list[tuple[pd.Timestamp, bool, bool, int]]:
    """返回 (date, is_contribution_day, is_month_end, month_index)：13 个月 × 5 个交易日 = 65 日。"""
    days: list[tuple[pd.Timestamp, bool, bool, int]] = []
    base = pd.Timestamp("2024-01-01")
    for month in range(13):
        month_start = base + pd.DateOffset(months=month)
        weekdays = list(pd.bdate_range(month_start, periods=5))
        for i, ts in enumerate(weekdays):
            days.append((ts, i == 0, i == 4, month))
    assert len(days) == 65
    return days


def test_65_trading_day_run_twelve_month_breach_then_rebalance_and_recover():
    """完整规则链：股票上涨 + 月供 → 连续 12 个月末越界（>35%）→ 第 13 月开盘调回目标 → 月末回到边界内。"""
    cfg = make_config()
    days = _build_13_months()
    assert days[0][0] == pd.Timestamp("2024-01-01")
    assert days[60][0] == pd.Timestamp("2025-01-01")  # 第 13 个月首个交易日
    assert days[-1][0] == pd.Timestamp("2025-01-07")
    assert days[59][2] is True  # 第 12 个月末
    assert days[60][1] is True and days[60][2] is False  # 第 13 月首个交易日
    assert days[64][2] is True  # 最后一个交易日 = 月末

    state = make_state(
        cash=10000.0,
        lots={
            "510880": [lot("2023-12-01", 20000, 40000.0)],
            "510300": [lot("2023-12-01", 10000, 30000.0)],
            "511010": [lot("2023-12-01", 1000, 100000.0)],
            "518880": [lot("2023-12-01", 1000, 10000.0)],
        },
        months=0,
    )
    all_outputs = []
    count_by_day: list[int] = []
    pending_by_day: list[int] = []
    triggered_days: list[str] = []
    contribution_days: list[str] = []
    trade_days: list[str] = []

    for idx, (ts, is_contribution, is_month_end, month) in enumerate(days):
        iso = ts.strftime("%Y-%m-%d")
        factor = 1.05 ** month
        opens = {
            "510880": round(2.0 * factor, 6),
            "510300": round(3.0 * factor, 6),
            "511010": 100.0,
            "518880": 10.0,
        }
        bars = make_bars(opens)
        day = make_day(
            iso,
            bars,
            is_contribution_day=is_contribution,
            is_month_end=is_month_end,
            cash_yield_rate=0.0001,
        )
        before = copy.deepcopy(state)
        out = step_permanent_day(cfg, state, day)
        assert state == before  # 纯函数

        # ---- 通用不变量 ----
        assert out.state.cash >= 0.0
        assert json.dumps(
            {
                "state": {
                    "cash": out.state.cash,
                    "positions": out.state.positions,
                    "pending_orders": out.state.pending_orders,
                    "months_outside_band": out.state.months_outside_band,
                },
                "trades": out.trades,
                "orders": out.orders,
                "events": out.events,
                "cashflows": out.cashflows,
                "equity_row": out.equity_row,
            },
            allow_nan=False,
        )
        row = out.equity_row
        assert list(row) == list(EQUITY_COLUMNS)
        assert row["date"] == iso
        for code in ETF_CODES:
            shares = held(out.state, code)
            assert shares % LOT_SIZE == 0
            for item in out.state.positions[code]:
                assert item["shares"] > 0 and item["shares"] % LOT_SIZE == 0
                assert item["cost"] >= 0.0
            assert len(out.state.positions[code]) <= idx + 1
        stock_value = sum(held(out.state, c) * opens[c] for c in ("510880", "510300"))
        bond_value = held(out.state, "511010") * 100.0
        gold_value = held(out.state, "518880") * 10.0
        assert row["cash"] == pytest.approx(out.state.cash)
        assert row["stock_value"] == pytest.approx(stock_value)
        assert row["bond_value"] == pytest.approx(bond_value)
        assert row["gold_value"] == pytest.approx(gold_value)
        assert row["equity"] == pytest.approx(out.state.cash + stock_value + bond_value + gold_value)
        if row["equity"] > 0:
            assert (
                row["stock_weight"]
                + row["bond_weight"]
                + row["gold_weight"]
                + row["cash_weight"]
            ) == pytest.approx(1.0, abs=1e-12)
        for t in out.trades:
            assert t["shares"] > 0 and t["shares"] % LOT_SIZE == 0
            assert t["cost"] == pytest.approx(fee(t["side"], t["price"], t["shares"]))
            assert t["date"] == iso
        for o in out.orders:
            assert o["exec_date"] == iso
            assert o["order_date"] < iso
            assert o["status"] in ("filled", "expired")
        for b in events_of(out, "boundary_breach"):
            assert b["date"] == iso
        if out.trades:
            trade_days.append(iso)
        if out.cashflows:
            assert is_contribution
            contribution_days.append(iso)
            assert out.cashflows == [{"date": iso, "kind": "contribution", "amount": 4750.0}]
            assert events_of(out, "contribution")[0]["amount"] == 4750.0
        else:
            assert not is_contribution
        assert out.state.months_outside_band >= 0
        count_by_day.append(out.state.months_outside_band)
        pending_by_day.append(len(out.state.pending_orders))
        if events_of(out, "rebalance_triggered"):
            triggered_days.append(iso)
        all_outputs.append(out)
        state = out.state

    # ---- 13 个贡献日（每月第一个交易日）；前 12 个月无越界卖出，只有再平衡日有成交 ----
    assert contribution_days == [days[i][0].strftime("%Y-%m-%d") for i in range(0, 65, 5)]
    assert len(contribution_days) == 13
    assert sum(cf["amount"] for out in all_outputs for cf in out.cashflows) == pytest.approx(13 * 4750.0)
    assert trade_days == [days[60][0].strftime("%Y-%m-%d")]  # 仅第 61 个交易日（第 13 月首日）
    for idx in range(60):
        assert all_outputs[idx].trades == []
        assert all_outputs[idx].orders == []
        assert len(all_outputs[idx].state.pending_orders) == (1 if idx == 59 else 0)

    # ---- 月末计数：第 m 个月末 = m，期间保持；第 12 个月末触发；第 13 月执行后回到边界内清零 ----
    for idx in range(60):
        month = idx // 5
        pos_in_month = idx % 5
        expected = month + 1 if pos_in_month == 4 else month
        assert count_by_day[idx] == expected, (idx, expected, count_by_day[idx])
    assert count_by_day[59] == 12
    assert pending_by_day[59] == 1
    assert count_by_day[60] == 12 and pending_by_day[60] == 0  # 开盘执行不重置计数
    assert all(count_by_day[i] == 12 for i in range(60, 64))
    assert count_by_day[64] == 0  # 第 13 月末回到边界内 → 清零
    assert pending_by_day[64] == 0
    assert triggered_days == [days[59][0].strftime("%Y-%m-%d")]

    # 月末检查事件：每个执行过的月末都有；第 1~12 月 outside=True 且有 breach；第 13 月 outside=False。
    month_end_indices = [i for i in range(65) if i % 5 == 4]
    assert len(month_end_indices) == 13
    for idx in month_end_indices:
        checks = events_of(all_outputs[idx], "month_end_check")
        assert len(checks) == 1 and checks[0]["date"] == days[idx][0].strftime("%Y-%m-%d")
        assert checks[0]["outside_band"] is (idx < 60)
        if idx < 60:
            assert events_of(all_outputs[idx], "boundary_breach")
        else:
            assert events_of(all_outputs[idx], "boundary_breach") == []
            assert checks[0]["months_outside_band"] == 0
            assert events_of(all_outputs[idx], "rebalance_triggered") == []

    # ---- 第 12 月末 pending intent：order_date=月末，无股数/价格 ----
    intent = all_outputs[59].state.pending_orders[0]
    assert intent["order_date"] == days[59][0].strftime("%Y-%m-%d")
    assert intent["intent"] == "full_rebalance"
    assert intent["months_outside_band"] == 12
    assert "shares" not in intent
    assert "price" not in intent

    # ---- 第 61 日（第 13 月首日）：开盘先按 E_open 完整再平衡（卖股票/债 → 买金），再记 4750 并按新权益买低配 ----
    exec_idx = 60
    exec_date = days[exec_idx][0].strftime("%Y-%m-%d")
    month12_factor = 1.05 ** 12
    opens12 = {
        "510880": round(2.0 * month12_factor, 6),
        "510300": round(3.0 * month12_factor, 6),
        "511010": 100.0,
        "518880": 10.0,
    }
    cash_before_rebal = all_outputs[59].state.cash * 1.0001  # 日初计息 0.01%
    equity_open = (
        cash_before_rebal
        + 20000 * opens12["510880"]
        + 10000 * opens12["510300"]
        + 1000 * 100.0
        + 1000 * 10.0
    )
    targets = target_shares(cfg, equity_open, opens12)
    exec_out = all_outputs[exec_idx]
    exec_trades = exec_out.trades
    # 先卖（510880, 510300, 511010 固定顺序），后买（仅黄金缺口），再贡献买入。
    assert [(t["code"], t["side"], t["shares"]) for t in exec_trades[:4]] == [
        ("510880", "sell", 20000 - targets["510880"]),
        ("510300", "sell", 10000 - targets["510300"]),
        ("511010", "sell", 1000 - targets["511010"]),
        ("518880", "buy", targets["518880"] - 1000),
    ]
    assert targets == {"510880": 11000, "510300": 4400, "511010": 700, "518880": 7900}
    assert all(t["price"] == pytest.approx(opens12[t["code"]]) for t in exec_trades[:4])
    assert [t["reason"] for t in exec_trades[:4]] == [
        "rebalance_sell",
        "rebalance_sell",
        "rebalance_sell",
        "rebalance_buy",
    ]
    # 再平衡订单以第 12 月末为 order_date、第 61 日为 exec_date。
    rebalance_orders = [o for o in exec_out.orders if o["exec_date"] == exec_date]
    assert [(o["code"], o["side"], o["status"]) for o in rebalance_orders] == [
        ("510880", "sell", "filled"),
        ("510300", "sell", "filled"),
        ("511010", "sell", "filled"),
        ("518880", "buy", "filled"),
    ]
    assert all(o["order_date"] == days[59][0].strftime("%Y-%m-%d") for o in rebalance_orders)
    # 再平衡后 + 贡献 4750 → 再按新 E 的缺口买入低配（贡献腿不是 pending 订单）。
    assert exec_out.cashflows == [{"date": exec_date, "kind": "contribution", "amount": 4750.0}]
    assert any(t["reason"] == "contribution_buy" for t in exec_trades[4:])
    assert all(t["reason"] == "contribution_buy" for t in exec_trades[4:])
    assert exec_out.state.pending_orders == []
    # 收盘（=开盘价）宽类权重全部回到 15%–35% 内。
    row = exec_out.equity_row
    for cls in BROAD_CLASSES:
        assert 0.15 <= row[f"{cls}_weight"] <= 0.35
    # 第 13 月末复核：仍在边界内 → 计数 0、不触发。
    final = all_outputs[64]
    final_check = events_of(final, "month_end_check")[0]
    assert final_check["outside_band"] is False
    assert final.state.months_outside_band == 0
    assert final.state.pending_orders == []
    assert all(0.15 <= final.equity_row[f"{cls}_weight"] <= 0.35 for cls in BROAD_CLASSES)
    # 第 61 日之后仍有贡献日（第 13 月首日已包含）并继续计息：最终现金 > 0 且权益 = 现金 + 市值。
    assert final.equity_row["equity"] > 0
    assert_json_safe(final)


# === END ===
