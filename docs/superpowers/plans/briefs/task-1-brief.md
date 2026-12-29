# Task 1: 数据读取与标准化

## Task Description
实现 `bubble/data.py` 与 `tests/test_data.py`。读取本地 `stock data/*.csv`（5368 个，表头一致，UTF-8-sig），并用 akshare `stock_zh_a_hist(..., adjust="qfq")` 获取前复权日线。输出统一列：`date, open, high, low, close, volume, prev_close, source, snapshot_date, adjust_available`。

## Context
这是回测引擎的入口层。本地 CSV 有 `1430收盘` 等盘中快照，但**无 `涨跌幅`/`adjust_price_f`**，因此 `adjust_available=False`，只用于尾盘信号；前复权价格必须来自 akshare。

## Your Job
按 TDD：先写失败测试 → 运行确认失败 → 实现 → 运行通过。工作目录：`C:/Users/July Workshop/Desktop/Target/Bubble V0.1`。

## Acceptance
- `load_local_csv(code)` 能读取指定 CSV，日期解析为 datetime，`source='local'`。
- `fetch_qfq(code, start, end)` 返回统一列，写入 `snapshot_date`（数据抓取日期）。
- 全量测试通过，输出无警告。

## Report
写完整报告到 `docs/superpowers/plans/briefs/task-1-report.md`，最终回复只给状态、测试摘要、报告路径。工作区非 git，不生成 commit；用文件快照作为版本记录。
