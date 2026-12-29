"""bubble.patterns 的单元测试：纯内存合成 OHLC 帧，离线、不读写任何真实数据。"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd
import pytest

from bubble.patterns import PATTERN_COLUMNS, REQUIRED_COLUMNS, detect_patterns

OUTPUT_COLUMNS = ["bullish_engulfing", "harami", "harami_cross", "bonus_score"]


def _frame(bars: Sequence[tuple[float, float]]) -> pd.DataFrame:
    """由 (open, close) 序列构造 OHLC 帧：high/low 取实体上下沿，便于心算。"""
    opens = [float(o) for o, _ in bars]
    closes = [float(c) for _, c in bars]
    return pd.DataFrame({
        "open": opens,
        "high": [max(o, c) for o, c in zip(opens, closes)],
        "low": [min(o, c) for o, c in zip(opens, closes)],
        "close": closes,
    })


def _flags(out: pd.DataFrame, pos: int) -> tuple[bool, bool, bool, int]:
    """取输出第 pos 行的 (阳包阴, 孕线, 身怀六甲, bonus_score) 四元组。"""
    row = out.iloc[pos]
    return (
        bool(row["bullish_engulfing"]),
        bool(row["harami"]),
        bool(row["harami_cross"]),
        int(row["bonus_score"]),
    )


# --------------------------------------------------------------- 常量与输出结构


def test_module_constants():
    assert PATTERN_COLUMNS == ("bullish_engulfing", "harami", "harami_cross")
    assert REQUIRED_COLUMNS == ("open", "high", "low", "close")
    out = detect_patterns(_frame([(10.0, 9.0), (9.0, 10.0)]))
    assert list(out.columns) == OUTPUT_COLUMNS
    assert [str(dtype) for dtype in out.dtypes] == ["bool", "bool", "bool", "int64"]


# --------------------------------------------------------------- 阳包阴


def test_bullish_engulfing_positive_and_boundaries():
    # 正例：前阴线 10.20→10.00，当前阳线 9.98→10.25（开盘低于前收、收盘高于前开）
    out = detect_patterns(_frame([(10.20, 10.00), (9.98, 10.25)]))
    assert _flags(out, 0) == (False, False, False, 0)
    assert _flags(out, 1) == (True, False, False, 1)

    # 闭区间边界：open == prev.close 且 close == prev.open 仍算阳包阴（公式为 <= / >=）
    out = detect_patterns(_frame([(10.00, 9.00), (9.00, 10.00)]))
    assert _flags(out, 1) == (True, False, False, 1)

    # 实体相等但开盘高于前收：open <= prev.close 不成立 → 不算阳包阴（"实体相等"反例）
    out = detect_patterns(_frame([(10.00, 9.00), (9.50, 10.50)]))
    assert _flags(out, 1) == (False, False, False, 0)

    # 当前为阴线（close < open）不成立
    out = detect_patterns(_frame([(10.20, 10.00), (10.25, 9.95)]))
    assert _flags(out, 1) == (False, False, False, 0)
    # 当前十字星（close == open）不成立
    out = detect_patterns(_frame([(10.20, 10.00), (10.10, 10.10)]))
    assert _flags(out, 1) == (False, False, False, 0)

    # 前一根不是阴线（阳线 / 十字星）不成立
    out = detect_patterns(_frame([(10.00, 10.20), (9.95, 10.30)]))
    assert _flags(out, 1) == (False, False, False, 0)
    out = detect_patterns(_frame([(10.00, 10.00), (9.95, 10.30)]))
    assert _flags(out, 1) == (False, False, False, 0)

    # open 略高于 prev.close 不成立
    out = detect_patterns(_frame([(10.20, 10.00), (10.01, 10.25)]))
    assert _flags(out, 1) == (False, False, False, 0)
    # close 略低于 prev.open 不成立
    out = detect_patterns(_frame([(10.20, 10.00), (9.98, 10.19)]))
    assert _flags(out, 1) == (False, False, False, 0)


# --------------------------------------------------------------- 孕线


def test_harami_positive_and_boundaries():
    # 正例：前阴线 10.50→10.00，当前阳线 10.10→10.40（当前实体完全在前实体内部）
    out = detect_patterns(_frame([(10.50, 10.00), (10.10, 10.40)]))
    assert _flags(out, 1) == (False, True, False, 1)

    # 严格不等号边界：open == prev.close 不算孕线（同时也不满足阳包阴的 close >= prev.open）
    out = detect_patterns(_frame([(10.50, 10.00), (10.00, 10.40)]))
    assert _flags(out, 1) == (False, False, False, 0)
    # close == prev.open 不算孕线（同时也不满足阳包阴的 open <= prev.close）
    out = detect_patterns(_frame([(10.50, 10.00), (10.10, 10.50)]))
    assert _flags(out, 1) == (False, False, False, 0)

    # 前一根不是阴线（阳线）不成立
    out = detect_patterns(_frame([(10.00, 10.50), (10.10, 10.40)]))
    assert _flags(out, 1) == (False, False, False, 0)
    # 当前不是阳线（阴线）不成立
    out = detect_patterns(_frame([(10.50, 10.00), (10.40, 10.10)]))
    assert _flags(out, 1) == (False, False, False, 0)
    # 当前开盘低于前收（实体未落在前实体内部）不成立
    out = detect_patterns(_frame([(10.50, 10.00), (9.90, 10.20)]))
    assert _flags(out, 1) == (False, False, False, 0)
    # 当前实体越过前开（close > prev.open）不成立
    out = detect_patterns(_frame([(10.50, 10.00), (10.20, 10.60)]))
    assert _flags(out, 1) == (False, False, False, 0)


# --------------------------------------------------------------- 身怀六甲


def test_harami_cross_positive_and_boundaries():
    # 正例：前阴线 10.50→10.00（实体 0.50，10% 阈值 0.05），当前小阳线 10.02→10.04（实体 0.02）
    out = detect_patterns(_frame([(10.50, 10.00), (10.02, 10.04)]))
    assert _flags(out, 1) == (False, True, True, 2)

    # 边界含等于：前实体 5.00（15.00→10.00），10% 阈值 0.50；当前实体恰为 0.50（10.25→10.75）
    out = detect_patterns(_frame([(15.00, 10.00), (10.25, 10.75)]))
    assert _flags(out, 1) == (False, True, True, 2)

    # 略超 10%：当前实体 0.51（10.25→10.76）→ 只是孕线，不算身怀六甲
    out = detect_patterns(_frame([(15.00, 10.00), (10.25, 10.76)]))
    assert _flags(out, 1) == (False, True, False, 1)

    # 身怀六甲必须先是孕线：实体很小但整根在前实体上沿之外（11.00→11.01）
    out = detect_patterns(_frame([(10.50, 10.00), (11.00, 11.01)]))
    assert _flags(out, 1) == (False, False, False, 0)
    # 实体很小但压在 prev.close 上（open == prev.close，非严格大于）→ 非孕线 → 非身怀六甲
    out = detect_patterns(_frame([(10.50, 10.00), (10.00, 10.01)]))
    assert _flags(out, 1) == (False, False, False, 0)
    # 前一根不是阴线：即使当前实体极小也不成立
    out = detect_patterns(_frame([(10.00, 10.50), (10.10, 10.11)]))
    assert _flags(out, 1) == (False, False, False, 0)


# --------------------------------------------------------------- bonus_score 累加


def test_bonus_score_accumulates_across_rows():
    bars = [
        (10.50, 10.00),  # 0 基准阴线 → 0
        (10.02, 10.04),  # 1 孕线 + 身怀六甲（实体 0.02 <= 0.05）→ 2
        (10.60, 10.10),  # 2 前一根为阳线 → 0
        (9.99, 10.65),   # 3 阳包阴（包住 10.60→10.10）→ 1
        (10.80, 10.20),  # 4 前一根为阳线 → 0
        (10.25, 10.60),  # 5 仅孕线（实体 0.35 > 0.06）→ 1
        (10.70, 10.30),  # 6 前一根为阳线 → 0
        (10.31, 10.33),  # 7 孕线 + 身怀六甲（实体 0.02 <= 0.04）→ 2
    ]
    out = detect_patterns(_frame(bars))

    assert out["bullish_engulfing"].tolist() == [
        False, False, False, True, False, False, False, False,
    ]
    assert out["harami"].tolist() == [
        False, True, False, False, False, True, False, True,
    ]
    assert out["harami_cross"].tolist() == [
        False, True, False, False, False, False, False, True,
    ]
    assert out["bonus_score"].tolist() == [0, 2, 0, 1, 0, 1, 0, 2]
    assert out["bonus_score"].dtype == "int64"

    # bonus_score 恒等于三者布尔值之和；阳包阴与孕线互斥；身怀六甲必为孕线
    summed = (
        out["bullish_engulfing"].astype("int64")
        + out["harami"].astype("int64")
        + out["harami_cross"].astype("int64")
    )
    assert out["bonus_score"].tolist() == summed.tolist()
    assert not bool((out["bullish_engulfing"] & out["harami"]).any())
    assert not bool((out["harami_cross"] & ~out["harami"]).any())


# --------------------------------------------------------------- 首行与 NaN


def test_first_row_and_single_row_are_all_false():
    # 单行帧：没有前一根可比 → 全 False / 0（即使自身是小阳线十字之类的形态候选）
    for bar in [(10.20, 10.00), (10.02, 10.04)]:
        out = detect_patterns(_frame([bar]))
        assert _flags(out, 0) == (False, False, False, 0)

    # 首行永远为 0：把典型阳包阴的前一根放到首行，首行仍是 0，只有第二行记 1
    out = detect_patterns(_frame([(10.20, 10.00), (9.98, 10.25)]))
    assert out["bonus_score"].tolist() == [0, 1]


@pytest.mark.parametrize("col", REQUIRED_COLUMNS)
def test_nan_in_current_row_forces_all_false(col: str):
    base = _frame([(10.20, 10.00), (9.98, 10.25)])
    assert _flags(detect_patterns(base), 1) == (True, False, False, 1)  # 对照：无 NaN 时成立
    broken = base.copy()
    broken.loc[1, col] = np.nan
    out = detect_patterns(broken)
    assert _flags(out, 0) == (False, False, False, 0)
    assert _flags(out, 1) == (False, False, False, 0)


@pytest.mark.parametrize("col", REQUIRED_COLUMNS)
def test_nan_in_previous_row_forces_current_row_false(col: str):
    # 整根 K 线无效口径：前一行任一 OHLC 为 NaN，该行自身全 False，且不能再充当
    # "前一根阴线"，其下一行（即便自身 OHLC 完整且本可成形态）同样全 False。
    base = _frame([(10.20, 10.00), (10.50, 10.10), (10.05, 10.60)])
    clean = detect_patterns(base)
    assert _flags(clean, 1) == (False, False, False, 0)  # 第 1 行为阴线（自身不成形态，但可作第 2 行的前一根）
    assert _flags(clean, 2) == (True, False, False, 1)  # 对照：第 2 行阳包阴（包住 10.50→10.10）

    broken = base.copy()
    broken.loc[1, col] = np.nan
    out = detect_patterns(broken)
    assert _flags(out, 0) == (False, False, False, 0)
    assert _flags(out, 1) == (False, False, False, 0)
    assert _flags(out, 2) == (False, False, False, 0)


def test_nan_row_only_invalidates_itself_and_next_row():
    bars = [
        (10.20, 10.00),  # 0 基准阴线 → 0
        (10.50, 10.10),  # 1 本可成阴线，close 置 NaN → 0
        (10.50, 10.10),  # 2 自身完整但前一行无效 → 0
        (10.05, 10.60),  # 3 相对第 2 行（有效）阳包阴 → 1
        (10.80, 10.30),  # 4 前一根为阳线 → 0
    ]
    frame = _frame(bars)
    frame.loc[1, "close"] = np.nan
    out = detect_patterns(frame)
    assert [_flags(out, i) for i in range(len(bars))] == [
        (False, False, False, 0),
        (False, False, False, 0),
        (False, False, False, 0),
        (True, False, False, 1),
        (False, False, False, 0),
    ]


# --------------------------------------------------------------- 输入校验与空帧


@pytest.mark.parametrize("col", REQUIRED_COLUMNS)
def test_missing_column_raises_valueerror(col: str):
    df = _frame([(10.20, 10.00), (9.98, 10.25)])
    with pytest.raises(ValueError, match=col):
        detect_patterns(df.drop(columns=[col]))
    # 只有 close 等单列也报缺列
    with pytest.raises(ValueError, match="open"):
        detect_patterns(df[["close"]])


def test_missing_multiple_columns_are_all_named():
    df = _frame([(10.20, 10.00), (9.98, 10.25)])
    with pytest.raises(ValueError) as excinfo:
        detect_patterns(df.drop(columns=["open", "low"]))
    message = str(excinfo.value)
    assert "缺少必需列" in message
    assert "'open'" in message and "'low'" in message


def test_non_dataframe_and_invalid_dtypes_raise_valueerror():
    # 非 DataFrame 一律 ValueError（点名实际类型）
    for bad in ([(10.0, 9.0), (9.0, 10.0)], None, "not a frame", 123):
        with pytest.raises(ValueError, match="DataFrame"):
            detect_patterns(bad)  # type: ignore[arg-type]

    df = _frame([(10.20, 10.00), (9.98, 10.25)])
    for col in REQUIRED_COLUMNS:
        # 字符串列
        with pytest.raises(ValueError, match=col):
            detect_patterns(df.astype({col: "str"}))
        # 布尔列（numpy bool 与可空 boolean 均拒绝）
        as_bool = df.copy()
        as_bool[col] = [True, False]
        with pytest.raises(ValueError, match=col):
            detect_patterns(as_bool)
        as_nullable_bool = df.copy()
        as_nullable_bool[col] = pd.array([True, False], dtype="boolean")
        with pytest.raises(ValueError, match=col):
            detect_patterns(as_nullable_bool)
        # 复数价格拒绝
        with pytest.raises(ValueError, match=col):
            detect_patterns(df.astype({col: "complex128"}))
        # object 列拒绝
        as_object = df.copy()
        as_object[col] = as_object[col].astype(object)
        with pytest.raises(ValueError, match=col):
            detect_patterns(as_object)

    # 必需列重名同样点名报错
    duplicated = pd.concat([df, df[["close"]]], axis=1)
    with pytest.raises(ValueError, match="close"):
        detect_patterns(duplicated)


def test_empty_frame_with_required_columns_returns_empty_result():
    # 空帧（含必需列）不报错：返回同 index 的空结果帧，4 列 dtype bool/bool/bool/int64
    empty = pd.DataFrame({
        "open": pd.Series([], dtype="float64"),
        "high": pd.Series([], dtype="float64"),
        "low": pd.Series([], dtype="float64"),
        "close": pd.Series([], dtype="float64"),
        "volume": pd.Series([], dtype="float64"),
    })
    out = detect_patterns(empty)
    assert list(out.columns) == OUTPUT_COLUMNS
    assert len(out) == 0
    assert out.index.equals(empty.index)
    assert [str(dtype) for dtype in out.dtypes] == ["bool", "bool", "bool", "int64"]

    # 空帧但缺列仍 ValueError 点名缺失列
    with pytest.raises(ValueError, match="low"):
        detect_patterns(empty.drop(columns=["low"]))

    # 空字符串索引的帧同样保留原索引对象
    empty_named = empty.copy()
    empty_named.index = pd.Index([], dtype="object", name="trade_date")
    out_named = detect_patterns(empty_named)
    assert out_named.index.equals(empty_named.index)
    assert out_named.index.name == "trade_date"


# --------------------------------------------------------------- index / dtype / 不变性


def test_index_dtypes_extra_columns_and_input_not_mutated():
    bars = [
        (10.50, 10.00),  # 0 → 0
        (10.02, 10.04),  # 1 孕线 + 身怀六甲 → 2
        (10.60, 10.10),  # 2 前一根为阳线 → 0
        (9.99, 10.65),   # 3 阳包阴 → 1
    ]
    frame = _frame(bars)
    frame.index = pd.Index(["D003", "D001", "D004", "D002"], name="trade_date")
    frame.insert(0, "date", pd.bdate_range("2024-01-02", periods=4))
    frame["volume"] = [1000, 2000, 3000, 4000]
    frame["prev_close"] = [10.0, 10.0, 10.04, 10.1]
    original = frame.copy(deep=True)

    out = detect_patterns(frame)

    # 输入帧不被修改
    pd.testing.assert_frame_equal(frame, original)
    # 只输出固定 4 列（额外列忽略）；index 与输入完全相同（顺序、名字）
    assert list(out.columns) == OUTPUT_COLUMNS
    assert out.index.equals(frame.index)
    assert out.index.name == "trade_date"
    assert [str(dtype) for dtype in out.dtypes] == ["bool", "bool", "bool", "int64"]
    # 按位置对应输入行（不依赖 index 有序/唯一）
    assert [_flags(out, i) for i in range(len(bars))] == [
        (False, False, False, 0),
        (False, True, True, 2),
        (False, False, False, 0),
        (True, False, False, 1),
    ]

    # 重复 index 标签同样按位置逐行对应
    dup = _frame(bars)
    dup.index = pd.Index([0, 0, 1, 1])
    out_dup = detect_patterns(dup)
    assert out_dup.index.equals(dup.index)
    assert out_dup["bonus_score"].tolist() == [0, 2, 0, 1]


def test_integer_and_nullable_dtypes_accepted():
    # int64 价格列可用（内部按 float64 比较）
    int_df = pd.DataFrame({
        "open": pd.Series([10, 9, 10], dtype="int64"),
        "high": pd.Series([10, 10, 11], dtype="int64"),
        "low": pd.Series([9, 9, 10], dtype="int64"),
        "close": pd.Series([9, 10, 11], dtype="int64"),
    })
    out = detect_patterns(int_df)
    assert [_flags(out, i) for i in range(3)] == [
        (False, False, False, 0),
        (True, False, False, 1),
        (False, False, False, 0),
    ]

    # 可空 Float64 + pd.NA 等价于 NaN 行
    nullable = pd.DataFrame({
        "open": pd.Series([10.20, 9.98, 10.80], dtype="Float64"),
        "high": pd.Series([10.20, 10.25, 10.80], dtype="Float64"),
        "low": pd.Series([10.00, 9.98, 10.30], dtype="Float64"),
        "close": pd.Series([10.00, 10.25, pd.NA], dtype="Float64"),
    })
    out_nullable = detect_patterns(nullable)
    assert _flags(out_nullable, 0) == (False, False, False, 0)
    assert _flags(out_nullable, 1) == (True, False, False, 1)
    assert _flags(out_nullable, 2) == (False, False, False, 0)

    # float32 价格列可用
    out_f32 = detect_patterns(int_df.astype("float32"))
    assert out_f32["bonus_score"].tolist() == [0, 1, 0]


# --------------------------------------------------------------- 因果性 / 公式对照


def test_rows_depend_only_on_current_and_previous_bar():
    bars = [
        (10.50, 10.00),  # 0 基准阴线 → 0
        (10.02, 10.04),  # 1 孕线 + 身怀六甲 → 2
        (10.60, 10.10),  # 2 前一根为阳线 → 0
        (10.80, 10.30),  # 3 阴线 → 0
        (10.20, 10.90),  # 4 阳包阴第 3 行 → 1
    ]
    before = detect_patterns(_frame(bars))
    assert _flags(before, 4) == (True, False, False, 1)

    # 只改末行：前面各行输出逐位不变，末行形态随之改变（无未来函数，只依赖当前与前一 bar）
    changed_bars = [*bars[:-1], (10.35, 10.60)]
    after = detect_patterns(_frame(changed_bars))
    pd.testing.assert_frame_equal(before.iloc[:-1], after.iloc[:-1])
    assert _flags(after, 4) == (False, True, False, 1)
    assert not before.equals(after)


def test_matches_reference_formula_over_price_grid():
    """在有限价格网格上穷举前后两根组合，结果与按 brief 公式的纯 Python 参考实现逐项一致。"""
    vals = (9.0, 9.5, 10.0, 10.5, 11.0)
    pairs = [(a, b) for a in vals for b in vals]
    for prev_open, prev_close in pairs:
        for cur_open, cur_close in pairs:
            out = detect_patterns(_frame([(prev_open, prev_close), (cur_open, cur_close)]))
            prev_bear = prev_close < prev_open
            cur_bull = cur_close > cur_open
            engulf = prev_bear and cur_bull and cur_open <= prev_close and cur_close >= prev_open
            harami = prev_bear and cur_bull and cur_open > prev_close and cur_close < prev_open
            cross = harami and abs(cur_close - cur_open) <= 0.1 * abs(prev_open - prev_close)
            expected = (
                engulf,
                harami,
                cross,
                int(engulf) + int(harami) + int(cross),
            )
            assert _flags(out, 1) == expected, (prev_open, prev_close, cur_open, cur_close)
            assert _flags(out, 0) == (False, False, False, 0)
