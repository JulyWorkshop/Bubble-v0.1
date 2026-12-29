# Task 6 报告：阶段 2 纸面账本可选风控接入 + 部分卖出

- 任务：阶段 3 / Task 6（共享任务板 `task-7`）
- 实现者：`impl-paper-risk`
- 日期：2026-12-21
- 状态：实现完成；新增 `tests/test_risk_paper.py` **45 passed**；相关定向 **557 passed**；全量 **1589 passed / 0 failed**
- 依据：`task-6-brief.md`；设计 §9.3–§9.6、§14.12、§17；`task-1-report.md` §5
- 范围：只改 `bubble/paper.py`，新建 `tests/test_risk_paper.py`，写本报告；未改其他文件、未改既有测试、未安装依赖、未联网、未 `git init`。

## 1. 交付文件

| 文件 | 说明 |
|---|---|
| `bubble/paper.py`（修改；3691 → 4187 行） | `BookConfig.risk`、`PaperState.risk_*`、`init_book(risk_config=...)`、`step_paper_day` 可选风控层、`pending_order.shares` 部分卖、I/O 可选键、`run_book` 自动使用 book.risk、CLI `init --risk-config`、`run`/`status` 仅在启用时展示风控 |
| `tests/test_risk_paper.py`（新建，45 项） | 合成帧离线测试：字段/持久化/兼容、四态迁移、优先级、部分卖、T+1/停牌/跌停/重试、latch、CLI/`run_book` 集成、FIFO 晋级对账 |
| `docs/superpowers/plans/phase3-briefs/task-6-report.md`（本文件） | 报告 |

未触碰：`bubble/risk.py`、`bubble/permanent.py`、`bubble/household.py`、`bubble/fund_data.py`、`config/*`、既有测试、计划/台账；未向 `bubble.paper` 增加子命令；未新增依赖。

## 2. 新增可选字段 / 键 / 事件 / 原因码（精确清单）

### 2.1 数据类与 JSON

- `BookConfig.risk: RiskConfig | None = None`（追加在 `qfq_anchor` 之后；`__post_init__` 拒绝非 `RiskConfig`/None）。
  - `book.json`：**仅启用时**写 `"risk": risk_config_to_dict(cfg)`（与 `config/risk_rules.json` 同构：`reduce`/`clear` 各 6 阈值 + `ma_window`/`warmup_days`/`recovery_days`/`reduce_fraction`/`index_code`）。
  - 未启用（`risk=None`）**不写 `"risk"` 键**，旧 `book.json` 字节形状不变；旧 `book.json` 缺失该键或显式 `null` → `book.risk=None`（不启用）；非法值 → `ValueError` 点名 `book.json 的 risk`。
- `PaperState` 追加 3 个可选字段（默认 `None / None / 0`）：
  - `risk_level: str | None = None`：`normal / insufficient / reduce / clear`（None = 未启用/旧 state）。
  - `risk_target_shares: int | None = None`
  - `risk_calm_days: int = 0`
  - `state.json`：**仅当 `risk_level is not None` 时**追加这 3 个键；旧账本/旧测试的 9 键集合不变。`load_state` 允许它们缺失（旧 state 兼容）或任意子集（缺省 `None/None/0`），未知键仍严格拒绝。
  - 一致性校验（`_validate_state`）：`normal/insufficient/None` → target 必须 None 且 calm=0；`reduce` → target 必填且 >=0；`clear` → target 必须为 0；`risk_level` 非法值 / bool / 负值 / 浮点 target / bool calm 等一律 `ValueError` 点名 `state.risk_*`。
- `pending_order` 可选 `"shares"`：仅 `side=="sell"` 允许；必须正整数（拒绝 bool/浮点/字符串/None/0/负）；缺省 = 旧行为（全卖）；买入委托携带 → `ValueError`。`state.json` 原样持久化该键，读回后开盘照常校验。
- `equity.csv` / `trades.csv` / `orders.csv` 表头**完全不变**（`EQUITY_COLUMNS` / `TRADE_COLUMNS` / `ORDER_COLUMNS` 未改）；风控信息写 `state.json` + `events.jsonl` + `run` 返回值。
- `run_book` / `_noop_result` 返回值：仅启用风控时追加 `risk_enabled: True`、`risk_level`、`risk_target_shares`、`risk_calm_days`；旧账本返回键集不变。
- `status_book`：`book` 含 `risk` 快照（仅启用）、`state` 含风控字段（仅已评估/已 init）；`last_equity`、`promotion`、`events_tail` 结构不变。

### 2.2 `init_book` / CLI

- `init_book(..., risk_config: RiskConfig | str | Path | None = None)`：
  - `None` → 不启用（旧行为/旧书/旧 state 9 键）。
  - `RiskConfig` → 直接作为快照。
  - `str`/`Path` → 相对路径按 **`PROJECT_ROOT`** 解析（与 `--spec` 口径一致），`load_risk_config` 严格校验后写入快照；文件不存在/坏 JSON/缺键/非法值 → `ValueError`，且不创建账本目录。
  - 启用时初始 `state.json`：`risk_level="insufficient"`、`risk_target_shares=null`、`risk_calm_days=0`（初始/预热不足 → insufficient；首日收盘重评）。
  - `book.json`/`state.json` 写盘前不读后续改动的 `risk_rules.json`；`run_book` 只使用 `book.risk` 快照（测试用 monkeypatch 确认不重读配置）。
- CLI：**仅 `init`** 新增可选 `--risk-config PATH`；`run` 不新增参数（自动用 `book.risk`）；子命令集合仍为 `init/run/status/promote/ack-error`。
  - `init` 启用时追加一行 `风控规则：已启用（配置 …，阈值快照已写入 book.json）`；
  - `run`/`run` noop 启用时追加一行 `风控：<level>（目标持股 <N 股|无>，恢复计数 <n>）`；
  - `status` 启用且 state 有风险字段时追加一行 `风控状态：<level>（…）`；
  - 未启用时 stdout/stderr 与旧版逐字不变（旧 CLI 测试全绿）。
- `init_book` 里 `risk_config` 校验发生在创建目录前；`load_book` 对快照调 `risk_config_from_dict`（不是 `RiskConfig(**...)`）。

### 2.3 事件（仅启用风控时追加；旧事件字段/顺序不变）

事件顺序：开场撮合事件 → `scenario` → 盘中事件 → **`risk_trigger` / `risk_recover`** → `order_generated` → **`risk_block_buy`** → `run` → `bonus`。

- `risk_trigger`：恰好当**进入 reduce/clear 或 reduce→clear 升级**（`new_level in {reduce,clear}` 且 `new_level != prev_level`）时写一条。
  ```json
  {"date":"YYYY-MM-DD","type":"risk_trigger","from":"normal|insufficient|null|reduce","level":"reduce|clear",
   "raw_level":"reduce|clear","reasons":["ret_1d","limit_down_count","limit_down_ratio"],
   "target":3900,"metrics":{"market_close":...,"ret_1d":...,"ret_5d":...,"drawdown_60d":...,"ma":...,
   "vol_20d_ann":...,"up_ratio":...,"limit_down_ratio":...}}
  ```
  - `reasons` 直接取 `risk.py` 的 `trigger_reasons`（只列决定该档的命中指标，固定顺序；clear 日不混入 reduce 命中项）。
  - `metrics` 8 列；预热期 NaN/非有限 → `None`（严格 JSON 可序列化）。
  - 持续 reduce/clear、clear 只剩 reduce 触发、normal→normal 均不写。
- `risk_recover`：仅 `prev in {reduce,clear}` 且 `new=="normal"` 时写：
  `{"date","type":"risk_recover","from":"reduce|clear","to":"normal"}`。
- `risk_block_buy`（每日至多一次）：当日收盘**本会生成买入**（`shares==0`、`stage_path` 非空、`stage_entry_all` 真、`latch is False`），但风险态为 `insufficient/reduce/clear` 时写：
  `{"date","type":"risk_block_buy","risk_level":"insufficient|reduce|clear","stage":"<信号路径>","reason":"risk_state"}`。
  - 判定为「本会生成」已计入 `latch`：若 `latch=True` 已压住买入，则不再记 `risk_block_buy`（风险态仍绝不生成买单）；`stage=None` / `entry` 不全真时不写。若 Lead 希望「风险态下只要 entry 全真就记（即使 latch 也记）」，改动仅 1 行条件（见 §7）。
- `run` 事件（启用时追加，不替换旧字段）：
  `risk_level`、`risk_raw_level`、`risk_reasons`、`risk_metrics`（8 指标，NaN→None）、`risk_target_shares`、`risk_calm_days`。
- `order_generated`（启用时追加）：
  - 所有单：`risk_level`（当日状态，含 `normal`/`insufficient`）。
  - `reduce` + 纯风控差额卖：`reason="risk_reduce"`、`risk_reduce=true`、`shares=<差额>`。
  - `reduce` + owner_spec 全退：`reason` 取 owner 原原因（`exit`/`stop_loss`/`take_profit`），`risk_reduce=true`、`owner_exit_reason=<owner 原因>`，无 `shares`（全卖、旧形状）。
  - `clear` 无 owner 全退：`reason="risk_clear"`、`also_owner_exit=false`。
  - `clear` + owner 全退：**仍** `reason="risk_clear"`、`also_owner_exit=true`、`owner_exit_reason=<owner 原因>`。
  - `normal/insufficient` 的 owner 卖单：旧字段 + `risk_level`。
- 未新增其他事件类型；`order_filled` / `order_expired` / `trade` 保持旧字段（`shares` 为实际成交股数；`expired` 写 0）。

### 2.4 委托原因码

| 场景 | `pending_order.reason` | 卖多少 | 备注 |
|---|---|---|---|
| `reduce` 且 `shares > target` 且 owner 未全退 | `risk_reduce` | `shares - target`（带 `shares` 字段；target=0 时即全卖） | 目标为进入时固定值；`shares == target` 不卖 |
| `reduce` 且 owner 全退（`shares > target` 或 `== target`） | owner 原原因（`exit` > `stop_loss` > `take_profit`） | 全部（不带 `shares`） | `order_generated.risk_reduce=true` |
| `clear`（无论 owner 是否全退） | `risk_clear` | 全部（不带 `shares`） | `also_owner_exit` 标识 owner 是否也全退 |
| `insufficient` / `normal` 的 owner 退出/条件止损止盈 | owner 原原因 | 全部（不带 `shares`） | 旧行为；`insufficient` 只禁新买 |
| `normal` 买入 | `entry` | 旧行为 | 旧形状 |
| 风险态（含 `insufficient`）买入被压制 | 不生成 | — | 写 `risk_block_buy`，不覆盖已有持仓 |

## 3. 行为口径与实现裁定

### 3.1 收盘评估时点与数据

- `step_paper_day` 次序：① 开盘撮合（含部分卖）→ ② 场景判定 → ③ 条件求值 → ④ 盘中止盈止损 → **⑤b 风控评估** → ⑥ 盯市 → ⑦ 生成次日委托 → latch 原规则处理 → 场景记账/事件/状态。
- 风控用 `_prepare_frame` 已截断/排序到 `<= today` 的 `index_f`、`breadth_f`（不是仅 3 列的 `work`）；`breadth` 必须含 `total`（缺失/NaN/非正/非整数 → `risk.py` `ValueError` 硬失败；旧无风控账本不要求 `total`）。测试覆盖“未来行改成崩盘/600 跌停仍不影响当日输出”。
- `advance_risk_state` 入参：`prev_level=state.risk_level`（None 亦接受）、`prev_calm_days=state.risk_calm_days or 0`、`raw_level=row.raw_level`、`recovery_ok=bool(row.recovery_ok)`、`recovery_days=cfg.recovery_days`。
- 目标取盘中止盈止损后的当前 `shares`：若当日盘中止损已清仓 → `shares=0` → 目标 0、不生成风控卖单、不强制卖；风险状态照常更新并阻止回买（测试覆盖）。
- 风控 `index_code` 仅作配置元数据（与 Task 1 一致），实际用账本本次传入的 `day.index`/`book.index_code` 帧；不强制两者相等。
- `equity.csv` 不新增 `risk_level` 列（采用设计 §9.6 优先做法；由 `state.json` + `events.jsonl` + `run` 返回值呈现）。

### 3.2 状态/目标/latch

- **normal**：完全走旧逻辑；`target=None`、`calm=0`；不写 risk_trigger/recover。
- **insufficient**：不强制卖、不生成风控卖单；`owner_spec` 退出/条件止损止盈/盘中止盈止损/开盘撮合照旧；只禁止新开仓（写 `risk_block_buy`，若本会买）。`target=None`、`calm=0`。
- **reduce**：
  - 进入（`normal`/`insufficient`/`None` → reduce）时 `target = risk_reduce_target(shares, cfg.reduce_fraction)`，**只算一次**；状态持续（含 raw 仍 reduce、raw normal 但 calm 未满、raw insufficient 异常保持）期间沿用 `state.risk_target_shares`，**不按剩余股数重算**（测试：1000→500，卖 500 后余额 500 不再卖 300/200）。
  - 若风险期内被 owner 全退/盘中止盈止损导致**空仓**，当日收盘 `target` 归 0 并继续禁买（“若已空仓，目标为 0 且禁止买入”）；若进入时已空仓，`risk_reduce_target(0)=0`。
  - `shares > target` 才卖；`shares == target` 不卖、不写 order_generated、绝不买。
  - `reduce_fraction` 取 `book.risk`（测试自定义 0.25：400→300，卖 100）。
- **clear**：`target=0`；`shares>0` 时全卖 `reason=risk_clear`；已空仓不卖、不置 latch、禁买；`clear` 即使 raw 只剩 reduce 也不降级（状态机保证）；calm 只在 raw normal 且 close>MA20 时累计，满 `recovery_days` 才 normal。
- **恢复 normal**：`target=None`、`calm=0`；写 `risk_recover`；当日收盘按正常规则生成委托（空仓 + latch=False + entry 全真 → 可当日在恢复日生成买单）。
- **latch 置位（仅风险卖单）**：`new_level in {reduce,clear}` 且确实生成卖单且 `shares > target` → `latch=True`。
  - 含：纯 `risk_reduce`（差额，含 target=0 全卖）、`risk_clear`、`reduce` + owner 全退且 `shares > target`。
  - 不含：空仓触发（无卖单）、`reduce` 且 `shares <= target`（已到固定目标；即使 owner 全退也不置位）、`insufficient`、盘中止盈止损（另按旧规则置位）。
- **latch 每日仍按阶段 2 原规则处理**：在生成委托之后执行原 `if latch: (stage 为 None 或 entry 不全真) → False`。因此：
  - 若风险卖单在 `stage=None`/`entry` 不全真的触发日生成，置位后同日即被原规则解除（与旧版盘中止损当日被解除的行为一致）；
  - 若触发日及风险期 stage 为 bull 且 entry 全真，latch 保持 True，恢复 normal 后继续压住买入，直到某个 entry 不全真日解除，次日 entry 再全真才可买（测试覆盖两种情况）；
  - 空仓时风险触发不置 latch（`latch=False` 保持）；若历史 latch 为 True 且风险态无买入候选，不写 `risk_block_buy`。

### 3.3 部分卖 / 开盘撮合

- 卖单带 `shares`：只卖该股数；`_sell_all(price, sold_shares)` 按实际股数算成本/回款；`orders.csv`/`trades.csv`/`order_filled`/`trade` 的 `shares` 都是实际成交股数；`cost` 按实际股数。
- 卖出后余额 >0：保留 `shares` 余额、`buy_date`、`owner_spec`；余额为 0：与旧全卖一致清零 `buy_date/owner_spec`。
- 旧无 `shares` 委托：仍全卖，输出形状/字节行为不变。
- T+1：`buy_date < today` 不满足 → `expired / t_plus_one`（与是否带 `shares` 无关）；无持仓 `t_plus_one` 仍优先。
- 停牌（volume<=0/NaN）或开盘跌停（`open <= prev_close*(1-9.7%)`）→ `expired / limit_up_or_suspended`、写 0 股、不记成交、不改现金/持仓/buy_date/owner。
- `shares` 显式值超过当前 `state.shares`（脏委托）→ `ValueError` 点名 `pending_order.shares`（在 T+1 检查之后、可交易判定之前）；浮点/bool/字符串/0/负/None → `ValueError`。
- 未成交风控卖单不跨日顺延对象：`pending_order` 照旧清空；当日收盘若风险仍在且 `shares > target`，重新生成**新** `pending_order`（`order_date=当日`）。若次日/后续恢复 normal，则不再强制卖（测试覆盖“停牌拦截当日恰好 calm 满 → recovered → 不重试”）。
- 风控卖单 `target=0` 的 reduce（如 100 股）记 `risk_reduce` 带 `shares=100` 并全卖（`risk_clear` 不带 `shares`）；两者成本/清仓行为与旧全卖一致。
- FIFO/晋级：一笔买入拆两次卖出（`risk_reduce` 4000 + `risk_clear` 3900）经 `status_book` → `evaluate_promotion` 得 `closed_trades=2`、不报错；`promotion.py` 未改。

### 3.4 `run_book` 取数窗口

- 原窗口：`ext_start = target - max(120, required_total*2+10)` 自然日。默认风控需要 60 行（约 80+ 交易日）→ 默认配置**不改变**取数范围（60×1.7 向上取整 +14 = 116 < 120）。
- 为支持配置中 `warmup_days`/`ma_window` 大于默认窗口：启用风控时 `risk_span = ceil(max(warmup_days,60,21,6,ma_window) * 1.7) + 14`，并入 `ext_start` 的 `max(...)`。测试：`warmup_days=100` 时窗口扩到 184 自然日 → 第 130 行已有 100+ 行，首日 risk normal 并正常生成买单（若不扩窗会一直 insufficient）。
- 默认风控配置取数 start 与旧账本一致；`--risk-config` 自定义更长预热需数据覆盖扩窗后的起点（否则既有 `validate_coverage` 硬失败，符合“数据覆盖不足不静默”）。
- 数据错误：`total=0` 在旧账本照常可跑（旧逻辑不读 total），启用风控时 `run_book` 抛 `ValueError` 且 `events.jsonl` 追加恰好一条 `error`（`stage="run"`、`date=目标日`、消息含 total），不推进 `book/state/CSV`；`totals` NaN/缺列在广度加载阶段即硬失败（既有行为），也走 error 事件路径。

## 4. 测试证据（项目解释器 `C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe`，全部 `-W error`）

### 4.1 RED（实现前）

- 首轮写完全部 43 项（当时）新测试后运行 `-m pytest -q -W error tests/test_risk_paper.py` → **43 failed in 3.81s**；抽查失败原因为 `BookConfig.__init__() got an unexpected keyword argument 'risk'`、`init_book() got an unexpected keyword argument 'risk_config'`、`--risk-config` 不在 init help —— 均为功能缺失，不是测试笔误。
- 实现后首次运行 → 6 failed / 37 passed；6 项均为测试夹具/预期问题（CLI `init` 无 `--config-dir` → 改走项目真实 spec 或函数建账；短帧测试 `buy_date` 晚于当日；固定目标循环在恢复日仍断言 500；`load_state` 读到的是末日快照；新账本初始 insufficient 的首触发 `from` 应为 `insufficient`）；未发现产品缺陷，修正测试后全绿。

### 4.2 GREEN（定向）

```
python -m pytest -q -W error tests/test_risk_paper.py
45 passed in 3.77s
```

```
python -m pytest -q -W error tests/test_paper_core.py tests/test_paper_cli.py \
  tests/test_paper_replay.py tests/test_promotion.py tests/test_risk.py tests/test_risk_paper.py
557 passed in 10.25s
```

既有 paper 套件（未改）构成：`test_paper_core.py` 23 + `test_paper_cli.py` 35 + `test_paper_replay.py` 3 = **61 passed**；`test_promotion.py` 148 + `test_risk.py` 303 也全绿。

### 4.3 全量

```
python -m pytest -q -W error tests
1589 passed in 20.30s
```

- `--collect-only -q tests` → **1589 tests collected**；构成：既有基线 **902**（全绿、未改一条）+ 本任务 `test_risk_paper.py` **45** + Task 1 `test_risk.py` 303 + Task 2 `test_fund_data.py` **144**（开工基线时 130，期间并发任务新增 14 项）+ Task 3 `test_permanent.py` 195 = 1589。
- 开工时全量基线为 1530（902 + 303 + 130 + 195）；本任务 +45、并发 Wave-2 测试 +14 → 1589。本次全量运行 0 failed、0 error、无 warning（`-W error`）。
- 未改任何既有测试；既有 902 项（含 paper 61、promotion 148 等）均通过。并发队友文件（`permanent.py`/`household.py`/`risk_study.py` 及测试）本轮未出现阻断性失败。

### 4.4 `tests/test_risk_paper.py` 覆盖清单（45 项）

- 字段/校验（2）：`BookConfig.risk` 可选与类型校验；`PaperState.risk_*` 默认值 + 合法组合 7 组 + 非法 14 组（含 clear 目标非 0、normal 带目标/calm、reduce 缺目标、bool/浮点/负值）。
- 持久化/兼容/CLI 参数（7）：旧无风控 init 的 book.json 无 risk、state 9 键、CSV 三表头；风控 init 的 book.json 快照 / state 12 键 / 读回无损 / `status_book` 展示 / 严格 JSON；`risk_config` 接受对象/`str`/`Path`、坏类型/缺文件/坏 JSON/缺键均拒绝且不留目录；旧 book.json 无 risk / null / 坏 risk / 未知键；旧 9 键 state / 最小 `risk_level` / reduce 缺目标 / 坏字段 / 未知键；CLI 子命令集合仍 5 个、`--risk-config` 仅在 init、CLI init 落盘 + 坏路径 rc=2 不建目录。
- step 风控语义（22 项，含参数化展开）：旧书不要求 total / 旧事件与委托形状不变；风控启用缺 total/NaN/0/负 total 硬失败；预热 insufficient 禁买 + `risk_block_buy` + run 摘要（NaN→None）；insufficient 下 owner exit 照旧、盘中止损照常成交；bull 日 reduce 触发（目标/部分卖/`risk_trigger`/`order_generated`/run 摘要/latch）；部分卖次日成交（实际股数成本、余额、owner/buy_date、目标固定不重算、5 日恢复）；reduce 目标映射 100→0 / 300→100 / 500→200 / 800→400 / 1000→500；target=0 的 `risk_reduce` 全卖语义；reduce→clear 升级、clear 不降级、clear 5 日恢复、恢复日买；空仓触发不置 latch + 4 日 blocked + 恢复日买；空仓 clear 不置 latch、不重复 trigger；latch 风险期被清 → 恢复日可买；latch 保持 → 恢复后继续压买、entry 假才清、再真才买；reduce + owner exit/stop_loss/take_profit 优先级与事件标记；clear + owner exit（`also_owner_exit`）与 clear 无 owner；shares==target 时 owner 退出不置 latch 且清仓后目标归 0；停牌/跌停拦截 → `expired` + 次日新卖单重试 + 再日成交（2 组）；拦截当日恰恢复 → 不重试；部分卖 T+1 expired；`pending_order.shares` 7 种非法值/买单带 shares/超过持股；盘中止损清仓后风险更新不强制卖；截断帧 vs 全量帧 vs 未来极端行逐位一致。
- 账本/CLI 集成（6）：10 日全流程（buy 7900 → reduce 3900/卖 4000 → 停牌 expired → 重试成交 3900 → 恢复 normal → clear 卖 3900 → 空仓 clear blocked；3 成交 4 委托；trigger/recover/block/run 事件；book/state/CSV 落盘；`status_book` FIFO `closed_trades=2`；noop 字节不变且带风控摘要）；空仓 7 日（首日 reduce target0、4 日 blocked、第 5 日恢复买、次日成交）；`warmup_days=100` 扩窗后首日 normal 且买；`total=0` 旧账本可跑 vs 风控账本 error 事件且不推进；建账后改磁盘 risk 文件 + `load_risk_config` 置为抛错 → 仍按快照正常；CLI run/status 输出含 `风控：normal` / `风控状态：normal`。
- 追加 2 项：旧 state 无风控字段（`risk_level=None`）在启用账本上从 None 触发 reduce；`reduce_fraction=0.25` / `recovery_days=2` 从 book.risk 快照生效。

## 5. Task 5 / Task 8 集成说明

- Task 5（`household`/总览）：
  - 读取主动账本请用 `status_book(paper_root, book_id)`：`info["state"]["risk_level"]` / `["risk_target_shares"]` / `["risk_calm_days"]`（旧账本无这些键，用 `.get`）；`info["book"].get("risk")` 判断是否启用；`info["events_tail"]` 可能出现 `risk_trigger`/`risk_recover`/`risk_block_buy`；`last_equity`/`promotion` 形状未变（`equity.csv` 无 risk 列，总览若需当日风险态请读 state/events 或 `run` 返回值）。
  - `run_book` 返回值（启用风控时）含 `risk_enabled`、`risk_level`、`risk_target_shares`、`risk_calm_days`；noop 也同样带；未启用账本不含这些键。
- Task 8（runbook/真实回测/冒烟）：
  - 主动账本启用：`python -m bubble.paper init --book <id> --code <code> --spec <spec> --risk-config config/risk_rules.json [--capital ...]`；之后 `run` **不再传** `--risk-config`（用 `book.json` 快照；改配置不会影响存量账本，需新建账本才换规则）。
  - `run`/`status` 启用时会多打印一行风控摘要；旧脚本若逐字比对输出请只对未启用账本使用。退出码/错误事件/`ack-error`/锁/一致性自检/前复权锚不变。
  - 默认 `config/risk_rules.json` 需要约 60 交易日的 index+breadth（含 `total`）历史；默认 run 的 120 自然日窗口已覆盖（约 80+ 交易日）；若 Task 8 把 `warmup_days`/`ma_window` 调到 >~80，`run_book` 会自动扩窗（`ceil(max(...)*1.7)+14` 自然日），需保证数据覆盖更早起点，否则按既有覆盖校验硬失败并写 error。
  - 真实冒烟若未做/数据不可得：不得用合成测试数字替代真实回测结论（本报告只给离线合成测试证据）。
- 晋级：`promote_book` 复制整个账本（含 `book.json["risk"]` 快照、state 风控字段、含 `shares` 的历史委托/成交），晋级门槛/`evaluate_promotion` 未改。本任务用 `status_book` 验证了部分卖后的 FIFO 评估（`closed_trades=2`）；未单独新增“风控账本 promote 全流程”用例（既有 legacy promote 测试全绿，复制路径不区分风控字段）。

## 6. 兼容性核对（逐项）

- 旧无 risk 的书/state：`book.json` 无 `risk`；`state.json` 恰 9 键；CSV 表头 7/6/6 列；`pending_order` 无 `shares`（除非调用方显式传新字段）；事件无 `risk_*` 字段；`run` 事件/`order_generated` 旧键集与旧值不变；`run_book`/noop 返回键集不变；旧 CLI 输出不变；CLI 子命令/参数集不变（仅 init 增可选 `--risk-config`）。既有 61 项 paper 测试与 902 项基线全绿。
- 旧 book.json 无 risk + 旧 state：不调用 `risk.py`，不需要 `breadth.total`。
- 旧 book.json 无 risk 但 state 带风控字段（例如人工移除 risk 快照降级）：`step_paper_day` 按未启用处理并输出 `risk_*` 全默认（None/None/0），下一次写盘回落 9 键；未在测试中单列（实现已按此处理）。
- 旧 state.json 无风控字段 + 新 book.json 有 risk 快照（存量升级）：`risk_level=None` 起评，风险逻辑正常，下一步写 3 个风控键；直接 step 测试（None→reduce）与 load 兼容测试覆盖；`run_book` 路径未单独用例但走同一 step。
- 风控 init 的 `state.json` 初始 `risk_level="insufficient"`：首日若 raw 为 normal 则无 trigger，直接 normal；首日若 raw 为 reduce/clear 则 `risk_trigger.from = "insufficient"`（按 Task 1 “insufficient 直接落位 raw”的状态机；测试 `test_run_book_flat_account...` 锁定 `from="insufficient"`）。旧 state（None）起评时 `from=None`。

## 7. 留给 Lead/Review 的裁定点 / 偏差 / 遗留

1. **`risk_block_buy` 语义（需求略含糊）**：本实现只在「无风控时本会生成买单」时写：空仓、`stage_path` 非空、`entry_all` 真、`latch is False`，且风险态为 `insufficient/reduce/clear`。若 `latch=True`（已由旧规则压住）或 `stage=None`/entry 假，则不写该事件（仍绝不买）。设计 §9.5 原文「买入被风控压制时…写 risk_block_buy（每日至多一次）」也可读成「风险态下只要 entry 全真就写」；如需后一种，改 `if would_buy:` 分支为独立判断即可（约 3 行 + 调 2 个用例期望）。
2. **latch 同日清除**：风险卖单在 `stage=None`/entry 不全真的触发日生成时，沿用旧版“生成委托后再按原规则清 latch”的次序，故当日置位后即刻被解除；恢复 normal 第一天若 entry 全真且空仓即可买。设计“latch 每日仍按原规则处理”允许此结论；若希望风险卖单生成的 latch 至少保留到次日，需要把风险置位移动到 latch 清除之后（会与旧版盘中止损同日清除行为不同）。
3. **reduce 目标遇到 owner 全退清仓**：目标严格固定在进入值；当风险期内被 owner/盘中止损清仓导致空仓时，收盘把 `risk_target_shares` 归 0（满足“若已空仓，目标为 0”），恢复 normal 时清 None；不会因余额变小重算目标。`reduce` + owner 全退且 `shares > target` 置 latch=True；`shares <= target` 时 owner 全退不置 latch（按“只有实际生成风控卖单（shares > target）才置位”）。
4. **`risk_trigger`/`risk_recover`/`risk_block_buy` 字段是本实现扩展的**：brief 只点名 `risk_trigger`（level、reasons、target、date）；本实现还带 `from/raw_level/metrics`，`risk_recover` 带 `from/to`，`risk_block_buy` 带 `risk_level/stage/reason`，`run` 带 6 个 `risk_*` 字段，`order_generated` 带 `risk_level` 等。若验收 schema 要求严格键集可精简（仅影响启用风控账本）。旧无风控事件键集未动。
5. **未做真实数据回测/真实冒烟**：按分工属 Task 8；本任务只做离线合成与临时账本，不写真实 `data/paper`、`data/derived`。
6. **未单独增加的覆盖**：`promote_book` 在风控账本上的完整 CLI 流程（复制逻辑与 legacy 共用，状态/快照字段会自动带过去）；`run_book` 从 `last_run_date=None` 的旧 state + 新 risk 快照升级路径（step 层 None→reduce 已测）；`equity.csv` 的风控列（明确不做）。
7. **无产品行为偏差**：除上述裁定点外按设计 §9.3–§9.6/§14.12 与 Task 1 §5 实现；`equity.csv` 表头保持不变是设计优先做法。
