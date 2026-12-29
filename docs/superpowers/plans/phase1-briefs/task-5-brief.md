# Task 5: 引擎盘中止盈/止损与防重入 `bubble/engine.py`

（来自计划：docs/superpowers/plans/2026-12-20-bubble-阶段1-闭环验证.md）


**Files:**
- Modify: `bubble/engine.py`（`_prepare` ≈ L97-123；`run_backtest` 循环 ≈ L312-352）
- Test: `tests/test_engine.py`（追加，不改既有断言）

**Interfaces:**
- Consumes: 既有 `run_backtest` 入参与内部 `_buy`/`_sell`/`_can_trade`/`_available_shares`
- Produces: 无新参数；当 `df` 含可选列 `take_profit_price` / `stop_loss_price` 时自动启用盘中止盈/止损与离场 latch；无这两列时输出与现在逐字节一致（331 既有测试兜底）

规则：
- `_prepare`：两列存在时 `pd.to_numeric(errors="raise")` 存内部列；NaN 合法（当日不挂单）；非 NaN 且 `<= 0` → `ValueError` 点名列。
- 每日顺序：① 昨日 pending 单今日开盘撮合（保持现状）→ ② **盘中价离场检查** → ③ 今日 signal 处理 → ④ 收盘盯市。
- 盘中检查仅在 `_available_shares(lots, i) > 0`（T+1，今买不可卖）时进行：
  - **止损优先**：若 `stop_loss_price` 非 NaN 且 `low_qfq <= stop_loss_price`：成交价 `min(open_qfq, stop_loss_price)`；若 `_can_trade(is_buy=False)`（跌停/停牌拦截）则不成交，且**当日不再尝试止盈**；成交则卖出全部可卖份额并置 `latch=True`。
  - 否则若 `take_profit_price` 非 NaN 且 `high_qfq >= take_profit_price`：成交价 `max(open_qfq, take_profit_price)`；`_can_trade(is_buy=False)` 通过则卖出并置 `latch=True`。
  - 涨跌停走既有 `_can_trade`（涨停可卖、跌停不卖）；成本仍走既有 `cost_hook`。
- **latch（防重入）**：盘中价卖出后 `latch=True`；此后 `signal==1` 不触发任何买入（不设 `pending_buy`、不尾盘买）；当遇到 `signal==0` 的行时 `latch=False`；latch 为 False 后的下一次 `signal==1` 才可再买。盘中卖出当天即使 `signal==1` 也不得同日回买。无这两列时 latch 永不置位。

- [ ] **Step 1: 写失败测试** — 追加到 `tests/test_engine.py`（复用文件内已有的合成日线 helper/模式）：
  - `test_take_profit_intraday_fills_at_limit_price`：T 日信号 1（次日开盘买），T+1 `open=10.2 < tp=10.5`、`high=10.8` → T+1 卖出价 10.5。
  - `test_take_profit_gap_open_fills_at_open`：T+1 `open=10.8 > tp=10.5` → 成交价 10.8。
  - `test_take_profit_not_triggered_when_high_below`：`high=10.4 < tp=10.5` → 无卖出。
  - `test_stop_loss_intraday_fills_at_stop_price`：`open=10.0 > sl=9.5`、`low=9.2` → 成交价 9.5。
  - `test_stop_loss_gap_down_fills_at_open`：`open=9.2 < sl=9.5` → 成交价 9.2。
  - `test_both_triggered_same_day_stop_loss_priority`：`low <= sl` 且 `high >= tp` → 卖出价取止损规则价。
  - `test_tp_sl_respects_t1`：买入当日 `low<=sl` 且 `high>=tp` → 当日不卖。
  - `test_limit_down_blocks_stop_loss_and_skips_take_profit`：`low <= sl` 且成交价触跌停（≤ prev*(1-阈值)）→ 当日不卖也不走止盈。
  - `test_tp_price_nan_skips_trigger`：前几行 NaN → 不触发；NaN 行过后可触发。
  - `test_non_positive_price_column_raises`：`take_profit_price = 0` → `ValueError`。
  - `test_tp_latch_blocks_reentry_until_signal_resets`：盘中止盈卖出后 signal 连续为 1 → 不买；signal 变 0 后再变 1 → 次日开盘重新买入。
  - `test_tp_sell_same_day_signal_1_no_rebuy`：盘中卖出当天 `signal==1`（含 `entry_timing="尾盘"` 场景）→ 当日不再买。
  - `test_without_price_columns_unchanged`：同输入不加两列与既有行为一致（无新增成交）。
- [ ] **Step 2: 运行测试确认失败** — `python -m pytest -v -W error tests/test_engine.py`，Expected: 新用例 FAIL（无盘中检查/无 latch）。
- [ ] **Step 3: 实现 engine 扩展** — 按上述顺序与规则；确保不改任何既有函数签名与返回值字段。
- [ ] **Step 4: 运行测试确认通过** — `python -m pytest -v -W error tests/test_engine.py` → PASS；再跑**全量** `python -m pytest -q -W error tests/` 确认既有 331 全部原样通过。
- [ ] **Step 5: 记录版本**。
