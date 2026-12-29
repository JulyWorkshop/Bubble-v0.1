# Task 2: 前复权价格与基准日

## Task Description
实现 `bubble/adjust.py` 与 `tests/test_adjust.py`。函数 `build_qfq_prices(df) -> DataFrame`，产出 `open_qfq, high_qfq, low_qfq, close_qfq, qfq_base_date`。

## Context
用户所有 stage 基于前复权。akshare `adjust="qfq"` 已返回前复权价时直接使用并记录基准日；若只有原始数据与 `涨跌幅`，则按邢不行 `cal_fuquan_price` 的 `fuquan_type='前复权'` 逻辑（以最后一行作基准）反推。本地 CSV 无复权字段，不参与本任务。

## Your Job
按 TDD。工作目录：`C:/Users/July Workshop/Desktop/Target/Bubble V0.1`。

## Acceptance
- 构造含除权跳空的模拟日线，前复权以最后一行收盘价为基准，历史价向下调整。
- `qfq_base_date` 写入元数据；报告写明数据快照日期与基准日。
- 全量测试通过。

## Report
写完整报告到 `docs/superpowers/plans/briefs/task-2-report.md`。不生成 commit。
