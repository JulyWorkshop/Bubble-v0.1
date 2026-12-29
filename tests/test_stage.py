"""bubble.stage 的单元测试：stage 规则的 JSON 解析与校验（全程离线）。

验收重点（Stage 4 旧 Stage 1 收盘成交迁移，用户 2026-12-21 21:25 决定）：
  - 解析 JSON（文件 / 文本），拿到 7 个字段；
  - entry_timing / exit_timing 只允许 ``收盘``；旧 ``尾盘`` / ``次日开盘`` 被拒绝；
  - 缺必填字段报错；
  - ``signal_depends_on_close`` 仍须显式声明且必须为 bool；
    ``True`` + ``收盘`` 合法（盘后固定价格交易），不再要求回退其他时点。
"""

from __future__ import annotations

import json

import pytest

from bubble.stage import REQUIRED_FIELDS, TIMINGS, StageConfig, Timing


def _valid_config(**overrides):
    """一份完整合法配置；overrides 用于构造非法用例。"""
    data = {
        "entry_timing": "收盘",
        "exit_timing": "收盘",
        "open_condition": "close_qfq > ma20_qfq",
        "buy_condition": "volume > ma5_volume",
        "stop_loss": 0.07,
        "close_condition": "close_qfq < ma10_qfq",
        "take_profit": 0.20,
    }
    data.update(overrides)
    return data


# ---------------------------------------------------------------- 解析


def test_from_json_parses_close_timing(tmp_path):
    """核心验收：解析 JSON 文件，entry_timing / exit_timing 均为收盘。"""
    path = tmp_path / "stage.json"
    path.write_text(json.dumps(_valid_config()), encoding="utf-8")

    stage = StageConfig.from_json(path)

    assert stage.entry_timing == "收盘"
    assert stage.exit_timing == "收盘"
    assert stage.open_condition == "close_qfq > ma20_qfq"
    assert stage.buy_condition == "volume > ma5_volume"
    assert stage.stop_loss == 0.07
    assert stage.close_condition == "close_qfq < ma10_qfq"
    assert stage.take_profit == 0.20


def test_from_json_accepts_json_text():
    """from_json 也接受 JSON 字符串本身，不必落盘。"""
    stage = StageConfig.from_json(json.dumps(_valid_config()))
    assert stage.entry_timing == "收盘"


def test_all_seven_fields_are_exposed():
    """StageConfig 恰好暴露 brief 指定的 7 个字段。"""
    stage = StageConfig.from_dict(_valid_config())
    assert set(REQUIRED_FIELDS) == {
        "entry_timing", "exit_timing", "open_condition", "buy_condition",
        "stop_loss", "close_condition", "take_profit",
    }
    for name in REQUIRED_FIELDS:
        assert hasattr(stage, name)


# ------------------------------------------------------------ timing 枚举


def test_timing_enum_has_exactly_close_value():
    """枚举严格等于 收盘，不多不少；旧语义成员必须已移除。"""
    assert {t.value for t in Timing} == {"收盘"}
    assert Timing.CLOSE.value == "收盘"
    assert set(Timing.__members__) == {"CLOSE"}
    assert not hasattr(Timing, "TAIL_CLOSE")
    assert not hasattr(Timing, "NEXT_OPEN")
    assert TIMINGS == ("收盘",)
    assert set(TIMINGS) == {"收盘"}


@pytest.mark.parametrize(
    "field,bad",
    [
        ("entry_timing", "尾盘"),
        ("entry_timing", "次日开盘"),
        ("entry_timing", "开盘"),
        ("entry_timing", "尾盘 "),
        ("entry_timing", ""),
        ("entry_timing", "next_open"),
        ("entry_timing", "close"),
        ("exit_timing", "尾盘"),
        ("exit_timing", "次日开盘"),
        ("exit_timing", "次日开盘价"),
        ("exit_timing", None),
    ],
)
def test_invalid_timing_raises(field, bad):
    """旧 timing 与其它非法值（含 None）必须报错，并指明字段与唯一合法值。"""
    with pytest.raises(ValueError, match=field) as exc:
        StageConfig.from_dict(_valid_config(**{field: bad}))
    if bad is not None:
        assert "收盘" in str(exc.value)


def test_direct_constructor_validates_timing():
    """不只是 JSON 入口：直接构造也要校验枚举（旧 timing 同样被拒）。"""
    for bad in ("尾盘", "次日开盘", "开盘"):
        with pytest.raises(ValueError, match="entry_timing"):
            StageConfig(**_valid_config(entry_timing=bad))


def test_timing_enum_member_is_normalized_to_plain_string():
    """传入 Timing.CLOSE 也应被接受并归一化为普通字符串。"""
    stage = StageConfig.from_dict(_valid_config(entry_timing=Timing.CLOSE))
    assert stage.entry_timing == "收盘"
    assert type(stage.entry_timing) is str


# -------------------------------------------------------- 必填字段校验


@pytest.mark.parametrize("missing", REQUIRED_FIELDS)
def test_missing_required_field_raises(missing):
    """缺任意一个必填字段都要报错，并指出字段名。"""
    data = _valid_config()
    del data[missing]
    with pytest.raises(ValueError, match="缺少必填字段") as exc:
        StageConfig.from_dict(data)
    assert missing in str(exc.value)


@pytest.mark.parametrize("field", REQUIRED_FIELDS)
def test_null_for_every_required_field_raises(field):
    """7 个字段逐一：字段存在但为 null 视同缺失，不得静默通过。"""
    with pytest.raises(ValueError, match=field):
        StageConfig.from_dict(_valid_config(**{field: None}))


@pytest.mark.parametrize(
    "field,bad_type",
    [
        ("entry_timing", ["收盘"]),      # 容器冒充 timing
        ("exit_timing", {"v": "收盘"}),
        ("open_condition", 123),         # 条件非 str/dict/list
        ("buy_condition", True),         # bool 不得冒充条件
        ("stop_loss", "7%"),             # 止损非数值
        ("close_condition", 3.14),
        ("take_profit", [0.2]),
    ],
)
def test_wrong_type_for_every_required_field_raises(field, bad_type):
    """7 个字段逐一做类型异常测试，报错必须指出字段名。"""
    with pytest.raises(ValueError, match=field):
        StageConfig.from_dict(_valid_config(**{field: bad_type}))


def test_unhashable_timing_is_rejected_cleanly():
    """不可哈希容器不会在成员判断处误判，而是给出明确 ValueError。"""
    with pytest.raises(ValueError, match="entry_timing 非法值"):
        StageConfig.from_dict(_valid_config(entry_timing={"收盘"}))


def test_foreign_enum_value_is_rejected():
    """异类 Enum 即使 .value 恰好合法，也不得被当作 Timing 接受。"""
    from enum import Enum

    class FakeTiming(Enum):
        CLOSE = "收盘"

    with pytest.raises(ValueError, match="entry_timing 非法值"):
        StageConfig.from_dict(_valid_config(entry_timing=FakeTiming.CLOSE))


@pytest.mark.parametrize("field", REQUIRED_FIELDS)
def test_extra_key_for_every_required_field_is_ignored(field):
    """7 个字段逐一：多余键不影响解析，也不进入配置对象。"""
    data = _valid_config(**{f"{field}_unknown": "ignored"})
    stage = StageConfig.from_dict(data)
    assert set(stage.__dataclass_fields__) == set(REQUIRED_FIELDS)
    assert getattr(stage, field) == data[field]


def test_direct_constructor_validates_non_timing_types():
    """直接构造同样执行非 timing 字段类型校验。"""
    with pytest.raises(ValueError, match="stop_loss"):
        StageConfig(**_valid_config(stop_loss="7%"))


# --------------------------------------------- 收盘成交与 signal_depends_on_close


@pytest.mark.parametrize("timing_field", ["entry_timing", "exit_timing"])
def test_close_timing_allows_close_dependent_signal(timing_field):
    """收盘成交 + 依赖当日收盘价合法（盘后固定价格交易），不再触发未来函数拒绝。"""
    data = _valid_config(**{timing_field: "收盘"})
    stage = StageConfig.from_dict(data, signal_depends_on_close=True)
    assert stage.entry_timing == "收盘"
    assert stage.exit_timing == "收盘"


def test_close_timing_allows_close_independent_declaration():
    """显式 False 同样合法；声明标志只作显式契约，不再改变成交时点。"""
    stage = StageConfig.from_dict(_valid_config(), signal_depends_on_close=False)
    assert stage.entry_timing == "收盘"
    assert stage.exit_timing == "收盘"


def test_signal_depends_on_close_must_be_bool():
    """标志非 bool 直接拒绝，避免真值误判绕过显式声明契约。"""
    for bad in ("yes", 1, None):
        with pytest.raises(ValueError, match="signal_depends_on_close 必须是 bool"):
            StageConfig.from_dict(_valid_config(), signal_depends_on_close=bad)


def test_from_json_rejects_non_text_source():
    """source 类型守卫：非文本/路径输入明确报错。"""
    with pytest.raises(ValueError, match="source 必须是 JSON 文本或 Path"):
        StageConfig.from_json(["收盘"])


def test_from_json_accepts_close_dependent_signal(tmp_path):
    """from_json 同样接受 收盘 + signal_depends_on_close=True，不能误拒。"""
    path = tmp_path / "stage.json"
    path.write_text(json.dumps(_valid_config()), encoding="utf-8")

    stage = StageConfig.from_json(path, signal_depends_on_close=True)
    assert stage.entry_timing == "收盘"
    assert stage.exit_timing == "收盘"


def test_from_json_rejects_old_timing(tmp_path):
    """旧 timing 经 JSON 文件路径同样被拒绝。"""
    path = tmp_path / "old.json"
    path.write_text(
        json.dumps(_valid_config(entry_timing="次日开盘")), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="entry_timing"):
        StageConfig.from_json(path, signal_depends_on_close=True)


def test_stage_config_is_immutable():
    """配置一旦解析完成不可被下游就地改写。"""
    stage = StageConfig.from_dict(_valid_config())
    with pytest.raises((AttributeError, TypeError)):
        stage.entry_timing = "收盘"
