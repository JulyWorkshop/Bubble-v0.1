"""场景状态机：顶层短线牛/震/熊/数据不足四态（阶段 2 Task 1）。

本模块只做**纯计算**：读指数收盘价与每日广度（上涨家数 / 跌停家数），
按尾盘绝技的开仓前提逐日判定场景；不抓取数据、不读写账本、不生成交易，
也不修改 ``signal.ALLOWED_COLUMNS``（场景规则不使用 ``total``）。

数值口径（用户 2026-12-21 已确认；B/C 均按 15:00 收盘口径）
------------------------------------------------------------
记 ``close = index.market_close``，``ma = close.rolling(W, min_periods=W).mean()``
（W = ``index_ma_window``，默认 5）：

- ``A = close > ma``（严格大于；MA 未成形时为 ``pd.NA``）；
- ``B = up_count >= breadth_up_threshold``（默认 1800）；
- ``C = limit_down_count < limit_down_threshold``（默认 15）；
- ``D = ~first_reclaim``（防假反转）：``first_reclaim[i]`` 当且仅当 ``A[i]``
  成立且此前连续 K 个交易日（K = ``false_reversal_lookback_days``，默认 5）
  每个交易日收盘价都**严格低于**当日 MA。即
  ``all(close[i-j] < ma[i-j] for j in 1..K)``。
  若 ``i < K + W - 1``（回看窗口内任一日 MA 未成形）→ ``D[i] = pd.NA``；
  否则 ``D[i] = not first_reclaim[i]``。

状态判定
--------
- 任一 ``A/B/C/D`` 为 ``pd.NA`` → ``"insufficient"``（预热/回看不足=数据不足）；
- ``A ∧ B ∧ C ∧ D`` → ``"bull"``（牛市）；
- ``A ∧ B ∧ ¬C`` → ``"oscillation"``（震荡市，只满足 A、B 两条）；
- 其余 → ``"bear"``（熊市）。

不设滞回：每日按当日 A/B/C/D 重新判定，不使用任何未来数据（滚动均线与
D 的回看均只依赖当日及之前行）。

输入校验（一律 ``ValueError`` 显式点名，不静默吞掉）
--------------------------------------------------
- ``index`` 需 ``date, market_close``；``breadth`` 需 ``date, up_count,
  limit_down_count``（``total`` 及额外列可多出、忽略）。
- 两帧均不得为空、缺必需列、``date`` 重复或非升序；``date`` 统一规范化为
  ``datetime64[ns]``（拒绝带时区/非法日期/缺失日期）。
- ``market_close`` 必须为有限数值（NaN/inf/非数值 → ``ValueError`` 点名日期）。
- ``up_count`` / ``limit_down_count`` 必须为数值、非空、有限且为整数值
  （NaN、非整数浮点、字符串、布尔 → ``ValueError`` 点名列与首个问题日期）。
- ``index`` 的每个交易日都必须在 ``breadth`` 有行，否则 ``ValueError`` 点名
  第一个缺失日期；``breadth`` 多出的日期忽略。

输出
----
与 ``index`` 同序的 ``DataFrame``，列固定为 ``date, A, B, C, D, state``：
``date`` 为 ``datetime64[ns]``；``A/B/C/D`` 为 pandas 可空 ``"boolean"``
dtype（预热/回看不足处为 ``pd.NA``）；``state`` 为 ``str`` dtype，取值限于
``SCENARIOS``。输入帧不被修改。

配置
----
``ScenarioConfig`` 为不可变 dataclass，构造时即校验：窗口/K 必须为 >= 1 的
``int``，阈值必须为 >= 0 的 ``int``（不接受 bool/浮点/字符串）。
``load_scenario_config`` 读取 UTF-8（可带 BOM）JSON 对象，必须恰含四个键；
文件缺失/非合法 JSON/缺键/未知键/非法值一律 ``ValueError`` 并点名路径或键。

版本记录
--------
- Task 1（2026-12-21）：初版——A/B/C/D 与四态判定、``load_scenario_config``、
  ``config/scenario_rules.json``。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

__all__ = [
    "DEFAULT_SCENARIO_CONFIG_PATH",
    "PROJECT_ROOT",
    "SCENARIO_CONFIG_KEYS",
    "SCENARIOS",
    "ScenarioConfig",
    "evaluate_scenario_frame",
    "load_scenario_config",
]

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SCENARIO_CONFIG_PATH = PROJECT_ROOT / "config" / "scenario_rules.json"

SCENARIOS: tuple[str, ...] = ("bull", "oscillation", "bear", "insufficient")

SCENARIO_CONFIG_KEYS: tuple[str, ...] = (
    "index_ma_window",
    "breadth_up_threshold",
    "limit_down_threshold",
    "false_reversal_lookback_days",
)

_INDEX_COLUMNS: tuple[str, ...] = ("date", "market_close")
_BREADTH_COLUMNS: tuple[str, ...] = ("date", "up_count", "limit_down_count")


# ------------------------------------------------------------- 配置


def _require_int(value: Any, name: str, *, minimum: int) -> int:
    """校验配置值为 ``int``（拒绝 bool/浮点/字符串）且 ``>= minimum``。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            f"场景配置 {name} 必须是整数（不接受 bool/浮点/字符串），"
            f"收到 {value!r}（类型 {type(value).__name__}）"
        )
    if value < minimum:
        raise ValueError(f"场景配置 {name} 必须 >= {minimum}，收到 {value!r}")
    return value


@dataclass(frozen=True)
class ScenarioConfig:
    """不可变的场景规则数值口径（默认值与 ``config/scenario_rules.json`` 一致）。"""

    index_ma_window: int = 5
    breadth_up_threshold: int = 1800
    limit_down_threshold: int = 15
    false_reversal_lookback_days: int = 5

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "index_ma_window",
            _require_int(self.index_ma_window, "index_ma_window", minimum=1),
        )
        object.__setattr__(
            self,
            "breadth_up_threshold",
            _require_int(
                self.breadth_up_threshold, "breadth_up_threshold", minimum=0
            ),
        )
        object.__setattr__(
            self,
            "limit_down_threshold",
            _require_int(
                self.limit_down_threshold, "limit_down_threshold", minimum=0
            ),
        )
        object.__setattr__(
            self,
            "false_reversal_lookback_days",
            _require_int(
                self.false_reversal_lookback_days,
                "false_reversal_lookback_days",
                minimum=1,
            ),
        )


def load_scenario_config(path: str | Path | None = None) -> ScenarioConfig:
    """读取场景规则 JSON（默认 ``DEFAULT_SCENARIO_CONFIG_PATH``）并校验。

    JSON 必须是对象且恰含 ``SCENARIO_CONFIG_KEYS`` 四个键，值为满足范围的
    整数；空文件/非法 JSON/非对象/缺键/未知键/非法值 → ``ValueError`` 并
    点名路径或键。文件不存在 → ``ValueError`` 点名路径。
    """
    if path is not None and not isinstance(path, (str, Path)):
        raise ValueError(
            f"path 必须是 str、Path 或 None，收到 {type(path).__name__}"
        )
    source = Path(path) if path is not None else Path(DEFAULT_SCENARIO_CONFIG_PATH)
    if not source.is_file():
        raise ValueError(f"场景规则配置文件不存在：{source}")
    try:
        text = source.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ValueError(f"场景规则配置文件无法读取：{source}：{exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"场景规则配置文件不是合法 JSON：{source}：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(
            f"场景规则配置必须是 JSON 对象，收到 {type(data).__name__}（文件：{source}）"
        )
    extra = [key for key in data if key not in SCENARIO_CONFIG_KEYS]
    if extra:
        raise ValueError(
            f"场景规则配置含未知键：{[repr(key) for key in extra]}；"
            f"只允许 {list(SCENARIO_CONFIG_KEYS)}（文件：{source}）"
        )
    missing = [key for key in SCENARIO_CONFIG_KEYS if key not in data]
    if missing:
        raise ValueError(
            f"场景规则配置缺少键：{missing}；需要 {list(SCENARIO_CONFIG_KEYS)}"
            f"（文件：{source}）"
        )
    try:
        return ScenarioConfig(
            index_ma_window=data["index_ma_window"],
            breadth_up_threshold=data["breadth_up_threshold"],
            limit_down_threshold=data["limit_down_threshold"],
            false_reversal_lookback_days=data["false_reversal_lookback_days"],
        )
    except ValueError as exc:
        raise ValueError(f"{exc}（文件：{source}）") from exc


# ------------------------------------------------------------- 输入校验


def _normalize_dates(frame: pd.DataFrame, label: str) -> pd.Series:
    """把 ``frame['date']`` 规范化为无时区的 ``datetime64[ns]`` 并校验唯一升序。"""
    raw = frame["date"]
    try:
        parsed = pd.to_datetime(raw, errors="raise")
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"{label} 的 date 列无法解析为日期：{exc}") from exc
    if isinstance(parsed.dtype, pd.DatetimeTZDtype):
        raise ValueError(
            f"{label} 的 date 列不能带时区（需本地交易日）：dtype={parsed.dtype}"
        )
    parsed = parsed.astype("datetime64[ns]")
    if bool(parsed.isna().any()):
        bad_pos = int(np.flatnonzero(parsed.isna().to_numpy())[0])
        raise ValueError(
            f"{label} 的 date 列存在缺失/NaT（第 {bad_pos} 行，原值 {raw.iloc[bad_pos]!r}）"
        )
    duplicated = parsed.duplicated()
    if bool(duplicated.any()):
        dup_dates = [f"{d:%Y-%m-%d}" for d in parsed.loc[duplicated].tolist()]
        raise ValueError(f"{label} 的 date 存在重复日期：{dup_dates[:5]}")
    if len(parsed) > 1 and not bool(parsed.is_monotonic_increasing):
        # 已排除重复；非单调即存在逆序
        values = parsed.to_numpy()
        bad_pos = int(np.flatnonzero(values[1:] < values[:-1])[0]) + 1
        raise ValueError(
            f"{label} 的 date 必须按升序排列（非单调）：第 {bad_pos} 行 "
            f"{parsed.iloc[bad_pos]:%Y-%m-%d} 早于前一行 "
            f"{parsed.iloc[bad_pos - 1]:%Y-%m-%d}"
        )
    return pd.Series(parsed.to_numpy(), index=frame.index, name="date")


def _validate_market_close(series: pd.Series, dates: pd.Series) -> np.ndarray:
    """校验 ``market_close`` 为有限数值，返回 float64 数组。"""
    if isinstance(series.dtype, pd.BooleanDtype) or pd.api.types.is_bool_dtype(
        series.dtype
    ):
        raise ValueError("index 的 market_close 列必须是数值，收到布尔列")
    if not pd.api.types.is_numeric_dtype(series.dtype):
        raise ValueError(
            "index 的 market_close 列必须是数值 dtype，"
            f"实际 dtype={series.dtype}"
        )
    na_mask = series.isna().to_numpy()
    if bool(na_mask.any()):
        pos = int(np.flatnonzero(na_mask)[0])
        raise ValueError(
            "index 的 market_close 列存在缺失值："
            f"首个日期 {dates.iloc[pos]:%Y-%m-%d}"
        )
    values = series.to_numpy(dtype=float)
    non_finite = ~np.isfinite(values)
    if bool(non_finite.any()):
        pos = int(np.flatnonzero(non_finite)[0])
        raise ValueError(
            "index 的 market_close 列存在非有限数值（inf/NaN）："
            f"首个日期 {dates.iloc[pos]:%Y-%m-%d}"
        )
    return values


def _validate_counts(
    series: pd.Series, dates: pd.Series, name: str
) -> np.ndarray:
    """校验广度计数列为非空有限整数值，返回 int64 数组。"""
    if pd.api.types.is_bool_dtype(series.dtype):
        raise ValueError(f"breadth 的 {name} 列必须是整数计数，收到布尔列")
    if not pd.api.types.is_numeric_dtype(series.dtype):
        raise ValueError(
            f"breadth 的 {name} 列必须是数值 dtype，实际 dtype={series.dtype}"
        )
    na_mask = series.isna().to_numpy()
    if bool(na_mask.any()):
        pos = int(np.flatnonzero(na_mask)[0])
        raise ValueError(
            f"breadth 的 {name} 列存在缺失值（NaN）："
            f"首个日期 {dates.iloc[pos]:%Y-%m-%d}"
        )
    values = series.to_numpy(dtype=float)
    non_finite = ~np.isfinite(values)
    if bool(non_finite.any()):
        pos = int(np.flatnonzero(non_finite)[0])
        raise ValueError(
            f"breadth 的 {name} 列存在非有限数值（inf/NaN）："
            f"首个日期 {dates.iloc[pos]:%Y-%m-%d}"
        )
    non_integral = values != np.floor(values)
    if bool(non_integral.any()):
        pos = int(np.flatnonzero(non_integral)[0])
        raise ValueError(
            f"breadth 的 {name} 列必须是整数计数："
            f"首个非整数日期 {dates.iloc[pos]:%Y-%m-%d}（值 {values[pos]!r}）"
        )
    return values.astype(np.int64)


def _require_frame_columns(
    frame: pd.DataFrame, label: str, required: tuple[str, ...]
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


# ------------------------------------------------------------- 场景判定


def evaluate_scenario_frame(
    index: pd.DataFrame,
    breadth: pd.DataFrame,
    config: ScenarioConfig | None = None,
) -> pd.DataFrame:
    """逐日判定场景，返回与 ``index`` 同序的 ``date, A, B, C, D, state`` 帧。

    口径见模块文档：A=``market_close > MA``；B=``up_count >= 阈值``；
    C=``limit_down_count < 阈值``；D=非"此前连续 K 日收盘严格低于 MA、
    今日第一次收盘站上 MA"；任一条件为 NA → ``insufficient``；
    ``A∧B∧C∧D`` → ``bull``；``A∧B∧¬C`` → ``oscillation``；其余 ``bear``。

    Args:
        index: 指数日线帧，需 ``date, market_close``；日期唯一且升序。
        breadth: 每日广度帧，需 ``date, up_count, limit_down_count``；
            日期唯一且升序；可含 ``total`` 等额外列（忽略）。必须覆盖
            ``index`` 的每个交易日（多出的日期忽略）。
        config: 规则配置；``None`` 时使用 ``ScenarioConfig()`` 默认值。

    Raises:
        ValueError: 入参类型错、空帧、缺列、日期重复/非单调/非法、
            ``market_close`` 或广度计数列 NaN/非整数/非数值、
            ``index`` 某交易日在 ``breadth`` 中缺行（点名首个缺失日期）。
    """
    if config is None:
        config = ScenarioConfig()
    elif not isinstance(config, ScenarioConfig):
        raise ValueError(
            f"config 必须是 ScenarioConfig 或 None，收到 {type(config).__name__}"
        )
    _require_frame_columns(index, "index", _INDEX_COLUMNS)
    _require_frame_columns(breadth, "breadth", _BREADTH_COLUMNS)

    index_dates = _normalize_dates(index, "index")
    breadth_dates = _normalize_dates(breadth, "breadth")
    close_values = _validate_market_close(index["market_close"], index_dates)
    up_values = _validate_counts(breadth["up_count"], breadth_dates, "up_count")
    down_values = _validate_counts(
        breadth["limit_down_count"], breadth_dates, "limit_down_count"
    )

    # 广度按 date 对齐到指数日期；缺失日期点名第一个（按 index 顺序）
    lookup_up = dict(zip(breadth_dates.tolist(), up_values.tolist()))
    lookup_down = dict(zip(breadth_dates.tolist(), down_values.tolist()))
    aligned_up = np.empty(len(index_dates), dtype=np.int64)
    aligned_down = np.empty(len(index_dates), dtype=np.int64)
    for pos, day in enumerate(index_dates.tolist()):
        if day not in lookup_up:
            raise ValueError(
                "breadth 缺少 index 交易日的数据："
                f"首个缺失日期 {day:%Y-%m-%d}（breadth 必须覆盖 index 每个交易日）"
            )
        aligned_up[pos] = lookup_up[day]
        aligned_down[pos] = lookup_down[day]

    n_rows = len(close_values)
    ma_window = config.index_ma_window
    lookback_k = config.false_reversal_lookback_days

    # ---- A: close > MA(W)，MA 未成形处 NA ----
    close_series = pd.Series(close_values, dtype="float64")
    ma_values = (
        close_series.rolling(window=ma_window, min_periods=ma_window).mean().to_numpy()
    )
    ma_defined = ~np.isnan(ma_values)
    a_bool = np.zeros(n_rows, dtype=bool)
    a_bool[ma_defined] = close_values[ma_defined] > ma_values[ma_defined]

    # ---- B / C：广度阈值（非空整数列，必有定义）----
    b_bool = aligned_up >= config.breadth_up_threshold
    c_bool = aligned_down < config.limit_down_threshold

    # ---- D：非"连续 K 日收盘严格低于 MA 后今日第一次站上 MA" ----
    below_bool = np.zeros(n_rows, dtype=bool)
    below_bool[ma_defined] = close_values[ma_defined] < ma_values[ma_defined]
    all_below_prev = np.zeros(n_rows, dtype=bool)
    if n_rows >= lookback_k:
        # 前缀和：sum(below[i-K : i]) == K 等价于此前 K 行全部低于 MA
        below_prefix = np.concatenate(([0], np.cumsum(below_bool.astype(np.int64))))
        # 对 i = K..n-1：prefix[i] - prefix[i-K] == count(below[i-K : i])
        prev_counts = (
            below_prefix[lookback_k:n_rows] - below_prefix[: n_rows - lookback_k]
        )
        all_below_prev[lookback_k:] = prev_counts == lookback_k
    first_reclaim = a_bool & all_below_prev
    d_first_valid = lookback_k + ma_window - 1  # 此前 K 行 MA 全部成形的最早索引
    d_valid = np.zeros(n_rows, dtype=bool)
    if n_rows > d_first_valid:
        d_valid[d_first_valid:] = True
    d_bool = ~first_reclaim

    # ---- 四态 ----
    a_na = ~ma_defined
    d_na = ~d_valid
    any_na = a_na | d_na  # B/C 经校验后恒有定义
    states = np.full(n_rows, "bear", dtype=object)
    defined = ~any_na
    bull_mask = defined & a_bool & b_bool & c_bool & d_bool
    oscillation_mask = defined & a_bool & b_bool & ~c_bool
    states[bull_mask] = "bull"
    states[oscillation_mask] = "oscillation"
    states[any_na] = "insufficient"

    # ---- 输出（可空 boolean + str dtype）----
    def _nullable_bool(values: np.ndarray, valid: np.ndarray) -> pd.Series:
        data = pd.array(values, dtype="boolean")
        if not bool(valid.all()):
            data = data.copy()
            data[~valid] = pd.NA
        return pd.Series(data)

    return pd.DataFrame({
        "date": pd.Series(index_dates.to_numpy(), dtype="datetime64[ns]"),
        "A": _nullable_bool(a_bool, ma_defined),
        "B": _nullable_bool(b_bool, np.ones(n_rows, dtype=bool)),
        "C": _nullable_bool(c_bool, np.ones(n_rows, dtype=bool)),
        "D": _nullable_bool(d_bool, d_valid),
        "state": pd.Series(states, dtype="str"),
    })
