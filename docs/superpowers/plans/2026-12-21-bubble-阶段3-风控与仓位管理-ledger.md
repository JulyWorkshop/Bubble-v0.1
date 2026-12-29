# SDD ledger — plan: C:/Users/July Workshop/Desktop/Target/Bubble V0.1/docs/superpowers/plans/2026-12-21-bubble-阶段3-风控与仓位管理.md

Spec: `docs/superpowers/specs/2026-12-21-bubble-阶段3-风控与仓位管理-design.md`（用户 2026-12-21「设计批准」；追加开发规则见 spec §十八）
Workspace: `C:/Users/July Workshop/Desktop/Target/Bubble V0.1`（非 git 仓库；无 commit/SHA/diff；所有改动只写本工作区）
执行方式：子代理模式（沿用此前阶段；每任务全新实现者 + 独立审查 + fix-loop）；非 git 故审查直接读文件/报告；版本记录写本 ledger。
基线：阶段 2 完成，`python -m pytest -q -W error tests` 用项目 Python 3.13.14 复跑 **902 passed**（默认 PATH 的 python 3.14 没有 pytest；项目解释器：`C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe`）。
当前阶段：**阶段 3 实现、独立审查/修复、真实缓存验证、文档与最终全量测试均已完成；待用户验收/决定下一步（当前仅 CLI/后端，无 UI）**。
开始记录时间：2026-12-21 ~18:xx Asia/Shanghai。

## 用户追加的开发规定（spec §十八）

1. 当前开发阶段以 CLI/纯函数/文件账本/离线测试为主；最终 exe 界面留到 exe 阶段，不提前设计界面。
2. 开发前/开发中先在 GitHub 找可借鉴项目；能复用/借鉴就不从 0 自研，除非确实没有合适方案；调研记录入计划/台账（链接、许可证、可借鉴点、是否采用及原因）。
3. 不破坏已批准口径；若调研发现需改口径，先问用户；不引入未经确认外部依赖。
4. 用户「开始」后再按 writing-plans → 子代理实施；不跳过计划/审查。

## GitHub 调研（2026-12-21，已完成；详见 phase3-briefs）

- `github-research-portfolio.md`：无 drop-in 的永久组合/阈值带/月供/整手/T+1 成品。参考：
  - `YangyangX3/permanent-portfolio-tracker`（MIT，4★，HEAD dda848d）：0.15/0.35 严格越界、新钱缺口思路 → **借思路/结构，不复制代码**；我们用宽类（股票=510880+510300）、现金目标额地板、12 月计数、整手。
  - `Miaomao27/permanent-portfolio-backtest`（MIT，0★）：仅参考波段/成本/对照实验；资产口径不同（指数+固定3%债+AU.SHF+2%现金），不引用其收益。
  - `mbk-dev/okama`（MIT，288★）：事件 reason、period+deviation API 形状参考，不引依赖。
  - `sarvjeets/lakshmi`（MIT，150★）：5/25 波段参考；`pmorissette/bt`（MIT）目标→触发→执行拆分参考；不引依赖。
  - TWR 无可直接复用宽松许可实现：自研日链接公式 `r_t=E_t/(E_{t-1}+C_t)-1`；公式/测试参考 Portfolio Performance `ClientIndex`/`PerformanceIndex`；`benjamin-di/portfolio-twr`（MIT，HEAD 13a5473）可小步适配 `_chain_returns`/`xnpv`/`xirr` 及测试，若改编必须保留版权/许可声明；`hoostus/portfolio-returns` 实际 Parity 7.0.0 且 TWR 未实现 → 拒绝代码。
  - 无许可仓库（kapokheaven19-cpu、HlllMan）不复制代码。
- `github-research-risk.md`：无 drop-in 黑天鹅 overlay/状态机。参考：
  - `pst-group/pysystemtrade`（GPL-3.0）`risk_overlay.py`：多度量乘数取 min 的风险预算思想；**只借公式/思想，不复制代码**；本项目按 §9 二值状态机自建。
  - `freqtrade/freqtrade`（GPL-3.0）`max_drawdown_protection.py`：锁定/冷却/只禁新开仓的语义参考；不复制代码；不适用其按已平仓交易回撤。
  - `bt`（MIT）条件门控、`quantstats`（Apache-2.0）指标名/回撤定义 → 借定义/名称，不引依赖。
  - 建议验证：按条件统计触发日期/命中、episode 级误触发/漏触发、clear_only 对照、4 压力年 + 全期、样本内限制；阈值候选按 §9.3 网格校准，**未跑前不宣称有效**。
- `github-research-accounting.md`：TWR/IRR 公式与测试模式可借；A股规则/账本自建（RQAlpha 非商业许可且聚合 T+1；QLib 无显式 T+1；不引依赖）；成本沿用 `cost.py` DEFAULT_PARAMS（含 ETF 卖出印花税保守）；参考组合分钟日切分/首日入金/年化边界；`portfolio-twr` MIT 仅可能的代码适配对象。
- Ruling: GitHub 调研结论 = **无任何可以直接落地本阶段的完整库**；采用"自研薄层 + 借鉴公式/结构/指标名/测试模式"，不新增依赖；不复制 GPL/无许可代码；如小段改编 MIT（portfolio-twr），Task 4 加 THIRD_PARTY_NOTICES/源码版权声明并在报告注明。

## 裁定（Rulings）

- Ruling: 工作区非 git，无 commit/SHA/diff；版本记录写本 ledger；审查直接读文件+报告+测试证据；不做 git init/commit/push。
- Ruling: 最终 exe 口径 = 5% 主动+95% 永久；整体目标 510880 12.5 / 510300 7.5 / 主动 5 / 511010 25 / 518880 25 / 现金 25；核心内部权重自动派生（除以 95%）；exe 首页显示整体，不显示 13.1579% 当用户口径。
- Ruling: 月供 5000 按 95/5：核心 4750、主动仓现金桶 250；主动 250 不自动注入旧 paper 账本（防破坏阶段2初始资金/晋级口径）；主动账本由现金桶/另行初始资金建立；总览只读合并、告警，不跨账户自动交易。
- Ruling: 511010（5年国债ETF）取代 511090+511260；518880 取代 518850；全部回测/模拟/实盘同标的；放弃30年久期与利率信号（用户 2C/3A 追加）。
- Ruling: 永久组合核心与主动仓独立；核心边界 15–35%（核心内部宽类目标 21.0526/26.3158/26.3158/26.3158）；具体执行以设计 §3.2/§10 为准，若与 plan 有冲突以 spec 为权威。
- Ruling: 真实历史回测/抓数需要 baostock 网络（设计阶段多次探测时好时坏；2014–2025 ETF/index 尚未落盘缓存）；若真实数据不可得，Task 8 如实记录阻塞，不以合成数据冒充真实报告；不新增 Tushare/Python依赖。
- Ruling: 任务并行波次（写范围互不重叠）：Wave1 T1 risk + T2 fund_data + T3 permanent core；Wave2 T4 permanent CLI/backtest + T6 paper risk + T7 risk_study；Wave3 T5 household；Wave4 T8 real data/report/docs。实现者不改其他任务 owner 文件；controller 更新 ledger/briefs/review 调度。
- Ruling: 由于非 git 且并行，任务审查用"文件+报告+测试"；reviewer 必须验证 spec 覆盖和代码质量，Critical/Important 进 fix-loop（≤5 轮），minor 记 ledger。
- Ruling: plan 中 `PermanentConfig.initial_capital` 作为实例配置，init/backtest 可由 config 模板 replace；纯 step 用 `is_first_day` 记录 initial cashflow、不重复加现金；现金收益在日初对 prior cash 计息（`cash *= 1+cash_yield_rate`）。
- Ruling: TWR 公式按会计调研：`r_t = E_t/(E_{t-1}+C_t)-1`（`C_t` 为当日开盘入金/初始资金；`E_{-1}=0`；零资本日跳过）；TWR 回撤与权益回撤分开；365 自然日年化。
- Ruling: Task 8 的 validation report 是核心交付之一；阈值未真实校准前用"候选默认"，不宣称规则已验证；风险 overlay 用 510300 市场暴露代理并披露局限（非个股、跌停排队、样本内）。

## 开工前冲突扫描（preflight）

| 任务对 | 共享接口/文件 | 结果 |
|---|---|---|
| T1 ↔ T6/T7 | `RiskConfig` / `compute_risk_frame` / `advance_risk_state` / `risk_reduce_target` / config schema | T1 锁接口；T6/T7 只消费，不改 risk.py |
| T2 ↔ T4/T8 | `fetch_etf_qfq_baostock` 返回列/缓存路径、`CashYield` | T2 锁接口；T4 消费，T8 调 CLI/函数 |
| T3 ↔ T4/T5 | `PermanentConfig`/`PermanentState`/`DayData`/`step_permanent_day`、CSV 列 | T3 锁；T4 追加 IO/CLI 不改纯函数语义；T5 只读 permanent 账本 |
| T4 ↔ T5 | permanent ledger 文件（portfolio.json/equity.csv/state.json） | T4 完成后实现 T5；T5 只读、不写 permanent |
| T1 ↔ T6 | `book.json` optional risk、`state.json` optional risk、pending_order optional shares | T6 只可选扩展；旧键集/旧子命令/旧行为保持；T6 不改 T1 |
| T4/T6/T7 并行 | 写范围 | T4 bubble/permanent.py + 2 tests；T6 bubble/paper.py + test_risk_paper；T7 bubble/risk_study.py + test；互不重叠 |
| T8 ↔ 全部 | 调用已实现模块；写 docs/report/runbook + cache | 等 Wave 2/3 完成；若遇代码缺陷交 controller 路由实现者，不静默改产品代码 |
| 全部 ↔ 既有基线 | 902 tests / 受保护 6 模块 / sources.py 既有 ETF 行为 | 不动既有测试断言；T2 新模块不改 sources；T6 旧行为默认不变 |

## 进度

- 计划完成：plan + ledger 已写；待派实现者。
- GitHub 调研：complete（3 份报告在 phase3-briefs/；task-1/2/3 completed）。
- 预检：完成。

### Wave 1（Task 1/2/3，并行）

- **Task 1（risk.py + config/risk_rules.json + test_risk.py）**：impl-risk 完成；新增 303 测试（`-W error` 303 passed），全量在 Task1/2/3 完成后 **1530 passed**。独立 review-task1 结论 **Approved**（Critical 0 / Important 0）。Ruling: `trigger_reasons` 仅列实际命中的最高档位指标（clear 日只列 clear 命中），Task6/7 如需全命中自行由指标+阈值计算；`advance_risk_state` 预热 insufficient 起始、clear 不因仅 reduce 命中降级、恢复需连续 `recovery_days` 个 raw normal+close>MA（`recovery_ok`）；`risk_reduce_target=floor(shares*(1-f)/100)*100`。Deferred minors：超大整数配置/`risk_reduce_target` 的 `float()` 可能抛 OverflowError 而非 ValueError；`ma_window=1` 会导致无法恢复；报告 `index_code` 空白说明不准；`trigger_reasons` 需 Lead 知悉（已裁定）。不阻塞。
- **Task 2（fund_data.py + test_fund_data.py）**：impl-funddata 完成；130 测试，`-W error` 130 passed；全量 1530 passed（含并发）。独立 review-task2 结论 **Needs fixes**（Critical 0 / Important 3）：
  1) baostock 分页 `ResultData.next()` 失败被吞、错误码仍 0，未触发重试（真实 2733 行跨 2000 分页）；
  2) 7 天缓存覆盖容忍使正常的次日运行命中旧缓存、漏掉新目标日；应要求精确端点覆盖（Task4/Task8 用指数交易日端点）；
  3) CashYield 的 as-of 口径 + min/max 检查会接受稀疏文件（两行覆盖十年），Task4 必须逐日覆盖否则 fallback 且标注。
  已派 fix round 1（允许改 fund_data.py/test_fund_data.py/task-2-report.md）；待 scoped re-review。Task 2 报告约定：`--source cache` 严格离线需 Task4 预检缓存；缓存不合并分段；`prev_close` 可 NaN；load 不补；ETF 数据无 `is_st`/`adjust_available`（brief 11 列优先于 spec 措辞）；这些由 Task4 处理/披露。
- **Task 3（permanent.py 纯核心 + config + test_permanent.py）**：impl-perm-core 完成；195 测试，`-W error` 195 passed；全量 1530 passed。独立 review-task3 结论 **Approved**（Critical 0 / Important 0）；文件末尾留 Task4 追加标记。Core 契约：`initial_capital` 是**核心级**（95%）金额，由 Task4 预置到 `state.cash`，纯 step 首日只记录 `initial` 现金流、不重复加钱并在首日校验；`orders` 仅来自完整再平衡（8 列，shares=实际成交，planned 在事件中）；`cashflows.csv` 列用 `date,kind,amount`；额外事件 `cash_yield`/`initial`/`trade_skipped` 可保留；`monthly_total=0` 且 `is_contribution_day=True` 时不投入——Task4 固定本金分支应传 `is_contribution_day=False`（仅首日 `is_first_day` 投初始资金）；利息按日初对前一日现金计（已同步 spec §10.6）。Ruling: 采用上述口径；`cashflows.csv` 头 `date,kind,amount` 同步 design；额外事件保留。Deferred minors：`total_targets` 可变 dict、bool 强转、band 浮点无 epsilon（默认 weight 精确、测试用 1.0 价）、未来日期 lot 不报错、部分顺序测试缺口；不阻塞。
- **Wave 1 全量**：项目解释器 `-m pytest -q -W error tests` → **1530 passed**（902 既有 + Task1 303 + Task2 130 + Task3 195；并发完成后测）。受保护 6 模块/既有测试/source 既有断言未改。
- **Task 2 fix round 1**：impl-funddata 修完 3 Important（分页失败检测+重试；缓存精确端点；CashYield file 精确日期+Task4 逐日校验/fallback 交接），新增 14 测试 → 144 passed；全量 **1544 passed**；真实 4/4 ETF 全历史通过（后由 controller 预取缓存）。scoped re-review 结论 **Approved**（3/3 ADDRESSED，无新 Critical/Important；Task4 接线待验收）。
- **下一步**：Wave 2 已派 Task6（paper 风控接入，impl-paper-risk）、Task7（risk_study，impl-risk-study）、Task4（permanent ledger/CLI/backtest，impl-perm-cli）；Task5 待 Task4；真实缓存已由 controller 预取到 data/cache/etf_bs（4只）+ data/cache/index/sh000001（2733行，2014-01-02..2025-03-31）。

### Wave 2/3（Task 6/7/4/5）

- **Task 6（paper 风控接入）**：impl-paper-risk 完成；新增 45 测试；全量当时 1589 passed。review-task6 **Approved**（C0/I0）。Rulings: `risk_block_buy` 仅在无风控本会生成买单时写（latch 已压住不写）；风险卖单触发日 latch 依阶段2原规则可同日解除；reduce 目标进入时固定，owner/盘中止损清仓时目标归 0；新增风控事件附加键仅启用时出现；无风控旧行为/键集/CLI 不变。Deferred minors：无 `promote_book` 全流程断言（probe 可过；FIFO/status 覆盖）；`pending_order.shares>state.shares` 在 T+1 早退时未报错；shares 可被非 risk_reduce 卖单接受；相对 `--risk-config` 路径测试缺口。均不阻塞。
- **Task 7（risk_study）**：impl-risk-study 首版 73 测试；真实 cache 发现默认阈值效果差（buy_hold +28.24%/-45.37%；reduce_clear -17.12%/-50.83%/成本20,459.71/41 episodes/whisaw 标28；clear_only -20.37%/-51.00%）。review-task7 **Needs fixes**（C0/I2）：whipsaw 重复计入 reduce→clear 升级（真值22非28）；missed drawdown 仅 ATH 水下周期（0/2 不充分）。fix round 1：whipsaw 按 mode 跳过已行动升级（reduce_clear 22；clear_only 10，口径见 notes）；新增 ZigZag/摆动 15% 漏触发（8 摆动；RC missed 0/8；clear_only 2/8：2022、2023-24）；起始状态沿用 2014 预热（2015 首 8 个交易日 2015-01-05~01-14 空仓，1/15 才买回，continuing_from_prior_data）；2025=57 交易日；notes/摘要补起始/部分年/两口径。scoped re-review **Approved**（2/2 ADDRESSED，无新 C/I；报告 6→8 已由 controller 修正）。Ruling: 起始沿用预热状态为连续策略口径，Task 8 必须披露；默认阈值未通过验证，不得宣称有效，Task 8 校准/结论见后。
- **Task 4（permanent ledger/CLI/backtest/TWR）**：impl-perm-cli 首版 74 测试；全量 1736；真实 cache 冒烟 main 期末813,320.55/TWR67.63%/年化5.17%/TWR MDD10.80%；fixed 172,723.29/72.72%/5.48%/12.60%；510300 基准29.99%。review-task4 **Needs fixes**（C0/I3）：①指数缺日被静默跳过；②起止覆盖用 7 日启发式（缺失头部可被接收/长假起点被拒/终点可被静默缩短）；③长假前最后交易日月末检查永久丢失。fix round 1：新增 ETF↔指数日期并集校验；指数起点前30日回看+真实边界判定（2025-01-28 长假起点可、missing-head 拒、end 需真实交易日）；新增 `unverified_tail` 补检（2025-01-27 第12月末→pending→02-05成交）；全量 **1787 passed**；真实 cache 数字不变；Tests 84（CLI63+backtest21）。scoped re-review 待结果。
- **Task 5（household 95/5 + 总览）**：impl-household 完成；34 测试；全量 1777 passed（Task4 fix 期间）；overview 主视图=5%主动+95%核心，整体目标25/25/25/25；active cash=250/月；主动账本只读。review-task5 **Needs fixes**（C0/I1）：`status` 缺 core↔household 95/5 比例告警（overview 有）。fix round 1 进行中；minor（overview 未显式展示 household error、initial capital>0 时主动初始5%未记、status 在核心未首跑时 up_to_date 等）记入报告/runbook。
- **真实缓存**：controller 已预取 4 ETF + sh000001 到 data/cache（2014-01-02..2025-03-31，2733行/只）；`data/derived/cash_yield.csv` 不存在（真实收益 fallback 1.5% 必须披露）；`data/portfolio` 仍为空。
- **Task 4 fix round 2 + 最终复查**：修复首起点缺口（ETF 取数下界提到请求起点/前一指数日；ETF↔指数并集校验从 requested start 起，覆盖 run/纯回测/high-level；小缺口/整月缺失硬失败；长假起点继续通过）；noop 字段、auto 缓存边界、CLI 尾部提示；新增 5 测试 → 89 定向 passed、全量 1794；真实 cache 数字不变。review-task4 scoped re-review **Approved**（残留 Important ADDRESSED；无新 C/I；仅 minor cache 首日边界/extra prior-day row 未校验，不阻塞）。
- **Task 5 fix round 1 + 最终复查**：抽出 `_contribution_audit` 供 overview/status 共用；status 增加 core↔household 95/5 告警、core contribution totals、core_not_run；overview 暴露 household unhandled errors；新增 2 测试（36 定向）。review-task5 scoped re-review **Approved**（I1 ADDRESSED；无新 C/I；余 minor 见报告）。
- **Task 6/7 最终复查**：Task 6 **Approved**（C0/I0，probe promote 可过）；Task 7 fix round 1 后 **Approved**（whipsaw 22/10；摆动漏触发两口径；起始/2025 注记）。无新 C/I。
- **Task 8（真实验证 + runbook）**：impl-validation 完成；按冻结代码重跑，全量 **1794 passed in 40.77s**；真实缓存回测 JSON 与首次 **SHA-256 一致**（main 813,320.55 / TWR 67.63% / 年化 5.17% / TWR MDD 10.80% / 权益 MDD 5.42% / 费用 1,914.02 / 198 成交 / 0 再平衡；fixed 172,723.29 / 72.72% / 5.48% / 12.60% / 12.60% / 460.60 / 1 次再平衡；510300 基准 29.99% / 28.82%）；默认 risk_study JSON 与首次 **SHA-256 一致**；临时真账本+household 冒烟 813,320.55+30,750=844,070.55、95/5 一致（真实 data/portfolio 未创建）。交付 `docs/stage3-validation-report.md`、`docs/stage3-runbook.md`、`task-8-report.md`、`validation-artifacts/`（22 文件，约 9.8 MiB）。
- **风险验证裁定（Task 8 真实结果）**：默认候选未通过；10 profile × 2 mode = 20 候选，**0 个**通过预注册门槛；20/20 全期 MDD 深于 buy_hold（-46.33%~-56.47%）；19/20 费用 >10,000；P4-tail-only clear_only 略接近但 MDD 仍深 0.96pp、压力年 2/4、ATH 漏 1/2、摆动漏 3/8；P6-rec10 收益高但 MDD -51.78%/-52.25%、成本 19,885.75/13,296.91、路径敏感（仅 recovery_days 5→10 翻转约 61pp），不能采为校准结果。**裁定：不默认启用风控 overlay；`config/risk_rules.json` 保持未验证候选默认值不变；如用户知情启用，仅属未验证保护性试验，不得称已验证。** 已同步：设计 §9.7/§14.13/新增 §十九；runbook/report 按此表述；Task 8 文档中“设计 §14.13 仍要求统一启用”的引用已由 controller 更新为现行裁定。
- **最终文档复查（final-review-docs）**：头号数字/哈希/网格/风险口径/边界均核对一致；指出 ledger 未收尾 + 报告缺年度/压力年四类权重。已补：ledger 本节；validation report §4.2 新增年度/压力年四类平均权重表（来自已哈希 JSON）。设计/说明已一致，无待改数字。
- **最终测试/收尾（controller 独立复跑）**：`-m pytest -q -W error tests` → **1794 passed in 50.34s**（2026-12-21，项目 Python 3.13.14；0 failed）；`permanent/household/risk_study --help` exit 0；`data/portfolio`、`data/paper`、`data/derived/breadth_online.csv`、`data/derived/cash_yield.csv` 均不存在；真实缓存 `data/cache/etf_bs` 四只 + `data/cache/index/sh000001` 存在；受保护 6 模块/既有 902 测试断言未改。
- **未做/待用户**：真实 `data/portfolio` 建账与每日运行、真实 paper 风控、真实余额宝收益序列、持续 5 日无人值守/WorkBuddy 自动化、联网刷新 2025-04 后数据、阶段 4/5（AI 公式/复盘/财报/GUI/exe/实盘）与界面设计；条件 D 回测验证仍未做。是否/如何启用未验证的风控 overlay 需用户知情决定；下一步是否进入阶段 4 或先为风控做样本外/跨标的验证，由用户决定。
