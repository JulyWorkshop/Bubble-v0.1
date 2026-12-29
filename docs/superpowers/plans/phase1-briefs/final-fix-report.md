# Final fix wave 报告：阶段 1（闭环验证）全分支审查修复

**Status:** DONE
**范围：** 仅修改 `bubble/pipeline.py`、`bubble/signal.py`、`bubble/report.py`、`bubble/portfolio.py` 与测试文件 `tests/test_pipeline.py`、`tests/test_report.py`、`tests/test_portfolio.py`、`tests/test_signal.py`，并新增本报告。未触碰 `bubble/data.py` / `adjust.py` / `stage.py` / `formula.py` / `cost.py` / `main.py`，未改 ledger，未改既有测试断言（仅更新 `tests/test_pipeline.py` 的 `install_fake_fetch` 假指数夹具使其覆盖所请求区间），无新增依赖，无子代理。

## 修复清单（Important 1–3 + Minor 4–8）

### Important 1 — 带点号代码板块推断（已修复）
- `bubble/pipeline.py:226` 新增 `_normalize_code_for_board`（去点号 `sh.688981` → `sh688981`、`sz.300750` → `sz300750`）；`bubble/pipeline.py:377` 改用归一化后的代码调用 `_infer_board`。显式 `--board` 优先级不变，`trimmed["board"]` 逐行值不变。
- 覆盖测试：`tests/test_pipeline.py:604` `test_pipeline_dotted_code_infers_board[sh.688981-科创板]` / `[sz.300750-创业板]`（断言 `本次有效阈值 20.00%（板块 科创板/创业板，来源：数据 is_st + 代码前缀推断）` 且不含 `板块 main`）。

### Important 2 — 预热忽略 spec AST 所需回看（已修复）
- `bubble/signal.py:1264` 新增公开 `required_lookback(spec)`（`__all__` :97），复用 `_parse_expression` 对 `entry/exit/stop_loss/take_profit_condition/take_profit_price/stop_loss_price` 取最大 lookback。
- `bubble/pipeline.py:296-299`：`required_warmup = max(args.warmup_bars, required_lookback(spec))`，`ext_start = start - max(120, required_warmup*2)` 自然日（默认 spec：`required=max(60,3)=60`，`ext_start` 仍为 120 天，既有输出不变）。
- `bubble/pipeline.py:370-374`：`warmup_note` 改为与实际预热行数和 `required_warmup` 比较（不足写 `实际预热不足：{actual}/{required} 个交易日`，充足写 `已按 {actual} 个交易日预热后裁剪`）。
- 覆盖测试：`tests/test_pipeline.py:630` `test_pipeline_warmup_note_uses_spec_required_lookback`（`ma(close,100)`、19 根预热线 → `fetch_daily.start == start-200天` 且报告 `预热：实际预热不足：19/100 个交易日`）；`tests/test_pipeline.py:656` `test_pipeline_sufficient_warmup_with_deep_lookback`（240 根、`start=dates[120]` → 取数起点 `start-200天`、报告 `预热：已按 120 个交易日预热后裁剪`）；`tests/test_signal.py:1340` `test_required_lookback_is_max_ast_inferred_lookback`（100 / 默认 2 / amplitude_target 7 / 非法窗口抛 `ValueError`）。

### Important 3 — 组合成交明细缺标的列（已修复）
- `bubble/report.py:175-206` `_render_trade_table`：任一成交带 `code` 时表头/分隔行/行内容追加 `标的` 列（`| 日期 | 标的 | 方向 | ...`）；无 `code` 时表头与每行字符串逐字保持原样。
- 覆盖测试：`tests/test_report.py:524` `test_report_trade_table_adds_symbol_column_only_when_trades_have_code`（组合 `run_portfolio_backtest` 两标的 → 表头含 `标的` 且行含 `| 2024-01-02 | sh600000 | 买入 | 10.00 |` 与 `sz000001`；默认无 `code` 报告表头不变且不含 `| 标的 |`）。默认报告 sha256 实测保持 `d475025d9256576f2d69cc01e1e1bbba5dbf07dc7448fbafb230b9ff122cc137`（60 行）。

### Minor 4 — 报告「其他档位（未生效）」静态文本与当前板块矛盾（已修复）
- `bubble/report.py:233-237,328`：按 `LIMIT_THRESHOLDS` 顺序动态拼接并排除 `meta.board`；main 输出逐字不变（`ST 5.00% / 创业板 20.00% / 科创板 20.00%`），ST 时列出 `main 9.70% / 创业板 20.00% / 科创板 20.00%`，创业板时列出 `main 9.70% / ST 5.00% / 科创板 20.00%`。
- 覆盖测试：`tests/test_report.py:496` `test_report_other_tier_text_excludes_active_board`。

### Minor 5 — `exit_rules_note` 仅止盈价时谎称盘中止损/止损优先（已修复）
- `bubble/pipeline.py:109-119` 新增 `_EXIT_TP_ONLY_NOTE` / `_EXIT_SL_ONLY_NOTE`，`:231-242` `_build_exit_rules_note(trimmed)` 按实际存在的 `take_profit_price` / `stop_loss_price` 列选择口径，`:445` 调用；两列齐全仍逐字使用 `EXIT_RULES_NOTE`。
  - 仅 TP：`盘中止盈 high>=take_profit_price 按 max(open,挂单价) 成交；无盘中价止损列，止损按信号退出规则与出场时点执行；跌停不卖；T+1；退场后防重入（...）`（不含 `盘中止损` / `止损优先`）。
  - 仅 SL：`盘中止损 low<=stop_loss_price 按 min(open,止损价) 成交；无盘中止盈列；...`（不含 `止损优先` / 止盈成交描述）。
- 覆盖测试：`tests/test_pipeline.py:732` `test_pipeline_exit_rules_note_tailored_to_price_columns`（含 TP-only 与 SL-only 两条路径）。

### Minor 6 — 指数取数未做覆盖校验（已修复）
- `bubble/pipeline.py:326-332`：对 `idx_raw` 调用 `validate_coverage(idx_raw, ext_start, end_iso)`（预热 + 请求区间），失败包装为 `ValueError` 点名指数代码与 `ext_start ~ end_iso` 并保留原覆盖不足原因。
- 夹具：`tests/test_pipeline.py:165-166` 当未显式注入 `index=` 时，`install_fake_fetch` 按实际请求 `[start,end]` 生成假指数帧（覆盖预热+请求区间），既有断言未动。
- 覆盖测试：`tests/test_pipeline.py:684` `test_pipeline_short_index_data_raises_with_code_and_range`（指数帧起于 2023-09-01、止于 2024-03-01 → `ValueError` 消息含 `sh000001`、`expected_ext`、`未覆盖`；仅两次取数调用）。

### Minor 7 — `--initial-capital` 未校验有限 >0（已修复）
- `bubble/pipeline.py:269-272`：在参数解析后、调用任何数据源前校验 `math.isfinite` 且 `> 0`，否则 `ValueError` 点名 `--initial-capital`。
- 覆盖测试：`tests/test_pipeline.py:713` `test_pipeline_rejects_invalid_initial_capital[0/-1/nan/inf]`（均 `ValueError` match `initial-capital` 且 fake `fetch_daily` 调用列表为空）。

### Minor 8 — 组合日历包含非权重标的日期（已修复）
- `bubble/portfolio.py:103-135` `_prepare_frames(data, calendar_codes)` 仅将 `calendar_codes`（仍校验全部 frame 合法性）的 `date` 并入日历；`:305-306` 传入归一化后 `weight > 0.0` 的标的代码。模块/函数 docstring 同步说明（`:11-14`、`:243-250`）。
- 覆盖测试：`tests/test_portfolio.py:605` `test_non_weighted_code_dates_do_not_shift_rebalance`（`C` 为额外非权重标的且独占 `2024-02-01`：权重 `{A,B}` 与 `{A,B,C:0}` 两种情形下日历均只含 A/B 日期，`2024-02-05` 正常执行 `sell A / buy B`，无 C 成交；修复前日历含 2/1 会跳过 2 月调仓）。

## 文件与行号索引
| 文件 | 变更点 |
|---|---|
| `bubble/signal.py` | `required_lookback` :1264（`__all__` :97） |
| `bubble/pipeline.py` | 文档 :19/:24/:31-40；导入 :68/:76；定制口径常量 :109-119；`_normalize_code_for_board` :226；`_build_exit_rules_note` :231-242；initial-capital 校验 :269-272；required_warmup/ext_start :296-299；指数覆盖校验 :326-332；warmup_note :370-374；板块推断 :377；exit note 选择 :445 |
| `bubble/report.py` | 成交明细 `标的` 列 :179-205；其他档位动态文本 :233-237、:328 |
| `bubble/portfolio.py` | `_prepare_frames` 日历范围 :103-135；正权重代码 :305-306；docstring :11-14、:243-250 |
| `tests/test_pipeline.py` | 假指数夹具 :165-166；Final fix wave 追加 :579-773（`write_custom_spec` :582；新测试 10 个用例节点） |
| `tests/test_report.py` | :496、:524（新增 2 测试） |
| `tests/test_portfolio.py` | :605（新增 1 测试） |
| `tests/test_signal.py` | :1340（新增 1 测试） |

## 测试命令与输出
聚焦（4 个改动测试文件）：
```
TEMP/TMP/TMPDIR=<workspace>/.pytest_tmp_finalfix python -m pytest -q -W error tests/test_pipeline.py tests/test_report.py tests/test_portfolio.py tests/test_signal.py --basetemp=<workspace>/.pytest_tmp_finalfix/focus
```
```
........................................................................ [ 40%]
........................................................................ [ 80%]
...................................                                      [100%]
179 passed in 6.74s
```
Pipeline 逐项（含参数化）：
```
python -m pytest -v -W error tests/test_pipeline.py --basetemp=.../pl
```
```
collected 23 items
... 23 passed in 4.28s
```
（含 `test_pipeline_dotted_code_infers_board[sh.688981-科创板]` / `[sz.300750-创业板]`、`test_pipeline_warmup_note_uses_spec_required_lookback`、`test_pipeline_sufficient_warmup_with_deep_lookback`、`test_pipeline_short_index_data_raises_with_code_and_range`、`test_pipeline_rejects_invalid_initial_capital[0/-1/nan/inf]`、`test_pipeline_exit_rules_note_tailored_to_price_columns`。）

全量：
```
TEMP/TMP/TMPDIR=<workspace>/.pytest_tmp_finalfix python -m pytest -q -W error tests --basetemp=<workspace>/.pytest_tmp_finalfix/full
```
```
........................................................................ [ 12%]
........................................................................ [ 25%]
........................................................................ [ 38%]
........................................................................ [ 51%]
........................................................................ [ 64%]
........................................................................ [ 77%]
........................................................................ [ 90%]
...................................................                      [100%]
555 passed in 11.58s
```
555 = 基线 541 + 新增 14（pipeline 10、report 2、portfolio 1、signal 1）；`-W error` 无警告。临时目录 `.pytest_tmp_finalfix` 已删除。

## 自审（Self-review）
- 逐条覆盖 Important 1–3 与 Minor 4–8；默认报告逐字不变（sha256 `d475025d...2cc137`、60 行，已实测比对）；默认 pipeline 输出不变（`required=max(60,3)=60`、`ext_start` 120 天、exit 双列齐全时仍 `EXIT_RULES_NOTE` 原文、main 档其他位文本逐字一致）。
- `signal.required_lookback` 与 `evaluate_signals` 默认 warmup 使用同一 `_parse_expression(...).lookback` 口径，不重复实现推断逻辑；非法 spec 在取数前以同类 `ValueError` 暴露。
- 受保护模块零改动；既有测试函数与断言零改动（仅假指数夹具按请求区间生成，使新校验在既有端到端测试中成立）。
- 剩余 deferred minors 按指令未动（portfolio 微型成交负现金、权重/开盘价校验、死代码、engine open NaN 不一致、signal prev_close 内部处理、breadth 错误定位、北交所档位等）。

## 残留关注
- 指数覆盖校验现在要求指数数据覆盖 `ext_start`（预热）至 `end`；若真实数据源对较新指数缺少预热期历史，将显式报错而不是静默缺 `market_close` 预热行（符合 finding 要求，首次真实联网冒烟时需留意）。
- `exit_rules_note` 在两列都存在时保留「同日双触发止损优先」原文（与 engine 行为一致）；单列情形为定制文案，报告第 8 节标签仍沿用既有 `盘中止盈止损口径：` 前缀（既有 report 层文案，未改动）。
- `--limit-threshold` 整体覆盖时「其他档位（未生效）」仍仅按 `meta.board` 排除当前板块（与既有覆盖行口径一致，未扩大改动范围）。
