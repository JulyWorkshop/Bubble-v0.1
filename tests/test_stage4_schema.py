"""Stage 4 stage v2 schema / 严格校验（bubble.stage4.schema）离线单元测试。

覆盖（task-2-brief.md / 设计 §5、§7.1–§7.4）：
  - 精确公共接口、frozen dataclass 字段与签名；
  - 顶层键恰好为白名单（description 可选）、缺键/多键/非字符串键/非 Mapping；
  - schema_version 仅接受整数 1（bool/浮点/字符串/NaN 拒绝）；
  - stage_id 正则边界、name/description 类型与长度、三个条件列表非空 list[str]；
  - 通过 expr 的 parse_entry_condition/parse_stop_loss/parse_price 做权限校验，
    错误 path 精确到列表下标与 close_condition/take_profit 的嵌套字段；
  - close_condition 允许 up/down，take_profit 仅允许 up；
  - 错误累积、错误结构（{"path","message"}）、StageValidationError.errors/str；
  - load_stage_file 的 *.stage.json 后缀、文件名与 stage_id 一致、UTF-8/BOM、
    非法 JSON、NaN/Infinity 常量、重复键、expected_stage_id；
  - 不调用 eval/exec、不写文件、不修改入参。

所有用例均为内存数据或 tmp_path 合成文件；不联网、不读真实行情、不写真实目录。
错误 path 约定（2026-12-21 Lead 裁定）：``.errors[].path`` 是可直接用于修改 JSON
的相对路径，如 ``buy_condition[1]``、``close_condition.price``、缺顶层键直接
``close_condition``；对象整体/文件级根错误用 ``$``。``path`` 参数只作为
``str(exc)`` 的来源上下文（默认 ``<memory>`` 或文件路径），不拼进错误 path。
"""

from __future__ import annotations

import builtins
import copy
import dataclasses
import inspect
import json
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

import bubble.stage4.schema as schema
from bubble.stage4.expr import ParsedExpression
from bubble.stage4.schema import (
    PriceRule,
    StageSpec,
    StageValidationError,
    load_stage_dict,
    load_stage_file,
    validate_stage_dict,
)


# --------------------------------------------------------------------------- helpers


ROOT = "stage"
_OMIT = object()

_BASE_VALID: dict[str, Any] = {
    "schema_version": 1,
    "stage_id": "ma_cross_volume",
    "name": "均线金叉放量",
    "description": "5日均线上穿20日均线且放量（可选说明）",
    "open_condition": [
        "market_close > ma(market_close, 5)",
        "up_count >= 1800",
        "limit_down_count < 15",
    ],
    "buy_condition": [
        "ma(close, 5) > ma(close, 20)",
        "close > open",
        "volume > ma(volume, 5) * 1.5",
    ],
    "stop_loss": ["close < entry_price * 0.95"],
    "close_condition": {"direction": "down", "price": "entry_price"},
    "take_profit": {"direction": "up", "price": "entry_price * 1.10"},
}

_LIST_FIELDS = ("open_condition", "buy_condition", "stop_loss")
_DIRECTION_BY_FIELD = {"close_condition": "down", "take_profit": "up"}


def _valid(**overrides: Any) -> dict[str, Any]:
    """返回独立可变的合法样本；overrides 值为 _OMIT 时删除该键。"""
    data = copy.deepcopy(_BASE_VALID)
    for key, value in overrides.items():
        if value is _OMIT:
            data.pop(key, None)
        else:
            data[key] = value
    return data


def _rule(field: str, price: Any, *, direction: Any = _OMIT) -> dict[str, Any]:
    """构造 close_condition/take_profit 的嵌套对象（可省略 direction）。"""
    obj: dict[str, Any] = {}
    if direction is not _OMIT:
        obj["direction"] = direction
    else:
        obj["direction"] = _DIRECTION_BY_FIELD[field]
    if price is not _OMIT:
        obj["price"] = price
    return obj


def _paths(errors: list[dict[str, str]]) -> list[str]:
    return [e["path"] for e in errors]


def _assert_error_shape(errors: Any) -> None:
    assert isinstance(errors, list)
    for err in errors:
        assert isinstance(err, dict), err
        assert set(err) == {"path", "message"}, err
        assert isinstance(err["path"], str) and err["path"], err
        assert isinstance(err["message"], str) and err["message"], err


def _expect_only(data: Any, expected_path: str, **kwargs: Any) -> dict[str, str]:
    errors = validate_stage_dict(data, **kwargs)
    _assert_error_shape(errors)
    assert _paths(errors) == [expected_path], errors
    return errors[0]


def _load_raises(data: Any, **kwargs: Any) -> StageValidationError:
    with pytest.raises(StageValidationError) as excinfo:
        load_stage_dict(data, **kwargs)
    exc = excinfo.value
    assert isinstance(exc, ValueError)
    assert isinstance(exc.errors, tuple)
    assert all(isinstance(err, dict) for err in exc.errors)
    _assert_error_shape(list(exc.errors))
    return exc


def _write_stage(
    tmp_path: Path,
    data: dict[str, Any],
    filename: str | None = None,
    *,
    encoding: str = "utf-8",
) -> Path:
    name = filename if filename is not None else f"{data['stage_id']}.stage.json"
    path = tmp_path / name
    path.write_text(
        json.dumps(data, ensure_ascii=False, allow_nan=False),
        encoding=encoding,
    )
    return path


def _write_raw(tmp_path: Path, filename: str, text: str | bytes) -> Path:
    path = tmp_path / filename
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8")
    return path


def _file_exc(path: Path, **kwargs: Any) -> StageValidationError:
    with pytest.raises(StageValidationError) as excinfo:
        load_stage_file(path, **kwargs)
    exc = excinfo.value
    assert isinstance(exc, ValueError)
    assert isinstance(exc.errors, tuple)
    _assert_error_shape(list(exc.errors))
    return exc


# --------------------------------------------------------------------------- 公共接口


def test_public_exports_include_exact_required_names() -> None:
    assert set(schema.__all__) == {
        "PriceRule",
        "StageSpec",
        "StageValidationError",
        "validate_stage_dict",
        "load_stage_dict",
        "load_stage_file",
    }
    for name in schema.__all__:
        assert hasattr(schema, name)


def test_validate_stage_dict_signature_and_defaults() -> None:
    sig = inspect.signature(validate_stage_dict)
    params = list(sig.parameters.values())
    assert [p.name for p in params] == ["data", "path"]
    assert params[0].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert params[1].kind is inspect.Parameter.KEYWORD_ONLY
    assert params[1].default == "stage"


def test_load_stage_dict_signature_and_defaults() -> None:
    sig = inspect.signature(load_stage_dict)
    params = list(sig.parameters.values())
    assert [p.name for p in params] == ["data", "path", "expected_stage_id"]
    assert params[0].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert params[1].kind is inspect.Parameter.KEYWORD_ONLY
    assert params[1].default == "<memory>"
    assert params[2].kind is inspect.Parameter.KEYWORD_ONLY
    assert params[2].default is None


def test_load_stage_file_signature() -> None:
    sig = inspect.signature(load_stage_file)
    params = list(sig.parameters.values())
    assert [p.name for p in params] == ["path"]
    assert params[0].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert params[0].default is inspect.Parameter.empty


def test_dataclass_fields_exact_order_and_frozen() -> None:
    assert dataclasses.is_dataclass(PriceRule)
    assert dataclasses.is_dataclass(StageSpec)
    assert [f.name for f in dataclasses.fields(PriceRule)] == ["direction", "price"]
    assert [f.name for f in dataclasses.fields(StageSpec)] == [
        "schema_version",
        "stage_id",
        "name",
        "description",
        "open_conditions",
        "buy_conditions",
        "stop_loss",
        "close_condition",
        "take_profit",
    ]
    assert PriceRule.__dataclass_params__.frozen is True
    assert StageSpec.__dataclass_params__.frozen is True

    spec = load_stage_dict(_valid())
    with pytest.raises(dataclasses.FrozenInstanceError):
        spec.name = "改名"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        spec.close_condition.direction = "up"  # type: ignore[misc]


def test_stage_validation_error_is_value_error_with_errors_tuple() -> None:
    err = StageValidationError(
        [{"path": "name", "message": "name 不能为空"}], stage_id="demo_stage"
    )
    assert isinstance(err, ValueError)
    assert err.errors == ({"path": "name", "message": "name 不能为空"},)
    assert isinstance(err.errors, tuple)
    text = str(err)
    assert "name" in text
    assert "name 不能为空" in text
    assert "demo_stage" in text
    assert "stage_id" in text
    # 直接构造时也归一化为仅含 path/message 的普通 dict。
    err2 = StageValidationError([{"path": "p", "message": "m", "extra": "x"}])  # type: ignore[dict-item]
    assert err2.errors == ({"path": "p", "message": "m"},)
    assert "stage_id=" not in str(err2)


# --------------------------------------------------------------------------- 合法加载 / roundtrip


def test_validate_valid_returns_empty_list() -> None:
    assert validate_stage_dict(_valid()) == []


def test_load_valid_returns_exact_stage_spec_fields() -> None:
    spec = load_stage_dict(_valid())
    assert isinstance(spec, StageSpec)
    assert spec.schema_version == 1
    assert type(spec.schema_version) is int
    assert spec.stage_id == "ma_cross_volume"
    assert spec.name == "均线金叉放量"
    assert spec.description == "5日均线上穿20日均线且放量（可选说明）"

    assert isinstance(spec.open_conditions, tuple)
    assert isinstance(spec.buy_conditions, tuple)
    assert isinstance(spec.stop_loss, tuple)
    assert all(isinstance(expr, ParsedExpression) for expr in spec.open_conditions)
    assert all(isinstance(expr, ParsedExpression) for expr in spec.buy_conditions)
    assert all(isinstance(expr, ParsedExpression) for expr in spec.stop_loss)

    assert [e.source for e in spec.open_conditions] == _BASE_VALID["open_condition"]
    assert [e.source for e in spec.buy_conditions] == _BASE_VALID["buy_condition"]
    assert [e.source for e in spec.stop_loss] == _BASE_VALID["stop_loss"]
    assert all(e.kind == "condition" for e in spec.open_conditions)
    assert all(e.kind == "condition" for e in spec.buy_conditions)
    assert all(e.kind == "condition" for e in spec.stop_loss)

    # 选择若干表达式锁定解析元数据。
    assert spec.open_conditions[0].lookback == 4  # ma(market_close, 5)
    assert spec.open_conditions[0].required_columns == ("market_close",)
    assert spec.buy_conditions[0].lookback == 19  # ma(close, 20)
    assert spec.buy_conditions[0].required_columns == ("close",)
    assert spec.buy_conditions[2].required_columns == ("volume",)
    assert spec.stop_loss[0].required_columns == ("close", "entry_price")

    assert isinstance(spec.close_condition, PriceRule)
    assert spec.close_condition.direction == "down"
    assert spec.close_condition.price.kind == "price"
    assert spec.close_condition.price.source == "entry_price"
    assert spec.close_condition.price.required_columns == ("entry_price",)
    assert isinstance(spec.take_profit, PriceRule)
    assert spec.take_profit.direction == "up"
    assert spec.take_profit.price.kind == "price"
    assert spec.take_profit.price.source == "entry_price * 1.10"
    assert spec.take_profit.price.required_columns == ("entry_price",)

    # 与按规范独立解析的结果 roundtrip 相等（path 不属于 dataclass 字段/相等性）。
    assert spec == StageSpec(
        schema_version=1,
        stage_id="ma_cross_volume",
        name="均线金叉放量",
        description="5日均线上穿20日均线且放量（可选说明）",
        open_conditions=tuple(spec.open_conditions),
        buy_conditions=tuple(spec.buy_conditions),
        stop_loss=tuple(spec.stop_loss),
        close_condition=spec.close_condition,
        take_profit=spec.take_profit,
    )


def test_description_is_optional_and_defaults_to_empty_string() -> None:
    data = _valid(description=_OMIT)
    assert "description" not in data
    assert validate_stage_dict(data) == []
    spec = load_stage_dict(data)
    assert spec.description == ""
    assert spec.name == _BASE_VALID["name"]


def test_empty_description_is_allowed() -> None:
    assert load_stage_dict(_valid(description="")).description == ""


def test_roundtrip_boundary_lengths_and_unicode() -> None:
    stage_id = "a" + "b" * 63
    name = "名" * 100
    description = "说" * 2000
    spec = load_stage_dict(
        _valid(stage_id=stage_id, name=name, description=description)
    )
    assert spec.stage_id == stage_id
    assert spec.name == name
    assert spec.description == description
    assert len(spec.stage_id) == 64
    assert len(spec.name) == 100
    assert len(spec.description) == 2000


def test_minimum_boundaries_accepted() -> None:
    spec = load_stage_dict(
        _valid(
            stage_id="ab",
            name="x",
            description="",
            open_condition=["1 == 1"],
            buy_condition=["True"],
            stop_loss=["False"],
        )
    )
    assert spec.stage_id == "ab"
    assert spec.name == "x"
    assert spec.open_conditions[0].required_columns == ()
    assert spec.buy_conditions[0].source == "True"
    assert spec.stop_loss[0].source == "False"


def test_mapping_inputs_are_accepted_at_top_and_nested() -> None:
    data = MappingProxyType(
        {
            **_valid(),
            "close_condition": MappingProxyType(
                {"direction": "down", "price": "entry_price"}
            ),
            "take_profit": MappingProxyType(
                {"direction": "up", "price": "entry_price * 1.10"}
            ),
        }
    )
    assert validate_stage_dict(data) == []
    spec = load_stage_dict(data)
    assert spec.close_condition.direction == "down"
    assert spec.take_profit.direction == "up"


def test_name_and_description_preserve_original_text() -> None:
    spec = load_stage_dict(
        _valid(name=" 带前后空格的名字 ", description=" 说明\n第二行 ")
    )
    assert spec.name == " 带前后空格的名字 "
    assert spec.description == " 说明\n第二行 "


def test_load_does_not_mutate_input_and_does_not_share_mutables() -> None:
    data = _valid()
    original = copy.deepcopy(data)
    assert validate_stage_dict(data) == []
    assert data == original

    spec = load_stage_dict(data)
    assert data == original

    # 加载后修改入参，不影响已加载 StageSpec 的 tuple / PriceRule。
    data["open_condition"].append("close > open")
    data["stop_loss"][0] = "close < open"
    data["close_condition"]["price"] = "open"
    data["take_profit"]["direction"] = "down"
    assert [e.source for e in spec.open_conditions] == original["open_condition"]
    assert spec.stop_loss[0].source == "close < entry_price * 0.95"
    assert spec.close_condition.price.source == "entry_price"
    assert spec.take_profit.direction == "up"


def test_invalid_input_is_not_mutated() -> None:
    data = _valid(name="", buy_condition=["entry_price > 0"])
    original = copy.deepcopy(data)
    validate_stage_dict(data)
    _load_raises(data)
    assert data == original


def test_parsed_expression_runtime_errors_use_relative_json_paths() -> None:
    spec = load_stage_dict(_valid(), path="cfg")
    with pytest.raises(ValueError) as close_exc:
        spec.close_condition.price.evaluate({}, length=2)
    assert "close_condition.price" in str(close_exc.value)
    assert "cfg" not in str(close_exc.value)
    with pytest.raises(ValueError) as buy_exc:
        spec.buy_conditions[1].evaluate({}, length=2)
    assert "buy_condition[1]" in str(buy_exc.value)
    assert "cfg" not in str(buy_exc.value)


def test_stop_loss_accepts_entry_price_and_holding_days() -> None:
    spec = load_stage_dict(
        _valid(stop_loss=["close < entry_price * 0.95", "holding_days >= 10"])
    )
    assert len(spec.stop_loss) == 2
    assert spec.stop_loss[0].required_columns == ("close", "entry_price")
    assert spec.stop_loss[1].required_columns == ("holding_days",)
    assert all(e.kind == "condition" for e in spec.stop_loss)


def test_constant_boolean_conditions_are_allowed() -> None:
    spec = load_stage_dict(
        _valid(open_condition=["1 == 1"], buy_condition=["True"], stop_loss=["False"])
    )
    assert [e.source for e in spec.open_conditions] == ["1 == 1"]
    assert [e.source for e in spec.buy_conditions] == ["True"]
    assert [e.source for e in spec.stop_loss] == ["False"]
    assert all(e.required_columns == () for e in spec.open_conditions)


# --------------------------------------------------------------------------- 顶层键严格性


@pytest.mark.parametrize(
    "key",
    [
        "schema_version",
        "stage_id",
        "name",
        "open_condition",
        "buy_condition",
        "stop_loss",
        "close_condition",
        "take_profit",
    ],
)
def test_missing_required_top_level_key_reports_path(key: str) -> None:
    data = _valid(**{key: _OMIT})
    err = _expect_only(data, f"{key}")
    assert "缺少" in err["message"]
    assert key in err["message"]
    exc = _load_raises(data)
    assert list(exc.errors) == [err]


@pytest.mark.parametrize(
    "key",
    [
        "entry_timing",
        "exit_timing",
        "signal_depends_on_close",
        "data_dependencies",
        "timing",
        "extra",
        "open_conditions",
        "schema_version_",
    ],
)
def test_unknown_top_level_key_reports_path_and_allowed_keys(key: str) -> None:
    data = _valid()
    data[key] = "x"
    err = _expect_only(data, key)
    msg = err["message"]
    assert "未知" in msg
    assert key in msg
    for allowed in (
        "schema_version",
        "stage_id",
        "name",
        "description",
        "open_condition",
        "buy_condition",
        "stop_loss",
        "close_condition",
        "take_profit",
    ):
        assert allowed in msg, (allowed, msg)


def test_unknown_and_missing_top_level_keys_accumulate() -> None:
    data = _valid()
    data.pop("name")
    data["entry_timing"] = "收盘"
    data["foo"] = 1
    errors = validate_stage_dict(data)
    _assert_error_shape(errors)
    assert set(_paths(errors)) == {"entry_timing", "foo", "name"}
    assert len(errors) == 3
    by_path = {e["path"]: e["message"] for e in errors}
    assert "未知" in by_path["entry_timing"]
    assert "未知" in by_path["foo"]
    assert "缺少" in by_path["name"]


def test_unknown_key_with_non_string_key_does_not_crash() -> None:
    data = _valid()
    data[7] = "x"  # type: ignore[index]
    errors = validate_stage_dict(data)
    assert _paths(errors) == ["7"]
    assert "未知" in errors[0]["message"]
    assert "7" in errors[0]["message"]


def test_top_level_errors_do_not_stop_field_validation() -> None:
    data = _valid(schema_version=2, name="")
    data.pop("description")
    data["extra"] = 1
    errors = validate_stage_dict(data)
    assert set(_paths(errors)) == {
        "extra",
        "schema_version",
        "name",
    }
    assert len(errors) == 3


@pytest.mark.parametrize("value", [None, [], "not-a-mapping", 42, True])
def test_validate_non_mapping_returns_error_instead_of_raising(value: Any) -> None:
    errors = validate_stage_dict(value)
    _assert_error_shape(errors)
    assert _paths(errors) == ["$"]
    msg = errors[0]["message"]
    assert "JSON 对象" in msg
    assert "Mapping" in msg
    assert type(value).__name__ in msg


def test_validate_non_mapping_root_error_ignores_context_path() -> None:
    errors = validate_stage_dict(None, path="report.case")
    assert _paths(errors) == ["$"]
    assert "JSON 对象" in errors[0]["message"]


@pytest.mark.parametrize("value", [None, [], "not-a-mapping", 42, True])
def test_load_non_mapping_raises_stage_validation_error(value: Any) -> None:
    exc = _load_raises(value)
    assert _paths(list(exc.errors)) == ["$"]
    assert "JSON 对象" in exc.errors[0]["message"]
    assert "stage_id=" not in str(exc)
    assert "<memory>" in str(exc)
    assert exc.path == "<memory>"


def test_load_non_mapping_custom_path_and_expected_id() -> None:
    exc = _load_raises([], path="cfg", expected_stage_id="demo_stage")
    assert _paths(list(exc.errors)) == ["$"]
    assert "cfg" in str(exc)
    assert "- $:" in str(exc)
    assert "来源=cfg" in str(exc)


def test_missing_description_with_other_errors_still_reports_only_real_errors() -> None:
    errors = validate_stage_dict(_valid(description=_OMIT, schema_version=2))
    assert _paths(errors) == ["schema_version"]


# --------------------------------------------------------------------------- schema_version


@pytest.mark.parametrize(
    "value",
    [0, 2, -1, 1.0, 2.0, "1", "1.0", None, [], {}, [1]],
)
def test_schema_version_rejects_non_exact_one(value: Any) -> None:
    err = _expect_only(_valid(schema_version=value), "schema_version")
    msg = err["message"]
    assert "schema_version" in msg
    assert "1" in msg
    assert type(value).__name__ in msg
    _load_raises(_valid(schema_version=value))


@pytest.mark.parametrize("value", [True, False])
def test_schema_version_bool_is_not_an_int(value: bool) -> None:
    err = _expect_only(_valid(schema_version=value), "schema_version")
    msg = err["message"]
    assert "bool" in msg
    assert "整数" in msg
    assert "1" in msg


@pytest.mark.parametrize("value", [1.0, "1"])
def test_schema_version_float_or_numeric_string_rejected(value: Any) -> None:
    err = _expect_only(_valid(schema_version=value), "schema_version")
    assert "整数" in err["message"]
    assert type(value).__name__ in err["message"]


@pytest.mark.parametrize("value", [0, 2, -1])
def test_schema_version_other_ints_rejected_with_actual_value(value: int) -> None:
    err = _expect_only(_valid(schema_version=value), "schema_version")
    assert "仅支持" in err["message"]
    assert str(value) in err["message"]


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_schema_version_nonfinite_float_rejected(value: float) -> None:
    err = _expect_only(_valid(schema_version=value), "schema_version")
    assert "整数" in err["message"]
    assert "float" in err["message"]


def test_schema_version_error_is_single_and_does_not_block_other_fields() -> None:
    errors = validate_stage_dict(_valid(schema_version=True, name=""))
    assert _paths(errors) == ["schema_version", "name"]


# --------------------------------------------------------------------------- stage_id / expected_stage_id


@pytest.mark.parametrize(
    "value",
    ["ab", "a0", "a_b", "ab__c", "ma_cross_volume", "a" + "b" * 63, "z9_" + "x" * 61],
)
def test_valid_stage_ids_accepted(value: str) -> None:
    assert len(value) in (2, 64) or value in {"a0", "a_b", "ab__c", "ma_cross_volume"}
    assert validate_stage_dict(_valid(stage_id=value)) == []
    assert load_stage_dict(_valid(stage_id=value)).stage_id == value


@pytest.mark.parametrize(
    "value",
    [
        "",
        "a",
        "A",
        "Ab",
        "aB",
        "1ab",
        "_ab",
        "ab-c",
        "ab c",
        "ab.c",
        "ab/c",
        "ab\n",
        "ab\t",
        "a" * 65,
        "中文",
        "aé",
        "ab$",
    ],
)
def test_invalid_stage_id_strings_rejected(value: str) -> None:
    err = _expect_only(_valid(stage_id=value), "stage_id")
    msg = err["message"]
    assert "stage_id" in msg
    assert "格式非法" in msg
    assert "正则" in msg
    assert "小写" in msg
    assert "2–64" in msg
    assert repr(value) in msg


def test_stage_id_all_underscore_suffix_still_valid() -> None:
    value = "a" + "_" * 63
    assert load_stage_dict(_valid(stage_id=value)).stage_id == value


@pytest.mark.parametrize(
    "value", [None, 123, 1.5, True, ["ab"], {"id": "ab"}, b"ab"]
)
def test_non_string_stage_id_rejected(value: Any) -> None:
    err = _expect_only(_valid(stage_id=value), "stage_id")
    msg = err["message"]
    assert "字符串" in msg
    assert type(value).__name__ in msg
    assert "正则" in msg


def test_load_stage_dict_expected_stage_id_match_ok() -> None:
    spec = load_stage_dict(_valid(), expected_stage_id="ma_cross_volume")
    assert spec.stage_id == "ma_cross_volume"


def test_load_stage_dict_expected_stage_id_mismatch() -> None:
    exc = _load_raises(_valid(), expected_stage_id="other_stage")
    assert list(exc.errors) == [
        {
            "path": "stage_id",
            "message": (
                "stage_id 'ma_cross_volume' 与 expected_stage_id 期望的 "
                "'other_stage' 不一致"
            ),
        }
    ]
    assert exc.stage_id == "ma_cross_volume"
    text = str(exc)
    assert "stage_id='ma_cross_volume'" in text
    assert "来源=<memory>" in text
    assert "- stage_id:" in text
    assert "other_stage" in text
    assert "expected_stage_id" in text


def test_load_stage_dict_expected_mismatch_accumulates_with_field_errors() -> None:
    data = _valid(stage_id="alpha", name="")
    exc = _load_raises(data, path="cfg", expected_stage_id="beta")
    assert set(_paths(list(exc.errors))) == {"stage_id", "name"}
    assert len(exc.errors) == 2
    assert _paths(list(exc.errors))[0] == "stage_id"
    assert exc.stage_id == "alpha"
    assert "来源=cfg" in str(exc)
    assert "- stage_id:" in str(exc)
    assert "- name:" in str(exc)
    assert "beta" in str(exc)
    assert "cfg.stage_id" not in str(exc)
    assert "cfg.name" not in str(exc)


def test_expected_stage_id_match_does_not_mask_other_validation_errors() -> None:
    exc = _load_raises(_valid(name=""), expected_stage_id="ma_cross_volume")
    assert _paths(list(exc.errors)) == ["name"]
    assert exc.stage_id == "ma_cross_volume"


def test_expected_stage_id_mismatch_only_adds_error_when_stage_id_is_string() -> None:
    exc = _load_raises(_valid(stage_id=None), expected_stage_id="anything")
    assert _paths(list(exc.errors)) == ["stage_id"]
    assert "字符串" in exc.errors[0]["message"]
    assert "expected_stage_id" not in exc.errors[0]["message"]


def test_load_stage_dict_context_path_does_not_change_relative_paths() -> None:
    data = _valid(name="", buy_condition=["entry_price > 0"])
    errors = validate_stage_dict(data, path="report.case")
    assert _paths(errors) == ["name", "buy_condition[0]"]
    assert errors == validate_stage_dict(data)
    exc = _load_raises(data, path="report.case")
    assert list(exc.errors) == errors
    text = str(exc)
    assert "来源=report.case" in text
    assert "- name:" in text
    assert "- buy_condition[0]:" in text
    assert "report.case.name" not in text
    assert "report.case.buy_condition[0]" not in text
    # expr 消息用相对字段路径，便于直接定位 JSON。
    assert "buy_condition[0]" in exc.errors[1]["message"]
    assert "report.case" not in exc.errors[1]["message"]


# --------------------------------------------------------------------------- name / description


@pytest.mark.parametrize(
    "value", ["x", "均线金叉放量", "a" * 100, "名" * 100, " 带前后空格的名字 "]
)
def test_valid_names_accepted_and_preserved(value: str) -> None:
    assert load_stage_dict(_valid(name=value)).name == value


@pytest.mark.parametrize("value", ["", " ", "   ", "\t", "\n", " \t\n "])
def test_blank_names_rejected(value: str) -> None:
    err = _expect_only(_valid(name=value), "name")
    msg = err["message"]
    assert "name" in msg
    assert "非空" in msg
    assert "空白" in msg
    _load_raises(_valid(name=value))


@pytest.mark.parametrize("value", ["a" * 101, "名" * 101, "x" * 1000])
def test_names_over_100_chars_rejected(value: str) -> None:
    err = _expect_only(_valid(name=value), "name")
    msg = err["message"]
    assert "100" in msg
    assert str(len(value)) in msg


@pytest.mark.parametrize("value", [None, 123, 1.5, True, ["x"], {"name": "x"}])
def test_non_string_names_rejected(value: Any) -> None:
    err = _expect_only(_valid(name=value), "name")
    msg = err["message"]
    assert "字符串" in msg
    assert type(value).__name__ in msg


@pytest.mark.parametrize(
    "value", ["", "说明", "说" * 2000, "第一行\n第二行", " 前后空格 "]
)
def test_valid_descriptions_accepted_and_preserved(value: str) -> None:
    assert load_stage_dict(_valid(description=value)).description == value


@pytest.mark.parametrize("value", ["说" * 2001, "a" * 2001, "x" * 5000])
def test_descriptions_over_2000_chars_rejected(value: str) -> None:
    err = _expect_only(_valid(description=value), "description")
    msg = err["message"]
    assert "description" in msg
    assert "2000" in msg
    assert str(len(value)) in msg


@pytest.mark.parametrize("value", [None, 123, 1.5, True, ["说明"], {"text": "说明"}])
def test_non_string_descriptions_rejected(value: Any) -> None:
    err = _expect_only(_valid(description=value), "description")
    msg = err["message"]
    assert "description" in msg
    assert "字符串" in msg
    assert "2000" in msg
    assert type(value).__name__ in msg


@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_nonfinite_description_rejected(value: float) -> None:
    err = _expect_only(_valid(description=value), "description")
    assert "字符串" in err["message"]
    assert "float" in err["message"]


# --------------------------------------------------------------------------- 三个条件列表


@pytest.mark.parametrize("field", _LIST_FIELDS)
def test_single_item_condition_lists_are_enough(field: str) -> None:
    data = _valid()
    data[field] = ["close > open"]
    spec = load_stage_dict(data)
    sources = {
        "open_condition": [e.source for e in spec.open_conditions],
        "buy_condition": [e.source for e in spec.buy_conditions],
        "stop_loss": [e.source for e in spec.stop_loss],
    }
    assert sources[field] == ["close > open"]


@pytest.mark.parametrize("field", _LIST_FIELDS)
@pytest.mark.parametrize(
    "value",
    [
        "close > open",
        ("close > open",),
        {"0": "close > open"},
        None,
        123,
        True,
        1.5,
    ],
)
def test_condition_fields_must_be_lists(field: str, value: Any) -> None:
    err = _expect_only(_valid(**{field: value}), f"{field}")
    msg = err["message"]
    assert "list[str]" in msg
    assert "非空" in msg
    assert field in msg
    assert type(value).__name__ in msg
    _load_raises(_valid(**{field: value}))


@pytest.mark.parametrize("field", _LIST_FIELDS)
def test_empty_condition_lists_rejected(field: str) -> None:
    err = _expect_only(_valid(**{field: []}), f"{field}")
    msg = err["message"]
    assert "不能为空" in msg
    assert "非空" in msg
    assert field in msg
    _load_raises(_valid(**{field: []}))


@pytest.mark.parametrize("field", _LIST_FIELDS)
@pytest.mark.parametrize(
    "item", [123, None, True, ["close > open"], {"expr": "close > open"}, 1.5]
)
def test_non_string_condition_items_rejected(field: str, item: Any) -> None:
    err = _expect_only(_valid(**{field: [item]}), f"{field}[0]")
    msg = err["message"]
    assert "表达式字符串" in msg
    assert "str" in msg
    assert field in msg
    assert type(item).__name__ in msg
    _load_raises(_valid(**{field: [item]}))


@pytest.mark.parametrize("field", _LIST_FIELDS)
@pytest.mark.parametrize("expr", ["", "   ", "\t\n"])
def test_blank_condition_expressions_rejected(field: str, expr: str) -> None:
    err = _expect_only(_valid(**{field: [expr]}), f"{field}[0]")
    assert "表达式不能为空" in err["message"]
    assert f"{field}[0]" in err["message"]


@pytest.mark.parametrize("field", _LIST_FIELDS)
@pytest.mark.parametrize("expr", ["close >", "volume > ma(volume, 5", "close +"])
def test_condition_syntax_errors_have_item_paths(field: str, expr: str) -> None:
    err = _expect_only(_valid(**{field: [expr]}), f"{field}[0]")
    msg = err["message"]
    assert "语法错误" in msg
    assert repr(expr) in msg
    assert f"{field}[0]" in msg
    _load_raises(_valid(**{field: [expr]}))


@pytest.mark.parametrize("field", _LIST_FIELDS)
@pytest.mark.parametrize("expr", ["close", "ma(close, 3)", "close + 1", "count(close > open)"])
def test_non_boolean_condition_expressions_rejected(field: str, expr: str) -> None:
    err = _expect_only(_valid(**{field: [expr]}), f"{field}[0]")
    msg = err["message"]
    assert "顶层必须求值为布尔值" in msg
    assert repr(expr) in msg


@pytest.mark.parametrize("field", _LIST_FIELDS)
def test_chained_comparisons_rejected_with_paren_hint(field: str) -> None:
    err = _expect_only(
        _valid(**{field: ["0 < close < 10"]}), f"{field}[0]"
    )
    msg = err["message"]
    assert "链式" in msg
    assert "括号" in msg


@pytest.mark.parametrize("field", ["open_condition", "buy_condition"])
@pytest.mark.parametrize(
    ("expr", "column"),
    [
        ("entry_price > 10", "entry_price"),
        ("holding_days >= 1", "holding_days"),
        ("close < entry_price * 0.95", "entry_price"),
    ],
)
def test_open_and_buy_conditions_forbid_entry_price_and_holding_days(
    field: str, expr: str, column: str
) -> None:
    err = _expect_only(_valid(**{field: [expr]}), f"{field}[0]")
    msg = err["message"]
    assert repr(expr) in msg
    assert column in msg
    assert "仅允许在 stop_loss" in msg
    assert "允许的列" in msg
    _load_raises(_valid(**{field: [expr]}))


@pytest.mark.parametrize("field", _LIST_FIELDS)
def test_expression_error_points_to_exact_list_index(field: str) -> None:
    good = "close < entry_price" if field == "stop_loss" else "close > open"
    data = _valid(**{field: [good, "close >"]})
    errors = validate_stage_dict(data)
    assert _paths(errors) == [f"{field}[1]"]
    msg = errors[0]["message"]
    assert "语法错误" in msg
    assert repr("close >") in msg
    assert good not in msg
    _load_raises(data)


@pytest.mark.parametrize("field", _LIST_FIELDS)
def test_unknown_column_in_conditions_reports_allowed_set(field: str) -> None:
    expr = "not_a_column > 0"
    err = _expect_only(_valid(**{field: [expr]}), f"{field}[0]")
    msg = err["message"]
    assert "未知列" in msg
    assert "not_a_column" in msg
    assert "允许的列" in msg
    assert "close" in msg


@pytest.mark.parametrize("field", ["open_condition", "buy_condition"])
def test_entry_conditions_forbid_unknown_position_variables(field: str) -> None:
    err = _expect_only(
        _valid(**{field: ["holding_days + entry_price > 0"]}), f"{field}[0]"
    )
    assert "仅允许在 stop_loss" in err["message"]
    assert "允许的列" in err["message"]


@pytest.mark.parametrize(
    ("expr", "fragment"),
    [
        ("close > open & volume > 0", "括号"),
        ("close > open and volume > 0", "and/or"),
        ("close.upper() > open", "属性"),
        ("close[0] > open", "下标"),
        ("(lambda: True)()", "函数"),
    ],
)
def test_condition_security_and_parenthesis_rules(expr: str, fragment: str) -> None:
    err = _expect_only(_valid(buy_condition=[expr]), "buy_condition[0]")
    assert fragment in err["message"]
    assert repr(expr) in err["message"]


def test_stop_loss_expression_errors_use_stop_loss_parser() -> None:
    err = _expect_only(
        _valid(stop_loss=["holding_days"]), "stop_loss[0]"
    )
    assert "顶层必须求值为布尔值" in err["message"]

    err2 = _expect_only(
        _valid(stop_loss=["unknown_col > 0"]), "stop_loss[0]"
    )
    msg = err2["message"]
    assert "未知列" in msg
    assert "entry_price" in msg
    assert "holding_days" in msg
    assert "允许的列" in msg


def test_multiple_expression_errors_accumulate_across_lists_and_items() -> None:
    data = _valid(
        open_condition=["close >", "close"],
        buy_condition=["close > open", "entry_price > 0"],
        stop_loss=["holding_days >= 1", "holding_days"],
    )
    errors = validate_stage_dict(data)
    assert _paths(errors) == [
        "open_condition[0]",
        "open_condition[1]",
        "buy_condition[1]",
        "stop_loss[1]",
    ]
    assert "语法错误" in errors[0]["message"]
    assert "顶层必须求值为布尔值" in errors[1]["message"]
    assert "仅允许在 stop_loss" in errors[2]["message"]
    assert "顶层必须求值为布尔值" in errors[3]["message"]
    exc = _load_raises(data)
    assert list(exc.errors) == errors


# --------------------------------------------------------------------------- close_condition / take_profit


@pytest.mark.parametrize("direction", ["up", "down"])
def test_close_condition_accepts_up_and_down(direction: str) -> None:
    spec = load_stage_dict(
        _valid(close_condition={"direction": direction, "price": "open + 0.20"})
    )
    rule = spec.close_condition
    assert isinstance(rule, PriceRule)
    assert rule.direction == direction
    assert rule.price.kind == "price"
    assert rule.price.source == "open + 0.20"
    assert rule.price.required_columns == ("open",)


@pytest.mark.parametrize(
    ("price", "required", "lookback"),
    [
        ("entry_price", ("entry_price",), 0),
        ("open + 0.20", ("open",), 0),
        ("(entry_price + open) * 2 - prev_close / 4", ("entry_price", "open", "prev_close"), 1),
        ("-entry_price + 20", ("entry_price",), 0),
        ("entry_price * 1.10", ("entry_price",), 0),
        ("0.5 + 1", (), 0),
    ],
)
def test_price_expressions_supported_and_metadata(
    price: str, required: tuple[str, ...], lookback: int
) -> None:
    spec = load_stage_dict(_valid(close_condition={"direction": "down", "price": price}))
    rule = spec.close_condition
    assert rule.price.kind == "price"
    assert rule.price.source == price
    assert rule.price.required_columns == required
    assert rule.price.lookback == lookback


def test_take_profit_requires_up_direction() -> None:
    valid = load_stage_dict(
        _valid(take_profit={"direction": "up", "price": "entry_price * 1.20"})
    )
    assert valid.take_profit.direction == "up"
    assert valid.take_profit.price.kind == "price"

    err = _expect_only(
        _valid(take_profit={"direction": "down", "price": "entry_price * 1.20"}),
        "take_profit.direction",
    )
    msg = err["message"]
    assert "take_profit" in msg
    assert "'up'" in msg
    assert "止盈" in msg
    assert "'down'" in msg
    exc = _load_raises(
        _valid(take_profit={"direction": "down", "price": "entry_price * 1.20"})
    )
    assert _paths(list(exc.errors)) == ["take_profit.direction"]


@pytest.mark.parametrize("direction", ["UP", "Down", "sideways", "", "buy", "up "])
def test_close_condition_invalid_direction_strings(direction: str) -> None:
    err = _expect_only(
        _valid(close_condition={"direction": direction, "price": "entry_price"}),
        "close_condition.direction",
    )
    msg = err["message"]
    assert "close_condition.direction" in msg
    assert "'up'" in msg and "'down'" in msg
    assert repr(direction) in msg


@pytest.mark.parametrize("direction", ["DOWN", "down", "UP", "sideways", "", "up "])
def test_take_profit_invalid_direction_strings(direction: str) -> None:
    err = _expect_only(
        _valid(take_profit={"direction": direction, "price": "entry_price"}),
        "take_profit.direction",
    )
    msg = err["message"]
    assert "take_profit.direction" in msg
    assert "'up'" in msg
    assert repr(direction) in msg


@pytest.mark.parametrize("field", ["close_condition", "take_profit"])
@pytest.mark.parametrize("direction", [None, 1, 1.5, True, ["up"], {"d": "up"}])
def test_price_rule_direction_must_be_string(field: str, direction: Any) -> None:
    err = _expect_only(
        _valid(**{field: {"direction": direction, "price": "entry_price"}}),
        f"{field}.direction",
    )
    msg = err["message"]
    assert "direction" in msg
    assert "字符串" in msg
    assert type(direction).__name__ in msg
    assert "'up'" in msg


@pytest.mark.parametrize("field", ["close_condition", "take_profit"])
@pytest.mark.parametrize(
    "value", [None, [], "up", 1, True, 1.5, [{"direction": "up", "price": "open"}]]
)
def test_price_rule_must_be_mapping(field: str, value: Any) -> None:
    err = _expect_only(_valid(**{field: value}), f"{field}")
    msg = err["message"]
    assert "JSON 对象" in msg
    assert "Mapping" in msg
    assert "direction" in msg and "price" in msg
    assert type(value).__name__ in msg
    _load_raises(_valid(**{field: value}))


@pytest.mark.parametrize("field", ["close_condition", "take_profit"])
def test_price_rule_missing_both_keys(field: str) -> None:
    errors = validate_stage_dict(_valid(**{field: {}}))
    _assert_error_shape(errors)
    assert _paths(errors) == [f"{field}.direction", f"{field}.price"]
    assert "缺少" in errors[0]["message"] and "direction" in errors[0]["message"]
    assert "缺少" in errors[1]["message"] and "price" in errors[1]["message"]
    assert "'up'" in errors[0]["message"]


@pytest.mark.parametrize(
    ("field", "present", "missing"),
    [
        ("close_condition", {"direction": "down"}, "price"),
        ("close_condition", {"price": "entry_price"}, "direction"),
        ("take_profit", {"direction": "up"}, "price"),
        ("take_profit", {"price": "entry_price * 1.1"}, "direction"),
    ],
)
def test_price_rule_single_missing_key(
    field: str, present: dict[str, Any], missing: str
) -> None:
    err = _expect_only(_valid(**{field: present}), f"{field}.{missing}")
    assert "缺少" in err["message"]
    assert missing in err["message"]


@pytest.mark.parametrize("field", ["close_condition", "take_profit"])
@pytest.mark.parametrize("extra_key", ["foo", "timing", "price2", "direction2"])
def test_price_rule_rejects_unknown_keys(field: str, extra_key: str) -> None:
    rule = _rule(field, "entry_price")
    rule[extra_key] = "x"
    err = _expect_only(_valid(**{field: rule}), f"{field}.{extra_key}")
    msg = err["message"]
    assert "未知" in msg
    assert extra_key in msg
    assert "direction" in msg and "price" in msg


def test_price_rule_errors_accumulate_and_continue_after_unknown_key() -> None:
    data = _valid(
        close_condition={"direction": "sideways", "price": "close", "extra": 1}
    )
    errors = validate_stage_dict(data)
    _assert_error_shape(errors)
    assert _paths(errors) == [
        "close_condition.extra",
        "close_condition.direction",
        "close_condition.price",
    ]
    by_path = {e["path"]: e["message"] for e in errors}
    assert "未知" in by_path["close_condition.extra"]
    assert "'up'" in by_path["close_condition.direction"]
    assert "'down'" in by_path["close_condition.direction"]
    assert "price 表达式不允许列 'close'" in by_path["close_condition.price"]
    assert "entry_price、open、prev_close" in by_path["close_condition.price"]
    _load_raises(data)


def test_price_rule_unknown_key_with_valid_fields_only_reports_unknown() -> None:
    rule = _rule("take_profit", "entry_price * 1.10")
    rule["note"] = "x"
    err = _expect_only(
        _valid(take_profit=rule), "take_profit.note"
    )
    assert "未知" in err["message"]
    exc = _load_raises(_valid(take_profit=rule))
    assert _paths(list(exc.errors)) == ["take_profit.note"]


@pytest.mark.parametrize("field", ["close_condition", "take_profit"])
@pytest.mark.parametrize("price", [123, None, True, [], {"p": "open"}, 1.5, b"open"])
def test_price_value_must_be_string(field: str, price: Any) -> None:
    err = _expect_only(
        _valid(**{field: _rule(field, price)}), f"{field}.price"
    )
    msg = err["message"]
    assert "价格表达式字符串" in msg
    assert "str" in msg
    assert type(price).__name__ in msg
    _load_raises(_valid(**{field: _rule(field, price)}))


@pytest.mark.parametrize("field", ["close_condition", "take_profit"])
@pytest.mark.parametrize("price", ["", "   ", "\t\n"])
def test_blank_price_expression_rejected(field: str, price: str) -> None:
    err = _expect_only(_valid(**{field: _rule(field, price)}), f"{field}.price")
    msg = err["message"]
    assert "表达式不能为空" in msg
    assert f"{field}.price" in msg


@pytest.mark.parametrize("field", ["close_condition", "take_profit"])
@pytest.mark.parametrize(
    "price", ["entry_price *", "open + (1", "entry_price /", "entry_price +* 2"]
)
def test_price_syntax_errors_have_nested_price_path(field: str, price: str) -> None:
    err = _expect_only(_valid(**{field: _rule(field, price)}), f"{field}.price")
    msg = err["message"]
    assert "语法错误" in msg
    assert repr(price) in msg
    assert f"{field}.price" in msg


@pytest.mark.parametrize("field", ["close_condition", "take_profit"])
@pytest.mark.parametrize(
    ("price", "column"),
    [
        ("close", "close"),
        ("high", "high"),
        ("low", "low"),
        ("volume", "volume"),
        ("amount", "amount"),
        ("market_close", "market_close"),
        ("up_count", "up_count"),
        ("limit_down_count", "limit_down_count"),
        ("holding_days", "holding_days"),
        ("entry_price + close", "close"),
        ("open + high", "high"),
    ],
)
def test_price_expressions_forbid_future_columns(
    field: str, price: str, column: str
) -> None:
    err = _expect_only(_valid(**{field: _rule(field, price)}), f"{field}.price")
    msg = err["message"]
    assert repr(price) in msg
    assert f"不允许列 '{column}'" in msg
    assert "仅允许 entry_price、open、prev_close" in msg
    _load_raises(_valid(**{field: _rule(field, price)}))


@pytest.mark.parametrize("field", ["close_condition", "take_profit"])
@pytest.mark.parametrize(
    "price",
    [
        "ma(entry_price, 5)",
        "abs(entry_price - 1)",
        "max(open, prev_close)",
        "shift(open, 1)",
        "atr(14)",
        "rsi(entry_price, 14)",
    ],
)
def test_price_expressions_forbid_functions(field: str, price: str) -> None:
    err = _expect_only(_valid(**{field: _rule(field, price)}), f"{field}.price")
    msg = err["message"]
    assert "price 表达式不允许函数调用" in msg
    assert "entry_price、open、prev_close" in msg
    assert repr(price) in msg


@pytest.mark.parametrize("field", ["close_condition", "take_profit"])
@pytest.mark.parametrize("price", ["entry_price > 0", "1 == 1", "open > prev_close"])
def test_price_expressions_forbid_comparisons(field: str, price: str) -> None:
    err = _expect_only(_valid(**{field: _rule(field, price)}), f"{field}.price")
    msg = err["message"]
    assert "price 表达式不允许比较" in msg
    assert "数值表达式" in msg
    assert repr(price) in msg


@pytest.mark.parametrize(
    "price", ["entry_price and open", "~entry_price", "True", "entry_price if open else 1"]
)
def test_price_expressions_forbid_boolean_or_conditional_forms(price: str) -> None:
    err = _expect_only(
        _valid(take_profit=_rule("take_profit", price)), "take_profit.price"
    )
    msg = err["message"]
    assert "price 表达式" in msg
    assert ("不允许" in msg) or ("不支持" in msg)
    assert repr(price) in msg


def test_close_and_take_profit_errors_accumulate_with_other_fields() -> None:
    data = _valid(
        name="",
        open_condition=["entry_price > 0"],
        close_condition={"direction": "sideways", "price": "close"},
        take_profit={"direction": "down", "price": "ma(open, 2)"},
    )
    errors = validate_stage_dict(data)
    assert _paths(errors) == [
        "name",
        "open_condition[0]",
        "close_condition.direction",
        "close_condition.price",
        "take_profit.direction",
        "take_profit.price",
    ]
    assert len(errors) == 6
    _load_raises(data)


# --------------------------------------------------------------------------- 错误累积 / 错误结构


def _all_bad_data() -> dict[str, Any]:
    return {
        "schema_version": 2,
        "stage_id": "Bad",
        "name": "",
        "description": 5,
        "open_condition": ["entry_price > 0"],
        "buy_condition": ["close >"],
        "stop_loss": ["holding_days"],
        "close_condition": {"direction": "sideways", "price": "close"},
        "take_profit": {"direction": "down", "price": "ma(open, 2)"},
    }


def test_validate_accumulates_all_field_errors_in_canonical_order() -> None:
    errors = validate_stage_dict(_all_bad_data())
    _assert_error_shape(errors)
    assert _paths(errors) == [
        "schema_version",
        "stage_id",
        "name",
        "description",
        "open_condition[0]",
        "buy_condition[0]",
        "stop_loss[0]",
        "close_condition.direction",
        "close_condition.price",
        "take_profit.direction",
        "take_profit.price",
    ]
    assert len(errors) == 11
    messages = [e["message"] for e in errors]
    assert "schema_version" in messages[0]
    assert "stage_id" in messages[1]
    assert "name" in messages[2]
    assert "description" in messages[3]
    assert "entry_price" in messages[4] and "仅允许在 stop_loss" in messages[4]
    assert "语法错误" in messages[5]
    assert "顶层必须求值为布尔值" in messages[6]
    assert "take_profit" not in messages[6]
    assert "'up'" in messages[7] and "'down'" in messages[7]
    assert "price 表达式不允许列 'close'" in messages[8]
    assert "'up'" in messages[9] and "止盈" in messages[9]
    assert "price 表达式不允许函数调用" in messages[10]


def test_errors_are_plain_json_serializable_dicts() -> None:
    errors = validate_stage_dict(_all_bad_data())
    _assert_error_shape(errors)
    for err in errors:
        assert type(err) is dict
        assert type(err["path"]) is str
        assert type(err["message"]) is str
    dumped = json.dumps(errors, ensure_ascii=False, allow_nan=False)
    assert json.loads(dumped) == errors


def test_load_raises_same_errors_as_validate_and_message_contains_stage_id_and_paths() -> None:
    data = _all_bad_data()
    errors = validate_stage_dict(data)
    exc = _load_raises(data)
    assert type(exc) is StageValidationError
    assert isinstance(exc, ValueError)
    assert list(exc.errors) == errors
    assert exc.stage_id == "Bad"
    text = str(exc)
    assert "stage_id='Bad'" in text
    assert "11 项错误" in text
    for err in errors:
        assert err["path"] in text, (err["path"], text)
    # expr 原始错误消息也带完整字段路径，保证错误内容自包含。
    assert "buy_condition[0]" in errors[5]["message"]
    assert "take_profit.price" in errors[10]["message"]
    # 格式化避免 "path: path: ..." 重复（errors 中保留完整消息）。
    assert "- buy_condition[0]: buy_condition[0]:" not in text
    assert "- buy_condition[0]: 表达式" in text
    assert "来源=<memory>" in text


def test_stage_validation_error_without_readable_stage_id() -> None:
    data = _valid()
    data.pop("stage_id")
    data["name"] = ""
    errors = validate_stage_dict(data)
    assert _paths(errors) == ["stage_id", "name"]
    exc = _load_raises(data)
    assert exc.stage_id is None
    text = str(exc)
    assert "- stage_id:" in text
    assert "- name:" in text
    assert "stage_id=" not in text
    assert "来源=<memory>" in text


def test_stage_validation_error_with_invalid_but_readable_stage_id() -> None:
    exc = _load_raises(_valid(stage_id="Bad", name=""))
    assert exc.stage_id == "Bad"
    assert _paths(list(exc.errors)) == ["stage_id", "name"]
    assert "stage_id='Bad'" in str(exc)


def test_single_error_still_uses_well_formed_error_list_and_message() -> None:
    data = _valid(name="")
    errors = validate_stage_dict(data)
    assert errors == [
        {
            "path": "name",
            "message": "name 不能为空或仅空白；必须是非空字符串（1–100 个字符）；实际为 ''",
        }
    ]
    exc = _load_raises(data)
    assert list(exc.errors) == errors
    text = str(exc)
    assert (
        "Stage v2 校验失败（1 项错误；stage_id='ma_cross_volume'；来源=<memory>）"
        in text
    )
    assert "- name: name 不能为空或仅空白" in text


def test_error_messages_are_actionable_with_allowed_sets() -> None:
    cases = [
        (_valid(schema_version=True), "schema_version", ["bool", "整数", "1"]),
        (_valid(stage_id="Bad"), "stage_id", ["正则", "小写", "2–64"]),
        (_valid(name=""), "name", ["非空", "空白", "100"]),
        (_valid(description=5), "description", ["字符串", "2000"]),
        (_valid(open_condition=[]), "open_condition", ["非空", "list[str]"]),
        (
            _valid(buy_condition=["entry_price > 0"]),
            "buy_condition[0]",
            ["entry_price", "仅允许在 stop_loss", "允许的列"],
        ),
        (
            _valid(close_condition={"direction": "sideways", "price": "entry_price"}),
            "close_condition.direction",
            ["'up'", "'down'"],
        ),
        (
            _valid(take_profit={"direction": "down", "price": "entry_price"}),
            "take_profit.direction",
            ["'up'", "止盈"],
        ),
        (
            _valid(take_profit={"direction": "up", "price": "ma(close, 5)"}),
            "take_profit.price",
            ["函数", "entry_price、open、prev_close"],
        ),
    ]
    for data, expected_path, fragments in cases:
        errors = validate_stage_dict(data)
        assert _paths(errors) == [expected_path], errors
        msg = errors[0]["message"]
        for fragment in fragments:
            assert fragment in msg, (expected_path, fragment, msg)


# --------------------------------------------------------------------------- load_stage_file：合法读取


def test_load_stage_file_valid_roundtrip(tmp_path: Path) -> None:
    path = _write_stage(tmp_path, _valid())
    spec = load_stage_file(path)
    assert spec == load_stage_dict(_valid())
    assert spec.stage_id == "ma_cross_volume"
    assert spec.name == "均线金叉放量"
    assert [e.source for e in spec.buy_conditions] == _BASE_VALID["buy_condition"]
    assert spec.take_profit.price.source == "entry_price * 1.10"
    assert spec.close_condition.direction == "down"
    assert path.name == "ma_cross_volume.stage.json"
    # 读取不改文件。
    assert json.loads(path.read_text(encoding="utf-8")) == _valid()


def test_load_stage_file_accepts_str_and_path(tmp_path: Path) -> None:
    path = _write_stage(tmp_path, _valid())
    from_path = load_stage_file(path)
    from_str = load_stage_file(str(path))
    assert from_path == from_str == load_stage_dict(_valid())


def test_load_stage_file_accepts_utf8_bom_unicode_and_trailing_whitespace(
    tmp_path: Path,
) -> None:
    path = _write_stage(
        tmp_path, _valid(name="均线金叉—放量", description="中文说明 😀"), encoding="utf-8-sig"
    )
    text = path.read_text(encoding="utf-8-sig")
    path.write_text(text + "\n\n", encoding="utf-8-sig")
    spec = load_stage_file(path)
    assert spec.name == "均线金叉—放量"
    assert spec.description == "中文说明 😀"


def test_load_stage_file_description_optional(tmp_path: Path) -> None:
    path = _write_stage(tmp_path, _valid(description=_OMIT))
    spec = load_stage_file(path)
    assert spec.description == ""


def test_load_stage_file_valid_boundary_values(tmp_path: Path) -> None:
    data = _valid(
        stage_id="a" + "b" * 63,
        name="名" * 100,
        description="说" * 2000,
        open_condition=["1 == 1"],
    )
    path = _write_stage(tmp_path, data)
    spec = load_stage_file(path)
    assert spec.stage_id == data["stage_id"]
    assert spec.name == data["name"]
    assert spec.description == data["description"]
    assert spec.open_conditions[0].source == "1 == 1"


@pytest.mark.parametrize("as_path", [True, False])
def test_load_stage_file_unicode_filename_mismatch_for_path_and_str(
    tmp_path: Path, as_path: bool
) -> None:
    # stage_id 必须是 ASCII 小写；中文文件名会与合法 stage_id 不一致，因此这里验证
    # “文件名不匹配”错误对 Path/str 两种入参都稳定（上下文始终为传入路径）。
    data = _valid()
    path = _write_stage(tmp_path, data, "中文名.stage.json")
    exc = _file_exc(path if as_path else str(path))
    assert _paths(list(exc.errors)) == ["stage_id"]
    assert "文件名" in exc.errors[0]["message"]
    assert "ma_cross_volume" in exc.errors[0]["message"]
    assert str(path) in str(exc)
    assert "来源=" + str(path) in str(exc)


# --------------------------------------------------------------------------- load_stage_file：路径/命名


@pytest.mark.parametrize(
    "name",
    [
        "ma_cross_volume.json",
        "ma_cross_volume.stage",
        "ma_cross_volume.stage.json.bak",
        "ma_cross_volume.stage.JSON",
        "ma_cross_volume.STAGE.json",
        "ma_cross_volume.txt",
        "ma_cross_volume.stage.json5",
    ],
)
def test_load_stage_file_rejects_wrong_suffix(tmp_path: Path, name: str) -> None:
    # 即使内容是合法 JSON，也必须先因后缀被拒。
    path = _write_stage(tmp_path, _valid(), name)
    exc = _file_exc(path)
    assert _paths(list(exc.errors)) == ["$"]
    msg = exc.errors[0]["message"]
    assert ".stage.json" in msg
    assert name in msg
    assert "<stage_id>.stage.json" in msg
    assert exc.stage_id is None
    assert str(path) in str(exc)
    assert "来源=" + str(path) in str(exc)
    # 不读取/不改写错误后缀文件。
    assert json.loads(path.read_text(encoding="utf-8")) == _valid()


def test_load_stage_file_wrong_suffix_checked_before_file_exists(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "missing.json"
    exc = _file_exc(missing)
    assert _paths(list(exc.errors)) == ["$"]
    assert ".stage.json" in exc.errors[0]["message"]
    assert str(missing) in str(exc)


def test_load_stage_file_missing_valid_suffix_raises_filenotfound(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "missing.stage.json"
    with pytest.raises(FileNotFoundError):
        load_stage_file(missing)


def test_load_stage_file_empty_path_rejected(tmp_path: Path) -> None:
    with pytest.raises((StageValidationError, ValueError)):
        load_stage_file("")


def test_load_stage_file_non_str_path_rejected() -> None:
    with pytest.raises((TypeError, ValueError)):
        load_stage_file(123)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- load_stage_file：JSON/编码错误


def test_load_stage_file_malformed_json(tmp_path: Path) -> None:
    raw = '{"schema_version": 1, "stage_id": "alpha", "name": "x"'
    path = _write_raw(tmp_path, "alpha.stage.json", raw)
    exc = _file_exc(path)
    _assert_error_shape(list(exc.errors))
    assert list(exc.errors) == [
        {"path": "$", "message": exc.errors[0]["message"]}
    ]
    msg = exc.errors[0]["message"]
    assert "不是合法 JSON" in msg
    assert "第" in msg and "行" in msg and "列" in msg
    assert exc.stage_id is None
    assert exc.path == str(path)
    assert str(path) in str(exc)
    assert "- $:" in str(exc)


def test_load_stage_file_empty_file_is_json_error(tmp_path: Path) -> None:
    path = _write_raw(tmp_path, "alpha.stage.json", "")
    exc = _file_exc(path)
    assert _paths(list(exc.errors)) == ["$"]
    assert "不是合法 JSON" in exc.errors[0]["message"]


@pytest.mark.parametrize("text", ["[]", '"x"', "1", "null", "true", "1.5"])
def test_load_stage_file_non_object_json_rejected(tmp_path: Path, text: str) -> None:
    path = _write_raw(tmp_path, "alpha.stage.json", text)
    exc = _file_exc(path)
    _assert_error_shape(list(exc.errors))
    assert _paths(list(exc.errors)) == ["$"]
    msg = exc.errors[0]["message"]
    assert "JSON 对象" in msg
    assert "Mapping" in msg
    assert exc.stage_id is None
    assert str(path) in str(exc)


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_load_stage_file_rejects_nonfinite_json_constants(
    tmp_path: Path, token: str
) -> None:
    text = json.dumps(_valid(), ensure_ascii=False)
    needle = '"schema_version": 1'
    assert needle in text
    text = text.replace(needle, f'"schema_version": {token}', 1)
    path = _write_raw(tmp_path, "ma_cross_volume.stage.json", text)
    exc = _file_exc(path)
    assert _paths(list(exc.errors)) == ["$"]
    msg = exc.errors[0]["message"]
    assert "不是合法 JSON" in msg
    assert "非有限常量" in msg
    assert token in msg
    assert "allow_nan=False" in msg
    assert exc.stage_id is None
    assert str(path) in str(exc)


def test_load_stage_file_invalid_utf8_rejected(tmp_path: Path) -> None:
    raw = b'{"schema_version": 1, "stage_id": "alpha", "name": "\xff\xfe"}'
    path = _write_raw(tmp_path, "alpha.stage.json", raw)
    exc = _file_exc(path)
    assert _paths(list(exc.errors)) == ["$"]
    msg = exc.errors[0]["message"]
    assert "UTF-8" in msg
    assert "JSON" in msg
    assert exc.stage_id is None
    assert str(path) in str(exc)


# --------------------------------------------------------------------------- load_stage_file：文件名 / stage_id


def test_load_stage_file_filename_must_equal_stage_id(tmp_path: Path) -> None:
    path = _write_stage(tmp_path, _valid(), "other.stage.json")
    exc = _file_exc(path)
    assert _paths(list(exc.errors)) == ["stage_id"]
    msg = exc.errors[0]["message"]
    assert "文件名" in msg
    assert "'ma_cross_volume'" in msg
    assert "'other'" in msg
    assert "other.stage.json" in msg
    assert "<stage_id>.stage.json" in msg
    assert exc.stage_id == "ma_cross_volume"
    text = str(exc)
    assert "stage_id='ma_cross_volume'" in text
    assert "来源=" + str(path) in text
    assert "- stage_id:" in text
    assert "other" in text


def test_load_stage_file_filename_mismatch_accumulates_with_field_errors(
    tmp_path: Path,
) -> None:
    data = _valid(name="", buy_condition=["entry_price > 0"])
    path = _write_stage(tmp_path, data, "other.stage.json")
    exc = _file_exc(path)
    assert _paths(list(exc.errors)) == [
        "stage_id",
        "name",
        "buy_condition[0]",
    ]
    assert "文件名" in exc.errors[0]["message"]
    assert "缺少" not in exc.errors[0]["message"]
    assert "buy_condition" in exc.errors[2]["message"]
    assert exc.stage_id == "ma_cross_volume"


def test_load_stage_file_bad_stage_id_rejected_even_when_filename_matches(
    tmp_path: Path,
) -> None:
    data = _valid(stage_id="Bad")
    path = _write_stage(tmp_path, data, "Bad.stage.json")
    exc = _file_exc(path)
    assert _paths(list(exc.errors)) == ["stage_id"]
    msg = exc.errors[0]["message"]
    assert "格式非法" in msg
    assert "文件名" not in msg
    assert exc.stage_id == "Bad"


def test_load_stage_file_bad_stage_id_and_filename_mismatch_both_reported(
    tmp_path: Path,
) -> None:
    data = _valid(stage_id="Bad")
    path = _write_stage(tmp_path, data, "good.stage.json")
    exc = _file_exc(path)
    assert _paths(list(exc.errors)) == ["stage_id", "stage_id"]
    msgs = [e["message"] for e in exc.errors]
    assert any("格式非法" in m for m in msgs)
    assert any("文件名" in m and "good" in m and "Bad" in m for m in msgs)


def test_load_stage_file_missing_stage_id_does_not_add_mismatch(
    tmp_path: Path,
) -> None:
    data = _valid(stage_id=_OMIT)
    path = _write_stage(tmp_path, data, "alpha.stage.json")
    exc = _file_exc(path)
    assert _paths(list(exc.errors)) == ["stage_id"]
    msg = exc.errors[0]["message"]
    assert "缺少" in msg
    assert "文件名" not in msg
    assert exc.stage_id is None


def test_load_stage_file_non_string_stage_id_does_not_add_mismatch(
    tmp_path: Path,
) -> None:
    data = _valid(stage_id=123)
    path = _write_stage(tmp_path, data, "alpha.stage.json")
    exc = _file_exc(path)
    assert _paths(list(exc.errors)) == ["stage_id"]
    msg = exc.errors[0]["message"]
    assert "字符串" in msg
    assert "文件名" not in msg
    assert exc.stage_id is None


def test_load_stage_file_extra_dots_in_filename_are_part_of_stem(
    tmp_path: Path,
) -> None:
    data = _valid(stage_id="foo.bar")
    path = _write_stage(tmp_path, data, "foo.bar.stage.json")
    exc = _file_exc(path)
    assert _paths(list(exc.errors)) == ["stage_id"]
    msg = exc.errors[0]["message"]
    assert "格式非法" in msg
    assert "文件名" not in msg


def test_load_stage_file_relative_path_context_is_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    path = _write_stage(tmp_path, _valid(), "other.stage.json")
    exc = _file_exc("other.stage.json")
    assert _paths(list(exc.errors)) == ["stage_id"]
    assert exc.path == "other.stage.json"
    assert "other.stage.json" in str(exc)
    assert "来源=other.stage.json" in str(exc)
    assert path.exists()


def test_load_stage_file_double_extension_is_mismatch(tmp_path: Path) -> None:
    data = _valid(stage_id="alpha")
    path = _write_stage(tmp_path, data, "alpha.extra.stage.json")
    exc = _file_exc(path)
    assert _paths(list(exc.errors)) == ["stage_id"]
    msg = exc.errors[0]["message"]
    assert "'alpha.extra'" in msg
    assert "'alpha'" in msg


# --------------------------------------------------------------------------- load_stage_file：重复键


def test_load_stage_file_duplicate_top_level_key_rejected(tmp_path: Path) -> None:
    data = _valid(stage_id="alpha")
    text = json.dumps(data, ensure_ascii=False)
    assert text.endswith("}")
    text = text[:-1] + ', "name": "第二个名字"}'
    path = _write_raw(tmp_path, "alpha.stage.json", text)
    exc = _file_exc(path)
    assert _paths(list(exc.errors)) == ["name"]
    msg = exc.errors[0]["message"]
    assert "重复键" in msg
    assert "'name'" in msg
    assert exc.stage_id == "alpha"


def test_load_stage_file_duplicate_nested_price_key_rejected(tmp_path: Path) -> None:
    data = _valid(stage_id="alpha")
    text = json.dumps(data, ensure_ascii=False)
    old = '"take_profit": {"direction": "up", "price": "entry_price * 1.10"}'
    new = (
        '"take_profit": {"direction": "up", "price": "entry_price", '
        '"price": "open * 1.2"}'
    )
    assert old in text
    text = text.replace(old, new, 1)
    path = _write_raw(tmp_path, "alpha.stage.json", text)
    exc = _file_exc(path)
    assert _paths(list(exc.errors)) == ["take_profit.price"]
    msg = exc.errors[0]["message"]
    assert "重复键" in msg
    assert "'price'" in msg
    assert exc.stage_id == "alpha"


def test_load_stage_file_duplicate_plus_invalid_last_value_accumulates(
    tmp_path: Path,
) -> None:
    data = _valid(stage_id="alpha")
    text = json.dumps(data, ensure_ascii=False)
    text = text[:-1] + ', "name": ""}'
    path = _write_raw(tmp_path, "alpha.stage.json", text)
    exc = _file_exc(path)
    assert _paths(list(exc.errors)) == ["name", "name"]
    msgs = [e["message"] for e in exc.errors]
    assert any("重复键" in m for m in msgs)
    assert any("name 不能为空" in m for m in msgs)


def test_load_stage_file_duplicate_does_not_hide_other_field_errors(
    tmp_path: Path,
) -> None:
    data = _valid(stage_id="alpha", schema_version=2)
    text = json.dumps(data, ensure_ascii=False)
    text = text[:-1] + ', "name": "另一个名字"}'
    path = _write_raw(tmp_path, "alpha.stage.json", text)
    exc = _file_exc(path)
    assert _paths(list(exc.errors)) == [
        "name",
        "schema_version",
    ]
    assert "重复键" in exc.errors[0]["message"]
    assert "schema_version" in exc.errors[1]["message"]


# --------------------------------------------------------------------------- 文件读取边界 / 无副作用


def test_load_stage_file_reads_minimal_valid_file_defaults(tmp_path: Path) -> None:
    text = json.dumps(
        {
            "schema_version": 1,
            "stage_id": "minimal",
            "name": "最小",
            "open_condition": ["1 == 1"],
            "buy_condition": ["close > open"],
            "stop_loss": ["close < entry_price"],
            "close_condition": {"direction": "down", "price": "entry_price"},
            "take_profit": {"direction": "up", "price": "entry_price * 1.1"},
        },
        ensure_ascii=False,
    )
    path = _write_raw(tmp_path, "minimal.stage.json", text)
    spec = load_stage_file(path)
    assert spec.stage_id == "minimal"
    assert spec.description == ""
    assert spec.open_conditions[0].source == "1 == 1"
    assert spec.take_profit.direction == "up"


def test_load_stage_file_deep_validation_errors_use_relative_paths_with_file_context(
    tmp_path: Path,
) -> None:
    data = _valid(
        stage_id="alpha",
        open_condition=["up_count >"],
        close_condition={"direction": "down", "price": "high"},
    )
    path = _write_stage(tmp_path, data)
    exc = _file_exc(path)
    assert _paths(list(exc.errors)) == [
        "open_condition[0]",
        "close_condition.price",
    ]
    assert "open_condition[0]" in exc.errors[0]["message"]
    assert "close_condition.price" in exc.errors[1]["message"]
    assert "- open_condition[0]: 表达式" in str(exc)
    assert "- close_condition.price: 表达式" in str(exc)
    assert "来源=" + str(path) in str(exc)
    assert f"{path}.open_condition[0]" not in str(exc)
    assert exc.stage_id == "alpha"


def test_load_stage_file_error_does_not_write_or_modify_files(tmp_path: Path) -> None:
    good = _write_stage(tmp_path, _valid())
    bad_data = _valid(stage_id="bad", name="")
    bad = _write_stage(tmp_path, bad_data, "bad.stage.json")
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert load_stage_file(good).stage_id == "ma_cross_volume"
    _file_exc(bad)
    after = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert after == before
    assert sorted(after) == ["bad.stage.json", "ma_cross_volume.stage.json"]


def test_validate_and_load_memory_do_not_write_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert validate_stage_dict(_valid()) == []
    assert validate_stage_dict(_valid(name="")) != []
    assert load_stage_dict(_valid()).stage_id == "ma_cross_volume"
    _load_raises(_valid(name=""))
    assert list(tmp_path.iterdir()) == []


# --------------------------------------------------------------------------- 无 eval/exec、不可执行代码


def _forbidden_eval(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError("schema 校验不得调用 eval")


def _forbidden_exec(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError("schema 校验不得调用 exec")


def test_schema_never_calls_eval_or_exec(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(builtins, "eval", _forbidden_eval)
    monkeypatch.setattr(builtins, "exec", _forbidden_exec)

    valid = _valid()
    assert validate_stage_dict(valid) == []
    assert load_stage_dict(valid).stage_id == "ma_cross_volume"
    path = _write_stage(tmp_path, valid)
    assert load_stage_file(path).stage_id == "ma_cross_volume"

    invalid = _all_bad_data()
    assert validate_stage_dict(invalid)
    _load_raises(invalid)
    bad_path = _write_stage(tmp_path, invalid, "Bad.stage.json")
    _file_exc(bad_path)

    malicious = _valid(
        open_condition=["__import__('os').system('echo HACKED')"],
        buy_condition=["open('should_not_exist.txt', 'w').write('x')"],
        stop_loss=["(lambda: True)()"],
        close_condition={"direction": "down", "price": "__import__('os').system('x')"},
        take_profit={"direction": "up", "price": "eval('1+1')"},
    )
    errors = validate_stage_dict(malicious)
    assert _paths(errors) == [
        "open_condition[0]",
        "buy_condition[0]",
        "stop_loss[0]",
        "close_condition.price",
        "take_profit.price",
    ]
    assert all(("不允许" in e["message"]) or ("不支持" in e["message"]) or ("未知函数" in e["message"]) for e in errors)


def test_malicious_conditions_rejected_and_no_side_effect_files_created(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    malicious = _valid(
        open_condition=["__import__('os').system('echo HACKED > pwned.txt')"],
        buy_condition=["open('created.txt', 'w').write('x') or (close > open)"],
        stop_loss=["(lambda: True)()"],
        close_condition={"direction": "down", "price": "open.__class__"},
        take_profit={"direction": "up", "price": "open.__class__.__mro__"},
    )
    errors = validate_stage_dict(malicious)
    assert [e["path"] for e in errors] == [
        "open_condition[0]",
        "buy_condition[0]",
        "stop_loss[0]",
        "close_condition.price",
        "take_profit.price",
    ]
    _load_raises(malicious)
    assert list(tmp_path.iterdir()) == []


def test_schema_source_has_no_eval_or_exec_calls() -> None:
    source = inspect.getsource(schema)
    assert "eval(" not in source
    assert "exec(" not in source
