# Task 5 brief — Bubble 阶段 2

（摘自 docs/superpowers/plans/2026-12-21-bubble-阶段2-模拟盘与双层状态机.md）

### Task 5: 晋级评估 `bubble/promotion.py` + `config/promotion.json`

**Files:**
- Create: `bubble/promotion.py`, `config/promotion.json`, `tests/test_promotion.py`

**Interfaces:**
- Produces（`PromotionConfig` 统一定义在 `bubble/promotion.py`，`bubble/paper.py` 从此处导入）：
```python
DEFAULT_PROMOTION_CONFIG_PATH = PROJECT_ROOT / "config" / "promotion.json"
@dataclass(frozen=True)
class PromotionConfig:
    min_trading_days: int = 60
    min_closed_trades: int = 5
    max_drawdown: float = 0.15
    min_annual_over_drawdown: float = 1.0
    min_total_return: float = 0.0

def load_promotion_config(path: str | Path | None = None) -> PromotionConfig
def summarize_performance(equity: pd.DataFrame, trades: pd.DataFrame, initial_capital: float) -> dict
def evaluate_promotion(equity: pd.DataFrame, trades: pd.DataFrame, initial_capital: float, config: PromotionConfig | None = None) -> dict
```
- `equity` 列：`date, equity, index_close`（至少 1 行）；`trades` 列：`date, side, price, shares, cost`（可空 DataFrame）。`summarize_performance` 返回 `trading_days, total_return, annual_return, benchmark_return, benchmark_annual, excess_annual, max_drawdown, max_drawdown_start, max_drawdown_end, annual_over_drawdown, closed_trades, win_rate, profit_loss_ratio, avg_trade_pnl, max_single_loss, daily_std`；`evaluate_promotion` 返回 `{"passed": bool, "checks": [{"key","label","passed","actual","threshold"}...], "metrics": {...}, "failures": [str]}`。
- 口径（邢不行 class7）：`calendar_days=(last-first).days+1`；`annual=(1+total)**(365/calendar_days)-1`（`1+total<=0` → -1.0）；基准同上用 `index_close` 首末；`max_drawdown=abs(min(equity/expanding_max-1))`（起止日按 expand max 法）；`annual_over_drawdown = annual/max_dd if max_dd>0 else (inf if total>0 else 0.0)`；完整平仓按 FIFO 配对（一买一卖算 1 笔；成本按股数比例分摊）；`win_rate=盈利笔数/总笔数`（0 笔为 None）；`profit_loss_ratio=avg_win/abs(avg_loss)`（无亏损为 None）。
- 6 项 checks：`trading_days>=60`、`closed_trades>=5`、`total_return>0`、`excess_annual>0`、`max_drawdown<=0.15`、`annual_over_drawdown>=1.0`。

- [ ] **Step 1: 失败测试** `tests/test_promotion.py`：手算 equity 序列验证回撤（峰谷值）、年化、基准超额、calmar；FIFO 平仓胜率/盈亏比；达标全过、每项不达标单独置 False、空 trades 失败、零回撤特判、`1+total<=0`；`load_promotion_config` 默认值与非法值报错。
- [ ] **Step 2: 运行确认失败**；**Step 3: 实现**；**Step 4: 运行确认通过**：`python -m pytest -q -W error tests/test_promotion.py` → PASS。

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

