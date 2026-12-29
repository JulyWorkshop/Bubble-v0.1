# Task 2: 数据源与缓存 `bubble/sources.py`

（来自计划：docs/superpowers/plans/2026-12-20-bubble-阶段1-闭环验证.md）


**Files:**
- Create: `bubble/sources.py`
- Test: `tests/test_sources.py`

**Interfaces:**
- Consumes: `bubble.data.UNIFIED_COLUMNS`、`bubble.data.validate_coverage`
- Produces（返回列统一为 `UNIFIED_COLUMNS + ["is_st"]`，`date` 为 datetime，`adjust_available=True`，`source` ∈ `baostock`/`akshare`，`snapshot_date` 为抓取当天）：
  - `normalize_code(code: str) -> tuple[str, str]` → `(baostock_code, akshare_symbol)`，如 `"sh600000"`/`"600000"`/`"sh.600000"` → `("sh.600000", "600000")`；`"510300"` → `("sh.510300", "510300")`；无前缀按首字符 `5/6/9` → `sh`，其余 → `sz`；非 6 位数字或非法前缀 → `ValueError`
  - `fetch_stock_qfq(code, start, end) -> pd.DataFrame`（baostock 主、akshare 备）
  - `fetch_etf_qfq(code, start, end) -> pd.DataFrame`（akshare `fund_etf_hist_em(adjust="qfq")`）
  - `fetch_index_daily(code, start, end) -> pd.DataFrame`（baostock 主、akshare 备；`close` 为指数收盘）
  - `fetch_daily(code, start, end, *, asset="auto", source="auto", cache_dir=None, refresh=False, validate=True) -> pd.DataFrame`
  - Lazy loaders `_load_baostock()` / `_load_akshare()`、`_today()`（测试可 monkeypatch，不需真装包）
  - 错误消息含尝试过的源名与原因

规则：
- **baostock 股票抓取**：`bs.login()` 检查 `error_code == "0"`；`bs.query_history_k_data_plus(code=baostock_code, fields="date,open,high,low,close,preclose,volume,amount,tradestatus,isST,pctChg", start_date=ISO, end_date=ISO, frequency="d", adjustflag="2")` 检查 `error_code == "0"`；循环 `rs.next()`/`rs.get_row_data()`；`finally: bs.logout()`。映射 `preclose→prev_close`、`isST=="1"→is_st`；空结果视为失败。
- **akshare 股票抓取**：`stock_zh_a_hist(symbol=ak_symbol, period="daily", start_date=8位, end_date=8位, adjust="qfq")`，列映射 `日期/开盘/最高/最低/收盘/成交量`，`prev_close = close.shift(1)`，`is_st=False`。
- **akshare ETF 抓取**：`fund_etf_hist_em(symbol=ak_symbol, period="daily", start_date=8位, end_date=8位, adjust="qfq")`，同样列映射 + `prev_close = close.shift(1)`、`is_st=False`。
- **akshare 指数抓取**：`stock_zh_index_daily_em(symbol=f"{exchange}{digits}")`，列 `date/open/high/low/close/volume`，`prev_close = close.shift(1)`、`is_st=False`。
- **重试与回退**：每个源最多尝试 `RETRIES = 2` 次；`source="auto"` 股票/指数用 `[baostock, akshare]`，ETF 用 `[akshare]`；`source="baostock"`/`"akshare"` 只用该源（ETF + baostock → `ValueError` 明说不支持）；全部失败 → `ValueError("所有数据源均失败：...")` 列出每个源名与最后一次异常。
- **资产识别**：`asset="auto"` 时 6 位代码以 `15/16/18/50/51/52/56/58` 开头 → `etf`；以 `00/30/60/68/8/4` 开头 → `stock`；其他 → `ValueError` 提示显式传 `asset`；`asset="index"` 只用于指数，且指数代码**必须带 `sh`/`sz` 前缀**（如 `sh000001`），无前缀 → `ValueError`（避免 `000001` 被误判为深市股票）。
- **缓存**：路径 `Path(cache_dir)/{asset}/{-exchange}{digits}.csv`（如 `data/cache/stock/sh600000.csv`、`data/cache/index/sh000001.csv`）；命中条件 = 文件存在且 `date` 覆盖 `[start, end]`（复用 `validate_coverage` 的 7 天容差，内部用 try/except 探测）且列齐全；不命中/缺列 → 重新抓取并覆盖写；`refresh=True` 跳过读缓存直接重抓；`cache_dir=None` 不读写缓存；`source="cache"` 只读缓存，缺/不覆盖 → `ValueError`。
- **覆盖校验**：`validate=True` 时对抓取结果调用 `data.validate_coverage(df, start, end)`，短区间抛 `ValueError`（消息含请求与实际区间，可附源名）；`validate=False` 跳过（pipeline 用来多取预热后自行按请求区间校验）。

- [ ] **Step 1: 写失败测试** — `tests/test_sources.py`（全部用 monkeypatch fake 的 `bs`/`ak` 对象，不联网）：
  - `test_normalize_code_forms`：`sh600000` / `600000` / `sh.600000` / `510300` / `sz000001` / 非法 `"60000"`、`"xx600000"`。
  - `test_fetch_stock_qfq_baostock_maps_columns`：fake `bs` 返回带 `isST="1"` 的行；断言输出列 = `UNIFIED_COLUMNS + ["is_st"]`、`source=="baostock"`、`adjust_available` 全 True、`snapshot_date` 等于固定 `_today`、`is_st` bool。
  - `test_fetch_stock_qfq_falls_back_to_akshare`：fake baostock 抛错，fake akshare 返回 `日期/开盘/最高/最低/收盘/成交量`；断言 `source=="akshare"`、`prev_close` 为上一行 `close`。
  - `test_fetch_stock_qfq_both_fail_names_sources`：两路都抛错 → `ValueError` 消息同时含 `baostock` 与 `akshare`。
  - `test_fetch_etf_qfq_uses_fund_etf_hist_em`：断言调用 `fund_etf_hist_em` 且 `adjust=="qfq"`、列映射正确。
  - `test_fetch_index_daily_uses_baostock_then_akshare`。
  - `test_fetch_daily_asset_inference_and_unknown_raises`：`510300` → ETF 分支、`600000` → 股票分支、`"abcdef"` 且 `asset="auto"` → `ValueError`。
  - `test_fetch_daily_cache_hit_refresh_and_miss`：`tmp_path` 做 `cache_dir`；首次抓取写 CSV；第二次把 `_load_baostock` 换成会抛错的 fake 仍能命中缓存；`refresh=True` 时改走在线 fake；缓存只覆盖半段时触发重抓覆盖。
  - `test_fetch_daily_coverage_shortfall_raises`：fake 返回截止早于 `end` 超 7 天 → `ValueError`；`validate=False` 不抛。
  - `test_fetch_daily_source_cache_missing_raises`。
- [ ] **Step 2: 运行测试确认失败** — `python -m pytest -v -W error tests/test_sources.py`，Expected: FAIL（模块不存在）。
- [ ] **Step 3: 实现 `bubble/sources.py`** — 按上述规则；日期入参接受 `YYYYMMDD` 或 `YYYY-MM-DD`，统一转 ISO；`_finalize` 风格独立小函数统一列顺序、dtype、`source/snapshot_date/adjust_available/is_st`；所有 pandas 数值列 `pd.to_numeric(errors="raise")`。
- [ ] **Step 4: 运行测试确认通过** — `python -m pytest -v -W error tests/test_sources.py` → PASS；全量 `python -m pytest -q -W error tests/` 331+ 全绿无警告。
- [ ] **Step 5: 记录版本**。
