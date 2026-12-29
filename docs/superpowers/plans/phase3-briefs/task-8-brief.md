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

### Task 8: 真实历史数据 + 风险验证/回测报告 + 运行手册


**Files:**
- Create/modify: `docs/stage3-validation-report.md`, `docs/stage3-runbook.md`; runtime caches under `data/cache/etf_bs/`, `data/cache/index/` (no real `data/portfolio` unless explicitly run); optional `docs/superpowers/plans/phase3-briefs/task-8-report.md`
- References: design §11, §13; research reports.

**Work:**
- Use project Python to fetch via `baostock` (retry; slow; no raw.githubusercontent) the four ETFs + sh000001 + 510300 over 2014-01-01..2025-03-31; use existing `data/derived/breadth.csv`; if network unavailable after reasonable retries, record blocked honestly and do not fabricate report numbers (still write runbook).
- Run `bubble.permanent` backtest (main 0+total 5000 split core 4750/active 250; fixed core 100k; 2015-01-05..2025-03-31) and `bubble.risk_study` overlay (default candidate config; buy_hold/clear_only; 2015/2016/2018/2022 + full) with actual outputs; if feasible run threshold grid (small) and report choices; else state candidate default not calibrated and no claim of validation. 
- Write `docs/stage3-validation-report.md`: data sources/snapshot dates/coverage, commands, results, TWR formulas, yearly & stress-year tables, episodes, costs, limitations, explicit "unverified/blocked" items; no invented numbers. Write `docs/stage3-runbook.md`: CLI commands for permanent/household/paper risk, setup, flags, first-run/backfill dependencies, readings, errors, WorkBuddy division, and note UI deferred.
- If code defects found, report to controller (do not silently change product code? Task 8 may be a validation agent; controller may route fixes).
- [ ] Steps: prefetch/probe data; run code; capture JSON; write report/runbook; validate docs and full tests maybe controller.

---
