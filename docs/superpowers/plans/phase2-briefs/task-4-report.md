# Task 4 报告 — 纸面账本纯函数内核 `bubble/paper.py`（数据类 + `step_paper_day`）

日期：2026-12-21　状态：**DONE**

## 一、实现内容

新建两个文件（未改动任何既有文件；未执行任何 git 操作；未写真实 `data/paper`）：

1. `bubble/paper.py`（1304 行，含中文模块文档与版本记录）
2. `tests/test_paper_core.py`（1658 行 / 21 个测试函数）

只写了纯函数内核（数据类 + `step_paper_day` 及其内部助手），**没有**写文件读写 / CLI / `init_book|run_book|status_book|promote_book`（留给 Task 6 追加到同一文件）。

### 对外接口（与 brief 完全一致）

- `STATUSES = ("unvalidated", "validated", "pending_live")`；`PROJECT_ROOT = Path(__file__).resolve().parent.parent`；`PAPER_ROOT = PROJECT_ROOT / "data" / "paper"`。
- `BookConfig`（frozen dataclass）：字段与顺序同 brief（`book_id, status, code, index_code, spec_path, initial_capital, stage_map, scenario_config, promotion, created_date, last_run_date=None, trading_days=0, promoted_at=None`）。构造即校验：`status ∈ STATUSES`、非空字符串字段、`initial_capital` 有限正数（规范化为 float）、`stage_map` 为 Mapping 且值是非空 str/None（存为副本，外部改原 dict 不影响账本）、`scenario_config` 须 `ScenarioConfig`、`promotion` 须 `PromotionConfig`、`trading_days` 非负 int（拒绝 bool）。
- `PaperState`（可变 dataclass）：字段与默认值同 brief（`cash, shares=0, buy_date=None, owner_spec=None, pending_order=None, scenario=None, previous_scenario=None, streak=0, latch=False`）。
- `DayData`（frozen dataclass）：`trade_date, stock, index, breadth`。
- `StepOutput`（dataclass）：`state, trades, orders, events, equity_row`。
- `step_paper_day(book, state, day, specs) -> StepOutput`：纯函数，返回**新的** `PaperState`，绝不修改入参（state / pending_order / 三张帧 / specs 均只读）。

### 内部助手（brief 要求 + 额外）

- `_can_trade(price, is_buy, *, prev_close=None, volume=None, board=None, open_row=None)`：镜像 `engine._can_trade`——停牌（volume 缺失/NaN/<=0）先返回 `False`；成交价 NaN/非有限/<=0 → `ValueError`；前收 NaN/非有限/<=0 → `ValueError`；买入可成交 ⇔ `price < prev*(1+thr)`，卖出 ⇔ `price > prev*(1-thr)`；`thr` 取 `LIMIT_THRESHOLDS[board]`，未知 board/None 回落 `main`；`open_row` 可选（Mapping 或带属性对象）用于补齐 `prev_close/volume/board`。
- `_buy_cost(cash, price) -> (shares, cost)`：满足 `shares*price + trade_cost({"side":"buy","price":price,"shares":shares})["total"] <= cash` 的最大整手（100 的倍数，>=100）；用"含比例成本上界 + 向下/向上微调"避免大资金逐手循环；买不起 1 手返回 `(0, 0.0)`。
- `_sell_all(price, shares) -> (net_proceeds, cost)`：`cost = trade_cost({"side":"sell",...})["total"]`，净回款 `shares*price - cost`。
- `_eval_today(spec, work, today, *, spec_path=None) -> _SpecEval`：逐条求值 `entry`/`exit`/`stop_loss`/`take_profit_condition`（`signal.evaluate_expression`，取今日=工作帧末行；NaN/NA/None → `ValueError` 点名表达式与日期）及 `take_profit_price`/`stop_loss_price` 数值表达式（今日值为 NaN/非有限/<=0/非数值 dtype → `ValueError` 点名表达式与日期）。
- `_prepare_frame` / `_prepare_stock`：帧校验、日期解析（拒绝数值/布尔/时区/NaT）、定位唯一 `trade_date` 行、过滤 `<= trade_date`、升序排序、重复日期检查；`_validate_state`、`_validate_pending_order`、`_validate_specs`、`_lookup_spec` 等。

### 逐日处理次序（按控制器裁定实现）

1. **入参校验**：`book/state/day/specs` 类型与字段、三帧必需列与日期行、`pending_order` 形状与 `order_date < today`（必须是日期字符串，否则 `ValueError`）。`today = pd.Timestamp(day.trade_date)` 规范化为 ns 级无时区 Timestamp。
2. **开盘撮合 `pending_order`**（若有）：
   - 买入：`_can_trade(open, is_buy=True, ...)` 不通过 → `expired/limit_up_or_suspended`；否则 `_buy_cost` 得最大整手，不足 1 手 → `expired/cash_insufficient`；成交则 `cash = cash - (shares*price + cost)`（严格 >= 0）、`shares/buy_date=today_str/owner_spec=pending["spec_path"]`，生成 `order_filled` + `trade` 事件与 `trades`/`orders` 行。
   - 卖出：先判 T+1（`shares<=0` 或 `buy_date` 不早于今日 → `expired/t_plus_one`）；再判 `_can_trade(open, is_buy=False, ...)` 不通过 → `expired/limit_up_or_suspended`；成交则全部卖出 `cash += shares*price - cost`，清空 `shares=0/buy_date=None/owner_spec=None`。
   - 无论成交与否都清空 `pending_order`（不顺延）并追加一行 `orders`；`orders` 行键严格为 `order_date, exec_date, side, shares, status, reason`。
3. **场景判定**：先对 index/breadth 做 `<= today` 升序副本再调 `evaluate_scenario_frame(index_f, breadth_f, book.scenario_config)`，取 `trade_date` 行；`state == "insufficient"` → `stage_path=None`，否则 `book.stage_map.get(state)`。
4. **工作帧**：stock（date/open/high/low/close/volume/prev_close/board）left merge index 的 `market_close` 与 breadth 的 `up_count/limit_down_count`（on date，升序，末行 = 今日，含 `signal.ALLOWED_COLUMNS` 全部 9 列）。stage spec 求值（stage 非 None 时）；持仓时求值 `owner_spec`（与 stage 同路径则复用结果）。
5. **盘中止盈/止损**：仅 `shares>0` 且 `buy_date < today`。止损优先：`sl_price` 非 None 且 `low <= sl_price` → `fill = min(open, sl_price)`；`_can_trade(fill, sell)` 通过则全卖、记 `latch=True`、trade reason `stop_loss_price`、事件 `intrabar_exit kind="stop_loss"`；被拦截则**不再**尝试止盈（镜像引擎）。否则 `tp_price` 非 None 且 `high >= tp_price` → `fill = max(open, tp_price)`，同理 reason `take_profit_price`、kind `"take_profit"`。盘中成交额外追加 `trade` 事件；不产生 `orders` 行。
6. **收盘盯市**：`market_value = shares*close`，`equity = cash + market_value`；`equity_row` 键严格为 `date, cash, market_value, equity, index_close, scenario, stage`（`stage` 为 `stage_path or ""`，日期 `YYYY-MM-DD`）。
7. **生成次日委托**（至多一笔）：持仓 → `owner_spec` 的 `exit` 真 → `"exit"`；否则 `stop_loss` 真 → `"stop_loss"`；否则 `take_profit_condition` 真 → `"take_profit"`；否则无。空仓 → stage 非 None 且 `entry` 全真且未 latch → `buy`（`spec_path=stage`）。`latch` 解除：`latch` 且（stage 为 None 或 stage 的 entry 不全真）→ `False`（当日盘中止损/止盈置位且 entry 不全真则当日即清；entry 全真则保留）。生成时追加 `order_generated` 事件。
8. **场景记账**：`previous_scenario = 旧 scenario`；同态 `streak+1`、否则 `1`；旧为 None 或发生变化时发 `scenario` 事件 `{"date","type":"scenario","from","to","streak"}`。
9. **事件序列**（按处理次序）：开场 `order_filled`/`order_expired`/`trade` → `scenario` → 盘中 `intrabar_exit`/`trade` → `order_generated` → `run` → `bonus`。`run` 事件键严格为 `date, type, scenario, stage, A, B, C, D, entry_all, unevaluated_rules`（`A/B/C/D` 为原生 bool 或 None；`entry_all` 为原生 bool 或 None——空仓且 stage 为 None 时为 None；`unevaluated_rules` 汇总当日已求值 spec 的规则并去重）。`bonus` 事件键为 `date, type, bullish_engulfing, harami, harami_cross, bonus_score`（bool/int 原生类型），取自 `detect_patterns(过滤排序后的 stock 帧)` 末行（= 今日，未来行不参与）。所有输出 dict 均可 `json.dumps(..., allow_nan=False)` 往返。

### 输入校验要点

- 三帧必须为 `DataFrame`、含必需列且必需列不重名；`date` 拒绝数值/布尔 dtype、时区、NaT；`date == trade_date` 的行必须**恰好 1 行**（缺失/重复 → `ValueError` 点名帧与日期）；`< trade_date` 区间内出现重复日期同样报错；晚于 `trade_date` 的行一律忽略（不参与数值校验、场景、求值、盯市、形态）；按 date 升序在副本上处理并重置索引（输入帧索引/顺序/内容不变，乱序输入结果一致）。
- 个股 `open/high/low/close/volume/prev_close` 必须为实数数值 dtype（拒绝 bool/复数/字符串/object），统一转 float64；可选 `board` 缺省填 `"main"`，逐行值用于阈值（未知/非字符串回落主板）。今日 `close` 必须有限正数（用于盯市），否则 `ValueError` 点名日期。今日 `open/prev_close` 仅在真正调用 `_can_trade` 时校验（停牌先于价格校验返回不可交易）。
- `specs` 键为精确字符串：`stage_map` 值、`state.owner_spec`、`pending_order["spec_path"]`；缺失或值不是 `SignalSpec` → `ValueError` 点名路径。`state` 字段非法（负现金/负持股/非整数持股/`latch` 非 bool/`scenario` 非法/持仓缺 `buy_date` 或 `owner_spec`/`pending_order` 非 Mapping/负数 `streak` 等）→ `ValueError` 点名字段。
- **控制器未明说、由实现裁定的边界**（均写进模块文档）：
  - 持仓（`shares > 0`）却存在 `side=="buy"` 的 `pending_order` → `ValueError`（单一持仓账本无加仓语义，避免静默覆盖旧持仓）。
  - 卖出委托但 `shares <= 0`（或 `buy_date` 缺失）→ 与 T+1 同归 `expired / "t_plus_one"`（沿用控制器给出的三个原因码，不新造原因码）。
  - `expired` 委托行的 `shares` 记 0（实际成交股数；`filled` 行记实际成交股数）；`filled` 行 `reason` 沿用委托自身原因（`entry`/`exit`/`stop_loss`/`take_profit`），`expired` 行 `reason` 为失败原因码，并在 `order_expired` 事件里另带 `order_reason` 保留原委托原因。
  - 价格表达式（`take_profit_price`/`stop_loss_price`）：`signal.evaluate_expression` 只接受布尔结果，故只读复用 `signal._parse_expression` / `_check_columns` / `_evaluate_raw` 取数值序列，再由本模块校验（非数值 dtype、今日 NaN、非有限、<=0 均 `ValueError` 点名表达式与日期）。
  - 买入委托 `spec_path` 必须是非空且存在于 `specs` 的键（成交后即成为 `owner_spec`）；卖出委托 `spec_path` 允许为 None，非 None 时同样校验在 `specs` 中。
  - `run` 事件的 `stage`：无 stage 时为 `None`（与 `entry_all` 可空一致）；`equity_row["stage"]` 按控制器要求为 `""`。

## 二、测试（`tests/test_paper_core.py`，21 个测试函数）

纯内存合成 25 行帧，`ScenarioConfig(index_ma_window=2, breadth_up_threshold=100, limit_down_threshold=50, false_reversal_lookback_days=2)`（第 0~2 行 insufficient，第 3 行起可通过广度/指数控制牛/熊），`SignalSpec` 按 brief 的简单样例（`entry=("close > ma(close, 2)",)`、`exit=("close < ma(close, 2)",)`、`entry_timing="次日开盘"`、`signal_depends_on_close=True`；`take_profit_condition` 默认恒假以便逐用例控制，各用例按需覆盖）。

brief 指定的 8 个测试函数（名称逐字一致）及覆盖：

| 测试函数 | 覆盖点 |
|---|---|
| `test_buy_next_open_and_cash_never_negative` | T 日 entry 全真 → `pending_order.side=="buy"` 与 `order_generated`；T+1 开盘成交：`shares%100==0`、`cash>=0`、`cost==trade_cost(...)["total"]`、`cash==initial-shares*price-cost`、再多 1 手（含成本）买不起、`trades/orders` 键严格集合、`owner_spec/buy_date`、`order_filled`/`trade` 事件 |
| `test_limit_up_blocks_buy_and_expires` | T+1 开盘 == 前收*(1+9.7%) 边界 → `expired/limit_up_or_suspended`、无成交、无顺延（第 6 日不执行昨日买单，仅按新信号生成新委托） |
| `test_t_plus_one_and_sell_next_open` | 买入当日 exit 已真也不当日卖 → 生成 T+2 卖单（`reason="exit"`）；T+2 开盘全卖、`shares==0`、`buy_date/owner_spec=None`、现金与卖成本核对、`orders` 行核对 |
| `test_scenario_bear_does_not_force_sell_but_blocks_new_buy` | 持仓中第 3 日起广度转弱切熊：不生成卖单、继续持有、`run` 事件 `stage=None/entry_all=None`；熊市空仓日 entry 表达式为真也不生成买单；直到 owner `stop_loss`（close<ma2）为真才生成卖单并在次日成交；第 5 日发 `scenario` 切换事件、之后连续熊市 `streak` 递增且无切换事件 |
| `test_intrabar_stop_loss_priority_and_latch` | 买入当日（T+1）即使 low<=sl 且 high>=tp 也不触发；次日两者皆触发 → 按 `min(open, sl)` 卖出、reason `stop_loss_price`、`intrabar_exit kind="stop_loss"`、`latch=True`；此后 entry 全真两日不买且 latch 保持；entry 不全真日解除；再全真日生成买单 |
| `test_suspended_and_limit_down_block_sell` | volume=0（停牌）与开盘 9.0 <= 10.0*(1-9.7%)（跌停）分别使卖单 `expired/limit_up_or_suspended`，持仓/现金/owner 不变；对照正常开盘成交 |
| `test_board_thresholds` | 缺省 board 列按主板；main 9.7% 边界（买入 `prev*(1+0.097)` 拦截、+6% 成交；卖出 `prev*(1-0.097)` 拦截、9.5 成交）；ST 5%（+5%/+6% 拦截、+4% 成交；-5% 拦截，9.5 对 main 可卖对 ST 拦截）；创业板/科创板 20% |
| `test_events_contain_run_rules_and_bonus` | `run` 事件键严格集合、A/B/C/D 原生 True、`stage`、`entry_all=True`、`unevaluated_rules` 列表；`bonus` 事件键严格集合、阳包阴 True/孕线 False/`bonus_score==1`（int）；首次 `scenario` 事件 from None→bull streak 1；`equity_row` 键与值；全部输出 `json.dumps(..., allow_nan=False)` 往返相等 |

额外 13 个测试函数（控制器要求补齐 + 边界/校验）：

- `test_module_constants_and_dataclasses`：常量、frozen 不可变、`stage_map` 副本、`BookConfig`/`PaperState` 校验。
- `test_insufficient_scenario_has_no_stage_and_null_conditions`：insufficient 日 `stage=None`、`entry_all=None`、`A=True/B=True/C=True/D=None`（pd.NA→None）、`equity_row.stage==""`；即使 `stage_map["insufficient"]` 配了 spec 也按空仓。
- `test_inputs_not_mutated_and_future_rows_ignored`：含未来行的完整帧 vs 截断帧输出完全一致（state/trades/orders/events/equity_row）；未来最后一行构造阳包阴而今日无形态 → `bonus` 取今日；乱序输入同样结果；输入三帧与输入 state（含 `pending_order` 字典）均未被修改。
- `test_order_date_must_be_before_today`：`order_date` 等于/晚于今日、非字符串（date/int/None/""）→ ValueError；非法 `side`/空 `reason`/买入缺 `spec_path` → ValueError。
- `test_missing_or_duplicate_trade_date_row_raises`：三帧各自缺当日行、各自当日重复行 → ValueError 点名帧与日期；历史区间重复日期亦报错。
- `test_missing_spec_key_raises_naming_path`：stage_map 缺失、owner_spec 缺失、pending 买/卖 spec_path 缺失、specs 值非 SignalSpec → ValueError 点名路径。
- `test_price_expression_nan_or_non_numeric_raises`：`ma(close,5)*0.9` 今日 NaN → ValueError 点名表达式与日期；价格表达式返回 bool → ValueError；entry 引用 `total` → ValueError 点名列。
- `test_sell_reason_priority_exit_then_stop_then_take_profit`：exit > stop_loss > take_profit 优先级及全假不生成。
- `test_sell_t_plus_one_and_cash_insufficient_and_bad_state`：卖单 T+1 → `expired/t_plus_one`；现金 500 买不起 1 手 → `expired/cash_insufficient`；持仓中却有买单 → ValueError。
- `test_intrabar_stop_blocked_skips_take_profit_and_take_profit_fills`：跌停开盘且 low<=sl、high>=tp → 止损触发但被拦截，当日不再尝试止盈（无成交）；对照未触止损时止盈按 `max(open, tp)` 成交、kind `take_profit`、latch 保留。
- `test_scenario_streak_and_change_events`：bull→bull（无事件、streak=2）→bear（切换 from bull、streak=1）→bull（from bear、streak=1）→bull（无事件、streak=2），`previous_scenario` 正确。
- `test_frame_and_state_validation_errors`：非 DataFrame/非 Mapping、缺必需列、非数值/布尔列、数值型 date、今日 close NaN、9 种非法 state 字段、非法 trade_date。
- `test_can_trade_price_and_prev_close_validation`：成交价 NaN、前收 NaN → ValueError；停牌（volume=0）先于价格校验只返回不可交易 → expired；`_can_trade` 直接校验各阈值与 `open_row` 补齐。

## 三、TDD 证据

### RED（无实现时聚焦测试失败）

```
$ mv bubble/paper.py bubble/_paper_hold.tmp && python -m pytest -q -W error tests/test_paper_core.py ; mv bubble/_paper_hold.tmp bubble/paper.py
=================================== ERRORS ====================================
__________________ ERROR collecting tests/test_paper_core.py __________________
ImportError while importing test module 'C:\Users\July Workshop\Desktop\Target\Bubble V0.1\tests\test_paper_core.py'.
...
tests\test_paper_core.py:19: in <module>
    from bubble.paper import (
E   ModuleNotFoundError: No module named 'bubble.paper'
=========================== short test summary info ============================
ERROR tests/test_paper_core.py
!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 1.03s
```

（说明：RED 通过临时移开实现文件复现"先写测试、实现缺失 → 收集失败"的失败态；随后立即还原 `bubble/paper.py`。）

### GREEN（聚焦测试）

```
$ python -m pytest -q -W error tests/test_paper_core.py
.....................                                                    [100%]
21 passed in 1.67s
```

### 全量

```
$ python -m pytest -q -W error tests
........................................................................ [ 50%]
........................................................................ [ 58%]
........................................................................ [ 66%]
........................................................................ [ 75%]
........................................................................ [ 83%]
........................................................................ [ 91%]
......................................................................   [100%]
862 passed in 16.29s
```

基线 841 + 新增 21 = 862，既有测试零改动、全部通过，`-W error` 下无告警。

### 额外探针（非落盘测试）

用 16 行合成数据对比 `step_paper_day`（第 3~15 日逐日推进）与 `evaluate_signals` + `run_backtest`（`make_cost_hook(DEFAULT_PARAMS)`）：4 笔成交的日期/方向/价格逐笔一致（买入 2024-01-08 @10.3、卖出 2024-01-11 @10.4、买入 2024-01-16 @10.2、卖出 2024-01-22 @11.0）；股数因纸面账本"含买入成本最大整手"而少 1 手（9600 vs 引擎 9700，引擎现金被成本打成 -246.45 而纸面账本现金始终 >= 0）——与 brief "对账测试选不受该边界影响的样本（如起始价 12.10）"一致，供 Task 7 参考。

## 四、改动文件

| 文件 | 动作 |
|---|---|
| `bubble/paper.py` | **新建**（纯函数内核：数据类 + `step_paper_day` + 内部助手；无 IO/CLI） |
| `tests/test_paper_core.py` | **新建**（21 个测试函数，纯内存离线） |
| `docs/superpowers/plans/phase2-briefs/task-4-report.md` | **新建**（本报告） |

未修改任何既有源码/测试/配置；未执行 git 命令；未写入 `data/paper` 或 `data/derived`。

## 五、自审与说明

1. **与 brief/控制器逐条对照**：数据类字段与默认值、`step_paper_day` 签名、8 个测试函数名逐字一致；次序 ①~⑧ 与控制器裁定一致；`trades` 行键 `date, side, price, shares, cost, reason`（date 为 `YYYY-MM-DD` 字符串）、`orders` 行键 `order_date, exec_date, side, shares, status, reason`、`equity_row` 键与顺序、`run`/`bonus`/`scenario` 事件键严格按裁定；`StepOutput.state` 为新对象。
2. **复用而非重写**：撮合约束直接调用 `engine.LIMIT_THRESHOLDS`、成本调用 `cost.trade_cost` + `DEFAULT_PARAMS`、场景调用 `scenario.evaluate_scenario_frame`、形态调用 `patterns.detect_patterns`、条件求值调用 `signal.evaluate_expression`；`PromotionConfig` 从 `bubble.promotion` 导入（未重定义）。仅对 `signal` 的表达式解析/求值私有助手做了**只读**调用（因公开 `evaluate_expression` 只接受布尔结果，价格表达式需要原始数值序列）。未改动任何受保护模块。
3. **未来行**：`detect_patterns` 施加在"过滤到 `<= trade_date` 且升序"的 stock 副本上（而非原始 `day.stock`），因此控制器所说"`detect_patterns(day.stock)` 末行"在"帧恰以 `trade_date` 结尾"时等价，在含未来行时取到的是今日形态（已由测试证明未来最后一行阳包阴不会污染今日 bonus）；如需改为对原始帧调用请告知。
4. **歧义点的裁定**（详见第一节列表）：`expired` 委托行 `shares=0`；持仓中有买单 → `ValueError`；空仓卖单 → `expired/t_plus_one`；`run` 事件 `stage` 无阶段时为 `None`；价格表达式额外拒绝非有限/非正数（镜像引擎对非正挂单价的拒绝）；`_can_trade` 增加了可选 `open_row` 以兼容 brief 列出的助手形态。
5. **Task 6 衔接**：模块文档已标明当前只含纯函数内核，Task 6 可在其后追加 IO/CLI；`BookConfig` 为 frozen+dict 副本、字段名与 brief 一致，便于 `asdict`/`BookConfig(**data)` 往返；`BookConfig.last_run_date`/`promoted_at` 严格要求 `None` 或非空字符串（若 Task 6 的 `load_book` 需要宽容空串请在 Task 6 侧归一化）。
6. **无遗留风险项**：全量 `-W error` 通过；测试不联网、不写真实账本目录。

---

## 六、Fix Round 1（2026-12-21）—— Critical：`_bool_today` 缺失/预热校验为死代码

### 审查问题

`bubble/paper.py` 的 `_bool_today` 依赖 `signal.evaluate_expression` 的返回值判 NaN：但 `signal._apply_compare` 会把 NaN 比较强制为 `False` 并返回非空 numpy bool，`value` 永远不缺值，原 `_is_missing(value)` 分支是死代码。实测今日 `high=NaN` + `entry=("high > ma(high, 2)",)`、或仅 5 行历史 + `entry=("close > ma(close, 20)",)` 都被静默当作条件不成立（`entry_all=False` 不报错）；`exit` / `stop_loss` / `take_profit_condition` 同样受影响，可能吞掉止损/离场条件，违反 brief ④"今日行结果 NaN → `ValueError`"与全局 NaN 硬失败口径。

### 修复内容（仅此问题及其测试，不扩大范围）

1. `bubble/paper.py:632` `_bool_today(expr, columns, today_str, *, dates=None)`：求值前先做缺失与预热校验，不再依赖 NaN 比较结果。
   - `parsed = signal._parse_expression(expr)`、`signal._check_columns(parsed, columns)`（只读复用 signal 私有助手，与 `_price_today` 同法），取 `lookback = parsed.lookback` 与 `required_columns = signal._required_columns(parsed, columns)`（含 `amplitude_target` 内部引用的 open/high/low/volume/prev_close/close）。
   - **预热校验**：所需尾部窗口 = 今日及之前共 `lookback + 1` 行（`lookback` 行预热 + 今日 1 行，与 `evaluate_signals` 的 warmup 口径一致）；工作帧行数不足 → `ValueError`，消息点名表达式、今日日期、所需/实际行数与引用列（如 `表达式 'close > ma(close, 20)' 预热不足（今日 2024-01-08）：至少需要 21 行历史（lookback=20 行 + 今日 1 行），实际仅 5 行；引用列 ['close']`）。
   - **缺失校验**：每个被引用列在尾部窗口（`series.iloc[n_rows - needed_rows:]`）内任一行为 NaN/NA → `ValueError`，消息点名表达式、列与首个缺失日期（`dates=work["date"]` 给出时精确到该交易日，否则为今日；如 `表达式 'high > ma(high, 2)' 引用的列 'high' 在 2024-01-09 缺失（NaN/NA），无法判定今日 2024-01-09 的条件`）。
   - 校验通过后仍调用 `signal.evaluate_expression` 取今日真值，保留原"结果 NaN/NA/None → `ValueError`"兜底。
2. `bubble/paper.py:730` `_eval_today`：把 `dates = work["date"]` 传给 `entry` / `exit` / `stop_loss` / `take_profit_condition` 四类布尔条件的每一次 `_bool_today` 调用（共 5 处调用点），使缺失日期可精确点名；`_price_today` 未改动（其在今日结果 NaN 时已报错，不属本次范围）。
3. `bubble/paper.py` 模块文档 ③ 段同步改为如实描述上述前置校验。
4. 未改动任何其他模块、接口、事件/台账口径；`step_paper_day` 签名与输出结构不变。

### 新增/调整的测试（`tests/test_paper_core.py`）

- 新增 `test_bool_expression_today_nan_raises`（`tests/test_paper_core.py:1259`）：
  - (a) 今日 `high=NaN` + `entry=("high > ma(high, 2)",)` → `ValueError`，消息含表达式、`列 'high'`、今日日期；
  - (b) 持仓中 `owner_spec` 的 `stop_loss=("low < ma(low, 2)",)` 且今日 `low=NaN` → `ValueError`，消息含表达式、`列 'low'`、今日日期（证明不会吞掉止损条件）；
  - (c) 今日 high 正常但 lookback 尾部窗口内（昨日第 4 行）`high=NaN` → `ValueError` 并点名缺失日期为第 4 行（尾部窗口校验，不只是今日行）。
- 新增 `test_bool_expression_insufficient_warmup_raises`（`tests/test_paper_core.py:1314`）：
  - 仅 5 行历史 + `entry=("close > ma(close, 20)",)` → `ValueError`（预热不足，消息含表达式/`close`/今日日期）；
  - 正向对照：同一表达式在 25 行历史下正常求值，`entry_all is True` 并生成次日买单。
- **夹具最小调整**：`test_can_trade_price_and_prev_close_validation` 中"停牌先于价格校验"子用例的 `stock_susp` 原先 `open[5]=NaN` 导致默认派生的 `high[5]/low[5]` 也是 NaN；默认 `SPECS` 的 `take_profit_condition="high >= 999999"` 引用 `high`，新校验按预期对 NaN high 硬失败。为该夹具显式补 `highs=[10.0]*N_ROWS, lows=[10.0]*N_ROWS`（仍保留 `open[5]=NaN`、`prev_close[5]=NaN`、`volume[5]=0`），断言不变。其余 20 个原有测试零改动、仍通过。

### TDD 证据

#### RED（先写测试，修复前失败）

```
$ python -m pytest -q -W error tests/test_paper_core.py
..............FF......                                                   [100%]
================================== FAILURES ===================================
____________________ test_bool_expression_today_nan_raises ____________________
...
>       with pytest.raises(ValueError) as excinfo:
E       Failed: DID NOT RAISE ValueError

tests\test_paper_core.py:1274: Failed
_______________ test_bool_expression_insufficient_warmup_raises _______________
...
>       with pytest.raises(ValueError) as excinfo:
E       Failed: DID NOT RAISE ValueError

tests\test_paper_core.py:1319: Failed
=========================== short test summary info ============================
FAILED tests/test_paper_core.py::test_bool_expression_today_nan_raises - Fail...
FAILED tests/test_paper_core.py::test_bool_expression_insufficient_warmup_raises
2 failed, 21 passed in 1.75s
```

（修复代码后先跑一次，仅 `test_can_trade_price_and_prev_close_validation` 因上述 high NaN 夹具失败 → 按上文最小调整夹具。）

#### GREEN（聚焦测试）

```
$ python -m pytest -q -W error tests/test_paper_core.py
.......................                                                  [100%]
23 passed in 1.53s
```

#### 全量

```
$ python -m pytest -q -W error tests
........................................................................ [ 16%]
...
......................................................................   [100%]
864 passed in 15.72s
```

基线 841 + Task 4 原 21 + fix 新增 2 = 864，全 PASS，`-W error` 下无告警。

### 兼容性探针（非落盘测试）

- 真实 `stages/尾盘绝技.signal.json`（max lookback=35：`ma(close, 30) > shift(ma(close, 30), 5)`）+ 40 行合成数据：
  - 35 行工作帧 → `ValueError: 表达式 'ma(close, 30) > shift(ma(close, 30), 5)' 预热不足（今日 2024-02-19）：至少需要 36 行历史（lookback=35 行 + 今日 1 行），实际仅 35 行；引用列 ['close']`；
  - 36 行工作帧（= Task 6/7 的"预热 35 天 + 第 1 个待跑日"）→ 正常求值（含 `amplitude_target(7, 1.5)` 的 `take_profit_condition`/`take_profit_price` 与 `prev_close`），不报错。
- 说明：`needed_rows = lookback + 1` 是保守口径（对纯 `ma` 比数学最小行数多 1 行，与 `required_lookback` 的"预热行数 + 今日"约定一致，并同时覆盖 `shift(x, n)` 需要 n 行之前历史的情形）。

### Fix Round 1 改动文件

| 文件 | 动作 |
|---|---|
| `bubble/paper.py` | 修改：`_bool_today` 增加缺失/预热校验（`bubble/paper.py:632`）；`_eval_today` 传递 `dates`（`bubble/paper.py:730`）；模块文档 ③ 同步 |
| `tests/test_paper_core.py` | 修改：新增 `test_bool_expression_today_nan_raises`、`test_bool_expression_insufficient_warmup_raises`；`test_can_trade_price_and_prev_close_validation` 夹具补显式 high/low |
| `docs/superpowers/plans/phase2-briefs/task-4-report.md` | 追加本节 fix 报告 |

未执行 git 命令；未改动其他模块或既有断言。
