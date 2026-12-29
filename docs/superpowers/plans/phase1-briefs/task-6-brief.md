# Task 6: 多标的组合回测 `bubble/portfolio.py`

（来自计划：docs/superpowers/plans/2026-12-20-bubble-阶段1-闭环验证.md）


**Files:**
- Create: `bubble/portfolio.py`
- Test: `tests/test_portfolio.py`

**Interfaces:**
- Consumes: `bubble.engine.BacktestResult`、`bubble.engine.LOT_SIZE`、`bubble.engine.INITIAL_CAPITAL`、`bubble.cost.trade_cost`、`bubble.cost.DEFAULT_PARAMS`、`bubble.cost.CostParams`
- Produces:
  - `normalize_weights(weights: Mapping[str, float]) -> dict[str, float]`（非空、数值有限且 ≥0、至少一个 >0，否则 `ValueError`；返回按输入顺序、和为 1 的 dict）
  - `run_portfolio_backtest(data: Mapping[str, pd.DataFrame], weights: Mapping[str, float], *, initial_capital: float = 100_000.0, rebalance: str | None = "M", cost_params: CostParams | Mapping[str, float] | None = None) -> BacktestResult`
  - `rebalance` 合法值：`None | "D" | "W" | "M" | "Q"`，其他 → `ValueError`

规则：
- 入参校验：`weights` 非空、每个 key 在 `data` 中（否则 `ValueError` 点名未知代码）；`data` 非空；每个 frame 非空且含 `date, open_qfq, close_qfq`（缺列 `ValueError` 点名代码与列）；`initial_capital > 0`。
- 交易日历 = 所有标的 `date` 的并集升序；每日收盘 `close_qfq` 按日历 forward-fill 用于盯市；`open_qfq` 仅在该标的当日有行时可用，缺行则该标的当日不可交易（跳过其订单，持仓不变）。
- 权重漂移目标始终为归一化权重；期间末端判定：某日 t 与下一交易日 t+1 的周期键不同（`M`=(year,month)、`Q`=(year,quarter)、`W`=ISO (year,week)、`D`=每日），则 t 为再平衡信号日，**t+1 开盘**执行调仓；`None` 仅首次建仓。
- **首次建仓**（日历首日开盘）：按目标权重、初始资金=现金执行一次调仓（无卖出）。
- **调仓（开盘执行）**：`equity_open = cash + Σ shares[c] * (今日可交易 ? open_qfq : 上一交易日收盘 ffill)`；`target_value[c] = w[c] * equity_open`；可交易标的 `target_shares[c] = floor(target_value / (price*100))*100`，不可交易标的保持现股数；先按 `shares > target` 卖出差额（成交价=今日开盘价，扣 `trade_cost`），卖出回款进入现金；再按 `shares < target` 买入差额：
  - 若"差额股数×价格 + 成本"总额 ≤ 现金，全部买入；
  - 否则按可用现金比例缩放所有买入（迭代 `scale *= cash / needed` 重算整手股数，最多 50 次），确保每笔买入后 `cash >= 0`；仍买不起 100 股则跳过。
  - 每笔成交 trade dict：`{"date", "side", "price", "shares", "code"}`（前 4 个为 canonical 固定字段，`code` 为组合层追加）；成本从现金即时扣减。
- 逐日 `daily_equity` 列：`date, cash, market_value, equity`；`equity_curve` 为日期索引的 `equity` Series；`max_drawdown` 用与 engine 相同的峰值回撤算法；`final_amount` = 最后一行 equity；返回 `BacktestResult`（trades 顺序：按日期，同日先卖后买）。
- 不修改输入的 `data`/`weights`。

- [ ] **Step 1: 写失败测试** — `tests/test_portfolio.py`：
  - `test_normalize_weights`：`{"A":1,"B":3}` → `{"A":0.25,"B":0.75}`；已有和 1 不变；空/负/NaN/全 0 → `ValueError`。
  - `test_initial_build_at_first_open`：2 只 ETF 3 个交易日，`initial_capital=100000`、权重 0.6/0.4、首日开盘 10.0/20.0；断言首日 2 笔买入：股数 6000/2000、`code` 正确、`cash = 100000 - 成本合计 >= 0`、`final_amount == equity_curve.iloc[-1]`。
  - `test_month_end_rebalance_executes_next_open`：构造跨月日线，A 月末前大涨导致超配；断言再平衡卖出 A、买入 B 的成交日期 = 下一月首个交易日、价格 = 当日 `open_qfq`；调仓后权重接近目标（允许整手误差）。
  - `test_rebalance_none_no_trades_after_initial`：`rebalance=None` 仅首日 2 笔买入。
  - `test_weekly_and_daily_rebalance_schedules`：`"W"` 每周首交易日有调仓动作、`"D"` 每日检查（价格不变时无成交也可接受，验证不报错且日期序列正确）。
  - `test_cash_never_negative_and_costs_deducted`：断言 `daily_equity["cash"].min() >= 0`；总成本与 `trade_cost` 逐笔求和一致；高费率 `cost_params` 下买入自动缩减整手。
  - `test_missing_symbol_row_skips_trade_and_holds`：某标的在调仓执行日缺行 → 该日不对其下单，其持仓保持不变。
  - `test_drawdown_manual`：手工构造先涨后跌价格，断言 `max_drawdown` 与手算一致。
  - `test_invalid_inputs_raise`：未知代码、负权重、空 data、缺 `close_qfq` 列、非法 `rebalance="X"`。
- [ ] **Step 2: 运行测试确认失败** — `python -m pytest -v -W error tests/test_portfolio.py`，Expected: FAIL（模块不存在）。
- [ ] **Step 3: 实现 `bubble/portfolio.py`**。
- [ ] **Step 4: 运行测试确认通过** — `python -m pytest -v -W error tests/test_portfolio.py` → PASS；全量 `python -m pytest -q -W error tests/` 全绿无警告。
- [ ] **Step 5: 记录版本**。
