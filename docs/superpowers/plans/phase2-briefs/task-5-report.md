# Task 5 报告 — 晋级评估 `bubble/promotion.py` + `config/promotion.json`

日期：2026-12-21　状态：**DONE**

## 一、实现内容

新建三个文件（未改动任何既有文件；未执行 git 操作）：

1. `bubble/promotion.py`（679 行，含中文模块文档）
2. `config/promotion.json`（5 个键，与 `PromotionConfig` 默认值一致）
3. `tests/test_promotion.py`（55 个测试函数 / 148 个参数化用例）

### 接口（与 brief 完全一致）

- `PROJECT_ROOT`、`DEFAULT_PROMOTION_CONFIG_PATH = PROJECT_ROOT / "config" / "promotion.json"`、`PROMOTION_CONFIG_KEYS`。
- `@dataclass(frozen=True) class PromotionConfig`：`min_trading_days=60, min_closed_trades=5, max_drawdown=0.15, min_annual_over_drawdown=1.0, min_total_return=0.0`。
  - 构造即校验（`__post_init__`）：计数字段为非负 `int`（拒绝 bool/浮点/字符串）；`max_drawdown` 为有限数值且 `0 < x <= 1`；`min_annual_over_drawdown`、`min_total_return` 为有限数值且 `>= 0`；浮点字段接受整数并规范化为 `float`。
- `load_promotion_config(path: str | Path | None = None) -> PromotionConfig`
  - 默认路径为 `DEFAULT_PROMOTION_CONFIG_PATH`；完整读取五个键（缺任一键、未知键、非对象、非合法 JSON、空文件、文件缺失、非法路径类型、非法值一律 `ValueError` 并点名路径或键）；UTF-8 可带 BOM；NaN/Infinity 字面量因非有限被拒。
- `summarize_performance(equity, trades, initial_capital) -> dict`
- `evaluate_promotion(equity, trades, initial_capital, config=None) -> dict`

### 指标口径

- `trading_days = len(equity)`；`calendar_days = (last - first).days + 1`。
- `total_return = equity[-1] / initial_capital - 1`（相对初始资金，不是首行权益）。
- `annual_return = (1 + total) ** (365 / calendar_days) - 1`；`1 + total <= 0` → `-1.0`；幂运算溢出 → `+inf`（私有助手 `_annualize_return`）。
- `benchmark_return = index_close[-1] / index_close[0] - 1`；`benchmark_annual` 同公式同年化天数；`excess_annual = annual_return - benchmark_annual`。
- `max_drawdown = abs(min(equity / expanding_max - 1))`；谷 = 首个回撤最小值位置，峰 = 不晚于谷且等于谷处 running max 的最后一个位置；零回撤时起止日均为首日。起止日为 `YYYY-MM-DD` 字符串。
- `annual_over_drawdown = annual_return / max_drawdown`（`max_drawdown > 0`）；零回撤：`total_return > 0` → `float("inf")`，否则 `0.0`。`inf` 原样保留在 metrics（模块文档说明 `json.dumps` 默认输出 `Infinity`、非严格 JSON，序列化层自理）。
- `daily_std`：日收益序列含首日相对初始资金 `equity[0]/capital - 1`，其后 `equity[i]/equity[i-1] - 1`；样本标准差 `ddof=1`；仅 1 行权益时记 `0.0`。
- FIFO 完整平仓：trades 按 `date` 升序稳定排序（同日保持输入顺序）；买单入队；卖单必须由队首未平仓买单足额覆盖，否则 `ValueError` 点名该卖出日期；每组 (买单, 卖出) 配对算 1 笔（跨多买单的一笔卖出 = 多笔；一笔买单被分批卖出 = 多笔）；买入成本按 `剩余成本 * 配股数 / 买单剩余股数` 分摊，卖出费用按 `cost * 配股数 / 卖出股数` 分摊；`pnl = (卖价 - 买价) * 配股数 - 分摊买入成本 - 分摊卖出费用`；期末未平仓/剩余股数忽略。
- 交易统计：`win_rate = pnl > 0 笔数 / closed_trades`（0 笔 → `None`；`pnl == 0` 既非盈也非亏）；`profit_loss_ratio = avg_win / abs(avg_loss)`（无亏损 → `None`；有亏损无盈利 → `0.0`；0 笔 → `None`）；`avg_trade_pnl`（0 笔 → `0.0`）；`max_single_loss` 取非负的最大单笔亏损额（无亏损或 0 笔 → `0.0`）。
- 返回 metrics 键及顺序与 brief 一致：`trading_days, total_return, annual_return, benchmark_return, benchmark_annual, excess_annual, max_drawdown, max_drawdown_start, max_drawdown_end, annual_over_drawdown, closed_trades, win_rate, profit_loss_ratio, avg_trade_pnl, max_single_loss, daily_std`。全部为原生 Python 类型（int/float/str/None），日期为字符串。

### 输入校验

- equity：须为 `DataFrame`，含 `date, equity, index_close`（多余列忽略），至少 1 行；`date` 拒绝数值/布尔 dtype（避免 `20240102` 被当纳秒时间戳）、拒绝带时区、拒绝 NaT/非法日期、拒绝重复日期；在副本上按 `date` 升序排序，不改输入帧；`equity` 列须数值 dtype（拒绝 bool/字符串）且每行有限正数；`index_close` 列须数值 dtype，首行与末行为有限正数（中间行允许 NaN）。
- trades：须为 `DataFrame`；空帧（无论有无列）合法；非空时须含 `date, side, price, shares, cost`；`date` 同上解析规则（不要求有序/唯一）；`side` 仅限小写 `"buy"`/`"sell"`；`price` 有限正数；`shares` 正整数股（接受 `100.0`）；`cost` 有限非负数；错误信息点名行号与日期。
- `initial_capital`：有限数值正数（拒绝 bool/字符串/NaN/inf/0/负）。
- 错误一律 `ValueError`。

### 六项检查（`evaluate_promotion`）

顺序固定，`checks[i] = {"key","label","passed","actual","threshold"}`，`threshold` 来自 `config`（`excess_annual` 固定 `0.0`）：

| # | key | label | 条件 | threshold |
|---|-----|-------|------|-----------|
| 1 | `trading_days` | 交易日数 | `actual >= threshold` | `config.min_trading_days` |
| 2 | `closed_trades` | 完整平仓笔数 | `actual >= threshold` | `config.min_closed_trades` |
| 3 | `total_return` | 总收益率 | `actual > threshold`（严格大于；默认 0.0） | `config.min_total_return` |
| 4 | `excess_annual` | 年化超额收益 | `actual > 0.0` | `0.0` |
| 5 | `max_drawdown` | 最大回撤 | `actual <= threshold` | `config.max_drawdown` |
| 6 | `annual_over_drawdown` | 年化收益/最大回撤 | `actual >= threshold` | `config.min_annual_over_drawdown` |

- 返回 `{"passed": all(checks), "checks": [...], "metrics": {...}, "failures": [str]}`；`failures` 逐项为 `"{label}不达标：实际 {actual}，要求 {op} {threshold}"`（数值 `%.6g`，inf 显示 `inf`）。
- `config is None` → 调用 `load_promotion_config()` 读默认文件；非 `PromotionConfig`/`None` → `ValueError`。
- 不执行任何晋级动作（不冻结/复制账本），不检查"未处理错误事件"（由调用方账本状态把关）。

## 二、测试

`tests/test_promotion.py`（148 用例，离线纯内存 / `tmp_path`，未写真实 `data/paper` 等目录）覆盖：

- 手算 equity 序列：回撤峰谷（含"创新高后更深回撤取更近峰""等高峰取最后一个"）、年化、基准/超额、calmar、`daily_std`（含首日相对初始资金 ddof=1）、`total_return` 用初始资金口径、metrics 键顺序、日期为字符串且可 JSON 序列化。
- 零回撤特判：`total>0` → `calmar=inf`（且检查通过）；`total==0` 与 `total<0` → `0.0`。
- 单行 equity 优雅处理（`trading_days=1`、`daily_std=0.0`、calmar=inf 等）。
- `1+total<=0`：`_annualize_return` 直接单测（-1.0/-1.5/-2.0），以及公开路径 `capital=1e12`、`equity=1e-9` 使 `total_return` 舍入为 `-1.0` → `annual_return=-1.0`、`calmar=0.0`；溢出 → `+inf`。
- FIFO：三笔配对手算（部分平仓 + 一笔卖出跨两买单 + 期末未平仓忽略）验证 `closed_trades=3`、`win_rate=2/3`、`profit_loss_ratio=(487+144.25)/2/164.25`、`avg_trade_pnl=467/3`、`max_single_loss=164.25`；乱序输入按日期排序且同日保持输入顺序（正反两向验证）；不改输入帧；单笔卖跨两买单算 2 笔；部分平仓；全亏（ratio=0.0）；保本（非盈非亏，ratio=None）。
- 达标全过（60 交易日、+20%、-7% 回撤、+10% 基准、5 笔盈利平仓）；六项各自单独置 False（其中 excess_annual 与 annual_over_drawdown 用默认配置下的数据构造，其余用收紧 config + 边界值）；空 `DataFrame()` 与仅有列名的空 trades 均只失败 `closed_trades`；多失败场景失败键顺序与 `failures` 文案；`failures` 文案含 label/数值。
- 阈值边界：`>=`/`<=` 取等通过（用计算出的实际值作阈值避免浮点误判），`total_return` 严格 `>` 取等不通过。
- 全部输入校验与错误信息（缺列、空、重复日期、NaN/inf/零/负/字符串/布尔/数值 date/时区/NaT、capital 非法、side 大小写与非法值、price/shares/cost 非法、卖无买/超卖/卖在买之前按日期排序后仍无持仓 → 点名日期）。
- 配置：默认值、frozen、边界合法值、27 组非法值参数化；`config/promotion.json` 与默认值逐键一致；默认路径/`PROJECT_ROOT`；自定义文件（BOM、str/Path 路径、整数值浮点规范化）；缺文件点名路径；坏 JSON 7 种；缺任一键（参数化 5 键）；未知键；文件内非法值 10 组；`NaN` 字面量被拒；path 类型非法。

## 三、TDD 证据

### RED（先写测试，确认失败）

```
$ python -m pytest -q -W error tests/test_promotion.py
=================================== ERRORS ====================================
__________________ ERROR collecting tests/test_promotion.py ___________________
ImportError while importing test module 'C:\Users\July Workshop\Desktop\Target\Bubble V0.1\tests\test_promotion.py'.
...
tests\test_promotion.py:16: in <module>
    from bubble.promotion import (
E   ModuleNotFoundError: No module named 'bubble.promotion'
=========================== short test summary info ============================
ERROR tests/test_promotion.py
!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 1.22s
```

（首次实现后测试侧另有两次修正：测试助手在 `-W error` 下对混合日期触发 pandas `UserWarning`、以及低 calmar 用例误用 `CAPITAL=100000` 与 ~100 量级权益。前者同时促使模块 `_parse_dates` 内对 `pd.to_datetime` 的 `UserWarning` 回退告警做定向抑制，并在模块中新增“date 列拒绝数值/布尔 dtype”的显式校验与对应用例；后者为测试笔误，改为 `capital=100.0`。）

### GREEN（聚焦测试）

```
$ python -m pytest -q -W error tests/test_promotion.py
........................................................................ [ 48%]
........................................................................ [ 97%]
....                                                                     [100%]
148 passed in 2.19s
```

### 全量

```
$ python -m pytest -q -W error tests
........................................................................ [ 68%]
........................................................................ [ 77%]
........................................................................ [ 85%]
........................................................................ [ 94%]
.................................................                        [100%]
841 passed in 14.47s
```

基线 693 + 新增 148 = 841，既有测试零改动、全部通过，无告警。

## 四、改动文件

- 新增 `bubble/promotion.py`
- 新增 `config/promotion.json`
- 新增 `tests/test_promotion.py`
- 新增 `docs/superpowers/plans/phase2-briefs/task-5-report.md`（本报告）

未修改任何既有文件（`bubble/scenario.py`、`bubble/patterns.py`、`bubble/breadth_online.py` 等均只读参考）。

## 五、自审与关注点（均为 brief 未明确、已实现并在模块文档中写明的约定）

1. **`daily_std` 口径**：首日收益相对 `initial_capital` 计入序列，`ddof=1`；仅 1 行权益记 `0.0`（非 `None`）。不参与任何 check，仅展示/后续分析用。
2. **交易统计空值约定**：0 笔平仓 → `win_rate=None`、`profit_loss_ratio=None`、`avg_trade_pnl=0.0`、`max_single_loss=0.0`；有亏损无盈利 → `profit_loss_ratio=0.0`；保本 `pnl==0` 既非盈也非亏；`max_single_loss` 为非负亏损额（无亏损 0.0）。均已在模块 docstring 写明。
3. **零回撤时回撤起止日**：按 `argmin` 首个最小值 + "最后一个等值峰"规则，起止日均为首日（文档已写明）。
4. **`total_return` 检查严格大于 `config.min_total_return`**（默认 0.0 即 brief 的 `total_return>0`）；`min_total_return` 只接受 `>=0`，不会出现"阈值放宽为负"的歧义。
5. **metrics 中保留 `float("inf")`**（零回撤且总收益为正时的 calmar；以及幂运算溢出时的年化收益）——按控制器要求保留并在 docstring 说明 `json.dumps` 默认输出 `Infinity`（非严格 JSON），严格 JSON 序列化由后续存储层处理。
6. **异常极端情形的 `excess_annual`**：仅当 `annual_return` 与 `benchmark_annual` 同时溢出为 `+inf` 时相减得 `nan`（实际账本不可能出现，未特殊处理；`nan > 0` 为 False 会判不通过）。
7. `_parse_dates` 对 `pd.to_datetime` 调用内的 `UserWarning`（混合格式回退 dateutil）做定向抑制，避免 `-W error` 下告警变异常；解析结果仍由 NaT/时区/重复/数值 dtype 校验把关。
8. 与后续 `bubble/paper.py` 的对接面：`from bubble.promotion import PromotionConfig, evaluate_promotion`；`run_book/status_book/promote_book` 直接调用 `evaluate_promotion(equity_df, trades_df, initial_capital, config)`，返回的 `metrics`/`checks`/`failures` 均为原生可序列化类型（除上述 `inf` 外）。
