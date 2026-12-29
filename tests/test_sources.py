"""bubble.sources 的单元测试：全程离线，baostock / akshare 通过 monkeypatch 注入假实现。"""

from __future__ import annotations

import datetime as dt
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from bubble import data, sources

UNIFIED_COLUMNS = data.UNIFIED_COLUMNS
EXPECTED_COLUMNS = UNIFIED_COLUMNS + ["is_st"]
WORKSPACE = Path(__file__).resolve().parent.parent

_BS_STOCK_FIELDS = "date,open,high,low,close,preclose,volume,amount,tradestatus,isST,pctChg"


# --------------------------------------------------------------------------- fakes


class _FakeResultSet:
    """baostock 结果集替身：next()/get_row_data() 逐行遍历。"""

    def __init__(self, fields, rows, *, error_code="0", error_msg=""):
        self.fields = list(fields)
        self.error_code = error_code
        self.error_msg = error_msg
        self._rows = [list(row) for row in rows]
        self._cursor = -1

    def next(self):
        self._cursor += 1
        return self._cursor < len(self._rows)

    def get_row_data(self):
        return self._rows[self._cursor]


class _FakeBaoStock:
    """最小 baostock 替身：按请求 fields 顺序把 dict 行转成字符串行，并记录调用。"""

    def __init__(
        self,
        rows=None,
        *,
        login_error=None,
        query_error=None,
        logout_raises=False,
        fail_first_query=False,
    ):
        self.rows = list(rows or [])
        self.login_error = login_error
        self.query_error = query_error
        self.logout_raises = logout_raises
        self.fail_first_query = fail_first_query
        self.login_calls = 0
        self.logout_calls = 0
        self.queries: list[dict] = []

    def login(self):
        self.login_calls += 1
        if self.login_error is not None:
            return SimpleNamespace(error_code="10001001", error_msg=self.login_error)
        return SimpleNamespace(error_code="0", error_msg="success")

    def logout(self):
        self.logout_calls += 1
        if self.logout_raises:
            raise ConnectionError("logout failed")
        return SimpleNamespace(error_code="0", error_msg="success")

    def query_history_k_data_plus(self, **kwargs):
        self.queries.append(dict(kwargs))
        if self.query_error is not None:
            return SimpleNamespace(error_code="10002007", error_msg=self.query_error, fields=[])
        if self.fail_first_query and len(self.queries) == 1:
            return SimpleNamespace(error_code="10002001", error_msg="首次查询失败", fields=[])
        fields = kwargs["fields"].split(",")
        rows = [[str(row.get(field, "")) for field in fields] for row in self.rows]
        return _FakeResultSet(fields, rows)


class _FakeAkShare:
    """最小 akshare 替身：按方法名返回预置 DataFrame / 抛预置异常，并记录调用参数。"""

    def __init__(self, responses=None):
        self.responses = dict(responses or {})
        self.calls: list[tuple[str, dict]] = []

    def _respond(self, name, kwargs):
        self.calls.append((name, dict(kwargs)))
        response = self.responses.get(name)
        if isinstance(response, Exception):
            raise response
        if response is None:
            raise AssertionError(f"测试未为 akshare.{name} 预置响应")
        if callable(response):
            return response(**kwargs)
        return pd.DataFrame(response).copy()

    def stock_zh_a_hist(self, **kwargs):
        return self._respond("stock_zh_a_hist", kwargs)

    def fund_etf_hist_em(self, **kwargs):
        return self._respond("fund_etf_hist_em", kwargs)

    def stock_zh_index_daily_em(self, **kwargs):
        return self._respond("stock_zh_index_daily_em", kwargs)

    def calls_to(self, name):
        return [kwargs for called, kwargs in self.calls if called == name]


def _exploding_loader(message, counter=None):
    """构造一个必抛错的 loader，用于证明某条路径不会触网。"""

    def _loader():
        if counter is not None:
            counter.append(message)
        raise ConnectionError(message)

    return _loader


@pytest.fixture
def fixed_today(monkeypatch):
    today = dt.date(2026, 12, 20)
    monkeypatch.setattr(sources, "_today", lambda: today)
    return today


@pytest.fixture
def no_network(monkeypatch):
    """两条在线通道都换成必抛错的 loader，返回误触记录列表。"""
    calls: list[str] = []
    monkeypatch.setattr(sources, "_load_baostock", _exploding_loader("不应调用 baostock", calls))
    monkeypatch.setattr(sources, "_load_akshare", _exploding_loader("不应调用 akshare", calls))
    return calls


# --------------------------------------------------------------------------- 数据构造


def _bs_row(date, open_, high, low, close, preclose, volume, *, is_st="0"):
    return {
        "date": date,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "preclose": preclose,
        "volume": volume,
        "amount": "0",
        "tradestatus": "1",
        "isST": is_st,
        "pctChg": "0",
    }


STOCK_ROWS = [
    _bs_row("2024-01-02", "10.00", "10.50", "9.90", "10.20", "10.00", "1000", is_st="0"),
    _bs_row("2024-01-03", "10.30", "10.80", "10.10", "10.50", "10.20", "2000", is_st="1"),
    _bs_row("2024-01-04", "10.60", "11.00", "10.40", "10.90", "10.50", "3000", is_st="0"),
]

INDEX_ROWS = [
    _bs_row("2024-01-02", "2950.00", "2970.00", "2940.00", "2960.00", "2910.00", "200"),
    _bs_row("2024-01-03", "2960.00", "2985.00", "2955.00", "2975.00", "2960.00", "300"),
    _bs_row("2024-01-04", "2975.00", "3000.00", "2965.00", "2990.00", "2975.00", "400"),
]


def _bdate_rows(start: str, end: str, *, base: float = 10.0) -> list[dict]:
    """按工作日生成 baostock 风格行；preclose 恰为上一行 close。"""
    dates = pd.bdate_range(start, end)
    rows = []
    for i, ts in enumerate(dates):
        close = base + i * 0.05
        rows.append(
            _bs_row(
                ts.strftime("%Y-%m-%d"),
                f"{close - 0.02:.2f}",
                f"{close + 0.08:.2f}",
                f"{close - 0.08:.2f}",
                f"{close:.2f}",
                f"{close - 0.05:.2f}",
                str(100000 + i),
            )
        )
    return rows


def _ak_stock_frame() -> pd.DataFrame:
    """akshare stock_zh_a_hist 返回的中文列（含多余列，验证只取所需列）。"""
    return pd.DataFrame(
        {
            "日期": ["2024-01-02", "2024-01-03", "2024-01-04"],
            "股票代码": ["600000", "600000", "600000"],
            "开盘": [10.3, 11.3, 12.3],
            "收盘": [10.5, 11.5, 12.5],
            "最高": [10.8, 11.8, 12.8],
            "最低": [10.1, 11.1, 12.1],
            "成交量": [1000, 2000, 3000],
            "成交额": [1.0e7, 2.0e7, 3.0e7],
            "振幅": [1.0, 1.0, 1.0],
            "涨跌幅": [1.0, 1.0, 1.0],
            "涨跌额": [0.1, 0.1, 0.1],
            "换手率": [0.5, 0.5, 0.5],
        }
    )


def _ak_etf_frame() -> pd.DataFrame:
    """akshare fund_etf_hist_em 返回的中文列。"""
    return pd.DataFrame(
        {
            "日期": ["2024-01-02", "2024-01-03", "2024-01-04"],
            "开盘": [4.00, 4.10, 4.20],
            "收盘": [4.05, 4.15, 4.25],
            "最高": [4.10, 4.20, 4.30],
            "最低": [3.95, 4.05, 4.15],
            "成交量": [5000, 6000, 7000],
            "成交额": [2.0e7, 2.5e7, 3.0e7],
            "换手率": [0.8, 0.9, 1.0],
        }
    )


def _ak_index_frame() -> pd.DataFrame:
    """akshare stock_zh_index_daily_em 返回的英文列全历史（含请求区间之外的行）。"""
    return pd.DataFrame(
        {
            "date": ["2023-12-29", "2024-01-02", "2024-01-03", "2024-01-04", "2024-02-01"],
            "open": [2900.0, 2950.0, 2960.0, 2975.0, 3050.0],
            "high": [2920.0, 2970.0, 2985.0, 3000.0, 3070.0],
            "low": [2890.0, 2940.0, 2955.0, 2965.0, 3040.0],
            "close": [2910.0, 2960.0, 2975.0, 2990.0, 3060.0],
            "volume": [100.0, 200.0, 300.0, 400.0, 500.0],
        }
    )


# --------------------------------------------------------------------------- 代码归一化与常量


def test_normalize_code_forms():
    assert sources.normalize_code("sh600000") == ("sh.600000", "600000")
    assert sources.normalize_code("600000") == ("sh.600000", "600000")
    assert sources.normalize_code("sh.600000") == ("sh.600000", "600000")
    assert sources.normalize_code("510300") == ("sh.510300", "510300")
    assert sources.normalize_code("sz000001") == ("sz.000001", "000001")
    assert sources.normalize_code("000001") == ("sz.000001", "000001")
    assert sources.normalize_code("sz.000001") == ("sz.000001", "000001")
    assert sources.normalize_code("159915") == ("sz.159915", "159915")
    assert sources.normalize_code("sh.000001") == ("sh.000001", "000001")
    assert sources.normalize_code("900901") == ("sh.900901", "900901")  # 9 开头 -> sh
    assert sources.normalize_code("  SH600000  ") == ("sh.600000", "600000")

    for bad in ("60000", "6000000", "xx600000", "bj830799", "60000a", "", "sh60000"):
        with pytest.raises(ValueError) as excinfo:
            sources.normalize_code(bad)
        message = str(excinfo.value)
        assert "代码" in message
        if bad:
            assert bad in message


def test_module_constants():
    assert sources.RETRIES == 2
    assert sources.SOURCE_COLUMNS == EXPECTED_COLUMNS


def test_loaders_are_lazy():
    code = (
        "import sys; import bubble.sources; "
        "assert 'baostock' not in sys.modules, 'baostock 不应在导入 bubble.sources 时被加载'; "
        "assert 'akshare' not in sys.modules, 'akshare 不应在导入 bubble.sources 时被加载'"
    )
    subprocess.run([sys.executable, "-c", code], cwd=WORKSPACE, check=True)


# --------------------------------------------------------------------------- 股票：baostock 主


def test_fetch_stock_qfq_baostock_maps_columns(fixed_today, monkeypatch):
    fake_bs = _FakeBaoStock(STOCK_ROWS)
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs)
    akshare_calls: list[str] = []
    monkeypatch.setattr(
        sources, "_load_akshare", _exploding_loader("baostock 成功时不应调用 akshare", akshare_calls)
    )

    df = sources.fetch_stock_qfq("600000", "20240101", "20240131")

    assert list(df.columns) == EXPECTED_COLUMNS
    assert len(df) == 3
    assert list(df.index) == [0, 1, 2]
    assert df["date"].dtype == "datetime64[ns]"
    assert df["date"].tolist() == [
        pd.Timestamp("2024-01-02"),
        pd.Timestamp("2024-01-03"),
        pd.Timestamp("2024-01-04"),
    ]
    assert (df["source"] == "baostock").all()
    assert df["adjust_available"].dtype == bool
    assert df["adjust_available"].all()
    assert df["snapshot_date"].dtype == "datetime64[ns]"
    assert (df["snapshot_date"] == pd.Timestamp(fixed_today)).all()
    assert df["is_st"].dtype == bool
    assert df["is_st"].tolist() == [False, True, False]
    assert df["open"].tolist() == pytest.approx([10.00, 10.30, 10.60])
    assert df["high"].tolist() == pytest.approx([10.50, 10.80, 11.00])
    assert df["low"].tolist() == pytest.approx([9.90, 10.10, 10.40])
    assert df["close"].tolist() == pytest.approx([10.20, 10.50, 10.90])
    assert df["prev_close"].tolist() == pytest.approx([10.00, 10.20, 10.50])
    assert df["volume"].tolist() == pytest.approx([1000.0, 2000.0, 3000.0])

    assert akshare_calls == []
    assert fake_bs.login_calls == 1
    assert fake_bs.logout_calls == 1
    assert fake_bs.queries == [
        {
            "code": "sh.600000",
            "fields": _BS_STOCK_FIELDS,
            "start_date": "2024-01-01",
            "end_date": "2024-01-31",
            "frequency": "d",
            "adjustflag": "2",
        }
    ]


def test_baostock_query_error_retries_logs_out_and_falls_back(fixed_today, monkeypatch):
    fake_bs = _FakeBaoStock(STOCK_ROWS, query_error="查询被拒绝")
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs)
    fake_ak = _FakeAkShare({"stock_zh_a_hist": _ak_stock_frame()})
    monkeypatch.setattr(sources, "_load_akshare", lambda: fake_ak)

    df = sources.fetch_stock_qfq("600000", "20240101", "20240131")

    assert (df["source"] == "akshare").all()
    assert fake_bs.login_calls == sources.RETRIES == 2
    assert fake_bs.logout_calls == 2  # 查询失败也走 finally logout
    assert len(fake_bs.queries) == 2
    assert len(fake_ak.calls_to("stock_zh_a_hist")) == 1


def test_baostock_login_failure_falls_back_without_logout(fixed_today, monkeypatch):
    fake_bs = _FakeBaoStock(STOCK_ROWS, login_error="登录被拒")
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs)
    fake_ak = _FakeAkShare({"stock_zh_a_hist": _ak_stock_frame()})
    monkeypatch.setattr(sources, "_load_akshare", lambda: fake_ak)

    df = sources.fetch_stock_qfq("sh600000", "20240101", "20240131")

    assert (df["source"] == "akshare").all()
    assert fake_bs.login_calls == 2
    assert fake_bs.logout_calls == 0  # 登录失败未进入 try/finally
    assert fake_bs.queries == []


def test_baostock_empty_result_is_failure(fixed_today, monkeypatch):
    fake_bs = _FakeBaoStock([])
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs)
    fake_ak = _FakeAkShare({"stock_zh_a_hist": _ak_stock_frame()})
    monkeypatch.setattr(sources, "_load_akshare", lambda: fake_ak)

    df = sources.fetch_stock_qfq("600000", "20240101", "20240131")
    assert (df["source"] == "akshare").all()
    assert fake_bs.logout_calls == 2  # 空结果也先 logout 再重试
    assert len(fake_bs.queries) == 2

    fake_bs_empty = _FakeBaoStock([])
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs_empty)
    fake_ak_empty = _FakeAkShare({"stock_zh_a_hist": pd.DataFrame()})
    monkeypatch.setattr(sources, "_load_akshare", lambda: fake_ak_empty)
    with pytest.raises(ValueError) as excinfo:
        sources.fetch_stock_qfq("600000", "20240101", "20240131")
    message = str(excinfo.value)
    assert message.startswith("所有数据源均失败")
    assert "baostock" in message and "akshare" in message
    assert "空结果" in message


def test_baostock_logout_error_does_not_mask_result(fixed_today, monkeypatch):
    fake_bs = _FakeBaoStock(STOCK_ROWS, logout_raises=True)
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs)
    monkeypatch.setattr(sources, "_load_akshare", _exploding_loader("不应回退到 akshare"))

    df = sources.fetch_stock_qfq("600000", "20240101", "20240131")

    assert (df["source"] == "baostock").all()
    assert fake_bs.logout_calls == 1


def test_retry_succeeds_on_second_attempt(fixed_today, monkeypatch):
    fake_bs = _FakeBaoStock(STOCK_ROWS, fail_first_query=True)
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs)
    monkeypatch.setattr(sources, "_load_akshare", _exploding_loader("重试成功时不应调用 akshare"))

    df = sources.fetch_stock_qfq("600000", "20240101", "20240131")

    assert (df["source"] == "baostock").all()
    assert fake_bs.login_calls == 2
    assert fake_bs.logout_calls == 2
    assert len(fake_bs.queries) == 2


# --------------------------------------------------------------------------- 股票：akshare 回退与失败


def test_fetch_stock_qfq_falls_back_to_akshare(fixed_today, monkeypatch):
    bs_calls: list[str] = []
    monkeypatch.setattr(sources, "_load_baostock", _exploding_loader("baostock 不可用", bs_calls))
    fake_ak = _FakeAkShare({"stock_zh_a_hist": _ak_stock_frame()})
    monkeypatch.setattr(sources, "_load_akshare", lambda: fake_ak)

    df = sources.fetch_stock_qfq("600000", "20240101", "20240131")

    assert list(df.columns) == EXPECTED_COLUMNS
    assert len(df) == 3
    assert (df["source"] == "akshare").all()
    assert df["adjust_available"].all()
    assert df["snapshot_date"].dtype == "datetime64[ns]"
    assert (df["snapshot_date"] == pd.Timestamp(fixed_today)).all()
    assert df["date"].tolist() == [
        pd.Timestamp("2024-01-02"),
        pd.Timestamp("2024-01-03"),
        pd.Timestamp("2024-01-04"),
    ]
    assert df["open"].tolist() == pytest.approx([10.3, 11.3, 12.3])
    assert df["high"].tolist() == pytest.approx([10.8, 11.8, 12.8])
    assert df["low"].tolist() == pytest.approx([10.1, 11.1, 12.1])
    assert df["close"].tolist() == pytest.approx([10.5, 11.5, 12.5])
    assert df["volume"].tolist() == [1000, 2000, 3000]
    assert df["is_st"].dtype == bool
    assert not df["is_st"].any()
    assert pd.isna(df["prev_close"].iloc[0])
    assert df["prev_close"].iloc[1:].tolist() == pytest.approx([10.5, 11.5])

    assert len(bs_calls) == sources.RETRIES
    assert fake_ak.calls_to("stock_zh_a_hist") == [
        {
            "symbol": "600000",
            "period": "daily",
            "start_date": "20240101",
            "end_date": "20240131",
            "adjust": "qfq",
        }
    ]


def test_fetch_stock_qfq_both_fail_names_sources(monkeypatch):
    bs_calls: list[str] = []
    monkeypatch.setattr(sources, "_load_baostock", _exploding_loader("baostock 连接超时", bs_calls))
    fake_ak = _FakeAkShare({"stock_zh_a_hist": ConnectionError("eastmoney 502")})
    monkeypatch.setattr(sources, "_load_akshare", lambda: fake_ak)

    with pytest.raises(ValueError) as excinfo:
        sources.fetch_stock_qfq("600000", "20240101", "20240131")

    message = str(excinfo.value)
    assert message.startswith("所有数据源均失败")
    assert "baostock" in message and "akshare" in message
    assert "baostock 连接超时" in message
    assert "eastmoney 502" in message
    assert len(bs_calls) == 2
    assert len(fake_ak.calls_to("stock_zh_a_hist")) == 2


# --------------------------------------------------------------------------- ETF


def test_fetch_etf_qfq_uses_fund_etf_hist_em(fixed_today, monkeypatch):
    monkeypatch.setattr(sources, "_load_baostock", _exploding_loader("ETF 不应调用 baostock"))
    fake_ak = _FakeAkShare({"fund_etf_hist_em": _ak_etf_frame()})
    monkeypatch.setattr(sources, "_load_akshare", lambda: fake_ak)

    df = sources.fetch_etf_qfq("510300", "20240101", "20240131")

    assert list(df.columns) == EXPECTED_COLUMNS
    assert len(df) == 3
    assert (df["source"] == "akshare").all()
    assert df["adjust_available"].all()
    assert (df["snapshot_date"] == pd.Timestamp(fixed_today)).all()
    assert df["is_st"].dtype == bool
    assert not df["is_st"].any()
    assert df["date"].tolist() == [
        pd.Timestamp("2024-01-02"),
        pd.Timestamp("2024-01-03"),
        pd.Timestamp("2024-01-04"),
    ]
    assert df["open"].tolist() == pytest.approx([4.00, 4.10, 4.20])
    assert df["high"].tolist() == pytest.approx([4.10, 4.20, 4.30])
    assert df["low"].tolist() == pytest.approx([3.95, 4.05, 4.15])
    assert df["close"].tolist() == pytest.approx([4.05, 4.15, 4.25])
    assert df["volume"].tolist() == [5000, 6000, 7000]
    assert pd.isna(df["prev_close"].iloc[0])
    assert df["prev_close"].iloc[1:].tolist() == pytest.approx([4.05, 4.15])

    assert fake_ak.calls_to("stock_zh_a_hist") == []
    assert fake_ak.calls_to("fund_etf_hist_em") == [
        {
            "symbol": "510300",
            "period": "daily",
            "start_date": "20240101",
            "end_date": "20240131",
            "adjust": "qfq",
        }
    ]

    # 显式带前缀 / 深市 ETF 都归一化为 6 位 symbol
    sources.fetch_etf_qfq("sh510300", "20240101", "20240131")
    sources.fetch_etf_qfq("159915", "20240101", "20240131")
    symbols = [c["symbol"] for c in fake_ak.calls_to("fund_etf_hist_em")]
    assert symbols == ["510300", "510300", "159915"]


# --------------------------------------------------------------------------- 指数


def test_fetch_index_daily_uses_baostock_then_akshare(fixed_today, monkeypatch):
    fake_bs = _FakeBaoStock(INDEX_ROWS)
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs)
    monkeypatch.setattr(sources, "_load_akshare", _exploding_loader("baostock 成功时不应调用 akshare"))

    df = sources.fetch_index_daily("sh000001", "20240101", "20240131")

    assert list(df.columns) == EXPECTED_COLUMNS
    assert (df["source"] == "baostock").all()
    assert df["adjust_available"].all()
    assert (df["snapshot_date"] == pd.Timestamp(fixed_today)).all()
    assert df["is_st"].dtype == bool
    assert not df["is_st"].any()
    assert df["close"].tolist() == pytest.approx([2960.0, 2975.0, 2990.0])
    assert df["prev_close"].tolist() == pytest.approx([2910.0, 2960.0, 2975.0])
    assert len(fake_bs.queries) == 1
    query = fake_bs.queries[0]
    assert query["code"] == "sh.000001"
    assert query["start_date"] == "2024-01-01"
    assert query["end_date"] == "2024-01-31"
    assert query["frequency"] == "d"
    assert query["adjustflag"] == "3"  # 指数不复权
    requested = query["fields"].split(",")
    assert {"date", "open", "high", "low", "close", "preclose", "volume"} <= set(requested)
    assert "isST" not in requested

    # baostock 失败 -> akshare stock_zh_index_daily_em(symbol="sh000001")，并裁剪到请求区间
    monkeypatch.setattr(sources, "_load_baostock", _exploding_loader("baostock 不可用"))
    fake_ak = _FakeAkShare({"stock_zh_index_daily_em": _ak_index_frame()})
    monkeypatch.setattr(sources, "_load_akshare", lambda: fake_ak)

    df2 = sources.fetch_index_daily("sh000001", "20240101", "20240131")

    assert fake_ak.calls_to("stock_zh_index_daily_em") == [{"symbol": "sh000001"}]
    assert (df2["source"] == "akshare").all()
    assert len(df2) == 3
    assert df2["date"].tolist() == [
        pd.Timestamp("2024-01-02"),
        pd.Timestamp("2024-01-03"),
        pd.Timestamp("2024-01-04"),
    ]
    assert df2["close"].tolist() == pytest.approx([2960.0, 2975.0, 2990.0])
    assert pd.isna(df2["prev_close"].iloc[0])
    assert df2["prev_close"].iloc[1:].tolist() == pytest.approx([2960.0, 2975.0])
    assert df2["is_st"].dtype == bool
    assert not df2["is_st"].any()
    assert (df2["snapshot_date"] == pd.Timestamp(fixed_today)).all()

    # akshare 指数在请求区间内无数据 -> 视为该源失败，两路都失败则点名两源
    with pytest.raises(ValueError) as excinfo:
        sources.fetch_index_daily("sh000001", "20250101", "20250131")
    message = str(excinfo.value)
    assert message.startswith("所有数据源均失败")
    assert "baostock" in message and "akshare" in message and "无数据" in message


def test_fetch_index_daily_requires_explicit_exchange_prefix(no_network):
    for call in (
        lambda: sources.fetch_index_daily("000001", "20240101", "20240131"),
        lambda: sources.fetch_daily("000001", "20240101", "20240131", asset="index"),
        lambda: sources.fetch_index_daily("399001", "20240101", "20240131"),
    ):
        with pytest.raises(ValueError) as excinfo:
            call()
        message = str(excinfo.value)
        assert "指数" in message and "sh" in message and "sz" in message
        assert "sh000001" in message
    assert no_network == []  # 校验失败不得触网


# --------------------------------------------------------------------------- 日期入参


def test_date_inputs_accept_compact_and_iso(fixed_today, monkeypatch):
    fake_bs = _FakeBaoStock(STOCK_ROWS)
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs)
    monkeypatch.setattr(sources, "_load_akshare", _exploding_loader("不应调用 akshare"))

    sources.fetch_stock_qfq("600000", "2024-01-01", "2024-01-31")
    assert fake_bs.queries[-1]["start_date"] == "2024-01-01"
    assert fake_bs.queries[-1]["end_date"] == "2024-01-31"

    sources.fetch_stock_qfq("600000", "20240101", "2024-01-31")
    assert fake_bs.queries[-1]["start_date"] == "2024-01-01"
    assert fake_bs.queries[-1]["end_date"] == "2024-01-31"

    fake_ak = _FakeAkShare({"stock_zh_a_hist": _ak_stock_frame()})
    monkeypatch.setattr(sources, "_load_baostock", _exploding_loader("baostock 不可用"))
    monkeypatch.setattr(sources, "_load_akshare", lambda: fake_ak)
    sources.fetch_stock_qfq("600000", "2024-01-01", "20240131")
    call = fake_ak.calls_to("stock_zh_a_hist")[-1]
    assert call["start_date"] == "20240101"
    assert call["end_date"] == "20240131"

    for bad in ("2024/01/01", "20241301", "abc", "2024-13-01", ""):
        with pytest.raises(ValueError) as excinfo:
            sources.fetch_stock_qfq("600000", bad, "20240131")
        assert "日期" in str(excinfo.value)

    with pytest.raises(ValueError) as excinfo:
        sources.fetch_daily("600000", "20240131", "20240101")
    assert "区间" in str(excinfo.value)


# --------------------------------------------------------------------------- fetch_daily 资产识别 / 源选择


def test_fetch_daily_asset_inference_and_unknown_raises(fixed_today, monkeypatch):
    fake_bs = _FakeBaoStock(STOCK_ROWS)
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs)
    fake_ak = _FakeAkShare(
        {"fund_etf_hist_em": _ak_etf_frame(), "stock_zh_a_hist": _ak_stock_frame()}
    )
    monkeypatch.setattr(sources, "_load_akshare", lambda: fake_ak)

    # 510300 -> ETF（只走 akshare fund_etf_hist_em，不碰 baostock）
    etf = sources.fetch_daily("510300", "20240101", "20240105")
    assert (etf["source"] == "akshare").all()
    assert etf["close"].tolist() == pytest.approx([4.05, 4.15, 4.25])
    assert [c["symbol"] for c in fake_ak.calls_to("fund_etf_hist_em")] == ["510300"]
    assert fake_bs.queries == []

    # 600000 -> 股票（baostock 主）
    stock = sources.fetch_daily("600000", "20240101", "20240105")
    assert (stock["source"] == "baostock").all()
    assert fake_bs.queries[-1]["code"] == "sh.600000"
    assert fake_ak.calls_to("stock_zh_a_hist") == []

    for code, baostock_code in (
        ("000001", "sz.000001"),
        ("300750", "sz.300750"),
        ("688981", "sh.688981"),
        ("830799", "sz.830799"),
        ("430047", "sz.430047"),
    ):
        sources.fetch_daily(code, "20240101", "20240105")
        assert fake_bs.queries[-1]["code"] == baostock_code

    # 15 开头 -> ETF（159915 深市）
    sources.fetch_daily("159915", "20240101", "20240105")
    assert [c["symbol"] for c in fake_ak.calls_to("fund_etf_hist_em")] == ["510300", "159915"]

    # 6 位数字但既非 ETF 也非股票前缀 -> 提示显式传 asset
    with pytest.raises(ValueError) as excinfo:
        sources.fetch_daily("110000", "20240101", "20240131")
    message = str(excinfo.value)
    assert "110000" in message and "asset" in message

    # 非法代码
    with pytest.raises(ValueError) as excinfo:
        sources.fetch_daily("abcdef", "20240101", "20240131", asset="auto")
    assert "abcdef" in str(excinfo.value)

    # 未知资产类型
    with pytest.raises(ValueError) as excinfo:
        sources.fetch_daily("600000", "20240101", "20240131", asset="bond")
    assert "bond" in str(excinfo.value)


def test_fetch_daily_source_restrictions(fixed_today, monkeypatch):
    bs_calls: list[str] = []
    monkeypatch.setattr(sources, "_load_baostock", _exploding_loader("baostock 不可用", bs_calls))
    fake_ak = _FakeAkShare({"stock_zh_a_hist": _ak_stock_frame()})
    monkeypatch.setattr(sources, "_load_akshare", lambda: fake_ak)

    # ETF + baostock -> ValueError 明说不支持，且不触网
    with pytest.raises(ValueError) as excinfo:
        sources.fetch_daily("510300", "20240101", "20240105", source="baostock")
    message = str(excinfo.value)
    assert "baostock" in message and "ETF" in message and "不支持" in message
    assert bs_calls == [] and fake_ak.calls == []

    # source="akshare" 只用 akshare：即使 baostock 可用也不调用它
    fake_bs = _FakeBaoStock(STOCK_ROWS)
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs)
    df = sources.fetch_daily("600000", "20240101", "20240105", source="akshare")
    assert (df["source"] == "akshare").all()
    assert fake_bs.queries == []
    assert len(fake_ak.calls_to("stock_zh_a_hist")) == 1

    # source="baostock" 只用 baostock：失败不回退 akshare，消息只点名 baostock
    monkeypatch.setattr(sources, "_load_baostock", _exploding_loader("baostock 拒绝登录"))
    before = len(fake_ak.calls_to("stock_zh_a_hist"))
    with pytest.raises(ValueError) as excinfo:
        sources.fetch_daily("600000", "20240101", "20240105", source="baostock")
    message = str(excinfo.value)
    assert message.startswith("所有数据源均失败")
    assert "baostock" in message and "baostock 拒绝登录" in message
    assert "akshare" not in message
    assert len(fake_ak.calls_to("stock_zh_a_hist")) == before

    # 未知 source
    with pytest.raises(ValueError) as excinfo:
        sources.fetch_daily("600000", "20240101", "20240131", source="wind")
    message = str(excinfo.value)
    assert "wind" in message and "cache" in message


# --------------------------------------------------------------------------- 缓存


def test_fetch_daily_cache_hit_refresh_and_miss(fixed_today, monkeypatch, tmp_path):
    cache_dir = tmp_path / "cache"
    rows_full = _bdate_rows("2024-01-02", "2024-12-31")
    fake_bs = _FakeBaoStock(rows_full)
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs)
    monkeypatch.setattr(sources, "_load_akshare", _exploding_loader("不应回退 akshare"))

    # 首次：抓取并写 CSV 缓存
    df1 = sources.fetch_daily("600000", "20240101", "20241231", cache_dir=cache_dir)
    cache_file = cache_dir / "stock" / "sh600000.csv"
    assert cache_file.is_file()
    assert len(fake_bs.queries) == 1
    assert len(df1) == len(rows_full)
    cached_raw = pd.read_csv(cache_file)
    assert list(cached_raw.columns) == EXPECTED_COLUMNS
    assert len(cached_raw) == len(rows_full)

    # 第二次：命中缓存，完全不联网；snapshot_date 保留缓存中的快照日（不是新的 today）
    offline_calls: list[str] = []
    monkeypatch.setattr(sources, "_load_baostock", _exploding_loader("命中缓存不应联网", offline_calls))
    later_today = dt.date(2026, 12, 25)
    monkeypatch.setattr(sources, "_today", lambda: later_today)
    df2 = sources.fetch_daily("600000", "20240101", "20241231", cache_dir=cache_dir)
    assert offline_calls == []
    pd.testing.assert_frame_equal(df2, df1)
    assert (df2["snapshot_date"] == pd.Timestamp(fixed_today)).all()

    # refresh=True：跳过读缓存直接重抓并覆盖写
    rows_refreshed = _bdate_rows("2024-01-02", "2024-12-31", base=20.0)
    fake_bs_refresh = _FakeBaoStock(rows_refreshed)
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs_refresh)
    df3 = sources.fetch_daily("600000", "20240101", "20241231", cache_dir=cache_dir, refresh=True)
    assert len(fake_bs_refresh.queries) == 1
    assert df1["close"].iloc[0] == pytest.approx(10.0)
    assert df3["close"].iloc[0] == pytest.approx(20.0)
    assert (df3["snapshot_date"] == pd.Timestamp(later_today)).all()
    assert pd.read_csv(cache_file)["close"].iloc[0] == pytest.approx(20.0)

    # 缓存只覆盖半段：未命中 -> 重抓并覆盖写整段
    partial_dir = tmp_path / "partial"
    monkeypatch.setattr(sources, "_today", lambda: fixed_today)
    fake_bs_partial = _FakeBaoStock(_bdate_rows("2024-01-02", "2024-06-28"))
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs_partial)
    df_half = sources.fetch_daily("600000", "20240101", "20240630", cache_dir=partial_dir)
    partial_file = partial_dir / "stock" / "sh600000.csv"
    assert len(fake_bs_partial.queries) == 1
    h1_rows = len(pd.bdate_range("2024-01-02", "2024-06-28"))
    assert len(pd.read_csv(partial_file)) == len(df_half) == h1_rows

    fake_bs_full = _FakeBaoStock(rows_full)
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs_full)
    df_all = sources.fetch_daily("600000", "20240101", "20241231", cache_dir=partial_dir)
    assert len(fake_bs_full.queries) == 1  # 半段缓存不算命中 -> 重抓
    assert len(df_all) == len(rows_full)
    assert df_all["date"].iloc[-1] == pd.Timestamp("2024-12-31")
    overwritten = pd.read_csv(partial_file)
    assert len(overwritten) == len(rows_full)
    assert overwritten["date"].iloc[-1] == "2024-12-31"

    # 覆盖后的整段缓存对更短区间命中，并按请求区间裁剪（不联网）
    offline_half: list[str] = []
    monkeypatch.setattr(sources, "_load_baostock", _exploding_loader("整段缓存应命中", offline_half))
    df_half_hit = sources.fetch_daily("600000", "20240101", "20240630", cache_dir=partial_dir)
    assert offline_half == []
    assert len(df_half_hit) == len(pd.bdate_range("2024-01-02", "2024-06-28"))
    assert df_half_hit["date"].iloc[-1] == pd.Timestamp("2024-06-28")


def test_cache_paths_per_asset(fixed_today, monkeypatch, tmp_path):
    cache_dir = tmp_path / "data" / "cache"
    fake_bs = _FakeBaoStock(STOCK_ROWS)
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs)
    fake_ak = _FakeAkShare(
        {"fund_etf_hist_em": _ak_etf_frame(), "stock_zh_index_daily_em": _ak_index_frame()}
    )
    monkeypatch.setattr(sources, "_load_akshare", lambda: fake_ak)

    sources.fetch_daily("600000", "20240101", "20240105", cache_dir=cache_dir)
    sources.fetch_daily("510300", "20240101", "20240105", cache_dir=cache_dir)
    sources.fetch_daily("sh000001", "20240101", "20240105", asset="index", cache_dir=cache_dir)

    assert (cache_dir / "stock" / "sh600000.csv").is_file()
    assert (cache_dir / "etf" / "sh510300.csv").is_file()
    assert (cache_dir / "index" / "sh000001.csv").is_file()
    assert sorted(p.name for p in cache_dir.rglob("*.csv")) == [
        "sh000001.csv",
        "sh510300.csv",
        "sh600000.csv",
    ]

    # cache_dir=None 不读写缓存
    sources.fetch_daily("000001", "20240101", "20240105", cache_dir=None)
    assert list(tmp_path.rglob("sz000001.csv")) == []


def test_cache_missing_columns_triggers_refetch(fixed_today, monkeypatch, tmp_path):
    cache_dir = tmp_path / "cache"
    cache_file = cache_dir / "stock" / "sh600000.csv"
    cache_file.parent.mkdir(parents=True)
    stale = pd.DataFrame(
        {
            "date": ["2024-01-02", "2024-01-03"],
            "open": [1.0, 1.0],
            "high": [1.0, 1.0],
            "low": [1.0, 1.0],
            "close": [1.0, 1.0],
            "volume": [1, 1],
            "prev_close": [1.0, 1.0],
            "source": ["baostock", "baostock"],
            "snapshot_date": ["2024-01-01", "2024-01-01"],
            "adjust_available": [True, True],
        }
    )  # 缺 is_st 列
    stale.to_csv(cache_file, index=False)

    fake_bs = _FakeBaoStock(STOCK_ROWS)
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs)
    monkeypatch.setattr(sources, "_load_akshare", _exploding_loader("不应回退 akshare"))

    df = sources.fetch_daily("600000", "20240101", "20240104", cache_dir=cache_dir)

    assert len(fake_bs.queries) == 1
    assert list(pd.read_csv(cache_file).columns) == EXPECTED_COLUMNS
    assert len(df) == 3
    assert df["is_st"].tolist() == [False, True, False]

    # source="cache" 遇到缺列缓存 -> ValueError 点名缺失列
    stale.to_csv(cache_file, index=False)
    with pytest.raises(ValueError) as excinfo:
        sources.fetch_daily("600000", "20240101", "20240104", source="cache", cache_dir=cache_dir)
    assert "is_st" in str(excinfo.value)


def test_corrupt_cache_triggers_refetch(fixed_today, monkeypatch, tmp_path):
    cache_dir = tmp_path / "cache"
    cache_file = cache_dir / "stock" / "sh600000.csv"
    cache_file.parent.mkdir(parents=True)
    cache_file.write_text("not,a,valid,cache\n1,2,3,4\n", encoding="utf-8")

    fake_bs = _FakeBaoStock(STOCK_ROWS)
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs)
    monkeypatch.setattr(sources, "_load_akshare", _exploding_loader("不应回退 akshare"))

    df = sources.fetch_daily("600000", "20240101", "20240105", cache_dir=cache_dir)
    assert len(fake_bs.queries) == 1
    assert len(df) == 3
    assert list(pd.read_csv(cache_file).columns) == EXPECTED_COLUMNS

    # 列齐全但数值列损坏（close 非数值）-> 视为不命中并重抓覆盖
    broken = df.copy()
    broken["close"] = "abc"
    broken.to_csv(cache_file, index=False)
    fake_bs2 = _FakeBaoStock(STOCK_ROWS)
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs2)
    df2 = sources.fetch_daily("600000", "20240101", "20240105", cache_dir=cache_dir)
    assert len(fake_bs2.queries) == 1
    assert df2["close"].tolist() == pytest.approx([10.2, 10.5, 10.9])

    # 同样的损坏文件在 source="cache" 下 -> ValueError
    broken.to_csv(cache_file, index=False)
    with pytest.raises(ValueError) as excinfo:
        sources.fetch_daily("600000", "20240101", "20240105", source="cache", cache_dir=cache_dir)
    assert "缓存" in str(excinfo.value)


def test_tolerance_covered_cache_with_empty_slice_refetches(fixed_today, monkeypatch, tmp_path):
    cache_dir = tmp_path / "cache"
    fake_bs = _FakeBaoStock(STOCK_ROWS)  # 2024-01-02 ~ 2024-01-04
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs)
    monkeypatch.setattr(sources, "_load_akshare", _exploding_loader("不应回退 akshare"))
    sources.fetch_daily("600000", "20240101", "20240105", cache_dir=cache_dir)

    # 请求 01-08~01-10：旧缓存落在 7 天容差内但裁剪后为空，不得返回空表
    offline_calls: list[str] = []
    monkeypatch.setattr(sources, "_load_baostock", _exploding_loader("不应联网", offline_calls))
    with pytest.raises(ValueError) as excinfo:
        sources.fetch_daily("600000", "20240108", "20240110", source="cache", cache_dir=cache_dir)
    message = str(excinfo.value)
    assert "2024-01-08" in message and "2024-01-10" in message
    assert offline_calls == []

    late_rows = [
        _bs_row("2024-01-08", "11.00", "11.50", "10.90", "11.20", "11.00", "1000"),
        _bs_row("2024-01-09", "11.20", "11.60", "11.10", "11.40", "11.20", "1100"),
        _bs_row("2024-01-10", "11.40", "11.80", "11.30", "11.60", "11.40", "1200"),
    ]
    fake_bs_late = _FakeBaoStock(late_rows)
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs_late)
    df = sources.fetch_daily("600000", "20240108", "20240110", cache_dir=cache_dir)
    assert len(fake_bs_late.queries) == 1  # 触发重抓
    assert df["date"].tolist() == [
        pd.Timestamp("2024-01-08"),
        pd.Timestamp("2024-01-09"),
        pd.Timestamp("2024-01-10"),
    ]
    assert len(pd.read_csv(cache_dir / "stock" / "sh600000.csv")) == 3


def test_fetch_daily_coverage_shortfall_raises(fixed_today, monkeypatch, tmp_path):
    cache_dir = tmp_path / "cache"
    short_rows = _bdate_rows("2024-01-02", "2024-06-28")
    fake_bs = _FakeBaoStock(short_rows)
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs)
    monkeypatch.setattr(sources, "_load_akshare", _exploding_loader("覆盖不足不应回退 akshare"))

    with pytest.raises(ValueError) as excinfo:
        sources.fetch_daily("600000", "20240101", "20241231", cache_dir=cache_dir)

    message = str(excinfo.value)
    assert "2024-01-01" in message and "2024-12-31" in message  # 请求区间
    assert "2024-06-28" in message  # 实际末日
    assert "baostock" in message  # 附源名
    assert "akshare" not in message  # 覆盖不足是数据问题，不做跨源回退
    assert len(fake_bs.queries) == 1
    assert not (cache_dir / "stock" / "sh600000.csv").exists()  # 校验失败不写缓存

    df = sources.fetch_daily("600000", "20240101", "20241231", cache_dir=cache_dir, validate=False)
    assert len(df) == len(short_rows)
    assert df["date"].iloc[-1] == pd.Timestamp("2024-06-28")
    assert (cache_dir / "stock" / "sh600000.csv").is_file()  # validate=False 允许落缓存


def test_fetch_daily_source_cache_missing_raises(fixed_today, monkeypatch, tmp_path):
    cache_dir = tmp_path / "cache"
    loaders_called: list[str] = []
    monkeypatch.setattr(
        sources, "_load_baostock", _exploding_loader("source='cache' 不应联网", loaders_called)
    )
    monkeypatch.setattr(
        sources, "_load_akshare", _exploding_loader("source='cache' 不应联网", loaders_called)
    )

    # 1) 缓存文件不存在
    with pytest.raises(ValueError) as excinfo:
        sources.fetch_daily("600000", "20240101", "20241231", source="cache", cache_dir=cache_dir)
    message = str(excinfo.value)
    assert "缓存" in message and "sh600000.csv" in message

    # 2) cache_dir=None：没有缓存可读
    with pytest.raises(ValueError) as excinfo:
        sources.fetch_daily("600000", "20240101", "20241231", source="cache")
    assert "cache_dir" in str(excinfo.value)

    # 3) refresh=True 与 source="cache" 矛盾
    with pytest.raises(ValueError) as excinfo:
        sources.fetch_daily(
            "600000", "20240101", "20241231", source="cache", cache_dir=cache_dir, refresh=True
        )
    assert "refresh" in str(excinfo.value)

    # 4) 缓存只覆盖半段 -> 不满足请求区间
    cache_file = cache_dir / "stock" / "sh600000.csv"
    fake_bs = _FakeBaoStock(_bdate_rows("2024-01-02", "2024-06-28"))
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs)
    sources.fetch_daily("600000", "20240101", "20240630", cache_dir=cache_dir)  # 正常写出半段缓存
    assert cache_file.is_file()
    monkeypatch.setattr(
        sources, "_load_baostock", _exploding_loader("source='cache' 不应联网", loaders_called)
    )

    with pytest.raises(ValueError) as excinfo:
        sources.fetch_daily("600000", "20240101", "20241231", source="cache", cache_dir=cache_dir)
    message = str(excinfo.value)
    assert "2024-01-01" in message and "2024-12-31" in message and "2024-06-28" in message

    # 5) 缓存文件为空/损坏
    cache_file.write_text("", encoding="utf-8")
    with pytest.raises(ValueError) as excinfo:
        sources.fetch_daily("600000", "20240101", "20240630", source="cache", cache_dir=cache_dir)
    assert "sh600000.csv" in str(excinfo.value)

    assert loaders_called == []  # 以上所有失败路径都不得联网


def test_fetch_daily_source_cache_hit_success(fixed_today, monkeypatch, tmp_path):
    cache_dir = tmp_path / "cache"
    rows = _bdate_rows("2024-01-02", "2024-12-31")
    fake_bs = _FakeBaoStock(rows)
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs)
    monkeypatch.setattr(sources, "_load_akshare", _exploding_loader("不应回退 akshare"))
    fresh = sources.fetch_daily("600000", "20240101", "20241231", cache_dir=cache_dir)

    offline_calls: list[str] = []
    monkeypatch.setattr(
        sources, "_load_baostock", _exploding_loader("source='cache' 不应联网", offline_calls)
    )
    monkeypatch.setattr(
        sources, "_load_akshare", _exploding_loader("source='cache' 不应联网", offline_calls)
    )
    monkeypatch.setattr(sources, "_today", lambda: dt.date(2027, 1, 5))

    cached = sources.fetch_daily(
        "600000", "20240101", "20240630", source="cache", cache_dir=cache_dir
    )

    assert offline_calls == []
    h1 = pd.bdate_range("2024-01-02", "2024-06-28")
    assert len(cached) == len(h1)
    assert list(cached.columns) == EXPECTED_COLUMNS
    assert list(cached.index) == list(range(len(h1)))
    assert cached["date"].iloc[0] == pd.Timestamp("2024-01-02")
    assert cached["date"].iloc[-1] == pd.Timestamp("2024-06-28")  # 按请求区间裁剪
    assert (cached["source"] == "baostock").all()
    assert (cached["snapshot_date"] == pd.Timestamp(fixed_today)).all()  # 保留缓存快照日
    expected = fresh.loc[fresh["date"] <= pd.Timestamp("2024-06-30")].reset_index(drop=True)
    pd.testing.assert_frame_equal(cached, expected)


def test_baostock_suspended_blank_volume_becomes_zero(fixed_today, monkeypatch):
    """真实 baostock 停牌日（tradestatus=0）volume 为空串：应记为 0.0 而非 NaN。"""
    rows = [
        _bs_row("2024-01-02", "10.00", "10.50", "9.90", "10.20", "10.00", "1000", is_st="0"),
        _bs_row("2024-01-03", "10.20", "10.20", "10.20", "10.20", "10.20", "", is_st="0"),
        _bs_row("2024-01-04", "10.60", "11.00", "10.40", "10.90", "10.50", "3000", is_st="0"),
    ]
    fake_bs = _FakeBaoStock(rows)
    monkeypatch.setattr(sources, "_load_baostock", lambda: fake_bs)
    akshare_calls: list[str] = []
    monkeypatch.setattr(
        sources,
        "_load_akshare",
        _exploding_loader("停牌空串应就地容错，不应回退 akshare", akshare_calls),
    )

    df = sources.fetch_stock_qfq("600000", "20240101", "20240131")

    assert akshare_calls == []
    assert (df["source"] == "baostock").all()
    assert df["volume"].tolist() == pytest.approx([1000.0, 0.0, 3000.0])
    assert not df["volume"].isna().any()
    assert df["close"].tolist() == pytest.approx([10.20, 10.20, 10.90])
