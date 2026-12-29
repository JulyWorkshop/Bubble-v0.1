# Task 3 报告：信号定义与求值 `bubble/signal.py`

日期：2026-12-20
Brief：`docs/superpowers/plans/phase1-briefs/task-3-brief.md`
结论：**DONE**（无阻塞；实现取舍与环境说明见「Concerns / 备注」）

## 1. 交付物

- 新增 `bubble/signal.py`（约 1050 行，含模块 docstring 与版本记录）。
- 新增 `tests/test_signal.py`（115 个用例，含参数化）。
- 新增本报告。
- **未修改**任何既有 `bubble/` 模块或既有测试文件；未引入新依赖；未联网；非 git、无 commit。

### 1.1 接口清单（brief 逐项）

| 接口 | 实现 |
|---|---|
| `PROJECT_ROOT` | `Path(__file__).resolve().parent.parent` |
| `SIGNAL_SPEC_KEYS` | 12 个顶层白名单键（tuple，顺序即 brief 列出顺序） |
| `ALLOWED_COLUMNS` | `("open","high","low","close","volume","prev_close","market_close","up_count","limit_down_count")` |
| `ALLOWED_FUNCTIONS` | `("ma","ema","shift","count","abs","min","max","amplitude_target")` |
| `SignalSpec` | `@dataclass(frozen=True)`，12 字段与 brief 同名同序；`__post_init__` 做同类校验（直接构造也把关，list 归一化为 tuple） |
| `load_signal_spec(path)` | UTF-8-sig 读 JSON → 校验 → `SignalSpec`；`formula` 非 None 时校验引用 |
| `evaluate_expression(expr, columns)` | 解析 → 校验 AST → 列检查 → 求值 → 必须 bool dtype Series |
| `evaluate_signals(df, spec, *, market=None, breadth=None, warmup=None)` | 见 §1.3 |

### 1.2 SignalSpec 校验（逐条）

- 缺必填键 / 多余顶层键 → `ValueError` 点名（必填：`name, entry_timing, signal_depends_on_close, entry, exit, stop_loss, take_profit, unevaluated_rules`；可选：`formula, take_profit_price, stop_loss_price, notes`）。
- 类型检查先 `isinstance`：`name` 非空 str（纯空白拒绝）；`formula` None/非空 str；`entry_timing` 逐字属于 `stage.TIMINGS`；`signal_depends_on_close` 必须 `bool`（拒绝 0/1/字符串）；`entry` 非空 `list[非空 str]`；`exit`/`stop_loss`/`unevaluated_rules` 可为空表但必须是 `list[非空 str]`；`take_profit` 必须 Mapping，键仅 `condition`（必填非空 str）与 `price`（可选 None/非空 str）；`take_profit_price`/`stop_loss_price` 可选 None/非空 str；`notes` 可选 str/None，默认 `""`（None 归一化为 `""`）。
- 止盈价别名：顶层 `take_profit_price`（非 None）优先，否则 `take_profit.price`；两处都给且字符串不同 → `ValueError` 同时点名 `take_profit_price` 与 `take_profit.price`。
- `formula`：绝对路径直接用，相对路径 `PROJECT_ROOT / formula`；不存在 → `ValueError` 点名 `formula` 与解析路径；`load_formula` 失败 → 包装为 `ValueError` 点名 `formula`；`entry_timing` / `signal_depends_on_close` 任一不等 → `ValueError` 点名对应字段。

### 1.3 受限表达式语言

- AST 白名单：`Expression, BinOp(Add/Sub/Mult/Div/BitAnd/BitOr), UnaryOp(USub/UAdd/Not/Invert), Compare(Gt/GtE/Lt/LtE/Eq/NotEq), Call(Name), Name, Constant(int/float/bool/str), List, Tuple`（`Load` 为默认上下文）。其余节点（`Attribute/Subscript/Import/Lambda/IfExp/BoolOp(and/or)/推导式/Starred/NamedExpr/MatMult/Pow/Mod/FloorDiv/In/Is` 等）→ `ValueError` 点名表达式。
- 列名仅 `ALLOWED_COLUMNS` 且须存在于 `columns`（值须为 Series）；不支持或缺失 → `ValueError` 同时点名表达式与列名。
- 函数：`ma`（`rolling(n, min_periods=n).mean()`）、`ema`（`ewm(span=n, adjust=False).mean()`）、`shift`（`n` 常量整数 ≥0，**负数拒绝**防未来函数）、`count`（list/tuple 非空、元素必须布尔 Series、逐行 True 计数）、`abs`、`min`/`max`（≥2 参数，`np.minimum/maximum` 逐元素，NaN 传播）、`amplitude_target(n, mult)`（`n` 正整数常量、`mult` 有限正数常量；缺 `volume` → 点名表达式与 `volume`）。
- `amplitude_target(n, mult)`：窗口 = 前 n 日（不含当日，不足 n 日 NaN）；`amp = (high - low) / prev_close`，`prev_close` 缺失或含 NaN 时用 `close.shift(1)` 回退；`vol_med = median(volume)`；保留 `volume <= mult * vol_med` 的日子；`base = median(保留日 amp)`；无保留日（全放量）→ 回退全部 n 日 amp 中位数；输出 `open * (1 + base)`。中位数按 NaN 跳过（首行 `close.shift(1)` 必为 NaN，不过滤会使首个有效窗口变 NaN，破坏 Task 4「第 7 行起为有限正数」）。
- 求值异常统一包装为 `ValueError`（`_ExprError` 子类）点名表达式与原因；`evaluate_expression` 结果必须 bool dtype Series，否则点名表达式与实际 dtype。
- NaN 比较：`!=` 在 pandas 中对 NaN 返回 True，已按 brief「预热期内 NaN 比较按 False 处理」显式把任一侧为 NaN 的比较结果掩为 False（`> >= < <= == !=` 一致）。

### 1.4 `evaluate_signals`

- 校验 `df` 为 DataFrame 且含 `date, open, high, low, close`；`warmup` 显式给出须为 ≥0 int（拒绝 bool/负数/非整数）；不改输入 `df`（`copy` 后按 `date` 稳定升序 + 重置索引）。
- `market`（须含 `date, market_close`）与 `breadth`（须含 `date, up_count, limit_down_count`）按 `date` left merge 到内部工作帧；只取所需列；缺列点名；`date` 重复显式报错（避免行倍增）；合并后缺失日期产生 NaN，落入 warmup 后即报错点名。
- `prev_close` 缺失时内部自动 `close.shift(1)`（不写入输出）。
- 收集表达式顺序：`entry` → `exit` → `stop_loss` → `take_profit_condition` → 有效止盈价 → `stop_loss_price`；按表达式字符串去重解析。
- 默认 warmup = 全部表达式 AST 最大回看：`ma/ema(x,n) → lookback(x)+n`，`shift(x,k) → lookback(x)+k`，`amplitude_target(n,·) → n`，其余取子节点最大（`ma(close,30) > shift(ma(close,30),5)` → 35）。
- NaN 校验：对每个表达式引用的每一列（含 `amplitude_target` 内部 open/high/low/volume/prev_close，缺失时 close）检查 `iloc[effective_warmup:]`；有 NaN → `ValueError` 点名列名、首个缺失日期与表达式。数值价格列在 warmup 后出现 NaN → `ValueError` 点名表达式与首个日期；价格表达式必须为数值 dtype Series（bool/其他 → 点名表达式与 dtype）。
- 状态机：`position=False` 逐行；空仓且 `entry` 全 True → 持有；持有时 `exit`/`stop_loss` 任一 True 或 `take_profit_condition` True → 空仓；`signal = 1 if position else 0`（int64；入场触发当日 signal=1，同日不再判离场）。
- 输出：原 `df` 列（按 date 升序、重置索引）+ `signal`；仅当有效止盈价/`stop_loss_price` 存在时追加 `take_profit_price`/`stop_loss_price`（float）。两者均不存在时不加。

## 2. TDD 证据

1. **先写测试** `tests/test_signal.py`，运行 `python -m pytest -q -W error tests/test_signal.py`：
   `ImportError: cannot import name 'signal' from 'bubble'`（模块不存在，收集阶段失败）——符合预期失败。
2. **首版实现** `bubble/signal.py` 后聚焦运行：`110 passed, 1 failed`；失败为自写测试 `test_expression_boolean_operators_and_comparisons` 中 `(close + open) > 12` 的手算期望错误（`[False, False, True, True, True]` 应为 `[False, True, True, True, True]`，因 `1.0+10.5=11.5` 实际 `close[1]+open[1]=2.0+10.5=12.5>12`）。修正测试期望，未改实现。
3. 重跑聚焦：`111 passed in 1.48s`。
4. 追加边界用例（shift 偏移 warmup=35、amplitude_target 内部 volume NaN、同日入场优先、表达式语法错误/前后空白）→ 聚焦 `114 passed` → 再补语法错误用例后 `115 passed`。
5. **全量**（最终代码）：`python -m pytest -q -W error tests --basetemp=<fresh>` → **`483 passed in 8.99s`**（基线 368 + 新增 115，无警告）。

环境备注：pytest 默认的编号临时目录清理在退出时尝试删除 `.pytest_tmp_task3/pytest-of-.../garbage-*`，被沙箱权限拦截（提示被拒绝）；因此改用 `TEMP/TMP/TMPDIR` 指向工作区内 `.pytest_tmp_task3` 并额外传 `--basetemp` 指向每次运行新建的不存在子目录（pytest 不会在结束时删除，全程无删除操作）。`.pytest_tmp_task3/` 残留约 1.7M，未清理（删除可能再次触发权限提示），属临时目录非源码。

## 3. 自审

- 逐条核对 brief Interfaces / SignalSpec 白名单 / 表达式 AST / 函数语义 / amplitude_target / evaluate_signals 规则 / 状态机 / 输出列，均有对应实现与测试覆盖。
- 额外冒烟（未写入测试文件，脚本验证）：空 DataFrame 返回 0 行 + `signal` int 列；`prev_close` 含 NaN 时 `amplitude_target` 正确回退 `close.shift(1)`；含额外列的 `df` 输出保留额外列且不泄漏合并列；用 Task 4 计划中的完整 `尾盘绝技` JSON（相对 `formula: "stages/尾盘绝技.json"`、11 条 `entry`、`amplitude_target(7, 1.5)`、`stop_loss_price: null`）验证 `load_signal_spec` 等价校验通过，并在 90 行合成数据上 `evaluate_signals` 无异常、`take_profit_price` 第 7 行起有限、无 `stop_loss_price` 列。
- `-W error` 下无任何警告（含 `np.nanmedian` 全 NaN 守卫、pandas 布尔运算与 `fillna`）。

## 4. Concerns / 备注（供控制器审阅）

1. **BinOp 白名单与 brief 括号的差异（已按规范与 Task 4 需要处理）**：brief 第 27 行写 `BinOp(Add/Sub/Mult/Div)`，但设计规范 §10.3 明确逻辑运算符为 `& | ~`，且同计划 Task 4 的 `stages/尾盘绝技.signal.json` 必须使用 `&`（`count([...]) & ...`、头重脚轻表达式）并在测试中经 `evaluate_signals` 求值；同时 brief 允许 `UnaryOp(Invert)`（`~`）。若严格只允许 Add/Sub/Mult/Div，Task 4 必然失败。因此白名单额外允许 `ast.BitAnd` / `ast.BitOr`（仍拒绝 `BoolOp` 的 `and`/`or`、`BitXor` 与 `Pow/Mod/FloorDiv/MatMult`），并在模块 docstring 注明。`test_expression_rejects_unsafe_ast` 的 `and`/`or` 用例仍按 brief 拒绝。
2. **`amplitude_target` 全放量日回退分支的可达性**：`mult=1.5` 且成交量为非负时，窗口 7 日的中位数所在日必满足 `volume <= 1.5 * median`，故「全为放量日」在正成交量下数学上不可达；实现按 brief 保留该回退分支，测试 `test_amplitude_target_matches_default_formula` 用一段合成负成交量（中位数 -100、阈值 -150，窗口 7 日全部 > -150）真实触发该分支并在测试 docstring 中说明。若控制器认为不应允许负成交量或希望改用其他触发方式，请指示。
3. **输出列范围**：按「原列 + signal」与规范 §10.6「返回 df 副本，追加 signal / 可选价格列」实现，`market_close`/`up_count`/`limit_down_count` 与自动 `prev_close` 仅用于内部求值，**不写入输出**；若下游期望输出包含合并列，请告知（Task 8 pipeline 不依赖这些列）。
4. **`evaluate_expression` 只返回 bool Series**：按 brief 数值结果即报错，因此 `amplitude_target(7, 1.5)` 的数值断言通过 `evaluate_signals` 的 `take_profit_price` 列完成（`tests/test_signal.py::test_amplitude_target_matches_default_formula`）。
5. **`load_signal_spec` 文件不存在**：与既有 `load_formula` 一致，由 `Path.read_text` 的 `OSError` 原样抛出；`formula` 引用缺失则按 brief 转为 `ValueError` 点名 `formula`。`market`/`breadth` 的 `date` 重复会显式 `ValueError`（brief 未要求，属防御性，避免 left merge 行倍增）。
6. **测试临时目录**：`.pytest_tmp_task3/` 残留（约 1.7M）未删除，原因见 §2 环境备注；不影响源码与测试。
