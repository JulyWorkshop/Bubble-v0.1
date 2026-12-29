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

### Task 3: 永久组合纯函数内核 `bubble/permanent.py`（前半）+ `config/permanent_portfolio.json`


**Files:**
- Create: `config/permanent_portfolio.json`, `bubble/permanent.py`, `tests/test_permanent.py`
- References: design §3.2–§3.3, §10.2–§10.3, §10.6, §11; research portfolio §0/§4; research accounting §3(a),(c)

**Interfaces:**
- Consumes: `bubble.cost.trade_cost/DEFAULT_PARAMS`, `bubble.engine.LIMIT_THRESHOLDS` (main only), pandas/numpy; no network/IO in step.
- Produces:
```python
PROJECT_ROOT, PERMANENT_ROOT
ETF_CODES = ("510880", "510300", "511010", "518880")
BROAD_CLASSES = ("stock", "bond", "gold", "cash")
EQUITY_COLUMNS = ("date","cash","stock_value","bond_value","gold_value","equity","stock_weight","bond_weight","gold_weight","cash_weight")
TRADE_COLUMNS = ("date","code","asset_class","side","price","shares","cost","reason")
ORDER_COLUMNS = ("order_date","exec_date","code","asset_class","side","shares","status","reason")
CASHFLOW_COLUMNS = ("date","kind","amount")
@dataclass(frozen=True)
class PermanentConfig:
    total_targets: Mapping[str, float]   # includes "active":0.05; sum 1.0
    core_share: float = 0.95
    band_low: float = 0.15
    band_high: float = 0.35
    max_wait_months: int = 12
    monthly_total: float = 5000.0
    cash_fallback_annual_yield: float = 0.015
    index_code: str = "sh000001"
    etf_codes: tuple[str, ...] = ETF_CODES
    initial_capital: float = 0.0
    # derived: core_targets (normalized by core_share), active_share=1-core_share, monthly_core=monthly_total*core_share
@dataclass
class PermanentState:
    cash: float = 0.0
    positions: dict[str, list[dict]] = field(default_factory=dict)   # code -> lots {buy_date,shares,cost}
    pending_orders: list[dict] = field(default_factory=list)        # intent(s); e.g. full_rebalance
    months_outside_band: int = 0
@dataclass(frozen=True)
class DayData:
    trade_date: pd.Timestamp
    bars: Mapping[str, Mapping[str, Any]]   # each code: open, high, low, close, prev_close, volume, tradestatus
    is_first_day: bool = False
    is_contribution_day: bool = False
    is_month_end: bool = False
    cash_yield_rate: float = 0.0   # fractional growth applied at start of day to prior cash
@dataclass
class StepOutput:
    state: PermanentState
    trades: list[dict]; orders: list[dict]; events: list[dict]; cashflows: list[dict]; equity_row: dict
def load_permanent_config(path: str | Path | None = None) -> PermanentConfig
def step_permanent_day(config: PermanentConfig, state: PermanentState, day: DayData) -> StepOutput
```
- Config JSON (`config/permanent_portfolio.json`): `total_targets` = `{"510880":0.125,"510300":0.075,"511010":0.25,"518880":0.25,"cash":0.25,"active":0.05}`, `core_share`:0.95, band 0.15/0.35, max_wait_months 12, monthly_total 5000, cash_fallback_annual_yield 0.015, index_code "sh000001", etc. Validate sum=1 (tolerance 1e-9), active=1-core_share, core_share>0, etf codes unique, weights positive, all keys. Derived core target for `cash` = 0.25/0.95 = 0.2631578947; ETF targets as above.
- Behavior (must align exactly with design §10.2/§10.3):
  - Start-of-day: accrue prior cash by `cash *= (1 + day.cash_yield_rate)`; invalid rate/negative cash values → ValueError.
  - Pending orders at open: validate order_date < today; only `full_rebalance` intent currently; execute full rebalance per §10.3 using open prices/equity, target shares, target cash floor, sells first (T+1 lot dates), buys by gap desc with cash floor; fill statuses; clear pending; record orders/trades. Blocked sell → expired; buys limited by actual cash/target cash; never assume sale proceeds. If pending invalid/not full_rebalance → ValueError.
  - First day/contribution day at open: `is_first_day` + config.initial_capital>0 → record cashflow kind `initial` (state cash should already include initial capital? **Decide and document**: `init`/backtest create state with `cash=initial_capital`; step records initial once only if `is_first_day` and initial_capital>0; do not add again); `is_contribution_day` → add `config.monthly_core`, cashflow kind `contribution`. Then on a day with either flag, invest cash above target: compute `equity_open`, `target_cash = core_targets["cash"]×equity_open`; if cash > target_cash, buy ETFs by target gap descending `floor()` lots with cash after costs ≥ target_cash; skip unaffordable; don't sell. Record trades/events. `monthly_total=0` allowed (fixed-capital run).
  - Close: mark-to-market with close prices; build `equity_row` with weights/equity; update `months_outside_band` only if `is_month_end`: if any broad class weight `< band_low` or `> band_high` → +1 else 0; if count≥max_wait_months → set pending full_rebalance intent for next day (one intent; if already one? shouldn't be). Events `month_end_check`, `boundary_breach`, `rebalance_triggered`.
  - All output dicts JSON-serializable native types; no NaN/inf in JSON.
- Cost: `trade_cost` DEFAULT_PARAMS for buys/sells; cash after buys must be >= target cash and >=0; no fractional shares; asset classes mapping.
- Tests (all offline, synthetic 65+ days): config load/derivation/reject bad sums; start day cash/interest; contribution + cash target floor (if cash≤target no buys); initial capital invest; boundary strictness (exactly 15/35 inside); months_outside increments/resets; trigger at 12th month-end → next open full rebalance computes target shares/open prices, sells first; blocked sell → no assumed cash / buys limited; T+1 lot sell restriction; suspension/limit up/down; costs/min fee; whole lots; no future rows (caller); cash yield accrual; output ordering/columns; zero-start; fixed-capital branch.

- [ ] **Step 1:** Write failing tests in `tests/test_permanent.py` (test helpers build synthetic bars/config). 
- [ ] **Step 2:** Run targeted → FAIL.
- [ ] **Step 3:** Implement config + dataclasses + step; document algorithm and research references in docstring; do not write ledger/CLI in this task (Task 4).
- [ ] **Step 4:** Targeted `-W error` PASS; full baseline still ≥902.
- [ ] **Step 5:** Write report: exported names, exact state/day shape, decisions taken (field ordering, date handling), test summary.
