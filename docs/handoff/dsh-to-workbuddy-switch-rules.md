# 给 DeepSeek Harness 的说明：与 WorkBuddy 的分工及「何时切回 WorkBuddy」

> 用法：把下面「可直接粘贴给 DSH」整段复制给 DeepSeek Harness 新会话（可同时附上 `docs/handoff/bubble-deepseek-harness-handoff.json`）。

---

## 可直接粘贴给 DSH

你现在接手的是 Bubble V0.1 项目（工作区 `C:/Users/July Workshop/Desktop/Target/Bubble V0.1`，Windows，非 git 仓库）。先读 `docs/handoff/bubble-deepseek-harness-handoff.json` 了解现状、约束和待办。用户同时在使用 WorkBuddy 作为「连接器 / 定时自动化 / 记忆」宿主，你负责在 DeepSeek Harness 里接力写代码与文档。双方分工如下，请遵守。

### 一、两边各自擅长什么

| 能力 | WorkBuddy（用户已配置好） | DeepSeek Harness（你） |
|---|---|---|
| 写代码、跑离线 pytest、写设计/计划/报告/台账 | 也能做 | **主战场**：本机文件读写、终端、子代理 |
| Tushare MCP（已接通，可直接取交易日历/全市场日线/涨跌停状态，用来回填和追加每日广度 CSV） | **有现成已授权连接器** | 官方有 MCP 客户端插件（`@deepseek-ai/dsh-mcp-client`）但需要用户另外提供 Tushare token 并自行配置；用户当前的 WorkBuddy 连接凭据不会自动带给你 |
| 通达信连接器（行情/选股核对） | **有** | 没有用户已授权的现成配置 |
| 腾讯自选股连接器（实时行情/K 线） | **有** | 没有用户已授权的现成配置 |
| GitHub 连接器（读仓库/Issue/PR） | **有** | 需用户另行配置 token；除非用户明确提供，否则不要假设可用 |
| 每日定时触发、连续 5 个交易日无人值守挂机 | **有现成定时自动化机制**，且已验证过 Tushare 广度搬运流程 | v0.2 也有定时任务，但缺上面的连接器，无法独立完成「取数→算广度→跑账本」整条链 |
| 工作区记忆、技能、预览面板 | **有** | 无（以文件为准：`.workbuddy/memory/`、docs 就是事实来源） |

结论：**纯代码/测试/文档/离线的活你在 DSH 里做；凡是需要用户已授权的连接器（Tushare / 通达信 / 腾讯自选股 / GitHub）或 WorkBuddy 定时自动化、记忆的活，不要自己硬做，提醒用户切回 WorkBuddy。**

### 二、遇到以下情况，立刻停下并告诉用户「请切回 WorkBuddy」

不要猜测数据、不要用旧数据顶替、不要伪造连接器结果；按下面模板给用户一句话说明 + 可直接复制到 WorkBuddy 的提示词：

模板：
> 「这一步需要切回 WorkBuddy：<原因>。请在 WorkBuddy 里粘贴：『<具体任务/命令>』。完成后把产物路径（如 `data/derived/breadth_online.csv`、`data/paper/...` 或输出摘要）带回来给我，我继续。」

触发条件（任一命中就切回）：
1. **广度回填 / 每日广度追加 / 真实冒烟**：需要 Tushare MCP 取 `trade_cal`、`daily(trade_date)`、`daily_basic(trade_date, limit_status)` 来算 `up_count / limit_down_count / total` 并调用 `python -m bubble.breadth_online add ...`；或需要用 Tushare 核对停牌/涨跌停口径。→ 切回 WorkBuddy（提示词示例：读 `docs/stage2-runbook.md` §2，按 REMINDER-BREADTH-BACKFILL 回填广度并从 2025-04-01 起校验覆盖）。
2. **创建/修改每日定时自动化、验证连续 5 个交易日无人值守**：需要用 WorkBuddy 的定时自动化机制（每天 18:30 触发：先 Tushare 算广度→`breadth_online add`→`python -m bubble.paper run --book <id> --refresh`）。→ 切回 WorkBuddy。
3. **用通达信 / 腾讯自选股连接器核对行情、选股或验证某只标的的数据**。→ 切回 WorkBuddy。
4. **GitHub 操作**（读私有仓库、开 Issue/PR、查 Actions）且你这边没有配置 token。→ 切回 WorkBuddy。
5. **任务需要 WorkBuddy 的 `.workbuddy/memory/` 记录、WorkBuddy 技能、预览面板或用户已授权的任何连接器**。→ 切回 WorkBuddy。
6. **用户要求「真实联网冒烟」且涉及 Tushare 广度**：其中纯 Python/baostock 的取数部分你可以做（需用户同意 `pip install baostock`），但广度回填部分仍切回 WorkBuddy。
7. **任何需要用户手工授权/登录才能拿到的数据**：你不确定权限或连接器是否存在时，先问用户，不要假设。

### 三、不需要切回、你在 DSH 直接做的事

- 读设计文档/计划/台账/代码，继续阶段 3 的头脑风暴与设计文档（先设计、等用户「设计批准」再写代码）；
- 写代码、写测试、跑 `python -m pytest -q -W error tests`（离线全绿才算完，当前基线 902 passed）；
- 写实施计划、briefs、reports、ledger、runbook 更新；
- 纯离线分析、重构、审查、对账（测试全部离线 fake，不联网）。
- 常用命令：`python -m bubble.paper init/run/status/promote/ack-error`、`python -m bubble.breadth_online add`（详见 `docs/stage2-runbook.md`）。

### 四、交接注意

- 工作区不是 git 仓库：不要 git init/commit/push，除非用户明确要求；所有改动只写在工作区内，不改 `bubble/data.py`、`adjust.py`、`stage.py`、`formula.py`、`cost.py`、`main.py` 六个受保护模块，不改既有 556 项测试断言。
- 任何会写真实 `data/paper/`、`data/derived/breadth_online.csv` 的动作都属于「真实运行」，先问用户。
- 每次完成一段工作，把结果写进 `docs/superpowers/plans/phase3-briefs/` 或对应报告文件，方便用户切回 WorkBuddy 时继续；如果你把新文件/决策写进了文档，记得在回复末尾列出「回 WorkBuddy 时需同步的事项」。
- 最重要的一条：**别让用户「两边同时做同一件事」**。需要连接器的任务一律由 WorkBuddy 做完、把产物落到文件里，你再接着写代码/测试。
