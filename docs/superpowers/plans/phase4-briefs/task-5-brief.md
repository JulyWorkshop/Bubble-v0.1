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

## Task 5：全市场股票模拟器

**Files:** `bubble/stage4/simulator.py`；Test `tests/test_stage4_simulator.py`；Report `task-5-report.md`。前置 Tasks 1–4.

**Interfaces (exact):**
```python
@dataclass
class SimulationResult:
    summary: dict[str, Any]
    daily: pd.DataFrame
    trades: pd.DataFrame
    candidates: pd.DataFrame
    positions: pd.DataFrame

def run_stock_simulation(stage: StageSpec, *, start: str, end: str, initial_capital: float = 100_000.0, codes: Sequence[str] | None = None, data_dir: str | Path = STOCK_DATA_DIR, index_path: str | Path = DEFAULT_INDEX_PATH, breadth_path: str | Path = DEFAULT_BREADTH_PATH, strict_nonfinite: bool = False) -> SimulationResult
```
- Implements design §6 + §8.4: local market; required index/breadth inferred from stage expr `required_columns` (union open/buy/stop/price? price only entry/open/prev_close; market/breadth only entry/stop). Set require flags. Load market; evaluate entry/buy/stop conditions for each stock; `take_profit`/`close_condition` price expr evaluated per held position on each day (entry_price/holding_days arrays); `open_condition` + `buy_condition` at close; `patterns.detect_patterns` per stock (or compute scores for all dates) → final day's score; daily loop with cash/positions.
- Algorithm details §6.2: T+1; intraday close then TP (price expressions; up/down; gap fill); blocked → no fallthrough; then close stop-loss; no new entries if held; exclude candidates with one-lot cost > C; sort score desc/code_key; k search; equal target C/k; whole lots; fees; same-day sale proceeds; daily mark-to-market; delisting no new entries; volume==0 excluded by data layer; limit thresholds per row; no future; nonfinite counts.
- `summary` keys at minimum: `stage_id`, `stage_name`, `start_date`, `end_date`, `initial_capital`, `metrics`, `yearly`, `trade_stats`, `counts` (candidates_total, buys, sells, selected, skipped_unaffordable, skipped_not_selected, blocked, nonfinite_events), `data_summary`, `warnings`; `daily` columns `date, cash, market_value, equity, positions_count`; `trades` columns `date, code, side, price, shares, cost, reason, entry_price, holding_days, pattern_score, rank, target_amount`; `candidates` columns `date, code, score components, bonus_score, rank, selected, reason, target_amount`; `positions` end open positions (`code, shares, entry_date, entry_price, last_close, market_value, holding_days`).
- Errors: missing data/hard fail; `StageValidationError` not here; invalid start/end/capital; `strict_nonfinite`; raw NaN; no files. Data from synthetic tmp CSVs; tests hand-computed scenarios per design. Tests should use small synthetic data directory with stock CSVs and breadth/index files; no real 5368.
- Performance: design says real full market later; tests small.
- Could use `LocalMarket.load_stock` per stock; pattern scores computed per stock from full history (including pre-start warmup). 
- Tests: many scenarios as design; at least: same-day buy close; T+1; stop close; TP intraday gap; close_condition priority/blocked no fallthrough; equal weight & k; unaffordable top excluded; tie code order 6-digit; K-line score ranking (maybe synthetic patterns tricky; can craft); cash/whole lots/fees; existing held no add; sale proceeds same day; missing/suspension/last close; limit up/down/ST; nonfinite; no future data; determinism; end positions.

---
