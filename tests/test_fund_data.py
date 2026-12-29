"""bubble.fund_data 的离线单元测试（阶段 3 / Task 2）。

全程不联网：baostock 通过 monkeypatch ``bubble.fund_data._load_baostock`` 注入
fake；缓存与现金收益文件全部写在 ``tmp_path``，不读写真实的
``data/cache/etf_bs`` 或 ``data/derived/cash_yield.csv``。

覆盖：
  - ``fetch_etf_qfq_baostock``：字段映射（按列名而非位置）、baostock qfq 原值保留、
    ``prev_close=preclose``、空 volume→0.0、停牌行、代码/日期归一化、输出列与 dtype；
  - 缓存：命中不联网并保留 snapshot_date、按请求区间裁剪、**精确端点覆盖**（差 1 天
    也不命中）、``refresh=True``、缺列/来源混杂/内容损坏视为未命中、``cache_dir=None``；
  - 校验与错误：新抓取覆盖 7 天容差、重复日期、非法 OHLC/成交量/成交额/tradestatus、
    空结果、登录/查询/loader 失败有限重试后抛 ValueError（点名代码/区间/来源）；
  - 分页：baostock 每页 2000 行；第 2 页首次失败（非静默 error_code / 静默截断
    error_code 仍为 "0"）应有限重试并拿全；持续失败最终 ValueError、不落缓存；
  - ``load_cash_yield`` / ``CashYield``：真实文件、缺失/空文件 fallback、daily_yield
    年化、**精确日期查询（缺失即 ValueError，不沿用旧值）**、稀疏文件缺口检测、
    非法文件 ValueError、fallback 参数校验。
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import inspect
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from bubble import fund_data

EXPECTED_COLUMNS = [
    "date",
    "open",
    "high",
    "low",
    "close",
    "prev_close",
    "volume",
    "amount",
    "tradestatus",
    "source",
    "snapshot_date",
]
REQUESTED_FIELDS = "date,open,high,low,close,preclose,volume,amount,tradestatus"
FIXED_TODAY = dt.date(2026, 12, 21)
LATER_TODAY = dt.date(2026, 12, 25)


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
    """最小 baostock 替身，记录 login/logout/query 调用。

    ``rows`` 是 raw baostock 字段 dict 列表；``result_fields`` 可指定结果集返回的
    列顺序（可乱序、可含多余列），用于证明实现按列名映射而不是按位置。
    """

    def __init__(
        self,
        rows=None,
        *,
        result_fields=None,
        login_error=None,
        query_error=None,
        logout_raises=False,
        fail_first_login=False,
        fail_first_query=False,
        truncate_queries=0,
    ):
        self.rows = list(rows or [])
        self.result_fields = None if result_fields is None else list(result_fields)
        self.login_error = login_error
        self.query_error = query_error
        self.logout_raises = logout_raises
        self.fail_first_login = fail_first_login
        self.fail_first_query = fail_first_query
        # 前 N 次查询模拟“静默截断”：只返回前 1/4 行、error_code 仍为 "0"、
        # 且结果集没有分页元数据（没有 data/per_page_count 属性）。
        self.truncate_queries = truncate_queries
        self.login_calls = 0
        self.logout_calls = 0
        self.queries: list[dict] = []

    def login(self):
        self.login_calls += 1
        if self.login_error is not None:
            return SimpleNamespace(error_code="10001001", error_msg=self.login_error)
        if self.fail_first_login and self.login_calls == 1:
            return SimpleNamespace(error_code="10001001", error_msg="首次登录失败")
        return SimpleNamespace(error_code="0", error_msg="success")

    def logout(self):
        self.logout_calls += 1
        if self.logout_raises:
            raise ConnectionError("logout failed")
        return SimpleNamespace(error_code="0", error_msg="success")

    def query_history_k_data_plus(self, **kwargs):
        self.queries.append(dict(kwargs))
        if self.query_error is not None:
            return SimpleNamespace(
                error_code="10002007", error_msg=self.query_error, fields=[]
            )
        if self.fail_first_query and len(self.queries) == 1:
            return SimpleNamespace(
                error_code="10002001", error_msg="首次查询失败", fields=[]
            )
        fields = (
            list(self.result_fields)
            if self.result_fields is not None
            else kwargs["fields"].split(",")
        )
        rows = [[str(row.get(field, "")) for field in fields] for row in self.rows]
        if len(self.queries) <= self.truncate_queries:
            rows = rows[: max(1, len(rows) // 4)]
        return _FakeResultSet(fields, rows)


class _PaginatedResultSet:
    """模拟 baostock ``ResultData`` 的分页语义（每页 ``page_size`` 行，末页不足一页结束）。

    ``fail_page``（1 起）在首次到达该页时模拟翻页失败：``silent=True`` 时只返回 False
    且 ``error_code`` 保持 ``"0"``（静默截断）；``silent=False`` 时写入 error_code/
    error_msg（非静默翻页失败）。两种都必须被 ``_check_pagination_complete`` 识别并重试。
    """

    def __init__(self, fields, pages, *, page_size, fail_page=None, silent=False):
        self.fields = list(fields)
        self.error_code = "0"
        self.error_msg = ""
        self.per_page_count = str(page_size)
        self._pages = [[list(row) for row in page] for page in pages]
        self._page_size = page_size
        self._page_index = 0
        self.data = list(self._pages[0]) if self._pages else []
        self.cur_row_num = 0
        self.cur_page_num = "1"
        self.fail_page = fail_page
        self.silent = silent

    def next(self):
        if self.cur_row_num < len(self.data):
            return True
        # 当前页未满 -> 正常结束；满页 -> 必须请求下一页
        if len(self.data) != self._page_size:
            return False
        next_index = self._page_index + 1
        if self.fail_page is not None and (next_index + 1) == self.fail_page:
            if not self.silent:
                self.error_code = "10002007"
                self.error_msg = "翻页查询失败（服务器繁忙）"
            return False
        if next_index >= len(self._pages):
            # 真实 baostock 正常结束：请求下一页得到空页，data 清空、页码前进
            self.data = []
            self.cur_row_num = 0
            self.cur_page_num = str(next_index + 1)
            return False
        self._page_index = next_index
        self.data = list(self._pages[next_index])
        self.cur_row_num = 0
        self.cur_page_num = str(next_index + 1)
        return bool(self.data)

    def get_row_data(self):
        row = self.data[self.cur_row_num]
        self.cur_row_num += 1
        return row


class _FakePaginatedBaoStock:
    """分页版 baostock 替身：把 rows 按 ``page_size`` 切页；可模拟第 2 页首次失败。"""

    def __init__(
        self, rows, *, page_size, fail_page=None, silent=False, fail_first_only=True
    ):
        self.rows = list(rows)
        self.page_size = page_size
        self.fail_page = fail_page
        self.silent = silent
        self.fail_first_only = fail_first_only
        self.login_calls = 0
        self.logout_calls = 0
        self.queries: list[dict] = []

    def login(self):
        self.login_calls += 1
        return SimpleNamespace(error_code="0", error_msg="success")

    def logout(self):
        self.logout_calls += 1
        return SimpleNamespace(error_code="0", error_msg="success")

    def query_history_k_data_plus(self, **kwargs):
        self.queries.append(dict(kwargs))
        attempt = len(self.queries)
        fields = kwargs["fields"].split(",")
        all_rows = [
            [str(row.get(field, "")) for field in fields] for row in self.rows
        ]
        pages = [
            all_rows[index : index + self.page_size]
            for index in range(0, len(all_rows), self.page_size)
        ]
        fail_page = self.fail_page
        if fail_page is not None and self.fail_first_only and attempt > 1:
            fail_page = None
        return _PaginatedResultSet(
            fields,
            pages,
            page_size=self.page_size,
            fail_page=fail_page,
            silent=self.silent,
        )


def _exploding_loader(message: str, calls: list[str] | None = None):
    """构造必抛错的 loader；``calls`` 记录每次尝试，用于证明/观察是否触网。"""

    def _loader():
        if calls is not None:
            calls.append(message)
        raise ConnectionError(message)

    return _loader


def _install(monkeypatch, fake) -> None:
    monkeypatch.setattr(fund_data, "_load_baostock", lambda: fake)


def _install_exploding(monkeypatch, message="不应调用 baostock") -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr(fund_data, "_load_baostock", _exploding_loader(message, calls))
    return calls


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    """固定 snapshot_date 的“今天”；需要更晚日期时测试内再 monkeypatch。"""
    today = FIXED_TODAY
    monkeypatch.setattr(fund_data, "_today", lambda: today)
    return today


@pytest.fixture(autouse=True)
def sleep_calls(monkeypatch):
    """重试退避不真正 sleep；返回调用记录供断言。"""
    calls: list[float] = []

    def _fake_sleep(seconds: float) -> None:
        calls.append(seconds)

    monkeypatch.setattr(fund_data, "_sleep", _fake_sleep)
    return calls


# --------------------------------------------------------------------------- 数据构造


def _row(
    date,
    *,
    open_,
    high,
    low,
    close,
    preclose,
    volume="1000",
    amount="1000000.0",
    tradestatus="1",
):
    """baostock raw 字段名的一行。"""
    return {
        "date": date,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "preclose": preclose,
        "volume": volume,
        "amount": amount,
        "tradestatus": tradestatus,
    }


# 4 个交易日：2024-01-02 ~ 2024-01-05；第 3 行（01-04）为停牌：空 volume、价格均等于前收。
ETF_ROWS = [
    _row(
        "2024-01-02",
        open_="3.9012",
        high="3.9876",
        low="3.8901",
        close="3.9567",
        preclose="3.9000",
        volume="1000",
        amount="3956700.0",
        tradestatus="1",
    ),
    _row(
        "2024-01-03",
        open_="3.9600",
        high="4.0123",
        low="3.9500",
        close="4.0011",
        preclose="3.9567",
        volume="2000",
        amount="8002200.0",
        tradestatus="1",
    ),
    _row(
        "2024-01-04",
        open_="4.0011",
        high="4.0011",
        low="4.0011",
        close="4.0011",
        preclose="4.0011",
        volume="",
        amount="0",
        tradestatus="0",
    ),
    _row(
        "2024-01-05",
        open_="4.0100",
        high="4.0500",
        low="4.0000",
        close="4.0300",
        preclose="4.0011",
        volume="3000",
        amount="12090000.0",
        tradestatus="1",
    ),
]

DATES_0102_0105 = [
    pd.Timestamp("2024-01-02"),
    pd.Timestamp("2024-01-03"),
    pd.Timestamp("2024-01-04"),
    pd.Timestamp("2024-01-05"),
]


def _bdate_rows(start: str, end: str, *, base: float = 10.0) -> list[dict[str, str]]:
    """按工作日生成 baostock 风格行；preclose 恰为上一行 close（首行低 0.05）。"""
    rows: list[dict[str, str]] = []
    for i, ts in enumerate(pd.bdate_range(start, end)):
        close = round(base + i * 0.05, 4)
        prev = round(close - 0.05, 4)
        rows.append(
            _row(
                ts.strftime("%Y-%m-%d"),
                open_=f"{prev + 0.01:.4f}",
                high=f"{close + 0.08:.4f}",
                low=f"{prev - 0.02:.4f}",
                close=f"{close:.4f}",
                preclose=f"{prev:.4f}",
                volume=str(1000 + i),
                amount=f"{close * (1000 + i) * 100:.2f}",
                tradestatus="1",
            )
        )
    return rows


def _assert_fetch_error(
    excinfo,
    *,
    code: str = "sh.510300",
    start: str = "2024-01-02",
    end: str = "2024-01-05",
) -> None:
    """所有 fetch 失败都应是 ValueError，且点名 baostock 代码、请求区间与来源。"""
    message = str(excinfo.value)
    assert code in message, message
    assert f"{start} ~ {end}" in message, message
    assert "baostock" in message, message


# --------------------------------------------------------------------------- 常量与签名


def test_module_constants_match_contract():
    workspace = Path(__file__).resolve().parent.parent
    assert fund_data.PROJECT_ROOT == workspace
    assert fund_data.DEFAULT_ETF_CACHE_DIR == workspace / "data" / "cache" / "etf_bs"
    assert fund_data.DEFAULT_CASH_YIELD_PATH == (
        workspace / "data" / "derived" / "cash_yield.csv"
    )
    assert fund_data.ETF_COLUMNS == tuple(EXPECTED_COLUMNS)
    assert len(fund_data.ETF_COLUMNS) == 11


def test_fetch_signature_defaults():
    signature = inspect.signature(fund_data.fetch_etf_qfq_baostock)
    assert list(signature.parameters) == ["code", "start", "end", "cache_dir", "refresh"]
    assert signature.parameters["cache_dir"].kind is inspect.Parameter.KEYWORD_ONLY
    assert signature.parameters["cache_dir"].default == fund_data.DEFAULT_ETF_CACHE_DIR
    assert signature.parameters["refresh"].kind is inspect.Parameter.KEYWORD_ONLY
    assert signature.parameters["refresh"].default is False


# --------------------------------------------------------------------------- 字段映射 / 输出契约


def test_fetch_maps_baostock_fields_and_preserves_qfq(monkeypatch, tmp_path):
    fake = _FakeBaoStock(ETF_ROWS)
    _install(monkeypatch, fake)
    cache_dir = tmp_path / "etf_bs"

    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )

    # 输出契约：列顺序、索引、dtype
    assert list(df.columns) == EXPECTED_COLUMNS
    assert list(df.index) == [0, 1, 2, 3]
    assert df["date"].dtype == np.dtype("datetime64[ns]")
    assert df["snapshot_date"].dtype == np.dtype("datetime64[ns]")
    for col in ("open", "high", "low", "close", "prev_close", "volume", "amount"):
        assert df[col].dtype == np.dtype("float64"), col
    assert df["tradestatus"].dtype == np.dtype("int64")
    assert df["tradestatus"].tolist() == [1, 1, 0, 1]
    assert df["source"].tolist() == ["baostock"] * 4
    assert (df["snapshot_date"] == pd.Timestamp(FIXED_TODAY)).all()
    assert df["date"].tolist() == DATES_0102_0105

    # baostock qfq 原值：不取整、不平移、不重算
    assert df["open"].tolist() == pytest.approx([3.9012, 3.9600, 4.0011, 4.0100])
    assert df["high"].tolist() == pytest.approx([3.9876, 4.0123, 4.0011, 4.0500])
    assert df["low"].tolist() == pytest.approx([3.8901, 3.9500, 4.0011, 4.0000])
    assert df["close"].tolist() == pytest.approx([3.9567, 4.0011, 4.0011, 4.0300])
    # prev_close 直接取 preclose（首行是 3.9000，若由 close.shift(1) 派生则会是 NaN）
    assert df["prev_close"].tolist() == pytest.approx(
        [3.9000, 3.9567, 4.0011, 4.0011]
    )
    assert df["volume"].tolist() == pytest.approx([1000.0, 2000.0, 0.0, 3000.0])
    assert df["amount"].tolist() == pytest.approx([3956700.0, 8002200.0, 0.0, 12090000.0])

    # baostock 查询契约：代码归一化、字段逐字、qfq（adjustflag=2）、日频、ISO 日期
    assert fake.queries == [
        {
            "code": "sh.510300",
            "fields": REQUESTED_FIELDS,
            "start_date": "2024-01-02",
            "end_date": "2024-01-05",
            "frequency": "d",
            "adjustflag": "2",
        }
    ]
    assert fake.login_calls == 1
    assert fake.logout_calls == 1

    # 缓存文件名 <cache_dir>/<exchange><digits>.csv，列齐全、保留 qfq 值
    cache_file = cache_dir / "sh510300.csv"
    assert cache_file.is_file()
    cached_raw = pd.read_csv(cache_file)
    assert list(cached_raw.columns) == EXPECTED_COLUMNS
    assert len(cached_raw) == 4
    assert cached_raw["close"].iloc[0] == pytest.approx(3.9567)
    assert cached_raw["prev_close"].iloc[0] == pytest.approx(3.9000)


def test_fetch_maps_by_column_name_not_position(monkeypatch, tmp_path):
    # 结果集乱序、带多余列（code）：实现必须按列名取 raw 字段
    result_fields = [
        "tradestatus",
        "close",
        "date",
        "amount",
        "preclose",
        "volume",
        "open",
        "low",
        "high",
        "code",
    ]
    rows = [
        dict(ETF_ROWS[0], code="sh.510300"),
        dict(ETF_ROWS[1], code="sh.510300"),
    ]
    fake = _FakeBaoStock(rows, result_fields=result_fields)
    _install(monkeypatch, fake)

    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-03", cache_dir=tmp_path / "cache"
    )

    assert df["open"].tolist() == pytest.approx([3.9012, 3.9600])
    assert df["high"].tolist() == pytest.approx([3.9876, 4.0123])
    assert df["low"].tolist() == pytest.approx([3.8901, 3.9500])
    assert df["close"].tolist() == pytest.approx([3.9567, 4.0011])
    assert df["prev_close"].tolist() == pytest.approx([3.9000, 3.9567])
    assert df["volume"].tolist() == pytest.approx([1000.0, 2000.0])
    assert df["amount"].tolist() == pytest.approx([3956700.0, 8002200.0])
    assert df["tradestatus"].tolist() == [1, 1]
    assert fake.queries[0]["fields"] == REQUESTED_FIELDS
    assert "code" not in df.columns


@pytest.mark.parametrize("raw_code", ["510300", "sh510300", "sh.510300", "SH510300"])
def test_fetch_normalizes_sh_code_to_baostock_and_cache_name(
    monkeypatch, tmp_path, raw_code
):
    fake = _FakeBaoStock(ETF_ROWS)
    _install(monkeypatch, fake)
    cache_dir = tmp_path / "etf_bs"

    df = fund_data.fetch_etf_qfq_baostock(
        raw_code, "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )

    assert fake.queries[0]["code"] == "sh.510300"
    assert (cache_dir / "sh510300.csv").is_file()
    assert (df["source"] == "baostock").all()


def test_fetch_sz_code_uses_sz_baostock_code_and_cache_name(monkeypatch, tmp_path):
    rows = _bdate_rows("2024-01-02", "2024-01-05")
    fake = _FakeBaoStock(rows)
    _install(monkeypatch, fake)
    cache_dir = tmp_path / "etf_bs"

    df = fund_data.fetch_etf_qfq_baostock(
        "159915", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )

    assert fake.queries[0]["code"] == "sz.159915"
    assert (cache_dir / "sz159915.csv").is_file()
    assert not (cache_dir / "sh159915.csv").exists()
    assert len(df) == 4


@pytest.mark.parametrize("bad_code", ["", "abc", "51030", "5103000", "bj510300", "sh.51030"])
def test_fetch_invalid_code_raises_before_network(monkeypatch, tmp_path, bad_code):
    calls = _install_exploding(monkeypatch)

    with pytest.raises(ValueError):
        fund_data.fetch_etf_qfq_baostock(
            bad_code, "2024-01-02", "2024-01-05", cache_dir=tmp_path / "cache"
        )

    assert calls == []


def test_fetch_accepts_timestamp_and_compact_date_strings_and_sorts(monkeypatch, tmp_path):
    unsorted = [ETF_ROWS[2], ETF_ROWS[0], ETF_ROWS[3], ETF_ROWS[1]]
    fake = _FakeBaoStock(unsorted)
    _install(monkeypatch, fake)

    df = fund_data.fetch_etf_qfq_baostock(
        "510300",
        pd.Timestamp("2024-01-02"),
        pd.Timestamp("2024-01-05"),
        cache_dir=tmp_path / "cache_a",
    )
    assert fake.queries[0]["start_date"] == "2024-01-02"
    assert fake.queries[0]["end_date"] == "2024-01-05"
    assert df["date"].tolist() == DATES_0102_0105
    assert list(df.index) == [0, 1, 2, 3]

    fake_compact = _FakeBaoStock(unsorted)
    _install(monkeypatch, fake_compact)
    df_compact = fund_data.fetch_etf_qfq_baostock(
        "510300", "20240102", "20240105", cache_dir=tmp_path / "cache_b"
    )
    assert fake_compact.queries[0]["start_date"] == "2024-01-02"
    assert fake_compact.queries[0]["end_date"] == "2024-01-05"
    assert df_compact["date"].tolist() == DATES_0102_0105
    assert df_compact["close"].tolist() == pytest.approx([3.9567, 4.0011, 4.0011, 4.0300])


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2024-01-05", "2024-01-02"),  # 倒置
        (pd.Timestamp("2024-01-05"), pd.Timestamp("2024-01-02")),
        ("not-a-date", "2024-01-05"),
        ("2024-01-02", "2024-13-40"),
        ("2024-01-02", ""),
    ],
)
def test_fetch_invalid_or_inverted_range_raises_before_network(
    monkeypatch, tmp_path, start, end
):
    calls = _install_exploding(monkeypatch)

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", start, end, cache_dir=tmp_path / "cache"
        )

    assert "sh.510300" in str(excinfo.value)
    assert calls == []


# --------------------------------------------------------------------------- 空 volume / 停牌 / 缺失值


def test_blank_volume_becomes_zero_and_suspended_row_is_kept(monkeypatch, tmp_path):
    fake = _FakeBaoStock(ETF_ROWS)
    _install(monkeypatch, fake)

    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=tmp_path / "cache"
    )

    suspended = df.iloc[2]
    assert suspended["date"] == pd.Timestamp("2024-01-04")
    assert suspended["tradestatus"] == 0
    assert suspended["volume"] == 0.0
    assert suspended["amount"] == 0.0
    assert suspended["open"] == pytest.approx(4.0011)
    assert suspended["close"] == pytest.approx(4.0011)
    assert np.isfinite(df["volume"]).all()
    assert df["volume"].tolist() == pytest.approx([1000.0, 2000.0, 0.0, 3000.0])


def test_whitespace_volume_is_zero_and_numeric_strings_are_parsed(monkeypatch, tmp_path):
    rows = [
        dict(ETF_ROWS[0], volume="   ", amount="  ", preclose="", tradestatus="1.0"),
        dict(ETF_ROWS[1], volume=" 2000 ", tradestatus=" 1 "),
    ]
    fake = _FakeBaoStock(rows)
    _install(monkeypatch, fake)

    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-03", cache_dir=tmp_path / "cache"
    )

    assert df["volume"].tolist() == pytest.approx([0.0, 2000.0])
    assert df["tradestatus"].tolist() == [1, 1]
    assert pd.isna(df["amount"].iloc[0])
    assert pd.isna(df["prev_close"].iloc[0])
    assert df["prev_close"].iloc[1] == pytest.approx(3.9567)


def test_blank_prev_close_is_preserved_as_nan_not_filled(monkeypatch, tmp_path):
    rows = [
        dict(ETF_ROWS[0], preclose=""),
        dict(ETF_ROWS[1], preclose="3.9567"),
    ]
    fake = _FakeBaoStock(rows)
    _install(monkeypatch, fake)

    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-03", cache_dir=tmp_path / "cache"
    )

    # prev_close=preclose，不静默用前一行 close 补齐，也不补 0
    assert pd.isna(df["prev_close"].iloc[0])
    assert df["prev_close"].iloc[1] == pytest.approx(3.9567)


def test_tradestatus_numeric_strings_become_int_0_1(monkeypatch, tmp_path):
    rows = [
        dict(ETF_ROWS[0], tradestatus="1.0"),
        dict(ETF_ROWS[1], tradestatus="0"),
    ]
    fake = _FakeBaoStock(rows)
    _install(monkeypatch, fake)

    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-03", cache_dir=tmp_path / "cache"
    )

    assert df["tradestatus"].dtype == np.dtype("int64")
    assert df["tradestatus"].tolist() == [1, 0]


# --------------------------------------------------------------------------- 数据校验错误


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("open", ""),
        ("open", "   "),
        ("open", "0"),
        ("open", "-1.5"),
        ("high", "nan"),
        ("high", "-0.01"),
        ("low", "abc"),
        ("low", "0.0"),
        ("close", "inf"),
        ("close", "0"),
        ("close", " "),
    ],
)
def test_invalid_ohlc_raises_value_error_and_does_not_cache(
    monkeypatch, tmp_path, field, value
):
    rows = [dict(row) for row in ETF_ROWS]
    rows[1][field] = value
    fake = _FakeBaoStock(rows)
    _install(monkeypatch, fake)
    cache_dir = tmp_path / "etf_bs"

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
        )

    _assert_fetch_error(excinfo)
    assert field in str(excinfo.value)
    # 校验失败是数据问题，不重试；不写缓存
    assert len(fake.queries) == 1
    assert not (cache_dir / "sh510300.csv").exists()


def test_suspended_row_still_requires_positive_finite_ohlc(monkeypatch, tmp_path):
    rows = [dict(row) for row in ETF_ROWS]
    rows[2].update(open="0", high="0", low="0", close="0")  # 停牌也不能是 0 价
    fake = _FakeBaoStock(rows)
    _install(monkeypatch, fake)
    cache_dir = tmp_path / "etf_bs"

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
        )

    _assert_fetch_error(excinfo)
    assert "close" in str(excinfo.value) or "open" in str(excinfo.value)
    assert not (cache_dir / "sh510300.csv").exists()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("volume", "abc"),
        ("volume", "-1"),
        ("volume", "nan"),
        ("amount", "abc"),
        ("amount", "-5"),
        ("amount", "inf"),
        ("tradestatus", "2"),
        ("tradestatus", "-1"),
        ("tradestatus", ""),
        ("tradestatus", "nan"),
        ("tradestatus", "abc"),
    ],
)
def test_invalid_volume_amount_or_tradestatus_raises(
    monkeypatch, tmp_path, field, value
):
    rows = [dict(row) for row in ETF_ROWS]
    rows[1][field] = value
    fake = _FakeBaoStock(rows)
    _install(monkeypatch, fake)
    cache_dir = tmp_path / "etf_bs"

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
        )

    _assert_fetch_error(excinfo)
    assert field in str(excinfo.value)
    assert len(fake.queries) == 1
    assert not (cache_dir / "sh510300.csv").exists()


@pytest.mark.parametrize("bad_date", ["not-a-date", "", "2024-13-40", "   "])
def test_invalid_raw_date_raises_value_error_without_retry(
    monkeypatch, tmp_path, bad_date
):
    rows = [dict(row) for row in ETF_ROWS]
    rows[1]["date"] = bad_date
    fake = _FakeBaoStock(rows)
    _install(monkeypatch, fake)
    cache_dir = tmp_path / "etf_bs"

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
        )

    _assert_fetch_error(excinfo)
    assert "date" in str(excinfo.value)
    assert len(fake.queries) == 1  # 数据问题不重试
    assert not (cache_dir / "sh510300.csv").exists()


def test_duplicate_dates_raise_without_retry(monkeypatch, tmp_path):
    rows = [ETF_ROWS[0], ETF_ROWS[1], dict(ETF_ROWS[1])]
    fake = _FakeBaoStock(rows)
    _install(monkeypatch, fake)
    cache_dir = tmp_path / "etf_bs"

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-02", "2024-01-03", cache_dir=cache_dir
        )

    _assert_fetch_error(excinfo, start="2024-01-02", end="2024-01-03")
    message = str(excinfo.value)
    assert "重复" in message
    assert "2024-01-03" in message
    assert len(fake.queries) == 1  # 数据问题不重试
    assert not (cache_dir / "sh510300.csv").exists()


@pytest.mark.parametrize(
    "missing", ["date", "open", "preclose", "volume", "amount", "tradestatus"]
)
def test_missing_baostock_raw_column_raises_value_error(
    monkeypatch, tmp_path, missing
):
    result_fields = [f for f in REQUESTED_FIELDS.split(",") if f != missing]
    fake = _FakeBaoStock(ETF_ROWS, result_fields=result_fields)
    _install(monkeypatch, fake)
    cache_dir = tmp_path / "etf_bs"

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
        )

    _assert_fetch_error(excinfo)
    assert missing in str(excinfo.value)
    assert len(fake.queries) == 1
    assert not (cache_dir / "sh510300.csv").exists()


# --------------------------------------------------------------------------- 覆盖校验


def test_coverage_shortfall_at_end_is_retried_then_raises_and_does_not_cache(
    monkeypatch, tmp_path, sleep_calls
):
    # 返回末日比请求终点早超过 7 天：无法区分“源数据确实只到这里”与“分页被截断”，
    # 故在重试循环内有限重试（防静默截断），最终仍是覆盖不足的 ValueError，不写缓存。
    fake = _FakeBaoStock(ETF_ROWS)  # 只有 01-02 ~ 01-05
    _install(monkeypatch, fake)
    cache_dir = tmp_path / "etf_bs"

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-02", "2024-01-31", cache_dir=cache_dir
        )

    _assert_fetch_error(excinfo, end="2024-01-31")
    message = str(excinfo.value)
    assert "覆盖" in message
    assert "截断" in message or "分页" in message
    assert len(fake.queries) == fund_data.RETRIES  # 疑似分页截断 -> 有界重试
    assert len(sleep_calls) == fund_data.RETRIES - 1
    assert fake.logout_calls == fund_data.RETRIES
    assert not (cache_dir / "sh510300.csv").exists()


def test_coverage_shortfall_at_start_raises(monkeypatch, tmp_path):
    fake = _FakeBaoStock(ETF_ROWS)  # 最早 2024-01-02
    _install(monkeypatch, fake)

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2023-12-01", "2024-01-05", cache_dir=tmp_path / "cache"
        )

    _assert_fetch_error(excinfo, start="2023-12-01", end="2024-01-05")
    assert "覆盖" in str(excinfo.value)
    assert len(fake.queries) == 1  # 起点过晚不是分页截断：数据问题不重试


def test_request_range_must_intersect_returned_rows(monkeypatch, tmp_path):
    # 两端都覆盖请求区间，但请求区间中段没有任何行 -> 裁剪后为空，必须硬失败
    rows = [
        _row("2023-12-01", open_="1", high="1", low="1", close="1", preclose="1"),
        _row("2024-03-01", open_="1", high="1", low="1", close="1", preclose="1"),
    ]
    fake = _FakeBaoStock(rows)
    _install(monkeypatch, fake)
    cache_dir = tmp_path / "etf_bs"

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-10", "2024-01-20", cache_dir=cache_dir
        )

    _assert_fetch_error(excinfo, start="2024-01-10", end="2024-01-20")
    assert len(fake.queries) == 1  # 两端都在，仅区间内无行：不重试
    assert not (cache_dir / "sh510300.csv").exists()


def test_holiday_and_weekend_endpoints_within_tolerance_are_accepted(
    monkeypatch, tmp_path
):
    # 请求 2024-01-01（元旦休市）~ 2024-01-07（周日），实际只有 01-02 ~ 01-05；
    # 首尾都在 7 天容差内 -> 接受并返回区间内全部行。
    fake = _FakeBaoStock(ETF_ROWS)
    _install(monkeypatch, fake)

    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-01", "2024-01-07", cache_dir=tmp_path / "cache"
    )

    assert df["date"].tolist() == DATES_0102_0105


def test_coverage_tolerance_boundary_is_seven_days(monkeypatch, tmp_path):
    # 首日 2024-01-02：请求起点 2023-12-26（+7 天 == 01-02）可接受；12-25（+7 天 == 01-01）拒绝
    fake = _FakeBaoStock(ETF_ROWS)
    _install(monkeypatch, fake)

    df_ok = fund_data.fetch_etf_qfq_baostock(
        "510300", "2023-12-26", "2024-01-05", cache_dir=tmp_path / "ok"
    )
    assert df_ok["date"].tolist() == DATES_0102_0105

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2023-12-25", "2024-01-05", cache_dir=tmp_path / "bad"
        )
    _assert_fetch_error(excinfo, start="2023-12-25", end="2024-01-05")
    assert not (tmp_path / "bad" / "sh510300.csv").exists()


def test_fresh_fetch_is_clipped_to_requested_range_and_cache_holds_slice(
    monkeypatch, tmp_path
):
    rows = [
        _row("2023-12-29", open_="3.9", high="3.9", low="3.9", close="3.9", preclose="3.9"),
        *ETF_ROWS,
        _row("2024-01-08", open_="4.2", high="4.2", low="4.2", close="4.2", preclose="4.2"),
    ]
    fake = _FakeBaoStock(rows)
    _install(monkeypatch, fake)
    cache_dir = tmp_path / "etf_bs"

    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )

    assert df["date"].tolist() == DATES_0102_0105
    assert len(pd.read_csv(cache_dir / "sh510300.csv")) == 4
    assert pd.read_csv(cache_dir / "sh510300.csv")["date"].tolist() == [
        "2024-01-02",
        "2024-01-03",
        "2024-01-04",
        "2024-01-05",
    ]


# --------------------------------------------------------------------------- 分页 / 静默截断（baostock 2000 行/页）


PAGINATED_ROWS = _bdate_rows("2024-01-02", "2024-01-09")  # 6 个交易日 -> 3 页（每页 2 行）


def test_paginated_query_collects_all_pages(monkeypatch, tmp_path):
    fake = _FakePaginatedBaoStock(PAGINATED_ROWS, page_size=2)
    _install(monkeypatch, fake)

    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-09", cache_dir=tmp_path / "cache"
    )

    assert len(df) == 6
    assert df["date"].tolist() == list(pd.bdate_range("2024-01-02", "2024-01-09"))
    assert len(fake.queries) == 1


def test_paginated_page2_failure_recovers_on_retry(
    monkeypatch, tmp_path, sleep_calls
):
    # 非静默翻页失败：第 2 页 error_code=10002007；第 1 次尝试只拿到第 1 页，应重试并拿全
    fake = _FakePaginatedBaoStock(
        PAGINATED_ROWS, page_size=2, fail_page=2, silent=False
    )
    _install(monkeypatch, fake)

    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-09", cache_dir=tmp_path / "cache"
    )

    assert len(df) == 6
    assert df["date"].iloc[-1] == pd.Timestamp("2024-01-09")
    assert len(fake.queries) == 2
    assert fake.login_calls == 2
    assert fake.logout_calls == 2
    assert sleep_calls == [fund_data.RETRY_DELAY_SECONDS]


def test_paginated_page2_silent_truncation_recovers_on_retry(
    monkeypatch, tmp_path, sleep_calls
):
    # 静默截断：error_code 仍为 "0"、只返回第 1 页 2 行（末日 01-03 仍在终点 7 天容差内），
    # 日期覆盖兜底发现不了，必须靠“末页仍为满页（2 == per_page_count）却停止翻页”识别。
    fake = _FakePaginatedBaoStock(
        PAGINATED_ROWS, page_size=2, fail_page=2, silent=True
    )
    _install(monkeypatch, fake)

    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-09", cache_dir=tmp_path / "cache"
    )

    assert len(df) == 6
    assert df["date"].iloc[-1] == pd.Timestamp("2024-01-09")
    assert len(fake.queries) == 2
    assert sleep_calls == [fund_data.RETRY_DELAY_SECONDS]


def test_persistent_silent_pagination_truncation_raises_after_bounded_retries(
    monkeypatch, tmp_path, sleep_calls
):
    fake = _FakePaginatedBaoStock(
        PAGINATED_ROWS, page_size=2, fail_page=2, silent=True, fail_first_only=False
    )
    _install(monkeypatch, fake)
    cache_dir = tmp_path / "etf_bs"

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-02", "2024-01-09", cache_dir=cache_dir
        )

    _assert_fetch_error(excinfo, start="2024-01-02", end="2024-01-09")
    message = str(excinfo.value)
    assert "分页" in message and "截断" in message
    assert len(fake.queries) == fund_data.RETRIES
    assert len(sleep_calls) == fund_data.RETRIES - 1
    assert not (cache_dir / "sh510300.csv").exists()  # 截断数据绝不落缓存


def test_persistent_page2_error_raises_value_error_after_bounded_retries(
    monkeypatch, tmp_path, sleep_calls
):
    fake = _FakePaginatedBaoStock(
        PAGINATED_ROWS, page_size=2, fail_page=2, silent=False, fail_first_only=False
    )
    _install(monkeypatch, fake)
    cache_dir = tmp_path / "etf_bs"

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-02", "2024-01-09", cache_dir=cache_dir
        )

    _assert_fetch_error(excinfo, start="2024-01-02", end="2024-01-09")
    message = str(excinfo.value)
    assert "10002007" in message
    assert "翻页查询失败" in message
    assert len(fake.queries) == fund_data.RETRIES
    assert len(sleep_calls) == fund_data.RETRIES - 1
    assert not (cache_dir / "sh510300.csv").exists()


def test_silent_truncation_without_result_metadata_is_caught_by_end_coverage(
    monkeypatch, tmp_path, sleep_calls
):
    # 结果集连 data/per_page_count 分页元数据都没有（不是真实 ResultData 的 fake），
    # 第 1 次只返回 1/4 行且 error_code="0"、末日远早于请求终点：靠终点覆盖兜底重试。
    rows = _bdate_rows("2024-01-02", "2024-01-31")  # 22 行；截断后 5 行（至 01-08）
    fake = _FakeBaoStock(rows, truncate_queries=1)
    _install(monkeypatch, fake)

    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-31", cache_dir=tmp_path / "cache"
    )

    assert len(df) == 22
    assert df["date"].iloc[-1] == pd.Timestamp("2024-01-31")
    assert len(fake.queries) == 2
    assert sleep_calls == [fund_data.RETRY_DELAY_SECONDS]


def test_persistent_silent_truncation_without_metadata_raises_value_error(
    monkeypatch, tmp_path
):
    rows = _bdate_rows("2024-01-02", "2024-01-31")
    fake = _FakeBaoStock(rows, truncate_queries=99)
    _install(monkeypatch, fake)
    cache_dir = tmp_path / "etf_bs"

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-02", "2024-01-31", cache_dir=cache_dir
        )

    _assert_fetch_error(excinfo, start="2024-01-02", end="2024-01-31")
    message = str(excinfo.value)
    assert "覆盖" in message and "截断" in message
    assert len(fake.queries) == fund_data.RETRIES
    assert not (cache_dir / "sh510300.csv").exists()


# --------------------------------------------------------------------------- 缓存命中 / 失效 / 刷新


def test_cache_hit_skips_network_and_preserves_snapshot(monkeypatch, tmp_path):
    cache_dir = tmp_path / "etf_bs"
    fake = _FakeBaoStock(ETF_ROWS)
    _install(monkeypatch, fake)

    df1 = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )
    assert len(fake.queries) == 1

    # 第二次：loader 必抛错、今天更晚；命中缓存不得触网，snapshot_date 保留旧值
    calls = _install_exploding(monkeypatch, "缓存命中不应联网")
    monkeypatch.setattr(fund_data, "_today", lambda: LATER_TODAY)

    df2 = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )

    assert calls == []
    pd.testing.assert_frame_equal(df2, df1)
    assert (df2["snapshot_date"] == pd.Timestamp(FIXED_TODAY)).all()


def test_cache_hit_slices_to_requested_subrange(monkeypatch, tmp_path):
    cache_dir = tmp_path / "etf_bs"
    rows = _bdate_rows("2024-01-02", "2024-01-31")
    fake = _FakeBaoStock(rows)
    _install(monkeypatch, fake)

    df_all = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-31", cache_dir=cache_dir
    )
    assert len(df_all) == len(rows) == len(pd.bdate_range("2024-01-02", "2024-01-31"))

    calls = _install_exploding(monkeypatch, "命中缓存不应联网")
    df_sub = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-03", "2024-01-05", cache_dir=cache_dir
    )

    assert calls == []
    assert df_sub["date"].tolist() == [
        pd.Timestamp("2024-01-03"),
        pd.Timestamp("2024-01-04"),
        pd.Timestamp("2024-01-05"),
    ]
    assert list(df_sub.index) == [0, 1, 2]
    assert (df_sub["snapshot_date"] == pd.Timestamp(FIXED_TODAY)).all()
    assert df_sub["close"].iloc[0] == pytest.approx(df_all["close"].iloc[1])


def test_second_fetch_with_same_range_hits_cache_without_query(monkeypatch, tmp_path):
    cache_dir = tmp_path / "etf_bs"
    fake = _FakeBaoStock(_bdate_rows("2024-01-02", "2024-01-05"))
    _install(monkeypatch, fake)

    df1 = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )
    df2 = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )

    assert len(fake.queries) == 1
    assert fake.login_calls == 1
    pd.testing.assert_frame_equal(df2, df1)


def test_cache_one_day_stale_end_is_not_a_hit(monkeypatch, tmp_path):
    # 缓存只到 01-04；请求到 01-05。虽然只差 1 天（在 7 天容差内），缓存也绝不能命中，
    # 否则每日运行会永远漏掉最新一天。
    cache_dir = tmp_path / "etf_bs"
    fake1 = _FakeBaoStock(_bdate_rows("2024-01-02", "2024-01-04"))
    _install(monkeypatch, fake1)
    df_old = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-04", cache_dir=cache_dir
    )
    assert df_old["date"].iloc[-1] == pd.Timestamp("2024-01-04")

    fake2 = _FakeBaoStock(_bdate_rows("2024-01-02", "2024-01-05"))
    _install(monkeypatch, fake2)
    df_new = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )

    assert len(fake2.queries) == 1  # 旧缓存不命中 -> 重抓
    assert len(df_new) == 4
    assert df_new["date"].iloc[-1] == pd.Timestamp("2024-01-05")
    assert pd.read_csv(cache_dir / "sh510300.csv")["date"].iloc[-1] == "2024-01-05"


def test_one_day_stale_cache_end_with_network_failure_raises(monkeypatch, tmp_path):
    cache_dir = tmp_path / "etf_bs"
    fake1 = _FakeBaoStock(_bdate_rows("2024-01-02", "2024-01-04"))
    _install(monkeypatch, fake1)
    fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-04", cache_dir=cache_dir
    )

    # 差 1 天的旧缓存必须触发网络；网络失败时不能用旧缓存静默顶替，应 ValueError。
    calls = _install_exploding(monkeypatch, "过期缓存不得命中")
    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
        )

    _assert_fetch_error(excinfo, start="2024-01-02", end="2024-01-05")
    assert len(calls) == fund_data.RETRIES


def test_cache_one_day_late_start_is_not_a_hit(monkeypatch, tmp_path):
    # 缓存从 01-03 开始；请求从 01-02 开始。起点晚 1 天的旧缓存不能命中（否则漏掉 01-02）。
    cache_dir = tmp_path / "etf_bs"
    fake1 = _FakeBaoStock(_bdate_rows("2024-01-03", "2024-01-05"))
    _install(monkeypatch, fake1)
    fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-03", "2024-01-05", cache_dir=cache_dir
    )

    fake2 = _FakeBaoStock(_bdate_rows("2024-01-02", "2024-01-05"))
    _install(monkeypatch, fake2)
    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )

    assert len(fake2.queries) == 1
    assert len(df) == 4
    assert df["date"].iloc[0] == pd.Timestamp("2024-01-02")
    assert pd.read_csv(cache_dir / "sh510300.csv")["date"].iloc[0] == "2024-01-02"


def test_cache_exact_endpoints_hit_even_if_interior_rows_are_missing(
    monkeypatch, tmp_path
):
    # 缓存端点齐全但中间缺行（01-02 与 01-05，缺 01-03/01-04）：端点精确覆盖即命中。
    # 中间缺行/目标日缺失由 Task 4 的指数日历校验负责（本模块不把中间缺行当缓存失效）。
    cache_dir = tmp_path / "etf_bs"
    partial_rows = [ETF_ROWS[0], ETF_ROWS[3]]
    fake1 = _FakeBaoStock(partial_rows)
    _install(monkeypatch, fake1)
    first = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )
    assert first["date"].tolist() == [
        pd.Timestamp("2024-01-02"),
        pd.Timestamp("2024-01-05"),
    ]

    calls = _install_exploding(monkeypatch, "端点覆盖应命中缓存")
    second = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )
    assert calls == []
    assert second["date"].tolist() == [
        pd.Timestamp("2024-01-02"),
        pd.Timestamp("2024-01-05"),
    ]


def test_cache_requires_trading_day_endpoints_so_holiday_request_refetches(
    monkeypatch, tmp_path
):
    # 请求端点含非交易日（01-01 休市、01-07 周日）：新抓取按 7 天容差接受并缓存
    # 01-02~01-05；但缓存精确端点要求 min<=start，缓存 min=01-02 > 01-01 -> 同请求也
    # 不命中（会重抓）。Task 4/8 应把端点归一化为实际交易日（指数日历首/末交易日）。
    cache_dir = tmp_path / "etf_bs"
    fake1 = _FakeBaoStock(ETF_ROWS)
    _install(monkeypatch, fake1)
    df1 = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-01", "2024-01-07", cache_dir=cache_dir
    )
    assert df1["date"].tolist() == DATES_0102_0105

    fake2 = _FakeBaoStock(ETF_ROWS)
    _install(monkeypatch, fake2)
    df2 = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-01", "2024-01-07", cache_dir=cache_dir
    )
    assert len(fake2.queries) == 1  # 非交易日端点 -> 精确端点不满足 -> 重抓
    pd.testing.assert_frame_equal(df2, df1)


def test_cache_not_covering_requested_range_refetches_and_overwrites(
    monkeypatch, tmp_path
):
    cache_dir = tmp_path / "etf_bs"
    cache_file = cache_dir / "sh510300.csv"
    jan_rows = _bdate_rows("2024-01-02", "2024-01-31")
    fake_jan = _FakeBaoStock(jan_rows)
    _install(monkeypatch, fake_jan)

    df_jan = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-31", cache_dir=cache_dir
    )
    assert len(fake_jan.queries) == 1
    assert len(df_jan) == len(jan_rows)

    # 请求 2 月：1 月缓存不覆盖 -> 重抓并覆盖写
    feb_rows = _bdate_rows("2024-02-01", "2024-02-29")
    fake_feb = _FakeBaoStock(feb_rows)
    _install(monkeypatch, fake_feb)
    df_feb = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-02-01", "2024-02-29", cache_dir=cache_dir
    )
    assert len(fake_feb.queries) == 1
    assert len(df_feb) == len(feb_rows)
    assert df_feb["date"].iloc[-1] == pd.Timestamp("2024-02-29")
    overwritten = pd.read_csv(cache_file)
    assert len(overwritten) == len(feb_rows)
    assert overwritten["date"].iloc[0] == "2024-02-01"
    assert overwritten["date"].iloc[-1] == "2024-02-29"

    # 2 月缓存已写入 -> 再取 2 月子区间命中缓存且裁剪
    calls = _install_exploding(monkeypatch, "2 月缓存应命中")
    df_feb_hit = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-02-05", "2024-02-09", cache_dir=cache_dir
    )
    assert calls == []
    assert df_feb_hit["date"].tolist() == list(pd.bdate_range("2024-02-05", "2024-02-09"))
    pd.testing.assert_frame_equal(
        df_feb_hit, df_feb.loc[df_feb["date"].isin(pd.bdate_range("2024-02-05", "2024-02-09"))].reset_index(drop=True)
    )


def test_refresh_skips_cache_and_overwrites(monkeypatch, tmp_path):
    cache_dir = tmp_path / "etf_bs"
    cache_file = cache_dir / "sh510300.csv"
    fake1 = _FakeBaoStock(_bdate_rows("2024-01-02", "2024-01-05", base=10.0))
    _install(monkeypatch, fake1)

    df1 = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )
    assert df1["close"].iloc[0] == pytest.approx(10.0)
    assert (df1["snapshot_date"] == pd.Timestamp(FIXED_TODAY)).all()

    # 缓存本可命中；refresh=True 必须跳过读缓存、重抓并覆盖（含新 snapshot_date）
    monkeypatch.setattr(fund_data, "_today", lambda: LATER_TODAY)
    fake2 = _FakeBaoStock(_bdate_rows("2024-01-02", "2024-01-05", base=20.0))
    _install(monkeypatch, fake2)

    df2 = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir, refresh=True
    )

    assert len(fake2.queries) == 1
    assert df2["close"].iloc[0] == pytest.approx(20.0)
    assert (df2["snapshot_date"] == pd.Timestamp(LATER_TODAY)).all()
    assert pd.read_csv(cache_file)["close"].iloc[0] == pytest.approx(20.0)

    # 刷新后的缓存对普通调用生效（不联网，snapshot 为新值）
    calls = _install_exploding(monkeypatch, "刷新后的缓存应命中")
    monkeypatch.setattr(fund_data, "_today", lambda: dt.date(2027, 1, 1))
    df3 = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )
    assert calls == []
    assert df3["close"].iloc[0] == pytest.approx(20.0)
    assert (df3["snapshot_date"] == pd.Timestamp(LATER_TODAY)).all()


@pytest.mark.parametrize(
    "drop",
    ["amount", "tradestatus", "prev_close", "source", "snapshot_date", "volume"],
)
def test_cache_missing_required_column_triggers_refetch(monkeypatch, tmp_path, drop):
    cache_dir = tmp_path / "etf_bs"
    cache_file = cache_dir / "sh510300.csv"
    rows = _bdate_rows("2024-01-02", "2024-01-05")
    fake1 = _FakeBaoStock(rows)
    _install(monkeypatch, fake1)
    df1 = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )
    assert len(df1) == 4
    valid_cache = pd.read_csv(cache_file)

    stale = valid_cache.drop(columns=[drop])
    stale.to_csv(cache_file, index=False, encoding="utf-8")

    fake2 = _FakeBaoStock(rows)
    _install(monkeypatch, fake2)
    df2 = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )

    assert len(fake2.queries) == 1  # 缺列缓存不算命中 -> 重抓
    assert list(df2.columns) == EXPECTED_COLUMNS
    assert list(pd.read_csv(cache_file).columns) == EXPECTED_COLUMNS
    assert len(df2) == 4


@pytest.mark.parametrize(
    "mutation",
    [
        "wrong_source",
        "mixed_source",
        "corrupt_close",
        "duplicate_dates",
        "invalid_tradestatus",
        "negative_volume",
    ],
)
def test_invalid_cache_content_is_treated_as_miss_and_refetched(
    monkeypatch, tmp_path, mutation
):
    cache_dir = tmp_path / "etf_bs"
    cache_file = cache_dir / "sh510300.csv"
    fake1 = _FakeBaoStock(_bdate_rows("2024-01-02", "2024-01-05", base=10.0))
    _install(monkeypatch, fake1)
    fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )
    cached = pd.read_csv(cache_file)

    if mutation == "wrong_source":
        cached["source"] = "akshare"
    elif mutation == "mixed_source":
        cached.loc[1, "source"] = "akshare"
    elif mutation == "corrupt_close":
        cached["close"] = cached["close"].astype(object)
        cached.loc[1, "close"] = "not-a-number"
    elif mutation == "duplicate_dates":
        cached.loc[1, "date"] = cached.loc[0, "date"]
    elif mutation == "invalid_tradestatus":
        cached.loc[1, "tradestatus"] = 9
    elif mutation == "negative_volume":
        cached.loc[1, "volume"] = -5
    else:  # pragma: no cover - 防御性
        raise AssertionError(mutation)
    cached.to_csv(cache_file, index=False, encoding="utf-8")

    fake2 = _FakeBaoStock(_bdate_rows("2024-01-02", "2024-01-05", base=20.0))
    _install(monkeypatch, fake2)

    df2 = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )

    assert len(fake2.queries) == 1
    assert df2["close"].iloc[0] == pytest.approx(20.0)
    assert (df2["source"] == "baostock").all()
    rewritten = pd.read_csv(cache_file)
    assert list(rewritten.columns) == EXPECTED_COLUMNS
    assert rewritten["close"].iloc[0] == pytest.approx(20.0)


def test_cache_source_mismatch_never_returns_foreign_source(monkeypatch, tmp_path):
    cache_dir = tmp_path / "etf_bs"
    cache_file = cache_dir / "sh510300.csv"
    fake1 = _FakeBaoStock(_bdate_rows("2024-01-02", "2024-01-05"))
    _install(monkeypatch, fake1)
    fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )
    cached = pd.read_csv(cache_file)
    cached["source"] = "akshare"
    cached.to_csv(cache_file, index=False, encoding="utf-8")

    fake2 = _FakeBaoStock(_bdate_rows("2024-01-02", "2024-01-05", base=30.0))
    _install(monkeypatch, fake2)
    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )

    assert len(fake2.queries) == 1
    assert (df["source"] == "baostock").all()
    assert pd.read_csv(cache_file)["source"].tolist() == ["baostock"] * 4


def test_corrupt_cache_with_network_failure_raises_value_error(monkeypatch, tmp_path):
    cache_dir = tmp_path / "etf_bs"
    cache_file = cache_dir / "sh510300.csv"
    cache_file.parent.mkdir(parents=True)
    cache_file.write_text("not,a,valid,cache\n1,2,3,4\n", encoding="utf-8")
    calls = _install_exploding(monkeypatch, "baostock 网络不可用")

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
        )

    _assert_fetch_error(excinfo)
    assert "baostock 网络不可用" in str(excinfo.value)
    assert calls  # 缓存不可用后确实尝试了网络（有限重试）
    assert len(calls) == fund_data.RETRIES


def test_cache_dir_none_disables_cache_read_and_write(monkeypatch, tmp_path):
    cache_dir = tmp_path / "etf_bs"
    cache_file = cache_dir / "sh510300.csv"
    fake1 = _FakeBaoStock(_bdate_rows("2024-01-02", "2024-01-05", base=10.0))
    _install(monkeypatch, fake1)
    fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
    )
    assert cache_file.is_file()

    # 预置缓存存在，但 cache_dir=None 必须忽略它、直接走网络，且不覆盖缓存
    fake2 = _FakeBaoStock(_bdate_rows("2024-01-02", "2024-01-05", base=20.0))
    _install(monkeypatch, fake2)
    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=None
    )

    assert len(fake2.queries) == 1
    assert df["close"].iloc[0] == pytest.approx(20.0)
    assert pd.read_csv(cache_file)["close"].iloc[0] == pytest.approx(10.0)


def test_cache_dir_none_does_not_create_default_cache(monkeypatch, tmp_path):
    # 用 tmp_path 作为 cwd，确保 cache_dir=None 时不落任何文件到真实工作区
    monkeypatch.chdir(tmp_path)
    fake = _FakeBaoStock(_bdate_rows("2024-01-02", "2024-01-05"))
    _install(monkeypatch, fake)

    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=None
    )

    assert len(fake.queries) == 1
    assert len(df) == 4
    assert list(tmp_path.rglob("*.csv")) == []


def test_cache_write_failure_is_wrapped_as_value_error(monkeypatch, tmp_path):
    # cache_dir 被一个普通文件占用 -> mkdir/写入失败（OSError）必须包装为点名
    # 代码/区间/来源的 ValueError，而不是裸 OSError。
    blocked = tmp_path / "blocked_cache_dir"
    blocked.write_text("this is a file, not a directory", encoding="utf-8")
    fake = _FakeBaoStock(ETF_ROWS)
    _install(monkeypatch, fake)

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-02", "2024-01-05", cache_dir=blocked
        )

    _assert_fetch_error(excinfo)
    assert "缓存写入失败" in str(excinfo.value)
    assert isinstance(excinfo.value.__cause__, OSError)
    assert len(fake.queries) == 1


# --------------------------------------------------------------------------- 重试与错误信息


def test_transient_query_failure_recovers_on_retry(monkeypatch, tmp_path, sleep_calls):
    fake = _FakeBaoStock(ETF_ROWS, fail_first_query=True)
    _install(monkeypatch, fake)

    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=tmp_path / "cache"
    )

    assert len(df) == 4
    assert len(fake.queries) == 2
    assert fake.login_calls == 2
    assert fake.logout_calls == 2  # 失败尝试也在 finally 中登出
    assert sleep_calls == [fund_data.RETRY_DELAY_SECONDS]


def test_transient_login_failure_recovers_on_retry(monkeypatch, tmp_path, sleep_calls):
    fake = _FakeBaoStock(ETF_ROWS, fail_first_login=True)
    _install(monkeypatch, fake)

    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=tmp_path / "cache"
    )

    assert len(df) == 4
    assert fake.login_calls == 2
    assert len(fake.queries) == 1
    assert fake.logout_calls == 1
    assert len(sleep_calls) == 1


def test_persistent_login_failure_raises_value_error(monkeypatch, tmp_path, sleep_calls):
    fake = _FakeBaoStock(ETF_ROWS, login_error="账户登录被拒")
    _install(monkeypatch, fake)
    cache_dir = tmp_path / "etf_bs"

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
        )

    _assert_fetch_error(excinfo)
    message = str(excinfo.value)
    assert "登录失败" in message
    assert "账户登录被拒" in message
    assert fake.login_calls == fund_data.RETRIES
    assert fake.queries == []
    assert fake.logout_calls == 0  # 登录失败不调用 logout
    assert len(sleep_calls) == fund_data.RETRIES - 1
    assert not (cache_dir / "sh510300.csv").exists()


def test_persistent_query_failure_raises_value_error(monkeypatch, tmp_path, sleep_calls):
    fake = _FakeBaoStock(ETF_ROWS, query_error="查询超时")
    _install(monkeypatch, fake)
    cache_dir = tmp_path / "etf_bs"

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
        )

    _assert_fetch_error(excinfo)
    message = str(excinfo.value)
    assert "查询超时" in message
    assert len(fake.queries) == fund_data.RETRIES
    assert fake.logout_calls == fund_data.RETRIES
    assert len(sleep_calls) == fund_data.RETRIES - 1
    assert not (cache_dir / "sh510300.csv").exists()


def test_empty_result_is_retried_then_raises_value_error(
    monkeypatch, tmp_path, sleep_calls
):
    fake = _FakeBaoStock([])
    _install(monkeypatch, fake)
    cache_dir = tmp_path / "etf_bs"

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-02", "2024-01-05", cache_dir=cache_dir
        )

    _assert_fetch_error(excinfo)
    assert "空结果" in str(excinfo.value)
    assert len(fake.queries) == fund_data.RETRIES
    assert len(sleep_calls) == fund_data.RETRIES - 1
    assert not (cache_dir / "sh510300.csv").exists()


def test_loader_exception_is_retried_then_wrapped_as_value_error(
    monkeypatch, tmp_path, sleep_calls
):
    calls = _install_exploding(monkeypatch, "baostock 无法加载/连接")

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-02", "2024-01-05", cache_dir=tmp_path / "cache"
        )

    _assert_fetch_error(excinfo)
    assert "baostock 无法加载/连接" in str(excinfo.value)
    assert len(calls) == fund_data.RETRIES
    assert len(sleep_calls) == fund_data.RETRIES - 1
    assert isinstance(excinfo.value.__cause__, ConnectionError)


def test_socket_timeout_wraps_attempt_and_restores_previous(monkeypatch, tmp_path):
    import socket

    events: list[float] = []
    monkeypatch.setattr(socket, "getdefaulttimeout", lambda: 7.5)
    monkeypatch.setattr(socket, "setdefaulttimeout", lambda value: events.append(value))
    fake = _FakeBaoStock(ETF_ROWS)
    _install(monkeypatch, fake)

    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=tmp_path / "cache"
    )

    assert len(df) == 4
    # 每次尝试：设置默认超时 -> 结束 finally 恢复原值
    assert events == [fund_data.SOCKET_TIMEOUT_SECONDS, 7.5]


def test_socket_timeout_is_restored_even_when_attempts_fail(monkeypatch, tmp_path):
    import socket

    events: list[float] = []
    monkeypatch.setattr(socket, "getdefaulttimeout", lambda: 7.5)
    monkeypatch.setattr(socket, "setdefaulttimeout", lambda value: events.append(value))
    fake = _FakeBaoStock(ETF_ROWS, query_error="查询失败")
    _install(monkeypatch, fake)

    with pytest.raises(ValueError):
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-02", "2024-01-05", cache_dir=tmp_path / "cache"
        )

    assert events == [fund_data.SOCKET_TIMEOUT_SECONDS, 7.5] * fund_data.RETRIES


def test_logout_failure_does_not_mask_success_or_query_error(monkeypatch, tmp_path):
    fake_ok = _FakeBaoStock(ETF_ROWS, logout_raises=True)
    _install(monkeypatch, fake_ok)

    df = fund_data.fetch_etf_qfq_baostock(
        "510300", "2024-01-02", "2024-01-05", cache_dir=tmp_path / "ok"
    )
    assert len(df) == 4
    assert fake_ok.logout_calls == 1

    fake_err = _FakeBaoStock(ETF_ROWS, query_error="查询失败-原始错误", logout_raises=True)
    _install(monkeypatch, fake_err)

    with pytest.raises(ValueError) as excinfo:
        fund_data.fetch_etf_qfq_baostock(
            "510300", "2024-01-02", "2024-01-05", cache_dir=tmp_path / "bad"
        )

    assert "查询失败-原始错误" in str(excinfo.value)
    assert "logout failed" not in str(excinfo.value)


# --------------------------------------------------------------------------- 现金收益：回退


def test_missing_cash_yield_file_returns_fallback(tmp_path):
    cy = fund_data.load_cash_yield(tmp_path / "does_not_exist.csv")

    assert isinstance(cy, fund_data.CashYield)
    assert cy.source == "fallback"
    assert dict(cy.annual_yields) == {}
    assert cy.fallback_annual_yield == 0.015
    for day in (
        pd.Timestamp("2024-01-02"),
        pd.Timestamp("2015-01-05 12:30:00"),
        "2024-01-02",
        dt.date(2024, 1, 2),
    ):
        assert cy.annual_yield_on(day) == pytest.approx(0.015)


def test_default_cash_yield_path_missing_returns_fallback(monkeypatch, tmp_path):
    default_path = tmp_path / "data" / "derived" / "cash_yield.csv"
    monkeypatch.setattr(fund_data, "DEFAULT_CASH_YIELD_PATH", default_path)

    cy = fund_data.load_cash_yield()

    assert cy.source == "fallback"
    assert dict(cy.annual_yields) == {}
    assert cy.annual_yield_on(pd.Timestamp("2024-01-02")) == pytest.approx(0.015)


def test_default_cash_yield_path_existing_file_is_used(monkeypatch, tmp_path):
    default_path = tmp_path / "data" / "derived" / "cash_yield.csv"
    default_path.parent.mkdir(parents=True)
    default_path.write_text("date,annual_yield\n2024-01-02,0.021\n", encoding="utf-8")
    monkeypatch.setattr(fund_data, "DEFAULT_CASH_YIELD_PATH", default_path)

    cy = fund_data.load_cash_yield()

    assert cy.source == "file"
    assert cy.annual_yield_on(pd.Timestamp("2024-01-02")) == pytest.approx(0.021)


def test_fallback_rate_is_configurable_and_validated(tmp_path):
    cy = fund_data.load_cash_yield(
        tmp_path / "missing.csv", fallback_annual_yield=0.025
    )
    assert cy.source == "fallback"
    assert cy.fallback_annual_yield == 0.025
    assert cy.annual_yield_on(pd.Timestamp("2024-01-02")) == pytest.approx(0.025)

    for bad in (-0.01, float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError) as excinfo:
            fund_data.load_cash_yield(
                tmp_path / "missing.csv", fallback_annual_yield=bad
            )
        assert "fallback_annual_yield" in str(excinfo.value)


def test_zero_fallback_rate_is_allowed(tmp_path):
    cy = fund_data.load_cash_yield(
        tmp_path / "missing.csv", fallback_annual_yield=0.0
    )
    assert cy.source == "fallback"
    assert cy.annual_yield_on(pd.Timestamp("2024-01-02")) == 0.0


@pytest.mark.parametrize(
    "content",
    [
        "",
        "   \n\n",
        "date,annual_yield\n",
        "date,daily_yield\n",
        "\ufeffdate,annual_yield\n",
    ],
)
def test_empty_or_header_only_cash_yield_file_is_fallback(tmp_path, content):
    path = tmp_path / "cash_yield.csv"
    path.write_text(content, encoding="utf-8")

    cy = fund_data.load_cash_yield(path)

    assert cy.source == "fallback"
    assert dict(cy.annual_yields) == {}
    assert cy.fallback_annual_yield == 0.015
    assert cy.annual_yield_on(pd.Timestamp("2024-01-02")) == pytest.approx(0.015)


# --------------------------------------------------------------------------- 现金收益：真实文件


def test_load_cash_yield_annual_file_normalizes_and_sorts(tmp_path):
    path = tmp_path / "cash_yield.csv"
    path.write_text(
        "date,annual_yield,note\n"
        "2024-01-03,0.0210,third\n"
        "2024-01-02, 0.0200 ,first\n"
        "2024-01-05,0.0225,fifth\n"
        "2024-01-04,0.0,zero\n",
        encoding="utf-8",
    )

    cy = fund_data.load_cash_yield(path, fallback_annual_yield=0.015)

    assert cy.source == "file"
    assert cy.fallback_annual_yield == 0.015  # 文件来源也保留回退值，供消费方按覆盖回退
    expected_dates = [pd.Timestamp(day) for day in ("2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05")]
    assert list(cy.annual_yields) == expected_dates  # 升序、归一化到 Timestamp
    assert all(isinstance(key, pd.Timestamp) for key in cy.annual_yields)
    assert all(key == key.normalize() for key in cy.annual_yields)
    assert cy.annual_yields[pd.Timestamp("2024-01-02")] == pytest.approx(0.02)
    assert cy.annual_yields[pd.Timestamp("2024-01-05")] == pytest.approx(0.0225)

    # 精确命中
    assert cy.annual_yield_on(pd.Timestamp("2024-01-02")) == pytest.approx(0.02)
    assert cy.annual_yield_on(pd.Timestamp("2024-01-04")) == 0.0
    assert cy.annual_yield_on("2024-01-03") == pytest.approx(0.021)
    # 按自然日归一化后精确匹配：同日带时间仍命中；缺失日（之前/之间/之后）一律 ValueError，
    # 不沿用旧值、不外推（稀疏文件不能被当成连续真实序列）。
    assert cy.annual_yield_on(pd.Timestamp("2024-01-04 15:00:00")) == 0.0
    for missing in ("2024-01-01", "2024-01-06", "2024-01-07", "2024-02-01"):
        with pytest.raises(ValueError) as excinfo:
            cy.annual_yield_on(pd.Timestamp(missing))
        assert missing in str(excinfo.value)
        assert "不得沿用旧值" in str(excinfo.value)


def test_load_cash_yield_daily_yield_is_annually_compounded(tmp_path):
    path = tmp_path / "cash_yield.csv"
    path.write_text(
        "date,daily_yield\n2024-01-02,0.0001\n2024-01-03,0.0\n", encoding="utf-8"
    )

    cy = fund_data.load_cash_yield(path)

    assert cy.source == "file"
    expected = (1.0 + 0.0001) ** 365 - 1.0
    got = cy.annual_yield_on(pd.Timestamp("2024-01-02"))
    assert got == pytest.approx(expected, rel=1e-12)
    # 反推日收益 == 原 daily_yield（年化与消费方 (1+y)^(Δdays/365) 计息口径一致）
    assert (1.0 + got) ** (1.0 / 365) - 1.0 == pytest.approx(0.0001, rel=1e-12)
    assert cy.annual_yield_on(pd.Timestamp("2024-01-03")) == 0.0


def test_load_cash_yield_prefers_annual_yield_when_both_columns_present(tmp_path):
    path = tmp_path / "cash_yield.csv"
    path.write_text(
        "date,annual_yield,daily_yield\n2024-01-02,0.02,0.0001\n", encoding="utf-8"
    )

    cy = fund_data.load_cash_yield(path)

    assert cy.source == "file"
    assert cy.annual_yield_on(pd.Timestamp("2024-01-02")) == pytest.approx(0.02)


def test_load_cash_yield_does_not_require_full_coverage_but_lookup_is_strict(tmp_path):
    # 稀疏文件（两天跨十年）也能加载；但 annual_yield_on 对缺失日必须报错，不能沿用旧值。
    path = tmp_path / "cash_yield.csv"
    path.write_text(
        "date,annual_yield\n2015-01-05,0.045\n2025-03-31,0.015\n", encoding="utf-8"
    )

    cy = fund_data.load_cash_yield(path)

    assert cy.source == "file"
    assert list(cy.annual_yields) == [pd.Timestamp("2015-01-05"), pd.Timestamp("2025-03-31")]
    assert cy.annual_yield_on(pd.Timestamp("2015-01-05")) == pytest.approx(0.045)
    assert cy.annual_yield_on(pd.Timestamp("2025-03-31")) == pytest.approx(0.015)
    for missing in ("2015-01-04", "2015-01-06", "2015-06-01", "2020-01-02", "2025-03-30"):
        with pytest.raises(ValueError) as excinfo:
            cy.annual_yield_on(pd.Timestamp(missing))
        assert missing in str(excinfo.value)
        assert "不得沿用旧值" in str(excinfo.value)


def test_cash_yield_sparse_file_gap_detection_for_task4_coverage(tmp_path):
    # Task 4 覆盖校验模式：必须逐日调用 annual_yield_on（或检查 day in annual_yields）；
    # 只要任一天缺失就整体回退 fallback。两行跨十年不是“覆盖十年”。
    path = tmp_path / "cash_yield.csv"
    path.write_text(
        "date,annual_yield\n"
        "2015-01-05,0.045\n"
        "2016-01-05,0.030\n"
        "2025-03-31,0.015\n",
        encoding="utf-8",
    )
    cy = fund_data.load_cash_yield(path)
    assert cy.source == "file"

    for recorded in ("2015-01-05", "2016-01-05", "2025-03-31"):
        assert cy.annual_yield_on(pd.Timestamp(recorded)) > 0

    # 记录之间与两端之外都没有值：不前向填充、不外推
    for gap in ("2015-01-04", "2015-01-06", "2016-01-04", "2020-06-30", "2025-03-30"):
        with pytest.raises(ValueError):
            cy.annual_yield_on(pd.Timestamp(gap))

    required_days = list(pd.bdate_range("2015-01-05", "2015-01-09"))
    missing: list[pd.Timestamp] = []
    for day in required_days:
        try:
            cy.annual_yield_on(day)
        except ValueError:
            missing.append(day)
    assert missing == [
        pd.Timestamp("2015-01-06"),
        pd.Timestamp("2015-01-07"),
        pd.Timestamp("2015-01-08"),
        pd.Timestamp("2015-01-09"),
    ]  # 首日命中但后 4 天缺失 -> 消费方必须整体 fallback 并标注


def test_load_cash_yield_normalizes_datetime_text_and_detects_same_day_duplicates(tmp_path):
    path = tmp_path / "cash_yield.csv"
    path.write_text(
        "date,annual_yield\n2024-01-02 00:00:00,0.02\n2024-01-03,0.021\n",
        encoding="utf-8",
    )
    cy = fund_data.load_cash_yield(path)
    assert list(cy.annual_yields) == [pd.Timestamp("2024-01-02"), pd.Timestamp("2024-01-03")]

    dup_path = tmp_path / "dup.csv"
    dup_path.write_text(
        "date,annual_yield\n2024-01-02,0.02\n2024-01-02 00:00:00,0.021\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError) as excinfo:
        fund_data.load_cash_yield(dup_path)
    assert "重复" in str(excinfo.value)


def test_load_cash_yield_accepts_compact_numeric_dates(tmp_path):
    path = tmp_path / "cash_yield.csv"
    path.write_text("date,annual_yield\n20240102,0.02\n20240103,0.021\n", encoding="utf-8")

    cy = fund_data.load_cash_yield(path)

    assert cy.source == "file"
    assert list(cy.annual_yields) == [pd.Timestamp("2024-01-02"), pd.Timestamp("2024-01-03")]
    assert cy.annual_yield_on(20240102) == pytest.approx(0.02)
    with pytest.raises(ValueError):
        cy.annual_yield_on(20240104)  # 文件没有 01-04：不沿用 01-03 的值


@pytest.mark.parametrize(
    ("content", "fragment"),
    [
        ("date,value\n2024-01-02,0.02\n", "annual_yield"),  # 无 annual_yield/daily_yield
        ("annual_yield\n0.02\n", "date"),  # 缺 date
        ("foo,bar\n1,2\n", "date"),
        ("date,annual_yield\nnot-a-date,0.02\n", "日期"),
        ("date,annual_yield\n,0.02\n", "日期"),
        ("date,annual_yield\n2024-01-02,abc\n", "annual_yield"),
        ("date,annual_yield\n2024-01-02,\n", "annual_yield"),
        ("date,annual_yield\n2024-01-02,   \n", "annual_yield"),
        ("date,annual_yield\n2024-01-02,-0.001\n", "annual_yield"),
        ("date,annual_yield\n2024-01-02,inf\n", "annual_yield"),
        ("date,annual_yield\n2024-01-02,nan\n", "annual_yield"),
        ("date,annual_yield\n2024-01-02,0.02\n2024-01-02,0.021\n", "重复"),
        ("date,daily_yield\n2024-01-02,-0.0001\n", "daily_yield"),
        ("date,daily_yield\n2024-01-02,nan\n", "daily_yield"),
        ("date,daily_yield\n2024-01-02,1e10\n", "daily_yield"),
    ],
)
def test_malformed_cash_yield_file_raises_value_error(tmp_path, content, fragment):
    path = tmp_path / "cash_yield.csv"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(ValueError) as excinfo:
        fund_data.load_cash_yield(path)

    message = str(excinfo.value)
    assert fragment in message, message
    assert "cash_yield" in message or "cash yield" in message


def test_cash_yield_path_that_is_directory_raises_value_error(tmp_path):
    directory = tmp_path / "cash_yield.csv"
    directory.mkdir()

    with pytest.raises(ValueError) as excinfo:
        fund_data.load_cash_yield(directory)

    assert "cash_yield" in str(excinfo.value)


def test_cash_yield_unreadable_encoding_raises_value_error(tmp_path):
    path = tmp_path / "cash_yield.csv"
    path.write_bytes(b"date,annual_yield\n\xff\xfe\x00bad,0.02\n")

    with pytest.raises(ValueError) as excinfo:
        fund_data.load_cash_yield(path)

    assert "cash_yield" in str(excinfo.value)


# --------------------------------------------------------------------------- CashYield 对象契约


def test_cash_yield_is_frozen(tmp_path):
    cy = fund_data.load_cash_yield(tmp_path / "missing.csv")

    with pytest.raises(dataclasses.FrozenInstanceError):
        cy.source = "file"  # type: ignore[misc]


def test_cash_yield_direct_construction_exact_and_fallback_semantics():
    yields = {
        pd.Timestamp("2024-01-02"): 0.02,
        pd.Timestamp("2024-01-05"): 0.018,
    }
    cy = fund_data.CashYield(
        source="file", annual_yields=yields, fallback_annual_yield=0.015
    )
    assert cy.annual_yield_on(pd.Timestamp("2024-01-02")) == pytest.approx(0.02)
    assert cy.annual_yield_on(pd.Timestamp("2024-01-05")) == pytest.approx(0.018)
    for missing in ("2024-01-01", "2024-01-03", "2024-01-04", "2024-01-06"):
        with pytest.raises(ValueError):
            cy.annual_yield_on(pd.Timestamp(missing))

    fallback = fund_data.CashYield(
        source="fallback", annual_yields={}, fallback_annual_yield=0.015
    )
    assert fallback.annual_yield_on(pd.Timestamp("1990-01-01")) == pytest.approx(0.015)
    assert fallback.annual_yield_on(pd.Timestamp("2099-12-31")) == pytest.approx(0.015)
