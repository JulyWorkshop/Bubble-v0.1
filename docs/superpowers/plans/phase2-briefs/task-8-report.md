# Task 8 报告 — 运行手册 + 待办提醒 + 可选真实冒烟

## 结论

DONE_WITH_CONCERNS（文档交付完整；发现若干"设计/计划文字 vs 实际实现"的口径差异，均已在手册中按**实际 CLI/代码行为**写明，未改任何代码/配置/测试）。仅新建 `docs/stage2-runbook.md`（641 行，UTF-8 无 BOM、LF）与本报告。**未联网、未执行真实回填、未执行真实冒烟、未写真实 `data/paper` / `data/derived/breadth_online.csv`**。

## 改动文件

| 文件 | 类型 | 说明 |
|---|---|---|
| `docs/stage2-runbook.md` | Create | 阶段 2 运行手册（§1 口径速览 / §2 首次回填广度 / §3 首次建账 / §4 每日运行与 WorkBuddy 自动化提示词 / §5 status 与 promote / §6 排障 / §7 待办提醒 + 附命令速查） |
| `docs/superpowers/plans/phase2-briefs/task-8-report.md` | Create | 本报告 |

未改动 `bubble/`、`config/`、`stages/`、`tests/` 或任何既有文档。`docs/stages/尾盘绝技.md` 与 `stages/尾盘绝技.json` 中教材原文 14:50 原样保留未动。

## 手册内容对照（brief 要求 → 手册位置）

1. **口径速览** → §1：A/B/C/D 表 + 四态表（D：此前连续 K=5 交易日收盘严格低于 MA5、当日首次收盘站上 → D=False，次日仍站上 → D=True，跌回再站上 → 再次 False；预热最早有效索引 `K+5-1=9`）；**15:00 收盘口径**（用户 2026-12-21 指示，B/C 由 14:50 延后到收盘；教材原文保留不动；分时规则仍列 `unevaluated_rules`）；默认只在 bull 挂尾盘绝技、其余 `null`，**空仓只禁新开仓不强制卖**，持仓仅由 `owner_spec` 管理；成本/撮合/latch/次日开盘委托；晋级 6 项数值检查 + 无 error 事件 + `--confirm`（§1.4）。
2. **首次准备：回填历史广度** → §2：`breadth.csv` 2010-01-04~2025-03-31（3700 行）现状；`trade_cal` 枚举 2025-04-01 至启动日；逐日 `daily(trade_date)` 过滤 `vol>0` 得 `total`、`up_count = count(pct_chg>0)`（含 ST）；`daily_basic(trade_date, limit_status)` 的 `limit_status in (5,6)` 得 `limit_down_count`（5=跌停不含一字、6=一字跌停；写明 ST 无法剔除时的口径局限）；逐日 `python -m bubble.breadth_online add --date ... --up-count ... --limit-down-count ... --total ...`（幂等、日期严格递增、失败即停不可跳日）；`daily_basic` 权限/积分不可用时的替代/暂停与上报要求（不胡编数据）；`load_combined_breadth` 自动合并历史+在线、重叠报错、缺任何交易日纸面层硬失败；附"一次性回填提示词模板"与合并自检命令。
3. **首次建账** → §3：`init --book b1 --code sh600031 --spec stages/尾盘绝技.signal.json [--capital] [--paper-root]`；book_id 正则 `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`；默认 10 万；init 固定 unvalidated；`config/state_machine.json` 默认映射；公式口径覆盖 `index_code=sh000001 / 1800 / 15`，`config/promotion.json` 与场景窗口/K 快照写入 `book.json`；三账本目录 `data/paper/{unvalidated,validated,pending_live}/<book_id>/` 与 6 个文件逐字段含义。
4. **每日运行** → §4：手动 `run --book b1`；**缓存陷阱**（7 天容差可能读到昨日缓存 → 自动运行建议 `--refresh`）；WorkBuddy 定时自动化（交易日 18:30 左右，自包含中文提示词模板：trade_cal 判交易日 → daily + daily_basic 算广度 → breadth_online add → paper run → 原样汇报；错误 `错误：...` 原样上报、不改参数不重试改数据；AI 只搬数据不做交易判断）；Windows 任务计划程序 + 纯 Python（baostock 逐只慢）兜底 + 阶段 5 exe 内置闹钟。
5. **查看与晋级** → §5：`status` 输出逐行含义（场景/持仓/待委托/净值/晋级 6 项检查与仅列失败项）；`promote --book b1 --to validated --confirm`（复制快照 + 冻结原账本；不合格 `错误：晋级条件未满足：...` 列失败项；无 `--confirm` 拒绝）；`validated → pending_live --confirm` 重新过门槛；`pending_live` 不运行；晋级后原账本在原目录冻结保留、status 定位未冻结活跃副本。
6. **排障** → §6：退出码/错误格式；硬失败表（广度缺日/个股指数覆盖/所有数据源失败/显式日期未覆盖/表达式缺失；返回 2、失败当日不落盘、不推进 `last_run_date`；多日补跑时先前成功日保留）；补跑上限 10 天与分批 `--date`；不允许倒退；周末/数据未更新 `target_covered=False` + 告警；`--data-source`/`--refresh` 互斥；akshare 东财仅兜底；`--cache-dir`/`--breadth-history`/`--breadth-online`/`--paper-root` 覆盖选项；不要手改 `book.json`/`state.json`/CSV/事件/广度；其它报错速查表。
7. **待验证/待办** → §7：**回测上证指数验证条件 D**（明确标注"尚未验证、仅为约定口径"；指数层面 R vs N 事件次日/5 日/20 日收益、胜率、最大回撤、样本数与显著性；策略层面加 D vs 不加 D 的信号数/成交收益/胜率/回撤/年化超额，且注明当前无"关闭 D"开关、不加 D 仅可作一次性研究脚本不得改生产；事先写死决策口径：保留/调 K/删除；产出报告交用户确认）；首次真实联网冒烟步骤与 `data/paper/unvalidated/smoke/` 6 文件核对清单（注明本任务未执行）；3 个月需日历时间、连续 5 交易日无人值守待用户启动自动化后验收。

## 命令/参数自查

- 实际运行了 `python -m bubble.paper --help` 及 `init/run/status/promote --help`、`python -m bubble.breadth_online add --help`（仅打印帮助，不联网不写文件），与手册逐项核对：
  - `init`: `--book --code --spec [--capital] [--paper-root]` ✔
  - `run`: `--book [--date] [--data-source {auto,baostock,akshare,cache}] [--refresh] [--cache-dir] [--breadth-history] [--breadth-online] [--paper-root]` ✔
  - `status`: `--book [--paper-root]` ✔；`promote`: `--book --to {validated,pending_live} [--confirm] [--paper-root]` ✔
  - `breadth_online add`: `--date --up-count --limit-down-count --total [--path]` ✔
- 实际运行了手册中的只读自检单行命令 `load_combined_breadth('data/derived/breadth.csv','data/derived/breadth_online.csv')` → 输出 `2010-01-04 2025-03-31 3700`（在线文件不存在时只返回历史，符合手册描述）；确认运行后 `data/derived/` 仍只有 `breadth.csv`、无 `data/paper/`。
- 手册中的输出示例（`init`/`run`/`status`/`promote` 文案）逐条对照 `bubble/paper.py:3095-3223` 与 `bubble/promotion.py` 的失败文案格式。

## 发现的文档 vs CLI/实现不一致（未改代码，仅报告）

1. **"回填至少最近 30 个交易日即可冒烟"与实现硬校验冲突（重要）**：计划 Task 8 / brief 写"回填至少最近 30 个交易日广度后 smoke"，但 `run_book` 计算预热起点 `ext_start = target − max(120, required_total×2+10) 自然日`（`bubble/paper.py:2514-2523`），并硬校验 `[ext_start, target]` 内**每个指数交易日**都有广度行（`bubble/paper.py:2618-2629`）。尾盘绝技 `required_lookback=35`、场景预热 15 → `max(120, 80)=120` 自然日（≈86 个工作日 / 约 80 个交易日）。只回填 30 个交易日（≈42 自然日）必然报 `广度数据缺少交易日 ...`。手册 §2.1、§7.2 已按实现写明：须从 2025-04-01 回填或在目标日前覆盖至少 120 自然日。
2. **硬失败是否写 `error` 事件**：设计 §7.2-4 / §九.8 写"仅追加一条错误事件"/"所有错误记 events.jsonl"；实现硬失败是在写盘前抛 `ValueError`（`bubble/paper.py:2456-2792`），CLI 打印 `错误：...` 到 stderr 返回 2（`:3226-3228`），**不追加任何事件**；`type=="error"` 仅在 `promote_book` 作为闸门检查（`:2936-2939`）。手册 §3.4 注、§6.2 按实现描述。
3. **账本文件字段与设计 §7.1 示意图不一致**：实现 `state.json` 为单持仓字段 `cash, shares, buy_date, owner_spec, pending_order, scenario, previous_scenario, streak, latch`（`bubble/paper.py:1477-1487`），不是 `positions[] / pending_orders[] / stage_path / scenario_streak`；`trades.csv` 为 `date, side, price, shares, cost, reason`（无 `code`，`:1442-1449`）；`orders.csv` 为 `order_date, exec_date, side, shares, status, reason`（无 `price`，`expired` 时 `shares=0`，`:1450-1457`）；`equity.csv` 多出 `cash` 与 `index_close`（`:1433-1440`）。手册 §3.4 按实现字段列出。
4. **`run` 省略 `--date` 的语义**：设计 §7.2 写"省略=数据里最新可用交易日"、"非交易日或候选日数据缺失则报错"；实现默认目标 = 本机今天（`bubble/paper.py:2500-2506`），今天晚于最新共同交易日时**回落到最新共同交易日并继续运行**，返回 `target_covered=False`，CLI 向 stderr 打 `告警：最新数据只到 ...` 且退出码 0（`:2647-2662`、`:3114-3120`）；只有显式 `--date` 超出数据才硬失败。手册 §4.1、§6.4 按实现描述。
5. **`--status` 参数不存在**：设计 §九.2 写"CLI 显式 `--book` 与 `--status` 交叉校验"；实际 `init` CLI 无 `--status`（固定 `unvalidated`，`bubble/paper.py:3083-3094`），status 由所在目录决定并在加载时与 `book.json` 交叉校验（`:2483-2489`）。手册 §3.1、§5.1 按实际说明。
6. **`status` 的"晋级 6 项检查"展示方式**：CLI 只打印 `晋级评估：达标/未达标`、一行 8 个指标、以及**未通过**项的失败文案（`bubble/paper.py:3181-3199`）；逐项 `checks`（6 项 `{key,label,passed,actual,threshold}`）与 `events_tail`（最近 10 条事件）只在库函数 `status_book` 返回（`:2852-2859`），CLI 不打印；"无未处理错误事件"闸门不在 status 中评估。手册 §5.1 已写明。
7. **`promote` 审计事件位置**：实现把 `{"type":"promoted",...}` 追加到**复制体**的 `events.jsonl`（`bubble/paper.py:2950-2959`），冻结的原账本只把 `book.json.promoted_at` 写为当天（`:2961`）；手册 §5.2 按实现描述。
8. **每日自动化命令建议加 `--refresh`（对 brief 模板的有意补充）**：brief 模板第 ③ 步为 `python -m bubble.paper run --book b1`；但 `sources._try_read_cache` 以 `validate_coverage` 的 7 天容差判断缓存命中（`bubble/sources.py:545-558`、`bubble/data.py:128-133`），新交易日时"只到昨天"的缓存仍被视为覆盖 → `run` 回落告警并 noop、不会抓当日数据。手册 §4.1 明确说明该陷阱，§4.2 提示词模板第 ⑥ 步使用 `python -m bubble.paper run --book b1 --refresh`（`--refresh` 为实际存在的参数，且不与 `--data-source cache` 同用）。手动最小命令仍为 `run --book b1`。
9. **缓存/广度校验措辞**：设计 §7.5 写"CLI 启动前校验连续覆盖"；实现是"指数日线日期集合 ⊆ 广度日期集合"的精确成员校验（`bubble/paper.py:2618-2629`），无单独连续性检查（效果等价）。仅记录。
10. **14:50 原文位置**：`docs/stages/尾盘绝技.md:19,28,42,54` 与 `stages/尾盘绝技.json:7,14,36,53` 保留教材 14:50 表述（未动）；`stages/尾盘绝技.signal.json` 本身不含 14:50 字样。手册 §1.2 已说明。

## 关注点 / 风险（concerns）

1. **回填工作量与上下文消耗**：2025-04-01~2026-12-18 约 415~420 个交易日，每天需 2 次全市场 Tushare MCP 调用（`daily` 约 5000+ 行/天，`daily_basic` 同量级）并逐日调用 CLI。单次会话一次做完可能非常长且易中断；建议在自动化/代理中按月分批，每批结束记录在线表最后日期（`add` 只允许日期递增，已写的不会重复），并注意"某天失败后不要跳过它继续写后面日期，否则中间缺口无法再用 `add` 补插"。手册 §2 已写明该操作纪律。
2. **`daily_basic` 的 `limit_status` 可用性与取值语义（5/6）本次未联网验证**：按 brief 口径写入手册，并写明权限/积分不足或字段缺失时必须停止上报、可经控制器批准的替代接口需先用 2025-03 历史日与 `breadth.csv` 对照；`daily_basic` 不返回 ST 标记时的口径局限（无法剔除 ST、可能略高估跌停家数）已在手册 §2.2 明确。
3. **条件 D 未验证**：已在手册 §7.1 醒目标注"尚未验证、仅为约定口径"，并给出指数层面 + 策略层面的回测方法、预先写死的决策口径与"不改生产配置"约束；另外说明当前没有"关闭 D"的开关，`false_reversal_lookback_days` 只能调 K（≥1）。
4. **真实链路完全未验证**：`data/derived/breadth_online.csv` 与 `data/paper/` 当前都不存在；真实联网冒烟（§7.2）与连续 5 个交易日无人值守实际挂机（§7.3）都待用户授权/启动自动化后由控制器验收。冒烟建议用 `--refresh`（手册步骤已带）。
5. **文档与实现的口径差异**（上文 10 项）均以"文档按实现写、不改代码"处理；若后续希望"删除 D"变成可配置开关（例如 `false_reversal_lookback_days=0` 或独立布尔开关），需另立任务并同步更新 `config/scenario_rules.json` 校验、`scenario.py`、`paper.py` 与测试。

---

## Fix round 1（2026-12-21）— 审查 Important + Minor 修复

### 改动文件

- 仅修改 `docs/stage2-runbook.md`（641 → 658 行）；本报告追加本节。未改代码/测试/配置/其它文档；未联网；未做 git 操作。

### Important：`limit_status` 的 5/6 语义标注为"按 Tushare 文档口径、尚未联网核验"

在手册中所有把 `limit_status` 的"5=跌停不含一字，6=一字跌停"当作确定事实的位置，均补上"按 Tushare 文档口径、尚未联网核验；首次回填前先核对 Tushare 字段说明，或拿 1 个已知涨跌停交易日对照校验"的要求，并说明语义有误会直接算错 `limit_down_count` → 错判条件 C：

| 位置（改后行号） | 改动 |
|---|---|
| `docs/stage2-runbook.md:113`（§2.2 回填口径表 `limit_down_count` 行） | 括号内标注"此 5/6 语义按 Tushare 文档口径、尚未联网核验"；口径说明列补"首次回填前必须先核对 Tushare `daily_basic` 字段说明，或拿 1 个已知涨跌停交易日对照校验 5/6 的实际含义——若语义有误会直接算错条件 C（见 §2.2 局限 5）" |
| `docs/stage2-runbook.md:121`（§2.2 口径局限，新增第 5 条） | 新增"**`limit_status` 的 5/6 含义未核验（必须先行校验）**"：说明尚未联网核验、算错的后果（错判震荡/牛市）、首次回填前核对字段说明或拿 1 个已知涨跌停交易日对照校验、不一致/无法确认则停止上报 |
| `docs/stage2-runbook.md:131-143`（§2.3 回填步骤，新增 **Step 1.5**） | 在 Step 1 与 Step 2 之间插入"首次回填前先校验 `limit_status` 的 5/6 语义（必做，尚未联网核验）"：给出两种校验方式（核对 Tushare 官方字段说明；或拿 1 个已知涨跌停交易日——可从本地 `breadth.csv` 2025-03 的 `limit_down_count` 或公开跌停家数确认——对照 `limit_status in (5, 6)` 家数），校验结果写进回填报告，不一致/无法确认则停止上报 |
| `docs/stage2-runbook.md:153`（§2.3 Step 3 第 3 小步） | `limit_down_count = limit_status in (5, 6) 的行数` 后补注"5/6 的含义按 Tushare 文档口径、**尚未联网核验**；首次回填前先核对 Tushare 字段说明，或拿 1 个已知涨跌停交易日对照校验，确认后再批量使用，见 §2.2 局限 5" |
| `docs/stage2-runbook.md:194-197`（§2.4 一次性回填提示词模板 第 3.c 步） | 模板内补"该 5/6 语义是按 Tushare 文档口径、尚未联网核验；首次批量回填前必须先核对 Tushare daily_basic 字段说明，或拿 1 个已知涨跌停交易日对照校验 5/6 的真实含义；若无法确认或与预期不符，停止整个任务并汇报，不要写数据"（提示词自包含） |
| `docs/stage2-runbook.md:359-361`（§4.2 每日自动化提示词模板 第 3 步） | 模板内补"该 5/6 语义是按 Tushare 文档口径、尚未联网核验——首次启用该口径前必须先核对 Tushare daily_basic 字段说明，或用 1 个已知涨跌停交易日对照校验；若无法确认或字段含义与预期不符，停止并汇报，不要写数据" |

（改前对应行号：`:113` 表行、`:118` 局限列表、`:142-144` Step 3、`:182-184` 回填提示词、`:344-345` 每日提示词；行号因新增 Step 1.5 与局限 5 顺延。）

### Minor：排障表补"对已冻结账本 `promote`"的报错

- `docs/stage2-runbook.md:541`（§6.7 其它常见报错速查表）新增一行：`账本 'b1' 已晋级冻结（promoted_at=...），不可重复晋级`。文案与实现 `bubble/paper.py:2903-2907` 一致（`promote_book` 在 `find_book` 之后首先检查 `book.promoted_at is not None`）。场景写明：`find_book` 只能定位到已冻结归档（例如晋级后活跃副本被手工移走/删除，只剩原目录或旧归档；正常晋级后 `find_book` 优先返回未冻结活跃副本，不会触发）；处理：`validated → pending_live` 仍是对同一 `--book` 执行 `promote --book b1 --to pending_live --confirm`（自动定位 `validated/b1` 活跃副本，不是对冻结的 `unvalidated/b1` 晋级）；若只剩冻结归档则停止并上报控制器，不要手改 `promoted_at`、不要手工复制目录充当活跃副本。
- `docs/stage2-runbook.md:463`（§5.2 晋级后的行为）同步加一条项目符号说明该报错与正确操作，并指向 §6.7。

### 自查

- 未修改 `bubble/paper.py`（未动原 `find_book` / `promote_book` 逻辑；`不可重复晋级` 文案经 `bubble/paper.py:2903-2907` 核对）。
- `docs/stage2-runbook.md` 仍为 UTF-8 无 BOM、LF（658 行，68373 字节）；两处提示词模板与表格结构完整。
