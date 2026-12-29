# SDD ledger — plan: C:/Users/July Workshop/Desktop/Target/Bubble V0.1/docs/superpowers/plans/2026-12-20-bubble-阶段1-闭环验证.md

Spec: C:/Users/July Workshop/Desktop/Target/Bubble V0.1/docs/superpowers/specs/2026-12-20-bubble-阶段1-闭环验证-design.md
Workspace: C:/Users/July Workshop/Desktop/Target/Bubble V0.1（非 git 仓库；无 commit/SHA/diff）
执行方式：子代理模式（用户选定）；pip 安装：用户选择先不装 baostock/akshare，测试全离线 fake，联网冒烟留待后续授权。

## 裁定（Rulings）

- Ruling: 工作区非 git，无 commit / SHA / diff；审查直接读实现者写出的文件与报告，版本记录写本 ledger — 强走 git 流程会失败 — 若误以为存在 git 历史，审查会找不到证据。
- Ruling: 子代理调用不暴露 model 参数；沿用会话默认模型 — 成本略高，不影响质量 — 若错，只是贵一点。
- Ruling: 表达式语言在 spec §10.3 列出的函数之外新增 `amplitude_target(n, mult)`，用于落实 spec §10.5 与默认 11 的日线振幅挂单价公式（受限语言无 median / 掩码能力，不用新函数无法表达 spec 要求的精确挂单价）— 若错，仅影响止盈挂单价表达，需改回其他实现。
- Ruling: `stages/尾盘绝技.signal.json` 同时写 `take_profit.price` 与顶层 `take_profit_price`（字符串相同），按 Task 3 别名规则允许（二者都给必须一致）；`stop_loss_price: null` 合法（可选）。
- Ruling: 阶段 1 的 `pipeline` 只编排单标的 stage 闭环（含公式/SignalSpec/广度/指数）；`portfolio` 作为独立模块交付与测试，不接入 `pipeline` CLI（spec §12 定位为资产配置组合回测，未要求并入单标的 pipeline）— 若错，仅需后续在 CLI 加子命令。
- Ruling: 既有 331 个测试只允许追加新用例到 `tests/test_engine.py` / `tests/test_report.py`，不得改动既有断言；新功能全部走可选列/可选 meta 字段以保证默认行为不变。
- Ruling: 真实联网冒烟（baostock sh600000、akshare 510300、构建真实广度表、尾盘绝技真实回测）用户选择暂不安装 pip 包 → 本轮不执行，仅在最终报告标注「未执行，待授权」。

## 开工前冲突扫描（preflight）

### 任务间共享文件/接口的配对表

| 任务对 | 共享文件/接口 | 生产方 → 消费方 | 扫描结果 |
|---|---|---|---|
| T1 ↔ T8 | `bubble/breadth.py`：`load_breadth(path)` | T1 返回列 `date, up_count, limit_down_count, total`（date=datetime64）→ T8 读取并用 `date` 范围检查、merge 到信号帧 | ✅ 一致（列名/类型同名） |
| T2 ↔ T8 | `bubble/sources.py`：`fetch_daily(code, start, end, *, asset, source, cache_dir, refresh, validate)` | T2 产出统一列 + `is_st` → T8 以 `validate=False`、`asset="auto"`/`"index"` 调用，并 monkeypatch `bubble.pipeline.fetch_daily` | ✅ 一致（T8 明确顶层 import 便于 patch） |
| T2 ↔ T8 | 错误语义 | T2 两路失败 `ValueError` 点名源 → T8 让异常冒泡给 `main` 返回 2 | ✅ 一致 |
| T3 ↔ T4 | `SignalSpec` 字段与 `load_signal_spec` | T3 定义字段/别名规则/白名单 → T4 JSON 的键与值逐字匹配（含顶层 `take_profit_price` 同名、`stop_loss_price: null`） | ✅ 一致（已裁定别名） |
| T3 ↔ T8 | `evaluate_signals(df, spec, *, market, breadth, warmup)` | T3 返回 `signal`(int 0/1) + 可选 `take_profit_price`/`stop_loss_price` → T8 传入 `market`(date, market_close)/`breadth` 并裁剪 | ✅ 一致 |
| T4 ↔ T8 | `stages/尾盘绝技.signal.json` 的 `formula` 相对路径 | T3 `load_signal_spec` 按 `PROJECT_ROOT` 解析 → T8 直接读 spec | ✅ 一致 |
| T5 ↔ T6 | `engine.BacktestResult` / `trades` 固定字段 | T5 不改 trades 字段 → T6 在 portfolio trades 追加 `code`（前四字段不变），`cost.apply_costs` 保留额外键 | ✅ 一致（额外键不破坏固定字段） |
| T5 ↔ T8 | 引擎可选列 `take_profit_price` / `stop_loss_price` | T3 生成列 → T8 把列带入裁剪后帧 → T5 在列存在时启用盘中止盈止损/latch | ✅ 一致 |
| T6 ↔ T7 | `classify_stage`/`summarize_stage(trades)` | T7 按 FIFO 配对 `date/side/shares`，`code` 存在则分组 → T6 trades 带 `code` | ✅ 一致 |
| T6 ↔ T8 | `portfolio.run_portfolio_backtest` / `ReportMeta` | T6 返回 `BacktestResult`（五字段）→ 可被 `report.export_backtest` 消费；T8 不在 CLI 调用（已裁定） | ✅ 一致 |
| T7 ↔ T8 | `ReportMeta` 新增 9 个可选字段 + `summarize_stage` 返回键 | T7 定义字段名/渲染条件 → T8 按同名关键字构造 meta，读取 `label/median_holding_days/thresholds` | ✅ 一致 |
| T1 ↔ T2 | 数据读取路径 | 二者各自读不同数据（T1 本地 `stock data/`，T2 网络+缓存），无共享文件 | ✅ 无冲突 |
| T3 ↔ T5 | 价格列名与语义 | T3 输出列名 `take_profit_price` / `stop_loss_price`；T5 按同名列撮合 | ✅ 一致 |

### 每个任务自身一致性

| 任务 | 测试 vs 代码规格 vs 文件 | 扫描结果 |
|---|---|---|
| T1 breadth | 测试 GB18030 合成 CSV、列 `BREADTH_COLUMNS`、`load_breadth` 缺列报错；实现 `build_breadth/load_breadth/main` 同列名 | ✅ 自洽 |
| T2 sources | 测试 monkeypatch `_load_baostock/_load_akshare/_today`；实现同模块自有 akshare 抓取（不走 data 私有加载器），`validate` 关键字在签名与测试均出现；`asset="index"` 需前缀与 pipeline 默认 `sh000001` 一致 | ✅ 自洽 |
| T3 signal | 测试覆盖白名单键、别名、AST 安全、缺列、布尔、NaN warmup、状态机、价格列；实现 `amplitude_target` 已裁定允许；`exit_timing` 不属 SignalSpec 字段（pipeline 固定 `次日开盘`） | ✅ 自洽 |
| T4 tail signal | JSON 全部键在 T3 白名单内；`formula` 相对路径存在；测试断言关键词均出现在 JSON 文本中；`entry` 非空、`exit` 空表合法 | ✅ 自洽 |
| T5 engine | 测试列出的场景（T+1、跌停、同日双触发止损优先、latch、同日不回买）均在实现规则中逐条写明；无这两列行为不变（既有 331 断言不改） | ✅ 自洽 |
| T6 portfolio | 测试覆盖归一化、首次建仓、月末调仓次日开盘、现金非负、缺行跳过、回撤手算、非法输入；实现规则逐条对应；cost_params 默认 None→DEFAULT_PARAMS 兼容签名 | ✅ 自洽 |
| T7 classify+report | 测试边界 5/6/60/61 与 numpy busday_count 口径一致；report 新增字段全部带默认值，默认输出不变；`summarize_stage` 键与 T8 使用一致 | ✅ 自洽 |
| T8 pipeline | 测试全部 monkeypatch `fetch_daily` 与临时 CSV/JSON；覆盖端到端产物、meta 新字段渲染、广度超覆盖、覆盖校验失败、错误返回 2；实现 12 步与测试断言一一对应 | ✅ 自洽 |

预检结论：无阻止开工的冲突；裁定的 4 项实现边界（amplitude_target、别名 JSON、portfolio 不并入 pipeline、联网冒烟暂不执行）已记录于上。

## 进度

- Task 1: complete — 实现完成（DONE_WITH_CONCERNS；新增 `bubble/breadth.py`、`tests/test_breadth.py` 12 用例；聚焦 12 passed，全量 343 passed 无警告）。独立审查 ✅ Spec compliant / Approved（Critical 0）。
- Task 2: complete — 实现完成（DONE；新增 `bubble/sources.py`、`tests/test_sources.py` 25 用例；聚焦 25 passed，全量 368 passed 无警告）。独立审查 ✅ Spec compliant / Approved（Critical 0）。
- Task 3: complete — 实现完成（DONE；新增 `bubble/signal.py`、`tests/test_signal.py` 115 用例；聚焦 115 passed，全量 483 passed 无警告）。独立审查 ✅ Spec compliant / Approved（Critical 0 / Important 0）。确认允许位运算 `& | ~`（spec §10.3 要求）与 `amplitude_target`（已裁定）。
- Task 4: complete — 实现完成（DONE；新增 `stages/尾盘绝技.signal.json` 逐字、`tests/test_signal.py` 追加 3 个 `test_tail_*`；聚焦 3 passed、全量 486 passed 无警告）。独立审查 ✅ Spec compliant / Approved（Critical 0 / Important 0）。
- Task 5: complete — 实现完成（DONE；修改 `bubble/engine.py` 可选盘中价列与 latch，`tests/test_engine.py` 追加 13 用例；聚焦 45 passed，全量 499 passed 无警告）。独立审查 ✅ Spec compliant / Approved（Critical 0 / Important 0）。
- Task 6: complete — 实现完成（DONE_WITH_CONCERNS；新增 `bubble/portfolio.py`、`tests/test_portfolio.py` 14 用例；聚焦 14 passed，全量 513 passed）。独立审查 ✅ Spec compliant / Approved（Critical 0 / Important 0）。
- Task 7: complete — 实现完成（DONE；新增 `bubble/classify.py`、`tests/test_classify.py` 12 用例；`bubble/report.py` 追加 9 可选 meta 字段与条件渲染、`tests/test_report.py` 追加 3 用例；全量 528 passed；默认报告 sha256 不变）。独立审查 ✅ Spec compliant / Approved（Critical 0 / Important 0）。
- Task 8: complete — 实现完成（DONE，8 新增 / 全量 536 passed），独立审查 Needs fixes（2 Important：ST 报告阈值失实、校准测试无法证伪）；fix round 1/5（2 addressed, 0 open — ST 逐行板块/全 ST 显示、校准索引判别用 sh000300 + --index-code 覆盖；13 pipeline tests / 全量 541 passed），复核 ✅ All findings addressed, no new Critical/Important breakage。

- Ruling: 最终审查 Findings 分诊：Important 1–3 与 Minor 4–8 在本轮修复；其余台账 deferred minors 与已知限制（无真实联网冒烟、分时规则未评估、广度表止于 2025-03-31、portfolio 微额成交负现金边界等）维持 deferred，不阻塞阶段 1 合并 — 若错，后续冒烟或阶段 2 接在线数据时再发现并补。
- Ruling: Task 1 审查 Important #1（全量 5368 文件 concat 峰值内存未验证，估 1–2GB）不在 Task 1 返工；由控制器在 Task 8 验收阶段实际运行 `python -m bubble.breadth build` 全量构建一次，若 OOM/超时/失败则立即开修复改为按日增量累加。理由：brief 已指定该做法、12 个合成用例正确；全量实测是可行性判据 — 若错，验收时才发现并补一次修复。

- Ruling: Task 6 实现者指出计划示例「首日 10.0/20.0、0.6/0.4 买 6000/2000 股 = 100000 元」在默认成本下无法保持现金非负；按「买入按可用现金比例缩减、现金不得为负」优先，测试夹具改用 9.9/19.8 验证满目标股数，并另加边界用例验证缩放为 5900/1900。接受该处理，不修改规则。
- Ruling: Task 2 审查 Important #1（baostock 停牌日空字符串可能触发数值转换失败并回退 akshare，导致 is_st 全 False / volume 量纲可能不同）不在本轮改代码：当前失败会走回退或报错，不在无真实数据时猜格式；列入「真实联网冒烟必查项」，用户授权安装后首次冒烟若确认 baostock 返回空串，则改为对停牌行容错并补测试。理由：spec 要求真实数据验证，测试全离线；若错，首次冒烟暴露并修。
- Ruling: Task 2 审查 Important #2（Task 8 CLI `--data-source cache` + `--refresh` 组合必报错）由 Task 8 pipeline 在调用 sources 前显式校验并抛 `ValueError`（消息说明二者互斥），并补测试；sources 保持现状。理由：CLI 层参数冲突应在入口拦截 — 若错，用户会看到明确错误而非堆栈。
- Ruling: Task 2 审查 Minor 项（全角数字 `\d{6}` 误接受、akshare 指数先裁剪后 shift 首行 NaN、缓存写非原子、缓存读回未验 source/adjust_available、`except Exception` 过宽、`result.fields` 空/缺未测、`.pytest_tmp_task2/` 残留）全部记为 deferred minors，不阻塞。

- Task 8 验收（控制器独立验证）：
  - `python -m pytest -q -W error tests` → **541 passed in 9.91s**，无警告。
  - `python -m bubble.breadth build --data-dir "stock data" --out data/derived/breadth.csv` → **3700 行，2010-01-04 ~ 2025-03-31，67.5s**，无 OOM、无 NaN；期间无 5368 文件内存问题 → Task 1 审查 Important #1 实测通过，不需改增量累加。
  - 受保护模块行数核对：`data.py 150 / adjust.py 151 / stage.py 231 / formula.py 645 / cost.py 152 / main.py 199` 与原基线一致（未改动）。
  - `python -m bubble.pipeline --help` / `python -m bubble.breadth --help` 正常输出。
  - 真实联网取数冒烟未执行（用户选择先不装 baostock/akshare）→ 已知限制，待授权。

- 最终全分支审查：**Ready to merge? With fixes**（3 Important + 若干 Minor，无 Critical）：
  - I1 `pipeline.py:327` 板块推断用原始 `args.code`，带点代码 `sh.688981`/`sz.300750` 被误判 main 9.7%。
  - I2 `pipeline.py:254-256,311,320-324` vs `signal.py:1181-1186` 预热只按 `--warmup-bars` 未按 spec AST 所需回看（如 `ma(close,120)` 前 ~40 根请求区间静默 False 且报告称预热充足）。
  - I3 `report.py:175-194` + `portfolio.py:159-165` 成交明细表不渲染 `code`，组合报告无标的列。
  - Minor 建议同轮修：report 静态「其他档位（未生效）」文本在全 ST 时自相矛盾（1 行）；`exit_rules_note` 仅有 take_profit 时谎称有盘中止损/止损优先；指数取数未做覆盖校验；`--initial-capital` 未校验有限 >0（inf 可致 OverflowError）；portfolio 日历含非权重标的日期可能挪动调仓信号日。
  - 其余 deferred minors 判定不阻塞合并，维持台账记录。
  - 派单个最终修复代理（phase1-final-fix）处理全部发现项，随后一次 scoped re-review。
- 最终审查修复波：1 个修复代理处理 Important 1–3 + Minor 4–8（带点代码板块、spec 所需回看预热、报告标的列、动态档位文本、exit_rules 口径、指数覆盖校验、initial-capital 校验、组合日历只取正权重标的）；新增 14 个覆盖测试；全量 `python -m pytest -q -W error tests` → **555 passed in 11.58s**；默认报告 sha256 不变。Scoped re-review：**8/8 ADDRESSED，no new Critical/Important breakage**（2 项文案/冗余 out-of-scope 观察，非阻塞）。
- 最终控制器独立验证：`python -m pytest -q -W error tests` → **555 passed in 11.21s**；受保护 6 模块行数仍 1528 行（未改）；`data/derived/breadth.csv` 87KB（3700 行）；工作区仍 NOT_GIT。

## 遗留 / 已知限制

- Task 8 deferred minors（审查认定不阻塞）：
  - `bubble/report.py:310` 固定静态文本「其他档位（未生效）：ST 5.00% / 创业板 20.00% / 科创板 20.00%」在全 ST/显式 `--board ST` 时与同段「本次有效阈值 5.00%（板块 ST）」自相矛盾（既有 report.py 问题，非 Task 8 引入）。
  - `bubble/pipeline.py:301` `prev_close` 首行 NaN，若未来 spec 裸引用 `prev_close` 且无回看会报缺失（当前尾盘 spec 不受影响，amplitude_target 走 close 兜底）。
  - `bubble/pipeline.py:85` 重复维护数据源 choices（未从 sources 导出常量）。
- Task 7 deferred minors（审查认定不阻塞）：
  - `bubble/report.py:235-253` 空字符串视为默认不渲染（略偏离「非默认 None 即渲染」字面；可加测试钉住行为）。
  - `tests/test_report.py:432-463` 仅断言 token 存在，未断言字段落在正确章节内。
  - `bubble/classify.py:69` 卖早于买的乱序输入会产生负 `busday_count`（未在 docstring 说明）。
  - `bubble/report.py:232-251` `_opt(label, value)` 小助手可简化条件渲染。
- Task 6 deferred minors（审查认定不阻塞）：
  - `bubble/portfolio.py:386` 极端情形卖出成本 > 回款（成交额 < 约 5.02 元）时现金可为负，与 docstring「永不为负」不符（默认费率下仅微型成交理论可达）。
  - `bubble/portfolio.py:66` `float(raw)` 接受字符串/布尔权重；`:335` 零权重标的也校验开盘价，NaN 时误报。
  - `bubble/portfolio.py:125` 非权重标的日期也进日历，可能影响「期间末端」判定（建议明确「所有标的」口径）。
  - `bubble/portfolio.py:189-208` 50 次未收敛时按权重顺序贪心保底而非等比例缩放（极端多标的+最低佣金场景）。
  - `bubble/portfolio.py:211-221` 不可达死代码；`:99` `raise` 不可达。
  - 工作区残留 `.pytest_tmp_task6/`。
- Task 5 deferred minors（审查认定不阻塞）：
  - `bubble/engine.py:376,389` 触发离场但 `open_qfq` 为 NaN 且 volume>0 会抛“成交价格无效”，而 high/low NaN 跳过（处理不一致；规则未规定，可后续统一）。
  - `bubble/engine.py:377-383,390-396` 卖出并置 latch 代码重复，可提为局部辅助函数。
  - `tests/test_engine.py:1-14` 文件头验收重点未补盘中止盈/止损与 latch。
- Task 4 deferred minors（审查认定不阻塞）：
  - `tests/test_signal.py:1135` 追加段内局部 `from bubble.formula ...`（append-only 妥协，后续可移到顶部导入）。
  - `tests/test_signal.py:1146` 触发日 `high=10.7 >= amplitude_target`，止盈条件在入场日已为真，测试依赖状态机不在入场当日检查离场（建议注释说明）。
  - 报告文字 MA20 近似值 10.243 与实际 10.2561 偏差（不影响代码）。
  - 工作区根残留 `.pytest_tmp_task4fix` 等临时目录（后续统一清理）。
- Task 3 deferred minors（审查认定不阻塞）：
  - `bubble/signal.py:943-959,731-743` `amplitude_target` 内部若 `df` 已带 `prev_close` 列，warmup 后 NaN 被替换为 `close.shift(1)` 而不报错（与 brief「内部 prev_close 也校验」有张力；实际 `data.py` prev_close 仅首行 NaN，风险低）。
  - `bubble/signal.py:214-259,350-351` 直接构造 `SignalSpec(formula=...)` 不校验 formula 一致性（仅 `load_signal_spec` 把关）；报告 `__post_init__` 说法不准确。
  - 报告行数表述 1050 vs 实际 1260；测试用负成交量触发全放量回退（可补正成交量小用例）；合并后未断言输出不含 market_close/up_count/limit_down_count。
  - 工作区残留 `.pytest_tmp_task3/`（约 1.7M，非源码）。
- Task 2 deferred minors（审查认定不阻塞）：
  - `bubble/sources.py:91` `\d{6}` 接受全角数字（应 `[0-9]{6}` 或 `re.ASCII`）。
  - `bubble/sources.py:407-413` akshare 指数先裁剪后 `shift(1)` → 首行 `prev_close` NaN。
  - `bubble/sources.py:509-511` 缓存直接覆盖写非原子。
  - `bubble/sources.py:477-489` 缓存读回未校验 `source ∈ {baostock,akshare}` 与 `adjust_available` 全 True。
  - `bubble/sources.py:444` `except Exception` 也吞映射代码 TypeError/KeyError。
  - `tests/test_sources.py` 未覆盖 `result.fields` 缺失/空分支与全角数字。
  - 工作区根残留 `.pytest_tmp_task2/`（约 1.2M，非源码）。
- Task 2 真实联网风险（待冒烟）：baostock 停牌日数值字段是否为空串、baostock(股) 与 akshare(手) volume 量纲差异、指数接口字段/列名。

- Task 1 deferred minors（审查认定不阻塞，记入遗留）：
  - `bubble/breadth.py:122-125` `to_numeric`/`to_datetime` 异常不含文件名（5368 文件难定位坏单元格）。
  - `bubble/breadth.py:243-244,256-261` argparse 错误抛 `SystemExit(2)` 而非返回 2。
  - `bubble/breadth.py:60,66,75-81` 接受 `bj` 前缀却按主板 0.097 阈值（真实 5368 文件均 sh/sz，不影响；若未来纳入北交所需 30% 档）。
  - `bubble/breadth.py:214` `load_breadth` 静默丢弃多余列（可在 docstring 注明）。
  - `bubble/breadth.py:196` 直接写输出非原子。
  - `bubble/breadth.py:132-134` 20% 阈值下 `prev*0.8` 分位进位边界可能漏计个别真实跌停（spec 原文阈值；测试未覆盖）。
  - `tests/test_breadth.py:188-193` 缺列断言较宽（只查 `"前收盘价" in message`）。
  - 工作区根残留 `.pytest_tmp_task1/` 测试临时目录（非源码；后续可清理）。

## 真实联网冒烟记录（2026-12-21，控制者执行）

- 授权：用户确认 Tushare MCP 连接器已接通，并同意安装 `baostock`、`akshare` 执行阶段 1 联网冒烟。已装 `baostock 0.9.4`、`akshare 1.17.94`（Python 3.13.14）。
- Tushare MCP 连接器（非 Python 库，未接入 pipeline）：`trade_cal`（SSE 2025-01-01~10 返回 10 天含休市）、`daily`（600000.SH 7 行，含 pre_close/vol/amount）、`adj_factor`（2025-01 复权因子 16.1048）、`index_daily`（000001.SH 7 行）、`fund_daily`（510300.SH 7 行）均正常返回。
- baostock（主源）：
  - 股票 `sh600000` 2025-01-02~10：7 行，前复权（adjustflag=2）、无 NaN、`is_st` 映射正常。
  - 指数 `sh000001` 2025-01-02~10：7 行，无 NaN。
  - 停牌/ST 检查：`sh600112`（*ST 天成）2024-04-30 tradestatus=0 返回 `volume=""`、`amount=""`，`isST=1` 逐日正确；`sh600518`（2019-05-20 停牌）volume=0 不空。
- **冒烟发现并修复的 Bug**：baostock 停牌日 `volume` 空串经 `pd.to_numeric` 变为 NaN；engine 虽按 NaN 判停牌，但引用 `volume` 的信号表达式在预热后遇到 NaN 会 `ValueError` 报错。修复：`bubble/sources.py` 新增 `_fill_blank_volume`，仅把 baostock `volume` 空串记为 `0.0`（停牌），股票与指数路径均调用；新增测试 `tests/test_sources.py::test_baostock_suspended_blank_volume_becomes_zero`。修复后真实 `sh600112` 2024-04-30 volume=0 且无 NaN，引用 volume 的 SignalSpec 求值通过。
- akshare（备源）：首次短区间冒烟 `sh600000` 股票（qfq）与 `sh510300` ETF（qfq）成功（0.1~2.0s）；随后东财 `push2his.eastmoney.com` 对代理与被代理直连均 `RemoteDisconnected`/`ProxyError`（`stock_zh_a_hist`、`fund_etf_hist_em`、`stock_zh_index_daily_em` 全部失败）。判定为东财限流/断连的环境问题，非代码缺陷；akshare 指数兜底当前不可用，记为遗留风险。
- 量纲对照：同一天 `sh600000` baostock volume=78,907,129（股）vs akshare volume=789,071（手），差 100 倍。`_fetch_from_sources` 整段单源成功或整段切换，单次回测内量纲一致，相对比较（如 `volume > ma(volume,5)`）不受影响；但绝对量纲阈值会因源而异，记为遗留说明。
- 真实广度表：`data/derived/breadth.csv` 3700 行（2010-01-04 ~ 2025-03-31）已在验收阶段构建，本次直接使用。
- 尾盘绝技真实端到端（`python -m bubble.pipeline ... --signal-spec stages/尾盘绝技.signal.json`）：
  - `sh600000` 2024-01-01~2025-03-31：0 信号 0 成交（11 条入场条件全真 0 天；条件 5「一阳穿三线」最严，2024 全年仅 13 天）。
  - `sz300059` 2024-01-01~2025-03-31：0 信号 0 成交。
  - `sh600031` 2024-01-01~2025-03-31：3 天 signal=1，实际 2 笔成交（2024-03-13 买 7500@13.32；2024-03-18 卖 7500@13.03），最终 97,033.75 元，最大回撤 2.97%，归类「短线」，报告 `output/sh600031_backtest/report.md` 含成本明细、未评估规则与盘中止盈口径。
  - 缓存模式 `--data-source cache` 重跑 `sh600031` 结果逐字一致（97,033.75 / 2 笔 / 短线），且无 baostock 登录输出。
- 组合回测真实冒烟：`sh600031` + `sh600000`（前复权，2024-01~2025-03，60/40，月度再平衡，10 万）：24 笔成交，最终 149,254.03 元，最大回撤 14.53%，首次建仓与月度调仓顺序正常。指数对（sh000001/sh000300 等权）因 100 股整手需 ~30 万/手，10 万下 0 成交（仓位约束正常表现），100 万下首次建仓 2 笔正常。
- 修复后全量：`python -m pytest -q -W error tests` → **556 passed**（新增 1 项停牌空串测试）。受保护 6 模块未改动（sources.py 不在受保护清单）。
- 冒烟后遗留：akshare 东财接口当前不可用（阶段 2 自动每日跑建议优先 baostock，或接入 Tushare 作为 Python 备源）；baostock `login success!/logout success!` 直接打印到 stdout；尾盘绝技 11 条入场条件严苛导致多数标的无交易（非 bug）；真实 `stock data/` 广度表仍止于 2025-03-31。
