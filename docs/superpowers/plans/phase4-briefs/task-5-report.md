# Task 5 报告：Stage 4 全市场股票筛选模拟器

- **状态**：完成（实现 + 离线 TDD 用例 57 项全绿 + 真实本地数据小子集/性能冒烟通过；真实全市场 5368 只的验收运行留给 Task 8）。
- **实现者**：impl-stage4-sim（子代理）
- **时间**：2026-12-21 22:03 ~ 22:20（Asia/Shanghai）
- **工作区**：`C:\Users\July Workshop\Desktop\Target\Bubble V0.1`（非 git；未 `git init`/commit/push）
- **依据**：`docs/superpowers/plans/phase4-briefs/task-5-brief.md`、设计 `docs/superpowers/specs/2026-12-21-bubble-阶段4-构思自动化与全市场模拟-design.md` §4.2 / §6 / §7.4 / §7.5 / §8.4 / §13 / §16、Lead 2026-12-21 对 Task 5 的接口与口径补充、Task 1/3/4 报告。
- **只写 owned 文件**：
  - `bubble/stage4/simulator.py`（新增，约 1,380 行 / 57 KB）
  - `tests/test_stage4_simulator.py`（新增，约 2,416 行 / 57 个用例）
  - `docs/superpowers/plans/phase4-briefs/task-5-report.md`（本文件）
  - 未改 `expr.py`/`schema.py`/`local_data.py`/`metrics.py`/`etf.py`/`__init__.py`、旧模块、别的测试、ledger、设计、计划、真实 `data/` / `stock data/`；未联网；未写真实输出目录。

> 时间线说明（TDD 证据如实）：Lead 要求尽快落盘，测试文件先保存，随即保存实现；未在实现前单独执行一次完整 RED 收集（首次 pytest 在实现已落盘后执行）。首次运行 `-x`：1 passed / 1 failed（实现漏计 `counts["sells"]`，已修复）；随后全量运行 43 passed / 7 failed（均为测试期望/忘了覆盖默认止盈 `entry_price*2.0` 的笔误，逐项修正）；之后 50 passed；补充边界后 57 passed。实现层由测试抓到的真实 bug 只有 `sells` 计数 1 处；后续为稳健性把整手预算容差从 `(k+1)*eps` 收紧为「target 上限 + 累计浮点超出量用于现金容差」（不改变任何已有测试行为）。

---

## 1. 公共接口

`bubble/stage4/simulator.py`（`__all__ = ["SimulationResult", "run_stock_simulation"]`，与 brief 精确一致）：

```python
@dataclass
class SimulationResult:
    summary: dict[str, Any]
    daily: pd.DataFrame
    trades: pd.DataFrame
    candidates: pd.DataFrame
    positions: pd.DataFrame

def run_stock_simulation(
    stage: StageSpec,
    *,
    start: str,
    end: str,
    initial_capital: float = 100_000.0,
    codes: Sequence[str] | None = None,
    data_dir: str | Path = STOCK_DATA_DIR,
    index_path: str | Path = DEFAULT_INDEX_PATH,
    breadth_path: str | Path = DEFAULT_BREADTH_PATH,
    strict_nonfinite: bool = False,
) -> SimulationResult
```

- 错误全部为 `ValueError`（`StageValidationError` 不在本模块）：`stage` 不是 `StageSpec`、`initial_capital` 非有限/≤0/bool/非数值、`start`/`end`/`codes` 非法或数据缺失/损坏（`load_local_market`/`load_stock` 抛出的 `ValueError` 直接传播）、表达式原始缺失/非法（expr 抛出的 `ValueError` 前置 `股票 <code>：` 上下文）、`strict_nonfinite=True` 且存在非有限事件。
- 不写任何文件、不联网、不修改输入 `stage` / 数据目录。

---

## 2. 输出表与 summary schema（Task 6 消费用）

### 2.1 表列（顺序固定；空表也保留列与 dtype）

| 表 | 列 | dtype 要点 |
|---|---|---|
| `daily` | `date, cash, market_value, equity, positions_count` | `date` datetime64[ns]；cash/market_value/equity float64；positions_count int64 |
| `trades` | `date, code, side, price, shares, cost, reason, entry_price, holding_days, pattern_score, rank, target_amount` | date datetime64；price/cost/entry_price/target_amount float64；shares/holding_days/pattern_score/rank int64 |
| `candidates` | `date, code, bullish_engulfing, harami, harami_cross, bonus_score, rank, selected, reason, target_amount` | date datetime64；三个形态列与 selected bool；bonus_score/rank int64；target_amount float64 |
| `positions` | `code, shares, entry_date, entry_price, last_close, market_value, holding_days` | entry_date datetime64；shares/holding_days int64；价格列 float64 |

- `daily`：**每个市场交易日一行**（区间内 `market.calendar`）；`cash` 为当日全部买卖后的现金；`market_value = Σ shares × last_close`（停牌/数据终止用最后可用 qfq 收盘）；`equity = cash + market_value`；`positions_count = len(当日收盘后持仓)`。
- `trades`：
  - 买入行：`side="buy"`, `price=成交价(T 日收盘)`, `reason="entry"`（**买入 reason 固定为 `"entry"`**）, `entry_price=price`, `holding_days=0`, `pattern_score=当日候选 bonus_score`, `rank=候选排序名次`, `target_amount=当日 C/k`。
  - 卖出行：`side="sell"`, `price=实际成交价（日内 fill 或收盘）`, `shares=整仓股数`, `reason ∈ {"close_condition","take_profit","stop_loss"}`, `entry_price=持仓买入价`, `holding_days=卖出日评估时的有效交易日计数`, `pattern_score/rank/target_amount` **沿用建仓时的值**（便于按候选审计），`cost=卖出费用金额`。
  - `cost` 始终是**该笔费用金额**（`trade_cost(...).total`，非费率）；买入现金减少 `price*shares + cost`，卖出回款 `price*shares - cost`。
  - 行顺序：按日期；同一日内先全部卖出（按 `code` 升序），再按候选排序买入。
- `candidates`：每行 = 一个**候选**（见 §3.4 候选集合），按 `date`、`rank` 升序。`reason` 取值：
  - `selected`：被 k 规则选中且成功买入；
  - `blocked_buy`：被选中但执行时被拦（正常情况下候选已过滤退市/涨停，故通常不出现；`selected` 仍为 True）；
  - `unaffordable`：一手总成本 > C（`rank` 仍为排序名次；`selected=False`, `target_amount=0.0`）；
  - `not_selected_score`：可负担但未进入前 k（`selected=False`, `target_amount=0.0`）。
  - `rank` = **全部候选按 `(bonus_score desc, 6 位数字代码 asc, 交易所前缀 asc)` 的 1 基排序名次**（ affordability 过滤不重排名；详见 §4.1）。
- `positions`：**期末仍未平仓**的持仓，按 `code` 升序；`entry_date` 为买入日；`last_close` 为最后可用有效 qfq 收盘；`market_value = shares*last_close`；`holding_days` = 买入日 0 起、其后有效交易日数（截至最后有效 bar；停牌/数据终止不计）。
- 所有日期为 `datetime64[ns]`（零点）；summary 中日期为 ISO 字符串 `YYYY-MM-DD`。

### 2.2 `summary` 键

```
stage_id, stage_name, start_date, end_date, initial_capital,
metrics, yearly, trade_stats, counts, data_summary, warnings,
strict_nonfinite, nonfinite_examples, nonfinite_by_rule
```

- `start_date` / `end_date`：**实际首/末市场交易日**（区间内 `calendar[0]/calendar[-1]`；若请求边界为非交易日则自然偏移，与 metrics 的 `start_date/end_date` 一致）。
- `metrics` = `performance_metrics(daily, initial_capital)`（含 initial 基线，Task 4 口径）；`yearly` = `yearly_performance(daily, initial_capital)`；`trade_stats` = `round_trip_stats(trades)`（FIFO 完整往返；`cost` 为费用金额）。
- `counts`（恰好这些键，值均为 Python `int`、≥0）：
  `candidates_total, buys, sells, selected, skipped_unaffordable, skipped_not_selected, blocked_closes, blocked_take_profits, blocked_stops, blocked_buys, nonfinite_events`。
  - `candidates_total = len(candidates)`（= 进入候选集合的股票-日数，见 §3.4）；
  - `selected` = 被 k 规则选中的候选数（含 `blocked_buy`）；`buys = selected - blocked_buys` = 实际买入笔数；`sells` = 实际卖出笔数；
  - `skipped_unaffordable` = reason=`unaffordable` 数；`skipped_not_selected` = reason=`not_selected_score` 数；
  - 恒等式：`candidates_total = selected + skipped_unaffordable + skipped_not_selected`（`blocked_buy` 属于 selected）。
  - `blocked_closes/take_profits/stops` = 已触发但被跌停/成交价非法阻断的次数（不穿透）；`blocked_buys` = 执行时被拦的已选中买入数（候选预筛后通常为 0）。
  - `nonfinite_events` = eligible 规则-股票-日 的算术非有限事件总数（见 §4.4）。
- `nonfinite_by_rule`：按规则字段计数的 dict；字段名固定为 `open_condition[i]`、`buy_condition[i]`、`close_condition.price`、`take_profit.price`、`stop_loss[i]`，全部规则都出现（无事件为 0）。
- `nonfinite_examples`：按 `(date, code, rule 顺序, expr)` 排序的最早最多 20 条 `{"date","code","field","expr"}`；`field` 同 `nonfinite_by_rule` 的键。
- `strict_nonfinite`：bool（输入的 bool 化）。
- `data_summary`：
  - `stocks_in_universe`（`len(market.codes)`；`codes` 子集时为子集大小）、`stocks_simulated`（区间内有有效行并参与信号/交易的股票数）、`stocks_skipped_empty`（`load_stock` 返回空：全停牌）、`stocks_skipped_no_data_in_range`（非空但截到 `end` 后为空/区间内无行）；
  - `trading_days`、`start_date`、`end_date`、`require_index`、`require_breadth`；
  - `qfq_note`（本地链式前复权近似说明）、`kline_score_note`（K 线分仅排序、未验证）、`breadth_note`（require_breadth 时为旧固定阈值口径提示，否则 `None`）、`constraints_note`（成交/成本/限制说明）；
  - `end_positions_count`、`end_positions_without_recent_bar`（期末持有但最后有效 bar 早于最后交易日的 code 列表，按 code 升序）。
- `warnings`：list[str]，按固定顺序追加：非有限事件、被阻断退出、被阻断买入、期末无新行情持仓、空/无区间数据跳过、广度旧口径（require_breadth 时）。无异常且未用广度时为空 list（测试锁定）。
- **summary JSON 严格安全**：测试递归检查无 NaN/Inf/非 JSON 类型，并 `json.dumps(summary, allow_nan=False)`。

---

## 3. 精确算法与执行顺序

### 3.1 装配 / 需求推断 / 预热

1. 校验 `stage` 类型与 `initial_capital`。
2. `required_ext = union(expr.required_columns for open,buy,stop,close.price,take_profit.price) ∩ {market_close, up_count, limit_down_count}`；`require_index = market_close ∈ required_ext`；`require_breadth = {up_count, limit_down_count} ∩ required_ext ≠ ∅`。**只**引用个股/price 列时不读取/不要求指数与广度（测试覆盖：缺文件也能跑；仅 stop_loss 引用市场/广度列也会要求，union 含退出规则）。
3. `market = load_local_market(start=start, end=end, data_dir=..., codes=..., index_path=..., breadth_path=..., require_index=..., require_breadth=...)`；`calendar = market.calendar`（区间内市场交易日并集，非空；覆盖边界/交叉校验由数据层完成）。
4. **外部列 start 前预热**（见 §4.3）：若引用外部列，读取 `index_path`/`breadth_path` 中 `< calendar[0]` 的行，与 `market.index` / `market.breadth`（区间内校验后的行）拼成按日期的完整 float64 Series；不重新校验/不替代区间内数据层结果。
5. **逐只股票（`market.codes` 顺序）只调用一次 `market.load_stock(code)`**（全历史 qfq）：
   - 空 → `stocks_skipped_empty += 1`，跳过；
   - 截取 `date <= calendar[-1]`（end 之后全部丢弃，不参与求值/非有限/形态/交易）；截后空或区间内无行 → `stocks_skipped_no_data_in_range += 1`，跳过；
   - 计算区间内行：`cal_rows`（完整前缀行下标）。区间内行必然是完整前缀的连续后缀（截到 end、区间为并集），存 `first_cal_row` 与 `cal_positions`（日历下标 int32）；
   - 取 raw 列 `open/high/low/close/prev_close/volume/amount`、`limit_threshold`、`delisting`（数据层逐行给出）；
   - 若引用外部列：把外部 Series 按本股日期 `reindex` 成完整前缀 float64 数组（缺行为 NaN）；
   - 对 `open_condition`、`buy_condition` 逐表达式在完整前缀上求值：
     - 表达式不含外部列 → 从行 0 起求值（完整预热）；
     - 含外部列 → 从 `ext_start` 起求值，`ext_start = 最后一个外部列缺失/非有限行 + 1`（一般 0；文件无 start 前历史时为首个可用外部行）。`ext_start > first_cal_row` 视为外部数据在区间内缺失 → `ValueError`（数据层通常已拦住）；
     - 日历行映射 `ev_idx = cal_rows - base`，取 `values` / `nonfinite`；`entry_pass &= values`（open 与 buy 全部 AND）；
     - **entry 非有限**：对该表达式在日历行中 `nonfinite==True` 的每个 ready 行计数（每股票-规则-日 1 次；含已持仓股票，因 entry 规则在所有 ready 行上评估），示例取 `cal_positions` 对应的日历日；不触发（expr 已置 values=False）。
   - **候选预计算**（仅 `entry_pass` 为真的日历行）：`rows = first_cal_row + signal_rel`；排除 `delisting` 行与**收盘涨停**行（`close >= prev_close*(1+limit_threshold)`，`prev_close` 用 qfq 数值、首行也可用；`prev_close` 非有限/≤0 时不视为涨停）；对 `frame[["open","high","low","close"]]` 调 `bubble.patterns.detect_patterns`（**基于含 start 前历史的完整前缀，含前一根 K 线**），取当日 `bullish_engulfing/harami/harami_cross/bonus_score`；把 `(code,row,price=close,bonus,3 flags)` 追加到 `day_candidates[calendar_pos]`。
   - **保留列**（控制内存）：`open,high,low,close,prev_close,limit_threshold,delisting` + 退出表达式引用的 raw 列（`volume/amount` 若 stop 使用）+ 退出表达式引用的外部列对齐数组；其余列丢弃。每只股票约 7 列 × 全前缀 ≈ 49 B/行。

> 全程只使用 `date <= end` 的股票行；`start` 前历史只作预热（indicator/pattern/prev candle），不产生区间外交易；`end` 之后的任何数据都不读入求值（测试：追加极端未来行结果完全不变）。

### 3.2 日循环顺序（T = `calendar[d]`）

状态：`cash`、`positions: dict[code, _Position]`、`sold_today: set`。

1. **已有持仓退出**（`positions` 仅含 T 之前买入的仓位；按 `code` 升序处理）：
   - 查本股当日 bar：`cal_positions` 中 `searchsorted(day_idx)`；无当日行 = 停牌 → **不评估、不交易、`last_close`/`holding_days` 不变**，跳到下一持仓；
   - 有 bar：`row = first_cal_row + rel`；`hd_today = row - entry_idx`（买入日 0，其后每有效行 +1；停牌行不存在故不计数）；更新 `last_close=close[row]`、`last_bar_idx=day_idx`、`holding_days=hd_today`；若 `hd_today <= 0` 防御性跳过（T+1；正常已有持仓恒 ≥1）；
   - 取 O/H/L/C/prev_close/threshold；
   - **1a `close_condition`**：规则求值数组按 `rel_eval = hd_today` 取值（见 §3.3）：
     - 未 ready → 视为未触发，继续下一规则；
     - ready 且 nonfinite → 计 `close_condition.price` 事件 1 次，视为**未触发**，继续下一规则；
     - ready 且 valid：`up: high>=target → fill=max(open,target)`；`down: low<=target → fill=min(open,target)`；未触发 → 继续；
     - 触发：若 `fill` 非有限/≤0 或（prev_close 有限>0 且 `fill <= prev_close*(1-threshold)`）→ `blocked_closes += 1`，**当日对该持仓不再尝试 take_profit/stop_loss**；否则按 fill 全卖，`cash += fill*shares - fee`，写卖出行（reason=`close_condition`），删仓、`sold_today.add(code)`。
   - **1b `take_profit`**（仅当 1a 未卖出且未阻断）：同 1a；阻断 → `blocked_take_profits += 1`，不穿透；成交 reason=`take_profit`。
   - **1c `stop_loss`**（仅当 1a/1b 均未触发/未阻断）：对 `stop_loss` 全部表达式求值；ready 且 nonfinite → 逐表达式计 `stop_loss[i]` 事件；ready 且 finite True → `triggered=True`（**任一真即触发**；其它表达式的 nonfinite 不阻止该真值生效）；若 triggered：`close <= prev_close*(1-threshold)`（或 close 非法）→ `blocked_stops += 1`（不成交）；否则按 `close` 全卖，reason=`stop_loss`。
   - 卖出回款立即计入 `cash`（后续同日买入可用）。
2. **候选与等权买入**：`available_cash = cash`（= C，含当日卖出回款）。
   - 从 `day_candidates[d]` 过滤：`code not in positions` 且 `code not in sold_today`（等价于「T 日开始时未持仓且当日未卖」；已持仓不加仓、当日卖出不回买）。
   - 排序 `(-bonus_score, digits, prefix_order, code)`：`digits=code[2:]`（6 位数字字典序=数字序），前缀 `sh < sz < bj`；`rank = 1..N`。
   - 一手总成本 `lot_cost_i = 100*price + trade_cost(buy,100,price).total`。
   - `affordable = [i | lot_cost_i <= C]`（严格 ≤ C；否则 reason=`unaffordable`，不参与 k）；
   - 在可负担候选（保持排序）上：`prefix_max = maximum.accumulate(lot_costs)`；从 `k=M` 降到 1，取最大 `k` 使 `prefix_max[k-1] <= C/k + 1e-9*max(1,C)`；若 `M=0` 或 k 找不到（理论不会）→ 不买。`target = C/k`；`skipped_not_selected = M-k`。
   - 按排序逐只处理所有候选（记录 candidates 表）：
     - unaffordable / affordable 但序号 > k → 记录 `unaffordable` / `not_selected_score`（selected=False, target=0）；
     - 前 k 只 → `selected += 1`；执行前复核（退市 / 收盘涨停 / 非法价 / 已持仓 / 零手）→ 任一失败：`blocked_buys += 1`，记录 `blocked_buy`（selected=True, target=C/k），**不买、不把钱分给后面的候选**；
     - 否则求最大整手数：`target_limit = target + eps`，`cash_limit = cash + day_overshoot + eps`（`eps=1e-9*max(1,C)`；`day_overshoot` 为当日此前买入因浮点边界超出 target 的累计量），`lots` 从 `min(target_limit, cash_limit)//(price*100)` 向下试直到 `total = price*shares + fee` 同时 ≤ 两上限；至少 1 手（k 已保证；若 0 → blocked_buy）。`cash = 0 if total > cash else cash-total`（只可能差 ≤ 浮点噪声）；`day_overshoot += max(0,total-target)`；
     - 建仓：`entry_price=price`（不含费）、`entry_idx=row`、`entry_date=T`、`shares`、`last_close=price`、`last_bar_idx=d`、`holding_days=0`、建仓候选的 bonus/rank/target；立即构建该持仓的退出规则求值切片（§3.3）；写 buy 行与 `selected` 候选行。
   - 目标金额不加总给后续候选、不调平、不补买；未用完现金留存。
3. **收盘盯市**：`market_value = Σ shares*last_close`（当日有 bar 的持仓已在 1 中更新 `last_close`；新买用买入价；停牌/无行保持旧值）；`equity = cash + market_value`；写 daily 行。
4. 循环结束：`strict_nonfinite` 检查（§4.4）；构建 `positions`（剩余持仓、按 code）、stale 列表、warnings；调 metrics 并生成 summary。

### 3.3 退出规则求值：持仓数组 / 占位 / 预热前缀

对每个**新持仓**（`entry_idx` = 买入日完整前缀行号），构建三条路径的求值切片（保存到持仓；卖出/离场即随持仓丢弃）：

- `entry_price_full = zeros(n)`，`[entry_idx:] = entry_price`；未持仓（`< entry_idx`）行占位 **0.0**（若 price/stop 表达式引用 `entry_price`，这些行会被 expr 标 nonfinite，但切片从 `entry_idx` 起，**不计不触发**）；
- `holding_days_full = zeros(n)`，`[entry_idx:] = arange(n-entry_idx)`（买入日=0，之后每个有效交易日 +1；随股票自身有效行推进，缺失行/停牌不存在故不计数）；全部有限；
- **price 规则**（`close_condition.price` / `take_profit.price`）：columns 传 `entry_price_full`、`open`、`prev_close` 的**完整前缀**数组（不切片输入！保留 `prev_close` lookback=1 的原始行号语义），`evaluate(..., length=n)`；输出 `values`/`nonfinite` 再按 `[entry_idx:]` 切片；`lookback=expr.lookback`、`start_index=entry_idx`。就绪判定 `start_index + rel >= lookback`。
- **stop_loss**：若表达式引用外部列，`base = ext_start_for(ext_req)`，对 `[base:]` 的列（raw/ext + `entry_price_full[base:]` + `holding_days_full[base:]`）求值，再按 `start = entry_idx-base` 切片；否则 `base=0` 完整前缀求值并按 `entry_idx` 切片。`lookback` 与 `start_index=start` 保留「先完整预热、后切片」语义。
  - 测试：`stop_loss = close < ma(close,3)*0.97`，第 3 行买入、首个可卖日依赖 index 1 的预热行 → 必须触发（`test_stop_loss_indicator_keeps_pre_entry_warmup_prefix`）；若错误地从 entry 起算预热则不会卖。
- 求值在**建仓时**完成（每持仓一次），之后每个持仓日仅按 `rel = row - entry_idx` 取下标，不做逐日全量 pandas 重算。
- 日循环里 `rel_eval = hd_today`（= row - entry_idx）；`rel_eval >= 1`（买入日不评估退出，T+1）。

### 3.4 候选集合与不计入候选项的情形

候选**只**包含同时满足：区间内有效 bar、`open_condition` 全真、`buy_condition` 全真、非 `delisting`、收盘非涨停（`close < prev_close*(1+threshold)` 或 prev_close 不可用）、T 日开始时未持仓、T 日未卖出。以下**不进入 candidates 表、也不计入 `candidates_total`**（避免污染 N/k；审计计数仅通过 `counts`/`warnings` 体现）：
- 已持仓（含当日仍持有、及买入条件仍真者）；
- 当日卖出（避免同日回买）；
- 收盘涨停（不可买）；
- 退市整理行（不新买）；
- 非有限/未 ready 导致 entry 条件为 false 的股票-日。

> brief 提到的 `candidates.reason` 示例 `already_held` 未使用：Lead 的精确候选定义把已持仓排除在候选集合之外；如 Task 6/report 需要展示「信号成立但已持有」，可另从原始信号统计，未在本表记录（见 §6 疑点）。

### 3.5 解释与计算规则摘要

- `open_condition`/`buy_condition`：列表内全部 AND（跨两个列表也 AND）；`stop_loss`：列表内 OR；`close_condition`/`take_profit` 各一条价格规则（price 表达式由 expr/schema 限定只用 `entry_price/open/prev_close` 与常量/四则；`up` 的止盈方向 schema 已限）。
- `limit_threshold` 逐行来自数据层（主板 9.7%、ST 5%、创业板 2020-08-24 前 9.7%/后 20%、科创板 20%、北交所 30%、退市整理按板块不套 ST 5%）；买入涨停判定 `close >= prev_close*(1+threshold)`；卖出跌停判定 `fill(或 close) <= prev_close*(1-threshold)`；边界含等号。`prev_close` 用 qfq 数值（首行数值直接参与拦截，expr 的 prev_close lookback 仍为 1）。
- 成交价：买入/止损=当日 qfq 收盘；`close_condition`/`take_profit`：up `max(open,target)`、down `min(open,target)`（跳空按开盘价）；触发用当日 qfq high/low。
- 整仓一次卖出；单只股票同时最多一个持仓；不加仓、不做空、不融资、不部分止盈；卖出回款当日可用；不强制期末平仓。
- 成本：`DEFAULT_PARAMS`，`trade_cost` 计算；`shares` 恒为 100 整数倍；`round_trip_stats(trades)` 的 `cost` 为费用金额。
- 期末持仓按最后有效收盘估值；股票数据在 end 前终止但持仓未卖：继续按最后收盘价计入每日 MV/equity，`holding_days` 停在最后有效 bar 对应值，列入 `positions`、`data_summary.end_positions_without_recent_bar` 与 `warnings`。

---

## 4. 关键决策、边界与歧义口径

### 4.1 `rank` 与 affordability

- `rank` 定义为**全部候选按 `(bonus_score desc, 6 位数字代码 asc, 交易所前缀 asc)` 的 1 基排序名次**（先排序、后 affordability 筛选，不重排）。`unaffordable` 候选仍保留其排序名次（如最贵高分票 rank=1、reason=unaffordable）。
- k 在**可负担子集**上按原排序取前 k（用 `prefix_max` 校验），保证贵票不阻塞当天；测试 `test_unaffordable_top_is_excluded_and_does_not_block_the_day` 锁定（A rank1 unaffordable；B rank2 selected；C rank3 not_selected_score）。
- 若 Lead/复核认为 rank 应是「可负担子集内的选择名次（1..M）」，只需在日循环里改 ranking 赋值（不影响任何交易结果）；当前按 brief「candidates sorted ...; filter ... > C」的字面顺序实现，并在报告/表语义中明确。

### 4.2 `selected` / `blocked_buys` / 候选 reason

- `selected=True` 表示进入前 k（被 k 规则选中）；`buys = selected - blocked_buys`。正常数据下 `blocked_buys=0`（候选已预筛退市/涨停），执行前的复核/零手检查只是数据异常防御：若触发，该候选 `selected=True, reason="blocked_buy", target_amount=C/k`，不买入、不把份额转给别的候选；后续候选仍按原 k 与 target 处理。
- candidates 表只记录候选集合（§3.4），因此 `already_held` 不出现；若 Task 6 报告需要「信号成立但已持有/涨停/退市被排除」的统计，需要另外回放信号（当前 summary 不提供这些计数）。

### 4.3 外部列（market_close / breadth）的 start 前预热（**需 Lead/复核知悉**）

- `local_data.load_local_market` 返回的 `index` / `breadth` 只按 `[start,end]` 对齐；但设计 §6.1/§7.5 要求预热使用 `start` 前全部历史，且 `open_condition` 例 `market_close > ma(market_close, 20)` 在自定义 `start` 时首日就应有信号。为此模拟器在需要外部列时**只读**读取 `index_path` / `breadth_path` 中 `date < calendar[0]` 的行（UTF-8-SIG→GB18030；指数 close/market_close 有限>0；广度两列非负整数；重复日期报错），与 `market.index`/`market.breadth`（区间内，仍由数据层校验）拼成按日期的完整 Series，再按每只股票日期 reindex。**未修改 local_data；未重新校验/替代区间内数据层结论。**
- 若外部文件没有 `start` 前历史（如仅覆盖请求区间）：对引用外部列的表达式，`ext_start = 最后一个外部缺失行 + 1`，表达式从该行起算 lookback（不硬失败、不把缺失当 0）；因此 `ma(market_close, n)` 首日可能未 ready，从第 n 个可用外部日起生效；纯 `market_close > 0` 这类 lookback=0 表达式首日仍可用。测试 `test_market_close_warmup_uses_pre_start_index_rows_and_trims_when_absent` / `test_breadth_required_warmup_warning_and_flag` 锁定两种情形。
- 若表达式同时含个股与外部列且外部预热缺失，个股部分在该表达式中也从 `ext_start` 起算 lookback（保守）；真实数据指数/广度自 2010-01-04 起与股票日历一致（默认 start=2010-01-04 时无预热行，ext_start=0），不受影响。
- 备选（若 Lead 不接受模拟器读外部预热历史）：让 local_data 增加全历史 index/breadth 返回（需改 Task 3 模块/测试），否则 market/breadth 指标无法在自定义 start 首日预热。

### 4.4 非有限事件计数 / strict 口径

- **原始缺失/非法**（raw 列在 ready 行 NaN/Inf、数据层非法）→ 硬失败：entry 求值 `ValueError` 包裹 `股票 <code>：`；exit 在建仓求值时同样硬失败（即使该行在 entry 之前；因为完整预热前缀被求值）。`amount` 缺失但被引用时同样硬失败（测试 `test_raw_missing_amount_hard_fails_even_without_strict`）。
- **有效数据算术非有限**：expr 已保证只对 ready 行置 `nonfinite=True` 且该规则 values 中性 false / price 0.0。
  - **entry 规则**：eligible = 该股票在区间日历内的 ready 行（每规则-股票-日 1 次；**所有已加载股票**，包括当时已持仓/退市/涨停者，因为 entry 规则在这些 ready 行上都被评估；warmup 行/区间外不计）。测试 `test_nonfinite_entry_rule_counted...`（2 次）、`test_nonfinite_entry_in_pre_start_warmup_is_not_counted`（0 次）、`test_open_condition_nonfinite_counted...`。
  - **exit 规则**：eligible = 实际被评估到的持有行（买入日 rel=0 不评估；停牌无行不评估）。`close_condition` 未 ready/非有限不阻断后续；`take_profit` 仅在 close 未触发/未阻断时评估；`stop_loss` 仅在两条日内规则都未触发时评估。被阻断/已成交的日内规则之后不再评估 lower rules → 这些行上的 stop 非有限也不计数。测试 `test_nonfinite_stop_loss_counted_only_on_held_eligible_rows_and_strict`（买入日 flat、B 未持有 flat 均不计；仅持有第 2 个有效日 flat 计 1 次）。
  - `close_condition`/`take_profit` 的目标价 ready 且 nonfinite（含 ≤0/NaN/Inf/除零）→ 计该 price 字段 1 次、该规则**视为未触发**（不成交、不消费退出路径）；之后仍按顺序评估 take_profit / stop_loss。测试 `test_nonfinite_price_target_counts_no_trigger_and_stop_still_runs`（规则 nonfinite + stop 真 → 以 stop 成交）与 `test_price_target_nonfinite_on_entry_day_and_valid_nontrigger_day`（买入日 rel=0 与 entry 前不计数；open==prev_close 除零计 2 次）。
  - `stop_loss` 多表达式：逐表达式计 nonfinite；只要有一个 ready 且 finite True → 触发卖出（即使另一个 nonfinite）；测试 `test_stop_loss_any_true_sells_even_if_another_expression_nonfinite`。
  - `nonfinite_events` = 上述事件总数；`nonfinite_by_rule`/`nonfinite_examples` 记录逐字段与最早 20 例。
  - **`strict_nonfinite=True`**：循环结束后若 total>0 → 抛 `ValueError`（消息含 `strict_nonfinite=True`、事件总数、首例 code/date/field/expr）；不返回部分结果。`strict_nonfinite=False` 仅计数/告警。
- 与设计 §7.5「目标价若 ≤0/NaN/Inf，同理该日不触发并计数（不成交）」一致：无效目标不是「已触发被阻断」，因此不消耗退出路径；若复核希望它像阻断一样不穿透，需要修改（测试也已明确当前口径）。

### 4.5 其他边界

- **首行 `prev_close`**：数据层保留数值（Lead 已批准设计修订）；模拟器涨停/跌停检查直接使用该数值（首根 bar 即可拦截；测试 `test_first_row_prev_close_numeric_is_used_for_limit_up_check`）。expr 中 `prev_close` 仍 lookback=1（首行条件不 ready；K 线排序测试里用于让第 1 日无信号）。
- **`prev_close` 非有限/≤0（首行原始前收为空时）**：不视为涨停/跌停（无法判定），不抛错；数据层只在首行允许 NaN。真实数据首行前收均有效。
- **`volume==0`**：数据层已剔除（复权链仍连续）；模拟器视为停牌/无 bar（测试同时覆盖缺行与 volume==0）。
- **`open_condition` 常量**（`1 == 1` / `1 == 0`）可用；`_evaluate` 总传 `length`。
- **`trades` 行时间顺序**：同日先卖后买；卖出按 code 升序；买入按 rank 升序。
- **浮点容差**：k 判定 `C/k + 1e-9*max(1,C)`；整手 target 上限 `target + eps`，现金上限 `cash + 当日已发生浮点超出量 + eps`（初始 0）；仅吸收「合计=C 但除法/乘法舍入」的噪声，不把整手/费用/现金约束放宽到分币级；现金最终夹到 ≥0（测试 `test_k_equal_weight_exact_one_lot_boundary_no_negative_cash` 用 C=2×1006.01，k=2 各 1 手，余钱 0 且不为负）。
- **`initial_capital`**：bool/str/NaN/Inf/≤0 拒绝（测试）。
- **`codes`**：由 `load_local_market` 校验并归一化；`stocks_in_universe` 为选中集合大小；`codes` 仍用全市场日历（数据层既有口径）。
- **无未来数据**：股票截到 `end`；外部预热只读 `< start`，区间内用数据层；测试覆盖「end 之后追加极端行情结果完全相等」与「修改区间内后段价格，前 4 日 daily/trades/candidates 完全相等，且后段确实改变结果」。
- **确定性**：无随机/时间戳/集合迭代依赖；排序显式；两次运行 summary 与四表完全相等（测试）。

---

## 5. 测试证据

### 5.1 命令与结果（项目解释器 3.13.14 / pandas 3.1.2 / numpy 2.5.5；`-W error`）

```powershell
& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m py_compile bubble\stage4\simulator.py tests\test_stage4_simulator.py
& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error tests/test_stage4_simulator.py
# 57 passed in 3.16s

& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error tests/test_stage4_simulator.py tests/test_stage4_expr.py tests/test_stage4_schema.py tests/test_stage4_local_data.py tests/test_stage4_metrics.py tests/test_stage4_etf.py
# 1062 passed in 5.83s
```

（Stage4 合并数含其它任务当时已落盘的用例；本任务 57 项全绿；`-W error` 无警告；`__pycache__` 除外无额外写入。）

### 5.2 TDD 过程（如实）

1. 测试 `tests/test_stage4_simulator.py` 与实现同批落盘（Lead 时间要求，未单独跑实现前 RED 收集）。
2. 首次 `-x`：1 passed / 1 failed —— `test_t_plus_one...` 中 `counts["sells"]` 漏加（实现 bug）；修复 3 处卖出行计数。
3. 全量：43 passed / 7 failed —— 全部为测试期望笔误：两条止盈用例与同日回款用例忘了把默认 `take_profit` 从 `entry_price*2.0` 覆盖为 `1.10`；涨停/ST 参数化用例买入条件写 `close > 10.5` 导致 10.4 的允许用例无信号；K 线用例现金/MV 只写了单日；已持仓用例 MV 算错（400×10.4+100×8=4960）；stale 用例首日 equity 用了末日 MV。逐项修正后 50 passed。
4. 补 7 个边界用例（首行 prev_close 涨停、退出引用 market_close、open 非有限、codes 子集/区间无行情、k=2 恰好一手边界、stop 指标预热前缀、price 用 prev_close）→ 57 passed。其中 `test_codes_subset...` 发现两日场景下第 2 日未选中票变成 unaffordable 候选（测试期望少算了 1 行），改为单日场景；实现无需改。
5. 之后仅做了一次预算容差稳健性收紧（不改变任何测试行为），重跑 57 passed；Stage4 合并 1062 passed。

### 5.3 用例覆盖（57 项）

- **主流程/输出**：同日收盘买入、费用/余钱/100 股、`entry_price`、`target_amount`、`trade_stats`/`metrics`/`yearly` 一致、四表 schema/dtype、summary 必填键/counts 恒等、JSON 严格安全、空候选/空交易 schema、确定性。
- **T+1 与退出**：买入日 high/low 同时越过 TP/平仓仍不卖；`holding_days` 买入日 0、首卖日 1；stop 收盘卖；TP 日内触及边界（high==target）与高开跳空（fill=open）；TP 未触达持有；close_condition down/up 与 take_profit 同触时 close 优先；down 跳空 fill=open。
- **阻断不穿透/次日重评**：close_condition 触发但 fill≤跌停 → 不穿透 TP/stop，次日重评后 TP 成交；TP 触发但 fill≤跌停 → 不穿透 stop，次日 stop 成交；stop 跌停 → `blocked_stops`，次日重评；`warnings` 阻断提示。
- **停牌**：缺行与 `volume==0` 两模式参数化：停牌日不评估、不卖、`last_close` 盯市、`holding_days` 不计（次日有效日=1）、之后 stop 成交。
- **涨跌停/板块逐行**：ST 5% 买拦截（+6% 拦、+4% 可买）；创业板 2020-08-21（9.7% 拦 +10%）/2020-08-24（20% 放行 +10%）；ST 跌停不卖（-6% 拦）；退市整理含 ST 按 9.7% 可卖；首行 prev_close 数值拦截；收盘涨停不进候选；退市行不新买（对照正常行可买）。
- **资金/排序**：全部可负担等权 k=M；k 从 3 降到 2 保留高分、整手/余钱/现金；unaffordable 顶票不阻塞、k 降 1、B 200 股；全部买不起不交易；无候选现金不动；候选 tie：6 位数字优先于前缀（sz000001 先于 sh600000）、同数字 sh 先于 sz；K 线分 Z(2)/Y(1)/X(0) 排序与组件记录，k=2 只选 Z/Y；资金充足 bonus=0 也买（非前提）；形态预热（区间首日使用 start 前一根阴线 → 身怀六甲 bonus2）。
- **同日卖买/不加仓**：卖 A 后回款用于买 B，A 当日不再候选；已有持仓信号仍真也不进候选/不加仓（B 用余钱可买）。
- **非有限/严格**：entry 算术非有限（2 次）不候选、B 正常买、`nonfinite_by_rule`/`examples`、strict 抛错含 code/date/field/expr；open 非有限 2 次；warmup 非有限不计；原始 `amount` 缺失硬失败（非 strict）；stop 非有限仅在持有 eligible 行计（买入日、未持有 flat 股不计）；stop nonfinite + 另一 stop 真仍卖；price 目标 ≤0 非有限 → 不触发、不消费路径、stop 仍执行（close/tp 参数化）；price 除零（open==prev_close）仅持仓行计 2 次、买入日/未持仓不计；strict 对 exit 事件也抛错。
- **预热/需求推断**：`ma(close,3)` 使用 start 前两行；`market_close > ma(market_close,2)` 有 start 前指数行 vs 无指数预热行两种结果；`up_count > ma(up_count,2)` 同上 + 广度旧口径 warning/data_summary；默认 stage 缺指数/广度文件可跑；仅 open/仅 stop 引用 market_close 都要求指数；仅 stop 引用 up_count 要求广度；price-only stage 不要求外部。
- **期末**：持有到期末不强制平仓、MV 按最后收盘、metrics final_equity；数据提前终止仍按 10.5 盯市、hd 停在 1、stale 列表/warning；期末持仓排序与字段。
- **无未来**：追加 end 后极端行情 → 全表/全 summary 与参照完全相等；改区间内第 5 日起价格 → 前 4 日 daily + 截至第 4 日 trades/candidates 完全相等，且后段确实产生不同卖出（非平凡）。
- **其它**：open/buy 列表 AND + 市场/广度门槛；多股票 5 日综合不变量（现金≥0、equity 恒等、整手、买卖守恒、候选恒等、rank 逐日连续、reason 合法、确定性）；全停牌股票跳过 + 单票仍运行；codes 子集 + 区间内无行情计数；k=2 恰好一手边界；参数校验（capital 0/负/NaN/Inf/bool/str、start>end、codes 缺文件、stage 非 StageSpec）。

---

## 6. 真实本地数据冒烟与性能（只读；非 Task 8 验收）

真实数据事实（Task 3 报告，本轮未重复全量扫描）：5368 文件、12,188,913 行、2010-01-04~2025-03-31、3700 交易日；`sh000001` 缓存已含 2010–2025；`breadth.csv` 3700 行。

1. **29 只跨板块真实股票**（sh/sz/科创/创业；`codes` 子集）：
   - stage：`open=["market_close > ma(market_close, 20)", "up_count >= 1000"]`, `buy=["ma(close, 5) > ma(close, 20)", "close > open", "volume > ma(volume, 5)"]`, `stop=["close < entry_price * 0.95"]`, close down `entry_price*0.93`, TP up `entry_price*1.12`；`start=2024-01-02, end=2024-12-31`，初始 100,000。
   - 结果：耗时 **32.46s**（含 `load_local_market` 全市场日期列扫描约 30s）；242 交易日、29 只参与、跳过 0；`candidates_total=305, buys=108, sells=99, selected=108, skipped_unaffordable=117, skipped_not_selected=80, blocked_* = 0, nonfinite_events=0`；`final_equity=83,031.48`、`total_return=-16.97%`；期末 9 个持仓；`warnings` 仅广度旧口径提示；`json.dumps(summary, allow_nan=False)` 通过。说明：market/breadth 的 start 前预热（2010–2023 行）在真实文件上正常读取。
2. **200 只真实股票基准**（`stock data/*.csv` 排序前 200；同一 stage；2024 全年）：
   - 耗时 **41.82s**（日历扫描约 30s；约 183 只有区间行情 → 处理约 65ms/只）；242 交易日；`candidates_total=2487, buys=476, sells=438, selected=476, skipped_unaffordable=317, skipped_not_selected=1694, blocked_stops=3, nonfinite_events=0`；`final_equity=102,777.15`；期末 38 持仓；进程 RSS（psutil，含基础库）**84.6MB**。
   - **外推（非实测，Task 8 需实测）**：5368 只 × ~65ms ≈ 350s 处理 + ~30s 扫描 ≈ **6–7 分钟**；保留数组 7 列×12.2M 行 ≈ 0.6GB 量级 + 候选/持仓/临时对象，预计峰值约 0.7–1.2GB（15.2GB 内存机器可承受）。候选数很大的宽松策略会因 `_Candidate` 对象增多而显著变慢/增内存（未在真实全市场测）。
3. **未做**：未跑真实 5368 只全市场（Task 8）；未做真实全市场 qfq/基准/ETF 对比；未改 `data/`/`stock data/`；未写 `output/`。真实冒烟仅以只读方式读真实数据与缓存，验证了 end-to-end 无硬失败、有真实成交/持仓/指标与 JSON 输出。

---

## 7. 已知限制（写入报告/README 时请保留）

- 本地 qfq 为前收盘价链式近似（非 baostock 逐分一致）；回测为历史样本内，不构成收益承诺。
- 收盘成交/盘后固定价格假设按用户口径；无盘口、无排队、无冲击成本/流动性限制；整手/成本/涨跌停为简化（ST/退市按逐行名称；创业板日期阈值；未建模 IPO 首日无涨跌幅、临停等）；`breadth.csv` 旧固定阈值口径未重算。
- K 线分 `bonus_score` 仅用于资金不足排序与审计，未验证有效性；不宣称 alpha。
- 单只股票单仓、整仓卖、不加仓/不调平/不部分止盈；不强制期末平仓；无做空/融资/杠杆。
- price 目标仅 `entry_price/open/prev_close` 表达式（无 ATR/波动率目标）；无分红再投资/税费差异。
- 退市整理/长期停牌持仓可能无法退出，按最后收盘估值并单列；数据终止的持仓仍计入 MV。
- 候选数极大（宽松策略）时内存/耗时上升；未对 5368 只全市场做最终性能调优（当前按「每股票一次 load、向量化 entry/pattern、按持仓懒建退出求值、只保留必要列」设计）。
- 原始 `amount` 缺失但被退出规则引用时，因完整前缀求值会硬失败（即使缺失行在买入前）——符合「原始缺失硬失败」但比「仅 eligible 行」更严格。
- `data_summary` 中 `stocks_in_universe` 是本次参与集合大小（`codes` 子集时=子集数），不是 5368。
- 真实 `sh000001` 2010–2025 缓存与 `breadth.csv` 仍只读；未自动补取/回退。

---

## 8. 需 Lead / Task 6 / 复核知悉的集成点与疑点

1. **Task 6 读取**：`summary["counts"]["nonfinite_events"]`、`summary["counts"]["blocked_*"]`、`summary["warnings"]`、`summary["nonfinite_examples"]`、`summary["nonfinite_by_rule"]`、`summary["data_summary"]`（键名见 §2.2）；表列见 §2.1；summary 全部 JSON 安全，表含 datetime64 需由 report 转 ISO。`trades.reason` 买入为 `"entry"`、卖出为 `close_condition`/`take_profit`/`stop_loss`；`candidates.reason` 为 `selected`/`not_selected_score`/`unaffordable`/`blocked_buy`。`summary["metrics"]` 的 `start_date/end_date` 与 `summary["start_date"]` 一致（实际交易日）。
2. **需复核确认的口径**（均有测试/文档；若要求不同请 Lead 裁定后小改）：
   - 外部列 start 前预热由模拟器只读读取 `index_path`/`breadth_path` 的 `<start` 行（§4.3）；若不允许，需要 Task 3 暴露全历史 index/breadth 或接受 market/breadth 指标首日不预热。
   - `rank` = 全候选排序名次（unaffordable 不重排；§4.1）。
   - `selected` 含 blocked 选中；`already_held`/涨停/退市被排除不进入 candidates 表（§3.4/§4.2）。
   - price 目标非有限 = 「未触发」不消费退出路径（后续 TP/stop 可执行）；stop 多表达式任一 finite 真即卖（另一个 nonfinite 仅计事件）；被阻断才不穿透（§4.4）。
   - entry 非有限按「所有加载股票在区间日历 ready 行 × 每规则」计数（含已持仓股票）；open 市场条件非有限会按股票数累计（示例只保留最早 20 条）。
3. **`blocked_buys` 正常恒 0**：涨停/退市已在候选集合预筛，执行复核为防御路径；如需可测试的「涨停选中后被拦」语义，需要 Lead 明确是否把涨停股保留在 candidates 表（当前按 Lead 精确候选定义排除）。
4. **未改** `bubble/stage4/expr.py`、`schema.py`、`local_data.py`、`metrics.py`、`etf.py`、`__init__.py`、`report.py`/`cli.py`（后者尚未出现）、旧代码/旧测试、ledger、设计/计划/其他报告、真实数据/输出。无依赖新增。
5. **未运行全量测试**：按 Lead 指示只跑本任务 + Stage 4 合并（当时其它任务仍在迁移，全量另有无关失败）；最终全量由 controller/Task 8 执行。

---

## 9. 复现命令

```powershell
$py = 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe'
& $py -m py_compile bubble\stage4\simulator.py tests\test_stage4_simulator.py
& $py -m pytest -q -W error tests/test_stage4_simulator.py
& $py -m pytest -q -W error tests/test_stage4_simulator.py tests/test_stage4_expr.py tests/test_stage4_schema.py tests/test_stage4_local_data.py tests/test_stage4_metrics.py tests/test_stage4_etf.py
```

真实冒烟（只读；`codes` 子集，非全市场）：

```powershell
$stage = @'
import time, json
from bubble.stage4.schema import load_stage_dict
from bubble.stage4.simulator import run_stock_simulation
stage = load_stage_dict({
  "schema_version": 1, "stage_id": "real_smoke", "name": "真实数据冒烟",
  "open_condition": ["market_close > ma(market_close, 20)", "up_count >= 1000"],
  "buy_condition": ["ma(close, 5) > ma(close, 20)", "close > open", "volume > ma(volume, 5)"],
  "stop_loss": ["close < entry_price * 0.95"],
  "close_condition": {"direction": "down", "price": "entry_price * 0.93"},
  "take_profit": {"direction": "up", "price": "entry_price * 1.12"},
})
t0 = time.perf_counter()
rs = run_stock_simulation(stage, start="2024-01-02", end="2024-12-31", initial_capital=100000.0,
                          codes=["sh600000","sh600009","sh600519","sz000001","sz300750","sh688981"])
print(round(time.perf_counter() - t0, 2), rs.summary["counts"], rs.summary["metrics"]["final_equity"])
json.dumps(rs.summary, allow_nan=False)
'@
$stage | & $py -X utf8 -
```
