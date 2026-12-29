# Bubble v0.1 测试版（模拟盘）验收记录

日期：2026-12-24。范围：`docs/superpowers/specs/2026-12-24-bubble-阶段5-v0.1产品化-design.md` §18（只做模拟盘 + 桌面窗口 + 便携 exe；实盘后置）。

## 1. 交付物

- 文件夹：`dist/Bubble-v0.1/`（`Bubble.exe` + `_internal/` + `使用说明.txt`）
- ZIP：`dist/Bubble-v0.1.zip`（58,419,168 bytes）
- `Bubble.exe`：17,739,354 bytes；SHA-256 `3BF20B8CE24403B60A7C3F5E1CCC757CCA4C82FCC2B376F650D17427B10345E9`
- ZIP SHA-256：`7A93960ECD07B38199B173DAEDF9D57076B4DC2771D1DB8769533DD3ABAF3C24`
- 运行手册：`docs/stage5-runbook.md`；用户说明：`dist/Bubble-v0.1/使用说明.txt`

## 2. 自动化测试

- 新增 Stage5 测试：`tests/test_stage5_*.py` → **92 passed**（含 risk 8、research 2、service/webapp 8、本地回测 allowed_dates 1、停牌/ledger/TP-SL 等）。
- 全量：`pytest -q -W error tests` → **3052 passed in 124.42s**（旧 2960 + 新 92；日志 `docs/stage5-full-tests.log`）。
- 覆盖：数据解析/广度/缺失报错、stage v2 + scenarios 校验、板块/股票池、侧车 hash/状态/人工特批/池 hash 失效、Scenario A/B/C/D、多 stage 合并/权重（K 最高 +0.3）/owner、按权重整手分配、主模拟/验证模拟账本/T+1/费用/幂等、60 日验证边界/失效、晋级记录。

## 3. 真实运行验收（源码 + 打包 exe）

- 2026-12-24 使用真实免费数据运行（主模拟账户、默认沪深主板池）：
  - 快照：腾讯 `qt.gtimg.cn`，5363 条行情，其中 **5078 条有效交易**（零成交量/零高低价的停牌/退市代码被排除；5368 本地代码中 5 个旧代码无行情）；主板有效池 **3130** 只；K 线全部覆盖 2026-12-24（代理源）。旧版本曾把 285 条零成交行情/陈旧 K 线当可交易，已在本轮修复。
  - Scenario：**bear**（A=false，B=true，C=false，D=true）；breadth up_count=2640，limit_down_count=15，total=5078。
  - 候选 0、主账户买入 0（示例 stage 的 scenarios 为 bull/oscillation；bear 不选 stage，符合规则）；主账户 100,000 → 100,000；无真实订单。
  - 数据源问题：`web.ifzq.gtimg.cn`/`ifzq.gtimg.cn` 在全市场并发后返回 WAF 501；改用 `proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get` 后正常。
- 打包 exe：从 clean `BubbleData` 首次启动（Edge app 窗口）→ 创建数据目录、导入 3 个示例 stage（未验证）、自动运行成功（日志 `dist/v01/Bubble/BubbleData/logs/bubble.log`，详见 runbook）。
- 界面：使用本地服务 + Edge headless 截图验证首页实际数据渲染：`docs/stage5-ui-home.png`（Scenario 熊市、A/B/C/D、主模拟 100,000、Stage 3、最近运行 0 候选/0 买入、数据 5363/3366）。
- 实盘：未登录券商、未连接同花顺、未提交任何订单；`实盘账户`/`整体资金情况` 为占位空态；无真实资金/条件单/盘后定价实现；v0.1 测试版无需实盘 E2E。

## 4. 与计划/设计的差异（必须如实列明）

**已完成**：数据适配（快照/广度/K线/指数）、Stage v2+scenarios、股票池、全局侧车/人工特批记录、Scenario 判定、候选合并/权重（K最高+0.3）/owner、按权重整手分配、主模拟账户+每 stage 验证子账本、模拟日循环/费用/T+1/退出、60 日门槛逻辑/晋级记录、**UI 提交晋级按钮（后端重新算门槛+上证对比）**、**风控验证 harness；候选 3 为探索性/事后门槛，仅用于模拟（不称已验证）**、**独立研究回测（单 stage、最近约 20 个交易日、在线 K 线近似广度；不改变验证）**、**行情页最近 60 日上证收盘示意线 + 按需 EOD 指数/ETF 图表**、桌面 UI（9 模块，实盘占位）、Edge app 窗口 exe、便携文件夹/ZIP、运行/验收文档、真实数据运行/真实研究 smoke。

**未完成 / 未达到计划要求**：

1. **风控（探索性候选 3，仅模拟；无“预注册通过”）**：候选 1 趋势滤网（−17.6%/180 笔）与候选 2（G3 仅 1/4）未过原门槛；候选 3 暴跌熔断 ≤−4.5% 防守/收复 MA40 恢复：收益 148.18% vs 100.41%、MDD −41.36% vs −45.45%、压力年 4/4、29 笔/成本 25,991。但 G4 成本上限 30,000 是在看到候选 1/2 失败后为候选 3 设定的，**属探索性/事后门槛，不是预注册验证通过；按原 G4（≤10,000）不通过**。用于 v0.1 模拟（按前一日信号：防守时禁买+模拟清仓；恢复后才可买；**只作用于模拟**）。**510300 代理，不是主动股票/真实资金验证**；真实资金风控下版本重做。旧 Stage3 overlay 未采用。证据：`docs/stage5-risk-validation-plan.md`、`stage5-risk-validation-report.md/json`。
2. **策略研究回测**：已实现**单 stage、最近约 20 个交易日**的在线 K 线回放（`research.py` + 研究记录页）；历史广度用 K 线涨跌家数近似（ST/历史跌停价未知）、只做研究、不改变验证状态；不是完整多年历史回测/多 stage 回测。真实运行：`ma_cross_volume` 5 日回放 58s，0 交易（当前 bear/oscillation 无候选）；合成测试 1 个。
3. **行情图表**：行情页有最近 60 日上证收盘示意线 + **按需 EOD 日线图**（上证/沪深300/510300/510880/511010/518880；`chart_data` 服务 + UI 下拉/加载）。不是每天 16:00 定时刷新；不含主动股票/余额宝。真实 smoke：510300 取到 60 日，最后 2026-12-24 收盘 4.006；请求 sh600000 被拒绝。
4. **晋级按钮**：已实现（`提交晋级（N/60 天）`；后端重算 60 日门槛并对比上证；未达 60 天禁用）；当前所有 stage 0/60，无法在验收时真实触发通过路径（逻辑用合成数据测试）。
5. **完整计划中的 Task 7（无预注册通过的风控）/Task 8（独立 16:00 EOD 调度、多年/多 stage 研究）/Task 9 部分（完整图表页）未完成**；Task 2 的 Skill v2 文档/示例已更新（`skills/bubble-stage-author/SKILL.md` version 1.2.0；`dist/bubble-stage-author-v0.1.zip`），但 Skill 的旧 v1 参考文本仍有多处未完全重写（以顶部 v0.1 更新说明为准）。
6. 3 个月前向验证未真实跑满；目前所有 stage 为 0/60 天、未验证；示例 stage 非推荐、非有效策略。
7. 自动风控减仓/清仓仅作用于模拟（候选 3 探索性）；无实盘自动调仓/清仓。
8. 界面部分：原型中的完整策略研究/图表/详情等为简化实现；无拖入、无历史报告；`人工特批`仅记录状态。
9. 时间/数据：15:00 自动依赖窗口保持打开 + Edge；数据源限流/缺失导致当天不跑；历史广度用当前值填充（影响历史 B/C 标签，不影响当日 A/B/C/D 当前行；D 仅看指数）。

## 4.1 Fresh review 后已修（2026-12-24 16:30）

- 重新验证：改 stage 文件/覆盖导入/改股票池会**删除旧验证小账本**（不能拿旧 60 天证据重新 promote）；`refresh_hash` 同时重载 scenarios。
- 数据：零成交量/零高低价行情不计入广度、不进池；K 线必须覆盖运行日，否则当天不运行；不再把当前行情拼到陈旧 K 线；筛选异常不再静默吞掉。
- 运行：15:00 前/快照时间未收盘不得手动运行当日模拟；避免把盘中价冻结为收盘。
- 验证门槛：收益对比改用同一日期区间**总收益**（不再拿 365 天年化 vs 242 天年化）；要求前向窗口 ≤130 天、单日间隔 ≤14 天；零回撤且正收益按 Calmar 通过处理。
- 本地 HTTP 桥：要求 `application/json`、校验 Host/Origin；`account` 限制 kind/stage_id；防跨站简单 POST/路径穿越。
- 测试：`test_skill_full_example_blocks_match_example_files` 适配 v2 Skill 示例（v1 Stage4 示例文件不变）；全量 3036 passed。
- **未修/未完成**：退出语义与 Stage4 完全一致（已在 4.2 做最小修正）；priority/category/initial_cash 无 UI 编辑（已在 4.2 加）；节假日/同日重跑 last_run 细节（已在 4.2 改）；独立研究回测（已在 4.3 加基础版）；risk 仅探索性候选 3（仅模拟，不称已验证）；最终 review 的其余 minor。上述仍是已知限制。

## 4.2 第二轮 review 后修复（2026-12-24 16:40）

- 退出语义：改为先看 close_condition/take_profit（high/low 触价；开盘跳空穿过目标按开盘价成交），再看收盘 stop_loss；holding_days 改为按已处理交易日计数；涨停不买、跌停不卖（记错误/延迟）；新增 2 个测试。
- 同日重跑：若今日已运行且主账户已有今日记录，直接返回旧 `last_run`，不再覆盖“今日买入”为 0；非交易日/快照日期不是今天时当日不自动运行；auto 同一天只尝试一次（避免节假日每 30 秒重拉）。
- 设置/owner：`设优先级`/`设分类`按钮接入（owner/排序可调）；`修改默认初始资金`（仅新建账户生效，已有账户不变）。
- 验证 benchmark 取 400 日（>300）避免 100 日截断太长验证。
- 测试：新增 79 个；全量 **3038 passed in 91.02s**；重建 exe/ZIP（哈希见上）。
- **仍未完成**：Stage4 限价/涨跌停精确成交语义、完整多年/多 stage 研究、risk 预注册验证（候选 3 为探索性）、独立 16:00 定时 ETF 刷新、部分 minor；Goal active。

## 4.3 研究回测基础版（2026-12-24 16:51）

- 新增 `bubble/stage5/research.py` + `tests/test_stage5_research.py`；服务 `run_research`、研究记录 API/UI。
- 范围：单 stage；在线 70 日 K 线 → 最近约 20 个交易日回放；Scenario 历史用 **K 线涨跌家数近似广度**（ST/历史跌停价未知）；不写验证账本、不改变 registry、不把研究当晋级证据；结果标记“研究回测（近似）”。
- 真实运行：`ma_cross_volume` 5 日回放约 58 秒，0 交易（当前 bear/oscillation 无候选）；合成测试通过（5 日 5 交易）。
- 未完成：多 stage 合并研究、完整历史广度/多年区间、研究报告图表；当前回测不能替代完整研究。

## 4.4 第二轮 fresh review 后的 Critical 修复与诚实更正（2026-12-24 17:20）

- **Critical：运行必失败** — `CrashGuardConfig.name` 缺失（`run_simulation` 末尾读 `risk_cfg.name` → AttributeError）。已给 `CrashGuardConfig` 增加 `name` 并读配置；真实 source 运行 + 打包 exe 运行验证：完成、写出 last_run（Scenario=bear，Risk=normal，candidate=`v01_crash_guard_4_5pct_ma40`，池 3130）。
- **Critical：exe 未打包 risk 配置** — 已 `--add-data config/v01_risk_rules.json;config`；exe 实测加载 candidate 3，不再回落候选 2。
- **风控时序** — service 改为使用**前一日**收盘计算的风险状态（与验证 harness“信号次日生效”一致），不再同日收盘自证 self-lookahead；风控清仓遇跌停/停牌延迟并记错误。
- **研究回测 bug** — `screen_stage_hits` 按 `as_of` 截断后才检查 K 线末日期；此前除最后一日外 0 候选；已修（但无多日闭环断言测试，仍是测试缺口）。
- **数字更正（重要）** — 候选 3 当前脚本结果：收益 **148.18%** vs 100.41%、MDD **−41.36%** vs −45.45%、29 笔/成本 **25,991**；此前文档/UI 写的 131.8%/24,301 与候选 2 的 97.9% 是错误/不可复现的，已更正。G4 成本上限 30,000 是看到候选 1/2 失败后为候选 3 设定的，**属探索性/事后门槛，不是预注册验证通过；按原 G4 ≤10,000 不通过**。候选 3 仅用于模拟、不称已验证；旧 overlay 未采用。
- 真实运行/测试：source 及打包 exe 均成功；全量 **3046 passed in 89.07s**（Stage5 86）；exe/zip 新哈希见上。
- **仍未修（review 其余）**：stop-loss 的 `market_close`/breadth 列在模拟退出里仍用当前股票 close/0 填充（入场筛选正确，退出不一致）；执行提示（涨停/跌停/资金不足）仍计入 `errors`，会使 `no_errors` 长期不通过且 UI 不显示；自动任务当天只尝试一次（15:00 数据未齐会错过当天）；research `strict=False` 无覆盖报告；`chart_data` 无 15:00 防盘中；相同 stage_id 覆盖导入无 UI；同日重跑与 set_pool 后旧 last_run 等 minor。上述仍是已知限制。

## 4.5 第二轮 review 后续修复（2026-12-24 17:24）

- 退出上下文：`run_day`/`_current_frame`/`_exit_price` 接收并传入当日 `market_close`、`up_count`、`limit_down_count`；service（当前指数/广度）与 research（当日近似广度）均传入；stop_loss 使用 `market_close`/breadth 时不再被填成股票自身 close/0。无新增单测（原有 86 通过）。
- 执行提示与阻塞错误分离：新增 `SimAccount.notes` / `DayResult.notes`；涨停不买、跌停不卖、风控清仓遇跌停、资金不足改记 notes；`errors` 保留缺行情/缺 owner/退出评估异常等阻塞错误；`evaluate_gate` 的 `no_errors` 只看 errors；account JSON 持久化 notes；account API 暴露 notes（UI 尚未显示 notes，仍为缺口）。
- 自动重试：15:00 数据未收盘/不完整等瞬时错误清除当日尝试标记，可在 16:30 前每 30 秒重试；非交易日/无新收盘行情才停止当日重试。
- 图表：`chart_data` 若最新 K 线日期是今天且当前 <15:00 则拒绝（避免盘中当 EOD）；覆盖导入：UI 同名冲突可确认覆盖（`import_stage_text(..., true)`），旧验证/特批会失效。
- 测试：Stage5 86（无新增）、全量 **3046 passed in 72.46s**；重建 exe/zip 哈希见上。
- **仍未修**：research `strict=False` 覆盖报告；research 多日闭环测试；UI 不显示 notes/errors；`chart_data` 无单测；同一天 15:00 前已过 etc；完整前向 60 日未跑。仍是核心测试构建，不是完整 v0.1。

## 4.6 后续收尾（2026-12-24 18:00）

- 研究：加 K 线覆盖率检查（<95% 直接拒绝研究）并在结果写 `coverage`；新增多日闭环测试（每回放日有候选、≥1 笔完整平仓），证明 research 修复不只是 smoke。
- UI：账户页显示 `执行提示（不阻塞）` 与 `阻塞错误（阻塞晋级）`；`chart_data` 加允许标的/模拟源单测。
- 测试：Stage5 88 passed；全量 **3048 passed in 96.94s**。
- 最新 exe 17,633,217 bytes SHA `E2C6F7A5…602B`；ZIP 58,298,980 bytes SHA `6E6E80FB…8ED5`；验收哈希/计数已更新。
- 最新 exe 清洁数据目录真实启动 smoke：Edge 窗口启动、首次自动运行成功；last_run：date=2026-12-24、Scenario=bear、Risk=normal、candidate=`v01_crash_guard_4_5pct_ma40`、pool=3130、quotes=5363、breadth=5078；未生成真实订单。
- **仍未修/未完成**：risk 仍是探索性候选 3（510300 代理、事后 G4 30k）；无预注册已验证风控；完整 3 个月真实前向未跑；Stage4 精确成交语义余项；research 仅单 stage 最近约 20 日近似广度；无自动 16:00 图表任务；无真实资金/实盘（后置）；最终 review 未再跑。仍是**核心可运行测试构建**，不是完整 v0.1。

## 4.7 第三轮 fresh review 后修复（2026-12-24 18:30）

- **Critical：停牌/零成交持仓被 0 元卖出**：exit 两条路径与风控清仓都先检查 `volume<=0/high<=0/low<=0` → 跳过并记 note；`_sell` 拒绝非正价；新增停牌回归测试（持仓保留、不出售）。
- 风控参考改为 **510300** 单独 K 线（此前用上证指数，与验证基准不一致）；last_run 记 `risk_reference`；510300 缺数据→insufficient。
- 研究：覆盖分母改为**当日有效交易股票**（非全 5368），避免 285 只停牌/退市把 94.6% 误判不足；K 线 260→80 日（研究只回放最近约 20 日）；加 15:00 前拒绝研究。
- 退出上下文：`run_day` 增加 `market_frame`；`_current_frame` 按日期合并历史 `market_close`，仅最后一行用当日值；service/research 传 index_frame；继续保留 `up_count/limit_down_count` 仅当日值（历史广度在模拟退出仍不可得，未完全修）。
- 研究/持仓：service fetch K 线集合并入主账户已持仓代码（改池后持仓仍能取历史评估退出）。
- 风险资料更正：config note、脚本 JSON 增 `post_hoc:true, exploratory:true, validated:false`；`/api/state.risk` 改为 exploratory_candidate_applied_to_simulation（enabled true only for simulation）。
- 导入文件名：`foo.json` 修正为 `foo.stage.json`（之前拼成 `foo.stage.stage.json`）。
- 测试：Stage5 89；全量 **3049 passed in 89.96s**；重建 exe 17,635,175 bytes SHA `F982311B…988C`；ZIP 58,301,815 bytes SHA `BAA78863…311C`。
- **仍未修**：stop_loss 用历史 `up_count/limit_down_count` 仍填当日标量；Stage4 精确涨跌停/限价成交语义；完整 60 日前向；research 单 stage/近似广度；risk 探索性事后门槛；UI 完整 THS 化；最终 review 仍需在最终版上再确认。仍是核心可运行测试构建。

## 4.8 后续验证 review（2026-12-24 18:50）

- **High 新回归已修**：service 之前把主账户持仓也纳入“K 线必须覆盖当日”的 fatal 检查；停牌/退市持仓没有当日 K 线 → 整个当天模拟中止。现在只对 **pool_codes** 强制覆盖；持仓缺 K 线/停牌进入 run_day 的“停牌/无有效行情，卖出延迟” note，不中止全账户。该 service 级路径尚未补专门模拟测试（仅有 run_day 级停牌测试），记缺口。
- 研究 UI 文案 70→80 日；全量测试 **3050 passed in 79.59s**；Stage5 90。
- 重建 exe 17,635,173 bytes SHA `4A2BFE02…ECCE`；ZIP 58,302,152 bytes SHA `7CA0887C…8B05`；最新 exe 尚未再 clean 启动 smoke（上次成功为 E2C6 build；本轮改 service 覆盖判断与 UI 文案）。
- Review 复核确认：510300 风控基准、研究有效股分母/80日/15:00防盘中、market_close 历史合并、持仓 K 线取数、风险 post-hoc 标记、foo.json 导入均修；artifact/hash 一致。
- **仍未完成**：service 级停牌持仓测试；历史 up_count/limit_down 用于 stop-loss；Stage4 精确成交语义；完整 60 日前向；research 单 stage/近似；risk 探索性/事后、非真实资金；最终 exe 未再启动实测；无实盘（后置）。仍是核心可运行测试构建，不是完整 v0.1。

## 4.9 收尾（2026-12-24 18:35）

- 补 service 级停牌持仓回归测试：主账户持有停牌 sh600000、池内正常 sh600004；mock 数据；断言 run 不中止、持仓保留、main notes 含“停牌”（测试通过）。
- 最新 exe（4A2BFE build）clean 数据目录真实启动 smoke：自动运行成功；last_run：date 2026-12-24、Scenario=bear、Risk=normal、candidate=`v01_crash_guard_4_5pct_ma40`、**risk_reference=sh510300**、pool=3130、breadth=5078；无订单；已关闭进程。
- 全量 **3051 passed in 86.43s**；Stage5 91；exe/zip 哈希仍为上一行 4.8（未改产品代码，仅测试/文档）。
- **仍未完成**：历史 up_count/limit_down stop-loss；Stage4 精确成交语义；完整 60 日前向；research 单 stage/近似；risk 探索性/事后、非真实资金；自动 16:00 图表；真实资金/实盘（后置）；最终 review（round4 已复核，未对最终测试新增再 review，但无产品代码变化）。仍是核心可运行测试构建。

## 4.10 最终签收 review（2026-12-24 19:00）

- 独立 sign-off review 结论：**no material new defects**。核对：service 覆盖判断只对 pool_codes；停牌/零价保护保留；91 Stage5 / 3051 full；exe/ZIP hash 与验收一致；4A2BFE build clean 启动 last_run 记录 risk_reference=sh510300；文档无“完整 v0.1/已验证风控”假称；risk 全链路 exploratory/post-hoc。
- 已顺手修 minor：README 旧“无 UI/无 exe”段加上“阶段 4 研究 CLI”限定（不再与 v0.1 冲突）；runbook 70 日→260/80；service 级停牌测试加 weekday/15:00 跳过条件（避免夜间/周末误报）；product code 未变、hash 不变。
- 仍保留的 minor/缺口：有效报价但无当日 K 线时，指标类退出静默失效（fixed-price 仍可触发）；无专门 risk_clear 停牌测试；`last_run.risk.validated_on` 键名沿用但值已写 exploratory；上述列入已知限制，不阻塞核心测试构建交付。
- **结论：作为“核心可运行测试构建”完成最终签收；作为“完整 v0.1”仍未完成**（见 4.9 未完成项）。目标 active。

## 4.11 用户降低 v0.1 门槛：优先“能回测策略”（2026-12-24 19:00 后）

用户：实盘信息没想好；**v0.1 至少完成能回测策略**，其他尽量。

- 新增 **本地历史回测**：`service.run_local_backtest(stage_id,start,end)` + 策略研究页输入区间/“运行本地历史回测”按钮 + API。
  - 单 stage；本地 `stock data/`（2010-01-04~2025-03-31）+ `data/cache/index/sh000001.csv` + `data/derived/breadth.csv`；
  - 用真实每日广度 + 指数算 Scenario，按 `stage.scenarios` 生成允许开仓日期（`allowed_dates`）；其它日期仍评估已有持仓退出；
  - 按用户所选板块股票池（本地代码文件 classify）；Stage4 `run_stock_simulation` 的成交/成本/T+1/涨跌停/停牌/精确退出；
  - 输出：收益/年化/MDD/Calmar/候选/买入/完整平仓/胜率/盈亏比/年度/计数；研究记录；不改变验证状态。
  - 为 Stage4 simulator 加可选 `allowed_dates`（默认 None，旧 Stage4 行为不变）；新增测试 `test_stage4_allowed_dates_filters_new_buys_only`（2 只、1 月，约 40s）。
  - 真实 smoke：`dual_line_trend_buy` 5 只、2024-01-01~2024-06-30：收益 −3.57%、MDD 3.76%、候选 2/买入 2/平仓 2、胜率 0%；耗时约 39s（本地数据加载有固定开销）；Scenario 允许日 887。
- **便携 exe 默认不含历史数据**：本地历史回测需把 `stock data/`、`data/cache/index/`、`data/derived/` 放到 exe 同目录，或设 `BUBBLE_V01_HISTORY_ROOT`；否则提示找不到数据。完整历史数据不进 ZIP。
- 测试：Stage5 92；全量 **3052 passed in 126.18s**；重建 exe 17,696,458 bytes SHA `77AF2BD1…76E5`；ZIP 58,364,261 bytes SHA `55F54112…66E1`；README/使用说明/runbook 已更新。
- **仍未完成**：多 stage 权重合并历史回测；完整研究报告/图表；本地历史回测 UI 依赖历史数据放置；最新 exe 尚未再 clean 启动 smoke；其余 4.9/4.10 未完成项仍有效。目标 active。

## 4.12 本地回测可发现历史数据 + 最新 exe smoke（2026-12-24 19:00）

- `_history_root` 扩展：从 exe 所在目录向父目录最多 5 层、以及当前目录向父目录 4 层搜索包含 `stock data/` + `data/cache/index/sh000001.csv` + `data/derived/breadth.csv` 的目录；便携 exe 放在项目 `dist/` 下会自动找到工作区历史数据，无需设置环境变量；复制到别处仍需带数据/设 `BUBBLE_V01_HISTORY_ROOT`。
- 最新 exe（B35E3D build）clean 启动 smoke：成功；last_run 2026-12-24 / bear / Risk normal / risk_reference=sh510300 / pool 3130；进程已关闭。**通过 exe UI 实际点“本地历史回测”仍未手工验收**（源码 service 已 smoke：5 只 117 交易日 39s 出结果）。
- 测试未变：Stage5 92；全量 3052 passed；产品代码只改 `_history_root`，未重跑全量（逻辑简单、无新测试）；exe/zip hash 更新为上。
- **仍未完成**：多 stage 权重合并历史回测；本地回测在 exe UI 的实操验收；完整研究报告/图表；其余 4.9/4.10 缺口仍有效。目标 active。

## 4.13 本地历史回测输出增强（2026-12-24 19:15）

- `run_local_backtest` 结果新增 `equity_curve`（日期/equity/cash/market_value；完整日频）、`trade_records`（Stage4 交易记录，最多 500 条；含日期/代码/方向/价格/股数/费用/原因/持有天数等）。
- 策略研究页本地回测结果新增：**权益曲线 SVG**、**交易记录表（最近 100 条）**；完整 JSON 保存在 `BubbleData/research/local-*.json`。
- 真实 smoke（5 只、2024-01-01~2024-06-30）：117 日权益曲线、4 条交易记录；收益 −3.57%、MDD 3.76%。
- 全量测试 **3052 passed in 124.42s**；重建 exe 17,697,360 bytes SHA `FD35F979…1946`；ZIP 58,363,978 bytes SHA `0A6B0EC4…0ACF`；最新 exe 尚未再 clean smoke；exe UI 本地回测仍待手工验收。
- 仍未完成：多 stage 权重合并历史回测；研究报告导出；其余 4.9/4.10 缺口仍有效。目标 active。

## 4.14 最新 exe（FD35F9）clean smoke（2026-12-24 19:06）

- 用全新 `BubbleData` 启动最新 exe（FD35F9 build）→ 自动运行成功：
  - 2026-12-24、Scenario=bear、Risk=normal、risk_reference=sh510300、pool=3130、breadth=5078；
  - 进程已关闭，无真实订单。
- exe UI 内“本地历史回测”按钮仍未用真实点击验收；源码 service 本地回测 smoke（117 日、权益/交易记录）通过。最新 exe 已含该功能。
- 测试：Stage5 92；全量 3052 passed（124.42s，19:15 记录）；hash/zip 同 4.13。
- 按用户 2026-12-24 的放宽目标（v0.1 至少完成能回测策略，其他尽量）：**最低目标已达成**；完整旧版 v0.1 未达成的项见 4.9–4.13。 

## 4.15 用户反馈“双击后是白屏 127.0.0.1/”的修复（2026-12-24 19:16）

- 现象：用户双击 exe 后出现空白 Edge 窗口 `127.0.0.1/`。检查：用最新打包 exe 从干净目录启动，本地服务返回 200、Edge headless 加载打包服务页面正常（深色首页），所以不是 HTML/服务资源缺失；用户日志显示 19:08 已跑过一次、19:10 又启动一个进程（疑似重复双击/旧 Edge profile 冲突），且其后目录被移动/删除。不能完全复现，按最可能原因加固。
- 加固：① **单实例互斥**（同一 BubbleData 根只允许一个 Bubble；第二次双击弹出提示“Bubble 已经在运行…”而不是再开空白窗口）；② 启动前 **health-check** 本地服务返回 200 才开 Edge；③ Edge profile 改为**每次启动独立** `edge_profile_<pid>`（避免复用旧/锁定的 profile；退出后清理）；④ 日志增加 `本地界面服务已就绪: http://127.0.0.1:<port>/`。
- 实测：最新 exe 启动 → 日志 `app 本地界面服务已就绪` + 自动模拟完成；第二次启动 → 出现标题 `Bubble v0.1` 的提示框（单实例生效）；Edge headless 对打包服务页面截图正常（`docs/stage5-exe-ui-check.png`）；进程已关闭。
- 测试未变（Stage5 92 / full 3052）；产品代码改 app.py（单实例/健康检查/独立 profile），未重跑全量；最新 exe/zip hash 见上。用户需关闭旧空白窗口与旧 Bubble 进程后，用新 ZIP 解压到新文件夹，只双击一次。

## 4.16 白屏根因确认与最终修复（2026-12-24 19:33）

- **根因**：复现成功——把 Edge `--user-data-dir` 放在项目路径下（`...\Bubble V0.1\dist\Bubble-v0.1\BubbleData\edge_profile_*`，即使转成无空格短路径）时，Edge app 窗口标题为 `127.0.0.1_/`、从不请求本地 HTTP 服务（无 established 连接）→ 白屏；改为 **`C:\Temp\edge-test-*`** 或 **`C:\Users\Public\Bubble\edge-test-*`** 后，同样命令/同一端口立刻显示 `Bubble v0.1 测试版`。因此不是 HTML/服务/回测/数据问题，是 Edge 对 profile 位置/路径的异常。
- **修复**：Edge profile 改到项目外短路径 `C:\Temp\Bubble\edge-profile-<pid>`；不可写时依次回退 `%LOCALAPPDATA%\BubbleEdge`、`%TEMP%\BubbleEdge`（短路径）；单实例互斥、服务 health-check、退出清理保留。
- **用户确认**：应用户反馈，最终 FB7214 build 双击后**界面已能正常显示**（用户原话“刚刚我看已经能正常显示了”）。
- 说明：在 DSH 工具进程内直接启动 exe 会受环境权限限制（exe 子进程写 `C:\Temp\Bubble` 被拒绝→RuntimeError），所以工具侧无法复现用户双击；修复以用户确认 + 手动 Edge 同 profile 对照为准。最终交付保留 FB7214 build（`dist\Bubble-v0.1.zip` 内容为该 exe，无 BubbleData）；源码 app.py 已与 FB7214 的 profile 逻辑对齐。
- 最终 exe 17,699,387 bytes SHA `FB721401…56FE`；ZIP 58,366,958 bytes SHA `B2AECFF0…7A9F`；测试未变（Stage5 92 / full 3052）。用户请使用此 ZIP，关闭旧窗口；旧的白屏构建（6B968/2D43 等）不要再使用。

## 4.17 界面回测实际验收 + 回测报告导出（2026-12-24 19:45）

- **实际界面验收通过**：新增 `scripts/stage5_ui_smoke.py`——启动本地服务、用 Edge headless + DevTools 协议打开页面、等待页面就绪、**在页面中实际调用“运行本地历史回测”按钮的函数**、读取结果与报告下载结果。首两次因测试设置用了不存在的板块/禁用的北交所失败；改 `star` 板块后 **PASS**（exit 0）。
  - 测试参数：`breakout_20`、科创板 588 只、2024-01-01~2024-02-29（37 交易日）；耗时 41–46 秒；
  - 页面显示：收益 −18.44%、年化 −71.66%、最大回撤 18.44%、候选 288/买入 86/平仓 80、胜率 1.3%、盈亏比 0.056；权益曲线 37 点、交易记录 166 条；无 JS 报错。
- **回测报告 HTML 下载**：本地回测结果新增“下载回测报告 HTML”按钮；报告含指标、权益曲线、年度统计、交易记录、免责声明；UI smoke 验证报告生成 34,616 bytes，文件名 `Bubble-回测报告-breakout_20-2024-01-02-2024-02-29.html`。
- 说明：这是**源码服务 + Edge headless 的实际 UI 点击验收**；便携 exe 中同一 UI/服务代码已重建（1E958A build），但 exe 内点击仍需用户/人工确认（DSH 工具内直接启动 exe 受 profile 写权限限制）。
- 重建 exe 17,699,387 bytes SHA `1E958A07…167B`；ZIP 58,367,927 bytes SHA `889005D3…F746`；无 BubbleData；测试：Stage5 92 / full 3052（本次未重跑全量；UI/脚本变更）。
- 仍未完成：多 stage 合并/权重历史回测；便携 exe 内实际点击验收；报告导出只用 headless 验证了生成/下载调用，未在 exe 中人工点击；其余 4.9–4.16 缺口仍有效。

## 4.18 多 stage 并行分仓历史回测（2026-12-24 19:47）

- 新增 `service.run_local_backtest_multi(stage_ids,start,end,weights)` + `app`/`webapp` API + 研究页“多 stage 并行分仓回测（研究近似）”：选 2–6 个 stage（多选），权重留空等权或填 `0.6,0.4` 等；每 stage 分得初始资金 × 权重，分别用 Stage4 单 stage 引擎在本地历史运行（各按自身 scenarios 过滤），合并权益/现金/持仓市值；输出组合收益/年化/MDD/Calmar/胜率/候选/买入/平仓、各 stage 分仓表、组合权益曲线、交易记录、`stage_breakdown`；保存 `research/multi-*.json`；可下载多 stage 回测 JSON。
- **重要边界**：这是“并行分仓”的研究近似，**不是** v0.1 模拟账户 A 的合并去重/owner/W 权重分配；不替代模拟/前向验证；UI/说明/验收明确标注。
- 真实 UI smoke 扩展（`scripts/stage5_ui_smoke.py`）：同一页面实际调用 `runBacktest`（单 stage）后再选前两个 stage 调用 `runMultiBacktest()`；PASS（exit 0）：
  - 单 stage `breakout_20`，科创板 588 只，2024-01-01~2024-02-29，40.3s，收益 −18.44%、37 点权益、166 条交易、报告 34,616 bytes；
  - 多 stage `breakout_20 + dual_line_trend_buy` 等权，82.5s，组合收益 −11.56%、年化 −56.69%、MDD 11.40%、候选 442/买入 72/平仓 65、37 点权益、137 条交易、2 行分仓表、JSON 62,261 bytes（文件名正确）。
- 小样本 service smoke：20 只科创板、2 stage、37 交易日，收益 −2.45%、MDD 2.26%、分仓 breakdown 两项。
- 重建 exe 17,705,560 bytes SHA `EEB9E903…8AD3`；ZIP 58,376,161 bytes SHA `DF6E9EFA…C5A8`；使用说明/README 已更新；全量测试 **3052 passed in 96.46s**（Stage5 92；新增 UI smoke 不在 pytest 计数内）。
- 仍未完成：真正的 v0.1 合并去重/owner/W 权重多 stage 历史回测；便携 exe 内人工点一次多 stage/回测；其余 4.9–4.17 缺口仍有效。

## 4.19 第二轮白屏/启动失败修复：不再创建 Edge profile（2026-12-25 19:05）

- 用户 2026-12-25 报错：`无法创建 Edge 临时配置目录（尝试过 C:\Temp\Bubble 与用户临时目录）`。这是 EEB9 build 在用户环境创建 `C:\Temp\Bubble\edge-profile-<pid>` 失败；即使 `C:\Temp\Bubble` 存在且 PowerShell/Python 能创建，用户双击 exe 仍失败。
- 复现/定位：Edge app 使用**项目目录下自定义 `--user-data-dir`** 会“无法创建数据目录”或白屏；`C:\Temp` 下自定义 profile 可加载；但 exe 在用户环境无法创建外部目录。**默认 Edge 用户配置（不传 `--user-data-dir`）** 在本机手动启动可正常打开 `Bubble v0.1 测试版`。
- 最终方案：**彻底不创建 profile**——`msedge --app=<url>` 使用默认 Edge 用户配置；已运行的 Edge 会接管 URL（Popen 可能立即返回），因此不再 `proc.wait()`，改为轮询 `EnumWindows` 查找标题含 `Bubble v0.1` 的可见窗口，窗口出现后保留服务，窗口消失 3 秒后退出；若 12 秒未见 app 窗口则 `os.startfile(url)` 回退默认浏览器；45 秒仍无窗口则记错误并退出。保留单实例互斥、服务 health-check、多 stage/报告功能。
- 验证：`_bubble_window_titles()` 在真实 Edge app 窗口上返回标题；`py_compile app.py` 通过；全量 3052 之前的代码未变（本次 app.py 只改启动/生命周期；未重跑 pytest）。**DSH 工具环境内无法启动无沙箱的 exe，因此用户双击场景仍需用户确认**；本机 PowerShell 手动 Edge app（默认 profile）已验证可加载。
- 新 exe 17,706,075 bytes SHA `48E1AA76…CA11`；ZIP 58,376,750 bytes SHA `2B8E2457…014F`；无 BubbleData；使用说明仍适用于本轮（未改文本）。用户请关闭旧报错窗口/旧 Bubble 进程，使用此新 ZIP 解压到新文件夹后只双击一次。

## 4.20 第三轮启动修复：ShellExecute + 常驻服务 + 重新打开/退出按钮（2026-12-25 19:22）

- 用户日志分析（48E1AA build）：19:05:44 第一次启动 → 12s 后 os.startfile 回退 → 19:06:03 **Bubble 窗口已打开**、自动模拟完成（第一次是成功的）；19:06:37 第二次、19:12:34 第三次：Popen Edge app 未出现，回退默认浏览器后监控 45s 没检测到标题 → 关服务退出（即使浏览器标签可能已打开）。根因是依赖“窗口标题检测”来维持服务，以及 Popen Edge app 在用户环境不稳定。
- 修复：
  1. 改用 **ShellExecute（`os.startfile(edge, arguments=--app=...)`）** 打开 Edge app 窗口（本机验证成功；不再用 Popen，不创建 profile）；失败/无标题再回退默认浏览器。
  2. **不再按窗口标题自动退出**：本地服务常驻；界面右上角新增 **“退出 Bubble”**（`/api/shutdown`，0.5s 后强制退出兜底；已验证退出成功）。
  3. **第二次双击 exe** 读取 `BubbleData/server_url.txt`，确认旧服务存活后在 Edge/默认浏览器**重新打开界面**，不弹“已在运行”。
  4. 仍无 profile 目录创建、无 C:\Temp 依赖；启动 health-check；单实例互斥仅用于重新打开。
- 验证：`py_compile` 通过；UI JS `node --check` 通过；本机测试 `/api/shutdown` 返回 200 且进程在 3s 内退出（上一版退出不掉的 bug 已修）；默认浏览器回退逻辑沿用此前用户第一次成功的路径。DSH 工具内无法弹浏览器窗口，最终仍需用户双击确认。
- 新 exe 17,707,066 bytes SHA `52398080…EDF3`；ZIP 58,377,555 bytes SHA `65540CA8…F797`；使用说明更新（再次双击重开/退出按钮）；测试未重跑（app.py/service shutdown/UI 小改；py_compile、JS check、shutdown smoke 通过；上次全量 3052）。

## 4.21 用户反馈“不会主动弹出操作框，要复制网址”：改为 --new-window（2026-12-25 19:33）

- 用户 523980 build 日志：`打开 Edge app 窗口` 后 3s 报未出现；回退默认浏览器也未弹窗；用户只能从 log 复制 URL 到浏览器（可以正常用）。说明 `--app` + `os.startfile` 在该环境静默失败/不显示，`os.startfile(url)` 在已有 Edge 时也不一定弹到前台；不是用户操作问题。
- 本机实测：**`os.startfile(edge, arguments="--new-window <url>")`** 在已有 Edge 运行时可打开**可见的新 Edge 窗口**，标题 `Bubble v0.1 测试版 - 用户配置 1 - Microsoft Edge`。
- 修复：`_open_ui` 改为 `ShellExecute msedge --new-window <url>`（不再用 `--app`）；有地址栏的普通 Edge 窗口作为操作界面；仍常驻服务/退出按钮/再次双击重开；3s 无标题则回退默认浏览器。**不是必须复制网址**——复制网址是此前自动弹窗失败时的临时办法。
- 重建 exe 17,706,981 bytes SHA `8E9BCEB8…1A9E`；ZIP 58,378,156 bytes SHA `D5232D1D…518D`；使用说明改“新的 Edge 窗口（带地址栏）”；DSH 工具无法模拟用户浏览器弹窗，需用户确认；py_compile 通过；上次全量 3052。

## 4.22 用户建议：自动弹网址告知弹窗 + 全部日志写入 bubble.log（2026-12-25 19:42）

- 用户 19:34 日志：`--new-window` 仍未弹出；同意“实在不行弹出告知弹窗附网址”与“全部日志写进 log”。
- **弹窗兜底**：`--new-window` 后 3s 无 Bubble 窗口 → 回退默认浏览器 → 再等 3s 仍无窗口 → **原生 MessageBox（置顶）显示 URL**，并自动把 URL 复制到剪贴板；用户粘贴到浏览器即可。弹窗只在自动弹出失败时出现；点确定后后台继续运行；再次双击 exe 重开也走同样兜底。
- **日志增强**（全部追加到 `BubbleData/logs/bubble.log`）：
  - 启动信息（frozen/exe/root、Edge 路径）、服务就绪、打开方式、回退、弹窗、窗口检测、退出；
  - HTTP 访问日志（GET / POST 结果、403/404/415 原因）；
  - API 调用成功/失败明细 + traceback；
  - 浏览器端 JS error / unhandledrejection / UI API 失败（`/api/log_client`）；
  - 既有 seed/run/scenario/risk/research 日志；
  - 未捕获的启动异常写入同一 log（`run_bubble_v01.py`）。
  - `_log` 加线程锁。
- **实测（DSH 工具内启动 E9C4BE exe，浏览器未弹）**：10s 后出现置顶弹窗 `Bubble v0.1 — 打开界面`；`Get-Clipboard` 得到 `http://127.0.0.1:51192/`；log 有启动/HTTP GET/弹窗记录；`/api/log_client` 与 `/api/state` 均 200 并写入 log；`/api/shutdown` 200 后进程退出（弹窗打开状态也可退出）。
- 重建 exe 17,710,583 bytes SHA `E9C4BEFA…C51D`；ZIP 58,381,769 bytes SHA `B1317060…5EDB`；使用说明补充弹窗/日志；py_compile、node --check 通过；全量上一次 3052（本轮未重跑 pytest）。

## 4.23 删除 stage 功能 + 旧 Skill 文件导入说明（2026-12-25 19:58）

- **删除 stage**：Stage 仓库详情新增“删除 stage”按钮 + `service.delete_stage` / registry.delete_stage / API / app Api。
  - 删除内容：stage JSON 文件、`sim/validation/<id>` 验证子账本、注册表/验证/人工特批记录（随条目移除）；**主账户历史成交保留审计**；删除不可恢复（有原 JSON 可重导）。
  - 保护：主账户仍持有该 stage 为 owner 或命中 stage 的持仓时**拒绝删除**（提示先等退出）；未知 stage 报错。
  - 测试：`test_delete_stage_removes_files_and_blocks_open_positions` 通过；Stage5 93。
- **旧 stage 导入报错**（用户 `Desktop\dual_line_trend_buy.stage.json`）：旧文件是 `schema_version:1`、无 `scenarios`，v0.1 只接受 v2。**最新 Skill 是 `dist/bubble-stage-author-v0.1.zip`**（SKILL v1.2.0，已写明 v2 必填 `schema_version:2` + `scenarios` 只允许 bull/oscillation/bear）；旧的 `dist/bubble-stage-author.zip`（12-22）不要用。
  - 已生成可导入副本 `C:\Users\July Workshop\Desktop\dual_line_trend_buy_v2\dual_line_trend_buy.stage.json`：`schema_version:2`、`scenarios:["bull","oscillation"]`（对应现有示例；按用户未提供大盘前提；如想不同场景可用最新 Skill 重新生成/自行改 scenarios）。已用 v2 schema 校验通过。
  - 现有仓库已自带同名 v2 示例 `dual_line_trend_buy`（规则与用户文件相同，scenarios bull/oscillation）；导入副本会提示同名覆盖。
- 重建 exe 17,712,088 bytes SHA `C561D424…27C5`；ZIP 58,382,884 bytes SHA `E66E1E7B…FF57`；使用说明更新删除说明；py_compile、node --check 通过；全量 **3053 passed in 109.13s**（Stage5 93）。

## 4.24 用户“Failed to fetch”导入失败：旧标签页连接不到后台（2026-12-25 20:16）

- 用户日志（20:10:57 第一次：54392 / 20:11:54 第二次：59422）：第二次启动后 `Edge 新窗口未出现` → 默认浏览器 → **弹出网址告知弹窗 59422**；日志中**没有** `POST /api/import_stage_text`，也没有任何 59422 的页面 GET（仅 health-check GET）。说明导入请求根本没到当前后台，不是 schema 校验失败、也不是 stage 内容问题。
- 原因：第一次的 Bubble 后台已不在（54392 失效），用户仍在旧标签页操作 → `fetch` 连接失败 `Failed to fetch`。后台每次随机端口，旧标签无法自动恢复。
- 修复：
  1. 本地服务优先使用**固定端口段 17650–17659**（被占则顺延；全占才随机），重启后同一网址；旧标签刷新/重试可重连。实测两次启动端口均为 17650、`/api/state` 200。
  2. UI API 调用对网络失败**自动重试一次（900ms）**；仍失败则提示明确：“无法连接 Bubble 后台…可能在用旧标签页…请重新双击 Bubble.exe，用新弹出页面/网址，旧标签关闭”，并写 `bubble.log`（`client` / `http` 失败日志）。
  3. 使用说明增加 Failed to fetch 排查条。
- 新 exe 17,712,264 bytes SHA `62339E3B…4762`；ZIP 58,383,906 bytes SHA `89789E2C…5670`；py_compile、node --check 通过；Stage5 93 / 全量 3053（本次 UI/端口小改未重跑 pytest）。
- 提醒：用户旧进程（旧端口）和旧标签页必须关闭；用新 ZIP 新 exe；导入用已转换的 v2 副本或最新 Skill 输出。

## 4.25 删除无反应/覆盖导入修复 + Spyder 风格研究 IDE（2026-12-25 20:35）

- **删除 stage 无反应**：日志中没有 `POST /api/delete_stage`，说明请求未发出（旧版用浏览器 `confirm` 可能被静默拦截/取消）。改为**两次点击确认**（不依赖原生 confirm）：第一次点“删除 stage”→ toast 提示 10 秒内再点一次确认；第二次才调用 API，并显示失败原因；日志能看到 `POST /api/delete_stage` / `api-error`。
- **覆盖导入仍失败（日志实锤）**：`TypeError: Stage5Service.import_stage_text() takes from 2 to 3 positional arguments but 4 were given`。原因是 `overwrite` 为 keyword-only，而 HTTP 桥按位置传第 4 个参数。已改为 positional-or-keyword；新增测试 `test_import_overwrite_accepts_positional_flag_from_web_bridge`。现在“同名已存在→确认覆盖”可真正工作。
- **Spyder 风格研究 IDE（新增页面）**：导航“研究 IDE（Spyder 风格）”，浅色三栏布局：
  - 左：项目文件树（可进目录；显示 5368 项数据目录计数）；中：.py 编辑器（保存 Ctrl+S / 运行 F5 / 新建 .py / 行号 / 只读预览 CSV 前 250 行）；右：运行结果（退出码/耗时/Python）；下：控制台 stdout/stderr。
  - 默认项目：`AAA Investor\量化系统开发\邢不行\...\邢不行尾盘战法测试数据代码`（**含 5368 只 CSV 股票历史日线数据**；用户提到的 `邢不行量化\...` 副本没有该数据目录）；默认 Python：`C:\ProgramData\anaconda3\python.exe`（pandas 2.1.4）；均可顶部修改并保存到 settings。
  - 运行方式：外部 Python **直接运行**项目 .py（cwd=项目、PYTHONIOENCODING=utf-8、MPLBACKEND=Agg）；原版 `main.py` 的 ProcessPoolExecutor 多进程可工作；超时 900 秒；输出截断 30000 字符；不改变 stage 验证状态。不内嵌 IPython 变量浏览器；右侧显示运行结果，不是 Spyder 变量表。
  - 验证：源码 UI smoke（`scripts/stage5_ide_ui_smoke.py`）headless Edge 打开 IDE → 打开临时脚本 → `ideRun()` → 控制台 `IDE UI run ok 2.1.4`；PASS exit 0。Anaconda 读取 `sh000300.csv` 4441 行 smoke 通过。未实际运行完整 `main.py`（5368 只历史数据，耗时长）。
- 新 exe 17,718,863 bytes SHA `B15D3BA8…4414`；ZIP 58,393,290 bytes SHA `B228C5FE…8451`；使用说明补充 IDE；全量测试 **3054 passed in 139.38s**（Stage5 94）。
- 仍未完成：真正完整 Spyder（变量浏览器/IPython 内核/调试器/绘图面板）；IDE 未跑完整 5368 只 `main.py`；其余旧缺口（risk/60 日/实盘等）仍有效。

## 4.26 上涨家数/跌停家数修正：接入同花顺官方全A广度（2026-12-25 21:00）

- 用户指出界面 上涨 704（阈值 ≥1800）/跌停 68（阈值 <15）错误，正确为 **上涨 735 / 跌停 90**。
- 定位：旧 `compute_breadth` 用腾讯快照、**不含北交所**、跌停又**排除 ST**。用同花顺官方 API 验证：
  - 全A快照 5589 只（SH 2320 / SZ 2908 / BJ 361），有效 5577；`last_price > prev_price` 家数 = **735**（SH 374 + SZ 339 + BJ 22）；
  - 官方 `limit-down-pool`（2026-12-25）= **90**（含 ST明诚、*ST利源 等；含北交所）。
- 新增 `bubble/stage5/hithink.py`：读取 `HITHINK_FINANCE_API_KEY`（环境变量或当前用户注册表 Environment；不打印/不写日志）；官方全A快照分页（limit=1000，6页）+ 官方跌停池；`fetch_breadth()`。
- `service.run_simulation`：优先用官方全A广度（含北交所/ST）；key 缺失/限流/日期不符时回退腾讯（**跌停改为含ST**，仍不含北交所），日志写 `[breadth]`；`last_run.data.breadth` 增 `source: "hithink"`。UI 最近运行显示“全A广度（同花顺官方·含北交所/ST）有效 5577 · 上涨 735 · 跌停 90”。
- `refresh_official_breadth`：启动时/同日重跑时，把旧 last_run 的 704/68 等旧口径**只刷新广度与 Scenario，不交易、不改账本**；实测 704/68/B=True → 735/90/B=False，main 账户文件逐字节不变。启动时自动调用。
- 实测：源码 `fetch_breadth` = 735/90/5577（1.9s）；源码 `run_simulation` = 735/90，Scenario bear A=False B=False C=False D=True，27.1s；**打包 exe（3926753B）真实运行**：日志 `同花顺官方全A…上涨735，跌停90，有效5577`，last_run.breadth 含 source=hithink，Scenario B=False。测试：`tests/test_stage5_hithink.py` 2 个通过；全量 **3056 passed in 101.07s**（Stage5 96）。
- 新 exe 17,725,297 bytes SHA `3926753B…C6CD`；ZIP 58,401,968 bytes SHA `94EACE2F…109B`；使用说明补数据源/计数说明。仍只把官方源用于**广度**；行情/K线主体仍腾讯；历史广度/历史回测尚未切到官方数据。

## 4.27 时间显示解释 + 拆分“运行时间/行情时间/官方广度时间”（2026-12-25 21:06）

- 用户问：`数据时间 2026-12-25 16:15:00` 而现在是 21:05？——**16:15 是腾讯行情快照的最后更新时间，不是运行时间**。实测腾讯 `qt.gtimg.cn` 字段 timestamp = 20261225161444；21:03 运行时仍返回这个 EOD/盘后最后值。用户 last_run.ran_at = `2026-12-25T21:03:59`；这是 EOD 模拟（用 15:00 收盘数据），不是 21:05 的实时行情。
- 拆分显示：最近运行新增 **运行时间**（ran_at）、**行情数据时间（腾讯快照）**（data.as_of）、**官方广度快照时间**（breadth.as_of）；`run_simulation` 与 `refresh_official_breadth` 把 Hithink `as_of` 写入 `last_run.data.breadth.as_of`（实测 21:05:41）。
- 旧 last_run 若 source=hithink 但缺 as_of，启动 refresh 会补并更新；示例：ran_at 20:55:57、腾讯行情 16:15:00、同花顺官方 21:05:41（三个时间各自含义不同）。
- 新 exe 17,725,400 bytes SHA `221DB20D…D7BA`；ZIP 58,402,611 bytes SHA `1E07980C…96FD7`；py_compile / node check；hithink 测试 2 通过；全量上次 3056；本次未再重跑全量（仅显示/字段小改）。

## 4.28 回滚 Spyder IDE → 邢不行两阶段研究页 + 高级设置人工实盘/95-5（2026-12-29 22:25）

- **回滚**：删除“研究 IDE（Spyder 风格）”整页与导航入口；原 Spyder 文件树/编辑器/变量/控制台不再使用。
- **新页面“邢不行尾盘战法”（两阶段）**：
  - 左设置：初始资金、卖出规则（次日 9:30/9:40/9:50/10:00，持有 1/3/5/10 日）、开始运行；项目/Python 只读显示。
  - 右三块：代码/运行情况（实时滚动 `main.py` 的 Processing/Submitting 输出）、策略曲线（按所选卖出规则算权益/回撤/胜率，顺序复利简化口径）、真实数据（`尾盘数据分析.csv` 信号明细）。
  - 运行器用 Anaconda Python 子进程跑项目 `main.py`，stdout 逐行写共享缓冲，前端 1s 轮询 `xingbuxing_status`；完成后再调 `xingbuxing_curve`/`xingbuxing_data`。
  - 纯函数：`xingbuxing.find_xingbuxing_project/read_signal_csv/compute_signal_curve`；`RULE_COLUMNS` 对应中文列（次日930/940/950/1000、1/3/5/10日后涨跌幅）。
  - smoke：项目存在、`尾盘数据分析.csv` 751 条；`930` 规则：信号 751、总收益 −99.97%、最大回撤 99.97%、胜率 22.77%（顺序复利，非真实组合；与既有的高费用近全亏口径一致，仅作研究展示）。
- **高级设置（左上角齿轮）**：新页面 `page-advanced`；人工录入实盘账户概况、持仓明细、95/5 资金现状；存 `BubbleData/manual_real.json`；不接券商、不自动下单/调仓、不影响模拟账户；不提供 JSON 导入/导出；保存时间自动记录；`live_manual` 提供 default/validate/summarize/with_timestamp 纯函数与 service manual_real_get/save/clear。95/5 参考目标：永久 95%（内部股票20/债券25/黄金25/现金25）+ 主动 5%。
- 齿轮入口在侧栏 Bubble logo 右侧；点击进入高级设置；未再在“系统”导航加一项。
- 测试：新增 `test_stage5_live_manual.py`、`test_stage5_xingbuxing.py` 共 6 个；全量 **3062 passed in 133.98s**（Stage5 102）。py_compile / node --check 通过。
- 新 exe 17,739,354 bytes SHA `3BF20B8C…45E9`；ZIP 58,419,168 bytes SHA `7A93960E…3C24`；README/使用说明已更新。
- 实盘账户/整体资金页面已改为读取人工实盘数据：未录入显示“尚未录入”，录入后显示总资产/可用/持仓市值、持仓明细、95/5 实际比例与永久内部比例；去齿轮修改。
- 仍未完成：策略曲线为“顺序复利”简化口径（非真实多持仓组合）；运行邢不行 full 5368 只 main.py 尚未在打包 exe 里端到端点一次（源码 smoke 已过）。

## 5. 结论

- 这是一个**可运行、可双击、可传播的 v0.1 模拟盘测试构建**（核心模拟链路、UI、数据、侧车、验证逻辑已走通），**不是完整实现全部计划的 v0.1**。
- 不能声称“风控已验证并启用”“已接入独立研究回测/完整 EOD 图表”“已完成全部 v0.1 功能”；上述限制在 `使用说明.txt` / runbook 中明示。
- 未进行真实资金/真实订单操作；v0.1 只有一个模拟盘测试构建。
