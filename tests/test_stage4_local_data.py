"""Task 3 离线测试：Stage 4 本地数据层（复权 / 涨跌停阈值 / 日历 / 指数 / 广度 / ETF）。

全部使用 tmp_path 下的合成 CSV，不读取真实 5368 只股票、不联网。
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np
import pandas as pd
import pytest

from bubble.stage4.local_data import (
    DEFAULT_BREADTH_PATH,
    DEFAULT_INDEX_PATH,
    ETF_CACHE_DIR,
    STOCK_DATA_DIR,
    LocalMarket,
    build_qfq_frame,
    limit_thresholds,
    load_etf_frame,
    load_local_market,
    normalize_code,
)

# 本地真实 CSV 的 25 列（前 10 列是数据层关心的，后 15 列是原样保留的扩展列）。
RAW_HEADER = [
    "股票代码",
    "股票名称",
    "交易日期",
    "开盘价",
    "最高价",
    "最低价",
    "收盘价",
    "前收盘价",
    "成交量",
    "成交额",
]
EXTRA_HEADER = [
    "流通市值",
    "总市值",
    "940均价",
    "950均价",
    "1000均价",
    "1425均价",
    "1429均价",
    "1430累计成交量",
    "1430累计成交额",
    "1430均价",
    "股价小于分时_计数",
    "1430最高",
    "1430最低",
    "最后交易日分时",
    "备注",
]
RAW_25 = RAW_HEADER + EXTRA_HEADER

DATES = ["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07", "2020-01-08"]

QFQ_COLUMNS = [
    "date",
    "open",
    "high",
    "low",
    "close",
    "prev_close",
    "volume",
    "amount",
    "name",
    "code",
    "limit_threshold",
    "delisting",
]

STOCK_COL_MAP = {
    "股票代码": "code",
    "股票名称": "name",
    "交易日期": "date",
    "开盘价": "open",
    "最高价": "high",
    "最低价": "low",
    "收盘价": "close",
    "前收盘价": "prev_close",
    "成交量": "volume",
    "成交额": "amount",
}


# ---------------------------------------------------------------------------
# 合成数据工具
# ---------------------------------------------------------------------------


def _stock_rows(
    code: str,
    dates: Sequence[str],
    closes: Sequence[float],
    *,
    opens: Sequence[float] | None = None,
    highs: Sequence[float] | None = None,
    lows: Sequence[float] | None = None,
    volumes: Sequence[float] | None = None,
    amounts: Sequence[float | None] | None = None,
    prev_closes: Sequence[float | None] | None = None,
    names: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """生成接近真实 25 列格式的股票原始行（日期/OHLC/前收/量/额/名称）。

    默认 ``prev_close[t] = close[t-1]``（无除权事件），所以默认 factor 全为 1。
    首行前收默认等于首行收盘，避免影响 factor[0]。
    """
    n = len(dates)
    assert len(closes) == n
    rows: list[dict[str, Any]] = []
    for i in range(n):
        close = float(closes[i])
        open_ = close if opens is None else float(opens[i])
        high = max(open_, close) if highs is None else float(highs[i])
        low = min(open_, close) if lows is None else float(lows[i])
        if prev_closes is None:
            prev_close: Any = float(closes[i - 1]) if i > 0 else close
        else:
            prev_close = np.nan if prev_closes[i] is None else float(prev_closes[i])  # type: ignore[arg-type]
        volume = 1000.0 * (i + 1) if volumes is None else float(volumes[i])
        if amounts is None:
            amount: Any = close * volume
        else:
            value = amounts[i]
            amount = np.nan if value is None else float(value)  # type: ignore[arg-type]
        name = "测试股份" if names is None else names[i]
        rows.append(
            {
                "股票代码": code,
                "股票名称": name,
                "交易日期": dates[i],
                "开盘价": open_,
                "最高价": high,
                "最低价": low,
                "收盘价": close,
                "前收盘价": prev_close,
                "成交量": volume,
                "成交额": amount,
            }
        )
    return rows


def _mapped_raw(rows: Iterable[dict[str, Any]]) -> pd.DataFrame:
    """把中文列原始行映射为 build_qfq_frame 期望的英文列。"""
    return pd.DataFrame(
        [{STOCK_COL_MAP[k]: v for k, v in row.items() if k in STOCK_COL_MAP} for row in rows]
    )


def _set_cell(df: pd.DataFrame, row: int, column: str, value: Any) -> None:
    """安全地修改单元格（允许把字符串塞进原本的数值列）。"""
    df[column] = df[column].astype(object)
    df.loc[row, column] = value


def _write_table(
    path: Path,
    header: Sequence[str],
    rows: Iterable[Sequence[Any] | dict[str, Any]],
    *,
    encoding: str = "utf-8",
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding=encoding, newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(list(header))
        for row in rows:
            if isinstance(row, dict):
                writer.writerow(["" if row.get(col) is None else row.get(col, "") for col in header])
            else:
                writer.writerow(list(row))


def _write_rows(
    path: Path,
    rows: Iterable[dict[str, Any]],
    *,
    columns: Sequence[str] | None = None,
    encoding: str = "gb18030",
) -> None:
    header = list(RAW_25 if columns is None else columns)
    _write_table(path, header, rows, encoding=encoding)


def _write_index(path: Path, dates: Sequence[str], closes: Sequence[float], **kwargs: Any) -> None:
    header = ["date", "open", "high", "low", "close", "volume", "prev_close"]
    rows = []
    for i, (day, close) in enumerate(zip(dates, closes)):
        prev = closes[i - 1] if i > 0 else close
        rows.append([day, close, close, close, close, 1.0, prev])
    _write_table(path, header, rows, **kwargs)


def _write_breadth(
    path: Path,
    dates: Sequence[str],
    ups: Sequence[int] = (100, 101, 102, 103, 104),
    downs: Sequence[int] = (1, 2, 3, 4, 5),
    *,
    header: Sequence[str] = ("date", "up_count", "limit_down_count", "total"),
    **kwargs: Any,
) -> None:
    rows = [[day, ups[i], downs[i], ups[i] + downs[i]] for i, day in enumerate(dates)]
    if "total" not in header:
        rows = [row[: len(header)] for row in rows]
    _write_table(path, header, rows, **kwargs)


def _assert_error(fn: Any, *fragments: str) -> str:
    with pytest.raises(ValueError) as excinfo:
        fn()
    message = str(excinfo.value)
    for fragment in fragments:
        assert fragment in message, f"错误消息缺少片段 {fragment!r}：{message}"
    return message


@pytest.fixture
def market_paths(tmp_path: Path) -> dict[str, Any]:
    """一个 3 只股票 + 指数 + 广度 的小型本地市场。

    - sh600000（主板）：5 个交易日；
    - sz000001（主板）：5 个交易日；
    - sz300059（创业板）：2020-01-06 才上市，只有 3 个交易日；
    - 指数 / 广度均覆盖 5 日；广度有 total 列，真实文件如此。
    """
    data_dir = tmp_path / "stock data"
    data_dir.mkdir()
    _write_rows(
        data_dir / "sh600000.csv",
        _stock_rows("sh600000", DATES, [10.0, 10.2, 10.4, 10.6, 10.8], names=["浦发银行"] * 5),
    )
    _write_rows(
        data_dir / "sz000001.csv",
        _stock_rows("sz000001", DATES, [20.0, 20.2, 20.4, 20.6, 20.8], names=["平安银行"] * 5),
    )
    _write_rows(
        data_dir / "sz300059.csv",
        _stock_rows("sz300059", DATES[2:], [15.0, 15.2, 15.4], names=["东方财富"] * 3),
    )
    index_path = tmp_path / "cache" / "index" / "sh000001.csv"
    _write_index(index_path, DATES, [3000.0, 3001.0, 3002.0, 3003.0, 3004.0])
    breadth_path = tmp_path / "derived" / "breadth.csv"
    _write_breadth(breadth_path, DATES)
    return {
        "data_dir": data_dir,
        "index_path": index_path,
        "breadth_path": breadth_path,
    }


def _load(paths: dict[str, Any], *, start: str = "2020-01-02", end: str = "2020-01-08", **kwargs: Any) -> LocalMarket:
    params: dict[str, Any] = {
        "data_dir": paths["data_dir"],
        "index_path": paths["index_path"],
        "breadth_path": paths["breadth_path"],
    }
    params.update(kwargs)
    return load_local_market(start=start, end=end, **params)


def _bad_stock_market(
    tmp_path: Path,
    *,
    rows: Sequence[dict[str, Any]] | None = None,
    columns: Sequence[str] | None = None,
    code: str = "sh600000",
    extra_stock: bool = True,
    encoding: str = "gb18030",
) -> dict[str, Any]:
    """写一个（可能损坏的）code 股票文件；默认再放一只正常股票撑起交易日历。"""
    data_dir = tmp_path / "stock data"
    data_dir.mkdir(parents=True, exist_ok=True)
    if rows is None:
        rows = _stock_rows(code, DATES, [10.0, 10.2, 10.4, 10.6, 10.8])
    _write_rows(data_dir / f"{code}.csv", rows, columns=columns, encoding=encoding)
    if extra_stock:
        _write_rows(
            data_dir / "sz000001.csv",
            _stock_rows("sz000001", DATES, [20.0, 20.2, 20.4, 20.6, 20.8]),
        )
    return {
        "data_dir": data_dir,
        "index_path": tmp_path / "index.csv",
        "breadth_path": tmp_path / "breadth.csv",
    }


# ---------------------------------------------------------------------------
# 常量与 normalize_code
# ---------------------------------------------------------------------------


def test_module_path_constants_point_to_workspace_data_layout() -> None:
    root = Path(__file__).resolve().parents[1]
    assert STOCK_DATA_DIR == root / "stock data"
    assert DEFAULT_INDEX_PATH == root / "data" / "cache" / "index" / "sh000001.csv"
    assert DEFAULT_BREADTH_PATH == root / "data" / "derived" / "breadth.csv"
    assert ETF_CACHE_DIR == root / "data" / "cache" / "etf_bs"


def test_normalize_code_accepts_common_forms() -> None:
    cases = {
        "sh600000": "sh600000",
        "SH600000": "sh600000",
        " sh.600000 ": "sh600000",
        "600000": "sh600000",
        "600000.SH": "sh600000",
        "sz000001": "sz000001",
        "000001": "sz000001",
        "000001.SZ": "sz000001",
        "300059": "sz300059",
        "301001": "sz301001",
        "688981": "sh688981",
        "688981.SH": "sh688981",
        "430047": "bj430047",
        "830799": "bj830799",
        "920001": "bj920001",
        "bj430047": "bj430047",
        "BJ.430047": "bj430047",
        "518880": "sh518880",
        "510300": "sh510300",
        "159915": "sz159915",
        "sh.000001": "sh000001",
    }
    for raw, expected in cases.items():
        assert normalize_code(raw) == expected, raw


@pytest.mark.parametrize(
    "value",
    ["", "   ", "60000", "6000000", "xx600000", "sh60000a", "600000.XX", "sh 600000", "600000.SHX", None, 600000],
)
def test_normalize_code_rejects_invalid_values(value: Any) -> None:
    _assert_error(lambda: normalize_code(value), "代码")


# ---------------------------------------------------------------------------
# limit_thresholds：日期 / 板块 / 逐行名称
# ---------------------------------------------------------------------------


def test_limit_main_board_st_uses_per_row_name() -> None:
    out = limit_thresholds(
        "sh600000",
        ["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07"],
        ["浦发银行", "ST浦发", "*ST浦发", "浦发银行"],
    )
    assert isinstance(out, np.ndarray)
    assert out.dtype == np.float64
    assert out.shape == (4,)
    np.testing.assert_allclose(out, [0.097, 0.05, 0.05, 0.097])


def test_limit_chinext_reform_boundary_is_date_aware_and_st_keeps_board_rate() -> None:
    dates = ["2020-08-21", "2020-08-24", "2020-08-25", "2020-08-21", "2020-08-24"]
    names = ["东方财富", "东方财富", "ST东财", "ST退市东财", "退市东财"]
    # 2020-08-24 当天即 20%；ST 创业板不套用主板 5%；名称含退按板块阈值。
    np.testing.assert_allclose(limit_thresholds("300059", dates, names), [0.097, 0.20, 0.20, 0.097, 0.20])
    np.testing.assert_allclose(limit_thresholds("sz301001", dates[:2], names[:2]), [0.097, 0.20])


def test_limit_star_bj_and_main_delisting_rates() -> None:
    np.testing.assert_allclose(
        limit_thresholds("688981", ["2019-07-22", "2020-01-02", "2020-08-24"], ["ST中芯", "中芯国际", "退市中芯"]),
        [0.20, 0.20, 0.20],
    )
    for code in ("bj430047", "430047", "830799", "920001"):
        np.testing.assert_allclose(
            limit_thresholds(code, ["2020-01-02", "2020-08-24"], ["ST北交", "退市北交"]),
            [0.30, 0.30],
            err_msg=code,
        )
    # 主板退市整理不套 ST 5%，按主板 9.7%；即使名称同时含 ST 与退。
    np.testing.assert_allclose(
        limit_thresholds("sh600000", ["2020-01-02", "2020-01-03"], ["退市海润", "ST海润退"]),
        [0.097, 0.097],
    )


def test_limit_accepts_timestamps_and_empty_input() -> None:
    out = limit_thresholds(
        "sh600000",
        [pd.Timestamp("2020-08-24"), np.datetime64("2020-08-21")],
        ["ST浦发", "浦发银行"],
    )
    np.testing.assert_allclose(out, [0.05, 0.097])
    out_time = limit_thresholds(
        "300059",
        [pd.Timestamp("2020-08-24 15:00:00"), pd.Timestamp("2020-08-23 15:00:00")],
        ["东方财富", "东方财富"],
    )
    np.testing.assert_allclose(out_time, [0.20, 0.097])
    empty = limit_thresholds("600000", [], [])
    assert empty.shape == (0,)
    assert empty.dtype == np.float64


def test_limit_length_mismatch_and_invalid_inputs_raise() -> None:
    _assert_error(lambda: limit_thresholds("sh600000", ["2020-01-02", "2020-01-03"], ["浦发银行"]), "长度", "sh600000")
    _assert_error(lambda: limit_thresholds("sh600000", ["2020-01-02"], ["浦发银行", "ST浦发"]), "长度", "sh600000")
    _assert_error(lambda: limit_thresholds("abc", [], []), "abc", "代码")
    _assert_error(lambda: limit_thresholds("sh600000", ["not-a-date"], ["浦发银行"]), "日期", "sh600000")


# ---------------------------------------------------------------------------
# build_qfq_frame
# ---------------------------------------------------------------------------


def test_build_qfq_no_adjustment_columns_flags_and_raw_untouched() -> None:
    rows = _stock_rows(
        "sh600000",
        DATES[:4],
        [10.0, 10.5, 11.0, 10.8],
        opens=[10.0, 10.4, 10.9, 11.0],
        highs=[10.2, 10.7, 11.2, 11.1],
        lows=[9.9, 10.3, 10.8, 10.7],
        volumes=[1000.0, 1200.0, 900.0, 1500.0],
        amounts=[10000.0, 12600.0, 9900.0, 16200.0],
        names=["浦发银行", "浦发银行", "ST浦发", "退市浦发"],
    )
    raw = _mapped_raw(rows)
    before = raw.copy(deep=True)
    out = build_qfq_frame(raw, code="600000")

    assert list(out.columns) == QFQ_COLUMNS
    assert len(out) == 4
    assert out.index.tolist() == [0, 1, 2, 3]
    assert out["date"].dtype == "datetime64[ns]"
    assert out["date"].tolist() == [pd.Timestamp(d) for d in DATES[:4]]
    np.testing.assert_allclose(out["open"], [10.0, 10.4, 10.9, 11.0])
    np.testing.assert_allclose(out["high"], [10.2, 10.7, 11.2, 11.1])
    np.testing.assert_allclose(out["low"], [9.9, 10.3, 10.8, 10.7])
    np.testing.assert_allclose(out["close"], [10.0, 10.5, 11.0, 10.8])
    np.testing.assert_allclose(out["prev_close"], [10.0, 10.0, 10.5, 11.0])
    np.testing.assert_allclose(out["volume"], [1000.0, 1200.0, 900.0, 1500.0])
    np.testing.assert_allclose(out["amount"], [10000.0, 12600.0, 9900.0, 16200.0])
    assert out["name"].tolist() == ["浦发银行", "浦发银行", "ST浦发", "退市浦发"]
    assert out["code"].tolist() == ["sh600000"] * 4
    np.testing.assert_allclose(out["limit_threshold"], [0.097, 0.097, 0.05, 0.097])
    assert out["delisting"].tolist() == [False, False, False, True]
    assert out["delisting"].dtype == bool
    # 不修改调用方传入的 raw。
    pd.testing.assert_frame_equal(raw, before)


@pytest.mark.parametrize(
    ("name", "prev_close", "close", "threshold", "below_close"),
    [
        # 主板非 ST：首行收盘 10.98 >= 10.0 * 1.097 -> 首行即可判涨停；10.96 不足。
        ("浦发银行", 10.0, 10.98, 0.097, 10.96),
        # 主板 ST：首行收盘 10.51 >= 10.0 * 1.05 -> 首行按 5% 判涨停；10.49 不足。
        ("ST浦发", 10.0, 10.51, 0.05, 10.49),
    ],
)
def test_build_qfq_first_row_numeric_prev_close_and_per_row_limit_gating(
    name: str, prev_close: float, close: float, threshold: float, below_close: float
) -> None:
    """复核裁定：首行 prev_close 保留数值，模拟器首根 bar 即可按逐行阈值做涨跌停拦截。

    同时固定逐行行为：首行阈值来自当行名称（非 ST 9.7% / ST 5%），后续行 prev_close 仍等于上一行 qfq 收盘。
    """
    rows = _stock_rows(
        "sh600000",
        DATES[:3],
        [close, close + 0.01, close + 0.02],
        prev_closes=[prev_close, close, close + 0.01],
        names=[name, name, name],
    )
    out = build_qfq_frame(_mapped_raw(rows), code="sh600000")
    np.testing.assert_allclose(out["prev_close"], [prev_close, close, close + 0.01], rtol=0, atol=1e-12)
    np.testing.assert_allclose(out["limit_threshold"], [threshold, threshold, threshold])

    first_close = float(out["close"].iloc[0])
    first_prev = float(out["prev_close"].iloc[0])
    first_threshold = float(out["limit_threshold"].iloc[0])
    # 首行 prev_close 是数值且可用于首根 bar 的涨停判定（>= 含边界）；略低于阈值不触发。
    assert first_close >= first_prev * (1.0 + first_threshold)
    assert not (below_close >= first_prev * (1.0 + first_threshold))
    # 后续行：prev_close 数值等于上一行 qfq close，可继续逐行比较（本例涨幅 0.01 元，不触发涨停）。
    assert float(out["prev_close"].iloc[1]) == pytest.approx(first_close)
    assert float(out["close"].iloc[1]) < float(out["prev_close"].iloc[1]) * (1.0 + first_threshold)


def test_build_qfq_accepts_numeric_strings_dates_and_datetime_values() -> None:
    rows = _stock_rows("sh600000", DATES[:3], [10.0, 10.5, 11.0])
    raw = _mapped_raw(rows)
    raw_str = raw.copy()
    for column in ("open", "high", "low", "close", "prev_close", "volume", "amount"):
        raw_str[column] = raw_str[column].astype(str)
    out_from_str = build_qfq_frame(raw_str, code="sh600000")
    out_from_num = build_qfq_frame(raw, code="sh600000")
    pd.testing.assert_frame_equal(out_from_str, out_from_num)
    # date 列直接给 Timestamp 也应被接受。
    raw_dt = raw.copy()
    raw_dt["date"] = pd.to_datetime(raw_dt["date"])
    pd.testing.assert_frame_equal(build_qfq_frame(raw_dt, code="sh600000"), out_from_num)


def test_build_qfq_accepts_compact_ymd_dates() -> None:
    rows = _stock_rows("sh600000", DATES[:3], [10.0, 10.5, 11.0])
    raw = _mapped_raw(rows)
    raw["date"] = [day.replace("-", "") for day in DATES[:3]]
    out = build_qfq_frame(raw, code="sh600000")
    assert out["date"].tolist() == [pd.Timestamp(day) for day in DATES[:3]]
    np.testing.assert_allclose(out["close"], [10.0, 10.5, 11.0])


def test_build_qfq_split_chain_anchor_continuity_and_prev_close() -> None:
    # 第 3 行（2020-01-06）10 送 10：前收 10.5 → 除权参考 5.25（factor=0.5）。
    rows = _stock_rows(
        "sh600000",
        DATES,
        closes=[10.0, 10.5, 5.4, 5.6, 5.8],
        opens=[10.0, 10.2, 5.3, 5.5, 5.6],
        highs=[10.5, 10.6, 5.5, 5.8, 5.9],
        lows=[9.8, 10.0, 5.2, 5.4, 5.5],
        prev_closes=[9.8, 10.0, 5.25, 5.4, 5.6],
        volumes=[1000.0, 1100.0, 2200.0, 1300.0, 1400.0],
    )
    out = build_qfq_frame(_mapped_raw(rows), code="sh600000")

    # cum = [0.5, 0.5, 1, 1, 1]；最后一日锚定原始价。
    np.testing.assert_allclose(out["open"], [5.0, 5.1, 5.3, 5.5, 5.6], rtol=0, atol=1e-12)
    np.testing.assert_allclose(out["high"], [5.25, 5.3, 5.5, 5.8, 5.9], rtol=0, atol=1e-12)
    np.testing.assert_allclose(out["low"], [4.9, 5.0, 5.2, 5.4, 5.5], rtol=0, atol=1e-12)
    np.testing.assert_allclose(out["close"], [5.0, 5.25, 5.4, 5.6, 5.8], rtol=0, atol=1e-12)
    # 首行 prev_close 用原始前收 × cum[0]；之后每行等于上一日 qfq close。
    np.testing.assert_allclose(out["prev_close"], [4.9, 5.0, 5.25, 5.4, 5.6], rtol=0, atol=1e-12)
    np.testing.assert_allclose(out["prev_close"].iloc[1:], out["close"].iloc[:-1], rtol=0, atol=1e-12)
    # 最后一日 qfq == 原始价（末日锚定）。
    raw_df = _mapped_raw(rows)
    for column in ("open", "high", "low", "close"):
        assert float(out[column].iloc[-1]) == float(raw_df[column].iloc[-1])
    # 除权日 qfq 收益连续：5.4/5.25-1 ≈ 2.86%，而不是原始价 5.4/10.5-1 ≈ -48.6%。
    assert float(out["close"].iloc[2]) / float(out["prev_close"].iloc[2]) - 1 == pytest.approx(5.4 / 5.25 - 1)
    assert float(out["close"].iloc[0]) == pytest.approx(5.0)


def test_build_qfq_multiple_adjustments_use_backward_cumprod() -> None:
    # t2 拆股 factor=5.25/10.5=0.5；t3 除息参考 5.4（前一日收 5.5）factor=5.4/5.5。
    rows = _stock_rows(
        "sh600000",
        DATES[:4],
        closes=[10.0, 10.5, 5.5, 5.5],
        prev_closes=[9.9, 10.0, 5.25, 5.4],
    )
    out = build_qfq_frame(_mapped_raw(rows), code="sh600000")
    f3 = 5.4 / 5.5
    cum0 = 0.5 * f3
    expected_close = [10.0 * cum0, 10.5 * cum0, 5.5 * f3, 5.5]
    expected_prev = [9.9 * cum0, 10.0 * cum0, 5.25 * f3, 5.4]
    np.testing.assert_allclose(out["close"], expected_close, rtol=0, atol=1e-12)
    np.testing.assert_allclose(out["prev_close"], expected_prev, rtol=0, atol=1e-12)
    # 非除权日的 qfq 前收严格等于上一行 qfq 收盘。
    np.testing.assert_allclose(out["prev_close"].iloc[1:], out["close"].iloc[:-1], rtol=0, atol=1e-12)
    # 末日锚定。
    assert float(out["close"].iloc[-1]) == 5.5
    assert float(out["open"].iloc[-1]) == 5.5


def test_build_qfq_drops_zero_volume_rows_but_keeps_chain_from_all_rows() -> None:
    # 2020-01-03 停牌（volume=0）；2020-01-06 除权参考 5.25。
    rows = _stock_rows(
        "sh600000",
        DATES[:4],
        closes=[10.0, 10.5, 5.4, 5.6],
        opens=[10.0, 10.4, 5.3, 5.5],
        highs=[10.2, 10.6, 5.5, 5.8],
        lows=[9.8, 10.2, 5.2, 5.4],
        prev_closes=[9.9, 10.0, 5.25, 5.4],
        volumes=[100.0, 0.0, 300.0, 400.0],
    )
    out = build_qfq_frame(_mapped_raw(rows), code="sh600000")
    assert out["date"].tolist() == [pd.Timestamp(DATES[0]), pd.Timestamp(DATES[2]), pd.Timestamp(DATES[3])]
    np.testing.assert_allclose(out["volume"], [100.0, 300.0, 400.0])
    # cum=[0.5, 0.5, 1, 1]；qfq close 全链=[5.0, 5.25, 5.4, 5.6]，停牌行被丢弃。
    np.testing.assert_allclose(out["close"], [5.0, 5.4, 5.6], rtol=0, atol=1e-12)
    np.testing.assert_allclose(out["open"], [5.0, 5.3, 5.5], rtol=0, atol=1e-12)
    np.testing.assert_allclose(out["high"], [5.1, 5.5, 5.8], rtol=0, atol=1e-12)
    np.testing.assert_allclose(out["low"], [4.9, 5.2, 5.4], rtol=0, atol=1e-12)
    # prev_close = 原始前收 × cum：停牌日全链 qfq 收盘 5.25 是 2020-01-06 的前收参考，
    # 而不是被丢弃后上一根可交易 bar 的 5.0。
    np.testing.assert_allclose(out["prev_close"], [4.95, 5.25, 5.4], rtol=0, atol=1e-12)


def test_build_qfq_all_zero_volume_returns_empty_typed_frame() -> None:
    rows = _stock_rows("sh600000", DATES[:3], [10.0, 10.1, 10.2], volumes=[0.0, 0.0, 0.0])
    out = build_qfq_frame(_mapped_raw(rows), code="sh600000")
    assert len(out) == 0
    assert list(out.columns) == QFQ_COLUMNS
    assert out["date"].dtype == "datetime64[ns]"
    assert out["delisting"].dtype == bool
    assert out["volume"].dtype == np.float64


def test_build_qfq_uses_row_names_for_chinext_limit_and_delisting() -> None:
    dates = ["2020-08-21", "2020-08-24", "2020-08-25"]
    rows = _stock_rows("sz300059", dates, [15.0, 15.2, 15.4], names=["东方财富", "ST东财", "退市东财"])
    out = build_qfq_frame(_mapped_raw(rows), code="300059")
    assert out["code"].tolist() == ["sz300059"] * 3
    np.testing.assert_allclose(out["limit_threshold"], [0.097, 0.20, 0.20])
    assert out["delisting"].tolist() == [False, False, True]


def test_build_qfq_amount_optional_and_may_be_nan() -> None:
    rows = _stock_rows(
        "sh600000",
        DATES[:4],
        [10.0, 10.2, 10.4, 10.6],
        amounts=[1000.0, None, None, 4000.0],
    )
    raw = _mapped_raw(rows)
    out = build_qfq_frame(raw, code="sh600000")
    np.testing.assert_allclose(out["amount"].iloc[[0, 3]], [1000.0, 4000.0])
    assert out["amount"].iloc[[1, 2]].isna().all()
    # 整列缺失 -> amount 全 NaN，但仍能返回 qfq 行情。
    raw_no_amount = raw.drop(columns=["amount"])
    out_no_amount = build_qfq_frame(raw_no_amount, code="sh600000")
    assert "amount" in out_no_amount.columns
    assert out_no_amount["amount"].isna().all()
    np.testing.assert_allclose(out_no_amount["close"], out["close"])
    # 原 DataFrame 不被增列/改值。
    assert "amount" not in raw_no_amount.columns


def test_build_qfq_first_prev_close_may_be_nan() -> None:
    rows = _stock_rows("sh600000", DATES[:4], [10.0, 10.5, 11.0, 10.8], prev_closes=[None, 10.0, 10.5, 11.0])
    out = build_qfq_frame(_mapped_raw(rows), code="sh600000")
    assert np.isnan(out["prev_close"].iloc[0])
    np.testing.assert_allclose(out["prev_close"].iloc[1:], [10.0, 10.5, 11.0], rtol=0, atol=1e-12)
    np.testing.assert_allclose(out["close"], [10.0, 10.5, 11.0, 10.8])


@pytest.mark.parametrize("column", ["date", "open", "high", "low", "close", "prev_close", "volume", "name"])
def test_build_qfq_rejects_missing_required_column(column: str) -> None:
    raw = _mapped_raw(_stock_rows("sh600000", DATES[:3], [10.0, 10.2, 10.4])).drop(columns=[column])
    _assert_error(lambda: build_qfq_frame(raw, code="sh600000"), "sh600000", "缺少", column)


def test_build_qfq_rejects_empty_raw_and_invalid_code() -> None:
    _assert_error(lambda: build_qfq_frame(pd.DataFrame(), code="sh600000"), "sh600000", "空")
    raw = _mapped_raw(_stock_rows("sh600000", DATES[:3], [10.0, 10.2, 10.4]))
    _assert_error(lambda: build_qfq_frame(raw, code="bad"), "bad", "代码")


@pytest.mark.parametrize(
    ("column", "value", "row", "fragment"),
    [
        ("close", 0.0, 2, "收盘价"),
        ("close", -1.0, 2, "收盘价"),
        ("open", np.nan, 1, "开盘价"),
        ("high", np.inf, 1, "最高价"),
        ("low", 0.0, 2, "最低价"),
        ("volume", -1.0, 2, "成交量"),
        ("volume", np.nan, 2, "成交量"),
        ("prev_close", np.nan, 2, "前收盘价"),
        ("prev_close", 0.0, 2, "前收盘价"),
        ("amount", -1.0, 2, "成交额"),
        ("amount", np.inf, 1, "成交额"),
    ],
)
def test_build_qfq_rejects_invalid_numeric_values(column: str, value: Any, row: int, fragment: str) -> None:
    raw = _mapped_raw(_stock_rows("sh600000", DATES[:4], [10.0, 10.5, 11.0, 10.8]))
    _set_cell(raw, row, column, value)
    _assert_error(lambda: build_qfq_frame(raw, code="sh600000"), "sh600000", f"第 {row + 1} 行", fragment)


@pytest.mark.parametrize(
    ("column", "value", "row"),
    [
        ("high", 10.1, 1),  # 最高价低于收盘价 10.5
        ("low", 10.6, 1),  # 最低价高于收盘价 10.5
        ("low", 10.1, 0),  # 最低价高于收盘价 10.0
    ],
)
def test_build_qfq_rejects_ohlc_relationship_violations(column: str, value: float, row: int) -> None:
    raw = _mapped_raw(_stock_rows("sh600000", DATES[:4], [10.0, 10.5, 11.0, 10.8]))
    _set_cell(raw, row, column, value)
    _assert_error(lambda: build_qfq_frame(raw, code="sh600000"), "sh600000", f"第 {row + 1} 行", "OHLC")


def test_build_qfq_rejects_non_numeric_text_and_bad_amount_text() -> None:
    raw = _mapped_raw(_stock_rows("sh600000", DATES[:3], [10.0, 10.2, 10.4]))
    bad_close = raw.copy()
    _set_cell(bad_close, 1, "close", "abc")
    _assert_error(lambda: build_qfq_frame(bad_close, code="sh600000"), "sh600000", "第 2 行", "收盘价")
    bad_volume = raw.copy()
    _set_cell(bad_volume, 2, "volume", "abc")
    _assert_error(lambda: build_qfq_frame(bad_volume, code="sh600000"), "sh600000", "第 3 行", "成交量")
    bad_amount = raw.copy()
    _set_cell(bad_amount, 1, "amount", "abc")
    _assert_error(lambda: build_qfq_frame(bad_amount, code="sh600000"), "sh600000", "第 2 行", "成交额")


def test_build_qfq_rejects_bad_dates_and_empty_name() -> None:
    raw = _mapped_raw(_stock_rows("sh600000", DATES[:4], [10.0, 10.5, 11.0, 10.8]))
    bad_date = raw.copy()
    _set_cell(bad_date, 1, "date", "not-a-date")
    _assert_error(lambda: build_qfq_frame(bad_date, code="sh600000"), "sh600000", "第 2 行", "交易日期")

    dup = raw.copy()
    _set_cell(dup, 1, "date", DATES[0])
    _assert_error(lambda: build_qfq_frame(dup, code="sh600000"), "sh600000", "重复")

    unsorted = raw.iloc[[1, 0, 2, 3]].reset_index(drop=True)
    _assert_error(lambda: build_qfq_frame(unsorted, code="sh600000"), "sh600000", "第 2 行", "升序")

    bad_name = raw.copy()
    _set_cell(bad_name, 2, "name", "")
    _assert_error(lambda: build_qfq_frame(bad_name, code="sh600000"), "sh600000", "第 3 行", "股票名称")
    bad_name_nan = raw.copy()
    _set_cell(bad_name_nan, 2, "name", np.nan)
    _assert_error(lambda: build_qfq_frame(bad_name_nan, code="sh600000"), "sh600000", "第 3 行", "股票名称")


# ---------------------------------------------------------------------------
# LocalMarket.load_stock：真实 CSV 读取、编码、校验
# ---------------------------------------------------------------------------


def test_load_stock_reads_gb18030_csv_and_returns_qfq_frame(market_paths: dict[str, Any]) -> None:
    data_dir = market_paths["data_dir"]
    raw_path = data_dir / "sh600000.csv"
    raw_bytes_before = raw_path.read_bytes()
    market = _load(market_paths)

    stock = market.load_stock("sh600000")
    assert list(stock.columns) == QFQ_COLUMNS
    assert stock["date"].tolist() == [pd.Timestamp(d) for d in DATES]
    assert stock["date"].dtype == "datetime64[ns]"
    assert stock["date"].is_monotonic_increasing and stock["date"].is_unique
    assert stock["code"].tolist() == ["sh600000"] * 5
    assert stock["name"].tolist() == ["浦发银行"] * 5
    np.testing.assert_allclose(stock["close"], [10.0, 10.2, 10.4, 10.6, 10.8])
    np.testing.assert_allclose(stock["open"], [10.0, 10.2, 10.4, 10.6, 10.8])
    np.testing.assert_allclose(stock["prev_close"], [10.0, 10.0, 10.2, 10.4, 10.6])
    np.testing.assert_allclose(stock["volume"], [1000.0, 2000.0, 3000.0, 4000.0, 5000.0])
    np.testing.assert_allclose(stock["amount"], stock["close"] * stock["volume"])
    np.testing.assert_allclose(stock["limit_threshold"], [0.097] * 5)
    assert stock["delisting"].tolist() == [False] * 5

    # 各种代码写法得到相同结果；原始文件不被修改。
    for alias in ("600000", "SH.600000", "sh600000"):
        pd.testing.assert_frame_equal(market.load_stock(alias), stock)
    assert raw_path.read_bytes() == raw_bytes_before

    later = market.load_stock("sz300059")
    assert later["date"].tolist() == [pd.Timestamp(d) for d in DATES[2:]]
    assert len(later) == 3


def test_load_stock_uses_full_history_even_when_market_range_is_narrower(market_paths: dict[str, Any]) -> None:
    market = _load(market_paths, start="2020-01-06", end="2020-01-07")
    assert market.calendar.tolist() == [pd.Timestamp("2020-01-06"), pd.Timestamp("2020-01-07")]
    stock = market.load_stock("600000")
    assert len(stock) == 5  # 预热：仍返回全历史，不按 start/end 截断
    assert stock["date"].tolist() == [pd.Timestamp(d) for d in DATES]
    later = market.load_stock("sz300059")
    assert later["date"].tolist() == [pd.Timestamp(d) for d in DATES[2:]]


def test_qfq_anchor_uses_full_history_even_when_market_range_ends_before_adjustment(tmp_path: Path) -> None:
    rows = _stock_rows(
        "sh600000",
        DATES[:4],
        closes=[10.0, 10.5, 5.4, 5.6],
        prev_closes=[9.9, 10.0, 5.25, 5.4],
    )
    paths = _bad_stock_market(tmp_path, rows=rows, extra_stock=False)
    market = _load(paths, start=DATES[0], end=DATES[1])
    assert market.calendar.tolist() == [pd.Timestamp(DATES[0]), pd.Timestamp(DATES[1])]
    stock = market.load_stock("sh600000")
    assert len(stock) == 4
    # 复权锚定全历史末日：区间结束后的拆股仍影响区间内的 qfq 价格。
    np.testing.assert_allclose(stock["close"], [5.0, 5.25, 5.4, 5.6], rtol=0, atol=1e-12)


def test_load_stock_supports_utf8_and_utf8_bom_fallback(market_paths: dict[str, Any]) -> None:
    data_dir = market_paths["data_dir"]
    # 把两个文件改写成 UTF-8（带/不带 BOM）；第三个仍是 GB18030。
    _write_rows(
        data_dir / "sh600000.csv",
        _stock_rows("sh600000", DATES, [10.0, 10.2, 10.4, 10.6, 10.8]),
        encoding="utf-8-sig",
    )
    _write_rows(
        data_dir / "sz000001.csv",
        _stock_rows("sz000001", DATES, [20.0, 20.2, 20.4, 20.6, 20.8]),
        encoding="utf-8",
    )
    market = _load(market_paths)
    np.testing.assert_allclose(market.load_stock("sh600000")["close"], [10.0, 10.2, 10.4, 10.6, 10.8])
    np.testing.assert_allclose(market.load_stock("sz000001")["close"], [20.0, 20.2, 20.4, 20.6, 20.8])
    np.testing.assert_allclose(market.load_stock("sz300059")["close"], [15.0, 15.2, 15.4])


def test_load_stock_accepts_missing_amount_column(tmp_path: Path) -> None:
    columns = [column for column in RAW_25 if column != "成交额"]
    paths = _bad_stock_market(tmp_path, columns=columns)
    stock = _load(paths).load_stock("sh600000")
    assert "amount" in stock.columns
    assert stock["amount"].isna().all()
    np.testing.assert_allclose(stock["close"], [10.0, 10.2, 10.4, 10.6, 10.8])


def test_load_stock_per_row_names_limits_and_delisting_flags(tmp_path: Path) -> None:
    dates = ["2020-08-21", "2020-08-24", "2020-08-25", "2020-08-26"]
    rows = _stock_rows(
        "sz300059",
        dates,
        [15.0, 15.2, 15.4, 15.6],
        names=["ST东财", "东方财富", "ST退市东财", "退市东财"],
    )
    paths = _bad_stock_market(tmp_path, rows=rows, code="sz300059", extra_stock=False)
    market = _load(paths, start=dates[0], end=dates[-1])
    stock = market.load_stock("sz300059")
    assert stock["name"].tolist() == ["ST东财", "东方财富", "ST退市东财", "退市东财"]
    np.testing.assert_allclose(stock["limit_threshold"], [0.097, 0.20, 0.20, 0.20])
    assert stock["delisting"].tolist() == [False, False, True, True]


def test_load_stock_drops_zero_volume_and_all_suspended_stock_is_empty(tmp_path: Path) -> None:
    dates = ["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07"]
    rows = _stock_rows(
        "sh600000",
        dates,
        [10.0, 10.2, 10.4, 10.6],
        volumes=[100.0, 0.0, 300.0, 400.0],
        prev_closes=[9.9, 10.0, 10.2, 10.4],
    )
    paths = _bad_stock_market(tmp_path, rows=rows, extra_stock=True)
    market = _load(paths, start=dates[0], end=dates[-1])
    stock = market.load_stock("sh600000")
    assert stock["date"].tolist() == [pd.Timestamp(dates[0]), pd.Timestamp(dates[2]), pd.Timestamp(dates[3])]
    np.testing.assert_allclose(stock["close"], [10.0, 10.4, 10.6])
    assert (stock["volume"] > 0).all()

    # 全历史成交量都为 0 的股票 -> 返回带列/类型的空表（不崩溃，后续由模拟器跳过）。
    all_suspended = _stock_rows("sh600000", dates, [10.0, 10.2, 10.4, 10.6], volumes=[0.0, 0.0, 0.0, 0.0])
    paths2 = _bad_stock_market(tmp_path / "case2", rows=all_suspended, extra_stock=True)
    stock2 = _load(paths2, start=dates[0], end=dates[-1]).load_stock("sh600000")
    assert stock2.empty
    assert list(stock2.columns) == QFQ_COLUMNS
    assert stock2["date"].dtype == "datetime64[ns]"
    assert stock2["delisting"].dtype == bool


def test_load_stock_allows_blank_first_prev_close(tmp_path: Path) -> None:
    rows = _stock_rows("sh600000", DATES, [10.0, 10.2, 10.4, 10.6, 10.8])
    rows[0]["前收盘价"] = ""
    paths = _bad_stock_market(tmp_path, rows=rows)
    stock = _load(paths).load_stock("sh600000")
    assert np.isnan(stock["prev_close"].iloc[0])
    np.testing.assert_allclose(stock["prev_close"].iloc[1:], [10.0, 10.2, 10.4, 10.6])
    np.testing.assert_allclose(stock["close"], [10.0, 10.2, 10.4, 10.6, 10.8])


def test_load_stock_rejects_invalid_first_prev_close(tmp_path: Path) -> None:
    rows = _stock_rows("sh600000", DATES, [10.0, 10.2, 10.4, 10.6, 10.8])
    rows[0]["前收盘价"] = "0"
    paths = _bad_stock_market(tmp_path, rows=rows)
    market = _load(paths)
    _assert_error(lambda: market.load_stock("sh600000"), "sh600000", "第 1 行", "前收盘价")


def test_load_stock_rejects_code_mismatch_between_csv_and_filename(tmp_path: Path) -> None:
    rows = _stock_rows("sh600000", DATES, [10.0, 10.2, 10.4, 10.6, 10.8])
    rows[2]["股票代码"] = "sz000001"
    paths = _bad_stock_market(tmp_path, rows=rows)
    market = _load(paths)
    _assert_error(lambda: market.load_stock("sh600000"), "sh600000", "第 3 行", "股票代码", "不一致")


@pytest.mark.parametrize(
    "missing_column",
    ["股票代码", "股票名称", "开盘价", "最高价", "最低价", "收盘价", "前收盘价", "成交量"],
)
def test_load_stock_rejects_missing_required_csv_columns(tmp_path: Path, missing_column: str) -> None:
    columns = [column for column in RAW_25 if column != missing_column]
    paths = _bad_stock_market(tmp_path, columns=columns)
    market = _load(paths)
    _assert_error(lambda: market.load_stock("sh600000"), "sh600000", "缺少", missing_column)


def test_load_local_market_rejects_stock_without_date_column(tmp_path: Path) -> None:
    columns = [column for column in RAW_25 if column != "交易日期"]
    paths = _bad_stock_market(tmp_path, columns=columns)
    _assert_error(lambda: _load(paths), "sh600000", "交易日期")


def test_load_local_market_rejects_zero_byte_stock_file(tmp_path: Path) -> None:
    paths = _bad_stock_market(tmp_path)
    (paths["data_dir"] / "sh600000.csv").write_bytes(b"")
    _assert_error(lambda: _load(paths), "sh600000", "空")


def test_load_stock_rejects_header_only_csv(tmp_path: Path) -> None:
    paths = _bad_stock_market(tmp_path)
    _write_rows(paths["data_dir"] / "sh600000.csv", [], columns=RAW_25)
    market = _load(paths)
    _assert_error(lambda: market.load_stock("sh600000"), "sh600000", "空")


def test_load_local_market_locates_unparseable_stock_date(tmp_path: Path) -> None:
    rows = _stock_rows("sh600000", DATES, [10.0, 10.2, 10.4, 10.6, 10.8])
    rows[1]["交易日期"] = "not-a-date"
    paths = _bad_stock_market(tmp_path, rows=rows)
    _assert_error(lambda: _load(paths), "sh600000", "交易日期无法解析", "not-a-date")


def test_load_stock_rejects_duplicate_dates(tmp_path: Path) -> None:
    rows = _stock_rows("sh600000", DATES, [10.0, 10.2, 10.4, 10.6, 10.8])
    rows[1]["交易日期"] = rows[0]["交易日期"]
    paths = _bad_stock_market(tmp_path, rows=rows)
    market = _load(paths)
    _assert_error(lambda: market.load_stock("sh600000"), "sh600000", "重复")


def test_load_stock_rejects_unsorted_dates(tmp_path: Path) -> None:
    rows = _stock_rows("sh600000", DATES, [10.0, 10.2, 10.4, 10.6, 10.8])
    rows[1], rows[2] = rows[2], rows[1]
    paths = _bad_stock_market(tmp_path, rows=rows)
    market = _load(paths)
    _assert_error(lambda: market.load_stock("sh600000"), "sh600000", "升序")


@pytest.mark.parametrize(
    ("column", "value", "row", "fragment"),
    [
        ("收盘价", "0", 2, "收盘价"),
        ("开盘价", "abc", 1, "开盘价"),
        ("最高价", "nan", 1, "最高价"),
        ("最高价", "10.1", 1, "OHLC"),
        ("最低价", "10.6", 1, "OHLC"),
        ("成交量", "-1", 2, "成交量"),
        ("成交量", "nan", 2, "成交量"),
        ("前收盘价", "0", 2, "前收盘价"),
        ("前收盘价", "nan", 2, "前收盘价"),
        ("成交额", "-5", 2, "成交额"),
        ("成交额", "abc", 2, "成交额"),
    ],
)
def test_load_stock_rejects_invalid_csv_row_values(
    tmp_path: Path, column: str, value: str, row: int, fragment: str
) -> None:
    rows = _stock_rows("sh600000", DATES, [10.0, 10.2, 10.4, 10.6, 10.8])
    rows[row][column] = value
    paths = _bad_stock_market(tmp_path, rows=rows)
    market = _load(paths)
    _assert_error(lambda: market.load_stock("sh600000"), "sh600000", f"第 {row + 1} 行", fragment)


def test_load_stock_unknown_or_excluded_code_raises(market_paths: dict[str, Any], tmp_path: Path) -> None:
    market = _load(market_paths, codes=["300059"])
    assert market.codes == ("sz300059",)
    _assert_error(lambda: market.load_stock("sh600000"), "sh600000", "不在")
    _assert_error(lambda: market.load_stock("sh999999"), "sh999999", "不在")
    # 文件不存在（显式 codes）在加载市场时即硬失败。
    _assert_error(
        lambda: _load(market_paths, codes=["sh999999"]),
        "sh999999",
        "不存在",
    )
    _assert_error(lambda: _load(market_paths, codes=[]), "codes", "空")
    _assert_error(lambda: _load(market_paths, codes="sh600000"), "codes", "序列")


# ---------------------------------------------------------------------------
# load_local_market：日历 / 区间 / 可选字段 / 指数 / 广度
# ---------------------------------------------------------------------------


def test_load_local_market_calendar_codes_and_optional_fields_default_none(market_paths: dict[str, Any]) -> None:
    market = _load(market_paths)
    assert isinstance(market, LocalMarket)
    assert market.data_dir == market_paths["data_dir"]
    assert market.codes == ("sh600000", "sz000001", "sz300059")
    assert isinstance(market.calendar, pd.DatetimeIndex)
    assert market.calendar.dtype == "datetime64[ns]"
    assert market.calendar.tolist() == [pd.Timestamp(d) for d in DATES]
    assert market.calendar.is_monotonic_increasing and market.calendar.is_unique
    # require_* 默认 False：即使文件存在也不读取、不要求。
    assert market.index is None
    assert market.breadth is None


def test_calendar_is_union_of_all_local_files_even_with_codes_subset(market_paths: dict[str, Any]) -> None:
    # sz300059 只在 01-06 之后有行情；仅选它时，日历仍是全市场 5 日（含 01-02、01-03）。
    market = _load(market_paths, codes=["sz300059"])
    assert market.codes == ("sz300059",)
    assert market.calendar.tolist() == [pd.Timestamp(d) for d in DATES]
    assert len(market.load_stock("sz300059")) == 3
    # 调用方给的顺序保留、重复项去重。
    market2 = _load(market_paths, codes=["300059", "sh600000", "sz300059"])
    assert market2.codes == ("sz300059", "sh600000")
    assert market2.calendar.tolist() == [pd.Timestamp(d) for d in DATES]


def test_market_range_is_inclusive_filters_actual_trading_days(market_paths: dict[str, Any]) -> None:
    # 2020-01-04 是周六，2020-01-05 是周日：非交易日不报错，取区间内实际交易日。
    weekend = _load(market_paths, start="2020-01-04", end="2020-01-07")
    assert weekend.calendar.tolist() == [pd.Timestamp("2020-01-06"), pd.Timestamp("2020-01-07")]
    one_day = _load(market_paths, start="2020-01-03", end="2020-01-03")
    assert one_day.calendar.tolist() == [pd.Timestamp("2020-01-03")]
    # 含端点：起止当天都包含。
    both = _load(market_paths, start="2020-01-02", end="2020-01-03")
    assert both.calendar.tolist() == [pd.Timestamp("2020-01-02"), pd.Timestamp("2020-01-03")]
    # 紧凑日期格式（CLI 设计示例：--start 20100104）也接受。
    compact = _load(market_paths, start="20200106", end="20200107")
    assert compact.calendar.tolist() == [pd.Timestamp("2020-01-06"), pd.Timestamp("2020-01-07")]


def test_market_range_start_before_coverage_raises_naming_requested_and_actual(market_paths: dict[str, Any]) -> None:
    # 设计 §6.1：所需数据未覆盖所需市场交易日 -> 硬失败；不得静默把 start 截到覆盖起点。
    _assert_error(
        lambda: _load(market_paths, start="2019-12-30", end="2020-01-03"),
        "超出",
        "本地股票数据覆盖范围",
        "2019-12-30",
        "2020-01-03",
        "2020-01-02",
        "2020-01-08",
        "start=2019-12-30",
    )


def test_market_range_end_after_coverage_raises_naming_requested_and_actual(market_paths: dict[str, Any]) -> None:
    # 不得静默把 end 截到覆盖终点。
    _assert_error(
        lambda: _load(market_paths, start="2020-01-07", end="2020-01-10"),
        "超出",
        "本地股票数据覆盖范围",
        "2020-01-07",
        "2020-01-10",
        "2020-01-02",
        "2020-01-08",
        "end=2020-01-10",
    )


def test_market_range_both_bounds_outside_coverage_raises(market_paths: dict[str, Any]) -> None:
    _assert_error(
        lambda: _load(market_paths, start="2019-12-30", end="2020-01-10"),
        "超出",
        "2019-12-30",
        "2020-01-10",
        "start=2019-12-30",
        "end=2020-01-10",
    )


def test_market_range_boundaries_equal_coverage_are_inclusive(market_paths: dict[str, Any]) -> None:
    # 请求边界恰等于覆盖首/末日：合法（含端点），不触发越界错误。
    market = _load(market_paths, start="2020-01-02", end="2020-01-08")
    assert market.calendar.tolist() == [pd.Timestamp(d) for d in DATES]
    # 覆盖内的非交易日周末仍允许，并解析为区间内首/末实际交易日（不是越界）。
    weekend = _load(market_paths, start="2020-01-04", end="2020-01-07")
    assert weekend.calendar.tolist() == [pd.Timestamp("2020-01-06"), pd.Timestamp("2020-01-07")]


def test_market_range_with_no_trading_day_or_bad_bounds_raises(market_paths: dict[str, Any]) -> None:
    # 覆盖内的纯周末区间：边界合法，但区间内无交易日 -> 硬失败。
    _assert_error(lambda: _load(market_paths, start="2020-01-04", end="2020-01-05"), "没有", "2020-01-04", "2020-01-05")
    # 整个区间都在覆盖之后：边界越界硬失败（点名请求区间与实际覆盖），而不是「无交易日」。
    _assert_error(
        lambda: _load(market_paths, start="2021-01-01", end="2021-01-31"),
        "超出",
        "本地股票数据覆盖范围",
        "2021-01-01",
        "2021-01-31",
        "2020-01-02",
        "2020-01-08",
    )
    _assert_error(lambda: _load(market_paths, start="2020-01-08", end="2020-01-02"), "start", "end")
    _assert_error(lambda: _load(market_paths, start="not-a-date"), "start", "not-a-date")
    _assert_error(lambda: _load(market_paths, end="2020-13-40"), "end", "2020-13-40")


def test_load_local_market_rejects_missing_or_empty_data_dir(tmp_path: Path) -> None:
    empty = tmp_path / "empty data"
    empty.mkdir()
    _assert_error(
        lambda: load_local_market(start="2020-01-02", end="2020-01-08", data_dir=empty),
        "没有",
        "CSV",
    )
    _assert_error(
        lambda: load_local_market(start="2020-01-02", end="2020-01-08", data_dir=tmp_path / "does-not-exist"),
        "不存在",
    )


def test_localmarket_dataclass_can_be_constructed_directly(market_paths: dict[str, Any]) -> None:
    market = LocalMarket(
        data_dir=market_paths["data_dir"],
        codes=("sh600000",),
        calendar=pd.DatetimeIndex([pd.Timestamp("2020-01-02"), pd.Timestamp("2020-01-08")]),
        index=None,
        breadth=None,
    )
    stock = market.load_stock("600000")
    assert len(stock) == 5
    assert stock["code"].iloc[0] == "sh600000"


def test_require_index_loads_aligns_and_returns_market_close(market_paths: dict[str, Any]) -> None:
    market = _load(market_paths, require_index=True)
    assert market.index is not None
    assert market.breadth is None
    assert list(market.index.columns) == ["date", "market_close"]
    assert market.index["date"].dtype == "datetime64[ns]"
    assert market.index["date"].tolist() == [pd.Timestamp(d) for d in DATES]
    assert market.index["market_close"].dtype == np.float64
    np.testing.assert_allclose(market.index["market_close"], [3000.0, 3001.0, 3002.0, 3003.0, 3004.0])

    # 区间子集：指数对齐到过滤后的 calendar。
    narrow = _load(market_paths, start="2020-01-04", end="2020-01-07", require_index=True)
    assert narrow.index is not None
    assert narrow.index["date"].tolist() == [pd.Timestamp("2020-01-06"), pd.Timestamp("2020-01-07")]
    np.testing.assert_allclose(narrow.index["market_close"], [3002.0, 3003.0])


def test_index_accepts_market_close_column_and_ignores_extra_dates(market_paths: dict[str, Any], tmp_path: Path) -> None:
    alt = tmp_path / "alt_index.csv"
    rows = [[d, c] for d, c in zip(DATES + ["2020-01-09"], [3000.0, 3001.0, 3002.0, 3003.0, 3004.0, 3005.0])]
    _write_table(alt, ["date", "market_close"], rows)
    market = _load(market_paths, index_path=alt, require_index=True)
    assert market.index is not None
    assert market.index["date"].tolist() == [pd.Timestamp(d) for d in DATES]
    np.testing.assert_allclose(market.index["market_close"], [3000.0, 3001.0, 3002.0, 3003.0, 3004.0])


def test_require_index_rejects_missing_file_missing_dates_and_invalid_close(
    market_paths: dict[str, Any], tmp_path: Path
) -> None:
    _assert_error(
        lambda: _load(market_paths, require_index=True, index_path=tmp_path / "nope.csv"),
        "指数",
        "不存在",
    )
    # 缺 2020-01-06。
    missing = tmp_path / "missing_index.csv"
    _write_index(missing, [DATES[0], DATES[1], DATES[3], DATES[4]], [3000.0, 3001.0, 3003.0, 3004.0])
    _assert_error(lambda: _load(market_paths, require_index=True, index_path=missing), "指数", "未覆盖", "2020-01-06")

    for i, value in enumerate(["", "nan", "0", "-1", "inf", "abc"]):
        bad = tmp_path / f"bad_index_{i}.csv"
        header = ["date", "open", "high", "low", "close", "volume", "prev_close"]
        rows = []
        for j, day in enumerate(DATES):
            close: Any = value if j == 2 else 3000.0 + j
            rows.append([day, close, close, close, close, 1.0, close])
        _write_table(bad, header, rows)
        _assert_error(
            lambda bad=bad: _load(market_paths, require_index=True, index_path=bad),
            "指数",
            "第 3 行",
            "market_close",
        )


def test_index_is_not_read_or_required_when_flag_false(market_paths: dict[str, Any], tmp_path: Path) -> None:
    market = _load(market_paths, index_path=tmp_path / "missing_index.csv")
    assert market.index is None
    bad = tmp_path / "bad_index.csv"
    _write_index(bad, [DATES[0]], [np.nan])
    market2 = _load(market_paths, index_path=bad)
    assert market2.index is None


def test_require_breadth_loads_aligns_and_drops_total(market_paths: dict[str, Any]) -> None:
    market = _load(market_paths, require_breadth=True)
    assert market.breadth is not None
    assert market.index is None
    assert list(market.breadth.columns) == ["date", "up_count", "limit_down_count"]
    assert market.breadth["date"].dtype == "datetime64[ns]"
    assert market.breadth["date"].tolist() == [pd.Timestamp(d) for d in DATES]
    np.testing.assert_array_equal(market.breadth["up_count"].to_numpy(), [100, 101, 102, 103, 104])
    np.testing.assert_array_equal(market.breadth["limit_down_count"].to_numpy(), [1, 2, 3, 4, 5])

    narrow = _load(market_paths, start="2020-01-04", end="2020-01-07", require_breadth=True)
    assert narrow.breadth is not None
    assert narrow.breadth["date"].tolist() == [pd.Timestamp("2020-01-06"), pd.Timestamp("2020-01-07")]
    np.testing.assert_array_equal(narrow.breadth["up_count"].to_numpy(), [102, 103])
    np.testing.assert_array_equal(narrow.breadth["limit_down_count"].to_numpy(), [3, 4])


def test_breadth_without_total_column_is_accepted(market_paths: dict[str, Any], tmp_path: Path) -> None:
    path = tmp_path / "breadth3.csv"
    _write_breadth(path, DATES, header=("date", "up_count", "limit_down_count"))
    market = _load(market_paths, breadth_path=path, require_breadth=True)
    assert market.breadth is not None
    assert list(market.breadth.columns) == ["date", "up_count", "limit_down_count"]
    np.testing.assert_array_equal(market.breadth["up_count"].to_numpy(), [100, 101, 102, 103, 104])


def test_breadth_crosscheck_missing_and_extra_dates_in_range_raise(
    market_paths: dict[str, Any], tmp_path: Path
) -> None:
    missing = tmp_path / "breadth_missing.csv"
    _write_breadth(missing, [DATES[0], DATES[1], DATES[3], DATES[4]], ups=[100, 101, 103, 104], downs=[1, 2, 4, 5])
    _assert_error(lambda: _load(market_paths, breadth_path=missing, require_breadth=True), "广度", "未覆盖", "2020-01-06")

    # 区间内多出一个本地股票日历没有的日期（2020-01-05 是周日）；边界仍在覆盖内，不触发越界。
    extra = tmp_path / "breadth_extra.csv"
    extra_days = ["2020-01-02", "2020-01-03", "2020-01-05", "2020-01-06", "2020-01-07", "2020-01-08"]
    _write_breadth(extra, extra_days, ups=[100, 101, 102, 103, 104, 105], downs=[1, 2, 3, 4, 5, 6])
    _assert_error(
        lambda: _load(market_paths, breadth_path=extra, require_breadth=True),
        "广度",
        "不一致",
        "2020-01-05",
    )


def test_breadth_crosscheck_is_scoped_to_requested_range(market_paths: dict[str, Any], tmp_path: Path) -> None:
    # breadth 额外含区间外的 2019-12-31 与 2020-01-09；本地日历（全量 5 日）没有这两日。
    # 请求区间 01-02~01-08 内两者日期集合完全一致 -> 通过；输出仅区间内 5 日。
    path = tmp_path / "breadth_wide.csv"
    days = ["2019-12-31"] + DATES + ["2020-01-09"]
    _write_breadth(path, days, ups=[90, 100, 101, 102, 103, 104, 105], downs=[0, 1, 2, 3, 4, 5, 6])
    market = _load(market_paths, breadth_path=path, require_breadth=True)
    assert market.breadth is not None
    assert market.breadth["date"].tolist() == [pd.Timestamp(d) for d in DATES]
    np.testing.assert_array_equal(market.breadth["up_count"].to_numpy(), [100, 101, 102, 103, 104])


def test_breadth_not_required_does_not_crosscheck_or_read(market_paths: dict[str, Any], tmp_path: Path) -> None:
    # breadth 缺一行、甚至文件不存在；未引用广度列时都不应读取/报错。
    missing = tmp_path / "breadth_missing.csv"
    _write_breadth(missing, DATES[:4], ups=[100, 101, 102, 103], downs=[1, 2, 3, 4])
    m1 = _load(market_paths, breadth_path=missing)
    assert m1.breadth is None
    m2 = _load(market_paths, breadth_path=tmp_path / "nope.csv")
    assert m2.breadth is None
    _assert_error(
        lambda: _load(market_paths, breadth_path=tmp_path / "nope.csv", require_breadth=True),
        "广度",
        "不存在",
    )


@pytest.mark.parametrize(
    ("up_value", "down_value", "row", "fragment"),
    [
        ("-1", "0", 1, "up_count"),
        ("100", "-1", 2, "limit_down_count"),
        ("abc", "0", 1, "up_count"),
        ("nan", "0", 1, "up_count"),
        ("1.5", "0", 1, "up_count"),
        ("100", "3.2", 2, "limit_down_count"),
        ("100", "inf", 2, "limit_down_count"),
    ],
)
def test_require_breadth_rejects_invalid_count_values(
    market_paths: dict[str, Any], tmp_path: Path, up_value: str, down_value: str, row: int, fragment: str
) -> None:
    path = tmp_path / "bad_breadth.csv"
    header = ["date", "up_count", "limit_down_count", "total"]
    rows: list[list[Any]] = []
    for i, day in enumerate(DATES):
        up: Any = up_value if i == row - 1 else 100 + i
        down: Any = down_value if i == row - 1 else i
        rows.append([day, up, down, ""])
    _write_table(path, header, rows)
    _assert_error(
        lambda: _load(market_paths, breadth_path=path, require_breadth=True),
        "广度",
        f"第 {row} 行",
        fragment,
    )


def test_require_both_index_and_breadth(market_paths: dict[str, Any]) -> None:
    market = _load(market_paths, require_index=True, require_breadth=True)
    assert market.index is not None and market.breadth is not None
    assert len(market.index) == len(market.breadth) == len(market.calendar) == 5


# ---------------------------------------------------------------------------
# load_etf_frame：读取已前复权 ETF 缓存（不再复权）
# ---------------------------------------------------------------------------

ETF_COLUMNS = ["date", "open", "high", "low", "close", "volume", "amount", "prev_close"]


def _etf_rows(
    dates: Sequence[str],
    closes: Sequence[float],
    *,
    opens: Sequence[float] | None = None,
    highs: Sequence[float] | None = None,
    lows: Sequence[float] | None = None,
    prev_closes: Sequence[float | None] | None = None,
    volumes: Sequence[float] | None = None,
    amounts: Sequence[float | None] | None = None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for i, (day, close) in enumerate(zip(dates, closes)):
        open_ = close if opens is None else opens[i]
        high = max(open_, close) if highs is None else highs[i]
        low = min(open_, close) if lows is None else lows[i]
        if prev_closes is None:
            prev_close: Any = closes[i - 1] if i > 0 else close
        else:
            prev_close = np.nan if prev_closes[i] is None else prev_closes[i]
        volume = 1000000.0 * (i + 1) if volumes is None else volumes[i]
        amount = close * volume if amounts is None else amounts[i]
        rows.append(
            {
                "date": day,
                "open": open_,
                "high": high,
                "low": low,
                "close": close,
                "prev_close": prev_close,
                "volume": volume,
                "amount": amount,
            }
        )
    return rows


def _write_etf(
    path: Path,
    rows: Iterable[dict[str, Any]],
    *,
    header: Sequence[str] = ("date", "open", "high", "low", "close", "prev_close", "volume", "amount"),
    encoding: str = "utf-8",
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_table(path, header, list(rows), encoding=encoding)


def test_load_etf_frame_normalizes_and_returns_already_qfq_data(tmp_path: Path) -> None:
    cache_dir = tmp_path / "etf_bs"
    dates = ["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07"]
    closes = [2.5, 2.6, 2.7, 2.8]
    # 故意让 prev_close/close 比例不等于 1：已是 qfq 缓存，不得再次复权。
    rows = _etf_rows(
        dates,
        closes,
        opens=[2.4, 2.55, 2.65, 2.75],
        highs=[2.55, 2.65, 2.75, 2.85],
        lows=[2.35, 2.5, 2.6, 2.7],
        prev_closes=[2.0, 2.0, 2.0, 2.0],
    )
    # 真实缓存带 tradestatus/source/snapshot_date 等额外列 -> 忽略。
    header = ["date", "open", "high", "low", "close", "prev_close", "volume", "amount", "tradestatus", "source", "snapshot_date"]
    full_rows = [dict(row, tradestatus="1", source="baostock", snapshot_date="2026-12-21") for row in rows]
    _write_etf(cache_dir / "sh518880.csv", full_rows, header=header)

    for alias in ("518880", "sh518880", "sh.518880"):
        frame = load_etf_frame(alias, cache_dir=cache_dir)
        assert list(frame.columns) == ETF_COLUMNS
        assert frame["date"].dtype == "datetime64[ns]"
        assert frame["date"].tolist() == [pd.Timestamp(d) for d in dates]
        # 不再复权：close 与传入的 qfq close 完全一致；prev_close 原样保留。
        np.testing.assert_allclose(frame["close"], closes, rtol=0, atol=0)
        np.testing.assert_allclose(frame["prev_close"], [2.0, 2.0, 2.0, 2.0], rtol=0, atol=0)
        np.testing.assert_allclose(frame["open"], [2.4, 2.55, 2.65, 2.75])
        np.testing.assert_allclose(frame["high"], [2.55, 2.65, 2.75, 2.85])
        np.testing.assert_allclose(frame["low"], [2.35, 2.5, 2.6, 2.7])
        np.testing.assert_allclose(frame["volume"], [1e6, 2e6, 3e6, 4e6])
        np.testing.assert_allclose(frame["amount"], np.array(closes) * np.array([1e6, 2e6, 3e6, 4e6]))

    # 深市 ETF 由裸代码推断 sz 前缀。
    _write_etf(cache_dir / "sz159915.csv", _etf_rows(dates[:2], [1.5, 1.6]))
    frame_sz = load_etf_frame("159915", cache_dir=cache_dir)
    np.testing.assert_allclose(frame_sz["close"], [1.5, 1.6])


def test_load_etf_frame_supports_minimal_columns_and_gb18030(tmp_path: Path) -> None:
    cache_dir = tmp_path / "etf_bs"
    dates = ["2020-01-02", "2020-01-03", "2020-01-06"]
    _write_table(cache_dir / "sh510300.csv", ["date", "close"], [[d, c] for d, c in zip(dates, [4.0, 4.1, 4.2])], encoding="utf-8")
    frame = load_etf_frame("510300", cache_dir=cache_dir)
    assert list(frame.columns) == ETF_COLUMNS
    np.testing.assert_allclose(frame["close"], [4.0, 4.1, 4.2])
    for col in ("open", "high", "low", "volume", "amount", "prev_close"):
        assert frame[col].isna().all()

    _write_table(
        cache_dir / "sh511010.csv",
        ["date", "open", "high", "low", "close", "volume", "amount", "prev_close"],
        [[d, 100.0, 100.5, 99.5, 100.2, 1000.0, 100200.0, 100.0] for d in dates],
        encoding="gb18030",
    )
    frame_gb = load_etf_frame("511010", cache_dir=cache_dir)
    np.testing.assert_allclose(frame_gb["close"], [100.2, 100.2, 100.2])


def test_load_etf_frame_sorted_unique_and_validation_errors(tmp_path: Path) -> None:
    cache_dir = tmp_path / "etf_bs"
    dates = ["2020-01-02", "2020-01-03", "2020-01-06"]

    _assert_error(lambda: load_etf_frame("518880", cache_dir=cache_dir), "ETF", "sh518880", "不存在")

    _write_etf(cache_dir / "sh510880.csv", _etf_rows(dates, [2.0, 2.1, 2.2]))
    empty = cache_dir / "sh511880.csv"
    empty.write_bytes(b"")
    _assert_error(lambda: load_etf_frame("511880", cache_dir=cache_dir), "ETF", "sh511880", "空")

    no_close = cache_dir / "sh512880.csv"
    _write_table(no_close, ["date", "open"], [[d, 1.0] for d in dates])
    _assert_error(lambda: load_etf_frame("512880", cache_dir=cache_dir), "ETF", "sh512880", "缺少", "close")

    # 未排序 / 重复日期。
    _write_etf(cache_dir / "sh513880.csv", _etf_rows([dates[1], dates[0], dates[2]], [2.0, 2.1, 2.2]))
    _assert_error(lambda: load_etf_frame("513880", cache_dir=cache_dir), "ETF", "sh513880", "升序")
    _write_etf(cache_dir / "sh514880.csv", _etf_rows([dates[0], dates[0], dates[2]], [2.0, 2.1, 2.2]))
    _assert_error(lambda: load_etf_frame("514880", cache_dir=cache_dir), "ETF", "sh514880", "重复")
    _write_etf(cache_dir / "sh515880.csv", _etf_rows(["not-a-date", dates[1]], [2.0, 2.1]))
    _assert_error(lambda: load_etf_frame("515880", cache_dir=cache_dir), "ETF", "sh515880", "交易日期")


@pytest.mark.parametrize(
    ("close_value", "row"),
    [("0", 2), ("-1", 2), ("nan", 1), ("inf", 1), ("abc", 2), ("", 2)],
)
def test_load_etf_frame_rejects_invalid_close(tmp_path: Path, close_value: str, row: int) -> None:
    cache_dir = tmp_path / "etf_bs"
    dates = ["2020-01-02", "2020-01-03", "2020-01-06"]
    rows = _etf_rows(dates, [2.0, 2.1, 2.2])
    rows[row]["close"] = close_value
    _write_etf(cache_dir / "sh518880.csv", rows)
    _assert_error(
        lambda: load_etf_frame("518880", cache_dir=cache_dir),
        "ETF",
        "sh518880",
        f"第 {row + 1} 行",
        "close",
    )


@pytest.mark.parametrize(
    ("column", "value", "row", "fragment"),
    [
        ("volume", "-1", 2, "volume"),
        ("volume", "abc", 1, "volume"),
        ("amount", "-5", 2, "amount"),
        ("amount", "abc", 1, "amount"),
        ("prev_close", "0", 2, "prev_close"),
        ("prev_close", "abc", 1, "prev_close"),
        ("high", "2.0", 2, "OHLC"),
        ("low", "2.2", 1, "OHLC"),
    ],
)
def test_load_etf_frame_rejects_invalid_optional_columns(
    tmp_path: Path, column: str, value: str, row: int, fragment: str
) -> None:
    cache_dir = tmp_path / "etf_bs"
    dates = ["2020-01-02", "2020-01-03", "2020-01-06"]
    rows = _etf_rows(
        dates,
        [2.0, 2.1, 2.2],
        opens=[2.0, 2.05, 2.15],
        highs=[2.05, 2.15, 2.25],
        lows=[1.95, 2.0, 2.1],
    )
    rows[row][column] = value
    _write_etf(cache_dir / "sh518880.csv", rows)
    _assert_error(
        lambda: load_etf_frame("518880", cache_dir=cache_dir),
        "ETF",
        "sh518880",
        f"第 {row + 1} 行",
        fragment,
    )
