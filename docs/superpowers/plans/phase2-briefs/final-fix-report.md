# 阶段 2 最终审查修复报告（单次修复波）

- 日期：2026-12-21
- 范围：最终审查 3 个 Important + 小项；未改动受保护 6 模块（`bubble/data.py`、`adjust.py`、`stage.py`、`formula.py`、`cost.py`、`main.py`），未做任何 git 操作。
- 结论：全部修复完成；全量 `python -m pytest -q -W error tests` → **902 passed**（原 892，新增 10 条测试；无失败、无告警）。

## 改动文件

| 文件 | 说明 |
|---|---|
| `bubble/paper.py` | Important 1/2/3 全部实现、小项（init 一致性、倒退前移、模块 docstring、CLI/`__all__`） |
| `tests/test_paper_cli.py` | 新增 10 条测试；更新 2 条因新语义/新子命令必然变化的既有断言（硬失败文件快照、parser choices） |
| `docs/stage2-runbook.md` | §1.4 / §3.1 / §3.4 / §5.1 / §5.2 / 新增 §5.3 / §6.2 / §6.3 / §6.5 / §6.7 / 附录命令表 |

## Important 1 — 前复权基准漂移守卫

修法：
- `BookConfig` 增加可选字段 `qfq_anchor: dict | None = None`（`bubble/paper.py:271`），由 `_normalize_qfq_anchor`（`bubble/paper.py:214`）校验恰含 `{"date","close_qfq"}`、日期规范 `YYYY-MM-DD`、收盘有限正数。
- `book.json` 序列化含 `qfq_anchor`（`_book_payload`）；`load_book` 对旧文件缺失该字段兼容为 `None`（`_BOOK_JSON_OPTIONAL_KEYS`，`bubble/paper.py:1532`；其余字段仍严格校验，未知字段仍报错）。
- 每个成功运行日写盘时 `replace(book, ..., qfq_anchor={"date": day_iso, "close_qfq": today_close_qfq})`（`bubble/paper.py:3016`、`:3040`；`today_close_qfq` 即 `equity_row` 盯市所用当日 qfq close），随后 `_save_book` 原子落盘。
- `_check_qfq_anchor`（`bubble/paper.py:2661`）在 `run_book` 拿到 `qfq` 帧、覆盖校验后、构造任何 `DayData`/写盘前调用（`bubble/paper.py:2851`）：锚定日缺行 → `ValueError` 点名锚定日；`abs(now-anchor) > 1e-6 * max(1.0, abs(anchor))` → `ValueError`，消息含"前复权基准变动/疑似除权除息，需人工处理"。失败不写行、不推进 `last_run_date`，并按 Important 2 记一条 error 事件。

新增测试（`tests/test_paper_cli.py`）：
- `test_qfq_anchor_saved_updated_daily_and_old_book_compatible`：day1 保存 anchor 且落盘 JSON；noop 不算错误且不写 error；day2 anchor 逐日更新；删除 `qfq_anchor` 字段的旧 `book.json` 可加载为 `None`。
- `test_qfq_anchor_drift_guard_blocks_run`：把 day2 之前所有历史价格 ×0.5 模拟除权 → day2 抛 `ValueError` 且含指定字样；`last_run_date`/`trading_days`/`anchor`/equity 行数不变、无 `.lock`、恰好一条 error 事件。
- `test_qfq_anchor_missing_date_raises`：锚定日不在 qfq 帧 → 点名日期并记 error。

## Important 2 — 硬失败写 error 事件 + `ack-error` + status/promote 口径一致

修法：
- `run_book` 在定位并加载账本后，最外层业务逻辑（日期解析/倒退校验/一致性自检/取数/覆盖/广度/step/写盘）包在单个 `try/except (ValueError, OSError)`（`bubble/paper.py:2712` 起）；`except` 中调用 `_append_run_error_event`（`bubble/paper.py:2026`）最佳努力追加恰好一条 `{"date", "type": "error", "stage": "run", "message": str(exc)}`，随后原样重抛。记录失败被吞掉且不重试，避免同一失败重复追加；只追加事件，不改 state/book/CSV、不推进 `last_run_date`。noop 不进入错误分支；`find_book`/参数解析失败无账本不写；锁冲突不写；`load_book`/`load_state`/冻结/待实盘/状态目录不一致这些"运行前置拒绝"在错误记录层之前，不写 error。
- 公共助手 `unhandled_error_events(events)`（`bubble/paper.py:2047`，已加入 `__all__`）：最后一个 `error_ack` 之后仍存在的 `error` 事件（无 ack 则全部）；返回 dict 浅拷贝列表。
- 新函数 `ack_error(paper_root, book_id, *, today=None)`（`bubble/paper.py:3323`）：持锁读取 `events.jsonl`，有未处理错误时追加一条 `{"date": today, "type": "error_ack"}`，返回 `{"book_id","date","acked","acked_errors"}`；无未处理错误时不追加（`acked=0`，幂等）。
- 新 CLI 子命令 `ack-error --book <id> [--paper-root]`（parser `bubble/paper.py:3459`；执行分支 `:3622`）：已确认则打印 `已确认 N 条未处理错误事件（账本 ...，确认日期 ...）；账本现在可重新评估晋级`，否则打印"没有未处理错误事件，无需确认"，均返回 0。
- `promote_book`（`bubble/paper.py:3198`）闸门改为 `unhandled_error_events`：失败消息 `存在未处理错误事件（N 条，请排查后执行 ack-error 确认）：<date> <message>；...`；保留 6 项数值评估与先决条件检查。
- `status_book`（`bubble/paper.py:3107`）：返回增加 `"unhandled_errors"`；`promotion` 保留原 6 项 checks 顺序并追加第 7 项 `{"key":"no_unhandled_errors","label":"无未处理错误事件","passed": not unhandled,"actual": len(unhandled),"threshold":0}`；`promotion["passed"] = numeric_passed and not unhandled`；`promotion["numeric_passed"]` 记录原 6 项结论；有未处理错误时 `failures` 追加提示（含 `ack-error` 与 date/message）。无净值记录时保持 `promotion=None`、`note="尚无净值记录"`，顶层 `unhandled_errors` 仍返回。
- CLI `status` 在晋级评估后固定打印 `未处理错误事件：无` 或 `未处理错误事件：N 条（排查后执行 ack-error 确认，方可恢复晋级资格）` + 最近最多 5 条日期/message。

新增/更新测试：
- 更新 `test_hard_failure_missing_breadth_does_not_advance`：硬失败时 book/state/equity/trades/orders 字节不变，仅 `events.jsonl` 追加恰好一条 `type=="error","stage":"run"`，`last_run_date`/CSV 不变。
- 更新 `test_paper_module_main_entry`：parser choices 增加 `"ack-error"`。
- 新增 `test_hard_failure_error_event_status_promote_and_ack_flow`（完整闭环：成功→硬失败记一条 error→status 第 7 项 False/passed False/numeric_passed True/failures 提示→CLI status 打印→promote 拒绝并列出 date/message→CLI `ack-error`→status 恢复 passed True→再次 ack 幂等→promote 成功且复制体无 `.lock`→validated 继续运行成功后再次失败→再度未处理、status passed False）。
- 新增 `test_unhandled_error_events_definition`（helper 边界）、`test_ack_error_without_errors_is_noop`（无错误时 CLI 返回 0、打印无需确认、不追加事件）。

## Important 3 — 账本启动一致性自检 + 排他锁

修法：
- `_check_book_consistency`（`bubble/paper.py:2622`）在 `run_book` 加载 book/state 后、取数前调用（`bubble/paper.py` 中 `run_book` 内 `_check_book_consistency(book_dir, book)`，位于 `_build_specs_for_book`/fetch 之前）：
  - `last_run_date is None` → `equity.csv` 必须 0 行；非空 → `ValueError`；
  - 否则 `equity.csv` 必须非空、末行 `date` 严格等于 `last_run_date`、行数 == `trading_days`；否则 `ValueError`，消息均含"账本不一致（可能上次写入中断），需人工核对"；该错误在错误记录层内，按 Important 2 写一条 error。
- 排他锁：`_acquire_book_lock`（`bubble/paper.py:1990`，`os.open(..., O_CREAT|O_EXCL|O_WRONLY)` 写入 pid/时间）与 `_release_book_lock`（幂等删除）；`run_book`、`promote_book`、`ack_error` 全程持锁，`finally` 释放。锁已存在 → `ValueError("账本正被另一个进程使用（锁文件 …）…")`；锁冲突在错误记录层之前抛出，**不写 error 事件**、不取数、不改文件、不删除他人的锁。`promote_book` 的 `shutil.copytree` 使用 `ignore=shutil.ignore_patterns(".lock")`，避免复制体残留锁。
- 失败（含一致性/前复权/广度/写盘）后 `finally` 释放本进程锁；noop 也持锁后释放，6 个账本文件字节不变。

新增测试：
- `test_run_consistency_self_check_rejects_corrupted_ledger`：三种损坏（last_run_date 空但 equity 有行、trading_days 行数不一致、末行日期不一致）→ 抛 `ValueError`、不调用 fetch（`env.calls` 不变）、不推进、无 `.lock`；第一种还验证写了一条 error。
- `test_book_lock_conflict_and_release`：预置 `.lock` → run/promote/ack-error 均拒绝且不 fetch、不写事件、不删他人锁、不复制；人工删除残留锁后 run 成功且 `.lock` 消失；失败后 `.lock` 也被清理。

## 小项

- `init_book` 校验 `--spec` 与 `stage_map` 一致（`bubble/paper.py:2368`）：`stage_map["bull"]` 非 None 时比较解析后路径，不一致 → `ValueError` 说明"实际执行的是 stage_map 下的信号定义"；bull 为 null 时只校验 `spec_path` 可用。现有测试的 config_dir 均指向同一 spec，无需其它改动。新增 `test_init_rejects_spec_mismatch_with_stage_map`（含 bull=null 可用分支）。
- `run_book` 显式 `date` 倒退校验前移到解析 date 后、取数前（`run_book` 内 `error_date = target_iso` 之后），立即 `ValueError("不允许倒退重跑…")`，不再先 fetch；仍按 Important 2 记 error。新增 `test_backwards_date_rejected_before_fetch_with_error_event`。
- `bubble/paper.py` 模块顶部 docstring 改为完整模块说明（纯函数内核 + 账本 IO 与生命周期 + CLI 三部分）。
- `docs/stage2-runbook.md`：硬失败写 error 事件、`ack-error` 用法（新增 §5.3）、`status` 第 7 项与 `unhandled_errors`/`numeric_passed`、前复权基准漂移守卫与人工处置、`.lock` 与"账本不一致"排障（含残留锁确认后手动删除）、`init --spec` 必须与 stage_map 一致、CLI 选项/附录补 `ack-error` 及新报错速查。

## RED / GREEN 摘要

- 新增行为测试按最终修复语义编写；实现后全部 GREEN（见上）。
- 实现过程中既有两条断言因语义变化必然 RED，已按新语义更新后 GREEN：
  - `test_hard_failure_missing_breadth_does_not_advance`：旧断言要求 `events.jsonl` 字节完全不变；新语义要求多恰好一条 error → 改为逐文件断言 + 事件新增断言。
  - `test_paper_module_main_entry`：旧 choices 集合不含 `ack-error` → 补上。
- 最终命令与输出：
  - `python -m pytest -q -W error tests/test_paper_cli.py` → `35 passed`
  - `python -m pytest -q -W error tests` → `902 passed in 23.32s`

## 遗留 / 顾虑

1. 前复权锚定日必须落在本次抓取区间 `[target - max(120, required_total*2+10) 自然日, target]` 内；若账本停跑超过约 120 自然日，锚定日会缺行并按设计硬失败，需要人工核对/调整抓取区间，不能静默继续。这是有意的安全失败。
2. 运行前置拒绝（`load_book`/`load_state` 失败、冻结账本、`pending_live`、目录与 `book.json` status 不一致）不写 error 事件；它们是"不可运行"保护而非账本运行中的硬失败。锁冲突按需求不写事件。`status_book` 为只读查询未加锁。
3. 进程被强杀时 `.lock` 会残留（O_EXCL 语义使然），需按 runbook 确认无进程使用后手动删除；`ack-error` 在无未处理错误时不追加 `error_ack`（需求允许"提示无需确认"），保持事件流干净。
4. 多日补跑中若第 k 天成功、后续失败：book/anchor 停在第 k 天，error 事件 date 记目标日；后续协议一致（一致性自检通过、anchor 匹配第 k 天）。
