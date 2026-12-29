# Task 8 brief — Bubble 阶段 2

（摘自 docs/superpowers/plans/2026-12-21-bubble-阶段2-模拟盘与双层状态机.md）

### Task 8: 运行手册 + 待办提醒 + 可选真实冒烟

**Files:**
- Create: `docs/stage2-runbook.md`（不改代码）

- [ ] **Step 1: 写 `docs/stage2-runbook.md`**：① 广度回填步骤（**15:00 收盘口径**：Tushare MCP：`trade_cal` 枚举 2025-04-01 至今交易日 → 每个交易日 `daily(trade_date)` 取 `pct_chg` 算 `up_count=count(pct_chg>0)`、`daily_basic(trade_date, limit_status)` 取 `limit_down_count=count(limit_status in (5,6))`、`total=daily` 行数（`vol>0`），逐日调用 `python -m bubble.breadth_online add --date ... --up-count ... --limit-down-count ... --total ...`；说明 `daily_basic` 视权限可能需积分；原教材 14:50 能见度已按用户 2026-12-21 指示延后到 15:00 收盘判断）；② 建账 `python -m bubble.paper init --book b1 --code sh600031 --spec stages/尾盘绝技.signal.json`；③ 每日命令 `python -m bubble.paper run --book b1`；④ 每日 WorkBuddy 自动化提示词模板（先取数算广度追加 CSV，再执行 run，AI 不做交易判断；时间建议交易日 18:30）；⑤ Windows 任务计划程序/未来 exe 的说明；⑥ `status`/`promote` 用法与晋级标准；⑦ 排障（硬失败、补跑上限、akshare 断连）；⑧ **待办提醒：回测上证指数验证条件 D 是否成立**（对比加 D 前后指数后续表现/尾盘绝技信号质量，再决定保留/调 K/删除）。
- [ ] **Step 2: 真实冒烟（可选，需用户授权后再执行，不计入单测）**：回填至少最近 30 个交易日广度后，`python -m bubble.paper init --book smoke --code sh600031 --spec stages/尾盘绝技.signal.json` + `run --book smoke`，检查 `data/paper/unvalidated/smoke/` 各文件；通过后由控制器记录结果到台账。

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

