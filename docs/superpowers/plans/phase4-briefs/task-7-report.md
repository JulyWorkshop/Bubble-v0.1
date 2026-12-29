# Task 7 报告：Stage 4 Skill、示例 stage、规则勘误与运行手册

- **状态**：完成（Task 7 交付物全部落盘；示例/CLI 校验与定向测试通过；**已同步 Task 6 Fix round 1** 的 I-1 输出路径白名单、I-2 范围/旧路径局限、M-1 ETF 请求区间交叉校验、M-2 子集范围措辞；并完成 **Task 7 独立 review fix round 1**：I-1 重复键路径、I-2 Stage 1 设计/尾盘绝技人读版勘误、I-3 `portfolio.py` 不迁移范围、minors 与根 README。**未执行真实全市场运行**，验收数字/运行时间留给 Task 8）。
- **工作区**：`C:\Users\July Workshop\Desktop\Target\Bubble V0.1`（非 git；未 `git init`/commit/push；未派子代理）。
- **依据**：`docs/superpowers/plans/phase4-briefs/task-7-brief.md`；设计 `docs/superpowers/specs/2026-12-21-bubble-阶段4-构思自动化与全市场模拟-design.md` §4、§5–§12、§16；`task-A-report.md`、`task-B-report.md`、`task-2-report.md`、`task-4-report.md`、`task-5-report.md`、`task-6-report.md`；`bubble/stage4/{cli,report,schema,simulator,etf,local_data,metrics}.py` 与 `--help` 实际输出。
- **只写 owned 文件**：本报告列出的 Skill、examples、docs、tests、report；未改产品代码、其它测试、计划、ledger、数据、`data/`、`stock data/`、`output/`、真实账本。未联网、未安装依赖。

## 1. 交付文件

### 1.1 新增

| 文件 | 字节 / 行 | 内容 |
|---|---:|---|
| `skills/bubble-stage-author/SKILL.md` | 19,994 / 231 | 任意 agent 可用的 stage v2 制作 Skill：访谈、schema/DSL 速查、五类条件、限制、校验循环、可选冒烟、验收清单、安装/复制说明；含 `ma_cross_volume` 完整示例，指向参考文件；含 `--out` 严格白名单、重复键路径、Task 6 Fix round 1 提示 |
| `skills/bubble-stage-author/references/stage-v2-reference.md` | 25,615 / 211 | 随附完整参考：两个示例全文、想法→公式片段、Schema 边界、DSL 全部列/函数/lookback、原始缺失 vs 非有限、执行顺序/计数/成本、错误路径表（含重复键键路径）、反模式表、Task 6 Fix round 1 路径/范围/限制、breakout 止损死条件提示 |
| `stages/generated/examples/ma_cross_volume.stage.json` | 821 / 24 | 均线状态 + 放量示例（仅示例、非推荐）；open 引用 `market_close` |
| `stages/generated/examples/breakout_20.stage.json` | 755 / 24 | 20 日高点突破示例（仅示例、非推荐）；无外部市场前提 `1 == 1` |
| `tests/test_stage4_examples.py` | 21,167 / 555 | 28 项离线守卫：示例严格 JSON/字段/表达式、`load_stage_file`、`validate_stage_dict`、CLI `validate --json`、Skill frontmatter/内容/示例一致、重复键路径、勘误与 runbook 关键口径（含 I-1 路径、I-2 范围、M-1/M-2）、5 份旧设计 + `尾盘绝技.md` 顶部勘误、portfolio 不迁移、README |
| `docs/rule-corrections.md` | 23,680 / 153 | 旧规则错误来源、现行成交规则、Stage 1 单标链路/Stage 2 迁移、Stage 3 不迁移边界、**§3.4 旧 Stage 1 `portfolio.py` 不迁移**、旧人读标准历史化、文档 errata 索引（含 Stage 1 设计/尾盘绝技人读版）、仍有效的开盘语义（portfolio/Stage 3）；§8 范围提醒 |
| `docs/stage4-runbook.md` | 52,205 / 372 | Stage 4 完整运行手册：数据前提（广度交叉校验条件化）、三个子命令实际 flags、`--out` 严格白名单（I-1）、重复键键路径、输出文件/字段/ETF 双口径（信封顶层 vs results[].summary）、R7/R8/R9、I-2 范围/旧路径局限、**portfolio 不迁移**、M-1 ETF 区间校验、M-2 子集范围、breakout 止损优先级提示、Skill 流程、限制/验证状态、Task 8 路径提醒、旧路径迁移、排查 |
| `docs/superpowers/plans/phase4-briefs/task-7-report.md` | 本文件 | 交付与证据 |
| `README.md` | 5,900 / 66 | 根目录概览：Stage 1–3 已完成、Stage 4 主链路已实现/执行验证待 Task 8；Skill/runbook/勘误/验证入口；数据与边界（无 UI/不接 TuShare/无真实账本/旧 portfolio 不迁移）；已知限制；不预填未运行数字 |

### 1.2 修改（均仅 docs）

| 文件 | 改动 |
|---|---|
| `docs/stage-formula-standard.md` | 顶部加“勘误块 / 历史归档”：旧人读标准不再约束 Stage 4；现行 timing 仅 `收盘`；旧正文保留供旧测试；旧 `次日开盘` 仅历史。正文/章节未重写 |
| `docs/stage2-runbook.md` | 顶部加勘误块；更新 §1.3、§3.4、§4.1、§5.1、§6.3、§7.1-B、§7.2 等 current 操作：无次日 pending、首日可收盘成交、`orders.csv` 6 列、`order_date=exec_date`、`pending_order` 恒 null/旧非空拒绝、`stop_loss_price` 不再成交、`take_profit_price` 仍日内、同日风控/条件卖出、状态/输出示例；保留历史注记 |
| `docs/stage3-runbook.md` | 顶部加勘误块（仅 `paper` 成交层迁移；Stage 3 永久/家庭/风控研究不改、风控-off 结论不变；index 数据快照补充）；仅更新 §1.4、§5.1/§5.2/§5.3/§5.4 的 `paper` 旧 pending/next-open 文字；§1.4 行 61 的“盘中止盈止损”改为 owner exit（收盘条件）+ 盘中止盈（`take_profit_price`）/旧 `stop_loss_price` 不成交；永久/家庭/风控研究规则与验证数字未改 |
| `docs/superpowers/specs/2026-12-20-bubble-回测引擎-design.md` | 顶部只加勘误块；正文历史原样 |
| `docs/superpowers/specs/2026-12-20-bubble-尾盘绝技公式-design.md` | 顶部只加勘误块；正文策略条件与历史 `次日开盘成交` 段落原样（`test_formula` oracle） |
| `docs/superpowers/specs/2026-12-20-bubble-阶段1-闭环验证-design.md` | **review fix round 1 / I-2**：顶部加勘误块；说明旧 `TIMINGS`/`stop_loss_price` 盘中止损/331 项为历史，信号驱动 Stage 1 已迁移，旧 `bubble/portfolio.py` 多标的配置仍 next-open；正文历史原样 |
| `docs/superpowers/specs/2026-12-21-bubble-阶段2-模拟盘与双层状态机-design.md` | 顶部只加勘误块；正文历史原样 |
| `docs/superpowers/specs/2026-12-21-bubble-阶段3-风控与仓位管理-design.md` | 顶部只加勘误块；明确永久/家庭/风险研究不改，永久月末开盘语义仍有效；正文历史原样 |
| `docs/stages/尾盘绝技.md` | **review fix round 1 / I-2**：顶部加勘误块（第 10 行 `entry_timing=次日开盘` 为历史记录；可执行 JSON 已为 `收盘`；策略条件原文/`test_formula` oracle 不改） |

未修改：`bubble/` 任何产品代码、其它 tests、`stages/尾盘绝技*.json`、旧公式 spec/brief 正文、旧设计正文（仅顶部勘误）、`data/`、`stock data/`、`output/`、`docs/stage4-validation-report.md`/validation-artifacts（Task 8 范围）、plan、ledger、其他任务报告；未创建真实账本。**旧 `bubble/portfolio.py` 与 `tests/test_portfolio.py` 未修改**（不迁移，仍 next-open；本次运行 `tests/test_portfolio.py` 为 15 passed）。

## 2. Skill 与示例验证

### 2.1 示例实际校验（CLI）

```powershell
$py = 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe'
& $py -X utf8 -m bubble.stage4 validate stages/generated/examples/ma_cross_volume.stage.json --json
& $py -X utf8 -m bubble.stage4 validate stages/generated/examples/breakout_20.stage.json --json
```

实际输出（均为 exit 0）：

```json
{"ok": true, "stage_id": "ma_cross_volume", "errors": [], "warnings": []}
{"ok": true, "stage_id": "breakout_20", "errors": [], "warnings": []}
```

- 同时实际确认：`python -m bubble.stage4 --help` 退出 0；`stock-backtest --help` / `etf-backtest --help` 的 flags 与 runbook/Skill 一致（包括 `--data-dir` / `--index-path` / `--breadth-path` / `--etf-cache-dir`、`--overwrite`、`--strict-nonfinite`；无 `--limit-stocks`、回测无 `--json`）。
- 实际校验脚本/测试也通过 `load_stage_file` 与 `validate_stage_dict`；示例字段精确断言：
  - `ma_cross_volume`: `open_condition=["market_close > ma(market_close,20)"]`; `buy_condition=["ma(close,5) > ma(close,20)", "volume > ma(volume,5) * 1.5"]`; `stop_loss=["close < ma(close,20)"]`; close `down` / `entry_price`; take_profit `up` / `entry_price * 1.10`。
  - `breakout_20`: `open_condition=["1 == 1"]`; `buy_condition=["close > highest(shift(close,1), 20)", "volume > ma(volume,20)"]`; `stop_loss=["close < entry_price * 0.95"]`; close `down` / `entry_price`; take_profit `up` / `entry_price * 1.15`。
- 两文件均是严格 JSON（无重复键/NaN/Infinity/注释）；顶层恰为规定键；名称含“示例…非推荐”；description 含“不是投资建议”“不代表策略已验证有效或能获得收益”。`ma_cross_volume` 的描述明确说明是“5 日线在 20 日线上方”的状态，**不是严格当日上穿**；严格金叉用 `shift` 的写法在 Skill/参考中额外给出，避免示例名称误导。
- **未跑真实全市场/真实 ETF 验收**（Task 8）；未写 `output/` 实际产物；示例不作为推荐、不宣称收益/形态有效。

### 2.2 Skill 结构与可用性

- `SKILL.md` frontmatter：`name: bubble-stage-author`（与目录一致）；`description` 以 `Use when` 开头、<1024 字符、说明触发条件且不总结工作流。文件大小 19,994 字节（<20KB）；重内容拆至同目录 `references/stage-v2-reference.md`，安装说明要求复制整个目录并保留 references。
- Skill/参考覆盖：何时使用/不适用；访谈问题（open/buy/stop/close/take-profit + holding_days/阈值/方向）；`--help`、项目解释器与数据前提；`stages/generated/<stage_id>.stage.json` 路径与不覆盖规则；`validate --json` 与按 `errors[].path` 修复（含 `$`、数组下标、嵌套键、stage_id/文件名、5 轮上限与停下条件）；可选小样本 `stock-backtest --codes ... --out ...`；交付报告与局限；安装/复制；机器优先与未来 exe 预览；明确不写任意代码、不接 API/TuShare/实盘、不承诺收益、不宣称 K 线形态有效、不调用 API。
- Skill 正文 19,994 字节 + 参考 25,615 字节。测试确认：Skill 的完整示例代码块与 `ma_cross_volume.stage.json` 完全相等；参考中的两个代码块与两个示例文件完全相等。测试还锁定 frontmatter、schema 键、函数/列、NaN/原始缺失/预热/限制/安装，以及 `--out` 工作区内仅 `output/stage4/<具体子目录>`、重复键非 `$` 等关键词。
- Task 6 Fix round 1 同步：`SKILL.md` 的可选冒烟 `--out` 说明与参考 §9 更新为严格路径白名单（`docs/`/`bubble/`/`stages/`/`output/` 等一律拒绝，工作区内仅 `output/stage4/<具体子目录>`；工作区外临时目录可）；参考同时补充子集报告中性标题/范围、无 UI、不接 TuShare、旧 paper/pipeline 已迁移、Stage 4 独立/无真实旧账本、Stage 3 未改。
- **Task 7 review fix round 1 / I-1（重复键路径）**：`SKILL.md`、参考、runbook 的 `$` 根错误列表均**移除“重复键”**；三处明确说明重复键 path 是重复键所在的 JSON 路径（如 `name`、`take_profit.price`），`message` 含“重复键”，**不是 `$`**；参考另注明重复键检测先于字段校验、后者覆盖前者仍报重复。测试新增 `test_duplicate_key_error_path_is_not_documented_as_root`，防止把重复键误列回根错误。
- 参考 `stage-v2-reference.md` 额外提供：完整 Schema 边界、全部列权限、12 个函数/窗口/lookback、price 表达式限制、原始缺失 vs 算术 nonfinite vs 阻断、执行顺序/资金不足/k 线排序/成本/涨跌停近似、想法→公式片段、错误路径、反模式。

## 3. 文档/勘误要点

### 3.1 规则勘误（`docs/rule-corrections.md`）

- 记录旧“信号依赖收盘价 → 次日开盘”的来源（上一轮实现误记；工作日志称用户修正但无可核对原文；用户否认），并明确它不是用户口径、不进入新主链路。
- 现行成交：T 日收盘评估；买入 T 日收盘价；止损 T 日收盘价；`close_condition`/`take_profit` 用 T 日 high/low/open 区间；up `max(open,price)` / down `min(open,price)`；`take_profit` 只能 up；T+1；同日顺序 close → take_profit → stop_loss → new buys；停牌/涨跌停阻断不顺延不穿透；成本 `DEFAULT_PARAMS`；Stage 4 无 timing 字段。
- 旧 Stage 1 迁移：timing 仅 `收盘`；`signal_depends_on_close` 仍显式 bool 但 `收盘+True` 合法；`stop_loss` 收盘卖；`take_profit_price` 仍日内；`stop_loss_price` 弃用；无 pending/次日开盘；pipeline/report/main/旧 stage timing 元信息已改；旧 `尾盘绝技` 策略原文保留。
- 旧 Stage 2 `paper`：同日 T 日收盘成交；首日可成交；`pending_order` 新运行恒 null，非空旧状态在加载/运行/`status`/`promote` 显式拒绝；`orders.csv` **6 列**（不是 8 列）、`order_date=exec_date=T`、`filled`/`expired`；`stop_loss_price` 不再成交；`take_profit_price` 仍盘中止盈；风控 clear/reduce 同日收盘；每日至多一笔、owner 卖出后同日不回买；事件顺序/CSV/晋级按 Task B 报告。
- 阶段 3 不迁移：永久组合/家庭/`risk_study`/`risk.py` 规则、数字、测试不改；永久月末/贡献日开盘执行仍有效；风控 overlay 仍未验证/默认关闭/不建议默认启用。
- 旧人读公式标准/旧 7 字段 stage 历史化；Stage 4 使用机器优先 v2；旧 spec 与 `docs/stages/尾盘绝技.md` 历史正文保留供 `test_formula` 逐字 oracle。
- 文末列出“仍然有效的开盘语义”（Stage 3 永久/家庭），避免误伤；并明确信号驱动现行规则没有次日开盘。
- **阈值细节**：Stage 4 的日期/板块/逐行名称感知阈值与旧 Stage 1/2 既有板块阈值分别说明（本次旧路径只迁移成交时点，不改旧涨跌停实现），避免把 Stage 4 新阈值误写成旧路径已采用。
- **§8 范围提醒（I-2 同步）**：无 UI、无定时/实盘/exe；本轮不接 TuShare/其它行情 API/实时；旧 paper/pipeline 已迁移/legacy 保留；Stage 4 独立、无真实旧账本；阶段 3 permanent/household/risk_study 未改。
- **I-3 portfolio 范围（review fix round 1）**：明确 `bubble/portfolio.py` 的 `run_portfolio_backtest` 是旧 Stage 1 多标的资产配置（首日开盘建仓、期间末收盘出信号、下一交易日开盘再平衡），**不迁移**、`tests/test_portfolio.py` 未改；新增 §3.4 专节，并在 §1 结论、§3 范围、§5 勘误索引、§7 仍有效的开盘语义、§8 范围提醒中同步。旧 Stage 1 设计 spec 的勘误块亦注明 portfolio 仍 next-open。修正“旧 Stage 1/2 已迁移”的过宽表述为“旧 Stage 1 单标的信号链路 + Stage 2 `paper`”，避免误导。

### 3.2 运行手册（`docs/stage4-runbook.md`）

- 前置：项目解释器路径、5368 个股票文件 / 12,188,913 数据行 / 2010-01-04~2025-03-31、breadth 3700 行、index 已扩至 2010–2025 3700 行、4 只 ETF 各 2733 行（2014–2025）；只读数据、无真实账本、无 API/实时/UI/exe；Stage 4 独立、无真实旧账本。
- 三个子命令实际 flags/默认值/退出码/输出路径严格白名单/原子写；`validate` 的 JSON 错误路径；`stock-backtest` 无回测 `--json`、无 `--limit-stocks`；`etf-backtest` 独立于 stage。
- **I-1 路径（Task 6 Fix round 1）**：工作区内只允许 `output/stage4/<具体子目录>`（无论是否 `--overwrite`、无论是否已存在，且在加载/计算前校验）；`output/`、`output/stage4/` 根、`output/<其它>`、`bubble/`/`tests/`/`docs/`/`stages/`/`config/`/`skills/`/`.workbuddy/` 及其任意嵌套目录、`stock data/`、`data/`、工作区根、cwd/其上级（overwrite）一律拒绝；工作区外临时目录可。Task 8 必须先输出到 `output/stage4/<子目录>` 或工作区外临时目录，再复制到 `docs/superpowers/plans/phase4-briefs/validation-artifacts/`；不能直接 `--out docs/...`。runbook §2.4/§6.1/§8 已写明。
- **I-2 范围/旧路径局限**：runbook §3.6/§6.2/文末声明/ETF 局限与报告说明同步：无 UI、无定时/实盘/exe；本轮不接 TuShare/其它行情 API/实时；旧 paper/pipeline 已迁移收盘成交（legacy 保留，见 `docs/rule-corrections.md`）；Stage 4 独立、无真实旧账本；阶段 3 permanent/household/risk_study 未改。
- **M-1 / M-2**：runbook §2.3 写明 CLI 同传 `--start/--end`、writer 校验与 results 的 `summary.requested_start/requested_end` 一致，否则报错；§2.2/§3.1/§3.6 写明 `--codes` 子集时 `report.md` 标题为中性 `# Stage 4 选股回测报告`、§1 `范围` 行/CLI `范围：` 明示“非全市场、仅代表该子集”，`summary.json` 无 subset 字段，用 `data_summary.stocks_in_universe` 核对。
- **Minor 同步（review fix round 1）**：runbook §1.2 广度交叉校验改为**仅引用 `up_count`/`limit_down_count` 时**要求并校验（`require_breadth=true`）；未引用时不读/不要求；§8 错误 `--data-path` 改为实际 `--data-dir`/`--index-path`/`--breadth-path`/`--etf-cache-dir`（或延后 `--start/--end`）；§3.5 明确 `final_equity` 在 `results[].summary`、**信封顶层没有 `final_equity`**；`stage3-runbook.md` §1.4 将“盘中止盈止损”改为 owner exit（收盘条件）+ `take_profit_price` 盘中止盈，旧 `stop_loss_price` 不成交；`breakout_20` 在参考 §1 与 runbook §4.2 加注：向下 `close_condition = entry_price` 先于 `stop_loss`，故 `close < entry * 0.95` 实际不可达（死条件；阻断也不穿透），示例保留仅为演示给定字段、非推荐；不改变示例字段/可执行性。
- **README（review minor）**：新增根 `README.md`（5,900 字节 / 66 行）：概览、Stage 1–3 已完成、Stage 4 主链路与 Task 8 待验证边界、Skill/示例/runbook/勘误/验证入口、最短命令、数据与本地边界、无 UI/不接 TuShare/无真实账本、旧 portfolio 不迁移/Stage 3 未改、已知限制与文档索引；明确未宣称真实全市场验证通过。
- 输出：股票 7 文件与全部列；summary 顶层 14 键、metrics 13 键、trade_stats、yearly、counts 11 键；`data_summary`/warnings；`nonfinite_by_rule`/examples；ETF 输出 5 类文件名与 `summary.json` 信封、逐只 summary、net_after_sell、31 列 `etf_comparison.csv`；**股票无顶层 final_equity / nonfinite_events**，用 `metrics.final_equity` / `counts.nonfinite_events`；ETF `final_equity`（持有期未扣卖费）vs `final_equity_after_sell`/`net_after_sell["final_equity"]`（扣卖费假设）明确区分；`trades_<code>.csv` 仅买入、`daily_<code>.csv` 持有期口径。
- **R7**：rank 为综合分排名（全部候选先排序后剔除买不起，不重排），`selected` 不能由 `rank<=k` 推断，可能 rank>k；`selected` 含 blocked_buy。
- **R8**：counts 使用分项 `blocked_closes/take_profits/stops/buys` 与 `nonfinite_events`，无聚合 `blocked` 键；`candidates_total = selected + skipped_unaffordable + skipped_not_selected`；`buys=selected-blocked_buys`。
- **R9**（§5 专门节）：原始缺失硬失败 / 停牌不评估 / 有效算术 nonfinite 不触发+计数（target 非有限=未触发不消费路径；stop OR 任一有限真；entry/exit 计数范围；strict 硬失败）/ 已触发被跌停/停牌/非法价阻断不穿透+分项计数+次日重评。`--strict-nonfinite` 只对有效算术事件硬失败。
- 外部预热：使用 `--start` 前指数/广度历史；外部文件无 start 前历史时延迟 ready（不当 0）；外部覆盖不足硬失败；`market_close`/广度/amount 按引用才需要；`--start/--end` 含端点。
- 已知限制：qfq 近似、样本内、K 线分仅排序/未验证、ST/退市/板块近似、breadth 旧固定阈值、无盘口/冲击、不强制期末平仓、价格目标限制、ETF 简化与统一保守成本、无 API/TuShare/UI/exe、不构成投资建议/收益承诺。
- **Task 8 状态**：明确真实全市场/ETF 真实对比/qfq≥20/运行时间/最终全量测试待 Task 8，写入 `docs/stage4-validation-report.md`；本手册不预填数字；早期 29/200 只/5 只冒烟只作早期验证，不是全市场验收。
- “用 AI/Skill 生成新 stage”步骤 + 提示词 + 示例 + 禁止项；旧路径迁移速查与常见排查。
- 按 Lead 确认的实际 CLI contract 编写，未使用旧 brief 的 `etf_summary.json` / `etf_<code>_daily.csv` 旧名；未写未实测结果。

### 3.3 旧文档顶部勘误与保留

- **5 份旧设计**（含本次新增 `2026-12-20-bubble-阶段1-闭环验证-design.md`）+ `docs/stages/尾盘绝技.md` + `stage-formula-standard.md` + `stage2-runbook.md` + `stage3-runbook.md` 顶部均含“勘误块”，指向 `docs/rule-corrections.md`；测试检查前 25 行（共 9 个路径参数化）。
- 历史正文不改写：`docs/superpowers/specs/2026-12-20-bubble-尾盘绝技公式-design.md` 的“标准 stage 公式”章节/历史 `次日开盘成交` 段落保留；`docs/superpowers/specs/2026-12-20-bubble-阶段1-闭环验证-design.md` 的旧 `TIMINGS`/`stop_loss_price`/331 项/portfolio next-open 正文保留；`docs/stage-formula-standard.md` 的旧章节/映射/白名单措辞保留；`docs/stages/尾盘绝技.md` 策略条件原文保留（仅顶部加勘误块，第 10 行历史 `entry_timing=次日开盘` 不删）。
- `docs/stage2-runbook.md` 关键操作段已同步 close/pending/6 列/首日成交/`stop_loss_price`/状态示例；`docs/stage3-runbook.md` 仅更新 paper/旧 next-open 相关段，永久/家庭/风控规则和数字未改。
- `test_formula.py` 与 `test_stage.py` 最终通过，证明旧文档 oracle / timing 测试未被破坏。

## 4. 测试与验证证据

### 4.1 要求的定向测试（最终一次，全部新鲜）

```powershell
& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error `
  tests/test_stage4_examples.py tests/test_formula.py tests/test_stage.py
```

结果：**`287 passed in 2.91s`**（exit 0；`-W error`，无警告）。

其中 `tests/test_stage4_examples.py` 单独：**`28 passed in 2.76s`**（在 review fix round 1 后复跑；与上述合跑仍通过）。

### 4.2 测试覆盖摘要（`tests/test_stage4_examples.py`，28 项）

- 示例目录恰含两个文件；两文件严格 JSON（重复键/NaN 拒绝）、顶层恰规定键、无 timing 等禁用键、name/description 非推荐声明、五个条件非空、价格方向/price 仅允许字段。
- API：`validate_stage_dict`（含传 path 不改错误）、`load_stage_file` 返回 `StageSpec`；精确断言两示例的五条件与 price 源表达式。
- CLI 子进程：`validate --json` exit 0、stdout 恰一行成功 JSON、stderr 空、无 traceback、以 tmp cwd 运行时目录保持为空（不写产物）。
- Skill：frontmatter/`name`/`description`/安装复制/完整目录（references）/命令关键词/必要安全声明；Schema/DSL 列与函数/NaN/预热/限制/错误路径；Skill 代码块与示例文件完全一致、参考代码块与两个示例一致；`--out` 严格白名单与 `references/stage-v2-reference.md`。
- 文档：`rule-corrections.md` 的误记/21:25/6 列/旧 pending/不迁移/timing/Stage 1 设计勘误/portfolio 不迁移等；`stage4-runbook.md` 的实际命令与 flags、全部输出文件/关键 summary/counts/nonfinite/R7/R8/R9、I-1 路径、广度条件化、final_equity 信封表述、Task 8 指针、portfolio/breakout 提示；9 个旧文档路径参数化顶部勘误（5 设计 + `尾盘绝技.md` + formula standard + stage2/3 runbook）；旧 spec oracle 与 Stage 1 旧正文保留；`stage2`/`stage3` runbook 关键旧 next-open 指令清除且 stage3 永久/家庭/风控-off 口径保留。
- 新增 review 守卫：`test_duplicate_key_error_path_is_not_documented_as_root`（三份文档不得把重复键列作 `$`，且必须写重复键所在键路径/“不是 `$`”）；`test_runbook_stale_commands_conditional_breadth_and_final_equity_wording`（无 `--data-path`、广度条件化、信封顶层无 `final_equity`）；`test_portfolio_nonmigration_scope_is_documented`；`test_breakout_stop_loss_priority_note_is_present`；`test_root_readme_overview_and_stage4_links`。
- 不联网、不读真实行情、不写 `output/`/真实账本；CLI 子进程 `PYTHONPATH=项目根`，只用 tmp cwd。

### 4.3 其它核查

- `validate` CLI 对两个示例实际 exit 0（见 §2.1）；`--help` 主命令 exit 0；子命令 flags 与实现一致。
- 重复键实际验证（review I-1）：临时 `dupcheck` 文件重复 `name` → `validate --json` exit 2，`errors[0].path == "name"`、message 含“重复键”；不是 `$`；临时文件已删除。文档三处修正与实现/任务 2 报告一致。
- 当前数据事实用只读命令核对：5368 个股票 CSV / 12,188,913 行；breadth 3700 行；index 3700 行；ETF 各 2733 行（见 runbook §1.2）。未改数据。
- 旧 `tests/test_portfolio.py` 本次复跑：**15 passed in 0.58s**（证明旧 Stage 1 多标的资产配置的 next-open 测试仍按原样通过；未修改该模块/测试）。
- 未运行全量 `pytest`、未跑真实全市场/ETF 验收；按分工由 controller/Task 8 执行并写入验证报告。Task 6 Fix round 1 已完成（`task-6-report.md`：CLI/report **53 passed**、Stage 4 合并 **1115 passed**；I-1/I-2/M-1/M-2/M-3 已修复）；本 Task 7 按其更新后的 contract 同步了 docs/Skill/reference（未改 CLI/report 代码）。

## 5. 决策 / 偏差

1. **Skill 拆分**：`SKILL.md` 保持 19,994 字节（<20KB）；完整参考放同 Skill 目录 `references/stage-v2-reference.md`；安装说明要求复制整个目录。测试同时校验两份内容与示例一致，并含 Task 6 Fix round 1 的 `--out` 路径/范围/限制守卫词与 Task 7 review 的重复键非 `$` 守卫。
2. **示例语义诚实性**：任务要求 `ma_cross_volume` 买条件为 `ma(close,5) > ma(close,20)`；这是“5 日线在 20 日线上方”的状态，不是严格上穿。保留指定 `stage_id`/表达式，name 仍为“均线金叉放量（仅示例，非推荐）”，description 明确“状态式，不要求当日刚上穿”；Skill/参考额外给严格金叉 `shift` 组合。没有擅改任务规定的阈值/字段。
3. **示例仅示例**：name/description 均标注示例/非推荐/不是投资建议/不保证有效或收益；测试锁定这些声明。
4. **规则边界**：只把旧 Stage 1 单标的信号链路（stage/formula/signal/engine/pipeline/尾盘绝技）、旧 Stage 2 `paper` 与 Stage 4 改成收盘；**旧 Stage 1 `bubble/portfolio.py` 多标的资产配置不迁移**（仍首日开盘/次一交易日开盘再平衡，`tests/test_portfolio.py` 未改），阶段 3 永久/家庭/风控研究不动、验证数字未重算；旧 Stage 1/2 涨跌停阈值实现未改（与 Stage 4 新日期感知阈值分别写明）。
5. **历史保留**：旧公式 spec 的 `次日开盘成交` 段落、`docs/stages/尾盘绝技.md` 策略原文、旧公式标准正文、旧设计正文不重写；只加顶部勘误/归档块与 runbook 操作更新；`test_formula` 通过。
6. **未用旧 ETF 输出名**：按 Lead/Task 6 实际实现写 `summary.json`、`etf_comparison.csv`、`daily_<code>.csv`、`trades_<code>.csv`、`report.md`，未提 `etf_summary.json`/`etf_<code>_daily.csv` 作为当前产物；Task 6 Fix round 1 的命名/flags/summary schema 不变，仅 `report.md` 子集范围与局限文本增强。
7. **文档不预填数字**：runbook/Skill 指向 `docs/stage4-validation-report.md`（Task 8）；未声称全市场已跑、未编造耗时/收益/qfq 结果；仅引用已核对的本地数据文件计数与 Task 6/Lead 确认的契约。
8. **无真实账本**：未创建/写 `data/paper`、`data/portfolio`，未跑 `paper`；旧 pending 非空拒绝说明来自 Task B 报告与当前 `bubble/paper.py` 读取/测试证据。

## 6. 遗留 / 文档不一致与移交

1. **真实全市场验收未做（Task 8）**：两个示例只通过静态校验；全市场 5368 只、ETF 4 只真实对比、qfq≥20 样本、运行时间/内存、最终全量测试都待 Task 8。`docs/stage4-runbook.md` 已预留“验证状态”并指向 `docs/stage4-validation-report.md`；Task 8 应更新该状态、真实数字与（如需）任何 runtime 说明。**Task 8 产物路径（I-1）**：真实运行必须输出到 `output/stage4/<具体子目录>`（或工作区外临时目录），再把 JSON/CSV/Markdown/console 复制到 `docs/superpowers/plans/phase4-briefs/validation-artifacts/`；**不可直接 `--out docs/...`**（`docs/` 为受保护源码树，必拒），`output/stage4` 根也不可用；`--codes` 子集结果不得称全市场。
2. **Stage 3 runbook 数据快照残留（review 可选项，保留并注明）**：§2.2 数据表与开头“当前状态提醒”仍写 `sh000001` 2733 行/2014–2025（阶段 3 当时快照）；Stage 4 已扩到 3700 行/2010–2025。按“stage3 只改 paper/next-open + 勘误”的范围，**仅在顶部勘误块**注明当前数据快照，未改 §2.2 表/旧状态正文，也未改永久/家庭/风控规则、数字或重新计算。若后续要彻底统一，可单独更新 §2.2 数据行（不影响 Stage 3 规则/验证）。
3. **历史正文仍含旧词**：旧设计正文、旧公式 spec（`次日开盘成交` 历史段落）、旧公式 standard 正文、`docs/stages/尾盘绝技.md`、部分历史 `output/*/report.md` 及 `docs/stage2-runbook.md`/`stage3-runbook.md` 的顶部勘误/quoted 旧描述仍会出现“次日开盘”“旧 pending”等字样；它们是历史/被否定/被勘误内容，不代表当前规则。`test_formula` 逐字 oracle 需要旧 spec 原文；不能为“清理字样”重写。
4. **Task 6 Fix round 1 已同步（已关闭）**：`task-6-report.md` 记录 53 项 CLI/report + 合并 1115 项全绿；本 Task 7 已同步 I-1 严格输出路径白名单（runbook §2.4/§6.1/§8、Skill、参考）、I-2 无 UI/不接 TuShare/旧 paper,pipeline 已迁移/Stage 4 独立无旧账本/Stage 3 未改（runbook §3.6/§6.2/文末、rule-corrections §8、参考/报告）、M-1 ETF 请求区间交叉校验、M-2 子集中性标题/范围/summary 无 subset 字段。Lead 已确认 filenames/flags/summary schema 不变；Task 6 报告仍列出的 ETF 别名/metadata 两个待确认项不阻塞本 Task 的约定（按已确认实际命名与 schema 写）。
5. **`docs/stage4-runbook.md` 是 Task 7 初版**：Task 8 brief 明确要求其更新真实验证状态；验证报告目前尚未创建。示例结果/耗时/最终测试数未写入；本 Task 未虚填。
6. **未运行全量测试**：仅运行要求的 287 项定向 + 示例实际 CLI 校验 + 旧 `tests/test_portfolio.py`（15 passed）；其它 Stage 4/旧测试由 controller/Task 8 统一全量验证。未发现本 Task 引入回归（`test_formula`、`test_stage` 均通过；`test_formula` 还锁定旧文档 oracle）。
7. **工作区非 git**：未提交；交付以文件与报告为准。
8. **Task 7 独立 review fix round 1 已处理（本次）**：I-1 重复键路径三处修正 + 文档 guard；I-2 补 `2026-12-20-bubble-阶段1-闭环验证-design.md` 与 `docs/stages/尾盘绝技.md` 顶部勘误、rule-corrections §5 与测试参数新增；I-3 明确 `bubble/portfolio.py`/`tests/test_portfolio.py` 不迁移并在 rule-corrections §3.4/§7/§8、runbook §3.6/§6.2/§7/声明、Stage 1 设计勘误、README、报告同步；minors（广度条件化、`--data-path` 清除、stage3 §1.4 措辞、ETF final_equity 信封表述、breakout 止损不可达提示、README）全部落实。未触碰 `docs/stage4-validation-report.md`/validation-artifacts/产品代码/数据（Task 8 并行安全）。

## 7. 复现命令

```powershell
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$py = 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe'

# 示例静态校验
& $py -X utf8 -m bubble.stage4 validate stages/generated/examples/ma_cross_volume.stage.json --json
& $py -X utf8 -m bubble.stage4 validate stages/generated/examples/breakout_20.stage.json --json
& $py -X utf8 -m bubble.stage4 --help

# Task 7 定向测试（最终：287 passed in 2.91s；示例子集 28 passed in 2.76s）
& $py -m pytest -q -W error tests/test_stage4_examples.py tests/test_formula.py tests/test_stage.py

# 旧 Stage 1 portfolio 未迁移验证（15 passed in 0.58s）
& $py -m pytest -q -W error tests/test_portfolio.py
```

未运行的真实全市场/ETF 命令、数据前提与限制见 `docs/stage4-runbook.md`；由 Task 8 执行并写入 `docs/stage4-validation-report.md`。真实运行 `--out` 应先指向 `output/stage4/<具体子目录>`（或工作区外临时目录），再把证据复制到 `docs/.../validation-artifacts/`。
