# Task 2 报告：口径默认参数与量化规则固化

日期：2026-12-20
Brief：`docs/superpowers/plans/formula-briefs/task-2-brief.md`
结论：**DONE**（无阻塞；遗留提示见「Concerns」）
工作区非 git，**无 commit**；仅修改 `bubble/formula.py` 与 `tests/test_formula.py`。

## 1. 实现了什么（Step 3）

`bubble/formula.py` 新增 brief Interfaces 要求的三个产出，`__all__` 同步导出：

| 接口 | 实现 |
|---|---|
| `DEFAULT_CALIBRATION: dict` | 7 个键，键序即 brief 给出顺序；值逐字为 `sh000001 / 1800 / 7 / 1.5 / "median" / 15 / 5`，落在 `index_code, breadth_up_threshold, amplitude_lookback, volume_spike_multiple, amplitude_stat, limit_down_threshold, ma30_lookback`（`bubble/formula.py:94-102`） |
| `resolve_calibration(override: dict \| None) -> dict` | 以 `deepcopy(DEFAULT_CALIBRATION)` 为底，仅用 `override` 中**显式给出的键**覆盖；覆盖前 `validate_calibration(override)`、合并后再 `validate_calibration(resolved)`；返回完整且独立的新字典，不污染常量与入参；`None` / `{}` 均返回纯默认值（`bubble/formula.py:241-262`） |
| `validate_calibration(cal: Mapping[str, Any]) -> None` | 非 Mapping、未知键、取值类型/范围非法一律 `ValueError` 并点名键；只校验出现的键，可直接用于部分覆盖（`bubble/formula.py:219-238`） |

`_check_calibration_value`（`bubble/formula.py:180-216`）逐键取值域：

- `index_code`：非空 `str`；`amplitude_stat`：`"median"`（默认）/ `"min"`（最低值作保守基准，spec 默认决定 2）；
- 四个家数/回看类键（`breadth_up_threshold, amplitude_lookback, limit_down_threshold, ma30_lookback`）：正整数，显式排除 `bool`（`bool` 是 `int` 子类）；
- `volume_spike_multiple`：有限正数（int/float），拒绝负数、0、非数字、`NaN`/`inf`、超大 int 溢出、`bool`。

**接入 `validate_formula`**（`bubble/formula.py:297-313`）：保留 Task 1 的 `_check_calibration` 类型检查与 `deepcopy`，随即调用 `resolve_calibration` 补全；末尾调用 `validate_calibration(calibration)` 对完整口径再把关；因 `Formula` 为 frozen，补全后的字典在**构造时**通过 `calibration=` 传入，未用 `object.__setattr__`，未放宽任何既有检查。`load_formula` 经委托自动获得完整口径，Task 4 的 JSON 留空 `calibration` 可直接被补全。

模块 docstring 新增「口径默认值（Task 2）」表（7 项与 spec「实现者默认决定」1–4、规则第 3 条的对应关系），写明"未知键、负数阈值、非数字一律报错，不许静默改动，也不得为改善结果调低阈值；均线、振幅口径默认使用前复权价格"，并追加「版本记录」段作为文件内版本记录。

约束核对：默认值改动只能通过 `calibration` 显式覆盖；`resolve_calibration` 不做任何自动调低/放宽（无 `min()`、无结果驱动的参数调整）；未改动成本假设；无信号生成、无数据抓取；仅新增标准库 `math`（无第三方新依赖），其余沿用 `json / collections.abc / copy / dataclasses / pathlib / typing` 与同包 `.stage.TIMINGS`。

## 2. TDD 证据

**RED（Step 2）** — 先写完失败测试、未动实现，命令：

```
python -m pytest tests/test_formula.py -k calibration -v
```

实际失败输出（`collecting ...` 后即中断）：

```
=================================== ERRORS ====================================
___________________ ERROR collecting tests/test_formula.py ____________________
ImportError while importing test module 'C:\Users\July Workshop\Desktop\Target\Bubble V0.1\tests\test_formula.py'.
Traceback:
tests\test_formula.py:19: in <module>
    from bubble.formula import (
E   ImportError: cannot import name 'DEFAULT_CALIBRATION' from 'bubble.formula' (C:\Users\July Workshop\Desktop\Target\Bubble V0.1\bubble\formula.py)
=========================== short test summary info ============================
ERROR tests/test_formula.py
!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
============================== 1 error in 0.24s ===============================
```

为何是预期失败：brief Step 2 明确 `Expected: FAIL（常量不存在）`。测试在收集期 import `DEFAULT_CALIBRATION`（及两个新函数），实现文件此时仍只有 Task 1 的结构部分，因此恰好是常量缺失导致的 collection error，不是断言写错、夹具不合法或环境问题。

**GREEN（Step 4）** — 最小实现后，同一命令：

```
python -m pytest tests/test_formula.py -k calibration -v
```

```
tests/test_formula.py::test_calibration_defaults_exact[index_code-sh000001] PASSED [  8%]
tests/test_formula.py::test_calibration_defaults_exact[breadth_up_threshold-1800] PASSED [ 10%]
tests/test_formula.py::test_calibration_override_explicit PASSED         [ 26%]
tests/test_formula.py::test_calibration_invalid_raises[breadth_up_threshold--1] PASSED [ 30%]
...
tests/test_formula.py::test_load_formula_calibration_complete PASSED     [100%]

====================== 49 passed, 56 deselected in 0.73s ======================
```

（`-W error` 同命令亦 49 passed，无警告。）

**Step 5 / 报告前全量（只跑一次）**：

```
$ python -m pytest tests/test_formula.py -q -W error
105 passed in 0.82s

$ python -m pytest -q -W error tests/
........................................................................ [ 30%]
........................................................................ [ 60%]
........................................................................ [ 91%]
.....................                                                    [100%]
237 passed in 4.56s
```

237 = 190（Task 1 Fix round 1 基线）+ 47 新增用例；`tests/test_formula.py` 58 → 105。Task 1 全部既有测试保持绿，无放宽校验。

## 3. 新增测试（Step 1，`tests/test_formula.py:252-397`）

- `test_calibration_default_keys_exact`：`DEFAULT_CALIBRATION` 恰为 7 键且键序与 brief 一致。
- `test_calibration_defaults_exact`（7 个参数化用例）：逐项精确断言 `sh000001 / 1800 / 7 / 1.5 / "median" / 15 / 5`，并加 `type(...) is type(value)` 精确类型断言（防止 `1.5` 被写成 `1`、`True` 被当成数字）。
- `test_calibration_resolve_returns_complete_defaults`（`None` / `{}`）、`test_calibration_resolve_does_not_mutate_inputs`：完整口径、副本独立、默认常量不被污染。
- `test_calibration_override_explicit`：覆盖 1800→1700 后返回 1700，其余 6 项仍完整，`DEFAULT_CALIBRATION` 逐项不变且 `cal is not DEFAULT_CALIBRATION`（brief 点名用例）。
- `test_calibration_invalid_raises`（23 个参数化用例）：负数阈值、0、非数字、bool、NaN、非法枚举，同时断言 `validate_calibration` 与 `resolve_calibration` 都报错且错误含键名。
- `test_calibration_unknown_key_raises`：三个入口（含 `validate_formula`）都拒绝未知键；`test_calibration_validate_non_mapping_raises` / `test_calibration_resolve_non_mapping_raises`。
- 加载层集成：`test_validate_formula_calibration_always_complete`、`test_validate_formula_calibration_invalid_raises`、`test_load_formula_calibration_complete`。

**为一处契约变更同步的既有断言**：`test_validate_formula_returns_frozen_formula` 原断言 `formula.calibration == {}`；Task 2 起加载后必须是完整口径，改为 `formula.calibration == DEFAULT_CALIBRATION`（`tests/test_formula.py:106-108`）。这是按 brief Step 3 收紧契约、断言更具体，**不是放宽校验**，也符合 ledger 裁定 D「同步更新遗留夹具使全量持续绿、不得为让旧夹具通过而放宽校验」。`_valid_data()` 的 7 项依赖、`entry_timing`、`signal_depends_on_close` 均未改动。

## 4. 文件变更

| 操作 | 路径 |
|---|---|
| 修改 | `bubble/formula.py`（常量 + 两个函数 + 校验辅助 + `validate_formula` 接入 + docstring/`__all__`） |
| 修改 | `tests/test_formula.py`（新增 47 个用例；同步 1 处既有断言） |
| 新增 | `docs/superpowers/plans/formula-briefs/task-2-report.md`（本报告） |

`bubble/` 下既有 7 个模块与 `tests/` 下既有 6 个测试文件均未改动（按 mtime 核对）。

**版本记录（Step 5）**：文件内版本记录写入 `bubble/formula.py` 模块 docstring「版本记录」段（Task 2 行）。因 controller 全局约束"Only `bubble/formula.py` and `tests/test_formula.py` may change"，**未改写 ledger 文件**；建议 controller 在 `docs/superpowers/plans/2026-12-20-bubble-尾盘绝技公式-ledger.md` 追加：

```
- **Task 2 complete**（2026-12-20）：`bubble/formula.py` 新增 DEFAULT_CALIBRATION（7 项逐字默认值）、
  resolve_calibration、validate_calibration；validate_formula 末尾调用 validate_calibration 并把
  resolve_calibration 结果在构造时写入 frozen Formula.calibration，加载后永远是完整口径。
  新增 47 个用例；聚焦 `-k calibration` 49 passed、全量 `pytest -q -W error tests/` 237 passed。
  报告：docs/superpowers/plans/formula-briefs/task-2-report.md。未改动 bubble/ 既有 7 模块与
  tests/ 既有 6 文件；无 commit。
```
并把「任务进度」中 `Task 2: in_progress` 改为 `complete`。

## 5. 自审（fresh eyes）

- **完整性**：brief 三个产出、7 项逐字默认值、Step 3 的 `validate_formula` 接入全部落地；`validate_calibration` 在 `validate_formula` 末尾被调用；frozen 约束以构造时传参满足。
- **纪律**：先写测试并确认 RED（原因与 brief 预期一致）再实现；聚焦命令迭代；只动允许的两个文件；无 commit；无新第三方依赖、无信号生成/数据抓取、未改成本假设、未改前复权口径。
- **不静默**：未知键类型/取值在 `resolve_calibration` 覆盖前即报错；`validate_formula` 末尾再校验一次完整口径；错误一律含键名；`Formula` 的 4 类既有检查与裁定 E 的必填声明、深拷贝行为均未削弱。
- **覆盖/隔离**：`resolve_calibration` 返回 `deepcopy` 结果并再次 `deepcopy` 覆盖值，`Formula.calibration` 与 `DEFAULT_CALIBRATION`、入参三方互不共享（已用内省脚本核对：`frozen=True`、`__all__`、7 键顺序、常量不变、`is not` 关系）。
- **本轮自审修正**：① `math.isfinite` 对超大 int 会抛 `OverflowError`，已改为 try/except 兜住并统一报 `ValueError`；② `_check_calibration_value` 补 `else` 防御分支（正常路径不可达）；③ `validate_formula` docstring 的执行顺序补上「口径补全与 `validate_calibration` 把关」。修正后重跑 `tests/test_formula.py -q -W error`（105 passed）与全量（237 passed）。
- **下游兼容性**：Task 3 的 `check_future_function` / `check_dependencies` 只需追加调用，不依赖 `calibration` 为空；Task 4 的空 `calibration` 会被补全，其测试应断言 `DEFAULT_CALIBRATION` 而非 `{}`；Task 5 的映射不涉及口径。

## 6. Concerns（供 controller 参考，均不阻塞）

1. **`DEFAULT_CALIBRATION` 是普通可变 dict**（brief 指定类型为 `dict`，故未用 `MappingProxyType`）。调用方若直接写 `DEFAULT_CALIBRATION["breadth_up_threshold"] = 1` 会绕过本层校验；已由 `resolve_calibration` 的深拷贝与末尾 `validate_calibration` 保证"经加载层"的路径安全，但建议 Task 3/4/5 把它当只读真源，或后续裁定改为不可变映射并同步 brief 类型。
2. **`amplitude_stat` 枚举自定**：brief 只固定默认 `"median"`，spec 默认决定 2 另有"最低值作为保守基准"，故允许 `"min"`；若 Task 4 的实例或规范文档想写 `"minimum"` / `"lowest"`，需同步此枚举（不会静默通过，会显式报错）。
3. **阈值未设下限保护**：brief 明确要求"覆盖 1800 为 1700 返回 1700"（即"熟练放宽值"允许显式覆盖），故 `validate_calibration` 只拒绝负数/0/非数字，不禁止显式调低；"不得为改善结果调低阈值"落实为"必须显式覆盖且不留隐式路径"，未做数值下限判定。若需更严（例如要求覆盖时附理由字段），需 controller 裁定并会影响 brief 的 1700 用例。
4. **版本记录位置**：按全局约束未改 ledger，已在 `bubble/formula.py` docstring 写文件内版本记录，并在本报告第 4 节给出可直接追加的 ledger 文本与进度状态变更建议。
5. 沿用 Task 1 遗留 minor：`tests/test_formula.py:78-83` 注入键与错误前缀同为"多余字段"，`match` 恒过；多余键消息为 repr 列表；元信息副本缺省分支无专门测试。均不在本任务范围，未改动。

---

# Fix round 1/5 报告（Task 2）

日期：2026-12-20
对应 3 条 Important findings 与 controller **裁定 F / G**；裁定 E / D 不变。
结论：**DONE**（3 条均已按裁定处理；裁定 G 的残余边界显式记录）。**无 commit**；仅修改
`bubble/formula.py`、`tests/test_formula.py`，并追加本报告到同一文件。

## 1. 改了什么

**Finding 1（常量可静默改写）→ 裁定 F**，`bubble/formula.py`：

- 新增 `from types import MappingProxyType`；新模块私有冻结快照
  `_CALIBRATION_SPEC: Mapping[str, Any] = MappingProxyType({...7 项逐字默认值...})`
  （`:107-117`），作为**唯一默认源**；`DEFAULT_CALIBRATION: dict = dict(_CALIBRATION_SPEC)`
  （`:119`）保持 brief 指定的 `dict` 类型，仅作只读视图。
- 新增 `_check_calibration_spec()`（`:236-251`）：比对公开常量与快照的**键序与取值**，
  不一致即 `ValueError`，消息含 `DEFAULT_CALIBRATION`、`_CALIBRATION_SPEC` 与
  "默认值改动必须通过 calibration 显式覆盖"。
- `resolve_calibration`（`:277-302`）：入口先做快照守卫（覆盖 `None` 提前返回分支），
  默认值一律取 `deepcopy(dict(_CALIBRATION_SPEC))`，不再读 `DEFAULT_CALIBRATION`；
  因此赋值 1700 后 `resolve_calibration(None)` / `{}` 不再返回 1700，而是显式报错。
- `validate_calibration`（`:253-273`）：开头调用 `_check_calibration_spec()`，
  未知键判定与允许键列表改按 `_CALIBRATION_SPEC` 键集；于是
  `validate_formula` 末尾的 `validate_calibration(calibration)`（`:344`）也能查出常量篡改。
- 模块 docstring 增「裁定 F」段与 Fix round 1 版本记录行。

**Finding 2（frozen Formula 内嵌可变 dict）→ 裁定 G**：`Formula.calibration` 保持
`dict`、不递归冻结，本轮**不实现**消费方复校（裁定交由 Task 3/4/5 dispatch 承接）。
本层可做的部分已落地并固化：`validate_formula` 写入的是完整、合法、与常量/快照/入参
均不共享引用的副本，末尾 `validate_calibration` 把关；docstring 增「裁定 G」段明确
边界与移交对象。新增 `test_formula_calibration_is_complete_independent_dict_ruling_g`
断言加载瞬间的完整/合法/独立与 `isinstance(..., dict)`。

**Finding 3（以常量自身为期望值）→ 独立字面量 oracle**，`tests/test_formula.py`：
`:111, :378, :400` 三处 `assert formula.calibration == DEFAULT_CALIBRATION` 改为
`== _CALIBRATION_DEFAULTS`；`:300, :311, :386` 的 `DEFAULT_CALIBRATION == before` /
单键 1800 断言改按 `_CALIBRATION_DEFAULTS`；`test_calibration_override_explicit`
去掉自指的 `before = dict(DEFAULT_CALIBRATION)`。新增内联字面量用例
`test_calibration_resolve_matches_literal_oracle`，期望值与实现常量/夹具字典零引用关系
（先 `assert expected == _CALIBRATION_DEFAULTS` 锁定 oracle 本身）。

**夹具/纪律**：`_valid_data()` 7 项依赖、`entry_timing`、`signal_depends_on_close` 未改；
既有校验与裁定 E 必填声明一条未放宽；新增 `from types import MappingProxyType` 与
`_CALIBRATION_SPEC` 导入均为标准库/白盒读取；无新第三方依赖、无信号/抓取代码、成本与
前复权口径未动。

## 2. Covering tests（新增 7 个用例，`tests/test_formula.py:407-505`）

| 测试名 | 覆盖 |
|---|---|
| `test_calibration_spec_snapshot_is_frozen` | `_CALIBRATION_SPEC` 是 `MappingProxyType`，键序/取值等于字面量 oracle，写入抛 `TypeError` |
| `test_calibration_resolve_matches_literal_oracle` | 完全独立的内联字面量核对 `resolve_calibration(None/{})`、`validate_formula(...).calibration`、公开常量 |
| `test_calibration_mutating_default_constant_is_caught[None]` / `[override1]` | **核心**：赋值 1700 后 `resolve_calibration(None)` 与 `{}` 均不静默返回 1700；`resolve_calibration` 带覆盖、`validate_calibration({})`、`validate_formula` 全部 `ValueError` 且消息含"显式覆盖"；`try/finally` 复原后回到 1800 |
| `test_calibration_mutating_default_constant_caught_on_load` | `load_formula` 路径同样拒绝对被改写常量的静默采用，复原后加载得完整默认口径 |
| `test_calibration_spec_guard_rejects_structural_tampering` | 删 `ma30_lookback` / 加 `unknown_key` 结构篡改被快照比对拦下；复原后未知键仍按快照键集报错 |
| `test_formula_calibration_is_complete_independent_dict_ruling_g` | 裁定 G 边界：`Formula.calibration` 为 `dict`，加载瞬间完整、合法、独立；事后改写不污染常量/快照 |

`_restore_default_calibration()`（`tests/test_formula.py:407-410`）用 `clear()` + `update()`
复原键序，保证篡改类用例测试间零污染。

## 3. Commands run / output

聚焦（要求命令，pristine 无 warning）：

```
$ python -m pytest -v -W error C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests/test_formula.py
tests/test_formula.py::test_calibration_spec_snapshot_is_frozen PASSED   [ 94%]
tests/test_formula.py::test_calibration_resolve_matches_literal_oracle PASSED [ 95%]
tests/test_formula.py::test_calibration_mutating_default_constant_is_caught[None] PASSED [ 96%]
tests/test_formula.py::test_calibration_mutating_default_constant_is_caught[override1] PASSED [ 97%]
tests/test_formula.py::test_calibration_mutating_default_constant_caught_on_load PASSED [ 98%]
tests/test_formula.py::test_calibration_spec_guard_rejects_structural_tampering PASSED [ 99%]
tests/test_formula.py::test_formula_calibration_is_complete_independent_dict_ruling_g PASSED [100%]

============================= 112 passed in 1.04s ==============================
```

全量（要求命令，pristine 无 warning）：

```
$ python -m pytest -q -W error C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests
........................................................................ [ 29%]
........................................................................ [ 59%]
........................................................................ [ 88%]
............................                                             [100%]
244 passed in 4.15s
```

112 = 105（本轮前）+ 7 新增；244 = 237（本轮前）+ 7 新增；132 个既有模块用例保持绿。

## 4. 本轮文件变更 / 版本记录

| 操作 | 路径 |
|---|---|
| 修改 | `bubble/formula.py`（裁定 F 冻结快照 + 快照守卫 + 默认值改从快照取 + docstring/版本记录） |
| 修改 | `tests/test_formula.py`（3 处 oracle 断言修正 + 7 个覆盖用例 + 复原助手） |
| 追加 | `docs/superpowers/plans/formula-briefs/task-2-report.md`（本 Fix round 报告） |

文件内版本记录已追加到 `bubble/formula.py` docstring「版本记录」段：
`- Task 2 / Fix round 1（2026-12-20）：裁定 F 冻结快照唯一默认源 + 常量篡改守卫；裁定 G 保持 Formula.calibration 为 dict，下游复校移交 Task 3/4/5。`
按全局约束仍未改 ledger；第 4 节的 ledger 文本建议追加一行 Fix round 1 说明。

## 5. 自审与遗留

- 三条 Important 逐条对应：#1 由 `_CALIBRATION_SPEC` + `_check_calibration_spec` 硬性堵住（有专门测试复现 review 的"赋值 1700 后 `resolve_calibration(None)` / `{}` 返回 1700"场景）；#2 按裁定 G 不改类型、显式文档化并移交下游；#3 全部期望值改用独立字面量 oracle。
- 既有行为未回归：`resolve_calibration({"breadth_up_threshold": 1700})` 仍返回 1700（显式覆盖合法）、`DEFAULT_CALIBRATION` 不变；未知键、负数阈值、非数字、NaN、非法枚举、非 Mapping 仍报错并点名；`Formula` frozen、裁定 E 必填声明、深拷贝、UTF-8-sig 加载均未削弱。
- 设计取舍：`_check_calibration_spec` 在 `resolve_calibration`/`validate_calibration` 中最多比对 3 次（每次仅 7 键），换取"任何入口都不静默"的确定性；错误同时打印当前值与规范值，便于定位是谁改了常量。
- **残余（裁定 G 明确移交）**：`Formula.calibration` 构造后仍可被就地改写为合法但更低的值（如 1700），本层 `validate_calibration` 无法区分"显式覆盖"与"事后篡改"，需 Task 3/4/5 dispatch 在使用前复校（例如记录显式覆盖键集）。本轮按裁定不实现消费方复校，已在模块 docstring 与本报告中明示。
