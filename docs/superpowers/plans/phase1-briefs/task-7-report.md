# Task 7 报告：短/中/长线归类与报告扩展

**Status:** DONE
**Commits:** none（非 git 仓库，未提交）

## 交付文件

| 文件 | 变更 |
|---|---|
| `bubble/classify.py` | 新建：`SHORT_MAX_DAYS=5`、`MID_MAX_DAYS=60`、`classify_stage`、`summarize_stage`（+ 内部 `_closed_holding_days`） |
| `bubble/report.py` | `ReportMeta` 末尾追加 9 个带默认值可选字段；`render_report` 仅在字段非默认时条件渲染（摘要 / 数据口径 / 新增第 8 节） |
| `tests/test_classify.py` | 新建：12 个测试（4 个边界参数化 + 常量/busday 口径 + 无交易/未平仓 + FIFO 中位数 + 部分 lot 消耗/剩余 + 按 code 分组 + 无 code 全局 FIFO） |
| `tests/test_report.py` | 文件末尾追加 3 个测试，未改动任何既有断言 |

未修改其他任何模块或测试；`export_backtest` 未改动；无新增依赖（仅用已有 `numpy` / `pandas` 与标准库）。

## 实现要点

- 持仓交易日数：`numpy.busday_count(buy_date.date(), sell_date.date())`（已验证 2024-01-01→01-08=5、01-09=6、03-25=60、03-26=61）。
- FIFO：按输入顺序处理；买入入队 `[date, shares_remaining]`；卖出依次消耗最早 lot，每消耗一个 lot（含部分消耗）记录一次持仓日数；卖出超过未平仓部分忽略；非 buy/sell 或 shares<=0 跳过。
- 分组：`any("code" in trade for trade in trades)` 为真则按 `code` 分组各自 FIFO（缺 code 的归入 `None` 组），否则全局 FIFO。
- 分类：`statistics.median`；`<=5` 短线、`<=60` 中线、`>60` 长线；无完整平仓 → `"无交易"`、`median_holding_days=None`、`closed_events=0`。
- `summarize_stage` 返回 `{"label", "median_holding_days", "closed_events", "thresholds": "短线≤5 / 中线≤60 / 长线>60"}`。
- 报告渲染字符串与 brief 逐字一致：
  - 摘要末尾追加 `- 策略名称：`、`- 策略归类：`、`- 归类依据：`（按此顺序）。
  - 数据口径末尾追加 `- 数据来源：`、`- 市场宽度表：`、`- 预热：`。
  - 末尾追加 `## 8. 策略规则与未评估项`（与第 7 节之间空行），含 `- 信号定义：`、`- 盘中止盈止损口径：`、`- 未评估规则（因缺数据本版不参与计算）：` + `  1. {rule}` 编号行；仅当 `signal_spec`/`exit_rules_note`/`unevaluated_rules` 任一非默认时出现。

## TDD 证据

### RED：先写测试，确认失败

命令：

```
python -m pytest -v -W error tests/test_classify.py tests/test_report.py --basetemp=".pytest_tmp_task7/pt"
```

输出（节选）：

```
collected 20 items / 1 error
ERROR collecting tests/test_classify.py
tests\test_classify.py:17: in <module>
    from bubble.classify import (
E   ModuleNotFoundError: No module named 'bubble.classify'
!!!!!!!!!!!!!!!!!!! Interrupted: collection failed !!!!!!!!!!!!!!!!!!!!
```

单独确认报告扩展测试 RED：

```
python -m pytest -v -W error tests/test_report.py --basetemp=".pytest_tmp_task7/pt" -k "optional_strategy or omits_optional or section8"
...
E       TypeError: ReportMeta.__init__() got an unexpected keyword argument 'unevaluated_rules'
FAILED tests/test_report.py::test_report_optional_strategy_fields_rendered
FAILED tests/test_report.py::test_report_section8_only_when_rule_fields_non_default
2 failed, 1 passed, 17 deselected
```

（`test_report_omits_optional_fields_by_default` 在旧代码下天然通过，实现后仍通过。）

### GREEN：实现后通过

```
python -m pytest -v -W error tests/test_classify.py tests/test_report.py --basetemp=".pytest_tmp_task7/pt"
...
32 passed in 2.92s
```

### 默认输出字节不变验证

实现前保存默认 `ReportMeta` 的 `render_report(_result(), _meta())`（sha256 `d475025d...2cc137`，60 行）；实现用同一代码路径重算并比对：

```
default identical: True d475025d9256576f2d69cc01e1e1bbba5dbf07dc7448fbafb230b9ff122cc137
```

### 全量测试（最终一次）

```
python -m pytest -q -W error tests --basetemp=".pytest_tmp_task7/pt_final"
528 passed in 10.86s
```

528 = 既有 513 + 新增 12（classify）+ 3（report）；基线 513 全部原样通过，无警告（`-W error`）。

## 环境说明

- 运行 pytest 时将 `TEMP`/`TMP`/`TMPDIR` 指向工作区内 `.pytest_tmp_task7`，并传 `--basetemp` 到工作区内；该临时目录为本次自建，测试后已清理。
- 测试输出中中文参数显示为 `\u77ed\u7ebf` 等仅为 pytest 控制台转义，不影响断言。

## 自审（Self-review）

- 逐条对照 brief 的接口、阈值、字段顺序、渲染字符串与测试用例，均一致。
- 实现中未改动既有 `ReportMeta` 字段语义、既有行文本与顺序；条件渲染块分别用 `*summary_extra` / `*provenance_extra` / `*rules_lines` 注入，默认时展开为空列表。
- 新增测试不依赖真实行情、无网络、无文件写入（除 pytest 自身 tmp）。
- `bubble/classify.py` 只做纯计算，不 import 其他 bubble 模块，无循环依赖。
- 已确认 `tests/test_report.py` 仅末尾追加，未改既有断言（原有 17 个报告测试全部通过）。

## 假设与关注点

1. 可选字符串字段以「真值非空」判定为「非默认」：传入 `""` 时不渲染该行（避免输出 `- 策略名称：` 空值行）。`unevaluated_rules` 以非空元组判定；传入非空 list 亦可正常工作（按 `enumerate` 编号）。
2. `summarize_stage` 额外提供常量 `THRESHOLDS_TEXT`（未列入 `__all__` 之外的公开约定，brief 要求的两个常量与两个函数均已导出）；`median_holding_days` 为 `float`（如 `7.0`）。
3. FIFO 按 trades 的输入顺序处理（不重新排序）；调用方（engine / portfolio）产出的 trades 本身按时间有序。
4. 若买入日晚于卖出日，`busday_count` 返回负值，本实现未做截断（按 brief 公式字面执行；正常回测不会出现）。
5. `unevaluated_rules` 的类型注解为 `tuple[str, ...]`，但渲染逻辑对任意可迭代序列都健壮；Task 8 传入 `tuple(spec.unevaluated_rules)` 一致。
6. 无阻塞项；下游 Task 8 所需的 `summarize_stage` 键名与 `ReportMeta` 字段名均已按 brief 对齐。
