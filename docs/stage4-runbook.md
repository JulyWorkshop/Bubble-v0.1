# Bubble 阶段 4 运行手册：构思自动化 + 全市场选股模拟 + ETF 买入持有

- 日期：2026-12-21（Asia/Shanghai）
- 适用：在本机 `C:/Users/July Workshop/Desktop/Target/Bubble V0.1` 使用 Stage 4 CLI、生成/校验 stage v2、运行股票全市场模拟与 ETF 对比的人或 agent。
- 权威设计：`docs/superpowers/specs/2026-12-21-bubble-阶段4-构思自动化与全市场模拟-design.md`（§4–§10、§12、§16）。
- 配套：`docs/rule-corrections.md`（旧规则勘误与迁移）、`skills/bubble-stage-author/SKILL.md`（任意 agent 的 stage 制作流程）、`docs/stage4-validation-report.md`（Task 8 真实验证数字/数据快照/限制；示例近全亏根因见其 §5.4）。
- 当前状态：**Stage 4 主链路（Schema/表达式/本地数据/指标/ETF/模拟器/CLI/report/Skill/文档）已完成；Task 8 真实全市场、ETF、qfq 24 只样本、运行时间/内存、数据保护与全量测试 2960 passed 已完成**。**重要**：两个示例 stage 在全市场 + 默认成本下近全亏（`ma_cross_volume` 期末 1,565.90/-98.43%；`breakout_20` 期末 34.60/-99.97%）；根因是示例 `close_condition` 以 entry_price 向下几乎逐日触发 + 默认成本（**佣金 0.3%（3‰）、最低 5 元/笔、卖出印花税/过户费、滑点 0.1%**）与整手约束（费用占亏损 77.1%/64.5%），**不是引擎/数据错误，示例非推荐**；详见验证报告 §5.4。真实全市场耗时约 213s/1,155MB 与 210s/1,078MB。

> 本阶段**仅 CLI/后端，无 UI、无定时任务/实盘、无 exe；不接 API、不接 TuShare（本轮）、不接其它行情 API/实时数据**；离线读取本地历史数据。所有回测均为历史样本内模拟，不是收益承诺或投资建议。

## 0. 快速开始

在项目根执行（PowerShell）：

```powershell
Set-Location 'C:\Users\July Workshop\Desktop\Target\Bubble V0.1'
$py = 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe'
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

& $py -m bubble.stage4 --help
& $py -m bubble.stage4 validate stages/generated/examples/ma_cross_volume.stage.json --json
& $py -m bubble.stage4 validate stages/generated/examples/breakout_20.stage.json --json

# 小样本冒烟（示例；输出目录必须尚不存在）
& $py -m bubble.stage4 stock-backtest `
  --stage stages/generated/examples/ma_cross_volume.stage.json `
  --codes sh600000,sz000001 --start 20240102 --end 20241231 `
  --capital 100000 --out output/stage4/ma_smoke_run1

# 正式全市场（默认 2010-01-04~2025-03-31、100,000 元；实测 ma_cross_volume 约 213s、RSS 1,155MB；breakout_20 约 210s、RSS 1,078MB，见验证报告）
& $py -m bubble.stage4 stock-backtest `
  --stage stages/generated/examples/ma_cross_volume.stage.json `
  --start 20100104 --end 20250331 --capital 100000 `
  --out output/stage4/ma_cross_volume_full_run1

# ETF 买入持有对比（不套 stage）
& $py -m bubble.stage4 etf-backtest `
  --codes 518880,511010,510300,510880 --start 20140102 --end 20250331 `
  --capital 100000 --out output/stage4/etf_run1
```

以上输出目录名仅作示例，**不能是已存在的目录**（包括空目录），且**工作区内只能放在 `output/stage4/<具体子目录>`**（规则见 §2.4）。真实数字只看本次运行输出；不要复制别处的数字充当本次结果。

## 1. 前置条件与数据

### 1.1 解释器、目录与依赖

- 必须用**项目解释器**运行（PATH 中的其他 Python 可能没有 pandas/numpy/pytest）：
  `C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe`（实际补丁版本以 `& $py --version` 为准；项目报告在 3.13.x 下运行）。
- 已使用/依赖：Python 标准库、pandas、numpy、既有 `bubble.cost` / `bubble.patterns`；**不新增依赖、不装包**。
- 工作目录为项目根（相对 `--out`、`--stage`、`--data-dir` 等按当前工作目录解析；默认数据路径由 `bubble/stage4/local_data.py` 按项目根定位）。非 git 工作区，不做 git 操作。
- Stage 4 **独立、不读写真实账本**：不创建 `data/portfolio/`、`data/paper/`；不运行 `paper`、`permanent`、`household`、`risk_study` 子命令（它们属于旧 CLI / 阶段 3）。Stage 4 只写 `--out`；工作区内仅允许 `output/stage4/<具体子目录>`（规则见 §2.4）。

### 1.2 本地数据（2026-12-21 核对）

| 数据 | 位置 | 当前内容 | 用途/说明 |
|---|---|---|---|
| 全市场股票日线 | `stock data/*.csv` | **5368 个 CSV**；12,188,913 条数据行；2010-01-04~2025-03-31；GB18030 | 全市场宇宙；只读，不改写。必需列含代码、逐行名称、日期、OHLC、前收、成交量；`成交额` 可选（公式引用 `amount` 时才需要） |
| 上证指数缓存 | `data/cache/index/sh000001.csv` | 3700 行；2010-01-04~2025-03-31 | 表达式引用 `market_close` 时必需；已扩展到 2010–2025，**不自动回退 2014** |
| 历史广度 | `data/derived/breadth.csv` | 3700 行；2010-01-04~2025-03-31；`date,up_count,limit_down_count,total` | 表达式引用 `up_count` / `limit_down_count` 时必需；只读、旧固定阈值口径、**不重算** |
| ETF 前复权缓存 | `data/cache/etf_bs/{sh510880,sh510300,sh511010,sh518880}.csv` | 各 2733 行；2014-01-02~2025-03-31 | 仅 `etf-backtest` 使用；qfq 缓存 |

- 股票日历 = 本地全市场股票交易日期的并集，当前区间 3700 个交易日（2010-01-04~2025-03-31）。**只有表达式引用 `up_count` / `limit_down_count`（`require_breadth=true`）时**才读取广度表，并与该本地全市场日期并集交叉校验；不一致/缺失才硬失败。**未引用广度时不读/不要求广度表**（缺 breadth 文件仍可跑）；不要把它写成无条件校验。
- **按需读取**：`market_close` 只在表达式引用时要求指数；`up_count`/`limit_down_count` 只在引用时要求广度；`amount` 只在引用时要求该列。不引用市场列的 stage 不因指数问题被阻塞；广度交叉校验同样只在引用相应列时进行（见上条）。
- 数据只读；运行产物只写到允许的 `--out`（工作区内 `output/stage4/<具体子目录>`）或默认 `output/stage4/<stage_id|etf>_<timestamp>`。不要写到 `stock data/`、`data/`、`.workbuddy/`、源码/文档/配置/stages/skills 树（CLI 无论是否 `--overwrite` 都拒绝，见 §2.4）。
- 当前数据截止 **2025-03-31**；本阶段不联网补齐，不能把“2026 当前行情”当作可用数据。

### 1.3 以后如何更新数据（WorkBuddy / 后续阶段）

- 需要 2025-04 之后的数据、更多 ETF 或新指数时，按阶段 3/4 的数据更新流程，由 **WorkBuddy 的 TuShare/数据连接器**补数、核对口径并留档；本阶段不要求安装 TuShare、不调用 API。补数后要重新检查覆盖、qfq 复权口径与日期交叉校验，再通过 `--data-dir` / `--index-path` / `--breadth-path` / `--etf-cache-dir` 指向新数据（或由维护者更新默认缓存）。
- Stage 4 的 `--breadth-path` 只读**一张**广度 CSV（`date,up_count,limit_down_count`），**不会自动合并 `breadth_online.csv`**；若要延伸区间，需准备覆盖该区间（含预热）的单张表并校验。不要未经确认改写现有 `data/` 只读文件。
- 数据更新后，必须重新做覆盖检查与真实运行；全市场验收/运行时间以 `docs/stage4-validation-report.md` 为准。

### 1.4 数据覆盖与预热

- 股票默认区间 `20100104`~`20250331`；`--start/--end` 可覆盖（`YYYYMMDD` 或 `YYYY-MM-DD`，含端点），实际处理区间内首/末市场交易日；区间边界是非交易日时自然落到首个/末个交易日。区间内无交易日或数据未覆盖所需交易日 → 硬失败，不静默延长/缩短。
- **指标预热使用 `--start` 之前的全部本地历史**（仅不产生区间外交易）；区间内上市股票从自身历史起点逐步预热。外部列（`market_close`、广度）也读取 `start` 前历史作预热（模拟器只读 `<start` 的指数/广度行）。
- 若外部文件**没有** `start` 前历史，引用外部列的表达式会从可用外部行之后开始累计 lookback（首日可能未 ready），不会把缺失当 0；若外部列在区间内缺失/覆盖不足，则数据层/求值层硬失败。要稳定得到“首日即有信号”，请保证指数/广度覆盖 `start` 之前至少所需窗口。
- `--codes` 仅缩小参与股票集合；日历仍是全市场日历（需数据覆盖）；`summary.data_summary.stocks_in_universe` 是子集大小。

## 2. 三个子命令（实际 flags）

先看本机帮助：`python -m bubble.stage4 --help`；子命令帮助 `... validate --help`、`... stock-backtest --help`、`... etf-backtest --help`。CLI **恰好**有 `validate`、`stock-backtest`、`etf-backtest` 三个子命令；没有 `overview` / `paper` / `permanent`，没有 `--limit-stocks`，回测命令没有 `--json`。

### 2.1 `validate`：只校验 stage（不写文件）

```powershell
& $py -m bubble.stage4 validate <STAGE_PATH> [--json]
```

| 参数 | 说明 |
|---|---|
| `STAGE_PATH`（位置参数） | 必须以 `.stage.json` 结尾，文件名须为 `<stage_id>.stage.json` |
| `--json` | stdout 输出一行机器对象：`{"ok": bool, "stage_id": ..., "errors": [{"path": ..., "message": ...}], "warnings": []}` |

- 只读：不读行情、不执行表达式、不写任何文件。成功 exit 0；校验/文件错误 exit 2（argparse 用法错误也 exit 2）。
- `errors[].path` 是**相对 JSON 路径**（如 `buy_condition[1]`、`close_condition.price`、`take_profit.price`）；根错误为 `$`（扩展名、JSON、编码、非对象、嵌套过深或文件不可读）。**重复键不是 `$`**：path 是重复键所在的 JSON 路径（如 `name`、`take_profit.price`），message 含“重复键”；同一对象重复键后者覆盖前者并继续做字段校验。完整 stage 文件路径在错误文本/来源上下文里。
- 成功示例（本次对两个 examples 的实际输出）：`{"ok": true, "stage_id": "ma_cross_volume", "errors": [], "warnings": []}`；失败时 `--json` stdout 仍只有该 JSON，stderr 另有一行中文 `错误：...`。
- 校验通过**只说明格式/安全表达式合规**；不代表数据存在、候选产生、回测可跑或策略有效。

### 2.2 `stock-backtest`：Stage 4 全市场/子集选股回测

```powershell
& $py -m bubble.stage4 stock-backtest `
  --stage <PATH> [--start 20100104] [--end 20250331] [--capital 100000] `
  [--out DIR] [--codes sh600000,sz000001] [--strict-nonfinite] [--overwrite] `
  [--data-dir DIR] [--index-path PATH] [--breadth-path PATH]
```

| flag | 默认 | 说明 |
|---|---|---|
| `--stage PATH` | **必填** | stage v2 文件（`*.stage.json`）；按 2.1 校验 |
| `--start` | `20100104` | 起始日（含；`YYYYMMDD` 或 `YYYY-MM-DD`）；请求早于数据起点/未覆盖会报错 |
| `--end` | `20250331` | 结束日（含；同上）；`start > end` 报错 |
| `--capital` | `100000` | 初始资金（元；有限正数；`0`/负数/NaN/Inf 报错） |
| `--out DIR` | `output/stage4/<stage_id>_<YYYYMMDD_HHMMSS>`（按当前工作目录） | 输出目录；必须不存在；**工作区内仅允许 `output/stage4/<具体子目录>`**（无论是否 `--overwrite`）；工作区外临时目录可用 |
| `--codes` | 无（全市场 5368 只） | 逗号分隔股票子集（如 `sh600000,sz000001` 或 6 位代码），用于调试；仍用全市场日历；子集结果**非全市场**（报告/CLI 会明示） |
| `--strict-nonfinite` | 关 | 存在有效数据上的算术非有限事件时硬失败（exit 2，不写产物） |
| `--overwrite` | 关 | 允许**整体替换**已存在的 `output/stage4/<具体子目录>`（工作区外临时目录也可）；不扩大位置白名单；`output/`、`output/stage4/` 根、源码/文档/测试/配置/stages/skills 树、只读数据目录、工作区根/上级/cwd/上级一律拒绝（见 §2.4） |
| `--data-dir DIR` | `stock data/` | 覆盖本地股票 CSV 目录（测试/调参；正常使用无需传） |
| `--index-path PATH` | `data/cache/index/sh000001.csv` | 指数缓存路径；仅引用 `market_close` 时读取 |
| `--breadth-path PATH` | `data/derived/breadth.csv` | 广度 CSV 路径；仅引用 `up_count`/`limit_down_count` 时读取 |

- 成功 exit 0；stdout 打印中文摘要（Stage、**`范围：全市场口径` 或 `--codes` 子集说明**、实际区间、股票数、候选/买卖、期末权益、收益、年化、回撤、非有限事件、警告、输出路径与声明；声明含无 UI/不接 TuShare 等）；stderr 应为空。失败 exit 2：stderr 中文 `错误：...`、无 traceback，不产生最终输出目录/临时残留。
- **正式全市场**：省略 `--codes`、使用默认区间/资金/数据。`--codes` 子集结果不能当全市场验收；`report.md` 标题为中性 `# Stage 4 选股回测报告`，§1 `范围` 行与 CLI stdout 会明示“`--codes` 子集（N 只指定；**非全市场**，结果仅代表该子集）”；`summary.json` 不含 subset 字段，范围以 `data_summary.stocks_in_universe` 为准。Task 8 全市场实测 5368 只/3700 日、约 213s（ma）/210s（breakout），内存约 1.1GB；**示例结果近全亏、非引擎错误，见验证报告 §5.4**。
- 模拟器在内存中完成全部计算与产物序列化，再写同级临时目录并整体 rename；不会留下半成品。

### 2.3 `etf-backtest`：ETF 单标的买入持有对比

```powershell
& $py -m bubble.stage4 etf-backtest `
  [--codes 518880,511010,510300,510880] [--start 20140102] [--end 20250331] `
  [--capital 100000] [--out DIR] [--etf-cache-dir DIR] [--overwrite]
```

| flag | 默认 | 说明 |
|---|---|---|
| `--codes` | `518880,511010,510300,510880` | 逗号分隔 ETF 代码；归一化为 `sh...`/`sz...` 并保序去重（`518880` 与 `sh518880` 等价） |
| `--start` | `20140102` | 请求起始日（含）；须不早于缓存首日 |
| `--end` | `20250331` | 请求结束日（含）；须不晚于缓存末日 |
| `--capital` | `100000` | **每只 ETF 独立起算**的初始资金；有限正数 |
| `--out DIR` | `output/stage4/etf_<YYYYMMDD_HHMMSS>` | 输出目录；规则同股票 |
| `--etf-cache-dir DIR` | `data/cache/etf_bs` | ETF 前复权缓存目录 |
| `--overwrite` | 关 | 同股票 |

- **不套 stage**、不做择时/信号；每只 ETF 在区间首个有效交易日**收盘价**整手买入（含买入费用），持有到期末；首日/末日请求若为非交易日，按缓存区间内首/末交易日处理（请求越出缓存覆盖会硬失败，不静默缩短）。区间内不足 2 个交易日/一手都买不起 → 报错。
- 成功 exit 0，打印两张中文表（持有期口径、若期末卖出的净口径）；失败 exit 2，无半成品。该命令没有 `--strict-nonfinite`、`--data-dir`、`--index-path`、`--breadth-path` 参数。
- CLI 把同一组 `--start`/`--end` 传给 ETF 计算与报告；`write_etf_outputs` 会交叉校验报告的请求区间与各结果 `summary.requested_start`/`requested_end` 一致（不一致报错，防止把实际首/末交易日或不同请求区间写进信封）。正常 CLI 命令保持同一对 `--start`/`--end` 即可。

### 2.4 `--out`、覆盖与退出码

- 不给 `--out`：按当前工作目录生成 `output/stage4/<stage_id|etf>_<YYYYMMDD_HHMMSS>`；同秒已存在则加 `_2`、`_3`…。
- 给 `--out`：若路径已存在（**包括空目录**或文件），**默认拒绝**，在加载/计算前报错 exit 2：“输出目录已存在…不会覆盖已有输出…”；改用新目录，或显式 `--overwrite`。
- **输出位置白名单（Fix round 1 / I-1 收紧，与是否 `--overwrite`、目标是否存在无关）**：`--out` 先解析为真实路径；**工作区内只有 `output/stage4/<具体子目录>`（至少一级，如 `output/stage4/ma_run1`）允许**。以下一律拒绝（exit 2、不创建任何输出）：
  - 只读数据：`stock data/`、`data/`、`.workbuddy/` 及其中任意路径；
  - 工作区根、`output/`、`output/stage4/` 根本身、`output/` 下其它非 `stage4` 子目录；
  - 源码/测试/文档/配置/阶段/skills 树任意路径及嵌套子目录：`bubble/`（含 `bubble/stage4` 等）、`tests/`（含 `tests/__pycache__` 等）、`docs/`（含 `docs/superpowers` 等）、`stages/`（含 `stages/generated/examples` 等）、`config/`、`skills/`（含 `skills/bubble-stage-author` 等）。
  - 工作区外任意临时目录（如 pytest `tmp_path`、`$env:TEMP\...`）仍允许（用于测试/临时运行）。
- `--overwrite`：先计算并写临时目录，成功后整体替换旧目录（旧无关文件不保留）；失败保留旧输出、清理临时目录。它只允许替换**已存在的 `output/stage4/<具体子目录>`**（或工作区外临时目录），**不会放宽位置白名单**；另外拒绝工作区根/其上级、当前目录/其上级。`output/`、`output/stage4/` 根、任何嵌套源码/文档/测试/配置/stages/skills 目录即使新建也拒绝；`stock data/`、`data/`、`.workbuddy/` 永不写。
- **Task 8 路径提醒**：**不要**写 `--out docs/.../validation-artifacts/...`（`docs/` 是受保护源码树，必被拒绝）；请先输出到 `output/stage4/<具体子目录>`（或工作区外临时目录），再把 JSON/CSV/Markdown/console 证据复制到 `docs/superpowers/plans/phase4-briefs/validation-artifacts/`。`--out output/stage4` 根、`--out output --overwrite` 等同样不可用；必须带具体子目录。
- 退出码：成功 `0`；校验/数据/参数/写盘等领域错误 `2`（stderr 中文，无 traceback）；`--help` 为 `0`；argparse 用法错误为 `2`。`--json` 仅 `validate` 支持。

## 3. 输出文件与读取口径

### 3.1 股票 `stock-backtest`：7 个文件

输出目录恰包含：

| 文件 | 内容/列 |
|---|---|
| `summary.json` | 严格 JSON，**恰等于 `SimulationResult.summary`**；`allow_nan=False`，不增删字段 |
| `daily_equity.csv` | `date, cash, market_value, equity, positions_count`；每个市场交易日一行（停牌持仓按最后可用收盘价计入 MV） |
| `trades.csv` | `date, code, side, price, shares, cost, reason, entry_price, holding_days, pattern_score, rank, target_amount` |
| `candidates.csv` | `date, code, bullish_engulfing, harami, harami_cross, bonus_score, rank, selected, reason, target_amount` |
| `positions.csv` | 期末未平仓：`code, shares, entry_date, entry_price, last_close, market_value, holding_days` |
| `yearly.csv` | `year, start_date, end_date, start_equity, end_equity, return, max_drawdown, trading_days`；无年度数据也写表头 |
| `report.md` | 中文报告，标题 `# Stage 4 选股回测报告`（中性；子集不称全市场）：概览（含 `范围` 行）、指标、FIFO 往返统计、计数、年度、数据快照、非有限/阻断语义、期末持仓、文件说明、局限与未验证事项（15 条，含范围/旧路径） |

- 日期在 CSV 为 ISO `YYYY-MM-DD`；数值为程序原值（报告正文四舍五入）；空表保留表头。`trades.cost` 是**该笔费用金额**（不是费率）；买入现金减少 `price*shares+cost`，卖出回款 `price*shares-cost`。
- 股票 `summary.json` **没有 `generated_at` 或数据/代码哈希字段**（为保持严格等于 `SimulationResult.summary`）；Task 8 在外部的验证报告/产物清单中记录生成时间、数据快照、文件哈希与版本。ETF 的 `summary.json.metadata.generated_at` 是 ETF 唯一非确定字段。股票产物逐字节确定。
- `trades.reason`：买入固定 `entry`；卖出为 `close_condition` / `take_profit` / `stop_loss`。卖出行 `entry_price` 为建仓价，`holding_days` 为卖出日有效持有交易日数，`pattern_score`/`rank`/`target_amount` 沿用建仓时值（便于审计）；买入行 `holding_days=0`。
- `candidates.csv` 只记录**候选**（进入候选集合的股票-日）：已持仓、当日卖出、收盘涨停、退市整理、未 ready/非有限的股票-日**不进入**该表也不计入 `candidates_total`；`reason` 取 `selected` / `unaffordable` / `not_selected_score` / `blocked_buy`（没有 `already_held` 行；这是最终实现口径）。
- `positions.csv` 不强制平仓；`last_close` 为最后可用有效收盘；`holding_days` 截至最后有效 bar；数据提前终止的持仓另见 `data_summary.end_positions_without_recent_bar` 与 warnings。

### 3.2 股票 `summary.json` 顶层与 `metrics`/`trade_stats`/`yearly`

顶层键**恰好**：

`stage_id, stage_name, start_date, end_date, initial_capital, metrics, yearly, trade_stats, counts, data_summary, warnings, strict_nonfinite, nonfinite_examples, nonfinite_by_rule`。

- **没有顶层 `final_equity`**：期末权益用 `summary["metrics"]["final_equity"]`（CLI 摘要/报告也用这个）。
- **没有顶层 `nonfinite_events`**：用 `summary["counts"]["nonfinite_events"]`。
- `start_date`/`end_date` 是实际首/末市场交易日（ISO）；`initial_capital` 为初始资金。
- `metrics`（13 键）：`initial_capital, final_equity, total_return, annualized_return, max_drawdown, max_drawdown_peak_date, max_drawdown_trough_date, annualized_volatility, calmar, trading_days, calendar_days, start_date, end_date`。
  - 总收益 `final_equity/initial_capital - 1`；年化按自然日 365 天 `(1+total)^(365/calendar_days)-1`；`calendar_days=(last-first).days+1`；最大回撤为正幅度、**以初始资金为起始基线**（首日买入费用计入回撤/波动）；峰为初始基线时 `max_drawdown_peak_date=null`；零回撤峰谷为 null、`calmar=null`；波动率含首日相对初始收益、`ddof=1`、年化 √252；`1+total<=0` 时年化为 `-1.0`，指数溢出为 `null`；回撤/Calmar/波动等详见 `task-4-report.md`。
  - **股票期末权益未扣尚未发生的卖出费用**；不强制平仓，持仓按最后收盘估值。
- `trade_stats`（FIFO 完整往返，净口径）：`round_trips, wins, losses, win_rate, total_profit, avg_profit, avg_return, profit_factor`；只统计已有卖出配对的完整往返，期末未平仓不计入；净盈亏已扣买卖分摊费用；0 笔完整往返时 `win_rate`/`profit_factor` 为 `null`，`avg_profit`/`avg_return` 为 0；`round_trips` 是 FIFO 匹配段数（全市场引擎整仓一次买卖下 1 买 1 卖=1 笔）。
- `yearly`：每项 8 键 `year, start_date, end_date, start_equity, end_equity, return, max_drawdown, trading_days`；首年 `start_equity=initial_capital`、之后=上年末权益；年度收益以 `start_equity` 为基数；年内最大回撤以 `start_equity` 为起始基线；部分年不年化。

### 3.3 `counts` / 排序 / `selected` / 非有限（R7 / R8）

`counts` 恰有 11 个键，**没有聚合 `blocked` 键**：

- `candidates_total`（进入候选表的股票-日数）
- `buys`（实际买入笔数）、`sells`（实际卖出笔数）
- `selected`（被 k 规则选中的候选数，**含执行时被拦的 `blocked_buy`**）、`skipped_unaffordable`、`skipped_not_selected`
- `blocked_closes`、`blocked_take_profits`、`blocked_stops`、`blocked_buys`（分项；被跌停/成交价/执行校验拦截的次数；阻断不穿透）
- `nonfinite_events`（有效数据上的算术非有限事件总数）

恒等式与读取要点：

- `candidates_total = selected + skipped_unaffordable + skipped_not_selected`；`buys = selected - blocked_buys`；`sells` 是实际卖出成交笔数。
- **R7：`rank` 是综合分排名**：全部候选按 `(K 线分降序, 6 位数字代码升序, 交易所前缀升序)` 的 1 基名次；**先排名、后剔除一手总成本 > 可用现金的候选**（`unaffordable` 保留原排名、不重排）。前缀顺序 `sh < sz < bj`；先比 6 位数字代码再比前缀（`sz000001` 在 `sh600000` 前），不是整体按 `sh` 前缀字典序。
- `selected=true` 表示进入前 k（含执行时被拦的 `blocked_buy`）；**不能由 `rank <= k` 推断 selected**：k 因资金不足缩减时，被选中候选的 rank 可以大于 k；`unaffordable` 候选可能在 rank 1 但 `selected=false`。
- `target_amount`：选中候选为当日 `C/k`；未选中/买不起为 0；买入被拦仍保留 `C/k`。资金不足时先剔除一手总成本 > C 的候选，再在可负担候选中从 k=N 向下找最大 k，使前 k 只每只一手总成本 ≤ C/k；选中前 k 只等权目标 C/k 买整手、余钱留存；不把低分票份额硬塞给高分票；一手都买不起的贵票不使整天不买。
- 候选被排除的情形（已持仓、当日卖出、涨停、退市整理、未 ready/非有限）**不计入** `candidates_total` 与候选表；`blocked_buys` 正常数据下通常为 0（候选预筛后的执行防御）。
- **R8**：`counts` 使用 `blocked_closes` / `blocked_take_profits` / `blocked_stops` / `blocked_buys` 与 `nonfinite_events` 等分项，**没有聚合 `blocked` 键**；不要用旧字段/顶层字段替代。`nonfinite_events`/`nonfinite_by_rule`/`nonfinite_examples` 与 `strict_nonfinite` 见 §5（R9）。`nonfinite_examples` 是最早最多 20 条 `{date, code, field, expr}`；`nonfinite_by_rule` 的字段为 `open_condition[i]` / `buy_condition[i]` / `close_condition.price` / `take_profit.price` / `stop_loss[i]`（所有规则均出现，无事件为 0）。

### 3.4 `data_summary` / `warnings`

- `data_summary` 键：`stocks_in_universe`（股票池文件数；`--codes` 时为子集大小）、`stocks_simulated`（区间内参与模拟的股票数）、`stocks_skipped_empty`、`stocks_skipped_no_data_in_range`、`trading_days`、`start_date`、`end_date`、`require_index`、`require_breadth`、`qfq_note`、`kline_score_note`、`breadth_note`、`constraints_note`、`end_positions_count`、`end_positions_without_recent_bar`（code 列表）。
- `warnings` 为字符串列表：可能含非有限事件、被阻断退出/买入、期末无新行情持仓、空/无区间行情跳过、使用广度旧口径的近似说明。无异常且未用外部列时可空。
- `qfq_note`/`constraints_note`/`kline_score_note`/`breadth_note` 是报告的口径披露来源；**广度只在引用 `up_count` / `limit_down_count` 时**进入数据要求并给出旧口径警告。

### 3.5 ETF `etf-backtest`：输出文件与两种 `final_equity`

输出目录：

| 文件 | 内容 |
|---|---|
| `summary.json` | 机器信封（见下），严格 JSON |
| `etf_comparison.csv` | 每只 ETF 一行；持有期与净卖出口径并列 |
| `daily_<code>.csv` | `date, cash, market_value, equity`；持有期口径（未扣尚未发生的卖出费用） |
| `trades_<code>.csv` | `date, code, side, price, shares, cost, reason`；**只 1 行买入**（`side=buy`、`reason=buy_and_hold`）；**不写卖出成交行** |
| `report.md` | 中文对比报告（参数/覆盖、两张对比表、年度、成本与口径、输出文件、局限） |

`summary.json` 是**信封**（顶层恰这些键）：

`schema_version, kind, requested, effective, results, warnings, limitations, files, metadata`：

- `kind = "etf_backtest"`；`requested = {codes, start, end, initial_capital}`（日期规范化 ISO）；`effective = {codes, start_date, end_date, trading_days}`（`trading_days` 逐代码字典；全部代码的覆盖取最早/最晚实际日）；`warnings` 为空列表；`limitations` 为局限文本列表；`files = {summary, comparison, report, daily:{code:file}, trades:{code:file}}`；`metadata = {generator, generated_at, python_version, pandas_version, numpy_version, note}`（`generated_at` 为唯一非确定字段）。
- `results`：逐只 `{code, summary, metrics, net_after_sell}`；`code` 归一化带前缀（如 `sh518880`）；`summary` 内含逐只字段：`code, requested_start, requested_end, start_date, end_date, initial_capital, buy_date, buy_price, shares, buy_amount, buy_cost, leftover_cash, final_close, final_equity, sell_cost, final_equity_after_sell, total_return, annualized_return, net_total_return, net_annualized_return, trading_days, calendar_days, net_after_sell, yearly`。
- **逐只 ETF 的 `results[i].summary["final_equity"]` 是持有期口径（未扣尚未发生的卖出费用）**，等于 `results[i].metrics["final_equity"]`；买入费用已扣，收益/年化/回撤/波动/Calmar 都取该口径。**`summary.json` 信封顶层没有 `final_equity`**（`final_equity` 在 `results[].summary` 里；不要写成“信封有顶层 `final_equity`”）。
- **逐只 `results[i].net_after_sell["final_equity"]` 是假设期末按收盘价卖出并扣卖出费用后的净权益**；`results[i].summary["final_equity_after_sell"]` 与之相等；`net_after_sell` 键：`sell_date, sell_price, sell_shares, sell_amount, sell_cost, final_equity, final_equity_after_sell, total_return, annualized_return`。净卖出是假设，不代表真的卖；`sell_cost` 含 `DEFAULT_PARAMS` 卖出费用（含印花税）。
- `etf_comparison.csv` 列（31 列，顺序固定）：`code, requested_start, requested_end, start_date, end_date, initial_capital, buy_date, buy_price, shares, buy_amount, buy_cost, leftover_cash, final_close, final_equity, total_return, annualized_return, max_drawdown, max_drawdown_peak_date, max_drawdown_trough_date, annualized_volatility, calmar, trading_days, calendar_days, sell_date, sell_price, sell_shares, sell_amount, sell_cost, final_equity_after_sell, net_total_return, net_annualized_return`。`final_equity` 未扣卖出费用；`final_equity_after_sell` 已扣；`net_total_return`/`net_annualized_return` 对应净口径；日期缺失时 CSV 为空串（如峰/谷日期为 None）。
- 读取规则：展示“期末权益/持有期收益”用 `final_equity`/`metrics`；展示“若期末卖出净权益”用 `net_after_sell["final_equity"]` 或 `final_equity_after_sell`；**两者不能混用**。股票报告与 ETF 报告互不混入各自数值。
- ETF 简化/局限：不套 stage、无择时；首日收盘买、持有到期末，不中途加减仓；无 T+1/涨跌停/停牌/成交量/盘口/折溢价；用 qfq 缓存；按统一保守成本（ETF 实际免印花税等差异未建模）；没有“哪只更好”的推荐；历史样本内。

### 3.6 `report.md`

股票报告所有数字来自 `summary`（不重算/不编造），章节含：回测概览（`范围` 行为 `全市场口径` 或 `--codes` 子集 N 只、**非全市场**、仅代表该子集）、绩效指标、FIFO 交易统计、11 个计数、年度、数据快照、非有限/阻断语义与警告、期末持仓、输出文件、局限与未验证事项（15 条；第 15 条为“范围与旧路径”：当前仅 CLI/后端、无 UI/定时/实盘；本轮不接 TuShare/其它行情 API/实时；旧 paper/pipeline 已迁移收盘成交、legacy 保留，见 `docs/rule-corrections.md`；Stage 4 独立、无真实旧账本；阶段 3 permanent/household/risk_study 未改）。报告中的“旧 paper/pipeline 已迁移”指旧 Stage 1 单标的信号链路与 Stage 2；**旧 `bubble/portfolio.py` 多标的资产配置不迁移**、仍按开盘/再平衡原口径（见 §7）。ETF 报告分持有期/净卖出两张表；ETF `report.md` 与 `summary.limitations` 亦披露无 UI、不接 TuShare、旧 paper/pipeline 已迁移/legacy、阶段 3 未改。最终阅读以 `summary.json`/CSV 原值为准；`summary.json` 不含 subset/codes 字段，`--codes` 范围用 `data_summary.stocks_in_universe` 与报告/CLI stdout 核对。

## 4. 用 AI / Skill 生成新 stage（步骤 + 示例）

**不接 API**：由你正在使用的任意 agent 读取 `skills/bubble-stage-author/SKILL.md`（及 `references/stage-v2-reference.md`）后完成访谈/填写/自检；本轮没有“AI 填公式”的网页或 API。

> **当前交付流程（2026-12-22 起，WorkBuddy + exe 人工导入）**：Skill 只生成独立的 `<stage_id>.stage.json` 文件（附件/下载或完整 JSON），**不要求项目文件夹、不写入 `stages/generated/`、不负责放置**。用户下载/保存后**人工导入 Bubble exe**，由 exe 校验并把 JSON 放到合适位置。下面的项目内 `validate` / `stock-backtest` 步骤是**可选增强/开发自测**，不是 Skill 交付前提；找不到项目时不要因此卡住。

### 4.1 让 agent 使用 Skill

1. **安装/交付 Skill**：WorkBuddy 可直接导入 `dist/bubble-stage-author.zip`（若只接受 `.skill`，用同目录 `bubble-stage-author.skill`）；也可把整个 `skills/bubble-stage-author/` 复制到 agent 技能目录或把 `SKILL.md` 路径交给它。复制时保留 `references/`。**不需要**把工作区切到 Bubble 项目根，也**不需要**给 Skill 目标文件夹。
2. **给 agent 清楚的想法**（示例提示词）：
   > 请使用 `bubble-stage-author` 把下面想法做成 stage v2 JSON **文件**，我之后自己导入 Bubble exe：只有上证指数收盘站上 20 日均线时才开仓；5 日均线在 20 日均线上方且成交量大于 5 日均量 1.5 倍时买入；收盘跌破 20 日均线止损；不设日内保护线（用远价占位并写明）；涨到买入价 +10% 止盈。请先确认假设；直接给我 `.stage.json` 文件，不要找项目文件夹、不要写入 `stages/generated`。
3. **agent 应先访谈/确认，再生成**：`stage_id`（如不冲突的新 id）、五条件的具体阈值/回看窗口/方向、是否接受示例与局限。可以要求它列出假设（“5 日线在 20 日线上方”不是“严格上穿”；若需严格金叉要另写 `shift` 组合）。
4. **交付独立文件**：`<stage_id>.stage.json` 作为附件/下载（或完整 JSON + 文件名）交付；**不写入 `stages/generated/`**、不要求用户提供目标文件夹。用户保存后人工导入 exe，由 exe 校验并放置到合适位置。若在项目内开发，可自行把该文件放到 `stages/generated/` 再走下面可选 CLI；这不是 WorkBuddy 流程的要求。完整 JSON 示例见 `stages/generated/examples/ma_cross_volume.stage.json` 与 `breakout_20.stage.json`，以及 Skill 正文/参考。
5. **可选项目校验**（有 Bubble 项目且用户要求时；exe 导入校验才是最终关卡）：

   ```powershell
   & $py -m bubble.stage4 validate stages/generated/<stage_id>.stage.json --json
   ```

   退出码 0 且 `ok:true` 才算静态校验通过；失败按 `errors[].path` 修 JSON（详见 Skill §5 与参考 §8），最多 5 轮，无法解决就停下报告。**找不到项目/解释器时不要反复找目录**：Skill 仍应交付已自检的独立文件，并写明“未运行项目校验器，以 exe 导入校验为准”。
6. **可选冒烟**（可选，先验证数据/输出）：

   ```powershell
   & $py -m bubble.stage4 stock-backtest `
     --stage stages/generated/<stage_id>.stage.json `
     --codes sh600000,sz000001 --start 20240102 --end 20241231 `
     --capital 100000 --out output/stage4/<stage_id>_smoke_run1
   ```

   然后打开 `output/stage4/<stage_id>_smoke_run1/report.md`、`summary.json`，核对候选/成交/非有限/警告。只报告真实输出。
7. **正式全市场**：用 §2.2 默认区间/资金、省 `--codes` 运行；耗时/结果以 Task 8 验证报告与实际运行为准。不要因为静态校验通过就说“策略有效/能赚钱”。
8. **交付报告**：独立文件名/附件、五条件复述、假设、校验状态（Skill 自检；可选项目校验退出码/JSON；是否已跑 exe 校验）、是否冒烟及实际输出、局限（示例不是推荐、样本内、K 线分未验证、qfq 近似、无 API/实时数据）、下一步“下载/保存 → 人工导入 Bubble exe → exe 校验并放置”。

### 4.2 示例（已提供、已校验）

`stages/generated/examples/ma_cross_volume.stage.json` 与 `breakout_20.stage.json` 是 **仅示例、非推荐**：

- `ma_cross_volume`：`open_condition` = `market_close > ma(market_close,20)`；`buy_condition` = `ma(close,5) > ma(close,20)` 且 `volume > ma(volume,5) * 1.5`；`stop_loss` = `close < ma(close,20)`；`close_condition` 向下 `entry_price`；`take_profit` 向上 `entry_price * 1.10`。注意它是“5 日线在 20 日线上方”的状态，不要求当日刚上穿；引用 `market_close` 所以需要 2010–2025 指数。
- `breakout_20`：`open_condition` = `1 == 1`；`buy_condition` = `close > highest(shift(close,1),20)` 且 `volume > ma(volume,20)`；`stop_loss` = `close < entry_price * 0.95`；`close_condition` 向下 `entry_price`；`take_profit` 向上 `entry_price * 1.15`；不引用外部市场列，因此不要求指数/广度。

> 示例提示：`breakout_20` 的 `stop_loss`（`close < entry_price * 0.95`）在当前组合下**实际不可达**——`close_condition`（向下 `entry_price`）先评估，`close < entry*0.95` 必有 `low <= close < entry`，会先触发 `close_condition`；若它被阻断则不穿透、次日重评。保留该字段仅为演示任务指定示例，不是推荐组合；实际设计应避免更低的固定止损价被更早的 `close_condition` 抢先捕获（见 Skill 参考 §1）。这属于规则优先级语义，不是 schema 校验错误。

本次已用 `validate --json` 实际确认两个示例均 exit 0、`ok:true`；真实全市场回测/结果不在本 Task 7 文档中预填，见 `docs/stage4-validation-report.md`。

### 4.3 新增 stage 的禁止项

- 不写 Python/JS/Shell 策略代码、不写自定义表达式/函数、不把 `entry_timing`/`exit_timing`/`data_dependencies` 加进 stage；不用旧 `尾盘绝技` 公式或旧 7 字段 JSON 当模板；不静默近似不支持的指标；不覆盖已有文件；不把 `bonus_score` 写成买入条件或宣称有效；不承诺收益、不编造数字；不接 API/TuShare/实盘。完整访谈/字段/错误/DSL 详见 Skill。

## 5. 非有限、停牌与阻断语义（R9 口径）

这三类必须分清；`report.md` §7.4 与 `warnings`/`counts` 按此呈现：

1. **原始数据缺失/非法 → 硬失败**：必需行情/市场/广度列在 ready 行 NaN/±Inf、文件/列缺失、`amount` 被引用但缺列、日期/OHLC/成交量非法等；引擎报错 exit 2，不静默当 0/false，不写半成品（已存在的旧输出不受影响）。原始缺失不走算术宽限。
2. **停牌（无当日行或 `volume == 0`）**：不评估、不交易；持仓按最后可用收盘价盯市；不计 `holding_days`；不是 NaN 错误。被停牌阻断的已触发退出进入“阻断”处理（下一有效日重评）。
3. **有效数据算术非有限 → 不触发 + 计数**：除零、`0*inf`、溢出、目标价 ≤0/NaN/±Inf 等；该行该规则视为不触发；`counts.nonfinite_events` 累计，`nonfinite_by_rule` 与 `nonfinite_examples` 记录；默认不硬失败，`--strict-nonfinite` 时存在事件即 exit 2、不写产物。**目标价非有限/≤0 = 未触发，不消费退出路径**：之后仍按顺序评估 `take_profit`/`stop_loss`；`stop_loss` 为 OR，任一 ready 且有限的表达式为真即卖（另一条非有限只计数/不阻止）；入场（open/buy）的 nonfinite 计数覆盖全部已加载股票在区间日历 ready 行 × 每规则（含已持仓/退市/涨停股）；退出 nonfinite 只计实际被评估到的持有行（买入日 rel=0、停牌无行不评估；被阻断/已成交的日内规则之后的低优先级规则不评估/不计数）。`summary.counts.nonfinite_events` 是总数（无顶层 `nonfinite_events`）；`strict_nonfinite` 记录本次是否开启。
4. **已触发但被阻断 → 不穿透 + 计数**：`close_condition`/`take_profit`/`stop_loss` 已触发，但因跌停/停牌/成交价不合法无法成交 → 当日不再尝试更低优先级退出、不成交；分别计 `blocked_closes`/`blocked_take_profits`/`blocked_stops`（`blocked_buys` 为已选中但执行被拦的买入）；下一交易日按当时数据重新评估全部规则，**不保留委托、不顺延**。被阻断的 `close_condition` 不会换成 `take_profit` 或用收盘 `stop_loss` 兜底；`stop_loss` 被跌停阻断也不会再尝试别的。
5. 与上面的区别：原始缺失=硬失败；有效 nonfinite=不触发+计数；已触发被阻断=不穿透+计数。`--strict-nonfinite` 只把有效算术 nonfinite 变硬失败，不改变原始数据/阻断语义。

## 6. 已知限制与验证状态

### 6.1 当前验证状态

- Stage 4 离线实现/单元测试覆盖 schema、表达式、指标、复权/数据、模拟器、ETF、指标函数、report、CLI（见各 Task 报告；Task 6 Fix round 1 后报告记录 CLI/report **53 项**、Stage 4 合并 **1115 项**通过；真实小样本 CLI 冒烟通过）。
- **真实全市场 5368 只运行、ETF 4 只真实对比、qfq 24 只样本、运行时间/内存、最终全量测试 2960 passed：已完成并写入 `docs/stage4-validation-report.md`**（2026-12-21）。全市场 `ma_cross_volume`：5368 只/3700 日，期末 1,565.90、-98.43%、年化 -23.86%、MDD 98.43%，213.17s/1,155.2MB；`breakout_20`：期末 34.60、-99.97%、年化 -40.70%、MDD 99.97%，210.14s/1,077.7MB。**两示例近全亏是示例规则+默认成本（最低佣金/滑点/整手）主导，非引擎/数据错误，非推荐**；根因见验证报告 §5.4。qfq 24/24 全部 ≤1e-4（最大 1.6432e-5，中位 1.2181e-6）。ETF 4 只与 Task 4 数值一致。
- **Task 8 产物路径**：真实运行输出先放 `output/stage4/<具体子目录>`（或工作区外临时目录），再复制 JSON/CSV/Markdown/console 到 `docs/superpowers/plans/phase4-briefs/validation-artifacts/stage4/`；**不可直接 `--out docs/...`**（受保护源码树；见 §2.4）。`--codes` 子集结果不得写成全市场。验证证据约 104MB/128 文件；完整清单见验证报告/产物 manifest。
- 当前阶段已知事实：本地数据止于 2025-03-31；当前仅 CLI/后端，无 UI/定时/实盘、无完整 GUI/exe；本轮不接 API/TuShare/实时数据；Stage 4 独立、无真实旧账本；无真实 `data/portfolio`/`data/paper` 账本。

### 6.2 已知限制（报告/验证也会披露）

- **样本内**：历史模拟，不做样本外/滚动稳健性；不构成收益承诺，也不构成投资建议。
- **前复权近似**：本地 `stock data/` 用前收盘价链式 qfq（末日锚定），与交易所/baostock 前复权非逐分一致；不单独发现金分红；Task 8 qfq 样本 24/24 只完成、全部 ≤1e-4（最大 1.6432e-5，sz300059；各股最大偏差中位 1.2181e-6），覆盖主板/创业板/科创板，详见验证报告 §4。
- **K 线分仅排序、未验证**：`bonus_score` 沿用 `bubble.patterns.detect_patterns`（0/1/2），只用于资金不足时 k 选择/排序与审计；不是买入前提，不宣称 alpha；不做形态有效性对照（后续单独研究）。
- **ST/退市/板块近似**：ST 按当行 `股票名称` 含 `ST/*ST` 推断，非官方历史清单；退市整理含“退”的行不新买、只按板块阈值卖；创业板 2020-08-24 前 9.7%/后 20%，科创板 20%，北交所 30%，主板 9.7%、ST 5%；阈值按成交价相对 qfq `prev_close` 含边界判断；未建模 IPO 首日无涨跌幅、临停等。
- **广度近似**：`breadth.csv` 为阶段 1 固定阈值口径，不重算；`limit_down_count` 不含 ST、创业板历史阈值未日期感知；引用时报告披露并给 warnings。
- **成交/成本简化**：买入/止损按收盘价（盘后固定价格假设）；平仓/止盈按 high/low/open 区间；无盘口、排队、成交量/流动性限制、冲击成本；100 股整手、T+1、停牌/涨跌停、DEFAULT_PARAMS 成本；不调低成本；ETF 按统一保守成本（卖出印花税也计）。
- **组合约束**：单只单仓、整仓卖、不加仓/不调平/不部分止盈；无做空/融资/杠杆；不强制期末平仓，期末按最后可用收盘估值；数据提前终止/退市/长期停牌持仓可能无法退出并按最后收盘估值/单列；卖出回款当日可用；未用现金留存；不把低分份额强塞给高分。
- **价格目标限制 v1**：`close_condition.price` / `take_profit.price` 只能用 `entry_price/open/prev_close` + 常量四则运算；不支持 ATR/波动率动态目标、分批止盈、移动止盈；`stop_loss` 可用 MA/ATR 等条件（但不能用当日 high/low 作为目标价的未来信息）。`high/low` 只用于触发判断。
- **数据/更新**：`stock data/`、指数/广度/ETF 缓存只读；`breadth` 旧口径；未接 API/TuShare；更新数据须 WorkBuddy 补数并重新校验覆盖；不保证 2025-04 之后数据。ST 逐行名称、退市/长期停牌、历史制度变化都是近似。
- **ETF 简化**：不套 stage/无择时；首日收盘买、持有到期末；不建模 T+1/涨跌停/停牌/成交量/盘口/折溢价/跟踪误差/管理费/分红再投资；净卖出为期末一次性假设（扣统一卖出费用，含印花税）；`trades_<code>.csv` 不写卖出行；无“哪只更好”的结论。
- **范围与旧路径（I-2 口径，报告/局限同步披露）**：当前仅 CLI/后端，**无 UI**、无定时任务/实盘/完整 exe；本轮**不接 TuShare**、不接其它行情 API/实时数据。**旧 paper/pipeline 已迁移**至收盘成交规则（旧 Stage 1 单标的信号链路与 Stage 2；legacy 语义保留，见 `docs/rule-corrections.md`）；**旧 Stage 1 多标的资产配置 `bubble/portfolio.py` + `tests/test_portfolio.py` 不迁移**，仍按首日开盘建仓/下一交易日开盘再平衡；Stage 4 独立、不调用旧账本，V0.1 **无真实旧账本**。阶段 3 `permanent` / `household` / `risk_study` **未改**（永久/家庭仍按阶段 3 批准口径，风控 overlay 未验证/默认关闭）。
- **不能保证**：策略有效、K 线形态有效、实盘可执行、未来收益、数据逐分正确、全市场运行时间/内存；未验证事项见验证报告。

## 7. 旧路径迁移说明（与 Stage 4 的关系）

- 旧 Stage 1 **单标的信号链路**（stage/formula/signal/engine/pipeline/尾盘绝技）与 Stage 2 `paper` 已按用户 2026-12-21 21:25 决定改为收盘成交；详见 `docs/rule-corrections.md` 与 Task A/B 报告。**Stage 4 是隔离的新引擎，不调用旧 `engine.py`/`paper.py`**，旧路径仍作为旧 CLI/测试资产保留。
- **不迁移**：旧 Stage 1 多标的资产配置 `bubble/portfolio.py` + `tests/test_portfolio.py` 仍是“首日开盘建仓、期间末收盘信号、下一交易日开盘（`open_qfq`）再平衡”的资产配置口径，不属于 stage 信号驱动迁移，未改；不要把“旧 Stage 1 已迁移”说成包含它。阶段 3 `permanent.py`/`household.py`/`risk_study.py` 是独立实现，同样未改。
- `paper`：无次日 pending（`state.pending_order` 新运行恒 `null`；非空旧状态加载/运行/`status`/`promote` 显式拒绝，不静默迁移——V0.1 无真实 `data/paper` 账本）；同日收盘成交（首日可成交）；`orders.csv` 保持 **6 列** `order_date,exec_date,side,shares,status,reason`，`order_date=exec_date=T`；`pending_order` 旧“8 列”是历史误写；`stop_loss_price` 不再成交；`take_profit_price` 仍为盘中止盈；风控 `clear/reduce` 同日收盘；同日至多一笔、owner 卖出后同日不回买；事件/CSV/晋级按新口径（见 Task B 报告）。`run` 输出“下一委托：无（不生成次日委托，成交均在 T 日收盘）”，`status` 输出“次日委托 无（成交均在 T 日收盘）”。
- `Stage 1`：timing 仅 `收盘`；`signal_depends_on_close=true + 收盘` 合法；`stop_loss` 收盘价卖；`take_profit_price` 仍日内；旧 `stop_loss_price` 弃用；`pipeline`/报告按收盘；旧 `尾盘绝技*.json` 的 timing 元信息已改收盘，策略条件原文保留；旧 `docs/stages/尾盘绝技.md` 保持历史原文。
- **不改**：阶段 3 `permanent.py`/`household.py`/`risk_study.py`（永久组合月末再平衡/贡献日仍按批准口径开盘执行；家庭/风控研究不变）；`config/risk_rules.json` 候选阈值仍未验证、不建议默认启用；旧 `尾盘绝技` 策略正文不重写；旧 `docs/stage-formula-standard.md` 仅历史归档。
- 旧 runbook 中的过时 next-open/pending 操作说明已按 Task 7 在关键章节更正；旧设计正文保留并加顶部勘误。历史 `output/` 报告可能保留旧文案，不代表当前规则。

## 8. 常见排查

| 现象/报错关键字 | 原因 | 处理 |
|---|---|---|
| `validate` 报 `$` | 文件后缀不是 `.stage.json`、JSON 语法/编码错、顶层非对象、`NaN`/`Infinity`、嵌套过深、文件不存在 | 按 Skill §5/参考 §8 修文件或路径；不要猜字段 |
| `validate` 报某键路径且 message 含“重复键” | 同一 JSON 对象重复写了该键（如 `name`、`take_profit.price`）；**不是 `$` 根错误** | 按该路径只保留一个键；重复键检测在字段校验之前，后者覆盖前者但仍报错 |
| `buy_condition[0]` 报列/函数/括号 | 表达式用了不允许列/函数、缺括号、链式比较、布尔/数值类型错，或 `entry_price`/`holding_days` 用在 entry | 按 `errors[].path` 改表达式；price 只能用 `entry_price/open/prev_close` 与四则 |
| `take_profit.direction` 错 | 写 `down` 或非 `up` | 止盈只能 up；向下平仓放 `close_condition` |
| 回测报数据覆盖/缺文件/缺列 | 指数/广度/行情/ETF 缓存覆盖不足、缺行、缺 amount/必需列、`start`/`end` 越界 | 检查 §1 数据覆盖与引用；补数、延后区间，或用 `--data-dir` / `--index-path` / `--breadth-path` / `--etf-cache-dir` 指向新数据；不伪造数据；原始缺失是硬失败 |
| 回测报 `非有限` 或 `strict_nonfinite` | 有效算术产生 NaN/Inf（除零等）且开启 strict | 看 `summary.warnings`/`nonfinite_examples`；修公式（避免除零/≤0 目标）或不加 `--strict-nonfinite`（默认计数不触发） |
| `输出目录已存在` | `--out` 已存在（含空目录）且未 `--overwrite` | 换新目录/新时间戳；只有确认整体替换 `output/stage4/<具体目录>` 才用 `--overwrite` |
| `--out`/`--overwrite` 路径被拒绝 | 工作区内只允许 `output/stage4/<具体子目录>`；`output/`、`output/stage4/` 根、`output/<其它>`、任何源码/测试/文档/配置/stages/skills 树（含嵌套目录，如 `docs/superpowers`、`bubble/stage4`）、只读数据目录、工作区根/上级、cwd/上级均拒绝（无论是否 `--overwrite`） | 改用 `output/stage4/<具体子目录>` 或默认路径；工作区外临时目录可。Task 8 先输出 `output/stage4/<子目录>` 再复制到 `docs/.../validation-artifacts/`；不要直接 `--out docs/...` |
| `--codes` 被说成全市场/报告标题不同 | I-1/M-2 修复后 `report.md` 标题中性、§1 `范围` 行与 CLI stdout 明示子集；`summary.json` 不含 subset 字段 | 子集结果不得当全市场验收；范围用 `data_summary.stocks_in_universe` 与 report/CLI 核对；全市场运行省略 `--codes` |
| 无候选/成交为 0 | 公式条件太严、预热/数据不足、区间无行情、全是贵票/被拦 | 读 `candidates.csv`、`warnings`、`data_summary`；先小样本/核对阈值；不要改数据/引擎凑结果 |
| `selected` 与 `rank <= k` 不一致 | 正常：rank 是排名，selected 是 k 规则选中（k 可缩减） | 以 `selected` 字段为准，不用 rank 推断 |
| `summary.json` 找不到 `final_equity`/`nonfinite_events` | 股票 summary 无顶层这两个键 | 用 `metrics.final_equity` / `counts.nonfinite_events`；ETF 用 `results[].summary` 与 `net_after_sell`（见 §3.5） |
| ETF `final_equity` 两个数不同 | 持有期（未扣卖费）vs 净卖出（扣卖费） | 按列名/字段区分，不混用；看 `etf_comparison.csv` |
| 全市场慢/内存高 | 5368 只全历史、每日指标/信号/候选 | 用 `--codes` 子集先调试；全市场实测约 210–213s、峰值 RSS 1.08–1.16GB（Task 8）；不要用子集结果冒充全市场 |
| 找不到旧的 `paper`/`pending` 流程 | Stage 4 无 `paper` 子命令；旧 `paper` 已迁移且无真实账本 | Stage 4 用 `stock-backtest`/`etf-backtest`；旧路径见 §7 / `docs/stage2-runbook.md` |

## 9. 相关文件与边界

- 设计与裁定：`docs/superpowers/specs/2026-12-21-bubble-阶段4-构思自动化与全市场模拟-design.md`。
- 规则勘误/迁移：`docs/rule-corrections.md`；Task A `task-A-report.md`、Task B `task-B-report.md`。
- Stage 4 实现报告：`task-1-report.md`（expr）、`task-2-report.md`（schema）、`task-3-report.md`（local_data）、`task-4-report.md`（metrics/ETF）、`task-5-report.md`（simulator）、`task-6-report.md`（report/CLI）。
- Skill：`skills/bubble-stage-author/SKILL.md`、`references/stage-v2-reference.md`；示例：`stages/generated/examples/ma_cross_volume.stage.json`、`breakout_20.stage.json`。
- 真实验证：`docs/stage4-validation-report.md`（全市场/ETF/qfq/运行时间/最终测试；示例近全亏根因 §5.4）；`docs/superpowers/plans/phase4-briefs/validation-artifacts/stage4/`（128 文件/约 104MB 原始证据）。
- 旧路径：`docs/stage2-runbook.md`、`docs/stage3-runbook.md`、`docs/stage-formula-standard.md`（顶部勘误）；旧设计文档（顶部勘误）。

**声明**：历史样本内回测，不构成收益承诺或投资建议；K 线分未验证；前复权近似；本地数据止于 2025-03-31；当前仅 CLI/后端，无 UI、无定时/实盘/exe；本轮不接 API/TuShare/实时数据。旧 paper/pipeline 已迁移至收盘成交规则（旧 Stage 1 单标的信号链路与 Stage 2；legacy 保留，见 `docs/rule-corrections.md`）；旧 Stage 1 多标的资产配置 `bubble/portfolio.py` 不迁移（仍按开盘/再平衡原口径）；Stage 4 独立、无真实旧账本；阶段 3 permanent/household/risk_study 未改。只在 `output/stage4/<具体子目录>`（或工作区外临时目录）写运行产物；不写真实 `data/portfolio`/`data/paper`。
