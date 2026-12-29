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

### Task 7: 黑天鹅规则验证 harness `bubble/risk_study.py`


**Files:**
- Create: `bubble/risk_study.py`, `tests/test_risk_study.py`
- References: design §9.7; research risk §3(c)（episode/误触发/漏触发、clear_only、分年）; research accounting §3(a) (cost, TWR not needed here)

**Interfaces:**
- Consumes: Task 1 `RiskConfig`, `compute_risk_frame`, `advance_risk_state`; Task 2 optionally `fetch_etf_qfq_baostock`; `fund_data`/`sources` only in CLI/prepare data; pure overlay function takes frames.
- Produces:
```python
STUDY_YEARS = (2015, 2016, 2018, 2022)
@dataclass
class RiskOverlayResult:
    daily: pd.DataFrame
    trades: list[dict]
    episodes: list[dict]
    metrics: dict[str, Any]   # full-period + per-year + counts
def run_risk_overlay(index, breadth, etf, config, *, start_date, end_date,
                     mode="reduce_clear", initial_capital=100000.0) -> RiskOverlayResult
def run_buy_hold(etf, *, start_date, end_date, initial_capital=100000.0) -> RiskOverlayResult
def compare_risk_study(index, breadth, etf, config, *, start_date, end_date, modes=("buy_hold","reduce_clear","clear_only")) -> dict
```
CLI `python -m bubble.risk_study --start 20150105 --end 20250331 [--risk-config ...] [--json-out ...] [--source auto|cache]` optionally fetches real data and prints/writes summary; T8 uses CLI or functions. 
- Behavior:
  - 510300 ETF is tradable exposure; normal=100% equity exposure, reduce=50%, clear=0%, insufficient (warmup) → 100%? Or begin state normal; use pre-2015 warmup. Need define: for study, risk state series via `advance_risk_state` starting normal; `insufficient` treated as normal exposure (no signal) with insufficient days counted; document. Or exclude from tests; T8 data starts 2014 so 2015 fully warmed. 
  - Signals at close t; orders/weights execute at next open; use open price, 100-share lots, costs `DEFAULT_PARAMS`; T+1/suspension/limit; when target exposure changes, buy/sell difference at next open, no future; whole lots, cash residual; can approximate target shares from equity at open. 510300 prices from ETF data; `prev_close`; volume/tradestatus. 
  - Metrics: full period and each year (2015/2016/2018/2022 plus all years? report); total return, annualized, max drawdown (both exposure and TWR maybe), volatility, number of triggers/reduce/clear days, entry episodes, fwd5/20/60 returns, whipsaw count, missed drawdown episodes, costs; keep JSON serializable. `episodes` on state entry; trigger reasons counts.
  - `clear_only` disables reduce; `buy_hold` always 100% exposure (initial D1 buy; no rebalancing).
  - If length insufficient/NaNs/missing dates → ValueError; tests synthetic with 70 rows and optionally manually constructed risk states? Since risk thresholds require 60-row warmup, synthetic 70+ rows. 
  - This is research harness; T8 real data fetch may fail; tests offline.
- Tests: state/trigger series for synthetic data; cost/timing/limit/suspension; 100%→50%→0%→100%; T+1; no future; metrics shapes/years; episodes/fwd returns; `compare` includes buy_hold/clear_only.
- [ ] Step 1 fail tests; Step 2 run fail; Step 3 implement; Step 4 targeted/full; Step 5 report.
