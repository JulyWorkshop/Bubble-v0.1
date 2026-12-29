# Task 7 报告 — 连续 5 个交易日离线回放 + 整段回测对账 `tests/test_paper_replay.py`

## 结论

DONE。仅新增 `tests/test_paper_replay.py`（3 项测试，883 行），**未改动任何生产模块或既有测试**；未发现生产 bug。
`python -m pytest -q -W error tests/test_paper_replay.py` → **3 passed**；全量 `python -m pytest -q -W error tests` → **892 passed**（原 889 + 3）。
未做 git 操作；未写入真实 `data/paper` / `data/derived/breadth_online.csv`，全程 `tmp_path` + `monkeypatch` 假 `fetch_daily`。

## 改动文件

| 文件 | 类型 | 说明 |
|---|---|---|
| `tests/test_paper_replay.py` | Create | 阶段 2 Task 7 的 3 项离线测试 + 合成夹具 |
| `docs/superpowers/plans/phase2-briefs/task-7-report.md` | Create | 本报告 |

## 测试夹具（`tests/test_paper_replay.py`）

- 时间轴常量（`:45`）：`N_DAYS = 140`、`ALL_DATES = pd.bdate_range("2023-08-01", periods=140)`、`FIRST_RUN_IDX = N_DAYS - 5 = 135`（预热 135 天 + 连续 5 个待跑交易日，最后一天 `2024-02-12`）。
- `LAX_SCENARIO`（`:55`）：`index_ma_window=2 / breadth_up_threshold=100 / limit_down_threshold=50 / false_reversal_lookback_days=2`。指数每日 +1.0 单调上行 → A 恒真、D 在预热后恒真；`up_count=2000 >= 100` → B 真，`limit_down_count=5 < 50` → C 真 → 牛市。把某日 `up_count` 压到 `50`（B 假）即得 **bear**（注意：只调 `limit_down_count` 会得到 `oscillation`，不是熊市）。
- `_write_spec`（`:80`）：最小内联 SignalSpec（无 `formula` 键，`entry_timing="次日开盘"`、`signal_depends_on_close=True`、`entry=["close > ma(close, 2)"]`、`exit=["close < ma(close, 2)"]`、`stop_loss=[]`、`take_profit={"condition": ...}`、`unevaluated_rules=[]`），默认 TP 条件 `high >= 999999`（恒假）。
- `_make_config_dir`（`:98`）：`state_machine.json` 仅 `bull -> <绝对 spec 路径>`，其余 `null`；`scenario_rules.json` = `LAX_SCENARIO`；`promotion.json` 用项目默认门槛值（本任务不涉及晋级）。
- `_stock_frame` / `_make_index_frame` / `_write_breadth`（`:122/:169/:189`）：统一列日线（`SOURCE_COLUMNS`，`adjust_available=True` 前复权直给、`is_st=False`、volume 恒正）、指数日线（含 `is_st`）、广度 CSV（`date/up_count/limit_down_count/total`）。
- `_setup`（`:225`）：写 tmp 配置/广度表、`monkeypatch.setattr(paper_mod, "fetch_daily", fake_fetch_daily)`；fake 按 `asset=="auto"` 返回个股帧、否则指数帧，并按 `[start, end]` 掩码；记录调用。`breadth_online` 指向不存在的路径（`load_combined_breadth` 只看历史表）。

## 各测试要点

### 1. `test_five_day_unattended_replay`（`:315`）

- 数据：个股 close 每日 +0.02 缓升（10.0 起，open = close - 0.05）；指数单调上行；广度除 `FIRST_RUN_IDX+2`（D3）`up_count=50` 外均为 `UP_OK` → 场景序列 `bull, bull, bear, bull, bull`。
- 驱动：`init_book` → 循环 5 次 `run_book(..., date=第 i 天)`，每次断言 `noop is False` 且 `dates == [当天]`（每次恰推进 1 天）。
- 摘要断言：场景序列；`stage` 序列（bear 日为 `None`）；D1 盘后 `pending_order == {order_date: D1, side: "buy", reason: "entry", spec_path: spec}` 且无成交；D2 开盘成交 1 笔 buy（价 = `closes[D2] - 0.05`、整手）；D3–D5 `trades/orders == []`、持股不变、`pending_order is None`（持仓穿越牛→熊切换不产生卖单）。
- 账本文件：目录恰 6 个文件；`load_book` → `last_run_date == D5`、`trading_days == 5`、`promoted_at is None`；`equity.csv` 恰 5 行且日期 == D1..D5（连续 5 个交易日）；`scenario` 列 5 项；`stage` 列（bear 行为空）；`equity == cash + market_value`；末日 `equity` 与 summary 一致；首日 equity == 100000。
- `events.jsonl`：`type=="run"` 恰 5 条且日期为 D1..D5；4 个牛市日 `A/B/C/D is True`、`entry_all is True`、`stage == spec`；D3 `B is False`、`stage/entry_all is None`；`scenario` 事件恰 3 条：`(D1, None, "bull")`、`(D3, "bull", "bear")`、`(D4, "bear", "bull")`；`order_generated` 恰 1 条 `(D1, "buy", "entry")`。
- `trades.csv` 1 行（D2 buy / entry / 整手 / cost > 0）、`orders.csv` 1 行（D1 下单 → D2 filled / entry）。
- `state.json`：严格 JSON 可 `allow_nan=False` 往返且键集为固定 9 键；`load_state`：`scenario=="bull"`、`previous_scenario=="bull"`、`streak==2`、`shares==buy_shares`、`buy_date==D2`、`owner_spec==spec`、`pending_order is None`、`latch is False`、`cash` 与 equity.csv 末日一致。
- 幂等：对全部 6 个文件取 `read_bytes()` 快照 → 再跑 `date=D5` → `noop is True`、`dates == []`、`last_run_date == D5`、`trades/orders == []`，重取字节与快照**完全相等**，`trading_days` 仍为 5。

### 2. `test_empty_position_on_non_bull_day_has_no_orders`（`:518`）

- 数据：预热 135 天每日 −0.02 单调下行（`close < ma(close,2)`，entry 恒假、exit 恒真），尾部 5 天手工定价 D1..D5 = 12.70 / 12.90 / 13.10 / 12.80 / 13.05；主广度表 D3、D4、D5 `up_count=50`（bear），D1、D2 为 bull；另一张全天 `up_count=50` 的广度表供"空仓 + 非牛市日"账本用。
- 表达式真值对照（直接对合成 close 调 `evaluate_expression`）：D1 `close > ma2` 真（12.70 > 12.60）、D2 真、D3 `close < ma2` 假（13.10 > 13.00）、D4 `close < ma2` 真（12.80 < 12.95）、D5 `close > ma2` 真（13.05 > 12.925）——确保"entry/exit 为真/假"不是靠 paper 间接推断。
- (a) 账本 `bear-only`（全天熊市）：连跑 D1、D2，每日摘要 `scenario=="bear"`、`stage is None`、`trades==[]`、`orders==[]`、`pending_order is None`、`shares==0`、`equity==100000`；`orders.csv/trades.csv` 0 行；`equity.csv` 2 行 scenario 均 bear、stage 均空；events 无 `order_generated/order_filled/trade`，2 条 run 均 `B is False`、`entry_all is None`；`load_state` 空仓、无 pending、scenario bear。结合上面 D1/D2 entry 表达式为真 → "非牛市日 entry 全真也不产生买单"。
- (b) 账本 `owner`（持仓穿越牛→熊）：
  - D1（bull）：生成 buy 委托；D2 开盘成交 `held` 股，D2 `pending_order is None`（exit 假，继续持有）；
  - D3（bear，stage None）：`trades/orders == []`、`shares == held`、`pending_order is None` → 切熊市当日不产生卖单；
  - D4（bear）：`owner_spec` 的 exit 触发 → `pending_order == {order_date: D4, side: "sell", reason: "exit", spec_path: spec}`，当日仍无成交/委托行；
  - D5（bear）：开盘价（`closes[D5] - 0.05 = 13.00`）全部卖出，`orders[0]` 为 D4→D5 filled；清仓后仍熊市 → `pending_order is None`、`shares == 0`（虽然 D5 entry 为真）；
  - 落盘核对：`trades.csv` 两行 `buy(D2, entry) / sell(D5, exit)`；`orders.csv` 两行 `D1→D2 / D3→D4` 均 filled；`equity.csv` 场景 `bull, bull, bear, bear, bear`；events 的 `order_generated` 仅 `(D1, buy, entry)` 与 `(D4, sell, exit)`（D3 切熊当日无委托），`scenario` 切换为 `(D1, None, bull)`、`(D3, bull, bear)`。

### 3. `test_reconcile_with_engine_on_simple_case`（`:693`）

- 覆盖范围声明（docstring）：仅覆盖"无停牌 / 无涨跌停阻塞、且成本不触发手数差"的样本——volume 恒正、成交开盘价相对前收涨跌 < 2%（远离 ±9.7% 主板阈值）、spec 不设 `take_profit_price / stop_loss_price`（无盘中止盈止损、无 latch）。
- 数据：预热 135 天 close 每日 −0.027 单调下行（`close < ma(close,2)`，entry 恒假 → `evaluate_signals` 预热段 `signal` 全 0、`position=False`）；尾部 5 天 `(open, high, low, close)`：D1 `(12.45, 12.53, 12.42, 12.50)`、D2 `(12.10, 12.65, 12.05, 12.60)`、D3 `(12.40, 12.45, 12.25, 12.30)`、D4 `(12.50, 12.58, 12.47, 12.55)`、D5 `(12.30, 12.75, 12.25, 12.70)`。
- spec：`entry=("close > ma(close, 2)",)`、`exit=("close < ma(close, 2)",)`、`stop_loss=()`、`take_profit_condition="high >= ma(close, 2)"`、无 TP/SL 价；`entry_timing="次日开盘"`、`signal_depends_on_close=True`。场景恒 bull（`_setup` 未改广度 → 全 `UP_OK`），5 日摘要均 bull。
- 纸面侧：`run_book` 逐日 5 次；`trades.csv` 读出 `(date, side, price, shares)` 有序列表。
- 引擎侧（镜像 `paper.run_book` 工作帧口径）：`build_qfq_prices(stock)` → 裁到 `[target - 120 天, target]`（`required_total = max(required_lookback(spec)=1, scenario_warmup=2+2+5=9)` → `max(120, 28) = 120` 自然日，与 `run_book` 同式）→ `prev_close = close_qfq.shift(1)` 在裁剪后帧上派生（同 `_build_stock_full`）→ 工作帧列 `date/open/high/low/close/volume/prev_close/board` → `evaluate_signals(stock_work, spec, market=index_work, breadth=breadth_work)` → `signal` 列；构造 `engine_df`（`open_qfq/high_qfq/low_qfq/close_qfq/signal/volume/prev_close_qfq/board`，不含 TP/SL 价列）→ `run_backtest(engine_df, SimpleNamespace(entry_timing="次日开盘", exit_timing="次日开盘"), signal_depends_on_close=True, cost_hook=make_cost_hook(DEFAULT_PARAMS), initial_capital=100000.0)`。
- 断言：
  - 信号：预热段（`date < D1`）`signal` 全 0；D1..D5 = `[1, 0, 0, 1, 0]`；
  - 逐笔成交：纸面 == 引擎（3 笔，有序）：`(D2, buy, 12.10, 8200)`、`(D3, sell, 12.40, 8200)`、`(D5, buy, 12.30, 8200)`；`len(paper_records) == 3`（不会退化成零成交而"假通过"）；`pytest.approx([12.10, 12.40, 12.30])`；两口径手数列表均为 `[8200, 8200, 8200]`（测试注释写明"成本不触发手数差"的算术：首买 `100000/(12.10*100) → 82 手`，成交额 99220 + 成本 397.8722 = 99617.8722 ≤ 100000 余款 382.13；二次买 现金 ≈ 101603.55、价 12.30 → 82 手，成交额 100860 + 成本 404.4486 后余款 ≈ 339.10）；
  - 逐日权益：paper `equity.csv` 每日 `equity / cash / market_value` 与 engine `daily_equity` 同日行相等（`rel=1e-12, abs=1e-6`）；
  - 最终权益：`paper_results[-1]["equity"] == approx(engine_result.final_amount)`；末日持股 `8200` 两口径相同；
  - 纸面 D5 收盘挂出次日卖单 `{order_date: D5, side: "sell", reason: "take_profit", spec_path: spec}`，与信号 D5=0 对应。

## TDD 证据（RED / GREEN）

生产实现（Task 4–6）已完成，本次只新增测试。为证明断言具备鉴别力，除首次运行的真实失败外，做了两次**仅内存故障注入**（不修改、不落盘任何生产文件；`pytest.main` 同进程运行后立即恢复原函数）。

### RED-1（开发中真实失败：`-W error` 下 pandas 3.1 告警）
命令：`python -m pytest -q -W error tests/test_paper_replay.py`
```
E           pandas.errors.Pandas4Warning: 'str' is not supported as a fill value for float64 dtype. ...
FAILED tests/test_paper_replay.py::test_empty_position_on_non_bull_day_has_no_orders
1 failed, 2 passed in 3.22s
```
修复：新增 `_stage_text`（`:206`）逐值把 `equity.csv` 的 stage 列（空 stage 读回为 NaN）转成文本，不再用 `fillna("")`。

### RED-2（开发中真实失败：测试数据把 D5 误设为牛市）
命令：`python -m pytest -q -W error tests/test_paper_replay.py`
```
>       assert r5["scenario"] == "bear" and r5["stage"] is None
E       AssertionError: assert ('bull' == 'bear'
FAILED tests/test_paper_replay.py::test_empty_position_on_non_bull_day_has_no_orders
```
原因：主广度表只把 D3、D4 的 `up_count` 设为 50，漏了 D5；已补 `up_counts[FIRST_RUN_IDX + 4] = UP_LOW`（与测试文档串"清仓后仍熊市"一致）。

### RED-3（故障注入：纸面买入手数比引擎少 1 手 → 对账必须失败）
命令（内存注入 `bubble.paper._buy_cost` 返回值 `shares - 100` 后 `pytest.main(["-q","-W","error","tests/test_paper_replay.py","-k","reconcile","--tb=line"])`）：
```
F                                                                        [100%]
E   AssertionError: assert [('2024-02-07..., 12.3, 8100)] == [('2024-02-07..., 12.3, 8200)]
      At index 0 diff: ('2024-02-07', 'buy', 12.1, 8100) != ('2024-02-07', 'buy', 12.1, 8200)
tests\test_paper_replay.py:834: AssertionError
FAILED tests/test_paper_replay.py::test_reconcile_with_engine_on_simple_case
1 failed, 2 deselected in 1.08s
```

### RED-4（故障注入：场景 `bear` 一律改判为 `bull` → 回放/切熊测试必须失败）
命令（内存包装 `bubble.paper.evaluate_scenario_frame` 把 `state` 的 `bear` 替换为 `bull` 后 `pytest.main(["-q","-W","error","tests/test_paper_replay.py","--tb=line"])`）：
```
FF.                                                                      [100%]
E   AssertionError: assert ['bull', 'bul...bull', 'bull'] == ['bull', 'bul...bull', 'bull']
      At index 2 diff: 'bull' != 'bear'
tests\test_paper_replay.py:340: AssertionError
E   AssertionError: assert ('bull' == 'bear'
tests\test_paper_replay.py:573: AssertionError
FAILED tests/test_paper_replay.py::test_five_day_unattended_replay
FAILED tests/test_paper_replay.py::test_empty_position_on_non_bull_day_has_no_orders
2 failed, 1 passed in 1.45s
```
（注入后进程退出、函数已恢复；随后 GREEN 重跑确认生产代码原样、全绿。）

### GREEN（最终）
```
$ python -m pytest -q -W error tests/test_paper_replay.py
...                                                                      [100%]
3 passed in 2.30s

$ python -m pytest -q -W error tests
........................................................................ [  8%]
........................................................................ [ 16%]
........................................................................ [ 24%]
........................................................................ [ 32%]
........................................................................ [ 40%]
........................................................................ [ 48%]
........................................................................ [ 56%]
........................................................................ [ 64%]
........................................................................ [ 72%]
........................................................................ [ 80%]
........................................................................ [ 88%]
........................................................................ [ 96%]
............................                                             [100%]
892 passed in 18.39s
```
（892 = 原 889 + 新增 3；既有测试与生产模块零改动。）

## 自审 / 关注点（self-review / concerns）

1. **合成时间轴取 140 个工作日而非 brief 字面的"40+ 交易日"**：`run_book` 的预热起点是 `ext_start = 目标日 - max(120, ...) 自然日`，`validate_coverage` 只容忍首日落后 7 天；40 个工作日仅约 56 自然日，必然硬失败（`数据未覆盖预热与请求区间`）。这里沿用 `tests/test_paper_cli.py` 的 140 工作日（2023-08-01 起、目标日 2024-02-12、`ext_start = 2023-10-15`、窗口内 86 行），最后 5 天待跑，其前 135 天全部作预热（远超 brief 要求的 35 天）。测试模块 docstring 已写明原因。
2. **对账 spec 的 `take_profit.condition` 取 `"high >= ma(close, 2)"`**（按任务分发说明；brief md 只写了"无 TP/SL 价"）。它使持仓次日在 `high >= ma2` 成立时即以 `take_profit` 条件离场（纸面 `pending_order.reason == "take_profit"`），与 `evaluate_signals` 把 `exit ∨ stop_loss ∨ take_profit_condition` 任一为真判为 `signal=0` 完全同口径；由于 `take_profit_price / stop_loss_price` 均未设置，不存在盘中止盈/止损与 `latch`，故不影响"无盘中止盈止损"的覆盖声明。若希望离场只由 `exit` 触发，可把该条件改为恒假表达式（如 `high >= 999999`）并相应调整 D2/D5 数据与期望（当前实现不改也一致）。
3. **`previous_scenario` 语义**：`step_paper_day` 的 `previous_scenario` 记录的是"前一日场景"（`old_scenario`），并不等于"上一个不同场景"。测试按实际口径断言末日 `previous_scenario == "bull"`、`streak == 2`（D4、D5 连续 bull）。这不是 bug，仅记录以免后续误读。
4. **浮点比较容差**：纸面 `cash = cash - (shares*price + cost)` / `cash = cash + (shares*price - cost)` 与引擎分两步 `cash -= shares*price; cash -= cost` 的运算次序不同，可能存在 ~1e-10 量级的浮点差；逐日 `equity/cash/market_value` 与最终权益统一用 `pytest.approx(rel=1e-12, abs=1e-6)`；成交的 `date/side/price/shares` 用精确元组相等（`price` 经 CSV `repr` 往返仍是同一 double）。
5. **`equity.csv` 的 stage 列读回**：bear 日 `stage` 写为空字符串，`pandas.read_csv` 读回为 `NaN`（float64 列）；pandas 3.1 下 `fillna("")` 会发 `Pandas4Warning` 并在 `-W error` 下升级为异常，故用 `_stage_text`（`:206`）逐值转换，不改生产 CSV 格式。
6. **无生产 bug 疑似**：三处行为（切熊不卖、owner_spec 独立求值、空仓熊市禁开仓、纸面最大整手与引擎同手数、末日权益一致）均与 brief/任务分发说明一致；未改任何生产模块、受保护模块或既有测试；未做 git 操作。
