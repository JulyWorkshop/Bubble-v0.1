# Task 5 Report: 引擎盘中止盈/止损与防重入 `bubble/engine.py`

## Status
DONE

## Files Changed
- `bubble/engine.py`:
  - L79: 新增 `_OPTIONAL_PRICE_COLUMNS = ("take_profit_price", "stop_loss_price")`
  - L130-137 (`_prepare`): 存在可选列时 `pd.to_numeric(errors="raise")` 存内部列 `_take_profit_price` / `_stop_loss_price`；NaN 合法；非 NaN 且 `<= 0` 抛 `ValueError` 点名列名。
  - L328-334 (`run_backtest`): `latch` 标志与可选内部列的局部引用；L358-395: 每日 ② 盘中价离场（仅 `_available_shares(lots, i) > 0`；止损优先，触发但 `_can_trade(is_buy=False)` 失败时不回退止盈；成交卖出可卖份额并 `latch=True`，成本仍走 `cost_hook`）。
  - L398-420: 每日 ③ 信号处理；`latch` 为真时 `signal==1` 不设 `pending_buy`/不尾盘买；`signal==0` 时清 `latch`。
  - 模块/函数 docstring 补充可选列与 latch 说明。
- `tests/test_engine.py`: 仅追加（L420-655），既有断言一字未改；新增 13 个用例（全部按 brief 命名）。
- 未修改其他 `bubble/` 模块、函数签名、`BacktestResult`/trade 固定字段、成本合同。

## TDD Evidence
环境：`TEMP`/`TMP`/`TMPDIR` 指向工作区内 `.pytest_tmp`（测试后已清理）。

### RED（先写测试，未实现）
命令：
```
TEMP="$(pwd)/.pytest_tmp" TMP="$(pwd)/.pytest_tmp" TMPDIR="$(pwd)/.pytest_tmp" python -m pytest -q -W error tests/test_engine.py
```
输出要点：
```
35 passed, 10 failed
FAILED test_take_profit_intraday_fills_at_limit_price
FAILED test_take_profit_gap_open_fills_at_open
FAILED test_stop_loss_intraday_fills_at_stop_price
FAILED test_stop_loss_gap_down_fills_at_open
FAILED test_both_triggered_same_day_stop_loss_priority
FAILED test_tp_price_nan_skips_trigger
FAILED test_non_positive_price_column_raises (DID NOT RAISE ValueError)
FAILED test_tp_latch_blocks_reentry_until_signal_resets
FAILED test_tp_sell_same_day_signal_1_no_rebuy
FAILED test_without_price_columns_unchanged
```
其余 3 个新用例（`test_take_profit_not_triggered_when_high_below`、`test_tp_sl_respects_t1`、`test_limit_down_blocks_stop_loss_and_skips_take_profit`）在无实现时自然通过，作为回归护栏。基线 32 个既有 engine 用例始终通过。

### GREEN（实现后）
聚焦：
```
python -m pytest -q -W error tests/test_engine.py
→ 45 passed in 1.02s
```
全量：
```
python -m pytest -q -W error tests
→ 499 passed in 9.02s
```
（基线 486 + 新增 13 = 499；既有 486 全部原样通过。）

## Self-review
- `_prepare` 中可选列独立处理（仅一列存在时另一列视为全 NaN），两列缺失时不添加内部列；非正价格报错信息包含列名，满足 `match=`。
- 每日顺序严格为 ① 昨日 pending 开盘撮合 → ② 盘中离场 → ③ 今日信号 → ④ 收盘盯市。
- 盘中检查包裹在 `_available_shares(lots, i) > 0` 内，买入当日不卖；卖出调用既有 `_sell`（只卖可卖份额并走 `cost_hook` 副本）。
- 止损触发但成交价触跌停（`_can_trade(is_buy=False)` 为 False）时 `elif` 不进入，确实跳过当日止盈。
- latch 置位后 `signal==1` 分支整体跳过（无极小挂单、无尾盘买、无同日回买）；`signal==0` 分支先清 latch；平仓状态 `signal==0` 仅设置无持仓的 `pending_sell`，不产生成交。
- 无两列时：`latch` 恒 False，`sl_price`/`tp_price` 为 NaN，条件永不成立，输出与旧版一致；`test_run_backtest_does_not_mutate_input` 通过（内部列只写入副本）。
- 测试中 `test_tp_sell_same_day_signal_1_no_rebuy` 同时覆盖 `entry_timing="次日开盘"`（阻断次日 pending 买）与 `entry_timing="尾盘"`（阻断当日收盘买）。

## Concerns
- brief 中"T 日信号 1（次日开盘买），T+1 ... 卖出价 10.5"与 `test_tp_sl_respects_t1` 共同约束下，实现测试按"买入日为 T、其下一交易日为 T+1 盘中离场日"构造；与规则完全一致。
- 若某日开盘价缺失（NaN）且触发 SL/TP，`min/max` 会得到 NaN 并由 `_can_trade` 抛既有"成交价格无效"异常；测试数据均为有效开盘价，未新增特殊处理。
