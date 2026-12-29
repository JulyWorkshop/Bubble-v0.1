# Bubble 阶段 4 实施计划：构思自动化 + 全市场选股模拟 + ETF 买入持有 + 旧路径收盘成交迁移

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpower-subagent-driven-development (or superpower-executing-plans) to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. 工作区非 git：不 `git init`/commit/push；用 ledger 和任务报告记录版本与证据。

**Goal:** 交付机器优先的 Stage 4 主链路（机器 stage v2 → 安全表达式/指标 → 本地 5368 股前复权全市场模拟 → ETF 买入持有对比 → Skill），并把旧 Stage 1/2 全部改为收盘价成交（用户 2026-12-21 21:25 明确要求）。

**Architecture:** 新建隔离包 `bubble/stage4/`（schema、expr、local_data、metrics、etf、simulator、report、cli），不把全市场逻辑塞进旧单票引擎；旧 Stage 1/2 单独做收盘成交迁移，阶段 3 永久/家庭/风控研究不动。新增 `skills/bubble-stage-author/SKILL.md` 与示例 stage。先离线 TDD，再真实本地数据验收。

**Tech Stack:** Python 3.13.14（项目解释器 `C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe`）、pandas、numpy、既有 `bubble.cost`/`bubble.patterns`/`bubble.sources`/`bubble.signal`（只读复用）；**不新增依赖**。

**Spec:** `docs/superpowers/specs/2026-12-21-bubble-阶段4-构思自动化与全市场模拟-design.md`（已获用户设计批准，含 §12.3 旧路径迁移，2026-12-21 21:25）。

## Global Constraints

- 用户口径（设计 §2 / §4）：**买入=当日收盘价成交；止损=当日收盘价成交；平仓/止盈=当日 high/low/open 区间**（up: high>=price → max(open,price)；down: low<=price → min(open,price)）；不设次日开盘；T+1、停牌、涨停不买/跌停不卖、100 股整手、`DEFAULT_PARAMS` 成本。
- 股票：全市场本地 5368 只、2010-01-04~2025-03-31、初始 100,000；候选按 `(K线分 desc, 6位数字代码 asc, 交易所前缀 asc)`；先剔除一手总成本 > 可用现金的候选；从 k=N 向下找最大 k 使前 k 只每只一手成本 ≤ C/k；选中前 k 只等权 `C/k` 买整手、余钱留下；已有持仓不加仓/不调平；K 线分只用现有 `patterns.detect_patterns` 的 `bonus_score`，只作资金不足排序，不宣称有效。
- 新 stage v2 **机器优先**：`stages/generated/<stage_id>.stage.json`；顶层恰好 `schema_version, stage_id, name, [description], open_condition, buy_condition, stop_loss, close_condition, take_profit`；五条件全必填非空；无 timing 字段；无任意代码；具体语义按设计 §5–§7。
- 旧 Stage 1/2 **本轮必须一起迁移**：旧 timing 只留 `收盘`；旧 `尾盘绝技` `entry_timing="收盘"`；Stage 2 `paper` 无次日 pending、同日收盘成交；旧测试按新口径更新；**阶段 3 的 permanent.py/household.py/risk_study.py 及其已批准数字不改**。
- 数据：`stock data/` 只读（GB18030）；`data/derived/breadth.csv` 只读（旧固定阈值口径，不重算）；`data/cache/index/sh000001.csv` 需要 2010–2025 时可补取，**不自动回退 2014**；不写真实 `data/portfolio`/`data/paper`；测试全用 tmp_path、不联网。
- 所有文件只写 workspace 内；不删 `.workbuddy`/`stock data/`；不改旧测试断言（旧路径相关断言按用户批准的新口径更新除外）；不装包、不接 API、不接实盘、不做 UI/定时任务。
- 测试命令统一用项目解释器：`& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error ...`；警告当错误；最终全量必须绿。
- 每个实现者只写自己任务的文件 + `docs/superpowers/plans/phase4-briefs/task-<id>-report.md`；不写 plan/ledger/设计/别人文件；不派子代理；报告写证据、决策/疑点；不伪造数字。
- 所有报告/文档 UTF-8 中文；新代码类型/错误消息尽量中文明确，便于 agent 修正。

## Review Focus

- 最后一笔买入当日不可卖（T+1）；止损/平仓/止盈/买入的**同日顺序**；被停牌/跌停阻断的退出**不穿透**到低优先级规则。
- `stop_loss` 的 `entry_price`/`holding_days` 语义；`close_condition`/`take_profit` 的 price 表达式只用 `entry_price/open/prev_close`（无未来函数）；`high/low/open` 触发与高开/低开成交价。
- 资金不足：一手都买不起的贵票不能让整天不买；k 缩减与同分 code 排序；整手/费用/现金不为负/卖出回款同日可用。
- 数据：缺失行/`volume==0` 停牌、长期无行情、退市整理、ST 逐行名称、历史涨跌停制度、qfq 链式复权、预热使用 `--start` 前历史、原始数据 NaN 硬失败 vs 有效算术 NaN 计数。
- 旧路径迁移：`paper` 不得残留任何“次日开盘”成交/首日仅生成委托；`state.pending_order` 兼容；promotion/replay/risk 测试按新口径；Stage 3 测试保持。

---


---

## Task 6：report + CLI

**Files:** `bubble/stage4/report.py`、`cli.py`、`__main__.py`；Test `tests/test_stage4_cli.py`（可加 `test_stage4_report.py`）；Report `task-6-report.md`。前置 2,4,5.

**Interfaces:**
```python
# report.py
def write_stock_outputs(result: SimulationResult, out_dir: str|Path) -> Path
def write_etf_outputs(results: Sequence[EtfResult], *, out_dir: str|Path, start: str, end: str, initial_capital: float) -> Path
# cli.py
def build_parser() -> argparse.ArgumentParser
def main(argv: Sequence[str] | None = None) -> int
# __main__.py: raise SystemExit(main())
```
- CLI subcommands exactly `validate`, `stock-backtest`, `etf-backtest`；flags per design §10.2: `validate STAGE [--json]` maybe just positional; `stock-backtest --stage PATH --start YYYYMMDD --end YYYYMMDD --capital 100000 --out DIR [--codes ...] [--strict-nonfinite]`; `etf-backtest --codes 518880,511010,... --start ... --end ... --capital ... --out DIR`. Defaults? start 20100104/end 20250331; capital 100000; etf codes maybe default 4; out default `output/stage4/<...>`? To keep tests deterministic, require `--out`? Design says default path; CLI can default timestamp; tests use --out. 
- `validate` exit 0 valid / 2 invalid; `--json` output `{"ok":bool,"stage_id":...,"errors":[...],"warnings":[...]}`; human output optional. Should not write.
- `stock-backtest` runs simulation, writes outputs; prints Chinese summary; exit 0/2; `--out` must not exist or `--overwrite`? Design says not overwrite existing; implement: if out exists and non-empty -> error; tests. For CLI tests, use tmp; can use `--codes` small synthetic data? CLI uses fixed default data dirs; need allow `--data-dir`? Design CLI didn't list; but for tests, we can add optional `--data-dir`, `--index-path`, `--breadth-path`, `--etf-cache-dir`; useful. Tests can monkeypatch? We can add. Plan says accept optional `--data-dir/--index-path/--breadth-path/--etf-cache-dir` for testing/tuning. Good.
- `report.write_stock_outputs`: writes `summary.json` (result.summary), daily/trades/candidates/positions CSV, `yearly.csv` from summary['yearly'], `report.md` Chinese with metrics/counts/limitations; `allow_nan=False`; strict JSON; file names stable. `write_etf_outputs`: `summary.json` (ETF envelope with results[]), `etf_comparison.csv`, per-code `daily_<code>.csv`/`trades_<code>.csv`, `report.md`（actual contract; old plan typo）; tests assert files/values. CLI handles existing/out overwrite.
- CLI errors: `StageValidationError` → stderr `错误：...` and JSON if validate; return 2; data errors → 2; no partial outputs? write temp dir then rename? Design says no半成品; implement write to temp sibling then rename if complete; or write after compute; if write fails, cleanup. Tests.
- `--help`; exit codes; no new paper/permanent subcommands.

---
