# Task 8 报告：真实历史验证 + 阶段 3 运行手册

- 任务：Bubble V0.1 阶段 3 / Task 8（共享任务板 `task-11`）；执行者：`impl-validation`；日期：2026-12-21
- 状态：**DONE（验证 + 报告 + runbook + 证据落盘；无产品代码改动；有 1 个需控制器/用户裁定的重要结论：默认风控未通过验证、不建议默认启用）**
- 依据：`task-8-brief.md`；设计 §11、§13–§16、§18；`task-4/5/6/7-report.md`；实现报告中的 CLI/口径。
- 范围：只创建/修改 `docs/stage3-validation-report.md`、`docs/stage3-runbook.md`、本报告、`docs/superpowers/plans/phase3-briefs/validation-artifacts/**`。未改产品代码、config、测试、既有文档、计划/设计/台账；未安装包；未联网、未重抓；未创建真实 `data/portfolio/`、`data/paper/`；未使用 git；未派发子代理。

## 1. 交付文件

| 文件 | 规模 | 说明 |
|---|---:|---|
| `docs/stage3-validation-report.md` | 约 76 KB / 639 行 | 真实验证报告：数据/快照/哈希、方法、复现命令、永久组合回测、默认风险研究、10-profile 预注册网格、限制/未验证、回 WorkBuddy 同步事项、episodes 全表；含年度/压力年四类平均权重表 |
| `docs/stage3-runbook.md` | 约 65 KB / 616 行 | 阶段 3 运行手册：核心 CLI、家庭 95/5 CLI、paper `--risk-config`、risk_study CLI、首次/日常运行、月末/`unverified_tail`、错误恢复、现金 fallback、WorkBuddy 切换规则、UI 延后、限制与验证状态 |
| `docs/superpowers/plans/phase3-briefs/task-8-report.md`（本文件） | 约 16 KB / 106 行 | 执行摘要、实际运行结果、给控制器的发现、遗留未验证项 |
| `docs/superpowers/plans/phase3-briefs/validation-artifacts/**` | 22 个文件，约 9.8 MiB | 原始证据：回测 JSON/MD/console、默认风险研究 JSON/console/明细、10 个配置变体、网格 summary JSON/MD/脚本、临时 household 冒烟日志、pytest 输出、README |

`validation-artifacts/` 关键文件：

- `permanent_backtest_2015_2025.json`（3,092.8 KB）、`.md`、`.console.txt`
- `risk_study_default.json`（6,227.9 KB）、`.console.txt`、`risk_study_default_detail.md`
- `risk_config_variants/P0-default.json` … `P9-clear-tail.json`（10 个）
- `risk_grid_summary.json`（651.5 KB）、`risk_grid_summary.md`、`run_risk_grid.py`
- `household_real_smoke.console.txt`、`pytest_full.txt`、`README.md`

## 2. 实际执行的运行（命令、退出码、结果）

解释器：`& 'C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe'`；均在仓库根执行；全部 `--source cache`（不触网）。

| # | 运行 | 退出码 | 实际结果 |
|---|---|---|---|
| 1 | `bubble.permanent backtest --portfolio STAGE3-VALIDATION --start 20150105 --end 20250331 --source cache --today 2026-12-21 --json-out ... --markdown-out ...` | 0 | 2488 交易日；主 813,320.55 / TWR 67.63% / 年化 5.17% / TWR MDD 10.80% / 权益 MDD 5.42% / 费用 1,914.02 / 198 成交 / 0 再平衡；固定 172,723.29 / 72.72% / 5.48% / 12.60% / 12.60% / 460.60 / 8 成交 / 1 次再平衡（2025-02-28→03-03）；基准主 29.99% / MDD 45.24%，固定 28.82% / 45.45%；累计投入 584,250；现金利息 14,675.82/5,419.62；与 Task 4 §9 逐项一致 |
| 2 | `bubble.risk_study --start 20150105 --end 20250331 --source cache --modes buy_hold reduce_clear clear_only --json-out .../risk_study_default.json` | 0 | 2488 日（预热 245）；buy_hold +28.23% / MDD -45.37% / 成本 398.36；reduce_clear -17.12% / -50.83% / 41 episodes（23/18）/ whipsaw 22 / 成本 20,459.71 / 72 成交；clear_only -20.37% / -51.00% / 18 episodes / whipsaw 10 / 成本 14,623.51 / 35 成交；漏 ATH 0/2 两者；漏摆动 rc 0/8、co 2/8；0 expired；2015 起始 8 日 0% 暴露、2015-01-15 首次买回 34,400 股；2025 为 57 日部分年 |
| 3 | `& $py validation-artifacts/run_risk_grid.py`（内部逐 profile 调 `bubble.risk_study --risk-config risk_config_variants/<P>.json --source cache --modes buy_hold reduce_clear clear_only`） | 10/10 exit 0 | 10 profile × 2 overlay = 20 候选；**0/20 通过预注册门槛**；全期 MDD 20/20 均深于 buy_hold；费用 19/20 >10,000；P4-tail-only clear_only 接近但 G2/G3/G6 不合格；P6-rec10 收益高但因 MDD/成本/稳定不合格，且对 recovery_days 极端敏感 |
| 4 | 临时目录真账本冒烟：`permanent init P1 --start-date 20150105 --initial-capital 0` → `run --date 20250331 --source cache` → `status`；`household init H1 --core-portfolio P1 --start-date 20150105` → `run` → `status` → `overview`（`--portfolio-root/--household-root/--paper-root` 均指系统 temp；结束后删除） | 0 | 核心：2488 日，期末 813,320.55、TWR 67.63%、TWR MDD 10.80%、权益 MDD 5.42%、费用 1,914.02、198 成交、现金 211,018.41、现金利息 14,675.82——**与回测主分支完全一致**；家庭：123 笔 × 5,000 = 615,000（核心 584,250 / 主动现金桶 30,750），首笔 2015-01-05、末笔 2025-03-03；overview：总权益 844,070.55 = 核心 813,320.55 + 桶 30,750；实际 股票 19.98% / 债 20.97% / 金 30.40% / 现金 28.64%；无 15–35% 告警；95/5 `consistent`；主动账本 0 个 |
| 5 | `& $py -m pytest -q -W error tests`（**代码冻结后最终收尾**） | 0 | **1794 passed in 40.77s**，0 failed（首轮 1789；Task 4 fix round 2 新增 5 例）；未修改测试；全部实现任务（共享任务板 `task-1`…`task-10`）均 completed |
| 6 | **代码冻结后复跑**（lead 宣布 Task 4 fix round 2 / Task 5 fix 完成、仅剩 review read-only 后） | 0 | `permanent backtest` 重写 JSON 与首轮 **SHA-256 字节一致**（`4705615…`）；默认 `risk_study` 重跑 JSON 与首轮 **SHA-256 字节一致**（`20810cf…`）；临时账本 + household 冒烟逐项一致（813,320.55 / 844,070.55 / 123 期 / 30,750）；`pytest` 1794 passed in 40.77s → 冻结代码未改变报告数字/风险结论 |
| 7 | 清理与只读检查 | — | 临时账本/网格完整 JSON 已删；`data/portfolio`、`data/paper` 不存在；`data/derived/cash_yield.csv` 不存在；缓存 SHA-256 与运行前一致（报告 §1.2）；未创建真实账本 |

未执行：联网重抓/更新数据、回填 `breadth_online.csv`、创建真实 `data/portfolio/`/`data/paper/`、真实 `paper` 风控运行、定时自动化、exe UI、任何真实资金操作。

## 3. 核心结论（给控制器/用户）

### 3.1 永久组合（正面结论，可复现）

- 真实缓存回测**成功且可复现**；数字与 `task-4-report.md` §9 **逐项一致**（无偏差）；本次独立跑临时账本再次得到同样的期末权益 813,320.55 / TWR 67.63% / 费用 1,914.02，说明回测与账本内核一致。
- 95/5：主回测只含核心 4,750/月；123 期 = 584,250；主动 250/月 → 家庭现金桶 30,750；临时总览总权益 844,070.55。固定分支是纯核心 100,000（不是总账户 95/5 拆分）。5% 主动仓未部署、未回测收益。
- 现金收益为 **1.5% fallback**（无 `cash_yield.csv`）；报告/账本/runbook 全部标注；不得当作真实余额宝。
- **无 7%/9% 声明**；120 万/168 月仅作为阶段 4 展示假设的说明，未计算、不承诺。

### 3.2 风控 overlay：**未通过验证；不建议默认启用**（需控制器/用户裁定）

- 默认候选（`config/risk_rules.json` 未改）：reduce_clear 41 episodes（23 reduce/18 clear）、whipsaw 22、全期 -17.12%、MDD -50.83%、成本 20,459.71（≈本金 20.5%）、72 笔成交、误触发 24/41=58.5%；clear_only 18 episodes、whipsaw 10、-20.37%、MDD -51.00%、成本 14,623.51、误触发 11/18=61.1%；buy_hold +28.23% / -45.37% / 成本 398.36。
- 压力年 MDD：reduce_clear 4/4 更浅、clear_only 3/4 更浅（2022 更深 2.75pp）；但全期 MDD 更深、收益大幅变差、成本/换手高；**不足以支持启用**。
- 漏触发两种口径：ATH 2 笔两 overlay 均 0/2（低估）；摆动 8 笔 reduce_clear 0/8、**clear_only 2/8**（2022-07-04→2022-10-31、2023-01-30→2024-02-02）。不得只引用 ATH 0/2。
- 2015 起始：2014-12-31 收盘 clear → 2015-01-05~01-14 共 8 个交易日 0% 暴露，2015-01-15 首次买回 34,400 股 @2.887303，2015-01-20 又清仓；2015 对比含此特殊因素。2025 仅 57 个交易日，年化放大。真实数据 0 笔 expired（失败重试仅离线单测覆盖）。
- 网格：10 profile（P0 默认、P1–P4 逐步放宽、P5 rec3、P6 rec10、P7 rf0.35、P8/P9 clear-only 敏感/尾部档），**20 个候选 0 个通过预注册门槛**；20/20 全期 MDD 深于 buy_hold（-46.33%~-56.47%）；19/20 费用 >10,000；仅 3/20 通过收益门槛；唯一通过成本门槛的 P4-tail-only clear_only（+20.00%、-46.33%、费用 9,622.97、19 笔、9 episodes、whipsaw 3）仍因 MDD 深 0.96pp、压力年 2/4、ATH 漏 1/2、摆动漏 3/8 不合格。
- **P6-rec10 值得特别说明（不是推荐）**：只把 `recovery_days` 5→10，reduce_clear 全期 -17.12%→+44.17%、clear_only -20.37%→+45.27%、4/4 或 3/4 压力年 MDD 更浅；但全期 MDD -51.78%/-52.25%、成本 19,885.75/13,296.91、whipsaw/episodes rc 12/28；且单参数翻转约 61pp 表明高度路径敏感/过拟合，不合格，不应写入 config。
- **建议**：(1) `config/risk_rules.json` 保持原候选默认值不变（本次未改），并在文档/记忆中标注“未验证”；(2) 不把风控默认启用；控制器已把设计 §14.13/§9.7 按验证结果更新（新增 §十九，改为不推荐默认启用），并按“未验证保护性试验”披露（runbook 已这样写）；(3) 若继续研究，先做时间切分/样本外、跨标的、邻域敏感性与换手/成本改进，再谈阈值入 config。**控制器已裁定：不默认启用；不需要改产品代码。**

### 3.3 发现/差异/说明

- **Task 7 报告 buy_hold 收益的 0.01pp 舍入差**：Task 7 §7 表写 +28.24%；本次 JSON `total_return=0.2823499648…` → 两位小数 +28.23%（本报告/网格统一用 +28.23%）。其余（episodes 41/23/18、whipsaw 22/10、成本、MDD、漏触发、0 expired、2015 起始、2025 57 日）与 Task 7 §7 一致。非缺陷。
- **代码冻结后复核**：lead 在 19:35 左右宣布代码冻结（Task 4 fix round 2 done、Task 5 fix done、review-task4 仅只读复查）后，按最终代码重跑：永久组合回测 JSON 与首轮 **SHA-256 完全一致**（主 813,320.55 等不变）；默认风险研究 JSON 与首轮 **SHA-256 完全一致**（`risk.py`/`risk_study.py` 自 19:09 未变）；临时账本 + household 冒烟逐项一致；全量测试最终 **1794 passed in 40.77s**（新增 5 例来自 Task 4 fix round 2）。首轮全量 1789 passed 的结果不再作为最终计数。
- Task 4 §9 写“2025 年 `month_end_checks=3`”；本次全期 `month_end_check=123`（2015–2025 共 123 个月末），2025 年内 3 个（2025-01-27、02-28、03-31）；两者不矛盾。报告按 JSON 实际值写。
- `boundary_breach` 事件数是“每个越界宽类一条”，主分支 21 条 vs 越界月末 12 个（2015:8 + 2016:4）不矛盾；固定 16 条 = 越界月末 16 个（2023:3+2024:11+2025:2）。
- 网格“预注册门槛”写入 `run_risk_grid.py` docstring 与 `risk_grid_summary.json`；先落盘脚本再运行；所有 10 profile 全量报告，无事后挑结果。脚本为研究脚本，非产品代码/测试。
- 本轮未发现产品代码缺陷/阻塞；所有运行 exit 0、测试全绿。此前 Task 7 的真实冒烟数字、Task 4 §9 数字均能复现。

## 4. 仍未被验证 / 遗留（与报告 §8、runbook §10 一致）

1. **真实当前数据**：只到 2025-03-31；`breadth_online.csv` 未回填；无 2025-04 及以后行情；真实当前运行前须 WorkBuddy/Tushare 回填与更新缓存（先核对 `limit_status` 5/6）。
2. **真实 `data/portfolio/`、`data/paper/` 创建与首次真实运行**：未执行；需用户授权；`unverified_tail` 真实补检/连续多日补跑/`date=None` 回落/真实错误 ack 等只由单测+本次单次临时全量跑通覆盖，未在生产根连续运行。
3. **真实 paper 风控运行**：未执行；风控只由合成测试（`tests/test_risk_paper.py` 等）与 510300 研究验证；真实个股/主动仓的风控行为、晋级影响未验证。
4. **风控样本外/跨标的**：未做；当前全部样本内、510300 代理；真实数据 0 笔 expired（失败重试仅合成测试）。
5. **现金收益真实序列**：`cash_yield.csv` 缺失 → 1.5% fallback；现金利息/TWR 数字为假设结果；真实余额宝历史未验证。
6. **5% 主动仓**：未回测（现金桶仅计息 0、未部署、不自动注入 paper）；`household` 的 active-book/stale/missing/ambiguous/手动划款对账仅离线测试或用例，未真实多账本验证。
7. **固定分支口径**：纯核心 100k 对照，不是总账户 95/5；未跑“总账户 10 万”变体。
8. **120 万/168 月、5%/7%/9%**：未验证、未计算、不承诺；留阶段 4。
9. **条件 D**：阶段 2 遗留，仍未验证（用户要求记住）。
10. **联网/自动调度/exe UI**：未执行/未做；DSH 未创建定时任务；UI 留 exe 阶段。
11. **现金/成本口径**：`risk_study` 现金 0% vs 永久组合 fallback 1.5%，不可直接横比；ETF 成本含保守印花税。

## 5. 给控制器/下一棒的具体事项

- 阅读 `docs/stage3-validation-report.md` §0/§5.7/§6.5 并把“**风控默认候选未通过验证、不建议默认启用**”写入台账/最终答复；如需修改 `config/risk_rules.json` 或改变“新主动账本统一启用”的口径，请由控制器/用户明确决定并留档（本任务未改 config/设计）。
- 若确认保持现状：`config/risk_rules.json` 维持候选默认（未验证），runbook 已按“知情后才启用、不称已验证”表述。
- 建议把 `validation-artifacts/` 作为审计证据保留（22 个文件，约 9.8 MiB；若不保留大 JSON，至少保留 `.md`、`risk_grid_summary.*`、`run_risk_grid.py`、console、pytest 输出；报告/README 已列哈希）。
- 真实数据/回填/真实账本/自动化等需 WorkBuddy 或用户授权：见报告 §9 与 runbook §11 的“回 WorkBuddy 同步事项”。
- 若未来提供真实 `cash_yield.csv` 或更新数据到 2025-04 之后：按报告 §3 命令重跑回测/风险研究并更新报告数字（当前结论可能随数据变化；尤其风控结论只针对 2015–2025-03 这段 510300）。

## 6. 写入范围自查

- 写入：`docs/stage3-validation-report.md`（新）、`docs/stage3-runbook.md`（新）、本报告（新）、`validation-artifacts/**`（新：README、JSON/MD/console、10 配置变体、网格脚本、pytest 输出）。
- 未改：`bubble/**` 产品代码、`config/**`、`tests/**`、既有 docs、计划/设计/台账、`.workbuddy`、cache/derived 数据；未安装包；无 git 操作；未派发子代理。
- 临时产物：系统 `%TEMP%` 的 `bubble_stage3_smoke_*`、网格完整 JSON、分析脚本均清理；仓库内无残留临时文件；`data/portfolio`、`data/paper` 不存在；`data/derived/cash_yield.csv` 不存在。

## 7. 完成定义核对（task-8 brief）

- [x] 数据：四只 ETF + 510300 + sh000001 真实缓存就绪（2733 行/2014-01-02~2025-03-31，snapshot 2026-12-21）；`breadth.csv` 3700 行；未重抓；报告记录来源/快照/哈希。
- [x] 永久组合回测：主分支（0 + 总月供 5000 → 核心 4750）、固定本金 100k、510300 基准；真实缓存重跑；年度/压力年表、TWR/权益 MDD、成本/贡献/现金 fallback；临时真账本交叉一致。
- [x] 风险 overlay：默认候选三模式 + 2015/2016/2018/2022/全程；episodes/触发日期/类型/持续/恢复、whipsaw、误触发、两种漏触发、成本、0 expired、2015 起始、2025 部分年；默认候选“未验证、不建议默认启用”。
- [x] 阈值校准：10 profile 预注册网格（含放宽/严格/clear-only/recovery_days/reduce_fraction）；全量报告；0/20 通过；结论未验证；`config/risk_rules.json` 未改；明确 in-sample 过拟合风险。
- [x] 全量测试：`-q -W error tests` → **1794 passed in 40.77s**（代码冻结后最终；首轮 1789）；0 failed；未改测试。
- [x] `docs/stage3-validation-report.md`：来源/方法/命令/结果/限制/未验证/回 WorkBuddy 同步事项/episodes 全表。
- [x] `docs/stage3-runbook.md`：permanent/household/paper risk/risk_study 完整用法、首次/日常、月末/unverified_tail、数据前置、cash fallback、错误恢复/ack、WorkBuddy 切换规则、UI 延后、限制、真实验证状态。
- [x] 本报告 + 原始证据；未修改不应修改的文件。
