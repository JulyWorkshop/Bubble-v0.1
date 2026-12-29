"""前复权价格与基准日。

用户所有 stage 基于前复权（qfq）。两条数据来源：

1. akshare ``adjust="qfq"`` 已返回前复权价（``adjust_available=True``）：
   直接使用 open/high/low/close 作为 ``*_qfq``，以最后一行日期为基准日。
2. 原始数据 + 前收盘价/涨跌幅（``adjust_available=False``）：
   按邢不行 ``cal_fuquan_price(fuquan_type='前复权')`` 逻辑反推（以最后一行作基准）：
       复权因子   = (close / prev_close).cumprod()   # 或 (1 + 涨跌幅/100).cumprod()
       基准常数 C = 最后一行 close / 最后一行复权因子
       前复权收盘价 = 复权因子 * C
       开/高/低复权价 = 原始价 / 原始收盘价 * 前复权收盘价
   基准行（最后一行）价格保持不变，历史价向下调整。

本地 CSV（``source='local'``）无复权字段，拒绝推导。

产出列：``open_qfq, high_qfq, low_qfq, close_qfq, qfq_base_date``。
元数据（``DataFrame.attrs``）：``qfq_base_date``（基准日）、``snapshot_date``（数据快照日期）。

注意：前收盘价 ``prev_close`` 必须是交易所公布的、已针对分红送转调整的
“前收盘价”，而非简单的 ``close.shift(1)``；否则因子无法修复除权跳空。

当前真实链路可达性（复核结论）：``bubble/data.py`` 只有两条输出——本地 CSV
（``source='local'``，本模块拒绝）与 akshare qfq（``adjust_available=True``，直用）。
因此下述反推路径目前**仅由 tests/test_adjust.py 的合成数据覆盖**，属预留/测试专用路径。
为未来接入原始数据留出的反推入口必须先通过 ``_guard_reverse_derivation`` 校验：
没有 ``涨跌幅``、且 ``prev_close`` 仅等于 ``close.shift(1)`` 时显式报错，
绝不静默产出错误的 qfq 价格。
"""

from __future__ import annotations

import pandas as pd

QFQ_COLUMNS = ["open_qfq", "high_qfq", "low_qfq", "close_qfq"]
_REQUIRED_COLUMNS = {"date", "open", "high", "low", "close"}


def _is_already_qfq(df: pd.DataFrame) -> bool:
    """akshare 已给出前复权价：adjust_available 全为真。"""
    if "adjust_available" not in df.columns or df.empty:
        return False
    return bool(df["adjust_available"].astype(bool).all())


def _return_factor_series(df: pd.DataFrame) -> pd.Series:
    """返回每行的复权收益因子 ``1 + r``（已复权口径）。

    优先使用邢不行公式 ``close / prev_close``；若 ``prev_close`` 全缺失，
    退回 ``1 + 涨跌幅/100``。两者都不可用则报错。
    """
    if "prev_close" in df.columns and df["prev_close"].notna().all():
        return df["close"] / df["prev_close"]
    if "涨跌幅" in df.columns:
        pct = pd.to_numeric(df["涨跌幅"], errors="coerce").fillna(0.0)
        return 1.0 + pct / 100.0
    raise ValueError("缺少可推导前复权的字段：需要 prev_close 或 涨跌幅")


def _has_adjustment_evidence(df: pd.DataFrame) -> bool:
    """``prev_close`` 是否含交易所调整证据（至少一行 != 上一行 close）。"""
    prev_close = pd.to_numeric(df["prev_close"], errors="coerce")
    shifted = pd.to_numeric(df["close"], errors="coerce").shift(1)
    comparable = prev_close.notna() & shifted.notna()
    if not comparable.any():
        return False
    diff = (prev_close[comparable] - shifted[comparable]).abs()
    return bool((diff > 1e-8).any())


def _guard_reverse_derivation(df: pd.DataFrame) -> None:
    """守护反推路径：无真实复权依据时显式报错，禁止静默产出错误 qfq。

    当前真实链路不可达此路径；接入原始数据源时必须满足以下之一：
      1. 提供显式 ``涨跌幅`` 列；或
      2. ``prev_close`` 为交易所调整后前收盘价（与 ``close.shift(1)`` 有差异）。
    否则 raise，避免把未调整的 ``close.shift(1)`` 当作复权前收盘价。
    """
    if "涨跌幅" in df.columns:
        return
    if "prev_close" not in df.columns:
        raise ValueError("反推前复权需要 prev_close 或 涨跌幅列；当前两者均缺失")
    if not _has_adjustment_evidence(df):
        raise ValueError(
            "反推前复权需要交易所调整后的前收盘价或 涨跌幅列；"
            "检测到 prev_close 仅等于 close.shift(1)，拒绝静默推导"
            "（请改用 akshare adjust='qfq' 数据）"
        )


def build_qfq_prices(df: pd.DataFrame) -> pd.DataFrame:
    """基于统一列日线构造前复权价格，并记录基准日与数据快照日期。

    Args:
        df: 含 ``date, open, high, low, close`` 的日线；可选
            ``prev_close`` / ``涨跌幅``、``adjust_available``、``source``、
            ``snapshot_date``。

    Returns:
        新 DataFrame：新增 ``open_qfq, high_qfq, low_qfq, close_qfq,
        qfq_base_date``；``attrs`` 含 ``qfq_base_date`` 与 ``snapshot_date``。

    Raises:
        ValueError: 缺必需列、空输入、来源为本地 CSV、缺少复权推导字段，
            或反推时 ``prev_close`` 未含交易所调整证据且无 ``涨跌幅``。
    """
    missing = _REQUIRED_COLUMNS - set(df.columns)
    if missing:
        raise ValueError(f"缺少必需列：{sorted(missing)}")
    if df.empty:
        raise ValueError("输入 DataFrame 为空，无法确定前复权基准")

    out = df.copy().reset_index(drop=True)

    # 本地 CSV 无复权字段，不参与本任务
    if "source" in out.columns and (out["source"].astype(str) == "local").any():
        raise ValueError("本地 CSV 无复权字段，不能推导前复权价格；请使用 akshare qfq 数据")

    # 前复权以最后一行（最新交易日）为基准
    base_date = pd.Timestamp(out["date"].iloc[-1])

    if _is_already_qfq(out):
        # akshare adjust="qfq" 已返回前复权价，直接使用
        for target, source_col in zip(QFQ_COLUMNS, ("open", "high", "low", "close")):
            out[target] = out[source_col].astype(float)
    else:
        # 【目前仅合成测试覆盖 / 预留路径】邢不行 cal_fuquan_price 反推。
        # 真实数据源接入前必须通过守护，避免未调整 prev_close 静默出错。
        _guard_reverse_derivation(out)
        factor = _return_factor_series(out).astype(float).cumprod()
        last_factor = factor.iloc[-1]
        if pd.isna(last_factor) or last_factor == 0:
            raise ValueError("复权因子无效，无法计算前复权价格")

        constant = float(out["close"].iloc[-1]) / float(last_factor)
        out["close_qfq"] = factor * constant
        close = out["close"].astype(float)
        out["open_qfq"] = out["open"].astype(float) / close * out["close_qfq"]
        out["high_qfq"] = out["high"].astype(float) / close * out["close_qfq"]
        out["low_qfq"] = out["low"].astype(float) / close * out["close_qfq"]

    out["qfq_base_date"] = base_date

    # 元数据：基准日 + 数据快照日期
    out.attrs["qfq_base_date"] = base_date
    if "snapshot_date" in out.columns and out["snapshot_date"].notna().any():
        out.attrs["snapshot_date"] = pd.Timestamp(
            out["snapshot_date"].dropna().iloc[0]
        )

    return out
