# SDD ledger — plan: docs/superpowers/plans/2026-12-20-bubble-回测引擎.md

 workspace: 非 git 仓库；本 ledger + 文件快照代替 commit/HEAD。
 execution: subagent-driven（每任务实现 + 独立审查）。
 model: 当前 Agent 工具不支持显式 model 参数；子代理继承会话默认模型，属于已知限制。

## Preflight scan

| 任务对 | 谁产出 → 谁消费 | 发现 |
| --- | --- | --- |
| Task1 → Task2 | `fetch_qfq` 统一 DataFrame → `build_qfq_prices` | 字段名一致；本地 CSV 无复权字段，Task2 不消费本地 CSV |
| Task2 + Task3 → Task4 | 前复权价格 + StageConfig → 撮合引擎 | Task2 产出 `open_qfq/high_qfq/low_qfq/close_qfq`；Task4 按此消费 |
| Task4 → Task5 | 成交记录 → 成本模型 | 裁定：Task4 的 `trades` 固定含 `date, side, price, shares`；Task5 按此消费 |
| Task4 → Task6 | BacktestResult → 报告 | 裁定：BacktestResult 固定含 `daily_equity, trades, equity_curve, max_drawdown, final_amount` |
| Task3 → Task4 | `entry_timing/exit_timing` → 成交时点 | 枚举 `尾盘/次日开盘` 一致 |
| Task1 自身 | 本地 CSV 与 akshare 双源 | 裁定：本地 CSV 标记 `adjust_available=False`，不用于复权 |

Ruling: Task4 的 `trades` 字段固定为 `date, side, price, shares` — 避免 Task5 成本模型猜字段 — 若猜错则成本算错。
Ruling: BacktestResult 固定字段 `daily_equity, trades, equity_curve, max_drawdown, final_amount` — 避免 Task6 报告猜字段 — 若猜错则报告缺项。
Ruling: 本地 CSV 无复权字段，只用于尾盘信号 — 前复权价格必须用 akshare qfq — 若混用则回测口径错误。
Ruling: 工作区非 git，无 commit/SHA/diff；审查直接读实现者写出的文件与报告 — 若强行按 git 流程会失败。
Ruling: 本地 CSV 实测为 GBK/GB18030 而非 UTF-8-sig；实现者加 GB18030 回退正确 — 若按错误编码读则 5368 个文件全乱码。
Ruling: 统一列以 brief 的 10 列为准（计划正文 9 列为笔误）— 若按 9 列则 source/snapshot_date 丢失。
Ruling: akshare 未安装，真实 qfq 接口未联网验证，测试用假实现 — 列为已知限制，后续需安装 akshare 后做一次真实数据冒烟测试。
Ruling: qfq 的 prev_close 首行 NaN 可接受，由撮合层处理 — 若撮合层不处理则首日信号异常。
Ruling: Task4 信号接口固定为 DataFrame 中的 `signal` 列（1=买入，0=卖出）；StageConfig 里的条件字段是声明性元数据，Task4 不解析表达式 — 若缺列则显式报错，不能静默零成交 — 若静默则回测无交易却被当作策略无效。
Ruling: 尾盘成交必须显式传 `signal_depends_on_close` 布尔；默认 None 且 timing=尾盘时报错 — 若默认 False 会引入未来函数。
Ruling: 成本“高于太平洋佣金”指佣金进入比例计费区间后严格更高；低成交额触底 5 元时两者相等是监管最低收费造成，不算违反 — 若强行拉开会破坏“最低 5 元”事实。

## Task progress

- Task 1: complete (review approved; controller verified `pytest -v -W error` → 7 passed; no git commit)
  - Deferred minors: (1) akshare 中文列名硬编码，版本差异可能 KeyError；(2) qfq prev_close 首行 NaN，下游需处理；(3) 缺文件/缺列错误路径测试未覆盖。
- Task 2: complete (fix round 1/5 addressed 1 important; reviewer re-review clean; controller verified `pytest -v -W error` → 15 passed)
  - Fix round 1/5: reverse-derivation path marked test-only and guarded — 1 addressed, 0 open.
  - Deferred minors: (1) snapshot_date attrs only written when column exists; (2) `.notna().all()` all-or-nothing on first-row NaN without 涨跌幅; (3) failure-branch tests sparse; (4) direct path treats window last row as base date, may differ from akshare anchor when window ends before latest trading day.
- Task 3: complete (fix round 1/5 addressed 3 findings; re-review clean; controller verified `pytest -v -W error` → 66 passed)
  - Fix round 1/5: type guards, signal_depends_on_close contract, 7-field parameterized tests — 3 addressed, 0 open.
  - Deferred minors: (1) stop_loss/take_profit units deferred to Task 4; (2) `Fake(str, Enum)` may still pass isinstance guard (re-review out-of-scope); (3) tail-close漏报仍依赖上游显式传参。
- Task 4: complete (fix round 1/5 addressed 1 critical + 2 important + 3 minors; re-review clean; controller verified `pytest -v -W error tests/` → 98 passed; no git commit)
  - **覆盖裁定（fix round 1/5）**：信号接口固定为 `df["signal"]`（1=买/0=卖），缺列/非法值报错；删除条件列名桥接与别名猜测。
  - **覆盖裁定（fix round 1/5）**：任一 timing 为 `尾盘` 时必须显式传 `signal_depends_on_close` bool，默认 None 报错；删除 df.attrs / stage 属性回退，不默认 False。
  - **覆盖裁定（fix round 1/5）**：首行无有效前收时尾盘撮合显式报错；优先消费上游 `prev_close_qfq` 列。
  - 裁定：trades 为 dict（`date, side, price, shares`），side 取 `buy`/`sell`；BacktestResult 为 frozen dataclass；`cost_hook` 传副本，不得污染固定字段。
  - 裁定：涨跌停阈值 9.7% 默认 / ST 5% / 创业板·科创板 20%，`board` 列或 `limit_threshold` 参数覆盖；脏价格 `errors="raise"` 不静默跳过。
  - 裁定：失败订单当日作废不顺延；`stop_loss/take_profit` 仅透传，止损止盈撮合不在 Task 4。
  - Deferred minors: (1) 信号表达式求值需后续模块；(2) high_qfq/low_qfq 仅校验未用于盘中触发。
- Task 5: complete (fix round 1/5 addressed 1 important; re-review clean; controller verified `pytest -v -W error tests/` → 115 passed)
  - Fix round 1/5: Pacific commission comparison boundary documented and tested — 1 addressed, 0 open.
  - Deferred minors: (1) slippage as additive cost, not price impact; (2) `commission_floor_turnover` divides by zero if rate=0 via dict override; (3) "免5" not modeled.
- Task 6: complete (final-review fix wave addressed 2 important; re-review clean; controller verified `pytest -v -W error tests/` → 132 passed)
  - Parked with ruling: stage 条件表达式未求值，CLI 用 `--signals` CSV 提供信号 — 属于后续“构思/信号生成”模块 — 若现在强做会超出第一版范围。
  - Parked with ruling: 首日尾盘买需上游提供 `prev_close_qfq` — 撮合层已显式报错，不是静默错误。
  - Parked with ruling: akshare 未安装，真实 qfq 链路未联网冒烟 — 安装需在 workspace 外改环境，等待用户授权；测试用 fake 已覆盖接口契约。
  - Deferred minors: 报告固定小数位可能四舍五入自定义费率。
  - Final-review fix wave: CLI board inference + `--board`/`--limit-threshold` + coverage validation — 2 addressed, 0 open.
  - Final-review deferred minors: (1) 报告“其他档位未生效”文案在 board=ST 时漏列主板档；(2) 北交所 30% 未纳入阈值表；(3) 满仓买入不预留费用导致 cash 可负；(4) signal CSV 缺交易日/重复日期未校验。
