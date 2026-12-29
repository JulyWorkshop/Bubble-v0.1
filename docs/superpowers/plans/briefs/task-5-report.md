# Task 5 报告：成本模型

## 状态

完成。全部验收项通过，全量测试 **111 passed**（其中 `tests/test_cost.py` 13 passed）。未生成 commit（非 git 仓库）。

## 实现内容

按 `task-5-brief.md` 实现 `bubble/cost.py` 与 `tests/test_cost.py`，核心 API `apply_costs(trades, params) -> trades_with_cost`。

费率默认值（锁定，不可调低以美化结果）：

| 项目 | 费率 | 方向 | 实现 |
|---|---|---|---|
| 佣金 | 3‰ = 0.003 | 买卖双向 | `max(turnover * 0.003, 5.0)`，最低 5 元生效 |
| 印花税 | 0.5‰ = 0.0005 | 卖出单边 | 买入为 0 |
| 过户费 | 0.01‰ = 0.00001 | 买卖双向 | `turnover * 0.00001` |
| 滑点 | 0.1% = 0.001 | 买卖双向 | 独立可加成本 |

其中 `turnover = price * shares`，滑点作为独立成本，不改写 canonical trade 的固定字段。

公开 API：

- `CostParams` / `DEFAULT_PARAMS`：可配置费率 dataclass，默认值为 brief 规定的保守上限。
- `trade_cost(trade, params)`：单笔成本明细 `commission / stamp_duty / transfer_fee / slippage / total`；`side` 非法显式 `ValueError`。
- `apply_costs(trades, params)`：对 canonical trades 后处理，返回**新** dict 列表，固定字段 `date/side/price/shares` 原样保留，成本明细置于新增 `cost` 键；输入 dict 浅拷贝，零原地修改。
- `make_cost_hook(params)`：返回与 `engine.run_backtest(cost_hook=...)` 契约兼容的回调 `(trade_copy) -> float`，供引擎从现金扣减。

参数可为 `CostParams | dict | None`（`None` 用默认，`dict` 通过 `dataclasses.replace` 覆盖）。

## 与 engine 契约的核对

重读 `bubble/engine.py:39-43, 219-230, 258-268` 确认：

1. `cost_hook` 收到的是成交记录**副本** `dict(trade)`，无法改写固定字段；返回值用于从现金扣减。→ 因此 `make_cost_hook` 只读取并返回一个 float，不修改传入对象。
2. canonical trade 固定字段集合为 `{date, side, price, shares}`（`tests/test_engine.py` 亦有锁定断言）。→ `apply_costs` 是回测后处理，作用于 canonical trades 列表本身，可安全新增 `cost` 键而不违反引擎约定；它不把成本写回引擎内部 trade。

## TDD 证据

严格按 红灯 → 确认预期失败 → 最小实现 → 绿灯 → 全量测试 执行。

**RED（预期失败）** — 先写测试，尚未写 `bubble/cost.py`：

```
$ python -m pytest tests/test_cost.py -q
ERROR collecting tests/test_cost.py
E   ModuleNotFoundError: No module named 'bubble.cost'
1 error in 0.17s
```

**GREEN** — 实现 `bubble/cost.py` 后：

```
$ python -m pytest tests/test_cost.py -q
12 passed in 0.04s
```

期间出现 1 个测试自身缺陷：`test_make_cost_hook_matches_breakdown_and_cannot_mutate` 把**原始** trade 传给 `greedy` 并原地篡改，与引擎"传副本"的真实契约不符；实现本身正确。修正为传入 `dict(trade)` 副本，验证 hook 不改动传入对象及原对象。

**自审补充** — 增加端到端集成测试 `test_hook_integrates_with_engine_end_to_end`（真实 `run_backtest` + `make_cost_hook`），验证现金按成本扣减、canonical 字段仍干净：

```
$ python -m pytest tests/test_cost.py -q
13 passed in 0.57s
```

**全量测试（报告前）**：

```
$ python -m pytest -q
111 passed in 3.14s
```

## 测试覆盖点

- 默认费率逐项等于 brief 规定值。
- 买入/卖出明细：佣金、印花税（卖出单边）、过户费、滑点分别计算，`total` 为四项之和。
- 小额成交（turnover=200，线性佣金 0.6 < 5）最低 5 元佣金生效，买卖双向均验证。
- 太平洋证券对比：对沪 0.09‰ (0.00009) 与深 0.10‰ (0.00010) 两档，买入与卖出四种组合下本模型总成本**严格高于**太平洋费率成本（turnover=100000，佣金 300 vs 9/10，差额显著）。
- `apply_costs` 不修改原列表、固定字段保留、明细键完整、空列表返回 `[]`。
- `side` 非法抛 `ValueError`；`dict` 覆盖参数生效。
- `make_cost_hook` 返回 float 且等于明细 total，不改动传入对象；端到端接入引擎。

## 自审（Self-review）

- 费率与方向逐项对照 brief，无调低默认值。
- 最低佣金用 `max(..., commission_min)` 实现，双向生效且不被滑点/其他费干扰。
- 成本明细统一放进 `cost` 子结构，canonical 字段不动；`apply_costs` 浅拷贝输入 dict。
- hook 契约与 `engine.py` 一致（收副本、返回 float、不篡改），并有端到端测试佐证。
- `frozen=True` 的 `CostParams` 防止默认参数被就地修改；`_resolve` 对非法 `params` 类型显式报错。
- 修复了一处测试自身对副本契约的误用（见 TDD 证据）。
- 未改动任何其他模块；未生成 commit。

## 关注点（Concerns）

1. **滑点建模口径**：brief 仅给"滑点 0.1%"，未规定是否改变成交价。本实现将滑点作为独立可加成本（基于 `price * shares`），不改写 canonical 价格，符合"不改固定字段"约束；若后续 Task 6 需要把滑点计入有效成交价，费用基数需同步调整。
2. **太平洋对比口径**：对比仅替换佣金费率，印花税/过户费/滑点保持一致（政策费率与冲击成本，非券商差异）。此口径下成本差额完全来自佣金，结论稳健；若需把太平洋"免5"或最低佣金差异纳入，需另加参数。
3. **佣金最低 5 元在对比中的边界**：当成交额过小使两档佣金都触及 5 元下限时成本会相等，这是监管最低收费造成，不算违反"更高"要求（Controller 裁定）。口径已在 `bubble/cost.py` 模块文档与 `commission_floor_turnover` 中明确，并由 `test_pacific_floor_boundary` 覆盖；详见文末 Round 1/5 修复报告。
4. `params` 目前以 `CostParams` dataclass 为主、`dict` 覆盖为辅；若后续需要 YAML/配置表驱动，可在 `_resolve` 层扩展，不影响本模块核心逻辑。

---

## Round 1/5 修复报告（太平洋费率对比边界口径）

### Controller 裁定

成本"高于太平洋佣金"指**佣金进入比例计费区间后严格更高**；低成交额触底 5 元时
两者相等是监管最低收费造成，不算违反。要求：在代码/测试/报告中明确这一边界，
**不改费率默认值**。

### 变更内容

1. `bubble/cost.py`
   - 模块文档新增"太平洋费率对比的边界口径（Controller 裁定）"小节，明确三段区间：
     - `turnover <= commission_min / 本模型费率`（默认 5/0.003 ≈ 1666.67 元）：两档佣金
       均触底 5 元，成本相等，**不算违反**；
     - `turnover >= commission_min / 太平洋费率`（5/0.00010 = 50000 元；5/0.00009 ≈
       55555.56 元）：两档均按比例计费，本模型严格更高；
     - 两者之间：本模型已按比例计费（>5 元）而太平洋仍触底，本模型亦严格更高。
   - 明确印花税/过户费/滑点为政策或市场费率、与券商无关，对比时保持一致，故总成本
     差额完全来自佣金。
   - 新增公开 helper `commission_floor_turnover(params) -> float`，返回临界成交额
     `commission_min / rate`，使边界可计算、避免测试硬编码；加入 `__all__`。
   - **默认值未改动**：`CostParams` 各字段与 `DEFAULT_PARAMS` 保持 brief 原值。

2. `tests/test_cost.py`
   - 导入 `commission_floor_turnover`。
   - 新增聚焦测试 `test_pacific_floor_boundary`（2 档费率 × 2 个方向 = 4 个用例）：
     - 断言 `ours_floor < pacific_floor` 的区间顺序；
     - **触底段**：`turnover=1000 < ours_floor`，两档佣金均为 5.0 且相等，总成本相等
       （断言"相等而非严格更高"）；
     - **比例段**：`turnover=100000 > pacific_floor`，本模型佣金与总成本均严格更高。
   - 将 `test_model_cost_strictly_higher_than_pacific` 的 docstring 收紧为"比例计费区间内"，
     并在文件头验收说明中补充边界口径与指向新测试的注释。

3. 本报告：更新"关注点"第 3 条为已解决，并追加本修复报告。

### 覆盖测试与方法

新增/相关测试名：

- `test_pacific_floor_boundary[buy-9e-05]`
- `test_pacific_floor_boundary[buy-0.0001]`
- `test_pacific_floor_boundary[sell-9e-05]`
- `test_pacific_floor_boundary[sell-0.0001]`
- `test_model_cost_strictly_higher_than_pacific[9e-05]`
- `test_model_cost_strictly_higher_than_pacific[0.0001]`

命令（`-W error` 将警告视为错误，确保输出干净 pristine；路径含空格故加引号）：

```
$ python -m pytest -v -W error "C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests/test_cost.py"
```

输出（摘录，17 项全部 PASSED，无 warning）：

```
collected 17 items
tests/test_cost.py::test_default_params_match_brief PASSED
tests/test_cost.py::test_buy_breakdown_rates PASSED
tests/test_cost.py::test_sell_breakdown_rates PASSED
tests/test_cost.py::test_commission_min_five_applies[buy] PASSED
tests/test_cost.py::test_commission_min_five_applies[sell] PASSED
tests/test_cost.py::test_apply_costs_preserves_fixed_fields_and_does_not_mutate PASSED
tests/test_cost.py::test_apply_costs_empty PASSED
tests/test_cost.py::test_invalid_side_raises PASSED
tests/test_cost.py::test_params_accepts_dict_override PASSED
tests/test_cost.py::test_model_cost_strictly_higher_than_pacific[9e-05] PASSED
tests/test_cost.py::test_model_cost_strictly_higher_than_pacific[0.0001] PASSED
tests/test_cost.py::test_pacific_floor_boundary[buy-9e-05] PASSED
tests/test_cost.py::test_pacific_floor_boundary[buy-0.0001] PASSED
tests/test_cost.py::test_pacific_floor_boundary[sell-9e-05] PASSED
tests/test_cost.py::test_pacific_floor_boundary[sell-0.0001] PASSED
tests/test_cost.py::test_make_cost_hook_matches_breakdown_and_cannot_mutate PASSED
tests/test_cost.py::test_hook_integrates_with_engine_end_to_end PASSED
============================= 17 passed in 0.62s ==============================
```

补充全量回归（同样 `-W error`）：

```
$ python -m pytest -q -W error
115 passed in 3.08s
```

### 自审

- 严格按裁定：边界写进代码文档与测试，未调低任何费率默认值。
- 新增 helper 只读、纯函数，不改变 `trade_cost` / `apply_costs` / `make_cost_hook` 行为。
- 触底段断言的是"相等"而非"严格更高"，与 Controller 口径一致；比例段仍断言"严格更高"。
- 全量 115 passed，`-W error` 下无警告，输出干净。
- 未生成 commit；未修改工作区外文件。
