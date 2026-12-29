"""bubble.risk 单元测试：纯内存合成指数/广度帧，离线、不读写真实数据目录。"""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from bubble.risk import (
    DEFAULT_RISK_CONFIG_PATH,
    PROJECT_ROOT,
    RISK_CONFIG_KEYS,
    RISK_FRAME_COLUMNS,
    RISK_LEVELS,
    RISK_THRESHOLD_KEYS,
    RiskConfig,
    RiskThresholds,
    advance_risk_state,
    compute_risk_frame,
    load_risk_config,
    risk_config_from_dict,
    risk_config_to_dict,
    risk_reduce_target,
)

DAY0 = "2024-01-02"

# 设计 §9.3 的候选默认阈值（与 config/risk_rules.json 一致）
REDUCE_DEFAULTS: dict[str, Any] = {
    "ret_1d_max": -0.03,
    "ret_5d_max": -0.05,
    "drawdown_60d_max": -0.10,
    "limit_down_count_min": 200,
    "limit_down_ratio_min": 0.05,
    "vol_20d_ann_min": 0.35,
}
CLEAR_DEFAULTS: dict[str, Any] = {
    "ret_1d_max": -0.05,
    "ret_5d_max": -0.08,
    "drawdown_60d_max": -0.15,
    "limit_down_count_min": 500,
    "limit_down_ratio_min": 0.10,
    "vol_20d_ann_min": 0.50,
}
DEFAULT_DICT: dict[str, Any] = {
    "reduce": REDUCE_DEFAULTS,
    "clear": CLEAR_DEFAULTS,
    "ma_window": 20,
    "warmup_days": 60,
    "recovery_days": 5,
    "reduce_fraction": 0.5,
    "index_code": "sh000001",
}

# 单测“只让某一个条件可能触发”时使用的不可达阈值：
# 收盘价恒为正 → ret/dd 永远 > -1；total=5000 → 计数/比率达不到；vol 远小于 100。
IMPOSSIBLE_THRESHOLDS: dict[str, Any] = {
    "ret_1d_max": -1.0,
    "ret_5d_max": -1.0,
    "drawdown_60d_max": -1.0,
    "limit_down_count_min": 10**9,
    "limit_down_ratio_min": 1.0,
    "vol_20d_ann_min": 100.0,
}


# ------------------------------------------------------------------ helpers


def _frames(
    closes: Any,
    *,
    up_count: Any = None,
    limit_down_count: Any = None,
    total: Any = None,
    dates: Any = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """构造同日期、同长度的指数帧与广度帧（默认 60 行即可预热完成）。"""

    def _close(value: Any) -> Any:
        # 数值统一成 float；字符串/布尔保留原样，供非法输入测试使用
        if isinstance(value, (int, float, np.integer, np.floating)) and not isinstance(
            value, bool
        ):
            return float(value)
        return value

    close_list = [_close(value) for value in closes]
    n = len(close_list)
    if dates is None:
        date_index = pd.bdate_range(DAY0, periods=n)
    else:
        date_index = pd.DatetimeIndex(dates)
    if len(date_index) != n:
        raise AssertionError("dates 长度必须与 closes 一致")

    def _column(value: Any, default: Any) -> list[Any]:
        if value is None:
            return [default] * n
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return [value] * n
        seq = list(value)
        if len(seq) != n:
            raise AssertionError("列长度必须与 closes 一致")
        return seq

    index = pd.DataFrame({"date": date_index, "market_close": close_list})
    breadth = pd.DataFrame({
        "date": date_index,
        "up_count": _column(up_count, 2000),
        "limit_down_count": _column(limit_down_count, 5),
        "total": _column(total, 5000),
    })
    return index, breadth


def _default_config(**overrides: Any) -> RiskConfig:
    """不读文件的默认配置（值手工复刻设计 §9.3）。"""
    return RiskConfig(
        reduce=RiskThresholds(**REDUCE_DEFAULTS),
        clear=RiskThresholds(**CLEAR_DEFAULTS),
        **overrides,
    )


def _config(
    *,
    reduce: dict[str, Any] | None = None,
    clear: dict[str, Any] | None = None,
    **overrides: Any,
) -> RiskConfig:
    """所有阈值不可达，仅把 ``reduce`` / ``clear`` 里给出的字段设为期望值。"""
    return RiskConfig(
        reduce=RiskThresholds(**{**IMPOSSIBLE_THRESHOLDS, **(reduce or {})}),
        clear=RiskThresholds(**{**IMPOSSIBLE_THRESHOLDS, **(clear or {})}),
        **overrides,
    )


def _risk(closes: Any, config: RiskConfig, **breadth_kwargs: Any) -> pd.DataFrame:
    index, breadth = _frames(closes, **breadth_kwargs)
    return compute_risk_frame(index, breadth, config)


def _state_series(frame: pd.DataFrame, recovery_days: int = 5) -> list[tuple[str, int]]:
    """按行顺序把 ``compute_risk_frame`` 的输出喂给状态机。"""
    level: str | None = None
    calm = 0
    out: list[tuple[str, int]] = []
    for row in frame.itertuples(index=False):
        level, calm = advance_risk_state(
            level, calm, row.raw_level, bool(row.recovery_ok), recovery_days
        )
        out.append((level, calm))
    return out


def _is_nan(value: Any) -> bool:
    return bool(pd.isna(value))


# ------------------------------------------------------------------ 常量与配置


def test_module_constants():
    assert RISK_LEVELS == ("normal", "insufficient", "reduce", "clear")
    assert PROJECT_ROOT == Path(__file__).resolve().parent.parent
    assert DEFAULT_RISK_CONFIG_PATH == PROJECT_ROOT / "config" / "risk_rules.json"
    assert DEFAULT_RISK_CONFIG_PATH.is_file()
    assert RISK_CONFIG_KEYS == (
        "reduce",
        "clear",
        "ma_window",
        "warmup_days",
        "recovery_days",
        "reduce_fraction",
        "index_code",
    )
    assert RISK_THRESHOLD_KEYS == (
        "ret_1d_max",
        "ret_5d_max",
        "drawdown_60d_max",
        "limit_down_count_min",
        "limit_down_ratio_min",
        "vol_20d_ann_min",
    )
    assert RISK_FRAME_COLUMNS == (
        "date",
        "market_close",
        "ret_1d",
        "ret_5d",
        "drawdown_60d",
        "ma",
        "vol_20d_ann",
        "up_ratio",
        "limit_down_ratio",
        "raw_level",
        "recovery_ok",
        "trigger_reasons",
    )


def test_default_config_file_matches_design_defaults():
    cfg = load_risk_config()
    assert cfg == RiskConfig(
        reduce=RiskThresholds(**REDUCE_DEFAULTS),
        clear=RiskThresholds(**CLEAR_DEFAULTS),
        ma_window=20,
        warmup_days=60,
        recovery_days=5,
        reduce_fraction=0.5,
        index_code="sh000001",
    )
    assert load_risk_config(DEFAULT_RISK_CONFIG_PATH) == cfg

    raw = json.loads(DEFAULT_RISK_CONFIG_PATH.read_text(encoding="utf-8"))
    assert raw == DEFAULT_DICT
    assert list(raw) == list(RISK_CONFIG_KEYS)
    assert risk_config_to_dict(cfg) == DEFAULT_DICT
    assert list(risk_config_to_dict(cfg)) == list(RISK_CONFIG_KEYS)
    assert risk_config_from_dict(raw) == cfg
    assert risk_config_from_dict(risk_config_to_dict(cfg)) == cfg


def test_config_dataclasses_are_frozen():
    cfg = _default_config()
    with pytest.raises(Exception):
        cfg.ma_window = 5  # type: ignore[misc]
    with pytest.raises(Exception):
        cfg.reduce.ret_1d_max = -0.5  # type: ignore[misc]


def test_load_risk_config_custom_values_and_bom(tmp_path: Path):
    payload = copy.deepcopy(DEFAULT_DICT)
    payload["reduce"]["ret_1d_max"] = -0.025
    payload["clear"]["vol_20d_ann_min"] = 0.6
    payload["ma_window"] = 10
    payload["warmup_days"] = 70
    payload["recovery_days"] = 3
    payload["reduce_fraction"] = 0.4
    payload["index_code"] = "sh000300"

    path = tmp_path / "custom_rules.json"
    path.write_text(json.dumps(payload), encoding="utf-8-sig")
    cfg = load_risk_config(path)
    assert cfg.reduce.ret_1d_max == -0.025
    assert cfg.clear.vol_20d_ann_min == 0.6
    assert cfg.ma_window == 10
    assert cfg.warmup_days == 70
    assert cfg.recovery_days == 3
    assert cfg.reduce_fraction == 0.4
    assert cfg.index_code == "sh000300"
    assert risk_config_to_dict(cfg) == payload
    assert load_risk_config(str(path)) == cfg


def test_risk_config_from_dict_normalizes_int_values_for_float_fields():
    data = copy.deepcopy(DEFAULT_DICT)
    data["reduce"]["ret_1d_max"] = 0  # int 0 -> 0.0（允许的边界）
    data["reduce"]["limit_down_ratio_min"] = 1  # int 1 -> 1.0（允许的边界）
    data["clear"]["vol_20d_ann_min"] = 2
    cfg = risk_config_from_dict(data)
    assert cfg.reduce.ret_1d_max == 0.0
    assert isinstance(cfg.reduce.ret_1d_max, float)
    assert cfg.reduce.limit_down_ratio_min == 1.0
    assert isinstance(cfg.reduce.limit_down_ratio_min, float)
    assert cfg.clear.vol_20d_ann_min == 2.0
    assert isinstance(cfg.clear.vol_20d_ann_min, float)


def test_config_accepts_inclusive_boundary_values():
    cfg = _config(
        reduce={
            "ret_1d_max": 0.0,
            "ret_5d_max": -1.0,
            "drawdown_60d_max": 0.0,
            "limit_down_count_min": 0,
            "limit_down_ratio_min": 0.0,
            "vol_20d_ann_min": 0.0,
        },
        clear={
            "ret_1d_max": -1.0,
            "ret_5d_max": 0.0,
            "drawdown_60d_max": -1.0,
            "limit_down_count_min": 0,
            "limit_down_ratio_min": 1.0,
            "vol_20d_ann_min": 0.0,
        },
        ma_window=1,
        warmup_days=1,
        recovery_days=1,
        reduce_fraction=0.0001,
        index_code="sh000001",
    )
    assert cfg.reduce.ret_1d_max == 0.0
    assert cfg.reduce.ret_5d_max == -1.0
    assert cfg.reduce.limit_down_ratio_min == 0.0
    assert cfg.clear.limit_down_ratio_min == 1.0
    assert cfg.clear.vol_20d_ann_min == 0.0
    assert cfg.ma_window == 1
    assert cfg.warmup_days == 1
    assert cfg.recovery_days == 1
    assert cfg.reduce_fraction == 0.0001


@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("ma_window", 0),
        ("ma_window", -1),
        ("ma_window", True),
        ("ma_window", 5.0),
        ("ma_window", "20"),
        ("warmup_days", 0),
        ("warmup_days", -3),
        ("warmup_days", True),
        ("warmup_days", 60.0),
        ("recovery_days", 0),
        ("recovery_days", -1),
        ("recovery_days", True),
        ("recovery_days", 5.0),
        ("reduce_fraction", 0.0),
        ("reduce_fraction", 1.0),
        ("reduce_fraction", -0.1),
        ("reduce_fraction", 1.1),
        ("reduce_fraction", True),
        ("reduce_fraction", "0.5"),
        ("reduce_fraction", float("nan")),
        ("reduce_fraction", float("inf")),
        ("index_code", ""),
        ("index_code", "   "),
        ("index_code", 123),
        ("index_code", None),
    ],
)
def test_risk_config_rejects_invalid_scalar_fields(field: str, bad_value: Any):
    with pytest.raises(ValueError, match=field):
        _default_config(**{field: bad_value})


@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("ret_1d_max", 0.01),
        ("ret_1d_max", -1.01),
        ("ret_1d_max", True),
        ("ret_1d_max", "-0.03"),
        ("ret_1d_max", float("nan")),
        ("ret_1d_max", float("inf")),
        ("ret_5d_max", 0.001),
        ("ret_5d_max", -1.5),
        ("ret_5d_max", None),
        ("drawdown_60d_max", 0.01),
        ("drawdown_60d_max", -1.01),
        ("drawdown_60d_max", "x"),
        ("drawdown_60d_max", float("nan")),
        ("limit_down_count_min", -1),
        ("limit_down_count_min", 200.0),
        ("limit_down_count_min", True),
        ("limit_down_count_min", "200"),
        ("limit_down_count_min", None),
        ("limit_down_ratio_min", -0.01),
        ("limit_down_ratio_min", 1.01),
        ("limit_down_ratio_min", True),
        ("limit_down_ratio_min", "0.05"),
        ("limit_down_ratio_min", float("nan")),
        ("vol_20d_ann_min", -0.01),
        ("vol_20d_ann_min", True),
        ("vol_20d_ann_min", "0.35"),
        ("vol_20d_ann_min", float("inf")),
        ("vol_20d_ann_min", None),
    ],
)
@pytest.mark.parametrize("section", ["reduce", "clear"])
def test_risk_config_rejects_invalid_threshold_fields(
    section: str, field: str, bad_value: Any
):
    with pytest.raises(ValueError, match=field):
        _config(**{section: {field: bad_value}})


def test_risk_thresholds_constructs_with_valid_values_and_rejects_bad_ones():
    thresholds = RiskThresholds(**REDUCE_DEFAULTS)
    assert thresholds.ret_1d_max == -0.03
    assert thresholds.limit_down_count_min == 200
    with pytest.raises(ValueError, match="ret_1d_max"):
        RiskThresholds(**{**REDUCE_DEFAULTS, "ret_1d_max": 0.05})
    with pytest.raises(ValueError, match="limit_down_count_min"):
        RiskThresholds(**{**REDUCE_DEFAULTS, "limit_down_count_min": 1.5})


@pytest.mark.parametrize(
    "bad_section",
    [None, {}, [], "reduce", 1, {"ret_1d_max": -0.03}],
)
def test_risk_config_rejects_invalid_nested_threshold_container(bad_section: Any):
    with pytest.raises(ValueError, match="reduce"):
        RiskConfig(
            reduce=bad_section,  # type: ignore[arg-type]
            clear=RiskThresholds(**CLEAR_DEFAULTS),
        )
    with pytest.raises(ValueError, match="clear"):
        RiskConfig(
            reduce=RiskThresholds(**REDUCE_DEFAULTS),
            clear=bad_section,  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    ("section", "field", "bad_value"),
    [
        ("reduce", "ret_1d_max", 0.01),
        ("clear", "vol_20d_ann_min", -1),
        ("reduce", "limit_down_count_min", 1.5),
        ("clear", "limit_down_ratio_min", 2),
        ("clear", "drawdown_60d_max", "x"),
    ],
)
def test_risk_config_from_dict_names_full_threshold_key_path(
    section: str, field: str, bad_value: Any
):
    data = copy.deepcopy(DEFAULT_DICT)
    data[section][field] = bad_value
    with pytest.raises(ValueError, match=f"{section}\\.{field}"):
        risk_config_from_dict(data)


def test_risk_config_from_dict_rejects_non_mapping():
    for bad in (None, [], "x", 1, [("reduce", {})]):
        with pytest.raises(ValueError):
            risk_config_from_dict(bad)  # type: ignore[arg-type]


def test_risk_config_to_dict_rejects_non_config():
    for bad in (None, DEFAULT_DICT, "x", 1):
        with pytest.raises(ValueError):
            risk_config_to_dict(bad)  # type: ignore[arg-type]


def test_risk_config_to_dict_returns_independent_copy():
    cfg = _default_config()
    out = risk_config_to_dict(cfg)
    out["reduce"]["ret_1d_max"] = -0.9
    out["ma_window"] = 99
    out["clear"]["new_key"] = 1
    assert cfg.reduce.ret_1d_max == -0.03
    assert cfg.ma_window == 20
    assert "new_key" not in cfg.clear.__dict__
    assert risk_config_to_dict(cfg) == DEFAULT_DICT

    data = copy.deepcopy(DEFAULT_DICT)
    snapshot = copy.deepcopy(data)
    cfg2 = risk_config_from_dict(data)
    assert data == snapshot
    assert cfg2 == cfg


def test_load_risk_config_rejects_missing_and_malformed_files(tmp_path: Path):
    missing = tmp_path / "no_such_rules.json"
    with pytest.raises(ValueError) as excinfo:
        load_risk_config(missing)
    assert str(missing) in str(excinfo.value)

    with pytest.raises(ValueError) as excinfo:
        load_risk_config(tmp_path)  # 目录不是文件
    assert str(tmp_path) in str(excinfo.value)

    with pytest.raises(ValueError, match="path"):
        load_risk_config(123)  # type: ignore[arg-type]

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError) as excinfo:
        load_risk_config(bad_json)
    assert str(bad_json) in str(excinfo.value)

    bad_utf8 = tmp_path / "bad_utf8.json"
    bad_utf8.write_bytes(b"\xff\xfe\x00not-utf8")
    with pytest.raises(ValueError) as excinfo:
        load_risk_config(bad_utf8)
    assert str(bad_utf8) in str(excinfo.value)

    for name, payload in (
        ("list.json", [1, 2, 3]),
        ("string.json", "x"),
        ("null.json", None),
        ("number.json", 7),
    ):
        target = tmp_path / name
        target.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(ValueError) as excinfo:
            load_risk_config(target)
        assert str(target) in str(excinfo.value)


def test_load_risk_config_rejects_structural_errors_with_key_and_path(tmp_path: Path):
    def _write(name: str, payload: Any) -> Path:
        target = tmp_path / name
        target.write_text(json.dumps(payload), encoding="utf-8")
        return target

    payload = copy.deepcopy(DEFAULT_DICT)
    payload["hysteresis"] = 1
    target = _write("unknown_top.json", payload)
    with pytest.raises(ValueError) as excinfo:
        load_risk_config(target)
    text = str(excinfo.value)
    assert "hysteresis" in text and str(target) in text

    payload = copy.deepcopy(DEFAULT_DICT)
    del payload["recovery_days"]
    target = _write("missing_top.json", payload)
    with pytest.raises(ValueError) as excinfo:
        load_risk_config(target)
    text = str(excinfo.value)
    assert "recovery_days" in text and str(target) in text

    payload = copy.deepcopy(DEFAULT_DICT)
    payload["reduce"]["foo"] = 1
    target = _write("unknown_nested.json", payload)
    with pytest.raises(ValueError) as excinfo:
        load_risk_config(target)
    text = str(excinfo.value)
    assert "foo" in text and "reduce" in text and str(target) in text

    payload = copy.deepcopy(DEFAULT_DICT)
    del payload["clear"]["vol_20d_ann_min"]
    target = _write("missing_nested.json", payload)
    with pytest.raises(ValueError) as excinfo:
        load_risk_config(target)
    text = str(excinfo.value)
    assert "vol_20d_ann_min" in text and "clear" in text and str(target) in text

    payload = copy.deepcopy(DEFAULT_DICT)
    payload["reduce"] = [1, 2]
    target = _write("bad_section.json", payload)
    with pytest.raises(ValueError) as excinfo:
        load_risk_config(target)
    text = str(excinfo.value)
    assert "reduce" in text and str(target) in text

    payload = copy.deepcopy(DEFAULT_DICT)
    payload["reduce"]["ret_1d_max"] = 0.01
    target = _write("bad_nested_value.json", payload)
    with pytest.raises(ValueError) as excinfo:
        load_risk_config(target)
    text = str(excinfo.value)
    assert "reduce.ret_1d_max" in text and str(target) in text

    payload = copy.deepcopy(DEFAULT_DICT)
    payload["ma_window"] = 0
    target = _write("bad_scalar.json", payload)
    with pytest.raises(ValueError) as excinfo:
        load_risk_config(target)
    text = str(excinfo.value)
    assert "ma_window" in text and str(target) in text


# ------------------------------------------------------------------ 指标定义


def test_indicators_match_definitions_on_known_series():
    index, breadth = _frames(
        [100.0] * 60 + [105.0, 94.5],
        up_count=[2000] * 61 + [2500],
        limit_down_count=[5] * 61 + [100],
        total=5000,
    )
    frame = compute_risk_frame(index, breadth, _default_config())

    assert list(frame.columns) == list(RISK_FRAME_COLUMNS)
    assert len(frame) == 62
    assert frame["date"].tolist() == list(pd.bdate_range(DAY0, periods=62))
    assert frame["market_close"].dtype == np.dtype("float64")
    assert frame["recovery_ok"].dtype == np.dtype("bool")
    assert all(isinstance(reasons, tuple) for reasons in frame["trigger_reasons"])
    assert frame["raw_level"].tolist()[:59] == ["insufficient"] * 59
    assert frame["raw_level"].tolist()[59:] == ["normal", "normal", "clear"]
    assert frame["trigger_reasons"].tolist()[:60] == [()] * 60
    assert frame["trigger_reasons"].iloc[61] == ("ret_1d",)

    # 第 1 行：只有比率有定义；收益/均线/回撤/波动窗口未成形 → NaN
    for column in ("ret_1d", "ret_5d", "drawdown_60d", "ma", "vol_20d_ann"):
        assert _is_nan(frame[column].iloc[0]), column
    assert frame["up_ratio"].iloc[0] == pytest.approx(2000 / 5000)
    assert frame["limit_down_ratio"].iloc[0] == pytest.approx(5 / 5000)
    assert frame["raw_level"].iloc[0] == "insufficient"
    assert frame["recovery_ok"].iloc[0] == False  # noqa: E712

    # 第 60 行（index 59）：首个预热完成行；全平 → 指标 0、close == MA → 不算站上
    assert frame["ret_1d"].iloc[59] == 0.0
    assert frame["ret_5d"].iloc[59] == 0.0
    assert frame["drawdown_60d"].iloc[59] == 0.0
    assert frame["ma"].iloc[59] == 100.0
    assert frame["vol_20d_ann"].iloc[59] == 0.0
    assert frame["raw_level"].iloc[59] == "normal"
    assert frame["recovery_ok"].iloc[59] == False  # noqa: E712
    assert frame["trigger_reasons"].iloc[59] == ()

    # 第 61 行：收盘 105；ret_1d/ret_5d/MA 手算可核对
    assert frame["ret_1d"].iloc[60] == pytest.approx(0.05)
    assert frame["ret_5d"].iloc[60] == pytest.approx(0.05)
    assert frame["drawdown_60d"].iloc[60] == pytest.approx(0.0)
    assert frame["ma"].iloc[60] == pytest.approx(100.25)
    expected_vol_60 = float(np.std([0.0] * 19 + [0.05], ddof=1) * np.sqrt(252))
    assert frame["vol_20d_ann"].iloc[60] == pytest.approx(
        expected_vol_60, rel=1e-12, abs=1e-15
    )
    assert frame["up_ratio"].iloc[60] == pytest.approx(2000 / 5000)
    assert frame["limit_down_ratio"].iloc[60] == pytest.approx(5 / 5000)
    assert frame["raw_level"].iloc[60] == "normal"
    assert frame["recovery_ok"].iloc[60] == True  # noqa: E712 105 > 100.25

    # 第 62 行：收盘 94.5；收益/回撤/MA/波动全部按 ≤当日 行计算
    assert frame["ret_1d"].iloc[61] == pytest.approx(-0.10)
    assert frame["ret_5d"].iloc[61] == pytest.approx(-0.055)
    assert frame["drawdown_60d"].iloc[61] == pytest.approx(-0.10)
    assert frame["ma"].iloc[61] == pytest.approx(99.975)
    expected_vol_61 = float(
        np.std([0.0] * 18 + [0.05, -0.10], ddof=1) * np.sqrt(252)
    )
    assert frame["vol_20d_ann"].iloc[61] == pytest.approx(
        expected_vol_61, rel=1e-12, abs=1e-15
    )
    assert frame["up_ratio"].iloc[61] == pytest.approx(2500 / 5000)
    assert frame["limit_down_ratio"].iloc[61] == pytest.approx(100 / 5000)
    assert frame["raw_level"].iloc[61] == "clear"
    assert frame["recovery_ok"].iloc[61] == False  # noqa: E712
    assert frame["trigger_reasons"].iloc[61] == ("ret_1d",)

    # 未完成预热的第 59 行（index 58）：指标能用则算，回撤窗口仍为 NaN
    assert frame["ret_1d"].iloc[58] == 0.0
    assert frame["ret_5d"].iloc[58] == 0.0
    assert _is_nan(frame["drawdown_60d"].iloc[58])
    assert frame["ma"].iloc[58] == 100.0
    assert frame["vol_20d_ann"].iloc[58] == 0.0
    assert frame["raw_level"].iloc[58] == "insufficient"
    assert frame["trigger_reasons"].iloc[58] == ()


def test_drawdown_60d_uses_exact_rolling_60_row_peak():
    # 200 的峰值在 index 9；到 index 68 的 60 行窗口 [9, 68] 仍含它；
    # index 69 的窗口 [10, 69] 已把它滚出 → 回撤归零。
    closes = [100.0] * 9 + [200.0] + [100.0] * 61
    frame = _risk(closes, _default_config())
    assert len(frame) == 71

    assert _is_nan(frame["drawdown_60d"].iloc[9])  # 60 行窗口未满
    assert _is_nan(frame["drawdown_60d"].iloc[58])
    assert frame["drawdown_60d"].iloc[59] == pytest.approx(-0.5)
    assert frame["drawdown_60d"].iloc[68] == pytest.approx(-0.5)
    assert frame["drawdown_60d"].iloc[69] == pytest.approx(0.0)
    assert frame["drawdown_60d"].iloc[70] == pytest.approx(0.0)

    assert frame["raw_level"].iloc[59] == "clear"
    assert frame["trigger_reasons"].iloc[59] == ("drawdown_60d",)
    assert frame["raw_level"].iloc[68] == "clear"
    assert frame["trigger_reasons"].iloc[68] == ("drawdown_60d",)
    assert frame["raw_level"].iloc[69] == "normal"
    assert frame["recovery_ok"].iloc[69] == False  # noqa: E712 close == MA20 == 100
    assert frame["trigger_reasons"].iloc[69] == ()


def test_vol_20d_ann_is_sample_std_of_20_returns_times_sqrt252():
    # 19 个 0 收益 + 1 个 +10%：样本标准差（ddof=1）年化 ≈ 0.35496 ≥ 0.35，
    # 而总体标准差（ddof=0）年化 ≈ 0.3460 < 0.35 —— 用来锁定“样本标准差”口径。
    frame = _risk([100.0] * 60 + [110.0], _default_config())
    expected = float(np.std([0.0] * 19 + [0.1], ddof=1) * np.sqrt(252))
    population = float(np.std([0.0] * 19 + [0.1], ddof=0) * np.sqrt(252))
    assert expected >= 0.35 and expected < 0.50
    assert population < 0.35
    assert frame["vol_20d_ann"].iloc[60] == pytest.approx(
        expected, rel=1e-12, abs=1e-15
    )
    assert frame["raw_level"].iloc[59] == "normal"
    assert frame["raw_level"].iloc[60] == "reduce"
    assert frame["trigger_reasons"].iloc[60] == ("vol_20d_ann",)


def test_default_vol_threshold_clear_triggers_at_50pct():
    # 19 个 0 收益 + 1 个 +15%：样本年化波动 ≈ 0.5324 ≥ 0.50 → clear；
    # 其余 clear 条件（1d/5d 收益为正、回撤 0、计数/比率 5 家/0.1%）均不命中。
    frame = _risk([100.0] * 60 + [115.0], _default_config())
    expected = float(np.std([0.0] * 19 + [0.15], ddof=1) * np.sqrt(252))
    assert expected >= 0.50
    assert frame["vol_20d_ann"].iloc[60] == pytest.approx(
        expected, rel=1e-12, abs=1e-15
    )
    assert frame["raw_level"].iloc[60] == "clear"
    assert frame["trigger_reasons"].iloc[60] == ("vol_20d_ann",)
    assert frame["recovery_ok"].iloc[60] == False  # noqa: E712


def test_ma_column_uses_configured_window_and_recovery_is_strictly_above():
    closes = [100.0] * 56 + [101.0, 102.0, 103.0, 104.0]
    frame = _risk(closes, _config(ma_window=5))
    assert frame["ma"].iloc[59] == pytest.approx(102.0)  # mean(100,101,102,103,104)
    assert frame["market_close"].iloc[59] == 104.0
    assert frame["raw_level"].iloc[59] == "normal"
    assert frame["recovery_ok"].iloc[59] == True  # noqa: E712

    # 默认 ma_window=20：close == MA → normal 但 recovery_ok=False
    flat = _risk([100.0] * 60, _default_config())
    assert flat["raw_level"].iloc[59] == "normal"
    assert flat["ma"].iloc[59] == 100.0
    assert flat["recovery_ok"].iloc[59] == False  # noqa: E712

    # close < MA → 不算恢复条件
    below = _risk([100.0] * 59 + [99.0], _default_config())
    assert below["raw_level"].iloc[59] == "normal"
    assert below["ma"].iloc[59] == pytest.approx(99.95)
    assert below["recovery_ok"].iloc[59] == False  # noqa: E712

    # 略微站上 MA（101 vs 100.05）→ 恢复条件成立；用 60 行全平 + 次日 100.01
    above = _risk([100.0] * 60 + [100.01], _default_config())
    assert above["raw_level"].iloc[60] == "normal"
    assert above["ma"].iloc[60] == pytest.approx(100.0005)
    assert above["recovery_ok"].iloc[60] == True  # noqa: E712


def test_up_ratio_is_report_only_and_does_not_trigger():
    frame = _risk(
        [100.0] * 59 + [101.0],
        _default_config(),
        up_count=[2000] * 59 + [0],
        total=5000,
    )
    assert frame["up_ratio"].iloc[59] == 0.0
    assert frame["raw_level"].iloc[59] == "normal"
    assert frame["trigger_reasons"].iloc[59] == ()
    assert frame["recovery_ok"].iloc[59] == True  # noqa: E712 close 101 > MA 100.05

    # up_ratio 为 1 同样只是报告值
    all_up = _risk(
        [100.0] * 59 + [101.0],
        _default_config(),
        up_count=[0] * 59 + [5000],
    )
    assert all_up["up_ratio"].iloc[59] == 1.0
    assert all_up["raw_level"].iloc[59] == "normal"


def test_metrics_use_row_order_not_calendar_gaps():
    dates = pd.bdate_range(DAY0, periods=120)[::2][:60]
    index, breadth = _frames([100.0] * 59 + [101.0], dates=dates)
    frame = compute_risk_frame(index, breadth, _default_config())
    assert len(frame) == 60
    assert frame["raw_level"].iloc[59] == "normal"
    assert frame["recovery_ok"].iloc[59] == True  # noqa: E712
    assert frame["ret_5d"].iloc[59] == pytest.approx(0.01)


# ------------------------------------------------------------------ 阈值边界


def test_ret_1d_reduce_boundary_is_inclusive():
    cfg = _config(reduce={"ret_1d_max": -0.05})
    at = _risk([100.0] * 59 + [95.0], cfg)
    assert at["ret_1d"].iloc[-1] == pytest.approx(-0.05)
    assert at["raw_level"].iloc[-1] == "reduce"
    assert at["trigger_reasons"].iloc[-1] == ("ret_1d",)

    above = _risk([100.0] * 59 + [95.01], cfg)
    assert above["ret_1d"].iloc[-1] > -0.05
    assert above["raw_level"].iloc[-1] == "normal"
    assert above["trigger_reasons"].iloc[-1] == ()


def test_ret_1d_clear_boundary_is_inclusive():
    cfg = _config(clear={"ret_1d_max": -0.05})
    at = _risk([100.0] * 59 + [95.0], cfg)
    assert at["ret_1d"].iloc[-1] == pytest.approx(-0.05)
    assert at["raw_level"].iloc[-1] == "clear"
    assert at["trigger_reasons"].iloc[-1] == ("ret_1d",)

    above = _risk([100.0] * 59 + [95.01], cfg)
    assert above["ret_1d"].iloc[-1] > -0.05
    assert above["raw_level"].iloc[-1] == "normal"
    assert above["trigger_reasons"].iloc[-1] == ()


def test_ret_5d_reduce_boundary_is_inclusive():
    cfg = _config(reduce={"ret_5d_max": -0.05})
    at = _risk([100.0] * 59 + [95.0], cfg)
    assert at["ret_5d"].iloc[-1] == pytest.approx(-0.05)
    assert at["raw_level"].iloc[-1] == "reduce"
    assert at["trigger_reasons"].iloc[-1] == ("ret_5d",)

    above = _risk([100.0] * 59 + [95.01], cfg)
    assert above["ret_5d"].iloc[-1] > -0.05
    assert above["raw_level"].iloc[-1] == "normal"
    assert above["trigger_reasons"].iloc[-1] == ()


def test_ret_5d_clear_boundary_is_inclusive():
    cfg = _config(clear={"ret_5d_max": -0.08})
    at = _risk([100.0] * 59 + [92.0], cfg)
    assert at["ret_5d"].iloc[-1] == pytest.approx(-0.08)
    assert at["raw_level"].iloc[-1] == "clear"
    assert at["trigger_reasons"].iloc[-1] == ("ret_5d",)

    above = _risk([100.0] * 59 + [92.01], cfg)
    assert above["ret_5d"].iloc[-1] > -0.08
    assert above["raw_level"].iloc[-1] == "normal"
    assert above["trigger_reasons"].iloc[-1] == ()


def test_drawdown_60d_reduce_boundary_is_inclusive():
    cfg = _config(reduce={"drawdown_60d_max": -0.10})
    at = _risk([100.0] * 59 + [90.0], cfg)
    # 100 → 90 恰为 -10%；按 <= 必须触发（不能被浮点 -0.099999... 挡掉）
    assert at["drawdown_60d"].iloc[-1] == pytest.approx(-0.10)
    assert at["raw_level"].iloc[-1] == "reduce"
    assert at["trigger_reasons"].iloc[-1] == ("drawdown_60d",)

    above = _risk([100.0] * 59 + [90.01], cfg)
    assert above["drawdown_60d"].iloc[-1] > -0.10
    assert above["raw_level"].iloc[-1] == "normal"
    assert above["trigger_reasons"].iloc[-1] == ()


def test_drawdown_60d_clear_boundary_is_inclusive():
    cfg = _config(clear={"drawdown_60d_max": -0.15})
    at = _risk([100.0] * 59 + [85.0], cfg)
    assert at["drawdown_60d"].iloc[-1] == pytest.approx(-0.15)
    assert at["raw_level"].iloc[-1] == "clear"
    assert at["trigger_reasons"].iloc[-1] == ("drawdown_60d",)

    above = _risk([100.0] * 59 + [85.01], cfg)
    assert above["drawdown_60d"].iloc[-1] > -0.15
    assert above["raw_level"].iloc[-1] == "normal"
    assert above["trigger_reasons"].iloc[-1] == ()


def test_limit_down_count_reduce_boundary_is_inclusive():
    cfg = _config(reduce={"limit_down_count_min": 200})
    at = _risk(
        [100.0] * 60, cfg, limit_down_count=[5] * 59 + [200], total=5000
    )
    assert at["limit_down_ratio"].iloc[-1] == pytest.approx(0.04)  # 比率阈值不可达
    assert at["raw_level"].iloc[-1] == "reduce"
    assert at["trigger_reasons"].iloc[-1] == ("limit_down_count",)

    below = _risk(
        [100.0] * 60, cfg, limit_down_count=[5] * 59 + [199], total=5000
    )
    assert below["raw_level"].iloc[-1] == "normal"
    assert below["trigger_reasons"].iloc[-1] == ()


def test_limit_down_count_clear_boundary_is_inclusive():
    cfg = _config(clear={"limit_down_count_min": 500})
    at = _risk(
        [100.0] * 60, cfg, limit_down_count=[5] * 59 + [500], total=5000
    )
    assert at["raw_level"].iloc[-1] == "clear"
    assert at["trigger_reasons"].iloc[-1] == ("limit_down_count",)

    below = _risk(
        [100.0] * 60, cfg, limit_down_count=[5] * 59 + [499], total=5000
    )
    assert below["raw_level"].iloc[-1] == "normal"
    assert below["trigger_reasons"].iloc[-1] == ()


def test_limit_down_ratio_reduce_boundary_is_inclusive():
    cfg = _config(reduce={"limit_down_ratio_min": 0.05})
    at = _risk(
        [100.0] * 60, cfg, limit_down_count=[5] * 59 + [200], total=4000
    )
    assert at["limit_down_ratio"].iloc[-1] == pytest.approx(0.05)
    assert at["raw_level"].iloc[-1] == "reduce"
    assert at["trigger_reasons"].iloc[-1] == ("limit_down_ratio",)

    below = _risk(
        [100.0] * 60, cfg, limit_down_count=[5] * 59 + [199], total=4000
    )
    assert below["limit_down_ratio"].iloc[-1] == pytest.approx(199 / 4000)
    assert below["raw_level"].iloc[-1] == "normal"
    assert below["trigger_reasons"].iloc[-1] == ()


def test_limit_down_ratio_clear_boundary_is_inclusive():
    cfg = _config(clear={"limit_down_ratio_min": 0.10})
    at = _risk(
        [100.0] * 60, cfg, limit_down_count=[5] * 59 + [400], total=4000
    )
    assert at["limit_down_ratio"].iloc[-1] == pytest.approx(0.10)
    assert at["raw_level"].iloc[-1] == "clear"
    assert at["trigger_reasons"].iloc[-1] == ("limit_down_ratio",)

    below = _risk(
        [100.0] * 60, cfg, limit_down_count=[5] * 59 + [399], total=4000
    )
    assert below["limit_down_ratio"].iloc[-1] == pytest.approx(399 / 4000)
    assert below["raw_level"].iloc[-1] == "normal"
    assert below["trigger_reasons"].iloc[-1] == ()


def test_vol_20d_ann_reduce_boundary_is_inclusive():
    index, breadth = _frames([100.0] * 59 + [95.0])
    neutral = compute_risk_frame(index, breadth, _config())
    vol = float(neutral["vol_20d_ann"].iloc[-1])
    assert math.isfinite(vol) and vol > 0

    at = compute_risk_frame(index, breadth, _config(reduce={"vol_20d_ann_min": vol}))
    assert at["vol_20d_ann"].iloc[-1] == vol
    assert at["raw_level"].iloc[-1] == "reduce"
    assert at["trigger_reasons"].iloc[-1] == ("vol_20d_ann",)

    just_above = _config(reduce={"vol_20d_ann_min": float(np.nextafter(vol, np.inf))})
    above = compute_risk_frame(index, breadth, just_above)
    assert above["raw_level"].iloc[-1] == "normal"
    assert above["trigger_reasons"].iloc[-1] == ()


def test_vol_20d_ann_clear_boundary_is_inclusive():
    index, breadth = _frames([100.0] * 59 + [95.0])
    neutral = compute_risk_frame(index, breadth, _config())
    vol = float(neutral["vol_20d_ann"].iloc[-1])
    assert math.isfinite(vol) and vol > 0

    at = compute_risk_frame(index, breadth, _config(clear={"vol_20d_ann_min": vol}))
    assert at["raw_level"].iloc[-1] == "clear"
    assert at["trigger_reasons"].iloc[-1] == ("vol_20d_ann",)

    just_above = _config(clear={"vol_20d_ann_min": float(np.nextafter(vol, np.inf))})
    above = compute_risk_frame(index, breadth, just_above)
    assert above["raw_level"].iloc[-1] == "normal"
    assert above["trigger_reasons"].iloc[-1] == ()


def test_clear_takes_priority_over_reduce_and_reasons_only_list_clear_matches():
    cfg = _config(
        reduce={"drawdown_60d_max": -0.10},
        clear={"ret_1d_max": -0.05},
    )
    frame = _risk([100.0] * 59 + [90.0], cfg)
    assert frame["ret_1d"].iloc[-1] == pytest.approx(-0.10)  # 命中 clear
    assert frame["drawdown_60d"].iloc[-1] == pytest.approx(-0.10)  # 命中 reduce
    assert frame["raw_level"].iloc[-1] == "clear"
    assert frame["trigger_reasons"].iloc[-1] == ("ret_1d",)


def test_default_reduce_reasons_are_ordered_metric_names():
    frame = _risk(
        [100.0] * 59 + [97.0],
        _default_config(),
        limit_down_count=[5] * 59 + [200],
    )
    assert frame["ret_1d"].iloc[-1] == pytest.approx(-0.03)  # reduce 边界
    assert frame["ret_5d"].iloc[-1] == pytest.approx(-0.03)  # 未到 reduce -0.05
    assert frame["drawdown_60d"].iloc[-1] == pytest.approx(-0.03)  # 未到 -0.10
    assert frame["raw_level"].iloc[-1] == "reduce"
    assert frame["trigger_reasons"].iloc[-1] == ("ret_1d", "limit_down_count")


def test_default_clear_reasons_are_ordered_metric_names():
    index, breadth = _frames(
        [100.0] * 59 + [90.0],
        limit_down_count=[5] * 59 + [500],
        total=5000,
    )
    frame = compute_risk_frame(index, breadth, _default_config())
    assert frame["raw_level"].iloc[-1] == "clear"
    assert frame["trigger_reasons"].iloc[-1] == (
        "ret_1d",
        "ret_5d",
        "limit_down_count",
        "limit_down_ratio",
    )


def test_ratio_and_count_can_both_trigger_reduce():
    frame = _risk(
        [100.0] * 60,
        _default_config(),
        limit_down_count=[5] * 59 + [300],
        total=4000,
    )
    assert frame["raw_level"].iloc[-1] == "reduce"
    assert frame["trigger_reasons"].iloc[-1] == (
        "limit_down_count",
        "limit_down_ratio",
    )


# ------------------------------------------------------------------ 预热 / insufficient


def test_insufficient_before_60_rows_even_if_some_metrics_available():
    frame = _risk([100.0] * 59, _default_config())
    assert len(frame) == 59
    assert (frame["raw_level"] == "insufficient").all()
    assert not frame["recovery_ok"].any()
    assert all(reasons == () for reasons in frame["trigger_reasons"])

    # 窗口已满的指标照常计算；未满的为 NaN
    assert frame["ret_1d"].iloc[1] == 0.0
    assert frame["ret_5d"].iloc[5] == 0.0
    assert frame["ma"].iloc[19] == 100.0
    assert frame["vol_20d_ann"].iloc[20] == 0.0
    assert _is_nan(frame["vol_20d_ann"].iloc[19])
    assert _is_nan(frame["drawdown_60d"].iloc[58])
    assert _is_nan(frame["ret_1d"].iloc[0])


def test_first_ready_row_is_the_60th_and_can_be_normal_or_trigger():
    calm = _risk([100.0] * 60, _default_config())
    assert (calm["raw_level"].iloc[:59] == "insufficient").all()
    assert calm["raw_level"].iloc[59] == "normal"
    assert calm["drawdown_60d"].iloc[59] == 0.0
    assert calm["ma"].iloc[59] == 100.0
    assert calm["vol_20d_ann"].iloc[59] == 0.0
    assert calm["recovery_ok"].iloc[59] == False  # noqa: E712 close == MA20

    crash = _risk([100.0] * 59 + [90.0], _default_config())
    assert crash["raw_level"].iloc[59] == "clear"
    assert crash["trigger_reasons"].iloc[59] == ("ret_1d", "ret_5d")


def test_custom_warmup_days_delays_readiness():
    frame = _risk([100.0] * 65, _config(warmup_days=65))
    assert (frame["raw_level"].iloc[:64] == "insufficient").all()
    assert frame["raw_level"].iloc[64] == "normal"
    assert frame["recovery_ok"].iloc[64] == False  # noqa: E712
    # 虽然指标在 59 行已成形，但 warmup_days=65 之前一律 insufficient
    assert math.isfinite(frame["drawdown_60d"].iloc[59])


def test_warmup_shorter_than_metric_windows_still_waits_for_metrics():
    # ma_window=70 > warmup_days=60：第 70 行 ma 才成形
    frame = _risk([100.0] * 70, _config(ma_window=70))
    assert (frame["raw_level"].iloc[:69] == "insufficient").all()
    assert _is_nan(frame["ma"].iloc[68])
    assert frame["ma"].iloc[69] == 100.0
    assert frame["raw_level"].iloc[69] == "normal"

    # warmup_days 小于 60 也不会提前结束：60 日回撤仍需 60 行
    small = _risk([100.0] * 60, _config(warmup_days=10))
    assert (small["raw_level"].iloc[:59] == "insufficient").all()
    assert small["raw_level"].iloc[59] == "normal"
    assert small["recovery_ok"].iloc[59] == False  # noqa: E712

    short = _risk([100.0] * 30, _config(warmup_days=10, ma_window=10))
    assert (short["raw_level"] == "insufficient").all()
    assert _is_nan(short["drawdown_60d"].iloc[29])
    assert math.isfinite(short["vol_20d_ann"].iloc[29])


def test_frame_and_state_machine_episode_clear_then_five_day_recovery():
    # 60 行全平 → 第 60 行 normal；第 61 行 -10% 触发 clear；
    # 随后 105 连续 5 日收盘 > MA20 且无触发 → 第 5 日恢复 normal。
    closes = [100.0] * 60 + [90.0] + [105.0] * 5
    frame = _risk(closes, _config(clear={"ret_1d_max": -0.05}))
    assert frame["raw_level"].iloc[59] == "normal"
    assert frame["raw_level"].iloc[60] == "clear"
    assert frame["trigger_reasons"].iloc[60] == ("ret_1d",)
    assert frame["recovery_ok"].iloc[60] == False  # noqa: E712
    for pos in range(61, 66):
        assert frame["raw_level"].iloc[pos] == "normal", pos
        assert frame["recovery_ok"].iloc[pos] == True, pos  # noqa: E712

    states = _state_series(frame)
    assert states[59] == ("normal", 0)
    assert states[60] == ("clear", 0)
    assert states[61] == ("clear", 1)
    assert states[62] == ("clear", 2)
    assert states[63] == ("clear", 3)
    assert states[64] == ("clear", 4)
    assert states[65] == ("normal", 0)


# ------------------------------------------------------------------ NaN / 缺失 / 非法数据


def test_invalid_index_dates_raise():
    index, breadth = _frames([100.0] * 5)

    dup = index.copy()
    dup.loc[1, "date"] = dup.loc[0, "date"]
    with pytest.raises(ValueError, match="重复"):
        compute_risk_frame(dup, breadth, _default_config())

    unsorted = index.iloc[::-1].reset_index(drop=True)
    with pytest.raises(ValueError, match="升序"):
        compute_risk_frame(unsorted, breadth, _default_config())

    bad = pd.DataFrame({
        "date": ["2024-01-02", "2024-01-03", "not-a-date", "2024-01-05", "2024-01-08"],
        "market_close": [100.0] * 5,
    })
    with pytest.raises(ValueError, match="date"):
        compute_risk_frame(bad, breadth, _default_config())

    nat = index.copy()
    nat.loc[2, "date"] = pd.NaT
    with pytest.raises(ValueError, match="date"):
        compute_risk_frame(nat, breadth, _default_config())

    numeric = index.copy()
    numeric["date"] = [20240102, 20240103, 20240104, 20240105, 20240108]
    with pytest.raises(ValueError, match="date"):
        compute_risk_frame(numeric, breadth, _default_config())

    tz = index.copy()
    tz["date"] = tz["date"].dt.tz_localize("Asia/Shanghai")
    with pytest.raises(ValueError, match="时区"):
        compute_risk_frame(tz, breadth, _default_config())


def test_breadth_dates_must_be_unique_and_ascending():
    index, breadth = _frames([100.0] * 10)

    dup = breadth.copy()
    dup.loc[1, "date"] = dup.loc[0, "date"]
    with pytest.raises(ValueError, match="重复"):
        compute_risk_frame(index, dup, _default_config())

    unsorted = breadth.iloc[::-1].reset_index(drop=True)
    with pytest.raises(ValueError, match="升序"):
        compute_risk_frame(index, unsorted, _default_config())


def test_breadth_must_cover_every_index_date():
    index, breadth = _frames([100.0] * 10)
    missing = breadth.drop(index=[3]).reset_index(drop=True)
    missing_date = index["date"].iloc[3]
    with pytest.raises(ValueError) as excinfo:
        compute_risk_frame(index, missing, _default_config())
    text = str(excinfo.value)
    assert "breadth" in text and "缺少" in text
    assert f"{missing_date:%Y-%m-%d}" in text

    # 缺行即便发生在预热期也硬失败（与 NaN 行情不同：结构缺失不静默）
    only_last = _frames([100.0] * 59)[1].drop(index=[58]).reset_index(drop=True)
    with pytest.raises(ValueError, match="breadth"):
        compute_risk_frame(_frames([100.0] * 59)[0], only_last, _default_config())


def test_breadth_extra_dates_are_ignored_and_aligned_by_date():
    n = 60
    dates = pd.bdate_range("2024-03-01", periods=n)
    closes = [100.0] * (n - 1) + [101.0]
    index, breadth = _frames(closes, dates=dates)

    before = pd.bdate_range("2024-02-01", periods=5)
    after = pd.bdate_range("2024-06-03", periods=5)
    extra = pd.DataFrame({
        "date": list(before) + list(after),
        "up_count": [1234] * 10,
        "limit_down_count": [42] * 10,
        "total": [6000] * 10,
    })
    combined = pd.concat([extra.iloc[:5], breadth, extra.iloc[5:]], ignore_index=True)

    base = compute_risk_frame(index, breadth, _default_config())
    with_extra = compute_risk_frame(index, combined, _default_config())
    pd.testing.assert_frame_equal(base, with_extra, check_exact=True)
    assert with_extra["raw_level"].iloc[-1] == "normal"
    assert with_extra["recovery_ok"].iloc[-1] == True  # noqa: E712
    assert with_extra["up_ratio"].iloc[-1] == pytest.approx(2000 / 5000)


@pytest.mark.parametrize(
    ("which", "missing"),
    [
        ("index", "market_close"),
        ("index", "date"),
        ("breadth", "total"),
        ("breadth", "up_count"),
        ("breadth", "limit_down_count"),
        ("breadth", "date"),
    ],
)
def test_missing_required_columns_raise(which: str, missing: str):
    index, breadth = _frames([100.0] * 10)
    if which == "index":
        frame_index, frame_breadth = index.drop(columns=[missing]), breadth
    else:
        frame_index, frame_breadth = index, breadth.drop(columns=[missing])
    with pytest.raises(ValueError, match=missing):
        compute_risk_frame(frame_index, frame_breadth, _default_config())


def test_empty_frames_are_rejected():
    index, breadth = _frames([100.0] * 5)
    with pytest.raises(ValueError, match="不能为空"):
        compute_risk_frame(index.iloc[0:0].copy(), breadth, _default_config())
    with pytest.raises(ValueError, match="不能为空"):
        compute_risk_frame(index, breadth.iloc[0:0].copy(), _default_config())


@pytest.mark.parametrize("bad", [None, [], {"date": []}, "index", 1])
def test_compute_risk_frame_requires_dataframes(bad: Any):
    index, breadth = _frames([100.0] * 5)
    with pytest.raises(ValueError, match="DataFrame"):
        compute_risk_frame(bad, breadth, _default_config())
    with pytest.raises(ValueError, match="DataFrame"):
        compute_risk_frame(index, bad, _default_config())


@pytest.mark.parametrize("bad_config", [None, DEFAULT_DICT, "config", 1])
def test_compute_risk_frame_requires_risk_config(bad_config: Any):
    index, breadth = _frames([100.0] * 60)
    with pytest.raises(ValueError, match="RiskConfig"):
        compute_risk_frame(index, breadth, bad_config)  # type: ignore[arg-type]


def test_market_close_nan_after_warmup_raises():
    dates = pd.bdate_range(DAY0, periods=70)
    closes = [100.0] * 70
    closes[65] = float("nan")
    index, breadth = _frames(closes, dates=dates)
    with pytest.raises(ValueError) as excinfo:
        compute_risk_frame(index, breadth, _default_config())
    text = str(excinfo.value)
    assert "NaN" in text
    assert "market_close" in text
    assert f"{dates[65]:%Y-%m-%d}" in text

    # 首个预热完成行（第 60 行）本身 NaN 也硬失败
    first_ready_nan = [100.0] * 60
    first_ready_nan[59] = float("nan")
    with pytest.raises(ValueError, match="NaN"):
        _risk(first_ready_nan, _default_config())


def test_market_close_nan_before_warmup_in_short_frame_is_insufficient():
    closes = [100.0] * 30
    closes[10] = float("nan")
    frame = _risk(closes, _default_config())  # 未过预热 → 不抛错
    assert (frame["raw_level"] == "insufficient").all()
    assert not frame["recovery_ok"].any()
    assert _is_nan(frame["ret_1d"].iloc[10])
    assert _is_nan(frame["ret_1d"].iloc[11])
    assert frame["ret_1d"].iloc[12] == 0.0
    assert _is_nan(frame["ma"].iloc[29])  # 20 行窗口仍含 NaN
    assert _is_nan(frame["vol_20d_ann"].iloc[29])


def test_nan_inside_warmup_that_poisons_post_warmup_metrics_raises():
    # 第 11 行（index 10）的 NaN 落在第 60 行 60 日回撤窗口内：
    # 过了预热仍无法得到完整指标 → 硬失败，而不是悄悄继续 insufficient。
    closes = [100.0] * 70
    closes[10] = float("nan")
    with pytest.raises(ValueError) as excinfo:
        _risk(closes, _default_config())
    text = str(excinfo.value)
    assert "NaN" in text
    assert "drawdown_60d" in text
    dates = pd.bdate_range(DAY0, periods=70)
    assert f"{dates[59]:%Y-%m-%d}" in text


def test_nan_breadth_counts_before_warmup_are_insufficient():
    downs = [5] * 20
    downs[5] = float("nan")
    frame = _risk([100.0] * 20, _default_config(), limit_down_count=downs)
    assert (frame["raw_level"] == "insufficient").all()
    assert _is_nan(frame["limit_down_ratio"].iloc[5])
    assert frame["limit_down_ratio"].iloc[6] == pytest.approx(5 / 5000)


def test_nan_breadth_counts_in_early_row_do_not_poison_later_rows():
    # 广度计数只影响当日比率（不像 close 会影响 60 日窗口）：预热期 NaN
    # 只让当日为 insufficient/NaN，后面行照常可用。
    up = [2000] * 70
    up[0] = float("nan")
    down = [5] * 70
    down[0] = float("nan")
    frame = _risk(
        [100.0] * 70, _default_config(), up_count=up, limit_down_count=down
    )
    assert (frame["raw_level"].iloc[:59] == "insufficient").all()
    assert frame["raw_level"].iloc[59] == "normal"
    assert _is_nan(frame["up_ratio"].iloc[0])
    assert _is_nan(frame["limit_down_ratio"].iloc[0])
    assert frame["up_ratio"].iloc[59] == pytest.approx(2000 / 5000)
    assert frame["limit_down_ratio"].iloc[59] == pytest.approx(5 / 5000)


@pytest.mark.parametrize("column", ["up_count", "limit_down_count"])
def test_nan_breadth_counts_after_warmup_raise(column: str):
    dates = pd.bdate_range(DAY0, periods=70)
    values = [2000 if column == "up_count" else 5] * 70
    values[65] = float("nan")
    index, breadth = _frames([100.0] * 70, dates=dates, **{column: values})
    with pytest.raises(ValueError) as excinfo:
        compute_risk_frame(index, breadth, _default_config())
    text = str(excinfo.value)
    assert "NaN" in text
    assert column in text
    assert f"{dates[65]:%Y-%m-%d}" in text


@pytest.mark.parametrize(
    "bad_total",
    [float("nan"), 0, -1, 0.0, 100.5, float("inf"), "5000", True],
)
def test_invalid_breadth_total_always_raises_even_during_warmup(bad_total: Any):
    totals = [5000] * 10
    totals[0] = bad_total
    index, breadth = _frames([100.0] * 10, total=totals)
    with pytest.raises(ValueError, match="total"):
        compute_risk_frame(index, breadth, _default_config())


@pytest.mark.parametrize(
    ("column", "bad_value"),
    [
        ("up_count", -1),
        ("up_count", 1.5),
        ("up_count", float("inf")),
        ("up_count", True),
        ("limit_down_count", -1),
        ("limit_down_count", 2.5),
        ("limit_down_count", float("inf")),
    ],
)
def test_invalid_breadth_counts_raise(column: str, bad_value: Any):
    values = [2000 if column == "up_count" else 5] * 10
    values[3] = bad_value
    index, breadth = _frames([100.0] * 10, **{column: values})
    with pytest.raises(ValueError, match=column):
        compute_risk_frame(index, breadth, _default_config())


@pytest.mark.parametrize("bad_close", [0.0, -5.0, float("inf"), "100"])
def test_invalid_market_close_raises(bad_close: Any):
    closes = [100.0] * 10
    closes[4] = bad_close
    with pytest.raises(ValueError, match="market_close"):
        _risk(closes, _default_config())


def test_boolean_market_close_column_is_rejected():
    index, breadth = _frames([100.0] * 10)
    index["market_close"] = [True] * 10
    with pytest.raises(ValueError, match="market_close"):
        compute_risk_frame(index, breadth, _default_config())


def test_compute_risk_frame_is_deterministic_and_does_not_mutate_inputs():
    index, breadth = _frames(
        [100.0] * 59 + [101.0],
        up_count=[2000] * 59 + [2500],
        limit_down_count=[5] * 59 + [10],
    )
    index_before = index.copy(deep=True)
    breadth_before = breadth.copy(deep=True)
    cfg = _default_config()
    first = compute_risk_frame(index, breadth, cfg)
    second = compute_risk_frame(index, breadth, cfg)
    pd.testing.assert_frame_equal(first, second, check_exact=True)
    pd.testing.assert_frame_equal(index, index_before, check_exact=True)
    pd.testing.assert_frame_equal(breadth, breadth_before, check_exact=True)
    # 返回新帧：改动结果不影响后续调用
    first.loc[0, "raw_level"] = "clear"
    third = compute_risk_frame(index, breadth, cfg)
    pd.testing.assert_frame_equal(third, second, check_exact=True)


def test_future_rows_do_not_change_past_indicators_or_levels():
    prefix = [100.0] * 59 + [101.0, 100.2, 100.4]  # 62 行，全部正常
    suffix_a = [80.0, 130.0, 60.0, 140.0, 70.0, 150.0, 65.0, 120.0]
    suffix_b = [300.0, 40.0, 350.0, 30.0, 400.0, 20.0, 500.0, 10.0]
    assert len(suffix_a) == len(suffix_b) == 8

    prefix_index, prefix_breadth = _frames(prefix)
    full_index_a, full_breadth_a = _frames(
        prefix + suffix_a,
        up_count=[2000] * 62 + [100, 4000, 50, 4500, 10, 4900, 0, 5000],
        limit_down_count=[5] * 62 + [0, 800, 0, 900, 0, 1000, 0, 1000],
        total=[5000] * 70,
    )
    full_index_b, full_breadth_b = _frames(
        prefix + suffix_b,
        up_count=[2000] * 62 + [4500, 100, 4800, 0, 4900, 10, 5000, 0],
        limit_down_count=[5] * 62 + [900, 0, 950, 0, 980, 0, 1000, 0],
        total=[5000] * 70,
    )

    base = compute_risk_frame(prefix_index, prefix_breadth, _default_config())
    full_a = compute_risk_frame(full_index_a, full_breadth_a, _default_config())
    full_b = compute_risk_frame(full_index_b, full_breadth_b, _default_config())
    n = len(prefix)
    pd.testing.assert_frame_equal(
        full_a.iloc[:n].reset_index(drop=True), base, check_exact=True
    )
    pd.testing.assert_frame_equal(
        full_b.iloc[:n].reset_index(drop=True), base, check_exact=True
    )

    # 截断到 t（含未来行被改掉）不改变 t 及之前的指标、raw_level、recovery_ok
    assert full_a["ret_1d"].iloc[n] != full_b["ret_1d"].iloc[n]
    assert full_a["raw_level"].iloc[n - 1] == base["raw_level"].iloc[-1]
    assert full_a["recovery_ok"].iloc[n - 1] == base["recovery_ok"].iloc[-1]

    # 状态机序列同样不受未来行影响
    assert _state_series(full_a.iloc[:n]) == _state_series(base)
    assert _state_series(full_b.iloc[:n]) == _state_series(base)


# ------------------------------------------------------------------ 状态机


@pytest.mark.parametrize(
    ("prev_level", "prev_calm", "raw", "recovery_ok", "recovery_days", "expected"),
    [
        # 初始 / normal / insufficient：按 raw 直接落位，calm 归零
        (None, 0, "normal", False, 5, ("normal", 0)),
        (None, 0, "insufficient", False, 5, ("insufficient", 0)),
        (None, 0, "reduce", False, 5, ("reduce", 0)),
        (None, 0, "clear", True, 5, ("clear", 0)),
        ("normal", 0, "normal", False, 5, ("normal", 0)),
        ("normal", 4, "normal", True, 5, ("normal", 0)),
        ("normal", 0, "insufficient", False, 5, ("insufficient", 0)),
        ("normal", 0, "reduce", False, 5, ("reduce", 0)),
        ("normal", 0, "clear", False, 5, ("clear", 0)),
        ("insufficient", 0, "normal", False, 5, ("normal", 0)),
        ("insufficient", 3, "normal", True, 5, ("normal", 0)),
        ("insufficient", 0, "reduce", False, 5, ("reduce", 0)),
        ("insufficient", 0, "clear", False, 5, ("clear", 0)),
        ("insufficient", 0, "insufficient", False, 5, ("insufficient", 0)),
        # reduce：clear 升级；否则只靠连续 recovery 恢复
        ("reduce", 0, "reduce", False, 5, ("reduce", 0)),
        ("reduce", 2, "reduce", True, 5, ("reduce", 0)),
        ("reduce", 2, "reduce", False, 5, ("reduce", 0)),
        ("reduce", 4, "clear", True, 5, ("clear", 0)),
        ("reduce", 0, "clear", False, 5, ("clear", 0)),
        ("reduce", 0, "normal", False, 5, ("reduce", 0)),
        ("reduce", 0, "normal", True, 5, ("reduce", 1)),
        ("reduce", 3, "normal", True, 5, ("reduce", 4)),
        ("reduce", 4, "normal", True, 5, ("normal", 0)),
        ("reduce", 4, "normal", False, 5, ("reduce", 0)),
        ("reduce", 0, "normal", True, 1, ("normal", 0)),
        ("reduce", 0, "normal", True, 3, ("reduce", 1)),
        ("reduce", 3, "normal", True, 3, ("normal", 0)),
        # clear：即使只剩 reduce 触发也不降级；recovery 必须连续满天数
        ("clear", 0, "clear", False, 5, ("clear", 0)),
        ("clear", 0, "clear", True, 5, ("clear", 0)),
        ("clear", 0, "reduce", False, 5, ("clear", 0)),
        ("clear", 3, "reduce", True, 5, ("clear", 0)),
        ("clear", 0, "normal", False, 5, ("clear", 0)),
        ("clear", 0, "normal", True, 5, ("clear", 1)),
        ("clear", 3, "normal", True, 5, ("clear", 4)),
        ("clear", 4, "normal", True, 5, ("normal", 0)),
        ("clear", 4, "normal", False, 5, ("clear", 0)),
        ("clear", 0, "normal", True, 1, ("normal", 0)),
        ("clear", 4, "normal", True, 2, ("normal", 0)),
        # 已在风险态时收到 raw=insufficient（正常流程不会出现）：
        # 不降级、不回 normal，保持风险态并清零 calm（“clear stays clear
        # unless recovery”）；raw 不是 normal，即使 recovery_ok=True 也不恢复。
        ("reduce", 2, "insufficient", True, 5, ("reduce", 0)),
        ("reduce", 2, "insufficient", False, 5, ("reduce", 0)),
        ("clear", 3, "insufficient", False, 5, ("clear", 0)),
        ("clear", 3, "insufficient", True, 5, ("clear", 0)),
        # 前态 normal/None/insufficient 时 raw=insufficient 就停在 insufficient
        ("normal", 2, "insufficient", False, 5, ("insufficient", 0)),
        ("insufficient", 2, "insufficient", False, 5, ("insufficient", 0)),
    ],
)
def test_advance_risk_state_transitions(
    prev_level: str | None,
    prev_calm: int,
    raw: str,
    recovery_ok: bool,
    recovery_days: int,
    expected: tuple[str, int],
):
    assert (
        advance_risk_state(prev_level, prev_calm, raw, recovery_ok, recovery_days)
        == expected
    )


def test_advance_risk_state_accepts_numpy_scalars():
    result = advance_risk_state(
        "reduce", np.int64(0), "normal", np.bool_(True), np.int64(5)
    )
    assert result == ("reduce", 1)
    assert isinstance(result[1], int)


def test_full_episode_reduce_then_clear_then_recovery():
    level: str | None = None
    calm = 0
    for _ in range(3):
        level, calm = advance_risk_state(level, calm, "insufficient", False, 5)
    assert (level, calm) == ("insufficient", 0)

    level, calm = advance_risk_state(level, calm, "reduce", False, 5)
    assert (level, calm) == ("reduce", 0)

    # 连续 4 天满足恢复条件，但第 5 天升级 clear → 计数清零
    for expected_calm in range(1, 5):
        level, calm = advance_risk_state(level, calm, "normal", True, 5)
        assert (level, calm) == ("reduce", expected_calm)
    assert calm == 4
    level, calm = advance_risk_state(level, calm, "clear", True, 5)
    assert (level, calm) == ("clear", 0)

    # clear 期间即使 raw 只剩 reduce 也不降级，且计数清零
    level, calm = advance_risk_state(level, calm, "reduce", False, 5)
    assert (level, calm) == ("clear", 0)

    # clear 后连续 4 天恢复，第 4 天被 reduce 打断 → 计数清零
    for expected_calm in range(1, 5):
        level, calm = advance_risk_state(level, calm, "normal", True, 5)
        assert (level, calm) == ("clear", expected_calm)
    level, calm = advance_risk_state(level, calm, "reduce", False, 5)
    assert (level, calm) == ("clear", 0)

    # 再连续 5 天（close > MA 且 raw normal）→ normal
    for expected_calm in range(1, 5):
        level, calm = advance_risk_state(level, calm, "normal", True, 5)
        assert (level, calm) == ("clear", expected_calm)
    level, calm = advance_risk_state(level, calm, "normal", True, 5)
    assert (level, calm) == ("normal", 0)

    # normal 下 calm 恒为 0
    assert advance_risk_state(level, calm, "normal", True, 5) == ("normal", 0)
    assert advance_risk_state(level, calm, "reduce", False, 5) == ("reduce", 0)


def test_recovery_counter_resets_on_any_false_day_for_reduce():
    level, calm = "reduce", 0
    script = [(True, "normal"), (True, "normal"), (False, "normal")]
    for ok, raw in script:
        level, calm = advance_risk_state(level, calm, raw, ok, 5)
    assert (level, calm) == ("reduce", 0)
    for expected_calm in (1, 2, 3):
        level, calm = advance_risk_state(level, calm, "normal", True, 5)
        assert (level, calm) == ("reduce", expected_calm)
    level, calm = advance_risk_state(level, calm, "normal", True, 5)
    assert (level, calm) == ("reduce", 4)
    level, calm = advance_risk_state(level, calm, "normal", True, 5)
    assert (level, calm) == ("normal", 0)


@pytest.mark.parametrize("bad_prev", ["bull", "NORMAL", "", " reduce", 1, 0, 1.0])
def test_advance_risk_state_rejects_invalid_prev_level(bad_prev: Any):
    with pytest.raises(ValueError, match="prev_level"):
        advance_risk_state(bad_prev, 0, "normal", False, 5)


@pytest.mark.parametrize("bad_raw", [None, "foo", "", "clear ", 1, ("normal",)])
def test_advance_risk_state_rejects_invalid_raw_level(bad_raw: Any):
    with pytest.raises(ValueError, match="raw_level"):
        advance_risk_state("normal", 0, bad_raw, False, 5)


@pytest.mark.parametrize("bad_calm", [-1, True, False, 1.0, "0", None])
def test_advance_risk_state_rejects_invalid_prev_calm_days(bad_calm: Any):
    with pytest.raises(ValueError, match="prev_calm_days"):
        advance_risk_state("reduce", bad_calm, "normal", True, 5)


@pytest.mark.parametrize("bad_days", [0, -1, True, 5.0, "5", None])
def test_advance_risk_state_rejects_invalid_recovery_days(bad_days: Any):
    with pytest.raises(ValueError, match="recovery_days"):
        advance_risk_state("reduce", 0, "normal", True, bad_days)


@pytest.mark.parametrize("bad_ok", [1, 0, "true", None, 1.0])
def test_advance_risk_state_rejects_invalid_recovery_ok(bad_ok: Any):
    with pytest.raises(ValueError, match="recovery_ok"):
        advance_risk_state("reduce", 0, "normal", bad_ok, 5)


# ------------------------------------------------------------------ reduce 目标


@pytest.mark.parametrize(
    ("shares", "fraction", "expected"),
    [
        (0, 0.5, 0),
        (1, 0.5, 0),
        (99, 0.5, 0),
        (100, 0.5, 0),
        (150, 0.5, 0),
        (200, 0.5, 100),
        (250, 0.5, 100),
        (300, 0.5, 100),
        (400, 0.5, 200),
        (500, 0.5, 200),
        (600, 0.5, 300),
        (1000, 0.5, 500),
        # 其他减仓比例（向下取整到整手）
        (300, 0.25, 200),
        (400, 0.25, 300),
        (500, 0.25, 300),
        (1000, 0.25, 700),
        (1000, 0.75, 200),
        (300, 0.75, 0),
        (400, 0.75, 100),
        # 0.8/0.9 在二进制浮点下易把整数倍算小；改用十进制/有理数精确取整
        (1000, 0.8, 200),
        (1000, 0.9, 100),
        (1000, 0.1, 900),
        (10000, 0.99, 100),
        (1000, 0.99, 0),
        (200, 0.99, 0),
    ],
)
def test_risk_reduce_target_floors_to_whole_lots(
    shares: int, fraction: float, expected: int
):
    result = risk_reduce_target(shares, fraction)
    assert result == expected
    assert isinstance(result, int)
    assert result % 100 == 0
    assert 0 <= result <= shares
    assert result <= shares * (1 - fraction) + 1e-12


def test_risk_reduce_target_design_examples_fixed_once_only_by_formula():
    assert risk_reduce_target(100, 0.5) == 0
    assert risk_reduce_target(300, 0.5) == 100
    assert risk_reduce_target(500, 0.5) == 200
    assert risk_reduce_target(800, 0.5) == 400


@pytest.mark.parametrize(
    "bad_shares", [-1, -100, True, False, 100.0, 300.0, "300", None, 1.5]
)
def test_risk_reduce_target_rejects_invalid_shares(bad_shares: Any):
    with pytest.raises(ValueError, match="shares"):
        risk_reduce_target(bad_shares, 0.5)


@pytest.mark.parametrize(
    "bad_fraction",
    [0.0, 1.0, -0.1, 1.1, True, "0.5", None, float("nan"), float("inf")],
)
def test_risk_reduce_target_rejects_invalid_reduce_fraction(bad_fraction: Any):
    with pytest.raises(ValueError, match="reduce_fraction"):
        risk_reduce_target(300, bad_fraction)


def test_risk_reduce_target_accepts_numpy_integers():
    assert risk_reduce_target(np.int64(500), np.float64(0.5)) == 200
