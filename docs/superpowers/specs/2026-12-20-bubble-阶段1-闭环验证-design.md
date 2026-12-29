# Bubble 阶段 1：闭环验证设计文档

> **勘误块（2026-12-21 21:25 起，最高优先级）**
>
> 本文是 2026-12-20 的历史设计，**正文保留原貌**。文中“尾盘 + 依赖收盘价回退次日开盘”“`stage.TIMINGS` 只有 `尾盘`/`次日开盘`”“`stop_loss_price` 盘中止损”等旧 timing/盘中价口径是上一轮实现记录的历史误记，不是用户口径；旧 Stage 1 测试中的 331 项等历史计数也不代表当前测试数。**现行信号驱动规则**（用户 2026-12-21 21:25 决定，Stage 1/2 已迁移）：旧 timing 只保留 `收盘`（`收盘 + signal_depends_on_close=true` 合法）；买入=当日收盘价、止损（`stop_loss` 条件）=当日收盘价、平仓/止盈=当日 high/low/open 区间；`stop_loss_price` 仅保留旧字段校验/兼容，**不再成交**（由收盘 `stop_loss` 条件承担）；`take_profit_price` 仍为盘中止盈。**旧 Stage 1 多标的资产配置 `bubble/portfolio.py` + `tests/test_portfolio.py` 不在信号驱动迁移范围**：其首日开盘建仓、期间末收盘出信号、下一交易日开盘再平衡的资产配置口径**保持不变**（见 §十二与 `docs/rule-corrections.md` §3.4/§7）。阶段 3 的永久组合/家庭/风控研究亦未改动。现行规则/迁移总入口见 `docs/rule-corrections.md`、阶段 4 设计 §4/§12、`task-A-report.md`、`task-B-report.md`；Stage 4 新链路见 `docs/stage4-runbook.md`。

日期：2026-12-20
状态：待用户批准
上游路线：五阶段路线图的**阶段 1**（闭环验证）

## 一、意图与为什么

Bubble 已经有回测引擎（单标的、日线、前复权、成本按上限、331 个测试）和 stage 公式层
（JSON 校验、口径默认、防未来函数、七字段映射）。但这两块目前是**两张皮**：

- 公式 JSON 是给人看的规范，**不能算成信号列**；回测要外部喂 `--signals` CSV。
- 数据只接了 akshare（还没装），拿数据要手动写脚本。
- 引擎不认识止损/止盈价格，`stop_loss` / `take_profit` 字段只是声明。
- 只能单标的，不能做 ETF 资产配置那种多标的组合回测。
- 回测完没有“这是短线 / 中线 / 长线”的归类。

阶段 1 的目标就是让"**一个真实标的 + 一个 stage 公式**"能用一条命令跑出真实历史回测，
并且把阶段 2（模拟盘）要依赖的东西（信号生成、数据层、状态机入口）先铺好。

## 二、目标

1. **数据层**：`baostock` 主（A 股日线前复权、指数），`akshare` 兜底（ETF、备用）；本地 CSV 缓存；
   记录数据源、快照日、前复权基准日；对请求区间做覆盖校验（拒绝静默缩短）。
2. **历史广度表**：用本地 `stock data/`（5368 只股票，2010-01-04 ~ 2025-03-31）逐日算出
   `up_count`（上涨家数）与 `limit_down_count`（自然跌停家数），落成 CSV 缓存。
   这样尾盘绝技开仓前提的 ②③ 条就能在回测里评估，不再只是"外部依赖"。
3. **信号求值**：新增 `SignalSpec` JSON（信号定义），把公式里**日线可量化**的条件写成表达式，
   计算成引擎认识的 `signal` 列；缺失数据、无法评估的规则必须显式报错/列出。
4. **止损/止盈撮合**：引擎新增可选的 `take_profit_price` / `stop_loss_price` 日线列，
   支持盘中止盈挂单与止损价成交（不破坏 331 个既有测试）。
5. **多标的组合回测**：等权/自定义权重的 ETF 组合回测，支持定期再平衡。
6. **短/中/长线归类**：按已平仓交易的中位持仓时长归类并写入报告。
7. **新命令行入口**：`python -m bubble.pipeline <code> ...` 一条命令完成
   取数 → 信号 → 回测 → 报告；旧 `bubble.main` 参数契约不动。

## 三、非目标

- 不做模拟盘、不做实盘、不做双层状态机（阶段 2/5）。
- 不做风控/仓位管理（阶段 3）。
- 不做自然语言 → 公式（阶段 4）。
- 不做 GUI、不做 exe 打包（阶段 5）。
- 不做分时数据、不做秒级行情；"尾盘最后 5-10 分钟确认"等分时规则**本阶段不评估**。
- 不做 AI 分析、不做指南针、不做个人财报。
- 不改动 331 个既有测试锁定的行为（只`可选`扩展）。

## 四、反目标（出现这些就算失败）

- 为了让尾盘绝技能跑，悄悄删掉它的条件（比如跳过上涨家数、跌停家数）而不在报告里注明。
- 数据缺失时用 NaN 比较悄悄得出"条件不成立"，让回测看起来正常跑完但其实少算了条件。
- 把未来数据（当日收盘价算出的信号）当成尾盘当日成交。
- 换掉/重写引擎或公式层，导致既有 331 个测试大面积改断言。
- 用了一个许可不干净的依赖而没在报告里写。

## 五、约束

- 只做 A 股与大陆市场；均线、振幅口径默认**前复权**价格。
- 沿用既有契约：`signal` 列 1=买入意图 / 0=卖出意图；`signal_depends_on_close`
  必须显式传入；尾盘 + 依赖收盘价回退次日开盘；`stage.TIMINGS` 只有 `尾盘` / `次日开盘`。
- 成本默认不可调低：佣金 3‰（最低 5 元，双向）、印花税 0.5‰（卖出）、
  过户费 0.01‰（双向）、滑点 0.1%（双向）。
- 只能写 `C:/Users/July Workshop/Desktop/Target/Bubble V0.1` 内；工作区不是 git 仓库。
- 测试默认离线（数据源用 fake / monkeypatch）；真实联网冒烟另做，不作为单测。
- 所有文件 UTF-8；本地 `stock data/` 是 GB18030（已有回退逻辑）。

## 六、方案比较（用户已选 A）

| 方案 | 做法 | 取舍 | 结论 |
|---|---|---|---|
| **A（已选）** | 自研引擎保留；`baostock` 主 + `akshare` 备；自写 pandas 信号求值；`quantstats` 口径借鉴不强制装 | 不破坏既有 331 测试；许可全 MIT/BSD/Apache；需自写数据适配与组合回测 | **采用** |
| B | 回测换 `rqalpha` / `qlib` 等 | 多标的/报告开箱即用，但口径重对齐、rqalpha 非商用、打包变重 | 否决 |
| C | 只装 `akshare`，其余全自写 | 最快，但 akshare 易限流/接口改名，阶段 2 每日自动跑不稳 | 否决（只作兜底） |

### 选定的开源组件与许可（已核对）

| 组件 | 许可 | 用途 |
|---|---|---|
| `baostock`（PyPI 0.9.4，BSD） | BSD | A 股日线前复权主数据源（`adjustflag="2"`，含 `isST` / `preclose` / `pctChg`） |
| `akshare`（MIT） | MIT | ETF 日线、指数、备用数据源 |
| `mootdx`（MIT） | 可选备源 | 暂不接入本阶段（社区反馈连接不稳） |
| `quantstats` | Apache-2.0 | **只借鉴口径**（夏普/Calmar/回撤），不强制安装 |
| `MyTT` | **无 LICENSE 文件** | 只参考通达信公式语义，**不复制代码** |
| `bt` / `vnpy` / `easytrader` / `qlib` | MIT | 留给阶段 3/5 参考 |

> 安装 `baostock`、`akshare` 两个 pip 包需要用户同意（会装进当前 Python 环境）。

## 七、体系结构

```
bubble/pipeline.py    ← 一条命令：取数 → 信号 → 回测 → 报告
        │
        ├─ bubble/sources.py  ← baostock / akshare 抓取 + CSV 缓存 + 区间校验
        ├─ bubble/breadth.py  ← 本地 5368 CSV → 每日上涨家数 / 自然跌停家数
        ├─ bubble/signal.py   ← SignalSpec 校验 + 表达式求值 + 目标持仓状态机
        ├─ bubble/engine.py   ← 已有；新增可选 take_profit_price / stop_loss_price 列
        ├─ bubble/portfolio.py← 多标的权重组合 + 定期再平衡
        ├─ bubble/classify.py ← 短/中/长线归类
        └─ bubble/report.py   ← 已有报告 + 策略名 / 数据源 / 未评估规则 / 归类
```

既有模块 `data.py` / `adjust.py` / `stage.py` / `formula.py` / `cost.py` / `main.py`
**不修改**（避免动 331 个测试锁定的契约）。

## 八、数据层设计（`bubble/sources.py`）

### 8.1 统一输出契约

沿用 `bubble/data.py` 的 `UNIFIED_COLUMNS`（`date, open, high, low, close, volume,
prev_close, source, snapshot_date, adjust_available`），并加 `qfq_base_date`
由上层 `adjust.build_qfq_prices` 派生。

### 8.2 数据源与优先级

- **股票日线**：`baostock.query_history_k_data_plus(code="sh.600000", frequency="d",
  adjustflag="2")`；字段取 `date,open,high,low,close,preclose,volume,amount,tradestatus,isST,pctChg`。
- **ETF 日线**：`akshare.fund_etf_hist_em(symbol="510300", period="daily", adjust="qfq")`。
- **指数日线**（默认 `sh000001`）：`baostock`（`sh.000001`）；
  `akshare.stock_zh_index_daily_em` 备。
- **失败兜底**：`baostock` 失败 → `akshare`；两路都失败 → `ValueError` 列出尝试过的源与原因。
- 代码归一化：`sh600000` / `600000` / `sh.600000` → `baostock` 用 `sh.600000`，
  `akshare` 用 `600000`。

### 8.3 缓存

- 缓存目录 `data/cache/`；路径 `data/cache/{asset}/{code}.csv`
  （`asset` ∈ `stock` / `etf` / `index`）。
- 缓存内容 = 统一列 CSV（含 `source`、`snapshot_date`）。命中条件：覆盖请求区间
  （复用 `validate_coverage` 的 7 天容差）。不命中或缺列 → 重新抓取并覆盖。
- 前复权基准日随新分红变化：缓存 CSV 必须带 `snapshot_date`，报告写明；
  `--refresh` 强制重抓。
- 缓存是"可选加速"：不存在也能联网抓；测试一律用 fake / 内存 mock。

### 8.4 接口

```python
def normalize_code(code: str) -> tuple[str, str]   # -> (baostock_code, akshare_symbol)
def fetch_stock_qfq(code: str, start: str, end: str) -> pd.DataFrame
def fetch_etf_qfq(code: str, start: str, end: str) -> pd.DataFrame
def fetch_index_daily(code: str, start: str, end: str) -> pd.DataFrame   # 统一列，adjust_available=True
def fetch_daily(code: str, start: str, end: str, *,
                asset: str = "auto",        # auto: 按代码去识别 ETF(15/16/18/50/51/52/56/58 前缀)
                source: str = "auto",       # auto | baostock | akshare | cache
                cache_dir: Path | None = None,
                refresh: bool = False) -> pd.DataFrame
```

`asset="auto"` 识别规则：6 位代码以 `15/16/18/50/51/52/56/58` 开头视为 ETF；
`00/30/60/68/8/4` 为股票。指数必须显式传 `asset="index"`。

## 九、历史广度表（`bubble/breadth.py`）

### 9.1 输入

`stock data/` 下 5368 个 CSV（GB18030，25 列，含 `交易日期` / `收盘价` / `前收盘价` /
`成交量` 等，经 `data.py` 的列映射读取）。时间跨度实测 2010-01-04 ~ 2025-03-31。

### 9.2 口径（来自尾盘绝技 spec 默认决定 3）

- **股票池**：本地全部 A 股；`成交量 <= 0` 或无记录视为停牌，剔除。
- **上涨家数 `up_count`**：`close > prev_close` 的股票数（含 ST）。
- **自然跌停家数 `limit_down_count`**：`close <= prev_close * (1 - 档位阈值)`，
  **排除 ST**；档位：主板 0.097、创业板（`30*`）/科创板（`68*`）0.20。
- **ST 识别近似**：本地 CSV 无 ST 字段；按以上阈值，ST 的 -5% 不会被计为跌停
  （等价于排除 ST，误差仅出现在 ST 创业板/科创板 20% 档），**写进报告口径说明**。
- 交易日 = `stock data` 出现过的日期。

### 9.3 产出与接口

```python
def build_breadth(data_dir: Path = ..., out_path: Path = ...) -> pd.DataFrame
def load_breadth(path: Path) -> pd.DataFrame   # 列: date, up_count, limit_down_count, total
```

产出 `data/derived/breadth.csv`（列 `date, up_count, limit_down_count, total`）。
构建是**一次性离线任务**（读 5368 文件，约几分钟）；之后回测只读小 CSV。

### 9.4 缺失与边界

- 回测区间落在 `2025-03-31` 之后：广度表无数据 → 信号层显式报错
  （提示以后需接在线广度数据，本阶段不实现）。
- 构建时对 `stock data/` 不存在/空目录报错。

## 十、信号求值（`bubble/signal.py`）

### 10.1 为什么要单独的 SignalSpec

公式 JSON（`stages/尾盘绝技.json`）是人读规范，内容是大段中文规则，
**不可直接当表达式求值**。因此新增一份**机器可执行**的绑定文件：

`stages/尾盘绝技.signal.json`（每个策略一份，与公式 JSON 同目录同名）

### 10.2 SignalSpec 结构（JSON）

```json
{
  "name": "尾盘绝技",
  "formula": "stages/尾盘绝技.json",
  "entry_timing": "次日开盘",
  "signal_depends_on_close": true,
  "entry": [ "表达式1", "表达式2" ],
  "exit": [ "表达式1" ],
  "stop_loss": [ "表达式1" ],
  "take_profit": {
    "condition": "表达式",
    "price": "表达式"
  },
  "take_profit_price": "表达式（可选，逐日生成挂单价）",
  "stop_loss_price": "表达式（可选，逐日生成止损价）",
  "unevaluated_rules": ["未评估的规则原文摘要，逐条"],
  "notes": "..."
}
```

- 顶层字段白名单固定；缺失/多余/类型错 → `ValueError` 点名。
- `formula` 指向的公式 JSON 若存在：必须加载校验通过，且 `entry_timing`、
  `signal_depends_on_close` **逐字一致**，否则报错。
- `unevaluated_rules`：必填列表（可为空），**必须逐条写出因缺数据而未评估的规则**；
  报告里原样展示。

### 10.3 表达式语言（受限）

- 可用列（pandas Series）：`open, high, low, close, volume, prev_close`
  （个股前复权），`market_close`（大盘指数收盘），`up_count`, `limit_down_count`。
- 可用函数：`ma(x, n)`、`ema(x, n)`、`shift(x, n)`、`count(list_of_cond)`、
  `abs(x)`、`min(...)`、`max(...)`。
- 运算符：`+ - * /`、比较 `>` `>=` `<` `<=` `==` `!=`、逻辑 `& | ~`、括号、列表、数字、字符串。
- 实现：`eval` + 受限命名空间（`__builtins__` 置为空 + 白名单），并用 AST 检查
  只允许上述节点（禁止属性访问、导入、下标以外的调用）。本地配置文件，非网络输入。
- 每一条表达式必须求出 **boolean Series**（逐日，索引对齐 date）；否则报错。
- 缺列：表达式引用的名字不在可用列 → `ValueError` 点名缺的列和表达式。
- NaN 规则：预热期（默认 `max(均线窗口)`）允许 NaN（条件按 False 处理），
  预热期之后若所需列仍为 NaN → 报错（不允许静默 False）。

### 10.4 目标持仓状态机（signal 的语义）

`signal` 沿用引擎既有契约：**1 = 买入意图，0 = 卖出意图**。信号层把它解释为"目标仓位"：

```
position = False
for each bar:
    if not position:
        if entry 全部为 True:   position = True
    else:
        if exit/stop_loss/take_profit 任一触发:  position = False
    signal = 1 if position else 0
```

- 持有期间每天 `signal=1`：引擎 `_buy` 在现金不足一手（满仓后）时不重复买，
  等于"保持持有"；空仓期间 `signal=0`：`_sell` 无可卖份额，等于"保持空仓"。
  **因此不改引擎的 signal 语义**。
- 止损/止盈的**触发条件**也走这个状态机（`stop_loss` / `take_profit` 任一为真 → 目标空仓）。
- `take_profit_price` / `stop_loss_price` 列是**盘中挂单价**（见第十一节），
  交给引擎做盘中撮合；信号层的状态机不需要知道它们是否被触发。

### 10.5 尾盘绝技的信号绑定（日线可量化子集）

`stages/尾盘绝技.signal.json` 里：

- **开仓前提**（三条全满足，且当日才允许入场）：
  `market_close > ma(market_close, 5)`；
  `up_count >= 1800`；`limit_down_count < 15`。
- **买入条件**（个股，按默认决定 4 的量化）：
  `ma(close,30) > shift(ma(close,30),5)`；`close > open`；
  5/10/20/30 中至少 3 根穿过实体 `count([...]) >= 3`；
  `low <= ma(close,10)` 且 `ma(close,10) <= close` 且 10 日线向上；
  不头重脚轻；5 日线向下不开仓。
- **止损**：`close < ma(close,30)`（收盘跌破才止损）。
- **止盈**：用 `take_profit_price` 日线列：开盘价 + 估算振幅（前 7 日日内振幅中位数，
  剔除成交量 > 1.5 倍中位数的放量日）；引擎在 `high >= take_profit_price` 时按挂单价卖出。

**振幅与挂单价精确定义（实现者默认 11）**：
- `振幅[t] = (high_qfq[t] - low_qfq[t]) / prev_close_qfq[t]`（`prev_close_qfq` 缺失时用 `close_qfq.shift(1)`）。
- 某日的振幅基准 `amp_base[t]` = `t` 之前 7 个交易日（`t-7 .. t-1`）中，
  成交量 ≤ 这 7 日成交量中位数 × 1.5 的交易日振幅的**中位数**；若 7 日全为放量日则退回全部 7 日。
- `take_profit_price[t] = open_qfq[t] * (1 + amp_base[t])`；基准不足 7 日的历史前段为 NaN（不挂单）。
- 说明：spec 原文是"买入当天统计前 5-7 个交易日、次日按开盘价+振幅"，我们把它做成逐日滚动近似，
  窗口长度取上限 7。
- **未评估（写进 `unevaluated_rules`）**：
  尾盘最后 5-10 分钟确认/放弃；盘中打底仓 20%+尾盘加 30%；分时精确止盈三模型；
  平仓条件的"次日未冲高→保本出局"（需要成本价与盘口，日线无法判定）与"埋伏"扩展。

### 10.6 接口

```python
def load_signal_spec(path) -> SignalSpec
def evaluate_signals(df: pd.DataFrame, spec: SignalSpec, *,
                     market: pd.DataFrame | None = None,   # date, market_close
                     breadth: pd.DataFrame | None = None,  # date, up_count, limit_down_count
                     warmup: int | None = None) -> pd.DataFrame
    # 返回 df 副本，追加 signal(0/1 int)，可选 take_profit_price / stop_loss_price 列
```

**预热（实现者默认 14）**：`pipeline` 会在 `--start` 前多取 **60 个交易日**的行情
（`warmup=60`，且 ≥ 规格里最大均线窗口 + 最长回看）；在扩展区间上算特征与信号后
再裁回 `[start, end]`。这样开头不会因 MA30 未成形被当成"无信号"。
数据源若拿不到更早数据（或回测起点就是数据首日）则照实写入报告"实际预热不足"。

**board / ST（实现者默认 15）**：`pipeline` 复用 `main._infer_board` 的代码前缀规则
写 `board` 列（`sz30*`→创业板、`sh68*`→科创板、其余→主板；ETF 归主板档）；
`baostock` 返回 `isST=1` 时把该行 `board="ST"`。引擎据此选涨跌停阈值，
不再一律当主板 9.7%。

## 十一、引擎扩展：止损/止盈撮合

在 `bubble/engine.py` 的 `run_backtest` 中新增两个**可选**列（不改 `signal` 语义，
不影响无这些列的既有路径）：

- `take_profit_price`：持有期间若当日 `high_qfq >= take_profit_price`，
  按 `max(open_qfq, take_profit_price)` 卖出（跳空高开则按开盘价；否则挂单价）。
- `stop_loss_price`：持有期间若当日 `low_qfq <= stop_loss_price`，
  按 `min(open_qfq, stop_loss_price)` 卖出（跳空低开按开盘价；否则止损价）。
- 同日两个价都触及时：**止损优先**（保守假设），并写进报告口径。
- T+1：当日买入的份额当日不可卖（沿用既有 lots 规则）。
- 涨跌停：跌停不卖（既有 `_can_trade`）；涨停时卖出照常（卖出不受涨停限制）。
- 触发卖出后**不再等 signal=0**（引擎内部先检查盘中价，再处理 signal）；
  卖出后当天若 signal=1 也不允许再买（避免同日来回；次日生效）。
- **止盈/止损后防重入（latch，实现者默认 13）**：某日因 `take_profit_price` /
  `stop_loss_price` 触发卖出后，引擎进入"已离场"状态：之后 `signal==1` **不再**触发买入
  （信号层仍以为持有），直到 `signal` 回到 `0` 再次出现 `1` 才允许重新买入。
  无这两列时该状态永不启用，既有行为不变。
- 无这两列时行为与现在完全一致（331 个测试必须原样通过）。

## 十二、多标的组合回测（`bubble/portfolio.py`）

### 12.1 定位

资产配置类回测（ETF 组合），**不是**把 stage 公式套到多只股票上（那是后续阶段的"多标的策略"）。

### 12.2 接口

```python
def run_portfolio_backtest(
    data: Mapping[str, pd.DataFrame],   # code -> 含 date, open_qfq, close_qfq 的日线
    weights: Mapping[str, float],      # code -> 目标权重（和=1 或归一化）
    *,
    initial_capital: float = 100_000.0,
    rebalance: str | None = "M",       # None | "M"(月末) | "Q"(季末) | "W"(周末) | "D"(每日)
    cost_params=DEFAULT_PARAMS,
) -> BacktestResult
```

### 12.3 口径

- **首次建仓（实现者默认 12）**：第一个交易日**开盘**即按目标权重买入
  （权重是配置输入，不依赖未来数据）；此后每个再平衡期末**收盘**计算目标权重/漂移，
  **次日开盘**调仓。
- **反未来**：再平衡在当日收盘后才能算出目标权重（权重漂移），成交按**次日开盘价**
  （`open_qfq`）执行——与防未来函数规则一致。
- 按 100 股整手调整；资金不足按可用现金比例缩减买入。
- 每笔成交用 `cost.trade_cost` 扣成本（佣金 3‰ / 最低 5 元 / 印花税 0.5‰ / 过户费 / 滑点）。
- 输出沿用 `BacktestResult` 的五个字段（`daily_equity, trades, equity_curve,
  max_drawdown, final_amount`），`report.export_backtest` 可直接复用（meta code 用
  `"PORTFOLIO"` 或组合名）。
- 基准/超额、夏普、Calmar 等指标：按 quantstats 口径**自己算**（不装 quantstats）。
- 权重和不为 1 → 归一化并写进报告；`weights` 为空/含未知代码 → 报错。

## 十三、短/中/长线归类（`bubble/classify.py`）

```python
def classify_stage(trades) -> str   # "短线" | "中线" | "长线" | "无交易"
```

- 计算已平仓交易的**持仓交易日数中位数**（买入日 → 卖出日；用日期差/交易日计数）。
- 默认阈值：`<= 5` 交易日 → **短线**；`<= 60` → **中线**；`> 60` → **长线**。
- 无完整交易 → `"无交易"`。
- 归类结果写进报告，"门槛 + 中位持仓天数"一并写出，可复核。

## 十四、命令行与报告

### 14.1 新入口 `bubble/pipeline.py`

```bash
python -m bubble.pipeline sh600000 \
  --signal-spec stages/尾盘绝技.signal.json \
  --start 20150101 --end 20250331 \
  --data-source auto \
  --initial-capital 100000 \
  --output-root output
```

流程：载入并校验 SignalSpec（若关联公式 JSON 则校验一致）→ 取个股/指数数据（带缓存）
→ 载入广度表 → 求值信号 → 组 `StageConfig`（`to_stage_fields`）→ `run_backtest`
（带 cost hook 与 `signal_depends_on_close`）→ 归类 → 导出报告。

### 14.2 报告新增内容（`report.py` 的 meta 扩展或管道侧附加）

- 策略名与 SignalSpec 路径；
- 数据源（baostock / akshare / cache）、快照日、前复权基准日；
- 广度表口径（含 ST 近似、数据截止日）；
- `unevaluated_rules` 逐条原文；
- 止损止盈口径（同日双触发止损优先、涨跌停不卖）；
- 短/中/长线归类（含中位持仓天数）；
- 既有内容（成本费率、成交时点、资金曲线、成交明细）全部保留。

### 14.3 广度表构建命令

```bash
python -m bubble.breadth build --data-dir "stock data" --out data/derived/breadth.csv
```

## 十五、验收标准（第一版完成时怎么算成功）

1. `python -m bubble.breadth build` 能在本地 `stock data/` 上生成
   `data/derived/breadth.csv`，覆盖 2010-01-04 ~ 2025-03-31，列含
   `date, up_count, limit_down_count, total`；用合成夹具验证计数正确
   （含创业板 20% 档、停牌剔除、ST 不计跌停的近似口径写入断言/文档）。
2. `bubble.sources` 三个抓取函数在测试里用 fake 数据通过：
   统一列正确、`snapshot_date` 存在、覆盖校验生效、两路都失败时 `ValueError` 点名源。
   真实联网冒烟（baostock 抓 sh600000、akshare 抓 510300）单独执行并报告结果。
3. `bubble.signal`：给定合成日线 + 市场/广度数据，`evaluate_signals` 生成 0/1 的
   `signal` 列；表达式缺列时报错点名；预热期后 NaN 时报错；尾盘绝技 signal spec 能加载并通过
   与公式 JSON 的一致性校验。
4. 引擎：新增 `take_profit_price` / `stop_loss_price` 的撮合测试全过
   （跳空开、盘中触发、同日双触发止损优先、T+1、跌停不卖），
   且**既有 331 个测试不改断言全部通过**。
5. 组合回测：等权 3 只 ETF + 月末再平衡的合成数据测试通过（次日开盘成交、成本扣减、
   净值与回撤计算正确）。
6. 归类：合成交易验证 短线/中线/长线 三种归类与无交易分支。
7. 端到端：`python -m bubble.pipeline` 在合成数据（monkeypatch 数据源）上跑完，
   输出目录含资金曲线 CSV/PNG 与报告，报告中有第九/14.2 节列出的全部口径。
8. 全量 `python -m pytest -q -W error tests/` 全绿、无警告。

## 十六、风险与已知限制

- **网络依赖**：`baostock` / `akshare` 都需要联网；测试全部用 fake，真实抓取要手动冒烟。
  akshare 上游改版会改函数名（2026 曾发生），故 baostock 为主源。
- **breadth 截止 2025-03-31**：之后区间没有历史广度表，信号层会显式报错；
  阶段 2 要每日自动跑，需要接在线广度（后续）。
- **ST 近似**：本地 CSV 无 ST 标识，跌停家数按阈值近似（见 9.2）。
- **分时规则未评估**：尾盘绝技的确认、打底仓、精确止盈、保本出局未纳入第一版，
  写进 `unevaluated_rules`，报告可见。
- **复权口径差**：baostock 前复权与 akshare 前复权在个别除权日可能略有差异，
  报告记录来源与基准日便于复核。
- **引擎改动风险**：新增盘中价列必须保证无列时行为不变；由既有 331 测试兜底。

## 十七、留给实现者的部分（由实现者按常规决定）

- 具体函数内部实现与行数；`sources.py` 里重试次数（建议 2 次）与超时。
- 缓存文件具体列顺序；CSV 压缩与否。
- 组合回测里权重漂移的容差（建议 1e-6）。
- 报告中新增字段的排版顺序。
- 测试夹具的具体构造。

## 十八、由用户已经决定的部分

- 方案 A（自研引擎 + baostock 主 + akshare 备 + 自写信号 + quantstats 口径借鉴）。
- 阶段 1 范围（闭环验证）：数据、信号求值、止损止盈、多标的组合、短线/中线/长线归类。

## 十九、实现者默认（请你核对，不合适就改）

1. **SignalSpec 文件**：`stages/<name>.signal.json`，与公式 JSON 同目录；`formula`
   字段指向公式文件并校验 timing/flag 一致。
2. **表达式语言**：受限 Python 表达式 + 白名单函数（`ma/ema/shift/count/abs/min/max`），
   受限 `eval` + AST 校验；非网络输入，仅本地配置文件。
3. **`signal` 语义**：1=目标持有 / 0=目标空仓（由状态机生成，兼容引擎既有语义）。
4. **止盈/止损**：引擎新增可选 `take_profit_price`/`stop_loss_price` 列；同日双触发
   止损优先；跌停不卖、涨停照常卖。
5. **广度表**：`data/derived/breadth.csv`，口径按 spec 默认决定 3；ST 近似按阈值。
6. **数据缓存**：`data/cache/{asset}/{code}.csv`；`--refresh` 强制重抓；命中按区间覆盖。
7. **组合回测**：默认月末再平衡、次日开盘成交、整手、成本模型同一份。
8. **短线/中线/长线**：阈值 5 / 60 交易日（中位持仓）。
9. **尾盘绝技 signal spec**：只绑定日线可量化子集；未评估 4 类规则逐条列出。
10. **新 CLI 放 `bubble/pipeline.py`**，旧 `bubble/main.py` 参数契约不动。
11. **振幅/止盈价**：振幅 = `(high-low)/prev_close`；基准 = 前 7 个交易日（剔除
    成交量 > 1.5×中位数的放量日）振幅中位数；挂单价 = `open × (1 + 基准)`。
12. **组合首次建仓**：首个交易日开盘按目标权重买入；以后月末收盘算漂移、次日开盘调仓。
13. **止盈/止损后防重入**：引擎进入 latch，`signal==1` 不再买入直到 `signal` 回到 0 后再出现 1。
14. **预热**：pipeline 多取 60 个交易日后裁剪；不足则在报告写明。
15. **board/ST**：按代码前缀写 board 列，baostock `isST=1` 标 `ST`；ETF 归主板档。
