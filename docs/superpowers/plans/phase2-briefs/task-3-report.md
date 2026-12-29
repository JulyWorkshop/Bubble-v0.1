# Task 3 报告：每日增量广度 `bubble/breadth_online.py`

日期：2026-12-21（Bubble 阶段 2 / Task 3）

## 1. 实现内容

### 新建文件
- `bubble/breadth_online.py`（490 行）：
  - 常量 / 导出：`PROJECT_ROOT`、`DEFAULT_ONLINE_PATH = PROJECT_ROOT / "data" / "derived" / "breadth_online.csv"`，
    从 `bubble.breadth` 复用 `BREADTH_COLUMNS` 与 `load_breadth`；`__all__` 含
    `PROJECT_ROOT, DEFAULT_ONLINE_PATH, BREADTH_COLUMNS, append_breadth_row, load_combined_breadth, build_parser, run, main`。
  - `append_breadth_row(path, *, date, up_count, limit_down_count, total) -> pd.DataFrame`：
    - `date` 仅接受 `YYYYMMDD` / `YYYY-MM-DD` 字符串（正则 + `strptime` 严格校验，拒绝
      int/时间戳带时分秒/非补零/非法历日），统一为 `datetime64[ns]` 零点。
    - 三计数必须是 Python / numpy 整数（显式拒绝 `bool`/`np.bool_`、任何 float 含 `1.0`、
      字符串、`None` 等）；拒绝负数；`total >= 1`；`up_count + limit_down_count <= total`；
      错误信息点名字段与实际值。
    - 文件不存在：自动创建父目录、表头并写一行；已有文件用 `_load_online_frame` 严格校验
      （列、日期、计数、不变量），错误一律点名路径。
    - 追加只允许严格递增：`new_date < max_date` → `ValueError`（即使与更早某行完全相同
      也报错）；`new_date == max_date` 且三项计数完全相同 → 幂等返回原帧副本、不重写文件；
      不同 → `ValueError`（点名日期、现有/新值、路径）；`new_date > max_date` → 追加。
    - 原子写 `_atomic_write_csv`：同目录 `tempfile.mkstemp` 临时文件 → UTF-8（无 BOM）、
      `lineterminator="\n"`、`date_format="%Y-%m-%d"`、`flush` + `os.fsync` → `os.replace`；
      任何异常清理临时文件并保持原文件不变。
  - `load_combined_breadth(history_path, online_path=None) -> pd.DataFrame`：
    - 历史固定用 `load_breadth`；`online_path is None`、文件不存在或为空表（仅表头）→
      返回历史副本（修改返回值不影响下次读取）。
    - 在线路径存在但不是文件 → `ValueError` 点名路径；在线文件由 `_load_online_frame`
      严格校验：列必须恰为 `BREADTH_COLUMNS` 四列（缺列/多列/重复列头均报错；四列齐全但
      顺序不同允许并按标准列序输出）、`date` 可解析且为零点、唯一、严格升序、三计数为
      有限非负整数（CSV 中整数值的浮点写法如 `10.0` 视为数值有效，小数/非数值/空值/
      bool/超 int64 拒绝）、逐行满足 `total >= 1` 与 `up+down <= total`；所有错误点名路径。
    - 与历史有重叠日期 → `ValueError` 点名**最早**重叠日 `YYYY-MM-DD` 并给出历史/在线路径。
    - 合并后 `sort_values("date", kind="mergesort")`、`reset_index(drop=True)`、列序
      `BREADTH_COLUMNS`、`date` 为 `datetime64[ns]`、三计数为 `int64`。
  - CLI：
    - `build_parser()`：`add` 子命令，必填 `--date --up-count --limit-down-count --total`
      （计数 `type=int`），`--path` 默认 `str(DEFAULT_ONLINE_PATH)`（每次 `build_parser`
      取当前模块常量，便于 monkeypatch）。
    - `run(argv)`：成功打印一行摘要（路径、规范化日期、三计数、当前总条数）返回 0；
      `ValueError` / `OSError` / `ParserError` 打印 `错误：...` 到 stderr 返回 2。
      `main(argv)` 直接委托 `run(argv)`。argparse 自身的缺参/非整数参数仍按 argparse
      惯例 `SystemExit(2)`。
- `tests/test_breadth_online.py`（896 行）：31 个测试函数、83 个用例（含参数化），全部
  使用 `tmp_path`，不触碰真实 `data/derived/breadth_online.csv`。

### 测试清单（31 函数 / 83 用例）
1. `test_module_constants_and_exports` — 常量值与 `__all__`。
2. `test_build_parser_defaults_and_required_arguments` — `add` 参数解析与默认 `--path`。
3. `test_append_creates_parent_file_header_and_row` — 多级父目录自动创建；列/索引/dtype/值；
   CSV 字节级断言（无 BOM、无 `\r`、表头、`YYYY-MM-DD`）；无残留临时文件；`load_breadth` 往返。
4. `test_append_multiple_rows_chronological_and_date_formats` — 两种日期格式混用、按日升序、
   行内容与 dtype。
5. `test_append_idempotent_same_date_same_counts_does_not_rewrite` — 幂等返回相等帧、字节与
   mtime 不变、`os.replace` 未被调用。
6. `test_append_same_date_different_counts_raises`（3 例）— 分别改 `up_count`/`limit_down_count`/
   `total`，报错点名日期/路径/现有值，文件不变。
7. `test_append_earlier_than_max_date_raises`（2 例）— 落在区间内 / 早于首日，报错点名新日期与最大日期。
8. `test_append_earlier_existing_date_even_with_identical_counts_raises` — 与更早某行相同也因
   非严格递增报错。
9. `test_append_accepts_header_only_existing_file` — 仅表头文件可追加。
10. `test_append_rejects_invalid_counts`（16 例）— 各字段负数、`total=0`、`up+down>total`、
    float `1.0`/`1.5`/`10.0`、数字字符串、`None`、`bool`/`np.bool_`；不产生文件/临时文件。
11. `test_append_invariant_error_message_names_counts`（2 例）— `up+down>total` 报错含 `total` 与数值。
12. `test_append_boundary_counts_accepted` — `up+down==total` 与 `total=1` 边界通过。
13. `test_append_accepts_numpy_integers` — `np.int64/int32/int16` 可接受并落为 int64。
14. `test_append_rejects_invalid_date`（13 例）— 非补零、长度错、斜杠、带时分秒、尾空格、非法历日、
    int、`None`；不产生文件。
15. `test_append_existing_file_missing_column_names_path` — 缺 `total` 点名路径与列。
16. `test_append_existing_file_extra_column_names_path` — 多余 `note` 列点名路径与列。
17. `test_append_existing_empty_file_cases`（2 例）— 零字节文件报错点名路径；仅表头可追加。
18. `test_append_existing_file_invalid_content_names_path`（10 例）— 负值、`total=0`、不变量、
    非数值、小数、空单元格、重复日期、乱序、带时分秒、坏日期字符串；均点名路径、原文件字节不变、
    无临时残留。
19. `test_append_atomic_write_failure_keeps_original_and_cleans_temp` — monkeypatch
    `breadth_online.os.replace` 抛 `OSError`：原文件不变、临时文件清理。
20. `test_append_returns_independent_frame` — 修改返回帧不影响已落盘数据。
21. `test_load_combined_returns_history_copy_when_online_none_or_missing` — None / 不存在路径
    均只返历史副本，不创建文件，修改结果不回写。
22. `test_load_combined_concatenates_sorted_with_canonical_schema` — 历史乱序输入 + 在线两日
    无缝合并；列序、索引、dtype、值。
23. `test_load_combined_empty_online_and_reordered_columns` — 仅表头在线表只返历史；四列换序且
    整数写成 `30.0` 的在线表被接受并输出规范列序/int64。
24. `test_load_combined_overlap_raises_naming_first_overlap_date` — 两个重叠日时只点名最早的
    `2024-01-04`，含两条路径，不提前提及较晚重叠日。
25. `test_load_combined_validates_online_file_names_path`（12 例）— 缺列、多列、重复日期、
    乱序、非数值、小数、负数、`total=0`、不变量、带时分秒、坏日期、零字节；均点名在线路径。
26. `test_load_combined_history_missing_or_invalid_raises` — 历史缺失/缺列由 `load_breadth` 报错点名历史路径。
27. `test_load_combined_online_path_is_directory_raises` — 在线路径为目录点名路径报错。
28. `test_cli_run_and_main_success_returns_zero_and_prints_summary` — `run` 成功返回 0、stdout 摘要、
    stderr 空；同参数幂等仍 0；`main` 追加次日（`YYYY-MM-DD`）成功。
29. `test_cli_error_returns_two_and_prints_error_to_stderr` — 冲突（`run` 与 `main` 均 2）、乱序、
    负数、`up+down>total`、`total=0`、坏日期格式：stdout 空、stderr 以 `错误：` 开头、文件不变。
30. `test_cli_missing_or_non_int_arguments_exit_two` — 缺必填参数、`--up-count 1.0/abc`：
    argparse `SystemExit(2)`、stdout 空、不落盘。
31. `test_cli_default_path_uses_module_constant` — monkeypatch `DEFAULT_ONLINE_PATH` 后省略
    `--path` 写到新默认路径。

## 2. 测试与结果

- 聚焦：`python -m pytest -q -W error tests/test_breadth_online.py` → **83 passed**（3.88s，无告警）。
- 全量：`python -m pytest -q -W error tests` → **679 passed**（既有 596 + 新增 83，13.88s，无告警/无跳过）。
- 另用一次性脚本（不落库）验证真实入口 `python -m bubble.breadth_online add ...` 子进程：
  成功 rc=0 并输出摘要、CSV 为 LF 无 BOM、乱序追加 rc=2 且 stderr 为 `错误：...`；并探测
  mixed-format 日期、带时区日期、CRLF、BOM、重复列头、缺失单元格、数值日期、负浮点、inf、
  布尔等畸形 CSV 均在 `-W error` 下转为点名路径的 `ValueError`。
- 未改动任何既有模块或既有测试；未执行 git 操作；未写真实 `data/derived/breadth_online.csv`。

## 3. TDD Evidence

### RED（实现前）
命令：
```
python -m pytest -q -W error tests/test_breadth_online.py
```
输出（节选）：
```
=================================== ERRORS ====================================
________________ ERROR collecting tests/test_breadth_online.py ________________
ImportError while importing test module 'C:\Users\July Workshop\Desktop\Target\Bubble V0.1\tests\test_breadth_online.py'.
...
tests\test_breadth_online.py:11: in <module>
    from bubble import breadth_online
E   ImportError: cannot import name 'breadth_online' from 'bubble' (C:\Users\July Workshop\Desktop\Target\Bubble V0.1\bubble\__init__.py)
!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 1.18s
```

### 首次运行（实现后）——测试预期写错 1 例
命令：`python -m pytest -q -W error tests/test_breadth_online.py`
输出（节选）：
```
FAILED tests/test_breadth_online.py::test_cli_error_returns_two_and_prints_error_to_stderr
...
E       SystemExit: 2
... argument --up-count: invalid int value: '1.5'
1 failed, 82 passed in 3.03s
```
原因：`--up-count` 用 `type=int`，`1.5` 属 argparse 参数语法错误，按控制器裁定
"argparse can still SystemExit(2)" 抛 `SystemExit(2)`，不应由 `run` 返回 2。属测试预期
错误，只调整测试：将 `1.5` 移入 `test_cli_missing_or_non_int_arguments_exit_two` 断言
`SystemExit(2)`，实现未改动。

### GREEN（最终）
聚焦命令：
```
python -m pytest -q -W error tests/test_breadth_online.py
```
输出：
```
........................................................................ [ 86%]
...........                                                              [100%]
83 passed in 3.88s
```
全量命令：
```
python -m pytest -q -W error tests
```
输出（节选）：
```
........................................................................ [ 10%]
...
........................................................................ [ 95%]
...............................                                          [100%]
679 passed in 13.88s
```

## 4. Files changed

- 新增 `bubble/breadth_online.py`
- 新增 `tests/test_breadth_online.py`
- 新增 `docs/superpowers/plans/phase2-briefs/task-3-report.md`（本报告）

未修改任何既有文件；未执行 git 操作。

## 5. 自审发现 / 备注

- **`run` / `main` 的返回约定**：brief Step 1 要求 "CLI `run([...])` 返回 0/2"，而
  `bubble.breadth` 中 `run` 抛异常、`main` 捕获转 2。为同时满足 brief 与控制器
  "main/CLI 返回 0/2、错误 `错误：...` 到 stderr、argparse 可 SystemExit(2)"，本模块让
  `run` 自己捕获 `ValueError/OSError/ParserError`、打印 `错误：...` 并返回 2，`main` 直接
  委托 `run`；因此 `run([...])` 与 `main([...])` 均返回 0/2，不向调用方抛业务异常。
  若后续任务希望 `run` 像 `breadth.run` 一样向外抛异常，只需把 `try/except` 从 `run`
  移回 `main`（CLI 外部行为不变）。
- **在线文件列严格度**：按控制器"be strict"裁定为恰四列；缺少/多余/重复列头（pandas 会把
  重复列头改名为 `xxx.1`，同样落入"多余列"）均报错点名路径。四列齐全但顺序不同允许
  （与 `load_breadth` 对历史表的宽松列序一致）。若后续外部工具给在线表附加备注列，需先
  去掉或放宽 `_load_online_frame` 的 `extra` 检查。
- **文件内整数取值**：CSV 中写成 `30.0` 的整数值视为数值有效并转为 `int64`；小数、空值、
  非数值、`inf`、布尔、超 int64 范围一律拒绝。`append_breadth_row` 的参数层面仍严格拒绝
  任何 float（含 `1.0`），与控制器口径一致。
- **幂等边界**：仅当新日期等于已有最大日期且三计数完全相同时幂等；若等于更早的已有日期，
  即使计数相同也按"日期必须严格大于最大日期（append-only）"报 `ValueError`。
- **日期严格度**：`append_breadth_row(date=...)` 仅接受精确 `YYYYMMDD` / `YYYY-MM-DD`
  字符串（拒绝 int、`2024/1/2`、非补零、带时分秒、尾空格）；在线文件解析同样要求零点，
  时区感知日期、纯数值日期列、混合格式列均拒绝。
- **Task 6 接口提示**：`load_combined_breadth(history_path, online_path)` 在 `online_path`
  为 None / 不存在 / 仅表头时返回历史副本；合并结果列序固定 `BREADTH_COLUMNS`、date
  `datetime64[ns]`、三计数 `int64`、RangeIndex；`append_breadth_row` 返回的也是同一规范帧。
- 未发现遗留告警、临时文件残留或对既有模块的耦合；测试完全离线。

---

## 6. Fix round 1（审查 Important 问题 2 项）

### 6.1 修复内容
- **超范围日期（`bubble/breadth_online.py` `_load_online_frame`）**：`pd.to_datetime` 对
  `9999-12-31` / `2262-04-12` / `0001-01-01` 等超出 `datetime64[ns]` 范围的日期返回
  `datetime64[us]`，随后 `to_numpy(dtype="datetime64[ns]")` 抛 `OverflowError`，原先只捕获
  `(ValueError, TypeError)` 导致裸异常逃出且未点名路径。现于转换前按
  `pd.Timestamp.min` / `pd.Timestamp.max` 检查，越界即抛点名原始日期文本与文件路径的
  `ValueError`；同时转换处 `except` 补入 `OverflowError` 作为兜底。
- **超大计数（`bubble/breadth_online.py` `_validate_count`）**：新增模块常量
  `_INT64_MAX = int(np.iinfo(np.int64).max)`；非负校验后若 `number > _INT64_MAX`，抛点名
  字段名、int64 上限与实际值的 `ValueError`。因此 `append_breadth_row` 与 CLI（`run`/`main`）
  对 `total=2**63`、`up_count=2**63`、`np.uint64(2**63)` 等均走既有错误路径：函数抛
  `ValueError`，CLI 打印 `错误：...` 到 stderr 并返回 2，不再出现 `OverflowError` traceback。

### 6.2 新增测试（`tests/test_breadth_online.py`，5 个函数 / 14 个用例）
- `test_load_combined_out_of_range_online_date_raises_valueerror_naming_path`
  （`9999-12-31`、`2262-04-12`、`0001-01-01` 三例）：`load_combined_breadth` 抛 `ValueError`，
  信息含在线文件路径与 `date`。
- `test_append_existing_out_of_range_date_raises_valueerror_naming_path`
  （同上三例）：既有在线表含超范围日期时 `append_breadth_row` 抛点名路径的 `ValueError`，
  原文件字节不变、无临时残留。
- `test_append_rejects_counts_beyond_int64`（5 例：`up_count=2**63`、
  `limit_down_count=2**63`、`total=2**63`、`total=2**63+1`、`total=np.uint64(2**63)`）：
  抛 `ValueError`，信息含对应字段名与 `int64`；不创建文件、无临时残留。
- `test_append_accepts_int64_max_total`（1 例边界）：`total=2**63-1` 仍可正常追加并 CSV
  往返为 `int64`，确认上限校验不误伤合法最大值。
- `test_cli_overflowing_count_returns_two_and_prints_error`（`run` / `main` 两例）：
  `--total 9223372036854775808` 返回 2，stdout 为空、stderr 以 `错误：` 开头且含 `total`
  与 `int64`，不落盘、无临时残留。
- 测试统计更新为 **36 个测试函数 / 97 个用例**。

### 6.3 TDD Evidence（fix round 1）

#### RED（修复前，仅新增测试）
命令：
```
python -m pytest -q -W error tests/test_breadth_online.py
```
输出（节选）：
```
E           OverflowError: The elements provided in the data cannot all be casted to the dtype int64
...
FAILED tests/test_breadth_online.py::test_load_combined_out_of_range_online_date_raises_valueerror_naming_path[9999-12-31]
FAILED tests/test_breadth_online.py::test_load_combined_out_of_range_online_date_raises_valueerror_naming_path[2262-04-12]
FAILED tests/test_breadth_online.py::test_load_combined_out_of_range_online_date_raises_valueerror_naming_path[0001-01-01]
FAILED tests/test_breadth_online.py::test_append_existing_out_of_range_date_raises_valueerror_naming_path[9999-12-31]
FAILED tests/test_breadth_online.py::test_append_existing_out_of_range_date_raises_valueerror_naming_path[2262-04-12]
FAILED tests/test_breadth_online.py::test_append_existing_out_of_range_date_raises_valueerror_naming_path[0001-01-01]
FAILED tests/test_breadth_online.py::test_append_rejects_counts_beyond_int64[kwargs0-up_count]
FAILED tests/test_breadth_online.py::test_append_rejects_counts_beyond_int64[kwargs1-limit_down_count]
FAILED tests/test_breadth_online.py::test_append_rejects_counts_beyond_int64[kwargs2-total]
FAILED tests/test_breadth_online.py::test_append_rejects_counts_beyond_int64[kwargs3-total]
FAILED tests/test_breadth_online.py::test_append_rejects_counts_beyond_int64[kwargs4-total]
FAILED tests/test_breadth_online.py::test_cli_overflowing_count_returns_two_and_prints_error[run]
FAILED tests/test_breadth_online.py::test_cli_overflowing_count_returns_two_and_prints_error[main]
13 failed, 84 passed in 5.47s
```
说明：13 个失败全部对应两项审查边界（`test_append_accepts_int64_max_total` 边界用例通过）。

#### GREEN（修复后）
聚焦命令：
```
python -m pytest -q -W error tests/test_breadth_online.py
```
输出：
```
........................................................................ [ 74%]
.........................                                                [100%]
97 passed in 3.44s
```
全量命令：
```
python -m pytest -q -W error tests
```
输出（节选）：
```
........................................................................ [ 10%]
...
........................................................................ [ 93%]
.............................................                            [100%]
693 passed in 14.21s
```

### 6.4 Fix round 1 改动文件
- 修改 `bubble/breadth_online.py`（`_validate_count` + `_load_online_frame` 日期范围校验/兜底）
- 修改 `tests/test_breadth_online.py`（追加 5 个函数 / 14 个用例）
- 修改 `docs/superpowers/plans/phase2-briefs/task-3-report.md`（追加本节）
- 未修改其他模块或既有测试；未执行 git 操作。
