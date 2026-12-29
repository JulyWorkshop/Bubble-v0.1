# Task 3: 未来函数契约与数据依赖声明校验

**Files:**
- Modify: `bubble/formula.py`
- Test: `tests/test_formula.py`

**Interfaces:**
- Consumes: `Formula.calibration` / `Formula.data_dependencies` / `Formula.signal_depends_on_close`
- Produces: `EXTERNAL_DEPENDENCIES: tuple[str, ...]`（三项）、`EXISTING_DEPENDENCIES: tuple[str, ...]`、`check_future_function(formula: Formula, entry_timing: str) -> None`、`check_dependencies(formula: Formula) -> None`

- [ ] **Step 1: 写失败测试** — `test_external_dependencies_exact` 断言 `EXTERNAL_DEPENDENCIES` 逐字等于 `("全市场每日上涨家数", "全市场自然跌停家数（排除 ST）", "个股分时数据（14:50 信号、盘中买入、精确止盈）")`；`test_existing_dependencies_exact` 断言 `EXISTING_DEPENDENCIES` 逐字等于 `("大盘指数日线收盘价、MA5", "个股日线 OHLC、MA5/10/20/30", "个股成交量（剔除放量日）", "交易日历、涨跌停阈值、ST 标识")`；`test_tail_close_depends_on_close_raises` 断言 `entry_timing="尾盘"` 且 `signal_depends_on_close=True` 报错且消息含 `次日开盘`；`test_missing_external_dependency_raises` 断言 `data_dependencies` 少任一项外部依赖时报错并点名缺哪项；`test_next_open_with_dependency_ok` 断言行得通
- [ ] **Step 2: 运行测试确认失败** — `pytest tests/test_formula.py -k "future or dependenc" -v`，Expected: FAIL
- [ ] **Step 3: 实现契约部分** — 两个函数分别执行 spec 的防未来函数规则与"外部数据依赖不许藏在文字里"；`validate_formula` 依次调用，保证加载即把关
- [ ] **Step 4: 运行测试确认通过** — `pytest tests/test_formula.py -k "future or dependenc" -v`，Expected: PASS
- [ ] **Step 5: 保存并记录版本**

## Global Constraints（约束本任务）

- 所有文件只写在 `C:/Users/July Workshop/Desktop/Target/Bubble V0.1` 内。
- 工作区不是 git 仓库；不做 commit。
- 不改动 `bubble/` 下现有 7 个模块；只新增/修改 `bubble/formula.py`。
- timing 枚举逐字为 `尾盘` / `次日开盘`。
- 尾盘成交要求信号在收盘前可确定；若信号依赖当日收盘价，必须回退到 `次日开盘` 成交，不得引入未来函数。
- 数据依赖清单必须明确区分"当前已有"与"外部依赖"；外部依赖不许藏在文字里不列清楚。
- 不实现上涨家数/跌停家数/分时振幅的数据抓取。
