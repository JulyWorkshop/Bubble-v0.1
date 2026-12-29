# GitHub 复用调研：永久组合 / 再平衡 / 月度定投 / TWR

> **日期**：2026-12-21（Asia/Shanghai）｜**范围**：阶段 3B 永久组合核心（510880/510300/511010/518880 + 现金；目标权重、15–35% 边界、12 个月修复、月供 4750、整手、T+1、成本、qfq、TWR）
> **方法**：GitHub 公开搜索 + `git clone --depth 1` 到系统临时目录读源码；**只读调研，未改产品代码、未安装任何包、未运行候选项目**
> **标注**：observed = 来自 GitHub API / 克隆源码 / LICENSE 原文；inferred = 调研者判断。Stars、许可、推送时间均为 2026-12-21 当日快照

## 0. 结论（先看这里）

1. **没有可直接安装/调用的库。** 检查的仓库没有一个覆盖"四只 ETF + 现金、整手 100 份、T+1、涨跌停/停牌、qfq 锚点、月供 4750、12 个月计数、次一交易日开盘按目标股数完整再平衡"。
   → **继续用自研纯函数 `bubble/permanent.py`，借模式不引依赖。**
2. **最值得参考：`YangyangX3/permanent-portfolio-tracker`（MIT，4★）。** 默认四类各 25%、区间 **15%–35%**；`app/rebalance.py` 的越界判定与 `app/rebalance_suggest.py` 的新钱分配可直接对照。
   → 但它只是提醒/建议追踪器：无整手、无 T+1、无成本、无 12 个月等待、无 qfq，**不能当引擎**。
3. **TWR 没找到可复用实现。** `hoostus/portfolio-returns` 的 README 明说 "Time-weighted returns are not implemented"，且许可证是 Parity 7.0.0（share-alike）；`ffn`、`bt`、`okama`、`pyfolio` 都按收益率/价格序列算指标，克隆代码里 grep 不到 `twr`/`time.weight`。
   → **TWR 自研链式公式并补单测**（§4d）；XIRR 是资金加权口径，不能替代 spec 要求的 TWR。
4. **中国 ETF 专项仓库存在，但不成熟或无许可证。** `Miaomao27/permanent-portfolio-backtest`（MIT，A 股指数研究，不是 ETF 组合）；`kapokheaven19-cpu/china-permanent-portfolio`（无 LICENSE，季度再平衡，`int()` 取整股、无成本）。
   → 只参考思路，不复制代码。

## 1. 搜索查询与筛选（observed）

GitHub Search API（未认证）实际发出的仓库搜索，2026-12-21：

| # | 查询 | 结果 / 用途 |
|---|---|---|
| 1 | `permanent portfolio in:name,description,readme` | 52,616 条，太宽，噪声大，未用于筛选 |
| 2 | `permanent portfolio backtest language:Python` | 2 条：`Miaomao27`、`henryzhuwx111/investment-strategy-comparison` |
| 3 | `rebalancing bands portfolio in:name,description,readme` | 3,468 条，太宽，未用于筛选 |
| 4 | `"permanent portfolio" language:Python` | 14 条，找到 tracker、china-permanent-portfolio、HlllMan 等 |
| 5 | `"永久组合" in:readme` | 95,042 条，噪声大，未用于筛选 |
| 6 | `"time weighted return" in:readme language:Python` | 438 条，找到 `hoostus/portfolio-returns` 等 |
| 7 | `"rebalancing bands" in:readme` | 109 条，找到 `okama`、`lakshmi` |
| 8 | `A股 回测 language:Python` | 630 条；抽查头部，均为大型平台，未纳入（见 §7） |
| 9 | `ETF 再平衡 language:Python` | **失败：Search API 403 rate limit**，无结果 |

另按已知仓库名读取 `pmorissette/bt`、`pmorissette/ffn`、`quantopian/pyfolio` 的元数据，并对本报告涉及的 10 个仓库做 `git clone --depth 1` 读源码（临时目录，未进工作区）。未用 GitHub code search（需登录）。
**局限**：无代码搜索，"未找到 TWR"只代表已检查的仓库，不是全 GitHub 结论。

## 2. 候选仓库表（Stars / License / 推送为 2026-12-21 observed；最后一列为 inferred）

| 仓库 | ★ | License | 最后推送 / 克隆 HEAD | 它做什么 | 具体可借鉴（文件 / 函数） | 适配判断 |
|---|---:|---|---|---|---|---|
| [YangyangX3/permanent-portfolio-tracker](https://github.com/YangyangX3/permanent-portfolio-tracker) | 4 | MIT | 2026-02-09 / `dda848d` | 自托管永久组合追踪（FastAPI + Next.js）：四桶、15–35% 告警、新钱分配建议、XIRR | `app/portfolio.py` L17-19、L54-57 默认 0.15/0.35；`app/rebalance.py` L69-92 越界；`app/rebalance_suggest.py` L101-131 定投建议；`app/ledger.py` L117+ XIRR | **参考首选**；不引依赖、不整段复制 |
| [Miaomao27/permanent-portfolio-backtest](https://github.com/Miaomao27/permanent-portfolio-backtest) | 0 | MIT | 2026-06-12 / `37f50ab` | A 股指数 + 美股 + 日经 12 组永久组合回测；±8pp + 年度强制、单次 0.1% 成本、定投 IRR | `scripts/backtest_full.py` L200-338；`scripts/simulate_dca.py`；README_ZH L16-24 规则 | 只参考波段/成本/对照实验；**不是 ETF 引擎** |
| [mbk-dev/okama](https://github.com/mbk-dev/okama) | 288 | MIT | 2026-12-18 / `247aaf5` | 组合分析库；`Rebalance(period, abs_deviation, rel_deviation)` 基于月度收益率 | `okama/common/helpers/rebalancing.py` L101-127、L472-517 | 参考 API 形状与事件原因；拒绝引入（依赖重、无现金流/整手） |
| [sarvjeets/lakshmi](https://github.com/sarvjeets/lakshmi) | 150 | MIT | 2026-12-13 / `c8a52d2`（develop） | Bogleheads 风格投资库：5/25 波段、新钱分配求解器、XIRR | `lakshmi/analyze.py` L90-149 `BandRebalance`；L152+ `_Solver` | 参考波段对照；拒绝 `_Solver` 与依赖 |
| [pmorissette/bt](https://github.com/pmorissette/bt) | 3061 | MIT | 2026-12-18 / `891501c` | 回测框架：`RunMonthly` + `WeighTarget` + `Rebalance` 组合 | `bt/algos.py` L277、L1243、L2257、L2382 | 只借"目标→触发→执行"拆分；无波段/A 股约束 |
| [pmorissette/ffn](https://github.com/pmorissette/ffn) | 2707 | MIT | 2026-12-17 / `3f2fff1` | 价格序列绩效统计 `calc_stats` | `ffn/core.py` L1565；`to_drawdown_series` | 指标定义参考；无 TWR；拒绝依赖 |
| [quantopian/pyfolio](https://github.com/quantopian/pyfolio) | 6454 | Apache-2.0 | 2023-12-23 / `4b901f6`（2020-07-15） | 组合绩效分析 `perf_stats` | `pyfolio/timeseries.py` L692 | 指标字段参考；维护停滞；无 TWR |
| [hoostus/portfolio-returns](https://github.com/hoostus/portfolio-returns) | 42 | Parity 7.0.0（API: NOASSERTION） | 2022-08-28 / `20b30ee` | Beancount 组合收益：XIRR；README 声明 TWR 未实现 | `README.md` L50-69 HPR 公式；`irr.py` L29-64 割线法 | **仅公式参考**；share-alike，不复制代码 |
| [kapokheaven19-cpu/china-permanent-portfolio](https://github.com/kapokheaven19-cpu/china-permanent-portfolio) | 2 | **无 LICENSE** | 2026-05-02 / `fec15e7` | 中国版四资产（510310/511010/518880/511850），季度再平衡，akshare | `scripts/backtest_engine.py` L70-125；`scripts/config.py` L68-73 | 无许可不可复制；仅看 ETF 映射/最低交易额思路 |
| [HlllMan/Permanent-Portfolio](https://github.com/HlllMan/Permanent-Portfolio) | 3 | **无 LICENSE** | 2026-03-09 / `521256b` | JSON 配置驱动年度再平衡分析（中美资产 + CSV） | `config/永久投资组合_config.json`；`code/永久投资组合分析_配置版.py` | 仅借"权重/数据列放 JSON"的配置思路 |

## 3. 关键代码事实（observed，均来自克隆源码）

- **tracker 的区间与告警**
  - `app/portfolio.py` L17-19 默认 `target_weight=0.25, min_weight=0.15, max_weight=0.35`；L54-57 四个 Category 均用 0.15/0.35。
  - `app/rebalance.py` L72-78：`weight = value/total_value`，`if total_value > 0 and (weight < min_weight or weight > max_weight): status="warn"`——严格 `<` / `>`，与 spec"等于 15%/35% 视为未越界"一致。
  - 但它是**每次请求即时判断、只发提醒**：没有 `months_outside` 计数、没有 12 个月等待、没有 `rebalance_due`、没有下单/整手/T+1。
- **tracker 的新钱建议**
  - `app/rebalance_suggest.py` L101-131 先 `total_after = total_before + contribution`，`target_value_after = total_after × target_weight`，各桶缺口 `max(0, target − current)`，按缺口比例把新钱填满低配桶；仍有剩余则平均投最低配桶。
  - **与 spec 相同的是"用含新钱的总权益算目标、只买不卖、优先补低配"；不同的是分配算法**：spec 要求先保目标现金额（26.3158% × equity_open），再按 ETF 目标缺口从大到小逐只买整手，扣成本后现金不得低于目标现金额。→ 借"含新钱算目标、只补缺口"的框架，**不照搬**比例填充/平均兜底。
- **tracker 的 XIRR**：`app/ledger.py` L117-177 `_xnpv`/`xirr`，L197 `compute_metrics`；资金加权，不是 TWR。可作"报告另给资金加权收益"的参考，当前 spec 只要求 TWR + 固定本金对照，不必新增 XIRR。
- **Miaomao27 的波段与成本**
  - `scripts/backtest_full.py` L270-286：`np.any(np.abs(weights − 0.25) > rebalance_threshold)`（默认 0.08）或每年 1 月强制；触发即把权重重置为 `1/n`，并 `portfolio_value *= (1 − trade_cost)`（默认 0.001）按组合市值一次性扣成本。
  - L289-314 用净值算总收益/年化/最大回撤/夏普（无风险 2.5%）。它用**收益率向量 + 漂移权重**模拟：无真实股数/整手/T+1/涨跌停。
  - A 股组用**指数 + 固定 3% 债券 + 沪金 AU.SHF + 2% 现金**（README_ZH L56-68），**不是 510880/510300/511010/518880**，其收益数字不能当我们的回测。`simulate_dca.py` L44-72 用二分法算月投 IRR（资金加权，仍非 TWR）。
- **okama 的 `Rebalance`**
  - `okama/common/helpers/rebalancing.py` L129-137：`period ∈ {none, month, quarter, half-year, year}`、`abs_deviation`、`rel_deviation`；L472-517：`any(|w−target| > abs)` OR `any(|w/target−1| > rel)`，触发事件标注 `"abs"`/`"rel"`。
  - 它按**月度收益率表**再平衡，L214 `initial_inv=1000`，未见交易成本/外部现金流/整手，无 12 个月计数。→ 只借"事件原因标记"与"period + 双侧偏离"的 API 形状；其对称偏离与 spec 固定 15%/35% 边界不同，参数不可照搬。
- **lakshmi 的 `BandRebalance`**
  - `lakshmi/analyze.py` L90-149 实现 5/25 规则：`abs_percent >= max_abs_percent or rel_percent >= max_relative_percent`（默认 0.05 / 0.25）；`_Solver` L152+ 为新钱求偏差最小化分配（README L111-113 称可"新钱优先补低配"）。
  - L143 用 `>=`（到线即触发）；spec 是"严格越界 + 连续 12 个月 + 次一交易日开盘"，不能直接套用。`performance.py` L9 `from pyxirr import xirr`，只做 XIRR。
- **bt 的算法组合**：`bt/algos.py` L277 `RunMonthly`、L1243 `WeighTarget`（给定日期设目标权重）、L2257 `Rebalance`（按 `temp['weights']` 调仓，可选 `cash` 比例）、L2382 `RebalanceOverTime`。grep 全库未见波段阈值算法；面向美股日线/收益序列，无 A 股整手/T+1/涨跌停。→ 借"目标权重、触发、执行"的纯函数拆分（与 spec 的 `step_permanent_day` 一致），不引入库。
- **TWR 线索**
  - `ffn/core.py` L1565 `calc_stats(prices)` → `PerformanceStats`/`GroupStats`；`pyfolio/timeseries.py` L692 `perf_stats(returns, ...)`；两者都假设价格/收益率序列，无外部现金流分段；克隆代码里 grep `twr|time.weight` 无命中。
  - `hoostus/portfolio-returns` README L50-69 明确写 **"Warning. Time-weighted returns are not implemented."**，仅给 HPR 公式 `HPR = ((MV1 - MV0 + D1 - CF1)/MV0)`；`irr.py` L27-64 `xnpv`/`xirr` 为割线法（注释注明源自 peliot/XIRR-and-XNPV）；`LICENSE.md` 是 **The Parity Public License 7.0.0**（衍生软件需同许可共享）。→ 公式可参考，代码不可复制。
- **中国 ETF 两仓库**
  - `kapok` `backtest_engine.py` L70-125 在 3/6/9/12 月首个数据日再平衡，`abs(diff) > total_value*0.01` 才交易，`int(target_value / price)` 取整股（无 100 份整手、无成本、无 T+1）；`config.py` L68-73 的 `rebalance_threshold=0.05`/`rebalance_freq='quarterly'` 实际未被回测引擎使用（引擎按季度）。README 的 ETF 映射为 510310/511010/518880/511850，数据源 akshare。**无 LICENSE 文件**。
  - `HlllMan` 是 JSON 配置（`rebalance_frequency: 年度`，每资产 `weight`/`data_file`/`date_format`/`price_column`）+ 年度再平衡脚本；**无 LICENSE**。两者代码均不可复用。

## 4. 按子系统的建议

### (a) 目标权重 + 阈值带再平衡

- **采用：自研纯函数**（spec §10.2/§10.3），不引入库。输入核心内部派生权重（510880 13.1579%、510300 7.8947%、511010 26.3158%、518880 26.3158%、现金 26.3158%）和 15%–35% 宽类边界。
- **借鉴 tracker**：每个宽类维护 `(value, weight, target_weight, min_weight, max_weight, status, note)` 的只读视图（`app/rebalance.py` L29-92）；月末 `weight < 0.15 or weight > 0.35` 才 `months_outside += 1`。注意用**宽类**（股票 = 510880 + 510300 合计）算边界，不是单只 ETF（tracker 是四类，我们股票类含两只 ETF）。
- **借鉴 okama**：越界/触发事件带 reason（如 `"below_min"` / `"above_max"`）写入 `events.jsonl`，便于审计；`period + 双侧偏离` 的参数形状只作参考。
- **不采用**：lakshmi 的 5/25（`>=` 立即触发，无 12 个月等待）、Miaomao27 的 ±8pp 即时再平衡、kapok 的季度强制再平衡。它们与"越界才动 + 最多等 12 个月 + 次一交易日开盘完整调回目标"不一致。

### (b) 月供 / 现金流感知再平衡

- **采用：spec §10.2 第 2 条的确定性规则，自研**：贡献日开盘记入 4750 → 以含新钱的开盘权益 `equity_open` 算各 ETF 目标市值与现金目标额（26.3158%）→ 实际现金 ≤ 目标现金不买；否则按缺口从大到小买整手，扣成本后现金不低于目标现金额；只买不卖。理由：可审计、可复现、整手约束明确。
- **借鉴 tracker**：`total_after = total_before + contribution` 后算目标市值与正缺口，只向低配桶投新钱、不卖（`app/rebalance_suggest.py` L101-131）——方向正确。但**不要照搬**按缺口比例填充与"剩余平均投最低配"兜底：spec 是现金目标额下限 + 固定优先序 + 整手，按比例分配会得到与 spec 不同的成交结果。
- **不采用**：lakshmi `_Solver` 的新钱偏差最小化（迭代数值、依赖参数、难审计）；okama 的收益序列模拟（无月度入金、无整手）。
- **无需新依赖**：以上全部可在 `bubble/permanent.py` 纯函数内完成。

### (c) 四资产永久组合 / ETF 回测

- **结论：没有可复用实现，继续用现有 in-house 引擎与数据层**。检查的仓库全不满足：无 510880/510300/511010/518880 组合；无 100 份整手；无 T+1/涨跌停/停牌；无 qfq 锚点；无逐笔成本（沿用 `DEFAULT_PARAMS`）；无"月供 + 12 个月计数 + 完整再平衡"。
- **可参考**：Miaomao27 的"波段 + 成本 + 多入场点"研究框架适合做**对照实验**（我们的规则 vs ±8pp 即时再平衡 vs 不再平衡），但其收益数字与资产口径不能引用；tracker 的四桶数据模型（每桶 assets、target/min/max）可启发 `PermanentConfig` / 视图数据结构。
- **不采用**：`kapok`（无许可；无成本/整手/T+1）、`HlllMan`（无许可；年度再平衡、CSV）、`bt`/`ffn`/`okama`（新增 scipy/matplotlib/yfinance 等依赖且模型不匹配）、A 股大平台（§7）。
- **数据**：不借 akshare/yfinance 适配器；继续用 `fund_data`/`sources` 缓存与 baostock 历史，按 spec 做 qfq 锚点校验。

### (d) TWR 与绩效报告

- **结论：自研 TWR；未找到可用的宽松许可实现**（证据见 §3）。`hoostus` 的 TWR 未实现且许可 share-alike；`ffn`/`pyfolio`/`bt`/`okama` 是收益/价格序列指标，无外部现金流链式处理；`lakshmi`/tracker 只有 XIRR（资金加权）。
- **建议实现（待计划定稿）**：逐日计算子区间收益并链乘。月供在**开盘**入账（spec §10.2），当日无其它外部现金流时：
  - `r_t = equity_close_t / (equity_close_{t-1} + contribution_t) − 1`（`contribution_t` = 当日核心月供 4750，无贡献日为 0；`initial_capital` 视作首日外部入金并入 `contribution_t`）；
  - `TWR = Π(1 + r_t) − 1`；`TWR_index_t = Π_{s≤t}(1 + r_s)`；TWR 最大回撤在 `TWR_index` 上算，与权益曲线回撤（账户视角）分开报告。
  - 边界：若某日 `equity_close_{t-1} + contribution_t == 0`（0 起点且无入金），该日无收益 → `r_t = 0`/跳过；需在计划中明确并写测试。非交易日/缺数据按 spec 硬失败，不得跳过。
  - 年化口径（365 自然日或 252 交易日）在计划里固定，并与既有阶段 2 报告口径统一；不照抄任何外部数字。
- **可参考的指标定义**（仅公式，不引库）：最大回撤 = `min(equity / cummax(equity) − 1)`（ffn `to_drawdown_series`、Miaomao27 L294-303）；年化波动 = `std(日收益) × √252`；夏普 = 超额均值/波动 × √252（Miaomao27 L312-314）；年度收益按自然年切分。`ffn`/`pyfolio` 的 `perf_stats` 字段清单可作报告字段参考，但不安装。
- 若以后需要资金加权收益：可参考 tracker `ledger.py` 的 XIRR 或 hoostus `irr.py` 的割线法；**当前 spec 的"定投版策略收益率"明确是 TWR**，XIRR 只能作补充并单独标注口径。

## 5. 许可与署名注意（observed + 工程提醒，非法律意见）

- **MIT（可借小段代码，需署名）**：tracker、Miaomao27、okama、lakshmi、bt、ffn。若复制任何代码/测试/文档片段：保留版权与 MIT 许可文本，并在 `docs/.../THIRD_PARTY_NOTICES.md` 或设计 note 写清仓库 URL、commit、文件、许可证；本报告建议**只借思路/结构，代码自写**。
- **Apache-2.0**：pyfolio。若复制需保留 LICENSE/NOTICE 与变更说明；本报告不建议引入（维护停滞 + 依赖重）。
- **禁止复制区（无许可）**：`kapokheaven19-cpu/china-permanent-portfolio`、`HlllMan/Permanent-Portfolio` 均无 LICENSE 文件（GitHub API `license: null`）。默认"保留所有权利"：可读思路，不得复制代码/配置/文档片段。
- **Parity 7.0.0（share-alike）**：`hoostus/portfolio-returns`（GitHub 显示 `NOASSERTION`）。不是宽松许可，衍生软件需同许可共享；**不要复制其代码**，公式/概念可参考。
- **GPL/AGPL 风险（本轮未采用）**：`qusong0627/QuantMind` 为 AGPL-3.0；`FelixZhang028/Prismind` 为 GPL-3.0；`khscience/OSkhQuant` 为 NOASSERTION。不复制其代码；未来若考虑任何 GPL/AGPL 项目，先单独做许可评估。
- 复制前以仓库 LICENSE 原文为准；GitHub API 的 license 字段只是自动识别结果（如 hoostus 仅显示 NOASSERTION，实际是 Parity 7.0.0）。

## 6. 优先短名单（按"值得先点开"排序；commit 为本次克隆 HEAD）

1. **YangyangX3/permanent-portfolio-tracker** — 15–35% 区间 + 新钱建议的直接参考（MIT，4★）
   - https://github.com/YangyangX3/permanent-portfolio-tracker/blob/dda848d/app/rebalance.py （L69-92 越界判定）
   - https://github.com/YangyangX3/permanent-portfolio-tracker/blob/dda848d/app/rebalance_suggest.py （L101-131 定投分配）
   - https://github.com/YangyangX3/permanent-portfolio-tracker/blob/dda848d/app/portfolio.py （L17-19、L54-57 默认 0.15/0.35）
2. **Miaomao27/permanent-portfolio-backtest** — A 股永久组合波段/成本/多入场点研究（MIT，0★）
   - https://github.com/Miaomao27/permanent-portfolio-backtest/blob/37f50ab/scripts/backtest_full.py （L200-338）
   - https://github.com/Miaomao27/permanent-portfolio-backtest/blob/37f50ab/scripts/simulate_dca.py （L44-72 月投 IRR）
   - https://github.com/Miaomao27/permanent-portfolio-backtest/blob/37f50ab/README_ZH.md （L16-24 规则与数据口径）
3. **mbk-dev/okama** — 再平衡配置 API 与事件原因（MIT，288★）
   - https://github.com/mbk-dev/okama/blob/247aaf5/okama/common/helpers/rebalancing.py （L101-127、L472-517）
4. **sarvjeets/lakshmi** — 5/25 波段与新钱分配对照（MIT，150★）
   - https://github.com/sarvjeets/lakshmi/blob/c8a52d2/lakshmi/analyze.py （L90-149 `BandRebalance`；L152+ `_Solver`）
5. **pmorissette/bt** — 目标权重/月触发/调仓的算法拆分（MIT，3061★）
   - https://github.com/pmorissette/bt/blob/891501c/bt/algos.py （L277 `RunMonthly`、L1243 `WeighTarget`、L2257 `Rebalance`）
6. **hoostus/portfolio-returns** — TWR 术语与公式边界（Parity 7.0.0，42★，仅参考）
   - https://github.com/hoostus/portfolio-returns/blob/20b30ee/README.md （L50-69 "TWR not implemented" + HPR 公式）
   - https://github.com/hoostus/portfolio-returns/blob/20b30ee/LICENSE.md

## 7. 未采用 / 未覆盖与访问限制

- **A 股大平台抽查后不纳入**：`shy3130/tick-stock-panel`（9,248★，MIT，2026-12-21 推送；自托管 A 股策略+监控+回测工作台）、`qusong0627/QuantMind`（2,128★，AGPL-3.0）、`khscience/OSkhQuant`（1,761★，NOASSERTION）均为重平台/LLM 方向，与本阶段"纯函数永久组合账本"不匹配；未深入读源码、未入候选表。`henryzhuwx111/investment-strategy-comparison`（0★，无 license，2026-11-18 推送）仅在搜索中命中，未深入。
- **未做**：未运行任何候选项目的回测/测试；未检查间接依赖许可证；未做 GitHub code search（需登录）；未验证 star 的实时变化（仅 2026-12-21 快照）。
- **访问问题**：`ETF 再平衡 language:Python` 查询遇到 Search API 403 rate limit，无结果；未认证 `api.github.com` 普通请求与 `git clone` 正常。仓库内容改为浅克隆到临时目录阅读，未调用 `raw.githubusercontent.com`，未用 `github.com` 网页。
- **产品影响**：未修改产品代码，未安装依赖，未写入除本文件外的任何工作区文件；克隆均在系统临时目录。
