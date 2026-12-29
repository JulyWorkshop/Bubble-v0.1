# Task A 报告：旧 Stage 1 收盘成交迁移

- 状态：**完成（Stage 1 范围全绿）**；旧 Stage 2 `paper` / promotion / replay / risk_paper 与依赖 paper 的 household 旧测试按预期留待 Task B。
- 依据：`docs/superpowers/plans/phase4-briefs/task-A-brief.md`、设计 §4.2 / §12.1 / §12.3.1，以及用户 2026-12-21 21:25 决定。
- 工作区：`C:\Users\July Workshop\Desktop\Target\Bubble V0.1`（非 git，未 init/commit）。

## 1. 改动文件

### 产品代码

| 文件 | 改动 |
|---|---|
| `bubble/stage.py` | `Timing` 仅 `CLOSE = "收盘"`；`TIMINGS == ("收盘",)`；`_validated_timing` 仅接受 `收盘`；`StageConfig.from_dict/from_json/load_stage_config` 的 `signal_depends_on_close` 仍校验必须为 bool，但删除「True + 旧 timing 拒绝」分支（`True + 收盘` 合法）；docstring 更新为收盘成交口径。 |
| `bubble/formula.py` | `entry_timing` 仅 `收盘`；`check_future_function` 仍复校口径、校验 timing 仅 `收盘`、校验 `signal_depends_on_close` 为显式 bool，但**不再拒绝** `True + 收盘`，不再提示回退；`to_stage_fields` 默认 `exit_timing="收盘"`，不再有未来函数冲突分支；docstring 更新。 |
| `bubble/signal.py` | 代码无需改动：`SignalSpec` 的 `entry_timing` 校验本就取自 `stage.TIMINGS`，随 `TIMINGS` 收敛为仅 `收盘`；`evaluate_signals` 状态机/表达式/NaN 逻辑不变。仅补充模块 docstring 与版本记录说明。 |
| `bubble/engine.py` | 删除全部次开盘/pending 分支；`signal==1` 当日收盘价买、`signal==0` 当日收盘价卖；`take_profit_price` 仍为日内 `high>=tp → max(open,tp)`；`stop_loss_price` 仅保留非正价格校验、不再参与撮合；latch / T+1 / 涨跌停 / 停牌 / 整手 / cost_hook 保留；新增 timing 仅 `收盘` 校验；`signal_depends_on_close` 改为**任何情况下都必须显式 bool**。 |
| `bubble/pipeline.py` | `_resolve_stage` 的 `to_stage_fields(..., exit_timing="收盘")` 与无公式分支 `exit_timing="收盘"`；`EXIT_RULES_NOTE` / `_EXIT_TP_ONLY_NOTE` / `_EXIT_SL_ONLY_NOTE` 改写为收盘信号止损 + 弃用 `stop_loss_price` 的口径；文档同步。 |
| `bubble/report.py` | `_TIMING_DESC` 仅 `{"收盘": "T 日收盘价成交"}`；删除「尾盘 + 依赖收盘价 → 回退次日开盘」的 `_effective_timing` 逻辑与报告文案；第 4 节改写为收盘成交规则、盘中止盈与 `stop_loss_price` 已弃用说明。 |
| `bubble/main.py` | `--signal-depends-on-close` 改为 `required=True`（engine 现在任何情况下都要求显式 bool；否则 CLI 会先由 argparse 报缺参而非运行时失败）；透传逻辑简化；帮助文案更新。 |
| `stages/尾盘绝技.json` | `entry_timing: "收盘"`；仅改「与回测引擎的关系」两处 timing 描述（收盘后评估、盘后固定价格交易、买入与止损当日收盘价成交、止盈 `max(open, 挂单价)`）；策略条件原文（含“尾盘最后 5-10 分钟”“尾盘 14:50”等）**未改**；止损条件仍为 `close < ma(close,30)` 的文字表述；`signal_depends_on_close=true`。 |
| `stages/尾盘绝技.signal.json` | `entry_timing: "收盘"`；其余规则、`entry`、`exit=[]`、`stop_loss=["close < ma(close, 30)"]`、`take_profit`、`stop_loss_price=null` 未改。 |

### 测试

| 文件 | 改动概要 |
|---|---|
| `tests/test_stage.py` | timing 枚举仅 `收盘`；旧 `尾盘`/`次日开盘` 逐项拒绝；`True + 收盘` 合法；`False`、非 bool、`from_json`、不可变、缺失/类型校验保留并改写。 |
| `tests/test_formula.py` | 合法夹具改 `收盘`；旧 timing 被 `validate_formula`/`load_formula`/`check_future_function` 拒绝；`True + 收盘` 合法；`to_stage_fields` 默认/显式 `收盘` 且旧值报错；尾盘绝技实例断言 `收盘`；JSON 与旧 spec/md 的逐字比对跳过已被取代的历史 timing 段落（策略条件仍逐字比对）；新增 timing 段落断言。 |
| `tests/test_signal.py` | 合法夹具 `entry_timing` 改 `收盘`；旧 timing 值加入非法用例；公式 `entry_timing` 不一致分支改为用合法公式的 `dataclasses.replace` 伪造旧值（因为真实加载已拒绝旧值），验证 signal 层一致性校验仍生效。 |
| `tests/test_engine.py` | 整体按收盘成交重写：T 日信号 T 日收盘成交（买/卖）、`True + 收盘` 合法、`None`/非 bool 拒绝、旧 timing 拒绝、首行前收缺失报错、涨跌停/停牌收盘拦截、失败不顺延、T+1、止盈日内 `max(open,tp)`、`stop_loss_price` 不再触发、收盘 signal 止损按收盘价、止盈先于收盘信号、latch 与重入、整手/成本/回撤。 |
| `tests/test_pipeline.py` | 夹具 timing 改 `收盘`；报告断言改 `入场/出场时点：收盘`、不含旧 timing；退出规则文案断言改为收盘信号止损 + 弃用 `stop_loss_price`；仅止盈列/仅旧止损列场景分别验证。 |
| `tests/test_report.py` | `_stage`/`_meta`/CLI 夹具改 `收盘`；报告不再含 `尾盘`/`次日开盘`/回退/未来函数，新增收盘规则与弃用止损文案断言；CLI 测试显式传 `--signal-depends-on-close`；CLI 信号首行改为 0（见 §4 决策）。 |
| `tests/test_cost.py` | 唯一受旧 timing 影响的非清单旧测试：`StageConfig` 改 `收盘`、信号改 `[0, 1]` 以在 T=1 收盘成交、显式 `signal_depends_on_close=False`。 |

未修改：`bubble/paper.py`、任何 paper/promotion/replay/risk_paper/household/permanent/risk_study 产品与测试、Stage 4 新文件、`docs/`、`data/`、`stock data/`。

## 2. 新成交时点语义（精确）

1. **唯一合法 timing**：`收盘`。`stage.TIMINGS == ("收盘",)`，`Timing.CLOSE == "收盘"`；`formula`/`signal` 的 `entry_timing` 只接受 `收盘`；`engine` 对 `stage.entry_timing` 与 `stage.exit_timing` 都要求 `收盘`，旧值直接 `ValueError`。
2. **收盘后评估、当日收盘成交**（盘后固定价格交易，允许 `signal_depends_on_close=True`）：
   - `signal == 1`：若未处于 latch、现金 `> 0`、`can_trade(is_buy=True, price=close_qfq)` → 以 `close_qfq[T]` 满仓买整手。
   - `signal == 0`：先置 `latch=False`；若存在 T+1 可卖份额且 `can_trade(is_buy=False, price=close_qfq)` → 以 `close_qfq[T]` 卖出全部可卖份额。
3. **每日顺序**（同一行 T）：
   1. `_prepare`：列/信号/价格校验、按日期排序、派生 `_prev_close_qfq`、校验 `take_profit_price` 与（已弃用的）`stop_loss_price` 非正价格；校验 timing；校验 `signal_depends_on_close` 显式 bool。
   2. **盘中止盈**（仅当 `_available_shares(lots, T) > 0`，即买入日 `< T`）：若 `take_profit_price[T]` 与 `high_qfq[T]` 非 NaN 且 `high >= tp` → `fill = max(open_qfq[T], tp)`；通过 `_can_trade(is_buy=False, fill)`（跌停/停牌不卖）后卖出可卖份额、扣 `cost_hook`、置 `latch=True`。`stop_loss_price` 不参与。
   3. **当日收盘信号**：`signal==1` 且 `not latch` 且现金足够 → 收盘买；`signal==0` → 清 latch、按收盘卖（T+1/跌停/停牌约束）。被拦截的订单**当日作废、不产生 pending**；下一日只有重新出现相应 `signal` 才再次评估。
   4. 收盘盯市：`equity = cash + shares * close_qfq`。
4. **T+1**：`_available_shares` 仅统计买入日 `< T` 的 lot；买入当日不可能卖出（当日止盈检查在买入之前且只看既有可卖份额；`_sell` 亦只卖 `day < i`）。下一交易日起卖出/止盈均可用。
5. **latch**：仅由盘中止盈成交置位；置位后 `signal==1`（含当天收盘买、之后连续 1）均不买；`signal==0` 当日解除。若 `signal==0` 与止盈同日，止盈先成交，随后 `signal==0` 清 latch 且已无可卖份额。
6. **`stop_loss_price`**：字段仍在 `_OPTIONAL_PRICE_COLUMNS` 中做数值/非正校验（NaN 合法、`<=0` 报 `ValueError`）；撮合循环完全不读取它，不产生盘中止损。止损由 `signal==0`（`stop_loss` 条件在信号层进入 `signal` 状态机）以 T 日收盘价成交。
7. **`signal_depends_on_close`**：
   - `engine.run_backtest`：任何情况下都必须显式传 bool；`None` 报「必须显式传入…」，非 bool 报「必须是 bool」；`True + 收盘` 合法，不再回退。
   - `formula`：JSON 顶层必填字段；必须 bool；`check_future_function` 只校验声明为 bool，不与 `收盘` 冲突。
   - `stage.from_dict/from_json/load_stage_config`：传入时必须为 bool；`True + 收盘` 合法；默认 `False` 仅为 7 字段 JSON/旧夹具兼容（见 §4 决策 1）。
   - `pipeline`/`main`：分别透传 spec 的 bool 与 CLI 必填的 `--signal-depends-on-close`。
8. **报告/测试文案**：报告与 pipeline 不再声称「尾盘成交」「回退次日开盘」「未来函数防护」；明确收盘成交、盘中止盈 `max(open,tp)`、`stop_loss_price` 已弃用、不设隔夜委托。

## 3. 旧 → 新行为映射

| 场景 | 旧行为 | 新行为 |
|---|---|---|
| `signal==1`，`次日开盘` | T+1 的 `open_qfq` 买入 | 已删除；旧值报错。统一为 T 日 `close_qfq` 买。 |
| `signal==1`，`尾盘` | T 日 `close_qfq` 买（仅 `signal_depends_on_close=False` 通过） | T 日 `close_qfq` 买；`True`/`False` 均合法（盘后固定价格交易）。 |
| `signal==1`，`尾盘 + True` | 拒绝（未来函数）→ 实际若改 `次日开盘` 则 T+1 开盘买 | 直接 T 日收盘价买（`True + 收盘` 合法）。 |
| `signal==0`，`次日开盘` | T+1 开盘卖 | 已删除；统一 T 日收盘价卖（T+1/停牌/跌停约束）。 |
| `signal==0`，`尾盘` | T 日收盘价卖 | T 日收盘价卖。 |
| `stop_loss_price` 触发 | `low <= sl` → `min(open, sl)` 盘中止损（优先于止盈） | 仅校验，不成交；止盈若触发按 `max(open,tp)` 先卖；否则等 `signal==0` 按 T 收盘卖。 |
| `take_profit_price` 触发 | `high >= tp` → `max(open,tp)`，T+1 可卖，止盈优先 | 不变；仍在收盘信号前执行；仍受跌停/停牌/T+1 约束；被拦截不穿透到旧止损价、不顺延。 |
| 信号产生的委托 | `次日开盘` 时生成 pending，下一日开盘撮合 | 无 pending；当日未成交（涨停/跌停/停牌/资金不足）即作废，次日按新信号重评。 |
| latch 后重入 | 止盈卖出 → `signal==0` 解除 → 再 `signal==1` 时下一日开盘买 | 同样解除；`signal==1` 当日即按收盘价买（测试期望从旧 `iloc[6]` 改为 `iloc[5]` 等）。 |
| `signal_depends_on_close` 省略 | 仅当 timing 含 `尾盘` 时 engine 才拒绝；stage 默认 False | **engine 任何情况下都拒绝 `None`**；`True`/`False` 均须显式；stage/formula 仍校验 bool，`True + 收盘` 合法。 |
| 首行 `signal==1` | `次日开盘` 时可在第 2 行开盘买，不需首行前收；`尾盘` 时首行缺前收报错 | 统一尝试首行收盘买 → 缺 `prev_close_qfq` 时显式报错（`前收价`）；提供 `prev_close_qfq` 或首行 `signal=0` 即可。 |
| `尾盘绝技` spec | `entry_timing="次日开盘"`；公式文字写“回退次日开盘” | `entry_timing="收盘"`；公式 timing 段落改为收盘成交；策略条件原文不动。 |
| 报告第 4 节 | 尾盘/次日开盘/未来函数回退说明 | 收盘成交规则、盘中止盈、`stop_loss_price` 已弃用、不设隔夜委托。 |
| `bubble.main` CLI | `--signal-depends-on-close` 可省略（默认 None，尾盘时 engine 才拒） | 参数 `required=True`；必须显式 `true/false`。 |
| `to_stage_fields` 默认 `exit_timing` | `次日开盘` | `收盘`。 |

## 4. 决策 / 偏差 / 实现说明

1. **`StageConfig.from_dict` 的 `signal_depends_on_close` 仍保留默认 `False`**（只校验 bool、不再用于拒绝或回退）。理由：`StageConfig` 的 7 字段没有该字段；用户明确要求「仍必填显式 bool」的落点是 `formula` 必填 JSON 字段与 `engine.run_backtest` 参数；`pipeline` 传 spec 的 bool、`main` 强制 CLI 参数。若 controller 要求 stage 入口也强制显式关键字，可把默认改成哨兵并逐一更新 7 字段调用方；本次按最小侵入处理。
2. **`main.py` 将 `--signal-depends-on-close` 改为必填**，是因为 engine 现在任何情况下都要求显式 bool；否则省略该参数只会在运行时由 engine 抛「必须显式传入」，CLI 体验更差。该文件在 brief 允许的「timing change requires」范围内。
3. **`signal.py` 无需代码改动**：`entry_timing` 校验由 `stage.TIMINGS` 自动驱动，`收盘` 合法性、旧值拒绝、`True + 收盘` 兼容均由现有逻辑承接；仅更新 docstring/版本记录。
4. **`test_report.py` 的 CLI 默认信号改为 `[0, 0, 1, 0, 0]`**（`CLOSE_SIGNALS`）：`bubble.main` 只取请求区间并 `prev_close_qfq = close_qfq.shift(1)`，首行没有前收；在收盘成交下首行 `signal=1` 必然触发显式报错。`_result()` 的手算用例仍用原 `SIGNALS`（其 `_qfq()` 显式提供了 `prev_close_qfq`，手算断言不变）。这不是隐藏分支，而是暴露真实前收约束；engine 的「首行无前收报错」有专门测试。
5. **旧 `尾盘绝技` 文档（`docs/stages/尾盘绝技.md`、旧公式 spec/brief、标准文档）不改**（Task 7 统一加勘误）。因此 `test_formula.py` 的旧逐字 oracle：
   - 仍断言旧 spec/brief/md 保留历史 timing 段落（`_VERBATIM_SPEC_FRAGMENTS` 检查）；
   - 将 JSON 与旧 oracle 的逐字比对中跳过「与回测引擎的关系」段落（JSON 已按新口径改写），其余策略条件仍逐字比对；
   - 旧 md 的「次日开盘成交」断言保留（旧文档作为历史产物）；JSON 中不再含「次日开盘」。
6. **`take_profit_price` 先于收盘信号**：沿用旧引擎「盘中离场先于今日信号」的时序，所以同日止盈与 `signal==0` 并存时按 `max(open,tp)` 成交而非收盘价；同日止盈与旧 `stop_loss_price` 并存时止盈照常成交、旧止损价被忽略。已加测试。
7. **测试未删除**：旧 `test_engine.py` 的每条语义均有对应改写或新用例（如旧盘中止损价用例改为「不再触发」+「收盘信号按收盘价卖」；旧止损优先改为止盈照常、止损价忽略）；`test_formula.py` 旧未来函数拒绝用例改为「`收盘 + True` 合法、旧 timing 被拒、`field` 仍点名实际字段」。
8. **旧文档/历史 `output/*/report.md`** 中仍有旧 timing 字样；不属于可改代码/本次生成产物，未重跑真实回测覆盖历史报告。

## 5. 测试证据

解释器（统一）：`C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe -m pytest -q -W error ...`

### TDD 过程（Stage 1 聚焦 7 文件：`test_stage/test_formula/test_signal/test_engine/test_pipeline/test_report/test_cost`）

| 阶段 | 结果 |
|---|---|
| 改动前基线 | `476 passed in 6.39s` |
| 改写测试后、实现前（RED） | `231 failed, 263 passed in 8.04s`（失败均为旧 timing/旧成交口径相关断言） |
| 实现后（GREEN） | `494 passed in 5.07s`（清理 docstring 后复跑：`494 passed in 6.16s`） |

### 最终聚焦 + 相关测试

命令：

```powershell
& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error `
  tests/test_stage.py tests/test_formula.py tests/test_signal.py tests/test_engine.py `
  tests/test_pipeline.py tests/test_report.py tests/test_cost.py `
  tests/test_scenario.py tests/test_patterns.py tests/test_breadth.py `
  tests/test_breadth_online.py tests/test_sources.py
```

结果：**`669 passed in 8.23s`**（Stage 1 七文件 494 + 相关 175；清理 docstring 后复跑：`669 passed in 10.44s`）。

### 全量（排除 Task B 负责的旧 paper/household 文件与正在并行中的 Stage 4 新测试）

```powershell
& '...python.exe' -m pytest -q -W error `
  --ignore=tests/test_paper_core.py --ignore=tests/test_paper_cli.py `
  --ignore=tests/test_paper_replay.py --ignore=tests/test_promotion.py `
  --ignore=tests/test_risk_paper.py --ignore=tests/test_household.py `
  --ignore=tests/test_stage4_expr.py --ignore=tests/test_stage4_local_data.py
```

结果：**`1522 passed in 27.76s`**（包含 Stage 3 `test_permanent*`、`test_risk*`、`test_risk_study` 等原有通过项；不含 Task B 文件与并行中的 Stage 4 新测试）。

### 预期仍失败的旧 paper / household 测试（Task B 范围，未改动）

对以下 6 个文件执行 `--continue-on-collection-errors --tb=no`：**`79 failed, 188 passed, 1 error`**。

| 文件 | 结果 | 直接原因（均为 Task B 旧夹具/旧 pending 语义） |
|---|---|---|
| `tests/test_paper_core.py` | 1 collection error | 模块级 `SignalSpec(entry_timing="次日开盘")` 被新 `TIMINGS` 拒绝 |
| `tests/test_paper_cli.py` | 31 failed | 夹具写出的 `*.signal.json` 仍为 `entry_timing="次日开盘"`，`load_signal_spec` 拒绝 |
| `tests/test_paper_replay.py` | 3 failed | 旧 paper pending/次日开盘时序与 engine 调用期望 |
| `tests/test_risk_paper.py` | 42 failed | 旧 paper pending/风控次日成交期望（夹具旧 timing / 时序） |
| `tests/test_household.py` | 3 failed | 其中 paper 集成用例（如 `test_overview_*`、`test_cli_end_to_end_and_error_codes`）用 `_paper_config` 写 `entry_timing="次日开盘"`；Task B brief 要求 household 测试保持通过，需由 Task B 更新该 paper 夹具 |
| `tests/test_promotion.py` | 0 failed（通过） | — |

根因示例（`test_paper_cli.py::test_init_creates_files_and_rejects_duplicate`）：

```
bubble/signal.py:280: ValueError: entry_timing 非法值 '次日开盘'；只允许 收盘
  ← bubble/paper.py:2679 load_signal_spec
```

这些失败不是 Stage 1 回归；按任务边界未改 `bubble/paper.py` 或上述测试。Task B 迁移完成后，全量需重新跑绿。

### 并行任务状态（非 Task A 失败，供 lead 知悉）

最终尝试不带 ignore 的全量时，并行中的 Stage 4 测试收集失败：
`tests/test_stage4_expr.py` → `ModuleNotFoundError: No module named 'bubble.stage4.expr'`；`tests/test_stage4_local_data.py` 同样收集错误。属于其他任务正在写入的文件，未修改，未纳入上面的 1522 通过计数。

## 6. 旧 timing 残留审计（grep）

审计范围：`bubble/stage.py`、`bubble/formula.py`、`bubble/signal.py`、`bubble/engine.py`、`bubble/pipeline.py`、`bubble/report.py`、`bubble/main.py`、`stages/尾盘绝技*.json` 与测试。

- `bubble/stage.py`：`尾盘` / `次日开盘` / `pending` = **0**。
- `bubble/engine.py`：`尾盘` / `次日开盘` / `pending` = **0**（旧分支已删除）。
- `bubble/report.py`：`尾盘` / `次日开盘` / `未来函数` = **0**；`回退` 仅在 `_effective_timing` docstring 的「不再触发回退」说明中出现 1 次，报告正文无回退文案。
- `bubble/main.py`：`尾盘` / `次日开盘` = **0**。
- `bubble/formula.py`：`尾盘` 仅出现在白名单说明「尾盘绝技专用」/「尾盘绝技 spec」（策略名，既有裁定 O 测试要求保留），`次日开盘` = **0**；另有 `check_future_function` 函数名（保留接口）与「防误用」说明。
- `bubble/signal.py`：`尾盘` 仅「尾盘绝技信号 JSON」（策略名），`次日开盘` = **0**。
- `bubble/pipeline.py`：`尾盘` 仅用法示例中的策略文件名 `stages/尾盘绝技.signal.json`，`次日开盘` = **0**。
- `stages/尾盘绝技.json` / `.signal.json`：`次日开盘` = **0**；`entry_timing = "收盘"`；`尾盘` 仅策略名与「尾盘 14:50 / 尾盘最后 5-10 分钟」等**未改动的策略条件原文**。
- `tests/`：旧 timing 字符串仅保留在「旧值必须被拒绝 / 旧文案必须不存在」断言，以及 `test_formula.py` 校验旧文档历史片段的 oracle 中；不再有依赖旧成交时点的期望。
- 其他模块（非本任务）：`bubble/paper.py`（Task B）、`bubble/permanent.py` / `bubble/risk_study.py`（阶段 3 已批准口径，按设计不迁移）；`docs/` 与历史 `output/*/report.md`（历史文档，Task 7 加勘误）。

## 7. 关注点 / 遗留风险

1. **`bubble.main` 首行 `signal==1` 现在会显式报错**（缺 `prev_close_qfq`，因为 main 只取请求区间）：需把回测区间起点前移（有前收）或信号首行为 0。`pipeline` 在扩展区间预热并按扩展区间计算前收，不受影响。若需要 CLI 自动扩展取数，请 controller 决定（涉及 `main` 数据区间与报告口径，本次未扩范围）。
2. **Task B 必须更新 `test_household.py` 的 paper 夹具**（`_paper_config` 的 `entry_timing`）与 `test_paper_*` / `test_risk_paper` 的旧 pending 期望；否则全量仍非全绿。当前 79 failed + 1 collection error 全部落在上述 Task B 文件。
3. **旧 `尾盘绝技` 人读文档与 `docs/stage-formula-standard.md`、旧 runbook/报告**仍是旧口径；Task 7 需加勘误/操作文档更新（我们因边界未改 docs）。`output/` 下既有历史报告未重新生成。
4. **`stage.from_dict` 未强制要求显式传 `signal_depends_on_close` 关键字**（默认 False）；若评审认定「still requires explicit bool」也适用于 stage 层，需要再收紧（会让所有 `StageConfig.from_dict/from_json/load_stage_config` 调用方必须显式给 bool）。目前 formula 与 engine 两处已强制。
5. **`ext` 接口保留**：`bubble.engine.run_backtest` 仍接受 `entry_timing`/`exit_timing` 两个 stage 字段（均须 `收盘`）；`ReportMeta` 仍保留两个 timing 字段（均 `收盘`）；未改变报告/数据结构 schema。
6. **`stop_loss_price` 弃用**：仍校验必须 `>0` 或 NaN（旧数据带非法值会失败），但传入合法值不会产生任何成交；若未来彻底移除该列，需要同时改 `signal.py` 的 `stop_loss_price` 可选列逻辑（本次按 brief 仅做 Stage 1 弃用保留）。
