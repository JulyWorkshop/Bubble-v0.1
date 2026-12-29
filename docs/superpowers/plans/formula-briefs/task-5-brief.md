# Task 5: 标准模板规范、七字段映射与验收

**Files:**
- Create: `docs/stage-formula-standard.md`
- Modify: `bubble/formula.py`
- Test: `tests/test_formula.py`

**Interfaces:**
- Consumes: `bubble/stage.py` 的 `REQUIRED_FIELDS` / `TIMINGS`
- Produces: `FORMULA_TO_STAGE: dict[str, str]`、`to_stage_fields(formula: Formula) -> dict`

- [ ] **Step 1: 写失败测试** — `test_formula_to_stage_mapping` 断言 `FORMULA_TO_STAGE` 共 5 项且 `tuple(FORMULA_TO_STAGE.values())` 恰为 `stage.REQUIRED_FIELDS` 去掉 `entry_timing`/`exit_timing` 后的五个字段（裁定 B）；`test_to_stage_fields_keys` 断言 `to_stage_fields` 恰好返回 7 个键；`test_standard_doc_covers_all` 断言规范文档含七字段名、五字段中文名、timing 两枚举值与三个外部依赖名；`test_full_suite_green` 由控制器跑全量
- [ ] **Step 2: 运行测试确认失败** — `pytest tests/test_formula.py -k "mapping or standard" -v`，Expected: FAIL
- [ ] **Step 3: 实现映射** — `FORMULA_TO_STAGE` 把五字段中文名映射到 `stage.py` 七字段（`开仓前提→open_condition`、`买入条件→buy_condition`、`止损条件→stop_loss`、`平仓条件→close_condition`、`止盈条件→take_profit`，timing 两字段由调用方显式给），`to_stage_fields` 只做字段搬运、不生成信号
- [ ] **Step 4: 写规范文档** — 定义以后每个策略的 JSON 结构、字段取值、写法、口径覆盖规则、外部依赖声明规则、防未来函数契约、七字段映射表
- [ ] **Step 5: 运行测试确认通过** — `pytest tests/test_formula.py -v` 与 `pytest -q -W error tests/`，Expected: PASS 且无警告
- [ ] **Step 6: 保存并记录版本，写验收结论到 ledger**

## Global Constraints（约束本任务）

- 所有文件只写在 `C:/Users/July Workshop/Desktop/Target/Bubble V0.1` 内。
- 工作区不是 git 仓库；不做 commit。
- 不改动 `bubble/` 下现有 7 个模块；只新增/修改 `bubble/formula.py`。
- `stage.py` 的七个固定字段逐字为 `entry_timing, exit_timing, open_condition, buy_condition, stop_loss, close_condition, take_profit`；timing 枚举逐字为 `尾盘` / `次日开盘`。
- 回测引擎当前只消费 `signal` 列，不解析公式表达式；本设计产出的是规范，不是可执行信号。`to_stage_fields` 不得生成信号。
- 五字段逐字为：开仓前提、买入条件、止损条件、平仓条件、止盈条件。
- 全量测试必须 `pytest -q -W error tests/` 通过且无警告。
