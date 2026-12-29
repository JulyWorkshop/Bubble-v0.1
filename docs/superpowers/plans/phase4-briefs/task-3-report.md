# Task 3 报告：Stage 4 本地数据层（local_data）

- 日期：2026-12-21（Asia/Shanghai）
- 状态：**完成（独立复核 Needs fixes 已修复；离线测试全绿；真实本地数据只读冒烟通过）**
- 复核修订（2026-12-21 21:50 后）：
  1. **区间越界改为硬失败**：`start` 早于本地全市场日历覆盖起点或 `end` 晚于覆盖终点 → `ValueError` 点名请求区间与实际覆盖；不再静默缩短。覆盖内的非交易日仍允许并解析到区间内实际交易日；完全无交易日报错。已更新测试（原「部分重叠」测试改为越界报错，新增 start-before/end-after/both-outside 与覆盖内非交易日用例）并真实复核 RED→GREEN（临时关掉检查时 4 个新边界测试失败，恢复后全绿）。
  2. **首行 `prev_close` 保留数值**：Lead 裁定保留 `raw_prev_close[0] * cum[0]`，作为**对设计 §7.2 的已批准修订**（由 controller 更新 design/plan/ledger）；本实现/报告/测试按此口径固定，不称其为矛盾口径。新增逐行阈值+首根 bar 涨跌停 gating 测试（非 ST 9.7% / ST 5%，2 个参数化用例）。
- 复核修订后最终测试：**135 passed in 2.03s**。
- 拥有文件：
  - `bubble/stage4/local_data.py`（新增）
  - `tests/test_stage4_local_data.py`（新增）
  - `docs/superpowers/plans/phase4-briefs/task-3-report.md`（本文件）
- 未改旧模块/旧测试/设计/计划/ledger；未联网；未 `git init`/commit/push；工作区保持非 git。

> 关于 `bubble/stage4/__init__.py`：开始实现时包目录不存在，按 lead 授权创建了**空** `__init__.py` 以便导入；随后另一任务于 21:37:57 将其写为正式 package init（`__all__ = ()`）。我未再修改该文件。当前导入正常。

---

## 1. 交付 API（与 brief 精确一致）

```python
STOCK_DATA_DIR, DEFAULT_INDEX_PATH, DEFAULT_BREADTH_PATH, ETF_CACHE_DIR  # pathlib.Path，按仓库根解析

@dataclass
class LocalMarket:
    data_dir: Path
    codes: tuple[str, ...]
    calendar: pd.DatetimeIndex
    index: pd.DataFrame | None       # date, market_close；仅 require_index=True 时非 None
    breadth: pd.DataFrame | None     # date, up_count, limit_down_count；仅 require_breadth=True 时非 None
    def load_stock(self, code: str) -> pd.DataFrame

def normalize_code(value: str) -> str
def build_qfq_frame(raw: pd.DataFrame, *, code: str) -> pd.DataFrame
def limit_thresholds(code: str, dates: Sequence[pd.Timestamp] | np.ndarray, names: Sequence[str]) -> np.ndarray
def load_local_market(*, start: str, end: str, data_dir=STOCK_DATA_DIR, codes=None,
                      index_path=DEFAULT_INDEX_PATH, breadth_path=DEFAULT_BREADTH_PATH,
                      require_index: bool = False, require_breadth: bool = False) -> LocalMarket
def load_etf_frame(code: str, *, cache_dir=ETF_CACHE_DIR) -> pd.DataFrame
```

路径常量：

| 常量 | 值 |
|---|---|
| `STOCK_DATA_DIR` | `<repo>/stock data` |
| `DEFAULT_INDEX_PATH` | `<repo>/data/cache/index/sh000001.csv` |
| `DEFAULT_BREADTH_PATH` | `<repo>/data/derived/breadth.csv` |
| `ETF_CACHE_DIR` | `<repo>/data/cache/etf_bs` |

`LocalMarket.load_stock` 返回列（顺序固定）：
`date, open, high, low, close, prev_close, volume, amount, name, code, limit_threshold, delisting`。
`date` 为 `datetime64[ns]` 且升序唯一；`delisting` 为 bool；`amount` 缺失时为 NaN；`name` 为逐行原始名称。

`load_local_market` 返回的 `calendar` 为 `[start, end]` 内含端点的实际交易日（全市场并集）；`load_stock` 始终返回**全历史**（预热用，不受 `start/end` 截断），qfq 也锚定全历史最后一日。

---

## 2. qfq / 停牌 / prev_close 口径与决策

### 2.1 复权链

对按日期升序的全部**原始行**（含 `volume == 0` 行）：

- `factor[0] = 1`；`factor[t] = prev_close_raw[t] / close_raw[t-1]`（t ≥ 1）；
- `cum[last] = 1`；`cum[t] = Π_{u=t+1..last} factor[u]`（向后累乘）；
- `qfq_*[t] = raw_*[t] * cum[t]`（open/high/low/close）；最后一行 qfq == 原始价（末日锚定）；
- `prev_close_qfq[t] = raw_prev_close[t] * cum[t]`。

`prev_close_qfq` 的性质：t ≥ 1 时 `raw_prev_close[t] * cum[t] == raw_close[t-1] * cum[t-1] = qfq_close[t-1]`（浮点误差内），即「上一原始交易日的 qfq 收盘」。**首行**没有更早的 qfq 收盘，用 `raw_prev_close[0] * cum[0]` 作为 qfq 化的前收参考（原始首行前收为空时为 NaN）。真实本地数据所有首行前收均有效，因此真实 `load_stock` 首行 `prev_close` 非 NaN，可直接参与涨跌停比较（无需首行特殊 NaN 分支）。

- **Lead 裁定 / 已批准设计修订（首行 prev_close，独立复核 2026-12-21 确认）**：**保留数值** `raw_prev_close[0] * cum[0]`，不采用 `qfq_close.shift(1)` 的首行 NaN。理由：设计 §8.2 要求「prev_close 用 qfq 前一交易日 close」，本地首行原始 `前收盘价` 提供了前一交易日参考；它让 2010-01-04 及新股上市首日的首根 bar 也能按 `prev_close` 做涨跌停拦截，避免首行 NaN 被误当原始数据缺失或漏掉首日涨停保护。**该口径是对设计 §7.2 的已批准修订（由 controller 更新 design/plan/ledger）；本报告不再将其表述为矛盾/待定口径。** 与 `expr.py` 的分工：`expr.py` 仍把 `prev_close` 当作 lookback=1 的行情列，因此**条件表达式引用 `prev_close` 时第 0 行不 ready（维持既有 warmup 语义）**；但模拟器做涨跌停拦截时直接使用本层给出的数值 `prev_close`（首行即可用）。只有原始首行 `前收盘价` 为空时首行才是 NaN（真实数据扫描：首行前收缺失 0 个）。IPO 首日无涨跌幅未建模，高涨幅新股首日可能被保守拦截（见 §8）。
- **Ruling（停牌行参与复权链）**：先在全部原始行上算 factor/cum/prev_close，再丢弃 `volume == 0` 行。因此停牌期间若发生除权，下一可交易行的 `prev_close` 是停牌日对应的 qfq 前收参考（`raw_prev_close × cum`），而不是被丢弃后上一根可交易 bar 的收盘。无公司行动时两者相同。真实 5368 个文件扫描到 `volume == 0` 共 **0 行**，此路径主要由合成测试覆盖。
- **Ruling（全停牌）**：原始文件至少 1 行但全部 `volume == 0` 时，`build_qfq_frame`/`load_stock` 返回带完整列与 dtypes 的**空 DataFrame**（不抛错）；由模拟器跳过该股。理由：设计把 `volume==0` 定义为停牌而非数据损坏；真实数据未出现该情形。
- 因子仅接受有限正数（由校验后的 prev_close>0、close>0 保证；仍复核）；复权后价格非有限则硬失败。未设「因子极端值」阈值（设计要求未给；不凭空设限）。
- `prev_close` 的原始首行校验：允许空/`NaN`；若给出则必须有限且 > 0（0/负/非数字硬失败）。其余行必须有限 > 0。
- `amount` 可选：列缺失或单元格为空/`NaN`/`NA` 等缺失字面值时记为 NaN（允许）；非空值必须有限且 ≥ 0，非数字/负/Inf 硬失败。未用 0 填充缺失。
- 复权输出不四舍五入，保留 float64 全精度；不修改调用方 `raw`/原始文件（测试逐字节核对 CSV 未被改）。

### 2.2 原始股票 CSV 校验

- 编码：先严格 `utf-8-sig`，失败回退 `gb18030`（真实本地文件走 GB18030 分支）；`dtype=str, keep_default_na=False` 保留空串，由各列校验决定「允许缺失」或报错。
- 必需中文列：`股票代码, 股票名称, 交易日期, 开盘价, 最高价, 最低价, 收盘价, 前收盘价, 成交量`；`成交额` 可选；其余扩展列忽略，**不修改/不复制**文件。
- 校验：≥1 数据行（0 字节/仅表头硬失败）；日期可解析（`YYYY-MM-DD` 或 `YYYYMMDD`）、无重复、严格升序；OHLC 有限且 > 0；OHLC 关系（`high >= max(open, close, low)`、`low <= min(open, close)`，含 1e-9 相对容差）；成交量有限且 ≥ 0；前收盘价规则见 2.1；成交额规则见 2.1；`股票名称` 不能为空。
- 错误统一为 `ValueError`，消息形如：`股票 sh600000 数据第 3 行：收盘价（close）必须为有限正数，实际值 '0'`；文件级错误含代码/路径/原因。行号为**数据行 1 起**（CSV 文件行号 = 数据行 + 1）。
- **Ruling（`股票名称` 必需）**：设计 §8.1 写「股票名称（缺失可警告）」，但 ST/退市阈值必须逐行依赖名称；缺失名称若只警告会把 ST 静默当非 ST（错误放宽到 9.7%/20%）。本实现将缺列/空名称硬失败。代价：最简测试 fixture 也必须带名称列/值（Task 5 brief 已把名称列为必需列）。
- **Ruling（`股票代码` 列一致性）**：`股票代码` 列必须存在；空值容忍；非空值须能归一化且与文件名代码一致，否则点名行号报错（防止文件错配）。真实 5368 文件全部一致。
- **Ruling（日期格式）**：只接受 `YYYY-MM-DD` 与 `YYYYMMDD`（与设计 CLI 示例 `--start 20100104` 一致）；其他格式视为无法解析并点名值。真实本地为 ISO。
- **Ruling（`load_local_market` 不做全量逐行校验）**：装配市场时只读每只股票 `交易日期` 列构日历（5368 文件，冷启动约 22–30 秒），完整逐行校验延迟到 `load_stock`。因此「缺少除交易日期外的必需列」「重复/逆序日期」「坏 OHLC/量/前收」在 `load_stock` 时硬失败；「0 字节、缺交易日期列、日期无法解析」在读日历阶段即失败。`--codes` 子集时，未选中文件若只有读取日期列失败会被跳过（不阻塞子集调试），但其非法日期仍会使并集解析失败。
- 缺文件：`codes` 显式指定不存在的代码 → `load_local_market` 即 `ValueError`（`--codes` 之外的多余/缺失文件不影响）；隐式全市场由 glob 决定，`load_stock` 时再核路径。

---

## 3. 涨跌停阈值（`limit_thresholds`）

返回 `np.float64` 数组，长度与输入一致；空输入返回空数组；长度不一致/非法代码/无法解析的日期 → `ValueError`。

| 类别 | 判定 | 阈值 |
|---|---|---|
| 北交所 | 显式 `bj` 前缀，或 6 位代码首位 `4/8/9` | 30% |
| 科创板 | 6 位代码 `688` 开头（仅 688，未擅自扩到 689） | 20% |
| 创业板 | 6 位代码 `30` 开头（300/301/302…）；`date < 2020-08-24` → 9.7%，`>= 2020-08-24` → 20% | ST 行同板块阈值，不套 5% |
| 主板 | 其余 | 当行名称含 `ST`（不区分大小写，含 `*ST`）且不含 `退` → 5%；其余（含退市整理）→ 9.7% |
| 退市整理（名称含 `退`） | 按所属板块阈值；主板为 9.7%，不套 ST 5% | 不新买由 `delisting` 标志供模拟器执行 |

- 日期按自然日归一化后比较；`2020-08-24` 当天即 20%（测试覆盖 2020-08-21/24/25 与带时分秒的 Timestamp）。
- 名称逐行：同一代码行间名称变化，阈值逐行变化（测试 `浦发银行→ST浦发→*ST浦发`；`ST→正常→退市→ST退市`）。
- 边界约定沿用设计：买入 `close >= prev_close*(1+阈值)` 视为涨停不买；卖出 `close <= prev_close*(1-阈值)` 视为跌停不卖（由模拟器执行，阈值含边界）。
- `delisting` 单独由 `build_qfq_frame` 按名称含 `退` 生成；`limit_thresholds` 不返回该标志。

---

## 4. 日历 / 区间 / 指数 / 广度

### 4.1 日历与区间

- 日历 = `data_dir` 下**全部** `*.csv` 的 `交易日期` 并集（去重排序，`datetime64[ns]`）；即使 `codes` 只选子集也用全市场日历（`codes` 只决定 `market.codes` 可加载的股票集合）。测试：仅选晚上市的 `sz300059` 时，日历仍含它上市前的 2 天。
- `codes=None`：全部文件按文件名排序、代码归一化；`codes` 给定：归一化、保序、去重，空列表/单字符串报错。`codes` 仅省去显式选择；全市场日历仍需可读全部文件的日期列。
- `start`/`end`：接受 `YYYY-MM-DD`、`YYYYMMDD`、`date`/`Timestamp`；转为当日零点；含端点；`start > end` 报错；非法日期点名 `start`/`end` 与原值。
- **覆盖边界硬规则（设计 §6.1；独立复核修订）**：`start` 必须在本地全市场日历 `[full_calendar[0], full_calendar[-1]]` 内（`start >= 覆盖起点`）且 `end <= 覆盖终点`；**`start < 覆盖起点` 或 `end > 覆盖终点` → `ValueError`**，消息点名请求区间与实际覆盖（含 `start=…早于覆盖起点…` / `end=…晚于覆盖终点…`）。**不再把越界区间静默缩短**到覆盖内。默认 `2010-01-04 ~ 2025-03-31` 与真实覆盖首末一致，合法；非交易日边界（如覆盖内周末 2020-01-04）仍允许，稍后解析为区间内首/末实际交易日。
  - 例（本地数据 2020-01-02~01-08）：请求 `2019-12-30~2020-01-03` → 报错「请求区间 2019-12-30 ~ 2020-01-03 超出本地股票数据覆盖范围 2020-01-02 ~ 2020-01-08…start=2019-12-30 早于覆盖起点 2020-01-02」；请求 `2020-01-07~2020-01-10` → 报错（`end=2020-01-10 晚于覆盖终点 2020-01-08`）；请求 `2019-12-30~2020-01-10` → 同时点名 start/end。
  - 边界恰等于覆盖首/末（`2020-01-02~2020-01-08`）合法；覆盖内的非交易日（周末/节假日）允许，但若 `[start,end]` 内没有任何本地交易日（如覆盖内纯周末 `2020-01-04~2020-01-05`）→ `ValueError`（消息含请求区间与本地覆盖首末日期/日数）。
  - 不自动回退、不补数据；区间外日期不会被夹带。
- **Ruling（`--codes` 子集日历）**：子集模式日历仍用全市场并集，避免子集里没有股票交易的日期被漏掉；代价是仍需读全部文件日期列（性能见 §7）。

### 4.2 指数 `index`（仅 `require_index=True`）

- `False` 时完全不读取/不要求（`index_path` 不存在或损坏也不报错），`market.index is None`。
- `True` 时：文件必须存在；列要求 `date` + `close` 或 `market_close`（优先 `market_close`）；日期严格升序唯一；所有行收盘有限 > 0（即使日历外行也校验）；支持额外列（忽略）。
- 覆盖：`calendar` 每个日期必须在指数中；缺日 → `ValueError` 点名缺失数量与示例日期。区间外/日历外的额外指数行**允许并忽略**；返回恰 `date, market_close` 两列，按 `calendar` 对齐、float64。
- 不做自动回退（如回退 2014）或补取；缺 2010–2013 时直接硬失败。

### 4.3 广度 `breadth`（仅 `require_breadth=True`）

- `False` 时完全不读取/不要求（`breadth_path` 缺失/缺行/损坏都不影响），`market.breadth is None`。
- `True` 时：文件必须存在；必需列 `date, up_count, limit_down_count`（`total` 可缺、忽略、不返回）；日期严格升序唯一；两个计数字段必须非负整数（`1.5`/负数/NaN/Inf/非数字硬失败，点名行号与列名）。
- 交叉校验/覆盖：**请求区间内**广度日期集合必须与 `calendar` 完全一致：缺任一交易日 → 报错；出现日历中不存在的区间内日期 → 报错（「不一致/多出」）。区间外额外行忽略。返回 `date, up_count(y=int64), limit_down_count(y=int64)`，按 `calendar` 对齐。
- **Ruling（交叉校验范围）**：只对请求区间内做 exact set 交叉校验，而非全文件日期集合。理由：允许广度缓存覆盖更宽历史/未来而本次只跑子区间（真实 breadth 与股票均为 3700 日，全量时等价）；区间内多日/缺日均硬失败，保持设计「有差异 → 硬失败」的保护。代价：区间外日期差异不报错。
- 不重算旧固定阈值口径；`limit_down_count` 不含 ST 等近似由设计与模拟器报告披露，本层只做读取/对齐/校验。

---

## 5. ETF `load_etf_frame`

- 路径：`cache_dir / f"{normalize_code(code)}.csv"`（如 `518880`、`sh.518880` → `sh518880.csv`；`159915` → `sz159915.csv`）。
- 必需列仅 `date, close`；`open/high/low/volume/amount/prev_close` 可选：缺列或空/缺失字面值 → 该列 NaN。**真实四只 ETF 均含全部 8 列。**
- 返回列（顺序）：`date, open, high, low, close, volume, amount, prev_close`，`date` 为 `datetime64[ns]`；**不再复权**（原样保留 close/prev_close；测试用 `prev_close/close` 明显不等于 1 的数据确认未调整）；保留缓存全部行（不按 start/end 过滤，不做 `tradestatus` 过滤或 `volume==0` 丢弃；真实缓存 `tradestatus` 全为 1、量全 >0）。
- 校验：日期可解析、严格升序唯一；`close` 每行有限 > 0（0/负/NaN/Inf/非数字/空硬失败，点名行号）；存在的可选列非空值必须有限，OHLC/prev_close 须 > 0、volume/amount 须 ≥ 0；`open/high/low` 均非空的行校验 OHLC 关系；额外列（如 `tradestatus/source/snapshot_date`）忽略。
- **Ruling（可选列宽容）**：brief 只要求 ETF 校验 close/排序且任务 4 主要用 close；为兼容最小合成 fixture，仅 `date, close` 必需，其余缺失填 NaN。代价：若上游缓存漏了 `open/high/low` 不会在本层报错（但真实缓存齐全，冒烟通过）。
- **Ruling（ETF 排序）**：原始日期逆序/重复 → 硬失败（与股票一致），不静默排序；返回即升序。代价：若期望「读入后自动排序」，需调用方先保证缓存有序。

---

## 6. 测试证据（离线、`-W error`）

命令：

```powershell
& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error tests/test_stage4_local_data.py
```

结果（复核修订后最终复跑）：**135 passed in 2.03s**（exit 0；无 warning；仅 tmp_path 合成 CSV，无网络、不读真实 5368 文件）。

TDD 过程：先写测试 → 首跑因 `bubble.stage4.local_data` 不存在 `ModuleNotFoundError`（RED）→ 实现后首轮 127 passed / 2 failed（均为测试自身期望/辅助函数路径问题：多事件复权测试的除息参考价写错、嵌套 tmp 目录未建父目录）→ 修正测试期望/辅助后 129 passed → 增加紧凑日期用例后 130 passed。实现代码在测试通过后做了两处不改变语义的性能优化（日期快路径、按唯一取值校验股票代码、向量化 amount/name 校验），重跑全绿。独立复核修订轮：先把原「部分重叠」测试改为越界硬失败 + 新增 start-before/end-after/both-outside 测试，临时关闭覆盖边界检查确认 **4 failed / 1 passed**（RED：静默缩短/不报错），恢复检查后绿；另加首行数值 `prev_close` + 逐行阈值 gating 参数化 2 例，最终 135 passed。复核中真实冒烟脚本（全市场加载 + sh600000 + ETF 518880）复跑通过（30.1s；5368/3700/3700/3700；sh600000 3653 行；518880 2733 行）。

跨任务集成（截至复核时）：Task 4 的 `bubble/stage4/etf.py` 已使用本层 `load_etf_frame` / `ETF_CACHE_DIR` / `normalize_code`；其 `tests/test_stage4_etf.py` 在本层复核修订后运行 **45 passed in 1.06s**（只读集成验证，未改 Task 4 文件）。模拟器（Task 5）尚未落地，落地后应按 §9 的约束联调。

覆盖清单（均在本文件）：

- 常量路径；`normalize_code` 22 种合法写法（含 `sh.`、`600000.SH`、`bj`、`sz159915` 等）与 11 种非法输入。
- `limit_thresholds`：主板逐行 ST 5%/非 ST 9.7%；创业板 2020-08-21/24/25 边界与 ST 仍按板块；`退`/含 ST 的 `退` 按板块；688 恒 20%；`bj`/4/8/9 恒 30%；Timestamp/带时分秒；空输入、长度不一致、坏日期、坏代码。
- `build_qfq_frame`：无复权列/标志/`prev_close`；送股/拆股链（硬编码期望：`cum=[0.5,0.5,1,1,1]`、末日锚定、除权日收益连续）；多事件向后累乘（拆股 + 除息）；`volume==0` 丢弃但链在原始行上计算（停牌跨除权 prev_close=5.25）；全停牌空表；创业板逐行名称阈值；`amount` 缺失/部分 NaN；首行 prev_close 可空；**首行数值 `prev_close` + 逐行阈值 gating（非 ST 10.98≥10.0×1.097、ST 10.51≥10.0×1.05 首根 bar 可判涨停；略低不触发；后续行 prev_close=上一行 qfq close）**；所有必需列缺失；空 raw/坏代码；OHLC 非正/非有限/关系非法；成交量/前收/成交额非法；非数字文本；坏日期/重复/逆序/空名称；紧凑日期；原始 raw 不被修改；数值字符串与 Timestamp 输入等价。
- `LocalMarket.load_stock`/CSV：GB18030 25 列；UTF-8/UTF-8-SIG 回退；原始文件逐字节未改；各种代码别名；`codes` 子集日历仍全市场；窄区间仍返回全历史且 qfq 锚定全历史（区间结束后的拆股仍影响区间内价格）；缺 `成交额` 列；逐行 ST/退市阈值；零成交量丢弃与全停牌空表；首行前收空允许/0 拒绝；CSV 代码与文件名不一致拒绝；缺 8 种必需列、缺交易日期列、0 字节、仅表头、坏日期定位（含代码/值）、重复/逆序、11 种非法单元格值（含 OHLC 关系、负/NaN 量、坏首收/额）。
- `load_local_market`：日历/codes/默认 None 字段；`codes` 子集全市场日历与保序去重；周末边界、单日、含端点、紧凑格式；**start 早于覆盖 / end 晚于覆盖 / 两端都越界分别硬失败并点名请求区间与实际覆盖；边界恰等于覆盖首末合法；覆盖内周末/非交易日允许；覆盖内纯周末无交易日报错；整段在覆盖外按越界报错**；坏 start/end；空/不存在数据目录；直接构造 `LocalMarket`；`codes` 缺文件/空/单字符串/未知代码；指数对齐与子集；`market_close` 别名与额外日期忽略；指数缺文件/缺日/6 种坏 close；`require_index=False` 不读不要求；广度对齐、子集、无 total 列；广度缺日/区间内多日（2020-01-05 周日）/区间外额外行；`require_breadth=False` 不读不交叉校验；7 种非法计数；index+breadth 同时开启。
- ETF：规范化代码/已 qfq 不复权/真实风格额外列忽略/深市裸代码；最小列 + GB18030；缺文件/0 字节/缺 close/逆序/重复/坏日期；6 种非法 close；8 种非法可选列（volume/amount/prev_close/OHLC）。

---

## 7. 真实本地数据冒烟（只读；不写入 `stock data/` 等）

真实数据事实（全量扫描 5368 个 CSV，2026-12-21）：

- 文件数 **5368**（`sh` 2372、`sz` 2996；`bj`/4/8/9 开头为 **0** 个）；每文件 25 列、GB18030；总数据行 **12,188,913**。
- 日期范围 **2010-01-04 ~ 2025-03-31**；全部日期可解析、无重复、无逆序。
- 必需列无缺失；OHLC 非法 **0** 行、成交量非法 **0** 行、`volume==0` **0** 行、后续前收盘价非正/缺失 **0** 行、首行前收缺失 **0** 行；`成交额` 非法 **0** 行；`股票代码` 与文件名不一致 **0** 行。
- 因此真实数据中「停牌」体现为**缺行**（如 sh600000 仅 3653 行、sz300059 3586 行、sh688981 1141 行），不是 `volume==0`；数据层仍按设计支持 `volume==0` 丢弃（合成测试覆盖）。

真实装配冒烟（`load_local_market(start="2010-01-04", end="2025-03-31", require_index=True, require_breadth=True)`）：

- `codes` = 5368（`sh600000` … `sz302132`）；`calendar` = **3700** 日（2010-01-04 ~ 2025-03-31，`datetime64[ns]`）。
- `index` = 3700 行，`date, market_close`；首值 3243.76、末值 3335.7462；`close` 全部有限 >0。
- `breadth` = 3700 行，`date, up_count(int64), limit_down_count(int64)`；`up_count` 合计 5,947,134、`limit_down_count` 合计 75,552；区间内日期与日历完全一致。
- 冷启动耗时：最终实现复测约 **30.1s**（性能优化前 33.4s；含扫描全部日期列 + 读/校验指数与广度；纯日期列扫描约 22s）。
- 抽样 `load_stock`：sh600000 3653 行、sh600004 3697、sz000001 3630、sz000002 3545、sz300059 3586（2010-03-19 起）、sh688981 1141（2020-07-16 起，末阈值 0.20）；日期升序唯一、量全 >0；`load_stock` 单只约 17–37ms（全 5368 约 3 分钟，未做跨调用缓存；同进程重复调用会重读）。
- 真实 ETF：`510880/510300/511010/518880` 各 **2733** 行，2014-01-02 ~ 2025-03-31，8 列齐全，加载与 OHLC/数值校验通过。
- qfq 辅助核对：与 `data/cache/stock/` 的 22 个 baostock qfq 辅助文件（各约 378–402 行，2023–2025）按末日归一化比较 close 形状：**22/22 有重叠**；最大相对偏差中位数 **5.3e-7**、最差 **2.0e-6**（sz002594）。仅辅助冒烟，不是设计要求的主验收（≥20 只跨板块/年份、2010–2025 vs baostock、目标 ≤1e-4；本轮未联网/未补取参考，Task 3 不宣称完成该验收）。

---

## 8. 已知限制 / 需下游披露

1. **ST/退市识别**：本地无官方历史 ST 清单，仅逐行 `股票名称` 字符串（含 `ST`/`*ST`、含 `退`）；名称缺失已硬失败。名称变更/简称误差仍可能存在；不按末日名称反推。
2. **涨跌停为近似制度**：创业板 2020-08-24 切换、ST 5%、688 20%、北交所 30%、退市整理按板块；未建模 IPO 首日无涨跌幅、盘中临停、异常波动、B 股/其他板块特例、`689` 等。首行 prev_close 用原始前收 × cum，可能把高涨幅 IPO 首日当涨停（保守）。
3. **qfq 为本地 prev_close 链式近似**：未单独建模现金分红；末日锚定 2025-03-31；复权链包含停牌行（见 2.1）。辅助 cache 比对仅 22 只 2023–2025 样本，非 baostock 全样本验收。
4. **广度旧口径**：`breadth.csv` 只读、不重算；`limit_down_count` 按旧固定阈值且不含 ST；若 stage 引用，报告须提示近似（设计 §8.3/§14.1）。
5. **日历并集口径**：日历取全部原始文件出现过的日期（即使某日所有股票 `volume==0` 也会保留；真实数据无此情况）；股票自身缺行为停牌，不要求每只股票覆盖所有日历日。`--codes` 子集仍用全市场日历。
6. **区间边界覆盖（复核修订）**：`start`/`end` 必须落在本地全市场日历覆盖 `[first, last]` 内（含边界）；`start` 早于覆盖起点或 `end` 晚于覆盖终点直接 `ValueError`（消息点名请求区间与实际覆盖），不再静默缩短。覆盖内的非交易日（周末/节假日）仍允许并解析为区间内首/末实际交易日；覆盖内区间若无任何交易日报错；`start > end` 报错。自定义 `--start/--end` 若超出实际覆盖需由调用方调整；默认 `20100104~20250331` 合法。调用方报告应展示实际 `calendar[0]/calendar[-1]`。
7. **无缓存/无网络**：`load_local_market` 每次都扫全部文件日期列（约 22–30s）；`load_stock` 每次重读该股 CSV（约 17–37ms/只）；不自动补数据、不回退 2014、不写缓存；`load_etf_frame` 不做区间过滤、不判断 ETF 缓存是否覆盖请求区间。
8. **ETF 可选列宽容**：仅 `date, close` 必需；其余列缺失填 NaN；真实缓存齐全。ETF 不做 `tradestatus`/`volume==0` 过滤（真实缓存无停牌行）。
9. **错误类型**：全部校验/缺失/参数错误使用 `ValueError`（消息中文、含代码/行/原因）；未定义自定义异常类（接口未要求），调用方按 `ValueError` 捕获即可。
10. **数据规模/耗时**：真实全市场模拟将是主要耗时；本层单只加载约 35ms、`--codes` 子集并不缩短日历扫描。若后续性能验收吃紧，可考虑在模拟器侧按需分段预读/缓存或给日期并集加内存缓存（本轮未加，避免缓存失效复杂度）。

---

## 9. 给下游（ETF / 模拟器 / 报告）的接口提示

- 模拟器：`market = load_local_market(..., require_index=..., require_breadth=...)`；对 `market.codes` 逐只 `market.load_stock(code)` 取全历史；`calendar` 只用于区间内逐日循环；`load_stock` 的 `limit_threshold`/`delisting` 可直接用；**首行 `prev_close` 为数值**（Lead 已批准修订设计 §7.2），首根 bar 即可用于涨跌停拦截；`volume==0` 行已被数据层剔除，若返回空表请跳过该股（不新买/无 bar）。
- **自定义 start/end 必须位于本地股票日历覆盖内**：`load_local_market` 对 `start < 覆盖起点` 或 `end > 覆盖终点` 抛 `ValueError`（点名请求与实际覆盖），不会静默截断；默认 `20100104~20250331` 合法。覆盖内非交易日仍可作边界，会解析到区间内实际交易日；若区间内无任何交易日报错。
- **`expr.py` 与数据层分工**：`prev_close` 在表达式里仍是 lookback=1 的列，条件引用 `prev_close` 时第 0 行不 ready（warmup 语义不变）；模拟器做交易拦截则直接用数值 `prev_close` 比较，不要因「表达式首行不 ready」把首行 prev_close 当 NaN 或缺失。逐行阈值来自当行名称（ST 5%/非 ST 9.7%，创业板 2020-08-24 起 20%）。
- 表达式/模拟器引用 `market_close` 时才设 `require_index=True`；引用 `up_count/limit_down_count` 时才设 `require_breadth=True`；否则不要读取/要求对应文件。
- 模拟器需自行按 `close >= prev_close*(1+limit_threshold)` / `<= prev_close*(1-limit_threshold)` 与 `delisting` 执行交易拦截（本层只提供阈值与标志）。
- ETF：`frame = load_etf_frame(code)` 返回已 qfq 全量 8 列；按 `start/end` 自行过滤并做缓存覆盖校验（本层不截断、不判断是否覆盖请求区间）。
- `bubble/stage4/__init__.py` 当前为另一任务的正式 package init（不导入业务子模块）；`from bubble.stage4.local_data import ...` 正常。
