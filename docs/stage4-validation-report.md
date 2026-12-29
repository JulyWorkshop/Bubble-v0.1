# Bubble V0.1 Stage 4 真实验证报告（Task 8）

> 生成日期：2026-12-21（Asia/Shanghai）；执行：Task 8 验证子代理。  
> 验证对象：`bubble/stage4/` CLI（`validate` / `stock-backtest` / `etf-backtest`）、本地 5368 只股票 + 指数 + 广度 + 4 只 ETF 缓存、全量测试套件。  
> **声明**：本报告全部数字来自本次真实运行输出（CLI stdout / `summary.json` / CSV / 测试输出），未手工伪造或调整；历史样本内回测不构成收益承诺或投资建议。示例 stage 是格式与流程示例（`仅示例，非推荐`），**本次全市场运行结果均为近全亏，且已定位为示例规则 + 默认成本口径的真实结果（不是引擎/数据失败）**，详见 §5.4；不能据此推断策略有效性。

## 0. 结论摘要

| 验证项 | 结果 | 证据 |
|---|---|---|
| 示例 stage 静态校验（CLI `validate --json`） | **2/2 通过**：`ma_cross_volume`、`breakout_20` 均 exit 0、`ok=true`、`errors=[]`；另构造的非法 `timing` 字段样例 exit 2、`ok=false` | [validate/](superpowers/plans/phase4-briefs/validation-artifacts/stage4/validate/)、§3 |
| qfq 抽样（vs baostock 前复权，归一化 close） | **24/24 只完成比较，全部 ≤ 1e-4**；最大相对偏差 **1.6432e-05**（sz300059，2010-07-13），各股最大偏差的中位数 **1.2181e-06**；覆盖沪深主板/创业板/科创板，区间 2010-01-04 ~ 2025-03-31 | [qfq_sample/](superpowers/plans/phase4-briefs/validation-artifacts/stage4/qfq_sample/)、§4 |
| 全市场 `ma_cross_volume`（默认 2010-01-04~2025-03-31、100,000、**未用 `--codes`**） | exit 0；5368 只、3700 个交易日；候选 382,537 / 买 4,872 / 卖 4,871；期末权益 **1,565.90**、总收益 **-98.43%**、年化 **-23.86%**、MDD **98.43%**；wall **213.17s**、峰值 RSS **1,155.2 MB** | [stock_ma_cross_volume/](superpowers/plans/phase4-briefs/validation-artifacts/stage4/stock_ma_cross_volume/)、§5 |
| 全市场 `breakout_20`（同样全市场口径） | exit 0；5368 只、3700 个交易日；候选 991,671 / 买 3,966 / 卖 3,966；期末权益 **34.60**、总收益 **-99.97%**、年化 **-40.70%**、MDD **99.97%**；wall **210.14s**、峰值 RSS **1,077.7 MB** | [stock_breakout_20/](superpowers/plans/phase4-briefs/validation-artifacts/stage4/stock_breakout_20/)、§5 |
| 真实 ETF 4 只对比（2014-01-02~2025-03-31） | exit 0；4 只各 2733 个交易日；与 Task 4 报告 14 个数值字段 × 4 只按展示精度全部一致（最大绝对差 0）；sh518880 总收益 **1.904137**、MDD **0.204528**、净总收益 **1.891044** | [etf/](superpowers/plans/phase4-briefs/validation-artifacts/stage4/etf/)、§6 |
| 全量测试 `pytest -q -W error tests` | **2960 passed in 66.96s**（exit 0，无 failed/警告；外层 wall 68.53s）；报告写入后最终复跑 **2960 passed in 61.84s**（exit 0）；controller 独立运行为 `2960 passed in 67.33s`，测试数一致 | [tests/pytest_full.txt](superpowers/plans/phase4-briefs/validation-artifacts/stage4/tests/pytest_full.txt)、[pytest_full_final.txt](superpowers/plans/phase4-briefs/validation-artifacts/stage4/tests/pytest_full_final.txt)、§7 |
| 数据与账本保护 | 运行前后快照一致（除时间戳）：`stock data/` 5368 文件 / 12,188,913 行 / 聚合 SHA256 不变；index、breadth、ETF 缓存 SHA256 不变；`data/portfolio`、`data/paper` 不存在；`data/` 顶层仍仅 `cache`、`derived` | [data_immutability_check.json](superpowers/plans/phase4-briefs/validation-artifacts/stage4/data_immutability_check.json)、§7.2 |
| 阻塞性问题 | **无 CLI/引擎 bug 阻塞真实运行**；baostock 第三方库与 pandas 3.1 不兼容仅在验证脚本侧以分页 API 绕过（不改产品代码）。**重要发现**：两个示例策略在全市场 + 默认成本下均近全亏（成本主导），详见 §5.4；README/runbook/本报告已如实披露，示例非推荐（Task 8 未改示例/成本参数） | §4.2、§5.4、§8、`task-8-report.md` |

**一句话结论**：Stage 4 工程链路（校验 → qfq 数据 → 全市场模拟 → ETF → 输出/测试）已在真实数据上跑通且证据一致；**示例策略本身在默认成本/整手/最低佣金下不可用（近全亏），这不是本次验收失败或引擎错误，但必须作为结果如实呈现**。

## 1. 环境与数据来源

- 工作区：`C:\Users\July Workshop\Desktop\Target\Bubble V0.1`（非 git，无 git 操作）。
- 解释器：`C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe`；实测 `Python 3.13.14`、`pandas 3.1.2`、`numpy 2.5.5`；`baostock` 来自用户环境（仅验证脚本使用，产品代码不依赖/不联网）。
- CLI 帮助：`& $py -X utf8 -m bubble.stage4 --help` exit 0；子命令恰为 `validate` / `stock-backtest` / `etf-backtest`（帮助文本见 [validate/cli_help.txt](superpowers/plans/phase4-briefs/validation-artifacts/stage4/validate/cli_help.txt)）。
- 本次只读真实数据；未修改 `stock data/`、`data/`、产品代码、配置、测试、旧文档、runbook、design、plan、ledger。
- 运行产物写入 `output/stage4/task8_ma_cross_volume_20261221/`、`output/stage4/task8_breakout_20_20261221/`、`output/stage4/task8_etf_20261221/`，再复制到 `docs/superpowers/plans/phase4-briefs/validation-artifacts/stage4/`（复制后逐字节一致，见 [copy_checks.json](superpowers/plans/phase4-briefs/validation-artifacts/stage4/copy_checks.json)）；未直接向 `docs/` 写回测输出。

### 1.1 数据快照（运行前；运行后复核一致）

快照脚本：`validation-artifacts/stage4/scripts/data_snapshot.py`；完整 JSON：[data_snapshot/data_snapshot.json](superpowers/plans/phase4-briefs/validation-artifacts/stage4/data_snapshot/data_snapshot.json)，逐文件清单：[stock_data_manifest.csv](superpowers/plans/phase4-briefs/validation-artifacts/stage4/data_snapshot/stock_data_manifest.csv)。

| 数据 | 路径 | 规模 / 覆盖 | SHA256 / 摘要 |
|---|---|---|---|
| 本地股票 CSV | `stock data/` | **5368** 个 CSV；**12,188,913** 行（不含表头）；2,449,942,335 字节（约 2.28 GiB）；mtime 2025-04-09 18:50:34 ~ 21:34:26 | 逐文件 SHA256 见清单；文件名+大小+SHA256 聚合 **`b6019a4a60e449c8ed47a23f1cad6be0f4d6cf1a974cb74aad9d954ad0bf4dfa`** |
| 上证指数缓存 | `data/cache/index/sh000001.csv` | **3700** 行，2010-01-04 ~ 2025-03-31；列含 `date,open,high,low,close,volume,prev_close,...` | `26e9d05ff8ee2d6a8512c73e8028b3c508d8cbb5918109bebd1dd16a6d5e974b` |
| 市场广度 | `data/derived/breadth.csv` | **3700** 行，2010-01-04 ~ 2025-03-31；列 `date,up_count,limit_down_count,total`；旧固定阈值口径 | `6f5c57668a515ed88dd34e0a9a062b426f1b8684820afc1a1670395ef83b3d13` |
| ETF 缓存（4 只） | `data/cache/etf_bs/*.csv` | sh518880 / sh511010 / sh510300 / sh510880 各 **2733** 行，2014-01-02 ~ 2025-03-31 | 见 [data_snapshot.json](superpowers/plans/phase4-briefs/validation-artifacts/stage4/data_snapshot/data_snapshot.json) `etf_cache`（四只 SHA256 均在 [data_immutability_check.json](superpowers/plans/phase4-briefs/validation-artifacts/stage4/data_immutability_check.json) 中核对不变） |
| 辅助股票缓存 | `data/cache/stock/` | 22 个 baostock 文件（约 2023–2025，每文件 378–402 行）；**仅辅助**，不作本次 qfq 主验收 | 22 个 SHA256 前后不变（快照 `stock_cache_helper`） |

补充：
- 全市场两次运行的实际交易日历均为 **3700** 天、首末 2010-01-04 / 2025-03-31；`stocks_in_universe = 5368`、`stocks_simulated = 5368`、跳过 0——与数据快照的 5368 文件一致。
- `ma_cross_volume` 表达式引用 `market_close`，`require_index=True`，实际使用 `sh000001`（3700 行完整覆盖）；`require_breadth=False`，**未使用** `breadth.csv`。`breakout_20` 既不使用指数也不使用广度（`open_condition` 为常量 `1 == 1`）。
- 本地 qfq 为“前收盘价链式近似、末日锚定”，不是 baostock/交易所逐分前复权；§4 专门做了样本对照。

## 2. 方法与命令

统一使用项目解释器，设置 `PYTHONIOENCODING=utf-8`，命令均在 workspace 根执行：

```powershell
$py = 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe'

# 1) 示例校验（不写文件）
& $py -X utf8 -m bubble.stage4 validate stages/generated/examples/ma_cross_volume.stage.json --json
& $py -X utf8 -m bubble.stage4 validate stages/generated/examples/breakout_20.stage.json --json

# 2) 全市场股票回测（不传 --codes；输出目录必须尚不存在）
& $py -X utf8 -m bubble.stage4 stock-backtest `
  --stage stages/generated/examples/ma_cross_volume.stage.json `
  --start 20100104 --end 20250331 --capital 100000 `
  --out output/stage4/task8_ma_cross_volume_20261221

& $py -X utf8 -m bubble.stage4 stock-backtest `
  --stage stages/generated/examples/breakout_20.stage.json `
  --start 20100104 --end 20250331 --capital 100000 `
  --out output/stage4/task8_breakout_20_20261221

# 3) ETF 4 只对比（默认 codes 等价显式写法）
& $py -X utf8 -m bubble.stage4 etf-backtest `
  --codes 518880,511010,510300,510880 `
  --start 20140102 --end 20250331 --capital 100000 `
  --out output/stage4/task8_etf_20261221

# 4) 全量测试（最终、全部真实运行之后）
& $py -X utf8 -m pytest -q -W error tests
```

- 全市场两次运行由 `scripts/run_stock_measured.py` 以子进程调用上述 CLI，`psutil` 每 **0.25s** 采样 CLI 进程树 RSS，记录 wall time、退出码、stdout/stderr；`measurement.json` 保存在各自 artifacts 子目录中。两次运行**顺序执行、不并行**（qfq 网络脚本与一次约 1.6s 的 ETF 命令曾在 `ma_cross_volume` 运行期间短暂并行，见 §8 测量口径；`breakout_20` 独占运行）。
- 运行后用 `scripts/summarize_stock.py` 从 CSV 重新计算 `performance_metrics`、`yearly_performance`、`round_trip_stats` 并核对恒等式（30 项/次，全部通过）；`scripts/ma_root_cause.py` / `breakout_root_cause.py` 复算费用/毛盈亏拆解；`scripts/data_snapshot.py` 二次快照并用 `scripts/finalize_evidence.py` 做前后比对与哈希清单。
- 所有真实运行均已结束后才写入本报告与 `task-8-report.md`；未改产品/测试代码。

## 3. 示例 stage 校验（CLI `validate --json`）

| Stage | 命令退出码 | stdout（`--json`） | stderr | 产物 |
|---|---:|---|---|---|
| `ma_cross_volume` | **0** | `{"ok": true, "stage_id": "ma_cross_volume", "errors": [], "warnings": []}` | 空 | [ma_cross_volume.stdout.json](superpowers/plans/phase4-briefs/validation-artifacts/stage4/validate/ma_cross_volume.stdout.json)、[stderr](superpowers/plans/phase4-briefs/validation-artifacts/stage4/validate/ma_cross_volume.stderr.txt) |
| `breakout_20` | **0** | `{"ok": true, "stage_id": "breakout_20", "errors": [], "warnings": []}` | 空 | [breakout_20.stdout.json](superpowers/plans/phase4-briefs/validation-artifacts/stage4/validate/breakout_20.stdout.json)、[stderr](superpowers/plans/phase4-briefs/validation-artifacts/stage4/validate/breakout_20.stderr.txt) |

附加错误路径证据（非要求项，用于确认 `--json` 机器可读错误）：
- 在 `validate/invalid_case/ma_cross_volume.stage.json` 加入非法顶层字段 `timing` 后，CLI exit **2**；stdout 为一行 JSON `{"ok": false, "stage_id": "ma_cross_volume", "errors": [{"path": "timing", "message": "未知顶层字段 'timing'；..."}], "warnings": []}`，stderr 为 `错误：stage 校验失败（1 项错误）...`；见 [invalid_case/](superpowers/plans/phase4-briefs/validation-artifacts/stage4/validate/invalid_case/)。
- `validate` 不联网、不写文件；未创建任何输出目录。

## 4. qfq 抽样对比（本地链式前复权 vs baostock 前复权）

### 4.1 方法

- 本地序列：`bubble.stage4.local_data.LocalMarket.load_stock(code)` 的 qfq `close`（全历史，锚定 2025-03-31 原始价；本地前收链式近似）。
- 参考序列：baostock `query_history_k_data_plus(code, "date,close", start_date="2010-01-01", end_date="2025-03-31", frequency="d", adjustflag="2")` 的 **前复权** `close`；请求区间 2010-01-01 ~ 2025-03-31。
- 归一化：对每只股票取与本地共同交易日，分别除以**最后一个共同交易日**的 close，得到 `local_norm`、`bs_norm`；逐日 `abs_rel_diff = |local_norm / bs_norm - 1|`；记录每只最大/平均/99 分位相对偏差、最大偏差日期、是否 ≤1e-4。
- 样本：**24 只**（沪市主板 sh60 8 只、深市主板 sz00 6 只、创业板 sz30 5 只、科创板 sh688 5 只），覆盖 2010-01-04 起及 2010-05-28 / 2011-06-30 / 2010-03-19 / 2010-09-28 / 2018-06-11 / 2018-10-16 / 2019-07-22 / 2019-09-30 / 2019-11-18 / 2020-06-10 / 2020-07-16 等不同上市年份；本地全部 24 只均覆盖至 2025-03-31。
- 证据：汇总 [qfq_sample_summary.json](superpowers/plans/phase4-briefs/validation-artifacts/stage4/qfq_sample/qfq_sample_summary.json) / [CSV](superpowers/plans/phase4-briefs/validation-artifacts/stage4/qfq_sample/qfq_sample_summary.csv)；逐日对比 [series/](superpowers/plans/phase4-briefs/validation-artifacts/stage4/qfq_sample/series/)；baostock 原始返回 [baostock_raw/](superpowers/plans/phase4-briefs/validation-artifacts/stage4/qfq_sample/baostock_raw/)；逐只 `bs_raw_sha256` 在汇总 CSV 中。
- 完整 24 行明细表同时保存在 [supporting_tables.md](superpowers/plans/phase4-briefs/validation-artifacts/stage4/supporting_tables.md)。

### 4.2 结果汇总

| 指标 | 结果 |
|---|---|
| 请求/实际比较/失败 | **24 / 24 / 0** |
| 板块覆盖 | 沪市主板 sh60（8）、深市主板 sz00（6）、创业板 sz30（5）、科创板 sh688（5） |
| 共同交易日范围 | 2010-01-04 ~ 2025-03-31（逐股首个共同日 2010-01-04 ~ 2020-07-16；全部 24 只末个共同日均为 2025-03-31） |
| 共同交易日数 | 1,141 ~ 3,694（合计 70,991；本地行合计 70,991，均在 baostock 日期集合内） |
| 归一化最大相对偏差（全样本） | **1.6432e-05**（`sz300059`，2010-07-13） |
| 各股最大偏差的中位数 | **1.2181e-06** |
| 超 1e-4 的股票数 | **0**（目标 ≤1e-4 全部通过） |
| 各板块最大偏差 | 创业板 1.643e-05；深市主板 8.939e-06；沪市主板 4.596e-06；科创板 7.944e-07 |
| 逐日序列摘要哈希 | `series_digest_sha256 = e5582eb6ea2c38425d47ded122989707087e19e699478119096f8e57a20d04ee` |
| 一次完整 24 只查询耗时 | 118.7 s（不含随后 2 只补查；网络环境相关） |

| 代码 | 板块 | 本地区间 | 共同交易日 | 归一化最大相对偏差 | 最大偏差日期 | 平均绝对相对偏差 | ≤1e-4 |
|---|---|---|---:|---:|---|---:|:---:|
| sz300015 | 创业板 sz30 | 2010-01-04 ~ 2025-03-31 | 3676 | 1.633e-05 | 2010-04-19 | 3.316e-06 | 是 |
| sz300059 | 创业板 sz30 | 2010-03-19 ~ 2025-03-31 | 3586 | 1.643e-05 | 2010-07-13 | 2.410e-06 | 是 |
| sz300124 | 创业板 sz30 | 2010-09-28 ~ 2025-03-31 | 3501 | 4.033e-06 | 2010-09-28 | 7.111e-07 | 是 |
| sz300750 | 创业板 sz30 | 2018-06-11 ~ 2025-03-31 | 1651 | 1.278e-06 | 2020-06-08 | 6.420e-07 | 是 |
| sz300760 | 创业板 sz30 | 2018-10-16 ~ 2025-03-31 | 1567 | 6.496e-07 | 2024-03-29 | 2.938e-07 | 是 |
| sh600000 | 沪市主板 sh60 | 2010-01-04 ~ 2025-03-31 | 3653 | 1.644e-06 | 2010-06-28 | 5.620e-07 | 是 |
| sh600030 | 沪市主板 sh60 | 2010-01-04 ~ 2025-03-31 | 3660 | 1.019e-06 | 2016-03-22 | 5.957e-07 | 是 |
| sh600036 | 沪市主板 sh60 | 2010-01-04 ~ 2025-03-31 | 3679 | 1.158e-06 | 2018-04-02 | 5.563e-07 | 是 |
| sh600276 | 沪市主板 sh60 | 2010-01-04 ~ 2025-03-31 | 3693 | 4.596e-06 | 2010-06-08 | 1.344e-06 | 是 |
| sh600519 | 沪市主板 sh60 | 2010-01-04 ~ 2025-03-31 | 3694 | 7.965e-07 | 2011-08-05 | 3.498e-07 | 是 |
| sh600887 | 沪市主板 sh60 | 2010-01-04 ~ 2025-03-31 | 3661 | 3.235e-06 | 2010-03-22 | 9.202e-07 | 是 |
| sh601318 | 沪市主板 sh60 | 2010-01-04 ~ 2025-03-31 | 3646 | 1.402e-06 | 2010-09-07 | 4.146e-07 | 是 |
| sh601888 | 沪市主板 sh60 | 2010-01-04 ~ 2025-03-31 | 3634 | 1.584e-06 | 2016-06-27 | 6.272e-07 | 是 |
| sz000001 | 深市主板 sz00 | 2010-01-04 ~ 2025-03-31 | 3630 | 1.523e-06 | 2013-01-25 | 4.427e-07 | 是 |
| sz000002 | 深市主板 sz00 | 2010-01-04 ~ 2025-03-31 | 3545 | 5.769e-07 | 2014-12-11 | 3.266e-07 | 是 |
| sz000725 | 深市主板 sz00 | 2010-01-04 ~ 2025-03-31 | 3684 | 8.683e-07 | 2021-08-25 | 2.851e-07 | 是 |
| sz000858 | 深市主板 sz00 | 2010-01-04 ~ 2025-03-31 | 3636 | 1.022e-06 | 2010-03-03 | 4.927e-07 | 是 |
| sz002415 | 深市主板 sz00 | 2010-05-28 ~ 2025-03-31 | 3549 | 8.939e-06 | 2010-06-08 | 7.589e-07 | 是 |
| sz002594 | 深市主板 sz00 | 2011-06-30 ~ 2025-03-31 | 3328 | 2.009e-06 | 2023-08-07 | 7.541e-07 | 是 |
| sh688012 | 科创板 sh688 | 2019-07-22 ~ 2025-03-31 | 1380 | 7.944e-07 | 2023-10-10 | 4.700e-07 | 是 |
| sh688036 | 科创板 sh688 | 2019-09-30 ~ 2025-03-31 | 1331 | 7.667e-07 | 2024-01-16 | 2.925e-07 | 是 |
| sh688111 | 科创板 sh688 | 2019-11-18 ~ 2025-03-31 | 1301 | 5.768e-07 | 2022-05-26 | 2.212e-07 | 是 |
| sh688599 | 科创板 sh688 | 2020-06-10 ~ 2025-03-31 | 1165 | 4.532e-07 | 2022-06-27 | 2.047e-07 | 是 |
| sh688981 | 科创板 sh688 | 2020-07-16 ~ 2025-03-31 | 1141 | 0.000e+00 | 2020-07-16 | 0.000e+00 | 是 |

**解读与偏差原因**：本地 qfq 用“原始前收盘价 / 上一原始收盘价”向后累乘，baostock 用其官方前复权因子；二者复权链的数值基础和现金分红处理并非逐分一致，因此归一化后存在 1e-6 ~ 1.6e-5 级差异（与设计预期的约 1e-5 级一致）。该验证仅证明 **24 只样本**在 2010–2025 的归一化 close 形状满足目标，不代表 5368 只全量或 OHLC 逐分一致；本次未修改任何本地数据或缓存。

**网络与第三方库故障（如实记录）**：
1. baostock 0.8.x 的 `ResultData.get_data()` 内部调用 `DataFrame.append`，在 pandas 3.1 下对多页结果抛 `AttributeError: 'DataFrame' object has no attribute 'append'`。首次脚本运行 8/24 成功、16 只失败（其中 1 只为 `10002007 网络接收错误`），证据保留在 [attempt1_console_failed_get_data.txt](superpowers/plans/phase4-briefs/validation-artifacts/stage4/qfq_sample/attempt1_console_failed_get_data.txt)、[attempt1_summary_partial.json](superpowers/plans/phase4-briefs/validation-artifacts/stage4/qfq_sample/attempt1_summary_partial.json)。**处理**：验证脚本改用 baostock 公开的 `next()` / `get_row_data()` 分页 API 逐页读取（未改任何产品代码或依赖），随后 24 只全部成功。
2. 正式 24 只运行中，`sh600000` 与 `sz002594` 首次仅返回 2000 行首页（末日期分别 2018-03-27 / 2019-09-16，系 `next()` 在翻页网络请求失败时静默返回 False），其余 22 只均达到 2025-03-31。**处理**：对这两只做补查并强制校验“末共同日 == 2025-03-31、行数完整”；补查成功（sh600000 3700 行、sz002594 3340 行），汇总结果与 `series/` 已用完整序列重算（`supplement_note` 记录于 `qfq_sample_summary.json`）。若不补查，这两只的偏差仍只有 1e-6~2e-6，但覆盖会少 6–7 年；最终表为补查后的完整结果。
3. 最终 24 只两两比较均成功、无失败；网络环境为本地当前可访问 baostock，未来复现可能受网络/接口变化影响。`baostock_raw/` 保存了每只的 `date,close` 原始返回（SHA256 在汇总 CSV 中），可离线复核比较过程。

## 5. 真实全市场股票回测（默认区间、100,000 元、全市场口径）

### 5.1 运行事实与资源

两次命令均为 `stock-backtest` 默认全市场（**未传 `--codes`**）、`--start 20100104 --end 20250331 --capital 100000`；CLI stdout 明示“范围：全市场口径（数据目录内全部股票）”，`report.md` §1 范围为“全市场口径”，`data_summary.stocks_in_universe=5368`。

| 项目 | `ma_cross_volume` | `breakout_20` |
|---|---|---|
| Stage 名称 | 示例：均线金叉放量（仅示例，非推荐） | 示例：20 日高点突破（仅示例，非推荐） |
| 输出目录（相对 workspace） | `output/stage4/task8_ma_cross_volume_20261221` | `output/stage4/task8_breakout_20_20261221` |
| 开始 ~ 结束（Asia/Shanghai） | 2026-12-21 22:48:42 ~ 22:52:16 | 2026-12-21 22:53:12 ~ 22:56:42 |
| 退出码 / stderr | **0** / 空 | **0** / 空 |
| 实测 wall time | **213.17 s**（3 分 33 秒） | **210.14 s**（3 分 30 秒） |
| 峰值 RSS（psutil 0.25s 采样，含进程树与 Python/pandas 基础内存） | **1,155.2 MB**（1,211,367,424 字节；815 次采样；单进程） | **1,077.7 MB**（1,130,000,384 字节；806 次采样；单进程） |
| 产物 | 7 个文件（summary/report + 5 CSV）；`candidates.csv` 25,855,308 B、`trades.csv` 1,133,871 B | 7 个文件；`candidates.csv` 66,452,841 B、`trades.csv` 925,048 B |
| 测量文件 | [measurement.json](superpowers/plans/phase4-briefs/validation-artifacts/stage4/stock_ma_cross_volume/measurement.json) | [measurement.json](superpowers/plans/phase4-briefs/validation-artifacts/stage4/stock_breakout_20/measurement.json) |

> 说明：Task 5 曾按 200 只基准外推 6–7 分钟/0.7–1.2GB；本次全市场实测约 **3.5 分钟**、峰值约 **1.1GB**，在预期量级内且快于外推。耗时受机器负载/候选数影响；`ma_cross_volume` 运行期间曾有 qfq 网络脚本与 1.6s 的 ETF 命令短暂并行（`breakout_20` 为独占运行）；两次 wall 基本一致。

### 5.2 指标与计数（“全市场两次运行”完整表）

> 数值来自实际 `summary.json`；`analysis.json` 已用 CSV 独立重算 `performance_metrics`、`yearly_performance`、`round_trip_stats` 并核对全部 30 项一致性检查（均通过）。表格保存于 [supporting_stock_tables.md](superpowers/plans/phase4-briefs/validation-artifacts/stage4/supporting_stock_tables.md)。

| 项目 | ma_cross_volume | breakout_20 |
|---|---|---|
| 实际区间（交易日） | 2010-01-04 ~ 2025-03-31（3700） | 2010-01-04 ~ 2025-03-31（3700） |
| 股票池 / 参与模拟 / 跳过空 / 跳过无区间行情 | 5368 / 5368 / 0 / 0 | 5368 / 5368 / 0 / 0 |
| initial_capital | 100000.00 | 100000.00 |
| final_equity | **1565.90** | **34.60** |
| total_return | **-98.4341%** | **-99.9654%** |
| annualized_return（自然日 365） | **-23.8590%** | **-40.7014%** |
| max_drawdown | **98.4341%**（峰：初始资金基线；谷：2021-01-28） | **99.9654%**（峰：初始资金基线；谷：2013-01-11） |
| annualized_volatility | 7.7420% | 12.9276% |
| calmar | -0.2424 | -0.4072 |
| candidates_total | 382537 | 991671 |
| buys / sells | 4872 / 4871 | 3966 / 3966 |
| selected | 4872 | 3966 |
| skipped_unaffordable | 310701 | 921573 |
| skipped_not_selected | 66964 | 66132 |
| blocked_closes / take_profits / stops / buys | 7 / 0 / 0 / 0 | 4 / 0 / 0 / 0 |
| nonfinite_events | 0 | 0 |
| round_trips / wins / losses | 4871 / 114 / 4757 | 3966 / 37 / 3929 |
| win_rate | 2.3404% | 0.9329% |
| total_profit（净，完整往返） | -98427.59 | -99965.40 |
| avg_profit / avg_return | -20.21 / -1.5085% | -25.21 / -1.6020% |
| profit_factor | 0.2003 | 0.0725 |
| end_positions_count | 1 | 0 |
| end_positions_without_recent_bar | `["sh600553"]` | `[]` |
| require_index / require_breadth | True / False | False / False |
| 一次一致性核对（analysis.json） | 30/30 通过 | 30/30 通过 |
| 实测 wall / peak RSS | 213.17 s / 1155.2 MB | 210.14 s / 1077.7 MB |

- `summary.json` 严格 JSON（`allow_nan=False` 可解析）；`metrics` / `yearly` / `trade_stats` 重算与 summary 完全一致；`daily_equity` 3700 行，`equity = cash + market_value`（最大误差 < 0.01），cash 全程 ≥ 0，equity > 0；`buys - sells = 期末持仓数`；买入均为 100 股整数倍；`report.md` 范围行为“全市场口径”。
- 计数恒等式：`candidates_total = selected + skipped_unaffordable + skipped_not_selected`（382537 = 4872 + 310701 + 66964；991671 = 3966 + 921573 + 66132）；`selected = buys + blocked_buys`；`nonfinite_events = nonfinite_by_rule` 各项之和 = 0。
- 候选原因分布：ma `unaffordable=310701, not_selected_score=66964, selected=4872`；breakout `unaffordable=921573, not_selected_score=66132, selected=3966`；`blocked_buy=0`。`bonus_score` 仅取 0/1/2（`detect_patterns` 口径）。
- 非有限事件：两次均 0（`nonfinite_by_rule` 全 0、`nonfinite_examples=[]`、`strict_nonfinite=false`）；未触发 `--strict-nonfinite`。
- 警告（`warnings`）：`ma_cross_volume` 2 条——（a）7 次已触发退出因跌停/成交价限制被阻断（不穿透、次日重评；`blocked_closes=7`）；（b）期末持仓 `sh600553` 在区间结束前已无新行情（按 2011-02-01 最后收盘 14.98 估值 1498.00，未强制平仓）。`breakout_20` 1 条——4 次已触发退出被阻断（`blocked_closes=4`）。无其它警告（广度未使用，无旧口径 warning）。
- 零成交/全亏排查：两次均**非 0 成交**（4,872 / 3,966 笔买入）；全亏根因见 §5.4，不是数据读取失败、不是候选恒等式异常，也不是 `nonfinite` 路径。

### 5.3 年度表现（两次全市场真实运行）

| 年份 | ma 起始权益 | ma 期末权益 | ma 年度收益 | ma 年内MDD | ma 日数 | breakout 起始权益 | breakout 期末权益 | breakout 年度收益 | breakout 年内MDD | breakout 日数 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2010 | 100000.00 | 35427.12 | -64.5729% | 64.5729% | 242 | 100000.00 | 10503.91 | -89.4961% | 89.4961% | 242 |
| 2011 | 35427.12 | 15087.46 | -57.4127% | 58.5889% | 244 | 10503.91 | 269.31 | -97.4361% | 97.4361% | 244 |
| 2012 | 15087.46 | 6173.69 | -59.0807% | 59.0807% | 243 | 269.31 | 44.95 | -83.3107% | 83.3107% | 243 |
| 2013 | 6173.69 | 2021.04 | -67.2636% | 68.5564% | 238 | 44.95 | 34.60 | -23.0157% | 23.0157% | 238 |
| 2014 | 2021.04 | 1588.57 | -21.3982% | 21.3982% | 245 | 34.60 | 34.60 | 0.0000% | 0.0000% | 245 |
| 2015 | 1588.57 | 1588.57 | 0.0000% | 0.0000% | 244 | 34.60 | 34.60 | 0.0000% | 0.0000% | 244 |
| 2016 | 1588.57 | 1588.57 | 0.0000% | 0.0000% | 244 | 34.60 | 34.60 | 0.0000% | 0.0000% | 244 |
| 2017 | 1588.57 | 1588.57 | 0.0000% | 0.0000% | 244 | 34.60 | 34.60 | 0.0000% | 0.0000% | 244 |
| 2018 | 1588.57 | 1588.57 | 0.0000% | 0.0000% | 243 | 34.60 | 34.60 | 0.0000% | 0.0000% | 243 |
| 2019 | 1588.57 | 1588.57 | 0.0000% | 0.0000% | 244 | 34.60 | 34.60 | 0.0000% | 0.0000% | 244 |
| 2020 | 1588.57 | 1577.97 | -0.6676% | 0.6676% | 243 | 34.60 | 34.60 | 0.0000% | 0.0000% | 243 |
| 2021 | 1577.97 | 1565.90 | -0.7651% | 0.7651% | 243 | 34.60 | 34.60 | 0.0000% | 0.0000% | 243 |
| 2022 | 1565.90 | 1565.90 | 0.0000% | 0.0000% | 242 | 34.60 | 34.60 | 0.0000% | 0.0000% | 242 |
| 2023 | 1565.90 | 1565.90 | 0.0000% | 0.0000% | 242 | 34.60 | 34.60 | 0.0000% | 0.0000% | 242 |
| 2024 | 1565.90 | 1565.90 | 0.0000% | 0.0000% | 242 | 34.60 | 34.60 | 0.0000% | 0.0000% | 242 |
| 2025 | 1565.90 | 1565.90 | 0.0000% | 0.0000% | 57 | 34.60 | 34.60 | 0.0000% | 0.0000% | 57 |

> 年度 MDD 以上年末/初始资金为起始基线；年度收益与 MDD 同基数。2015 年之后的“0.0000%”不是年度计算错误，而是当年无成交（见 §5.4）。两次年度日数合计均为 3700。

### 5.4 结果合理性排查：为何全市场示例近全亏？

**结论先说**：两次结果都在现有规则/成本下可复算、恒等式一致、无数据读取失败或 nonfinite 事件；近全亏的主要来源是**示例策略的 `close_condition`（down at `entry_price`）几乎逐日触发**，叠加 **100 股整手 + 最低 5 元/笔佣金 + 0.1% 滑点 + 0.3% 佣金率** 的 `DEFAULT_PARAMS`，使每笔平均净亏约 1.5%–1.6%；随后账户现金耗尽/被长期无行情持仓占用，无法再交易。**未发现公式/引擎 bug 的证据；Task 8 未改示例、成本或代码。**

| 拆解项 | ma_cross_volume | breakout_20 |
|---|---:|---:|
| 买入 / 卖出笔数 | 4,872 / 4,871 | 3,966 / 3,966 |
| 买入名义金额（price × shares 合计） | 7,499,046.45 | 6,529,698.49 |
| 卖出名义金额 | 7,475,011.01 | 6,494,225.06 |
| 买入费用合计（`cost` 列） | 36,106.98 | 30,674.46 |
| 卖出费用合计 | 39,789.69 | 33,817.51 |
| **费用合计** | **75,896.67** | **64,491.97** |
| 费用 / 初始资金 | **75.90%** | **64.49%** |
| 费用 / 总亏损（100,000 − 期末权益） | **77.10%** | **64.51%** |
| 毛实现盈亏（不含费用，卖出名义 − 已平仓买入名义） | -22,537.44 | -35,473.43 |
| 未实现盈亏（期末持仓按最后收盘 vs 买入名义） | 0.00 | 0.00 |
| 恒等式：100,000 + 毛实现 + 未实现 − 费用 = 期末权益 | 100000 − 22537.44 − 75896.67 = **1,565.90** | 100000 − 35473.43 − 64491.97 = **34.60** |
| 中位买入名义金额 | 1,321.90 | 1,340.99 |
| 买入 100 股（最小整手）笔数 | 1,672 / 4,872 | 1,416 / 3,966 |
| 平均买入费用 / 平均卖出费用 | 7.41 / 8.17 | 7.73 / 8.53 |
| 卖出原因：close_condition / take_profit / stop_loss | 4,756 / 113 / 2 | 3,929 / 37 / 0 |
| 持有 1 个有效交易日即卖出的笔数 | 4,648 / 4,871（95.4%） | 3,816 / 3,966（96.2%） |
| close_condition 平均毛收益（price/entry_price−1） | -0.5774% | -0.5911% |
| take_profit 平均毛收益 | +10.8445% | +15.5334% |
| 平均每笔净收益（trade_stats.avg_return） | -1.5085% | -1.6020% |
| 首次 / 末次交易日 | 2010-02-24 / 2021-01-28 | 2010-02-01 / 2013-01-11 |
| 按年费用（元） | 2010: 49,426.79；2011: 15,545.71；2012: 6,460.76；2013: 4,062.33；2014: 380.71；2020: 10.17；2021: 10.18 | 2010: 57,024.07；2011: 7,236.37；2012: 221.46；2013: 10.07 |
| 期末持仓 / 现金 | sh600553：100 股 @ 14.98，最后行情 2011-02-01，估值 1,498.00（占期末权益 95.7%）；现金 67.90 | 无持仓；现金 34.60 |

补充事实：
- 成本参数 `bubble.cost.DEFAULT_PARAMS`（既有项目默认，本次未改）：`commission_rate=0.003`（0.3%）、`commission_min=5.0` 元/笔、`stamp_duty_rate=0.0005`、`transfer_fee_rate=1e-05`、`slippage_rate=0.001`（0.1%）。买入最低一手 1,300 元量级时，单笔买入费用约 6–8 元、卖出约 6–9 元，单次往返成本约 1%+；示例 `close_condition` 在 `entry_price` 处设置向下触发的“保本止损”，买入次日 `low <= entry_price` 的概率很高（4,648/4,871 持有 1 个有效交易日即卖），毛收益平均已为 -0.58%，扣除费用后平均净亏 1.51%，反复复利后本金在 2010–2014 年被耗尽。
- `ma_cross_volume` 在 2015 年起现金仅约 90.57 元（`sh600553` 占 1,498 元且无后续行情，无法卖出），此后 281,996 个候选中 281,994 个 `unaffordable`，仅 2020-11-25 / 2021-01-27 各成交 1 笔极小金额（100 股低价股）——这与 `available_cash=现金`、候选一手成本过滤规则一致；`sh600553` 在本地数据中最后一行是 2011-02-01（212 行），此后无行情，按规则按最后收盘估值、不强制平仓，并进入 `end_positions_without_recent_bar` 警告。
- `breakout_20` 在 2010 年费用即 57,024.07 元，2013-01-11 最后一笔交易后权益仅 34.60 元，无法买入任何一手，后续 14 年无交易；没有期末持仓。
- 这不是“0 成交/全亏损=引擎 bug”的情形：两次都有数千笔真实成交、候选/成交/持仓/权益恒等式与重算指标全部一致；`nonfinite_events=0`；`blocked_closes` 有明确警告；`stocks_skipped_* = 0`。**根因是策略规则与默认成本口径的经济结果**，以及小资金下最低佣金/整手的结构性拖累。
- **对产品与文档的含义**：这两个 stage 是 `仅示例，非推荐`。controller 已在本报告完成后把“两次示例均为近全亏、费用主导、非引擎错误、不能作为策略有效性证据”写入 `README.md` 与 `docs/stage4-runbook.md`（Task 8 未改这两份文件）；README/runbook 亦保留“不要因为静态校验通过就说策略有效/能赚钱”。是否调整示例规则/成本参数、是否新增成本敏感性说明，属于后续产品决策，**不在 Task 8 范围内**；本次未改动示例或成本。

## 6. 真实 ETF 买入持有对比（4 只，2014-01-02 ~ 2025-03-31）

- 命令见 §2；exit **0**、stderr 空；输出 11 个文件（`summary.json`、`etf_comparison.csv`、`report.md`、4 个 `daily_<code>.csv`、4 个 `trades_<code>.csv`）；PowerShell 包装计时约 **1.6s**；`summary.json.metadata.generated_at = 2026-12-21T22:49:00+08:00`。
- 范围：每只 ETF 独立初始 100,000 元；首日（2014-01-02）收盘买入、持有至 2025-03-31；4 只各 **2733** 个交易日；`calendar_days=4107`；`summary.json` 信封 `schema_version=1, kind=etf_backtest, results=4, warnings=[]`；`limitations` 13 条。
- 数据：`data/cache/etf_bs/` 前复权缓存；成本 `DEFAULT_PARAMS`；净卖出为“若期末按收盘价卖出并扣卖出费用（含印花税）”的假设口径，`trades_<code>.csv` 仅 1 行买入、不写卖出成交行。
- 输出目录：`output/stage4/task8_etf_20261221`；复制件：[etf/](superpowers/plans/phase4-briefs/validation-artifacts/stage4/etf/)（逐字节一致见 `copy_checks.json`）。

### 6.1 实际输出（6 位小数；原值以 `etf_comparison.csv` / `summary.json` 为准）

| code | buy_price | shares | buy_cost | leftover_cash | final_equity（持有期，未扣卖费） | total_return | annualized_return | max_drawdown | MDD 峰 / 谷 | annualized_volatility | calmar | sell_cost | final_equity_after_sell | net_total_return | net_annualized_return | trading_days | calendar_days |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| sh518880 | 2.403000 | 41400 | 398.931642 | 116.868358 | 290413.668358 | 1.904137 | 0.099384 | 0.204528 | 2020-08-07 / 2021-03-05 | 0.127945 | 0.485921 | 1309.238568 | 289104.429790 | 1.891044 | 0.098943 | 2733 | 4107 |
| sh511010 | 92.481554 | 1000 | 370.851033 | 7147.594545 | 143301.694929 | 0.433017 | 0.032491 | 0.046512 | 2020-04-30 / 2020-09-07 | 0.023425 | 0.698566 | 614.054993 | 142687.639936 | 0.426876 | 0.032097 | 2733 | 4107 |
| sh510300 | 1.894836 | 52500 | 398.910288 | 122.214832 | 199490.180272 | 0.994902 | 0.063298 | 0.454291 | 2015-06-08 / 2016-01-28 | 0.229460 | 0.139333 | 899.149524 | 198591.030748 | 0.985910 | 0.062871 | 2733 | 4107 |
| sh510880 | 1.034037 | 96300 | 399.306664 | 22.971645 | 282798.491660 | 1.827985 | 0.096791 | 0.465579 | 2015-06-12 / 2016-01-28 | 0.208370 | 0.207894 | 1275.317595 | 281523.174065 | 1.815232 | 0.096351 | 2733 | 4107 |

### 6.2 与 Task 4 报告对账

- 对照 `task-4-report.md` §4.5 实际输出表：14 个数值字段（buy_price、shares、buy_cost、leftover_cash、final_equity、total_return、annualized_return、max_drawdown、annualized_volatility、calmar、sell_cost、final_equity_after_sell、net_total_return、net_annualized_return）× 4 只，按 Task 4 展示精度比较，**最大绝对差均为 0**；MDD 峰/谷日期 4 只也一致。
- 重点核对：`sh518880` 本次 `total_return=1.904137`、`max_drawdown=0.204528`、`net_total_return=1.891044`，与 Task 4 报告的 1.904137 / 0.204528 / 1.891044 完全一致；`final_equity=290413.668358`、`final_equity_after_sell=289104.429790` 一致。`sh511010` / `sh510300` / `sh510880` 同样逐项一致。
- 口径提醒：`final_equity` / `total_return` 为**持有期口径（未扣尚未发生的卖出费用）**；`final_equity_after_sell` / `net_total_return` 为期末假设卖出并扣费口径；两者不可混用。Task 4 为函数级冒烟，本次为 CLI 端到端运行，结果一致。
- 局限：前复权缓存、4 只样本、2014-2025 样本内、首日收盘买入、无 T+1/涨跌停/停牌/折溢价/分红再投资/管理费/跟踪误差/税费差异；净卖出为期末一次性假设；不代表“哪只更好”或投资建议。ETF 报告 `report.md` 与 `summary.limitations` 已列 13 条。

## 7. 全量测试、数据保护与输出安全

### 7.1 全量测试

- 命令：`& $py -X utf8 -m pytest -q -W error tests`（在全部真实运行完成后执行；期间未改代码/测试/配置）。
- 结果：**exit 0；`2960 passed in 66.96s (0:01:06)`**；无 failed/error/skipped；`-W error` 下无警告；外层 PowerShell 计时 **68.53s**。输出全文 43 行：[tests/pytest_full.txt](superpowers/plans/phase4-briefs/validation-artifacts/stage4/tests/pytest_full.txt)（SHA256 `a448bdb7c15fbe39e1f5db0753c8d38a12324d3415c9c7951e09b43ca7e51da0`）。
- controller 独立运行结果 `2960 passed in 67.33s`（耗时差异属正常波动），测试数与通过状态一致。
- **报告写入后最终复跑**（2026-12-21 23:02 左右，本报告与 `task-8-report.md` 已落盘、未再改代码/测试）：`exit 0`，**`2960 passed in 61.84s (0:01:01)`**（外层 wall 63.08s，43 行，无 failed、无警告）；全文 [tests/pytest_full_final.txt](superpowers/plans/phase4-briefs/validation-artifacts/stage4/tests/pytest_full_final.txt)，SHA256 `09aa676668b2c81b3272b28924be6375a50894f86b741d9a7badab25aece008e`。两次全量运行测试数与通过状态一致，确认最终工作区状态全绿。
- 说明：该结果包含 Task 1–7 的既有 + 新增测试（含旧 Stage 1/2 收盘成交迁移后的测试、Stage 3 测试）；Task 8 自身未新增测试代码，只做了真实数据验收与报告。

### 7.2 数据未改 / 无真实账本

- 运行前后各做一次只读快照（`data_snapshot/data_snapshot.json` 与 `data_snapshot_after/data_snapshot.json`），去掉 `generated_at` / `elapsed_seconds` 后**完全相等**；见 [data_immutability_check.json](superpowers/plans/phase4-briefs/validation-artifacts/stage4/data_immutability_check.json)。
- `stock data/`：5368 个 CSV、12,188,913 行、2,449,942,335 字节；逐文件 SHA256 清单（[stock_data_manifest.csv](superpowers/plans/phase4-briefs/validation-artifacts/stage4/data_snapshot/stock_data_manifest.csv)）聚合仍为 `b6019a4a60e449c8ed47a23f1cad6be0f4d6cf1a974cb74aad9d954ad0bf4dfa`；文件 mtime 仍为 2025-04-09 18:50:34 ~ 21:34:26（未改）。
- `data/derived/breadth.csv`、`data/cache/index/sh000001.csv`、4 个 ETF 缓存、22 个辅助 `data/cache/stock` 文件的 SHA256 前后一致。
- **`data/portfolio`、`data/paper`、`data/orders`、`data/ledger` 均不存在**；`data/` 顶层仅 `cache`、`derived`。未产生真实账本；未写真实 `data/portfolio`/`data/paper`。
- 输出路径：仅在 `output/stage4/<具体子目录>/` 写入 3 个运行目录；未尝试直接写 `docs/`、`data/`、`stock data/`、`output/stage4` 根；CLI 的“不覆盖已有目录”未被触发（3 个目录均为新目录）；`--out` 路径拒绝规则等由既有测试覆盖。
- 产物复制：3 个运行目录的 7/7/11 个文件与 `validation-artifacts/stage4/` 对应副本逐字节一致（[copy_checks.json](superpowers/plans/phase4-briefs/validation-artifacts/stage4/copy_checks.json)）；完整 artifacts 清单与哈希见 [artifacts_manifest.json](superpowers/plans/phase4-briefs/validation-artifacts/stage4/artifacts_manifest.json) / [CSV](superpowers/plans/phase4-briefs/validation-artifacts/stage4/artifacts_manifest.csv)。

### 7.3 其他核查

- `python -m bubble.stage4 --help` exit 0；`stock-backtest --help`、`etf-backtest --help`、`validate --help` 均为 exit 0（帮助文本见 `validate/*help.txt`）。
- `validate` 合法样例/非法样例退出码 0/2 与 `--json` 输出符合 Task 6 契约（§3）。
- 全市场两次运行 `stderr` 均为空；stdout 摘要与 `summary.json` 一致（最终权益、收益、候选/买卖计数等已逐项核对）。
- 未执行 `--codes` 子集运行作为全市场验收；本次两次全市场运行均未传 `--codes`，`report.md` 范围行为“全市场口径”。
- 未联网做其它操作；仅 qfq 样本对比调用 baostock（只读）。

## 8. 已知限制与未验证事项（诚实清单）

1. **历史样本内**：两次全市场与 ETF 均为 2010–2025 / 2014–2025 的历史样本内回测，无样本外、滚动、稳健性、基准对比或显著性检验；不构成收益承诺或投资建议。
2. **示例策略不可用**：`ma_cross_volume` 与 `breakout_20` 在默认成本/整手/最低佣金下近全亏（§5.4），是示例规则的真实结果，不能作为策略有效性证据；**不要因为静态校验通过或能跑通就认为策略有效**。
3. **本地 qfq 近似**：前收盘价链式近似、末日锚定；与 baostock 前复权样本 24 只 max rel diff 1.6432e-05（≤1e-4）；未对 5368 只全量做参考对比，也不保证 OHLC/成交量逐分一致；样本比较只覆盖共同交易日（baostock 另有 761 个本地未含的日期，未纳入比较）；`data/cache/stock` 的 22 个近端文件仅辅助。
4. **ST/退市/涨跌停规则为近似**：逐行名称含 `ST`/`*ST`/`退`；主板 ST 5%、其余主板 9.7%、创业板 2020-08-24 前 9.7% 后 20%、科创板 20%、北交所 30%；退市整理不新买；未建模 IPO 首日无涨跌幅、临停、盘中开板等。
5. **`breadth.csv` 为旧固定阈值口径、不重算**：本次两次运行 `require_breadth=False`，未实际使用；引用 `up_count`/`limit_down_count` 的 stage 未在本轮全市场验证。
6. **成交与成本假设**：T 日收盘买入、止损收盘成交；平仓/止盈按日内 high/low/open 区间（up: high≥price→max(open,price)；down: low≤price→min(open,price)）；不设次日开盘；T+1、100 股整手、涨停不买/跌停不卖、停牌不交易、退市整理不新买；**无盘口/排队/成交量/流动性/冲击成本模型**（仅 `DEFAULT_PARAMS.slippage_rate=0.001` 作为成本项）；`DEFAULT_PARAMS` 为既有默认（本次未改），结果对成本高度敏感。
7. **K 线分未验证**：`bonus_score` 仅用于资金不足时排序/审计；本次未做形态有效性对照；不宣称 alpha。
8. **持仓与退出**：单只股票单仓、整仓卖、不加仓/不调平/不部分止盈；不强制期末平仓；退市/长期停牌/数据终止持仓按最后收盘估值并单列（`ma_cross_volume` 的 `sh600553` 即为例，占期末权益 95.7%）；这些持仓可能无法实际退出。
9. **全市场泛化**：只实测了 2 个示例 stage；`--codes` 子集、引用广度的 stage、`--strict-nonfinite`、其它候选规模/内存、不同成本/资金规模未在全市场验证；`candidates.csv` 规模（25.9MB / 66.5MB）与峰值内存 1.1GB 仅代表本次两个示例。
10. **运行时间/内存口径**：仅本机实测（约 3.5 分钟/次，psutil 0.25s 采样，含 Python/pandas 基础内存、单进程）；`ma_cross_volume` 期间有 qfq 网络脚本与 1.6s ETF 命令短暂并行，`breakout_20` 独占；不同机器/负载下会变化，不是精确 profiler，也不承诺固定耗时。
11. **无 API/UI/TuShare/实时/实盘**：当前仅 CLI/后端，无 UI、定时任务、exe、实盘；不接 TuShare 或其它行情 API、不接实时数据；旧 `paper`/`pipeline` 已迁移收盘成交（legacy 语义保留，见 `docs/rule-corrections.md`），但**无真实旧账本**；`data/portfolio`、`data/paper` 未创建；旧多标的 `bubble/portfolio.py` 不迁移；阶段 3 `permanent`/`household`/`risk_study` 未改。
12. **ETF 限制**：4 只、2014-2025、前复权缓存、首日收盘买、期末一次性假设卖；无 T+1/涨跌停/停牌/折溢价/分红再投资/管理费/跟踪误差/税费差异；仅简化买入持有对比，不是“哪只更好”的结论。
13. **qfq 对比的网络与工具限制**：baostock `get_data()` 在 pandas 3.1 下不兼容，验证脚本用分页 API 绕过；首次 8/24 的部分结果保留在 `attempt1_*`；2 只曾分页截断后补查；网络可用性/接口行为可能变化，未来复现需重新核对 `baostock_raw/`。
14. **未验证**：qfq 5368 只全量对 baostock、样本外/滚动稳健性、基准/显著性、K 线形态有效性、盘口/冲击/流动性、其他成本/资金规模、并发/中断恢复、长期重复运行稳定性。
15. **文档状态**：`docs/stage4-validation-report.md` 由 Task 8 生成；`docs/stage4-runbook.md` 与 `README.md` 已由 controller 在本报告完成后同步真实验收状态与示例近全亏披露（Task 8 本身未改这两份文件）。如发现正文与本报告数字不一致，以本报告/`validation-artifacts/stage4/` 的原始输出与 `task-8-report.md` 为准并回报 controller。

## 9. 复现命令、产物索引与哈希

### 9.1 产物索引（均在 `docs/superpowers/plans/phase4-briefs/validation-artifacts/stage4/` 下）

| 路径 | 内容 |
|---|---|
| `data_snapshot/`、`data_snapshot_after/` | 运行前后数据快照、5368 行 SHA256 清单、汇总 JSON；[data_immutability_check.json](superpowers/plans/phase4-briefs/validation-artifacts/stage4/data_immutability_check.json) 为比对结论 |
| `validate/` | 两个示例的 `validate --json` stdout/stderr、各 `--help` 文本、非法 `timing` 样例与错误输出 |
| `qfq_sample/` | `qfq_sample_summary.json` / `.csv`；`series/`（24 只逐日归一化 close 与相对偏差）；`baostock_raw/`（24 只原始返回）；`attempt1_*`（首次失败部分证据）；`qfq_sample_console_utf8.txt`、`qfq_supplement_console_utf8.txt` |
| `stock_ma_cross_volume/` | 7 个 CLI 产物（`summary.json`、`report.md`、`daily_equity.csv`、`trades.csv`、`candidates.csv`、`positions.csv`、`yearly.csv`）+ `measurement.json`、stdout/stderr、`analysis.json`、`root_cause.json`、`analysis_console_utf8.txt` |
| `stock_breakout_20/` | 同上（7 个 CLI 产物 + 测量/分析/根因/日志） |
| `etf/` | 11 个 ETF CLI 产物 + stdout/stderr 日志 |
| `tests/` | `pytest_full.txt`（首次 2960 passed in 66.96s 全文）、`pytest_full_final.txt`（报告写入后复跑 2960 passed in 61.84s 全文） |
| `scripts/` | 本次验证用只读分析脚本（数据快照、qfq 对比/补查、实测 runner、指标重算、根因拆解、表格生成、最终清单）；**不是产品代码** |
| `supporting_tables.md`、`supporting_stock_tables.md` | 从实际产物生成/核对的辅助表（qfq 明细、ETF 对账、全市场指标与年度表） |
| `artifacts_manifest.json` / `.csv` | artifacts 逐文件大小/SHA256 清单 |
| `copy_checks.json` | 运行目录与 artifacts 副本逐字节一致性检查 |

### 9.2 关键产物哈希（SHA256；完整清单见 `artifacts_manifest.json`）

| 文件（相对 `validation-artifacts/stage4/`） | 字节数 | SHA256 |
|---|---:|---|
| `stock_ma_cross_volume/summary.json` | 7,238 | `a3e1c386cb5dcbf0c13490d7b8f8c95042ecabd0f6e80dba6b274e21d58d98f5` |
| `stock_ma_cross_volume/report.md` | 16,348 | `228f04f8fb8f6a5296fce21e3e1792a4cdbe989ddc4a1416857f619bcfdfcbfa` |
| `stock_ma_cross_volume/analysis.json` | 14,916 | `8aeb610101249e194dae594341352541216e3559f84376b85beb5d0a391593da` |
| `stock_breakout_20/summary.json` | 6,954 | `886186e81ebe702e109353e2f5da32c1ea39fdbbbd256f571148f12c9d728693` |
| `stock_breakout_20/report.md` | 15,839 | `3920be2182fcebee7a850f458557020f4a1bc07a701efe4ce4e6e4c8a3857993` |
| `stock_breakout_20/analysis.json` | 14,343 | `40afa241b065aa8f504631d02be9e70515f7b160f597e8072e550700255a51df` |
| `etf/summary.json` | 30,179 | `336f07e53fb84ab88cea3208e8c8611e9d85bfd6cf85741bf1c83a08c3f8a1a9` |
| `etf/etf_comparison.csv` | 2,048 | `d9800284b38f062e0892ae9d206eecdf4c39a24ae40cf04039d12b09f462f1cf` |
| `qfq_sample/qfq_sample_summary.json` | 25,316 | `d8f2c171d1a7e884529bd2cfee3a0009032c55ea1a3d52e845a390bd1abf4b36` |
| `qfq_sample/qfq_sample_summary.csv` | 8,103 | `2575497f4782cfba096dbae8a3a3fc867b8a773b7193edd11720cbb07808d69c` |
| `tests/pytest_full.txt` | 3,438 | `a448bdb7c15fbe39e1f5db0753c8d38a12324d3415c9c7951e09b43ca7e51da0` |
| `tests/pytest_full_final.txt` | 3,438 | `09aa676668b2c81b3272b28924be6375a50894f86b741d9a7badab25aece008e` |
| `data_immutability_check.json` | 2,713 | `f9bbbda8ce7da51777c68256c2ffc605cf33170e8316735fddb5e7aa946f0f05` |

> `artifacts_manifest.json` 是生成时点清单；之后若新增本报告/task 报告（在 artifacts 目录之外）不影响其内容。所有运行目录（`output/stage4/task8_*`）与 artifacts 副本逐字节一致（`copy_checks.json`）。

### 9.3 复现提示

- 复现全市场/ETF 时使用新的不存在的 `--out` 子目录（或先确认旧目录不再需要），不要覆盖已有目录；`--out` 必须位于 `output/stage4/<具体子目录>` 或工作区外（`docs/` 等受保护路径会被拒绝）。
- qfq 对比依赖 baostock 网络；若网络不可用，应以 `qfq_sample_summary.json` 中的 `generated_at`、`baostock_raw/` 与 `attempt1_*` 如实标注样本/网络状态，不得把部分样本宣称为 24 只完成。
- 性能数字只对本次机器/负载有效；实际重新运行以新的 `measurement.json` 为准。

## 10. 验收结论

- **工程验收通过**：两示例静态校验通过；全市场 `ma_cross_volume` 与 `breakout_20` 真实运行完成（exit 0、5368 只、3700 天、7 文件产物、无硬失败/无非有限）；ETF 4 只真实运行与 Task 4 数字对账一致；全量测试 **2960 passed in 66.96s**；数据/缓存未改；无真实账本/账本目录；输出安全与 artifacts 哈希可复核。
- **qfq 验收通过（样本口径）**：24 只、4 板块、2010–2025、最大归一化相对偏差 1.6432e-05 ≤ 1e-4，全部达标；不等于 5368 只全量逐分正确。
- **结果如实披露**：两个示例在全市场 + 默认成本下近全亏（`ma_cross_volume` 期末 1,565.90 / -98.43%；`breakout_20` 期末 34.60 / -99.97%），根因已定位为示例的 `close_condition` 高频触发 + 整手/最低佣金/滑点成本；非数据/引擎失败，未发现需修复的引擎 bug。**不能据此认为示例策略有效**；README/runbook/本报告已写入该结果与限制（controller 于本报告完成后同步；见 `task-8-report.md` §5）。
- **无阻塞性 blocker**；遗留为：qfq 仅 24 只样本验证、其他未验证事项（§8）；README/runbook 状态已由 controller 同步。
