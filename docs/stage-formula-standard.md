# Bubble Stage 公式标准模板规范

> **勘误块 / 历史归档（2026-12-21 21:25 起，最高优先级）**
>
> 本文是 2026-12-20 的**旧人读公式标准**，正文（旧公式结构、旧 timing 枚举/“回退次日开盘”/“防未来函数”说明、7 项依赖白名单、七字段映射等）作为历史资产与旧 Stage 1 测试（`tests/test_formula.py` 逐字校验）的 oracle **原样保留**，不再作为 Stage 4 的格式或规则真源。
>
> 现行口径：**旧 Stage 1/2 已于 2026-12-21 21:25 随阶段 4 迁移为收盘成交，旧 timing 只保留 `收盘`**（`收盘 + signal_depends_on_close=true` 合法）；买入=当日收盘价、止损=当日收盘价、平仓/止盈=当日 high/low/open 区间；不设次日开盘。旧“尾盘/次日开盘/未来函数回退”等表述是上一轮实现记录的历史误记，不是用户口径。**Stage 4 使用机器优先的 stage v2 JSON**（`stages/generated/<stage_id>.stage.json`，五条件 + `schema_version`/`stage_id`/`name` 等，无 timing/依赖字段），由 `bubble.stage4` 校验与执行；不再走“人读五字段 → 七字段 stage”的转换。现行规则见 `docs/rule-corrections.md` 与阶段 4 设计 §4/§12；运行/生成见 `docs/stage4-runbook.md`、`skills/bubble-stage-author/SKILL.md`。
>
> 本文旧正文中的 `次日开盘` / `尾盘` 等字样仅用于记录历史与旧测试 oracle，**不得当作当前操作说明**。旧 `尾盘绝技` 策略条件原文仍保留在 `stages/尾盘绝技.json`、`docs/stages/尾盘绝技.md`（历史资产）；其可执行 `.signal.json` 的 timing 元信息已改 `收盘`。

日期：2026-12-20
状态：生效（Task 5 验收通过）
适用范围：**以后每一个策略**的公式实例，以及由实例到 `bubble/stage.py` 七字段的转换。
注意：JSON 结构/字段取值/写法/映射是可复用的模板，但**当前数据依赖白名单为尾盘绝技专用**
（见 §4 与裁定 O），新增策略须先扩充/参数化常量再加载。
权威来源：`docs/superpowers/specs/2026-12-20-bubble-尾盘绝技公式-design.md`（规则口径）、
`bubble/formula.py`（加载与校验实现）、`bubble/stage.py`（七字段与 timing 枚举）、
`stages/尾盘绝技.json` + `docs/stages/尾盘绝技.md`（首个合规实例）。

## 0. 目的与边界

- 目标：把"脑子里的交易想法"固化成可人工核对、可机器加载、可后续转成代码的标准公式，
  作为回测、模拟盘、实盘、状态机共同的入口；保持策略原貌，不因当前数据缺失删规则。
- 只考虑 A 股和中国大陆市场；所有 stage 基于前复权，均线、振幅口径默认前复权价格。
- **回测引擎当前只消费 `signal` 列，不解析公式表达式**：本规范产出的是结构与口径规范，
  不是可执行信号。`to_stage_fields` 只做字段搬运，不生成信号、不解析规则表达式。
- 不写信号生成代码、不实现上涨家数/跌停家数/分时振幅的数据抓取、不改变第一版回测引擎。
- 工作区不是 git 仓库；版本以文件 + ledger 版本记录为准，不做 commit。

## 1. JSON 结构与字段取值

### 1.1 顶层键（JSON 结构）

每个策略一个 JSON 文件，放 `stages/<策略名>.json`，UTF-8（可带 BOM，`load_formula` 用
`utf-8-sig` 读），根节点必须是 JSON 对象。顶层键**恰好**为下列 9 个，顺序按本表书写；
缺五字段、`entry_timing`、`signal_depends_on_close` 中任一项，或出现任何多余顶层键，
`validate_formula` 一律抛 `ValueError` 并点名该键，不得静默忽略或兜底。

| 顶层键 | 类别 | 必需 | 说明 |
|---|---|---|---|
| `开仓前提` | 五字段中文名 | 是 | 市场能见度 / 允许开仓的前提 |
| `买入条件` | 五字段中文名 | 是 | 个股入场条件 |
| `止损条件` | 五字段中文名 | 是 | 止损触发条件 |
| `平仓条件` | 五字段中文名 | 是 | 主动离场条件 |
| `止盈条件` | 五字段中文名 | 是 | 止盈与挂单基准 |
| `entry_timing` | 元信息 | 是 | 成交时点（裁定 A 的必填元信息，不属于 `FORMULA_FIELDS`） |
| `calibration` | 元信息 | 否（缺省 `{}`） | 口径覆盖字典 |
| `data_dependencies` | 元信息 | 否（缺省 `[]`，但会被 7 项白名单拒绝） | 数据依赖名列表 |
| `signal_depends_on_close` | 元信息 | 是 | 显式声明信号是否依赖当日收盘价（裁定 E） |

### 1.2 字段取值域

| 键 | 合法取值 | 非法示例（一律显式报错） |
|---|---|---|
| 五个中文名 | `str` / `dict` / `list` 的结构化规则（自然语言文本或结构化表达式），不得为空；嵌套层同样只写 JSON 值 | `None` / 数字 / `bool` / `set` |
| `entry_timing` | 逐字 `尾盘` 或 `次日开盘`（取自 `stage.TIMINGS`） | `盘中` / `""` / `1` / `None` |
| `signal_depends_on_close` | 严格 `bool`（`true` / `false`），必填；省略不得静默当作 `false` | `1` / `"true"` / 省略 |
| `calibration` | `dict`，键只能是第 3 节的 7 个口径键；`{}` 表示全用默认 | 字符串 / 列表 / 未知键 / 非法取值 |
| `data_dependencies` | `list[str]`，逐字且恰好为第 4 节的 7 项白名单 | 缺项 / 多余名称 / 重复 / 含糊文字 |

`FORMULA_FIELDS` 逐字固定为 `开仓前提, 买入条件, 止损条件, 平仓条件, 止盈条件`；
`stage.REQUIRED_FIELDS` 逐字固定为
`entry_timing, exit_timing, open_condition, buy_condition, stop_loss, close_condition, take_profit`。

### 1.3 五字段内部写法

每个字段推荐写成 `dict`（也可 `str` / `list`），沿用首个合规实例的结构：

| 子键 | 内容 |
|---|---|
| `字段` | 字段编号与中文名，如 `字段 1：开仓前提（市场能见度）` |
| `规则` | `list[str]`，权威 spec / brief 的规则原文**逐字**收录，不得删成"只能日线回测"版 |
| `量化判定` | `list[str]`，把"实现者默认决定"的量化口径逐条落到本字段（判定式、阈值、价格口径） |
| `与回测引擎的关系` | 可选 `str`，写明 `signal_depends_on_close` 与成交时点的关系 |
| `数据依赖` | 可选 `list[str]`，逐条规则到 7 项依赖的**说明性**映射（嵌套键不受白名单约束；机器真源只有顶层 `data_dependencies`） |

## 2. 写法约定

1. **双真源**：`stages/<策略名>.json` 是机器可读真源，`docs/stages/<策略名>.md` 是权威人读版；
   两者字段、规则原文、量化判定、依赖名、口径默认值必须一致，人读版含五字段标题与版本记录。
2. **逐字**：规则原文、五字段中文名、七字段名、timing 枚举、依赖名一律逐字使用，
   不用近义改写（如把"至少 3 根穿过阳线实体"改写成别的措辞）。
3. **完整保留**：分时尾盘确认、盘中买入、上涨家数、自然跌停家数、高贝塔动态止盈等细节
   不因数据暂时拿不到而删除；缺的数据列入外部依赖声明（第 4 节）。
4. **量化口径落到字段**：判定式写进对应字段的 `量化判定`，如 `MA30[t] > MA30[t-5]`、
   `low <= MA10 <= close`、`(MA5 - MA10) >= (close - MA5)`、`开盘价 + 基准振幅`、
   `±0.5%`、`≥2%`、`1/2`；均线、振幅默认前复权价格。
5. **枚举拼写**：`amplitude_stat` 只写 `median` / `min`，不得写 `minimum`（裁定 H）。
6. 不写信号生成代码、不解析规则表达式、不新增顶层键绕过校验；`Formula` 为 frozen
   dataclass，加载时对五字段与元信息容器深拷贝，改写入参不影响已校验结果。
7. **白名单专用性（裁定 O）**：当前白名单为尾盘绝技专用，新增策略须先扩充/参数化常量再加载。
   这 7 项依赖名逐字取自尾盘绝技 spec，不是全局策略的通用清单；写第二个策略前先扩充
   `EXISTING_DEPENDENCIES` / `EXTERNAL_DEPENDENCIES`（及口径键映射），再按 §4 声明真实依赖，
   不得为通过 `check_dependencies` 虚报本策略不需要的三项外部依赖，也不要把新依赖名硬塞进
   规则文字里。

## 3. 口径覆盖规则

`DEFAULT_CALIBRATION` 是 7 项默认口径的只读视图；唯一默认源是模块私有冻结快照
`_CALIBRATION_SPEC`（`MappingProxyType`）。`calibration` 只允许**显式给出键**覆盖，
`resolve_calibration` 从快照取底、合并后由 `validate_calibration` 逐键把关，
返回完整且独立的新 `dict` 写入 `Formula.calibration`。

| 口径键 | 默认值 | 含义 |
|---|---|---|
| `index_code` | `sh000001` | 大盘用上证指数 |
| `breadth_up_threshold` | `1800` | 全市场上涨家数阈值（熟练放宽值 `1700` 不写入第一版） |
| `amplitude_lookback` | `7` | 止盈振幅取买入日前 7 个交易日 |
| `volume_spike_multiple` | `1.5` | 剔除成交量大于近 7 日中位数 1.5 倍的放量日 |
| `amplitude_stat` | `median` | 剩余日振幅中位数作挂单基准；`min` 为最低值保守基准 |
| `limit_down_threshold` | `15` | 尾盘自然跌停家数（排除 ST） |
| `ma30_lookback` | `5` | `MA30[t] > MA30[t-5]` 的 5 日回看 |

规则：

- 未知键、负数/零阈值、非数字、`NaN` / `inf`、`bool`、非法枚举一律 `ValueError` 点名键；
  直接改写可变的 `DEFAULT_CALIBRATION` 会被冻结快照比对拒绝，默认值改动只能通过
  `calibration` 显式覆盖，绝不静默生效（裁定 F）。
- 不得为改善结果调低阈值（如把 `1800` 悄悄改成 `1700`）；市场宽度显著变化需重新校准，
  不在第一版自动调整。
- **裁定 G**：`Formula.calibration` 保持 `dict`、不递归冻结；加载瞬间是完整、合法、独立的
  口径副本，但构造后容器仍可变，故所有下游消费方（`check_future_function`、
  `check_dependencies`、`to_stage_fields`）在读取 `Formula.calibration` 前必须先
  `validate_calibration` 复校。
- `stages/尾盘绝技.json` 写 `"calibration": {}`，即全部采用上表默认口径。

## 4. 外部依赖声明规则

`data_dependencies` 必须**逐字且恰好**声明
`EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES` 共 7 项白名单：无缺失、无未知（多余）名称、
无重复；顺序按常量拼接顺序。`check_dependencies` 逐项点名违规，缺外部依赖时仍以
"缺少外部数据依赖声明"点名具体名称。

> **裁定 O：当前白名单为尾盘绝技专用，新增策略须先扩充/参数化常量再加载。**
> 下表 7 项逐字取自尾盘绝技 spec 的依赖表，只服务本策略实例，不构成"以后每一个策略"
> 的通用依赖清单；复用本模板写第二个策略时，先扩充/参数化
> `EXISTING_DEPENDENCIES` / `EXTERNAL_DEPENDENCIES` 常量（及
> `_EXTERNAL_DEPENDENCY_CALIBRATION_KEYS` 口径键映射）与 `check_dependencies` 的白名单，
> 再按新策略真实依赖声明。否则 `check_dependencies` 会把真正需要的新依赖名报成
> "未列入白名单"、把缺失项报成"缺少外部数据依赖声明"，把人引向错误修复方向；
> 也不得为过校验而虚报本策略不需要的三项外部依赖。裁定 K 的 7 项精确白名单对
> 尾盘绝技实例保持有效，本轮不做可注入白名单（超范围）。

| # | 依赖名（逐字） | 分类 |
|---|---|---|
| 1 | `大盘指数日线收盘价、MA5` | 当前已有 |
| 2 | `个股日线 OHLC、MA5/10/20/30` | 当前已有 |
| 3 | `个股成交量（剔除放量日）` | 当前已有 |
| 4 | `交易日历、涨跌停阈值、ST 标识` | 当前已有 |
| 5 | `全市场每日上涨家数` | **外部依赖** |
| 6 | `全市场自然跌停家数（排除 ST）` | **外部依赖** |
| 7 | `个股分时数据（14:50 信号、盘中买入、精确止盈）` | **外部依赖** |

- 三个外部依赖名逐字为：`全市场每日上涨家数`、`全市场自然跌停家数（排除 ST）`、
  `个股分时数据（14:50 信号、盘中买入、精确止盈）`。
- **外部依赖不许藏在规则文字里**或用含糊文字替代（如"市场宽度等数据"）；
  口径键 `breadth_up_threshold` / `limit_down_threshold` / `amplitude_stat` 隐含需要三类外部数据，
  也必须在顶层清单中逐字声明。
- 各字段内部的 `数据依赖` 子键只是说明性映射；只有顶层 `data_dependencies` 是机器真源。
- 本层只校验声明，不实现上涨家数 / 跌停家数 / 分时振幅的数据抓取；外部数据接入前不得
  为了可回测而删规则。

## 5. 防未来函数契约

- `signal_depends_on_close` **必填且严格 bool**（裁定 E）：显式声明信号是否依赖当日收盘价，
  省略或写 `1` / `"true"` 一律报错，不得静默判为"不依赖收盘价"。
- `尾盘` 成交要求信号在收盘前即可确定。若 `entry_timing` 或 `exit_timing` 为 `尾盘` 且
  `signal_depends_on_close=True`，`check_future_function` 抛 `ValueError` 并提示回退到
  `次日开盘` 成交：先看到收盘价才能算信号、又假设按该收盘价成交，就是未来函数。
- 只有用分时数据在 14:50 前生成信号并显式声明 `signal_depends_on_close=False`，
  才允许 `尾盘` 成交；两枚举逐字仅 `尾盘` / `次日开盘`。
- `validate_formula` 构造 `Formula` 后即以 `formula.entry_timing` 调用
  `check_future_function` 与 `check_dependencies`，**加载即把关**；
  `StageConfig.from_dict` / `from_json` / `load_stage_config` 的
  `signal_depends_on_close` 默认是 `False`，**约定**由调用方显式传（强制校验发生在引擎），
  任一 timing 为 `尾盘` 时不得依赖默认值 `False`。
- `to_stage_fields` 的两个 timing 均用 `_check_entry_timing` 卡枚举、用
  `check_future_function` 卡契约；`exit_timing` 由调用方以关键字显式给，默认 `次日开盘`。
- 尾盘绝技实例：`"entry_timing": "次日开盘"` + `"signal_depends_on_close": true`，
  与 spec「尾盘确认通常依赖当日收盘价，按防未来函数规则应回退到次日开盘成交」一致。

## 6. 七字段映射表

`FORMULA_TO_STAGE` 保持 **5 项**（裁定 B）：`FORMULA_FIELDS` 五中文名 →
`stage.REQUIRED_FIELDS` 去掉 `entry_timing` / `exit_timing` 后的五个字段；
两个 timing 字段由调用方显式给，`to_stage_fields` 补齐后按 `REQUIRED_FIELDS` 顺序返回
**恰好 7 个键**。映射只改字段名、值原样搬运，不生成 `signal`、不解析表达式、
不校验/转换条件取值。

| stage 七字段（逐字） | 来源 |
|---|---|
| `entry_timing` | `Formula.entry_timing`（元信息，必填，枚举 `尾盘` / `次日开盘`） |
| `exit_timing` | 调用方以 `exit_timing=` 显式给，默认 `次日开盘`；同样卡枚举与防未来函数契约 |
| `open_condition` | `开仓前提` → `open_condition` |
| `buy_condition` | `买入条件` → `buy_condition` |
| `stop_loss` | `止损条件` → `stop_loss` |
| `close_condition` | `平仓条件` → `close_condition` |
| `take_profit` | `止盈条件` → `take_profit` |

即 `FORMULA_TO_STAGE` 的 `tuple(values())` 恰为
`open_condition, buy_condition, stop_loss, close_condition, take_profit`。

`to_stage_fields` 先 `validate_calibration` 复校口径（裁定 G）、卡两个 timing 的枚举与
防未来函数契约；7 项依赖白名单由加载层的 `check_dependencies` 把关，搬运函数不重复校验。
返回的五字段值与 `Formula` 共享嵌套容器引用（原样搬运），调用方不应就地改写。

**已知边界**：`to_stage_fields` 的返回值是**规范层字典**，不是可直接喂给
`StageConfig.from_dict` 的配置——`stage.py` 要求 `stop_loss` / `take_profit` 为
`int` / `float`、条件为 `str`/`dict`/`list`，而公式层只保证五字段为 `str`/`dict`/`list`
且不解析表达式；把结构化规则翻译成可执行条件/数值属于后续转代码任务，不在本规范内。

## 7. 验收与版本记录

验收命令：`python -m pytest tests/test_formula.py -v` 与
`python -m pytest -q -W error tests/`（必须 PASS 且无警告）。
机器可核对的验收点：`test_formula_to_stage_mapping`（5 项映射 = 七字段去两 timing）、
`test_to_stage_fields_keys`（恰好 7 键）、`test_standard_doc_covers_all`
（本文档含七字段名、五字段中文名、两 timing 枚举、三个外部依赖名）与章节覆盖用例。

- Task 5（2026-12-20）：建立本规范；`bubble/formula.py` 新增 `FORMULA_TO_STAGE`
  与 `to_stage_fields`（裁定 B / G）；不放宽任何既有校验，不改动 `bubble/stage.py`
  与 `bubble/` 下其余既有模块；非 git 仓库，无 commit。
