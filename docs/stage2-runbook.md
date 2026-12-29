# Bubble 阶段 2 运行手册：模拟盘 + 双层状态机

> **勘误块（2026-12-21 21:25 起，最高优先级；操作章节已按新规则更新）**
>
> 本手册原写于“次日开盘委托”旧口径。用户 2026-12-21 21:25 明确要求**旧 Stage 1/2 一起改为收盘成交**（指旧 Stage 1 单标的信号链路与 Stage 2 `paper`；旧 `bubble/portfolio.py` 多标的资产配置不迁移、仍按开盘/再平衡原口径，见 `docs/rule-corrections.md` §3.4）；旧“信号只生成次日委托 / 首日只生成委托 / 盘中止损价 / pending 次日撮合”均为上一轮误记/旧设计，**不再有效**。现行 `paper`：每个 run 日 T 在收盘后评估，场景/条件 → 盘中止盈（仅 `take_profit_price`）→ 风控 → 当日至多一笔委托 → **T 日收盘成交全部买卖** → 盯市/落盘；没有隔夜 pending。**首日即可成交**；`state.pending_order` 保留 9 键兼容但新运行恒为 `null`，任何非空旧 `pending_order` 在加载/运行/`status`/`promote` 时显式拒绝（V0.1 无真实旧 `paper` 账本，按新规则新建账本，不静默迁移）。`orders.csv` 仍为既有 **6 列** `order_date,exec_date,side,shares,status,reason`（不是 8 列），`order_date=exec_date=T`，`filled` 或 `expired`，被拦当日作废不顺延；`stop_loss_price` 仅保留旧 spec 的求值/校验兼容、**不再成交**，止损由收盘 `stop_loss`/`exit` 条件承担；`take_profit_price` 仍为盘中止盈。`run` 打印 `下一委托：无（不生成次日委托，成交均在 T 日收盘）`；`status` 打印 `次日委托 无（成交均在 T 日收盘）`。风控 overlay 规则不变、仍未验证且默认关闭；阶段 3 永久/家庭/风控研究不改（永久/家庭仍按阶段 3 批准口径，见 `docs/stage3-runbook.md`）。详见 `docs/rule-corrections.md`、设计 §12.3.2、`task-B-report.md`。下方旧正文中其余历史叙述保留；操作请以本块与已更新章节为准。

- 日期：2026-12-21
- 适用对象：在本机（`C:/Users/July Workshop/Desktop/Target/Bubble V0.1`）操作、排查、验收 Bubble 阶段 2 模拟盘的人或代理
- 依据：设计文档 `docs/superpowers/specs/2026-12-21-bubble-阶段2-模拟盘与双层状态机-design.md`（§7.5 / §7.6 / 十四）、实施计划 `docs/superpowers/plans/2026-12-21-bubble-阶段2-模拟盘与双层状态机.md`，以及 `bubble/paper.py`、`bubble/breadth_online.py`、`bubble/scenario.py`、`bubble/promotion.py` 的实际实现
- 三条铁律：
  1. **所有判断都在 Python 里**：场景判定、选 stage、条件求值、撮合、记账、晋级评估全部由程序完成；AI / 调度层只负责"搬运广度数据 + 触发命令 + 原样汇报"，**不判断牛熊、不决定买卖**。
  2. **晋级必须人工**：只能用 `python -m bubble.paper promote ... --confirm` 显式执行，绝不自动晋级。
  3. **不编造数据、不手改账本**：广度只能通过 `python -m bubble.breadth_online add ...` 写入；`book.json` / `state.json` / CSV / `events.jsonl` 不要手工编辑。

> 当前状态提醒：本手册写作时（2026-12-21）**尚未执行**任何真实联网回填、真实冒烟或定时挂机。`data/derived/breadth.csv` 只覆盖到 `2025-03-31`（3700 个交易日，2010-01-04 起），`data/derived/breadth_online.csv` 与 `data/paper/` 尚未创建。首次使用请按 §2 → §3 → §4 顺序操作。
>
> 条件 D **尚未验证、仅为约定口径**（用户明确要求记住，见 §7.1）。

---

## 1. 口径速览

### 1.1 顶层场景：短线牛 / 震 / 熊 / 数据不足

顶层 Scenario 状态机用尾盘绝技的开仓前提（市场能见度）+ 防假反转条件，逐日判定短线市场状态。口径数值在 `config/scenario_rules.json`：

```json
{
  "index_ma_window": 5,
  "breadth_up_threshold": 1800,
  "limit_down_threshold": 15,
  "false_reversal_lookback_days": 5
}
```

| 条件 | 定义 | 默认参数 |
|---|---|---|
| **A** | 上证指数 `sh000001` 当日收盘价站上 5 日均线：`market_close > ma(market_close, 5)` | `index_ma_window = 5` |
| **B** | **15:00 收盘时**全市场上涨家数 ≥ 1800：`up_count >= 1800`（含 ST、剔除停牌） | `breadth_up_threshold = 1800` |
| **C** | **15:00 收盘时**全市场自然跌停家数 < 15：`limit_down_count < 15`（收盘封死跌停，排除 ST；主板 10%、创业板/科创板 20%） | `limit_down_threshold = 15` |
| **D** | 非"下跌后第一次收盘站上 MA5"：若当日 `close > MA5`，且**此前连续 K=5 个交易日**每个交易日收盘价都严格低于当日 MA5 → 当天是"第一次收盘站上" → `D=False`；否则 `D=True` | `false_reversal_lookback_days = 5` |

- **D 的细节**：次日若继续站在 MA5 上方，不再是"第一次" → `D=True`；若次日又跌回 MA5 下方，下一次重新站上时仍按第一次处理（`D=False`）。
- **预热**：A 需要 5 根指数 K 线；D 还需要 K 根回看（最早有效索引为 `K + 5 - 1 = 9`，索引从 0 起算，即第 10 根 K 线）。此前 `A` 或 `D` 为 NA → 场景 = `insufficient`（数据不足，按空仓处理）。

| 场景 | 判定 | 默认 stage 映射 | 含义 |
|---|---|---|---|
| `bull` 牛市 | `A ∧ B ∧ C ∧ D` | `stages/尾盘绝技.signal.json` | **唯一**允许挂尾盘绝技的状态 |
| `oscillation` 震荡市 | `A ∧ B ∧ ¬C`（只满足 A、B 两条；C 不满足；D 不参与震荡判定） | `null`（空仓） | 只禁新开仓 |
| `bear` 熊市 | 其余全部（含 A、B、C 都满足但 D=False 的"首次站上"日、只满足 1 条的、不满足 A/B 的） | `null`（空仓） | 只禁新开仓 |
| `insufficient` 数据不足 | A/B/C/D 任一未成形（预热/回看不足） | `null`（空仓） | 只禁新开仓 |

- **不设滞回**：每天按当日 A/B/C/D 重新判定，前一天是不是牛市不影响今天；`streak` 只记录同态连续天数。
- **长线不套用短线牛熊**（长线未来按 PE 等估值口径单独判定，本阶段不实现）。
- 场景规则**不使用 `total`**，也不改 `signal.ALLOWED_COLUMNS`；`total` 仍保存在 `breadth_online.csv` 里供审计。

### 1.2 15:00 收盘口径（重要口径更新）

用户 2026-12-21 指示：A 股已全面实行盘后交易，且本地日线数据没有 14:50 数据；因此**回测与模拟盘统一按收盘价（15:00 收盘）计算**。原曾大鹏教材"尾盘 14:50 左右（或最后 5-10 分钟）判断能见度"的表述**延后到 15:00 收盘判断**：

- B（上涨家数）与 C（跌停家数）的统计时点 = 当日收盘，与本地 `data/derived/breadth.csv`（由收盘价派生）及 Tushare 收盘数据（`daily` / `daily_basic`）完全一致，不需要分时数据。
- 教材原文的 14:50 表述**保留在 `stages/尾盘绝技.json` 与 `docs/stages/尾盘绝技.md` 中不动**，仅作原始规则记录；执行口径以阶段 2 设计 §7.3、`config/scenario_rules.json` 与本手册为准。
- 仍依赖分时的规则（尾盘最后 5-10 分钟确认买入、盘中买入打底仓、保本出局、止盈三种模型的分时判定、埋伏加仓等）列在 `stages/尾盘绝技.signal.json` 的 `unevaluated_rules` 中，**不评估**，但每天会在 `events.jsonl` 的 `run` 事件里原样声明。
- 加分项形态（阳包阴 `bullish_engulfing`、孕线 `harami`、身怀六甲 `harami_cross`、`bonus_score`）只记录到 `bonus` 事件，**默认权重 0，不进入买入决策**；其 2026 年是否仍有效未经回测验证。

### 1.3 默认映射与"空仓"语义

- 默认（`config/state_machine.json`，建账时复制进每个账本的 `book.json`）：只在 `bull` 挂 `stages/尾盘绝技.signal.json`，`oscillation` / `bear` / `insufficient` 全部 `null`。
- **空仓 ≠ 清仓**：`stage=null` 只表示**不允许新开仓**（不生成新买单）；**不对既有持仓产生任何卖单**，场景切换当日只改状态不交易。
- 已有持仓只由**建仓时登记在该持仓上的 `owner_spec`**（买它时用的那套 stage 的 `exit` / `stop_loss` / `take_profit_condition`）管理——这是交易方法，不是风控；风控层面的强制降仓/清仓留阶段 3。
- **信号在 T 日收盘评估并当日收盘成交**：`entry_timing = 收盘`、`signal_depends_on_close = true`；满足条件即按 T 日收盘价成交，**不再生成次日委托/pending**；被涨停/跌停/停牌/资金不足拦截的委托**当日作废不顺延**，下一交易日重评。首日即可成交。
- 成交约束（与阶段 1 引擎同口径）：整手 100 股；T+1（买入当日不可卖）；停牌（`volume<=0/NaN`）不成交；涨跌停不成交（主板 9.7% 容差 / ST 5% / 创业板 20% / 科创板 20%）；成本默认不可调低（佣金 3‰ 最低 5 元双向、印花税 0.5‰ 卖出、过户费 0.01‰ 双向、滑点 0.1% 双向，见 `bubble.cost.DEFAULT_PARAMS`）。
- 纸面账本买入股数按"含买入成本后现金不为负"的最大整手（`shares*price + cost <= cash`），比引擎更严，边界样本可能与引擎差 1 手。
- **盘中止盈仅指 `take_profit_price`**：只对 T+1 可卖份额生效；`high >= take_profit_price` → 成交价 `max(open, tp)`；跌停/停牌等拦截则当日不成交、不顺延/不穿透；触发后置 `latch=True` 防止立即回买，直到 stage 为空或 stage 的 `entry` 不全真才解除。**不再有盘中止损价**：`stop_loss_price` 仍求值/校验（旧 spec 非法表达式仍报错）但不参与成交；止损/owner 退出由 `stop_loss`/`exit`/`take_profit_condition` 在 T 日收盘价执行（风控 clear/reduce 同样 T 日收盘）。

### 1.4 晋级标准（用户已确认，参照邢不行 class7 指标）

`unvalidated → validated` 必须**全部满足**（阈值在 `config/promotion.json`，建账时写入 `book.json` 的 `promotion`）：

| # | 检查（`key`） | 门槛（默认） | 说明 |
|---|---|---|---|
| 1 | `trading_days` 交易日数 | `>= 60` | `equity.csv` 行数，约 3 个月，期间无漏跑 |
| 2 | `closed_trades` 完整平仓笔数 | `>= 5` | FIFO 配对，每一组（买单, 卖出）配对算 1 笔 |
| 3 | `total_return` 总收益率 | `> 0` | 相对初始资金 `equity[-1] / initial_capital - 1` |
| 4 | `excess_annual` 年化超额收益 | `> 0` | 年化收益 − 同期上证指数年化；年化公式 `(1+总收益)^(365/自然日数) - 1`，基准取 `equity.csv` 首末 `index_close` |
| 5 | `max_drawdown` 最大回撤 | `<= 0.15` | `expanding max` 法，`abs(min(equity / running_max - 1))` |
| 6 | `annual_over_drawdown` 年化收益/最大回撤 | `>= 1.0` | 零回撤且总收益 > 0 时视为 `inf` 通过 |

另有两道闸门：

7. **无未处理错误事件**（现同时作为 `status` 的第 7 项检查 `no_unhandled_errors`）：`events.jsonl` 中**最后一个 `type == "error_ack"` 之后不得仍有 `type == "error"` 的事件**（从未 ack 时全部 `error` 都算未处理）。硬失败会自动追加一条 `error`；排查后执行 `python -m bubble.paper ack-error --book <id>` 追加 `error_ack` 确认。`status` 的 `promotion["passed"]` 要求 6 项数值检查全过 **且** 无未处理错误；`promotion["numeric_passed"]` 单独记录原 6 项数值结论；`unhandled_errors` 列出未处理错误；
8. **人工确认**：必须执行 `promote` 命令并带 `--confirm`，绝不自动晋级。

- 阈值写入各账本自己的 `book.json`：建账后再改 `config/promotion.json` 只影响新账本，不改已建账本。
- 只展示、不设门槛的参考项：胜率（`win_rate`）、盈亏比、平均每笔盈亏、日收益标准差、最大回撤起止日、最大单笔亏损、交易次数。
- `validated → pending_live` 时**重新过同一套门槛**（validated 账本仍可继续运行，可能后续回撤超限/跑输基准/出现错误事件）。

---

## 2. 首次准备：回填历史广度（2025-04-01 至启动日）

### 2.1 为什么必须回填

- 本地历史广度表 `data/derived/breadth.csv` 只覆盖 `2010-01-04 ~ 2025-03-31`；模拟盘每天需要当日 `up_count / limit_down_count / total`，写入 `data/derived/breadth_online.csv`（列固定为 `date, up_count, limit_down_count, total`，日期 `YYYY-MM-DD`，三计数为整数）。
- `bubble.paper run` 启动时调用 `load_combined_breadth(历史表, 在线表)` 自动合并两张表：历史表经 `load_breadth` 读取，在线表严格校验列集/日期唯一升序/计数不变量，**与历史日期重叠直接报错**（所以在线表第一条必须 ≥ `2025-04-01`）。
- 纸面层对覆盖是**硬校验**：指数在预热窗口 `[目标日 − max(120, required_total×2+10) 自然日, 目标日]` 内的**每一个交易日**都必须在广度表中有行，否则直接 `错误：广度数据缺少交易日 YYYY-MM-DD 的数据 ...` 硬失败。尾盘绝技的 `required_lookback = 35`，场景预热 15，故窗口为 **目标日前 120 自然日（约 80 个交易日）**。
- 结论：**必须回填 2025-04-01 至启动日的每个交易日**，一天不缺。只回填最近 30 个交易日**不够**（30 个交易日 ≈ 42 个自然日 < 120 自然日，纸面层会报"广度数据缺少交易日"）。
- 规模参考：2025-04-01 ~ 2026-12-18 共 449 个工作日，扣除法定节假日后约 415~420 个交易日。建议**按月/分段执行**，每段结束后记录进度，下次从在线表已有最大日期的下一天继续（`add` 只允许日期严格递增；同日期同值幂等）。

### 2.2 回填口径（与本地 `breadth.csv` 对齐，15:00 收盘口径）

| 字段 | 取法 | 口径说明 |
|---|---|---|
| 交易日 | Tushare MCP `trade_cal`：`exchange='SSE'`，`start_date='20250401'`，`end_date=<启动日>`，`fields='cal_date,is_open'`，取 `is_open == 1` 的日期升序 | 非交易日不写任何行 |
| `total` | `daily(trade_date=YYYYMMDD)` 取全市场日线，过滤 `vol > 0`（剔除停牌）后的行数 | 与本地 `breadth.csv` 的 `total = 当日有成交股票数` 同口径；含 ST、含沪深京正常交易 A 股 |
| `up_count` | 上述 `vol > 0` 的行中 `pct_chg > 0` 的行数 | 含 ST，与本地 `up_count = close > prev_close` 口径一致（`pct_chg` 四舍五入与 `close > pre_close` 可能有极个别边界差异，以 `pct_chg > 0` 为准） |
| `limit_down_count` | `daily_basic(trade_date=YYYYMMDD, fields=[..., "limit_status"])` 中 `limit_status in (5, 6)` 的行数（5 = 跌停不含一字，6 = 一字跌停；**此 5/6 语义按 Tushare 文档口径、尚未联网核验**） | 收盘封死跌停、自然跌停口径；创业板/科创板 20%、主板 10% 由数据源判定。**首次回填前必须先核对 Tushare `daily_basic` 字段说明，或拿 1 个已知涨跌停交易日对照校验 5/6 的实际含义**——若语义有误会直接算错条件 C（见 §2.2 局限 5） |

口径局限（必须知道，并在回填报告里注明）：

1. **ST 排除**：本地历史表用"主板 9.7% 阈值近似排除 ST"（主板 ST 跌停 -5% 达不到 9.7% 阈值，自然不计）。`daily_basic` 若**不返回股票名称/ST 标记**，就无法在 `limit_down_count` 中剔除 ST，可能略微高估跌停家数。不要用估算值私自修正；如必须严格排除 ST，需要另取 ST 名单/标记（例如按 `ts_code` 关联），并由控制器确认口径后再执行。
2. **`daily_basic` 的 `limit_status` 视 Tushare 积分权限可能不可用**（或返回字段缺失/被限流）。遇到权限、积分、字段缺失等任何问题：**停止回填、原样上报错误给控制器，不要胡编数据、不要用其他字段猜测替代**。如控制器批准替代方案，可改用 Tushare MCP 中实际可用的接口（例如 `stk_limit` 的 `down_limit` 与收盘价比较、或 `limit_list_d` 等），但必须先用 1~2 个交易日与本地 `breadth.csv`（2025-03 的日期）做同口径对照校验，确认后再批量回填。
3. 计数值必须满足 `breadth_online add` 的不变量：非负整数、`total >= 1`、`up_count + limit_down_count <= total`。
4. 只有收盘后的 Tushare 日线数据才是最终值；**不要用盘中快照/实时行情回填**。拿不到就停下来报给控制器。
5. **`limit_status` 的 5/6 含义未核验（必须先行校验）**：`5 = 跌停不含一字，6 = 一字跌停` 是**按 Tushare 文档口径、尚未联网核验**的说法。若语义有误，`limit_down_count` 会直接算错，进而算错条件 C（`limit_down_count < 15`）→ 错判震荡/牛市。**首次回填前**必须先核对 Tushare `daily_basic` 的字段说明，或拿 **1 个已知涨跌停交易日**（例如能从本地 `breadth.csv` 2025-03 某日 `limit_down_count` 或公开跌停家数确认的日子）对照校验 5/6 的实际含义；确认一致后再批量回填，不一致或无法确认 → 停止回填并上报控制器，不要凭假设写数据。

### 2.3 回填步骤（逐日、按日期严格递增）

在项目根目录执行（`cd "C:/Users/July Workshop/Desktop/Target/Bubble V0.1"`）。`python` 指本机已装依赖的 Python（与跑 pytest 的是同一个）。

**Step 1：枚举交易日**

用 Tushare MCP 的 `trade_cal` 工具取 `20250401` 至启动日（含）的交易日列表，只保留 `is_open == 1`，按日期升序排列。再按 Step 2 截断已回填部分。

**Step 1.5：首次回填前先校验 `limit_status` 的 5/6 语义（必做，尚未联网核验）**

`limit_status` 的"5 = 跌停不含一字，6 = 一字跌停"是**按 Tushare 文档口径、尚未联网核验**的说法；若语义有误会直接算错 `limit_down_count` → 错判条件 C。首次回填前必须先做其中至少一项：

- 核对 Tushare `daily_basic` 的官方字段说明，确认 5/6 确实对应跌停（不含一字 / 一字跌停）；
- 或拿 **1 个已知涨跌停交易日**（例如能在本地 `breadth.csv` 2025-03 某日 `limit_down_count` 或公开跌停家数中确认家数的交易日）用 `daily_basic` 取 `limit_status`，对照 `limit_status in (5, 6)` 的家数是否与该日已知跌停家数一致。

校验结果（核对了什么、对照日期与家数、是否一致）写进回填报告。若字段说明与假设不一致、对照不一致或无法确认 → **停止回填并上报控制器**，不要凭假设写数据。

**Step 2：确认进度（从哪天继续）**

- 若 `data/derived/breadth_online.csv` 不存在：从 `2025-04-01` 后的第一个交易日开始。
- 若已存在：读出最后一行的日期 `D_last`，只处理**晚于 `D_last`** 的交易日。不要回头重跑更早的日期（`add` 会报"追加日期 ... 早于已有最大日期"）。
- 确认 `D_last` 不早于 2025-03-31 冲突区（在线表不能与历史表 `breadth.csv` 有任何重叠日期）。

**Step 3：逐日计算并追加**（对每个交易日 `YYYYMMDD`，按升序）

1. 调用 Tushare MCP `daily(trade_date=YYYYMMDD)`，取全市场日线（至少需要 `ts_code, trade_date, pct_chg, vol`；`vol` 单位为手，只需判断 `> 0`）。若返回为空、行数明显偏少（例如远小于 3000 行）或接口报错 → **立即停止回填并上报**，不要跳过这一天继续往后写（跳过会在在线表留下永久缺口，后面无法再把中间日期插回去）。
2. 过滤 `vol > 0`：
   - `total = 过滤后的行数`
   - `up_count = 过滤后 pct_chg > 0 的行数`
3. 调用 Tushare MCP `daily_basic(trade_date=YYYYMMDD, fields=[..., "limit_status"])`：
   - `limit_down_count = limit_status in (5, 6) 的行数`（5/6 的含义按 Tushare 文档口径、**尚未联网核验**；首次回填前先核对 Tushare 字段说明，或拿 1 个已知涨跌停交易日对照校验，确认后再批量使用，见 §2.2 局限 5）。
   - 若报权限/积分错误或返回不含 `limit_status` → **立即停止并原样上报**（见 §2.2 局限 2）。
4. 自检：`up_count`、`limit_down_count`、`total` 均为非负整数；`total >= 1`；`up_count + limit_down_count <= total`。不满足 → 停止并上报，不写文件。
5. 执行追加命令（幂等；同日期同值重复执行不会改文件）：

```bash
python -m bubble.breadth_online add --date 2025-04-01 --up-count 2500 --limit-down-count 8 --total 5100
```

   - 成功输出类似：`在线广度已记录：...\data\derived\breadth_online.csv（2025-04-01：上涨 2500，跌停 8，总数 5100；共 1 条）`，退出码 0。
   - 失败输出 `错误：...` 到 stderr，退出码 2：停止回填，把完整错误原样上报（例如同日期已有不同计数、日期早于最大日期、计数不变量不满足）。
   - 其它可选参数：`--path <CSV 路径>`（默认 `data/derived/breadth_online.csv`）。数值必须写成整数（`--up-count 2500`），不能写布尔/小数。
   - **只通过该命令写在线广度文件**，不要手工新建/编辑 CSV。

**Step 4：收尾校验**

```bash
python -c "from bubble.breadth_online import load_combined_breadth; d=load_combined_breadth('data/derived/breadth.csv','data/derived/breadth_online.csv'); print(d['date'].min().date(), d['date'].max().date(), len(d)); print(d.tail(3).to_string(index=False))"
```

- 确认合并后最后日期 = 启动日前最后一个交易日；在线条数 = 2025-04-01 起交易日数（或你这一段连续覆盖的交易日数）。
- 确认合并过程没有报"历史广度与在线广度存在重叠日期"或在线列/排序/不变量校验错误。
- 把回填摘要（起止日期、条数、`up_count` / `limit_down_count` 的大致范围、遇到的任何口径局限或失败日期、原样错误）写进交付报告/台账。

### 2.4 一次性回填提示词模板（交给 WorkBuddy 代理 / 自动化时使用）

```text
你在 Bubble 项目工作，目录：C:/Users/July Workshop/Desktop/Target/Bubble V0.1。
任务：用 Tushare MCP 把 A 股每日广度回填到 data/derived/breadth_online.csv（15:00 收盘口径），
只搬运数据、调用 CLI，不做任何行情判断，不编造数据，不手工编辑 CSV。

1. 用 Tushare MCP 的 trade_cal（exchange='SSE'，start_date='20250401'，end_date=<今天 YYYYMMDD>，
   fields='cal_date,is_open'）取出 is_open=1 的交易日，升序排列。
2. 若 data/derived/breadth_online.csv 已存在，读出最后一行日期 D_last，只处理晚于 D_last 的交易日；
   若不存在，从 2025-04-01 之后第一个交易日开始。严格按日期升序，一天一天做。
3. 对每个交易日 T（YYYYMMDD）：
   a. 调 Tushare MCP daily(trade_date=T)，取全市场日线（含 ts_code、pct_chg、vol）。
      若返回为空、行数明显少于 3000 或接口报错：停止整个任务，原样汇报错误，不要跳过 T 继续。
   b. 过滤 vol > 0：total = 行数；up_count = 其中 pct_chg > 0 的行数（含 ST）。
   c. 调 Tushare MCP daily_basic(trade_date=T, fields=[..., "limit_status"])：
      limit_down_count = limit_status 为 5 或 6 的行数（5=跌停不含一字，6=一字跌停）。
      注意：该 5/6 语义是按 Tushare 文档口径、尚未联网核验；首次批量回填前必须先核对 Tushare
      daily_basic 字段说明，或拿 1 个已知涨跌停交易日对照校验 5/6 的真实含义；若无法确认或与预期不符，
      停止整个任务并汇报，不要写数据。
      若报权限/积分不足或没有 limit_status 字段：停止整个任务，原样汇报错误，不要估算或换数据凑数。
   d. 自检：三个数都是非负整数，total >= 1，up_count + limit_down_count <= total；不满足则停止并汇报。
   e. 执行：python -m bubble.breadth_online add --date T --up-count <up_count> --limit-down-count <limit_down_count> --total <total>
      退出码必须为 0；若输出"错误：..."或退出码非 0：停止并原样汇报错误。
4. 全部完成后执行校验命令并汇报：
   python -c "from bubble.breadth_online import load_combined_breadth; d=load_combined_breadth('data/derived/breadth.csv','data/derived/breadth_online.csv'); print(d['date'].min().date(), d['date'].max().date(), len(d)); print(d.tail(3).to_string(index=False))"
5. 最终汇报包含：本次处理的起止交易日与天数、在线文件总条数、最早/最晚日期、up_count 与 limit_down_count 的
   最小值/最大值、任何失败日与完整错误原文、口径局限（例如 daily_basic 无法识别 ST 导致未能剔除 ST）。
禁止：手工编辑 data/derived/breadth_online.csv 或任何账本文件；修改 config/、stages/ 或代码；用估算/占位值补数据；
在失败后调整参数重试或跳过失败日期继续往后写。
```

---

## 3. 首次建账

### 3.1 命令

```bash
cd "C:/Users/July Workshop/Desktop/Target/Bubble V0.1"
python -m bubble.paper init --book b1 --code sh600031 --spec stages/尾盘绝技.signal.json
```

可选参数（与 `bubble/paper.py` 的 argparse 完全一致）：

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `--book` | 是 | — | 账本 ID（规则见 §3.2） |
| `--code` | 是 | — | 证券代码，如 `sh600031`（无前缀 `600031` 也可，首字符 5/6/9 → 沪市，其余 → 深市） |
| `--spec` | 是 | — | 信号定义 JSON 路径；相对路径按项目根目录解析 |
| `--capital` | 否 | `100000.0` | 初始资金，必须有限正数 |
| `--paper-root` | 否 | `<项目>/data/paper` | 账本根目录（一般不用改） |

成功输出示例：

```text
账本已创建：b1（状态 unvalidated，代码 sh600031，初始资金 100000.00，信号 stages/尾盘绝技.signal.json，指数 sh000001）
账本目录：C:\Users\July Workshop\Desktop\Target\Bubble V0.1\data\paper\unvalidated\b1
```

说明：

- `init` 只能创建 `unvalidated` 账本（CLI 没有 `--status` 参数）；进入 `validated` / `pending_live` 只能走 `promote`（§5）。
- 建账时读取 `config/` 三个文件并**快照写入**该账本的 `book.json`：`config/state_machine.json` → `stage_map`；`config/promotion.json` → `promotion`；`config/scenario_rules.json` → 场景窗口与 K。因为 `stages/尾盘绝技.signal.json` 带 `formula`（`stages/尾盘绝技.json`，其 `calibration` 为空、由 `formula.resolve_calibration` 补默认口径），所以 `index_code = sh000001`、`breadth_up_threshold = 1800`、`limit_down_threshold = 15` 取自公式口径，`index_ma_window = 5`、`false_reversal_lookback_days = 5` 取自 `scenario_rules.json`。
- **改了 `config/*.json` 只影响之后新建的账本**，不会改已建账本；要换阈值/映射请新建账本（不要手改 `book.json`）。
- **`--spec` 必须与 `config/state_machine.json` 的 `stage_map["bull"]` 一致**（解析后的路径必须相同）：账本实际执行的是 `stage_map` 中的信号定义。不一致时 `init` 报 `错误：--spec 与状态机模板 state_machine.json 的 stage_map['bull'] 不一致 ...（实际执行的是 stage_map 下的信号定义）`，退出码 2、不创建账本。若 `stage_map["bull"]` 为 `null`，则只校验 `--spec` 本身可用。
- 同名 `book_id` 在任一状态目录已存在 → 拒绝创建，输出 `错误：账本 'b1' 已存在：...；拒绝重复创建`，退出码 2。

### 3.2 `book_id` 规则

- 正则：`^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`（ASCII）。即：字母或数字开头，其后只能是字母/数字/下划线/连字符，长度 1~64。
- 非法示例：`-b1`、`b 1`、`账户1`、空串；合法示例：`b1`、`smoke`、`hz-b1-20261221`。
- 一个账本绑定**一个标的 + 一个 SignalSpec**（单持仓账本，不支持多标的/加仓）。

### 3.3 默认映射（写入 `book.json` 的 `stage_map`）

```json
{
  "bull": "stages/尾盘绝技.signal.json",
  "oscillation": null,
  "bear": null,
  "insufficient": null
}
```

### 3.4 三账本目录与文件含义

```text
data/paper/
  unvalidated/<book_id>/    # 未验证（init 默认落这里；3 个月模拟盘在这里跑）
  validated/<book_id>/      # 已验证（unvalidated --confirm 晋级后的活跃副本；可继续每日 run）
  pending_live/<book_id>/   # 待实盘（validated --confirm 晋级后的活跃副本；只隔离存放，不运行）
```

每个账本目录固定 6 个文件（UTF-8、LF、严格 JSON 不允许 NaN/inf、写盘用临时文件原子替换）；运行/晋级/确认期间还会短暂存在排他锁 `.lock`（正常结束即删除，见 §6.2）：

| 文件 | 内容与字段 | 说明 |
|---|---|---|
| `book.json` | `book_id, status, code, index_code, spec_path, initial_capital, stage_map, scenario_config{index_ma_window, breadth_up_threshold, limit_down_threshold, false_reversal_lookback_days}, promotion{min_trading_days, min_closed_trades, max_drawdown, min_annual_over_drawdown, min_total_return}, created_date, last_run_date, trading_days, promoted_at, qfq_anchor{date, close_qfq}\|null` | 账本配置 + 进度。`last_run_date` 为已推进到的最后交易日；`trading_days` 为已模拟交易日数；`promoted_at` 非空表示已晋级冻结（不可再 run / 再 promote）；`qfq_anchor` 为上次成功运行日的日期与当日前复权收盘价（旧 `book.json` 无此字段时按 `null` 读取），用于前复权基准漂移守卫。`status` 必须与所在目录名一致 |
| `state.json` | `cash, shares, buy_date, owner_spec, pending_order, scenario, previous_scenario, streak, latch` | 逐日状态（9 键；启用风控时 12 键）。单一持仓：`shares > 0` 时必有 `buy_date` 与 `owner_spec`。**`pending_order` 保留 9 键兼容但新运行恒为 `null`**（没有任何隔夜/次日委托；旧状态若 `pending_order` 非空，加载/运行/`status`/`promote` 显式报错，提示按新规则新建账本）。`scenario` 是最近交易日场景；`previous_scenario` 是前一日场景；`streak` 连续同态天数；`latch` 为盘中止盈或风控卖单后的防回买锁 |
| `equity.csv` | `date, cash, market_value, equity, index_close, scenario, stage` | 每日净值（收盘盯市：`equity = cash + shares * close_qfq`）。无 stage 的日子 `stage` 为空字符串 |
| `trades.csv` | `date, side, price, shares, cost, reason` | 实际成交台账（`side` = `buy`/`sell`，均为 T 日收盘成交；盘中止盈按 `max(open,tp)`）。`reason`：建仓 `entry`；owner 离场 `exit`、`stop_loss`、`take_profit`（条件离场）、`take_profit_price`（盘中止盈）；风控 `risk_reduce`、`risk_clear`。**不再有 `stop_loss_price` 盘中止损成交** |
| `orders.csv` | `order_date, exec_date, side, shares, status, reason` | 委托台账，**既有 6 列**（不是 8 列）。新运行 `order_date = exec_date = T`，同日撮合；`status`：`filled`（成交，`reason` 为下单原因 `entry/exit/stop_loss/take_profit/risk_reduce/risk_clear`）或 `expired`（被 T+1/停牌/涨跌停/资金不足拦截，当日作废不顺延，`shares=0`，`reason` 为 `limit_up_or_suspended` / `cash_insufficient` / `t_plus_one`；原委托原因在事件 `order_expired.order_reason`）。不再有“今日下单、次日成交” |
| `events.jsonl` | 每行一个严格 JSON 对象；`type` ∈ `order_filled` / `order_expired` / `trade` / `scenario` / `intrabar_exit` / `order_generated` / `risk_trigger` / `risk_recover` / `risk_block_buy` / `run` / `bonus` / `error` / `error_ack` / `promoted` | 审计事件流。新运行 `scenario` → `intrabar_exit`/`trade` → `risk_trigger`/`risk_recover` → `order_generated` → 同日 `order_filled`/`order_expired` → `trade` → `risk_block_buy` → `run` → `bonus`；`run` 事件含当日 `scenario / stage / A / B / C / D / entry_all / unevaluated_rules`（启用风控时追加原风险字段）；`bonus` 记形态加分（只记录不决策）；`error` 为硬失败自动追加（每次失败恰好一条）；`error_ack` 由 `ack-error` 追加；`promoted` 只在晋级复制体中出现 |

> 说明：硬失败（取数/覆盖/广度/校验/step/写盘，以及启动一致性自检、显式 `--date` 倒退、前复权基准漂移）现在会向 `events.jsonl` 自动追加**恰好一条** `error` 事件（不改 state/book/CSV、不推进 `last_run_date`），并被晋级闸门与 `status` 第 7 项检查拦截；排查后用 `ack-error` 确认（见 §5.3、§6.2）。noop 不算错误；锁冲突（`.lock` 已存在）不写任何事件；找不到账本/参数解析失败时无法定位账本也不写。

---

## 4. 每日运行

### 4.1 手动运行

```bash
cd "C:/Users/July Workshop/Desktop/Target/Bubble V0.1"
python -m bubble.paper run --book b1
```

- 省略 `--date`：目标日 = 本机今天（`dt.date.today()`，确保系统时钟正确）。程序取个股与指数的**最新共同交易日**作为实际目标；若今天晚于该日（周末/节假日/数据尚未更新），会回落到最新共同交易日继续运行，并向 stderr 打印告警：
  `告警：最新数据只到 YYYY-MM-DD（请求至 YYYY-MM-DD），可能是非交易日或数据尚未更新`（退出码仍为 0）。
- 指定 `--date`（`YYYYMMDD` 或 `YYYY-MM-DD`）：目标日必须 ≤ 最新共同交易日，否则硬失败 `错误：数据尚未覆盖到请求日期 ...`（退出码 2）。
- 幂等：已运行到 `last_run_date` 的账本再次请求同一日期 → 不写任何文件，输出 `账本 b1 已运行至 YYYY-MM-DD，无操作`，退出码 0。
- 自动补跑：`last_run_date` 与目标日之间缺失的交易日按顺序逐日补跑（单次上限 10 天，见 §6.3）。
- 新账本首次运行：只运行 ≤ 目标的**最近一个共同交易日**（更早历史仅用于指标预热，不计入账本模拟日）；**首日即可按 T 日收盘价成交**（若条件满足且未被涨停/停牌/资金不足拦截），不再存在“首日只生成委托”或次日 pending。

成功输出示例与含义：

```text
账本 b1 运行完成：2026-12-22 ~ 2026-12-22（1 个交易日）
场景：bull；阶段：stages/尾盘绝技.signal.json
权益：100000.00；现金：100000.00；持股：0 股
成交：0 笔；委托：0 笔；事件：3 条
下一委托：无（不生成次日委托，成交均在 T 日收盘）
```

（以上数字仅为格式示意，以实际输出为准；首日若条件满足并成交，会出现 `order_generated`/`order_filled` 与 `trade` 事件、`成交`/`委托` 非 0；被拦截则出现 `order_expired`，仍无隔夜委托。非首次运行且无切换/无委托时通常只有 `run` 与 `bonus`。）

- `场景`：`bull` / `oscillation` / `bear` / `insufficient`；`阶段`：当日映射到的 stage 路径，没有映射时显示 `（空仓/无映射）`。
- `下一委托`：**恒为无**，新运行固定打印 `下一委托：无（不生成次日委托，成交均在 T 日收盘）`；`state.pending_order` 仍为 `null`。不再有“次日开盘撮合”或隔夜未成交委托。

> **缓存陷阱（每日无人值守必看）**：`--data-source auto`（默认）在 `--cache-dir data/cache` 命中缓存时直接返回缓存；缓存是否覆盖请求区间用 `validate_coverage` 的 **7 天容差**判断。因此在新的交易日，缓存里只有到昨天（或更早 7 天内）的数据也会被判为"覆盖"，`run` 会读到昨天的数据 → `last_run_date` 不前进，只打印"数据尚未更新"告警并 noop。**每日自动运行请加 `--refresh`**（跳过读缓存、强制重抓并覆盖写缓存；不能与 `--data-source cache` 同用）：

```bash
python -m bubble.paper run --book b1 --refresh
```

手动临时运行可省略 `--refresh`；若交易日 18:30 后看到"告警：最新数据只到 ..."，补一次 `--refresh` 即可。

### 4.2 自动运行（开发阶段推荐：WorkBuddy 定时自动化）

- 时间建议：**交易日 18:30 左右**（收盘 15:00 后 Tushare `daily` / `daily_basic` 与 baostock 日线通常在傍晚更新完毕；18:30 留出余量）。非交易日、节假日由提示词第 ① 步用 `trade_cal` 自动跳过。
- 调度方式：在 WorkBuddy 建立周期性自动化（例如每周一至周五 18:30，rrule 可用 `FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=18;BYMINUTE=30`），**工作目录设为项目根目录** `C:/Users/July Workshop/Desktop/Target/Bubble V0.1`，提示词使用下面的自包含模板。
- 分工：自动化代理只做 **① 判断是否交易日 → ② 用 Tushare MCP 取当日数据算广度并追加 CSV → ③ 调 `paper run` → ④ 原样汇报**。它**不做交易判断**、不决定买卖、不解释行情、不改任何配置/账本/广度文件（除通过 `breadth_online add` 写 `breadth_online.csv` 外）。

#### 每日 WorkBuddy 自动化提示词模板（自包含，直接粘贴使用）

```text
你是 Bubble 模拟盘的每日数据搬运与触发助手。项目目录（工作目录）：
C:/Users/July Workshop/Desktop/Target/Bubble V0.1
你的职责只有：判断今天是否交易日 → 用 Tushare MCP 取当日收盘数据算出广度并追加到 CSV → 运行
python -m bubble.paper run → 把输出原样汇报。所有牛熊判断、选策略、买卖、撮合、记账都由 Python 完成；
你绝对不做任何交易判断，不决定买或卖，不解释行情，不改参数，不手改任何账本/配置/数据文件。

按顺序执行：

第 0 步：取得本机今天日期，记为 TODAY（YYYY-MM-DD，同时准备 YYYYMMDD 形式）。

第 1 步（是否交易日）：调用 Tushare MCP 的 trade_cal（exchange='SSE'，start_date=YYYYMMDD，
end_date=YYYYMMDD，fields='cal_date,is_open'）。
- 若今天不在返回列表中或 is_open 不为 1：直接汇报"今天（TODAY）不是交易日，跳过，不写入任何数据"并结束。
- 若工具报错：原样汇报错误并结束，不继续。

第 2 步（取当日全市场日线算上涨家数与总数）：
调用 Tushare MCP 的 daily(trade_date=YYYYMMDD) 取全市场日线（至少需要 ts_code、pct_chg、vol）。
- 若返回为空、报错，或行数明显偏少（例如少于 3000 行）：判定"当日数据尚未更新或接口异常"，
  原样汇报错误/现象并结束；不要写任何占位/估算数据，不要用前一天数据代替。
- 只保留 vol > 0 的行（剔除停牌）：total = 这些行的数量；
  up_count = 这些行中 pct_chg > 0 的行数（含 ST）。
- 统计必须基于当日接口原始返回，不得抽样估算。

第 3 步（取当日跌停家数）：
调用 Tushare MCP 的 daily_basic(trade_date=YYYYMMDD, fields=[..., "limit_status"])。
- limit_down_count = 返回中 limit_status 为 5 或 6 的行数（5=跌停不含一字，6=一字跌停；
  该 5/6 语义是按 Tushare 文档口径、尚未联网核验——首次启用该口径前必须先核对 Tushare daily_basic
  字段说明，或用 1 个已知涨跌停交易日对照校验；若无法确认或字段含义与预期不符，停止并汇报，不要写数据）。
- 若工具报权限/积分不足、字段缺失、报错：原样汇报错误并结束，绝不估算或用别的字段凑数。
- 若返回不含 ST 名称/标记，无法剔除 ST：在汇报中注明口径局限（未能剔除 ST），但仍按上述口径计数。

第 4 步（自检）：
确认 up_count、limit_down_count、total 都是非负整数，total >= 1，且 up_count + limit_down_count <= total。
不满足则汇报"广度数据一致性校验失败"及三个数值，结束，不写文件。

第 5 步（追加广度）：在工作目录运行命令：
python -m bubble.breadth_online add --date TODAY --up-count <up_count> --limit-down-count <limit_down_count> --total <total>
- 记录退出码与完整 stdout/stderr。
- 退出码非 0 或 stderr 出现"错误："：原样汇报并结束（不要重试改数值，不要手动编辑 CSV）。
- 退出码 0（包括同日期同值的幂等输出）继续。

第 6 步（运行账本）：在工作目录运行命令：
python -m bubble.paper run --book b1 --refresh
- 记录退出码与完整 stdout/stderr（--refresh 用于强制抓取当日最新日线，避免读到旧缓存）。
- 若退出码非 0 或出现"错误：..."或"告警：..."：原样汇报，不修改参数、不重试改数据、
  不手动编辑任何账本文件（book.json / state.json / csv / events.jsonl）或广度文件。

第 7 步（汇报）：用中文原样汇报以下内容，不要改写或删减错误信息：
- TODAY、是否交易日；
- 广度三个数值（up_count / limit_down_count / total）；
- breadth_online add 的完整输出与退出码；
- paper run 的完整 stdout、stderr 与退出码（"错误：..." 与 "告警：..." 必须原样保留）；
- 任何口径局限（如未能剔除 ST）或数据未更新说明。
禁止事项：不判断牛熊/不决定买卖；不修改 config/、stages/、bubble/ 下任何文件；不修改或删除 data/paper/ 与
data/derived/breadth.csv；除第 5 步命令外不以任何方式写 data/derived/breadth_online.csv；不执行 git 操作。
```

补充说明：

- 若当天 18:30 时 Tushare 数据还没更新（`daily` 返回空/行数过少），代理会按模板停止并汇报"数据尚未更新"；**不要伪造或补 0**。第二天正常运行时，`paper run` 会自动补跑缺失的交易日（≤10 天，见 §6.3）。
- `breadth_online add` 同日期同值幂等：自动化重跑/手动补跑当天不会产生重复行；同日期不同值会报错（见 §6.7），此时停止并上报。
- 如某天自动化失败没写广度，**不要跳过那天先去写后面的日期**（在线表只允许日期递增）；恢复时从在线表最后日期之后按顺序补。

### 4.3 Windows 任务计划程序 / 纯 Python 兜底 / 未来 exe 内置闹钟

- **核心 CLI 与调度解耦**：`python -m bubble.paper run --book <id>` 是纯 Python、无 AI 决策、幂等（同一天重复触发 = no-op），可被任何调度器触发。
- **Windows 任务计划程序**：可作为纯 Python 触发壳，工作日 18:30 触发 `python -m bubble.paper run --book b1 --refresh`（起始于项目根目录）。但它**不能调用 Tushare MCP**，所以仍需先有东西每天把广度追加进 `data/derived/breadth_online.csv`（例如保留 WorkBuddy 自动化只负责第 1~5 步，或使用下面的纯 Python 兜底）。
- **纯 Python 兜底（慢，仅兜底，本阶段未实现自动化脚本）**：用 baostock 逐只遍历全市场约 5368 只 A 股取当日日线，自行统计 `up_count` / `limit_down_count` / `total`，再调用 `python -m bubble.breadth_online add ...`。逐只查询很慢（数分钟到数十分钟级），只适合作为 Tushare MCP 不可用时的备用方案。akshare 依赖的东财接口（`push2his.eastmoney.com`）当前会断连，**只能作兜底、不能作为每日无人值守的唯一数据源**（`paper run` 的 `auto` 顺序是 baostock 主、akshare 备）。
- **阶段 5**：用户最终希望成品是 exe 程序自动开始——届时把"闹钟"内置进 exe（或由 exe 安装/使用 Windows 任务计划）；开发阶段用 WorkBuddy 定时自动化，阶段 5 只替换触发壳，不改核心账本逻辑。Linux 部署时改用 cron + 在线数据适配器。

---

## 5. 查看与晋级

### 5.1 `status`：查看账本状态

```bash
python -m bubble.paper status --book b1
```

可选 `--paper-root`（默认 `data/paper`）。输出示例与逐行含义：

```text
账本 b1：状态 unvalidated；代码 sh600031；初始资金 100000.00
建账 2026-12-21；上次运行 2026-12-22；已运行 1 个交易日；冻结 否
当前状态：场景 bull；现金 100000.00；持股 0 股；次日委托 无（成交均在 T 日收盘）
最新权益：2026-12-22 权益 100000.00（现金 100000.00，市值 0.00，指数 3899.12，场景 bull，阶段 stages/尾盘绝技.signal.json）
晋级评估：未达标
  交易日 1；完整平仓 0 笔；总收益 0；年化 0；基准年化 0；年化超额 0；最大回撤 0；年化/回撤 0
  - 交易日数不达标：实际 1，要求 >= 60
  - 完整平仓笔数不达标：实际 0，要求 >= 5
  - 总收益率不达标：实际 0，要求 > 0
  - 年化超额收益不达标：实际 0，要求 > 0
  - 年化收益/最大回撤不达标：实际 0，要求 >= 1
```

- 第 1 行：`book.json` 的 `book_id / status / code / initial_capital`。
- 第 2 行：`created_date`、`last_run_date`（`无`=尚未运行）、`trading_days`（已模拟交易日数）、`promoted_at`（`否`=未冻结；否则显示冻结日期）。
- 第 3 行：当前 `state.json`：`scenario`（`无`=尚未运行）、`cash`、`shares`、`次日委托 无`（新运行 `pending_order` 恒 `null`；旧非空状态会直接报错，不显示旧委托）。
- 第 4 行：`equity.csv` 最新一行：日期、权益、现金、市值、指数收盘、场景、阶段（`无`=空仓/无映射）；从未运行则显示 `最新权益：尚无净值记录`。
- 第 5 行起"晋级评估"：`evaluate_promotion` 的数值结论 + 第 7 项错误闸门——`达标` 或 `未达标`；紧跟一行 8 个指标（交易日、完整平仓、总收益、年化、基准年化、年化超额、最大回撤、年化/回撤；零回撤且正收益时"年化/回撤"显示 `inf`）；随后逐条列出**未通过**的检查（通过的不逐条打印）。从未运行显示 `晋级评估：尚无净值记录`。
- 末尾固定打印未处理错误：无则 `未处理错误事件：无`；有则 `未处理错误事件：N 条（排查后执行 ack-error 确认，方可恢复晋级资格）`，并列出最近最多 5 条错误的日期与 message。
- 检查按固定顺序：前 6 项数值检查（交易日数、完整平仓笔数、总收益率、年化超额收益、最大回撤、年化收益/最大回撤，门槛见 §1.4）+ 第 7 项 `no_unhandled_errors`（`{"key":"no_unhandled_errors","label":"无未处理错误事件","passed": not unhandled,"actual": len(unhandled),"threshold":0}`）。`promotion["passed"]` = 6 项数值检查全过 **且** 无未处理错误；`promotion["numeric_passed"]` 记录原 6 项数值结论；有未处理错误时 `failures` 追加"存在未处理错误事件，请排查后执行 ack-error（N 条：日期：message…）"。无净值记录时 `promotion` 仍为 `null`/`None`，但顶层 `unhandled_errors` 照常列出。
- 程序侧（`bubble.paper.status_book`）还返回 `events_tail`（最近 10 条事件）、`unhandled_errors`（未处理错误事件列表）、`promotion.checks`（7 项逐项 `{key,label,passed,actual,threshold}`）与 `metrics`（含胜率、盈亏比、日收益标准差、最大回撤起止日等仅展示项）；CLI 不打印 `events_tail`/未通过之外检查，只看事件请直接读 `events.jsonl`。

### 5.2 晋级命令与效果

```bash
python -m bubble.paper promote --book b1 --to validated --confirm
```

| 项目 | 规则 |
|---|---|
| 目标 | `--to validated`（仅允许 `unvalidated → validated`）；`--to pending_live`（仅允许 `validated → pending_live`）；其它迁移报 `错误：不允许的状态迁移：...` |
| 确认 | 必须显式 `--confirm`；不带则 `错误：需要 --confirm 人工确认`，退出码 2，不做任何改动 |
| 门槛 | **每次晋级**（无论 `validated` 还是 `pending_live`）都重新执行 `evaluate_promotion` 六项数值检查，并要求**无未处理错误事件**（最后一个 `error_ack` 之后没有 `error`）；无净值记录 → `尚无净值记录`；目标目录已存在 → 拒绝覆盖；晋级期间持有账本 `.lock` 排他锁 |
| 不合格 | 退出码 2，stderr 输出 `错误：晋级条件未满足：<失败项1>；<失败项2>；...`（如 `交易日数不达标：实际 12，要求 >= 60`、`完整平仓笔数不达标：实际 1，要求 >= 5`、`存在未处理错误事件（N 条，请排查后执行 ack-error 确认）：<日期> <message>；...`）；**不复制、不冻结、原账本不变** |
| 成功 | 复制整个账本目录为 `<paper_root>/<to>/<book_id>/`（复制体 `book.json.status = to`、`promoted_at = null`，并在复制体 `events.jsonl` 追加 `{"type":"promoted","date":...,"from":...,"to":...,"metrics":{...}}`）；**原账本保留在原目录**，仅把 `book.json.promoted_at` 写为当天日期（冻结，status/路径不变）；原账本不删除、不移动 |

成功输出示例：

```text
晋级完成：unvalidated -> validated（账本 b1）
快照目录：C:\Users\July Workshop\Desktop\Target\Bubble V0.1\data\paper\validated\b1；原账本已冻结（promoted_at）
晋级时指标：交易日 62；完整平仓 6 笔；总收益 0.0812345；年化超额 0.0512345；最大回撤 0.0612345
```

晋级后的行为：

- `unvalidated → validated` 后：`validated/b1` 是**未冻结的活跃账本**，可以继续每日 `run --book b1`（运行、status 都会自动定位它）；原 `unvalidated/b1` 保留为只读归档快照（`promoted_at` 非空，`run` 会报 `错误：账本 'b1' 已晋级冻结（promoted_at=...），不可再运行`）。`find_book` 在多个状态目录命中同名账本时优先返回唯一未冻结的活跃副本；若出现两个未冻结同名副本会报"重复账本"，不要手工复制目录。
- `validated → pending_live --confirm`：同样重新过门槛；成功后 `pending_live/b1` 为活跃副本，`validated/b1` 被冻结归档。**`pending_live` 不运行**：`python -m bubble.paper run --book b1` 会报 `错误：待实盘账本不运行`。阶段 2 的 `pending_live` 只作隔离存放，不接任何实盘/下单接口。
- **已冻结的账本不能再 `promote`**：若 `find_book` 只找到已冻结归档（`promoted_at` 非空），`promote` 会报 `错误：账本 'b1' 已晋级冻结（promoted_at=...），不可重复晋级`（退出码 2，不做任何改动）；`validated → pending_live` 应直接对同一 `--book` 执行 `promote --book b1 --to pending_live --confirm`（自动定位未冻结的 `validated/b1` 活跃副本）。见 §6.7。
- `status --book b1` 总是定位活跃（未冻结）副本；想看归档快照可直接读原目录（`data/paper/unvalidated/b1/` 或 `data/paper/validated/b1/`）里的文件。
- 晋级永远不会自动发生；3 个月（≥60 交易日）模拟到期后仍需人工检查 `status` 并显式执行 `promote ... --confirm`。

### 5.3 `ack-error`：确认未处理错误事件

账本因硬失败（数据缺失、广度缺日、账本不一致、前复权基准漂移等）自动追加了 `error` 事件后，`status` 会显示 `晋级评估：未达标`（即使 6 项数值检查全过），`promote` 也会拒绝。确认已人工排查并处理根因后执行：

```bash
python -m bubble.paper ack-error --book b1
```

| 项目 | 规则 |
|---|---|
| 参数 | `--book <id>`（必填）；`--paper-root <dir>`（可选，默认 `data/paper`） |
| 行为 | 在 `.lock` 保护下读取 `events.jsonl`：若存在未处理错误（最后一个 `error_ack` 之后仍有 `error`），追加一条 `{"date": "<今天 YYYY-MM-DD>", "type": "error_ack"}`；若本就没有未处理错误，不追加任何事件、打印"没有未处理错误事件，无需确认"，返回 0 |
| 成功输出 | `已确认 N 条未处理错误事件（账本 b1，确认日期 YYYY-MM-DD）；账本现在可重新评估晋级`，退出码 0 |
| 效果 | 该 `error_ack` 之前的所有 `error` 不再算未处理；`ack` 之后若再次硬失败，新 `error` 又会变成未处理（需重新排查并 `ack-error`）。`error_ack` 只是人工确认记录，不删除任何 `error` 审计事件、不修改 `last_run_date`/CSV/state |
| 注意 | 先查清并修复根因（补广度、核对数据源/除权除息/账本受损等）再 ack；不要用它掩盖未解决的问题。锁文件已存在时 `ack-error` 会报"账本正被另一个进程使用" |

---

## 6. 排障

### 6.1 退出码与错误格式

- `python -m bubble.paper ...` 与 `python -m bubble.breadth_online ...`：成功（含 noop / 幂等）退出码 `0`；任何数据/参数/校验错误打印 `错误：...` 到 stderr，退出码 `2`。argparse 参数用法错误同样是退出码 2。
- 告警不改变退出码：`run` 在默认日期回落到最新共同交易日时向 stderr 打印 `告警：最新数据只到 ...（请求至 ...），可能是非交易日或数据尚未更新`，退出码仍为 0。
- 自动化代理遇到任何 `错误：...` 或非 0 退出码：**原样上报，不擅自改参数、不重试改数据、不手改文件**。

### 6.2 硬失败（数据缺失 / 广度缺日 / 覆盖不足 / 账本不一致 / 前复权基准漂移）

硬失败 = 返回 2、打印 `错误：...`、**失败当日不写 equity/trades/orders/state/book、不推进 `last_run_date`**。定位并加载账本之后发生的硬失败（取数/覆盖/广度/校验/step/写盘、启动一致性自检、显式 `--date` 倒退、前复权基准漂移）在抛出前向 `events.jsonl` **仅追加一条** `{"date": "<目标日或今日>", "type": "error", "stage": "run", "message": "<错误原文>"}`（不改其他文件、不推进 `last_run_date`）；该事件会阻塞晋级，排查后用 `ack-error` 确认（§5.3）。多日补跑时，如果第 k 天失败，第 k 天之前的成功交易日已落盘并保留，`last_run_date` 停在最后成功的那一天（不会跳过失败日）。noop 不算错误、不写 `error`；锁冲突不写事件且不取数；`find_book` 找不到账本或参数解析失败时无法定位账本也不写。

| 报错关键字 | 原因 | 处理 |
|---|---|---|
| `广度数据缺少交易日 YYYY-MM-DD 的数据（指数 sh000001 在 ... 内的每个交易日都必须有广度记录；请补录历史或在线广度后重跑）` | 该交易日在 `breadth.csv` + `breadth_online.csv` 合并结果中缺行（首次未回填、某天自动化失败漏写、或只回填了 30 天不够 120 自然日预热窗口） | 补录该日广度后重跑同命令（幂等）。**顺序限制**：`breadth_online add` 只允许追加日期 ≥ 已有最大日期（同日期同值幂等）。若缺的是在线表末尾之后的日子 → 按日期升序逐日补；若在线表已经写到更晚日期而中间缺一天 → `add` 会报"追加日期 ... 早于已有最大日期"，此时停止并上报控制器（由控制器决定如何修复在线广度或是否改用 `--breadth-online` 指定另一份文件），不要手改账本 |
| `个股 sh600031 数据未覆盖预热与请求区间（请求 ... ~ ...）：...` / `指数 sh000001 数据未覆盖预热与请求区间（请求 ... ~ ...）：...` | 抓取结果不覆盖预热窗口/请求区间（数据源未更新、停牌长期无数据、缓存损坏等） | 稍后重试；加 `--refresh`；试 `--data-source baostock`；检查网络/缓存 `data/cache/`；仍失败则上报控制器 |
| `所有数据源均失败（stock sh600031 ...）：baostock（重试 2 次）：...；akshare（重试 2 次）：...` | baostock 与 akshare 都失败（akshare 东财接口断连是常见原因之一） | 稍后重试；或 `--data-source baostock` 跳过 akshare。akshare 只作兜底，不作每日唯一来源 |
| `数据尚未覆盖到请求日期 YYYY-MM-DD（最新共同交易日 YYYY-MM-DD）` | 显式传了 `--date`，但该日晚于最新可得共同交易日（非交易日，或当日数据尚未更新） | 去掉 `--date`（默认今天会回落并告警）或把 `--date` 改为最新共同交易日；或在数据更新后重跑 |
| `数据尚未覆盖到请求日期 ...：个股 ... 抓取结果为空` / `... 在 ... 无可用日线` / `... 无共同交易日` | 抓取为空或日期区间里没有共同交易日 | 检查代码/日期/数据源与网络，重试或上报 |
| `广度数据与...`、在线广度列/排序/不变量类报错（`在线广度文件列不符合要求`、`在线广度文件日期必须严格升序`、`历史广度与在线广度存在重叠日期：YYYY-MM-DD`、`追加日期 ... 早于已有最大日期`、`日期 ... 已有不同记录`） | 广度 CSV 被破坏、乱序、与历史重叠或值不一致 | 停止并上报控制器；不要手工改账本文件，是否修复 CSV 由控制器决定 |
| 表达式/价格类 `ValueError`（如 `表达式 ... 引用的列 ... 在 ... 缺失`、`预热不足`、`价格表达式 ... 的结果为 NaN`） | 预热历史不足或个股/指数/广度数据在预热窗口有缺口 | 检查数据覆盖与回填范围，补足数据后重跑；不手改账本 |
| `前复权基准变动/疑似除权除息，需人工处理：个股 ... 锚定日 YYYY-MM-DD 的前复权收盘价由 ... 变为 ...` 或 `前复权基准核对失败：锚定日 ... 缺失` | 上次运行后到本次抓取之间发生了除权除息（或数据源复权口径变化），新抓取的历史 qfq 价整体缩放；账本存的是真实现金/股数/旧基准成交价，直接继续会导致净值与 FIFO 盈亏失真 | **停止并上报控制器，不要手改账本**。核对公告/数据源复权口径与 `book.json.qfq_anchor`（上次运行日及其 qfq 收盘）；是否重置账本/更正复权数据由控制器决定。该失败已写一条 `error` 事件，处理完根因后用 `ack-error` 确认 |
| `账本不一致（可能上次写入中断），需人工核对：...` | 启动一致性自检失败：`book.last_run_date is None` 但 `equity.csv` 有行；或 `equity.csv` 非空时末行 `date != book.last_run_date`、行数 `!= book.trading_days`（进程中途被杀/调度重叠/手工改文件等导致 `book.json`、`state.json` 与 CSV 不吻合） | **停止并上报控制器，不要自动重跑、不要手改账本文件**。人工核对 6 个文件与事件流确认以哪份为准；损坏无法恢复时由控制器决定是否重建新账本。该失败不取数，已写一条 `error` 事件 |
| `账本正被另一个进程使用（锁文件 ...）` | `<book_dir>/.lock` 已存在：另一个 `run` / `promote` / `ack-error` 正在操作该账本（或上次进程异常退出留下残留锁） | **先确认是否真有另一个进程在跑**（看锁文件里的 pid/时间、进程列表、文件时间）；确认无进程使用且为异常退出残留后，方可手动删除该 `.lock` 再重试。锁冲突不取数、不改任何文件、也不写 `error` 事件。不要并发触达同一账本 |
| `不允许倒退重跑：请求目标 ... 早于账本上次运行日 ...` | 显式 `--date` 早于 `last_run_date` | 现在在取数前立即拒绝（不再先 fetch），并写一条 `error` 事件；改请求日期或新建账本 |

说明：硬失败写入的 `error` 事件**只追加事件**，不会被 `ack-error` 删除（审计留痕）；`unhandled_error_events` 只把最后一个 `error_ack` 之后的 `error` 视为未处理。正常结束（无论成功、失败、noop、锁冲突）都会删除本进程创建的 `.lock`；只有进程被强杀才可能残留 `.lock`。

### 6.3 补跑上限与不允许倒退

- **同一天重复运行**：`last_run_date` 已达目标 → 无操作（noop），不写任何文件（账本 6 个文件字节不变），退出码 0。
- **漏跑自动补跑**：`last_run_date < 交易日 <= 目标日` 的缺失交易日按日期升序逐日补跑；每一天各自用当日数据收盘评估并 T 日收盘成交，被拦委托当日作废不顺延；单次上限 **10 个交易日**。
- 超过上限：`错误：缺失 N 个交易日，超过单次补跑上限 10 天`（返回 2、不落盘、不推进）。处理：用 `--date` 分批推进，每批目标日距上次运行日不超过 10 个交易日（例如先 `--date` 到第 10 个交易日，再 `--date` 到第 20 个……），或恢复每日运行。
- **不允许倒退重跑**：显式 `--date` 在解析后、取数前立即拒绝：`错误：不允许倒退重跑：请求目标 YYYY-MM-DD 早于账本上次运行日 YYYY-MM-DD`（不再先 fetch，且会按硬失败记一条 `error` 事件）。CLI 没有 `--replay`；历史回放只在离线测试里存在。要重来只能换新的 `book_id` 重新建账。

### 6.4 周末 / 数据未更新

- 默认日期（不带 `--date`）目标 = 今天，实际落到"个股与指数最新共同交易日"。若今天不是交易日，或今天的数据还没更新（共同交易日 < 今天）：库层返回 `target_covered = False`，CLI 向 stderr 打印 `告警：最新数据只到 YYYY-MM-DD（请求至 YYYY-MM-DD），可能是非交易日或数据尚未更新`，退出码 0。
  - 若共同交易日比账本 `last_run_date` 新（例如今天数据延迟，但昨天还没跑）→ 照常把账本推进到该共同交易日；
  - 若账本已经跑到该共同交易日 → 输出 `无操作`，只有告警。
  - 告警会在数据覆盖今天之前每次运行都出现，属正常现象（周末）；交易日 18:30 后仍看到告警且最新共同交易日是昨天 → 先确认 Tushare 是否未更新，或加 `--refresh` 再试一次。
- 显式 `--date 今天` 而数据只到昨天 → **硬失败**（`数据尚未覆盖到请求日期 ...`），不会回落到昨天。日常自动化推荐用不带 `--date` 的默认日期（或确保当天数据已更新后再带 `--date`）。

### 6.5 数据源、缓存与覆盖选项

| 选项（`paper run`） | 默认 | 说明 |
|---|---|---|
| `--data-source {auto,baostock,akshare,cache}` | `auto` | `auto`：个股与指数先 baostock（每个源最多重试 2 次）再 akshare；`baostock`：只用 baostock；`akshare`：只用 akshare（东财接口可能断连，仅兜底）；`cache`：只读 `<cache-dir>/stock\|index/<代码>.csv` 缓存，缓存缺失/缺列/不覆盖一律报错 |
| `--refresh` | 关 | 跳过读缓存，强制重抓并覆盖写缓存。**不能与 `--data-source cache` 同用**，否则 `错误：--refresh 不能与 --data-source cache 同时使用：仅读缓存无法强制刷新`。每日自动运行建议开启（见 §4.1 缓存陷阱） |
| `--cache-dir` | `data/cache` | 缓存目录；个股在 `stock/`，指数在 `index/`。`cache` 只读缓存时必须有缓存文件 |
| `--breadth-history` | `data/derived/breadth.csv` | 历史广度 CSV（只读，不要改） |
| `--breadth-online` | `data/derived/breadth_online.csv` | 在线广度增量 CSV；`paper run` 只读合并 |
| `--paper-root` | `data/paper` | 账本根目录（`init` / `run` / `status` / `promote` / `ack-error` 都有此选项）。测试/演练时可指向独立目录以隔离真实账本 |

- `breadth_online add` 另有 `--path`（默认 `data/derived/breadth_online.csv`），`--date` 接受 `YYYYMMDD` 或 `YYYY-MM-DD`。
- 缓存命中用 `validate_coverage` 7 天容差判断，`--refresh` 是唯一强制重抓的开关。
- 个股/指数代码：`--code` 形如 `sh600031`；指数 `index_code` 来自账本（尾盘绝技为 `sh000001`），不能从 CLI 改。

### 6.6 不要手动改的东西

- **不要手动编辑** `book.json`、`state.json`、`equity.csv`、`trades.csv`、`orders.csv`、`events.jsonl`：加载时有严格键集/状态一致性/格式校验，手改轻则报错拒跑，重则污染审计证据与晋级结论。参数要改就新建账本；怀疑 bug 报给控制器。
- **不要手工编辑或伪造** `data/derived/breadth_online.csv`、`data/derived/breadth.csv`：广度只能通过 `python -m bubble.breadth_online add ...` 追加；缺数据就停下来报给控制器，不用估算/0/前一天代替。
- 不要删除、移动或复制账本目录（会造成同名未冻结副本 → `重复账本` 报错）；不要做 git 操作（工作区非 git，版本记录走台账）。
- 被允许的写入只有：`breadth_online add`（追加 `data/derived/breadth_online.csv`）、`paper init/run/promote`（写 `data/paper/**`）、`paper run` 取数时自动写 `data/cache/**`。

### 6.7 其它常见报错速查

| 报错（关键字） | 场景 | 处理 |
|---|---|---|
| `账本 'b1' 已存在：...；拒绝重复创建` | `init` 同名账本已存在于任一状态目录 | 换 `book_id`；不要删已有账本 |
| `book_id 非法：...` | 不符合 `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$` | 改名 |
| `未找到账本 'b1'（已在 ... 中查找）` | 账本不存在/拼错 | 检查 `--book` 与 `--paper-root` |
| `需要 --confirm 人工确认` | `promote` 未带 `--confirm` | 确认指标达标后加 `--confirm` |
| `晋级条件未满足：...` | 指标未达标 / 无净值记录 / 存在未处理错误事件 | 按列出的失败项继续运行或检查；若列出未处理错误事件（含 date/message），先排查根因再 `ack-error` |
| `账本不一致（可能上次写入中断），需人工核对` | 启动一致性自检失败（`book.json` 与 `equity.csv` 不吻合） | 停手并上报控制器；不要手改账本，不要盲目重跑（见 §6.2） |
| `前复权基准变动/疑似除权除息，需人工处理` | 重新抓取后锚定日 qfq 收盘价变化（疑除权除息） | 停手并上报控制器核对，不要手改账本（见 §6.2） |
| `账本正被另一个进程使用（锁文件 ...）` | 账本目录 `.lock` 已存在（并发调度重叠或残留锁） | 先确认无进程在用；确认是残留锁后手动删除 `.lock` 再重试（见 §6.2） |
| `--spec 与状态机模板 state_machine.json 的 stage_map['bull'] 不一致` | `init` 传入的 `--spec` 与 `config/state_machine.json` 的 bull 映射不是同一份信号定义 | 让 `--spec` 与 `stage_map["bull"]` 指向同一文件，或由控制器调整 `config/state_machine.json`；`stage_map` 才是实际执行口径 |
| `没有未处理错误事件，无需确认`（正常输出，非错误） | 无未处理 `error` 时执行 `ack-error` | 无需操作，返回 0 |
| `不允许的状态迁移：...` | 如 `unvalidated -> pending_live`、`pending_live -> validated` | 只能 `unvalidated → validated → pending_live` |
| `账本 'b1' 已晋级冻结（promoted_at=...），不可再运行` | 对已冻结归档目录运行（如手工指定了冻结副本） | 正常说应该定位到活跃副本；检查是否只有一个冻结副本（说明活跃副本被移走） |
| `账本 'b1' 已晋级冻结（promoted_at=...），不可重复晋级` | 对已冻结（`promoted_at` 非空）的账本执行 `promote`：`find_book` 只能定位到已冻结归档（例如晋级后活跃副本被手工移走/删除，只剩原目录或旧归档；正常晋级后 `find_book` 优先返回未冻结的活跃副本，不会走到这里） | 一个账本晋级后原目录即冻结，不可再次晋级；`validated → pending_live` 仍是对同一个 `--book` 执行 `promote --book b1 --to pending_live --confirm`（会自动定位 `validated/b1` 活跃副本，不是对冻结的 `unvalidated/b1` 晋级）。若只剩冻结归档：停止并上报控制器，不要手改 `promoted_at`、不要手工复制目录充当活跃副本 |
| `待实盘账本不运行` | 对 `pending_live` 账本执行 `run` | `pending_live` 仅隔离存放，不运行；阶段 2 设计如此 |
| `目标账本目录已存在，拒绝覆盖` | `promote` 目标状态目录已有同名目录 | 上报控制器，不要手删 |
| `账本在多个状态目录中重复存在...` | 出现多个未冻结同名账本 | 停止并上报控制器，不要自行删目录 |
| `追加日期 ... 早于已有最大日期，在线广度只允许按日期顺序追加` | `breadth_online add` 日期顺序错误 | 按日期升序补；中间缺日且已有更晚日期时上报控制器 |
| `日期 ... 已有不同记录：现有 ...；新值 ...` | 同日重跑但计数变了（数据修订/口径错） | 停止并原样上报，不自行改 CSV |
| `up_count + limit_down_count 不能超过 total` / `total 必须 >= 1` / `必须是整数` | 广度计数不变量或类型不满足 | 检查取数与统计口径，重新计算；不写坏数据 |

---

## 7. 待验证事项 / 待办提醒

### 7.1 【用户明确要求记住】回测上证指数验证条件 D 是否成立

> **当前状态：尚未验证，仅为约定口径。** 条件 D（"此前连续 K=5 个交易日收盘都在 MA5 下方、当日第一次收盘站上 MA5 → 当天不算牛市"）是用户 2026-12-21 追加的防假反转约定，写入 `config/scenario_rules.json` 的 `false_reversal_lookback_days = 5`，**没有经过历史回测证明有效**，不代表已成立；本阶段只是按此口径执行。

要回答的问题：

1. "下跌后第一次收盘站上 MA5"的那一天（D=False），其后指数表现是否真的弱于其它站上 MA5 的日子（假反转是否真实存在）？
2. 把 D 加入短线牛市判定后，尾盘绝技的信号质量与模拟盘表现是改善还是变差？
3. 结论：**保留 D**、**调整 K**（默认 5，可试 3/5/10 等）还是**删除 D**？

建议做法（研究任务，不改生产代码/配置）：

**数据**：上证指数 `sh000001` 日线收盘价（指数不复权；15:00 收盘口径）。可用本地 `data/cache/index/sh000001.csv`（先检查覆盖范围）或经授权用 Tushare MCP `index_daily` 取更长历史；样本建议至少覆盖 2010 年至最新（包含 2015、2018、2022 等下跌段与之后反弹段），避免只在单一牛/熊段得出结论。

**A. 指数层面（只需指数，不需要广度）**

1. 计算 `MA5_t = mean(close[t-4..t])`，`A_t = close_t > MA5_t`。
2. 事件定义：
   - 事件组 **R（首次站上，D=False）**：`A_t` 成立，且此前连续 K（默认 5）个交易日 `t-5..t-1` 每天都 `close < MA5`；
   - 对照组 **N（非首次站上，D=True）**：`A_t` 成立但不是 R（例如连续站上的第 2 天及以后）；
   - 可选参考：全部 `A_t` 日。
3. 对每个事件日 `t` 统计后续表现（先固定定义、写进报告）：
   - 次日收益 `close[t+1]/close[t] - 1`；
   - 5 日收益 `close[t+5]/close[t] - 1`；
   - 20 日收益 `close[t+20]/close[t] - 1`；
   - 胜率 = 对应持有期收益 > 0 的比例；
   - 最大回撤 = 事件后 1..N 日（如 20 日）内相对入场收盘价的最大浮亏 `max(1 - close[t+j]/close[t])`（或区间峰谷回撤，二者选一并注明）；
   - 各组样本数 n、均值、中位数、分布对比。
4. 对比 R 组 vs N 组（及全样本 A_t）：做简单显著性检验/置信区间（如 Mann-Whitney U 或 bootstrap；注意 R 事件互不重叠、N 事件可能重叠导致样本不独立，结论要写明这一局限）。
5. 敏感性：对 K=3、5、10 重复上述统计；观察结论是否只在某个 K 或某段极端行情下成立。可另加"前 K 日有几天在 MA5 下方"等替代事件定义作为稳健性参考（只写进报告，不改约定口径）。

**B. 策略层面（含广度，验证 D 对尾盘绝技信号/模拟盘的影响）**

1. 用同一份数据（同一标的一批个股 + 上证指数 + 合并广度）、同一套成本与撮合口径（整手 100 股、T+1、停牌/涨跌停不成交、**T 日收盘成交**、`DEFAULT_PARAMS`），对比两套场景口径：
   - **加 D**：牛市 = `A ∧ B ∧ C ∧ D`（现行口径，K=5）；
   - **不加 D**：牛市 = `A ∧ B ∧ C`（对照，相当于忽略防假反转）；
   - 其余完全相同（15:00 收盘口径、默认映射：仅牛市挂 `stages/尾盘绝技.signal.json`，其余空仓；空仓不强制卖出；owner_spec 管理等）。
2. **实现提醒**：当前 `bubble/scenario.py` 与 `config/scenario_rules.json` **没有"关闭 D"的开关**，`false_reversal_lookback_days` 只能调 K 且必须 `>= 1`。"不加 D"只是研究对照，需在**一次性的研究脚本**里复刻 `evaluate_scenario_frame` 的判定逻辑并把 bull 条件改成 `A ∧ B ∧ C`（或对 `scenario` 结果做等价后处理）；**不得改动生产代码、不得把研究口径写进 `config/`**；若研究结论要改动生产口径（删除 D 或改 K），须另立任务并经用户确认。
3. 对比指标：
   - 牛市天数、尾盘绝技 `entry` 全真的信号日数（`entry_all=True` 且空仓可开仓的日子）；
   - 信号后实际成交（**T 日收盘买**）到离场（`exit` / `stop_loss` / `take_profit` / `take_profit_price` 盘中止盈）的每笔收益、胜率、平均盈亏、盈亏比；旧 `stop_loss_price` 不再成交；
   - 整段回测/模拟盘：总收益、年化、最大回撤、年化÷回撤、年化超额（对上证）、交易笔数、资金曲线差异；
   - 单独看**被 D 剔除掉的"首次站上"日**（若无 D 会开仓的信号日）之后的实际收益：这些日子若普遍很快回落，D 有价值；若随后继续上涨、D 只是错过反弹，则 D 有害。
4. 决策口径（建议事先写死，避免事后挑结果）：
   - R 组次日/5 日/20 日收益与胜率显著差于 N 组，且加 D 后策略胜率/回撤/年化不劣或改善 → **保留 D（K=5）**；
   - R 组与 N 组无实质差异，或加 D 后信号/收益明显变差 → **考虑删除 D 或调整 K**（用同样方法对 K 网格比较，优先选多段样本都稳健的取值，警惕过拟合）；
   - 结论依赖少数极端行情或某一段样本 → 标注"证据不足、维持暂行口径"，记录在案并定期复看。
5. 产出：一份可复现的回测报告（脚本 + 结果表/数字 + 结论"保留 / 调 K / 删除" + 局限说明）交用户确认；**用户确认前不改任何生产配置**（`config/scenario_rules.json` 的 `false_reversal_lookback_days` 等）。

### 7.2 首次真实联网冒烟（待用户授权后执行；本手册写作时未执行）

目的：用真实数据跑 1 天账本，确认"取数 → 广度合并 → 场景判定 → 条件求值 → T 日收盘撮合/成交与委托 → 落盘"整条链路。**不计入离线单测**。

前置条件：用户授权联网；`data/derived/breadth_online.csv` 已回填且覆盖目标日往前 **120 自然日**内的全部交易日（完整回填 `2025-04-01` 起最稳，见 §2；只回填 30 个交易日会硬失败）。

步骤：

```bash
cd "C:/Users/July Workshop/Desktop/Target/Bubble V0.1"
python -m bubble.paper init --book smoke --code sh600031 --spec stages/尾盘绝技.signal.json
python -m bubble.paper run --book smoke --refresh
python -m bubble.paper status --book smoke
```

（如需与正式账本隔离，可在 `init` 与 `run`/`status` 都加上 `--paper-root <临时目录>`；按计划使用默认 `--paper-root` 时产物在 `data/paper/unvalidated/smoke/`。）

检查 `data/paper/unvalidated/smoke/` 的 6 个文件：

- `book.json`：`status="unvalidated"`、`last_run_date` = 最近共同交易日、`trading_days=1`、`promoted_at=null`；`stage_map`、`scenario_config`（sh000001、1800、15、5、5）、`promotion` 与默认一致。
- `state.json`：严格 JSON 9 个键；`cash + shares × 当日收盘 = 最新 equity`；`pending_order` **恒为 `null`**（不再生成次日委托；若出现非空值说明是旧状态，程序会直接报错而不是运行）。首日若条件满足且未被拦截，会按 T 日收盘价买入：`shares > 0`、`cash` 已扣成交额与买入费用；否则 `shares=0`、`cash=initial_capital`。
- `equity.csv`：恰 1 行（表头 + 1 数据行），`date` = `last_run_date`，`equity = cash + market_value`（首日有持仓则 `market_value=shares×当日收盘`，不是必然 100000.00）；`index_close > 0`，`scenario` ∈ `{bull, oscillation, bear, insufficient}`（回填覆盖足够时不应是 `insufficient`），`stage` 与映射一致（非 bull 为空）。
- `trades.csv` / `orders.csv`：表头固定（`trades.csv` 6 列、`orders.csv` **6 列**）。首日若成交，`trades.csv` 有对应买卖行、`orders.csv` 有同日 `filled` 行（`order_date=exec_date=last_run_date`）；被涨停/停牌/资金不足拦截时 `orders.csv` 有同日 `expired` 行（`shares=0`、拦截原因在 `reason`）；不会出现“次日开盘成交”的行。无委托/成交时仅表头。
- `events.jsonl`：每行合法严格 JSON；至少含 1 条 `run`（带 `scenario/stage/A/B/C/D/entry_all/unevaluated_rules`，`unevaluated_rules` 应列出分时类未评估规则）、1 条 `scenario`（`from: null` → 当日场景）、1 条 `bonus`；若当日有委托，会出现 `order_generated` 及**同日** `order_filled`/`order_expired`（成交另有 `trade`）；首日允许出现 `trade`/`order_filled`，不再固定“首日无成交”。
- `status --book smoke`：能正常打印场景、持仓、`次日委托 无（成交均在 T 日收盘）`、最新权益与晋级评估（1 个交易日，必然 `未达标` 并列出未通过项）。
- 幂等复验：再执行一次 `python -m bubble.paper run --book smoke --refresh` → 应输出 `账本 smoke 已运行至 ...，无操作` 且账本 6 个文件字节不变。

通过后由控制器把结果（命令、退出码、输出摘要、6 个文件核对结论）记录到台账。失败时保留完整 `错误：...` 原文上报，不要改参数/改数据硬跑通。smoke 账本是否保留或清理由控制器决定，不要自行删除。

### 7.3 日历时间与无人值守验收

- **3 个月模拟盘需要真实日历时间**：晋级门槛 `trading_days >= 60`（约 3 个月）只能一天一天累积，离线回放测试与单测只是机制证明，不能替代日历等待；阶段 2 只能交付可运行、可审计的机制。
- **连续 5 个交易日无人值守实际挂机**：需用户先启动 WorkBuddy 定时自动化（或任务计划程序），之后连续 5 个交易日不手动干预。验收时逐日核对：
  - `data/derived/breadth_online.csv` 每个交易日新增 1 行（不重不漏、日期递增）；
  - `python -m bubble.paper status --book b1` 的 `上次运行` 每交易日前进一天、`已运行` 天数递增；
  - `equity.csv` 每个交易日 1 行且日期连续；无 `错误：`；`告警：` 只应出现在周末/数据延迟时；
  - 期间不出现手工修改账本或广度的痕迹（可用 `events.jsonl` 审计：每日 1 条 `run` 事件）。
- 人工巡检建议：每个交易日或每周跑一次 `status --book b1 --paper-root <...>`，看 `last_run_date`、`trading_days`、未通过项；关注是否有漏跑的交易日（补跑上限 10 天）与广度缺失。满 60 交易日后人工检查晋级评估，再决定是否 `promote --to validated --confirm`。
- 阶段 5：打包 exe 时把"闹钟"内置（替换 WorkBuddy 自动化触发壳），届时实盘通道、GUI、风控等另行设计。

---

## 附：命令与默认路径速查

| 用途 | 命令 |
|---|---|
| 追加一日在线广度 | `python -m bubble.breadth_online add --date YYYY-MM-DD --up-count N --limit-down-count N --total N [--path <csv>]` |
| 建账 | `python -m bubble.paper init --book <id> --code sh600031 --spec stages/尾盘绝技.signal.json [--capital 100000] [--paper-root <dir>]` |
| 每日运行（手动） | `python -m bubble.paper run --book <id>` |
| 每日运行（自动化推荐） | `python -m bubble.paper run --book <id> --refresh` |
| 指定日期/补跑（每批 ≤10 交易日） | `python -m bubble.paper run --book <id> --date YYYY-MM-DD --refresh` |
| 查看状态 | `python -m bubble.paper status --book <id> [--paper-root <dir>]` |
| 晋级 `unvalidated → validated` | `python -m bubble.paper promote --book <id> --to validated --confirm` |
| 晋级 `validated → pending_live` | `python -m bubble.paper promote --book <id> --to pending_live --confirm` |
| 确认未处理错误事件（排查后） | `python -m bubble.paper ack-error --book <id> [--paper-root <dir>]` |
| 合并广度自检 | `python -c "from bubble.breadth_online import load_combined_breadth; d=load_combined_breadth('data/derived/breadth.csv','data/derived/breadth_online.csv'); print(d['date'].min().date(), d['date'].max().date(), len(d))"` |

默认路径：历史广度 `data/derived/breadth.csv`；在线广度 `data/derived/breadth_online.csv`；账本根 `data/paper/{unvalidated,validated,pending_live}/<book_id>/`；行情缓存 `data/cache/`；配置 `config/{scenario_rules,state_machine,promotion}.json`；信号定义 `stages/尾盘绝技.signal.json`（教材原文 `stages/尾盘绝技.json`、`docs/stages/尾盘绝技.md` 保留不动）。
