# Task 1 报告：公式结构化 schema 与加载器

日期：2026-12-20
Brief：`docs/superpowers/plans/formula-briefs/task-1-brief.md`
结论：**DONE**（无阻塞；遗留提示见「Concerns」）

## 1. 实现了什么

新增 `bubble/formula.py`（不改动 `bubble/` 下现有 7 个模块），提供 brief 的 4 个接口：

| 接口 | 实现 |
|---|---|
| `FORMULA_FIELDS: tuple[str, ...]` | 严格 5 项、顺序固定：`("开仓前提","买入条件","止损条件","平仓条件","止盈条件")` |
| `Formula` | `@dataclass(frozen=True)`；五字段为 `Any` 且属性名与 `FORMULA_FIELDS` 同名同序；另含 `entry_timing: str`（必填）、`calibration: dict`、`data_dependencies: list[str]`、`signal_depends_on_close: bool`（后三者用 `field(default_factory=...)` / `False` 默认值） |
| `validate_formula(data: Mapping[str, Any]) -> Formula` | 依次做 ①非映射检查 ②必填检查（五字段 + `entry_timing`）③多余顶层键检查 ④类型检查；错误消息一律点名字段；返回 `Formula` |
| `load_formula(path) -> Formula` | `Path(path).read_text(encoding="utf-8-sig")` → `json.loads` → 委托 `validate_formula`；非法 JSON 包成 `ValueError`（附路径），文件不存在原样抛 `FileNotFoundError`，不静默回退 |

关键设计（遵循 controller 裁定 A）：`entry_timing` 是**必填元信息**，值取 `尾盘` / `次日开盘`（枚举直接复用 `bubble.stage.TIMINGS`，不复制字面量），由 JSON 顶层键提供；`FORMULA_FIELDS` 仍严格为五个中文名。允许顶层键 = 五字段 + 四个元信息键，其余一律拒绝，避免新字段悄悄绕过校验。

类型检查口径：五字段只接受 JSON 结构化值 `str / dict(Mapping) / list`（与 `stage.py` 条件字段口径一致），拒绝 `None`、数字、bool、set；`calibration` 必须是 Mapping，`data_dependencies` 必须是 `list[str]`，`signal_depends_on_close` 必须是严格 bool（排除 0/1），`entry_timing` 必须在两值枚举内。元信息取副本存入 `Formula`，不与调用方共享可变容器。

无信号生成代码、无数据抓取、无新依赖（仅标准库 `json / collections.abc / dataclasses / pathlib / typing` 与同包 `stage.TIMINGS`）。

## 2. 测试与结果

新增 `tests/test_formula.py`，共 **55** 个用例（参数化展开后）：

- brief 指定的 4 类：`test_formula_fields_exact`、`test_formula_missing_field_raises`（5 字段逐一）、`test_formula_extra_field_raises`、`test_formula_non_mapping_raises`（5 种非映射输入）。
- 补充覆盖：`validate_formula` 返回 frozen `Formula` 且逐项搬运、五字段非法类型（5×5）、`entry_timing` 必填与枚举（4）、元信息非法类型（6）、`load_formula` 的 BOM UTF-8 / `Path` 与 `str` 路径（2）、委托校验、非法 JSON、非对象根节点、文件不存在。

夹具 `_valid_data()` 按 spec 第 113–121 行预先写全 7 项依赖（顺序为 `EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES`），并显式写 `entry_timing="次日开盘"`、`signal_depends_on_close=True`：这样 Task 3 加入依赖/未来函数校验后无需放宽旧夹具即可继续绿（配合 ledger 裁定 D）。

结果：
- 聚焦 `python -m pytest tests/test_formula.py -v` → **55 passed in 0.92s**
- 全量 `python -m pytest -q -W error tests/` → **187 passed in 4.43s**（132 原有 + 55 新增），无警告
- 基线（改动前）`python -m pytest -q tests/` → 132 passed，确认原有 7 模块 132 用例保持绿

## 3. TDD 证据

**RED（Step 2）** — 命令：

```
python -m pytest tests/test_formula.py -v
```

失败输出（关键行）：

```
collecting ... collected 0 items / 1 error
___________________ ERROR collecting tests/test_formula.py ____________________
tests\test_formula.py:19: in <module>
    from bubble.formula import FORMULA_FIELDS, Formula, load_formula, validate_formula
E   ModuleNotFoundError: No module named 'bubble.formula'
ERROR tests/test_formula.py
!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
============================== 1 error in 0.25s ===============================
```

为何是预期失败：brief Step 2 明确 Expected: FAIL（模块不存在）。测试在收集期 import `bubble.formula`，此时只写了测试、尚未创建实现文件，因此恰好是该原因导致的 collection error，不是断言写错或环境问题。

**GREEN（Step 4）** — 命令：

```
python -m pytest tests/test_formula.py -v
```

通过输出（关键行）：

```
tests/test_formula.py::test_formula_fields_exact PASSED                  [  1%]
tests/test_formula.py::test_formula_missing_field_raises[\u5f00\u4ed3\u524d\u63d0] PASSED [  3%]
...
tests/test_formula.py::test_formula_extra_field_raises PASSED            [ 12%]
tests/test_formula.py::test_formula_non_mapping_raises[None] PASSED      [ 14%]
...
tests/test_formula.py::test_load_formula_reads_utf8_sig_json[True] PASSED [ 92%]
tests/test_formula.py::test_load_formula_delegates_validation PASSED     [ 94%]
...
tests/test_formula.py::test_load_formula_missing_file_raises PASSED      [100%]
============================= 55 passed in 0.92s ==============================
```

一次性实现后即全绿，未发生「为通过测试而放宽校验」的改动。实现前后另用内省脚本核对：`FORMULA_FIELDS` 字面量、dataclass 字段顺序/注解、`frozen=True` 均符合接口约定。

## 4. 文件变更

| 操作 | 路径 |
|---|---|
| 新增 | `bubble/formula.py` |
| 新增 | `tests/test_formula.py` |
| 修改（Step 5 版本记录） | `docs/superpowers/plans/2026-12-20-bubble-尾盘绝技公式-ledger.md`（`Task 1: complete` + 版本记录段） |
| 新增 | `docs/superpowers/plans/formula-briefs/task-1-report.md`（本报告） |

工作区非 git，**无 commit**；版本记录写入上述 ledger。`bubble/` 下 7 个既有模块与 `tests/` 下 6 个既有测试文件均未改动（仅新增两个文件）。

## 5. 自审（fresh eyes）

- **完整性**：brief 四个接口、四类校验、UTF-8-sig 加载、裁定 A 的 `entry_timing` 全部落地；`FORMULA_FIELDS` 未被元信息污染。
- **质量**：错误消息点名字段；无隐式转换/静默忽略；frozen dataclass + 元信息副本避免下游就地改写；模块 docstring 说明与后续任务（Task 2/3 补口径与契约）的衔接点；`TIMINGS` 复用单一真源。
- **纪律**：TDD 先写测试并确认 RED 再实现；只跑必要的聚焦测试迭代；只动允许的文件；未引入依赖、未写信号/抓取代码；`-W error` 全量无警告。
- **测试**：4 个 brief 用例齐备且额外覆盖 happy path、frozen、类型、枚举、加载失败路径；验证 `load_formula` 确实委托校验（防止绕过）。
- **审查中修正**：测试参数化列表里一处无意义的临时表达式在 RED 前清理；未发现实现侧需要返工的问题。

## 6. Concerns（供 controller 参考，均不阻塞）

1. `signal_depends_on_close` 默认 `False`（与 `stage.StageConfig.from_dict` 的兼容默认口径一致）；若后续要求「必须显式声明、不得缺省」，Task 3 可收紧。当前夹具已显式写 `True`，不会绕过防未来函数把关。
2. 五字段类型限定为 `str / Mapping / list`。若 Task 4 的 JSON 实例把某个字段直接写成数值型阈值，需扩展 `_FORMULA_VALUE_TYPES`；按 spec 五段规则（文本/结构化表达）判断无此需求。
3. `Formula` 允许直接构造（校验集中在 `validate_formula`）。Task 3 若直接构造 `Formula` 调契约函数，需自行保证元信息合法。
4. `formula.py` 从同包 `.stage` 导入 `TIMINGS`（只读依赖，未修改 `stage.py`）；若要求 formula 层对引擎零依赖，可换成本地常量，但会与 Task 5 的 `stage.TIMINGS` 口径重复。
5. 夹具写全 7 项依赖名以配合裁定 D；若 Task 3 的常量名称或顺序与 spec 表格有出入，夹具需同步（不得放宽校验）。

---

# Fix round 1/5 报告（Task 1）

## 1. 改了什么

对应两条 Important finding 与 controller **裁定 E**：

**Finding 1（按引用存入）** — `bubble/formula.py`：
- 新增 `from copy import deepcopy`；`validate_formula` 返回时对五个公式字段逐一 `deepcopy`，`calibration` 也改为 `deepcopy(...)`（覆盖嵌套 dict），`data_dependencies` 保留 `list(...)` 副本。于是调用方事后改写入参（含 `买入条件` 这个 dict 的嵌套新增、`止损条件` list 追加）都不会影响已返回的 `Formula`。
- 模块 docstring 与 `validate_formula` 内注释同步说明「深拷贝、不与调用方共享可变容器」；`frozen=True` 的语义不再被误读为递归冻结（本次按 finding 建议采用深拷贝方案，未做递归冻结）。

**Finding 2 / 裁定 E（省略即被判安全）** — `bubble/formula.py`：
- `signal_depends_on_close` 加入 `_REQUIRED_KEYS`（现为五字段 + `entry_timing` + `signal_depends_on_close`），省略时报 `ValueError: 缺少必填字段：['signal_depends_on_close']`，消息点名该键。
- 去掉 `data.get("signal_depends_on_close", False)` 的默认兜底，改为 `data["signal_depends_on_close"]` 后 `_check_signal_flag` 严格 bool 校验；**不默认 True，也不放宽校验**。
- `Formula` 的 `signal_depends_on_close: bool` 去掉 `= False` 默认值，改为必填字段（列在 `entry_timing` 之后、两个带默认值的元信息之前），消除 dataclass 层的静默 False。
- 模块 docstring、接口说明与 `validate_formula` 的 `Raises` 段同步更新；ledger 版本记录追加裁定 E 落地说明。

**裁定 D 同步**：`tests/test_formula.py::_valid_data()` 原本已显式写 `signal_depends_on_close: True`，无需放宽夹具即可保持绿；全量测试无回归。

## 2. Covering tests（新增 3 个）

| 测试名 | 覆盖 |
|---|---|
| `test_validate_formula_copies_structured_values` | 校验后改写入参 `买入条件` dict（含嵌套新增）、`止损条件` list、`calibration`、`data_dependencies`，断言 `Formula` 五字段与元信息均不变；并断言 dict/list 字段与入参 `is not` 同一对象 |
| `test_formula_signal_depends_on_close_required` | 省略 `signal_depends_on_close` → `ValueError` 且 `match="signal_depends_on_close"` |
| `test_load_formula_signal_depends_on_close_required` | 加载路径同样不能绕过显式声明要求 |

原有 55 个用例全部保留、无放宽；聚焦用例数 55 → 58。

## 3. Commands run / output

覆盖测试（pristine，无 warning）：

```
$ python -m pytest -v -W error C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests/test_formula.py
collecting ... collected 58 items
tests/test_formula.py::test_validate_formula_copies_structured_values PASSED [ 24%]
tests/test_formula.py::test_formula_signal_depends_on_close_required PASSED  [ 70%]
tests/test_formula.py::test_load_formula_signal_depends_on_close_required PASSED [ 94%]
...
============================= 58 passed in 0.91s ==============================
```

全量（pristine，无 warning）：

```
$ python -m pytest -q -W error C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests
........................................................................ [ 37%]
........................................................................ [ 75%]
..............................................                           [100%]
190 passed in 4.27s
```

（190 = 132 既有 + 58 本模块；fix 前为 187。）

## 4. 本轮文件变更

| 操作 | 路径 |
|---|---|
| 修改 | `bubble/formula.py`（深拷贝 + 裁定 E 必填） |
| 修改 | `tests/test_formula.py`（新增 3 个覆盖用例） |
| 修改 | `docs/superpowers/plans/2026-12-20-bubble-尾盘绝技公式-ledger.md`（追加裁定 E 版本记录） |
| 追加 | `docs/superpowers/plans/formula-briefs/task-1-report.md`（本 fix 报告） |

## 5. 自审与遗留

- 两条 Important 均按裁定修完，未引入新依赖（`copy.deepcopy` 为标准库），未改 `bubble/` 既有 7 模块与 `tests/` 既有 6 文件，未写信号生成/数据抓取代码，无 commit。
- 上一轮 Concerns 第 1 条（默认 False 可能被绕过）已由裁定 E 消除；其余 4 条维持不变。
- 新提示（非阻塞）：`Formula` 仍可直接构造且内部 dict/list 可被下游就地改写；本次按 finding 采用「深拷贝入参」而非「递归冻结」，Task 2/3 若需要返回结构也只读，应另行裁定。Task 3 直接构造 `Formula` 时现在必须显式传 `signal_depends_on_close`（必填），否则 `TypeError`。
