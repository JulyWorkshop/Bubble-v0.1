# AGENTS.md — Bubble v0.1 开发说明（给 AI / 后续维护者）

本文档说明仓库结构、运行/测试/打包方式、关键不变量与已知缺口，便于后续继续开发。

---

## 1. 项目定位

Bubble 是一个面向 A 股的本地量化研究与**模拟交易**工具。当前版本 **v0.1 只做模拟盘 + 回测**：

- 不接券商、不读取真实资金、不自动下单、不条件单；
- 实盘账户/整体资金等“必须接实盘才有”的数据，通过**人工录入**临时代替（见 `bubble/stage5/live_manual.py`）。

不要在本仓库中实现真实交易接入或宣称风控/策略“已验证”。

---

## 2. 顶层结构

```
bubble/
  stage4/            # 阶段 4：本地历史数据、表达式引擎、全市场/ETF 回测引擎（v0.1 历史回测复用它）
  stage5/            # 阶段 5 / v0.1 产品代码
    schema.py        # Stage v2：schema_version=2 + 必填 scenarios（bull/oscillation/bear）
    universe.py      # 板块分类、股票池
    registry.py      # 全局侧车：未验证/已验证/人工特批、优先级、分类
    data.py          # 腾讯快照/K线、Quote、Breadth
    hithink.py       # 同花顺官方全A广度（snapshot + limit-down pool）
    scenario.py      # 旧 A/B/C/D → 牛/震/熊/数据不足
    candidates.py    # 多 stage 合并去重、W 权重、owner
    allocation.py    # 目标金额、k 递减、整手、费用
    simulation.py    # SimAccount、日循环、T+1、费用、退出语义、形态加分
    validation.py    # 60 交易日/≥5 平仓/收益/跑赢上证/MDD/Calmar
    risk.py          # CrashGuardConfig（候选 3，探索性/事后门槛）
    research.py      # 在线近 20 日近似研究回测
    service.py       # Stage5Service：所有 UI/API 的业务入口
    webapp.py        # 本地 HTTP 桥（127.0.0.1 随机端口，Host/Origin 校验，ALLOWED 白名单）
    app.py           # 桌面入口：Edge 新窗口 / 默认浏览器 / 回退弹窗；单实例；退出
    live_manual.py   # 人工实盘账本（账户概况/持仓/95-5）纯函数
    xingbuxing.py    # 邢不行项目定位、信号 CSV 读取、卖出规则曲线（顺序复利简化）
    ui/index.html    # 全部前端（单文件，深色界面 + 部分浅色页面）
  *.py               # 阶段 1–3 旧模块（signal/engine/paper/permanent/household/risk_study 等）
config/              # v01_risk_rules.json 等运行配置
docs/                # 设计/计划/验收/运行手册/风控报告（不含大体积 validation-artifacts）
scripts/             # stage5_risk_validation.py、UI smoke 脚本
skills/bubble-stage-author/   # 自然语言 → stage v2 的 Skill
stages/              # 示例 stage（v1 与 v2）
tests/               # pytest（test_stage5_* 为主）
run_bubble_v01.py    # PyInstaller 入口
```

---

## 3. 运行与测试

```powershell
# 依赖
pip install -r requirements.txt

# 全量测试（-W error 把警告当错误）
python -m pytest -q -W error tests

# 只跑 stage5 相关
python -m pytest -q tests -k stage5

# 源码运行（Edge 窗口）
$env:BUBBLE_V01_GUI='edge'
$env:BUBBLE_V01_ROOT='D:\bubble-data'
python -m bubble.stage5
```

### 打包

见 `README.md` 的 PyInstaller 命令；必须带上 `bubble/stage5/ui`、`bubble/stage5/examples`、`bubble/stage5/universe_codes.json`、`config/v01_risk_rules.json`。

---

## 4. 关键数据流

### 4.1 每日模拟 `Stage5Service.run_simulation`

1. 拉腾讯全市场快照（`universe_codes.json` 里的代码）；
2. 拉上证指数 + 池内股票 260 日 K 线（`data.fetch_tencent_klines`）；
3. **广度优先走同花顺官方全A**（`hithink.fetch_breadth()`，含北交所/ST），失败回退 `data.compute_breadth`（腾讯，含 ST 不含北交所）；写 `last_run.data.breadth.source`；
4. 算 Scenario → 选 eligible stages → `screen_stage_hits` → `merge_candidates` → `allocation` → `run_day`；
5. 写 `last_run.json` 与各账本。

### 4.2 账本

- 主模拟账户：`<root>/sim/main/account.json`
- 每 stage 验证子账本：`<root>/sim/validation/<stage_id>/account.json`
- 人工实盘：`<root>/manual_real.json`（**独立于模拟账本**）

### 4.3 人工实盘（`live_manual.py`）

- `manual_real_default/validate/summarize/with_timestamp` 是纯函数；
- service 提供 `manual_real_get/save/clear`；
- 95/5 目标口径：永久 95%（内部 股票20/债券25/黄金25/现金25）+ 主动 5%。

### 4.4 邢不行运行器（`xingbuxing.py` + service）

- `find_xingbuxing_project` 定位项目；`xingbuxing_start` 用 Anaconda Python 跑 `main.py`，线程逐行写缓冲；前端 1s 轮询 `xingbuxing_status`；
- 完成后 `xingbuxing_curve` 按卖出规则从 `尾盘数据分析.csv` 算曲线（**顺序复利简化，非真实组合**）；
- `read_signal_csv` 映射中文列（次日930/940/950/1000、1/3/5/10日后涨跌幅）。

---

## 5. 不变量（改动必须遵守）

1. **绝不接入真实交易**：只模拟；任何“下单/资金/持仓”都不得变成真实调用。
2. **风控不称已验证**：`risk.py` 候选 3 是 510300 代理 + 事后成本门槛的**探索性**结果；文档/UI 必须标注 exploratory/post-hoc。
3. **Stage v2**：v0.1 只接受 `schema_version: 2` 且带非空 `scenarios`；v1 文件不能被 `bubble/stage5/schema.py` 直接接受。
4. **无未来函数（lookahead）**：历史研究/回测必须用 `as_of` 截断后再判断，`screen_stage_hits`/`pattern_flags`/`build_frame` 均按此约定。
5. **密钥不入库/不入日志**：`HITHINK_FINANCE_API_KEY` 只从环境变量或用户注册表读取，不打印、不写入文件/日志。
6. **数据文件不入库**：`stock data/`、`data/`、`BubbleData/`、`build/`、`dist/v01` 不提交（`.gitignore` 已排除）。
7. **广度口径**：官方全A含北交所/ST；腾讯回退含 ST、不含北交所；不要混用或悄悄改回旧口径。

---

## 6. 已知缺口（后续开发建议按此顺序）

- 策略曲线为“顺序复利”简化口径，未做真实多持仓组合回测；
- 邢不行 full 5368 只 `main.py` 尚未在打包 exe 里端到端点一次；
- 历史广度（真实历史涨跌停/ST/停牌）尚未切到官方数据，仍用本地近似/腾讯；
- 实盘/真实资金、5% 主动子账本、永久 95% 真实执行、每日复盘、个人财报、指南针、Linux、插件化均为后续版本；
- Stage4 精确成交语义与 v0.1 模拟退出语义仍有细微差异；
- `auto_run_if_due` 当天只尝试一次（数据 15:00 未齐不重试）。
