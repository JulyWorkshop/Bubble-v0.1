# Task 5: 成本模型

## Task Description
实现 `bubble/cost.py` 与 `tests/test_cost.py`。`apply_costs(trades, params) -> trades_with_cost`。

## Context
按现行政策上限刻意保守：佣金 3‰（万30，最低 5 元，买卖双向）、印花税 0.5‰（卖出单边）、过户费 0.01‰（买卖双向）、滑点 0.1%。用户太平洋证券佣金为沪 0.09‰ / 深 0.10‰，本模型成本必须**高于**该费率下的成本。参数可配置，但默认值不可调低以美化结果。

## Your Job
按 TDD。工作目录：`C:/Users/July Workshop/Desktop/Target/Bubble V0.1`。

## Acceptance
- 各费率计算正确，最低 5 元佣金生效。
- 断言同一笔交易的总成本高于太平洋费率下的成本。
- 全量测试通过。

## Report
写完整报告到 `docs/superpowers/plans/briefs/task-5-report.md`。不生成 commit。
