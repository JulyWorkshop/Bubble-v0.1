# Task B 报告：旧 Stage 2 `paper` 同日收盘成交迁移

- 状态：**完成（Task B 范围全绿）**；旧 paper/promotion/replay/CLI/risk 测试全部迁移通过，Stage 1 回归全绿，Stage 3 测试保持通过。
- 独立评审修复（2026-12-21，第二轮）：已修复 **Important 1** `promote_book` 绕过 pending invariant；**Minor 2** 事件流不变断言、**Minor 3** 列数/文档口径已同步；证据见 §7。
- 依据：`docs/superpowers/plans/phase4-briefs/task-B-brief.md`、设计 §12.3.2 / §4.2 / §16、Task A 报告。
- 工作区：`C:\Users\July Workshop\Desktop\Target\Bubble V0.1`（非 git，未 init/commit；未派子代理）。
- 解释器（所有测试命令统一）：`& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error ...`

## 1. 改动文件

### 产品代码

| 文件 | 改动 |
|---|---|
| `bubble/paper.py` | **唯一修改的产品文件**。`step_paper_day` 按 `场景/条件 → 盘中止盈(仅 take_profit_price) → 风控评估 → 当日委托决策 → T 日收盘撮合全部买卖 → 盯市 → 事件` 重写；删除开盘 pending 撮合与次日 pending 生成；`stop_loss_price` 只保留求值/校验、不再成交；`state.pending_order` 保留 9 键且恒 `None`；非空旧 pending 在 `_validate_state` / `load_state` / **`promote_book`** 显式 `ValueError`；`promote_book` 在状态/冻结/迁移检查后、读取指标/复制/冻结前调用 `load_state(book_dir)` + `_check_book_consistency(book_dir, book)`；`_build_specs_for_book` 不再加载 pending 的 spec_path；CLI 摘要文案改为“不生成次日委托/成交均在 T 日收盘”，子命令/参数不变；模块与函数 docstring/版本记录更新。 |
| `bubble/promotion.py` | **未修改**（无成交时序依赖；FIFO/指标/晋级阈值保持原实现，不需要改）。 |

### 测试

| 文件 | 改动概要 |
|---|---|
| `tests/test_paper_core.py` | 重写/新增 26 个纯内核用例（原 23 个）：首日收盘买与现金/整手/成本、同日订单/事件/CSV 字段、涨停买入 expired 且不顺延、T+1（同日买入不可卖 + 输入 state `buy_date=today` 卖出 expired）、熊市不强制卖/stop_loss 收盘卖、盘中止盈 `max(open,tp)`（含高开 `max(open,tp)=open`、跌停/停牌拦截、T+1 跳过）、`stop_loss_price` 不成交、latch/再入、停牌/跌停/板块阈值按收盘价、旧 pending 显式拒绝（合法旧买/卖/部分卖/clear 形状全部拒绝）、事件顺序、入参不变/未来行忽略、价格/状态校验。 |
| `tests/test_paper_cli.py` | 夹具 `entry_timing="收盘"`、合成收盘涨幅 `+0.15/日`（原 `+0.02`，见 §3 决策）；断言首日收盘买入、`pending_order is None`、`order_date=exec_date=成交日`、同日晚间事件顺序、补跑/晋级/复权锚点值；新增 `test_load_state_and_run_reject_old_pending_order`（load_state/status/run 显式拒绝旧 pending，不取数、不推进、不清空 state、**不追加 error 事件/events.jsonl 字节不变**）与 `test_promote_rejects_old_pending_state_without_copy_or_freeze`（unvalidated→validated 与 validated→pending_live 均拒绝旧 pending；直接调用与 CLI 均不复制、不冻结、不写事件；恢复合法 state 后正常晋级路径仍通过）。 |
| `tests/test_paper_replay.py` | 时序夹具改收盘成交；5 日回放改为 D1 首日收盘买、D2–D5 持有；切熊/exit 场景改为 D4 当日收盘卖；对账用例重排尾部 5 日价格（D1..D5 signal `[1,0,0,1,0]`），paper 与 engine 均为同日收盘成交，逐笔核对 4 笔成交（D1 买 7900、D2 卖 7900、D4 买 7900、D5 卖 7900）及逐日/最终权益，并核对 `orders.csv` 同日/无 pending。 |
| `tests/test_promotion.py` | **未修改**（148 个用例原样保留、148 passed）。该文件只测纯指标/配置/FIFO/晋级判定，没有 paper 成交时点或 `pending_order` 断言；paper→promotion 集成由 `test_paper_cli.py` 的 2 日首日收盘买入晋级用例与 `test_risk_paper.py` 的 FIFO `closed_trades==2` 用例覆盖。 |
| `tests/test_risk_paper.py` | 45 个用例全部按新语义改写/验证（数量不变）：首日收盘买、reduce 触发日 T 收盘部分卖、clear 当日 T 收盘全卖、`risk_reduce`/`risk_clear`/owner 优先级/`also_owner_exit`/latch 原规则、停牌/跌停导致风控卖单当日 expired 后次日重评重试（同日新单，不顺延）、恢复 normal 后不再强制卖、T+1 卖单 expired、盘中止盈后风控更新、旧 pending（含 shares）全部显式拒绝、run 集成改为新时间轴（day132 停牌风控卖 4000 expired → day133 重评成交 → day138 clear 全卖 → day139 空仓 clear 禁买 `risk_block_buy`）、事件/落盘/FIFO 晋级/CLI 文案。 |
| `tests/test_household.py` | **仅 fixture**：`_paper_config` 内 `"entry_timing": "次日开盘"` → `"收盘"`（1 行）。未改 household 产品、未改任何 household 行为断言。 |

未修改：`bubble/stage.py`、`engine.py`、`signal.py`、`pipeline.py`、`formula.py`、`promotion.py`、Stage 3 `permanent.py`/`household.py`/`risk_study.py`/`risk.py`、Stage 4 `bubble/stage4/*`、`docs/`（本报告除外）、`data/`、`stock data/`、其他测试。

## 2. 新行为与顺序（精确）

### 每个 run 日 T 的执行次序

1. **入参校验**：非空 `state.pending_order` → `ValueError`（提示旧次日开盘委托已取消、V0.1 未创建真实旧账本、请按新规则新建账本）；随后场景判定（只用 `<=T` 的 index/breadth）与 stage/owner 条件求值（`<=T` 数据）。
2. **盘中止盈**（仅 `take_profit_price`）：仅当 `shares > 0` 且 `buy_date < T`（T+1 可卖）且 `high >= tp`：`fill = max(open, tp)`，经 `_can_trade(fill, is_buy=False, prev_close, volume, board)`（跌停/停牌拦截）通过后全部卖出、扣成本、置 `latch=True`，记 `trades`、`intrabar_exit`、`trade` 事件；成交原因 `take_profit_price`，`kind="take_profit"`。被拦截则不成交、不置 latch、不产生委托、不顺延。**不设盘中止损价**：`stop_loss_price` 仍求值/校验（非正/NaN 报错，兼容旧 spec），但不参与任何成交；`stop_loss`/`exit` 条件在收盘卖出。
3. **风控评估**（原逻辑保留；`book.risk is None` 时全部不生效）：`compute_risk_frame` + `advance_risk_state`；`insufficient` 禁买不强制卖；`reduce` 进入时固定 `risk_reduce_target(shares, fraction)`；`clear` 目标 0；`risk_trigger`/`risk_recover` 事件原字段原时机（止盈之后、委托决策之前）。
4. **当日委托决策（至多一笔）**：
   - `shares > 0`：owner 原因优先级 `exit` > `stop_loss` > `take_profit`（`take_profit_condition` 为布尔条件）；若风控 `clear` → `reason="risk_clear"`（附 `also_owner_exit`/`owner_exit_reason`）；若风控 `reduce` 且 owner 全退 → 原因取 owner 原因（附 `risk_reduce=True`/`owner_exit_reason`）；否则 `reduce` 且 `shares > 固定目标` → `risk_reduce` 差额部分卖（带 `shares`）。`shares > 目标` 时置 `latch=True`（生成风控卖单即置位，即使当日被拦截 expired；`shares <= 目标` 的 owner 退出不置位）。
   - `shares == 0`：`stage` 非空、`entry` 全真且未 `latch` 才考虑买入；风险态 `insufficient`/`reduce`/`clear` → 不生成买单，写一条 `risk_block_buy`；否则生成 `entry` 买单。
   - `latch` 解除（原规则）：`latch` 且（stage 为 None 或 stage `entry` 不全真）→ `False`。
5. **T 日收盘成交（全部委托）**：生成 `order_generated` 后**当日**撮合，写 `orders.csv`（`order_date=exec_date=T`，`filled` 或 `expired`）：
   - **买入**：`_can_trade(close, is_buy=True)`；涨停/停牌 → `expired / limit_up_or_suspended`；`_buy_cost(cash, close)` 不足 100 股 → `expired / cash_insufficient`；否则按含成本现金不为负的最大整手成交，登记 `buy_date=T / owner_spec`、扣现金、`order_filled`+`trade`。
   - **卖出**：先判 T+1（`shares<=0` 或 `buy_date >= T` → `expired / t_plus_one`），再判 `_can_trade(close, is_buy=False)`（停牌/跌停 → `expired / limit_up_or_suspended`）；全卖或按 `risk_reduce` 差额部分卖；部分卖保留 `buy_date/owner_spec`；扣成本、加现金、`order_filled`+`trade`。
   - 被拦截的委托**当日作废、不顺延**；下一交易日在当时数据上重新求值/生成新单。
6. **收盘盯市**：`market_value = shares * close`，`equity = cash + market_value`；`equity.csv` 列不变。
7. **场景记账/事件**：`scenario` 事件原字段；`streak` 原规则；`run`/`bonus` 原字段（风控启用时 `run` 追加原风控摘要）。

### 事件与 CSV 映射

- `orders.csv` 列未变（实际 6 列：`order_date,exec_date,side,shares,status,reason`）；`filled` 行 `reason` 为原委托原因（`entry`/`exit`/`stop_loss`/`take_profit`/`risk_reduce`/`risk_clear`），`expired` 行 `reason` 保留旧约定为拦截代码（`limit_up_or_suspended`/`t_plus_one`/`cash_insufficient`），原委托原因在 `order_expired.order_reason` 中。
- `order_generated`：旧字段 `date,type,order_date,side,reason,spec_path`（风控启用时按旧规则追加 `risk_level`/`risk_reduce`/`also_owner_exit`/`owner_exit_reason`/`shares`）；`order_date=T`。
- `order_filled`：旧字段 `date,type,order_date,side,price,shares,cost,reason`；`order_date=T`；随后一条 `trade`（旧字段 `date,type,side,price,shares,cost,reason`）。
- `order_expired`：旧字段 `date,type,order_date,side,reason,order_reason`；`order_date=T`；`shares=0` 行只写 `orders.csv`。
- `intrabar_exit`：旧字段；`kind="take_profit"`、`trigger_price=tp`、`price=max(open,tp)`；后跟一条 `trade`。
- 事件顺序（测试固定）：`scenario` → `intrabar_exit`/`trade` → `risk_trigger`/`risk_recover` → `order_generated` → `order_filled`/`order_expired` → `trade` → `risk_block_buy` → `run` → `bonus`。即同日 `order_generated` 先于成交/过期事件。
- `state.json`：仍 9 键（启用风控时 12 键）；`pending_order` 恒 `null`；`book.json`/`equity.csv`/`trades.csv` 表头与字段不变；`run_book`/`_noop_result` 结果仍带 `pending_order` 键但恒 `None`。

### 旧 pending 的拒绝范围

- `step_paper_day` / `_validate_state`：任何非空 `pending_order`（旧的合法买/卖/部分卖/clear 形状、畸形值）→ `ValueError`，消息含 `pending_order`、`None`、`次日开盘`、`新建账本`。
- `load_state`：`state.json` 的 `pending_order` 非 `null`（对象或非对象）→ `ValueError`（加载即拒绝，不构造 state）；`status_book`/`promote_book` 经 `load_state` 同样拒绝。
- `promote_book`：在 book 状态/冻结/迁移检查与目标目录已存在检查之后、读取 `equity.csv`/`trades.csv`/指标、复制快照、冻结原账本之前，先 `load_state(book_dir)` 与 `_check_book_consistency(book_dir, book)`。`unvalidated -> validated` 与 `validated -> pending_live` 两条路径均覆盖；旧 pending 触发 `ValueError`（含 `pending_order`/`次日开盘`/`新建账本`），无目标目录、无 `promoted` 事件、无 `promoted_at` 冻结、`state.json`/`book.json`/`events.jsonl` 原样、无残留 `.lock`。
- `run_book`：`load_state` 在取数/锁内推进前拒绝，不 fetch、不写 CSV/book/state、不动 lock 清理；因 `load_state` 在既有 inner try 之前，**不追加 `error` 事件**（与既有其他非法 state.json 行为一致）；`state.json` 原样保留，不静默清空旧 pending。
- `_build_specs_for_book` 只加载 stage_map + owner_spec，不再加载旧 pending 的 `spec_path`。

## 3. 决策 / 偏差 / 说明

1. **每日至多一笔；不做同日回买**：决策只在“盘中止盈后的当前持仓”上做一次——持仓则只考虑 owner/风控卖单，空仓才考虑 `entry`；owner 止损/exit 当日收盘卖出后不会立刻用回款在同日收盘再买，次一交易日重新按 `entry` 求值。理由：(a) 旧 paper 为单一持仓、原生成逻辑每日至多一笔；(b) 阶段 4 新引擎 §6.3 也明确规定“T 日开始时未持仓且 T 日没有卖出”的股票才可买（避免同日回买）；(c) 避免把旧“次日开盘卖 → 收盘生成买单 → 再下一日买”额外压缩成同日往返。`latch` 对盘中止盈后防回买仍保留。若 controller 要求“owner 卖出后同日可再买”，需另行裁定并改 `step_paper_day` 与测试。
2. **风控 `latch` 置位时点**：沿用旧口径“风险态下确实生成卖单且 `shares > target`”即置 `latch=True`，即使该卖单当日被停牌/跌停拦截 `expired`；`shares <= target` 的 owner 全退不置位。日终仍按原规则（stage 为空或 entry 不全真）解除。此点在 `test_failed_risk_sell_expires_and_retries_next_day`、`test_owner_exit_at_reduce_target_does_not_set_latch`、latch 系列用例中固定。
3. **风控目标股数在盘中止盈后、当日成交前计算**：`reduce` 固定目标/`clear=0` 原逻辑不改；同日部分/全部卖出后 `state.risk_target_shares` 保留本次决策值（如 target=500 但当日已卖至 0），次日空仓时按原逻辑重算为 0。该状态在测试中显式断言（`test_owner_exit_at_reduce_target_does_not_set_latch`、`test_reduce_target_zero_uses_risk_reduce_and_full_sell_semantics`）。
4. **`stop_loss_price` 保留求值与校验**：与 Task A 的 engine 口径一致，`_eval_today` 仍对其求值（NaN/非正/非数值报错），`_SpecEval.sl_price` 仅作兼容保留、不再读取成交。若旧 spec 的 `stop_loss_price` 表达式本身非法，仍会硬失败（不是静默忽略）。如要求“完全不求值”，需另行裁定（会改变旧 `test_price_expression_nan_or_non_numeric_raises` 的语义）。
5. **订单/事件字段**：`order_filled`/`order_expired` 不新增 `exec_date` 字段（旧事件本无该字段，使用 `order_date=T` 与 `date=T` 表达同日）；`orders.csv` 的 `exec_date` 列仍为 T。`order_expired` 的 `reason` 保持拦截代码、`order_reason` 保留原委托原因，避免改坏既有消费者。
6. **`orders.csv` 列数说明**：**设计 §12.3.2 与 brief 现已由 controller 更正为既有 6 列** `order_date,exec_date,side,shares,status,reason`（原任务报告/计划误写“8 列”）；当前 `ORDER_COLUMNS` 实际 6 列，旧测试 `test_paper_cli` 也逐字断言该 6 列表头。本次按“表头不变”保留 6 列，未加列，无需再改表头；Task 7 文档按 6 列描述即可。
7. **CLI 文案**：`run` 输出“下一委托：无（不生成次日委托，成交均在 T 日收盘）”；`status` 输出“次日委托 无（成交均在 T 日收盘）”。子命令集合、参数（含 `--risk-config` 仅 init、`--spec` 加载 `收盘` signal）未变；`test_risk_paper` 的 CLI 冒烟断言同步更新。
8. **CLI 测试合成日线涨幅由 `+0.02/日` 调整为 `+0.15/日`**：旧测试依赖“D1 无成交、D2 开盘买入后当日浮盈”让 2 日即满足宽松晋级；迁移后 D1 首日收盘买入即承担约 0.4% 买入成本，原来 2 日仅 +0.04% 的涨幅无法在覆盖成本后超过基准年化（`excess_annual > 0`）并使权益 > 初始资金，导致 `test_status_and_promote_*`、`test_promote_copies_*`、`test_hard_failure_*`、`test_cli_init_run_status_promote_smoke` 的“2 日达标”前提失效。仅调整测试夹具涨幅并同步锚点/收益断言，未放宽任何产品晋级阈值或断言；scoped 全绿。
9. **`test_promotion.py` 未改**：该文件全部为纯函数（配置解析/指标手算/FIFO/阈值），不依赖 paper 成交时点或 pending；若强行改会造成无意义 diff。promotion 与新 paper 的组合行为已在 CLI/risk 集成用例验证（见 §5）。
10. **`_noop_result` / `run_book` 结果 `pending_order` 恒 `None`**：保留结果键（兼容旧调用方/摘要 schema），但不读取 `state.pending_order`；`_state_payload` 仍序列化 `state.pending_order`（新 state 恒 None）。

## 4. TDD / 测试证据

### 4.1 改动前基线（Task A 完成后，本次开始时实测；旧测试未改）

| 文件 | 结果 |
|---|---|
| `tests/test_paper_core.py` | 1 collection error（模块级 `_spec` 的 `entry_timing="次日开盘"` 被新 `TIMINGS` 拒绝） |
| `tests/test_paper_cli.py` | 31 failed, 4 passed |
| `tests/test_paper_replay.py` | 3 failed |
| `tests/test_promotion.py` | 148 passed |
| `tests/test_risk_paper.py` | 42 failed, 3 passed |
| `tests/test_household.py` | 3 failed, 33 passed |
| 合计 | **79 failed, 188 passed, 1 collection error** |

### 4.2 RED（核心新语义测试先写、先跑）

- 先改写 `tests/test_paper_core.py`（新增/改写首日收盘买、无 pending、旧 pending 拒绝、stop_loss_price 不成交、TP 盘中、T+1、latch 等），**实现前**运行：
  `tests/test_paper_core.py` → **19 failed, 6 passed in 2.19s**（失败均为旧实现“生成 pending / 非当日成交 / 接受旧 pending / 不按收盘价检查”等；无语法/collection 错误）。
- 之后实现 `bubble/paper.py` 新 `step_paper_day`、校验与 IO/CLI 调整；核心测试转绿。CLI/replay/risk 的大批旧断言在实现后按新语义改写并逐项核对（如实记录：这些文件是在核心实现落地后迁移的，其旧版本在基线已因新 timing/pending 失败；没有把旧“次日开盘”断言保留为通过）。

### 4.3 最终定向 / 回归（本次最后一次产品修改后实测）

| 命令范围 | 结果 |
|---|---|
| **Task B 定向 6 文件**：`test_paper_core.py test_paper_cli.py test_paper_replay.py test_promotion.py test_risk_paper.py test_household.py` | **295 passed in 18.71s** |
| Stage 1 五文件：`test_engine.py test_stage.py test_signal.py test_pipeline.py test_formula.py` | **455 passed in 4.77s** |
| 全量旧测试（全部 `tests/test_*.py`，排除并行 Stage 4 `test_stage4*`） | **1817 passed in 44.22s**（见 §4.4 复跑） |

分文件计数（定向 6 文件）：
`test_paper_core.py` 26 passed；`test_paper_cli.py` 37 passed；`test_paper_replay.py` 3 passed；`test_promotion.py` 148 passed；`test_risk_paper.py` 45 passed；`test_household.py` 36 passed。

### 4.4 最终全量旧测试复跑

第二轮修复（`promote_book` 增加 `load_state` + 账本一致性校验；`load_state` 对任意非 null `pending_order` 统一给出“旧版次日开盘委托已取消/新建账本”消息）后，复跑全量旧测试（全部 `tests/test_*.py`，排除并行 Stage 4 `tests/test_stage4*`，含 Stage 3 permanent/household/risk_study/risk）：

```powershell
$files = Get-ChildItem tests -Filter 'test_*.py' | Where-Object { $_.Name -notmatch '^test_stage4' } | ForEach-Object { "tests/$($_.Name)" }
& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error @files
```

结果：**`1817 passed in 44.22s`**（exit 0；与定向 295 / Stage1 455 为最终代码上的新鲜结果）。

### 4.5 新测试覆盖清单（brief 要求对照）

| 要求 | 主要测试 |
|---|---|
| 首日收盘买 | `test_paper_core::test_first_day_close_buy_and_cash_never_negative`；`test_paper_cli::test_run_one_day_and_idempotent`；`test_paper_replay::test_five_day_unattended_replay` |
| 无 pending / 不再生成 | core 多个用例 `state.pending_order is None`；replay/CLI/risk 全部断言；`test_paper_cli::test_load_state_and_run_reject_old_pending_order` |
| 旧 pending 显式拒绝（step/load/status/run/**promote**） | `test_paper_core::test_non_null_pending_order_is_rejected`、`test_missing_spec_key_raises_naming_path`；`test_risk_paper::test_non_null_pending_order_is_rejected_in_risk_path`；`test_paper_cli::test_load_state_and_run_reject_old_pending_order`、`test_promote_rejects_old_pending_state_without_copy_or_freeze` |
| 同日止损/退场（收盘） | `test_paper_core::test_t_plus_one_and_same_day_close_sell`、`test_scenario_bear_does_not_force_sell_but_blocks_new_buy`、`test_stop_loss_price_does_not_execute_and_close_stop_loss_sells`；`test_paper_replay` owner 用例；`test_risk_paper` owner exit 用例 |
| 盘中止盈 | `test_take_profit_intraday_ignores_stop_loss_price_and_latch`、`test_take_profit_blocked_by_limit_down_or_suspension_and_open_gap_fill`、`test_take_profit_skips_position_bought_today`；`test_risk_paper::test_insufficient_allows_owner_exit_and_intrabar_take_profit`、`test_intrabar_take_profit_then_risk_updates_without_forced_sell` |
| T+1 | `test_same_day_buy_cannot_be_sold_until_next_day`、`test_sell_t_plus_one_and_cash_insufficient_and_bad_state`、`test_take_profit_skips_position_bought_today`；`test_risk_paper::test_sell_t_plus_one_expires_then_next_day_close_sell` |
| 风控同日卖 / partial reduce / clear | `test_risk_paper` 的 `test_reduce_trigger_...`、`test_partial_sell_fills_same_day_close_...`、`test_reduce_target_mapping_by_held_shares`、`test_reduce_target_zero_...`、`test_reduce_upgrades_to_clear_...`、`test_owner_exit_priority_under_*`、`test_failed_risk_sell_expires_and_retries_next_day`、`test_run_book_risk_end_to_end_...` |
| 订单/事件/CSV | core 首日/涨停/T+1/TP/risk 事件精确断言；CLI 文件落盘与表头断言；replay CSV 行；risk 落盘/事件遍历 |
| replay / engine 对账 | `test_paper_replay::test_reconcile_with_engine_on_simple_case`（4 笔同日收盘成交、权益逐日一致） |
| promotion | `test_promotion` 148；`test_paper_cli::test_status_and_promote_*`、`test_promote_copies_*`、`test_hard_failure_*`、`test_promote_rejects_old_pending_state_without_copy_or_freeze`（含恢复合法 state 后正常晋级）；`test_risk_paper` FIFO `closed_trades == 2` |
| 阻断不顺延 / 不穿透 | `test_limit_up_blocks_buy_and_expires`、`test_suspended_and_limit_down_block_sell`、`test_take_profit_blocked...`、`test_risk_paper` 停牌 expired + 次日重评重试；owner 原因优先级用例 |

## 5. 审计（旧语义残留）

- `bubble/paper.py`：`次日开盘` 仅出现在“已取消/旧版拒绝/历史版本记录”说明与错误消息；无 `pending_order` 执行/生成分支；`_TRADE_REASON_STOP` 与 `_validate_pending_order` 已删除；`stop_loss_price` 仅 `_price_today` 校验 + `_SpecEval.sl_price` 兼容字段，`step_paper_day` 不读取它；CLI 不再打印“次日开盘撮合”；`promote_book` 在评估/复制/冻结前调用 `load_state` + `_check_book_consistency`，旧 pending ledger 无法晋级。
- `tests/`（Task B 文件）：旧 timing/“次日开盘”仅作为“旧 pending 必须被拒绝”的夹具/断言或说明文字；无任何旧“次日开盘成交/首日只生成委托”断言依赖旧行为通过。`test_household.py` 仅 `_paper_config` 的 timing 字面量变为 `收盘`，household 断言未改。
- 未写真实 `data/paper` 或 `data/portfolio`，全部测试用 `tmp_path` / 内存合成帧、不联网。

## 6. 遗留 / 风险 / 关注点

1. **`orders.csv` 列数**：设计 §12.3.2 与 brief 已由 controller 更正为既有 **6 列** `order_date,exec_date,side,shares,status,reason`（原“8 列”为误写）；本次未改表头（见 §3.6），Task 7 文档按 6 列描述即可，无需改代码。
2. **旧 `data/paper` 不存在**（阶段 3 结论）：无需迁移真实账本；若外部存在带 pending 的旧 `state.json`，现在会被明确拒绝并提示新建账本，不会自动清理/迁移。
3. **旧 `stop_loss_price` 仍求值校验**：非法表达式仍会硬失败；仅“成交作用”取消。若要求彻底不求值/不校验，请裁定（会改旧 spec 校验行为与相关测试）。
4. **同事件顺序/同日不回买**为本次实现裁定（§3.1/§2），已用测试固定；如 controller 期望“owner 卖出后同日再用回款买入”，需重新裁定并调整实现/测试。
5. **CLI 夹具涨幅调整（`+0.02`→`+0.15`）** 仅测试数据调整（§3.8），用于让 2 日晋级场景在首日收盘买入+成本后仍能产生正的总收益与超额；未改产品门槛/逻辑。
6. **Stage 4 新测试**：未纳入本次“全量旧测试”命令（`tests/test_stage4*` 由并行任务维护/修改），不声称其状态；Task B 定向与 Stage 1 回归全绿。`promotion.py` 未改；若后续要求 `test_promotion.py` 必须新增 paper 集成断言，可另行追加，但当前无行为缺口。
7. **旧 pending 的失败路径**：`run_book` 在取数前由 `load_state` 拒绝且**不写 `error` 事件**（与既有非法 state.json 一致；`events.jsonl` 字节不变已有断言）；`status_book`/`promote_book` 经 `load_state` 同样拒绝；`promote_book` 不复制、不冻结、不追加 `promoted` 事件。如希望旧账本加载失败也记 `error` 事件，需要调整 `run_book` 外层错误处理（超出本次最小迁移）。
8. **无范围外阻塞**：未修改 Stage 3 产品/测试，未修改 Stage 4 新文件；`test_household.py` 仅 fixture 一行；`test_promotion.py`/`bubble/promotion.py` 未改。
9. **`promote_book` 新增一致性校验**：除 `load_state` 外同时调用 `_check_book_consistency(book_dir, book)`（评审建议“validate consistency as appropriate”）；`book.last_run_date/trading_days` 与 `equity.csv` 不一致的账本现在也会在晋级前被拒绝（此前不检查）。全部既有晋级测试正常通过；Task 7 可知悉此为更严格但合理的校验。

## 7. 独立评审修复记录（第二轮，2026-12-21）

| 编号 | 评审发现 | 修复 | 验证 |
|---|---|---|---|
| **Important 1** | `promote_book` 未调用 `load_state`，旧 state 带非空 `pending_order` 仍可晋级到 `validated`/`pending_live`，与 `run`/`status` 拒绝不一致 | 在 `promote_book` 的 `book` 状态/冻结/迁移检查与 `dst.exists()` 之后、读取 `equity.csv`/`trades.csv`/指标/复制/冻结之前，调用 `load_state(book_dir)` + `_check_book_consistency(book_dir, book)`；更新 docstring；失败路径不复制、不冻结、不写事件、无残留锁 | 新增 `test_paper_cli::test_promote_rejects_old_pending_state_without_copy_or_freeze`。**修复前 RED**：`DID NOT RAISE ValueError`；**修复后**：unvalidated→validated 直接调用与 CLI 均拒绝，validated→pending_live 同样拒绝；恢复合法 state 后两条正常晋级路径通过。定向 295 / Stage1 455 / 全量旧测试 1817 全绿 |
| **Minor 2** | 旧 pending `run` 测试应断言不追加 `error` 事件/事件流字节不变 | 在 `test_load_state_and_run_reject_old_pending_order` 中增加 `events_before` 字节快照、运行后 `events.jsonl` 字节不变、无 `error` 事件断言 | 该用例通过；行为与报告 §2/§6.7 一致 |
| **Minor 3** | 报告仍写 brief/设计“8 列”，需对齐 6 列口径；报告 claim 与 `promote_book` 行为对齐 | 设计/brief 已由 controller 更正为 6 列；本报告 §1、§2、§3.6、§4.5、§5、§6.1 全部按 6 列更新；报告新增 `promote_book` 拒绝范围、测试与 §7 修复记录 | 报告与实现/测试一致；无产品表头变更 |
