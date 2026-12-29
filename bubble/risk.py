"""风控内核：指标 + 原始触发 + 带回滞回的四态状态机（纯函数；仅配置读取有 IO）。

口径见 ``docs/superpowers/specs/2026-12-21-bubble-阶段3-风控与仓位管理-design.md``
§9.2–§9.4 与 §14.12。本模块只依赖 pandas/numpy，不导入 ``paper`` / ``permanent``，
也不读行情或账本文件；唯一 IO 是 :func:`load_risk_config` 读取 JSON 配置。

概念借鉴（均为独立实现，未复制源码，详见
``docs/superpowers/plans/phase3-briefs/github-research-risk.md`` §3–§4）：

- ``pst-group/pysystemtrade`` 的 ``systems/risk_overlay.py``：多个风险度量各算约束后
  “取最保守”的 overlay 思路 → 对应本模块 ``clear > reduce > normal`` 的优先级；
- ``freqtrade/freqtrade`` 的 ``freqtrade/plugins/protections/max_drawdown_protection.py``：
  锁定/冷却与“只禁止新开仓、不强制已有退出”的保护语义 → 对应 ``insufficient``
  只禁买、以及连续 ``recovery_days`` 日才恢复的滞回；
- ``ranaroussi/quantstats`` 的 ``quantstats/stats.py``：回撤/波动指标的命名与口径参照。

``pysystemtrade`` 与 ``freqtrade`` 为 GPL-3.0、``quantstats`` 为 Apache-2.0；本模块
没有复制任何 GPL/受限代码，公式与状态迁移均按设计文档自写。

口径摘要
--------
- 指标全部只用 ≤ 当日（t）的行：``ret_1d`` / ``ret_5d`` / 60 日回撤 / MA / 20 日
  年化样本波动 / 涨跌停占比 / 上涨占比。收益与回撤用数学等价的差值形式
  ``(x_t - x_base) / x_base``，避免 ``90/100 - 1 = -0.099999...`` 这类浮点误差
  在 ``<= -0.10`` 边界上漏触发。
- 预热：前 ``max(warmup_days, 60, 21, 6, ma_window)`` 行一律 ``insufficient``；
  之后任何所需指标为 NaN/非有限值 → ``ValueError``（缺失/非法数据硬失败）。
  预热期内若指标窗口未成形（NaN）不报错，只是 ``insufficient``。
- 原始触发（阈值比较均为闭区间）：reduce 看 ``<=`` / ``>=``，clear 同理；
  clear 优先；``trigger_reasons`` 只列决定 ``raw_level`` 那一档命中的指标名
  （固定顺序：ret_1d, ret_5d, drawdown_60d, limit_down_count, limit_down_ratio,
  vol_20d_ann）；normal / insufficient 为空元组。
- ``recovery_ok = raw_level == "normal" and market_close > ma``（严格大于）。
- 状态机：normal/None/insufficient 直接落位到 raw；reduce 遇 clear 升级；
  reduce/clear 只有连续 ``recovery_days`` 天 ``recovery_ok`` 才回 normal；clear
  即使只剩 reduce 触发也不降级；calm 计数任何一天不满足即清零。
"""

from __future__ import annotations

import json
import math
import warnings
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

__all__ = [
    "DEFAULT_RISK_CONFIG_PATH",
    "PROJECT_ROOT",
    "RISK_CONFIG_KEYS",
    "RISK_FRAME_COLUMNS",
    "RISK_LEVELS",
    "RISK_THRESHOLD_KEYS",
    "RiskConfig",
    "RiskThresholds",
    "advance_risk_state",
    "compute_risk_frame",
    "load_risk_config",
    "risk_config_from_dict",
    "risk_config_to_dict",
    "risk_reduce_target",
]

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RISK_CONFIG_PATH = PROJECT_ROOT / "config" / "risk_rules.json"

RISK_LEVELS: tuple[str, ...] = ("normal", "insufficient", "reduce", "clear")

RISK_THRESHOLD_KEYS: tuple[str, ...] = (
    "ret_1d_max",
    "ret_5d_max",
    "drawdown_60d_max",
    "limit_down_count_min",
    "limit_down_ratio_min",
    "vol_20d_ann_min",
)

RISK_CONFIG_KEYS: tuple[str, ...] = (
    "reduce",
    "clear",
    "ma_window",
    "warmup_days",
    "recovery_days",
    "reduce_fraction",
    "index_code",
)

RISK_FRAME_COLUMNS: tuple[str, ...] = (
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

# 指标窗口（设计 §9.2 固定口径；与配置里可调的 warmup/ma_window 取最大值）
_DRAWDOWN_WINDOW = 60
_VOL_WINDOW = 20
_RET_5D_LAG = 5
_TRADING_DAYS_PER_YEAR = 252

_INDEX_COLUMNS: tuple[str, ...] = ("date", "market_close")
_BREADTH_COLUMNS: tuple[str, ...] = (
    "date",
    "up_count",
    "limit_down_count",
    "total",
)
_METRIC_COLUMNS: tuple[str, ...] = (
    "ret_1d",
    "ret_5d",
    "drawdown_60d",
    "ma",
    "vol_20d_ann",
    "up_ratio",
    "limit_down_ratio",
)


# ------------------------------------------------------------- 配置校验


def _require_int(value: Any, name: str, *, minimum: int) -> int:
    """校验配置值为 ``int``（拒绝 bool/浮点/字符串）且 ``>= minimum``。"""
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        raise ValueError(
            f"风控配置 {name} 必须是整数（不接受 bool/浮点/字符串），"
            f"收到 {value!r}（类型 {type(value).__name__}）"
        )
    number = int(value)
    if number < minimum:
        raise ValueError(f"风控配置 {name} 必须 >= {minimum}，收到 {value!r}")
    return number


def _finite_number(
    value: Any,
    name: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    """校验配置值为有限数值（拒绝 bool/字符串/NaN/inf）并规范化为 ``float``。"""
    if isinstance(value, bool) or not isinstance(
        value, (int, float, np.integer, np.floating)
    ):
        raise ValueError(
            f"风控配置 {name} 必须是数值（不接受 bool/字符串），"
            f"收到 {value!r}（类型 {type(value).__name__}）"
        )
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"风控配置 {name} 必须是有限数值，收到 {value!r}")
    if minimum is not None and number < minimum:
        raise ValueError(f"风控配置 {name} 必须 >= {minimum}，收到 {value!r}")
    if maximum is not None and number > maximum:
        raise ValueError(f"风控配置 {name} 必须 <= {maximum}，收到 {value!r}")
    return number


def _threshold_field(key: str, value: Any, *, prefix: str = "") -> Any:
    """校验单个阈值字段并规范化；``prefix`` 让错误信息带 ``reduce.``/``clear.`` 路径。"""
    name = f"{prefix}{key}"
    if key in ("ret_1d_max", "ret_5d_max", "drawdown_60d_max"):
        # 收益/回撤阈值是 <= 0 的负值；-1 为理论下限（价格恒正，实际跌不到 -100%）
        return _finite_number(value, name, minimum=-1.0, maximum=0.0)
    if key == "limit_down_count_min":
        return _require_int(value, name, minimum=0)
    if key == "limit_down_ratio_min":
        return _finite_number(value, name, minimum=0.0, maximum=1.0)
    if key == "vol_20d_ann_min":
        return _finite_number(value, name, minimum=0.0)
    raise AssertionError(f"未知阈值字段：{key!r}")


def _validate_reduce_fraction(value: Any) -> float:
    """``reduce_fraction`` 必须在 (0, 1) 内（0=不减、1=清仓，都不是 reduce 语义）。"""
    fraction = _finite_number(value, "reduce_fraction")
    if not (0.0 < fraction < 1.0):
        raise ValueError(
            f"风控配置 reduce_fraction 必须在 (0, 1) 内，收到 {value!r}"
        )
    return fraction


def _validate_index_code(value: Any) -> str:
    """``index_code`` 只作配置元数据/审计标识，必须是非空字符串。"""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"风控配置 index_code 必须是非空字符串，收到 {value!r}")
    return value.strip()


@dataclass(frozen=True)
class RiskThresholds:
    """一档（reduce 或 clear）的六个触发阈值；字段名与指标名一一对应。

    比较方向固定：``ret_1d_max`` / ``ret_5d_max`` / ``drawdown_60d_max`` 用
    ``指标 <= 阈值``；``limit_down_count_min`` / ``limit_down_ratio_min`` /
    ``vol_20d_ann_min`` 用 ``指标 >= 阈值``。

    取值范围：收益/回撤阈值在 ``[-1, 0]``；涨跌停家数阈值是非负 ``int``；
    涨跌停占比阈值在 ``[0, 1]``；年化波动阈值 ``>= 0``。直接构造时即校验并
    把数值字段规范化为 ``float``。
    """

    ret_1d_max: float
    ret_5d_max: float
    drawdown_60d_max: float
    limit_down_count_min: int
    limit_down_ratio_min: float
    vol_20d_ann_min: float

    def __post_init__(self) -> None:
        for key in RISK_THRESHOLD_KEYS:
            object.__setattr__(
                self, key, _threshold_field(key, getattr(self, key))
            )


@dataclass(frozen=True)
class RiskConfig:
    """不可变的风控规则配置（``config/risk_rules.json`` 的内存形态）。

    默认值与设计 §9.3 的候选阈值一致，均落在 ``config/risk_rules.json`` 中；
    ``RiskConfig`` 本身不读文件，显式加载用 :func:`load_risk_config`。
    """

    reduce: RiskThresholds
    clear: RiskThresholds
    ma_window: int = 20
    warmup_days: int = 60
    recovery_days: int = 5
    reduce_fraction: float = 0.5
    index_code: str = "sh000001"

    def __post_init__(self) -> None:
        if not isinstance(self.reduce, RiskThresholds):
            raise ValueError(
                "风控配置 reduce 必须是 RiskThresholds 实例，"
                f"收到 {type(self.reduce).__name__}"
            )
        if not isinstance(self.clear, RiskThresholds):
            raise ValueError(
                "风控配置 clear 必须是 RiskThresholds 实例，"
                f"收到 {type(self.clear).__name__}"
            )
        object.__setattr__(
            self, "ma_window", _require_int(self.ma_window, "ma_window", minimum=1)
        )
        object.__setattr__(
            self,
            "warmup_days",
            _require_int(self.warmup_days, "warmup_days", minimum=1),
        )
        object.__setattr__(
            self,
            "recovery_days",
            _require_int(self.recovery_days, "recovery_days", minimum=1),
        )
        object.__setattr__(
            self, "reduce_fraction", _validate_reduce_fraction(self.reduce_fraction)
        )
        object.__setattr__(self, "index_code", _validate_index_code(self.index_code))


def _require_exact_keys(
    data: Mapping[str, Any], keys: tuple[str, ...], *, label: str = ""
) -> None:
    """拒绝未知键与缺键；``label`` 用于嵌套对象（如 ``reduce``）的错误定位。"""
    where = f"风控配置 {label}" if label else "风控配置"
    extra = [key for key in data if key not in keys]
    if extra:
        raise ValueError(
            f"{where}含未知键：{[repr(key) for key in extra]}；只允许 {list(keys)}"
        )
    missing = [key for key in keys if key not in data]
    if missing:
        raise ValueError(f"{where}缺少键：{missing}；需要 {list(keys)}")


def _thresholds_from_mapping(data: Any, label: str) -> RiskThresholds:
    if not isinstance(data, Mapping):
        raise ValueError(
            f"风控配置 {label} 必须是 JSON 对象（Mapping），"
            f"收到 {type(data).__name__}"
        )
    _require_exact_keys(data, RISK_THRESHOLD_KEYS, label=label)
    values = {
        key: _threshold_field(key, data[key], prefix=f"{label}.")
        for key in RISK_THRESHOLD_KEYS
    }
    return RiskThresholds(**values)


def risk_config_from_dict(data: Mapping[str, Any]) -> RiskConfig:
    """从 JSON 形态的映射构造并严格校验 :class:`RiskConfig`。

    顶层必须恰含 :data:`RISK_CONFIG_KEYS` 七个键；``reduce`` / ``clear`` 必须
    恰含 :data:`RISK_THRESHOLD_KEYS` 六个键。未知键/缺键/类型错/越界 →
    ``ValueError``（嵌套阈值错误点名为 ``reduce.ret_1d_max`` 这类完整路径）。
    不修改入参；可安全接收 ``book.json`` 里的配置快照。
    """
    if not isinstance(data, Mapping):
        raise ValueError(
            f"风控配置必须是 JSON 对象（Mapping），收到 {type(data).__name__}"
        )
    _require_exact_keys(data, RISK_CONFIG_KEYS)
    reduce = _thresholds_from_mapping(data["reduce"], "reduce")
    clear = _thresholds_from_mapping(data["clear"], "clear")
    return RiskConfig(
        reduce=reduce,
        clear=clear,
        ma_window=_require_int(data["ma_window"], "ma_window", minimum=1),
        warmup_days=_require_int(data["warmup_days"], "warmup_days", minimum=1),
        recovery_days=_require_int(data["recovery_days"], "recovery_days", minimum=1),
        reduce_fraction=_validate_reduce_fraction(data["reduce_fraction"]),
        index_code=_validate_index_code(data["index_code"]),
    )


def risk_config_to_dict(config: RiskConfig) -> dict[str, Any]:
    """把 :class:`RiskConfig` 转回可 JSON 序列化的字典（新的独立对象）。

    键顺序与 ``config/risk_rules.json`` 一致；可经
    :func:`risk_config_from_dict` 无损往返（用于账本保存阈值快照）。
    """
    if not isinstance(config, RiskConfig):
        raise ValueError(
            f"config 必须是 RiskConfig，收到 {type(config).__name__}"
        )

    def _thresholds_to_dict(thresholds: RiskThresholds) -> dict[str, Any]:
        return {key: getattr(thresholds, key) for key in RISK_THRESHOLD_KEYS}

    return {
        "reduce": _thresholds_to_dict(config.reduce),
        "clear": _thresholds_to_dict(config.clear),
        "ma_window": config.ma_window,
        "warmup_days": config.warmup_days,
        "recovery_days": config.recovery_days,
        "reduce_fraction": config.reduce_fraction,
        "index_code": config.index_code,
    }


def load_risk_config(path: str | Path | None = None) -> RiskConfig:
    """读取并校验风控规则 JSON（默认 ``DEFAULT_RISK_CONFIG_PATH``）。

    文件不存在/不可读/非法 JSON/非对象/缺键/未知键/非法值 → ``ValueError``，
    错误信息点名文件路径；配置键错误另点名键或完整路径（如
    ``reduce.ret_1d_max``）。支持 UTF-8 BOM。
    """
    if path is not None and not isinstance(path, (str, Path)):
        raise ValueError(
            f"path 必须是 str、Path 或 None，收到 {type(path).__name__}"
        )
    source = Path(path) if path is not None else Path(DEFAULT_RISK_CONFIG_PATH)
    if not source.is_file():
        raise ValueError(f"风控规则配置文件不存在：{source}")
    try:
        text = source.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        # 非法 UTF-8 字节同样按“配置不可读/格式错误”处理，错误信息点名路径
        raise ValueError(f"风控规则配置文件无法读取：{source}：{exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"风控规则配置文件不是合法 JSON：{source}：{exc}"
        ) from exc
    try:
        return risk_config_from_dict(data)
    except ValueError as exc:
        raise ValueError(f"{exc}（文件：{source}）") from exc


# ------------------------------------------------------------- 输入校验


def _require_frame_columns(
    frame: Any, label: str, required: tuple[str, ...]
) -> None:
    if not isinstance(frame, pd.DataFrame):
        raise ValueError(
            f"{label} 必须是 pandas DataFrame，收到 {type(frame).__name__}"
        )
    missing = [col for col in required if col not in frame.columns]
    if missing:
        raise ValueError(f"{label} 缺少必需列：{missing}；需要 {list(required)}")
    if len(frame) == 0:
        raise ValueError(f"{label} 不能为空（至少需要 1 个交易日）")


def _parse_dates(frame: pd.DataFrame, label: str) -> pd.DatetimeIndex:
    """把 ``frame['date']`` 规范化为无时区的 ``datetime64[ns]``，校验唯一升序。"""
    raw = frame["date"]
    if pd.api.types.is_bool_dtype(raw.dtype) or pd.api.types.is_numeric_dtype(
        raw.dtype
    ):
        raise ValueError(
            f"{label} 的 date 列必须是日期或日期字符串（不接受数值/布尔，"
            f"避免 20240102 被当作纳秒时间戳），收到 dtype={raw.dtype}"
        )
    try:
        # 混合格式时 pandas 可能发 UserWarning 并回退 dateutil；结果仍由下面
        # 的 NaT/时区/重复校验把关，这里避免 -W error 下告警变成异常。
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            parsed = pd.to_datetime(raw, errors="raise")
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"{label} 的 date 列无法解析为日期：{exc}") from exc
    if isinstance(parsed.dtype, pd.DatetimeTZDtype):
        raise ValueError(
            f"{label} 的 date 列不能带时区（需本地交易日）：dtype={parsed.dtype}"
        )
    parsed = pd.Series(parsed).astype("datetime64[ns]").reset_index(drop=True)
    if bool(parsed.isna().any()):
        bad_pos = int(np.flatnonzero(parsed.isna().to_numpy())[0])
        raise ValueError(
            f"{label} 的 date 列存在缺失/NaT（第 {bad_pos} 行，"
            f"原值 {raw.iloc[bad_pos]!r}）"
        )
    duplicated = parsed.duplicated()
    if bool(duplicated.any()):
        dup_dates = [f"{d:%Y-%m-%d}" for d in parsed.loc[duplicated].tolist()]
        raise ValueError(f"{label} 的 date 存在重复日期：{dup_dates[:5]}")
    if len(parsed) > 1 and not bool(parsed.is_monotonic_increasing):
        values = parsed.to_numpy()
        bad_pos = int(np.flatnonzero(values[1:] < values[:-1])[0]) + 1
        raise ValueError(
            f"{label} 的 date 必须按升序排列（非单调）：第 {bad_pos} 行 "
            f"{parsed.iloc[bad_pos]:%Y-%m-%d} 早于前一行 "
            f"{parsed.iloc[bad_pos - 1]:%Y-%m-%d}"
        )
    return pd.DatetimeIndex(parsed)


def _to_float_array(series: pd.Series, *, label: str, column: str) -> np.ndarray:
    """校验列为数值 dtype（拒绝 bool/字符串）并转成 float64（NaN 保留）。"""
    if pd.api.types.is_bool_dtype(series.dtype):
        raise ValueError(f"{label} 的 {column} 列必须是数值，收到布尔列")
    if not pd.api.types.is_numeric_dtype(series.dtype):
        raise ValueError(
            f"{label} 的 {column} 列必须是数值 dtype，实际 dtype={series.dtype}"
        )
    try:
        return series.to_numpy(dtype="float64", na_value=np.nan)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"{label} 的 {column} 列无法转换为 float64：{exc}"
        ) from exc


def _validate_close(series: pd.Series, dates: pd.DatetimeIndex) -> np.ndarray:
    """``market_close``：有限且 > 0；NaN 留给预热/预热后硬失败逻辑处理。"""
    values = _to_float_array(series, label="index", column="market_close")
    inf_mask = np.isinf(values)
    if bool(inf_mask.any()):
        pos = int(np.flatnonzero(inf_mask)[0])
        raise ValueError(
            "index 的 market_close 列存在非有限数值（inf）："
            f"首个日期 {dates[pos]:%Y-%m-%d}"
        )
    non_positive = (~np.isnan(values)) & (values <= 0.0)
    if bool(non_positive.any()):
        pos = int(np.flatnonzero(non_positive)[0])
        raise ValueError(
            "index 的 market_close 列必须 > 0："
            f"首个日期 {dates[pos]:%Y-%m-%d}（值 {values[pos]!r}）"
        )
    return values


def _validate_count_column(
    series: pd.Series, dates: pd.DatetimeIndex, column: str
) -> np.ndarray:
    """广度计数（up_count / limit_down_count）：非负整数；NaN 仅预热期容忍。"""
    values = _to_float_array(series, label="breadth", column=column)
    present = ~np.isnan(values)
    inf_mask = np.isinf(values)
    if bool(inf_mask.any()):
        pos = int(np.flatnonzero(inf_mask)[0])
        raise ValueError(
            f"breadth 的 {column} 列存在非有限数值（inf）："
            f"首个日期 {dates[pos]:%Y-%m-%d}"
        )
    negative = present & (values < 0.0)
    if bool(negative.any()):
        pos = int(np.flatnonzero(negative)[0])
        raise ValueError(
            f"breadth 的 {column} 列必须 >= 0："
            f"首个日期 {dates[pos]:%Y-%m-%d}（值 {values[pos]!r}）"
        )
    non_integral = present & (values != np.floor(values))
    if bool(non_integral.any()):
        pos = int(np.flatnonzero(non_integral)[0])
        raise ValueError(
            f"breadth 的 {column} 列必须是整数计数："
            f"首个非整数日期 {dates[pos]:%Y-%m-%d}（值 {values[pos]!r}）"
        )
    return values


def _validate_total(series: pd.Series, dates: pd.DatetimeIndex) -> np.ndarray:
    """``total``：必须提供且始终为正整数；缺失/NaN/非正/非整数一律硬失败。"""
    values = _to_float_array(series, label="breadth", column="total")
    nan_mask = np.isnan(values)
    if bool(nan_mask.any()):
        pos = int(np.flatnonzero(nan_mask)[0])
        raise ValueError(
            "breadth 的 total 列存在缺失值（NaN）："
            f"首个日期 {dates[pos]:%Y-%m-%d}（total 必须提供且为正整数）"
        )
    inf_mask = np.isinf(values)
    if bool(inf_mask.any()):
        pos = int(np.flatnonzero(inf_mask)[0])
        raise ValueError(
            "breadth 的 total 列存在非有限数值（inf）："
            f"首个日期 {dates[pos]:%Y-%m-%d}"
        )
    non_positive = values <= 0.0
    if bool(non_positive.any()):
        pos = int(np.flatnonzero(non_positive)[0])
        raise ValueError(
            "breadth 的 total 列必须 > 0："
            f"首个日期 {dates[pos]:%Y-%m-%d}（值 {values[pos]!r}）"
        )
    non_integral = values != np.floor(values)
    if bool(non_integral.any()):
        pos = int(np.flatnonzero(non_integral)[0])
        raise ValueError(
            "breadth 的 total 列必须是整数计数："
            f"首个非整数日期 {dates[pos]:%Y-%m-%d}（值 {values[pos]!r}）"
        )
    return values


# ------------------------------------------------------------- 指标与原始触发


def _align_breadth(
    index_dates: pd.DatetimeIndex, breadth_dates: pd.DatetimeIndex
) -> np.ndarray:
    """为每个指数交易日在 breadth 中找出对应行号；缺行点名首个缺失日期。"""
    lookup = {day: pos for pos, day in enumerate(breadth_dates.tolist())}
    aligned = np.empty(len(index_dates), dtype=np.int64)
    for pos, day in enumerate(index_dates.tolist()):
        try:
            src = lookup[day]
        except KeyError:
            raise ValueError(
                "breadth 缺少 index 交易日的数据："
                f"首个缺失日期 {day:%Y-%m-%d}（breadth 必须覆盖 index 每个交易日）"
            ) from None
        aligned[pos] = src
    return aligned


def compute_risk_frame(
    index: pd.DataFrame,
    breadth: pd.DataFrame,
    config: RiskConfig,
) -> pd.DataFrame:
    """逐日计算风控指标、原始触发与恢复条件，返回 ``index`` 每个交易日一行。

    参数
    ----
    index:
        指数日线，至少含 ``date, market_close``；日期唯一升序；``market_close``
        须为 > 0 的有限数值（预热期内可缺失为 NaN，预热完成后 NaN → ValueError）。
    breadth:
        广度帧，至少含 ``date, up_count, limit_down_count, total``；日期唯一
        升序；必须覆盖 ``index`` 的每个交易日（多出的日期忽略，但所用列仍校验）。
        ``total`` 缺失/NaN/非正/非整数一律 ValueError；``up_count`` /
        ``limit_down_count`` 为非负整数，NaN 仅预热期内容忍。缺失的 breadth 行
        永远硬失败（结构缺失不静默）。
    config:
        :class:`RiskConfig`（见 :func:`load_risk_config`）。

    返回列（顺序固定）::

        date, market_close, ret_1d, ret_5d, drawdown_60d, ma, vol_20d_ann,
        up_ratio, limit_down_ratio, raw_level, recovery_ok, trigger_reasons

    指标窗口未成形时为 NaN；行数不足
    ``max(warmup_days, 60, 21, 6, ma_window)`` 时 ``raw_level="insufficient"``、
    ``recovery_ok=False``、``trigger_reasons=()``。达到该行数后，若任一所需指标
    仍为 NaN/非有限（数据缺口）→ ``ValueError``。此后按阈值判定 ``clear`` /
    ``reduce`` / ``normal``（clear 优先；只输出决定该档的命中指标名），
    ``recovery_ok = raw_level == "normal" and market_close > ma``。

    全部指标只用 ≤ 当日行；对输入帧截断到 t 或改动 t 之后的行不影响 t 及之前
    的任何输出。函数无 IO、不修改入参。
    """
    if not isinstance(config, RiskConfig):
        raise ValueError(
            f"config 必须是 RiskConfig，收到 {type(config).__name__}"
        )
    _require_frame_columns(index, "index", _INDEX_COLUMNS)
    _require_frame_columns(breadth, "breadth", _BREADTH_COLUMNS)

    index_dates = _parse_dates(index, "index")
    breadth_dates = _parse_dates(breadth, "breadth")

    # 先校验覆盖关系（结构缺失 → 硬失败），再校验数值，最后算指标。
    aligned = _align_breadth(index_dates, breadth_dates)
    close = _validate_close(index["market_close"], index_dates)
    all_up = _validate_count_column(breadth["up_count"], breadth_dates, "up_count")
    all_down = _validate_count_column(
        breadth["limit_down_count"], breadth_dates, "limit_down_count"
    )
    all_total = _validate_total(breadth["total"], breadth_dates)

    up_count = all_up[aligned]
    limit_down_count = all_down[aligned]
    total = all_total[aligned]

    n_rows = len(index_dates)
    close_series = pd.Series(close, dtype="float64")

    # 收益与回撤用 (x_t - x_base) / x_base：与设计公式数学等价，但能让
    # 100 -> 90 恰为 -0.10、100 -> 95 恰为 -0.05，闭区间边界不被浮点误差漏掉。
    prev_1 = close_series.shift(1)
    prev_5 = close_series.shift(_RET_5D_LAG)
    ret_1d = ((close_series - prev_1) / prev_1).to_numpy(dtype="float64")
    ret_5d = ((close_series - prev_5) / prev_5).to_numpy(dtype="float64")

    rolling_max = close_series.rolling(
        window=_DRAWDOWN_WINDOW, min_periods=_DRAWDOWN_WINDOW
    ).max()
    drawdown_60d = (
        (close_series - rolling_max) / rolling_max
    ).to_numpy(dtype="float64")

    ma = close_series.rolling(
        window=config.ma_window, min_periods=config.ma_window
    ).mean().to_numpy(dtype="float64")

    # 20 个 ret_1d 观测的样本标准差（ddof=1）× sqrt(252)
    vol_20d_ann = (
        pd.Series(ret_1d, dtype="float64")
        .rolling(window=_VOL_WINDOW, min_periods=_VOL_WINDOW)
        .std(ddof=1)
        * math.sqrt(_TRADING_DAYS_PER_YEAR)
    ).to_numpy(dtype="float64")

    up_ratio = up_count / total
    limit_down_ratio = limit_down_count / total

    metrics: dict[str, np.ndarray] = {
        "ret_1d": ret_1d,
        "ret_5d": ret_5d,
        "drawdown_60d": drawdown_60d,
        "ma": ma,
        "vol_20d_ann": vol_20d_ann,
        "up_ratio": up_ratio,
        "limit_down_ratio": limit_down_ratio,
    }

    # 预热：行数要同时满足 warmup_days 与所有固定/可调指标窗口
    min_rows = max(
        config.warmup_days,
        _DRAWDOWN_WINDOW,
        _VOL_WINDOW + 1,  # 20 个收益需要 21 个收盘
        _RET_5D_LAG + 1,  # 5 日收益需要 6 个收盘
        config.ma_window,
    )
    ready = (np.arange(n_rows) + 1) >= min_rows

    all_finite = np.ones(n_rows, dtype=bool)
    for values in metrics.values():
        all_finite &= np.isfinite(values)

    invalid_rows = np.flatnonzero(ready & ~all_finite)
    if invalid_rows.size:
        pos = int(invalid_rows[0])
        bad_names = [
            name
            for name in _METRIC_COLUMNS
            if not bool(np.isfinite(metrics[name][pos]))
        ]
        raise ValueError(
            "风控指标在预热完成后仍含 NaN/非有限值："
            f"index 日期 {index_dates[pos]:%Y-%m-%d}（指标 {', '.join(bad_names)}；"
            "请检查 index.market_close 及 breadth.up_count / limit_down_count / "
            f"total 是否缺失或无效；至少需要 {min_rows} 个交易日的完整数据）"
        )

    raw_level = np.full(n_rows, "insufficient", dtype=object)
    trigger_reasons: list[tuple[str, ...]] = [() for _ in range(n_rows)]
    recovery_ok = np.zeros(n_rows, dtype=bool)

    clear_cfg = config.clear
    reduce_cfg = config.reduce
    for pos in np.flatnonzero(ready):
        i = int(pos)
        # 固定顺序：ret_1d, ret_5d, drawdown_60d, limit_down_count,
        # limit_down_ratio, vol_20d_ann
        clear_hits: list[str] = []
        if ret_1d[i] <= clear_cfg.ret_1d_max:
            clear_hits.append("ret_1d")
        if ret_5d[i] <= clear_cfg.ret_5d_max:
            clear_hits.append("ret_5d")
        if drawdown_60d[i] <= clear_cfg.drawdown_60d_max:
            clear_hits.append("drawdown_60d")
        if limit_down_count[i] >= clear_cfg.limit_down_count_min:
            clear_hits.append("limit_down_count")
        if limit_down_ratio[i] >= clear_cfg.limit_down_ratio_min:
            clear_hits.append("limit_down_ratio")
        if vol_20d_ann[i] >= clear_cfg.vol_20d_ann_min:
            clear_hits.append("vol_20d_ann")
        if clear_hits:
            raw_level[i] = "clear"
            trigger_reasons[i] = tuple(clear_hits)
            continue

        reduce_hits: list[str] = []
        if ret_1d[i] <= reduce_cfg.ret_1d_max:
            reduce_hits.append("ret_1d")
        if ret_5d[i] <= reduce_cfg.ret_5d_max:
            reduce_hits.append("ret_5d")
        if drawdown_60d[i] <= reduce_cfg.drawdown_60d_max:
            reduce_hits.append("drawdown_60d")
        if limit_down_count[i] >= reduce_cfg.limit_down_count_min:
            reduce_hits.append("limit_down_count")
        if limit_down_ratio[i] >= reduce_cfg.limit_down_ratio_min:
            reduce_hits.append("limit_down_ratio")
        if vol_20d_ann[i] >= reduce_cfg.vol_20d_ann_min:
            reduce_hits.append("vol_20d_ann")
        if reduce_hits:
            raw_level[i] = "reduce"
            trigger_reasons[i] = tuple(reduce_hits)
            continue

        raw_level[i] = "normal"
        # 恢复条件：raw normal 且收盘严格站上 MA（等于不算）
        recovery_ok[i] = bool(close[i] > ma[i])

    return pd.DataFrame(
        {
            "date": pd.Series(index_dates, dtype="datetime64[ns]"),
            "market_close": pd.Series(close, dtype="float64"),
            "ret_1d": pd.Series(ret_1d, dtype="float64"),
            "ret_5d": pd.Series(ret_5d, dtype="float64"),
            "drawdown_60d": pd.Series(drawdown_60d, dtype="float64"),
            "ma": pd.Series(ma, dtype="float64"),
            "vol_20d_ann": pd.Series(vol_20d_ann, dtype="float64"),
            "up_ratio": pd.Series(up_ratio, dtype="float64"),
            "limit_down_ratio": pd.Series(limit_down_ratio, dtype="float64"),
            "raw_level": pd.Series(raw_level.tolist(), dtype="str"),
            "recovery_ok": pd.Series(recovery_ok, dtype="bool"),
            "trigger_reasons": pd.Series(trigger_reasons, dtype=object),
        },
        columns=list(RISK_FRAME_COLUMNS),
    )


# ------------------------------------------------------------- 状态机


def advance_risk_state(
    prev_level: str | None,
    prev_calm_days: int,
    raw_level: str,
    recovery_ok: bool,
    recovery_days: int,
) -> tuple[str, int]:
    """按设计 §9.4 推进一个收盘日的风控状态，返回 ``(level, calm_days)``。

    迁移规则（纯函数、确定性）：

    - 前态为 ``None`` / ``normal`` / ``insufficient``：直接采用 ``raw_level``，
      calm 归零（预热期 raw 为 ``insufficient`` 就停在 ``insufficient``；
      数据够了之后按 raw 进 normal/reduce/clear 重新判断）；
    - 前态 ``reduce``：raw ``clear`` → 升级 ``("clear", 0)``；仅当
      ``raw_level == "normal"`` 且 ``recovery_ok`` 时累计 calm，满
      ``recovery_days``（含当日）→ ``("normal", 0)``，未满则保持 reduce 并
      返回累计值；其余情况（raw 仍 reduce、``recovery_ok=False``、或 raw 为
      ``insufficient``）保持 ``reduce`` 且 calm 清零；
    - 前态 ``clear``：只有同样的连续恢复条件满 ``recovery_days`` 才回
      ``normal``；raw ``reduce`` / ``clear`` / ``insufficient`` 都不降级，
      且 calm 清零（“clear stays clear unless recovery”）。

    ``recovery_ok`` 由 :func:`compute_risk_frame` 按
    ``raw_level == "normal" and market_close > ma`` 计算；本函数仍要求
    ``raw_level == "normal"`` 才计恢复（防御矛盾入参：raw 仍是 reduce/clear
    时即使传入 ``recovery_ok=True`` 也不累计、不恢复）。

    说明：``compute_risk_frame`` 只在预热期（行数不足）产出
    ``raw_level="insufficient"``；`min_rows` 之后数据缺口一律 ``ValueError``。
    因此“已是 reduce/clear 又收到 raw=insufficient”只可能来自调用方的
    非正常截断/脏状态；此时保持风险态（不因数据缺口回到 normal 或停止已有
    风控目标），calm 清零、等待连续恢复条件满足。
    """
    if prev_level is not None and (
        not isinstance(prev_level, str) or prev_level not in RISK_LEVELS
    ):
        raise ValueError(
            f"prev_level 必须是 None 或 {RISK_LEVELS} 之一，收到 {prev_level!r}"
        )
    if not isinstance(raw_level, str) or raw_level not in RISK_LEVELS:
        raise ValueError(f"raw_level 必须是 {RISK_LEVELS} 之一，收到 {raw_level!r}")
    if (
        isinstance(prev_calm_days, bool)
        or not isinstance(prev_calm_days, (int, np.integer))
        or int(prev_calm_days) < 0
    ):
        raise ValueError(
            f"prev_calm_days 必须是 >= 0 的整数，收到 {prev_calm_days!r}（类型 "
            f"{type(prev_calm_days).__name__}）"
        )
    if (
        isinstance(recovery_days, bool)
        or not isinstance(recovery_days, (int, np.integer))
        or int(recovery_days) < 1
    ):
        raise ValueError(
            f"recovery_days 必须是 >= 1 的整数，收到 {recovery_days!r}（类型 "
            f"{type(recovery_days).__name__}）"
        )
    if not isinstance(recovery_ok, (bool, np.bool_)):
        raise ValueError(
            f"recovery_ok 必须是 bool，收到 {recovery_ok!r}（类型 "
            f"{type(recovery_ok).__name__}）"
        )

    prev = None if prev_level is None else str(prev_level)
    raw = str(raw_level)
    calm_in = int(prev_calm_days)
    required = int(recovery_days)
    recovering_today = bool(recovery_ok)

    if prev in (None, "normal", "insufficient"):
        return (raw, 0)

    if prev == "reduce" and raw == "clear":
        return ("clear", 0)

    if raw == "normal" and recovering_today:
        calm = calm_in + 1
        if calm >= required:
            return ("normal", 0)
        return (prev, calm)

    # 风险态延续：raw 仍触发（reduce/clear）、raw=insufficient、close<=MA、
    # 或 recovery_ok=False → 保持原风险态，计数清零；不降级、不静默回 normal。
    return (prev, 0)


# ------------------------------------------------------------- reduce 目标


def risk_reduce_target(shares: int, reduce_fraction: float) -> int:
    """reduce 状态下的目标持股：``floor(shares * (1 - fraction) / 100) * 100``。

    例（``reduce_fraction=0.5``）：100→0、300→100、500→200、800→400。
    目标为整手（100 股）倍数且不超过当前持股；非整手 ``shares`` 也按公式向下
    取整（不额外要求持股是 100 的倍数，账本正常只会传入整手数）。

    ``reduce_fraction`` 必须在 (0, 1) 内。取值后用十进制字面量转有理数精确
    计算，避免二进制浮点把 ``1000 * (1 - 0.9) = 99.999...`` 错算成 0 手。

    注意：本函数只按“当前股数”算一次；reduce 期间目标固定由调用方（账本）
    保存，不应每日重算。
    """
    if isinstance(shares, bool) or not isinstance(shares, (int, np.integer)):
        raise ValueError(
            f"shares 必须是 >= 0 的整数，收到 {shares!r}（类型 "
            f"{type(shares).__name__}）"
        )
    share_count = int(shares)
    if share_count < 0:
        raise ValueError(f"shares 必须 >= 0，收到 {shares!r}")

    if isinstance(reduce_fraction, bool) or not isinstance(
        reduce_fraction, (int, float, np.integer, np.floating)
    ):
        raise ValueError(
            "reduce_fraction 必须是 (0, 1) 内的数值，"
            f"收到 {reduce_fraction!r}（类型 {type(reduce_fraction).__name__}）"
        )
    fraction = float(reduce_fraction)
    if not math.isfinite(fraction) or not (0.0 < fraction < 1.0):
        raise ValueError(
            f"reduce_fraction 必须在 (0, 1) 内，收到 {reduce_fraction!r}"
        )

    # 精确有理数：fraction 取十进制字面量（如 0.9 -> 9/10），防止 1-0.9 的
    # 二进制误差在整手边界上少算一手。
    frac = Fraction(str(fraction))
    remaining_units = share_count * (frac.denominator - frac.numerator)
    lot_denominator = frac.denominator * 100
    lots = remaining_units // lot_denominator
    return int(lots * 100)
