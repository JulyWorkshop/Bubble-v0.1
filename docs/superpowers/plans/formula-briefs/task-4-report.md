# Task 4 报告：尾盘绝技正式公式实例

日期：2026-12-20
Brief：`docs/superpowers/plans/formula-briefs/task-4-brief.md`
Spec（权威）：`docs/superpowers/specs/2026-12-20-bubble-尾盘绝技公式-design.md`
结论：**DONE**（无阻塞；遗留提示见第 6 节）
工作区非 git，**无 commit**；仅新增 `stages/尾盘绝技.json`、`docs/stages/尾盘绝技.md`、修改 `tests/test_formula.py`，并新增本报告与配套目录。
遵循裁定 A / C / E / G / H / J / K；未改动 `bubble/` 下任何模块（8 个既有模块）、未改动 `tests/` 下 6 个既有文件。

## 1. 实现了什么（Step 3 / Step 4）

### 1.1 `stages/尾盘绝技.json`（机器可读真源，126 行）

顶层键恰为 `FORMULA_FIELDS` 五中文名 + 四个元信息键（`stages/尾盘绝技.json:2,25,57,73,89,114-125`）：

| 顶层键 | 取值 |
|---|---|
| 五字段 | 各为 `dict`（`字段` / `规则` / `量化判定` / `与回测引擎的关系` / `数据依赖`），值为 str / list，满足 Task 1 的 str/dict/list 类型检查；`规则` 逐字收录 spec 第 61–109 行与 brief「公式原文」的全部规则行 |
| `entry_timing` | `"次日开盘"`（裁定 A：`signal_depends_on_close: true` → spec 第 87 行"回退到次日开盘成交"） |
| `calibration` | `{}`，留空由 `resolve_calibration` 用 `_CALIBRATION_SPEC` 补全为 7 项默认口径；不写自定义口径键（裁定 H） |
| `data_dependencies` | 7 项，顺序为 `EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES`，名称逐字取 spec 第 113–121 行（裁定 C / K） |
| `signal_depends_on_close` | `true`（裁定 E，显式必填） |

量化判定逐条写进对应字段，不藏在说明文字里：

- **默认决定 4**（`stages/尾盘绝技.json:41-46`）：`MA30[t] > MA30[t-5]`；均线值位于开盘价与收盘价之间（不含上下影线，即 `open <= MA[n] <= close`）；`low <= MA10 <= close` 且 MA10 向上；触碰 MA10 指 `low <= MA10`；`(MA5 - MA10) >= (close - MA5)`（不头重脚轻，可以脚重头轻不可头重脚轻）；`MA5[t] < MA5[t-1]` 触发则不开仓。
- **默认决定 2**（`stages/尾盘绝技.json:102-105`）：买入日前 7 个交易日；剔除成交量大于近 7 日成交量中位数 1.5 倍的放量日；中位数作挂单基准、最低值作保守基准；`开盘价 + 基准振幅`；高开/低开以开盘价相对前收盘价 `±0.5%` 为界；超预期高开按 `≥2%`；分仓默认先挂 `1/2` 仓位；三种模型（低开/平开/震荡高走、低开/高开高走后再低走、高开低走）逐一列明。
- **默认决定 1 / 3**（`stages/尾盘绝技.json:12-15`）：`sh000001` 上证指数、上涨家数 1800（1700 不写入第一版）、自然跌停家数 < 15、ST 与涨跌停口径、股票池为沪深京全部正常交易 A 股。
- `amplitude_stat` 合法值只写 `median` / `min`，全文无 `minimum`（裁定 H）。

### 1.2 `docs/stages/尾盘绝技.md`（权威人读版，141 行）

- 五个字段标题逐字齐备（`docs/stages/尾盘绝技.md:14,31,58,69,80`），每字段含规则原文 + 量化判定小节；`### 字段 2` 保留"**与回测引擎的关系**"原文段落（`docs/stages/尾盘绝技.md:56`）。
- 口径默认值表（`docs/stages/尾盘绝技.md:101-115`）列出 7 个 `calibration` 键与默认值，并说明 `{}` 留空、显式覆盖、`median / min` 合法枚举、前复权口径。
- 数据依赖表（`docs/stages/尾盘绝技.md:117-131`）逐字列 7 项，用"当前已有"/"**外部依赖**"区分；三项外部依赖名与 `EXTERNAL_DEPENDENCIES` 完全一致。
- 防未来函数说明（`docs/stages/尾盘绝技.md:133-137`）：解释 `signal_depends_on_close=true` 与"回退到次日开盘成交"、两 `check_*` 加载即把关、只有 14:50 分时信号并声明 `False` 才允许 `尾盘` 成交。
- 末尾版本记录（`docs/stages/尾盘绝技.md:139-141`）；文件头声明 JSON 为真源、MD 为人读版、两者字段必须一致，并声明不删规则、不抓数据、不写信号生成代码。

## 2. TDD 证据

**RED（Step 2）** — 先写 5 个失败测试、两个产物文件尚未创建：

```
$ python -m pytest tests/test_formula.py -k tail_formula -v
collecting ... collected 145 items / 140 deselected / 5 selected
E       FileNotFoundError: [Errno 2] No such file or directory: '...\\stages\\尾盘绝技.json'
E       FileNotFoundError: [Errno 2] No such file or directory: '...\\docs\\stages\\尾盘绝技.md'
====================== 5 failed, 140 deselected in 0.41s ======================
```

为何是预期失败：brief Step 2 明确 `Expected: FAIL（文件不存在）`；5 个用例分别因 `load_formula` / `read_text` 读不到 JSON 与 Markdown 而失败，不是断言写错、夹具不合法或环境问题。

**迭代（Step 5 前）**：写完两个文件后首次 GREEN 尝试为 `3 failed, 2 passed`，三处均为真实内容缺陷，按"测试为准"修产物/测试用词，未放宽任何校验：

1. `test_tail_formula_core_rules_present` 的关键词用了改写版 `至少 3 根均线穿过阳线实体`，而 spec 逐字原文是 `至少 3 根穿过阳线实体` → 改测试关键词为逐字原文（`tests/test_formula.py:811`）。
2. JSON 与 MD 的量化说明里写了"不得写 minimum"来解释裁定 H，反而把 `minimum` 写进公式 → 两文件均改为"不采用其它枚举写法"（`stages/尾盘绝技.json:102`、`docs/stages/尾盘绝技.md:94`），落实裁定 H。

**GREEN（Step 5）** — 同一命令：

```
$ python -m pytest tests/test_formula.py -k tail_formula -v
tests/test_formula.py::test_tail_formula_loads PASSED                    [ 20%]
tests/test_formula.py::test_tail_formula_core_rules_present PASSED       [ 40%]
tests/test_formula.py::test_tail_formula_quantified_rules PASSED         [ 60%]
tests/test_formula.py::test_tail_formula_dependencies_complete PASSED    [ 80%]
tests/test_formula.py::test_tail_formula_markdown_matches PASSED         [100%]
====================== 5 passed, 140 deselected in 0.18s ======================
```

**报告前全量（只跑一次）**：

```
$ python -m pytest -q -W error tests/
........................................................................ [ 25%]
........................................................................ [ 51%]
........................................................................ [ 77%]
.............................................................            [100%]
277 passed in 4.31s
```

计数核对：145 = 140（Task 3 结束）+ 5 新增；277 = 272 + 5；132 个既有模块用例保持绿，无警告。

## 3. 本轮新增测试（`tests/test_formula.py:736-896`）

| 测试名 | 覆盖 |
|---|---|
| `test_tail_formula_loads` | `load_formula` 返回 `Formula`、五字段非空且为 str/dict/list；`entry_timing == 次日开盘`、`signal_depends_on_close is True`；**先 `validate_calibration` 复校**（裁定 G/J）再断言 `calibration == _CALIBRATION_DEFAULTS`；两 `check_*` 在真实实例上返回 `None` |
| `test_tail_formula_core_rules_present` | 买入条件含 15 个核心细节关键词（`MA30`、至少 3 根穿实体、10 日线托起、触碰 MA10、不头重脚轻、5 日线向下、坚决不开仓、尾盘最后 5-10 分钟、打底仓 20% / 加 30% 等）；并**逐行核对 spec 第 61–109 行与 brief「公式原文」的全部规则行**在 JSON 与 MD 中均逐字出现（>40 行） |
| `test_tail_formula_quantified_rules` | 默认决定 4 的 5 条判定 + 默认决定 2 的 8 个量化口径逐条断言；`calibration == {}`、全文无 `minimum`、含 `median`/`min`/`sh000001`/`1800`/`1700`/`前复权` |
| `test_tail_formula_dependencies_complete` | JSON 与 `Formula.data_dependencies` 恰为 `EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES` 的 7 项、无重复（`len(set(...)) == 7`），且 `check_dependencies` 通过 |
| `test_tail_formula_markdown_matches` | 五字段标题（正则 `^#{2,4} .*`）+ 7 项依赖名 + "当前已有"/"外部依赖" + 7 个口径键与默认值 + `signal_depends_on_close`/`未来函数`/`次日开盘成交`/`median / min`；并逐条核对 JSON 与 MD 的量化判定一致 |

辅助：`_ROOT` / `_TAIL_JSON` / `_TAIL_MD` 用相对测试文件的绝对路径定位（`tests/test_formula.py:740-742`，避免依赖 cwd，语义与 brief 的 `load_formula("stages/尾盘绝技.json")` 一致）；`_flatten` 把结构化规则折成可检索文本（`tests/test_formula.py:765-776`）；`_QUANTIFIED_DECISION_4` / `_QUANTIFIED_DECISION_2` 为独立字面量 oracle（`tests/test_formula.py:745-763`）。

## 4. 文件变更 / 版本记录（Step 6）

| 操作 | 路径 |
|---|---|
| 新增目录 | `stages/`、`docs/stages/` |
| 新增 | `stages/尾盘绝技.json`（机器可读真源） |
| 新增 | `docs/stages/尾盘绝技.md`（权威人读版，含文内「版本记录」段） |
| 修改 | `tests/test_formula.py`（仅追加 Task 4 段 `736-896`，既有 140 用例一行未改） |
| 新增 | `docs/superpowers/plans/formula-briefs/task-4-report.md`（本文件） |

沿用 Task 1–3 做法：ledger 由控制器追加，本轮不改 `docs/superpowers/plans/2026-12-20-bubble-尾盘绝技公式-ledger.md`。建议追加一行：
`Task 4 complete（2026-12-20）：新增 stages/尾盘绝技.json 与 docs/stages/尾盘绝技.md；聚焦 5 passed，全量 pytest -q -W error tests/ 277 passed；裁定 A/C/E/G/H/J/K 已落实；无 commit。`
工作区非 git，版本记录以文件 + 报告 + 上述 ledger 行代替 commit，无 commit / SHA / diff。

## 5. 自审

- **逐字核对**（脚本复核，非仅凭肉眼）：spec 第 61–109 行 29 条规则行、brief「公式原文」26 行，在 JSON 的规则值与 MD 中均 100% 命中；JSON 规则行除 `量化判定` 的结构化补充句外均能在 MD 找到对应表述（补齐了 `MA30 口径默认前复权价格…同源。` 一句）。数据依赖 7 项与 `EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES` 逐字相等、无重复。
- **裁定 A / E**：实例写 `entry_timing: 次日开盘` + `signal_depends_on_close: true`，`check_future_function(formula, formula.entry_timing)` 通过，无未来函数；若误写 `尾盘` 会被加载层拒绝并提示回退。
- **裁定 C / K**：`data_dependencies` 恰好 7 项白名单、顺序为常量拼接顺序；`check_dependencies` 在真实实例上通过，无缺/多余/重复。
- **裁定 G / J**：测试读取 `Formula.calibration` 断言默认值前先 `validate_calibration(formula.calibration)`；未引入递归冻结，未改 `bubble/formula.py`。
- **裁定 H**：`calibration` 为 `{}`（无自定义口径键）；`amplitude_stat` 只出现合法值 `median` / `min`，JSON 与 MD 全文无 `minimum`。
- **全局约束**：只写工作区内文件；非 git 无 commit；只 A 股/中国大陆市场；均线振幅默认前复权；完整保留规则（含分时尾盘确认、盘中买入、上涨/跌停家数、高贝塔止盈），未删成"只能日线回测"版；未实现数据抓取、未写信号生成代码、未改 `bubble/` 8 个模块与 `tests/` 6 个既有文件。
- **结构合法性**：`load_formula` 的必填/多余键/类型/UTF-8-sig/口径补全/两契约校验全部通过，JSON 可被 Task 1–3 的加载层原样消费，无需任何放宽（裁定 D/I 语义不受影响）。
- 复杂度：新增 5 个纯读文件测试，运行 0.18s；无 IO 写、无网络、无新依赖。

## 6. Concerns（遗留 / 已知边界）

1. spec 第 106–109 行"三种模型"为三条嵌套子弹，brief 第 56 行为一行合并转写；两者措辞略有差异。为同时满足"spec 权威"与"brief 逐字使用"，JSON 的 `规则` 同时收录了 spec 三条子弹与 brief 合并行，MD 亦同时收录，故该处为**并列的两种逐字口径**而非规则冲突；后续转代码时以 spec 三条为准。
2. 依赖表把"交易日历、涨跌停阈值、ST 标识"标为"当前已有（部分已有，ST 标识需外部数据）"，与 spec 表格"部分已有，ST 标识需外部数据"一致；`EXISTING_DEPENDENCIES` 仍按裁定 C 把它归入"已有四项"，若后续数据接入证明其应整体转为外部依赖，需先改 `bubble/formula.py` 常量（本任务禁止改）。
3. JSON 各字段的 `数据依赖` 子键是逐条规则到 7 项依赖的**说明性**映射（嵌套键不受白名单约束）；真正被 `check_dependencies` 校验的仍是顶层 `data_dependencies`，二者内容一致但只有后者是机器真源。
4. 本轮未改 ledger（与 Task 1–3 一致，由控制器追加）；报告中的建议行需控制器执行，否则进度表 `Task 4: in_progress` 不会自动更新。

---

# Fix round 1/5（裁定 L）：逐字 oracle 改为章节标题锚定

日期：2026-12-20
Review finding（Important）：`tests/test_formula.py:828-846` 的逐字 oracle 用硬编码行号切片 `spec_lines[60:109] + brief_lines[20:56]` 读活文档，spec/brief 增删一行即错位，导致假失败/假通过。
**裁定 L（binds）**：定位改为按 Markdown 章节标题锚定（标题到下一标题），不再用硬编码行号切片；断言内容仍逐字核对 spec 原文片段；不改 `bubble/`、不放宽既有校验、不改既有 140 个用例的语义。
结论：**FIXED**（无遗留 Important）。

## F1. Changes

| 文件 | 改动 |
|---|---|
| `tests/test_formula.py`（唯一代码改动） | 新增常量 `_SPEC_PATH` / `_BRIEF_PATH` / `_SPEC_FORMULA_HEADING`（`标准 stage 公式`）/ `_BRIEF_FORMULA_HEADING`（`公式原文（spec 第 61–109 行，逐字使用）`）/ `_FIELD_HEADINGS`（五个字段标题）/ `_HEADING_RE` 与独立字面量 `_VERBATIM_SPEC_FRAGMENTS`（6 条 spec 逐字片段），位于 `tests/test_formula.py:786-816`。 |
| `tests/test_formula.py` | 新增 `_headings(text)`（`tests/test_formula.py:818-824`：列出 `(级别, 标题)`）、`_section_lines(text, heading)`（`:827-849`：按标题锚定取"标题到下一同级或更高级标题"的正文；子标题保留；定位不到即 `AssertionError` 并列出可用标题，防止切到空列表假通过）、`_oracle_rule_lines()`（`:852-863`：从 spec「标准 stage 公式」与 brief「公式原文」两章节抽逐字规则行）。 |
| `tests/test_formula.py` | `test_tail_formula_core_rules_present` 的 oracle 由 `spec_lines[60:109] + brief_lines[20:56]` 改为 `_oracle_rule_lines()`（`tests/test_formula.py:906-914`）；逐行断言 JSON 规则值与人读版含该行、且 `len(rules) > 40` 的语义**完全保留**，仅定位机制改为标题锚定。 |
| `tests/test_formula.py` | 新增覆盖用例 `test_tail_formula_verbatim_oracle_heading_anchors`（`tests/test_formula.py:917-949`）。 |

`spec` / `brief` / `stages/尾盘绝技.json` / `docs/stages/尾盘绝技.md` / `bubble/` 全部未改：锚点直接命中现有章节标题，**不需要修标题**；既有 140 个用例一行未动，无校验放宽、无新依赖、无 commit。

## F2. Covering tests

- **`test_tail_formula_verbatim_oracle_heading_anchors`**（新增）：断言 `_headings` 能解析出 `(2, 标准 stage 公式)`、`(2, 公式原文（spec 第 61–109 行，逐字使用）)` 及五个 `(3, 字段 N：…)` 标题；两个章节正文各自含五个 `### 字段 N` 子标题与 `_VERBATIM_SPEC_FRAGMENTS` 的 6 条逐字 spec 片段；越界检查（`数据依赖清单`、`Global Constraints` 不出现在抽出章节里）；`len(_oracle_rule_lines()) > 40` 防假通过；在章节前/内部插入行后锚点仍命中同一批逐字片段（行号漂移不变性）；不存在的标题触发 `AssertionError: 找不到章节标题`（并列出可用标题）。
- **`test_tail_formula_core_rules_present`**（既有 Task 4 用例，语义未放宽）：以标题锚定后的 `_oracle_rule_lines()` 逐字核对 JSON 与 MD，继续保证五段规则原文不失真。
- 其余 4 个 Task 4 用例（`test_tail_formula_loads` / `test_tail_formula_quantified_rules` / `test_tail_formula_dependencies_complete` / `test_tail_formula_markdown_matches`）与 140 个 Task 1–3 用例全部保持绿；裁定 A/C/E/G/H/J/K 不受影响。

## F3. Commands and output

**环境说明**：按要求的两条命令本身在本轮首次执行即绿（`146 passed` / `278 passed`）。随后为覆盖用例补上"行号漂移不变性"断言再跑时，沙箱拒绝了 pytest 对系统临时目录旧 `garbage-*` 的清理（用户取消该 bulk delete，未执行删除，未重试等价删除）。最终复跑改用**工作区内**的 pytest 临时根 `PYTEST_DEBUG_TEMPROOT=C:/Users/July Workshop/Desktop/Target/Bubble V0.1/.pytest_tmp_task4fix`，绕开系统临时路径清理，不删除任何既有文件；命令与断言范围不变。该目录仅含 pytest 自身生成的 `pytest-0` / `pytest-1` 空夹具目录，不影响产物。

单文件（verbose、-W error）：

```
$ PYTEST_DEBUG_TEMPROOT="C:/Users/July Workshop/Desktop/Target/Bubble V0.1/.pytest_tmp_task4fix" python -m pytest -v -W error C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests/test_formula.py
tests/test_formula.py::test_tail_formula_loads PASSED                    [ 96%]
tests/test_formula.py::test_tail_formula_core_rules_present PASSED       [ 97%]
tests/test_formula.py::test_tail_formula_verbatim_oracle_heading_anchors PASSED [ 97%]
tests/test_formula.py::test_tail_formula_quantified_rules PASSED         [ 98%]
tests/test_formula.py::test_tail_formula_dependencies_complete PASSED    [ 99%]
tests/test_formula.py::test_tail_formula_markdown_matches PASSED         [100%]
============================= 146 passed in 0.59s ==============================
```

全量（-q -W error）：

```
$ PYTEST_DEBUG_TEMPROOT="C:/Users/July Workshop/Desktop/Target/Bubble V0.1/.pytest_tmp_task4fix" python -m pytest -q -W error C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests
........................................................................ [ 25%]
........................................................................ [ 51%]
........................................................................ [ 77%]
..............................................................           [100%]
278 passed in 4.09s
```

计数：146 = 140（Task 1–3）+ 5（Task 4 原用例）+ 1（本轮覆盖用例）；278 = 272 + 5 + 1；无 warning、无 error、无失败。

## F4. 自审与遗留

- 标题锚定用"下一同级或更高级标题"作边界，故 `### 字段 N` 子标题留在 `##` 章节内、而 `## 数据依赖清单` 会被正确截断；找不到标题即显式报错，空 oracle 不可能静默通过。
- 独立字面量 `_VERBATIM_SPEC_FRAGMENTS` 不引用实现常量或活文档行号，仍是"内容逐字核对 spec 原文片段"的 oracle；`_oracle_rule_lines()` 的过滤只去空行与标题行，规则文本一律 `.strip()` 后逐字比对，与修复前口径相同。
- 未改 `docs/stages/尾盘绝技.md`（锚点无需修标题）、未改 `bubble/` 任何模块、未改 `tests/` 其余 6 个文件、未改 ledger、无 commit。
- 遗留：`.pytest_tmp_task4fix/` 为沙箱规避所用的 pytest 临时根（仅空夹具目录），如需保持工作区洁净可由控制器删除；两条验证命令自带该环境变量才不会触碰系统临时目录清理。
