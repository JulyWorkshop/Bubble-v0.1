# Task 4: 逐日撮合引擎

## Task Description
实现 `bubble/engine.py` 与 `tests/test_engine.py`。`run_backtest(df, stage) -> BacktestResult`，固定字段 `daily_equity, trades, equity_curve, max_drawdown, final_amount`；`trades` 固定含 `date, side, price, shares`。

## Context
消费 Task2 的 `open_qfq/high_qfq/low_qfq/close_qfq` 与 Task3 的 `StageConfig`。成交时点由 stage 配：`次日开盘` 用下一交易日开盘价；`尾盘` 用信号日收盘价，但要求信号在收盘前可确定（若依赖当日收盘价则按次日开盘）。涨跌停/停牌不成交，100 股整手，T+1。参考邢不行 `position()` 的 9.7% 经验阈值，预留 ST(5%)、创业板/科创板(20%)。

## Your Job
按 TDD。工作目录：`C:/Users/July Workshop/Desktop/Target/Bubble V0.1`。

## Acceptance
- 信号次日生效测试通过；尾盘/次日开盘两种 timing 均正确。
- 开盘涨停不买、跌停不卖、停牌不成交。
- 全量测试通过。

## Report
写完整报告到 `docs/superpowers/plans/briefs/task-4-report.md`。不生成 commit。
