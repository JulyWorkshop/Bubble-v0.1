# Task 6 报告 — 账本存取与 CLI `bubble/paper.py`（`init/run/status/promote`）+ `config/state_machine.json`

## 结论

DONE。`bubble/paper.py` 在 Task 4 纯函数内核（`BookConfig / PaperState / DayData / StepOutput / step_paper_day / STATUSES / PAPER_ROOT` 一律未改动）之后追加了账本 IO 与 CLI；新增 `config/state_machine.json`；新增 `tests/test_paper_cli.py`（20 项测试）。
重点验证：`python -m pytest -q -W error tests/test_paper_cli.py` → **20 passed**；全量 `python -m pytest -q -W error tests` → **884 passed**（原 864 + 20，既有断言未改）。

## 改动文件

| 文件 | 类型 | 说明 |
|---|---|---|
| `bubble/paper.py` | Modify（仅追加 + 顶部补充 import / `__all__` 扩展） | 账本初始化、存取、每日运行、状态查询、晋级、CLI；原纯函数内核保持原样 |
| `config/state_machine.json` | Create | 项目默认 `stage_map` 模板：`bull -> stages/尾盘绝技.signal.json`，其余 `null` |
| `tests/test_paper_cli.py` | Create | 阶段 2 Task 6 的 20 项离线测试（tmp_path + monkeypatch `bubble.paper.fetch_daily`） |
| `docs/superpowers/plans/phase2-briefs/task-6-report.md` | Create | 本报告 |

未改动任何既有测试或受保护模块（`data.py / adjust.py / stage.py / formula.py / cost.py / main.py` 均未触碰）；未写入真实 `data/paper` 或 `data/derived/breadth_online.csv`；未执行任何 git 命令。

## 实现要点

### 顶部接入（控制器裁定）
- `bubble/paper.py` 顶部新增 `from .sources import SOURCE_CHOICES, fetch_daily`，测试可 `monkeypatch.setattr(bubble.paper, "fetch_daily", fake)`；`run_book(..., fetch=None)` 使用 `fetch if fetch is not None else fetch_daily`。
- 新常量：`DEFAULT_BREADTH_HISTORY = PROJECT_ROOT/"data/derived/breadth.csv"`、`DEFAULT_BREADTH_ONLINE = PROJECT_ROOT/"data/derived/breadth_online.csv"`、`DEFAULT_CACHE_DIR = PROJECT_ROOT/"data/cache"`；CSV 表头常量 `EQUITY_COLUMNS / TRADE_COLUMNS / ORDER_COLUMNS` 与 brief 逐字一致。

### `init_book(paper_root, book_id, *, code, spec_path, capital=100000.0, status="unvalidated", config_dir=PROJECT_ROOT/"config", today=None) -> BookConfig`
- `book_id` 严格匹配 `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`；`capital` 复用 `_finite_number`（拒绝 bool/字符串/NaN/inf，必须 > 0）；`status ∈ STATUSES`。
- 信号定义：`spec_path` 相对路径按 `PROJECT_ROOT` 解析，必须存在且 `load_signal_spec` 通过（存回 `book.json` 的是传入的原字符串）。
- `spec.formula` 非空：解析公式路径（相对 `PROJECT_ROOT`）→ `load_formula` → `validate_calibration`；`index_code = calibration.get("index_code", "sh000001")`；场景阈值以 `config_dir/scenario_rules.json` 的 `ScenarioConfig` 为底，只覆盖 `breadth_up_threshold` / `limit_down_threshold`（`index_ma_window` 与 `false_reversal_lookback_days` 仍取 scenario_rules）。`formula` 为空：`index_code="sh000001"`、场景配置全取 scenario_rules。
- `stage_map`：读 `config_dir/state_machine.json`，必须恰含 `SCENARIOS` 四键（缺失/多余/非法值 → `ValueError` 点名文件与键），非 null 值必须是存在且 `load_signal_spec` 通过的路径。
- `promotion`：`load_promotion_config(config_dir/"promotion.json")`。
- 重复检查：三个状态目录中任一 `<root>/<status>/<book_id>` 已存在（含同名目录，无论冻结与否）→ `ValueError`。
- 创建 `<paper_root>/<status>/<book_id>/`：`book.json`、`state.json`（`PaperState(cash=capital)` 全 9 字段 JSON，含 null）、`equity.csv / trades.csv / orders.csv` 空表头（LF）、空 `events.jsonl`。`created_date = today`（默认 `date.today()`，接受 YYYYMMDD / YYYY-MM-DD / 日期对象）。

### `find_book / load_book / load_state`
- `find_book(paper_root, book_id) -> (book_dir, status)`：在 `unvalidated / validated / pending_live` 搜索。
  - 0 个 → `ValueError`；
  - 单个命中 → 返回（缺 `book.json` 时明确报错）；
  - 多个命中：只把含 `book.json` 的目录当候选，**优先返回唯一未冻结（`promoted_at is None`）的活跃账本**；多个未冻结 → `ValueError`（重复活跃账本）；全部已冻结且多于一个 → `ValueError`；仅剩一个已冻结归档 → 返回它（随后 `run_book` 报"已晋级冻结"）。
  - 这样设计的原因：晋级语义是"复制快照 + 冻结原账本且保留原路径/原 status 为归档"，若冻结归档也算重复，则 `validated -> pending_live` 与晋级后继续运行都无法定位活跃账本；活跃优先同时保留"同一 status 体系内出现两个活跃副本 → 报错"的防线。
- `load_book`：严格键集校验 `book.json`（缺失/多余键 → `ValueError`），`ScenarioConfig(**...)`、`PromotionConfig(**...)`、`BookConfig(...)` 往返；`load_state`：严格 9 键 + 复用内核 `_validate_state` 校验。

### `run_book(paper_root, book_id, *, date=None, data_source="auto", refresh=False, cache_dir=None, breadth_history=None, breadth_online=None, today=None, fetch=None) -> dict`
- 先校验 `data_source ∈ SOURCE_CHOICES`，`cache + refresh` 在抓取前拒绝。
- `find_book` → `load_book` → 校验 `book.status == 目录 status`；`pending_live` → `ValueError("待实盘账本不运行")`；`promoted_at` 非空 → `ValueError`（含"已晋级冻结"）；`load_state`。
- `target = date or today`（`date` 缺省用 `today`，`today` 缺省 `date.today()`；YYYYMMDD / YYYY-MM-DD / 日期对象，非法 `ValueError`）。
- 汇总规格：`stage_map` 非 null 值 + `state.owner_spec` + `state.pending_order["spec_path"]`，按原字符串为键逐个解析并 `load_signal_spec`。`required = max(required_lookback(spec))`（无 spec 时 0）；场景预热 `index_ma_window + false_reversal_lookback_days + 5`；`ext_start = target - max(120, required_total*2 + 10)` 自然日；ISO `YYYY-MM-DD`。
- 取数：`fetch(code, ext_start_iso, target_iso, asset="auto", source=data_source, cache_dir=cdir, refresh=refresh, validate=False)`（`cache_dir=None` → `PROJECT_ROOT/data/cache`）→ 空/非 DataFrame 点名 → `build_qfq_prices(raw)` → `validate_coverage(raw, ext_start_iso, target_iso)`（失败消息含个股代码与区间）；指数同样 `asset="index"` → `validate_coverage` 失败消息点名指数代码与区间。个股抓取为空时直接报 `数据尚未覆盖到请求日期 ...`。
- 广度：`load_combined_breadth(breadth_history or default, breadth_online or default)`；对指数在 `[ext_start, target]` 内每个交易日逐一检查广度有行，缺失 → `ValueError` 点名**第一个**缺失日期（硬失败，未写任何文件）。
- 组装：个股帧 `date` 规范为 ns 零点、排序、裁到 `[ext_start, target]`；`open/high/low/close = *_qfq`、`volume` 数值、`prev_close = close_qfq.shift(1)` **在完整区间帧上先算好**、`board = "ST" if is_st else _infer_board(code.replace(".",""))`（`from .main import _infer_board` 延迟只读复用）。指数帧 `date, market_close`。广度帧每次按 `date ∈ [ext_start, d]` 裁剪（保留 `total` 等原列）。
- 交易日 = 个股与指数区间内共同日期升序；`candidate_end = 最新共同日期`。
  - `date` 显式给出且 `target_ts > candidate_end` → `ValueError("数据尚未覆盖到请求日期 ...")`；
  - `date` 未给出 → 有效目标日 = `candidate_end`（`date or today` 中 today 为周末时回落到最近共同交易日）。
- `last = book.last_run_date`：`effective_target < last` → `ValueError("不允许倒退重跑 ...")`。
- 待运行日期：`last` 为 None 时取 `<= effective_target` 的**最近一个**共同交易日；`last` 非空时取 `last < d <= effective_target`。0 天 → `{"noop": True, "book_id", "dates": [], "last_run_date", "scenario", "stage": None, "equity": None, "cash", "shares", "trades": [], "orders": [], "events_count": 0, "pending_order"}`（不写任何文件）；>10 天 → `ValueError(f"缺失 {N} 个交易日，超过单次补跑上限 10 天")`。
- 逐日：构造 `DayData(trade_date, stock<=d, index<=d, breadth∈[ext_start,d])` → `step_paper_day(book, state, day, specs)`。**写盘前**先完成：权益行 / 成交行 / 委托行有限数值与字段校验、事件严格 JSON（`allow_nan=False`）序列化；随后追加 `equity.csv` / `trades.csv` / `orders.csv` / `events.jsonl`，再 `os.replace` 原子写回 `state.json` + `book.json`（`last_run_date=YYYY-MM-DD`、`trading_days+1`）。任何异常在写盘前抛出：该日不落行、不推进；先前已成功的补跑日已逐日原子落盘保留。不向 `events.jsonl` 追加 error 事件。
- 返回 summary：`noop / book_id / dates / scenario / stage / equity / cash / shares / trades / orders / events_count / pending_order`。

### `status_book(paper_root, book_id) -> dict`
- 返回 `{"book", "state", "last_equity"|None, "promotion"|None, "events_tail" (最近 10 条), "note"}`；`equity.csv` 无数据行时 `promotion=None`、`note="尚无净值记录"`、`last_equity=None`。
- 否则 `evaluate_promotion(equity_df, trades_df, book.initial_capital, book.promotion)`。**展示净化**：递归把 `inf/-inf` 转字符串 `"inf"/"-inf"`、`NaN` 转 `None`、numpy 标量转原生类型（`annual_over_drawdown` 在零回撤且正收益时为 `inf`，不净化会写出非严格 JSON）；判定本身仍使用 `evaluate_promotion` 原始结果。

### `promote_book(paper_root, book_id, *, to, confirm=False, today=None) -> dict`
- `to ∈ {"validated","pending_live"}`；`confirm is not True` → `ValueError("需要 --confirm 人工确认")`；`pending_live` / `promoted_at` 非空 / 非法迁移（只允许 `unvalidated→validated`、`validated→pending_live`）→ `ValueError`。
- `unvalidated→validated`：跑 `evaluate_promotion`；未达标或空净值 → 汇总失败项 `ValueError("晋级条件未满足：...")`；另检查 `events.jsonl` 是否存在 `type == "error"` 的事件，有则追加"存在未处理错误事件（N 条）"并拒绝（防御性闸门）。
- 成功：目标目录已存在 → `ValueError`；`shutil.copytree(src, dst)`；复制体 `book.json` 写 `status=to, promoted_at=None`；向复制体 `events.jsonl` 追加 `{"date": today, "type": "promoted", "from": old_status, "to": to, "metrics": 净化后 metrics}`；原目录 `book.json` 写 `promoted_at=today`（保留原 status / 路径 / 其余字段）；返回 `{"book_id","from","to","dst","metrics"}`。
- `pending_live` 之后 `run_book` 以 `待实盘账本不运行` 拒绝。

### CLI
- `build_parser()` / `run(argv=None) -> int` / `main(argv=None) -> int`；`python -m bubble.paper init|run|status|promote`（已 smoke `--help`）。
- `init --book --code --spec [--capital] [--status] [--paper-root]`；`run --book [--date] [--data-source] [--refresh] [--cache-dir] [--breadth-history] [--breadth-online] [--paper-root]`；`status --book [--paper-root]`；`promote --book --to {validated,pending_live} [--confirm] [--paper-root]`。
- `run()` 捕获 `ValueError/OSError/pd.errors.ParserError` → stderr 打印 `错误：...` 返回 2；argparse 错误保持 `SystemExit(2)`；成功打印简洁中文摘要（无 emoji）返回 0：run 含日期/场景/阶段/权益/现金/持股/成交/委托/下一委托，noop 打印"已运行至 ...，无操作"；status 含账本信息/最新权益/晋级评估（达标/未达标+指标+失败项）；promote 含 `from -> to` 与快照目录。

## TDD 证据（RED / GREEN）

### RED（先写测试，实现前运行）
命令：
```
python -m pytest -q -W error tests/test_paper_cli.py
```
输出（节选）：
```
tests\test_paper_cli.py:20: in <module>
    from bubble.paper import (
E   ImportError: cannot import name 'find_book' from 'bubble.paper'
...
ERROR tests/test_paper_cli.py
!!!!!!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!!!!!!
1 error in 0.95s
```
（首次实现后还有 3 个失败，用于修正：noop 仍会先取数的断言、远期未来日期的错误消息、`find_book` 对空目标目录的容错；均为测试/边界消息修正，随后转绿。）

### GREEN（最终）
```
python -m pytest -q -W error tests/test_paper_cli.py
....................                                                     [100%]
20 passed in 6.04s

python -m pytest -q -W error tests
........................................................................ [ 97%]
....................                                                     [100%]
884 passed in 17.41s
```

## 测试清单（`tests/test_paper_cli.py`，20 项）

1. `test_init_creates_files_and_rejects_duplicate` — 初始文件/表头/state 全字段、`BookConfig` 往返、同状态重复与跨状态（validated / pending_live）同名拒绝、不同 book_id 隔离。
2. `test_init_rejects_bad_id_capital_and_status` — 非法 book_id（含 64 合法边界）、capital（0/负/NaN/inf/bool/str）、bad status、spec 不存在。
3. `test_init_formula_spec_uses_calibration_and_default_config` — 使用项目默认 `config/state_machine.json` + `stages/尾盘绝技.signal.json`（带 formula）：`index_code=sh000001`、阈值 1800/15、其余场景键 5/5、promotion 60。
4. `test_init_formula_spec_overrides_index_and_thresholds` — tmp formula（calibration 覆盖 `index_code=sz399001`、`breadth_up_threshold=1200`、`limit_down_threshold=8`）验证覆盖路径。
5. `test_init_rejects_bad_state_machine_template` — 缺键 / 非 null 路径不存在 → ValueError。
6. `test_run_one_day_and_idempotent` — 单日运行：bull/阶段/权益/下一委托 buy、fetch 参数（asset/source/cache_dir/validate=False/ext_start..end）、落盘内容、events 含 run/order_generated/scenario；同 date 再跑 `noop`、`last_run_date` 不变、全部文件字节一致。
7. `test_run_without_date_uses_today_and_latest_common_day` — `date=None` + `today` 为周末 → 有效目标日回落到最近共同交易日；再跑 noop。
8. `test_run_rejects_invalid_date_and_backwards` — 非法日期格式、倒退重跑（`不允许倒退重跑`）、超过数据范围的请求日期（`数据尚未覆盖到请求日期`，近端与远期）。
9. `test_run_catch_up_two_days` — 跳一天后跑第 3 天 → 自动补跑 2 天、成交 1 笔 buy、`orders.csv` 1 行 filled、权益 > 初始资金、CSV 行/列与事件 run 计数正确、`trading_days=3`。
10. `test_hard_failure_missing_breadth_does_not_advance` — 缺失广度日 → ValueError 点名日期、所有文件字节不变（last_run_date/trading_days/equity/events 均不推进）；补齐后重跑成功。
11. `test_hard_failure_index_fetch_names_index` — 指数覆盖不足 → 错误消息含"指数"与 `sh000001`，账本未推进。
12. `test_catch_up_limit_10_days` — 11 天 → `缺失 11 个交易日，超过单次补跑上限 10 天`、不推进；恰好 10 天可补跑、equity 11 行。
13. `test_run_rejects_cache_plus_refresh` — `data_source=cache` + `refresh=True` 在取数前拒绝。
14. `test_run_refuses_frozen_book` — `promoted_at` 非空 → 含"冻结" ValueError，未取数。
15. `test_status_and_promote_require_confirm_and_threshold` — 空 equity：`promotion=None/note=尚无净值记录`，带 confirm 也拒绝；严格门槛跑 2 天后 `passed=False`、failures 含交易日数/完整平仓笔数、`annual_over_drawdown=="inf"` 且严格 `json.dumps(allow_nan=False)` 通过；无 confirm 拒绝；有 confirm 未达标列出失败；非法 to / 非法迁移；未复制未冻结。
16. `test_promote_copies_and_freezes_and_pending_live_refuses_run` — 宽松门槛跑 2 天后 `passed=True`；unvalidated→validated：复制快照内容一致、复制体 book.status=validated/promoted_at=None、复制体 events 追加 promoted（含净化 metrics），原账本 promoted_at 设置且 status/last_run_date 不变；`find_book/status` 解析到活跃 validated 快照；快照可继续运行（原冻结不变）；validated→pending_live 复制并冻结 validated 快照；`pending_live` 运行 → `待实盘账本不运行`；pending_live 不可再晋级；目标目录已存在拒绝。
17. `test_promote_rejects_error_event_gate` — events.jsonl 含 `type=="error"` → 晋级拒绝（消息含"未处理错误事件"），未复制未冻结。
18. `test_cli_run_error_returns_2` — CLI `run` 不存在账本 → stderr `错误：`、返回 2；`--data-source cache --refresh` → 返回 2 且未取数；缺必填参数 `SystemExit(2)`。
19. `test_cli_init_run_status_promote_smoke` — CLI 全流程：init（项目默认配置 + 真实 spec）返回 0、重复 init 返回 2；run 第一天返回 0（"运行完成"/bull/`下一委托：buy`）、同日重跑 0 且"无操作"、再跑一天后 status 显示"晋级评估：达标"、无 confirm promote 返回 2、带 confirm promote 返回 0 且输出 `unvalidated -> validated` 与快照目录；空净值 status 返回 0 且输出"尚无净值记录"。
20. `test_paper_module_main_entry` — `main`/`build_parser` 可调用、四个子命令齐全、`STATUSES` 未变。

## 设计决定与需关注点（self-review / concerns）

1. **新账本首次运行的基线（有意偏离字面公式，已在模块注释与 docstring 说明）**：交接文字写 `dates_to_run = [d for d in trading_dates if last is None or d > last]`，但取数必然带 `ext_start = target - max(120, ...)` 的预热历史（约 80+ 个共同交易日）；若 `last is None` 把所有预热日都纳入，新账本第一次运行必然触发 `>10 天上限` 而永远无法开始。因此实现为：`last_run_date is None` 时首次只运行 `<= 有效目标日` 的**最近一个**共同交易日（预热历史只用于指标计算，不计入账本模拟日）；之后严格按 `日期 > last_run_date` 自动补跑、单次上限 10 天。连续 `run_book(date=第 i 天)`（Task 7 场景）每天恰运行 1 天，`equity.csv` 行数=运行次数。
2. **`find_book` 与晋级归档共存**：`promote_book` 按 brief 在复制快照后把原目录 `book.json` 置 `promoted_at` 且保留原 status/路径，因此晋级后同一 `book_id` 会同时存在"已冻结原账本 + 未冻结新快照"。实现让 `find_book` 在多个命中中优先返回唯一未冻结活跃账本（多个未冻结仍报重复；全部冻结多于一个报错；仅单个冻结归档则返回并由 `run_book` 报冻结）。`init_book` 仍按"任一状态目录存在即拒绝"执行。若控制器期望 `find_book` 对"含冻结归档的任意多命中"一律报错，则 `validated -> pending_live` 将无法定位活跃账本，需另行约定（例如晋级后移动原目录）。
3. **noop 仍会先取数**：按 brief 流程（先抓个股/指数/广度 → 计算交易日 → 判断 0 天 noop），同日重跑会再次调用 `fetch`（可命中缓存）但不写任何文件、文件字节完全不变；未为 noop 提前短路。
4. **空/超范围抓取的错误消息**：`date` 远超最新数据导致 fake/数据源返回空个股帧时，给出 `数据尚未覆盖到请求日期 ...`（而非 `build_qfq_prices` 的"输入 DataFrame 为空"）；仍在覆盖窗口内但晚于最新共同交易日（如周末/节假日之后）同样给出该消息。
5. **`inf` 展示净化**：`status_book` 与 `promote_book` 返回的 metrics（及 `promoted` 事件 metrics）把 `inf/-inf/NaN` 净化为 `"inf"/"-inf"/None`；阈值判定用净化前原始值（`evaluate_promotion` 内部完成），不影响达标结论。
6. **CLI init 无 `--config-dir`**：按 brief 参数表未暴露该选项，CLI `init` 使用项目默认 `config/`（已用真实 `stages/尾盘绝技.signal.json` smoke）；测试中的宽松/严格门槛通过 `init_book(..., config_dir=...)` 注入 tmp 配置目录。
7. **`events.jsonl` 不写 error 事件**：硬失败在写盘前抛出，不在事件流追加 error；晋级检查仍保留对既有 `type == "error"` 事件的防御性拒绝闸门（测试 17 手工注入验证）。
8. **测试夹具跨度**：为满足 `validate_coverage(raw, ext_start_iso, target_iso)`（`ext_start = target - 120 自然日` 的 7 天容差），合成日线取 140 个工作日（远多于"预热 30 天"），覆盖首次运行日 `2024-06-25` 起的全部场景。
9. 既有 864 项测试与受保护模块零改动；全量 `-W error` 884 项全绿。

---

# Fix round 1（审查 3 项 Important + 1 条控制器裁定）

## 修改文件

- `bubble/paper.py`（仅修 3 处 + 文档字符串 + CLI parser/告警）
- `tests/test_paper_cli.py`（新增 5 项用例、扩展 2 项既有用例；原 20 项全部保留且未放宽）
- 本报告追加本节。未做 git commit。

## 修复内容

### 1. `validated -> pending_live` 同样执行晋级门槛与错误事件检查；CLI `init` 移除 `--status`
- `promote_book`：删除所有 `if book.status == "unvalidated"` 条件分支。**任何一次晋级**（`to == "validated"` 或 `to == "pending_live"`）都必须：
  1. `equity.csv` 非空且 `evaluate_promotion(...)["passed"] is True`（空净值 → 失败项 `"尚无净值记录"`；未达标 → 追加 `evaluation["failures"]`）；
  2. `events.jsonl` 中不存在 `type == "error"` 的事件（有则追加 `存在未处理错误事件（N 条）`）。
  失败统一 `ValueError("晋级条件未满足：" + "；".join(failures))`，不复制快照、不冻结原账本。`promote_book` docstring 同步更新。
- CLI：`build_parser()` 的 `init` 子命令移除 `--status`（不再暴露 brief 未列出的选项，无法通过 `init --status validated` 绕过门槛直通 `pending_live`）；`run()` 的 init 分支改为固定 `status="unvalidated"` 调用 `init_book`；`init_book(..., status=...)` 函数参数按 brief 保留（供内部/测试使用）。
- 本修复取代原报告"关注点 1"中关于 `validated -> pending_live` 不重复校验的隐含行为。

### 2. 默认日期（`date=None`）数据陈旧不再静默成功
- `run_book`：`date` 未显式给出且 `target_ts > candidate_end` 时，有效目标日仍回落到最新共同交易日（保留周末/非交易日回落的正常行为），但 summary 写入 `"target_covered": False`；数据覆盖到请求目标日（含 `date` 显式给出且 `<= candidate_end`）为 `True`。显式 `date > candidate_end` 仍按原逻辑 `ValueError("数据尚未覆盖到请求日期 ...")` 硬失败。
- summary（运行与 noop 两条路径）新增 `"target_covered"`、`"requested_date"`（请求目标 ISO）、`"data_end"`（最新共同交易日 ISO）；noop 由 `_noop_result(..., target_covered=, requested_date=, data_end=)` 接收。
- CLI `run()`：`run_book` 成功后（含 noop 返回 0 的路径）若 `target_covered is False`，向 **stderr** 打印一行：
  `告警：最新数据只到 YYYY-MM-DD（请求至 YYYY-MM-DD），可能是非交易日或数据尚未更新`；stdout 摘要与退出码 0 不变。

### 3. `cache_dir=None` 原样透传给 `fetch` / `fetch_daily`
- `run_book` 删除 `cdir = Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE_DIR`；个股与指数两次 `fetch_fn(..., cache_dir=cache_dir, ...)` 均原样透传（`None` = 不读写缓存，由 `sources.fetch_daily` 处理）。
- CLI `--cache-dir` parser 默认值保持 `str(PROJECT_ROOT/"data/cache")`（`DEFAULT_CACHE_DIR` 仍被 parser 默认使用），`run()` 仍以 `Path(args.cache_dir)` 传入。

## 新增 / 调整的覆盖测试

| 用例 | 覆盖点 |
|---|---|
| `test_promote_pending_live_enforces_threshold_and_empty_gate`（新） | `init_book(..., status="validated", cfg=严格门槛)`：空净值时无/有 `--confirm` 均拒绝（`尚无净值记录`）；跑 2 天后仍不达严格门槛 → `pending_live` 拒绝并列出 `交易日数不达标`/`完整平仓笔数不达标`；不复制、不冻结原 validated 账本 |
| `test_promote_pending_live_rejects_error_event_after_validated`（新） | 宽松门槛账本成功晋级 validated 后，在 validated 快照 `events.jsonl` 追加 `type=="error"` 事件 → `promote --to pending_live --confirm` 被拒（`未处理错误事件`），不复制不冻结 |
| `test_cli_run_error_returns_2`（扩展） | CLI `init --status validated` → argparse `SystemExit(2)`，不创建任何目录（原有用例断言全部保留） |
| `test_run_default_date_reports_target_covered`（新） | `date=None` + `today=交易日` 数据覆盖 → `target_covered=True`；`today=2024-06-22`（周六）数据只到 `2024-06-21` → `dates=["2024-06-21"]`、`target_covered=False`、`data_end`/`requested_date` 正确；同日再跑 noop 仍 `target_covered=False` 且日期字段保留 |
| `test_run_book_passes_cache_dir_none_through`（新） | `run_book(...)` 省略 `cache_dir` 与显式 `cache_dir=None` 两种调用，fake fetch 记录到的 `cache_dir` 均为 `None` |
| `test_cli_run_warns_when_default_date_data_stale`（新） | 固定 `bubble.paper.dt.date.today()` 为 2024-06-22（周六）：CLI `run`（不带 `--date`）返回 0、stdout 正常摘要与 `2024-06-21`、stderr 含 `告警：最新数据只到 2024-06-21（请求至 2024-06-22）` 与 `可能是非交易日或数据尚未更新`；同日再跑 noop 返回 0 且仍告警；today=2024-06-25（交易日，数据覆盖）时返回 0、stderr 无"告警" |

原有 20 项测试全部保留并通过；没有测试依赖 CLI `init --status`（该参数此前未被任何用例使用，新用例显式验证其被移除）。

## TDD 证据（RED / GREEN）

### RED（先加测试、未改实现）
命令：`python -m pytest -q -W error tests/test_paper_cli.py`
```
FAILED tests/test_paper_cli.py::test_run_default_date_reports_target_covered
FAILED tests/test_paper_cli.py::test_run_book_passes_cache_dir_none_through
FAILED tests/test_paper_cli.py::test_promote_pending_live_enforces_threshold_and_empty_gate
FAILED tests/test_paper_cli.py::test_promote_pending_live_rejects_error_event_after_validated
FAILED tests/test_paper_cli.py::test_cli_run_error_returns_2 - Failed: DID NOT RAISE
FAILED tests/test_paper_cli.py::test_cli_run_warns_when_default_date_data_stale
6 failed, 19 passed in 5.33s
```
（关键失败信息：`stale["target_covered"]` KeyError；`call["cache_dir"]` 为默认缓存 Path 而非 None；`pending_live` 门槛未拦截；CLI `--status` 未触发 SystemExit；stderr 告警为空 `''`。）

### GREEN（修复后）
```
python -m pytest -q -W error tests/test_paper_cli.py
.........................                                                [100%]
25 passed in 5.15s

python -m pytest -q -W error tests
........................................................................ [ 97%]
.........................                                                [100%]
889 passed in 18.27s
```
（全量 889 = 原 864 + 本轮前 20 + 本轮新增 5；原有断言零改动。）

