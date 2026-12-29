# Task 3 报告：永久组合纯函数内核（`bubble/permanent.py` 前半）+ `config/permanent_portfolio.json`

- 任务：Bubble V0.1 Stage 3 / Wave 1 / Task 3（共享任务板 `task-6`）
- 实现者：`impl-perm-core`
- 状态：**DONE**（纯函数内核、配置、离线测试、报告均完成；账本 IO/CLI/回测/TWR 留给 Task 4）
- 依据：`docs/superpowers/plans/phase3-briefs/task-3-brief.md`；设计 §3.2–§3.3、§10.2–§10.3、§10.6、§14、§17；研究 `github-research-portfolio.md` §4(a)/(b)、`github-research-accounting.md` §3(b)/(c)（只借思路/结构/测试模式，未复制代码、未引入依赖）。
- 工作区：`C:\Users\July Workshop\Desktop\Target\Bubble V0.1`（非 git；未 git init/commit；未改既有测试/受保护模块/其他任务文件）。

## 1. 交付文件

| 文件 | 规模 | 说明 |
|---|---:|---|
| `bubble/permanent.py` | 约 1,300 行（纯核心段；末尾有 Task 4 追加分隔标记） | 配置、数据对象、`step_permanent_day`、校验、成本/整手/涨跌停、FIFO lot、事件构造。**未写**账本 IO / CLI / backtest / TWR / qfq 锚点 / 现金收益文件读取。 |
| `config/permanent_portfolio.json` | 24 行 | 总口径配置（12.5/7.5/25/25/25 + active 5%）；UTF-8、严格 JSON。 |
| `tests/test_permanent.py` | 约 2,500 行；77 个 `test_*` 函数 → **195 个用例** | 全离线合成行情；含 65 个交易日 × 13 个月完整流程；不联网、不写 `data/`。 |
| `docs/superpowers/plans/phase3-briefs/task-3-report.md` | 本文件 | 接口、语义裁定、Task 4/5 消费契约、验证证据、遗留。 |

未修改：`bubble/cost.py`、`bubble/engine.py`、`bubble/paper.py`、`bubble/sources.py`、既有测试、其他任务文件、计划/台账；未安装任何包。

## 2. 验证证据

| 验证 | 命令 | 结果 |
|---|---|---|
| 基线（开工前） | `& '<项目 python>' -m pytest -q -W error tests` | **902 passed** in 16.27s |
| TDD RED | `... -m pytest -q -W error tests/test_permanent.py`（实现前） | `ModuleNotFoundError: No module named 'bubble.permanent'`（先写测试并确认失败） |
| 聚焦 | `... -m pytest -q -W error tests/test_permanent.py` | **195 passed** in 1.36s（最终一次） |
| 全量（收尾） | `... -m pytest -q -W error tests` | **1530 passed** in 19.16s（含并行队友新增测试；本任务贡献 195 条，既有 902 条未改且全绿） |
| 额外压力核对（非交付物，已删临时脚本） | 40 个随机种子 × 280 交易日 = **11,200 步**，随机价格/停牌/涨跌停/现金收益/贡献/月末/随机 pending | 全部不变量成立：纯函数不改输入、严格 JSON、现金非负、lot 整手、交易价=当日开盘、成本= `trade_cost`、现金目标地板、`cashflows`/`trades`/`orders`/`events` 对账、月末计数/触发规则、无 pending 日不成交等。 |

说明：收尾时全量为 1530 passed（baseline 902 + 各 Wave-1 任务新增；不是本任务单独把基线变成 1530）。项目解释器为 `C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe`，测试带 `-W error`。

### 测试覆盖（`tests/test_permanent.py`，77 函数 / 195 用例）

- 常量/列顺序/冻结 dataclass 形状；配置加载、派生（core_targets 13.1579/7.8947/26.3158/26.3158/26.3158，宽类 21.0526/26.3158/26.3158/26.3158，`monthly_core=4750`，`active_share=0.05`）、默认值、`to_dict` 往返、坏 JSON、未知键、坏权重/坏合计（含 1e-9 容差两侧）、active 不一致、core_share 边界、重复/未知 etf code、缺/多 key、非正/非有限权重、坏 band/max_wait/monthly/initial/fallback/index。
- 日初计息（rate=0/正/负但 >-1；prior cash 为 0 不产生事件；计息在贡献与再平衡之前；非法 rate/cash 拒绝）；首日 initial 只记录不重复加钱、state.cash 种子不足拒绝；initial+contribution 同日；首日+贡献；0 起点零资本日；贡献只加 4750 不加 5000；`monthly_total=0` 固定本金分支；持股重仓时贡献日现金 ≤ 目标不买不卖；贡献按缺口降序、并列按 510880→510300→511010→518880；缺口不足一手静默跳过；现金地板不足时记 `trade_skipped(insufficient_cash)`；停牌/涨停不买并记 skip；临界涨停价 9.7% 严格比较。
- 月末边界：15%/35% 恰在边界内（四类同时压边）；股票=510880+510300 合计；8 组单类/多类越界（`below_min`/`above_max`，`BROAD_CLASSES` 顺序）；非月末不更新计数；越界递增/回到边界内清零；第 11 月末不触发；第 12 个连续越界月末生成 `full_rebalance` pending + `rebalance_triggered`；12 个月已满但回到边界内 → 清零不触发；已 ≥12 且下一个月末仍越界 → 13 并再次触发；零权益月末不算越界。
- 完整再平衡：次日 **开盘价/开盘权益** 计算 target_shares（`floor(w*E_open/(open*100))*100`）与 target_cash；先卖后买；卖腿固定顺序（非按缺口）；买腿按缺口金额降序、并列固定顺序；卖出用开盘价、收盘按 close 盯市；FIFO 跨 lot 消耗与成本比例分摊；部分 T+1 可卖只卖可卖部分；T+1 当日 lot 完全不可卖（`t_plus_one`）；停牌（volume=0/负/NaN/None 或 tradestatus=0/"0"）拦截；跌停边界 `open == prev*(1-9.7%)` 拦截、略高放行；涨停边界 `open == prev*(1+9.7%)` 拦截、略低放行；卖腿失败不假设回款；其他卖腿被拒导致买腿按实际现金减少/跳过（目标 2900→买 2600）；被拒卖单后买腿 `insufficient_cash`；全部 expired 时不成交、现金不变；卖单成功但买腿涨停时回款留在现金；失败后次日不自动重试；仅下一个月末仍越界且 count≥12 才重试并在次一交易日成交；开盘再平衡不重置计数；贡献+再平衡同日时先再平衡（不含当日新钱）再记贡献并按新权益投低配。
- 成本/整手：`DEFAULT_PARAMS` 默认费率；最低佣金 5 元（1000 元买入按 5 元）；买入无印花税、卖出含印花税；成本从现金扣且买入后 `cash >= target_cash` 与 `>= 0`；所有 trades/orders/lots 份额为 100 的倍数；部分成交/减手（95000 首日建仓最后一腿 510300 目标 1000→买 900；再平衡 510300 目标 2900→2600；T+1 场景 510880 目标 6600→2100）。
- 校验/硬失败：缺失 ETF 行、bar 非 Mapping、open/close/prev_close 缺/None/NaN/0/负/inf、volume 缺失/inf/字符串、tradestatus 缺/2/0.5/NaN/None/非 0-1 字符串、非交易日也校验；负/NaN/inf/字符串 cash；负/小数/bool months；positions 非 Mapping/未知代码/lot 非 Mapping/缺字段/坏日期/shares 非整手/0/负/float/cost 负/NaN/inf；pending 非 list/多条/intent 非 full_rebalance/缺 order_date/同日或未来 order_date/坏日期/非 Mapping；非法 trade_date（NaT/坏串/带时区/None）；错误均 `ValueError`（类型错误 `TypeError`），且**不部分修改输入状态**。
- 纯函数/输出：同输入两次调用结果逐项相同；输出状态不共享输入引用；修改输出不影响输入；trade/order/cashflow/equity 行键顺序严格等于列常量；所有输出严格 `json.dumps(..., allow_nan=False)`（无 NaN/inf）；native 类型（shares int、price/cost/amount float、date str）。
- 集成：`test_65_trading_day_run_twelve_month_breach_then_rebalance_and_recover`（2024-01 至 2025-01，13 个月 × 5 交易日 = 65 日，月供 4750×13，股票每月 +5%，第 1~12 月末连续越界（股票 >35%）→ 第 60 日收盘 pending → 第 61 日开盘卖 510880/510300/511010、买 518880、再贡献买入 → 第 13 月末回到 15–35% 并清零；逐日核对权益/成本/整手/计数/pending/JSON）。

## 3. 最终公开 API

### 3.1 常量

```python
PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent
PERMANENT_ROOT: Path = PROJECT_ROOT / "data" / "portfolio" / "permanent"
DEFAULT_CONFIG_PATH: Path = PROJECT_ROOT / "config" / "permanent_portfolio.json"

ETF_CODES: tuple[str, ...] = ("510880", "510300", "511010", "518880")
BROAD_CLASSES: tuple[str, ...] = ("stock", "bond", "gold", "cash")
ASSET_CLASS_BY_CODE: dict[str, str] = {
    "510880": "stock", "510300": "stock", "511010": "bond", "518880": "gold",
}
LOT_SIZE: int = 100

EQUITY_COLUMNS = ("date","cash","stock_value","bond_value","gold_value","equity",
                  "stock_weight","bond_weight","gold_weight","cash_weight")
TRADE_COLUMNS  = ("date","code","asset_class","side","price","shares","cost","reason")
ORDER_COLUMNS  = ("order_date","exec_date","code","asset_class","side","shares","status","reason")
CASHFLOW_COLUMNS = ("date","kind","amount")

PENDING_INTENT_FULL_REBALANCE = "full_rebalance"
TRADE_REASON_INITIAL_BUY = "initial_buy"
TRADE_REASON_CONTRIBUTION_BUY = "contribution_buy"
TRADE_REASON_REBALANCE_BUY = "rebalance_buy"
TRADE_REASON_REBALANCE_SELL = "rebalance_sell"
```

模块 `__all__` 包含以上常量（`ASSET_CLASS_BY_CODE`、`LOT_SIZE`、reason 常量、`DEFAULT_CONFIG_PATH` 也导出；`__all__` 见模块顶部）。Task 4 若新增公共符号，请扩展 `__all__`（不改既有符号）。

### 3.2 数据类与函数（最终签名）

```python
@dataclass(frozen=True)
class PermanentConfig:
    total_targets: Mapping[str, float]   # 必填；总口径，含 etf codes + cash + active；合计 1.0
    core_share: float = 0.95
    band_low: float = 0.15
    band_high: float = 0.35
    max_wait_months: int = 12
    monthly_total: float = 5000.0
    cash_fallback_annual_yield: float = 0.015
    index_code: str = "sh000001"
    etf_codes: tuple[str, ...] = ETF_CODES
    initial_capital: float = 0.0
    # 只读派生属性（非 dataclass 字段；不落盘）：
    #   active_share -> float            = 1 - core_share
    #   monthly_core -> float            = monthly_total * core_share
    #   core_targets -> dict[str,float]  = 各 etf code + "cash" 的总口径权重 / core_share（ETF 顺序 + cash）
    #   core_broad_targets -> dict[str,float]  # stock=510880+510300, bond, gold, cash；BROAD_CLASSES 顺序
    def to_dict(self) -> dict[str, Any]   # JSON 友好快照（总口径；不含派生字段）

@dataclass
class PermanentState:
    cash: float = 0.0
    positions: dict[str, list[dict]] = field(default_factory=dict)   # code -> lots {buy_date, shares, cost}
    pending_orders: list[dict] = field(default_factory=list)        # 至多 1 条 full_rebalance intent
    months_outside_band: int = 0

@dataclass(frozen=True)
class DayData:
    trade_date: pd.Timestamp
    bars: Mapping[str, Mapping[str, Any]]   # 每个 etf code 一行；见 §4.3
    is_first_day: bool = False
    is_contribution_day: bool = False
    is_month_end: bool = False
    cash_yield_rate: float = 0.0   # 日初对 prior cash 的分数增长率

@dataclass
class StepOutput:
    state: PermanentState
    trades: list[dict]
    orders: list[dict]
    events: list[dict]
    cashflows: list[dict]
    equity_row: dict

def load_permanent_config(path: str | Path | None = None) -> PermanentConfig
def step_permanent_day(config: PermanentConfig, state: PermanentState, day: DayData) -> StepOutput
```

`step_permanent_day` 在 `config`/`state`/`day` 类型不对时抛 `TypeError`；数值/日期/结构非法时抛 `ValueError`；不读时钟/网络/文件/随机数，不修改任何入参。

### 3.3 配置 JSON 与校验

`config/permanent_portfolio.json` 恰好包含以下 10 个键（无未知键）：

```json
{
  "total_targets": {"510880": 0.125, "510300": 0.075, "511010": 0.25, "518880": 0.25, "cash": 0.25, "active": 0.05},
  "core_share": 0.95, "band_low": 0.15, "band_high": 0.35, "max_wait_months": 12,
  "monthly_total": 5000.0, "cash_fallback_annual_yield": 0.015, "index_code": "sh000001",
  "etf_codes": ["510880", "510300", "511010", "518880"], "initial_capital": 0.0
}
```

校验规则（`PermanentConfig.__post_init__`，加载与直接构造都校验）：

- `total_targets` 必须是 Mapping，键 **恰好** = `set(etf_codes) | {"cash","active"}`（缺/多都拒绝）；权重必须是有限正数（拒绝 bool、字符串、NaN、inf、0、负数）；`total_targets` 在对象内规范化为 `etf_codes → cash → active` 顺序的 `dict`。
- `etf_codes`：非空、唯一、每个都在 `ASSET_CLASS_BY_CODE` 内（仅批准的四只；可子集/重排）；空/重复/未知/`"cash"`/字符串整串都拒绝；规范化为 tuple。
- 权重和与 1.0 的绝对误差 ≤ `1e-9`；`total_targets["active"]` 与 `1-core_share` 误差 ≤ `1e-9`；核心权重和与 `core_share` 误差 ≤ `1e-9`。
- `0 < core_share < 1`（因 active 权重必须为正，`core_share=1` 被拒绝）；`0 <= band_low < band_high <= 1`；`max_wait_months` 为整数（非 bool）且 ≥1；`monthly_total`、`initial_capital`、`cash_fallback_annual_yield` 有限且 ≥0；`index_code` 非空字符串。
- `load_permanent_config`：默认路径 `DEFAULT_CONFIG_PATH`；未知 JSON 键 → `ValueError`；缺 `total_targets` → `ValueError`；其余可选键省略用默认值；`etf_codes` 必须是 JSON 数组；坏 JSON/顶层非 object/类型错误统一 `ValueError`；文件不存在保留 `FileNotFoundError`。`to_dict()` 输出可再次 `load_permanent_config` 往返相等。

## 4. 语义裁定与默认决定（brief 留给实现者的部分）

> 以下均为实现采用的确定语义；同步写在 `bubble/permanent.py` 模块 docstring 与测试断言中。**Task 4 不得改动**。

### 4.1 日期与状态

1. **日期**：所有输出日期（trade/order/equity/cashflow/event/lot `buy_date`/pending `order_date`）都是 ISO 字符串 `"YYYY-MM-DD"`；`DayData.trade_date` 支持 `pd.Timestamp`/`date`/`datetime`/可解析字符串，统一去时间、取日历日（如 `2025-02-03 15:00:00` → `"2025-02-03"`）；带时区/NaT/无法解析 → `ValueError`。
2. **状态规范化**：输入 `state.positions` 可只含部分 ETF 代码（缺省当空仓）；含未知代码 → `ValueError`。输出 `positions` 始终按 `config.etf_codes` 顺序包含全部代码（空 list）。lot 必须含 `buy_date`（ISO/日期，输出规范为 ISO）、`shares`（正整数且为 100 倍数；float/bool 拒绝）、`cost`（有限 ≥0）；lot 中额外键原样保留（deepcopy），新 lot 只含三个键。
3. **lot `cost` = 该 lot 的总取得成本（成交额 + 全部买入费用）**，不是单股成本、也不是仅费用。买入：`lot.cost = shares*price + trade_cost(buy)`。
4. **FIFO 卖出**：按 `(buy_date, 列表顺序)` 从早到晚只消费 `buy_date < today` 的 lot；部分消耗时 `allocated = old_cost * take / old_shares`，剩余 `cost = old_cost - allocated`；吃完移除。同日多 lot 按列表顺序。持仓始终整手，故 `excess/tradable/卖出` 均为 100 倍数。
5. **pending**：`state.pending_orders` 必须是 list/tuple，**至多 1 条**（>1 → `ValueError`）；每条必须是 Mapping，含 `intent` 且必须 `"full_rebalance"`、含 `order_date` 且解析后 **严格早于** 今日（同日/未来/坏日期 → `ValueError`）。不校验它是否“紧邻上一交易日”（core 不掌握日历）。输出在开盘消费后清空；触发被拒也不顺延。**不要**在 `pending_orders` 里存已生成的具体订单；它只是 intent。
6. 传入 `is_first_day=True` 由调用方保证只出现一次（state 不存 `initial_recorded` 标志）。

### 4.2 日初计息与执行顺序

固定顺序（与 §10.3 一致）：

1. 全量校验（state、bars、日期、rate、initial 种子）→ 2. **日初计息** `cash *= (1 + rate)`（只对 prior cash）→ 3. **开盘撮合 pending 完整再平衡**（按当日开盘价/权益；在新钱之前）→ 4. **开盘现金流入**：`initial`（只记录不加钱）/`contribution`（加 4750）→ 5. **新钱投入**（仅当日确有新增现金；只买不卖；按缺口降序、现金地板）→ 6. **收盘盯市**（close）→ 7. **月末边界检查/计数/生成 pending** → 输出。

- `cash_yield_rate` 合法范围：有限实数且 `> -1`（允许负收益率如 `-0.1`；`<= -1`、NaN、inf、字符串、None → `ValueError`）。`rate=0` 或日初现金为 0 时不产生 `cash_yield` 事件；否则 `amount = cash_after - cash_before`。
- **首日 rate 由调用方传 `0.0`**（core 不判断首日跳过计息；若传非 0，会对已种子在 state 的初始资金计息）。
- **initial**：调用方在 `init`/backtest 把 `initial_capital` 写进 `state.cash`；`step` 在 `is_first_day=True` 且 `initial_capital > 0` 时只记录 `{"date", "kind":"initial", "amount": initial_capital}` 与 `initial` 事件，**不再加钱**；若此时 `state.cash + 1e-9 < initial_capital` → `ValueError`（在日初计息前检查）。`initial_capital=0` 时首日不记 initial。
- **contribution**：`is_contribution_day=True` 且 `monthly_core > 0` 时加 `monthly_core = monthly_total*core_share`（默认 4750）并记录 `contribution` 现金流/事件。`monthly_core == 0`（如 `monthly_total=0` 固定本金）时：**不记 0 元现金流、不产生事件、不触发投入**。`is_contribution_day=True` 与 `is_first_day=True` 同日时顺序为 `initial` → `contribution`。
- **投入触发条件**：仅当当日确实新增了现金（`initial` 被记录或 `contribution_added > 0`）。`is_first_day=True` 但 `initial_capital=0`、或 `is_contribution_day=True` 但 `monthly_core=0`、或两者同时为真但无任何入金 → 不投入（固定本金分支不会在后续月份用闲置现金主动买 ETF）。
- 同日同时有 `initial` 与 `contribution` 时，所有当日买入的 `reason` 取 `initial_buy`（initial 优先；`contribution_buy` 仅在无 initial 入金时）。此情形现金池合并计算目标。

### 4.3 `DayData.bars` 契约 / 停牌 / 涨跌停

- 必须为 `config.etf_codes` 的**每个**代码提供一行；`bars` 非 Mapping、缺代码、缺任一必需字段、bar 非 Mapping → `ValueError`（硬失败；缺行不是停牌）。多余代码的行忽略。
- 必需字段：`open`、`close`、`prev_close` 为有限正数（None/bool/字符串/NaN/inf/≤0 → `ValueError`，**每个交易日都校验，即使当天不交易**）；`volume` 为有限数，**NaN/None/≤0 视为停牌**，inf/非数值 → `ValueError`；`tradestatus` 必须为 0/1（接受 `0/1`、`0.0/1.0`、`"0"/"1"`、bool；其余 → `ValueError`），`0` 视为停牌。`volume` 或 `tradestatus` 键缺失 → `ValueError`。
- `high/low` 可附带但**不校验、不使用**（纯核心不需要）；报告/数据层负责它们的质量。
- 停牌 = `volume <= 0 / NaN / None` **或** `tradestatus == 0`；停牌日仍可盯市（close 必须有效），不可成交。
- 涨跌停阈值只用 `engine.LIMIT_THRESHOLDS["main"] = 0.097`（其他 board 不用）：**买入可成交 ⇔ `open < prev_close*(1+0.097)`**；**卖出可成交 ⇔ `open > prev_close*(1-0.097)`**。恰好等于阈值价视为不可成交（严格比较；与 `paper._can_trade` 同口径）。成交价一律用 `open`（前复权）。
- 失败原因优先级（写入 orders 行 `reason`、`order_expired.reason`、`trade_skipped.reason`）：
  - 卖腿：T+1 可卖量 = 0 → `t_plus_one`；否则停牌 → `suspended`；否则跌停 → `limit_down`。
  - 买腿：停牌 → `suspended`；否则涨停 → `limit_up`；否则可买整手为 0 → `insufficient_cash`。
  - 注意：卖腿有部分可卖（`0 < tradable < excess`）且可成交时，按 `tradable` 成交（一笔 filled，不把剩余部分另记 expired）；输出 `planned_shares=excess` 仅出现在 `order_generated` 事件。

### 4.4 新钱投入（首日 / 贡献日）

- `equity_open = cash + Σ held_i * open_i`（含刚记入的新钱；在开盘再平衡之后）。
- `target_cash = core_targets["cash"] * equity_open`（默认 `0.25/0.95 × E`）。
- **仅当 `cash > target_cash`**（严格大于）才买；相等或低于 → 全部留在现金、一只不买、不卖。
- 目标缺口 `gap_i = core_targets[i] * equity_open - held_i * open_i`；只考虑 `gap_i > 0`。目标整手 `desired_i = floor(gap_i / (open_i*100)) * 100`（+1e-9 手容差）；`desired_i == 0`（缺口不足一手）**静默跳过**，尝试下一项。
- 候选按 `gap` 降序，并列按 `config.etf_codes` 顺序（510880→510300→511010→518880）。
- 每只：停牌/涨停 → 记 `trade_skipped`；否则 `affordable = 最大整手 s ≤ desired 使 cash - (s*open + trade_cost(buy)) >= target_cash`；`fill = min(desired, affordable)`；`fill == 0` → `trade_skipped(insufficient_cash)`；`fill >= 100` → 成交（`fill` 可小于 `desired`，一笔 filled；不另记 expired）；更新现金、追加 lot（`buy_date=today`、`cost=shares*open+fee`）。
- **只买不卖**：即使某些资产超配、或现金高于目标但所有正缺口都不足一手，也不会卖。
- `target_cash` 在本轮投入中固定（不因买入/费用重算）；投入后 `cash >= target_cash` 且 `cash >= 0`。
- 贡献/首日买入**不产生 orders 行**（不是 pending 委托），只产生 `trades` 行 + `trade` 事件；被跳过时产生 `trade_skipped` 事件。

### 4.5 完整再平衡（次日开盘）

- 触发：见 §4.6。执行日开盘、在新钱之前。
- `equity_open = cash + Σ held_i*open_i`（cash 为日初计息后、尚未加当日贡献）；`target_cash = core_targets["cash"] * equity_open`。
- `target_shares_i = floor(w_i * equity_open / (open_i * 100)) * 100`（`w_i = core_targets[i]`；`floor` 加 `1e-9` 手浮点容差；整手向下，不四舍五入）。
- **卖腿**：按固定顺序 `510880→510300→511010→518880`；仅当 `held_i > target_shares_i` 才生成。`excess = held - target`；可卖 = Σ `buy_date < today` 的 lot 份额；`tradable = min(excess, eligible)`；按 §4.3 优先级校验后成交 `tradable` 份（`open` 价）；`proceeds = tradable*open - trade_cost(sell)`，现金 `+= proceeds`；FIFO 消耗 lot。
- **买腿**：卖出完成后，对每个 `held_i < target_shares_i` 的代码：`deficit = target_shares_i - held_i`；**缺口金额 `gap = deficit * open_i`**（即未达目标股数的市值）；按 `gap` 降序、并列按固定 ETF 顺序。每只：停牌/涨停 → expired；否则 `affordable = 最大整手 s ≤ deficit 使 cash - (s*open + trade_cost(buy)) >= target_cash`；`fill = min(deficit, affordable)`；`fill == 0` → expired `insufficient_cash`；否则按 `fill` 成交（可少于 deficit，一笔 filled；不另记 expired 残余），追加 lot，`buy_date=today`。
- **不假设未到账卖出款、不借现金**：买腿只看到卖出后 **实际** 现金；被拒/停牌的卖腿没有回款。若因此买不起，按上面规则减少/跳过并记录。
- **不交易**：`excess == 0` 且 `deficit == 0` 的代码不产生 order/事件。完整再平衡不会“顺手”调低于目标股数或超额买入；整手/成本/失败导致的残余差额保留到下一检查日。
- 所有 orders 仅来自本流程；`order_date` = pending intent 的 `order_date`（生成它的月末日），`exec_date` = 执行日；`shares` = 实际成交股数（expired 0）；filled 的 `reason` = `rebalance_buy` / `rebalance_sell`；expired 的 `reason` = 失败原因。`planned_shares`（卖=excess，买=deficit）只在 `order_generated` / `order_expired` 事件中。
- `order_generated` 在执行日开盘逐腿产生（不是月末生成时）；月末时点是 `rebalance_triggered` + 写入 pending intent。
- 执行与被拒后 pending 均清空；被拒不写入任何 `trades`、不扣/加现金、不改 lot。

### 4.6 月末边界检查 / 12 个月计数 / 重试

- 仅 `is_month_end=True` 执行；非月末不改 `months_outside_band`，不产生月末事件，不生成 pending。
- 权重用 **收盘价**：`stock = (510880+510300) 市值`（两者合计为 `stock` 宽类，不按单只判边界），`bond = 511010 市值`，`gold = 518880 市值`，`cash = 现金余额`；`equity = cash + 三类市值`；`weight = value / equity`。
- 严格比较：`weight < band_low` → `below_min`，`weight > band_high` → `above_max`；恰好等 15%/35% 不越界。breaches 按 `BROAD_CLASSES` 顺序（stock, bond, gold, cash）。
- 计数：越界（任一宽类越界）→ `months_outside_band = previous + 1`；否则清零为 0。**不因开盘执行过再平衡而重置**；只有月末回到边界内才清零。已 ≥12 且仍越界 → 下一个月末继续 +1 并再次触发（如 12→13）。
- 触发：`outside and months >= max_wait_months` → 写入一条 pending intent：
  ```json
  {"intent":"full_rebalance","order_date":"YYYY-MM-DD","reason":"months_outside_band_reached_max_wait",
   "months_outside_band": N, "max_wait_months": M}
  ```
  `order_date` = 当月末日。不含股数/价格（次日开盘才计算 → 无未来函数）。
- 被停牌/跌停/T+1/现金不足拦截后：**次日不重试**（pending 已清空、无自动重下）；仅当“下一个月末仍越界且 count≥12”时重新生成 pending，并在其后次一交易日开盘执行。若下一个月末已回到边界内 → 计数清零、不重试。
- **零权益日**（`equity <= 0`，0 起点且无入金/无 initial）：权重全记 `0.0`；月末不视为越界（`outside_band=False`, `breaches=[]`），计数清零；不触发。`equity > 0` 且仅现金/缺资产时，0% 的宽类按规则 `<15%` 计越界（如早期建仓现金/单一资产越界是真实状态）。
- 月末事件顺序：`month_end_check`（恒有）→ 每个越界宽类一条 `boundary_breach`（按宽类顺序）→ 若触发生成 pending 则 `rebalance_triggered`。

### 4.7 输出 / 序列化 / 成本

- 成本一律 `bubble.cost.trade_cost({"side","price","shares"}, DEFAULT_PARAMS)["total"]`；**`trades[i]["cost"]` 与事件里的 `cost` 只是费用（不含成交额）**；买入现金流出 = `shares*price + cost`，卖出现金流入 = `shares*price - cost`。卖腿含印花税（保守）、买腿不含。费用从现金扣；买入后现金 ≥ `target_cash` 且 ≥0；卖出若净回款为负导致现金 <0 → `ValueError`（数据异常保护）。
- 全部数值为 Python `int`/`float`（shares int；金额/权重/成本/价格 float），日期 str；不四舍五入（CSV 显示层由 Task 4 决定）；所有输出严格 JSON 可序列化（无 NaN/inf；测试用 `json.dumps(..., allow_nan=False)`）。trades/orders/cashflows/equity_row 的 dict 键顺序与列常量一致、**不含多余键**（可直接 `DictWriter` 写列）；state 的 lot 若输入带额外键会保留。
- 输出 `state` 是新对象，`positions`/`pending_orders` 深拷贝；入参不被修改；同输入重复调用结果完全一致（纯函数）。
- `equity_row` 固定 10 列（不含 `months_outside_band`/`twr`/`cash_yield`）；如 Task 4 需额外 CSV 列，自行从 state/事件补充，不改本行契约。

## 5. Task 4 / Task 5 消费契约（精确形状）

### 5.1 `state.json`（`PermanentState`）可 JSON 化形状

```json
{
  "cash": 33501.85,
  "positions": {
    "510880": [{"buy_date": "2025-02-03", "shares": 6600, "cost": 13252.932}],
    "510300": [{"buy_date": "2025-02-03", "shares": 2600, "cost": 7831.278}],
    "511010": [{"buy_date": "2025-02-03", "shares": 200, "cost": 20080.2}],
    "518880": [{"buy_date": "2024-01-02", "shares": 2600, "cost": 13000.0}]
  },
  "pending_orders": [],
  "months_outside_band": 12
}
```

- 输出 code 顺序 = `config.etf_codes`；无持仓 `[]`。`pending_orders` 为 `[]` 或 `[intent]`（见 §4.6）。
- `positions[code][*].cost` 为总取得成本（含买入费用），供 Task 4/5 计算已投成本/浮盈；`months_outside_band` 为 int。
- 反序列化：`PermanentState(cash=..., positions=..., pending_orders=..., months_outside_band=...)` 直接可用；未知位置代码/坏 lot 会被 step 拒绝。

### 5.2 `trades` 行（`TRADE_COLUMNS`）

`{"date": iso, "code": str, "asset_class": "stock"|"bond"|"gold", "side": "buy"|"sell", "price": float(open), "shares": int(100 倍数), "cost": float(费用), "reason": "initial_buy"|"contribution_buy"|"rebalance_buy"|"rebalance_sell"}`

- `initial_buy`/`contribution_buy` 为即时成交（无 orders 行）；`rebalance_*` 来自 pending。
- `price` 为当日开盘前复权价；卖出 `cost` 含印花税。

### 5.3 `orders` 行（`ORDER_COLUMNS`；仅完整再平衡）

`{"order_date": iso(生成 pending 的月末日), "exec_date": iso(执行日), "code": str, "asset_class": str, "side": "buy"|"sell", "shares": int(实际成交股数；expired=0), "status": "filled"|"expired", "reason": ...}`

- filled 的 `reason`：`rebalance_buy` / `rebalance_sell`；expired 的 `reason`：`suspended` / `limit_up` / `limit_down` / `t_plus_one` / `insufficient_cash`。
- 部分可卖/减手成交仍是一行 `filled`（shares = 实际成交）；**计划股数只在事件的 `planned_shares`**。expired 行 `shares=0`。
- 每个超配卖腿/低配买腿都会留下一条 order 行（包括买不起一手的 expired `insufficient_cash`）；无超配/无低配的代码不产生行。

### 5.4 `cashflows` 行（`CASHFLOW_COLUMNS`）

`{"date": iso, "kind": "initial"|"contribution", "amount": float}`；没有 withdrawal。`initial` 只在 `is_first_day` 且 `initial_capital>0`；`contribution` 只在 `is_contribution_day` 且 `monthly_core>0`；amount 分别为 `initial_capital` / `monthly_core`（4750）。TWR 的 `C_t` = 当日 `initial` + `contribution` 之和（纯核心不计算 TWR）。

### 5.5 `equity_row`（`EQUITY_COLUMNS`；收盘盯市）

`{"date": iso, "cash": float, "stock_value": float, "bond_value": float, "gold_value": float, "equity": float, "stock_weight": float, "bond_weight": float, "gold_weight": float, "cash_weight": float}`

- `equity = cash + stock_value + bond_value + gold_value`；`*_weight = value/equity`（equity=0 时全部 0.0）；`stock_value = 510880+510300` 市值；不含主动仓、不含现金收益来源标注。

### 5.6 `events` 全表（每条必含 `date`, `type`；顺序见 §4.2/§4.6）

| type | 额外字段 | 何时 |
|---|---|---|
| `cash_yield` | `rate, cash_before, amount, cash_after` | rate≠0 且日初现金≠0 |
| `order_generated` | `order_date, code, asset_class, side, planned_shares, reason="full_rebalance"` | 每条 rebalance 腿执行前（含将被拒的） |
| `order_filled` | `order_date, code, asset_class, side, price, shares, cost, reason=rebalance_buy\|rebalance_sell` | 成交腿 |
| `order_expired` | `order_date, code, asset_class, side, planned_shares, reason=<失败原因>, order_reason="full_rebalance"` | 被拒腿 |
| `trade` | `code, asset_class, side, price, shares, cost, reason=<trade reason>` | 每笔成交（rebalance 与 direct 都有；紧跟 order_filled 或单独出现） |
| `trade_skipped` | `code, asset_class, side="buy", intended_shares, reason=suspended\|limit_up\|insufficient_cash, trade_reason=initial_buy\|contribution_buy` | 贡献/首日投入中“正缺口且 desired≥1 手但未成交”的腿（缺口不足一手不记） |
| `initial` | `amount, cash_after` | 记录 initial 现金流时 |
| `contribution` | `amount, cash_after` | 记录 contribution 现金流时 |
| `month_end_check` | `months_outside_band, previous_months_outside_band, outside_band, weights: {stock,bond,gold,cash}, breaches: [{asset_class, weight, kind: below_min\|above_max}]` | 每个 `is_month_end` 日（含零权益/边界内） |
| `boundary_breach` | `asset_class, weight, band_low, band_high, kind, months_outside_band` | 每个越界宽类一条（按 BROAD_CLASSES 顺序） |
| `rebalance_triggered` | `order_date, months_outside_band, max_wait_months, reason="months_outside_band_reached_max_wait"` | 生成 pending 时 |

- 一天内事件的总体顺序：`cash_yield` →（若有 pending）按执行顺序的 rebalance 腿（`order_generated` → `order_filled`+`trade` 或 `order_expired`）→ `initial`/`contribution` → direct `trade`/`trade_skipped`（按缺口降序）→（月末）`month_end_check` → `boundary_breach`* → `rebalance_triggered`。
- `run`、`error`、`error_ack` 等账本事件**不由纯函数产生**，由 Task 4 追加。`cash_yield`/`initial`/`trade_skipped` 是相对 spec 事件列表的**附加类型**（见 §7 遗留说明）。

## 6. 给 Task 4（账本/CLI/回测）与 Task 5 的集成提示

1. **追加位置**：`bubble/permanent.py` 末尾 `# Task 3 纯函数内核到此结束…` 标记以下；保留顶部 imports（Task 4 可自行在文件顶部/末尾补 import；不要改既有函数/常量/`__all__` 既有项；可扩展 `__all__`）。
2. **首次运行/建仓**：`init`/backtest 建 `PermanentState(cash=initial_capital, positions={c: [] for c in ETF_CODES}, pending_orders=[], months_outside_band=0)`；仅首日交易传 `is_first_day=True`；不要把 initial 再加进 state 或让 step 加钱。
3. **贡献日**：每月第一个指数交易日（首月从 `start_date` 起第一个指数交易日）；`monthly_total=0` 时传 `is_contribution_day=False` 或 `True` 都不会有现金流/投入（core 只认实际入金）；核心金额自动为 `config.monthly_core`（4750），主动 250 不经过本模块。
4. **月末**：指数日历每月最后一个交易日传 `is_month_end=True`；触发 pending 后 **次日**（下一指数交易日）以 `pending_orders` 原样进入 state 调 step；若跳日/停跑超过一个交易日，pending 仍会执行（core 只校验 `order_date < today`），但账本层应保证逐日推进。
5. **现金收益 rate**：Task 4 读真实序列/1.5% fallback 后，按相邻处理日自然日间隔算 `rate = (1+y)**(Δdays/365) - 1`（或日收益直接累乘），首日传 `0.0`；fallback 来源标注在 Task 4 报告/status 中（core 只保存 `config.cash_fallback_annual_yield`）。
6. **行情**：`DayData.bars` 从 baostock/qfq 帧按当前交易日构造：`open/close/prev_close`（`prev_close=preclose`）、`volume`（停牌空→0.0）、`tradestatus`；四个 ETF 每个指数交易日都要有一行；**停牌行的 open/close/prev_close 若为 NaN 会被 core 硬失败**（core 契约要求有效正数；请 Task 2/4 数据层决定用停牌前收/上一有效价填充并以 `volume=0`/`tradestatus=0` 标记停牌，或在数据校验层明确报数据缺失，不要静默）。high/low 可传可不传。
7. **TWR**：`cashflows` 的 `initial`（首日一次）与 `contribution`（每月 4750）是外部现金流；`C_t = Σ amount` 当日开盘入金；`E_t` = `equity_row["equity"]`；`r_t = E_t/(E_{t-1}+C_t)-1`；首日前 `E_{-1}=0`；零资本日跳过（本 core 的 0 起点首日有 contribution，通常首日即有资本；`monthly_total=0, initial=0` 时会输出 equity=0 的行）；`initial_capital` 已含在首日 E 中，勿再加。`trades`/`cashflows` 可做对账。
8. **幂等/失败/原子性**：core 校验失败抛 `ValueError/TypeError`，无输出、不改 state；Task 4 在调用前/后做数据覆盖、qfq 锚点、日期、原子写、锁、error 事件。同一日重复 run 的 no-op 由 Task 4 在调用 step 之前短路（core 同日 pending 会因 `order_date` 不早于 today 报错，属于保护）。
9. **文件写入**：`trades`/`orders`/`cashflows` 行可直接按列常量写 CSV；`events` 是完整事件 dict，`run/error` 由 Task 4 增补；`equity` 行固定列，可另加列（如 `months_outside_band`、`twr`）由 Task 4 设计但别改 `equity_row` 本身。
10. **Task 5**：`core_targets`/`core_broad_targets` 仅核心明细/再平衡用；exe 首页/总览必须用 `total_targets`/`active_share` 的总口径（股票 25/债 25/金 25/现金 25，主动 5%）；核心与主动现金桶/主动账本独立，overview 只读合并；不要用 `monthly_core` 代替 `monthly_total` 做 95/5 拆分（core 只记 4750，250 归 household）。
11. **不要**在 Task 4 修改：target 公式/优先级/现金地板/事件顺序/失败原因字符串/计数语义（含“开盘执行不重置计数”“次日不重试”“只下一个月末 count≥12 再触发”）。

## 7. 遗留与注意（deferred / 供审查）

- **Task 4 范围（本任务未做）**：账本目录/`portfolio.json`/`state.json`/CSV/events.jsonl、`init/run/status/backtest/ack-error`、TWR/指标、qfq 锚点守卫、现金收益文件读取/回退标注、数据覆盖与指数日历校验、原子写/锁/幂等/补跑/错误恢复、真实回测与报告（Task 8）。
- **附加事件类型**：`cash_yield`、`initial`、`trade_skipped` 不在 spec 事件枚举的示例列表中，但为可审计性而加；Task 4 可原样写入 events.jsonl（建议）或按需过滤。`initial` 与 `contribution` 事件分别对应现金流 kind；`cash_yield` 每日（有现金且 rate≠0）一条；`trade_skipped` 仅贡献/首日买入被停牌/涨停/现金地板挡住的正缺口腿。若审查认为 events 必须严格限于枚举，可在 Task 4 持久化层过滤而无需改 core 语义。
- **`planned_shares` 不在 orders 行**：orders 列固定 8 列，按 brief“记录实际成交股数；expired 写 0”实现；计划股数在 `order_generated`/`order_expired` 事件。若后续需要 `orders.csv` 出现计划股数，需要先改列契约（本任务按 8 列锁定）。
- **现金收益首日/间隔**：core 只乘调用方给的 rate；首日传 0；`rate` 合法性为有限且 >-1（允许小幅负利率）。Task 4 必须明确首日/首处理日 rate=0 并在报告披露。
- **贡献/首日买入无 orders 行**：brief 把 orders 放在 pending 执行下；直接买入只进 trades + 事件。若 Task 4 的 CSV/测试期望贡献买单也有 orders，需要在 Task 4 设计说明中明确（当前按 brief 原文）。
- **零金额贡献**：`monthly_total=0` 时 `is_contribution_day` 不记 0 元现金流、不触发投入；固定本金分支只靠首日 initial 投入，后续不因闲置现金主动买。
- **停牌行价格**：core 对停牌行仍要求有效正数 open/close/prev_close；若真实 baostock 对停牌 ETF 返回空/NaN 价格，Task 2/4 数据层需填充或按硬失败处理（不能靠 core 静默）。这是最重要的真实数据集成风险，真实回测（Task 8）须验证。
- **可交易标的固定**：`ASSET_CLASS_BY_CODE` 只含已批准四只 ETF；新增 ETF 需同时扩展该映射与 `ETF_CODES`/配置/测试。`etf_codes` 可子集但不支持未知代码。
- **状态不记录 `initial_recorded`**：`is_first_day` 必须由调用方只置一次；state 字段严格保持 brief 四字段，未加标志（便于 Task 4 JSON 契约）。
- **pending 仅至多 1 条**：多条 → `ValueError`；没有实现多 intent 排队。
- **无提现/主动仓**：core 不处理 withdrawal、不管理主动 250/主动账本/总览；只按 `core_share` 与 `monthly_core` 计算核心。
- **不校验 `high/low`**、不使用 `index_code` 行情（仅配置保存；指数日历/覆盖由 Task 4 负责）；不支持盘中、tick、分红送转（qfq 已含）。
- **性能**：线性扫描/逐 lot 操作，面向日频 ~2700 日；未做性能优化。
- 随机不变量压力脚本为一次性验证，已删除，不在仓库交付；正式证据为 `tests/test_permanent.py` 195 条 + 全量 1530 条。

## 8. 完成定义核对

- [x] `config/permanent_portfolio.json`、`bubble/permanent.py`（仅纯核心段）、`tests/test_permanent.py`、本报告；
- [x] 接口/常量与 brief 一致；派生权重由总口径自动除以 95%；
- [x] `step_permanent_day` 实现 §10.2/§10.3：日初计息、pending 开盘撮合、首日/贡献日新钱投入与现金地板、15/35 严格边界、12 个月计数、次日开盘完整调仓（先卖后买/缺口降序/整手/T+1/停牌/涨跌停/成本/不预支回款）、失败不自动重试且仅下一个月末 count≥12 再触发、FIFO lot、确定性输出与 JSON 安全；
- [x] 全部离线测试；未联网、未写真实 `data/portfolio/`、`data/paper/`、`data/derived/`；
- [x] 既有 902 测试未改且全绿；收尾全量 **1530 passed**；本任务聚焦 **195 passed**（`-W error`）；
- [x] 未改其他任务文件/受保护模块/计划/台账；未 git init/commit；未安装依赖；未派子代理。
- [x] 共享任务板 `task-6` 已在完成后置 completed（记录见任务板）。
