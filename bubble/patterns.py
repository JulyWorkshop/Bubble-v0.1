"""形态加分记录：三项反转 K 线形态（阶段 2 Task 2）。

本模块只做**纯计算**：读个股日线 OHLC，逐日判定三种两日反转形态并给出加分
``bonus_score``；不抓取数据、不读写账本、不生成交易，也不关心成交量/日期列。
Task 4 的 ``step_paper_day`` 对当日个股帧调用 ``detect_patterns(df)`` 并取末行
记录 ``bonus`` 事件；本模块只如实标注，不决定是否开平仓。

形态口径（brief 原式；``prev`` 为前一行）
------------------------------------------
记当前行 ``open / close``，前一行 ``prev.open / prev.close``：

- ``bullish_engulfing``（阳包阴）：
  ``prev.close < prev.open & close > open & open <= prev.close & close >= prev.open``
  ——前一根为阴线、当前为阳线，且当前实体完全包住前一根实体（开盘不高于前收、
  收盘不低于前开）。两边取**闭区间**：``open == prev.close`` 与
  ``close == prev.open`` 时仍算阳包阴。
- ``harami``（孕线）：
  ``prev.close < prev.open & close > open & open > prev.close & close < prev.open``
  ——前一根为阴线、当前为阳线，且当前实体**严格**位于前一根实体内部
  （``open == prev.close`` 或 ``close == prev.open`` 都不算）。
- ``harami_cross``（身怀六甲）：
  ``harami & abs(close - open) <= 0.1 * abs(prev.open - prev.close)``
  ——孕线且当前阳线实体不超过前一根阴线实体的 10%（含等于）。
- ``bonus_score``：三者布尔值之和（``int64``）。阳包阴要求 ``open <= prev.close``
  而孕线要求 ``open > prev.close``，二者互斥；身怀六甲必为孕线。故单行取值只可能
  是 0（无形态）、1（阳包阴 / 仅孕线）、2（孕线且身怀六甲）。

无效 K 线与 NaN
---------------
``open / high / low / close`` 任一为 NaN 的一行视为**无效 K 线**（停牌/缺数据）。
两日形态要求当前与前一根都是有效 K 线：

- 第 0 行永远全 False / 0（没有前一根可比）；
- 当前行或前一行任一 OHLC 为 NaN（含 pandas 可空数值 dtype 的 ``pd.NA``）→
  当前行全 False / 0：既不读无效当前行，也不把无效的前一行当作"前一根 K 线"；
- 影响只限相邻两行，更早/更晚的完整 K 线不受牵连（逐行只看当前行与前一行）。

输入校验（一律 ``ValueError`` 并点名）
--------------------------------------
- ``df`` 必须是 ``pandas.DataFrame``（否则点名实际类型）。
- 必需列 ``open, high, low, close``（``REQUIRED_COLUMNS``）；缺列时 ``ValueError``
  列出缺失列。``date / volume / amount`` 等额外列忽略，不参与计算。
- 四个价格列必须为实数数值 dtype（``int / float`` 及 pandas 可空数值扩展 dtype）；
  布尔、字符串、object、复数、或必需列重名一律 ``ValueError`` 点名该列。
- 含必需列的空帧不报错：返回同 index 的空结果帧（4 列，dtype bool/bool/bool/int64）。

输出
----
与输入同 index（按位置逐行对应，不要求 index 唯一或有序）、不修改输入帧的
``DataFrame``，列固定为 ``bullish_engulfing, harami, harami_cross, bonus_score``，
dtype 依次为 ``bool, bool, bool, int64``。

版本记录
--------
- Task 2（2026-12-21）：初版——三项形态布尔列 + ``bonus_score``。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

__all__ = [
    "HARAMI_CROSS_BODY_RATIO",
    "OUTPUT_COLUMNS",
    "PATTERN_COLUMNS",
    "REQUIRED_COLUMNS",
    "detect_patterns",
]

PATTERN_COLUMNS: tuple[str, ...] = ("bullish_engulfing", "harami", "harami_cross")
OUTPUT_COLUMNS: tuple[str, ...] = (*PATTERN_COLUMNS, "bonus_score")
REQUIRED_COLUMNS: tuple[str, ...] = ("open", "high", "low", "close")

# 身怀六甲：当前阳线实体 <= 前一根阴线实体 * 10%
HARAMI_CROSS_BODY_RATIO = 0.1


# ------------------------------------------------------------- 输入校验


def _require_frame(df: pd.DataFrame) -> None:
    """校验 ``df`` 为 DataFrame、含全部必需列且必需列不重名。"""
    if not isinstance(df, pd.DataFrame):
        raise ValueError(f"df 必须是 pandas DataFrame，收到 {type(df).__name__}")
    missing = [col for col in REQUIRED_COLUMNS if col not in df.columns]
    if missing:
        raise ValueError(
            f"df 缺少必需列：{missing}；需要 {list(REQUIRED_COLUMNS)}"
        )
    duplicated_labels = set(df.columns[df.columns.duplicated()])
    duplicated = [col for col in REQUIRED_COLUMNS if col in duplicated_labels]
    if duplicated:
        raise ValueError(
            f"df 的必需列存在重复列名：{duplicated}；每列必须唯一"
        )


def _price_array(series: pd.Series, name: str) -> np.ndarray:
    """把价格列转成 float64 数组（NaN / pd.NA 统一为 ``np.nan``）。"""
    dtype = series.dtype
    if pd.api.types.is_bool_dtype(dtype):
        raise ValueError(
            f"df 的 {name} 列必须是数值价格，收到布尔列（dtype={dtype}）"
        )
    if pd.api.types.is_complex_dtype(dtype):
        raise ValueError(
            f"df 的 {name} 列必须是实数价格，收到复数（dtype={dtype}）"
        )
    if not pd.api.types.is_numeric_dtype(dtype):
        raise ValueError(
            f"df 的 {name} 列必须是数值 dtype，实际 dtype={dtype}"
        )
    return series.to_numpy(dtype="float64", na_value=np.nan)


# ------------------------------------------------------------- 形态判定


def detect_patterns(df: pd.DataFrame) -> pd.DataFrame:
    """逐日标注阳包阴 / 孕线 / 身怀六甲三项反转形态并累加 ``bonus_score``。

    Args:
        df: 个股日线帧（任意 index），需数值列 ``open, high, low, close``；
            额外列忽略，输入不被修改。含必需列的空帧返回空结果帧。

    Returns:
        与 ``df`` 同 index 的新 ``DataFrame``，列固定为
        ``bullish_engulfing, harami, harami_cross, bonus_score``
        （dtype 依次为 ``bool, bool, bool, int64``）。``bonus_score`` 为三者
        布尔值之和。第 0 行、以及当前或前一行任一 OHLC 为 NaN 的行，全 False / 0。

    Raises:
        ValueError: ``df`` 非 ``DataFrame``、缺必需列、必需列重名，或价格列
            不是实数数值 dtype（布尔 / 字符串 / object / 复数）。
    """
    _require_frame(df)
    data = {name: _price_array(df[name], name) for name in REQUIRED_COLUMNS}
    open_, high, low, close = (data[name] for name in REQUIRED_COLUMNS)

    n_rows = len(df)

    # 有效 K 线：OHLC 四个值都非 NaN；两日形态要求当前行与前一行同时有效
    bar_valid = ~(
        np.isnan(open_) | np.isnan(high) | np.isnan(low) | np.isnan(close)
    )
    usable = np.zeros(n_rows, dtype=bool)
    if n_rows > 1:
        usable[1:] = bar_valid[1:] & bar_valid[:-1]

    # 前一行的 open / close（首行为 NaN，由 usable[0] = False 兜底）
    prev_open = np.full(n_rows, np.nan, dtype=np.float64)
    prev_close = np.full(n_rows, np.nan, dtype=np.float64)
    if n_rows > 1:
        prev_open[1:] = open_[:-1]
        prev_close[1:] = close[:-1]

    with np.errstate(invalid="ignore"):
        prev_bear = prev_close < prev_open
        cur_bull = close > open_
        # 阳包阴：前阴后阳，当前实体包住前实体（闭区间）
        bullish_engulfing = (
            usable
            & prev_bear
            & cur_bull
            & (open_ <= prev_close)
            & (close >= prev_open)
        )
        # 孕线：前阴后阳，当前实体严格位于前实体内部
        harami = (
            usable
            & prev_bear
            & cur_bull
            & (open_ > prev_close)
            & (close < prev_open)
        )
        # 身怀六甲：孕线且当前实体 <= 前阴线实体 * 10%
        small_body = np.abs(close - open_) <= HARAMI_CROSS_BODY_RATIO * np.abs(
            prev_open - prev_close
        )
        harami_cross = harami & small_body

    bonus_score = (
        bullish_engulfing.astype(np.int64)
        + harami.astype(np.int64)
        + harami_cross.astype(np.int64)
    )
    return pd.DataFrame(
        {
            "bullish_engulfing": bullish_engulfing,
            "harami": harami,
            "harami_cross": harami_cross,
            "bonus_score": bonus_score,
        },
        index=df.index.copy(),
    )
