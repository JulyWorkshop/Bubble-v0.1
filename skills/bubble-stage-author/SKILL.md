---
name: bubble-stage-author
version: 1.2.0
display_name: Bubble Stage 4 构思助手
display_name_en: Bubble Stage Author
description: Use when a user wants to turn a trading idea into a standalone Bubble Stage 4 stage v2 JSON file for manual import into the Bubble exe (or to revise a stage file or fix exe validation errors). The output is a `.stage.json` artifact only; do not require a project folder or write into stages/generated. For safe-expression stage authoring only; not engine code, legacy formula JSON, or promising returns.
description_zh: 当用户想把交易想法生成 Bubble Stage 4 的独立 stage v2 JSON 文件、供人工导入 Bubble exe（或修改 stage 文件、按 errors[].path 修复 exe 导入校验错误）时使用；只交付 .stage.json 文件，不要求项目文件夹、不直接写入 stages/generated、不改引擎、不承诺收益。
description_en: Use when a user wants a standalone Bubble Stage 4 stage v2 JSON file for manual import into the Bubble exe, or to revise a stage file or fix import validation errors; deliver the .stage.json artifact only, never require a project folder, and never modify engine code or promise returns.
---

# Bubble Stage 4 构思助手：把交易想法写成 stage v2

> **Bubble v0.1 导入格式更新（2026-12-24）**：v0.1 exe 只接受 **`schema_version: 2`**，并在顶层必填 **`scenarios`**（非空数组，只允许 `"bull"` / `"oscillation"` / `"bear"`，不能写 `"insufficient"`）。生成新 stage 时请一律输出 v2，并先问用户“这个策略适用于牛市 / 震荡市 / 熊市中的哪些场景？”。旧 v1 文件要导入 v0.1 时，需补 `"schema_version": 2` 与 `"scenarios": ["bull"]`（按用户选择）；本文件下方旧示例以此为准。`open_condition` 仍保留，Scenario 是独立的顶层前提，两者都要满足。短线/中线/长线、验证状态、人工特批仍由 exe 侧车管理，不写 JSON。

## 核心原则

你只做一件事：**把用户的交易想法访谈、翻译并生成为一个独立、可导入的 stage v2 JSON 文件，交给用户人工导入 Bubble exe**。JSON 的最终校验与放入合适目录由 exe/导入程序完成；**你不负责查找项目文件夹、不负责放置文件，也不因为找不到文件夹而停下**。规则由程序和 schema 执行，**不写任意 Python/JS/Shell，不接 API/TuShare/网络，不承诺收益，不宣称 K 线形态有效**。

- 静态校验通过 ≠ 策略有效 ≠ 能赚钱。回测只是历史样本内模拟。
- **机器优先**：`name` / `description` 是给未来预览界面看的元信息，规则真源只有机器字段。exe/预览界面由后续产品负责；本 Skill 不生成 exe。
- 只产出独立 stage JSON 文件；**不改** `bubble/`、测试、配置、数据或别人的 stage。示例仅用于演示，**不是推荐**。

## 何时使用 / 不适用

**使用**：用户说“我有个买卖想法，帮我做成 Bubble 策略/公式/stage”“把均线金叉放量写成机器可执行规则”“生成一个可以导入 exe 的 stage JSON 文件”“这个 stage 导入提示错误，帮我改”“修改这个 `.stage.json` 文件”。

**不适用**：

- 修改引擎、验证器、回测/实盘代码或测试（这是开发任务，不是本 Skill）。
- 旧的人读公式/旧 `stage` 七字段 JSON（如 `stages/尾盘绝技.json`）；那套是历史产物，见 `docs/rule-corrections.md`，不要当新模板。
- 指定“次日开盘/盘中买入/尾盘买入”等成交时点：Stage 4 引擎固定规则，见下文“引擎语义”。
- 用户要 MACD、KDJ、BOLL、分时、基本面、分批止盈、做空/杠杆等 v1 不支持的内容：明确说明不支持，**不要偷偷近似**。
- 把 ETF 当成 stage；ETF 是独立的 `etf-backtest` 买入持有对比，不套 stage。

## 交付方式（必须遵守）

- **交付物 = 一个独立的 `stage.json` 文件**：文件名为 `<stage_id>.stage.json`，UTF-8 严格 JSON。把它作为可下载/可保存的文件附件交付给用户（当前环境可写文件时写到当前工作目录或 WorkBuddy 输出文件位置；不能写文件时在回复中给出完整 JSON 代码块并标明文件名）。**不要写入 `stages/generated/` 或任何项目目录。**
- **不需要项目文件夹**：用户会把 AI 生成的文件**人工导入 Bubble exe**，由 exe 做最终校验并把 JSON 放到合适的位置。**不要查找/询问 Bubble 项目根目录、目标文件夹、`stages/generated/`；不要因为“找不到项目文件夹”而停止、反复追问或只给操作步骤。** 只有用户主动指定保存目录时，才按该目录保存；否则用当前工作目录/WorkBuddy 输出文件/回复附件即可。
- **自检是你的责任**：按本文件 + `references/stage-v2-reference.md` 的 schema、DSL、引擎语义逐条自检 JSON（尤其五条件、括号、列/函数白名单、price 只能 entry_price/open/prev_close、文件名与 `stage_id` 一致）。交付时说明“已按 Skill 规则自检；exe 导入时会做最终校验”。
- **项目校验是可选增强，不是前提**：仅当当前环境恰好能运行 `python -m bubble.stage4 validate <文件> --json` 时，可额外跑一次并把真实结果告诉用户；若找不到项目/解释器/依赖，**不要继续找**，直接交付已自检的文件，明确“未运行项目校验器，最终以 exe 导入校验为准”。绝不能声称未运行的校验已通过。
- 本 Skill 不包含引擎/数据/测试，也不运行 exe；**不要修改** `bubble/`、测试、配置、数据或别人的 stage。`references/` 已随包提供；项目内 `docs/stage4-runbook.md` 仅在可用时作为补充阅读，不是交付前提。

## 工作流程（按顺序做）

### 1. 访谈：先把五类条件问清楚

先用自然语言复述想法并逐项确认；用户没说的提出**明确假设**请其确认。最少收集：

| 要问的 | 对应字段 | 示例问法 |
|---|---|---|
| 什么时候才允许开仓（大盘/指数/广度等环境前提）？ | `open_condition` | “大盘站上 20 日线是否才开？没有市场前提的话我会写 `1 == 1`。” |
| 买什么样的股票？ | `buy_condition` | “趋势/突破/放量具体怎么量化？5 日线在 20 日线上方，还是必须当天刚上穿？” |
| 什么条件保护性离场？ | `stop_loss` | “收盘跌破均线/固定 -5%/持有满 N 天？止损按收盘价成交。” |
| 是否要固定价格的日内平仓/止损线？ | `close_condition` | “要不要跌破买入价就走、或向上到某价先平？这是日内触发，不是收盘价。” |
| 向上止盈目标是多少？ | `take_profit` | “涨到 +10% 止盈？只能用买入价/开盘价/前收加减乘除，不用 ATR 动态目标。” |
| 一直不触发怎么办？ | `stop_loss` 可加 `holding_days` | “要不要加‘持有满 N 个交易日收盘离场’或均线止损？” |

还必须确认：**回看窗口/阈值**、**多空方向与“上穿/在上方”的区别**、**是否需要市场/广度数据**、用户是否接受“示例不是推荐、回测不保证收益”。用户只说“差不多就行”时可给完整初稿，但必须列出每条假设（如“按 20 日线、量比 1.5、-5% 收盘止损、+10% 止盈理解”）。

### 2. 映射并检查可行性

- 五条件**全部必填且非空**。`open_condition` / `buy_condition` 列表内是 **AND**；`stop_loss` 列表内是 **OR**；`close_condition` / `take_profit` 各是一条价格规则。
- “没有市场前提” → `open_condition: ["1 == 1"]`；“没有买入条件”不成立，必须至少一条。
- “不要止盈”不能留空：说明 schema 必须有向上 `take_profit`，请用户选明确价格（如很远的 `entry_price * 10` 作显式占位）或改用均线/持有期退出；**不得自行补默认条件**。
- “不要日内平仓/保护线”也不能留空或禁用：`close_condition` 必须保留一条规则；和用户确认用一个**远价占位**（例如向上 `entry_price * 10`：有 +5% 止盈时会先止盈，通常不会触发；或在明确接受时用极低向下价），并在 `description`/交付说明写明“占位、非真实保护线”。不要默认写成 `entry_price` 向下（保本即走会高频触发）。
- “次日开盘/盘中买” → 引擎固定：买入/止损用 T 日收盘价，`close_condition`/`take_profit` 用 T 日 high/low/open 区间；无 timing 字段可配。
- 不要把 `close_condition` 默认写成 `entry_price` 向下（“回到买入价就走”）：T+1 后几乎逐日触发，叠加最低 5 元佣金/滑点会高换手、成本主导（官方示例因此全市场近全亏）；除非用户明确要保本退出，否则和用户确认更低的保护价或明确的占位价。
- 指标不在白名单或需不允许的列 → 明说“v1 不支持”，可提**等价且不改原意**的写法；无等价写法就停，不默默降级。
- K 线形态不是可写条件；`bonus_score` 只用于资金不足时排序，**未验证**，不得写进 `buy_condition` 或宣称有效。

### 3. 确定 `stage_id` 与交付文件名

- `stage_id`：`^[a-z][a-z0-9_]{1,63}$`（小写字母开头、总长 2–64，只能小写字母/数字/下划线）；文件名必须恰为 `<stage_id>.stage.json`。
- **交付文件名就是 `<stage_id>.stage.json`，它是独立文件产物；不要写入 `stages/generated/` 或其它项目目录。** 由用户人工导入 exe，exe 再决定最终放置位置。
- 如果当前可写位置已有同名文件：**不得静默覆盖**；给用户说明，让用户确认覆盖或换新 `stage_id`。不要自行改 stage_id 偷偷绕过同名。
- UTF-8 JSON；不允许注释、尾随逗号、`NaN`/`Infinity`、重复键。

### 4. 生成独立文件并自检

- 把 JSON 写为当前工作目录/WorkBuddy 输出位置的独立文件 `<stage_id>.stage.json`，在回复中以文件附件/下载链接交付；若当前环境不能写文件，就给出完整 JSON 代码块并标明文件名。
- **不要查找项目根目录或目标文件夹，不要询问用户“stage 放哪里”。** 用户主动指定保存目录时按其要求保存；否则默认只生成独立文件。
- 交付前按本文件与 `references/stage-v2-reference.md` 自检：`schema_version` 为 2；顶层含非空 `scenarios` 且只取 bull/oscillation/bear；顶层无 timing/未知键；五条件非空；`stage_id` 与文件名一致；表达式只用白名单列/函数；布尔运算括号正确；`close_condition`/`take_profit` 的 price 只用 `entry_price`/`open`/`prev_close` + 数字 + 四则运算；`take_profit` 方向只能 `up`。
- **可选项目校验**（仅当当前环境已有 Bubble 项目且 `python -m bubble.stage4 validate <文件> --json` 能运行时）：输出成功 exit 0、失败 exit 2；`errors[].path` 是相对 JSON 路径。**找不到项目/解释器/依赖时不要继续寻找，直接交付已自检文件并说明未运行项目校验器；最终校验以 exe 导入为准。**

若可选校验已运行：`--json` stdout 成功为 `{"ok": true, "stage_id": "...", "errors": [], "warnings": []}`；失败为 `{"ok": false, "stage_id": ..., "errors": [{"path": "...", "message": "..."}], "warnings": []}`。未运行就不要报告 `ok: true`。

### 5. 按错误路径修正（可选校验或 exe 导入报错时）

只改 `<stage_id>.stage.json`，不要改引擎/测试/验证器，也不要因找不到目录去改路径。常见定位（完整表见 `references/stage-v2-reference.md` §8）：

- `errors[].path` 是**相对 JSON 路径**（如 `buy_condition[1]`、`take_profit.price`）；`$` 是文件级根错误。**重复键**用重复键所在路径（如 `name`、`take_profit.price`，message 含“重复键”），**不是 `$`**。
- `$`：文件级（扩展名/JSON/编码/非对象）；顶层键：缺必填键补齐，未知键删除（`entry_timing` 等不允许）。
- `open_condition[i]` 等：改该下标表达式（未知列/函数、权限、括号、类型、窗口常量）；列表整体：必须非空 JSON 数组。
- `close_condition.direction` / `take_profit.direction`：`close` 为 `"up"`/`"down"`，`take_profit` 只能 `"up"`；`.price` 只可用 `entry_price`/`open`/`prev_close` + 四则运算。
- `stage_id`：修正格式或使 JSON 与文件名一致（同步改文件名）。

错误可能一次列多条；逐条修完再检查。最多 5 轮。同一错误反复出现、`$` 级无法定位或验证器异常时，停止并交出**文件名 + 原始错误**，不要盲改，也不要反复要求用户提供项目目录。若错误来自 exe 导入，请用户把原始错误/截图内容贴回来，再按同样路径规则修文件。

### 6. 可选的冒烟 / 回测（不是本 Skill 的必需步骤）

**本 Skill 的交付在生成文件时已完成，不要因为没有跑回测或找不到项目而拒绝交付。** 若用户明确要求回测、当前环境恰好有 Bubble 项目且能运行 CLI，并且用户已自行导入/提供了可访问的 stage 文件路径，才可选做小样本冒烟：

```bash
python -m bubble.stage4 stock-backtest \
  --stage <可访问的文件路径>/<stage_id>.stage.json \
  --codes sh600000,sz000001 \
  --start 20240102 --end 20241231 --capital 100000 \
  --out output/stage4/<stage_id>_smoke_YYYYMMDD_HHMMSS
```

- 只有项目 CLI 可用时才执行；找不到项目就明确“未运行回测”，不影响文件交付，**不要为了回测去找项目文件夹**。
- 若执行：`--codes` 仅缩小股票池，仍用全市场日历/数据层，耗时不定；`--start/--end` 含端点，数据须覆盖区间与预热。`--out` 工作区内**仅允许 `output/stage4/<具体子目录>`**（详见 runbook §2.4）；已存在须 `--overwrite`。输出 7 个文件：`summary.json`、`daily_equity.csv`、`trades.csv`、`candidates.csv`、`positions.csv`、`yearly.csv`、`report.md`；只报告实际输出，不编造数字。
- 全市场正式回测（默认 2010-01-04~2025-03-31）与数据前提见 `docs/stage4-runbook.md`；全市场验收数字已写入 `docs/stage4-validation-report.md`（含两个示例近全亏的披露）；对用户的新 stage 未实际跑过就不得声称已跑过。当前不接 API、不做 UI/实盘。
- 引用 `market_close` 需 2010–2025 指数缓存；引用 `up_count`/`limit_down_count` 需广度表；引用 `amount` 需本地行情有成交额列。校验不检查数据是否存在。

### 7. 向用户交付时报告

必须包含：

- **文件**：`<stage_id>.stage.json` 的附件/下载，或完整 JSON 代码块 + 文件名；不要写成“已放到 stages/generated”，也不要要求项目目录。
- `stage_id` 与五条件复述；假设/口径。
- **校验状态**：已按 Skill 规则自检；是否额外跑了项目校验（若跑了给退出码与真实结果；若没跑明确“未运行项目校验器，最终以 exe 导入校验为准”）。
- 是否跑了回测（仅当实际跑过；给输出目录与数字；没跑就说明未验证表现）。
- 局限（不是推荐、不保证收益、样本内、K 线分未验证、前复权近似、无 API/实时数据）。
- **导入下一步**：请用户下载/保存该 `.stage.json` → 在 Bubble exe 中人工导入 → **由 exe 校验并把 JSON 放到合适位置**。无需用户给 Skill 提供文件夹。

---

## 机器格式速查（Stage v2）

顶层允许键**恰好**：`schema_version`、`stage_id`、`name`、可选 `description`、`open_condition`、`buy_condition`、`stop_loss`、`close_condition`、`take_profit`。没有 timing、数据依赖、代码或任何额外字段。

| 键 | 严格类型 / 约束 | 语义 |
|---|---|---|
| `schema_version` | 整数 `2`（v0.1）；`true`/`2.0`/`"2"` 都不行 | 格式版本 |
| `scenarios` | 非空数组，元素只能是 `"bull"`/`"oscillation"`/`"bear"`，不重复；不能是 `"insufficient"` | Scenario 前提（v0.1 必填） |
| `stage_id` | 字符串，`^[a-z][a-z0-9_]{1,63}$`，与文件名一致 | 唯一策略 ID |
| `name` | 非空、非纯空白字符串，≤100 字符 | 展示名（元信息） |
| `description` | 可选；字符串 ≤2000 字符；缺省 `""` | 给未来界面的说明（不是规则真源） |
| `open_condition` | 非空 JSON 数组，元素为非空字符串表达式 | 全部为真才允许开仓（市场前提） |
| `buy_condition` | 非空 JSON 数组，元素为非空字符串表达式 | 全部为真才进入候选（个股条件） |
| `stop_loss` | 非空 JSON 数组，元素为非空字符串表达式 | 任一为真 → 当日**收盘价**止损卖出 |
| `close_condition` | 恰含 `direction`、`price` 的对象；方向 `"up"` 或 `"down"` | 日内价格触发平仓 |
| `take_profit` | 恰含 `direction`、`price` 的对象；方向只能是 `"up"` | 日内价格触发止盈 |

- `open_condition`/`buy_condition` 跨列表也是 **AND**。`stop_loss` 是 **OR**。需要 OR/组合时，在单条表达式里用 `|`、`&`、`count(...)`。
- 五个条件全部必填非空；没有“禁用”字段。`stop_loss` 用于收盘条件；固定价格的日内向下保护线属于 `close_condition`（方向 `down`）。
- `direction` 大小写敏感；整数不能写成浮点；布尔不能冒充整数；JSON 不能含 `NaN`/`Infinity`。

## 表达式 DSL 速查

**语法**：数字常量、列名、`+ - * /`、一元 `+ -`、比较 `< <= > >= == !=`、布尔 `& | ~`、括号、白名单函数调用。允许常量布尔（如 `1 == 1`）。**不允许**：`**`、`%`、`//`、`and`/`or`/`not`、链式比较（`0 < close < 10`）、属性、下标、字符串、lambda、条件表达式、赋值、`in`/`is`、任意其它函数/内置。函数名大小写敏感。

**括号规则**：`&`/`|`/`~` 的操作数必须是可确定布尔值；比较式参与布尔运算时必须显式加括号。写 `(close > open) & (volume > 0)`，不要写 `close > open & (volume > 0)`。比较链请拆成 `(close > 0) & (close < 10)`。布尔不能当数字用（`True + 1` 非法）。

**可用列（按字段）**：

| 字段 | 可用列 |
|---|---|
| `open_condition` / `buy_condition` | `open, high, low, close, volume, amount, prev_close, market_close, up_count, limit_down_count` |
| `stop_loss` | 上述全部，另加 `entry_price`、`holding_days` |
| `close_condition.price` / `take_profit.price` | **仅** `entry_price`、`open`、`prev_close`；**不能用任何函数**、`high/low/close/volume/...`、比较或布尔 |

列含义：`entry_price` = 实际买入成交价（不含费用）；`holding_days` = 买入日为 0，之后每个有效持仓交易日 +1（停牌不计）；`prev_close` = 前复权前一交易日收盘；`market_close` = 上证指数当日收盘；`up_count` / `limit_down_count` = 广度表旧固定阈值口径；`amount` 需要本地行情有成交额列（并被引用时才要求）。

**可用函数（v1；`n` 必须是正整数字面量常量）**：

| 函数 | 含义 | 参数 / 窗口 |
|---|---|---|
| `ma(x,n)` / `ema(x,n)` | 简单 / 指数移动平均（EMA `adjust=False`） | 恰 2 参；`1 ≤ n ≤ 1000` |
| `rsi(x,n)` | Wilder RSI | 恰 2 参；`1 ≤ n ≤ 1000` |
| `atr(n)` | Wilder ATR（用 `high/low/prev_close`） | 仅 1 个窗口；`1 ≤ n ≤ 1000` |
| `std(x,n)` | 样本标准差（`ddof=1`） | 恰 2 参；`2 ≤ n ≤ 1000` |
| `highest(x,n)` / `lowest(x,n)` | 含当日的 n 日最高/最低 | 恰 2 参；`1 ≤ n ≤ 1000` |
| `shift(x,n)` | 向后移 n 行；`shift(x,1)` = 前一日 | 恰 2 参；`0 ≤ n ≤ 1000` |
| `count(c1, c2, ...)` | 多个**布尔**条件逐行成立的个数（返回整数） | ≥1 参 |
| `abs(x)` | 绝对值 | 恰 1 参 |
| `min(a,b,...)` / `max(a,b,...)` | 逐元素最小/最大 | ≥2 个数值参 |

**预热**：指标按该股票自己的有效交易日序列计算，从本地最早历史开始，**包含 `--start` 之前**；首行 ready 的 0 基索引即 lookback：`prev_close` 为 1；`ma/ema/std/highest/lowest` 在基础列上为 `n-1`；`rsi`/`atr` 为 `n`；`shift(x,n)` 为 `n`；组合取最大子 lookback。未 ready 不报错，只是条件视为 false / 不产生信号。`ma(close,20)` 需要 20 根；`rsi(close,14)` 和 `atr(14)` 各需 15 根；`highest(shift(close,1),20)` 需要 21 根。

**缺失与非有限（必须分清）**：

- **原始数据缺失/非法**（必需的市场/广度/行情列缺失、非停牌处 NaN、`amount` 被引用但缺列等）→ 引擎**硬失败**，不会静默当 0/false。
- **停牌**（无当日行或 `volume == 0`）：不评估、不交易；持仓按最后可用收盘价盯市，停牌不计入 `holding_days`。不是 NaN 错误。
- **有效数据上的算术非有限**（除以 0、溢出、目标价 ≤0/NaN/Inf 等）→ 该规则当日视为**不触发**，累计 `counts.nonfinite_events` 并记首例；加 `--strict-nonfinite` 则硬失败。目标价非有限是“未触发”，**不消费**后续退出路径；`stop_loss` 是 OR，任一有限真为真即卖；被跌停/停牌/成交价不合法**阻断**的已触发规则才“不穿透”，当日不再尝试低优先级退出，次日重评。

## 引擎语义（写公式必须知道）

- T 日收盘后评估（只用 ≤T 数据）；买入/止损按 T 日收盘价成交（盘后固定价格假设）；`close_condition` / `take_profit` 用 T 日 high/low 触发，高开/低开缺口按 `open` 成交。**T+1**：T 日买入当日不可卖。
- 同一持仓顺序：先 `close_condition`，再 `take_profit`（都触发取 `close_condition`），都未触发/未阻断才在收盘看 `stop_loss`（任一真 → 收盘价卖），然后才处理当日新买。`up` 成交 `max(open, price)`，`down` 成交 `min(open, price)`；`take_profit` 只能 up。已触发但被跌停/停牌/成交价不合法**阻断**的退出不穿透到更低优先级，次日重评。
- 停牌不成交；涨停不买、跌停不卖；100 股整手；`DEFAULT_PARAMS` 成本；卖出回款当日可用；已有持仓不加仓/不调平；当日卖出不回买；单只整仓一次卖出；不强制期末平仓。
- 资金不足：剔除一手总成本 > 可用现金者，剩余按 `(K线分 desc, 6 位数字代码 asc, 交易所前缀 asc)` 排序，从 k=N 向下找最大 k 使前 k 只每只一手成本 ≤ C/k；前 k 只等权目标 C/k、买整手、余钱留存。**K 线分只作排序与审计，未验证，不承诺 alpha**。
- 历史样本内、前复权近似、无盘口/冲击成本，不构成投资建议。完整顺序、候选/counts、成本与涨跌停近似、期末持仓见 `references/stage-v2-reference.md` §7。

## 完整示例（与 `stages/generated/examples/` 中文件相同，仅示例、非推荐）

> **实测提醒（2026-12-21 全市场 2010–2025）**：这两个示例的 `close_condition` 都是“向下跌破 entry_price 即平仓”，T+1 后几乎逐日触发；叠加 `DEFAULT_PARAMS` 的最低 5 元佣金/滑点与整手约束，全市场真实结果近全亏（详见 `docs/stage4-validation-report.md` §5.4）。它们只演示机器格式、表达式与校验流程，**不是推荐策略**；生成真实策略时不要把 `close_condition` 盲目设为 `entry_price`，要先和用户确认持有期、退出逻辑与成本承受度。

### `ma_cross_volume.stage.json`

```json
{
  "schema_version": 2,
  "stage_id": "ma_cross_volume",
  "name": "示例：均线金叉放量（仅示例，非推荐）",
  "scenarios": ["bull", "oscillation"],
  "description": "Stage v2 示例：上证指数收盘价站上其 20 日均线时，5 日均线位于 20 日均线上方且成交量放大（状态式，不要求当日刚上穿）。仅用于演示机器格式、安全表达式与校验流程，不是投资建议，不代表策略已验证有效或能获得收益。",
  "open_condition": [
    "market_close > ma(market_close,20)"
  ],
  "buy_condition": [
    "ma(close,5) > ma(close,20)",
    "volume > ma(volume,5) * 1.5"
  ],
  "stop_loss": [
    "close < ma(close,20)"
  ],
  "close_condition": {
    "direction": "down",
    "price": "entry_price"
  },
  "take_profit": {
    "direction": "up",
    "price": "entry_price * 1.10"
  }
}
```

第二个完整示例 `breakout_20.stage.json`、更多“想法 → 公式片段”和详细语义/错误示例见 **`references/stage-v2-reference.md`**（写非平凡表达式前先读）。

注意：`ma_cross_volume` 的买条件 `ma(close,5) > ma(close,20)` 是“5 日线在 20 日线上方”的状态，**不是严格当日上穿**。严格金叉事件可写：
`(ma(close,5) > ma(close,20)) & (shift(ma(close,5),1) <= shift(ma(close,20),1))`。

## 交付前检查清单

- [ ] 五条件非空、语义完整；所有阈值/窗口/方向与用户确认或明确列为假设。
- [ ] 顶层没有未知键；无 timing/数据依赖/任意代码；已生成独立文件 `<stage_id>.stage.json`（文件名与 `stage_id` 一致），未未经同意覆盖；**没有**要求或查找项目文件夹/`stages/generated/`。
- [ ] 已按 schema/DSL 自检；若额外运行项目 `validate`，结果真实（exit 0/`ok:true` 或如实给出失败）；未运行则明确写“未运行项目校验器，以 exe 导入校验为准”，不谎称 `ok:true`。
- [ ] 若做了冒烟/回测：只引用本次真实输出；明确输出目录与“未验证/样本内/不构成建议”。
- [ ] 若没跑回测：明确“仅自检/静态校验，尚未验证策略表现”；不声称策略收益或 K 线形态有效。
- [ ] 交付含：文件附件/文件名、五条件复述、假设、校验状态、局限、**“下载保存 → 人工导入 Bubble exe → exe 校验并放到合适位置”**的下一步。

## 参考与边界

- 本包内 `references/stage-v2-reference.md` 是自包含的完整格式/语义参考；项目内 `docs/stage4-runbook.md`、`docs/rule-corrections.md`、设计文档只作可选补充（不可访问也不影响生成独立 stage 文件）。
- 旧 `docs/stage-formula-standard.md` 与 `stages/尾盘绝技*.json` 是历史资产，**不约束 Stage 4**；不要把“次日开盘”旧规则带进新文件。
- 本 Skill 不做：exe 打包/导入、文件放置、AI API 接入、完整 GUI、实时数据、实盘下单、TuShare 强制安装；这些由后续 exe/产品负责。用户人工导入 exe，exe 校验并放置文件。
