# Task 1 实现报告：数据读取与标准化

日期：2026-12-20
状态：DONE_WITH_CONCERNS
工作区：`C:/Users/July Workshop/Desktop/Target/Bubble V0.1`（非 git，无 commit）

## 一、实现了什么

### 1. `bubble/data.py`（入口层）
- `UNIFIED_COLUMNS`（`bubble/data.py:22`）：严格按 brief 的 10 列
  `date, open, high, low, close, volume, prev_close, source, snapshot_date, adjust_available`。
- `load_local_csv(code)`（`bubble/data.py:99`）：
  - 从 `stock data/<code>.csv` 读取，日期解析为 `datetime64[ns]`；
  - `source='local'`、`adjust_available=False`（本地 CSV 无 `涨跌幅`/`adjust_price_f`，只用于尾盘信号，不用于前复权定价）；
  - `snapshot_date` 取文件修改日期（本地无抓取动作，以文件时间作为快照日期）；
  - 列名映射 `交易日期/开盘价/最高价/最低价/收盘价/前收盘价/成交量` → 统一列；
  - 用 `usecols` 只读所需列，避免无关列干扰。
- `fetch_qfq(code, start, end)`（`bubble/data.py:108`）：
  - 调用 `akshare.stock_zh_a_hist(symbol=..., period='daily', start_date=..., end_date=..., adjust='qfq')`；
  - `prev_close` 由 `close.shift(1)` 派生（akshare 不返回昨收）；
  - `source='akshare'`、`adjust_available=True`、`snapshot_date` 为抓取当天（经 `_today()` 抽出，便于测试固定日期）；
  - `sh/sz/bj` 前缀会被剥离成 akshare 需要的 6 位代码（`_to_akshare_symbol`，`bubble/data.py:63`）。
- 惰性导入：`_import_akshare()`（`bubble/data.py:56`）内才 `import akshare`，`import bubble.data` 不加载 akshare；测试可 monkeypatch 该函数注入假实现，全程离线。
- 编码兼容：`_read_local_csv()`（`bubble/data.py:87`）按 `utf-8-sig` → `gb18030` 回退解码。

### 2. `bubble/__init__.py`
包声明，使 `from bubble import data` 可用。

### 3. `tests/test_data.py`（7 个测试，全部离线）
覆盖：真实 CSV 读取与列/值/dtype、UTF-8-sig 读取、GBK 回退、qfq 统一列与 `snapshot_date`、akshare 调用参数含 `adjust='qfq'`、惰性导入（子进程校验 `sys.modules`）、无警告。

## 二、TDD 证据

### RED（写测试后、实现前）
命令：
```
python -m pytest tests/test_data.py -v
```
输出（关键片段）：
```
collecting ... collected 0 items / 1 error
tests\test_data.py:14: in <module>
    from bubble import data
E   ImportError: cannot import name 'data' from 'bubble' (unknown location)
!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
```
为什么是预期失败：此时 `tests/test_data.py` 已写好，但 `bubble/data.py` 尚未创建，测试模块在收集阶段即因找不到 `data` 而失败。这是 TDD 的 RED 状态。

### GREEN（实现后）
命令：
```
python -m pytest tests/test_data.py -v
```
输出：
```
collected 7 items
test_load_local_csv_real_file PASSED                 [ 14%]
test_load_local_csv_reads_utf8sig PASSED             [ 28%]
test_load_local_csv_falls_back_to_gbk PASSED         [ 42%]
test_fetch_qfq_unified_columns PASSED                [ 57%]
test_fetch_qfq_calls_akshare_with_qfq PASSED         [ 71%]
test_akshare_is_lazily_imported PASSED                [ 85%]
test_no_warnings PASSED                              [100%]
============================== 7 passed in 1.86s ==============================
```

### 全量套件（最终，警告视为错误）
命令：
```
python -m pytest -v -W error
```
输出：
```
collected 7 items
... 7 passed ...
============================== 7 passed in 2.95s ==============================
```
`-W error` 下仍全绿，证明"输出无警告"验收项通过；测试内另有 `test_no_warnings` 用 `catch_warnings` 显式断言。

## 三、改动文件

| 文件 | 说明 |
| --- | --- |
| `bubble/__init__.py` | 新增，包声明 |
| `bubble/data.py` | 新增，两个入口函数与统一列 |
| `tests/test_data.py` | 新增，7 个离线测试 |
| `docs/superpowers/plans/briefs/task-1-report.md` | 本报告 |
| `docs/superpowers/plans/briefs/snapshots/task-1/data.py.snapshot` | 文件快照（版本记录） |
| `docs/superpowers/plans/briefs/snapshots/task-1/test_data.py.snapshot` | 文件快照（版本记录） |

快照用 `.snapshot` 后缀，避免被 pytest 当作 `test_*.py` 重复收集。非 git 工作区，未生成任何 commit。

## 四、自检发现与修正

1. **编码与 brief 不符（重要）**：首次 GREEN 运行时真实 CSV 抛 `UnicodeDecodeError: 'utf-8' codec can't decode byte 0xb9`。字节 `b9 c9 c6 b1 b4 fa c2 eb` 是 GBK 的"股票代码"，说明 `stock data/*.csv` 实际是 GBK 而非 brief 所说的 UTF-8-sig。已加 `utf-8-sig → gb18030` 回退，并补 `test_load_local_csv_falls_back_to_gbk` 固化该行为；两种编码均有测试覆盖。
2. **helper 命名不准**：原 `_read_local_head` 实际读取整个 CSV，重命名为 `_read_local_csv`。
3. **异常路径写法粗糙**：原 `raise last_error  # type: ignore[misc]` 依赖 Optional 类型断言，改为直接抛出带文件名与已尝试编码的 `UnicodeDecodeError`，去掉 `type: ignore`。
4. **列顺序**：`_finalize` 统一用 `loc[:, UNIFIED_COLUMNS]` 保证下游（Task2 `build_qfq_prices`）拿到的列顺序稳定。
5. **惰性导入可测性**：用子进程校验 `import bubble.data` 后 `'akshare' not in sys.modules`，避免"假注入成功但真实导入仍 eager"的漏测。
6. **无警告**：`_finalize` 先 `copy()` 再赋值，规避 `SettingWithCopy`；`pd.read_csv` 用 `usecols` 避免无关列 dtype 告警。

## 五、 Concerns / 需上层知悉

1. **brief 与真实数据的编码假设冲突**：brief 写 UTF-8-sig，实际 5368 个 CSV 是 GBK。本实现兼容两者，但建议更新 brief/设计文档的事实描述。对下游无影响（ledger 已裁定 Task2 不消费本地 CSV）。
2. **unified columns 数量不一致**：计划文档 `docs/superpowers/plans/2026-12-20-bubble-回测引擎.md:42` 只列 9 列（缺 `adjust_available`），brief 明确列 10 列。按 brief（题目要求"exact values to use verbatim"）实现为 10 列。
3. **akshare 未安装、真实接口未验证**：环境无 akshare；测试用假实现，因此 `adjust='qfq'` 的调用与列名映射按 akshare 标准 API 编写，未做真实联网抓取。若目标 akshare 版本列名不同，需调整 `_AKSHARE_COLUMN_MAP`。
4. **`prev_close` 口径**：qfq 数据的昨收由前复权收盘价 `shift(1)` 派生，首行为 `NaN`；akshare 不直接提供昨收字段。
5. **本地 `snapshot_date` 语义**：取文件 mtime（文件快照日期），非"抓取日期"；brief 只对 `fetch_qfq` 要求抓取日期。
6. **`start`/`end` 原样透传**：按 akshare 的 `YYYYMMDD` 字符串约定传入，未做 `YYYY-MM-DD` 归一化。
7. **依赖安装**：为运行测试，用 pip 安装了 `pandas 3.1.2`、`pytest 9.2.0`（环境原有 `numpy 2.5.5`）。测试本身不联网。
