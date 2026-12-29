# Bubble v0.1（模拟盘测试版）

Bubble 是一个面向 A 股的**本地、可审计的量化研究与模拟交易工具**。当前仓库是 **v0.1 测试版**：只做模拟盘与策略回测，**不接实盘、不产生真实订单**。

> 名称“Bubble”提醒使用者警惕股市泡沫、尊重市场、理性参与；历史回测不构成收益承诺或投资建议。

---

## 这是什么

- 把交易想法写成受约束的 **stage v2 JSON**（开仓前提、买入、止损、平仓、止盈，以及适用场景 `scenarios`）；
- 用历史数据**回测**这些 stage（资金曲线、回撤、胜率等）；
- 在**模拟账户**里按双层状态机运行（Scenario 顶层 + Stage 底层）；
- 提供**邢不行尾盘战法**两阶段研究页（实时看回测程序在跑什么、策略曲线、真实信号数据）；
- 用**高级设置**人工录入暂时无法自动读取的实盘账户/持仓/95-5 资金现状。

## 明确不包含（本版本）

- 不登录券商/同花顺、不读取真实资金、不自动下单、不条件单；
- 不做分钟 K / tick / Level-2、资讯、宏观数据；
- 不做每日复盘、个人财报、指南针打通、Linux 端、插件化。

完整范围与未完成项见 [`docs/stage5-acceptance.md`](docs/stage5-acceptance.md) 与 [`docs/下一版本升级备忘录.md`](docs/下一版本升级备忘录.md)。

---

## 运行

### 方式 A：源码运行（开发）

要求：Python 3.11+，Windows 10/11。

```powershell
pip install -r requirements.txt

# 用 Edge 浏览器窗口显示（推荐，无需 pywebview）
$env:BUBBLE_V01_GUI='edge'
$env:BUBBLE_V01_ROOT='C:\path\to\your\BubbleData'
python -m bubble.stage5
```

不设 `BUBBLE_V01_GUI=edge` 时会尝试用 `pywebview` 开原生窗口（需额外装依赖）。

### 方式 B：打包便携 exe

```powershell
python -m PyInstaller --noconfirm --clean --name Bubble --windowed --onedir `
  --contents-directory _internal --distpath dist/v01 `
  --workpath build/stage5 --specpath build/stage5 --paths . `
  --exclude-module webview --exclude-module clr --exclude-module pythonnet --exclude-module clr_loader `
  --add-data "bubble/stage5/ui;bubble/stage5/ui" `
  --add-data "bubble/stage5/examples;bubble/stage5/examples" `
  --add-data "bubble/stage5/universe_codes.json;bubble/stage5" `
  --add-data "config/v01_risk_rules.json;config" `
  run_bubble_v01.py
```

产物在 `dist/v01/Bubble/`；双击 `Bubble.exe`，首次会创建一个 `BubbleData` 目录（账本、stage、日志、缓存）。

---

## 数据来源

- **全市场广度（上涨/跌停家数）**：同花顺官方 API（含北交所、含 ST），Key 从环境变量 `HITHINK_FINANCE_API_KEY` 或当前用户注册表读取；缺 Key/限流时回退腾讯快照。
- **行情/K 线**：腾讯免费接口；历史回测用本地 `stock data/`（2010–2025，未随仓库分发）。
- 同花顺官方 API 文档：<https://fuyao.aicubes.cn/docs/>；仓库：<https://github.com/Hithink-Tech-Org/Financial-API>。

> 数据文件（`stock data/`、`data/`、`BubbleData/`）**不随仓库分发**，也不会提交到 GitHub。

---

## 主要界面

- 首页总览 / 整体资金情况 / 模拟账户 / 实盘账户
- Stage 仓库（导入、验证状态、人工特批、优先级/分类、删除）
- 策略研究（本地历史回测、多 stage 并行回测、在线基础回测）
- 邢不行尾盘战法（两阶段：设置 → 运行 → 代码运行情况 / 策略曲线 / 真实数据）
- 行情与图表 / 风控与设置 / 高级设置（左上角齿轮：人工实盘 + 95-5）
- 帮助 / 关于

---

## 目录结构

```
bubble/            # 代码：stage4（历史研究引擎）、stage5（v0.1 模拟盘/回测/UI 桥）
config/            # 风控/Scenario/晋级规则 JSON
docs/              # 设计、计划、验收、运行手册、风控报告
scripts/           # 风控验证、UI smoke 脚本
skills/            # bubble-stage-author Skill（自然语言 → stage v2）
stages/            # 示例 stage（v1 与 v2）
tests/             # 测试
run_bubble_v01.py  # exe 入口
```

---

## 免责声明

仅供研究、学习与软件测试，不构成投资建议或收益承诺；示例 stage 非推荐；3 个月验证/淘汰门槛不等于未来盈利。v0.1 只模拟，不产生任何真实委托。
