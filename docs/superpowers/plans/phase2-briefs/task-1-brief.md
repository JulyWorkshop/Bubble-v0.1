# Task 1 brief — Bubble 阶段 2

（摘自 docs/superpowers/plans/2026-12-21-bubble-阶段2-模拟盘与双层状态机.md）

### Task 1: 场景状态机 `bubble/scenario.py` + `config/scenario_rules.json`

**Files:**
- Create: `bubble/scenario.py`, `config/scenario_rules.json`, `tests/test_scenario.py`

**Interfaces:**
- Produces:
```python
SCENARIOS = ("bull", "oscillation", "bear", "insufficient")
DEFAULT_SCENARIO_CONFIG_PATH = PROJECT_ROOT / "config" / "scenario_rules.json"

@dataclass(frozen=True)
class ScenarioConfig:
    index_ma_window: int = 5
    breadth_up_threshold: int = 1800
    limit_down_threshold: int = 15
    false_reversal_lookback_days: int = 5

def load_scenario_config(path: str | Path | None = None) -> ScenarioConfig
def evaluate_scenario_frame(index: pd.DataFrame, breadth: pd.DataFrame, config: ScenarioConfig | None = None) -> pd.DataFrame
```
- `index` 需 `date, market_close`；`breadth` 需 `date, up_count, limit_down_count`（`total` 可多出）；空/缺列/date 重复/非单调 → `ValueError`；index 每个交易日必须在 breadth 有行，否则 `ValueError` 点名日期。
- 返回列 `date, A, B, C, D, state`（A/B/C/D 为 `boolean` 可空 dtype；state 为 `str`）；与 index 同序。

- [ ] **Step 1: 写失败测试** `tests/test_scenario.py`

```python
def _idx(closes):  # 构造连续日期指数帧
    dates = pd.bdate_range("2024-01-02", periods=len(closes))
    return pd.DataFrame({"date": dates, "market_close": closes})
def _br(n, up=2000, down=5):
    dates = pd.bdate_range("2024-01-02", periods=n)
    return pd.DataFrame({"date": dates, "up_count": [up]*n, "limit_down_count": [down]*n, "total": [5000]*n})

def test_bull_oscillation_bear_by_ABC():
    # 10 天指数 10,10,10,10,10, 10.5,10.7,10.9,11.1,11.3 → MA5 之后 A 成立；用 K=1 配置避免 D 干扰
    cfg = ScenarioConfig(index_ma_window=5, false_reversal_lookback_days=1)
    closes = [10.0]*5 + [10.5, 10.7, 10.9, 11.1, 11.3]
    br = _br(10, up=2000, down=5)
    out = evaluate_scenario_frame(_idx(closes), br, cfg)
    # A 成立且非首次站上 → bull
    assert out["state"].iloc[-1] == "bull"
    br2 = _br(10, up=2000, down=20)          # A&B&~C → oscillation
    assert evaluate_scenario_frame(_idx(closes), br2, cfg)["state"].iloc[-1] == "oscillation"
    br3 = _br(10, up=1000, down=20)          # 不满足 A&B → bear
    assert evaluate_scenario_frame(_idx(closes), br3, cfg)["state"].iloc[-1] == "bear"

def test_D_first_reclaim_after_decline_is_not_bull():
    cfg = ScenarioConfig(index_ma_window=5, false_reversal_lookback_days=5)
    # 前 5 天横盘 → 连续 6 天收盘都在 MA5 下方 → 次日(索引 11)第一次收盘站上 MA5 → D=False；再下一天仍站上 → D=True
    closes = [10.0]*5 + [9.5, 9.0, 8.5, 8.0, 7.5, 7.0, 8.6, 8.8]
    br = _br(len(closes), up=2000, down=5)
    out = evaluate_scenario_frame(_idx(closes), br, cfg)
    first_reclaim = out.iloc[-2]
    assert bool(first_reclaim["A"]) and not bool(first_reclaim["D"])
    assert first_reclaim["state"] == "bear"        # A∧B∧C 但 D 不成立 → 熊市
    assert bool(out.iloc[-1]["A"]) and bool(out.iloc[-1]["D"])
    assert out.iloc[-1]["state"] == "bull"         # 次日继续站上 MA5 → 牛市
```
 另加测试：`test_D_resets_after_fall_back_below_ma5`（站上→站上 D=True；再跌破→再站上 D=False）、`test_insufficient_warmup`（前 `ma_window-1` 行与 D 回看不足行 state=="insufficient"）、`test_missing_breadth_date_raises`、`test_config_validation`（`K<=0` / 未知键 / 非 JSON 报错）、`test_no_lookahead`（改动未来行不改前面 state）。

- [ ] **Step 2: 运行确认失败**：`python -m pytest -q tests/test_scenario.py` → `ModuleNotFoundError: bubble.scenario`。
- [ ] **Step 3: 实现** `config/scenario_rules.json`（4 个键如上）与 `bubble/scenario.py`：
  - `A = close > ma`；`B = up_count >= breadth_up_threshold`；`C = limit_down_count < limit_down_threshold`；`ma = close.rolling(ma_window, min_periods=ma_window).mean()`。
  - `first_reclaim[i] = A[i] and all(close[i-j] < ma[i-j] for j in 1..K)`，若 `i < K + ma_window - 1`（任一回看日 ma 为 NaN）→ `D[i] = pd.NA`，否则 `D = ~first_reclaim`。
  - `state`：任一 `A/B/C/D` 为 NA → `"insufficient"`；`A&B&C&D` → `"bull"`；`A&B&~C` → `"oscillation"`；否则 `"bear"`。
- [ ] **Step 4: 运行确认通过**：`python -m pytest -q -W error tests/test_scenario.py` → 全 PASS。
- [ ] **Step 5: 全量回归**：`python -m pytest -q -W error tests` → 556 + 新增 passed。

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

