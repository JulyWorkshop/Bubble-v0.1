# Task 8: 编排入口 `bubble/pipeline.py` 与端到端验收

（来自计划：docs/superpowers/plans/2026-12-20-bubble-阶段1-闭环验证.md）


**Files:**
- Create: `bubble/pipeline.py`
- Test: `tests/test_pipeline.py`

**Interfaces:**
- Consumes: `sources.fetch_daily`、`advance/adjust.build_qfq_prices`、`breadth.load_breadth`、`signal.load_signal_spec` / `evaluate_signals`、`formula.load_formula` / `to_stage_fields` / `validate_calibration`、`engine.run_backtest` / `LIMIT_THRESHOLDS`、`cost.make_cost_hook` / `DEFAULT_PARAMS`、`classify.summarize_stage`、`report.ReportMeta` / `export_backtest`、`data.validate_coverage`、`main._infer_board`
- Produces:
  - CLI：`python -m bubble.pipeline <code> --signal-spec PATH --start YYYYMMDD --end YYYYMMDD [--data-source auto|baostock|akshare|cache] [--refresh] [--cache-dir DIR] [--breadth-path PATH] [--index-code CODE] [--initial-capital 100000] [--output-root DIR] [--board ...] [--limit-threshold FLOAT] [--warmup-bars 60]`
  - `build_parser() -> argparse.ArgumentParser`、`run(argv: Sequence[str] | None = None) -> int`、`main(argv=None) -> int`（错误打印 `错误：...` 到 stderr 返回 2）
  - 输出到 `<output-root>/<code>_backtest/`：`report.md`、`equity_curve.csv`、`equity_curve.png`

流程（逐字按序）：
1. 解析参数；`--limit-threshold` 须在 (0,1)；`load_signal_spec(args.signal_spec)`。
2. 若 `spec.formula` 非 None：`formula = load_formula(...)`；`validate_calibration(formula.calibration)` 后再读 `index_code = args.index_code or formula.calibration.get("index_code", "sh000001")`；`stage_timing_fields = to_stage_fields(formula, exit_timing="次日开盘")`；`stage = SimpleNamespace(**stage_timing_fields)`。若 `spec.formula is None`：`index_code = args.index_code or "sh000001"`、`stage = SimpleNamespace(entry_timing=spec.entry_timing, exit_timing="次日开盘")`。
3. 预热：`ext_start = (pd.Timestamp(start_iso) - pd.Timedelta(days=max(120, args.warmup_bars * 2))).strftime("%Y%m%d")`；`raw = fetch_daily(code, ext_start, end_iso, asset="auto", source=args.data_source, cache_dir=Path(args.cache_dir), refresh=args.refresh, validate=False)`；`qfq = build_qfq_prices(raw)`；`validate_coverage(raw, start_iso, end_iso)`（请求区间必须被覆盖，否则报错）。
4. 指数：`idx_raw = fetch_daily(index_code, ext_start, end_iso, asset="index", source=args.data_source, cache_dir=..., refresh=args.refresh, validate=False)`；`market = DataFrame({"date": idx_raw["date"], "market_close": idx_raw["close"]})`。
5. 广度：`breadth = load_breadth(args.breadth_path)`；若 `breadth["date"].min() > pd.Timestamp(start_iso) + 7 天` 或 `breadth["date"].max() < pd.Timestamp(end_iso) - 7 天` → `ValueError` 点名广度表实际覆盖区间与请求区间，并提示"本阶段不接在线广度数据，请重跑 `python -m bubble.breadth build` 或缩小回测区间"。
6. 组装信号输入帧 `work`：`date`；`open/high/low/close` = 对应 `*_qfq`；`volume`（若存在）；`prev_close` = `close.shift(1)`；`prev_close_qfq = work["close"].shift(1)`（在扩展区间上算好再裁）；保留 `is_st` 与 `source/snapshot_date` 便于后面的 meta。
7. `signaled = evaluate_signals(work, spec, market=market, breadth=breadth)`；按 `start <= date <= end` 裁剪得到 `trimmed`（保留 `prev_close_qfq`）；`warmup_note`：实际预热行数 = `(work["date"] < start_ts).sum()`，`< args.warmup_bars` 时写 `"实际预热不足：{n}/{args.warmup_bars} 个交易日"`，否则 `"已按 {n} 个交易日预热后裁剪"`。
8. `board` 列：若 `args.board` 给出用其值；否则对每行 `is_st == True` → `"ST"`，否则 `_infer_board(code)`（ETF 前缀落入主板档）。`board_source`：显式 / `数据 is_st + 代码前缀推断`。
9. `result = run_backtest(trimmed, stage, signal_depends_on_close=spec.signal_depends_on_close, cost_hook=make_cost_hook(DEFAULT_PARAMS), initial_capital=args.initial_capital, limit_threshold=args.limit_threshold)`。
10. `cls = summarize_stage(result.trades)`。
11. `ReportMeta`：`code=args.code`、`qfq_base_date=qfq.attrs["qfq_base_date"]`、`snapshot_date=qfq.attrs["snapshot_date"]`、`entry_timing=stage.entry_timing`、`exit_timing=stage.exit_timing`、`signal_depends_on_close=spec.signal_depends_on_close`、`cost_applied=True`、`cost_params=DEFAULT_PARAMS`、`initial_capital=args.initial_capital`、`board`、`board_source`、`limit_threshold=args.limit_threshold`、`requested_start=start_iso`、`requested_end=end_iso`、`data_start=trimmed["date"].min()`、`data_end=trimmed["date"].max()`；新字段：`strategy_name=spec.name`、`signal_spec=str(args.signal_spec)`、`data_source="+".join(sorted(set(qfq["source"].astype(str)))) + f"（快照 {pd.Timestamp(snapshot_date):%Y-%m-%d}）"`、`breadth_note=f"本地 stock data 派生；覆盖 {bmin:%Y-%m-%d} ~ {bmax:%Y-%m-%d}；ST 按板块阈值近似排除（本地无 ST 字段）"`、`warmup_note=warmup_note`、`unevaluated_rules=tuple(spec.unevaluated_rules)`、`exit_rules_note`（当 `trimmed` 含 `take_profit_price` 或 `stop_loss_price` 列时写 `"盘中止盈 high>=take_profit_price 按 max(open,挂单价) 成交；盘中止损 low<=stop_loss_price 按 min(open,止损价) 成交；同日双触发止损优先；跌停不卖；T+1；退场后防重入（signal 回到 0 再出现 1 才可再买）"`，否则 `None`）、`classification=cls["label"]`、`classification_detail=f"中位持仓 {cls['median_holding_days']} 个交易日（阈值：{cls['thresholds']}）"`（`median_holding_days` 为 None 时写 `"无完整平仓交易（阈值：...）"`）。
12. `paths = export_backtest(result, meta, output_root=args.output_root)`；打印 `回测完成：<code>`、最终金额、最大回撤、成交笔数、策略归类、各产物路径；返回 0。

- [ ] **Step 1: 写失败测试** — `tests/test_pipeline.py`（monkeypatch `bubble.pipeline.fetch_daily` 返回合成统一列 DataFrame；写临时 simple SignalSpec JSON 到 `tmp_path`；`load_breadth` 用真实函数读临时 CSV）：
  - 公共夹具：合成 120 个工作日日线（`code` 取 `sh600000`），价格 10.0→13.0 缓升带小幅波动；统一列含 `date/open/high/low/close/volume/prev_close/source="baostock"/snapshot_date/adjust_available=True/is_st=False`；指数返回 `date/open/high/low/close/volume` 同日期、`close` 3000→3300；广度 CSV 覆盖同日期、`up_count=2000, limit_down_count=5, total=5000`。simple spec（无 formula）：`entry=["close > ma(close, 3)"]`、`exit=["close < ma(close, 3)"]`、`stop_loss=[]`、`take_profit={"condition":"close < 0","price":"close * 1.1"}`、`stop_loss_price="close * 0.9"`、`unevaluated_rules=["演示未评估规则甲","演示未评估规则乙"]`、`entry_timing="次日开盘"`、`signal_depends_on_close=true`。
  - `test_pipeline_end_to_end_creates_outputs`：`run([... "--start" 第20天 "--end" 第110天 ...]) == 0`；`tmp_out/<code>_backtest/` 下三个文件存在；`report.md` 含策略名 `phase1-demo`、`数据来源：`、`baostock`、`市场宽度表：`、`ST 按板块阈值近似排除`、两条未评估规则原文、`盘中止盈止损口径：`、`策略归类：`、`归类依据：`、`## 8. 策略规则与未评估项`、`## 3. 成本假设`；`equity_curve.csv` 非空且最终金额与报告一致；成交笔数 ≥ 1。
  - `test_pipeline_with_formula_builds_stage_and_uses_calibration`：临时写一个通过 `load_formula` 的最小公式 JSON（五字段非空字符串、`entry_timing="次日开盘"`、`signal_depends_on_close=true`、`calibration={}`、`data_dependencies=list(EXISTING+EXTERNAL)`），spec 的 `formula` 指向它；断言 run 成功且 `fetch_daily` 第二个调用（指数）的 code 来自 `calibration["index_code"]=="sh000001"`。
  - `test_pipeline_breadth_out_of_range_raises`：广度 CSV 截止早于 `--end` 超 7 天 → `run` 抛 `ValueError`，消息含广度表实际末日与「在线广度」。
  - `test_pipeline_short_data_raises_through_validate_coverage`：fake 返回数据截止早于 `--end` 超 7 天 → `ValueError`。
  - `test_pipeline_main_returns_2_on_value_error`：让 fake `fetch_daily` 抛 `ValueError("boom")`；`main([...]) == 2` 且 `capsys` stderr 含 `错误：boom`。
  - `test_pipeline_cli_missing_required_args`：`main([])` 以 argparse SystemExit 2 退出（或返回非 0，按实现统一）。
- [ ] **Step 2: 运行测试确认失败** — `python -m pytest -v -W error tests/test_pipeline.py`，Expected: FAIL（模块不存在）。
- [ ] **Step 3: 实现 `bubble/pipeline.py`** — 按上述 12 步；模块顶层 `from bubble.sources import fetch_daily`（便于 monkeypatch），`from bubble.breadth import load_breadth` 等；不修改既有模块。
- [ ] **Step 4: 运行测试确认通过** — `python -m pytest -v -W error tests/test_pipeline.py` → PASS。
- [ ] **Step 5: 全量验收** — 控制器独立运行 `python -m pytest -q -W error tests/`，Expected: 全部通过（既有 331 + 新增），无警告。核对 `git rev-parse --is-inside-work-tree` 仍为 NOT_GIT（未初始化 git）。
- [ ] **Step 6: 记录版本** — 控制器在 ledger 追加 Task 8 完成与整轮验收结论、所有遗留项。
