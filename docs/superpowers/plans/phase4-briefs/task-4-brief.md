# Bubble 阶段 4 实施计划：构思自动化 + 全市场选股模拟 + ETF 买入持有 + 旧路径收盘成交迁移

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpower-subagent-driven-development (or superpower-executing-plans) to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. 工作区非 git：不 `git init`/commit/push；用 ledger 和任务报告记录版本与证据。

**Goal:** 交付机器优先的 Stage 4 主链路（机器 stage v2 → 安全表达式/指标 → 本地 5368 股前复权全市场模拟 → ETF 买入持有对比 → Skill），并把旧 Stage 1/2 全部改为收盘价成交（用户 2026-12-21 21:25 明确要求）。

**Architecture:** 新建隔离包 `bubble/stage4/`（schema、expr、local_data、metrics、etf、simulator、report、cli），不把全市场逻辑塞进旧单票引擎；旧 Stage 1/2 单独做收盘成交迁移，阶段 3 永久/家庭/风控研究不动。新增 `skills/bubble-stage-author/SKILL.md` 与示例 stage。先离线 TDD，再真实本地数据验收。

**Tech Stack:** Python 3.13.14（项目解释器 `C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe`）、pandas、numpy、既有 `bubble.cost`/`bubble.patterns`/`bubble.sources`/`bubble.signal`（只读复用）；**不新增依赖**。

**Spec:** `docs/superpowers/specs/2026-12-21-bubble-阶段4-构思自动化与全市场模拟-design.md`（已获用户设计批准，含 §12.3 旧路径迁移，2026-12-21 21:25）。

## Global Constraints

- 用户口径（设计 §2 / §4）：**买入=当日收盘价成交；止损=当日收盘价成交；平仓/止盈=当日 high/low/open 区间**（up: high>=price → max(open,price)；down: low<=price → min(open,price)）；不设次日开盘；T+1、停牌、涨停不买/跌停不卖、100 股整手、`DEFAULT_PARAMS` 成本。
- 股票：全市场本地 5368 只、2010-01-04~2025-03-31、初始 100,000；候选按 `(K线分 desc, 6位数字代码 asc, 交易所前缀 asc)`；先剔除一手总成本 > 可用现金的候选；从 k=N 向下找最大 k 使前 k 只每只一手成本 ≤ C/k；选中前 k 只等权 `C/k` 买整手、余钱留下；已有持仓不加仓/不调平；K 线分只用现有 `patterns.detect_patterns` 的 `bonus_score`，只作资金不足排序，不宣称有效。
- 新 stage v2 **机器优先**：`stages/generated/<stage_id>.stage.json`；顶层恰好 `schema_version, stage_id, name, [description], open_condition, buy_condition, stop_loss, close_condition, take_profit`；五条件全必填非空；无 timing 字段；无任意代码；具体语义按设计 §5–§7。
- 旧 Stage 1/2 **本轮必须一起迁移**：旧 timing 只留 `收盘`；旧 `尾盘绝技` `entry_timing="收盘"`；Stage 2 `paper` 无次日 pending、同日收盘成交；旧测试按新口径更新；**阶段 3 的 permanent.py/household.py/risk_study.py 及其已批准数字不改**。
- 数据：`stock data/` 只读（GB18030）；`data/derived/breadth.csv` 只读（旧固定阈值口径，不重算）；`data/cache/index/sh000001.csv` 需要 2010–2025 时可补取，**不自动回退 2014**；不写真实 `data/portfolio`/`data/paper`；测试全用 tmp_path、不联网。
- 所有文件只写 workspace 内；不删 `.workbuddy`/`stock data/`；不改旧测试断言（旧路径相关断言按用户批准的新口径更新除外）；不装包、不接 API、不接实盘、不做 UI/定时任务。
- 测试命令统一用项目解释器：`& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error ...`；警告当错误；最终全量必须绿。
- 每个实现者只写自己任务的文件 + `docs/superpowers/plans/phase4-briefs/task-<id>-report.md`；不写 plan/ledger/设计/别人文件；不派子代理；报告写证据、决策/疑点；不伪造数字。
- 所有报告/文档 UTF-8 中文；新代码类型/错误消息尽量中文明确，便于 agent 修正。

## Review Focus

- 最后一笔买入当日不可卖（T+1）；止损/平仓/止盈/买入的**同日顺序**；被停牌/跌停阻断的退出**不穿透**到低优先级规则。
- `stop_loss` 的 `entry_price`/`holding_days` 语义；`close_condition`/`take_profit` 的 price 表达式只用 `entry_price/open/prev_close`（无未来函数）；`high/low/open` 触发与高开/低开成交价。
- 资金不足：一手都买不起的贵票不能让整天不买；k 缩减与同分 code 排序；整手/费用/现金不为负/卖出回款同日可用。
- 数据：缺失行/`volume==0` 停牌、长期无行情、退市整理、ST 逐行名称、历史涨跌停制度、qfq 链式复权、预热使用 `--start` 前历史、原始数据 NaN 硬失败 vs 有效算术 NaN 计数。
- 旧路径迁移：`paper` 不得残留任何“次日开盘”成交/首日仅生成委托；`state.pending_order` 兼容；promotion/replay/risk 测试按新口径；Stage 3 测试保持。

---


---

## Task 4：共用指标 + ETF 买入持有

**Files:** `bubble/stage4/metrics.py`、`bubble/stage4/etf.py`；Tests `tests/test_stage4_metrics.py`、`tests/test_stage4_etf.py`；Report `task-4-report.md`。前置 Task 3。

**Interfaces (exact):**
```python
# metrics.py
def performance_metrics(daily: pd.DataFrame, initial_capital: float) -> dict[str, Any]
def yearly_performance(daily: pd.DataFrame, initial_capital: float) -> list[dict[str, Any]]
def round_trip_stats(trades: pd.DataFrame) -> dict[str, Any]
# etf.py
@dataclass(frozen=True)
class EtfResult:
    code: str
    summary: dict[str, Any]
    metrics: dict[str, Any]
    net_after_sell: dict[str, Any]
    daily: pd.DataFrame
    trades: pd.DataFrame
def run_etf_buy_hold(codes: Sequence[str], *, start: str, end: str, initial_capital: float = 100_000.0, cache_dir: str|Path = ETF_CACHE_DIR) -> list[EtfResult]
```
- `daily` has `date, equity` (plus optional cash/market_value); `performance_metrics`: `initial_capital, final_equity, total_return, annualized_return, max_drawdown, max_drawdown_peak_date, max_drawdown_trough_date, annualized_volatility, calmar, trading_days, calendar_days, start_date, end_date`; annualized `(1+total)^(365/calendar_days)-1`; max drawdown positive fraction? design says MDD; decide **positive magnitude**? Existing reports use "10.80%" positive; use float fraction positive; document. Could be max_drawdown 0.108; `calmar = annualized / mdd if mdd>0 else None`; volatility sample std of daily returns × sqrt(252); zero/one-day handling. `yearly_performance`: list per calendar year with `year, start_date, end_date, start_equity, end_equity, return, max_drawdown, trading_days`; first year start=initial; later year start = previous year end equity (the first row of year? Use previous year-end equity; for 2025 partial). `round_trip_stats`: trades DataFrame; returns `round_trips`, `win_rate`, `avg_profit`, `avg_return`; FIFO pair by code; one buy/sell; optional; tests.
- ETF: load each ETF via `load_etf_frame`; range filter `start<=date<=end`; coverage: must have rows at/near start and end? Design says period; if cache covers range; require min<=first calendar date? Since ETF cache starts 2014-01-02; default start 2014-01-02; if `--start` non-trading, actual first trading date within range. Require at least one row; require last date >= end? Or last date within range = latest? Design says interval; data coverage check: if request end > last date or start < first date, hard fail? For default, fine. We can require `first date >= start` and `last date <= end` and last date is the last trading day ≤ end? Without calendar, use fetched data; if end beyond last cache, reject. Define: ETF function loads rows in [start,end]; require nonempty, require first row date <= start? Actually if start non-trading; default start is trading; KISS: require `first_date >= start` and `last_date <= end`, and **last_date == max(available ≤ end)**; to detect missing head, require `start` <= first_date and first_date - start <=7? Hmm; design not detailed. Could simply require `rows` nonempty and `last_date <= end`; if requested start before first available, use first row? That silently shortens; better hard fail if `start < first_available` or `end > last_available`? Default start=2014-01-02 equals first; end=2025-03-31 equals last; okay. If user requests wider, fail. Use `start`/`end` as inclusive; require `start >= first_available` and `end <= last_available`, and use first row >= start, last row <= end; if `start` non-trading after first, okay; if `end` non-trading, last row before end. Require at least 2 rows. Tests. 
- ETF buy: at first row's close, buy max whole lots ≤ capital / (price*100) including buy costs? Need include commission; use `trade_cost`? Existing `bubble.cost.trade_cost(side, price, shares, params)`; inspect signature? Could implement with `_buy_cost`-like; use existing cost module; no new. Buy shares = floor(capital / (price*100)) then decrement until cost budget; simple loop or formula. Leftover cash. Buy fee; daily equity = cash + shares*close; at end, net_after_sell=equity - sell cost; `trades` DataFrame with buy (and maybe no sell; net computed); `summary`: code, name? code, start/end, first_date, last_date, initial_capital, final_equity, shares, buy_price, buy_date, buy_cost, leftover_cash, final_equity_after_sell, net_total_return, net_annualized_return maybe; metrics; net_after_sell dict with `final_equity`, `total_return`, `annualized_return`, `sell_cost`. 
- `metrics` uses daily equity incl. buy fee already; `initial_capital` = capital. Test hand-calculated.

---
