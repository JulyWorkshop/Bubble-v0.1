# Task 7: 短/中/长线归类与报告扩展（`bubble/classify.py` + `bubble/report.py`）

（来自计划：docs/superpowers/plans/2026-12-20-bubble-阶段1-闭环验证.md）


**Files:**
- Create: `bubble/classify.py`
- Modify: `bubble/report.py`（`ReportMeta` ≈ L44-64；`render_report` ≈ L222-281）
- Test: `tests/test_classify.py`（新）、`tests/test_report.py`（追加）

**Interfaces:**
- Produces（classify）：
  - `SHORT_MAX_DAYS = 5`、`MID_MAX_DAYS = 60`
  - `classify_stage(trades: Sequence[Mapping[str, Any]]) -> str` → `"短线" | "中线" | "长线" | "无交易"`
  - `summarize_stage(trades) -> dict` → `{"label": str, "median_holding_days": float | None, "closed_events": int, "thresholds": "短线≤5 / 中线≤60 / 长线>60"}`
- Produces（report 扩展，`ReportMeta` 末尾追加全部带默认值的可选字段，既有构造不受影响）：
  - `strategy_name: str | None = None`、`signal_spec: str | None = None`、`data_source: str | None = None`、`breadth_note: str | None = None`、`warmup_note: str | None = None`、`unevaluated_rules: tuple[str, ...] = ()`、`exit_rules_note: str | None = None`、`classification: str | None = None`、`classification_detail: str | None = None`

规则（classify）：
- FIFO 配对：若有任意 trade 含 `code`，按 `code` 分组各自配对；否则全局配对。买入入队 `[date, shares_remaining]`；卖出按 FIFO 消耗各 lot，每消耗一个 lot（无论是否部分）记录一次持仓交易日数 = `numpy.busday_count(buy_date.date(), sell_date.date())`；先买先卖。只有卖无买/未平仓买入不计。
- 中位数 `statistics.median(days)`；无完整平仓 → `"无交易"` 且 `median_holding_days=None`；`median <= 5` → 短线；`<= 60` → 中线；`> 60` → 长线。

规则（report）：
- 既有输出在全部新字段为默认值时**保持完全不变**（不出现新标题/新行）。
- 任意新字段非默认时：
  - `## 1. 摘要` 追加：`strategy_name` → `- 策略名称：...`；`classification` → `- 策略归类：...`；`classification_detail` → `- 归类依据：...`。
  - `## 2. 数据口径与可复现性` 追加：`data_source` → `- 数据来源：...`；`breadth_note` → `- 市场宽度表：...`；`warmup_note` → `- 预热：...`。
  - 当 `signal_spec`/`exit_rules_note`/`unevaluated_rules` 任一非默认时，在末尾追加 `## 8. 策略规则与未评估项`：`signal_spec` → `- 信号定义：...`；`exit_rules_note` → `- 盘中止盈止损口径：...`；`unevaluated_rules` → `- 未评估规则（因缺数据本版不参与计算）：` 后逐条编号 `  1. {原文}`。
- `export_backtest` 无需改动（沿用 `render_report`）。

- [ ] **Step 1: 写失败测试** — `tests/test_classify.py`：
  - `test_classify_boundaries`：`buy=2024-01-01`，`sell=2024-01-08`（5 个工作日）→ 短线；`01-09`（6）→ 中线；`03-25`（60）→ 中线；`03-26`（61）→ 长线。
  - `test_classify_no_trades_and_unclosed`：`[]`、只有买单 → `"无交易"`。
  - `test_fifo_pairing_and_median`：两笔完整交易（如 4 日与 10 日）→ 中位 7 → 中线；`summarize_stage` 字段齐全。
  - `test_portfolio_trades_grouped_by_code`：A/B 交错买卖，按 code 各自 FIFO 配对不串。
  追加 `tests/test_report.py`：
  - `test_report_optional_strategy_fields_rendered`：构造含全部新字段的 `ReportMeta`，断言报告含 `策略名称：`、`信号定义：`、`数据来源：`、`市场宽度表：`、`预热：`、`盘中止盈止损口径：`、`策略归类：`、`归类依据：`、`## 8. 策略规则与未评估项`，且每条 `unevaluated_rules` 原文出现。
  - `test_report_omits_optional_fields_by_default`：默认 `ReportMeta` 的报告不含 `## 8.`，不含 `策略名称：`（既有输出不变）。
- [ ] **Step 2: 运行测试确认失败** — `python -m pytest -v -W error tests/test_classify.py tests/test_report.py`，Expected: FAIL（模块不存在/新字段不存在）。
- [ ] **Step 3: 实现 `bubble/classify.py` 与 `bubble/report.py` 扩展** — 仅追加可选字段与条件渲染，不改既有字段语义与既有行文本。
- [ ] **Step 4: 运行测试确认通过** — 两文件测试 PASS；全量 `python -m pytest -q -W error tests/` 既有 331 原样通过。
- [ ] **Step 5: 记录版本**。
