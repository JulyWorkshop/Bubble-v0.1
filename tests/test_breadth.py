"""bubble.breadth 的单元测试：合成迷你 CSV 写到 tmp_path，不触碰真实 stock data。"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from bubble import breadth
from bubble.breadth import (
    BREADTH_COLUMNS,
    DEFAULT_OUT_PATH,
    LIMIT_DOWN_THRESHOLDS,
    PROJECT_ROOT,
    build_breadth,
    load_breadth,
    main,
)

DAY1 = "2024-01-02"
DAY2 = "2024-01-03"
RAW_COLUMNS = ["股票代码", "股票名称", "交易日期", "开盘价", "收盘价", "前收盘价", "成交量"]


def _write_stock_csv(
    directory: Path,
    filename: str,
    rows: list[tuple[str, float, float, float]],
    encoding: str = "gb18030",
) -> Path:
    """写一个迷你行情 CSV；rows 每项为 ``(交易日期, 收盘价, 前收盘价, 成交量)``。"""
    records = [
        {
            "股票代码": Path(filename).stem,
            "股票名称": "测试股",
            "交易日期": date,
            "开盘价": prev_close,
            "收盘价": close,
            "前收盘价": prev_close,
            "成交量": volume,
        }
        for date, close, prev_close, volume in rows
    ]
    path = directory / filename
    pd.DataFrame(records, columns=RAW_COLUMNS).to_csv(
        path, index=False, encoding=encoding
    )
    return path


@pytest.fixture
def breadth_dir(tmp_path: Path) -> Path:
    """两日迷你市场：1 只上涨、1 只模拟主板 ST、2 只跌停、1 只停牌（量 0 / NaN）。"""
    data_dir = tmp_path / "stock data"
    data_dir.mkdir()
    _write_stock_csv(data_dir, "sh600000.csv", [
        # 故意乱序写入，验证输出按日期升序
        (DAY2, 12.1, 11.0, 2000),  # +10% 上涨
        (DAY1, 11.0, 10.0, 1000),  # +10% 上涨
    ])
    _write_stock_csv(data_dir, "sh600001.csv", [
        (DAY1, 9.5, 10.0, 1000),   # -5%，模拟主板 ST：未达 9.7% 阈值
        (DAY2, 9.0, 9.5, 1000),    # -5.26%，同样未达阈值
    ])
    _write_stock_csv(data_dir, "sh600002.csv", [
        (DAY1, 9.0, 10.0, 1000),   # -10% 跌停（主板 9.7%）
        (DAY2, 8.1, 9.0, 1000),    # -10% 跌停
    ])
    _write_stock_csv(data_dir, "sz300001.csv", [
        (DAY1, 8.0, 10.0, 1000),   # -20% 跌停（创业板 20%，边界值）
        (DAY2, 8.8, 8.0, 1000),    # +10% 上涨
    ])
    _write_stock_csv(data_dir, "sz300002.csv", [
        (DAY1, 8.95, 10.0, 1000),  # -10.5%，未达创业板 20% 阈值
        (DAY2, 9.0, 8.95, 1000),   # +0.56% 上涨
    ])
    _write_stock_csv(data_dir, "sz000001.csv", [
        (DAY1, 10.5, 10.0, 0),                  # 成交量=0 停牌（否则会算上涨）
        (DAY2, 9.0, 10.5, float("nan")),        # 成交量 NaN 停牌（否则会算跌停）
    ])
    return data_dir


def test_module_constants():
    assert BREADTH_COLUMNS == ("date", "up_count", "limit_down_count", "total")
    assert LIMIT_DOWN_THRESHOLDS == {"main": 0.097, "创业板": 0.20, "科创板": 0.20}
    assert PROJECT_ROOT == Path(breadth.__file__).resolve().parent.parent
    assert DEFAULT_OUT_PATH == PROJECT_ROOT / "data" / "derived" / "breadth.csv"


def test_build_aggregates_counts_per_date(breadth_dir: Path, tmp_path: Path):
    out = tmp_path / "out" / "breadth.csv"
    df = build_breadth(breadth_dir, out)

    assert tuple(df.columns) == BREADTH_COLUMNS
    assert list(df.columns) == list(BREADTH_COLUMNS)
    assert df["date"].dtype == "datetime64[ns]"
    assert df["date"].is_monotonic_increasing
    assert df["date"].tolist() == [pd.Timestamp("2024-01-02"), pd.Timestamp("2024-01-03")]
    assert df.index.tolist() == [0, 1]

    day1 = df.iloc[0]
    assert day1["up_count"] == 1
    assert day1["limit_down_count"] == 2  # sh600002 与 sz300001
    assert day1["total"] == 5  # 6 个文件 - 1 只停牌

    day2 = df.iloc[1]
    assert day2["up_count"] == 3  # sh600000 / sz300001 / sz300002
    assert day2["limit_down_count"] == 1  # 仅 sh600002；停牌的 sz000001 不计
    assert day2["total"] == 5


def test_build_writes_csv_and_load_roundtrip(breadth_dir: Path, tmp_path: Path):
    out = tmp_path / "nested" / "derived" / "breadth.csv"
    built = build_breadth(breadth_dir, out)
    assert out.exists()

    loaded = load_breadth(out)
    assert loaded.equals(built)
    assert tuple(loaded.columns) == BREADTH_COLUMNS
    assert loaded["date"].dtype == "datetime64[ns]"

    bad = tmp_path / "bad_breadth.csv"
    pd.DataFrame({
        "date": ["2024-01-02"],
        "up_count": [1],
        "limit_down_count": [0],
    }).to_csv(bad, index=False)
    with pytest.raises(ValueError) as excinfo:
        load_breadth(bad)
    message = str(excinfo.value)
    assert "total" in message
    assert str(bad) in message


def test_load_breadth_sorts_dates_and_keeps_exact_columns(tmp_path: Path):
    path = tmp_path / "breadth.csv"
    pd.DataFrame({
        "note": ["d2", "d1"],
        "date": ["2024-01-03", "2024-01-02"],
        "total": [5, 5],
        "limit_down_count": [1, 2],
        "up_count": [3, 1],
    }).to_csv(path, index=False)

    df = load_breadth(path)
    assert tuple(df.columns) == BREADTH_COLUMNS
    assert df["date"].dtype == "datetime64[ns]"
    assert df["date"].tolist() == [pd.Timestamp("2024-01-02"), pd.Timestamp("2024-01-03")]
    assert df["up_count"].tolist() == [1, 3]
    assert df.index.tolist() == [0, 1]


def test_build_missing_or_empty_dir_raises(tmp_path: Path):
    out = tmp_path / "out.csv"

    missing = tmp_path / "no_such_dir"
    with pytest.raises(ValueError) as excinfo:
        build_breadth(missing, out)
    assert str(missing) in str(excinfo.value)

    empty = tmp_path / "empty_dir"
    empty.mkdir()
    with pytest.raises(ValueError) as excinfo:
        build_breadth(empty, out)
    assert str(empty) in str(excinfo.value)

    not_a_dir = tmp_path / "a_file.csv"
    not_a_dir.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError) as excinfo:
        build_breadth(not_a_dir, out)
    assert str(not_a_dir) in str(excinfo.value)

    assert not out.exists()


def test_missing_required_column_raises(tmp_path: Path):
    bad = tmp_path / "sh600000.csv"
    pd.DataFrame({
        "股票代码": ["sh600000"],
        "交易日期": [DAY1],
        "收盘价": [11.0],
        "成交量": [1000.0],
    }).to_csv(bad, index=False, encoding="gb18030")
    out = tmp_path / "out" / "breadth.csv"

    with pytest.raises(ValueError) as excinfo:
        build_breadth(tmp_path, out)
    message = str(excinfo.value)
    assert "sh600000.csv" in message
    assert "前收盘价" in message
    assert not out.exists()


def test_cli_build_returns_zero_and_writes_output(
    breadth_dir: Path, tmp_path: Path, capsys
):
    out = tmp_path / "cli_out" / "breadth.csv"
    rc = main(["build", "--data-dir", str(breadth_dir), "--out", str(out)])

    assert rc == 0
    assert out.exists()
    loaded = load_breadth(out)
    assert len(loaded) == 2
    captured = capsys.readouterr()
    assert str(out) in captured.out
    assert captured.err == ""


def test_cli_error_returns_two_and_reports_to_stderr(tmp_path: Path, capsys):
    missing = tmp_path / "missing_dir"
    out = tmp_path / "out.csv"
    rc = main(["build", "--data-dir", str(missing), "--out", str(out)])

    assert rc == 2
    assert not out.exists()
    captured = capsys.readouterr()
    assert str(missing) in captured.err
    assert captured.out == ""


def test_build_default_out_path_when_out_is_none(
    breadth_dir: Path, tmp_path: Path, monkeypatch
):
    default = tmp_path / "data" / "derived" / "breadth.csv"
    monkeypatch.setattr(breadth, "DEFAULT_OUT_PATH", default)

    df = build_breadth(breadth_dir)
    assert default.exists()
    assert load_breadth().equals(df)


def test_board_thresholds_by_code_prefix(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    # sh688001 用 UTF-8-sig 写入，验证 utf-8-sig 优先路径与 68 的 20% 阈值
    _write_stock_csv(
        data_dir, "sh688001.csv", [(DAY1, 9.0, 10.0, 1000)], encoding="utf-8-sig"
    )  # 科创板 -10%：未达 20%
    _write_stock_csv(data_dir, "sh688002.csv", [(DAY1, 8.0, 10.0, 1000)])  # 科创板 -20%：跌停
    _write_stock_csv(data_dir, "sz300001.csv", [(DAY1, 9.0, 10.0, 1000)])  # 创业板 -10%：未达 20%
    _write_stock_csv(data_dir, "sz000150.csv", [(DAY1, 9.0, 10.0, 1000)])  # 深市主板 -10%：跌停

    df = build_breadth(data_dir, tmp_path / "out.csv")
    row = df.iloc[0]
    assert row["up_count"] == 0
    assert row["limit_down_count"] == 2  # sh688002 + sz000150
    assert row["total"] == 4


def test_invalid_filename_raises(tmp_path: Path):
    _write_stock_csv(tmp_path, "bad.csv", [(DAY1, 11.0, 10.0, 1000)])
    with pytest.raises(ValueError) as excinfo:
        build_breadth(tmp_path, tmp_path / "out.csv")
    assert "bad.csv" in str(excinfo.value)


def test_all_suspended_yields_empty_table_with_schema(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _write_stock_csv(data_dir, "sh600000.csv", [(DAY1, 11.0, 10.0, 0)])
    out = tmp_path / "out" / "breadth.csv"

    df = build_breadth(data_dir, out)
    assert df.empty
    assert tuple(df.columns) == BREADTH_COLUMNS
    assert df["date"].dtype == "datetime64[ns]"
    assert load_breadth(out).equals(df)
