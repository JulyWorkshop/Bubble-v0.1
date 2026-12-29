# Task 1 报告：历史广度表 `bubble/breadth.py`

日期：2026-12-20
Brief：`docs/superpowers/plans/phase1-briefs/task-1-brief.md`
结论：**DONE**（无阻塞；提示见「Concerns」）

## 1. 实现了什么

新增 `bubble/breadth.py`（未改动任何既有 `bubble/` 模块与 6 个既有测试文件），提供 brief 指定接口：

| 接口 | 实现 |
|---|---|
| `BREADTH_COLUMNS` | `("date", "up_count", "limit_down_count", "total")` |
| `LIMIT_DOWN_THRESHOLDS` | `{"main": 0.097, "创业板": 0.20, "科创板": 0.20}` |
| `build_breadth(data_dir, out_path=None)` | 校验目录（不存在 / 非目录 / 无 CSV -> `ValueError` 点名路径）；读取全部 `*.csv` → 逐文件按日聚合 → 跨文件按 `date` `groupby().sum()`；输出按 `date` 升序、列恰为 `BREADTH_COLUMNS`、`date` 为 `datetime64[ns]`、计数为 `int64`；写 CSV（`to_csv(index=False)`，父目录 `mkdir(parents=True, exist_ok=True)`）；`out_path=None` 写 `DEFAULT_OUT_PATH`；返回 DataFrame |
| `load_breadth(path=None)` | 默认 `DEFAULT_OUT_PATH`；读 CSV（`utf-8-sig`），缺列 -> `ValueError` 点名路径与缺失列；只取 `BREADTH_COLUMNS` 四列；`date` 转 `datetime64[ns]` 并升序排序、重置索引 |
| 路径常量 | `PROJECT_ROOT = Path(__file__).resolve().parent.parent`；`DEFAULT_OUT_PATH = PROJECT_ROOT / "data" / "derived" / "breadth.csv"`；另增 `DEFAULT_DATA_DIR = PROJECT_ROOT / "stock data"` 作 CLI 默认 |
| CLI | `main(argv=None) -> int`；`build` 子命令支持 `--data-dir`（默认 `<项目>/stock data`）与 `--out`（默认 `DEFAULT_OUT_PATH`）；`ValueError / OSError / ParserError` 打印到 stderr（`错误：...`）返回 2；模块带 `if __name__ == "__main__": raise SystemExit(main())`，可 `python -m bubble.breadth build ...` |

口径落地（逐条对应 brief / spec §9.2）：

- 文件名取 6 位代码：`sh600000.csv` → `600000`、`sz000150.csv` → `000150`；代码以 `30` 开头取 `创业板` 0.20、`68` 开头取 `科创板` 0.20，其余取 `main` 0.097。
- 读取：先按 `utf-8-sig` 读表头校验所需列，再 `pd.read_csv(..., usecols=["交易日期","收盘价","前收盘价","成交量"])`；任一阶段 `UnicodeDecodeError` 回退 `gb18030`；缺列消息含文件名与缺失列（如 `sh600000.csv 缺少所需列：['前收盘价']（文件：...）`）；空文件转成点名文件的 `ValueError`。
- `pd.to_numeric(..., errors="raise")` 转换 `收盘价 / 前收盘价 / 成交量`；`pd.to_datetime` 解析 `交易日期`。
- 停牌：`成交量 <= 0` 或 NaN（`volume > 0` 为 False）整行不计入 `up_count / limit_down_count / total`。
- `up_count`：`close > prev_close`（含 ST）；`limit_down_count`：`close <= prev_close * (1 - 阈值)`（阈值近似排除 ST，主板 ST -5% 达不到 9.7% 自然不计）；`total`：当日 `成交量 > 0` 的行数。
- 全部股票都停牌时返回空表但保留完整 schema/dtype（date `datetime64[ns]`、计数 `int64`），仍写出 CSV，`load_breadth` 可无损往返。
- 不引入新依赖（仅 `argparse / sys / pathlib / typing` 与既有 `pandas`）。

关于 pandas 3.1.2：`pd.to_datetime` 默认产出 `datetime64[us]`，实现里显式 `.astype("datetime64[ns]")`（build 与 load 两处），满足 brief「`date` 为 `datetime64[ns]`」并由测试断言 dtype。

## 2. 测试与结果

新增 `tests/test_breadth.py`，共 **12** 个用例（brief 要求 5 个全部包含）：

- `test_build_aggregates_counts_per_date`：6 个 GB18030 迷你 CSV（sh600000 涨 +10%、sh600001 -5% 模拟主板 ST、sh600002 -10%、sz300001 创业板 -20% 边界、sz300002 创业板 -10.5% 未及 20%、sz000001 停牌：首日成交量 0、次日 NaN）+ 两日数据（sh600000 故意倒序写入）。断言首日 `up_count == 1`、`limit_down_count == 2`（sh600002 + sz300001）、`total == 5`；次日 `3 / 1 / 5`；列恰为 `BREADTH_COLUMNS`、`date` 为 `datetime64[ns]` 且升序。
- `test_build_writes_csv_and_load_roundtrip`：`build_breadth(breadth_dir, 嵌套 out)` 自动建父目录并写出 CSV；`load_breadth(out).equals(built)`；`load_breadth` 缺 `total` 列 -> `ValueError` 消息含 `total` 与文件路径。
- `test_build_missing_or_empty_dir_raises`：不存在目录、空目录、指向文件而非目录三种情况均 `ValueError` 且消息含路径；未写出输出文件。
- `test_missing_required_column_raises`：缺 `前收盘价` 的 `sh600000.csv` -> `ValueError` 消息含文件名与 `前收盘价`。
- `test_cli_build_returns_zero_and_writes_output`：`main(["build", "--data-dir", ..., "--out", ...]) == 0`、文件存在且可加载、stdout 含输出路径、stderr 为空。
- 补充覆盖：`test_module_constants`（三常量逐字断言 + 默认路径）、`test_load_breadth_sorts_dates_and_keeps_exact_columns`（乱序 CSV 排序 + 丢弃多余列 + 重置索引）、`test_cli_error_returns_two_and_reports_to_stderr`（错误返回 2，stderr 含路径，不写文件）、`test_build_default_out_path_when_out_is_none`（monkeypatch `DEFAULT_OUT_PATH` 验证 `out_path=None` 与 `load_breadth()` 默认路径）、`test_board_thresholds_by_code_prefix`（68/30/00 前缀阈值 + `utf-8-sig` 优先解码）、`test_invalid_filename_raises`、`test_all_suspended_yields_empty_table_with_schema`。
- 测试全程使用 `tmp_path` 合成 CSV，不触碰真实 `stock data/`。

结果：

- 聚焦：`python -m pytest -v -W error tests/test_breadth.py` → **12 passed in 1.76s**，无警告。
- 全量：`python -m pytest -q -W error C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests` → **343 passed in 5.54s**（331 既有 + 12 新增），无警告、无回归。
- 真实数据抽查（不写入）：对真实 GB18030 文件 `sh600000 / sz300001 / sh688001 / sz000001` 调 `_aggregate_file`，产出行数 3653 / 3607 / 1380 / 3630，`date` 为 `datetime64[ns]`，覆盖至 2025-03-31；200 个真实文件聚合耗时 3.88s（据此估算 5368 个约 104s，符合计划「预计几分钟」）。

### 运行环境说明

直接运行 pytest 时，pytest 自动清理 `%TEMP%\pytest-of-July Workshop\garbage-*` 触发沙箱批量删除审批并被用户拒绝，命令未执行。随后把 `TEMP` / `TMP` 重定向到工作区内 `.pytest_tmp_task1`（pytest 临时根落在工作区，不再触碰工作区外目录）重跑上述两条命令，结果即上。另：带 `| tail` 的 pytest 管道命令退出码取 tail 的 0，本文结论以 pytest 汇总行 `12 passed` / `343 passed` 为准。

## 3. TDD 证据

**RED（Step 2）** — 命令（先只写 `tests/test_breadth.py`，尚未创建 `bubble/breadth.py`）：

```
cd C:/Users/July Workshop/Desktop/Target/Bubble V0.1 && python -m pytest -v -W error tests/test_breadth.py
```

失败输出（关键行）：

```
rootdir: C:\Users\July Workshop\Desktop\Target\Bubble V0.1
collecting ... collected 0 items / 1 error
=================================== ERRORS ====================================
___________________ ERROR collecting tests/test_breadth.py ____________________
...
tests\test_breadth.py:10: in <module>
    from bubble import breadth
E   ImportError: cannot import name 'breadth' from 'bubble' (C:\Users\July Workshop\Desktop\Target\Bubble V0.1\bubble\__init__.py)
=========================== short test summary info ============================
ERROR tests/test_breadth.py
!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
============================== 1 error in 0.81s ===============================
```

为何是预期失败：brief Step 2 明确 Expected: FAIL（模块 `bubble.breadth` 不存在）。当时仅有测试文件，`from bubble import breadth` 因模块未创建在收集期即报 ImportError（等价的「模块不存在」失败），不是断言写错或环境问题。

**GREEN（Step 4）** — 创建 `bubble/breadth.py` 后：

```
cd C:/Users/July Workshop/Desktop/Target/Bubble V0.1 && TEMP=.../.pytest_tmp_task1 TMP=.../.pytest_tmp_task1 python -m pytest -v -W error tests/test_breadth.py
```

通过输出（关键行）：

```
collected 12 items
tests/test_breadth.py::test_module_constants PASSED                      [  8%]
tests/test_breadth.py::test_build_aggregates_counts_per_date PASSED      [ 16%]
tests/test_breadth.py::test_build_writes_csv_and_load_roundtrip PASSED   [ 25%]
tests/test_breadth.py::test_load_breadth_sorts_dates_and_keeps_exact_columns PASSED [ 33%]
tests/test_breadth.py::test_build_missing_or_empty_dir_raises PASSED     [ 41%]
tests/test_breadth.py::test_missing_required_column_raises PASSED        [ 50%]
tests/test_breadth.py::test_cli_build_returns_zero_and_writes_output PASSED [ 58%]
tests/test_breadth.py::test_cli_error_returns_two_and_reports_to_stderr PASSED [ 66%]
tests/test_breadth.py::test_build_default_out_path_when_out_is_none PASSED [ 75%]
tests/test_breadth.py::test_board_thresholds_by_code_prefix PASSED      [ 83%]
tests/test_breadth.py::test_invalid_filename_raises PASSED               [ 91%]
tests/test_breadth.py::test_all_suspended_yields_empty_table_with_schema PASSED [100%]
============================= 12 passed in 1.76s ==============================
```

首次实现后即 12/12 通过；未为通过测试而放宽断言或口径。之后仅做一处等价可读性修改（`dates.index[traded]` → `dates.loc[traded].index`）并重跑全绿。

全量输出（关键行）：

```
........................................................................ [ 20%]
........................................................................ [ 41%]
........................................................................ [ 62%]
........................................................................ [ 83%]
.......................................................                  [100%]
343 passed in 5.54s
```

## 4. 文件变更

| 操作 | 路径 |
|---|---|
| 新增 | `bubble/breadth.py` |
| 新增 | `tests/test_breadth.py` |
| 新增（本报告） | `docs/superpowers/plans/phase1-briefs/task-1-report.md` |
| 测试副产物（非源码） | 工作区内 `.pytest_tmp_task1/`（pytest 临时根，见上）；`.pytest_cache/` 常规更新 |

工作区非 git，**无 commit**。`bubble/` 既有 8 个文件与 `tests/` 既有 6 个测试文件未改动；未改 ledger（Step 5 由控制器追加版本记录）。

## 5. 自审（fresh eyes）

- **完整性**：brief 的 2 个常量 + 2 个函数 + CLI + 3 个路径常量全部落地；口径逐条对照（停牌剔除、ST 近似、30/68 阈值、`datetime64[ns]`、升序、列恰为 `BREADTH_COLUMNS`、缺列/缺目录报错点名文件与列/路径）。
- **质量**：读取用表头预检 + `usecols`，避免 `usecols` 报错消息不含具体缺失列的问题；解码回退覆盖表头与正文；`load_breadth` 丢弃多余列、强制列序与 dtype；默认路径在调用时读取模块常量（便于 monkeypatch，也避免 import 时固化）；空表/全停牌仍保持 schema 可往返。
- **纪律**：先写失败测试确认 RED 再实现；未动既有模块与测试、未加依赖、未写信号/抓取代码；全量 `-W error` 343 绿无回归。
- **测试**：brief 5 个必备用例齐备，另补常量、默认路径、阈值前缀、UTF-8-sig、乱序排序、文件名非法、全停牌空表与 CLI 错误路径；断言值全部手算核对（如首日 1/2/5、次日 3/1/5、68/30/00 阈值 2 跌停 / 4 总数）。
- **自审修正**：`total` 的索引由 `dates.index[traded]` 改为 `dates.loc[traded].index`（语义更直接、不依赖布尔 Series 的 Index 索引行为）；其余未发现需返工问题。

## 6. Concerns（供 controller 参考，均不阻塞）

1. **文件名校验略严于 brief**：除 `sh/sz/bj` + 6 位数字外，仅接受裸 6 位数字文件名；其他名字（如 `bad.csv`）抛 `ValueError` 点名文件，避免用错阈值。已核对真实 `stock data/` 5368 个文件名全部匹配 `^(sh|sz)\d{6}\.csv$`，不影响全量构建。
2. **`load_breadth` 缺文件抛 `ValueError`**（点名路径），与 `build_breadth` 的目录错误口径一致；若 Task 8 pipeline 期望 `FileNotFoundError`，需同步调整捕获。`load_breadth` 对多余列静默丢弃而非报错（输出恒为四列）；若要求严格列集可收紧。
3. **未执行完整 5368 文件真实构建**：brief 未要求本任务产出 `data/derived/breadth.csv`；仅抽查 4 个真实文件并做 200 文件性能探针（估约 104s）。真实全量产物留待后续任务/验收命令生成。
4. **测试临时目录**：因沙箱拒绝 pytest 清理工作区外旧临时目录，本次测试用 `TEMP/TMP=.pytest_tmp_task1` 在工作区内运行；该目录残留在工作区根（与既有 `.pytest_tmp_task4fix` 类似），非源码，可按需清理。
5. **pandas 3.1.2 行为**：`pd.to_datetime` 默认分辨率是 `us`，实现已显式转 `ns`；若后续升级 pandas 改变 `to_csv` 日期格式或 `groupby` dtype 推断，现有测试（dtype / roundtrip `equals`）可即时发现。
