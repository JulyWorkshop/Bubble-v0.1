# Task 1: 公式结构化 schema 与加载器

**Files:**
- Create: `bubble/formula.py`
- Test: `tests/test_formula.py`

**Interfaces:**
- Consumes: JSON 文件/字典
- Produces: `FORMULA_FIELDS: tuple[str, ...]`（五项中文名）、`Formula` dataclass（frozen）、`load_formula(path) -> Formula`、`validate_formula(data: Mapping[str, Any]) -> Formula`

- [ ] **Step 1: 写失败测试** — `test_formula_fields_exact` 断言 `FORMULA_FIELDS == ("开仓前提","买入条件","止损条件","平仓条件","止盈条件")`；`test_formula_missing_field_raises` 断言缺任一字段时 `validate_formula` 抛 `ValueError` 且消息含字段名；`test_formula_extra_field_raises`；`test_formula_non_mapping_raises`
- [ ] **Step 2: 运行测试确认失败** — `pytest tests/test_formula.py -v`，Expected: FAIL（模块不存在）
- [ ] **Step 3: 实现 `bubble/formula.py` 的结构部分** — 定义 `FORMULA_FIELDS`、`Formula`（五个字段均为 `Any`，另含 `entry_timing: str`、`calibration: dict`、`data_dependencies: list[str]`、`signal_depends_on_close: bool`）、`validate_formula` 做映射检查/必填检查/多余键检查/类型检查；`load_formula` 读 UTF-8-sig JSON 后委托 `validate_formula`。`FORMULA_FIELDS` 仍严格为五个中文名，`entry_timing` 属元信息（裁定 A）
- [ ] **Step 4: 运行测试确认通过** — `pytest tests/test_formula.py -v`，Expected: PASS
- [ ] **Step 5: 保存并记录版本** — 向 ledger 追加 `Task 1 complete`

## Global Constraints（约束本任务）

- 所有文件只写在 `C:/Users/July Workshop/Desktop/Target/Bubble V0.1` 内。
- 工作区不是 git 仓库；不做 commit，用文件 + ledger 版本记录代替。
- 不改动 `bubble/` 下现有 7 个模块（data/adjust/stage/engine/cost/report/main）。
- 五字段逐字为：开仓前提、买入条件、止损条件、平仓条件、止盈条件。
- 只考虑 A 股和中国大陆市场；不写信号生成代码。
