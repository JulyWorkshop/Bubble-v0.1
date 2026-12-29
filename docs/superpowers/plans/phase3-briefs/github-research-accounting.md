# GitHub 复用调研：永久组合账本、TWR/IRR 与 A 股撮合

- 日期：2026-12-21。范围：`docs/superpowers/specs/2026-12-21-bubble-阶段3-风控与仓位管理-design.md` §10；只读公开 GitHub。
- 约束：纯 Python、JSON/CSV 账本、CLI、**不增加依赖**；不修改产品代码、不安装/运行候选项目。基线为现有 `bubble/portfolio.py`、`bubble/paper.py`、`bubble/cost.py`。
- 标注：**[观察]** 来自本次 API 元数据、浅克隆源码/许可证/测试；**[推断]** 是本报告的建议、公式映射或测试设计，未在候选仓库直接找到成品。候选代码未实际执行，兼容性需实现前验证。

## 1. 范围与检索

**[观察]** 六次 GitHub repository 搜索（2026-12-21，星数为当时快照）：

| 查询 | 结果数 | 用途 |
|---|---:|---|
| `time weighted return portfolio language:Python` | 5 | 找到 `benjamin-di/portfolio-twr`；其余多为 0–1 星个人项目 |
| `money weighted return IRR portfolio language:Python` | 0 | 无直接命中 |
| `A股 回测 T+1 涨跌停 language:Python` | 8 | 找到 `whenshining/astock-agent` 等小型项目 |
| `"time-weighted return" in:readme language:Python stars:>10` | 8 | 找到 `hoostus/portfolio-returns` |
| `"modified dietz" in:readme language:Python stars:>5` | 4 | 无更合适候选 |
| `A股 回测 stars:>100 language:Python` | 18 | 检查成熟 A 股项目；未发现更适合本范围的轻量账本 |

另用 4 次 repo 元数据 API 核对主候选；候选 6 个仓库 + 1 个完整性抽查仓库用 `git clone --depth 1` 做只读检查（未用 contents/raw API）。无 API 失败。主候选均为公开仓库；检索覆盖面有限，**不宣称“不存在其他实现”**。

## 2. 候选仓库

| 仓库 | stars / 许可 | 维护（截至 2026-12-21） | 核对到的相关文件/函数 | 结论 |
|---|---|---|---|---|
| [portfolio-performance/portfolio](https://github.com/portfolio-performance/portfolio) | 4,216 / **EPL-1.0** | 活跃，最新提交 `f478732`，2026-12-21 | `snapshot/ClientIndex.java` 的 TWR 链接；`math/IRR.java`；`PerformanceIndex.java`；含 `PerformanceIndexTest` 等测试 | 公式与边界口径的**权威参考**；Java/桌面应用，不能作为 Python 依赖，不复制代码 |
| [benjamin-di/portfolio-twr](https://github.com/benjamin-di/portfolio-twr) | 0 / **MIT** | 2026-11-29 发布 0.2.0（`13a5473`），单人新项目，未见归档 | `twr.py` 的 `_chain_returns`/`linked_twr`；`xirr.py` 的 `xnpv`/`xirr`；`dietz.py`；`tests/test_twr.py`、`test_xirr.py`；零运行时依赖，Python ≥3.11 | **最值得小步适配**：MIT、纯标准库、公式和测试直接可用；需替换交易日历并做独立验证 |
| [hoostus/portfolio-returns](https://github.com/hoostus/portfolio-returns) | 42 / GitHub 标 `NOASSERTION`，实际 **Parity 7.0.0** | 2022-08-28（`20b30ee`），陈旧 | README 明确写 **“Time-weighted returns are not implemented”**；有 `irr.py`、`cashflows.py`、`test_cashflows.py` | **拒绝复用**：强 copyleft 许可，且核心 TWR 功能并未实现 |
| [ricequant/rqalpha](https://github.com/ricequant/rqalpha) | 6,941 / GitHub 标 `NOASSERTION`，根 `LICENSE` 为**非商业 Apache-2.0、商业需米筐授权** | 活跃，`4384c20`，2026-12-10 | `position_model.py` 的 `StockPosition` T+1；`portfolio/position.py` 的 `before_trading`；`matcher/bar_matcher.py`；`matcher/base.py`；`utils/price_limits.py`；`deciders.py`；相关单测 | A 股规则/测试的**参考实现**；事件驱动框架重、许可不适合商业借用；不集成、不复制 |
| [microsoft/qlib](https://github.com/microsoft/qlib) | 51,269 / **MIT** | 活跃，`8a16503`，2026-12-07 | `qlib/backtest/exchange.py` 的限价/停牌/整手/费用；`account.py`、`position.py` | 依赖与架构远超本范围；检查到的 `Exchange`/`Position` 无显式 T+1 可卖门控，**不采用** |
| [whenshining/astock-agent](https://github.com/whenshining/astock-agent) | 1 / **MIT** | 2026-09-20（`87f7761`），低成熟度 | `app/backtest/engine.py`：`_is_limit_up_open`、`_is_limit_down`、`simulate` 的 T+1 与 100 股取整；`requirements.txt` 注释声明无运行时依赖 | 轻量、可读；单持仓模型，规则口径与本 spec 不同；仅作边界测试/实现参考，不整体引入 |

**[观察] 检索噪声**：`27dream/mx-backtest`（2 星、MIT）README 声称事件引擎/测试，但浅克隆树只有 5 个源文件，`__init__.py` 还导入了树中不存在的 `engine`/`broker`/`strategy`/`metrics`。低星仓库须先核实完整性。

## 3. 推荐

### (a) TWR / IRR：月度定投、固定本金对照

**[推断] 采用“日频估值 + 外部现金流切分”的精确 TWR；不要用期末权益/累计投入，也不要用 `E_t/E_{t-1}-1` 直接连乘。**

记 t 为指数交易日；`E_t` 为 t 日收盘权益（现金 + 持仓收盘市值）；`C_t` 为 t 日**开盘**记入的外部投入（`initial`/`contribution`，只来自 `cashflows.csv`，不含买卖、费用、分红再投和现金利息）；`E_{t-1}` 为上一处理日收盘权益。首日前取 `E_{-1}=0`，把 `initial_capital` 只在首日作为 `C` 计一次：

```text
r_t = E_t / (E_{t-1} + C_t) - 1        (当 E_{t-1} + C_t > 0；否则跳过该日)
TWR = Π(1 + r_t) - 1
TWR 年化 = (1 + TWR)^(365 / 区间自然日数) - 1
```

**[观察]** 这与 Portfolio Performance 的日链接完全同构：`ClientIndex.java` 第 85–89 行用 `delta = (thisValuation + outboundTransferals) / (valuation + inboundTransferals) - 1`，再 `accumulated = (1 + 前值) × (1 + delta) - 1`；`PerformanceIndex.java` 第 200–205 行以 `365d / 天数` 年化。它把流入加进期初分母、流出加进期末分子，正好对应本 spec 的“开盘入金”；我们无提现，可省去 outbound 项。它按自然日迭代，本 spec 应按**指数交易日**迭代（非交易日不作收益段）。

- **首日与零资本**：`start_date` 即建仓日，首日 `r = E_first / C_first - 1`，首日盈亏应计入；不要把 `initial` 同时放进 `E_{-1}` 和 `C_first`。首次入金前 `E+C=0` 的日跳过，待有正资本才开始 `TWR` 链。若将来支持“已有存量权益”，应改用起始开盘权益作为 `E_ref` 并明确不再把该权益归入首日 `C`。
- **年化边界**：`区间自然日数 <= 0`（同日）不得除零，应不年化/报错；短窗年化会剧烈放大，须在报告标注（`portfolio-twr` 的 `period_mwr` 与 README 对 `<30` 天不年化，可作实现参考）。
- **时点必须锁定**：若首日入金 100、收盘 100（`r=0`），次日开盘再入 100、全仓当日涨 10% 至 220，则 `r_2=220/(100+100)-1=10%`；若误按**日终**入金，会算成 `(220-100)/100-1=120%`。第三日无入金、跌 10% 至 198：`r_3=-10%`，`TWR=(1.10×0.90)-1=-1%`，而 `198/100-1=98%` 是错误对照。把该向量写成单测。
- **回撤**：用 `W_t=Π_{s≤t}(1+r_s)`、`W_{-1}=1` 计算 TWR 最大回撤并优先报告；账户权益 `E_t` 的回撤另行报告。入金会抬高 `E_t` 却不会改变 `W`，两条回撤不同是预期，不是 bug。
- **对照**：固定本金 100,000 无定投必须另跑同规则分支，报告总收益、年化、最大回撤、波动、费用/再平衡次数；不要拿定投版期末权益去和 100,000 直接比。
- **代码适配（MIT，保留版权/许可声明）**：`portfolio-twr` 的 `_chain_returns()`（`twr.py` 31–45）可借鉴“利润/期初资本 → 连乘”；`linked_twr()`（57–134）可借鉴“日数据完整、P&L 对账、非有限值/负资本拒绝”；`xnpv`/`xirr`（`xirr.py` 17–84）可直接改为小型本地实现。映射到本项目时令 `basis = E_{t-1}+C_t`、`pnl = E_t - basis`。**不要原样调用 `linked_twr`**：其 `weekday_sessions` 只认周一至周五，不是 A 股日历；其分组归因和 `monthly_returns` 也不是本阶段必需。`dietz.py` 显式假设**日终**外部流（`modified_dietz` 注释），与本 spec 开盘入金不符，不能把其 `opening/closing/flows` 直接套用。
- **IRR（可选的资金加权补充）**：流入为投资者现金流出（负号），期末权益为流入（正号）：`Σ CF_i / (1+r)^((d_i-d_0)/365) = 0`，其中 `CF = [-C_d..., +E_T]`。用 `portfolio-twr` 的 `xnpv`/`xirr`：Newton + 动态扩上界二分；覆盖“全同号返回 None”“短期高年化仍收敛”“中间入金”三类测试。它只作补充，主口径仍是 TWR + 固定本金对照；不要用 IRR 替代 TWR 评价策略。`TWR` 假设收益滚动再投，`IRR` 假设现金流按 IRR 再投，报告需注明差异。
- **贡献感知再平衡**：**[观察]** 在本轮检索与抽读中，没有找到能直接复用、许可合适、且实现“贡献日按现金目标投入 + 整手 + 月末越界等待 12 个月 + 次日开盘再平衡”的成品。现有 `portfolio.py` 仅处理固定初始资金/日历再平衡/整手/先卖后买与买入缩放，没有外部现金流、现金目标、lot T+1、pending 或失败重试。**[推断]** 该状态机按 spec 自建是合理的，复用的是上面的日收益公式、已有整手/目标股数写法（`portfolio.py` 236–467）和下述测试模式，而不是引入框架。

### (b) A 股撮合、账本、成本：借规则语义，不借引擎

- **T+1 设计选择**：**[观察]** RQAlpha 不是 lot 级 FIFO：`StockPosition.apply_trade` 对当日开仓累加 `_non_closable`，`closable = quantity - 在途卖单冻结 - _non_closable`；下一交易日 `Position.before_trading` 把 `_non_closable` 归零（`position_model.py` 61、118–124、173–180；`portfolio/position.py` 244–248）。**[推断]** 这足以做“今日买入不可卖”，但不能满足本 spec 的 `lots[{buy_date, shares, cost}]` 与 FIFO 对账。建议以 lot 为主状态，额外维护并断言“可卖总量 = Σ`buy_date < today` 的剩余 lot”；不要把 RQAlpha 的聚合计数器直接当账本。另需测：**卖出失败不得假设回款到账、不得用预计卖出款买入；当日买入 lot 不参与当日卖单**。
- **涨跌停/停牌**：**[观察]** RQAlpha 用数据给出的 `limit_up/limit_down` 加 `tick_size` 容差（`utils/price_limits.py` 10–36），`DefaultBarMatcher` 对触及涨跌停的买卖单拒绝，并在成交量 0 时撤单（`matcher/base.py` 197–216；`bar_matcher.py` 85–110）。QLib 则以 `$change >= limit_threshold` / `$change <= -limit_threshold` 给整日 `limit_buy/limit_sell` 打标，以 `$close` 为 NaN/缺行视作停牌（`exchange.py` 273–292、378–402）。**[推断]** 两者都不能直接套：本 spec 要 9.7% 主板 ETF 阈值、`volume<=0/NaN` 或 `tradestatus=0` 为停牌，而**缺行是硬失败**，不能学 QLib 把缺行静默归入停牌；也不要引入 RQAlpha 的 tick 容差，否则与 `paper.py` 的严格 `< prev_close*(1+9.7%)` / `> prev_close*(1-9.7%)` 不一致。保留现有严格边界并加“边界值/略内/略外”测试。
- **QLib 的复权与整手警告**：**[观察]** `exchange.py` 227–228 明示 adjusted-price 模式不支持 `trade_unit`；其 `round_amount_by_trade_unit`（761–784）用复权 factor 调整股数。**[推断]** 本 spec 明确选用前复权价 + 100 份整手且“不另记分红拆分”，应把它作为受测的简化假设：测试 qfq 锚点漂移硬失败、除权日前后的贡献/再平衡、整手取整；不要把 QLib 的 factor 取整和 qfq 锚点混用，否则易重复调整。
- **成本**：**[观察]** 现有 `bubble/cost.py` 的 `trade_cost` 已分离佣金（含最低 5 元）、卖出印花税、双向过户费、滑点，比 QLib 的 `max(trade_val*rate, min_cost)` 单一 open/close 费率（`exchange.py` 859–952）和 RQAlpha 的股票/ETF 配置（`deciders.py` 71–118）更贴合本 spec 的保守口径。**[推断]** 保留 `cost.py` 与 `DEFAULT_PARAMS`，不引入候选费率；RQAlpha 的 ETF 测试甚至断言 ETF 印花税为 0，与本 spec “ETF 卖出也按保守税负”相反。可借 RQAlpha 的“按 order 累计最低佣金、分批成交不重复收最低费”思路（`CommissionMixin`，`deciders.py` 42–67）；本项目一笔委托至多一次成交，仍应测试最低佣金只收一次，以及计入成本后现金不低于现金目标。
- **整手与现金目标**：**[观察]** `paper.py` 的 `_buy_cost` 只保证“含费现金不为负”；`astock-agent` 用 `int(预算/开盘价/100)*100` 后扣费、不够再减一手；RQAlpha 的资金不足裁剪（`matcher/base.py` 100–168）比本 spec 的“扣费后仍须 ≥ 目标现金”更宽。**[推断]** 这些只能作为“最大可负担整手 + 失败记录”的参考；贡献日/再平衡必须把 `target_cash` 作为硬下界，不能直接复用 `_buy_cost` 或按目标缺口 `floor` 后不管现金。卖出优先、买入按缺口降序、买不起一手跳过、失败后接受实际整手偏差，均按 spec 自建。
- **账本/数据模型**：**[观察]** 未发现可直接复用的“纯 Python + JSON/CSV + lot 级账本 + 幂等 CLI”项目；PP 是 Java 桌面应用，RQAlpha/QLib 是内存/事件驱动引擎。RQAlpha 将 `Position` 状态、撮合、费用 decider 分层的做法可借鉴。**[推断]** 文件布局/原子写/锁/错误事件沿用 `paper.py`（`_atomic_write_text`、`_acquire_book_lock`、`_append_run_error_event` 等）；不要为账本引入 Beancount/框架。**外部现金流只写 `cashflows.csv`，不能从现金余额倒推**（否则会把交易、费用、利息误当入金）。
- **公司行动不要双重记账**：**[观察]** RQAlpha 的 `StockPosition` 显式处理分红应收、拆股、红利税（`position_model.py` 147–359）；PP 也分别跟踪 dividend/tax/fee；QLib 用复权价并给出 trade-unit 警告。**[推断]** 本 spec 选 qfq + 锚点守卫，故**不引入**这些分红/拆股模块；测试重点改为“qfq 基准漂移 >1e-6 硬失败、不重复记分红、复权日前后的开盘价/前收/涨跌停判断”，而不是复刻它们的公司行动账务。

### (c) 测试与验证模式（标明来源）

**[观察] 可直接借用的测试思路**

- `portfolio-twr/tests/test_twr.py` 27–69：两日合成收益 `(1+11%)×(1-5%)-1=5.45%` 的几何链接；缺失 session 抛错；P&L 对账不符抛错；负/零资本、非有限值抛错；归因合计与总 TWR 对账。`test_xirr.py` 12–81：精确 10% 年化、期中入金、高短期年化需扩上界、无符号变化返回 `None`、期末流与零期末权益、非法区间。可改写为纯标准库断言，不需 pytest 之外的新依赖。
- `rqalpha/tests/unittest/test_mod/test_sys_simulation/test_matcher.py`：用 `FakePriceBoard`/`FakeDataProxy`/`FakeEnv`/`FakeAccount` 做无网络、无数据库的撮合单测；`test_etf_commission.py` 的 `test_etf_profile_selection_tax_and_missing_metadata`、`test_commission_state_handles_etf_profiles_and_preserves_stock_behavior` 展示按产品配置费用与“佣金状态跨批次”测试。只借测试组织，不借其许可代码/费率结论。

**[推断] 建议的验收测试矩阵（未在候选中找到现成套件）**

| 类别 | 必测用例 |
|---|---|
| TWR/入金 | 首日入金、首日盈亏、纯现金零收益、贡献日涨跌、连续贡献、末日贡献、定投中途无贡献期、零资本跳过；`TWR` 与固定本金分支、账户权益回撤、TWR 回撤分别核对 |
| IRR | 单笔一年 10%；期中入金；全同号/非法日期返回 `None`；`XNPV(解)≈0`；与 TWR 的差异有解释 |
| T+1/FIFO | 当日买当日卖被拒；次日可卖；部分卖出按 FIFO 取 lot；多 lot 同日买入；卖出失败不影响下一日或下月触发；不得预支未到账卖款 |
| 整手/现金 | 任何成交股数为 100 的倍数；目标股数向下取整；成本使可买手数减少；贡献/再平衡后现金 ≥ 目标现金；买不起一手跳过；初始/贡献/再平衡/卖出各路径现金不为负 |
| 停牌/涨跌停 | 严格 9.7% 边界的买/卖；略内与略外；`volume=0`、NaN、`tradestatus=0`；缺行/重复/NaN 硬失败而非静默停牌；未成交委托记 `expired`，不伪造成交 |
| 成本/对账 | 最低佣金一次；买入无印花税、卖出有；费用精确扣减；`Σ(E_t-E_{t-1}-C_t)=E_T-E_0-ΣC`（`E_0=0`）的账实核对；权益 = 现金 + 持仓市值；事件/订单/成交流水数量一致 |
| 幂等/原子性 | 同一交易日重复 `run` 字节不变；失败不写半截账本、不推进 `last_run_date`、恰好一条 error；首次补齐与后续 10 日上限；`ack-error`；`.lock` 并发/残留处理 |
| qfq/公司行动 | 锚点漂移 >1e-6 硬失败；首日无锚点初始化；新资产初始化；复权日前后估值/涨跌停/整手；不重复记分红，验证 qfq 价格连续性 |

### (d) 下一步深读顺序

1. **`benjamin-di/portfolio-twr`**：逐行复核 `twr.py`/`xirr.py` 及其测试（已读核心），把测试向量与 Portfolio Performance 对照；这是唯一建议适配进代码的仓库，先确认 Python 3.14/纯标准库行为与 MIT 声明。
2. **Portfolio Performance 测试**：`PerformanceIndexTest.java`、`ClientPerformanceSnapshotTest.java`、`IRRTest.java`（本次只确认存在，未读内容），用其历史边界审查上述日切分/年化/IRR 结论；只看公式与测试，不复制 Java 代码。
3. **RQAlpha 的 `test_matcher.py`、`test_etf_commission.py` 与 `position.py` 基类**：若实现 T+1/部分成交/费用时遇到边界再读；仅作行为参考，先过许可评估。
4. **QLib / astock-agent**：只在核对“qfq + 整手”或“一字板测试”时查阅；无集成计划，本轮不再扩大搜索。

## 4. 许可与归属注意事项

- **MIT（`portfolio-twr`、`astock-agent`）**：可改编，但必须在源代码/第三方声明中保留原版权与许可全文，并标明修改；不能只写“参考自 GitHub”。本报告建议只适配小函数，不 vendor 整个包。
- **EPL-1.0（Portfolio Performance）**：弱 copyleft；本项目不复制其 Java 代码，只参考数学公式与测试思想并注明出处，风险最低；不要搬运类/测试代码。
- **RQAlpha 的根 `LICENSE` 不是普通 Apache-2.0**：非商业使用才可依 Apache-2.0；商业用途需米筐授权，且条文把“引用或借鉴功能或源代码”的商业使用纳入限制。若 Bubble 可能商业分发，建议**只依据公开交易规则独立实现，不复制 RQAlpha 代码/测试/细节表达**，并在发布前做许可复核；不要因 GitHub API 标 `NOASSERTION` 而忽略源码头部。
- **Parity 7.0.0（`hoostus/portfolio-returns`）**：强 copyleft、ShareAlike；并非可随意摘用的 MIT；且 TWR 实际未实现。不使用其代码/测试。
- **QLib（MIT）**：许可宽松但依赖与体量不适合本阶段；不复制即无需额外归属；若引用其复权整手警告，在计划/注释中注明来源即可。
- **归属基准**：即使公式自行重写，也建议在报告/模块 docstring 列出“TWR 日链接与年化口径参考 Portfolio Performance `ClientIndex`/`PerformanceIndex`；XIRR 求解与边界测试改编自 portfolio-twr（MIT）”。未核实 Bubble 自身许可证，商业分发前的最终判断需项目所有者确认。

## 5. 优先链接清单（固定到本次核对的 commit）

**P0 — 直接参考/可适配**

- [portfolio-twr `twr.py`](https://github.com/benjamin-di/portfolio-twr/blob/13a5473d2e05366a2a47a3cf8e9bd45ab070fef5/src/portfolio_twr/twr.py#L31-L134)（`_chain_returns`、`linked_twr`）；[`xirr.py`](https://github.com/benjamin-di/portfolio-twr/blob/13a5473d2e05366a2a47a3cf8e9bd45ab070fef5/src/portfolio_twr/xirr.py#L17-L84)；[`test_twr.py`](https://github.com/benjamin-di/portfolio-twr/blob/13a5473d2e05366a2a47a3cf8e9bd45ab070fef5/tests/test_twr.py#L27-L69)、[`test_xirr.py`](https://github.com/benjamin-di/portfolio-twr/blob/13a5473d2e05366a2a47a3cf8e9bd45ab070fef5/tests/test_xirr.py#L12-L81)；[`LICENSE`](https://github.com/benjamin-di/portfolio-twr/blob/13a5473d2e05366a2a47a3cf8e9bd45ab070fef5/LICENSE)。
- Portfolio Performance：[`ClientIndex.java` TWR 日链接 L60–93](https://github.com/portfolio-performance/portfolio/blob/f478732416a87d68c5915376eaa0c12f0e35f97c/name.abuchen.portfolio/src/name/abuchen/portfolio/snapshot/ClientIndex.java#L60-L93)；[`PerformanceIndex.java` 年化 L200–205](https://github.com/portfolio-performance/portfolio/blob/f478732416a87d68c5915376eaa0c12f0e35f97c/name.abuchen.portfolio/src/name/abuchen/portfolio/snapshot/PerformanceIndex.java#L200-L205)；[`IRR.java` L35–56](https://github.com/portfolio-performance/portfolio/blob/f478732416a87d68c5915376eaa0c12f0e35f97c/name.abuchen.portfolio/src/name/abuchen/portfolio/math/IRR.java#L35-L56)；[`PerformanceIndexTest.java`](https://github.com/portfolio-performance/portfolio/blob/f478732416a87d68c5915376eaa0c12f0e35f97c/name.abuchen.portfolio.tests/src/name/abuchen/portfolio/snapshot/PerformanceIndexTest.java)。

**P1 — A 股规则与测试参考（先看许可）**

- RQAlpha：[`StockPosition` T+1/分红拆股](https://github.com/ricequant/rqalpha/blob/4384c20ad791a2b72491eff3b8abfeefefb13b1f/rqalpha/mod/rqalpha_mod_sys_accounts/position_model.py#L61-L180)；[`Position.before_trading` 解冻](https://github.com/ricequant/rqalpha/blob/4384c20ad791a2b72491eff3b8abfeefefb13b1f/rqalpha/portfolio/position.py#L244-L248)；[`price_limits.py`](https://github.com/ricequant/rqalpha/blob/4384c20ad791a2b72491eff3b8abfeefefb13b1f/rqalpha/utils/price_limits.py#L10-L36)；[`matcher/base.py` 涨跌停与资金裁剪](https://github.com/ricequant/rqalpha/blob/4384c20ad791a2b72491eff3b8abfeefefb13b1f/rqalpha/mod/rqalpha_mod_sys_simulation/matcher/base.py#L100-L216)；[`bar_matcher.py` 无成交量撤单](https://github.com/ricequant/rqalpha/blob/4384c20ad791a2b72491eff3b8abfeefefb13b1f/rqalpha/mod/rqalpha_mod_sys_simulation/matcher/bar_matcher.py#L85-L110)；[`deciders.py`](https://github.com/ricequant/rqalpha/blob/4384c20ad791a2b72491eff3b8abfeefefb13b1f/rqalpha/mod/rqalpha_mod_sys_transaction_cost/deciders.py#L42-L118)；[`test_matcher.py`](https://github.com/ricequant/rqalpha/blob/4384c20ad791a2b72491eff3b8abfeefefb13b1f/tests/unittest/test_mod/test_sys_simulation/test_matcher.py)；[`test_etf_commission.py`](https://github.com/ricequant/rqalpha/blob/4384c20ad791a2b72491eff3b8abfeefefb13b1f/tests/unittest/test_mod/test_sys_transaction_cost/test_etf_commission.py)；[`LICENSE`](https://github.com/ricequant/rqalpha/blob/4384c20ad791a2b72491eff3b8abfeefefb13b1f/LICENSE#L1-L14)。

**P2 — 对照/避免踩坑**

- QLib：[`exchange.py` 费用与整手](https://github.com/microsoft/qlib/blob/8a165037314818e6d6b93dc165841e5582063a74/qlib/backtest/exchange.py#L859-L952)、[限价/停牌](https://github.com/microsoft/qlib/blob/8a165037314818e6d6b93dc165841e5582063a74/qlib/backtest/exchange.py#L273-L292)、[复权整手警告 L227–228](https://github.com/microsoft/qlib/blob/8a165037314818e6d6b93dc165841e5582063a74/qlib/backtest/exchange.py#L227-L228)。
- [astock-agent `engine.py` 限价与 T+1](https://github.com/whenshining/astock-agent/blob/87f77612dda10f09120aee4f033cbd5c17122837/app/backtest/engine.py#L103-L129)、[买入/T+1/卖出 L410–451](https://github.com/whenshining/astock-agent/blob/87f77612dda10f09120aee4f033cbd5c17122837/app/backtest/engine.py#L410-L451)。
- 反面材料：hoostus [`README` “TWR not implemented” L50–60](https://github.com/hoostus/portfolio-returns/blob/20b30ee34a4493da0e7c4f1847e2557d2dd8bf2c/README.md#L50-L60)、[Parity 许可](https://github.com/hoostus/portfolio-returns/blob/20b30ee34a4493da0e7c4f1847e2557d2dd8bf2c/LICENSE.md)。

**结论**：TWR/IRR 不必自造轮子——适配 `portfolio-twr` 的 MIT 小函数并用 Portfolio Performance 口径独立校验；A 股撮合/成本/账本没有可直接落地的无新依赖成品，保留现有 `cost.py`/`paper.py` 结构，按 spec 自建纯函数并用上述边界测试固定行为。不要引入 RQAlpha、QLib、Beancount 等重框架。
