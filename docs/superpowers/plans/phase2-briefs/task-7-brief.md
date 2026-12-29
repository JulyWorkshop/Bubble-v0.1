# Task 7 brief — Bubble 阶段 2

（摘自 docs/superpowers/plans/2026-12-21-bubble-阶段2-模拟盘与双层状态机.md）

### Task 7: 连续 5 个交易日离线回放 + 整段回测对账 `tests/test_paper_replay.py`

**Files:**
- Create: `tests/test_paper_replay.py`

**Interfaces:**
- 仅测试：用 Task 6 的 `init_book/run_book` 与 fake `fetch`，离线驱动。

- [ ] **Step 1: 写测试**
  - `test_five_day_unattended_replay`：合成 40+ 个交易日（预热 35 天 + 连续 5 天待跑）；某日满足 A/B/C/D（`ScenarioConfig` 用低阈值/小窗口便于构造 bull），中间安排一日转 bear；连续 5 次 `run_book(date=第 i 天)`；断言：`equity.csv` 恰 5 行且日期连续、`last_run_date==第 5 天`、`trading_days==5`、`events.jsonl` 有 `run` 事件 5 条与 `scenario` 切换记录、`state.json` 合法；再跑第 5 天 → `noop` 且所有文件字节不变。
  - `test_empty_position_on_non_bull_day_has_no_orders`：非牛市日 entry 全真也不产生买单；持仓中切熊市不产生卖单、直到 owner_spec 条件触发。
  - `test_reconcile_with_engine_on_simple_case`：同一合成数据（价格选为使 `cash - shares*price >= buy_cost` 的样本，如起始价 12.10 使纸面与 `engine._buy` 同手数）、场景恒 bull（config 阈值 0/宽松）、spec 仅 `entry=("close > ma(close,2)",)`、`exit=("close < ma(close,2)",)`、无 TP/SL 价；分别跑 `run_book` 5 天与 `evaluate_signals` + `run_backtest`（`SignalSpec` 转 `SimpleNamespace(entry_timing, exit_timing)`，`make_cost_hook(DEFAULT_PARAMS)`）；断言成交的 `date/side/price/shares` 逐笔一致、最终 `equity` 相同（`pytest.approx`）；并在测试注释写明"仅覆盖无停牌/涨跌停阻塞且成本不触发手数差的样本"。
- [ ] **Step 2: 运行确认通过**：`python -m pytest -q -W error tests/test_paper_replay.py` 与全量 `python -m pytest -q -W error tests` → 全 PASS。

---

## Global Constraints

- 只考虑 A 股与大陆市场；价格/均线口径默认**前复权**；`signal` 1=买 / 0=卖；timing 枚举逐字 `尾盘` / `次日开盘`；`signal_depends_on_close` 必填。
- 成本默认不可调低：`bubble.cost.DEFAULT_PARAMS`（佣金 3‰ 最低 5 元双向、印花税 0.5‰ 卖出、过户费 0.01‰ 双向、滑点 0.1% 双向）。
- 撮合约束：整手 100 股、T+1（买入当日不可卖）、停牌（volume<=0/NaN）不成交、涨跌停不成交（`engine.LIMIT_THRESHOLDS`：main 0.097 / ST 0.05 / 创业板 0.20 / 科创板 0.20）、未成交委托当日作废不顺延。**纸面账本买入按"含买入成本后现金不为负"的最大整手**（与 `engine._buy` 可能差 1 手）。
- 场景判定（用户已确认）：A=`market_close > ma(market_close, 5)`；B=`up_count >= 1800`；C=`limit_down_count < 15`；**B/C 均按 15:00 收盘口径（收盘价）统计**——用户 2026-12-21 指示：A 股已全面盘后交易且本地日线无 14:50 数据，回测/模拟盘统一按收盘价计算，原教材"尾盘 14:50 判断能见度"延后到 15:00 收盘判断（`stages/尾盘绝技.json` 原文不动）；D=非"此前连续 K=5 个交易日收盘都在 MA5 下方、今日第一次收盘站上 MA5"。**牛市=A∧B∧C∧D；震荡市=A∧B∧¬C（只满足 A、B 两条）；其余全是熊市；预热不足=数据不足**。不设滞回；长线不套用短线牛熊。场景规则不用 `total`，不改 `signal.ALLOWED_COLUMNS`。
- 默认映射：每账本独立 `stage_map`：`bull=stages/尾盘绝技.signal.json`，`oscillation/bear/insufficient=null`（空仓=只禁新开仓）。**空仓/场景切换不产生卖单**；持仓只由建仓时登记的 `owner_spec` 的 `exit`/`stop_loss`/`take_profit_condition` 管理（属交易方法，不是风控）。
- 晋级（用户已确认，参照邢不行 class7 指标）：`trading_days>=60`、完整平仓≥5 笔、总收益>0、年化收益>同期上证指数年化、最大回撤≤15%、年化收益/最大回撤≥1、无未处理错误事件、必须 `promote` 命令 + `--confirm` 人工确认；**晋级=复制快照+冻结原账本**，绝不自动晋级。
- 账本：`data/paper/{unvalidated,validated,pending_live}/<book_id>/` 相互隔离；`pending_live` 不运行；冻结（`promoted_at` 非空）账本不运行。当日数据缺失/覆盖不足 = 硬失败（返回 2、不落盘、不推进 `last_run_date`）。
- **不改动** `bubble/data.py`、`bubble/adjust.py`、`bubble/stage.py`、`bubble/formula.py`、`bubble/cost.py`、`bubble/main.py` 六个受保护模块；既有 556 项测试断言一个都不能改；不得改 `signal.ALLOWED_COLUMNS`/`ALLOWED_FUNCTIONS` 的既有断言。需要用的私有助手可只读调用（`bubble.main._infer_board`）。
- 所有文件只写在 `C:/Users/July Workshop/Desktop/Target/Bubble V0.1` 内；**不做 git commit**；每任务完成由控制器追加台账。文本 UTF-8。测试离线，不联网；不写真实 `data/paper` / `data/derived/breadth_online.csv`（用 `tmp_path`）。
- 日期对外格式 `YYYY-MM-DD`（CSV/JSON），CLI 参数接受 `YYYYMMDD` 与 `YYYY-MM-DD`。

