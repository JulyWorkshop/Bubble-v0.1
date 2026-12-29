"""纸面账本完整模块：纯函数内核（阶段 2 Task 4）+ 账本 IO 与 CLI（Task 6）。

阶段 4（2026-12-21）起旧 Stage 2 迁移为**同日收盘成交**（设计 §12.3.2）：
不再有次日开盘委托，也不再生成下一日 pending。``state.pending_order`` 保留
9 键兼容结构但新运行恒为 ``None``；非空 pending 的输入状态会被明确拒绝
（V0.1 未创建真实旧账本；请按新规则新建账本）。

本文件分三层：

1. **纯函数内核**（前半部）：数据类 ``BookConfig`` / ``PaperState`` / ``DayData`` /
   ``StepOutput`` 与 ``step_paper_day``。消费一份 ``BookConfig``、前一日
   ``PaperState``、当日 ``DayData``（含扩展历史到 ``trade_date`` 的个股 / 指数 /
   广度帧）与 ``specs`` 信号定义表，按固定次序完成"场景判定 → 当日条件求值 →
   盘中止盈 → 风控评估 → 当日收盘成交全部买卖 → 收盘盯市 → 记账/事件"，
   返回新的 ``PaperState`` 与当日流水；不读本地文件、不联网、不写盘。
2. **账本 IO 与生命周期**（后半部）：``init_book`` / ``find_book`` / ``load_book`` /
   ``load_state`` / ``run_book`` / ``status_book`` / ``promote_book`` /
   ``ack_error``，负责 ``<paper_root>/<status>/<book_id>/`` 下六个文件
   （``book.json`` / ``state.json`` / ``equity.csv`` / ``trades.csv`` /
   ``orders.csv`` / ``events.jsonl``）的读写、账本排他锁 ``.lock``、启动一致性
   自检、前复权基准漂移守卫、硬失败 ``error`` 事件与 ``error_ack`` 确认、晋级
   快照复制与冻结。
3. **命令行**（文件末尾）：``python -m bubble.paper`` 的
   ``init / run / status / promote / ack-error`` 子命令。

每日次序（设计 §12.3.2；成交价一律为 T 日收盘价，盘中止盈除外）
---------------------------------------------------------------
① **场景判定** ``evaluate_scenario_frame(index<=today, breadth<=today, config)``
    取 ``trade_date`` 行；``state == "insufficient"`` → ``stage=None``，否则
    ``stage = book.stage_map.get(state)``。
② **条件求值**（``_eval_today``）：对 stage spec（stage 非 None 时）与持仓
    的 ``owner_spec``（``shares > 0`` 时，若与 stage 同路径则复用）逐条调用
    ``signal.evaluate_expression``；**求值前**先按表达式 AST 推断的
    ``lookback`` 校验被引用列在"今日 + lookback 行"尾部窗口内均非缺失、且工作
    帧行数 >= ``lookback + 1``，否则 ``ValueError`` 点名表达式/列/日期（不依赖
    ``evaluate_expression`` 把 NaN 比较强制为 False 的结果；今日行结果仍为
    NaN/NA/None 时同样 ``ValueError``）；``take_profit_price`` /
    ``stop_loss_price``（非 None 时）按数值表达式求今日值，NaN 或非正 →
    ``ValueError``。**``stop_loss_price`` 已弃用**：仍求值/校验以保持旧 spec
    兼容，但不再参与任何成交。
③ **盘中止盈**：仅对 ``shares > 0`` 且 ``buy_date < today``（T+1 可卖）的持仓，
    用 ``owner_spec`` 今日 ``take_profit_price``：``high >= tp`` → 成交价
    ``max(open, tp)``；经 ``_can_trade``（跌停/停牌不卖）通过后全部卖出、扣成本、
    置 ``latch=True``，成交原因 ``take_profit_price``；被拦截则当日作废、不置
    latch、不顺延。**不设盘中止损价**；``stop_loss`` / ``exit`` 条件为真时在
    当日收盘价卖出。
④ **风控评估**（可选；``book.risk is None`` 时不生效）：在盘中止盈之后、成交
    决策之前，用已截断到 ``<= today`` 的 ``index_f`` / ``breadth_f``（含 ``total``）
    调用 ``compute_risk_frame`` + ``advance_risk_state``，按原阶段 3 逻辑计算
    ``risk_level`` / 目标股数 / latch / 风险事件。风控卖单在 **T 日收盘**执行。
⑤ **当日委托决策**（至多一笔）：
    - 决策时 ``shares > 0``：owner 离场条件按 ``exit`` > ``stop_loss`` >
      ``take_profit`` 取原因全卖；若启用了风控，``clear`` 记 ``risk_clear``
      （附 ``also_owner_exit``），``reduce`` 且 owner 全退取 owner 原因并附
      ``risk_reduce=True``，否则 ``reduce`` 且 ``shares > 目标`` 生成
      ``risk_reduce`` 差额部分卖；``shares > 目标`` 时置 ``latch=True``；
    - 决策时 ``shares == 0``：仅当 stage 非 None、当日 ``entry`` 全真且未
      ``latch`` 时考虑买入；风险态（``insufficient`` / ``reduce`` / ``clear``）
      压制买入并写 ``risk_block_buy``（每日至多一次），否则生成 ``entry`` 买单。
    - ``latch`` 解除：``latch`` 且（stage 为 None 或 stage 的 ``entry`` 不全真）
      → ``False``（原规则保留）。
⑥ **T 日收盘成交**（全部委托与盘中止盈成交价均为 T 日收盘价，盘中止盈除外）：
    - 生成 ``order_generated`` 事件后**当日**撮合，追加 ``orders`` 行
      （``order_date=exec_date=today``，``filled`` / ``expired``）；
    - 买入：先判停牌/涨停（``_can_trade(close, is_buy=True, ...)``），再按
      "含买入成本后现金不为负的最大整手（>=100 股）"下单；涨停/停牌/现金不足
      1 手 → 当日 ``expired``（``limit_up_or_suspended`` / ``cash_insufficient``）；
    - 卖出：先判 T+1（``buy_date < today``，否则 ``expired`` / ``t_plus_one``），
      再判停牌/跌停（``_can_trade(close, is_buy=False, ...)``，否则
      ``expired`` / ``limit_up_or_suspended``）；全部卖出或按风控 reduce 差额
      部分卖；部分卖保留 ``buy_date`` / ``owner_spec``；
    - 被拦截的委托当日作废、**不顺延**；次日按新信号重新求值。首日即可收盘
      成交，不再"首日只生成委托"。
⑦ **收盘盯市**：``market_value = shares * close``，``equity = cash + 市值``。
⑧ **场景记账**：``previous_scenario`` = 旧 ``scenario``；``streak`` 同态 +1、
    切换归 1；旧状态为 None 或发生变化时发 ``scenario`` 事件。
⑨ **事件**（按处理次序）：``scenario`` → 盘中（``intrabar_exit`` / ``trade``）
   → 风控（``risk_trigger`` / ``risk_recover``）→ 当日委托（``order_generated``
   → ``order_filled`` / ``order_expired`` → ``trade``）→ ``risk_block_buy`` →
   ``run``（含 ``scenario / stage / A / B / C / D / entry_all /
   unevaluated_rules``）→ ``bonus``（``detect_patterns`` 今日行）。所有输出
   dict 均为原生 Python 类型，可 JSON 序列化。

可选风控层（阶段 3 Task 6，成交时点按阶段 4 迁移为 T 日收盘；``book.risk is None``
时以下全部不生效，事件字段/状态键集/CSV 表头保持不变）
--------------------------------------------------------------------
``BookConfig.risk`` 是 ``RiskConfig`` 快照（``init_book(..., risk_config=...)``
或 CLI ``init --risk-config PATH`` 显式启用；``run`` 只用 ``book.risk`` 快照）。
启用后，在**盘中止盈之后、当日委托决策之前**（即收盘、场景判定之后）用
已截断到 ``<= today`` 的 ``index_f`` / ``breadth_f``（必须含 ``total``）调用
``bubble.risk.compute_risk_frame`` + ``advance_risk_state``：

- ``insufficient``（预热不足）：不强制卖、不生成风控卖单；既有 ``owner_spec``
  退出/盘中止盈照旧；只禁止新开仓。
- ``reduce``：进入时（含首个可评级日直接 reduce）把目标固定为
  ``risk_reduce_target(shares, reduce_fraction)``，状态持续期间不按剩余股数
  重算；``shares > target`` 时生成 ``reason="risk_reduce"``、带 ``shares``
  差额的部分卖单，并在 T 日收盘执行；``clear`` 目标为 0、生成
  ``reason="risk_clear"`` 全卖，并在 T 日收盘执行。
- 优先级：``owner_spec`` 的 exit/stop_loss/take_profit 条件触发时全卖，原因取
  原 owner 原因（更严格）；``clear`` 同日 owner 全退仍记 ``risk_clear`` 并附
  ``also_owner_exit``；``reduce`` 且 owner 全退仍取 owner 原因并附
  ``risk_reduce=True``。
- 置位：只有风险态下确实生成卖单且 ``shares > target`` 才置 ``latch=True``；
  空仓触发/风险态无需卖不置位。``latch`` 仍按阶段 2 原规则每日处理（``stage``
  为空或 ``entry`` 不全真即清除）——若在风险期间被清除，恢复 normal 后只要
  entry 全真即可买入；若仍为 True，则继续压住买入。
- 买入压制：风险态（含 insufficient）下若有本会生成的买入（空仓、stage 非空、
  entry 全真、未 latch）→ 不生成买单，写一条 ``risk_block_buy``（每日至多一次）。
- 事件（仅启用风控时）：``risk_trigger``（date/from/level/raw_level/reasons/
  target/metrics）、``risk_recover``（date/from/to）、``risk_block_buy``（date/
  risk_level/stage/reason）、``run`` 追加 ``risk_level / risk_raw_level /
  risk_reasons / risk_metrics / risk_target_shares / risk_calm_days``；
  ``order_generated`` 追加 ``risk_level``（及风险卖单的 ``risk_reduce`` /
  ``also_owner_exit`` / ``owner_exit_reason`` / 差额 ``shares``）。
- 状态：``PaperState.risk_level / risk_target_shares / risk_calm_days`` 仅在启用
  时写入 ``state.json``；``equity.csv`` 表头不变，``book.json`` 仅在启用时写
  ``"risk"`` 阈值快照（旧 book.json 无该键 → 未启用）。

输入校验（一律 ``ValueError`` 显式点名，不静默吞掉）
--------------------------------------------------
- ``book`` 须为 ``BookConfig``，``state`` 须为 ``PaperState``，``day`` 须为
  ``DayData``，``specs`` 须为 ``Mapping``；``state`` 字段非法（现金为负/非
  有限、持股非整数、持仓却无 ``buy_date``/``owner_spec``、``latch`` 非 bool、
  ``scenario`` 非法等）一律 ``ValueError``。
- ``day.stock`` 需 ``date, open, high, low, close, volume, prev_close``（可选
  ``board``，缺省按主板）；``day.index`` 需 ``date, market_close``；
  ``day.breadth`` 需 ``date, up_count, limit_down_count``（``total`` 等额外列
  忽略）。三帧都必须能解析出唯一一行等于 ``trade_date``（缺失或重复 →
  ``ValueError`` 点名帧与日期）。帧中晚于 ``trade_date`` 的行一律忽略、不参与
  计算；早于等于 ``trade_date`` 的行按日期升序在副本上处理，绝不修改输入帧。
- 今日个股 ``close`` 必须为有限正数（用于盯市）；今日开盘价 / 前收价在真正
  需要判定涨跌停时（``_can_trade``）才校验，停牌（``volume`` NaN/<=0）先于
  价格校验返回不可交易（镜像 ``engine._can_trade``）。
- ``specs`` 的键为精确字符串：``book.stage_map`` 的值、``state.owner_spec``、
  ``book.stage_map`` 对应 signal 的 ``formula`` 等；需要的键缺失或值不是
  ``SignalSpec`` → ``ValueError`` 点名路径。旧 ``pending_order["spec_path"]``
  不再加载；任何非空 ``pending_order`` 直接 ``ValueError``（提示按新规则新建
  账本）。
- 买入委托成交时若持仓已非空（``shares > 0``）→ ``ValueError``（单一持仓账本
  不存在加仓语义，显式拒绝脏状态；正常决策只在空仓时生成买单）。

版本记录
--------
- Task 4（2026-12-21）：初版——``BookConfig`` / ``PaperState`` / ``DayData`` /
  ``StepOutput`` 与纯函数 ``step_paper_day``（历史实现：开盘撮合、次日委托；
  阶段 4 已迁移为同日收盘成交，见文末阶段 4 记录）。
- Task 6（2026-12-21，阶段 3）：可选风控层接入（``BookConfig.risk`` /
  ``PaperState.risk_*``、``risk_trigger`` / ``risk_recover`` /
  ``risk_block_buy`` 事件、``run`` 事件风控摘要）+ 历史 ``pending_order.shares``
  部分卖出；未启用风控时行为、键集、表头、CLI 子命令完全不变。
- 阶段 4（2026-12-21）：旧 Stage 2 同日收盘成交迁移——删除次日开盘 pending
  撮合与生成；盘中仅保留 ``take_profit_price`` 止盈（``max(open, tp)``），
  ``stop_loss_price`` 不再成交；owner exit/stop/take_profit_condition、风控
  clear/reduce 与 entry 全部在 T 日收盘价执行；``orders.csv`` 的
  ``order_date=exec_date=T``，``order_generated`` 与 ``order_filled`` /
  ``order_expired`` 同日；``state.pending_order`` 保留 9 键兼容但恒为 null，
  非空旧状态显式拒绝。``book.json`` / state 9 键 / CSV 表头 / CLI 子命令不变。
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import os
import re
import shutil
import sys
import tempfile
import warnings
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from . import signal
from .adjust import build_qfq_prices
from .breadth import BREADTH_COLUMNS
from .breadth_online import load_combined_breadth
from .cost import DEFAULT_PARAMS, trade_cost
from .data import validate_coverage
from .engine import LIMIT_THRESHOLDS
from .formula import load_formula, validate_calibration
from .patterns import detect_patterns
from .promotion import (
    PromotionConfig,
    evaluate_promotion,
    load_promotion_config,
)
from .risk import (
    RISK_LEVELS,
    RiskConfig,
    advance_risk_state,
    compute_risk_frame,
    load_risk_config,
    risk_config_from_dict,
    risk_config_to_dict,
    risk_reduce_target,
)
from .scenario import (
    SCENARIOS,
    ScenarioConfig,
    evaluate_scenario_frame,
    load_scenario_config,
)
from .signal import SignalSpec, load_signal_spec, required_lookback
from .sources import SOURCE_CHOICES, fetch_daily

__all__ = [
    "PAPER_ROOT",
    "PROJECT_ROOT",
    "STATUSES",
    "BookConfig",
    "DayData",
    "PaperState",
    "StepOutput",
    "step_paper_day",
]

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PAPER_ROOT = PROJECT_ROOT / "data" / "paper"

STATUSES: tuple[str, ...] = ("unvalidated", "validated", "pending_live")

LOT_SIZE = 100

_STOCK_REQUIRED: tuple[str, ...] = (
    "date",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "prev_close",
)
_STOCK_NUMERIC: tuple[str, ...] = (
    "open",
    "high",
    "low",
    "close",
    "volume",
    "prev_close",
)
_INDEX_REQUIRED: tuple[str, ...] = ("date", "market_close")
_BREADTH_REQUIRED: tuple[str, ...] = ("date", "up_count", "limit_down_count")

_TRADE_REASON_TAKE_PROFIT = "take_profit_price"
_RISK_METRIC_COLUMNS: tuple[str, ...] = (
    "market_close",
    "ret_1d",
    "ret_5d",
    "drawdown_60d",
    "ma",
    "vol_20d_ann",
    "up_ratio",
    "limit_down_ratio",
)


# ------------------------------------------------------------- 数据类


def _finite_number(value: Any, name: str) -> float:
    """校验 ``value`` 为有限数值（拒绝 bool/字符串/NaN/inf），返回 float。"""
    if isinstance(value, bool) or not isinstance(
        value, (int, float, np.integer, np.floating)
    ):
        raise ValueError(
            f"{name} 必须是数值（不接受 bool/字符串），"
            f"收到 {value!r}（类型 {type(value).__name__}）"
        )
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} 必须是有限数值，收到 {value!r}")
    return number


def _non_empty_string(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} 必须是非空字符串，收到 {value!r}")
    return value


def _optional_string(value: Any, name: str) -> str | None:
    if value is None:
        return None
    return _non_empty_string(value, name)


def _normalize_qfq_anchor(value: Any) -> dict[str, Any] | None:
    """校验并规范化前复权基准锚 ``{"date": "YYYY-MM-DD", "close_qfq": float}``。"""
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ValueError(
            "book.qfq_anchor 必须是含 date / close_qfq 的对象或 None，"
            f"收到 {type(value).__name__}"
        )
    keys = set(value)
    if keys != {"date", "close_qfq"}:
        raise ValueError(
            "book.qfq_anchor 必须恰含键 ['close_qfq', 'date']，"
            f"收到 {sorted(keys)}"
        )
    raw_date = value["date"]
    if not isinstance(raw_date, str):
        raise ValueError(
            f"book.qfq_anchor.date 必须是 YYYY-MM-DD 字符串，收到 {raw_date!r}"
        )
    try:
        parsed_date = dt.datetime.strptime(raw_date, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(
            f"book.qfq_anchor.date 必须是合法日期（YYYY-MM-DD），收到 {raw_date!r}"
        ) from exc
    if parsed_date.strftime("%Y-%m-%d") != raw_date:
        raise ValueError(
            f"book.qfq_anchor.date 必须是规范 YYYY-MM-DD，收到 {raw_date!r}"
        )
    close = _finite_number(value["close_qfq"], "book.qfq_anchor.close_qfq")
    if close <= 0.0:
        raise ValueError(
            f"book.qfq_anchor.close_qfq 必须是有限正数，收到 {value['close_qfq']!r}"
        )
    return {"date": raw_date, "close_qfq": float(close)}


@dataclass(frozen=True)
class BookConfig:
    """不可变的账本配置（由 ``init_book`` / ``load_book`` 构造）。"""

    book_id: str
    status: str
    code: str
    index_code: str
    spec_path: str
    initial_capital: float
    stage_map: dict[str, str | None]
    scenario_config: ScenarioConfig
    promotion: PromotionConfig
    created_date: str
    last_run_date: str | None = None
    trading_days: int = 0
    promoted_at: str | None = None
    # 前复权基准锚：上次成功运行日的日期与当日 qfq 收盘价；用于检测
    # 重新抓取后历史前复权价整体缩放（除权除息）导致的基准漂移。
    qfq_anchor: dict[str, Any] | None = None
    # 可选风控规则快照（阶段 3）：None = 未启用风控，旧账本行为完全不变。
    risk: RiskConfig | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "book_id", _non_empty_string(self.book_id, "book_id"))
        if not isinstance(self.status, str) or self.status not in STATUSES:
            raise ValueError(
                f"book.status 非法值 {self.status!r}；只允许 {' / '.join(STATUSES)}"
            )
        object.__setattr__(self, "code", _non_empty_string(self.code, "book.code"))
        object.__setattr__(
            self, "index_code", _non_empty_string(self.index_code, "book.index_code")
        )
        object.__setattr__(
            self, "spec_path", _non_empty_string(self.spec_path, "book.spec_path")
        )
        capital = _finite_number(self.initial_capital, "book.initial_capital")
        if capital <= 0.0:
            raise ValueError(
                f"book.initial_capital 必须是有限正数，收到 {self.initial_capital!r}"
            )
        object.__setattr__(self, "initial_capital", capital)
        if not isinstance(self.stage_map, Mapping):
            raise ValueError(
                f"book.stage_map 必须是 Mapping，收到 {type(self.stage_map).__name__}"
            )
        cleaned: dict[str, str | None] = {}
        for key, value in self.stage_map.items():
            if not isinstance(key, str) or not key:
                raise ValueError(
                    f"book.stage_map 的键必须是非空字符串，收到 {key!r}"
                )
            if value is not None and (not isinstance(value, str) or not value):
                raise ValueError(
                    f"book.stage_map[{key!r}] 必须是信号定义路径（非空 str）或 None，"
                    f"收到 {value!r}"
                )
            cleaned[key] = value
        object.__setattr__(self, "stage_map", cleaned)
        if not isinstance(self.scenario_config, ScenarioConfig):
            raise ValueError(
                "book.scenario_config 必须是 ScenarioConfig，"
                f"收到 {type(self.scenario_config).__name__}"
            )
        if not isinstance(self.promotion, PromotionConfig):
            raise ValueError(
                "book.promotion 必须是 PromotionConfig，"
                f"收到 {type(self.promotion).__name__}"
            )
        object.__setattr__(
            self, "created_date", _non_empty_string(self.created_date, "book.created_date")
        )
        object.__setattr__(
            self,
            "last_run_date",
            _optional_string(self.last_run_date, "book.last_run_date"),
        )
        if isinstance(self.trading_days, bool) or not isinstance(
            self.trading_days, (int, np.integer)
        ):
            raise ValueError(
                f"book.trading_days 必须是 >= 0 的整数，收到 {self.trading_days!r}"
            )
        if int(self.trading_days) < 0:
            raise ValueError(
                f"book.trading_days 必须是 >= 0 的整数，收到 {self.trading_days!r}"
            )
        object.__setattr__(self, "trading_days", int(self.trading_days))
        object.__setattr__(
            self, "promoted_at", _optional_string(self.promoted_at, "book.promoted_at")
        )
        object.__setattr__(
            self, "qfq_anchor", _normalize_qfq_anchor(self.qfq_anchor)
        )
        if self.risk is not None and not isinstance(self.risk, RiskConfig):
            raise ValueError(
                "book.risk 必须是 RiskConfig 或 None，"
                f"收到 {type(self.risk).__name__}"
            )


@dataclass
class PaperState:
    """账本逐日状态（可变数据类；``step_paper_day`` 不修改传入对象）。"""

    cash: float
    shares: int = 0
    buy_date: str | None = None
    owner_spec: str | None = None
    pending_order: dict | None = None
    scenario: str | None = None
    previous_scenario: str | None = None
    streak: int = 0
    latch: bool = False
    # 可选风控状态（仅启用风控的账本写出；旧 state.json 无这些键 → 默认值）。
    # risk_level None = 未启用/尚未评估；normal/insufficient 时目标为 None 且
    # calm=0；reduce/clear 时目标为非负整数（reduce 可为 0；clear 恒 0），
    # calm_days 为连续满足恢复条件的天数（仅风险态可非零）。
    risk_level: str | None = None
    risk_target_shares: int | None = None
    risk_calm_days: int = 0


@dataclass(frozen=True)
class DayData:
    """某个交易日的输入数据：扩展历史到 ``trade_date``（含）的三张帧。"""

    trade_date: pd.Timestamp
    stock: pd.DataFrame
    index: pd.DataFrame
    breadth: pd.DataFrame


@dataclass
class StepOutput:
    """``step_paper_day`` 的输出：新状态 + 当日流水 + 权益行。"""

    state: PaperState
    trades: list[dict]
    orders: list[dict]
    events: list[dict]
    equity_row: dict


# ------------------------------------------------------------- 基础校验助手


def _is_missing(value: Any) -> bool:
    """标量缺失判定（None / NaN / pd.NA / NaT）；非标量安全返回 False。"""
    if value is None:
        return True
    try:
        result = pd.isna(value)
    except (TypeError, ValueError):
        return False
    if isinstance(result, (bool, np.bool_)):
        return bool(result)
    return False


def _risk_metric_summary(row: Any) -> dict[str, float | None]:
    """把风控指标行转成严格 JSON 可序列化摘要（NaN/非有限 → None）。"""
    summary: dict[str, float | None] = {}
    for column in _RISK_METRIC_COLUMNS:
        value = row[column]
        if _is_missing(value):
            summary[column] = None
            continue
        number = float(value)
        summary[column] = number if math.isfinite(number) else None
    return summary


def _parse_dates(raw: pd.Series, label: str) -> np.ndarray:
    """把 ``raw`` 解析为无时区的 ``datetime64[ns]`` 数组（拒绝数值/布尔/时区/NaT）。"""
    dtype = raw.dtype
    if pd.api.types.is_bool_dtype(dtype) or pd.api.types.is_numeric_dtype(dtype):
        raise ValueError(
            f"{label} 的 date 列必须是日期或日期字符串（不接受数值/布尔），"
            f"收到 dtype={dtype}"
        )
    try:
        # 混合格式时 pandas 会发 UserWarning 并回退 dateutil；解析结果仍由下面
        # 的 NaT/时区校验把关，这里避免 -W error 下告警变成异常。
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            parsed = pd.to_datetime(raw, errors="raise")
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"{label} 的 date 列无法解析为日期：{exc}") from exc
    if isinstance(parsed.dtype, pd.DatetimeTZDtype):
        raise ValueError(
            f"{label} 的 date 列不能带时区（需本地交易日）：dtype={parsed.dtype}"
        )
    try:
        parsed = parsed.astype("datetime64[ns]")
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{label} 的 date 列无法转为 datetime64[ns]：{exc}") from exc
    values = parsed.to_numpy()
    na_mask = np.isnat(values)
    if bool(na_mask.any()):
        pos = int(np.flatnonzero(na_mask)[0])
        raise ValueError(
            f"{label} 的 date 列存在缺失/NaT（第 {pos} 行，原值 {raw.iloc[pos]!r}）"
        )
    return values


def _prepare_frame(
    frame: pd.DataFrame,
    label: str,
    today: pd.Timestamp,
    required: tuple[str, ...],
) -> pd.DataFrame:
    """校验并返回 ``date <= today``、按 ``date`` 升序的规范化副本。

    * 帧中必须恰有一行 ``date == today``（缺失/重复 → ``ValueError`` 点名帧与日期）；
    * 晚于 ``today`` 的行一律忽略；``date <= today`` 内出现重复日期亦报错；
    * 不改输入帧（复制后处理，索引重置为 ``RangeIndex``）。
    """
    today_str = f"{today:%Y-%m-%d}"
    if not isinstance(frame, pd.DataFrame):
        raise ValueError(f"{label} 必须是 pandas DataFrame，收到 {type(frame).__name__}")
    missing = [col for col in required if col not in frame.columns]
    if missing:
        raise ValueError(f"{label} 缺少必需列：{missing}；需要 {list(required)}")
    duplicated_labels = set(frame.columns[frame.columns.duplicated()])
    duplicated_required = [col for col in required if col in duplicated_labels]
    if duplicated_required:
        raise ValueError(
            f"{label} 的必需列存在重复列名：{duplicated_required}；每列必须唯一"
        )
    if len(frame) == 0:
        raise ValueError(
            f"{label} 缺少交易日 {today_str} 的数据行（frame 为空）"
        )

    dates = _parse_dates(frame["date"], label)
    today_np = today.to_datetime64()
    eq = dates == today_np
    count = int(eq.sum())
    if count == 0:
        raise ValueError(
            f"{label} 缺少交易日 {today_str} 的数据行（date 列无 {today_str}）"
        )
    if count > 1:
        raise ValueError(
            f"{label} 的交易日 {today_str} 存在重复行（{count} 行）；"
            "每个交易日必须恰好一行"
        )

    positions = np.flatnonzero(dates <= today_np)
    sub = frame.iloc[positions].copy().reset_index(drop=True)
    sub_dates = dates[positions]
    order = np.argsort(sub_dates, kind="stable")
    sub = sub.iloc[order].reset_index(drop=True)
    sub_dates = sub_dates[order]
    sub["date"] = sub_dates

    dup_mask = pd.Series(sub_dates).duplicated().to_numpy()
    if bool(dup_mask.any()):
        dup_dates = [
            f"{pd.Timestamp(value):%Y-%m-%d}" for value in sub_dates[dup_mask]
        ]
        raise ValueError(f"{label} 的 date 存在重复日期：{dup_dates[:5]}")
    return sub


def _prepare_stock(day_frame: pd.DataFrame, today: pd.Timestamp) -> pd.DataFrame:
    """校验个股帧并返回 ``date <= today`` 升序副本（数值列统一 float64）。"""
    sub = _prepare_frame(day_frame, "stock", today, _STOCK_REQUIRED)
    for col in _STOCK_NUMERIC:
        raw = sub[col]
        dtype = raw.dtype
        if pd.api.types.is_bool_dtype(dtype) or pd.api.types.is_complex_dtype(dtype):
            raise ValueError(
                f"stock 的 {col} 列必须是实数数值（不接受 bool/复数），收到 dtype={dtype}"
            )
        if not pd.api.types.is_numeric_dtype(dtype):
            raise ValueError(
                f"stock 的 {col} 列必须是数值（不接受 bool/字符串），收到 dtype={dtype}"
            )
        sub[col] = raw.to_numpy(dtype="float64", na_value=np.nan)
    if "board" not in sub.columns:
        sub["board"] = "main"
    today_str = f"{today:%Y-%m-%d}"
    close_today = float(sub["close"].iloc[-1])
    if not math.isfinite(close_today) or close_today <= 0.0:
        raise ValueError(
            f"stock 在 {today_str} 的 close 必须为有限正数（用于收盘盯市），"
            f"收到 {close_today!r}"
        )
    return sub


def _normalize_today(value: Any) -> pd.Timestamp:
    """把 ``DayData.trade_date`` 规范化为无时区的 ns 级 ``Timestamp``。"""
    if isinstance(value, bool) or isinstance(
        value, (int, float, np.integer, np.floating)
    ):
        raise ValueError(
            f"trade_date 必须是日期（不接受数值/布尔），收到 {value!r}"
        )
    try:
        today = pd.Timestamp(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"trade_date 无法解析为日期：{value!r}：{exc}") from exc
    if pd.isna(today):
        raise ValueError(f"trade_date 不能为 NaT：{value!r}")
    if today.tzinfo is not None:
        raise ValueError(f"trade_date 不能带时区：{value!r}")
    if getattr(today, "unit", "ns") != "ns":
        today = today.as_unit("ns")
    return today


def _parse_date_str(value: Any, field: str) -> pd.Timestamp:
    """解析 ``order_date`` / ``buy_date`` 这类 ``YYYY-MM-DD`` 字符串。"""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 必须是日期字符串（YYYY-MM-DD），收到 {value!r}")
    try:
        parsed = pd.Timestamp(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"{field} 无法解析为日期：{value!r}：{exc}") from exc
    if pd.isna(parsed) or parsed.tzinfo is not None:
        raise ValueError(f"{field} 不是有效的本地日期：{value!r}")
    if getattr(parsed, "unit", "ns") != "ns":
        parsed = parsed.as_unit("ns")
    return parsed


def _validate_specs(specs: Any) -> Mapping[str, Any]:
    if not isinstance(specs, Mapping):
        raise ValueError(
            f"specs 必须是 Mapping[str, SignalSpec]，收到 {type(specs).__name__}"
        )
    return specs


def _lookup_spec(specs: Mapping[str, Any], path: Any, role: str) -> SignalSpec:
    """按精确路径键取 ``SignalSpec``；缺失/类型错 → ``ValueError`` 点名路径。"""
    if not isinstance(path, str) or not path:
        raise ValueError(f"{role} 的信号定义路径无效：{path!r}")
    if path not in specs:
        raise ValueError(f"specs 缺少 {role} 需要的信号定义：{path!r}")
    spec = specs[path]
    if not isinstance(spec, SignalSpec):
        raise ValueError(
            f"specs[{path!r}]（{role}）必须是 SignalSpec，收到 {type(spec).__name__}"
        )
    return spec


# ------------------------------------------------------------- 撮合助手


def _threshold_for_board(board: Any) -> float:
    """涨跌停阈值：已知 ``board`` 取 ``LIMIT_THRESHOLDS``，否则按主板（同引擎）。"""
    if isinstance(board, str) and board in LIMIT_THRESHOLDS:
        return float(LIMIT_THRESHOLDS[board])
    return float(LIMIT_THRESHOLDS["main"])


def _is_suspended(volume: Any) -> bool:
    """成交量为 NaN / <= 0 / 缺失视为停牌（同 ``engine._is_suspended``）。"""
    if _is_missing(volume):
        return True
    return float(volume) <= 0.0


def _can_trade(
    price: Any,
    is_buy: bool,
    *,
    prev_close: Any = None,
    volume: Any = None,
    board: Any = None,
    open_row: Any = None,
) -> bool:
    """停牌 / 涨跌停 / 价格异常过滤（与 ``engine._can_trade`` 同口径）。

    * 停牌（``volume`` 缺失、NaN 或 <= 0）→ ``False``（先于价格校验）；
    * 成交价 NaN / 非有限 / <= 0 → ``ValueError``；
    * 前收价缺失 / 非有限 / <= 0 → ``ValueError``；
    * 买入可成交 ⇔ ``price < prev_close * (1 + threshold)``；
      卖出可成交 ⇔ ``price > prev_close * (1 - threshold)``。

    ``open_row`` 可选：为 Mapping（含 ``dict`` / ``pd.Series``）或带同名属性
    的对象，用于在未显式传入 ``prev_close`` / ``volume`` / ``board`` 时补齐。
    """
    if open_row is not None:
        def _pick(key: str, current: Any) -> Any:
            if current is not None:
                return current
            if isinstance(open_row, Mapping):
                return open_row.get(key, None)
            return getattr(open_row, key, None)

        prev_close = _pick("prev_close", prev_close)
        volume = _pick("volume", volume)
        board = _pick("board", board)

    if _is_suspended(volume):
        return False
    if _is_missing(price):
        raise ValueError(f"成交价格无效（缺失/NaN）：{price!r}")
    price_value = float(price)
    if not math.isfinite(price_value) or price_value <= 0.0:
        raise ValueError(f"成交价格无效（必须为有限正数）：{price!r}")
    if _is_missing(prev_close):
        raise ValueError("缺少有效前收价 prev_close，无法判定涨跌停")
    prev_value = float(prev_close)
    if not math.isfinite(prev_value) or prev_value <= 0.0:
        raise ValueError(f"前收价 prev_close 无效（必须为有限正数）：{prev_close!r}")

    threshold = _threshold_for_board(board)
    if is_buy:
        return bool(price_value < prev_value * (1.0 + threshold))
    return bool(price_value > prev_value * (1.0 - threshold))


def _buy_cost(cash: float, price: float) -> tuple[int, float]:
    """返回含买入成本后现金不为负的最大整手股数及其成本 ``(shares, cost)``。

    约束：``shares`` 为 100 的整数倍且 ``>= 100``，满足
    ``shares * price + trade_cost({side: buy, price, shares})["total"] <= cash``；
    买不起 1 手时返回 ``(0, 0.0)``。
    """
    lot = LOT_SIZE
    if not math.isfinite(cash) or cash <= 0.0:
        return 0, 0.0
    if not math.isfinite(price) or price <= 0.0:
        return 0, 0.0
    params = DEFAULT_PARAMS
    # 成本 >= 成交额 * (佣金率 + 过户费率 + 滑点率)（买入无印花税），据此得
    # 可负担股数的严格上界，再从该上界向下调整，避免逐手试探大资金耗时。
    rate = params.commission_rate + params.transfer_fee_rate + params.slippage_rate

    def _cost(shares: int) -> float:
        return float(
            trade_cost(
                {"side": "buy", "price": float(price), "shares": int(shares)}, params
            )["total"]
        )

    upper_lots = int(math.floor(cash / (price * lot * (1.0 + rate))))
    shares = max(0, upper_lots) * lot
    while shares >= lot and shares * price + _cost(shares) > cash:
        shares -= lot
    # 上界理论上不会低估；仍向上补一手以抵消浮点舍入，保证确是"最大整手"。
    while (shares + lot) * price + _cost(shares + lot) <= cash:
        shares += lot
    if shares < lot:
        return 0, 0.0
    return int(shares), _cost(shares)


def _sell_all(price: float, shares: int) -> tuple[float, float]:
    """全部卖出 ``shares`` 股：返回 ``(净回款 = shares*price - 成本, 成本)``。"""
    cost = float(
        trade_cost(
            {"side": "sell", "price": float(price), "shares": int(shares)},
            DEFAULT_PARAMS,
        )["total"]
    )
    proceeds = float(shares) * float(price) - cost
    return float(proceeds), cost


# ------------------------------------------------------------- 条件求值


@dataclass(frozen=True)
class _SpecEval:
    """某份 ``SignalSpec`` 在今日的条件真值与挂单价。

    ``sl_price`` 仅为兼容旧 spec 保留求值/校验（``stop_loss_price`` 已弃用，
    不参与任何成交；止损由 ``stop_loss`` 布尔条件在 T 日收盘卖出承担）。
    """

    spec_path: str | None
    entry_all: bool
    exit_any: bool
    stop_any: bool
    tp_cond: bool
    tp_price: float | None
    sl_price: float | None
    unevaluated_rules: tuple[str, ...]


def _bool_today(
    expr: str,
    columns: Mapping[str, pd.Series],
    today_str: str,
    *,
    dates: pd.Series | None = None,
) -> bool:
    """校验缺失/预热后求值一条布尔表达式，取今日（工作帧末行）真值。

    ``signal.evaluate_expression`` 会把 NaN 比较强制为 ``False``（见
    ``signal._apply_compare``），因此若不做前置缺失校验，今日 high/low 缺失或
    ``ma(close, 20)`` 等预热不足会被静默当作条件不成立（可能吞掉止损/离场
    条件），违背"今日行结果 NaN → ``ValueError``"与 NaN 硬失败口径。

    校验规则（先用 ``signal._parse_expression`` 取 ``lookback``，再用
    ``signal._required_columns`` 取被引用列，含 ``amplitude_target`` 内部列）：

    * ``lookback`` 所需尾部窗口 = 今日及之前共 ``lookback + 1`` 行（``lookback``
      行预热 + 今日 1 行，与 ``evaluate_signals`` 的 warmup 口径一致）；工作帧
      行数不足 → ``ValueError`` 点名表达式、被引用列与今日日期（预热不足）；
    * 被引用列在该尾部窗口内任一行为 NaN/NA → ``ValueError`` 点名表达式、列与
      首个缺失日期（``dates`` 给出时精确到该日，否则为今日）。
    """
    parsed = signal._parse_expression(expr)
    signal._check_columns(parsed, columns)
    lookback = int(parsed.lookback)
    required_columns = signal._required_columns(parsed, columns)
    if required_columns:
        n_rows = len(columns[required_columns[0]])
        needed_rows = lookback + 1
        if n_rows < needed_rows:
            raise ValueError(
                f"表达式 {expr!r} 预热不足（今日 {today_str}）：至少需要 "
                f"{needed_rows} 行历史（lookback={lookback} 行 + 今日 1 行），"
                f"实际仅 {n_rows} 行；引用列 {required_columns}"
            )
        start = n_rows - needed_rows
        for col in required_columns:
            series = columns[col]
            if len(series) != n_rows:
                raise ValueError(
                    f"表达式 {expr!r} 引用的列 {col!r} 长度与工作帧不一致："
                    f"{len(series)} != {n_rows}"
                )
            tail = series.iloc[start:]
            na_mask = tail.isna().to_numpy()
            if bool(na_mask.any()):
                pos = start + int(np.flatnonzero(na_mask)[0])
                missing_date = today_str
                if dates is not None and len(dates) == n_rows:
                    missing_date = f"{pd.Timestamp(dates.iloc[pos]):%Y-%m-%d}"
                raise ValueError(
                    f"表达式 {expr!r} 引用的列 {col!r} 在 {missing_date} 缺失"
                    f"（NaN/NA），无法判定今日 {today_str} 的条件"
                )
    series = signal.evaluate_expression(expr, columns)
    if not isinstance(series, pd.Series) or len(series) == 0:
        raise ValueError(f"表达式 {expr!r} 未返回非空布尔 Series")
    value = series.iloc[-1]
    if _is_missing(value):
        raise ValueError(
            f"表达式 {expr!r} 在 {today_str} 的结果为 NaN/NA，无法判定"
        )
    return bool(value)


def _price_today(expr: str, columns: Mapping[str, pd.Series], today_str: str) -> float:
    """求值一条价格（数值）表达式并取今日值；NaN/非正/非数值 → ValueError。

    ``signal.evaluate_expression`` 只接受布尔结果，故这里只读复用 signal 的
    表达式解析/校验/求值私有助手，取原始数值结果后由本函数校验。
    """
    parsed = signal._parse_expression(expr)
    signal._check_columns(parsed, columns)
    raw = signal._evaluate_raw(parsed, columns)
    if not isinstance(raw, pd.Series) or len(raw) == 0:
        raise ValueError(
            f"价格表达式 {expr!r} 必须返回非空数值 Series，收到 {type(raw).__name__}"
        )
    dtype = raw.dtype
    if pd.api.types.is_bool_dtype(dtype) or not (
        pd.api.types.is_integer_dtype(dtype) or pd.api.types.is_float_dtype(dtype)
    ):
        raise ValueError(
            f"价格表达式 {expr!r} 必须是数值 dtype 的 Series，实际 dtype={dtype}"
        )
    value = raw.iloc[-1]
    if _is_missing(value):
        raise ValueError(f"价格表达式 {expr!r} 在 {today_str} 的结果为 NaN，无法使用")
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(
            f"价格表达式 {expr!r} 在 {today_str} 的价格必须为有限正数，"
            f"收到 {number!r}"
        )
    return number


def _eval_today(
    spec: SignalSpec,
    work: pd.DataFrame,
    today: pd.Timestamp | str,
    *,
    spec_path: str | None = None,
) -> _SpecEval:
    """对 ``spec`` 的全部条件/挂单价在 ``work`` 上求值并取今日（末行）结果。

    ``work`` 必须是按日期升序、末行为今日的工作帧；列名即表达式可引用的列。
    ``spec_path`` 仅原样记入返回结果，便于调用方区分条件归属。
    """
    today_str = today if isinstance(today, str) else f"{today:%Y-%m-%d}"
    columns: dict[str, pd.Series] = {col: work[col] for col in work.columns}
    dates = work["date"] if "date" in work.columns else None

    entry_values = [
        _bool_today(expr, columns, today_str, dates=dates) for expr in spec.entry
    ]
    entry_all = bool(all(entry_values)) if entry_values else False
    exit_any = any(
        _bool_today(expr, columns, today_str, dates=dates) for expr in spec.exit
    )
    stop_any = any(
        _bool_today(expr, columns, today_str, dates=dates) for expr in spec.stop_loss
    )
    tp_cond = _bool_today(spec.take_profit_condition, columns, today_str, dates=dates)
    tp_price = (
        _price_today(spec.take_profit_price, columns, today_str)
        if spec.take_profit_price is not None
        else None
    )
    sl_price = (
        _price_today(spec.stop_loss_price, columns, today_str)
        if spec.stop_loss_price is not None
        else None
    )
    return _SpecEval(
        spec_path=spec_path,
        entry_all=entry_all,
        exit_any=bool(exit_any),
        stop_any=bool(stop_any),
        tp_cond=bool(tp_cond),
        tp_price=tp_price,
        sl_price=sl_price,
        unevaluated_rules=tuple(spec.unevaluated_rules),
    )


# ------------------------------------------------------------- 状态校验


def _validate_state(state: Any) -> None:
    """校验 ``PaperState`` 字段类型与内部一致性（只读，不改动）。"""
    if not isinstance(state, PaperState):
        raise ValueError(f"state 必须是 PaperState，收到 {type(state).__name__}")
    cash = _finite_number(state.cash, "state.cash")
    if cash < 0.0:
        raise ValueError(f"state.cash 不能为负，收到 {state.cash!r}")
    if isinstance(state.shares, bool) or not isinstance(
        state.shares, (int, np.integer)
    ):
        raise ValueError(
            f"state.shares 必须是 >= 0 的整数，收到 {state.shares!r}"
        )
    if int(state.shares) < 0:
        raise ValueError(f"state.shares 不能为负，收到 {state.shares!r}")
    if state.buy_date is not None:
        _parse_date_str(state.buy_date, "state.buy_date")
    if state.owner_spec is not None:
        _non_empty_string(state.owner_spec, "state.owner_spec")
    if state.scenario is not None and (
        not isinstance(state.scenario, str) or state.scenario not in SCENARIOS
    ):
        raise ValueError(
            f"state.scenario 非法值 {state.scenario!r}；只允许 None 或 {list(SCENARIOS)}"
        )
    if state.previous_scenario is not None and not isinstance(
        state.previous_scenario, str
    ):
        raise ValueError(
            f"state.previous_scenario 必须是 str 或 None，收到 {state.previous_scenario!r}"
        )
    if isinstance(state.streak, bool) or not isinstance(
        state.streak, (int, np.integer)
    ):
        raise ValueError(f"state.streak 必须是 >= 0 的整数，收到 {state.streak!r}")
    if int(state.streak) < 0:
        raise ValueError(f"state.streak 必须是 >= 0 的整数，收到 {state.streak!r}")
    if not isinstance(state.latch, (bool, np.bool_)):
        raise ValueError(f"state.latch 必须是 bool，收到 {state.latch!r}")
    if state.pending_order is not None:
        # 阶段 4：不再支持次日开盘委托。非空 pending 一律显式拒绝，不暗中执行旧单；
        # V0.1 未创建真实旧账本，提示按新规则新建账本即可。
        raise ValueError(
            "state.pending_order 必须为 None：旧版次日开盘委托已取消"
            "（阶段 4 起全部在 T 日收盘成交，不生成次日委托）；"
            "V0.1 未创建真实旧账本，请按新规则新建账本。"
            f"收到 {type(state.pending_order).__name__}：{state.pending_order!r}"
        )
    if int(state.shares) > 0:
        if state.buy_date is None:
            raise ValueError("账本状态无效：state.shares > 0 但 state.buy_date 为空")
        if state.owner_spec is None:
            raise ValueError("账本状态无效：state.shares > 0 但 state.owner_spec 为空")
    # ---- 可选风控字段（阶段 3）：类型 + 状态一致性 ----
    if state.risk_level is not None and (
        not isinstance(state.risk_level, str) or state.risk_level not in RISK_LEVELS
    ):
        raise ValueError(
            f"state.risk_level 非法值 {state.risk_level!r}；"
            f"只允许 None 或 {list(RISK_LEVELS)}"
        )
    target_shares = state.risk_target_shares
    if target_shares is not None:
        if isinstance(target_shares, bool) or not isinstance(
            target_shares, (int, np.integer)
        ):
            raise ValueError(
                "state.risk_target_shares 必须是 >= 0 的整数或 None，"
                f"收到 {target_shares!r}"
            )
        if int(target_shares) < 0:
            raise ValueError(
                "state.risk_target_shares 不能为负，"
                f"收到 {target_shares!r}"
            )
        target_shares = int(target_shares)
    calm_days = state.risk_calm_days
    if isinstance(calm_days, bool) or not isinstance(calm_days, (int, np.integer)):
        raise ValueError(
            f"state.risk_calm_days 必须是 >= 0 的整数，收到 {calm_days!r}"
        )
    if int(calm_days) < 0:
        raise ValueError(
            f"state.risk_calm_days 不能为负，收到 {calm_days!r}"
        )
    calm_days = int(calm_days)
    level = state.risk_level
    if level in ("reduce", "clear"):
        if target_shares is None:
            raise ValueError(
                f"账本状态无效：state.risk_level={level!r} 但 "
                "state.risk_target_shares 为空"
            )
        if level == "clear" and target_shares != 0:
            raise ValueError(
                "账本状态无效：state.risk_level='clear' 时 "
                f"state.risk_target_shares 必须为 0，收到 {target_shares!r}"
            )
    else:
        if target_shares is not None:
            raise ValueError(
                f"账本状态无效：state.risk_level={level!r} 时 "
                f"state.risk_target_shares 必须为 None，收到 {target_shares!r}"
            )
        if calm_days != 0:
            raise ValueError(
                f"账本状态无效：state.risk_level={level!r} 时 "
                f"state.risk_calm_days 必须为 0，收到 {calm_days!r}"
            )


# ------------------------------------------------------------- 主流程


def _extract_boolean(value: Any) -> bool | None:
    """可空 boolean 标量 → Python ``bool`` 或 ``None``。"""
    if _is_missing(value):
        return None
    return bool(value)


def step_paper_day(
    book: BookConfig,
    state: PaperState,
    day: DayData,
    specs: Mapping[str, SignalSpec],
) -> StepOutput:
    """推进纸面账本一个交易日，返回 ``StepOutput``（纯函数，不改任何入参）。

    阶段 4 口径（设计 §12.3.2）：无次日开盘委托；场景/条件（只用 <=T 数据）→
    盘中止盈（仅 ``take_profit_price``）→ 风控评估 → 当日委托决策 → T 日收盘价
    成交全部买卖 → 收盘盯市。遵守 T+1、停牌、涨停不买/跌停不卖、100 股整手、
    ``DEFAULT_PARAMS`` 成本；被拦截的委托当日作废、不顺延。任何输入非法一律
    ``ValueError`` 显式点名。
    """
    # ---- 1) 入参校验（不改动任何输入对象）----
    if not isinstance(book, BookConfig):
        raise ValueError(f"book 必须是 BookConfig，收到 {type(book).__name__}")
    if not isinstance(book.stage_map, Mapping):
        raise ValueError(
            f"book.stage_map 必须是 Mapping，收到 {type(book.stage_map).__name__}"
        )
    if not isinstance(book.scenario_config, ScenarioConfig):
        raise ValueError(
            "book.scenario_config 必须是 ScenarioConfig，"
            f"收到 {type(book.scenario_config).__name__}"
        )
    # 非空 pending_order（旧版次日开盘委托）在 _validate_state 中显式 ValueError
    _validate_state(state)
    if not isinstance(day, DayData):
        raise ValueError(f"day 必须是 DayData，收到 {type(day).__name__}")
    specs_map = _validate_specs(specs)

    today = _normalize_today(day.trade_date)
    today_str = f"{today:%Y-%m-%d}"

    stock_f = _prepare_stock(day.stock, today)
    index_f = _prepare_frame(day.index, "index", today, _INDEX_REQUIRED)
    breadth_f = _prepare_frame(day.breadth, "breadth", today, _BREADTH_REQUIRED)

    cash = float(state.cash)
    shares = int(state.shares)
    buy_date: str | None = state.buy_date
    owner_spec: str | None = state.owner_spec
    latch = bool(state.latch)

    trades: list[dict] = []
    orders: list[dict] = []
    events: list[dict] = []
    order_events: list[dict] = []
    intrabar_events: list[dict] = []

    # 今日个股行（stock_f 已按 date 升序且仅含 <= today，末行即今日）
    today_bar = stock_f.iloc[-1]
    today_open = float(today_bar["open"])
    today_high = float(today_bar["high"])
    today_low = float(today_bar["low"])
    today_close = float(today_bar["close"])
    today_volume = float(today_bar["volume"])
    today_prev_close = float(today_bar["prev_close"])
    today_board = today_bar["board"]

    # ---- 2) 场景判定（只用 <= today 的 index / breadth）----
    scenario_frame = evaluate_scenario_frame(
        index_f, breadth_f, book.scenario_config
    )
    today_scenario = scenario_frame.loc[scenario_frame["date"] == today]
    if len(today_scenario) != 1:
        raise ValueError(
            f"场景判定结果缺少 {today_str} 的唯一一行（实际 {len(today_scenario)} 行）"
        )
    scenario_row = today_scenario.iloc[0]
    scenario_state = str(scenario_row["state"])
    if scenario_state not in SCENARIOS:
        raise ValueError(f"场景判定返回非法状态：{scenario_state!r}")
    cond_a = _extract_boolean(scenario_row["A"])
    cond_b = _extract_boolean(scenario_row["B"])
    cond_c = _extract_boolean(scenario_row["C"])
    cond_d = _extract_boolean(scenario_row["D"])

    stage_path: str | None
    if scenario_state == "insufficient":
        stage_path = None
    else:
        stage_path = book.stage_map.get(scenario_state)
    stage_spec: SignalSpec | None = None
    if stage_path is not None:
        if not isinstance(stage_path, str) or not stage_path:
            raise ValueError(
                f"book.stage_map[{scenario_state!r}] 必须是信号定义路径或 None，"
                f"收到 {stage_path!r}"
            )
        stage_spec = _lookup_spec(specs_map, stage_path, f"stage_map[{scenario_state!r}]")

    # ---- 3) 组装工作帧 + 条件求值 ----
    work = stock_f[
        ["date", "open", "high", "low", "close", "volume", "prev_close", "board"]
    ].copy()
    work = work.merge(
        index_f[["date", "market_close"]], on="date", how="left", sort=False
    )
    work = work.merge(
        breadth_f[["date", "up_count", "limit_down_count"]],
        on="date",
        how="left",
        sort=False,
    )
    work = work.sort_values("date", kind="mergesort").reset_index(drop=True)
    if work.empty or pd.Timestamp(work["date"].iloc[-1]) != today:
        raise ValueError(f"工作帧末行不是交易日 {today_str}，无法求值")

    stage_eval: _SpecEval | None = None
    if stage_spec is not None and stage_path is not None:
        stage_eval = _eval_today(stage_spec, work, today, spec_path=stage_path)

    owner_eval: _SpecEval | None = None
    if shares > 0:
        if not isinstance(owner_spec, str) or not owner_spec:
            raise ValueError(
                f"账本状态无效：持仓中 owner_spec 必须是信号定义路径，收到 {owner_spec!r}"
            )
        owner_path = owner_spec
        if stage_eval is not None and owner_path == stage_path:
            # 同一路径直接复用 stage 的求值结果，避免重复求值
            owner_eval = stage_eval
        else:
            owner_spec_obj = _lookup_spec(specs_map, owner_path, "state.owner_spec")
            owner_eval = _eval_today(
                owner_spec_obj, work, today, spec_path=owner_path
            )

    # ---- 4) 盘中止盈（仅 take_profit_price；仅 T+1 可卖份额；无盘中止损价）----
    # stop_loss_price 已在 _eval_today 求值/校验，但已弃用、不参与任何成交；
    # owner exit / stop_loss / take_profit_condition 在下方的 T 日收盘价执行。
    if shares > 0 and owner_eval is not None and buy_date is not None:
        if _parse_date_str(buy_date, "state.buy_date") < today:
            tp_price = owner_eval.tp_price
            if (
                tp_price is not None
                and not _is_missing(today_high)
                and today_high >= tp_price
            ):
                fill = max(today_open, tp_price)
                if _can_trade(
                    fill,
                    False,
                    prev_close=today_prev_close,
                    volume=today_volume,
                    board=today_board,
                ):
                    sold_shares = shares
                    proceeds, sell_cost = _sell_all(fill, sold_shares)
                    cash = cash + proceeds
                    shares = 0
                    buy_date = None
                    owner_spec = None
                    latch = True
                    exit_price = float(fill)
                    exit_reason = _TRADE_REASON_TAKE_PROFIT
                    trigger_price = float(tp_price)
                    trades.append({
                        "date": today_str,
                        "side": "sell",
                        "price": exit_price,
                        "shares": int(sold_shares),
                        "cost": float(sell_cost),
                        "reason": exit_reason,
                    })
                    intrabar_events.append({
                        "date": today_str,
                        "type": "intrabar_exit",
                        "kind": "take_profit",
                        "price": exit_price,
                        "shares": int(sold_shares),
                        "cost": float(sell_cost),
                        "trigger_price": trigger_price,
                        "reason": exit_reason,
                    })
                    intrabar_events.append({
                        "date": today_str,
                        "type": "trade",
                        "side": "sell",
                        "price": exit_price,
                        "shares": int(sold_shares),
                        "cost": float(sell_cost),
                        "reason": exit_reason,
                    })

    # ---- 4b) 可选风控：收盘评估（盘中止盈之后、当日委托决策之前）----
    # 风控只用已截断到 <= today 的 index_f / breadth_f（_prepare_frame 已剔除未来行）；
    # 目标股数取盘中止盈后的当前 shares（收盘决策；风控卖单在 T 日收盘执行）。
    risk_cfg = book.risk
    risk_enabled = risk_cfg is not None
    risk_events: list[dict[str, Any]] = []
    new_risk_level: str | None = None
    new_risk_target: int | None = None
    new_risk_calm = 0
    raw_risk_level: str | None = None
    risk_reasons: list[str] = []
    risk_metrics: dict[str, float | None] | None = None
    if risk_cfg is not None:
        if not isinstance(risk_cfg, RiskConfig):  # pragma: no cover - BookConfig 已校验
            raise ValueError(
                f"book.risk 必须是 RiskConfig 或 None，收到 {type(risk_cfg).__name__}"
            )
        risk_frame = compute_risk_frame(index_f, breadth_f, risk_cfg)
        if len(risk_frame) == 0 or pd.Timestamp(risk_frame["date"].iloc[-1]) != today:
            raise ValueError(
                f"风控评估结果末行不是交易日 {today_str}，无法更新风险状态"
            )
        risk_row = risk_frame.iloc[-1]
        raw_risk_level = str(risk_row["raw_level"])
        prev_risk_level = state.risk_level
        new_risk_level, new_risk_calm = advance_risk_state(
            prev_level=prev_risk_level,
            prev_calm_days=int(state.risk_calm_days or 0),
            raw_level=raw_risk_level,
            recovery_ok=bool(risk_row["recovery_ok"]),
            recovery_days=risk_cfg.recovery_days,
        )
        if new_risk_level == "clear":
            new_risk_target = 0
        elif new_risk_level == "reduce":
            if shares == 0:
                # 已空仓：目标为 0 且禁止买入（即使此前 risk 期内被 owner_spec 全退）
                new_risk_target = 0
            elif (
                prev_risk_level in ("reduce", "clear")
                and state.risk_target_shares is not None
            ):
                # reduce 目标在进入时固定；风险态持续/升级期间不按剩余股数重算
                new_risk_target = int(state.risk_target_shares)
            else:
                # 首次进入 reduce（含 insufficient/normal/None → reduce）：按当前持股算一次
                new_risk_target = int(
                    risk_reduce_target(shares, risk_cfg.reduce_fraction)
                )
        else:
            new_risk_target = None
            new_risk_calm = 0
        risk_reasons = [str(item) for item in tuple(risk_row["trigger_reasons"])]
        risk_metrics = _risk_metric_summary(risk_row)
        if new_risk_level in ("reduce", "clear") and new_risk_level != prev_risk_level:
            # 进入风险态或 reduce -> clear 升级时写 risk_trigger
            risk_events.append({
                "date": today_str,
                "type": "risk_trigger",
                "from": prev_risk_level,
                "level": new_risk_level,
                "raw_level": raw_risk_level,
                "reasons": list(risk_reasons),
                "target": int(new_risk_target) if new_risk_target is not None else None,
                "metrics": dict(risk_metrics),
            })
        elif new_risk_level == "normal" and prev_risk_level in ("reduce", "clear"):
            risk_events.append({
                "date": today_str,
                "type": "risk_recover",
                "from": prev_risk_level,
                "to": "normal",
            })

    # ---- 5) 当日委托决策（至多一笔；全部在 T 日收盘价执行）----
    today_order: dict[str, Any] | None = None
    order_risk_extra: dict[str, Any] = {}
    risk_block_buy = False
    if shares > 0:
        if owner_eval is None:
            raise ValueError("账本状态无效：持仓中缺少 owner_spec 条件求值结果")
        sell_reason: str | None = None
        if owner_eval.exit_any:
            sell_reason = "exit"
        elif owner_eval.stop_any:
            sell_reason = "stop_loss"
        elif owner_eval.tp_cond:
            sell_reason = "take_profit"
        if risk_enabled and new_risk_level in ("reduce", "clear"):
            risk_target_value = int(new_risk_target) if new_risk_target is not None else 0
            if new_risk_level == "clear":
                # clear 目标 0：无论 owner 是否全退都记 risk_clear；事件附 also_owner_exit
                today_order = {
                    "side": "sell",
                    "reason": "risk_clear",
                    "spec_path": owner_spec,
                }
                order_risk_extra = {
                    "risk_level": "clear",
                    "also_owner_exit": sell_reason is not None,
                }
                if sell_reason is not None:
                    order_risk_extra["owner_exit_reason"] = sell_reason
                if shares > risk_target_value:
                    latch = True  # 实际生成了风控卖单（shares > target=0）
            elif sell_reason is not None:
                # reduce + owner 全退：卖全部，原因取原 owner 原因（更严格），事件附风险标记
                today_order = {
                    "side": "sell",
                    "reason": sell_reason,
                    "spec_path": owner_spec,
                }
                order_risk_extra = {
                    "risk_level": "reduce",
                    "risk_reduce": True,
                    "owner_exit_reason": sell_reason,
                }
                if shares > risk_target_value:
                    latch = True
            elif shares > risk_target_value:
                # reduce 差额部分卖（target 固定；target=0 时即全卖）
                partial_shares = shares - risk_target_value
                today_order = {
                    "side": "sell",
                    "reason": "risk_reduce",
                    "spec_path": owner_spec,
                    "shares": int(partial_shares),
                }
                order_risk_extra = {
                    "risk_level": "reduce",
                    "risk_reduce": True,
                    "shares": int(partial_shares),
                }
                latch = True
            # else：风险态且 shares <= 固定目标 → 不生成风控卖单、不置 latch、绝不买入
        elif sell_reason is not None:
            today_order = {
                "side": "sell",
                "reason": sell_reason,
                "spec_path": owner_spec,
            }
            if risk_enabled:
                order_risk_extra = {"risk_level": new_risk_level}
    else:
        stage_entry_all = stage_eval.entry_all if stage_eval is not None else False
        would_buy = stage_path is not None and stage_entry_all and not latch
        if would_buy:
            if risk_enabled and new_risk_level in ("insufficient", "reduce", "clear"):
                # 买入被风控压制：不生成买单；每日至多一条 risk_block_buy
                risk_block_buy = True
            else:
                today_order = {
                    "side": "buy",
                    "reason": "entry",
                    "spec_path": stage_path,
                }
                if risk_enabled:
                    order_risk_extra = {"risk_level": new_risk_level}

    # latch 解除：latch 且（stage 为 None 或 stage 的 entry 不全真）→ False
    if latch:
        stage_entry_ok = bool(stage_eval is not None and stage_eval.entry_all)
        if stage_path is None or not stage_entry_ok:
            latch = False

    # ---- 6) T 日收盘成交（order_generated → 撮合 → order_filled/order_expired → trade）----
    if today_order is not None:
        order_side = today_order["side"]
        order_reason = today_order["reason"]
        order_spec = today_order["spec_path"]
        order_date = today_str

        generated_event: dict[str, Any] = {
            "date": today_str,
            "type": "order_generated",
            "order_date": order_date,
            "side": order_side,
            "reason": order_reason,
            "spec_path": order_spec,
        }
        if risk_enabled:
            generated_event.update(order_risk_extra)
        order_events.append(generated_event)

        def _expire(reason_code: str) -> None:
            orders.append({
                "order_date": order_date,
                "exec_date": today_str,
                "side": order_side,
                "shares": 0,
                "status": "expired",
                "reason": reason_code,
            })
            order_events.append({
                "date": today_str,
                "type": "order_expired",
                "order_date": order_date,
                "side": order_side,
                "reason": reason_code,
                "order_reason": order_reason,
            })

        if order_side == "buy":
            if int(shares) != 0:
                raise ValueError(
                    "账本状态无效：买入委托成交时持仓已非空（shares > 0），"
                    f"shares={shares}；单一持仓账本不支持加仓"
                )
            tradable = _can_trade(
                today_close,
                True,
                prev_close=today_prev_close,
                volume=today_volume,
                board=today_board,
            )
            if not tradable:
                _expire("limit_up_or_suspended")
            else:
                fill_shares, fill_cost = _buy_cost(cash, today_close)
                if fill_shares < LOT_SIZE:
                    _expire("cash_insufficient")
                else:
                    fill_price = today_close
                    cash = cash - (fill_shares * fill_price + fill_cost)
                    shares = int(fill_shares)
                    buy_date = today_str
                    owner_spec = order_spec
                    orders.append({
                        "order_date": order_date,
                        "exec_date": today_str,
                        "side": "buy",
                        "shares": int(fill_shares),
                        "status": "filled",
                        "reason": order_reason,
                    })
                    order_events.append({
                        "date": today_str,
                        "type": "order_filled",
                        "order_date": order_date,
                        "side": "buy",
                        "price": fill_price,
                        "shares": int(fill_shares),
                        "cost": float(fill_cost),
                        "reason": order_reason,
                    })
                    trades.append({
                        "date": today_str,
                        "side": "buy",
                        "price": fill_price,
                        "shares": int(fill_shares),
                        "cost": float(fill_cost),
                        "reason": order_reason,
                    })
                    order_events.append({
                        "date": today_str,
                        "type": "trade",
                        "side": "buy",
                        "price": fill_price,
                        "shares": int(fill_shares),
                        "cost": float(fill_cost),
                        "reason": order_reason,
                    })
        else:
            buy_ts = (
                _parse_date_str(buy_date, "state.buy_date")
                if buy_date is not None
                else None
            )
            requested_shares = today_order.get("shares")
            if shares <= 0 or buy_ts is None or not buy_ts < today:
                # T+1：买入当日（或更晚）不可卖；无持仓亦无股可卖
                _expire("t_plus_one")
            elif requested_shares is not None and int(requested_shares) > shares:
                raise ValueError(
                    "风控部分卖委托股数超过当前持股，账本状态无效："
                    f"requested_shares={requested_shares}，state.shares={shares}"
                )
            elif not _can_trade(
                today_close,
                False,
                prev_close=today_prev_close,
                volume=today_volume,
                board=today_board,
            ):
                _expire("limit_up_or_suspended")
            else:
                fill_price = today_close
                sold_shares = (
                    shares if requested_shares is None else int(requested_shares)
                )
                proceeds, sell_cost = _sell_all(fill_price, sold_shares)
                cash = cash + proceeds
                remaining_shares = shares - sold_shares
                if remaining_shares == 0:
                    shares = 0
                    buy_date = None
                    owner_spec = None
                else:
                    # 部分卖出：保留 buy_date / owner_spec，余额继续持有
                    shares = remaining_shares
                orders.append({
                    "order_date": order_date,
                    "exec_date": today_str,
                    "side": "sell",
                    "shares": int(sold_shares),
                    "status": "filled",
                    "reason": order_reason,
                })
                order_events.append({
                    "date": today_str,
                    "type": "order_filled",
                    "order_date": order_date,
                    "side": "sell",
                    "price": fill_price,
                    "shares": int(sold_shares),
                    "cost": float(sell_cost),
                    "reason": order_reason,
                })
                trades.append({
                    "date": today_str,
                    "side": "sell",
                    "price": fill_price,
                    "shares": int(sold_shares),
                    "cost": float(sell_cost),
                    "reason": order_reason,
                })
                order_events.append({
                    "date": today_str,
                    "type": "trade",
                    "side": "sell",
                    "price": fill_price,
                    "shares": int(sold_shares),
                    "cost": float(sell_cost),
                    "reason": order_reason,
                })

    # ---- 7) 收盘盯市 ----
    market_value = float(shares) * today_close
    equity = cash + market_value
    index_close = float(index_f["market_close"].iloc[-1])
    equity_row = {
        "date": today_str,
        "cash": float(cash),
        "market_value": float(market_value),
        "equity": float(equity),
        "index_close": index_close,
        "scenario": scenario_state,
        "stage": stage_path or "",
    }

    # ---- 8) 场景记账 ----
    old_scenario = state.scenario
    previous_scenario = old_scenario
    if old_scenario == scenario_state:
        streak = int(state.streak) + 1
    else:
        streak = 1

    # ---- 9) 事件（按处理次序拼装；全部原生 Python 类型可 JSON 序列化）----
    if old_scenario is None or old_scenario != scenario_state:
        events.append({
            "date": today_str,
            "type": "scenario",
            "from": old_scenario,
            "to": scenario_state,
            "streak": int(streak),
        })
    events.extend(intrabar_events)
    events.extend(risk_events)
    events.extend(order_events)
    if risk_block_buy:
        events.append({
            "date": today_str,
            "type": "risk_block_buy",
            "risk_level": new_risk_level,
            "stage": stage_path,
            "reason": "risk_state",
        })

    unevaluated_rules: list[str] = []
    for partial in (stage_eval, owner_eval):
        if partial is None:
            continue
        for rule in partial.unevaluated_rules:
            if rule not in unevaluated_rules:
                unevaluated_rules.append(rule)

    run_event: dict[str, Any] = {
        "date": today_str,
        "type": "run",
        "scenario": scenario_state,
        "stage": stage_path,
        "A": cond_a,
        "B": cond_b,
        "C": cond_c,
        "D": cond_d,
        "entry_all": bool(stage_eval.entry_all) if stage_eval is not None else None,
        "unevaluated_rules": unevaluated_rules,
    }
    if risk_enabled:
        run_event.update({
            "risk_level": new_risk_level,
            "risk_raw_level": raw_risk_level,
            "risk_reasons": list(risk_reasons),
            "risk_metrics": dict(risk_metrics or {}),
            "risk_target_shares": new_risk_target,
            "risk_calm_days": int(new_risk_calm),
        })
    events.append(run_event)

    bonus_frame = detect_patterns(stock_f)
    bonus_row = bonus_frame.iloc[-1]
    events.append({
        "date": today_str,
        "type": "bonus",
        "bullish_engulfing": bool(bonus_row["bullish_engulfing"]),
        "harami": bool(bonus_row["harami"]),
        "harami_cross": bool(bonus_row["harami_cross"]),
        "bonus_score": int(bonus_row["bonus_score"]),
    })

    new_state = PaperState(
        cash=float(cash),
        shares=int(shares),
        buy_date=buy_date,
        owner_spec=owner_spec,
        pending_order=None,  # 9 键兼容保留；新运行恒为 None，不再生成次日委托
        scenario=scenario_state,
        previous_scenario=previous_scenario,
        streak=int(streak),
        latch=bool(latch),
        risk_level=new_risk_level,
        risk_target_shares=new_risk_target,
        risk_calm_days=int(new_risk_calm) if risk_enabled else 0,
    )
    return StepOutput(
        state=new_state,
        trades=trades,
        orders=orders,
        events=events,
        equity_row=equity_row,
    )


# =====================================================================
# 账本存取与 CLI（阶段 2 Task 6）
# =====================================================================
#
# 目录布局：``<paper_root>/<status>/<book_id>/``，三个 status 目录互相隔离：
#
#   unvalidated / validated / pending_live
#
# 每个账本目录固定包含：
#   book.json    账本配置（BookConfig 序列化）
#   state.json   逐日状态（PaperState 序列化，UTF-8 严格 JSON）
#   equity.csv   每日权益行（表头固定 EQUITY_COLUMNS）
#   trades.csv   成交台账（表头固定 TRADE_COLUMNS）
#   orders.csv   委托台账（表头固定 ORDER_COLUMNS）
#   events.jsonl 事件流（每行一个严格 JSON 对象，无 NaN/inf）
#
# 晋级（``promote_book``）= 复制快照 + 冻结原账本：
#   - 复制 ``<root>/<from>/<id>`` 为 ``<root>/<to>/<id>``，复制体 ``status=to``，
#     并在复制体 events.jsonl 追加 ``{"type": "promoted", ...}``；
#   - 原目录 ``book.json`` 写入 ``promoted_at``（冻结，之后 ``run_book`` 拒绝），
#     原目录保留为只读归档快照；
#   - 因此 ``find_book`` 在多个状态目录命中同名账本时，优先返回**未冻结**的
#     活跃账本；若有多个未冻结副本 → ``ValueError``（重复账本）；若全部已冻结
#     且多于一个 → ``ValueError``；仅一个已冻结归档 → 返回它，由 ``run_book``
#     明确报"已晋级冻结"。
#
# 幂等 / 补跑 / 硬失败口径：
#   - 已运行到 ``last_run_date`` 的账本再次请求同一日期 → ``noop``，不写任何文件；
#   - 新账本（``last_run_date is None``）首次运行只运行请求目标日（<= 目标的
#     最近共同交易日）：预热历史仅用于指标计算，不计入账本模拟日；
#   - 之后自动补跑 ``last_run_date < 交易日 <= 目标日`` 的缺失交易日，单次上限
#     10 天；任何数据缺失 / 覆盖不足 / 校验失败都在写盘前抛 ``ValueError``，
#     不推进 ``last_run_date``、不追加任何行（先前已成功补跑的日期保留）。

DEFAULT_BREADTH_HISTORY = PROJECT_ROOT / "data" / "derived" / "breadth.csv"
DEFAULT_BREADTH_ONLINE = PROJECT_ROOT / "data" / "derived" / "breadth_online.csv"
DEFAULT_CACHE_DIR = PROJECT_ROOT / "data" / "cache"

EQUITY_COLUMNS: tuple[str, ...] = (
    "date",
    "cash",
    "market_value",
    "equity",
    "index_close",
    "scenario",
    "stage",
)
TRADE_COLUMNS: tuple[str, ...] = (
    "date",
    "side",
    "price",
    "shares",
    "cost",
    "reason",
)
ORDER_COLUMNS: tuple[str, ...] = (
    "order_date",
    "exec_date",
    "side",
    "shares",
    "status",
    "reason",
)

_BOOK_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$", re.ASCII)
_DATE_PATTERN = re.compile(r"^(?:\d{8}|\d{4}-\d{2}-\d{2})$", re.ASCII)

_BOOK_JSON_KEYS: frozenset[str] = frozenset({
    "book_id",
    "status",
    "code",
    "index_code",
    "spec_path",
    "initial_capital",
    "stage_map",
    "scenario_config",
    "promotion",
    "created_date",
    "last_run_date",
    "trading_days",
    "promoted_at",
})
# qfq_anchor 为后加字段：旧 book.json 允许缺失（load_book 视为 None），但序列化总是写出。
# risk 为阶段 3 可选风控快照：旧 book.json 缺失/为 null → 不启用风控；仅启用时写出。
_BOOK_JSON_OPTIONAL_KEYS: frozenset[str] = frozenset({"qfq_anchor", "risk"})
_BOOK_JSON_ALLOWED_KEYS: frozenset[str] = _BOOK_JSON_KEYS | _BOOK_JSON_OPTIONAL_KEYS
_STATE_JSON_KEYS: frozenset[str] = frozenset({
    "cash",
    "shares",
    "buy_date",
    "owner_spec",
    "pending_order",
    "scenario",
    "previous_scenario",
    "streak",
    "latch",
})
# 可选风控状态字段：旧 state.json 缺失 → 未启用（默认 None/None/0）；仅启用风控时写出。
_STATE_JSON_OPTIONAL_KEYS: frozenset[str] = frozenset({
    "risk_level",
    "risk_target_shares",
    "risk_calm_days",
})
_STATE_JSON_ALLOWED_KEYS: frozenset[str] = _STATE_JSON_KEYS | _STATE_JSON_OPTIONAL_KEYS

_MAX_CATCH_UP_DAYS = 10
_EVENTS_TAIL = 10
_PROMOTE_TARGETS: tuple[str, ...] = ("validated", "pending_live")
_PROMOTE_TRANSITIONS: dict[str, str] = {
    "unvalidated": "validated",
    "validated": "pending_live",
}


# ------------------------------------------------------------- 日期 / 路径助手


def _ns_ts(value: pd.Timestamp) -> pd.Timestamp:
    """把 ``Timestamp`` 规范化为无时区的 ns 级（与帧内 datetime64[ns] 对齐）。"""
    ts = pd.Timestamp(value)
    if ts.tzinfo is not None:
        raise ValueError(f"日期不能带时区：{value!r}")
    if getattr(ts, "unit", "ns") != "ns":
        ts = ts.as_unit("ns")
    return ts


def _parse_cli_date(value: Any, label: str = "date") -> pd.Timestamp:
    """解析 ``YYYYMMDD`` / ``YYYY-MM-DD`` 字符串或日期对象为零点 ns ``Timestamp``。"""
    if isinstance(value, pd.Timestamp):
        ts = value
    elif isinstance(value, dt.datetime):
        ts = pd.Timestamp(value.date())
    elif isinstance(value, dt.date):
        ts = pd.Timestamp(value)
    elif isinstance(value, str):
        text = value.strip()
        if _DATE_PATTERN.fullmatch(text) is None:
            raise ValueError(
                f"{label} 格式非法：{value!r}（只接受 YYYYMMDD 或 YYYY-MM-DD）"
            )
        fmt = "%Y%m%d" if len(text) == 8 else "%Y-%m-%d"
        try:
            parsed = dt.datetime.strptime(text, fmt)
        except ValueError as exc:
            raise ValueError(
                f"{label} 不是合法日期：{value!r}（只接受 YYYYMMDD 或 YYYY-MM-DD）"
            ) from exc
        ts = pd.Timestamp(parsed)
    else:
        raise ValueError(
            f"{label} 必须是 YYYYMMDD / YYYY-MM-DD 字符串或日期对象，"
            f"收到 {value!r}（{type(value).__name__}）"
        )
    if pd.isna(ts):
        raise ValueError(f"{label} 不能为 NaT：{value!r}")
    return _ns_ts(ts).normalize()


def _today_iso(today: Any) -> str:
    """把 ``today``（None=今天 / 日期对象 / 字符串）规范化为 ``YYYY-MM-DD``。"""
    if today is None:
        return dt.date.today().strftime("%Y-%m-%d")
    return f"{_parse_cli_date(today, 'today'):%Y-%m-%d}"


def _require_paper_root(paper_root: Any) -> Path:
    if not isinstance(paper_root, (str, Path)):
        raise ValueError(
            f"paper_root 必须是 str 或 Path，收到 {type(paper_root).__name__}"
        )
    return Path(paper_root)


def _ensure_book_id(book_id: Any) -> str:
    if not isinstance(book_id, str) or _BOOK_ID_PATTERN.fullmatch(book_id) is None:
        raise ValueError(
            f"book_id 非法：{book_id!r}（只允许字母/数字开头，"
            "其后为字母/数字/下划线/连字符，长度 1~64）"
        )
    return book_id


def _resolve_project_path(value: str | Path) -> Path:
    """相对路径按 ``PROJECT_ROOT`` 解析；绝对路径原样使用。"""
    path = Path(value)
    if path.is_absolute():
        return path
    return PROJECT_ROOT / path


def _normalized_dates(raw: pd.Series, label: str) -> pd.Series:
    """把日期列规范化为无时区、零点、纳秒精度 ``datetime64[ns]`` Series。"""
    if pd.api.types.is_bool_dtype(raw.dtype) or pd.api.types.is_numeric_dtype(
        raw.dtype
    ):
        raise ValueError(
            f"{label} 的 date 列必须是日期或日期字符串（不接受数值/布尔），"
            f"收到 dtype={raw.dtype}"
        )
    try:
        # 混合格式时 pandas 可能发 UserWarning；解析结果仍由下面校验把关，
        # 这里避免 -W error 下告警变成异常。
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            parsed = pd.to_datetime(raw, errors="raise")
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"{label} 的 date 列无法解析为日期：{exc}") from exc
    if isinstance(parsed.dtype, pd.DatetimeTZDtype):
        raise ValueError(
            f"{label} 的 date 列不能带时区（需本地交易日）：dtype={parsed.dtype}"
        )
    parsed = parsed.astype("datetime64[ns]")
    if bool(parsed.isna().any()):
        raise ValueError(f"{label} 的 date 列存在缺失/NaT")
    return parsed.dt.normalize()


# ------------------------------------------------------------- 原子写与序列化


def _atomic_write_text(path: Path, text: str) -> None:
    """同目录临时文件 + fsync + ``os.replace`` 原子写出（UTF-8、LF）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except BaseException:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _json_text(payload: Any) -> str:
    """严格 JSON 文本（``allow_nan=False``、UTF-8 原文、2 空格缩进、LF 换行）。"""
    return (
        json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    )


def _book_payload(book: BookConfig) -> dict[str, Any]:
    """``BookConfig`` -> 可 JSON 序列化的纯字典（字段顺序固定）。"""
    scenario = book.scenario_config
    promotion = book.promotion
    payload: dict[str, Any] = {
        "book_id": book.book_id,
        "status": book.status,
        "code": book.code,
        "index_code": book.index_code,
        "spec_path": book.spec_path,
        "initial_capital": float(book.initial_capital),
        "stage_map": dict(book.stage_map),
        "scenario_config": {
            "index_ma_window": int(scenario.index_ma_window),
            "breadth_up_threshold": int(scenario.breadth_up_threshold),
            "limit_down_threshold": int(scenario.limit_down_threshold),
            "false_reversal_lookback_days": int(
                scenario.false_reversal_lookback_days
            ),
        },
        "promotion": {
            "min_trading_days": int(promotion.min_trading_days),
            "min_closed_trades": int(promotion.min_closed_trades),
            "max_drawdown": float(promotion.max_drawdown),
            "min_annual_over_drawdown": float(promotion.min_annual_over_drawdown),
            "min_total_return": float(promotion.min_total_return),
        },
        "created_date": book.created_date,
        "last_run_date": book.last_run_date,
        "trading_days": int(book.trading_days),
        "promoted_at": book.promoted_at,
        "qfq_anchor": (
            {
                "date": str(book.qfq_anchor["date"]),
                "close_qfq": float(book.qfq_anchor["close_qfq"]),
            }
            if book.qfq_anchor is not None
            else None
        ),
    }
    if book.risk is not None:
        # 阶段 3 可选快照：未启用风控时不写该键（旧 book.json 字节形状不变）。
        payload["risk"] = risk_config_to_dict(book.risk)
    return payload


def _state_payload(state: PaperState) -> dict[str, Any]:
    """``PaperState`` -> 可 JSON 序列化的纯字典（回写 state.json）。"""
    payload: dict[str, Any] = {
        "cash": float(state.cash),
        "shares": int(state.shares),
        "buy_date": state.buy_date,
        "owner_spec": state.owner_spec,
        "pending_order": (
            dict(state.pending_order) if state.pending_order is not None else None
        ),
        "scenario": state.scenario,
        "previous_scenario": state.previous_scenario,
        "streak": int(state.streak),
        "latch": bool(state.latch),
    }
    if state.risk_level is not None:
        # 仅启用风控且已评估（或 init 置 insufficient）时写出可选字段；
        # 旧账本/旧测试的 9 键 state.json 保持不变。
        payload["risk_level"] = state.risk_level
        payload["risk_target_shares"] = (
            int(state.risk_target_shares)
            if state.risk_target_shares is not None
            else None
        )
        payload["risk_calm_days"] = int(state.risk_calm_days)
    return payload


def _save_book(book_dir: Path, book: BookConfig) -> None:
    _atomic_write_text(book_dir / "book.json", _json_text(_book_payload(book)))


def _save_state(book_dir: Path, state: PaperState) -> None:
    _atomic_write_text(book_dir / "state.json", _json_text(_state_payload(state)))


def _sanitize_for_display(value: Any) -> Any:
    """递归净化为严格 JSON 可序列化的展示结构。

    * ``NaN`` → ``None``；
    * ``+inf`` / ``-inf`` → 字符串 ``"inf"`` / ``"-inf"``（``evaluate_promotion``
      在零回撤且正收益时 ``annual_over_drawdown = inf``，不能写入严格 JSON）；
    * numpy 标量与 tuple/list/Mapping 递归转为原生类型。
    """
    if value is None:
        return None
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        number = float(value)
        if math.isnan(number):
            return None
        if math.isinf(number):
            return "inf" if number > 0 else "-inf"
        return number
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        return {str(k): _sanitize_for_display(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_for_display(v) for v in value]
    if isinstance(value, (pd.Timestamp, dt.date, dt.datetime)):
        return str(value)
    return value if isinstance(value, (bool, int, float, str)) else str(value)


# ------------------------------------------------------------- 读写助手


def _load_book_from_dir(book_dir: Path) -> BookConfig:
    path = book_dir / "book.json"
    if not path.is_file():
        raise ValueError(f"账本缺少 book.json：{path}")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ValueError(f"账本 book.json 无法读取：{path}（{exc}）") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"账本 book.json 不是合法 JSON：{path}（{exc}）") from exc
    if not isinstance(data, dict):
        raise ValueError(f"账本 book.json 必须是 JSON 对象：{path}")
    keys = set(data)
    missing = sorted(_BOOK_JSON_KEYS - keys)
    extra = sorted(keys - _BOOK_JSON_ALLOWED_KEYS)
    if missing or extra:
        raise ValueError(
            f"账本 book.json 字段不符合要求（文件：{path}）："
            f"缺少 {missing}，多余 {extra}；需要 {sorted(_BOOK_JSON_KEYS)}"
            f"（可选 {sorted(_BOOK_JSON_OPTIONAL_KEYS)}）"
        )

    raw_scenario = data["scenario_config"]
    if not isinstance(raw_scenario, dict):
        raise ValueError(f"book.json 的 scenario_config 必须是对象：{path}")
    try:
        scenario_config = ScenarioConfig(**raw_scenario)
    except TypeError as exc:
        raise ValueError(
            f"book.json 的 scenario_config 非法（{path}）：{exc}"
        ) from exc

    raw_promotion = data["promotion"]
    if not isinstance(raw_promotion, dict):
        raise ValueError(f"book.json 的 promotion 必须是对象：{path}")
    try:
        promotion = PromotionConfig(**raw_promotion)
    except TypeError as exc:
        raise ValueError(f"book.json 的 promotion 非法（{path}）：{exc}") from exc

    raw_stage_map = data["stage_map"]
    if not isinstance(raw_stage_map, dict):
        raise ValueError(f"book.json 的 stage_map 必须是对象：{path}")

    raw_risk = data.get("risk")
    risk_config: RiskConfig | None
    if raw_risk is None:
        # 旧 book.json 无 risk 键（或显式 null）→ 不启用风控
        risk_config = None
    else:
        if not isinstance(raw_risk, dict):
            raise ValueError(
                f"book.json 的 risk 必须是对象或 null（文件：{path}），"
                f"收到 {type(raw_risk).__name__}"
            )
        try:
            risk_config = risk_config_from_dict(raw_risk)
        except ValueError as exc:
            raise ValueError(
                f"book.json 的 risk 配置非法（文件：{path}）：{exc}"
            ) from exc

    try:
        return BookConfig(
            book_id=data["book_id"],
            status=data["status"],
            code=data["code"],
            index_code=data["index_code"],
            spec_path=data["spec_path"],
            initial_capital=data["initial_capital"],
            stage_map=raw_stage_map,
            scenario_config=scenario_config,
            promotion=promotion,
            created_date=data["created_date"],
            last_run_date=data["last_run_date"],
            trading_days=data["trading_days"],
            promoted_at=data["promoted_at"],
            qfq_anchor=data.get("qfq_anchor"),
            risk=risk_config,
        )
    except ValueError as exc:
        raise ValueError(f"book.json 内容非法（{path}）：{exc}") from exc


def _peek_promoted_at(book_dir: Path) -> Any:
    """只读查看 book.json 的 ``promoted_at``（供 ``find_book`` 区分活跃/冻结）。"""
    path = book_dir / "book.json"
    if not path.is_file():
        raise ValueError(f"账本目录缺少 book.json：{book_dir}")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"账本 book.json 无法读取：{path}（{exc}）") from exc
    if not isinstance(data, dict):
        raise ValueError(f"账本 book.json 必须是 JSON 对象：{path}")
    return data.get("promoted_at")


def _read_events(book_dir: Path) -> list[dict[str, Any]]:
    path = book_dir / "events.jsonl"
    if not path.is_file():
        raise ValueError(f"账本缺少 events.jsonl：{path}")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"账本 events.jsonl 无法读取：{path}（{exc}）") from exc
    events: list[dict[str, Any]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"账本 events.jsonl 第 {lineno} 行不是合法 JSON：{path}（{exc}）"
            ) from exc
        if not isinstance(obj, dict):
            raise ValueError(
                f"账本 events.jsonl 第 {lineno} 行必须是 JSON 对象：{path}"
            )
        events.append(obj)
    return events


def _read_book_csv(path: Path, columns: Sequence[str], label: str) -> pd.DataFrame:
    if not path.is_file():
        raise ValueError(f"账本缺少 {label}：{path}")
    try:
        df = pd.read_csv(path)
    except pd.errors.EmptyDataError:
        df = pd.DataFrame(columns=list(columns))
    except (pd.errors.ParserError, UnicodeDecodeError, OSError) as exc:
        raise ValueError(f"账本 {label} 无法读取：{path}（{exc}）") from exc
    if len(df) > 0:
        missing = [col for col in columns if col not in df.columns]
        if missing:
            raise ValueError(f"账本 {label} 缺少列：{missing}（文件：{path}）")
    return df


def _csv_value(value: Any, *, day_iso: str, column: str) -> str:
    """CSV 单元格文本：拒绝 NaN/inf/bool/None，浮点用完整 repr。"""
    if value is None:
        raise ValueError(f"{day_iso} 的 {column} 不能为空（None）")
    if isinstance(value, (bool, np.bool_)):
        raise ValueError(f"{day_iso} 的 {column} 不能是布尔值：{value!r}")
    if isinstance(value, (int, np.integer)):
        return str(int(value))
    if isinstance(value, (float, np.floating)):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(
                f"{day_iso} 的 {column} 必须为有限数值，收到 {value!r}"
            )
        return repr(number)
    return str(value)


def _append_csv_rows(
    path: Path,
    columns: Sequence[str],
    rows: Sequence[Mapping[str, Any]],
    *,
    day_iso: str,
) -> None:
    """向账本 CSV 追加行；文件不存在或为空时先写表头（LF、UTF-8）。"""
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    need_header = (not path.exists()) or path.stat().st_size == 0
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        if need_header:
            writer.writerow(list(columns))
        for row in rows:
            writer.writerow(
                [_csv_value(row[col], day_iso=day_iso, column=col) for col in columns]
            )


def _serialize_events(events: Sequence[Mapping[str, Any]], day_iso: str) -> list[str]:
    """把事件预序列化为严格 JSON 行（写盘前完成，失败不留半截输出）。"""
    lines: list[str] = []
    for event in events:
        if not isinstance(event, Mapping):
            raise ValueError(
                f"{day_iso} 的事件必须是 Mapping，收到 {type(event).__name__}"
            )
        try:
            lines.append(
                json.dumps(dict(event), ensure_ascii=False, allow_nan=False)
            )
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"{day_iso} 的事件无法序列化为严格 JSON（禁止 NaN/inf）：{exc}"
            ) from exc
    return lines


def _append_event_lines(path: Path, lines: Sequence[str]) -> None:
    if not lines:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        for line in lines:
            handle.write(line + "\n")


# ------------------------------------------------------------- 排他锁 / 错误事件


_LOCK_FILE_NAME = ".lock"


def _acquire_book_lock(book_dir: Path) -> Path:
    """在账本目录创建排他锁文件 ``.lock``（O_CREAT|O_EXCL 原子创建）。

    锁已存在 → ``ValueError``（消息含"账本正被另一个进程使用（锁文件 …）"）；
    调用方不得在锁冲突时向 ``events.jsonl`` 写错误事件（避免并发写）。
    """
    lock_path = book_dir / _LOCK_FILE_NAME
    try:
        fd = os.open(
            str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644
        )
    except FileExistsError as exc:
        raise ValueError(
            f"账本正被另一个进程使用（锁文件 {lock_path}）；"
            "若确认无其他进程在运行（例如上次异常退出留下了残留锁），"
            "请人工核对后手动删除该锁文件再重试"
        ) from exc
    try:
        payload = (
            f"pid={os.getpid()}\n"
            f"time={dt.datetime.now().isoformat(timespec='seconds')}\n"
        )
        os.write(fd, payload.encode("utf-8"))
    finally:
        os.close(fd)
    return lock_path


def _release_book_lock(lock_path: Path) -> None:
    """释放本进程持有的账本锁文件（幂等，删除失败不掩盖原始结果）。"""
    try:
        lock_path.unlink(missing_ok=True)
    except OSError:
        pass


def _append_run_error_event(
    book_dir: Path, date_iso: str, exc: BaseException
) -> None:
    """硬失败时向账本 ``events.jsonl`` 追加**恰好一条** ``error`` 事件。

    只追加事件，不改 state/book/CSV；记录失败本身被吞掉（不掩盖原始异常，
    也不重试，避免同一失败重复追加）。
    """
    event = {
        "date": date_iso,
        "type": "error",
        "stage": "run",
        "message": str(exc),
    }
    try:
        lines = _serialize_events([event], date_iso)
        _append_event_lines(book_dir / "events.jsonl", lines)
    except Exception:
        pass


def unhandled_error_events(events: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """返回"未处理错误事件"：最后一个 ``error_ack`` 之后仍存在的 ``error`` 事件。

    没有 ``error_ack`` 时全部 ``error`` 都算未处理；无 ``error`` → 空列表。
    返回浅拷贝的 ``dict`` 列表（保持事件流原顺序）。
    """
    last_ack = -1
    for index, event in enumerate(events):
        if isinstance(event, Mapping) and event.get("type") == "error_ack":
            last_ack = index
    unhandled: list[dict[str, Any]] = []
    for event in events[last_ack + 1 :]:
        if isinstance(event, Mapping) and event.get("type") == "error":
            unhandled.append(dict(event))
    return unhandled


# ------------------------------------------------------------- 行校验（写盘前）


def _finite_field(value: Any, name: str, day_iso: str) -> float:
    if isinstance(value, bool) or not isinstance(
        value, (int, float, np.integer, np.floating)
    ):
        raise ValueError(
            f"{day_iso} 的 {name} 必须是数值，收到 {value!r}"
        )
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{day_iso} 的 {name} 必须为有限数值，收到 {value!r}")
    return number


def _validate_equity_row(row: Mapping[str, Any], day_iso: str) -> None:
    if row.get("date") != day_iso:
        raise ValueError(
            f"权益行日期必须为 {day_iso}，收到 {row.get('date')!r}"
        )
    for col in ("cash", "market_value", "equity", "index_close"):
        _finite_field(row.get(col), col, day_iso)
    scenario = row.get("scenario")
    if not isinstance(scenario, str) or scenario not in SCENARIOS:
        raise ValueError(f"{day_iso} 的权益行 scenario 非法：{scenario!r}")
    if not isinstance(row.get("stage"), str):
        raise ValueError(f"{day_iso} 的权益行 stage 必须是字符串")


def _validate_trade_row(row: Mapping[str, Any], day_iso: str) -> None:
    if row.get("date") != day_iso:
        raise ValueError(f"成交行日期必须为 {day_iso}，收到 {row.get('date')!r}")
    if row.get("side") not in ("buy", "sell"):
        raise ValueError(f"{day_iso} 的成交 side 非法：{row.get('side')!r}")
    price = _finite_field(row.get("price"), "price", day_iso)
    if price <= 0.0:
        raise ValueError(f"{day_iso} 的成交 price 必须为正数，收到 {price!r}")
    shares = row.get("shares")
    if isinstance(shares, bool) or not isinstance(shares, (int, np.integer)):
        raise ValueError(f"{day_iso} 的成交 shares 必须是整数，收到 {shares!r}")
    if int(shares) <= 0:
        raise ValueError(f"{day_iso} 的成交 shares 必须为正整数，收到 {shares!r}")
    cost = _finite_field(row.get("cost"), "cost", day_iso)
    if cost < 0.0:
        raise ValueError(f"{day_iso} 的成交 cost 不能为负，收到 {cost!r}")
    reason = row.get("reason")
    if not isinstance(reason, str) or not reason:
        raise ValueError(f"{day_iso} 的成交 reason 必须是非空字符串")


def _validate_order_row(row: Mapping[str, Any], day_iso: str) -> None:
    for col in ("order_date", "exec_date", "status", "reason"):
        value = row.get(col)
        if not isinstance(value, str) or not value:
            raise ValueError(
                f"{day_iso} 的委托 {col} 必须是非空字符串，收到 {value!r}"
            )
    if row.get("exec_date") != day_iso:
        raise ValueError(
            f"委托行 exec_date 必须为 {day_iso}，收到 {row.get('exec_date')!r}"
        )
    if row.get("side") not in ("buy", "sell"):
        raise ValueError(f"{day_iso} 的委托 side 非法：{row.get('side')!r}")
    shares = row.get("shares")
    if isinstance(shares, bool) or not isinstance(shares, (int, np.integer)):
        raise ValueError(f"{day_iso} 的委托 shares 必须是整数，收到 {shares!r}")
    if int(shares) < 0:
        raise ValueError(f"{day_iso} 的委托 shares 不能为负，收到 {shares!r}")


# ------------------------------------------------------------- 公开接口：查找 / 读取


def find_book(paper_root: str | Path, book_id: str) -> tuple[Path, str]:
    """在三个状态目录中定位账本，返回 ``(book_dir, status)``。

    * 三个目录都找不到 → ``ValueError``；
    * 命中多个目录时优先返回**未冻结**（``promoted_at is None``）的活跃账本；
      晋级流程会在原目录留下已冻结归档快照，因此冻结归档不参与活跃账本竞争；
    * 存在多个未冻结副本，或全部已冻结且多于一个 → ``ValueError``（重复账本）。
    """
    root = _require_paper_root(paper_root)
    _ensure_book_id(book_id)
    hits: list[tuple[Path, str]] = []
    for status in STATUSES:
        candidate = root / status / book_id
        if candidate.exists():
            if not candidate.is_dir():
                raise ValueError(
                    f"账本路径不是目录：{candidate}（状态 {status}）"
                )
            hits.append((candidate, status))
    if not hits:
        raise ValueError(
            f"未找到账本 {book_id!r}（已在 {root}/"
            f"{{{','.join(STATUSES)}}}/{book_id} 中查找）"
        )
    if len(hits) == 1:
        if not (hits[0][0] / "book.json").is_file():
            raise ValueError(f"账本目录缺少 book.json：{hits[0][0]}")
        return hits[0]
    # 只有含 book.json 的目录才算账本候选（空目录留给 promote 的"目标已存在"检查）
    valid = [(d, s) for d, s in hits if (d / "book.json").is_file()]
    if not valid:
        raise ValueError(
            f"账本目录均缺少 book.json：{[str(d) for d, _ in hits]}"
        )
    active = [
        (book_dir, status)
        for book_dir, status in valid
        if _peek_promoted_at(book_dir) is None
    ]
    if len(active) == 1:
        return active[0]
    if len(active) > 1:
        raise ValueError(
            f"账本 {book_id!r} 在多个状态目录中重复存在（均为未冻结活跃账本）："
            f"{[str(d) for d, _ in active]}；请人工清理重复账本"
        )
    if len(valid) == 1:
        # 仅剩一个已冻结归档快照（例如活跃副本被人工移除）：返回它，由 run_book 报冻结
        return valid[0]
    raise ValueError(
        f"账本 {book_id!r} 在多个状态目录中均为已冻结归档快照："
        f"{[str(d) for d, _ in valid]}；无法确定活跃账本"
    )


def load_book(book_dir: str | Path) -> BookConfig:
    """读取 ``<book_dir>/book.json`` 并校验字段（严格键集，缺失/多余均报错）。"""
    return _load_book_from_dir(Path(book_dir))


def load_state(book_dir: str | Path) -> PaperState:
    """读取 ``<book_dir>/state.json`` 并校验为 ``PaperState``。"""
    directory = Path(book_dir)
    path = directory / "state.json"
    if not path.is_file():
        raise ValueError(f"账本缺少 state.json：{path}")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ValueError(f"账本 state.json 无法读取：{path}（{exc}）") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"账本 state.json 不是合法 JSON：{path}（{exc}）") from exc
    if not isinstance(data, dict):
        raise ValueError(f"账本 state.json 必须是 JSON 对象：{path}")
    keys = set(data)
    missing = sorted(_STATE_JSON_KEYS - keys)
    extra = sorted(keys - _STATE_JSON_ALLOWED_KEYS)
    if missing or extra:
        raise ValueError(
            f"账本 state.json 字段不符合要求（文件：{path}）："
            f"缺少 {missing}，多余 {extra}；需要 {sorted(_STATE_JSON_KEYS)}"
            f"（可选 {sorted(_STATE_JSON_OPTIONAL_KEYS)}）"
        )
    raw_pending = data["pending_order"]
    if raw_pending is not None:
        # 阶段 4：旧版次日开盘委托已取消；V0.1 未创建真实旧账本，加载时即明确拒绝。
        raise ValueError(
            f"账本 state.json 的 pending_order 必须为 null（旧版次日开盘委托已取消，"
            f"请按新规则新建账本；V0.1 未创建真实旧账本）：{path}"
            f"（收到 {type(raw_pending).__name__}：{raw_pending!r}）"
        )
    state = PaperState(
        cash=data["cash"],
        shares=data["shares"],
        buy_date=data["buy_date"],
        owner_spec=data["owner_spec"],
        pending_order=None,
        scenario=data["scenario"],
        previous_scenario=data["previous_scenario"],
        streak=data["streak"],
        latch=data["latch"],
        risk_level=data.get("risk_level"),
        risk_target_shares=data.get("risk_target_shares"),
        risk_calm_days=data.get("risk_calm_days", 0),
    )
    try:
        _validate_state(state)
    except ValueError as exc:
        raise ValueError(f"账本 state.json 内容非法（{path}）：{exc}") from exc
    return state


# ------------------------------------------------------------- 账本初始化


def _load_stage_map_template(path: Path) -> dict[str, str | None]:
    """读取 ``state_machine.json`` 并校验模板（恰含 SCENARIOS 四键、路径有效）。"""
    if not path.is_file():
        raise ValueError(f"状态机模板文件不存在：{path}")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ValueError(f"状态机模板文件无法读取：{path}（{exc}）") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"状态机模板文件不是合法 JSON：{path}（{exc}）") from exc
    if not isinstance(data, dict):
        raise ValueError(
            f"状态机模板文件必须是 JSON 对象（state_machine.json），"
            f"收到 {type(data).__name__}（文件：{path}）"
        )
    keys = set(data)
    missing = [key for key in SCENARIOS if key not in keys]
    extra = [key for key in data if key not in SCENARIOS]
    if missing or extra:
        raise ValueError(
            f"状态机模板 state_machine.json 必须恰含键 {list(SCENARIOS)}"
            f"（文件：{path}）：缺少 {missing}，多余 {extra}"
        )
    stage_map: dict[str, str | None] = {}
    for scenario in SCENARIOS:
        value = data[scenario]
        if value is None:
            stage_map[scenario] = None
            continue
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"状态机模板 state_machine.json 的 {scenario!r} 必须是 null 或"
                f"非空信号定义路径，收到 {value!r}（文件：{path}）"
            )
        resolved = _resolve_project_path(value)
        if not resolved.is_file():
            raise ValueError(
                f"状态机模板 state_machine.json 的 {scenario!r} 指向的信号定义"
                f"文件不存在：{value!r}（解析路径 {resolved}）"
            )
        try:
            load_signal_spec(resolved)
        except OSError as exc:
            raise ValueError(
                f"状态机模板 state_machine.json 的 {scenario!r} 指向的信号定义"
                f"文件无法读取：{value!r}（{exc}）"
            ) from exc
        except ValueError as exc:
            raise ValueError(
                f"状态机模板 state_machine.json 的 {scenario!r} 指向的信号定义"
                f"未通过校验（{value!r}）：{exc}"
            ) from exc
        stage_map[scenario] = value
    return stage_map


def _write_csv_header(path: Path, columns: Sequence[str]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(list(columns))


def init_book(
    paper_root: str | Path,
    book_id: str,
    *,
    code: str,
    spec_path: str | Path,
    capital: float = 100000.0,
    status: str = "unvalidated",
    config_dir: str | Path = PROJECT_ROOT / "config",
    today: Any = None,
    risk_config: RiskConfig | str | Path | None = None,
) -> BookConfig:
    """创建新账本目录并写入初始文件，返回 ``BookConfig``。

    * ``book_id`` 须匹配 ``^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$``；
    * ``capital`` 须为有限正数；``status`` 仅 ``STATUSES``；
    * ``spec_path`` 相对路径按 ``PROJECT_ROOT`` 解析并 ``load_signal_spec``；
      ``spec.formula`` 非空时再 ``load_formula`` + ``validate_calibration``，
      取口径 ``index_code``（默认 ``sh000001``）并覆盖场景阈值
      ``breadth_up_threshold`` / ``limit_down_threshold``；
    * ``stage_map`` 读 ``<config_dir>/state_machine.json``，``promotion`` 读
      ``<config_dir>/promotion.json``，其余场景键读
      ``<config_dir>/scenario_rules.json``；
    * ``risk_config`` 可选（阶段 3）：``None`` = 不启用风控（旧行为不变）；
      ``RiskConfig`` 直接作为快照；``str`` / ``Path`` 按项目根解析为规则 JSON
      并 ``load_risk_config`` 校验后，把阈值快照写入 ``book.json["risk"]``；
      启用时初始 ``state.risk_level="insufficient"``（预热不足，首日收盘重评）；
    * 同名 ``book_id`` 已存在于任一状态目录或目标目录已存在 → ``ValueError``；
    * 创建 ``<paper_root>/<status>/<book_id>/``：``book.json``、``state.json``
      （``cash=capital``）、三个 CSV 空表头、空 ``events.jsonl``。
    """
    root = _require_paper_root(paper_root)
    _ensure_book_id(book_id)
    if not isinstance(status, str) or status not in STATUSES:
        raise ValueError(
            f"status 非法值 {status!r}；只允许 {' / '.join(STATUSES)}"
        )
    if not isinstance(code, str) or not code.strip():
        raise ValueError(f"code 必须是非空字符串，收到 {code!r}")
    if not isinstance(spec_path, (str, Path)) or str(spec_path).strip() == "":
        raise ValueError(f"spec_path 必须是非空路径，收到 {spec_path!r}")
    capital_value = _finite_number(capital, "capital")
    if capital_value <= 0.0:
        raise ValueError(f"capital 必须是有限正数，收到 {capital!r}")
    created_date = _today_iso(today)

    config_path = Path(config_dir)
    scenario_base = load_scenario_config(config_path / "scenario_rules.json")
    promotion = load_promotion_config(config_path / "promotion.json")
    stage_map = _load_stage_map_template(config_path / "state_machine.json")

    risk_value: RiskConfig | None
    if risk_config is None:
        risk_value = None
    elif isinstance(risk_config, RiskConfig):
        risk_value = risk_config
    elif isinstance(risk_config, (str, Path)):
        risk_path = _resolve_project_path(risk_config)
        risk_value = load_risk_config(risk_path)
    else:
        raise ValueError(
            "risk_config 必须是 RiskConfig、str/Path 或 None，"
            f"收到 {type(risk_config).__name__}"
        )

    spec_file = _resolve_project_path(spec_path)
    if not spec_file.is_file():
        raise ValueError(
            f"信号定义文件不存在：{str(spec_path)!r}（解析路径 {spec_file}）"
        )
    bull_stage = stage_map.get("bull")
    if bull_stage is not None:
        bull_resolved = _resolve_project_path(bull_stage)
        if spec_file.resolve() != bull_resolved.resolve():
            raise ValueError(
                f"--spec 与状态机模板 state_machine.json 的 stage_map['bull'] 不一致："
                f"--spec 解析为 {spec_file}，而 stage_map['bull']={bull_stage!r}"
                f"（解析路径 {bull_resolved}）；实际执行的是 stage_map 下的信号定义，"
                "请让 --spec 与 stage_map['bull'] 指向同一份信号定义，或修改 "
                "state_machine.json"
            )
    try:
        spec = load_signal_spec(spec_file)
    except OSError as exc:
        raise ValueError(
            f"信号定义文件无法读取：{str(spec_path)!r}（{exc}）"
        ) from exc

    if spec.formula is not None:
        formula_file = _resolve_project_path(spec.formula)
        if not formula_file.is_file():
            raise ValueError(
                f"formula 指向的公式文件不存在：{spec.formula!r}"
                f"（解析路径 {formula_file}）"
            )
        try:
            formula = load_formula(formula_file)
        except OSError as exc:
            raise ValueError(
                f"formula 指向的公式文件无法读取：{spec.formula!r}（{exc}）"
            ) from exc
        validate_calibration(formula.calibration)
        calibration = formula.calibration
        index_code = calibration.get("index_code", "sh000001")
        if not isinstance(index_code, str) or not index_code:
            raise ValueError(
                f"公式口径 index_code 非法：{index_code!r}（{formula_file}）"
            )
        scenario_config = ScenarioConfig(
            index_ma_window=scenario_base.index_ma_window,
            breadth_up_threshold=calibration["breadth_up_threshold"],
            limit_down_threshold=calibration["limit_down_threshold"],
            false_reversal_lookback_days=(
                scenario_base.false_reversal_lookback_days
            ),
        )
    else:
        index_code = "sh000001"
        scenario_config = scenario_base

    # 重复检查：跨三个状态目录任一已存在同名目录即拒绝
    for existing_status in STATUSES:
        existing = root / existing_status / book_id
        if existing.exists():
            raise ValueError(
                f"账本 {book_id!r} 已存在：{existing}"
                f"（状态目录 {existing_status}）；拒绝重复创建"
            )

    book = BookConfig(
        book_id=book_id,
        status=status,
        code=code,
        index_code=index_code,
        spec_path=str(spec_path),
        initial_capital=capital_value,
        stage_map=stage_map,
        scenario_config=scenario_config,
        promotion=promotion,
        created_date=created_date,
        risk=risk_value,
    )
    book_dir = root / status / book_id
    try:
        book_dir.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise ValueError(f"账本目录已存在：{book_dir}") from exc

    _save_book(book_dir, book)
    initial_risk_level = "insufficient" if risk_value is not None else None
    _save_state(
        book_dir,
        PaperState(cash=capital_value, risk_level=initial_risk_level),
    )
    _write_csv_header(book_dir / "equity.csv", EQUITY_COLUMNS)
    _write_csv_header(book_dir / "trades.csv", TRADE_COLUMNS)
    _write_csv_header(book_dir / "orders.csv", ORDER_COLUMNS)
    (book_dir / "events.jsonl").write_text("", encoding="utf-8", newline="\n")
    return book


# ------------------------------------------------------------- 账本每日运行


def _build_specs_for_book(
    book: BookConfig, state: PaperState
) -> dict[str, SignalSpec]:
    """加载账本可能用到的全部信号定义（stage_map 非空值 + owner_spec）。

    阶段 4 起不再加载 ``pending_order["spec_path"]``；非空 pending 状态在
    ``load_state`` / ``step_paper_day`` 的 ``_validate_state`` 中已显式拒绝。
    """
    paths: list[str] = []
    for value in book.stage_map.values():
        if value is not None and value not in paths:
            paths.append(value)
    if state.owner_spec is not None and state.owner_spec not in paths:
        paths.append(state.owner_spec)
    specs: dict[str, SignalSpec] = {}
    for path_str in paths:
        resolved = _resolve_project_path(path_str)
        if not resolved.is_file():
            raise ValueError(
                f"账本引用的信号定义文件不存在：{path_str!r}"
                f"（解析路径 {resolved}）"
            )
        try:
            specs[path_str] = load_signal_spec(resolved)
        except OSError as exc:
            raise ValueError(
                f"账本引用的信号定义文件无法读取：{path_str!r}（{exc}）"
            ) from exc
    return specs


def _build_stock_full(
    qfq: pd.DataFrame,
    *,
    code: str,
    ext_start_ts: pd.Timestamp,
    target_ts: pd.Timestamp,
) -> pd.DataFrame:
    """把前复权帧转为 ``step_paper_day`` 所需个股扩展帧（列名 open/high/low/close 等）。

    ``prev_close = close_qfq.shift(1)`` 在**完整抓取帧**（裁到
    ``[ext_start, target]`` 后、按日过滤到 ``<= d`` 之前）上一次算好，
    保证每个交易日的 ``prev_close`` 都来自其前一个交易日。
    """
    qfq_frame = qfq.copy()
    qfq_frame["date"] = _normalized_dates(qfq_frame["date"], "个股")
    for col in ("open_qfq", "high_qfq", "low_qfq", "close_qfq"):
        if col not in qfq_frame.columns:
            raise ValueError(f"个股 {code} 前复权数据缺少列：{col}")
    if "volume" not in qfq_frame.columns:
        raise ValueError(f"个股 {code} 数据缺少必需列：volume")
    mask = (qfq_frame["date"] >= ext_start_ts) & (qfq_frame["date"] <= target_ts)
    sub = (
        qfq_frame.loc[mask]
        .sort_values("date", kind="mergesort")
        .reset_index(drop=True)
    )
    if sub.empty:
        raise ValueError(
            f"个股 {code} 在 {ext_start_ts:%Y-%m-%d} ~ {target_ts:%Y-%m-%d} "
            "无可用日线数据"
        )

    close_qfq = sub["close_qfq"].astype("float64")
    prev_close = close_qfq.shift(1)

    from .main import _infer_board  # 只读复用私有助手；延迟导入避免拖慢纯内核

    inferred_board = _infer_board(str(code).replace(".", ""))
    if "is_st" in sub.columns:
        st_flags = [bool(flag) if pd.notna(flag) else False for flag in sub["is_st"]]
    else:
        st_flags = [False] * len(sub)
    boards = ["ST" if flag else inferred_board for flag in st_flags]

    volume_raw = sub["volume"]
    if pd.api.types.is_bool_dtype(volume_raw.dtype):
        raise ValueError(f"个股 {code} 的 volume 列不能是布尔值")
    try:
        volume = pd.to_numeric(volume_raw, errors="raise").astype("float64")
    except (ValueError, TypeError) as exc:
        raise ValueError(f"个股 {code} 的 volume 列必须是数值：{exc}") from exc

    return pd.DataFrame({
        "date": sub["date"],
        "open": sub["open_qfq"].astype("float64"),
        "high": sub["high_qfq"].astype("float64"),
        "low": sub["low_qfq"].astype("float64"),
        "close": close_qfq,
        "volume": volume,
        "prev_close": prev_close,
        "board": boards,
    })


def _build_index_range(
    raw_index: pd.DataFrame,
    *,
    index_code: str,
    ext_start_ts: pd.Timestamp,
    target_ts: pd.Timestamp,
) -> pd.DataFrame:
    """把指数原始帧转为 ``date, market_close`` 并裁剪到请求区间（升序）。"""
    for col in ("date", "close"):
        if col not in raw_index.columns:
            raise ValueError(f"指数 {index_code} 数据缺少必需列：{col}")
    dates = _normalized_dates(raw_index["date"], f"指数 {index_code}")
    close_raw = raw_index["close"]
    if pd.api.types.is_bool_dtype(close_raw.dtype):
        raise ValueError(f"指数 {index_code} 的 close 列不能是布尔值")
    try:
        close = pd.to_numeric(close_raw, errors="raise").astype("float64")
    except (ValueError, TypeError) as exc:
        raise ValueError(
            f"指数 {index_code} 的 close 列必须是数值：{exc}"
        ) from exc
    frame = pd.DataFrame({
        "date": dates.to_numpy(dtype="datetime64[ns]"),
        "market_close": close.to_numpy(dtype="float64"),
    })
    mask = (frame["date"] >= ext_start_ts) & (frame["date"] <= target_ts)
    return (
        frame.loc[mask]
        .sort_values("date", kind="mergesort")
        .reset_index(drop=True)
    )


def _risk_result_fields(book: BookConfig, state: PaperState) -> dict[str, Any]:
    """run/noop 返回值的可选风控摘要（仅启用风控时追加；旧返回键不变）。"""
    if book.risk is None:
        return {}
    return {
        "risk_enabled": True,
        "risk_level": state.risk_level,
        "risk_target_shares": (
            int(state.risk_target_shares)
            if state.risk_target_shares is not None
            else None
        ),
        "risk_calm_days": int(state.risk_calm_days or 0),
    }


def _noop_result(
    book: BookConfig,
    state: PaperState,
    *,
    target_covered: bool,
    requested_date: str,
    data_end: str,
) -> dict[str, Any]:
    result = {
        "noop": True,
        "book_id": book.book_id,
        "dates": [],
        "last_run_date": book.last_run_date,
        "scenario": state.scenario,
        "stage": None,
        "equity": None,
        "cash": float(state.cash),
        "shares": int(state.shares),
        "trades": [],
        "orders": [],
        "events_count": 0,
        # 9 键结果兼容字段：新运行恒为 None（不再有次日委托）
        "pending_order": None,
        "target_covered": target_covered,
        "requested_date": requested_date,
        "data_end": data_end,
    }
    result.update(_risk_result_fields(book, state))
    return result


def _safe_today_iso(today: Any) -> str:
    """尽力把 ``today`` 规范化为 ``YYYY-MM-DD``；无法解析时退回本机今天。"""
    try:
        return _today_iso(today)
    except (ValueError, TypeError, OSError):
        return dt.date.today().strftime("%Y-%m-%d")


def _check_book_consistency(book_dir: Path, book: BookConfig) -> None:
    """启动一致性自检：``book.last_run_date / trading_days`` 与 ``equity.csv`` 必须吻合。

    任何不一致都视为"上次写入中断"的账本损坏 → ``ValueError``（消息含
    "账本不一致（可能上次写入中断），需人工核对"），不取数、不改任何台账。
    """
    prefix = "账本不一致（可能上次写入中断），需人工核对"
    path = book_dir / "equity.csv"
    equity_df = _read_book_csv(path, EQUITY_COLUMNS, "equity.csv")
    row_count = len(equity_df)
    if book.last_run_date is None:
        if row_count != 0:
            raise ValueError(
                f"{prefix}：book.last_run_date 为空但 equity.csv 已有 {row_count} 行"
                f"（{path}）"
            )
        return
    if row_count == 0:
        raise ValueError(
            f"{prefix}：book.last_run_date={book.last_run_date} 但 equity.csv 为空"
            f"（{path}）"
        )
    try:
        dates = _normalized_dates(equity_df["date"], "equity.csv")
    except ValueError as exc:
        raise ValueError(f"{prefix}：equity.csv 的 date 列非法（{path}）：{exc}") from exc
    last_date = f"{dates.iloc[-1]:%Y-%m-%d}"
    if last_date != book.last_run_date:
        raise ValueError(
            f"{prefix}：equity.csv 末行日期 {last_date} 与 book.last_run_date "
            f"{book.last_run_date} 不一致（{path}）"
        )
    if row_count != int(book.trading_days):
        raise ValueError(
            f"{prefix}：equity.csv 行数 {row_count} 与 book.trading_days "
            f"{book.trading_days} 不一致（{path}）"
        )


def _check_qfq_anchor(book: BookConfig, qfq: pd.DataFrame) -> None:
    """前复权基准漂移守卫：锚定日的前复权收盘价不得相对账本记录发生变化。

    ``book.qfq_anchor`` 为 None（新账本/旧账本）时跳过；否则在 ``qfq`` 帧中
    查找锚定日行：缺行 → ``ValueError`` 点名；收盘价偏离
    ``abs(now - anchor) > 1e-6 * max(1.0, abs(anchor))`` → ``ValueError``
    （消息含"前复权基准变动/疑似除权除息，需人工处理"）。
    """
    anchor = book.qfq_anchor
    if anchor is None:
        return
    anchor_date = str(anchor["date"])
    anchor_close = float(anchor["close_qfq"])
    if "date" not in qfq.columns or "close_qfq" not in qfq.columns:
        raise ValueError(
            f"前复权基准核对失败：个股 {book.code} 前复权帧缺少 date/close_qfq 列，"
            f"无法核对锚定日 {anchor_date}"
        )
    qfq_dates = _normalized_dates(qfq["date"], "个股前复权").to_numpy()
    anchor_ts = _parse_cli_date(anchor_date, "book.qfq_anchor.date")
    mask = qfq_dates == anchor_ts.to_datetime64()
    matched = qfq.loc[mask]
    if len(matched) == 0:
        raise ValueError(
            f"前复权基准核对失败：锚定日 {anchor_date} 在个股 {book.code} 当前前复权"
            f"数据中缺失（数据区间 {qfq_dates[0] if len(qfq_dates) else '空'} ~ "
            f"{qfq_dates[-1] if len(qfq_dates) else '空'}）；"
            "前复权基准变动/疑似除权除息，需人工处理"
        )
    if len(matched) > 1:
        raise ValueError(
            f"前复权基准核对失败：锚定日 {anchor_date} 在个股 {book.code} 前复权"
            f"数据中存在 {len(matched)} 行重复（前复权基准变动/疑似除权除息，需人工处理）"
        )
    raw_close = matched["close_qfq"].iloc[0]
    if _is_missing(raw_close):
        raise ValueError(
            f"前复权基准核对失败：锚定日 {anchor_date} 的前复权收盘价缺失"
            f"（前复权基准变动/疑似除权除息，需人工处理）"
        )
    now_close = float(raw_close)
    tolerance = 1e-6 * max(1.0, abs(anchor_close))
    if not math.isfinite(now_close) or abs(now_close - anchor_close) > tolerance:
        raise ValueError(
            f"前复权基准变动/疑似除权除息，需人工处理：个股 {book.code} 锚定日 "
            f"{anchor_date} 的前复权收盘价由 {anchor_close!r} 变为 {now_close!r}"
            f"（容差 {tolerance:.6g}）；请核对是否发生除权除息或数据源复权口径变化，"
            "确认后人工处理账本（不要手改账本文件）"
        )


def run_book(
    paper_root: str | Path,
    book_id: str,
    *,
    date: Any = None,
    data_source: str = "auto",
    refresh: bool = False,
    cache_dir: str | Path | None = None,
    breadth_history: str | Path | None = None,
    breadth_online: str | Path | None = None,
    today: Any = None,
    fetch: Any = None,
) -> dict[str, Any]:
    """运行账本至目标交易日（幂等 + 自动补跑；失败不落盘，但硬失败记 error 事件）。

    口径要点：

    * 执行期间在账本目录持有 ``.lock`` 排他锁（锁冲突不取数、不写任何文件，
      也不写 error 事件）；
    * 启动时（取数前）校验账本一致性（``book.last_run_date / trading_days`` 与
      ``equity.csv`` 必须吻合，否则"账本不一致（可能上次写入中断），需人工核对"）；
    * 显式 ``--date`` 的倒退校验在取数前立即拒绝；
    * 拿到个股前复权帧后核对 ``book.qfq_anchor``，锚定日前复权收盘价漂移
      （疑似除权除息）→ 抛 ``ValueError``，不写任何行；
    * 定位并加载账本之后的任何 ``ValueError`` / ``OSError``（含取数/覆盖/广度/
      校验/step/写盘/一致性/倒退休/前复权漂移）在抛出前向 ``events.jsonl``
      追加恰好一条 ``{"date", "type": "error", "stage": "run", "message"}``。
    """
    root = _require_paper_root(paper_root)
    if data_source not in SOURCE_CHOICES:
        raise ValueError(
            f"未知数据源：{data_source!r}（可选：{' / '.join(SOURCE_CHOICES)}）"
        )
    if data_source == "cache" and refresh:
        raise ValueError(
            "--refresh 不能与 --data-source cache 同时使用：仅读缓存无法强制刷新"
        )

    book_dir, dir_status = find_book(root, book_id)
    # 排他锁：锁冲突（ValueError）不向 events.jsonl 写 error 事件，也不取数不改文件
    lock_path = _acquire_book_lock(book_dir)
    try:
        book = load_book(book_dir)
        if book.status != dir_status:
            raise ValueError(
                f"账本目录与 book.json 状态不一致：目录 {dir_status}，"
                f"book.json {book.status}（{book_dir}）"
            )
        if book.status == "pending_live":
            raise ValueError("待实盘账本不运行")
        if book.promoted_at is not None:
            raise ValueError(
                f"账本 {book.book_id!r} 已晋级冻结（promoted_at={book.promoted_at}），"
                "不可再运行"
            )
        state = load_state(book_dir)

        error_date = _safe_today_iso(today)
        try:

            explicit_date = date is not None
            target_ts = (
                _parse_cli_date(date, "date")
                if explicit_date
                else _parse_cli_date(
                    dt.date.today() if today is None else today, "today"
                )
            )
            target_iso = f"{target_ts:%Y-%m-%d}"
            error_date = target_iso

            # ---- 不允许倒退：显式 date 在取数前立即拒绝（不先 fetch）----
            last = book.last_run_date
            last_ts = _parse_cli_date(last, "last_run_date") if last is not None else None
            if explicit_date and last_ts is not None and target_ts < last_ts:
                raise ValueError(
                    f"不允许倒退重跑：请求目标 {target_ts:%Y-%m-%d} 早于账本"
                    f"上次运行日 {last}"
                )

            # ---- 启动一致性自检（加载 book/state 后、取数前）----
            _check_book_consistency(book_dir, book)

            # ---- 信号定义与预热 ----
            specs = _build_specs_for_book(book, state)
            required = max(
                (required_lookback(spec) for spec in specs.values()), default=0
            )
            scenario_warmup = (
                book.scenario_config.index_ma_window
                + book.scenario_config.false_reversal_lookback_days
                + 5
            )
            required_total = max(required, scenario_warmup)
            # 启用风控时：除原有 120 自然日窗口外，再按风险规则需要的最大指标窗口
            # （warmup_days/60/21/6/ma_window）留足历史（60 行默认 → 116 天 < 120 天，
            # 默认风控配置的取数范围与旧账本完全相同；自定义更长预热才会扩窗）。
            risk_span_days = 0
            if book.risk is not None:
                risk_min_rows = max(
                    book.risk.warmup_days,
                    60,
                    21,
                    6,
                    book.risk.ma_window,
                )
                risk_span_days = int(math.ceil(risk_min_rows * 1.7)) + 14
            ext_start_ts = _ns_ts(
                target_ts
                - pd.Timedelta(
                    days=max(120, required_total * 2 + 10, risk_span_days)
                )
            )
            ext_start_iso = f"{ext_start_ts:%Y-%m-%d}"

            fetch_fn = fetch if fetch is not None else fetch_daily

            # ---- 个股日线 → 前复权 → 覆盖校验 ----
            # cache_dir 原样透传（None = 不读写缓存，由 sources.fetch_daily 决定默认行为）
            raw_stock = fetch_fn(
                book.code,
                ext_start_iso,
                target_iso,
                asset="auto",
                source=data_source,
                cache_dir=cache_dir,
                refresh=refresh,
                validate=False,
            )
            if not isinstance(raw_stock, pd.DataFrame):
                raise ValueError(
                    f"个股 {book.code} 抓取结果必须是 pandas DataFrame，"
                    f"收到 {type(raw_stock).__name__}"
                )
            if raw_stock.empty:
                raise ValueError(
                    f"数据尚未覆盖到请求日期 {target_iso}：个股 {book.code} 抓取结果为空"
                    f"（请求 {ext_start_iso} ~ {target_iso}）"
                )
            try:
                qfq = build_qfq_prices(raw_stock)
            except ValueError as exc:
                raise ValueError(
                    f"个股 {book.code} 前复权价格构造失败"
                    f"（请求 {ext_start_iso} ~ {target_iso}）：{exc}"
                ) from exc
            try:
                validate_coverage(raw_stock, ext_start_iso, target_iso)
            except ValueError as exc:
                raise ValueError(
                    f"个股 {book.code} 数据未覆盖预热与请求区间"
                    f"（请求 {ext_start_iso} ~ {target_iso}）：{exc}"
                ) from exc

            # ---- 前复权基准漂移守卫（构造任何 DayData/写盘前）----
            _check_qfq_anchor(book, qfq)

            # ---- 指数日线 → 覆盖校验（失败点名指数代码与区间）----
            raw_index = fetch_fn(
                book.index_code,
                ext_start_iso,
                target_iso,
                asset="index",
                source=data_source,
                cache_dir=cache_dir,
                refresh=refresh,
                validate=False,
            )
            if not isinstance(raw_index, pd.DataFrame):
                raise ValueError(
                    f"指数 {book.index_code} 抓取结果必须是 pandas DataFrame，"
                    f"收到 {type(raw_index).__name__}"
                )
            try:
                validate_coverage(raw_index, ext_start_iso, target_iso)
            except ValueError as exc:
                raise ValueError(
                    f"指数 {book.index_code} 数据未覆盖预热与请求区间"
                    f"（请求 {ext_start_iso} ~ {target_iso}）：{exc}"
                ) from exc

            # ---- 广度：历史 + 在线合并 ----
            bh = (
                Path(breadth_history)
                if breadth_history is not None
                else DEFAULT_BREADTH_HISTORY
            )
            bo = (
                Path(breadth_online)
                if breadth_online is not None
                else DEFAULT_BREADTH_ONLINE
            )
            breadth = load_combined_breadth(bh, bo)
            for col in BREADTH_COLUMNS:
                if col not in breadth.columns:
                    raise ValueError(f"广度数据缺少必需列：{col}（历史 {bh}；在线 {bo}）")
            breadth_dates = _normalized_dates(breadth["date"], "breadth")

            # ---- 组装区间帧 ----
            idx_range = _build_index_range(
                raw_index,
                index_code=book.index_code,
                ext_start_ts=ext_start_ts,
                target_ts=target_ts,
            )
            if idx_range.empty:
                raise ValueError(
                    f"数据尚未覆盖到请求日期 {target_iso}：指数 {book.index_code} 在 "
                    f"{ext_start_iso} ~ {target_iso} 内无可用日线"
                )

            # 指数在 [ext_start, target] 的每个交易日都必须在广度表有行（硬失败）
            breadth_date_set = set(breadth_dates.tolist())
            missing_breadth = [
                day for day in idx_range["date"].tolist() if day not in breadth_date_set
            ]
            if missing_breadth:
                first_missing = pd.Timestamp(missing_breadth[0])
                raise ValueError(
                    f"广度数据缺少交易日 {first_missing:%Y-%m-%d} 的数据"
                    f"（指数 {book.index_code} 在 {ext_start_iso} ~ {target_iso} 内的"
                    "每个交易日都必须有广度记录；请补录历史或在线广度后重跑）"
                )

            stock_full = _build_stock_full(
                qfq,
                code=book.code,
                ext_start_ts=ext_start_ts,
                target_ts=target_ts,
            )

            # ---- 共同交易日 / 有效目标日 ----
            stock_dates = set(stock_full["date"].tolist())
            index_dates = set(idx_range["date"].tolist())
            trading_dates = sorted(stock_dates & index_dates)
            if not trading_dates:
                raise ValueError(
                    f"数据尚未覆盖到请求日期 {target_iso}：个股 {book.code} 与指数 "
                    f"{book.index_code} 在 {ext_start_iso} ~ {target_iso} 内无共同交易日"
                )
            candidate_end = pd.Timestamp(trading_dates[-1])
            target_covered = True
            if explicit_date:
                if target_ts > candidate_end:
                    raise ValueError(
                        f"数据尚未覆盖到请求日期 {target_iso}"
                        f"（最新共同交易日 {candidate_end:%Y-%m-%d}）"
                    )
                effective_target = target_ts
            else:
                # 默认日期回落到最新共同交易日：保留可用数据继续运行，但显式标记未覆盖
                # 请求目标日（target_covered=False），由调用方/CLI 输出告警，不静默成功。
                effective_target = _ns_ts(candidate_end)
                target_covered = not (target_ts > candidate_end)
            requested_iso = target_iso
            data_end_iso = f"{candidate_end:%Y-%m-%d}"

            # ---- 待运行日期 ----
            if last_ts is not None and effective_target < last_ts:
                raise ValueError(
                    f"不允许倒退重跑：请求目标 {effective_target:%Y-%m-%d} 早于账本"
                    f"上次运行日 {last}"
                )
            if last_ts is None:
                # 新账本首次运行只运行 <= 目标的最近一个共同交易日（预热历史不计入账本）
                eligible = [day for day in trading_dates if day <= effective_target]
                dates_to_run = [eligible[-1]] if eligible else []
            else:
                dates_to_run = [
                    day
                    for day in trading_dates
                    if day > last_ts and day <= effective_target
                ]
            if not dates_to_run:
                return _noop_result(
                    book,
                    state,
                    target_covered=target_covered,
                    requested_date=requested_iso,
                    data_end=data_end_iso,
                )
            if len(dates_to_run) > _MAX_CATCH_UP_DAYS:
                raise ValueError(
                    f"缺失 {len(dates_to_run)} 个交易日，超过单次补跑上限 "
                    f"{_MAX_CATCH_UP_DAYS} 天"
                )

            # ---- 广度基础帧（保留原列，裁剪在逐日循环内完成）----
            breadth_keep = [
                col
                for col in ("date", "up_count", "limit_down_count", "total")
                if col in breadth.columns
            ]
            breadth_base = breadth.loc[:, breadth_keep].copy()
            breadth_base["date"] = breadth_dates.to_numpy(dtype="datetime64[ns]")
            breadth_base = (
                breadth_base.sort_values("date", kind="mergesort").reset_index(drop=True)
            )

            # ---- 逐日推进 ----
            all_trades: list[dict[str, Any]] = []
            all_orders: list[dict[str, Any]] = []
            events_count = 0
            last_equity_row: dict[str, Any] | None = None

            for day_value in dates_to_run:
                day_ts = _ns_ts(pd.Timestamp(day_value))
                day_iso = f"{day_ts:%Y-%m-%d}"

                stock_day = stock_full.loc[
                    stock_full["date"] <= day_ts
                ].reset_index(drop=True)
                index_day = idx_range.loc[
                    idx_range["date"] <= day_ts
                ].reset_index(drop=True)
                breadth_day = breadth_base.loc[
                    (breadth_base["date"] >= ext_start_ts)
                    & (breadth_base["date"] <= day_ts)
                ].reset_index(drop=True)

                today_close_qfq = float(stock_day["close"].iloc[-1])

                day = DayData(
                    trade_date=day_ts,
                    stock=stock_day,
                    index=index_day,
                    breadth=breadth_day,
                )
                output = step_paper_day(book, state, day, specs)

                # 写盘前完成全部校验与序列化：任何失败都不留半截行
                equity_row = output.equity_row
                _validate_equity_row(equity_row, day_iso)
                for trade_row in output.trades:
                    _validate_trade_row(trade_row, day_iso)
                for order_row in output.orders:
                    _validate_order_row(order_row, day_iso)
                event_lines = _serialize_events(output.events, day_iso)

                new_state = output.state
                new_book = replace(
                    book,
                    last_run_date=day_iso,
                    trading_days=book.trading_days + 1,
                    qfq_anchor={"date": day_iso, "close_qfq": today_close_qfq},
                )

                _append_csv_rows(
                    book_dir / "equity.csv", EQUITY_COLUMNS, [equity_row], day_iso=day_iso
                )
                _append_csv_rows(
                    book_dir / "trades.csv", TRADE_COLUMNS, output.trades, day_iso=day_iso
                )
                _append_csv_rows(
                    book_dir / "orders.csv", ORDER_COLUMNS, output.orders, day_iso=day_iso
                )
                _append_event_lines(book_dir / "events.jsonl", event_lines)
                _save_state(book_dir, new_state)
                _save_book(book_dir, new_book)

                state = new_state
                book = new_book
                all_trades.extend(output.trades)
                all_orders.extend(output.orders)
                events_count += len(event_lines)
                last_equity_row = equity_row

            assert last_equity_row is not None
            result: dict[str, Any] = {
                "noop": False,
                "book_id": book.book_id,
                "dates": [f"{_ns_ts(pd.Timestamp(day)):%Y-%m-%d}" for day in dates_to_run],
                "scenario": state.scenario,
                "stage": last_equity_row.get("stage") or None,
                "equity": float(last_equity_row["equity"]),
                "cash": float(state.cash),
                "shares": int(state.shares),
                "trades": all_trades,
                "orders": all_orders,
                "events_count": events_count,
                # 9 键结果兼容字段：新运行恒为 None（不再有次日委托）
                "pending_order": None,
                "target_covered": target_covered,
                "requested_date": requested_iso,
                "data_end": data_end_iso,
            }
            result.update(_risk_result_fields(book, state))
            return result
        except (ValueError, OSError) as exc:
            _append_run_error_event(book_dir, error_date, exc)
            raise
    finally:
        _release_book_lock(lock_path)


# ------------------------------------------------------------- 账本状态查询


def _equity_last_row(df: pd.DataFrame) -> dict[str, Any]:
    row = df.iloc[-1]
    stage_raw = row["stage"]
    return {
        "date": str(row["date"]),
        "cash": float(row["cash"]),
        "market_value": float(row["market_value"]),
        "equity": float(row["equity"]),
        "index_close": float(row["index_close"]),
        "scenario": str(row["scenario"]),
        "stage": "" if pd.isna(stage_raw) else str(stage_raw),
    }


def status_book(paper_root: str | Path, book_id: str) -> dict[str, Any]:
    """返回账本当前状态、最新权益、晋级评估与最近事件（展示安全、严格 JSON）。

    返回结构：

    * ``book`` / ``state`` / ``last_equity`` / ``events_tail``；
    * ``unhandled_errors``：最后一个 ``error_ack`` 之后仍存在的 ``error`` 事件列表
      （未处理错误事件）；
    * ``promotion``：``evaluate_promotion`` 的 6 项数值检查结果，追加第 7 项
      ``{"key": "no_unhandled_errors", "label": "无未处理错误事件",
      "passed": not unhandled, "actual": len(unhandled), "threshold": 0}``；
      ``passed`` = 6 项数值全过 **且** 无未处理错误；``numeric_passed`` 保留原
      6 项数值结论；有未处理错误时 ``failures`` 追加一条提示（执行 ack-error）。
      无净值记录时 ``promotion`` 仍为 ``None``、``note="尚无净值记录"``，
      ``unhandled_errors`` 照常返回。

    返回结构中 ``inf`` 指标（如零回撤且正收益时的 ``annual_over_drawdown``）会被
    净化为字符串 ``"inf"`` / ``"-inf"``，``NaN`` 净化为 ``None``，以便 CLI 展示
    与 ``json.dumps(..., allow_nan=False)`` 安全序列化。
    """
    root = _require_paper_root(paper_root)
    book_dir, dir_status = find_book(root, book_id)
    book = load_book(book_dir)
    if book.status != dir_status:
        raise ValueError(
            f"账本目录与 book.json 状态不一致：目录 {dir_status}，"
            f"book.json {book.status}（{book_dir}）"
        )
    state = load_state(book_dir)
    equity_df = _read_book_csv(book_dir / "equity.csv", EQUITY_COLUMNS, "equity.csv")
    trades_df = _read_book_csv(book_dir / "trades.csv", TRADE_COLUMNS, "trades.csv")
    events = _read_events(book_dir)
    unhandled = unhandled_error_events(events)

    last_equity: dict[str, Any] | None
    promotion: dict[str, Any] | None
    note: str | None
    if len(equity_df) == 0:
        last_equity = None
        promotion = None
        note = "尚无净值记录"
    else:
        try:
            evaluation = evaluate_promotion(
                equity_df, trades_df, book.initial_capital, book.promotion
            )
        except ValueError as exc:
            raise ValueError(f"账本 {book_id!r} 晋级评估失败：{exc}") from exc
        last_equity = _sanitize_for_display(_equity_last_row(equity_df))
        numeric_passed = bool(evaluation["passed"])
        checks = list(evaluation["checks"])
        checks.append({
            "key": "no_unhandled_errors",
            "label": "无未处理错误事件",
            "passed": not unhandled,
            "actual": len(unhandled),
            "threshold": 0,
        })
        failures = list(evaluation["failures"])
        if unhandled:
            detail = "；".join(
                f"{event.get('date', '?')}：{event.get('message', '')}"
                for event in unhandled
            )
            failures.append(
                f"存在未处理错误事件，请排查后执行 ack-error"
                f"（{len(unhandled)} 条：{detail}）"
            )
        promotion = _sanitize_for_display({
            "passed": bool(numeric_passed and not unhandled),
            "numeric_passed": numeric_passed,
            "checks": checks,
            "metrics": evaluation["metrics"],
            "failures": failures,
        })
        note = None

    return {
        "book": _sanitize_for_display(_book_payload(book)),
        "state": _sanitize_for_display(_state_payload(state)),
        "last_equity": last_equity,
        "promotion": promotion,
        "unhandled_errors": _sanitize_for_display(unhandled),
        "events_tail": events[-_EVENTS_TAIL:],
        "note": note,
    }


# ------------------------------------------------------------- 晋级（复制快照 + 冻结）


def promote_book(
    paper_root: str | Path,
    book_id: str,
    *,
    to: str,
    confirm: bool = False,
    today: Any = None,
) -> dict[str, Any]:
    """人工确认晋级：复制快照到目标状态目录，并冻结原账本。

    * ``to`` 仅 ``validated`` / ``pending_live``；``confirm`` 必须为 ``True``；
    * 仅允许 ``unvalidated -> validated``、``validated -> pending_live``；
    * 晋级前读取并校验 ``state.json``（与 ``run`` / ``status`` 同口径）：非空旧
      ``pending_order`` 显式 ``ValueError``（提示旧次日开盘委托已取消、请按新规则
      新建账本）；同时校验 ``book.last_run_date / trading_days`` 与 ``equity.csv``
      一致。以上校验失败均发生在读取指标、复制快照、冻结原账本之前；
    * **每一次晋级**（``to == "validated"`` 与 ``to == "pending_live"`` 均适用）：
      必须先 ``evaluate_promotion(...)`` 且 ``passed`` 为真（无净值记录同样拒绝），
      并拒绝存在**未处理错误事件**（``unhandled_error_events``：最后一个
      ``error_ack`` 之后仍存在的 ``type == "error"`` 事件）；失败消息列出未处理
      错误的 date/message 并提示执行 ``ack-error``；
    * 整个晋级期间在账本目录持有 ``.lock`` 排他锁（锁冲突直接报错、不复制）；
    * ``shutil.copytree`` 复制到 ``<paper_root>/<to>/<book_id>``（已存在报错；
      复制时忽略 ``.lock``）；复制体 ``status=to``、``promoted_at=None``，
      events.jsonl 追加 ``{"type": "promoted", "from": ..., "to": ..., "metrics": ...}``；
    * 原目录 ``book.json`` 写入 ``promoted_at=today``（冻结，原 status/路径不变）。
    """
    if to not in _PROMOTE_TARGETS:
        raise ValueError(
            f"--to 只允许 {' / '.join(_PROMOTE_TARGETS)}，收到 {to!r}"
        )
    if confirm is not True:
        raise ValueError("需要 --confirm 人工确认")
    root = _require_paper_root(paper_root)
    today_str = _today_iso(today)

    book_dir, dir_status = find_book(root, book_id)
    lock_path = _acquire_book_lock(book_dir)
    try:
        book = load_book(book_dir)
        if book.status != dir_status:
            raise ValueError(
                f"账本目录与 book.json 状态不一致：目录 {dir_status}，"
                f"book.json {book.status}（{book_dir}）"
            )
        if book.promoted_at is not None:
            raise ValueError(
                f"账本 {book_id!r} 已晋级冻结（promoted_at={book.promoted_at}），"
                "不可重复晋级"
            )
        expected_to = _PROMOTE_TRANSITIONS.get(book.status)
        if expected_to is None or expected_to != to:
            raise ValueError(
                f"不允许的状态迁移：{book.status} -> {to}"
                "（只允许 unvalidated -> validated 或 validated -> pending_live）"
            )
        dst = root / to / book_id
        if dst.exists():
            raise ValueError(f"目标账本目录已存在，拒绝覆盖：{dst}")

        # 阶段 4：晋级前必须与 run/status 同口径校验 state（含 pending_order 必须为
        # None，旧版非空 pending 显式拒绝）与账本一致性；失败在评估/复制/冻结之前。
        load_state(book_dir)
        _check_book_consistency(book_dir, book)

        equity_df = _read_book_csv(book_dir / "equity.csv", EQUITY_COLUMNS, "equity.csv")
        trades_df = _read_book_csv(book_dir / "trades.csv", TRADE_COLUMNS, "trades.csv")
        metrics: dict[str, Any] | None = None
        failures: list[str] = []
        # 所有晋级目标（validated / pending_live）一律重新过门槛：validated 账本仍可
        # 继续运行，可能后续回撤超限、年化落后基准或出现未处理错误事件。
        if len(equity_df) == 0:
            failures.append("尚无净值记录")
        else:
            try:
                evaluation = evaluate_promotion(
                    equity_df, trades_df, book.initial_capital, book.promotion
                )
            except ValueError as exc:
                raise ValueError(f"账本 {book_id!r} 晋级评估失败：{exc}") from exc
            metrics = _sanitize_for_display(evaluation["metrics"])
            if not evaluation["passed"]:
                failures.extend(evaluation["failures"])
        events = _read_events(book_dir)
        unhandled = unhandled_error_events(events)
        if unhandled:
            detail = "；".join(
                f"{event.get('date', '?')} {event.get('message', '')}"
                for event in unhandled
            )
            failures.append(
                f"存在未处理错误事件（{len(unhandled)} 条，请排查后执行 ack-error "
                f"确认）：{detail}"
            )
        if failures:
            raise ValueError("晋级条件未满足：" + "；".join(failures))

        # 复制快照 -> 写复制体 book.json（status=to, promoted_at=None）-> 追加 promoted 事件
        # 复制时忽略本进程持有的 .lock，避免复制体残留锁文件。
        try:
            shutil.copytree(
                book_dir, dst, ignore=shutil.ignore_patterns(_LOCK_FILE_NAME)
            )
        except OSError as exc:
            raise ValueError(f"复制账本快照失败：{book_dir} -> {dst}：{exc}") from exc
        copy_book = replace(book, status=to, promoted_at=None)
        _save_book(dst, copy_book)
        promoted_event = {
            "date": today_str,
            "type": "promoted",
            "from": book.status,
            "to": to,
            "metrics": metrics,
        }
        _append_event_lines(
            dst / "events.jsonl", _serialize_events([promoted_event], today_str)
        )
        # 冻结原账本（保留原 status 与目录路径）
        _save_book(book_dir, replace(book, promoted_at=today_str))

        return {
            "book_id": book.book_id,
            "from": book.status,
            "to": to,
            "dst": str(dst),
            "metrics": metrics,
        }
    finally:
        _release_book_lock(lock_path)


# ------------------------------------------------------------- 错误事件确认


def ack_error(
    paper_root: str | Path,
    book_id: str,
    *,
    today: Any = None,
) -> dict[str, Any]:
    """确认（ack）账本当前全部未处理错误事件，使其不再阻塞晋级。

    * 在账本目录持有 ``.lock`` 排他锁（锁冲突直接报错，不写任何事件）；
    * 若存在未处理错误事件（最后一个 ``error_ack`` 之后的 ``error``），向
      ``events.jsonl`` 追加**一条** ``{"date": today, "type": "error_ack"}``；
    * 若本就没有未处理错误事件：不追加任何事件（``acked = 0``），幂等返回。
    """
    root = _require_paper_root(paper_root)
    today_str = _today_iso(today)
    book_dir, dir_status = find_book(root, book_id)
    lock_path = _acquire_book_lock(book_dir)
    try:
        book = load_book(book_dir)
        if book.status != dir_status:
            raise ValueError(
                f"账本目录与 book.json 状态不一致：目录 {dir_status}，"
                f"book.json {book.status}（{book_dir}）"
            )
        events = _read_events(book_dir)
        unhandled = unhandled_error_events(events)
        if unhandled:
            ack_event = {"date": today_str, "type": "error_ack"}
            _append_event_lines(
                book_dir / "events.jsonl",
                _serialize_events([ack_event], today_str),
            )
        return {
            "book_id": book.book_id,
            "date": today_str,
            "acked": len(unhandled),
            "acked_errors": _sanitize_for_display(unhandled),
        }
    finally:
        _release_book_lock(lock_path)


# ------------------------------------------------------------- 命令行


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bubble.paper",
        description=(
            "纸面账本：建账（init）/ 每日运行（run）/ 状态（status）/ "
            "晋级（promote）/ 确认错误事件（ack-error）"
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="创建新账本（固定 unvalidated，晋级须走 promote）")
    p_init.add_argument("--book", required=True, help="账本 ID（字母/数字开头，1~64 字符）")
    p_init.add_argument("--code", required=True, help="证券代码，如 sh600031")
    p_init.add_argument(
        "--spec", required=True, help="信号定义 JSON 路径（相对路径按项目根目录解析）"
    )
    p_init.add_argument(
        "--capital", type=float, default=100000.0, help="初始资金，默认 100000"
    )
    p_init.add_argument(
        "--risk-config",
        default=None,
        help=(
            "可选：启用风控层的规则 JSON 路径（如 config/risk_rules.json）；"
            "省略=不启用风控（旧账本行为）"
        ),
    )
    p_init.add_argument(
        "--paper-root",
        default=str(PAPER_ROOT),
        help=f"账本根目录，默认 {PAPER_ROOT}",
    )

    p_run = sub.add_parser("run", help="运行账本至指定交易日（默认今天；幂等 + 补跑）")
    p_run.add_argument("--book", required=True, help="账本 ID")
    p_run.add_argument(
        "--date",
        default=None,
        help="目标交易日（YYYYMMDD 或 YYYY-MM-DD；省略=今天）",
    )
    p_run.add_argument(
        "--data-source",
        choices=list(SOURCE_CHOICES),
        default="auto",
        help="数据源：auto / baostock / akshare / cache（cache 只读缓存，不能与 --refresh 同用）",
    )
    p_run.add_argument(
        "--refresh",
        action="store_true",
        help="跳过读缓存强制重抓并覆盖写（不能与 --data-source cache 同用）",
    )
    p_run.add_argument(
        "--cache-dir",
        default=str(DEFAULT_CACHE_DIR),
        help=f"缓存目录，默认 {DEFAULT_CACHE_DIR}",
    )
    p_run.add_argument(
        "--breadth-history",
        default=str(DEFAULT_BREADTH_HISTORY),
        help=f"历史广度表 CSV，默认 {DEFAULT_BREADTH_HISTORY}",
    )
    p_run.add_argument(
        "--breadth-online",
        default=str(DEFAULT_BREADTH_ONLINE),
        help=f"在线广度增量 CSV，默认 {DEFAULT_BREADTH_ONLINE}",
    )
    p_run.add_argument(
        "--paper-root",
        default=str(PAPER_ROOT),
        help=f"账本根目录，默认 {PAPER_ROOT}",
    )

    p_status = sub.add_parser("status", help="查看账本状态、最新权益与晋级评估")
    p_status.add_argument("--book", required=True, help="账本 ID")
    p_status.add_argument(
        "--paper-root",
        default=str(PAPER_ROOT),
        help=f"账本根目录，默认 {PAPER_ROOT}",
    )

    p_promote = sub.add_parser("promote", help="人工确认晋级（复制快照 + 冻结原账本）")
    p_promote.add_argument("--book", required=True, help="账本 ID")
    p_promote.add_argument(
        "--to",
        required=True,
        choices=list(_PROMOTE_TARGETS),
        help="目标状态：validated / pending_live",
    )
    p_promote.add_argument(
        "--confirm",
        action="store_true",
        help="人工确认晋级（必须显式给出，否则拒绝）",
    )
    p_promote.add_argument(
        "--paper-root",
        default=str(PAPER_ROOT),
        help=f"账本根目录，默认 {PAPER_ROOT}",
    )

    p_ack = sub.add_parser(
        "ack-error",
        help="确认账本当前全部未处理错误事件（追加 error_ack，恢复晋级资格）",
    )
    p_ack.add_argument("--book", required=True, help="账本 ID")
    p_ack.add_argument(
        "--paper-root",
        default=str(PAPER_ROOT),
        help=f"账本根目录，默认 {PAPER_ROOT}",
    )
    return parser


def _fmt_metric(value: Any) -> str:
    if isinstance(value, bool) or value is None:
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return "nan"
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        return f"{value:.6g}"
    return str(value)


def _format_risk_line(prefix: str, level: Any, target: Any, calm: Any) -> str:
    """风控状态展示行（仅启用风控的账本/结果调用；旧输出不受影响）。"""
    level_text = "未评估" if level is None else str(level)
    target_text = "无" if target is None else f"{target} 股"
    return f"{prefix}：{level_text}（目标持股 {target_text}，恢复计数 {calm}）"


def run(argv: Sequence[str] | None = None) -> int:
    """执行 CLI：成功打印摘要返回 0；参数/数据错误打印 ``错误：...`` 到 stderr 返回 2。"""
    args = build_parser().parse_args(argv)
    try:
        if args.command == "init":
            paper_root = Path(args.paper_root)
            # CLI 固定创建 unvalidated 账本（不暴露 --status；函数参数仍保留供
            # 测试/内部按状态建账）
            book = init_book(
                paper_root,
                args.book,
                code=args.code,
                spec_path=args.spec,
                capital=args.capital,
                status="unvalidated",
                risk_config=args.risk_config,
            )
            print(
                f"账本已创建：{book.book_id}（状态 {book.status}，代码 {book.code}，"
                f"初始资金 {book.initial_capital:.2f}，信号 {book.spec_path}，"
                f"指数 {book.index_code}）"
            )
            print(f"账本目录：{paper_root / book.status / book.book_id}")
            if book.risk is not None:
                print(
                    f"风控规则：已启用（配置 {args.risk_config}，"
                    "阈值快照已写入 book.json）"
                )
            return 0

        if args.command == "run":
            result = run_book(
                Path(args.paper_root),
                args.book,
                date=args.date,
                data_source=args.data_source,
                refresh=args.refresh,
                cache_dir=Path(args.cache_dir),
                breadth_history=Path(args.breadth_history),
                breadth_online=Path(args.breadth_online),
            )
            if not result.get("target_covered", True):
                print(
                    f"告警：最新数据只到 {result['data_end']}"
                    f"（请求至 {result['requested_date']}），"
                    "可能是非交易日或数据尚未更新",
                    file=sys.stderr,
                )
            if result["noop"]:
                print(
                    f"账本 {result['book_id']} 已运行至 "
                    f"{result['last_run_date'] or '无'}，无操作"
                )
                if result.get("risk_enabled"):
                    print(
                        _format_risk_line(
                            "风控",
                            result.get("risk_level"),
                            result.get("risk_target_shares"),
                            result.get("risk_calm_days", 0),
                        )
                    )
                return 0
            dates = result["dates"]
            print(
                f"账本 {result['book_id']} 运行完成：{dates[0]} ~ {dates[-1]}"
                f"（{len(dates)} 个交易日）"
            )
            print(
                f"场景：{result['scenario']}；阶段：{result['stage'] or '（空仓/无映射）'}"
            )
            print(
                f"权益：{result['equity']:.2f}；现金：{result['cash']:.2f}；"
                f"持股：{result['shares']} 股"
            )
            print(
                f"成交：{len(result['trades'])} 笔；委托：{len(result['orders'])} 笔；"
                f"事件：{result['events_count']} 条"
            )
            pending = result["pending_order"]
            if pending is not None:  # pragma: no cover - 新运行恒为 None，防御内部不一致
                raise ValueError(
                    f"内部不一致：阶段 4 新运行不应生成次日委托，收到 {pending!r}"
                )
            print("下一委托：无（不生成次日委托，成交均在 T 日收盘）")
            if result.get("risk_enabled"):
                print(
                    _format_risk_line(
                        "风控",
                        result.get("risk_level"),
                        result.get("risk_target_shares"),
                        result.get("risk_calm_days", 0),
                    )
                )
            return 0

        if args.command == "status":
            info = status_book(Path(args.paper_root), args.book)
            book = info["book"]
            state = info["state"]
            print(
                f"账本 {book['book_id']}：状态 {book['status']}；代码 {book['code']}；"
                f"初始资金 {book['initial_capital']:.2f}"
            )
            print(
                f"建账 {book['created_date']}；上次运行 {book['last_run_date'] or '无'}；"
                f"已运行 {book['trading_days']} 个交易日；"
                f"冻结 {book['promoted_at'] or '否'}"
            )
            print(
                f"当前状态：场景 {state['scenario'] or '无'}；"
                f"现金 {state['cash']:.2f}；持股 {state['shares']} 股；"
                "次日委托 无（成交均在 T 日收盘）"
            )
            if state.get("risk_level") is not None:
                print(
                    _format_risk_line(
                        "风控状态",
                        state.get("risk_level"),
                        state.get("risk_target_shares"),
                        state.get("risk_calm_days", 0),
                    )
                )
            last_equity = info["last_equity"]
            if last_equity is None:
                print("最新权益：尚无净值记录")
            else:
                print(
                    f"最新权益：{last_equity['date']} 权益 {last_equity['equity']:.2f}"
                    f"（现金 {last_equity['cash']:.2f}，市值 {last_equity['market_value']:.2f}，"
                    f"指数 {last_equity['index_close']:.2f}，场景 {last_equity['scenario']}，"
                    f"阶段 {last_equity['stage'] or '无'}）"
                )
            promotion = info["promotion"]
            if promotion is None:
                print("晋级评估：尚无净值记录")
            else:
                verdict = "达标" if promotion["passed"] else "未达标"
                print(f"晋级评估：{verdict}")
                metrics = promotion["metrics"]
                print(
                    f"  交易日 {metrics['trading_days']}；"
                    f"完整平仓 {metrics['closed_trades']} 笔；"
                    f"总收益 {_fmt_metric(metrics['total_return'])}；"
                    f"年化 {_fmt_metric(metrics['annual_return'])}；"
                    f"基准年化 {_fmt_metric(metrics['benchmark_annual'])}；"
                    f"年化超额 {_fmt_metric(metrics['excess_annual'])}；"
                    f"最大回撤 {_fmt_metric(metrics['max_drawdown'])}；"
                    f"年化/回撤 {_fmt_metric(metrics['annual_over_drawdown'])}"
                )
                for failure in promotion["failures"]:
                    print(f"  - {failure}")
            unhandled = info.get("unhandled_errors", [])
            if unhandled:
                print(
                    f"未处理错误事件：{len(unhandled)} 条"
                    "（排查后执行 ack-error 确认，方可恢复晋级资格）"
                )
                for event in unhandled[-5:]:
                    print(
                        f"  - {event.get('date', '?')}："
                        f"{event.get('message', '')}"
                    )
            else:
                print("未处理错误事件：无")
            return 0

        if args.command == "ack-error":
            ack = ack_error(Path(args.paper_root), args.book)
            if ack["acked"] > 0:
                print(
                    f"已确认 {ack['acked']} 条未处理错误事件（账本 {ack['book_id']}，"
                    f"确认日期 {ack['date']}）；账本现在可重新评估晋级"
                )
            else:
                print(
                    f"账本 {ack['book_id']} 没有未处理错误事件，无需确认"
                )
            return 0

        if args.command == "promote":
            result = promote_book(
                Path(args.paper_root),
                args.book,
                to=args.to,
                confirm=bool(args.confirm),
            )
            print(
                f"晋级完成：{result['from']} -> {result['to']}"
                f"（账本 {result['book_id']}）"
            )
            print(f"快照目录：{result['dst']}；原账本已冻结（promoted_at）")
            if result["metrics"] is not None:
                metrics = result["metrics"]
                print(
                    f"晋级时指标：交易日 {metrics['trading_days']}；"
                    f"完整平仓 {metrics['closed_trades']} 笔；"
                    f"总收益 {_fmt_metric(metrics['total_return'])}；"
                    f"年化超额 {_fmt_metric(metrics['excess_annual'])}；"
                    f"最大回撤 {_fmt_metric(metrics['max_drawdown'])}"
                )
            return 0

        raise ValueError(f"未知子命令：{args.command}")  # pragma: no cover
    except (ValueError, OSError, pd.errors.ParserError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


def main(argv: Sequence[str] | None = None) -> int:
    return run(argv)


__all__ += [
    "DEFAULT_BREADTH_HISTORY",
    "DEFAULT_BREADTH_ONLINE",
    "DEFAULT_CACHE_DIR",
    "EQUITY_COLUMNS",
    "TRADE_COLUMNS",
    "ORDER_COLUMNS",
    "init_book",
    "find_book",
    "load_book",
    "load_state",
    "run_book",
    "status_book",
    "promote_book",
    "ack_error",
    "unhandled_error_events",
    "build_parser",
    "run",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
