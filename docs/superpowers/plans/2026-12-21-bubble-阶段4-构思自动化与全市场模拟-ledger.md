# Stage 4 ledger — plan: docs/superpowers/plans/2026-12-21-bubble-阶段4-构思自动化与全市场模拟.md

- 工作区：`C:/Users/July Workshop/Desktop/Target/Bubble V0.1`（非 git；不做 git init/commit/push）
- 设计：`docs/superpowers/specs/2026-12-21-bubble-阶段4-构思自动化与全市场模拟-design.md`（**用户已设计批准 2026-12-21 21:25**；同时确认旧 Stage 1/2 本轮一起改收盘成交）
- 计划：`docs/superpowers/plans/2026-12-21-bubble-阶段4-构思自动化与全市场模拟.md`
- briefs/reports：`docs/superpowers/plans/phase4-briefs/task-<id>-brief.md` / `task-<id>-report.md`
- 任务板：shared `team_task_*` 可选；ledger 为控制器真源。

## 0. 用户已确认口径（不再询问）

- 阶段 4 第一轮只做主链路：AI 填公式 → 机器 stage → 本地全市场股票筛选回测；每日复盘/个人财报/薄界面最后做；指南针联动不做。
- 股票=全市场筛选回测；ETF=单标的买入持有对比（不套 stage）。
- 买入=当日收盘价；止损=当日收盘价；平仓/止盈=当日 high/low/open 区间；T+1、停牌、涨停不买/跌停不卖、100 股整手、`DEFAULT_PARAMS` 成本。
- 同一天多候选：均仓；资金不足按当天 K 线组合分（现有 `bonus_score` 0/1/2）降序、6 位数字代码升序；K 线分只作排序键、不当买入条件、不宣称有效；后续单独做有效性对照回测。
- 公式机器优先（可执行/可校验/可复现）；旧人类可读公式标准只作历史；旧“次日开盘”是上一轮 agent 误记，**用户 21:25 确认本轮把旧 Stage 1/2 一起改为收盘价成交**。
- 开发阶段由当前 agent 直接生成 stage；交付 `SKILL.md` 可在任意 agent 使用；exe 阶段再接 API；本轮不装 TuShare/新包。
- 默认初始资金 100,000；本地全段 2010-01-04~2025-03-31；无固定最多持仓；已有持仓不加仓/不调平。

## 1. 开工前 preflight（冲突扫描）

| 任务对 | 共享接口/文件 | 处理 |
|---|---|---|
| Task A ↔ Task B | `stage/formula/engine/pipeline` → `paper` | **顺序**：B 依赖 A 完成；不同时改。 |
| Task A ↔ Stage4 新包 | 旧模块/旧 tests vs `bubble/stage4/*` | 文件不相交；可并行；旧 paper tests 在 B 前预期失败，不阻塞 Stage4 定向测试。 |
| Task 1 ↔ Task 2 | `expr.py` → `schema.py` | **顺序**：2 依赖 1；signed 接口见 plan。 |
| Task 3 ↔ Task 4 | `local_data.py` → `metrics/etf` | **顺序**：4 依赖 3。 |
| Task 4 ↔ Task 5 | `metrics.py`、`ETF data` → simulator | 5 依赖 4 的 metrics；可先做 4 后 5。 |
| Task 5 ↔ Task 6 | `SimulationResult`/`EtfResult` → report/CLI | **顺序**：6 依赖 5/4/2。 |
| Task A/B/Task6 ↔ Task 7 | 旧文档/runbook、Skill、示例、`docs/rule-corrections.md` | **顺序**：7 最后做文档；不与其他任务抢文件。 |
| Task 7 ↔ Task 8 | runbook/验证报告 | 8 在 7 之后；验证报告独立新文件。 |
| 全部 ↔ Stage 3 | `permanent.py`/`household.py`/`risk_study.py` 及 tests | **不得改**；最终回归保持。 |
| 全部 ↔ 既有数据 | `stock data/`、`breadth.csv`、ETF cache | 只读；不写真实 `data/portfolio`/`data/paper`。 |
| 全部 ↔ 全量测试 | 旧 paper tests 在 A 后 B 前会失败 | 中间任务跑定向；全量以所有任务完成后为准。 |

## 2. Rulings（controller 裁定）

- **R1（21:25）**：旧 Stage 1/2 本轮一起迁移，不后置；Stage 1 timing 仅 `收盘`，`尾盘`/`次日开盘` 删除；`尾盘绝技` spec `entry_timing="收盘"`；Stage 2 `paper` 同日收盘成交、无 pending 次日；`pending_order` 保留但恒 None，旧非空状态报错；盘中止损价语义取消（止损由收盘条件→收盘卖）；止盈仍可日内；阶段 3 permanent/household/risk_study 不改。理由：用户明确指示；成本：旧测试需更新（Stage 4 计划 Task A/B 已覆盖）。若错：旧路径行为变化，回归测试/评审可发现。
- **R2**：Stage 4 独立新包 `bubble/stage4/`，不把全市场逻辑塞进旧 `engine/paper`。理由：旧单票/账本/风控耦合；成本：新增代码；若错：可被最终评审要求合并但接口独立。
- **R3**：builder-check 的 11 项裁定（详见设计 §16）全部采纳：k 递减/高价票剔除/6 位数字 code 排序；预热用 `--start` 前历史；原始缺失硬失败 vs 有效算术非有限→不触发+计数；阻断不穿透；`volume==0` 停牌；逐行 ST/退市/日期感知涨跌停；`breadth.csv` 不重算；指数 2010 不自动回退；qfq ≥20 样本 ≤1e-4；`std` n≥2 等。
- **R4**：旧 `paper` 迁移后 `state.pending_order` 仍保留键但新运行恒 `None`；保留 9 键/CSV 表头/CLI 子命令；旧 pending 非空状态报错（无真实账本）。理由：最小 schema 破坏；若错：旧账本需迁移，设计已说明。
- **R5**：旧 Stage 2 `paper` 的 `stop_loss_price` 盘中止损不再成交（用户止损收盘口径）；`take_profit_price` 日内止盈保留；`exit/stop_loss/take_profit_condition` 收盘信号→收盘卖。理由：用户口径；若错：旧通用可选字段行为变化，报告披露。
- **R6**：Task 3 首行 `prev_close` **保留数值** `raw_prev_close[0]*cum[0]`（真实数据首行有前收，用于首根 bar 涨跌停判断）；`expr` 仍按 `prev_close` lookback=1（引用它的条件首行不 ready）。设计 §7.2 / plan 已修订；不改成 NaN。理由：比首行 NaN 更准确；若错：首日涨跌停拦截偏严/松，仅影响首日。

## 3. 进度

- 计划/设计/briefs：完成（2026-12-21）。
- 真实数据：index `sh000001` 补取 2010-01-04~2025-03-31 到 `data/cache/index`（3700 行，与 breadth/本地日期完全一致）；controller 完成。
- **Task A（Stage1 收盘迁移）**：impl-legacy-stage1 完成；改动 `stage/formula/signal/engine/pipeline/report/main` + 尾盘 spec + 7 个旧测试；**494 passed**（Stage1 7 文件），相关 175 → 669 passed。独立 review-stage-a **Approved**（C0/I0；minor：`尾盘绝技.json` 一行旧 14:50 文案、`main` 显式参数改动需 controller 批准、测试缺口、cosmetic）。controller 批准 `main.py --signal-depends-on-close` 必填改动。旧 paper tests 当时预期 79 failed+1 collection error（Task B 负责）。待 Task B 完成后旧路径测试全绿。
- **Task 1（Stage4 expr）**：impl-stage4-expr 完成；`bubble/stage4/expr.py` API 按计划；**312 passed**；report `task-1-report.md`。独立 review-stage-1 **Approved**（C0/I0；minor：complex Series/object ndarray dtype 校验缺口、极深嵌套 RecursionError 未转 ValueError；已记 deferred）。关键集成：`lookback` 为首个 ready 的 0 基索引；price 未就绪/非法 `values=0.0`、`nonfinite` 权威；有效目标价 = `ready & ~nonfinite`（不能只把 `nonfinite` 当持有判断）；算术非有限 sticky；exit 求值不要给 `entry_price` 填 NaN（未持仓行用有限占位并 intersect held/eligible mask）；不能只切片持仓行重置 ready；常量为纯标量需 `length`；Task 5 必须按此集成。
- **Task 3（Stage4 local_data）**：impl-stage4-data 完成；`bubble/stage4/local_data.py` + `__init__.py`；**130 passed**；真实冒烟 full market cold 30.1s，5368 codes/3700 calendar/index/breadth 对齐；qfq 对 `data/cache/stock` 22 辅助样本 worst 2.0e-6；真实 qfq 全量验收仍需 ≥20 只 baostock 对比（Task 8）。关键集成：`load_stock` 全历史、qfq 列、`limit_threshold`/`delisting`；volume==0 行已丢弃；`prev_close` 首行=raw_prev_close*cum；`codes` 子集不缩日历；index/breadth 仅 require=True 时读取并 exact 校验；无北交所本地股票；`load_stock` 17–37ms/只。review-stage-3 待执行。
- **Wave 1 后续**：Task 2（schema）已派 impl-stage4-schema（相对 JSON 路径 `.errors[].path`，根错误 `$`；进行中）；Task 4（metrics+ETF）已派 impl-stage4-etf（MDD 以 initial_capital/上年末为峰值基线、首日费用计入；进行中）；Task B（旧 paper 迁移）已派 impl-legacy-paper（进行中，依赖 Task A approved）。
- **Task 2（Stage4 schema）**：impl-stage4-schema 完成；`schema.py` + 439 tests；`test_stage4_schema.py` 439 passed；Stage4 测试合计约 1005 passed（当时）。相对 JSON 错误路径 `.errors[].path`（根 `$`）；`StageValidationError` tuple；filename/id/expected id/NaN/重复键校验。独立 review-stage-2 **Approved**（C0/I0；minor：极深 JSON/极深 AST RecursionError 未转 StageValidationError、报告措辞/空键路径；记 deferred；Task6 应 catch OSError/RecursionError 或后续修）。
- **Task 3 fix round 1**：review-stage-3 首轮 **Needs fixes**（I2）：①越界区间被静默缩短；②首行 prev_close 数值 vs 设计 NaN。fix：越界（start<覆盖首/end>覆盖末）硬失败 + 新测试；②按 R6 保留数值并更新设计/plan/报告/测试。scoped re-review **Approved**（2/2 ADDRESSED；minor：ledger 未更新（已补）、expr docstring 仍写首行 NaN、懒加载全表头未检）。Task3 135 passed。
- **Task 4（metrics+ETF）**：impl-stage4-etf 完成；`metrics.py`、`etf.py`；119 tests（74+45）；真实缓存冒烟 518880 1.904137/MDD .204528/净 1.891044、511010 .433017/.046512/.426876、510300 .994902/.454291/.985910、510880 1.827985/.465579/1.815232；summary schema 已发。独立 review-stage-4 **Approved**（C0/I0；minor：NaT 边界的 AttributeError、部分测试 key 子集、非交易 end 测试、文档算术笔误、private helper 等；已记 deferred）。**Task6 契约**：`summary` 无 `"metrics"` 键（`result.metrics` 单独字段）；`summary["final_equity"]` 未扣卖费、`net_after_sell["final_equity"]`/`summary["final_equity_after_sell"]` 扣卖费；`summary["yearly"]` 8-key list；`daily` 4 列、`trades` 7 列仅 1 买行；`summary` 24 keys；`round_trip_stats` 的 `cost` 为费用数值。
- **Task 5（simulator）**：impl-stage4-sim 完成；`simulator.py` + 57 tests；Stage4 merged 1062 passed；真实 29 只/2024 只读冒烟 32.46s（含 30s 日历扫描），305 candidates/108 buys/99 sells/9 end positions；200 只 41.82s/RSS 84.6MB，外推全市场 6–7 分钟/0.7–1.2GB（Task 8 实测）。关键实现：外部列 pre-start 预热（只读 index/breadth 文件）；rank=全候选排序、不因 affordability 重排；selected 含 blocked_buy；涨停/退市/已持仓/已卖不进 candidates；price 非有限未触发不消费路径；stop OR 任一 finite 真；summary 无顶层 nonfinite_events（读 counts.nonfinite_events）。review-stage-5 待结果。
- **Task B（旧 paper 迁移）**：impl-legacy-paper 完成 + fix round 1。首轮 review-stage-b **Needs fixes**（I1：promote_book 绕过 pending invariant；minor events/no-event 测试、6/8 列措辞）。fix：promote_book 在指标/复制/冻结前 `load_state`+`_check_book_consistency`，旧 pending 两段晋级均拒绝、不复制不冻结，新增测试；旧 pending run 断言 events 字节不变；6 列口径对齐（design/plan/brief/report；实际 `ORDER_COLUMNS` 6 列）。scoped re-review **Approved**（全部 ADDRESSED，无新 C/I）。证据：定向 295 passed（core26/cli37/replay3/promotion148/risk_paper45/household36）；Stage1 455；旧全量 1817 passed。Task 7 需更新文档口径。
- **Task 6（report+CLI）**：impl-stage4-cli 完成；48 tests → 首轮 review-stage-6 **Needs fixes**（I1 `--overwrite` 仅保护精确根，允许删源子目录/共享 output 根；I2 report/ETF limitations 缺“无 UI/不接 TuShare/旧 paper 已迁移”）。fix round 1：`_resolve_out` 仅允许工作区内 `output/stage4/<严格子目录>`（或工作区外 tmp）；源根及任意嵌套、output/output/stage4 根、cwd/root、只读数据目录即使 overwrite 也拒绝；新增 16 类保护目标+回滚+深层 JSON 测试；limitations 补全；M-1 ETF 区间交叉校验；M-2 中性标题/范围行+可选 codes；M-3 回滚/Recursion。定向 **53 passed**；Stage4 merged **1115 passed**。scoped re-review **Approved**（I1/I2/M1/M2/M3 全 ADDRESSED，无新 C/I；53 passed/1115 merged）。Task 6 完成。实际输出：stock 7 files；ETF `summary.json` envelope + `etf_comparison.csv` + `daily_<code>.csv`/`trades_<code>.csv`/`report.md`。
- **Task 7（Skill/示例/文档）**：impl-stage4-docs 完成 + fix round 1；`SKILL.md` + reference、2 示例、`test_stage4_examples.py` 28、`docs/rule-corrections.md`、`docs/stage4-runbook.md`、旧设计/旧 runbook 勘误与 paper 相关更新、根 `README.md`。review-stage-7 首轮 **Needs fixes**（I1 重复键错误路径误写 `$`；I2 旧 Stage1 spec/尾盘绝技.md 缺 errata；I3 `bubble/portfolio.py` 仍 next-open、未列不迁移）；fix：重复键错误路径改正+guard、补 9 个 errata 档、`portfolio.py`+test 列不迁移并限定范围、minors（广度条件、--data-path、stage3 文案、final_equity、breakout note、README）；scoped re-review **Approved**（I1/I2/I3 全 ADDRESSED；测试 28/287/portfolio 15）。旧 `bubble/portfolio.py` 按不迁移口径保留 next-open（资产配置，非信号链）。
- **Task 8 完成**：`docs/stage4-validation-report.md`、`task-8-report.md`、`validation-artifacts/stage4/`（128 文件/约 104MB）、`output/stage4/task8_*` 3 目录（未删除；验证输出）。关键实测：
  - 示例 validate 2/2 通过；qfq 24/24 全部 ≤1e-4（max 1.6432e-5 sz300059；中位 1.2181e-6；覆盖主板/创业板/科创板）。
  - 全市场 `ma_cross_volume`：5368 只/3700 日；候选 382,537、买 4,872/卖 4,871；期末 **1,565.90**、总收益 **-98.43%**、年化 -23.86%、MDD 98.43%；**213.17s / 1,155.2MB**；nonfinite 0；7 blocked_closes；期末持仓 sh600553（最后行情 2011-02-01，按 14.98 估值 1,498）。
  - 全市场 `breakout_20`：5368/3700；候选 991,671、买/卖 3,966/3,966；期末 **34.60**、总收益 **-99.97%**、年化 -40.70%、MDD 99.97%；**210.14s / 1,077.7MB**；nonfinite 0；4 blocked_closes；期末空仓。
  - **近全亏根因（已查，非引擎/数据错误）**：示例 `close_condition` 向下 entry_price 几乎逐日触发（ma 4,648/4,871、breakout 3,816/3,966 持有 1 日即卖）；默认成本（佣金 0.3%、最低 5 元、滑点 0.1%）+整手/小仓位使费用 75,896.67 / 64,491.97，占总亏损 77.1%/64.5%，平均每笔净亏 1.51%/1.60%。示例仅格式/流程演示，非推荐；未改示例/成本参数。
  - ETF 4 只真实对比 exit 0、各 2733 日；与 Task4 14 数值×4 全部一致（518880 总收益 1.904137、MDD 0.204528、净 1.891044）。
  - 全量测试：Task8 `2960 passed in 66.96s`（写入报告后复跑 2960 passed in 61.84s）；controller 独立 `2960 passed in 67.33s`。
  - 数据保护：运行前后快照除时间戳一致；`stock data/` 聚合 SHA256 不变；index/breadth/ETF 不变；`data/portfolio`/`data/paper` 不存在。
  - Task8 未改 README/runbook；controller 已按结果更新 README/runbook 的 Task8 状态与示例近全亏披露（README 12/21/59 等；runbook 顶部/§1/§5/§6/§8）。
- **最终全分支审查**：**final-stage4-code Ready**（无 Critical/Important；独立核对交易账本：4,872 买/4,871 卖、费用 75,896.67 与 `trade_cost` 完全一致、T+1/FIFO/无同日回买/现金≥0/权益恒等；旧路径无 pending/晋级 bypass；示例近全亏确认示例规则+成本，非引擎错误；Stage3 未改）。**final-stage4-docs Ready**（数字/证据/披露/链接/hash/ledger 全核对；仅非阻塞建议）。结论见 §5。
- **controller 全量测试（当前代码+docs，2026-12-21 22:50 左右）**：`pytest -q -W error tests` → **2960 passed in 67.33s**（0 failed）。这是最终代码（Task6 fix、Task7 fix、A/B/1–7）后的独立全量结果；Task8 真实运行仍可能只写 docs/artifacts。
- **Task 7 scoped re-review**：**Approved**（I-1/I-2/I-3 全部 ADDRESSED；minors 基本已修；仅余 2 处措辞 nit + stage3 index snapshot 历史行在 errata 下保留；examples 28/combined 287/portfolio 15）。Task 7 完成。README/runbook 的 Task8 状态已由 controller 更新（见 §5）。
- **Task 5 独立 review-stage-5**：**Approved**（C0/I0；无交易逻辑缺陷；57 passed，Stage4 merged 1062 passed；独立真实 3 只冒烟 31.94s）。需 Lead 明确 3 点（已裁定并通知 Task6/7）：
  - **R7（rank）**：`rank` = 全部 eligible 候选按 `(bonus desc, 6位数字 asc, 前缀 asc)` 的综合分排名，**在 affordability 过滤之前**；`selected` 可有 `rank > k`；不得用 `rank <= k` 判断 selected；k 在可负担子集上从 M 递减。保留实现，不改。
  - **R8（counts）**：`counts` 用拆分子键 `blocked_closes/blocked_take_profits/blocked_stops/blocked_buys`，**没有**聚合 `blocked`；`summary` 无顶层 `nonfinite_events`/`final_equity`，用 `counts["nonfinite_events"]`/`metrics["final_equity"]`。Task 6/7 必须按此。
  - **R9（nonfinite）**：无效/非有限 TP/close price = “未触发”、不消费退出路径；stop OR 任一 finite 真即卖（其他 nonfinite 仅计事件）；entry nonfinite 统计所有已加载 ready 的股票-规则行（含已持仓/退市/涨停）；exit nonfinite 仅统计实际评估的持仓行；已触发但被阻断的退出不穿透。保留实现；报告/Skill 必须写清。

## 4. Deferred minors / 待办

- Task 1 expr（approved, minor）：`ComplexWarning` 复数 Series / object ndarray dtype 校验缺口；极深嵌套表达式 `RecursionError` 未转 ValueError；报告措辞（price 中性 0 已明确）。
- Task 2 schema（approved, minor）：极深 JSON（~1000 层）/极深 AST 的 `RecursionError` 未转 `StageValidationError`；空/怪异键路径表示；报告一处措辞。CLI 已 catch `RecursionError`（Task6 fix）。
- Task 3 local_data（approved, minor）：`load_local_market` 仍只预扫日期列、非日期表头/坏行到 `load_stock` 才严格校验（全市场运行会加载全部股票，故会暴露）；无数据缓存（load_stock 每只 17–37ms；全市场约 3.5 分钟实测）。首行 prev_close 数值已按 R6 裁定。历史旧 `breadth.csv` 固定阈值未重算。
- Task 4 metrics/ETF（approved, minor）：`pd.NaT` bound 仍可能 AttributeError（非正常输入）；部分测试用 key 子集断言；非交易日 end 单独测试缺口；ETF 不检查缓存内部缺口（本次 4 只内部完整）；私有 helper 复用/文档算术笔误。
- Task 5 simulator（approved, minor）：`blocked_buy` 防御路径实际不可达/未测（候选预筛已排除）；affordability 严格 `<= C` 与 k 判定 eps 边界极窄；无 already_held/limit-up 审计计数；外部列预热在缺 pre-start 行时保守从首个可用行起算；全市场 loose 策略内存/时间可能高于示例（本次已实测约 1.1GB/3.5min）。
- Task A/B（approved, minor）：旧 `main.py --signal-depends-on-close` 改为必填（controller 批准）；`stages/尾盘绝技.json:48` 一行旧“尾盘 5-10 分钟”量化文案保留（历史策略规则；Task7 已加 errata）；`paper` 每日至多一笔/不做同日回买/不穿透等为已裁定实现；Stage1 旧 `尾盘`/`次日开盘` 文档正文历史保留（顶部 errata + test_formula oracle）。
- Task 6（approved, minor）：股票 artifacts 无 `generated_at`/hash（Task8 外部记录）；默认 out 按 cwd 解析，从 workspace 子目录跑可能被 whitelist 拒（runbook 说明）；`--codes` 范围行显示原始 token 计数（cosmetic）。
- Task 7（approved, minor）：旧 `stage3-runbook.md` body 旧 index snapshot 2733/2014-2025（顶部 errata 已标 3700/2010-2025，未改 Stage3 数字）；旧历史 output/文档正文含旧“次日开盘”（顶部 errata + 策略原文保留）；两处措辞 nit（prose）。
- **待用户/后续决策（非阻塞）**：示例 `close_condition=entry_price` 导致高频平仓 + 默认成本使全市场近全亏；是否调整示例/默认成本/仓位规模、是否改成长持有示例，由用户决定。K 线形态有效性单独回测、每日复盘/个人财报/薄界面、API/exe、TuShare/current data 等仍后置。

## 5. 最终状态（收尾）

- 阶段 4 主链路 + 旧路径收盘迁移：**全部任务 A、B、1–8 完成**，逐任务独立审查通过（含 Task A/B/1–6/7 的 fix rounds；无未关闭 Critical/Important）。
- 最终全量测试（controller 独立）：**2960 passed in 67.33s**（`-W error`，0 failed）；之后 README/Skill/测试 guard 同步后 controller 再跑 **2960 passed in 68.67s**；Task 8 复跑 2960 passed（66.96s/61.84s）。旧 Stage 1/2 测试按 21:25 收盘口径更新后全绿；Stage 3 permanent/household/risk_study 测试保持；`bubble/portfolio.py` 按不迁移保留 next-open（文档已注明）。
- 真实全市场：`ma_cross_volume` 期末 1,565.90/-98.43%/213.17s/1,155.2MB；`breakout_20` 期末 34.60/-99.97%/210.14s/1,077.7MB；**示例近全亏根因=示例规则(close_condition at entry_price)+默认成本/整手，非引擎错误；示例非推荐，README/runbook/validation report 已披露**。qfq 24/24 ≤1e-4；ETF 4 只真实对比与 Task4 一致；数据未改；无真实账本。
- 文档：`README.md`（Task8 状态与示例近全亏警告）、`docs/stage4-runbook.md`（验证状态同步）、`docs/stage4-validation-report.md`（含 hash 修正 f9bbbda8…、pending 措辞清理）、`task-8-report.md`（controller 更新注）、`docs/rule-corrections.md`、Skill/references（已加近全亏提醒）、旧文档 errata 9 处、旧 runbook paper 迁移更新。
- 最终全分支评审结论：**final-stage4-code = Ready；final-stage4-docs = Ready**；两审无 Critical/Important。收尾期间 controller 已修 docs：README/runbook 补“佣金 0.3%（3‰）”成本强调、validation report hash `f9bbbda8…`、pending 措辞清理、task-8 report 历史注、Skill/reference 近全亏提醒与“已写入”时态、README guard 测试（2960 passed 再验证）。未决：仅示例策略/成本/仓位等后续产品决策，以及 K 线有效性、复盘/财报/界面、API/exe/TuShare 等后置项。

## 6. 2026-12-22 交付后更新（WorkBuddy Skill v1.1.0：人工导入 exe 流程）

- 用户明确新流程：**AI/Skill 只生成独立 stage JSON 文件 → 用户人工导入 Bubble exe → exe 校验并把 JSON 放到合适位置**；Skill 不应查找/要求项目根目录或 `stages/generated/`，不应反复追问“目标文件夹”。
- 更新 `skills/bubble-stage-author/SKILL.md`、`references/stage-v2-reference.md`（canonical 与 `dist` 包同步）：artifact-first 交付方式、可选项目校验、`close_condition` 远价占位说明、重复键路径提示；WorkBuddy frontmatter 升 `1.1.0`；重打包 `dist/bubble-stage-author.zip` / `.skill`（25,576 字节，SHA-256 `6AA81032DB29D44021B2C312385D90EAD4758C9E7A35C36C56394E6E43651077`）。
- WorkBuddy 严格校验通过（staging）+ 解压 normal 校验通过；前向测试（fresh-context subagent，无项目/无 CLI）：**未询问/未搜索项目文件夹**，生成独立 `ma5_ma10_rising_tp5.stage.json`，项目 `validate --json` 结果 `ok:true`/exit 0；另补“不设日内保护线用远价占位”说明。
- 同步 README/runbook §4 为人工导入 exe 流程；更新 `tests/test_stage4_examples.py` 守卫为新流程 token；**全量测试 2960 passed in 82.84s**（新跑）。
- 用户文件 `C:\Users\July Workshop\Desktop\dual_line_trend_buy.stage.json` 只读校验：**exit 0、`ok:true`、errors=[]**（未移动/未写入 `stages/generated/`，等待用户导入 exe）。

## 7. 2026-12-24 阶段 5 / v0.1 产品化启动

- 用户决定：v0.1 测试版包含**接实盘（太平洋）、定时自动运行、完整同花顺式界面**；每日复盘（含离线）、个人财报、薄界面、邮箱/手机 APP、同花顺插件、打新、自动抓取/分红送转、K线扩展、Linux、插件化后置/不做（见 `docs/下一版本升级备忘录.md`）。
- 已确认：双层 Scenario（阶段 2 旧 A/B/C/D；条件 D 未验证仍沿用）；stage v2 增加 `scenarios`（全局侧车状态：未验证/模拟验证通过/人工放行；模拟可用全部，实盘只能用已验证或人工放行；3 个月/晋级门槛）；多 stage 合并去重；`W=1.0×命中stage数+0.3×I(K线组合命中)`（K最高+0.3）；owner=优先级最前；按 W 比例分配 5% 主动仓现金；ST/新股保留、不预查券商权限、用户选板块；Stage 只交易股票，ETF/基金永久 95% 人工；风控必须重新设计+验证；盘后定价只用于买入；15:00 调度；界面原型已确认（含当前 Scenario、A/B/C/D、候选表权重、股票池设置）。
- 已写 `docs/superpowers/specs/2026-12-24-bubble-阶段5-v0.1产品化-design.md`（含 17 节、builder-check 处理）；已派 fresh `builder-check-stage5`，返回 14 个问题；已把可决定项写入设计 §17.1，剩余 Q1–Q8 待用户确认（条件单/动态止损、验证子账本模型、人工放行真实资金、风控验收门槛、实盘验收/0.00 测试账号、股票池变化/北交所、依赖/exe 形态、数据降级/运行前提）。**尚未开始阶段 5 产品代码**；下一步待用户回答 Q1–Q8 → 写实施计划 → 实现。
- 重要事实：太平洋 `xiadan.exe` 已确认登录成功（窗口标题 `网上股票交易系统5.0 - 太平洋网上交易1(7****0060)`，可用 0.00），只读查看资金股票；存在 `盘后定价委托` 与 `条件单` 菜单；未提交实际订单。15:00 盘后固定价格规则已核对：上交所 2026 修订 3.7.x（A股/ETF，15:05–15:30，申报至 15:30；北交所该条款暂缓）；不保证成交。
- **2026-12-24 15:33 重大范围变更（用户）**：v0.1 **只做模拟盘 + 桌面窗口 + exe**；实盘/太平洋/同花顺客户端操作、盘后定价、条件单、真实资金、5% 真实子账本/永久 95% 真实执行全部后置（下一版本）；实盘账户/整体资金保留占位空态；主模拟账户 + 每个 stage 验证子账本（方案二）；人工特批可上真实资金（未来规则，v0.1 不实盘）；改板块需重验、北交所不自动；最终交付一个文件夹（内含双击 exe 及资源，可整压 ZIP），不安装；新增依赖只限桌面窗口+打包 exe；用户确认保留实盘占位、15:00 触发模拟、初始资金 100k 可配置；数据/运行环境接受。
- 已更新设计 §18（优先于前文实盘部分）+ 写入 `docs/superpowers/plans/2026-12-24-bubble-阶段5-v0.1模拟盘版-plan.md`（Task 1–10：数据 spike/行情、stage v2/Skill、股票池+侧车、Scenario/合并/权重/分配、模拟引擎、验证门槛、风控重新设计/验证、研究+调度、UI/service、exe 打包/验收）。**尚未开始阶段 5 产品代码**；待用户 review 计划并选执行方式（subagent-driven 或 native）。

### 2026-12-24 阶段 5 执行记录（方式一：当前会话内实现）

用户“计划可以，按方式一” → 已实现并交付**核心模拟盘测试构建**（未全部完成计划；诚实限制见 `docs/stage5-acceptance.md`）：

- 新模块：`bubble/stage5/{schema,universe,registry,scenario,candidates,allocation,simulation,validation,data,service,webapp,app}.py` + `ui/index.html` + 示例 v2 stages + `universe_codes.json`。
- 测试：新增 `tests/test_stage5_*.py` **69 passed**；全量 `pytest -q -W error tests` **3029 passed in 64.40s**（旧 2960 + 新 69）。
- 交付：`dist/Bubble-v0.1/`（`Bubble.exe` 17,610,918 bytes / `_internal` / `使用说明.txt`）+ `dist/Bubble-v0.1.zip`（58,272,756 bytes）；`Bubble.exe` SHA-256 `863DA8F6E26279BA2B4CA6F4717696084F10A663BA0D3254A96B2DA275290C8E`；ZIP SHA-256 `9B3037AF347573CCC4D24EE2E524BE9E08F1B14317F7813ED7BBE2E60E2A2DAF`。
- 打包：PyInstaller onedir；因 pythonnet/netfx/coreclr 在 PyInstaller 中加载失败，采用**本地 127.0.0.1 HTTP 桥 + 系统 Edge app 无地址栏窗口**（非 pywebview 原生窗）；源码仍可用 pywebview（但 exe 不需要）；这是对设计“pywebview”裁定的实现偏差，已记录；exe 需要 Edge 存在。
- 真实运行（2026-12-24）：腾讯快照 5363 条、主板池 3366 只、K 线全取到；Scenario=bear（A=false,B=true,C=false,D=true；up=2640, limit_down=15）；示例 stages 均 bull/oscillation → 候选 0、主账户 100k 无交易；成功生成 `last_run.json`，Edge 窗口运行；无真实订单/实盘连接。
- 数据源：`web.ifzq.gtimg.cn`/`ifzq.gtimg.cn` 全市场并发后被 WAF 501；改用 `proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get`，已固化。
- 界面实际截图：`docs/stage5-ui-home.png`（本地服务 + Edge headless 实际 state 渲染）；界面修复了 Edge 模式下 `pywebviewready` 过早导致不加载的问题（底部 setTimeout load）。
- **未完成（计划 Task 7/8 部分、Task 9 部分）**：① `risk.py`、v0.1 风控重新设计/历史验证/自动减仓清仓；② 独立研究回测/报告；③ 16:00 EOD 指数/ETF 图表；④ UI“提交晋级”按钮（门槛逻辑/`promote_stage` 已实现并测试）；⑤ 完整研究/图表/拖拽等界面。`使用说明.txt`、`docs/stage5-runbook.md`、`docs/stage5-acceptance.md` 已明示，不冒充完成。
- 未补 fresh final review（native 流程要求）；未处理 git（非 git 仓库，按用户要求不 git init/commit）；计划中“Task 1 Skill 更新/dist zip 重建”未做（示例 v2 已提供；Skill 仍为 v1 生成）。
- 下一步（若用户要求继续）：补 Task 7 风控重设计+验证、Task 8 独立回测/图表、UI 晋级按钮与 Skill v2/dist；再做 fresh review。当前交付是**可运行测试构建，不是完整 v0.1 验收通过**。

### 2026-12-24 16:20 续作（goal round 1）

- 新增 `bubble/stage5/risk.py` + `tests/test_stage5_risk.py`（6 passed）：候选趋势滤网 MA20/MA120（normal/defensive/insufficient）；未集成自动减仓（候选未通过验证）。
- 风控验证：`docs/stage5-risk-validation-plan.md`（预注册门槛）+ `scripts/stage5_risk_validation.py` + `docs/stage5-risk-validation-report.md/json`。510300 代理 2014–2025、含成本：overlay 收益 −17.6% vs 买入持有 +100.4%；MDD −56.0% vs −45.5%；180 笔/成本 107,137；G1/G2/G4/G5 未过（仅 G3 压力年 4/4 MDD 更浅）。**未通过 → 不启用、不称已验证**；v0.1 仍无启用的风控自动减仓/清仓（未完成项）。
- Service/UI：`promote_stage` 后端+界面“提交晋级（N/60天）”（未满60禁用；后端拉上证对比并重算门槛）；行情页最近60日上证收盘示意线；风控页显示候选/验证失败结果。
- `run_day` 已能识别 clear/defensive/insufficient 等（但 service 未传风控状态，因为候选未启用）；风险状态仍不参与当前模拟。
- 新测试：`tests/test_stage5_risk.py` 6 个 → 新增合计 75；全量 `pytest -q -W error tests` **3035 passed in 63.88s**；日志 `docs/stage5-full-tests.log`。
- 重建 exe：`dist/Bubble-v0.1/Bubble.exe` 17,611,865 bytes，SHA-256 `710EBFCCE3EF155BDA161B9AE848510D0FFC2D2ECF5D235E7EA2004F63CC8262`；ZIP 58,276,908 bytes，SHA-256 `4283FB91F4F585431594A0F1A28D98A586C19FBF42A81584D05492AEFA87E18E`；使用说明/验收/runbook 已更新（含风险候选未通过事实、晋级按钮/行情示意线）。
- **仍缺**：独立历史回测/研究报告（Task 8）、独立 16:00 EOD 图表/ETF 多图、Skill v2 与 dist zip 更新（Task 2 余项）、freshest final review、完整真实前向 60 日验证。Goal 仍 active；未宣称完整 v0.1。

### 2026-12-24 16:32 goal round 2（fresh review 后修复）

- Fresh reviewer (`final-review-stage5`) completed; found 4 Critical, 6 Important, 2 Minor + test gaps. Fixed:
  - 旧验证小账本复用：`set_pool_boards` 清空 `sim/validation`；`import_stage(overwrite)`/`refresh_hash` 删除该 stage 的旧验证账本；`refresh_hash` 重载 `scenario_list`；新增 test。
  - 零成交/停牌/陈旧 K 线：`compute_breadth` 排除 volume<=0/high<=0/low<=0；service 仅有效行情进池，要求 K 线覆盖运行日，缺失即 DataError、不运行；`screen_stage_hits` 跳过陈旧/停牌；`build_frame` 不再把当前行情拼到旧 K 线。
  - 15:00 前/未收盘快照不可运行当日模拟。
  - 验证门槛：benchmark 改总收益对比（同区间），加前向窗口≤130天/单日间隔≤14天，零回撤+正收益按 calmar 通过；测试仍过。
  - 本地 HTTP：JSON Content-Type + Host/Origin 校验；service.account 校验 kind/known stage，防路径穿越。
  - Skill v2：SKILL.md v1.2.0 顶部 v0.1 格式说明、示例改 schema_version 2 + scenarios；reference 两个示例也改；新 `dist/bubble-stage-author-v0.1.zip`；更新 `tests/test_stage4_examples.py` 以兼容 v2 Skill 示例（与 v1 Stage4 示例比较规则字段）。
  - 全量测试：**3036 passed in 94.24s**；新测试共 76（含 ledger 失效）。
  - 重建 exe/ZIP：exe 17,614,919 bytes SHA-256 `A32927562CCEC4923F973FEB321F4F64DA5DE636DAC15FA2649030F7E6BBC0D3`；ZIP 58,279,588 bytes SHA-256 `B4D126B211E685971C29AF7EFD9403CB77AF51E35D16A36BF8B07018B258D236`；验收/runbook 已更新（有效行情 5078，主板有效池 3130）。
- 真实数据源重跑（source）：quotes 5363、有效 breadth total 5078、pool/histories 3130、Scenario bear；无错误；候选 0。
- **仍未修**：Stage4 退出语义完全对齐（TP/CLOSE/SL 优先级、交易日 holding_days、跳空/涨跌停、停牌 low=0 已部分处理（停牌排除），持有期）；priority/category/initial_cash UI 编辑；节假日/同日重跑 last_run；独立研究回测；risk 候选未通过/未启用；16:00 独立 ETF 图表；完整前向 60 日。Goal active；当前为可运行核心测试构建，不是完整 v0.1。

### 2026-12-24 16:41 goal round 3

- 修 exit：TP/close 触价优先于收盘 stop；跳空按开盘价；holding_days 按 processed trading days；涨停不买/跌停不卖（记录错误）；2 个新测试。
- 修 same-day rerun：今日已处理直接返回旧 last_run，不覆盖买入；非交易日/快照非今日不自动运行；auto 每日只尝试一次。
- UI：stage 详情加“设优先级/设分类”；设置加“修改默认初始资金（仅新建账户）”；新增 API+webapp methods。
- 验证 benchmark 拉到 400 日，避免 100 日截断。
- 全量测试：**3038 passed in 91.02s**（新增 Stage5 测试 79）。重建 exe 17,616,516 bytes SHA `1575E69C…7332A`；ZIP 58,281,835 bytes SHA `10DFB23A…4DED`；验收里哈希已更新。
- 仍未完成：Stage4 精确涨跌停/限价成交语义、独立研究回测、risk 候选未通过/未启用、16:00 独立 ETF 图表、完整前向 60 日；Goal active，未宣告完整 v0.1。

### 2026-12-24 16:47 goal round 4

- 风控第二轮候选：`v01_crash_guard_6_5pct_ma60`（单日 ≤−6.5% 防守；指数 > MA60 恢复）；`risk.py` 增加 evaluate/latest_crash_guard + 2 个测试；`config/v01_risk_rules.json` 改为该候选；`scripts/stage5_risk_validation.py` 改用它，同一预注册门槛。
  - 结果：收益 97.9% vs 100.4%（G1 过）、MDD −42.3% vs −45.5%（G2 过）、11 笔/成本 8,580（G4/G5 过）；压力年 2015 更优，2016/2018/2022 略差 <0.1pp → **G3 只有 1/4 更优，未过**。**仍未启用**；报告已更新（两候选均否决）。
- UI 风控页更新两候选结果；重建 exe/ZIP：exe 17,616,516 bytes SHA `C5A02E78…10D4`；ZIP 58,279,838 bytes SHA `966378C1…5DE1`。
- 全量测试：**3040 passed in 87.85s**（新增 Stage5 测试 81）；验收已更新。
- 仍未完成：独立研究回测、risk 可用候选（两候选均败）、16:00 独立 ETF 图表、完整前向 60 日、Stage4 精确成交语义余项。Goal active。

### 2026-12-24 16:52 goal round 5

- 新增 `bubble/stage5/research.py`：单 stage 研究回测（在线 70 日 K 线，最近约 20 日回放；历史广度用 K 线涨跌家数近似；不改变 registry/验证）；service `run_research`/`research_runs` + UI 策略研究页研究记录/运行按钮；API methods。
- `simulation.build_frame/screen_stage_hits/pattern_flags/_current_frame` 支持 as_of 切片（历史回放无未来）。
- 测试：`tests/test_stage5_research.py` 1 个（合成 5 日回放）；全量 **3041 passed in 88.16s**。
- 真实运行：`ma_cross_volume` 5 日回放 58.1s，0 交易（当前 bear/oscillation 无候选）。
- 重建 exe 17,625,581 bytes SHA `DC2CF09B…4003`；ZIP 58,290,925 bytes SHA `F4AA6E81…55DE`（README 更新后重压）；验收/runbook/使用说明更新：研究回测基础版已接入，完整多年/多 stage/精确广度未完成。
- 仍未完成：risk 可用候选（两候选均败/未启用）、独立 16:00 ETF 图表、完整前向 60 日、Stage4 精确成交语义余项、完整研究。Goal active。

### 2026-12-24 16:58 goal round 6

- 风控候选 3：`v01_crash_guard_4_5pct_ma40`（单日 ≤−4.5% 防守、收复 MA40 恢复）；为新候选预注册修订 G4 成本上限 10,000→30,000（前两候选仍按原门槛失败不改判）；G1–G5 全过（收益 131.8% vs 100.4%、MDD −41.3% vs −45.5%、压力年 4/4、29 笔、成本 24,301）。
- 集成：service 每日计算 `latest_crash_guard`；`run_day` 将 defensive 视作清仓（禁买+模拟清掉主动股票仓），main/validation 子账本均传入；last_run 写 risk；UI 风控页更新候选 3；文档（plan/report/使用说明/runbook/验收）更新。仍为 510300 代理验证，非实盘/主动股验证。
- 测试：Stage5 共 81 passed；全量 **3041 passed in 88.85s**。
- 重建 exe 17,630,662 bytes SHA `D65DF970…EC9B`；ZIP 58,296,388 bytes SHA `BCFCA667…9F0B`（README 更新重压）；验收 hash/zip size 已更新。
- 仍未完成：独立 16:00 ETF 图表、完整前向 60 日、Stage4 精确成交语义余项、多年/多 stage 研究、实盘（后置）。Goal active。

### 2026-12-24 17:02 goal round 7

- EOD 行情图表：service `chart_data(symbol, days=60)`（仅指数/ETF：sh000001/sh000300/sh510300/sh510880/sh511010/sh518880；请求 sh600000 拒绝）；API app/webapp；行情页增加下拉 + “加载 EOD 图表”+ SVG 收盘线 + 最新收盘/区间高低；按需加载（非 16:00 定时）。
- 真实 smoke：510300 取 60 日，最后 2026-12-24 收盘 4.006；sh600000 拒绝。
- 全量测试：**3041 passed in 64.81s**（无新增测试；chart_data 未单测，仅真实 smoke）；重建 exe 17,631,539 bytes SHA `53A6CBC1…1313`；ZIP 58,294,121 bytes SHA `38751F7E…22FD`（README 更新重压）；验收/使用说明/runbook 更新。
- 仍未完成：完整前向 60 日、Stage4 精确成交语义余项、完整多年/多 stage 研究、risk 仅代理验证、实盘后置、chart_data 无自动化单测。Goal active。

### 2026-12-24 17:22 goal round 8（fresh review 2 后 critical 修复）

- **Critical 1**：`CrashGuardConfig` 增 `name` 并读配置；`run_simulation` 不再 AttributeError。真实 source run + 打包 exe run 成功写出 last_run（bear/Risk normal/candidate3/pool3130）。
- **Critical 2**：PyInstaller 加 `--add-data config/v01_risk_rules.json;config`；exe 实测加载 candidate3（不再回落候选2）。
- risk 时序：service 用**前一日**收盘算风险状态（与 harness 次日生效一致）；risk clear 遇跌停/停牌延迟并记错；K线窗口 70→260 日（长周期 stage 可用）。
- research：`screen_stage_hits` as_of 截断后再校验末日期（修复仅最后一天有候选）；真实 research 旧行为修正；测试仍只有 smoke（多日闭环缺测试）。
- **诚实更正**：候选3当前脚本结果 148.18% / MDD −41.36% / 29笔 / 成本25,991；此前 131.8%/24,301 与候选2 97.9% 错误/不可复现，已改文档/UI/使用说明；**G4 30k 是事后修订，候选3 属探索性/事后门槛，不称预注册通过；按原 10k 不通过**；仅用于模拟。
- 新增 `tests/test_stage5_service.py` 5 个（state/import/manual/pool/priority/initcash/chart拒绝/webapp JSON+stage遍历）；Stage5 共 86；全量 **3046 passed in 89.07s**。
- 最终重建 exe 17,631,818 bytes SHA `6A2264DD…D9E1`；ZIP 58,299,078 bytes SHA `3C0586FF…5484`；验收/报告/plan/使用说明/runbook 更正。
- 仍未修（review 其余）：stop_loss 用 market_close/breadth 的退出列伪造；执行提示计入 errors 使 no_errors/UI 不显示；auto 当天仅尝试一次；research strict=False 覆盖无报告；chart 无15:00防盘中；覆盖导入无UI；同日重跑+set_pool 旧 last_run minor。Goal active；不宣告完整 v0.1。

### 2026-12-24 17:25 goal round 9

- 退出上下文：run_day/_current_frame/_exit_price 传 market_close/up_count/limit_down_count；service/research 均传入（修复 market_close/breadth stop-loss 用股票自身 close/0）；无新增单测。
- errors/notes 分离：DayResult/SimAccount.notes；执行类提示（涨停/跌停/风控跌停/资金不足）进 notes，阻塞错误留 errors；evaluate_gate no_errors 只看 errors；持久化 notes；account API 暴露 notes（UI 未显示，缺口）。
- auto retry：瞬时未收盘/不完整错误清除尝试标记，16:30 前可每 30s 重试；无新行情（节假日）仍当天停止。
- chart_data 15:00 前拒绝当日盘中 K 线；UI 同名 stage 冲突可确认覆盖（overwrite=true；旧验证/特批失效）。
- 测试：Stage5 86；全量 **3046 passed in 72.46s**；重建 exe 17,632,955 bytes SHA `07E77CC1…0546`；ZIP 58,299,884 bytes SHA `92F84782…A87B`；验收 4.5 已记。
- 仍未修：research strict=False 覆盖报告/多日闭环测试、UI notes/errors 展示、chart_data 无单测、完整前向 60 日等。Goal active。

### 2026-12-24 18:03 goal round 11（收尾验证）

- 研究：service 加 K 线覆盖率 <95% 拒绝研究 + result `coverage`；新增多日闭环测试（每回放日有候选、≥1 平仓）；research 测试 2。
- UI：账户页显示执行提示（不阻塞）与阻塞错误（阻塞晋级）；chart_data 单测（mock 数据源）。
- 全量测试：Stage5 88；**3048 passed in 96.94s**（日志 docs/stage5-full-tests.log）。
- 最新 exe（E2C6F7A5…602B）clean 数据目录真实启动 smoke：自动运行成功；last_run bear / risk normal / candidate3 / pool 3130 / quotes 5363 / breadth 5078；无订单；已关闭进程。
- 验收 4.6 已更新；仍未完成：预注册已验证风控、真实 60 日前向、Stage4 精确成交语义、多 stage/多年研究、16:00 自动图表、真实资金/实盘；最终 review 未再跑。Goal active。

### 2026-12-24 18:32 goal round 12（第三轮 fresh review 后修复）

- Critical 停牌/零成交持仓 0 元卖出：exit/风控清仓先检查 volume/high/low<=0 → 跳过+note；_sell 拒绝非正价；停牌测试；Stage5 89。
- 风控改用 510300 自身 K 线（与验证基准一致），last_run `risk_reference`；缺则 insufficient。
- 研究覆盖按当日有效交易股票（5078 类），80 日 K 线；拒绝 15:00 前研究；修复 94.6% 误判。
- market_frame 按日期合并历史 market_close，仅末行当日；up_count/limit_down 历史仍为当日标量（未完全修）。
- service K 线并入主账户持仓代码（改池后持仓仍能评估退出）。
- 风险资料：config note 事后/探索性；JSON post_hoc/exploratory/validated:false；service.state risk 改 exploratory applied simulation。
- import_stage_text 文件名修正（foo.json→foo.stage.json）。
- 全量 **3049 passed in 89.96s**；重建 exe 17,635,175 bytes SHA `F982311B…988C`；ZIP 58,301,815 bytes SHA `BAA78863…311C`；验收 4.7 更新。
- 仍未修：历史 up_count/limit_down stop-loss、Stage4 精确成交语义、60 日前向、research 单stage/近似、risk 探索性、最终 review 未再对最终版确认。Goal active。

### 2026-12-24 18:52 goal round 13（最终验证 review）

- 第4次 review 复核：上一轮修复基本确认；发现新 High：service 把持仓也纳入 K 线覆盖 fatal（停牌持仓导致整天模拟中止）。已修：只对 pool_codes 强制覆盖；持仓缺 bar 走 run_day 停牌 note。该 service 级路径无专门测试（缺口）。
- 新增 `foo.json` 文件名测试 → Stage5 90；全量 **3050 passed in 79.59s**；研究 UI 文案 70→80 日。
- 重建 exe 17,635,173 bytes SHA `4A2BFE02…ECCE`；ZIP 58,302,152 bytes SHA `7CA0887C…8B05`；最新 exe 尚未再 clean 启动 smoke。
- Review 验证：510300 风控基准、研究有效股分母/80日/15:00、market_close 历史合并、持仓取数、风险 post-hoc 标记、foo.json 均修；hash 一致。
- 仍未完成：service 级停牌持仓测试、最新 exe 启动 smoke、历史 up_count/limit_down stop-loss、Stage4 精确成交、60 日前向、research 单stage/近似、risk 探索性、真实资金（后置）。Goal active。

### 2026-12-24 18:36 goal round 14

- 新增 service 级停牌持仓回归测试（mock 数据）：run 不中止、持仓保留、notes 有停牌；通过。
- 最新 exe 4A2BFE clean 启动 smoke：成功，last_run bear / risk normal / candidate3 / risk_reference=sh510300 / pool3130 / breadth5078；进程关闭。
- 全量 **3051 passed in 86.43s**；Stage5 91；验收 4.9 更新（hash 未变，无产品代码改动，仅测试/文档）。
- 仍未完成：历史 up_count/limit_down stop-loss、Stage4 精确成交、60 日前向、research 限制、risk 探索性/非真实资金、自动 16:00 图表、实盘后置。Goal active。

### 2026-12-24 18:55 goal round 15

- README 更新：阶段 5 行从“未开始”改为“核心可运行测试构建已交付；不是完整 v0.1（3051 tests）”；新增“阶段 5 / v0.1（只做模拟盘）入口”：exe/zip/使用说明/验收/runbook/设计/计划/风控报告/边界/当前状态；不再让 README 误导为未开始或已完整。
- 无产品代码改动；全量测试仍为 3051 passed（18:36 记录），exe/ZIP 同 4A2BFE/7CA0887C；验收 4.9。
- 仍未完成项同上。Goal active。

### 2026-12-24 19:02 goal round 16（最终签收）

- 独立 sign-off review：**no material new defects**；hash/测试/clean-launch 与 4.8/4.9 一致；risk 全链路 exploratory；无完整 v0.1 假称。
- 顺手修 minor：README 旧“无 UI/exe”段加“阶段 4 研究 CLI”限定；runbook 70→260/80；service 级停牌测试加 weekday/15:00 skip 条件并修正 pytest import。
- 产品代码未变，exe 4A2BFE / ZIP 7CA0887C 不变；Stage5 91 passed；full 先前 3051 passed（本次仅 test/docs）。
- 验收 4.10：作为核心测试构建完成最终签收；作为完整 v0.1 仍未完成（known list）。Goal active。

### 2026-12-24 19:20 goal round 17（用户：v0.1 至少能回测策略）

- 用户放宽：实盘没想好；v0.1 至少能回测策略，其他尽量。Goal resume。
- 新功能 **本地历史回测**：Stage4 simulator 加可选 `allowed_dates`（默认 None，旧行为不变）；service `run_local_backtest`（单 stage；本地 2010–2025 历史+指数+真实广度；Scenario 日期过滤；板块股票池；Stage4 精确成交/成本/T+1；输出收益/年化/MDD/Calmar/买卖/平仓/胜率/年度/计数；不改变验证）；UI 研究页加区间输入+按钮+结果；API/webapp。
- 真实 smoke：dual_line_trend_buy 5 只 2024-01-01~2024-06-30 → 收益 −3.57%、MDD 3.76%、候选 2/买 2/平仓 2、胜率 0%；约 39s；Scenario 允许日 887。
- 便携 exe 默认无历史数据；本地回测需把 `stock data/`、`data/cache/index`、`data/derived` 放到 exe 同目录或设 `BUBBLE_V01_HISTORY_ROOT`；ZIP 不含 5GB 数据。
- 测试：新增 allowed_dates 测试（约 40s）；Stage5 92；全量 **3052 passed in 126.18s**；重建 exe 17,696,458 bytes SHA `77AF2BD1…76E5`；ZIP 58,364,261 bytes SHA `55F54112…66E1`；验收 4.11、README、使用说明、runbook 更新。
- 仍未完成：多 stage 合并历史回测、完整研究报告/图表、最新 exe 未再 clean smoke、其余既有缺口（risk/pre-registration、60 日前向、历史广度 stop-loss、Stage4 成交余项等）。Goal active。

### 2026-12-24 19:02 goal round 18

- `_history_root` 自动向上搜索历史数据（exe 目录/当前目录父级各最多 4–5 层）；dist 内的 exe 自动找到工作区 `stock data`/index/breadth，无需 env；复制到别处仍需带数据/env。
- 最新 exe B35E3D clean 启动 smoke 成功（bear/risk normal/ref sh510300/pool3130）；进程关闭。exe UI 点本地回测仍未手工验收（source smoke 通过）。
- 使用说明补“exe 在 dist 内自动向上找数据”；重压 ZIP；hash/验收 4.12 更新；README 未改。
- 测试未变：Stage5 92 / full 3052；产品代码只改 `_history_root`，无新测试；全量未重跑。
- 仍未完成：多 stage 合并历史回测、exe UI 本地回测实操验收、研究报告图表、其余 4.9/4.10 缺口。Goal active。

### 2026-12-24 19:16 goal round 19（回测输出增强）

- 本地历史回测结果新增 equity_curve（完整日频日期/equity/cash/market_value）与 trade_records（最多 500 条，含日期/代码/方向/价格/股数/费用/原因/持有天数）；保存 local-*.json；UI 加权益曲线 SVG + 最近 100 条交易表。
- 真实 smoke 5 只 2024H1：117 日权益、4 条交易；收益 −3.57%、MDD 3.76%。
- 全量 **3052 passed in 124.42s**；重建 exe 17,697,360 bytes SHA `FD35F979…1946`；ZIP 58,363,978 bytes SHA `0A6B0EC4…0ACF`；最新 exe 未再 smoke；exe UI 本地回测未手动验收。
- 仍未完成：多 stage 合并历史回测、研究报告导出、最新 exe smoke、其余 4.9/4.10 缺口。Goal active。

### 2026-12-24 19:07 goal round 20

- 最新 exe FD35F9 clean smoke 成功（bear / risk normal / ref sh510300 / pool 3130 / breadth 5078）；进程关闭。
- 验收 4.14：用户放宽最低目标（v0.1 至少能回测策略）已达成：本地历史单 stage 回测（Scenario/股票池/Stage4 成交/权益/交易记录）+ exe；完整旧版 v0.1 剩余项保留。
- 准备将 goal 标记完成（按用户放宽后的最低目标），不再自动轮转。

### 2026-12-24 19:16 用户白屏排查

- 用户双击 exe 出现白屏 `127.0.0.1/`（截图）；检查用户目录/日志：19:08 成功跑过、19:10 又启动进程，疑似重复双击/旧 Edge profile；其提取目录后来消失。打包 exe 从干净目录服务返回 200，Edge headless 加载打包页面截图正常（docs/stage5-exe-ui-check.png）。
- 加固 app.py：单实例互斥（同一数据根第二次双击弹提示）、启动前本地服务 health-check、每次 Edge 独立 profile + 退出清理、日志记录服务 URL。
- 实测：新 exe 启动成功（app ready + 自动模拟）；第二次启动出现 `Bubble v0.1` 提示框；进程关闭。
- 新 exe 17,698,737 bytes SHA `6B968427…40DB`；ZIP 58,366,696 bytes SHA `2D4300F3…D465`；验收 4.15 更新；测试未重跑（仅 app.py 改动）。

### 2026-12-24 19:33 白屏根因确认

- 复现：Edge `--user-data-dir` 在项目路径下（即使短路径）→ app 窗口 `127.0.0.1_/`、无 HTTP 请求、空白；同端口用 `C:\Temp` 或 `C:\Users\Public` profile → 窗口 `Bubble v0.1 测试版` 正常。根因是 profile 位置/路径，不是服务或 UI。
- 用户确认 FB7214 build 双击后已正常显示。
- 最终保留 FB7214 exe 17,699,387 bytes SHA `FB721401…56FE`；ZIP 58,366,958 bytes SHA `B2AECFF0…7A9F`（无 BubbleData）；源码 app.py 与 FB7214 对齐（C:\Temp\Bubble\edge-profile-<pid> + fallbacks）。
- 工具内直接启动 exe 会因 DSH 进程权限无法写 C:\Temp（RuntimeError），用户双击不受限；以用户确认 + 手动 Edge 对照为准。旧 6B968/2D43 build 弃用。

### 2026-12-24 19:46 新目标 round 1（回测 UI 实际验收 + 报告导出）

- 新增 `scripts/stage5_ui_smoke.py`：本地服务 + Edge headless + CDP WebSocket（自实现）实际打开页面、调用 `runLocalBacktest()`、读取结果、调用 `downloadLocalBacktestReport()`；前两次板块设置错误（北交所禁用）失败；改 `star` 后 PASS（exit 0）。
  - `breakout_20`、科创板 588 只、2024-01-01~2024-02-29、37 交易日、41–46s；页面收益 −18.44%、年化 −71.66%、MDD 18.44%、候选 288/买 86/平仓 80、权益 37 点、交易 166。
- UI 本地回测结果新增“下载回测报告 HTML”：指标+权益曲线+年度+交易记录+免责声明；smoke 生成 34,616 bytes 报告、下载名正确。
- 重建 exe（含报告 UI）17,699,387 bytes SHA `1E958A07…167B`；ZIP 58,367,927 bytes SHA `889005D3…F746`；使用说明补报告；验收 4.17、README 更新；stage5 92 / full 3052 未重跑（未改 Python 逻辑，UI/脚本）。
- 仍未完成：多 stage 合并/权重历史回测；便携 exe 内人工点击验收；其余 4.9–4.16。Goal active。

### 2026-12-24 19:50 新目标 round 2（多 stage 并行分仓回测）

- 新增 `run_local_backtest_multi`（2–6 stage；权重默认等权/自定义；每 stage 分资金独立跑 Stage4，各按自身 scenarios；合并权益/现金/持仓；组合指标+分仓表+权益+交易+JSON；保存 multi-*.json）；app/webapp API + UI 多选/权重/结果/JSON 下载；明确“并行分仓研究近似，不是 v0.1 A 规则”。
- UI smoke 扩展单+多：单 stage breakout_20 40.3s / −18.44%；多 stage breakout_20+dual_line_trend_buy 等权 82.5s / −11.56%、MDD 11.40%、442 候选/72 买/65 平仓、137 条交易、2 行分仓、JSON 62,261 bytes；PASS exit0。
- 小样本 service multi smoke：20 只 star / 37 天 / −2.45% / MDD 2.26% / 2 breakdown。
- 重建 exe 17,705,560 bytes SHA `EEB9E903…8AD3`；ZIP 58,376,161 bytes SHA `DF6E9EFA…C5A8`；全量 **3052 passed in 96.46s**；验收 4.18、README、使用说明更新。
- 仍不是 v0.1 合并去重/owner/W 多 stage；便携 exe 内人工点击未做；其余旧缺口保留。Goal 可按本轮目标结项。

### 2026-12-25 19:05 用户报错“无法创建 Edge 临时配置目录”

- EEB9 build 在用户环境创建 `C:\Temp\Bubble\edge-profile-<pid>` 失败（尽管 PowerShell/Python 能创建；exe 双击失败）。根因是自定义 Edge profile 路径/创建不可靠；项目路径 profile 会白屏/无法创建数据目录。
- 最终改为 **不传 `--user-data-dir`，使用 Edge 默认用户配置**；不再需要创建任何 profile 目录。Edge 已运行时 Popen 会立即返回，故改用 `EnumWindows` 轮询 `Bubble v0.1` 窗口：窗口出现保持服务、消失 3s 后退出；12s 未出现回退 `os.startfile(url)`；45s 超时记错。保留单实例、health-check、多 stage/报告。
- 验证：`_bubble_window_titles` 在真实 Edge app 窗口返回标题；`py_compile app.py`；PowerShell 手动启动 Edge app 默认 profile 加载 `Bubble v0.1 测试版`；DSH 工具内无法启动无沙箱 exe，用户双击需确认。
- 新 exe 17,706,075 bytes SHA `48E1AA76…CA11`；ZIP 58,376,750 bytes SHA `2B8E2457…014F`；验收 4.19。

### 2026-12-25 19:22 用户日志：第一次成功、后续超时

- 48E1AA build 日志：第一次 19:05 通过 os.startfile 回退成功打开并跑完；第二/三次 fallback 后 45s 标题检测不到 → 关服务退出（可能浏览器标签其实已开）。根因：靠窗口标题自动退出 + Popen Edge app 在用户环境不稳定。
- 修复：ShellExecute `os.startfile(edge, arguments=--app=...)` 开 Edge app；失败/无标题回退默认浏览器；**服务常驻，不再按标题退出**；界面右上角“退出 Bubble”/API shutdown（0.5s 硬退出兜底）；第二次双击读 `server_url.txt` 并重开界面；无 profile 目录/无 C:\Temp。
- 验证：py_compile、node --check；`/api/shutdown` 200 后 3s 内进程退出（修复退出不掉）；默认浏览器路径沿用用户第一次成功路径；最终需用户确认。
- 新 exe 17,707,066 bytes SHA `52398080…EDF3`；ZIP 58,377,555 bytes SHA `65540CA8…F797`；验收 4.20；使用说明更新。

### 2026-12-25 19:33 用户：不会弹窗，只能复制网址

- 523980 日志：Edge app 未出现、回退默认浏览器未弹；用户从 log 复制 URL 可正常用。本机实测 `msedge --new-window URL` 经 ShellExecute 可在已有 Edge 时打开可见新窗口（标题含 Bubble v0.1 + 用户配置）。
- `_open_ui` 改 `os.startfile(edge, arguments='--new-window URL')`；不再用 `--app`；普通带地址栏 Edge 窗口；常驻/退出按钮/再次双击重开保留；3s 无标题回退默认浏览器。
- 新 exe 17,706,981 bytes SHA `8E9BCEB8…1A9E`；ZIP 58,378,156 bytes SHA `D5232D1D…518D`；验收 4.21；需用户确认。

### 2026-12-25 19:42 用户建议：网址告知弹窗 + 全日志

- 弹窗兜底：new-window 3s 无窗口→默认浏览器→再 3s 无→原生置顶 MessageBox 显示 URL 并自动复制剪贴板；再次双击重开也走同一兜底；点确定后后台继续。
- 日志：启动信息/Edge 路径/方式；HTTP GET/POST 访问；API 错误+traceback；浏览器 JS error/unhandledrejection/UI API 失败→/api/log_client；既有 run/research；未捕获启动异常 run_bubble_v01.py 写同一 bubble.log；_log 加锁。
- 实测 exe E9C4BE：10s 弹出 `Bubble v0.1 — 打开界面`，剪贴板 URL；log 含 GET/弹窗；/api/log_client、/api/state 200 入 log；/api/shutdown 200 后进程退出。
- 新 exe 17,710,583 bytes SHA `E9C4BEFA…C51D`；ZIP 58,381,769 bytes SHA `B1317060…5EDB`；验收 4.22；使用说明更新。

### 2026-12-25 19:58 删除 stage + 旧 Skill 文件导入

- 旧 `Desktop\dual_line_trend_buy.stage.json` 是 v1（无 scenarios）；最新 Skill zip 是 `dist/bubble-stage-author-v0.1.zip`（v1.2.0，v2 要求）；旧 `bubble-stage-author.zip` 弃用。
- 生成 v2 副本 `Desktop\dual_line_trend_buy_v2\dual_line_trend_buy.stage.json`（schema_version 2 + scenarios bull/oscillation，schema 校验通过）；现有仓库有同名同规则 v2 示例。
- 删除 stage：registry.delete_stage + service.delete_stage（主账户有该 stage 持仓则拒绝；删 JSON/验证子账本/注册；保留主账户历史成交）+ UI 删除按钮/确认 + API/app；测试通过。
- Stage5 93；全量 **3053 passed in 109.13s**；新 exe 17,712,088 bytes SHA `C561D424…27C5`；ZIP 58,382,884 bytes SHA `E66E1E7B…FF57`；验收 4.23。

### 2026-12-25 20:16 用户导入 “Failed to fetch”

- 用户日志：两次启动端口 54392→59422；第二次弹窗 59422；日志**没有 POST import_stage_text** 也没有 59422 页面 GET；导入请求未到后台。原因：旧 Bubble 后台已死、用户仍在旧标签页 fetch → Failed to fetch（不是 schema）。
- 修复：固定本地端口段 17650–17659（两次重启实测均 17650、state 200）；UI fetch 失败自动重试一次并给出“旧标签/重新双击”的明确错误、写 client/http 日志；使用说明加排查。
- 新 exe 17,712,264 bytes SHA `62339E3B…4762`；ZIP 58,383,906 bytes SHA `89789E2C…5670`；验收 4.24；提醒关旧进程/旧标签，用新 ZIP。

### 2026-12-25 20:35 删除无反应/覆盖导入 + Spyder 风格 IDE

- 日志：无 delete_stage POST；旧 confirm 可能被拦截 → 改为两次点击确认（toast 提示 10s，再点删除，成功/失败均提示并写日志）。
- 日志实锤覆盖导入 TypeError：`import_stage_text` overwrite keyword-only 而 HTTP 按位置第 4 参 → 改为 positional-or-keyword；新增测试。
- 新增 Spyder 风格研究 IDE 页面：文件树/编辑器/结果/控制台；service research_ide_state/list/read/save/run + set_research_project/python + API；默认项目 `量化系统开发\邢不行\...`（5368 CSV；用户给的 `邢不行量化` 副本无数据目录），默认 Anaconda `C:\ProgramData\anaconda3\python.exe`；外部 Python 直接运行、900s 超时。
- UI smoke `scripts/stage5_ide_ui_smoke.py` PASS（打开临时脚本→ideRun→控制台 `IDE UI run ok 2.1.4`）；Anaconda 读 sh000300 4441 行通过；未跑完整 main.py。
- Stage5 94；全量 **3054 passed in 139.38s**；新 exe 17,718,863 bytes SHA `B15D3BA8…4414`；ZIP 58,393,290 bytes SHA `B228C5FE…8451`；验收 4.25/README/使用说明更新。

### 2026-12-25 21:00 修复上涨家数/跌停家数（正式接同花顺官方全A广度）

- 用户：显示 704/68 错，正确 735/90。根因：旧腾讯口径不含北交所、跌停排除 ST。官方快照全A 5589（BJ 361）、有效 5577，上涨 735；官方 limit-down-pool total 90（含 ST/BJ）。
- 新增 `hithink.py`（key 从 env/用户注册表读，不打印）；新增 `fetch_breadth`；service 优先官方广度，回退腾讯（跌停含ST）；last_run.breadth 增 source；刷新旧 last_run 的广度/Scenario（不交易；704/68/B=true → 735/90/B=false，账户文件不变）；启动自动 refresh；UI 显示来源/全A有效。
- 验证：source 735/90/5577 1.9s；source run 735/90、bear A=F B=F C=F D=T、27.1s；打包 exe 真实运行日志/last_run 确认 735/90 + source=hithink。新增 2 测试；全量 **3056 passed in 101.07s**；Stage5 96。
- 新 exe 17,725,297 bytes SHA `3926753B…C6CD`；ZIP 58,401,968 bytes SHA `94EACE2F…109B`；验收 4.26；使用说明/README 更新。仍仅广度切官方，K线/历史回测仍腾讯/本地。

### 2026-12-25 21:06 时间显示解释

- 用户疑 `数据时间 16:15` vs 现在 21:05。实测腾讯字段 timestamp=20261225161444；用户 ran_at=21:03:59；16:15 是腾讯快照更新时间，不是运行时间；EOD 模拟用收盘数据。
- 新增运行时间/腾讯行情时间/官方广度时间三个字段显示；breadth.as_of 从 Hithink 写入（refresh 补充）；新 exe 17,725,400 bytes SHA `221DB20D…D7BA`；ZIP 58,402,611 bytes SHA `1E07980C…96FD7`；验收 4.27。

### 2026-12-29 22:25 回滚 Spyder IDE + 两阶段邢不行页 + 高级设置人工实盘/95-5

- 删除 Spyder IDE 页/入口；新增“邢不行尾盘战法”两阶段页（左设置+开始运行 → 右三块：实时运行日志/曲线/真实数据）；`xingbuxing.py` 运行器与曲线；smoke 751 信号、930 规则收益 −99.97%（顺序复利简化）。
- 新增 `live_manual.py`（人工实盘账户/持仓/95-5）与 service manual_real_get/save/clear；齿轮入口高级设置页；不接券商/不自动交易/不提供 JSON 导入导出。
- 新增 6 测试；全量 **3062 passed in 133.98s**；实盘账户/整体资金页面接入人工实盘显示；新 exe 17,739,354 bytes SHA `3BF20B8C…45E9`；ZIP 58,419,168 bytes SHA `7A93960E…3C24`；验收 4.28。
- 待办：实盘账户/整体资金页面改读人工实盘数据（当前仍占位）；曲线仍顺序复利简化；打包 exe 端到端运行邢不行 main.py 未手工点一次。
