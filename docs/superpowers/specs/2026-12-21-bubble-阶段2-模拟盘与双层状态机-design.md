# Bubble 阶段 2：模拟盘 + 双层状态机 设计文档

> **勘误块（2026-12-21 21:25 起，最高优先级）**
>
> 本文是阶段 2 的历史设计，**正文保留原貌**。文中“次日开盘委托 / 首日只生成委托 / 盘中止损价”等旧设计已被用户 2026-12-21 21:25 的决定与阶段 4 设计 §4、§12.3.2 取代：旧 Stage 2 `paper` 已迁移为**同日 T 日收盘成交**，`state.pending_order` 保留 9 键兼容但新运行恒为 `null`（任何非空旧 pending 状态在加载/运行/`status`/`promote` 时显式拒绝，提示按新规则新建账本）；`orders.csv` 仍为既有 **6 列**（`order_date,exec_date,side,shares,status,reason`，不是 8 列），`order_date=exec_date=T`；`stop_loss_price` 不再成交（由收盘 `stop_loss`/`exit` 条件承担），`take_profit_price` 仍为盘中止盈；旧“次日开盘”是上一轮误记，不是用户口径。风险 overlay 规则不变、仍未验证且默认关闭；阶段 3 永久/家庭/风控研究不改。现行规则与旧路径迁移见 `docs/rule-corrections.md`、阶段 4 设计 §4/§12.3.2、`task-A-report.md`、`task-B-report.md` 与 `docs/stage2-runbook.md`。Stage 4 新主链路见 `docs/stage4-runbook.md`。

日期：2026-12-21
状态：**已批准（2026-12-21，用户"现阶段设计批准"）**
用户提醒（待办）：**后面要回测上证指数，验证条件 D（下跌后第一次收盘站上 MA5 不算牛市）是否成立/是否值得保留**。
上游路线：五阶段路线图的**阶段 2**（模拟盘 + 双层状态机）
上游交付：阶段 1 闭环验证（556 项测试、真实联网冒烟完成）

## 一、意图与为什么

Bubble 的终极目标（用户原文）："帮散户避开机构&游资围剿，真正实现财务自由、在市场上赚到养老金的交易系统"；只考虑 A 股与大陆市场；以结果为导向、以"药物从实验室到临床再到上市"比喻"交易系统从构思 → 历史回测 → 模拟盘 → 实盘"。用户明确写道：

- "**只通过历史行情验证通过可不行，因为历史行情不代表未来表现，所以需要通过模拟盘实际操作一段时间验证可行性**"。
- "**通过历史行情和至少 3 个月有实际模拟交易数据支撑的有效模拟盘验证后，再把交易系统投入到实盘开始产出**"。
- "**对'未经模拟盘验证状态'和'已进入实盘验证状态'的交易系统进行完全隔离**"。
- "**模拟真实股民去操作，我打算用类似百度 apollo 那种双层状态机来让程序而非 AI 去判断市场状态再分析仓位配置最后对症下药**"：Top Layer = Scenario 状态机（牛市/震荡市/熊市）；Bottom Layer = Stage 状态机（特定市场场景下的交易系统，默认 stage 为空仓策略）；Task = 被 Stage 调度的最小执行单元（买点、止盈止损平仓点）。
- 加分项 task：孕线、阳包阴、身怀六甲等反转形态"可以在开仓选择中加分但不单独成为 stage（不过这个技术形态是否在 2026 年还有效就要看回测表现了）"。
- "**每个账号的 stage 互不相通**"；每个 stage 可通过 zip/json 在不同账户间分享（本阶段不做分享）。

五阶段路线图对阶段 2 的验收口径：**让系统每天收盘后自己运行，不用用户动手**；模拟账户持仓/成交/净值落文件；每日取数、算信号、撮合、记净值、写日志；三个账本相互隔离（未验证 / 已验证【模拟满 3 个月】/ 待实盘）；**连续 5 个交易日无人值守也能自动运行**。Linux 端未来只保留模拟盘和实盘自动交易功能，所以本阶段核心必须是**纯 Python CLI、不含 AI 决策、不含 GUI 依赖**。

阶段 1 已具备：受限表达式 DSL 与 `SignalSpec` 求值（`bubble/signal.py`）、前复权日线取数与缓存（`sources.py`）、单标的撮合引擎（`engine.py`）、成本上限（`cost.py`）、组合回测（`portfolio.py`）、历史广度表（`breadth.py`）、端到端 CLI（`pipeline.py`）、`stages/尾盘绝技.signal.json`。阶段 2 的接缝是：`pipeline` 是"一次性历史回测"，而模拟盘需要"逐日增量、可审计、幂等、无人值守"，且需要一个调度层决定"今天用哪个 stage"。

## 二、目标

1. **模拟账本**：`cash / positions / pending_orders / equity / trades / orders / events` 落到文件；净值按当日收盘盯市；成本用现行上限逐笔扣减。
2. **逐日增量运行**：一条命令 `python -m bubble.paper run --book <id>` 完成"取数 → 补昨日委托撮合 → 盯市 → 顶层判场景 → 底层选 stage → 求值 task → 生成明日委托 → 落盘/日志"；**重复运行同一天不得重复成交**（幂等）。
3. **双层状态机**：顶层 Scenario（牛市/震荡市/熊市/数据不足）按尾盘绝技开仓前提（大盘站上 MA5、上涨家数、跌停家数）逐日判定；底层 Stage 状态机按场景选择 SignalSpec，**默认空仓（只禁新开仓、不强制卖出）**；Task 由 `evaluate_expression` 逐条件求值，不另造执行引擎（也不改 `signal.py` 的列白名单）。
4. **三账本隔离**：`unvalidated`（未验证）/ `validated`（已验证，模拟满 3 个月）/ `pending_live`（待实盘）目录、状态、晋级命令相互隔离，晋级需显式命令并留审计。
5. **加分项形态**：实现孕线/阳包阴/身怀六甲检测，记录 `bonus_score` 到日志；有效性未经回测验证前**默认不参与买入决策**（权重 0）。
6. **调度可插拔**：核心 CLI 与"谁每天触发"解耦，支持 WorkBuddy 定时自动化 / Windows 任务计划程序 / cron / 手动；提供离线连续 5 个交易日无人值守回放测试。
7. **可观测**：`python -m bubble.paper status --book <id>` 打印场景、stage、持仓、待成交委托、净值、晋级进度、未评估规则。

## 三、非目标

- 不做实盘下单、不接券商通道（阶段 5）。
- 不做风控/仓位上限/黑天鹅全局止损（阶段 3）；因此本阶段**不设强制降仓逻辑**。
- 不做 AI 填公式、复盘、个人财报、指南针联动、薄界面（阶段 4）。
- 不做 GUI、不做 exe、不做 Linux 打包（阶段 5）。
- 不做分时/秒级行情；尾盘绝技的 `unevaluated_rules` 分时规则**本阶段仍不评估**，但必须每日在事件日志中声明。
- 不做多标的组合模拟盘（阶段 1 的 `portfolio` 未并入 CLI，本阶段沿用单标的账本）。
- 不做 stage 的 zip/json 跨账号分享（阶段 5）。
- 不改 `bubble/data.py`、`adjust.py`、`stage.py`、`formula.py`、`cost.py`、`main.py` 六个受保护模块；不改既有 556 项测试的断言。

## 四、反目标（出现这些就算失败）

- 把模拟盘实现成"每次从历史起点重跑一遍回测、取最后一天持仓"：这会重写历史成交、丢掉真实委托/未成交/停牌/晋级证据，拿不出可审计的 3 个月模拟账本。
- 用当日收盘价算出的信号在**当日收盘**成交（未来函数）；或把"次日开盘"委托静默顺延到任意一天成交。
- 市场广度/指数当日数据缺失时，把 `up_count`、`limit_down_count` 当 0/NaN 静默算成"条件不成立"，让账本看起来正常跑完。
- AI（而非程序）判断市场状态或决定买卖；调度层只负责触发与搬运数据，所有判断与撮合在 Python 内完成。
- 未验证账本与已验证/待实盘账本共用状态文件或相互覆盖；自动晋级实盘。
- 悄悄把加分项形态计入买入决策，或声称孕线/阳包阴在 2026 年仍有效。
- 为跑通模拟盘而调低成本参数或改动涨跌停/T+1/停牌规则。

## 五、约束

- 只做 A 股与大陆市场；均线与价格口径默认**前复权**；沿用 `signal` 1=买 / 0=卖；`signal_depends_on_close` 必填；timing 枚举 `尾盘` / `次日开盘`。
- 成本默认不可调低：佣金 3‰（最低 5 元，双向）、印花税 0.5‰（卖出）、过户费 0.01‰（双向）、滑点 0.1%（双向）。
- 撮合约束沿用引擎：整手 100 股、T+1（买入当日不可卖）、停牌（volume<=0/NaN）不成交、涨跌停不成交（主板 9.7% 容差、ST 5%、创业板/科创板 20%）、失败订单当日作废不顺延。
- 数据覆盖：个股/指数用 `sources.fetch_daily`（baostock 主 + akshare 备 + `data/cache` 缓存），`validate_coverage` 7 天容差；**本地 `data/derived/breadth.csv` 只到 2025-03-31**，而当前日期为 2026-12-21，故模拟盘必须接"每日增量广度"（见 §7.5），否则当日 `up_count`/`limit_down_count` 无法评估。
- Tushare 是 **MCP 连接器**（已实测 `trade_cal`/`daily`/`adj_factor`/`index_daily`/`fund_daily` 可用），不是 Python 库，Python 侧不能直接调用；akshare 依赖的东财 `push2his.eastmoney.com` 当前会断连，不能作为每日无人值守的唯一数据源。
- 所有文件只写在 `C:/Users/July Workshop/Desktop/Target/Bubble V0.1` 内；工作区不是 git 仓库，不做 commit，版本记录写台账。
- 测试默认离线（fake/monkeypatch 数据源与时钟）；真实联网运行与"连续 5 个交易日挂机"单独验收，不作为单测。
- 所有文本 UTF-8；`stock data/*.csv` 为 GB18030（已有回退逻辑）。

## 六、方案比较（建议 A，待批准）

| 方案 | 做法 | 取舍 | 结论 |
|---|---|---|---|
| **A（建议）** | 复用 `signal.evaluate_expression` / `required_lookback` 的条件求值与 `engine` 的撮合语义（不整段重跑），新增 `bubble/paper.py`（纯函数逐日增量账本）、`bubble/scenario.py`（双层状态机调度）、`bubble/patterns.py`（形态加分记录）、CLI 与 JSON/CSV 账本文件；调度交给外部（WorkBuddy 自动化/任务计划/cron） | 不破坏 556 项测试；核心纯 Python 可未来搬去 Linux；决策权全在程序；需自写幂等账本与每日广度搬运 | **采用** |
| B | 每日把"从起点到今天"整段回测重跑一遍，取最后一天持仓/净值当模拟盘 | 最省事，但没有真实委托、未成交、停牌、晋级证据；历史成交天天被重写；违背"实际模拟交易数据"与"完全隔离" | 否决 |
| C | 引入 vnpy / backtrader / rqalpha 的实盘/模拟撮合模块 | 现成事件引擎，但与自研前复权/成本/信号契约冲突，许可与维护成本高，且用户已定"自研引擎 + 借鉴开源"路线 | 否决 |

## 七、架构与具体设计

### 7.1 三个隔离账本

```
data/paper/
  unvalidated/<book_id>/    # 未验证（新建账本默认落这里）
  validated/<book_id>/      # 已验证（模拟满 3 个月且显式晋级）
  pending_live/<book_id>/   # 待实盘（从 validated 显式晋级，仅隔离存放）
  每个 <book_id>/:
    book.json       # id, status, created_date, code, spec_path, scenario_config,
                    # initial_capital, last_run_date, trading_days, promotion 依据
    state.json      # cash, positions[{code, shares, buy_date}], pending_orders[],
                    # scenario, stage_path, scenario_streak, latch
    equity.csv      # date, cash, market_value, equity, scenario, stage
    trades.csv      # 成交：date, side, price, shares, code, cost, reason
    orders.csv      # 委托：order_date, exec_date, side, price, shares, status, reason
    events.jsonl    # 每日运行/状态切换/晋级/错误/未评估规则/加分项记录
```

- `status` 由所在目录决定，不由 `book.json` 里可随手改的字段决定；CLI 加载时交叉校验，不一致即报错。
- 账本创建 `init --book <id> --code <code> --spec <spec.json> [--capital 100000]`；一个账本绑定**一个标的一个 SignalSpec**（沿用阶段 1 单标的裁定）。
- 晋级只能用 `python -m bubble.paper promote --book <id> --to validated|pending_live`，写审计事件并检查晋级条件；`pending_live` 只做隔离快照，**不接任何实盘接口**。原账本不删除。

### 7.2 逐日增量 CLI（核心）

`python -m bubble.paper run --book <id> [--date YYYYMMDD]`（`--date` 省略=数据里最新可用交易日）：

1. 加载并校验账本（目录/status/`book.json`/`state.json` 交叉一致；参数有限正数）。
2. 定交易日：取 `code` 与 `index_code` 的缓存/在线日线，**最新共同交易日**为候选日；非交易日或候选日数据缺失则报错，不静默跳过。
3. 幂等/漏跑检查：`last_run_date >= 候选日` → 打印"已运行、无操作"并退出 0；`last_run_date` 落后于候选日时**自动按交易日顺序补跑缺失交易日**（每日本次最多 10 天，超出报错要求人工确认），逐日调用 `step_paper_day`，订单"当日作废"语义在补跑的每一天各自成立；不允许倒退重跑（离线回放测试另有 `--replay` 路径）。
4. 取数：个股与指数 `fetch_daily`（扩展预热 `max(120, required_lookback*2)` 自然日）→ `build_qfq_prices` → `validate_coverage`；广度读历史表 + 每日增量表并**校验候选日及其预热区间覆盖**。任一来源当日数据缺失/覆盖不足 = **硬失败**：返回 2、不落盘、不推进 `last_run_date`、仅追加一条错误事件，由调度层重试；不静默按"数据不足→空仓"推进（`数据不足` 状态只用于预热回看不足，见 §7.3）。
5. **先撮合昨日委托**：用当日 `open_qfq` 执行 `pending_orders`（整手、T+1、停牌、涨跌停、成本 `DEFAULT_PARAMS`）；未成交标记 `expired`（当日作废不顺延）。盘中止盈/止损价列存在时按引擎同口径撮合，止损优先，离场后 latch。**买入股数**：纸面账本按"含买入成本后现金不为负"的最大整手（`shares*price + cost <= cash`）；既有 `engine._buy` 未预留成本、极端时会差 1 手，此为纸面账本更严口径，对账测试选不受此边界影响的样本。
6. **盯市**：按当日 `close_qfq` 计算 `market_value` 与 `equity`，追加 `equity.csv`。
7. **顶层 ScenarioMachine**（见 7.3）：只用 ≤ 当日数据判定（每日按尾盘绝技开仓前提判定，不设滞回）；切换写事件。
8. **底层 StageMachine**（见 7.4）：按场景取 SignalSpec；默认 `null` = 空仓（只禁止新开仓，不强制卖出）。
9. **Task 求值（事实来源的裁定）**：复用 `signal.evaluate_expression` 与 `required_lookback(spec)`，在扩展区间工作帧上**逐条件求值** entry/exit/stop_loss/`take_profit_condition`/`take_profit_price`/`stop_loss_price`（工作帧组装与阶段 1 同口径：`open/high/low/close = *_qfq`、`prev_close=close.shift(1)`、`market_close` 与广度按 date left merge、逐行 board、`is_st`）。表达式引用列在预热后出现 NaN 必须显式报错。**账本真实持仓是唯一事实来源**：`evaluate_signals` 内部状态机从 `position=False` 起算且不读账本，与挂单失败、停牌、离场 latch、切换 stage 后的真实持仓可能背离，因此**不把它的 `signal` 列当作委托依据**；仅在离线测试里用整段 `evaluate_signals` + `run_backtest` 做对照验证（见 §十）。若求值结果与 `evaluate_signals` 对照不一致，记录对账事件并以账本持仓 + 条件真值 + latch 为准。
10. **生成明日委托**：由「账本持仓 + 当日条件真值 + latch」纯函数决定。**买入**：当日场景映射的 stage 非空、且该 stage 的 `entry` 全真、且空仓 → "次日开盘买"；**卖出**：只由**持仓所属交易方法**（建仓时记在该持仓上的 `owner_spec`，与当日场景无关）的 `exit`/`stop_loss`/`take_profit_condition` 任一真触发 → "次日开盘卖"（场景切到空仓不产生卖单，风控强制卖出留阶段 3）。挂单价/止损价列按引擎同口径带入次日委托；`entry_timing=次日开盘`，`signal_depends_on_close=true` 时尾盘回退次日开盘；当日信号绝不当日成交，未成交委托当日作废不顺延。
11. 落盘 `state.json`/`orders.csv`/`trades.csv`/`equity.csv`/`events.jsonl`（先写临时文件再原子替换，避免半截账本）；打印摘要。
12. 错误统一 `错误：...` 到 stderr、返回码 2；账本已部分落盘时记录错误事件，不吞异常。

**纯函数内核**：`step_paper_day(state, day_data, config) -> (new_state, trades, orders, events)` 不含 IO、不含时钟、不含网络，全部测试离线 fake；CLI 只做"读文件 → 调纯函数 → 写文件"，因此可用 5 天合成数据做无人值守回放。

### 7.3 顶层 Scenario 状态机（短线牛熊由尾盘绝技前提条件定义）

- **整理稿检索结论**：用户《Bubble项目说明完整整理版》只写"将市场分成牛市、震荡市、熊市 3 个状态"，**没有给量化定义**；曾大鹏《尾盘绝技》整理稿中出现"牛市/熊市/震荡"但都是叙述性文字（如"行情好我们就做，行情不好就坚决空仓"），**没有正式的牛/震/熊判定规则**，它给出的可执行标准是"**市场能见度**"（开仓前提三条）。
- **因此（用户指示，2026-12-21）**：短线市场状态直接用尾盘绝技的**开仓前提（市场能见度）三条**来定义。记三条前提为：
  - **口径更新（用户指示，2026-12-21）**：现行 A 股规则已改为所有股票都有盘后交易，且本地日线数据没有 14:50 数据；因此**回测与模拟盘统一按收盘价（15:00 收盘）计算，原教材适用于旧规则的"尾盘 14:50 左右（或最后 5-10 分钟）判断能见度"延后到 15:00 收盘判断能见度**。即 B/C 两条的统计时点 = 当日收盘（收盘价口径），与本地 `breadth.csv`（收盘价派生）及 Tushare 收盘数据（`daily`/`daily_basic`）完全一致，不再需要分时数据。曾大鹏教材原文的 14:50 表述保留在 `stages/尾盘绝技.json` 作为原始规则记录，不改动；执行口径以本节为准。买入确认/盘中买入/精确止盈等其它分时规则仍列 `unevaluated_rules` 不评估。
  - **A**：大盘（`formula.calibration.index_code`，默认 `sh000001` 上证指数）当日收盘价站上 5 日均线 → `market_close > ma(market_close, 5)`；
  - **B**：**15:00 收盘时**全市场上涨家数（收盘价 > 前收盘）≥ 1800 → `up_count >= 1800`（`formula.calibration.breadth_up_threshold`，第一版不采用放宽值 1700；包含 ST、剔除停牌）；
  - **C**：**15:00 收盘时**全市场自然跌停家数 < 15 → `limit_down_count < 15`（`formula.calibration.limit_down_threshold`，收盘封死跌停、排除 ST；创业板/科创板 20%、主板 10% 口径）。
  - **D（用户追加，2026-12-21，防假反转）**：上证指数在**一轮下跌后第一次收盘价站上 MA5** 的那一天不算牛市。量化为：当日 `close > MA5`，且此前连续 `K` 个交易日（默认 `K=5`，即一周）每个交易日收盘价都在 MA5 下方 → 当天视为"下跌后第一次站上 MA5"，`D=False`；否则 `D=True`。若次日继续站在 MA5 上方，则不再是"第一次"，`D=True`；若次日又跌回 MA5 下方，下一次重新站上 MA5 时仍按第一次处理（再次 `D=False`）。`K` 写入 `config/scenario_rules.json`（`false_reversal_lookback_days`）可调；D 由 `scenario.py` 用指数 `market_close` 与 `MA5` 直接算，不需要改 DSL 白名单。预热需多 `K` 根指数 K 线。
- **状态定义（用户已确认，2026-12-21）**：
  - **短线牛市** = **A 且 B 且 C 且 D** 四条同时满足 → 唯一允许挂尾盘绝技的状态；
  - **震荡市** = **只满足 A、B 两条**（即 `A 且 B 且 非C`；C 不满足，D 不参与震荡判定）；
  - **熊市** = **除此以外全是熊市**（含不满足 A/B 的、只满足 1 条的、以及 A、B、C 都满足但 D 不成立的那一天）；
  - **数据不足** = 所需预热回看不足（如 MA5 或 D 的 `K` 根回看不足）→ 按空仓处理并记事件；与"当日数据缺失"不同，后者按 §7.2-4 硬失败。
  - 说明：因为只有牛市挂策略，震荡/熊市都空仓，所以"震荡 vs 熊市"的细分只影响状态标签、日志与统计，不影响买卖（如 A、B、C 齐全但 D 不成立时按规则归熊市→不允许开仓）。
- **不设滞回**：既然"严格执行尾盘绝技开仓前提"，牛市判定就必须当日满足即生效、当日不满足即失效；前一天是不是牛市不影响今天。状态每日按当日 A/B/C/D 重新判定（`streak` 仅作记录），切换写 `events.jsonl` 记前后状态与 A/B/C/D 真值。若用户以后想加滞回，可在 `config/scenario_rules.json` 配置。
- **长线投资不套用短线牛熊**：用户说明"后面涉及长线投资主要看市盈率 PE，长线投资可以忽略短线牛熊"——场景状态机只服务短线 stage；未来长线 stage 按 PE 等估值口径单独判定，本阶段不实现。
- 规则配置在 `config/scenario_rules.json`：数值口径 `index_ma_window`(5)、`breadth_up_threshold`(1800)、`limit_down_threshold`(15)、`false_reversal_lookback_days`(5)；A/B/C/D 由 `scenario.py` 按这些数值直接计算（语义等价于 DSL，**不改 `signal.py` 白名单**），阈值默认与 `formula.calibration` 同源（`index_code`、`breadth_up_threshold`、`limit_down_threshold`），**不得引用当日之后数据**。`signal.ALLOWED_COLUMNS` 既有测试锁定的 9 列不含 `total`，场景判定不使用 `total`（`breadth_online.csv` 仍保存 `total` 供审计/报告）。
- 判定在"盯市之后、生成委托之前"完成；**切换当日只改状态不立即交易**，所有交易统一走次日开盘委托。

### 7.4 底层 Stage 状态机与 Task

- 映射配置**每账本独立**（`book.json` 的 `stage_map`）：`{"bull": "<spec path or null>", "oscillation": null, "bear": null, "insufficient": null}`；`config/state_machine.json` 只作为新账本初始化模板。理由：用户原文"每个账号的 stage 互不相通"，全局配置会让账本互相影响。**默认（用户已确认，2026-12-21）：只在 `bull` 挂 `stages/尾盘绝技.signal.json`，`oscillation`/`bear`/`insufficient` 全部空仓（`null`）**；并且**严格执行尾盘绝技的开仓前提**——`stages/尾盘绝技.signal.json` 的 11 条 `entry` 表达式原样逐条求值（前 3 条即 §7.3 的 A/B/C 市场前提，后 8 条为个股买入条件），不删减、不简化、不因已判牛市而跳过 `entry` 条件；加载时校验 spec 路径存在、`load_signal_spec` 通过、`formula` 口径一致。
- **"空仓"语义（用户已明确，2026-12-21）**：空仓（`stage=null`）只表示**不允许新开仓**（不产生"次日开盘买"），**不对既有持仓产生任何卖单**。已有持仓只由**建仓时登记在该持仓上的交易方法 `owner_spec`**（买它时用的那套 stage 的 `exit` / `stop_loss` / `take_profit_condition`）管理——场景切到震荡市/熊市后，是否卖出完全由这套交易方法的规则决定；风控层面的强制降仓/清仓留到阶段 3 再讨论，本阶段不做。
- `Task` **不是状态机层级**：Task = 被选中 stage 内由 `evaluate_expression` 逐条求值的最小执行单元（entry/exit/stop_loss/take_profit 条件、挂单价、加分项形态），调度器只负责"选哪个 stage"和"把 task 结果 + 账本持仓翻译成次日委托"，不另写撮合状态机。
- 加分项：`bubble/patterns.py` 提供孕线、阳包阴、身怀六甲的布尔序列检测（只用 ≤ 当日 OHLC），产出 `bonus_score` 记入 `events.jsonl`；**默认权重 0，不进入买入决策**，文档中明确"有效性未经 2026 年回测验证"。

### 7.5 每日增量市场广度（阶段 2 关键缺口）

- `data/derived/breadth.csv` 是 2010-01-04 ~ 2025-03-31 的历史派生表；模拟盘每天需要当日 `up_count / limit_down_count / total`。**首跑前必须回填 2025-04-01 至启动日**：场景前提（`up_count`/`limit_down_count`）与信号表达式对整个工作帧的广度列有 NaN 即报错，不回填首跑必挂。回填同样由调度层用 Tushare MCP `trade_cal` 枚举交易日 + `daily(trade_date)`/`daily_basic(trade_date, limit_status)` 逐日计算并落盘，CLI 启动前校验连续覆盖（缺任何交易日即报错，不静默跳过）。
- 设计：新增 `data/derived/breadth_online.csv`（同样列 `date, up_count, limit_down_count, total`），由**调度层**在收盘后追加当日一行；`bubble.paper` 只读、合并两张表、对候选日及其预热区间做严格覆盖校验，缺失/不连续即按 §7.2-4 硬失败 + 错误事件，绝不静默当 0 或 NaN。
- 增量行的生成方式（**需用户确认，见 §11**）：
  - 方案 1（推荐）：WorkBuddy 定时自动化在收盘后（15:00 收盘口径）用 Tushare MCP 的 `daily(trade_date)`（全市场日线 `pct_chg` → 上涨家数）与 `daily_basic(trade_date, limit_status)`（涨跌停状态 → 跌停家数）算出上涨/跌停家数，落 CSV 后调用 `python -m bubble.paper run`。AI 只搬运数据，不判断市场、不决定买卖。
  - 方案 2：纯 Python 用 baostock 逐只查询（5368 只，慢，仅兜底）；akshare 实时快照受东财断连影响，不作唯一来源。
  - 两种方案都把"算广度"与"跑账本"解耦，保证核心 CLI 纯 Python、可搬去 Linux（届时改用 cron + 在线数据适配）。

### 7.6 晋级与 3 个月验证（用户已确认，2026-12-21）

口径参照用户提供的《邢不行量化_class2-class9_整理稿.py》class7「策略评价指标」：收益（总收益/年化）、风险（最大回撤）、性价比（年化收益 ÷ |最大回撤|，课程原话"这个值 > 1，说明策略值得进一步探索"）、相对大盘的年化超额、胜率、日收益标准差。最大回撤用 `expanding().max()` 法并记起止日期；年化公式 `pow(1+总收益, 365/自然日数)-1`；基准取账本 `formula.calibration.index_code`（默认 `sh000001` 上证指数）同期。

- `unvalidated → validated` 全部满足才允许（**实现者默认中的用户已确认项**）：
  1. 模拟时长：`trading_days >= 60` 个交易日（约 3 个月），期间无漏跑；
  2. 交易样本：至少 5 笔完整平仓交易（FIFO 一买一卖配对为 1 笔）；
  3. 收益：区间总收益 > 0，且年化收益 > 同期上证指数年化收益（超额 > 0）；
  4. 回撤：最大回撤 ≤ 15%；
  5. 性价比：年化收益 ÷ |最大回撤| ≥ 1（无回撤且总收益 > 0 时视为通过）；
  6. 账本完整：无未处理错误事件；
  7. 必须显式命令 + 人工确认，**不自动晋级**。
- 只展示、不设门槛的参考项：胜率（盈利平仓笔数/总平仓笔数）、盈亏比（平均盈利/平均亏损）、平均每笔收益、日收益标准差、最大回撤起止日期、最大单笔亏损、交易次数。
- 以上阈值全部写在 `book.json`（或 `config/promotion.json`）可配置，随时可改。
- `promote` 一律**复制快照**到新 status 目录，原账本冻结（标记 `promoted_at`、不再由调度触发），不移动、不覆盖；`validated` 作为独立账本可继续每日 run；`pending_live` 复制后不跑（阶段 2 无实盘接口）。
- `validated → pending_live`：显式命令，复制为独立账本目录并保留原账本；`pending_live` 只标记"待实盘"，阶段 2 不接任何下单接口。

### 7.7 调度与验收

- 核心 CLI 不内置调度器；交付 `docs/…/阶段2运行说明` 或在设计批准后写进实施计划：WorkBuddy 定时自动化 / Windows 任务计划程序 / cron 三种触发方式任选，命令都是 `python -m bubble.paper run --book <id>`（幂等保证重复触发无害）。
- 离线验收：连续 5 个交易日合成数据回放，断言净值连续、成交不重复、场景/空仓切换正确、日志完整、幂等重复运行无副作用。
- 真实"连续 5 个交易日无人值守"需**日历时间**与用户选定的调度方式；本阶段交付机制与回放测试，实际挂机由用户在实现完成后启动，属部署验收而非单测。

## 八、文件结构（预计）

| 文件 | 职责 |
|---|---|
| `bubble/paper.py`（新） | 账本数据结构、`step_paper_day` 纯函数、读写/晋级/状态查看 CLI |
| `bubble/scenario.py`（新） | Scenario 顶层状态机（尾盘绝技开仓前提 A/B/C → 牛/震/熊/数据不足）+ Stage 底层映射加载 |
| `bubble/patterns.py`（新） | 孕线/阳包阴/身怀六甲检测与 `bonus_score` |
| `config/scenario_rules.json`、`config/state_machine.json`（新） | 场景规则与场景→stage 映射 |
| `data/derived/breadth_online.csv`（新，运行产物） | 每日增量广度 |
| `data/paper/{unvalidated,validated,pending_live}/<book_id>/`（新，运行产物） | 三个隔离账本 |
| `tests/test_paper.py`、`test_scenario.py`、`test_patterns.py`、`test_paper_cli.py`（新） | 离线单测与 5 日回放 |
| 既有 `bubble/signal.py`、`engine.py`、`sources.py`、`breadth.py`、`cost.py`、`data.py`、`report.py` | 复用为主；若必须改动只允许**可选扩展**，不得改既有断言 |

## 九、留给实现者的默认决定（无需再问，用户可否决）

1. 一个账本 = 一个标的 + 一个 SignalSpec（沿用阶段 1 单标的裁定）。
2. 账本目录名用 `<book_id>`（字母数字与连字符），CLI 显式 `--book` 与 `--status` 交叉校验。
3. 场景状态每日按尾盘绝技开仓前提 A/B/C + D（防假反转，默认 K=5）判定（不设滞回）：牛市=A且B且C且D；震荡市=只满足 A、B 两条（A且B且非C）；其余全是熊市；数据不足（预热不够）按空仓处理。
4. **场景切换不强制卖出**：空仓只禁止新开仓；已有持仓只由建仓时的 `owner_spec`（交易方法）的止损/平仓/止盈条件管理；风控强制降仓/清仓留阶段 3。
5. 加分项形态权重 0，只记录不决策。
6. 晋级标准按 §7.6（用户已确认）：60 交易日 / ≥5 笔完整平仓 / 总收益 > 0 且年化 > 同期上证指数年化 / 最大回撤 ≤ 15% / 年化÷最大回撤 ≥ 1 / 无未处理错误 / 显式命令 + 人工确认。
7. 同一交易日重复运行 = no-op；不允许倒退重跑（`--replay` 仅测试路径）。
8. 账本文件先写临时再原子替换；所有错误记 `events.jsonl` 并返回 2。
9. 交易日由"个股与指数日线的最新共同交易日"判定，不额外引入交易日历 API。
10. 漏跑自动按交易日顺序补跑（单次上限 10 天），超出报错要求人工确认。
11. 当日/预热区间数据覆盖不足 = 硬失败（返回 2、不落盘、不推进 `last_run_date`），"数据不足"状态只表示预热回看不足。
12. 晋级一律复制快照 + 冻结原账本；场景→stage 映射每账本独立，`config/` 只作初始化模板。
13. 场景规则不用 `total`（DSL 白名单被既有测试锁定）；改用 `up_count >= 1800` 绝对阈值。

## 十、验收标准

- `python -m pytest -q -W error tests` 全过（556 项既有断言不动 + 新增用例）。
- 5 日离线回放：连续 5 个交易日无人值守自动推进、净值/成交/日志齐全、幂等重复触发无副作用；补跑缺失交易日路径、硬失败时不落盘不推进 `last_run_date` 均有测试。
- 对账验证：同一段合成数据、同一 spec 下，纸面账本的逐日成交与 `evaluate_signals` + `run_backtest` 整段回测结果一致（成本、涨跌停/停牌、T+1、次日开盘口径），用于钉住 §7.2-9 的两条路径不背离。
- 双层状态机：牛市/震荡/熊市/数据不足四态（按尾盘绝技前提 A/B/C + D 逐日判定，无滞回；D=下跌后首次站上 MA5 不算，K 可配）、场景→stage（默认仅牛市挂尾盘绝技，其余空仓）、空仓不强制卖出（持仓仅由 owner_spec 管理）、Task 委托生成均有测试。
- 三账本隔离：`unvalidated` 与 `validated/pending_live` 状态文件互不干扰，晋级留审计、不自动晋级。
- 真实联网冒烟（用户授权后）：用最近可用交易日跑 1 天账本，确认取数/广度/撮合/落盘链路。
- 真实连续 5 日挂机：需用户选定调度方式后按日历时间验收（不计入实现阶段）。

## 十一、需用户确认的问题（builder check 后的"theirs"清单）

1. **每天由谁触发、当日广度与历史回填从哪来（用户已答，2026-12-21）**：最终成品希望是 **exe 程序自动开始**（阶段 5 打包时把"闹钟"内置进 exe 或走 Windows 任务计划）；**开发阶段怎么方便怎么来** → 采用「WorkBuddy 定时自动化 + Tushare MCP 算当日（并回填 2025-04-01 起）上涨/跌停家数落 CSV + 纯 Python CLI 跑账本」。因此核心 CLI 必须与调度层解耦（纯 Python、无 AI 决策），阶段 5 只替换触发壳。
2. **晋级数值口径（用户已答，2026-12-21）**：按推荐标准——60 交易日 / ≥5 笔完整平仓 / 总收益 > 0 且年化 > 同期上证指数年化 / 最大回撤 ≤ 15% / 年化÷最大回撤 ≥ 1 / 无未处理错误 / 手动确认（详见 §7.6）。
3. **默认场景→stage 映射（用户已答，2026-12-21）**：只在"牛市"挂尾盘绝技，其余状态空仓；并且"严格执行尾盘绝技的开仓前提"（11 条 `entry` 表达式原样全部求值，不删减）。短线状态定义用户已确认：**牛市 = A∧B∧C∧D，震荡市 = 只满足 A、B 两条（A∧B∧¬C），其余全是熊市**；D = 上证指数在一轮下跌后第一次收盘站上 MA5 不算（量化默认：此前连续 K=5 个交易日收盘在 MA5 下方、当日首次站上；K 待用户确认）。空仓不强制卖出已按用户指示写入 §7.2-10/§7.4。

## 十二、Builder check 回带裁定（2026-12-21）

派全新 general-purpose 子代理以"你拿到这份设计要写实施计划，还需要问什么"审查，共 6 问，处理如下：

| # | 审查问题 | 裁定 |
|---|---|---|
| 1 | 2025-04-01 至今的历史广度谁补？不补首跑必挂 | **已补进文档**：§7.5 明确"首跑前必须回填"，枚举交易日逐日算并校验连续覆盖；回填由调度层负责（并入 §11.1 用户确认项） |
| 2 | 委托以 `evaluate_signals` 内部状态机还是账本持仓为准 | **已裁定**：账本真实持仓唯一事实来源；改用 `evaluate_expression` 逐条件求值，并对账验证（§7.2-9/10、§十） |
| 3 | 场景 DSL 用了 `total`，但白名单被既有测试锁定 | **已裁定**：规则不用 `total`，改 `up_count >= 1800`；不改 `signal.py`（§7.3） |
| 4 | 当日广度/指数缺失是硬失败还是"数据不足→空仓"推进（原 §7.3/§7.5/§7.2-12 冲突） | **已裁定**：硬失败，返回 2、不落盘、不推进；"数据不足"仅指预热回看不足（§7.2-3/4、§7.3） |
| 5 | 漏跑多日怎么办 | **已裁定**：自动按交易日顺序补跑（上限 10 天/次），逐日执行"当日作废"语义（§7.2-3） |
| 6 | promote 移动还是复制、映射是全局还是每账本 | **已裁定**：复制快照 + 冻结原账本；映射每账本独立（§7.4/§7.6）；晋级阈值与默认映射仍属用户确认项（§11.2/§11.3） |

## 十三、已知限制 / 遗留

- 每日广度依赖在线数据搬运；Tushare 是 MCP 工具，Python 侧不能直连，Linux 部署时需另配在线广度来源。
- akshare 东财接口断连，只能作兜底；baostock 逐只遍历 5368 只虽可行但慢。
- 尾盘绝技分时规则仍不评估，每日事件日志须声明 `unevaluated_rules`。
- 3 个月模拟验证是日历等待（阶段 4 正好覆盖）；本阶段只交付可运行、可审计的机制。
- 实盘、GUI、exe、风控、仓位管理、复盘、财报、指南针联动、AI 填公式、stage 分享均不在本阶段。

## 十四、后续待办提醒（用户明确要求记住）

- **回测上证指数验证条件 D**：用上证指数历史数据回测"下跌后第一次收盘站上 MA5 不算牛市"这条规则是否成立（例如对比加 D 与不加 D 时，次日/后续指数表现与尾盘绝技信号胜率是否有改善），据此决定 D 保留、调整口径（如 K 的取值）或删除。属阶段 2 完成后的验证任务，不要遗忘。
- 首次运行模拟盘前用 Tushare MCP 回填 2025-04-01 至启动日的每日广度（`breadth_online.csv`）。
- 实现完成后在开发机启动 WorkBuddy 定时自动化并验证连续 5 个交易日无人值守；打包成 exe 时把"闹钟"内置（阶段 5）。
