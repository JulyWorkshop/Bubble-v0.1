# Task 6 brief — Bubble 阶段 2

（摘自 docs/superpowers/plans/2026-12-21-bubble-阶段2-模拟盘与双层状态机.md）

### Task 6: 账本存取与 CLI `bubble/paper.py`（`init/run/status/promote`）+ `config/state_machine.json`

**Files:**
- Modify: `bubble/paper.py`（追加 IO/CLI）；Create: `config/state_machine.json`、`tests/test_paper_cli.py`

**Interfaces:**
- Produces:
```python
def init_book(paper_root, book_id, *, code, spec_path, capital=100000.0, status="unvalidated", config_dir=PROJECT_ROOT/"config", today=None) -> BookConfig
def find_book(paper_root, book_id) -> tuple[Path, str]      # (book_dir, status)
def load_book(book_dir) -> BookConfig
def load_state(book_dir) -> PaperState
def run_book(paper_root, book_id, *, date=None, data_source="auto", refresh=False, cache_dir=None, breadth_history=None, breadth_online=None, today=None, fetch=None) -> dict
def status_book(paper_root, book_id) -> dict
def promote_book(paper_root, book_id, *, to, confirm=False, today=None) -> dict
def build_parser() / run(argv) / main(argv)   # python -m bubble.paper init|run|status|promote
```
- `book_id` 正则 `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`；`paper_root` 默认 `PAPER_ROOT`；目录 `<paper_root>/<status>/<book_id>/`；文件 `book.json/state.json/equity.csv/trades.csv/orders.csv/events.jsonl`（CSV 表头固定：`equity`: `date,cash,market_value,equity,index_close,scenario,stage`；`trades`: `date,side,price,shares,cost,reason`；`orders`: `order_date,exec_date,side,shares,status,reason`）。
- `init_book`：加载 `load_signal_spec`（相对路径按 PROJECT_ROOT 解析）；若 `spec.formula` 非空 → `load_formula` + `validate_calibration`，取 `index_code` 与 `breadth_up_threshold`/`limit_down_threshold` 作为 book 的 `index_code` 与 `scenario_config` 覆盖值；`stage_map`/`promotion`/场景其余键读 `config/state_machine.json`、`config/promotion.json`、`config/scenario_rules.json`；模板里的非 null stage 路径必须存在且 `load_signal_spec` 通过；重复 book_id（跨三个 status）或目录已存在 → `ValueError`；`state.json` 初始 `cash=capital`；创建空 CSV 表头与空 `events.jsonl`。
- `run_book`：`fetch` 参数默认 `bubble.paper.fetch_daily`（测试 monkeypatch 注入 fake）；`today` 默认 `date.today()`。① 校验 book/状态：`pending_live` 或 `promoted_at` 非空 → `ValueError`；② `target = date or today`（支持 YYYYMMDD/YYYY-MM-DD，非法 `ValueError`）；③ 计算预热：`required = max(required_lookback(所有出现过的 spec))` 与场景 `index_ma_window + false_reversal_lookback_days + 5` 取大；`ext_start = target - max(120, required*2 + 10)` 天；④ 抓个股 `fetch(code, ext_start, target, asset="auto", source=data_source, cache_dir=cache_dir, refresh=refresh, validate=False)` → `build_qfq_prices` → `validate_coverage(raw, ext_start, target)`；指数 `fetch(index_code, ..., asset="index", ...)` → `validate_coverage` 失败点名指数；⑤ 广度 `load_combined_breadth(breadth_history or data/derived/breadth.csv, breadth_online or data/derived/breadth_online.csv)`；从个股/指数/广度共同日期里取 `日期 > last_run_date` 且 `<= min(个股最新日, 指数最新日, target)`，若广度缺任一所需交易日 → `ValueError` 点名；若 0 天 → 返回 `{"noop": True, ...}`；若 >10 天 → `ValueError("缺失 N 个交易日，超过单次补跑上限 10 天")`；⑥ 逐日构造 `DayData`（stock 扩展帧：`open/high/low/close = *_qfq`、`prev_close=close.shift(1)`、`board = "ST" if is_st else _infer_board(code 去点号)`；index `market_close`；breadth 裁剪到当日）并调 `step_paper_day`；每日成功后才原子写回 `state.json`/`book.json`、追加 CSV/JSONL 行；⑦ 返回 summary（`dates, noop, scenario, stage, equity, cash, shares, trades, orders, pending_order`）。任何异常在写盘前抛出 → 不推进 `last_run_date`；已成功的先前补跑日保留。
- `status_book`：返回 book/state/equity 末行/promotion 评估结果/最近事件；空 equity 时 `passed=False`（原因"尚无净值记录"）。`promote_book`：`to` 仅 `validated`/`pending_live`；`confirm` 必须 True；`unvalidated→validated` 需 `evaluate_promotion(...)[passed]` 为 True 否则 `ValueError` 列失败项；一律 `shutil.copytree` 快照到目标 status 目录（已存在→`ValueError`），复制体 `status=to`，追加 `{"type":"promoted","from":...,"to":...,"metrics":...}` 事件；原账本 `book.json` 写 `promoted_at=today`（冻结，后续 `run` 拒绝）；`validated→pending_live` 同样复制并冻结原 validated；`pending_live` 不运行。
- CLI：`init --book --code --spec [--capital]`；`run --book [--date] [--data-source] [--refresh]`；`status --book`；`promote --book --to {validated,pending_live} [--confirm]`；错误 `错误：...` 到 stderr 返回 2；成功返回 0。

- [ ] **Step 1: 写失败测试** `tests/test_paper_cli.py`（`tmp_path` paper_root、monkeypatch `bubble.paper.fetch_daily`、fake 日线含预热 30 天、使用简单 inline spec JSON 写 tmp）：`test_init_creates_files_and_rejects_duplicate`、`test_run_one_day_and_idempotent`（同 date 再跑 `noop`、CSV 行数不变）、`test_run_catch_up_two_days`、`test_hard_failure_missing_breadth_does_not_advance`（`last_run_date` 不变、无新行、返回错误）、`test_catch_up_limit_10_days`、`test_status_and_promote_require_confirm_and_threshold`（不合格/无 confirm 报错）、`test_promote_copies_and_freezes_and_pending_live_refuses_run`、`test_cli_run_error_returns_2`。
- [ ] **Step 2: 运行确认失败**；**Step 3: 实现**（含 `config/state_machine.json`）；**Step 4: 运行确认通过**：`python -m pytest -q -W error tests/test_paper_cli.py` → PASS；全量 `python -m pytest -q -W error tests` 全 PASS。

---

## Global Constraints

- 只考虑 A 股与大陆市场；价格/均线口径默认**前复权**；`signal` 1=买 / 0=卖；timing 枚举逐字 `尾盘` / `次日开盘`；`signal_depends_on_close` 必填。
- 成本默认不可调低：`bubble.cost.DEFAULT_PARAMS`（佣金 3‰ 最低 5 元双向、印花税 0.5‰ 卖出、过户费 0.01‰ 双向、滑点 0.1% 双向）。
- 撮合约束：整手 100 股、T+1（买入当日不可卖）、停牌（volume<=0/NaN）不成交、涨跌停不成交（`engine.LIMIT_THRESHOLDS`：main 0.097 / ST 0.05 / 创业板 0.20 / 科创板 0.20）、未成交委托当日作废不顺延。**纸面账本买入按"含买入成本后现金不为负"的最大整手**（与 `engine._buy` 可能差 1 手）。
- 场景判定（用户已确认）：A=`market_close > ma(market_close, 5)`；B=`up_count >= 1800`；C=`limit_down_count < 15`；**B/C 均按 15:00 收盘口径（收盘价）统计**——用户 2026-12-21 指示：A 股已全面盘后交易且本地日线无 14:50 数据，回测/模拟盘统一按收盘价计算，原教材"尾盘 14:50 判断能见度"延后到 15:00 收盘判断（`stages/尾盘绝技.json` 原文不动）；D=非"此前连续 K=5 个交易日收盘都在 MA5 下方、今日第一次收盘站上 MA5"。**牛市=A∧B∧C∧D；震荡市=A∧B∧¬C（只满足 A、B 两条）；其余全是熊市；预热不足=数据不足**。不设滞回；长线不套用短线牛熊。场景规则不用 `total`，不改 `signal.ALLOWED_COLUMNS`。
- 默认映射：每账本独立 `stage_map`：`bull=stages/尾盘绝技.signal.json`，`oscillation/bear/insufficient=null`（空仓=只禁新开仓）。**空仓/场景切换不产生卖单**；持仓只由建仓时登记的 `owner_spec` 的 `exit`/`stop_loss`/`take_profit_condition` 管理（属交易方法，不是风控）。
- 晋级（用户已确认，参照邢不行 class7 指标）：`trading_days>=60`、完整平仓≥5 笔、总收益>0、年化收益>同期上证指数年化、最大回撤≤15%、年化收益/最大回撤≥1、无未处理错误事件、必须 `promote` 命令 + `--confirm` 人工确认；**晋级=复制快照+冻结原账本**，绝不自动晋级。
- 账本：`data/paper/{unvalidated,validated,pending_live}/<book_id>/` 相互隔离；`pending_live` 不运行；冻结（`promoted_at` 非空）账本不运行。当日数据缺失/覆盖不足 = 硬失败（返回 2、不落盘、不推进 `last_run_date`）。
- **不改动** `bubble/data.py`、`bubble/adjust.py`、`bubble/stage.py`、`bubble/formula.py`、`bubble/cost.py`、`bubble/main.py` 六个受保护模块；既有 556 项测试断言一个都不能改；不得改 `signal.ALLOWED_COLUMNS`/`ALLOWED_FUNCTIONS` 的既有断言。需要用的私有助手可只读调用（`bubble.main._infer_board`）。
- 所有文件只写在 `C:/Users/July Workshop/Desktop/Target/Bubble V0.1` 内；**不做 git commit**；每任务完成由控制器追加台账。文本 UTF-8。测试离线，不联网；不写真实 `data/paper` / `data/derived/breadth_online.csv`（用 `tmp_path`）。
- 日期对外格式 `YYYY-MM-DD`（CSV/JSON），CLI 参数接受 `YYYYMMDD` 与 `YYYY-MM-DD`。

