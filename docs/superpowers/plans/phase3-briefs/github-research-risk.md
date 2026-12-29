# GitHub 复用调研：黑天鹅风控 / 回撤控制 / 风险 overlay（阶段 3A）

- 日期：2026-12-21（Asia/Shanghai）。
- 范围：只读调研公共 GitHub 仓库，为阶段 3 风控层（§9）找可借鉴/可复用的实现、公式与验证方法。
- 约束：纯研究，未改产品代码、未安装依赖、未运行任何回测；本文件是唯一输出。
- 标记：`【观察】`=本次直接抓取到的仓库元数据/源码/README 内容；`【推断】`=基于观察的工程判断或静态推演；两者均不是回测结果。

**结论先行**

- **没有找到可直接复用的"SH 指数 + 涨跌停广度 + 5 日恢复滞回"纯 Python 黑天鹅 overlay**，也没有找到 2015/2016/2018/2022 + 510300 可直接套用的验证实现。风控层本身应按 §9 自建（很薄）。
- 可借鉴的是：pysystemtrade 的风险乘数/仓位缩放公式、freqtrade 的"锁定+冷却期"状态语义、bt 的条件门控与目标波动率思想，以及 quantstats 的回撤/恢复指标定义。
- 本次未复制任何代码；所有建议均不要求新增运行时依赖。

## 1. 检索范围与方法

需求锚点（`docs/superpowers/specs/2026-12-21-bubble-阶段3-风控与仓位管理-design.md` §9）：

- 输入仅 ≤t 的 sh000001 收益率 / 60 日回撤 / 20 日年化波动 / MA20 / 广度（up、跌停家数、total）；
- `normal/reduce/clear/insufficient` 四态 + 5 日恢复滞回；
- 次日开盘执行，T+1/涨跌停/停牌约束；
- 用 510300 对照 `buy_hold` / `risk_overlay` / `clear_only`，覆盖 2015、2016、2018、2022 并做阈值网格。

检索方式（均通过 `curl.exe` + `User-Agent: bubble-check`，未用 token/gh CLI）：

| # | 查询（GitHub search repositories，stars 降序，per_page=6） | 结果观察 |
|---|---|---|
| 1 | `"dual momentum" in:name,description,readme` | 噪音大（策略合集/深度学习论文）；未出现高星专用实现 |
| 2 | `"drawdown control" in:name,description,readme` | 仅 awesome 列表与通用 backtester，无直接实现 |
| 3 | `regime filter trend filter backtest in:name,description` | 多为 0–1 星个人研究仓；未深入 |
| 4 | `dual momentum in:name` | 8–61 星小仓、2018–2021 停更，多为无 license 或 MIT；无测试/维护证据 |
| 5 | `market breadth in:name,description` | 发现 `bankrollhunter/market-breadth`（A 股广度）与 `casoukmilert/stock-market-crash`（未许可） |
| 6 | `涨跌停 择时 in:name,description,readme` | 命中 `bbfamily/abu` 等 A 股框架；未见专门 overlay |

补充：

- GitHub 未认证 code search 不可用，因此只能按仓库名/描述检索后抽查文件，无法全站搜 `limit_down_count` 等代码级关键词（局限，见 §6）。
- 仓库元数据与源码通过 `api.github.com`（repo、contents raw）获取；个别文件名用 `github.com/.../tree/...` HTML 确认。
- 检索期间 search 配额曾被共享 IP 打满一次，重试后 6 条查询均完成；结束时 `rate_limit` 显示 core 27/60 剩余（共享 IP，含其他会话）。

## 2. 候选仓库（已核实项与取舍）

| 仓库 | Stars / License / 最近 push（2026-12-21 观察） | 已核实文件与函数 | 可借鉴点 | 对本项目的结论 |
|---|---|---|---|---|
| [pst-group/pysystemtrade](https://github.com/pst-group/pysystemtrade)（原 robcarver17，API 有 301 重定向；默认分支 `develop`） | 3708 / GPL-3.0 / 2026-11-02 | `systems/risk_overlay.py` 全文；`systems/risk.py` 全文；`systems/positionsizing.py` 关键行；`systems/forecast_scale_cap.py` 头部；`systems/` 文件名清单 | ① 风险 overlay 乘数：多风险度量各算 0–1 乘数，取最小值；② 风险预算/波动率缩放仓位公式；③ forecast 上限 clip 与 long-only 约束 | **不复制代码**（GPL-3.0、pandas/numpy、且是组合层风险预算而非回撤熔断）；**借公式与"多度量取最保守"的设计** |
| [pmorissette/bt](https://github.com/pmorissette/bt)（默认 `master`） | 3061 / MIT / 2026-12-18 | `bt/algos.py` 全部 class 名 + 相关 docstring 行 | 观察到 `TargetVol`、`WeighInvVol`、`ScaleWeights`、`LimitWeights`、`RunIfOutOfBounds`、`RunAfterDays`、`Or/And/Not/Require`、`SetNotional`、`StatTotalReturn` 等 | **无内建回撤熔断/regime/stop 类**（类名清单里没有 DrawDown/Stop/Regime）；不引入依赖；MIT 可在署名前提下改写 `RunIfOutOfBounds`/`TargetVol` 的小段逻辑 |
| [ranaroussi/quantstats](https://github.com/ranaroussi/quantstats)（默认 `main`） | 8087 / Apache-2.0 / 2026-11-02 | `quantstats/stats.py` 函数名清单（未逐行读公式） | `max_drawdown`、`to_drawdown_series`、`drawdown_details`、`recovery_factor`、`calmar`、`volatility`、`rolling_volatility`、`value_at_risk`/`var`、`conditional_value_at_risk`/`cvar`、`expected_shortfall`、`montecarlo_drawdown`、`montecarlo_sharpe` | **只借指标定义/报告列名**，不装包；验证脚本用现有依赖或纯 Python 复算，并用其函数名对齐口径 |
| [freqtrade/freqtrade](https://github.com/freqtrade/freqtrade)（默认 `develop`） | 58155 / GPL-3.0 / 2026-12-21 | `freqtrade/plugins/protections/max_drawdown_protection.py` 全文；同目录 `cooldown_period.py`、`stoploss_guard.py`、`low_profit_pairs.py`、`protectionmanager.py`、`iprotection.py` 文件名 | `MaxDrawdown(IProtection)`：`trade_limit`、`max_allowed_drawdown`、`calculation_mode`(默认 `ratios`，可选 `equity`)、回看窗口；超过阈值返回 `ProtectionReturn(lock=True, until=..., reason=...)`；`has_global_stop=True` 只**禁止新开仓**，不强制卖出 | **只借"锁定/冷却 + 阻止新开仓"的状态语义与配置字段设计**；GPL、依赖 ORM/交易所/数据库、按已平仓交易而非日频指数计算回撤 → 不适用，不复制 |
| [bankrollhunter/market-breadth](https://github.com/bankrollhunter/market-breadth) | 235 / MIT / 2020-11-08 | README 全文 | 美股/A 股市场宽度：MySQL 存日线、Tushare（A 股）/yfinance（美股）取数、TA-Lib，顺带算"破线、交叉、拐头"；README 未给具体公式，需装 MySQL/Tushare/TA-Lib | 不是 overlay；数据管道重、停更久；项目的 `breadth.csv` 已有，**不采用** |
| [quantopian/empyrical](https://github.com/quantopian/empyrical)（默认 `master`） | 1531 / Apache-2.0 / 2024-07-26，`archived=false` | 仅元数据，**未读源码** | 常见风险/绩效指标库（zipline/pyfolio 使用）；与 quantstats 口径同类 | 仅作指标定义的备选参考；未验证函数名，不优先 |
| [dcajasn/Riskfolio-Lib](https://github.com/dcajasn/Riskfolio-Lib)（默认 `master`） | 4682 / BSD-3-Clause / 2026-11-04 | 仅元数据，**未读源码/依赖** | 组合优化与风险度量（组合权重层） | 与"单票账本 + 5% 主动仓"的日频风控无关，依赖重；**不采用** |

其他仅元数据/搜索片段、未深入：

- `bbfamily/abu`：19446★，GPL-3.0，A 股框架；未读源码，GPL 且重，不采用。
- `microsoft/qlib`：51268★，MIT，ML 量化平台，非 overlay，不相关。
- `casoukmilert/stock-market-crash`：106★，**NOASSERTION/无许可**，搜索描述称含 VIX/drawdown/breadth 崩盘评分，未核实 → 不借鉴代码。
- `andrewjesaitis/dual-momentum`：8★，MIT，2020 停更；`conor10/dual-momentum`：2★，无许可，2018；`johnhou13579/Dual-Momentum-Trading-Bot`：61★，无许可，2020，tda-api 券商 bot。
- **Dual momentum 与 §9 的差异**：它通常是 12 个月回看 + 相对/绝对动量、月度换仓；本项目是 ≤60 日、日频、含跌停广度与 MA20 恢复的危机 overlay，信号慢且口径不同，且公开小仓质量/维护不足 → 不采用。

## 3. 建议

### (a) 风险触发定义、阈值与特征

- 【观察】pysystemtrade 的 `risk_overlay.py` **不是回撤熔断**：它按 `percentage_vol_target` 与 `max_risk_fraction_*` 把组合风险预算切成上限，再对 normal risk / shocked vol risk / sum-abs risk / leverage 四个度量各算乘数，取最小值；`bt` 的 `TargetVol` 也只是按目标年化波动调权重（docstring 观察）。
  - 因此**没有可照搬的 `ret_1d/ret_5d/dd_60d/limit_down_count/vol_20d_ann` 阈值**。
  - §9.2 的指标定义和 §9.3 的候选值应作为项目自身的预注册假设，在 4 个压力年网格校准，不能因为"公开项目这么做"就改口径。
- 【推断】基于静态推演（**未计算任何数据**）对 §9.3 候选值的松紧提示：
  - `dd_60d <= -10%`（reduce）很可能是**最早、也最容易频繁命中的主触发**：指数从 60 日高点回落 10% 在普通调整中也会出现；若同时 `recovery_days=5` + `close > ma20`，可能产生多次 reduce→normal→reduce 往返，需重点统计误触发与换手成本。
  - `vol_20d_ann >= 35%`（reduce）/`>= 50%`（clear）是**偏晚的确认型触发**：年化 35% 大致相当于把 20 日日波动放到约 2.2%（35%/√252），50% 约 3.15%；20 日已实现波动通常在急跌发生后才冲高，所以它更可能起"确认/维持"作用，而不是提前减仓。
  - 若 2015 急跌中 dd60 已先触发，vol 条件的边际贡献可能很小；报告应按条件统计命中次数。
  - `limit_down_count >= 200/500` 与 `limit_down_ratio >= 5%/10%` 存在**构造上的近似冗余**：若 `total≈4000–5400`，500 家≈9.3%–12.5%、10%≈400–540 家，两条件高度重叠；而 `total` 随年份/口径变化会让绝对家数阈值漂移（更早年份可能偏紧、更晚年份偏松）。
  - **建议保留两条件，但在验证报告里按年列出各条件单独命中次数**；若某条件在 2015–2025 从未触发或贡献为 0，应显式标注，而不是当作有效阈值。
  - `ret_1d <= -3%` 对 sh000001 属于尾部事件，`ret_1d <= -5%`/`ret_5d <= -8%`/`dd_60d <= -15%` 的 clear 可能在急跌中段才命中；若网格结果显示 clear 主要靠 `dd_60d` 触发，可把 1d/5d 视为快速升级通道而非主判据。
  - `up_ratio` 按 §9.2 仅报告/辅助，不强制触发；本次未找到可借鉴的"涨跌停家数→恐慌阈值"公开代码，维持 spec 口径即可。
- 【建议】阈值校准前先做"触发归因"表：
  - 每个候选条件在 2015/2016/2018/2022 的命中日数、首次命中日、与 clear/reduce 的升级关系、同时命中数；
  - 先剔除从不触发的条件，再在预列网格（ret1d -2.5/-3.0/-4.0/-5.0、dd60 -8/-10/-12/-15、limit-down 100/200/300/500、vol 30/35/40/50%）上比较，避免靠单一条件过拟合。

### (b) 状态机、恢复与滞回

- 【观察】未找到与 §9.4 四态机（`normal/reduce/clear/insufficient` + 5 日恢复 + reduce 目标固定 + 次日开盘执行）对应的公开实现。
  - pysystemtrade 的乘数是逐日无记忆的（无状态、无滞回）。
  - freqtrade 的保护是"按回看窗口命中后锁定到 `until = calculate_lock_end(...)`"的冷却期（基类实现未读），**既不是连续 5 日条件恢复，也不强制卖出**。
  - 因此状态机按 §9.4 自建是合理的，不能声称"已有公开实现可直接用"。
- 【可借鉴的设计模式】
  - 多条件取最保守：pysystemtrade `joint_mult = min(...)` ↔ 我们的 `clear > reduce > normal` 优先级。
  - freqtrade 把阈值、回看窗口、最小样本数（`trade_limit`）显式配置并产生可读 `reason`/`until` ↔ 我们的 `config/risk_rules.json` + `risk_trigger` 事件与原因摘要。
  - bt 的 `RunIfOutOfBounds` + `And/Or/Not/Require` 是可组合门控的写法，可用于验证脚本的 barrier 逻辑，但产品代码里用显式状态机更清晰。
- 【建议】补一组"规则级"单测（纯状态转换，不依赖行情）：
  - a) normal + 任一 clear 条件 → clear；normal + 仅 reduce → reduce。
  - b) reduce + clear → clear；reduce + 恢复条件成立 → normal。
  - c) clear + 仅剩 reduce 触发 → 仍 clear（不降级）；clear + 恢复条件成立 → normal。
  - d) 恢复计数必须**连续** 5 日：第 4 日满足、第 5 日任一条件失败 → 计数清零并维持原态；`close <= ma20` 也清零。
  - e) `insufficient` 仅禁买、不强制卖、既有退出/盘中止盈止损照旧。
  - f) reduce 目标 `floor(shares*0.5/100)*100` 在本次风险状态内固定（300→100、500→200，**不是**每天按当前股数重算）。
  - g) 只有实际生成风控卖单才置 `latch`，空仓触发不置。
  - h) 卖单次日开盘因跌停/停牌/`expired` 未成交时**不记成已卖**；次日仅在状态仍为风险态且 `shares > target` 时重新生成。
  - i) 恢复后次日开盘可买回，但受 `latch` 原规则约束。
  - j) 前视测试：修改 t 之后的行不改变 t 日指标/状态/委托。
- 【建议】恢复条件 `close > ma20` + 5 日无触发可能使 clear 在急跌后长期维持（指数常需数周才有望站上 MA20），这是保守特性而非 bug；验证报告应给出 reduce/clear 的持续天数分布与"恢复滞后造成的踏空"，并保留 `clear_only` 对照以判断 reduce 是否值得。

### (c) 验证方法与指标（含误触发/漏触发）

- 【观察】quantstats 提供了可直接对齐的指标名：`max_drawdown`、`to_drawdown_series`、`drawdown_details`、`recovery_factor`、`calmar`、`volatility`、`rolling_volatility`、`value_at_risk`/`cvar`、`montecarlo_drawdown`。
  - `bt` 的 `StatTotalReturn`/`StatMultiPeriodReturn`、`TargetVol` 也说明"分年/分区间收益 + 目标波动"是常规做法，但本次未读其测试或报告实现。
- 【建议定义（纯 Python 可复算，写入验证报告口径）】设组合净值 `NAV_t`（起点 1，含成本）：
  - `MDD = min_t(NAV_t / max_{s<=t} NAV_s - 1)`；`drawdown_details` 口径记录 peak/trough/recovery 日期与持续天数。
  - `vol = std(daily_returns, ddof=1) * sqrt(252)`；`Calmar = 年化收益 / |MDD|`；`recovery_factor = 区间总收益 / |MDD|`（若采用 quantstats 定义需与其一致性校验）。
  - 全期 2015-01-05→2025-03-31 与 2015/2016/2018/2022 分年同表，另附 2017/2019/2021/2023 作为**未参与选参**的旁证。
- 【建议·误触发/漏触发预注册】以**状态切换 episode**（进入 reduce 或 clear 的日期）为样本，避免连续风险日重复计数：
  - 每个 episode 记录 `fwd5/fwd20/fwd60` 的 sh000001 与 510300 收益、触发后 20 日内的前向最大回撤。
  - 若 `fwd20 > 0` 记为"20 日后指数更高"型误触发（spec §9.7 例）；另可记录"前向 20 日最大回撤 < 5%"作为无实质压力的误触发。
  - 漏触发：遍历 510300（或 sh000001）滚动 peak→trough 回撤 ≥15% 的区间，若区间内状态从未离开 normal（或从未触发 clear/reduce，按预先定义写死），记为漏触发并列出日期。
  - 另统计：触发次数（按 clear/reduce 与按条件）、reduce/clear 天数与 episode 平均持续、卖出/买回次数与失败（跌停/停牌/expired）次数、成本合计、60 日内 reduce→normal→reduce 的 whipsaw 次数、`fwd20` 为负的"有效触发"占比。
- 【建议·网格与稳健性】
  - `risk_overlay` 与 `buy_hold`/`clear_only` 用同一数据、同一 `DEFAULT_PARAMS` 成本、同一 510300 前复权序列、同样 T+1/停牌/涨跌停（主板 9.7%）约束、次日开盘成交。
  - 报告完整网格而非只报最优，选择"4 个压力年最大回撤改善最稳健、全期收益不过度牺牲"的一组；若没有任何一组在压力年改善，如实写失败（spec §9.7）。
  - 阈值是在 2015/2016/2018/2022 上选的 → 属于**样本内**；用留一年（leave-one-year-out）与未参与年份检查是否过拟合。
  - episode 数很少（个位数到十几次），不要用统计显著性话术包装，报告原始次数与日期供逐笔核对。
- 【注意】§9.7 的 overlay 是"reduce→50% 暴露、恢复→100% 暴露"的组合权重口径，而 §9.4 的 paper 账本 reduce 目标是"进入时股数向下取整到整手的 50% 并固定"。
  - 验证脚本应分别按各自口径实现，不要把账本的固定股数目标直接套到 510300 组合权重回测；两者共用同一触发/状态函数即可。

### (d) 具体值得借鉴/改写的公式与代码点

1. **pysystemtrade 风险 overlay 乘数（`systems/risk_overlay.py`，已读全文）**——"连续比例降险"的参考实现：
   ```python
   # risk_limit = max_risk_fraction_X * percentage_vol_target / 100
   # multiplier_given_series_and_limit:
   max_value = max(risk_limit, risk_measure)   # elementwise
   multiplier = risk_limit / max_value          # (0, 1]
   # 4 个度量（jumpy vol / normal / shock correlation / leverage）各自算乘数后：
   joint_mult = min(risk_multipliers)
   ```
   适用：若验证后想把"二值 reduce/clear"扩成连续降险（或想用 `1 - risk_limit/measure` 当严重度打分），可参考其 `min` 聚合与 `limit/max(limit, measure)` 形式；**不直接替换** §9.4 状态机（spec 要的是固定 50%/0% 档位与滞回）。
2. **pysystemtrade 目标波动率仓位缩放（`systems/positionsizing.py`，关键行观察）**：
   - `vol_scalar = cash_vol_target / instr_value_vol`；`subsystem_position_raw = vol_scalar * forecast / avg_abs_forecast`；再做 long-only 约束与 buffers。
   - 说明"用波动率目标反推仓位、对 forecast 做归一"的成熟写法；本项目只做 100/50/0% 暴露，**仅作概念参照**，不引入。
3. **pysystemtrade forecast 截断（`systems/forecast_scale_cap.py`，头部观察）**：
   - `upper_cap = get_forecast_cap(); lower_floor = get_forecast_floor(); capped = scaled.clip(upper=upper_cap, lower=lower_floor)`；阈值来自配置。
   - 表明阈值应配置化并保留完整边界语义——对应 §9 的 `config/risk_rules.json` 阈值快照。
4. **bt `TargetVol`（`bt/algos.py`，docstring 观察）**：
   - 按目标年化波动调整权重（参数含 `target_volatility`、`lookback`、`covar_method`）。
   - 可参考 `w_i ∝ 1/σ_i` / 目标波动缩放思想；同样仅作备选扩展，不在本次必做范围。
5. **freqtrade `MaxDrawdown`（`max_drawdown_protection.py`，已读全文）**：
   - 可借的是**配置/语义结构**：`max_allowed_drawdown`、回看窗口、`trade_limit` 最小样本、`calculation_mode`（`ratios`/`equity`）、超限 → `lock=True, until=...` 的结果对象 + 可读 `reason`。
   - 确认"保护层可以只锁新开仓而不强制平仓"这一设计轴。其回撤基于已平仓交易 PnL（`Trade.get_trades_proxy`），与 §9 的指数 60 日回撤不同，**不可当公式复用**。
6. **quantstats 指标名/定义（`quantstats/stats.py`，函数名观察）**：
   - 报告直接用 `max_drawdown`、`to_drawdown_series`、`drawdown_details`、`recovery_factor`、`calmar`、`volatility` 等命名，便于与业界口径对照；不安装包，用纯 Python（或项目已有依赖）复算。
7. **恢复/趋势过滤**：
   - `close > ma20` + 连续 5 日无触发在公开仓库中未见对应实现，按 §9.4 自写即可。
   - pysystemtrade 的 `trading_rules.py`/`forecasting.py` 等虽存在，但本次未读其趋势过滤代码，不能引用其具体规则。

## 4. 许可与署名注意

- **GPL-3.0**：pysystemtrade、freqtrade、abu。可以阅读并学习算法思想，但**不要把源码/注释整段复制进本项目**（除非项目整体采用 GPL 兼容许可并履行义务）；本报告只记录思想与公式，重新实现时在代码注释/设计文档标注出处（仓库 URL + 文件 + 访问日期 + commit）。
- **MIT**：bt、market-breadth、andrewjesaitis/dual-momentum。若改写代码片段，须保留版权与许可声明并附 MIT 文本；建议仅在确有用处时引用，本次无需复制。
- **Apache-2.0**：quantstats、empyrical。若复制/改写实现，保留 LICENSE/NOTICE、标注修改，并满足 Apache 第 4 条；本次只借指标名与定义，用独立公式复算，不复制源码。
- **BSD-3-Clause**：Riskfolio-Lib。若复用需保留版权/许可/免责声明且不得用作者名义背书；本项目不采用。
- **无许可/NOASSERTION**：`casoukmilert/stock-market-crash`、`conor10/dual-momentum`、`johnhou13579/Dual-Momentum-Trading-Bot`、`fmzquant/strategies` 等。默认保留所有权利，**不复制任何内容**。
- **版本漂移**：以上许可/星数/push 时间均为 2026-12-21 快照；实际改写前应固定 commit SHA 并复核该 commit 的 LICENSE。本次未记录 commit SHA（仅观察分支/推送时间），因此当前报告不构成任何代码再分发依据。

## 5. 优先短名单（精确链接）

1. [pst-group/pysystemtrade `systems/risk_overlay.py`](https://github.com/pst-group/pysystemtrade/blob/develop/systems/risk_overlay.py)（`get_risk_multiplier`、`multiplier_given_series_and_limit`）——最相关的"风险 overlay"参考；GPL-3.0，**只借公式/思想**。配套：[`systems/risk.py`](https://github.com/pst-group/pysystemtrade/blob/develop/systems/risk.py)、[`systems/positionsizing.py`](https://github.com/pst-group/pysystemtrade/blob/develop/systems/positionsizing.py)、[`systems/forecast_scale_cap.py`](https://github.com/pst-group/pysystemtrade/blob/develop/systems/forecast_scale_cap.py)。
2. [freqtrade `freqtrade/plugins/protections/max_drawdown_protection.py`](https://github.com/freqtrade/freqtrade/blob/develop/freqtrade/plugins/protections/max_drawdown_protection.py)——锁定/冷却期与"只禁新开仓"语义参考；GPL-3.0，**只借语义**。同目录另有 `cooldown_period.py`、`stoploss_guard.py`、`low_profit_pairs.py`。
3. [pmorissette/bt `bt/algos.py`](https://github.com/pmorissette/bt/blob/master/bt/algos.py)——`TargetVol`、`RunIfOutOfBounds`、`Or/And/Not/Require` 的条件门控与目标波动参考；MIT，可署名改写。
4. [ranaroussi/quantstats `quantstats/stats.py`](https://github.com/ranaroussi/quantstats/blob/main/quantstats/stats.py)——回撤/恢复/收益风险指标口径；Apache-2.0，按需署名。
5. [bankrollhunter/market-breadth](https://github.com/bankrollhunter/market-breadth)——A 股市场宽度（破线/交叉/拐头）概念参考，非 overlay，不采用；README 可直接打开。
6. 备选元数据：[quantopian/empyrical](https://github.com/quantopian/empyrical)（Apache-2.0，指标备选）、[dcajasn/Riskfolio-Lib](https://github.com/dcajasn/Riskfolio-Lib)（BSD-3，组合层，不适用）。

## 6. 局限与未验证

- **未运行任何回测/数据计算**：本报告不含收益、回撤、触发次数等实证结果；§3(a) 的阈值松紧是静态推演（【推断】），必须以 2015/2016/2018/2022 实际数据与网格报告为准，不得引用为本报告结论。
- **未找到 drop-in**：没有验证到可直接复用的 A 股黑天鹅 overlay 或 510300 验证 harness；结论是"自建薄层 + 借公式/指标/语义"，不是"已有公开实现所以不用自建"。
- **检索覆盖有限**：仅 6 条仓库搜索、未认证 code search 不可用、无中文关键词全覆盖；可能遗漏小型/中文仓库中的同类实现。
  - 已抽查源码的仓库只有 pysystemtrade、freqtrade、bt（class 名/docstring）、quantstats（函数名）、market-breadth（README）。
  - empyrical、Riskfolio-Lib、abu、qlib、crash monitor 等仅元数据或搜索片段，依赖与许可证细节未逐一验证。
- **依赖判断**：未安装/未运行任何候选库；"依赖重/不适用"基于 README 与项目定位，未做实际 import 验证。项目"纯 Python、无新依赖"约束下，本文所有建议均不要求新增运行时依赖（验证脚本可用标准库或项目已有依赖）。
- **访问异常**：
  - `robcarver17/pysystemtrade` 已重定向到 `pst-group/pysystemtrade`（用 `-L` 获取）。
  - pysystemtrade 两个 contents 请求曾返回 404，改用直接路径后 200。
  - freqtrade 保护文件名猜测 `max_drawdown.py`/`drawdown.py` 均为 404，实际文件名为 `max_drawdown_protection.py`（HTML tree/API 确认）。
  - 以上未把失败请求当作仓库不存在。
- **未覆盖的验证细节**：未读 bt/quantstats 自带测试，未确认其 `drawdown_details`/`recovery_factor` 精确公式；报告中的公式定义是通用口径，落地时以本报告 §3(c) 明示定义为准，不用"quantstats 也这么算"代替自证。
