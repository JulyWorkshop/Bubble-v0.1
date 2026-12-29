"""bubble.signal 的单元测试：SignalSpec 校验、受限表达式求值与目标持仓状态机。

验收重点（docs/superpowers/plans/phase1-briefs/task-3-brief.md）：
  - SignalSpec JSON 顶层白名单、必填/可选键、类型、止盈价别名与 formula 一致性；
  - 受限表达式语言：AST 白名单、缺列点名、白名单函数语义、amplitude_target 口径；
  - evaluate_signals：warmup 推断与 NaN 校验、market/breadth 合并、目标持仓状态机、
    价格列按需输出、不修改输入 df。
"""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError, replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from bubble import signal as signal_module
from bubble.formula import (
    EXISTING_DEPENDENCIES,
    EXTERNAL_DEPENDENCIES,
    validate_formula,
)
from bubble.signal import (
    ALLOWED_COLUMNS,
    ALLOWED_FUNCTIONS,
    PROJECT_ROOT,
    SIGNAL_SPEC_KEYS,
    SignalSpec,
    evaluate_expression,
    evaluate_signals,
    load_signal_spec,
)

_REQUIRED_SIGNAL_KEYS = (
    "name",
    "entry_timing",
    "signal_depends_on_close",
    "entry",
    "exit",
    "stop_loss",
    "take_profit",
    "unevaluated_rules",
)


# --------------------------------------------------------------- helpers


def _spec_dict(**overrides) -> dict:
    """最小合法 SignalSpec JSON 字典；各测试只改/删待验证的键。"""
    data = {
        "name": "测试策略",
        "formula": None,
        "entry_timing": "收盘",
        "signal_depends_on_close": True,
        "entry": ["close > ma(close, 2)"],
        "exit": [],
        "stop_loss": [],
        "take_profit": {"condition": "high >= close", "price": "close * 1.05"},
        "take_profit_price": None,
        "stop_loss_price": None,
        "unevaluated_rules": [],
        "notes": "测试用信号",
    }
    data.update(overrides)
    return data


def _write_json(tmp_path: Path, name: str, data, *, encoding: str = "utf-8") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(data, ensure_ascii=False), encoding=encoding)
    return path


def _make_spec(**overrides) -> SignalSpec:
    kwargs = dict(
        name="测试策略",
        formula=None,
        entry_timing="收盘",
        signal_depends_on_close=True,
        entry=("close > ma(close, 2)",),
        exit=(),
        stop_loss=(),
        take_profit_condition="close < 0",
        take_profit_price=None,
        stop_loss_price=None,
        unevaluated_rules=(),
        notes="",
    )
    kwargs.update(overrides)
    return SignalSpec(**kwargs)


def _make_df(closes, *, open_=None, high=None, low=None, dates=None, **extra) -> pd.DataFrame:
    n = len(closes)
    if dates is None:
        dates = pd.date_range("2025-01-01", periods=n, freq="D")
    data = {
        "date": pd.Series(pd.to_datetime(list(dates))),
        "open": pd.Series(list(open_ if open_ is not None else closes), dtype=float),
        "high": pd.Series(list(high if high is not None else closes), dtype=float),
        "low": pd.Series(list(low if low is not None else closes), dtype=float),
        "close": pd.Series(list(closes), dtype=float),
    }
    for key, value in extra.items():
        data[key] = value if isinstance(value, pd.Series) else pd.Series(value)
    return pd.DataFrame(data)


def _cols(**overrides) -> dict[str, pd.Series]:
    base = {
        "open": pd.Series([10.0, 10.5, 11.0, 11.5, 12.0]),
        "high": pd.Series([10.5, 11.0, 11.5, 12.0, 12.5]),
        "low": pd.Series([9.5, 10.0, 10.5, 11.0, 11.5]),
        "close": pd.Series([1.0, 2.0, 3.0, 4.0, 5.0]),
        "volume": pd.Series([100.0] * 5),
    }
    base.update(overrides)
    return base


def _numeric_price_column(expr: str, cols: dict[str, pd.Series]) -> np.ndarray:
    """借助 evaluate_signals 的 stop_loss_price 数值列取出表达式的精确数值。"""
    df = pd.DataFrame(
        {
            "date": pd.date_range("2025-01-01", periods=len(cols["close"]), freq="D"),
            "open": cols["open"].to_numpy(dtype=float),
            "high": cols["high"].to_numpy(dtype=float),
            "low": cols["low"].to_numpy(dtype=float),
            "close": cols["close"].to_numpy(dtype=float),
        }
    )
    spec = _make_spec(entry=("close > 0",), stop_loss_price=expr)
    out = evaluate_signals(df, spec)
    return out["stop_loss_price"].to_numpy(dtype=float)


def _formula_dict(**overrides) -> dict:
    data = {
        "开仓前提": "大盘收盘价站上 MA5",
        "买入条件": "MA30 向上",
        "止损条件": "收盘跌破 MA30",
        "平仓条件": "次日未冲高保本出局",
        "止盈条件": "开盘价 + 估算振幅",
        "entry_timing": "收盘",
        "signal_depends_on_close": True,
        "calibration": {},
        "data_dependencies": list(EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES),
    }
    data.update(overrides)
    return data


def _amplitude_columns() -> dict[str, pd.Series]:
    """12 行合成振幅数据。

    amp[i] = (high - low) / prev_close = 0.1*(i+1) / 10 = 0.01*(i+1)；
    open = 10，故挂单价 = 10 * (1 + base)。
    volume 前 6 日为 100、第 6 日（0-based）为 1000（放量日，应被剔除），
    第 7..10 日为 -100（合成负值，仅用于触发「窗口内全部为放量日」分支：
    mult=1.5 且成交量为正时，中位数所在日必 <= 1.5*中位数，该分支数学上不可达；
    负中位数 -100 使阈值 -150，窗口内全部 7 日都 > -150 → 退回全部 7 日 median）。
    """
    n = 12
    high = [10.0 + 0.1 * (i + 1) for i in range(n)]
    low = [10.0] * n
    open_ = [10.0] * n
    prev_close = [10.0] * n
    close = [10.0 + 0.1 * (i + 1) for i in range(n)]
    volume = [
        100.0,
        100.0,
        100.0,
        100.0,
        100.0,
        100.0,
        1000.0,
        -100.0,
        -100.0,
        -100.0,
        -100.0,
        100.0,
    ]
    return {
        "open": pd.Series(open_),
        "high": pd.Series(high),
        "low": pd.Series(low),
        "close": pd.Series(close),
        "prev_close": pd.Series(prev_close),
        "volume": pd.Series(volume),
    }


def _amplitude_df() -> pd.DataFrame:
    cols = _amplitude_columns()
    return pd.DataFrame(
        {
            "date": pd.date_range("2025-03-01", periods=12, freq="D"),
            "open": cols["open"],
            "high": cols["high"],
            "low": cols["low"],
            "close": cols["close"],
            "volume": cols["volume"],
            "prev_close": cols["prev_close"],
        }
    )


# --------------------------------------------------------- constants / spec


def test_constants():
    assert PROJECT_ROOT == Path(__file__).resolve().parent.parent
    assert ALLOWED_COLUMNS == (
        "open",
        "high",
        "low",
        "close",
        "volume",
        "prev_close",
        "market_close",
        "up_count",
        "limit_down_count",
    )
    assert ALLOWED_FUNCTIONS == (
        "ma",
        "ema",
        "shift",
        "count",
        "abs",
        "min",
        "max",
        "amplitude_target",
    )
    assert len(SIGNAL_SPEC_KEYS) == 12
    assert set(SIGNAL_SPEC_KEYS) == {
        "name",
        "formula",
        "entry_timing",
        "signal_depends_on_close",
        "entry",
        "exit",
        "stop_loss",
        "take_profit",
        "take_profit_price",
        "stop_loss_price",
        "unevaluated_rules",
        "notes",
    }


def test_signal_spec_minimal_valid(tmp_path):
    """无 formula 的最小 JSON 可加载，字段与 JSON 一致（含止盈别名与默认值）。"""
    data = {
        "name": "测试策略",
        "entry_timing": "收盘",
        "signal_depends_on_close": True,
        "entry": ["close > ma(close, 2)", "close > open"],
        "exit": ["close < ma(close, 2)"],
        "stop_loss": [],
        "take_profit": {"condition": "high >= close * 1.05", "price": "close * 1.05"},
        "unevaluated_rules": ["未评估规则一"],
    }
    path = _write_json(tmp_path, "minimal.signal.json", data)
    spec = load_signal_spec(path)
    assert isinstance(spec, SignalSpec)
    assert spec.name == "测试策略"
    assert spec.formula is None
    assert spec.entry_timing == "收盘"
    assert spec.signal_depends_on_close is True
    assert spec.entry == ("close > ma(close, 2)", "close > open")
    assert spec.exit == ("close < ma(close, 2)",)
    assert spec.stop_loss == ()
    assert spec.take_profit_condition == "high >= close * 1.05"
    assert spec.take_profit_price == "close * 1.05"
    assert spec.stop_loss_price is None
    assert spec.unevaluated_rules == ("未评估规则一",)
    assert spec.notes == ""
    with pytest.raises(FrozenInstanceError):
        spec.name = "改名"  # type: ignore[misc]


def test_signal_spec_loads_utf8_bom(tmp_path):
    path = _write_json(tmp_path, "bom.signal.json", _spec_dict(), encoding="utf-8-sig")
    spec = load_signal_spec(path)
    assert spec.name == "测试策略"
    assert spec.notes == "测试用信号"


def test_signal_spec_take_profit_price_alias(tmp_path):
    # 顶层优先：只给顶层 take_profit_price
    data = _spec_dict(take_profit={"condition": "high >= close"}, take_profit_price="close * 1.1")
    spec = load_signal_spec(_write_json(tmp_path, "top.signal.json", data))
    assert spec.take_profit_condition == "high >= close"
    assert spec.take_profit_price == "close * 1.1"

    # 两处都给且一致 → 允许
    data = _spec_dict(
        take_profit={"condition": "high >= close * 1.1", "price": "close * 1.1"},
        take_profit_price="close * 1.1",
    )
    spec = load_signal_spec(_write_json(tmp_path, "same.signal.json", data))
    assert spec.take_profit_price == "close * 1.1"

    # 两处都给但不同 → ValueError 点名两键
    data = _spec_dict(
        take_profit={"condition": "high >= close * 1.1", "price": "close * 1.1"},
        take_profit_price="close * 1.2",
    )
    with pytest.raises(ValueError) as excinfo:
        load_signal_spec(_write_json(tmp_path, "diff.signal.json", data))
    msg = str(excinfo.value)
    assert "take_profit_price" in msg
    assert "take_profit.price" in msg

    # 两处都 None / 缺省 → None
    data = _spec_dict(take_profit={"condition": "high >= close"}, take_profit_price=None)
    spec = load_signal_spec(_write_json(tmp_path, "none.signal.json", data))
    assert spec.take_profit_price is None


@pytest.mark.parametrize("key", _REQUIRED_SIGNAL_KEYS)
def test_signal_spec_missing_key_raises(tmp_path, key):
    data = _spec_dict()
    del data[key]
    path = _write_json(tmp_path, f"missing_{key}.json", data)
    with pytest.raises(ValueError) as excinfo:
        load_signal_spec(path)
    assert key in str(excinfo.value)


def test_signal_spec_take_profit_missing_condition_raises(tmp_path):
    data = _spec_dict(take_profit={"price": "close * 1.05"})
    with pytest.raises(ValueError) as excinfo:
        load_signal_spec(_write_json(tmp_path, "no_condition.json", data))
    assert "condition" in str(excinfo.value)


def test_signal_spec_unknown_key_raises(tmp_path):
    data = _spec_dict(extra_key=1)
    with pytest.raises(ValueError) as excinfo:
        load_signal_spec(_write_json(tmp_path, "unknown.json", data))
    assert "extra_key" in str(excinfo.value)

    data = _spec_dict(take_profit={"condition": "high >= close", "extra": "x"})
    with pytest.raises(ValueError) as excinfo:
        load_signal_spec(_write_json(tmp_path, "unknown_inner.json", data))
    assert "extra" in str(excinfo.value)


_BAD_TYPE_CASES = [
    ({"name": ""}, "name"),
    ({"name": "   "}, "name"),
    ({"name": 123}, "name"),
    ({"formula": 5}, "formula"),
    ({"formula": ""}, "formula"),
    ({"entry_timing": "尾盘"}, "entry_timing"),
    ({"entry_timing": "次日开盘"}, "entry_timing"),
    ({"entry_timing": "尾盘成交"}, "entry_timing"),
    ({"entry_timing": 123}, "entry_timing"),
    ({"entry_timing": True}, "entry_timing"),
    ({"signal_depends_on_close": 1}, "signal_depends_on_close"),
    ({"signal_depends_on_close": "true"}, "signal_depends_on_close"),
    ({"signal_depends_on_close": None}, "signal_depends_on_close"),
    ({"entry": "close > 1"}, "entry"),
    ({"entry": []}, "entry"),
    ({"entry": ["close > 1", 3]}, "entry"),
    ({"entry": ["close > 1", ""]}, "entry"),
    ({"exit": "close < 1"}, "exit"),
    ({"exit": [1]}, "exit"),
    ({"exit": [""]}, "exit"),
    ({"stop_loss": "close < 1"}, "stop_loss"),
    ({"stop_loss": [""]}, "stop_loss"),
    ({"take_profit": "high > close"}, "take_profit"),
    ({"take_profit": ["high > close"]}, "take_profit"),
    ({"take_profit": {"price": "close"}}, "condition"),
    ({"take_profit": {"condition": ""}}, "condition"),
    ({"take_profit": {"condition": 1}}, "condition"),
    ({"take_profit": {"condition": "high > close", "price": 5}}, "price"),
    ({"take_profit_price": 5}, "take_profit_price"),
    ({"take_profit_price": ""}, "take_profit_price"),
    ({"stop_loss_price": 5}, "stop_loss_price"),
    ({"stop_loss_price": ""}, "stop_loss_price"),
    ({"unevaluated_rules": "rule"}, "unevaluated_rules"),
    ({"unevaluated_rules": [1]}, "unevaluated_rules"),
    ({"unevaluated_rules": [""]}, "unevaluated_rules"),
    ({"notes": 5}, "notes"),
]


@pytest.mark.parametrize("overrides,expected", _BAD_TYPE_CASES)
def test_signal_spec_bad_types_raise(tmp_path, overrides, expected):
    data = _spec_dict(**overrides)
    path = _write_json(tmp_path, "bad_type.json", data)
    with pytest.raises(ValueError) as excinfo:
        load_signal_spec(path)
    assert expected in str(excinfo.value)


def test_signal_spec_invalid_file_and_path(tmp_path):
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        load_signal_spec(bad_json)

    non_mapping = _write_json(tmp_path, "list.json", [1, 2, 3])
    with pytest.raises(ValueError):
        load_signal_spec(non_mapping)

    with pytest.raises(ValueError):
        load_signal_spec(123)  # type: ignore[arg-type]


def test_signal_spec_formula_mismatch_raises(tmp_path, monkeypatch):
    # 合法公式（validate_formula 通过）作为对照
    assert validate_formula(_formula_dict()).entry_timing == "收盘"
    formula_path = _write_json(tmp_path, "formula.json", _formula_dict())

    spec_data = _spec_dict(
        formula=str(formula_path),
        entry_timing="收盘",
        signal_depends_on_close=True,
    )
    spec = load_signal_spec(_write_json(tmp_path, "match.signal.json", spec_data))
    assert spec.formula == str(formula_path)

    # 旧 timing 已不被 validate_formula 接受；用合法公式的不可变副本伪造
    # entry_timing="尾盘"，验证 signal 层的逐字一致性检查仍会拦截不一致。
    real_loader = signal_module.load_formula
    mismatched = replace(validate_formula(_formula_dict()), entry_timing="尾盘")
    monkeypatch.setattr(signal_module, "load_formula", lambda path: mismatched)
    try:
        data = _spec_dict(
            formula=str(formula_path),
            entry_timing="收盘",
            signal_depends_on_close=True,
        )
        with pytest.raises(ValueError) as excinfo:
            load_signal_spec(
                _write_json(tmp_path, "timing_mismatch.signal.json", data)
            )
        assert "entry_timing" in str(excinfo.value)
    finally:
        monkeypatch.setattr(signal_module, "load_formula", real_loader)

    # 公式 signal_depends_on_close 不同
    other_flag = _write_json(
        tmp_path,
        "formula_flag.json",
        _formula_dict(signal_depends_on_close=False),
    )
    data = _spec_dict(
        formula=str(other_flag),
        entry_timing="收盘",
        signal_depends_on_close=True,
    )
    with pytest.raises(ValueError) as excinfo:
        load_signal_spec(_write_json(tmp_path, "flag_mismatch.signal.json", data))
    assert "signal_depends_on_close" in str(excinfo.value)

    # 相对路径按 PROJECT_ROOT 解析
    sub = tmp_path / "sub"
    sub.mkdir()
    rel_formula = _write_json(sub, "rel_formula.json", _formula_dict())
    monkeypatch.setattr(signal_module, "PROJECT_ROOT", tmp_path)
    data = _spec_dict(formula="sub/rel_formula.json")
    spec = load_signal_spec(_write_json(tmp_path, "rel.signal.json", data))
    assert spec.formula == "sub/rel_formula.json"
    assert rel_formula.is_file()

    # formula 文件不存在 → ValueError 点名 formula
    data = _spec_dict(formula="sub/not_exist.json")
    with pytest.raises(ValueError) as excinfo:
        load_signal_spec(_write_json(tmp_path, "missing_formula.signal.json", data))
    assert "formula" in str(excinfo.value)


def test_signal_spec_formula_invalid_content_raises(tmp_path):
    bad_formula = _write_json(tmp_path, "bad_formula.json", {"开仓前提": "缺其余字段"})
    data = _spec_dict(formula=str(bad_formula))
    with pytest.raises(ValueError) as excinfo:
        load_signal_spec(_write_json(tmp_path, "bad_formula.signal.json", data))
    assert "formula" in str(excinfo.value)


def test_signal_spec_direct_construction_validates():
    spec = _make_spec(entry=["close > 1"])
    assert spec.entry == ("close > 1",)
    with pytest.raises(ValueError):
        _make_spec(entry=())
    for bad_timing in ("尾盘", "次日开盘", "尾盘成交"):
        with pytest.raises(ValueError):
            _make_spec(entry_timing=bad_timing)
    with pytest.raises(ValueError):
        _make_spec(signal_depends_on_close=1)
    with pytest.raises(ValueError):
        _make_spec(take_profit_condition="")
    with pytest.raises(ValueError):
        _make_spec(name="")


# -------------------------------------------------------------- expressions


@pytest.mark.parametrize(
    "expr",
    [
        "__import__('os')",
        "close.__class__",
        "close[0]",
        "(close > 1) and (close < 2)",
        "lambda x: x",
        "[x for x in close]",
        "close if close > 1 else open",
        "close ** 2",
        "close // 2",
        "close % 2",
        "close @ close",
        "close in [1, 2]",
        "(close > 1) or (close < 0)",
    ],
)
def test_expression_rejects_unsafe_ast(expr):
    with pytest.raises(ValueError) as excinfo:
        evaluate_expression(expr, _cols())
    assert expr in str(excinfo.value)


@pytest.mark.parametrize("expr", ["close + 1", "ma(close, 3)"])
def test_expression_requires_boolean_series(expr):
    with pytest.raises(ValueError) as excinfo:
        evaluate_expression(expr, _cols())
    msg = str(excinfo.value)
    assert expr in msg
    assert "dtype" in msg


def test_expression_missing_column_names_both():
    with pytest.raises(ValueError) as excinfo:
        evaluate_expression("foo > 1", _cols())
    msg = str(excinfo.value)
    assert "foo" in msg
    assert "foo > 1" in msg

    cols = _cols()
    del cols["close"]
    with pytest.raises(ValueError) as excinfo:
        evaluate_expression("close > 1", cols)
    msg = str(excinfo.value)
    assert "close" in msg
    assert "close > 1" in msg


def test_expression_amplitude_target_missing_volume_names_both():
    cols = _cols()
    del cols["volume"]
    expr = "amplitude_target(7, 1.5) > 0"
    with pytest.raises(ValueError) as excinfo:
        evaluate_expression(expr, cols)
    msg = str(excinfo.value)
    assert "volume" in msg
    assert expr in msg


def test_expression_functions_semantics():
    cols = _cols()
    # ma: rolling(n, min_periods=n).mean()，不足窗口为 NaN（比较为 False）
    np.testing.assert_allclose(
        _numeric_price_column("ma(close, 2)", cols),
        [np.nan, 1.5, 2.5, 3.5, 4.5],
        equal_nan=True,
    )
    # ema: ewm(span=n, adjust=False).mean()
    np.testing.assert_allclose(
        _numeric_price_column("ema(close, 3)", cols),
        [1.0, 1.5, 2.25, 3.125, 4.0625],
    )
    # shift: 非负整数位移
    np.testing.assert_allclose(
        _numeric_price_column("shift(close, 2)", cols),
        [np.nan, np.nan, 1.0, 2.0, 3.0],
        equal_nan=True,
    )
    np.testing.assert_allclose(
        _numeric_price_column("shift(close, 0)", cols),
        [1.0, 2.0, 3.0, 4.0, 5.0],
    )
    # count: 逐行 True 个数
    np.testing.assert_allclose(
        _numeric_price_column("count([close > 2, close > 3])", cols),
        [0.0, 0.0, 1.0, 2.0, 2.0],
    )
    count_bool = evaluate_expression("count([close > 2, close > 3]) >= 2", cols)
    assert count_bool.dtype == bool
    assert count_bool.tolist() == [False, False, False, True, True]
    count_tuple = evaluate_expression("count((close > 2, close > 3)) == 1", cols)
    assert count_tuple.tolist() == [False, False, True, False, False]
    # abs
    np.testing.assert_allclose(
        _numeric_price_column("abs(close - 3)", cols),
        [2.0, 1.0, 0.0, 1.0, 2.0],
    )
    # min / max：>=2 参数逐元素
    np.testing.assert_allclose(
        _numeric_price_column("min(close, 3)", cols),
        [1.0, 2.0, 3.0, 3.0, 3.0],
    )
    np.testing.assert_allclose(
        _numeric_price_column("max(close, 3)", cols),
        [3.0, 3.0, 3.0, 4.0, 5.0],
    )
    np.testing.assert_allclose(
        _numeric_price_column("min(close, open, 4)", cols),
        [1.0, 2.0, 3.0, 4.0, 4.0],
    )
    np.testing.assert_allclose(
        _numeric_price_column("max(close, open, 11)", cols),
        [11.0, 11.0, 11.0, 11.5, 12.0],
    )


def test_expression_boolean_operators_and_comparisons():
    cols = _cols()
    assert evaluate_expression("(close > 1) & (close < 5)", cols).tolist() == [
        False,
        True,
        True,
        True,
        False,
    ]
    assert evaluate_expression("(close > 4) | (close < 2)", cols).tolist() == [
        True,
        False,
        False,
        False,
        True,
    ]
    assert evaluate_expression("~((close > 1) & (close < 5))", cols).tolist() == [
        True,
        False,
        False,
        False,
        True,
    ]
    assert evaluate_expression("not (close > 1)", cols).tolist() == [
        True,
        False,
        False,
        False,
        False,
    ]
    assert evaluate_expression("close != 2", cols).tolist() == [True, False, True, True, True]
    assert evaluate_expression("close <= 3", cols).tolist() == [True, True, True, False, False]
    assert evaluate_expression("close == 3", cols).tolist() == [False, False, True, False, False]
    assert evaluate_expression("close >= 4", cols).tolist() == [False, False, False, True, True]
    assert evaluate_expression("(close + open) > 12", cols).tolist() == [
        False,
        True,
        True,
        True,
        True,
    ]


def test_expression_nan_comparison_is_false():
    cols = {"close": pd.Series([np.nan, 2.0, 3.0])}
    assert evaluate_expression("close > 1", cols).tolist() == [False, True, True]
    assert evaluate_expression("close != 2", cols).tolist() == [False, False, True]
    assert evaluate_expression("close == 2", cols).tolist() == [False, True, False]
    assert evaluate_expression("close < 1", cols).tolist() == [False, False, False]


def test_expression_shift_negative_rejected():
    expr = "shift(close, -1) > 0"
    with pytest.raises(ValueError) as excinfo:
        evaluate_expression(expr, _cols())
    msg = str(excinfo.value)
    assert expr in msg
    assert "shift" in msg
    assert "-1" in msg


@pytest.mark.parametrize(
    "expr",
    [
        "count([]) == 0",
        "count(close > 1) == 1",
        "count([close > 1, 5]) == 1",
        "ma(close, 0) > 0",
        "ma(close, close) > 0",
        "ma(close, 2.5) > 0",
        "ema(close, -2) > 0",
        "shift(close, 1.5) > 0",
        "shift(close, close) > 0",
        "min(close) > 0",
        "max() > 0",
        "unknown_fn(close) > 0",
        "abs() > 0",
        "amplitude_target(7, 1.5, 2) > 0",
        "amplitude_target(0, 1.5) > 0",
        "amplitude_target(7, 0) > 0",
        "amplitude_target(7, -1.5) > 0",
        "amplitude_target(close, 1.5) > 0",
    ],
)
def test_expression_invalid_calls_raise(expr):
    with pytest.raises(ValueError) as excinfo:
        evaluate_expression(expr, _cols())
    assert expr in str(excinfo.value)


def test_expression_requires_str_and_mapping():
    with pytest.raises(ValueError):
        evaluate_expression("", _cols())
    with pytest.raises(ValueError):
        evaluate_expression(123, _cols())  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        evaluate_expression("close > 1", ["close"])  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        evaluate_expression("close > 1", {"close": [1.0, 2.0]})  # type: ignore[dict-item]


def test_expression_syntax_error_names_expression():
    expr = "close >"
    with pytest.raises(ValueError) as excinfo:
        evaluate_expression(expr, _cols())
    assert expr in str(excinfo.value)

    # 前后空白不影响解析
    assert evaluate_expression("  close > 1  ", _cols()).tolist() == [
        False,
        True,
        True,
        True,
        True,
    ]


# -------------------------------------------------------- amplitude_target


def test_amplitude_target_matches_default_formula():
    """12 行合成数据：前 7 行 NaN；第 7 行剔除 1 个放量日；第 11 行全放量日回退全部 7 日。"""
    df = _amplitude_df()
    spec = _make_spec(
        entry=("close > 0",),
        take_profit_condition="high >= amplitude_target(7, 1.5)",
        take_profit_price="amplitude_target(7, 1.5)",
    )
    out = evaluate_signals(df, spec)
    prices = out["take_profit_price"].to_numpy(dtype=float)
    assert np.isnan(prices[:7]).all()
    # 行 7：窗口 0..6，vol_med=100，剔除放量日行 6（1000），保留 amp 0.01..0.06 → 中位 0.035 → 10.35
    # 行 8：窗口 1..7，剔除行 6，保留 0.02,0.03,0.04,0.05,0.06,0.08 → 中位 0.045 → 10.45
    # 行 9：窗口 2..8，剔除行 6，保留 0.03,0.04,0.05,0.06,0.08,0.09 → 中位 0.055 → 10.55
    # 行 10：窗口 3..9，剔除行 6，保留 0.04,0.05,0.06,0.08,0.09,0.10 → 中位 0.07 → 10.7
    # 行 11：窗口 4..10 全部为放量日（中位 -100，阈值 -150）→ 回退全部 7 日 amp 中位 0.08 → 10.8
    np.testing.assert_allclose(
        prices[7:],
        [10.35, 10.45, 10.55, 10.7, 10.8],
        rtol=0,
        atol=1e-12,
    )


def test_amplitude_target_falls_back_to_close_shift_when_prev_close_missing():
    n = 8
    close = [10.0] * n
    high = [10.0 + 0.1 * (i + 1) for i in range(n)]
    low = [10.0] * n
    df = pd.DataFrame(
        {
            "date": pd.date_range("2025-02-01", periods=n, freq="D"),
            "open": [10.0] * n,
            "high": high,
            "low": low,
            "close": close,
            "volume": [100.0] * n,
        }
    )
    spec = _make_spec(
        entry=("close > 0",),
        take_profit_condition="high >= amplitude_target(7, 1.5)",
        take_profit_price="amplitude_target(7, 1.5)",
    )
    out = evaluate_signals(df, spec)
    prices = out["take_profit_price"].to_numpy(dtype=float)
    assert np.isnan(prices[:7]).all()
    # prev_close 缺失 → close.shift(1)：行 0 为 NaN（amp NaN 被中位数跳过），
    # 行 7 窗口 amp = [NaN, 0.02, 0.03, 0.04, 0.05, 0.06, 0.07] → 中位 (0.04+0.05)/2=0.045 → 10.45
    np.testing.assert_allclose(prices[7:], [10.0 * 1.045], rtol=0, atol=1e-12)


# --------------------------------------------------------- evaluate_signals


def test_evaluate_signals_state_machine():
    closes = [10.0, 10.2, 10.4, 11.0, 12.0, 9.0, 9.5, 10.0]
    df = _make_df(closes)
    original = df.copy(deep=True)
    spec = _make_spec(
        entry=("close > ma(close, 2)",),
        exit=("close < ma(close, 2)",),
        stop_loss=(),
        take_profit_condition="close < 0",
        take_profit_price=None,
        stop_loss_price=None,
    )
    out = evaluate_signals(df, spec)
    # 行 1 入场 → 持有至行 4；行 5 收盘跌破 MA2 离场；行 6 重新入场
    assert out["signal"].tolist() == [0, 1, 1, 1, 1, 0, 1, 1]
    assert pd.api.types.is_integer_dtype(out["signal"].dtype)
    assert set(out["signal"].unique()) <= {0, 1}
    assert "take_profit_price" not in out.columns
    assert "stop_loss_price" not in out.columns
    assert list(out.columns) == list(df.columns) + ["signal"]
    assert isinstance(out.index, pd.RangeIndex)
    assert out is not df
    # 输入 df 未被修改
    pd.testing.assert_frame_equal(df, original)


def test_evaluate_signals_sorts_by_date_without_mutating_input():
    dates = pd.to_datetime(["2025-01-03", "2025-01-01", "2025-01-02"])
    df = _make_df([10.4, 10.0, 10.2], dates=dates)
    df.index = [5, 6, 7]
    original = df.copy(deep=True)
    spec = _make_spec(entry=("close > 0",), take_profit_condition="close < 0")
    out = evaluate_signals(df, spec)
    assert out["date"].tolist() == list(pd.to_datetime(["2025-01-01", "2025-01-02", "2025-01-03"]))
    assert out["close"].tolist() == [10.0, 10.2, 10.4]
    assert out["signal"].tolist() == [1, 1, 1]
    assert isinstance(out.index, pd.RangeIndex)
    pd.testing.assert_frame_equal(df, original)


def test_evaluate_signals_stop_loss_exit():
    df = _make_df([10.0, 10.0, 10.0, 10.0, 5.0, 10.0, 10.0, 10.0])
    spec = _make_spec(
        entry=("close > 0",),
        exit=(),
        stop_loss=("close < 6",),
        take_profit_condition="close < 0",
    )
    out = evaluate_signals(df, spec)
    assert out["signal"].tolist() == [1, 1, 1, 1, 0, 1, 1, 1]


def test_evaluate_signals_take_profit_condition_exit():
    df = _make_df([10.0, 10.0, 10.0, 10.0, 10.0, 20.0, 10.0, 10.0])
    spec = _make_spec(
        entry=("close > 0",),
        exit=(),
        stop_loss=(),
        take_profit_condition="close > 15",
    )
    out = evaluate_signals(df, spec)
    assert out["signal"].tolist() == [1, 1, 1, 1, 1, 0, 1, 1]


def test_evaluate_signals_nan_after_warmup_raises_before_is_false():
    dates = pd.date_range("2025-01-01", periods=6, freq="D")
    spec = _make_spec(
        entry=("up_count >= 1800",),
        take_profit_condition="close < 0",
    )
    closes = [10.0, 10.5, 11.0, 11.5, 12.0, 12.5]
    # 仅 warmup 内（前 2 行）NaN → 不报错，条件按 False
    df_ok = _make_df(
        closes,
        dates=dates,
        up_count=[np.nan, np.nan, 2000.0, 2000.0, 2000.0, 2000.0],
    )
    out = evaluate_signals(df_ok, spec, warmup=2)
    assert out["signal"].tolist() == [0, 0, 1, 1, 1, 1]

    # warmup 之后缺一日 → ValueError 点名列名、首个缺失日期与表达式
    df_bad = _make_df(
        closes,
        dates=dates,
        up_count=[np.nan, np.nan, 2000.0, np.nan, 2000.0, 2000.0],
    )
    with pytest.raises(ValueError) as excinfo:
        evaluate_signals(df_bad, spec, warmup=2)
    msg = str(excinfo.value)
    assert "up_count" in msg
    assert "2025-01-04" in msg
    assert "up_count >= 1800" in msg


def test_evaluate_signals_inferred_warmup_and_nan_column_error():
    spec = _make_spec(
        entry=("close > ma(close, 2)",),
        take_profit_condition="close < 0",
    )
    # 默认推断 warmup = 2；NaN 出现在 warmup 之后（行 2，2025-01-03）→ 报错
    df_bad = _make_df([10.0, 10.5, np.nan, 11.5, 12.0])
    with pytest.raises(ValueError) as excinfo:
        evaluate_signals(df_bad, spec)
    msg = str(excinfo.value)
    assert "close" in msg
    assert "2025-01-03" in msg
    assert "close > ma(close, 2)" in msg

    # 仅 warmup 内 NaN → 不报错；中间结果 NaN 的比较按 False
    df_ok = _make_df([10.0, np.nan, 11.0, 11.5, 12.0])
    out = evaluate_signals(df_ok, spec)
    assert out["signal"].tolist() == [0, 0, 0, 1, 1]


def test_evaluate_signals_merges_market_and_breadth():
    dates = pd.date_range("2025-01-01", periods=6, freq="D")
    df = _make_df([10.0, 10.1, 10.2, 10.3, 10.4, 10.5], dates=dates)
    market = pd.DataFrame(
        {
            "date": dates,
            "market_close": [3000.0, 3010.0, 3020.0, 3030.0, 3040.0, 3050.0],
            "extra": [1, 2, 3, 4, 5, 6],
        }
    )
    breadth = pd.DataFrame(
        {
            "date": dates,
            "up_count": [2000.0] * 6,
            "limit_down_count": [5.0] * 6,
            "total": [5000] * 6,
        }
    )
    spec = _make_spec(
        entry=(
            "market_close > ma(market_close, 2)",
            "up_count >= 1800",
            "limit_down_count < 15",
        ),
        take_profit_condition="close < 0",
    )
    out = evaluate_signals(df, spec, market=market, breadth=breadth)
    # 行 1：3010 > (3000+3010)/2 = 3005 → 入场
    assert out["signal"].tolist() == [0, 1, 1, 1, 1, 1]

    # 不传 market → 缺列 ValueError（点名 market_close 与表达式）
    with pytest.raises(ValueError) as excinfo:
        evaluate_signals(df, spec, breadth=breadth)
    msg = str(excinfo.value)
    assert "market_close" in msg
    assert "market_close > ma(market_close, 2)" in msg

    # 不传 breadth → 缺列 ValueError（点名 up_count 与表达式）
    with pytest.raises(ValueError) as excinfo:
        evaluate_signals(df, spec, market=market)
    msg = str(excinfo.value)
    assert "up_count" in msg
    assert "up_count >= 1800" in msg

    # market / breadth 缺必需列 → 点名
    with pytest.raises(ValueError) as excinfo:
        evaluate_signals(
            df, spec, market=market.drop(columns=["market_close"]), breadth=breadth
        )
    assert "market_close" in str(excinfo.value)
    with pytest.raises(ValueError) as excinfo:
        evaluate_signals(
            df, spec, market=market, breadth=breadth.drop(columns=["limit_down_count"])
        )
    assert "limit_down_count" in str(excinfo.value)

    # market 覆盖不到某日 → 合并后 NaN 落在 warmup 之后 → 点名 market_close 与日期
    with pytest.raises(ValueError) as excinfo:
        evaluate_signals(df, spec, market=market.iloc[:-1], breadth=breadth)
    msg = str(excinfo.value)
    assert "market_close" in msg
    assert "2025-01-06" in msg


def test_evaluate_signals_inferred_warmup_includes_shift_offsets():
    """ma(close,30) > shift(ma(close,30),5) 推断 warmup = 30 + 5 = 35。"""
    dates = pd.date_range("2025-01-01", periods=40, freq="D")
    closes = list(np.linspace(10.0, 12.0, 40))
    spec = _make_spec(
        entry=("ma(close, 30) > shift(ma(close, 30), 5)",),
        take_profit_condition="close < 0",
    )
    # 行 34 仍在 warmup 内：NaN 允许，不报错
    df_ok = _make_df(closes, dates=dates)
    df_ok.loc[34, "close"] = np.nan
    out = evaluate_signals(df_ok, spec)
    assert len(out) == 40

    # 行 35 在 warmup 之后：报错点名列、日期与表达式
    df_bad = _make_df(closes, dates=dates)
    df_bad.loc[35, "close"] = np.nan
    with pytest.raises(ValueError) as excinfo:
        evaluate_signals(df_bad, spec)
    msg = str(excinfo.value)
    assert "close" in msg
    assert "ma(close, 30) > shift(ma(close, 30), 5)" in msg
    assert str(dates[35].date()) in msg


def test_evaluate_signals_amplitude_target_internal_nan_raises():
    """amplitude_target 内部使用的列（volume）在 warmup 后 NaN 也要点名报错。"""
    df = _amplitude_df()
    df.loc[8, "volume"] = np.nan
    expr = "high >= amplitude_target(7, 1.5)"
    spec = _make_spec(
        entry=("close > 0",),
        take_profit_condition=expr,
        take_profit_price="amplitude_target(7, 1.5)",
    )
    with pytest.raises(ValueError) as excinfo:
        evaluate_signals(df, spec)
    msg = str(excinfo.value)
    assert "volume" in msg
    assert expr in msg
    assert "2025-03-09" in msg


def test_evaluate_signals_entry_day_signal_is_one_even_if_exit_true():
    """空仓时先判入场：入场触发当日 signal=1（同日不再判离场）；次日持仓才判离场。"""
    df = _make_df([10.0, 11.0, 12.0, 13.0])
    spec = _make_spec(
        entry=("close > 0",),
        exit=("close > 0",),
        stop_loss=(),
        take_profit_condition="close < 0",
    )
    out = evaluate_signals(df, spec)
    assert out["signal"].tolist() == [1, 0, 1, 0]


def test_evaluate_signals_emits_price_columns():
    df = _amplitude_df()
    spec = _make_spec(
        entry=("close > 0",),
        take_profit_condition="high >= amplitude_target(7, 1.5)",
        take_profit_price="amplitude_target(7, 1.5)",
        stop_loss_price="close * 0.95",
    )
    out = evaluate_signals(df, spec)
    assert "take_profit_price" in out.columns
    assert "stop_loss_price" in out.columns
    assert out["take_profit_price"].dtype == float
    assert out["stop_loss_price"].dtype == float
    np.testing.assert_allclose(
        out["take_profit_price"].to_numpy(dtype=float)[7:],
        [10.35, 10.45, 10.55, 10.7, 10.8],
        rtol=0,
        atol=1e-12,
    )
    np.testing.assert_allclose(
        out["stop_loss_price"].to_numpy(dtype=float),
        df["close"].to_numpy(dtype=float) * 0.95,
    )


def test_evaluate_signals_uses_take_profit_inner_price_alias(tmp_path):
    df = _make_df([10.0, 11.0, 12.0, 13.0])
    data = _spec_dict(
        entry=["close > 0"],
        exit=[],
        stop_loss=[],
        take_profit={"condition": "close < 0", "price": "close * 1.05"},
        take_profit_price=None,
        stop_loss_price=None,
        unevaluated_rules=[],
    )
    spec = load_signal_spec(_write_json(tmp_path, "alias.signal.json", data))
    out = evaluate_signals(df, spec)
    assert "take_profit_price" in out.columns
    np.testing.assert_allclose(
        out["take_profit_price"].to_numpy(dtype=float),
        df["close"].to_numpy(dtype=float) * 1.05,
    )
    assert "stop_loss_price" not in out.columns


def test_evaluate_signals_price_nan_after_warmup_raises():
    df = _make_df([10.0, 10.5, 11.0, 11.5, 12.0])
    spec = _make_spec(
        entry=("close > 0",),
        take_profit_condition="close < 0",
        stop_loss_price="ma(close, 3)",
    )
    with pytest.raises(ValueError) as excinfo:
        evaluate_signals(df, spec, warmup=0)
    msg = str(excinfo.value)
    assert "ma(close, 3)" in msg
    assert "2025-01-01" in msg


def test_evaluate_signals_price_expression_must_be_numeric():
    df = _make_df([10.0, 10.5, 11.0])
    spec = _make_spec(
        entry=("close > 0",),
        take_profit_condition="close < 0",
        stop_loss_price="close > 1",
    )
    with pytest.raises(ValueError) as excinfo:
        evaluate_signals(df, spec)
    msg = str(excinfo.value)
    assert "close > 1" in msg
    assert "dtype" in msg


@pytest.mark.parametrize("bad", [-1, 1.5, "2", True])
def test_evaluate_signals_rejects_bad_warmup(bad):
    df = _make_df([10.0, 11.0])
    spec = _make_spec(entry=("close > 0",), take_profit_condition="close < 0")
    with pytest.raises(ValueError) as excinfo:
        evaluate_signals(df, spec, warmup=bad)
    assert "warmup" in str(excinfo.value)


def test_evaluate_signals_requires_base_columns():
    df = _make_df([10.0, 11.0]).drop(columns=["open", "high"])
    spec = _make_spec(entry=("close > 0",), take_profit_condition="close < 0")
    with pytest.raises(ValueError) as excinfo:
        evaluate_signals(df, spec)
    msg = str(excinfo.value)
    assert "open" in msg
    assert "high" in msg


def test_evaluate_signals_rejects_bad_arguments():
    df = _make_df([10.0, 11.0])
    spec = _make_spec(entry=("close > 0",), take_profit_condition="close < 0")
    with pytest.raises(ValueError):
        evaluate_signals(df, "not a spec")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        evaluate_signals("not a df", spec)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        evaluate_signals(df, spec, market="not a df")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        evaluate_signals(df, spec, breadth="not a df")  # type: ignore[arg-type]


# ------------------------------------------------ 尾盘绝技信号绑定（Task 4）

from bubble.formula import load_formula, validate_calibration  # noqa: E402

_TAIL_SIGNAL_PATH = PROJECT_ROOT / "stages" / "尾盘绝技.signal.json"
_TAIL_FORMULA_PATH = PROJECT_ROOT / "stages" / "尾盘绝技.json"


def _tail_synthetic_frames() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """构造约 90 行合成日线：第 36 行为尾盘绝技触发日，第 42 日收盘跌破 MA30。

    - 行 0..29：10.0 → 10.2 缓升；行 30..35：10.26 → 10.56 加速上行；
    - 行 36（触发日）：open=10.0 / high=10.7 / low=10.1 / close=10.6 大阳线；
    - 行 37..41：持有期小幅走高（最高价低于 amplitude_target，不触发止盈）；
    - 行 42：close=10.15 收盘跌破 MA30 → 止损；
    - 行 43..89：逐日阴跌（close < open），不再满足 `close > open`，不重新入场。
    - 非触发日默认为小阴线（open = close + 0.05，high = open + 0.15，
      low = close - 0.15），故 `close > open` 只有行 36..38 为真；真正把入场
      锁在行 36 的是 `count([...]) >= 3`。
    """
    n = 90
    trigger = 36
    stop_day = 42

    close = np.zeros(n, dtype=float)
    for i in range(30):
        close[i] = 10.0 + 0.2 * i / 29
    for offset, value in enumerate([10.26, 10.32, 10.38, 10.44, 10.50, 10.56]):
        close[30 + offset] = value

    overrides = {
        trigger: (10.0, 10.7, 10.1, 10.6),
        37: (10.60, 10.72, 10.56, 10.68),
        38: (10.67, 10.80, 10.62, 10.75),
        39: (10.74, 10.80, 10.65, 10.72),
        40: (10.71, 10.72, 10.60, 10.65),
        41: (10.66, 10.72, 10.54, 10.58),
        stop_day: (10.50, 10.52, 10.10, 10.15),
    }
    for idx, (_, _, _, c) in overrides.items():
        close[idx] = c
    for i in range(stop_day + 1, n):
        close[i] = close[i - 1] - 0.02

    open_ = close + 0.05
    high = open_ + 0.15
    low = close - 0.15
    for idx, (o, h, l, c) in overrides.items():
        open_[idx], high[idx], low[idx], close[idx] = o, h, l, c

    dates = pd.date_range("2025-01-01", periods=n, freq="D")
    df = pd.DataFrame(
        {
            "date": dates,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": np.full(n, 1_000_000.0),
        }
    )
    market = pd.DataFrame(
        {"date": dates, "market_close": np.linspace(3000.0, 3100.0, n)}
    )
    breadth = pd.DataFrame(
        {
            "date": dates,
            "up_count": np.full(n, 2000),
            "limit_down_count": np.full(n, 5),
        }
    )
    return df, market, breadth


def _reference_amplitude_target(df: pd.DataFrame, n: int, mult: float) -> np.ndarray:
    """按 spec 口径独立复算 amplitude_target：前 n 日、剔除放量日、中位振幅。"""
    open_ = df["open"].to_numpy(dtype=float)
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    close = df["close"].to_numpy(dtype=float)
    volume = df["volume"].to_numpy(dtype=float)
    prev_close = np.concatenate(([np.nan], close[:-1]))
    amp = (high - low) / prev_close
    out = np.full(len(df), np.nan, dtype=float)
    for t in range(n, len(df)):
        window_amp = amp[t - n : t]
        window_vol = volume[t - n : t]
        vol_med = float(np.nanmedian(window_vol))
        kept = window_amp[(window_vol <= mult * vol_med) & ~np.isnan(window_amp)]
        base = float(np.median(kept))
        out[t] = open_[t] * (1.0 + base)
    return out


def test_tail_signal_spec_loads_and_matches_formula():
    spec = load_signal_spec(_TAIL_SIGNAL_PATH)
    assert isinstance(spec, SignalSpec)
    assert spec.name == "尾盘绝技"
    assert spec.formula == "stages/尾盘绝技.json"
    assert spec.entry_timing == "收盘"
    assert spec.signal_depends_on_close is True
    assert spec.exit == ()
    assert spec.stop_loss_price is None

    formula = load_formula(_TAIL_FORMULA_PATH)
    # 裁定 J：读取 formula.calibration 之前先复校口径。
    validate_calibration(formula.calibration)
    assert formula.entry_timing == spec.entry_timing
    assert formula.signal_depends_on_close is spec.signal_depends_on_close
    cal = formula.calibration
    assert cal["amplitude_lookback"] == 7
    assert cal["volume_spike_multiple"] == 1.5
    assert cal["amplitude_stat"] == "median"
    assert cal["breadth_up_threshold"] == 1800
    assert cal["limit_down_threshold"] == 15
    assert cal["ma30_lookback"] == 5

    # 信号 JSON 的字面量与公式口径逐项一致。
    assert f"up_count >= {cal['breadth_up_threshold']}" in spec.entry
    assert f"limit_down_count < {cal['limit_down_threshold']}" in spec.entry
    expected_tp = (
        f"amplitude_target({cal['amplitude_lookback']}, "
        f"{cal['volume_spike_multiple']})"
    )
    assert expected_tp == "amplitude_target(7, 1.5)"
    assert spec.take_profit_price == expected_tp
    assert spec.take_profit_condition == f"high >= {expected_tp}"
    assert (
        f"ma(close, 30) > shift(ma(close, 30), {cal['ma30_lookback']})"
        in spec.entry
    )


def test_tail_signal_spec_contains_required_rules():
    spec = load_signal_spec(_TAIL_SIGNAL_PATH)
    entry = spec.entry
    assert "market_close > ma(market_close, 5)" in entry
    assert "up_count >= 1800" in entry
    assert "limit_down_count < 15" in entry
    assert "ma(close, 30) > shift(ma(close, 30), 5)" in entry
    assert "close > open" in entry
    count_exprs = [e for e in entry if e.startswith("count(")]
    assert len(count_exprs) == 1
    assert ">= 3" in count_exprs[0]
    for window in (5, 10, 20, 30):
        assert (
            f"(ma(close, {window}) >= open) & (ma(close, {window}) <= close)"
            in count_exprs[0]
        )
    assert "low <= ma(close, 10)" in entry
    assert "ma(close, 10) <= close" in entry
    assert "ma(close, 10) > shift(ma(close, 10), 1)" in entry
    assert (
        "(ma(close, 5) > ma(close, 10)) & "
        "((ma(close, 5) - ma(close, 10)) >= (close - ma(close, 5)))"
    ) in entry
    assert "ma(close, 5) >= shift(ma(close, 5), 1)" in entry
    assert spec.stop_loss == ("close < ma(close, 30)",)
    assert spec.exit == ()
    assert spec.take_profit_price == "amplitude_target(7, 1.5)"
    assert spec.take_profit_condition == "high >= amplitude_target(7, 1.5)"
    assert spec.stop_loss_price is None
    assert len(spec.unevaluated_rules) >= 4
    joined = "\n".join(spec.unevaluated_rules)
    for keyword in ("5-10 分钟", "打底仓", "保本", "三种模型"):
        assert keyword in joined


def test_tail_signal_spec_runs_on_synthetic_data():
    spec = load_signal_spec(_TAIL_SIGNAL_PATH)
    df, market, breadth = _tail_synthetic_frames()
    trigger, stop_day = 36, 42

    # 前提：触发日为阳线；止损日前一日收盘仍在 MA30 上方，止损日收盘跌破 MA30。
    ma30 = df["close"].rolling(30, min_periods=30).mean()
    assert df.loc[trigger, "close"] > df.loc[trigger, "open"]
    assert df.loc[stop_day - 1, "close"] >= ma30.iloc[stop_day - 1]
    assert df.loc[stop_day, "close"] < ma30.iloc[stop_day]

    out = evaluate_signals(df, spec, market=market, breadth=breadth)
    signal = out["signal"]
    assert pd.api.types.is_integer_dtype(signal.dtype)
    assert set(signal.unique()) <= {0, 1}
    # 触发日之前全 0；触发日入场 signal=1，持有到止损日前一日仍为 1。
    assert (signal.iloc[:trigger] == 0).all()
    assert int(signal.iloc[trigger]) == 1
    assert (signal.iloc[trigger:stop_day] == 1).all()
    # 收盘跌破 MA30 当日止损离场，之后不再触发。
    assert (signal.iloc[stop_day:] == 0).all()

    # 止盈价列：存在、无 stop_loss_price 列；首 7 行 NaN，第 7 行起有限正数，
    # 且与按 amplitude_target 口径独立复算的结果一致。
    assert "take_profit_price" in out.columns
    assert "stop_loss_price" not in out.columns
    prices = out["take_profit_price"].to_numpy(dtype=float)
    assert np.isnan(prices[:7]).all()
    assert np.isfinite(prices[7:]).all()
    assert (prices[7:] > 0).all()
    expected = _reference_amplitude_target(df, 7, 1.5)
    assert np.isnan(expected[:7]).all()
    np.testing.assert_allclose(
        prices[7:], expected[7:], rtol=0, atol=1e-12
    )

# ------------------------------------------------- 最终修复波


def test_required_lookback_is_max_ast_inferred_lookback() -> None:
    """required_lookback 取全部表达式 AST 推断回看最大值（与 evaluate_signals 同口径）。"""
    from bubble.signal import required_lookback

    spec = _make_spec(
        entry=("close > ma(close, 100)",),
        exit=("close < shift(close, 5)",),
        stop_loss=("close < ema(close, 30)",),
        take_profit_condition="high >= close",
        take_profit_price="amplitude_target(11, 1.02)",
        stop_loss_price="close * 0.9",
    )
    assert required_lookback(spec) == 100
    assert required_lookback(_make_spec()) == 2
    assert required_lookback(
        _make_spec(take_profit_condition="high >= amplitude_target(7, 1.5)")
    ) == 7

    with pytest.raises(ValueError, match="ma"):
        required_lookback(_make_spec(entry=("close > ma(close, 0)",)))
