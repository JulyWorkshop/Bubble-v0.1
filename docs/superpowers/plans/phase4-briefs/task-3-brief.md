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

## Task 3：Stage 4 本地数据层

**Files:** `bubble/stage4/local_data.py`；Test `tests/test_stage4_local_data.py`；Report `task-3-report.md`。

**Interfaces (exact):**
```python
STOCK_DATA_DIR: Path
DEFAULT_INDEX_PATH: Path      # data/cache/index/sh000001.csv
DEFAULT_BREADTH_PATH: Path    # data/derived/breadth.csv
ETF_CACHE_DIR: Path           # data/cache/etf_bs
@dataclass
class LocalMarket:
    data_dir: Path
    codes: tuple[str, ...]
    calendar: pd.DatetimeIndex
    index: pd.DataFrame | None     # columns date, market_close; or None
    breadth: pd.DataFrame | None   # columns date, up_count, limit_down_count; or None
    def load_stock(self, code: str) -> pd.DataFrame
def normalize_code(value: str) -> str
def build_qfq_frame(raw: pd.DataFrame, *, code: str) -> pd.DataFrame
def limit_thresholds(code: str, dates: Sequence[pd.Timestamp] | np.ndarray, names: Sequence[str]) -> np.ndarray
def load_local_market(*, start: str, end: str, data_dir: str|Path = STOCK_DATA_DIR, codes: Sequence[str]|None = None, index_path: str|Path = DEFAULT_INDEX_PATH, breadth_path: str|Path = DEFAULT_BREADTH_PATH, require_index: bool = False, require_breadth: bool = False) -> LocalMarket
def load_etf_frame(code: str, *, cache_dir: str|Path = ETF_CACHE_DIR) -> pd.DataFrame
```
- `LocalMarket.load_stock(code)` returns qfq DataFrame per stock: columns `date, open, high, low, close, prev_close, volume, amount, name, code, limit_threshold, delisting`; sorted unique date; rows with volume==0 kept? Design says zero volume=suspended; local has none. Could keep all rows with volume; simulator treats volume==0 as suspended; qfq computation on all rows; for simplicity zero-volume rows included; `indicators` skip? Hmm; local_data can exclude volume==0 rows from qfq? If a zero-volume row has close; design says not evaluated/indicator; simplest `build_qfq_frame` drops rows with volume<=0 for data layer? But mark-to-market last close maybe from raw row; no data; use last close; okay. Define: **`build_qfq_frame` drops `volume<=0` rows** (treated suspension; no indicator/bar); data has none. Tests. `load_stock` returns only traded bars; price >0 etc. 
- Raw validation: required columns exact names; GB18030 with utf-8-sig fallback? Local is GB18030; use fallback; duplicates/invalid dates/OHLC >0/volume ≥0/finite; empty file error; missing columns error; `prev_close` required for qfq; first row factor 1; later missing/≤0 prev_close → error? design says factors invalid -> error; let's define error for later nonpositive; first row can be NaN? Local has; use 1 if first. `factor` extreme? Not specified; maybe check finite >0.
- qfq: `factor[t] = prev_close_raw[t] / close_raw[t-1]`; cum backward; qfq; last anchored. `prev_close` qfq = prior qfq close (compute from qfq close). `limit_threshold` per design §8.4; ST per-row name; `delisting` bool name contains `退`; `amount` if missing? Local has; if missing could NaN; but data layer optional? Design says amount optional; local has; `load_stock` can include `amount`; if missing, use 0/NaN? expressions referencing amount should fail; simply column NaN; required for `expr` would raise; but `_prepare` raw; Hmm. We can require amount? Local has; design says optional; tests maybe. Let's set `amount` column exists, NaN if missing in raw; `expr` required column NaN after warmup → raw missing hard fail; okay. But local all have.
- `normalize_code`: normalize `sh600000`, `sh.600000`, `600000`; infer exchange; validate; preserve `bj`; lower. 
- `load_local_market`: determine codes (all `*.csv` sorted; or normalize provided); calendar = union of dates across stocks? Reading all CSVs for union expensive; can use breadth dates (and cross-check with stock union? design says cross-check). To cross-check all may require reading all; `load_local_market` can build union by reading date columns of all CSV; simple `usecols=['交易日期']`; 5368 reads; okay. Or use breadth & check first/last; but design says cross-check. Implement union and compare with breadth dates if loaded; if mismatch error. `start/end` inclusive -> filter calendar. Stock data coverage: codes may include stocks listed later; calendar union market dates; each stock can have missing days = suspension; ensure each stock's dates subset of calendar; no required coverage per stock. If `--codes` subset, calendar? If only subset, union of selected stocks may omit days where none trades; design says calendar = all-market union; even when codes subset, use market calendar? Probably use all-market calendar to evaluate; for tests subset small CSV; could use union of all files in data_dir or codes? For `--codes` debugging, using union of selected dates can hide; but okay. Design says calendar = local全市场并集; load_local_market with codes subset should still use all-market dates? That requires reading all dates; fine. We'll implement union of all files; tests with synthetic dir. 
- `require_index`: if true, load index, ensure dates cover calendar? Index data must cover every calendar date (or start/end dates?) For `market_close`, index rows must cover all market dates; if missing → hard fail; else `index` maybe loaded if file exists even if require false? For simulator to access market_close if stage references, it will set require_index=True. If require false, can set `index=None`; no need. But report data snapshot may want; optional. For ETF, no index. Let's specify: load index only if `require_index=True` (or file exists? simpler true only); same breadth. Simulator computes requirements from expressions. `index` columns date, market_close; align dates; `market_close` finite >0; exact coverage of calendar; missing/extra? extras ignored? We can require at least calendar covered; extra okay. `breadth` columns date, up_count, limit_down_count, total? Only needed up/limit; validate coverage of calendar? If formula references up_count, rows must cover all trading dates; yes. `require_breadth=True`. 
- `load_etf_frame`: read cache CSV `sh518880.csv`; validate columns/date/close; qfq already; return sorted with `date, open, high, low, close, volume, amount, prev_close`; enforce coverage? ETF function handles start/end. Maybe validate source? no.
- `limit_thresholds` as §8.4; tests for main ST → 0.05; non-ST main 0.097; ChiNext before/after 2020-08-24 0.097/0.20; STAR 0.20; BJ 0.30; name `退`? `delisting` separate; threshold board (for main delist 0.097, ChiNext date etc.; ST? if name includes ST and 退? design says退市整理不套 ST 5% → board threshold; implement priority `delisting` first).
- `build_qfq_frame` takes raw `pd.DataFrame` already mapped columns (`date/open/.../name`); maybe tests. Plan specify raw expected columns: date, open, high, low, close, prev_close, volume, amount, name; code parameter. Return per stock with qfq etc. Good.
- Tests synthetic temporary CSVs; real sample? offline; maybe no real data assertions. qfq anchor; ST/limit; coverage errors; normalize; ETF. No network.

---
