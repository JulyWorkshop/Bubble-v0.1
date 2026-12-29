"""bubble.adjust 的单元测试：前复权价格与基准日（全程离线）。"""

from __future__ import annotations

import pandas as pd
import pytest

from bubble import adjust


def _exrights_frame() -> pd.DataFrame:
    """含除权跳空的模拟日线。

    2024-01-04 每 10 股派 10 元：前收盘价由 10.00 调整为 9.00，
    raw close 从 10.00 跳到 9.10，但真实涨跌幅为 9.10/9.00-1 ≈ +1.11%。
    """
    return pd.DataFrame({
        "date": pd.to_datetime(
            ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"]
        ),
        "open": [10.0, 10.0, 9.05, 9.10],
        "high": [10.5, 10.2, 9.20, 9.30],
        "low": [9.8, 9.9, 9.00, 9.05],
        "close": [10.0, 10.0, 9.10, 9.20],
        "volume": [1000, 1100, 1200, 1300],
        "prev_close": [9.90, 10.00, 9.00, 9.10],
        "source": ["akshare"] * 4,
        "snapshot_date": [pd.Timestamp("2026-12-20")] * 4,
        "adjust_available": [False] * 4,
    })


QFQ_COLUMNS = ["open_qfq", "high_qfq", "low_qfq", "close_qfq"]


def test_build_qfq_prices_adjusts_historical_prices_downward():
    """核心验收：以前复权最后一行收盘价为基准，历史价向下调整。"""
    out = adjust.build_qfq_prices(_exrights_frame())

    for col in QFQ_COLUMNS:
        assert col in out.columns
    # 基准行保持原始收盘价，历史价被压低
    assert out["close_qfq"].iloc[-1] == pytest.approx(9.20)
    assert out["close_qfq"].iloc[0] == pytest.approx(9.00)
    assert out["close_qfq"].iloc[0] < out["close"].iloc[0]
    # 复权后收益率与真实涨跌幅一致（跳空被修复）
    assert out["close_qfq"].tolist() == pytest.approx([9.0, 9.0, 9.1, 9.2])
    # 开/高/低按与收盘价同比例缩放
    assert out["open_qfq"].iloc[2] == pytest.approx(9.05)
    assert out["high_qfq"].iloc[0] == pytest.approx(9.45)
    assert out["low_qfq"].iloc[0] == pytest.approx(8.82)


def test_build_qfq_prices_records_base_date_and_snapshot():
    """qfq_base_date 同时写入列与元数据，快照日期写入元数据。"""
    out = adjust.build_qfq_prices(_exrights_frame())

    assert out["qfq_base_date"].iloc[0] == pd.Timestamp("2024-01-05")
    assert (out["qfq_base_date"] == pd.Timestamp("2024-01-05")).all()
    assert out.attrs["qfq_base_date"] == pd.Timestamp("2024-01-05")
    assert out.attrs["snapshot_date"] == pd.Timestamp("2026-12-20")


def test_build_qfq_prices_uses_akshare_qfq_directly():
    """akshare 已返回前复权价时直接使用，不重复计算。"""
    df = _exrights_frame()
    df["adjust_available"] = True
    out = adjust.build_qfq_prices(df)

    assert out["close_qfq"].tolist() == pytest.approx([10.0, 10.0, 9.10, 9.20])
    assert out["open_qfq"].tolist() == pytest.approx([10.0, 10.0, 9.05, 9.10])
    assert out.attrs["qfq_base_date"] == pd.Timestamp("2024-01-05")


def test_build_qfq_prices_from_pct_change_when_prev_close_missing():
    """只有原始数据 + 涨跌幅时，按 (1+涨跌幅).cumprod() 反推。"""
    df = _exrights_frame()
    df["prev_close"] = float("nan")
    df["涨跌幅"] = [0.0, 0.0, 1.111111, 1.098901]

    out = adjust.build_qfq_prices(df)
    assert out["close_qfq"].tolist() == pytest.approx(
        [9.0, 9.0, 9.1, 9.2], abs=1e-4
    )


def test_build_qfq_prices_rejects_local_csv():
    """本地 CSV 无复权字段，不得参与前复权推导。"""
    df = _exrights_frame()
    df["source"] = "local"

    with pytest.raises(ValueError, match="本地 CSV 无复权字段"):
        adjust.build_qfq_prices(df)


def test_build_qfq_prices_rejects_unadjusted_prev_close_without_pct():
    """守护：prev_close 仅等于 close.shift(1) 且无涨跌幅时，拒绝静默反推。"""
    df = _exrights_frame()
    df["prev_close"] = df["close"].shift(1)

    with pytest.raises(ValueError, match="prev_close 仅等于 close.shift"):
        adjust.build_qfq_prices(df)


def test_build_qfq_prices_real_pipeline_uses_direct_path_with_shifted_prev_close():
    """真实链路：data.py 的 close.shift(1) + adjust_available=True 直用，不触发守护。"""
    df = _exrights_frame()
    df["prev_close"] = df["close"].shift(1)
    df["adjust_available"] = True

    out = adjust.build_qfq_prices(df)
    assert out["close_qfq"].tolist() == pytest.approx([10.0, 10.0, 9.10, 9.20])
    assert out.attrs["qfq_base_date"] == pd.Timestamp("2024-01-05")


def test_build_qfq_prices_does_not_mutate_input():
    """返回新对象，不修改调用方 DataFrame。"""
    df = _exrights_frame()
    before = list(df.columns)
    adjust.build_qfq_prices(df)
    assert list(df.columns) == before
    assert "close_qfq" not in df.columns
