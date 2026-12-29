# Task 2: 口径默认参数与量化规则固化

**Files:**
- Modify: `bubble/formula.py`
- Test: `tests/test_formula.py`

**Interfaces:**
- Consumes: `Formula.calibration`
- Produces: `DEFAULT_CALIBRATION: dict`（键 `index_code, breadth_up_threshold, amplitude_lookback, volume_spike_multiple, amplitude_stat, limit_down_threshold, ma30_lookback`）、`resolve_calibration(override: dict | None) -> dict`、`validate_calibration(cal: Mapping[str, Any]) -> None`

- [ ] **Step 1: 写失败测试** — 逐项精确断言 `"sh000001" / 1800 / 7 / 1.5 / "median" / 15 / 5`；`test_calibration_override_explicit` 断言覆盖 1800 为 1700 后返回 1700 且 `DEFAULT_CALIBRATION` 不变；`test_calibration_invalid_raises` 断言负数阈值/非数字/未知键报错
- [ ] **Step 2: 运行测试确认失败** — `pytest tests/test_formula.py -k calibration -v`，Expected: FAIL（常量不存在）
- [ ] **Step 3: 实现口径部分** — 定义常量与两个函数；`validate_formula` 末尾调用 `validate_calibration`，把 `resolve_calibration` 结果写入 `Formula.calibration`，使加载后永远是完整口径
- [ ] **Step 4: 运行测试确认通过** — `pytest tests/test_formula.py -k calibration -v`，Expected: PASS
- [ ] **Step 5: 保存并记录版本**

## Global Constraints（约束本任务）

- 所有文件只写在 `C:/Users/July Workshop/Desktop/Target/Bubble V0.1` 内。
- 工作区不是 git 仓库；不做 commit。
- 不改动 `bubble/` 下现有 7 个模块；只新增/修改 `bubble/formula.py`。
- 实现者默认决定逐字：大盘默认上证指数 `sh000001`；止盈振幅取买入日前 7 个交易日、剔除成交量大于近 7 日成交量中位数 1.5 倍的放量日、以剩余日振幅中位数为挂单基准、最低值为保守基准；市场宽度默认上涨家数 1800；自然跌停家数阈值 15；`MA30[t] > MA30[t-5]` 判定 MA30 向上（lookback 5）。
- 口径默认值被改动必须显式覆盖，不许静默生效；不得为改善结果调低阈值。
- 公式中的均线、振幅口径默认使用前复权价格。
