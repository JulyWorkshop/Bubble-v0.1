# Task 4 报告：永久组合账本 IO、CLI、回测 + TWR

- 任务：Bubble V0.1 Stage 3 / Wave 2 / Task 4（共享任务板 `task-9`）
- 实现者：`impl-perm-cli`
- 状态：**DONE（fix round 1 + fix round 2）**——首轮独立审查 3 个 Important 已修复并复测：① 指数缺口（ETF 有行而指数缺该日）硬失败；② 起点/终点真实日历边界（回看 30 天，不再用 7 天启发式；终点必须为实际且有数据的指数交易日）；③ 实盘长假前最后交易日的月末检查（`unverified_tail` 持久化 + 下次 run 重放补检，pending 于节后首日开盘执行）。**fix round 2 残留 Important**（回看有效但指数缺起点后若干交易日/整月时仍静默挪首处理日）已修复：ETF 取数下界提前到请求起点（非交易日为前一个指数交易日），ETF 日期并集**从 requested start 起**与指数日历比对 → 起点缺口硬失败；并补 `_noop_run_result` 的 `replayed_tail_month_end`/`unverified_tail`、auto 模式回看起点截到缓存最小日、CLI run/status 显示待确认尾部。Task 8 负责正式真实报告。
- 依据：`docs/superpowers/plans/phase3-briefs/task-4-brief.md`；设计 §10.3–§10.5、§11.2、§14、§17；Task 3 报告纯核心契约；Task 2 报告 §9 集成清单；`github-research-accounting.md` §3(a)（TWR 公式参考，未复制任何受限代码）。
- 范围：只改/新建 `bubble/permanent.py`（末尾追加）、`tests/test_permanent_cli.py`、`tests/test_permanent_backtest.py`、本报告。未改其他任务文件/既有测试/`config/`/`scripts`/受保护模块；未安装依赖；未 `git init/commit`；未派生子代理。真实缓存只读、未写 `data/portfolio/`、`data/cache/`、`data/derived/`。fix round 1 同样只动上述 4 个文件；真实缓存回测输出只写系统临时目录并在核对后删除。

## 1. 交付文件

| 文件 | 规模 | 说明 |
|---|---:|---|
| `bubble/permanent.py` | 245,612 bytes / 5,627 行（Task 4 追加约 4,060 行） | 保留 Task 3 纯内核不动；末尾追加账本 IO、初始化/运行/状态/确认错误、数据校验、qfq 锚点、现金收益、TWR、回测、Markdown、CLI。fix round 1 新增/修改：起点回看与终点校验（`_index_fetch_start`/`_resolve_start_boundary`/`_backtest_calendar`）、指数-ETF 日期并集校验（`_check_etf_dates_within_calendar`）、`unverified_tail` 补检与重放、auto 模式下缓存已覆盖请求日时地平线截到缓存已有范围、模块/函数文档与动态 Markdown 标题；删除死代码 `_ansi`。**fix round 2**：ETF 取数下界提前（请求起点/其前一个指数交易日，run 与 high-level backtest）、并集校验范围改为 `[requested start, target/end]`（run、纯 backtest、high-level）；`_noop_run_result` 补 `replayed_tail_month_end`/`unverified_tail`；`_index_fetch_start` auto 模式截到缓存最小日；`_print_tail_note` + CLI run/status 显示待确认尾部。新增 import：argparse/csv/io/os/re/shutil/statistics/sys/tempfile/warnings、`replace`、`fund_data`/`sources`。 |
| `tests/test_permanent_cli.py` | 73,063 bytes / 1,709 行；45 个 `test_*` 函数 → **66 个用例**（含参数化） | fix round 0 覆盖 init/run/status/ack-error、首跑无上限、10 天补跑上限、字节不变 no-op、覆盖/缺失/NaN/停牌、qfq 锚点、现金收益覆盖/回退、严格 cache 不触网、锁/一致性、CLI 端到端。fix round 1 新增 6 例：ETF 有行而指数缺日硬失败；数据头部缺失起点被拒；真实形状春节长假起点（2025-01-28）接受且首处理日=节后首日；目标略超数据被拒；`unverified_tail` 跨春节补检第 12 个月末并触发 pending、节后首日 02-05 开盘执行（再取到 02-28 时第 13 个月末再触发）；月中未验证尾部不误补检。**fix round 2 新增 3 例**：回看有效但指数缺 01-02/01-03（ETF 有行）→ 硬失败且 ETF 从 2025-01-01 起取；回看有效但整月 2025-01 缺失（ETF 有行）→ 硬失败；noop 结果含 `replayed_tail_month_end`/`unverified_tail` 且 CLI run（无操作）/status 显示待确认尾部。全部 tmp_path + 注入 fake；不联网、不写真实数据。 |
| `tests/test_permanent_backtest.py` | 43,316 bytes / 1,028 行；23 个 `test_*` 函数 → **23 个用例** | fix round 0 覆盖 TWR 向量/回撤分离/零资本/年化/波动、主分支 4750、固定分支 100k+monthly 0+is_contribution_day=False、年度/压力年、无未来函数、510300 基准、现金收益标签、严格 cache 回测 CLI、JSON/Markdown。fix round 1 新增 4 例：指数缺口（ETF 有行而指数缺日）硬失败；回测起点回看/头部缺失与长假起点；end 超出数据 3 天/非交易日均报错（不静默缩短）；完整指数帧正确判定长假前最后交易日 2025-01-27 月末并触发第 12 个月末再平衡。**fix round 2 新增 2 例**：回看有效但指数缺 01-02/01-03（ETF 有行）→ 纯回测与 high-level `run_backtest` 均硬失败；整月 2025-01 缺失（ETF 有行）→ 两者均硬失败；均验证 ETF 取数下界为 2025-01-01（前一个指数交易日）。 |
| 本报告 | — | 接口/文件 schema/公式/验证证据/集成说明/决策与遗留。 |

未触碰：`bubble/cost.py`、`engine.py`、`paper.py`、`risk.py`、`risk_study.py`、`household.py`、`sources.py`、`fund_data.py`、`config/permanent_portfolio.json`、`tests/test_permanent.py`、既有测试、计划/台账。工作区非 git，未初始化/提交。

## 2. 验证证据

解释器：`& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error -p no:cacheprovider ...`

| 验证 | 结果 |
|---|---|
| TDD RED（实现前先写两测试文件） | `74 failed`（新 API 尚不存在）|
| 目标测试（fix round 0） | `tests/test_permanent_cli.py tests/test_permanent_backtest.py` → 74 passed |
| 目标测试（fix round 1） | 同上 → 84 passed（+10 例边界/缺口/月末补检）|
| 目标测试（**fix round 2 最终**） | 同上 → **89 passed in 8.78s**（+5 例起点缺口/整月缺失/noop+CLI 尾部显示）|
| 纯内核 + 数据 + 新测试回归（fix round 2） | `tests/test_permanent.py tests/test_fund_data.py tests/test_permanent_cli.py tests/test_permanent_backtest.py` → **428 passed in 11.57s**（Task 3 的 195 内核用例 + Task 2 的 144 数据用例未受追加影响；423→428）|
| 全量（**fix round 2 最终复跑**） | `tests` → **1794 passed in 39.59s**（0 failed；`-W error`；含并行队友测试与两轮新增 15 例；fix round 0=1736、fix round 1=1787）|
| 真实缓存回测（非单测冒烟，**fix round 2 重跑 + 网络守卫**） | `--source cache` 与 `--source auto` 均只读命中缓存（测试脚本把 `fund_data._load_baostock`/`sources._load_baostock`/`sources._load_akshare` 替换为抛错函数，仍成功）：区间 2015-01-05~2025-03-31，实际处理 **2488** 个指数交易日；指数取数窗口 2014-12-06~2025-03-31（含起点前回看）= **2506** 行；4 只 ETF 各 2488 行（`source=baostock`、snapshot `2026-12-21`）；**主/固定分支全部数字与 fix round 0/1 完全一致**（见 §9）|
| 真实缓存账本小样本冒烟（临时目录，已删） | fix round 0：`init --initial-capital 9500` → `run --date 20250131` 返回 2（2025-01-31 真实休市；error 1 条、不推进）→ `run --date 20250214 --source cache` 成功补齐 2025-01-02~02-14（26 日；1 月末=2025-01-27）；ack 正常。fix round 1 追加：start=2025-01-28/2024-02-09/2022-01-29 分别首处理 2025-02-05 / 2024-02-19 / 2022-02-07；start=2025-01-02 跑到 2025-01-27 → `month_end_check` 日期 **2025-01-27**；start=2014-01-02 接受、start=2014-01-01 拒绝。**fix round 2 复验（网络守卫下）**：`auto` 与 `cache` 的 start=2025-01-28 → 02-14 均成功（首日 2025-02-05、贡献 4750、ETF 取数下界 2025-01-27）；start=2014-01-02（缓存首日）`auto` 成功（回看截到缓存最小日、不联网、1 月末 2014-01-30 正确）；start=2025-01-02 → 2025-01-27 `cache` 月末检查正常。临时目录/输出文件已删，`data/portfolio/` 为空 |

开工时全量观察：`1573 passed, 14 failed`，14 个失败全部为 `tests/test_risk_paper.py`（并行队友 `impl-paper-risk` 正在改 `paper.py` 的瞬态，与本任务无关）；Task 4 fix round 0 收尾 1736、fix round 1 收尾 1787、fix round 2 收尾 **1794 passed**（含本任务两轮新增 15 例 + 并行队友新增）。既有 902 项与 Task 2/3 测试未改。

## 3. 账本文件与 schema

目录：`<portfolio_root>/<portfolio_id>/`；默认根 `PERMANENT_ROOT = PROJECT_ROOT/data/portfolio/permanent`。`portfolio_id` 必须匹配 `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`（ASCII）；`init` 拒绝已存在目录（含空目录）、不覆盖、不留半成品（失败清理本次新建目录）。`.lock` 是**写操作期间的排他锁**（`O_CREAT|O_EXCL`，内容 pid/time；`run`/`ack-error` 短暂持有；`init`/`status` 不创建/不持有）；操作结束即删除，静止账本目录没有 `.lock`（与 `paper` 一致；残留锁需人工确认后删除）。

### 3.1 `portfolio.json`

```json
{
  "schema": "bubble.permanent.portfolio.v1",
  "portfolio_id": "P1",
  "created_date": "2026-12-21",
  "start_date": "2025-01-02",
  "last_run_date": "2025-02-14",
  "trading_days": 26,
  "config": { ... PermanentConfig.to_dict() 的 10 个键（总口径） ... },
  "qfq_anchors": { "510880": {"date": "2025-02-14", "close_qfq": 2.93}, "...": {} },
  "cash_yield_source": "file|fallback|mixed|null",
  "cash_yield_last_run_source": "file|fallback|null",
  "cash_yield_sources_used": ["fallback", "file"],
  "cash_yield_fallback_annual_yield": 0.015,
  "cash_yield_path": "…/data/derived/cash_yield.csv",
  "cash_yield_last_run_missing_dates": [],
  "unverified_tail": null
}
```

- `config` 是 `config/permanent_portfolio.json` 的**10 键快照**；`config.initial_capital` 被 `init --initial-capital` 覆盖为核心层金额（= 总初始资金×95%，若家庭层有拆分；核心层 100% 入核心，不再乘 95%）。`monthly_total` 仍为 5000（总口径）；核心月供由 `core_share` 派生 4750。
- `qfq_anchors`：每只 ETF 上次成功运行日的 `close_qfq`；init 为 `{}`；每次成功 run 全部覆盖为最后处理日。`last_run_date=None` 时必为 `{}`；之后必须对 `config.etf_codes` 全部齐全且 `date == last_run_date`。
- `cash_yield_source` 为**全账本口径**：`file`（历次 run 全部 file）、`fallback`（全部 fallback）、`mixed`（不同 run 用过不同来源）、`null`（尚未 run）。逐 run 真实来源在 `cash_yield_last_run_source` 与 `run` 事件中。
- `cash_yield_path` 记录实际使用的路径（未传时为 `fund_data.DEFAULT_CASH_YIELD_PATH`）。
- `unverified_tail`（fix round 1 新增；init=`null`）：仅当本次 run 的**最后处理日 = 当前数据最后一个指数交易日，且不是自然月末**（当时无法确认是否为月末，如春节前最后交易日 2025-01-27 数据只到当日）时写入：
  `{"date": "2025-01-27", "state_before": {…PermanentState 四字段…}, "is_first_day": bool, "is_contribution_day": bool, "cash_yield_rate": float}`。
  下次 run 取到更晚指数数据后：若下一指数日落在**下月** → 确认该日为月末，用 `state_before` 重放该日 step（纯函数、确定性）仅补 `month_end_check/boundary_breach/rebalance_triggered` 事件、更新 `equity.csv` 该行 `months_outside_band` 与 `state.months_outside_band/pending_orders`；若生成 pending，则在节后首个交易日（本次 `dates_to_run[0]`）开盘执行。若下一指数日仍在同月 → 该日不是月末，不补检。每次成功 run 后重算 `unverified_tail`（最新最后一日未验证则写入，否则 `null`）。一致性自检校验其形状（date==last_run_date、state_before 合法、flags/rate 合法）。

### 3.2 `state.json`（核心四字段，Task 3 契约）

```json
{"cash": 10800.88, "positions": {"510880": [{"buy_date":"2025-01-02","shares":800,"cost":...}], "...": []},
 "pending_orders": [], "months_outside_band": 1}
```

键集严格为 4 字段；`positions` 始终含配置全部 ETF 代码；`pending_orders` 为 `[]` 或单条 `full_rebalance` intent。`init` 种子 `cash = initial_capital`、空仓、无 pending、计数 0。

### 3.3 CSV

- `equity.csv`（**13 列**，表头顺序固定）：`date,cash,stock_value,bond_value,gold_value,equity,stock_weight,bond_weight,gold_weight,cash_weight,cash_yield,months_outside_band,twr`。
  - 前 10 列即核心 `EQUITY_COLUMNS` 值（`equity_row` 本身仍 10 键、未改）。
  - `cash_yield`：当日日初现金利息**金额（元）**（首日恒 0；`rate=0` 或日初现金为 0 时 0）；来自核心 `cash_yield` 事件。
  - `months_outside_band`：当日收盘后的 `state.months_outside_band`。
  - `twr`：自账本起点链接的**累计 TWR 收益率**（小数；0.05 = 5%；首日 = 首日收益；零资本日保持不变）。
  - 浮点用 `repr` 全精度；每行 `equity = cash + stock_value + bond_value + gold_value`；`equity>0` 时权重合计≈1。
- `trades.csv`：`TRADE_COLUMNS`（`date,code,asset_class,side,price,shares,cost,reason`）原样。
- `orders.csv`：`ORDER_COLUMNS`（`order_date,exec_date,code,asset_class,side,shares,status,reason`）原样；`shares` 为实际成交股数，expired 为 0。
- `cashflows.csv`：`CASHFLOW_COLUMNS`（`date,kind,amount`）；`kind ∈ {initial, contribution}`；无提现。核心月供固定 `4750`（=5000×0.95）；主动仓 250 从不出现在此文件/本账本。

### 3.4 `events.jsonl`

每行一个严格 JSON（`allow_nan=False`）。保留核心全部事件（`cash_yield/order_generated/order_filled/order_expired/trade/trade_skipped/initial/contribution/month_end_check/boundary_breach/rebalance_triggered`，顺序见 Task 3 报告 §5.6），并追加账本事件：

| type | 字段 | 何时 |
|---|---|---|
| `run` | `date`(=to_date), `from_date`, `to_date`, `days`, `trading_days`, `cash_yield_source`, `cash_yield_fallback_annual_yield`, `cash_yield_missing_dates`, `target_covered`, `requested_date`, `data_end`, `equity`, `cash`, `replayed_tail_month_end`(bool) | 每次成功且非 no-op 的 run **恰好一条**，放在该批核心事件之后；no-op 不追加 |
| `error` | `date`, `type:"error"`, `stage:"run"`, `message` | 失败时**恰好一条**；纯参数/入口错误（未知 source、cache+refresh、cache 无目录、非法 id、账本不存在、锁冲突）不写；显式 date 早于 start/last、非交易日、超出覆盖等日期校验错误**会写**（发生在锁内/账本加载后）；不推进任何 state/CSV/portfolio |
| `error_ack` | `date`, `type:"error_ack"`, `acked` | `ack-error` 时若有未处理错误，恰好一条；无未处理错误不追加（幂等、字节不变） |

未处理错误 = 最后一个 `error_ack` 之后仍存在的 `error`（`unhandled_error_events`）。未处理错误**不阻塞**后续 run（与 `paper` 一致）；`run` 结果带 `unhandled_errors` 数量、`status` 全量列出、CLI 会提示；`ack-error` 解除。事件文件按行追加后整体原子重写（等价于追加，避免半行）。

### 3.5 原子性 / 一致性

- 每个文件：同目录临时文件 + `flush` + `fsync` + `os.replace`（UTF-8/LF）。
- 一次 run：先在内存完成**全部**日期 step、行校验、事件/CSV/JSON 严格序列化，再按 `equity → trades → orders → cashflows → events → state → portfolio` 顺序逐个原子替换。任何日期 step/数据/校验失败 → 不写任何账本文件（只追加一条 error 事件）。若本次对 `unverified_tail` 做了月末补检，`equity.csv` 的末行（旧尾部日）`months_outside_band` 先原位替换为补检后的值，再追加新日期行；补检事件追加在上一 run 事件之后、本批新日期事件之前（事件 `date` 均为正确日期；上一 run 的 `run` 事件不重写）。
- 启动一致性自检（`load`/`run` 取数前、`status` 也做；只读）：7 文件齐全；portfolio schema/id/日期/`trading_days`/锚点形状/`unverified_tail` 形状；state 四字段/仓位 lot/现金/计数；`equity.csv` 行数==`trading_days`、末行 `date`==`last_run_date`、日期严格递增且 ≥`start_date`、每行 `equity==分项和`、权重和、`cash_yield`/`twr` 有限、末行 `cash`==`state.cash`、末行 `months_outside_band`==`state.months_outside_band`；无权益行时不得有交易/委托/现金流；trades/orders/cashflows 日期都在 equity 日期集内且字段合法；`initial` 只允许首日一次；events 形状/日期；**用 equity+cashflows 复算 TWR 必须与缓存 `twr` 一致**（1e-9 相对容差）。任一项失败 → `ValueError("账本不一致（可能上次写入中断），需人工核对：…")`；`run` 还会追加一条 error（不取数、不推进）。
- 多文件替换不是单事务：若进程在替换中途崩溃，下一次启动的一致性自检会拒绝继续（需人工核对/恢复），不会静默用半截账本。

## 4. 公开 API（最终签名）

```python
# 常量
PORTFOLIO_JSON, STATE_JSON, EQUITY_CSV, TRADES_CSV, ORDERS_CSV, CASHFLOWS_CSV, EVENTS_JSONL, LOCK_FILE
LEDGER_FILES: tuple[str, ...]                 # 7 个文件（不含 .lock）
LEDGER_EQUITY_COLUMNS: tuple[str, ...]        # EQUITY_COLUMNS + ("cash_yield","months_outside_band","twr")
PORTFOLIO_SCHEMA = "bubble.permanent.portfolio.v1"
BACKTEST_SCHEMA  = "bubble.permanent.backtest.v1"
DEFAULT_CACHE_DIR = PROJECT_ROOT / "data" / "cache"
MAX_CATCH_UP_DAYS = 10
FIXED_CAPITAL_INITIAL = 100000.0
DEFAULT_BACKTEST_START = "2015-01-05"; DEFAULT_BACKTEST_END = "2025-03-31"
BENCHMARK_CODE = "510300"; STRESS_YEARS = (2015, 2016, 2018, 2022)

# 账本
def init_portfolio(portfolio_root, portfolio_id, *, start_date, config_path=None,
                   initial_capital=0.0, today=None) -> dict
def run_portfolio(portfolio_root, portfolio_id, *, date=None, source="auto", refresh=False,
                  cache_dir=DEFAULT_CACHE_DIR, cash_yield_path=None, today=None,
                  index_fetcher=None, etf_fetcher=None, cash_yield_loader=None) -> dict
def status_portfolio(portfolio_root, portfolio_id) -> dict          # 只读、不加锁
def ack_portfolio_error(portfolio_root, portfolio_id, *, today=None) -> dict
def unhandled_error_events(events) -> list[dict]

# TWR / 回测
def compute_twr_metrics(equity_rows, cashflow_rows=None) -> dict
def run_permanent_backtest(config, etf_frames, *, start_date, end_date,
                           initial_capital=0.0, monthly_total=None, cash_yield=None,
                           cash_ytd_yields=None, index_frame=None,
                           benchmark_code=BENCHMARK_CODE, branch="main") -> dict
def run_backtest_branches(config, etf_frames, *, start_date, end_date, cash_yield=None,
                          cash_ytd_yields=None, index_frame=None,
                          main_initial_capital=0.0, main_monthly_total=None,
                          fixed_initial_capital=FIXED_CAPITAL_INITIAL,
                          benchmark_code=BENCHMARK_CODE) -> dict
def run_backtest(*, portfolio="backtest", start_date=DEFAULT_BACKTEST_START,
                 end_date=DEFAULT_BACKTEST_END, initial_capital=0.0, monthly_total=None,
                 core_share=None, config_path=None, source="auto", refresh=False,
                 cache_dir=DEFAULT_CACHE_DIR, cash_yield_path=None, json_out=None,
                 markdown_out=None, benchmark_code=BENCHMARK_CODE,
                 index_fetcher=None, etf_fetcher=None, cash_yield_loader=None,
                 today=None) -> dict
def render_backtest_markdown(report) -> str

# CLI
def build_parser() -> argparse.ArgumentParser
def run(argv=None) -> int
def main(argv=None) -> int
```

- **可注入 fake（测试/离线）**：`run_portfolio` 的 `index_fetcher / etf_fetcher` 签名 `(code, start_iso, end_iso, *, source, refresh, cache_dir) -> DataFrame`；`cache_dir` 传缓存**根**（默认 ETF 自动用 `<root>/etf_bs/`、指数用 `<root>/index/`）；`cash_yield_loader(path, fallback_annual_yield) -> fund_data.CashYield`。`run_backtest` 接受同样的三个注入参数（fake 不写缓存）。默认加载器为模块级 `_default_index_fetcher` → `sources.fetch_daily(..., asset="index", source=..., cache_dir=..., refresh=..., validate=False)`；`_default_etf_fetcher` → auto 调 `fund_data.fetch_etf_qfq_baostock`（`fetch_etf_qfq_baostock` 模块别名可 monkeypatch）/ cache 走自有严格只读；`_default_cash_yield_loader` → `fund_data.load_cash_yield`。**调用端点（fix round 2 起）**：指数请求为 `[start_date-30 自然日（cache 截到缓存最小日；auto 在缓存存在时也截到缓存最小日）, 请求日/回测终点所在自然月末+20 天（cache 截到缓存最大日；auto 在缓存已覆盖请求日时截到缓存已有范围）]`；**ETF 请求下界 = 请求起点（若它是指数交易日）否则其前一个指数交易日**（即 `etf_start` 为 `start_ts` 或前一个指数日；非交易日/缺口起点时向前多取一个交易日，避免隐藏 `[start, first_processed)` 的 ETF 行；cache 下该下界是可用缓存范围内的交易日），上界为 `effective_target / end_date`。fake 可忽略区间直接返回全帧（`_validate_index_frame` 会按请求窗口裁剪；起点边界由返回日历的回看覆盖判定）；若 fake 返回的指数帧从 start 之后才开始且 start 不在帧中，会被拒绝。
- `init_portfolio` 返回摘要 dict：`portfolio_id, portfolio_dir, portfolio_root, start_date, initial_capital, created_date, config(dict), files`。
- `run_portfolio` 返回：`noop, portfolio_id, dates, from_date, to_date, last_run_date, trading_days, equity, cash, contributions, trades, orders, cashflows, events_count, months_outside_band, pending_orders, cash_yield_source(本次), cash_yield_overall_source, cash_yield_fallback_annual_yield, cash_yield_missing_dates, target_covered, requested_date, data_end, first_run, unhandled_errors, replayed_tail_month_end(本次是否补检了上一 run 的未验证月末), unverified_tail(本次结束后的未验证尾部对象或 null)`。**no-op 返回同样包含 `replayed_tail_month_end=false` 与当前 `unverified_tail`**（fix round 2 补齐；此前 noop 分支缺失这两个字段）。
- `status_portfolio` 返回：`portfolio_id, schema, portfolio_dir, created_date, start_date, last_run_date, trading_days, portfolio(含 `unverified_tail`), config, state, last_equity(13 列 dict 或 None), metrics, holdings, weights, targets, boundaries, cash_yield, recent_run, recent_contribution, unhandled_errors, events_tail(最近 10 条), note`。
  - `metrics`（无权益行为 None）：`twr, annualized_twr, calendar_days, twr_max_drawdown, equity_max_drawdown, annualized_volatility, observations, total_contributions, total_costs, total_cash_yield, ending_equity, cash, trading_days`。
  - `weights`：`{stock,bond,gold,cash}`（末行）；`holdings`：`[{code,asset_class,shares,close_qfq,market_value,weight}]`（用 qfq 锚点收盘价）；`targets`：`core`（4 ETF+cash 归一化）、`core_broad`、`total`（总口径 6 键）、`total_broad`（stock/bond/gold/cash/active）、`core_share`、`active_share`、`overall_equivalent`（核心实际权重×core_share，辅助换算；未运行时 None）。
  - `boundaries`：`band_low, band_high, months_outside_band, outside, breaches, checked_date, last_check(最近 month_end_check 事件)`。
  - `cash_yield`：`overall_source, last_run_source, sources_used, fallback_used, fallback_annual_yield, path, last_run_missing_dates`。
- `ack_portfolio_error` 返回：`portfolio_id, date, acked, acked_errors`。

## 5. CLI

`python -m bubble.permanent {init,run,status,ack-error,backtest}`（无 `overview`；`--help` 列出且只列出这 5 个）。成功返回 0；参数/数据/数据覆盖/账本/校验错误打印 `错误：…` 到 stderr 返回 2。

```
# 必选/设计要求 flags（与 brief/设计一致）
init      --portfolio ID --start-date DATE [--initial-capital 0] [--config PATH]
run       --portfolio ID [--date DATE] [--refresh] [--source auto|cache]
status    --portfolio ID
ack-error --portfolio ID
backtest  --portfolio LABEL --start DATE --end DATE [--initial-capital 0]
          [--monthly-total 5000 --core-share 0.95] [--json-out PATH] [--markdown-out PATH]

# 额外可选（实现补充，便于测试/Task 8；不传即默认）
--portfolio-root DIR    # 默认 data/portfolio/permanent（backtest 接受但忽略，不写账本）
--cache-dir DIR         # run/backtest，默认 data/cache；指数 <DIR>/index/，ETF <DIR>/etf_bs/
--cash-yield-path PATH  # 默认 data/derived/cash_yield.csv；不存在→fallback
--today DATE            # init/run/ack-error/backtest；默认本机日期（测试/回放用）
--benchmark-code CODE   # backtest，默认 510300；传 "" 关闭
```

- `init`：`--start-date` 接受 `YYYYMMDD`/`YYYY-MM-DD`（可非交易日；首跑按 §6.4 回看边界确认：长假起点可用，数据头部缺失/早于数据边界且无证据 → 报错）；`--initial-capital` 是**核心层**（= 总初始×95%），核心层 100% 入核心，种子 `state.cash`，首日 `initial` 现金流同额；`--config` 省略用 `config/permanent_portfolio.json`；`--today` 决定 `created_date`。输出账本目录、起点、核心初始资金、总月供/核心月供/主动仓月供（只作说明，主动仓不进本账本）。
- `run`：`--date` 省略时 `requested = today`；若最新指数交易日 < today 则回落到它并 `target_covered=False` + stderr 告警；若 today 就是已覆盖的指数交易日则 `target_covered=True` 无告警。显式 `--date` 必须是**指数交易日且在覆盖内**；早于 `start_date`/`last_run_date` 立即报错（不取数）；非交易日或超覆盖报错。`start_date` 为非交易日时按回看确认（见 §6.4），数据头部缺失/回看不足直接报错，不静默挪首处理日。结果摘要打印运行区间、权益/现金/本次投入/越界月数、成交/委托/事件数、现金收益来源；no-op 打印“无操作”；`unhandled_errors>0` 时提示 ack-error；补检上轮未验证月末时事件数含补检事件（结果 `replayed_tail_month_end=True`）。
- `status`：只读打印核心现金/持仓明细、最新权益、TWR/年化/两种回撤/累计投入/费用、核心内部权重 vs 目标、总口径换算（×core_share，辅助）、四类边界、最近月末检查、最近运行、最近贡献、现金收益来源、未处理错误列表；无记录时打印“尚无净值记录”。
- `ack-error`：有未处理错误 → 追加一条 `error_ack` 并打印“已确认 N 条”；否则“没有未处理错误事件，无需确认”（字节不变）。
- `backtest`：纯内存、不写账本；`--source cache` 严格只读缓存不触网；`--refresh` 仅 auto。`--portfolio` 仅报告标签（默认 `backtest`）。`--start/--end` 省略默认 `20150105`/`20250331`。默认输出摘要；`--json-out`/`--markdown-out` 指向文件（父目录自动创建；相对路径按当前工作目录；全部计算成功后才写，失败不产生输出文件）。设计 §10.4 的 `--out` 未实现，改用/覆盖为 brief 指定的 `--json-out` + `--markdown-out`。**fix round 1**：`--end` 必须是实际且被数据覆盖的指数交易日（非交易日/超出数据 → 返回 2，不静默缩短）；`--start` 非交易日需回看覆盖（数据头部缺失 → 返回 2，不静默挪首日）。

## 6. run 语义（已实现并测试）

1. **日期/首跑**：指数 `sh000001` 为唯一权威日历；首跑处理 `[首个处理指数日, effective_target]` 的**全部**指数交易日（无 10 天上限）；之后处理 `(last_run_date, effective_target]`，超过 `10` 个指数交易日 → 报错“超过单次补跑上限 10 天”，不推进。`first_processed` 的确定见第 4 条（不再用 7 天“最近交易日”启发式）。
2. **取数顺序/端点（fix round 2）**：先取指数（`sources.fetch_daily(..., asset="index", source=..., cache_dir=..., refresh=..., validate=False)`），算指数日历；**ETF 取数下界 = 请求起点（若它是指数交易日）否则其前一个指数交易日**（`etf_start`），上界 `effective_target`；不再从 `first_processed` 才开始取（否则指数在 `[start, first_processed)` 缺日、ETF 有行时永远看不到）。每只 ETF 帧按“当前账本从 etf_start 起整段”取，保证 qfq 锚定日在内。ETF 默认 `fund_data.fetch_etf_qfq_baostock`（缓存目录 `<cache_dir>/etf_bs`）；`etf_start` 为指数交易日，故缓存精确端点命中/新抓取覆盖容差均正常（长假起点也不会因非交易端点导致缓存未命中）。ETF 只取到 `effective_target`，不取目标之后价格。
3. **指数取数窗口**：起点 = `start_date - 30 自然日`（cache 模式截到指数缓存最小日；**fix round 2：auto 模式在本地指数缓存存在时也截到缓存最小日**，数据边界处不为回看强制联网）；终点 = `请求日/显式 target 所在自然月末 +20 天`（尽量看到下月首个指数日以判定目标月月末；cache 模式截到缓存最大日；**auto 模式在本地指数缓存已覆盖请求日时也截到缓存已有最大日**，不为看不到的未来日历强制联网——缓存缺请求日/不存在/损坏时才取到 horizon 并联网刷新）。`cache` 模式窗口完全落在缓存内、严格只读。真实默认回测/`run` 在现有缓存上 `auto` 也命中缓存、不触网（fix round 2 用网络守卫实测）。
4. **起点边界（fix round 1 重写 + fix round 2 补齐起点缺口）**：`_resolve_start_boundary(calendar, start_date)`：① `start_date` 本身在指数日历中 → 接受为首处理日；② 否则（非交易日）仅当回看窗口被覆盖——返回日历最早指数日 ≤ `start_date-30d+14d`（可容纳周末/长假）——才接受 `>= start_date` 的首个指数日；否则 **硬失败**（“未覆盖…起点回看窗口…无法确认…是节假日还是数据头部缺失/拒绝静默把首个处理日挪到…”）。**仅靠回看不够**（fix round 2 残留）：若回看有效但指数缺 `[start, first_processed)` 内交易日、而 ETF 有行（例如指数有 Dec 回看但缺 01-02/01-03，或整月 2025-01 缺失只留 2 月），旧实现会把首处理日/首贡献静默挪到 01-06/02-05；现在 ETF 从 `etf_start`（请求起点或其前一个指数交易日）起取，并按 **`[requested start, effective_target/end]`** 做 ETF 日期并集 vs 指数日历校验 → 直接硬失败点名缺失日（如 2025-01-02）。“首处理日=2025-02-05/2024-02-19/2022-02-07”的长假场景仍通过，因为 ETF 在假期也无行（不是缺口）。`start=2025-01-02` 而数据从 `2025-01-06` 开始（头部缺失、回看不足）→ 拒绝；`start=2014-01-02`（缓存首日，本身是指数交易日）→ 接受；`start=2014-01-01`（缓存边界前的假日，无回看证据）→ 拒绝（缓存场景应把起点设为数据边界首个交易日，或让回看覆盖）。`index_frame=None` 的纯 backtest 以 ETF 日期并集做同样判定（并集校验从 requested start 起）。
5. **终点/校准**：显式 target 必须是**实际且被覆盖的指数交易日**：不在日历但 ≤ 日历最大日 → “不是指数交易日或不在指数数据覆盖内”；晚于日历最大日 → “尚未覆盖到请求日期”；`last_run_date` 不在日历 → 覆盖/损坏错误。回测 `end_date` 同样必须是实际且被覆盖的指数交易日：非交易日（如区间内周六）→ 报错“不是指数交易日”；超出数据哪怕 1~3 天 → 报错“尚未覆盖到回测终点…不做静默缩短”（fix round 1 去掉 7 天容差）。`date=None` 的 run 保留设计中的“回落到最新指数交易日”：`candidate_end = max(指数日 ≤ today)`；`target_covered = candidate_end >= today`；回落时 `target_covered=False` + stderr 告警。
6. **目标日无操作**：显式 `--date == last_run_date` 在取数前直接 no-op；`date=None` 解析到 `effective_target == last_run_date`（已处理最新交易日）→ no-op；no-op 不取 ETF/不写任何文件/不追加 run 事件（`date=None` 时仍取指数以解析目标；可能告警）。非 no-op 但无新日期不会发生（同理由）。
7. **日历/ETF 覆盖硬失败**：指数空/缺 date/重复/NaN/无法解析 → 错误。每个待处理指数交易日每只 ETF 必须有行（缺行错误点名 code+日期）；**指数缺口（fix round 1 + fix round 2 扩展范围）**：ETF 在 **`[requested start, effective_target / end]`** 内有行的任一交易日不在指数日历中 → 硬失败并点名日期（“指数日历缺口/不一致：ETF 510300 在 2025-01-15 有行情行，但指数 sh000001 缺少该交易日”）。范围从 requested start（不是 first_processed）起，所以“回看有效但指数缺起点后若干日/整月”也会被 ETF 行暴露；run、纯 `run_permanent_backtest`、high-level `run_backtest` 均校验；backtest 在 `run_permanent_backtest` 内、取 ETF 后校验（纯回测从 `start_date` 起、`index_frame` 的日历集合为 `>= first_processed` 的指数日）。`open/close/prev_close` 缺失/NaN/≤0；`volume` 为 inf/负数/非数值；`tradestatus` 缺失/NaN/非 `{0,1}`；ETF 日期重复 → 错误（均在任何写盘前）。`volume` 为 `<=0`/NaN/None 或 `tradestatus==0` → **停牌**（可盯市、不可成交，不报错）。
8. **qfq 锚点**：锚定日 `last_run_date`、每 ETF close 对比 `abs(now-anchor) > 1e-6*max(1,abs(anchor))`（与阶段 2 `paper._check_qfq_anchor` 同口径；价格≥1 时即相对 1e-6）→ 硬失败（消息含“前复权基准变动/疑似除权除息”+code+日期）；锚点缺失/日期不一致/非正 → 一致性或锚点错误。成功后锚点全部更新为 `{date: 最后处理日, close_qfq: 当日 close}`。
9. **贡献日**：`is_first_day` 仅首跑第一个处理日；`is_contribution_day = is_first_day 或 (上一指数交易日月份 != 当日月份)`，且 `config.monthly_total <= 0` 时一律 False。因此首月=账本首处理日（start_date 规则；若 start_date 非交易日为首个指数交易日），其后=每月首个指数交易日；多次 run 跨月不漏。核心月供 = `config.monthly_core = monthly_total*core_share`（默认 4750）；主动仓 250 不进本账本。`is_first_day=True` 首日同时有 initial（若 >0）与 contribution（若 >0）时核心先记 initial 再记 contribution。
10. **月末 / 长假前最后交易日 / `unverified_tail`（fix round 1）**：`_month_end_dates(calendar)`：非最后一日 → 下一指数日落在下月；日历最后一日 → 仅当它是该自然月最后一天才判月末。`run` 的指数窗口（月末+20 天，auto / 缓存可用范围，cache）通常能看到下月首日，因此目标月最后交易日可准确判定（真实数据：2025-01-31 休市，1 月末正确为 **2025-01-27**，`month_end_check` 日期即 01-27）。**当数据在目标月内截止且最后一日非自然月末**（实盘 2025-01-27 当日只能看到截至当日的指数）：本次对该日不臆造月末检查，而是把该日 **step 前 state + flags(rate/is_first/is_contribution)** 写入 `portfolio.json["unverified_tail"]`。**下次 run** 取到更晚指数数据后：若 `last_run_date` 的下一个指数日落在下月 → 确认它是月末：用 `state_before` 在内存重放该日 `step_permanent_day`（`is_month_end=True`，其余参数与当时相同），校验重放收盘权益/现金与已落盘末行一致（不一致则硬失败“需人工核对；不做补检”），只补 `month_end_check/boundary_breach/rebalance_triggered` 事件、把 `equity.csv` 末行 `months_outside_band` 原位改成补检值、更新 `state.months_outside_band/pending_orders`（**不重复写 trade/cashflow/equity 行**）；若补检生成 pending，则紧接的节后首个交易日（本次 `dates_to_run[0]`）开盘按正常 pending 流程执行（先卖后买/整手/成本/T+1/停牌涨跌停全走核心）。若下一指数日仍在同月 → 该日不是月末，不补检（无重复 `month_end_check`）。每次成功 run 后重算 `unverified_tail`（最新最后一日未验证则写入，否则 `null`）；`run` 结果带 `replayed_tail_month_end`/`unverified_tail`。补检事件追加在上一 `run` 事件之后、本批新日期事件之前（事件 `date` 正确；上一 run 的 `run` 事件不重写）。回测：纯函数 `run_permanent_backtest` 传**完整 index_frame**（含 end_date 之后的下月指数行）即可由 `_month_end_dates` 正确判定 2025-01-27 月末（测试覆盖并按 band 触发的第 12 个月末生成 `rebalance_triggered`）；`run_backtest` 指数取到 end 所在月末+20 天（cache 截到缓存最大日）。已知边界：若指数数据在该月末前就截止且无未来日历（如 cache 最大日恰为 01-27），回测无法判定该月末（文档披露；实盘 run 由 `unverified_tail` 下次补检）。
11. **现金收益**：`load_cash_yield` 后对本次**每个处理日**调用 `annual_yield_on(day)`（含首日）；file 来源任一天缺失 → **整次**回退 `fallback_annual_yield`，记录 `missing_dates`；来源本就 fallback 直接常数。日率：首日 0；其后 `Δdays=(day-prev_processing_day).days`、`rate=(1+y_day)^(Δdays/365)-1`（y 取**当前处理日**的精确年化；上一处理日为首跑前一 run 的 last_run_date）。首日不产生 `cash_yield` 事件；其后日初对上一处理日收盘现金计息（核心事件 `cash_yield` / equity `cash_yield` 金额）。不把稀疏/缺失文件标成 file；不部分使用。`cash_yield_source` 全账本 `file|fallback|mixed`。真实 `data/derived/cash_yield.csv` 当前不存在 → 1.5% fallback 已标注。
12. **锁/错误/确认（措辞修正）**：**不写 error 的纯入口/参数错误**：未知 source、`cache+refresh` 同时给出、`cache` 无 cache_dir、非法 portfolio_id、账本不存在、锁冲突——这些发生在加载/取数/写事件之前。**会写恰好一条 error 的失败**：锁获取且账本加载之后的任何异常，包括显式 date 早于 start/last、非交易日、超出覆盖、start 回看不足/数据头部缺失、指数缺口、ETF 覆盖/NaN、qfq 漂移、一致性、现金收益、step、序列化、写盘等（date=显式目标日或 today）并原样抛出。CLI 返回 2；不推进 `last_run_date`/`state`/CSV（只追加 error 事件；若该次失败发生在重放/计算之后也尚未替换任何账本文件）；`ack-error` 追加 `error_ack`；重复 ack 幂等。
13. **严格 `--source cache`**：指数走 `sources.fetch_daily(source="cache")`（其内部严格读缓存，缺/不覆盖报错）；读取指数缓存 min/max 仅用于把回看起点/地平线**截到缓存区间**（`_index_cache_bounds`），要求缓存覆盖 `[max(start-30d, cache_min), min(horizon, cache_max)]`；ETF 由 `_read_etf_cache_strict` 直接读 `<cache_dir>/etf_bs/<ex><code>.csv`：先要求文件存在、11 列齐、日期唯一可解析、数值列可转换、`source` 全为 baostock、**精确端点覆盖**（`min(date)<=start` 且 `max(date)>=end`；差 1 天=不覆盖），再裁剪并校验；**绝不调用 baostock/akshare**（单测用 monkeypatch 让 `_load_baostock/_load_akshare` 抛 AssertionError 验证）。缺失/损坏/旧缓存 → 直接错误、追加 error、不推进。`refresh=True` 与 cache 互斥（参数错误、不写 error）。`auto` 模式仍缓存优先、缺失联网、`refresh` 强制重抓。
14. **status 只读**：不加锁、不写文件（测试逐字节 snapshot 对比）；`ack-error` 持锁；`init` 不持锁（目录不存在，竞态用 `mkdir(exist_ok=False)`；不创建 `.lock`）。
15. **未来函数**：每日只把当日 bar 传给 `step_permanent_day`；回测测试验证截止 02-28 的结果与把 03-03 之后价格全部 ×5 后重跑完全一致；指数回看/地平线只用于日历/月末判定，不取目标之后 ETF 价格；`unverified_tail` 重放只用当日及之前的 bar/state。

## 7. TWR 与指标定义

参考 `github-research-accounting.md` §3(a)（Portfolio Performance 日链接同构思路；自研实现，未复制代码/未新增依赖）：

- `E_t` = 当日收盘核心权益（`equity.csv.equity`）；`C_t` = 当日**开盘**外部入金 = 当日 cashflows 的 `initial + contribution` 之和（不含买卖、费用、利息）。
- `r_t = E_t / (E_{t-1} + C_t) - 1`（`E_{-1}=0`；`E_{t-1}+C_t <= 0` 的零资本日跳过，`r_t=None`、财富不变、仍计入每日行）；`TWR = Π(1+r_t) - 1`。
- 年化：`annualized_twr = (1+TWR)^(365 / calendar_days) - 1`；`calendar_days = 最后权益日 - 首权益日`（自然日）；`calendar_days<=0` 或 `observations==0` → `None`（不除零）；`1+TWR==0` → `-1.0`。
- `twr_max_drawdown`：TWR 财富曲线 `W_t=Π(1+r)`（起点 1.0，跳过日不变）的最大回撤，返回**正幅度**（0.10=回撤 10%）；`equity_max_drawdown`：账户权益曲线 `E_t`（首个 E 起算峰值）的最大回撤，正幅度。两者分开报告，测试含“入金掩盖亏损”向量证明可不同。
- `annualized_volatility`（辅助）：非空日收益的样本标准差（`ddof=1`）× `sqrt(252)`；<2 个收益 → `None`。
- 年度：`yearly[]` 的 `twr` = 该年每日 `return` 连乘 - 1（首日含上年末收盘→当日收盘 + 当日开盘入金；`opening_equity` = 上年最后收盘权益，首年 0）；年度回撤在年内重置峰值；`annualized_volatility` 用年内收益；`contributions` 为年内现金流合计；`average_weights` 为日均权重；`month_end_checks/outside_band_month_ends/rebalance_triggered_dates/rebalance_count` 来自当年事件；`total_costs` 为当年 trades.cost 合计；`total_cash_yield` 为当年 equity.cash_yield 合计。
- 压力年：`STRESS_YEARS=(2015,2016,2018,2022)`；`stress_years` = 这些年份的年度条目（与 `yearly` 同对象内容）；数据未覆盖的年份列入 `stress_years_missing`，不编造。
- 基准 `benchmark`：`510300` 买入持有，**与所比较分支完全相同的外部现金流**；每笔入金在入金日开盘价买入（可小数份额、零成本、无交易限制），收盘盯市；TWR/年化/两种回撤/波动/年度 TWR 用同一公式（`method` 字段写明）。仅股票基准，不是可交易策略；`benchmark_code=None` 或帧/配置不含该代码 → `benchmark=None`。
- TWR 回撤 vs 权益回撤：入金抬高权益、不改变 TWR；主分支真实冒烟中权益 MDD 5.42% 明显小于 TWR MDD 10.80%（预期，不是 bug）。
- `compute_twr_metrics` 返回：`twr, annualized_twr, calendar_days, twr_max_drawdown, equity_max_drawdown, annualized_volatility, observations, first_date, last_date, total_inflows, daily`；`daily[]`：`date, equity, inflow, capital_base(E_{t-1}+C_t), return(None|float), wealth, twr, twr_drawdown, equity_drawdown`。空权益序列：`twr=0.0, annualized_twr=None, calendar_days=0, drawdowns=0.0, volatility=None, observations=0, daily=[]`。现金流日期不在权益序列 → `ValueError`。

## 8. 回测输出 schema

`run_permanent_backtest(...)`（单分支纯函数）返回：

`branch, start_date, end_date, requested_start_date, requested_end_date, trading_days, initial_capital, monthly_total, monthly_core, core_share, total_contributions, ending_equity, twr, annualized_twr, calendar_days, observations, twr_max_drawdown, equity_max_drawdown, annualized_volatility, total_costs, total_cash_yield, total_trades, total_orders, rebalance_count, rebalance_triggered_dates, cash_yield_source, cash_yield_fallback_annual_yield, cash_yield_missing_dates, average_weights, yearly, stress_years, stress_years_missing, benchmark, daily, trades, orders, cashflows, events_summary`。

- `start_date/end_date` 为**实际**首/末处理交易日（`start_date` 为非交易日时归一化为回看确认后的首个指数日）；`requested_*` 为请求值。**边界（fix round 1）**：`start_date` 非交易日须由 `index_frame` 的回看覆盖确认（帧需含 `start_date-30d` 附近的行；数据头部缺失 → `ValueError`）；`end_date` 必须是 `index_frame` 中实际存在的指数交易日（非交易日 / 超出数据 → `ValueError`，不静默缩短）。`index_frame` 可含 `end_date` 之后的行（用于精确判定最后月末，例如 2025-01-27 需含 2025-02-05 起的行）；`index_frame=None` 时以 ETF 日期并集为日历并做同样判定。ETF 在 `[start_date处理日, end_date]` 有行而指数缺该日 → `ValueError` 点名日期。
- `daily[]`：`date, cash, stock_value, bond_value, gold_value, equity, stock_weight, bond_weight, gold_weight, cash_weight, cash_yield, months_outside_band, twr, inflow, return`（零资本日 `return=None`；`twr` 为累计 TWR）。
- `yearly[]`：`year, start_date, end_date, trading_days, opening_equity, ending_equity, contributions, twr, twr_max_drawdown, equity_max_drawdown, annualized_volatility, total_costs, total_cash_yield, rebalance_count, rebalance_triggered_dates, month_end_checks, outside_band_month_ends, average_weights`。
- `benchmark`：`code, method, total_contributions, ending_equity, twr, annualized_twr, calendar_days, twr_max_drawdown, equity_max_drawdown, annualized_volatility, observations, yearly[{year,twr,twr_max_drawdown,ending_equity,contributions}]` 或 `None`。
- `events_summary`：核心事件类型计数（不含 ledgers 的 run）。

`run_backtest_branches` 返回 `{"branches": {"main": 主分支结果, "fixed": 固定分支结果}, "benchmark": {"code","method"}|None}`；主分支=`initial_capital`+`monthly_total`（None→config.monthly_total=5000；核心=×0.95=4750）；固定分支=`initial=100000`、`monthly_total=0`、`is_contribution_day=False`（全部日期）、只投核心、仅首日 initial 入金。

`run_backtest`（高级编排；CLI 调它；Task 8 可直接调）返回顶层：

```
schema ("bubble.permanent.backtest.v1"), generated_at, portfolio, requested, config, strategy,
data, cash_yield, benchmark, branches {"main","fixed"}, notes, outputs {"json","markdown"}
```

- `requested`：`start_date, end_date, initial_capital, monthly_total, core_share, fixed_initial_capital, benchmark_code, source, refresh`。
- `strategy`：`name, core_share, active_share, total_monthly, monthly_total, monthly_core, monthly_active, fixed_initial_capital, note`（默认 5000/4750/250）。
- `data`：`index_code, source, refresh, cache_dir, index_fetch_start, index_fetch_end, start_date, end_date, trading_days, index_rows, etf{code:{rows,first_date,last_date,snapshot_dates,sources}}`。**fix round 1**：`index_rows` 为指数取数窗口内的行数（含起点前回看 + 终点月末地平线；默认真实缓存为 2506 行，而实际处理仍为 2488 日）；`index_fetch_start`/`index_fetch_end` 记录请求窗口（真实默认：2014-12-06 ~ 2025-03-31）。
- `cash_yield`：`source, fallback_annual_yield, path, missing_dates, note`。
- `benchmark`：`{code, method}` 或 None（每分支的数值在 `branches.*.benchmark`）。
- `outputs`：`{json: path|null, markdown: path|null}`。
- `notes`：TWR 公式、固定分支裁定、主动 250 不混入、基准方法、费用保守、现金收益回退、日历/停牌、**起点回看/终点必须为实际指数交易日/指数缺口硬失败**、月末（长假前最后交易日与 `unverified_tail`）、样本内声明等。
- `render_backtest_markdown(report)` 输出中文 Markdown：数据/快照表、现金收益来源（fallback 加粗）、主要结果表、年度表（主/固定）、压力年表、510300 基准表、费用/成本/再平衡、限制与说明。CLI 固定标题含“永久组合核心回测”、TWR、510300、固定本金、现金收益、fallback、数据、限制。
- `--core-share` 覆盖：按 `cs/old_core_share` 等比缩放核心各权重（ETF+cash），`active=1-cs`，月末目标仍按新 `core_share` 派生；`monthly_core=monthly_total×cs`、`monthly_active=monthly_total×(1-cs)`。默认 0.95 不改变配置。
- **fix round 1 边界**：`run_backtest` 的 `end_date` 必须是实际且被覆盖的指数交易日；`start_date` 非交易日需回看覆盖（数据头部缺失拒绝）；指数请求窗口 = `[start-30d, end 所在自然月末+20d]`（cache 截到缓存 min/max），因此 `data.index_rows` 会略大于实际处理天数，`data.index_fetch_start/end` 可审计。

## 9. 真实缓存冒烟证据（非最终验证报告；Task 8 负责重跑/最终数字）

命令（只读 `data/cache`；`--today` 仅固定报告日期；输出写到临时路径后已删除，不在仓库留额外文件）：

```
python -m bubble.permanent backtest --portfolio REAL-CACHE --start 20150105 --end 20250331 \
  --source cache --today 2026-12-21 --json-out <tmp>/bt.json --markdown-out <tmp>/bt.md
```

数据：`data/cache/index/sh000001.csv` + `data/cache/etf_bs/{sh510880,sh510300,sh511010,sh518880}.csv`，区间 2014-01-02~2025-03-31；**fix round 1 指数取数窗口** = 起点前回看 2014-12-06 ~ 终点（2025-03-31，自然月末；月末地平线 2025-04-20 被缓存上界截到 2025-03-31），实际取到 **2506** 行（含 2014-12-08~2015-01-02 的回看行）；本次**处理** 2015-01-05~2025-03-31 = **2488** 个指数交易日；ETF 各 2488 行（裁剪后）；`source=baostock`；`snapshot_date=2026-12-21`；`cash_yield_source=fallback`（`data/derived/cash_yield.csv` 不存在；1.5% 常数，**不是真实余额宝数据**）；`--source cache` 全程无网络。**fix round 1 重跑后下表主/固定分支全部数字与 fix round 0 完全一致**（`start_date=2015-01-05` 本身是指数交易日，回看未改变处理区间/贡献日/月末；2025 年 `month_end_checks=3` 对应 01-27、02-28、03-31）。

| 指标 | 主分支（0 起始 + 总月供 5000 → 核心 4750/月） | 固定本金分支（100,000，月供 0） |
|---|---:|---:|
| 累计投入 | 584,250.00（123 个月 × 4750；首 2015-01-05，末 2025-03-03） | 100,000.00 |
| 期末权益 | 813,320.55 | 172,723.29 |
| TWR（全期） | 67.63% | 72.72% |
| TWR 年化（365 自然日） | 5.17% | 5.48% |
| TWR 最大回撤 | 10.80% | 12.60% |
| 权益最大回撤 | 5.42% | 12.60% |
| 年化波动（×sqrt252） | 5.50% | 6.16% |
| 费用合计 | 1,914.02 | 460.60 |
| 成交 / 委托 / 再平衡触发 | 198 / 0 / 0 | 8 / 4 / 1 |
| 现金利息合计 | 14,675.82 | 5,419.62 |

- 510300 买入持有基准（同现金流）：主分支 TWR 29.99%、年化 2.59%、TWR MDD 45.24%；固定分支 TWR 28.82%、年化 2.50%、TWR MDD 45.45%。
- 年度 TWR（主 / 固定）：2015 0.45% / 1.73%；2016 4.52% / 3.53%；2017 4.94% / 5.32%；2018 −0.96% / −1.19%；2019 11.42% / 11.20%；2020 7.00% / 7.02%；2021 1.06% / 0.45%；2022 2.10% / 2.21%；2023 5.68% / 6.80%；2024 13.16% / 15.08%；2025 4.43% / 4.94%。
- 压力年（TWR / TWR MDD / 权益 MDD，主分支）：2015 0.45% / 10.73% / 5.27%；2016 4.52% / 3.25% / 2.82%；2018 −0.96% / 6.03% / 2.25%；2022 2.10% / 2.93% / 2.65%。固定分支：2015 1.73% / 12.41% / 12.41%；2016 3.53% / 3.66% / 3.53%；2018 −1.19% / 6.47% / 6.47%；2022 2.21% / 3.35% / 3.35%。
- 固定分支唯一再平衡：2025-02-28 月末触发 → 2025-03-03 开盘执行；4 腿全部 filled（卖 510880 300 份、卖 518880 4100 份、买 511010 100 份、买 510300 800 份）；与“2024 年连续越界 + 2025 延续至第 12 个月”路径一致。主分支 2015 有 8 个、2016 有 4 个越界月末，但未达连续 12 个月 → 0 次完整再平衡（靠新钱修复）。
- 以上仅为**冒烟验证代码在真实缓存上可跑通、数字可由纯函数复现**；输出文件未保留、未写任何真实账本；Task 8 必须用自己的命令重跑并以其报告为准，不应把本表当作最终验证结论。

真实缓存账本小样本冒烟（临时目录，已清理）：`init P=9500`；`run --date 20250131 --source cache` → 返回 2（2025-01-31 真实休市；error 事件 1 条、无推进）；`run --date 20250214 --source cache` → 成功 26 个交易日（含 2025-01-27 月末检查、2025-02-03 与首日贡献各 4750；首日 initial 9500 + 贡献 4750；权益 19,307.74、TWR 1.69%、TWR 年化 15.29%、TWR MDD 0.74%、权益 MDD 0.18%、费用 44.51、成交 6 笔）；`status` 正确显示债 0% 越界/现金 55.94% 越界、持仓明细与锚点价、未处理错误 1 条；`ack-error` 后未处理错误 0；随后删除临时目录。验证了真实指数日历、1 月非交易日拒绝、月末 2025-01-27、qfq 锚点与状态一致性。

**fix round 1 真实缓存边界冒烟**（`--source cache`，临时账本目录，已清理；脚本已运行并核对输出）：

- `start=2025-01-28`（春节假期中；真实日历最后交易日 01-27、下一交易日 02-05），`run --date 20250214` → 首处理日 **2025-02-05**，dates 8 天，贡献 4750 一次（首处理日即首月贡献日）；回看请求起点 2024-12-29，指数返回首行 2024-12-30（回看覆盖）→ 非交易日起点被接受。
- `start=2024-02-09`（2024 春节前最后交易日之后/假期），`run --date 20240229` → 首处理日 **2024-02-19**，9 天，贡献 4750；`month_end_check` 2024-02-29（count 1，outside True）。
- `start=2022-01-29`（2022 春节假期），`run --date 20220218` → 首处理日 **2022-02-07**，10 天，贡献 4750。
- `start=2025-01-02`，`run --date 20250127` → 18 个交易日，贡献 4750；事件含 `month_end_check` date=**2025-01-27**（months=1，outside=True）——长假前最后交易日正确触发月末检查（缓存可取到节后日历；若实盘数据只到 01-27 则由 `unverified_tail` 下次补检，见测试）。
- `start=2014-01-02`（缓存首日/本身为指数交易日），`run --date 20140130` → 接受，21 个交易日；`month_end_check` 2014-01-30（2014-01-31 为春节休市，下一指数日在 2 月 → 正确判 1 月末）。
- `start=2014-01-01`（缓存边界前的假日，无回看证据），`run --date 20140130` → 返回 2：“未覆盖账本起点回看窗口…无法确认 2014-01-01 是非交易日还是数据头部缺失（拒绝静默把首个处理日挪到 2014-01-02）”。即缓存边界处非交易日起点需人工改为数据首个指数交易日；不会静默挪后。
- `--source auto` 同样验证：默认回测 `--source auto` 在现有缓存上 **6.9s 完成、命中缓存**（指数窗口 2014-12-06~2025-03-31、2506 行；主/固定数字与 `--source cache` 完全一致），未为未来地平线强制联网（`_index_fetch_end` 在缓存已覆盖请求日时截到缓存已有范围）。
- **fix round 2 复验（网络守卫）**：把 `fund_data._load_baostock`、`sources._load_baostock`、`sources._load_akshare` 全部替换为抛 `AssertionError` 的函数后：`run_backtest(source="cache")` 与 `run_backtest(source="auto")` 默认 2015-01-05~2025-03-31 均成功，窗口 2014-12-06~2025-03-31 / 2506 行 / 2488 处理日，主分支 813,320.55、TWR 0.676293、年化 0.051736、TWR MDD 0.107963、权益 MDD 0.054217、费用 1914.02；固定分支 172,723.29、TWR 0.727233、费用 460.60；基准 0.299883 —— **与 fix round 0/1 完全一致**。临时账本（auto 与 cache）：`start=2025-01-28`（非交易日）→ 首日 2025-02-05、8 日、贡献 4750（ETF 取数下界=2025-01-27，因 2025-01-28 非指数交易日；联合校验从 2025-01-28 起）；`start=2014-01-02`（缓存首日）`auto` 成功（回看起点截到 2014-01-02，不联网；21 日；1 月末 2014-01-30 正确）；`start=2025-01-02`→2025-01-27 `cache` 的 `month_end_check` 日期=2025-01-27。临时输出/账本已删。起点缺口（小缺口/整月缺失）在真实缓存中不存在，由合成回归测试覆盖（见 §2/§6.4/§6.7）。

## 10. 集成说明

### Task 8（真实数据 + 正式报告 + runbook）

- 直接调用（推荐）：
  ```python
  from bubble import permanent
  report = permanent.run_backtest(
      portfolio="stage3-real",
      start_date="20150105", end_date="20250331",
      initial_capital=0.0, monthly_total=5000.0,
      source="cache", cache_dir=permanent.DEFAULT_CACHE_DIR,
      json_out="output/stage3_backtest.json",
      markdown_out="output/stage3_backtest.md",
      today="2026-12-21",
  )
  # report["branches"]["main"] / ["fixed"]：见 §8
  ```
  或 CLI：见 §9 命令（`--json-out`/`--markdown-out`；`--source cache` 严格只读、已验证四只 ETF + sh000001 缓存齐全；若需补抓用 `--source auto`，`--refresh` 强制重抓；注意 baostock 会向 stdout 打印 login/logout，本模块不把它写进数字）。
- **fix round 1 对 Task 8 的变化（必读）**：① 指数取数现在包含**起点前约 30 自然日回看**与**终点所在自然月末+20 天**（cache 截到缓存 min/max；auto 在缓存已覆盖请求日时截到缓存已有范围，因此默认真实缓存走 auto 也命中缓存、不联网），因此 `data.index_rows` 不再等于实际处理天数（默认真实缓存：2506 行 vs 2488 个交易日），新增 `data.index_fetch_start/index_fetch_end`（真实默认 2014-12-06 ~ 2025-03-31）；② `end_date` **必须是实际且被覆盖的指数交易日**：`20250331` 可以；不要传周末/假日或晚于缓存数据的日期（会返回 2，不静默缩短）；③ `start_date` 非交易日需回看覆盖（长假起点如 20250128 已可用；早于缓存边界的 `20140101` 会被拒，缓存边界用 `20140102`）；④ 默认 2015-01-05~2025-03-31 的**主/固定分支全部数字与 fix round 0 完全一致**（已重跑核对，见 §9；可用于对照旧输出）；⑤ `run` 账本冒烟/runbook 注意 `portfolio.json` 可能含 `unverified_tail`（实盘数据只到长假前最后交易日时正常出现，下次 run 自动补检；不是错误）；`run` 结果新增 `replayed_tail_month_end`/`unverified_tail`，`run` 事件新增 `replayed_tail_month_end`；⑥ 指数/ETF 日期不一致（ETF 有行而指数缺日）现在硬失败；Task 8 真实缓存四只 ETF 与 sh000001 日期一致（已验证）。
- **fix round 2 对 Task 8 的变化（必读）**：⑦ 起点缺口修复不改变正常结果：ETF 取数下界现为“请求起点（若为指数交易日）否则前一个指数交易日”；默认 start=20150105 是交易日 → ETF 请求仍从 2015-01-05 起，`data.etf[*]` 与回测数字完全不变。若 Task 8 用非交易日起点（如 20250128），ETF 帧会多含前一个交易日 20250127 一行（`data.etf[code].first_date=2025-01-27`、`rows` 比处理日多 1，`start_date` 仍为首处理日 2025-02-05）；ETF 联合校验从 requested start 起，20250127 行不参与校验。⑧ 回看/地平线在 `auto` 与 `cache` 下均会截到缓存已有范围（回看截 min、地平线截 max），默认回测 `auto`/`cache` 都在网络守卫下验证为 0 触网、2506 行、数字一致；缓存边界 start=20140102 的 `auto` 也不触网（start=20140101 仍拒绝）。⑨ `run_portfolio` 的 **no-op** 返回现在也含 `replayed_tail_month_end=false` 与当前 `unverified_tail`；CLI `run`（含无操作）打印“月末待确认：…”/“月末补检：…”，`status` 打印“未验证尾部：…”，便于 runbook 说明。⑩ 若真实数据将来出现“指数缺日而 ETF 有行”，run/backtest 会硬失败点名日期（当前 2014-01-02~2025-03-31 缓存四只 ETF 与 sh000001 日期一致，无此问题）。
- 纯函数直调（若 Task 8 自己抓数/控制缓存）：`run_permanent_backtest(config, etf_frames, start_date=..., end_date=..., ..., cash_yield=load_cash_yield(...), index_frame=index_df)`。`etf_frames` 至少含 `config.etf_codes`，键为代码（`"510880"` 等）值为 `fund_data.ETF_COLUMNS` 帧（可用 `fetch_etf_qfq_baostock` 取 `2015-01-05`~`2025-03-31` 实际交易日端点）；`index_frame` 为 `sources.fetch_daily("sh000001", ..., asset="index")` 帧（建议含 `start_date-30d` ~ `end_date` 之后下月首个指数日；默认 `end=2025-03-31` 是自然月末，不含下月行也行）；`end_date` 必须是 `index_frame` 中的实际交易日；`cash_yield` 用 `fund_data.load_cash_yield(path, fallback_annual_yield=config.cash_fallback_annual_yield)`；`benchmark_code="510300"` 需要 `etf_frames["510300"]`（配置已含）。纯回测的月末由 `index_frame` 完整日历判定：若 end 是长假前最后交易日（如 `2025-01-27`）且希望该日作为月末被检查，`index_frame` 必须含节后首个指数日（如 `2025-02-05` 起的行）——`run_backtest` 会自动把指数取到月末+20 天并做同样判定。
- `report["cash_yield"]["note"]` 可直接进报告；`report["data"]["etf"][code]["snapshot_dates"]` 是缓存快照日审计；`--source cache` 的 `data.cash_yield.source` 会是 `fallback`（除非 Task 8 提供真实 `data/derived/cash_yield.csv`；届时用 `--cash-yield-path` 或默认路径，逐日精确匹配，缺失日整体 fallback 并标 `missing_dates`）。
- 报告中的“再平衡触发月份”：`branches.*.yearly[*].rebalance_triggered_dates` / `rebalance_count`；费用 `total_costs`（=trades.cost 合计，不含买入成交额）；成交/委托数 `total_trades/total_orders`；平均权重 `average_weights`；年度/压力年见 §8/§9。主动仓 250 不进核心回测，需由 `household`/报告另行说明。
- 已知真实数据点：`2025-01-31` 不是指数交易日（春节休市），1 月末为 `2025-01-27`；真实主分支无完整再平衡（仅越界月），固定分支 2025-02-28 触发一次；报告/runbook 不要假设每月最后一天都是自然月末。
- `run_backtest` 的相对输出路径按**当前工作目录**解析；建议在仓库根运行；父目录自动创建；失败不会留下输出文件（先全部计算+序列化再写）。`output/task4_real_backtest.*`（fix round 0 冒烟）与 fix round 1 的临时输出均已删除，不应作为 Task 8 交付引用。

### Task 5（`bubble.household`）

- 账本文件只读接口稳定：`portfolio.json`（`portfolio_id, start_date, last_run_date, trading_days, config, qfq_anchors, cash_yield_*, unverified_tail`）、`state.json`（4 字段）、`equity.csv`（13 列，`date` 为已处理指数交易日；前 10 列与核心 `equity_row` 一致）、`cashflows.csv`（`kind=initial|contribution`, `amount` 核心月供 4750）、`orders.csv`、`trades.csv`、`events.jsonl`（核心事件 + `run/error/error_ack`；`run` 事件新增 `replayed_tail_month_end`）。`run` 事件含 `from_date/to_date/days/target_covered/requested_date/data_end`，可用于判断核心已处理区间/完整性。**fix round 1**：`portfolio.json["unverified_tail"]` 可能非 null（实盘数据截止在长假前最后交易日时；下次 run 会补检，不应当作错误/损坏）；household 只读 `equity.csv`/`last_run_date` 不受影响；若 household 需要判断“该日月末是否已确认”，可看 `unverified_tail` 是否指向 `last_run_date`（是则月末检查待下次 run 确认）。**fix round 2**：若 household 自己调 `run_portfolio`，no-op 结果也带 `unverified_tail`（与普通结果一致）；CLI 展示已加提示，账本文件 schema 无变化。
- 可直接调用 `permanent.status_portfolio(root, id)`（只读、不加锁）拿 `config/state/last_equity/weights/targets/holdings`；**总览必须使用 `targets["total_broad"]`（股票 25/债 25/金 25/现金 25 + 主动 5%）或 `config.total_targets`**，不要把 `targets["core_broad"]`/`core_targets` 当作家庭口径（核心内部已除以 0.95）。`targets["overall_equivalent"]`=核心实际权重×core_share，仅辅助换算；主动现金桶/主动账本由 household 合并；核心回测/账本不含 250，也不含主动账本。
- `init_portfolio(root, id, start_date=..., initial_capital=...)` 可用于测试/建核心账本；它不读 household。`household init` 应要求核心账本存在且 `start_date/config` 一致；比较累计月供时核心 `cashflows` 的 contribution 次数×4750 vs household 记录的 core_amount；不一致告警不静默补。
- 核心 `equity.csv` 的 `date` 是“已处理交易日”；`last_run_date`/`trading_days` 与行数一致；`run` 有 unhandled error 时 `status_portfolio(...)[ "unhandled_errors"]` 可见；household 不要绕过错误直接当作完整。
- `.lock` 只由永久账本写操作短暂持有；household 只读文件不需要锁；若需强一致快照，读 `equity.csv`/`state.json` 后可比对 `last_run_date` 与末行日期。
- 真实 `data/portfolio/permanent` 当前不存在（测试/冒烟未写）；household 测试应使用 tmp 根目录或临时核心账本。

## 11. 决策、偏差与遗留（供审查）

1. **`equity.csv` 采用 13 列**（核心 10 列 + `cash_yield, months_outside_band, twr`）：设计 §10.3 允许；`equity_row` 10 键契约未动；一致性自检复算 `twr`。`twr` 为累计收益率小数而非财富指数（报告/文档已写明）。
2. **`.lock` 不常驻**：与 `paper` 同模式，只在 `run`/`ack-error` 期间以 `O_EXCL` 创建、结束即删；`init/status` 不持有。若审查期望 init 后目录中静态存在 `.lock`，需另行说明（当前设计避免“残留锁=无法运行”的常态）。
3. **`portfolio.json` 的 `cash_yield_source` 全账本口径**：`file/fallback/mixed/null`；逐 run 实际来源在 `cash_yield_last_run_source` 和 `run` 事件中。新增 `cash_yield_sources_used` 等审计字段（见 §3.1）。
4. **qfq 容差**：`abs(now-anchor) > 1e-6*max(1, abs(anchor))`（阶段 2 `paper` 同口径；ETF 价格≥1 时即相对 1e-6）；不是裸绝对 1e-6；未改 `paper`。
5. **`date=None` 语义**：`requested=today`；today 是指数交易日且已覆盖 → `target_covered=True`、不告警；today 非交易日或数据更旧 → 回落到最新指数交易日、`target_covered=False` + stderr 告警（brief/设计“回落到最新指数交易日时”）。两种均测试。
6. **月末最后一日 / 长假前最后交易日（fix round 1）**：非最后日看下一指数日月份；日历最后一日仅自然月末才判月末（避免实盘月中误判）。`auto` 指数取到目标月末+20 天以看见下月首日；`cache` 截到缓存最大日期。**实盘数据只到长假前最后交易日（最后一日非自然月末）时**：本次不判月末，写 `portfolio.json["unverified_tail"]`（该日 step 前 state + flags）；下次 run 若确认下一指数日在下一月 → 重放该日 step 仅补月末检查/触发 pending（并在节后首个交易日开盘执行），不重复交易/现金流/权益行；不确认则清标记。因此 2025-01-27 这种月末不会永久丢失。回测默认 `end=2025-03-31` 自然月末精确；纯回测传含下月指数行的完整 `index_frame` 可精确判定长假前月末（新测试覆盖 2025-01-27 第 12 个月末触发）；若 `index_frame`/缓存恰在目标月末前截止且无未来日历，回测无法判定该月末（文档披露；实盘由尾部补检处理）。真实缓存已验证 2025-01-27 为 1 月末，以及 2025-02-05/2024-02-19/2022-02-07 节后首日。
7. **贡献日**：首日 + 每月首个指数交易日；`monthly_total<=0` 强制 `is_contribution_day=False`；固定分支按 Task 3 裁定 `monthly_total=0` + 全部 `is_contribution_day=False`（测试用 spy 验证 core 入参）。
8. **现金收益日率**：用**当前处理日**的精确年化对上一处理日收盘现金计息；首日 rate=0；逐处理日校验；任一天缺失整次 fallback。`cash_yield.csv` 当前不存在 → 真实冒烟标 `fallback` 1.5%。`cash_ytd_yields`（brief 推荐签名兼容参数）仅纯 `run_permanent_backtest` 便捷支持（日期/年份→年化），来源标签 `provided`；CLI/高级 `run_backtest` 不暴露它（用 `CashYield`），不会把非文件数据标成 file。
9. **回测主/固定分支**：主分支 `initial_capital`、`monthly_total` 可覆盖（默认 0/5000）；固定分支固定 100,000 + monthly 0（不能通过 CLI 改固定分支）。`--core-share` 覆盖会等比缩放核心权重并令 active=1-cs（`monthly_core=monthly_total×cs`）；默认不改配置。`--portfolio` 仅标签。
10. **高级回测指数窗口/终点（fix round 1）**：指数取数窗口为 `[start-30d, end 所在自然月末+20d]`（`auto` 在缓存已覆盖请求日时截到缓存已有范围；`cache` 截到缓存 min/max）；`end_date` 必须是实际且被覆盖的指数交易日，非交易日/超出数据 → 报错（不再 7 天容差/不静默缩短）；`start_date` 非交易日需回看覆盖；ETF 只取 `[first_processed, end_date]`；指数只用于日历/月末判定。`--source cache` 严格；`--refresh` 与 cache 互斥。真实缓存回测已验证（主/固定数字未变；`index_rows` 2506 含回看）。
11. **额外 flags**：`--portfolio-root`、`--cache-dir`、`--cash-yield-path`、`--today`、回测 `--benchmark-code`、`--start/--end` 可省略（默认值）；未实现设计里的 `--out`（brief 指定 `--json-out/--markdown-out`）；无 `overview`。
12. **错误事件边界（措辞已按审查修正）**：不写 error 的是**纯入口/参数错误**——未知 source、`cache+refresh`、`cache` 无 cache_dir、非法 id、账本不存在、锁冲突；**会写恰好一条 error** 的是账本加载后的日期/边界/数据/一致性/锚点/现金收益/step/写盘失败，包括显式 date 早于 start 或 last、非交易日、超出覆盖、起点回看不足/数据头部缺失、指数缺口。同一失败不重试/不重复写；“不推进”已逐文件字节测试。`ack-error` 只要求 portfolio 可读 + events 可读，不做全量一致性（便于先确认错误）；`status` 做全量一致性。报告 §3.4/§6.12 已同步，代码模块注释同步。
13. **多文件原子性**：单文件原子；一次 run 全内存计算后按顺序替换 7 文件；若进程在替换中途崩溃，靠启动一致性自检拒绝继续（与 `paper` 同层级的“原子写+启动一致性”，未引入 WAL/事务日志）。测试覆盖“第 10 日数据坏 → 前 9 日也不落盘”。**fix round 1**：`unverified_tail` 补检会在同一次提交中把 `equity.csv` 末行 `months_outside_band` 原位改写、追加补检事件、更新 state/portfolio；重放前后校验收盘权益/现金一致，不一致则硬失败不补检。
14. **`status` 持仓市值**用 `qfq_anchors` 的锚点收盘价（最后处理日 close）；若锚点缺失（理论上 init 后首跑前无持仓）`holdings` 为空、`last_equity=None`。`holdings` 权重=市值/末行权益。
15. **未做**：提现、多币种、IRR（非必须）、分红/拆分单独记账（qfq+锚点守卫）、通配/模板 portfolio id、账本自动修复、残留锁自动回收、并发多进程、`household overview`、exe UI、定时调度、真实 `data/portfolio/` 创建（未授权）。`cash_yield` 真实历史序列尚未提供，真实冒烟为 fallback；Task 8 如有文件可重跑。
16. **模块体量**：单个 `bubble/permanent.py` 约 5,627 行 / 246KB（按任务“只改 permanent.py”要求未拆新模块）；Task 3 段未改语义；额外 `__all__` 18 项（共 54 导出）。fix round 1 已删除死代码 `_ansi`、补 init docstring 的 `.lock` 说明、Markdown 年度标题改为由 `monthly_core`/`initial_capital` 动态生成；fix round 2 再补 `_print_tail_note`、auto 回看裁剪、noop 返回字段。报告此前“4,650 行”计数更正为当前 5,627 行。
17. **测试环境瞬态**：开工时 `tests/test_risk_paper.py` 14 失败来自并行 Task 6 编辑中的 `paper.py`；fix round 0 收尾 1736、fix round 1 收尾 1787、fix round 2 收尾 **1794 passed**（含本任务两轮新增 15 例与并行队友新增）。本任务报告不把该瞬态归因于 Task 4。
18. **真实缓存数字**仅作 smoke 证据（§9）；不代替 Task 8 的正式报告/结论；未声称任何年化目标；fix round 0/1/2 临时输出与账本均删除，`data/portfolio/` 为空、`data/cache/` 未改。
19. **起点回看（fix round 1/2 决策）**：回看 30 自然日、容差 14 天（容纳周末/长假）；`start` 本身是指数交易日 → 直接接受；非交易日仅当回看覆盖才接受；cache 模式回看起点不早于缓存最小日；**fix round 2：auto 模式在缓存存在时也把回看起点截到缓存最小日**（数据边界处不为回看联网；缓存缺失/不可读才从回看起点联网）。**边界取舍**：缓存从 2014-01-02 开始，`start=2014-01-02` 接受；`start=2014-01-01`（边界前假日）**拒绝**（无证据确认其为假日；用户应把起点设为数据边界首个交易日）；`start=2025-01-02` 而数据从 2025-01-06 开始 → 拒绝（不静默挪日）。`auto` 模式下若缓存已覆盖请求日，地平线截到缓存已有范围、不为看不到的未来日历强制联网；只有缓存未覆盖请求日/损坏/缺失才联网刷新（`--source cache` 永不联网）。纯回测要求 `end_date` 实际在日历中，不再支持“非交易日 end 自动取前一交易日”。
20. **指数缺口（fix round 1/2 决策）**：以 ETF 日期并集为探针比较指数日历；ETF 在 **`[requested start, target/end]`**（fix round 2 起；fix round 1 为 `[首处理日, target/end]`）有行而指数缺该日 → 硬失败点名日期。若指数与全部 ETF **同时**缺某交易日（两者完全一致地缺），纯数据层无法与休市区分（无外部交易所日历）——报告如实披露该边界；真实缓存四只 ETF 与 sh000001 日期一致（已验证）。
21. **补检事件顺序（fix round 1）**：`rebalance_triggered`/`month_end_check` 等补检事件追加在上一 `run` 事件之后、本批新日期事件之前；不重写上一 `run` 事件；`equity.csv` 仅原位更新旧尾部日的 `months_outside_band`，其余历史行/交易/现金流不变。`run` 的 `events_count` 含补检事件；`trading_days` 只按新处理日增加（不重复计尾部日）。
22. **起点缺口（fix round 2 残留 Important）**：`_resolve_start_boundary` 只判“回看是否有效”，无法发现“回看有效但指数缺 `[start, first_processed)` 内交易日”。修复采用 **ETF 取数下界提前 + 并集校验范围提前**：ETF 下界 = `requested start`（若为指数交易日）否则其前一个指数交易日（比 `first_processed` 早，且保持为指数交易日以兼容缓存精确端点/新抓取覆盖容差）；`_check_etf_dates_within_calendar` 的范围改为 `[requested start, target/end]`（run、纯 backtest、high-level 均如此），ETF 在这些日期有行而指数日历缺该日 → 硬失败点名日期。长假起点（ETF 在假期也无行）不受影响；真实缓存默认区间无缺口，数字不变。**边界**：若指数与全部 ETF 同时缺同一交易日，纯数据层仍无法与休市区分（同 §11.20）。
23. **auto 模式取数（fix round 2）**：`_index_fetch_end` 在缓存已覆盖请求日时截到缓存已有最大日，`_index_fetch_start` 在缓存存在时截到缓存最小日 → 数据边界/默认历史区间 `auto` 不触网（已用网络守卫实测）；缓存未覆盖请求日/缺失/损坏时才取完整 horizon/lookback 联网刷新。`--source cache` 始终严格只读。`--refresh` 仍仅 auto。
24. **CLI/NOOP 展示（fix round 2）**：`_noop_run_result` 补 `replayed_tail_month_end=false` 与 `unverified_tail`（与报告/普通结果一致）；`_print_tail_note` 在 CLI run（含无操作）打印“月末待确认：…/月末补检：…”，`_print_status` 打印“未验证尾部：…”。仅展示层，不改账本文件；status 仍只读。

## 12. 完成定义核对

- [x] `bubble/permanent.py` 追加 Task 4 层，Task 3 纯内核接口/语义/测试不变（195 内核 + 144 数据用例回归绿）。
- [x] `bubble/permanent.py` 文件常量、`init_portfolio`、`run_portfolio`、`status_portfolio`、`ack_portfolio_error`、`unhandled_error_events`；`.lock`/原子写/一致性/qfq 锚点/错误确认；全部离线测试。
- [x] CLI `init/run/status/ack-error/backtest`（`build_parser`/`run`/`main`；无 `overview`；`--help` 正确；错误返回 2）。
- [x] 首跑无 10 天上限、后续 ≤10、同日期 no-op 字节不变、显式日期校验、`date=None` 回落 `target_covered=False`+stderr 告警、指数日历/ETF 覆盖/停牌/NaN、qfq 漂移、现金收益逐日校验与 fallback 标注、strict cache 不触网。
- [x] **fix round 1**：指数缺口（ETF 有行而指数缺日）硬失败（run + backtest，点名日期）；起点回看（30 自然日/14 天容差）→ 数据头部缺失/起点早于数据边界被拒、真实长假起点 2025-01-28/2024-02-09/2022-01-29 接受且首处理日为节后首个指数日；回测 end 必须为实际且被覆盖的指数交易日（超出数据 3 天/非交易日拒绝，不静默缩短）；`unverified_tail` 跨春节补检 2025-01-27 月末（第 12 个越界月末触发 pending，02-05 开盘执行，02-28 第 13 个月末再触发）；月中尾部不误补检；纯回测完整日历正确判定 2025-01-27 月末并触发。真实缓存边界冒烟通过（§9）。
- [x] **fix round 2**：残留 Important“回看有效但指数缺起点后若干交易日/整月仍静默挪首处理日”修复——ETF 取数下界提前至请求起点或其前一个指数交易日（run、high-level backtest），ETF 日期并集从 requested start 起与指数日历比对（run、纯 backtest、high-level）；新增 5 例回归（小缺口 01-02/01-03、整月 2025-01 缺失，run + 纯回测 + high-level）且均硬失败点名缺失日；长假起点仍通过；`_noop_run_result` 补 `replayed_tail_month_end`/`unverified_tail`；auto 回看截到缓存最小日；CLI run/status 显示待确认尾部；真实缓存网络守卫复验 `cache`/`auto` 均不触网且主/固定数字与 fix round 0/1 完全一致（§9）。
- [x] 回测：主分支 0+5000（核心 4750）、固定分支 100k+0（`is_contribution_day=False`）、TWR 开盘入金公式/零资本跳过/365 年化、TWR 回撤与权益回撤分离、年度与压力年（2015/2016/2018/2022）、510300 基准、JSON/Markdown 输出、callable API、无未来函数、无编造数字。
- [x] 目标 **89 passed**（最终 8.78s）；纯内核+数据+新测试 **428 passed**（11.57s）；全量 **1794 passed**（最终 39.59s，`-W error`）；既有测试未改。
- [x] 真实缓存只读冒烟（回测 + 临时账本）通过；未写真实 `data/portfolio/`、未改 `data/cache/`、`data/derived/`；临时输出/目录已清理。
- [x] 未改其他任务文件、未安装依赖、未 `git init/commit`、未派生子代理；共享任务 `task-9` 收尾置 completed（记录见任务板）。
