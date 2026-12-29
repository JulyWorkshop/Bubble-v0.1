"""Stage 4 安全表达式/指标引擎（bubble.stage4.expr）离线单元测试。

覆盖（task-1-brief.md / 设计 §7）：
  - 精确公共接口与 dataclass 字段/不可变/关键字参数；
  - AST 白名单、链式比较、比较/布尔括号规则、常量布尔、权限（entry/stop_loss/price）；
  - 全部 v1 函数与手工计算值、预热/lookback、shift、count、abs/min/max；
  - 原始缺失硬失败 vs 有效算术非有限的中性值/nonfinite 掩码；
  - 纯函数不修改入参、标量/Series/长度推断、无未来函数、数千行性能；
  - 错误消息包含 path、表达式、位置与出错字段；不使用 eval/exec。

所有期望值均为手工计算或由明确的分数/公式给出；不联网、不读真实数据。
"""

from __future__ import annotations

import builtins
import dataclasses
import inspect
import math
import time

import numpy as np
import pandas as pd
import pytest

from bubble.stage4.expr import (
    Evaluation,
    ParsedExpression,
    parse_entry_condition,
    parse_price,
    parse_stop_loss,
)

ENTRY_COLUMNS = (
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
    "prev_close",
    "market_close",
    "up_count",
    "limit_down_count",
)
STOP_COLUMNS = ENTRY_COLUMNS + ("entry_price", "holding_days")
PRICE_COLUMNS = ("entry_price", "open", "prev_close")
FUNCTIONS = (
    "ma",
    "ema",
    "rsi",
    "atr",
    "std",
    "highest",
    "lowest",
    "shift",
    "count",
    "abs",
    "min",
    "max",
)


# --------------------------------------------------------------------------- helpers


def _columns(n: int = 8) -> dict[str, np.ndarray]:
    """构造一组默认有限、OHLC 自洽的列；prev_close 首行按设计为 NaN。"""
    idx = np.arange(n, dtype=np.float64)
    close = 10.0 + idx
    open_ = close - 0.5
    high = close + 1.0
    low = close - 1.0
    prev_close = np.empty(n, dtype=np.float64)
    if n:
        prev_close[0] = np.nan
        prev_close[1:] = close[:-1]
    return {
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": 1000.0 + idx,
        "amount": 10_000.0 + idx * 100.0,
        "prev_close": prev_close,
        "market_close": 3000.0 + idx,
        "up_count": 2000.0 + idx,
        "limit_down_count": 5.0 + idx * 0.0,
        "entry_price": np.full(n, 9.5, dtype=np.float64),
        "holding_days": idx.copy(),
    }


def _assert_indicator(
    expr: str,
    expected: list[float] | np.ndarray,
    columns: dict[str, object],
    *,
    tol: float = 1e-9,
) -> tuple[ParsedExpression, Evaluation]:
    """用 open 列承载期望值，逐行钉住指标数值、预热边界与 nonfinite 掩码。

    expected 在首个有效行之前必须为 NaN，之后为手工计算的有限值；
    外层表达式 lookback 只由被测算的指标决定（open 贡献 0），因此
    ``abs((expr) - open) <= tol`` 在且仅在 ready 行为 True，即为数值吻合。
    """
    expected_arr = np.asarray(expected, dtype=np.float64)
    n = expected_arr.shape[0]
    finite = np.flatnonzero(np.isfinite(expected_arr))
    assert finite.size > 0, "测试期望值至少应有一个有限值"
    first_ready = int(finite[0])
    assert np.array_equal(finite, np.arange(first_ready, n)), (
        "测试期望值应为 NaN 前缀 + 之后全部有限"
    )
    assert np.isnan(expected_arr[:first_ready]).all(), "测试期望值 NaN 前缀应与 warmup 一致"
    cols = dict(columns)
    cols["open"] = expected_arr
    # 条件表达式顶层必须为 bool；用恒真比较包一层以读取指标表达式的元数据
    # （lookback 与 required_columns 均不因常量阈值改变）。
    inner = parse_entry_condition(f"({expr}) >= 0")
    parsed = parse_entry_condition(f"abs(({expr}) - open) <= {tol!r}")
    ev = parsed.evaluate(cols)
    ready = np.arange(n) >= first_ready
    assert parsed.lookback == inner.lookback == first_ready
    assert ev.ready.dtype == np.bool_ and ev.nonfinite.dtype == np.bool_
    assert ev.values.dtype == np.bool_
    assert np.array_equal(ev.ready, ready)
    assert not ev.nonfinite.any()
    assert np.array_equal(ev.values, ready)
    return inner, ev


# --------------------------------------------------------------------------- public API


def test_public_api_signatures_and_dataclass_fields() -> None:
    assert tuple(f.name for f in dataclasses.fields(Evaluation)) == (
        "values",
        "nonfinite",
        "ready",
    )
    assert tuple(f.name for f in dataclasses.fields(ParsedExpression)) == (
        "source",
        "kind",
        "lookback",
        "required_columns",
    )
    for fn in (parse_entry_condition, parse_stop_loss, parse_price):
        sig = inspect.signature(fn)
        assert list(sig.parameters) == ["expr", "path"]
        assert sig.parameters["path"].kind is inspect.Parameter.KEYWORD_ONLY
        assert sig.parameters["path"].default == "expression"
    ev_sig = inspect.signature(ParsedExpression.evaluate)
    assert list(ev_sig.parameters) == ["self", "columns", "length"]
    assert ev_sig.parameters["length"].kind is inspect.Parameter.KEYWORD_ONLY
    assert ev_sig.parameters["length"].default is None


def test_parse_functions_return_expected_kind_and_metadata() -> None:
    entry = parse_entry_condition("(close > open) & (volume > 0)", path="buy_condition[0]")
    assert isinstance(entry, ParsedExpression)
    assert entry.source == "(close > open) & (volume > 0)"
    assert entry.kind == "condition"
    assert entry.lookback == 0
    assert entry.required_columns == ("close", "open", "volume")

    stop = parse_stop_loss("close < entry_price * 0.95", path="stop_loss[0]")
    assert stop.kind == "condition"
    assert stop.required_columns == ("close", "entry_price")
    assert stop.lookback == 0

    price = parse_price("entry_price * 1.10", path="take_profit.price")
    assert price.kind == "price"
    assert price.required_columns == ("entry_price",)
    assert price.lookback == 0


def test_parsed_and_evaluation_are_frozen() -> None:
    parsed = parse_entry_condition("close > open")
    ev = parsed.evaluate(_columns(3))
    with pytest.raises(dataclasses.FrozenInstanceError):
        parsed.source = "open > close"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        ev.values = np.zeros(3, dtype=bool)  # type: ignore[misc]
    assert isinstance(ev, Evaluation)


def test_default_path_is_expression_in_parse_errors() -> None:
    with pytest.raises(ValueError) as ei:
        parse_entry_condition("missing_col > 0")
    msg = str(ei.value)
    assert "expression" in msg
    assert "missing_col > 0" in msg
    assert "missing_col" in msg


@pytest.mark.parametrize(
    "expr", ["close", "1", "close + 1", "ma(close, 3)", "count(close > open)", "abs(close - open)"]
)
def test_condition_top_level_must_be_boolean(expr: str) -> None:
    with pytest.raises(ValueError) as ei:
        parse_entry_condition(expr, path="buy_condition[0]")
    msg = str(ei.value)
    assert "buy_condition[0]" in msg and expr in msg
    assert "布尔" in msg and "数值" in msg


# --------------------------------------------------------------------------- constants & length


def test_constant_true_condition_broadcasts_with_length() -> None:
    parsed = parse_entry_condition("1 == 1")
    assert parsed.lookback == 0
    assert parsed.required_columns == ()
    ev = parsed.evaluate({}, length=4)
    assert ev.values.dtype == np.bool_
    assert np.array_equal(ev.values, np.ones(4, dtype=bool))
    assert np.array_equal(ev.ready, np.ones(4, dtype=bool))
    assert not ev.nonfinite.any()
    assert ev.values.shape == (4,)


def test_boolean_literals_are_allowed_as_constant_conditions() -> None:
    for expr, expected in (("True", [True, True, True]), ("False", [False, False, False])):
        parsed = parse_entry_condition(expr)
        assert parsed.kind == "condition"
        assert parsed.lookback == 0
        assert parsed.required_columns == ()
        ev = parsed.evaluate({}, length=3)
        assert ev.values.tolist() == expected
        assert ev.ready.tolist() == [True, True, True]
        assert ev.nonfinite.tolist() == [False, False, False]
    # 常量布尔可参与 & | ~
    ev = parse_entry_condition("~(True | False)").evaluate({}, length=2)
    assert ev.values.tolist() == [False, False]
    ev = parse_entry_condition("True & (1 == 1)").evaluate({}, length=2)
    assert ev.values.tolist() == [True, True]


def test_constant_condition_requires_length_when_nothing_array_valued() -> None:
    parsed = parse_entry_condition("1 == 1", path="open_condition[0]")
    with pytest.raises(ValueError) as ei:
        parsed.evaluate({})
    msg = str(ei.value)
    assert "open_condition[0]" in msg
    assert "1 == 1" in msg
    assert "length" in msg

    scalar = parse_entry_condition("close > open")
    with pytest.raises(ValueError) as ei:
        scalar.evaluate({"close": 2.0, "open": 1.0})
    assert "length" in str(ei.value)


def test_constant_condition_infers_length_from_unreferenced_array() -> None:
    # 模拟下游把整帧列传给常量条件：未引用任何列，但仍可从列数组推断行数。
    parsed = parse_entry_condition("1 == 1")
    ev = parsed.evaluate({"close": np.arange(5.0)}, length=None)
    assert ev.values.tolist() == [True] * 5
    assert ev.ready.tolist() == [True] * 5

    # 显式 length 优先于未引用数组长度
    ev = parse_entry_condition("1 == 2").evaluate({"close": np.arange(5.0)}, length=3)
    assert ev.values.tolist() == [False] * 3


def test_zero_length_evaluation_is_allowed() -> None:
    ev = parse_entry_condition("1 == 1").evaluate({}, length=0)
    assert ev.values.shape == (0,)
    assert ev.values.dtype == np.bool_
    assert ev.ready.dtype == np.bool_ and ev.nonfinite.dtype == np.bool_
    assert ev.values.size == ev.ready.size == ev.nonfinite.size == 0

    ev = parse_entry_condition("close > open").evaluate(
        {"close": np.empty(0), "open": np.empty(0)}
    )
    assert ev.values.shape == (0,)
    ev = parse_price("open").evaluate({"open": np.empty(0)})
    assert ev.values.dtype == np.float64 and ev.values.shape == (0,)
    assert ev.ready.shape == (0,)


@pytest.mark.parametrize("bad_length", [-1, 1.5, True, False, "3", np.array([3])])
def test_invalid_length_is_rejected(bad_length: object) -> None:
    parsed = parse_entry_condition("1 == 1", path="open_condition[0]")
    with pytest.raises(ValueError) as ei:
        parsed.evaluate({}, length=bad_length)  # type: ignore[arg-type]
    msg = str(ei.value)
    assert "open_condition[0]" in msg
    assert "1 == 1" in msg
    assert "length" in msg


def test_numpy_integer_length_is_accepted() -> None:
    ev = parse_entry_condition("1 == 1").evaluate({}, length=np.int64(3))
    assert ev.values.tolist() == [True, True, True]


# --------------------------------------------------------------------------- comparisons / booleans


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        ("close < open", [True, False, False, False]),
        ("close <= open", [True, True, False, False]),
        ("close > open", [False, False, True, True]),
        ("close >= open", [False, True, True, True]),
        ("close == open", [False, True, False, False]),
        ("close != open", [True, False, True, True]),
    ],
)
def test_comparison_operators(expr: str, expected: list[bool]) -> None:
    cols = {"close": np.array([1.0, 2.0, 3.0, 4.0]), "open": np.array([2.0] * 4)}
    parsed = parse_entry_condition(expr)
    assert parsed.required_columns == ("close", "open")
    ev = parsed.evaluate(cols)
    assert ev.values.tolist() == expected
    assert ev.ready.tolist() == [True, True, True, True]
    assert not ev.nonfinite.any()


def test_numeric_arithmetic_precedence_unary_and_division() -> None:
    close = np.array([10.0, 3.0, 30.0])
    open_ = np.array([4.0, 5.0, 6.0])
    low = np.array([20.0, 20.0, 20.0])
    cols = {"close": close, "open": open_, "low": low}

    # * 先于 +：close + open * 2 在首行 18 < 20；若左结合则 (10+4)*2=28 会误判 True
    ev = parse_entry_condition("close + open * 2 > low").evaluate(cols)
    # row0: 10+4*2=18 < 20 F（若左结合 (10+4)*2=28 会误判 True）；row1: 3+10=13 F；row2: 30+12=42 T
    assert ev.values.tolist() == [False, False, True]
    assert not ev.nonfinite.any()

    # 一元负号/正号
    ev = parse_entry_condition("-close < -open").evaluate(cols)
    assert ev.values.tolist() == [True, False, True]
    ev = parse_entry_condition("+close > open + 5").evaluate(cols)
    assert ev.values.tolist() == [True, False, True]

    # 除法：10/4=2.5, 3/5=0.6, 30/6=5
    ev = parse_entry_condition("close / open >= 2.5").evaluate(cols)
    assert ev.values.tolist() == [True, False, True]
    # 括号改变结合顺序：(close + open) / 2 > 8 -> 7, 4, 18
    ev = parse_entry_condition("(close + open) / 2 > 8").evaluate(cols)
    assert ev.values.tolist() == [False, False, True]
    assert not ev.nonfinite.any()


def test_boolean_precedence_and_invert() -> None:
    cols = {
        "close": np.array([10.0, 9.0, 11.0, 8.0]),
        "open": np.array([9.0, 10.0, 10.0, 9.0]),
        "volume": np.array([1.0, 0.0, 1.0, 1.0]),
        "low": np.array([10.0, 8.0, 8.0, 9.0]),
    }
    # a=(close>open)=[T,F,T,F]; b=(volume>0)=[T,F,T,T]; c=(close<low)=[F,F,F,T]
    cases = {
        "(close > open) & (volume > 0) | (close < low)": [True, False, True, True],
        "((close > open) & (volume > 0)) | (close < low)": [True, False, True, True],
        "(close > open) & ((volume > 0) | (close < low))": [True, False, True, False],
        "~((close > open) & (volume > 0))": [False, True, False, True],
        "~(close > open) | (volume > 0)": [True, True, True, True],
        "~(close > open) & (volume > 0)": [False, False, False, True],
        "(close > open) & ~(volume > 0)": [False, False, False, False],
        "(1 == 1) & (close > open)": [True, False, True, False],
        "(1 == 2) | (close > open)": [True, False, True, False],
        "True & (close > open)": [True, False, True, False],
    }
    for expr, expected in cases.items():
        ev = parse_entry_condition(expr).evaluate(cols)
        assert ev.values.tolist() == expected, expr
        assert ev.ready.tolist() == [True] * 4, expr
        assert not ev.nonfinite.any(), expr
        assert ev.values.dtype == np.bool_


def test_count_and_boolean_literals() -> None:
    cols = {
        "close": np.array([10.0, 9.0, 11.0, 8.0]),
        "open": np.array([9.0, 10.0, 10.0, 9.0]),
        "volume": np.array([1.0, 0.0, 1.0, 1.0]),
    }
    # (close>open)=[T,F,T,F], (volume>0)=[T,F,T,T]
    ev = parse_entry_condition("count(close > open, volume > 0) == 2").evaluate(cols)
    assert ev.values.tolist() == [True, False, True, False]
    ev = parse_entry_condition("count(close > open, volume > 0, 1 == 1) >= 2").evaluate(cols)
    assert ev.values.tolist() == [True, False, True, True]
    ev = parse_entry_condition("count(close > open) == 1").evaluate(cols)
    assert ev.values.tolist() == [True, False, True, False]
    ev = parse_entry_condition("count(1 == 1, True, False) == 2").evaluate(cols)
    assert ev.values.tolist() == [True, True, True, True]
    ev = parse_entry_condition("count(close > open, True) <= 1").evaluate(cols)
    assert ev.values.tolist() == [False, True, False, True]
    assert not ev.nonfinite.any()

    # count 的预热 = 各条件最大预热；ma(close,2) 预热 1 行。
    parsed = parse_entry_condition("count(close > open, ma(close, 2) > 0) >= 1")
    assert parsed.lookback == 1
    assert parsed.required_columns == ("close", "open")
    ev = parsed.evaluate(_columns(4))
    assert ev.ready.tolist() == [False, True, True, True]
    assert ev.values.tolist() == [False, True, True, True]


@pytest.mark.parametrize(
    ("parser", "expr", "expected"),
    [
        (parse_entry_condition, "(close > open) & (close > ma(close, 2))", ("close", "open")),
        (parse_entry_condition, "close > open", ("close", "open")),
        (parse_entry_condition, "atr(3) > 0", ("high", "low", "prev_close")),
        (parse_entry_condition, "rsi(close, 2) > 50", ("close",)),
        (parse_entry_condition, "1 == 1", ()),
        (parse_entry_condition, "count(close > open, close > prev_close) >= 1", ("close", "open", "prev_close")),
        (parse_stop_loss, "(holding_days >= 3) & (close < entry_price)", ("close", "entry_price", "holding_days")),
        (parse_stop_loss, "close < entry_price * 0.95", ("close", "entry_price")),
        (parse_price, "(entry_price + open) * 2 - prev_close / 4", ("entry_price", "open", "prev_close")),
        (parse_price, "open * 1.01", ("open",)),
    ],
)
def test_required_columns_are_sorted_unique(
    parser: object, expr: str, expected: tuple[str, ...]
) -> None:
    parsed = parser(expr)  # type: ignore[operator]
    assert parsed.required_columns == expected
    assert isinstance(parsed.required_columns, tuple)


# --------------------------------------------------------------------------- nonfinite & raw missing


def test_division_by_zero_marks_nonfinite_and_neutral_false() -> None:
    cols = {
        "close": np.array([10.0, 20.0, 30.0, 40.0]),
        "high": np.array([11.0, 20.0, 31.0, 41.0]),
        "low": np.array([9.0, 20.0, 30.0, 39.0]),  # high-low = [2, 0, 1, 2]
    }
    parsed = parse_entry_condition("close / (high - low) > 1")
    assert parsed.lookback == 0
    ev = parsed.evaluate(cols)
    assert ev.values.tolist() == [True, False, True, True]
    assert ev.nonfinite.tolist() == [False, True, False, False]
    assert ev.ready.tolist() == [True, True, True, True]

    # 0/0 -> NaN；不得抛错，整行 nonfinite 且条件为 False
    ev = parse_entry_condition("(close - close) / (close - close) > 0").evaluate(cols)
    assert ev.values.tolist() == [False, False, False, False]
    assert ev.nonfinite.tolist() == [True, True, True, True]

    # 常量算术非有限
    ev = parse_entry_condition("(0 / 0) >= 0").evaluate({}, length=2)
    assert ev.values.tolist() == [False, False]
    assert ev.nonfinite.tolist() == [True, True]
    assert ev.ready.tolist() == [True, True]


def test_nonfinite_is_sticky_through_boolean_ops_and_count() -> None:
    cols = {"close": np.array([10.0, 9.0]), "open": np.array([9.0, 10.0])}
    # 第二行 close>open 为 False，但任一侧出现 1/0 的 Inf，整行规则不触发。
    for expr in (
        "(1 / 0 > 0) | (close > open)",
        "(close > open) | (1 / 0 > 0)",
        "count(close > open, 1 / 0 > 0) >= 1",
        "~((1 / 0 > 0) | (close > open))",
        "(1 / 0 > 0) & (1 == 1)",
        # min(close, inf) 的数值虽有限（=close），但同行的 Inf 中间值仍使整行标记 nonfinite
        "(min(close, 1 / 0) > 0) & (1 == 1)",
    ):
        ev = parse_entry_condition(expr).evaluate(cols)
        assert ev.values.tolist() == [False, False], expr
        assert ev.nonfinite.tolist() == [True, True], expr
        assert ev.ready.tolist() == [True, True], expr


def test_overflow_marks_nonfinite_without_warnings() -> None:
    cols = {"close": np.array([10.0, 0.5]), "open": np.array([1.0, 1.0])}
    # 10*1e308 -> inf；0.5*1e308 -> 5e307 有限且 > 0
    ev = parse_entry_condition("close * 1e308 > 0").evaluate(cols)
    assert ev.values.tolist() == [False, True]
    assert ev.nonfinite.tolist() == [True, False]

    ev = parse_price("entry_price * 10").evaluate({"entry_price": np.array([1e308, 1.0])})
    assert ev.values.tolist() == [0.0, 10.0]
    assert ev.nonfinite.tolist() == [True, False]
    assert ev.ready.tolist() == [True, True]


@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf])
def test_raw_missing_in_referenced_column_after_warmup_raises(bad: float) -> None:
    cols = _columns(6)
    cols["close"] = cols["close"].copy()
    cols["close"][3] = bad
    expr = "ma(close, 2) > open"
    parsed = parse_entry_condition(expr, path="buy_condition[0]")
    with pytest.raises(ValueError) as ei:
        parsed.evaluate(cols)
    msg = str(ei.value)
    assert "buy_condition[0]" in msg
    assert expr in msg
    assert "close" in msg
    assert "3" in msg
    assert "NaN" in msg or "有限" in msg


def test_raw_missing_at_ready_row_for_simple_comparison_raises() -> None:
    cols = {"close": np.array([10.0, 11.0, np.nan]), "open": np.array([9.0, 9.0, 9.0])}
    with pytest.raises(ValueError) as ei:
        parse_entry_condition("close > open", path="buy_condition[1]").evaluate(cols)
    msg = str(ei.value)
    assert "buy_condition[1]" in msg and "close > open" in msg and "close" in msg
    assert "2" in msg

    # 同一次求值里，另一列缺失但表达式未引用 -> 不报错
    cols = {"close": np.array([10.0, 11.0]), "open": np.array([9.0, 9.0]), "volume": np.array([np.nan, 1.0])}
    ev = parse_entry_condition("close > open").evaluate(cols)
    assert ev.values.tolist() == [True, True]


def test_prev_close_first_row_nan_is_allowed_with_lookback_one() -> None:
    cols = {
        "close": np.array([10.0, 11.0, 12.0, 13.0]),
        "prev_close": np.array([np.nan, 10.0, 11.0, 12.0]),
    }
    parsed = parse_entry_condition("close > prev_close")
    assert parsed.lookback == 1
    assert parsed.required_columns == ("close", "prev_close")
    ev = parsed.evaluate(cols)
    assert ev.ready.tolist() == [False, True, True, True]
    assert ev.values.tolist() == [False, True, True, True]
    assert ev.nonfinite.tolist() == [False, False, False, False]

    # prev_close 在 ready 行缺失（第 2 行）-> 硬失败
    cols["prev_close"] = cols["prev_close"].copy()
    cols["prev_close"][2] = np.nan
    with pytest.raises(ValueError) as ei:
        parse_entry_condition("close > prev_close", path="buy_condition[0]").evaluate(cols)
    msg = str(ei.value)
    assert "prev_close" in msg and "buy_condition[0]" in msg and "2" in msg


def test_raw_nan_in_warmup_only_is_not_raw_error_but_shifted_nan_is_nonfinite() -> None:
    # lookback=2；第 0 行不在 ready 内，raw close NaN 不触发硬失败；
    # 它被 shift 搬到第 2 行（ready）后作为算术 NaN 记入 nonfinite。
    cols = {
        "close": np.array([np.nan, 10.0, 11.0, 12.0, 13.0]),
        "open": np.array([9.0, 9.0, 9.0, 9.0, 9.0]),
    }
    parsed = parse_entry_condition("shift(close, 2) > open")
    assert parsed.lookback == 2
    ev = parsed.evaluate(cols)
    assert ev.ready.tolist() == [False, False, True, True, True]
    assert ev.values.tolist() == [False, False, False, True, True]
    assert ev.nonfinite.tolist() == [False, False, True, False, False]

    # 同列若 lookback=0，则第 0 行是 ready，原始 NaN 必须硬失败
    with pytest.raises(ValueError) as ei:
        parse_entry_condition("close > open").evaluate(cols)
    assert "close" in str(ei.value)


def test_nonfinite_mask_is_false_before_ready_even_if_warmup_math_is_nan() -> None:
    cols = {
        "high": np.array([11.0, 12.0, 13.0, 14.0, 15.0]),
        "low": np.array([9.0, 10.0, 11.0, 12.0, 13.0]),
        "prev_close": np.array([np.nan, 10.0, 11.0, 12.0, 13.0]),
        "open": np.array([9.0, 9.0, 9.0, 9.0, 9.0]),
    }
    parsed = parse_entry_condition("atr(3) > 0")
    assert parsed.lookback == 3
    ev = parsed.evaluate(cols)
    assert ev.ready.tolist() == [False, False, False, True, True]
    # atr 的 NaN 预热（含第 0 行 prev_close NaN）不得进入 nonfinite
    assert ev.nonfinite.tolist() == [False, False, False, False, False]
    assert ev.values.tolist() == [False, False, False, True, True]


def test_raw_nan_in_ma_ready_row_raises_and_names_column() -> None:
    cols = {
        "close": np.array([1.0, 2.0, 3.0, np.nan, 5.0, 6.0]),
        "open": np.array([1.0] * 6),
    }
    expr = "ma(close, 3) > 0"
    with pytest.raises(ValueError) as ei:
        parse_entry_condition(expr, path="buy_condition[2]").evaluate(cols)
    msg = str(ei.value)
    assert "buy_condition[2]" in msg and expr in msg and "close" in msg and "3" in msg


def test_entry_price_and_holding_days_must_be_finite_in_exit() -> None:
    cols = _columns(4)
    cols["entry_price"] = np.array([9.5, 9.5, np.nan, 9.5])
    with pytest.raises(ValueError) as ei:
        parse_stop_loss("close < entry_price", path="stop_loss[0]").evaluate(cols)
    msg = str(ei.value)
    assert "stop_loss[0]" in msg and "close < entry_price" in msg
    assert "entry_price" in msg and "2" in msg

    cols = _columns(4)
    cols["holding_days"] = np.array([0.0, 1.0, np.inf, 3.0])
    with pytest.raises(ValueError) as ei:
        parse_stop_loss("holding_days >= 2", path="stop_loss[1]").evaluate(cols)
    msg = str(ei.value)
    assert "stop_loss[1]" in msg and "holding_days" in msg and "2" in msg

    # 标量 entry_price 为 NaN 时，只要存在 ready 行也硬失败
    with pytest.raises(ValueError) as ei:
        parse_stop_loss("close < entry_price").evaluate({"close": [10.0, 11.0], "entry_price": np.nan})
    assert "entry_price" in str(ei.value)


@pytest.mark.parametrize(
    ("expr", "bad_col"),
    [
        ("open * 1.05", "open"),
        ("entry_price * 0.95", "entry_price"),
        ("open + prev_close", "prev_close"),
    ],
)
def test_price_raw_missing_after_warmup_raises(expr: str, bad_col: str) -> None:
    cols = _columns(4)
    cols[bad_col] = cols[bad_col].copy()
    cols[bad_col][2] = np.nan
    parsed = parse_price(expr, path="close_condition.price")
    with pytest.raises(ValueError) as ei:
        parsed.evaluate(cols)
    msg = str(ei.value)
    assert "close_condition.price" in msg
    assert expr in msg
    assert bad_col in msg
    assert "2" in msg


# --------------------------------------------------------------------------- input handling


def test_missing_required_column_raises_with_path_and_expression() -> None:
    parsed = parse_entry_condition("(close > open) & (volume > 0)", path="buy_condition[1]")
    cols = _columns(3)
    del cols["volume"]
    with pytest.raises(ValueError) as ei:
        parsed.evaluate(cols)
    msg = str(ei.value)
    assert "buy_condition[1]" in msg
    assert "(close > open) & (volume > 0)" in msg
    assert "volume" in msg
    assert "缺少" in msg or "必需列" in msg


def test_length_mismatch_raises() -> None:
    parsed = parse_entry_condition("close > open", path="buy_condition[0]")
    with pytest.raises(ValueError) as ei:
        parsed.evaluate({"close": np.arange(4.0), "open": np.arange(5.0)})
    msg = str(ei.value)
    assert "buy_condition[0]" in msg and "close > open" in msg and "长度" in msg

    with pytest.raises(ValueError) as ei:
        parsed.evaluate({"close": np.arange(4.0), "open": np.arange(4.0)}, length=3)
    msg = str(ei.value)
    assert "buy_condition[0]" in msg and "close > open" in msg and "长度" in msg

    with pytest.raises(ValueError) as ei:
        parsed.evaluate({"close": 2.0, "open": np.arange(4.0)}, length=5)
    assert "长度" in str(ei.value)


def test_scalar_columns_broadcast() -> None:
    ev = parse_entry_condition("close > open").evaluate({"close": 2.0, "open": 1.0}, length=3)
    assert ev.values.tolist() == [True, True, True]
    assert ev.ready.tolist() == [True, True, True]
    assert not ev.nonfinite.any()

    # 标量列 + 数组列：从数组推断长度
    ev = parse_entry_condition("close > open").evaluate(
        {"close": np.float64(12.0), "open": np.array([10.0, 12.0, 13.0])}
    )
    assert ev.values.tolist() == [True, False, False]
    assert ev.ready.tolist() == [True, True, True]

    # 标量 prev_close 仍按列规则贡献 lookback=1
    parsed = parse_entry_condition("close > prev_close")
    assert parsed.lookback == 1
    ev = parsed.evaluate({"close": np.array([10.0, 11.0, 12.0]), "prev_close": 10.0})
    assert ev.ready.tolist() == [False, True, True]
    assert ev.values.tolist() == [False, True, True]

    # pandas Series 始终按数组处理（长度 1），与其它数组长度不一致 -> 必须报错而不是静默广播
    with pytest.raises(ValueError) as ei:
        parse_entry_condition("close > open").evaluate(
            {"close": pd.Series([12.0]), "open": np.array([10.0, 12.0, 13.0])}
        )
    assert "长度" in str(ei.value)


def test_scalar_only_price_requires_length() -> None:
    parsed = parse_price("entry_price * 1.10", path="take_profit.price")
    with pytest.raises(ValueError) as ei:
        parsed.evaluate({"entry_price": 10.0})
    msg = str(ei.value)
    assert "take_profit.price" in msg and "entry_price * 1.10" in msg and "length" in msg
    ev = parsed.evaluate({"entry_price": 10.0}, length=3)
    assert ev.values.tolist() == [11.0, 11.0, 11.0]
    assert ev.ready.tolist() == [True, True, True]
    assert not ev.nonfinite.any()


def test_pandas_series_and_list_inputs_match_ndarray() -> None:
    close = np.array([10.0, 12.0, 9.0, 14.0])
    open_ = np.array([9.0, 11.0, 10.0, 13.0])
    expr = "(close > open) & (close > ma(close, 2))"
    ev_arr = parse_entry_condition(expr).evaluate({"close": close, "open": open_})
    ev_series = parse_entry_condition(expr).evaluate(
        {"close": pd.Series(close, index=[100, 101, 102, 103]), "open": pd.Series(open_, index=["a", "b", "c", "d"])}
    )
    # Series 按位置对齐（不按索引重排）；输出为纯 ndarray
    assert isinstance(ev_series.values, np.ndarray)
    assert np.array_equal(ev_series.values, ev_arr.values)
    assert np.array_equal(ev_series.ready, ev_arr.ready)
    assert np.array_equal(ev_series.nonfinite, ev_arr.nonfinite)

    ev_list = parse_entry_condition(expr).evaluate({"close": close.tolist(), "open": open_.tolist()})
    assert np.array_equal(ev_list.values, ev_arr.values)


@pytest.mark.parametrize(
    "bad_close",
    [
        np.array(["10", "11"]),
        np.array([True, False]),
        pd.Series(["10", "11"]),
        pd.Series([True, False]),
        np.ones((2, 2)),
        [True, False],
    ],
)
def test_non_numeric_column_values_are_rejected(bad_close: object) -> None:
    parsed = parse_entry_condition("close > open", path="buy_condition[0]")
    with pytest.raises(ValueError) as ei:
        parsed.evaluate({"close": bad_close, "open": [1.0, 1.0]})
    msg = str(ei.value)
    assert "buy_condition[0]" in msg and "close > open" in msg and "close" in msg


def test_bool_scalar_column_is_rejected() -> None:
    with pytest.raises(ValueError) as ei:
        parse_entry_condition("close > open", path="buy_condition[0]").evaluate(
            {"close": True, "open": 1.0}, length=2
        )
    msg = str(ei.value)
    assert "buy_condition[0]" in msg and "close" in msg and "布尔" in msg


@pytest.mark.parametrize("bad_columns", [None, [], [("close", [1.0, 2.0])], "close"])
def test_columns_must_be_a_mapping(bad_columns: object) -> None:
    parsed = parse_entry_condition("close > open", path="buy_condition[0]")
    with pytest.raises(ValueError) as ei:
        parsed.evaluate(bad_columns)  # type: ignore[arg-type]
    msg = str(ei.value)
    assert "buy_condition[0]" in msg and "close > open" in msg and "Mapping" in msg


def test_malformed_ragged_list_column_is_value_error_with_context() -> None:
    parsed = parse_entry_condition("close > open", path="buy_condition[0]")
    with pytest.raises(ValueError) as ei:
        parsed.evaluate({"close": [[1.0, 2.0], [3.0]], "open": [1.0, 1.0]})
    msg = str(ei.value)
    assert "buy_condition[0]" in msg and "close > open" in msg and "close" in msg


def test_evaluate_does_not_mutate_inputs() -> None:
    expr = "(close > open) & (close > ma(close, 3)) & ((high - low) > 0)"
    base = _columns(12)
    arrays = {k: v.copy() for k, v in base.items()}
    before = {k: v.copy() for k, v in arrays.items()}
    parsed = parse_entry_condition(expr)
    parsed.evaluate(arrays)
    for key in arrays:
        np.testing.assert_array_equal(arrays[key], before[key])

    series = {k: pd.Series(v, index=np.arange(100, 112)) for k, v in base.items() if k != "prev_close"}
    series["prev_close"] = pd.Series(base["prev_close"], index=np.arange(100, 112))
    series_before = {k: v.copy(deep=True) for k, v in series.items()}
    parsed.evaluate(series)
    for key in series:
        pd.testing.assert_series_equal(series[key], series_before[key])


def test_evaluate_is_stateless_across_calls_and_returns_fresh_arrays() -> None:
    close = np.array([10.0, 11.0, 12.0, 13.0])
    open_ = np.array([9.0, 9.0, 9.0, 9.0])
    parsed = parse_entry_condition("close > open")
    first = parsed.evaluate({"close": close, "open": open_})
    assert first.values.tolist() == [True, True, True, True]
    first.values[:] = False
    first.ready[:] = False
    second = parsed.evaluate({"close": close, "open": open_})
    assert second.values.tolist() == [True, True, True, True]
    assert second.ready.tolist() == [True, True, True, True]
    assert second is not first

    price = parse_price("entry_price * 1.1")
    first_p = price.evaluate({"entry_price": np.array([10.0, 20.0])})
    assert first_p.values.tolist() == [11.0, 22.0]
    first_p.values[:] = 0.0
    second_p = price.evaluate({"entry_price": np.array([10.0, 20.0])})
    assert second_p.values.tolist() == [11.0, 22.0]
    assert second_p is not first_p

    # 连续两次同参求值逐位一致
    cols = _columns(30)
    expr = "(ma(close, 5) > open) & (rsi(close, 4) > 30)"
    ev_a = parse_entry_condition(expr).evaluate(cols)
    ev_b = parse_entry_condition(expr).evaluate(cols)
    assert np.array_equal(ev_a.values, ev_b.values)
    assert np.array_equal(ev_a.nonfinite, ev_b.nonfinite)
    assert np.array_equal(ev_a.ready, ev_b.ready)


def test_extra_columns_are_ignored() -> None:
    cols = {
        "close": np.array([10.0, 11.0]),
        "open": np.array([9.0, 9.0]),
        "unknown_extra": np.array([np.nan, np.inf]),
    }
    ev = parse_entry_condition("close > open").evaluate(cols)
    assert ev.values.tolist() == [True, True]


# --------------------------------------------------------------------------- indicators


def test_ma_hand_computed_and_boundary() -> None:
    close = np.array([1.0, 2.0, 3.0, 10.0, 11.0, 12.0, 13.0])
    # windows: [1,2,3]=2, [2,3,10]=5, [3,10,11]=8, [10,11,12]=11, [11,12,13]=12
    expected = [np.nan, np.nan, 2.0, 5.0, 8.0, 11.0, 12.0]
    parsed, _ = _assert_indicator("ma(close, 3)", expected, {"close": close})
    assert parsed.lookback == 2
    assert parsed.required_columns == ("close",)

    ev = parse_entry_condition("ma(close, 3) >= 8").evaluate({"close": close})
    assert ev.ready.tolist() == [False, False, True, True, True, True, True]
    assert ev.values.tolist() == [False, False, False, False, True, True, True]
    ev = parse_entry_condition("ma(close, 3) > 8").evaluate({"close": close})
    assert ev.values.tolist() == [False, False, False, False, False, True, True]


def test_nested_ma_hand_computed() -> None:
    close = np.array([1.0, 2.0, 3.0, 10.0, 11.0, 12.0, 13.0])
    # ma2 = [nan,1.5,2.5,6.5,10.5,11.5,12.5]; ma3(ma2) = [nan,nan,nan,3.5,6.5,9.5,11.5]
    expected = [np.nan, np.nan, np.nan, 3.5, 6.5, 9.5, 11.5]
    parsed, _ = _assert_indicator("ma(ma(close, 2), 3)", expected, {"close": close})
    assert parsed.lookback == 3


def test_ema_hand_computed_adjust_false() -> None:
    close = np.array([10.0, 11.0, 12.0, 13.0, 14.0, 15.0])
    # alpha=2/(3+1)=0.5；adjust=False 递推，min_periods=3：
    # 10, 10.5, 11.25, 12.125, 13.0625, 14.03125
    expected = [np.nan, np.nan, 11.25, 12.125, 13.0625, 14.03125]
    parsed, _ = _assert_indicator("ema(close, 3)", expected, {"close": close})
    assert parsed.lookback == 2


def test_ema_one_and_prev_close_lookback() -> None:
    close = np.array([10.0, 11.0, 14.0])
    # n=1: alpha=1 -> 等于原序列，lookback 0
    parsed, _ = _assert_indicator("ema(close, 1)", [10.0, 11.0, 14.0], {"close": close})
    assert parsed.lookback == 0

    prev_close = np.array([np.nan, 10.0, 11.0, 12.0, 13.0, 14.0])
    # 首个有限 prev_close 在 index 1；ema3 首个有效值 index 3 = 11.25
    expected = [np.nan, np.nan, np.nan, 11.25, 12.125, 13.0625]
    parsed, _ = _assert_indicator("ema(prev_close, 3)", expected, {"prev_close": prev_close})
    assert parsed.lookback == 3
    assert parsed.required_columns == ("prev_close",)


def test_rsi_wilder_hand_computed() -> None:
    # x: 10,11,13,12,15,13,13,12,14；Δ: +1,+2,-1,+3,-2,0,-1,+2
    # i=3 种子: avg_gain=(1+2+0)/3=1, avg_loss=(0+0+1)/3=1/3 -> RSI=75
    # i=4: ag=5/3, al=2/9 -> 100-100/(1+7.5)=88.23529411764706
    # i=5: ag=10/9, al=22/27 -> 100-100/(1+15/11)=57.692307692307686
    # i=6: Δ=0 -> ag=20/27, al=44/81 -> 同一 RSI
    # i=7: Δ=-1 -> ag=40/81, al=169/243 -> 41.522491349480966
    # i=8: Δ=+2 -> ag=242/243, al=338/729 -> 68.23308270676691
    close = np.array([10.0, 11.0, 13.0, 12.0, 15.0, 13.0, 13.0, 12.0, 14.0])
    expected = [
        np.nan,
        np.nan,
        np.nan,
        75.0,
        88.23529411764706,
        57.692307692307686,
        57.692307692307686,
        41.522491349480966,
        68.23308270676691,
    ]
    parsed, _ = _assert_indicator("rsi(close, 3)", expected, {"close": close})
    assert parsed.lookback == 3
    assert parsed.required_columns == ("close",)

    # 阈值边界：75 恰好命中/不命中
    ev = parse_entry_condition("rsi(close, 3) >= 75").evaluate({"close": close})
    assert ev.values.tolist() == [False, False, False, True, True, False, False, False, False]
    ev = parse_entry_condition("rsi(close, 3) > 75").evaluate({"close": close})
    assert ev.values.tolist() == [False, False, False, False, True, False, False, False, False]


def test_rsi_zero_loss_zero_gain_rules() -> None:
    # 全程上涨：平均亏损=0、平均上涨>0 -> 100
    _, _ = _assert_indicator(
        "rsi(close, 2)", [np.nan, np.nan, 100.0, 100.0, 100.0], {"close": np.array([1.0, 2.0, 3.0, 4.0, 5.0])}
    )
    # 全程平盘：两者均为 0 -> 50
    _, _ = _assert_indicator(
        "rsi(close, 2)", [np.nan, np.nan, 50.0, 50.0], {"close": np.array([5.0, 5.0, 5.0, 5.0])}
    )
    # 全程下跌：平均上涨=0、平均亏损>0 -> 0
    _, _ = _assert_indicator(
        "rsi(close, 2)", [np.nan, np.nan, 0.0, 0.0], {"close": np.array([5.0, 4.0, 3.0, 2.0])}
    )
    # 先涨后跌：i=2 无亏损 -> 100；i=3 avg_gain=avg_loss=0.5 -> 50（不得 NaN）
    _, _ = _assert_indicator(
        "rsi(close, 2)", [np.nan, np.nan, 100.0, 50.0], {"close": np.array([10.0, 11.0, 12.0, 11.0])}
    )


def test_rsi_n1_transitions() -> None:
    # Δ: +1,-1,0,+2 -> [100, 0, 50, 100]
    close = np.array([10.0, 11.0, 10.0, 10.0, 12.0])
    parsed, _ = _assert_indicator("rsi(close, 1)", [np.nan, 100.0, 0.0, 50.0, 100.0], {"close": close})
    assert parsed.lookback == 1


def test_rsi_and_atr_skip_missing_values_inside_warmup() -> None:
    # RSI（lookback=2）：close[1]=NaN 位于 warmup。raw 检查只看 ready 行（>=2），
    # 不硬失败；回退路径在缺失处重置，从 index2 重新积累 2 个有效涨跌幅，
    # 首个有效 RSI 在 index4（100），index2/3 为算术非有限。
    close = np.array([10.0, np.nan, 11.0, 12.0, 13.0, 14.0])
    parsed = parse_entry_condition("rsi(close, 2) > 90")
    assert parsed.lookback == 2
    ev = parsed.evaluate({"close": close})
    assert ev.ready.tolist() == [False, False, True, True, True, True]
    assert ev.nonfinite.tolist() == [False, False, True, True, False, False]
    assert ev.values.tolist() == [False, False, False, False, True, True]

    # ATR（lookback=3）：prev_close[2]=NaN 位于 warmup（ready 从 3 起），
    # TR2 无效并重置；index3/4 重新积累 TR，index5 首次得到 3 个有效 TR 的均值 2。
    high = np.array([11.0, 12.0, 13.0, 14.0, 15.0, 16.0])
    low = np.array([9.0, 10.0, 11.0, 12.0, 13.0, 14.0])
    prev_close = np.array([np.nan, 10.0, np.nan, 12.0, 13.0, 14.0])
    parsed = parse_entry_condition("atr(3) > 0")
    assert parsed.lookback == 3
    ev = parsed.evaluate({"high": high, "low": low, "prev_close": prev_close})
    assert ev.ready.tolist() == [False, False, False, True, True, True]
    assert ev.nonfinite.tolist() == [False, False, False, True, True, False]
    assert ev.values.tolist() == [False, False, False, False, False, True]


def test_atr_wilder_hand_computed() -> None:
    high = np.array([11.0, 12.0, 14.0, 14.0, 17.0, 16.5, 15.0])
    low = np.array([9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 13.0])
    prev_close = np.array([np.nan, 10.0, 11.0, 13.0, 12.0, 16.0, 16.0])
    # TR(i>=1): [2,3,2,5,2.5,3]（i=4: |17-12|=5 取 max；i=5: |14-16|=2；i=6: |13-16|=3）
    # 种子 i=3: (2+3+2)/3=7/3；之后 Wilder：29/9, 161/54, 242/81
    expected = [np.nan, np.nan, np.nan, 7 / 3, 29 / 9, 161 / 54, 242 / 81]
    parsed, _ = _assert_indicator(
        "atr(3)", expected, {"high": high, "low": low, "prev_close": prev_close}
    )
    assert parsed.lookback == 3
    assert parsed.required_columns == ("high", "low", "prev_close")
    # atr 不依赖 close 列
    cols = {"high": high, "low": low, "prev_close": prev_close}
    ev = parse_entry_condition("atr(3) > 2.9").evaluate(cols)
    assert ev.values.tolist() == [False, False, False, False, True, True, True]
    assert not ev.nonfinite.any()


def test_atr_uses_prev_close_not_previous_close() -> None:
    high = np.array([11.0, 12.0, 14.0, 14.0, 17.0, 16.5, 15.0])
    low = np.array([9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 13.0])
    prev_close = np.array([np.nan, 10.0, 11.0, 13.0, 12.0, 16.0, 16.0])
    close = np.array([10.0, 10.5, 100.0, 100.0, 100.0, 100.0, 100.0])
    expected = [np.nan, np.nan, np.nan, 7 / 3, 29 / 9, 161 / 54, 242 / 81]
    _, _ = _assert_indicator(
        "atr(3)", expected, {"high": high, "low": low, "prev_close": prev_close, "close": close}
    )


def test_atr_n1_equals_true_range() -> None:
    high = np.array([11.0, 12.0, 14.0, 14.0, 17.0, 16.5, 15.0])
    low = np.array([9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 13.0])
    prev_close = np.array([np.nan, 10.0, 12.0, 18.0, 15.0, 12.0, 18.0])
    # TR: i1=max(2,2,0)=2; i2=max(3,2,1)=3; i3=max(2,4,6)=6; i4=max(4,2,2)=4;
    #     i5=max(2.5,4.5,2)=4.5; i6=max(2,3,5)=5
    expected = [np.nan, 2.0, 3.0, 6.0, 4.0, 4.5, 5.0]
    parsed, _ = _assert_indicator(
        "atr(1)", expected, {"high": high, "low": low, "prev_close": prev_close}
    )
    assert parsed.lookback == 1


def test_std_sample_hand_computed_ddof1() -> None:
    close = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 7.0])
    # [1,2,3]->1；[2,3,4]->1；[3,4,5]->1；[4,5,7] 样本方差 7/3 -> sqrt(7/3)
    expected = [np.nan, np.nan, 1.0, 1.0, 1.0, math.sqrt(7.0 / 3.0)]
    parsed, _ = _assert_indicator("std(close, 3)", expected, {"close": close})
    assert parsed.lookback == 2
    assert parsed.required_columns == ("close",)


def test_std_window_two_is_allowed_and_has_lookback_one() -> None:
    close = np.array([1.0, 2.0, 3.0, 4.0])
    # window=2: 相邻差为 1 -> 样本标准差 |diff|/sqrt(2)
    s = 1.0 / math.sqrt(2.0)
    parsed, _ = _assert_indicator("std(close, 2)", [np.nan, s, s, s], {"close": close})
    assert parsed.lookback == 1


def test_highest_and_lowest_hand_computed() -> None:
    close = np.array([3.0, 1.0, 4.0, 1.0, 5.0, 9.0, 2.0, 6.0])
    highest = [np.nan, np.nan, 4.0, 4.0, 5.0, 9.0, 9.0, 9.0]
    lowest = [np.nan, np.nan, 1.0, 1.0, 1.0, 1.0, 2.0, 2.0]
    parsed_h, _ = _assert_indicator("highest(close, 3)", highest, {"close": close})
    parsed_l, _ = _assert_indicator("lowest(close, 3)", lowest, {"close": close})
    assert parsed_h.lookback == 2 and parsed_l.lookback == 2
    # highest/lowest 含当日：n=1 退化为原序列、lookback 0
    parsed_h1, _ = _assert_indicator("highest(close, 1)", close, {"close": close})
    assert parsed_h1.lookback == 0


def test_abs_min_max_hand_computed() -> None:
    close = np.array([-3.0, 1.0, 5.0, -2.0])
    open_ = np.array([2.0, -4.0, -1.0, 7.0])
    volume = np.array([2.0, 1.0, 5.0, 7.0])  # max(close, open)
    amount = np.array([3.0, 1.0, 5.0, 2.0])  # abs(close)
    market_close = np.array([-3.0, -4.0, -1.0, -2.0])  # min(close, open)
    up_count = np.array([-3.0, -4.0, -2.0, -2.0])  # min(close, open, -2)
    limit_down_count = np.array([6.0, 6.0, 6.0, 7.0])  # max(close, open, 6)
    cols = {
        "close": close,
        "open": open_,
        "volume": volume,
        "amount": amount,
        "market_close": market_close,
        "up_count": up_count,
        "limit_down_count": limit_down_count,
    }
    for expr in (
        "abs(close) == amount",
        "min(close, open) == market_close",
        "min(close, open, -2) == up_count",
        "max(close, open) == volume",
        "max(close, open, 6) == limit_down_count",
    ):
        parsed = parse_entry_condition(expr)
        ev = parsed.evaluate(cols)
        assert parsed.lookback == 0, expr
        assert ev.values.tolist() == [True, True, True, True], expr
        assert not ev.nonfinite.any(), expr
        assert ev.ready.tolist() == [True] * 4, expr


def test_min_max_nested_lookback_is_max_of_args() -> None:
    cols = _columns(10)
    parsed = parse_entry_condition("max(ma(close, 2), ma(open, 3)) > 0")
    assert parsed.lookback == 2
    ev = parsed.evaluate(cols)
    assert ev.ready.tolist() == [False, False] + [True] * 8
    assert ev.values.tolist() == [False, False] + [True] * 8
    assert not ev.nonfinite.any()

    parsed = parse_entry_condition("min(ma(close, 3), ema(close, 5)) > 0")
    assert parsed.lookback == 4
    ev = parsed.evaluate(cols)
    assert ev.ready.tolist() == [False] * 4 + [True] * 6
    assert ev.values.tolist() == [False] * 4 + [True] * 6


@pytest.mark.parametrize(
    ("expr", "expected_lookback"),
    [
        ("close > open", 0),
        ("prev_close > close", 1),
        ("ma(close, 5) > 0", 4),
        ("ema(close, 5) > 0", 4),
        ("std(close, 5) > 0", 4),
        ("highest(close, 5) > 0", 4),
        ("lowest(close, 5) > 0", 4),
        ("rsi(close, 14) > 50", 14),
        ("atr(14) > 0", 14),
        ("shift(close, 1) > 0", 1),
        ("shift(close, 0) > 0", 0),
        ("count(close > open, ma(close, 5) > 0) >= 1", 4),
        ("abs(ma(close, 5)) > 0", 4),
        ("min(ma(close, 3), ema(close, 5)) > 0", 4),
        ("ma(prev_close, 3) > 0", 3),
        ("rsi(prev_close, 2) > 0", 3),
        ("shift(prev_close, 2) > 0", 3),
        ("(close > open) & (ma(close, 5) > 0)", 4),
        ("~(close > open)", 0),
        ("ma(shift(close, 2), 3) > 0", 4),
        ("shift(ma(close, 3), 2) > 0", 4),
        ("rsi(ma(close, 2), 2) > 0", 3),
        ("shift(atr(3), 1) > 0", 4),
        ("abs(prev_close) > 0", 1),
        ("count(1 == 1, True) >= 0", 0),
        ("count(ma(close, 3) > 0, ema(close, 2) > 0) >= 1", 2),
    ],
)
def test_function_lookback_composition(expr: str, expected_lookback: int) -> None:
    parsed = parse_entry_condition(expr)
    assert parsed.lookback == expected_lookback
    cols = _columns(10)
    ev = parsed.evaluate(cols)
    assert np.array_equal(ev.ready, np.arange(10) >= expected_lookback)
    assert ev.values.shape == (10,)
    # 预热之外不得出现 nonfinite（默认列 OHLC 自洽、无除零）
    assert not ev.nonfinite.any()


# --------------------------------------------------------------------------- shift / no future


def test_shift_semantics_and_lookback() -> None:
    close = np.array([10.0, 11.0, 12.0, 13.0, 14.0, 15.0])
    open_ = np.array([9.0, 9.0, 9.0, 9.0, 9.0, 9.0])
    cols = {"close": close, "open": open_}

    ev = parse_entry_condition("shift(close, 1) > 0").evaluate(cols)
    assert ev.ready.tolist() == [False, True, True, True, True, True]
    assert ev.values.tolist() == [False, True, True, True, True, True]
    assert not ev.nonfinite.any()

    ev = parse_entry_condition("shift(close, 1) > open").evaluate(cols)
    assert ev.values.tolist() == [False, True, True, True, True, True]

    # shift(close,2): [nan,nan,10,11,12,13] > 11 -> 仅后两行
    ev = parse_entry_condition("shift(close, 2) > 11").evaluate(cols)
    assert ev.ready.tolist() == [False, False, True, True, True, True]
    assert ev.values.tolist() == [False, False, False, False, True, True]

    # shift(close,0) 等于原序列，lookback 0：close>11 -> [F,F,T,T,T,T]
    parsed = parse_entry_condition("shift(close, 0) > 11")
    assert parsed.lookback == 0
    ev = parsed.evaluate(cols)
    assert ev.values.tolist() == [False, False, True, True, True, True]
    assert ev.ready.tolist() == [True] * 6

    # 位移超过长度：全部未 ready，不报错、不产生 NaN
    parsed = parse_entry_condition("shift(close, 6) > 0")
    assert parsed.lookback == 6
    ev = parsed.evaluate(cols)
    assert ev.ready.tolist() == [False] * 6
    assert ev.values.tolist() == [False] * 6
    assert not ev.nonfinite.any()


def test_shift_on_indicator_and_prev_close() -> None:
    prev_close = np.array([np.nan, 10.0, 11.0, 12.0, 13.0, 14.0])
    parsed = parse_entry_condition("shift(prev_close, 2) > 0")
    assert parsed.lookback == 3
    ev = parsed.evaluate({"prev_close": prev_close})
    assert ev.ready.tolist() == [False, False, False, True, True, True]
    assert ev.values.tolist() == [False, False, False, True, True, True]
    assert not ev.nonfinite.any()

    cols = _columns(8)
    parsed = parse_entry_condition("shift(ma(close, 3), 1) > 0")
    assert parsed.lookback == 3
    ev = parsed.evaluate(cols)
    assert ev.ready.tolist() == [False, False, False] + [True] * 5
    assert ev.values.tolist() == [False, False, False] + [True] * 5
    assert not ev.nonfinite.any()


def _no_future_columns(n: int) -> dict[str, np.ndarray]:
    t = np.arange(n, dtype=np.float64)
    close = 20.0 + np.sin(t / 3.0) * 2.0 + t * 0.05
    open_ = close - 0.3 + np.cos(t / 5.0) * 0.1
    high = close + 1.0 + np.abs(np.sin(t)) * 0.2
    low = close - 1.0 - np.abs(np.cos(t)) * 0.2
    volume = 1000.0 + t * 10.0 + np.sin(t) * 50.0
    prev_close = np.empty(n, dtype=np.float64)
    prev_close[0] = np.nan
    prev_close[1:] = close[:-1]
    return {
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "prev_close": prev_close,
    }


def test_no_future_truncated_prefix_equals_full() -> None:
    cols = _no_future_columns(80)
    prefix_len = 50
    exprs = [
        "ma(close, 5) > open",
        "ema(close, 5) > open",
        "rsi(close, 5) > 50",
        "atr(4) > 1",
        "std(close, 5) > 0.1",
        "highest(close, 5) > open",
        "lowest(close, 5) < open",
        "shift(close, 3) > open",
        "count(close > open, volume > 0, rsi(close, 4) > 50) >= 2",
        "(close > ma(close, 5)) & (ema(close, 3) > open) & ~(volume < 0)",
        "abs(close - open) >= 0",
        "min(ma(close, 3), open) > 0",
        "max(close, ma(close, 5)) > 0",
    ]
    for expr in exprs:
        parsed = parse_entry_condition(expr)
        full = parsed.evaluate(cols)
        sliced = {k: v[:prefix_len] for k, v in cols.items()}
        prefix = parsed.evaluate(sliced)
        assert np.array_equal(full.values[:prefix_len], prefix.values), expr
        assert np.array_equal(full.nonfinite[:prefix_len], prefix.nonfinite), expr
        assert np.array_equal(full.ready[:prefix_len], prefix.ready), expr
        assert full.values.shape == (80,) and prefix.values.shape == (prefix_len,)


def test_future_rows_do_not_affect_past_outputs() -> None:
    cols = _no_future_columns(80)
    exprs = [
        "ma(close, 5) > open",
        "ema(close, 5) > open",
        "rsi(close, 5) > 50",
        "atr(4) > 1",
        "std(close, 5) > 0.1",
        "highest(close, 5) > open",
        "lowest(close, 5) < open",
        "shift(close, 3) > open",
        "count(close > open, volume > 0, rsi(close, 4) > 50) >= 2",
    ]
    cut = 60
    mutated = {k: v.copy() for k, v in cols.items()}
    mutated["close"][cut:] = 9999.0
    mutated["high"][cut:] += 50.0
    mutated["low"][cut:] = np.maximum(0.1, mutated["low"][cut:] - 5.0)
    mutated["open"][cut:] += 7.0
    mutated["volume"][cut:] *= 2.0
    for expr in exprs:
        parsed = parse_entry_condition(expr)
        original = parsed.evaluate(cols)
        changed = parsed.evaluate(mutated)
        assert np.array_equal(original.values[:cut], changed.values[:cut]), expr
        assert np.array_equal(original.nonfinite[:cut], changed.nonfinite[:cut]), expr
        assert np.array_equal(original.ready[:cut], changed.ready[:cut]), expr
        # 至少有一个表达式的未来段确实因改动而变化，证明该测试能区分未来信息
    # 至少一个简单阈值表达式在未来段应确实改变，证明该测试能区分未来信息
    ev_o = parse_entry_condition("close > 100").evaluate(cols)
    ev_c = parse_entry_condition("close > 100").evaluate(mutated)
    assert not np.array_equal(ev_o.values[cut + 10 :], ev_c.values[cut + 10 :])


# --------------------------------------------------------------------------- permissions


def test_entry_condition_rejects_position_columns() -> None:
    for expr, col in (
        ("entry_price > 0", "entry_price"),
        ("holding_days >= 1", "holding_days"),
        ("(close < entry_price) & (3 > 1)", "entry_price"),
    ):
        with pytest.raises(ValueError) as ei:
            parse_entry_condition(expr, path="buy_condition[2]")
        msg = str(ei.value)
        assert "buy_condition[2]" in msg and expr in msg
        assert col in msg
        assert "stop_loss" in msg
        assert "仅允许" in msg or "仅" in msg


def test_stop_loss_accepts_entry_price_and_holding_days() -> None:
    cols = _columns(6)
    expr = "(holding_days >= 3) | (close < entry_price)"
    parsed = parse_stop_loss(expr, path="stop_loss[0]")
    assert parsed.kind == "condition"
    assert parsed.lookback == 0
    assert parsed.required_columns == ("close", "entry_price", "holding_days")
    ev = parsed.evaluate(cols)
    # close=10..15 均 > entry_price=9.5；holding_days=0..5 -> 仅 3,4,5 触发
    assert ev.values.tolist() == [False, False, False, True, True, True]
    assert ev.ready.tolist() == [True] * 6
    assert not ev.nonfinite.any()

    expr2 = "(holding_days >= 2) & (close > entry_price * 1.05)"
    ev = parse_stop_loss(expr2).evaluate(cols)
    # 9.5*1.05=9.975，close 全大于它；holding_days>=2 -> 后 4 行
    assert ev.values.tolist() == [False, False, True, True, True, True]


def test_stop_loss_entry_price_array_boundary() -> None:
    cols = _columns(6)
    cols["close"] = np.array([10.0, 9.4, 9.5, 9.0, 9.49, 10.0])
    cols["entry_price"] = np.full(6, 10.0)
    parsed = parse_stop_loss("close < entry_price * 0.95", path="stop_loss[0]")
    assert parsed.required_columns == ("close", "entry_price")
    ev = parsed.evaluate(cols)
    assert ev.values.tolist() == [False, True, False, True, True, False]
    assert ev.ready.tolist() == [True] * 6
    assert not ev.nonfinite.any()


def test_price_allowed_columns_and_arithmetic() -> None:
    parsed = parse_price("(entry_price + open) * 2 - prev_close / 4", path="close_condition.price")
    assert parsed.kind == "price"
    assert parsed.lookback == 1
    assert parsed.required_columns == ("entry_price", "open", "prev_close")
    cols = {
        "entry_price": 10.0,
        "open": np.array([20.0, 22.0, 24.0]),
        "prev_close": np.array([np.nan, 18.0, 20.0]),
    }
    ev = parsed.evaluate(cols)
    assert ev.ready.tolist() == [False, True, True]
    assert ev.values.dtype == np.float64
    assert ev.values.tolist() == [0.0, 59.5, 63.0]
    assert ev.nonfinite.tolist() == [False, False, False]


def test_price_unary_and_open_arithmetic() -> None:
    parsed = parse_price("-entry_price + 20")
    ev = parsed.evaluate({"entry_price": np.array([5.0, 10.0])})
    assert ev.values.tolist() == [15.0, 10.0]
    assert not ev.nonfinite.any()
    ev = parse_price("+open").evaluate({"open": np.array([3.5, 4.5])})
    assert ev.values.tolist() == [3.5, 4.5]
    ev = parse_price("open / 2").evaluate({"open": np.array([5.0, 7.0])})
    assert ev.values.tolist() == [2.5, 3.5]


def test_price_prev_close_has_lookback_one_and_row0_nan_allowed() -> None:
    cols = {"open": np.array([20.0, 21.0, 22.0, 23.0]), "prev_close": np.array([np.nan, 10.0, 12.0, 14.0])}
    parsed = parse_price("prev_close")
    assert parsed.lookback == 1
    assert parsed.required_columns == ("prev_close",)
    ev = parsed.evaluate(cols)
    assert ev.ready.tolist() == [False, True, True, True]
    assert ev.values.tolist() == [0.0, 10.0, 12.0, 14.0]
    assert ev.nonfinite.tolist() == [False, False, False, False]


@pytest.mark.parametrize(
    "column",
    ["close", "high", "low", "volume", "amount", "market_close", "up_count", "limit_down_count", "holding_days"],
)
def test_price_forbidden_columns(column: str) -> None:
    expr = f"{column} * 1.0"
    with pytest.raises(ValueError) as ei:
        parse_price(expr, path="take_profit.price")
    msg = str(ei.value)
    assert "take_profit.price" in msg
    assert expr in msg
    assert column in msg
    assert "price" in msg
    assert "entry_price" in msg and "open" in msg and "prev_close" in msg


@pytest.mark.parametrize(
    "expr",
    [
        "ma(open, 2)",
        "ema(entry_price, 3)",
        "rsi(open, 2)",
        "atr(2)",
        "std(open, 2)",
        "highest(open, 2)",
        "lowest(open, 2)",
        "shift(open, 1)",
        "count(entry_price > open)",
        "abs(entry_price)",
        "min(open, prev_close)",
        "max(open, 1)",
    ],
)
def test_price_rejects_all_functions(expr: str) -> None:
    with pytest.raises(ValueError) as ei:
        parse_price(expr, path="take_profit.price")
    msg = str(ei.value)
    assert "take_profit.price" in msg
    assert expr in msg
    assert "price" in msg
    assert "函数" in msg


@pytest.mark.parametrize(
    "expr",
    [
        "entry_price > open",
        "(open > 1) & (prev_close > 1)",
        "~open",
        "open & prev_close",
        "True",
        "1 == 1",
        "1 if open else prev_close",
        "open and prev_close",
        "not open",
        "open is prev_close",
    ],
)
def test_price_rejects_comparisons_booleans_and_bool_ops(expr: str) -> None:
    with pytest.raises(ValueError) as ei:
        parse_price(expr, path="close_condition.price")
    msg = str(ei.value)
    assert "close_condition.price" in msg
    assert expr in msg
    assert "price" in msg


def test_price_constant_and_length_inference() -> None:
    parsed = parse_price("0.5 + 1")
    assert parsed.lookback == 0 and parsed.required_columns == ()
    ev = parsed.evaluate({}, length=2)
    assert ev.values.tolist() == [1.5, 1.5]
    assert ev.nonfinite.tolist() == [False, False]
    assert ev.ready.tolist() == [True, True]

    # 纯常量但提供了数组：从数组推断长度
    ev = parsed.evaluate({"open": np.array([1.0, 2.0, 3.0])})
    assert ev.values.tolist() == [1.5, 1.5, 1.5]

    # 标量 entry_price 的 price 表达式
    ev = parse_price("entry_price * 1.10").evaluate({"entry_price": 10.0}, length=2)
    assert ev.values.tolist() == [11.0, 11.0]


def test_price_nonpositive_results_are_nonfinite_with_neutral_zero() -> None:
    cols = {"open": np.array([10.0, 0.0, -2.0, 20.0]), "prev_close": np.array([np.nan, 10.0, 10.0, 10.0])}
    parsed = parse_price("open - prev_close")
    ev = parsed.evaluate(cols)
    assert ev.ready.tolist() == [False, True, True, True]
    # row1=-10, row2=-12 -> 非法；row3=10 -> 合法；row0 未 ready -> 中性 0
    assert ev.values.tolist() == [0.0, 0.0, 0.0, 10.0]
    assert ev.nonfinite.tolist() == [False, True, True, False]

    # 恰为 0 也不合法
    cols = {"open": np.array([10.0, 10.0, 10.0, 10.0]), "prev_close": np.array([np.nan, 10.0, 10.0, 10.0])}
    ev = parse_price("open - prev_close").evaluate(cols)
    assert ev.values.tolist() == [0.0, 0.0, 0.0, 0.0]
    assert ev.nonfinite.tolist() == [False, True, True, True]

    # 常量 0 价格：ready 行全部 nonfinite 且中性 0
    ev = parse_price("1 - 1").evaluate({}, length=2)
    assert ev.values.tolist() == [0.0, 0.0]
    assert ev.nonfinite.tolist() == [True, True]
    assert ev.ready.tolist() == [True, True]


def test_price_arithmetic_nonfinite_is_neutral_zero() -> None:
    cols = {"open": np.array([1.0, 2.0, 3.0, 4.0]), "prev_close": np.array([np.nan, 10.0, 10.0, 10.0])}
    parsed = parse_price("open / (prev_close - prev_close)")
    ev = parsed.evaluate(cols)
    assert ev.ready.tolist() == [False, True, True, True]
    # 除零 -> inf/nan；不可抛错；值中性 0、nonfinite True
    assert ev.values.tolist() == [0.0, 0.0, 0.0, 0.0]
    assert ev.nonfinite.tolist() == [False, True, True, True]

    # 0 * inf -> NaN
    ev = parse_price("0 * (open / (prev_close - prev_close))").evaluate(cols)
    assert ev.values.tolist() == [0.0, 0.0, 0.0, 0.0]
    assert ev.nonfinite.tolist() == [False, True, True, True]

    # 有限原始列上的除零（prev_close=0 是有限值，由表达式触发非有限）
    cols = {"open": np.array([10.0, 5.0, 20.0]), "prev_close": np.array([np.nan, 0.0, 10.0])}
    ev = parse_price("open / prev_close").evaluate(cols)
    assert ev.ready.tolist() == [False, True, True]
    assert ev.values.tolist() == [0.0, 0.0, 2.0]
    assert ev.nonfinite.tolist() == [False, True, False]


def test_price_warmup_rows_are_neutral_zero_not_nonfinite() -> None:
    parsed = parse_price("open + prev_close")
    ev = parsed.evaluate({"open": np.array([10.0, 11.0, 12.0]), "prev_close": np.array([np.nan, 10.0, 11.0])})
    assert parsed.lookback == 1
    assert ev.ready.tolist() == [False, True, True]
    assert ev.values.tolist() == [0.0, 21.0, 23.0]
    assert ev.nonfinite.tolist() == [False, False, False]

    # 常量价格在 warmup 之外仍按 ready：常量无 warmup，lookback=0
    ev = parse_price("1").evaluate({}, length=2)
    assert ev.values.tolist() == [1.0, 1.0]
    assert ev.nonfinite.tolist() == [False, False]


def test_stop_loss_nonfinite_marks_row_neutral_false() -> None:
    cols = {"close": np.array([10.0, 10.0, 12.0, 13.0]), "high": np.array([11.0, 10.0, 13.0, 14.0]), "low": np.array([9.0, 10.0, 11.0, 12.0])}
    parsed = parse_stop_loss("(close / (high - low)) > 1", path="stop_loss[1]")
    assert parsed.lookback == 0
    ev = parsed.evaluate(cols)
    assert ev.ready.tolist() == [True, True, True, True]
    assert ev.values.tolist() == [True, False, True, True]
    assert ev.nonfinite.tolist() == [False, True, False, False]


# --------------------------------------------------------------------------- syntax / security


@pytest.mark.parametrize(
    "expr",
    [
        "0 < close < 10",
        "close > open > low",
        "1 == 1 == 1",
        "close == open != low",
        "close > open & volume > 0",
        "close > open | close < low",
    ],
)
def test_chained_comparisons_are_rejected_with_parentheses_hint(expr: str) -> None:
    with pytest.raises(ValueError) as ei:
        parse_entry_condition(expr, path="buy_condition[0]")
    msg = str(ei.value)
    assert "buy_condition[0]" in msg
    assert expr in msg
    assert "链式" in msg
    assert "括号" in msg


@pytest.mark.parametrize(
    "expr",
    [
        "(close > open) & volume > 0",
        "close > open & (volume > 0)",
        "close & open > 0",
        "~close > open",
        "~close & (open > 0)",
        "(close > open) | close < low",
        "(close > open) & 1",
        "1 & (close > open)",
        "~1",
        "(close > open) & ~volume",
        "~(close + open) > 0",
        "close > open & volume",
    ],
)
def test_unparenthesized_or_non_boolean_boolean_operands_rejected(expr: str) -> None:
    with pytest.raises(ValueError) as ei:
        parse_entry_condition(expr, path="buy_condition[0]")
    msg = str(ei.value)
    assert "buy_condition[0]" in msg
    assert expr in msg
    assert "括号" in msg
    assert "布尔" in msg


@pytest.mark.parametrize(
    "expr",
    [
        "((close > open) & (volume > 0)) | (close < low)",
        "(close > open) & (volume > 0) | (close < low)",
        "~((close > open) & (volume > 0))",
        "~(close > open)",
        "((close > open))",
        "(close > open) & ~(volume > 0)",
        "~(close > open) | (volume > 0)",
        "count(close > open, volume > 0) >= 1",
        "count((close > open) & (volume > 0), 1 == 1) >= 1",
        "count(close > open) >= 0",
    ],
)
def test_valid_parenthesized_boolean_forms_are_accepted(expr: str) -> None:
    parsed = parse_entry_condition(expr)
    assert parsed.kind == "condition"
    assert parsed.lookback == 0
    ev = parsed.evaluate(_columns(6))
    assert ev.values.shape == (6,)
    assert ev.values.dtype == np.bool_
    assert not ev.nonfinite.any()


@pytest.mark.parametrize(
    ("expr", "needle"),
    [
        ("close > open and volume > 0", "&"),
        ("close > open or volume > 0", "|"),
        ("True and False", "&"),
        ("True or False", "|"),
        ("not (close > open)", "~"),
        ("not True", "~"),
    ],
)
def test_python_and_or_not_are_rejected_with_operator_hint(expr: str, needle: str) -> None:
    with pytest.raises(ValueError) as ei:
        parse_entry_condition(expr, path="buy_condition[0]")
    msg = str(ei.value)
    assert "buy_condition[0]" in msg and expr in msg
    assert "不支持" in msg or "不允许" in msg
    assert needle in msg


@pytest.mark.parametrize(
    ("expr", "needle"),
    [
        ("close.real > 0", "属性"),
        ("close[0] > 0", "下标"),
        ("lambda: 1", "lambda"),
        ("[close, open] == [close, open]", "容器"),
        ("{close}", "容器"),
        ("{'a': close}", "容器"),
        ("(x := close) > 0", "赋值"),
        ("(close if open else low) > 0", "条件表达式"),
        ("close ** 2 > 0", "**"),
        ("close % 2 == 0", "%"),
        ("close // 2 > 0", "//"),
        ("close ^ open > 0", "^"),
        ("close << 1 > 0", "<<"),
        ("close @ open", "@"),
        ("close is open", "is"),
        ("close in [1, 2]", "in"),
        ("'close' > 0", "常量"),
        ("None == None", "常量"),
        ("f'{close}' > ''", "f-string"),
        ("max(*[close, open]) > 0", "解包"),
        ("open(close) > 0", "未知函数"),
        ("eval('1') > 0", "未知函数"),
        ("exec('1')", "未知函数"),
        ("__import__('os')", "未知函数"),
        ("getattr(close, 'x') > 0", "未知函数"),
        ("globals() > 0", "未知函数"),
        ("close.upper() > ''", "属性"),
        ("close > open; 1", "语法错误"),
        ("await close", "Await"),
    ],
)
def test_unsupported_syntax_and_security_escapes_rejected(expr: str, needle: str) -> None:
    with pytest.raises(ValueError) as ei:
        parse_entry_condition(expr, path="buy_condition[0]")
    msg = str(ei.value)
    assert "buy_condition[0]" in msg
    assert expr in msg
    assert needle in msg, f"{needle!r} not in {msg!r}"


def test_unknown_column_and_function_messages_include_allowed_sets() -> None:
    with pytest.raises(ValueError) as ei:
        parse_entry_condition("foo > 0", path="buy_condition[0]")
    msg = str(ei.value)
    assert "buy_condition[0]" in msg and "foo > 0" in msg
    assert "未知列" in msg and "foo" in msg
    for col in ENTRY_COLUMNS:
        assert col in msg

    with pytest.raises(ValueError) as ei:
        parse_entry_condition("sma(close, 5) > 0", path="buy_condition[0]")
    msg = str(ei.value)
    assert "buy_condition[0]" in msg and "sma(close, 5) > 0" in msg
    assert "未知函数" in msg and "sma" in msg
    for fn in FUNCTIONS:
        assert fn in msg

    with pytest.raises(ValueError) as ei:
        parse_price("foo * 2", path="take_profit.price")
    msg = str(ei.value)
    assert "foo" in msg and "entry_price" in msg and "open" in msg and "prev_close" in msg
    assert "price" in msg

    # stop_loss 的未知列提示必须包含 entry_price / holding_days（stop_loss 允许集合）
    with pytest.raises(ValueError) as ei:
        parse_stop_loss("nope > 0", path="stop_loss[0]")
    msg = str(ei.value)
    assert "nope" in msg and "stop_loss[0]" in msg
    for col in STOP_COLUMNS:
        assert col in msg


@pytest.mark.parametrize(
    ("expr", "needles"),
    [
        ("ma(close) > 0", ("ma", "参数")),
        ("ma(close, 5, 1) > 0", ("ma", "参数")),
        ("ma(close, 0) > 0", ("ma", "1..1000")),
        ("ma(close, -1) > 0", ("ma", "整数常量", "1..1000")),
        ("ma(close, 1.5) > 0", ("ma", "整数常量")),
        ("ma(close, 5.0) > 0", ("ma", "整数常量")),
        ("ma(close, True) > 0", ("ma", "整数常量")),
        ("ma(close, 2 + 3) > 0", ("ma", "整数常量")),
        ('ma(close, "5") > 0', ("ma", "整数常量")),
        ("ma(close, close) > 0", ("ma", "整数常量")),
        ("ma(close, 1001) > 0", ("ma", "1..1000")),
        ("ema(close, 0) > 0", ("ema", "1..1000")),
        ("highest(close, 0) > 0", ("highest", "1..1000")),
        ("lowest(close, 1.0) > 0", ("lowest", "整数常量")),
        ("rsi(close, 0) > 50", ("rsi", "1..1000")),
        ("rsi(close, 1001) > 50", ("rsi", "1..1000")),
        ("atr(0) > 0", ("atr", "1..1000")),
        ("atr(1.5) > 0", ("atr", "整数常量")),
        ("atr(close, 3) > 0", ("atr", "参数")),
        ("atr() > 0", ("atr", "参数")),
        ("std(close, 1) > 0", ("std", "2..1000")),
        ("std(close, 0) > 0", ("std", "2..1000")),
        ("std(close, 1001) > 0", ("std", "2..1000")),
        ("std(close, 2.0) > 0", ("std", "整数常量")),
        ("std(close) > 0", ("std", "参数")),
        ("shift(close, -1) > 0", ("shift", "0..1000")),
        ("shift(close, 1.0) > 0", ("shift", "整数常量")),
        ("shift(close, True) > 0", ("shift", "整数常量")),
        ("shift(close, 2 + 1) > 0", ("shift", "整数常量")),
        ("shift(close, 1001) > 0", ("shift", "0..1000")),
        ("shift(close) > 0", ("shift", "参数")),
        ("abs() > 0", ("abs", "参数")),
        ("abs(close, 1) > 0", ("abs", "参数")),
        ("min(close) > 0", ("min", "至少", "2")),
        ("max(close) > 0", ("max", "至少", "2")),
        ("count() >= 1", ("count", "至少")),
    ],
)
def test_function_arity_and_window_parameter_errors(expr: str, needles: tuple[str, ...]) -> None:
    with pytest.raises(ValueError) as ei:
        parse_entry_condition(expr, path="buy_condition[0]")
    msg = str(ei.value)
    assert "buy_condition[0]" in msg
    assert expr in msg
    for needle in needles:
        assert needle in msg, f"{needle!r} not in {msg!r}"


@pytest.mark.parametrize(
    ("expr", "needles"),
    [
        ("ma(close > open, 2) > 0", ("ma", "数值")),
        ("ema(close > open, 2) > 0", ("ema", "数值")),
        ("rsi(close > open, 2) > 0", ("rsi", "数值")),
        ("std(close > open, 2) > 0", ("std", "数值")),
        ("highest(close > open, 2) > 0", ("highest", "数值")),
        ("lowest(close > open, 2) > 0", ("lowest", "数值")),
        ("shift(close > open, 1) > 0", ("shift", "数值")),
        ("abs(close > open) > 0", ("abs", "数值")),
        ("min(close, 1 == 1) > 0", ("min", "数值")),
        ("max(1 == 1, close) > 0", ("max", "数值")),
        ("count(close) >= 1", ("count", "布尔")),
        ("count(close > open, 1) >= 1", ("count", "布尔")),
    ],
)
def test_function_argument_type_errors(expr: str, needles: tuple[str, ...]) -> None:
    with pytest.raises(ValueError) as ei:
        parse_entry_condition(expr, path="buy_condition[0]")
    msg = str(ei.value)
    assert "buy_condition[0]" in msg and expr in msg
    for needle in needles:
        assert needle in msg, f"{needle!r} not in {msg!r}"


def test_count_accepts_boolean_literals_only_in_boolean_positions() -> None:
    ev = parse_entry_condition("count(1 == 1, True) >= 1").evaluate({}, length=2)
    assert ev.values.tolist() == [True, True]
    assert not ev.nonfinite.any()


@pytest.mark.parametrize(
    "expr",
    [
        "True + 1 > 0",
        "close > True",
        "ma(True, 2) > 0",
        "abs(False) > 0",
        "count(1 == 1) + True > 0",
        "1 == True",
        "min(close, False) > 0",
        "True > False",
        "close + (volume > 0) > 0",
    ],
)
def test_booleans_cannot_be_used_as_numbers(expr: str) -> None:
    with pytest.raises(ValueError) as ei:
        parse_entry_condition(expr, path="buy_condition[0]")
    msg = str(ei.value)
    assert "buy_condition[0]" in msg and expr in msg
    assert "布尔" in msg


@pytest.mark.parametrize(
    ("expr", "needle"),
    [
        ("1e400 > 0", "有限"),
        ("1" + "0" * 309 + " > 0", "有限"),
        ("-1e400 > 0", "有限"),
    ],
)
def test_nonfinite_numeric_literals_are_rejected(expr: str, needle: str) -> None:
    with pytest.raises(ValueError) as ei:
        parse_entry_condition(expr, path="buy_condition[0]")
    msg = str(ei.value)
    assert "buy_condition[0]" in msg and expr in msg
    assert "常量" in msg and needle in msg


@pytest.mark.parametrize("bad", ["", "   ", "\n\t", None, 123, 4.5, True, ["close > open"], {"a": 1}, b"close > open"])
def test_non_string_or_empty_expression_rejected(bad: object) -> None:
    with pytest.raises(ValueError) as ei:
        parse_entry_condition(bad, path="buy_condition[0]")  # type: ignore[arg-type]
    msg = str(ei.value)
    assert "buy_condition[0]" in msg
    assert "表达式" in msg
    if isinstance(bad, str):
        assert "不能为空" in msg
        assert repr(bad) in msg


@pytest.mark.parametrize(
    "expr",
    ["close >", "close > open)", "(close > open", "close open", "close > open; 1", "import os", "close > open @"],
)
def test_syntax_errors_include_path_and_expression(expr: str) -> None:
    with pytest.raises(ValueError) as ei:
        parse_entry_condition(expr, path="buy_condition[0]")
    msg = str(ei.value)
    assert "buy_condition[0]" in msg
    assert expr in msg
    assert "语法错误" in msg


def test_error_messages_point_to_offending_token_position() -> None:
    with pytest.raises(ValueError) as ei:
        parse_entry_condition("close > missing_col", path="buy_condition[0]")
    msg = str(ei.value)
    assert "missing_col" in msg
    assert "第 9 列" in msg

    with pytest.raises(ValueError) as ei:
        parse_entry_condition("(close > open) & foo(close)", path="buy_condition[0]")
    msg = str(ei.value)
    assert "foo" in msg
    assert "第 18 列" in msg

    with pytest.raises(ValueError) as ei:
        parse_entry_condition("close.real > 0", path="buy_condition[0]")
    msg = str(ei.value)
    assert "close.real" in msg
    assert "第 1 列" in msg


def test_stop_loss_and_price_parse_errors_include_paths() -> None:
    with pytest.raises(ValueError) as ei:
        parse_stop_loss("0 < holding_days < 3", path="stop_loss[2]")
    msg = str(ei.value)
    assert "stop_loss[2]" in msg and "0 < holding_days < 3" in msg and "链式" in msg

    with pytest.raises(ValueError) as ei:
        parse_price("close * 2", path="close_condition.price")
    msg = str(ei.value)
    assert "close_condition.price" in msg and "close * 2" in msg and "close" in msg

    with pytest.raises(ValueError) as ei:
        parse_price("ma(open, 2)", path="take_profit.price")
    msg = str(ei.value)
    assert "take_profit.price" in msg and "ma(open, 2)" in msg and "函数" in msg


def test_no_eval_or_exec_is_ever_called(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def forbidden(*args: object, **kwargs: object) -> object:
        calls.append("eval/exec")
        raise AssertionError("安全表达式引擎不得调用 eval/exec")

    monkeypatch.setattr(builtins, "eval", forbidden)
    monkeypatch.setattr(builtins, "exec", forbidden)

    parsed = parse_entry_condition(
        "(close > open) & (rsi(close, 3) > 50) & (1 == 1) & (count(close > open, True) >= 1)"
    )
    ev = parsed.evaluate(_columns(12))
    assert ev.values.shape == (12,)
    assert parse_price("entry_price * 1.1").evaluate({"entry_price": 10.0}, length=2).values.tolist() == [11.0, 11.0]
    for bad in ("__import__('os')", "eval('1')", "exec('1')", "close.__class__", "(lambda: 1)()"):
        with pytest.raises(ValueError):
            parse_entry_condition(bad)
    assert calls == []


def test_parse_does_not_execute_code_with_side_effects() -> None:
    # 若实现误用 eval，这些表达式会在求值/求值前触发副作用；这里只应报 ValueError。
    with pytest.raises(ValueError):
        parse_entry_condition("open('definitely_missing_file_should_not_be_opened')")
    with pytest.raises(ValueError):
        parse_entry_condition("__import__('os').system('echo should_not_run')")
    with pytest.raises(ValueError):
        parse_entry_condition("(lambda: 1)()")


# --------------------------------------------------------------------------- performance


def test_large_window_lookback_and_evaluation() -> None:
    n = 1500
    cols = _columns(n)
    parsed = parse_entry_condition("ma(close, 1000) > 0")
    assert parsed.lookback == 999
    ev = parsed.evaluate(cols)
    assert ev.ready[:999].sum() == 0
    assert ev.ready[999:].all()
    assert ev.values[:999].sum() == 0
    assert ev.values[999:].all()
    assert not ev.nonfinite.any()


def test_vectorized_evaluation_on_3000_rows_is_fast() -> None:
    rng = np.random.default_rng(20261221)
    n = 3000
    ret = rng.normal(0.0, 0.01, n)
    close = 20.0 * np.exp(np.cumsum(ret))
    open_ = close * (1.0 + rng.normal(0.0, 0.002, n))
    high = np.maximum(open_, close) * (1.0 + np.abs(rng.normal(0.0, 0.004, n)))
    low = np.minimum(open_, close) * (1.0 - np.abs(rng.normal(0.0, 0.004, n)))
    volume = 1_000_000.0 * (1.0 + rng.random(n))
    prev_close = np.empty(n, dtype=np.float64)
    prev_close[0] = np.nan
    prev_close[1:] = close[:-1]
    cols = {
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "prev_close": prev_close,
    }
    expr = (
        "(ma(close, 20) > ma(close, 60)) & (rsi(close, 14) > 40) & (atr(14) > 0.05)"
        " & (std(close, 20) > 0) & (highest(close, 20) >= close) & (lowest(close, 20) <= close)"
        " & (ema(close, 10) > 0) & (shift(close, 1) < close * 1.1)"
        " & (count(close > open, volume > ma(volume, 20)) >= 1)"
        " & (abs(close - open) >= 0) & (min(close, open) > 0) & (max(close, open) < 1e6)"
    )
    parsed = parse_entry_condition(expr)
    assert parsed.lookback == 59  # max(ma60->59, rsi14->14, atr14->14, ma20->19, std20->19, highest/lowest->19)
    start = time.perf_counter()
    ev = parsed.evaluate(cols)
    ev = parsed.evaluate(cols)
    ev = parsed.evaluate(cols)
    elapsed = time.perf_counter() - start
    assert ev.values.shape == (n,)
    assert ev.values.dtype == np.bool_ and ev.ready.dtype == np.bool_
    assert not ev.ready[:59].any()
    assert ev.ready[59:].all()
    assert not ev.nonfinite.any()
    # 3 次求值共含 14 个函数/指标调用（10 个窗口/指标 + count/abs/min/max）；
    # 若逐行 Python 循环会远超该阈值。阈值宽松以免 CI 抖动。
    assert elapsed < 8.0, f"3000 行 × 3 次求值耗时 {elapsed:.2f}s，疑似未向量化"
