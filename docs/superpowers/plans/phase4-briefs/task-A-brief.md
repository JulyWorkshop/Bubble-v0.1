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

## Task A：旧 Stage 1 收盘成交迁移

**Files:**
- Modify: `bubble/stage.py`、`bubble/formula.py`、`bubble/signal.py`（仅 timing/校验相关；其余不改）、`bubble/engine.py`、`bubble/pipeline.py`、`bubble/report.py`（timing 文案引用处）；`stages/尾盘绝技.json`、`stages/尾盘绝技.signal.json`。
- Modify tests: `tests/test_stage.py`、`tests/test_formula.py`、`tests/test_signal.py`、`tests/test_engine.py`、`tests/test_pipeline.py`、`tests/test_report.py`（仅受新 timing/成交口径影响的断言）。
- Do NOT modify: `bubble/paper.py`（Task B）、Stage 3 模块/tests、`bubble/data.py`/`adjust.py`/`cost.py`/`main.py`（除非失败证明必须；先报告 controller）。
- Report: `docs/superpowers/plans/phase4-briefs/task-A-report.md`。

**Interfaces / 行为（设计 §12.3.1）:**
- `bubble.stage.TIMINGS == ("收盘",)`；`Timing` 只留 `CLOSE = "收盘"`；`REQUIRED_FIELDS` 7 字段名不变。
- `formula` 的 `entry_timing` 合法值仅 `收盘`；`signal_depends_on_close=True` + `收盘` 合法；`signal_depends_on_close` 仍必填 bool；旧 `尾盘`/`次日开盘` 值被拒绝。
- `engine.run_backtest` 只在**当日收盘价**成交：`signal==1` 且无 latch/现金足够 → 收盘买；`signal==0` → 收盘卖（T+1、停牌、涨停不买/跌停不卖）；`take_profit_price` 仍日内 `high>=tp` → `max(open,tp)` 卖；`stop_loss_price` 不再产生盘中止损（保留字段校验/deprecated；旧测试相应更新）；不再有 pending/次日开盘；`signal_depends_on_close` 参数仍显式必填，但不再与 `收盘` 冲突。
- `pipeline` 使用 `entry_timing="收盘"`、`exit_timing="收盘"`（`to_stage_fields` 亦同）；CLI 输出/报告/README 中 timing 文案更新；`stages/尾盘绝技.json/.signal.json` 的 `entry_timing="收盘"`；旧 `信号`/`引擎`/`公式`/`pipeline`/`report` 测试按新口径更新。
- 不保留旧“次日开盘”成交分支/测试期望；不修改旧 `尾盘绝技` 规则文本中的策略条件（只改 timing 与相关描述）；`stop_loss` 条件仍是 `close < ma(close,30)`。
- 试运行：`tests/test_stage.py tests/test_formula.py tests/test_signal.py tests/test_engine.py tests/test_pipeline.py tests/test_report.py` 全绿；其他旧 paper 测试暂由 Task B 负责（可先报告其预期失败，不把 paper 改坏）。

- [ ] Step 1: 写/改失败测试：旧 timing 被拒、`收盘` 合法、依赖收盘的可收盘买入、T 日信号 T 日收盘成交、止损收盘成交、止盈日内、不再有次日 pending、旧 `尾盘绝技` spec 加载；RED。
- [ ] Step 2: 实现 timing enum/校验/engine/pipeline/spec 更新；Green。
- [ ] Step 3: 更新所有受影响旧测试期望（不改其他规则）；跑定向全绿；核对 `grep` 旧 timing 在旧 Stage1 代码/测试/尾盘 spec 中已清除（历史文档除外）。
- [ ] Step 4: 写报告（变更、测试、残留旧 paper 测试预期、决策）。

**Interfaces produced:** `收盘` timing；engine 收盘成交；pipeline 可用；尾盘 spec 可用；供 Task B 的 paper 使用。

---
