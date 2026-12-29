"""bubble.data 的单元测试：全程离线，akshare 通过 monkeypatch 注入假实现。"""

from __future__ import annotations

import datetime as dt
import subprocess
import sys
import warnings
from pathlib import Path

import pandas as pd
import pytest

from bubble import data

UNIFIED_COLUMNS = [
    "date", "open", "high", "low", "close", "volume", "prev_close",
    "source", "snapshot_date", "adjust_available",
]

WORKSPACE = Path(__file__).resolve().parent.parent
REAL_CSV = WORKSPACE / "stock data" / "sh600000.csv"


class _FakeAkShare:
    """最小 akshare 替身：记录调用参数，返回预置 DataFrame。"""

    def __init__(self, frame: pd.DataFrame) -> None:
        self.frame = frame
        self.calls: list[dict] = []

    def stock_zh_a_hist(self, **kwargs):
        self.calls.append(kwargs)
        return self.frame.copy()


@pytest.fixture
def qfq_frame() -> pd.DataFrame:
    return pd.DataFrame({
        "日期": ["2024-01-02", "2024-01-03", "2024-01-04"],
        "开盘": [10.0, 11.0, 12.0],
        "最高": [11.0, 12.0, 13.0],
        "最低": [9.0, 10.0, 11.0],
        "收盘": [10.5, 11.5, 12.5],
        "成交量": [1000, 2000, 3000],
        "成交额": [1.0e7, 2.0e7, 3.0e7],
        "涨跌幅": [None, 9.52, 8.70],
    })


@pytest.fixture
def fixed_today(monkeypatch):
    today = dt.date(2026, 12, 20)
    monkeypatch.setattr(data, "_today", lambda: today)
    return today


def test_load_local_csv_real_file():
    df = data.load_local_csv("sh600000")
    assert list(df.columns) == UNIFIED_COLUMNS
    assert len(df) > 3000
    assert pd.api.types.is_datetime64_any_dtype(df["date"])
    assert pd.api.types.is_datetime64_any_dtype(df["snapshot_date"])
    assert (df["source"] == "local").all()
    assert not df["adjust_available"].any()
    row = df.iloc[0]
    assert row["date"] == pd.Timestamp("2010-01-04")
    assert row["open"] == pytest.approx(21.83)
    assert row["high"] == pytest.approx(21.87)
    assert row["low"] == pytest.approx(21.16)
    assert row["close"] == pytest.approx(21.19)
    assert row["prev_close"] == pytest.approx(21.69)
    assert row["volume"] == pytest.approx(66191338.0)


def test_load_local_csv_reads_utf8sig(monkeypatch, tmp_path):
    monkeypatch.setattr(data, "_LOCAL_DATA_DIR", tmp_path)
    csv = tmp_path / "sz000001.csv"
    csv.write_text(
        "股票代码,股票名称,交易日期,开盘价,最高价,最低价,收盘价,前收盘价,成交量,额外列\n"
        "sz000001,平安银行,2024-05-06,10.1,10.9,10.0,10.5,10.2,12345,ignore\n",
        encoding="utf-8-sig",
    )
    df = data.load_local_csv("sz000001")
    assert list(df.columns) == UNIFIED_COLUMNS
    assert len(df) == 1
    assert df.iloc[0]["close"] == pytest.approx(10.5)
    assert df.iloc[0]["prev_close"] == pytest.approx(10.2)


def test_load_local_csv_falls_back_to_gbk(monkeypatch, tmp_path):
    monkeypatch.setattr(data, "_LOCAL_DATA_DIR", tmp_path)
    csv = tmp_path / "sh600001.csv"
    csv.write_bytes(
        "股票代码,交易日期,开盘价,最高价,最低价,收盘价,前收盘价,成交量\n"
        "sh600001,2024-05-06,10.1,10.9,10.0,10.5,10.2,12345\n".encode("gbk")
    )
    df = data.load_local_csv("sh600001")
    assert list(df.columns) == UNIFIED_COLUMNS
    assert df.iloc[0]["close"] == pytest.approx(10.5)
    assert df.iloc[0]["prev_close"] == pytest.approx(10.2)


def test_fetch_qfq_unified_columns(qfq_frame, fixed_today, monkeypatch):
    fake = _FakeAkShare(qfq_frame)
    monkeypatch.setattr(data, "_import_akshare", lambda: fake)
    df = data.fetch_qfq("sh600000", "20240101", "20241231")
    assert list(df.columns) == UNIFIED_COLUMNS
    assert len(df) == 3
    assert pd.api.types.is_datetime64_any_dtype(df["date"])
    assert (df["source"] == "akshare").all()
    assert df["adjust_available"].all()
    assert (df["snapshot_date"] == pd.Timestamp(fixed_today)).all()
    assert pd.isna(df["prev_close"].iloc[0])
    assert df["prev_close"].iloc[1] == pytest.approx(10.5)
    assert df["close"].iloc[2] == pytest.approx(12.5)


def test_fetch_qfq_calls_akshare_with_qfq(qfq_frame, monkeypatch):
    fake = _FakeAkShare(qfq_frame)
    monkeypatch.setattr(data, "_import_akshare", lambda: fake)
    data.fetch_qfq("sz000001", "20240101", "20241231")
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call["symbol"] == "000001"
    assert call["period"] == "daily"
    assert call["start_date"] == "20240101"
    assert call["end_date"] == "20241231"
    assert call["adjust"] == "qfq"


def test_akshare_is_lazily_imported():
    code = (
        "import sys; import bubble.data; "
        "assert 'akshare' not in sys.modules, 'akshare 不应在数据模块导入时被加载'"
    )
    subprocess.run([sys.executable, "-c", code], cwd=WORKSPACE, check=True)


def test_no_warnings(qfq_frame, fixed_today, monkeypatch):
    fake = _FakeAkShare(qfq_frame)
    monkeypatch.setattr(data, "_import_akshare", lambda: fake)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        data.load_local_csv("sh600000")
        data.fetch_qfq("sh600000", "20240101", "20241231")
    assert [str(w.message) for w in caught] == []
