# Task 2 报告：Stage 4 stage v2 schema / 严格校验

- 状态：**完成（Task 2 范围 `439 passed`，`-W error` 无警告；与 Task 1 表达式测试合跑 `751 passed`）**。
- 依据：`docs/superpowers/plans/phase4-briefs/task-2-brief.md`、设计 §5、§7.1–§7.4、§16，以及 Lead 2026-12-21 对错误路径口径的裁定。
- 工作区：`C:\Users\July Workshop\Desktop\Target\Bubble V0.1`（非 git；未 `git init`/commit/push）。
- 本任务只新增/修改自有文件：
  - `bubble/stage4/schema.py`
  - `tests/test_stage4_schema.py`
  - `docs/superpowers/plans/phase4-briefs/task-2-report.md`
- 未修改 `bubble/stage4/expr.py`、`bubble/stage4/__init__.py`、`bubble/stage4/local_data.py` 或其它任务源码/测试/配置/`data/`/`stock data/`/ledger/设计/计划/其他 brief/报告。未写真实 `stages/generated/` 文件。

## 1. 交付物与公共接口

| 文件 | 内容 |
|---|---|
| `bubble/stage4/schema.py` | stage v2 严格 schema、`PriceRule`/`StageSpec` 不可变模型、`StageValidationError`、字典/文件加载与校验；无写盘/覆盖逻辑。 |
| `tests/test_stage4_schema.py` | 离线单测 439 项（参数化后计数；`pytest -q -W error`），全部用内存数据或 `tmp_path`，不联网、不读真实行情。 |
| `docs/superpowers/plans/phase4-briefs/task-2-report.md` | 本报告。 |

精确接口（已由单测用 `inspect.signature`/`dataclasses.fields` 锁定）：

```python
@dataclass(frozen=True)
class PriceRule:
    direction: str                  # "up" | "down"
    price: ParsedExpression

@dataclass(frozen=True)
class StageSpec:
    schema_version: int
    stage_id: str
    name: str
    description: str
    open_conditions: tuple[ParsedExpression, ...]
    buy_conditions: tuple[ParsedExpression, ...]
    stop_loss: tuple[ParsedExpression, ...]
    close_condition: PriceRule
    take_profit: PriceRule

class StageValidationError(ValueError):
    errors: tuple[dict[str, str], ...]   # 每条恰为 {"path": "...", "message": "..."}
    stage_id: str | None                # 额外便利属性：尽力从输入读出的原始 stage_id
    path: str | None                    # 额外便利属性：来源上下文（<memory>/文件路径）

def validate_stage_dict(data: Mapping[str, Any], *, path: str = "stage") -> list[dict[str, str]]
def load_stage_dict(data: Mapping[str, Any], *, path: str = "<memory>", expected_stage_id: str | None = None) -> StageSpec
def load_stage_file(path: str | Path) -> StageSpec
```

- 模块 `__all__` 恰为任务要求的 6 个公共名字。
- JSON 键到 `StageSpec` 字段：`open_condition` → `open_conditions`、`buy_condition` → `buy_conditions`；其余同名。三个条件列表均按 JSON 顺序成为 tuple；`PriceRule.direction` 保留 `"up"/"down"`。
- `load_stage_dict` 的 `data`/`path`/`expected_stage_id` 与 `validate_stage_dict` 的 `data`/`path` 均按签名（`path`/`expected_stage_id` 为 keyword-only）；`load_stage_file(path)` 为普通位置参数。
- 额外便利属性（`stage_id`/`path`/`source`）不影响 `.errors` 结构；`StageValidationError` 可直接用 `StageValidationError(errors)` 构造（`stage_id`/`path` 可选）。

## 2. 错误路径规则（Lead 2026-12-21 裁定，已锁定）

`.errors[].path` **始终是可直接用于修改 JSON 的相对路径**，不是文件路径：

| 错误位置 | `.errors[].path` 示例 |
|---|---|
| 顶层字段/缺顶层键/未知顶层键 | `name`、`close_condition`、`schema_version`、`entry_timing` |
| 条件列表字段整体（类型错/空列表） | `open_condition`、`buy_condition`、`stop_loss` |
| 条件列表元素 | `open_condition[0]`、`buy_condition[1]`、`stop_loss[2]` |
| 价格规则嵌套字段 | `close_condition.direction`、`close_condition.price`、`take_profit.direction`、`take_profit.price` |
| 价格规则未知键 | `close_condition.extra`、`take_profit.note` |
| 整个对象/文件级根错误 | `$`（非 Mapping 输入、非法 JSON、非对象 JSON、错误扩展名、非法 UTF-8、NaN/Infinity 常量、JSON 嵌套过深） |

- 传入 expr 的 `path` 也是上述**相对**路径（如 `buy_condition[1]`、`take_profit.price`），因此 expr 的 `ValueError` 消息自带相对字段路径；`ParsedExpression` 在 `evaluate` 运行时出错也会带出该相对路径（不混入 `<memory>`/文件路径）。
- `path` 参数（`validate_stage_dict` 默认 `"stage"`；`load_stage_dict` 默认 `"<memory>"`；`load_stage_file` 为传入的文件路径字符串）**只作为来源上下文进入 `str(exc)`**，绝不拼进 `.errors[].path`。`load_stage_file` 使用调用方传入的路径原样作为上下文（相对路径就保持相对）。
- `validate_stage_dict` 不抛异常，无 `str(exc)`，故其 `path` 仅为接口对称保留；更改 `path` 不改变返回的 `errors`（有测试锁定）。`load_stage_dict` 的 `path` 进入 `str(exc)` 头和 `exc.path`。
- `StageValidationError.__str__` 格式（固定、可读、可直接打印）：

```text
Stage v2 校验失败（2 项错误；stage_id='ma_cross_volume'；来源=<memory>）：
- name: name 不能为空或仅空白；...
- buy_condition[0]: 表达式 'entry_price > 0'（条件表达式） 第 1 行第 1 列：列 'entry_price' 仅允许在 stop_loss 表达式中使用，...
```

  - 有可读的非空字符串 `stage_id` 时才输出 `stage_id='...'`；有来源上下文时才输出 `来源=...`；直接构造且两者都无时仅 `Stage v2 校验失败（N 项错误）：`。
  - 逐条行首为 `- {path}: {message}`；expr 消息开头重复的 `"{path}: "` 前缀在 `str(exc)` 中会去重，但 `errors[].message` **保留 expr 完整原文**（含相对路径、表达式 repr、1 基行列/原因/允许集合），既便于 Skill 直接定位，也便于程序单条展示。
  - 设计 §5.3 的“错误消息含 stage_id（若可读）”由整个异常文本承担（`str(exc)` 头）；每条 `errors[].message` 不重复塞 stage_id，保持错误路径/原因干净。Task 6 的 `--json` 可自行输出 `stage_id`（`exc.stage_id` 或输入读取）。
- 每个错误项恰为普通 `dict`、恰两键 `path`/`message`，值均为非空 `str`；可直接 `json.dumps(..., ensure_ascii=False, allow_nan=False)`。
- 错误顺序确定：① JSON 重复键错误（按遍历顺序；见 §4.4）；② 顶层未知键（按输入顺序）；③ 顶层缺键（规范顺序）；④ 字段校验按规范顺序：`schema_version, stage_id, name, description, open_condition, buy_condition, stop_loss, close_condition, take_profit`；列表内按下标升序；每个价格规则内：未知键 → `direction` → `price`。错误尽量全部累积（有错时绝不构造 `StageSpec`）。

## 3. 校验规则（实现口径）

### 3.1 顶层与标量字段

- 顶层键**恰好**为 `schema_version, stage_id, name, description（可选）, open_condition, buy_condition, stop_loss, close_condition, take_profit`；未知键（含 `entry_timing`/`exit_timing`/`signal_depends_on_close`/`data_dependencies`/`timing`/`open_conditions` 等）逐个报错，缺必填键逐个报错；`description` 缺失 → `""`。未知键错误消息含全部允许键；缺键错误消息含 key、`缺少` 与允许键。
- `schema_version`：必须 `isinstance(int)` 且非 bool 且 `== 1`；`True/False` 明确提示 “bool 不算 int”；`1.0`、`"1"`、`None`、`[]`、`{}`、`NaN/Inf`、`0/2/-1` 均拒；错误 path `schema_version`。
- `stage_id`：必须 `str` 且 `re.fullmatch(r"[a-z][a-z0-9_]{1,63}", value)`（等价于 `^[a-z][a-z0-9_]{1,63}$` 的整串匹配；因此**总长 2–64**，`a` 非法，`"ab\n"` 也非法，`"ab__c"`/全下划线后缀合法）。非 str 单独提示类型；regex 错误消息含模式原文、`小写`、`2–64` 与 `格式非法`。
- `name`：非 str 报类型；空/纯空白（`""`、空格、`\t`、`\n` 组合）报 `不能为空或仅空白`；`len > 100` 报长度；1..100 合法并**原样保留**（不 strip，`" 名字 "` 合法且保留，已测试）。
- `description`：缺失 → `""`；非 str 报类型；`len > 2000` 报长度；`""`、纯空格、换行、2000 字符、Unicode/emoji 均合法并保留（不 strip）。
- 顶层非 `Mapping`：`validate_stage_dict` 归入单条 `path="$"` 错误（不抛）；`load_stage_dict` 抛 `StageValidationError`，`exc.stage_id is None`，`exc.path == path`（默认 `<memory>`）。`MappingProxyType` 等 `Mapping` 可用（顶层与价格规则均测）。
- 未知顶层非字符串键（仅内存 Mapping 可能，如 `7`）：path 为 `str(key)`（如 `"7"`），消息用 `repr` 点名，不崩溃。

### 3.2 三个条件列表（`open_condition` / `buy_condition` / `stop_loss`）

- 必须是 JSON 数组（`list` 严格；str/tuple/dict/None/数字/bool 均拒，消息含 `非空 list[str]` 与类型）；空列表单条错误 path 为字段名，消息含 `不能为空`、`list[str]`、`非空` 与“至少一条表达式”。
- 元素必须逐个为 `str`；非 str（数字/None/bool/嵌套 list/dict）在 `field[i]` 报错，消息含 `表达式字符串`、`str`、类型；不调用 expr 解析非 str 元素。
- str 元素交给 expr：`open_condition`/`buy_condition` → `parse_entry_condition`；`stop_loss` → `parse_stop_loss`（额外允许 `entry_price`/`holding_days`）。空白/空串、语法错误、非 bool 顶层、链式比较、缺括号/非布尔操作数、`and/or/not`、未知列/函数、属性/下标/lambda/容器等安全拒绝，`entry_price`/`holding_days` 在 open/buy 的权限拒绝，全部由 expr 报错并保留在 `field[i]` path 与消息中（含表达式 `repr`、1 基行列、原因、允许集合）。
- 每个列表元素独立解析，错误按 `field[i]` 累积；同一列表可同时报多个下标；三个列表之间也继续累积。`expr` 的 `ValueError` 被转为错误项，不让 `validate_stage_dict` 抛出。
- 合法常量布尔条件（`1 == 1`、`True`、`False`）允许（expr 已支持）；`stop_loss` 的 `entry_price`/`holding_days` 解析元数据（`required_columns`）已测。

### 3.3 `close_condition` / `take_profit` 价格规则

- 必须是 `Mapping`（JSON 对象；list/str/数字/bool/None 拒）；消息含 `JSON 对象`、`Mapping`、`direction`、`price` 与实际类型。
- 嵌套键必须恰好为 `direction, price`：未知键逐个报 `{field}.{key}`（消息含 `未知`、字段名、额外键名、`direction`/`price`）；缺键报 `{field}.direction` / `{field}.price`（消息含 `缺少` 与允许值/允许列提示），两者都缺报两条；未知键不阻止继续校验已知字段。
- `direction`：非 str（None/数字/bool/list/dict）报 `{field}.direction` 消息含 `字符串`、允许值、实际类型；`close_condition` 只允许 `"up"`/`"down"`（大小写敏感，`"UP"`/`"Down"`/`"up "`/`""`/`"sideways"` 拒）；`take_profit` 只允许 `"up"`（`"down"/"UP"/"sideways"/...` 拒，消息明确 `只允许 'up'`、`止盈只能向上触发`）。`take_profit.direction="down"` 单独报一条 `take_profit.direction`，不误报 price。
- `price`：非 str（数字/None/bool/list/dict/bytes）报 `{field}.price`，消息含 `价格表达式字符串`/`str`/实际类型；str 交给 `parse_price(expr, path="{field}.price")`：空/空白、语法错误、禁列（`close/high/low/volume/amount/market_close/up_count/limit_down_count/holding_days` 等）、禁函数（全部白名单函数含 `abs/ma`）、比较/布尔/条件表达式、属性/下标/安全逃逸均拒，错误 path 精确到 `{field}.price`，消息保留表达式 repr 与 `entry_price、open、prev_close` 允许集合。
- 合法 price 例子均测：`entry_price`、`open + 0.20`、`(entry_price + open) * 2 - prev_close / 4`、`-entry_price + 20`、`entry_price * 1.10`、`0.5 + 1`（lookback/required_columns 元数据按 expr 结果验证；`prev_close` lookback=1）。
- 两个价格规则与其它字段/彼此之间错误全部累积；`close_condition` 与 `take_profit` 的未知键测试均覆盖。

### 3.4 累积、结构与不变量

- 全字段坏样本（11 个错误）锁定规范顺序与 path；`load_stage_dict` 抛出的 `exc.errors` 与 `validate_stage_dict` 返回值逐项相等。
- `validate_stage_dict` 对合法样本返回 `[]`；对校验错误从不抛；`load_stage_dict` 仅在 `errors` 非空时抛 `StageValidationError`（`isinstance(..., ValueError)` 为真），否则返回 `StageSpec`。
- `StageSpec`/`PriceRule` 为 frozen dataclass；`StageSpec` 字段严格 9 个、`PriceRule` 严格 2 个且顺序/名称与接口一致；赋值抛 `FrozenInstanceError`。
- 返回的 tuple/PriceRule 与入参不共享可变容器：加载后改入参 list/嵌套 dict 不影响已加载 `StageSpec`；校验/加载不修改入参（成功与失败均测，`deepcopy` 对比）。
- 不写盘、不创建目录：内存校验/加载在 `chdir(tmp_path)` 后目录仍为空；文件加载（成功/失败）前后 `tmp_path` 文件集合与字节完全不变。
- 不调用 `eval`/`exec`：monkeypatch `builtins.eval`/`builtins.exec` 为抛错函数后，合法/非法内存校验、失败加载、成功文件加载、`_all_bad_data` 文件校验均通过；`__import__('os').system(...)`、`open(...).write(...)`、`(lambda: True)()`、`eval('1+1')`、`open.__class__` 等恶意表达式全部只产生校验错误且无副作用文件；另静态断言 `bubble/stage4/schema.py` 源码不含 `eval(`/`exec(` 调用。不执行任何表达式（只调用 expr 的 AST 解析/编译）。

## 4. `load_stage_file` 的读取、JSON 与文件名规则

### 4.1 路径与扩展名

- `path` 接受 `str` 或 `Path`；其他类型抛 `ValueError`（消息含类型）。
- **先**检查文件名是否以 `.stage.json` 结尾（区分大小写、必须在末尾）：`foo.json`、`foo.stage`、`foo.stage.json.bak`、`foo.stage.JSON`、`foo.STAGE.json`、`foo.txt`、`foo.stage.json5` 均拒；错误 path 为 `$`，消息含 `.stage.json`、实际文件名、`<stage_id>.stage.json` 与上下文路径；**不读取**错误后缀文件（测试用合法 JSON 内容确认未被读取/改写；不存在但后缀错误也先报后缀错）。
- 后缀正确但文件不存在 → 原生 `FileNotFoundError`（`OSError` 不吞）；其他不可读 `OSError`（权限/目录等）原样抛出。错误扩展名优先于存在性检查（有测试）。
- 空字符串路径 → 错误后缀校验错误（`StageValidationError`）；非 str/Path → `ValueError`。文件读取只读、不改 mtime/内容（测试验证内容与目录快照）。

### 4.2 读取与 JSON

- 用 `Path.read_text(encoding="utf-8-sig")`：接受标准 UTF-8 与可选 UTF-8 BOM（Windows 友好扩展），中文/emoji 保留；非法 UTF-8 字节 → `StageValidationError`（path `$`，消息含 `UTF-8`、`JSON`，`stage_id is None`）。
- 用 `json.loads(..., object_pairs_hook=_JSONObjectPairs, parse_constant=_reject_json_constant)` 严格解析：
  - 语法错误（含空文件、截断）→ `StageValidationError`（path `$`，消息 `不是合法 JSON：{msg}（第 N 行第 M 列）`；`exc.path == 文件路径`；`str(exc)` 含来源路径）；
  - 顶层 JSON 非对象（`[]`、字符串、数字、`null`、`true`）→ `StageValidationError`（path `$`，消息 `stage 必须是 JSON 对象（Mapping）...`，`exc.stage_id is None`）；
  - 文本中 `NaN`/`Infinity`/`-Infinity` 常量（标准 JSON 不允许，Python 默认会接受）→ 解析阶段拒绝：path `$`，消息 `不是合法 JSON：JSON 不允许非有限常量 'NaN'（allow_nan=False；...）`；有测试逐 token；
  - JSON 嵌套层级过深 `RecursionError` → 包装为 `StageValidationError`（path `$`）。
- 尾部换行/空白合法；BOM + Unicode + 尾随空白组合已测。

### 4.3 文件名 ↔ `stage_id`

- 文件名去掉末尾 `.stage.json` 得到 `filename_stage_id`，必须等于 JSON `stage_id`。不一致 → 追加一条 path=`stage_id` 的错误，消息形如：

  `stage_id 'ma_cross_volume' 与文件名要求的 'other' 不一致；文件名必须恰为 '<stage_id>.stage.json'（即 other.stage.json）`

  同时其它字段错误继续累积（如 `name`、`buy_condition[0]`）；`exc.stage_id` 为实际读到的 stage_id，`str(exc)` 头含它和文件路径上下文。
- 仅当 JSON `stage_id` 是非空字符串且与文件名 stem 不同时追加该错误：`stage_id` 缺失/非 str 时只报缺键/类型错误，不叠加无意义 mismatch（有测试）；`stage_id` 格式非法但与文件名相同（如 `Bad.stage.json` + `"Bad"`）只报 regex 错误；格式非法且与文件名不同（`Bad` in `good.stage.json`）则 regex 错误 + 文件名错误都报（同一 path `stage_id` 两条，保留两种原因；有测试）。
- 文件名有额外点：stem 取完整前缀（`foo.bar.stage.json` → `foo.bar`；`alpha.extra.stage.json` → `alpha.extra`），据此比较；`foo.bar` 自身 regex 非法，所以前者只报格式错，后者（实际 `alpha`）报 mismatch。
- 相对路径上下文保持调用方原样（`chdir` 后 `load_stage_file("other.stage.json")` 的 `exc.path == "other.stage.json"`，`str(exc)` 含 `来源=other.stage.json`，`.errors[].path` 仍为 `stage_id`）。

### 4.4 重复键与未知键

- 用 `object_pairs_hook` 保留原始键值对并递归转换，检测**任意层级**重复键：顶层（如重复 `name`）、价格规则（如 `take_profit.price` 重复）、数组内对象/未知对象内重复均能在解析后按其相对字段路径报错（path 如 `name`、`take_profit.price`；消息含 `重复键`、键名、`只能出现一次`）。JSON 中数组仍为普通 list，对象标记为 `_JSONObjectPairs` 后再递归转换，无歧义。
- 重复键按标准 JSON 语义**后者覆盖前者**，随后照常做字段校验；重复错误先于字段错误累积。测试覆盖：重复 `name` 但后者合法（只剩重复错）；重复 `take_profit.price` 后者合法（只剩重复错）；重复 `name` 后者 `""`（重复 + name 空两条同 path）；重复 `name` + `schema_version=2`（重复错 + schema 错，不掩盖其他字段）。
- 未知键不吞掉：顶层未知键与缺键同时累积；价格规则内未知键与非法 `direction`/`price` 同时累积。未知键的值本身不参与字段校验（重复键除外，重复键检测发生在 JSON 结构层，包括未知对象内部）。
- 注：`validate_stage_dict` 接受 Python `Mapping`，普通 dict 不能表达重复键，因此重复键仅在 `load_stage_file` 的 JSON 解析路径可检出；`load_stage_dict` 的入参若来自自定义 Mapping 的重复 `items()` 不会另行检测（Python 映射语义下键唯一）。

## 5. TDD 与测试证据

### 5.1 红 → 绿

1. **先写测试** `tests/test_stage4_schema.py`（未先写实现）。
2. **RED**：运行

   ```powershell
   & 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error tests/test_stage4_schema.py
   ```

   得到 collection error：`ModuleNotFoundError: No module named 'bubble.stage4.schema'`（1 error，0 passed），确认测试因功能缺失而非拼写/环境问题失败。
3. **GREEN 迭代**：实现 `bubble/stage4/schema.py` 后首轮运行得到 `437 passed, 2 failed`。两处均为**测试自身期望错误**，未改实现逻辑：
   - `ab__c` 被误列入非法 stage_id（按正则 `[a-z0-9_]` 实际合法）→ 移入合法边界组；
   - `test_load_stage_file_error_does_not_write_or_modify_files` 中合法样本文件 `good.stage.json` 与 `stage_id="ma_cross_volume"` 不匹配（测试夹具错误）→ 改用默认 `ma_cross_volume.stage.json`，坏样本仍为 `bad.stage.json`。
4. 修正后：`439 passed in 1.16s`（首次全绿）；最终复跑 `439 passed in 1.08s`；`--collect-only`：`439 tests collected`。
5. 与 Task 1 表达式套件合跑：

   ```powershell
   & 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error tests/test_stage4_schema.py tests/test_stage4_expr.py
   ```

   输出：`751 passed in 3.05s`（439 + 312，无警告）。
6. `python -m py_compile bubble/stage4/schema.py tests/test_stage4_schema.py` 退出码 0；`-W error` 下无警告。

### 5.2 覆盖清单（439 项）

- **公共接口/模型**：`__all__` 精确；三个函数签名/默认值/参数种类；dataclass 字段顺序/冻结；`StageValidationError` 为 `ValueError`、`.errors` tuple、直接构造归一化、`str` 头/去重/无 stage_id 情形。
- **合法/roundtrip**：设计 §5.2 风格完整样本；全部字段/表达式元数据（source/kind/lookback/required_columns）；`description` 缺省/空；64 字符 stage_id、100 字符 name、2000 字符 description、Unicode/emoji/前后空格；最小边界（2 字符 id、1 条条件、`1 == 1`/`True`/`False` 常量）；`MappingProxyType`；入参不改/不共享；表达式运行时错误带相对 schema 路径；`stop_loss` 允许两持仓变量。
- **顶层键**：8 个必填键逐一缺失（path 精确）；8 个常见未知/遗留键（含 timing/数据依赖/复数键）；未知+缺失累积；非字符串键；顶层错误不阻断字段校验；非 Mapping 参数化（validate 返回 `$` 不抛、load 抛且上下文正确）；缺失 description 非错。
- **schema_version**：`0/2/-1/1.0/2.0/"1"/"1.0"/None/[]/{}/[1]`、`True/False`（明确 bool 提示）、非有限 float；单错不阻断 name 错误。
- **stage_id/expected**：2/64 字符边界、下划线、合法样例；18 个非法字符串（空、1 字符、大写、数字/下划线开头、连字符、空格、点、斜杠、换行、tab、65 字符、中文、重音、`$`）；7 种非 str；合法/不匹配 expected；不匹配+字段错误累积；匹配不掩盖其他错误；非 str stage_id 不叠加 mismatch；自定义 `path` 不影响相对 path。
- **name/description**：合法/空白/超长/非 str/非有限；边界 100/101、2000/2001；原样保留；类型清单。
- **条件列表**：三字段 × 7 种错误类型；三字段空列表；三字段 × 6 种非 str 元素；三字段 × 3 种空白；三字段 × 3 种语法错误；三字段 × 4 种非 bool 顶层；三字段链式比较；open/buy × entry_price/holding_days 权限（3 表达式 × 2 字段）；三字段下标精确；三字段未知列允许集合；安全/括号（`&` 缺括号、`and`、属性、下标、lambda）；stop_loss 专用 parser；跨列表/跨下标 4 错累积。
- **close/take_profit**：close up/down；6 种合法 price 元数据；take_profit 仅 up；close/take 非法 direction 字符串各 6-7 种；direction 非 str × 6；规则非 Mapping × 7 × 2；缺两键；单缺键 × 4；未知键 × 4 × 2；未知+方向+price 累积；未知键不掩盖；price 非 str × 7 × 2；空白 price × 3 × 2；语法错 × 4 × 2；禁列 11 种 × 2；禁函数 6 种 × 2；比较 3 种 × 2；布尔/条件 4 种；跨字段 6 错累积。
- **累积/结构**：11 错全字段样本顺序/path/消息；纯 dict/JSON 可序列化；validate 与 load 的 errors 相等；`str(exc)` 含 stage_id/上下文/全部 path、去重；无/非法/缺失 stage_id 情形；单错精确结构；9 组可操作消息（bool/正则/空白/长度/空列表/权限/方向/止盈/函数允许集合）。
- **文件合法读取**：roundtrip、Path/str、UTF-8 BOM+Unicode+尾随空白、description 缺省、边界值、中文文件名 mismatch（Path/str 上下文）、最小文件、`tmp_path` 相对路径上下文。
- **文件路径/JSON/编码错误**：7 种错误后缀；错误后缀先于存在性；正确后缀但缺失 → `FileNotFoundError`；空路径/非 str 路径；截断 JSON；空文件；6 种非对象 JSON；3 种 NaN/Infinity 常量；非法 UTF-8。
- **文件名/stage_id**：mismatch 单错、mismatch 与字段错误累积、坏 id 但文件名相同（只 regex 错）、坏 id + mismatch 两错、缺/非 str 不叠加 mismatch、额外点 stem、相对路径上下文、双扩展名 mismatch。
- **重复键**：顶层重复（合法后者）；嵌套 `take_profit.price` 重复；重复+非法后者累积；重复不掩盖 schema 错误；未知键（同层嵌套）。
- **无副作用/安全**：文件加载成功/失败不改文件不增文件；内存校验/加载不写盘；`eval/exec` monkeypatch + 恶意表达式 5 处；恶意条件 5 处无 pwn 文件；源码无 `eval(`/`exec(`。

### 5.3 全量快照

任务收尾时并行任务仍在中途，以下仅作透明快照（非本任务验收门；按 Lead “其它任务编辑不相交文件，忽略无关失败”）：

- 首次全量 `pytest -q -W error tests`：**`100 failed, 2719 passed in 61.82s`**。
- 随即 `pytest -q -W error --lf --tb=no tests` 复跑上次失败集：**`77 failed, 23 passed in 5.32s`**；失败按文件分组为：`tests/test_risk_paper.py` 42、`tests/test_paper_cli.py` 31、`tests/test_household.py` 3、`tests/test_paper_replay.py` 1（并行旧 Stage 1/2 收盘成交迁移相关套件及 household；均不在本任务文件范围，未触碰）。
- 当前已存在的 Stage 4 测试一起运行：

  ```powershell
  & 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error tests/test_stage4_schema.py tests/test_stage4_expr.py tests/test_stage4_local_data.py tests/test_stage4_metrics.py tests/test_stage4_etf.py
  ```

  输出 **`1005 passed in 3.26s`**（`-W error`）。`tests/test_stage4_cli.py`/simulator 相关文件在本次快照时尚未出现，不在该合跑范围。

- 本任务自有套件单独运行：`439 passed`（最终复跑 `439 passed in 1.08s`）；与 `tests/test_stage4_expr.py` 合跑：`751 passed in 3.05s`。
- 任务收尾时 `test_risk_paper`/`test_paper_cli`/`test_household`/`test_paper_replay` 的失败不属于 Task 2 交付范围；本任务未改这些测试/源码，也未通过修改它们来求绿。

## 6. 下游约定与需 Lead/下游知悉的决策

1. **错误 path 最终口径**：按 Lead 2026-12-21 指示，`.errors[].path` 相对 JSON（`buy_condition[1]`、`close_condition.price`、缺顶层键直接 `close_condition`、根错误 `$`）。原任务文字中的 `path` 参数不再作为 path 前缀；`path` 只进 `str(exc)` 的 `来源=...` 与 `exc.path`（`exc.source` 同值）。`validate_stage_dict(..., path=...)` 不改变返回的 `.errors`。
2. **Task 5（simulator）**：`load_stage_file`/`load_stage_dict` 返回的 `StageSpec` 字段为 `open_conditions`/`buy_conditions`（JSON 是单数 `open_condition`/`buy_condition`）；`stop_loss` 同名；`close_condition`/`take_profit` 为 `PriceRule`；所有 expr 已解析，直接 `evaluate`。`ParsedExpression` 的运行时错误 path 为相对字段路径（如 `buy_condition[0]`、`close_condition.price`）；`path` 上下文不会混入。`description` 恒为 `str`（缺省 `""`）。`schema_version` 恒为 `1`。解析阶段不校验数据列是否存在（列/函数权限与语法才在 schema；数据缺失由数据层/求值层硬失败）。
3. **Task 6（CLI/report）**：`--json` 可直接输出 `{"ok": bool, "stage_id": ..., "errors": list(exc.errors), ...}`；`exc.errors` 的 tuple 可 JSON 序列化，每个元素恰 `path`/`message`；`exc.stage_id` 为尽力读取的原始 id（缺失/非 str/空串时为 `None`）；`exc.path` 为文件路径/来源上下文；`str(exc)` 可直接 stderr 打印。要输出稳定 stage_id 时，对无效 stage_id 建议取 `exc.stage_id` 或自行从原始 JSON 读取；`validate` 成功用 `spec.stage_id`。错误扩展名/非法 JSON 的 `errors[0].path` 为 `$`。Task 6 负责“打印时加 stage 文件路径”（`str(exc)` 已带 `来源=`）。
4. **Task 7（Skill）**：校验循环可直接按 `.errors[].path` 改 JSON：顶层字段加键/改名，列表元素定位 `buy_condition[1]`，嵌套 `take_profit.price`；根错误 `$` 表示文件/对象级（后缀、JSON、非对象、编码）。`path` 参数/错误对象不包含文件路径；Skill 面向用户时应显示完整 stage 文件路径。设计 §5 五条件必填非空、无 timing/数据依赖字段、表达式无任意代码均被强制。
5. **决策性收紧/放宽（均有测试锁定）**：
   - `name` 额外拒绝纯空白（仍原样保留非空名字，不 strip）；`description` 不 strip、纯空白合法。
   - `stage_id` 用 `fullmatch`，因此 `"ab\n"` 被拒（按 `^...$` 的 Python `$` 语义会放过尾随换行；本实现取整串匹配的严格解释）；总长 2–64（regex 原样，1 字符非法）。
   - 条件列表严格要求 JSON 数组（`list`），元组/其它序列拒；价格规则/顶层接受任何 `Mapping`（不限于 `dict`）。
   - 未知键 + 缺失键同时报；非法 regex 的 stage_id 若与文件名/期望不同会同时报 regex 与不一致两条（同一 path `stage_id`）；`stage_id` 缺失/非 str 只报缺键/类型，不叠加 mismatch。
   - 重复 JSON 键同时报错且后者覆盖继续校验；重复错误排在字段错误之前。
   - UTF-8 BOM 接受（`utf-8-sig`）；`path` 仅接受 `str`/`Path`（其他 PathLike 未特意支持，其他类型 `ValueError`）；`path=""` 报后缀错误。
   - 文件不存在/不可读保留原生 `OSError`（未包 `StageValidationError`），因为非“校验/JSON”错误；Task 6 需分别捕获 `StageValidationError` 与 `OSError`。
   - `StageValidationError` 额外带 `stage_id`/`path`/`source`；`errors` 保持恰好两键，不塞 stage_id/来源；stage_id 仅在 `str(exc)` 头中体现（若可读）。
   - JSON 字面 `NaN`/`Infinity`/`-Infinity` 在解析阶段拒绝；标准数字溢出（如 `1e999`）由 Python `json` 解析为 `float('inf')`，不会静默进入 `StageSpec`——落在 `schema_version` 报非 int，落在 `name`/`description`/列表元素/`direction`/`price` 报类型错误（未知键本就被拒）。schema 无浮点业务字段，因此无其它数值可接收非有限值。
6. **范围外/限制**：不实现 `save`/覆盖保护/路径规范化/`validate_stage_file`（接口只给 `load_stage_file`）；不检查 JSON 文件大小/表达式长度上限（expr 自身有窗口上限、AST 白名单；schema 未另设文本长度上限，仅 name/description 有）；不检查 stage_id 是否与已有文件/已有 stage 重复（保存时 CLI 另定）；不检查目录位置是否 `stages/generated/`；不校验表达式实际引用的数据列是否存在（权限/语法由 expr，数据可用性由数据层）；不执行求值。
7. **未发现待 Lead 阻断的问题**。唯一跨任务协调点是相对路径口径，已按 Lead 指示落地并测试；Task 6/7 请按 §6 使用 `errors[].path` 相对值、`$` 根值与 `str(exc)` 上下文。

## 7. 复现命令

```powershell
& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error tests/test_stage4_schema.py
& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error tests/test_stage4_schema.py tests/test_stage4_expr.py
& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m py_compile bubble/stage4/schema.py tests/test_stage4_schema.py
```

最近结果：`439 passed in 1.08s`；合跑 `751 passed in 3.05s`；`py_compile` 退出码 0。
