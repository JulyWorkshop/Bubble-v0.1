# Task 3: Stage 规则配置

## Task Description
实现 `bubble/stage.py` 与 `tests/test_stage.py`。`StageConfig` 含 `entry_timing, exit_timing, open_condition, buy_condition, stop_loss, close_condition, take_profit`。

## Context
成交时点由每个 stage 自己配：`entry_timing` / `exit_timing` 枚举仅 `尾盘`、`次日开盘`。尾盘模式要求信号在收盘前可确定；若信号依赖当日收盘价，则按次日开盘成交（这是风控规则，须在配置校验中体现或文档说明）。

## Your Job
按 TDD。工作目录：`C:/Users/July Workshop/Desktop/Target/Bubble V0.1`。

## Acceptance
- 解析含 `entry_timing='尾盘'`、`exit_timing='次日开盘'` 的 JSON 配置。
- 非法 timing 值报错；缺必填字段报错。
- 全量测试通过。

## Report
写完整报告到 `docs/superpowers/plans/briefs/task-3-report.md`。不生成 commit。
