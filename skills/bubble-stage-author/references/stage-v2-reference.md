# Stage v2 参考：完整示例、公式片段、语义与错误定位

## Table of Contents

1. [完整示例](#1-完整示例与-stagesgeneratedexamples-相同仅示例非推荐)
2. [常见想法 → 公式片段](#2-常见想法--公式片段)
3. [精确 Schema 边界](#3-精确-schema-边界)
4. [表达式安全与类型规则](#4-表达式安全与类型规则)
5. [函数、lookback 与数据预热](#5-函数lookback-与数据预热)
6. [缺失、停牌与算术非有限（详细）](#6-缺失停牌与算术非有限详细)
7. [引擎执行顺序与组合规则（完整）](#7-引擎执行顺序与组合规则完整)
8. [错误定位速查](#8-错误定位速查errorspath)
9. [校验通过之后](#9-校验通过之后)
10. [常见错误与反模式](#10-常见错误与反模式)

本文件是 `../SKILL.md` 的随附参考。**开始写非平凡表达式前先读本文件**；只写受约束的 JSON，不写/执行任意代码。此处规则来自 `docs/superpowers/specs/2026-12-21-bubble-阶段4-构思自动化与全市场模拟-design.md` §5–§7 与当前 `bubble/stage4/` 实现；若文档与代码冲突，先停下来报告，不要猜。

## 1. 完整示例（与 `stages/generated/examples/` 相同，仅示例、非推荐）

> **实测提醒（2026-12-21 全市场 2010–2025）**：两个示例的 `close_condition`（entry_price 向下）会高频触发、几乎逐日平仓；叠加最低 5 元佣金/滑点/整手后全市场真实结果近全亏（`ma_cross_volume` -98.43%、`breakout_20` -99.97%），详见 `docs/stage4-validation-report.md` §5.4。示例不是推荐策略；实际生成时请与用户确认持有期、退出方式与成本假设，不要照抄 entry_price 作为平仓价。

### 1.1 `ma_cross_volume.stage.json`

```json
{
  "schema_version": 2,
  "stage_id": "ma_cross_volume",
  "name": "示例：均线金叉放量（仅示例，非推荐）",
  "scenarios": ["bull", "oscillation"],
  "description": "Stage v2 示例：上证指数收盘价站上其 20 日均线时，5 日均线位于 20 日均线上方且成交量放大（状态式，不要求当日刚上穿）。仅用于演示机器格式、安全表达式与校验流程，不是投资建议，不代表策略已验证有效或能获得收益。",
  "open_condition": [
    "market_close > ma(market_close,20)"
  ],
  "buy_condition": [
    "ma(close,5) > ma(close,20)",
    "volume > ma(volume,5) * 1.5"
  ],
  "stop_loss": [
    "close < ma(close,20)"
  ],
  "close_condition": {
    "direction": "down",
    "price": "entry_price"
  },
  "take_profit": {
    "direction": "up",
    "price": "entry_price * 1.10"
  }
}
```

### 1.2 `breakout_20.stage.json`

```json
{
  "schema_version": 2,
  "stage_id": "breakout_20",
  "name": "示例：20 日高点突破（仅示例，非推荐）",
  "scenarios": ["bull"],
  "description": "Stage v2 示例：无额外市场前提，收盘价突破此前 20 个交易日最高价且成交量高于 20 日均量。仅用于演示机器格式、安全表达式与校验流程，不是投资建议，不代表策略已验证有效或能获得收益。",
  "open_condition": [
    "1 == 1"
  ],
  "buy_condition": [
    "close > highest(shift(close,1), 20)",
    "volume > ma(volume,20)"
  ],
  "stop_loss": [
    "close < entry_price * 0.95"
  ],
  "close_condition": {
    "direction": "down",
    "price": "entry_price"
  },
  "take_profit": {
    "direction": "up",
    "price": "entry_price * 1.15"
  }
}
```

- `ma_cross_volume` 的买条件 `ma(close,5) > ma(close,20)` 是“5 日线在 20 日线上方”的状态，**不是严格当日上穿**。严格金叉事件：
  `(ma(close,5) > ma(close,20)) & (shift(ma(close,5),1) <= shift(ma(close,20),1))`
- `breakout_20` 的 `highest(shift(close,1),20)` 是此前 20 日最高（不含当日），不是 `highest(close,20)`。
- **`breakout_20` 的 `stop_loss` 在当前组合下实际不可达（退出优先级提示）**：`close_condition`（向下 `entry_price`）先于 `take_profit`、`stop_loss` 评估；只要 `close < entry_price * 0.95`，必有 `low <= close < entry_price`，会先触发 `close_condition`（成交价 `min(open, entry_price)`），当日不再评估 `stop_loss`。若 `close_condition` 被跌停/停牌阻断，也不穿透到 `stop_loss`、次日整体重评。因此 `stop_loss: ["close < entry_price * 0.95"]` 在这组规则下是**死条件**；保留它仅为演示任务指定的字段/示例，不是推荐组合。实际写规则时应避免这种“更低的固定止损价”被更早的 `close_condition` 抢先捕获（例如不要同时写向下 `close_condition = entry_price` 与更低收盘止损；或改为 `stop_loss` 另有均线/持有期条件并确认优先级）。这是规则顺序语义，不是校验错误。
- 示例只用于演示格式与校验，不是推荐，不承诺收益，不宣称 K 线形态有效。

## 2. 常见想法 → 公式片段

| 用户想法 | 可写片段 | 说明 |
|---|---|---|
| 大盘站上 20 日线才开仓 | `open_condition: ["market_close > ma(market_close,20)"]` | 需 2010–2025 指数缓存；不引用指数则不需要 |
| 无市场前提 | `open_condition: ["1 == 1"]` | 常量布尔合法 |
| 上涨家数 ≥1800 / 跌停家数 <15 | `up_count >= 1800` / `limit_down_count < 15` | 需广度表；旧固定阈值口径，报告会提示近似 |
| 放量 1.5 倍 | `volume > ma(volume,5) * 1.5` | 也可 `volume / ma(volume,20) > 1.5`，但除零可能是非有限事件 |
| 严格金叉 | `(ma(close,5) > ma(close,20)) & (shift(ma(close,5),1) <= shift(ma(close,20),1))` | 比较式必须各自加括号 |
| 20 日新高突破 | `close > highest(shift(close,1),20)` | 不含当日的前 20 日最高 |
| 收盘 -5% 止损 | `close < entry_price * 0.95`（放 `stop_loss`） | 收盘触发、收盘成交 |
| 持有满 10 个交易日离场 | `stop_loss` 增加 `holding_days >= 10` | 与其它 stop 为 OR；停牌不计 holding_days |
| 日内跌破买入价就走 | `close_condition: {"direction":"down","price":"entry_price"}` | 固定价格日内线，不是收盘确认；优先于止盈/止损，跌停/停牌阻断不穿透 |
| 日内跌破 -5% 就走 | `close_condition: {"direction":"down","price":"entry_price * 0.95"}` | 同上；若还写 `stop_loss`，先看 `close_condition` 是否触发/阻断 |
| +10% 止盈 | `take_profit: {"direction":"up","price":"entry_price * 1.10"}` | 只能 up；高开按 `open` 成交；也可用 `open`/`prev_close` 定义目标 |
| 高开超过目标按开盘价止盈 | `take_profit: {"direction":"up","price":"open + 0.2"}` 或 `entry_price * 1.10` | 高开缺口成交价 `max(open, price)`；`open` 是当日开盘价 |
| RSI 超卖 / ATR 过滤 | `rsi(close,14) < 30`、`atr(14) > 0.2` | 可用于 open/buy/stop_loss 条件；**不能**用于 price 目标 |
| 固定金额止损（如跌 1 元） | `close < entry_price - 1`（stop_loss） | 固定价格日内线则用 `close_condition` down；若用 `entry_price` 作目标，仅支持四则运算 |

需要 OR 时，在单条表达式中用 `|`；需要“至少两个条件成立”用 `count(c1, c2, c3) >= 2`。`count` 的参数必须是布尔表达式（不用额外加括号作为函数实参）。推荐所有比较式都加括号，降低优先级错误。

## 3. 精确 Schema 边界

- 顶层允许键**恰好**这 9 个：`schema_version, stage_id, name, description, open_condition, buy_condition, stop_loss, close_condition, take_profit`。`description` 可缺省；其余 8 个必填。未知键（含 `entry_timing`、`exit_timing`、`signal_depends_on_close`、`data_dependencies`、`timing`、`open_conditions` 等）逐个报错。
- `schema_version`：仅整数 `1`（`bool` 不算 int；`1.0`、`"1"`、`0`、`2` 均拒）。
- `stage_id`：严格整串 `^[a-z][a-z0-9_]{1,63}$`（总长 2–64；`a` 非法，大写/连字符/空格/中文非法）。`load_stage_file` 还要求文件名恰为 `<stage_id>.stage.json`，否则追加 `stage_id` 路径错误。
- `name`：非空、非纯空白 `str`，≤100 字符（不自动 strip）。`description`：`str`，≤2000 字符，可空，缺省 `""`。
- 三个条件列表（`open_condition` / `buy_condition` / `stop_loss`）：必须是非空 JSON 数组（严格 `list`，不接受 `str`/对象/元组），每个元素必须是非空字符串；逐条做表达式安全/权限校验。
- `close_condition` / `take_profit`：必须是对象，键**恰好** `direction`、`price`（不能用别的键）。`close_condition.direction` 仅 `"up"`/`"down"`；`take_profit.direction` 仅 `"up"`（只允许向上止盈）。`price` 必须是非空字符串。
- JSON 文件：UTF-8（可带 BOM）；不接受 `NaN`/`Infinity` 字面量、重复键、注释、尾随逗号；顶层必须是对象；嵌套过深也报 `$` 根错误。**重复键不是 `$` 根错误**：报在重复键所在的 JSON 路径（如 `name`、`take_profit.price`；数组里的对象同样按该对象路径），`errors[].message` 含“重复键”；同一对象重复键后者覆盖前者并继续做字段校验。标准 JSON 数字溢出/非有限会被拒或报类型错误。
- 校验只读、不写文件、不读行情、不求值表达式；它**不检查**数据是否覆盖、指数/广度文件是否存在、表达式在真实数据上是否产生候选。

## 4. 表达式安全与类型规则

**允许的 AST**：数字常量（int/float 有限）、列名、`+ - * /`、一元 `+/-`、比较 `< <= > >= == !=`、布尔 `& | ~`、括号、白名单函数调用、常量布尔（`True`/`False`、`1 == 1`）。**不允许**：属性访问、下标、字符串、lambda、推导式、条件表达式、赋值、任意/未知函数、`**`、`%`、`//`、`and/or/not`、`is`/`in`、导入等。

- 条件表达式顶层必须求值为布尔；比较操作数必须数值；`& | ~` 操作数必须布尔；布尔不能当数字（`True + 1`、`ma(True,2)`、`close > True` 均拒）。
- `& | ~` 的操作数必须是“可确定布尔”的表达式；比较式参与时**显式括号**。`close > open & (volume > 0)`、`~close > open` 等拒；`(close > open) & (volume > 0)`、`~(close > open)` 合法。允许 `count(close > open, volume > 0)`（函数实参中的比较不需要额外括号）。
- 不能链式比较：`0 < close < 10` 拒；写 `(close > 0) & (close < 10)`。布尔表达式之间不能再用 `==`/`>` 比较。
- `n` 必须是正整数字面量常量（不是表达式/浮点/bool/0/负数）；窗口范围：`ma/ema/rsi/highest/lowest` 1–1000，`atr` 1–1000，`std` 2–1000，`shift` 0–1000。`min/max` 至少 2 个数值参；`count` 至少 1 个布尔参；`abs` 恰 1；`atr` 恰 1 个 n；`ma/ema/rsi/std/highest/lowest/shift` 恰 2 参。函数名大小写敏感。

**列权限表**：

| 列 | `open_condition`/`buy_condition` | `stop_loss` | `close_condition.price`/`take_profit.price` |
|---|---|---|---|
| `open, high, low, close, volume, amount, prev_close, market_close, up_count, limit_down_count` | 可用 | 可用 | 仅 `open`、`prev_close` |
| `entry_price` | 不可用 | 可用 | 可用 |
| `holding_days` | 不可用 | 可用 | 不可用 |

- `close_condition.price` / `take_profit.price` 只能用 `entry_price`、`open`、`prev_close`、有限数字常量、`+ - * /`、一元 `+/-`、括号；**不能用任何函数**（含 `abs`、`ma`）、`high/low/close/volume/...`、比较/布尔、`holding_days`。目标价应 >0 且有限，否则该日不触发并计非有限事件（见 §6）。
- `entry_price` 是实际成交价（qfq，不含费用）；`holding_days` 买入日为 0，之后每个该股有效交易日（有 bar 且 `volume > 0`）评估前 +1，停牌/缺行不计；首个可卖日 `holding_days=1`。
- 指标按该股票自己的**有效交易日序列**计算（停牌缺失行不参与）；只对表达式实际引用的列做数据要求（`atr` 隐式需要 `high/low/prev_close`）。
- 无未来函数：不使用当日收盘后才可知的数值去假设更早成交；目标价不用当日 high/low/close，指标只用当日及更早数据，`shift(x,n)` 的 n≥0（无负移）。

## 5. 函数、lookback 与数据预热

| 函数 | 口径 | 首行 ready 的 0 基索引（基础列） |
|---|---|---|
| `ma(x,n)` | n 日简单移动平均，含当日 | `n-1` |
| `ema(x,n)` | `adjust=False`、`min_periods=n` 的 EMA | `n-1` |
| `std(x,n)` | n 日样本标准差（ddof=1） | `n-1` |
| `highest(x,n)` / `lowest(x,n)` | 含当日的 n 日最高/最低 | `n-1` |
| `rsi(x,n)` | 经典 Wilder RSI；平均亏损为 0 且上涨>0→100；均 0→50；无上涨有亏损→0 | `n`（需要 n+1 根价格） |
| `atr(n)` | Wilder ATR，使用 `high/low/prev_close` | `n`（TR 自第 2 行起共 n 个） |
| `shift(x,n)` | 向后移 n 行；`n=0` 合法；前 n 行为未就绪 | `n` |
| `prev_close` | 前复权前一交易日收盘；原始首行可为数值但表达式 `prev_close` 仍 lookback=1 | `1` |
| `count(...)`, `abs(...)`, `min/max(...)` | 数值；`count` 数布尔真值；`min/max` 逐元素 | 取子参数最大 lookback |

组合表达式取各子节点最大 lookback。示例：`ma(close,5)` 首个 ready 行索引 4（第 5 根）；`rsi(close,14)`、`atr(14)` 索引 14（需要 15 根）；`highest(shift(close,1),20)` 索引 20（需要 21 根）。

- **预热从股票/指数/广度最早可用历史开始，包含 `--start` 之前**，仅不产生区间外交易；不是从 `--start` 起算。区间内才上市的股票从自身历史起点逐步预热；不同股票上市时间不同，各自计算。
- 外部列 `market_close` 使用 `--start` 前指数行预热（若可用）；`up_count`/`limit_down_count` 同理使用广度历史。**若外部文件没有足够的 start 前历史，外部列表达式的预热会推迟**（首日可能未 ready）；引用市场列时指数必须覆盖所需区间，缺覆盖硬失败，不自动回退 2014。
- 预热不足不是错误：条件视为 false、不产生信号；指标序列跳过停牌行。`prev_close` 原始首行可为数值用于涨跌停判定，但作为表达式列仍首行未就绪。
- 索引/广度只在表达式实际引用相应列时才是必需数据（`open`、`buy`、`stop`、`price` 的并集）。`amount` 也只在被引用时需要；本地某股票缺该列时硬失败。

## 6. 缺失、停牌与算术非有限（详细）

1. **原始缺失/非法（硬失败）**：被引用列在 ready 行出现 NaN/±Inf、必需列缺失、市场指数/广度缺行、`amount` 被引用但缺列、日期/OHLC/成交量非法、重复日期/逆序等 → 引擎抛错（CLI exit 2，中文点明股票/日期/列/表达式），**不静默当 0/False**，不写半成品。原始缺失不走算术 nonfinite 宽限。
2. **停牌**：无当日行或 `volume == 0` → 不评估、不买不卖；已有持仓按最后可用收盘价盯市；不计 `holding_days`；不是 NaN 错误。停牌导致的退出阻断属于“阻断”，见下。
3. **有效数据上的算术非有限（默认计数 + 不触发）**：如除零、`0*inf`、溢出、`entry_price` 异常、目标价 ≤0/NaN/±Inf。求值器在该行将该规则视为**不触发**，累计 `counts.nonfinite_events`，记 `nonfinite_by_rule` / `nonfinite_examples`（最早最多 20 条）并列警告；`--strict-nonfinite` 时存在事件即硬失败（exit 2、不写产物）。`summary` 没有顶层 `nonfinite_events`，用 `counts.nonfinite_events`。
   - **目标价非有限/≤0 = 未触发**：`close_condition.price` / `take_profit.price` 非有限或 ≤0 时，该规则当日不触发并计对应 price 事件；**不消费退出路径**，之后仍按顺序评估 `take_profit` / `stop_loss`。
   - **止损 OR**：`stop_loss` 各表达式逐条求值/计事件；只要有一个 ready 且有限为真，即收盘止损卖出（即使另一条非有限）。
   - **计数范围**：入场规则（open/buy）在所有已加载股票区间内 ready 行 × 每规则计数（含当时已持仓/退市/涨停股）；退出规则只对实际评估到的持有行计数（买入日 rel=0 不评估；停牌无行不评估；被阻断/已成交的日内规则之后的低优先级规则不再评估）。
4. **阻断不穿透**：`close_condition` / `take_profit` / `stop_loss` 已触发，但因跌停（或成交价非法）无法成交 → 当日不再尝试更低优先级退出规则、不成交；分别计 `blocked_closes` / `blocked_take_profits` / `blocked_stops`；下一交易日按当时数据全部重评，不保留委托。被停牌阻断同理（无 bar 不评估，下一有效日重评）。
5. 原始数据缺失是硬失败；有效算术 nonfinite 是“不触发 + 计数”；已触发被跌停/停牌/非法价阻断是“不穿透 + 计数”。三者不可混用。`summary.warnings` 会按固定顺序提示这些情况。

## 7. 引擎执行顺序与组合规则（完整）

- **T 日收盘处理顺序**：取当日 bar → 已有持仓退出（先 `close_condition`，再 `take_profit`；都未触发/未阻断才在收盘看 `stop_loss`）→ 选出候选并等权买入 → 收盘盯市。T 日新买不可卖（T+1）；卖出口径为整仓一次，不加仓、不调平、不部分止盈。
- **触发与成交价**：`up`：`high >= price` 触发，成交价 `max(open, price)`；`down`：`low <= price` 触发，成交价 `min(open, price)`。高开越过目标按 `open`；低开越过向下目标也按 `open`。`take_profit` 只能 up；`close_condition` 可 up/down；两者同日都触发时 `close_condition` 优先（保守）。被阻断的 `close_condition` 不会落到 `take_profit` 或 `stop_loss`。
- **止损**：`stop_loss` 列表任一为真 → 当日收盘价卖出；仅在没有日内规则触发/阻断时评估；被跌停/停牌阻断不穿透、次日重评。
- **买入**：`open_condition` 全真 **且** `buy_condition` 全真，且在 T 日开始时未持仓、T 日未卖出；收盘涨停不买、退市整理行不新买、停牌无 bar 不买。T 日收盘价成交。已有持仓不加仓；当日卖出的股票不回买（避免同日往返）。
- **候选/资金不足**：候选按 `(K 线分 desc, 6 位数字代码 asc, 交易所前缀 asc)` 排序，`rank` 是这个**全部候选的综合分排名**（先排名、后剔除买不起；unaffordable 不重排）。先剔除一手总成本（含买入费）> 可用现金 C 的 `unaffordable`；在可负担候选中从 k=N 向下找最大 k，使前 k 只每只一手总成本 ≤ C/k；选中前 k 只等权目标 C/k，买整手（100 股）、余钱留存；不把未用份额转给后面的候选。`selected` 表示被 k 规则选中（含执行被拦 `blocked_buy`），**不能由 `rank <= k` 推断**（k 缩小时被选中者 rank 可大于 k）；`candidates.reason` 为 `selected` / `unaffordable` / `not_selected_score` / `blocked_buy`。`counts.candidates_total = selected + skipped_unaffordable + skipped_not_selected`；`buys = selected - blocked_buys`。
- **K 线分**：`bubble.patterns.detect_patterns` 的 `bonus_score`（0/1/2）只用于资金不足时的 k 选择/排序和审计记录；**未验证**，不是买入前提，不宣称 alpha。没有 K 线形态条件列/函数，也不在 `candidates` 里把已持仓/涨停/退市股列为候选。
- **成本与约束**：`bubble.cost.DEFAULT_PARAMS`（佣金 3‰ 双向、每笔最低 5 元；印花税 0.5‰ 仅卖；过户费 0.01‰ 双向；滑点 0.1% 双向），按成交价/股数计算；买入需成交额+费用 ≤ 现金/目标，卖出回款=成交额−费用、当日可用；100 股整手；不融资、不加杠杆、现金不为负。买入在收盘价 ≥ prev_close×(1+阈值) 视为涨停不买；卖出成交价 ≤ prev_close×(1−阈值) 视为跌停不卖；阈值按日期/板块/逐行名称近似（主板 9.7%，主板 ST 5%，创业板 2020-08-24 前 9.7% 后 20%，科创板 20%，北交所 30%；退市整理行不新买，卖出按板块阈值）。停牌不成交；被涨停拦的买单不顺延，下一日重评。ST/退市按逐行 `股票名称` 近似，非官方历史清单；不建模 IPO 首日无涨跌幅/临停等。
- **期末**：不强制平仓；期末持仓按最后可用收盘价估值（未扣尚未发生的卖出费用），`positions.csv` 列出；数据提前终止的持仓按最后收盘价继续盯市并列入 `end_positions_without_recent_bar`/警告；退市或长期停牌持仓可能无法退出。指标 `final_equity` 未扣卖出费（与 ETF 的两种口径不同）。
- **数据/复权**：本地 `stock data/` 只读；前复权是前收盘价链式 qfq 近似，末日锚定，与交易所/baostock 非逐分一致（不单独派现）；`breadth.csv` 为旧固定阈值口径不重算（创业板历史阈值未日期感知、`limit_down_count` 不含 ST）；这些会在 `summary.warnings`/`data_summary`/`report.md` 披露。
- **K 线分有效性与样本外**：均未验证；历史回测为样本内，不构成收益承诺或投资建议。

## 8. 错误定位速查（`.errors[].path`）

| `path` | 典型原因 | 修法 |
|---|---|---|
| `$` | 后缀不是 `.stage.json`、文件为空/非法 JSON/非法 UTF-8、顶层非对象、JSON 含 `NaN`/`Infinity`、嵌套过深；或 `stage` 文件不存在（OSError 也会被 CLI 包装为路径错误） | 先核对路径/扩展名/编码/JSON 语法；`NaN` 写成合法数字或在数据上避免除以 0；不要继续猜字段 |
| `name` / `take_profit.price` 等**重复键所在路径** | JSON 同一对象里重复写了某个键（如两个 `name`、两个 `take_profit.price`）；`message` 含“重复键”，**不是 `$` 根错误** | 按该路径找到重复键，每个键只保留一个；重复键检测在字段校验之前，后者覆盖前者但仍报重复 |
| `schema_version` | 用了 `1.0`、`"1"`、`true`、`2` | 写整数 `1` |
| `stage_id` | 正则不符，或与文件名不一致 | 改为小写蛇形 2–64 位；同步文件名 |
| `name` / `description` | 类型、空/纯空白 name、超长 | 非空 `name` ≤100；`description` 字符串 ≤2000 |
| `open_condition` / `buy_condition` / `stop_loss` | 不是 list、空列表、非字符串元素 | 非空 JSON 数组；每个元素非空表达式字符串 |
| `open_condition[i]` 等 | 未知列/函数、语法错、链式比较、缺括号、布尔/数值类型不匹配、`entry_price`/`holding_days` 在 entry 中使用 | 用允许列/函数；比较加括号；把持仓变量移到 `stop_loss`；拆链式比较 |
| `close_condition` / `take_profit` | 不是对象、缺/多键 | 仅 `{"direction": "...", "price": "..."}` |
| `close_condition.direction` / `take_profit.direction` | `"DOWN"`、`"sideways"`、止盈写 down | `close` 用 `"up"`/`"down"`；`take_profit` 只用 `"up"` |
| `close_condition.price` / `take_profit.price` | 空、用了函数或 `high/low/close/volume/...`、比较/布尔、`holding_days`、语法错 | 只用 `entry_price`/`open`/`prev_close` + 数字 + `+ - * /` + 括号 |

`errors[].path` 是相对 JSON 路径，不包含完整的文件路径；异常文本/CLI stderr（或 exe 导入错误提示）才带来源上下文。若额外运行了项目 CLI `validate --json`：失败时 stdout 是 `{"ok": false, "stage_id": ..., "errors": [...], "warnings": []}`，stderr 另有一行中文错误；退出码 2。修复时按 `.errors[].path` 逐条改，不改验证器或测试，也不要因找不到项目目录而停工。

## 9. 自检、交付与（可选）回测

- **正常交付路径（WorkBuddy / exe 人工导入）**：按本文件自检后，交付独立文件 `<stage_id>.stage.json`（附件/下载或完整 JSON 代码块）。**不要求项目文件夹、不写入 `stages/generated/`、不查找目录。** 用户手动把文件导入 Bubble exe；exe 做最终 schema/表达式校验，并把 JSON 放到合适位置。本 Skill 只生成文件。
- **可选项目 CLI 校验**：仅当当前环境恰好有 Bubble 项目且 `python -m bubble.stage4 validate <文件> --json` 可运行时，可额外跑一次。找不到项目/解释器/依赖就直接交付已自检文件，并写“未运行项目校验器，以 exe 导入校验为准”；不要反复找目录或要求用户给路径。
- 静态校验通过**不证明**数据覆盖、候选数量、成交或收益；exe 导入校验也一样。未运行回测就不要声称有回测结果。
- **可选回测**（只有在用户明确要求、Bubble 项目 CLI 可用且 stage 文件可访问时才做）：小样本 `stock-backtest --codes ...`、输出 7 个文件、`summary.json` 字段、ETF 命令与数据前提见项目 `docs/stage4-runbook.md`；项目不可访问则跳过，不影响 stage 文件交付。全市场真实验收数字见 `docs/stage4-validation-report.md`；两个示例近全亏、非推荐，不要照抄 `entry_price` 平仓。
- 若执行可选回测：`--out` 工作区内只有 `output/stage4/<具体子目录>` 允许写（工作区外临时目录可），不要直接 `--out docs/...`；`--overwrite` 需谨慎。`--codes` 子集显示为“非全市场/仅代表该子集”，不要当全市场结果。
- 当前产品边界：无 API、无实时数据、无 TuShare 强制依赖；exe/导入/放置由产品程序负责，本 Skill 不包含；不要承诺收益，不要把示例当推荐；旧 paper/pipeline 已迁移收盘成交，但无真实旧账本；阶段 3 permanent/household/risk_study 未改。

## 10. 常见错误与反模式

| 错误 | 正确做法 |
|---|---|
| 在 stage 里写 `entry_timing` / `exit_timing` / `next_open` / `data_dependencies` / `code` | 删除；成交时点由引擎固定，stage 只写五条件规则 |
| 用 `close > ma(close,20) & volume > 0` | 加括号：`(close > ma(close,20)) & (volume > 0)` |
| 用 `0 < close < 10` | 拆链式比较：`(close > 0) & (close < 10)` |
| 在 `take_profit.price` 写 `ma(close,20)`、`high * 0.95` 或 `close * 1.1` | 只允许 `entry_price`、`open`、`prev_close`、常量、`+ - * /`、括号；目标价不得用当日 high/low/close 或任何函数 |
| 在 `buy_condition` 用 `entry_price` / `holding_days` | 仅 `stop_loss`（`entry_price` 还可在 price 中）；买/开条件改用 `close`、均线等 |
| 把日内固定止损写进 `stop_loss` 以为会盘中触发 | `stop_loss` 是收盘条件；固定价格日内线写 `close_condition`（方向 down），并理解其优先于止盈/止损 |
| `ma(close, 5.0)`、`ma(close, 0)`、`gap(...)`、`macd(...)` | 窗口必须正整数常量 ≤1000；只用白名单函数，否则明说不支持 |
| 把 `K线形态` 写成买入条件或宣称有效 | 白名单没有形态列/函数；K 线分仅排序、未验证 |
| 直接覆盖已有 stage 或编一个像 `foo.stage.json` 的文件 | 先检查存在性；需要替换时先征得明确同意；文件名与 `stage_id` 一致 |
| 校验失败就改引擎/放宽测试 | 只按 `errors[].path` 改 JSON；无法解决就停下报告 |
| 示例/校验通过后说“能赚钱/策略有效” | 静态校验 ≠ 回测 ≠ 样本外有效；报告局限，不承诺收益 |
| 自己编造回测数字或把例子当推荐 | 只报告实际运行输出；示例仅用于格式演示，不是推荐 |
