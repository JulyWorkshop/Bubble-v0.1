# Task 2 报告（独立审核 fix round 1）：ETF baostock 数据适配 / 缓存 + 现金收益（`bubble/fund_data.py`）

- **状态**：完成（Task 2 实现 + 独立审核 fix round 1 的 3 个 Important 与 minor 全部处理）；共享任务 `task-5` 已 reopen → claim → 再次 complete。
- **日期**：2026-12-21。
- **范围**：只改 `bubble/fund_data.py`、`tests/test_fund_data.py`、本报告。未改 `bubble/sources.py`、既有测试、plan/design/ledger 或其他任务文件；未安装依赖；未 `git init/commit`；未派生子代理。
- **基线**：改动前全量 `902 passed in 19.41s`（`-q -W error -p no:cacheprovider`）。
- **最终证据（fix round 1 后）**：`tests/test_fund_data.py` → **144 passed in 2.22s**；原有 20 个测试文件 + 本任务测试 → **1046 passed in 16.82s**（902 + 144，既有测试零改动、零回归）；全量（含并行任务） → **1544 passed in 18.14s**。真实 baostock 冒烟修复后 **4/4 只 ETF 全历史成功**（各 2733 行，见 §7）。

## Fix round 1 对照（审核发现 → 修复 → 验证）

| 审核项 | 修复 | 验证测试 |
|---|---|---|
| **1 Important：分页失败被吞 / 无重试** | 新增 `_result_page_size` 与 `_check_pagination_complete`；`_query_once` 读完行、logout 后、构 DataFrame 前显式检查：(a) 循环结束 `result.error_code` 仍须为 `"0"`（非 0 → 分页/查询失败）；(b) `result.data` 末页仍是满页（`len(data) == per_page_count`，默认 2000）却已停止翻页 → 分页未完成/静默截断（真实 baostock 正常终止时末页 < 2000，或下一页空页已把 `data` 清空）；(c) 返回行最大日期早于 `end - 7 天` → 未覆盖终点/疑似截断（无分页元数据的 fake 也能兜住）。三者抛 `RuntimeError` → `_query_with_retries` 有界重试；最终仍 `ValueError`（点名代码/区间/来源）；截断结果绝不落缓存；行内容校验仍不重试。 | 新增 `_PaginatedResultSet` / `_FakePaginatedBaoStock`（模拟 2000 行/页语义、第 2 页首次失败、`silent` 时 `error_code` 保持 `"0"`）与 `_FakeBaoStock(truncate_queries=N)`；7 个新分页测试 + 终点覆盖不足测试更新（共 8 个相关用例，§8）。 |
| **2 Important：7 天容差使差一天旧缓存命中** | 删除 `_covers`（缓存不再用 `validate_coverage` 容差）；新增 `_cache_exactly_covers`：`min(date) <= start` 且 `max(date) >= end`（整文件与裁剪后都要求）。缓存命中不使用 7 天容差；新抓取仍保留 `validate_coverage` 的 7 天容差。报告 §4/§9 明确：Task 4/8 必须把 `start`/`end` 归一化为**实际交易日**（指数日历首/末交易日）；中间缺行/停牌/目标日存在性仍是 Task 4 指数日历校验职责。 | 1 天更晚终点、1 天更早起点、旧缓存+网络失败、非交易日端点重抓、端点齐全但中间缺行仍命中（记录边界）——5 个新测试（§8）。 |
| **3 Important：现金收益覆盖交接不安全** | `CashYield.annual_yield_on` 的 file 来源改为**按自然日精确匹配**：`day` 归一化后必须在 `annual_yields` 中，否则 `ValueError`（不沿用旧值/不前向填充/不外推）；`fallback` 来源仍恒返回回退值。`load_cash_yield` 仍不要求覆盖（只加载）。报告 §6.2/§9 改为：Task 4 必须对**每个处理/计息日**调用 `annual_yield_on`（或 `day in annual_yields`）；任一天缺失 → 整体回退 `fallback_annual_yield` 并标 `cash_yield_source="fallback"`，不得把稀疏文件标成真实。 | 更新 annual 精确查询/直接构造测试；新增稀疏文件（两天跨十年）缺口检测与 `Task 4` 式逐日收集缺失测试（§8）。 |
| Minor：缓存写失败裸 `OSError` | `fetch` 中 `_write_cache` 捕获 `OSError` → `_fetch_error`（含代码/请求区间/来源/路径与 `__cause__`）。 | `test_cache_write_failure_is_wrapped_as_value_error`（cache_dir 被普通文件占用）。 |
| Minor：未用 `_CASH_YIELD_COLUMNS` | 删除。 | — |
| Minor：报告 `__all__` 漏项 | 报告 §2 已补 `DEFAULT_FALLBACK_ANNUAL_YIELD`（模块 `__all__` 本来已含）；模块 `__all__` 与报告现一致。 | `test_module_constants_match_contract` 等。 |
| Minor（可选）：不可变映射 | 未改：`annual_yields` 仍为普通 `dict`（frozen dataclass + `__post_init__` 规范化/排序/校验；按只读约定使用）。属可选项，权衡 pickle/消费方便利后保持现状并记录。 | — |

---

## 1. 交付文件

| 文件 | 说明 |
|---|---|
| `bubble/fund_data.py` | 新增。ETF 前复权 baostock 取数/校验/缓存 + `CashYield`/`load_cash_yield`。约 900 行（含较详细模块 docstring）。 |
| `tests/test_fund_data.py` | 新增。144 项离线测试（含参数化），fake baostock + `tmp_path`；不联网、不写真实 `data/cache/etf_bs`、不写 `data/derived/cash_yield.csv`。 |
| `docs/superpowers/plans/phase3-briefs/task-2-report.md` | 本报告（fix round 1 更新版）。 |

未触碰：`bubble/sources.py`、旧 `data/cache/etf`、`data/portfolio`、`data/paper`、`data/derived`、`config/`、其他任务文件。测试与真实冒烟（`cache_dir=None`）后确认 `data/cache/etf_bs` 与 `data/derived/cash_yield.csv` **均未由本任务创建**。

---

## 2. 精确公开 API

```python
from bubble import fund_data

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ETF_CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "etf_bs"
DEFAULT_CASH_YIELD_PATH = PROJECT_ROOT / "data" / "derived" / "cash_yield.csv"  # 额外导出，便于 Task 4/测试定位
ETF_COLUMNS = (
    "date", "open", "high", "low", "close", "prev_close",
    "volume", "amount", "tradestatus", "source", "snapshot_date",
)

RETRIES = 3                         # 每个 baostock 调用最多尝试次数（含首次）
RETRY_DELAY_SECONDS = 0.5           # 第 n 次失败后等待 0.5*n 秒（0.5、1.0）
SOCKET_TIMEOUT_SECONDS = 30.0       # 每次尝试期间临时 socket 默认超时（秒）
DEFAULT_FALLBACK_ANNUAL_YIELD = 0.015

def fetch_etf_qfq_baostock(
    code: str,
    start: str | pd.Timestamp,
    end: str | pd.Timestamp,
    *,
    cache_dir: str | Path | None = DEFAULT_ETF_CACHE_DIR,
    refresh: bool = False,
) -> pd.DataFrame: ...

@dataclass(frozen=True)
class CashYield:
    source: str                                      # "file" | "fallback"
    annual_yields: Mapping[pd.Timestamp, float]      # 归一化午夜 Timestamp，升序；fallback 时 {}
    fallback_annual_yield: float
    def annual_yield_on(self, day: pd.Timestamp) -> float: ...

def load_cash_yield(
    path: str | Path | None = None,
    *,
    fallback_annual_yield: float = DEFAULT_FALLBACK_ANNUAL_YIELD,
) -> CashYield: ...
```

`__all__` = `["PROJECT_ROOT", "DEFAULT_ETF_CACHE_DIR", "DEFAULT_CASH_YIELD_PATH", "ETF_COLUMNS", "RETRIES", "RETRY_DELAY_SECONDS", "SOCKET_TIMEOUT_SECONDS", "DEFAULT_FALLBACK_ANNUAL_YIELD", "CashYield", "fetch_etf_qfq_baostock", "load_cash_yield"]`。

可 monkeypatch 的私有钩子（测试/调优用；本轮未新增公开 API，分页检查为私有函数）：

- `fund_data._load_baostock()`：惰性 `import baostock`；注入 fake 的唯一入口。
- `fund_data._today()`：返回 `datetime.date`，决定新抓取的 `snapshot_date`（默认 `date.today()`）。
- `fund_data._sleep(seconds)`：重试退避；测试可替换为记录函数。
- 常量 `fund_data.RETRIES`、`fund_data.SOCKET_TIMEOUT_SECONDS`、`fund_data.DEFAULT_CASH_YIELD_PATH` 可在测试/真实运行前覆盖。

未改 `bubble/sources.py`；旧 `fetch_daily(..., asset="etf")` 语义（只 akshare、`source="baostock"` 报不支持）原样保留。

---

## 3. `fetch_etf_qfq_baostock` 契约

### 3.1 数据来源与查询参数

对 baostock 的调用逐字为（fake 断言了完整 kwargs）：

```python
bs.query_history_k_data_plus(
    code="sh.510300",                     # sources.normalize_code(code) 的 baostock 代码
    fields="date,open,high,low,close,preclose,volume,amount,tradestatus",
    start_date="2024-01-02",              # 请求端点（ISO）
    end_date="2024-01-05",
    frequency="d",
    adjustflag="2",                       # 前复权（qfq）
)
```

- 代码归一化直接复用 `bubble.sources.normalize_code`：`510300` / `sh510300` / `sh.510300` / `SH510300` → `sh.510300`；`159915` → `sz.159915`。非法代码抛 `ValueError`（不会触网）。
- 结果按**列名**取值（`raw["open"]` 等），不依赖结果集字段位置；结果集乱序/含多余列（如 `code`）也能正确映射（有专门测试）。
- `start`/`end` 接受 `pd.Timestamp`、`datetime.date/datetime`、`YYYY-MM-DD`、`YYYYMMDD`；归一化为午夜并校验 `start <= end`；错误信息含代码与 `来源 baostock`。
- 不读取 qfq `adjustflag` 列、不重算复权；qfq 锚点漂移由 Task 4 按其规则（>1e-6 硬失败）另检。

### 3.2 输出列 / dtype / 语义（`ETF_COLUMNS`，11 列，顺序固定）

| 列 | dtype | 语义 |
|---|---|---|
| `date` | `datetime64[ns]`，午夜 | 交易日；升序；唯一（重复→硬失败，不去重）；索引为 `RangeIndex` |
| `open` `high` `low` `close` | `float64` | baostock qfq **原值**，不取整、不平移、不由 close 反推；每行必须有限且严格 > 0（停牌行也须 > 0） |
| `prev_close` | `float64` | **直接取 `preclose`**（首行也是当日 preclose，不是 `close.shift(1)`）；若某行 preclose 为空 → **保留 NaN**，不补前收、不补 0（消费方按需硬失败，见 §9） |
| `volume` | `float64` | 空串/空白/缺失 → `0.0`（停牌）；其余须有限且 >= 0；输出中不会因空 volume 出现 NaN |
| `amount` | `float64` | 数值；有限且 >= 0；**缺失允许保留 NaN**（不静默当 0）；本模块不要求 amount 非空 |
| `tradestatus` | `int64` | 仅 `0`/`1`（接受 `"0"`、`"1"`、`"1.0"`、带空白）；其他值/空/NaN → 硬失败 |
| `source` | `object`（值恒 `"baostock"`） | 单一来源；不拼源 |
| `snapshot_date` | `datetime64[ns]`，午夜 | 新抓取= `_today()`；缓存命中/子区间切片保留缓存里的原快照日 |

**没有** `is_st` / `adjust_available` 列（按 brief 的 `ETF_COLUMNS` 精确 11 列；与 spec §11.1 括号里 “`is_st=False` 等” 的差异见 §10）。Task 4 的 `DayData.bars` 所需 `open/high/low/close/prev_close/volume/tradestatus` 全部具备。

### 3.3 校验与失败（全部 `ValueError`，不写缓存、不返回部分结果）

校验顺序：原始列齐全 → 日期解析/唯一/排序 → OHLC 有限正数 → `prev_close` 有限正数或 NaN → `volume` 有限 >= 0 → `amount` 有限 >= 0 或 NaN → `tradestatus` 0/1 → `snapshot_date` 非空 → 覆盖校验 → 按区间裁剪 → 再校验裁剪结果。

- 覆盖：新抓取复用 `bubble.data.validate_coverage`（**7 个自然日容差**，与 `sources.py` 一致）；首/末交易日落在容差内可接受（如请求 `2024-01-01 ~ 2024-01-07`、实际 `01-02 ~ 01-05`）；超出容差、或裁剪后为空 → 硬失败，绝不静默缩短。
- **终点覆盖不足现在会先重试**：返回最大日期早于 `end - 7 天` 时，`_query_once` 视作“疑似分页未完成/数据截断”抛 `RuntimeError` → 有界重试；最终仍以 `ValueError` 报告（消息含“未覆盖请求终点/疑似分页未完成/数据截断”与代码/区间/来源）。这是为防 2000 行分页截断而有意做的语义调整。
- 起点过晚（数据首日晚于 start 超过 7 天）、两端都在但请求区间内无行：仍属数据问题，**不重试**，直接 `ValueError`。
- 行内容错误（重复日期、非法 OHLC/volume/amount/tradestatus、缺原始列、非法日期）**不重试**（只查询一次）。
- 原始列缺失消息示例：`baostock 返回缺少列：['tradestatus']`；重复日期：`date 列存在重复日期：['2024-01-03']`；OHLC：`OHLC 校验失败：close 必须为有限正数（> 0），非法日期：['2024-01-03']`。
- 统一包装后的 fetch/数据错误格式（测试断言代码 + 区间 + 来源）：

  ```
  ETF 前复权日线获取失败（代码 sh.510300，请求区间 2024-01-02 ~ 2024-01-31，来源 baostock）：数据校验失败：数据覆盖校验失败：数据未覆盖请求区间：...
  ```

- 请求参数错误（不触网）：`ETF 日线请求区间非法（代码 sh.510300，来源 baostock）：起点 2024-01-05 晚于终点 2024-01-02`；非法代码：`ETF 前复权日线获取失败（代码 'bad'，来源 baostock）：非法证券代码：...`。
- 传输/服务类失败（loader/import 异常、登录失败、查询/翻页 error_code != "0"、空结果、分页未完成/截断、返回结构非法）消息形如 `ETF 前复权日线获取失败（...）：baostock 重试 3 次均失败（第 1 次：...；第 2 次：...；第 3 次：...）`，原始异常保留为 `__cause__`。

---

## 4. 缓存行为（fix round 1 起：精确端点）

- **路径**：`<cache_dir>/<exchange><digits>.csv`，默认 `<PROJECT_ROOT>/data/cache/etf_bs/sh510300.csv`；与旧 akshare 的 `data/cache/etf/sh510300.csv` 完全隔离，不混用。
- **列**：写入/读取均为 `ETF_COLUMNS` 顺序、UTF-8 CSV、`index=False`。
- **命中条件（全部满足）**：文件存在；11 列齐全；所有行 `source == "baostock"`；内容通过与在线抓取相同的严格校验（日期唯一/OHLC 正数/volume/amount/tradestatus）；**精确覆盖请求端点**——`min(date) <= start` 且 `max(date) >= end`（整文件与按请求区间裁剪后都要求；`_cache_exactly_covers`）。命中后**按请求区间裁剪返回**（含端点、重置索引），保留缓存中的 `snapshot_date`，不调用 `_load_baostock`、不触发任何 socket 设置。
- **缓存命中不使用 7 天容差**（本轮修复）：缓存只到 `T`、请求到 `T+1`（哪怕只差 1 天）→ 未命中 → 重抓；缓存从 `T` 开始、请求从 `T-1` 开始 → 未命中 → 重抓。否则每日运行会漏掉最新一天或最早一天。
- **端点必须是实际交易日**：若 `start`/`end` 是非交易日，新抓取仍可在 7 天容差内成功并缓存（如 `2024-01-01 ~ 2024-01-07` 返回并缓存 `01-02 ~ 01-05`），但同样请求再次调用时因缓存 `min=01-02 > start=01-01` 不满足精确端点而**不会命中**、会重抓。**Task 4/8 必须把端点归一化为指数日历的首/末交易日**（§9 有示例）。
- **中间缺行不在缓存命中判定内**：端点齐全但中间缺行（如只有 `01-02` 与 `01-05`）仍会命中（测试固定该行为）；缺失 ETF 行/停牌行/目标日是否存在由 Task 4 的指数日历校验负责（硬失败，不依赖本模块）。
- **未命中**：不存在 / 缺列 / 损坏（非数值、重复日期、非法 tradestatus、负 volume 等）/ `source` 非 baostock（整列或部分行）/ 端点未覆盖 → 一律视为无缓存 → 走 baostock 重抓 → 覆盖写整个缓存文件。**不**把旧缓存或其它源的行拼入结果。
- **`refresh=True`**：跳过读缓存，直接重抓并覆盖写；`snapshot_date` 更新为当天。
- **`cache_dir=None`**：不读不写缓存（即使真实默认缓存存在也忽略）；不创建任何目录/文件。
- **重要：缓存不合并分段**。一次调用写入的内容 = 本次请求区间裁剪后的结果；随后用更短子区间调用会命中并只读不重写（保留整段缓存），但用**不同/更宽区间**调用而未覆盖时会重抓**该次请求区间**并覆盖文件（旧区间被替换）。因此 Task 4 的每日 `run` 建议每次以 `[index_start, target_trading_day]` 取数（缓存覆盖整段 → 后续 run 命中），不要用逐日小区间反复调用后指望缓存累计整段（见 §9）。
- 缓存损坏且网络失败：先按未命中重试网络，最终抛带代码/区间/来源/原始网络原因的 `ValueError`（测试覆盖）。
- **缓存写入失败（本轮修复）**：`_write_cache` 的 `OSError`（如 cache_dir 被普通文件占用）包装为点名代码/请求区间/来源（及路径）的 `ValueError`，`__cause__` 为原 `OSError`；不返回未缓存成功的半成品。

---

## 5. 网络、分页、重试与超时（fix round 1 重点）

- 每次尝试：`bs.login()` → 校验 `error_code == "0"` → `query_history_k_data_plus(...)` → 校验 `error_code == "0"` → `next()/get_row_data()` 逐行 → **分页完整性检查** → 无论成功/失败都在 `finally` 中 `bs.logout()`（logout 异常被吞掉，不掩盖结果或原异常）→ 空结果抛 `RuntimeError`。
- **baostock 分页语义与风险**：baostock `ResultData` 每页 2000 行（`BAOSTOCK_PER_PAGE_COUNT`）；`next()` 在当前页耗尽且满 2000 行时自动请求下一页。翻页失败时它**可能只返回 `False` 而不抛异常**，发送/接收失败或页码异常时 `error_code` 甚至仍为 `"0"`（静默截断）；若翻页返回非 0 错误码，则 `next()` 也是 False 但 `error_code/error_msg` 已更新。`2733` 行全历史必跨页（2000 + 733），旧实现只会在返回 2000 行后静默截断，或最终以覆盖不足 `ValueError` 零重试失败。
- **`_check_pagination_complete`（本轮新增）**：读完行、logout 后、构 DataFrame 前检查：
  1. `result.error_code`（循环结束后）必须仍为 `"0"`；非 0 → `RuntimeError`（消息含 `baostock 分页查询失败`、error_code/error_msg、代码、区间）。
  2. `result.data` 末页仍是满页（`len(data) == per_page_count`，`per_page_count` 取自结果集，缺省/非法回退 2000）却已停止翻页 → `RuntimeError`（`baostock 分页未完成`、`疑似后续页失败/静默截断`、已收到行数）。真实 baostock 正常终止时末页 < 2000，或下一页空页已把 `data` 清空；`len(data) > page_count` 的“服务端不翻页”情形不误报。
  3. 返回行最大日期早于 `end - 7 天`（`data.COVERAGE_TOLERANCE_DAYS`）→ `RuntimeError`（`返回数据未覆盖请求终点`、`疑似分页未完成/数据截断`、末日/容差边界/已收到行数）。这项兜底不依赖结果集有 `data/per_page_count` 元数据（对较弱的 fake 也生效）。
  以上均属可重试的传输/服务类问题；**截断数据绝不进入缓存**。行内容校验失败仍不重试。
- 重试：`RETRIES = 3`（含首次）；失败后 `_sleep(0.5)`、`_sleep(1.0)`；每次尝试都重新 `login()` 并在 `finally` 中 `logout()`。首次分页失败、重试成功即返回完整数据（测试：第 1 次只拿 2 行，第 2 次拿全 6 行）。**持续分页失败** → 有界重试后 `ValueError`（含最终页错误或截断原因）；不写缓存。
- 超时：baostock 0.9.40 的 `query_history_k_data_plus` 无 timeout 参数、内部未设 socket 超时；因此每次尝试用 `_socket_timeout(30.0)` 临时 `socket.setdefaulttimeout(30.0)`，`finally` 恢复原值（成功与失败路径都有测试）。**注意**：这是进程级全局设置，不适合多线程并发取数；本模块、Task 4/8 的 CLI/回测按顺序取数即可。
- 真实网络实测（§7）：默认 `RETRIES=3` + `SOCKET_TIMEOUT_SECONDS=30` 在服务器偶发繁忙时仍取到全历史 4 只 ETF；单次尝试（`RETRIES=1`）会失败。**不要为提速把真实运行改成 `RETRIES=1`**；单元测试可临时 `RETRIES=1` 或 patch `_sleep`。
- 测试离线方式（Task 4 照此）：`monkeypatch.setattr(fund_data, "_load_baostock", lambda: fake_bs)`；需要固定快照日就再 patch `fund_data._today`；需要不等待就 patch `fund_data._sleep`；快速失败可临时 `monkeypatch.setattr(fund_data, "RETRIES", 1)`。**不要** patch `bubble.sources._load_baostock` 来拦 `fund_data` 的调用（两者独立）。

---

## 6. 现金收益 `CashYield` / `load_cash_yield`（fix round 1：严格精确日期）

### 6.1 文件格式与加载

- `path=None` → 调用时读取 `fund_data.DEFAULT_CASH_YIELD_PATH`（`data/derived/cash_yield.csv`；可 monkeypatch 该常量）。
- 支持列：`date,annual_yield` 或 `date,daily_yield`；两者都有时**优先 `annual_yield`**；多余列忽略。收益率为**小数**（`0.015` = 1.5%，不做百分数换算）。
- `daily_yield`（日收益小数）→ `annual = (1 + daily_yield) ** 365 - 1`，使消费方 `(1 + annual) ** (Δdays/365) - 1` 与原日收益复利口径一致（`(1+y)^(1/365)-1 == daily` 有测试）。
- 日期可解析（`YYYY-MM-DD`、`YYYYMMDD`、`2024-01-02 00:00:00`、数字型 `20240102` 等），归一化为午夜 `datetime64[ns]` / `pd.Timestamp`；行顺序任意会按日期升序输出；同日重复（含 `2024-01-02` 与 `2024-01-02 00:00:00`）→ `ValueError`。
- 收益率须有限且 >= 0；`0.0` 合法；空白/`nan`/`inf`/负数/非数值 → `ValueError`；`daily_yield` 年化溢出（如 `1e10`）→ `ValueError`。
- **回退**：文件不存在、0 字节、仅空白、仅空白+BOM、只有表头无数据行 → `CashYield(source="fallback", annual_yields={}, fallback_annual_yield=fallback)`。文件存在但目录/权限/编码/解析/缺列/坏日期/坏数值 → `ValueError`（消息含 `cash_yield` 与路径），**不静默降级为 fallback**。
- `fallback_annual_yield` 默认 `0.015`，须有限且 >= 0（负/NaN/inf → `ValueError`）；文件来源也保留该值（供消费方覆盖不足时自行回退并标注）。
- **不要求覆盖任何区间**；`load_cash_yield` 不接收区间参数。覆盖由消费方校验（见 §6.2/§9）。
- `annual_yields` 是普通 `dict`（升序、键为午夜 Timestamp、值为 float）；`CashYield` frozen，但该 dict 技术上可变——消费方按只读使用。`__post_init__` 会规范化/校验直接构造时传入的映射（键归一化、排序、去重、值有限 >= 0）与 `fallback_annual_yield`。

### 6.2 `annual_yield_on(day)` 语义（fix round 1：不再 as-of）

- `source == "fallback"`：恒返回 `fallback_annual_yield`（任意日期，含 1990/2099/周末）。
- `source == "file"`：**按自然日精确匹配**——`day`（`pd.Timestamp` / 日期字符串 / `date` / 紧凑数字日期，归一化到午夜）必须在 `annual_yields` 中，否则抛 `ValueError`（消息含缺失日期、文件记录范围/条数、`不得沿用旧值…改用 fallback 并标注`）。**不沿用更早的记录、不前向填充、不外推**；`day` 带时间但同日（如 `2024-01-04 15:00:00`）仍归一化为 `2024-01-04` 命中。
- 稀疏文件（例如只有 `2015-01-05` 与 `2025-03-31` 两行）：`load_cash_yield` 仍成功（`source="file"`、两天的值可查），但其余任何日期的 `annual_yield_on` 都抛 `ValueError`。**不能用 `min(keys)/max(keys)` 判定“覆盖十年”**——那正是审核指出的不安全交接。
- **Task 4 覆盖交接（必须逐日）**：对每个处理/计息日（即每个将用于计息的实际日期；若按“前一日利率”计息，就把那些前一日也纳入）调用 `annual_yield_on(day)`（或检查 `day in cy.annual_yields`）。**只要有一天缺失，就整体回退到 `fallback_annual_yield` 并标注 `cash_yield_source="fallback"`**（或按 Task 4 设计硬失败），不得把稀疏/不连续文件标成真实 `"file"`。示意：

```python
cy = fund_data.load_cash_yield(path, fallback_annual_yield=config.cash_fallback_annual_yield)
accrual_days = [...]  # 每个要取利率的自然日：与 Task 4 实际传给 annual_yield_on 的日期一致
use_file = cy.source == "file"
if use_file:
    try:
        for day in accrual_days:
            cy.annual_yield_on(day)          # 任一天缺失 -> ValueError
    except ValueError:
        use_file = False                     # 整体回退，不部分使用
cash_yield_source = "file" if use_file else "fallback"

def annual_yield_on(day):
    return cy.annual_yield_on(day) if use_file else cy.fallback_annual_yield
```

`status`/报告标注：`cash_yield_source` 取 `"file"` 仅当文件来源且全部处理/计息日都精确命中；否则 `"fallback"` 并写明使用 `fallback_annual_yield` 假设值。真实序列缺失时 `cy.source == "fallback"` 且 `cy.annual_yields == {}`。

---

## 7. 真实 baostock 冒烟（非测试；`cache_dir=None`，未写任何缓存/账本）

环境：项目解释器 3.13.12、baostock 0.9.40、pandas 3.1.2、numpy 2.5.5；网络当时可用但服务器偶发繁忙。

**fix round 0 探测（供参考）**：

1. 短区间（`RETRIES=1`、timeout 12s）：`510300` `2024-01-02 ~ 2024-01-10` → 7 行，null=0，`tradestatus` 全 1；`511010` `2015-01-05 ~ 2015-01-20` → 12 行，null=0。
2. 全历史单次尝试（`RETRIES=1`、timeout 25s）：`510300` → 2733 行、6.7s；`518880` → 2733 行、15.0s；`510880`、`511010` 单次尝试失败：baostock 打印 `timed out`，`error_code='10002007'`（服务器繁忙），约 62s/74s 后由本模块抛 `ValueError`；超时后解释器退出时出现 baostock 未关闭 socket 的 `ResourceWarning`（来自 baostock 内部，非本模块断言失败）。
3. 默认参数（`RETRIES=3`、timeout 30s）：`510880` → 2733 行、17.5s；`511010` → 2733 行、19.4s；null=0、`tradestatus` 全 1、零成交量=0。

**fix round 1 探测（新分页检查启用后；默认 `RETRIES=3` + timeout 30s；`cache_dir=None`）**：

| ETF | 区间 | 行数 | 实际日期 | 耗时 |
|---|---|---|---|---|
| `510300` | `2014-01-02 ~ 2025-03-31` | 2733 | `2014-01-02 ~ 2025-03-31` | 11.6s |
| `518880` | `2014-01-02 ~ 2025-03-31` | 2733 | `2014-01-02 ~ 2025-03-31` | 10.6s |
| `510880` | `2014-01-02 ~ 2025-03-31` | 2733 | `2014-01-02 ~ 2025-03-31` | 42.5s（明显慢于前一轮，可能含重试） |
| `511010` | `2014-01-02 ~ 2025-03-31` | 2733 | `2014-01-02 ~ 2025-03-31` | 12.9s |

结论：**4/4 只 ETF 全历史经本适配器实测可取（2733 行/只，跨过 2000 行分页边界）**；新的分页状态/终点兜底检查在真实数据上**没有误报**；`510880` 一次调用耗时 42.5s（明显慢于前一轮，可能含重试），与单次尝试会遇服务器繁忙的观察一致，故真实运行保留默认 `RETRIES=3`。前一轮对 4 只均检查：null=0、`tradestatus` 全 1、零成交量=0——因此“停牌行 OHLC 仍为正”的分支**未在真实数据中触发**（按 baostock 文档：停牌日开高低收=前收、量额=0；代码按此严格校验，也有单测）。baostock 会向 stdout 打印 `login success!` / `logout success!`，Task 8 的 CLI/报告输出可能看到这些行，不属本模块输出。

---

## 8. 测试证据

解释器：`& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe' -m pytest -q -W error -p no:cacheprovider ...`

| 命令 | 结果 |
|---|---|
| 改动前全量（当时尚无任何阶段 3 新测试） | `902 passed in 19.41s` |
| `tests/test_fund_data.py`（fix round 1 最终） | **`144 passed in 2.22s`** |
| 原有 20 个测试文件 + `tests/test_fund_data.py`（最终，隔离回归） | **`1046 passed in 16.82s`**（= 902 + 144） |
| 全量（收尾时并行任务 `test_risk.py` / `test_permanent.py` 等已落盘） | **`1544 passed in 18.14s`** |
| 历史：fix round 0（审核前） | `tests/test_fund_data.py` 130 passed；全量 1530 passed |

原有 20 个测试文件：`test_adjust.py, test_breadth.py, test_breadth_online.py, test_classify.py, test_cost.py, test_data.py, test_engine.py, test_formula.py, test_paper_cli.py, test_paper_core.py, test_paper_replay.py, test_patterns.py, test_pipeline.py, test_portfolio.py, test_promotion.py, test_report.py, test_scenario.py, test_signal.py, test_sources.py, test_stage.py`。既有一条未改；`test_sources.py` 中 ETF 既有断言（ETF 不走 baostock 等）原样通过。

`tests/test_fund_data.py` 覆盖（全部离线；fake/`tmp_path`）：

- 常量/签名（`ETF_COLUMNS`、默认缓存目录、默认现金收益路径、参数 kind/default）。
- 字段映射/qfq：完整输出 dtype/列序/值；`prev_close=preclose`（首行非 NaN）；`adjustflag="2"`、`fields` 逐字、代码/日期 kwargs；乱序结果集+多余列按列名映射；5 种代码写法；沪/深缓存文件名；非法代码不触网；`Timestamp`/紧凑日期/倒序/非法区间；未排序行排序。
- 停牌/缺失：空 volume→0.0、空白 volume、`tradestatus` 0/1（含 `"1.0"`）、空白 `prev_close` 保留 NaN 不补、空白 `amount` 保留 NaN。
- 校验：11 组非法 OHLC（空/空白/0/负/nan/inf/非数值，含停牌行 0 价）；11 组非法 volume/amount/tradestatus；4 组非法 raw date（非日期/空/越界/空白，含不重试断言）；重复日期（含不重试断言）；6 种缺失原始列；起点覆盖不足（不重试）；终点覆盖不足（重试后仍然失败、不写缓存）；两端覆盖但区间中段无行（不重试）；节假日 7 天容差；容差边界（+7 天可、+8 天拒）；抓取结果按请求区间裁剪且缓存只存裁剪片。
- **分页/静默截断（fix round 1：7 个新增 + 1 个终点覆盖不足用例更新，共 8 个相关用例）**：
  * `test_paginated_query_collects_all_pages`：3 页 6 行全部收齐，只查 1 次；
  * `test_paginated_page2_failure_recovers_on_retry`：第 2 页首次 `error_code=10002007` → 重试成功，6 行，2 次查询、2 次 login/logout、退避 `[0.5]`；
  * `test_paginated_page2_silent_truncation_recovers_on_retry`：`error_code` 仍 `"0"`、只返回第 1 页且末日仍在终点 7 天容差内 → 靠“末页满页”识别并重试成功；
  * `test_persistent_silent_pagination_truncation_raises_after_bounded_retries`：持续静默截断 → `RETRIES` 次后 `ValueError`（含“分页/截断”+代码/区间/来源）、不写缓存；
  * `test_persistent_page2_error_raises_value_error_after_bounded_retries`：持续第 2 页 error → `ValueError` 含 `10002007`/`翻页查询失败`、不写缓存；
  * `test_silent_truncation_without_result_metadata_is_caught_by_end_coverage`：无 `data/per_page_count` 元数据的 fake 只返回 1/4 行 → 靠终点覆盖兜底重试成功；
  * `test_persistent_silent_truncation_without_metadata_raises_value_error`：持续无元数据截断 → 有界重试后 `ValueError`（含“覆盖/截断”）、不写缓存；
  * `test_coverage_shortfall_at_end_is_retried_then_raises_and_does_not_cache`（原用例更新）：终点未覆盖走重试，最终 `ValueError`，不写缓存。
- 缓存（fix round 1 新增/更新）：
  * 原有：命中不触网且保留旧 `snapshot_date`；子区间裁剪/索引重置；同区间第二次命中；不覆盖区间重抓并覆盖写、随后子区间命中；`refresh=True` 跳过缓存+覆盖+新快照、之后命中；6 种缺列重抓；6 种损坏/混源缓存重抓；源不符绝不返回其它源；坏缓存+网络失败报 `ValueError`；`cache_dir=None` 忽略已有缓存、不写文件、`chdir(tmp_path)` 下无 CSV 落盘。
  * **新增**：`test_cache_one_day_stale_end_is_not_a_hit`（缓存只到 01-04、请求到 01-05 → 重抓并补上 01-05）；`test_one_day_stale_cache_end_with_network_failure_raises`（差 1 天旧缓存 + 网络失败 → `ValueError`，不静默用旧缓存）；`test_cache_one_day_late_start_is_not_a_hit`（缓存从 01-03 开始、请求从 01-02 → 重抓并补上 01-02）；`test_cache_exact_endpoints_hit_even_if_interior_rows_are_missing`（端点齐全中间缺行仍命中——固定“中间缺行归 Task 4 指数日历校验”的边界）；`test_cache_requires_trading_day_endpoints_so_holiday_request_refetches`（非交易日端点不命中缓存、会重抓——提醒 Task 4/8 归一化端点）；`test_cache_write_failure_is_wrapped_as_value_error`（OSError → 点名 code/range/source 的 `ValueError`，`__cause__` 为 OSError）。
- 重试/错误：首次查询失败后恢复；首次登录失败后恢复；持续登录失败（`RETRIES` 次、不查询、不 logout）；持续查询失败（`RETRIES` 次、每次 logout）；空结果重试后失败；loader 异常重试后包装（`__cause__` 为 `ConnectionError`）；logout 失败不掩盖成功/查询错误；socket 超时在每次尝试设置并在成功/失败后恢复原值。
- `CashYield`/`load_cash_yield`：缺失文件回退；`path=None` 用默认常量（缺失→fallback、存在→file）；回退利率可配置/校验（负/NaN/inf 拒绝、0 允许）；空/空白/仅表头/BOM 仅表头→fallback；真实 annual 文件（乱序、多余列、空白、0 值、升序归一化、**精确日期查询**、缺失日（之前/之间/之后）报错且含“不得沿用旧值”、同日带时间仍命中、fallback 值保留）；`daily_yield` 年化及反推；两列并存优先 annual；**稀疏文件（两天跨十年）可加载但缺失日全部报错**；**`test_cash_yield_sparse_file_gap_detection_for_task4_coverage`**（按 Task 4 模式逐日收集缺失：首日命中、后 4 日缺失 → 必须整体 fallback）；日期文本归一化与同日重复；数字型紧凑日期（含缺失日报错）；15 组非法文件；目录路径/坏编码报 `ValueError`；frozen；直接构造的精确/fallback 语义。

---

## 9. 给 Task 4 / Task 8 的对接清单（fix round 1 更新，必读）

### 调用方式

```python
from bubble import fund_data

# 真实运行：默认缓存 data/cache/etf_bs/sh510880.csv（首次自动建目录）
df = fund_data.fetch_etf_qfq_baostock("510880", "2014-01-02", "2025-03-31")

# 指定缓存目录（测试必须用 tmp_path；或 cache_dir=None 完全不用缓存）
df = fund_data.fetch_etf_qfq_baostock("510880", "2014-01-02", "2025-03-31", cache_dir=tmp_path / "etf_bs")

# 离线测试注入 fake baostock
monkeypatch.setattr(fund_data, "_load_baostock", lambda: fake_bs)
monkeypatch.setattr(fund_data, "_today", lambda: dt.date(2026, 12, 21))
monkeypatch.setattr(fund_data, "_sleep", lambda seconds: None)
df = fund_data.fetch_etf_qfq_baostock("510300", "20240102", "20240105", cache_dir=tmp_path)
```

- **monkeypatch 目标**是 `bubble.fund_data._load_baostock`，不是 `bubble.sources._load_baostock`。
- 返回 `ETF_COLUMNS` 11 列（无 `is_st`/`adjust_available`）；`date` 升序唯一、`RangeIndex`；全部 qfq；`source="baostock"`；`snapshot_date` 为抓取日/缓存原快照日（可写入报告数据快照审计）。

### ① 缓存端点归一化（fix round 1 起必须）

缓存命中要求**精确端点**（`min(date) <= start` 且 `max(date) >= end`，不用 7 天容差）。Task 4/8 必须先把 `start`/`end` 归一化为**实际交易日**（指数交易日历的首/末交易日），否则缓存永不命中、每次都会重抓；差一天也会重抓（这是有意修复，不能放宽）：

```python
index_dates = sorted(pd.to_datetime(index_frame["date"]).dt.normalize().unique())
start_eff = next(d for d in index_dates if d >= desired_start)   # 该区间实际首个交易日
end_eff = max(d for d in index_dates if d <= desired_end)        # 该区间实际末个交易日
etf = {
    code: fund_data.fetch_etf_qfq_baostock(code, start_eff, end_eff, cache_dir=cache_dir)
    for code in config.etf_codes
}
```

- 新抓取本身仍接受 7 天容差的端点（例如直接传 `2014-01-01 ~ 2025-03-31` 也能取到 `2014-01-02 ~ 2025-03-31`）；但**缓存命中**必须按实际交易日端点调用，否则同一请求会反复重抓。写真实缓存/回测前请把端点归一化。
- **中间缺行/停牌行/目标日是否存在不由本模块负责**：缓存端点齐全但中间缺行仍算命中；Task 4 必须用自己的指数交易日历校验“每个指数交易日都有 ETF 行”（缺失→硬失败），并区分停牌行（`tradestatus==0` / `volume<=0`）。`fetch_etf_qfq_baostock` 只保证端点覆盖、日期唯一升序、行内容合法。
- **缓存不合并分段**：`run` 每次以 `[start_eff, target_eff]` 取数可最大化命中（首跑覆盖整段，后续命中）；若用小窗口增量调用，缓存只留最后窗口、下次扩大范围会重抓。Task 8 回测同理：一次性按全区间取每只 ETF；若因网络必须分段，注意分段调用会互相覆盖缓存（最终要么以全区间重取一次，要么把分段结果交给回测而不依赖缓存）。
- **`--source cache` 严格只读**：`fetch_etf_qfq_baostock` 的契约是“缓存命中优先、未命中回退网络”，**没有** `source="cache"` 的严格只读模式（brief 签名未含该参数）。Task 4 若要求 `--source cache` 绝不触网：请在调用前自行检查 `<cache_dir>/<exchange><digits>.csv` 存在且精确覆盖请求端点（差额 1 天也算不覆盖）；覆盖不足时应由 Task 4 报错，而不是调用本函数让它回落网络。`refresh=True` 对应 `--refresh`。

### ② 字段与缺失

- **`prev_close` 可能为 NaN**（baostock 某行 preclose 为空时保留 NaN，不补前收）；Task 4 必须把它纳入“每行必需字段非缺失”的硬失败校验（或明确接受其缺失）。`amount` 同样可能为 NaN（引擎不需要）；`volume` 不会因空值出现 NaN（空→0.0），停牌判定用 `tradestatus==0 or volume<=0`。
- 行内容/重复日期等校验错误不重试、不写缓存；覆盖不足中终点未达容差边界会先重试（防分页截断），起点过晚/区间内无行不重试。

### ③ 现金收益覆盖（fix round 1 起必须逐日）

- `cash = fund_data.load_cash_yield(path, fallback_annual_yield=config.cash_fallback_annual_yield)`；`path=None` 读 `fund_data.DEFAULT_CASH_YIELD_PATH`（测试请传 `tmp_path` 文件或 monkeypatch 该常量，避免依赖真实 `data/derived/cash_yield.csv`）。
- `cash.source ∈ {"file","fallback"}`；`cash.annual_yields` 为归一化升序映射；**`cash.annual_yield_on(day)` 是严格精确日期查询**（缺失即 `ValueError`，不沿用旧值）。
- **Task 4 必须对每个处理/计息日逐日校验**（不得用 `min/max` 或 as-of 代替）；任一天缺失 → 整体回退 `cash.fallback_annual_yield` 并标 `cash_yield_source="fallback"`（或按设计硬失败），绝不把稀疏文件标成真实 `"file"`。建议实现见 §6.2 代码片段：收集所有将传给 `annual_yield_on` 的日期 → 逐日调用 → 捕获 `ValueError` → `use_file=False`；或直接 `all(d in cash.annual_yields for d in accrual_days)`。
- `status`/报告必须体现 `cash_yield_source` 与 fallback 假设值；`file` 来源也保留 `fallback_annual_yield` 供回退。

### ④ 重试/超时

- 默认每次调用最多 3 次尝试、退避 0.5/1.0s、socket 默认超时 30s；登录/查询/空结果/**分页失败或静默截断**/loader 异常会重试；行内容/起点覆盖错误不重试；终点覆盖不足会先重试再报错。
- Task 4 测试模拟网络失败时可用 `monkeypatch.setattr(fund_data, "RETRIES", 1)` 提速；真实运行保留默认值（实测 510880/511010 全历史在单次尝试时会遇到 `10002007` 服务器繁忙，默认重试下 4/4 成功；510880 曾需 42.5s）。
- **真实运行注意**：baostock 会往 stdout 打印 `login success!` / `logout success!`；Task 8 的 CLI 输出/Markdown 生成器不要把这类 stdout 当成错误或写进报告数字。默认缓存目录 `data/cache/etf_bs/` 由 Task 8 真实运行时创建。
- **Task 8 取数建议**：4 只 ETF 用**实际交易日端点**（`2014-01-02 ~ 2025-03-31`，或由指数日历归一化）与默认参数直接调用；实测均返回 2733 行、`2014-01-02 ~ 2025-03-31`、无 null、`tradestatus` 全 1、零成交量 0。指数仍用 `sources.fetch_daily("sh000001", ..., asset="index")`（本任务未改）。

---

## 10. 决策记录（含 fix round 1 变更）

1. **输出列按 brief 的 `ETF_COLUMNS` 精确 11 列**：不含 spec §11.1 括号提到的 `is_st=False`，也不含 `adjust_available`。理由：lead 明确 brief 为精确值/签名唯一来源；`ETF_COLUMNS` 是显式输出契约，加列会破坏 `list(df.columns) == list(ETF_COLUMNS)`；Task 4 的 `DayData.bars` 也不需要 `is_st`。
2. **`prev_close` 直接等于 `preclose`，为空保留 NaN 不补**：严格按 brief “`prev_close=preclose`”；不静默用前一行 close 或 0 填充；把“是否要求每行 preclose 非空”留给 Task 4 按规则硬失败。
3. **`amount` 缺失允许 NaN**；`volume` 空/空白/缺失→0.0；`tradestatus` 严格 0/1。OHLC 在**所有行**（含 `tradestatus=0`）都必须有限且 > 0（baostock 文档：停牌日 OHLC=前收）。
4. **重复日期硬失败，不去重**；无序行按日期稳定排序（`mergesort`）后输出。
5. **缓存未命中（含损坏/混源）视为无缓存并重抓**，而不是立刻抛错；只有网络也失败才抛 `ValueError`（含代码/区间/来源/原始原因）。缺列/端点未覆盖同样走重抓。
6. **缓存覆盖写、不合并分段**，写入内容为本次裁剪后的返回帧；**缓存命中要求精确端点**（`min(date)<=start` 且 `max(date)>=end`，不用 7 天容差），**新抓取**仍可用 `validate_coverage` 的 7 天容差。理由：7 天容差会让差一天旧缓存命中，每日运行漏最新一天；调用方应归一化端点为实际交易日。
7. **分页检测 + 有界重试（本轮新增）**：`_check_pagination_complete` 检查循环后 `error_code`、末页满页（`len(data)==per_page_count`，默认 2000）、返回最大日期早于 `end - 7 天`；任一命中抛 `RuntimeError` 进入 `_query_with_retries`（`RETRIES=3`、退避 0.5/1.0s、socket 默认超时 30s，临时设置并恢复）。不自动分块重试；若未来服务器持续在后续页失败，需由 Task 8/后续改进（本轮实测默认重试 4/4 成功）。
8. **重试边界**：登录/查询/空结果/分页失败/loader 异常重试；行内容校验（非法 OHLC/volume/amount/tradestatus、重复/非法日期、缺列等）不重试；终点覆盖不足按“疑似截断”重试后仍以 `ValueError` 报覆盖不足；起点过晚/区间内无行不重试。
9. **`annual_yield_on` 改为严格精确日期（本轮变更，取代 fix round 0 的 as-of）**：file 来源按自然日归一化后必须在 `annual_yields` 中，缺失→`ValueError`（不沿用旧值/不前向填充/不外推）；`fallback` 恒返回回退值。理由：审核指出 as-of + min/max 会把 2 行跨十年的稀疏文件当真实覆盖。`load_cash_yield` 仍不要求覆盖；Task 4 必须逐日校验，任一天缺失整体 fallback 并标注。
10. **`daily_yield` 按复利年化 `(1+d)**365 - 1`**；两列并存优先 `annual_yield`（不报错）。
11. **文件存在但坏 → `ValueError`；不存在/为空/仅表头 → fallback**；“空”含 0 字节、纯空白、BOM 空白、header-only、BOM header-only。
12. **额外导出** `DEFAULT_CASH_YIELD_PATH`、`RETRIES`、`RETRY_DELAY_SECONDS`、`SOCKET_TIMEOUT_SECONDS`、`DEFAULT_FALLBACK_ANNUAL_YIELD` 及可测钩子 `_today/_sleep/_load_baostock`；`__all__` 与报告一致。本轮未新增公开 API（分页检查为私有）。
13. **缓存写入失败**：`_write_cache` 的 `OSError` 包装为含代码/区间/来源/路径的 `ValueError`，保留 `__cause__`（与抓取失败一致）。
14. **不使用 `raw.githubusercontent` 或任何非 baostock 运行时来源**；未引入新依赖；未复制第三方代码（TWR/IRR 不在本任务，只借 §10.6 计息口径的文字公式）。
15. **未做可选不可变映射**：`annual_yields` 仍为普通 `dict`（frozen dataclass + `__post_init__` 规范化；按只读约定）。如需真正不可变可后续用 `MappingProxyType`（注意 pickle/消费便利）。

---

## 11. 风险 / 遗留 / 未做（fix round 1 更新）

- **真实网络偶发失败 / 分页**：单次尝试全历史查询时 510880、511010 曾遇 `error_code=10002007`（服务器繁忙）与 socket `timed out`；默认 3 次重试 + 30s 超时下 4/4 成功（510880 一次 42.5s，可能含重试）。分页状态/终点兜底检查已处理“next() 返回 False 但 error_code=0”的静默截断；本轮未做自动“分块请求”回退——若未来服务器持续在后续页失败（重试 `RETRIES` 次仍失败），会以 `ValueError` 报出而不是静默截断；Task 8 可调大 `RETRIES`/`SOCKET_TIMEOUT_SECONDS` 后重跑。超时后 baostock 内部可能出现未关闭 socket 的 `ResourceWarning`（解释器忽略），非本模块状态损坏。
- **真实停牌行未观测到**：4 只 ETF 全历史探测均为 `tradestatus=1`、零成交量=0；严格“停牌行 OHLC>0 + 空 volume→0”基于 baostock 文档与单测，未经真实停牌样本验证。若真实数据出现停牌行 OHLC=0/空，本模块会按设计硬失败（消息含代码/区间/字段/日期），需 Task 8 如实报告数据问题而不是绕过校验。
- **缓存精确端点**：Task 4/8 若仍传非交易日端点，缓存不会命中（每次重抓），但不影响正确性；请按 §9 用指数日历归一化。中间缺行/停牌/目标日存在性不在本模块缓存/覆盖校验内，必须由 Task 4 指数日历校验硬失败。
- **`prev_close`/`amount` 允许 NaN**：由 Task 4 做必需字段校验；不要假设 loader 已补齐 preclose。
- **`--source cache` 严格模式未提供**（无 `source` 参数）；Task 4 需自行预检缓存精确覆盖或接受“缓存未命中回退网络”的语义（详见 §9）。
- **socket 默认超时为进程级设置**：仅适合顺序取数；若未来多线程并发 fetch，需要改造（例如每次使用独立连接/socket 配置）。
- **缓存不合并分段**：Task 4 增量 run 与 Task 8 分块取数需按 §9 方式调用，否则缓存只保留最后一次请求区间。
- **`annual_yield_on` 严格精确**：不再 as-of；Task 4 必须逐日校验并把任一缺失整体 fallback + 标注；若 Task 4 需要“缺一天也硬失败”可自行抛错（`annual_yield_on` 已抛 `ValueError`）。`load_cash_yield` 仍不验证覆盖，稀疏文件可加载（但缺失日查询全部报错）。
- **不可变映射未做**（可选项）：`annual_yields` 仍为普通 dict；消费方按只读使用。
- 未做（按分工）：不联网抓余额宝、不实现 TWR/IRR、不写账本/回测/报告数字、不创建真实缓存或 `cash_yield.csv`、不改 `sources.py`/plan/design/ledger。
