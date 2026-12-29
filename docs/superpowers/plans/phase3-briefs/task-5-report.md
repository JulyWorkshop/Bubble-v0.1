# Task 5 报告：家庭 95/5 月供、独立主动仓现金桶与只读总览

- 任务：Bubble V0.1 Stage 3 / Task 5（共享任务板 `task-10`）
- 实现者：`impl-household`
- 日期：2026-12-21
- 状态：**DONE（含修复轮 1）** — 独立审查 Needs fixes（0 Critical / 1 Important）已修复；实现 + 离线测试 + 报告；未做真实 `data/portfolio` 写入/真实冒烟，属 Task 8
- 依据：`docs/superpowers/plans/phase3-briefs/task-5-brief.md`；设计 §3.2–§3.3、§10.7、§14；Task 4 报告 §3/§4/§10；Task 6 报告 §5；`bubble/permanent.py` 与 `bubble/paper.py` 只读接口。
- 范围：只新建/修改 `bubble/household.py`、`tests/test_household.py`、本报告；未改其他文件、既有测试、`permanent.py`/`paper.py`/计划/台账/配置；未安装依赖；未联网；未 `git init/commit`；未派生子代理；未写真实 `data/portfolio/`、`data/paper/`、`data/derived/`（测试全部 `tmp_path`）。

## 0. 修复轮 1（独立审查：Needs fixes → 已修复）

| 审查项 | 处理 |
|---|---|
| **Important**：`status` 未告警核心↔家庭 95/5 不一致（设计 §10.7 要求 overview **与 status** 均告警；探针：核心 4×4750=19,000 vs 家庭 3×4750=14,250 时 status warnings 为空） | 将原 `build_overview` 内联的月供核对抽成共享私有函数 **`_contribution_audit(plan, core, active_cash, rows)`**（7 项 checks + `ratio_*` 告警，一份实现）。`build_overview` 与 `status_household` 都调用它；`status` 的 `warnings` 现在包含 `ratio_core_total_mismatch` / `ratio_core_count_mismatch` / `ratio_active_vs_core_mismatch` / `ratio_household_plan_mismatch` / `ratio_household_split_mismatch` / `ratio_core_monthly_mismatch` / `ratio_active_cash_mismatch`。`status.core` 增加 `contribution_count / contribution_total / initial_total`；`status.contributions` 增加 `plan / household / core / checks / consistent`（与 overview 同构，另保留 rows）；`status` 增加结构化 `issues`；CLI `status` 增加“核心月供记录（cashflows.csv）…”与“月供 95/5 核对：…；一致/不一致（见警告）”并在底部打印 `警告：…`。新增回归测试 `test_status_warns_when_core_ahead_and_clears_after_catch_up`（API + CLI：核心领先 4 vs 3 → warnings/警告行；补齐 04-01 后 warnings 清空；全部追上后仍为空）。 |
| Minor：overview 未暴露家庭未处理 error（报告/注释声称会提示） | `overview_household` 将家庭 `_unhandled_errors(events)` 传入 `build_overview(..., household_unhandled_errors=...)`；overview 新增 `household_unhandled_errors` 计数与 `household_unhandled_errors` warning issue（与 status 同 code/message）；同时顶层增加 `core_unhandled_errors` 计数。新增测试 `test_overview_exposes_unhandled_household_errors`。 |
| Minor：`status` 在核心尚未首跑时未告警 `core_not_run` | `status_household` 增加 `core_not_run` warning（“尚无已处理交易日…”），并新增 `issues`；`test_status_after_init_before_core_run` 断言该 code 且不再静默。 |
| Minor：初始资金 5% 主动部分未在 household 记录 | 模块 docstring / 报告 §9 裁定 16 / §12 明确：本模块只管理**月度** 95/5，默认 0 起步；核心 `initial_capital`（核心层口径）在 overview 计入权益并单列 `initial_total`，不参与月供 95/5 核对；初始资金的主动 5% 不自动进现金桶、不跟踪。 |
| Minor：报告行数/体量过期 | 已更新为当前实际（Python `splitlines()` 计数）：`bubble/household.py` 2,435 行 / 101,291 bytes；`tests/test_household.py` 2,011 行 / 88,880 bytes；32 函数 / 36 例；证据更新为本轮复跑结果。 |

**修复轮 1 证据**（项目解释器，`-W error -p no:cacheprovider`）：目标 `tests/test_household.py` → **36 passed in 7.32s**（末次复跑）；相关回归 → **418 passed in 22.98s**；全量 `tests` → **1789 passed in 40.25s**（末次复跑）。CLI 命令/参数集合**未变**（仍 `init/run/status/overview`）；Task 8 只需注意 status 现在会像 overview 一样对 95/5 不一致告警（补齐后自动消失），以及 overview JSON 新增两个未处理错误计数字段。

## 1. 交付文件

| 文件 | 规模 | 说明 |
|---|---:|---|
| `bubble/household.py` | 2,435 行 / 101,291 bytes（约 98.9 KiB） | `init / run / status / overview` + 纯合并函数 `build_overview` + 共享 `_contribution_audit` + 账本自检、核心/主动只读视图、CLI。仅 stdlib + 只读调用 `bubble.permanent`/`bubble.paper`。 |
| `tests/test_household.py` | 2,011 行 / 88,880 bytes（约 86.8 KiB）；32 个 `test_*` 函数（参数化后 **36** 例） | 全部离线 `tmp_path`：真实 `permanent.init_portfolio/run_portfolio`（注入 fake 行情）建核心、真实 `paper.init_book` + 手写最小 state/equity 建主动账本；不联网、不写真实数据。 |
| `docs/superpowers/plans/phase3-briefs/task-5-report.md` | 本文件 | 接口/schema/裁定/证据/集成/遗留。 |

未触碰：`bubble/permanent.py`、`bubble/paper.py`、`bubble/risk.py`、`bubble/fund_data.py`、`bubble/risk_study.py`、`config/*`、既有测试、计划/台账/设计文档。工作区非 git；未初始化/提交。

## 2. 验证证据

项目解释器：`& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error -p no:cacheprovider ...`

| 验证 | 结果 |
|---|---|
| TDD RED（先写测试、实现前运行） | `tests/test_household.py` 收集失败：`ImportError: cannot import name 'household' from 'bubble'`（功能尚不存在） |
| 目标测试（修复轮 1 最终） | `tests/test_household.py` → **36 passed in 7.32s**（`-W error`，0 warning） |
| 相关回归（修复轮 1） | `test_household.py + test_permanent.py + test_permanent_cli.py + test_permanent_backtest.py + test_paper_core.py + test_paper_cli.py + test_risk_paper.py` → **418 passed in 22.98s** |
| 全量（修复轮 1 最终复跑） | `tests` → **1789 passed in 40.25s**（0 failed/0 error/无 warning；含本任务 +36 与并行队友期间新增/修改的测试） |
| CLI 帮助 | `python -m bubble.household --help` 正常列出且只列出 `init/run/status/overview`；各子命令 `--help` 正常（测试断言 `format_help()` 不再因 help 中 `%` 崩溃） |
| 只读/隔离 | 每个 `init`/`run`/`status`/`overview` 用例对家庭/核心/paper 目录做逐字节 snapshot 对比；`data/portfolio` 当前不存在；测试只写 pytest `tmp_path` |

**测试环境瞬态说明（非本任务引入，历史记录）**：19:17 首次全量运行时，并行队友正在编辑 `bubble/permanent.py`（mtime 19:17:34），出现 3 个 `tests/test_permanent_backtest.py` 失败（`_validate_index_frame() got an unexpected keyword argument 'start_ts'`）；该文件稳定后单独重跑 `test_permanent_backtest.py` → 17 passed，随后全量通过（初次收尾 1777 passed；修复轮 1 最终全量 **1789 passed**）。本任务未改 `permanent.py`，不把该瞬态归因于 household。

## 3. 文件 / schema

目录：`<household_root>/<id>/`，默认根 `HOUSEHOLD_ROOT = PROJECT_ROOT/data/portfolio/household`（即设计要求的 `data/portfolio/household/<id>/`）。`id` 规则与 permanent/paper 相同：`^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`（ASCII）。

| 文件 | 说明 |
|---|---|
| `household.json` | 家庭计划与链接（schema `bubble.household.plan.v1`） |
| `active_cash.json` | 独立主动仓现金桶（schema `bubble.household.active_cash.v1`） |
| `contributions.csv` | 月供记录，表头固定 `date,total,core_amount,active_amount` |
| `events.jsonl` | 严格 JSONL 事件（`init`/`run`/`error`；无 no-op 事件） |
| `.lock` | **仅 `run` 期间短暂存在**的排他锁（`O_CREAT|O_EXCL`，内容 pid/time）；正常结束即删除；`init`/`status`/`overview` 不创建/不持有；残留锁需人工核对删除（与 permanent/paper 同模式） |

### 3.1 `household.json`

```json
{
  "schema": "bubble.household.plan.v1",
  "household_id": "H1",
  "created_date": "2026-12-21",
  "start_date": "2025-01-02",
  "core_portfolio": "P1",
  "active_books": ["A1", "A2"],
  "plan": {
    "monthly_total": 5000.0,
    "core_share": 0.95,
    "active_share": 0.05,
    "core_amount": 4750.0,
    "active_amount": 250.0
  }
}
```

- 键集严格；`plan` 键集严格。`core_amount = monthly_total × core_share`（默认 4750）；`active_amount = monthly_total − core_amount`（默认 250，避免 `1−0.95` 浮点尾差）；`active_share` 为 `round(1−core_share, 12)`（默认 0.05）。读取时用相对容差 1e-6 校验 `core + active == total` 与 95/5 拆分。
- `created_date`/`start_date` 规范 `YYYY-MM-DD`；`active_books` 为去重 id 列表，只校验 id，**不要求建账时账本已存在**（Task 8 可先 init 家庭、后建 paper 账本；`overview` 对缺失给 warning）。

### 3.2 `active_cash.json`

```json
{
  "schema": "bubble.household.active_cash.v1",
  "household_id": "H1",
  "balance": 750.0,
  "cumulative_contributed": 750.0,
  "last_run_date": "2025-03-31",
  "last_contribution_date": "2025-03-03"
}
```

- `balance`：现金桶当前余额（尚未部署到主动账本的部分）；`cumulative_contributed`：累计主动入账。V0.1 无提现/划出记账，账本自检要求 `balance == cumulative_contributed == Σ contributions.active_amount`。
- `last_run_date`：家庭账本已处理到的核心交易日（`None` = 尚未 run）；`last_contribution_date`：最近一次实际入账日（`None` = 尚无）。
- 现金桶**不会**自动买入/自动注入旧 `paper` 账本；本模块不联网、不产生交易。

### 3.3 `contributions.csv`

```
date,total,core_amount,active_amount
2025-01-02,5000.0,4750.0,250.0
2025-02-03,5000.0,4750.0,250.0
2025-03-03,5000.0,4750.0,250.0
```

- 每个“每月首个核心已处理交易日”一行；首月以核心首处理日为准（与 permanent 贡献日规则一致）。
- 数值为完整 `repr(float)`；日期严格递增；行间不得重复；`total ≈ core_amount + active_amount`。
- 结构自检：行日期序列必须等于“核心日历每月首个已处理交易日 ∩ ≤ last_run”；`active_amount` 合计必须等于 `cumulative_contributed`/`balance`；末行日期必须等于 `last_contribution_date`；无记录 ⇔ `last_run_date is None`。

### 3.4 `events.jsonl`

| type | 字段 | 何时 |
|---|---|---|
| `init` | `date`(=created_date), `type`, `household_id`, `core_portfolio`, `start_date`, `plan`, `active_books` | `init` 恰好一条 |
| `run` | `date`(=目标日), `type`, `household_id`, `core_portfolio`, `from_date`, `to_date`, `requested_date`, `target_covered`, `trading_days`, `dates`(本次处理的核心日期列表), `contribution_count`, `contributions`(本次入账行), `active_cash_balance`, `cumulative_contributed` | 每次成功且非 no-op 的 `run` 恰好一条（在既有事件后追加） |
| `error` | `date`(显式目标日或 today), `type`, `stage:"run"`, `message` | run 失败恰好一条；不改其它账本文件、不推进；锁冲突/参数错误/家庭账本不存在不追加 |

- 无 no-op 事件（字节不变）；无 `error_ack`（CLI 按 brief 固定为 4 个子命令，见 §9 裁定 8）。
- 未处理错误 = 最后一个 `error_ack` 之后仍存在的 `error`（当前只可能是全部 `error`）；**不阻塞**后续 `run`，但在 `run` 结果、`status`、`overview` 中显式暴露。
- 追加 run 事件时保留原文本并追加一行；先完成全部校验/序列化再写。

## 4. 公开 API（最终签名）

```python
# 常量
PROJECT_ROOT, HOUSEHOLD_ROOT, PERMANENT_ROOT, PAPER_ROOT
HOUSEHOLD_JSON = "household.json"; ACTIVE_CASH_JSON = "active_cash.json"
CONTRIBUTIONS_CSV = "contributions.csv"; EVENTS_JSONL = "events.jsonl"; LOCK_FILE = ".lock"
LEDGER_FILES = (HOUSEHOLD_JSON, ACTIVE_CASH_JSON, CONTRIBUTIONS_CSV, EVENTS_JSONL)
CONTRIBUTION_COLUMNS = ("date", "total", "core_amount", "active_amount")
HOUSEHOLD_SCHEMA = "bubble.household.plan.v1"
ACTIVE_CASH_SCHEMA = "bubble.household.active_cash.v1"
STATUS_SCHEMA = "bubble.household.status.v1"
OVERVIEW_SCHEMA = "bubble.household.overview.v1"
MAX_CATCH_UP_DAYS = 10
DEFAULT_MONTHLY_TOTAL = 5000.0; DEFAULT_CORE_SHARE = 0.95

def init_household(household_root, household_id, *, core_portfolio, start_date,
                   monthly_total=None, core_share=None, active_books=(),
                   permanent_root=PERMANENT_ROOT, today=None) -> dict
def run_household(household_root, household_id, *, date=None,
                  permanent_root=PERMANENT_ROOT, today=None) -> dict
def status_household(household_root, household_id, *,
                     permanent_root=PERMANENT_ROOT) -> dict
def overview_household(household_root, household_id, *,
                       permanent_root=PERMANENT_ROOT, paper_root=PAPER_ROOT) -> dict
def build_overview(household_doc, core, active_cash, contributions, books, *,
                   household_unhandled_errors=()) -> dict
def build_parser() -> argparse.ArgumentParser
def run(argv=None) -> int
def main(argv=None) -> int
```

- 只读接口：`permanent.status_portfolio`（完整一致性自检）+ 直接读核心 `equity.csv` 日期列与 `cashflows.csv`；`paper.find_book` + `paper.status_book`（Task 6 推荐只读接口）。**不修改** permanent/paper，不新增 paper 子命令。
- 私有共享核对：`_contribution_audit(plan, core, active_cash, rows)` → `{plan, household, core, checks, consistent, issues}`。`build_overview` 与 `status_household` **共用同一份** 7 项 checks 与 `ratio_*` 告警（修复轮 1 Important）；`issues` 为 `{code, severity, message}` 列表。
- 测试/集成可直接用 `build_overview(plan_doc, core_view, active_cash_doc, contribution_rows, book_views)` 做纯合并（`core_view`/`book_views` 分别与私有 `_core_view`/`_read_book_view` 同构；真实集成请用 `overview_household`）。`household_unhandled_errors` 为家庭未处理 `error` 事件列表（`overview_household` 自动传入；纯函数调用默认为空）。
- 返回 dict 均为严格 JSON 可序列化（`json.dumps(..., allow_nan=False)` 通过；测试断言 round-trip）。

### 4.1 `init_household` 返回

`household_id, household_dir, household_root, created_date, core_portfolio, start_date, plan, active_books, files, core_last_run_date, core_trading_days, core_unhandled_errors, initial_active_cash(0.0)`。

### 4.2 `run_household` 返回

`noop, household_id, household_dir, core_portfolio, start_date, requested_date, target_date, target_covered, from_date, to_date, last_run_date, processed_dates, trading_days, contributions, contribution_count, monthly_total, core_amount, active_amount, core_share, active_share, active_cash_balance, cumulative_contributed, core_last_run_date, core_unhandled_errors, events_count, unhandled_errors`。

- no-op：`noop=True`、`processed_dates=[]`、`trading_days=0`、`contributions=[]`、`from_date=to_date=last_run_date`，**不写任何文件**。
- 首跑 `from_date=None`；后续 `from_date` 为原 `last_run_date`。`target_covered`：显式日期恒 `True`；省略日期时 =（核心最新已处理日 == today）。

## 5. CLI

`python -m bubble.household {init,run,status,overview}`（仅这 4 个子命令）。成功返回 0；参数/数据/账本错误打印 `错误：…` 到 stderr 返回 2（argparse 自身错误仍由 argparse 返回 2）。

```
init     --id ID --core-portfolio ID --start-date DATE
         [--monthly-total 5000] [--core-share 0.95] [--active-book BOOK_ID ...]
         [--today DATE] [--household-root DIR] [--permanent-root DIR] [--paper-root DIR]
run      --id ID [--date DATE] [--today DATE]
         [--household-root DIR] [--permanent-root DIR]
status   --id ID [--household-root DIR] [--permanent-root DIR]
overview --id ID [--household-root DIR] [--permanent-root DIR] [--paper-root DIR]
```

- 默认根：`--household-root data/portfolio/household`、`--permanent-root data/portfolio/permanent`、`--paper-root data/paper`。
- `--active-book` 可重复（`action="append"`）；`--monthly-total`/`--core-share` 省略时沿用核心快照（默认 5000 / 0.95）；显式传入必须与核心快照一致。
- `init` 输出：账本目录、核心账本/起点/已处理天数、月供计划 `5,000.00 → 核心 4,750.00（95.00%）+ 主动现金桶 250.00（5.00%）`、现金桶 0、关联主动账本、下一步提示。
- `run` 输出：区间/处理核心交易日数、本次入账笔数/合计（核心/主动）、贡献日、月供计划、主动现金桶余额与累计、核心最新已处理日；no-op 打印“已运行至 …，无操作”；`unhandled_errors`/`core_unhandled_errors` 给提示。
- `status` 输出：家庭/核心运行日、月供计划、现金桶、贡献汇总、**核心月供记录（cashflows.csv 笔数/合计/核心层初始资金单列）**、**月供 95/5 核对（核心累计 vs 家庭记录核心+主动；一致/不一致（见警告））**、关联主动账本、核心权益、补跑状态（待补核心日、预计入账月供日）、未处理错误、`警告：…`（含 95/5 不一致、核心未运行、未处理错误）。CLI 参数/子命令未变。
- `overview` 输出（主口径优先）：标题含“只读；主口径：5% 主动 + 95% 永久核心｜截至 …”；整体目标 `股票 25.00% / 债券 25.00% / 黄金 25.00% / 现金 25.00%`；整体实际权重+金额；总权益与账户拆分；主动现金桶（尚未部署，计入现金）与主动账本明细；`15%–35%` 越界告警或无越界；月供 95/5 核对结论；核心内部归一化权重（仅明细，非家庭口径）；`警告：…` / `提示：…`。

## 6. `run` 语义（已实现并测试）

1. **权威日历**：只读核心 `equity.csv` 的已处理交易日（`permanent.status_portfolio` 已校验一致，且本模块复核列数/表头/与 `trading_days`、`last_run_date` 对齐）；不联网、不取指数行情。
2. **目标日**：显式 `--date` 必须已在核心账本处理（否则错误：`尚未被核心账本处理` / `不是核心账本已处理的交易日`）；省略 = 核心最新已处理日。目标日早于家庭 `last_run_date` → 错误（不可回退）；等于 → no-op。
3. **首次运行**：处理从 `start_date` 到目标日的**全部**核心交易日（无 10 天上限；与 permanent 首跑一致）。
4. **后续补跑**：只处理 `(last_run_date, target]`；若需补 > **10 个核心交易日** → 报错且**不推进**（可用 `--date` 分段补跑；核心本身也受 10 天上限限制）。
5. **贡献日**：核心日历中每个自然月第一行（首月=核心首处理日）。新进入的区间若跨月，则每个新月首日各记一笔；月中运行不重复入账；一次补跑跨多个月可入多笔。
6. **金额**：每笔 `total=plan.monthly_total`、`core_amount=plan.core_amount`、`active_amount=plan.active_amount`（默认 5000/4750/250）；核心 4750 由核心账本 `cashflows.csv` 自行记录，本模块**不写核心**；主动 250 只加到 `active_cash.json` 余额并写 `contributions.csv`。
7. **落盘顺序**：全部核心/账本校验、计划核对、日历核对、新行计算、严格序列化完成后，逐文件原子替换 `contributions.csv → active_cash.json → events.jsonl`（单文件 `mkstemp+fsync+os.replace`；不是跨文件单事务；中途崩溃由下次结构自检拒绝继续）。失败时仅追加一条 `error`，`active_cash`/`contributions`/`household.json` 字节不变。
8. **计划核对**：若既有 `contributions.csv` 行与当前 `plan` 不一致（非 95/5 / 金额不对），`run` 拒绝继续（`贡献记录与月供计划不一致（需 95/5）…`）并只追加 error；总览/状态只告警不报错（便于检查被改动的账本）。
9. **锁**：`run` 开始 `O_CREAT|O_EXCL` 创建 `.lock`；锁冲突 → ValueError、不写 error；结束/异常 `finally` 释放。no-op 也短暂持锁但不写文件。
10. **核心未处理错误**：不阻塞家庭推进（核心的已处理日期仍一致）；在 `run` 结果 `core_unhandled_errors`、`status`/`overview` 警告中显式暴露，不静默当“完整”。

## 7. `overview` schema（`OVERVIEW_SCHEMA`）

顶层：`schema, household_id, as_of, primary_view("overall_5_active_95_core"), targets, overall, accounts, core, active, contributions, household_unhandled_errors, core_unhandled_errors, issues, warnings, notes`。

- **`targets`**：`overall` = `{stock:0.25,bond:0.25,gold:0.25,cash:0.25}`（由核心快照 `total_targets` 派生：`stock = 510880 + 510300 + active`）；`band` = `{low:0.15, high:0.35}`；`accounts` = `{core_share:0.95, active_share:0.05}`。
- **`overall`**：`actual`（四类实际权重，合计 1 或全 0）、`actual_amounts`、`targets`、`deviation`、`alerts`、`within_band`、`outside`、`total_equity`、`active_cash_uninvested`、`active_cash_uninvested_weight`。
- **`accounts`**：`core{equity,share,target_share}`、`active{equity,share,target_share,cash_bucket,books_equity,book_stock_value,book_cash,cash_total}`、`total{equity}`。
- **`core`**（明细）：`portfolio_id,start_date,last_run_date,last_equity_date,trading_days,equity,cash,stock_value,bond_value,gold_value,stock_by_code{510880,510300},holdings,internal_weights,internal_targets,unhandled_errors,config{...}`。`internal_weights/targets` 为除以 `core_share` 后的核心归一化口径（股票合计 20/95=21.0526%，债/金/现金各 25/95=26.3158%），**只作 drill-down**。
- **`active`**：`cash_bucket{balance,cumulative_contributed,last_run_date,last_contribution_date,uninvested,weight_of_total}`、`books[]`、`book_stock_value`、`book_cash`、`books_equity`、`cash_total`、`uninvested_cash`、`uninvested_weight`、`equity`。
  - 每个 book：`book_id,status("ok"|"missing"|"ambiguous"|"error"),dir_status,date,cash,stock_value,equity,weight_of_total,shares,promoted_at,frozen,risk_level,risk_enabled,note,message`。
  - 股票市值 = `status_book.last_equity["market_value"]`；现金 = `state.cash`；两者之和为 `equity`（不采用历史 `last_equity.equity` 覆盖）。
- **合并公式**：
  - `actual_amounts.stock = 核心 510880 + 510300 市值 + Σ(ok 主动账本 stock_value)`（核心侧直接用 `equity.csv` 的 `stock_value`，并校验 `stock_by_code` 持仓合计一致）；
  - `bond/gold = 核心 bond_value/gold_value`；
  - `cash = 核心 cash + active_cash.balance + Σ(ok 主动账本 state.cash)`；
  - `total_equity = 核心 equity + active_cash.balance + Σ(ok 主动账本 equity)`；`Σ actual_amounts == total_equity` 不一致则 ValueError（核心/账本损坏）。
  - 权重 = `actual_amounts[cls] / total_equity`；总权益为 0 时权重全 0、无告警并给 `no_capital` warning。
- **告警**：严格 `weight < band_low` → `below_min`；`weight > band_high` → `above_max`（恰好 15%/35% 不告警）；`alerts[] = {asset_class,label,kind,weight,threshold,message}`；`within_band = total>0 and not alerts`。只读告警，不交易、不跨账户调拨。
- **`contributions`**：`plan`（当前计划）、`household{count,total,core,active,first_date,last_date}`、`core{count,contribution_total,initial_total,first_date,last_date}`（来自核心 `cashflows.csv`，`initial` 单列**不参与** 95/5 月供核对）、`checks`、`consistent`。

`checks`（7 项全 True 才 `consistent=True`）：

| check | 含义 |
|---|---|
| `core_total_matches_household_core` | 核心 contribution 合计 == 家庭记录 core 合计 |
| `core_count_matches_household_count` | 核心 contribution 次数 == 家庭记录次数（核心领先/家庭未补齐 → False） |
| `household_rows_match_plan` | 每行 total/core/active 与计划一致（并校验 core/total、active/total 为 95/5） |
| `household_split_is_95_5` | 家庭记录合计 core == total×core_share 且 active == total×active_share |
| `active_matches_core_at_95_5` | 家庭记录主动合计 == 核心累计月供 × (active_share/core_share)（默认 4750:250） |
| `core_monthly_equals_plan` | 核心每笔 contribution 金额 == 计划 core_amount（默认 4750） |
| `active_cash_matches_household_active` | 现金桶累计入账/余额 == 家庭记录主动合计 |

- **`issues[]`**：`{code, severity("warning"|"info"), message}`；`warnings` = warning 级 message 列表；`notes` = 固定说明 + info 级 message + 动态现金桶提示。`consistent` 只由 7 项 checks 决定；book/core 问题不改变 checks。
- **issue code 一览**：`core_not_run`（warning）、`core_unhandled_errors`（warning）、`household_unhandled_errors`（warning，修复轮 1 新增；家庭 `events.jsonl` 未处理 `error`）、`no_capital`（warning）、`active_book_missing`/`active_book_ambiguous`/`active_book_error`/`active_book_frozen`/`active_book_stale`（warning）、`active_book_not_run`（info）、`ratio_core_total_mismatch`/`ratio_core_count_mismatch`/`ratio_household_plan_mismatch`（每行一条）/`ratio_household_split_mismatch`/`ratio_active_vs_core_mismatch`/`ratio_core_monthly_mismatch`/`ratio_active_cash_mismatch`（warning）。`ratio_*` 与 `core_not_run`/未处理错误同样出现在 `status` 的 `issues`/`warnings`（status 无 `active_book_*`/`no_capital`）。
- **主动账本处理策略**：`ok` 才计入；`missing`（find_book 未找到）、`ambiguous`（find_book 报重复/无法确定活跃副本）、`error`（status_book 读取/校验失败）按 0 计入并 warning；`stale`（最后净值日 < 核心 as_of）按最后市值计入并 warning；`not-run`（`last_equity is None`）按 `state.cash` 计入现金 + info；`frozen`（仅剩已冻结归档快照）按最后状态计入 + warning。**不报错中断总览**；`paper.find_book` 规则沿用 Task 6。
- **notes**：固定包含“主口径 5% 主动 + 95% 永久核心 / 内部权重仅明细”、“只读不交易不调拨”、“现金桶与主动账本现金均计入现金；V0.1 不跟踪/扣减手动划入主动账本的资金（避免重复计入请人工核对）”；当桶余额 >0 追加“主动仓现金桶（尚未部署，计入现金）：X 元（占总权益 Y%）；未投入主动账本，不自动买入”。

## 8. `status` schema（`STATUS_SCHEMA`）

`household_id, household_dir, household, plan, active_cash, contributions{count,total,core_amount,active_amount,first_date,last_date,rows,plan,household,core,checks,consistent}, core{portfolio_id,start_date,last_run_date,last_equity_date,trading_days,equity,cash,contribution_count,contribution_total,initial_total,unhandled_errors}, pending{dates,next_contribution_dates,count,up_to_date}, up_to_date, unhandled_errors, events_tail(最近10条), issues, warnings, note`。

- 只读、不加锁；`pending.dates` = 核心已处理日期中 > 家庭 `last_run_date` 的全部日期；`next_contribution_dates` = 其中将入账月供的“每月首个核心交易日”；`up_to_date = not pending.dates`。
- `contributions.plan/household/core/checks/consistent` 与 overview 的 `contributions` 同构（由 `_contribution_audit` 生成），另保留 `rows`；`core.contribution_count/contribution_total` 来自核心 `cashflows.csv` 的 `contribution` 行，`initial_total` 单列且不参与 95/5。
- `issues[]`：`{code, severity, message}`；`warnings` = warning 级 message 列表。包含：`ratio_*`（核心↔家庭 95/5 不一致、计划/现金桶不一致）、`core_not_run`（核心尚无已处理交易日）、`core_unhandled_errors`、`household_unhandled_errors`。核心领先未补齐时 `ratio_core_count_mismatch`/`ratio_core_total_mismatch`/`ratio_active_vs_core_mismatch` 会被点名，补齐后自动清除（回归测试覆盖）。
- `note`：无贡献记录时 `"尚无贡献记录"`，否则 `None`。

## 9. 决策 / 裁定（`Ruling`：决定 — 理由 — 若错代价）

1. **Ruling：家庭 run 的日历与贡献日 = 核心 `equity.csv` 每月首个已处理交易日；首跑无上限、后续按核心交易日 ≤10 天。** — 与 permanent 的贡献日/补跑口径一致，且满足 brief“use core ledger's processed dates as authoritative calendar / catch-up ≤10 days after first”。 — 若错：与 permanent 的贡献日错位（但同一核心日历下不会）；若希望按自然日计数，需改 1 处上限判断。
2. **Ruling：`.lock` 仅 `run` 期间短暂存在，`init`/`status`/`overview` 不加锁、不常驻。** — 与 Task 4/6 的 permanent/paper 一致，避免残留锁挡住日常运行；brief 文件列表中的 `lock` 理解为运行期锁。 — 若错：期望 init 后静态存在 `.lock` 的检查会失败（无功能影响）。
3. **Ruling：`init` 的 `monthly_total`/`core_share` 省略时沿用核心账本配置快照；显式传入必须与核心一致；`start_date` 必须等于核心 `start_date`。** — 从源头保证 95/5 与核心一致；不允许家庭计划与核心配置静默分叉。 — 若错：想用不同月供/份额的家庭无法复用同一核心（需先重建核心或放宽为告警）。
4. **Ruling：`run` 拒绝继续“既有贡献记录 ≠ 计划”的家庭账本（只追加 error）；`overview`/`status` 对同场景只告警。** — 防止 run 把非 95/5 的旧记录继续滚动成混合账本；总览保持可检查、不掩盖。 — 若错：人工改正 `contributions.csv` 前无法 run。
5. **Ruling：核心存在未处理 error 事件时家庭 run 不阻塞，但结果/状态/总览显式提示。** — 核心已处理日期仍经完整一致性校验；permanent 的 error 不推进、不阻塞后续 run；不重复造一套阻塞规则。 — 若错：Task 8 若要求“核心有未处理 error 时家庭必须停”，需在 `_run_locked` 加 1 个判断。
6. **Ruling：主动账本 `missing`/`ambiguous`/`error` 按 0 计入并 warning；`stale` 用最后市值+warning；`not-run` 用 `state.cash`+info；`frozen` 计入+warning；不因单个主动账本问题中断总览。** — brief 要求“handle missing/ambiguous/not-yet-run”，总览用于展示真实状态；问题全部显式可见，不静默。 — 若错：期望缺失即报错而非展示部分权益的调用方会得到带 warning 的总览（`issues` 可判定）。
7. **Ruling：现金桶余额与主动账本现金都计入现金；V0.1 不跟踪/扣减从桶手动划入主动账本的资金。** — brief/设计明确“active cash/active book cash count as cash”；本任务未定义划转命令；`notes` 明确提示人工核对，避免把“手动划入”误当自动扣减。 — 若错：用户手动划款后未自行核对会短时重复计入；Task 8 runbook 必须写明此限制，或后续阶段增加桶划出/对账。
8. **Ruling：家庭账本不提供 `ack-error` 子命令（CLI 固定 4 个）；`error` 事件永久保留并在 status/overview 提示。** — brief 的 CLI 集合与设计 §10.7 仅列 init/run/status/overview；不擅自扩子命令。 — 若错：错误提示无法在家庭侧清除（需人工编辑 events，或 Lead 批准以后加 ack-error）。
9. **Ruling：`status`/`overview` 要求核心账本可读且一致、家庭记录与核心日历对齐（否则 ValueError）；月供比例不一致才降级为 warning。** — 结构性损坏/替换不能静默拼出假总览；金额比例是可审计的告警项。 — 若错：核心损坏时总览直接报错不可展示（符合“核心缺失/不一致明确报错”）。
10. **Ruling：`build_overview` 作为纯函数公开**（输入核心快照/现金桶/贡献行/账本视图，不读写文件），`overview_household` 负责 IO。 — 便于精确权重/告警测试与 Task 8 复用；真实集成仍推荐 `overview_household`。 — 若错：直接调用方需按 `_core_view` 结构传参（结构见 §4/§7）。
11. **Ruling：`active_share` 存储时 `round(1−core_share, 12)`，`active_amount = total − core_amount`。** — 默认计划序列化为干净的 0.05/250.0，同时校验 `_close(active_share, 1-core_share)`。 — 若错：仅影响极小 share 的尾数，无功能影响。
12. **Ruling：`_plan_issues` 对每行同时检查 total/core/active 与 core/total、active/total 比例；`overview` 每行一条 `ratio_household_plan_mismatch`。** — 让“不是 95/5”与“金额错”都被点名；总览仍可读。 — 若错：告警条数多于“每类一条”，但信息更全。
13. **Ruling（修复轮 1 Important）：`status` 与 `overview` 共用 `_contribution_audit` 的 7 项 checks 与 `ratio_*` 告警；status 也提示 `core_not_run` 与核心/家庭未处理错误。** — 设计 §10.7 明确要求 overview **与 status** 均告警；同一实现避免两处口径漂移。`status.core` 增加核心 contribution 次数/合计/initial 单列，`status.contributions` 增加 checks/consistent/core/household/plan，CLI 打印“核心月供记录”与“月供 95/5 核对”结论及 `警告：` 行。 — 若错：核心领先/家庭未补齐时 status 现在会多出多条 `ratio_*` 警告（这是要求的行为）；补齐或 `run` 后消失。
14. **Ruling（修复轮 1）：overview 显式暴露家庭未处理 error 事件（`household_unhandled_errors` 计数 + warning issue + `warnings`）。** — 修正此前 report/注释“status/overview 均提示”与实际 overview 只提示核心 error 的不一致；`overview_household` 把 `_unhandled_errors(events)` 传入 `build_overview`，纯函数调用方默认空。 — 若错：家庭出现 error 后总览会多一条 warning（与 status 相同 code/message），不影响 weights/alerts。
15. **Ruling（修复轮 1）：`status` 在核心尚未首跑时给出 `core_not_run` warning。** — 避免 status 显示“已追上核心”却无任何提示；与 overview 的 `core_not_run` 语义一致（status 无 `no_capital`）。 — 若错：init 后、核心首跑前 status 会带一条 warning，首跑后消失。
16. **Ruling（修复轮 1 文档）：初始资金 95/5 拆分不在 household 记录范围（默认 0 起步）。** — 任务只定义月度 95/5；核心 `initial_capital` 为核心层口径（=总初始×95%，Task 4），overview 计入核心权益并在 `contributions.core.initial_total` 单列、不参与月供核对；主动侧初始 5% 不自动进现金桶、不跟踪。 — 若错：用户给核心传了 `initial_capital>0` 时期望 household 自动记 5% 初始现金桶不会发生，需人工安排/后续阶段扩展。

## 10. 测试覆盖（`tests/test_household.py`，32 函数 / 36 例）

- **init（5 函数 / 9 例）**：文件/schema/计划/零现金/事件/核心只读/不建 paper；省略 flags 沿用核心配置；核心缺失/state 坏/equity 不一致拒绝且不留目录；household id 5 种非法值（参数化）；links/start/plan 校验（非法 active_book、重复、start 不一致/格式、monthly_total/core_share 不一致与非法值）；显式一致值允许；已存在目录/空目录拒绝覆盖。
- **run（8 函数）**：精确 4750/250、首跑 63 个核心交易日/3 次贡献、核心只读/不注入 paper、核心侧贡献 14250；幂等 no-op 字节不变（含显式同日、different today）；首跑无上限；月边界（1 月/2 月中/2 月末/3 月分段，不重复 1 月）；后续补跑 10 天上限（01-16 恰好 10 天成功、03-31 超限失败、错误事件一条+不推进、恢复、pending 数）；显式错误（周六、超核心、回退、格式非法不写 error、失败只多 error）；核心未跑时两种错误、各追加一条 error、不推进；锁冲突不写/释放后可跑；篡改 `active_cash` 结构不一致 → error、不推进、overview/status 也拒绝。
- **overview 纯函数（6 函数）**：精确 25/25/25/25（核心 95k + 主动股票 5k，目标/实际/金额/偏差/零告警/账户 95/5/核心内部 20/95 明细）；主动现金桶 750 计入现金 → 股票 20.89% 低于目标但不越 15% 带、偏差符号、桶字段/notes、95/5 一致；严格 15%/35% 边界（35% 不告警、35.1% above、15% 不告警、14.9% below、金 10%+现金 45% 双告警）；比例核对（一致 7 项全 True；核心 3800/期 → 总额/每期/主动 95/5 告警；核心领先 4 vs 3 → 次数+金额+主动告警；家庭 4800/200 + 桶 600 → 计划/拆分/核心总额/主动告警且现金桶自洽；桶 500 vs 记录 750 → 现金桶告警）；主动账本 ok/missing/ambiguous/error/stale/not-run/frozen 的计入与 issue severity/warnings/notes；无资本/core_not_run/未处理核心 error 的 issue。
- **overview 集成（8 函数）**：真实核心 + 家庭 run + 只读快照 + JSON round-trip；公式化核对 stock/bond/gold/cash/total、告警、账户、内部权重/目标、真实 `holdings`；主动账本合并（A1 股票 4000+现金 1000 且落后 → stale；A2 未运行 1500 → not-run info；桶 750；总权益=核心+7250；paper 目录不变）；LATE/MISSING/DUP（建账后出现/缺失/双目录重复 → 正确计入/0+告警）；家庭记录非 95/5（篡改 4800/200+桶 600）→ 告警且 run 拒绝继续；核心领先一个月（4 vs 3）→ 告警，分 3 段补到 04-30 → 清理；核心未运行（0 资金与 9500 初始资金两种）与核心未处理 error；核心初始资金 9500 不参与月供核对；**新增** `test_overview_exposes_unhandled_household_errors`（家庭回退失败 error → overview/status 同 code/message、`household_unhandled_errors==1`、95/5 仍一致、JSON round-trip）。
- **status（3 函数）**：只读、pending 日期/下次贡献日、计划/现金/贡献/核心/事件、核心领先时 95/5 warnings + `contributions.checks/consistent` + `core.contribution_count/total` + CLI 警告行、追上核心后 95/5 告警清除、error 后未处理错误与 warnings；init 后核心未运行的状态（`core_not_run` warning、contributions 一致、无 error）；**新增回归** `test_status_warns_when_core_ahead_and_clears_after_catch_up`（核心 4 期 19,000/家庭 3 期 14,250 → status `ratio_core_total_mismatch`/`ratio_core_count_mismatch`/`ratio_active_vs_core_mismatch` + warnings；补齐 04-01 后 `consistent=True`、warnings/issues 清空；全部追上后 pending 清空、warnings 仍为空；含 CLI 输出断言）。
- **CLI（2 函数）**：子命令集合、`format_help()`/子命令 help、init/run/no-op/status/overview 输出关键字段、overview 只读、错误返回 2 + `错误：` + 不建目录；run 核心未覆盖时返回 2、恰好一条 error、不推进。

## 11. Task 8 集成说明

- **真实运行顺序**：核心账本必须先存在且一致（`permanent.init_portfolio` + `permanent.run_portfolio` 或 CLI），随后：
  ```bash
  # 示例：真实核心 P1 已按 Task 4/8 的 runbook 建好并运行到最新；start_date 以核心 portfolio.json 为准
  python -m bubble.household init --id H1 --core-portfolio P1 --start-date 20150105 --active-book <可选主动账本ID>
  python -m bubble.household run --id H1                 # 首次：一次补齐核心已处理区间，无 10 天上限
  python -m bubble.household status --id H1
  python -m bubble.household overview --id H1            # exe 首页数据源；只读
  ```
  家庭 `init` 不传 `--monthly-total/--core-share` 即沿用核心快照（默认 5000/0.95 → 4750/250）；显式传必须与核心一致。`--start-date` 必须与核心 `start_date` 相同（`YYYYMMDD`/`YYYY-MM-DD` 均可）。
- **补跑节奏**：家庭首跑可一次补齐（如核心已从 2015 跑到 2025-03-31，首跑一次记 123 个月 × 250 = 30,750 元现金桶）；**之后**若核心领先 >10 个核心交易日，需分段 `run --date <核心已处理日>`（每段 ≤10 个核心交易日，`status` 会列出待补日期/下次入账月供日），或日常在每次核心 run 后运行家庭 run。核心本身同样受 10 天上限。
- **总览数据**：CLI 打印为中文人读版；报告/JSON 请调用 `bubble.household.overview_household(hh_root, "H1", permanent_root=..., paper_root=...)` 后 `json.dumps(..., ensure_ascii=False, allow_nan=False)`（已验证可严格序列化）。`overview["warnings"]`/`["issues"]`/`["overall"]["alerts"]` 可直接进报告；`targets.overall` 是家庭主口径 25/25/25/25，`core.internal_weights/internal_targets` 仅明细，**不要**把 `core.internal_targets` 当家庭目标（核心内部股票 20/95）。
- **主动账本**：可用 `paper.init_book`/Task 6 的 `--risk-config` 建账（建账后 `--active-book` 登记；`init` 时不存在也可，后续出现即纳入，缺失会 warning）。Task 8 若真实运行主动账本，`overview` 会用其最后 `equity.csv` 股票市值 + `state.cash`；旧净值日会给 `active_book_stale`；未运行会给 `active_book_not_run`（按初始现金计）。未建立/不打算建立主动账本时可不传 `--active-book`，总览显示主动仓仅现金桶。
- **真实数据/账本**：本次未创建任何真实 `data/portfolio`、`data/paper`；Task 8 自行决定是否在真实根创建 H1 与文件。全部测试/冒烟用 `--household-root/--permanent-root/--paper-root` 指向临时目录，不污染真实账本。
- **95/5 展示**：默认 123 期（2015-01 ~ 2025-03）核心累计月供 = 123×4750 = 584,250（与 Task 4 真实冒烟一致），家庭主动现金桶 = 123×250 = 30,750；总览 `contributions.consistent=True`。实际整体股票暴露会因主动现金未部署而低于 25%，`overall.deviation` 与 `alerts`（只在 <15% 或 >35% 才告警）如实展示，不伪造满仓。
- **手动划款限制**：若 Task 8 从现金桶手动转钱给 paper 账本作为初始资金，本模块不会自动扣减 `active_cash.balance`（V0.1 无划转 CLI/记录）；总览会同时计入桶余额与 paper 现金。runbook 必须明确说明人工核对方式，或 Task 8 只用核心 + 尚未部署的现金桶展示，不要把“手动划入”写成自动行为。
- **修复轮 1 后的 status/overview 注意点**：CLI 命令与参数**未变**；`status` 现在与 `overview` 用同一套 95/5 核对——核心已记录但家庭尚未 `run` 补齐时，status 会打印 `月供 95/5 核对：…；不一致（见警告）` 并列 `ratio_*` 警告（补齐后自动清除）。overview JSON 新增 `household_unhandled_errors`、`core_unhandled_errors` 两个计数；家庭出现 error 事件时 `overview["issues"]`/`warnings` 会含 `household_unhandled_errors`（与 status 同 code/message）；`build_overview` 纯函数新增可选关键字 `household_unhandled_errors=()`（老调用无需改）。`status["core"]` 新增核心月供次数/合计/initial 单列；`status["contributions"]` 新增 `plan/household/core/checks/consistent`。初始资金 5% 主动部分不在 household 记录（默认 0 起步，见裁定 16）。

## 12. 遗留 / concerns（供 Lead / 审查）

1. **现金桶手动划出无记账**：V0.1 只能“只进不出”（余额 = 累计主动入账）；手动划入主动账本需人工核对，否则总览现金可能重复计入（`notes`/`warnings` 已提示，但不自动修复）。后续若需自动划转/对账，应新增显式命令/字段，而不是改本模块隐式扣减。
2. **家庭侧无 `ack-error`**：`error` 事件无法通过 CLI 确认清理，持续在 status/overview 提示（修复轮 1 起 overview 也显式暴露 `household_unhandled_errors`；设计/ brief 只列 4 子命令，未擅自扩展）。
3. **核心未处理 error 不阻塞家庭 run**（决定 5）：若 Lead 认为必须阻塞，需追加判断并补测试。
4. **补跑上限**：家庭与核心都按 10 个核心交易日；核心一次补齐很多天后再让家庭首次 run 是没问题的，但“第二次 run 跨 >10 个核心交易日”必须分段。Task 8 runbook 需写清。
5. **主动账本估值时点**：用 `paper` 最后记录的 `equity.csv` 市值（非实时/非核心同日行情），落后时只给 `stale` warning；`not-run` 初始现金计入现金。属于设计“按最后市值”口径。
6. **已冻结 paper 归档**：仅当 `find_book` 只找到已冻结快照时纳入并给出 `active_book_frozen` warning；如同时存在活跃副本 `find_book` 会返回活跃副本（沿用 Task 6 规则）。
7. **文件体量**：`bubble/household.py` 2,435 行 / 101,291 bytes、`tests/test_household.py` 2,011 行 / 88,880 bytes（Python `splitlines()` 计数）；主要来自严格 schema 校验、中文 CLI 输出与 36 个离线用例。未拆新模块（范围只允许这两个文件 + 报告）。
8. **未做真实数据冒烟/真实报告**：属 Task 8；本报告不含任何真实资金数字结论（§11 的 123 期 = Task 4 冒烟区间推算，仅集成说明示例）。
9. **`status`/`overview` 不做锁**：与 permanent/paper 的“只读不加锁”一致；理论上若恰逢核心/家庭写入可能读到半截，结构自检会拒绝或下次重读；核心多文件写入非单事务由 permanent 一致性自检兜底。
10. **初始资金**：household 只管理月度 95/5；核心若有 `initial_capital`，总览计入权益并单列 `initial_total`、不参与月供核对；主动侧初始 5% 不自动进现金桶、不跟踪（裁定 16）。Task 8 默认 0 起步路径与此一致。

## 13. 完成定义核对

- [x] `bubble/household.py`：`init/run/status/overview` + `build_overview`；独立家庭账本 4 文件 + 运行期 `.lock`；不写核心/paper。
- [x] 95/5 月供：默认 5000 → 核心 4750 / 主动现金桶 250；每月首个核心已处理交易日；4750 只在核心 `cashflows.csv`，250 只进 `active_cash.json`；不自动注入旧 paper。
- [x] 幂等（no-op 字节不变）、首跑无上限、后续补跑 ≤10 个核心交易日、显式错误、单条 `error` 事件且不推进、原子写、锁冲突、结构/日历自检。
- [x] `overview`：主口径 5% 主动 + 95% 核心、整体目标 25/25/25/25、实际合并权重、账户拆分、严格 15%–35% 告警、主动现金桶未部署清晰展示、主动账本 last 市值 + state.cash、缺失/重复/未运行/落后/冻结处理、95/5 核对告警、核心内部归一化权重仅明细、只读、严格 JSON 可序列化。
- [x] `status`：计划/现金桶/贡献/待补跑/错误/warnings，只读、JSON 可序列化；**修复轮 1 起**与 overview 共用 `_contribution_audit` 的 95/5 核对并告警、`core_not_run` 提示、核心月供次数/合计/initial 单列、`contributions.checks/consistent`、结构化 `issues`。
- [x] **修复轮 1**：Important（status 缺失 95/5 告警）已修复并有回归测试（核心领先 → status 警告；补齐后清除；含 CLI）；overview 显式暴露家庭未处理 error；文档修正体量/初始资金；`--help`/CLI 命令未变。
- [x] 测试离线 tmp_path：**36 passed**（`-W error`）；相关回归 **418 passed**；全量 **1789 passed**；未改既有测试。
- [x] CLI `init/run/status/overview`、`--help` 正常、错误返回 2；未新建 paper 子命令。
- [x] 未改其他文件/既有测试/`permanent.py`/`paper.py`/配置/计划/台账/设计；未安装依赖；未联网；未 `git init/commit`；未写真实 `data/portfolio`、`data/paper`、`data/derived`；未派生子代理。
- [x] 共享任务 `task-10` 收尾置 completed（本报告写入后）。
