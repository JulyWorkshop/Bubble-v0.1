# Task 2 报告：前复权价格与基准日

## 状态

DONE。无 commit（非 git 仓库）。

## 实现摘要

新增 `bubble/adjust.py`，提供 `build_qfq_prices(df) -> DataFrame`，产出
`open_qfq, high_qfq, low_qfq, close_qfq, qfq_base_date`，并把
`qfq_base_date`（基准日）与 `snapshot_date`（数据快照日期）写入 `DataFrame.attrs`。

两条路径：

1. `adjust_available=True`（akshare `adjust="qfq"` 已返回前复权价）：直接使用原始
   `open/high/low/close` 作为 `*_qfq`，不重复换算。
2. `adjust_available=False`：按邢不行 `cal_fuquan_price(fuquan_type='前复权')` 逻辑反推——
   `复权因子 = (close / prev_close).cumprod()`（或缺失 `prev_close` 时用
   `1 + 涨跌幅/100`），`C = 最后一行 close / 最后一行因子`，
   `close_qfq = 因子 * C`，开/高/低按 `原始价 / 原始 close` 同比例缩放。
   最后一行作基准，价格不变；历史价向下调整。

`source='local'` 的本地 CSV 无复权字段，直接 `ValueError` 拒绝，从不对其推导前复权。

### 关键口径

- **数据快照日期**：`2026-12-20`（`bubble/data.py` 的 `_today()`，测试固定为 2026-12-20），
  写入 `attrs["snapshot_date"]`。
- **前复权基准日**：数据集最后一个交易日。模拟除权用例中为 `2024-01-05`；
  实盘为抓取窗口内最新交易日。写入列 `qfq_base_date` 与 `attrs["qfq_base_date"]`。

## TDD 证据

### RED（先写测试、确认预期失败）

命令：

```
python -m pytest tests/test_adjust.py -q
```

输出（节选）：

```
=================================== ERRORS ====================================
____________________ ERROR collecting tests/test_adjust.py ____________________
E   ImportError: cannot import name 'adjust' from 'bubble' (...)
ERROR tests/test_adjust.py
!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 0.76s
```

为何是预期失败：测试先落地，`bubble/adjust.py` 尚未实现，故导入失败；这正是 RED 阶段要证明的
“测试能捕获缺失实现”。

### GREEN（最小实现后）

命令：

```
python -m pytest tests/test_adjust.py -q
```

输出：

```
......                                                                   [100%]
6 passed in 0.53s
```

### 全量测试（实现完成后仅跑一次）

命令：

```
python -m pytest -q
```

输出：

```
.............                                                            [100%]
13 passed in 2.84s
```

（原有 `tests/test_data.py` 7 项 + 新增 `tests/test_adjust.py` 6 项。）

## 变更文件

- `bubble/adjust.py`（新增）：`build_qfq_prices` 及两个私有辅助函数。
- `tests/test_adjust.py`（新增）：6 项离线单测。
- `docs/superpowers/plans/briefs/task-2-report.md`（本报告）。
- 未修改 `bubble/data.py`；无 commit。

## 自审

- **完整性**：验收点全覆盖——除权跳空模拟、末行作基准、历史价下移、基准日写入元数据、
  快照日期记录、全量测试通过；下游所需的 5 个字段均产出。akshare 直用、`涨跌幅` 反推、
  本地 CSV 拒绝三条路径均有测试。
- **质量**：与 `bubble/data.py` 风格一致（docstring、`from __future__ import annotations`、
  类型标注）； faithfully 复现邢不行公式；docstring 明确 `prev_close` 必须是交易所调整后
  的前收盘价而非 `close.shift(1)`；返回新对象不修改入参。
- **纪律**：严格 TDD（RED 确认 → 最小实现 → GREEN → 全量一次）；所有文件仅在工作区内；
  无外部发布/提交操作。
- **测试**：6 项聚焦测试 + 全量 13 项通过；额外用 `python -W error` 验证无警告，
  元数据与列 dtype 正确。

## 关注点 / 风险

1. `prev_close` 必须是已按分红送转调整的前收盘价；若调用方误用 `close.shift(1)`，
   因子无法修复除权跳空。已在 docstring 标注，但依赖上游数据质量。
2. `涨跌幅` 回退路径默认首行缺失填 0，首日基准因子为 1；对首日真实涨跌不敏感，
   对长历史序列影响可忽略。
3. 前复权价随最新交易日变化，基准日变更时历史 `*_qfq` 需整体重算；本报告仅为口径与
   单测记录，未接入真实 akshare 抓取（测试全程离线）。

---

## Round 1/5 复核修复报告

### 对应 finding（Important）

`adjust.py` 反推路径在真实链路不可达：`bubble/data.py` 无 `涨跌幅` 列；本地源被拒绝；
唯一非本地源用 `close.shift(1)` 作 prev_close 且 `adjust_available=True` 走直用分支。
核心反推逻辑仅靠合成测试覆盖；未来接入原始数据若 prev_close 未做交易所调整，会静默出错。

### 采用方案（等价于 preferred minimal fix）

选用“标注 + 数据证据守护”，未改动函数签名 `build_qfq_prices(df) -> DataFrame`：

1. 在 `bubble/adjust.py` 模块 docstring 明确标注：当前真实链路只有 qfq 直用与本地 CSV 拒绝两条，
   反推路径**目前仅由合成测试覆盖，属预留/测试专用**；并说明接入原始数据前必须通过守护。
2. 新增 `_has_adjustment_evidence()`：判断 `prev_close` 是否至少有一行 ≠ `close.shift(1)`
   （容差 1e-8），即是否含交易所调整证据。
3. 新增 `_guard_reverse_derivation()`：无 `涨跌幅` 且 `prev_close` 仅为 `close.shift(1)`（或缺失）
   时抛 `ValueError`，杜绝静默错误 qfq；有 `涨跌幅` 则允许显式反推。
4. 在反推分支入口调用守护，并更新 `Raises` 文档；`build_qfq_prices` 签名与直用分支行为不变。

未选“新增 `allow_reverse` 显式布尔参数”方案：那会改变 brief 指定签名并要求改所有既有测试调用；
数据证据守护已能直接阻断 review 指出的静默错误场景，改动更小且不破坏下游接口。

### 变更文件

- `bubble/adjust.py`：docstring 标注测试专用；新增 2 个守护函数；反推分支加守护；更新 Raises 文档。
- `tests/test_adjust.py`：新增 2 项测试（8 项，原 6 项保持通过）。

### 覆盖测试名

- `test_build_qfq_prices_rejects_unadjusted_prev_close_without_pct`（守护拒绝未调整 prev_close）
- `test_build_qfq_prices_real_pipeline_uses_direct_path_with_shifted_prev_close`（真实链路 shift prev_close + adjust=True 走直用）
- 原有 6 项：`test_build_qfq_prices_adjusts_historical_prices_downward`、
  `test_build_qfq_prices_records_base_date_and_snapshot`、
  `test_build_qfq_prices_uses_akshare_qfq_directly`、
  `test_build_qfq_prices_from_pct_change_when_prev_close_missing`、
  `test_build_qfq_prices_rejects_local_csv`、
  `test_build_qfq_prices_does_not_mutate_input`

### 命令与输出

命令：

```
python -m pytest -v -W error C:/Users/July Workshop/Desktop/Target/Bubble V0.1/tests/test_adjust.py
```

输出：

```
collected 8 items
tests/test_adjust.py::test_build_qfq_prices_adjusts_historical_prices_downward PASSED [ 12%]
tests/test_adjust.py::test_build_qfq_prices_records_base_date_and_snapshot PASSED [ 25%]
tests/test_adjust.py::test_build_qfq_prices_uses_akshare_qfq_directly PASSED       [ 37%]
tests/test_adjust.py::test_build_qfq_prices_from_pct_change_when_prev_close_missing PASSED [ 50%]
tests/test_adjust.py::test_build_qfq_prices_rejects_local_csv PASSED               [ 62%]
tests/test_adjust.py::test_build_qfq_prices_rejects_unadjusted_prev_close_without_pct PASSED [ 75%]
tests/test_adjust.py::test_build_qfq_prices_real_pipeline_uses_direct_path_with_shifted_prev_close PASSED [ 87%]
tests/test_adjust.py::test_build_qfq_prices_does_not_mutate_input PASSED           [100%]
============================== 8 passed in 0.61s ==============================
```

输出洁净：`-W error` 下无警告、无 stderr。

附加全量复核：`python -m pytest -q -W error` → `15 passed in 2.84s`。

### 修复后关注点

数据证据守护较保守：若未来原始数据源在无任何分红送转的短窗口内恰好 `prev_close == close.shift(1)`
且无 `涨跌幅`，会被拒绝（此时本可安全反推）。这是“宁可显式报错也不静默出错”的有意取舍；
接入真实原始数据源时建议同时提供 `涨跌幅` 或交易所公布的前收盘价。
