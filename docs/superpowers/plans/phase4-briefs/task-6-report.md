# Task 6 报告：Stage 4 report + CLI + `__main__`

- **状态**：**完成（含 Fix round 1）**。独立 review 结论 `Needs fixes`（无 Critical；Important I-1/I-2 + Minor M-1/M-2/M-3）已全部修复并复测：定向 **53 项**全绿（report 28 + cli 25）、Stage 4 合并 **1115 项**全绿、真实本地数据小样本 CLI 冒烟复跑通过；真实全市场验收留给 Task 8。修复明细见 §4.3 / §5.4。
- **实现者**：impl-stage4-cli（子代理；本任务未派发子代理）。
- **时间**：2026-12-21 22:12 ~ 22:26 初版；22:32 ~ 22:48 Fix round 1（Asia/Shanghai）。
- **工作区**：`C:\Users\July Workshop\Desktop\Target\Bubble V0.1`（非 git；未 `git init`/commit/push）。
- **依据**：`docs/superpowers/plans/phase4-briefs/task-6-brief.md`；设计 `docs/superpowers/specs/2026-12-21-bubble-阶段4-构思自动化与全市场模拟-design.md` §5–§10、§14.1、§16；Task 2/4/5 报告；当前 `bubble/stage4/{schema,simulator,etf,local_data}.py`；Lead 的 Task 6 任务消息（含输出文件命名、可选 data flags、覆盖/原子写要求）；Lead 转发的 **Task 5 复核裁定 I-1 / I-2 / I-3**（2026-12-21 22:2x）；Lead 转发的 **Task 6 独立 review（Needs fixes：I-1/I-2 + M-1/M-2/M-3）**（2026-12-21 22:32）。
- **只写 owned 文件**：
  - `bubble/stage4/report.py`（新增，1,307 行 / 68,081 字节）
  - `bubble/stage4/cli.py`（新增，714 行 / 32,696 字节）
  - `bubble/stage4/__main__.py`（新增，14 行 / 475 字节）
  - `tests/test_stage4_report.py`（新增，1,287 行 / 28 用例）
  - `tests/test_stage4_cli.py`（新增，1,477 行 / 25 用例）
  - `docs/superpowers/plans/phase4-briefs/task-6-report.md`（本文件）
  - 未改 `bubble/stage4/__init__.py`、其它 Stage 4 模块、旧模块/旧测试、`data/`、`stock data/`、ledger、设计、计划、其他报告；未联网；未写真实 `data/portfolio`/`data/paper`；真实冒烟输出写在 `output/stage4/_task6_fix_smoke/`（允许的输出位置）并在运行后删除，`output/stage4/` 已在恢复为空后移除；初版 `_task6_smoke/` 也已删除。

---

## 1. 交付物

| 文件 | 内容 |
|---|---|
| `bubble/stage4/report.py` | `write_stock_outputs` / `write_etf_outputs`：严格 JSON、CSV（ISO 日期、稳定列序、空表表头）、中文 Markdown 报告、原子文件写、输出目录保护、失败清理 |
| `bubble/stage4/cli.py` | `build_parser` / `main`：恰好 `validate` / `stock-backtest` / `etf-backtest`；参数校验、中文错误（stderr）、退出码 0/2、临时目录整体替换、`--overwrite` 安全保护、中文摘要 |
| `bubble/stage4/__main__.py` | `raise SystemExit(main())`（`python -m bubble.stage4 ...`） |
| `tests/test_stage4_report.py` | 28 用例：产物集合/严格 JSON/CSV 取值与列序/report.md 语义/空表/非有限/覆盖保护/落盘前失败/写失败清理/确定性/ETF 双口径/子集范围说明/ETF 请求区间交叉校验 |
| `tests/test_stage4_cli.py` | 25 用例：parser 默认值、help、validate、stock/etf 端到端、`--codes`、`--strict-nonfinite`、index/breadth/etf-cache 可选路径、覆盖与安全保护（含嵌套源码目录/共享输出根）、默认输出、失败无半成品、回滚、深嵌套 JSON、子进程退出码 |

接口与计划精确一致：

```python
# bubble/stage4/report.py
def write_stock_outputs(result: SimulationResult, out_dir: str | Path, *, codes: Sequence[str] | None = None) -> Path
def write_etf_outputs(results: Sequence[EtfResult], *, out_dir: str | Path, start: str, end: str, initial_capital: float) -> Path

# bubble/stage4/cli.py
def build_parser() -> argparse.ArgumentParser
def main(argv: Sequence[str] | None = None) -> int

# bubble/stage4/__main__.py
raise SystemExit(main())
```

`report.py` 的 `__all__ = ["write_stock_outputs", "write_etf_outputs"]`；`cli.py` 的 `__all__ = ["build_parser", "main"]`。报告函数按鸭子类型校验输入（`SimulationResult` / `EtfResult` 必需属性 + DataFrame/dict 类型），不要求严格 `isinstance`，便于测试替身；对真实 dataclass 正常使用。

> **兼容性说明（M-2 修复）**：`write_stock_outputs` 新增 **keyword-only 可选**参数 `codes`（默认 `None`），原计划的两参数调用完全兼容（`write_stock_outputs(result, out_dir)` 不变）。`codes` **仅**用于 `report.md` 的范围说明（`--codes` 子集时明示“非全市场、结果仅代表该子集”）；`summary.json` 仍严格等于 `result.summary`（不新增 subset/codes 字段），CSV / 指标 / 其它产物不变。CLI 的 `stock-backtest` 会把 `--codes` 解析结果传入；`codes=None` 表示全市场口径。

---

## 2. CLI 契约

### 2.1 子命令 / flags / 默认值

`build_parser()` 的子命令**恰好** `validate`、`stock-backtest`、`etf-backtest`（argparse `required=True`；`overview` / `paper` / `permanent` 等均非法，退出 2）。`prog="python -m bubble.stage4"`，带中文 description / epilog 示例。

**`validate STAGE_PATH [--json]`**

- 位置参数 `STAGE_PATH`；`--json` 可选。不联网、不读行情、不执行表达式、**不写任何文件**（测试对 tmp 目录前后快照逐字节比较，且 cwd 下不产生 `output/`）。
- 合法：退出 `0`。人类可读 stdout：`校验通过：<stage_id>（<name>）`、`来源：<path>`、离线静态校验说明。
- 非法：退出 `2`。
  - 人类可读：`--json` 未给时 stderr 为 `错误：` + `str(StageValidationError)`（含 `Stage v2 校验失败`、每条 `- path: message`）+ 修改提示；stdout 为空。
  - `--json`：**stdout 仅输出一行 JSON** `{"ok": false, "stage_id": ..., "errors": [...], "warnings": []}`；`errors` 直接取 schema 的 `errors`（相对 JSON 路径，如 `name`、`entry_timing`、`buy_condition[1]`、`close_condition.price`；根错误 `$`），每项恰 `{"path","message"}`；`stage_id` 取 `exc.stage_id`（可能为 `null`）；同时 stderr 一行 `错误：stage 校验失败（N 项错误）；stage_id=...；来源：...`。
  - **OSError**（如文件不存在 / 是目录）：`ok:false`，`stage_id:null`，`errors:[{"path":"$","message":"无法读取 stage 文件 <path>：<原因>"}]`；人类模式 stderr `错误：...` 含路径。**RecursionError / 未预期异常**同样转成 `$` 根错误，**绝不打印 traceback**；`--json` 时仍给机器可读 JSON。
  - `--json` 成功：`{"ok": true, "stage_id": "<id>", "errors": [], "warnings": []}`；`warnings` 恒 `[]`（schema 无警告概念）。
- 文件名/扩展名/JSON 语法/重复键/`stage_id` 与文件名不一致等由 `load_stage_file` 的 `StageValidationError` 处理，CLI 不重复实现规则。

**`stock-backtest`**

| flag | 默认 | 说明 |
|---|---|---|
| `--stage PATH` | 必填 | stage v2 文件（`*.stage.json`） |
| `--start` | `20100104` | 含端点；接受 `YYYYMMDD` / `YYYY-MM-DD`；规范化为 ISO 传给 `run_stock_simulation` |
| `--end` | `20250331` | 同上 |
| `--capital` | `100000.0` | `type=float`；有限正数（`0`/负/`nan`/`inf` 返回 2） |
| `--out DIR` | `output/stage4/<stage_id>_<YYYYMMDD_HHMMSS>` | 见 §2.2 |
| `--codes` | 无（全市场） | 逗号分隔子集（`sh600000,sz000001` 或裸 6 位；去空白、忽略空 token；空列表报错）；交给 `run_stock_simulation(codes=...)`，数据层归一化/校验 |
| `--strict-nonfinite` | 关 | 透传 `strict_nonfinite=True`；存在事件时模拟器 `ValueError` → 退出 2、无输出 |
| `--overwrite` | 关 | 允许整体替换已存在输出目录（见 §2.2） |
| `--data-dir DIR` | `local_data.STOCK_DATA_DIR` | 可选（测试/调参）；不改变默认全市场行为 |
| `--index-path PATH` | `local_data.DEFAULT_INDEX_PATH` | 可选；仅表达式引用 `market_close` 时读取 |
| `--breadth-path PATH` | `local_data.DEFAULT_BREADTH_PATH` | 可选；仅引用 `up_count` / `limit_down_count` 时读取 |

成功：退出 `0`，stderr 为空，stdout 中文摘要（见 §3.4），输出目录 7 个文件。失败（stage 校验、数据/参数、写盘、strict）：退出 `2`，stdout 为空，stderr `错误：...`（中文，尽量含路径/代码/日期），不打印 traceback，**不产生最终输出目录与临时残留**。

**`etf-backtest`**

| flag | 默认 | 说明 |
|---|---|---|
| `--codes` | `518880,511010,510300,510880` | 逗号分隔；经 `run_etf_buy_hold` 归一化（`sh...`/`sz...`）并保序去重 |
| `--start` / `--end` | `20140102` / `20250331` | 请求区间（含端点；须落在缓存覆盖内；不静默缩短） |
| `--capital` | `100000.0` | 每只 ETF 独立起算；有限正数 |
| `--out DIR` | `output/stage4/etf_<YYYYMMDD_HHMMSS>` | 见 §2.2 |
| `--etf-cache-dir DIR` | `local_data.ETF_CACHE_DIR` | 可选（测试/调参） |
| `--overwrite` | 关 | 同 stock |

成功：退出 `0`，stderr 为空，stdout 两张中文对比表（持有期口径 / 净卖出口径）+ 输出目录/文件 + 声明；失败：退出 `2`、stderr 中文、stdout 为空、无半成品。

### 2.2 `--out`、覆盖与原子写

- **默认输出**：`--out` 可省略；按**当前工作目录**生成 `output/stage4/<stage_id>_<YYYYMMDD_HHMMSS>`（ETF 为 `etf_<...>`）；同一秒内默认路径已存在时自动加 `_2`、`_3`…（不覆盖）。显式 `--out` 原样使用（相对路径相对 cwd）。
- **默认拒绝覆盖**：显式 `--out` 只要已存在（目录——哪怕空目录——或文件）且无 `--overwrite`，在加载/计算前即报错退出 2：`输出目录已存在：<out>；不会覆盖已有输出（请换一个 --out 目录，或加 --overwrite 显式覆盖）`；旧内容不变。目标是文件时报 `输出路径已存在且不是目录...`。
- **`--overwrite`**：允许整体替换已存在**目录**（先算完并写临时目录；旧目录先 rename 为同级 `.name.old-<uuid>` 备份，临时目录 rename 为最终目录，成功后删除备份；提交失败则回滚备份）。旧目录中的无关文件不会保留（输出目录即新产物）。目标是已存在文件时仍拒绝。
- **安全保护（Fix round 1 / I-1 收紧；与是否 `--overwrite` 无关）**：`_resolve_out` 在加载 / 计算前把 `--out` 解析为真实路径（`Path.resolve()`，含 `..` 归一化）并按下列规则拒绝（exit 2，不创建任何输出）；用假 `_WORKSPACE_ROOT` 的测试覆盖，绝不触碰真实受保护目录：
  - **只读数据目录（任何模式）**：`<workspace>/stock data`、`<workspace>/data`、`<workspace>/.workbuddy` 及其任意后代——即使新目录 / `--overwrite` 也绝不写入；
  - **工作区内只允许 `output/stage4/<严格子目录>`**：`bubble/`、`tests/`、`docs/`、`stages/`、`config/`、`skills/`、`.workbuddy/` 等源码 / 测试 / 文档 / 配置 / 数据目录的**根与任意后代**（如 `bubble/stage4`、`docs/superpowers`、`tests/__pycache__`、`stages/generated/examples`、`skills/bubble-stage-author`）、工作区根、`output/`、`output/stage4/` 本身、`output/` 下不属于 `stage4/` 的子目录——**无论是否 `--overwrite`、无论目标是否已存在**一律拒绝（无 `--overwrite` 时也不允许在源码树里新建目录 / 写产物；`--overwrite` 也不能整目录 rename 这些路径）。`output/stage4/<具体子目录>` 正常可用（新建或 `--overwrite` 替换）；
  - **`--overwrite` 额外保护**：不允许目标为工作区根 / 其上级（如 `C:\...\Target`）或当前工作目录 / 其上级；允许 `output/stage4/` 下的严格子目录或工作区外目录；
  - **工作区外**：任意非受保护目录（pytest `tmp_path`、系统临时目录、用户显式指定的外部 `--out`）仍允许，用于测试 / 显式输出。因此 **Task 8 不能把 `--out` 直接指向 `docs/.../validation-artifacts/`**；请输出到 `output/stage4/<子目录>` 或工作区外临时目录后再复制到 artifacts（见 §7.3）。
  - Fix round 1 之后工作区根下的临时目录（如初版 `_task6_smoke/`）也不再被接受；复跑冒烟改在 `output/stage4/_task6_fix_smoke/`（随后删除并把空的 `output/stage4/` 一并移除）。
- **原子写**：`run_*` 完成 → 写同级临时目录 `.<out.name>.staging-<随机>`（`report.write_*` 写完整 7 个文件）→ `os.rename` 整体提交。计算失败、写入失败、提交失败均清理临时目录；若本次是 `--overwrite` 且旧输出存在，旧输出保持原样（有测试：写盘失败时旧 `summary.json`/`report.md` 字节不变）。
- `report.write_*` 自身：输出目录必须不存在或为空（已有空目录可写，供 CLI staging）；非空目录 / 文件目标抛 `FileExistsError`；单文件用同目录临时文件 + `os.replace`；中途失败清理本次已写文件（新建目录若空则删除）；**所有 JSON/CSV/Markdown 先在内存序列化**（非有限/非 JSON/缺列等错误发生在创建目录之前）。
- 输出目录父目录不存在时自动创建（在写阶段）。

### 2.3 退出码与异常边界

- `main(argv)`：`argparse.parse_args` 的语法级错误（未知子命令、缺必需 flag、非数值 `--capital` 等）按 argparse 惯例抛 `SystemExit(2)`；`--help` 抛 `SystemExit(0)`（`python -m bubble.stage4 --help` 实际退出码 0）。这与仓库现有 CLI（`bubble/main.py` 等）一致。
- 领域错误（stage 校验失败、日期/资金/codes 非法、数据覆盖/缺文件、strict 非有限、写盘 OSError 等）由 `main` 捕获并**返回 2**（不抛异常、不打印 traceback）；stage 错误 `错误：` + `str(exc)`；其它 `错误：<消息>`；未预期异常也兜底为 `错误：内部错误（<类型>）：<消息>`（无 traceback）。
- `validate` 自包含处理所有异常（含 `--json` 机器输出）；stock/etf 失败时已打印的 stdout 为空（摘要在全部成功后打印）。
- 本任务未加 `--json` 给回测、未加 `--limit-stocks`、未改旧 CLI；`--data-dir`/`--index-path`/`--breadth-path`/`--etf-cache-dir` 为测试/调参可选覆盖。

---

## 3. 输出 schema

### 3.1 股票产物（`write_stock_outputs` / `stock-backtest`）

输出目录恰 7 个文件（无隐藏临时/备份残留）：

| 文件 | 内容 / 列（顺序固定） |
|---|---|
| `summary.json` | **严格等于 `result.summary`**（`ensure_ascii=False, allow_nan=False, indent=2`，末尾换行；未增删字段）；键：`stage_id, stage_name, start_date, end_date, initial_capital, metrics, yearly, trade_stats, counts, data_summary, warnings, strict_nonfinite, nonfinite_examples, nonfinite_by_rule` |
| `daily_equity.csv` | `date, cash, market_value, equity, positions_count`（每市场交易日一行） |
| `trades.csv` | `date, code, side, price, shares, cost, reason, entry_price, holding_days, pattern_score, rank, target_amount`（`reason`：买入 `entry`；卖出 `close_condition` / `take_profit` / `stop_loss`；`cost` 为该笔费用金额） |
| `candidates.csv` | `date, code, bullish_engulfing, harami, harami_cross, bonus_score, rank, selected, reason, target_amount`（`reason ∈ selected / not_selected_score / unaffordable / blocked_buy`） |
| `positions.csv` | `code, shares, entry_date, entry_price, last_close, market_value, holding_days`（期末未平仓） |
| `yearly.csv` | `year, start_date, end_date, start_equity, end_equity, return, max_drawdown, trading_days`（来自 `summary["yearly"]`；**空 yearly 也写表头**） |
| `report.md` | 中文报告（见 §3.3；标题 `# Stage 4 选股回测报告`，第 1 节含“范围”行：全市场口径 / `--codes` 子集） |

- CSV 用 UTF-8（无 BOM）、`\n`；列顺序取模拟器 DataFrame 列序（= 上表；`STOCK_TABLE_COLUMNS` 再校验必需列存在，不做字母排序）；所有日期列（`date`/`entry_date`）转 ISO `YYYY-MM-DD`；数值为程序原值（不四舍五入）；布尔写 `True`/`False`；空表保留表头；完全无列的 DataFrame 也按上表稳定表头输出。
- 消费键口径（按 Task 5 报告与裁定）：`counts["nonfinite_events"]`（**不是**顶层）；`metrics["final_equity"]`（**不是**顶层 `final_equity`）；`counts` 仅有分项 `blocked_closes` / `blocked_take_profits` / `blocked_stops` / `blocked_buys`（**无聚合 `blocked`**）；`yearly`、`trade_stats`、`data_summary`、`warnings`、`nonfinite_by_rule`、`nonfinite_examples` 均按 Task 5 §2.2。
- 非有限/阻断语义按裁定 I-3 写入报告（§3.4、§4.1）。
- **范围（M-2）**：`write_stock_outputs(result, out_dir, *, codes=None)` 的 keyword-only 可选 `codes` 仅影响 `report.md`：`None` → “全市场口径”；传 `--codes` 子集（非空字符串序列；CLI 解析后传入）→ 第 1 节范围行写“`--codes` 子集（N 只指定：…；**非全市场**，结果仅代表该子集）”，`report.md` 不把子集结果称作全市场。`summary.json` 仍严格等于 `result.summary`（**不含** subset/codes 字段），CSV 与指标不变（测试：同一 result 带/不带 codes 写出的 6 个机器文件逐字节相同，仅 `report.md` 不同）；子集范围以 `report.md`、CLI stdout 与 `data_summary.stocks_in_universe` 为准。`codes` 非法（空序列、字符串、非字符串元素）在落盘前失败。
- 缺 summary 顶层键 / 缺 counts 键 / 表缺列 / 值非 JSON 安全 → `ValueError`；summary 含非有限 float → `ValueError`（`allow_nan=False`，消息含原始原因）；非 JSON 类型 → `TypeError`；均在创建任何输出前失败。

### 3.2 ETF 产物（`write_etf_outputs` / `etf-backtest`）

**命名说明（重要）**：本实现按 **Lead 的 Task 6 任务消息** 命名：`summary.json`、`etf_comparison.csv`、`daily_<code>.csv`、`trades_<code>.csv`、`report.md`。计划正文（`task-6-brief.md` 第 55 行 / 计划第 276 行）曾写 `etf_summary.json`、`etf_<code>_daily.csv`；**未生成这两个别名**。已向 Lead 发消息确认；Task 7/8 请以此为准（若 Lead 要求别名，只需在 `_etf_output_texts` 增补、改动很小）。

对每只 ETF（`code` 为归一化 `sh...`/`sz...`，须匹配 `^[a-z]{2}\d{6}$` 以安全用于文件名；重复代码拒绝）：

| 文件 | 内容 / 列 |
|---|---|
| `summary.json` | 机器可读**信封**（严格 JSON；顶层恰 `schema_version, kind, requested, effective, results, warnings, limitations, files, metadata`；见下） |
| `etf_comparison.csv` | 每只 ETF 一行（保序）；列见下 |
| `daily_<code>.csv` | `date, cash, market_value, equity`（该 ETF 区间内每交易日一行；持有期口径） |
| `trades_<code>.csv` | `date, code, side, price, shares, cost, reason`；**恰 1 行买入**（`side=buy`、`reason=buy_and_hold`）；**不写卖出成交行** |
| `report.md` | 中文对比报告（见 §3.4） |

`summary.json` 信封：

```json
{
  "schema_version": 1,
  "kind": "etf_backtest",
  "requested": {"codes": ["sh518880", "sh510300"], "start": "2024-01-02", "end": "2024-01-05", "initial_capital": 100000.0},
  "effective": {"codes": ["sh...", "..."], "start_date": "2024-01-02", "end_date": "2024-01-05", "trading_days": {"sh518880": 2733}},
  "results": [{"code": "sh518880", "summary": {…EtfResult.summary…}, "metrics": {…}, "net_after_sell": {…}}],
  "warnings": [],
  "limitations": ["…纯文本局限…"],
  "files": {"summary": "summary.json", "comparison": "etf_comparison.csv", "report": "report.md",
            "daily": {"sh518880": "daily_sh518880.csv"}, "trades": {"sh518880": "trades_sh518880.csv"}},
  "metadata": {"generator": "bubble.stage4.report", "generated_at": "2026-12-21T22:24:05+08:00",
               "python_version": "3.13.14", "pandas_version": "…", "numpy_version": "…",
               "note": "本地离线回测审计产物；无 API / 无实时数据；不构成投资建议。"}
}
```

- `requested`：`start`/`end` 为调用方传入请求日期规范化后的 ISO（`YYYYMMDD` 与 `YYYY-MM-DD` 都接受）；`codes` 为结果代码（归一化、保序、去重后）；`initial_capital` 为校验后的 float。`effective`：全部结果中最早 `start_date` / 最晚 `end_date`，以及各 ETF 的 `trading_days`。逐只请求/实际日期在 `results[].summary.requested_start/requested_end/start_date/end_date`。
- `results[]` 三个字段与 `EtfResult.summary / .metrics / .net_after_sell` 全等（不重算、不改写）。
- `metadata.generated_at` 为带时区本地 ISO 时间（`datetime.now().astimezone().isoformat(timespec="seconds")`），是 ETF 产物中**唯一非确定字段**；`report.md`、`etf_comparison.csv`、逐代码 daily/trades 逐字节确定（测试验证）。`metadata` 另含 Python/pandas/numpy 版本与 note。
- `limitations` 为纯文本局限列表（见 §3.3 末尾；与 `report.md` 第 7 节同源 `_ETF_LIMITATIONS`）；Fix round 1 增补“无 UI / 不接 TuShare”“旧 paper/pipeline 已迁移（legacy）/ 阶段 3 未改”两项，测试在 `summary.limitations` 与 `report.md` 中都断言。
- `etf_comparison.csv` 列（31 列，顺序固定；列名与 `summary` / `metrics` / `net_after_sell` 键对应）：
  `code, requested_start, requested_end, start_date, end_date, initial_capital, buy_date, buy_price, shares, buy_amount, buy_cost, leftover_cash, final_close, final_equity, total_return, annualized_return, max_drawdown, max_drawdown_peak_date, max_drawdown_trough_date, annualized_volatility, calmar, trading_days, calendar_days, sell_date, sell_price, sell_shares, sell_amount, sell_cost, final_equity_after_sell, net_total_return, net_annualized_return`。
  - `final_equity` = **未扣卖出费用**（= `metrics.final_equity` = `summary.final_equity`）；`final_equity_after_sell` = **扣卖出费用后**（= `net_after_sell.final_equity` = `summary.final_equity_after_sell`）；`net_total_return` / `net_annualized_return` = `net_after_sell.total_return` / `.annualized_return`；持有期收益/回撤/波动/Calmar 取 `metrics`；`max_drawdown_peak_date`/`trough_date` 为 `None` 时 CSV 单元格为空串。
  - 读取时请按列名区分；`final_equity` 不是净卖出权益。`net_after_sell["final_equity"] = summary["final_equity"] - sell_cost`（测试逐行核对）。
- `write_etf_outputs` 校验：`results` 非空序列（空 → `ValueError`）；元素须有 `code/summary/metrics/net_after_sell/daily/trades` 属性；`initial_capital` 有限正数且与各结果 `summary.initial_capital` 一致（不一致 → `ValueError`，防口径混用）；`start`/`end` 合法且 `start <= end`；**M-1**：`start`/`end`（规范化后）还须与各结果 `summary.requested_start` / `requested_end` 一致（结果含该键时；`YYYYMMDD` 与 `YYYY-MM-DD` 等价；不一致 → `ValueError` 点名双方区间与 ETF code，防把“实际首/末交易日”误当请求区间或混用不同请求参数）；代码重复/非法文件名代码 → `ValueError`。全部在创建任何输出前完成。

### 3.3 报告文件与 `report.md` 内容

**股票 `report.md`**：标题 `# Stage 4 选股回测报告`（Fix round 1 / M-2 改为中性标题，不再无条件写“全市场”）；第 1 节“回测概览”含 `范围` 行（`全市场口径` 或 `--codes` 子集“非全市场、仅代表该子集”）。章节：`1 回测概览`、`2 绩效指标`、`3 交易统计（FIFO 完整往返，净口径）`、`4 计数统计`（11 键逐项）、`5 年度表现`、`6 数据快照与口径摘要（data_summary）`、`7 非有限事件与警告`（7.1 `nonfinite_by_rule`、示例 `nonfinite_examples`、7.3 `warnings`、7.4 非有限与阻断语义）、`8 期末持仓`、`9 输出文件`、`10 局限与未验证事项`（15 条）。数字全部来自 `result.summary`（金额 2 位、百分比 2 位、Calmar 4 位、盈亏比 2 位；`None` 显示“不可用”；最大回撤峰为初始基线时显示“初始资金基线”）。空 yearly → “无年度数据”；空持仓 → “期末无持仓（未强制平仓）”；无 warnings → “本次运行无额外警告”；空表也写表头。§6 增补 `stocks_in_universe` 范围口径与排名口径（综合分排名）说明；第 10 节第 15 条为 Fix round 1 / I-2 新增“范围与旧路径”（无 UI、不接 TuShare、旧 paper/pipeline 已迁移 / legacy、阶段 3 未改）。

**ETF `report.md`** 章节：`1 参数与覆盖`、`2 对比表：持有期口径（未扣卖出费用）`、`3 对比表：若期末按收盘价卖出并扣卖出费用（净口径，假设）`、`4 年度表现（持有期口径，未扣卖出费用）`、`5 成本与口径说明`、`6 输出文件`（含 `<code>` 占位说明 + 本次实际逐代码文件名）、`7 局限与未验证事项`。两套口径分表呈现；`summary["final_equity"]`（持有期）与 `net_after_sell["final_equity"]`（净）在说明中明确不可混用；年度表用 `summary["yearly"]`。

**局限/口径关键词（两份报告 + ETF `summary.limitations` 均覆盖，按要求）**：样本内、前复权、成本假设（`DEFAULT_PARAMS` 具体费率）、无 API / 无实时、K 线分仅排序/未验证（同时含 “K 线分” 与 “K线分” 两种写法）、无盘口/无冲击成本、ETF 净卖出假设（股票报告也声明“ETF 净卖出假设仅用于 ETF 报告、本报告不混用”）、不构成收益承诺、不构成投资建议、未验证事项清单；**以及 Fix round 1 / I-2 新增**：**无 UI**（当前仅 CLI / 后端，无图形界面/定时任务/实盘）、**不接 TuShare**（本轮不接 TuShare / 其它行情 API / 实时数据）、**旧 paper/pipeline 已迁移**（收盘成交，legacy 语义保留，见 `docs/rule-corrections.md`；本 Stage 4 独立、无真实旧账本）、阶段 3 `permanent` / `household` / `risk_study` 未改。未写任何未实测收益/保证性表述。

---

## 4. 裁定落实、决策与限制

### 4.1 Task 5 复核裁定 I-1 / I-2 / I-3（均已在代码/报告落实）

- **I-1 综合分排名**：`candidates.rank` / `trades.rank` 不改列名（Task 5 schema 固定），但 `report.md` 第 6 节“排名口径”、第 9 节文件说明、`candidates.csv` 描述均称 **综合分排名**：全部候选按 `(K 线分降序, 6 位数字代码升序, 交易所前缀升序)` 的 1 基名次，先排名后剔除一手总成本 > 现金者（不重排名）；`unaffordable` 保留排名；`selected` 表示被 k 规则选中（含执行时被拦截），**不能**由 `rank <= k` 推断（k 缩减时被选中者 rank 可 > k）。报告不从 rank 推断 selected；计数/表格直接使用 `selected` 字段。测试断言报告含“综合分排名”“rank <= k”等披露。
- **I-2**：计数逐项列出，明确“没有聚合 `blocked` 键”，使用 `blocked_closes` / `blocked_take_profits` / `blocked_stops` / `blocked_buys`；非有限总数用 `counts["nonfinite_events"]`；期末权益用 `metrics["final_equity"]`，并明示 `summary` 无顶层 `final_equity` / `nonfinite_events`。`summary.json` 原样 = `result.summary`。
- **I-3**：`report.md` §7.4 与局限第 10 条披露：`close_condition.price` / `take_profit.price` 非有限或 `<=0` = “未触发”，不消费退出路径（后续 TP/stop 仍评估）；`stop_loss` 为 OR，任一 ready 且有限的表达式为真即卖（另一个 nonfinite 仅计数）；entry nonfinite 对全部已加载股票在区间日历 ready 行按“规则-股票-日”各计 1 次（含已持仓/退市整理/收盘涨停）；exit nonfinite 仅计实际被评估到的持有行（买入日 rel=0、停牌无行不评估；被阻断/已成交的日内规则之后的低优先级规则不评估、不计数）；已触发退出因跌停/成交价被阻断则不穿透、次日重评；`--strict-nonfinite` 存在事件即硬失败。测试用真实非有限 stage 验证 `nonfinite_events=12`、`nonfinite_by_rule`、warnings 与报告示例。

### 4.2 其他决策

1. **ETF 文件命名**：见 §3.2；按 Lead 任务消息而非计划正文；**未写 `etf_summary.json` / `etf_<code>_daily.csv` 别名**（已发消息请 Lead 确认；Task 7/8 文档请按 `summary.json` / `daily_<code>.csv` / `trades_<code>.csv`）。
2. **覆盖策略**：`--out` 已存在（含空目录）→ 默认报错退出 2；`--overwrite` 整体替换目录（旧无关文件不保留）；`report.write_*` 自身允许写“已存在的空目录”（CLI staging 需要）、拒绝非空目录/文件。未提供“合并写入”。
3. **输出路径安全保护（I-1 修复后）**：只读数据目录（`stock data/`、`data/`、`.workbuddy/`）一律不写；**工作区内只有 `output/stage4/<严格子目录>` 允许**（无论是否 `--overwrite`、无论目标是否已存在）：`bubble/`、`tests/`、`docs/`、`stages/`、`config/`、`skills/` 等源码/文档/配置树及其任意嵌套子目录、工作区根、`output/`、`output/stage4/` 本身、`output/` 下其它子目录全部拒绝；`--overwrite` 另外拒绝工作区根 / 其上级 / cwd / 其上级；工作区外任意临时目录仍允许（pytest `tmp_path` 等）。（假 `_WORKSPACE_ROOT` 测试验证，未触碰真实受保护目录。）因此 `--out output --overwrite`、`--out output/stage4 --overwrite`、`--out bubble/stage4 --overwrite`、`--out docs/superpowers --overwrite` 等均被拒绝；请用 `output/stage4/<具体目录>`、默认路径或工作区外临时目录。
4. **默认 `--out`**：省略时按 cwd 生成时间戳目录（同秒冲突加 `_2`）；测试用 `monkeypatch.chdir(tmp)` 验证，未写真实 `output/`。
5. **时间戳/数据哈希**：为满足“股票 `summary.json` 严格 = `result.summary`”，**未**向股票 summary 增补 `generated_at` / 代码版本 / 数据哈希；股票 `report.md` 也不含时间戳（逐字节确定）。ETF `summary.json.metadata` 含 `generated_at` + 库版本，ETF `report.md` 不含时间戳。数据快照字段以 `summary["data_summary"]` 为准；文件/数据哈希与完整版本记录留给 Task 8 验证报告/产物清单（设计 §10.3 部分由 Task 8 承担）。若后续要求写入产物，可另加独立 metadata 文件（本任务未加，避免破坏固定 7 文件集合与严格相等）。
6. **`--start`/`--end`**：接受 `YYYYMMDD` 与 `YYYY-MM-DD`；CLI 规范化为 ISO 传给模拟器/ETF/报告；非法日期、`start > end` 在计算前报错。请求边界为非交易日时由模拟器/ETF 按各自规则取区间内实际交易日（不静默缩短；ETF 覆盖仍严格）。
7. **argparse 退出**：语法级错误由 argparse `SystemExit(2)`（与仓库既有 CLI 一致）；`main()` 返回 `int` 用于领域结果；`--help`/子命令 help 为 `SystemExit(0)`。子进程测试覆盖真实退出码。
8. **错误消息**：统一 `错误：...`（stderr）中文；数据错误保留模拟器/ETF 原文（含代码/路径/日期）；stage OSError 补“无法读取 stage 文件 <path>”；`--strict-nonfinite` 错误保留模拟器 `strict_nonfinite=True` 文本。未捕获异常兜底为“内部错误”，无 traceback（`validate` 也覆盖）。
9. **ETF 参数一致性 / M-1 交叉校验**：`initial_capital` 不一致直接拒绝；`start`/`end`（规范化后）必须与各结果 `summary.requested_start` / `requested_end` 一致（含该键时；`YYYYMMDD` 与 `YYYY-MM-DD` 等价），否则 `ValueError` 点名双方区间与该 ETF code（如 `start/end（2024-01-03 ~ 2024-01-05）与 ETF sh518880 结果中的请求区间（2024-01-02 ~ 2024-01-05）不一致`）；CLI 传与 `run_etf_buy_hold` 相同的 ISO 值，正常路径恒一致。不再允许把“实际首/末交易日”或任意其它区间当请求参数传入。
10. **ETF 空 results / 重复代码 / 文件名注入**：拒绝（空序列 `ValueError`；重复 `ValueError`；`code` 不匹配 `^[a-z]{2}\d{6}$` → `ValueError`，防 `daily_../x.csv` 路径）。
11. **未做**：`--limit-stocks`、回测 `--json`、`--quiet`、`overview` 等其它子命令、真实全市场运行、真实 `output/` 写入（仅冒烟临时目录后删除）、旧模块/旧 CLI 改动、数据获取/联网、依赖新增。`report.md` 不做“哪只 ETF 更好”的结论；股票报告不混入 ETF 对比数值。
12. **已知输入边界**：`write_stock_outputs` 要求 Task 5 的 14 个 summary 顶层键与 11 个 counts 键（真实 `run_stock_simulation` 满足；缺少时给出明确 `ValueError` 而非猜测/补造）；`write_etf_outputs` 要求 Task 4 的 summary/metrics/net_after_sell 键（缺失给出 `ValueError` 点名 `ETF <code>.<section>.<key>`）。完全无列的 DataFrame 会回退到稳定表头；有列但缺必需列 → `ValueError`。
13. **确定性**：股票 7 个文件逐字节确定（同 result 两次写出完全相同；带/不带 `codes` 时 6 个机器文件逐字节相同、仅 `report.md` 不同）；ETF 除 `summary.json.metadata.generated_at` 外逐字节确定（两目录对比去掉该字段后相等）。`_task6_smoke`、`output/stage4/_task6_fix_smoke` 均已删除，无真实产物残留（`output/stage4/` 也已移除）。
14. **M-2 子集范围口径**：`write_stock_outputs(..., codes=...)` 为 keyword-only 可选参数（默认 `None`；计划两参数接口兼容）；CLI 的 `stock-backtest` 把 `--codes` 解析结果传入；`report.md` 标题改为中性 `# Stage 4 选股回测报告`，第 1 节 `范围` 行与 §6 注明全市场 / `--codes` 子集（**非全市场**、仅代表该子集）；CLI stdout 增 `范围：...` 行；`summary.json` 仍严格等于 `result.summary`（不新增 subset/codes 字段；Task 5 schema 不动）。`codes` 只接受 `None` 或非空字符串序列，否则落盘前 `TypeError` / `ValueError`。
15. **M-3 回滚 / 深嵌套**：`--overwrite` 提交阶段（staging→out rename）失败时回滚旧目录（旧输出字节不变）、清理 staging/备份、exit 2（测试 monkeypatch `os.rename` 第 2 次调用抛错，验证恰 3 次 rename：旧→备份、失败、备份→回滚；无隐藏残留）；`validate` 对 2500 层 JSON 嵌套仍 exit 2、输出机器可读 JSON（`$` 根错误）、无 traceback、不写文件。正常成功路径的备份清理已有测试。
16. **向后兼容**：`write_stock_outputs` 旧两参数调用 / `write_etf_outputs` 原签名 / CLI 既有 flags 全部保留；仅新增可选 `codes`；`summary.json`、CSV 列与 ETF 命名未变。

### 4.3 Fix round 1（Task 6 独立 review：Needs fixes → 已修复）

独立 review 结论：**Needs fixes**（无 Critical；2 Important：I-1、I-2；另有 M-1/M-2/M-3 建议）。逐项处理如下（全部仅改 owned 文件）：

| # | 级别 | 问题 | 修复 | 回归测试 |
|---|---|---|---|---|
| I-1 | Important | `--overwrite` 安全只查“精确根 / 祖先”，允许 `--out bubble/stage4`、`docs/superpowers`、`tests/__pycache__`、`stages/generated/examples`、`skills/bubble-stage-author` 等**嵌套源码目录**被 rename/替换；无 overwrite 时 `output/stage4`（共享输出根）或 `bubble/newdir` 也会被接受 | 重写 `cli._resolve_out`：先 `Path.resolve()`；只读数据目录（`stock data/`、`data/`、`.workbuddy/`）任何模式拒绝；**工作区内只允许 `output/stage4/<严格子目录>`**，所有源码/测试/文档/配置/stages/skills/工作区根/`output`/`output/stage4`/`output` 其它子目录及其任意后代**无论是否 `--overwrite`、无论是否存在**一律拒绝；`--overwrite` 另拒工作区根/其上级/cwd/其上级；工作区外临时目录（`tmp_path` 等）仍允许。`_commit_staging` 的 rename 路径不变，但入口已保证目标在白名单内 | 新增 `test_stock_backtest_guard_nested_source_dirs_and_output_roots`：假工作区下 16 类受保护目标 ×（无 overwrite / `--overwrite`）全部 exit 2 且快照逐字节不变；`output/stage4/<新/旧子目录>` 可新建/整体替换；工作区外 `tmp_path/outside_out` 正常；既有 `test_stock_backtest_overwrite_guard_protects_data_and_workspace` 继续绿 |
| I-2 | Important | 局限文本缺“无 UI”“不接 TuShare”“旧 paper/pipeline 已迁移/legacy”等设计 §14.1 范围说明 | 股票 `report.md` 第 10 节新增第 15 条“范围与旧路径”；ETF `_ETF_LIMITATIONS` 新增“无 UI / 不接 TuShare”“旧路径与阶段 3”两项（同时进入 ETF `report.md` 第 7 节与 `summary.limitations`）；CLI 声明也加“无 UI / 不接 TuShare”。内容：当前仅 CLI/后端无 UI/定时任务/实盘；本轮不接 TuShare/其它行情 API/实时数据；旧 Stage 1/2 paper/pipeline 已迁移收盘成交（legacy 保留，见 `docs/rule-corrections.md`）；本 Stage 4 独立、不改旧账本、无真实旧账本；阶段 3 permanent / household / risk_study 未改 | 报告测试扩展必含 token：`无 UI`、`不接 TuShare`、`旧 paper/pipeline 已迁移`、`legacy`、`permanent`、`household`、`risk_study`（股票 report.md、ETF report.md、ETF `summary.limitations` 都断言） |
| M-1 | Minor | writer 的 `start`/`end` 未与结果 `summary.requested_*` 交叉校验，可能把实际首/末日或别的请求区间写进信封 | `write_etf_outputs` 规范化后逐结果比对 `summary.requested_start/requested_end`（若有）；不一致抛 `ValueError`（含双方区间与 ETF code）；`YYYYMMDD` 与 ISO 等价；仍先于任何落盘 | 新增 `test_etf_outputs_cross_check_requested_range`：start / end 分别不一致（含 YYYYMMDD 形式）→ `ValueError` 且无 out；等价 ISO/YYYYMMDD 写法通过并写 `requested` ISO |
| M-2 | Minor | `--codes` 子集时报告 / stdout 仍称“全市场”，可能误导 Task 8 | `report.md` 标题改中性 `# Stage 4 选股回测报告`；第 1 节增 `范围` 行（全市场口径 / `--codes` 子集：N 只指定、**非全市场**、仅代表该子集）；§6 增范围口径说明（`stocks_in_universe` 是本次参与集合大小）；CLI stdout 增 `范围：...` 行；`write_stock_outputs` 增 keyword-only 可选 `codes`（仅影响 report.md；`summary.json` / CSV 不变）；CLI 传入 `--codes` 解析结果 | 新增 `test_stock_report_md_subset_scope_and_summary_unchanged`（带 codes：report 明示非全市场、summary == result.summary 且无 subset/codes 字段、6 个机器文件与无 codes 逐字节相同、非法 codes 落盘前失败）；CLI 端到端/子集测试增断言；全市场用例断言 `| 范围 | 全市场口径` 与 stdout `全市场口径` |
| M-3 | Minor | 回滚 / 深嵌套递归无测试 | 新增回滚测试（`_commit_staging` 第 2 次 `os.rename` 失败 → 回滚旧目录、清理 staging/备份、exit 2、无 traceback）与深嵌套 `validate` 测试（2500 层 JSON → exit 2 + JSON `$` + 无 traceback + 不写文件） | 新增 `test_stock_backtest_overwrite_commit_failure_rolls_back_old_output`、`test_validate_deeply_nested_json_no_traceback` |

修复后验证：定向 **53 passed**（28 report + 25 cli，18.06s；最终再跑 20.39s）；Stage 4 合并 **1115 passed**（24.47s；最终再跑 24.69s）；`py_compile` OK；真实数据小样本复跑通过（ETF 4 只 exit 0、数字不变；stock 5 只子集 31.74s exit 0、数字不变、范围行显示“非全市场”；股票/ETF report.md 与 ETF `summary.limitations` 均含新增局限 token）。另用真实工作区路径做了只读守卫探针（不存在的 stage，故不会写任何文件）：`--out docs\superpowers`、`bubble\stage4`、`tests\__pycache__`、`output\stage4`、工作区根下 `_task6_probe`（均带 `--overwrite`）全部 exit 2 且错误为路径保护；`--out output\stage4\_ok_probe` 通过守卫后因 stage 不存在报错、未创建目录；探针后 `output\stage4` 仍不存在。未改命名（仍待 Lead 确认）；未改 summary schema。

---

## 5. 测试证据（TDD）

### 5.1 命令与最终结果

```powershell
$py = 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe'

& $py -X utf8 -m py_compile bubble\stage4\report.py bubble\stage4\cli.py bubble\stage4\__main__.py tests\test_stage4_report.py tests\test_stage4_cli.py
# py_compile OK（exit 0）

& $py -X utf8 -m pytest -q -W error tests/test_stage4_report.py tests/test_stage4_cli.py
# 53 passed in 18.06s（Fix round 1 后首次复跑；最终再跑 53 passed in 20.39s）；28 report + 25 cli；-W error 无警告

& $py -X utf8 -m pytest -q -W error tests/test_stage4_report.py tests/test_stage4_cli.py `
    tests/test_stage4_schema.py tests/test_stage4_expr.py tests/test_stage4_local_data.py `
    tests/test_stage4_metrics.py tests/test_stage4_etf.py tests/test_stage4_simulator.py
# 1115 passed in 24.47s（Fix round 1 后；最终再跑 1115 passed in 24.69s）
#   report 28 + cli 25 + schema 439 + expr 312 + local_data 135 + metrics 74 + etf 45 + simulator 57 = 1115
```

`--collect-only`：`53 tests collected`（2 文件）；合并 `1115 tests collected`。本报告结果均在当前文件最终版（含 Task 5 裁定 + Fix round 1）上复跑得到：定向 53 passed（18.06s；最终再跑 20.39s）；合并 1115 passed（24.47s；最终再跑 24.69s）。

### 5.2 TDD 过程（如实）

1. **先写测试** `tests/test_stage4_report.py`、`tests/test_stage4_cli.py`（实现未落盘）。
2. **RED**：首次运行两文件：`test_stage4_report.py` 收集阶段 `ModuleNotFoundError: No module named 'bubble.stage4.report'`；`test_stage4_cli.py` 因一处测试调用 `_etf_argv(cache, old_out, codes="510300", "--overwrite")` 位置参数在关键字之后而 `SyntaxError`（测试自身笔误，已改为 `_etf_argv(cache, old_out, "--overwrite", codes="510300")`）。确认测试先于实现。
3. **GREEN 迭代**：实现落盘后首次全量 `... 3 failed, 23 passed`（report）：
   - `test_stock_report_md_has_metrics_counts_yearly_and_limitations`：报告计数说明缺“候选总数”字面 → 将 `candidates_total` 描述改为“候选总数（进入候选集合的股票-日数）”（报告文案补齐）；
   - `test_etf_report_md_distinguishes_pre_sell_and_net_after_sell`：ETF 报告只写了 `daily_<code>.csv` 占位、缺本次实际逐代码文件名 → 在 §6 增补“本次实际生成的文件：…”列表（实现补齐）；
   - `test_etf_outputs_reject_bad_arguments_before_writing`：测试 helper `call()` 忘了默认传 `results` → 测试修正。
   随后第二次：stock 报告缺“不构成投资建议”字面 → 局限新增第 14 条“不构成投资建议”；ETF 对比表测试缺少 “K线分” 无空格写法（Lead 裁定消息写法）→ 报告/CLI 同时包含 “K 线分” 与 “K线分”。第三次：`仅对实际被评估到的持有行` 文案（实现把“只对”改为“仅对”）；help 测试误把 `STAGE_PATH` 期望在顶层 help（改为在 `validate --help` 检查）；validate 快照测试在创建 mismatch 文件后仍与旧快照比较（测试时序修正）；ETF stdout 声明缺“不构成投资建议”字面（改为“不构成收益承诺，不构成投资建议”）。之后 **48 passed**。
   - 说明：发现并修正的是 2 处实现缺口（ETF 报告缺实际文件名、文案关键词）与若干测试自身时序/断言错误；核心逻辑（产物集合、严格 JSON、CSV 值、双口径、原子写、失败清理、退出码）一次通过。后续在 Lead 转发 Task 5 复核裁定后补入 `report.md` 综合分排名/非有限语义披露与相应断言，并复跑 48 passed。
4. 初版最终：`48 passed in 18.11s`；Stage 4 合并 `1110 passed in 24.84s`（前一次 22.40s）；`py_compile` OK。
5. **Fix round 1（review Needs fixes 后）**：按 review I-1/I-2/M-1/M-2/M-3 同步补测试 + 修复：新增 5 个用例（report：`test_stock_report_md_subset_scope_and_summary_unchanged`、`test_etf_outputs_cross_check_requested_range`；cli：`test_validate_deeply_nested_json_no_traceback`、`test_stock_backtest_guard_nested_source_dirs_and_output_roots`、`test_stock_backtest_overwrite_commit_failure_rolls_back_old_output`），并扩展既有报告/CLI 断言（无 UI / 不接 TuShare / 旧 paper/pipeline 已迁移 / legacy / 阶段 3 未改；综合分排名；范围口径）。修复后首次运行即 **53 passed**（18.06s），合并 **1115 passed**（24.47s）；未单独保存修复前 RED 输出（review 已给出旧实现下会被接受的路径；新测试覆盖这些回归）。真实数据小样本复跑通过（§6）。

### 5.3 覆盖清单（53 项）

**`tests/test_stage4_report.py`（28）**

- 股票：恰 7 文件 + 返回 out + 无隐藏残留；`summary.json` 与 `result.summary` 全等且严格（无 NaN/Infinity、可 `allow_nan=False`、无顶层 `nonfinite_events`、`counts` 键、yearly 2 年）；5 张 CSV 表头/列序精确、行数、ISO 日期、逐值对照模拟器 DataFrame（daily/trades/candidates/positions/yearly）；`report.md` 必含 token（指标数值、计数 11 键、年度、数据摘要说明文本、期末持仓、文件清单、样本内/前复权/成本假设/无 API/实时/K 线分仅排序未验证/无盘口/ETF 净卖出假设/不构成收益承诺/不构成投资建议、综合分排名、rank <= k、无聚合 blocked、无顶层 final_equity、非有限与阻断语义）；空表/空 yearly 的稳定表头与报告空态（“无年度数据”“不可用”“期末无持仓”“本次运行无额外警告”）；非有限 stage（12 事件）计数/by_rule/示例/warnings/报告；拒绝非空目录与文件目标、空目录可写、旧内容不变；NaN/非 JSON 类型在创建任何输出前失败（新目录不创建、空目录保持空）；写盘中途失败清理已写文件与目录（monkeypatch `_atomic_write_text` 第 4 次抛错），既有空目录失败后仍空；股票产物逐字节确定。
- **Fix round 1 新增（report）**：`test_stock_report_md_subset_scope_and_summary_unchanged`：带 `codes` → report 标题中性、范围行明示 `--codes` 子集/非全市场/仅代表该子集、N 只指定与代码；“全市场口径”范围行不出现；`summary.json` 仍严格等于 `result.summary`（无 subset/codes 字段）；6 个机器文件与不带 `codes` 写出逐字节相同，仅 report.md 不同；带 `codes` 为 `None` 时范围行为全市场口径；非法 `codes`（`[]`、字符串、`[""]`、`[123]`、`["  "]`、含 `None`）落盘前 `TypeError`/`ValueError`。`test_etf_outputs_cross_check_requested_range`：start / end 分别不一致（含 YYYYMMDD 写法）→ `ValueError`（含“请求区间”）、无 out；等价 ISO/YYYYMMDD 通过、信封 requested 为 ISO、文件集合正确。
- ETF（原有 11 用例扩展）：报告/limitations token 增补 `无 UI`、`不接 TuShare`、`旧 paper/pipeline 已迁移`、`legacy`、`permanent`、`household`、`risk_study`；其余同上。

**`tests/test_stage4_cli.py`（25）**

- `build_parser`：子命令集合恰 3 个；stock 默认 `20100104/20250331/100000/out None/codes None/strict False/overwrite False/data/index/breadth None`；ETF 默认 codes 四只/`20140102/20250331/100000`/`etf_cache_dir None`；validate 位置 + `--json`；所有可选 flags 解析；help（顶层 + 3 子命令）与未知 `overview`/`paper` 退出 2。
- `validate`：合法 human/JSON 退出 0、无写入、无 `output/`；非法字段（`name`、`entry_timing`、`buy_condition[1]`）human stderr + JSON 相对路径/结构/无 traceback/无写入；语法错误 `$` + stage_id null；文件名 mismatch `stage_id`；缺文件 OSError JSON 仍给机器可读 + human；错误扩展名 `$`；未预期异常无 traceback；**新增** 2500 层 JSON 嵌套 → exit 2 + JSON `$` + 无 traceback + 不写文件（human 与 `--json`）。
- `stock-backtest`：端到端与直接 `run_stock_simulation` 的 summary 全等、7 文件、CSV 行数、中文摘要各 token/数字/文件/声明（含 `范围`/`全市场口径`；report.md 标题中性、范围行）；`--codes` 子集（含空格、日期 ISO 形式）与不存在代码（含“非全市场/子集/1 只指定”、report 范围行、summary 无 subset/codes 字段）；index+breadth 可选路径（require 标记、旧口径 warning、缺指数文件 exit 2）；`--strict-nonfinite`（关闭时 12 事件/警告/退出 0；开启 exit 2 无 out）；`--out` 非空/空目录/文件目标 + `--overwrite` 整体替换 + 旧内容保护；`--overwrite` 安全保护（假工作区：只读 `stock data`/`data` 拒绝、工作区根/`output`/`bubble`/上级拒绝、数据不变）；**新增** 嵌套源码/文档/配置/stages/skills 目录、`output`/`output/stage4`/`output/old_report`、`..` 解析、只读目录、工作区根共 16 类 ×（无 overwrite / `--overwrite`）全部 exit 2 且内容不变；仅 `output/stage4/<新/旧子目录>` 允许（新建 / 整体替换）与工作区外 `tmp_path/outside_out` 允许；**新增** 提交失败回滚（`os.rename` 第 2 次抛错 → 3 次 rename、旧输出字节不变、staging/备份清理、exit 2 无 traceback）；参数错误（非法日期、逆序、超覆盖、capital 0/负/nan/inf、空 codes）exit 2 无 out + 非数值 capital 子进程 exit 2；失败无半成品（坏 stage、缺 stage、模拟数据错误、写盘错误、overwrite 写失败保留旧输出；无隐藏 staging）；默认 out 在 cwd `output/stage4/cli_demo_<ts>`、同秒冲突加后缀、不覆盖已有。
- `etf-backtest`：端到端（2 codes 请求顺序、信封/对比行/逐代码文件、与直接 `run_etf_buy_hold` 全等、中文 stdout 两口径/数字/文件/声明）；默认四 codes 顺序与 11 文件；错误无半成品（缺 ETF 文件、超覆盖、参数错误、写盘失败、overwrite 写失败保留旧输出）；out 存在/文件目标/`--overwrite`；默认 out 在 cwd `output/stage4/etf_<ts>`。
- 子进程（`sys.executable -m bubble.stage4`，`PYTHONUTF8=1`、`PYTHONPATH` 含仓库根）：validate 合法/非法/缺文件真实退出码 0/2 与 JSON stdout；stock 与 ETF 端到端退出码 0、产物与 stdout；ETF 缺代码退出码 2 无 out；无参数退出码 2；全部无 traceback。验证 `__main__.py` 的 `raise SystemExit(main())`。

全部测试用 `tmp_path` 合成 CSV（GB18030 股票、UTF-8 指数/广度/ETF 缓存），不读真实 `stock data/`/`data/`、不联网、不写真实 `output/`；安全保护测试使用假 `_WORKSPACE_ROOT`（`tmp_path/fake_ws`），绝不触碰真实源码树 / 数据；仅子进程 help 的 cwd 为仓库根（只读，不写）。两个测试文件合计 **53** 用例。

---

## 6. 真实本地数据小样本冒烟（非 Task 8 验收；只读真实数据，输出在临时目录、已删除）

命令（等价，使用项目解释器，`-X utf8`；真实数据只读）。初版 `--out` 指向工作区根下 `_task6_smoke/...`（Fix round 1 后该位置也会被安全保护拒绝）；Fix round 1 复跑改用允许位置 `output/stage4/_task6_fix_smoke/...`，运行后已删除并移除空的 `output/stage4/`。两次结果数字一致：

```powershell
$py = 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe'
# 1) validate（合成 stage，仅用于真实数据冒烟的规则文件；位于 output/stage4/_task6_fix_smoke/）
& $py -m bubble.stage4 validate output\stage4\_task6_fix_smoke\real_smoke_t6.stage.json --json
# {"ok": true, "stage_id": "real_smoke_t6", "errors": [], "warnings": []}；exit 0

# 2) ETF 默认四只、默认区间
& $py -m bubble.stage4 etf-backtest --out output\stage4\_task6_fix_smoke\etf
# exit 0

# 3) 股票：真实指数 + 真实广度 + 5 只真实股票子集（非全市场）
& $py -m bubble.stage4 stock-backtest --stage output\stage4\_task6_fix_smoke\real_smoke_t6.stage.json `
    --start 20240102 --end 20240329 --capital 100000 `
    --codes sh600000,sh600519,sz000001,sz300750,sh688981 --out output\stage4\_task6_fix_smoke\stock
# exit 0；初版 elapsed 31.67 s / Fix round 1 复跑 31.74 s（含日历扫描；仅 5 只真实股票，不是 5368 只全市场）
```

真实 stage（临时 `real_smoke_t6.stage.json`，**不是**示例、不写入仓库）：`open_condition = ["market_close > ma(market_close, 20)", "up_count >= 1000"]`；`buy_condition = ["ma(close, 5) > ma(close, 20)", "close > open", "volume > ma(volume, 5)"]`；`stop_loss = ["close < entry_price * 0.95"]`；`close_condition = down entry_price*0.93`；`take_profit = up entry_price*1.12`。

**ETF 真实结果（与 Task 4 报告 §4.5 数字逐项一致；四舍五入）**：

| code | 买入日/首日收盘 | 股数 | 买入费 | 期末权益（未扣卖出费用） | 总收益 | 年化 | 最大回撤 | 卖出费（假设） | 净期末权益（扣卖出费用） | 净总收益 | 净年化 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| sh518880 | 2014-01-02 / 2.4030 | 41,400 | 398.93 | 290,413.67 | 190.41% | 9.94% | 20.45% | 1,309.24 | 289,104.43 | 189.10% | 9.89% |
| sh511010 | 2014-01-02 / 92.4816 | 1,000 | 370.85 | 143,301.69 | 43.30% | 3.25% | 4.65% | 614.05 | 142,687.64 | 42.69% | 3.21% |
| sh510300 | 2014-01-02 / 1.8948 | 52,500 | 398.91 | 199,490.18 | 99.49% | 6.33% | 45.43% | 899.15 | 198,591.03 | 98.59% | 6.29% |
| sh510880 | 2014-01-02 / 1.0340 | 96,300 | 399.31 | 282,798.49 | 182.80% | 9.68% | 46.56% | 1,275.32 | 281,523.17 | 181.52% | 9.64% |

（以上与 Task 4 报告 `sh518880 290,413.6684 / 289,104.4298` 等一致；本报告只写四舍五入后的显示值，完整值在真实运行的 `summary.json` 中。文件共 11 个：`summary.json`、`etf_comparison.csv`、4×`daily_<code>.csv`、4×`trades_<code>.csv`、`report.md`。）

**股票真实结果（5 只子集，非全市场验收）**：`validate` exit 0；`stock-backtest` exit 0，耗时 31.67 s（初版）/ 31.74 s（Fix round 1 复跑）；实际区间 2024-01-02 ~ 2024-03-29，58 个交易日；参与股票 5 只（股票池 5，跳过 0）；候选 17 / 买入 4 / 卖出 2；`selected=4, skipped_unaffordable=13, skipped_not_selected=0, blocked_*=0, nonfinite_events=0`；期末权益 **105,329.54**、总收益 **5.33%**、年化 **24.03%**、最大回撤 **7.70%**（峰 2024-02-21 / 谷 2024-03-14）、年化波动 23.67%、Calmar 3.1224；FIFO 往返 2 笔（1 胜 1 负，胜率 50.00%，总净盈亏 4,339.72）；期末持仓 2 只（sh600000、sz000001）；`warnings` 仅广度旧固定阈值口径提示（已真实使用 `sh000001` 指数与 `breadth.csv`，`require_index=true` / `require_breadth=true`）；`yearly` 1 行（2024）；7 文件齐全，`summary.json` 严格 JSON。`candidates.csv` 实证：`sh600519` 等一手买不起的候选以 `unaffordable` 保留综合分排名（如 2024-02-21 rank=1、selected=False），报告不把 rank 当 selected。Fix round 1 复跑核对：股票 `report.md` 标题 `# Stage 4 选股回测报告`、范围行 `| 范围 | \`--codes\` 子集（5 只指定：…；**非全市场**，结果仅代表该子集） |`、CLI stdout 范围行同义；`report.md` 含 `无 UI`、`不接 TuShare`、`旧 paper/pipeline 已迁移`、`legacy`；ETF `report.md` 与 `summary.limitations` 均含上述 token；股票 `summary.json` 仍 14 键、无 `subset`。完整全市场 5368 只/16 年、真实产物 artifacts、qfq 验收等仍由 **Task 8** 执行；本次未写真实 `output/` 既有历史目录、`data/`、`stock data/`；冒烟临时目录 `output/stage4/_task6_fix_smoke/` 与空的 `output/stage4/`、`_task6_smoke/` 均已删除。

---

## 7. 集成给 Task 7（Skill/文档）与 Task 8（真实验收）

### 7.1 命令（可直接写入 runbook / validation report）

```powershell
$py = 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe'

# 校验（AI 修正循环；--json 机器可读；不写文件）
& $py -m bubble.stage4 validate stages\generated\examples\ma_cross_volume.stage.json --json
# 退出码：0 合法 / 2 非法（errors[].path 为相对 JSON 路径，可直接据此改 JSON）

# 全市场回测（真实验收；默认 2010-01-04~2025-03-31 / 100000；必须显式 --out 或依赖默认时间戳目录）
& $py -m bubble.stage4 stock-backtest --stage stages\generated\examples\ma_cross_volume.stage.json `
    --start 20100104 --end 20250331 --capital 100000 --out output\stage4\<stage_id>_<timestamp>
# 退出码 0 成功 / 2 失败；成功后输出 7 文件；report.md 为中文摘要

# ETF 对比
& $py -m bubble.stage4 etf-backtest --codes 518880,511010,510300,510880 `
    --start 20140102 --end 20250331 --capital 100000 --out output\stage4\etf_<timestamp>
# 退出码 0 / 2；输出 11 文件（4 只时）
```

- 默认数据：`stock data/`、`data/cache/index/sh000001.csv`、`data/derived/breadth.csv`、`data/cache/etf_bs/`；测试/调参可用 `--data-dir` / `--index-path` / `--breadth-path` / `--etf-cache-dir`。
- 真实运行请给**新的** `--out`；重跑同目录用 `--overwrite`（整体替换）。**允许的输出位置（Fix round 1 / I-1 后）**：工作区内只有 `output/stage4/<严格子目录>`；工作区外任意临时目录（如 `$env:TEMP\...`，仅用于测试/临时，验收 artifacts 请再复制回 `docs/.../validation-artifacts/`）。`--overwrite` 对 `output`、`output/stage4` 根、**任何嵌套源码/文档/测试/配置/stages/skills 目录**、只读数据目录、工作区根/上级、cwd/上级一律拒绝（与无 overwrite 时相同，源码树内新建目录也拒绝）。
- 默认不带 `--out` 时写到 cwd 的 `output/stage4/<stage_id>_<ts>`（或 `etf_<ts>`）；同秒冲突加 `_2`。
- 全市场运行时间参考 Task 5 冒烟（200 只约 42 s；5368 只外推约 6–7 分钟，Task 8 需实测）；本次 5 只真实子集 31.67 s（初版）/ 31.74 s（Fix round 1 复跑）主要是日历扫描。请给 Task 8 足够超时。
- **`--codes` 子集**：CLI stdout 与 `report.md` 会明示“`--codes` 子集 / 非全市场 / 仅代表该子集”；`summary.json` 仍严格 = `result.summary`（无 subset 字段），`data_summary.stocks_in_universe` = 子集大小。Task 8 的验证报告请勿把带 `--codes` 的运行称为全市场；全市场验收请不传 `--codes`。
- `--strict-nonfinite` 可在验收时用于确认示例 stage 无算术非有限事件（有则 exit 2、无产物）；默认按不触发并计数/告警。

### 7.2 产物键名速查（Task 8 读取）

- 股票：`summary.json` 的 `stage_id/stage_name/start_date/end_date/initial_capital/metrics/yearly/trade_stats/counts/data_summary/warnings/strict_nonfinite/nonfinite_examples/nonfinite_by_rule`；`metrics.final_equity/total_return/annualized_return/max_drawdown/...`；`counts` 11 分项（无聚合 `blocked`）；`counts.nonfinite_events`；`data_summary.stocks_in_universe/stocks_simulated/trading_days/...`；`trades.csv` 的 `cost` 是费用金额、买入 `reason=entry`；`candidates.csv` 的 `rank` 为**综合分排名**（先排名后 affordability；`selected` 不= `rank<=k`）。
- ETF：`summary.json` 信封（`requested/effective/results[]/files/metadata/limitations`）；逐 ETF 指标取 `results[i].metrics` / `results[i].summary`；净口径取 `results[i].net_after_sell` 或 `summary.final_equity_after_sell`；`etf_comparison.csv` 每只一行（`final_equity` 未扣卖出费用，`final_equity_after_sell` 扣卖出费用）。**不要把 `final_equity` 当净卖出权益**；`trades_<code>.csv` 无卖出成交行。
- 确定性/哈希：股票 7 文件逐字节可复现；ETF 除 `summary.json.metadata.generated_at` 外可复现。若 Task 8 记录产物 SHA-256：股票可跨次比较；ETF 比较时请忽略 `metadata.generated_at`（或记录其值）。`report.md` 不含时间戳（ETF 也不含），故可复现。
- 数据快照/生成时间/代码版本：股票 summary 严格等于 `result.summary`，不含 generated_at/哈希/版本（见 §4.2 第 5 条）；ETF `metadata` 有生成时间与库版本；建议 Task 8 在 `docs/stage4-validation-report.md`/artifacts 清单中记录运行时间、数据文件/缓存快照与哈希，不修改 summary schema。
- 文档写作提醒：`report.md`/summary 中没有“已验证有效”“保证收益”等表述；K 线分仅排序未验证；无 API/实时；ETF 净卖出为假设；`breadth.csv` 旧口径在 `warnings`/`data_summary.breadth_note` 中披露。
- Fix round 1 后：股票 `report.md` 标题为 `# Stage 4 选股回测报告`、第 1 节 `范围` 行区分全市场 / `--codes` 子集；`report.md` 与 ETF `summary.limitations` 含 `无 UI`、`不接 TuShare`、`旧 paper/pipeline 已迁移`、`legacy`、阶段 3 `permanent`/`household`/`risk_study` 未改；ETF `write_etf_outputs` 会校验 `start`/`end` 与结果 `summary.requested_*` 一致。文档可据此写“当前仅 CLI/后端、无 UI；本轮不接 TuShare；旧 paper/pipeline 已迁移收盘规则；阶段 3 未改”。

### 7.3 给 Task 7 的注意点

- Skill 校验循环：`validate ... --json` 退出 0/2；`errors[].path` 相对 stage JSON（`name`、`buy_condition[1]`、`take_profit.price`、根错误 `$`）；`stage_id` 可能为 null；`--json` 时 stdout 仅一行 JSON（stderr 有中文错误行）；不要依赖 human 输出解析。
- runbook 的输出文件列表请按 §3.1/§3.2 的**实际命名**（ETF `summary.json` / `etf_comparison.csv` / `daily_<code>.csv` / `trades_<code>.csv` / `report.md`）；若 Lead 最终决定加 `etf_summary.json` 别名，本报告与实现会更新后再通知。
- 示例 stage 用 `validate` 通过后，真实运行见 Task 8；不要在文档里预填未跑出的数字。
- 旧路径/旧文档勘误仍按 Task A/B/7 范围；本任务未改任何旧文档或旧 CLI。
- **给 Task 8 的路径提醒（I-1 修复后）**：`--out docs\superpowers\plans\phase4-briefs\validation-artifacts\...` **会被拒绝**（`docs/` 是受保护源码树，无论是否 `--overwrite`）；请把真实运行输出放到 `output\stage4\<具体子目录>`（或工作区外临时目录），再把 JSON/CSV/Markdown/console 复制到 `docs\...\validation-artifacts\`；`--out output\stage4` 根也不可用，必须带具体子目录。`--codes` 子集结果不要写成全市场（见 `report.md` 范围行/CLI stdout）。

---

## 8. 疑点 / 需 Lead 确认

1. **ETF 文件名**：按 Lead 任务消息用 `summary.json` + `daily_<code>.csv` + `trades_<code>.csv`；计划正文的 `etf_summary.json` / `etf_<code>_daily.csv` 未生成。请确认 Task 7/8 文档按前者；若要兼容别名请告知（改动小：`_etf_output_texts` + 测试 + 本报告）。
2. **设计 §10.3 的生成时间/代码版本/数据哈希**：股票 `summary.json` 被要求严格等于 `result.summary`（Task 5 schema 无这些键），故未加；ETF `metadata` 有生成时间+库版本；数据哈希留 Task 8。若要求产物内必须含这些，需要 Lead 决定是否允许扩展 summary schema 或新增独立 metadata 文件（会改变“恰 7 文件”的约定）。
3. **输出路径保护范围（review I-1 已修复）**：工作区内仅 `output/stage4/<严格子目录>` 允许（新建或 `--overwrite` 替换）；`output/`、`output/stage4/` 根、`output/` 其它子目录、所有源码/测试/文档/配置/stages/skills 嵌套目录（如 `bubble/stage4`、`docs/superpowers`、`tests/__pycache__`、`stages/generated/examples`、`skills/bubble-stage-author`）、工作区根、只读数据目录、cwd/上级均拒绝（与是否 `--overwrite` 无关）；工作区外临时目录仍允许。**Task 8 不能直接 `--out docs/.../validation-artifacts/`，请先输出到 `output/stage4/<子目录>`（或外部临时目录）再复制。** 若 Task 8 想 `--out output/stage4 --overwrite` 一键替换根目录，同样会被拒——请用具体子目录。
4. **`--out` 已存在空目录**：CLI 默认也拒绝（要求 `--overwrite`）；`report.write_*` 自身允许空目录（staging 需要）。若希望 CLI 允许空目录直接写，可改（当前按 Lead “if exists without overwrite → error” 取严格版）。
5. **argparse 语法错误**：`--capital abc`、缺 `--stage` 等由 argparse `SystemExit(2)`；领域错误 `main` 返回 2。如需 `main` 对一切输入都返回 int，可在入口包一层 `try/except SystemExit`（当前与仓库既有多数 CLI 一致）。
6. **未做**：真实全市场验收（Task 8）、示例 stage 实跑、`--limit-stocks`、回测 `--json`；无阻断问题。
7. **Fix round 1 状态**：I-1（嵌套源码目录/共享输出根保护）、I-2（无 UI / 不接 TuShare / 旧 paper/pipeline 已迁移 / 阶段 3 未改）已修复；M-1（ETF 请求区间交叉校验）、M-2（子集范围中性措辞 + 可选 `codes`）、M-3（回滚/深嵌套测试）已做；测试 53 项 / 合并 1115 项全绿。命名与 summary metadata 两项仍按上文待 Lead 决定（非 review 阻断项）。

---

## 9. 复现命令（最终验证）

```powershell
$py = 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe'
& $py -X utf8 -m py_compile bubble\stage4\report.py bubble\stage4\cli.py bubble\stage4\__main__.py tests\test_stage4_report.py tests\test_stage4_cli.py
& $py -X utf8 -m pytest -q -W error tests/test_stage4_report.py tests/test_stage4_cli.py
& $py -X utf8 -m pytest -q -W error tests/test_stage4_report.py tests/test_stage4_cli.py tests/test_stage4_schema.py tests/test_stage4_expr.py tests/test_stage4_local_data.py tests/test_stage4_metrics.py tests/test_stage4_etf.py tests/test_stage4_simulator.py
& $py -X utf8 -m bubble.stage4 --help
& $py -X utf8 -m bubble.stage4 validate --help
& $py -X utf8 -m bubble.stage4 stock-backtest --help
& $py -X utf8 -m bubble.stage4 etf-backtest --help
```

文档写作/行号提示：本报告中的文件大小/行数为 2026-12-21 22:44 左右（Fix round 1 后）快照；`report.py` 约 1,307 行、`cli.py` 约 714 行。后续若仅文案微调，行数可能略变，以实际文件为准。复跑最终结果：定向 53 passed；合并 1115 passed（见 §5.1）。
