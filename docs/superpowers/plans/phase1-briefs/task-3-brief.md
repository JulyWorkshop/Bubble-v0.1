# Task 3: 信号定义与求值 `bubble/signal.py`

（来自计划：docs/superpowers/plans/2026-12-20-bubble-阶段1-闭环验证.md）


**Files:**
- Create: `bubble/signal.py`
- Test: `tests/test_signal.py`

**Interfaces:**
- Consumes: `bubble.stage.TIMINGS`、`bubble.formula.load_formula`、`bubble.formula.validate_calibration`（如关联公式）
- Produces:
  - `PROJECT_ROOT = Path(__file__).resolve().parent.parent`
  - `SIGNAL_SPEC_KEYS`（白名单，见下）、`ALLOWED_COLUMNS = ("open","high","low","close","volume","prev_close","market_close","up_count","limit_down_count")`、`ALLOWED_FUNCTIONS = ("ma","ema","shift","count","abs","min","max","amplitude_target")`
  - `@dataclass(frozen=True) class SignalSpec`：`name: str`、`formula: str | None`、`entry_timing: str`、`signal_depends_on_close: bool`、`entry: tuple[str, ...]`、`exit: tuple[str, ...]`、`stop_loss: tuple[str, ...]`、`take_profit_condition: str`、`take_profit_price: str | None`、`stop_loss_price: str | None`、`unevaluated_rules: tuple[str, ...]`、`notes: str`
  - `load_signal_spec(path: str | Path) -> SignalSpec`
  - `evaluate_expression(expr: str, columns: Mapping[str, pd.Series]) -> pd.Series`
  - `evaluate_signals(df: pd.DataFrame, spec: SignalSpec, *, market: pd.DataFrame | None = None, breadth: pd.DataFrame | None = None, warmup: int | None = None) -> pd.DataFrame`

**SignalSpec JSON 白名单键（顶层，缺/多余均 `ValueError` 点名）**：
`name`（必填非空 str）、`formula`（可选，None 或非空 str）、`entry_timing`（必填，`尾盘` / `次日开盘`）、`signal_depends_on_close`（必填 bool）、`entry`（必填非空 list[非空 str]）、`exit`（必填 list[非空 str]，可为空表）、`stop_loss`（必填 list[非空 str]，可为空表）、`take_profit`（必填 mapping，键仅 `condition`（必填非空 str）与 `price`（可选 None/非空 str））、`take_profit_price`（可选 None/非空 str）、`stop_loss_price`（可选 None/非空 str）、`unevaluated_rules`（必填 list[非空 str]，可为空表）、`notes`（可选 str/None，默认 `""`）。
- 有效止盈挂单价表达式 = 顶层 `take_profit_price` 若给出，否则 `take_profit.price`；两处都给且字符串不同 → `ValueError` 点名两键。
- `formula` 非 None 时：绝对路径直接用；相对路径按 `PROJECT_ROOT / formula` 解析；文件必须存在并 `load_formula` 通过，且 `formula.entry_timing == spec.entry_timing`、`formula.signal_depends_on_close == spec.signal_depends_on_close`，任一不等 → `ValueError` 点名字段。
- 类型检查一律先 `isinstance`（bool 不接受当作 int/str）。

**表达式语言（受限）**：
- 允许 AST 节点：`Expression, BinOp(Add/Sub/Mult/Div), UnaryOp(USub/UAdd/Not/Invert), Compare(Gt/GtE/Lt/LtE/Eq/NotEq), Call(Name), Name, Constant(int/float/bool/str), List, Tuple, Load` 及对应运算符。其余（`Attribute`/`Subscript`/`Import`/`Lambda`/`IfExp`/`BoolOp`（and/or）/推导式等）→ `ValueError` 点名表达式。
- 列名仅 `ALLOWED_COLUMNS` 且在传入 `columns` 中存在；不支持的列名或缺失列 → `ValueError` 同时点名表达式与列名。
- 函数：`ma(x, n)`（`x.rolling(n, min_periods=n).mean()`）、`ema(x, n)`（`x.ewm(span=n, adjust=False).mean()`）、`shift(x, n)`（`n` 必须为 ≥0 整数，**负数拒绝**防未来函数）、`count(list_or_tuple_of_bool_series)`（逐行 True 个数，空列表 `ValueError`）、`abs(x)`、`min(a, b, ...)`/`max(a, b, ...)`（≥2 参数，逐元素）、`amplitude_target(n, mult)`（见下）。`n`/`mult` 必须为常量数值，非法 → `ValueError`。
- `amplitude_target(n, mult)`：按 spec 默认 11（窗口固定取前 n 个交易日，不含当日；基准不足 n 日 → NaN；`amp = (high - low) / prev_close`，`prev_close` 缺失/NaN 时用 `close.shift(1)`；窗口内 `vol_med = median(volume)`，保留 `volume <= mult * vol_med` 的日子，`base = median(保留日 amp)`，若全为放量日 → 退回全部 n 日 `median`；输出 `open * (1 + base)`）。缺 `volume` 列 → `ValueError` 点名表达式与 `volume`。
- 求值结果必须是 **bool dtype 的 Series**（数值/其他 → `ValueError` 点名表达式与实际 dtype）；求值抛出的异常包装为 `ValueError` 点名表达式与原因。

**`evaluate_signals` 规则**：
- 输入 `df` 需含 `date, open, high, low, close`（前复权价，索引任意），`volume`/`prev_close` 按表达式需要；`prev_close` 缺失时自动 `close.shift(1)`。按 `date` 升序、重置索引后工作（不改原 `df`）。
- `market` 提供时须含 `date, market_close`，按 `date` left merge 为 `market_close` 列；`breadth` 提供时须含 `date, up_count, limit_down_count`，left merge；缺列 → `ValueError` 点名。未提供且表达式引用该列 → 缺列报错。
- 收集全部表达式（`entry`、`exit`、`stop_loss`、`take_profit_condition`、有效止盈价表达式、`stop_loss_price`）。`warmup=None` 时推断 `effective_warmup` = 所有表达式 AST 的最大回看：`ma/ema(x,n)` 贡献 `lookback(x)+n`，`shift(x,k)` 贡献 `lookback(x)+k`，`amplitude_target(n,·)` 贡献 `n`，其余节点取子节点最大；`warmup` 显式给出须为 ≥0 int。
- **NaN 规则**：对每个表达式引用的每一列，检查 `iloc[effective_warmup:]` 是否存在 NaN；有 → `ValueError` 点名列名、首个缺失日期与表达式（预热期内 NaN 允许，比较按 False 处理）。`amplitude_target` 内部使用的 `open/high/low/volume` 与 `prev_close`（缺失时 `close.shift(1)`）同样校验列存在与 warmup 后无 NaN；数值结果列（`take_profit_price`/`stop_loss_price`）在 warmup 之后若出现 NaN → `ValueError` 点名表达式与首个日期。
- **状态机**：`position=False`，逐行：`not position` 时若 `entry` 全部表达式为 True → `position=True`；`position` 时若 `exit`/`stop_loss` 任一为 True 或 `take_profit_condition` 为 True → `position=False`；`signal = 1 if position else 0`（int 列，同日先判入场再判离场；入场触发当日 signal=1）。
- 输出：原列 + `signal`；若有效止盈价表达式存在则加 `take_profit_price` 列（float，数值表达式结果），若 `stop_loss_price` 存在则加 `stop_loss_price` 列；两者均不存在时**不加**这两个列。返回新 DataFrame。

- [ ] **Step 1: 写失败测试** — `tests/test_signal.py`：
  - `test_signal_spec_minimal_valid`：临时 JSON（无 formula）能加载，字段与 JSON 一致（含 `take_profit_condition`、有效 `take_profit_price`）。
  - `test_signal_spec_missing_key_raises`（参数化每个必填键）、`test_signal_spec_unknown_key_raises`、`test_signal_spec_bad_types_raise`（entry 非 list/空/元素非 str、非法 timing、flag 非 bool、take_profit 非 dict/缺 condition、unevaluated_rules 非 list）。
  - `test_signal_spec_formula_mismatch_raises`：临时公式（用 `formula.EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES` 与五字段非空构造，`validate_formula` 通过）分别改 `entry_timing` / `signal_depends_on_close` → `load_signal_spec` `ValueError` 点名字段；一致时通过。
  - `test_expression_rejects_unsafe_ast`（参数化 `__import__('os')`、`close.__class__`、`close[0]`、`(close > 1) and (close < 2)`、`lambda x: x`）：`ValueError`。
  - `test_expression_requires_boolean_series`：`close + 1`、`ma(close, 3)` → `ValueError` 点名表达式。
  - `test_expression_missing_column_names_both`：`foo > 1`、`close > 1` 但 columns 无 `close` → 消息含列名与表达式。
  - `test_expression_functions_semantics`：小序列断言 `ma`、`ema`、`shift`、`count([...])`、`abs`、`min/max` 的精确结果；`shift(close, -1)` 报错。
  - `test_amplitude_target_matches_default_formula`：合成 12 行数据手工算 7 日振幅中位数（含一个放量日被剔除、一个全放量日回退全部 7 日、前 7 行 NaN），断言 `amplitude_target(7, 1.5)` 数值。
  - `test_evaluate_signals_nan_after_warmup_raises_before_is_false`：`up_count` 在 warmup 后缺一日 → `ValueError` 含 `up_count` 与日期；仅 warmup 内 NaN → 不报错且条件按 False。
  - `test_evaluate_signals_state_machine`：简单 spec（entry `close > ma(close, 2)`、exit `close < ma(close, 2)`、take_profit condition `close < 0`、无价格表达式）；断言入场日 signal=1、持有期保持 1、离场日 0、空仓期 0；输入 df 未被修改；输出无 `take_profit_price`/`stop_loss_price` 列。
  - `test_evaluate_signals_merges_market_and_breadth`：用 `market_close`/`up_count`/`limit_down_count` 条件；不传 market/breadth → 缺列 `ValueError`。
  - `test_evaluate_signals_emits_price_columns`：spec 带止盈价与 `stop_loss_price` 表达式 → 两列存在且数值与表达式一致。
- [ ] **Step 2: 运行测试确认失败** — `python -m pytest -v -W error tests/test_signal.py`，Expected: FAIL（模块不存在）。
- [ ] **Step 3: 实现 `bubble/signal.py`** — 按上述规则；AST 校验与求值分离；`amplitude_target` 闭包绑定 `columns`。
- [ ] **Step 4: 运行测试确认通过** — `python -m pytest -v -W error tests/test_signal.py` → PASS；全量 `python -m pytest -q -W error tests/` 全绿无警告。
- [ ] **Step 5: 记录版本**。
