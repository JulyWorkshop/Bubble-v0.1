# Task 1 报告：Stage 4 安全表达式/指标引擎

- 状态：**完成（Task 1 范围 312 passed，`-W error` 无警告）**。
- 依据：`docs/superpowers/plans/phase4-briefs/task-1-brief.md`、设计 §5–§7（尤其 §7.1–§7.5）与 §16 builder-check 裁定 #6/#8、全局约束。
- 工作区：`C:\Users\July Workshop\Desktop\Target\Bubble V0.1`（非 git，未 `git init`/commit；未改旧 `bubble/signal.py`）。
- 仅新增/修改本任务自有文件：`bubble/stage4/__init__.py`、`bubble/stage4/expr.py`、`tests/test_stage4_expr.py`、本报告。未修改其它源码/测试/配置/`data/`/`stock data/`/ledger/设计。

## 1. 交付物与公共接口

| 文件 | 内容 |
|---|---|
| `bubble/stage4/__init__.py` | 仅 package init：中文 docstring + `__all__: tuple[str, ...] = ()`；不导入业务子模块，避免与后续任务形成导入环。 |
| `bubble/stage4/expr.py` | 全新隔离的安全表达式/指标引擎（不依赖、不复用 `bubble.signal` 的任何全局/函数）。 |
| `tests/test_stage4_expr.py` | 离线单测 312 项（`pytest -q -W error`），不联网、不读真实数据、不写真实组合目录。 |
| `docs/superpowers/plans/phase4-briefs/task-1-report.md` | 本报告。 |

精确接口（已由单测用 `inspect.signature`/`dataclasses.fields` 锁定）：

```python
@dataclass(frozen=True)
class Evaluation:
    values: np.ndarray      # condition: bool; price: float64（未就绪/非法为中性 0.0）
    nonfinite: np.ndarray   # bool；仅 ready 行的算术 NaN/Inf（price 另含 ≤0/非法）
    ready: np.ndarray       # bool；row_index >= lookback

@dataclass(frozen=True)
class ParsedExpression:
    source: str
    kind: str               # "condition" | "price"
    lookback: int
    required_columns: tuple[str, ...]   # 字典序、去重
    def evaluate(self, columns: Mapping[str, Any], *, length: int | None = None) -> Evaluation: ...

def parse_entry_condition(expr: str, *, path: str = "expression") -> ParsedExpression
def parse_stop_loss(expr: str, *, path: str = "expression") -> ParsedExpression
def parse_price(expr: str, *, path: str = "expression") -> ParsedExpression
```

实现细节：`ParsedExpression` 的 dataclass 字段**严格只有** `source/kind/lookback/required_columns` 四个；原始 `path` 与编译计划以非字段属性挂在实例上（`object.__setattr__`，不进 `fields`/`repr`/相等性），因此 `evaluate` 的运行时错误也能带出解析时的 `path`。手工构造的 `ParsedExpression` 在缺少编译计划时可回退自行编译（`kind="condition"` 按 entry 权限处理、`kind="price"` 按 price 处理）。`source` 为 `expr.strip()` 后的规范形式。

## 2. 语义与边界决策（实现口径）

### 2.1 lookback / ready（关键，后续任务请按此使用）

`lookback` 是**首个 ready 的 0 基行索引**，`ready = (np.arange(length) >= lookback)`；不是“需要的 bar 数”。它与设计 §7.5 的 bars 口径等价：`row_index + 1 < required_bars` 时未就绪，即 `row_index >= required_bars - 1`。

| 节点 | lookback（`l` 为子表达式 lookback） | 首个有效行示例 |
|---|---|---|
| 列（除 `prev_close`） | 0 | `close` 从 index 0 |
| `prev_close` 列 | 1（首行按设计为 NaN） | index 1 |
| `ma(x,n)` / `ema(x,n)` / `std(x,n)` / `highest(x,n)` / `lowest(x,n)` | `l + n - 1` | `ma(close,5)` → 4 |
| `rsi(x,n)` | `l + n`（需要 n+1 根价格） | `rsi(close,14)` → 14 |
| `atr(n)` | `n`（TR 自 index 1 起，共 n 个 TR） | `atr(14)` → 14 |
| `shift(x,n)` | `l + n` | `shift(close,3)` → 3 |
| `abs(x)` | `l` | — |
| `min/max(args...)`、`count(args...)` | 各参数 lookback 最大值 | — |
| 算术、比较、`& | ~` | 子节点最大值 | — |
| 常量（含 `1 == 1`、`True`、纯常量 price） | 0 | index 0 |

- 多层组合：`ma(prev_close,3)` → 3；`rsi(prev_close,2)` → 3；`shift(prev_close,2)` → 3；`shift(atr(3),1)` → 4；`ma(shift(close,2),3)` → 4；`rsi(ma(close,2),2)` → 3；`count(ma(close,3)>0, ema(close,2)>0)` → 2。均见 `test_function_lookback_composition`。
- 某表达式 lookback 大于行数时：全部 `ready=False`、condition 全 False、price 全 0.0、`nonfinite` 全 False，不抛错（如 `shift(close, 6)` 对 6 行）。
- 原始列 `prev_close` 贡献 1 是**列规则**，即使以标量/标量 Series 传入也一样；用于保证第 0 行天然缺前收时不被当作原始缺失。

### 2.2 函数 v1（全部按该股票有效交易日序列、逐行因果）

| 函数 | 参数/校验 | 实现口径（手工测试逐项钉住） |
|---|---|---|
| `ma(x,n)` | `n` 为 1..1000 整数常量 | n 日简单移动均值，含当日；`min_periods=n` |
| `ema(x,n)` | 1..1000 | pandas `ewm(span=n, adjust=False, min_periods=n)`；首值 10、alpha=2/(n+1) 的递推已手工验证 |
| `rsi(x,n)` | 1..1000；`n=1` 合法 | 经典 Wilder：`Δ=x.diff()`，`gain=max(Δ,0)`、`loss=max(-Δ,0)`；前 n 个有效涨跌幅的**简单均值**作种子，之后 `avg=(avg*(n-1)+cur)/n`；平均亏损=0 且平均上涨>0→100；两者皆 0→50；平均上涨=0 且亏损>0→0；不产生 NaN |
| `atr(n)` | 1..1000；固定使用 `high/low/prev_close` | `TR_i=max(high_i-low_i, |high_i-prev_close_i|, |low_i-prev_close_i|)` 自 i=1 起；前 n 个 TR 简单均值作种子，之后 Wilder 平滑；**使用 `prev_close` 列，不取 `close.shift(1)`**（有专门测试：`close` 与 `prev_close` 相差极大时仍按 `prev_close`） |
| `std(x,n)` | 2..1000；`n=1` 校验失败 | n 日**样本**标准差 `ddof=1`；`std([1,2,3])=1` 锁定与总体标准差区别 |
| `highest(x,n)` / `lowest(x,n)` | 1..1000 | 含当日的 n 日最高/最低；`n=1` 退化为原序列、lookback 0 |
| `shift(x,n)` | `n` 为 0..1000 整数常量；`n=0` 合法 | 向后移 n 行：`out[i]=x[i-n]`，`out[i<n]=NaN`；lookback `l+n`；bad 掩码同步平移 |
| `count(cond1, ...)` | 至少 1 个**布尔**参数；返回 int64 数值 | 逐行 True 个数；`count(close > open)` 合法；`count()` 校验失败 |
| `abs(x)` | 恰 1 个数值参数 | 逐元素绝对值 |
| `min(a,b,...)` / `max(a,b,...)` | 至少 2 个**数值**参数 | 逐元素最小/最大；`min(close, open, -2)` 等变参可用 |

- 窗口/位移 `n` 必须是**整数字面量常量**：`0`/负/浮点（含 `5.0`）/`True`/`2+3`/列名/字符串均拒绝；窗口函数范围 `1..1000`，`std` 为 `2..1000`，`shift` 为 `0..1000`。
- 函数名大小写敏感、仅白名单；`atr` 只收 1 个 n 参数；`ma/ema/rsi/std/highest/lowest/shift` 恰 2 参数；`abs` 1；`min/max` ≥2；`count` ≥1。参数类型不匹配（数值函数传布尔、`count` 传数值）逐参数报错。
- 缺失/预热：所有指标在首个有效行前输出 NaN（不进入 `nonfinite`）；首个有效行起若原始输入在 ready 行全有限，则输出必须有限（若因 warmup 内的 NaN 导致窗口污染，则该 ready 行按算术非有限记 `nonfinite`）。`prev_close[0]=NaN` 对 `ema/rsi/ma/std/highest/lowest/atr` 均合法。
- 额外实现保底：RSI/ATR 在 warmup 区含中间缺失时走逐行重置回退路径（测试：`close[1]=NaN` 的 RSI、`prev_close[2]=NaN` 的 ATR），窗口内缺失会推迟到重新积累足够有效值；正常无缺失行情走 pandas/numpy 向量化快速路径。

### 2.3 原始缺失 vs 算术非有限

**原始缺失 = 硬失败（`ValueError`）**

- 只对**表达式实际引用**的列检查（`required_columns`）；未引用的列即使 NaN/Inf 也忽略（测试：`close > open` 时 `volume=NaN` 不报错）。
- 检查范围：`ready` 行上的原始列值。任一被引用列为 NaN/±Inf → `ValueError`，消息含 `path`、表达式、列名、首个行索引；例如：`buy_condition[0]: 表达式 'ma(close, 2) > open'（条件表达式）：必需列 'close' 在 ready 行出现原始缺失/非有限值（NaN/Inf），首个索引 3；...`。
- `prev_close` 第 0 行因 lookback≥1 属于 pre-ready，合法 NaN 被允许；ready 行上 `prev_close` 缺失仍硬失败。
- `entry_price` / `holding_days` 作为被引用列在 ready 行必须有限；NaN/±Inf → `ValueError`（追加“退出用持仓状态列必须有限，不使用 nonfinite 宽限”提示）。**不应用于未持仓行**：下游若对全历史一次性求值 stop_loss/price，非持仓行的这两个数组必须填有限占位值（如 0.0/0），或按持仓日切片求值。
- 预热行（`ready=False`）不检查原始 NaN，也不报 nonfinite。注意：若预热行原始 NaN 经 `shift` 被搬到 ready 行，则它不是原始缺失硬失败，而是该 ready 行的算术/传播非有限（`nonfinite=True`、中性值）；见 `test_raw_nan_in_warmup_only_is_not_raw_error_but_shifted_nan_is_nonfinite`。

**算术非有限 = 中性值 + `nonfinite` 掩码（不抛错）**

- 触发：除零、0/0、溢出（如 `close * 1e308` → inf）、`min/max` 等子表达式出现 NaN/±Inf、以及被传播的 NaN/Inf。所有 numpy 运算在 `np.errstate(all="ignore")` 下进行，`-W error` 不产生 RuntimeWarning。
- 传播是**同一行粘性的**：任何数值子表达式产生 NaN/±Inf，会经 `& | ~`、比较、`count`、`min/max`、`abs`、指标等一路传播到最终结果；即使 `|` 的另一支为真（或 `~` 取反），该行整条规则也不触发：condition `values=False`，`nonfinite=True`。这遵循设计“该行该规则视为不触发”，避免非有限被静默当 False 后又被 OR 绕过。
- `nonfinite` **只对 ready 行**可能为 True；预热行的 NaN/Inf 一律 `nonfinite=False`、中性值。
- condition 的中性单位为 `False`；price 的最终 `values` 对未就绪/非法行一律为 `0.0`（**不是 NaN**，详见 §4 疑点 1），`values` 始终是有限 float64，下游应以 `ready & ~nonfinite` 判定可用价格。
- 原始缺失优先：原始列在 ready 行的 NaN/Inf 先抛 `ValueError`，不会走 nonfinite 宽限。

### 2.4 price 表达式（§7.4 防未来）

- 仅允许 AST：`Expression`、`BinOp(Add/Sub/Mult/Div)`、`UnaryOp(UAdd/USub)`、`Name(entry_price|open|prev_close)`、`Constant(int/float 有限)`、括号（Python AST 不保留括号节点）。
- **无函数**（`ma/ema/abs/min/max/count/...` 全部拒绝）、无比较/布尔/`not`/位运算/条件表达式/字符串/布尔常量；`holding_days` 在 price 中拒绝；`close/high/low/volume/amount/market_close/up_count/limit_down_count` 全部拒绝。错误消息会列出 `entry_price、open、prev_close` 允许集合。
- 合法例子：`entry_price * 1.10`、`open + 0.20`、`(entry_price + open) * 2 - prev_close / 4`、`-entry_price + 20`、`open / 2`、常量 `0.5 + 1`。
- lookback：`open` 0、`entry_price` 0、`prev_close` 1（首行 NaN）；组合取最大。`prev_close` 第 0 行：`ready=False`、`values=0.0`、`nonfinite=False`，不抛错。`prev_close` 在 ready 行 NaN/Inf → 硬失败。
- 结果分类（仅 ready 行）：`invalid = 子表达式 bad | ~isfinite(result) | result <= 0`；`nonfinite=invalid & ready`；`values = result` 当且仅当 `ready & ~invalid`，否则 `0.0`。因此 `0`、负数、NaN、±Inf、溢出、除零、`0*inf` 均 `nonfinite=True` + 值 `0.0`；正有限值原样保留。
- 未就绪行即使原始/中间 NaN 也 `nonfinite=False`、值 `0.0`。

### 2.5 布尔/比较/括号规则

- 允许：数值比较 `< <= > >= == !=`（操作数必须是数值表达式，返回值 bool）；布尔 `& | ~`（操作数必须是布尔表达式）；括号；白名单函数；常量布尔表达式（`1 == 1`、`1 != 2`、`True`/`False` 字面量，按标量广播）。
- **拒绝链式比较**：`0 < close < 10`、`close > open > low`、`1 == 1 == 1`、`close == open != low`，以及因优先级形成链式比较的 `close > open & volume > 0`、`close > open | close < low`。错误消息含“链式”“括号”并给出拆写示例。
- **比较式参与 `& | ~` 必须显式括号/操作数必须可确定布尔**：`(close > open) & volume > 0`、`close > open & (volume > 0)`、`close & open > 0`、`~close > open`、`~close & (open > 0)`、`(close > open) | close < low`、`(close > open) & 1`、`1 & (close > open)`、`~(close + open) > 0`、`(close > open) & ~volume` 等全部拒绝；消息含“括号”“布尔”和操作数位置。合法形式：`(close > open) & (volume > 0)`、`((close > open) & (volume > 0)) | (close < low)`、`(close > open) & (volume > 0) | (close < low)`（`&` 先于 `|`，操作数均为显式括号布尔）、`~(close > open)`、`(close > open) & ~(volume > 0)`、`(close > open) & (1 == 1)`、`count(close > open, volume > 0)`（函数实参里的比较不需要额外括号）。
- 拒绝 Python `and/or`（`BoolOp`）、`not`（提示改用 `~` 并加括号）。
- 布尔字面量**只能用于布尔位置**：`True`、`True & (close > open)`、`count(1 == 1, True)`、`~True` 合法；作为数字一律拒绝：`True + 1`、`close > True`、`ma(True, 2)`、`abs(False)`、`min(close, False)`、`1 == True`、`True > False` 等。
- 条件顶层必须是 bool：`close`、`1`、`close + 1`、`ma(close,3)`、`count(close > open)`、`abs(...)` 等报“顶层必须求值为布尔值，实际为数值表达式”。price 顶层必须是数值。
- 注意：比较是数值比较，布尔表达式之间不能再用 `==`/`>` 比较（`(close > open) == (1 == 1)` 报错）；需要等价判断时请用 `& | ~` 或 `count`。

### 2.6 列、标量、长度、对齐

**列集合**

- entry/buy：`open high low close volume amount prev_close market_close up_count limit_down_count`。
- stop_loss：以上 + `entry_price holding_days`。
- price：仅 `entry_price open prev_close`。

**求值输入**

- `columns` 必须是 `Mapping`（否则 `ValueError` 带 path/source）。键为列名；额外未引用键忽略。
- 值接受：数值标量（Python/numpy int/float，`bool` 拒绝）、一维 `np.ndarray`（数值 dtype；bool/字符串/复数/日期/结构化拒绝；2D 拒绝）、`pd.Series`（数值或可转数值的 object；bool/字符串/日期等非数值 dtype 拒绝；nullable 数值列可转，NaN 后按原始缺失处理）、`list/tuple`（一维数值；bool/字符串/不规则嵌套拒绝）。0 维 ndarray 按标量处理。标量广播到目标长度。
- 数组**按位置对齐**：`pd.Series` 只取数值、不按索引重排/对齐（`Evaluation` 无索引）；所有被引用的非标量列必须等长（否则 `ValueError` 点名列/长度）；不同 Series 索引但等长按位置处理（测试锁定）。
- **目标长度推断**：显式 `length` 优先；否则取第一个被引用的非标量列长度；若所有被引用列都是标量/常量表达式，则取映射中第一个非标量列（含未引用列，便于下游传整帧）长度；若仍无 → `ValueError` 提示传 `length`。显式 `length` 必须与每个非标量引用列长度一致（不截断/不广播数组）；`length` 必须是非负整数，`bool`/浮点/字符串/负值拒绝；`np.integer` 接受；`length=0` 合法并返回空数组（仍校验必需列存在与类型）。常量表达式 `1 == 1` 在 `{}` 下必须给 `length`（或传任意非标量列）。
- 纯函数：求值前把每列复制/转换进内部环境；不改入参数组/Series；每次调用返回全新 ndarray（修改返回值再求值不受影响）；同一 `ParsedExpression` 可反复/并发复用（无缓存/全局可变状态）。
- `required_columns`：按字典序去重；`atr` 推导出 `high/low/prev_close`；`rsi` 只含 `close`；`count/min/max` 合并全部参数；`parse_price` 只含 price 允许列；常量/纯标量表达式为 `()`。

## 3. 权限矩阵（解析时静态校验）

| 名称 | entry/buy | stop_loss | price |
|---|---:|---:|---:|
| `open high low close volume amount prev_close market_close up_count limit_down_count` | ✅ | ✅ | 仅 `open`、`prev_close` |
| `entry_price` | ❌（提示仅 stop_loss） | ✅ | ✅ |
| `holding_days` | ❌（提示仅 stop_loss） | ✅ | ❌（提示仅 stop_loss） |
| 数字常量 / `+ - * /` / 一元 `+ -` | ✅ | ✅ | ✅ |
| 比较 / `& | ~` / 布尔字面量 | ✅ | ✅ | ❌ |
| 白名单函数 | ✅ | ✅ | ❌（全部，含 `abs`） |
| 括号 | ✅ | ✅ | ✅ |

entry 条件中的 `entry_price`/`holding_days` 报错含“仅允许在 stop_loss 表达式中使用”、`path`、表达式、列名与 entry 允许列；price 中的禁止列报错必列出 `entry_price、open、prev_close`。未知列错误：entry 列出 entry 允许列；stop_loss 列出含 `entry_price`/`holding_days` 的完整允许列；price 列出 price 三列。未知函数错误列出全部 12 个白名单函数。

## 4. 安全与错误口径

- **无 `eval`/`exec`/`compile`/`literal_eval`**：只调用 `ast.parse(..., mode="eval")` 得到 AST，再由 `_Compiler` 单遍递归处理白名单节点；不使用任何 Python 代码执行。单测 monkeypatch `builtins.eval`/`builtins.exec` 为抛错函数，验证解析/求值/非法表达式全程不调用；并验证 `open(...)`、`__import__('os').system(...)`、`(lambda:1)()` 只抛 `ValueError`、无副作用。
- 白名单拒绝：属性访问、下标、lambda、列表/元组/集合/字典/推导式、条件表达式 `IfExp`、赋值表达式 `:=`、f-string/`JoinedStr`、`*` 解包、`await`（`Await`）、`and/or`（`BoolOp`）、`not`、`** % // ^ << >> @`、`is/is not/in/not in`、字符串/None/bytes/复数常量、任意非白名单调用（`open/eval/exec/__import__/getattr/globals/...` 报“未知函数”或“不支持函数调用形式”）、`;`/import 等语句（语法错误）。`close.upper()` 这类属性调用报“属性”与“不支持函数调用形式”。未知节点兜底报“不支持的语法节点 ...”。
- 错误一律 `ValueError`，统一包含：`path`、规范化后的表达式（`repr`）、位置（`第 行 第 列`，1 基；语法错误另含 SyntaxError 行/列）、出错字段/列/函数/运算符名与允许集合/原因。例：
  - `buy_condition[0]: 表达式 'close > missing_col'（条件表达式） 第 1 行第 9 列：未知列 'missing_col'；允许的列：...`
  - `buy_condition[0]: 表达式 '(close > open) & foo(close)'（条件表达式） 第 1 行第 18 列：未知函数 'foo'；允许的函数：...`
  - `buy_condition[0]: 表达式 'close.real > 0'（条件表达式） 第 1 行第 1 列：不允许属性访问（段 'close.real'）；...`
- 运行时错误（`evaluate`）同样包含 `path` 与表达式：缺列、长度不一致、列类型非法、原始 NaN/Inf、无法推断 `length`、非法 `length`；message 中带列名/目标长度/首个索引/实际类型。
- 非字符串/空/纯空白表达式：`ValueError`（含 `path`、“表达式”、原始值 repr/类型）；`expr` 不是 str 时不强求表达式文本。
- 语法/运行错误均不写任何文件、不创建目录、无副作用。

## 5. 测试证据（TDD 红→绿）

- **TDD 顺序**：先写 `tests/test_stage4_expr.py` 并运行，确认 RED（`ModuleNotFoundError: No module named 'bubble.stage4.expr'`，收集错误 1）；再实现 `bubble/stage4/__init__.py` 与 `bubble/stage4/expr.py`，迭代至全绿。过程中修正的是实现/测试期望的手算笔误（如 RSI lookback 应为 `l+n`、最高价末行期望），未放宽任何设计约束。
- **最终命令**（项目解释器，`-W error`）：

```powershell
& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error tests/test_stage4_expr.py
```

  输出：**`312 passed`**，多次运行耗时 0.81–1.04s（最后验证运行 `312 passed in 0.83s`；`--collect-only` 收集 312 项）。`python -m py_compile bubble/stage4/expr.py bubble/stage4/__init__.py` 退出码 0；`-W error` 下 `from bubble.stage4.expr import ...` 成功。无警告。

- **覆盖清单**（均在本任务测试文件内、离线）：
  - 公共接口/字段/签名/冻结；`source`/`kind`/`lookback`/`required_columns`；默认与自定义 path；
  - 常量条件（`1 == 1`、`True/False`、`~(True|False)`、`True & (1 == 1)`）；无 length 报错；未引用数组推断；`length=0`；非法 length（负/浮点/bool/string/array）；
  - 6 个比较运算符；算术优先级/结合/一元 `+ -`/除法；布尔 `& | ~` 优先级/反相；`count` 与布尔字面量；`count` 的 lookback；
  - `required_columns` 字典序/去重（含 atr/rsi/count/stop/price/常量）；
  - 手工指标值：MA（含边界 8.0/8.0000001）、嵌套 MA、EMA（alpha=0.5 递推）、RSI（n=3 Wilder 逐日 75/88.235…/57.692…/57.692…/41.522…/68.233…，另含零亏损 100、全平 50、全跌 0、先涨后跌 100→50、n=1 的 100/0/50/100）、ATR（TR=2,3,2,5,2.5,3 → 7/3,29/9,161/54,242/81；`atr(1)`=TR；专门验证用 `prev_close` 而非 `close.shift(1)`）、STD（ddof=1，[1,2,3]→1，[4,5,7]→sqrt(7/3)，n=2）、highest/lowest（含当日/末行 9）、abs/min/max（2 参/3 参/负值）；
  - lookback 组合 26 组（ma/ema/std/highest/lowest/rsi/atr/shift/abs/min/max/count/prev_close/嵌套/布尔组合）；大窗口 `ma(close,1000)` lookback 999；
  - shift 语义（n=0/1/2、超长度、prev_close、shift(ma)）；RSI/ATR warmup 内缺失回退；
  - 无未来：13 个表达式对 80 行做前缀 50 行截断求值，values/nonfinite/ready 前 50 完全一致；把未来 60 行大幅改动（close=9999 等）不影响前 60 行输出，且验证 `close > 100` 的未来段确实改变；
  - 算术非有限：除零（`close/(high-low)`）、0/0、0*inf、溢出（`close*1e308`、`entry_price*10`）、常量 0/0、粘性经 `| & ~ count`、`min(...,1/0)`；预热行 nonfinite=False（ATR）；无 RuntimeWarning；
  - 原始缺失：NaN/±Inf 在 ready 行（简单比较、MA、price 三列、entry_price、holding_days、标量 entry_price）；`prev_close` 首行 NaN 合法且 lookback=1；warmup NaN 经 shift 进入 ready 后按 nonfinite；未引用列 NaN 忽略；`entry_price`/`holding_days` 在 stop_loss 接受、在 entry/price 拒绝；
  - price：允许列/运算（含 prev_close lookback、一元、常量、长度推断、未就绪中性 0）、非法列 9 个、全部 12 函数拒绝、比较/布尔/and/or/not/is 拒绝、≤0/0/负数/NaN/Inf/除零/溢出 → nonfinite + 0.0、warmup 中性 0、`open/prev_close` 的 prev_close=0 有限原值触发除零；
  - 输入处理：缺列、长度不一致、标量广播、半标量半数组、标量 prev_close、Series（按位置）、list、nullable/字符串/bool/2D/ragged 列拒绝、bool 标量拒绝、非 Mapping 拒绝、不改入参（ndarray + Series）、返回新数组/可重复调用、忽略多余列；
  - 语法/安全：链式比较 6 例、缺括号/非布尔操作数 12 例、合法括号布尔形式 10 例、`and/or/not` 6 例、不支持的语法/安全逃逸 29 例（属性/下标/lambda/容器/赋值/条件表达式/`** % // ^ << @`/`is`/`in`/字符串/None/f-string/解包/未知函数/属性调用/分号/await）、未知列/函数允许集合、参数个数/窗口范围/类型错误 40+ 例、布尔不能当数字 9 例、非有限字面量 3 例、非字符串/空表达式 10 例、语法错误 7 例、位置精确到“第 9/18/1 列”断言、stop/price 错误 path、`eval/exec` 未被调用、open/`__import__` 无副作用；
  - 性能：3000 行、14 个函数/指标调用（10 个窗口/指标 + count/abs/min/max）的复合表达式连续求值 3 次；`--durations` 显示该用例约 0.01s，断言阈值宽松为 8s（防 CI 抖动）；无 nonfinite，lookback=59。
- **全量测试快照**：本任务收尾时运行 `pytest -q -W error tests` 的收集阶段被并行任务正在迁移中的 `tests/test_paper_core.py`（仍含旧 `entry_timing='次日开盘'`）阻断，与本任务无关；按 brief“其它任务编辑不相交文件，忽略无关失败”，未触碰旧测试/旧代码。本任务文件及其它 Task 1 边界均只由 `tests/test_stage4_expr.py` 验证。
- **未触碰**：`bubble/signal.py`、旧测试、`tests/conftest.py`（不存在）、配置、`data/`、`stock data/`、ledger、设计/计划/其他 brief/报告。

## 6. 下游任务约定与需 Lead 知悉的疑点

1. **price 中性值 = `0.0`，不是 NaN**（brief 同一段先写“condition False / price NaN”，后写“价格结果 ≤0/NaN/Inf 由 nonfinite 标记/中性 0”）。本实现取更具体且对下游更安全的后者：`Evaluation.values` 的 price 永远有限 float64；未就绪/非法行值为 `0.0`，`nonfinite` 才是权威掩码。Task 5/6 应使用 `ready & ~nonfinite` 判定有效目标价，且不要把 `values==0.0` 当合法价格。**若 Task 5 需要 NaN 中性值，请在集成前通知/调整**；如需改为 NaN 只需改 `evaluate` 末尾 price 的 `np.where(..., 0.0)` 一处并同步测试。
2. **lookback = 首个 ready 的 0 基索引**（按接口注释 `index >= lookback`）：`ma(close,5).lookback == 4`、`rsi(close,14) == 14`、`atr(14) == 14`、`prev_close` 贡献 1。下游请用 `ev.ready` 掩码（不要用 `ev.lookback == window` 的假设）；若仅用于报告，建议文案写“预热 X 行 = lookback+1”。
3. **exit 持仓状态列必须有限**：`entry_price`/`holding_days` 只要被 stop_loss/price 引用，在 ready 行出现 NaN/Inf 即 `ValueError`。Task 5 若对全历史数组一次性求值 stop_loss（或 price 引用这两个列时），未持仓行请填有限占位值（如 `0.0`）或按持仓行切片/传标量；不要把“无持仓=NaN”直接喂入。若只在持仓行求值则自然满足。
4. **原始缺失只检查 ready 行**：warmup 行原始 NaN 不报错（`prev_close[0]` 合法，其余列在预热区按设计允许 NaN）；若其影响延续到 ready 行（如 `ma` 窗口包含它、被 `shift` 搬到 ready 行），会记 `nonfinite=True` 而非硬失败。下游数据层必须保证 ready 行原始有限（本地行情/指数/广度缺行应在数据层硬失败）。
5. **`pd.Series` 按位置对齐，不按索引重排**（`Evaluation` 无索引字段）。下游若给出错位 Series 需自行先对齐；同一 DataFrame 切出的列天然安全。
6. **常量/纯标量条件求值需要 `length` 或至少一个非标量列**：Task 5 调用 `open_condition`/`buy_condition` 时请传 `length=len(df)` 或整帧 columns（哪怕表达式是 `1 == 1` 或只引用标量）。Task 2 校验本身不需要求值，不受影响。
7. **决策性放宽/收紧**（均有测试锁定）：条件布尔位置允许 `True`/`False` 字面量（设计只举 `1 == 1`；若要求只允许比较常量，可去掉 `_constant` 的 bool 分支并同步 2 组测试）；`shift` 的 n 上限同样为 1000（设计“窗口≤1000”未细分 shift）；`count` 至少 1 个参数（“多个”允许 1）；`min/max` 至少 2 个；`std` n 2..1000；`shift` n 0..1000。
8. **非有限传播是行内粘性的**：`(1/0 > 0) | (close > open)` 整行为 False + nonfinite=True（即使第二支为真）。这符合“该行该规则视为不触发”；下游计数 `nonfinite_events` 时对同一行多个表达式/规则命中应如何计数由 Task 5 决定，expr 只提供逐表达式逐行的 `nonfinite` 掩码与 `ready`。
9. **错误消息附加了 `（条件表达式）`/`（price 表达式）` 与行列信息**；若下游（Task 2/6）需要解析错误或做前缀匹配，请按 `ValueError` 文本整体处理，不要依赖完全固定的模板；`path` 在消息开头附近且总出现。
10. **未实现/不在本层**：`nonfinite_events` 计数/首例/`--strict-nonfinite` 硬失败策略（Task 5）；日期/股票代码上下文（`Evaluation` 仅位置索引，raw 错误给“首个索引”供数据层映射日期）；停牌/`volume==0` 跳过与 `holding_days` 递推（数据层/模拟器）；逐股票向量化聚合；自定义列/函数扩展；`total`/振幅函数/旧 `amplitude_target`（按设计 v1 不引入）。
11. **性能**：单表达式用 pandas rolling/ewm + numpy（既有依赖，无新增包）；每只股票每表达式一次求值；全市场 5368 只的端到端性能取决于调用次数与数据层，Task 5 若发现需要可再评估缓存/批量，但本层接口无全局缓存、线程安全。
12. **疑点/待 Lead**：上述 1（price 中性 0 vs NaN）与 7（`True/False` 字面量、shift 上限）是文本存在解释空间之处；当前实现与测试已自洽并写入模块 docstring，若需要不同裁定请告知，改动点集中（price 输出一处；bool 常量一处；shift 限制一处）。
