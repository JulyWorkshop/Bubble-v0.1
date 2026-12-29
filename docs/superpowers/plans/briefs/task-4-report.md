# Task 4 报告：逐日撮合引擎

状态：完成（无 commit；工作区非 git 仓库）

## 1. 交付内容

| 文件 | 说明 |
| --- | --- |
| `bubble/engine.py` | 新建。`run_backtest(df, stage) -> BacktestResult`；`LIMIT_THRESHOLDS` / `LOT_SIZE` / `INITIAL_CAPITAL` / `BacktestResult` |
| `tests/test_engine.py` | 新建。24 个用例，覆盖 brief 全部验收点 |
| `docs/superpowers/plans/briefs/snapshots/task-4/red.txt` | RED 阶段原始输出 |
| `docs/superpowers/plans/briefs/snapshots/task-4/green_focused.txt` | 聚焦测试 GREEN 输出 |
| `docs/superpowers/plans/briefs/snapshots/task-4/green_full.txt` | 全量测试 GREEN 输出 |

## 2. 关键设计决定（含假设）

1. **信号来源**：`StageConfig` 的 `open_condition/buy_condition/close_condition` 是结构化表达式（如 `close_qfq > ma20_qfq`），且引用 MA 等本任务不产生的列；计划中没有信号生成模块。因此约定信号由上游预计算为 `df` 中的布尔列 `entry_signal` / `exit_signal`（别名 `buy_signal`/`sell_signal`、`open_signal`/`close_signal`）。若这些列都不存在，则把 `stage.buy_condition` / `stage.close_condition` 当作列名桥接。引擎只做撮合，不解释表达式。
2. **`signal_depends_on_close` 传递**：该标志不属于 `StageConfig` 的 7 个固定字段（Task 3 的 `__dataclass_fields__` 测试锁定），故作为 `run_backtest` 的关键字参数，按「显式参数 > `df.attrs` > stage 同名属性 > False」解析。为真时尾盘成交回退为次日开盘。
3. **成交价/日**：`次日开盘` = T+1 的 `open_qfq`；`尾盘` = T 的 `close_qfq`。成交记录 `side` 取 `"buy"` / `"sell"`，`date` 为 `pd.Timestamp`。
4. **涨跌停**：`LIMIT_THRESHOLDS = {"main": 0.097, "ST": 0.05, "创业板": 0.20, "科创板": 0.20}`；成交价 `>= 前收*(1+阈值)` 不买、`<= 前收*(1-阈值)` 不卖。前收取 `close_qfq.shift(1)`；首行无前收时不做判定（即 ledger 中「由撮合层处理」）。可用 `board` 列逐行切换或 `limit_threshold` 参数整体覆盖。
5. **停牌**：`volume <= 0` 或缺失视为停牌，不成交。
6. **整手 / T+1**：满仓买入，`int(cash // (price*100)) * 100` 股；持仓以 `[买入日索引, 股数]` 批次记录，卖出仅释放买入日 `< 当日` 的份额，先买先卖。
7. **成本钩子**：本任务零内置成本；可选 `cost_hook(trade) -> float` 在每笔成交后从现金额外扣减，Task 5 可接入。
8. **结果结构**：`daily_equity` 为含 `date, cash, shares, close_qfq, market_value, equity` 的 DataFrame；`equity_curve` 为以日期为索引的 Series；`max_drawdown` 以初始资金及历史峰值为基准；`final_amount` 为末日盯市权益。

## 3. TDD 证据

### RED — 先写测试，确认预期失败

命令：

```bash
python -m pytest tests/test_engine.py -v
```

输出（摘录，完整版见 snapshot）：

```
collecting ... collected 0 items / 1 error
____________________ ERROR collecting tests/test_engine.py ____________________
tests\test_engine.py:22: in <module>
    from bubble.engine import (
E   ModuleNotFoundError: No module named 'bubble.engine'
=========================== short test summary info ============================
ERROR tests/test_engine.py
!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
============================== 1 error in 0.81s ===============================
EXIT: 2
```

为什么是预期失败：`bubble/engine.py` 尚未创建，导入必然失败；测试先于实现落地，符合 TDD 的 RED 步骤。

### 中间修正（测试自身 bug，非实现缺陷）

首轮 GREEN 时 `test_tail_close_limit_up_does_not_buy` 失败：`assert [{'side': 'buy', 'price': 10.0, ...}] == []`。系统化排查确认测试把信号放在索引 1（收盘价 10，非涨停日），而涨停价 11 在索引 2；修正为 `entry=[False, False, True]` 后通过。实现未改动。

### GREEN — 聚焦测试

命令：

```bash
python -m pytest tests/test_engine.py -q
```

输出：

```
........................                                                 [100%]
24 passed in 0.61s
FOCUSED_EXIT: 0
```

### GREEN — 全量测试（报告前一次性运行）

命令：

```bash
python -m pytest -v -W error
```

输出（摘录）：

```
tests/test_engine.py::test_result_and_trade_fields_are_fixed PASSED
...
tests/test_stage.py::test_stage_config_is_immutable PASSED               [100%]
============================= 90 passed in 3.13s ==============================
FULL_EXIT: 0
```

## 4. 自查（self-review）

- 固定字段：`BacktestResult` 5 字段与 trade 4 字段均由测试锁定，未多未少。
- 未来函数：尾盘 + `signal_depends_on_close=True` 已回退；显式参数/`df.attrs` 两条路径均覆盖。
- 涨跌停：开盘与尾盘两条执行路径都过滤；涨停不买、跌停不卖、ST 阈值切换均有测试。
- 停牌、100 股整手、T+1（同日禁卖、次日可卖）均有独立测试。
- 不修改入参 DataFrame：`_prepare` 用 `copy()`，中间列只写在副本上，已测试。
- 无内置成本，钩子默认空操作；`cost_hook` 用例验证买方扣减后权益正确。
- 无状态机、无实盘、无多标的、无自然语言解析；未超范围构建。
- 全量 `-W error` 无警告。

## 5. 关注点 / 遗留

1. **信号表达式未解释**：本任务按约定消费预计算布尔列；若后续希望引擎直接评估 `open_condition/buy_condition`（含 MA 等指标），需新增信号生成模块并明确语法。
2. **失败订单不顺延**：次日开盘遇涨停/停牌，订单当日作废，不滚存到后续交易日（已写测试固定该语义）。
3. **首行前收缺失**：首行不做涨跌停判定；如首行信号为尾盘涨停，无法用前收识别（合成数据需保证有前收行）。真实 akshare qfq 首行 `prev_close` 为 NaN，属同上处理。
4. **`stop_loss`/`take_profit`**：仅作为 StageConfig 元数据透传，本任务未实现止损止盈撮合；ledger 中「单位待 Task 4 定」按「0.07 = 7%（小数比例）」理解，执行逻辑需由信号层或后续任务定义。
5. **`high_qfq`/`low_qfq`**：校验为必需列但撮合只用开/收价；盘中触发（如日内止损）不在本任务范围。
6. **成本与税费**：由 Task 5 通过 `cost_hook` 或后处理接入；本任务结果均为零成本口径。

---

# Fix round 1/5（审查整改）

依据 controller 裁定与审查发现，整改如下。

## A. 变更清单

| 级别 | 发现 | 修复 | 位置 |
| --- | --- | --- | --- |
| Critical | 首行 `prev` 为 NaN 时 `_can_trade` 直接 `return True`，11.0(+10%) 尾盘被误买 | 改为显式 `ValueError`；优先消费上游 `prev_close_qfq` 列，无有效前收则拒绝撮合 | `bubble/engine.py` `_prepare` / `_can_trade` |
| Important | 真实条件被当列名，无匹配则静默零成交 | **固定信号接口**：`df` 必须含 `signal` 列（1=买/0=卖），缺列或非法值一律 `ValueError`；删除条件列名桥接与别名猜测 | `bubble/engine.py` `_prepare` / `run_backtest`；`_signal_series` 已移除 |
| Important | 尾盘 `signal_depends_on_close` 默认 False 有未来函数风险 | 默认 `None` + 任一 timing 为 `尾盘` 即 `ValueError`；删除 `df.attrs` / stage 属性回退，必须显式传 bool | `bubble/engine.py` `_resolve_close_dependence` |
| Minor | `cost_hook` 收到即将 append 的同一 dict，可加 `cost` 键破坏固定字段 | 传 `dict(trade)` 副本 | `bubble/engine.py` `_buy` / `_sell` |
| Minor | `to_numeric(errors="coerce")` 静默把脏价格转 NaN | 改 `errors="raise"`；异常价格显式报错 | `bubble/engine.py` `_prepare` / `_can_trade` |
| Minor | 测试缺口 | 补尾盘跌停不卖、`limit_threshold` 覆盖、显式标志必填等用例 | `tests/test_engine.py` |

补充裁定：`StageConfig` 条件字段明确为声明式元数据，引擎不解析表达式；`signal` 列语义 1=买、0=卖。

## B. 新增/改写覆盖用例（均在 `tests/test_engine.py`）

- 本次要求新增的 4 个：`test_first_row_tail_close_buy_raises_when_prev_missing`（Critical）、`test_missing_signal_column_raises`、`test_tail_close_requires_explicit_signal_depends_on_close`、`test_cost_hook_cannot_mutate_canonical_trade_dict`。
- 其余整改用例：`test_tail_close_ignores_stage_attr_and_df_attrs_without_explicit_arg`（stage 属性回退被移除）、`test_invalid_signal_value_raises`、`test_tail_close_limit_down_does_not_sell`、`test_limit_threshold_override`、`test_upstream_prev_close_qfq_enables_first_row_tail_close`、`test_first_row_tail_close_sell_without_holdings_does_not_raise`、`test_dirty_price_raises_instead_of_silent_nan`、`test_non_bool_signal_depends_on_close_raises`。
- 原基于 `entry_signal`/`exit_signal` 别名的用例全部改写为 `signal` 列接口；删除 `test_stage_condition_name_bridges_to_signal_column` 与 `test_signal_depends_on_close_may_read_from_df_attrs`（对应行为已按裁定废弃）。

## C. 测试命令与输出

命令（按要求）：

```bash
python -m pytest -v -W error "C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests/test_engine.py"
```

输出（摘录，完整版见 `snapshots/task-4/fix_round1.txt`）：

```
tests/test_engine.py::test_missing_signal_column_raises PASSED
tests/test_engine.py::test_first_row_tail_close_buy_raises_when_prev_missing PASSED
tests/test_engine.py::test_tail_close_requires_explicit_signal_depends_on_close PASSED
tests/test_engine.py::test_cost_hook_cannot_mutate_canonical_trade_dict PASSED
...
============================= 32 passed in 0.70s ==============================
EXIT: 0
```

中途 3 个失败均为测试自身构造问题（首行尾盘现在理应报错、字符串写入 float 列需先转 object、T+1 用例后续多出一个卖信号），已修正测试后全绿；实现未因这些失败改动。

附加全量验证：`python -m pytest -q -W error` → `98 passed in 3.30s`，EXIT 0。

## D. 遗留关注

- 首行尾盘撮合现在必须提供 `prev_close_qfq` 或把信号移到第二行；控制器/上游需保证传递。
- 尾盘调用方必须每次显式传 `signal_depends_on_close`，否则报错（符合裁定）。
- `signal` 列每行的 0 视作卖出意图；无持仓时为空操作，不会因缺前收误报错。
