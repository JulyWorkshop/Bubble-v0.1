# SDD ledger — plan: docs/superpowers/plans/2026-12-20-bubble-尾盘绝技公式.md

日期：2026-12-20
Spec：`docs/superpowers/specs/2026-12-20-bubble-尾盘绝技公式-design.md`（用户已批准）
执行方式：子代理模式（用户选定，沿用上一轮）
Brief 目录：`docs/superpowers/plans/formula-briefs/`

## 环境裁定（沿用上一轮已确立的裁定）

Ruling: 工作区非 git，无 commit / SHA / diff；任务审查直接读实现者写出的文件与报告，版本记录写本 ledger — 强走 git 流程会失败 — 若有人误以为存在 git 历史，审查会找不到证据。
Ruling: 本环境的子代理派发接口不暴露 model 参数，无法按 SKILL.md「Always specify the model explicitly」指定模型，一律沿用会话默认模型 — 若错，成本略高但不影响产物质量。

## Pre-flight 冲突扫描表

| 共享文件/接口的任务对 | 一方产出 vs 另一方消费 | 发现 |
|---|---|---|
| Task1 → Task2（`bubble/formula.py`, `Formula.calibration`） | T1 产出 `Formula` 含 `calibration: dict`；T2 要求 `validate_formula` 末尾把 `resolve_calibration` 结果写入该字段 | 一致；T2 修改同一函数，需保持 T1 已有测试仍绿 |
| Task1 → Task3（`validate_formula`, `Formula.signal_depends_on_close`） | T1 产出结构体与入口；T3 要求 `validate_formula` 依次调用两个契约函数 | **发现**：T3 的 `check_future_function(formula, entry_timing)` 需要 `entry_timing`，但 T1 定义的 `Formula` 无该字段，`validate_formula` 无来源。见裁定 A |
| Task2 → Task4（`resolve_calibration`） | T2 产出默认口径；T4 的 JSON 留空 `calibration` 由加载层补全 | 一致；T4 测试须断言补全后的默认值 |
| Task3 → Task4（`check_dependencies`, 7 项依赖名） | T3 产出常量与校验；T4 的 JSON 逐字列 7 项 | **发现**：T4 断言顺序为 `EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES`，与 spec 表格行序不同。见裁定 C |
| Task3 → Task4（`signal_depends_on_close: true`） | T3 要求"尾盘 + 依赖收盘价"被拒；T4 实例声明 true | 需给实例一个合法 `entry_timing`。见裁定 A |
| Task1/2/3 → Task5（`bubble/formula.py`） | T5 追加映射与 `to_stage_fields` | 一致；T5 不得改变已有校验行为 |
| Task5 ↔ `bubble/stage.py`（`REQUIRED_FIELDS`, `TIMINGS`） | T5 消费 7 字段与 2 枚举 | **发现**：T5 Step1 断言 `tuple(FORMULA_TO_STAGE.values())` 与 `REQUIRED_FIELDS`「一致」，但 Step3 定义的映射只有 5 项且"timing 两字段由调用方显式给"，自相矛盾。见裁定 B |

| 单任务自洽 | 结果 |
|---|---|
| Task1：测试的 4 个用例 vs Step3 的结构定义 | 自洽（除裁定 A 的字段补充） |
| Task2：7 个精确默认值断言 vs `DEFAULT_CALIBRATION` 的 7 个键 | 自洽 |
| Task3：5 个测试 vs 2 个函数 + 2 个常量 | 自洽（除裁定 A） |
| Task4：5 个测试 vs JSON + Markdown 两个文件 | 自洽（除裁定 A/C） |
| Task5：3 个测试 vs 映射 + 规范文档 | 不自洽 → 裁定 B |

## 裁定

- **裁定 A**：`Formula` 增加必填字段 `entry_timing: str`（值为 `尾盘` / `次日开盘` 之一），由 JSON 顶层键提供；`validate_formula` 用 `formula.entry_timing` 调用 `check_future_function`。`FORMULA_FIELDS` 仍严格为五个中文名，`entry_timing` 属于元信息而非公式字段。尾盘绝技实例写 `"entry_timing": "次日开盘"`（因 `signal_depends_on_close: true`，与 spec 第 87 行"回退到次日开盘成交"一致）。理由：spec 要求标注防未来函数关系，没有 timing 就无法在加载时把关 — 若错，实例的成交时点会失真。
- **裁定 B**：`FORMULA_TO_STAGE` 保持 5 项（五中文名 → `open_condition, buy_condition, stop_loss, close_condition, take_profit`）；`test_formula_to_stage_mapping` 改为断言这 5 个值恰好是 `stage.REQUIRED_FIELDS` 中去掉两个 timing 字段后的集合；`to_stage_fields` 补齐 `entry_timing` / `exit_timing` 后返回恰好 7 个键。理由：plan Step3 明确"timing 由调用方显式给"，`to_stage_fields` 的 7 键验收来自 Step1 — 若错，映射会漏掉 timing 导致下游配置不合法。
- **裁定 C**：`stages/尾盘绝技.json` 的 `data_dependencies` 按 `EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES` 顺序写 7 项，名称逐字取 spec 表格；顺序与 spec 行序不同不影响内容完整性。理由：T4 测试按常量顺序断言 — 若错，加载会被 `check_dependencies` 拒绝。
- **裁定 D**：Task 3 在 `validate_formula` 加入新校验后，实现者须同步更新 Task 1 遗留测试的最小夹具，使全量测试持续绿；不得为了让旧夹具通过而放宽校验。理由：新校验是 spec 硬要求 — 若错，等于把关被绕过。

## 任务进度

- Task 1: complete（fix round 1/5 addressed 2 Important，3 deferred minors；全量 `pytest -q -W error tests/` 190 passed；无 commit）
- Task 2: complete（fix round 1/5 addressed 3 Important，4 deferred minors；全量 `pytest -q -W error tests/` 244 passed；无 commit）
- Task 3: complete（fix round 1/5 addressed 1 Important，4 deferred minors；全量 `pytest -q -W error tests/` 272 passed；无 commit）
- Task 4: complete（fix round 1/5 addressed 1 Important，4 deferred minors；全量 `pytest -q -W error tests/` 278 passed；无 commit）
- Task 5: complete（fix round 1/5 addressed 2 Important + 1 controller-owned，5 deferred minors；全量 `pytest -q -W error tests/` 294 passed；无 commit）
- 最终全分支审查：With fixes（2 Important + 1 Minor）→ single fix wave 全部 ADDRESSED，scoped re-review 通过（无新增 Critical/Important）

## 验收结论（Step 6 / 控制器收尾）

- 5 个任务全部完成；每任务均有独立实现 + 独立审查，共 5 轮 fix loop + 1 轮最终修复波，全部复核通过。
- 控制器独立复跑 `python3 -m pytest -q -W error tests/` → **331 passed**（无警告）。
- 环境检测：`NOT_GIT`，无分支、无 worktree、无 commit；交付物全部留在 `C:/Users/July Workshop/Desktop/Target/Bubble V0.1`。
- 交付：`bubble/formula.py`、`tests/test_formula.py`、`stages/尾盘绝技.json`、`docs/stages/尾盘绝技.md`、`docs/stage-formula-standard.md`、本计划与台账、5 份任务报告。
- 裁定 Q：不删除 workspace（无 git 历史可依赖）。
- 遗留：deferred minors 见上文「遗留 / 已知限制」；最终审查分诊结论为「无一项须在合并前修复」。

## 版本记录

- **Task 1 complete**（2026-12-20）：新增 `bubble/formula.py`、`tests/test_formula.py`。
  `FORMULA_FIELDS` 为五个中文名；`Formula` 为 frozen dataclass，含必填元信息
  `entry_timing: str`（裁定 A，枚举取自 `stage.TIMINGS`）；`validate_formula` 做
  映射/必填/多余键/类型四类检查，`load_formula` 读 UTF-8-sig JSON 后委托校验。
  聚焦测试 55 passed；全量 `pytest -q -W error tests/` 187 passed，无警告。
  报告：`docs/superpowers/plans/formula-briefs/task-1-report.md`。
  未改动 `bubble/` 现有 7 个模块与 `tests/` 既有文件。
- **Task 1 / Fix round 1 complete**（2026-12-20）：按 controller **裁定 E** 把
  `signal_depends_on_close` 改为必填（省略即 `ValueError` 并点名该键，不默认 True、
  不放宽校验；`Formula` 亦去掉 `= False` 默认值），五字段与 `calibration` 返回时
  `deepcopy` 以隔断入参共享引用。新增 3 个覆盖用例；聚焦 58 passed、全量
  `pytest -q -W error tests/` 190 passed，无警告。夹具无需放宽（裁定 D 已满足）。
  详见 `docs/superpowers/plans/formula-briefs/task-1-report.md` 的 Fix round 1 段。

## 遗留 / 已知限制

- Task 1: minor (deferred): `tests/test_formula.py:70-75` 注入键与错误前缀同为"多余字段"，`match` 恒过，未验证消息点名该键。
- Task 1: minor (deferred): `bubble/formula.py:145` 多余键消息为 repr 列表，可读性差。
- Task 1: minor (deferred): 元信息副本与缺省分支无专门测试。
- **裁定 E**：`signal_depends_on_close` 改为**必填**（省略报错并点名），不放宽也不默认 True — spec 要求防未来函数，默认 False 会让"漏写"被判安全、绕过 Task 3 把关 — 若错，公式加载变严但不会放错。实现者须同步更新夹具（裁定 D）。
- **裁定 F**：`DEFAULT_CALIBRATION` 保持 brief 指定的 `dict`，但新增模块私有冻结快照 `_CALIBRATION_SPEC` 作为唯一默认源；`resolve_calibration` 一律从该快照取默认，`validate_calibration` 增加与快照比对，使"直接改可变常量"被显式报错而非静默生效。理由：brief 指定 dict 类型且需 JSON 友好，改成不可变映射会与计划文本冲突 — 若错，需要改 brief 类型。
- **裁定 G**：`Formula.calibration` 保持 `dict`（JSON 友好、不递归冻结）；Task 3/4/5 的 `check_*`、`to_stage_fields` 等消费方在读取口径前调用 `validate_calibration` 复校，把"载入后就地改写"风险交给复校而非冻结。理由：保持 brief 类型 — 若错，需在 Task 3 补复校，已 carry 到后续 dispatch。
- **裁定 H**：`amplitude_stat` 合法值固定为 `median` / `min`；Task 4 公式实例不得写 `minimum`。理由：`validate_calibration` 的枚举 — 若错，加载会显式报错（不静默），但公式文件会返工。
- **裁定 I**：Task 3 加入契约校验后，若 Task 1/2 遗留夹具为 `尾盘` + `signal_depends_on_close=True`，一律把夹具的 `entry_timing` 改为 `次日开盘` 使其合法，不得放宽或绕过新校验（裁定 D 的具体化）。理由：夹具是测试输入，校验是 spec 硬要求 — 若错，等于防未来函数把关被测试自身绕过。
- **裁定 J**：Task 3 的 `check_future_function` / `check_dependencies` 在读取 `Formula.calibration` 前先调用 `validate_calibration` 复校（落实裁定 G），不引入递归冻结。
- **裁定 K**：`check_dependencies` 改为以 `EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES` 为精确白名单（7 项，无缺失、无多余名称），补测试；缺失外部依赖时错误消息仍须点名缺失的外部依赖名。理由：加载层是唯一「加载即把关」入口，spec 验收标准 3 要求清单明确区分已有/外部，延后到 Task 4 等于没有代码兜底 — 若错，清单不完整可静默通过。夹具按裁定 D/I 合法化，不放宽校验。
- **裁定 L**：`tests/test_formula.py` 的逐字 oracle 定位改为按 Markdown 章节标题锚定（标题到下一标题），不再用硬编码行号切片；断言内容仍逐字核对 spec 原文片段。理由：spec/MD 增删一行即错位会造成假失败或假通过 — 若错，逐字核对会失去意义。
- **裁定 M**：Task 5 审查把「ledger 仍 `in_progress` / Step 6 验收结论未落」列为 spec ❌，该项属控制器 bookkeeping（brief 明确 Step 6 由控制器写验收结论），不派给实现者修复；由本台账在收尾时追加。理由：实现者被限定不能改 ledger — 若错，等于把控制器职责错派给子代理。
- **裁定 N**：`check_future_function` 的错误文案在 `exit_timing` 冲突时不得谎称 `entry_timing=尾盘`；给函数传字段名或改写包装文案，保持既有测试绿、不放宽校验。理由：误导定位会让人改错字段 — 若错，调试成本上升。
- **裁定 O**：最终审查 #2 采用最低修复——保留裁定 K 的 7 项精确白名单不变，在 `docs/stage-formula-standard.md` 与 `check_dependencies` docstring 明确标注「当前白名单为尾盘绝技专用，新增策略须先扩充/参数化常量再加载」，补文档机器核对测试。理由：spec 只要求本策略公式，改成策略级可注入白名单是超范围新功能 — 若错，以后接多策略时需单独开一轮。
- **裁定 P**：五字段空值（`""` / `{}` / `[]` 及等价空结构）必须被 `validate_formula` 拒绝并点名字段，补参数化用例；夹具按裁定 D 合法化，不放宽既有校验，不破坏 `stages/尾盘绝技.json` 加载。理由：规范文档承诺"不得为空"，漏填整段规则却加载成功会毁掉"可校验"这一核心卖点 — 若错，公式文件可能看起来合法但内容缺失。
- **裁定 Q**：不执行 final-review.md 的「删除本计划 workspace（git history is the record now）」——本环境非 git、无提交历史，`formula-briefs/` 与 ledger 是唯一审查证据与裁定记录，删除即永久丢失。理由：环境裁定优先于通用清理步骤 — 若错，只是多留文件，不损失数据。

- Task 2: minor (deferred): `bubble/formula.py:112` `"min"` 为自定枚举，拼写需与 Task 4 对齐（裁定 H 已处理）。
- Task 2: minor (deferred): 覆盖 1800→1700 不设数值下限；"不得调低阈值"仅靠"必须显式覆盖"落实，是否需理由字段待定。
- Task 2: minor (deferred): `tests/test_formula.py:339-344` 未把未知键并进参数化用例。
- Task 2: minor (deferred): `tests/test_formula.py:78-83` `match="多余字段"` 恒过（Task 1 遗留，范围外）。
- Task 3: minor (deferred): `test_tail_close_depends_on_close_raises` 与 `test_future_function_tail_close_depends_on_close_gated` 断言逐行重复。
- Task 3: minor (deferred): `check_future_function` 只校验传入 `entry_timing`，不校验 `formula.entry_timing`，存在误用窗口（加载路径按裁定 A 无误）。
- Task 3: minor (deferred): `个股分时数据…` 近似映射到 `calibration.amplitude_stat` 的诊断信息误导，且 docstring 与"不参与必填判定"矛盾。
- Task 3: minor (deferred): `check_dependencies` 接受 tuple，而 `Formula.data_dependencies` 与加载路径要求 list，直接构造/加载口径不一致。
- Task 3: minor (deferred): 顶层 docstring 仍称「逐字校验三项外部依赖」，与裁定 K 的 7 项白名单口径不一致。
- Task 4: minor (deferred): `stages/尾盘绝技.json:95-99,105` / `docs/stages/尾盘绝技.md:85-90,97` 并列收录致 JSON 出现两个「4.」、合并行重复 4 处；建议合并行仅作转写来源标注。
- Task 4: minor (deferred): `task-4-report.md` 措辞噪声（「三处缺陷」仅列 2 条；「逐条核对量化判定」实为 13 token）；JSON:15 比 MD:29 多「（上证指数）」。
- Task 4: minor (deferred): 测试用绝对 Path 未跑字面量 `load_formula("stages/尾盘绝技.json")`（report 已说明合理）。
- Task 5: minor (deferred): `bubble/formula.py:560` docstring「stage.REQUIRED_FIELDS 形式」易误读为可喂 `StageConfig.from_dict`。
- Task 5: minor (deferred): `bubble/formula.py:244` 形参 `field` 遮蔽 `dataclasses.field`。
- Task 5: minor (deferred): `bubble/formula.py:160,594` `zip` 静默截断、`REQUIRED_FIELDS` 变化会抛裸 KeyError。
- Task 5: minor (deferred): `docs/stage-formula-standard.md:25,45`「恰好 9 键」「不得为空」与可选缺省口径不符。
- Task 5: minor (deferred): `task-5-report.md:107` 用绝对路径代替字面 `pytest -q -W error tests/`；`tests/test_formula.py:1` docstring 仍写 Task 1–3。
- Task 4 环境噪声：子代理沙箱拒绝 pytest 清理系统临时目录，改用工作区内 `PYTEST_DEBUG_TEMPROOT=.pytest_tmp_task4fix/`；该目录仅含 pytest 空夹具目录，遗留未清理。

（执行中追加）
