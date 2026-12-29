# Task 6: 结果输出与验收

## Task Description
实现 `bubble/report.py`、`bubble/main.py` 与 `tests/test_report.py`。输出资金曲线 CSV/PNG 与回测报告 Markdown 到 `output/<code>_backtest/`。

## Context
消费 Task4 的 `BacktestResult` 与 Task5 的成本结果。报告必须写明：前复权基准日、数据快照日期、成本假设（含各费率）、成交时点规则。运行 `pytest -v` 全量通过才算完成。工作区非 git，无 commit。

## Your Job
按 TDD。工作目录：`C:/Users/July Workshop/Desktop/Target/Bubble V0.1`。

## Acceptance
- 给定已知简单策略，资金曲线、最大回撤、最终金额与手算一致。
- 报告含复权基准日与成本假设。
- `pytest -v` 全部 PASS。

## Report
写完整报告到 `docs/superpowers/plans/briefs/task-6-report.md`。不生成 commit。
