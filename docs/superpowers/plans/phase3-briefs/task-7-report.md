# Task 7 报告：黑天鹅 overlay 验证 harness `bubble/risk_study.py`

- 任务：阶段 3 / Task 7（共享任务 `task-8`）；实现者：`impl-risk-study`；日期：2026-12-21
- 状态：**实现完成 + 修复轮 1（独立评审 2 Important、无 Critical；见 §9）；定向测试 80 passed；全量 1743 passed；真实缓存（2014-01-02~2025-03-31）CLI 冒烟成功（cache 与 auto 输出一致）**；真实阈值对照结论留给 Task 8，本报告只给冒烟数字与口径/限制。
- 依据：`task-7-brief.md`；设计 §9.7、§14、§10.3/§10.4 同口径（整手/T+1/停牌/涨跌停/成本）；`task-1-report.md` §6；`github-research-risk.md` §3(c)。
- 未改其他文件（`risk.py` / `fund_data.py` / `permanent.py` / `paper.py` / 现有测试 / 计划 / 台账 / 配置均未动）；未安装依赖；未联网（本次只用 Lead/Task 2 已备好的缓存）；未创建/修改 `data/` 下任何文件（冒烟 JSON 只写系统临时目录）；未派发子代理。

## 1. 交付文件

| 文件 | 说明 |
|---|---|
| `bubble/risk_study.py`（新建，约 109 KB / 2421 行） | 纯函数 overlay/buy_hold 模拟、episodes、误触发/两种口径漏触发、分年指标、JSON 化、摘要与 CLI；消费 `bubble.risk`、`bubble.cost`、`bubble.engine.LIMIT_THRESHOLDS`、`bubble.fund_data`、`bubble.sources`、`bubble.data` |
| `tests/test_risk_study.py`（新建，约 127 KB / 2749 行） | 80 项离线测试（合成帧 + tmp_path 缓存 + monkeypatch 取数）；不读写真实 `data/`，不联网；含修复轮 1 的 7 项回归 |
| `docs/superpowers/plans/phase3-briefs/task-7-report.md`（本文件） | 报告 |

## 2. 公共 API（`bubble.risk_study.__all__`）

```python
PROJECT_ROOT
STUDY_YEARS = (2015, 2016, 2018, 2022)
OVERLAY_MODES = ("reduce_clear", "clear_only")
STUDY_MODES = ("buy_hold", "reduce_clear", "clear_only")
DEFAULT_INITIAL_CAPITAL = 100_000.0
DEFAULT_BREADTH_PATH = <root>/data/derived/breadth.csv
DEFAULT_INDEX_CACHE_DIR = <root>/data/cache          # sources 缓存根（其下 index/sh000001.csv）
DEFAULT_ETF_CACHE_DIR = <root>/data/cache/etf_bs     # fund_data 缓存（其下 sh510300.csv）
WHIPSAW_WINDOW_DAYS = 60
MISSED_DRAWDOWN_THRESHOLD = -0.15
NO_STRESS_DRAWDOWN_THRESHOLD = -0.05
TRIGGER_REASON_KEYS = ("ret_1d","ret_5d","drawdown_60d","limit_down_count","limit_down_ratio","vol_20d_ann")
OVERLAY_DAILY_COLUMNS / BUY_HOLD_DAILY_COLUMNS      # 列顺序常量

@dataclass
class RiskOverlayResult:
    daily: pd.DataFrame        # 研究窗口逐日
    trades: list[dict]         # 逐笔委托/成交（含 expired）
    episodes: list[dict]       # 可行动风险进入
    metrics: dict[str, Any]    # 全期 + 分年 + counts（JSON 可序列化）

def run_risk_overlay(index, breadth, etf, config, *, start_date, end_date,
                     mode="reduce_clear", initial_capital=100000.0) -> RiskOverlayResult
def run_buy_hold(etf, *, start_date, end_date, initial_capital=100000.0) -> RiskOverlayResult
def compare_risk_study(index, breadth, etf, config, *, start_date, end_date,
                       modes=("buy_hold","reduce_clear","clear_only"),
                       initial_capital=100000.0) -> dict   # 仅新增可选 initial_capital
def result_to_dict(result: RiskOverlayResult) -> dict
def format_summary(comparison: Mapping[str, Any]) -> str
def main(argv: Sequence[str] | None = None) -> int       # 0 成功；2 参数/数据/取数错误
```

- 签名与 brief 一致（测试用 `inspect.signature` 锁定参数名/位置/默认值）；`compare_risk_study` 只在末尾增加了可选 `initial_capital`（brief 调用方式不变）。
- 测试还直接使用了少量内部纯函数：`_tradability_block_reason`（涨跌停/停牌边界）、`_sellable_shares` / `_consume_lots`（T+1/FIFO）、`_default_warmup_start`（CLI 预热默认）；这些不是对外契约。

## 3. 结果 schema（Task 8 直接消费）

### 3.1 `trades[i]`（成交与失败委托都记录；日期均为 `YYYY-MM-DD` 字符串）

```json
{
  "date": "2015-06-22", "signal_date": "2015-06-19", "side": "sell", "reason": "risk_clear",
  "status": "filled", "shares": 24900, "intended_shares": 24900,
  "price": 4.0, "turnover": 99600.0,
  "cost": {"commission": 298.8, "stamp_duty": 49.8, "transfer_fee": 0.996, "slippage": 99.6, "total": 449.196},
  "cost_total": 449.196, "target_exposure": 0.0, "target_shares": 0,
  "equity_open": 99600.604, "shares_after": 0, "cash_after": 99151.408,
  "block_reason": null
}
```
- `reason ∈ {"initial_buy","risk_reduce","risk_clear","risk_recover"}`；`signal_date` 为触发收盘日（`initial_buy` 为 `null`）。
- `expired`：`shares=0`、`price=null`、`turnover=0`、`cost` 全 0、`cost_total=0`；`intended_shares` 为原本想下的整手数；`block_reason ∈ {"suspended","limit_up","limit_down","t_plus_one"}`；不扣成本、不记成交、`shares_after/cash_after` 为未成交后的值。
- `cost` 来自 `bubble.cost.trade_cost(..., DEFAULT_PARAMS)`（卖出含印花税）；`target_shares` 是当日开盘权益算出的理论目标，`intended_shares` 是实际可下的整手数（受成本/现金/整手约束，可能小于 `|target_shares - shares|`）。
- 一笔委托要么全部成交要么 `expired`（不做部分成交）；`target_shares`/`intended_shares` 均 100 的倍数。

### 3.2 `daily`（`DATE` 为 `datetime64[ns]`；顺序即研究交易日历）

overlay（`OVERLAY_DAILY_COLUMNS`，22 列）：
`date, market_close, etf_open, etf_close, etf_prev_close, risk_state, raw_level, trigger_reasons, exposure_state, target_exposure, actual_exposure, shares, cash, equity, nav, daily_return, drawdown, order_side, order_status, order_reason, order_intended_shares, order_shares`
- `risk_state`：**收盘后**状态机输出（`normal/insufficient/reduce/clear`）；`raw_level`、`trigger_reasons` 直接取 `compute_risk_frame`（`trigger_reasons` 为 tuple）。
- `exposure_state`/`target_exposure`：**当日开盘**采用的暴露档位及其来源（前一指数交易日收盘状态；研究首日取 start 前一日收盘状态，无前一日则为 `normal`）。`target_exposure`：normal/insufficient → 1.0；reduce → `1 - config.reduce_fraction`（默认 0.5）；clear → 0.0。
- `actual_exposure = shares*etf_close/equity`（收盘实际暴露，会随行情漂移）；`nav = equity/initial_capital`；`daily_return = equity/prev_equity - 1`（首日 `prev_equity=initial_capital`）；`drawdown = nav/running_peak - 1`（全期峰值）。
- `order_side ∈ {null,"buy","sell"}`；`order_status ∈ {"none","filled","expired"}`；`order_reason` 同上；`order_intended_shares`/`order_shares` 为当日委托意图/实际成交股数（无单/失败时 0）。
- 类型：数值列 float64；`shares, order_intended_shares, order_shares` int64；`date` datetime64[ns]；index RangeIndex。

buy_hold（`BUY_HOLD_DAILY_COLUMNS`，18 列）：
`date, etf_open, etf_close, etf_prev_close, exposure_state, target_exposure, actual_exposure, shares, cash, equity, nav, daily_return, drawdown, order_side, order_status, order_reason, order_intended_shares, order_shares`
- 无风险状态/触发列；`exposure_state` 恒为 `"buy_hold"`、`target_exposure` 恒 1.0（首日停牌/涨停导致未建仓的几天 `actual_exposure=0`）。

### 3.3 `episodes[i]`（只记录**可行动**风险状态进入；`reduce_clear`: reduce/clear；`clear_only`: clear）

```json
{
  "episode_id": 1, "level": "reduce", "prev_state": "normal",
  "continuing_from_prior_data": false,
  "entry_date": "...", "last_date": "...", "exit_date": "...", "exit_reason": "recovered",
  "duration_days": 3, "entry_raw_level": "reduce",
  "trigger_reasons": ["ret_1d"],
  "entry_indicators": {"market_close":..., "ret_1d":..., "ret_5d":..., "drawdown_60d":...,
                        "ma":..., "vol_20d_ann":..., "up_ratio":..., "limit_down_ratio":...,
                        "limit_down_count": 0},
  "fwd_5d_index": null|float, "fwd_5d_etf": null|float,
  "fwd_20d_index": ..., "fwd_20d_etf": ..., "fwd_60d_index": ..., "fwd_60d_etf": ...,
  "fwd_20d_max_drawdown_index": ..., "fwd_20d_max_drawdown_etf": ...,
  "fwd_60d_max_drawdown_index": ..., "fwd_60d_max_drawdown_etf": ...,
  "false_trigger_20d": null|bool, "no_stress_20d": null|bool, "effective_trigger_20d": null|bool,
  "is_whipsaw": false, "whipsaw_after_episode_id": null, "trading_days_since_recovery": null
}
```
- 进入条件：`state_i ∈ 可行动集合` 且 `state_i != state_{i-1}`（`i=0` 也视为进入，`prev_state` 取 start 前一日状态或 null；若 start 前一日已是同一风险态，`continuing_from_prior_data=true`）。
- `duration_days` = 该 `level` 连续停留的交易日数；`last_date` = 该档位最后一天；`exit_date` = 离开该档位的第一天（`recovered` 时为恢复 normal 的首日）；`exit_reason ∈ {"recovered","escalated_to_clear","end_of_data"}`；`reduce→clear` 升级：reduce episode 以 `escalated_to_clear` 结束，同日 close 进入新 clear episode（`prev_state="reduce"`）。
- `trigger_reasons` = 进入日风控帧的 reasons（只列决定 raw_level 那档的命中指标；Task 1 口径）；`entry_indicators` 附当时指标与广度 `limit_down_count`。**计数归桶（修复轮 1）**：`counts.trigger_reasons` 按 `entry_raw_level` 归桶而非 `level`——正常进入时二者相同；`continuing_from_prior_data=true` 的 episode 当日 raw 可能是 normal/reduce/clear/insufficient，只有 raw 为 reduce/clear 才计入对应桶，raw normal/insufficient（reasons 为空）自然不计入，避免把延续态错归当前档位（真实首条 clear continuing、raw=reduce、reasons=["vol_20d_ann"] → 计入 reduce 桶）。
- fwd：从 `entry_date` 收盘起 `entry + 5/20/60` 个交易日的 sh000001（`index`）与 510300（`etf`）收盘收益；不足 horizon → `null`。`fwd_*_max_drawdown_*`：窗口 `[entry, entry+h]`（含 entry）内滚动峰→谷的最大回撤（≤0）。
- `false_trigger_20d = fwd_20d_index > 0`；`no_stress_20d = fwd_20d_max_drawdown_etf > -5%`；`effective_trigger_20d = fwd_20d_index < 0`；`fwd_20d_index` 缺失时三者均为 `null`（不出现在 fwd20 比率分母中）。
- whipsaw（修复轮 1 去重）：某次可行动 episode `exit_reason="recovered"`（恢复 normal 的首日）后的 **60 个交易日内**（`1 ≤ gap ≤ 60`）再次进入可行动风险状态 → 后一次 episode `is_whipsaw=true`、`whipsaw_after_episode_id`=上次恢复的 episode id、`trading_days_since_recovery`=gap。**`prev_state` 已是本模式可行动风险态的进入不算新一次进入**：`reduce_clear` 跳过 `prev_state ∈ {reduce, clear}`（故 reduce→clear 升级不计 whipsaw，避免与同一风险段的 reduce episode 重复计数）；`clear_only` 的可行动态只有 clear，跳过 `prev_state == "clear"`，而 **reduce→clear 的 clear 进入仍可计一次**（clear_only 下 reduce 不行动，clear 才是恢复后的首个可行动进入）。

### 3.4 `metrics`（全部 JSON 可序列化：无 NaN/inf；缺失为 null；日期 ISO 串）

```
{
  "mode": "reduce_clear",
  "start_date": "2015-01-05", "end_date": "2025-03-31",        # 请求边界（归一化到日期）
  "study_start_date": "...", "study_end_date": "...",           # 实际首/末研究交易日
  "initial_capital": 100000.0,
  "warmup_rows": 245,                                           # start 之前的指数行数（buy_hold 恒 0）
  "years": [2015, ..., 2025],                                   # 研究窗口覆盖的自然年（升序，int）
  "study_years": [2015, 2016, 2018, 2022],                      # STUDY_YEARS 中实际出现的（升序）
  "full": { ...period..., "counts": {...} },
  "by_year": { "2015": {...period...}, ..., "2025": {...} },    # 字符串键；每年都含 counts
  "counts": {...},                                              # = full.counts（便捷）
  "notes": ["...口径说明..."]
}
```

`period`（`full` 与每个 `by_year[year]`）：
- `start_date`, `end_date`, `trading_days`
- `start_nav`, `end_nav`, `start_equity`, `end_equity`（分年：`start_nav`=上年末 NAV，`start_equity`=上年末权益；首个研究年 `start_nav=1.0`）
- `total_return`（`end_nav/start_nav - 1`）、`annualized_return`（`(end_nav/start_nav)**(252/trading_days)-1`；不足一年也按 252 年化，2025 为部分年）
- `max_drawdown`（NAV 回撤 ≤0；路径含期初参考点；分年以「上年末→该年末」为路径，故年初下跌计入该年）、`max_drawdown_peak_date`、`max_drawdown_trough_date`、`max_drawdown_recovery_date`（无回撤/未在区间内收复 → null）
- `volatility`（区间日收益样本标准差 ddof=1 × sqrt(252)；<2 个收益 → null）、`calmar`（`annualized_return/|max_drawdown|`，无回撤或年化 null → null）
- `avg_exposure`、`min_exposure`、`max_exposure`（`actual_exposure` 收盘实际暴露）
- `total_cost`、`cost_breakdown`（`commission, stamp_duty, transfer_fee, slippage, total`；仅 filled；按成交日归期/归年）

`counts`：
- `episodes`, `reduce_episodes`, `clear_episodes`, `triggers: {reduce, clear, total}`（=可行动 episodes 按 level 计数），`trigger_reasons: {reduce:{六指标计数}, clear:{...}}`（仅 entry episodes；**按 `entry_raw_level` 归桶**，见 §3.3；和可 > episodes）
- `episode_entries`: `[{episode_id,date,level,trigger_reasons,continuing_from_prior_data}]`；`recovery_dates`: 恢复 normal 的首日（落在本期）；`whipsaw_count`, `whipsaw_episode_ids`（修复轮 1 去重后；真实 reduce_clear 为 22 个）
- `episodes_with_fwd20`, `false_trigger_20d_count/rate/episode_ids`, `no_stress_20d_count/rate/episode_ids`, `effective_trigger_20d_count/rate/episode_ids`（rate 分母 = `episodes_with_fwd20`，无则 null）
- **状态天数**（来自收盘 `risk_state`）：`reduce_days`, `clear_days`, `normal_days`, `insufficient_days`（`buy_hold` 全 0）
- **暴露天数**（来自当日 `target_exposure`）：`exposure_days: {full, reduce, clear}`, `exposure_reduce_days`, `exposure_clear_days`, `defensive_days`（`exposure_reduce_days+exposure_clear_days`）。`clear_only` 下 reduce 状态天数仍计入 `reduce_days`，但 `exposure_reduce_days=0`。
- 交易：`trades_filled`, `trades_expired`, `buys`, `sells`, `expired_by_reason: {suspended, limit_up, limit_down, t_plus_one}`, `buy_amount`, `sell_amount`（filled 成交额之和）
- 回撤/漏触发（**两种口径都输出；都按谷值日期归期/归年；`buy_hold` 不做漏触发判定=0/[]，但两种回撤计数都算**）：
  - **ATH 周期口径**（原口径）：`major_drawdown_episodes`（≥15% 的 ETF 收盘“滚动峰值→随后谷值”区间数，仅在新高后开新周期）、`missed_drawdown_count`、`missed_drawdowns: [{peak_date,trough_date,recovery_date,drawdown}]`
  - **局部峰→谷摆动口径**（修复轮 1 新增，15% 反转确认 ZigZag）：`swing_drawdown_episodes`、`swing_drawdowns: [{peak_date,trough_date,recovery_date,drawdown,triggered}]`（overlay 的 `triggered` 为 bool；`buy_hold` 为 null）、`missed_swing_drawdown_count`、`missed_swing_drawdowns: [{peak_date,trough_date,recovery_date,drawdown}]`

### 3.5 `compare_risk_study` 返回（JSON 可序列化）

```json
{
  "meta": {
    "start_date": "...", "end_date": "...", "study_start_date": "...", "study_end_date": "...",
    "trading_days": 2488, "warmup_rows": 245, "initial_capital": 100000.0,
    "modes": ["buy_hold","reduce_clear","clear_only"], "study_years": [2015,2016,2018,2022],
    "config": {risk_config_to_dict},
    "cost_params": {commission_rate, commission_min, stamp_duty_rate, transfer_fee_rate,
                    slippage_rate, cash_yield: 0.0, note},
    "notes": [...]
  },
  "results": { "<mode>": {"mode", "metrics", "trades", "episodes", "daily"} }
}
```
- `results[mode]` 即 `result_to_dict(result)`；`daily` 为逐日记录列表（`trigger_reasons` 为 list；日期 ISO）。
- 所有模式必须共享完全相同的交易日序列；否则 `ValueError("各模式的交易日历不一致...")`（例如 ETF 多了不在指数日历内的日期）。
- `modes` 仅含 `buy_hold` 时 index/breadth 不参与（可为 `None`）；`meta` 的 `warmup_rows/study_years` 优先取 overlay 模式（buy_hold 的 warmup 恒 0）。
- JSON 大小：真实 2488 日 × 3 模式（含 daily + 41 episodes + 108 笔委托）约 **6.3 MB**（`json.dumps(indent=2)`）；CLI cache 模式全程约 **2.4 s**。

## 4. CLI

```
python -m bubble.risk_study --start 20150105 --end 20250331 \
    [--risk-config config/risk_rules.json] [--json-out output/risk_study.json] \
    [--source auto|cache] [--warmup-start YYYYMMDD] [--breadth PATH] \
    [--index-cache-dir DIR] [--etf-cache-dir DIR] \
    [--initial-capital 100000] [--modes buy_hold reduce_clear clear_only]
```
- 默认：`--risk-config` → `load_risk_config(None)`（`config/risk_rules.json`）；`--source auto`；`--warmup-start` 默认 **start 前一年的 1 月 1 日**（2015-01-05 → 2014-01-01）；`--modes` 默认全部三个；`--breadth data/derived/breadth.csv`；`--index-cache-dir data/cache`；`--etf-cache-dir data/cache/etf_bs`。
- 取数（均在 CLI 层，纯函数不取数）：
  - 指数：`sources.fetch_daily("sh000001", warmup_start, end, asset="index", source="auto"|"cache", cache_dir=index_cache_dir, validate=True)`，`close → market_close`。`auto` 缓存不覆盖会联网重抓；`cache` 严格只读、缺失/不覆盖报错。
  - ETF：`auto` → `fund_data.fetch_etf_qfq_baostock("510300", warmup_start, end, cache_dir=etf_cache_dir)`；`cache` → 直接读 `<etf-cache-dir>/sh510300.csv`（不触网，先 `data.validate_coverage` 校验 warmup_start..end 覆盖）。**注意**：`fund_data` 缓存不合并分段；Task 8 预取时请以 2014-01-01~2025-03-31 一次落盘，之后再跑本 CLI 的 auto 也会命中同一缓存，不会改写。
  - 广度：`--breadth` CSV（`date,up_count,limit_down_count,total`）；由 `compute_risk_frame` 严格校验（覆盖 index 每个交易日、total 必填）。
- 输出：先打印 `format_summary` 中文表格（每模式全期+全部年份行、触发/原因/whipsaw、**ATH 周期与局部摆动两种漏触发**、误触发/成本；每个 overlay 模式有「起始」行显示沿用 start 前收盘状态/首日目标暴露/首日实际暴露/首笔成交；出现 <200 交易日的年份时追加「部分年…年化按 252 放大」注记），若 `--json-out` 则创建父目录并写完整 `compare` JSON（`ensure_ascii=False, allow_nan=False`）；错误写 stderr、返回 2、不写半截 JSON（JSON 在全部计算成功后才写）。
- 本次真实冒烟：
  - `--source cache`：exit 0；`--source auto`：exit 0；两者 `metrics` 逐字段相等（缓存命中，无网络）。
  - `data/cache/index/sh000001.csv` 2733 行 2014-01-02~2025-03-31；`data/cache/etf_bs/sh510300.csv` 2733 行、无空值、`tradestatus` 全 1、无零成交量；`data/derived/breadth.csv` 3700 行 2010-01-04~2025-03-31；研究窗口 **2488** 个交易日，`warmup_rows=245`（2014-01-02~2014-12-31）。
- 注意：baostock 真实抓取会往 stdout 打 `login success!`/`logout success!`（本次缓存冒烟没有触发）；Windows 终端代码页可能导致中文显示乱码，重定向/报告请以 `--json-out` 的 UTF-8 JSON 为准。

## 5. 口径与裁定（brief 留白处的默认选择；均已写入模块 docstring + `metrics.notes`）

1. **预热与起始状态（最重要；修复轮 1 Lead 裁定：保持连续策略口径、不改行为）**：`compute_risk_frame` 在截到 `end_date` 的全量 index 上计算（保留 start 之前行做预热）；`advance_risk_state` 从 `None` 起**逐行推进整个序列**（预热行 → insufficient，首个可评级行起 normal/reduce/clear）。首日开盘暴露 = **start 前最后一个指数交易日收盘状态**的映射；无前一日数据（数据从 start 开始）视为 normal。→ 真实数据 **2014-12-31 收盘状态为 `clear`**（2014-12-22 `limit_down_ratio` 触发、之后 raw reduce 维持 clear），故真实运行时 `reduce_clear`/`clear_only` **2015-01-05 以 0% 暴露起步、无初始买入**，直到 2015-01-14 恢复 normal、**2015-01-15 开盘首次买回**；首条 episode `entry_date=2015-01-05, continuing_from_prior_data=true`。这是「用 2014 预热并沿用状态滞回」的直接结果，不是 bug。**裁定：保留该口径**；已在 `metrics.notes`（JSON 自包含）、`meta.notes` 与 CLI 摘要「起始」行写明「研究首日沿用 start 前收盘状态；真实数据 2014-12-31 收盘 clear → 2015-01-05 以 0% 起步（continuing_from_prior_data=true），恢复后才买回」。**Task 8 必须披露该起始状态及其对 2015 对比的影响**；不再提供“首日强制 normal”变体（若 User 后续要求另议）。
2. **`insufficient`**：按 100% 暴露（不产生信号），`insufficient_days` 只统计研究窗口内收盘状态为 insufficient 的天数。样本长度：截到 end 的指数行数 `< max(config.warmup_days, 60, 21, 6, config.ma_window)` → `ValueError("样本长度不足...")`（默认 60；59 行报错、60 行可用）；不足 60 行预热但总长度足够时，前段 insufficient 照常计数（测试覆盖从 row30 起算）。
3. **暴露映射**：reduce 暴露 = `1 - config.reduce_fraction`（默认 0.5；配置 0.4 时降为 60%，测试覆盖）；与 paper 的「进入时固定股数目标」不同——overlay 是**权重口径**，与 research-risk §3(c) 一致；`clear_only` 仍用同一状态机序列，只是 reduce 不改变暴露。
4. **仅在目标档位变化/失败重试时调仓**；状态持续期间**不做漂移再平衡**（reduce 期间实际暴露可偏离 50%，`actual_exposure` 每日给出）。目标股数按**调仓当日开盘权益** `cash + shares*open` 重算；`reduce_clear` 的 reduce 目标不固定为进入时股数。
5. **重试**：卖单（reduce/clear）被停牌/跌停/T+1 拦截 → `expired`，不记成交/不扣成本；只要次日收盘状态仍要求更低暴露（或仍与已就位档位不同），次日开盘按新开盘权益重算目标并重试。买单（initial_buy/risk_recover）被停牌/涨停拦截同样次日重试，除非目标档位先改变。若状态先恢复 normal 而原卖单未成交 → 按状态机恢复、不强制卖（此时 desired=1.0 与已就位 1.0 相同，不会交易）。若价格反向使目标股数 ≥ 当前持股（如 reduce 进入日开盘已大跌），不会买入补到 50%：`target_shares <= shares` 时只卖不买；目标与持股恰好相同 → 记为已就位、无交易。
6. **整手/成本/现金**：目标股数向下取整到 100 股；买入取 `min(目标差, 最大可负担整手)`，买入后现金 ≥ 0（含全部成本）；卖出为整手差额（持仓始终为 100 倍数）；`DEFAULT_PARAMS`（佣金 3‰ 最低 5 元、卖出印花税 0.5‰、过户费 0.01‰、滑点 0.1%，含 ETF 卖出印花税，保守）；浮点金额不做分位取整（与 `trade_cost` 一致）；**现金收益 0、无外部现金流** → 权益回撤 = TWR 回撤，市场暴露回撤对照 `buy_hold`。
7. **T+1**：FIFO lots 记录 `buy_date`，仅 `buy_date < exec_date` 的批次可卖；本设计买卖都在开盘且卖出信号来自前一收盘，结构上总满足（测试校验卖出日 > 所有买入日）；`_sellable_shares`/`_consume_lots` 另有同批不可卖/T+1 触发 `expired("t_plus_one")` 的直接单测（正常路径不应出现）。
8. **停牌/涨跌停**：停牌 = `volume` NaN/≤0 或 `tradestatus==0`（ETF 验证允许 volume 为 NaN 表示停牌；负/inf 报错；`tradestatus` 列可缺省，缺省只按 volume 判断）；涨跌停按 `engine.LIMIT_THRESHOLDS["main"]=9.7%`：买 `open < prev_close*(1+9.7%)`、卖 `open > prev_close*(1-9.7%)`，**等号不可成交**（直接单测边界）。`prev_close` 用 ETF 帧自带列（不做 shift 推断），要求窗口内有限正数。
9. **`buy_hold`**：研究首日开盘按 100% 目标买入（受成本/整手约束，真实 2015-01-05 买 33700 股 @2.9478），之后永不因行情调仓；首日停牌/涨停 → `expired` 后次日开盘重试初始建仓（只是完成 initial_buy，不是再平衡）；资金买不起一手 → 保持现金、`positioned` 置位、不再尝试。无 episodes/触发；**两种回撤口径都计算**（`major_drawdown_episodes` 与 `swing_drawdown_episodes`/`swing_drawdowns`，后者 `triggered=null`），但不做漏触发判定（`missed_*` 恒 0/[]）。
10. **episodes 是「可行动进入」**：`reduce_clear` 记 reduce 与 clear（含 reduce→clear 升级为新 episode）；`clear_only` 只记 clear。研究首日已在风险态记 episode 并 `continuing_from_prior_data=true`（真实数据首条如此）；其 `entry_raw_level/reasons` 取首日行（可能 raw normal/reasons=[]）。**`trigger_reasons` 计数按 `entry_raw_level` 归桶**（正常进入时 raw==level；continuing 且 raw 为 reduce/clear 才计入相应桶，raw normal/insufficient 不计入；修复轮 1 起，真实首条 continuing clear/raw reduce/vol_20d_ann 从 clear 桶移到 reduce 桶）。
11. **误触发/有效触发/无实质压力**：`false_trigger_20d = fwd20 指数 > 0`（严格大于）；`effective_trigger_20d = fwd20 指数 < 0`（严格小于；恰 0 两者皆 false）；`no_stress_20d = fwd20 ETF 最大回撤 > -5%`（严格大于；按 ETF 收盘窗口峰值→谷值）。分母只用有 fwd20 的 episodes；数据末端不足 horizon → null。
12. **whipsaw（修复轮 1 去重）**：广义化为「任一可行动 episode 恢复 normal 后 60 个交易日内再次进入可行动风险状态」；`gap = 新 entry index - 恢复 normal 首日 index`，`1 ≤ gap ≤ 60` 计入（边界 60/61 有测试）。**同一风险段内的升级/延续不重复计**：若 `prev_state` 已是本模式可行动风险态（`reduce_clear`: reduce/clear；`clear_only`: clear），该进入不计 whipsaw——因此 `reduce_clear` 的 reduce→clear 升级 clear episode 不再与同段的 reduce episode 重复计数；`clear_only` 下 reduce 不是可行动态，从 reduce 进入 clear 的 clear episode 仍可计一次（见 `clear_only_whipsaw_closes` 回归测试）。首日 continuing（prev_state 同为该风险态）同样跳过。真实数据默认配置下 41 episodes 中 whipsaw 为 **22**（修复前误计 28；被去重的升级 clear episode 为 4、16、20、25、34、37，另 12/30/39 等升级本就不在 60 日窗口内）；真实 `clear_only` 仍为 10。
13. **漏触发（两种口径都报告；修复轮 1 扩展）**：只对 overlay（含 clear_only）判定；标的 = **510300 收盘价**；`triggered` = 峰日..谷日（含两端）任一日状态属于可行动集合（reduce_clear: reduce/clear；clear_only: clear）；`recovery_date` = 谷后首个收盘 ≥ 峰值（或局部峰）的日期（可能 null）；均按**谷值日期**归年；full 与分年同口径；`buy_hold` 不算漏触发。
    - **(a) ATH 周期口径**（原 `_find_drawdown_episodes`，键 `major_drawdown_episodes` / `missed_drawdown_count` / `missed_drawdowns`）：滚动峰值→随后最低收盘（峰后未创新高前）→ 回撤 `<= -15%`（差值形式，100→85 恰 -15% 计入；-14.9% 不计），仅在新高后开启新周期。**局限：长期水下周期内的次级下跌（2018、2022、2023-24 等）不计入**。
    - **(b) 局部峰→谷摆动口径**（新增 `_find_swing_drawdowns`；键 `swing_drawdown_episodes` / `swing_drawdowns` / `missed_swing_drawdown_count` / `missed_swing_drawdowns`）：**15% 反转确认 ZigZag**——从候选峰（创新高上移）下跌 ≥15% 进入下跌段并跟踪最低收盘，从候选谷反弹 ≥15% 确认谷并记录一笔峰→谷摆动，随后以反弹日为候选峰起点继续；数据结束仍在下跌段则记录未完成摆动。摆动互不重叠（至少间隔一次 ≥15% 反弹确认），覆盖 2018/2022/2023-24 等水下周期内的局部峰。真实数据得 8 笔摆动（见 §7）。
    - **报告要求**：Task 8 必须同时报告两种口径的 `episodes / missed` 计数与清单，并说明 ATH 口径低估漏触发；**不得仅凭 ATH 口径的 0/2 宣称“无 ≥15% 回撤漏触发”**（真实 clear_only 在摆动口径下漏 2/8：2022-07-04→2022-10-31、2023-01-30→2024-02-02）。
14. **指标口径**：最大回撤 = NAV 路径（含期初参考点）的 `min(nav/running_peak-1)`；分年以 **上年末 NAV** 为期初参考（所以 2016/2022 等年初下跌计入该年，峰日可为上年末日期），全期以 1.0 期初、峰日可为首日；无回撤时 peak/trough/recovery 均 null；波动 = 日收益样本标准差(ddof=1)×sqrt(252)（分年首日收益以上年末为基）；年化 = `(end_nav/start_nav)**(252/trading_days)-1`（分年同公式；**2025 为 57 个交易日的部分年**，2025 年化会被按 252 放大，不代表完整年度收益）；Calmar = 年化/|MDD|；成本按成交日归期/归年；`major_drawdown_episodes` 与 `swing_drawdown_episodes` 均按谷值日期归年。**部分年提示**：`metrics.notes` 与 `format_summary` 在出现 <200 交易日的年份时追加注记（真实 2025：57 个交易日）。
15. **数据校验**：非 DataFrame/缺列/空帧/日期非法/重复/逆序/时区/数值或布尔日期 → `ValueError`；`start_date/end_date` 拒绝 int/bool（避免 20240102 当纳秒），接受 `YYYYMMDD`、`YYYY-MM-DD`、`date`/`Timestamp`；`start>end`、`initial_capital<=0/非有限/布尔` → `ValueError`；`mode` 仅 reduce_clear/clear_only（buy_hold 用 `run_buy_hold`）→ 否则 `ValueError`。边界：窗口内首/末交易日与请求 start/end 相差 ≤7 自然日（与 `bubble.data.validate_coverage` 同容差），超出 → `index/etf 未覆盖请求区间`；区间内无指数交易日 → `没有交易日`；指数行数 `< 有效预热` → `样本长度不足`。overlay 要求 **etf 在每个研究窗口指数交易日都有一行**（缺行点名日期并 `ValueError`，不当作停牌）；ETF 的额外行（不在指数日历内）在 overlay 忽略，但 `compare` 会因与 `buy_hold` 日历不一致报错；`buy_hold` 单用自己的 ETF 日历（区间内 ETF 行）；ETF 必需列 `date, open, close, prev_close, volume`（`tradestatus` 可选），窗口内 `open/close/prev_close` 有限正数、`volume` 有限≥0 或 NaN、`tradestatus` 0/1；ETF 不做 `high/low` 校验（未使用）。
16. **JSON 化**：`metrics/trades/episodes` 构造即纯 Python 类型；`result_to_dict` 把 daily 记录化并把 tuple 转 list、Timestamp 转 ISO、NaN/inf → null；`json.dumps(..., allow_nan=False)` 有测试；`result.daily` 本身是 DataFrame（不直接 JSON 化，请用 `result_to_dict`）。`result_to_dict` 返回独立副本，改它不影响 result。
17. **JSON 自包含 notes（修复轮 1）**：`metrics.notes` 与 `meta.notes` 相同，包含起始状态口径（2014-12-31 clear → 2015-01-05 0% 起步）、whipsaw 去重规则、两种漏触发口径与算法、`trigger_reasons` 按 `entry_raw_level` 归桶、部分年（2025 57 个交易日）年化放大提示；Task 8 的 JSON 即使脱离本报告也能看到这些约定。

## 6. 测试证据

项目解释器：`C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe`。

### 6.1 RED（实现前）

先写 `tests/test_risk_study.py`（当时 `bubble/risk_study.py` 尚未落盘）：
```
python -m pytest -q -W error tests/test_risk_study.py
ERROR tests/test_risk_study.py ... ModuleNotFoundError: No module named 'bubble.risk_study'
1 error
```
（实现落盘后首轮真实/合成运行暴露并修正了 15 处测试期望/实现细节：initial_buy 的 `signal_date` 应为 null、减仓暴露天数、warmup_days=65 的 off-by-one、2016-01-01 属 bdate 周末外的工作日、ETF 首部缺行需切到窗口内、`tradestatus` int64 赋值 0.5 的 dtype 问题等；均为测试期望/口径修正，无产品语义弱化。）

### 6.2 GREEN（定向，最终代码）

```
python -m pytest -q -W error tests/test_risk_study.py
80 passed in 7.00s
```
（实现完成时 73 项；修复轮 1 新增 7 项回归后 80 项，全部通过。）

### 6.3 全量

- 修复轮 1 之前（Wave-2 并行在途期间）曾出现 `74 failed, 1662 passed`、`46 failed, 1690 passed`；失败**全部集中在当时尚未完成的 `tests/test_permanent_backtest.py` / `tests/test_permanent_cli.py`**（`bubble.permanent` 尚缺 `compute_twr_metrics` / `run_permanent_backtest` / `run` 等属性或其断言未落地），与 `risk_study` 无关。
- **修复轮 1 最终（各队友落盘完成后，本次最新）**：
  ```
  python -m pytest -q -W error tests
  1743 passed in 33.79s
  ```
  **0 failed**；包含本任务 80 项 + 既有基线 + Task 1/2/3/4/5/6 等全部测试；**未发现任何既有测试回归或 `risk_study` 失败**。

### 6.4 测试覆盖清单（80 项）

- 常量/签名（3）：`STUDY_YEARS`/模式/窗口/阈值常量；缓存目录默认；`RiskOverlayResult` 字段与三个公开函数签名（参数名/位置/默认值）。
- 场景 A `reduce→normal→reduce`（12）：daily 列/dtype；状态与暴露时间线（信号日收盘状态、次日开盘才换档）；逐笔委托日期/方向/原因/股数/价格；现金/成本/整手目标（含恢复买回被现金约束 12300 而非 24800）；逐笔 cost 对 `trade_cost(DEFAULT_PARAMS)`；equity/nav/return/drawdown/exposure 恒等式；episodes 字段与 whipsaw；fwd5/20/60、前向回撤、误触发/有效触发/无实质压力；计数与全期指标；年化/波动/Calmar 公式；未来行不变性（改 row70 之后 + 截断到 row69 逐位一致）；次开成交价（open 覆盖为 4.2/3.8/4.1）。
- 场景 B 升级（3）：reduce→clear 升级（同日 close 新 clear episode）+ 恢复买回；fwd/flags/counts；默认配置多原因（`["ret_1d","ret_5d"]`）与 reduce 单原因（`["ret_1d"]`）。
- 成本/整手/比例（2）：恒价 4.00 的精确手算（24900→12500→12300 股；现金 0.604→49775.104→377.812；成本 399.396→225.5→197.292；总 822.188）；`reduce_fraction=0.4` → 60% 暴露、卖 10000/目标 14900 股。
- 约束/重试（10）：涨跌停 9.7% 严格边界（等号不可成交、±1e-6 可）与停牌 helper；T+1 helper/FIFO/同批不可卖 + 卖出日严格晚于买入日 + row60 收盘 clear 只能在 row61 开盘卖；clear 卖单被 `suspended(volume)`/`suspended(tradestatus)`/`limit_down` 拦截→expired→次日重试（3 参数化）；reduce 卖单被 suspended/limit_down 拦截→次日重算目标重试（2 参数化）；重试按新开盘价 4.3 重算；initial_buy 涨停→次日重试（4.4 时 22600 股意图）；恢复买回涨停→次日重试（22400 意图 → 24600 成交）；volume NaN 为停牌非缺失。
- 预热/首日（8）：从 row0 起算的 70 行 → 59 天 insufficient、100% 暴露、首日初始买入、计数；`warmup_days=65` → 64 天 insufficient；59/30/1 行 → `样本长度不足`；恰好 60 行可用；从 row30 起算只计窗口内 29 天 insufficient；start 前一日 reduce → 首日直接建 50% 仓（initial_buy 12500 股，`continuing_from_prior_data=True`，`entry_raw_level=normal`）；start 前已 clear → 空仓起步、无交易、收益 0、MDD 0。
- clear_only / buy_hold / 漏触发 / 误触发（9）：clear_only 不改状态序列、reduce 不降暴露、仅 clear episode、计数（`reduce_days=1` 但 `exposure_reduce_days=0`）；buy_hold 仅初始买入、不随行情调仓、恒价/涨跌股数不变；buy_hold 4 日手算全指标（权益 99603.01→119403.01→89703.01→109503.01、MDD=-24.87%、峰 1/谷 2/未恢复、波动/年化/Calmar/成本）；buy_hold 首日涨停/停牌重试（2 参数化）；1 行 buy_hold（volatility=null、MDD 峰谷同日、compare/format_summary 对 null 容错）；场景 G 两次 ≥15% 回撤（第 1 次缓跌漏触发、第 2 次 reduce 触发；clear_only 两 次都漏；buy_hold 2 个 major 但 missed=0）；`-15%` 边界与 `-14.9%` 不算；场景 H 误触发（fwd20 +22%、无实质压力、恢复买入）；末端 horizon 不足 → null 且不进分母；whipsaw 60/61 边界。
- 分年（2）：2015-2016 跨年 buy_hold（期初参考=上年末 NAV、2016 MDD 从 2015-12-31 起算/峰谷恢复日、年收益链式=全期、成本按成交日归年、天数之和）；2010-2022 月度 156 行（2015-01-01~2022-12-01 96 天、60 预热、`years=[2015..2022]`、`study_years=[2015,2016,2018,2022]`、每年 12 天、全期收益=各年复利、flat 价格下总收益=-成本/本金）。
- JSON/compare/summary（9）：`result_to_dict` 结构/日期串/trigger_reasons list/订单列/独立副本/单测 `json.dumps(allow_nan=False)`；buy_hold payload 与非法输入；compare 默认三模式结构/meta（warmup 取 overlay、config/cost_params）/三模式 daily 同日期/计数/JSON 无 NaN；子集模式、仅 overlay、`initial_capital=200000` 传导；非法 modes（空/未知/重复/字符串/坏 config/负本金）；ETF 多出指数外日期 → compare `交易日历不一致`，单独 run_buy_hold 多 1 天、overlay 忽略；`format_summary` 关键字/模式/年份/成本千分位。
- 输入校验（6 组大测试）：顶层参数/模式/本金/日期（含 int/bool 日期、NaT、start>end）；`YYYYMMDD`/`YYYY-MM-DD`/Timestamp 等价与周末边界归一；缺列/空帧/`tradestatus` 缺省；index 重复/逆序/数值 date/NaN/0、breadth 缺行/坏 total/逆序；长度不足（59 行、warmup=65 的 64 行）；覆盖（起点/终点 +7 可、+8 拒/容差/窗口无交易日）；ETF 缺行、首尾覆盖、open/close/prev_close 0/负/NaN/inf、volume 负/inf、tradestatus 2/-1/0.5/NaN/字符串、价格字符串/布尔 volume、ETF 日期重复/逆序/数值；buy_hold 各类非法输入/裁剪/区间。
- CLI（5）：`--source cache` 端到端（tmp 缓存 2014-2025；写嵌套 `--json-out`；校验 meta warmup/trading_days/study_years/config/cost、三模式 trades/episodes/counts/2015 clear 于 2015-06-19 收盘→2015-06-22 开盘卖、JSON 无 NaN、摘要模式/年份/路径）；`--modes buy_hold clear_only` 子集；`--source auto` monkeypatch `sources.fetch_daily`/`fund_data.fetch_etf_qfq_baostock`（校验参数 code/asset/source/cache_dir/validate/start/end 与配置、四笔交易、whipsaw=1）；错误路径（缺缓存/缺 ETF 缓存/缺 risk config/start>end/warmup>start/本金 0 → 返回 2、stderr 含 `错误：`、无 traceback、stdout 空）；默认预热起点 = 前一年 1 月 1 日。
- **修复轮 1 回归（7 项，新增）**：
  1. `test_whipsaw_does_not_double_count_reduce_to_clear_escalation`：reduce@61 恢复(64) → reduce@67(whipsaw) → clear@68 升级（prev_state=reduce）不计 → `whipsaw_count=1`、ids `[2]`，三 episode 的 `level/prev_state/exit_reason/is_whipsaw` 全部锁定；by_year["2024"] 同步为 1；升级路径 5 笔成交（买60/卖62/买65/卖68/卖69）。
  2. `test_whipsaw_clear_only_allows_clear_entered_from_reduce_after_recovery`：clear@61 恢复(64) → reduce@67 → clear@68；`clear_only` 下 clear@68 是恢复后首个可行动进入 → whipsaw=1、ids `[2]`、gap=4；同一路径 `reduce_clear` 为 clear@61(不计) → reduce@67(whipsaw) → clear@68(升级不计) → 仍 1；两种模式各 1、不重复计数。
  3. `test_continuing_episode_trigger_reasons_bucket_by_entry_raw_level`：row59 clear、row60 raw reduce 的 continuing clear episode → `trigger_reasons` 归 reduce 桶（reduce.ret_1d=1、clear 全 0），未交易、0% 起步。
  4. `test_swing_drawdown_scan_zigzag_and_exact_15pct_boundary`：`[100,99,85,84,90,97,98,83,82]` → 摆动 2 笔（100→84、98→82，含 100→85 恰 -15% 触发与数据末未完成摆动），ATH 周期 1 笔（100→82）。
  5. `test_swing_metric_captures_local_peaks_inside_long_underwater_cycle`：122 行 ±1% 路径（长期水下，无触发）→ ATH `major=1 / missed=1`（100→80.84），摆动 `swing=2 / missed=2`（100→84.29、98.84→80.84），`triggered=[false,false]`、`missed_swing_drawdowns`/`swing_drawdowns` 日期/回撤/恢复日全部锁定；by_year 同步；`buy_hold` 同计数但 missed=0、triggered=[null,null]。
  6. `test_scenario_g_swing_counts_and_triggered_flags`：场景 G 两笔摆动（60→85、125→140）；reduce_clear `triggered=[false,true]`、`missed_swing=1`（首笔缓跌）、恢复日 111/166；clear_only `triggered=[false,false]`、`missed_swing=2`；ATH 计数保持 2/1 与 2/2。
  7. `test_notes_cover_start_state_swing_metrics_and_partial_year_caveats`：`metrics.notes` 含「连续策略/2014-12-31/clear/2015-01-05/swing_drawdown_episodes/局部峰/ZigZag/部分年/57/entry_raw_level」；`meta.notes == metrics.notes`；`format_summary` 含「部分年」「2024（80 个交易日）」「起始：」「漏触发(ATH周期)」「漏触发(局部摆动)」；场景 A 摆动计数 0。

## 7. 真实数据冒烟（2015-01-05~2025-03-31，默认 `config/risk_rules.json`）与给 Task 8 的期望/限制

**以下只是 harness 冒烟，不是验证结论；最终报告/阈值校准归 Task 8。** 运行方式（本次实际执行，output 只写系统临时目录）：
```
python -m bubble.risk_study --start 20150105 --end 20250331 --source cache --json-out <TEMP>/risk_study_cache.json
python -m bubble.risk_study --start 20150105 --end 20250331 --source auto  --json-out <TEMP>/risk_study_auto.json
```
- 数据：index 2733 行（2014-01-02~2025-03-31）、510300 2733 行（无空值、tradestatus 全 1、零成交量 0）、breadth 3700 行（2010-01-04~2025-03-31）；研究 **2488** 个交易日，**预热 245** 行；`study_years=[2015,2016,2018,2022]`；cache/auto 结果逐字段一致；CLI 约 **2.4 s**；JSON ≈ **6.3 MB**；**0 笔 expired**（该段 510300 未出现停牌/涨跌停拦截，与 Task 2 探测一致；相关分支由离线合成单测覆盖）。
- 真实首日起始状态：**2014-12-31 收盘 `clear`**（见 §5-1）→ `reduce_clear` / `clear_only` 首日 `target_exposure=0.0`、`shares=0`，首笔成交是 **2015-01-15 `risk_recover` 买回**（`signal_date=2015-01-14`）；首条 episode `2015-01-05, level=clear, continuing_from_prior_data=true, trigger_reasons=["vol_20d_ann"]`。`buy_hold` 仍为 2015-01-05 开盘买入 33700 股 @2.9478。**Task 8 在报告/解读压力年时必须说明这一点**（2015 年 overlay 前 8 个交易日 2015-01-05~01-14 空仓，1/15 才买回、1/20 又清仓）。
- 冒烟数字（默认候选阈值，`reduce_fraction=0.5`，含成本，现金不计息）：

| 模式 | 全期收益 | 年化 | 全期 MDD | 波动 | 成本 | filled 买/卖 | 过期 | episodes (r/c) | whipsaw（去重后） | 漏触发 ATH missed/总 | 漏触发 摆动 missed/总 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| buy_hold | +28.24% | +2.55% | -45.37% | 23.11% | 398.36 | 1/0 | 0 | 0 | 0 | 0/2（不适用） | 0/8（不适用；triggered=null） |
| reduce_clear | -17.12% | -1.88% | -50.83% | 15.53% | 20,459.71 | 32/40 | 0 | 41 (23/18) | **22** | 0/2 | 0/8 |
| clear_only | -20.37% | -2.28% | -51.00% | 16.75% | 14,623.51 | 18/17 | 0 | 18 (0/18) | 10 | 0/2 | **2/8** |

  分年（收益 / MDD）：buy_hold 2015 +5.52% / -43.70%、2016 -9.68% / -23.33%、2018 -24.10% / -30.43%、2022 -20.10% / -27.66%；reduce_clear 2015 +0.01% / -20.00%、2016 -8.16% / -15.56%、2018 -19.93% / -26.53%、2022 -20.58% / -25.12%；clear_only 2015 -1.09% / -20.88%、2016 -4.89% / -13.49%、2018 -22.68% / -29.13%、2022 -23.15% / -30.40%。
- 观察（供 Task 8 判断，不是最终结论）：默认候选阈值在 510300 上 **41 次进入（23 reduce / 18 clear）、whipsaw 22 次（去重后；旧口径误计 28）、72 笔成交、成本约 2.05 万（≈本金 20%）**；四个压力年 MDD 均小于 buy_hold，但 2015/2022 收益更差、全期收益由 +28% 变 -17%、全期 MDD（-50.8%）反而比 buy_hold（-45.4%）更深（原因：频繁减/清/追回导致权益在 2015 高点后长期受损，后续下跌从更低权益起算仍出现更深峰谷回撤）。**“阈值已验证有效”不成立；默认候选不应直接宣称通过验证**，Task 8 需如实报告，并决定是否做网格/校准（本 harness 不需要改代码，阈值走 `--risk-config` JSON 或 `RiskConfig`）。
- whipsaw（去重后）分年：reduce_clear `{2015:4, 2016:3, 2017:0, 2018:4, 2019:3, 2020:3, 2021:0, 2022:0, 2023:0, 2024:4, 2025:1}`（ids `[2,3,5,6,7,8,9,13,14,15,17,18,19,21,23,24,26,33,35,36,40,41]`）；clear_only `{2015:4, 2016:1, 2017:0, 2018:3, 2019:0, 2020:1, 2021:0, 2022:0, 2023:0, 2024:1, 2025:0}`（ids 不变 `[2,3,4,5,6,9,10,11,14,17]`）。被去重的 reduce→clear 升级 clear episode 为 **4、16、20、25、34、37**（这 6 个此前被误计）；另有 12、30、39 等升级本就不在 60 日窗口内。
- **漏触发（必须两种口径都报告）**：
  - **ATH 周期口径** `major_drawdown_episodes=2`：`2015-06-08→2016-01-28`（-45.45%，恢复 2020-08-28）与 `2021-02-10→2024-02-02`（-42.16%，未恢复）；谷值分别在 2016、2024；两种 overlay 的区间内均出现过可行动状态 → `missed=0/2`。**该口径不覆盖水下周期内的次级下跌，不能据此说“无 ≥15% 回撤漏触发”。**
  - **局部摆动口径（15% 反转 ZigZag）** `swing_drawdown_episodes=8`：`2015-06-08→2015-07-08`（-34.73%）、`2015-07-23→2015-08-25`（-30.76%）、`2015-12-22→2016-01-28`（-26.30%）、`2018-01-24→2019-01-02`（-31.29%）、`2020-01-13→2020-03-23`（-16.09%）、`2021-02-10→2022-04-26`（-33.84%）、`2022-07-04→2022-10-31`（-21.15%）、`2023-01-30→2024-02-02`（-22.56%）。`reduce_clear` 全部 8 笔区间内均有 reduce/clear → `missed_swing=0/8`；**`clear_only` 漏 2/8**：`2022-07-04→2022-10-31`（-21.15%）与 `2023-01-30→2024-02-02`（-22.56%）（期间只有 reduce 状态、没有 clear → clear_only 不行动）。ATH 与摆动按谷值归年：ATH 2016 (0,1)、2024 (0,1)；摆动 2015 (0,2)、2016 (0,1)、2019 (0,1)、2020 (0,1)、2022 (0,2；clear_only (1,2))、2024 (0,1；clear_only (1,1))。
  - 结论供 Task 8：**clear_only 在 2022 与 2023-24 两段 ≥15% 局部下跌中没有触发（摆动口径漏 2/8）**；reduce_clear 摆动口径 0/8，但仍不能据此推断“未来/所有回撤都不会漏”。
- `trigger_reasons` 归桶变化（continuing 修复后真实值）：reduce `{ret_1d:8, ret_5d:8, drawdown_60d:6, limit_down_count:4, limit_down_ratio:7, vol_20d_ann:2}`；clear `{ret_1d:8, ret_5d:5, drawdown_60d:1, limit_down_count:9, limit_down_ratio:13, vol_20d_ann:0}`（首条 continuing clear/raw reduce 的 `vol_20d_ann` 从 clear 桶移到 reduce 桶：旧 reduce.vol=1/clear.vol=1 → 新 reduce.vol=2/clear.vol=0；其余不变）。
- 限制/注意：
  1. 样本内、510300 代理、无个股流动性/跌停排队/冲击成本、ETF 实际免印花税而默认成本含印花税（保守）；不代表未来。
  2. 510300 是交易标的、sh000001 是信号源；两者不完全相同（2024-10 等时段差异）；漏触发用 510300 收盘，触发指标用 sh000001。
  3. 2015 起始状态来自 2014 预热（clear）→ 2015 不是“从满仓开始”；**Lead 修复轮 1 已裁定保留连续策略口径**（见 §5-1），Task 8 必须披露（2015 首日 0%、2015-01-15 才买回）。
  4. `annualized_return` 对 2025 部分年（**57 个交易日**）会放大；报告不要把它当完整年度收益；`by_year` 中 2025 的 `start_nav` 为 2024 年末 NAV；`metrics.notes` 与 `format_summary` 已带部分年注记。
  5. fwd60 对 2024-10 之后 / 2025 的 episode 可能为 null；`no_stress_20d` 基于 ETF 前向回撤（可能因恒价/低波与指数不一致）；`whipsaw` 是广义“恢复后 60 日内再进入”，已按“prev_state 已是可行动态不重复计”去重，但不等于只 reduce→normal→reduce；`episodes` 41 个不算极少，但仍是单一路径、不能做统计显著性包装。
  6. 数据末端/边界：`--end` 可晚于最后交易日 ≤7 天并归一；若缓存缺 2014 预热（`--warmup-start` 之前）→ `样本长度不足` 或 `未覆盖请求区间`；若 Task 8 重新抓数发现 510300 与指数日历不一致（缺/多交易日）→ overlay 缺行报错 / compare 日历不一致；`--source cache` 的 ETF 缓存必须覆盖 `warmup_start..end`（与 auto 同区间，避免 fund_data 缓存被短区间覆盖写）。
  7. ep 指标/统计均确定性纯函数；同一输入两次运行结果一致（未使用随机/当前时间，`snapshot_date` 仅缓存元数据不参与计算）。
  8. Task 8 若想换阈值/做网格：直接传 `--risk-config <json>`（会被 `load_risk_config` 严格校验；也可写外部脚本用 `risk_config_to_dict` 生成 JSON 再循环调用 CLI 或 `compare_risk_study`）；本任务未写网格脚本、未改 `config/risk_rules.json`。
  9. **漏触发报告口径**：ATH 周期口径（`missed_drawdown*`）与局部摆动口径（`missed_swing_drawdown*`）都要写；不要把 ATH 的 0/2 写成“无漏触发”；clear_only 摆动口径 2/8 漏（2022、2023-24）是真实发现，应如实披露。摆动算法为 15% 反转确认 ZigZag，参数/定义写入 `metrics.notes`；Task 8 若想改反转阈值需另跑脚本/说明，不在本 harness CLI 暴露。

## 8. 遗留 / Concerns / Review 建议

1. **起始状态口径（已裁定，无需再确认）**（§5-1 / §7）：Lead 修复轮 1 裁定**保持连续策略口径**——沿用 2014 预热产生的 `clear` 状态，真实 2015 首日空仓、2015-01-15 才买回；`metrics.notes`/`meta.notes`/摘要「起始」行已写明。Task 8 必须披露，勿把 2015 首日 `shares=0` 当成 bug，也不得描述成“2015-01-05 满仓起步”。
2. **默认阈值表现差**（§7 数字）：这是规则本身在 510300 上的验证结果，不是 harness 缺陷；请 Task 8 如实报告，不要用“MDD 在四年均改善”单独包装（收益/全期 MDD/成本/换手明显恶化；需要 pre-registered 网格+未参与年份旁证后再谈是否启用）。
3. **漏触发 0/2 仅限 ATH 口径；真实 0 笔 expired**：摆动口径 clear_only 漏 2/8（2022-07-04→2022-10-31、2023-01-30→2024-02-02）；Task 8 必须写两种口径、不得宣称“无 ≥15% 回撤漏触发”。真实数据 0 笔 expired，失败重试仅离线单测覆盖，Task 8 不应声称真实数据验证过失败重试。
4. **`whipsaw` 口径（修复轮 1）**：60 日窗口 + prev_state 已是可行动风险态不重复计；真实 reduce_clear 22（旧 28）、clear_only 10。若报告要更严格的 reduce→normal→reduce，可用 episodes 的 `level`/`prev_state`/`is_whipsaw` 字段自行筛选（原始字段齐全），无需改代码。`no_stress_20d` 用 ETF 前向回撤仍是默认裁定。
5. **`compare` 包含 daily（JSON ≈6.3 MB）**：Task 8 若只需要摘要，可按需从 `results[mode]["metrics"]` 读；`--json-out` 写完整文件。需要逐日 CSV 可自行从 JSON 的 `daily` 记录转换（本任务未加 CSV 选项）。
6. **独立评审已进行一轮（修复轮 1）**：2 Important 已修（whipsaw 去重；漏触发新增摆动口径 + notes 披露），另按裁定补充起始状态 notes、部分年（57 天）注记、trigger_reasons 按 entry_raw_level 归桶。修复后请 Reviewer 重点复核：`_build_episodes` 的 whipsaw 跳过条件、`_find_swing_drawdowns` 的 ZigZag 摆动切分/边界、`_period_metrics` 中两口径 missed 的归期、notes/摘要文案与真实计数；并确认 `clear_only` 下 reduce→clear 可计 whipsaw 的口径。本次未复制任何 GPL/受限代码；借鉴点仅命名/思想（quantstats 指标、pysystemtrade overlay、freqtrade 保护语义），见模块 docstring。
7. **全量测试已全绿（修复轮 1 最终）**：`python -m pytest -q -W error tests` → **1743 passed in 33.79s**（含本任务 80 项；之前 `test_permanent_backtest.py`/`test_permanent_cli.py` 的在途失败已随队友落盘消失）。若 Lead 收尾时又有新改动，以 Lead 的联合全量为准。

## 9. 修复轮 1 记录（独立评审：Needs fixes；2 Important，无 Critical）

| # | 评审问题 | 处理 | 证据/影响 |
|---|---|---|---|
| 1 | **whipsaw 重复计 reduce→clear 升级**（同一风险段内 reduce episode 已计，升级 clear 又计一次） | `_build_episodes` 标记 whipsaw 时：`prev_state` 已是本模式可行动风险态则跳过——`reduce_clear` 跳过 `{reduce, clear}`，`clear_only` 跳过 `clear`（reduce 非可行动 → reduce→clear 的 clear 仍可计一次，已在 notes/报告写明）。新增回归测试 2 项（见 §6.4）。 | 真实 reduce_clear `whipsaw_count` **28 → 22**；被去重升级 clear episode：4、16、20、25、34、37；whipsaw ids `[2,3,5,6,7,8,9,13,14,15,17,18,19,21,23,24,26,33,35,36,40,41]`；clear_only 仍 10；by-year 同步（RC 2015:4/2016:3/2018:4/2019:3/2020:3/2024:4/2025:1 等）。 |
| 2 | **漏触发只覆盖 ATH 周期，`missed=0/2` 低估** | 新增 `_find_swing_drawdowns`（15% 反转确认 ZigZag，局部峰→谷）与 `swing_drawdown_episodes` / `swing_drawdowns`（含 triggered）/ `missed_swing_drawdown_count` / `missed_swing_drawdowns`；保留 ATH 原键；`metrics.notes`/摘要均写两口径与算法/局限；新增回归测试 3 项（边界、长期水下周期、场景 G）。 | 真实：ATH 2 笔（2015-06-08→2016-01-28、2021-02-10→2024-02-02），两 overlay `missed=0/2`；摆动 8 笔，reduce_clear `missed=0/8`，**clear_only `missed=2/8`**（2022-07-04→2022-10-31 -21.15%；2023-01-30→2024-02-02 -22.56%）。报告与 notes 明确不得据 ATH 0/2 宣称无漏触发。 |
| 3 | **起始状态裁定**：保持沿用 2014 预热状态；补 notes；修 2025=57 天与部分年注记；trigger_reasons continuing 归桶（minor） | 行为不变；`metrics.notes`/`meta.notes` 新增起始状态、whipsaw 去重、两种漏触发、部分年、归桶说明；`format_summary` 增「起始」行、两种漏触发、部分年注记；`trigger_reasons` 按 `entry_raw_level` 归桶。 | 真实 2025 为 **57** 个交易日（原报告误写 58，已改）；首条 continuing clear/raw reduce 的 `vol_20d_ann` 移入 reduce 桶（reduce.vol 2 / clear.vol 0）。新增回归测试 2 项（continuing 归桶、notes/摘要）。 |

修复后验证（最终代码）：定向 `tests/test_risk_study.py` → **80 passed in 7.00s**；全量 `tests` → **1743 passed in 33.79s**；真实缓存 `--source cache` CLI exit 0 并重出 §7 的更新后数字（真实输出 JSON 只写系统临时目录，未写入工作区 `output/` 或 `data/`）。修复仅涉及本任务三个文件；未改其他产品/测试/配置/缓存。
