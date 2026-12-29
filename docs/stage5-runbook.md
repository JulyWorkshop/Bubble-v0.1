# Bubble v0.1 运行手册（测试版 / 只做模拟盘）

## 1. 交付物

- 可传播文件夹：`dist/Bubble-v0.1/`
  - `Bubble.exe` — 双击运行；无需安装。
  - `_internal/` — 运行依赖（必须与 exe 一起保留）。
  - `使用说明.txt` — 用户说明（限制、功能、数据位置）。
- ZIP：`dist/Bubble-v0.1.zip`（整个文件夹可直接发）。
- 源码入口：`run_bubble_v01.py` / `python -m bubble.stage5`；
- 源码 + 数据开发运行：`data/v01/`（不属于交付包）。

## 2. 启动与首次运行

1. 解压到可写目录；双击 `Bubble.exe`。
2. Windows 使用系统 Microsoft Edge 打开一个无地址栏 app 窗口（不要求浏览器登录、不安装）。
3. 首次启动会在 exe 同目录建立 `BubbleData/`（数据、日志、示例 stage、模拟账户、Edge profile）。
4. 首次约 30–60 秒拉取全市场快照 + 近 70 日 K 线；自动模拟在 15:00 之后（且今日未运行）会跑一次。
   - 当前实测 2026-12-24：5363 条行情中 5078 条有效交易，所选主板有效池 3130 只；每次模拟拉约 260 日 K 线，约 30 秒；停牌/零成交/旧代码被排除。研究回测拉约 80 日 K 线。
5. 界面每 20 秒刷新一次 state；自动调度每 30 秒检查（需窗口保持打开）。

## 3. 数据/状态文件（BubbleData）

- `stage_registry.json`：全局侧车（状态/分类/优先级/场景列表/验证/人工特批/pool hash）。
- `stages/`：复制进来的 v2 stage 文件（全局共享）。
- `sim/main/account.json`：主模拟账户（多 stage 合并）。
- `sim/validation/<stage_id>/account.json`：每个 stage 独立验证小账本。
- `last_run.json`：最近一次运行的 Scenario/候选/数据覆盖。
- `logs/bubble.log`：运行日志。
- `settings.json`：初始资金、板块、自动运行时间。

## 4. 模拟规则（已实现）

- Scenario：阶段 2 旧 A/B/C/D；`bull=ABCD`；`oscillation=AB!C`；`bear=其余`；`insufficient` 不选 stage。
- Stage v2：`schema_version:2` + `scenarios`（bull/oscillation/bear，非空）；
  文件名 `<stage_id>.stage.json`；条件/价格表达式复用 Stage4 校验。
- 候选：同股合并；命中数=不同 stage 数；`W=1.0×命中数+0.3×I(任一K线形态)`（K线组合最高 +0.3）；owner=优先级最前。
- 分配：`W` 比例目标；从 k=N 向下找最大整手可行集合；同股只买一次；T+1；费用 `bubble.cost.DEFAULT_PARAMS`（3‰ 等）；余钱留存。
- 退出（模拟）：stop_loss 在收盘条件满足时按收盘价卖；take_profit/close_condition 固定价按盘中 high/low 触价成交（简化模拟；非实盘）。
- 验证：前向 60 交易日、≥5 笔平仓、总收益>0、年化>上证、MDD≤15%、Calmar≥1、无错误；显式晋级。
- 人工特批：记录原因/时间/hash/pool hash；v0.1 无实盘，不产生真钱操作；改 hash/改板块使验证/特批失效。
- 股票池：默认沪深主板；可加创业板/科创板；ST/*ST/退市整理、新股保留；非股票排除；北交所不自动纳入。
- 数据：腾讯快照（`qt.gtimg.cn`）+ 代理 K 线（`proxy.finance.qq.com/.../newfqkline/get`）；全市场约 30 秒；缺数据不跑、不造数。有效行情要求 volume>0 且 high/low>0；K 线必须覆盖运行日；15:00 前/未收盘快照不能运行当日模拟。

## 5. 当前测试构建未完成 / 诚实限制

- **风控**：候选 1/2 未过原门槛；候选 3“暴跌熔断 ≤−4.5% 防守 / 收复 MA40 恢复”在 510300 代理 2014–2025（含成本；148.18% vs 100.41%，MDD −41.36% vs −45.45%，29 笔/25,991）按事后修订 G4（30,000）过，但属**探索性/事后门槛，不称预注册通过；按原 G4 ≤10,000 不通过**；仅用于 v0.1 模拟（前一日信号防守时今日禁买+模拟清仓；恢复后才可买）。不是主动股票/真实资金验证；旧 overlay 未采用。详见 `stage5-risk-validation-plan.md` / `stage5-risk-validation-report.md`。
- **研究回测**：① **本地历史回测**（单 stage；本地 `stock data/` 2010–2025 + 上证 + 每日广度；stage.scenarios Scenario 日期过滤；所选板块股票池；Stage4 精确成交/成本/T+1；收益/年化/MDD/Calmar/胜率/年度；不改变验证）；**需要历史数据**，便携 exe 放在 exe 同目录或设 `BUBBLE_V01_HISTORY_ROOT`（ZIP 不含 5GB 历史数据）；② 在线基础版（单 stage、最近约 20 日、近似历史广度）。**未完成**：多 stage 权重合并历史回测、完整研究会话报告/图表。
- **行情图表**：行情页有最近 60 日上证收盘示意线 + 按需 EOD 日线图（上证/沪深300/510300/510880/511010/518880）；不是每天 16:00 定时刷新、不含主动股票/余额宝。
- **晋级按钮**：已加“提交晋级（N/60 天）”（未满 60 禁用；后端重新算门槛并对比上证）；当前都是 0/60，无法真实触发通过路径。
- **完整 PC 端同花顺式图表/拖拽等**：未实现；仅核心页面/表格/设置。
- 实盘全部未实现（设计 §18）：无券商/THS/真实资金/条件单/5% 真实子账本。

## 6. 从源码跑

```powershell
$py='C:\Users\July Workshop\.workbuddy\binaries\python\versions\3.13.12\python.exe'
$env:BUBBLE_V01_ROOT='C:\Users\July Workshop\Desktop\Target\Bubble V0.1\data\v01'
$env:BUBBLE_V01_GUI='edge'   # 可省略：源码默认用 pywebview；设置 edge 使用 Edge app 窗口
& $py -m bubble.stage5
```

测试：

```powershell
& $py -m pytest -q tests\test_stage5_*.py
& $py -m pytest -q -W error tests
```

重建 exe（PyInstaller，排除 pywebview/pythonnet；用 Edge app 模式）：

```powershell
& $py -m PyInstaller --noconfirm --clean --name Bubble --windowed --onedir `
  --contents-directory _internal --distpath dist\v01 --workpath build\stage5 --specpath build\stage5 `
  --paths . --exclude-module webview --exclude-module clr --exclude-module pythonnet --exclude-module clr_loader `
  --add-data "bubble\stage5\ui;bubble\stage5\ui" `
  --add-data "bubble\stage5\examples;bubble\stage5\examples" `
  --add-data "bubble\stage5\universe_codes.json;bubble\stage5" run_bubble_v01.py
```

然后复制 `dist\v01\Bubble\Bubble.exe` + `_internal` 到 `dist\Bubble-v0.1\`，并压 ZIP（不要带 `BubbleData` 测试数据）。

## 7. 数据源注意

- 2026-12-24 实测：腾讯快照 5368 代码中 5363 有行情（5 个旧代码缺），5078 条有效交易（排除零成交/停牌/退市）；K 线 3130 只主板有效池全部覆盖；Scenario=bear（A=false,B=true,C=false,D=true）。
- `web.ifzq.gtimg.cn` / `ifzq.gtimg.cn` 在大量并发后可能返回 WAF 501；`proxy.finance.qq.com` 的 `newfqkline/get` 可用，已作为 K 线源。
- 广度当前日：用快照按旧口径（up_count 含 ST/剔除停牌；limit_down 排除 ST，使用行情自带跌停价）；历史日期用当前广度填充（只影响历史 B/C，不影响当日 A/B/C/D 的当前行；D 只看指数）。
- 交易日/停牌/旧代码：缺行情代码不进池；若指数数据未覆盖当日，则报错不运行。
