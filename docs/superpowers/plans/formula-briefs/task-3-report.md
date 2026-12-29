# Task 3 报告：未来函数契约与数据依赖声明校验

日期：2026-12-20
Brief：`docs/superpowers/plans/formula-briefs/task-3-brief.md`
结论：**DONE**（无阻塞；遗留提示见「Concerns」）
工作区非 git，**无 commit**；仅修改 `bubble/formula.py`、`tests/test_formula.py` 并新增本报告。
遵循裁定 A / D / E / I / J；未改动 `bubble/` 现有 7 个模块与 `tests/` 其余文件。

## 1. 实现了什么（Step 3）

`bubble/formula.py` 新增 brief Interfaces 要求的四个产出，`__all__` 同步导出
（`bubble/formula.py:98-110`）：

| 接口 | 实现 |
|---|---|
| `EXISTING_DEPENDENCIES: tuple[str, ...]` | spec 第 113–121 行「当前已有」四项，逐字、顺序按裁定 C 的拼接顺序（`bubble/formula.py:159-162`）：`大盘指数日线收盘价、MA5` / `个股日线 OHLC、MA5/10/20/30` / `个股成交量（剔除放量日）` / `交易日历、涨跌停阈值、ST 标识` |
| `EXTERNAL_DEPENDENCIES: tuple[str, ...]` | 外部三项（`bubble/formula.py:165-169`）：`全市场每日上涨家数` / `全市场自然跌停家数（排除 ST）` / `个股分时数据（14:50 信号、盘中买入、精确止盈）` |
| `check_future_function(formula, entry_timing) -> None` | `bubble/formula.py:356-383` |
| `check_dependencies(formula) -> None` | `bubble/formula.py:385-425` |

**防未来函数契约**（`check_future_function`）：先 `validate_calibration(formula.calibration)`
复校（裁定 J/G），再 `_check_entry_timing(entry_timing)`（枚举逐字取自
`stage.TIMINGS`，即 `尾盘` / `次日开盘`）与 `_check_signal_flag(...)` 复校声明标志；
当 `尾盘` 且 `signal_depends_on_close=True` 时抛 `ValueError`，消息含 `次日开盘`，
并说明"尾盘成交要求信号在收盘前可确定、依赖当日收盘价会引入未来函数、必须回退到
次日开盘成交，或改用 14:50 分时信号并显式声明 `signal_depends_on_close=False`"。
`signal_depends_on_close` 仍是必填（裁定 E），非 bool 直接构造 `Formula` 也不能被
当作"不依赖收盘价"绕过。

**外部依赖声明契约**（`check_dependencies`）：先 `validate_calibration(formula.calibration)`
复校，再读取复校后的口径（`_EXTERNAL_DEPENDENCY_CALIBRATION_KEYS`，
`bubble/formula.py:175-181`，把三类外部数据对应到 `breadth_up_threshold` /
`limit_down_threshold` / `amplitude_stat`，仅用于错误提示定位口径来源）；
`data_dependencies` 类型非法（非 `list[str]`）或缺少 `EXTERNAL_DEPENDENCIES`
任一项时抛 `ValueError`，消息逐项点名缺少的依赖、给出完整外部三项清单，
并列出 `EXISTING_DEPENDENCIES` 以区分"当前已有"与"外部依赖"。
含糊改写（如 `市场宽度等数据`）不等于逐字声明，仍会被拒绝——落实
"外部依赖不许藏在文字里不列清楚"。该映射不参与必填判定，判定始终覆盖全三项，
避免"口径缺键即可绕过"的漏洞。

**加载即把关**（`bubble/formula.py:480-486`）：`validate_formula` 构造 frozen
`Formula` 后依次调用 `check_future_function(formula, formula.entry_timing)`
（裁定 A：用 `formula.entry_timing` 驱动）与 `check_dependencies(formula)`，
再返回；`load_formula` 委托 `validate_formula`，两条加载路径都不得绕过。
既有映射/必填/多余键/类型/口径补全检查一处未放宽（裁定 D）；模块 docstring
新增「未来函数契约与数据依赖（Task 3）」段与版本记录。

约束核对：timing 枚举逐字 `尾盘` / `次日开盘`；依赖清单明确区分已有 4 项 /
外部 3 项；无数据抓取（上涨家数/跌停家数/分时振幅）、无信号生成、无第三方新依赖
（仅复用标准库与 `.stage.TIMINGS`）；未引入递归冻结，`Formula.calibration`
仍为 `dict`（裁定 G）。

## 2. TDD 证据

**RED（Step 2）** — 先写完失败测试、实现文件尚未改动，命令：

```
python -m pytest tests/test_formula.py -k "future or dependenc" -v
```

实际失败输出（收集期即中断）：

```
=================================== ERRORS ====================================
___________________ ERROR collecting tests/test_formula.py ____________________
ImportError while importing test module 'C:\Users\July Workshop\Desktop\Target\Bubble V0.1\tests\test_formula.py'.
Traceback:
tests\test_formula.py:23: in <module>
    from bubble.formula import (
E   ImportError: cannot import name 'EXISTING_DEPENDENCIES' from 'bubble.formula' (C:\Users\July Workshop\Desktop\Target\Bubble V0.1\bubble/formula.py)
=========================== short test summary info ============================
ERROR tests/test_formula.py
!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
============================== 1 error in 0.29s ===============================
```

为何是预期失败：brief Step 2 明确 `Expected: FAIL`。测试在 import 期就取
`EXISTING_DEPENDENCIES` / `EXTERNAL_DEPENDENCIES` / `check_future_function` /
`check_dependencies`，而实现只有 Task 1/2 的结构与口径部分，四个产出均不存在；
因此是"契约未实现"导致的 collection error，不是断言写错、夹具不合法或环境问题。

**GREEN（Step 4）** — 最小实现后，同一命令（最终复跑带 `-W error`）：

```
python -m pytest tests/test_formula.py -k "future or dependenc" -v -W error
```

```
collecting ... collected 127 items / 111 deselected / 16 selected

tests/test_formula.py::test_formula_invalid_metadata_type_raises[data_dependencies-x] PASSED [  6%]
tests/test_formula.py::test_formula_invalid_metadata_type_raises[data_dependencies-bad3] PASSED [ 12%]
tests/test_formula.py::test_existing_dependencies_exact PASSED           [ 18%]
tests/test_formula.py::test_external_dependencies_exact PASSED           [ 25%]
tests/test_formula.py::test_future_function_tail_close_depends_on_close_gated PASSED [ 31%]
tests/test_formula.py::test_future_function_direct_call_rejects_tail_close PASSED [ 37%]
tests/test_formula.py::test_future_function_tail_without_close_dependency_ok PASSED [ 43%]
tests/test_formula.py::test_missing_external_dependency_raises[\u5168\u5e02\u573a\u6bcf\u65e5\u4e0a\u6da8\u5bb6\u6570] PASSED [ 50%]
tests/test_formula.py::test_missing_external_dependency_raises[\u5168\u5e02\u573a\u81ea\u7136\u8dcc\u505c\u5bb6\u6570\uff08\u6392\u9664 ST\uff09] PASSED [ 56%]
tests/test_formula.py::test_missing_external_dependency_raises[\u4e2a\u80a1\u5206\u65f6\u6570\uff0814:50 \u4fe1\u53f7\u3001\u76d8\u4e2d\u4e70\u5165\u3001\u7cbe\u786e\u6b62\u76c8\uff09] PASSED [ 62%]
tests/test_formula.py::test_dependencies_hidden_in_prose_raises PASSED   [ 68%]
tests/test_formula.py::test_load_formula_missing_external_dependency_raises PASSED [ 75%]
tests/test_formula.py::test_next_open_with_dependency_ok PASSED          [ 81%]
tests/test_formula.py::test_contract_checks_revalidate_calibration_ruling_j[check_future_function] PASSED [ 87%]
tests/test_formula.py::test_contract_checks_revalidate_calibration_ruling_j[check_dependencies] PASSED [ 93%]
tests/test_formula.py::test_future_function_rejects_non_bool_dependency_flag PASSED [100%]

===================== 16 passed, 111 deselected in 0.75s ======================
```

**报告前全量（只跑一次）**：

```
$ python -m pytest -q -W error tests/
........................................................................ [ 27%]
........................................................................ [ 55%]
........................................................................ [ 83%]
...........................................                              [100%]
259 passed in 4.58s
```

单文件聚焦（复跑确认 docstring 修订后仍绿）：
`python -m pytest tests/test_formula.py -q -W error` → `127 passed in 0.94s`。

127 = 112（Task 2 结束）+ 15 新增；259 = 244（Task 2 结束）+ 15 新增；
132 个既有模块用例保持绿，无警告。

## 3. 本轮新增测试（`tests/test_formula.py:515-666`）

| 测试名 | 覆盖 |
|---|---|
| `test_existing_dependencies_exact` / `test_external_dependencies_exact` | 独立字面量 oracle 逐字、顺序、tuple 类型；并核对夹具 `_DEPENDENCIES` 恰为两组拼接 |
| `test_tail_close_depends_on_close_raises` | brief 点名用例：`尾盘` + `True` 经 `validate_formula` / `load_formula` 均报错且消息含 `次日开盘` |
| `test_future_function_tail_close_depends_on_close_gated` | 同上契约，名字命中 brief 聚焦命令（见 Concerns 第 1 条） |
| `test_future_function_direct_call_rejects_tail_close` | 直接调用两函数：合法时返回 `None`、`尾盘` 拒绝、`盘中` 被枚举挡下 |
| `test_future_function_tail_without_close_dependency_ok` | 14:50 分时信号 + 显式 `False` 时允许尾盘成交 |
| `test_missing_external_dependency_raises`（×3） | 逐项移除外部依赖：`validate_formula` 与直接构造 `Formula` 调 `check_dependencies` 都报错并点名该项（`re.escape` 安全匹配中文全角括号） |
| `test_dependencies_hidden_in_prose_raises` | 用 `"市场宽度等数据"` 含糊文字冒充声明被拒 |
| `test_load_formula_missing_external_dependency_raises` | 加载路径同样把关 |
| `test_next_open_with_dependency_ok` | brief 点名用例：`次日开盘` + `True` + 全 7 项依赖合法，两函数返回 `None` |
| `test_contract_checks_revalidate_calibration_ruling_j`（×2） | 裁定 J：事后把 `formula.calibration["breadth_up_threshold"]` 改为 `-1`，两个 `check_*` 均先复校并报该键，不污染常量/快照 |
| `test_future_function_rejects_non_bool_dependency_flag` | 直接构造 `Formula(signal_depends_on_close=None)` 不得被当成"不依赖收盘价" |

裁定 I 核对：Task 1/2 遗留最小夹具 `_valid_data()`（`tests/test_formula.py:53-66`）
已是 `"entry_timing": "次日开盘"` + `"signal_depends_on_close": True`
且 `data_dependencies` 列全 7 项，本身合法，**无需也不曾为让旧夹具通过而放宽/绕过
新校验**（裁定 D/I）。唯一新增的夹具内容是 15 个新用例里的局部改写，均为
"改一项以验证被拒"，没有放宽既有断言。

## 4. 文件变更 / 版本记录（Step 5）

| 操作 | 路径 |
|---|---|
| 修改 | `bubble/formula.py`（4 个产出 + `validate_formula` 接线 + `__all__` + docstring/版本记录） |
| 修改 | `tests/test_formula.py`（imports 扩 4 个符号 + `re` + 15 个新用例；既有 112 用例断言未改） |
| 新增 | `docs/superpowers/plans/formula-briefs/task-3-report.md`（本文件） |

文件内版本记录已追加到 `bubble/formula.py` docstring「版本记录」段：
`- Task 3（2026-12-20）：EXISTING_DEPENDENCIES / EXTERNAL_DEPENDENCIES 两组常量、
check_future_function / check_dependencies，并在 validate_formula 构造后依次调用，
加载即把关；落实裁定 A/I/J。`
按全局约束未改 ledger；建议控制器把 Task 3 标为 complete 并追加一行
`Task 3 complete（2026-12-20）：… 全量 pytest -q -W error tests/ 259 passed …`。

## 5. 自审

- brief 五个点名测试全部实现并通过；Interfaces 四个产出签名/类型一致，
  `check_*` 均返回 `None`（合法时）或抛 `ValueError`（违规时）。
- 裁定 A：`validate_formula` 用 `formula.entry_timing` 调 `check_future_function`；
  `Formula.entry_timing` 无默认值、仍由 `_check_entry_timing` 对 `TIMINGS` 把关。
- 裁定 J：两个 `check_*` 首行均 `validate_calibration(formula.calibration)`，
  之后才读口径/其它元信息；`Formula.calibration` 未冻结，无递归冻结，复校可复现
  （专项测试就地改成 `-1` 后两函数都报错）。
- 裁定 D/E：五类既有检查、必填 `signal_depends_on_close`、深拷贝、UTF-8-sig 加载、
  裁定 F 的冻结快照守卫丝毫未削弱；`test_calibration_mutating_default_constant_*`
  在新增接线后仍绿（错误仍在 `resolve_calibration` 处带"显式覆盖"字样）。
- 安全性：`check_future_function` 会拒非 bool 声明与非法枚举；
  `check_dependencies` 的必填判定覆盖 `EXTERNAL_DEPENDENCIES` 全三项、不依赖
  calibration 是否恰好有对应键，因此"删口径键以少声明一项外部依赖"不成立；
  错误信息同时打印应有清单与已有清单，便于 Task 4 写 JSON 时定位。
- 复杂度：每次加载多 2 次 `validate_calibration`（各 7 键比对），换来"载入后
  就地改写口径"在契约消费点被抓出；无 IO、无网络、无新依赖。
- 只改动允许的两个文件（另加本报告）；`bubble/stage.py` 等 7 个模块与 6 个
  既有测试文件的时间戳与内容未动。

## 6. Concerns（遗留 / 已知边界）

1. brief 的 `test_tail_close_depends_on_close_raises` 名称不含 `future` 或
   `dependenc`（是 `depends`），不会被 Step 2/4 的 `-k "future or dependenc"` 选中；
   为保留 brief 点名用例又有聚焦绿证据，另加了同名同契约的
   `test_future_function_tail_close_depends_on_close_gated`。两个用例都跑过
   （单文件 127 passed 覆盖全部），未放宽任何校验。
2. ~~`check_dependencies` 只强制**外部三项**逐字声明…完整清单仍由实例层验收承接。~~
   **已在 Fix round 1 按裁定 K 修复并作废本条**（见第 7 节）：改为 7 项精确白名单，
   加载层自身即为兜底，不再依赖 Task 4 用例承接。
3. `check_future_function` 按签名接受显式 `entry_timing` 参数，不强制其等于
   `formula.entry_timing`；`validate_formula` 按裁定 A 传 `formula.entry_timing`，
   故加载路径无不一致窗口。直接调用者可用该函数评估"若改用另一成交时点"的合法性。
4. `_EXTERNAL_DEPENDENCY_CALIBRATION_KEYS` 中 `个股分时数据…` 对应
   `amplitude_stat` 是"止盈振幅口径/精确止盈"的近似代表键，只用于错误提示定位，
   不参与必填判定；若 Task 4/5 需要更精确的键映射，可在不改契约行为的前提下调整。

---

# Fix round 1/5（裁定 K）：7 项精确白名单

日期：2026-12-20
Review finding（Important）：`check_dependencies` 只强制外部三项，不强制
`EXISTING_DEPENDENCIES` 四项、也不拒绝额外名称；"加载即把关"入口缺代码兜底，
spec 验收标准 3 与全局约束"明确区分当前已有/外部依赖"仅由 Task 4 用例承接。
**裁定 K（binds）**：改为 `EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES`
精确白名单（7 项，无缺失、无多余名称），补测试；缺失外部依赖时错误消息仍须
点名缺失的外部依赖名；夹具按裁定 D/I 合法化，不放宽任何既有校验。
结论：**FIXED**（无遗留 Important；本报告第 6 节 Concerns 第 2 条已划掉作废）。

## 7.1 Changes

| 文件 | 改动 |
|---|---|
| `bubble/formula.py` | `check_dependencies`（`bubble/formula.py:389-451`）：在裁定 J 的 `validate_calibration` 复校与类型检查之后，以 `whitelist = EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES`（7 项）为精确白名单，分别算 `missing_external` / `missing_existing` / `unknown` / `duplicates`；任一非空即拼装分项错误并抛 `ValueError`，末尾附 `应有清单`。合规时仍返回 `None`。 |
| `bubble/formula.py` | 错误消息保留 `缺少外部数据依赖声明：…` 并逐项附口径键（`calibration.breadth_up_threshold` 等），新增 `缺少当前已有数据依赖声明：…`、`未列入白名单的数据依赖名（未知名称）：…`、`data_dependencies 存在重复声明：…`；前缀写明"必须逐字且恰好声明…共 7 项（无缺失、无多余名称、无重复）"。 |
| `bubble/formula.py` | 模块 docstring「未来函数契约与数据依赖」段、`check_dependencies` docstring、`validate_formula` Raises 段同步口径；「版本记录」追加 `- Task 3 / Fix round 1（2026-12-20）：裁定 K …`。 |
| `tests/test_formula.py` | 新增辅助 `_deps_formula(names)`（`tests/test_formula.py:668-677`，直接构造 `Formula` 测 `check_dependencies` 本身）与 13 个覆盖用例（`tests/test_formula.py:680-733`）；既有 127 个用例一行未改。 |
| 本报告 | 追加本 Fix round 段；第 6 节 Concerns 第 2 条标注作废。 |

未改动 `bubble/` 现有 7 个模块、`tests/` 其余 6 个文件；无 commit、无新依赖、
无数据抓取/信号生成；`__all__` 与四个产出接口签名不变。

关键设计：`implied` 口径键映射**仅用于错误提示定位**，必填判定始终覆盖白名单
全 7 项，故"删口径键以少声明外部依赖"仍不成立；顺序不强制（Task 4 实例按
裁定 C 的拼接顺序写，白名单按名称集合精确比对）；重复项也视为"无多余名称"的
违反而拒绝。合规判定不读 `formula.entry_timing`，`check_future_function` 契约不变。

## 7.2 Covering tests（新增 13 个）

| 测试名 | 覆盖 |
|---|---|
| `test_dependencies_exact_whitelist_ok` | 完整 7 项（正序、逆序、`validate_formula` 产物）均通过，且 `EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES` 恰为 7 项字面量 oracle |
| `test_dependencies_missing_existing_raises`（×4） | 逐项移除四项已有依赖，`validate_formula` 与直接构造 `Formula` 均报错并点名该项 |
| `test_dependencies_unknown_name_raises`（×3） | 混入 `市场宽度等数据` / `全市场上涨家数`（少"每日"的近似名）/ `unknown`，均报"白名单"并点名该名称 |
| `test_dependencies_duplicate_name_raises` | 7 项 + 重复项被拒，消息含"重复声明" |
| `test_dependencies_missing_external_names_it`（×3） | 裁定 K 收紧后，缺外部项时消息仍以 `缺少外部数据依赖声明` 点名该外部项（并断言 `missing in str(exc.value)`） |
| `test_dependencies_only_external_plus_unknown_raises` | 精确复现 review 场景：3 外部依赖 + 随意名称不再返回 `None`，而是点名拒绝 |

brief 原始 `test_missing_external_dependency_raises`、`test_dependencies_hidden_in_prose_raises`、
`test_load_formula_missing_external_dependency_raises` 与 `test_next_open_with_dependency_ok`
**未改断言且全部仍绿**，即裁定 K 未改变 brief 语义、未放宽任何既有校验（裁定 D/I）。
夹具 `_valid_data()` 已是 `次日开盘` + `True` + 全 7 项依赖，无需合法化改动。

## 7.3 Commands / output（要求命令，pristine 无 warning）

单文件（全量 verbose）：

```
$ python -m pytest -v -W error C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests/test_formula.py
tests/test_formula.py::test_dependencies_exact_whitelist_ok PASSED       [ 91%]
tests/test_formula.py::test_dependencies_missing_existing_raises[\u5927\u76d8\u6307\u6570\u65e5\u7ebf\u6536\u76d8\u4ef7\u3001MA5] PASSED [ 92%]
tests/test_formula.py::test_dependencies_missing_existing_raises[\u4e2a\u80a1\u65e5\u7ebf OHLC\u3001MA5/10/20/30] PASSED [ 92%]
tests/test_formula.py::test_dependencies_missing_existing_raises[\u4e2a\u80a1\u6210\u4ea4\u91cf\uff08\u5254\u9664\u653e\u91cf\u65e5\uff09] PASSED [ 93%]
tests/test_formula.py::test_dependencies_missing_existing_raises[\u4ea4\u6613\u65e5\u5386\u3001\u6da8\u8dcc\u505c\u9608\u503c\u3001ST \u6807\u8bc6] PASSED [ 94%]
tests/test_formula.py::test_dependencies_unknown_name_raises[\u5e02\u573a\u5bbd\u5ea6\u7b49\u6570\u636e] PASSED [ 95%]
tests/test_formula.py::test_dependencies_unknown_name_raises[\u5168\u5e02\u573a\u4e0a\u6da8\u5bb6\u6570] PASSED [ 95%]
tests/test_formula.py::test_dependencies_unknown_name_raises[unknown] PASSED [ 96%]
tests/test_formula.py::test_dependencies_duplicate_name_raises PASSED    [ 97%]
tests/test_formula.py::test_dependencies_missing_external_names_it[\u5168\u5e02\u573a\u6bcf\u65e5\u4e0a\u6da8\u5bb6\u6570] PASSED [ 97%]
tests/test_formula.py::test_dependencies_missing_external_names_it[\u5168\u5e02\u573a\u81ea\u7136\u8dcc\u505c\u5bb6\u6570\uff08\u6392\u9664 ST\uff09] PASSED [ 98%]
tests/test_formula.py::test_dependencies_missing_external_names_it[\u4e2a\u80a1\u5206\u65f6\u6570\uff0814:50 \u4fe1\u53f7\u3001\u76d8\u4e2d\u4e70\u5165\u3001\u7cbe\u786e\u6b62\u76c8\uff09] PASSED [ 98%]
tests/test_formula.py::test_dependencies_only_external_plus_unknown_raises PASSED [100%]

============================= 140 passed in 1.06s ==============================
```

全量：

```
$ python -m pytest -q -W error C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests
........................................................................ [ 26%]
........................................................................ [ 52%]
........................................................................ [ 79%]
............................................                              [100%]
272 passed in 4.17s
```

计数核对：140 = 127（Fix 前）+ 13 新增；272 = 259（Fix 前）+ 13 新增；
132 个既有模块用例保持绿。

## 7.4 自审与遗留

- 裁定 J 未破：`check_dependencies` 仍首行 `validate_calibration(formula.calibration)`
  后才读口径；`test_contract_checks_revalidate_calibration_ruling_j` 仍绿。
- 裁定 A/D/E/I 未破：`validate_formula` 接线顺序不变、frozen `Formula` 与必填声明
  不变、`entry_timing` 枚举仍取自 `stage.TIMINGS`、夹具未放宽；`test_tail_close_*`
  与 `test_next_open_with_dependency_ok` 均绿。
- Task 4 影响：其 JSON 按裁定 C 写 `EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES`
  恰恰 7 项，白名单可加载；含糊/近似名称（如 `全市场上涨家数`）现在会在加载层
  直接被拒，正是裁定 K 期望的兜底。
- 剩余 Concerns：原第 6 节第 1、3、4 条不变（`-k` 名称不匹配、显式 `entry_timing`
  参数、口径键近似映射仅用于提示）；第 2 条已作废。
