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

## Task B：旧 Stage 2 paper 同日收盘成交迁移

**Files:**
- Modify: `bubble/paper.py`（唯一产品代码文件；必要时 `bubble/promotion.py` 仅当 promotion 逻辑依赖旧成交时序 → 先报告，默认不改）。
- Modify tests: `tests/test_paper_core.py`、`tests/test_paper_cli.py`、`tests/test_paper_replay.py`、`tests/test_promotion.py`、`tests/test_risk_paper.py`（以及任何仍断言旧 paper 次日开盘的旧测试）。
- Do NOT modify: Stage 3 permanent/household/risk_study/tests; Task 1–6 new stage4 files; 旧 `docs`（Task 7 统一文档）。
- Report: `docs/superpowers/plans/phase4-briefs/task-B-report.md`。
- 前置：Task A 已完成（`收盘` timing 可用）。

**行为（设计 §12.3.2）:**
- `step_paper_day` 不再读取/执行上一日 pending，也不再生成下一日 pending；`state.pending_order` 保留 9 键，但新运行恒为 `None`；非空 pending 输入状态明确 `ValueError`（V0.1 无真实旧账本）。
- 每个 run 日 T：场景/信号/owner_spec 条件（≤T 数据）→ 盘中止盈（`take_profit_price` 的 high/low 区间；**取消盘中止损价** `stop_loss_price` 的成交作用）→ 风控评估（原逻辑保留）→ **T 日收盘价执行当天全部买卖**（owner exit/stop/take_profit_condition、风控 clear/reduce、entry）→ 收盘盯市/权益；T 日买入 T 日不可卖（T+1）；停牌/涨停不买/跌停不卖；整手/成本/`DEFAULT_PARAMS` 不变；首日即可收盘成交，不再“首日只生成委托”。
- `orders.csv` 保持既有 **6 列** `order_date,exec_date,side,shares,status,reason`（controller 更正：原计划误写 8 列；以现有 `ORDER_COLUMNS` 为准）；`order_date=exec_date=T`；`filled`/`expired`；`order_generated` 与 `order_filled`/`order_expired` 同日事件；`pending_order` 不再产生。旧 `order_generated`/`order_filled` 事件字段尽量保持，`exec_date/order_date` 按需同日；`trades.csv`/`equity.csv` 列不变。
- 风控/partial `risk_reduce`、`risk_clear`、`risk_trigger/recover/block_buy`、latch/恢复/retry 语义保留并在同日收盘执行；`--risk-config` 继续可选；旧无风控路径默认行为按新成交时点更新，schema/CLI 子命令不变（`--spec` 现在加载 `收盘` 的旧 signal；`pending` 不再生成）。
- `promotion` 仍按 60 交易日/5 完整买卖/指标/未处理错误等；FIFO/closed trades 以同日成交仍适用；`replay`（5 日离线回放）与对账测试更新到新时序；旧 `test_risk_paper` 更新。
- **不得**保留任何“次日开盘成交/首日仅生成委托”旧断言通过旧路径；不得删除测试来规避，应改写为验证新收盘语义；Stage 3 `test_permanent*`/`test_household*`/`test_risk_study*`/`test_risk.py` 保持通过（risk.py 本身不改）。
- 定向：`test_paper_core.py test_paper_cli.py test_paper_replay.py test_promotion.py test_risk_paper.py` 全绿；Stage 1 迁移后的测试也全绿。报告写明变更、新测试（同日收盘、首日成交、stop-loss close、TP intraday、T+1、risk same-day）、旧测试改动、遗留。

- [ ] Step 1: 写失败测试覆盖：首日收盘买、无 pending、旧 pending 报错、同日止损/退场、盘中止盈、T+1、风控同日卖、partial reduce、订单/事件/CSV、replay/promotion/CLI；RED。
- [ ] Step 2: 重构 `step_paper_day` 的顺序/成交/事件/状态；不破坏 `book.json`/CSV 表头；Green。
- [ ] Step 3: 更新所有旧 paper/promotion/replay/risk 测试期望到新收盘语义；确保无“次日开盘”断言残留；定向绿。
- [ ] Step 4: 报告（行为映射、事件/订单示例、测试证据、风险/遗留）。

---
