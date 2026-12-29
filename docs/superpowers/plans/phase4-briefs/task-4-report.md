# Task 4 报告：共用绩效指标 + ETF 买入持有回测

- **状态**：完成（实现 + 离线测试 + 真实缓存冒烟 + 报告）；TDD 先红后绿。
- **实现者**：impl-stage4-etf（子代理）
- **时间**：2026-12-21 21:41 ~ 21:52（Asia/Shanghai）
- **工作区**：`C:\Users\July Workshop\Desktop\Target\Bubble V0.1`（非 git；未 `git init`/commit/push）
- **依据**：设计 `docs/superpowers/specs/2026-12-21-bubble-阶段4-构思自动化与全市场模拟-design.md` §6.5、§8.4、§9、§16；`task-4-brief.md`；Controller 2026-12-21 口径裁定（见 §3；比 brief 初稿更完整，已按裁定实现并写进本报告）。
- **只写 owned 文件**：`bubble/stage4/metrics.py`、`bubble/stage4/etf.py`、`tests/test_stage4_metrics.py`、`tests/test_stage4_etf.py`、本报告。未改旧模块/别的任务文件/ledger/plan/真实数据/真实 `data/portfolio`/`data/paper`/`output`。

## 1. 交付物

| 文件 | 大小（字节） | 说明 |
|---|---:|---|
| `bubble/stage4/metrics.py` | ~26,000 | 共用绩效指标：`performance_metrics` / `yearly_performance` / `round_trip_stats`；纯函数、无 IO |
| `bubble/stage4/etf.py` | ~17,500 | ETF 单标的买入持有：`EtfResult`（frozen dataclass）/ `run_etf_buy_hold`；只读 ETF 缓存，复用 `bubble.cost`、`local_data.load_etf_frame`、本任务 metrics |
| `tests/test_stage4_metrics.py` | ~41,100 | 74 个用例（metrics / yearly / round-trip 手算、边界、校验、JSON 安全） |
| `tests/test_stage4_etf.py` | ~36,800 | 45 个用例（手算整手/费用/现金/逐日权益/净卖出/区间覆盖/错误） |
| `docs/superpowers/plans/phase4-briefs/task-4-report.md` | 本文件 | 接口/schema、公式、证据、决策与局限 |

依赖：仅既有 `bubble.cost`（`DEFAULT_PARAMS`、`trade_cost`）与 Task 3 `local_data`（`ETF_CACHE_DIR`、`load_etf_frame`、`normalize_code`）；未新增依赖、未联网、测试全部 `tmp_path` 合成 CSV。

## 2. 公共接口与稳定 schema

### 2.1 `bubble/stage4/metrics.py`

```python
def performance_metrics(daily: pd.DataFrame, initial_capital: float) -> dict[str, Any]
def yearly_performance(daily: pd.DataFrame, initial_capital: float) -> list[dict[str, Any]]
def round_trip_stats(trades: pd.DataFrame) -> dict[str, Any]
```

**输入校验（全部 `ValueError`，中文点名列/行/实际值）**：`daily` 必须是 `DataFrame`，非空，含 `date, equity`；`date` 可解析、无重复、严格升序（不自动排序）；`equity` 必须有限（允许 0/负值，见 §5）；`initial_capital` 为有限正数（拒绝 bool/字符串/NaN/Inf/<=0）。额外列（cash/market_value 等）忽略；不修改输入帧。

`performance_metrics` 返回 13 个键（恰好这些）：

| 键 | 类型 | 口径 |
|---|---|---|
| `initial_capital` | float | 校验后的初始资金 |
| `final_equity` | float | 最后一个 `equity` |
| `total_return` | float | `final_equity / initial_capital - 1` |
| `annualized_return` | float \| None | `(1+total_return) ** (365 / calendar_days) - 1`；`1+total_return <= 0` → `-1.0`；指数溢出 → `None` |
| `max_drawdown` | float | 正幅度分数（0.107963 = 10.7963%）；running peak **以 initial_capital 为起始基线** |
| `max_drawdown_peak_date` | str \| None | 峰为初始基线 → `None`；峰为实际某日（严格高于此前峰值）→ 该日 `YYYY-MM-DD`；零回撤 → `None` |
| `max_drawdown_trough_date` | str \| None | 首次达到最深回撤的实际日期；零回撤 → `None` |
| `annualized_volatility` | float \| None | 日收益样本标准差（ddof=1）× `sqrt(252)`；日收益含首日 `equity[0]/initial_capital - 1`；不足 2 个观察 → `None` |
| `calmar` | float \| None | `annualized_return / max_drawdown`（两者均有定义且 `max_drawdown > 0`）；否则 `None`（0 回撤不为 inf） |
| `trading_days` | int | `daily` 行数 |
| `calendar_days` | int | `(last_date - first_date).days + 1`（首尾自然日均计入；1 天序列 = 1） |
| `start_date` | str | 首行 `YYYY-MM-DD` |
| `end_date` | str | 末行 `YYYY-MM-DD` |

`yearly_performance`：按自然年升序，每年恰好 8 键：

| 键 | 口径 |
|---|---|
| `year` | int 自然年 |
| `start_date` / `end_date` | 该年首/末权益行日期 `YYYY-MM-DD` |
| `start_equity` | 首年 = `initial_capital`；之后 = 上一年末最后一行权益 |
| `end_equity` | 该年最后一行权益 |
| `return` | `end_equity / start_equity - 1`（不用首行权益作基数）；`start_equity <= 0` → `None` |
| `max_drawdown` | 正幅度；以 `start_equity` 为起始基线的年内回撤（路径 = `[start_equity] + 该年权益行`） |
| `trading_days` | 该年行数 |

`round_trip_stats`：返回 8 键（brief 要求至少含前 4 个）：

| 键 | 类型 | 口径 |
|---|---|---|
| `round_trips` | int | 完整往返匹配段数（见 §3.3） |
| `wins` / `losses` | int | 净盈亏 > 0 / < 0 的笔数（容差内视为保本，两者都不计） |
| `win_rate` | float \| None | `wins / round_trips`；0 笔 → `None` |
| `total_profit` | float | 全部往返净盈亏之和（元） |
| `avg_profit` | float | 平均每笔净盈亏（元）；0 笔 → `0.0` |
| `avg_return` | float | 平均每笔净收益率 = `pnl / (买入成交额 + 分摊买入费用)`；0 笔 → `0.0` |
| `profit_factor` | float \| None | 盈利总额 / 亏损总额绝对值；无亏损 → `None`（不输出 inf）；有亏损但无盈利 → `0.0`；0 笔 → `None` |

空 trades（无任何列或 0 行）→ `{round_trips:0, wins:0, losses:0, win_rate:None, total_profit:0.0, avg_profit:0.0, avg_return:0.0, profit_factor:None}`，不校验列、不报错。非空时必需 `code, side, price, shares`；`cost`、`date` 可选。只有买入（未平仓）忽略、不报错；同一 code 卖出超过可配对数量 → `ValueError`（点名行/code/可配对股数）。

### 2.2 `bubble/stage4/etf.py`

```python
BUY_REASON = "buy_and_hold"

@dataclass(frozen=True)
class EtfResult:
    code: str                       # 归一化代码，如 "sh510300"
    summary: dict[str, Any]         # schema 见下
    metrics: dict[str, Any]         # == performance_metrics(daily, initial_capital)
    net_after_sell: dict[str, Any]  # schema 见下
    daily: pd.DataFrame             # 列恰好 ["date", "cash", "market_value", "equity"]
    trades: pd.DataFrame            # 列恰好 ["date", "code", "side", "price", "shares", "cost", "reason"]；仅 1 行买入

def run_etf_buy_hold(
    codes: Sequence[str], *, start: str, end: str,
    initial_capital: float = 100_000.0,
    cache_dir: str | Path = ETF_CACHE_DIR,
) -> list[EtfResult]
```

`daily`：`date` 为 `datetime64[ns]`（区间内每个交易日一行）；`cash` 为买入后恒定余钱（>=0）；`market_value = shares * close`；`equity = cash + market_value`。  
`trades`：恰好 1 行买入：`date` = 买入日（`datetime64[ns]`）、`code`、`side="buy"`、`price` = 首日收盘价、`shares` = 整手股数、`cost` = 买入费用、`reason="buy_and_hold"`。**不写卖出成交行**（未真实卖出；净卖出在 `net_after_sell` 单独列示）。

**`summary` 稳定 schema（Task 6 消费；`net_after_sell` 与 `yearly` 为嵌套）**：

| 键 | 类型 | 说明 |
|---|---|---|
| `code` | str | 归一化代码 |
| `requested_start` / `requested_end` | str | 请求区间 ISO 日期（输入 `YYYYMMDD` 也归一化为 ISO） |
| `start_date` / `end_date` | str | 实际首/尾交易日（区间内首/尾缓存行） |
| `initial_capital` | float | 每只 ETF 独立起算的初始资金 |
| `buy_date` / `buy_price` | str / float | 区间首行日期与收盘价 |
| `shares` | int | 100 股整手；`shares % 100 == 0` |
| `buy_amount` | float | `buy_price * shares`（成交额） |
| `buy_cost` | float | 买入费用（`DEFAULT_PARAMS`，含佣金最低 5 元/过户费/滑点；无印花税） |
| `leftover_cash` | float | `initial_capital - buy_amount - buy_cost`，>=0 |
| `final_close` | float | 最后一行收盘价 |
| `final_equity` | float | **未扣卖出费用**的期末权益 = `metrics["final_equity"]` |
| `sell_cost` | float | 末日按 `final_close` 卖出全部份额的卖出费用（含印花税） |
| `final_equity_after_sell` | float | `final_equity - sell_cost` |
| `total_return` / `annualized_return` | float / float\|None | **未扣卖出费用** = `metrics` 对应值 |
| `net_total_return` / `net_annualized_return` | float / float\|None | 扣卖出费用 = `net_after_sell` 对应值 |
| `trading_days` / `calendar_days` | int | 与 `metrics` 一致（`calendar_days = (last-first).days + 1`） |
| `net_after_sell` | dict | 同 `result.net_after_sell`（浅拷贝，值相等） |
| `yearly` | list[dict] | `yearly_performance(daily, initial_capital)`（8 键/年，便于 report 落 `yearly.csv`） |

**`net_after_sell` 稳定 schema**：`sell_date`（末行 ISO）、`sell_price`（最后收盘价）、`sell_shares`（= shares）、`sell_amount`（`sell_price * shares`）、`sell_cost`、`final_equity`（**扣卖出费用后**的净期末权益）、`final_equity_after_sell`（同 `final_equity`，便于与 summary 命名对齐）、`total_return`（`final_equity / initial_capital - 1`）、`annualized_return`（同一 365 自然日公式；`calendar_days` 同 metrics；`1+net_total <= 0` → `-1.0`；溢出 → `None`）。

**命名提醒**：`summary["final_equity"]` 是**未扣卖出费用**的期末权益（= `metrics`）；`summary["net_after_sell"]["final_equity"]`（及 `result.net_after_sell["final_equity"]`）是**扣卖出费用后**的净权益；`summary["final_equity_after_sell"]` 与后者相等。Report/CLI 展示“期末权益”建议用 `metrics`/`summary["final_equity"]`，“若期末卖出净权益”用 `net_after_sell`/`summary["final_equity_after_sell"]`，两者不要混用。

**`run_etf_buy_hold` 行为**：
- `codes` 必须是序列（不能是单个字符串/bytes/None）；经 `normalize_code` 归一化并**保序去重**（`["159915","sh510300","510300","sz159915"]` → `["sz159915","sh510300"]`）；空 → `ValueError`；任一文件缺失/损坏 → `ValueError`（不返回部分结果）。
- `start` / `end` 接受 `YYYY-MM-DD`、`YYYYMMDD`、`date`/`datetime`/`Timestamp`；非法 → `ValueError`（点名 start/end）；`start > end` → `ValueError`。
- 缓存读取：`load_etf_frame(code, cache_dir=...)`；若数据层 `ValueError`，本层补上缓存文件路径后重抛：`ETF sh510300 缓存读取失败（...\sh510300.csv）：<数据层原因>`（含代码/路径/原因）。
- 不读取真实 `data/portfolio`/`data/paper`/`output`；不写任何文件。

## 3. 口径与公式（含 Controller 2026-12-21 裁定）

> Controller 裁定原文要点：`performance_metrics` 的 running peak **以 `initial_capital` 为起始基线**（期初虚拟点）；首日权益相对 initial 的回报计入日收益/年化波动（首日买入费用进入总收益、首日收益与 MDD）；峰为初始基线时 `max_drawdown_peak_date=None`、`max_drawdown_trough_date` 为实际谷日，峰为实际某日时返回该日；`yearly_performance` 每年 start_equity = 上年末权益（首年 initial），年度 MDD 同以 start_equity 为起始基线；年度 return = `end_equity/start_equity - 1`；`calendar_days = (last_date - first_date).days + 1`；波动率含首日相对 initial 的 return，ddof=1 × √252，不足 2 个收益 → None；MDD 为正小数；ETF 覆盖规则按本报告 §3.4。

### 3.1 全期指标
- **总收益/年化**：`total = final/initial - 1`；`calendar_days = (last - first).days + 1`；`annualized = growth ** (365/calendar_days) - 1`（`growth = 1+total`）。1 天序列 `calendar_days=1` → 年化按 `growth**365 - 1`（若总收益为 -1% → `0.99**365-1 ≈ -0.9747`；若总收益 0 → 0）。无“0 自然日”分支（非空 daily 至少 1 天）。
- **年化边界**：`growth <= 0`（亏损 100% 或负权益）→ `annualized_return = -1.0`（按 -100% 封顶，避免复数/NaN）；`growth ** exponent` 溢出（如单日 10 倍：`10**365`）→ `annualized_return = None`；两者都有限/JSON-safe。
- **最大回撤**：遍历 `(initial_capital, date=None)` 起始基线 + 每日权益：
  - `value > peak` 才更新 peak 与其实际日期（权益恰等于初始基线不算严格新高，峰仍记初始基线 → peak_date None）；
  - `dd = (peak - value) / peak`；严格 `>` 才替换最大回撤（**等深取首次**；峰取当时 running peak 的日期）；
  - 无回撤（mdd == 0）→ peak/trough 都 None；有回撤且峰为基线 → peak None、trough 为实际谷日；峰为实际日 → 两者为实际日期；
  - 负权益时 `dd > 1` 仍为有限正幅度（如初始 100000 → -5000：mdd=1.05）；非有限 dd 被跳过（极端数量级防御）。
- **波动率**：日收益 `r0 = equity[0]/initial - 1`，`r_t = equity[t]/equity[t-1] - 1`（`t>=1` 且前一日权益 > 0；前一日 <= 0 的不可定义收益记 NaN 并剔除，正常无杠杆回测不会出现）；样本标准差 `ddof=1` × `sqrt(252)`；有限观察 < 2（如 1 天序列）→ `None`；否则为有限 float（全平 → 0.0；2 天序列有 2 个收益 → 可算）。
- **Calmar**：`annualized_return / max_drawdown`，要求年化非 None、`max_drawdown > 0`、比值有限；否则 None。负年化 → 负 Calmar（保留符号）。
- **JSON 安全**：所有返回值为 Python 有限 float/int/str/None；无 NaN/Inf；测试对每个 dict 做 `json.dumps(..., allow_nan=False)` 与递归有限性断言。

### 3.2 年度表现
- 按日历年分组（升序）；首年 `start_equity = initial_capital`，之后 = 上一年末权益；`return = end_equity / start_equity - 1`（**不是**首行权益作基数）；`start_equity <= 0` → `return = None`（JSON null）。
- 年度 `max_drawdown`：路径 `[start_equity] + 该年权益行`，同 §3.1 的 running peak/等深取首次规则（年度只返回值，不返回峰/谷日期）。例：2024 起始 120000 → 首日 100000 → 年末 110000：return = -8.33%，年度 MDD = 16.67%（峰=start_equity 基线）；全期 MDD 也以 initial_capital 为基线（首日买入费用计入）。
- `start_equity <= 0` 时年度 MDD 无有效正基线：从年内首个正权益峰起算，无正峰 → 0.0（有限；见 §5 边界）。
- 部分年（如 2025 截至 03-31）原样输出，不年化；`trading_days` = 该年行数。

### 3.3 FIFO 往返交易
- 输入非空时必需 `code, side, price, shares`；`cost`（该笔费用元）与 `date` 可选。`side` 仅 `buy/sell`（大小写/前后空白宽容）；`price`/`shares` 有限正数；`cost` 有限非负（缺列视 0 → 毛盈亏）；`date` 存在时须可解析。非数值/NaN/Inf/bool → `ValueError` 点名行/列。
- 有 `date` 列时按 `date` **稳定升序**排序（同日期保持输入顺序；不修改输入帧）；无 `date` 列按输入顺序。**按 `code` 分别 FIFO**：buy 入队（价格、剩余股数、剩余费用）；sell 由该 code 队首买单依次消耗；卖出超过可配对数量 → `ValueError`（`trades 台账无效：第 N 行（日期）code ... 卖出 X 股，但此前未平仓买入仅 Y 股可配对（FIFO）`）。
- 每一段 `(买单 lot, 卖出)` 的匹配股数算 **1 笔完整往返**（与 `bubble.promotion` 的 FIFO 完整平仓口径一致）：一笔卖出穿多个 lot 或一个 lot 被多笔卖出分批 → 每段各 1 笔；期末未卖出的买单（含部分卖出后剩余）不计入、不报错。
- 费用分摊：买入费用按 `matched / lot剩余股数` 分摊；卖出费用按 `matched / 该笔卖出股数` 分摊。单笔净盈亏 `pnl = (卖价-买价)*matched - 分摊买入费 - 分摊卖出费`；`return = pnl / (买价*matched + 分摊买入费)`（含买入费用的成本基数）。`cost` 缺省时退化为毛盈亏 `(卖价-买价)*matched / (买价*matched)`。
- 胜/负：`pnl > tol` 为 win，`pnl < -tol` 为 loss；`tol = 1e-9 × max(1, 买入成交额, 卖出成交额)`，容差内 `pnl` 归零（保本，既非 win 也非 loss；防浮点噪声）。`profit_factor`: 有亏损 → `盈利总额/亏损总额绝对值`；无亏损 → None；仅亏损 → 0.0。
- 0 笔完整往返（空/仅未平仓）→ 零统计（`win_rate=None`, `avg_profit=0.0`, `avg_return=0.0`, `profit_factor=None`），不崩溃。

### 3.4 ETF 买入持有
- **覆盖**：读取完整缓存（`load_etf_frame`），要求 `start >= 缓存首日` 且 `end <= 缓存末日`，否则 `ValueError`（`请求区间 ... 超出缓存覆盖 ...：请求 start ... 早于缓存首日 ...（不静默缩短区间；cache_dir=...）` / `晚于缓存末日`）。在覆盖前提下取 `start <= date <= end` 的缓存行：非交易日 start/end 自然落到区间内首/尾交易日；**不检测缓存内部缺口/长假日历**（无交易日历，见 §5）。
- 区间内 0 行 → `ValueError`（`没有交易日（0 个交易日…不静默延长区间）`）；仅 1 行 → `ValueError`（`仅 1 个交易日；买入持有至少需要 2 个交易日（不静默延长区间…）`）。`start == end`（交易日）即 1 行 → 同样报错。`start > end` → `ValueError`。
- **整手买入（含费用预算）**：`lots = floor(capital / (price*100))` 起步；按 `price*shares + buy_cost <= capital` 逐手递减（`tolerance = 1e-9*max(1, capital)` 仅吸收浮点误差；买入后现金若在 `[-tol, 0)` 归零并保证 >=0）；若浮点除法少算 1 手且含费用真实可负担，则补回（不会买超预算）。`buy_cost = trade_cost({"side":"buy","price":price,"shares":shares}, DEFAULT_PARAMS)["total"]`（佣金 `max(成交额*3‰, 5)` + 过户费 0.01‰ + 滑点 0.1%；无印花税）。**不调低费率**。
- 一手都买不起（含 1000 元买 10 元 ETF：成交额 1000 但含费 1006.01 > 1000）→ `ValueError`：`ETF sh510300：可用资金 1000.00 元不足以买入 1 手（100 股 × 首日收盘价 10 元 + 买入费用 6.01 元 = 1006.01 元；不融资、不买零股）`。
- **持有/盯市**：不中途加减仓；`cash` 恒定 = `capital - buy_amount - buy_cost`；`market_value = shares * close`；`equity = cash + market_value`；`daily` 每行对应区间内一个缓存交易日。
- **`metrics`**：`performance_metrics(daily, initial_capital)`：买入费用已扣；不计尚未发生的卖出费用；回撤/波动/首日收益均按 §3.1（首日买入费用跌进入 MDD 与波动率）。
- **`net_after_sell`**：`sell_cost = trade_cost({"side":"sell","price":final_close,"shares":shares}, DEFAULT_PARAMS)["total"]`（含卖出印花税 0.5‰ + 佣金 + 过户费 + 滑点）；`final_equity = 最后一日 equity - sell_cost`；`net_total = final_equity / capital - 1`；`net_annualized` 用同一 `_annualize_return(net_total, calendar_days)`（`calendar_days` 同 metrics = diff+1）。
- **不经过 stage/表达式/全市场引擎**；不做择时/信号；T+1/涨跌停/停牌不适用于 ETF 简化的“首日收盘买、末日收盘卖”假设（见 §5）。

## 4. 测试证据（TDD）

### 4.1 RED（实现前）
- `pytest -q -W error tests/test_stage4_metrics.py` → 收集阶段 `ModuleNotFoundError: No module named 'bubble.stage4.metrics'`（确认测试先于实现）。
- `pytest -q -W error tests/test_stage4_etf.py` → 收集阶段 `ModuleNotFoundError: No module named 'bubble.stage4.etf'`。

### 4.2 GREEN（最终）
```powershell
& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error tests/test_stage4_metrics.py tests/test_stage4_etf.py
# 119 passed in 1.01s  （74 metrics + 45 etf）
```
- 与 Task 1/3 的 Stage4 测试一起：`tests/test_stage4_metrics.py tests/test_stage4_etf.py tests/test_stage4_local_data.py tests/test_stage4_expr.py` → **561 passed in 2.65s**。
- 全量快照（21:52 左右，并发任务写盘中）：`pytest -q -W error tests --ignore=tests/test_stage4_schema.py` → **2282 passed, 98 failed in 45.02s**；失败文件分组：`test_risk_paper.py` 42、`test_paper_cli.py` 31、`test_paper_core.py` 19、`test_household.py` 3、`test_paper_replay.py` 3；**无任何 `test_stage4_metrics.py` / `test_stage4_etf.py` 失败**。这些旧 paper/risk/household 失败属于 Task B（旧 paper 收盘成交迁移）进行中的预期中间态（ledger 已注明“旧 paper tests 在 A 后 B 前会失败”），与 Task 4 文件不相交。另：`tests/test_stage4_schema.py` 在快照时收集失败（`bubble.stage4.schema` 尚未写出，Task 2 进行中），与本任务无关。**最终全量绿以所有任务完成后的复跑为准**；本任务未改旧测试/旧模块。

### 4.3 测试覆盖（`tests/test_stage4_metrics.py`，74 例）
- `performance_metrics` 手算：total/annualized（365/7 天，非整年）、MDD 峰/谷/等深取首次/创新高后更深回撤、正幅度、calmar、波动率（含首日 0 收益的 4 观察 ddof=1）、ISO 字符串日期与额外列、不修改输入。
- 初始基线：首日低于 initial、首日等于 initial（峰日期 None）、首日即实际新高、后续实际新高；买入费用跌入 MDD；平曲线（MDD 0、vol 0、calmar None）；单边上行（MDD 0、calmar None）。
- 边界：1 天（calendar_days=1、年化按 365 次方、vol None、有/无 MDD）；2 天（vol 含首日 + 次日共 2 观察）；负收益（负 calmar、MDD 正、波动）；`total=-1` 年化 -1、calmar -1；负权益（total -1.05、年化 -1、MDD 1.05、有限）；全 0 权益（MDD 1.0、不可定义收益剔除、vol None）；单日 10 倍溢出 → annualized None、JSON-safe。
- 输入校验：None/list/空帧/缺列/坏日期/重复/降序/NaN/Inf/非数值 equity/None 日期；capital 0/负/NaN/±Inf/bool/字符串。
- `yearly_performance`：跨 2023/2024/2025 边界手算（首年 initial、之后上年末、部分年、年度 MDD 含 start_equity 基线）；起始基线回撤（120000→100000→110000：return -8.33%、MDD 16.67%）；`start_equity<=0` → return None、MDD 有限；不修改输入/额外列；坏输入与坏 capital 校验。
- `round_trip_stats`：空帧（无列/有列）、仅未平仓；一盈一亏 + 未平仓忽略；费用净额（买 5 卖 7 → pnl 188、return 188/1005、profit_factor None）；保本（零盈亏不盈不亏、win_rate 0.0）；多 lot + 部分卖出（2 段费用分摊手算 490/145）；FIFO 顺序区分（LIFO 会得不同 return）；按 code 独立配对（profit_factor 2.0）；乱序日期稳定排序 + 同日保序 + 不改输入；最小列（无 date/cost）；仅亏损（profit_factor 0.0）；超卖/裸卖/跨 code 卖 → ValueError；非法列/值/行校验。
- 所有输出做递归有限性 + `json.dumps(allow_nan=False)` 断言。

### 4.4 测试覆盖（`tests/test_stage4_etf.py`，45 例）
- **手算主场景**（2024-01-02 / 06-03 / 09-02 / 12-31；收盘 10/11/9/12；100,000）：
  - 100 手(10000 股) 需 100000+401 > 100000 → 只能 99 手 = 9900 股；买入费 396.99；余钱 603.01；逐日 `cash/market_value/equity` 精确（99603.01 / 109503.01 / 89703.01 / 119403.01）；
  - `trades` 恰好 1 行买入、字段/`reason="buy_and_hold"`/无卖出行；不加仓；
  - `metrics == performance_metrics(daily, capital)`；final 119403.01；total=0.1940301；calendar_days=365（恰 365 天 → 年化=总收益）；MDD=19800/109503.01=0.180817…，峰 2024-06-03、谷 2024-09-02；波动含首日相对 initial；calmar；
  - 净卖出 9900@12：卖费 535.788（佣金 356.4 + 印花 59.4 + 过户 1.188 + 滑点 118.8）；净期末 118867.222；净总收益 0.18867222；年化=净总收益（365 天）；sell_date/price/shares/amount；`metrics` 不含卖费、净口径扣卖费；
  - `summary` 全字段与 metrics/net 对齐；`yearly` 1 行；JSON-safe；frozen dataclass（赋值抛 `FrozenInstanceError`）；重复运行结果一致且 daily 不共享。
- 整手/费用边界：10,500 元买 10 元 → 买满 1000 股（40.1 费用、余 459.9）；10,000 元 → 退到 900 股（36.09 费用、余 963.91）；2 元 ETF 100,000 元 → 498 手（49800 股，买费 399.396，余 0.604，现金 >= 0）；一手都买不起（1000 元/10 元、9999 元/100 元、0.5 元）→ `ValueError` 含 code/资金/100 股/一手价。
- 平盘仅费用：两日 10/10 → 总收益 -0.0039699、MDD=396.99/100000（峰 None、谷首日）、calmar、波动含首日；卖费 446.49、净期末 99156.52、净总收益 -0.0084348。
- 下跌 10/8/9：负收益、年化负、MDD=2019699/1e5=0.2019699（峰为初始基线 None、谷 2024-01-03）、负 calmar、波动、卖费 401.841、净亏更大。
- 区间：请求 01-04~01-08 只用区间内 3 行（买价 12 不是 10；8300 股/399.396/余 0.604；不得混入区间外）；周六 start 01-06 → 有效首日 01-08、周内 2 行、7100 股/398.594/余 201.406、2 个日收益波动、MDD=398.594/100000、卖费 480.315。
- 覆盖错误：start 01-01 早于缓存首日 → `ValueError`（含 code/两日期/不静默缩短）；end 01-10 晚于缓存末 → 同上；周六~周日 0 行 → `没有交易日`/`0 个交易日`；1 行（同日或周五~周日）→ `仅 1 个交易日`/`至少需要 2`/`不静默延长`；start>end → `不能晚于`。
- codes：归一化+去重+保序（159915/510300 混合写法）；空/None/字符串/bytes/int → `ValueError`；缺文件 → `ValueError` 含 code/`sh518880.csv`/不存在；非法 capital（0/负/NaN/Inf/bool/字符串）；非法 start/end（格式/None）。
- 缓存：最小 `date,close` 列 + GB18030 中文备注列可用；缺 close/date、仅表头、日期逆序、重复、close 非正/非数值 → 数据层 `ValueError` 经 ETF 层补路径（含 `sh510300`、`510300.csv`）。

### 4.5 真实缓存冒烟（只读；未写 workspace/真实账本）
命令（等价临时脚本，系统 temp，运行后删除）：`run_etf_buy_hold(["518880","511010","510300","510880"], start="20140102", end="20250331")`，默认 `initial_capital=100000`、默认 `ETF_CACHE_DIR`。耗时约 **0.16 s**；4 只各 2733 行（2014-01-02 ~ 2025-03-31）；`calendar_days=4107`（diff 4106 + 1）；全部 `trades` 仅 1 行买入、`cash>=0`、`metrics == performance_metrics(daily, 100000)`、summary/metrics/net 严格 JSON 序列化通过。

| code | 首日收盘（买入价） | 股数 | 买入费 | 余钱 | 期末权益（未扣卖费） | 总收益 | 年化 | MDD | MDD 峰 / 谷 | 年化波动 | Calmar | 卖出费 | 净期末权益 | 净总收益 | 净年化 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|
| sh518880 | 2.403000 | 41,400 | 398.9316 | 116.8684 | 290,413.6684 | 1.904137 | 0.099384 | 0.204528 | 2020-08-07 / 2021-03-05 | 0.127945 | 0.485921 | 1,309.2386 | 289,104.4298 | 1.891044 | 0.098943 |
| sh511010 | 92.481554 | 1,000 | 370.8510 | 7,147.5945 | 143,301.6949 | 0.433017 | 0.032491 | 0.046512 | 2020-04-30 / 2020-09-07 | 0.023425 | 0.698566 | 614.0550 | 142,687.6399 | 0.426876 | 0.032097 |
| sh510300 | 1.894836 | 52,500 | 398.9103 | 122.2148 | 199,490.1803 | 0.994902 | 0.063298 | 0.454291 | 2015-06-08 / 2016-01-28 | 0.229460 | 0.139333 | 899.1495 | 198,591.0307 | 0.985910 | 0.062871 |
| sh510880 | 1.034037 | 96,300 | 399.3067 | 22.9716 | 282,798.4917 | 1.827985 | 0.096791 | 0.465579 | 2015-06-12 / 2016-01-28 | 0.208370 | 0.207894 | 1,275.3176 | 281,523.1741 | 1.815232 | 0.096351 |

（以上为一次运行的实际输出四舍五入到 6 位；非测试断言、不写入 artifacts。样本内、前复权缓存、含 `DEFAULT_PARAMS` 成本；不是投资建议。）

`sh510300` 年度示例（真实输出）：2024 年 start 171,549.6403 → end 201,391.7824、return 0.173956、MDD 0.124365、242 日；2025 部分年 start 201,391.7824 → end 199,490.1803、return -0.009442、MDD 0.053175、57 日（年度 MDD 以上年末为起始基线）。

## 5. 决策、边界与局限

1. **MDD 基线口径（Controller 裁定，非 brief 初稿）**：running peak 以 `initial_capital`（年度为 `start_equity`）为起始基线；首日买入费用进入 MDD/首日收益/波动率。峰就是初始基线时 `max_drawdown_peak_date=None`、谷日为实际日；权益恰等于初始基线不算严格新高（峰仍记基线）；峰为实际新高日时返回该日；等深取首次；零回撤峰谷均 None、calmar None。代价：1 天 ETF 买入且权益低于 initial 时也会有非零 MDD（峰日 None、谷日为当天）；无回撤曲线（如首日 >= initial 且之后单边上行）MDD 仍为 0。
2. **波动率**：含首日 `equity[0]/initial_capital - 1`（故 n 行 → 最多 n 个收益观察）；不足 2 个 → None（1 天序列）；2 天序列已有 2 个观察 → 可算。前一日权益 <= 0 的收益不可定义，剔除（全 0 曲线：首日 -1.0 一个观察 → None）。`ddof=1`、`sqrt(252)`。
3. **年化边界**：`1+total <= 0` → `-1.0`（含负权益 total < -1 也封顶 -1）；溢出 → None；`calendar_days = diff+1`，故 1 天/短区间年化会被大幅放大（数学口径，非年化误导，报告展示时需注明）。`yearly` 不做年化。
4. **负权益/零权益**：正常无杠杆回测不应出现负权益；指标函数仍稳健处理并输出有限 JSON 值（MDD >1 可发生；全 0 时 MDD=1.0）。若要硬拒绝负权益，可在 simulator/上层校验；本任务未拒绝（brief 要求 handle negative）。
5. **年度 MDD 不含上年末→首日跳空之外的其它隐藏点**：实际实现是**包含**起点 `start_equity` 的（路径首点为 start_equity）；年度 return 与 MDD 同基数。`start_equity <= 0`（前一年归零/负）时 return=None，MDD 从年内首个正峰起算（无正峰 0.0）——正常策略极罕见。
6. **`round_trip_stats` 的 avg_profit/avg_return 为净口径**（有 `cost` 列时扣买卖两侧分摊费用；无 cost 退化为毛）。`avg_return` 分母含买入费用（买入成本基数）。若后续 report 需要“毛盈亏”或“(卖价/买价-1) 毛收益率”，可由 trades 侧另算或告知我加键；当前 `total_profit/avg_profit/avg_return/win_rate/profit_factor` 均为净口径并已文档化。
7. **往返笔数口径**：每个 `(买单 lot, 卖出)` 匹配段计 1 笔（promotion 先例）；部分卖出/穿多 lot 会拆成多笔（非一次卖出=一笔）。全市场模拟器“一股一仓、一次买卖整仓”下即 1 买 1 卖=1 笔；若出现拆单会按段数计。未平仓不计入、不报错；超卖/裸卖/跨 code 卖报错（无效台账）。卖出费用为 0 也要求 shares>0。
8. **`daily` 必须严格升序**（不自动排序）：与 local_data/risk_study 风格一致；`round_trip_stats` 有 date 时则稳定排序。空 `daily` → `ValueError`；空 `trades` → 零统计（brief 明确要求 no crash）。`yearly_performance` 空 daily 同 `performance_metrics` 报 `ValueError`。
9. **ETF 覆盖检测能力**：没有交易日历，只能校验 `start >= 缓存首日`、`end <= 缓存末日`、区间行数 >=2。因此：
   - 缓存**内部**缺口/长假日历无法识别（若请求区间恰好落在缓存内部缺口且 >=2 行则接受；0/1 行则报错）；
   - `start` 早于缓存首日即使是非交易日（如 2014-01-01）也拒绝（按“请求越出缓存覆盖”硬失败，不静默改到 2014-01-02）；`end` 晚于缓存末日同理；
   - `end` 为非交易日但在缓存末日内（如 2025-03-30 周日）会自然取到 03-28 周五，`requested_end` 与 `end_date` 分别记录；`start` 为非交易日同理取之后首个缓存行。
10. **ETF 净卖出为假设口径**：末日收盘价卖出、扣 `DEFAULT_PARAMS` 卖出费用（含印花税），未考虑 ETF 免印花税/实际交易规则差异（本模型按 `bubble.cost` 统一保守成本，未调低）；`trades` 不写卖出成交行，也不计算卖出后的逐日净值；`net_after_sell` 只给期末一次性结果。`metrics`/MDD/波动为未扣卖出费用的持有期口径（设计 §9 要求），净口径单独列示。
11. **ETF 无 T+1/涨跌停/停牌/成交量/折溢价建模**：仅按缓存收盘价首日买、末日（假设）卖；缓存已前复权、无分红再投资/管理费/跟踪误差/税费差异；样本内；4 只缓存为 2014-01-02~2025-03-31（2733 行）。不做“哪只更好”的结论。
12. **整手预算的浮点容差**：`1e-9*max(1, capital)` 仅用于吸收浮点误差；预算判定等价于含费用 `<= capital`；若极端情况下现金在 `[-tol, 0)` 归零并保证现金非负；不会买超预算，也不会因浮点除法少买一手（向上补手检查）。股数恒为 100 的整数倍；`_choose_buy` 对负/非有限价格也报错（数据层已保证 close>0）。
13. **`summary` 双 final_equity 命名**：`summary["final_equity"]` = 未扣卖费（= metrics）；`summary["final_equity_after_sell"]` = `net_after_sell["final_equity"]` = 扣卖费后。Task 6/CLI 展示时务必按上述区分（已发 lead schema）。`summary` 内 `net_after_sell` 为浅拷贝、`yearly` 为列表；`EtfResult` 本身 frozen，但嵌套 dict 可变（dataclass frozen 限制不到内部容器）。
14. **缓存错误包装**：数据层行级错误只带 ETF code（Task 3 行为），本层统一 `ETF <code> 缓存读取失败（<path>）：<原因>`；文件级错误会同时出现两段“ETF <code>（path）”，信息重复但不影响定位/匹配。未改 `local_data.py`。
15. **未做**：未改 `bubble/cost.py`/`engine.py`/旧模块/旧测试；未加 CLI/报告（Task 6）；未跑真实全市场模拟（Task 5/8）；未写真实 `output/stage4`、`data/portfolio`、`data/paper`；未安装依赖/联网。

## 6. 集成注意（给 Task 5 / Task 6 / 验证）

- **Task 5**：`summary["metrics"] = performance_metrics(daily, initial_capital)`、`summary["yearly"] = yearly_performance(daily, initial_capital)`、`summary["trade_stats"] = round_trip_stats(trades)` 直接可用；`trades` 需含 `code, side, price, shares, cost`（`date` 建议有）；`round_trip_stats` 不要求 `reason/entry_price` 等额外列。全市场 trades 的 `cost` 应为**该笔费用金额**（非费率）。
- **Task 6**：ETF 部分按 §2.2 schema 消费；`write_etf_outputs(results, out_dir, start, end, initial_capital)` 可直接用 `result.code/summary/metrics/net_after_sell/daily/trades`；`yearly` 在 `summary["yearly"]`；对比表的“期末权益”用 `metrics["final_equity"]`/`summary["final_equity"]`，“若期末卖出净权益”用 `net_after_sell["final_equity"]`/`summary["final_equity_after_sell"]`。所有日期已是 ISO 字符串（`daily`/`trades` 的 `date` 列是 datetime64，落 CSV 自然 ISO）。
- **JSON**：`summary`/`metrics`/`net_after_sell` 全部可 `json.dumps(..., allow_nan=False)`；`daily`/`trades` 含 Timestamp，需由 report 转 ISO（CSV 直接写）。
- **复跑建议**：等 Task 2/5/6/B 完成后重跑全量；本报告 §4.2 的全量快照失败均为当时其它任务中间态（无本任务测试失败）。

## 7. 复现命令

```powershell
# Task 4 定向（最终绿）
& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error tests/test_stage4_metrics.py tests/test_stage4_etf.py
# 与 Task 1/3 Stage4 测试合并（当时 561 passed in 2.65s）
& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error tests/test_stage4_metrics.py tests/test_stage4_etf.py tests/test_stage4_local_data.py tests/test_stage4_expr.py
# 真实 ETF 缓存冒烟（只读）
& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -c "from bubble.stage4.etf import run_etf_buy_hold; rs=run_etf_buy_hold(['518880','511010','510300','510880'], start='20140102', end='20250331'); print([(r.code, round(r.metrics['total_return'],6), round(r.metrics['max_drawdown'],6)) for r in rs])"
```
