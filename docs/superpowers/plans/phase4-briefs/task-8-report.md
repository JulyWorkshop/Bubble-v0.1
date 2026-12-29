# Task 8 报告：Stage 4 真实数据验收、验证报告与收尾

> 执行：Task 8 验证子代理（`impl-stage4-validation`）；日期：2026-12-21（Asia/Shanghai）；状态：**已完成**（真实运行、样本对比、ETF、全量测试、数据保护、验证报告与 artifacts 均已落盘）。  
> 详细数字、方法与限制见 [docs/stage4-validation-report.md](../../../stage4-validation-report.md)；本报告记录执行摘要、产物、实际数字、问题与移交事项。

## 1. 范围与写权限遵守

- 允许写入且实际写入：
  - `docs/stage4-validation-report.md`（新建）
  - `docs/superpowers/plans/phase4-briefs/task-8-report.md`（本文件，新建）
  - `docs/superpowers/plans/phase4-briefs/validation-artifacts/stage4/**`（新建目录，含 128 个文件、约 104 MB；`artifacts_manifest.json` 列 126 项（不含清单自身 2 个文件）；无既有 artifacts 被覆盖）
  - CLI 运行产物：`output/stage4/task8_ma_cross_volume_20261221/`、`output/stage4/task8_breakout_20_20261221/`、`output/stage4/task8_etf_20261221/`（均为新建、未覆盖；先写 output 再复制到 artifacts）
- **未修改**：产品代码（`bubble/`）、配置、测试、旧文档、`docs/stage4-runbook.md`、`README.md`、design、plan、ledger、`stock data/`、`data/`、`.workbuddy`。
- 未派子代理；未执行 git 操作；未安装依赖；未接 TuShare；除 qfq 抽样调用只读 baostock 外未联网。
- 未写真实 `data/portfolio` / `data/paper`；运行前后确认不存在（`data/orders`、`data/ledger` 也不存在），`data/` 顶层仅 `cache`、`derived`。
- `stock data/` 运行前后逐文件 SHA256 清单一致（见 §4）。

## 2. 交付物与 artifacts

| 路径 | 说明 |
|---|---|
| [docs/stage4-validation-report.md](../../../stage4-validation-report.md) | 中文真实验证报告：环境/数据 provenance、命令、示例校验、qfq 样本、全市场两次运行（含年度、成本根因）、ETF 对账、测试、限制、未验证事项、哈希 |
| [validation-artifacts/stage4/](validation-artifacts/stage4/) | 全部证据根目录（以下为相对该目录） |
| `data_snapshot/`、`data_snapshot_after/`、`data_immutability_check.json` | 数据快照（含 5368 行 SHA256 清单 `stock_data_manifest.csv`）与前后一致性结论 |
| `validate/` | 两示例 `validate --json` stdout/stderr、`--help` 输出、非法 `timing` 字段样例（exit 2） |
| `qfq_sample/` | `qfq_sample_summary.json`/`.csv`、`series/`（24 只逐日对比）、`baostock_raw/`（24 只原始返回）、`attempt1_*`（首次部分失败证据）、console 日志 |
| `stock_ma_cross_volume/` | 7 个 CLI 产物 + `measurement.json`、stdout/stderr、`analysis.json`、`root_cause.json`、`analysis_console_utf8.txt` |
| `stock_breakout_20/` | 7 个 CLI 产物 + 测量/分析/根因/日志 |
| `etf/` | 11 个 ETF CLI 产物 + stdout/stderr 日志 |
| `tests/pytest_full.txt`、`tests/pytest_full_final.txt` | 全量测试全文：首次 2960 passed in 66.96s；报告写入后最终复跑 2960 passed in 61.84s |
| `scripts/` | 验证用只读/测量/分析脚本（非产品代码）：`data_snapshot.py`、`qfq_sample.py`、`qfq_sample_supplement.py`、`run_stock_measured.py`、`summarize_stock.py`、`ma_root_cause.py`、`breakout_root_cause.py`、`make_tables.py`、`make_stock_tables.py`、`finalize_evidence.py` |
| `supporting_tables.md`、`supporting_stock_tables.md` | 辅助 markdown 表（qfq 明细、ETF 对账、全市场指标/年度表） |
| `artifacts_manifest.json`/`.csv`、`copy_checks.json` | artifacts 逐文件大小/SHA256 清单；output 与 artifacts 复制件逐字节一致性检查（7/7、7/7、11/11 均一致） |

`output/stage4/` 留下 3 个真实运行目录（均未删除）：`task8_ma_cross_volume_20261221`、`task8_breakout_20_20261221`、`task8_etf_20261221`。

## 3. 执行摘要与实际数字

### 3.1 示例校验（CLI `validate --json`）

- `ma_cross_volume`：exit **0**，stdout `{"ok": true, "stage_id": "ma_cross_volume", "errors": [], "warnings": []}`，stderr 空。
- `breakout_20`：exit **0**，stdout `{"ok": true, "stage_id": "breakout_20", "errors": [], "warnings": []}`，stderr 空。
- 额外非法样例（加入顶层 `timing` 字段）：exit **2**，`ok=false`，`errors[0].path="timing"`；验证了机器可读错误路径。
- `python -m bubble.stage4 --help` 及各子命令 `--help` 均 exit 0。

### 3.2 qfq 样本 vs baostock 前复权（归一化 close，2010–2025）

- 样本：**24 只**：沪市主板 8（sh600000/600030/600036/600276/600519/600887/601318/601888）、深市主板 6（sz000001/000002/000725/000858/002415/002594）、创业板 5（sz300015/300059/300124/300750/300760）、科创板 5（sh688012/688036/688111/688599/688981）；含 2010 起及 2010-05/2011-06/2018-06/2018-10/2019-07/09/11/2020-06/07 上市样本；**24/24 实际覆盖至 2025-03-31**。
- 比较：本地 `LocalMarket.load_stock` qfq `close` vs baostock `adjustflag=2`（前复权）`close`；共同交易日、各自以最后共同日 close 归一化；`abs_rel_diff = |local_norm/bs_norm - 1|`。
- 结果：共同交易日 1,141–3,694（合计 70,991）；**最大相对偏差 1.6432e-05**（sz300059，2010-07-13）；各股最大偏差中位数 **1.2181e-06**；**全部 ≤ 1e-4（0 只超限）**；分板块最大：创业板 1.643e-05、深主板 8.939e-06、沪主板 4.596e-06、科创板 7.944e-07。
- 逐日序列摘要哈希：`series_digest_sha256=e5582eb6ea2c38425d47ded122989707087e19e699478119096f8e57a20d04ee`；`qfq_sample_summary.json` SHA256 `d8f2c171...`、`qfq_sample_summary.csv` SHA256 `2575497f...`（全文见验证报告 §9.2）。
- 网络/工具问题（如实报告）：baostock `get_data()` 在 pandas 3.1 下调用已移除的 `DataFrame.append` 崩溃；首次脚本运行 8/24 成功（保留 `attempt1_*`），后改用 `next()`/`get_row_data()` 分页 API（不改产品代码）得到 24/24；其中 `sh600000`、`sz002594` 首次因分页静默截断仅到 2000 行，已按“末共同日 == 2025-03-31 + 完整行数”补查（3700 行 / 3340 行），最终汇总用补查后完整序列重算。未修改 `stock data/` 或缓存。

### 3.3 全市场股票真实运行（均未用 `--codes`）

命令模板：`stock-backtest --stage stages/generated/examples/<x>.stage.json --start 20100104 --end 20250331 --capital 100000 --out output/stage4/<unique>`；`scripts/run_stock_measured.py` 子进程 + psutil 0.25s 采样。

| 项目 | `ma_cross_volume` | `breakout_20` |
|---|---|---|
| exit / stderr | 0 / 空 | 0 / 空 |
| 开始 ~ 结束 | 22:48:42 ~ 22:52:16 | 22:53:12 ~ 22:56:42 |
| wall time / 峰值 RSS | **213.17 s / 1,155.2 MB**（815 采样） | **210.14 s / 1,077.7 MB**（806 采样） |
| 股票池 / 参与 / 跳过 | 5368 / 5368 / 0 | 5368 / 5368 / 0 |
| 交易日 | 3700（2010-01-04 ~ 2025-03-31） | 3700（同上） |
| candidates / buys / sells | 382,537 / 4,872 / 4,871 | 991,671 / 3,966 / 3,966 |
| selected / skipped_unaffordable / skipped_not_selected | 4,872 / 310,701 / 66,964 | 3,966 / 921,573 / 66,132 |
| blocked_closes / TP / stops / buys | 7 / 0 / 0 / 0 | 4 / 0 / 0 / 0 |
| nonfinite_events | 0 | 0 |
| final_equity | **1,565.895309** | **34.600635** |
| total_return | **-98.4341%** | **-99.9654%** |
| annualized_return（自然日） | **-23.8590%** | **-40.7014%** |
| max_drawdown（峰/谷） | **98.4341%**（初始基线 / 2021-01-28） | **99.9654%**（初始基线 / 2013-01-11） |
| annualized_volatility / calmar | 7.7420% / -0.2424 | 12.9276% / -0.4072 |
| round_trips / win_rate / avg_return / PF | 4871 / 2.3404% / -1.5085% / 0.2003 | 3966 / 0.9329% / -1.6020% / 0.0725 |
| end_positions_count / warnings | 1（sh600553 无新行情）/ 2 条 | 0 / 1 条（4 次 blocked_closes） |
| 产物 7 文件 | `candidates.csv` 25.9 MB、`trades.csv` 1.13 MB | `candidates.csv` 66.5 MB、`trades.csv` 0.93 MB |
| 一致性核对（`analysis.json`，重算指标/恒等式） | **30/30 通过** | **30/30 通过** |

年度表与完整计数见验证报告 §5.3 / §5.2 与 `stock_*/yearly.csv`；`ma_cross_volume` 年度收益 2010–2014 分别为 -64.57%、-57.41%、-59.08%、-67.26%、-21.40%，2015–2019 为 0，2020 -0.67%、2021 -0.77%，2022–2025 为 0；`breakout_20` 2010 -89.50%、2011 -97.44%、2012 -83.31%、2013 -23.02%，之后为 0。

**结果异常排查（重要，未静默交付）**：两次均近全亏，已定位为**示例规则 + 既有默认成本口径的真实结果**，不是数据读取失败/引擎 bug：
- 示例 `close_condition` 为 `direction=down, price=entry_price`（买入次日 `low<=entry_price` 即按 `min(open, entry_price)` 退出），触发极频繁：ma 4,756/4,871 笔为 close_condition，4,648 笔持有 1 个有效日即卖，平均毛收益 -0.5774%；breakout 3,929/3,966 笔，3,816 笔 1 日即卖，平均毛收益 -0.5911%。
- `DEFAULT_PARAMS`（既有默认，未修改）：`commission_rate=0.003`（0.3%）、`commission_min=5.0` 元/笔、`stamp_duty_rate=0.0005`、`transfer_fee_rate=1e-05`、`slippage_rate=0.001`。小额整手（中位买入名义仅 1,321.90 / 1,340.99 元）下平均买入费 7.41/7.73 元、卖出费 8.17/8.53 元，往返成本约 1%+；平均每笔净亏 -1.5085% / -1.6020%。
- 费用拆解：ma 累计费用 **75,896.67 元**（占初始资金 75.9%、占总亏损 77.1%；2010 单年 49,426.79 元）；毛实现盈亏 -22,537.44；100,000 - 22,537.44 - 75,896.67 = **1,565.90**。breakout 累计费用 **64,491.97 元**（占亏损 64.5%；2010 单年 57,024.07 元）；毛实现盈亏 -35,473.43；100,000 - 35,473.43 - 64,491.97 = **34.60**。
- 余额耗尽/被锁：ma 的 `sh600553` 最后行情 2011-02-01（买入 100 股 @14.98，估值 1,498.00，占期末权益 95.7%），2015 起现金约 90.57 元→期末 67.90 元，2015 后 281,996 个候选中 281,994 个 unaffordable，仅 2020/2021 各 1 笔 100 股低价股交易；breakout 最后一笔 2013-01-11，此后 34.60 元买不起一手。
- 数据/引擎侧未见异常：两次都有数千笔真实成交，候选/买卖/持仓/权益恒等式成立（如 `candidates_total = selected + unaffordable + not_selected`），CSV 重算的 `metrics`/`yearly`/`trade_stats` 与 summary 严格一致，`nonfinite_events=0`，`stocks_skipped_*=0`，`blocked_closes` 明确警告。
- 结论：**示例仅为格式/流程演示、非推荐**；不能据此认为策略有效；全市场结果对成本假设高度敏感。是否未来调整示例/成本参数属产品决策；Task 8 未改任何示例或成本，仅如实报告（见 §5 给 controller）。

### 3.4 真实 ETF 4 只对比

- CLI：`etf-backtest --codes 518880,511010,510300,510880 --start 20140102 --end 20250331 --capital 100000 --out output/stage4/task8_etf_20261221`；exit 0、stderr 空、PowerShell 包装计时约 1.6s；11 个文件；4 只各 2733 个交易日、4107 自然日；`summary.json` 信封 `schema_version=1, kind=etf_backtest, results=4, warnings=[]`、13 条 limitations；`metadata.generated_at=2026-12-21T22:49:00+08:00`。
- 实际结果（6 位小数；持有期 / 净卖出口径）：
  - sh518880：buy 2.403000、41,400 股、期末权益 290,413.668358、total 1.904137、年化 0.099384、MDD 0.204528（峰 2020-08-07 / 谷 2021-03-05）；卖费 1,309.238568、净权益 289,104.429790、净总收益 1.891044、净年化 0.098943。
  - sh511010：期末权益 143,301.694929、total 0.433017、MDD 0.046512；净总收益 0.426876。
  - sh510300：期末权益 199,490.180272、total 0.994902、MDD 0.454291；净总收益 0.985910。
  - sh510880：期末权益 282,798.491660、total 1.827985、MDD 0.465579；净总收益 1.815232。
  - 全表见验证报告 §6.1 或 `supporting_tables.md` / `etf/etf_comparison.csv`。
- **与 Task 4 报告对账**：14 个数值字段 × 4 只，按 Task 4 展示精度最大绝对差均为 **0**；`sh518880 total 1.904137 / MDD 0.204528 / net 1.891044` 与 Task 4 报告 1.904137 / 0.204528 / 1.891044 完全一致；MDD 峰谷日期亦一致。Task 4 为函数级冒烟，本次为 CLI 端到端真实运行。

### 3.5 全量测试

- 命令：`& $py -X utf8 -m pytest -q -W error tests`（全部真实运行之后、未改代码/测试）。
- 首次结果：**exit 0，`2960 passed in 66.96s (0:01:06)`**；无 failed/error/skipped；`-W error` 无警告；外层 wall 68.53s；全文 43 行见 [tests/pytest_full.txt](validation-artifacts/stage4/tests/pytest_full.txt)（SHA256 `a448bdb7c15fbe39e1f5db0753c8d38a12324d3415c9c7951e09b43ca7e51da0`）。
- **最终复跑（两份报告写入后，23:02 左右）**：exit 0，**`2960 passed in 61.84s (0:01:01)`**，外层 wall 63.08s，43 行、无 failed/警告；全文 [tests/pytest_full_final.txt](validation-artifacts/stage4/tests/pytest_full_final.txt)（SHA256 `09aa676668b2c81b3272b28924be6375a50894f86b741d9a7badab25aece008e`）。两次测试数与通过状态一致，确认最终状态全绿。
- controller 独立运行 `2960 passed in 67.33s`，测试数与通过状态一致（耗时差属正常波动）。

## 4. 数据未改 / 无真实账本（证据）

- 运行前后只读快照比较（`data_snapshot/data_snapshot.json` vs `data_snapshot_after/data_snapshot.json`）：去掉 `generated_at`/`elapsed_seconds` 后**完全相同**；见 `data_immutability_check.json`。
- `stock data/`：5368 个 CSV、12,188,913 行、2,449,942,335 字节；逐文件 SHA256 清单聚合前后均 **`b6019a4a60e449c8ed47a23f1cad6be0f4d6cf1a974cb74aad9d954ad0bf4dfa`**；mtime 仍为 2025-04-09 18:50:34 ~ 21:34:26。
- `data/derived/breadth.csv` SHA256 `6f5c5766...`、`data/cache/index/sh000001.csv` `26e9d05f...`、4 个 ETF 缓存、22 个辅助 `data/cache/stock` 文件前后 SHA256 均不变。
- `data/portfolio`、`data/paper`、`data/orders`、`data/ledger` 均**不存在**；`data/` 顶层仅 `cache`、`derived`；未创建真实账本。
- 输出只在 `output/stage4/<具体子目录>`（3 个新目录）；未写 `docs/`、`data/`、`stock data/` 或 `output/stage4` 根；`--overwrite` 未使用。artifacts 副本与 output 文件逐字节一致（`copy_checks.json`）。

## 5. 问题 / 需 controller 处理事项

> 注（controller，2026-12-21 23:05 后）：已根据本报告更新 `README.md`、`docs/stage4-runbook.md` 的 Task 8 状态与“示例近全亏”披露，并同步本验证报告；第 1 条/末尾“README/runbook 待更新”为 Task 8 交付时记录，现已被 controller 的更新取代（历史记录保留）。

1. **README/runbook 仍写“Task 8 待执行/未验证”，需 controller 更新**——按原始 brief 分工，Task 8 未改这两份文件（虽然后续 lead 消息说“若已分配可更新”。本任务原始写权限不含 README/runbook，故只报告，未编辑）。建议更新位置：
   - `README.md` 第 12 行（阶段表状态“真实全市场验收待 Task 8”）、第 21 行（“Task 8 完成后生成；本 README 不预填未运行数字”）、第 59 行（“真实全市场运行时间/结果、ETF…仍在 Task 8 范围”）。
   - `docs/stage4-runbook.md` 第 7 行（当前状态“Task 8 真实全市场验收/运行时间/最终验证数字待执行”）、第 31 行（“真实全市场耗时待 Task 8 实测”）、第 126 行（“真实全市场 5368 只的耗时/内存/结果待 Task 8 实测”）、第 315 行（“由 Task 8 执行并写入…”）、第 322 行（“qfq 样本对照（Task 8 目标 ≥20 只、≤1e-4）待验证报告”）、第 332 行（“不能保证…全市场运行时间/内存”）、第 360 行（“全市场实测耗时/内存在 Task 8 报告”）、第 369 行（“Task 8；列出…并更新本手册真实验证状态”）。
   - 建议写入的验证摘要：qfq 24/24 最大相对偏差 1.6432e-05（≤1e-4）；全市场 `ma_cross_volume` 213.17s / 1,155.2 MB / 期末 1,565.90 / -98.43%；`breakout_20` 210.14s / 1,077.7 MB / 期末 34.60 / -99.97%；**两者近全亏主因示例规则（close_condition at entry_price 高频触发）+ 默认成本/最低佣金/整手，不是引擎错误，示例非推荐**；ETF 与 Task 4 数字一致；pytest `2960 passed in 66.96s`；数据未改、无真实账本；详见 `docs/stage4-validation-report.md`。
2. **示例策略全市场结果近全亏（重要）**：`ma_cross_volume` -98.43%、`breakout_20` -99.97%（默认 100k、2010–2025、`DEFAULT_PARAMS`）。已排查为示例规则 + 成本口径的真实结果（费用占总亏损 77.1% / 64.5%；平均每笔净亏 1.51% / 1.60%），未发现引擎/数据 bug；未修改示例/成本/代码。需 controller 在 README/runbook 与最终交付说明中明确披露，避免“示例跑通=策略有效”的误读；后续是否调整示例或成本参数请 controller/用户决策。证据：`stock_*/root_cause.json`、`analysis.json`、验证报告 §5.4。
3. **baostock 与 pandas 3.1 不兼容**：`ResultData.get_data()` 调用 `DataFrame.append` 崩溃（第三方库问题，非产品代码）；验证脚本已用 `next()`/`get_row_data()` 分页 API 绕过，未改依赖/产品代码。若后续验证工具复用 baostock，应使用分页 API；首次 8/24 部分结果与错误留在 `qfq_sample/attempt1_*`。
4. **qfq 2 只分页截断后补查**：`sh600000`、`sz002594` 首次仅返回 2000 行首页（`next()` 网络失败时静默 False），补查后 3700 / 3340 行、末共同日 2025-03-31；最终 24/24 完整覆盖。`qfq_sample_summary.json` 的 `supplement_note` 已记录；不是伪造，也不隐藏首次截断。
5. **测量口径提示**：`ma_cross_volume` 运行期间 qfq 网络脚本与约 1.6s 的 ETF 命令短暂并行；`breakout_20` 独占运行。两次 wall 213.17s / 210.14s，peak RSS 为 psutil 0.25s 采样（含 Python/pandas 基础内存、单进程），不是精确 profiler；Task 5 的外推 6–7 分钟/0.7–1.2GB 本次实测更快（~3.5 分钟、~1.1GB）。
6. **README/runbook 之外未改**：design/plan/ledger/旧文档/测试/产品代码均未改；Task 8 未新增测试代码（真实验收以 artifacts 与脚本、报告为证据）。
7. **artifacts 体积**：约 104 MB（主要是 `candidates.csv` 25.9 MB + 66.5 MB）。“完整 CSVs 复制到 artifacts”按 brief 执行；如需仓库瘦身可由 controller 决策，但当前保留完整证据。

## 6. 未验证 / 仍需后续关注

- qfq 仅 24 只样本对照（≤1e-4 通过）；未对 5368 只全量或 OHLC/成交量逐分对比；本地前收链近似，baostock 另有 761 个本地未含日期未比较（仅共同交易日）。
- 全市场只验证了 2 个示例 stage；引用广度（`up_count`/`limit_down_count`）的 stage、`--codes` 子集、`--strict-nonfinite`、更大候选集/其它成本或资金规模未在全市场验证；`breadth.csv` 旧固定阈值口径未重算（本次未用）。
- 历史样本内，无样本外/滚动稳健性/基准对比/显著性；无盘口/排队/冲击（仅 0.1% 滑点成本）/流动性/成交量限制；ST、退市、涨跌停制度按逐行名称 + 日期/板块近似；未建模 IPO 首日、临停等；不强制期末平仓；`sh600553` 无后续行情按最后收盘估值（可能无法实际退出）。
- K 线分 `bonus_score` 仅排序/审计，未验证有效性；ETF 仅 4 只简化买入持有，不构成“哪只更好”结论；无 API/实时/TuShare/UI/定时/实盘/exe；旧 paper/pipeline 已迁移收盘成交但**无真实旧账本**；Stage 3 未改。
- ~~`docs/stage4-runbook.md` / `README.md` 的真实状态更新待 controller（§5.1）~~ — controller 已更新（含示例近全亏披露与验证数字）；Task 8 本身未改这两份文件。

## 7. 复现命令

```powershell
$py = 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe'
$env:PYTHONIOENCODING = 'utf-8'
$art = 'docs/superpowers/plans/phase4-briefs/validation-artifacts/stage4'

# 示例校验
& $py -X utf8 -m bubble.stage4 validate stages/generated/examples/ma_cross_volume.stage.json --json
& $py -X utf8 -m bubble.stage4 validate stages/generated/examples/breakout_20.stage.json --json

# 数据快照（before/after 各一次，输出到 $art/data_snapshot*）
& $py -X utf8 "$art/scripts/data_snapshot.py" "$art/data_snapshot"
& $py -X utf8 "$art/scripts/data_snapshot.py" "$art/data_snapshot_after"

# qfq 24 只（网络；约 2 分钟；如需补查用 qfq_sample_supplement.py）
& $py -X utf8 "$art/scripts/qfq_sample.py"
& $py -X utf8 "$art/scripts/qfq_sample_supplement.py"

# 全市场实测（顺序执行；由 runner 记录 wall/peak RSS）
& $py -X utf8 "$art/scripts/run_stock_measured.py" stages/generated/examples/ma_cross_volume.stage.json stock_ma_cross_volume output/stage4/task8_ma_cross_volume_20261221
& $py -X utf8 "$art/scripts/run_stock_measured.py" stages/generated/examples/breakout_20.stage.json stock_breakout_20 output/stage4/task8_breakout_20_20261221
& $py -X utf8 "$art/scripts/summarize_stock.py" stock_ma_cross_volume
& $py -X utf8 "$art/scripts/summarize_stock.py" stock_breakout_20
& $py -X utf8 "$art/scripts/ma_root_cause.py"
& $py -X utf8 "$art/scripts/breakout_root_cause.py"

# ETF
& $py -X utf8 -m bubble.stage4 etf-backtest --codes 518880,511010,510300,510880 --start 20140102 --end 20250331 --capital 100000 --out output/stage4/task8_etf_20261221

# 全量测试
& $py -X utf8 -m pytest -q -W error tests

# 数据比对 / 清单（先复制 output 产物到 artifacts 对应子目录后）
& $py -X utf8 "$art/scripts/finalize_evidence.py"
```

> 提示：`output/stage4/task8_*` 已存在，重跑需换新的 `--out` 子目录（或用 `--overwrite`，但会替换旧产物）；不要把 `--out` 指向 `docs/...`（受保护路径会被拒绝）。qfq 网络失败时如实保留部分结果并标注，不伪造。

## 8. 结论

- Task 8 全部要求项已完成：示例校验、qfq 24 只样本（≤1e-4 全部通过）、两次全市场真实运行、ETF 真实对比并与 Task 4 对账、全量测试 **2960 passed in 66.96s**、数据/账本保护核查、验证报告与 artifacts。
- **无阻塞性 CLI/引擎 bug**；唯一需要 controller 处理的是文档状态更新与“示例全市场近全亏（成本主导、非引擎错误）”的如实披露。`ma_cross_volume` / `breakout_20` 的数字均来自真实运行，不伪造、不隐藏。
