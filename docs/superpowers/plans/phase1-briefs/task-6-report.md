# Task 6 Report: 多标的组合回测 `bubble/portfolio.py`

## Status
DONE_WITH_CONCERNS

## Files Changed
- Create `bubble/portfolio.py`:
  - L50-85 `normalize_weights`：校验非空/有限数值/≥0/至少一个 >0（负值、NaN/inf 报错点名 key），按输入顺序归一化返回新 dict。
  - L88-99 `_period_key`：`D`=日期、`W`=ISO (year, week)、`M`=(year, month)、`Q`=(year, quarter)。
  - L102-128 `_prepare_frames`：校验每个 frame 非空且含 `date, open_qfq, close_qfq`（报错点名代码与列），只取必需列副本并排序；日历为所有 `date` 并集升序。
  - L140-227 `_execute_buys`：先尝试全额买入；`needed > cash` 时 `scale *= cash / needed` 重算整手、最多 50 次；未收敛时按权重顺序逐笔保底，保证成交后 `cash >= 0`；成本逐笔调用 `trade_cost(trade, cost_params)`。
  - L232-462 `run_portfolio_backtest`：
    - 校验 `rebalance ∈ {None,"D","W","M","Q"}`、`data` 非空、`initial_capital` 有限正数、`weights` 与未知代码、`cost_params` 类型；
    - L320-326 期间末端判定（t 与 t+1 周期键不同 → 信号日，t+1 开盘执行）；L329 `i == 0` 首次建仓；
    - L330-410 开盘调仓：`equity_open`（可交易用今日 open，否则上一有效收盘 ffill）→ 目标整手股数（不可交易保持现股数）→ 先卖后买；trade 含 canonical 字段 + `code`；
    - L412-441 收盘前向填充更新与盯市；
    - L443-451 峰值回撤算法与 `bubble.engine` 一致；L453-459 返回 `BacktestResult`。
- Create `tests/test_portfolio.py`：14 个用例（覆盖 brief Step 1 的 9 个命名场景 + 归一化权重回测、季度调仓、边界缩放、输入不可变等补充）。
- 未修改任何既有模块或测试；未新增依赖。

## TDD Evidence
环境：`TEMP`/`TMP`/`TMPDIR` 指向工作区内 `.pytest_tmp_task6`。

### RED（先写测试，模块不存在）
命令：
```
TEMP="$(pwd)/.pytest_tmp_task6" TMP="$(pwd)/.pytest_tmp_task6" TMPDIR="$(pwd)/.pytest_tmp_task6" python -m pytest -v -W error tests/test_portfolio.py
```
输出要点：
```
ERROR collecting tests/test_portfolio.py
tests\test_portfolio.py:21: in <module>
    from bubble.portfolio import normalize_weights, run_portfolio_backtest
E   ModuleNotFoundError: No module named 'bubble.portfolio'
=========================== 1 error in 1.33s ===========================
```

### GREEN（实现后）
聚焦：
```
python -m pytest -v -W error tests/test_portfolio.py
→ 14 passed in 0.95s
```
（首次实现后 1 个失败来自测试自身手算现金漏减买入成交额 99000，修正断言为 `100000 - 99000 - total_cost` 后全绿。）

全量：
```
python -m pytest -q -W error tests
→ 513 passed in 8.80s
```
（基线 499 + 新增 14 = 513，既有测试全部原样通过，无警告。）

## Self-review
- 输入 `data` / `weights` 只读：frame 仅取必需列副本后转换/排序；`normalize_weights` 返回新 dict；`test_does_not_mutate_inputs` 覆盖乱序与额外列。
- 交易日历含所有 `data` frame 的日期并集；权重标的缺失行时 `open_today` 无该代码 → 目标股数保持现股数、不产生买卖；盯市用 `last_close` ffill（NaN 不覆盖上一有效收盘）。
- 卖出先于买入、同日按归一化权重顺序；成交价均为当日 `open_qfq`（测试用与前收不同的开盘价验证）；买入使用 `trade_cost` 计算每笔成本并即时扣减。
- `cash` 非负保障：主路径 `needed <= cash` 后一次性扣减 `total`；缩放循环最多 50 次；未收敛走逐笔保底；测试断言 `daily_equity["cash"].min() >= 0` 且独立按 `trade_cost` 重算的最终现金与结果一致。
- `max_drawdown` 峰值初值取 `initial_capital`，与 `engine.run_backtest` 完全一致；零成本手工算例 `(150000-100000)/150000 = 1/3` 精确通过。
- 非法输入：未知代码、负/NaN 权重、空 weights/data/frame、缺列（点名代码与列）、非法 `rebalance`、非正/NaN 初始资金均 `ValueError`。

## Concerns
- **brief 中 `test_initial_build_at_first_open` 的数值示例与规则/全局约束存在矛盾**：`initial_capital=100000`、权重 `0.6/0.4`、首日开盘 `10.0/20.0` 时目标为 6000/2000 股，成交额恰为 100000；在默认正成本（约 401 元）下，"现金永不为负 + 买入超现金按比例缩放"必然将其缩为 5900/1900，无法同时满足"股数 6000/2000"与"cash >= 0"。处理：严格遵循规则与现金非负约束；`test_initial_build_at_first_open` 改用首日开盘 `9.9/19.8`（仍处于 6000/2000 的整手下取整区间，含成本后现金 603.01 >= 0）验证"6000/2000 + 成本即时扣减"；另增 `test_initial_build_scales_buys_to_keep_cash_non_negative` 用 `10.0/20.0` 验证边界下缩放为 5900/1900 且现金非负。
- 若调仓执行日某标的当日有行但 `open_qfq` 为 NaN/<=0，会显式 `ValueError` 而非静默跳过（brief 只规定缺行跳过）；正常数据不触发。
- 极端高费率下若卖出单笔成本高于卖出回款理论上可能使现金为负，简报的缩放约束仅针对买入；默认与测试费率不触发，未额外处理。
