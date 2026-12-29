# Task 4 brief — Bubble 阶段 2

（摘自 docs/superpowers/plans/2026-12-21-bubble-阶段2-模拟盘与双层状态机.md）

### Task 4: 纸面账本纯函数内核 `bubble/paper.py`（数据类 + `step_paper_day`）

**Files:**
- Create: `bubble/paper.py`, `tests/test_paper_core.py`

**Interfaces:**
- Consumes: `bubble.scenario.evaluate_scenario_frame/ScenarioConfig`、`bubble.patterns.detect_patterns`、`bubble.signal.evaluate_expression/required_lookback/SignalSpec`、`bubble.cost.trade_cost/DEFAULT_PARAMS`、`bubble.engine.LIMIT_THRESHOLDS`、`bubble.promotion.PromotionConfig`。
- Produces:
```python
STATUSES = ("unvalidated", "validated", "pending_live")
PAPER_ROOT = PROJECT_ROOT / "data" / "paper"

@dataclass(frozen=True)
class BookConfig:
    book_id: str; status: str; code: str; index_code: str; spec_path: str
    initial_capital: float; stage_map: dict[str, str | None]
    scenario_config: ScenarioConfig; promotion: PromotionConfig
    created_date: str; last_run_date: str | None = None; trading_days: int = 0
    promoted_at: str | None = None

@dataclass
class PaperState:
    cash: float; shares: int = 0; buy_date: str | None = None; owner_spec: str | None = None
    pending_order: dict | None = None   # {"order_date": "YYYY-MM-DD", "side": "buy"|"sell", "reason": str, "spec_path": str|None}
    scenario: str | None = None; previous_scenario: str | None = None
    streak: int = 0; latch: bool = False

@dataclass(frozen=True)
class DayData:
    trade_date: pd.Timestamp
    stock: pd.DataFrame    # date/open/high/low/close/volume/prev_close(+可选 board/is_st)，扩展区间到 trade_date
    index: pd.DataFrame    # date/market_close，扩展区间到 trade_date
    breadth: pd.DataFrame  # date/up_count/limit_down_count(+可选 total)，扩展区间到 trade_date

@dataclass
class StepOutput:
    state: PaperState; trades: list[dict]; orders: list[dict]; events: list[dict]; equity_row: dict

def step_paper_day(book: BookConfig, state: PaperState, day: DayData, specs: Mapping[str, SignalSpec]) -> StepOutput
```
- `trades` 行：`date, side, price, shares, cost, reason`；`orders` 行：`order_date, exec_date, side, shares, status("filled"/"expired"), reason`；`equity_row`：`date, cash, market_value, equity, index_close, scenario, stage`；`events` 每条含 `date, type`，type 至少 `run / scenario / order_generated / order_filled / order_expired / trade / intrabar_exit / bonus`；`run` 事件带 `unevaluated_rules`、`A/B/C/D` 真值、`stage`。
- **次序**（与引擎同口径，见 spec §7.2）：① 开盘撮合 `pending_order`（`order_date` 必须 < 今日否则 `ValueError`；T+1、停牌、涨跌停、整手、成本；买单股数 = 使 `shares*price + buy_cost <= cash` 的最大整手；不成交→`expired` 不顺延）；② 场景判定（`evaluate_scenario_frame` 取 `trade_date` 行）；③ 当日 stage = `book.stage_map[scenario]`（`insufficient` 时 None）；④ 取 `specs[stage]` 当日条件（`evaluate_expression` 逐条，今日行结果 NaN → `ValueError`）；⑤ 盘中止盈/止损（仅 `buy_date < today` 的持仓；用 `owner_spec` 当日 `stop_loss_price`/`take_profit_price`；止损优先 `min(open,sl)`，止盈 `max(open,tp)`；`_can_trade` 同引擎；成交后 `latch=True`）；⑥ 收盘盯市；⑦ 生成次日委托：持仓→仅当 `owner_spec` 的 `exit`/`stop_loss`/`take_profit_condition` 任一真时生成 `sell`；空仓→仅当 `stage` 非 None、当日 `entry` 全真、且 `latch` 为假时生成 `buy`（`spec_path=stage`）；若 `latch` 且（`stage` 为 None 或 `entry` 不全真）→ 清 `latch`；⑧ 记录 `bonus` 事件（`detect_patterns(day.stock)` 末行）。

- [ ] **Step 1: 写失败测试** `tests/test_paper_core.py`（纯内存，构造 20+ 行合成日线与 `ScenarioConfig`；`specs` 用 `SignalSpec(name="demo", formula=None, entry_timing="次日开盘", signal_depends_on_close=True, entry=("close > ma(close, 2)",), exit=("close < ma(close, 2)",), stop_loss=(), take_profit_condition="high >= ma(close, 2)", take_profit_price=None, stop_loss_price=None, unevaluated_rules=(), notes="")`）：
  - `test_buy_next_open_and_cash_never_negative`：T 日 entry 全真 → `pending_order.side=="buy"`；T+1 开盘成交，`shares % 100 == 0`、`cash >= 0`、`cost` 等于 `trade_cost(...)["total"]`。
  - `test_limit_up_blocks_buy_and_expires`：T+1 开盘价 ≥ 前收*(1+0.097) → `orders` 行 `expired`，无成交、无委托顺延。
  - `test_t_plus_one_and_sell_next_open`：T+1 刚买当日 exit 为真也不能当日卖 → 生成 T+2 卖单，T+2 开盘成交、`shares==0`。
  - `test_scenario_bear_does_not_force_sell_but_blocks_new_buy`：持仓中场景变 bear：不生成卖单；entry 全真也不生成买单；owner_spec `stop_loss`（close<ma）为真时才生成卖单。
  - `test_intrabar_stop_loss_priority_and_latch`：同日 `low<=sl` 且 `high>=tp` → 按 `min(open, sl)` 卖出、reason 止损；`latch=True` 后续 entry 全真也不买，直到某日 entry 不全真后解除。
  - `test_suspended_and_limit_down_block_sell`：volume=0 或 跌停开盘 → 卖单 `expired`。
  - `test_board_thresholds`：`board="ST"` 用 5%、`board="main"` 用 9.7% 边界。
  - `test_events_contain_run_rules_and_bonus`：`run` 事件含 `unevaluated_rules` 与 A/B/C/D，`bonus` 事件含 `bonus_score`。
- [ ] **Step 2: 运行确认失败**；**Step 3: 实现** `bubble/paper.py` 上述数据类与 `step_paper_day`（内部助手 `_can_trade(price, is_buy, *, open_row, prev_close, volume, board)`、`_buy_cost`/`_sell_all`、`_eval_today(spec, work, today)`）；**Step 4: 运行确认通过**：`python -m pytest -q -W error tests/test_paper_core.py` → PASS。

---

## Global Constraints

- 只考虑 A 股与大陆市场；价格/均线口径默认**前复权**；`signal` 1=买 / 0=卖；timing 枚举逐字 `尾盘` / `次日开盘`；`signal_depends_on_close` 必填。
- 成本默认不可调低：`bubble.cost.DEFAULT_PARAMS`（佣金 3‰ 最低 5 元双向、印花税 0.5‰ 卖出、过户费 0.01‰ 双向、滑点 0.1% 双向）。
- 撮合约束：整手 100 股、T+1（买入当日不可卖）、停牌（volume<=0/NaN）不成交、涨跌停不成交（`engine.LIMIT_THRESHOLDS`：main 0.097 / ST 0.05 / 创业板 0.20 / 科创板 0.20）、未成交委托当日作废不顺延。**纸面账本买入按"含买入成本后现金不为负"的最大整手**（与 `engine._buy` 可能差 1 手）。
- 场景判定（用户已确认）：A=`market_close > ma(market_close, 5)`；B=`up_count >= 1800`；C=`limit_down_count < 15`；**B/C 均按 15:00 收盘口径（收盘价）统计**——用户 2026-12-21 指示：A 股已全面盘后交易且本地日线无 14:50 数据，回测/模拟盘统一按收盘价计算，原教材"尾盘 14:50 判断能见度"延后到 15:00 收盘判断（`stages/尾盘绝技.json` 原文不动）；D=非"此前连续 K=5 个交易日收盘都在 MA5 下方、今日第一次收盘站上 MA5"。**牛市=A∧B∧C∧D；震荡市=A∧B∧¬C（只满足 A、B 两条）；其余全是熊市；预热不足=数据不足**。不设滞回；长线不套用短线牛熊。场景规则不用 `total`，不改 `signal.ALLOWED_COLUMNS`。
- 默认映射：每账本独立 `stage_map`：`bull=stages/尾盘绝技.signal.json`，`oscillation/bear/insufficient=null`（空仓=只禁新开仓）。**空仓/场景切换不产生卖单**；持仓只由建仓时登记的 `owner_spec` 的 `exit`/`stop_loss`/`take_profit_condition` 管理（属交易方法，不是风控）。
- 晋级（用户已确认，参照邢不行 class7 指标）：`trading_days>=60`、完整平仓≥5 笔、总收益>0、年化收益>同期上证指数年化、最大回撤≤15%、年化收益/最大回撤≥1、无未处理错误事件、必须 `promote` 命令 + `--confirm` 人工确认；**晋级=复制快照+冻结原账本**，绝不自动晋级。
- 账本：`data/paper/{unvalidated,validated,pending_live}/<book_id>/` 相互隔离；`pending_live` 不运行；冻结（`promoted_at` 非空）账本不运行。当日数据缺失/覆盖不足 = 硬失败（返回 2、不落盘、不推进 `last_run_date`）。
- **不改动** `bubble/data.py`、`bubble/adjust.py`、`bubble/stage.py`、`bubble/formula.py`、`bubble/cost.py`、`bubble/main.py` 六个受保护模块；既有 556 项测试断言一个都不能改；不得改 `signal.ALLOWED_COLUMNS`/`ALLOWED_FUNCTIONS` 的既有断言。需要用的私有助手可只读调用（`bubble.main._infer_board`）。
- 所有文件只写在 `C:/Users/July Workshop/Desktop/Target/Bubble V0.1` 内；**不做 git commit**；每任务完成由控制器追加台账。文本 UTF-8。测试离线，不联网；不写真实 `data/paper` / `data/derived/breadth_online.csv`（用 `tmp_path`）。
- 日期对外格式 `YYYY-MM-DD`（CSV/JSON），CLI 参数接受 `YYYYMMDD` 与 `YYYY-MM-DD`。

