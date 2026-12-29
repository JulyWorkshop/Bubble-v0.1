# SDD ledger — plan: C:/Users/July Workshop/Desktop/Target/Bubble V0.1/docs/superpowers/plans/2026-12-21-bubble-阶段2-模拟盘与双层状态机.md

Spec: C:/Users/July Workshop/Desktop/Target/Bubble V0.1/docs/superpowers/specs/2026-12-21-bubble-阶段2-模拟盘与双层状态机-design.md（已批准 2026-12-21）
Workspace: C:/Users/July Workshop/Desktop/Target/Bubble V0.1（非 git 仓库；无 commit/SHA/diff）
执行方式：待用户选择（建议子代理模式）；本轮只写计划，未写产品代码。

## 裁定（Rulings）

- Ruling: 工作区非 git，无 commit/SHA/diff；审查直接读文件与报告，版本记录写本 ledger。
- Ruling: 场景规则 A/B/C/D 由 `scenario.py` 按 `config/scenario_rules.json` 数值口径直接计算，不改 `signal.ALLOWED_COLUMNS`（既有测试锁定 9 列、无 `total`）——已在 spec §7.3 同步说明。
- Ruling: 纸面账本买入股数按"含买入成本后现金不为负"的最大整手；既有 `engine._buy` 不预留成本，极端时差 1 手；对账测试选不受边界影响的样本（spec §7.2-5 已注明）。
- Ruling: 晋级指标（年化、最大回撤、年化/回撤、基准年化、胜率、盈亏比）口径参照用户提供《邢不行量化_class2-class9_整理稿.py》class7；基准取 `formula.calibration.index_code` 默认 `sh000001`。
- Ruling: `pending_live` 账本不运行；晋级复制快照并冻结原账本（`promoted_at`）。
- Ruling: 可选真实联网冒烟（需 Tushare MCP 回填广度）不计入单测，放 Task 8 可选步骤，用户授权后再执行。
- 待办提醒（用户明确要求记住）：后面回测上证指数验证条件 D（下跌后第一次收盘站上 MA5 不算牛市）是否成立；已写入 spec §十四、计划 Task 8、工作日志。
- Ruling（用户 2026-12-21 新口径）：A 股已全面盘后交易且本地日线无 14:50 数据 → 回测与模拟盘统一按收盘价计算，原教材"尾盘 14:50 判断能见度"**延后到 15:00 收盘判断能见度**（B/C 均按收盘统计，与 `breadth.csv`/Tushare 收盘数据一致）；`stages/尾盘绝技.json` 原文保留不动，执行口径以阶段 2 设计 §7.3 为准。

## 开工前冲突扫描（preflight）

| 任务对 | 共享接口 | 结果 |
|---|---|---|
| T1 ↔ T4/T6 | `ScenarioConfig` / `evaluate_scenario_frame` → `step_paper_day` / `run_book` | 字段与返回列一致 |
| T2 ↔ T4 | `detect_patterns(df) -> DataFrame(bullish_engulfing, harami, harami_cross, bonus_score)` | 一致 |
| T3 ↔ T6 | `load_combined_breadth(history, online)` / CLI `add` | 一致 |
| T4 ↔ T5 | `PromotionConfig` 定义在 `promotion.py`，`paper.py` 导入 | 一致 |
| T4 ↔ T6 | `step_paper_day(book, state, day, specs) -> StepOutput`、CSV/JSONL 列名 | 一致 |
| T6 ↔ T7 | `init_book/run_book` 与 fake `fetch` 注入 | 一致 |

## 进度

- （待执行）

## 遗留 / 已知限制

- 见 spec §十三；每日广度需 Tushare MCP 回填 2025-04-01 起；真实 5 日挂机需日历时间。

## 进度

- Task 1: complete — 新增 `bubble/scenario.py`、`config/scenario_rules.json`、`tests/test_scenario.py`（14 用例）；聚焦 14 passed，全量 570 passed（556 既有 + 14 新增）无告警。独立审查 ✅ Spec compliant / Approved（Critical 0 / Important 0）。deferred minors：整数 date 被 to_datetime 当纳秒解析应报错；计数列未拒负数；`isinstance(value,int)` 拒 np.int64。Ruling: 子代理调用不暴露 model 参数；沿用会话默认模型（同阶段 1）。
- Task 2: complete — 新增 `bubble/patterns.py`、`tests/test_patterns.py`（26 用例）；聚焦 26 passed，全量 596 passed 无告警。独立审查 ✅ Spec compliant / Approved（Critical 0 / Important 0，1 项口径确认）。Ruling: 前一行任一 OHLC 为 NaN 视该 K 线无效、当前行形态判 False（保守口径，报告已披露、测试锁定）。deferred minors：缺列报错测试断言过宽；拒绝 object 数值列超 brief 契约（防御性收紧）。
- Task 3: complete — 新增 `bubble/breadth_online.py`、`tests/test_breadth_online.py`（初版 83 用例，修复后 97 用例）；全量 693 passed。独立审查 Needs fixes（2 Important：超 ns 范围日期抛裸 OverflowError、超大计数抛裸 OverflowError 致 CLI traceback）→ fix round 1/5（原实现者续派，2 addressed, 0 open；新增覆盖测试；全量 693 passed）→ scoped re-review：2/2 ADDRESSED，no new Critical/Important breakage。deferred minor：`tests/test_breadth_online.py` 修复轮测试块被追加两次（5 函数重复定义、后份遮蔽前份，功能相同无用例丢失），待清理；`run` 重复解析 date。
- Ruling: 执行顺序调整——先做 Task 5（`bubble/promotion.py`，独立模块）再做 Task 4（`bubble/paper.py` 的 `BookConfig` 需要 `PromotionConfig`，计划里定义在 promotion.py）；任务内容不变。
- Task 5: complete — 新增 `bubble/promotion.py`、`config/promotion.json`、`tests/test_promotion.py`（55 函数 / 148 用例）；聚焦 148 passed，全量 841 passed。独立审查 ✅ Spec compliant / Approved（Critical 0 / Important 0）。deferred minors/handoffs：object dtype 整数日期仍会被当纳秒；equity==0 被拒；一笔卖跨多买手会算多笔平仓（paper 需保证每次买入只产生一个持仓 lot）；metrics 中 `inf` 非严格 JSON，Task 6 落盘前须处理；"无未处理错误事件"晋级条件由 Task 6 `promote_book` 执行。
- Task 4: complete — 新增 `bubble/paper.py`（纯函数内核：数据类 + `step_paper_day`）与 `tests/test_paper_core.py`（21→23 用例）；全量 864 passed。独立审查 Needs fixes（1 Critical：`_bool_today` 对今日 NaN/预热不足静默为 False，违反 NaN 硬失败）→ fix round 1/5（原实现者续派，1 addressed，新增 2 测试 + 夹具最小补 high/low，全量 864 passed）→ scoped re-review：1/1 ADDRESSED，no new Critical/Important breakage。deferred minors：expired 行 shares=0 且原因码占 reason；equity_row.stage `""` vs run.stage None；持仓日 high/low NaN 静默不触发盘中止盈（镜像 engine）；`_parse_date_str` 接受宽松日期格式。
- Task 6: complete — `bubble/paper.py` 追加账本 IO/CLI（`init/run/status/promote`）+ 新增 `config/state_machine.json`、`tests/test_paper_cli.py`（初版 20 用例 → 25 用例）；全量 889 passed。独立审查 Approved（Critical 0）但带 3 Important 加固项 → fix round 1/5（原实现者续派，3 addressed：validated→pending_live 同走晋级校验+移除 CLI init --status；date=None 数据陈旧时 summary `target_covered=False` + stderr 告警；`cache_dir=None` 原样透传；全量 889 passed）→ scoped re-review：3/3 ADDRESSED，no new Critical/Important breakage。Ruling: `date=None` 允许回落到最新共同交易日（周末/未更新）但须 `target_covered=False` + stderr 告警；显式 `--date` 超覆盖仍硬失败；晋级统一校验（复制快照+冻结）。deferred minors：倒退校验顺序、跨文件写入非原子、前复权基准随每次取数末日变动、error 事件暂无写入路径、测试局部直接赋值模块全局。
- Task 7: complete — 新增 `tests/test_paper_replay.py`（3 用例：5 日离线回放+幂等字节不变、非牛市/持仓切熊不强制卖、与 evaluate_signals+run_backtest 逐笔对账）；全量 892 passed。独立审查 ✅ Spec compliant / Approved（Critical 0 / Important 0）。说明：合成时间轴用 140 个工作日（因 ext_start=目标日-120 自然日 + 7 天覆盖容差，40 工作日必挂，与 test_paper_cli 先例一致）。deferred minors：测试硬编码 120 日/ext_start 公式与 board="main"；fetch 调用参数未断言；对账仅覆盖 take_profit 驱动卖出。
- Task 8: complete — 新增 `docs/stage2-runbook.md`（641→658 行；口径速览/Tushare 广度回填/建账/每日运行与 WorkBuddy 定时提示词/status&promote/排障/D 验证待办）；报告 `task-8-report.md`。独立审查 Approved（1 Important 文档表述：limit_status 5/6 未联网核验被写成事实）→ fix round 1/5（原实现者续派，1 addressed，补 caveat 与冻结账本 promote 报错行）→ scoped re-review：1/1 ADDRESSED，no new Critical/Important breakage。真实联网冒烟与 5 日挂机未执行（留待用户授权/启动调度）。

## 最终全分支审查与修复波（2026-12-21）

- 最终全分支审查（Ready to merge? **With fixes**；Critical 0 / Important 3 / Minor 7）：
  - I1 前复权基准随每次取数末日漂移，除权除息会无声污染净值/FIFO 盈亏/晋级指标 → 加 `qfq_anchor` 锚点守卫。
  - I2 硬失败不写 error 事件，偏离 spec §7.2-4/§九-8，且"无未处理错误事件"晋级闸门虚设、status 与 promote 口径不一 → 写 error 事件 + `ack-error` + status 第 7 项/`numeric_passed`/`promote` 同口径。
  - I3 跨 6 文件写入非原子、无锁、启动不自检，崩溃/调度重叠会静默写出重复行 → 启动 `equity.csv` 尾部一致性自检 + `.lock` 排他锁。
  - Minor 同轮修：`init --spec` 须与 `stage_map["bull"]` 一致；显式 date 倒退校验前移到取数前；`paper.py` 模块头 docstring 更新；runbook 同步。
- 单次修复波（final-fix agent）：改 `bubble/paper.py`、`tests/test_paper_cli.py`（+10 用例、更新 2 条必然变化断言 → 35 passed）、`docs/stage2-runbook.md`；报告 `phase2-briefs/final-fix-report.md`。全量 `pytest -q -W error tests` → **902 passed**。
- Scoped re-review：**3/3 Important + 小项全部 ADDRESSED，no new Critical/Important breakage**（复跑 paper 三测试 61 passed）。out-of-scope minors：events.jsonl 尾部半行损坏时 error 事件追加会拼接（文件本身已不可解析）；`os.write` 写锁失败时锁文件残留；runbook status 示例块未含"未处理错误事件：无"行；paper.py 版本记录只列到 Task 4。
- 控制器独立验证（2026-12-21）：`python -m pytest -q -W error tests` → **902 passed in 20.93s**；受保护 6 模块行数仍 150/151/231/645/152/199（合计 1528，mtime 均 12-20 未改）；真实 `data/paper/` 未创建、`data/derived/` 仍只有 `breadth.csv`（未写真实 breadth_online）；`python -m bubble.paper --help` / `python -m bubble.breadth_online --help` 正常。
- 收尾：工作区非 git，沿用阶段 1 "保留现状"（不 git init、不打包、不删文件），已向用户给出选项。真实联网冒烟与连续 5 日挂机未执行，留待用户授权/启动调度（见 runbook）；**待办提醒：回测上证指数验证条件 D 是否成立**已写入 spec §十四、runbook §7.1、MEMORY.md。
