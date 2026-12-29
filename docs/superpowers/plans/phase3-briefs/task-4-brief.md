# Bubble 阶段 3：风控 + 仓位管理 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpower-subagent-driven-development or superpower-executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在不破坏阶段 2（902 项测试）的前提下，为阶段 2 投机账本增加独立黑天鹅风控层（reduce/clear/恢复），并交付可每日运行的永久组合核心（95%）+ 独立主动仓现金桶/总览（5%，月供 95/5），用 2015–2025 真实数据做风险与组合验证。

**Architecture:** 新增纯函数 `bubble/risk.py`（指标 + 状态机）、`bubble/fund_data.py`（baostock ETF 数据 + 现金收益）、`bubble/permanent.py`（四类资产核心纯函数 + 账本 + CLI + 回测）、`bubble/household.py`（95/5 月供、主动现金桶、exe 总览）、`bubble/risk_study.py`（510300 风险 overlay 对照）；`bubble/paper.py` 仅做可选风险接入和部分卖出。永久组合核心读总口径配置（12.5/7.5/5/25/25/25），内部权重自动除以 95%；核心月供 4750、主动现金桶 250。

**Tech Stack:** Python 3.13.14（项目专用解释器 `C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe`）、pandas、numpy、pytest；无新增运行时依赖；JSON/CSV 账本 + argparse CLI。

**Spec:** `docs/superpowers/specs/2026-12-21-bubble-阶段3-风控与仓位管理-design.md`（已批准 2026-12-21；含 §十八 开发规定）

## Global Constraints

- 工作区 `C:\Users\July Workshop\Desktop\Target\Bubble V0.1`；**非 git 仓库，不 git init/commit/push**；只写工作区内；不删 `.workbuddy`、`stock data/`；不改工作区外资料。
- 用户开发规定：当前 CLI/纯函数/文件账本为主，**不设计最终 exe 界面**；GitHub 借鉴优先（见 `docs/superpowers/plans/phase3-briefs/github-research-*.md`），调研已确认无可直接落地的永久组合/风控/账本成品：采用自研薄层 + 借鉴公式/语义/测试模式，不新增依赖、不复制 GPL/无许可代码。
- 既有 **902** 项测试一条不改；受保护 6 模块（`data.py/adjust.py/stage.py/formula.py/cost.py/main.py`）不动；阶段 1 既有 556 断言不动；`sources.py` 既有 ETF 行为/断言不改（新 ETF 取数在 `fund_data.py`）。
- 已批准标的：**510880 12.5% / 510300 7.5% / 511010 25% / 518880 25% / 现金 25% / 主动仓 5%**；整体目标股票 25% / 债 25% / 金 25% / 现金 25%。核心内部执行权重自动派生为 13.1579%/7.8947%/26.3158%/26.3158%/26.3158%（宽类 21.0526/26.3158/26.3158/26.3158）。
- 永久组合核心占 95%，月供 **5000 = 核心 4750 + 主动仓现金桶 250**；核心月供只 4750；主动 250 进独立现金桶，**不自动注入旧 `paper` 账本**；家庭总览只读，不做跨账户自动交易。
- 永久组合：15%–35% 边界（严格 `<15%` / `>35%` 才越界）；每月检查；越界后最多等 12 个月，第 12 个连续越界月末仍越界→次一交易日开盘完整调回目标；被拒的再平衡只在下一个月末仍越界且计数≥12 时重试；卖单失败不假设回款、不预支买入；现金目标额 = 26.3158% × 当次开盘权益，是买入下限；整手 100 份、T+1、停牌/涨跌停不成交、成本 `DEFAULT_PARAMS`（含 ETF 卖出印花税，保守）、现金收益优先真实序列否则 1.5% fallback 并标注。
- 交易日历=上证指数 `sh000001` 交易日；四个 ETF 每个指数交易日必须有行（缺行硬失败）；有行但 volume<=0/NaN 或 `tradestatus=0` 为停牌。禁止未来函数：t 日收盘判定，t+1 开盘成交；贡献日按规则开盘投入。数据缺失/NaN 不静默当 0/False。
- 风控仅作用于阶段 2 投机账本（含 5% 主动仓），不作用于永久组合。风控旧账本默认关闭；新账本显式 `--risk-config config/risk_rules.json`；不向 `bubble.paper` argparse 增加新子命令、不破坏旧 state.json 键集/CSV 表头；只加可选字段。
- 新测试默认离线（fake/monkeypatch），不联网、不写真实 `data/portfolio/`、`data/paper/`、`data/derived/breadth_online.csv`；真实回测/抓数/报告放 Task 8。
- 所有 Python 命令用项目解释器：`& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error ...`（默认 PATH 的 python 3.14 没 pytest，禁止用）。全部中文文档 UTF-8。

## Review Focus

- **现金目标地板**：贡献日/完整再平衡的买单扣全部成本后现金余额必须 ≥ `target_cash = 26.3158% × equity_open`；现金≤目标时不得买 ETF；不得用未到账卖出款。测试覆盖贡献日、再平衡、整手成本边界、现金不足。
- **再平衡时序与失败**：月末收盘判定→次一交易日开盘按开盘价/权益计算目标股数→先卖后买→卖单停牌/跌停失败时对应买腿受限；仅下一个月末且计数≥12才重试；不能把未成交写成已成交。测试覆盖停牌/跌停/开盘跳空/整手取整。
- **TWR 与外部现金流**：开盘入金 `C_t` 必须出现在分母，不能用 `E_t/E_{t-1}-1` 或期末权益/累计投入；零资本日跳过；TWR 回撤与账户权益回撤分开。测试用“首日入金→次日入金后涨→第三日跌”向量。
- **风控局部卖出与重试**：reduce 进入时目标固定 `floor(shares×0.5/100)×100`（100→0、300→100、500→200，状态期间不重算）；只有实际生成风控卖单才置 latch；空仓触发不置；停牌/跌停/跌停拦截时不记卖；风险持续时次日再下新单；clear 不因只剩 reduce 触发而降级；`insufficient` 只禁买、不阻挡 owner_spec 退出/盘中止盈止损。测试覆盖全部状态转换与冲突优先级。
- **日历/覆盖**：缺 ETF 行 vs 停牌行区别；指数/ETF 缺失、重复、NaN 硬失败；建仓不偷用 t 之后的行；qfq 锚点漂移 >1e-6 硬失败；真实回测若网络/数据不可得，报告如实阻塞，不编造数字。

---

### Task 4: 永久组合账本 IO、CLI、回测 + TWR


**Files:**
- Modify: `bubble/permanent.py`（追加后半，不改 Task 3 接口/语义）
- Create: `tests/test_permanent_cli.py`, `tests/test_permanent_backtest.py`
- References: design §10.3–§10.5, §11.2; research accounting §3(a)（TWR 公式）, portfolio §4(d)

**Interfaces:**
- Consumes: Task 2 `fetch_etf_qfq_baostock`, `CashYield`/`load_cash_yield`, `bubble.sources.fetch_daily`（index only）, Task 3 `PermanentConfig`/`step_permanent_day`.
- Produces:
  - File constants (`PORTFOLIO_JSON`, etc.), `init_portfolio(portfolio_root, portfolio_id, *, start_date, config_path=None, initial_capital=0.0, today=None) -> dict` or returns `PermanentConfig` (document exact in report); ledger under `data/portfolio/permanent/<id>/`.
  - `run_portfolio(...)`, `status_portfolio(...)`, `ack_portfolio_error(...)` / CLI functions.
  - Backtest API (document exact signature in report; recommended):
    `run_permanent_backtest(config, etf_frames, *, start_date, end_date, initial_capital=0.0, monthly_total=None, cash_ytd_yields=None, index_frame=None) -> dict` (or an equivalent pure function returning JSON-serializable metrics/daily); must be usable by Task 8.
  - CLI `python -m bubble.permanent {init,run,status,backtest,ack-error}` with choices as design §10.5; no `overview` (household owns it).
- Behavior:
  - Init: validate id `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`, start_date required; store total config snapshot, seed/core initial capital; create `portfolio.json`, `state.json`, CSV headers, empty events; reject duplicate.
  - Run: load ledger; target date from CLI or latest index trading day; first run from `start_date` to target (first index trading day >= start_date; no 10-day cap); subsequent missed days ≤10; explicit date prior to start/last or beyond coverage → error; same date no-op bytes unchanged; fetch data via `fund_data` + index via `sources`; enforce index calendar, every ETF row exists, no missing/NaN; qfq anchors; use single source; read cash yield; compute contribution schedule (first index day of month; first run start date rules), month-end flags, cash_yield_rate from actual calendar days & cash yield; call `step_permanent_day`; atomic writes; add live `last_run_date/trading_days` to config/ledger; errors → return 2, append exactly one `error` event, don't advance; `ack-error`; status read-only; lock file. No network in tests; inject/monkeypatch data loader or `source="cache"` with temp cache.
  - Backtest: fetch/caches data; loop main branch (initial 0, total monthly 5000, core 4750, 2015-01-05..2025-03-31) + fixed-capital branch (initial 100,000, monthly 0); use same step; write JSON/Markdown or return dict; TWR: `r_t = E_t/(E_{t-1}+C_t)-1` with `C_t` = initial/contribution cashflow at open; skip zero-capital days; `TWR` chain, annualized with 365/index calendar days; report TWR max drawdown and equity drawdown separately; include yearly metrics and 2015/2016/2018/2022 stress years; report data source/cache snapshot, cash yield source, total contributions; do not claim 9% etc. Need include `510300` buy-and-hold benchmark? If index/etf data available, optional; design says optional; implement if easy.
  - `backtest` command supports `--json-out`, `--markdown-out` optional paths (or prints summary); exact CLI flags documented in report for Task 8.
  - Read cache/fetch data with baostock; no real data write in tests; T8 does real run.
  - Error handling/atomicity/consistency: mimic paper: write temp + os.replace; lock; startup consistency check (`equity.csv` last date == last_run_date and rows==trading_days); qfq anchors per ETF stored `portfolio.json` (maybe `qfq_anchors` dict). 
- Tests: CLI init/run/status/ack-error, file formats/headers/keys, no-op byte equality, first run gap, 10-day cap, error append/ack, missing rows/coverage, qfq drift guard, cash yield fallback/source, backtest TWR vectors (open-flow timing), main/fixed branches, no future data, JSON/Markdown output, full suite baseline ≥902.

- [ ] **Step 1:** Write failing CLI/backtest tests.
- [ ] **Step 2:** Run targeted → FAIL.
- [ ] **Step 3:** Implement ledger/CLI/backtest/TWR; cite research formula references (no copied GPL; if adapting small MIT code, add attribution/THIRD_PARTY_NOTICES).
- [ ] **Step 4:** Targeted `-W error` PASS; full baseline still green.
- [ ] **Step 5:** Report exported functions/signatures + real data loader usage for Task 8.
