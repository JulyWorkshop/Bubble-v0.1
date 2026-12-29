# Task 5 报告：标准模板规范、七字段映射与验收

日期：2026-12-20
Brief：`docs/superpowers/plans/formula-briefs/task-5-brief.md`
Spec（权威）：`docs/superpowers/specs/2026-12-20-bubble-尾盘绝技公式-design.md`
结论：**DONE**（无阻塞；遗留提示见第 6 节）
工作区非 git，**无 commit**；仅修改 `bubble/formula.py`、`tests/test_formula.py`，
新增 `docs/stage-formula-standard.md` 与本报告。
遵循裁定 B / G / E / K / A / C / H / D；未改动 `bubble/stage.py` 与 `bubble/` 下其余 7 个既有模块。

## 1. 实现了什么

### 1.1 `bubble/formula.py`（唯一代码改动）

| 位置 | 内容 |
|---|---|
| `bubble/formula.py:121` | 由 `from .stage import TIMINGS` 改为 `from .stage import REQUIRED_FIELDS, TIMINGS`（消费 stage 七字段） |
| `bubble/formula.py:123-137` | `__all__` 增加 `FORMULA_TO_STAGE`、`to_stage_fields` |
| `bubble/formula.py:157-164` | `_STAGE_TIMING_FIELDS = ("entry_timing", "exit_timing")`；`_STAGE_VALUE_FIELDS` = `REQUIRED_FIELDS` 去掉两 timing；`FORMULA_TO_STAGE = dict(zip(FORMULA_FIELDS, _STAGE_VALUE_FIELDS))` 恰 5 项 |
| `bubble/formula.py:248-253` | `_check_entry_timing` 增加可选 `field` 参数（默认 `"entry_timing"`，既有调用语义一字未改），使 `exit_timing` 非法枚举消息点名 `exit_timing` |
| `bubble/formula.py:392-424` | `check_future_function` 增加 `field` 关键字参数（Fix round 1/5 裁定 N，详见文末 F1）；默认分支措辞不变 |
| `bubble/formula.py:570-604` | `to_stage_fields(formula: Formula, *, exit_timing: str = "次日开盘") -> dict` |
| `bubble/formula.py:74-87, 101-107` | 顶层 docstring 补「七字段映射（Task 5）」小节与版本记录（含 Fix round 1/5 条目） |

（本节行号按 Fix round 1/5 结束时的文件状态标注；实现细节以文末 F1 为准。）

实测映射值：`开仓前提→open_condition`、`买入条件→buy_condition`、`止损条件→stop_loss`、
`平仓条件→close_condition`、`止盈条件→take_profit`；与 `stage.REQUIRED_FIELDS` 去掉
`entry_timing` / `exit_timing` 后的五项、顺序完全一致（裁定 B）。
用 `stages/尾盘绝技.json` 实测 `to_stage_fields` 返回键序：
`entry_timing, exit_timing, open_condition, buy_condition, stop_loss, close_condition, take_profit`（7 键）。

`to_stage_fields` 行为顺序（`bubble/formula.py:586-604`，Fix round 1/5 后）：

1. `validate_calibration(formula.calibration)` —— **裁定 G**：读取 `Formula.calibration` 前先复校，
   不递归冻结；事后改写口径（如 `breadth_up_threshold = -1`）在此被拒。
2. `_check_entry_timing(formula.entry_timing)` 与 `_check_entry_timing(exit_timing, "exit_timing")` ——
   timing 两枚举逐字 `尾盘` / `次日开盘`。
3. `check_future_function(formula, checked_entry)` 与
   `check_future_function(formula, checked_exit, field="exit_timing")` ——
   复用既有防未来函数契约，不新增判定逻辑；尾盘与 `signal_depends_on_close=True` 冲突时报
   `ValueError`（消息含 `次日开盘`），`exit_timing` 冲突时消息点名 `exit_timing=尾盘`、
   不含 `entry_timing=尾盘`（裁定 N / Fix round 1/5）。
4. 只做**字段搬运**：`fields[stage_name] = getattr(formula, chinese)`，值原样赋给，不生成
   `signal`、不解析规则表达式、不校验/转换条件取值；最后
   `return {name: fields[name] for name in REQUIRED_FIELDS}` 保证恰好 7 键且键序固定。

`exit_timing` 由调用方用关键字显式给（默认 `次日开盘`，取自 `TIMINGS` 第二值），
`entry_timing` 取 `formula.entry_timing`，符合 brief「timing 两字段由调用方显式给」与裁定 B 的
「`to_stage_fields` 补齐后返回恰好 7 个键」。既有 `validate_formula` / `load_formula` /
`resolve_calibration` / 两个 `check_*` 的校验分支一行未放宽。

### 1.2 `docs/stage-formula-standard.md`（规范，196 行）

按 brief Step 4 定义以后每个策略的七类规则，章节：

- `## 1. JSON 结构与字段取值`（`:20`）：顶层恰好 9 键（五中文名 + 四元信息）、UTF-8-sig、
  缺/多余键报错；字段取值域表（五字段 str/dict/list、两 timing 枚举、bool 声明、
  7 项口径键、依赖白名单）；五字段内部子键写法（`字段/规则/量化判定/与回测引擎的关系/数据依赖`）。
- `## 2. 写法约定`（`:67`）：JSON/MD 双真源、逐字、完整保留规则、量化判定落到字段、
  `median`/`min` 不写 `minimum`、前复权、不写信号代码。
- `## 3. 口径覆盖规则`（`:82`）：7 键默认值表（`sh000001`/`1800`/`7`/`1.5`/`median`/`15`/`5`）、
  `DEFAULT_CALIBRATION` 与冻结快照 `_CALIBRATION_SPEC`、仅显式覆盖、非法取值拒绝、
  不得调低阈值美化结果、裁定 G 的下游复校清单。
- `## 4. 外部依赖声明规则`（`:112`）：7 项精确白名单表、三个外部依赖名逐字、
  不许藏在规则文字/含糊名称替代、口径键隐含依赖、字段内 `数据依赖` 仅说明性。
- `## 5. 防未来函数契约`（`:138`）：`signal_depends_on_close` 必填 bool、
  `尾盘` + `True` → 回退 `次日开盘`、14:50 分时信号 + 显式 `False` 例外、
  加载即把关、`stage.from_dict` 显式传标志、`to_stage_fields` 两 timing 均卡契约。
- `## 6. 七字段映射表`（`:156`）：7 行逐字映射（两 timing 行 + 五中文名行）、
  `FORMULA_TO_STAGE` 5 项、`to_stage_fields` 7 键、只搬运不生成信号/不解析表达式，
  并写明「规范层字典不等于可直接喂 `StageConfig.from_dict`」的已知边界。
- `## 7. 验收与版本记录`（`:186`）：验收命令与机器可核对的三类用例、Task 5 版本记录。

文档含七字段名、五字段中文名、`尾盘` / `次日开盘` 两枚举与三个外部依赖名逐字（由
`test_standard_doc_covers_all` 机器核对）。

## 2. TDD 证据

**RED（Step 2）** — 先写 15 个失败测试（含 7 个章节参数化），实现与文档尚未存在：

```
$ python -m pytest tests/test_formula.py -k "mapping or standard" -v
collecting ... collected 0 items / 1 error
tests\test_formula.py:24: in <module>
    from bubble.formula import (
E   ImportError: cannot import name 'FORMULA_TO_STAGE' from 'bubble.formula'
=========================== 1 error in 0.34s ===========================
```

为何是预期失败：brief Step 2 明确 `Expected: FAIL`；`FORMULA_TO_STAGE` / `to_stage_fields`
尚未实现、规范文档尚未创建，报错为导入缺失符号而非夹具/断言/环境错误。

**第一步最小实现后（迭代记录，非 Step 2 的红）**：只加映射与 `to_stage_fields`、
规范文档仍未写时，实际运行的命令是 `-k "mapping or to_stage_fields" -v`（选中 21 项），
当时真实日志尾部：

```
$ python -m pytest tests/test_formula.py -k "mapping or to_stage_fields" -v
FAILED tests/test_formula.py::test_standard_doc_mapping_table - FileNotFoundE...
================ 1 failed, 20 passed, 140 deselected in 0.34s =================
```

这 21 项中仅 1 项读规范文档，故缺文档只造成 1 个失败（`FileNotFoundError:
docs/stage-formula-standard.md`），失败点精确定位到尚缺的 Step 4 文档，未靠放宽断言跳过。

**更正（Fix round 1/5，finding 2）**：`-k "mapping or standard"` 是**另一条**命令，
实际选中 28 项，其中 9 项读规范文档（`test_standard_doc_covers_all` 1 项、
`test_standard_doc_sections_defined` 7 项、`test_standard_doc_mapping_table` 1 项）；
文档缺失时按算术推算应为 `9 failed, 19 passed, 133 deselected`（该推算未经运行验证，
文档已建立后的真实复跑日志见文末 F3：`28 passed, 134 deselected in 0.22s`）。
原报告把 `1 failed, 20 passed, 140 deselected` 与 `-k "mapping or standard"` 的语境并置、
且以"唯一失败"描述该选择，属证据数字不实；现按命令分别记录，其余计数未改。

**GREEN（Step 5）** — 写完规范文档后（Fix round 1/5 之前的当时计数）：

```
$ python -m pytest tests/test_formula.py -k "mapping or standard or to_stage_fields" -v
29 passed, 132 deselected in 0.21s
$ python -m pytest -v -W error tests/test_formula.py
161 passed in 1.20s
```

**报告前全量（按要求路径，只跑一次）**：

```
$ python -m pytest -q -W error C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests
........................................................................ [ 24%]
........................................................................ [ 49%]
........................................................................ [ 73%]
........................................................................ [ 98%]
.....                                                                    [100%]
293 passed in 4.28s
```

计数核对（Fix round 1/5 之前）：161 = 146（Task 4 / Fix round 1 结束）+ 15 新增；
293 = 278 + 15；`-W error` 下无 warning、无失败，132 个既有模块用例保持绿。
修复轮新增 1 个用例后的计数见文末 F3。

## 3. 本轮新增测试（`tests/test_formula.py:23-36, 1004-1158`）

| 测试名 | 覆盖 |
|---|---|
| `test_formula_to_stage_mapping` | 裁定 B：5 项、键为 `FORMULA_FIELDS`、值恰为 `stage.REQUIRED_FIELDS` 去掉两 timing 后的五项，并用独立字面量 oracle `_STAGE_VALUE_FIELDS_LITERAL` 二次核对；值均为 str、与 timing 字段不相交 |
| `test_to_stage_fields_keys` | 恰好 7 键，`tuple(fields) == stage.REQUIRED_FIELDS` |
| `test_formula_to_stage_mapping_only_carries_fields` | 五字段值 `==` 且 `is` 原样搬运；`entry_timing`/`exit_timing` 取值正确且属 `TIMINGS`；不含 `signal`/`calibration`/`data_dependencies`/`signal_depends_on_close` 额外键 |
| `test_formula_to_stage_mapping_exit_timing_explicit` | 调用方显式 `exit_timing="尾盘"`（信号声明 False）合法且仍 7 键；非法 `盘中` 报 `ValueError` 并点名 `exit_timing` |
| `test_formula_to_stage_mapping_rejects_future_function_exit` | 依赖收盘价实例 + `尾盘` 平仓时点被拒，消息含 `次日开盘` 与 `exit_timing=尾盘`；Fix round 1/5 起按裁定 N 断言**不含** `entry_timing=尾盘` |
| `test_exit_timing_conflict_names_actual_field` | Fix round 1/5 新增（裁定 N 覆盖用例）：`check_future_function(..., field="exit_timing")` 消息点名实际字段、不谎称 `entry_timing=尾盘`；默认分支仍写 `entry_timing=尾盘`；非法枚举也点名 `exit_timing` |
| `test_formula_to_stage_mapping_revalidates_calibration_ruling_g` | 裁定 G：就地改写 `formula.calibration["breadth_up_threshold"] = -1` 后 `to_stage_fields` 报错点名该键；`Formula.calibration` 仍是 `dict`（不递归冻结） |
| `test_standard_doc_covers_all` | 文档含 7 个 stage 字段名、5 个中文名、`尾盘`/`次日开盘`、3 个外部依赖名逐字 |
| `test_standard_doc_sections_defined`（7 参数化） | 7 类规则均以 `##`/`###` 章节定义（正则锚定标题） |
| `test_standard_doc_mapping_table` | 映射表 5 行各自含中文名与对应 stage 字段；两 timing 均有表格行 |

辅助：`from bubble import stage`（`:23`）、`_STANDARD_DOC`（`:1006`）、`_STAGE_TIMING_FIELDS`、
`_STAGE_VALUE_FIELDS_LITERAL`（独立字面量 oracle）、`_STANDARD_SECTIONS`、`_stage_formula()`
（以 `stages/尾盘绝技.json` 作验收基准）。既有 146 个用例一行未改。

## 4. 文件变更 / 版本记录（Step 6）

| 操作 | 路径 |
|---|---|
| 修改 | `bubble/formula.py`（追加映射/搬运函数、`__all__`、docstring；既有校验分支未改） |
| 修改 | `tests/test_formula.py`（仅导入行 `:23-36` 与追加 Task 5 段 `:1004-1139`） |
| 新增 | `docs/stage-formula-standard.md`（196 行，含文内「验收与版本记录」） |
| 新增 | `docs/superpowers/plans/formula-briefs/task-5-report.md`（本文件） |

沿用 Task 1–4 做法：ledger 由控制器追加，本轮不改
`docs/superpowers/plans/2026-12-20-bubble-尾盘绝技公式-ledger.md`
（控制器限定可改文件为上述 4 个）。建议追加一行：
`Task 5 complete（2026-12-20）：FORMULA_TO_STAGE 五项映射与 to_stage_fields 七键搬运（裁定 B/G），新增 docs/stage-formula-standard.md；聚焦 161 passed、全量 pytest -q -W error tests/ 293 passed 无警告；无 commit。`
工作区非 git，版本记录以文件 + 本报告 + 上述 ledger 行代替 commit，无 commit / SHA / diff。

## 5. 自审

- **裁定 B**：`FORMULA_TO_STAGE` 恰 5 项，值由 `REQUIRED_FIELDS` 去两 timing 得到并顺序配对；
  `to_stage_fields` 补齐 `entry_timing` / `exit_timing` 后按 `REQUIRED_FIELDS` 返回恰好 7 键。
- **裁定 G**：`to_stage_fields` 第一行即 `validate_calibration(formula.calibration)`，之后才读任何
  `Formula` 元信息；未引入递归冻结，篡改口径用例已覆盖。
- **裁定 E / K / A / C / H / D**：`signal_depends_on_close` 仍必填、7 项精确白名单仍无缺失/多余/重复、
  `entry_timing` 仍必填元信息、`amplitude_stat` 仍仅 `median`/`min`；未改任何既有校验分支，
  未为通过测试放宽夹具或校验（`_check_entry_timing` 仅加默认 `field` 参数）。
- **只做字段搬运**：`to_stage_fields` 无表达式解析、无信号生成、无条件取值转换；
  返回字典不含 `signal` 列，符合 spec「回测引擎只消费 `signal` 列」。
- **真实实例核对**：`load_formula("stages/尾盘绝技.json")` → `to_stage_fields` 得 7 键，
  五字段各为 `dict` 且值原样；`FORMULA_TO_STAGE` 与 `stage.REQUIRED_FIELDS`、
  `stage.TIMINGS`、三项 `EXTERNAL_DEPENDENCIES` 全部逐字一致。
- **全局约束**：只写工作区内文件；`bubble/` 下仅 `formula.py` 改动（其余 8 个文件 mtime/大小未变）；
  `tests/` 其余 6 个既有文件未动；非 git 无 commit；只 A 股/中国大陆市场；均线振幅前复权；
  `-W error` 全量 293 passed 无警告。

## 6. Concerns（遗留 / 已知边界）

1. `to_stage_fields` 的返回值是**规范层字典**：`stage.py` 的 `StageConfig.from_dict` 要求
   `stop_loss` / `take_profit` 为 `int`/`float`，而公式层只保证五字段为 `str`/`dict`/`list` 且
   不解析表达式；因此该字典不能直接喂 `StageConfig.from_dict`，把结构化规则译成可执行条件/数值
   属后续转代码任务。已在 `docs/stage-formula-standard.md:181-185` 明写为已知边界。
2. `exit_timing` 默认 `次日开盘` 是显式命名的关键字默认值（不是隐藏兜底），调用方如需 `尾盘`
   必须写入 `exit_timing="尾盘"`，且 `signal_depends_on_close=True` 时会被契约拒绝；
   spec 未规定公式 JSON 里保存 `exit_timing`（顶层多余键会被加载层拒绝），故该值目前只在
   `to_stage_fields` 调用处存在，后续若要持久化需先改 schema 与裁定 B。
3. 原实现里 `check_future_function` 的文案硬编码 `entry_timing=尾盘`，`to_stage_fields` 对
   `exit_timing` 冲突只做前缀包装，内层仍误导定位 —— 已由 Fix round 1/5 按裁定 N 修正：
   给契约函数加 `field` 关键字参数，默认分支措辞不变，`to_stage_fields` 传
   `field="exit_timing"`；既有 Task 3 用例保持绿、无校验放宽。详见文末 F1。
4. `to_stage_fields` 不重复调用 `check_dependencies`（7 项白名单由加载层把关于），
   但会复校口径与两个 timing 的防未来函数契约；直接构造的 `Formula` 若绕过加载层，
   依赖声明不由搬运函数兜底。
5. 返回的五字段值与 `Formula` 共享嵌套容器引用（原样搬运符合"只做字段搬运"）；
   与裁定 G 的「构造后容器仍可变」一致，调用方不应就地改写。规范文档已注明。
6. 本轮未改 ledger（与 Task 1–4 一致，由控制器追加）；报告中的建议行需控制器执行，
   否则进度表 `Task 5: in_progress` 不会自动更新。

---

# Fix round 1/5（裁定 N：错误文案；证据数字更正）

日期：2026-12-20
Review findings：Important #1（`exit_timing` 冲突消息内层仍谎称 `entry_timing=尾盘`）、
Important #2（TDD 证据数字不实）；#3（ledger Step 6）按**裁定 M** 归控制器 bookkeeping，
本轮**未改 ledger**，也未改 `bubble/stage.py` / 其余既有模块。
结论：**FIXED**（无阻塞；裁定 B / E / G / K / D 不变，无校验放宽、无 commit）。

## F1. Changes

| 文件 | 改动 |
|---|---|
| `bubble/formula.py:392-424` | `check_future_function` 增加仅关键字参数 `field: str = "entry_timing"`；`_check_entry_timing(entry_timing, field)` 与冲突消息 `f"未来函数风险：{field}=尾盘 且 …"` 都按该字段点名；默认分支的错误文案逐字不变（既有 Task 3 用例继续绿） |
| `bubble/formula.py:570-604` | `to_stage_fields` 删去误导性的 `try/except` 文案包装，改为 `check_future_function(formula, checked_exit, field="exit_timing")`；`check_future_function(formula, checked_entry)` 保持默认 |
| `bubble/formula.py:74-87, 101-107` | docstring 补 `field` 语义（裁定 N）与 Fix round 1 版本记录 |
| `tests/test_formula.py:1087-1113` | 覆盖断言与新用例（见 F2） |
| `docs/superpowers/plans/formula-briefs/task-5-report.md`（本文件） | 更正第 2 节 TDD 证据的 `-k` 命令归属与真实计数、更新第 1/3/6 节行号与描述，追加本 Fix round 段 |

实测冲突消息（修复后）：

```
未来函数风险：exit_timing=尾盘 且 signal_depends_on_close=True；尾盘成交要求信号在收盘前可确定，依赖当日收盘价会引入未来函数；必须回退到 次日开盘 成交（或改用 14:50 分时信号并显式声明signal_depends_on_close=False）
```

`docs/stage-formula-standard.md` 无需改动：其第 5 节「防未来函数契约」与第 6 节映射表
描述的是字段映射与契约本身，未复刻误导文案。

## F2. Covering tests

- **`test_formula_to_stage_mapping_rejects_future_function_exit`**（加强）：
  保留 `match="次日开盘"`，新增 `assert "exit_timing=尾盘" in message`、
  `assert "exit_timing" in message`、**`assert "entry_timing=尾盘" not in message`**
  （`tests/test_formula.py:1092-1097`），即 finding 1 要求的"点名实际字段且不含 `entry_timing=尾盘`"。
- **`test_exit_timing_conflict_names_actual_field`**（新增，`tests/test_formula.py:1100-1113`）：
  `check_future_function(formula, "尾盘", field="exit_timing")` 消息含 `exit_timing=尾盘`、
  不含 `entry_timing=尾盘`；默认分支 `check_future_function(formula, "尾盘")` 仍含
  `entry_timing=尾盘`（裁定 D：不放宽既有校验/语义）；`field="exit_timing"` 下非法枚举 `盘中`
  也点名 `exit_timing`。用例名不含 `mapping` / `standard` / `to_stage_fields`，
  故不改变 `-k "mapping or standard"`（28 项）的历史选择计数。
- 既有 146 个 Task 1–4 用例与其余 Task 5 用例全部保持绿；`test_future_function_direct_call_rejects_tail_close`、
  `test_contract_checks_revalidate_calibration_ruling_j` 等直接调用契约函数的用例验证
  `field` 默认值语义未变。

## F3. Commands and output（真实日志）

**`-k "mapping or standard"` 选择复跑（finding 2 的真实计数；文档已建立，故为绿）**：

```
$ python -m pytest tests/test_formula.py -k "mapping or standard" -v -W error
...
tests/test_formula.py::test_standard_doc_covers_all PASSED               [ 71%]
tests/test_formula.py::test_standard_doc_sections_defined[JSON \u7ed3\u6784] PASSED [ 75%]
tests/test_formula.py::test_standard_doc_sections_defined[\u5b57\u6bb5\u53d6\u503c] PASSED [ 78%]
tests/test_formula.py::test_standard_doc_sections_defined[\u5199\u6cd5\u7ea6\u5b9a] PASSED [ 82%]
tests/test_formula.py::test_standard_doc_sections_defined[\u53e3\u5f84\u8986\u76d6\u89c4\u5219] PASSED [ 85%]
tests/test_formula.py::test_standard_doc_sections_defined[\u5916\u90e8\u4f9d\u8d56\u58f0\u660e\u89c4\u5219] PASSED [ 89%]
tests/test_formula.py::test_standard_doc_sections_defined[\u9632\u672a\u6765\u51fd\u6570\u5951\u7ea6] PASSED [ 92%]
tests/test_formula.py::test_standard_doc_sections_defined[\u4e03\u5b57\u6bb5\u6620\u5c04\u8868] PASSED [ 96%]
tests/test_formula.py::test_standard_doc_mapping_table PASSED            [100%]

===================== 28 passed, 134 deselected in 0.22s ======================
```

该选择共 28 项，其中 9 项读规范文档（`test_standard_doc_covers_all` 1、
`test_standard_doc_sections_defined` 7、`test_standard_doc_mapping_table` 1）；
缺文档时应为 9 failed（算术推算，非运行日志，已在第 2 节明确标注）。
原报告把另一条命令 `-k "mapping or to_stage_fields"` 的
`1 failed, 20 passed, 140 deselected` 置于该语境，已在第 2 节按命令分别更正。

**单文件（要求命令）**：

```
$ python -m pytest -v -W error C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests/test_formula.py
tests/test_formula.py::test_formula_to_stage_mapping_rejects_future_function_exit PASSED [ 93%]
tests/test_formula.py::test_exit_timing_conflict_names_actual_field PASSED [ 93%]
...
tests/test_formula.py::test_standard_doc_mapping_table PASSED            [100%]

============================= 162 passed in 1.18s =============================
```

**全量（要求命令）**：

```
$ python -m pytest -q -W error C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests
........................................................................ [ 24%]
........................................................................ [ 48%]
........................................................................ [ 73%]
........................................................................ [ 97%]
......                                                                   [100%]
294 passed in 4.41s
```

计数：162 = 161（修复轮前单文件）+ 1 新用例；294 = 293 + 1；无 warning、无失败，
132 个既有模块用例保持绿。

## F4. 自审与遗留

- 裁定 N：`exit_timing` 冲突消息实测为 `未来函数风险：exit_timing=尾盘 …`，不含
  `entry_timing=尾盘`；默认 `entry_timing` 分支文案逐字不变，既有测试未放宽。
- 裁定 B / E / G / K / D：`FORMULA_TO_STAGE` 仍 5 项、`to_stage_fields` 仍 7 键且只搬运、
  `validate_calibration` 仍是第一行、必填 bool 与 7 项白名单校验一行未改；
  新增 `field` 仅影响错误消息措辞（`_check_entry_timing` 的 `field` 参数本轮之前已存在）。
- 裁定 M：ledger 与 `docs/superpowers/plans/2026-12-20-bubble-尾盘绝技公式-ledger.md`
  一律未动，Step 6 验收结论由控制器追加；本文第 4 节的建议行仍有效。
- 变更文件仅 `bubble/formula.py`、`tests/test_formula.py`、本报告；规范文档无需改；
  非 git 无 commit。遗留提示：第 2 节中的 `9 failed, 19 passed, 133 deselected` 是按
  28 项选择、9 项读文档的算术推算（文档已建，无法复现历史缺文档态），已显式标注为推算。

---

# 最终审查修复波（裁定 O / P + 1 Minor）

日期：2026-12-20
Review findings：Important #1（五字段空值静默通过，裁定 P）、
Important #2（尾盘绝技专用白名单被当全局模板，裁定 O）；Minor（`StageConfig.from_dict`
显式传参措辞）。裁定 M 的 ledger 项仍归控制器，**本轮未改 ledger**；
裁定 A–N 全部不变，`bubble/stage.py` 与其余 7 个既有模块未动。
结论：**FIXED**（无阻塞、无 commit）。

## G1. Changes

| 文件 | 改动 |
|---|---|
| `bubble/formula.py:249-263` | 新增 `_has_content(value)`：递归判定结构化值是否含非空叶（字符串按 `strip()`；Mapping/list 递归汇总；嵌套标量非 `None` 即算内容），使 `{"规则": []}` 等"等价空结构"被识别 |
| `bubble/formula.py:266-282` | `_check_formula_value` 在类型检查后加 `if not _has_content(value): raise ValueError(f"{name} 不得为空…")`，点名字段；`""` / `{}` / `[]`、纯空白串、全空嵌套一律拒绝（裁定 P） |
| `bubble/formula.py:473-478` | `check_dependencies` docstring 明确「**当前白名单为尾盘绝技专用，新增策略须先扩充/参数化常量再加载**」，说明 7 项取自尾盘绝技 spec、须先扩充常量与口径键映射、不得虚报三项外部依赖；**裁定 K 的 7 项精确白名单代码一行未改**，未做可注入实现 |
| `bubble/formula.py:22-24, 68-70, 112-115` | 顶层 docstring 补空值校验说明（裁定 P）、白名单专用性说明（裁定 O）与本轮版本记录 |
| `docs/stage-formula-standard.md:6, 83-87, 126-133` | 文件头适用范围加注白名单专用性；§2 写法约定新增第 7 条；§4 加引用块标注「当前白名单为尾盘绝技专用，新增策略须先扩充/参数化常量再加载」并解释报错误导与不虚报依赖 |
| `docs/stage-formula-standard.md:165-168` | Minor 修正：`StageConfig.from_dict` 的 `signal_depends_on_close` 默认 `False`，改为「**约定**由调用方显式传（强制校验发生在引擎）」，不再称"要求配置方显式传" |
| `tests/test_formula.py:1161-1221` | 追加 4 组覆盖用例（见 G2） |
| 本报告 | 追加本段与真实日志 |

夹具与实例：`_valid_data()` 与 `stages/尾盘绝技.json` 的五字段均有非空内容，
按裁定 D 无需合法化、无校验放宽；`FORMULA_TO_STAGE`、`to_stage_fields`、
`validate_calibration` / `resolve_calibration` / 两个 `check_*` 的判定分支均未改。

## G2. Covering tests

- **`test_formula_empty_field_value_raises`**（新增，`tests/test_formula.py:1175-1182`）：
  5 字段 × 3 空值（`""` / `{}` / `[]`）共 15 例，断言 `validate_formula` 抛
  `ValueError` 且 `match=field` 点名字段。
- **`test_formula_equivalent_empty_structure_raises`**（新增，`:1185-1191`）：
  5 字段 × 4 等价空结构（`{"规则": []}`、`{"字段": "", "规则": []}`、`[""]`、`[{}]`）
  共 20 例，覆盖"有键但无内容"的漏填。
- **`test_tail_formula_still_loads_after_empty_check`**（新增，`:1193-1204`）：
  收紧后 `load_formula(_TAIL_JSON)` 仍返回 `Formula`、五字段非空；
  `validate_formula(_tail_raw())` 与从临时文件 `load_formula` 均通过（裁定 P/D）。
- **`test_doc_whitelist_is_strategy_specific`**（新增，`:1206-1221`）：
  机器核对文档与 `check_dependencies.__doc__` 都含 `尾盘绝技专用` 与
  `新增策略须先扩充/参数化常量再加载`，且用 `_section_lines` 断言标注分别出现在
  §2「2. 写法约定」与 §4「4. 外部依赖声明规则」内；并确认白名单仍是
  `EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES` 的 7 项（裁定 K/O）。
- 既有 `test_tail_formula_loads`、`test_formula_invalid_field_type_raises` 等
  162 个用例全部保持绿；新增用例名不含 `mapping` / `standard` / `to_stage_fields`，
  故 `-k "mapping or standard"` 选择仍为 28 项，F3 的计数继续有效。

## G3. Commands and output（真实日志）

**RED（先写测试，实现/标注未落）**：

```
$ python -m pytest tests/test_formula.py -k "empty_field_value or equivalent_empty or still_loads_after_empty or whitelist_is_strategy" -q -W error
FAILED tests/test_formula.py::test_formula_equivalent_empty_structure_raises[bad3-\u6b62\u76c8\u6761\u4ef6]
FAILED tests/test_formula.py::test_doc_whitelist_is_strategy_specific - Asser...
36 failed, 1 passed, 162 deselected in 1.60s
```

36 failed = 15 基本空值 + 20 等价空结构 + 1 文档标注；1 passed 是
`test_tail_formula_still_loads_after_empty_check`（当时校验未收紧即已通过）。
失败原因分别是未抛 `ValueError`（空值静默通过）与文档/docstring 缺专用性标注，
与裁定 O/P 的预期一致，非夹具或环境错误。

**GREEN（聚焦）**：

```
$ python -m pytest tests/test_formula.py -k "empty_field_value or equivalent_empty or still_loads_after_empty or whitelist_is_strategy" -q -W error
.....................................                                    [100%]
37 passed, 162 deselected in 0.99s
```

**单文件（要求命令）**：

```
$ python -m pytest -v -W error C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests/test_formula.py
tests/test_formula.py::test_tail_formula_still_loads_after_empty_check PASSED [ 99%]
tests/test_formula.py::test_doc_whitelist_is_strategy_specific PASSED    [100%]

============================= 199 passed in 1.28s =============================
```

**全量（要求命令）**：

```
$ python -m pytest -q -W error C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests
........................................................................ [ 21%]
........................................................................ [ 43%]
........................................................................ [ 65%]
........................................................................ [ 87%]
...........................................                              [100%]
331 passed in 4.46s
```

计数：199 = 162（上一轮）+ 37 新增；331 = 294 + 37；`-W error` 下无 warning、
无失败，132 个既有模块用例保持绿。

## G4. 自审与遗留

- 裁定 P：空值判定落在 `validate_formula` 调用的 `_check_formula_value`，错误消息以
  `{name} 不得为空` 开头并点名字段；递归"非空叶"判定避免 `{"规则": []}` 漏网，
  也不会误拒"部分空、部分有内容"的结构（如带空 `数据依赖` 但 `规则` 非空的字段）。
- 裁定 O：仅做文档/docstring 标注 + 机器核对测试；`check_dependencies` 的白名单常量与
  校验逻辑一字未改，仍为 7 项精确白名单，未做成可注入（超范围）。规范文档明确写出
  "不得虚报本策略不需要的三项外部依赖"与报错误导的成因。
- 裁定 D/K/G/E/B 等一律未放宽；`stages/尾盘绝技.json` 加载与 `to_stage_fields` 七键搬运
  由既有及新增用例覆盖。
- 裁定 M：ledger 未动，Step 6 验收结论仍由控制器追加。
- 变更文件仅 `bubble/formula.py`、`tests/test_formula.py`、`docs/stage-formula-standard.md`、
  本报告；全部在工作区内，非 git 无 commit。
- 遗留（本轮范围外）：`{"规则": []}` 之外的"语义上无意义但含非空叶"内容（如
  `{"规则": [" "]}`，纯空白串叶）已被 `strip()` 判定拦下；键名承载规则文本、
  值为空的字典会被当作空结构，规范文档亦未允许这种写法。
