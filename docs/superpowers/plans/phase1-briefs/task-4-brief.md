# Task 4: 尾盘绝技信号绑定 `stages/尾盘绝技.signal.json`

（来自计划：docs/superpowers/plans/2026-12-20-bubble-阶段1-闭环验证.md）


**Files:**
- Create: `stages/尾盘绝技.signal.json`
- Test: `tests/test_signal.py`（追加）

**Interfaces:**
- Consumes: Task 3 的 `load_signal_spec` / `evaluate_signals`；既有 `stages/尾盘绝技.json` 与 `bubble.formula.load_formula` / `validate_calibration`
- Produces: 尾盘绝技日线可量化信号定义（文件名固定 `stages/尾盘绝技.signal.json`）

**JSON 内容（逐字写入，UTF-8）**：

```json
{
  "name": "尾盘绝技",
  "formula": "stages/尾盘绝技.json",
  "entry_timing": "次日开盘",
  "signal_depends_on_close": true,
  "entry": [
    "market_close > ma(market_close, 5)",
    "up_count >= 1800",
    "limit_down_count < 15",
    "ma(close, 30) > shift(ma(close, 30), 5)",
    "close > open",
    "count([(ma(close, 5) >= open) & (ma(close, 5) <= close), (ma(close, 10) >= open) & (ma(close, 10) <= close), (ma(close, 20) >= open) & (ma(close, 20) <= close), (ma(close, 30) >= open) & (ma(close, 30) <= close)]) >= 3",
    "low <= ma(close, 10)",
    "ma(close, 10) <= close",
    "ma(close, 10) > shift(ma(close, 10), 1)",
    "(ma(close, 5) > ma(close, 10)) & ((ma(close, 5) - ma(close, 10)) >= (close - ma(close, 5)))",
    "ma(close, 5) >= shift(ma(close, 5), 1)"
  ],
  "exit": [],
  "stop_loss": ["close < ma(close, 30)"],
  "take_profit": {
    "condition": "high >= amplitude_target(7, 1.5)",
    "price": "amplitude_target(7, 1.5)"
  },
  "take_profit_price": "amplitude_target(7, 1.5)",
  "stop_loss_price": null,
  "unevaluated_rules": [
    "尾盘最后 5-10 分钟确认买入、盘中形态符合但尾盘不符合则放弃（缺分时数据，日线无法判定）",
    "盘中买入：午盘后突破当日最高一根均线回踩不破先打底仓 20%、尾盘确认后加 30%（缺分时数据，日线无法判定）",
    "平仓条件：买入次日未冲高/收阴/走反向时改为保本出局、回到买入成本区卖出（需成本价与盘口，日线无法判定）",
    "止盈三种模型：低开/平开/震荡高走从容止盈、高开高走再低走分仓先挂一档、高开低走（超预期高开≥2%）开盘即卖或半仓（缺分时数据，日线无法判定）",
    "埋伏扩展：回调到 MA30 未跌穿时加仓、反弹到第一笔成本区第一笔平仓（加分项，不进入第一版主流程）"
  ],
  "notes": "只绑定日线可量化子集：开仓前提三条 + 默认决定 4 的买入条件量化 + 收盘跌破 MA30 止损 + 日线振幅挂单止盈；其余规则见 unevaluated_rules。"
}
```

口径对照（来自 `stages/尾盘绝技.json` 量化判定）：MA30 向上 = `ma(close,30) > shift(ma(close,30),5)`；阳线 = `close > open`；均线穿实体 = `open <= MA[n] <= close` 且至少 3 根；MA10 向上（默认）= `ma(close,10) > shift(ma(close,10),1)`；10 日线托起与触碰 = `low <= ma(close,10)` 且 `ma(close,10) <= close`；不头重脚轻 = `(MA5 > MA10) & ((MA5-MA10) >= (close-MA5))`；5 日线向下不开仓 = `ma(close,5) >= shift(ma(close,5),1)`；止损 = `close < ma(close,30)`。

- [ ] **Step 1: 写失败测试** — 追加到 `tests/test_signal.py`：
  - `test_tail_signal_spec_loads_and_matches_formula`：`load_signal_spec(ROOT/"stages"/"尾盘绝技.signal.json")` 成功；`name=="尾盘绝技"`、`entry_timing=="次日开盘"`、`signal_depends_on_close is True`；加载 `stages/尾盘绝技.json` 后 `validate_calibration(formula.calibration)` 再断言 `amplitude_lookback==7`、`volume_spike_multiple==1.5`、`breadth_up_threshold==1800`、`limit_down_threshold==15` 与 JSON 字面量一致。
  - `test_tail_signal_spec_contains_required_rules`：断言 `entry` 含 `market_close > ma(market_close, 5)`、`up_count >= 1800`、`limit_down_count < 15`、`shift(ma(close, 30), 5)`、`count(` 且 `>= 3`、`low <= ma(close, 10)`、`ma(close, 10) > shift(ma(close, 10), 1)`、头重脚轻表达式；`stop_loss` 含 `close < ma(close, 30)`；`take_profit_price == "amplitude_target(7, 1.5)"`；`take_profit_condition == "high >= amplitude_target(7, 1.5)"`；`len(unevaluated_rules) >= 4` 且覆盖关键词「5-10 分钟」「打底仓」「保本」「三种模型」。
  - `test_tail_signal_spec_runs_on_synthetic_data`：构造约 90 行合成日线（先 30 行 10.0→10.3 缓升，再 5 行约 10.45，触发日 `open=10.0, close=10.6, low=10.1, high=10.7`，随后再升一段后某日 `close` 跌破 MA30）；指数 `market_close` 一路上行（3000→3100）、广度 `up_count=2000, limit_down_count=5`；断言触发日 `signal==1`、之前全 0、跌破 MA30 当日/之后 `signal==0`、`take_profit_price` 列存在且第 7 行起为有限正数（数值按 `amplitude_target` 复算一致）、无 `stop_loss_price` 列。（具体价格可在测试里微调到条件满足，但必须保持触发日五项条件全真与止损日真。）
- [ ] **Step 2: 运行测试确认失败** — `python -m pytest -v -W error tests/test_signal.py -k tail`，Expected: FAIL（`stages/尾盘绝技.signal.json` 不存在）。
- [ ] **Step 3: 写 JSON 文件** — 按上面逐字写入。
- [ ] **Step 4: 运行测试确认通过** — `python -m pytest -v -W error tests/test_signal.py -k tail` → PASS；全量 `python -m pytest -q -W error tests/` 全绿无警告。
- [ ] **Step 5: 记录版本**。
