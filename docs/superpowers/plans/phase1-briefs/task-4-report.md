# Task 4 报告：尾盘绝技信号绑定 `stages/尾盘绝技.signal.json`

日期：2026-12-20
Brief：`docs/superpowers/plans/phase1-briefs/task-4-brief.md`
结论：**DONE**

## 1. 交付物

- 新增 `stages/尾盘绝技.signal.json`（UTF-8 无 BOM，2082 字节；与 brief 的 JSON 代码块逐字一致）。
- 追加 `tests/test_signal.py` 末尾 3 个用例（+ `_tail_synthetic_frames` / `_reference_amplitude_target` 两个私有辅助函数），既有 115 个用例零改动。
- 新增本报告。
- **未修改** `bubble/signal.py` 或任何既有 `bubble/` 模块与既有测试断言；未引入新依赖；非 git、无 commit。

### 1.1 JSON 逐字校验

用脚本从 `task-4-brief.md` 的 ```json 代码块抽取原文并与落盘文件比对：

- `semantic equal: True`
- `key order equal: True`
- `raw text equal (ignoring line endings): True`
- `bom: False`

顶层键顺序与 brief 一致（`name, formula, entry_timing, signal_depends_on_close, entry, exit, stop_loss, take_profit, take_profit_price, stop_loss_price, unevaluated_rules, notes`）；`formula` 为相对路径 `stages/尾盘绝技.json`，由 `load_signal_spec` 按 `PROJECT_ROOT` 解析，指向的 `stages/尾盘绝技.json` 通过 `load_formula`，且 `entry_timing`（`次日开盘`）与 `signal_depends_on_close`（`true`）两处逐字一致。

### 1.2 新增测试（`tests/test_signal.py`，追加段落「尾盘绝技信号绑定（Task 4）」）

| 用例 | 断言要点 |
|---|---|
| `test_tail_signal_spec_loads_and_matches_formula` | `load_signal_spec(PROJECT_ROOT/"stages"/"尾盘绝技.signal.json")` 成功；`name=="尾盘绝技"`、`formula=="stages/尾盘绝技.json"`、`entry_timing=="次日开盘"`、`signal_depends_on_close is True`、`exit==()`、`stop_loss_price is None`；`load_formula` 后先 `validate_calibration(formula.calibration)`（裁定 G/J）再读口径：`amplitude_lookback==7`、`volume_spike_multiple==1.5`、`amplitude_stat=="median"`、`breadth_up_threshold==1800`、`limit_down_threshold==15`、`ma30_lookback==5`；用口径值拼出字面量反查 `entry`/`take_profit_price`/`take_profit_condition`，确认 JSON 字面量与公式口径一致。 |
| `test_tail_signal_spec_contains_required_rules` | `entry` 含 `market_close > ma(market_close, 5)`、`up_count >= 1800`、`limit_down_count < 15`、`ma(close, 30) > shift(ma(close, 30), 5)`、`close > open`、唯一 `count(` 表达式且含 `>= 3` 与 MA5/10/20/30 四个穿实体条件、`low <= ma(close, 10)`、`ma(close, 10) <= close`、`ma(close, 10) > shift(ma(close, 10), 1)`、头重脚轻完整表达式、`ma(close, 5) >= shift(ma(close, 5), 1)`；`stop_loss == ("close < ma(close, 30)",)`；`take_profit_price == "amplitude_target(7, 1.5)"`；`take_profit_condition == "high >= amplitude_target(7, 1.5)"`；`len(unevaluated_rules) >= 4` 且覆盖关键词「5-10 分钟」「打底仓」「保本」「三种模型」。 |
| `test_tail_signal_spec_runs_on_synthetic_data` | 90 行合成日线（触发日 idx=36，止损日 idx=42）+ `market`（`market_close` 3000→3100 线性上行）+ `breadth`（`up_count=2000, limit_down_count=5`）。先断言前提：触发日 `close > open`；止损日前一日 `close >= MA30`、止损日 `close < MA30`。`evaluate_signals` 后断言：`signal` 为整数 dtype 且取值 ⊆ {0,1}；`0..35` 全 0；触发日 `36` 为 1 且 `36..41` 持有期全 1；`42..89` 全 0（止损当日离场且不再入场）；`take_profit_price` 列存在、无 `stop_loss_price` 列；前 7 行 NaN、第 7 行起全部有限正数；第 7 行起与 `_reference_amplitude_target(df, 7, 1.5)` 独立复算结果 `rtol=0, atol=1e-12` 一致。 |

### 1.3 合成数据设计（测试内注释同步说明）

- 行 0..29：`close = 10.0 + 0.2*i/29`（10.0→10.2 缓升）；行 30..35：`10.26, 10.32, 10.38, 10.44, 10.50, 10.56` 加速上行。
- 行 36（触发日）：`open=10.0, high=10.7, low=10.1, close=10.6`。此时 MA5=10.496、MA10≈10.364、MA20≈10.243、MA30≈10.196，四根均线全部落在 `[10.0, 10.6]` 实体区间内（`count(...) == 4 >= 3`）；MA30 较 5 日前上升；MA10、MA5 较前一日上升；`MA5 > MA10` 且 `MA5-MA10=0.132 >= close-MA5=0.104`（不头重脚轻）；`low=10.1 <= MA10 <= close`。11 条 `entry` 在触发日全真；其中 `count([...]) >= 3` 仅触发日为真，`close > open` 仅行 36..38 为真，之前无任何行同时满足全部条件。
- 行 37..41：持有期小阳/小阴（close 10.68→10.58），最高价 10.72–10.80 均低于当日 `amplitude_target`（10.84–11.10），不触发止盈，`signal` 保持 1。
- 行 42：`open=10.50, high=10.52, low=10.10, close=10.15`，收盘跌破 MA30（≈10.28）→ 止损，`signal` 变 0；行 43..89 每日 `close = 前收 - 0.02` 且默认小阴线（`open = close + 0.05`），`close > open` 恒假，不再重新入场。
- 成交量恒为 1,000,000（无放量日被剔除）；`amplitude_target(7,1.5)` 在行 7 起有效，最小值约 9.608（正数）。

## 2. TDD 证据

1. **先写失败测试**（仅追加 3 个 `test_tail_*` 用例，JSON 尚未创建）：
   `python -m pytest -v -W error tests/test_signal.py -k tail --basetemp=.../red`
   → `3 failed, 115 deselected in 1.04s`，3 个用例均因
   `FileNotFoundError: ... 'stages\\尾盘绝技.signal.json'` 失败（`load_signal_spec` 读文件即抛 `OSError`），符合预期红。
2. **逐字写入 JSON** `stages/尾盘绝技.signal.json`，并脚本比对 brief 代码块（见 §1.1）。
3. **聚焦转绿**：`python -m pytest -v -W error tests/test_signal.py -k tail --basetemp=.../green`
   → `3 passed, 115 deselected in 0.75s`（118 collected = 既有 115 + 新增 3）。
4. **全量**：`python -m pytest -q -W error tests --basetemp=.../full`
   → **`486 passed in 7.81s`**（基线 483 + 新增 3，无警告）。

环境备注：设置 `TEMP/TMP/TMPDIR` 指向工作区内 `.pytest_tmp_task4`，并每次传新建的 `--basetemp` 子目录（`red`/`green`/`full`）；运行结束后已删除 `.pytest_tmp_task4`（`tmp_removed`）。

## 3. 自审

- 逐条核对 brief 的 3 个测试要求与 JSON 内容：3 个用例名、断言项、关键词均覆盖；JSON 与 brief 代码块原文逐字一致（含键序、`null`、`true`、`unevaluated_rules` 5 条全部原文）。
- `load_signal_spec` 完整校验通过：12 键白名单内、必填键齐全、`entry` 11 条非空、`take_profit` 仅 `condition`/`price`、顶层 `take_profit_price` 与 `take_profit.price` 字符串相同、`formula` 引用存在且 `load_formula` 通过、`entry_timing`/`signal_depends_on_close` 与公式一致。
- 表达式 AST 全部在 Task 3 白名单内（`&` 由 Task 3 裁定允许）；`evaluate_signals` 默认 warmup 推断为 35（来自 `ma(close,30) > shift(ma(close,30),5)`），合成数据在行 35 之后无任何 NaN 列，触发日（36）位于预热期之后。
- 裁定 G/J：两个读取 `formula.calibration` 的用例路径中，`validate_calibration(formula.calibration)` 均在读取之前调用。
- 既有 115 个测试未改动（只在文件末尾追加新段落）；`bubble/` 下所有模块未改动；无新依赖；`-W error` 全绿。
- 新增辅助函数名 `_tail_synthetic_frames` / `_reference_amplitude_target` 与既有 helper 无冲突；未削弱任何既有断言或校验。

## 4. Concerns / 备注（供控制器审阅）

1. **追加位置与导入方式**：为严格满足"append only、不改既有测试"，新的 `from bubble.formula import load_formula, validate_calibration` 放在追加段落顶部（模块级、带 `# noqa: E402`），未改动文件顶部的既有 import 块。功能无影响。
2. **合成数据触发日取 idx=36 而非 35**：warmup=35，行 35 之前比较结果按 False；取 36 让触发日明确位于预热期之后，且 `count([...]) >= 3` 仅触发日为真，避免预热边界干扰。
3. **持有期保持 signal=1 是调参后的行为**：brief 只要求"触发日 1、之前全 0、跌破 MA30 当日/之后 0"；本测试额外断言 `36..41` 全 1，是通过把持有期最高价压在 `amplitude_target` 之下实现的，用于证明离场确由 `close < ma(close, 30)` 止损触发而非止盈。若后续有人改动合成数据导致止盈先触发，该断言会显式失败提示重新调参。
4. **`take_profit_price` 复算**：采用测试内独立 numpy 参考实现（前 7 日、剔除 `volume > 1.5*median`、剩余 amp 中位数、`open*(1+base)`），未调用 `bubble.signal` 私有函数；本合成数据无放量日，故未覆盖全放量回退分支（该分支已由 Task 3 用例覆盖）。

## 5. 版本记录

- Task 4（2026-12-20）：新增 `stages/尾盘绝技.signal.json`（尾盘绝技日线可量化信号定义，绑定 `stages/尾盘绝技.json`，`次日开盘` + `signal_depends_on_close=true`，11 条入场、1 条止损、`amplitude_target(7, 1.5)` 止盈条件与挂单价、5 条 `unevaluated_rules`、`stop_loss_price=null`）；`tests/test_signal.py` 追加 3 个 `test_tail_*` 用例。未改动任何 `bubble/` 模块。
