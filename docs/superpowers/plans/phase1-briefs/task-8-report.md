# Task 8 报告：编排入口 `bubble/pipeline.py` 与端到端验收

**Status:** DONE
**Commits:** none（非 git 仓库，`git rev-parse --is-inside-work-tree` 输出 `fatal: not a git repository`，未初始化 git）

## 交付文件

| 文件 | 变更 |
|---|---|
| `bubble/pipeline.py` | 新建：12 步编排入口；`build_parser()`、`run(argv)`、`main(argv)`；模块顶层 `from bubble.sources import fetch_daily`（测试 monkeypatch `bubble.pipeline.fetch_daily`） |
| `tests/test_pipeline.py` | 新建：8 个离线测试（brief 指定 6 个 + 控制器裁定 `test_pipeline_rejects_cache_with_refresh` + `--limit-threshold` 越界校验） |
| `docs/superpowers/plans/phase1-briefs/task-8-report.md` | 本报告 |

未修改任何既有模块或既有测试；无新增依赖（仅用既有 `pandas`、`numpy`（测试夹具）与标准库）。

## 实现要点（逐条对照 brief 12 步）

1. **参数**：`code`（位置）、`--signal-spec`（必填）、`--start`（必填）、`--end`（必填）、`--data-source {auto,baostock,akshare,cache}`（默认 `auto`）、`--refresh`（flag）、`--cache-dir`（默认 `<project>/data/cache`）、`--breadth-path`（默认 `<project>/data/derived/breadth.csv`）、`--index-code`（默认 None）、`--initial-capital`（默认 `INITIAL_CAPITAL=100000`）、`--output-root`（None）、`--board`（`choices=sorted(LIMIT_THRESHOLDS)`）、`--limit-threshold`、`--warmup-bars`（默认 60）。`--limit-threshold` 不在 `(0,1)` 抛 `ValueError`；随后 `load_signal_spec(args.signal_spec)`。
2. **stage / 指数代码**（内部 `_resolve_stage`）：`spec.formula` 非 None 时相对路径按 `PROJECT_ROOT` 解析（与 `signal._check_formula_reference` 一致）→ `load_formula` → `validate_calibration(formula.calibration)` → `index_code = args.index_code or formula.calibration.get("index_code", "sh000001")` → `SimpleNamespace(**to_stage_fields(formula, exit_timing="次日开盘"))`；否则 `index_code = args.index_code or "sh000001"`、`stage = SimpleNamespace(entry_timing=spec.entry_timing, exit_timing="次日开盘")`。
3. **预热取数**：`ext_start = (start_ts - max(120, warmup_bars*2) 自然日).strftime("%Y%m%d")`；`fetch_daily(code, ext_start, end_iso, asset="auto", source=args.data_source, cache_dir=Path(args.cache_dir), refresh=args.refresh, validate=False)` → `build_qfq_prices(raw)` → `validate_coverage(raw, start_iso, end_iso)`（请求区间必须覆盖，消息沿用 `未覆盖请求区间`）。
4. **指数**：`fetch_daily(index_code, ext_start, end_iso, asset="index", source=..., cache_dir=..., refresh=..., validate=False)` → `market = DataFrame({"date": idx_raw["date"], "market_close": idx_raw["close"]})`。
5. **广度**：`load_breadth(args.breadth_path)`；若空表或 `bmin > start_ts + 7 天` 或 `bmax < end_ts - 7 天` → `ValueError`，消息点名实际覆盖区间与请求区间，并含「本阶段不接在线广度数据，请重跑 `python -m bubble.breadth build` 或缩小回测区间」（含「在线广度」）。
6. **`work` 信号帧**：`date`、`open/high/low/close = qfq 的 *_qfq`、`volume`（若存在）、`prev_close = work["close"].shift(1)`、`prev_close_qfq = work["close"].shift(1)`（均在扩展区间上算好再裁），保留 `is_st / source / snapshot_date`。
7. **信号求值与裁剪**：`signaled = evaluate_signals(work, spec, market=market, breadth=breadth)`；按 `start <= date <= end` 裁剪得 `trimmed`（`copy().reset_index(drop=True)`）；`warmup_n = (work["date"] < start_ts).sum()`，`< args.warmup_bars` → `实际预热不足：{n}/{args.warmup_bars} 个交易日`，否则 `已按 {n} 个交易日预热后裁剪`。裁剪后把 `open/high/low/close` 同值映射为 `open_qfq/high_qfq/low_qfq/close_qfq`（engine 必需列；见下方 TDD 过程）。
8. **`board`**：`--board` 给出 → 整列取该值，`board_source = "命令行 --board 显式指定"`（沿用 `bubble/main.py` 既有措辞，含「显式」）；否则逐行 `is_st` 为真 → `"ST"`，其余 `_infer_board(code)`，`board_source = "数据 is_st + 代码前缀推断"`。`meta.board = args.board or _infer_board(args.code)`（无显式时按代码前缀档，ETF 前缀落 `main`）。
9. **撮合**：`run_backtest(trimmed, stage, signal_depends_on_close=spec.signal_depends_on_close, cost_hook=make_cost_hook(DEFAULT_PARAMS), initial_capital=args.initial_capital, limit_threshold=args.limit_threshold)`（成本默认值未改动）。
10. **归类**：`cls = summarize_stage(result.trades)`。
11. **`ReportMeta`**：brief 列出的全部旧字段 + 9 个新字段逐字对齐：
    - `data_source = "+".join(sorted(set(qfq["source"].astype(str)))) + f"（快照 {pd.Timestamp(snapshot_date):%Y-%m-%d}）"`
    - `breadth_note = f"本地 stock data 派生；覆盖 {bmin:%Y-%m-%d} ~ {bmax:%Y-%m-%d}；ST 按板块阈值近似排除（本地无 ST 字段）"`
    - `exit_rules_note`：仅当 `trimmed` 含 `take_profit_price` 或 `stop_loss_price` 列时写入 brief 指定的完整口径原文，否则 `None`
    - `classification_detail`：`f"中位持仓 {median} 个交易日（阈值：{thresholds}）"`；`median is None` 时 `f"无完整平仓交易（阈值：{thresholds}）"`
    - `unevaluated_rules = tuple(spec.unevaluated_rules)`、`strategy_name = spec.name`、`signal_spec = str(args.signal_spec)`、`warmup_note`
12. **导出与打印**：`export_backtest(result, meta, output_root=args.output_root)` → 打印 `回测完成：<code>`、最终金额、最大回撤、成交笔数、策略归类及 csv/png/report 路径；返回 0。

### 控制器裁定落实（Task 2 review）

- 在 `run` 解析参数后、`load_signal_spec` 与任何 `fetch_daily` 之前：
  ```
  if args.data_source == "cache" and args.refresh:
      raise ValueError("--refresh 不能与 --data-source cache 同时使用：仅读缓存无法强制刷新")
  ```
- 测试 `test_pipeline_rejects_cache_with_refresh` 断言 `ValueError`（`pytest.raises(ValueError, match="--refresh 不能与 --data-source cache 同时使用")`）且 fake `fetch_daily` 调用列表为空（未触达数据源）。

### 额外健壮性（不改变 brief 行为）

- `--warmup-bars < 0` → `ValueError`；`--start > --end` → `ValueError`。
- 空广度表、空裁剪结果、缺失 `qfq_base_date/snapshot_date` 元数据均显式 `ValueError`（不静默产出空报告）。
- `main` 捕获 `(ValueError, OSError, pd.errors.ParserError)`，stderr 打印 `错误：{exc}` 并返回 2（沿用 `bubble/main.py` 约定）；argparse 缺参/非法 choices 由 argparse 以 `SystemExit(2)` 退出。

## TDD 证据

### RED：先写测试，确认失败

命令（`TEMP`/`TMP`/`TMPDIR` 指向工作区内 `.pytest_tmp_task8`）：

```
python -m pytest -v -W error tests/test_pipeline.py --basetemp="C:/Users/July Workshop/Desktop/Target/Bubble V0.1/.pytest_tmp_task8/base"
```

输出（节选）：

```
collected 0 items / 1 error
...
tests\test_pipeline.py:30: in <module>
    import bubble.pipeline as pipeline_mod
E   ModuleNotFoundError: No module named 'bubble.pipeline'
=========================== short test summary info ============================
ERROR tests/test_pipeline.py
!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
============================== 1 error in 1.14s ===============================
```

### 首次实现后的中间 RED（发现 `*_qfq` 列契约缺口）

命令：`python -m pytest -v -W error tests/test_pipeline.py --basetemp=.../base2`

```
tests/test_pipeline.py::test_pipeline_end_to_end_creates_outputs FAILED
tests/test_pipeline.py::test_pipeline_with_formula_builds_stage_and_uses_calibration FAILED
...
bubble\engine.py:112: ValueError
E   ValueError: 缺少必需列：['close_qfq', 'high_qfq', 'low_qfq', 'open_qfq']
2 failed, 6 passed in 1.33s
```

根因：brief 第 6 步的 `work` 以 `open/high/low/close` 命名（信号表达式列名），而 `evaluate_signals` 保留原列名输出，第 9 步 `run_backtest` 要求 `*_qfq` 列。修复：在裁剪后的 `trimmed` 上把 `open/high/low/close` 同值映射到 `open_qfq/high_qfq/low_qfq/close_qfq`（`bubble/pipeline.py` 第 7 步），不改变信号输入列名约定。

### GREEN：聚焦测试通过（最终代码）

命令：

```
python -m pytest -v -W error tests/test_pipeline.py --basetemp="C:/Users/July Workshop/Desktop/Target/Bubble V0.1/.pytest_tmp_task8/focus_final"
```

输出：

```
collected 8 items

tests/test_pipeline.py::test_pipeline_end_to_end_creates_outputs PASSED  [ 12%]
tests/test_pipeline.py::test_pipeline_with_formula_builds_stage_and_uses_calibration PASSED [ 25%]
tests/test_pipeline.py::test_pipeline_rejects_invalid_limit_threshold PASSED [ 37%]
tests/test_pipeline.py::test_pipeline_rejects_cache_with_refresh PASSED  [ 50%]
tests/test_pipeline.py::test_pipeline_breadth_out_of_range_raises PASSED [ 62%]
tests/test_pipeline.py::test_pipeline_short_data_raises_through_validate_coverage PASSED [ 75%]
tests/test_pipeline.py::test_pipeline_main_returns_2_on_value_error PASSED [ 87%]
tests/test_pipeline.py::test_pipeline_cli_missing_required_args PASSED   [100%]

============================== 8 passed in 1.87s ==============================
```

### 全量验收（最终一次，最终代码）

命令：

```
python -m pytest -q -W error tests --basetemp="C:/Users/July Workshop/Desktop/Target/Bubble V0.1/.pytest_tmp_task8/full_final"
```

输出：

```
........................................................................ [ 13%]
........................................................................ [ 26%]
........................................................................ [ 40%]
........................................................................ [ 53%]
........................................................................ [ 67%]
........................................................................ [ 80%]
........................................................................ [ 94%]
................................                                         [100%]
536 passed in 99.48s (0:01:39)
```

536 = 基线 528 + 新增 8（pipeline）；既有测试全部原样通过，`-W error` 无警告。`git rev-parse --is-inside-work-tree` → `fatal: not a git repository`（NOT_GIT）。

### 端到端产物抽查

e2e 测试生成的临时 `sh600000_backtest/report.md` 实际包含：

- `策略名称：phase1-demo`、`策略归类：中线`、`归类依据：中位持仓 6.0 个交易日（阈值：短线≤5 / 中线≤60 / 长线>60）`
- `数据来源：baostock（快照 2024-06-28）`
- `市场宽度表：本地 stock data 派生；覆盖 2024-01-02 ~ 2024-06-17；ST 按板块阈值近似排除（本地无 ST 字段）`
- `预热：实际预热不足：19/60 个交易日`
- `成交笔数：19`、`最终金额：110,291.13 元`（与 `equity_curve.csv` 末行 equity 一致）
- 第 8 节含 `盘中止盈止损口径：` 完整原文与两条未评估规则原文；第 3 节成本假设为既有默认费率。

## 环境说明

- 运行 pytest 时将 `TEMP`/`TMP`/`TMPDIR` 指向工作区内 `.pytest_tmp_task8` 并传 `--basetemp` 到该目录；测试完成后已删除该临时目录（`rm -rf .pytest_tmp_task8`）。
- 测试全程离线：`bubble.pipeline.fetch_daily` 被 monkeypatch 为合成数据（不导入 baostock / akshare）；广度表用真实 `load_breadth` 读 `tmp_path` 下 CSV。
- 未运行 5368 文件全量广度构建（由控制器另行执行）。

## 自审（Self-review）

- 逐条对照 brief 的 CLI、12 步顺序、ReportMeta 字段与逐字字符串、错误消息要求、6 个指定测试与裁定测试，均一致。
- 仅新建 `bubble/pipeline.py`、`tests/test_pipeline.py` 与本报告；既有模块/测试零改动；无新增第三方依赖。
- `fetch_daily` 在 pipeline 模块顶层导入，测试 monkeypatch `bubble.pipeline.fetch_daily` 生效；两次调用参数（`asset`、`source`、`cache_dir`、`refresh`、`validate=False`）已在测试中断言。
- 成本：`make_cost_hook(DEFAULT_PARAMS)`，未改任何费率默认值。
- 广度覆盖边界与 `validate_coverage` 同为 7 天容差；测试同时覆盖「截止过早」与「起点过晚」两个方向，错误消息均含实际覆盖日期、`在线广度` 与 `bubble.breadth build`。
- 无 pandas/numpy 警告（`-W error` 全量通过）。
- 测试未写入项目 `output/`（全部 `--output-root tmp_path/...`）；`bubble.breadth` 全量构建未触发。

## 假设与关注点

1. **日期归一化**：`--start/--end` 接受 `YYYYMMDD` 或 `YYYY-MM-DD`，经 `pd.Timestamp` 归一化为 ISO `YYYY-MM-DD` 作为 `start_iso/end_iso`（用于 `requested_start/requested_end`、`validate_coverage`、`fetch_daily` 的 `end`）；`ext_start` 按 brief 用 `%Y%m%d`。非法日期字符串的 `ValueError` 由 `main` 转为返回码 2。
2. **显式 `board_source` 措辞**：brief 写「显式 / `数据 is_st + 代码前缀推断`」；实现取 `"命令行 --board 显式指定"`（与 `bubble/main.py` 既有措辞及 `test_report.py` 的 `显式指定` 断言一致），未给 `--board` 时逐字为 `"数据 is_st + 代码前缀推断"`。
3. **无 `--board` 且存在 ST 行时的报告展示**：`board` 列按行正确区分 `ST` / 代码前缀档（engine 逐行取阈值执行）；但 `ReportMeta.board` 是单值，取 `_infer_board(code)`。若数据中同时存在 ST 与非 ST 行且未显式 `--board`，报告第 4 节仅展示代码前缀档阈值，不会列出 ST 行的 5% 档；纯 ST 标的建议显式传 `--board ST`（或后续在报告层扩展混合板块展示）。不影响撮合执行结果。任务限制不改既有 `report.py`，故按此记录为已知展示边界。
4. **`prev_close` 口径**：`work["prev_close"] = work["close"].shift(1)` 与 `prev_close_qfq` 同源（brief 指定）；扩展区间首行 `prev_close` 为 NaN，仅当表达式引用 `prev_close` 且回看为 0 时由 `evaluate_signals` 的 NaN 校验显式报错，符合 Task 3 契约。
5. **额外校验**：`--limit-threshold` 越界、`--warmup-bars < 0`、`--start > --end`、空广度表、空裁剪结果、缺失前复权元数据均显式 `ValueError`；未放宽任何既有模块校验。
6. **性能观察**：最后一次全量运行耗时 99.48s（前一次同代码结构仅微调类型注解前为 11.30s，应为机器负载/磁盘缓存波动），全部 536 用例通过、无警告；无失败或挂起。

---

# Fix round 1 报告（Task 8）

**Status:** DONE
**范围：** 仅修改 `bubble/pipeline.py`、`tests/test_pipeline.py` 与本报告；未改其他模块/既有测试断言，未改成本默认值，未触碰 ledger。

## 修复内容

### Important #1：`meta.board` 无视逐行 `is_st`（已修复）

- `bubble/pipeline.py` 第 8 步重写：先按逐行 `is_st`（缺列/NaN 均按 False，用 `pd.notna` 守卫）与 `_infer_board(code)` 算出 `row_boards` 并写入 `trimmed["board"]`（撮合引擎仍逐行读取该列取阈值，行为不变）。
  - 显式 `--board`：`board = args.board`、`board_source = "命令行 --board 显式指定"`、`row_boards` 全为该值。
  - 未给 `--board` 且 `row_boards` 去重后仅 1 档：`board = row_boards[0]`：
    - 全为 `"ST"`：`board = "ST"`、新增常量 `_BOARD_ST_SOURCE = "数据 is_st 全为 True"`；报告第 4 节实际渲染 `本次有效阈值 5.00%（板块 ST，来源：数据 is_st 全为 True）`。
    - 全为非 ST 同档（如 `main` / `创业板` / `科创板`）：`board_source` 保持 `"数据 is_st + 代码前缀推断"`（与原行为一致）。
  - 未给 `--board` 且 `row_boards` 混合 ST / 非 ST：`board = inferred_board`（代码前缀推断档）、`board_source = "数据 is_st + 代码前缀推断"`，并向 stdout 打印一行提示：`提示：回测区间内板块混合（含 ST 与非 ST），报告板块口径按代码前缀 {inferred_board} 展示；撮合按逐行 board 列取涨跌停阈值`。
- 模块 docstring 第 8 步同步说明上述 `meta.board` 规则；原报告「假设与关注点 #3」的纯 ST 展示边界已被本条修复取代（全 ST 不再误报 `板块 main` / `9.70%`）。

### Important #2：公式 `calibration["index_code"]` 判别测试（实现已合规，补齐测试锁定）

- 核对实现：`_resolve_stage` 在 `spec.formula` 非 None 时执行 `load_formula -> validate_calibration(formula.calibration) -> index_code = index_code_arg or formula.calibration.get("index_code", "sh000001")`，本已真正读取口径而非硬编码。
- 在 `tests/test_pipeline.py` 新增判别性测试：选用经 `validate_calibration` 校验通过的非常规值 `{"index_code": "sh000300"}`（`bubble/formula.py` 仅要求非空 str，`load_formula` 实测返回 `calibration["index_code"] == "sh000300"`），断言 `fetch_daily` 第 2 次调用（`asset="index"`）的 `code == "sh000300"`；并新增 `--index-code sh000905` 覆盖公式口径的测试。
- `write_formula` 辅助函数新增可选参数 `calibration`（默认 `{}`，既有调用与断言不变）。

### 顺带补强（可选，已加）

- `is_st` NaN 守卫：遍历 `trimmed["is_st"]` 时 `pd.notna(flag)` 才取 `bool(flag)`，`NaN/None` 按 `False`，避免 `.astype(bool)` 把 NaN 当 True。
- 预热充足分支测试：`--warmup-bars 19`（实际预热 19 行）断言报告含 `预热：已按 19 个交易日预热后裁剪`。

## 新增测试（仅追加，未改动既有测试函数与断言）

| 测试名 | 覆盖点 |
|---|---|
| `test_pipeline_all_st_uses_st_board_when_board_not_given` | 全区间 `is_st=True`、未给 `--board` → 报告第 4 节 `本次有效阈值 5.00%（板块 ST，来源：数据 is_st 全为 True）`，不再出现 `板块 main` |
| `test_pipeline_mixed_st_keeps_inferred_board_and_prints_notice` | 区间内部分行 `is_st=True`（行 20–24）→ stdout 含 `提示：` 与 `混合`，报告保留 `9.70%（板块 main，来源：数据 is_st + 代码前缀推断）` |
| `test_pipeline_formula_uses_custom_calibration_index_code` | 公式 `calibration={"index_code": "sh000300"}` → 指数取数 `code == "sh000300"` 且 `asset == "index"` |
| `test_pipeline_index_code_flag_overrides_formula_calibration` | 同一公式 + `--index-code sh000905` → 指数取数 `code == "sh000905"` |
| `test_pipeline_warmup_sufficient_note` | 预热充足分支 → `预热：已按 19 个交易日预热后裁剪` |

既有 8 个测试函数与断言保持原样，全部通过（共 13 个 pipeline 测试）。

## TDD 证据（Fix round 1）

### RED：新增判别测试在修复前失败

命令：

```
python -m pytest -v -W error tests/test_pipeline.py --basetemp="C:/Users/July Workshop/Desktop/Target/Bubble V0.1/.pytest_tmp_task8/fix1_red"
```

输出（节选）：

```
tests\test_pipeline.py:466: AssertionError
E   AssertionError: assert '本次有效阈值 5.00%（板块 ST，来源：数据 is_st 全为 True）' in '... 本次有效阈值 9.70%（板块 main，来源：数据 is_st + 代码前缀推断） ...'
...
tests\test_pipeline.py:492: AssertionError
E   AssertionError: assert '提示：' in '回测完成：sh600000 ...'
FAILED tests/test_pipeline.py::test_pipeline_all_st_uses_st_board_when_board_not_given
FAILED tests/test_pipeline.py::test_pipeline_mixed_st_keeps_inferred_board_and_prints_notice
2 failed, 11 passed in 3.12s
```

（`test_pipeline_formula_uses_custom_calibration_index_code`、`test_pipeline_index_code_flag_overrides_formula_calibration`、`test_pipeline_warmup_sufficient_note` 在修复前即通过——印证公式分支实现本就读口径、`--index-code` 优先级与预热充足分支已正确；新测试作为防回归判别锁定。）

### GREEN：聚焦测试通过

命令：

```
python -m pytest -v -W error tests/test_pipeline.py --basetemp="C:/Users/July Workshop/Desktop/Target/Bubble V0.1/.pytest_tmp_task8/fix1_green"
```

输出：

```
collected 13 items

tests/test_pipeline.py::test_pipeline_end_to_end_creates_outputs PASSED  [  7%]
tests/test_pipeline.py::test_pipeline_with_formula_builds_stage_and_uses_calibration PASSED [ 15%]
tests/test_pipeline.py::test_pipeline_rejects_invalid_limit_threshold PASSED [ 23%]
tests/test_pipeline.py::test_pipeline_rejects_cache_with_refresh PASSED  [ 30%]
tests/test_pipeline.py::test_pipeline_breadth_out_of_range_raises PASSED  [ 38%]
tests/test_pipeline.py::test_pipeline_short_data_raises_through_validate_coverage PASSED  [ 46%]
tests/test_pipeline.py::test_pipeline_main_returns_2_on_value_error PASSED  [ 53%]
tests/test_pipeline.py::test_pipeline_cli_missing_required_args PASSED  [ 61%]
tests/test_pipeline.py::test_pipeline_all_st_uses_st_board_when_board_not_given PASSED [ 69%]
tests/test_pipeline.py::test_pipeline_mixed_st_keeps_inferred_board_and_prints_notice PASSED [ 76%]
tests/test_pipeline.py::test_pipeline_formula_uses_custom_calibration_index_code PASSED [ 84%]
tests/test_pipeline.py::test_pipeline_index_code_flag_overrides_formula_calibration PASSED [ 92%]
tests/test_pipeline.py::test_pipeline_warmup_sufficient_note PASSED      [100%]

============================= 13 passed in 2.82s ==============================
```

### GREEN：全量测试通过（最终一次）

命令：

```
python -m pytest -q -W error "C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests" --basetemp="C:/Users/July Workshop/Desktop/Target/Bubble V0.1/.pytest_tmp_task8/fix1_full"
```

输出：

```
........................................................................ [ 13%]
........................................................................ [ 26%]
........................................................................ [ 39%]
........................................................................ [ 53%]
........................................................................ [ 66%]
........................................................................ [ 79%]
........................................................................ [ 93%]
.....................................                                    [100%]
541 passed in 10.31s
```

541 = 基线 528 + 原 8 个 pipeline 测试 + 新增 5 个 = 541；全部通过、`-W error` 无警告、无 stdout 噪声（除测试预期打印的提示/摘要外，输出 pristine）。

## Fix round 1 自审

- 仅改动 `bubble/pipeline.py`（第 8 步板块口径 + 常量 + docstring）、`tests/test_pipeline.py`（追加 5 个测试、`write_formula` 可选 `calibration` 参数、补 `validate_calibration` 导入）与本报告；既有 8 个测试函数本体与断言未动。
- 引擎仍收到逐行 `board` 列（`trimmed["board"] = row_boards`），全 ST 时全行 `"ST"`、混合时逐行 `"ST"`/前缀档；`--limit-threshold` 覆盖逻辑未变。
- 报告第 4 节在全 ST 时展示 `5.00%` / `板块 ST` / `数据 is_st 全为 True`；混合时保留推断档并额外向 stdout 提示（报告静态「其他档位（未生效）」文本由既有 `report.py` 决定，未改动）。
- 成本默认值、缓存/刷新裁定、日期/预热/广度逻辑均未改动。
- 已清理工作区内 `.pytest_tmp_task8` 临时目录（测试完成后）。
