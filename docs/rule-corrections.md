# Bubble 规则勘误：成交时点与旧路径迁移

- 日期：2026-12-21（Asia/Shanghai）
- 状态：**现行口径记录**；本文件是旧文档顶部勘误的总入口。
- 权威依据：用户 2026-12-21 21:25 设计批准与追加决定；`docs/superpowers/specs/2026-12-21-bubble-阶段4-构思自动化与全市场模拟-design.md` §4、§12、§16。
- 实现证据：`docs/superpowers/plans/phase4-briefs/task-A-report.md`（Stage 1 迁移）、`task-B-report.md`（Stage 2 `paper` 迁移）、`task-5-report.md` / `task-6-report.md`（Stage 4 引擎/CLI）；测试见各报告与 `tests/`。

## 1. 结论先行

1. **旧“信号依赖收盘价 → 次日开盘成交”是上一轮 agent 的误记，不是用户口径。** 该写法出现在旧阶段 1 设计/公式文档、旧 stage 文件、`bubble/stage.py`、`formula.py`、`engine.py`、`pipeline.py`、`paper.py`、阶段 2 设计及旧测试中；工作日志曾把它写成“用户修正设计”，但原始对话无法核对，用户已明确否认。按用户 2026-12-21 21:25 指示，旧口径按误记处理，不进入新主链路。
2. **现行信号驱动成交规则**（Stage 4 权威口径，同时适用于已迁移的旧 Stage 1 单标信号链路/Stage 2 `paper`）：
   - **买入**：T 日收盘后评估，满足 `open_condition` 全部且 `buy_condition` 全部 → **T 日收盘价**成交；
   - **止损**：`stop_loss` 在收盘后检查，任一为真 → **T 日收盘价**卖出；
   - **平仓 / 止盈**：`close_condition` / `take_profit` 用 T 日 high/low/open 区间判定与成交（见 §2）；
   - **不再有“次日开盘”成交枚举、隔夜委托或“首日只生成委托”**。
3. **旧 Stage 1 信号驱动单标的链路与旧 Stage 2 `paper` 已在本轮迁移为收盘成交**（用户 21:25 明确要求“现在就把旧路径一起全改成收盘价成交”）；旧测试已按新口径更新。**旧 Stage 1 多标的资产配置 `bubble/portfolio.py` + `tests/test_portfolio.py` 不在此次迁移范围**，仍按“首日开盘建仓、期间末收盘出信号、下一交易日开盘再平衡”的原口径保留（见 §3.4、§7）。旧 `尾盘绝技` 的人类可读策略条件原文保留，不作为新 Stage 4 模板。
4. **阶段 3 的永久组合、家庭 95/5、风控研究不改**（含已批准数字与月末再平衡/贡献日的开盘执行口径）；`paper` 可选风控 overlay 继续默认关闭、未验证、不推荐默认启用，只把其成交层随 `paper` 迁移到 T 日收盘。
5. **Stage 4 新格式是机器优先的 stage v2**；旧人读公式标准（`docs/stage-formula-standard.md`）与旧 7 字段 stage 只是历史/旧测试资产，不再约束新流程。新 Stage 4 不是“人读公式转 stage 七字段”的延续。
6. **旧文档不删除、不篡改历史正文**：只加顶部勘误和必要的操作章节更新；旧测试 `tests/test_formula.py` 仍逐字校验旧公式 spec 的历史策略段落，因此这些历史文字必须保留。

> 不要把本文件误解为“所有模块都禁止开盘成交”：**旧 Stage 1 多标的资产配置 `bubble/portfolio.py`** 仍按原口径在首日/再平衡次一交易日开盘成交（见 §3.4、§7）；**阶段 3 永久组合**的月末再平衡/贡献日仍按已批准口径在次一交易日开盘执行；家庭与风控研究亦不改。**本次纠正的是信号驱动的 Stage 1 单标的链路/Stage 2 `paper`/Stage 4 与 `paper` 成交层。** 在信号驱动范围内，不存在任何把“次日开盘”当作现行规则的成交路径；旧文档正文里的相关句子均为历史误记，以顶部勘误和本文件为准。

## 2. 现行统一成交规则（设计 §4.2）

按 T 日收盘后处理顺序：

1. **评估时点**：T 日收盘后，使用 ≤T 的已收盘日线数据计算指标与信号；允许依据收盘价计算指标/信号（盘后固定价格交易假设）。
2. **买入**：`open_condition` 全部为真且 `buy_condition` 全部为真 → **T 日收盘价**成交（T 日盘后固定价格交易）。不是 T+1 开盘，也不是尾盘 14:50 盘中成交。
3. **止损**：持有仓位在 T 日收盘后若 `stop_loss` 任一表达式成立 → **T 日收盘价**卖出。
4. **平仓 / 止盈**：使用 T 日价格变化区间判定与成交：
   - 方向 `"up"`：`high >= price` 触发；成交价 = `max(open, price)`（高开越过目标，按开盘价成交）；
   - 方向 `"down"`：`low <= price` 触发；成交价 = `min(open, price)`（低开越过触发价，按开盘价成交）；
   - `take_profit` **只允许**方向 `"up"`；`close_condition` 可为 `"up"` 或 `"down"`。
5. **同一持仓的日内/收盘顺序**：
   - 先用当日区间处理 `close_condition`，再处理 `take_profit`；两者都触发时保守取 `close_condition`；
   - 若仍未离场（含未被阻断），收盘后检查 `stop_loss`；成立则按收盘价卖出；
   - 然后处理当日新买入。
6. **T+1**：T 日买入的股票当日不能卖出；任何卖出规则只对买入日之前的持仓生效。
7. **停牌 / 涨跌停**：无当日 K 线或 `volume == 0` = 停牌，不买不卖、继续持有并按最后可用收盘价盯市；买入在涨停价不成交，卖出在跌停价不成交；被拦截的退出**不顺延、不穿透**：下一交易日重新按当时数据判断，不保留委托。**Stage 4 新引擎**的涨跌停阈值按设计 §8.4 做日期/板块/逐行名称近似（主板 9.7%、主板 ST 5%、创业板 2020-08-24 前 9.7% 后 20%、科创板 20%、北交所 30%；历史 ST 清单不完整会披露）；**旧 Stage 1/2 本次只迁移成交时点**，仍使用其既有板块阈值（主板 9.7%、ST 5%、创业板/科创板 20%；不做创业板历史日期切换），不改其涨跌停实现。
8. **无 timing 字段**：新 stage v2 没有 `entry_timing` / `exit_timing` / `signal_depends_on_close` 等字段；AI 不能指定次日开盘、尾盘或盘中其他买入方式。
9. **成本**：沿用 `bubble.cost.DEFAULT_PARAMS`（佣金、最低 5 元、印花税卖出、过户费、滑点），按成交价/股数计算。

### 2.1 与旧口径的对照

| 场景 | 旧误记口径（历史，不再生效） | 现行口径 |
|---|---|---|
| T 日出现买入信号 | 生成次日开盘委托，T+1 开盘买 | **T 日收盘价买** |
| T 日出现离场/止损信号 | 次日开盘卖（或盘中止损价成交） | **T 日收盘价卖**（`stop_loss`/收盘条件） |
| 信号依赖当日收盘价 | 不得收盘成交，必须“回退次日开盘” | **合法**：盘后固定价格交易，T 日收盘成交 |
| 止盈 | `high >= tp` 盘中止盈（保留） | 仍不变：`max(open, tp)` 成交，且只有 T+1 可卖份额 |
| 旧 `stop_loss_price` | 盘中止损，优先于止盈 | **已弃用成交作用**：不再产生盘中卖；仅旧路径保留字段校验/求值兼容，止损由收盘 `stop_loss` 条件承担 |
| 未成交委托 | 隔夜 pending，次日撮合/作废 | **不生成隔夜委托**；当日被拦即作废，下一日重评 |
| 首日运行 | 只生成委托、不成交 | 满足条件即可**首日收盘成交** |

> 关于旧“次日开盘”的来源细节见设计 §4.1；本文件不重写历史正文。

## 3. 用户 21:25 决定与旧路径迁移范围

用户 2026-12-21 21:25：批准 Stage 4 设计，并明确要求**本轮把旧 Stage 1/2 路径一起改为收盘价成交**，不等后置。迁移范围（信号驱动部分）：

- **迁移**：Stage 1 的 `stage.py` / `formula.py` / `signal.py`（timing 校验）、`engine.py`、`pipeline.py`、`report.py`、`main.py`，`stages/尾盘绝技.json` 与 `stages/尾盘绝技.signal.json` 的 timing 元信息，旧 timing 相关测试与操作文档；Stage 2 `paper.py` 的成交/委托/盘中止盈止损/风险执行/事件/CLI 行为，旧 paper/promotion/replay/risk_paper 测试与文档。
- **不迁移**：旧 Stage 1 的多标的资产配置 `bubble/portfolio.py` 与 `tests/test_portfolio.py`（不是 stage 信号驱动；仍为下一交易日开盘再平衡，见 §3.4）；阶段 3 的 `permanent.py`、`household.py`、`risk_study.py`、`risk.py` 及其已批准口径、数字和测试；Stage 4 隔离包是另写的新引擎，不改旧 Stage 3。
- **旧 `尾盘绝技`**：策略条件原文保留（含“尾盘 14:50 / 最后 5-10 分钟”等历史表述与未评估分时规则），只改成交时点元信息与 timing 说明；它是旧路径演示/历史资产，不是新 stage v2 的模板。

### 3.1 Stage 1 迁移结果

依据 Task A 报告（`task-A-report.md`）：

- `stage.TIMINGS` 现仅为 `("收盘",)`；`Timing` 仅 `CLOSE = "收盘"`；旧 `尾盘`/`次日开盘` 传入 `StageConfig`/`formula`/`signal`/`engine` 均报错。
- `signal_depends_on_close` 仍是必填显式 bool（`engine` 任何情况下都要求显式传；`formula` JSON 必填；`pipeline`/CLI 透传），但 **`收盘 + True` 合法**，不再报“必须次日开盘”。它保留为显式声明/防误用字段，不再与收盘成交冲突。
- `engine.run_backtest`：`signal==1` 当日收盘价买入；`signal==0` 当日收盘价卖出（T+1/停牌/跌停约束保留）；`take_profit_price` 仍是日内 `high >= tp → max(open, tp)`，先于收盘信号；`stop_loss_price` 不再参与撮合（保留字段校验/非正价格拒绝，标为 deprecated）。不产生 pending、不再有次日开盘分支。
- `pipeline`：`to_stage_fields(..., exit_timing="收盘")`，无公式分支也走收盘；报告文案改为收盘规则，删除“尾盘回退次日开盘/未来函数回退”说明。
- `main.py`：`--signal-depends-on-close` 变为必填 CLI 参数（engine 要求显式 bool）；旧 `尾盘绝技` 调用需显式传该参数。
- `stages/尾盘绝技.json` / `.signal.json`：`entry_timing: "收盘"`、`signal_depends_on_close: true`；`stop_loss` 仍为 `close < ma(close, 30)`（收盘信号→收盘卖）；`take_profit` 仍为日内 `max(open, 挂单价)` 逻辑；`exit=[]`、`平仓条件`未量化、分时未评估规则均保留。`stages/尾盘绝技.json` 仅改“与回测引擎的关系”中的 timing 描述；策略条件原文不动。
- 旧 `尾盘绝技` 人读文档 `docs/stages/尾盘绝技.md` 顶部加勘误块、策略条件原文保留不改；旧公式 spec 顶部加勘误块并保留历史 timing 段落供 `test_formula` 逐字校验。
- 首行 `signal==1` 的旧 `bubble.main` 回测现在会因缺前收而显式报错；CLI 测试首行信号改为 0（见 Task A 报告 §4.4）；应把区间前移提供前收或首行无信号。

### 3.2 Stage 2 `paper` 迁移结果

依据 Task B 报告（`task-B-report.md`）：

- **无次日 pending**：`step_paper_day` 不再执行上一日 pending，也不生成下一日 pending；`state.pending_order` 保留 9 键兼容结构，但新运行恒为 `null`。`load_state`/`step_paper_day`/`status`/`run`/`promote` 遇到任何非空旧 `pending_order` 都显式 `ValueError`（提示旧次日开盘委托已取消、V0.1 未创建真实旧账本、按新规则新建账本），**不暗中按旧规则跑、不静默清空**。`promote` 在复制/冻结前也校验。
- **每个 run 日 T 的顺序**：入参/旧 pending 校验 → 场景/stage/owner 条件（≤T 数据）→ 盘中止盈（仅 `take_profit_price`）→ 风控评估（规则不变）→ 当日委托决策（至多一笔）→ **T 日收盘撮合全部买卖** → 收盘盯市 → 事件/落盘。
- **同日收盘成交**：买入、owner `exit`/`stop_loss`/`take_profit_condition`、风控 `risk_clear`/`risk_reduce` 均按 T 日收盘价；T+1、停牌、涨停不买/跌停不卖、整手、成本约束保留。首日即可收盘成交。`take_profit_price` 仍是日内 `high >= tp → max(open, tp)`，仅对 T+1 可卖份额、跌停/停牌拦截；`stop_loss_price` 仍求值/校验（兼容旧 spec，非法表达式仍报错）但**不再参与成交**，止损由收盘 `stop_loss`/`exit` 条件承担。旧 `latch`/恢复/风险事件/`risk_reduce` 目标等规则保留。
- **同日不回买**：`paper` 每日仍至多一笔；持仓日只考虑 owner/风控卖单，空仓日才考虑 `entry`；owner/风控当日收盘卖出后不会用回款同日再买，下一交易日重评。此点与 Task B 报告 §3.1 一致（旧 `paper` 单一持仓语义；Stage 4 新引擎同样排除当日已卖股）。
- **`orders.csv` 仍是既有 6 列**：`order_date, exec_date, side, shares, status, reason`（不是 8 列）；新运行 `order_date = exec_date = T`；`filled` 或 `expired`（被 T+1/停牌/涨跌停/资金不足拦截），被拦当日作废不顺延。`order_generated` → 同日 `order_filled`/`order_expired`；`events.jsonl` 顺序随之为 `scenario` → `intrabar_exit`/`trade` → `risk_trigger`/`risk_recover` → `order_generated` → `order_filled`/`order_expired` → `trade` → `risk_block_buy` → `run` → `bonus`（详见 Task B 报告 §2）。
- **`trades.csv` / `equity.csv` / `book.json` 表头不变**；`state.json` 仍 9 键（启用风控时 12 键）；`stop_loss_price` 成交原因不再产生，`take_profit_price` 仍为 `take_profit` kind；风控部分卖出成交股数落 `trades.csv`/`orders.csv`，余额保留 `buy_date`/`owner_spec`。
- **CLI 文案**：`run` 打印 `下一委托：无（不生成次日委托，成交均在 T 日收盘）`；`status` 打印 `次日委托 无（成交均在 T 日收盘）`；`run` 不再打印“次日开盘撮合”。首日成功输出、事件/成交/委托数量以实际运行为准（不再固定“首日只生成委托/0 成交”）。
- **真实账本**：V0.1 至今未创建真实 `data/paper/`，故没有真实旧账本迁移负担；若外部存在带非空 `pending_order` 的旧 `state.json`，按上条明确拒绝，不自动改写。
- **风控 overlay**：仍默认关闭、**未验证**、不建议默认启用；阶段 3 风险研究结论不变。启用时只是把原先“次日开盘”的风控卖单执行改为 T 日收盘；风控评估、目标股数、latch、清仓/降仓、事件等规则按 Task B 报告保留。

### 3.3 阶段 3 不迁移（明确边界）

- `permanent.py`：永久组合的月末/再平衡、贡献日处理、现金收益、`next_open` 语义（t 日收盘判定、次一交易日开盘成交）**保持阶段 3 已批准口径**；`permanent` 验证数字不变。
- `household.py`：家庭 95/5 月供、现金桶、总览，不自动注入 `paper`，不改。
- `risk_study.py` / `risk.py`：风控研究基线、三模式、验证结论与数字不改；`config/risk_rules.json` 候选阈值**未通过验证、不建议默认启用**的结论不变。
- 因此 `docs/stage3-runbook.md` 只在顶部勘误与 `paper` 相关段落修正，永久/家庭/风控研究章节保持原样。

### 3.4 旧 Stage 1 多标的资产配置（`bubble/portfolio.py`）不迁移

- `bubble/portfolio.py` 的 `run_portfolio_backtest` 是**资产配置类 ETF 组合回测**（等权/自定义权重、定期再平衡），不是单标的 stage 信号驱动，也不是 Stage 4 的选股引擎。
- 其既有口径**保持不变**：首个交易日**开盘**按目标权重首次建仓；周末/月末/季末/每日再平衡在期间末**收盘**形成信号，**下一交易日开盘**（`open_qfq`）执行调仓；整手、成本、约束沿用原实现。`tests/test_portfolio.py` 的 next-open 断言亦未修改。
- 因而不把“旧 Stage 1 全部迁移为收盘”作为结论：**迁移的是旧 Stage 1 的单标的 stage/formula/signal/engine/pipeline/`尾盘绝技` 与 Stage 2 `paper`**；`portfolio.py` 属 legacy 资产配置，继续保留开盘语义（与本文件 §7 一致）。阶段 3 `permanent.py`/`household.py`/`risk_study.py` 是另一套独立实现，同样未改。

## 4. 旧人读公式标准与旧资产

- `docs/stage-formula-standard.md`（2026-12-20）与旧 7 字段 stage / `Formula` 是**上一阶段的人读公式规范**：五个中文字段 + `entry_timing`/`exit_timing`/`signal_depends_on_close`/`calibration`/`data_dependencies` → `stage.REQUIRED_FIELDS`。它仍被旧 Stage 1 代码与 `tests/test_formula.py` 读取；**不是 Stage 4 的格式**，也不再约束新流程。
- 新 Stage 4：`stages/generated/<stage_id>.stage.json`，机器优先 v2 JSON（`schema_version, stage_id, name, [description], open_condition, buy_condition, stop_loss, close_condition, take_profit`），由 `bubble.stage4.schema` 严格校验、`bubble.stage4.simulator` 执行；无 timing/数据依赖字段、无任意代码。
- 旧 `stages/尾盘绝技.json`、`stages/尾盘绝技.signal.json`、`docs/stages/尾盘绝技.md` 只作为历史与旧测试资产保留；`尾盘绝技` 策略条件原文不重写。不要用旧公式/旧 stage 模板生成 Stage 4 文件，也不要让 AI 按旧 `尾盘绝技` 的人读公式直接改写新规则。
- 旧人类公式标准文档顶部已加“历史归档/勘误”块；正文保留旧 tests 的逐字 oracle。测试 `tests/test_formula.py` 仍通过（本轮已运行，见 Task 7 报告）。

## 5. 文档勘误索引

以下文档已加顶部 **勘误块**（正文历史不重写；操作章节已按需要更新）：

| 文档 | 勘误/更新 |
|---|---|
| `docs/superpowers/specs/2026-12-20-bubble-回测引擎-design.md` | 顶部勘误：`次日开盘`/“信号依赖收盘必须次日开盘”为历史误记；以本文件与阶段 4 设计 §4 为准；旧正文保留。 |
| `docs/superpowers/specs/2026-12-20-bubble-尾盘绝技公式-design.md` | 顶部勘误：同上；旧策略条件与 `次日开盘成交` 历史段落保留供 `test_formula` 逐字校验；旧公式不再约束 Stage 4。 |
| `docs/superpowers/specs/2026-12-20-bubble-阶段1-闭环验证-design.md` | 顶部勘误：旧 `TIMINGS` 仅 `尾盘`/`次日开盘`、`stop_loss_price` 盘中止损、331 项等为历史误记/快照；信号驱动 Stage 1 已迁移收盘/`stop_loss` 收盘/`stop_loss_price` 不再成交；旧 `bubble/portfolio.py` 多标的资产配置仍 next-open、不在迁移范围；正文保留。 |
| `docs/superpowers/specs/2026-12-21-bubble-阶段2-模拟盘与双层状态机-design.md` | 顶部勘误：旧 `pending_order`/次日委托设计已被 §4 收盘口径与阶段 4 设计 §12.3.2 取代；旧正文保留。 |
| `docs/superpowers/specs/2026-12-21-bubble-阶段3-风控与仓位管理-design.md` | 顶部勘误：仅 `paper` 成交层改为 T 日收盘；永久/家庭/风控研究不改；风控 overlay 仍未验证/默认关。 |
| `docs/stage-formula-standard.md` | 顶部历史归档勘误（timing 仅 `收盘`；旧人读标准不约束 Stage 4；旧正文与结构保留供旧测试）。 |
| `docs/stage2-runbook.md` | 顶部勘误 + 操作章节迁移：无次日委托、首日可成交、`orders.csv` 6 列、同日 `order_date=exec_date`、`pending_order` 恒 null/旧非空拒绝、`stop_loss_price` 不再成交、风控/研究对比改收盘口径；保留历史注记。 |
| `docs/stage3-runbook.md` | 顶部勘误 + 仅 `paper`/旧 next-open 引用（如 §1.4、§5.4 等）改收盘；永久/家庭/风控研究规则、验证数字与风险-off 结论不变。 |
| `docs/stages/尾盘绝技.md` | 顶部加勘误：第 10 行 `entry_timing=次日开盘` 为历史记录；现行可执行 `stages/尾盘绝技*.json` 为 `收盘`；策略条件原文不重写（`test_formula` 逐字 oracle）。 |
| 旧公式 spec 正文、旧设计正文 | **不重写**（历史原文；`test_formula` 逐字 oracle）；其 timing 说明由顶部勘误覆盖。 |

历史 `output/*/report.md` 或旧运行产物中可能仍含“次日开盘”旧文案；它们是历史运行产物，未重跑覆盖。Stage 4 新 CLI/Markdown 报告不再使用次日开盘口径（`bubble/stage4/report.py`）。

## 6. 迁移后的自检/查找位置

- **Stage 1 信号驱动链路**：`python -m pytest -q -W error tests/test_stage.py tests/test_formula.py tests/test_signal.py tests/test_engine.py tests/test_pipeline.py tests/test_report.py tests/test_cost.py`（Task A 最终 494 passed；相关合计 669 passed）。
- **旧 Stage 1 `portfolio.py`（不迁移）**：`tests/test_portfolio.py` 仍覆盖首日开盘建仓/下一交易日开盘再平衡，未改；不要把它当作已迁移的收盘路径。
- **Stage 2**：`tests/test_paper_core.py tests/test_paper_cli.py tests/test_paper_replay.py tests/test_promotion.py tests/test_risk_paper.py tests/test_household.py`（Task B 最终 295 passed；旧非 Stage4 全量 1817 passed）；旧 pending 拒绝、同日成交、6 列订单、风控同日收盘卖等均有测试。
- **Stage 4**：见 `docs/stage4-runbook.md` 与 `tests/test_stage4_*`；全市场真实运行/验证数字见 `docs/stage4-validation-report.md`（Task 8 完成后），本轮 Task 7 不预填未运行数字。
- **规则原文**：设计 §4.2（统一成交）、§12.3（旧路径精确迁移）、§16（builder-check 裁定）。实现发现与规则不一致时，先停下对照设计与本文件并报告，不要静默恢复旧“次日开盘”行为。

## 7. 仍然有效的“开盘”语义（避免误伤）

- **旧 Stage 1 多标的资产配置 `bubble/portfolio.py`**：首日开盘建仓；期间末收盘出再平衡信号，**下一交易日开盘**执行（`open_qfq`）；`tests/test_portfolio.py` 保留该口径。它不属于 stage 信号驱动迁移（见 §3.4）。
- 阶段 3 **永久组合**：月末检查在收盘，次一交易日**开盘**完整再平衡；贡献日先撮合前一日 pending 再记现金；现金利息在每日开盘前计。仍按阶段 3 设计批准口径（见 `docs/stage3-runbook.md` §1.3）。
- 阶段 3 **家庭/风控研究**：不改；其文档中的开盘/next-open 描述属于阶段 3 资产配置/研究口径，不属于本次信号成交勘误。
- 旧 Stage 1/2 的“盘中止盈”仍为日内 `high >= take_profit_price → max(open, price)`；这是**止盈**，不是把平仓都当收盘。Stage 4 的 `close_condition`/`take_profit` 同样用 high/low/open 区间。
- 历史旧代码/旧文档中可能仍有 `次日开盘` 字样作为历史记录或被拒绝的旧枚举；它们不代表现行规则。**信号驱动的现行规则里没有次日开盘成交。**
- 历史回测与旧路径迁移结果均不构成收益承诺，也不构成投资建议；旧文档中与此相冲突的收益性表述仅作历史记录。

## 8. 范围提醒（无 UI / 不接 TuShare / 旧路径 / Stage 3）

- 当前只有 CLI/后端，**无 UI**、无定时任务/实盘/完整 exe；本轮**不接 TuShare**、不接其它行情 API/实时数据（数据更新由 WorkBuddy 连接器离线补数，后续阶段再接）。
- **旧 paper/pipeline 已迁移**：旧 Stage 1 单标的信号链路与 Stage 2 `paper` 按本文件 §2/§3 使用 T 日收盘成交；legacy 代码/测试/文档保留作历史/兼容，不删除；Stage 4 是独立新链路。**旧 `bubble/portfolio.py` 多标的资产配置不迁移**（仍 next-open，见 §3.4/§7）。
- Stage 4 **独立、不读写真实旧账本**；V0.1 无真实 `data/paper`、`data/portfolio` 账本；旧 `pending_order` 非空状态显式拒绝，不静默迁移。
- 阶段 3 `permanent` / `household` / `risk_study` **未改**：永久组合月末再平衡/贡献日仍按已批准的开盘执行口径；家庭与风控研究规则、已批准验证数字、风控 overlay 未验证/默认关闭/不建议默认启用结论均不变。
