# Task 2 报告：数据源与缓存 `bubble/sources.py`

日期：2026-12-20
Brief：`docs/superpowers/plans/phase1-briefs/task-2-brief.md`
结论：**DONE**（无阻塞；假设与提示见「Concerns」）

## 1. 实现了什么

新增 `bubble/sources.py`（653 行）与 `tests/test_sources.py`（25 个用例）；未改动任何既有 `bubble/` 模块与 8 个既有测试文件；未引入新依赖；未联网。

### 1.1 接口清单（brief 要求逐项落地）

| 接口 | 实现 |
|---|---|
| `RETRIES` | `= 2`（每个源最多尝试次数，含首次） |
| `SOURCE_COLUMNS` | `list(UNIFIED_COLUMNS) + ["is_st"]`（`UNIFIED_COLUMNS` 取自 `bubble.data`） |
| `ETF_PREFIXES` / `STOCK_PREFIXES` | `("15","16","18","50","51","52","56","58")` / `("00","30","60","68","8","4")` |
| `normalize_code(code)` | `(baostock 代码, akshare 代码)`；正则 `^(?:(sh\|sz)\.?)?(\d{6})$`（`strip` + 小写）；无前缀首字符 5/6/9 → `sh`，其余 → `sz`：`sh600000`/`600000`/`sh.600000` → `("sh.600000","600000")`，`510300` → `("sh.510300","510300")`，`sz000001` → `("sz.000001","000001")`，`159915` → `("sz.159915","159915")`，`900901` → `("sh.900901","900901")`；非 6 位数字 / 非法前缀（含 `xx`、`bj`）→ `ValueError` 点名代码 |
| `fetch_stock_qfq(code, start, end)` | baostock 主、akshare 备（`_fetch_from_sources(..., "stock", "auto")`）；不做覆盖校验（brief 仅对 `fetch_daily` 要求 `validate`） |
| `fetch_etf_qfq(code, start, end)` | 仅 akshare `fund_etf_hist_em(symbol=6位, period="daily", start_date=8位, end_date=8位, adjust="qfq")` |
| `fetch_index_daily(code, start, end)` | 先校验代码显式带 `sh`/`sz` 前缀（无前缀 → `ValueError`，消息含 `sh000001` 示例）；baostock 主、akshare 备 |
| `fetch_daily(code, start, end, *, asset="auto", source="auto", cache_dir=None, refresh=False, validate=True)` | 见 §1.3 |
| `_load_baostock()` / `_load_akshare()` | 惰性 `import`，未在模块导入时加载（有子进程用例验证 `sys.modules` 无两者） |
| `_today()` | `datetime.date.today()`，独立函数便于 monkeypatch 固定 `snapshot_date` |

### 1.2 抓取口径（逐条对应 brief）

- **baostock 股票**：`bs.login()` 检查 `error_code == "0"`（失败 → `RuntimeError("baostock 登录失败：…")`，未登录不 logout）；`query_history_k_data_plus(code="sh.600000", fields="date,open,high,low,close,preclose,volume,amount,tradestatus,isST,pctChg", start_date=ISO, end_date=ISO, frequency="d", adjustflag="2")` 检查 `error_code == "0"`；`while rs.next(): rows.append(rs.get_row_data())`；`try/finally` 保证 `bs.logout()`（登出自身异常被吞掉，不掩盖抓取结果/原始异常）；空行 → `RuntimeError("baostock 返回空结果…")` 视为失败。映射 `preclose→prev_close`、`isST.strip()=="1"→is_st`（bool）；缺 `date/open/high/low/close/preclose/volume/isST` 任一列 → 视为该源失败。
- **akshare 股票**：`stock_zh_a_hist(symbol=6位, period="daily", start_date="YYYYMMDD", end_date="YYYYMMDD", adjust="qfq")`；列映射 `日期/开盘/最高/最低/收盘/成交量`（只取这 6 列，忽略 `成交额/振幅/…`）；按 `date` 稳定排序后 `prev_close = close.shift(1)`（首行 NaN）、`is_st=False`；空结果/缺列 → 该源失败。
- **akshare ETF**：`fund_etf_hist_em(symbol=6位, period="daily", start_date=8位, end_date=8位, adjust="qfq")`，同一映射 + `prev_close = close.shift(1)`、`is_st=False`。
- **baostock 指数**：字段 `date,open,high,low,close,preclose,volume,amount`、`adjustflag="3"`（见 Concerns 1），`preclose→prev_close`、`is_st=False`。
- **akshare 指数**：`stock_zh_index_daily_em(symbol="sh000001")`，取 `date/open/high/low/close/volume`，随后裁剪到 `[start, end]`（见 Concerns 2），区间内无行 → 该源失败（"…无数据"）；`prev_close = close.shift(1)`、`is_st=False`。
- **统一输出** `_finalize(df, *, source, snapshot_date)`：列恰为 `SOURCE_COLUMNS`、索引 `0..n-1`；`date` 与 `snapshot_date` 显式 `datetime64[ns]`；`open/high/low/close/volume/prev_close` 全部 `pd.to_numeric(errors="raise")`；`is_st` 必须为 bool（否则显式 `ValueError`）；`source` 为 `baostock`/`akshare`；`adjust_available=True`。
- **重试与回退** `_fetch_with_fallback`：`source="auto"` 时股票/指数 `[baostock, akshare]`、ETF `[akshare]`；每个源连续尝试 `RETRIES=2` 次；`source="baostock"`/`"akshare"` 只尝试该源；全部失败：`ValueError("所有数据源均失败（<asset> <code> <start> ~ <end>）：baostock（重试 2 次）：<ExcType>: <msg>；akshare（重试 2 次）：…")`，即「最后一次异常」。
- **资产识别**：`asset="auto"` 按 6 位代码前缀判 ETF/股票，其他 → `ValueError` 列出两套前缀并提示「请显式传入 asset（stock / etf / index）」；未知 `asset` → `ValueError` 点名；`asset="index"`（或 `fetch_index_daily`）无显式前缀 → `ValueError`。ETF + `source="baostock"` → `ValueError("ETF 不支持数据源 baostock：etf 可用数据源为 akshare（另可用 auto / cache）")`，且在读缓存之前就报错（不会因为缓存命中而绕过）。
- **日期入参**：接受 `YYYYMMDD` / `YYYY-MM-DD`（另兼容 `date`/`datetime`/`Timestamp` 对象）→ 内部 `datetime.date`；baostock 用 ISO，akshare 用 8 位；非法日期 → `ValueError`（消息含「日期」）；`start > end` → `ValueError`（消息含「区间」，在抓取前抛出）。

### 1.3 `fetch_daily` 流程

```
解析区间 -> 解析代码 -> 资产识别（index 需显式前缀）-> source 合法性（未知源 / 该资产不支持的源）
  -> source == "cache":  refresh=True -> ValueError；cache_dir=None -> ValueError；否则 _read_cache_strict
  -> 有 cache_dir 且非 refresh: _try_read_cache 命中则直接返回
  -> _fetch_from_sources
  -> validate=True: data.validate_coverage(df, start_iso, end_iso)，失败 -> ValueError("数据覆盖校验失败（来源 <source>，<asset> <code>）：<原消息>") 且不写缓存
  -> 有 cache_dir: 覆盖写 CSV（UTF-8，index=False）
```

- **缓存路径**：`Path(cache_dir)/{asset}/{exchange}{digits}.csv`（`stock/sh600000.csv`、`etf/sh510300.csv`、`index/sh000001.csv`）。
- **命中条件**：文件存在 + 列齐全（`SOURCE_COLUMNS`）+ 全量 `date` 通过 `data.validate_coverage`（7 天容差，try/except 探测）+ 按 `[start, end]` 裁剪后仍非空且通过同一探测（封住「缓存落在容差内但请求窗口内无行」的边界，避免返回空表）。文件缺失 / 缺列 / 不可解析 / 数值或布尔列损坏 / 不覆盖 → 一律当作未命中，重抓并覆盖写。
- **命中后按请求区间裁剪**（见 Concerns 3）；`snapshot_date` 保留缓存里的原快照日，不改成今天。
- **`source="cache"`**：只读缓存不触网；文件不存在、空/损坏、缺列、不覆盖、裁剪后无数据 → `ValueError` 点名缓存路径（覆盖不足时含请求区间与缓存实际首末日）；`refresh=True` 与 `cache_dir=None` 同样 `ValueError`。
- **不命中回退**：覆盖校验失败属数据问题，不回退下一个源（brief 只把回退绑定在源异常/空结果上）；`validate=False` 时跳过长区间校验并照常落缓存（pipeline 多取预热用）。

## 2. 测试与结果

`tests/test_sources.py` 共 **25** 个用例，全部离线（`_FakeBaoStock`/`_FakeAkShare` 经 monkeypatch 注入 `_load_baostock` / `_load_akshare`，不可达路径用必抛错 loader 哨兵证明「不触网」）。brief 要求的 10 个用例名逐字包含：

| brief 指定用例 | 验证要点 |
|---|---|
| `test_normalize_code_forms` | `sh600000`/`600000`/`sh.600000`/`510300`/`sz000001`/`sz.000001`/`000001`/`159915`/`sh.000001`/`900901`/带空白大写；非法 `"60000"`、`"6000000"`、`"xx600000"`、`"bj830799"`、`"60000a"`、`""`、`"sh60000"` 全部 `ValueError` 且消息含代码 |
| `test_fetch_stock_qfq_baostock_maps_columns` | 列 = `UNIFIED_COLUMNS + ["is_st"]`、`source=="baostock"`、`adjust_available` 全 True（bool）、`snapshot_date` = 固定 `_today`、`is_st == [False, True, False]`（bool dtype）、`prev_close` 取自 `preclose`（非 shift）、date 为 ns；baostock 查询 kwargs 逐键断言（含 brief 的逐字 fields 字符串与 `adjustflag="2"`）；login/logout 各 1 次；akshare 未被触碰 |
| `test_fetch_stock_qfq_falls_back_to_akshare` | baostock loader 抛错；akshare 返回 `日期/开盘/最高/最低/收盘/成交量`（另带多余中文列）；`source=="akshare"`、`prev_close` 首行 NaN 其余为上一行 `close`、`is_st` 全 False、`adjust_available` 全 True；akshare kwargs 逐键断言（`symbol/period/start_date/end_date/adjust="qfq"`）；baostock 恰尝试 2 次 |
| `test_fetch_stock_qfq_both_fail_names_sources` | 两路都抛错 → `ValueError` 以「所有数据源均失败」开头，同时含 `baostock`、`akshare` 与两路最后异常文本，两路各尝试 2 次 |
| `test_fetch_etf_qfq_uses_fund_etf_hist_em` | 仅调用 `fund_etf_hist_em`（`adjust=="qfq"`、symbol `510300`），列映射/`prev_close` shift/`is_st=False` 正确；`sh510300`、`159915` 归一化 symbol 正确；baostock loader 未被调用 |
| `test_fetch_index_daily_uses_baostock_then_akshare` | baostock 路径：`code="sh.000001"`、ISO 起止、`frequency="d"`、`adjustflag="3"`、fields 含 preclose 且不含 isST、`close` 为指数收盘、`is_st` 全 False；baostock 失败 → `stock_zh_index_daily_em(symbol="sh000001")` 全历史被裁到 `[2024-01-01, 2024-01-31]`、`prev_close` shift；区间内无行 → 两源失败消息含「无数据」与两源名 |
| `test_fetch_daily_asset_inference_and_unknown_raises` | `510300` → ETF（`fund_etf_hist_em`、baostock 零查询）；`600000` → 股票（`sh.600000`、akshare 零调用）；`000001/300750/688981/830799/430047` → 对应 `sz./sh.` 代码；`159915` → ETF；`110000` → `ValueError` 提示 `asset`；`"abcdef"` → `ValueError`；`asset="bond"` → `ValueError` |
| `test_fetch_daily_cache_hit_refresh_and_miss` | `tmp_path` 做 `cache_dir`：首次抓取写 `stock/sh600000.csv`（列 = `SOURCE_COLUMNS`，261 行）；第二次 loader 换必抛错哨兵仍命中（`assert_frame_equal` 与首次一致），`_today` 改 12-25 后 `snapshot_date` 仍为缓存原快照日 12-20；`refresh=True` 走新 fake（close 10.0 → 20.0），缓存文件被覆盖；半段缓存（至 06-28）请求全年 → 未命中重抓并覆盖整段（261 行满年，CSV 末行 `2024-12-31`）；覆盖后的整段缓存对 01-01~06-30 命中且裁剪到 129 行、不联网 |
| `test_fetch_daily_coverage_shortfall_raises` | fake 返回至 `2024-06-28`（早于 `end=2024-12-31` 超 7 天）→ `ValueError` 含请求区间 `2024-01-01`/`2024-12-31`、实际末日 `2024-06-28` 与源名 `baostock`，且不含 `akshare`（未回退）、未写缓存；`validate=False` 不抛、返回全部可得行并写缓存 |
| `test_fetch_daily_source_cache_missing_raises` | `source="cache"`：文件不存在 / `cache_dir=None` / `refresh=True` / 只覆盖半段（消息含请求区间与实际末日）/ 空文件，全部 `ValueError`；全程 loader 零调用 |

另补 15 个用例：`test_module_constants`、`test_loaders_are_lazy`（子进程验证未导入 `baostock`/`akshare`）、`test_baostock_query_error_retries_logs_out_and_falls_back`（查询 error_code≠0 时停 2 次、logout 2 次、回退 akshare）、`test_baostock_login_failure_falls_back_without_logout`（登录失败不发查询、不 logout）、`test_baostock_empty_result_is_failure`（空结果 → 重试 → 回退；两路都空 → 消息含「空结果」）、`test_baostock_logout_error_does_not_mask_result`、`test_retry_succeeds_on_second_attempt`（首次查询失败、第二次成功，不回退 akshare）、`test_fetch_index_daily_requires_explicit_exchange_prefix`（`fetch_index_daily("000001")`、`fetch_daily(..., asset="index")`、`"399001"` 均 `ValueError` 且不触网）、`test_date_inputs_accept_compact_and_iso`（两种格式、baostock 拿 ISO、akshare 拿 8 位、5 种非法日期、起止倒置）、`test_fetch_daily_source_restrictions`（ETF+baostock、`source="akshare"` 不碰 baostock、`source="baostock"` 失败不回退且消息不含 akshare、未知 `source="wind"`）、`test_cache_paths_per_asset`（`stock/sh600000.csv`、`etf/sh510300.csv`、`index/sh000001.csv`；`cache_dir=None` 不落盘）、`test_cache_missing_columns_triggers_refetch`（缺 `is_st` 的旧缓存 → 重抓覆盖；`source="cache"` 下点名 `is_st`）、`test_corrupt_cache_triggers_refetch`（非 CSV 文本 / `close` 非数值 → 未命中重抓；`source="cache"` 报 `ValueError`）、`test_tolerance_covered_cache_with_empty_slice_refetches`、`test_fetch_daily_source_cache_hit_success`（`source="cache"` 只读命中、按请求区间裁剪、`snapshot_date` 保持缓存快照日、`assert_frame_equal` 与在线抓取子集一致）。

结果：

- 聚焦：`python -m pytest -v -W error tests/test_sources.py` → **25 passed in 3.14s**，退出码 0，无警告。
- 全量：`python -m pytest -q -W error tests` → **368 passed in 7.53s**，退出码 0（基线 343 = 331 + 12 breadth，新增 25，恰为 368），无警告、无回归。

### 运行环境说明（重要，供后续任务参考）

本机环境变量同时设置了 `TMPDIR`、`TEMP`、`TMP`，均为 `C:\Users\JULYWO~1\AppData\Local\Temp`；Python `tempfile` 优先读 `TMPDIR`，因此**只设 `TEMP`/`TMP` 不够**：首次尝试时 pytest 仍去清理 `%TEMP%\pytest-of-July Workshop\garbage-*`，被沙箱拦截（用户拒绝了 bulk delete），pytest 在 `pytest_unconfigure` 因 `ResourceWarning: unclosed scandir iterator` + `-W error` 退出异常。把三者都指向工作区内目录后正常：

```
PYTMP="C:/Users/July Workshop/Desktop/Target/Bubble V0.1/.pytest_tmp_task2"
TMPDIR="$PYTMP" TEMP="$PYTMP" TMP="$PYTMP" python -m pytest -q -W error tests
```

临时根落在 `.pytest_tmp_task2/pytest-of-July Workshop`，不再触碰工作区外目录。后续任务运行 pytest 请同时设置 `TMPDIR`。

## 3. TDD 证据

**RED（Step 2）** — 先只写 `tests/test_sources.py`，尚未创建 `bubble/sources.py`：

```
cd C:/Users/July Workshop/Desktop/Target/Bubble V0.1 && TEMP=.../.pytest_tmp_task2 TMP=.../.pytest_tmp_task2 python -m pytest -v -W error tests/test_sources.py
```

退出码 2，输出（`.pytest_tmp_task2/red.log` 关键行）：

```
collecting ... collected 0 items / 1 error
=================================== ERRORS ====================================
___________________ ERROR collecting tests/test_sources.py ____________________
ImportError while importing test module 'C:\Users\July Workshop\Desktop\Target\Bubble V0.1\tests\test_sources.py'.
tests\test_sources.py:14: in <module>
    from bubble import data, sources
E   ImportError: cannot import name 'sources' from 'bubble' (C:\Users\July Workshop\Desktop\Target\Bubble V0.1\bubble\__init__.py)
!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
============================== 1 error in 0.96s ===============================
```

为何是预期失败：brief Step 2 明确 Expected: FAIL（模块不存在）；仅有测试文件时 `from bubble import data, sources` 在收集期即报 `ImportError`，不是断言写错或环境问题。

**实现后第一次运行** — 23 个用例 20 passed / 3 failed；失败全部源于**我的测试数据**：`test_fetch_daily_asset_inference_and_unknown_raises`、`test_fetch_daily_source_restrictions`、`test_cache_paths_per_asset` 用 3 行夹具（2024-01-02~04）却请求到 2024-01-31，新实现的 `validate=True` 正确抛出：

```
ValueError: 数据覆盖校验失败（来源 baostock，stock sh600000）：数据未覆盖请求区间：请求 2024-01-01 ~ 2024-01-31，实际 2024-01-02 ~ 2024-01-04；拒绝静默缩短区间
```

处理：只改测试请求区间为夹具覆盖的 `20240105`（未放宽实现或断言口径），随后 23/23 通过。之后为自审发现的两个边界补了 2 个用例（损坏缓存、容差内但裁剪为空的缓存），共 25 个。

**GREEN（Step 4）**：

```
cd C:/Users/July Workshop/Desktop/Target/Bubble V0.1 && TMPDIR=$PYTMP TEMP=$PYTMP TMP=$PYTMP python -m pytest -v -W error tests/test_sources.py
```

```
collecting ... collected 25 items
tests/test_sources.py::test_normalize_code_forms PASSED                  [  4%]
tests/test_sources.py::test_module_constants PASSED                      [  8%]
tests/test_sources.py::test_loaders_are_lazy PASSED                      [ 12%]
tests/test_sources.py::test_fetch_stock_qfq_baostock_maps_columns PASSED [ 16%]
tests/test_sources.py::test_baostock_query_error_retries_logs_out_and_falls_back PASSED [ 20%]
tests/test_sources.py::test_baostock_login_failure_falls_back_without_logout PASSED [ 24%]
tests/test_sources.py::test_baostock_empty_result_is_failure PASSED      [ 28%]
tests/test_sources.py::test_baostock_logout_error_does_not_mask_result PASSED [ 32%]
tests/test_sources.py::test_retry_succeeds_on_second_attempt PASSED      [ 36%]
tests/test_sources.py::test_fetch_stock_qfq_falls_back_to_akshare PASSED [ 40%]
tests/test_sources.py::test_fetch_stock_qfq_both_fail_names_sources PASSED [ 44%]
tests/test_sources.py::test_fetch_etf_qfq_uses_fund_etf_hist_em PASSED   [ 48%]
tests/test_sources.py::test_fetch_index_daily_uses_baostock_then_akshare PASSED [ 52%]
tests/test_sources.py::test_fetch_index_daily_requires_explicit_exchange_prefix PASSED [ 56%]
tests/test_sources.py::test_date_inputs_accept_compact_and_iso PASSED    [ 60%]
tests/test_sources.py::test_fetch_daily_asset_inference_and_unknown_raises PASSED [ 64%]
tests/test_sources.py::test_fetch_daily_source_restrictions PASSED       [ 68%]
tests/test_sources.py::test_fetch_daily_cache_hit_refresh_and_miss PASSED [ 72%]
tests/test_sources.py::test_cache_paths_per_asset PASSED                 [ 76%]
tests/test_sources.py::test_cache_missing_columns_triggers_refetch PASSED [ 80%]
tests/test_sources.py::test_corrupt_cache_triggers_refetch PASSED        [ 84%]
tests/test_sources.py::test_tolerance_covered_cache_with_empty_slice_refetches PASSED [ 88%]
tests/test_sources.py::test_fetch_daily_coverage_shortfall_raises PASSED [ 92%]
tests/test_sources.py::test_fetch_daily_source_cache_missing_raises PASSED [ 96%]
tests/test_sources.py::test_fetch_daily_source_cache_hit_success PASSED  [100%]
============================= 25 passed in 3.14s ==============================
```

全量（`.pytest_tmp_task2/full.log`）：

```
........................................................................ [ 19%]
........................................................................ [ 39%]
........................................................................ [ 58%]
........................................................................ [ 78%]
........................................................................ [ 97%]
........                                                                 [100%]
368 passed in 7.53s
```

## 4. 文件变更

| 操作 | 路径 |
|---|---|
| 新增 | `bubble/sources.py` |
| 新增 | `tests/test_sources.py` |
| 新增（本报告） | `docs/superpowers/plans/phase1-briefs/task-2-report.md` |
| 临时产物（非源码） | `.pytest_tmp_task2/`（`red.log`/`green.log`/`full.log` 与 pytest 临时根）；`.pytest_cache/` 常规更新 |

工作区非 git 仓库，**无 commit**。`bubble/` 既有 10 个模块与 `tests/` 既有 8 个测试文件 mtime 未变（未改动）；未改 ledger（Step 5 由控制器追加版本记录）。

## 5. 自审（fresh eyes）

- **完整性**：`normalize_code`、`fetch_stock_qfq`、`fetch_etf_qfq`、`fetch_index_daily`、`fetch_daily`、`_load_baostock`、`_load_akshare`、`_today`、`RETRIES`、`SOURCE_COLUMNS` 全部落地；brief 10 个指定用例逐名齐备；规则逐条对照（登录/查询 error_code、逐字 fields、`adjustflag="2"`、`while next()/get_row_data()`、`finally logout`、空结果失败、`preclose→prev_close`、`isST=="1"`、akshare 三接口参数与列映射、`prev_close=close.shift(1)`、`is_st=False`、2 次重试、auto 顺序、仅指定源、ETF+baostock 报错、失败消息点名、前缀识别、指数显式前缀、缓存路径/命中/覆盖/refresh/cache_dir=None/source=cache、validate 与 validate=False、日期两种格式）。
- **质量**：每个源尝试包在独立 lambda 内（循环变量用默认参数绑定）；`finally` 里的 logout 异常被隔离，不会掩盖原始异常或成功结果；`_finalize` 拒绝非 bool 的 `is_st`，缓存读回严格校验布尔列与数值列（损坏即当未命中，`source="cache"` 下显式报错）；缓存读取在「全量覆盖」之外再验「裁剪后仍覆盖且非空」，避免容差边界返回空表；覆盖校验失败的抓取结果不落缓存（不污染已有好缓存）；`source="cache"` 与 `refresh=True`、`cache_dir=None` 矛盾组合显式报错；ETF+baostock 在缓存读取前拦截。
- **纪律**：先写失败测试并确认 RED 再实现；未动既有模块/测试、未加依赖、测试零联网零真实包；`-W error` 无警告；全量 368 绿。
- **自审修正**：删掉 `fetch_daily` 中一处 `if …: pass / else: raise` 的别扭写法改为单一否定判断；补 2 个边界用例（`test_corrupt_cache_triggers_refetch`、`test_tolerance_covered_cache_with_empty_slice_refetches`）并把 3 行超 100 字符的测试断言折行；实现自首次通过后未再放宽任何口径。

## 6. Concerns（供 controller 参考，均不阻塞）

1. **baostock 指数使用独立字段集与 `adjustflag="3"`**：brief 只给了股票的字段串与 `adjustflag="2"`。指数无 `isST/tradestatus`，故 `fetch_index_daily` 的 baostock 分支用 `date,open,high,low,close,preclose,volume,amount` + `adjustflag="3"`（指数不复权），`is_st=False`。若真实 baostock 指数接口行为不同，最坏情况是该分支报错 → 重试 → 自动回退 akshare 指数源，不会中断。真实联网冒烟未做（baostock/akshare 未安装，brief 禁止安装）。
2. **akshare 指数需自行裁剪**：`stock_zh_index_daily_em(symbol=...)` 按 brief 只传 symbol，返回全历史；实现按 `[start, end]` 裁剪（区间内无行视为该源失败），否则 `validate_coverage` 会因全历史恒通过而失去意义，且会把晚于 `end` 的行带出。若后续改为传 `start_date/end_date` 给 akshare，可去掉裁剪。
3. **缓存命中后按 `[start, end]` 裁剪返回**：brief 未规定返回值是否裁剪。实现选择裁剪，理由：与在线抓取「只返回请求区间」一致，且避免缓存里的晚于 `end` 的行（将来数据）进入回测；`snapshot_date` 保留缓存原值不刷新。裁剪后仍用 `validate_coverage` 复核，避免容差内却返回空表。若 controller 期望缓存命中返回整份历史，需调整 `_try_read_cache`/`_read_cache_strict`。
4. **覆盖不足不回退下一个源**：`validate=True` 的区间校验在源选择之后执行，短区间直接 `ValueError`（消息含源名、请求与实际区间），不会因 baostock 返回偏短就改用 akshare。这是按 brief「`validate=True` 时对抓取结果调用 validate_coverage」的字面实现；若希望「短区间也触发回退」，需把校验移入 `_fetch_with_fallback` 的每次尝试内（会改变错误消息与重试语义，故未擅自扩大）。
5. **`source="cache"` 的两个矛盾组合**：`source="cache"` + `refresh=True`、`source="cache"` + `cache_dir=None` 均显式 `ValueError`（brief 未明说；没有静默忽略 `refresh`）。若 Task 8 pipeline 的 CLI 允许 `--data-source cache --refresh`，需要在该层先拦截或接受此报错（`main` 捕获 `ValueError` 打印 `错误：…` 返回 2）。
6. **数值列严格 `to_numeric(errors="raise")` + 不剔除停牌行**：按 brief 对 `open/high/low/close/volume/prev_close` 全部严格转数值；baostock 的 `tradestatus="0"`（停牌）行未剔除（brief 未要求）。若真实 baostock 在停牌日把某些数值字段返回空字符串 `""`，该源会判失败并重试后回退 akshare（会产生真实抓取时的日志/行为差异，但不静默）；真实数据表现待联网冒烟确认。
7. **未做真实联网冒烟**：baostock/akshare 未安装，全部用 fake 验证；真实调用签名（`bs.login()`/`query_history_k_data_plus`/`bs.logout()`、akshare 三接口与列名）按官方文档与 brief 编写。冒烟命令见计划「可选真实联网冒烟」，需用户同意安装后执行。
8. **`datetime64[ns]`**：pandas 3.1.2 下 `pd.to_datetime` / `pd.Timestamp` 默认分别产出 `us` / `s`，实现显式转 `datetime64[ns]`（与 `breadth.py` 一致，并让「在线抓取」与「缓存读回」`assert_frame_equal` 完全一致）；brief 只要求「`date` 为 datetime」，如需与 `bubble/data.py` 的 `us` 对齐可去掉 `.astype(...)`。
9. **`normalize_code` 仅接受 `sh`/`sz` 前缀**（`bj`、`xx` 均 `ValueError`，按 brief「非法前缀」）；无前缀 `9` 开头按 brief 归 `sh`（如 `900901` B 股），`8`/`4` 开头归 `sz`（因此 `asset="auto"` 时 `830799`/`430047` 被识别为深市股票，与 brief 的股票前缀表一致）。
10. **测试临时目录**：`.pytest_tmp_task2/` 残留在工作区根（内含日志与 pytest 临时根），非源码，可按需清理；后续任务跑 pytest 必须同时覆盖 `TMPDIR`（见 §2 运行环境说明）。
