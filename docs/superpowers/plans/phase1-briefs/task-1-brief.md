# Task 1: 历史广度表 `bubble/breadth.py`

（来自计划：docs/superpowers/plans/2026-12-20-bubble-阶段1-闭环验证.md）


**Files:**
- Create: `bubble/breadth.py`
- Test: `tests/test_breadth.py`

**Interfaces:**
- Consumes: 本地 `stock data/*.csv`（列 `交易日期`、`收盘价`、`前收盘价`、`成交量`，GB18030/UTF-8-sig）
- Produces:
  - `BREADTH_COLUMNS = ("date", "up_count", "limit_down_count", "total")`
  - `LIMIT_DOWN_THRESHOLDS = {"main": 0.097, "创业板": 0.20, "科创板": 0.20}`
  - `build_breadth(data_dir: str | Path, out_path: str | Path | None = None) -> pd.DataFrame`
  - `load_breadth(path: str | Path | None = None) -> pd.DataFrame`
  - CLI：`python -m bubble.breadth build --data-dir "stock data" --out data/derived/breadth.csv`
  - 默认路径：`PROJECT_ROOT = Path(__file__).resolve().parent.parent`；`DEFAULT_OUT_PATH = PROJECT_ROOT / "data" / "derived" / "breadth.csv"`；`out_path=None` 时写默认路径

口径（逐字来自 spec §9.2）：
- `date` 为 `datetime64[ns]`；输出按 `date` 升序，列恰为 `BREADTH_COLUMNS`。
- 每个 CSV 从文件名取 6 位代码（`sh600000.csv` → `600000`，`sz000150.csv` → `000150`）；阈值：代码以 `30` 或 `68` 开头 → 0.20，否则 0.097。
- `成交量 <= 0` 或 NaN 视为停牌：该行不计入任何计数与 `total`。
- `up_count`：`close > prev_close` 的家数（含 ST）。
- `limit_down_count`：`close <= prev_close * (1 - 阈值)` 的家数（用阈值近似排除 ST：主板 ST 的 -5% 达不到 9.7% 阈值，自然不计）。
- `total`：当日有成交（`成交量 > 0`）的股票数。
- 某文件缺所需列 → `ValueError` 点名文件与缺失列；`data_dir` 不存在/无 CSV → `ValueError` 点名路径。

- [ ] **Step 1: 写失败测试** — `tests/test_breadth.py`：
  - `test_build_aggregates_counts_per_date`：在 `tmp_path` 写 5 个 GB18030 迷你 CSV（`sh600000.csv` 主板上证涨 +10%、`sh600001.csv` 主板跌 -5% 模拟 ST、`sh600002.csv` 主板跌 -10%、`sz300001.csv` 创业板跌 -20%、`sz300002.csv` 创业板跌 -10.5% 但未及 20%）+ 一个停牌行（`sz000001.csv` 当日 `成交量=0`）与两日数据；断言某日 `up_count == 1`、`limit_down_count == 2`（sh600002 与 sz300001）、`total == 5`（停牌剔除），且结果列恰为 `BREADTH_COLUMNS`、日期索引升序。
  - `test_build_writes_csv_and_load_roundtrip`：`build_breadth(tmp_path, out)` 写出 CSV，`load_breadth(out)` 与原 DataFrame `equals`；`load_breadth` 缺列时 `ValueError`。
  - `test_build_missing_or_empty_dir_raises`：不存在目录与空目录均 `ValueError`，消息含路径。
  - `test_missing_required_column_raises`：写一个缺 `前收盘价` 的 CSV → `ValueError` 消息含文件名与列名。
  - `test_cli_build_returns_zero_and_writes_output`：`main(["build", "--data-dir", str(tmp_path), "--out", str(out)]) == 0` 且文件存在。
- [ ] **Step 2: 运行测试确认失败** — `python -m pytest -v -W error tests/test_breadth.py`，Expected: FAIL（模块 `bubble.breadth` 不存在）。
- [ ] **Step 3: 实现 `bubble/breadth.py`** — 读取：`pd.read_csv(path, encoding=..., usecols=["交易日期","收盘价","前收盘价","成交量"])` 按 `utf-8-sig` → `gb18030` 回退；映射为 `date/close/prev_close/volume`；`pd.to_numeric(..., errors="raise")`；逐文件按日聚合后按 `date` `groupby().sum()`；`build_breadth` 写 CSV（`to_csv(index=False)`，父目录 `mkdir(parents=True, exist_ok=True)`）并返回 DataFrame；`load_breadth` 读 CSV、校验列、转日期并排序；`main(argv=None) -> int` 用 argparse 子命令 `build`，异常打印到 stderr 返回 2。
- [ ] **Step 4: 运行测试确认通过** — `python -m pytest -v -W error tests/test_breadth.py`，Expected: PASS 且无警告；再跑全量 `python -m pytest -q -W error tests/` 确认 331 既有仍绿。
- [ ] **Step 5: 记录版本** — 控制器在 ledger 追加 Task 1 完成记录（文件清单、测试命令与结果）。
