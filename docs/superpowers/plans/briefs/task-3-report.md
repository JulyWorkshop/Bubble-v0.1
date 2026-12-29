# Task 3 报告：Stage 规则配置

## 状态

DONE。无 commit（工作区非 git 仓库）。

## 实现摘要

新增 `bubble/stage.py`，提供 `StageConfig`（7 字段：
`entry_timing, exit_timing, open_condition, buy_condition, stop_loss,
close_condition, take_profit`）与 JSON 解析入口
`StageConfig.from_json(source, *, signal_depends_on_close=False)`、
`StageConfig.from_dict(data, *, signal_depends_on_close=False)`，另有
`Timing` 枚举、`TIMINGS`、`REQUIRED_FIELDS` 常量与便捷函数 `load_stage_config()`。

要点：

- **枚举严格**：`Timing(str, Enum)` 仅 `尾盘` / `次日开盘` 两个成员；校验放在
  `__post_init__`，所以 JSON 解析与直接构造都无法绕过。非法值（含 `None`、
  带空格、大小写不符）抛 `ValueError` 并指出字段名；传入 `Timing` 枚举会
  归一化为普通字符串，便于下游比较与 JSON 序列化。
- **必填字段**：`from_dict` 对 7 个字段逐一检查“缺失或为 null”，一次性报出
  缺失字段名；JSON 中的额外键忽略（前向兼容）。
- **JSON 入口**：`from_json` 接受文件路径或 JSON 文本本身；文件按 `utf-8-sig`
  读取（兼容有无 BOM）；非法 JSON 包装为带上下文的 `ValueError`。
- **不可变**：`@dataclass(frozen=True)`，防止下游就地改写配置。

### 尾盘成交风控（未来函数防护）

模块 docstring 明确写明：`尾盘` 表示信号日收盘价成交，前提是该信号在收盘前
即可确定；若信号依赖当日收盘价（如以 `close_qfq(T)` 计算均线/突破），
则按收盘价成交属于未来函数，必须改为 `次日开盘`。

配置层将其编码为**显式校验**：`from_dict` / `from_json` 的关键字参数
`signal_depends_on_close=True` 表示信号依赖当日收盘价，此时若
`entry_timing` 或 `exit_timing` 为 `尾盘` 即抛 `ValueError`，提示改为
`次日开盘`。第一版不解析条件表达式（自然语言转 stage 是后续模块），
因此不猜测条件字符串引用了哪些价格字段，而要求配置方显式声明该标志；
直接构造 `StageConfig(...)` 时由调用方自行保证信号在收盘前可确定。

## TDD 证据

### RED（先写测试，确认预期失败）

先写 `tests/test_stage.py`（25 项，覆盖解析、7 字段暴露、枚举严格性、
必填字段、尾盘风控、不可变性），此时 `bubble/stage.py` 尚未创建。

命令：

```
python -m pytest tests/test_stage.py -q
```

输出（节选）：

```
=================================== ERRORS ====================================
____________________ ERROR collecting tests/test_stage.py ____________________
ImportError while importing test module 'C:\Users\July Workshop\Desktop\Target\Bubble V0.1\tests\test_stage.py'.
tests\test_stage.py:16: in <module>
    from bubble.stage import REQUIRED_FIELDS, TIMINGS, StageConfig, Timing
E   ModuleNotFoundError: No module named 'bubble.stage'
=========================== short test summary info ===========================
ERROR tests/test_stage.py
!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 0.15s
```

为何是预期失败：测试先行落地，`bubble/stage.py` 不存在，因此导入即失败；
这正是 RED 阶段要证明的“测试能捕获缺失实现”。

### GREEN（最小实现后）

命令：

```
python -m pytest tests/test_stage.py -q
```

输出：

```
.........................                                                [100%]
25 passed in 0.63s
```

### 全量测试（实现完成后仅跑一次）

命令：

```
python -m pytest -q -W error
```

输出：

```
........................................                                 [100%]
40 passed in 2.86s
```

（原有 15 项：`test_data.py` 8 项 + `test_adjust.py` 7 项；新增
`tests/test_stage.py` 25 项。`-W error` 下无警告、无 stderr。）

## 变更文件

- `bubble/stage.py`（新增）：`Timing`、`TIMINGS`、`REQUIRED_FIELDS`、
  `StageConfig`（含 `__post_init__`、`from_dict`、`from_json`）、
  `load_stage_config`。
- `tests/test_stage.py`（新增）：25 项离线单测。
- `docs/superpowers/plans/briefs/task-3-report.md`（本报告）。
- 未修改其他文件；无 commit；未更新 ledger / 快照（按 brief 只交报告，
  版本记录由 controller 统一维护）。

## 自审

- **完整性**：验收点全覆盖——JSON 解析含 `entry_timing='尾盘'` /
  `exit_timing='次日开盘'`；7 字段均暴露；非法 timing（含 `None`）报错；
  缺每个必填字段逐一报错；尾盘未来函数被拒绝；全量测试通过。
- **纪律**：严格 TDD（RED 确认预期失败 → 最小实现 → GREEN → 全量仅一次）；
  所有文件仅在工作区内；无外部发布/提交；无子代理/审查代理。
- **质量**：与 `bubble/data.py` / `bubble/adjust.py` 风格一致（模块
  docstring、`from __future__ import annotations`、类型标注、`__all__`）；
  校验在 `__post_init__` 而非仅解析入口，直接构造同样受约束；返回不可变
  配置；额外键忽略以便前向兼容。
- **边界复核**：`Timing` 枚举成员经归一化后成为普通 `str`（`type(...) is str`），
  `json.dumps` 与 `== "尾盘"` 均正常；`dataclass_fields` 实测恰为 7 个字段，
  未添加额外字段（`signal_depends_on_close` 只是 `from_dict`/`from_json`
  的关键字参数，不进入配置对象）。

## 关注点 / 风险

1. 尾盘风控依赖调用方显式传 `signal_depends_on_close=True`；本层不静态扫描
   条件字符串里的 `close_qfq(T)` 等引用。自然语言/表达式解析属后续模块，
   这是有意的分工边界，配置方需在生成 JSON 时正确标注。
2. `stop_loss` / `take_profit` 与三个 condition 字段类型保持为 `Any`，不校验
   数值单位（百分比或绝对值）与表达式语法；brief 未指定口径，交由 Task 4
   撮合引擎解释。若后续确定单位，可再加范围校验。
3. `from_json` 通过“长度 ≤4096 且可识别为文件”区分路径与 JSON 文本；极
   端情况下一段恰好与现存文件名相同的短 JSON 文本会被当作路径读取，实际
   概率可忽略；也可由调用方显式改用 `from_dict(json.loads(text))`。
4. JSON 中拼错的额外键会被静默忽略（只要 7 个必填键齐全）；若需要严格
   拒绝未知键，可在后续任务加 `strict=True` 选项，本版按“不过度构建”未加。

---

## Fix Round 1/5 复核修复报告

### 对应 findings

1. **Critical**：`bubble/stage.py` 多处值匹配未做类型守卫，不可哈希/异常容器
   或异类 `Enum` 可能误判或未严格校验。
2. **Important**：尾盘风险完全依赖调用方声明 `signal_depends_on_close`，无静态
   扫描、无法防止漏报；需在接口文档中强制标注字段语义。
3. **Important**：缺对 7 个字段全集“缺失/多余/类型异常”的逐项参数化测试。

### 采用方案

1. **严格类型守卫（Critical）**
   - `_validated_timing()` 改为先 `isinstance(raw, str)`，再做 `raw in TIMINGS`
     精确匹配；只接受本模块 `Timing` 成员或普通字符串，异类 `Enum` 即使
     `.value` 恰好合法也拒绝。
   - 尾盘风控判断改为 `isinstance(data[name], str) and data[name] == '尾盘'`，
     避免带自定义 `__eq__` 的对象误判。
   - 新增 `signal_depends_on_close` 必须 `bool`、`from_json` 的 `source` 必须
     `str | Path` 的类型守卫；`_validated_field()` 对条件字段要求
     `str/dict/list`、对止损止盈要求 `int/float` 且显式排除 `bool`。
   - `__post_init__` 对全部 7 字段逐一校验，直接构造同样受约束，不只 JSON 入口。

2. **强制声明契约（Important）**：模块 docstring 与 `from_dict` / `from_json` /
   `load_stage_config` 的 Args 明确写明：`signal_depends_on_close` 是**强制
   声明的信号语义**——`True` 时不得尾盘；显式 `False` 表示配置方确认信号收盘前
   可确定；默认值 `False` 仅为兼容 7 字段简单 JSON，timing 为 `尾盘` 时
   配置方/控制器必须显式传入，漏报由上游承担。未改成“缺参即报错”，是因为
   brief 验收要求能直接解析只含 7 个字段且 `entry_timing='尾盘'` 的 JSON，
   强制缺参报错会破坏该验收；故按 finding 允许的“接口文档强制标注”处理。

3. **测试补全（Important）**：新增 7 字段逐项的 null、wrong-type、extra-key
   参数化用例，另加不可哈希容器 / 异类 Enum / 标志非 bool / 非文本 source /
   直接构造非 timing 类型 / 显式 False 合法 6 项。

### 变更文件

- `bubble/stage.py`：docstring 强化；`_validated_timing` 加类型守卫；新增
  `_validated_field`；`__post_init__` 覆盖 7 字段；`from_dict` / `from_json`
  加类型守卫与 Args/Raises 文档；`load_stage_config` 文档补充。
- `tests/test_stage.py`：25 → 51 项（新增 26 项参数化/边界用例）。
- 本报告（追加本节）。无 commit。

### 覆盖测试名（新增）

- `test_null_for_every_required_field_raises[7]`
- `test_wrong_type_for_every_required_field_raises[7]`
- `test_unhashable_timing_is_rejected_cleanly`
- `test_foreign_enum_value_is_rejected`
- `test_extra_key_for_every_required_field_is_ignored[7]`
- `test_direct_constructor_validates_non_timing_types`
- `test_explicit_close_independent_declaration_allows_tail_close`
- `test_signal_depends_on_close_must_be_bool`
- `test_from_json_rejects_non_text_source`

### 命令与输出

覆盖测试命令（按要求原样执行）：

```
python -m pytest -v -W error C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests/test_stage.py
```

输出（节选头尾，中间 51 条均 PASSED）：

```
platform win32 -- Python 3.13.14, pytest-9.2.0, pluggy-1.7.0
collecting ... collected 51 items
tests/test_stage.py::test_from_json_parses_tail_close_and_next_open PASSED [  1%]
...
tests/test_stage.py::test_stage_config_is_immutable PASSED               [100%]
============================= 51 passed in 0.79s ==============================
```

输出洁净：`-W error` 下无警告、无 stderr。

附加全量复核：`python -m pytest -q -W error` → `66 passed in 3.25s`
（原 15 + stage 51）。

### 修复后关注点

1. 尾盘漏报仍依赖配置生成方/控制器显式传参；接口文档已写为强制契约，
   但配置层不静态扫描条件表达式。若后续希望彻底阻断漏报，可在控制器侧
   增加“`尾盘` 必须携带显式声明”的检查（需同步调整 7 字段 JSON 验收口径）。
2. 新增字段类型校验后，原“字段类型完全 Any”的口径收窄：条件限
   `str/dict/list`、止损止盈限 `int/float`；数值单位（百分比/绝对值）仍不校验，
   由 Task 4 解释。
