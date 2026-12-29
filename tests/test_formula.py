"""bubble.formula 的单元测试：公式结构化 schema 与加载器（Task 1–3）。

验收重点（task-1-brief / task-2-brief / task-3-brief）：
  - FORMULA_FIELDS 恰为五个中文名，顺序固定；
  - 五字段任一缺失、多余键、非映射输入都必须显式报错且点名字段；
  - Formula 为 frozen dataclass，五字段为 Any，另含 entry_timing 等元信息
    （ledger 裁定 A：entry_timing 是必填元信息，不进入 FORMULA_FIELDS）；
  - load_formula 读 UTF-8-sig JSON 后委托 validate_formula；
  - 口径默认值、显式覆盖、冻结快照守卫（裁定 F/G）；
  - 未来函数契约与数据依赖声明（Task 3，裁定 A/I/J）：加载即把关。
"""

from __future__ import annotations

import json
import re
from dataclasses import FrozenInstanceError, is_dataclass
from pathlib import Path
from types import MappingProxyType

import pytest

from bubble import stage
from bubble.formula import (
    _CALIBRATION_SPEC,
    DEFAULT_CALIBRATION,
    EXISTING_DEPENDENCIES,
    EXTERNAL_DEPENDENCIES,
    FORMULA_FIELDS,
    FORMULA_TO_STAGE,
    Formula,
    check_dependencies,
    check_future_function,
    load_formula,
    resolve_calibration,
    to_stage_fields,
    validate_calibration,
    validate_formula,
)

_EXPECTED_FIELDS = ("开仓前提", "买入条件", "止损条件", "平仓条件", "止盈条件")

# spec 第 113–121 行的 7 项依赖，按 EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES
# 顺序预先写全：后续任务加入依赖/未来函数校验时，本文件夹具无需放宽即可继续绿
# （ledger 裁定 D 要求不得为让旧夹具通过而放宽校验）。
_DEPENDENCIES = [
    "大盘指数日线收盘价、MA5",
    "个股日线 OHLC、MA5/10/20/30",
    "个股成交量（剔除放量日）",
    "交易日历、涨跌停阈值、ST 标识",
    "全市场每日上涨家数",
    "全市场自然跌停家数（排除 ST）",
    "个股分时数据（14:50 信号、盘中买入、精确止盈）",
]


def _valid_data() -> dict:
    """最小而完整的合法公式字典；各测试只改动待验证的那一项。"""
    return {
        "开仓前提": "大盘收盘价站上 MA5",
        "买入条件": {"core": "MA30 向上"},
        "止损条件": ["收盘跌破 MA30"],
        "平仓条件": "次日未冲高保本出局",
        "止盈条件": "开盘价 + 估算振幅",
        "entry_timing": "收盘",
        "calibration": {},
        "data_dependencies": list(_DEPENDENCIES),
        "signal_depends_on_close": True,
    }


# ------------------------------------------------------------- five fields


def test_formula_fields_exact():
    """五个中文名逐字、顺序固定，且为 tuple。"""
    assert isinstance(FORMULA_FIELDS, tuple)
    assert FORMULA_FIELDS == _EXPECTED_FIELDS


@pytest.mark.parametrize("field", _EXPECTED_FIELDS)
def test_formula_missing_field_raises(field):
    """缺任一公式字段：抛 ValueError 且消息含字段名。"""
    data = _valid_data()
    del data[field]
    with pytest.raises(ValueError, match=field):
        validate_formula(data)


def test_formula_extra_field_raises():
    """多余顶层键不得静默忽略，消息要点名该键。"""
    data = _valid_data()
    data["多余字段"] = "混进来的规则"
    with pytest.raises(ValueError, match="多余字段"):
        validate_formula(data)


@pytest.mark.parametrize("bad", [None, [], "x", 42, True])
def test_formula_non_mapping_raises(bad):
    """非映射输入抛 ValueError，不做隐式转换。"""
    with pytest.raises(ValueError):
        validate_formula(bad)


# ------------------------------------------------------- structure / types


def test_validate_formula_returns_frozen_formula():
    """合法输入产出 frozen Formula，五字段与元信息逐项搬运。"""
    data = _valid_data()
    formula = validate_formula(data)

    assert is_dataclass(formula)
    assert isinstance(formula, Formula)
    for name in FORMULA_FIELDS:
        assert getattr(formula, name) == data[name]
    assert formula.entry_timing == "收盘"
    # Task 2：加载后 calibration 永远是 resolve_calibration 补全的完整口径，
    # 空覆盖 {} 不再原样写入（断言随契约收紧，不是放宽校验）。
    # 独立字面量 oracle，不以可能被污染的公开常量作期望值（裁定 F 修复审）。
    assert formula.calibration == _CALIBRATION_DEFAULTS
    assert formula.data_dependencies == _DEPENDENCIES
    assert formula.signal_depends_on_close is True

    with pytest.raises(FrozenInstanceError):
        formula.entry_timing = "收盘"


def test_validate_formula_copies_structured_values():
    """修复审：改写入参（含嵌套层）不得影响已返回的 Formula。"""
    data = _valid_data()
    formula = validate_formula(data)
    expected = {
        name: getattr(formula, name) for name in FORMULA_FIELDS
    }
    expected_calibration = dict(formula.calibration)
    expected_dependencies = list(formula.data_dependencies)

    # 五字段容器与调用方不共享（dict / list 均须深拷贝）。
    assert getattr(formula, "买入条件") is not data["买入条件"]
    assert getattr(formula, "止损条件") is not data["止损条件"]

    data["买入条件"]["core"] = "事后篡改"
    data["买入条件"]["extra"] = {"nested": "事后新增"}
    data["止损条件"].append("事后篡改")
    data["calibration"]["breadth_up_threshold"] = 1
    data["data_dependencies"].append("事后篡改")

    for name in FORMULA_FIELDS:
        assert getattr(formula, name) == expected[name]
    assert formula.calibration == expected_calibration
    assert formula.data_dependencies == expected_dependencies


@pytest.mark.parametrize("bad", [None, 0, 3.14, True, set()])
@pytest.mark.parametrize("field", _EXPECTED_FIELDS)
def test_formula_invalid_field_type_raises(field, bad):
    """公式字段只接受 JSON 结构化值（str/dict/list），类型非法要报错点名。"""
    data = _valid_data()
    data[field] = bad
    with pytest.raises(ValueError, match=field):
        validate_formula(data)


def test_formula_entry_timing_required():
    """裁定 A：entry_timing 是必填元信息，但不属于 FORMULA_FIELDS。"""
    assert "entry_timing" not in FORMULA_FIELDS
    data = _valid_data()
    del data["entry_timing"]
    with pytest.raises(ValueError, match="entry_timing"):
        validate_formula(data)


def test_formula_signal_depends_on_close_required():
    """裁定 E：省略该声明必须报错并点名键，不得静默判为不依赖收盘价。"""
    data = _valid_data()
    del data["signal_depends_on_close"]
    with pytest.raises(ValueError, match="signal_depends_on_close"):
        validate_formula(data)


@pytest.mark.parametrize("bad", ["尾盘", "次日开盘", "盘中", "", 1, None])
def test_formula_entry_timing_enum(bad):
    """entry_timing 只接受 收盘；旧 尾盘 / 次日开盘 与其它值均被拒绝。"""
    data = _valid_data()
    data["entry_timing"] = bad
    with pytest.raises(ValueError, match="entry_timing"):
        validate_formula(data)


@pytest.mark.parametrize(
    ("key", "bad"),
    [
        ("calibration", "x"),
        ("calibration", []),
        ("data_dependencies", "x"),
        ("data_dependencies", [1, "ok"]),
        ("signal_depends_on_close", 1),
        ("signal_depends_on_close", "true"),
    ],
)
def test_formula_invalid_metadata_type_raises(key, bad):
    """元信息类型同样校验：dict / list[str] / bool。"""
    data = _valid_data()
    data[key] = bad
    with pytest.raises(ValueError, match=key):
        validate_formula(data)


# ------------------------------------------------------------- load_formula


def _write(tmp_path: Path, data) -> Path:
    path = tmp_path / "formula.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8-sig")
    return path


@pytest.mark.parametrize("as_str", [False, True])
def test_load_formula_reads_utf8_sig_json(tmp_path, as_str):
    """BOM 编码的 UTF-8 JSON 可加载；Path 与 str 路径都支持。"""
    data = _valid_data()
    path = _write(tmp_path, data)
    formula = load_formula(str(path) if as_str else path)

    assert isinstance(formula, Formula)
    assert getattr(formula, "买入条件") == data["买入条件"]
    assert formula.entry_timing == "收盘"


def test_load_formula_delegates_validation(tmp_path):
    """加载入口必须复用 validate_formula 的把关，不得绕过。"""
    data = _valid_data()
    del data["止盈条件"]
    with pytest.raises(ValueError, match="止盈条件"):
        load_formula(_write(tmp_path, data))


def test_load_formula_signal_depends_on_close_required(tmp_path):
    """加载路径同样不得绕过裁定 E 的显式声明要求。"""
    data = _valid_data()
    del data["signal_depends_on_close"]
    with pytest.raises(ValueError, match="signal_depends_on_close"):
        load_formula(_write(tmp_path, data))


def test_load_formula_invalid_json_raises(tmp_path):
    path = tmp_path / "broken.json"
    path.write_text("{not json", encoding="utf-8-sig")
    with pytest.raises(ValueError):
        load_formula(path)


def test_load_formula_non_object_root_raises(tmp_path):
    with pytest.raises(ValueError):
        load_formula(_write(tmp_path, ["开仓前提"]))


def test_load_formula_missing_file_raises(tmp_path):
    """文件不存在时不得静默返回默认公式。"""
    with pytest.raises(FileNotFoundError):
        load_formula(tmp_path / "absent.json")


# --------------------------------------------------- calibration (Task 2)

# brief 要求的 7 项默认值，逐字取自 spec「实现者默认决定」1–4 与规则第 3 条。
_CALIBRATION_DEFAULTS = {
    "index_code": "sh000001",
    "breadth_up_threshold": 1800,
    "amplitude_lookback": 7,
    "volume_spike_multiple": 1.5,
    "amplitude_stat": "median",
    "limit_down_threshold": 15,
    "ma30_lookback": 5,
}


def test_calibration_default_keys_exact():
    """DEFAULT_CALIBRATION 恰为 7 个键，顺序即 brief 给出的键序。"""
    assert isinstance(DEFAULT_CALIBRATION, dict)
    assert tuple(DEFAULT_CALIBRATION) == tuple(_CALIBRATION_DEFAULTS)


@pytest.mark.parametrize(("key", "value"), list(_CALIBRATION_DEFAULTS.items()))
def test_calibration_defaults_exact(key, value):
    """逐项精确断言 sh000001 / 1800 / 7 / 1.5 / "median" / 15 / 5。"""
    assert DEFAULT_CALIBRATION[key] == value
    assert type(DEFAULT_CALIBRATION[key]) is type(value)


@pytest.mark.parametrize("override", [None, {}])
def test_calibration_resolve_returns_complete_defaults(override):
    """无覆盖时返回完整默认口径，且不与常量共享引用。"""
    cal = resolve_calibration(override)
    assert cal == _CALIBRATION_DEFAULTS
    assert cal is not DEFAULT_CALIBRATION
    assert validate_calibration(cal) is None
    assert validate_calibration({}) is None


def test_calibration_override_explicit():
    """显式覆盖 1800 为 1700 后返回 1700，DEFAULT_CALIBRATION 不变。"""
    cal = resolve_calibration({"breadth_up_threshold": 1700})

    assert cal["breadth_up_threshold"] == 1700
    assert tuple(cal) == tuple(_CALIBRATION_DEFAULTS)
    assert cal["index_code"] == "sh000001"
    assert cal["ma30_lookback"] == 5
    assert DEFAULT_CALIBRATION == _CALIBRATION_DEFAULTS
    assert DEFAULT_CALIBRATION["breadth_up_threshold"] == 1800
    assert cal is not DEFAULT_CALIBRATION


def test_calibration_resolve_does_not_mutate_inputs():
    """覆盖字典与返回字典都是独立副本，不污染默认常量。"""
    override = {"amplitude_lookback": 10}
    cal = resolve_calibration(override)
    assert override == {"amplitude_lookback": 10}
    cal["breadth_up_threshold"] = 1
    assert DEFAULT_CALIBRATION == _CALIBRATION_DEFAULTS


@pytest.mark.parametrize(
    ("key", "bad"),
    [
        ("breadth_up_threshold", -1),      # 负数阈值
        ("breadth_up_threshold", 0),
        ("breadth_up_threshold", "1800"),  # 非数字
        ("breadth_up_threshold", None),
        ("breadth_up_threshold", True),
        ("breadth_up_threshold", 1800.5),
        ("amplitude_lookback", -7),
        ("amplitude_lookback", "7"),
        ("amplitude_lookback", 2.5),
        ("volume_spike_multiple", -1.5),
        ("volume_spike_multiple", 0),
        ("volume_spike_multiple", "1.5"),
        ("volume_spike_multiple", True),
        ("volume_spike_multiple", float("nan")),
        ("limit_down_threshold", -15),
        ("limit_down_threshold", None),
        ("ma30_lookback", -5),
        ("ma30_lookback", "5"),
        ("index_code", 1),
        ("index_code", ""),
        ("amplitude_stat", 1),
        ("amplitude_stat", "mean"),
    ],
)
def test_calibration_invalid_raises(key, bad):
    """负数阈值 / 非数字 / 非法枚举都必须显式报错并点名该键。"""
    with pytest.raises(ValueError, match=key):
        validate_calibration({key: bad})
    with pytest.raises(ValueError, match=key):
        resolve_calibration({key: bad})


def test_calibration_unknown_key_raises():
    """未知口径键不得静默忽略；加载层同样把关。"""
    with pytest.raises(ValueError, match="unknown_key"):
        validate_calibration({"unknown_key": 1})
    with pytest.raises(ValueError, match="unknown_key"):
        resolve_calibration({"unknown_key": 1})
    data = _valid_data()
    data["calibration"] = {"unknown_key": 1}
    with pytest.raises(ValueError, match="unknown_key"):
        validate_formula(data)


@pytest.mark.parametrize("bad", [None, "x", [], 3, set()])
def test_calibration_validate_non_mapping_raises(bad):
    with pytest.raises(ValueError):
        validate_calibration(bad)


@pytest.mark.parametrize("bad", ["x", [], 3, set()])
def test_calibration_resolve_non_mapping_raises(bad):
    with pytest.raises(ValueError):
        resolve_calibration(bad)


def test_validate_formula_calibration_always_complete():
    """空 calibration 由加载层补全；显式覆盖逐键生效、不静默调低。"""
    data = _valid_data()
    formula = validate_formula(data)
    # 独立字面量 oracle，不以可能被污染的公开常量作期望值（裁定 F 修复审）。
    assert formula.calibration == _CALIBRATION_DEFAULTS
    assert formula.calibration is not DEFAULT_CALIBRATION

    data["calibration"] = {"breadth_up_threshold": 1700}
    overridden = validate_formula(data)
    assert overridden.calibration["breadth_up_threshold"] == 1700
    assert overridden.calibration["volume_spike_multiple"] == 1.5
    assert overridden.calibration["limit_down_threshold"] == 15
    assert DEFAULT_CALIBRATION == _CALIBRATION_DEFAULTS


def test_validate_formula_calibration_invalid_raises():
    data = _valid_data()
    data["calibration"] = {"breadth_up_threshold": -1}
    with pytest.raises(ValueError, match="breadth_up_threshold"):
        validate_formula(data)


def test_load_formula_calibration_complete(tmp_path):
    """加载路径同样得到完整口径，不与默认常量共享引用。"""
    formula = load_formula(_write(tmp_path, _valid_data()))
    # 独立字面量 oracle，不以可能被污染的公开常量作期望值（裁定 F 修复审）。
    assert formula.calibration == _CALIBRATION_DEFAULTS
    assert formula.calibration is not DEFAULT_CALIBRATION


# ------------------------------------------- Fix round 1/5（裁定 F / G）


def _restore_default_calibration(original: dict) -> None:
    """篡改类用例的统一复原，保证测试间互不污染（含键序）。"""
    DEFAULT_CALIBRATION.clear()
    DEFAULT_CALIBRATION.update(original)


def test_calibration_spec_snapshot_is_frozen():
    """裁定 F：唯一默认源是 MappingProxyType，且与独立字面量逐项一致。"""
    assert isinstance(_CALIBRATION_SPEC, MappingProxyType)
    assert tuple(_CALIBRATION_SPEC) == tuple(_CALIBRATION_DEFAULTS)
    assert dict(_CALIBRATION_SPEC) == _CALIBRATION_DEFAULTS
    assert DEFAULT_CALIBRATION == _CALIBRATION_DEFAULTS
    with pytest.raises(TypeError):
        _CALIBRATION_SPEC["breadth_up_threshold"] = 1700
    assert dict(_CALIBRATION_SPEC) == _CALIBRATION_DEFAULTS


def test_calibration_resolve_matches_literal_oracle():
    """独立字面量 oracle：期望值不引用实现常量或夹具字典。"""
    expected = {
        "index_code": "sh000001",
        "breadth_up_threshold": 1800,
        "amplitude_lookback": 7,
        "volume_spike_multiple": 1.5,
        "amplitude_stat": "median",
        "limit_down_threshold": 15,
        "ma30_lookback": 5,
    }
    assert expected == _CALIBRATION_DEFAULTS
    assert resolve_calibration(None) == expected
    assert resolve_calibration({}) == expected
    assert validate_formula(_valid_data()).calibration == expected
    assert DEFAULT_CALIBRATION == expected


@pytest.mark.parametrize("override", [None, {}])
def test_calibration_mutating_default_constant_is_caught(override):
    """裁定 F：赋值 1700 后不得静默返回 1700，所有入口必须显式报错。"""
    original = dict(DEFAULT_CALIBRATION)
    try:
        DEFAULT_CALIBRATION["breadth_up_threshold"] = 1700
        with pytest.raises(ValueError, match="显式覆盖"):
            resolve_calibration(override)
        with pytest.raises(ValueError, match="显式覆盖"):
            resolve_calibration({"amplitude_lookback": 10})
        with pytest.raises(ValueError, match="显式覆盖"):
            validate_calibration({})
        with pytest.raises(ValueError, match="显式覆盖"):
            validate_formula(_valid_data())
    finally:
        _restore_default_calibration(original)
    assert DEFAULT_CALIBRATION == _CALIBRATION_DEFAULTS
    assert resolve_calibration(override) == _CALIBRATION_DEFAULTS


def test_calibration_mutating_default_constant_caught_on_load(tmp_path):
    """加载路径同样不得静默采用被改写的公开常量。"""
    original = dict(DEFAULT_CALIBRATION)
    try:
        DEFAULT_CALIBRATION["breadth_up_threshold"] = 1700
        with pytest.raises(ValueError, match="显式覆盖"):
            load_formula(_write(tmp_path, _valid_data()))
    finally:
        _restore_default_calibration(original)
    assert load_formula(_write(tmp_path, _valid_data())).calibration == _CALIBRATION_DEFAULTS


def test_calibration_spec_guard_rejects_structural_tampering():
    """删键 / 加键同样被快照比对拦下；复原后键集仍按快照判定。"""
    original = dict(DEFAULT_CALIBRATION)
    try:
        del DEFAULT_CALIBRATION["ma30_lookback"]
        with pytest.raises(ValueError, match="_CALIBRATION_SPEC"):
            resolve_calibration(None)
        DEFAULT_CALIBRATION["ma30_lookback"] = 5
        DEFAULT_CALIBRATION["unknown_key"] = 1
        with pytest.raises(ValueError, match="_CALIBRATION_SPEC"):
            validate_formula(_valid_data())
    finally:
        _restore_default_calibration(original)
    assert DEFAULT_CALIBRATION == _CALIBRATION_DEFAULTS
    with pytest.raises(ValueError, match="unknown_key"):
        validate_calibration({"unknown_key": 1})


def test_formula_calibration_is_complete_independent_dict_ruling_g():
    """裁定 G：保持 dict 不递归冻结；加载瞬间完整、合法、独立。

    构造后容器仍可变属已知边界，下游使用前复校由 Task 3/4/5 dispatch 承接。
    """
    formula = validate_formula(_valid_data())
    assert isinstance(formula.calibration, dict)
    assert formula.calibration == _CALIBRATION_DEFAULTS
    assert validate_calibration(formula.calibration) is None
    assert formula.calibration is not DEFAULT_CALIBRATION
    assert formula.calibration is not _CALIBRATION_SPEC
    formula.calibration["breadth_up_threshold"] = 1700
    assert DEFAULT_CALIBRATION == _CALIBRATION_DEFAULTS
    assert dict(_CALIBRATION_SPEC) == _CALIBRATION_DEFAULTS


# ------------------------- Task 3：未来函数契约与数据依赖声明校验

# 独立字面量 oracle：spec 第 113–121 行数据依赖表，按
# EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES 顺序（裁定 C 给 Task 4 用）。
_EXISTING_DEPS_LITERAL = (
    "大盘指数日线收盘价、MA5",
    "个股日线 OHLC、MA5/10/20/30",
    "个股成交量（剔除放量日）",
    "交易日历、涨跌停阈值、ST 标识",
)
_EXTERNAL_DEPS_LITERAL = (
    "全市场每日上涨家数",
    "全市场自然跌停家数（排除 ST）",
    "个股分时数据（14:50 信号、盘中买入、精确止盈）",
)


def test_existing_dependencies_exact():
    """四项"当前已有"依赖逐字、顺序固定，且为 tuple[str, ...]。"""
    assert isinstance(EXISTING_DEPENDENCIES, tuple)
    assert EXISTING_DEPENDENCIES == _EXISTING_DEPS_LITERAL


def test_external_dependencies_exact():
    """三项外部依赖逐字、顺序固定，且为 tuple[str, ...]。"""
    assert isinstance(EXTERNAL_DEPENDENCIES, tuple)
    assert EXTERNAL_DEPENDENCIES == _EXTERNAL_DEPS_LITERAL
    assert _DEPENDENCIES == list(_EXISTING_DEPS_LITERAL + _EXTERNAL_DEPS_LITERAL)


def test_close_timing_with_close_dependency_is_legal(tmp_path):
    """收盘 + 信号依赖当日收盘价：合法（盘后固定价格交易），加载与契约均通过。"""
    data = _valid_data()
    data["entry_timing"] = "收盘"
    data["signal_depends_on_close"] = True
    formula = validate_formula(data)
    assert formula.entry_timing == "收盘"
    assert formula.signal_depends_on_close is True
    assert check_future_function(formula, formula.entry_timing) is None
    assert check_future_function(formula, "收盘", field="exit_timing") is None
    assert load_formula(_write(tmp_path, data)).entry_timing == "收盘"


def test_close_timing_without_close_dependency_ok():
    """全量声明 7 项依赖、信号声明不依赖收盘价时同样合法。"""
    data = _valid_data()
    data["signal_depends_on_close"] = False
    formula = validate_formula(data)
    assert formula.entry_timing == "收盘"
    assert formula.signal_depends_on_close is False
    assert check_future_function(formula, "收盘") is None
    assert check_dependencies(formula) is None


@pytest.mark.parametrize("legacy", ["尾盘", "次日开盘"])
def test_future_function_old_timing_values_rejected(tmp_path, legacy):
    """旧 尾盘 / 次日开盘 已删除：加载入口与直接契约调用都必须拒绝。"""
    data = _valid_data()
    data["entry_timing"] = legacy
    with pytest.raises(ValueError, match="entry_timing"):
        validate_formula(data)
    with pytest.raises(ValueError, match="entry_timing"):
        load_formula(_write(tmp_path, data))
    formula = validate_formula(_valid_data())
    with pytest.raises(ValueError, match="entry_timing"):
        check_future_function(formula, legacy)
    with pytest.raises(ValueError, match="exit_timing"):
        check_future_function(formula, legacy, field="exit_timing")


def test_future_function_direct_call_accepts_only_close():
    """check_future_function 直接调用：收盘通过；旧枚举与其它值报错并点名枚举。"""
    formula = validate_formula(_valid_data())
    assert check_future_function(formula, formula.entry_timing) is None
    with pytest.raises(ValueError, match="entry_timing"):
        check_future_function(formula, "盘中")


@pytest.mark.parametrize("missing", list(_EXTERNAL_DEPS_LITERAL))
def test_missing_external_dependency_raises(missing):
    """少任一项外部依赖：加载即报错并点名缺哪项，不得藏在文字里。"""
    data = _valid_data()
    data["data_dependencies"] = [name for name in _DEPENDENCIES if name != missing]
    with pytest.raises(ValueError, match=re.escape(missing)):
        validate_formula(data)
    with pytest.raises(ValueError, match=re.escape(missing)):
        check_dependencies(
            Formula(
                **{name: data[name] for name in FORMULA_FIELDS},
                entry_timing="收盘",
                signal_depends_on_close=True,
                calibration=dict(_CALIBRATION_SPEC),
                data_dependencies=data["data_dependencies"],
            )
        )


def test_dependencies_hidden_in_prose_raises():
    """把外部依赖改写成含糊文字（"市场宽度等数据"）不得冒充已声明。"""
    data = _valid_data()
    data["data_dependencies"] = list(_EXISTING_DEPS_LITERAL) + ["市场宽度等数据"]
    with pytest.raises(ValueError, match="全市场每日上涨家数"):
        validate_formula(data)


def test_load_formula_missing_external_dependency_raises(tmp_path):
    """加载路径复用同一契约校验，不得绕过。"""
    data = _valid_data()
    data["data_dependencies"] = list(_EXISTING_DEPS_LITERAL)
    with pytest.raises(ValueError, match="个股分时数据"):
        load_formula(_write(tmp_path, data))


def test_close_with_dependency_ok():
    """收盘 + 依赖收盘价 + 列全 7 项依赖：合法且两函数均返回 None。"""
    data = _valid_data()
    data["entry_timing"] = "收盘"
    data["signal_depends_on_close"] = True
    formula = validate_formula(data)
    assert formula.entry_timing == "收盘"
    assert formula.signal_depends_on_close is True
    assert formula.data_dependencies == list(
        _EXISTING_DEPS_LITERAL + _EXTERNAL_DEPS_LITERAL
    )
    assert check_future_function(formula, formula.entry_timing) is None
    assert check_dependencies(formula) is None


@pytest.mark.parametrize("check", [check_future_function, check_dependencies])
def test_contract_checks_revalidate_calibration_ruling_j(check):
    """裁定 J：消费 Formula.calibration 前复校，事后篡改口径会被抓出。"""
    formula = validate_formula(_valid_data())
    formula.calibration["breadth_up_threshold"] = -1
    if check is check_future_function:
        with pytest.raises(ValueError, match="breadth_up_threshold"):
            check(formula, formula.entry_timing)
    else:
        with pytest.raises(ValueError, match="breadth_up_threshold"):
            check(formula)


def test_future_function_rejects_non_bool_dependency_flag():
    """直接构造 Formula 时非 bool 声明不得被当成"不依赖收盘价"绕过。"""
    formula = Formula(
        **{name: _valid_data()[name] for name in FORMULA_FIELDS},
        entry_timing="收盘",
        signal_depends_on_close=None,
        calibration=dict(_CALIBRATION_SPEC),
        data_dependencies=list(_DEPENDENCIES),
    )
    with pytest.raises(ValueError, match="signal_depends_on_close"):
        check_future_function(formula, "收盘")


# ------------------------- Task 3 / Fix round 1（裁定 K：7 项精确白名单）


def _deps_formula(names):
    """直接构造 Formula 以测 check_dependencies 本身，绕过加载层前置检查。"""
    data = _valid_data()
    return Formula(
        **{name: data[name] for name in FORMULA_FIELDS},
        entry_timing="收盘",
        signal_depends_on_close=True,
        calibration=dict(_CALIBRATION_SPEC),
        data_dependencies=list(names),
    )


def test_dependencies_exact_whitelist_ok():
    """完整 7 项（已有 4 + 外部 3）通过；顺序与常量拼接一致。"""
    whitelist = EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES
    assert whitelist == _EXISTING_DEPS_LITERAL + _EXTERNAL_DEPS_LITERAL
    assert len(whitelist) == 7
    assert check_dependencies(_deps_formula(whitelist)) is None
    assert check_dependencies(_deps_formula(reversed(whitelist))) is None
    assert check_dependencies(validate_formula(_valid_data())) is None


@pytest.mark.parametrize("missing", list(_EXISTING_DEPS_LITERAL))
def test_dependencies_missing_existing_raises(missing):
    """缺任一"当前已有"依赖：报错并点名缺哪项。"""
    names = [name for name in _DEPENDENCIES if name != missing]
    with pytest.raises(ValueError, match=re.escape(missing)):
        validate_formula({**_valid_data(), "data_dependencies": names})
    with pytest.raises(ValueError, match=re.escape(missing)):
        check_dependencies(_deps_formula(names))


@pytest.mark.parametrize("unknown", ["市场宽度等数据", "全市场上涨家数", "unknown"])
def test_dependencies_unknown_name_raises(unknown):
    """7 项之外混入未知/含糊名称：白名单拒绝并点名该名称。"""
    names = list(_EXISTING_DEPS_LITERAL + _EXTERNAL_DEPS_LITERAL) + [unknown]
    with pytest.raises(ValueError, match=re.escape(unknown)):
        validate_formula({**_valid_data(), "data_dependencies": names})
    with pytest.raises(ValueError, match="白名单"):
        check_dependencies(_deps_formula(names))


def test_dependencies_duplicate_name_raises():
    """重复声明同样不是"恰好 7 项"：显式报错点名重复项。"""
    names = list(_EXISTING_DEPS_LITERAL + _EXTERNAL_DEPS_LITERAL)
    names.append(_EXTERNAL_DEPS_LITERAL[0])
    with pytest.raises(ValueError, match="重复声明"):
        check_dependencies(_deps_formula(names))


@pytest.mark.parametrize("missing", list(_EXTERNAL_DEPS_LITERAL))
def test_dependencies_missing_external_names_it(missing):
    """裁定 K 收紧后，缺外部项仍以"缺少外部数据依赖声明"点名该外部项。"""
    names = [name for name in _DEPENDENCIES if name != missing]
    with pytest.raises(ValueError, match="缺少外部数据依赖声明") as exc:
        check_dependencies(_deps_formula(names))
    assert missing in str(exc.value)
    with pytest.raises(ValueError, match=re.escape(missing)):
        validate_formula({**_valid_data(), "data_dependencies": names})


def test_dependencies_only_external_plus_unknown_raises():
    """复现 review 场景：3 外部依赖 + 随意名称不再是合法清单。"""
    formula = _deps_formula(list(_EXTERNAL_DEPS_LITERAL) + ["随手写的名字"])
    with pytest.raises(ValueError, match="随手写的名字"):
        check_dependencies(formula)


# ------------------------- Task 4：尾盘绝技正式公式实例

# 用相对于本测试文件的绝对路径定位实例，避免依赖 pytest 的 cwd；
# 语义与 brief 的 load_formula("stages/尾盘绝技.json") 完全一致。
_ROOT = Path(__file__).resolve().parent.parent
_TAIL_JSON = _ROOT / "stages" / "尾盘绝技.json"
_TAIL_MD = _ROOT / "docs" / "stages" / "尾盘绝技.md"

# spec「实现者默认决定 4」的逐条量化判定（brief Step 1 点名）。
_QUANTIFIED_DECISION_4 = (
    "MA30[t] > MA30[t-5]",
    "均线值位于开盘价与收盘价之间",
    "low <= MA10 <= close",
    "(MA5 - MA10) >= (close - MA5)",
    "MA5[t] < MA5[t-1]",
)
# spec「实现者默认决定 2」的量化口径（brief Step 1 点名 ±0.5% / ≥2% / 分仓 1/2）。
_QUANTIFIED_DECISION_2 = (
    "7 个交易日",
    "1.5 倍",
    "中位数",
    "最低值",
    "开盘价 + 基准振幅",
    "±0.5%",
    "≥2%",
    "1/2",
)


def _flatten(value) -> str:
    """把 str / dict / list 结构化规则折成可检索文本（含嵌套键名）。"""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return "\n".join(
            f"{key}\n{_flatten(item)}" for key, item in value.items()
        )
    if isinstance(value, (list, tuple)):
        return "\n".join(_flatten(item) for item in value)
    return str(value)


def _tail_raw() -> dict:
    return json.loads(_TAIL_JSON.read_text(encoding="utf-8-sig"))


def _tail_text() -> str:
    return _flatten(_tail_raw())


# 裁定 L：逐字 oracle 按 Markdown 章节标题锚定（标题到下一标题），
# 不再用硬编码行号切片读活文档，spec/brief 增删行不会错位致假失败/假通过。
_SPEC_PATH = (
    _ROOT / "docs" / "superpowers" / "specs"
    / "2026-12-20-bubble-尾盘绝技公式-design.md"
)
_BRIEF_PATH = (
    _ROOT / "docs" / "superpowers" / "plans" / "formula-briefs"
    / "task-4-brief.md"
)
_SPEC_FORMULA_HEADING = "标准 stage 公式"
_BRIEF_FORMULA_HEADING = "公式原文（spec 第 61–109 行，逐字使用）"
_FIELD_HEADINGS = (
    "字段 1：开仓前提（市场能见度）",
    "字段 2：买入条件（个股）",
    "字段 3：止损条件",
    "字段 4：平仓条件",
    "字段 5：止盈条件（高贝塔动态止盈）",
)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")

# 独立字面量 oracle：spec 第 61–109 行的逐字规则片段（brief 亦逐字收录）。
_VERBATIM_SPEC_FRAGMENTS = (
    "1. 大盘当日**收盘价站上 5 日均线**。盘中跌破但收盘收回也算站上；收盘在 MA5 下方则不允许开仓。",
    "3. 5/10/20/30 四根均线中，**至少 3 根穿过阳线实体**；若 30 日线也穿过（四根全穿）更好。",
    "三条都不满足或任一不满足 → 当日空仓，不执行买入。",
    "**与回测引擎的关系**：尾盘确认通常依赖当日收盘价，属于 `signal_depends_on_close=True`，按防未来函数规则应回退到**次日开盘成交**。若未来用分时数据在 14:50 前生成信号并声明不依赖收盘价，才可用尾盘成交。",
    "- **收盘跌破 MA30** 才止损；盘中跌穿但收盘收回不卖。",
    "1. 买入当天统计前 **5-7 个交易日**的平均日内振幅；明显放量日的振幅剔除。",
)


def _headings(text: str) -> list[tuple[int, str]]:
    """列出 Markdown 标题的 (级别, 标题文本)，供锚点解析与存在性断言。"""
    return [
        (len(match.group(1)), match.group(2).strip())
        for line in text.splitlines()
        if (match := _HEADING_RE.match(line))
    ]


def _section_lines(text: str, heading: str) -> list[str]:
    """按标题锚定抽取章节正文（标题到下一同级或更高级标题）。

    子标题（级别更深）属于本章节，仍保留在结果里；定位不到标题时显式报错
    并列出可用标题，避免"切到空列表"变成假通过。
    """
    lines = text.splitlines()
    for start, line in enumerate(lines):
        match = _HEADING_RE.match(line)
        if match and match.group(2).strip() == heading:
            level = len(match.group(1))
            break
    else:
        raise AssertionError(
            f"找不到章节标题：{heading!r}；可用标题 {_headings(text)}"
        )
    end = len(lines)
    for index in range(start + 1, len(lines)):
        match = _HEADING_RE.match(lines[index])
        if match and len(match.group(1)) <= level:
            end = index
            break
    return lines[start + 1:end]


def _oracle_rule_lines() -> list[str]:
    """spec「标准 stage 公式」+ brief「公式原文」两章节内的逐字规则行。"""
    sections = _section_lines(
        _SPEC_PATH.read_text(encoding="utf-8"), _SPEC_FORMULA_HEADING
    ) + _section_lines(
        _BRIEF_PATH.read_text(encoding="utf-8"), _BRIEF_FORMULA_HEADING
    )
    return [
        line.strip()
        for line in sections
        if line.strip() and not line.lstrip().startswith("#")
    ]


def test_tail_formula_loads():
    """brief 用例：实例可被 load_formula 加载，五字段非空且元信息合法。"""
    formula = load_formula(_TAIL_JSON)
    assert isinstance(formula, Formula)
    for name in FORMULA_FIELDS:
        value = getattr(formula, name)
        assert isinstance(value, (str, dict, list)), f"{name} 类型非法"
        assert value, f"{name} 不得为空"
    # 裁定 A / E（Stage 4 修订）：收盘成交 + 显式声明依赖收盘价，盘后固定价格交易合法。
    assert formula.entry_timing == "收盘"
    assert formula.signal_depends_on_close is True
    # 裁定 G / J：读取 Formula.calibration 断言默认值前先复校。
    assert validate_calibration(formula.calibration) is None
    assert formula.calibration == _CALIBRATION_DEFAULTS
    # Task 3 的两个契约在真实实例上必须通过（加载即把关）。
    assert check_future_function(formula, formula.entry_timing) is None
    assert check_dependencies(formula) is None


def test_tail_formula_core_rules_present():
    """brief 用例：买入条件含尾盘绝技核心细节，不得删成日线简化版。"""
    buy = _flatten(_tail_raw()["买入条件"])
    for keyword in (
        "MA30",
        "30 日均线方向向上",
        "至少 3 根穿过阳线实体",
        "至少 3 根均线穿实体",
        "10 日线向上托起股价",
        "10 日线托起",
        "触碰到 10 日线",
        "触碰 MA10",
        "头重脚轻",
        "不头重脚轻",
        "5 日线向下",
        "坚决不开仓",
        "尾盘最后 5-10 分钟",
        "打底仓 20%",
        "加 30%",
    ):
        assert keyword in buy, f"买入条件缺少核心规则：{keyword}"
    # 五段规则原文逐字保留：按裁定 L 的标题锚点取 spec/brief 规则行，
    # 每一行都必须在 JSON 规则值与人读版中出现，不得删成"只能日线回测"的版本。
    md = _TAIL_MD.read_text(encoding="utf-8")
    text = _tail_text()
    rules = _oracle_rule_lines()
    assert len(rules) > 40
    for line in rules:
        if "与回测引擎的关系" in line:
            # Stage 4 收盘成交迁移：旧 spec/brief/md 中的 timing 段落仅作历史；
            # 策略条件仍须逐字保留，但 JSON 的 timing 描述已按新口径改写。
            assert line in md, f"Markdown 缺少历史逐字规则原文：{line}"
            continue
        assert line in text, f"JSON 缺少逐字规则原文：{line}"
        assert line in md, f"Markdown 缺少逐字规则原文：{line}"


def test_tail_formula_timing_description_updated_to_close():
    """旧 尾盘绝技 公式：仅 timing 与相关描述改为收盘；策略条件原文不动。"""
    raw = _tail_raw()
    assert raw["entry_timing"] == "收盘"
    assert raw["signal_depends_on_close"] is True
    text = _tail_text()
    assert "次日开盘" not in text
    for token in ("盘后固定价格交易", "当日收盘价成交", "max(open, 挂单价)"):
        assert token in text, token
    # 策略条件中的“尾盘最后 5-10 分钟 / 尾盘 14:50”等原文仍保留，不改策略。
    assert "尾盘最后 5-10 分钟" in _flatten(raw["买入条件"])
    assert "尾盘 14:50 左右" in _flatten(raw["开仓前提"])
    # 止损条件仍是收盘跌破 MA30。
    assert "close < ma(close, 30)" not in text  # 公式文字不写代码
    assert "收盘跌破 MA30" in _flatten(raw["止损条件"])


def test_tail_formula_verbatim_oracle_heading_anchors():
    """裁定 L 覆盖用例：锚点命中正确章节，抽出内容含逐字 spec 片段且不越界。"""
    spec_text = _SPEC_PATH.read_text(encoding="utf-8")
    brief_text = _BRIEF_PATH.read_text(encoding="utf-8")
    assert (2, _SPEC_FORMULA_HEADING) in _headings(spec_text)
    assert (2, _BRIEF_FORMULA_HEADING) in _headings(brief_text)
    for heading in _FIELD_HEADINGS:
        assert (3, heading) in _headings(spec_text), f"spec 缺字段标题：{heading}"
        assert (3, heading) in _headings(brief_text), f"brief 缺字段标题：{heading}"

    spec_section = "\n".join(_section_lines(spec_text, _SPEC_FORMULA_HEADING))
    brief_section = "\n".join(_section_lines(brief_text, _BRIEF_FORMULA_HEADING))
    for heading in _FIELD_HEADINGS:
        assert f"### {heading}" in spec_section and f"### {heading}" in brief_section
    for fragment in _VERBATIM_SPEC_FRAGMENTS:
        assert fragment in spec_section, f"spec 章节锚点漏掉逐字片段：{fragment}"
        assert fragment in brief_section, f"brief 章节锚点漏掉逐字片段：{fragment}"
    # 越界检查：停在下一同级标题，不能把后续章节混进 oracle。
    assert "数据依赖清单" not in spec_section
    assert "数据依赖清单" not in brief_section
    assert "Global Constraints" not in brief_section
    assert len(_oracle_rule_lines()) > 40
    # 行号漂移不变性：章节前/内部增删行后锚点仍命中同一批逐字片段。
    shifted_spec = "# 文件头新增行\n\n" + spec_text.replace(
        "### 字段 3：止损条件", "（章节内新增说明行）\n\n### 字段 3：止损条件", 1
    )
    shifted_section = "\n".join(_section_lines(shifted_spec, _SPEC_FORMULA_HEADING))
    for fragment in _VERBATIM_SPEC_FRAGMENTS:
        assert fragment in shifted_section, f"行号漂移后锚点漏掉片段：{fragment}"
    assert "数据依赖清单" not in shifted_section
    with pytest.raises(AssertionError, match="找不到章节标题"):
        _section_lines(spec_text, "这个标题不存在")


def test_tail_formula_quantified_rules():
    """brief 用例：默认决定 4 的五条判定与默认决定 2 的量化口径逐条写入。"""
    text = _tail_text()
    for token in _QUANTIFIED_DECISION_4 + _QUANTIFIED_DECISION_2:
        assert token in text, f"公式实例缺少量化判定：{token}"
    raw = _tail_raw()
    # 裁定 H：calibration 留空由 resolve_calibration 补全，不写自定义口径键；
    # amplitude_stat 合法值仅 median / min，不得写 minimum。
    assert raw["calibration"] == {}
    assert "minimum" not in text
    assert "median" in text and "min" in text
    assert "sh000001" in text
    assert "1800" in text and "1700" in text
    assert "前复权" in text


def test_tail_formula_dependencies_complete():
    """brief 用例：data_dependencies 恰为 已有 4 + 外部 3 共 7 项（裁定 C/K）。"""
    expected = list(EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES)
    assert len(expected) == 7
    raw = _tail_raw()
    assert raw["data_dependencies"] == expected
    assert len(set(raw["data_dependencies"])) == 7
    formula = load_formula(_TAIL_JSON)
    assert formula.data_dependencies == expected
    assert check_dependencies(formula) is None


def test_tail_formula_markdown_matches():
    """brief 用例：Markdown 权威版含五字段标题与三个外部依赖名，且与 JSON 一致。"""
    md = _TAIL_MD.read_text(encoding="utf-8")
    for name in FORMULA_FIELDS:
        assert re.search(r"^#{2,4} .*" + re.escape(name), md, flags=re.M), (
            f"Markdown 缺少字段标题：{name}"
        )
    for name in EXTERNAL_DEPENDENCIES + EXISTING_DEPENDENCIES:
        assert name in md, f"Markdown 依赖表缺少：{name}"
    # 依赖表区分已有/外部；口径默认值与防未来函数说明齐全。
    assert "当前已有" in md and "外部依赖" in md
    for key, value in _CALIBRATION_DEFAULTS.items():
        assert key in md and str(value) in md, f"Markdown 缺少口径默认值：{key}"
    assert "signal_depends_on_close" in md
    assert "未来函数" in md and "次日开盘成交" in md
    assert "median / min" in md and "minimum" not in md
    # 两份真源的量化判定逐字一致。
    text = _tail_text()
    for token in _QUANTIFIED_DECISION_4 + _QUANTIFIED_DECISION_2:
        assert token in text and token in md, f"JSON / Markdown 量化判定不一致：{token}"


# ------------------------- Task 5：标准模板规范与七字段映射

_STANDARD_DOC = _ROOT / "docs" / "stage-formula-standard.md"
_STAGE_TIMING_FIELDS = ("entry_timing", "exit_timing")
# 独立字面量 oracle：裁定 B 要求 5 项映射值恰为七字段去掉两 timing 后的五项。
_STAGE_VALUE_FIELDS_LITERAL = (
    "open_condition",
    "buy_condition",
    "stop_loss",
    "close_condition",
    "take_profit",
)
_STANDARD_SECTIONS = (
    "JSON 结构",
    "字段取值",
    "写法约定",
    "口径覆盖规则",
    "外部依赖声明规则",
    "防未来函数契约",
    "七字段映射表",
)


def _stage_formula() -> Formula:
    """Task 4 正式公式实例，作为七字段映射的验收基准。"""
    return load_formula(_TAIL_JSON)


def test_formula_to_stage_mapping():
    """裁定 B：映射共 5 项，值恰为 stage.REQUIRED_FIELDS 去掉两 timing 后五项。"""
    expected = tuple(
        name for name in stage.REQUIRED_FIELDS if name not in _STAGE_TIMING_FIELDS
    )
    assert isinstance(FORMULA_TO_STAGE, dict)
    assert len(FORMULA_TO_STAGE) == 5
    assert tuple(FORMULA_TO_STAGE) == FORMULA_FIELDS
    assert tuple(FORMULA_TO_STAGE.values()) == expected
    assert expected == _STAGE_VALUE_FIELDS_LITERAL
    assert all(isinstance(name, str) for name in FORMULA_TO_STAGE.values())
    assert set(FORMULA_TO_STAGE.values()).isdisjoint(_STAGE_TIMING_FIELDS)


def test_to_stage_fields_keys():
    """to_stage_fields 恰好返回 7 个键，键序与 stage.REQUIRED_FIELDS 逐字一致。"""
    fields = to_stage_fields(_stage_formula())
    assert isinstance(fields, dict)
    assert len(fields) == 7
    assert tuple(fields) == stage.REQUIRED_FIELDS
    assert set(fields) == set(stage.REQUIRED_FIELDS)


def test_formula_to_stage_mapping_only_carries_fields():
    """只做字段搬运：五字段值原样搬过去，不生成信号、不解析表达式。"""
    formula = _stage_formula()
    fields = to_stage_fields(formula)
    for chinese, stage_name in FORMULA_TO_STAGE.items():
        assert fields[stage_name] == getattr(formula, chinese)
        assert fields[stage_name] is getattr(formula, chinese)
    assert fields["entry_timing"] == formula.entry_timing == "收盘"
    assert fields["exit_timing"] in stage.TIMINGS
    assert fields["exit_timing"] == "收盘"
    for name in (
        "signal",
        "calibration",
        "data_dependencies",
        "signal_depends_on_close",
    ):
        assert name not in fields, f"to_stage_fields 不得额外产出 {name}"


def test_formula_to_stage_mapping_exit_timing_explicit():
    """timing 由调用方显式给：仅 收盘 合法，旧 尾盘 / 次日开盘 与其它枚举报错。"""
    formula = validate_formula(_valid_data())
    fields = to_stage_fields(formula, exit_timing="收盘")
    assert fields["entry_timing"] == "收盘"
    assert fields["exit_timing"] == "收盘"
    assert tuple(fields) == stage.REQUIRED_FIELDS
    for bad in ("尾盘", "次日开盘", "盘中"):
        with pytest.raises(ValueError, match="exit_timing"):
            to_stage_fields(formula, exit_timing=bad)


def test_formula_to_stage_mapping_allows_close_dependent_formula():
    """收盘 + 依赖收盘价不再冲突：默认搬运成功；旧 timing 仍按非法枚举拒绝。"""
    formula = _stage_formula()
    assert formula.signal_depends_on_close is True
    fields = to_stage_fields(formula)
    assert fields["entry_timing"] == "收盘"
    assert fields["exit_timing"] == "收盘"
    with pytest.raises(ValueError, match="exit_timing") as exc:
        to_stage_fields(formula, exit_timing="尾盘")
    message = str(exc.value)
    assert "收盘" in message
    assert "未来函数" not in message


def test_exit_timing_old_value_rejected_names_actual_field():
    """契约的 field 参数仍点名实际字段；旧 尾盘 / 次日开盘 按非法枚举报错。"""
    formula = _stage_formula()
    with pytest.raises(ValueError, match="exit_timing") as exc:
        check_future_function(formula, "尾盘", field="exit_timing")
    text = str(exc.value)
    assert "exit_timing" in text
    assert "收盘" in text
    with pytest.raises(ValueError, match="entry_timing") as default_exc:
        check_future_function(formula, "次日开盘")
    assert "entry_timing" in str(default_exc.value)
    with pytest.raises(ValueError, match="exit_timing"):
        check_future_function(formula, "盘中", field="exit_timing")
    assert check_future_function(formula, "收盘", field="exit_timing") is None


def test_formula_to_stage_mapping_revalidates_calibration_ruling_g():
    """裁定 G：读取 Formula.calibration 前先 validate_calibration 复校。"""
    formula = _stage_formula()
    assert isinstance(formula.calibration, dict)  # 不递归冻结
    formula.calibration["breadth_up_threshold"] = -1
    with pytest.raises(ValueError, match="breadth_up_threshold"):
        to_stage_fields(formula)


def test_standard_doc_covers_all():
    """旧规范文档（历史）含七字段名、五字段中文名与外部依赖名；timing 仅 收盘。"""
    text = _STANDARD_DOC.read_text(encoding="utf-8")
    for name in stage.REQUIRED_FIELDS:
        assert name in text, f"规范文档缺少七字段名：{name}"
    for name in FORMULA_FIELDS:
        assert name in text, f"规范文档缺少五字段中文名：{name}"
    assert stage.TIMINGS == ("收盘",)
    for timing in stage.TIMINGS:
        assert timing in text, f"规范文档缺少 timing 枚举：{timing}"
    assert len(EXTERNAL_DEPENDENCIES) == 3
    for name in EXTERNAL_DEPENDENCIES:
        assert name in text, f"规范文档缺少外部依赖名：{name}"


@pytest.mark.parametrize("section", _STANDARD_SECTIONS)
def test_standard_doc_sections_defined(section):
    """规范文档须以章节定义 brief Step 4 的七类规则。"""
    text = _STANDARD_DOC.read_text(encoding="utf-8")
    assert re.search(r"^#{2,3} .*" + re.escape(section), text, flags=re.M), (
        f"规范文档缺少章节：{section}"
    )


def test_standard_doc_mapping_table():
    """七字段映射表逐行可核对：5 个中文名各对应一个 stage 字段。"""
    lines = _STANDARD_DOC.read_text(encoding="utf-8").splitlines()
    for chinese, stage_name in FORMULA_TO_STAGE.items():
        assert any(chinese in line and stage_name in line for line in lines), (
            f"映射表缺少 {chinese} → {stage_name}"
        )
    for timing in _STAGE_TIMING_FIELDS:
        assert any(timing in line and "|" in line for line in lines), (
            f"映射表缺少 timing 行：{timing}"
        )


# ------------------------- 最终审查修复波（裁定 O / P）

# 裁定 P：3 种基本空值 × 5 字段；另加"等价空结构"（全空的嵌套容器）。
_EMPTY_FIELD_VALUES = ("", {}, [])
_EQUIVALENT_EMPTY_VALUES = (
    {"规则": []},
    {"字段": "", "规则": []},
    [""],
    [{}],
)


@pytest.mark.parametrize("field", _EXPECTED_FIELDS)
@pytest.mark.parametrize("bad", _EMPTY_FIELD_VALUES)
def test_formula_empty_field_value_raises(field, bad):
    """裁定 P："" / {} / [] 漏填整段规则不得静默通过，报错须点名字段。"""
    data = _valid_data()
    data[field] = bad
    with pytest.raises(ValueError, match=field):
        validate_formula(data)


@pytest.mark.parametrize("field", _EXPECTED_FIELDS)
@pytest.mark.parametrize("bad", _EQUIVALENT_EMPTY_VALUES)
def test_formula_equivalent_empty_structure_raises(field, bad):
    """裁定 P：全空的等价嵌套结构同样拒绝并点名字段。"""
    data = _valid_data()
    data[field] = bad
    with pytest.raises(ValueError, match=field):
        validate_formula(data)


def test_tail_formula_still_loads_after_empty_check(tmp_path):
    """裁定 P/D：收紧后正式实例仍能 load_formula，且五字段确有内容。"""
    formula = load_formula(_TAIL_JSON)
    assert isinstance(formula, Formula)
    for name in FORMULA_FIELDS:
        value = getattr(formula, name)
        assert value, f"{name} 不得为空"
        assert value != "" and value != {} and value != []
    # 加载路径与字典路径都不受新增空值检查影响。
    assert validate_formula(_tail_raw()) is not None
    assert load_formula(_write(tmp_path, _tail_raw())) is not None


def test_doc_whitelist_is_strategy_specific():
    """裁定 O：§2/§4 与 check_dependencies docstring 均标注白名单专用性。"""
    text = _STANDARD_DOC.read_text(encoding="utf-8")
    phrase = "尾盘绝技专用"
    guidance = "新增策略须先扩充/参数化常量再加载"
    assert phrase in text
    assert guidance in text
    section_two = "\n".join(_section_lines(text, "2. 写法约定"))
    section_four = "\n".join(_section_lines(text, "4. 外部依赖声明规则"))
    assert phrase in section_two and guidance in section_two
    assert phrase in section_four and guidance in section_four
    docstring = check_dependencies.__doc__ or ""
    assert phrase in docstring and guidance in docstring
    # 白名单本身仍是裁定 K 的 7 项，未改成可注入实现。
    assert len(EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES) == 7
    assert "EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES" in text
