# Task 1 报告：风控内核 `bubble/risk.py` + `config/risk_rules.json`

- 任务：阶段 3 Wave-1 / Task 1（共享任务 `task-4`）
- 实现者：`impl-risk`
- 日期：2026-12-21
- 状态：实现完成，定向测试 303 全绿；全量 **1530 passed**（既有 902 + Task 1 303 + Task 2 130 + Task 3 195；无失败）
- 依据：`task-1-brief.md`；设计 §9.2–§9.4、§14.12；`github-research-risk.md` §3–§4

## 1. 交付文件（仅这些；未改任何既有/其他任务文件）

| 文件 | 内容 |
|---|---|
| `bubble/risk.py`（新建，约 37 KB） | 配置 dataclass + 严格校验、指标/原始触发/恢复条件、四态滞回状态机、reduce 目标；仅 `load_risk_config` 有文件 IO |
| `config/risk_rules.json`（新建） | 设计 §9.3 候选默认阈值与全部可调参数 |
| `tests/test_risk.py`（新建，303 项测试） | 配置、指标定义、阈值闭区间边界、优先级、预热、NaN/缺失/非法数据、未来行不变性、状态机全迁移、reduce 目标 |
| `docs/superpowers/plans/phase3-briefs/task-1-report.md`（本文件） | 报告 |

未安装任何依赖、未联网、未 `git init/commit`、未触碰 `.workbuddy`/`stock data/`/其他任务文件；未派发子代理。

## 2. 公共 API / 导出（`bubble.risk.__all__`）

```python
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RISK_CONFIG_PATH = PROJECT_ROOT / "config" / "risk_rules.json"
RISK_LEVELS = ("normal", "insufficient", "reduce", "clear")
RISK_THRESHOLD_KEYS = ("ret_1d_max", "ret_5d_max", "drawdown_60d_max",
                       "limit_down_count_min", "limit_down_ratio_min", "vol_20d_ann_min")
RISK_CONFIG_KEYS = ("reduce", "clear", "ma_window", "warmup_days",
                    "recovery_days", "reduce_fraction", "index_code")
RISK_FRAME_COLUMNS = ("date", "market_close", "ret_1d", "ret_5d", "drawdown_60d", "ma",
                      "vol_20d_ann", "up_ratio", "limit_down_ratio", "raw_level",
                      "recovery_ok", "trigger_reasons")

@dataclass(frozen=True)
class RiskThresholds:
    ret_1d_max: float
    ret_5d_max: float
    drawdown_60d_max: float
    limit_down_count_min: int
    limit_down_ratio_min: float
    vol_20d_ann_min: float
    # __post_init__：逐字段校验/规范化（float 字段接受 int 并转 float；bool 一律拒绝）

@dataclass(frozen=True)
class RiskConfig:
    reduce: RiskThresholds
    clear: RiskThresholds
    ma_window: int = 20
    warmup_days: int = 60
    recovery_days: int = 5
    reduce_fraction: float = 0.5
    index_code: str = "sh000001"
    # __post_init__：嵌套必须是 RiskThresholds；标量逐字段校验

def risk_config_from_dict(data: Mapping[str, Any]) -> RiskConfig
def risk_config_to_dict(config: RiskConfig) -> dict[str, Any]   # 新 dict，JSON 可序列化、可无损往返
def load_risk_config(path: str | Path | None = None) -> RiskConfig
def compute_risk_frame(index: pd.DataFrame, breadth: pd.DataFrame,
                       config: RiskConfig) -> pd.DataFrame
def advance_risk_state(prev_level: str | None, prev_calm_days: int,
                       raw_level: str, recovery_ok: bool,
                       recovery_days: int) -> tuple[str, int]
def risk_reduce_target(shares: int, reduce_fraction: float) -> int
```

`RISK_THRESHOLD_KEYS` / `RISK_CONFIG_KEYS` / `RISK_FRAME_COLUMNS` 是额外导出的常量（便于 Task 6/7 与校验复用），不改变 brief 要求的签名。

## 3. 配置默认值与校验

`config/risk_rules.json` 精确等于设计 §9.3 候选默认值：

| 字段 | reduce | clear |
|---|---|---|
| `ret_1d_max` | `-0.03` | `-0.05` |
| `ret_5d_max` | `-0.05` | `-0.08` |
| `drawdown_60d_max` | `-0.10` | `-0.15` |
| `limit_down_count_min` | `200` | `500` |
| `limit_down_ratio_min` | `0.05` | `0.10` |
| `vol_20d_ann_min` | `0.35` | `0.50` |

其余：`ma_window=20, warmup_days=60, recovery_days=5, reduce_fraction=0.5, index_code="sh000001"`。

严格校验（`risk_config_from_dict` / `load_risk_config` / dataclass 构造都会做）：

- 顶层**必须恰含** 7 个键；`reduce`/`clear` **必须恰含** 6 个阈值键；未知键、缺键 → `ValueError`。
- 数值/类型：
  - `ret_1d_max`、`ret_5d_max`、`drawdown_60d_max`：有限数值，范围 `[-1, 0]`（闭区间；bool/str/NaN/inf 拒绝）。
  - `limit_down_count_min`：`int`（拒绝 bool/浮点/字符串），`>= 0`。
  - `limit_down_ratio_min`：有限数值，范围 `[0, 1]`。
  - `vol_20d_ann_min`：有限数值，`>= 0`（允许 >1，便于“关闭该条件”的极端阈值）。
  - `ma_window`、`warmup_days`、`recovery_days`：`int`，`>= 1`。
  - `reduce_fraction`：有限数值，`0 < f < 1`。
  - `index_code`：非空字符串（首尾空白拒绝；存储时 `.strip()`）。
- 嵌套阈值错误从 `risk_config_from_dict` 抛出时点名为 `reduce.ret_1d_max` / `clear.vol_20d_ann_min` 这类完整路径；`load_risk_config` 再把 `（文件：<path>）` 附在错误后。文件不存在、目录、坏 JSON、非 UTF-8、非对象、缺键/未知键、非法值全部为 `ValueError` 且包含路径。
- **不校验** reduce 与 clear 之间的“松紧单调性”（如 clear 是否必然比 reduce 更严）：clear 优先规则使任意组合都有定义，保留校准网格的自由；测试也用它构造“只让某档触发”的配置。
- `warmup_days` 可配置为 < 60，但计算时有效预热 = `max(warmup_days, 60, 21, 6, ma_window)`，不会早于指标窗口（见 §4.2）。
- 额外导出：`RiskConfig` 可冻结、可哈希（由 frozen dataclass 保证）；`risk_config_to_dict` 返回深拷贝结构（改返回值不影响配置）。

## 4. 行为口径与关键裁定（歧义处均已实现并记录）

### 4.1 指标（全部只用 ≤t 的行；输出列顺序严格按 `RISK_FRAME_COLUMNS`）

- `ret_1d`：`(close[t] - close[t-1]) / close[t-1]`；`ret_5d`：`(close[t] - close[t-5]) / close[t-5]`；`drawdown_60d`：`(close[t] - rolling_max_60[t]) / rolling_max_60[t]`。
  - **裁定**：用数学等价的差值形式而非 `x_t/x_base - 1`。这样 100→90 的 60 日回撤恰为 `-0.10`、100→95 的 1 日收益恰为 `-0.05`，闭区间 `<= -0.10` / `<= -0.05` 不会被 `90/100-1 = -0.09999999999999998` 这类浮点误差漏触发。数值与设计公式相差 ≤ 1 ulp 级别，`pytest.approx` 下等价。
- `ma`：`close` 的 `ma_window` 日均线（`min_periods=ma_window`；默认 20 即 MA20）；只用于恢复条件与报告。
- `vol_20d_ann`：**20 个** `ret_1d` 观测的**样本标准差（`ddof=1`）** × `sqrt(252)`；需要 21 个收盘（t-20..t）才成形。
- `drawdown_60d`：60 行滚动最大值（含当日、`min_periods=60`）→ 60 行窗口满前为 NaN。
- `up_ratio = up_count / total`、`limit_down_ratio = limit_down_count / total`（当日值，不需历史窗口）。
- 窗口未满时对应指标为 NaN（例如第 1 行只有比率；第 20 行 vol 才成形；第 60 行 drawdown 才成形），即使 `raw_level` 仍是 `insufficient` 也照常输出已能计算的指标。
- `date`：统一为无时区 `datetime64[ns]`；输出 RangeIndex 0..n-1（与 `scenario.evaluate_scenario_frame` 的默认索引风格一致）；`market_close` 等为 `float64`；`raw_level` 为 pandas `str` dtype；`recovery_ok` 为 `bool` dtype；`trigger_reasons` 为 object 列的 Python `tuple[str, ...]`。输入额外列忽略；输出无额外列。

### 4.2 预热 / insufficient / NaN 边界（重要裁定）

- 有效预热行数 `min_rows = max(warmup_days, 60, 21, 6, ma_window)`（固定常量：60 日回撤、20 收益+1、5 日收益+1、可调均线窗口）。
- 默认配置下：第 1–59 行（index 0..58）`raw_level="insufficient"`；**第 60 行（index 59）是首个可评级行**（此时 60 行回撤窗口、20 个收益观测、5 日收益、MA20 都已成形）。首行即可为 normal / reduce / clear（例如第 60 行恰遇 -10% 会直接 `clear`）。
- 预热行：`recovery_ok=False`、`trigger_reasons=()`；即使某些指标已可算出触发值（如第 10 行收益 -10%），`raw_level` 仍为 `insufficient`，不触发。
- **NaN 策略**（按 design §9.2“遇到 NaN 且已过预热 → ValueError”与 brief“invalid/NaN after warmup → ValueError”）：
  - `market_close` 为 NaN：在尚未达到 `min_rows` 时容忍 → 该行及指标依赖它的行显示 NaN、`raw_level="insufficient"`；**一旦行数达到 `min_rows`，若任一所需指标仍为 NaN/非有限（包括预热期 NaN 落进 60 日窗口）→ `ValueError`**，错误点名首个坏日期、坏指标、`market_close`/`up_count`/`limit_down_count`/`total`。因此预热期 NaN 只有在其滚出所有窗口前不拖到“已过预热”时才不报错（例如 30 行短帧里的 NaN 只导致 insufficient）。
  - `up_count` / `limit_down_count` 为 NaN：同上——`min_rows` 前容忍（预热行 insufficient、比率 NaN）；达到 `min_rows` 后若当日比率为 NaN → `ValueError`。它们只影响当日比率，不污染后续窗口。
  - **`total` 的 NaN 永远硬失败（即使在预热期/短帧）**：设计 §9.2 明确“必须提供 total；缺失/非正/NaN → ValueError 硬失败”。`total<=0`、inf、非整数（如 100.5）、bool、字符串列一律 `ValueError`。
  - `market_close`：非正（`<=0`）、inf、bool 列、字符串/非数值列一律 `ValueError`（任意行，含预热期）。负数/非整数/非数值的广度计数、inf 也一律 `ValueError`。
  - 缺失 breadth 行：**始终硬失败**（含预热期），点名首个缺失日期；不静默当 insufficient。breadth 允许有 index 之外的额外日期（忽略），但会校验 breadth 所用列的整列数值（额外行非法也会失败），并要求 breadth 日期唯一升序。
  - index/breadth 的 `date` 必须可解析、无时区、无 NaT、无重复、严格升序；数值/布尔 dtype 的 date 列直接拒绝（避免 20240102 被当纳秒时间戳）。不要求连续工作日（按行序/交易日计数，日历缺口不影响窗口）。
  - `config` 必须为 `RiskConfig`（传 None/dict 会 ValueError 并提示）；index/breadth 必须为非空 DataFrame；缺必需列（index: `date, market_close`；breadth: `date, up_count, limit_down_count, total`）→ ValueError 点名缺失列。

### 4.3 原始触发、优先级、`trigger_reasons`

- 比较方向严格按设计：`ret_1d <= ret_1d_max`、`ret_5d <= ret_5d_max`、`drawdown_60d <= drawdown_60d_max`、`limit_down_count >= limit_down_count_min`、`limit_down_ratio >= limit_down_ratio_min`、`vol_20d_ann >= vol_20d_ann_min`，全部**闭区间**（`<=` / `>=`）。
- `clear` 优先于 `reduce`；都不命中 → `normal`；未过预热 → `insufficient`。
- `trigger_reasons`：**只列决定该行 `raw_level` 那一档命中的指标名**（列名，不是阈值字段名），固定顺序 `ret_1d, ret_5d, drawdown_60d, limit_down_count, limit_down_ratio, vol_20d_ann`。
  - `normal` / `insufficient`：`()`。
  - `clear`：只列 clear 阈值命中的指标；即使同时有 reduce 阈值命中其他指标，也不混入（原因的语义是“为什么是 clear”）。
  - `reduce`：只列 reduce 阈值命中的指标。
  - **Task 6/7 注意**：若需要“所有命中的 reduce 条件”做归因，需自行用指标+阈值另算；本列按选定档位给原因。例：default 配置 100→90 时 `ret_1d/ret_5d` 命中 clear，`drawdown_60d/vol` 命中 reduce，但 `trigger_reasons == ("ret_1d", "ret_5d")`。
- `recovery_ok = (raw_level == "normal") and (market_close > ma)`，严格 `>`（`close == ma` 不算站上）；`reduce/clear/insufficient` 行恒为 `False`。
- `up_ratio` 仅报告/辅助，不参与触发。

### 4.4 `advance_risk_state` 状态机（纯函数，全量迁移）

返回 `(level, calm_days)`；calm 是“连续满足恢复条件的天数”计数（只在 reduce/clear 中有意义，其它态恒 0）。

- 前态 `None` / `normal` / `insufficient`：直接采用 `raw_level`，calm=0（所以 `(None,0)+normal → normal`；`insufficient` 预热结束后按 raw 进 normal/reduce/clear）。
- 前态 `reduce`：
  - `raw=="clear"` → `("clear", 0)`（升级，calm 清 0）；
  - 仅当 `raw=="normal" and recovery_ok` 时 `calm = prev_calm+1`；若 `calm >= recovery_days` → `("normal", 0)`，否则 `("reduce", calm)`；
  - 其余（raw 仍 reduce、raw 非 normal、`recovery_ok=False`）→ `("reduce", 0)`（calm 清零）。
- 前态 `clear`：
  - 仅当 `raw=="normal" and recovery_ok` 时累计 calm，满 `recovery_days` → `("normal", 0)`；
  - raw `reduce`/`clear` 都不降级（即使 `recovery_ok` 传入 True 也不累计），保持 `("clear", 0)`；`recovery_ok=False` 同样 `("clear", 0)`。
- 防御性规则：恢复必须同时满足 `raw=="normal"` 与 `recovery_ok is True`；调用方传“raw=reduce/clear 但 recovery_ok=True”的矛盾入参不会恢复。
- **裁定（brief 未明确处）**：前态已是 `reduce`/`clear` 时若收到 `raw=="insufficient"`，**保持原风险态、calm 清零**（`clear` 不因数据缺口回 normal；符合“clear stays clear unless recovery”）。正常流程中 `compute_risk_frame` 只在 `min_rows` 之前产出 insufficient，之后数据缺口是 `ValueError`，所以此分支仅在调用方传入异常截断帧时出现。
- 入参校验：`prev_level` 必须为 `None` 或 `RISK_LEVELS` 之一；`raw_level` 必须在 `RISK_LEVELS`；`prev_calm_days` 为 `>=0` 的 int（接受 numpy 整数，拒绝 bool/float/str）；`recovery_days` 为 `>=1` 的 int；`recovery_ok` 必须为 bool（接受 `bool`/`np.bool_`，拒绝 1/0/字符串）→ 否则 `ValueError` 点名参数。
- 纯函数、确定性、不修改入参；`prev_calm_days` 超过 `recovery_days` 时按公式 `calm=prev+1 >= recovery_days` 恢复。

### 4.5 `risk_reduce_target`

- 公式：`floor(shares * (1 - reduce_fraction) / 100) * 100`；返回 `int`、100 的倍数、不超过 `shares`。
- 例：`100→0, 200→100, 300→100, 400→200, 500→200, 600→300, 800→400, 1000→500`；`300@0.25→200`、`400@0.75→100`、`1000@0.8→200`、`1000@0.9→100`、`10000@0.99→100`。
- **裁定**：`shares` 接受任意 `>=0` 的 int（不要求是 100 的倍数；非整手也按公式向下取整，如 150→0、250→100），bool/float/str/负数 → ValueError。`reduce_fraction` 必须在 `(0,1)` 内（与配置校验一致），bool/NaN/inf/字符串/None → ValueError。
- 用十进制字面量转 `fractions.Fraction` 精确计算（`Fraction(str(fraction))`），避免 `1000*(1-0.9)=99.999...` 被二进制浮点错算成 0 手。
- 本函数只算一次；**reduce 目标在状态期间固定**（进入 reduce 时由调用方计算并保存；状态持续期间不重算）由 Task 6 负责，本函数不保存状态。

### 4.6 未来函数 / 纯函数

- 指标只依赖 ≤t 的行；`compute_risk_frame` 逐列构造，不做全样本统计/归一化。测试覆盖：截断到 t 与全量取前 t 行完全一致（`check_exact=True`）；把 t 之后 8 行改成两组极端但合法行情后，前 62 行所有列（含 `raw_level`/`recovery_ok`/`trigger_reasons`）逐位一致；状态机序列也一致。
- `compute_risk_frame` 不修改入参、同样入参两次调用结果逐位一致；返回新帧可自由修改。
- `index_code` 仅配置元数据/审计标识，不用于过滤或与 index 帧的 `code` 列比对（brief 未要求，且 Task 7 的合成帧可能无 code 列）。

## 5. Task 6（paper 接入）需要知道的事

1. 导入：`from bubble.risk import (RiskConfig, RiskThresholds, load_risk_config, risk_config_from_dict, risk_config_to_dict, compute_risk_frame, advance_risk_state, risk_reduce_target, DEFAULT_RISK_CONFIG_PATH, RISK_LEVELS)`。
2. 账本阈值快照：`book["risk"] = risk_config_to_dict(cfg)`；读回 `risk_config_from_dict(book["risk"])`；缺失 `risk` 键 → 不启用（旧行为不变）。不要直接 `RiskConfig(**book["risk"])`（嵌套是 dict，会 ValueError；用 `risk_config_from_dict`）。
3. 每日调用（在场景判定之后、生成次日委托之前）：

```python
frame = compute_risk_frame(index_f, breadth_f, cfg)   # index_f/breadth_f 截断到 t；breadth 必须带 total
row = frame.iloc[-1]
new_level, new_calm = advance_risk_state(
    prev_level=state.risk_level,            # 新账本初始可为 None 或 "insufficient"
    prev_calm_days=state.risk_calm_days or 0,
    raw_level=str(row["raw_level"]),
    recovery_ok=bool(row["recovery_ok"]),
    recovery_days=cfg.recovery_days,
)
```

   `raw_level` 只用于状态机输入/事件；`state.risk_level` 是输出状态（四态之一）。`trigger_reasons = tuple(row["trigger_reasons"])`、指标值（`float(row["ret_1d"])` 等）可用于 `risk_trigger` 事件/`run` 摘要；注意预热期指标可能为 NaN。
4. `insufficient` 期间不会产生风控卖单；`raw_level` 只有在前 `min_rows` 行会是 insufficient；**首个可评级日（默认第 60 行）可能直接是 clear/reduce**，`prev="insufficient"` → 直接 clear/reduce，Task 6 需按正常进入处理（置目标、生成风控卖单/置 latch 仅当实际生成卖单）。
5. 状态迁移决策（与 §9.4/§14.12 对齐）：
   - `prev in {reduce, clear}` 且新状态为 `reduce`（未升级/未恢复）→ **沿用进入 reduce 时固定的 `risk_target_shares`**，不要每日用 `risk_reduce_target(当前shares)` 重算；
   - `prev=reduce, new=clear` → 目标 0；`prev=clear, new=clear`（raw 可能只剩 reduce）→ 仍 clear、目标 0；
   - 新状态 `normal` → `risk_target_shares=None`、`risk_calm_days=0`（此时 `recovery_ok` 可能为 False：raw normal 但 close<=MA，这是常态，不代表异常）；
   - `new_calm` 是状态机给出的新计数；进入 reduce/clear（含 normal→reduce/clear、insufficient→reduce/clear、reduce→clear）与恢复 normal 时均为 0。
   - 只有 `risk_level in {reduce, clear}` 且 `shares > target` 才需要风控卖单；`insufficient` 只禁买（既有 owner_spec 退出/止盈止损照旧）；`normal` 完全走旧逻辑。
6. `total` 缺失时 `compute_risk_frame` 抛 `ValueError`，不会静默用 `up_count+limit_down_count` 或 0 填充——Task 6 应按阶段 2 的 error 事件/`ack-error` 路径硬失败。旧 `book.json` 无 `risk` 时不调用本模块，旧行为/旧测试不受影响。
7. 事件建议字段：`risk_trigger` 取 `new_level`、`trigger_reasons`、对应指标；`risk_recover` 在 `prev in {reduce, clear} and new == "normal"` 时写；`risk_block_buy` 在风险态/预热期压制买入时每日至多一次（由 Task 6 实现，不在本模块）。
8. `RiskConfig`/`RiskThresholds` 为 frozen dataclass；Task 6 的 `BookConfig` 若也用 frozen，`__post_init__` 里仅做类型检查即可，不要改其字段。`RiskConfig` 不能 JSON 直接 dump（需先 `risk_config_to_dict`）。

## 6. Task 7（risk_study）需要知道的事

1. `compute_risk_frame(index, breadth, config)` 输出全部历史行（含预热）；默认前 59 行 `raw_level="insufficient"`。若要“从 normal 起始”，按 brief 自定：对 insufficient 行按原暴露（100%）处理并单独统计 insufficient 天数；`advance_risk_state(None, 0, "insufficient", False, cfg.recovery_days)` 会保持 `("insufficient", 0)`，之后 ready 行才进入 normal/reduce/clear。
2. 状态序列必须由 `advance_risk_state` 逐行推进得到；`raw_level` 不是最终状态（例如 raw reduce 在 clear 期间仍保持 clear；recovery 需连续 5 天 `recovery_ok`）。不可把 `raw_level` 直接当 `risk_state`。
3. `recovery_ok` 仅当 raw normal 且 `market_close > ma`；episode 的“进入 reduce/clear”= 状态首次从非该风险态变为该风险态（reduce→clear 算升级事件）。触发原因可用 `row["trigger_reasons"]`（仅选定档位命中的指标），也可用指标+阈值自行统计所有条件命中。
4. 预热不足期 `trigger_reasons=()`，指标列在窗口未满处为 NaN；画图/统计 forward return 时先过滤 ready 行，或保证真实数据从 2014 起（2015 起点已满 60 行）。
5. 真实 `data/derived/breadth.csv` 已做兼容性冒烟：3700 行、`date` StringDtype、三个计数 int64、无 NaN/重复/逆序、`total` 最小 1340；用它与合成指数调用 `compute_risk_frame` 成功（仅冒烟，非验证结论）。若未来 index 起点早于 breadth 覆盖 → 缺行硬失败；当前 breadth 2010-01 起，2014/2015 起算的 index 安全。
6. 状态机返回的 calm 计数可用于 episode 长度；恢复日是 `new_level=="normal" and prev in {reduce,clear}` 的那一天。

## 7. 测试证据（命令均使用项目解释器 `C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe`）

### 7.1 基线（改动前）

```
python -m pytest -q -W error tests
902 passed in 19.16s
```
（另 `--collect-only -q tests`：`902 tests collected`；pandas 3.1.2 / numpy 2.5.5 / pytest 9.2.0。）

### 7.2 RED（实现前，先写测试）

```
python -m pytest -q -W error tests/test_risk.py
ERROR tests/test_risk.py ... ModuleNotFoundError: No module named 'bubble.risk'
1 error in 0.99s
```
确认失败原因是模块缺失（功能未实现），非测试笔误。

### 7.3 GREEN（定向）

```
python -m pytest -q -W error tests/test_risk.py
303 passed in 1.19s
```
`--collect-only -q tests/test_risk.py` → `303 tests collected`。

### 7.4 全量（含 Wave-1 并发落盘期间的过程记录）

- 首次改动后运行 `python -m pytest -q -W error tests` 时，`tests/test_permanent.py` 已出现而 `bubble/permanent.py` 尚未落盘 → collection 报 `ModuleNotFoundError: No module named 'bubble.permanent'`（`impl-perm-core` 在途，与 Task 1 无关；无既有测试失败）。
- 期间运行 `python -m pytest -q -W error tests --ignore=tests/test_permanent.py` → `1329 passed in 16.83s`（当时构成：既有 902 + Task 2 124 + Task 1 303）。
- `bubble/permanent.py` 落盘后第一次全量恰好撞上 `impl-perm-core` 仍在改自己的测试文件：`3 failed, 1523 passed`；3 项均在其 `tests/test_permanent.py` 自身：
  - `test_permanent.py::test_contribution_blocked_by_suspension_and_limit_up_records_skips_and_buys_rest`
  - `test_permanent.py::test_rebalance_target_shares_use_next_open_equity_not_month_end_close`
  - `test_permanent.py::test_65_trading_day_run_twelve_month_breach_then_rebalance_and_recover`
  不涉及 `bubble/risk.py`；随后该队友更新文件后这 3 项已消失（单独运行 `tests/test_permanent.py` → `195 passed`）。
- 为验证 Task 1 不破坏既有基线，期间也运行过 `tests --ignore=tests/test_permanent.py` → 全绿（既有 902 项 + 所有 Task 2 测试 + 本任务 303 项）。

### 7.5 最终全量复跑（Wave-1 文件稳定后）

```
python -m pytest -q -W error tests
1530 passed in 26.88s
```

- 构成：既有基线 902 + 本任务 `tests/test_risk.py` 303 + Task 2 `tests/test_fund_data.py` 130 + Task 3 `tests/test_permanent.py` 195 = **1530 passed, 0 failed**；`--collect-only -q tests` → `1530 tests collected`。
- 定向复跑（最终代码）：`python -m pytest -q -W error tests/test_risk.py` → `303 passed in 1.19s`。
- 若 Lead 在 Wave-1 收尾时又看到其他任务改动后的数字，以 Lead 的联合全量为准；Task 1 侧自上述绿跑后不再改代码。

### 7.6 测试覆盖清单（`tests/test_risk.py`，303 项）

- 配置（104 项）：常量、默认文件与设计默认值精确一致、frozen、BOM/自定义值、`str` 路径、int→float 规范化、闭区间边界值可接受、标量非法值 25 组、阈值非法值 28 组 × reduce/clear、直接 `RiskThresholds` 校验、嵌套容器非法 6 组、`from_dict` 完整键路径 5 组、非 Mapping、`to_dict` 非 config、`to_dict` 独立副本/不修改入参、缺失/目录/坏 JSON/坏 UTF-8/非对象文件、未知/缺失/坏嵌套键/坏值/坏标量（带路径）。
- 指标（7 项）：手算已知序列的 `ret_1d/ret_5d/drawdown_60d/ma/vol_20d_ann/up_ratio/limit_down_ratio`、列顺序与 dtype、60 行滚动峰值精确滚出、vol 样本标准差 vs 总体标准差（前者 ≥0.35 触发而后者 <0.35）、默认 50% vol clear、 自定义 MA 窗口与 `close>MA` 严格恢复、`up_ratio` 仅报告、非连续日历按行序计算。
- 阈值边界（16 项）：`ret_1d`/`ret_5d`/`drawdown_60d` reduce+clear 恰等触发、略高不触发；`limit_down_count` 200/500、`limit_down_ratio` 0.05/0.10 恰等触发、略低不触发；`vol_20d_ann` 恰等 `>=` 触发、`nextafter` 略高不触发（reduce/clear）；`clear>reduce` 优先级；默认多原因顺序；count+ratio 同时触发。
- 预热/insufficient（5 项）：59 行全 insufficient + 部分指标可用；第 60 行首个 ready 可 normal 或直接 clear；`warmup_days=65` 延迟；`ma_window=70` 等待指标；`warmup_days=10` 仍等 60 行指标；短帧 30 行仍 insufficient；端到端 frame+状态机 clear→5 日恢复。
- NaN/缺失/非法数据（约 49 项，含输入契约）：日期重复/逆序/非法/NaT/数值/时区；breadth 重复/逆序/缺行（含预热期）/额外日期对齐；缺 6 种必需列；空帧；非 DataFrame 5 组；非 `RiskConfig` 4 组；预热后 close NaN、首个 ready 行 NaN、预热期 NaN 拖入 60 日窗口；短帧预热期 close NaN；预热期 breadth 计数 NaN；预热后 up/down NaN 2 组；`total` 8 种非法值在预热期也硬失败；计数非法 7 组（负/小数/inf/bool）；close 0/负/inf/字符串 4 组 + bool 列；未来行不变性（截断 + 两组未来行情，逐位一致 + 状态序列一致）；纯函数不修改入参/确定性。
- 状态机（77 项）：44 组迁移表（覆盖 None/normal/insufficient/reduce/clear × normal/reduce/clear/insufficient、升级、恢复计数 0→4→normal、`recovery_days=1/2/3`、clear 不降级、raw 非 normal 不恢复、风险态遇 raw insufficient 保持）；numpy 标量；完整 episode（insufficient→reduce→4 日恢复被 clear 打断→clear→reduce 打断→恢复）；counter 任意 false 清零；非法 prev 7 组 / raw 6 组 / calm 6 组 / days 6 组 / recovery_ok 5 组。
- `risk_reduce_target`（45 项）：25 组股数×比例（含 0.8/0.9/0.99 精确取整边界）、设计示例 100/300/500/800、非法 shares 9 组、非法 fraction 9 组、numpy 标量。

## 8. 遗留 / 风险 / Review 建议

1. **全量最终已绿（1530 passed）**：Wave-1 并发落盘期间曾出现 collection 阻塞（`bubble/permanent.py` 未落盘）与 3 项 `tests/test_permanent.py` 自身失败（`impl-perm-core` 在途测试），均与 Task 1 无关，队友收尾后已消失；最终 `pytest -q -W error tests` → **1530 passed / 0 failed**（构成见 §7.5），既有 902 项全绿。若 Lead 在后续 Wave 合入后跑出不同数字，以 Lead 的联合全量为准；Task 1 侧不需要改动。
2. **`trigger_reasons` 语义**：本实现只给“决定 raw_level 那档”的命中指标（clear 日只列 clear 命中项）。这是对 brief “tuple of matched metric names” 的裁定；Task 6/7 若需“所有命中条件（含被 clear 覆盖的 reduce 条件）”，请另用指标与阈值计算。若 Lead 认为应并集，请告知，改动很小（仅分类循环几行 + 测试）。
3. **NaN 预热边界**：预热行数未到 `min_rows` 时 NaN 仅导致 insufficient；到 `min_rows` 后任何所需指标 NaN → ValueError（包括预热期 NaN 落进 60 日窗口）。这按设计“NaN 且已过预热 → ValueError”实现；若验收希望“任何 NaN 立即 ValueError”，则需把短帧预热期也改为硬失败（改动小，但会与“预热不足 insufficient”冲突）。
4. **严格数据校验**：breadth 额外日期也会校验整列（非法额外行会失败）；index/breadth 必须已升序唯一（不自动排序）。接入真实数据前已确认当前 `breadth.csv` 合规；若后续数据源夹带脏行会硬失败（这是按“不静默当 0/False”的预期行为）。
5. **配置范围裁定**：`reduce_fraction∈(0,1)`、`ret/dd` 阈值 `[-1,0]`、比值 `[0,1]`、计数/vol `>=0`；不校验 reduce/clear 松紧单调；`warmup_days<60` 不会提前评级（有效 `min_rows` 见 §4.2）。阈值仍是 §9.3 候选默认，**尚未经 Task 8 真实数据校准**；Task 8 若调整阈值只改 JSON，不用改代码（`load_risk_config` 会校验）。
6. **`risk_reduce_target` 不强制 shares 为 100 倍数**（按公式向下取整），fraction 限定 `(0,1)`；若 Task 6 需要拒绝非整手持股，可在调用前自行校验（账本正常只会传整手）。
7. **`advance_risk_state` 对矛盾入参（raw=reduce/clear 但 recovery_ok=True）不恢复**；风险态遇 raw=insufficient 保持风险态、calm=0（正常流程不会触发，见 §4.4）。
8. **未做独立 code review**：建议 Lead/Reviewer 重点核对 §4.3（原因语义）、§4.2（NaN 边界）、§4.4（状态表）与覆盖完整度；本实现未复制任何 GPL/受限代码，署名见 `bubble/risk.py` 模块 docstring 与 `github-research-risk.md` §3–§4。
