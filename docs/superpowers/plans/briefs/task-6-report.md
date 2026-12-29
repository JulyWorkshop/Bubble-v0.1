# Task 6 报告：结果输出与验收

## 状态

完成。全量测试 `pytest -v -W error` **124 passed**（Task 5 结束为 115，本任务新增 9 项）。工作区非 git 仓库，未生成 commit。

## 任务需求与实现

按 `task-6-brief.md` 实现 `bubble/report.py`、`bubble/main.py`、`tests/test_report.py`，输出资金曲线 CSV/PNG 与 Markdown 报告到 `output/<code>_backtest/`。

### `bubble/report.py`

- `ReportMeta`（frozen dataclass）：`code, qfq_base_date, snapshot_date, entry_timing, exit_timing, signal_depends_on_close, cost_applied, cost_params, initial_capital, limit_threshold`。口径由调用方显式提供，报告层不猜测。
- `equity_csv_text(result)` / `write_equity_csv(...)`：直接导出 `BacktestResult.daily_equity`（列 `date,cash,shares,close_qfq,market_value,equity`），UTF-8，可被 pandas 无损读回。
- `write_equity_png(...)`：matplotlib **Agg** 后端绘制 `equity_curve`，英文标签规避缺字体告警；验证 PNG magic bytes `89 50 4E 47`。
- `render_report(result, meta)`：7 节 Markdown，强制包含：
  - 前复权基准日（第 2 节「数据口径与可复现性」）；
  - 数据快照日期（同上）；
  - 成本假设：佣金 0.003（3‰，双向，最低 5.0 元）、印花税 0.0005（0.5‰，卖出单边）、过户费 0.00001（0.01‰，双向）、滑点 0.001（0.1%，双向，独立可加不改写成交价）；
  - 成交时点规则：入场/出场时点、信号是否依赖收盘价、实际生效时点、尾盘未来函数回退至次日开盘、T+1、整手 100 股、涨跌停/停牌约束。
  - 成交明细经 `cost.apply_costs` 后处理，逐笔列出四项费用与合计；摘要给出最终金额、最大回撤、估算总成本与「成本是否已扣减」。
- `default_output_dir(code, root=None)` → `output/<code>_backtest/`；`export_backtest(...)` 一次性写三件套并返回 `{csv, png, report}` 路径字典。

费率固定小数位输出（如过户费写 `0.00001` 而非 Python 的 `1e-05`），保证「含各费率」可被人工/自动核对。

### `bubble/main.py`

CLI：`python -m bubble.main <code> --stage <json> --signals <csv> --start <date> --end <date> [--signal-depends-on-close true|false] [--initial-capital N] [--output-root DIR]`。

链路：`fetch_qfq` → `build_qfq_prices`（取 `attrs` 中基准日/快照日）→ `load_stage_config` → 合并外部 `signal` CSV → 派生 `prev_close_qfq` → `run_backtest(cost_hook=make_cost_hook())` → `export_backtest`。stdout 打印终值/回撤/成交数/产物路径；参数或数据错误返回 2。测试 monkeypatch `bubble.main.fetch_qfq`，不依赖 akshare，无真实交易。

## 验收对照

| 验收项 | 证据 |
|---|---|
| 已知简单策略，资金曲线/回撤/终值与手算一致 | `test_hand_calc_equity_curve_no_cost`（无成本：100000→110000→…→100000，回撤 10000/110000）；`test_hand_calc_with_cost_hook`（初始 100500，逐笔按 `CostParams` 手算，终值 98,819.72，回撤 9.84%） |
| 报告含复权基准日与成本假设 | `test_report_contains_required_metadata`：断言 `2024-01-08`、`2024-01-09`、`0.003/0.0005/0.00001/0.001/5.0`、佣金/印花税/过户费/滑点、尾盘/次日开盘/T+1/100 股/涨跌停 |
| `pytest -v` 全部 PASS | 124 passed（`-W error` 下无告警） |

## TDD 证据

严格 红灯 → 确认预期失败 → 最小实现 → 绿灯 → 全量测试。

**RED（先写 `tests/test_report.py`，`bubble/report.py` 尚不存在）**：

```
$ python -m pytest tests/test_report.py -q
ERROR collecting tests/test_report.py
E   ModuleNotFoundError: No module named 'bubble.report'
1 error in 0.82s
```

**GREEN（实现 `bubble/report.py` + `bubble/main.py` 后）**：

```
$ python -m pytest tests/test_report.py -v
collected 9 items
... 9 passed in 2.24s
```

**全量测试（报告前）**：

```
$ python -m pytest -v -W error
============================= 124 passed in 4.69s =============================
```

## 自审（Self-review）

- 逐项对照 brief：三件套文件与目录 `output/<code>_backtest/` 正确；四项强制声明全部出现在报告中。
- `BacktestResult` 五个固定字段全部被消费：`daily_equity`→CSV、`equity_curve`→PNG、`trades`→成本明细、`max_drawdown`/`final_amount`→摘要。
- 成本链路复用 Task 5 的 `apply_costs` / `make_cost_hook` / `DEFAULT_PARAMS`，未复制费率常量；报告文本费率与 `CostParams` 同源，避免漂移。
- 未改动任何既有模块（`data/adjust/stage/engine/cost` 均未修改），仅新增 3 个文件。
- `matplotlib.use("Agg", force=True)` 在 pyplot 导入前调用，PNG 测试校验 magic bytes，无头环境可用。
- 自审发现并修正：人工检查样例报告时发现「初始资金」取自 `meta` 而非 result，遂在 `test_report_reflects_numbers_and_cost_state` 中显式传入 `initial_capital=100_500.0` 并断言 `初始资金：100,500.00 元`，防止 meta 与回测本金不一致时报告静默失真；修正后全量仍 124 passed。
- 清理 `report.py` 未使用的 `datetime` 导入；`-W error` 下无告警。

## 关注点（Concerns）

1. **信号来源**：stage 条件字段是声明式元数据，前序任务未实现表达式求值。CLI 要求外部 `--signals` CSV（`date,signal`）；若需「由 stage 自动生成信号」，需后续模块补齐，不影响本任务验收。
2. **尾盘首行**：CLI 按 `close_qfq.shift(1)` 派生 `prev_close_qfq`，首行 NaN；若首日即以尾盘买入，撮合层按既定规则显式报错（防涨跌停误判）。可改用 `--signal-depends-on-close` 配合 `次日开盘`，或上游提供 `prev_close_qfq`。
3. **akshare 未安装**：真实 qfq 链路未联网冒烟；CLI 测试用假 `fetch_qfq`。安装 akshare 后需做一次真实数据端到端验证。
4. **滑点口径**：沿用 Task 5 的独立可加成本，不改写成交价；若未来改为价格冲击，报告成本表与成交明细需同步调整。
5. **成本展示与扣减分离**：`cost_applied=False` 时报告仍展示按费率估算的成本明细但明确标注未扣减，避免把「估算成本」误读为「已计入终值」。

## 文件变更

- 新增 `bubble/report.py`
- 新增 `bubble/main.py`
- 新增 `tests/test_report.py`
- 新增本报告 `docs/superpowers/plans/briefs/task-6-report.md`

无 commit（非 git 仓库）。

---

# 最终审查修复波（Important × 2）

## 状态

两个 Important 全部修复；全量测试 **132 passed**（124 + 新增 8），`-W error` 下无告警。未生成 commit。上文「未改动任何既有模块」在修复波后已被本节变更取代（`data.py` 新增 helper）。成本默认费率未改动。

## 变更内容

### Finding 1 — 涨跌停板块档位未按 ST / 创业板 / 科创板生效

- `bubble/data.py`：无变更（板块推断放在 CLI，见下）。
- `bubble/main.py`
  - 新增 `_infer_board(code, name=None)`：`ST`（仅来自名称）> `科创板`（`sh68*` / `68*`）> `创业板`（`sz30*` / `30*`）> `main`；不从代码硬猜 ST。
  - 新增 `_resolve_board(raw, code, explicit)`：优先级 `命令行 --board` > 数据 `name` 列含 ST > 代码前缀推断，并返回来源说明。
  - 新增 CLI 参数 `--board {main,ST,创业板,科创板}` 与 `--limit-threshold`（校验 `0<x<1`）。
  - `run()` 对合并后的工作 DataFrame 写入 `board` 列，并把 `limit_threshold` 传入 `run_backtest`；二者同时存在时显式阈值优先（沿用 engine 既有 `_threshold_for_row` 优先级，未改 engine）。
  - `ReportMeta` 增加 `board / board_source / limit_threshold` 等字段并透传。
- `bubble/report.py`
  - 第 4 节不再笼统宣称三档生效，改为「本次有效阈值 XX.XX%（板块 X，来源：X）；其他档位（未生效）：…」；阈值来自 `LIMIT_THRESHOLDS[board]` 或显式覆盖值。
- 效果：ST +6% 开盘不再被当普通价买入（判涨停不成交）；创业板 +10% 不再被主板 9.7% 误挡。

### Finding 2 — 返回数据未覆盖 `--start/--end` 时静默缩短

- `bubble/data.py`：新增 `validate_coverage(df, start, end)` 与 `COVERAGE_TOLERANCE_DAYS = 7`。空数据/缺 `date`/区间倒置/首尾超出容差均显式 `ValueError`；7 自然日容差仅用于吸收周末与长假导致的请求边界与首个交易日错位。
- `bubble/main.py`：`run()` 在 `fetch_qfq` 之后立即调用 `validate_coverage`，失败时 CLI 返回 2 并打印明确错误；请求区间与实际覆盖一并写入 `ReportMeta`，报告第 2 节新增「请求区间」「数据实际覆盖」两行。

## 新增测试（8 项）

- `test_infer_board_from_code_prefix`
- `test_cli_reports_inferred_board_and_threshold`
- `test_cli_reports_explicit_board_and_threshold_override`
- `test_cli_board_threshold_changes_execution`（行为级：+6% 价格下 ST=0 笔成交、main=2 笔）
- `test_validate_coverage_accepts_weekend_start`
- `test_validate_coverage_rejects_shortfall`
- `test_cli_rejects_short_fetched_range`
- `test_report_states_requested_and_actual_coverage`

## TDD 证据

**RED（先加测试）**：`8 failed, 9 passed`，含 `ImportError: cannot import name '_infer_board'`、`ImportError: cannot import name 'validate_coverage'`、`TypeError: ReportMeta.__init__() got an unexpected keyword argument 'requested_start'`、`assert 0 == 2`（短区间未被拒绝）。

**GREEN（最小实现后）**：`17 passed in 2.68s`（`tests/test_report.py`）。

**全量（报告前）**：

```
$ python -m pytest -v -W error "C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests"
============================= 132 passed in 4.74s =============================
```

## 自审

- 未改 `engine.py` 的阈值优先级语义，仅通过既有 `board` 列 / `limit_threshold` 入口传导，风险面最小。
- 显式 `--limit-threshold` 时报告同时写明覆盖值与板块来源，避免"看似按板块实际被覆盖"。
- ST 只从名称或显式参数识别；`akshare.stock_zh_a_hist` 不返回 `name`，故真实链路下 ST 必须显式 `--board ST`，已在 help 文案与本节说明。
- 覆盖校验容差 7 天属权衡：过小会把周末/长假误判为缺区间，过大会漏掉短区间缺失；边界已固化在常量与两个单测中。
- 成本相关代码与费率零改动。

## 遗留关注点

1. `--board ST` 需人工确认标的 ST 状态（数据源无 `name` 列）；若后续接入带名称的数据源，可自动识别。
2. 覆盖容差为自然日 7 天，非交易日历精确判定；若需严格到"每个交易日都有数据"，需引入交易所日历。
