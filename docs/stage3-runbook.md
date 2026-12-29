# Bubble 阶段 3 运行手册：风控层 + 永久组合核心（95%）+ 家庭 95/5 月供与总览

> **勘误块（2026-12-21 21:25 起，最高优先级；仅 `paper` 成交层随阶段 4 迁移）**
>
> 用户 2026-12-21 21:25 决定：旧 Stage 2 `paper` 与阶段 4 一起迁移为 **T 日收盘成交**（不再有次日 pending；`state.pending_order` 恒 `null`，非空旧状态显式拒绝；`orders.csv` 仍 **6 列**，`order_date=exec_date=T`；`stop_loss_price` 不再成交，止损由收盘条件承担；盘中止盈 `take_profit_price` 仍按日内区间；风控 clear/reduce 也按 T 日收盘执行）。**本手册下方仅 §1.4、§5 等 `paper`/旧 next-open 相关段落按新口径更新；阶段 3 的永久组合、家庭 95/5、`risk_study`/`risk.py` 的规则、已批准验证数字和“风控 overlay 未验证/不推荐默认启用”的结论全部不变。** 永久组合月末再平衡/贡献日仍按本设计在次一交易日**开盘**执行（属于阶段 3 资产配置口径，不是本次信号成交勘误对象）。**风控 overlay 仍未验证、不推荐默认启用（默认关闭）**。详见 `docs/rule-corrections.md`、阶段 4 设计 §4/§12.3.2、`task-B-report.md`。
>
> **数据快照补充**：Stage 4 已将 `data/cache/index/sh000001.csv` 扩展为 2010-01-04~2025-03-31（3700 行；本手册 §2.2 原写的 2733 行/2014-2025 为阶段 3 当时快照）。阶段 3 的规则、验证数字与风险-off 结论未因此改动或重算。

- 日期：2026-12-21（Asia/Shanghai）
- 适用：在本机 `C:/Users/July Workshop/Desktop/Target/Bubble V0.1` 操作、排查、验收 Bubble 阶段 3 CLI 的人或代理
- 依据：设计 `docs/superpowers/specs/2026-12-21-bubble-阶段3-风控与仓位管理-design.md`（§9–§11、§14–§16、§18）、`task-4/5/6/7/8-brief.md` 与实现报告、`docs/stage3-validation-report.md`
- 证据目录：`docs/superpowers/plans/phase3-briefs/validation-artifacts/`（真实回测、默认风险研究、网格、临时账本冒烟、测试输出）
- 配套：阶段 2 纸面账本细节（建账/晋级/自动运行/排障）仍以 `docs/stage2-runbook.md` 为准；本手册只写阶段 3 新增/变更部分
- 边界：当前是 **CLI + 纯函数 + 文件账本**；**不设计最终 exe 界面**（按设计 §18 留到 exe 阶段）；本文不承诺任何自动化真实联网或收益

> **当前状态提醒（2026-12-21，务必先读）**
>
> 1. **真实数据只到 2025-03-31**：`data/cache/index/sh000001.csv`、四只 ETF、`sh510300.csv` 均 2733 行（2014-01-02~2025-03-31）；`data/derived/breadth.csv` 3700 行（2010-01-04~2025-03-31）。**`breadth_online.csv` 尚未回填，2025-04 及以后没有数据**；真实“当前”运行前必须经 WorkBuddy 补数（§2.3）。
> 2. **`data/derived/cash_yield.csv` 不存在** → 永久组合用 **1.5% 年化 fallback**（`cash_yield_source="fallback"`，不是真实余额宝）；`risk_study` 现金固定不计息（0%）。
> 3. **真实 `data/portfolio/`、`data/paper/` 尚未创建**：Task 8 只在系统临时目录做过一次 2015→2025 临时账本 + household 冒烟（已清理）；**首次真实 `init/run` 尚未执行**，需用户授权后按本手册操作。
> 4. **风控结论**：默认候选阈值 `config/risk_rules.json` **未通过验证，不建议默认启用**（详见 `docs/stage3-validation-report.md` §5–§6）。设计 §14.13 已按 2026-12-21 验证结果改为“不推荐默认启用”（新增 §十九）；若用户知情后仍要启用，这是**未验证的保护性试验**，报告观察到全期收益/成本/MDD 明显恶化；不要写成“已验证有效”。`config/risk_rules.json` 本次未改，仍是候选默认。
> 5. 收尾全量测试（代码冻结后最终）**1794 passed in 40.77s**（`-W error`）；真实回测/风险研究/临时账本冒烟均完成（exit 0）；**未联网、未重抓数据、未创建定时任务、未做真实资金操作**。

---

## 1. 口径速览

### 1.1 三个账户 / 两个层

| 账户/层 | 目录（默认） | 谁管理 | 说明 |
|---|---|---|---|
| 永久组合核心（95%） | `data/portfolio/permanent/<portfolio_id>/` | `bubble.permanent` | 长期配置账户；**不做黑天鹅择时**；只按四类资产、15%–35% 边界、每月新钱、12 个月修复规则运行；不参与 `paper` 晋级 |
| 家庭月供/主动现金桶（5%） | `data/portfolio/household/<household_id>/` | `bubble.household` | 总月供 5,000 的 95/5 拆分：核心 4,750（由 core 记）、主动 250 进独立现金桶；**不自动买/不自动注入 paper**；只读总览 |
| 主动 paper 账本（阶段 2） | `data/paper/<book_id>/`（可多账本） | `bubble.paper` | 股票投机账本，可显式 `--risk-config` 启用风控；晋级/冻结/错误确认沿用阶段 2；**本阶段未自动从现金桶入金** |

- 三者**目录、文件、现金、报表完全独立**；`overview` 只做只读合并展示，不做跨账户调拨。
- 永久组合与阶段 2 的短线牛/熊、尾盘绝技、晋级完全无关；风险 overlay **只作用于阶段 2 投机账本**（含未来的主动仓），不作用于永久组合。

### 1.2 月供 95/5 与整体目标

- `config/permanent_portfolio.json` 保存总口径：`monthly_total=5000`、`core_share=0.95`（active=0.05）；`total_targets = {510880:0.125, 510300:0.075, 511010:0.25, 518880:0.25, cash:0.25, active:0.05}`。
- **每月 5,000 = 核心 4,750 + 主动仓现金桶 250**。核心只把 4,750 记入 `permanent` 账本/回测；250 只加到 `household` 的 `active_cash.json` 余额与 `contributions.csv` 的 `active_amount`。
- 家庭主口径（`overview`）：**5% 主动 + 95% 永久核心**；整体目标 **股票 25% / 债 25% / 金 25% / 现金 25%**；边界 `15%–35%`（严格 `<15%` 或 `>35%` 才告警）；主动现金桶与主动账本现金都计入“现金”；实际股票暴露可能因主动现金未部署而低于 25%，总览如实展示，不伪造满仓。
- 永久组合**核心内部执行权重**（总口径核心权重 ÷ 0.95，只用于核心引擎/明细，**不是**家庭口径）：510880 13.1579% / 510300 7.8947% / 511010 26.3158% / 518880 26.3158% / 现金 26.3158%；宽类 股票 21.0526% / 债 26.3158% / 金 26.3158% / 现金 26.3158%。

### 1.3 永久组合核心运行规则（必须知道）

- **日历**：上证指数 `sh000001` 交易日为唯一权威日历；四个 ETF（510880/510300/511010/518880）每个指数交易日必须有行；缺行硬失败；有行但 `volume<=0/NaN` 或 `tradestatus=0` 为停牌（可盯市、不可成交）。
- **贡献日**：首处理日 + 之后每个自然月的第一个指数交易日；金额核心 4,750。首次 run 从 `start_date` 起补齐（无 10 天限制），之后漏跑单次最多补 **10 个指数交易日**（超过报错、不推进）。
- **现金地板**：目标现金 = 26.3158% × 当日开盘核心权益；贡献日先撮合前一日 pending，再记入现金；只有现金高于目标时才按缺口从大到小买整手；买后（扣全部成本）现金不得低于目标额；否则不买/跳过；不卖资产；非贡献日不因闲置现金主动买（除非完整再平衡）。
- **月末/再平衡**：每月最后一个指数交易日的**收盘**检查宽类权重；越界累计 `months_outside_band`（严格 `<15%` 或 `>35%`）；连续达到 12 且仍越界 → **次一交易日开盘**完整调回目标（先卖后买、整手、T+1、停牌/涨跌停不成交；卖单失败不假设回款、不预支买入）；本次再平衡被拦截 → 仅在下一个月末仍越界且计数 ≥12 时重试；未成交写 `expired`；边界内计数清零。
- **月末 ≠ 自然月最后一天**：例：2025-01-31 春节休市，2025 年 1 月末是 **2025-01-27**；2025-02-28 是 2 月末；2025-03-31 是 3 月末。
- **成本**：`bubble.cost.DEFAULT_PARAMS`（佣金 3‰ 最低 5 元、卖出印花税 0.5‰、过户费 0.01‰、滑点 0.1%，含 ETF 卖出印花税，保守）；不调低。
- **现金收益**：优先 `data/derived/cash_yield.csv`（逐处理日精确匹配；任一缺失整天整次 fallback）否则 `cash_fallback_annual_yield=1.5%` 常数；首日不计息；每日开盘前对上一处理日收盘现金按 `(1+y)^(Δdays/365)-1` 计息。
- **qfq 锚点**：每个 ETF 记录上次成功运行日 `close_qfq`；下次对比相对偏差 >1e-6 → 硬失败“前复权基准变动/疑似除权除息”，需人工核对。
- **不写未来**：t 日收盘判定、t+1 开盘成交；`--date` 必须是实际且已覆盖的指数交易日；不静默缩短区间。

### 1.4 风控层（仅 `bubble.paper`；当前未验证）

- 风控是阶段 2 投机账本的**可选**层：新账本建账时显式 `--risk-config <json>` 才启用；**未传的账本不启用风控**（`book.json` 不写 `risk`，`state.json` 仍 9 键，CSV 表头不变）；所有 `paper` 账本（无论是否启用风控）成交层均按已迁移的 **T 日收盘成交**规则，没有次日 pending。
- 状态：`normal/insufficient/reduce/clear`；`reduce` 进入时目标固定为 `floor(shares×(1-reduce_fraction)/100)×100`（默认 0.5 → 100→0、300→100、500→200；进入时算一次，状态期间不重算）；`clear` 全卖；`recovery_days=5`、`market_close > ma20` 且无 reduce/clear 触发才恢复；`insufficient` 只禁新开仓，不阻挡 owner 退出（`exit`/`stop_loss`/`take_profit_condition`，T 日收盘成交）或盘中止盈（仅 `take_profit_price`，按 `max(open,tp)`）；旧 `stop_loss_price` 已不成交；只有实际生成风控卖单才置 `latch`；空仓触发不置 latch。
- 部分卖出：风控 `risk_reduce` 按 T 日收盘价执行部分卖，成交/委托股数为实际成交，落 `orders.csv`/`trades.csv`（`order_date=exec_date=T`）；**不再有 `pending_order.shares` 隔夜部分卖单**（`pending_order` 恒 `null`）；余额 >0 保留 `buy_date`/`owner_spec`；CSV 表头不变。`stop_loss_price` 仅兼容校验/求值、不再成交；`take_profit_price` 仍为盘中止盈。
- 风控事件：`risk_trigger`（进入 reduce/clear 或升级）、`risk_recover`（回 normal）、`risk_block_buy`（本会买但被风险态压制）；`run` 事件追加 `risk_*` 字段；`state.json` 追加 `risk_level/risk_target_shares/risk_calm_days`。
- **当前建议**：`config/risk_rules.json` 候选阈值在 2015–2025 510300 上**未通过验证，不建议默认启用**；新增主动账本是否启用由用户在知情下决定（见 §5.3 与验证报告 §5.7、§6.5）。

---

## 2. 环境、目录与前置条件

### 2.1 解释器、工作目录、编码

```powershell
Set-Location 'C:\Users\July Workshop\Desktop\Target\Bubble V0.1'
$py = 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe'
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
& $py --version            # 3.13.x（项目解释器）
& $py -m bubble.permanent --help
```

- **所有命令必须用项目解释器**（PATH 里的 python 3.14 没有 pytest）；本文用 `& $py -m bubble.xxx ...`。
- 命令都在仓库根目录执行；相对路径按当前工作目录解析（`--json-out`/`--markdown-out` 等）；账本默认根是绝对路径（§13）。
- 中文在 Windows 终端可能乱码；重定向/报告请以 `--json-out` 的 UTF-8 JSON 为准。
- 工作区是非 git 仓库：**不要 git init/commit/push**；只改工作区内；不删 `.workbuddy`、`stock data/`；受保护 6 模块与既有断言不动（见 `docs/handoff/dsh-to-workbuddy-switch-rules.md`）。

### 2.2 当前数据状态（2026-12-21）

| 数据 | 路径 | 现状 | 用途 |
|---|---|---|---|
| 指数日历 | `data/cache/index/sh000001.csv` | 2733 行，2014-01-02~2025-03-31，snapshot 2026-12-21，baostock | 永久组合/风控权威日历与信号 |
| 4 只 ETF | `data/cache/etf_bs/{sh510880,sh510300,sh511010,sh518880}.csv` | 各 2733 行，同区间，无 NaN，tradestatus 全 1 | 永久组合核心；510300 兼风险代理/基准 |
| 历史广度 | `data/derived/breadth.csv` | 3700 行，2010-01-04~2025-03-31；`date,up_count,limit_down_count,total` | 阶段 2 场景 + 风控 `limit_down_*` |
| 在线广度增量 | `data/derived/breadth_online.csv` | **不存在**（需 WorkBuddy 回填 2025-04-01 起） | 阶段 2/主动风控当日广度 |
| 现金收益 | `data/derived/cash_yield.csv` | **不存在** → fallback 1.5%（`risk_study` 固定 0%） | 永久组合现金计息 |
| 真实账本 | `data/portfolio/`、`data/paper/` | **均不存在**（未创建） | 真实运行需用户授权 |

- 缓存路径默认 `data/cache`：指数 `<cache-dir>/index/`，ETF `<cache-dir>/etf_bs/`；`--cache-dir` 可覆盖。
- **`--source cache` 严格只读，缺/旧/损坏直接报错，绝不联网**；`--source auto` 缓存优先、缺失才联网；`--refresh` 强制重抓且不能与 `--source cache` 同用。

### 2.3 真实当前运行前：必须由 WorkBuddy 补数（Tushare 广度 + 数据更新）

> 本次 Task 8 未联网、未回填。下面任一项未完成，就不能进行“当前日期”的真实运行；只能做离线测试/只读历史回测。

1. **广度回填（必须，WorkBuddy Tushare）**：`breadth.csv` 只到 2025-03-31；须用 Tushare MCP 按 `docs/stage2-runbook.md` §2 回填 `2025-04-01` 至启动日每个交易日到 `data/derived/breadth_online.csv`（`date,up_count,limit_down_count,total`）。`paper run` 默认需要目标日前 120 自然日全覆盖；启用了风控的主动账本还需要 `limit_down_count`、`total` 与 `up_count`。回填前先核对 `daily_basic.limit_status` 5/6 语义；不确定就停并上报，不要编数据。
2. **指数/ETF 数据更新**：baostock 数据只到 2025-03-31；需要更新时运行 `permanent run --source auto`（缓存缺失才联网）或 `--refresh`（强制重抓），或由 WorkBuddy/用户授权后把新缓存落盘到 `data/cache/index/sh000001.csv` 与 `data/cache/etf_bs/*.csv`。`--source cache` 不懂“自动补抓”。真实复权基准变化会被 qfq 锚点守卫拦截。
3. **真实运行授权**：首次创建 `data/portfolio/permanent`、`data/portfolio/household`、`data/paper` 属于真实运行；本次未执行。先让用户明确授权/确认启动日，再按 §7.1 执行。
4. **现金收益真实序列（可选）**：若 WorkBuddy/用户提供 `data/derived/cash_yield.csv`（见 §2.4），放入后重跑受影响的回测/账本数字；否则一律按 1.5% fallback 标注。

### 2.4 现金收益文件（可选）

- 路径：默认 `data/derived/cash_yield.csv`，或用 `permanent run/backtest --cash-yield-path PATH` 指定。
- 支持格式：`date,annual_yield`（年化小数，如 `0.015` = 1.5%）或 `date,daily_yield`（日收益小数）；两列都有时优先 `annual_yield`。缺失/空/仅表头 → fallback；文件存在但坏列/坏日期/负值/非有限 → 硬失败（先修正）；不要求文件覆盖任何区间，由消费方逐处理日精确匹配校验，任一处理日缺失 → 整次回退并记录 `missing_dates`。
- 计息口径：相邻处理日自然日间隔 Δdays，`rate=(1+y_day)^(Δdays/365)-1`；`y` 取当前处理日；首处理日 rate=0（不计息）；不计入交易成本。
- **没有文件 → `cash_yield_source="fallback"`**，年化 1.5% 常数；`status`/回测/事件都显示 `fallback` 并给出原因。不要把 fallback 说成真实余额宝；不要把伪造/稀疏文件标成 `file`（实现会整次 fallback 并记录 `missing_dates`）。
- `risk_study` 的现金收益固定为 0，**不读** `cash_yield.csv`；不要把它与永久组合的现金利息收益直接横比。

---

## 3. 永久组合核心 CLI（`bubble.permanent`）

子命令仅：`init`、`run`、`status`、`ack-error`、`backtest`；成功返回 0，错误打印 `错误：…` 到 stderr 返回 2。**没有 `overview`**（总览由 `bubble.household` 提供）。

### 3.1 `init`：创建核心账本（真实运行需授权）

```powershell
# 默认：核心初始 0，月供总额 5000 → 核心 4750/月；起点 2015-01-05
& $py -m bubble.permanent init --portfolio P1 --start-date 20150105

# 若总初始资金 10 万（核心层 = 总初始 × 95% = 95,000）：
& $py -m bubble.permanent init --portfolio P1 --start-date 20150105 --initial-capital 95000

# 可选：--config <总口径配置>、--today YYYY-MM-DD（建账日期，默认本机今天）、--portfolio-root <dir>
```

- `--portfolio`：必须匹配 `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`（ASCII）；已存在目录（含空目录）拒绝覆盖、失败不留半成品。
- `--start-date`：`YYYYMMDD` 或 `YYYY-MM-DD`；可非交易日（如长假中 2025-01-28）；首次 run 按回看确认首处理日（§7.3）；数据头部缺失/早于数据边界且无证据 → 报错，不静默挪首日。
- `--initial-capital` 是**核心层金额**（= 总初始 × core_share）；核心层 100% 入核心，不再乘 95%；种子 `state.cash`；首日 `initial` 现金流同额。默认 0。
- `--config` 省略 = `config/permanent_portfolio.json`；配置 10 键快照写入 `portfolio.json`；之后改 config 不影响已建账本；`monthly_total` 仍为 5000（核心月供由 core_share 派生 4750）。
- 成功输出账本目录、起点、核心初始资金、月供计划（核心 4750 + 主动 250 不进本账本）与下一步。
- 不创建 `.lock`；`init` 只在账本根（默认 `data/portfolio/permanent`）下创建文件，不写缓存/派生数据/paper。

### 3.2 `run`：推进账本（每日手动/调度触发）

```powershell
# 日常（目标日省略 = 今天；数据只到最新交易日时回落到它并告警 target_covered=False）
& $py -m bubble.permanent run --portfolio P1

# 显式目标日（必须是指数交易日且在覆盖内；推荐日常由调度传明确日期）
& $py -m bubble.permanent run --portfolio P1 --date 20250331

# 离线只读缓存（不触网；本次 Task 8 全部真实运行用这个）
& $py -m bubble.permanent run --portfolio P1 --date 20250331 --source cache

# 联网/补数据（缓存优先，缺失才联网；--refresh 强制重抓；不能与 --source cache 同用）
& $py -m bubble.permanent run --portfolio P1 --source auto
& $py -m bubble.permanent run --portfolio P1 --refresh

# 自定义缓存根 / 现金收益文件 / 账本根
& $py -m bubble.permanent run --portfolio P1 --cache-dir data/cache --cash-yield-path data/derived/cash_yield.csv --portfolio-root data/portfolio/permanent
```

- **首次 run**：从 `start_date` 起的第一个指数交易日补齐到目标日，**没有 10 天上限**；不会因为第一次 run 晚于 start_date 而漏贡献/计息/月末检查。本次临时冒烟 `init --start-date 20150105` → `run --date 20250331` 一次补齐 **2488 日**（约 6 秒）。
- **后续补跑**：`(last_run_date, 目标日]` 超过 **10 个指数交易日** → 报错“超过单次补跑上限 10 天”，不推进；分段 `--date` 补跑。
- **显式 `--date`**：必须是实际且已覆盖的指数交易日；早于 start_date/last_run_date、非交易日、超出覆盖、指数缺口、ETF 缺行/NaN、qfq 漂移等 → 返回 2、追加恰好一条 `error` 事件、**不推进任何 state/CSV/portfolio**。`--date` 省略：`requested=today`；若 today 不是已覆盖交易日则回落到最新指数交易日并 `target_covered=False` + stderr 告警；若 today 是已覆盖交易日则 `target_covered=True`、无告警。
- **no-op**：显式 `--date == last_run_date`（或 date=None 解析后已最新）→ 打印“无操作”，不取 ETF、不写文件、不追加 run 事件。
- 注意：当前数据止于 2025-03-31；若以 2026-12-21 作为“今天”不带 `--date` 运行，会回落到 2025-03-31 并输出 `target_covered=False` 告警（**不是错误**，但说明数据未到 today）。真实日常调度应传明确目标日或先更新数据。
- **`--source cache`**：严格只读；指数缓存覆盖 `[max(start-30d, cache_min), min(horizon, cache_max)]`，ETF 必须精确覆盖首处理日~目标日且 `source=baostock`；缺/旧/损坏直接报错；**验证不触网**。
- 成功输出：运行区间、权益/现金、本次投入、越界月数、成交/委托/事件数、现金收益来源；`status` 看最近运行/贡献/错误。
- `run` 不自动 `ack-error`；有未处理错误会提示（未处理错误不阻塞后续 run，但应在 status 中查看）。

### 3.3 `status`：只读查看

```powershell
& $py -m bubble.permanent status --portfolio P1
```

- 只读、不加锁、不写文件；显示：最新权益与资产明细、核心内部实际/目标权重、总口径换算（×core_share，辅助；主动 5% 独立账户）、四类边界与连续越界月数、最近月末检查、最近运行/最近贡献、现金收益来源（fallback 会显示）、未处理错误、持仓明细与锚点价。
- 无记录时打印“尚无净值记录”。
- 启动一致性自检（只读）：文件齐全、schema、锚点、state、equity 行数=交易日、末行=last_run_date、TWR 复算一致等；任一失败报“账本不一致…需人工核对”，不要绕过。

### 3.4 `ack-error`：确认错误事件

```powershell
& $py -m bubble.permanent ack-error --portfolio P1 [--today YYYY-MM-DD]
```

- 有未处理错误 → 追加一条 `error_ack` 并打印“已确认 N 条”；无未处理错误 → 打印“没有未处理错误事件，无需确认”，字节不变（幂等）。
- 确认后 `status`/下次 `run` 的未处理错误归零。**先排查错误原因**（缺数据/非交易日/超上限/qfq 漂移等）再 ack；不要用 ack 掩盖未查清的问题。`ack-error` 不做全量一致性自检（便于先确认错误）。

### 3.5 `backtest`：内存回测（不写账本）

```powershell
& $py -m bubble.permanent backtest --portfolio STAGE3-VALIDATION --start 20150105 --end 20250331 `
  --source cache --today 2026-12-21 `
  --json-out docs/superpowers/plans/phase3-briefs/validation-artifacts/permanent_backtest_2015_2025.json `
  --markdown-out docs/superpowers/plans/phase3-briefs/validation-artifacts/permanent_backtest_2015_2025.md
```

- 纯内存，不写/不读账本、不需要先 `init`；`--portfolio` 仅是报告标签；`--json-out`/`--markdown-out` 可选（父目录自动创建，全部计算成功后才写；失败不留文件）。
- 默认 `--start 20150105 --end 20250331`；`--initial-capital 0`（主分支初始，核心层口径）；`--monthly-total 5000`（总月供；核心 = ×0.95 = 4750）；`--core-share 0.95`（覆盖会等比缩放核心权重，一般不改）；`--benchmark-code 510300`（传 `""` 关闭）；`--config`；`--source {auto,cache}`；`--refresh`（仅 auto）；`--cache-dir`；`--cash-yield-path`；`--today`（报告生成日期）。
- 输出：主分支（initial + monthly_total，核心×core_share）与固定本金分支（固定 initial=100,000、monthly=0、`is_contribution_day=False`，纯核心对照）+ 510300 买入持有基准（同现金流）+ TWR/年化/TWR MDD/权益 MDD/波动/费用/现金利息/年度/压力年/再平衡/权重/notes。
- `--end` 必须是实际且被覆盖的指数交易日（非交易日/超数据 → 返回 2，不静默缩短）；`--start` 非交易日需回看覆盖（数据头部缺失 → 返回 2）。
- **只反映缓存数据到 2025-03-31 的历史**；详见 `docs/stage3-validation-report.md` §4。

### 3.6 核心账本文件与“不要手改”清单

`<portfolio-root>/<id>/`：`portfolio.json`、`state.json`、`equity.csv`（13 列：核心 10 列 + `cash_yield,months_outside_band,twr`）、`trades.csv`、`orders.csv`、`cashflows.csv`（`date,kind,amount`；`kind∈{initial,contribution}`，无提现）、`events.jsonl`、运行期短暂 `.lock`。

- 不要手工编辑任何账本文件/CSV/events；损坏/不一致 → 启动自检拒绝继续，需人工核对。`status`/`init` 不加锁；`run`/`ack-error` 短暂持锁。
- `portfolio.json["unverified_tail"]` 非 null 不是错误（见 §7.4）；`cash_yield_source` 可能是 `file/fallback/mixed/null`。
- `equity.csv` 的 `twr` 是累计 TWR 收益率（小数；0.05=5%），不是财富指数；TWR 回撤与权益回撤是两列不同口径（§9.3）。
- 原子写：单文件临时文件+fsync+replace；一次 run 按 `equity→trades→orders→cashflows→events→state→portfolio` 顺序替换；中途崩溃由下次启动自检拒绝继续，不静默用半截账本。

---

## 4. 家庭 95/5 月供与总览 CLI（`bubble.household`）

子命令仅：`init`、`run`、`status`、`overview`。**家庭侧没有 `ack-error`**（错误事件永久保留并在 status/overview 提示，需人工处理/后续阶段再加）。默认根：`data/portfolio/household`、`data/portfolio/permanent`、`data/paper`。

### 4.1 `init`：建家庭账本（核心账本必须已存在且一致）

```powershell
# 核心 P1 已 init/run 后；start_date 必须等于核心 start_date；月供/份额默认沿用核心快照
& $py -m bubble.household init --id H1 --core-portfolio P1 --start-date 20150105

# 可选：登记已有/未来的主动 paper 账本（可重复；只校验 id，不要求当前存在）；显式传月供/份额必须与核心一致
& $py -m bubble.household init --id H1 --core-portfolio P1 --start-date 20150105 --active-book b1
```

- 参数：`--id`（家庭账本 ID，1~64 字符，字母/数字开头）、`--core-portfolio`（已存在核心 ID）、`--start-date`（必须等于核心 `start_date`）、`--monthly-total`（默认沿用核心 5000；显式传必须与核心一致）、`--core-share`（默认 0.95；显式传必须与核心一致）、`--active-book`（可重复）、`--today`、`--household-root`、`--permanent-root`、`--paper-root`。
- 校验核心存在且一致；`--active-book` 不创建 paper 账本；不写核心；不复用已存在目录（拒绝覆盖、失败不留半成品）。输出：账本目录、核心账本/起点/已处理天数、月供计划 5,000 → 核心 4,750 + 主动 250、现金桶 0、关联主动账本。
- 主动现金桶初始 0；`household.json`、`active_cash.json`、`contributions.csv`、`events.jsonl` 创建。

### 4.2 `run`：记月供（核心先跑）

```powershell
# 目标日省略 = 核心最新已处理日；第一次 run 会补齐核心已处理的全部日期（没有 10 天上限）
& $py -m bubble.household run --id H1

# 显式目标日（必须已被核心账本处理；不可回退）
& $py -m bubble.household run --id H1 --date 20250331
```

- 家庭 run **只读核心 `equity.csv` 的已处理交易日**作为日历，不联网、不取行情；不写核心/不写 paper。
- 贡献日 = 核心日历中每个自然月第一行（首月=核心首处理日）；每笔 `total=5000, core=4750, active=250`；核心 4,750 由永久账本 `cashflows.csv` 自行记录，家庭只读核对；主动 250 只加到 `active_cash.json` 余额 + `contributions.csv`。
- 首次 run 处理 `start_date`~目标日全部核心交易日（无 10 天限制）；之后只处理 `(last_run_date, target]`，若需补 **>10 个核心交易日** → 报错且不推进，需 `--date` 分段补跑（核心本身也受 10 天上限）。
- 幂等：同日重复 = no-op（字节不变）；目标日早于家庭 `last_run_date` → 错误（不可回退）；显式 `--date` 未处理/非交易日 → 错误。
- 计划核对：既有 `contributions.csv` 与 95/5/金额不一致 → run 拒绝并只追加 error；`overview/status` 只告警。
- 核心未处理 error 不阻塞家庭 run，但会在结果/`status`/`overview` 警告（不静默当完整）。
- 落盘顺序：`contributions.csv → active_cash.json → events.jsonl`；失败时仅追加一条 error，不推进。运行期 `.lock` 短暂存在；冲突报错不写 error。

### 4.3 `status`：只读状态

```powershell
& $py -m bubble.household status --id H1
```

输出：家庭/核心运行日、月供计划、现金桶余额/累计/最近入账、贡献笔数与核心 `cashflows.csv` 核对（2015→2025 首跑为 123 笔；`initial` 单列不参与 95/5 核对）、关联主动账本、核心最新权益/未处理错误、补跑状态（待补核心日、下次入账月供日，`up_to_date`）、警告/未处理错误。只读、不加锁。

### 4.4 `overview`：只读合并总览（未来 exe 首页数据源）

```powershell
& $py -m bubble.household overview --id H1
```

- **只读、不写文件、不交易、不调拨**；主口径 5% 主动 + 95% 永久核心；整体目标股票 25/债 25/金 25/现金 25；边界 15%–35%。
- 合并：股票 = 核心 510880+510300 市值 + Σ ok 主动账本股票市值；债/金 = 核心；现金 = 核心现金 + 主动现金桶余额 + Σ ok 主动账本 `state.cash`；总权益 = 核心 equity + 桶余额 + Σ ok 主动账本 equity；权重 = 金额/总权益；严格 `<15%` → `below_min`，`>35%` → `above_max`（15%/35% 恰好不告警）。
- 主动账本状态：`ok` 计入；`missing/ambiguous/error` 按 0 计入 + warning；`stale` 按最后市值计入 + warning；`not-run` 按 `state.cash` 计入现金 + info；`frozen` 按最后状态计入 + warning；不因单个主动账本问题中断总览。
- `overview` 输出包含：`targets.overall/band/accounts`、`overall`（实际权重/金额/偏差/告警/`within_band`/总权益）、`accounts`、`core` 明细（含内部归一化权重/目标，仅 drill-down）、`active`（现金桶/账本明细/未投入现金）、`contributions`（7 项核对 `consistent`）、`issues/warnings/notes`。
- 月供 95/5 不一致、核心领先、主动现金桶对不上等 → `checks` 失败项 + warning；不静默补齐。核心损坏/缺失 → 直接报错（不拼假总览）。
- 手动划入主动账本的限制见 §4.5。

### 4.5 主动现金桶、手动划转与人工对账（重要）

- `household run` 只把每月 250 记入 `active_cash.json` 余额；**不自动注入旧 `paper` 账本、不自动买入/建账**。
- 主动账本需要用户单独 `bubble.paper init`（可用 `--capital` 指定初始资金），然后可 `household init --active-book <id>` 登记（`init` 时不存在也可；后续出现即纳入）。
- **V0.1 不跟踪/扣减从现金桶手动划入主动账本的资金**：`overview` 同时把桶余额与主动账本现金计入现金；若已手动划款而未对账，会重复计入。**请人工核对**（例如把已划入金额视为“桶余额应减去”的记录，或只把未划入部分留在桶说明里——本模块不会自动处理；`notes`/`warnings` 有提示但不修复）。
- 若不想用主动账本：`overview` 显示主动仓仅现金桶（未部署，计入现金）；本次临时冒烟：123 期 × 250 = 30,750，总权益 844,070.55，股票 19.98% 在 15–35% 内，无告警。
- 后续若要“每月自动划入已有主动账本/自动对账”需 Stage 4/5 另设计，不在 V0.1。

---

## 5. 主动 `paper` 账本与可选风控（`--risk-config`）

> 阶段 2 的建账/晋级/冻结/定时/排障细节仍看 `docs/stage2-runbook.md`；这里只列阶段 3 的变更与风控用法。**本次未创建真实 `data/paper/` 账本，也未做真实 paper 风控数据运行。**

### 5.1 建账（启用风控必须显式传 `--risk-config`）

```powershell
# 不启用风控（仅无风控层；成交与 CLI 文案按已迁移的 Stage 2 收盘口径）
& $py -m bubble.paper init --book b1 --code sh600031 --spec stages/尾盘绝技.signal.json --capital 100000

# 启用风控（阈值快照写入 book.json 的 "risk"；之后 run 不再传 --risk-config）
& $py -m bubble.paper init --book b1 --code sh600031 --spec stages/尾盘绝技.signal.json `
  --capital 100000 --risk-config config/risk_rules.json

# 临时账本/离线验证可用 --paper-root 指到系统 temp；不要拿真实账本做试验
& $py -m bubble.paper init --book b1 --code sh600031 --spec stages/尾盘绝技.signal.json `
  --risk-config config/risk_rules.json --paper-root "$env:TEMP\bubble_paper_smoke"
```

- `init` 参数：`--book`（ID 字母/数字开头，1~64 字符）、`--code`（如 sh600031）、`--spec`（信号 JSON，相对路径按项目根解析）、`--capital`（默认 100000）、`--risk-config`（可选；相对路径按项目根解析）、`--paper-root`。
- 启用时：`book.json["risk"]` = 校验后的配置快照；初始 `state.json` 追加 `risk_level="insufficient"`、`risk_target_shares=null`、`risk_calm_days=0`；输出多一行“风控规则：已启用（配置 …，阈值快照已写入 book.json）”。
- 未启用：`book.json` 不写 `risk`、`state.json` 仍 9 键、`equity.csv`/`trades.csv`/`orders.csv` 表头不变；成交层仍是已迁移的同日 T 日收盘，`run` 的“下一委托：无…”、`status` 的“次日委托 无…”等 CLI 文案按 Stage 2 新口径。
- `--risk-config` 必须经 `load_risk_config` 严格校验（缺键/未知键/坏值 → error，且不建目录）；可用自定义 JSON 做研究（不要静默改 `config/risk_rules.json`）。
- 启用风控的账本需要 `breadth` 含 `total`（旧无风控账本不要求）；默认需要约 60 交易日 index+breadth 预热；`paper run` 默认窗口 120 自然日（约 80+ 交易日）；若把 `warmup_days`/`ma_window` 调到 >~80，`run_book` 会自动扩窗 `ceil(max(...)*1.7)+14` 自然日，须保证数据覆盖更早起点，否则按既有覆盖校验硬失败并写 error。

### 5.2 `run` / `status` / `ack-error` / `promote`

```powershell
& $py -m bubble.paper run --book b1                     # 默认今天；--date 指定目标交易日
& $py -m bubble.paper run --book b1 --date 20250331
& $py -m bubble.paper status --book b1
& $py -m bubble.paper ack-error --book b1
& $py -m bubble.paper promote --book b1 --to validated --confirm
```

- **`run` 不接受 `--risk-config`**（沿用 `book.json` 快照；改 `config/risk_rules.json` 不会影响存量账本；要换规则必须新建账本）。
- `paper run` 数据参数（阶段 2 原有）：`--data-source {auto,baostock,akshare,cache}`、`--refresh`（不能与 cache 同用）、`--cache-dir`、`--breadth-history`（默认 `data/derived/breadth.csv`）、`--breadth-online`（默认 `data/derived/breadth_online.csv`）、`--paper-root`。**启用风控后仍需日常更新广度**（WorkBuddy Tushare），否则硬失败。
- 启用时 `status` 多一行“风控状态：<level>（…）”；`run`/no-op 追加“风控：<level>（目标持股 N 股/无，恢复计数 n）”；未启用风控的账本不打印风控行，成交/下一委托文案按 Stage 2 新版。
- `ack-error`/`promote`/锁定/一致性/qfq 锚点/晋级阈值均沿用阶段 2；`promote` 复制账本时自动带上 `risk` 快照、`state` 风控字段、含 `shares` 的历史委托/成交。
- 风险状态持续期间可能多次卖/买（失败重试）；`risk_trigger`/`risk_recover`/`risk_block_buy`、`order_generated.risk_reduce/risk_clear` 等事件写在 `events.jsonl`；`equity.csv` 不新增风控列；若需当日风险态看 `state.json`/`events`/`run` 返回（`risk_enabled/risk_level/risk_target_shares/risk_calm_days`）。

### 5.3 风控启用建议（与验证结论一致）

- **Task 8 明确结论**：默认 `config/risk_rules.json` 未通过 2015–2025 真实历史验证（全期收益 -17.12%/-20.37% vs buy_hold +28.23%、全期 MDD 更深、成本高、whipsaw 多）；**不建议默认启用**。详见 `docs/stage3-validation-report.md` §5.7、§6.5。
- 因此对**新主动账本**：本手册**不把 `--risk-config config/risk_rules.json` 写成“已验证推荐默认”**；设计 §14.13 已按验证结果改为不推荐默认启用。用户知情后仍要启用时，必须把它当作**未验证的保护性试验**；若追求“已验证”才启用，则当前应不启用（建账省略 `--risk-config`），或只做小仓位试验。
- 任何阈值变更（包括网格里看起来收益更高的 P6-rec10）都不应默默写入 `config/risk_rules.json`；必须重跑样本外/前瞻验证并留档（见 §6.3）。
- 无 `risk` 字段的账本永远保持风控关闭；不要为了“统一”去改旧账本文件（成交层仍按已迁移的 T 日收盘规则）。

### 5.4 风控行为要点（排查时对照）

- 收盘评估（用 ≤t 的指数/广度/ETF）；`normal/insufficient` 100%；`reduce` 目标为进入时固定 `floor(shares×(1-reduce_fraction)/100)×100`（100→0、300→100、500→200；默认 0.5）；`clear` 目标 0；恢复需连续 `recovery_days` 日 `market_close>ma20` 且 raw normal。
- 只有实际生成风控卖单（`shares > target`）才置 `latch=true`；空仓触发不置；`reduce` 且 `shares <= target` 不卖、不置；`insufficient` 只禁买，不阻挡 `owner_spec` 退出/盘中止盈（仅 `take_profit_price`；`stop_loss_price` 已不成交）；风险状态期间绝不买入。
- 风控卖单被停牌/涨跌停/T+1 拦截 → `expired`（不扣成本、不记成交、不顺延）；只要 T 日收盘仍要求更低暴露，下一交易日按当时数据/新权益重算目标，并在 T 日收盘执行新卖单；若状态先恢复 normal 则不强制卖。普通买单（`entry`）被拦截 `expired`，不自动顺延；风险态期间不产生买入。T+1 在执行层强制：T 日买入当日不可卖，下一交易日起可卖；风控 clear/reduce 与 owner 退出均按 T 日收盘价执行。
- 委托/成交/成本沿用 `DEFAULT_PARAMS`（含 ETF 卖出印花税，保守）；部分卖出实际成交股数落 `orders.csv`/`trades.csv`；见 `task-6-report.md` §2–§3。

---

## 6. 风险验证 CLI（`bubble.risk_study`）

> 研究工具，**不写账本、不参与日常运行**；用于复核/重新校准风控阈值。当前结论见 `docs/stage3-validation-report.md`。

### 6.1 标准运行（默认候选，三模式，严格只读缓存）

```powershell
& $py -m bubble.risk_study --start 20150105 --end 20250331 --source cache `
  --modes buy_hold reduce_clear clear_only `
  --json-out docs/superpowers/plans/phase3-briefs/validation-artifacts/risk_study_default.json
```

- 参数：`--start`/`--end`（必填；`YYYYMMDD` 或 `YYYY-MM-DD`；研究区间）、`--risk-config`（默认 `config/risk_rules.json`；严格校验）、`--json-out`（完整对比，含 daily/trades/episodes；约 6.1 MiB）、`--source {auto,cache}`（默认 auto；本次真实运行用 cache）、`--warmup-start`（默认 start 前一年 1 月 1 日；2015-01-05 → 2014-01-01）、`--breadth`（默认 `data/derived/breadth.csv`）、`--index-cache-dir`（默认 `data/cache`；其下 `index/`）、`--etf-cache-dir`（默认 `data/cache/etf_bs`；其下 `sh510300.csv`）、`--initial-capital`（默认 100000；>0）、`--modes`（默认全部三模式）。
- 数据要求（`--source cache`）：指数覆盖 `warmup_start..end`、510300 ETF 覆盖 `warmup_start..end`（先缓存/一次落盘 2014-01-01~2025-03-31，避免短区间覆盖写；`fund_data` 缓存不合并分段）、`breadth.csv` 覆盖研究窗口的每个指数交易日并含 `total`。缺覆盖/缺行/坏值 → 报错、返回 2、不写半截 JSON。
- 输出：中文摘要（每模式全期+分年、触发/原因/whipsaw、两种漏触发口径、误触发/成本、起始行、部分年注记）+ 完整 JSON。完整 JSON 结构：`meta`（start/end、trading_days、warmup_rows、config、cost_params、notes）与 `results.{buy_hold,reduce_clear,clear_only}`（`metrics`、`trades`、`episodes`、`daily`）。
- 2025 只有 57 个交易日 → 年化被 252 放大；报告注明。`risk_study` 现金不计息、无外部现金流；成本含卖出印花税（保守）。

### 6.2 读取结果时必看的口径

- **起始状态**：研究首日开盘暴露沿用 start 前最后收盘状态；真实数据 2014-12-31 收盘 clear → 2015-01-05 以 0% 起步（首 8 个交易日空仓，2015-01-15 才买回）；不是“2015-01-05 满仓起步”。
- **whipsaw**：恢复 normal 后 60 交易日内再次进入可行动状态；同风险段升级/延续不重复计（reduce_clear 22、clear_only 10 为修复后口径）。
- **漏触发两口径**：ATH 周期（2 笔；两 overlay 漏 0/2，但低估水下回撤）与局部摆动（8 笔；reduce_clear 0/8、clear_only 2/8）。不得只引用 ATH 0/2。
- **expired**：真实 510300 窗口 0 笔；失败重试仅离线单测覆盖。
- `--json-out` 是完整证据；只读摘要时请看 `results[mode].metrics`；`episodes` 的 `entry_date` 是收盘进入日、`exit_date` 是离开该档首日、`duration_days` 是该档停留交易日数。

### 6.3 自定义阈值研究（不改 `config/`）

```powershell
# 1) 以默认配置为模板复制到研究目录（或 validation-artifacts/risk_config_variants/），改阈值
Copy-Item config/risk_rules.json docs/superpowers/plans/phase3-briefs/validation-artifacts/risk_config_variants/my-profile.json

# 2) 用 --risk-config 跑研究（只写研究输出；不改 config/risk_rules.json；不写真实账本）
& $py -m bubble.risk_study --start 20150105 --end 20250331 --source cache `
  --risk-config docs/superpowers/plans/phase3-briefs/validation-artifacts/risk_config_variants/my-profile.json `
  --modes buy_hold reduce_clear clear_only --json-out "$env:TEMP\my-risk-study.json"
```

- 阈值范围（`risk.py` 校验）：`ret_1d_max/ret_5d_max/drawdown_60d_max ∈ [-1, 0]`；`limit_down_count_min ≥0` 整数；`limit_down_ratio_min ∈ [0,1]`；`vol_20d_ann_min ≥0`；`recovery_days ≥1` 整数；`reduce_fraction ∈ (0,1)`；`ma_window/warmup_days ≥1` 整数；顶层恰 7 键、`reduce`/`clear` 各恰 6 键。
- 本次 Task 8 预注册网格：`validation-artifacts/run_risk_grid.py`（10 profile × 3 模式；门槛/结论见验证报告 §6 与 `risk_grid_summary.md`）。复现：`& $py docs/superpowers/plans/phase3-briefs/validation-artifacts/run_risk_grid.py`。
- **规则**：任何“更好”的 profile 只能作为研究候选；不得静默替换 `config/risk_rules.json`；要通过验证报告 + 样本外检验 + 用户/控制器裁定后才能考虑改默认。当前结论：未找到通过预注册门槛者，未推荐任何变体默认启用。

---

## 7. 首次运行与日常运行节奏

### 7.1 首次（需用户授权；当前尚未在真实目录执行）

> 前置：§2.3 数据已更新（当前数据止于 2025-03-31）；本次只读回测可不等真实数据。以下 `P1`/`H1` 为示例 ID，可自定；若用户要求总初始资金 N 元，核心层 `--initial-capital = N × 0.95`。

```powershell
# 1) 核心：建账 + 首次补齐到最新（首次无 10 天上限）
& $py -m bubble.permanent init --portfolio P1 --start-date 20150105 --initial-capital 95000
& $py -m bubble.permanent run --portfolio P1 --source auto        # 或 --date <目标日>；数据缺失时 auto 才联网
& $py -m bubble.permanent status --portfolio P1

# 2) 家庭：核心存在后再建账；首跑一次补齐核心已处理的全部日期
& $py -m bubble.household init --id H1 --core-portfolio P1 --start-date 20150105
& $py -m bubble.household run --id H1
& $py -m bubble.household overview --id H1

# 3) 主动账本（可选；若启用风控，先读 §5.3；当前结论不建议默认启用）
& $py -m bubble.paper init --book b1 --code sh600031 --spec stages/尾盘绝技.signal.json --capital 100000
# 或知情后：--risk-config config/risk_rules.json
& $py -m bubble.paper run --book b1 --date <目标日>
```

- 若 `--initial-capital` 省略默认 0（0 起始 + 月供 4,750）；“总初始 95,000”只是示例（= 总 100,000×95%）。
- 首次 `permanent run` 成功后，后续才受“单次补跑 ≤10 个指数交易日”约束；`household run` 同理（首次补齐无上限，后续 ≤10 个核心交易日）。
- `household init` 不需要 `--initial-capital`；月供/份额默认沿用核心；显式传必须与核心一致。
- 若用 `--paper-root`/`--portfolio-root`/`--household-root` 指到临时/系统 temp 做冒烟，不要在同一处混用真实账本。

**本次实际做过的临时冒烟（仅证据，不是真实账本）**：`permanent init P1 --start-date 20150105 --initial-capital 0 --portfolio-root <temp>/permanent` → `run --date 20250331 --source cache` → 813,320.55 / TWR 67.63%；`household init H1 --core-portfolio P1 --start-date 20150105` → `run`（123 笔：核心 584,250 + 主动 30,750）→ `overview`（总权益 844,070.55；股票 19.98%/债 20.97%/金 30.40%/现金 28.64%；无越界告警；95/5 一致）。日志见 `validation-artifacts/household_real_smoke.console.txt`；临时目录已删除。

### 7.2 日常节奏（建议顺序；调度由 WorkBuddy/外部触发，DSH 不创建定时任务）

1. **WorkBuddy**：收盘后取 Tushare 数据 → 回填/追加 `breadth_online.csv`（`breadth_online add`，参考 stage2-runbook §2/§4.2）。
2. **数据更新**（若缓存未覆盖目标日）：`permanent run --portfolio P1 --source auto` 会按需联网补指数/ETF；或先由 WorkBuddy/授权流程更新缓存。`--source cache` 仅用于离线/回放/验证，不会联网补数。
3. **`& $py -m bubble.permanent run --portfolio P1`**（或调度传明确 `--date`；建议带 `--date`，避免 `date=None` 回落到旧交易日产生 `target_covered=False` 告警）。
4. **`& $py -m bubble.household run --id H1`**（核心跑完后；若核心领先 >10 个核心交易日，用 `--date` 分段，`household status` 会列待补日期）。
5. **主动账本**：`& $py -m bubble.paper run --book b1`（如有；风控账本还需当日广度覆盖）。
6. **查看**：`permanent status`、`household status`、`household overview`、`paper status`；有未处理错误按 §8 处理并 `ack-error`（permanent/paper）或人工处理（household 无 ack）。
7. **月末**：确保 `run` 已推进到该月最后一个指数交易日；到 12 个月连续越界时，次一交易日开盘执行完整再平衡（`orders.csv`/`trades.csv`/events 可核对）；若数据在月末前截止（见 §7.4）按 `unverified_tail` 处理，不必手动干预。
8. **月供日**：每月第一个指数交易日 `permanent run` 自动记核心 4,750；`household run` 自动记主动 250；无需手动转账/注入 paper。月中运行不重复入账。

- **不要**：手改账本/CSV；用 `--refresh` 与 `--source cache` 同用；用系统 python；用真实账本做阈值试验；在 WorkBuddy 与 DSH 两边同时跑同一件事。

### 7.3 月末、长假前最后交易日、非交易日起点

- 月末 = 该月**最后一个指数交易日**；由完整指数日历判定：非最后一日看“下一指数日是否在下月”；日历最后一日仅当它是自然月最后一天才判月末。
- 例：2025-01-31 休市 → 1 月末 **2025-01-27**；2025-01-28 起为春节假期（2025-01-28 是非交易日起点，回看覆盖后首处理日 = 2025-02-05）；2024-02-09 → 2024-02-19；2022-01-29 → 2022-02-07；2014-01-02 是缓存首日且为交易日 → 接受；2014-01-01（缓存边界前且无回看证据）→ 拒绝，不静默挪到 01-02。
- 贡献日 = 每月首个指数交易日（如 2024-02-19、2022-02-07、2025-02-05）；春节所在月不会因自然月 1 日休市而漏当月月供。
- 显式 `--date` 必须是实际且被覆盖的指数交易日：`2025-01-31`/周末/假日/超出数据 → 返回 2、不推进；不要传“自然月最后一天”假设。
- 回测/回看：`permanent run` 指数取数含起点前约 30 自然日回看与终点月末+20 天（cache 截到缓存范围）；2025-01-27 在缓存覆盖到节后时能直接判为月末并生成 pending（在 2025-02-05 开盘执行）。

### 7.4 `unverified_tail`：实盘数据止于“长假前最后交易日”时怎么办

- 场景：真实数据只到某月内最后一日且该日不是自然月最后一天（典型：2025-01-27 春节前最后交易日，当时看不到节后日历）。**本次 run 不臆造月末检查**，而是把该日 `step` 前 state 与 flags 写入 `portfolio.json["unverified_tail"]`；该日正常记权益/贡献/成交，只是“是否月末”待确认。**这不是错误**，`status` 可显示，`household` 只读 `equity.csv`/`last_run_date` 不受影响。
- 下次 `run` 取到更晚指数数据后：
  - 若 `last_run_date` 的下一个指数日落在**下月** → 确认该日为月末：用 `unverified_tail.state_before` 在内存重放该日 step（`is_month_end=True`，其余参数一致），校验收盘权益/现金与已落盘末行一致；只补 `month_end_check/boundary_breach/rebalance_triggered` 事件、把 `equity.csv` 末行 `months_outside_band` 原位改写、更新 `state.months_outside_band/pending_orders`（**不重复写交易/现金流/权益行**）；若生成 pending，在本次首个新交易日（节后首日）开盘按正常 pending 流程执行（先卖后买，走完整约束）。
  - 若下一指数日**仍在同月** → 该日不是月末，不补检、不重复 `month_end_check`。
  - 每次成功 run 后重算 `unverified_tail`（最新最后一日未验证则写，否则 `null`）；`run` 结果含 `replayed_tail_month_end` 与 `unverified_tail`，`run` 事件含 `replayed_tail_month_end`。
- 补检事件顺序：上一 run 事件之后、本批新日期事件之前；上一 `run` 事件不重写；`equity.csv` 只改末行 `months_outside_band`，其余历史不动；重放不一致 → 硬失败“需人工核对；不做补检”。
- 真实数据若只到 2025-01-27 且只跑到 01-27：`unverified_tail` 非 null；下次跑到 2025-02-05 之后（cache 有 2025-02-05 行）→ 确认 01-27 为 1 月末并重放、在 2025-02-05 开盘执行 pending（若触发）。当前缓存到 2025-03-31，所以直接从 2015 跑到 2025-03-31 时 2025-01-27 已被正常验证（无需补检）。

---

## 8. 错误、恢复、排障

### 8.1 退出码与错误事件

- 成功 0；参数/数据/覆盖/账本/校验错误打印 `错误：…` 到 stderr 并返回 **2**（argparse 自身错误也 2）。
- **不写 error 事件的纯入口/参数错误**（permanent）：未知 source、`cache`+`refresh` 同时给出、`cache` 无 `cache_dir`、非法 portfolio id、账本不存在、锁冲突；`household`：非法参数/锁冲突等发生在加载/取数之前。
- **写恰好一条 `error` 的失败**（permanent）：账本加载后的任何异常，包括显式 date 早于 start/last、非交易日、超出覆盖、起点回看不足/数据头部缺失、指数缺口、ETF 覆盖/缺行/NaN、qfq 漂移、一致性、现金收益、step、序列化、写盘失败；`household` 类似失败只追加 error、不推进。
- 未处理错误 = 最后一个 `error_ack` 之后仍有 `error`；**不阻塞后续 run**（paper/permanent 一致），但 `status`/`run` 会列出/提示；`ack-error` 解除（paper/permanent）。
- `household` 无 `ack-error` 子命令：错误事件保留并持续在 `status`/`overview` 的 warnings/未处理错误提示；先修复/人工核对，错误不自动清除。

### 8.2 补跑上限与不允许倒退

- `permanent`：首次 run 无上限；之后单次最多 **10 个指数交易日**，超出报错不推进 → 分段 `--date`（例如从上次日期往后每 10 个交易日内跑一次；或每天跑）。
- `household`：首次 run 无上限；之后单次最多 **10 个核心交易日**；超出报错不推进 → `household status` 看 `pending.dates`，分段 `--date`（`--date` 必须是核心已处理日）。
- 不允许 `--date` 早于 `last_run_date`（不可回退）；`date` 省略时 permanent 回落到最新指数交易日并 `target_covered=False` 告警（不是错误；只说明数据未到 today）。
- 周末/数据未更新：`permanent run` 默认 `date=None` 会回落并告警；显式传周末/未更新日 → 返回 2。等数据/用最新已覆盖交易日；不要用未来日期。

### 8.3 常见错误与处理

| 现象/错误（关键词） | 原因 | 处理 |
|---|---|---|
| `未覆盖…起点回看窗口…` / `数据头部缺失` | `start_date` 非交易日且数据不覆盖回看（如 2014-01-01），或缓存头部缺行 | 起点改为数据边界首个交易日（如 2014-01-02），或补数据；不要静默改首日 |
| `不是指数交易日` / `非交易日` / `尚未覆盖到请求日期` | `--date`/`--end` 传了周末、节假日（如 2025-01-31）或超出数据 | 换实际指数交易日/补数据（`--source auto`）；回测 `--end` 必须实际存在 |
| `指数日历缺口/不一致` / `ETF … 缺少行` / `ETF … 覆盖` | 指数缺日 / 某 ETF 在指数交易日无行 / 缓存区间不足 | 重新抓取/补全缓存（auto/refresh 或 WorkBuddy 落盘）；不静默跳过 |
| `前复权基准变动/疑似除权除息` / qfq 锚点 | 复权价相对上次运行漂移 >1e-6 | 停跑人工核对（是否除权除息/数据商改口径）；不要直接改锚点或 ack 了事；确认后按流程修复/重建 |
| `超过单次补跑上限 10 天` | 漏跑太多 | 分段 `--date` 补跑；首次 run 无上限（别把首次拆错） |
| `尚未被核心账本处理` / `不是核心账本已处理的交易日`（household） | 核心没跑到该日或传了非核心日 | 先跑 `permanent run` 到该日；`household --date` 用核心已处理日 |
| `贡献记录与月供计划不一致（需 95/5）` | 家庭 `contributions.csv` 被改/旧计划不一致 | 人工核对/修复；不要靠改核心凑数；`overview` 可先看告警；必要时重建家庭账本（先备份） |
| `核心账本不存在/不一致`（household） | 核心未建/损坏/被改 | 先修核心；`status` 自检会指出；不要绕过 |
| 锁冲突 / `.lock` | 另一进程正在写（或崩溃残留） | 等运行结束；确认无进程后人工删除残留 lock（不要自动删）；查看 `.lock` 内容 pid/time |
| `账本不一致（可能上次写入中断）` | 多文件替换中断/手工改文件 | 停跑、人工核对/从备份恢复；不要直接删文件；修复后启动自检应通过 |
| 广度缺日/`total` 缺失/`limit_down_count` 坏（paper 启用风控时） | `breadth.csv` 只到 2025-03-31 / `breadth_online.csv` 未回填 / 口径列缺失 | 由 WorkBuddy 补广度；不要伪造；确认 `total` 列存在且为整数 |
| `cash_yield` 缺失/坏 | 文件不存在/稀疏/格式错 | 允许：自动 fallback 1.5% 并标注；若要真实收益，补连续 CSV（§2.4）；不要拿残缺文件冒充 file |
| `未处理错误事件` 提示 | 历史 error 未 ack | 先排障；`permanent/paper ack-error`；household 无 ack，人工处理 |
| `风险配置…` 校验失败（init `--risk-config`） | 缺键/未知键/越界/坏值 | 按报错键修正 JSON；范围见 §6.3；已有账本的 `book.json` 快照不自动更新，换规则需新建账本 |

### 8.4 锁、原子性与人工核对

- `.lock` 只在 `run`/`ack-error`（permanent）、`run`（household）、`run`/`promote`/`ack-error`（paper）期间以 `O_CREAT|O_EXCL` 短暂存在，结束即删；`init`/`status`/`overview` 不加锁，不常驻。残留锁 = 需人工确认后删，不要自动回收。
- 单文件原子写（临时文件+fsync+replace）；一次 run 多文件非单事务；崩溃/中断后下次启动一致性自检拒绝继续 → 需人工核对/恢复；**不要手工拼账本**。
- `status` 只读；`overview` 只读；`init` 失败不留半成品；`backtest` 失败不产生输出文件；`risk_study` 失败不写半截 JSON。
- 出问题先保留现场（events、stderr、账本备份），再判断是数据（缺/旧/口径）还是代码/操作；不要静默降级或编数据。

---

## 9. 现金收益、成本与 TWR 读法

### 9.1 现金收益（当前 fallback）

- `data/derived/cash_yield.csv` 不存在 → 回测/账本现金按 **1.5% 年化 fallback**（`cash_fallback_annual_yield=0.015`）；`status`/回测/`run` 事件显示 `cash_yield_source="fallback"` 与原因。**不是真实余额宝数据**。
- 真实数据：放 `data/derived/cash_yield.csv` 或用 `--cash-yield-path`；逐处理日精确匹配，任一缺失整次回退并记 `missing_dates`；来源 `file/fallback/mixed`。回测主分支现金利息 14,675.82、固定 5,419.62 是 fallback 假设的结果；换真实序列后需重跑报告。
- `risk_study` 现金不计息（0%），与永久组合不可直接横向比较收益。

### 9.2 费用

- `DEFAULT_PARAMS`（含 ETF 卖出印花税）偏保守；实际 ETF 免印花税，因此真实成本可能更低；但本阶段不调低。成本从现金扣减；回测的 `total_costs` = 成交成本合计（不含买入成交额本身）；现金利息另计。回测结果中的费用、成本拆分见验证报告 §4.4、§5.4。

### 9.3 读 TWR 与两种回撤

- `r_t=E_t/(E_{t-1}+C_t)-1`；`TWR=Π(1+r_t)-1`；年化 `(1+TWR)^(365/自然日数)-1`。入金在分母，不把定投当收益；零资本日跳过。
- **TWR 最大回撤**（策略视角，财富曲线）与**权益最大回撤**（账户视角）同时报告：主分支 10.80% vs 5.42%（外部入金垫高权益）；固定分支两者 12.60%。不要用权益 MDD 替代策略回撤。
- `equity.csv.twr` 是累计 TWR 小数（0.05=5%）；分年 TWR 是年内日收益连乘；`status` 的 `metrics` 提供 `twr/annualized_twr/twr_max_drawdown/equity_max_drawdown/...`。
- 年化只是把样本期收益年化；**不是承诺**；不写 7%/9% 目标、不推算 120 万/168 月。

---

## 10. 验证与测试状态（2026-12-21）

| 项目 | 状态 |
|---|---|
| 全量测试 `& $py -m pytest -q -W error tests` | **1794 passed in 40.77s**（代码冻结后最终重跑；首轮 1789），0 failed（`validation-artifacts/pytest_full.txt`）；未改测试 |
| 永久组合真实缓存回测（2015-01-05~2025-03-31） | 完成，exit 0；数字与 `task-4-report.md` §9 一致（主 813,320.55 / 67.63% / 5.17% / MDD 10.80%；固定 172,723.29 / 72.72% / 5.48% / 12.60%）；见 `docs/stage3-validation-report.md` §4 |
| 默认风控 `risk_study`（三模式） | 完成，exit 0；reduce_clear 41 episodes / whipsaw 22 / -17.12% / MDD -50.83% / 成本 20,459.71；clear_only 18 / whipsaw 10 / -20.37% / -51.00% / 14,623.51；buy_hold +28.23% / -45.37%；漏 ATH 0/2、摆动 rc 0/8 / co 2/8；0 expired；见验证报告 §5 |
| 预注册网格（10 profile × 2 candidate） | 完成；**0/20 通过**；不推荐默认启用；`config/risk_rules.json` 未改；见验证报告 §6 |
| 临时真账本 + household 冒烟（系统 temp；已删） | 完成；核心 813,320.55 / TWR 67.63% 与回测一致；123 期 615,000 = 584,250 + 30,750；总览 844,070.55；股票 19.98%/债 20.97%/金 30.40%/现金 28.64%；无越界告警；95/5 一致；见 `household_real_smoke.console.txt` |
| 联网重抓 / 真实当前数据 / 回填 `breadth_online.csv` / `cash_yield.csv` | **未执行**（当前数据只到 2025-03-31；fallback 1.5%）；需 WorkBuddy/用户授权 |
| 真实 `data/portfolio/`、`data/paper/` 创建与首次真实运行 | **未执行**；`data/portfolio`、`data/paper` 不存在；需用户授权后按 §7.1 |
| 真实 `paper` 风控运行 | **未执行**；仅离线合成测试覆盖（`tests/test_risk_paper.py` 等） |
| 定时自动化 / 连续 5 日挂机 / exe UI | **未执行**（设计 §18：UI 留 exe 阶段；自动化由 WorkBuddy/外部调度） |
| 条件 D 验证 | 阶段 2 遗留，**仍未验证**（用户明确要求记住）；本阶段不改变 |

- 代码冻结后复跑：`permanent backtest` JSON 与默认 `risk_study` JSON 都与首轮 **SHA-256 字节一致**，临时账本 + household 冒烟逐项一致（813,320.55 / 844,070.55 / 123 期 / 30,750）→ Task 4 fix round 2、Task 5 fix 未改变上述数字与结论；最终全量测试 1794 passed in 40.77s。

---

## 11. 切回 WorkBuddy 的规则（阶段 3 更新）

原则：**纯代码/测试/文档/离线回测在 DSH 做；需要用户已授权连接器（Tushare/通达信/腾讯自选股/GitHub）、WorkBuddy 定时自动化、记忆/预览面板的活，切回 WorkBuddy。** 不要两边同时做同一件事。

**立刻切回（停下并给出模板）的触发条件**：

1. **广度回填/每日追加/真实冒烟**：需要用 Tushare MCP 取 `trade_cal`、`daily`、`daily_basic` 算 `up_count/limit_down_count/total` 并调用 `python -m bubble.breadth_online add ...`；或核对停牌/涨跌停/`limit_status` 口径。→ 切回 WorkBuddy（提示词示例：读 `docs/stage2-runbook.md` §2，按 REMINDER-BREADTH-BACKFILL 回填 2025-04-01 起广度并校验 `limit_status` 5/6）。
2. **更新当前数据缓存（2025-04 起）**：需要 baostock 联网重抓/`--source auto`/`--refresh` 或落盘当前指数/ETF 数据时；用户已授权/可联网的部分可由 WorkBuddy 完成并回传缓存/摘要；DSH 不擅自联网。
3. **创建/修改定时自动化、连续 5 个交易日无人值守**：需要 WorkBuddy 定时机制（如每日 18:30：Tushare 广度 → `breadth_online add` → `permanent run` → `household run` → `paper run`）。→ 切回 WorkBuddy；DSH 不创建/修改。
4. **通达信/腾讯自选股/行情核对或选股** → WorkBuddy。
5. **GitHub 操作**（私有仓库/Issue/PR/Actions）且 DSH 未配 token → WorkBuddy。
6. **任务需要 WorkBuddy 记忆、技能、预览面板或任何用户已授权连接器** → WorkBuddy。
7. **真实联网冒烟涉及 Tushare 广度** → 广度部分切回 WorkBuddy；纯 Python/baostock 部分需用户同意且 DSH 可做。
8. **任何需要用户手工授权/登录的数据**：先问用户，不假设权限。

**不需要切回、DSH 直接做**：读设计/计划/报告；写代码/测试/文档；跑离线 pytest；离线回测（`--source cache` 读已有缓存）；`risk_study` 离线重跑；审查/对账/写 runbook。但**创建真实 `data/portfolio/`、`data/paper/` 或写真实账本属于真实运行，先问用户**。

模板：
> 「这一步需要切回 WorkBuddy：<原因>。请在 WorkBuddy 里粘贴：『<具体任务/命令>』。完成后把产物路径（如 `data/derived/breadth_online.csv`、`data/derived/cash_yield.csv`、缓存文件或输出摘要）带回来给我，我继续。」

**当前阶段 3 具体待同步/待办（回 WorkBuddy 时带上）**：

- 回填 2025-04-01 起 `breadth_online.csv`（Tushare；先校验 `limit_status` 5/6；`docs/stage2-runbook.md` §2）；并更新 `data/cache/index/sh000001.csv`、四只 ETF、`sh510300.csv` 到当前。
- 若可提供真实货币基金历史收益序列 → 放 `data/derived/cash_yield.csv`，重跑永久组合回测/账本并更新报告数字（当前 14,675.82/5,419.62 为 1.5% fallback 假设）。
- 同步风控结论：默认候选未通过验证、不建议默认启用；`config/risk_rules.json` 未改；若 WorkBuddy 记忆写了“已验证/已校准”，改为“未通过、待样本外验证”。
- 真实运行/首次冒烟/创建真实账本需用户授权；本次未创建 `data/portfolio/`、`data/paper/`。
- 5% 主动仓：250 进现金桶，不自动注入 paper；手动划款需人工对账；5% 主动仓未回测/未部署。
- 120 万/168 月、7%/9% 仅为阶段 4 展示假设，本阶段未计算/未验证。
- UI 留 exe 阶段；DSH 未创建/修改定时任务。

---

## 12. UI 与后续阶段（明确不做/未做）

- 按设计 §18：**阶段 3 只做 CLI、纯函数、文件账本、离线测试；不设计/不实现最终 exe 界面/交互**。`household overview` 是未来 exe 首页的数据源（整体 5% 主动 + 95% 核心、25/25/25/25、15%–35% 告警），但 exe 本身留 exe 阶段。
- 未做（实现报告遗留，沿用）：提现/多币种/IRR、分红拆分单独记账、账本自动修复、残留锁自动回收、多进程并发、主动账本自动外部入金、现金桶自动划转/对账、真实实盘接口、余额宝自动转入、自动定时调度（WorkBuddy 负责）、通用财务自由进度表（阶段 4）。
- 条件 D 回测尚未验证（用户明确要求记住）；本阶段不把它当已验证，也不改 D。
- 风控真实解禁/默认启用：需先补样本外/前瞻验证、跨标的检验、成本/换手改进；当前不推荐。

---

## 13. 命令与默认路径速查

```powershell
$py = 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe'
Set-Location 'C:\Users\July Workshop\Desktop\Target\Bubble V0.1'

# 核心
& $py -m bubble.permanent init --portfolio P1 --start-date 20150105 [--initial-capital 0] [--config config/permanent_portfolio.json] [--portfolio-root DIR] [--today DATE]
& $py -m bubble.permanent run --portfolio P1 [--date YYYYMMDD] [--source auto|cache] [--refresh] [--cache-dir DIR] [--cash-yield-path FILE] [--portfolio-root DIR] [--today DATE]
& $py -m bubble.permanent status --portfolio P1 [--portfolio-root DIR]
& $py -m bubble.permanent ack-error --portfolio P1 [--today DATE] [--portfolio-root DIR]
& $py -m bubble.permanent backtest --portfolio LABEL [--start 20150105] [--end 20250331] [--initial-capital 0] [--monthly-total 5000] [--core-share 0.95] [--source auto|cache] [--refresh] [--cache-dir DIR] [--cash-yield-path FILE] [--benchmark-code 510300] [--config FILE] [--json-out FILE] [--markdown-out FILE] [--today DATE]

# 家庭
& $py -m bubble.household init --id H1 --core-portfolio P1 --start-date 20150105 [--monthly-total 5000] [--core-share 0.95] [--active-book BOOK ...] [--household-root DIR] [--permanent-root DIR] [--paper-root DIR] [--today DATE]
& $py -m bubble.household run --id H1 [--date YYYYMMDD] [--household-root DIR] [--permanent-root DIR] [--today DATE]
& $py -m bubble.household status --id H1 [--household-root DIR] [--permanent-root DIR]
& $py -m bubble.household overview --id H1 [--household-root DIR] [--permanent-root DIR] [--paper-root DIR]

# 主动 paper（阶段 2；风控仅 init 时可选开启）
& $py -m bubble.paper init --book b1 --code sh600031 --spec stages/尾盘绝技.signal.json [--capital 100000] [--risk-config config/risk_rules.json] [--paper-root DIR]
& $py -m bubble.paper run --book b1 [--date YYYYMMDD] [--data-source auto|baostock|akshare|cache] [--refresh] [--cache-dir DIR] [--breadth-history FILE] [--breadth-online FILE] [--paper-root DIR]
& $py -m bubble.paper status --book b1 [--paper-root DIR]
& $py -m bubble.paper ack-error --book b1 [--paper-root DIR]
& $py -m bubble.paper promote --book b1 --to validated|pending_live --confirm [--paper-root DIR]

# 风险验证/研究（只读缓存；不改 config/账本）
& $py -m bubble.risk_study --start 20150105 --end 20250331 --source cache --modes buy_hold reduce_clear clear_only [--risk-config FILE] [--warmup-start YYYYMMDD] [--breadth FILE] [--index-cache-dir DIR] [--etf-cache-dir DIR] [--initial-capital 100000] [--json-out FILE]

# 测试
& $py -m pytest -q -W error tests
```

| 项目 | 默认路径 |
|---|---|
| 项目根 | `C:\Users\July Workshop\Desktop\Target\Bubble V0.1` |
| 永久核心账本根 | `data/portfolio/permanent/<portfolio_id>/` |
| 家庭账本根 | `data/portfolio/household/<household_id>/` |
| 主动 paper 根 | `data/paper/<book_id>/` |
| 指数缓存 | `data/cache/index/sh000001.csv` |
| ETF 缓存 | `data/cache/etf_bs/{sh510880,sh510300,sh511010,sh518880}.csv` |
| 历史广度 | `data/derived/breadth.csv` |
| 在线广度 | `data/derived/breadth_online.csv`（待回填） |
| 现金收益 | `data/derived/cash_yield.csv`（不存在 → 1.5% fallback） |
| 总口径配置 | `config/permanent_portfolio.json` |
| 风控候选配置 | `config/risk_rules.json`（未验证候选；本次未改） |
| 验证报告/证据 | `docs/stage3-validation-report.md`；`docs/superpowers/plans/phase3-briefs/validation-artifacts/` |

---

*本手册由 Task 8（validation agent）编写；未修改产品代码、配置、测试、既有文档、计划/设计/台账；未安装包；未使用 git；未派发子代理；未创建真实账本或联网。状态与数字截至 2026-12-21；后续数据/代码变化后以重新运行结果为准。*
