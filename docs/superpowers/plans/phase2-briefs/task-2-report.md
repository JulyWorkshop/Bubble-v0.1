# Task 2 报告：形态加分记录 `bubble/patterns.py`

日期：2026-12-21（Bubble 阶段 2 / Task 2）

## 1. 实现内容

### 新建文件
- `bubble/patterns.py`：
  - 常量：`PATTERN_COLUMNS = ("bullish_engulfing", "harami", "harami_cross")`、
    `OUTPUT_COLUMNS = (*PATTERN_COLUMNS, "bonus_score")`、
    `REQUIRED_COLUMNS = ("open", "high", "low", "close")`、
    `HARAMI_CROSS_BODY_RATIO = 0.1`。
  - `detect_patterns(df: pd.DataFrame) -> pd.DataFrame`：
    - 校验：非 `DataFrame` → `ValueError` 点名实际类型；缺必需列 → `ValueError` 点名缺失列
      （列出全部缺失列）；必需列重名 → `ValueError` 点名；四个价格列必须为实数数值 dtype
      （`int/float` 及可空 `Int64/Float64` 等扩展 dtype 可用；布尔/可空 boolean/字符串/
      object/复数 → `ValueError` 点名该列）。`date/volume/amount` 等额外列忽略。
    - 含必需列的空帧 → 返回同 index 的空结果帧（4 列，dtype `bool/bool/bool/int64`）。
    - 逐行按位置计算（不依赖 index 有序/唯一，不修改输入）：
      - `prev` = 前一行；第 0 行永远全 False / 0；
      - 有效 K 线 = `open/high/low/close` 全部非 NaN（`pd.NA` 等价 NaN）；当前行或前一行
        任一 OHLC 为 NaN → 当前行全 False / 0（整根 K 线无效口径，影响只限相邻两行）；
      - 阳包阴 `bullish_engulfing = prev.close<prev.open & close>open & open<=prev.close & close>=prev.open`（闭区间）；
      - 孕线 `harami = prev.close<prev.open & close>open & open>prev.close & close<prev.open`（严格不等号）；
      - 身怀六甲 `harami_cross = harami & abs(close-open) <= 0.1*abs(prev.open-prev.close)`（含等于）；
      - `bonus_score = bullish_engulfing + harami + harami_cross`（`int64`）。
    - 返回与输入同 index（含名字、顺序、重复标签）的新帧，列固定
      `bullish_engulfing, harami, harami_cross, bonus_score`，dtype 依次 `bool, bool, bool, int64`。
- `tests/test_patterns.py`：17 个测试函数、26 个用例（含 3 组参数化），离线纯内存合成 OHLC 帧。

### 测试清单（17 个函数 / 26 用例）
1. `test_module_constants` — `PATTERN_COLUMNS`/`REQUIRED_COLUMNS` 取值、输出列与 dtype。
2. `test_bullish_engulfing_positive_and_boundaries` — 正例；闭区间边界（`open==prev.close` 且 `close==prev.open` 仍成立）；实体相等但 `open>prev.close` 反例；当前阴线/十字星；前一根阳线/十字星；`open` 略高于 `prev.close`；`close` 略低于 `prev.open`。
3. `test_harami_positive_and_boundaries` — 正例；`open==prev.close`、`close==prev.open` 严格边界反例；前阳线/当前阴线/开盘低于前收/实体越过前开。
4. `test_harami_cross_positive_and_boundaries` — 正例（实体 0.02 ≤ 0.05）；恰为 10% 边界（0.50 ≤ 0.50）成立；略超 10%（0.51）仅孕线；实体很小但非孕线（上沿之外、压在 `prev.close` 上、前一根非阴线）均不成立。
5. `test_bonus_score_accumulates_across_rows` — 8 行序列逐一覆盖 0/1/2 分；`bonus_score == 三者之和`；阳包阴与孕线互斥；身怀六甲 ⊆ 孕线。
6. `test_first_row_and_single_row_are_all_false` — 单行帧全 False/0；首行永远 0。
7. `test_nan_in_current_row_forces_all_false[open/high/low/close]` — 当前行任一 OHLC 为 NaN → 该行全 False/0（附无 NaN 对照）。
8. `test_nan_in_previous_row_forces_current_row_false[open/high/low/close]` — 前一行任一 OHLC 为 NaN → 该行自身全 False 且下一行全 False（整根 K 线无效口径，附对照）。
9. `test_nan_row_only_invalidates_itself_and_next_row` — NaN 影响只限相邻两行，隔一行的完整 K 线照常判定。
10. `test_missing_column_raises_valueerror[open/high/low/close]` — 逐列缺失点名报错；只给 `close` 单列也点名缺失列。
11. `test_missing_multiple_columns_are_all_named` — 同时缺 `open, low` 时两列都出现在错误信息中。
12. `test_non_dataframe_and_invalid_dtypes_raise_valueerror` — 非 DataFrame（list/None/str/int）；四列分别试字符串、bool、可空 boolean、complex128、object；必需列重名。
13. `test_empty_frame_with_required_columns_returns_empty_result` — 空帧（含必需列+额外列）返回空结果帧（4 列、同 index、dtype 正确）；空帧缺列仍报错；空索引名字保留。
14. `test_index_dtypes_extra_columns_and_input_not_mutated` — 自定义无序字符串 index（带名字）+ `date/volume/prev_close` 额外列；输入不被修改；输出列/索引/dtype/按位置对应；重复 index 标签可用。
15. `test_integer_and_nullable_dtypes_accepted` — `int64`、可空 `Float64`+`pd.NA`、`float32` 输入。
16. `test_rows_depend_only_on_current_and_previous_bar` — 仅改末行，前面各行输出逐位不变；末行形态随之改变（因果性）。
17. `test_matches_reference_formula_over_price_grid` — 5×5×5×5 价格网格穷举前后两根组合（625 对），与按 brief 公式的纯 Python 参考实现逐项一致。

## 2. 测试与结果

- 聚焦：`python -m pytest -q -W error tests/test_patterns.py` → **26 passed**（1.10s，无告警）。
- 全量：`python -m pytest -q -W error tests` → **596 passed**（570 既有 + 26 新增，11.91s，无告警/无跳过）。
- 未改动任何既有模块或既有测试；未执行 git 操作。
- 另用临时脚本（不入库）冒烟：非默认整数 index（带名字）、首行 NaN → 输出与 dtype 正常，修改输出不影响输入。

## 3. TDD Evidence

### RED（实现前）
命令：
```
python -m pytest -q tests/test_patterns.py
```
输出（节选）：
```
=================================== ERRORS ====================================
___________________ ERROR collecting tests/test_patterns.py ___________________
ImportError while importing test module 'C:\Users\July Workshop\Desktop\Target\Bubble V0.1\tests\test_patterns.py'.
...
tests\test_patterns.py:11: in <module>
    from bubble.patterns import PATTERN_COLUMNS, REQUIRED_COLUMNS, detect_patterns
E   ModuleNotFoundError: No module named 'bubble.patterns'
!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 1.01s
```

### 首次运行（实现后）——测试预期写错 4 例
命令：`python -m pytest -q -W error tests/test_patterns.py`
输出（节选）：
```
FAILED tests/test_patterns.py::test_nan_in_previous_row_forces_current_row_false[open]
FAILED tests/test_patterns.py::test_nan_in_previous_row_forces_current_row_false[high]
FAILED tests/test_patterns.py::test_nan_in_previous_row_forces_current_row_false[low]
FAILED tests/test_patterns.py::test_nan_in_previous_row_forces_current_row_false[close]
4 failed, 22 passed in 1.32s
```
原因：该用例的对照帧第 1 行 `(10.50, 10.10)` 是**阴线**（`close < open`），不可能同时是"当前阳线"的孕线；
实现正确返回 `(False, False, False, 0)`。属测试预期错误，只改测试对照断言（第 1 行 0、第 2 行阳包阴 1），实现未动。

### GREEN（最终）
聚焦命令：
```
python -m pytest -q -W error tests/test_patterns.py
```
输出：
```
..........................                                               [100%]
26 passed in 1.10s
```
全量命令：
```
python -m pytest -q -W error tests
```
输出（节选）：
```
........................................................................ [ 12%]
...
........................................................................ [ 96%]
....................                                                     [100%]
596 passed in 11.91s
```

## 4. Files changed

- 新增 `bubble/patterns.py`
- 新增 `tests/test_patterns.py`
- 新增 `docs/superpowers/plans/phase2-briefs/task-2-report.md`（本报告）

未修改任何既有文件；未执行 git 操作。

## 5. 自审发现 / 备注

- **阳包阴闭区间 vs brief Step 1 措辞**：brief 的 Step 1 举"实体相等不算阳包阴/孕线"为例，但精确公式
  `open <= prev.close & close >= prev.open` 为闭区间，故"前阴线 10→9、当前阳线 9→10"（实体相等）按
  控制器裁定"Definitions exactly as in brief"**算阳包阴**；"实体相等但 `open > prev.close`"（如 10→9 对
  9.5→10.5）不算；孕线为严格不等号，实体相等恒不成立。已按公式实现并以测试锁定两种情形（含 625 对穷举对照）。
- **NaN 口径（保守选择）**：把任一 OHLC 为 NaN 的行视为"无效 K 线"；当前行或前一行任一 OHLC 为 NaN →
  当前行全 False/0。因此若前一行仅 `high`（或 `low`）为 NaN 而 `open/close` 有效，下一行也记 False
  （比"仅 prev.open/prev.close 缺失才 False"更保守：无效 K 线不能充当两日形态的前一根）。
  若控制器希望仅看 `prev.open/prev.close`，只需把 `_price_array` 后的 `bar_valid` 改为只用 open/close
  并对 prev 取 open/close 有效即可；当前行为已由测试 `test_nan_in_previous_row_forces_current_row_false`
  明确锁定并写入模块文档。
- **空帧 / 非 DataFrame**：控制器口径"non-DataFrame or empty frame"按如下落地并在测试中记录：
  非 `DataFrame` → `ValueError`（与 `bubble/scenario.py` 一致）；含必需列的空帧 → 返回同 index 的空结果帧
  （4 列、bool/bool/bool/int64）；空帧缺列 → `ValueError`。
- **`bonus_score` 上限**：因阳包阴与孕线互斥（`open <= prev.close` vs `open > prev.close`）且身怀六甲 ⊆ 孕线，
  单行只可能取 0/1/2；与 brief"三者之和（int）"完全一致，恒等式已测。
- **额外严格性**：价格列 dtype 校验（bool/boolean/复数/字符串/object 及必需列重名 → `ValueError` 点名）是本任务
  在 brief 之外的防御性补充，与项目"不静默吞异常"风格一致；正常 float/int/可空数值列不受影响
  （`adjust.build_qfq_prices` 产出 float 列，Task 4 直接可用）。
- **对 Task 4 的接口提示**：`detect_patterns(day.stock)` 末行 `iloc[-1]` 的布尔列为 numpy `bool`、
  `bonus_score` 为 `int64`，可直接 `int(...)` 写入 `bonus` 事件；空帧（0 行）调用不报错但无末行，
  由调用方保证 `day.stock` 非空。模块导出 `PATTERN_COLUMNS / OUTPUT_COLUMNS / REQUIRED_COLUMNS`。
- 模块纯计算、无 I/O、无网络依赖、无随机性；未发现遗留告警或与其他模块的耦合。
