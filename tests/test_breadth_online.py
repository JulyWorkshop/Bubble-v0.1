"""bubble.breadth_online 的单元测试：全部在 tmp_path 内，不触碰真实 data/derived。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from bubble import breadth_online
from bubble.breadth import BREADTH_COLUMNS, load_breadth
from bubble.breadth_online import (
    DEFAULT_ONLINE_PATH,
    PROJECT_ROOT,
    append_breadth_row,
    build_parser,
    load_combined_breadth,
    main,
    run,
)

HEADER = "date,up_count,limit_down_count,total"
DAY1 = "2024-01-02"
DAY2 = "2024-01-03"
DAY3 = "2024-01-04"
DAY4 = "2024-01-05"


def _row(day: str, up: int, down: int, total: int) -> dict:
    return {
        "date": day,
        "up_count": up,
        "limit_down_count": down,
        "total": total,
    }


def _write_history(path: Path, rows: list[tuple[str, int, int, int]]) -> Path:
    """写一份历史广度 CSV（日期为 YYYY-MM-DD 字符串）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows, columns=list(BREADTH_COLUMNS)).to_csv(path, index=False)
    return path


def _write_online(path: Path, rows: list[dict]) -> Path:
    """按给定字典逐行写在线广度 CSV（可构造非法单元格）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def _leftover_tmp_files(directory: Path) -> list[Path]:
    return [p for p in directory.iterdir() if p.name.endswith(".tmp")]


# ---------------------------------------------------------------------------
# 常量 / 导出
# ---------------------------------------------------------------------------


def test_module_constants_and_exports():
    assert PROJECT_ROOT == Path(breadth_online.__file__).resolve().parent.parent
    assert DEFAULT_ONLINE_PATH == PROJECT_ROOT / "data" / "derived" / "breadth_online.csv"
    assert BREADTH_COLUMNS == ("date", "up_count", "limit_down_count", "total")

    for name in (
        "DEFAULT_ONLINE_PATH",
        "append_breadth_row",
        "load_combined_breadth",
        "build_parser",
        "run",
        "main",
    ):
        assert name in breadth_online.__all__
    assert callable(build_parser)
    assert callable(run)
    assert callable(main)


def test_build_parser_defaults_and_required_arguments():
    parser = build_parser()
    args = parser.parse_args([
        "add",
        "--date",
        "20240102",
        "--up-count",
        "10",
        "--limit-down-count",
        "2",
        "--total",
        "100",
    ])
    assert args.command == "add"
    assert args.date == "20240102"
    assert args.up_count == 10
    assert args.limit_down_count == 2
    assert args.total == 100
    assert args.path == str(DEFAULT_ONLINE_PATH)


# ---------------------------------------------------------------------------
# append_breadth_row：建表 / 追加 / 幂等 / 冲突 / 乱序
# ---------------------------------------------------------------------------


def test_append_creates_parent_file_header_and_row(tmp_path: Path):
    path = tmp_path / "nested" / "derived" / "breadth_online.csv"
    df = append_breadth_row(
        path, date="20240102", up_count=10, limit_down_count=2, total=100
    )

    assert path.is_file()
    assert tuple(df.columns) == BREADTH_COLUMNS
    assert list(df.columns) == list(BREADTH_COLUMNS)
    assert df["date"].dtype == "datetime64[ns]"
    for col in ("up_count", "limit_down_count", "total"):
        assert df[col].dtype == "int64"
    assert df.index.tolist() == [0]
    assert df.loc[0, "date"] == pd.Timestamp("2024-01-02 00:00:00")
    assert df.loc[0, "up_count"] == 10
    assert df.loc[0, "limit_down_count"] == 2
    assert df.loc[0, "total"] == 100

    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")  # UTF-8 无 BOM
    assert b"\r" not in raw  # LF 换行
    assert raw == b"date,up_count,limit_down_count,total\n2024-01-02,10,2,100\n"
    assert _leftover_tmp_files(path.parent) == []

    loaded = load_breadth(path)
    pd.testing.assert_frame_equal(loaded, df)


def test_append_multiple_rows_chronological_and_date_formats(tmp_path: Path):
    path = tmp_path / "breadth_online.csv"
    first = append_breadth_row(
        path, date="20240102", up_count=10, limit_down_count=2, total=100
    )
    second = append_breadth_row(
        path, date="2024-01-03", up_count=20, limit_down_count=3, total=200
    )
    third = append_breadth_row(
        path, date="20240105", up_count=30, limit_down_count=4, total=300
    )

    assert len(first) == 1
    assert len(second) == 2
    assert len(third) == 3
    assert second["date"].dtype == "datetime64[ns]"
    assert third["date"].tolist() == [
        pd.Timestamp("2024-01-02"),
        pd.Timestamp("2024-01-03"),
        pd.Timestamp("2024-01-05"),
    ]
    assert third["up_count"].tolist() == [10, 20, 30]
    assert third["limit_down_count"].tolist() == [2, 3, 4]
    assert third["total"].tolist() == [100, 200, 300]
    assert third.index.tolist() == [0, 1, 2]

    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines == [
        HEADER,
        "2024-01-02,10,2,100",
        "2024-01-03,20,3,200",
        "2024-01-05,30,4,300",
    ]
    pd.testing.assert_frame_equal(load_breadth(path), third)


def test_append_idempotent_same_date_same_counts_does_not_rewrite(
    tmp_path: Path, monkeypatch
):
    path = tmp_path / "breadth_online.csv"
    first = append_breadth_row(
        path, date="20240102", up_count=10, limit_down_count=2, total=100
    )
    bytes_before = path.read_bytes()
    mtime_before = path.stat().st_mtime_ns

    def _forbidden_replace(*args, **kwargs):  # pragma: no cover - 不应被调用
        raise AssertionError("幂等追加不应重写文件")

    monkeypatch.setattr(breadth_online.os, "replace", _forbidden_replace)
    again = append_breadth_row(
        path, date="2024-01-02", up_count=10, limit_down_count=2, total=100
    )

    pd.testing.assert_frame_equal(again, first)
    assert path.read_bytes() == bytes_before
    assert path.stat().st_mtime_ns == mtime_before
    assert len(load_breadth(path)) == 1


@pytest.mark.parametrize(
    "up_count,limit_down_count,total",
    [(11, 2, 100), (10, 3, 100), (10, 2, 101)],
)
def test_append_same_date_different_counts_raises(
    tmp_path: Path, up_count: int, limit_down_count: int, total: int
):
    path = tmp_path / "breadth_online.csv"
    append_breadth_row(path, date="20240102", up_count=10, limit_down_count=2, total=100)
    bytes_before = path.read_bytes()

    with pytest.raises(ValueError) as excinfo:
        append_breadth_row(
            path,
            date="2024-01-02",
            up_count=up_count,
            limit_down_count=limit_down_count,
            total=total,
        )
    message = str(excinfo.value)
    assert "2024-01-02" in message
    assert str(path) in message
    assert "10" in message and "2" in message and "100" in message
    assert path.read_bytes() == bytes_before
    assert len(load_breadth(path)) == 1


@pytest.mark.parametrize("new_date", ["2024-01-04", "2024-01-02"])
def test_append_earlier_than_max_date_raises(tmp_path: Path, new_date: str):
    path = tmp_path / "breadth_online.csv"
    append_breadth_row(path, date="2024-01-03", up_count=1, limit_down_count=0, total=10)
    append_breadth_row(path, date="2024-01-05", up_count=2, limit_down_count=0, total=10)
    bytes_before = path.read_bytes()

    with pytest.raises(ValueError) as excinfo:
        append_breadth_row(
            path, date=new_date, up_count=1, limit_down_count=0, total=10
        )
    message = str(excinfo.value)
    assert new_date in message
    assert "2024-01-05" in message
    assert str(path) in message
    assert path.read_bytes() == bytes_before


def test_append_earlier_existing_date_even_with_identical_counts_raises(tmp_path: Path):
    path = tmp_path / "breadth_online.csv"
    append_breadth_row(path, date="2024-01-02", up_count=1, limit_down_count=0, total=10)
    append_breadth_row(path, date="2024-01-05", up_count=2, limit_down_count=0, total=10)

    with pytest.raises(ValueError):
        append_breadth_row(
            path, date="20240102", up_count=1, limit_down_count=0, total=10
        )


def test_append_accepts_header_only_existing_file(tmp_path: Path):
    path = tmp_path / "breadth_online.csv"
    path.write_text(HEADER + "\n", encoding="utf-8")

    df = append_breadth_row(
        path, date="20240102", up_count=5, limit_down_count=1, total=50
    )
    assert len(df) == 1
    assert df.loc[0, "up_count"] == 5
    pd.testing.assert_frame_equal(load_breadth(path), df)


# ---------------------------------------------------------------------------
# append_breadth_row：参数校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [
        {"up_count": -1, "limit_down_count": 0, "total": 10},
        {"up_count": 0, "limit_down_count": -1, "total": 10},
        {"up_count": 0, "limit_down_count": 0, "total": -1},
        {"up_count": 0, "limit_down_count": 0, "total": 0},
        {"up_count": 6, "limit_down_count": 5, "total": 10},  # up + down > total
        {"up_count": 10, "limit_down_count": 1, "total": 10},  # up + down > total
        {"up_count": 1.0, "limit_down_count": 0, "total": 10},
        {"up_count": 0, "limit_down_count": 1.5, "total": 10},
        {"up_count": 0, "limit_down_count": 0, "total": 10.0},
        {"up_count": "1", "limit_down_count": 0, "total": 10},
        {"up_count": 0, "limit_down_count": "0", "total": "10"},
        {"up_count": None, "limit_down_count": 0, "total": 10},
        {"up_count": True, "limit_down_count": 0, "total": 10},
        {"up_count": 0, "limit_down_count": False, "total": 10},
        {"up_count": 0, "limit_down_count": 0, "total": True},
        {"up_count": np.bool_(True), "limit_down_count": 0, "total": 10},
    ],
)
def test_append_rejects_invalid_counts(tmp_path: Path, kwargs: dict):
    path = tmp_path / "breadth_online.csv"
    with pytest.raises(ValueError):
        append_breadth_row(path, date="20240102", **kwargs)
    assert not path.exists()
    assert _leftover_tmp_files(tmp_path) == []


@pytest.mark.parametrize(
    "kwargs",
    [
        {"up_count": 6, "limit_down_count": 5, "total": 10},
        {"up_count": 10, "limit_down_count": 1, "total": 10},
    ],
)
def test_append_invariant_error_message_names_counts(
    tmp_path: Path, kwargs: dict
):
    path = tmp_path / "breadth_online.csv"
    with pytest.raises(ValueError) as excinfo:
        append_breadth_row(path, date="20240102", **kwargs)
    message = str(excinfo.value)
    assert "total" in message
    assert str(kwargs["total"]) in message
    assert not path.exists()


def test_append_boundary_counts_accepted(tmp_path: Path):
    path = tmp_path / "breadth_online.csv"
    df = append_breadth_row(
        path, date="20240102", up_count=10, limit_down_count=0, total=10
    )
    assert df.loc[0, "up_count"] + df.loc[0, "limit_down_count"] == df.loc[0, "total"]

    df2 = append_breadth_row(
        path, date="2024-01-03", up_count=0, limit_down_count=0, total=1
    )
    assert len(df2) == 2
    assert df2.loc[1, "total"] == 1


def test_append_accepts_numpy_integers(tmp_path: Path):
    path = tmp_path / "breadth_online.csv"
    df = append_breadth_row(
        path,
        date="20240102",
        up_count=np.int64(10),
        limit_down_count=np.int32(2),
        total=np.int16(100),
    )
    assert df["up_count"].dtype == "int64"
    assert df["limit_down_count"].dtype == "int64"
    assert df["total"].dtype == "int64"
    assert df.iloc[0].tolist()[1:] == [10, 2, 100]


@pytest.mark.parametrize(
    "bad_date",
    [
        "",
        "2024-1-2",
        "2024012",
        "202401021",
        "2024/01/02",
        "2024-01-02 00:00:00",
        "20240102 ",
        "not-a-date",
        "20240230",
        "2024-02-30",
        "20241301",
        20240102,
        None,
    ],
)
def test_append_rejects_invalid_date(tmp_path: Path, bad_date):
    path = tmp_path / "breadth_online.csv"
    with pytest.raises(ValueError):
        append_breadth_row(
            path, date=bad_date, up_count=1, limit_down_count=0, total=10
        )
    assert not path.exists()
    assert _leftover_tmp_files(tmp_path) == []


# ---------------------------------------------------------------------------
# append_breadth_row：既有文件严格校验 + 原子写
# ---------------------------------------------------------------------------


def test_append_existing_file_missing_column_names_path(tmp_path: Path):
    path = tmp_path / "breadth_online.csv"
    path.write_text("date,up_count,limit_down_count\n2024-01-02,1,0\n", encoding="utf-8")

    with pytest.raises(ValueError) as excinfo:
        append_breadth_row(
            path, date="2024-01-03", up_count=1, limit_down_count=0, total=10
        )
    message = str(excinfo.value)
    assert str(path) in message
    assert "total" in message


def test_append_existing_file_extra_column_names_path(tmp_path: Path):
    path = tmp_path / "breadth_online.csv"
    path.write_text(
        f"{HEADER},note\n2024-01-02,1,0,10,hello\n", encoding="utf-8"
    )

    with pytest.raises(ValueError) as excinfo:
        append_breadth_row(
            path, date="2024-01-03", up_count=1, limit_down_count=0, total=10
        )
    message = str(excinfo.value)
    assert str(path) in message
    assert "note" in message


@pytest.mark.parametrize(
    "content",
    [
        "",  # 零字节文件
        f"{HEADER}\n",  # 仅表头：合法空表，不在此列
    ],
)
def test_append_existing_empty_file_cases(tmp_path: Path, content: str):
    path = tmp_path / "breadth_online.csv"
    path.write_text(content, encoding="utf-8")
    if content == "":
        with pytest.raises(ValueError) as excinfo:
            append_breadth_row(
                path, date="2024-01-03", up_count=1, limit_down_count=0, total=10
            )
        assert str(path) in str(excinfo.value)
    else:
        df = append_breadth_row(
            path, date="2024-01-03", up_count=1, limit_down_count=0, total=10
        )
        assert len(df) == 1


@pytest.mark.parametrize(
    "body,expected_fragment",
    [
        ("2024-01-02,-1,0,10\n", "up_count"),
        ("2024-01-02,1,0,0\n", "total"),
        ("2024-01-02,6,5,10\n", "total"),
        ("2024-01-02,abc,0,10\n", "up_count"),
        ("2024-01-02,1,1.5,10\n", "limit_down_count"),
        ("2024-01-02,1,,10\n", "limit_down_count"),
        ("2024-01-02,1,0,10\n2024-01-02,1,0,10\n", "2024-01-02"),
        ("2024-01-03,1,0,10\n2024-01-02,1,0,10\n", "2024-01-02"),
        ("2024-01-02 10:00:00,1,0,10\n", "2024-01-02"),
        ("not-a-date,1,0,10\n", "date"),
    ],
)
def test_append_existing_file_invalid_content_names_path(
    tmp_path: Path, body: str, expected_fragment: str
):
    path = tmp_path / "breadth_online.csv"
    path.write_text(HEADER + "\n" + body, encoding="utf-8")
    bytes_before = path.read_bytes()

    with pytest.raises(ValueError) as excinfo:
        append_breadth_row(
            path, date="2025-01-02", up_count=1, limit_down_count=0, total=10
        )
    message = str(excinfo.value)
    assert str(path) in message
    assert expected_fragment in message
    assert path.read_bytes() == bytes_before
    assert _leftover_tmp_files(tmp_path) == []


def test_append_atomic_write_failure_keeps_original_and_cleans_temp(
    tmp_path: Path, monkeypatch
):
    path = tmp_path / "breadth_online.csv"
    first = append_breadth_row(
        path, date="20240102", up_count=10, limit_down_count=2, total=100
    )
    bytes_before = path.read_bytes()

    def _boom(src, dst):
        raise OSError("模拟 os.replace 失败")

    monkeypatch.setattr(breadth_online.os, "replace", _boom)
    with pytest.raises(OSError):
        append_breadth_row(
            path, date="20240103", up_count=20, limit_down_count=3, total=200
        )

    assert path.read_bytes() == bytes_before
    assert _leftover_tmp_files(tmp_path) == []
    pd.testing.assert_frame_equal(load_breadth(path), first)


def test_append_returns_independent_frame(tmp_path: Path):
    path = tmp_path / "breadth_online.csv"
    df = append_breadth_row(
        path, date="20240102", up_count=10, limit_down_count=2, total=100
    )
    df.loc[0, "up_count"] = 999
    reloaded = load_breadth(path)
    assert reloaded.loc[0, "up_count"] == 10


# ---------------------------------------------------------------------------
# load_combined_breadth
# ---------------------------------------------------------------------------


def test_load_combined_returns_history_copy_when_online_none_or_missing(tmp_path: Path):
    history_path = _write_history(
        tmp_path / "history.csv", [(DAY1, 10, 2, 100), (DAY2, 20, 3, 200)]
    )
    history = load_breadth(history_path)

    combined_none = load_combined_breadth(history_path)
    combined_none_missing = load_combined_breadth(history_path, None)
    missing_path = tmp_path / "no_such_online.csv"
    combined_missing = load_combined_breadth(history_path, missing_path)

    pd.testing.assert_frame_equal(combined_none, history)
    pd.testing.assert_frame_equal(combined_none_missing, history)
    pd.testing.assert_frame_equal(combined_missing, history)
    assert not missing_path.exists()
    assert tuple(combined_missing.columns) == BREADTH_COLUMNS
    assert combined_missing["date"].dtype == "datetime64[ns]"
    for col in ("up_count", "limit_down_count", "total"):
        assert combined_missing[col].dtype == "int64"

    # 返回的是副本：修改结果不影响后续读取
    combined_missing.loc[0, "up_count"] = 999
    pd.testing.assert_frame_equal(load_combined_breadth(history_path), history)


def test_load_combined_concatenates_sorted_with_canonical_schema(tmp_path: Path):
    history_path = _write_history(
        tmp_path / "history.csv", [(DAY2, 20, 3, 200), (DAY1, 10, 2, 100)]
    )
    online_path = tmp_path / "online.csv"
    append_breadth_row(
        online_path, date="20240104", up_count=30, limit_down_count=4, total=300
    )
    append_breadth_row(
        online_path, date="20240105", up_count=40, limit_down_count=5, total=400
    )

    combined = load_combined_breadth(history_path, online_path)
    assert tuple(combined.columns) == BREADTH_COLUMNS
    assert combined["date"].dtype == "datetime64[ns]"
    for col in ("up_count", "limit_down_count", "total"):
        assert combined[col].dtype == "int64"
    assert combined["date"].tolist() == [
        pd.Timestamp("2024-01-02"),
        pd.Timestamp("2024-01-03"),
        pd.Timestamp("2024-01-04"),
        pd.Timestamp("2024-01-05"),
    ]
    assert combined.index.tolist() == [0, 1, 2, 3]
    assert combined["up_count"].tolist() == [10, 20, 30, 40]
    assert combined["limit_down_count"].tolist() == [2, 3, 4, 5]
    assert combined["total"].tolist() == [100, 200, 300, 400]


def test_load_combined_empty_online_and_reordered_columns(tmp_path: Path):
    history_path = _write_history(tmp_path / "history.csv", [(DAY1, 10, 2, 100)])
    history = load_breadth(history_path)

    header_only = tmp_path / "online_header_only.csv"
    header_only.write_text(HEADER + "\n", encoding="utf-8")
    pd.testing.assert_frame_equal(load_combined_breadth(history_path, header_only), history)

    # 四列齐全但顺序不同（数值以 1.0 形式书写）：允许，输出按 BREADTH_COLUMNS 排列
    reordered = tmp_path / "online_reordered.csv"
    reordered.write_text(
        "total,limit_down_count,date,up_count\n300.0,4.0,2024-01-04,30.0\n",
        encoding="utf-8",
    )
    combined = load_combined_breadth(history_path, reordered)
    assert tuple(combined.columns) == BREADTH_COLUMNS
    assert combined["date"].tolist() == [
        pd.Timestamp("2024-01-02"),
        pd.Timestamp("2024-01-04"),
    ]
    assert combined["up_count"].tolist() == [10, 30]
    assert combined["limit_down_count"].tolist() == [2, 4]
    assert combined["total"].tolist() == [100, 300]
    for col in ("up_count", "limit_down_count", "total"):
        assert combined[col].dtype == "int64"


def test_load_combined_overlap_raises_naming_first_overlap_date(tmp_path: Path):
    history_path = _write_history(
        tmp_path / "history.csv",
        [(DAY1, 10, 2, 100), (DAY3, 30, 4, 300), (DAY4, 40, 5, 400)],
    )
    online_path = _write_online(
        tmp_path / "online.csv",
        [
            _row(DAY2, 20, 3, 200),
            _row(DAY3, 30, 4, 300),
            _row(DAY4, 40, 5, 400),
        ],
    )

    with pytest.raises(ValueError) as excinfo:
        load_combined_breadth(history_path, online_path)
    message = str(excinfo.value)
    assert "2024-01-04" in message
    assert "2024-01-05" not in message
    assert str(history_path) in message
    assert str(online_path) in message


@pytest.mark.parametrize(
    "content,expected_fragment",
    [
        ("date,up_count,limit_down_count\n2024-01-04,30,4\n", "total"),
        (
            "date,up_count,limit_down_count,total,note\n"
            "2024-01-04,30,4,300,hello\n",
            "note",
        ),
        (
            "date,up_count,limit_down_count,total\n"
            "2024-01-04,30,4,300\n2024-01-04,30,4,300\n",
            "2024-01-04",
        ),
        (
            "date,up_count,limit_down_count,total\n"
            "2024-01-05,30,4,300\n2024-01-04,30,4,300\n",
            "2024-01-04",
        ),
        ("date,up_count,limit_down_count,total\n2024-01-04,abc,4,300\n", "up_count"),
        ("date,up_count,limit_down_count,total\n2024-01-04,30,4.5,300\n", "limit_down_count"),
        ("date,up_count,limit_down_count,total\n2024-01-04,-1,4,300\n", "up_count"),
        ("date,up_count,limit_down_count,total\n2024-01-04,30,4,0\n", "total"),
        ("date,up_count,limit_down_count,total\n2024-01-04,300,4,300\n", "total"),
        (
            "date,up_count,limit_down_count,total\n2024-01-04 10:00:00,30,4,300\n",
            "2024-01-04",
        ),
        ("date,up_count,limit_down_count,total\nnot-a-date,30,4,300\n", "date"),
        ("", "在线广度文件"),
    ],
)
def test_load_combined_validates_online_file_names_path(
    tmp_path: Path, content: str, expected_fragment: str
):
    history_path = _write_history(tmp_path / "history.csv", [(DAY1, 10, 2, 100)])
    online_path = tmp_path / "online.csv"
    online_path.write_text(content, encoding="utf-8")

    with pytest.raises(ValueError) as excinfo:
        load_combined_breadth(history_path, online_path)
    message = str(excinfo.value)
    assert str(online_path) in message
    assert expected_fragment in message


def test_load_combined_history_missing_or_invalid_raises(tmp_path: Path):
    online_path = _write_online(tmp_path / "online.csv", [_row(DAY4, 30, 4, 300)])

    missing_history = tmp_path / "no_history.csv"
    with pytest.raises(ValueError) as excinfo:
        load_combined_breadth(missing_history, online_path)
    assert str(missing_history) in str(excinfo.value)

    bad_history = tmp_path / "bad_history.csv"
    bad_history.write_text("date,up_count\n2024-01-02,1\n", encoding="utf-8")
    with pytest.raises(ValueError) as excinfo:
        load_combined_breadth(bad_history, online_path)
    assert str(bad_history) in str(excinfo.value)


def test_load_combined_online_path_is_directory_raises(tmp_path: Path):
    history_path = _write_history(tmp_path / "history.csv", [(DAY1, 10, 2, 100)])
    online_dir = tmp_path / "online_dir"
    online_dir.mkdir()
    with pytest.raises(ValueError) as excinfo:
        load_combined_breadth(history_path, online_dir)
    assert str(online_dir) in str(excinfo.value)


# ---------------------------------------------------------------------------
# CLI: run / main
# ---------------------------------------------------------------------------


def test_cli_run_and_main_success_returns_zero_and_prints_summary(
    tmp_path: Path, capsys
):
    path = tmp_path / "cli" / "breadth_online.csv"
    argv = [
        "add",
        "--date",
        "20240102",
        "--up-count",
        "10",
        "--limit-down-count",
        "2",
        "--total",
        "100",
        "--path",
        str(path),
    ]
    rc = run(argv)
    assert rc == 0
    captured = capsys.readouterr()
    assert str(path) in captured.out
    assert "2024-01-02" in captured.out
    assert "10" in captured.out and "100" in captured.out
    assert captured.err == ""
    loaded = load_breadth(path)
    assert len(loaded) == 1
    assert loaded.loc[0, "up_count"] == 10
    assert loaded.loc[0, "limit_down_count"] == 2
    assert loaded.loc[0, "total"] == 100

    # 同一日期完全相同：幂等，仍返回 0
    rc_same = main(argv)
    assert rc_same == 0
    captured = capsys.readouterr()
    assert str(path) in captured.out
    assert captured.err == ""
    assert len(load_breadth(path)) == 1

    # 通过 main 追加下一交易日（含 YYYY-MM-DD 与 YYYYMMDD 两种格式）
    rc2 = main([
        "add",
        "--date",
        "2024-01-03",
        "--up-count",
        "20",
        "--limit-down-count",
        "3",
        "--total",
        "200",
        "--path",
        str(path),
    ])
    assert rc2 == 0
    captured = capsys.readouterr()
    assert "2024-01-03" in captured.out
    assert captured.err == ""
    assert load_breadth(path)["up_count"].tolist() == [10, 20]


def test_cli_error_returns_two_and_prints_error_to_stderr(tmp_path: Path, capsys):
    path = tmp_path / "breadth_online.csv"
    ok_args = [
        "add",
        "--date",
        "20240102",
        "--up-count",
        "10",
        "--limit-down-count",
        "2",
        "--total",
        "100",
        "--path",
        str(path),
    ]
    assert main(ok_args) == 0
    capsys.readouterr()
    bytes_before = path.read_bytes()

    # 冲突（同日期不同值）——run 与 main 都返回 2，错误到 stderr
    conflict = [
        "add",
        "--date",
        "2024-01-02",
        "--up-count",
        "11",
        "--limit-down-count",
        "2",
        "--total",
        "100",
        "--path",
        str(path),
    ]
    rc = run(conflict)
    assert rc == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("错误：")
    assert "2024-01-02" in captured.err

    rc = main(conflict)
    assert rc == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("错误：")

    # 乱序日期
    rc = main([
        "add",
        "--date",
        "2024-01-01",
        "--up-count",
        "1",
        "--limit-down-count",
        "0",
        "--total",
        "10",
        "--path",
        str(path),
    ])
    assert rc == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("错误：")
    assert "2024-01-01" in captured.err

    # 负数 / 非整数值（走 ValueError -> 2）
    for bad_args in (
        ["--up-count", "-1", "--limit-down-count", "0", "--total", "10"],
        ["--up-count", "6", "--limit-down-count", "5", "--total", "10"],
        ["--up-count", "0", "--limit-down-count", "0", "--total", "0"],
    ):
        rc = main(["add", "--date", "2024-01-03", *bad_args, "--path", str(path)])
        assert rc == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err.startswith("错误：")

    # 非法日期格式
    rc = main([
        "add",
        "--date",
        "2024-1-3",
        "--up-count",
        "1",
        "--limit-down-count",
        "0",
        "--total",
        "10",
        "--path",
        str(path),
    ])
    assert rc == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("错误：")

    assert path.read_bytes() == bytes_before


def test_cli_missing_or_non_int_arguments_exit_two(tmp_path: Path, capsys):
    path = tmp_path / "breadth_online.csv"
    with pytest.raises(SystemExit) as excinfo:
        main(["add", "--date", "20240102", "--up-count", "1", "--path", str(path)])
    assert excinfo.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "错误" in captured.err or "error" in captured.err

    for bad_count in ("1.0", "abc"):
        capsys.readouterr()
        with pytest.raises(SystemExit) as excinfo:
            main([
                "add",
                "--date",
                "20240102",
                "--up-count",
                bad_count,
                "--limit-down-count",
                "0",
                "--total",
                "10",
                "--path",
                str(path),
            ])
        assert excinfo.value.code == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "error" in captured.err
        assert not path.exists()


def test_cli_default_path_uses_module_constant(
    tmp_path: Path, monkeypatch, capsys
):
    default = tmp_path / "data" / "derived" / "breadth_online.csv"
    monkeypatch.setattr(breadth_online, "DEFAULT_ONLINE_PATH", default)

    rc = main([
        "add",
        "--date",
        "20240102",
        "--up-count",
        "5",
        "--limit-down-count",
        "1",
        "--total",
        "50",
    ])
    assert rc == 0
    captured = capsys.readouterr()
    assert str(default) in captured.out
    assert captured.err == ""
    assert default.is_file()
    loaded = load_breadth(default)
    assert len(loaded) == 1
    assert loaded.loc[0, "up_count"] == 5
    assert loaded.loc[0, "limit_down_count"] == 1
    assert loaded.loc[0, "total"] == 50


# ---------------------------------------------------------------------------
# Fix round 1：ns 日期范围 / int64 计数上限
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_date", ["9999-12-31", "2262-04-12", "0001-01-01"])
def test_load_combined_out_of_range_online_date_raises_valueerror_naming_path(
    tmp_path: Path, bad_date: str
):
    history_path = _write_history(tmp_path / "history.csv", [(DAY1, 10, 2, 100)])
    online_path = tmp_path / "online.csv"
    online_path.write_text(f"{HEADER}\n{bad_date},10,2,100\n", encoding="utf-8")

    with pytest.raises(ValueError) as excinfo:
        load_combined_breadth(history_path, online_path)
    message = str(excinfo.value)
    assert str(online_path) in message
    assert "date" in message


@pytest.mark.parametrize("bad_date", ["9999-12-31", "2262-04-12", "0001-01-01"])
def test_append_existing_out_of_range_date_raises_valueerror_naming_path(
    tmp_path: Path, bad_date: str
):
    path = tmp_path / "breadth_online.csv"
    path.write_text(f"{HEADER}\n{bad_date},10,2,100\n", encoding="utf-8")
    bytes_before = path.read_bytes()

    with pytest.raises(ValueError) as excinfo:
        append_breadth_row(
            path, date="2024-01-02", up_count=1, limit_down_count=0, total=10
        )
    message = str(excinfo.value)
    assert str(path) in message
    assert "date" in message
    assert path.read_bytes() == bytes_before
    assert _leftover_tmp_files(tmp_path) == []


@pytest.mark.parametrize(
    "kwargs,expected_field",
    [
        ({"up_count": 2**63, "limit_down_count": 0, "total": 2**63}, "up_count"),
        ({"up_count": 0, "limit_down_count": 2**63, "total": 2**63}, "limit_down_count"),
        ({"up_count": 1, "limit_down_count": 0, "total": 2**63}, "total"),
        ({"up_count": 0, "limit_down_count": 0, "total": 2**63 + 1}, "total"),
        (
            {"up_count": 0, "limit_down_count": 0, "total": np.uint64(2**63)},
            "total",
        ),
    ],
)
def test_append_rejects_counts_beyond_int64(
    tmp_path: Path, kwargs: dict, expected_field: str
):
    path = tmp_path / "breadth_online.csv"
    with pytest.raises(ValueError) as excinfo:
        append_breadth_row(path, date="20240102", **kwargs)
    message = str(excinfo.value)
    assert expected_field in message
    assert "int64" in message
    assert not path.exists()
    assert _leftover_tmp_files(tmp_path) == []


def test_append_accepts_int64_max_total(tmp_path: Path):
    path = tmp_path / "breadth_online.csv"
    limit = int(np.iinfo(np.int64).max)
    df = append_breadth_row(
        path, date="20240102", up_count=0, limit_down_count=0, total=limit
    )
    assert df.loc[0, "total"] == limit
    assert df["total"].dtype == "int64"
    pd.testing.assert_frame_equal(load_breadth(path), df)


@pytest.mark.parametrize("entry", [run, main])
def test_cli_overflowing_count_returns_two_and_prints_error(
    tmp_path: Path, capsys, entry
):
    path = tmp_path / "breadth_online.csv"
    rc = entry([
        "add",
        "--date",
        "20240102",
        "--up-count",
        "1",
        "--limit-down-count",
        "0",
        "--total",
        str(2**63),
        "--path",
        str(path),
    ])
    assert rc == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("错误：")
    assert "total" in captured.err
    assert "int64" in captured.err
    assert not path.exists()
    assert _leftover_tmp_files(tmp_path) == []


# ---------------------------------------------------------------------------
# Fix round 1：ns 日期范围 / int64 计数上限
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_date", ["9999-12-31", "2262-04-12", "0001-01-01"])
def test_load_combined_out_of_range_online_date_raises_valueerror_naming_path(
    tmp_path: Path, bad_date: str
):
    history_path = _write_history(tmp_path / "history.csv", [(DAY1, 10, 2, 100)])
    online_path = tmp_path / "online.csv"
    online_path.write_text(f"{HEADER}\n{bad_date},10,2,100\n", encoding="utf-8")

    with pytest.raises(ValueError) as excinfo:
        load_combined_breadth(history_path, online_path)
    message = str(excinfo.value)
    assert str(online_path) in message
    assert "date" in message


@pytest.mark.parametrize("bad_date", ["9999-12-31", "2262-04-12", "0001-01-01"])
def test_append_existing_out_of_range_date_raises_valueerror_naming_path(
    tmp_path: Path, bad_date: str
):
    path = tmp_path / "breadth_online.csv"
    path.write_text(f"{HEADER}\n{bad_date},10,2,100\n", encoding="utf-8")
    bytes_before = path.read_bytes()

    with pytest.raises(ValueError) as excinfo:
        append_breadth_row(
            path, date="2024-01-02", up_count=1, limit_down_count=0, total=10
        )
    message = str(excinfo.value)
    assert str(path) in message
    assert "date" in message
    assert path.read_bytes() == bytes_before
    assert _leftover_tmp_files(tmp_path) == []


@pytest.mark.parametrize(
    "kwargs,expected_field",
    [
        ({"up_count": 2**63, "limit_down_count": 0, "total": 2**63}, "up_count"),
        ({"up_count": 0, "limit_down_count": 2**63, "total": 2**63}, "limit_down_count"),
        ({"up_count": 1, "limit_down_count": 0, "total": 2**63}, "total"),
        ({"up_count": 0, "limit_down_count": 0, "total": 2**63 + 1}, "total"),
        (
            {"up_count": 0, "limit_down_count": 0, "total": np.uint64(2**63)},
            "total",
        ),
    ],
)
def test_append_rejects_counts_beyond_int64(
    tmp_path: Path, kwargs: dict, expected_field: str
):
    path = tmp_path / "breadth_online.csv"
    with pytest.raises(ValueError) as excinfo:
        append_breadth_row(path, date="20240102", **kwargs)
    message = str(excinfo.value)
    assert expected_field in message
    assert "int64" in message
    assert not path.exists()
    assert _leftover_tmp_files(tmp_path) == []


def test_append_accepts_int64_max_total(tmp_path: Path):
    path = tmp_path / "breadth_online.csv"
    limit = int(np.iinfo(np.int64).max)
    df = append_breadth_row(
        path, date="20240102", up_count=0, limit_down_count=0, total=limit
    )
    assert df.loc[0, "total"] == limit
    assert df["total"].dtype == "int64"
    pd.testing.assert_frame_equal(load_breadth(path), df)


@pytest.mark.parametrize("entry", [run, main])
def test_cli_overflowing_count_returns_two_and_prints_error(
    tmp_path: Path, capsys, entry
):
    path = tmp_path / "breadth_online.csv"
    rc = entry([
        "add",
        "--date",
        "20240102",
        "--up-count",
        "1",
        "--limit-down-count",
        "0",
        "--total",
        str(2**63),
        "--path",
        str(path),
    ])
    assert rc == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("错误：")
    assert "total" in captured.err
    assert "int64" in captured.err
    assert not path.exists()
    assert _leftover_tmp_files(tmp_path) == []
