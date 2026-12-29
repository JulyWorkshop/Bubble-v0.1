"""永久组合核心（95%）——Task 3 纯函数内核（无 IO / 时钟 / 网络 / 随机）。

本模块前半是阶段 3 “永久投资组合”的纯函数核心；账本 IO、CLI、回测与 TWR
由 Task 4 追加在文件末尾，**不改变本节的公开接口与语义**。

口径（设计 §3.2–§3.3、§10.2–§10.3、§10.6、§14、§17）
------------------------------------------------------
- 配置保存 **总口径** 权重：510880 12.5% / 510300 7.5% / 511010 25% /
  518880 25% / 现金 25% / 主动仓 5%。核心仅管理 95%，内部执行权重由
  ``总口径核心权重 / core_share`` 自动派生：
  510880 13.1579% / 510300 7.8947% / 511010 26.3158% / 518880 26.3158% /
  现金 26.3158%；宽类目标 股票 21.0526% / 债 26.3158% / 金 26.3158% /
  现金 26.3158%。派生权重只供核心再平衡与明细页使用。
- 边界：对 **核心权益** 计算宽类权重（股票 = 510880 + 510300 合计市值；
  现金 = 现金余额；收盘价盯市）。任一宽类严格 ``< band_low`` 或
  ``> band_high`` 才算越界；恰好等于 15% / 35% 视为边界内。
- 月度节奏：每月第一个指数交易日开盘记入核心月供 ``monthly_core = 5000*0.95
  = 4750``（这是家庭 95/5 拆分，不由本模块计算主动仓 250）；贡献日开盘
  先撮合上一日 pending 的完整再平衡，再记新钱并按“现金目标额地板”投入；
  月末最后交易日收盘做边界检查并更新连续越界计数；第 12 个连续越界月末
  仍越界 → 次一交易日开盘按开盘价/开盘权益完整调回目标。
- 现金目标地板：``target_cash = core_targets["cash"] * equity_open``，其中
  ``equity_open = cash + Σ shares_i * open_i``。贡献日/首日只有现金严格高于
  目标时才买 ETF：按目标缺口从大到小、并列按固定 ETF 顺序，逐只买整手；
  扣全部成本后现金不得低于 ``target_cash``，买不起一手就跳过。完整再平衡
  的买腿同样受该地板约束；卖腿失败不假设回款、不预支买入。
- 完整再平衡（§10.3 裁定 4）：委托数量在 **执行日开盘** 确定：
  ``target_shares_i = floor(w_i * equity_open / (open_i * 100)) * 100``，
  ``target_cash = w_cash * equity_open``。先按固定顺序
  ``510880 → 510300 → 511010 → 518880`` 卖出超过目标股数的部分（仅 T+1
  可卖 lot）；再按“目标缺口金额 = (target_shares_i - held_i) * open_i”
  降序（并列按固定顺序）买入低于目标股数的部分，每笔扣成本后现金须
  ``>= target_cash``，否则减少手数或跳过。成交价一律用开盘前复权价。
- 撮合/成本：整手 100 份；T+1（卖出只动 ``buy_date < today`` 的 lot，FIFO）；
  停牌 = ``volume <= 0`` / NaN / None 或 ``tradestatus == 0``；涨跌停沿用
  阶段 2/引擎口径（``engine.LIMIT_THRESHOLDS["main"] = 9.7%``）：买入可成交
  当且仅当 ``open < prev_close*(1+9.7%)``，卖出可成交当且仅当
  ``open > prev_close*(1-9.7%)``。成本用 ``bubble.cost.DEFAULT_PARAMS``
  （含 ETF 卖出印花税，偏保守），费用从现金扣减。未成交/不可执行委托只记
  ``expired``（``shares=0``），不顺延、不伪造成交。失败原因优先级：
  卖腿 = T+1 无可卖 lot → 停牌 → 跌停；买腿 = 停牌 → 涨停 → 现金不足。
- 失败重试：完整再平衡被停牌/跌停/T+1/现金不足拦截后，次日不自动重下；
  只有“下一个月末仍越界且 ``months_outside_band >= max_wait_months``”才
  再次生成 pending intent。开盘执行再平衡不重置连续越界计数；只有月末
  回到边界内才清零（未回边界内则下一个月末继续触发）。
- 现金收益：按调用方给出的 ``DayData.cash_yield_rate``（已经按自然日间隔
  换算好的分数增长率）在 **日初** 作用于上一日收盘现金：
  ``cash *= (1 + rate)``。本函数不读现金收益文件、不算 Δdays（Task 2/4
  负责读取真实序列或 1.5% fallback 并标注来源）；首日应传 0.0。
  rate 必须有限且 ``> -1``（否则现金为负/无效）。
- 初值：``initial_capital`` 只由调用方在建账/回测时写入 ``state.cash``；
  本函数 **不再加一次**。``is_first_day=True`` 且 ``initial_capital > 0`` 时
  仅记录 ``initial`` 现金流/事件（并校验 state.cash 至少已含该金额）。
  ``is_contribution_day=True`` 且 ``monthly_core > 0`` 时加钱并记录
  ``contribution``；``monthly_total=0``（固定本金）时零金额贡献标记不记
  现金流、不触发投入。投入只在“当日确有新增现金（initial 或 contribution）”
  时发生，因此固定本金分支不会在后续月份用闲置现金主动买 ETF。
- 金额与整手：全部为 float 元；份额为 100 的整数倍；不设最小佣金以外的
  取整；输出不做显示层四舍五入，由 Task 4 写 CSV/报告时格式化。

输出契约（Task 4/5 消费）
------------------------
``StepOutput`` 字段固定：``state, trades, orders, events, cashflows,
equity_row``，全部为 JSON 可序列化原生类型（无 NaN/inf）。行 dict 的键顺序
与 ``EQUITY_COLUMNS / TRADE_COLUMNS / ORDER_COLUMNS / CASHFLOW_COLUMNS`` 一致：

- ``trades``：``date, code, asset_class, side, price, shares, cost, reason``；
  ``price`` 为当日开盘价，``cost`` 为 ``trade_cost(...)["total"]``（费用，
  不含成交额）；``reason ∈ {initial_buy, contribution_buy, rebalance_buy,
  rebalance_sell}``。
- ``orders``：``order_date, exec_date, code, asset_class, side, shares,
  status, reason``。仅完整再平衡产生 orders（贡献/首日买入是即时成交，只进
  trades）。``order_date`` 为生成 pending 的月末判定日，``exec_date`` 为执行
  日；``shares`` 为 **实际成交股数**（expired 为 0）；``status ∈ {filled,
  expired}``；filled 的 reason 为交易原因，expired 的 reason 为失败原因：
  ``suspended / limit_up / limit_down / t_plus_one / insufficient_cash``。
- ``cashflows``：``date, kind, amount``；``kind ∈ {initial, contribution}``。
- ``equity_row``：``date, cash, stock_value, bond_value, gold_value,
  equity, stock_weight, bond_weight, gold_weight, cash_weight``；收盘价盯市。
  零权益日（无本金且无入金）权重全部记 0.0，月末不视为越界。
- ``state``：见 ``PermanentState``。``positions`` 始终包含 config.etf_codes
  的每个代码（无持仓为空 list）；lot 为 ``{buy_date, shares, cost}``，其中
  ``buy_date`` 为 ISO ``YYYY-MM-DD``，``cost`` 为该 lot 的 **总取得成本**
  （成交额 + 买入费用）；部分卖出按 FIFO 比例分摊成本。``pending_orders``
  至多一条 ``full_rebalance`` intent，见 ``_new_rebalance_intent``。
- ``events``：每条含 ``date`` 与 ``type``，顺序如下：
  1. ``cash_yield``（仅当 rate != 0 且日初现金 != 0）：
     ``rate, cash_before, amount, cash_after``。
  2. 完整再平衡按执行顺序：每条腿 ``order_generated``（``order_date, code,
     asset_class, side, planned_shares, reason="full_rebalance"``）→
     ``order_filled``（+ ``price, shares, cost, reason``）+ ``trade``，或
     ``order_expired``（``planned_shares, reason=<失败原因>,
     order_reason="full_rebalance"``）。``planned_shares`` 是执行前目标
     股数（卖腿 = 超配股数，买腿 = 目标缺口股数），成交/失败股数见
     ``filled.shares`` / orders 行。
  3. ``initial``（``amount, cash_after``）/ ``contribution``（同）。
  4. 贡献/首日投入：每笔成交记 ``trade``；若某正缺口腿因停牌、涨停或
     现金地板买不起/不能买，记 ``trade_skipped``（``code, asset_class,
     side="buy", intended_shares, reason=<失败原因>,
     trade_reason=<initial_buy|contribution_buy>``）。缺口不足一手时静默
     跳过（无事件）。
  5. 月末：``month_end_check``（``months_outside_band,
     previous_months_outside_band, outside_band, weights, breaches``；
     ``breaches`` 为 ``[{asset_class, weight, kind: below_min|above_max}]``，
     按 ``BROAD_CLASSES`` 顺序）→ 每个越界宽类一条 ``boundary_breach``
     （``asset_class, weight, band_low, band_high, kind,
     months_outside_band``）→ 触发时一条 ``rebalance_triggered``
     （``order_date, months_outside_band, max_wait_months, reason``）。
  ``run / error`` 等账本层事件由 Task 4 追加，不在纯函数内产生。

borrowed patterns（只借思路/结构，未复制任何代码）
---------------------------------------------------
- 宽类 ``(value, weight, target, min, max, status/note)`` 视图、严格
  ``<low / >high`` 越界与带 ``reason`` 的事件：参考
  ``YangyangX3/permanent-portfolio-tracker``（MIT）与 ``mbk-dev/okama``
  （MIT）的设计（见 ``github-research-portfolio.md`` §4(a)）；本实现按
  §10.2 的宽类/12 个月/整手口径自研。
- “先算含新钱的总权益 → 只向正缺口桶投入、不卖”的方向：同上 tracker
  的 ``rebalance_suggest`` 思路（§4(b)）；具体按本 spec 的现金目标地板、
  固定优先序与整手自研，不采用按比例填充。
- A 股撮合语义（T+1 lot、停牌/涨跌停、整手、成本、最低佣金）与测试矩阵
  参考 ``github-research-accounting.md`` §3(b)/(c)（RQAlpha/QLib 规则
  对比、Portfolio Performance 的现金流时点）；未引入任何外部库，成本
  直接复用 ``bubble.cost``。
- TWR、qfq 锚点、账本幂等/补跑属于 Task 4，不在本文件这一段。
"""

from __future__ import annotations

import argparse
import copy
import csv
import io
import json
import math
import numbers
import os
import re
import shutil
import statistics
import sys
import tempfile
import warnings
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from . import fund_data, sources
from .cost import DEFAULT_PARAMS, trade_cost
from .engine import LIMIT_THRESHOLDS

__all__ = [
    "PROJECT_ROOT",
    "PERMANENT_ROOT",
    "DEFAULT_CONFIG_PATH",
    "ETF_CODES",
    "BROAD_CLASSES",
    "ASSET_CLASS_BY_CODE",
    "LOT_SIZE",
    "EQUITY_COLUMNS",
    "TRADE_COLUMNS",
    "ORDER_COLUMNS",
    "CASHFLOW_COLUMNS",
    "PENDING_INTENT_FULL_REBALANCE",
    "TRADE_REASON_INITIAL_BUY",
    "TRADE_REASON_CONTRIBUTION_BUY",
    "TRADE_REASON_REBALANCE_BUY",
    "TRADE_REASON_REBALANCE_SELL",
    "PermanentConfig",
    "PermanentState",
    "DayData",
    "StepOutput",
    "load_permanent_config",
    "step_permanent_day",
]

# ---------------------------------------------------------------- 常量

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PERMANENT_ROOT = PROJECT_ROOT / "data" / "portfolio" / "permanent"
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "permanent_portfolio.json"

ETF_CODES: tuple[str, ...] = ("510880", "510300", "511010", "518880")
BROAD_CLASSES: tuple[str, ...] = ("stock", "bond", "gold", "cash")
# 已批准的四只 ETF → 宽类（现金不是 ETF；单独由 core_targets["cash"] 表示）。
ASSET_CLASS_BY_CODE: dict[str, str] = {
    "510880": "stock",
    "510300": "stock",
    "511010": "bond",
    "518880": "gold",
}

LOT_SIZE = 100

EQUITY_COLUMNS: tuple[str, ...] = (
    "date",
    "cash",
    "stock_value",
    "bond_value",
    "gold_value",
    "equity",
    "stock_weight",
    "bond_weight",
    "gold_weight",
    "cash_weight",
)
TRADE_COLUMNS: tuple[str, ...] = (
    "date",
    "code",
    "asset_class",
    "side",
    "price",
    "shares",
    "cost",
    "reason",
)
ORDER_COLUMNS: tuple[str, ...] = (
    "order_date",
    "exec_date",
    "code",
    "asset_class",
    "side",
    "shares",
    "status",
    "reason",
)
CASHFLOW_COLUMNS: tuple[str, ...] = ("date", "kind", "amount")

PENDING_INTENT_FULL_REBALANCE = "full_rebalance"
TRADE_REASON_INITIAL_BUY = "initial_buy"
TRADE_REASON_CONTRIBUTION_BUY = "contribution_buy"
TRADE_REASON_REBALANCE_BUY = "rebalance_buy"
TRADE_REASON_REBALANCE_SELL = "rebalance_sell"

_REASON_REBALANCE_TRIGGERED = "months_outside_band_reached_max_wait"
_FAIL_SUSPENDED = "suspended"
_FAIL_LIMIT_UP = "limit_up"
_FAIL_LIMIT_DOWN = "limit_down"
_FAIL_T_PLUS_ONE = "t_plus_one"
_FAIL_INSUFFICIENT_CASH = "insufficient_cash"

_TOL = 1e-9  # 权重/比例校验容差（§10.2 “固定十进制精度”）
_LOT_EPS = 1e-9  # floor 整手时抵消浮点表示误差（1e-9 手，远小于 1 份）
_LIMIT_THRESHOLD = float(LIMIT_THRESHOLDS["main"])  # 主板 9.7%，仅用 main

_CONFIG_FIELDS = frozenset(
    {
        "total_targets",
        "core_share",
        "band_low",
        "band_high",
        "max_wait_months",
        "monthly_total",
        "cash_fallback_annual_yield",
        "index_code",
        "etf_codes",
        "initial_capital",
    }
)


# ---------------------------------------------------------------- 配置


@dataclass(frozen=True)
class PermanentConfig:
    """永久组合总口径配置（冻结）；核心内部权重由 ``core_share`` 自动派生。

    ``total_targets`` 保存 **总资金** 口径（含 ``"active": 0.05``，合计 1.0）。
    构造时即校验；派生属性只读、不落盘，避免与总口径不一致。
    """

    total_targets: Mapping[str, float]  # 含 etf 代码、cash 与 active；合计 1.0
    core_share: float = 0.95
    band_low: float = 0.15
    band_high: float = 0.35
    max_wait_months: int = 12
    monthly_total: float = 5000.0
    cash_fallback_annual_yield: float = 0.015
    index_code: str = "sh000001"
    etf_codes: tuple[str, ...] = ETF_CODES
    initial_capital: float = 0.0

    def __post_init__(self) -> None:
        # ---- etf_codes：非空、唯一、属于已批准的四只 ETF ----
        raw_codes = self.etf_codes
        if isinstance(raw_codes, (str, bytes)) or not isinstance(raw_codes, (tuple, list)):
            raise ValueError("etf_codes 必须是 ETF 代码字符串的 tuple/list")
        codes = tuple(raw_codes)
        if not codes:
            raise ValueError("etf_codes 不能为空")
        for code in codes:
            if not isinstance(code, str) or not code:
                raise ValueError(f"etf_codes 含非法代码：{code!r}")
        if len(set(codes)) != len(codes):
            raise ValueError(f"etf_codes 不能重复：{codes!r}")
        for code in codes:
            if code not in ASSET_CLASS_BY_CODE:
                raise ValueError(
                    f"etf_codes 含未知代码 {code!r}；仅支持已批准的 {tuple(ASSET_CLASS_BY_CODE)}"
                )
        object.__setattr__(self, "etf_codes", codes)

        # ---- total_targets：键恰好为 etf_codes + cash + active；权重为正有限数 ----
        raw_targets = self.total_targets
        if not isinstance(raw_targets, Mapping):
            raise ValueError("total_targets 必须是 Mapping（代码→总口径权重）")
        expected_keys = set(codes) | {"cash", "active"}
        actual_keys = set(raw_targets.keys())
        if actual_keys != expected_keys:
            missing = sorted(expected_keys - actual_keys)
            extra = sorted(str(k) for k in (actual_keys - expected_keys))
            raise ValueError(
                f"total_targets 的键必须恰好为 etf_codes + cash + active；"
                f"缺少 {missing}，多出 {extra}"
            )
        weights: dict[str, float] = {}
        for key in (*codes, "cash", "active"):
            weight = _finite_real(raw_targets[key], f"total_targets[{key}]")
            if weight <= 0.0:
                raise ValueError(f"total_targets[{key}] 必须为正数（收到 {weight!r}）")
            weights[key] = weight
        # 规范化保存顺序（etf_codes → cash → active），便于快照/序列化。
        object.__setattr__(self, "total_targets", weights)

        # ---- core_share / active / 合计 ----
        core_share = _finite_real(self.core_share, "core_share")
        if not (0.0 < core_share < 1.0):
            raise ValueError(
                "core_share 必须满足 0 < core_share < 1（active 权重必须为正，core 才可归一化）"
            )
        total_sum = sum(weights.values())
        if abs(total_sum - 1.0) > _TOL:
            raise ValueError(f"total_targets 权重之和必须为 1.0（sum={total_sum!r}，容差 1e-9）")
        if abs(weights["active"] - (1.0 - core_share)) > _TOL:
            raise ValueError(
                f"total_targets['active']={weights['active']!r} 必须等于 1 - core_share"
                f"={1.0 - core_share!r}（容差 1e-9）"
            )
        core_sum = sum(weights[key] for key in (*codes, "cash"))
        if abs(core_sum - core_share) > _TOL:
            raise ValueError(
                f"核心权重之和 {core_sum!r} 必须等于 core_share {core_share!r}（容差 1e-9）"
            )
        object.__setattr__(self, "core_share", core_share)

        # ---- 边界 / 等待期 / 月供 / 现金收益 fallback ----
        band_low = _finite_real(self.band_low, "band_low")
        band_high = _finite_real(self.band_high, "band_high")
        if not (0.0 <= band_low < band_high <= 1.0):
            raise ValueError(
                f"band_low/band_high 必须满足 0 <= band_low < band_high <= 1；"
                f"收到 band_low={band_low!r}, band_high={band_high!r}"
            )
        object.__setattr__(self, "band_low", band_low)
        object.__setattr__(self, "band_high", band_high)

        max_wait = self.max_wait_months
        if isinstance(max_wait, bool) or not isinstance(max_wait, numbers.Integral):
            raise ValueError(f"max_wait_months 必须是整数，收到 {max_wait!r}")
        if int(max_wait) < 1:
            raise ValueError(f"max_wait_months 必须 >= 1，收到 {max_wait!r}")
        object.__setattr__(self, "max_wait_months", int(max_wait))

        monthly_total = _finite_real(self.monthly_total, "monthly_total")
        if monthly_total < 0.0:
            raise ValueError(f"monthly_total 不能为负，收到 {monthly_total!r}")
        object.__setattr__(self, "monthly_total", monthly_total)

        fallback = _finite_real(self.cash_fallback_annual_yield, "cash_fallback_annual_yield")
        if fallback < 0.0:
            raise ValueError(f"cash_fallback_annual_yield 不能为负，收到 {fallback!r}")
        object.__setattr__(self, "cash_fallback_annual_yield", fallback)

        if not isinstance(self.index_code, str) or not self.index_code:
            raise ValueError("index_code 必须是非空字符串（权威交易日历指数代码）")

        initial_capital = _finite_real(self.initial_capital, "initial_capital")
        if initial_capital < 0.0:
            raise ValueError(f"initial_capital 不能为负，收到 {initial_capital!r}")
        object.__setattr__(self, "initial_capital", initial_capital)

    # ---- 派生属性（只读；不参与构造/序列化） ----

    @property
    def active_share(self) -> float:
        """主动仓占家庭总资金比例 = 1 - core_share（默认 0.05）。"""
        return 1.0 - self.core_share

    @property
    def monthly_core(self) -> float:
        """核心每月入账 = monthly_total × core_share（默认 4750；主动 250 不在此）。"""
        return self.monthly_total * self.core_share

    @property
    def core_targets(self) -> dict[str, float]:
        """核心内部执行权重：总口径核心权重 / core_share（ETF 顺序 + cash）；合计 1。"""
        targets = {code: self.total_targets[code] / self.core_share for code in self.etf_codes}
        targets["cash"] = self.total_targets["cash"] / self.core_share
        return targets

    @property
    def core_broad_targets(self) -> dict[str, float]:
        """核心宽类内部目标：股票=510880+510300；债/金/现金各一；按 BROAD_CLASSES 顺序。"""
        targets = self.core_targets
        broad = {cls: 0.0 for cls in BROAD_CLASSES}
        for code in self.etf_codes:
            broad[ASSET_CLASS_BY_CODE[code]] += targets[code]
        broad["cash"] += targets["cash"]
        return broad

    def to_dict(self) -> dict[str, Any]:
        """JSON 友好的配置快照（总口径，不含派生字段）；可被 ``PermanentConfig(**...)`` 还原。"""
        return {
            "total_targets": dict(self.total_targets),
            "core_share": self.core_share,
            "band_low": self.band_low,
            "band_high": self.band_high,
            "max_wait_months": self.max_wait_months,
            "monthly_total": self.monthly_total,
            "cash_fallback_annual_yield": self.cash_fallback_annual_yield,
            "index_code": self.index_code,
            "etf_codes": list(self.etf_codes),
            "initial_capital": self.initial_capital,
        }


def load_permanent_config(path: str | Path | None = None) -> PermanentConfig:
    """读取并校验永久组合配置 JSON（默认 ``config/permanent_portfolio.json``）。

    未知键 → ValueError（防止把 ``monthly_contribution`` 之类拼写错误静默忽略）；
    缺少 ``total_targets`` → ValueError；其余字段省略时使用 dataclass 默认值。
    JSON 语法/类型错误统一为 ValueError；文件不存在保留 FileNotFoundError。
    """
    config_path = DEFAULT_CONFIG_PATH if path is None else Path(path)
    try:
        text = config_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise ValueError(f"无法读取永久组合配置 {config_path}: {exc}") from exc
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"永久组合配置不是合法 JSON（{config_path}）：{exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"永久组合配置顶层必须是 JSON object（{config_path}）")
    unknown = sorted(set(raw) - _CONFIG_FIELDS)
    if unknown:
        raise ValueError(f"永久组合配置包含未知键：{unknown}（{config_path}）")
    if "total_targets" not in raw:
        raise ValueError(f"永久组合配置缺少 total_targets（{config_path}）")
    targets = raw["total_targets"]
    if not isinstance(targets, dict):
        raise ValueError("total_targets 必须是 JSON object（代码→权重）")
    if "etf_codes" in raw:
        raw_codes = raw["etf_codes"]
        if not isinstance(raw_codes, list):
            raise ValueError("etf_codes 必须是 JSON 数组")
        etf_codes: tuple[str, ...] = tuple(raw_codes)
    else:
        etf_codes = ETF_CODES
    kwargs: dict[str, Any] = {"etf_codes": etf_codes}
    for key in (
        "core_share",
        "band_low",
        "band_high",
        "max_wait_months",
        "monthly_total",
        "cash_fallback_annual_yield",
        "index_code",
        "initial_capital",
    ):
        if key in raw:
            kwargs[key] = raw[key]
    return PermanentConfig(total_targets=targets, **kwargs)


# ---------------------------------------------------------------- 数据对象


@dataclass
class PermanentState:
    """永久组合核心的逐日可变状态（``step_permanent_day`` 不修改传入对象）。

    - ``cash``：核心现金余额（元，>= 0）。
    - ``positions``：``code -> [{buy_date, shares, cost}]``。代码必须属于
      ``config.etf_codes``（缺省视为空仓）；``buy_date`` 为 ISO 字符串；
      ``shares`` 为 100 的整数倍；``cost`` 为该 lot 的总取得成本（成交额+买入
      费用）。输出状态始终包含全部 ETF 代码键，按 FIFO 顺序保存未平 lot；
      额外键（若有）原样保留。
    - ``pending_orders``：至多一条 ``full_rebalance`` intent：
      ``{intent, order_date, reason, months_outside_band, max_wait_months}``；
      ``order_date`` 为生成它的月末交易日（执行日开盘必须严格早于今日）。
      纯函数在开盘消费并清空；执行被拒也不顺延。
    - ``months_outside_band``：截至上一处理日月末的连续越界月数。
    """

    cash: float = 0.0
    positions: dict[str, list[dict]] = field(default_factory=dict)
    pending_orders: list[dict] = field(default_factory=list)
    months_outside_band: int = 0


@dataclass(frozen=True)
class DayData:
    """单个交易日的输入（由 Task 4 的日历/数据层构造；纯函数不读时钟/文件）。

    ``bars`` 必须为 ``config.etf_codes`` 的每个代码提供一行，字段：
    ``open, close, prev_close``（有限正数）、``volume``（有限数；<=0 / NaN /
    None 视为停牌）、``tradestatus``（0/1 或 "0"/"1"；0 视为停牌）；
    ``high/low`` 可附带但本内核不使用。**缺少代码或任一必需字段 = 硬失败**；
    只有 ``volume`` 的 NaN/None 是“有效停牌”。多余代码的行忽略。
    ``cash_yield_rate`` 是已按自然日间隔换算的分数增长率（日初作用于旧现金）；
    首日传 0.0。三个布尔标记由调用方的指数交易日历判定。
    """

    trade_date: pd.Timestamp
    bars: Mapping[str, Mapping[str, Any]]
    is_first_day: bool = False
    is_contribution_day: bool = False
    is_month_end: bool = False
    cash_yield_rate: float = 0.0  # 日初作用于 prior cash 的分数增长率


@dataclass
class StepOutput:
    """``step_permanent_day`` 的输出：新状态 + 当日流水 + 收盘权益行。"""

    state: PermanentState
    trades: list[dict]
    orders: list[dict]
    events: list[dict]
    cashflows: list[dict]
    equity_row: dict


# ---------------------------------------------------------------- 基础校验助手


def _is_real(value: Any) -> bool:
    """排除 bool 的实数判定（接受 int / float / numpy 标量 / Decimal 以外的 Real）。"""
    return isinstance(value, numbers.Real) and not isinstance(value, bool)


def _finite_real(value: Any, name: str) -> float:
    if not _is_real(value):
        raise ValueError(f"{name} 必须是有限数值，收到 {value!r}（{type(value).__name__}）")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} 必须是有限数值，收到 {value!r}")
    return out


def _nonneg_real(value: Any, name: str) -> float:
    out = _finite_real(value, name)
    if out < 0.0:
        raise ValueError(f"{name} 不能为负，收到 {value!r}")
    return out


def _positive_real(value: Any, name: str) -> float:
    out = _finite_real(value, name)
    if out <= 0.0:
        raise ValueError(f"{name} 必须为有限正数，收到 {value!r}")
    return out


def _parse_date(value: Any, name: str) -> pd.Timestamp:
    """把日期输入规范成无时区的零点 ``pd.Timestamp``；非法 → ValueError。"""
    if isinstance(value, pd.Timestamp):
        ts = value
    elif isinstance(value, datetime):
        ts = pd.Timestamp(value)
    elif isinstance(value, date):
        ts = pd.Timestamp(value)
    elif isinstance(value, str):
        try:
            ts = pd.Timestamp(value)
        except Exception as exc:  # pandas 的解析错误类型随版本变化，统一转 ValueError
            raise ValueError(f"{name} 不是合法日期：{value!r}") from exc
    else:
        raise ValueError(f"{name} 必须是 ISO 日期字符串或日期对象，收到 {value!r}")
    if ts is pd.NaT or pd.isna(ts):
        raise ValueError(f"{name} 是 NaT/无效日期：{value!r}")
    if ts.tzinfo is not None:
        raise ValueError(f"{name} 不能带时区：{value!r}")
    return ts.normalize()


def _iso(ts: pd.Timestamp) -> str:
    return ts.strftime("%Y-%m-%d")


def _is_missing_scalar(value: Any) -> bool:
    """None / NaN / pd.NA / NaT 等标量缺失（仅用于 volume）。"""
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _volume_suspended(value: Any, name: str) -> tuple[bool, float | None]:
    """返回 ``(是否停牌, 数值或 None)``。NaN/None → 停牌；inf/非数值 → ValueError。"""
    if value is None:
        return True, None
    if _is_missing_scalar(value):
        return True, None
    if not _is_real(value):
        raise ValueError(f"{name} 必须是数值或 NaN，收到 {value!r}")
    volume = float(value)
    if math.isnan(volume):
        return True, None
    if not math.isfinite(volume):
        raise ValueError(f"{name} 不能为 inf，收到 {value!r}")
    return volume <= 0.0, volume


def _tradestatus(value: Any, name: str) -> int:
    """解析 baostock ``tradestatus``：0/1（含 "0"/"1"）；其他 → ValueError。"""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if text not in ("0", "1"):
            raise ValueError(f"{name} 只能是 0/1（或 '0'/'1'），收到 {value!r}")
        return int(text)
    if not _is_real(value):
        raise ValueError(f"{name} 只能是 0/1，收到 {value!r}")
    number = float(value)
    if not math.isfinite(number) or number not in (0.0, 1.0):
        raise ValueError(f"{name} 只能是 0/1，收到 {value!r}")
    return int(number)


def _normalize_positions(
    config: PermanentConfig, positions: Any
) -> dict[str, list[dict]]:
    if not isinstance(positions, Mapping):
        raise ValueError("state.positions 必须是 Mapping（code -> lot 列表）")
    unknown = sorted(str(k) for k in (set(positions) - set(config.etf_codes)))
    if unknown:
        raise ValueError(f"state.positions 含未知代码 {unknown}（不在 config.etf_codes）")
    normalized: dict[str, list[dict]] = {}
    for code in config.etf_codes:
        raw_lots = positions.get(code, [])
        if not isinstance(raw_lots, (list, tuple)):
            raise ValueError(f"state.positions[{code!r}] 必须是 lot 列表")
        lots: list[dict] = []
        for index, raw_lot in enumerate(raw_lots):
            label = f"state.positions[{code!r}][{index}]"
            if not isinstance(raw_lot, Mapping):
                raise ValueError(f"{label} 必须是 lot Mapping，收到 {raw_lot!r}")
            for key in ("buy_date", "shares", "cost"):
                if key not in raw_lot:
                    raise ValueError(f"{label} 缺少字段 {key}")
            buy_ts = _parse_date(raw_lot["buy_date"], f"{label}.buy_date")
            shares_raw = raw_lot["shares"]
            if isinstance(shares_raw, bool) or not isinstance(shares_raw, numbers.Integral):
                raise ValueError(f"{label}.shares 必须是整数，收到 {shares_raw!r}")
            shares = int(shares_raw)
            if shares <= 0 or shares % LOT_SIZE != 0:
                raise ValueError(
                    f"{label}.shares 必须是正数且为 {LOT_SIZE} 的整数倍，收到 {shares_raw!r}"
                )
            cost = _nonneg_real(raw_lot["cost"], f"{label}.cost")
            new_lot: dict[str, Any] = copy.deepcopy(dict(raw_lot))
            new_lot["buy_date"] = _iso(buy_ts)
            new_lot["shares"] = shares
            new_lot["cost"] = cost
            lots.append(new_lot)
        normalized[code] = lots
    return normalized


def _normalize_pending(pending_orders: Any, today: pd.Timestamp) -> list[dict]:
    if not isinstance(pending_orders, (list, tuple)):
        raise ValueError("state.pending_orders 必须是 list")
    if len(pending_orders) > 1:
        raise ValueError(
            f"state.pending_orders 至多允许 1 条 full_rebalance intent，收到 {len(pending_orders)} 条"
        )
    normalized: list[dict] = []
    for index, raw in enumerate(pending_orders):
        label = f"state.pending_orders[{index}]"
        if not isinstance(raw, Mapping):
            raise ValueError(f"{label} 必须是 intent Mapping，收到 {raw!r}")
        if "intent" not in raw:
            raise ValueError(f"{label} 缺少 intent")
        intent = raw["intent"]
        if intent != PENDING_INTENT_FULL_REBALANCE:
            raise ValueError(
                f"{label}.intent 不支持 {intent!r}；目前只允许 {PENDING_INTENT_FULL_REBALANCE!r}"
            )
        if "order_date" not in raw:
            raise ValueError(f"{label} 缺少 order_date")
        order_ts = _parse_date(raw["order_date"], f"{label}.order_date")
        if not order_ts < today:
            raise ValueError(
                f"{label}.order_date 必须严格早于今日 {_iso(today)}，收到 {raw['order_date']!r}"
            )
        copied: dict[str, Any] = copy.deepcopy(dict(raw))
        copied["order_date"] = _iso(order_ts)
        normalized.append(copied)
    return normalized


def _normalize_bars(config: PermanentConfig, bars: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(bars, Mapping):
        raise ValueError("DayData.bars 必须是 Mapping（code -> bar）")
    normalized: dict[str, dict[str, Any]] = {}
    for code in config.etf_codes:
        if code not in bars:
            raise ValueError(
                f"DayData.bars 缺少 {code} 的行情行（缺行=数据缺失硬失败，不是停牌）"
            )
        raw = bars[code]
        if not isinstance(raw, Mapping):
            raise ValueError(f"DayData.bars[{code!r}] 必须是 Mapping，收到 {raw!r}")
        label = f"DayData.bars[{code!r}]"
        for key in ("open", "close", "prev_close", "volume", "tradestatus"):
            if key not in raw:
                raise ValueError(f"{label} 缺少字段 {key}")
        open_price = _positive_real(raw["open"], f"{label}.open")
        close_price = _positive_real(raw["close"], f"{label}.close")
        prev_close = _positive_real(raw["prev_close"], f"{label}.prev_close")
        volume_suspended, _ = _volume_suspended(raw["volume"], f"{label}.volume")
        status = _tradestatus(raw["tradestatus"], f"{label}.tradestatus")
        normalized[code] = {
            "open": open_price,
            "close": close_price,
            "prev_close": prev_close,
            "suspended": bool(volume_suspended or status == 0),
        }
    return normalized


def _parse_cash_yield_rate(value: Any) -> float:
    rate = _finite_real(value, "DayData.cash_yield_rate")
    if rate <= -1.0:
        raise ValueError(
            f"DayData.cash_yield_rate 必须 > -1（否则现金变为非正/无效），收到 {value!r}"
        )
    return rate


# ---------------------------------------------------------------- 成本 / 整手 / 涨跌停


def _trade_cost(side: str, price: float, shares: int) -> float:
    """按 ``bubble.cost.trade_cost(DEFAULT_PARAMS)`` 计算单笔总费用（元）。"""
    return float(
        trade_cost(
            {"side": side, "price": float(price), "shares": int(shares)},
            DEFAULT_PARAMS,
        )["total"]
    )


def _max_affordable_lots(
    cash: float, target_cash: float, price: float, max_shares: int
) -> int:
    """在“扣全部买入成本后现金 >= target_cash”的地板下，最多能买多少整手（<= max_shares）。

    现金 <= 目标现金或买不起 1 手 → 0。成本函数含最低佣金 5 元，故先用比例费率
    求严格上界，再逐手向下修正（与 ``paper._buy_cost`` 同思路，但约束换成现金地板）。
    """
    if max_shares < LOT_SIZE or not (cash > target_cash) or price <= 0.0:
        return 0
    max_shares = (int(max_shares) // LOT_SIZE) * LOT_SIZE
    budget = cash - target_cash
    if budget <= 0.0:
        return 0
    params = DEFAULT_PARAMS
    # 买入费用 >= turnover*(佣金+过户+滑点)（最低佣金只会更大），故这是可负担手数的上界。
    rate = params.commission_rate + params.transfer_fee_rate + params.slippage_rate
    upper_lots = int(math.floor(budget / (price * LOT_SIZE * (1.0 + rate))))
    upper_lots = max(0, min(upper_lots, max_shares // LOT_SIZE))
    shares = upper_lots * LOT_SIZE

    def _fits(candidate: int) -> bool:
        outflow = candidate * price + _trade_cost("buy", price, candidate)
        return cash - outflow >= target_cash

    while shares > 0 and not _fits(shares):
        shares -= LOT_SIZE
    while shares + LOT_SIZE <= max_shares and _fits(shares + LOT_SIZE):
        shares += LOT_SIZE
    return int(shares)


def _floor_lots(value: float) -> int:
    """对“手数”向下取整，容忍 1e-9 手以内的浮点表示误差。"""
    if value <= 0.0:
        return 0
    return int(math.floor(value + _LOT_EPS))


def _limit_up_blocked(open_price: float, prev_close: float) -> bool:
    """买入是否被涨停拦截：可买 ⇔ open < prev_close*(1+9.7%)（严格小于）。"""
    return not (open_price < prev_close * (1.0 + _LIMIT_THRESHOLD))


def _limit_down_blocked(open_price: float, prev_close: float) -> bool:
    """卖出是否被跌停拦截：可卖 ⇔ open > prev_close*(1-9.7%)（严格大于）。"""
    return not (open_price > prev_close * (1.0 - _LIMIT_THRESHOLD))


def _held_shares(positions: Mapping[str, list[dict]], code: str) -> int:
    return sum(int(item["shares"]) for item in positions.get(code, []))


def _consume_lots(
    lots: list[dict], today: pd.Timestamp, shares: int, code: str
) -> None:
    """FIFO 卖出 ``shares`` 份：仅消费 ``buy_date < today`` 的 lot，按比例分摊成本。

    同一买入日的多个 lot 按列表顺序消费；部分消耗时保留剩余 shares 与成本；
    卖完的 lot 移除。调用方已保证可卖总量足够。
    """
    need = int(shares)
    order = sorted(
        range(len(lots)),
        key=lambda i: (_parse_date(lots[i]["buy_date"], f"positions[{code!r}].buy_date"), i),
    )
    remove: set[int] = set()
    for index in order:
        if need <= 0:
            break
        item = lots[index]
        buy_ts = _parse_date(item["buy_date"], f"positions[{code!r}].buy_date")
        if not buy_ts < today:
            continue  # T+1：当日及未来日期的 lot 不可卖
        old_shares = int(item["shares"])
        take = min(old_shares, need)
        if take == old_shares:
            remove.add(index)
        else:
            old_cost = float(item["cost"])
            allocated = old_cost * take / old_shares
            item["shares"] = old_shares - take
            item["cost"] = old_cost - allocated
        need -= take
    if need != 0:
        raise ValueError(
            f"内部错误：{code} 可卖 lot 不足（仍缺 {need} 份）；state.positions 与 T+1 统计不一致"
        )
    lots[:] = [item for i, item in enumerate(lots) if i not in remove]


# ---------------------------------------------------------------- 事件构造辅助


def _append_order_generated(
    events: list[dict], date_iso: str, order_date_iso: str, code: str, side: str, planned: int
) -> None:
    events.append(
        {
            "date": date_iso,
            "type": "order_generated",
            "order_date": order_date_iso,
            "code": code,
            "asset_class": ASSET_CLASS_BY_CODE[code],
            "side": side,
            "planned_shares": int(planned),
            "reason": PENDING_INTENT_FULL_REBALANCE,
        }
    )


def _append_order_expired(
    events: list[dict],
    orders: list[dict],
    date_iso: str,
    order_date_iso: str,
    code: str,
    side: str,
    planned: int,
    failure: str,
) -> None:
    asset_class = ASSET_CLASS_BY_CODE[code]
    orders.append(
        {
            "order_date": order_date_iso,
            "exec_date": date_iso,
            "code": code,
            "asset_class": asset_class,
            "side": side,
            "shares": 0,
            "status": "expired",
            "reason": failure,
        }
    )
    events.append(
        {
            "date": date_iso,
            "type": "order_expired",
            "order_date": order_date_iso,
            "code": code,
            "asset_class": asset_class,
            "side": side,
            "planned_shares": int(planned),
            "reason": failure,
            "order_reason": PENDING_INTENT_FULL_REBALANCE,
        }
    )


def _append_fill(
    events: list[dict],
    orders: list[dict],
    trades: list[dict],
    date_iso: str,
    order_date_iso: str,
    code: str,
    side: str,
    price: float,
    shares: int,
    cost: float,
    reason: str,
) -> None:
    asset_class = ASSET_CLASS_BY_CODE[code]
    trades.append(
        {
            "date": date_iso,
            "code": code,
            "asset_class": asset_class,
            "side": side,
            "price": float(price),
            "shares": int(shares),
            "cost": float(cost),
            "reason": reason,
        }
    )
    orders.append(
        {
            "order_date": order_date_iso,
            "exec_date": date_iso,
            "code": code,
            "asset_class": asset_class,
            "side": side,
            "shares": int(shares),
            "status": "filled",
            "reason": reason,
        }
    )
    events.append(
        {
            "date": date_iso,
            "type": "order_filled",
            "order_date": order_date_iso,
            "code": code,
            "asset_class": asset_class,
            "side": side,
            "price": float(price),
            "shares": int(shares),
            "cost": float(cost),
            "reason": reason,
        }
    )
    events.append(
        {
            "date": date_iso,
            "type": "trade",
            "code": code,
            "asset_class": asset_class,
            "side": side,
            "price": float(price),
            "shares": int(shares),
            "cost": float(cost),
            "reason": reason,
        }
    )


def _append_direct_trade(
    events: list[dict],
    trades: list[dict],
    date_iso: str,
    code: str,
    side: str,
    price: float,
    shares: int,
    cost: float,
    reason: str,
) -> None:
    """贡献日/首日即时买入：只进 trades + ``trade`` 事件，不产生 orders。"""
    asset_class = ASSET_CLASS_BY_CODE[code]
    trades.append(
        {
            "date": date_iso,
            "code": code,
            "asset_class": asset_class,
            "side": side,
            "price": float(price),
            "shares": int(shares),
            "cost": float(cost),
            "reason": reason,
        }
    )
    events.append(
        {
            "date": date_iso,
            "type": "trade",
            "code": code,
            "asset_class": asset_class,
            "side": side,
            "price": float(price),
            "shares": int(shares),
            "cost": float(cost),
            "reason": reason,
        }
    )


def _append_trade_skipped(
    events: list[dict],
    date_iso: str,
    code: str,
    intended_shares: int,
    failure: str,
    trade_reason: str,
) -> None:
    events.append(
        {
            "date": date_iso,
            "type": "trade_skipped",
            "code": code,
            "asset_class": ASSET_CLASS_BY_CODE[code],
            "side": "buy",
            "intended_shares": int(intended_shares),
            "reason": failure,
            "trade_reason": trade_reason,
        }
    )


# ---------------------------------------------------------------- 执行：完整再平衡


def _execute_full_rebalance(
    config: PermanentConfig,
    cash: float,
    positions: dict[str, list[dict]],
    bars: Mapping[str, Mapping[str, Any]],
    today_iso: str,
    today: pd.Timestamp,
    order_date_iso: str,
    events: list[dict],
    trades: list[dict],
    orders: list[dict],
) -> float:
    """执行上一月末生成的完整再平衡；返回更新后的现金。会原地更新 positions。

    顺序：开盘权益/目标股数/现金地板 → 固定顺序卖超配（T+1、停牌、跌停校验）
    → 按缺口金额降序买低配（停牌、涨停、现金地板校验）→ 每腿记录订单与事件。
    """
    core_targets = config.core_targets
    codes = config.etf_codes
    equity_open = cash + sum(
        _held_shares(positions, code) * bars[code]["open"] for code in codes
    )
    target_cash = core_targets["cash"] * equity_open
    target_shares = {
        code: _floor_lots(
            core_targets[code] * equity_open / (bars[code]["open"] * LOT_SIZE)
        )
        * LOT_SIZE
        for code in codes
    }

    # ---- 1) 卖：固定顺序，仅卖超过 target_shares 的部分，且只卖 T+1 可卖 lot ----
    for code in codes:
        held = _held_shares(positions, code)
        target = target_shares[code]
        if held <= target:
            continue
        excess = held - target
        _append_order_generated(events, today_iso, order_date_iso, code, "sell", excess)
        eligible = sum(
            int(item["shares"])
            for item in positions[code]
            if _parse_date(item["buy_date"], f"positions[{code!r}].buy_date") < today
        )
        tradable = min(excess, eligible)
        if tradable <= 0:
            _append_order_expired(
                events, orders, today_iso, order_date_iso, code, "sell", excess, _FAIL_T_PLUS_ONE
            )
            continue
        bar = bars[code]
        if bar["suspended"]:
            _append_order_expired(
                events, orders, today_iso, order_date_iso, code, "sell", excess, _FAIL_SUSPENDED
            )
            continue
        if _limit_down_blocked(bar["open"], bar["prev_close"]):
            _append_order_expired(
                events, orders, today_iso, order_date_iso, code, "sell", excess, _FAIL_LIMIT_DOWN
            )
            continue
        fill_price = float(bar["open"])
        cost = _trade_cost("sell", fill_price, tradable)
        proceeds = tradable * fill_price - cost
        cash += proceeds
        if cash < 0.0:
            raise ValueError(
                f"内部错误/数据异常：{code} 卖出 {tradable} 份净回款为负，现金变为 {cash!r}"
            )
        _consume_lots(positions[code], today, tradable, code)
        _append_fill(
            events,
            orders,
            trades,
            today_iso,
            order_date_iso,
            code,
            "sell",
            fill_price,
            tradable,
            cost,
            TRADE_REASON_REBALANCE_SELL,
        )

    # ---- 2) 买：缺口金额 =(target_shares-held)*open 降序；并列按固定顺序 ----
    deficits: list[dict[str, Any]] = []
    for index, code in enumerate(codes):
        held = _held_shares(positions, code)
        target = target_shares[code]
        if held < target:
            deficit = target - held
            deficits.append(
                {
                    "code": code,
                    "index": index,
                    "deficit": int(deficit),
                    "gap": float(deficit) * bars[code]["open"],
                }
            )
    for candidate in sorted(deficits, key=lambda c: (-c["gap"], c["index"])):
        code = candidate["code"]
        deficit = candidate["deficit"]
        bar = bars[code]
        _append_order_generated(events, today_iso, order_date_iso, code, "buy", deficit)
        if bar["suspended"]:
            _append_order_expired(
                events, orders, today_iso, order_date_iso, code, "buy", deficit, _FAIL_SUSPENDED
            )
            continue
        if _limit_up_blocked(bar["open"], bar["prev_close"]):
            _append_order_expired(
                events, orders, today_iso, order_date_iso, code, "buy", deficit, _FAIL_LIMIT_UP
            )
            continue
        fill_price = float(bar["open"])
        affordable = _max_affordable_lots(cash, target_cash, fill_price, deficit)
        fill = min(int(deficit), int(affordable))
        if fill < LOT_SIZE:
            _append_order_expired(
                events,
                orders,
                today_iso,
                order_date_iso,
                code,
                "buy",
                deficit,
                _FAIL_INSUFFICIENT_CASH,
            )
            continue
        outflow = fill * fill_price + _trade_cost("buy", fill_price, fill)
        # 浮点复核：_max_affordable_lots 已保证；这里再守一次“现金地板是硬下界”。
        if cash - outflow < target_cash:
            fill = _max_affordable_lots(cash, target_cash, fill_price, fill)
            if fill < LOT_SIZE:
                _append_order_expired(
                    events,
                    orders,
                    today_iso,
                    order_date_iso,
                    code,
                    "buy",
                    deficit,
                    _FAIL_INSUFFICIENT_CASH,
                )
                continue
            outflow = fill * fill_price + _trade_cost("buy", fill_price, fill)
        cash -= outflow
        positions[code].append(
            {"buy_date": today_iso, "shares": int(fill), "cost": float(outflow)}
        )
        _append_fill(
            events,
            orders,
            trades,
            today_iso,
            order_date_iso,
            code,
            "buy",
            fill_price,
            fill,
            float(outflow - fill * fill_price),
            TRADE_REASON_REBALANCE_BUY,
        )
    return cash


# ---------------------------------------------------------------- 执行：新钱投入


def _invest_new_cash(
    config: PermanentConfig,
    cash: float,
    positions: dict[str, list[dict]],
    bars: Mapping[str, Mapping[str, Any]],
    today_iso: str,
    trade_reason: str,
    events: list[dict],
    trades: list[dict],
) -> float:
    """首日/贡献日：只买不卖，按目标缺口降序买整手，扣成本后现金 >= target_cash。

    - ``equity_open = cash + Σ shares_i*open_i``（含刚记入的新钱）。
    - ``target_cash = core_targets["cash"] * equity_open``；现金 <= 目标 → 不买。
    - 目标缺口 ``gap_i = w_i*equity_open - held_i*open_i``；正缺口才考虑；
      可买整手 = ``floor(gap_i / (open_i*100))``，再受现金地板约束。
    - 因停牌/涨停/现金地板未能买入的正缺口腿记 ``trade_skipped``（不产生 orders）。
    """
    core_targets = config.core_targets
    codes = config.etf_codes
    equity_open = cash + sum(
        _held_shares(positions, code) * bars[code]["open"] for code in codes
    )
    target_cash = core_targets["cash"] * equity_open
    if not (cash > target_cash):
        # 严格“高于目标才花超额”：相等或低于时新钱全部留在现金。
        return cash

    candidates: list[dict[str, Any]] = []
    for index, code in enumerate(codes):
        price = bars[code]["open"]
        gap = core_targets[code] * equity_open - _held_shares(positions, code) * price
        if gap <= 0.0:
            continue
        desired = _floor_lots(gap / (price * LOT_SIZE)) * LOT_SIZE
        if desired <= 0:
            continue  # 缺口不足一手：静默跳过，尝试下一项
        candidates.append(
            {"code": code, "index": index, "gap": float(gap), "desired": int(desired)}
        )

    for candidate in sorted(candidates, key=lambda c: (-c["gap"], c["index"])):
        code = candidate["code"]
        desired = candidate["desired"]
        bar = bars[code]
        if bar["suspended"]:
            _append_trade_skipped(events, today_iso, code, desired, _FAIL_SUSPENDED, trade_reason)
            continue
        if _limit_up_blocked(bar["open"], bar["prev_close"]):
            _append_trade_skipped(events, today_iso, code, desired, _FAIL_LIMIT_UP, trade_reason)
            continue
        fill_price = float(bar["open"])
        affordable = _max_affordable_lots(cash, target_cash, fill_price, desired)
        fill = min(desired, int(affordable))
        if fill < LOT_SIZE:
            _append_trade_skipped(
                events, today_iso, code, desired, _FAIL_INSUFFICIENT_CASH, trade_reason
            )
            continue
        outflow = fill * fill_price + _trade_cost("buy", fill_price, fill)
        if cash - outflow < target_cash:
            fill = _max_affordable_lots(cash, target_cash, fill_price, fill)
            if fill < LOT_SIZE:
                _append_trade_skipped(
                    events, today_iso, code, desired, _FAIL_INSUFFICIENT_CASH, trade_reason
                )
                continue
            outflow = fill * fill_price + _trade_cost("buy", fill_price, fill)
        cash -= outflow
        positions[code].append(
            {"buy_date": today_iso, "shares": int(fill), "cost": float(outflow)}
        )
        _append_direct_trade(
            events,
            trades,
            today_iso,
            code,
            "buy",
            fill_price,
            fill,
            float(outflow - fill * fill_price),
            trade_reason,
        )
    return cash


# ---------------------------------------------------------------- 主入口


def _new_rebalance_intent(
    order_date_iso: str, months_outside_band: int, max_wait_months: int
) -> dict[str, Any]:
    """月末触发时写入 ``pending_orders`` 的唯一 intent（不含股数/价格）。"""
    return {
        "intent": PENDING_INTENT_FULL_REBALANCE,
        "order_date": order_date_iso,
        "reason": _REASON_REBALANCE_TRIGGERED,
        "months_outside_band": int(months_outside_band),
        "max_wait_months": int(max_wait_months),
    }


def step_permanent_day(
    config: PermanentConfig, state: PermanentState, day: DayData
) -> StepOutput:
    """推进永久组合核心一个指数交易日；不修改 ``config`` / ``state`` / ``day``。

    算法（顺序固定，详见模块 docstring）：

    1. **校验** 全部输入（状态、行情、日期、rate）。NaN/缺行/缺字段硬失败；
       停牌仅限 ``volume<=0/NaN/None`` 或 ``tradestatus==0``。
    2. **日初计息**：``cash *= (1 + day.cash_yield_rate)``，对 prior cash；
       仅在 rate != 0 且旧现金 != 0 时记 ``cash_yield`` 事件。
    3. **开盘撮合 pending**（若有）：仅 ``full_rebalance`` intent；
       ``order_date < today``；按开盘价/开盘权益计算目标股数；先卖后买；
       逐腿记 orders + 事件；随后清空 pending（被拒不顺延）。
    4. **开盘现金流入**：``is_first_day`` 且 ``initial_capital > 0`` → 记录
       ``initial`` 现金流（**不再加钱**，调用方须已把初始资金放进 state.cash
       且校验 ``state.cash >= initial_capital``）；``is_contribution_day`` 且
       ``monthly_core > 0`` → 加 ``monthly_core`` 并记录 ``contribution``。
    5. **新钱投入**：仅当当日确有新增现金（initial 或 contribution）时执行：
       现金 > 目标现金才按缺口降序买整手，只买不卖，现金地板硬约束。
    6. **收盘盯市**：按 close 计算 stock/bond/gold 市值与权益、权重、权益行。
    7. **月末**：越界才 ``months_outside_band += 1``，否则清零；count 达到
       ``max_wait_months`` 且仍越界 → 写入一条 ``full_rebalance`` pending
       intent（次日开盘执行）；记录 month_end_check / boundary_breach /
       rebalance_triggered 事件。开盘再平衡执行不重置计数。

    Returns:
        ``StepOutput``，字段与全部行/事件契约见模块 docstring。
    """
    if not isinstance(config, PermanentConfig):
        raise TypeError(f"config 必须是 PermanentConfig，收到 {type(config).__name__}")
    if not isinstance(state, PermanentState):
        raise TypeError(f"state 必须是 PermanentState，收到 {type(state).__name__}")
    if not isinstance(day, DayData):
        raise TypeError(f"day 必须是 DayData，收到 {type(day).__name__}")

    # ---- 1) 校验（全部在执行前完成；失败不产生半截输出、不改输入） ----
    today = _parse_date(day.trade_date, "DayData.trade_date")
    today_iso = _iso(today)
    rate = _parse_cash_yield_rate(day.cash_yield_rate)
    is_first_day = bool(day.is_first_day)
    is_contribution_day = bool(day.is_contribution_day)
    is_month_end = bool(day.is_month_end)
    if is_first_day and config.initial_capital > 0.0:
        # 契约：初始资金已由调用方种子到 state.cash；step 只记录不再加钱。
        # 这里在日初计息前校验，避免负利率把“足额种子”误判为不足。
        seeded_cash = _nonneg_real(state.cash, "state.cash")
        if seeded_cash + _TOL < config.initial_capital:
            raise ValueError(
                "is_first_day 且 initial_capital > 0 时，state.cash 必须已包含 initial_capital "
                f"（{config.initial_capital!r}）；收到 state.cash={seeded_cash!r}。"
                "step_permanent_day 只记录 initial 现金流，不会重复加钱。"
            )
    cash = _nonneg_real(state.cash, "state.cash")
    months_raw = state.months_outside_band
    if isinstance(months_raw, bool) or not isinstance(months_raw, numbers.Integral):
        raise ValueError(f"state.months_outside_band 必须是非负整数，收到 {months_raw!r}")
    months = int(months_raw)
    if months < 0:
        raise ValueError(f"state.months_outside_band 不能为负，收到 {months_raw!r}")
    positions = _normalize_positions(config, state.positions)
    pending = _normalize_pending(state.pending_orders, today)
    bars = _normalize_bars(config, day.bars)

    events: list[dict] = []
    trades: list[dict] = []
    orders: list[dict] = []
    cashflows: list[dict] = []

    # ---- 2) 日初计息（prior cash；在开盘撮合与新钱之前） ----
    if rate != 0.0 and cash != 0.0:
        cash_before = cash
        cash = cash_before * (1.0 + rate)
        if not math.isfinite(cash) or cash < 0.0:
            raise ValueError(f"现金计息结果无效：{cash_before!r} * (1 + {rate!r}) = {cash!r}")
        events.append(
            {
                "date": today_iso,
                "type": "cash_yield",
                "rate": rate,
                "cash_before": float(cash_before),
                "amount": float(cash - cash_before),
                "cash_after": float(cash),
            }
        )

    # ---- 3) 开盘撮合上一日 pending 的完整再平衡（在新钱之前） ----
    if pending:
        intent = pending[0]
        order_date_iso = intent["order_date"]
        cash = _execute_full_rebalance(
            config,
            cash,
            positions,
            bars,
            today_iso,
            today,
            order_date_iso,
            events,
            trades,
            orders,
        )
        pending = []

    # ---- 4) 开盘外部现金流：initial（只记录，不加钱）/ contribution（加钱） ----
    initial_recorded = False
    contribution_added = 0.0
    if is_first_day and config.initial_capital > 0.0:
        initial_amount = float(config.initial_capital)
        cashflows.append({"date": today_iso, "kind": "initial", "amount": initial_amount})
        events.append(
            {
                "date": today_iso,
                "type": "initial",
                "amount": initial_amount,
                "cash_after": float(cash),
            }
        )
        initial_recorded = True
    if is_contribution_day and config.monthly_core > 0.0:
        contribution_amount = float(config.monthly_core)
        cash += contribution_amount
        contribution_added = contribution_amount
        cashflows.append(
            {"date": today_iso, "kind": "contribution", "amount": contribution_amount}
        )
        events.append(
            {
                "date": today_iso,
                "type": "contribution",
                "amount": contribution_amount,
                "cash_after": float(cash),
            }
        )

    # ---- 5) 首日/贡献日：把高于现金目标的新钱按缺口降序投入（只买不卖） ----
    if initial_recorded or contribution_added > 0.0:
        invest_reason = (
            TRADE_REASON_INITIAL_BUY if initial_recorded else TRADE_REASON_CONTRIBUTION_BUY
        )
        cash = _invest_new_cash(
            config,
            cash,
            positions,
            bars,
            today_iso,
            invest_reason,
            events,
            trades,
        )

    # ---- 6) 收盘盯市 ----
    values: dict[str, float] = {cls: 0.0 for cls in BROAD_CLASSES}
    for code in config.etf_codes:
        values[ASSET_CLASS_BY_CODE[code]] += _held_shares(positions, code) * bars[code]["close"]
    values["cash"] = cash
    equity = values["cash"] + values["stock"] + values["bond"] + values["gold"]
    if not math.isfinite(equity) or equity < 0.0:
        raise ValueError(f"收盘权益无效：{equity!r}")
    if equity > 0.0:
        weights = {cls: float(values[cls] / equity) for cls in BROAD_CLASSES}
    else:
        # 零资本日（0 起点且无入金）：没有配置可言 → 权重记 0.0，不当作越界。
        weights = {cls: 0.0 for cls in BROAD_CLASSES}
    equity_row: dict[str, Any] = {
        "date": today_iso,
        "cash": float(cash),
        "stock_value": float(values["stock"]),
        "bond_value": float(values["bond"]),
        "gold_value": float(values["gold"]),
        "equity": float(equity),
        "stock_weight": float(weights["stock"]),
        "bond_weight": float(weights["bond"]),
        "gold_weight": float(weights["gold"]),
        "cash_weight": float(weights["cash"]),
    }

    # ---- 7) 月末边界检查 / 连续越界计数 / 触发次日完整再平衡 ----
    if is_month_end:
        previous_months = months
        breaches: list[dict[str, Any]] = []
        if equity > 0.0:
            for cls in BROAD_CLASSES:
                weight = weights[cls]
                if weight < config.band_low:
                    breaches.append(
                        {"asset_class": cls, "weight": float(weight), "kind": "below_min"}
                    )
                elif weight > config.band_high:
                    breaches.append(
                        {"asset_class": cls, "weight": float(weight), "kind": "above_max"}
                    )
        outside = bool(breaches)
        months = previous_months + 1 if outside else 0
        events.append(
            {
                "date": today_iso,
                "type": "month_end_check",
                "months_outside_band": int(months),
                "previous_months_outside_band": int(previous_months),
                "outside_band": outside,
                "weights": {cls: float(weights[cls]) for cls in BROAD_CLASSES},
                "breaches": [dict(item) for item in breaches],
            }
        )
        for breach in breaches:
            events.append(
                {
                    "date": today_iso,
                    "type": "boundary_breach",
                    "asset_class": breach["asset_class"],
                    "weight": breach["weight"],
                    "band_low": float(config.band_low),
                    "band_high": float(config.band_high),
                    "kind": breach["kind"],
                    "months_outside_band": int(months),
                }
            )
        if outside and months >= config.max_wait_months:
            if pending:
                # 开盘必已消费/清空 pending；走到这里说明内部不变量被破坏。
                raise ValueError("内部状态错误：开盘后 pending_orders 仍非空，无法生成新的再平衡 intent")
            pending = [
                _new_rebalance_intent(today_iso, months, config.max_wait_months)
            ]
            events.append(
                {
                    "date": today_iso,
                    "type": "rebalance_triggered",
                    "order_date": today_iso,
                    "months_outside_band": int(months),
                    "max_wait_months": int(config.max_wait_months),
                    "reason": _REASON_REBALANCE_TRIGGERED,
                }
            )

    new_state = PermanentState(
        cash=float(cash),
        positions=positions,
        pending_orders=pending,
        months_outside_band=int(months),
    )
    return StepOutput(
        state=new_state,
        trades=trades,
        orders=orders,
        events=events,
        cashflows=cashflows,
        equity_row=equity_row,
    )


# ============================================================================
# Task 3 纯函数内核到此结束。Task 4 在下方追加：账本 IO / CLI / 回测 / TWR；
# 不得改动以上接口与语义（PermanentConfig/PermanentState/DayData/StepOutput、
# step_permanent_day、CSV 列常量与事件/订单形状）。
# ============================================================================


# ============================================================================
# Task 4：账本 IO / CLI / 回测 + TWR（追加层；不改变上方纯内核语义）
#
# 设计要点（与 task-4-brief / Task 2/3 report 对齐）：
# - 账本目录 ``<portfolio_root>/<portfolio_id>/``，默认
#   ``data/portfolio/permanent/<id>/``；文件：portfolio.json / state.json /
#   equity.csv / trades.csv / orders.csv / cashflows.csv / events.jsonl + 写操作
#   期间的排他锁 ``.lock``（操作结束即释放；init/run/ack 短暂持有）。
# - portfolio.json 保存总口径配置快照 + start_date + last_run_date +
#   trading_days + qfq_anchors（每 ETF 上次成功运行日的前复权收盘）+ 现金收益
#   来源标注；state.json 就是核心 ``PermanentState`` 的四字段 JSON。
# - equity.csv 在核心 10 列后追加 ``cash_yield``（当日日初现金利息金额，元）、
#   ``months_outside_band``（当日收盘后的连续越界月数）、``twr``（自账本起点
#   链接的累计时间加权收益率，0.05 = 5%）。trades/orders/cashflows 表头与
#   核心列常量逐一相同。
# - 每个文件用“同目录临时文件 + fsync + os.replace”原子写；一次 run 先在内存
#   中完成全部日期的 step/校验/序列化，再一次性替换全部文件；任何校验/计算
#   失败不写半截账本。启动时做一致性自检（equity 行数/末行日期/末行现金/
#   月份数与 state/portfolio 吻合、qfq 锚点齐全、缓存 TWR 可复算等）；不一致
#   则硬失败（“账本不一致（可能上次写入中断），需人工核对”）。
# - 失败（数据缺失/覆盖不足/锚点漂移/step 校验/一致性等）→ 追加恰好一条
#   ``{"date","type":"error","stage":"run","message"}`` 到 events.jsonl，不推进
#   last_run_date/state/CSV。例外：纯参数/入口错误（未知 source、cache+refresh、
#   cache 无目录、非法 portfolio_id、账本不存在、锁冲突）在加载/取数之前直接报错，
#   不写 error；显式 date 早于 start/last、非指数交易日、超出覆盖等日期校验在
#   账本加载之后 → 会写恰好一条 error（且不推进、不取数/不写账本）。
# - 幂等：显式 --date 等于 last_run_date，或默认目标日（最新指数交易日）已
#   处理过 → no-op 返回，所有文件字节不变、不追加 run 事件。
# - 首跑：从 start_date 起（首个指数交易日 >= start_date）一直补到目标日，
#   不受 10 个交易日上限约束；之后每次漏跑 ≤10 个指数交易日，超出报错。
# - 日历：指数 sh000001 为唯一权威日历。ETF 取数端点归一化为指数交易日
#   （缓存精确覆盖要求）；每个将被处理的指数交易日四个 ETF 都必须有行；缺行 /
#   open/close/prev_close 缺失或 NaN / 重复日期 / 非法 tradestatus / inf volume
#   硬失败；volume<=0、NaN、None 或 tradestatus=0 视为停牌（可盯市、不可成交）。
#   **指数缺口**：ETF 在 [首处理日, target] 内有行而指数日历缺该日 → 硬失败并
#   点名日期（不静默跳过）。**起点边界**：指数请求含起点前约 30 自然日回看
#   （cache 模式不越过缓存最小日）；start 本身是指数交易日 → 接受；非交易日仅当
#   回看覆盖（最早指数日 ≤ 回看起点+14 天）才接受；数据头部缺失/起点早于数据
#   边界 → 硬失败（不用 7 天“最近交易日”启发式静默挪后首日）。**终点**：显式
#   target / 回测 end 必须是实际且被覆盖的指数交易日；超出数据 → 报错，不缩短。
# - 贡献日：首月=账本第一个处理日（start_date 规则）；其后=每月第一个指数
#   交易日。核心月供=monthly_total*core_share（默认 4750）；主动仓 250 不经过
#   本模块。月末=该月最后一个指数交易日（由日历/自然月末规则判定）；若 run 结束
#   在“数据最后一个指数日且非自然月末”（如春节前最后交易日 2025-01-27，暂无
#   未来日历），把该日 step 前 state/flags 存入 portfolio.json["unverified_tail"]，
#   下次 run 取到更晚指数数据后若下一指数日在下月 → 重放该日 step 仅补月末检查
#   事件/pending/计数（不重复交易/现金流/权益行）；下一交易日开盘执行 pending。
# - 现金收益：日初对上一处理日收盘现金按 ``(1+y)^(Δdays/365)-1`` 计息（首日
#   rate=0）；对本次每个处理日精确调用 ``CashYield.annual_yield_on(day)``；
#   任一天缺失（或来源本就是 fallback）→ 本次全部处理日整体回退到
#   ``cash_fallback_annual_yield`` 并标 ``cash_yield_source="fallback"``，
#   不部分使用文件。portfolio.json 的 ``cash_yield_source`` 是全账本口径：
#   file / fallback / mixed（历次 run 用过不同来源时）。
# - qfq 锚点：每个 ETF 存上次成功运行日的 close；下次对同一日期新帧的 close
#   比较，``abs(now-anchor) > 1e-6*max(1, abs(anchor))``（阶段 2 同口径）→ 硬失败。
# - 严格 ``--source cache``：不触发任何网络/baostock；指数走
#   ``sources.fetch_daily(..., asset="index", source="cache")``；ETF 直接按
#   Task 2 缓存格式读取 ``<cache_dir>/etf_bs/<ex><code>.csv`` 并校验精确端点
#   （min(date)<=start 且 max(date)>=end，差 1 天也算不覆盖）；缺失/损坏直接
#   报错，不回退网络。
# - 回测：与模拟盘同一 ``step_permanent_day``；主分支（默认 0 起始 + 总月供
#   5000 → 核心 4750/月，2015-01-05~2025-03-31）与固定本金分支（100,000，
#   monthly_total=0、is_contribution_day=False）分开；TWR 见
#   ``compute_twr_metrics``；510300 基准用与分支相同的外部现金流买入持有。
# - 未做：提现、主动仓/家庭总览（Task 5/6）、exe UI、自动联网调度。
# ============================================================================

PORTFOLIO_JSON = "portfolio.json"
STATE_JSON = "state.json"
EQUITY_CSV = "equity.csv"
TRADES_CSV = "trades.csv"
ORDERS_CSV = "orders.csv"
CASHFLOWS_CSV = "cashflows.csv"
EVENTS_JSONL = "events.jsonl"
LOCK_FILE = ".lock"
LEDGER_FILES: tuple[str, ...] = (
    PORTFOLIO_JSON,
    STATE_JSON,
    EQUITY_CSV,
    TRADES_CSV,
    ORDERS_CSV,
    CASHFLOWS_CSV,
    EVENTS_JSONL,
)
# equity.csv 在核心 10 列后追加 3 列（Task 3 报告允许；equity_row 本身仍 10 列）。
LEDGER_EQUITY_COLUMNS: tuple[str, ...] = EQUITY_COLUMNS + (
    "cash_yield",
    "months_outside_band",
    "twr",
)
PORTFOLIO_SCHEMA = "bubble.permanent.portfolio.v1"
BACKTEST_SCHEMA = "bubble.permanent.backtest.v1"
DEFAULT_CACHE_DIR = PROJECT_ROOT / "data" / "cache"
MAX_CATCH_UP_DAYS = 10
FIXED_CAPITAL_INITIAL = 100000.0
DEFAULT_BACKTEST_START = "2015-01-05"
DEFAULT_BACKTEST_END = "2025-03-31"
BENCHMARK_CODE = "510300"
STRESS_YEARS: tuple[int, ...] = (2015, 2016, 2018, 2022)

_LEDGER_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$", re.ASCII)
_EVENT_TAIL = 10
_QFQ_ANCHOR_TOLERANCE = 1e-6
_CASH_YIELD_SOURCES = ("file", "fallback", "mixed")
# 起点边界判定：向指数请求/回看约 30 个自然日，看回看窗口是否被真实日历覆盖
# （首个返回指数日应在回看起点后 14 天内；可容纳周末/长假），从而区分“请求起点
# 是非交易日”与“数据头部缺失/请求起点早于数据边界”。
_LOOKBACK_CALENDAR_DAYS = 30
_LOOKBACK_TOLERANCE_DAYS = 14
_TRADE_REASONS = frozenset(
    {
        TRADE_REASON_INITIAL_BUY,
        TRADE_REASON_CONTRIBUTION_BUY,
        TRADE_REASON_REBALANCE_BUY,
        TRADE_REASON_REBALANCE_SELL,
    }
)

# 模块级别名：默认加载器通过它们调用外部模块；测试可 monkeypatch
# ``permanent.fetch_daily`` / ``permanent.fetch_etf_qfq_baostock``。
fetch_daily = sources.fetch_daily
fetch_etf_qfq_baostock = fund_data.fetch_etf_qfq_baostock


# ------------------------------------------------------------------ 小工具 / 路径 / 日期


def _require_root(portfolio_root: Any) -> Path:
    if not isinstance(portfolio_root, (str, Path)):
        raise ValueError(
            f"portfolio_root 必须是 str 或 Path，收到 {type(portfolio_root).__name__}"
        )
    return Path(portfolio_root)


def _validate_portfolio_id(portfolio_id: Any) -> str:
    if (
        not isinstance(portfolio_id, str)
        or _LEDGER_ID_PATTERN.fullmatch(portfolio_id) is None
    ):
        raise ValueError(
            f"portfolio_id 非法：{portfolio_id!r}（只允许字母/数字开头，其后为"
            "字母/数字/下划线/连字符，长度 1~64）"
        )
    return portfolio_id


def _ledger_dir_for(
    portfolio_root: Any, portfolio_id: Any, *, must_exist: bool = True
) -> tuple[Path, str]:
    root = _require_root(portfolio_root)
    pid = _validate_portfolio_id(portfolio_id)
    ledger_dir = root / pid
    if must_exist and not ledger_dir.is_dir():
        raise ValueError(f"账本不存在：{ledger_dir}（请先执行 init --portfolio {pid}）")
    return ledger_dir, pid


def _today_iso(today: Any = None) -> str:
    if today is None:
        return date.today().strftime("%Y-%m-%d")
    return _iso(_parse_date(today, "today"))


def _append_text(existing: str, lines: Sequence[str]) -> str:
    if not lines:
        return existing
    prefix = existing
    if prefix and not prefix.endswith("\n"):
        prefix += "\n"
    return prefix + "\n".join(lines) + "\n"


def _strict_json_text(payload: Any, *, what: str = "JSON") -> str:
    try:
        return (
            json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"{what} 无法序列化为严格 JSON（禁止 NaN/inf）: {exc}"
        ) from exc


def _event_json_line(event: Mapping[str, Any], *, context: str = "") -> str:
    if not isinstance(event, Mapping):
        raise ValueError(f"{context} 事件必须是 Mapping，收到 {type(event).__name__}")
    try:
        return json.dumps(dict(event), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"{context} 事件无法序列化为严格 JSON（禁止 NaN/inf）: {exc}"
        ) from exc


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


def _acquire_lock(ledger_dir: Path) -> Path:
    """在账本目录创建排他锁文件 ``.lock``（O_CREAT|O_EXCL 原子创建）。"""
    lock_path = ledger_dir / LOCK_FILE
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError as exc:
        raise ValueError(
            f"账本正被另一个进程使用（锁文件 {lock_path}）；若确认无其他进程在运行"
            "（例如上次异常退出留下了残留锁），请人工核对后手动删除该锁文件再重试"
        ) from exc
    try:
        payload = (
            f"pid={os.getpid()}\n"
            f"time={datetime.now().isoformat(timespec='seconds')}\n"
        )
        os.write(fd, payload.encode("utf-8"))
    finally:
        os.close(fd)
    return lock_path


def _release_lock(lock_path: Path) -> None:
    try:
        lock_path.unlink(missing_ok=True)
    except OSError:
        pass


def _csv_cell(value: Any, *, column: str, day_iso: str) -> str:
    """CSV 单元格文本：拒绝 NaN/inf/bool/None；浮点用完整 repr，整数原样。"""
    if value is None:
        raise ValueError(f"{day_iso} 的 {column} 不能为空（None）")
    if isinstance(value, bool):
        raise ValueError(f"{day_iso} 的 {column} 不能是布尔值：{value!r}")
    if isinstance(value, numbers.Integral):
        return str(int(value))
    if isinstance(value, numbers.Real):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"{day_iso} 的 {column} 必须为有限数值，收到 {value!r}")
        return repr(number)
    return str(value)


def _csv_line(columns: Sequence[str], row: Mapping[str, Any], day_iso: str) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([_csv_cell(row[col], column=col, day_iso=day_iso) for col in columns])
    return buf.getvalue().rstrip("\n")


def _series_dates(raw: pd.Series, label: str) -> pd.Series:
    """把 DataFrame 的 date 列规范化为无时区、午夜、datetime64[ns]；拒绝数值/布尔/NaT/时区。"""
    if pd.api.types.is_bool_dtype(raw.dtype) or pd.api.types.is_numeric_dtype(
        raw.dtype
    ):
        raise ValueError(
            f"{label} 的 date 列必须是日期或日期字符串（不接受数值/布尔），"
            f"收到 dtype={raw.dtype}"
        )
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            parsed = pd.to_datetime(raw, errors="raise")
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"{label} 的 date 列无法解析为日期：{exc}") from exc
    if isinstance(parsed.dtype, pd.DatetimeTZDtype):
        raise ValueError(f"{label} 的 date 列不能带时区：dtype={parsed.dtype}")
    parsed = parsed.astype("datetime64[ns]")
    if bool(parsed.isna().any()):
        raise ValueError(f"{label} 的 date 列存在缺失/NaT")
    return parsed.dt.normalize()


def _iso_date_list(ts: pd.Timestamp) -> str:
    return f"{ts:%Y-%m-%d}"


# ------------------------------------------------------------------ 账本读写基础 / 一致性


def _read_json_file(path: Path, label: str) -> Any:
    if not path.is_file():
        raise ValueError(f"账本缺少 {label}：{path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
        raise ValueError(f"账本 {label} 无法解析：{path}（{exc}）") from exc


def _config_from_snapshot(snapshot: Any) -> PermanentConfig:
    if not isinstance(snapshot, Mapping):
        raise ValueError(
            f"portfolio.json 的 config 快照必须是 Mapping，收到 {type(snapshot).__name__}"
        )
    unknown = sorted(set(snapshot) - _CONFIG_FIELDS)
    if unknown:
        raise ValueError(f"portfolio.json 的 config 快照含未知键：{unknown}")
    try:
        return PermanentConfig(**dict(snapshot))
    except TypeError as exc:
        raise ValueError(f"portfolio.json 的 config 快照非法：{exc}") from exc


def _state_payload(state: PermanentState) -> dict[str, Any]:
    """PermanentState → state.json 四字段 JSON（positions 始终含全部 ETF 代码）。"""
    return {
        "cash": float(state.cash),
        "positions": copy.deepcopy(state.positions),
        "pending_orders": copy.deepcopy(state.pending_orders),
        "months_outside_band": int(state.months_outside_band),
    }


def _state_from_payload(payload: Any, config: PermanentConfig) -> PermanentState:
    if not isinstance(payload, Mapping):
        raise ValueError("state.json 顶层必须是 JSON object")
    expected = {"cash", "positions", "pending_orders", "months_outside_band"}
    if set(payload) != expected:
        raise ValueError(
            f"state.json 键集非法：期望 {sorted(expected)}，实际 {sorted(payload)}"
        )
    cash = _nonneg_real(payload["cash"], "state.cash")
    positions = _normalize_positions(config, payload["positions"])
    raw_pending = payload["pending_orders"]
    if not isinstance(raw_pending, list):
        raise ValueError("state.pending_orders 必须是 list")
    if len(raw_pending) > 1:
        raise ValueError(
            f"state.pending_orders 至多允许 1 条 full_rebalance intent，收到 {len(raw_pending)} 条"
        )
    pending: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_pending):
        label = f"state.pending_orders[{index}]"
        if not isinstance(raw, Mapping):
            raise ValueError(f"{label} 必须是 intent Mapping，收到 {raw!r}")
        if raw.get("intent") != PENDING_INTENT_FULL_REBALANCE:
            raise ValueError(f"{label}.intent 非法：{raw.get('intent')!r}")
        if "order_date" not in raw:
            raise ValueError(f"{label} 缺少 order_date")
        order_ts = _parse_date(raw["order_date"], f"{label}.order_date")
        copied = copy.deepcopy(dict(raw))
        copied["order_date"] = _iso(order_ts)
        pending.append(copied)
    months_raw = payload["months_outside_band"]
    if (
        isinstance(months_raw, bool)
        or not isinstance(months_raw, numbers.Integral)
        or int(months_raw) < 0
    ):
        raise ValueError(
            f"state.months_outside_band 必须是非负整数，收到 {months_raw!r}"
        )
    return PermanentState(
        cash=cash,
        positions=positions,
        pending_orders=pending,
        months_outside_band=int(months_raw),
    )


def _load_portfolio_payload(ledger_dir: Path, portfolio_id: str) -> dict[str, Any]:
    payload = _read_json_file(ledger_dir / PORTFOLIO_JSON, PORTFOLIO_JSON)
    if not isinstance(payload, Mapping):
        raise ValueError("portfolio.json 顶层必须是 JSON object")
    required = (
        "schema",
        "portfolio_id",
        "created_date",
        "start_date",
        "last_run_date",
        "trading_days",
        "config",
        "qfq_anchors",
    )
    missing = [key for key in required if key not in payload]
    if missing:
        raise ValueError(f"portfolio.json 缺少字段：{missing}")
    if payload["schema"] != PORTFOLIO_SCHEMA:
        raise ValueError(
            f"portfolio.json schema 不支持：{payload['schema']!r}（期望 {PORTFOLIO_SCHEMA!r}）"
        )
    if payload["portfolio_id"] != portfolio_id:
        raise ValueError(
            f"portfolio.json 的 portfolio_id={payload['portfolio_id']!r} 与目录/请求 "
            f"{portfolio_id!r} 不一致"
        )
    for key in ("created_date", "start_date"):
        value = payload[key]
        if not isinstance(value, str):
            raise ValueError(f"portfolio.json 的 {key} 必须是 YYYY-MM-DD 字符串")
        if _iso(_parse_date(value, f"portfolio.{key}")) != value:
            raise ValueError(f"portfolio.json 的 {key} 必须是规范 YYYY-MM-DD，收到 {value!r}")
    last = payload["last_run_date"]
    if last is not None:
        if not isinstance(last, str):
            raise ValueError("portfolio.json 的 last_run_date 必须是 YYYY-MM-DD 或 null")
        if _iso(_parse_date(last, "portfolio.last_run_date")) != last:
            raise ValueError(f"portfolio.json 的 last_run_date 非法：{last!r}")
    trading_days = payload["trading_days"]
    if (
        isinstance(trading_days, bool)
        or not isinstance(trading_days, numbers.Integral)
        or int(trading_days) < 0
    ):
        raise ValueError(
            f"portfolio.json 的 trading_days 必须是非负整数，收到 {trading_days!r}"
        )
    if not isinstance(payload["qfq_anchors"], Mapping):
        raise ValueError("portfolio.json 的 qfq_anchors 必须是 Mapping")
    source = payload.get("cash_yield_source")
    if source is not None and source not in _CASH_YIELD_SOURCES:
        raise ValueError(f"portfolio.json 的 cash_yield_source 非法：{source!r}")
    return dict(payload)


def _read_ledger_frame(
    path: Path, columns: Sequence[str], label: str
) -> pd.DataFrame:
    if not path.is_file():
        raise ValueError(f"账本缺少 {label}：{path}")
    try:
        df = pd.read_csv(
            path, dtype={"date": str, "order_date": str, "exec_date": str}
        )
    except pd.errors.EmptyDataError as exc:
        raise ValueError(f"账本 {label} 为空（缺少表头）：{path}") from exc
    except (pd.errors.ParserError, UnicodeDecodeError, OSError, ValueError) as exc:
        raise ValueError(f"账本 {label} 无法读取：{path}（{exc}）") from exc
    if list(df.columns) != list(columns):
        raise ValueError(
            f"账本 {label} 表头非法：期望 {list(columns)}，实际 {list(df.columns)}（{path}）"
        )
    return df


def _read_events_file(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise ValueError(f"账本缺少 {EVENTS_JSONL}：{path}")
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError) as exc:
        raise ValueError(f"账本 events.jsonl 无法读取：{path}（{exc}）") from exc
    events: list[dict[str, Any]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"账本 events.jsonl 第 {lineno} 行不是合法 JSON：{path}（{exc}）"
            ) from exc
        if not isinstance(event, dict):
            raise ValueError(f"账本 events.jsonl 第 {lineno} 行必须是 JSON object")
        events.append(event)
    return events


def unhandled_error_events(
    events: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """最后一个 ``error_ack`` 之后仍存在的 ``error`` 事件（即未处理错误）。"""
    last_ack = -1
    for index, event in enumerate(events):
        if isinstance(event, Mapping) and event.get("type") == "error_ack":
            last_ack = index
    out: list[dict[str, Any]] = []
    for event in events[last_ack + 1 :]:
        if isinstance(event, Mapping) and event.get("type") == "error":
            out.append(dict(event))
    return out


def _equity_rows_from_frame(
    equity: pd.DataFrame, label: str = "equity.csv"
) -> list[dict[str, Any]]:
    """把 equity.csv 解析为带类型的行；日期必须为规范 ISO；数值非法报错。"""
    rows: list[dict[str, Any]] = []
    for index, raw in enumerate(equity.to_dict("records")):
        day = raw.get("date")
        if not isinstance(day, str) or not day:
            raise ValueError(f"{label} 第 {index + 2} 行的 date 非法：{day!r}")
        if _iso(_parse_date(day, f"{label}.date")) != day:
            raise ValueError(f"{label} 第 {index + 2} 行的 date 不是规范 YYYY-MM-DD：{day!r}")
        row: dict[str, Any] = {"date": day}
        for col in (
            "cash",
            "stock_value",
            "bond_value",
            "gold_value",
            "equity",
            "stock_weight",
            "bond_weight",
            "gold_weight",
            "cash_weight",
            "cash_yield",
            "twr",
        ):
            row[col] = _finite_real(raw.get(col), f"{label} {day} 的 {col}")
        months = raw.get("months_outside_band")
        if isinstance(months, bool) or not isinstance(months, numbers.Integral) or int(months) < 0:
            raise ValueError(
                f"{label} {day} 的 months_outside_band 必须是非负整数，收到 {months!r}"
            )
        row["months_outside_band"] = int(months)
        rows.append(row)
    return rows


def _check_consistency(
    ledger_dir: Path,
    payload: Mapping[str, Any],
    config: PermanentConfig,
    state: PermanentState,
    equity: pd.DataFrame,
    trades: pd.DataFrame,
    orders: pd.DataFrame,
    cashflows: pd.DataFrame,
    events: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """启动一致性自检；返回解析后的 equity 行列表。不一致 → ValueError。"""
    prefix = "账本不一致（可能上次写入中断），需人工核对"

    def fail(message: str) -> None:
        raise ValueError(f"{prefix}：{message}（{ledger_dir}）")

    start_ts = _parse_date(payload["start_date"], "start_date")
    last_iso = payload["last_run_date"]
    last_ts = _parse_date(last_iso, "last_run_date") if last_iso is not None else None
    trading_days = int(payload["trading_days"])
    n = len(equity)
    if n != trading_days:
        fail(f"equity.csv 行数 {n} 与 portfolio.trading_days {trading_days} 不一致")
    try:
        eq_rows = _equity_rows_from_frame(equity)
    except (ValueError, TypeError) as exc:
        fail(f"equity.csv 内容非法：{exc}")
        raise AssertionError("unreachable")  # pragma: no cover
    eq_dates = [row["date"] for row in eq_rows]
    for day in eq_dates:
        if _parse_date(day, "equity.date") < start_ts:
            fail(f"equity.csv 含早于 start_date {payload['start_date']} 的日期 {day}")
    for prev, cur in zip(eq_dates, eq_dates[1:]):
        if cur <= prev:
            fail(f"equity.csv 日期不是严格递增：{prev} -> {cur}")
    for offset, row in enumerate(eq_rows):
        expected = (
            row["cash"] + row["stock_value"] + row["bond_value"] + row["gold_value"]
        )
        tol = 1e-6 * max(1.0, abs(row["equity"]))
        if abs(row["equity"] - expected) > tol:
            fail(
                f"第 {offset + 2} 行 equity={row['equity']!r} 与 cash+stock+bond+gold="
                f"{expected!r} 不一致"
            )
        for col in ("cash", "stock_value", "bond_value", "gold_value", "cash_yield"):
            if row[col] < -1e-9:
                fail(f"{row['date']} 的 {col} 为负：{row[col]!r}")
        weights = [
            row["stock_weight"],
            row["bond_weight"],
            row["gold_weight"],
            row["cash_weight"],
        ]
        if row["equity"] > 0:
            if abs(sum(weights) - 1.0) > 1e-6:
                fail(f"{row['date']} 的四类权重合计 {sum(weights)!r} 不等于 1")
        elif any(abs(w) > 1e-12 for w in weights):
            fail(f"{row['date']} 权益为 0 但权重非 0：{weights!r}")
    if last_iso is None:
        if n != 0:
            fail("portfolio.last_run_date 为空但 equity.csv 非空")
    else:
        if n == 0:
            fail(f"portfolio.last_run_date={last_iso} 但 equity.csv 为空")
        if eq_dates[-1] != last_iso:
            fail(
                f"equity.csv 末行日期 {eq_dates[-1]} 与 portfolio.last_run_date "
                f"{last_iso} 不一致"
            )
        last_row = eq_rows[-1]
        if abs(last_row["cash"] - state.cash) > 1e-6 * max(1.0, abs(state.cash)):
            fail(
                f"state.cash={state.cash!r} 与 equity.csv 末行 cash={last_row['cash']!r} 不一致"
            )
        if last_row["months_outside_band"] != state.months_outside_band:
            fail(
                f"state.months_outside_band={state.months_outside_band} 与 equity.csv 末行 "
                f"{last_row['months_outside_band']} 不一致"
            )
    # qfq 锚点齐全性（漂移比对在 run 取数后）
    anchors = payload["qfq_anchors"]
    if last_iso is None:
        if anchors:
            fail("portfolio.last_run_date 为空但 qfq_anchors 非空")
    else:
        for code in config.etf_codes:
            anchor = anchors.get(code) if isinstance(anchors, Mapping) else None
            if (
                not isinstance(anchor, Mapping)
                or anchor.get("date") != last_iso
                or "close_qfq" not in anchor
            ):
                fail(f"qfq 锚点缺失/非法（代码 {code}，锚定日应为 {last_iso}）")
            else:
                try:
                    _positive_real(anchor["close_qfq"], f"qfq_anchors[{code}].close_qfq")
                except ValueError as exc:
                    fail(f"qfq 锚点非法：{exc}")
    # 未验证尾部（下个 run 用于补检被长假/数据边界遮住的月末）形状校验
    tail = payload.get("unverified_tail")
    if tail is not None:
        if last_iso is None or not isinstance(tail, Mapping):
            fail("portfolio.unverified_tail 非法（应为 null 或含 date/state_before 的对象）")
        elif tail.get("date") != last_iso:
            fail(
                f"portfolio.unverified_tail.date={tail.get('date')!r} 与 last_run_date "
                f"{last_iso} 不一致"
            )
        else:
            for key in ("is_first_day", "is_contribution_day"):
                if not isinstance(tail.get(key), bool):
                    fail(f"portfolio.unverified_tail.{key} 必须是布尔值")
            try:
                _parse_cash_yield_rate(tail.get("cash_yield_rate"))
            except (ValueError, TypeError) as exc:
                fail(f"portfolio.unverified_tail.cash_yield_rate 非法：{exc}")
            try:
                _state_from_payload(tail.get("state_before"), config)
            except (ValueError, TypeError) as exc:
                fail(f"portfolio.unverified_tail.state_before 非法：{exc}")
    eq_set = set(eq_dates)
    # trades
    for offset, raw in enumerate(trades.to_dict("records")):
        day = str(raw.get("date"))
        if day not in eq_set:
            fail(f"trades.csv 第 {offset + 2} 行日期 {day!r} 不在 equity.csv 日期中")
        try:
            price = _positive_real(raw.get("price"), "trade.price")
            shares = raw.get("shares")
            if isinstance(shares, bool) or not isinstance(shares, numbers.Integral) or int(shares) <= 0 or int(shares) % LOT_SIZE != 0:
                raise ValueError(f"shares 非法：{shares!r}")
            _nonneg_real(raw.get("cost"), "trade.cost")
        except ValueError as exc:
            fail(f"trades.csv 第 {offset + 2} 行非法：{exc}")
        if raw.get("side") not in ("buy", "sell"):
            fail(f"trades.csv 第 {offset + 2} 行 side 非法：{raw.get('side')!r}")
        if str(raw.get("code")) not in config.etf_codes:
            fail(f"trades.csv 第 {offset + 2} 行 code 非法：{raw.get('code')!r}")
        if raw.get("reason") not in _TRADE_REASONS:
            fail(f"trades.csv 第 {offset + 2} 行 reason 非法：{raw.get('reason')!r}")
    # orders
    for offset, raw in enumerate(orders.to_dict("records")):
        exec_day = str(raw.get("exec_date"))
        if exec_day not in eq_set:
            fail(f"orders.csv 第 {offset + 2} 行 exec_date {exec_day!r} 不在 equity.csv 日期中")
        try:
            order_ts = _parse_date(raw.get("order_date"), "order.order_date")
            exec_ts = _parse_date(exec_day, "order.exec_date")
        except ValueError as exc:
            fail(f"orders.csv 第 {offset + 2} 行日期非法：{exc}")
            raise AssertionError("unreachable")  # pragma: no cover
        if order_ts > exec_ts:
            fail(f"orders.csv 第 {offset + 2} 行 order_date 晚于 exec_date")
        shares = raw.get("shares")
        if isinstance(shares, bool) or not isinstance(shares, numbers.Integral) or int(shares) < 0 or int(shares) % LOT_SIZE != 0:
            fail(f"orders.csv 第 {offset + 2} 行 shares 非法：{shares!r}")
        if raw.get("status") not in ("filled", "expired"):
            fail(f"orders.csv 第 {offset + 2} 行 status 非法：{raw.get('status')!r}")
        if str(raw.get("code")) not in config.etf_codes:
            fail(f"orders.csv 第 {offset + 2} 行 code 非法：{raw.get('code')!r}")
        if raw.get("side") not in ("buy", "sell"):
            fail(f"orders.csv 第 {offset + 2} 行 side 非法：{raw.get('side')!r}")
    # cashflows
    initial_seen = 0
    for offset, raw in enumerate(cashflows.to_dict("records")):
        day = str(raw.get("date"))
        if day not in eq_set:
            fail(f"cashflows.csv 第 {offset + 2} 行日期 {day!r} 不在 equity.csv 日期中")
        kind = raw.get("kind")
        if kind not in ("initial", "contribution"):
            fail(f"cashflows.csv 第 {offset + 2} 行 kind 非法：{kind!r}")
        try:
            amount = _positive_real(raw.get("amount"), "cashflow.amount")
        except ValueError as exc:
            fail(f"cashflows.csv 第 {offset + 2} 行非法：{exc}")
            amount = 0.0
        if kind == "initial":
            initial_seen += 1
            if initial_seen > 1 or day != eq_dates[0]:
                fail("cashflows.csv 的 initial 只允许在首个交易日出现一次")
    # events 基本形状 / 日期
    for offset, event in enumerate(events):
        if not isinstance(event, Mapping):
            fail(f"events.jsonl 第 {offset + 1} 行不是 object")
        if not isinstance(event.get("type"), str) or not event["type"]:
            fail(f"events.jsonl 第 {offset + 1} 行缺少 type")
        try:
            _parse_date(event.get("date"), "event.date")
        except ValueError as exc:
            fail(f"events.jsonl 第 {offset + 1} 行 date 非法：{exc}")
    # 缓存 twr 必须能由 equity + cashflows 复算（发现手改/半截写入）
    if eq_rows:
        try:
            recomputed = compute_twr_metrics(
                [{"date": r["date"], "equity": r["equity"]} for r in eq_rows],
                [
                    {"date": str(r["date"]), "kind": str(r["kind"]), "amount": float(r["amount"])}
                    for r in cashflows.to_dict("records")
                ],
            )
        except (ValueError, TypeError) as exc:
            fail(f"无法用 equity.csv + cashflows.csv 复算 TWR：{exc}")
            raise AssertionError("unreachable")  # pragma: no cover
        daily = recomputed["daily"]
        for row, calc in zip(eq_rows, daily):
            if abs(row["twr"] - calc["twr"]) > 1e-9 * max(1.0, abs(calc["twr"])):
                fail(
                    f"{row['date']} 的 twr={row['twr']!r} 与按现金流复算的 {calc['twr']!r} 不一致"
                )
    return eq_rows


def _load_ledger(
    portfolio_root: Any, portfolio_id: Any, *, check_consistency: bool = True
) -> dict[str, Any]:
    ledger_dir, pid = _ledger_dir_for(portfolio_root, portfolio_id, must_exist=True)
    missing = [name for name in LEDGER_FILES if not (ledger_dir / name).is_file()]
    if missing:
        raise ValueError(f"账本缺少文件 {missing}：{ledger_dir}（请人工核对，不要手改账本）")
    payload = _load_portfolio_payload(ledger_dir, pid)
    config = _config_from_snapshot(payload["config"])
    state = _state_from_payload(_read_json_file(ledger_dir / STATE_JSON, STATE_JSON), config)
    equity = _read_ledger_frame(ledger_dir / EQUITY_CSV, LEDGER_EQUITY_COLUMNS, EQUITY_CSV)
    trades = _read_ledger_frame(ledger_dir / TRADES_CSV, TRADE_COLUMNS, TRADES_CSV)
    orders = _read_ledger_frame(ledger_dir / ORDERS_CSV, ORDER_COLUMNS, ORDERS_CSV)
    cashflows = _read_ledger_frame(ledger_dir / CASHFLOWS_CSV, CASHFLOW_COLUMNS, CASHFLOWS_CSV)
    events = _read_events_file(ledger_dir / EVENTS_JSONL)
    eq_rows: list[dict[str, Any]] = []
    if check_consistency:
        eq_rows = _check_consistency(
            ledger_dir, payload, config, state, equity, trades, orders, cashflows, events
        )
    else:
        eq_rows = _equity_rows_from_frame(equity)
    return {
        "ledger_dir": ledger_dir,
        "portfolio_id": pid,
        "portfolio": payload,
        "config": config,
        "state": state,
        "equity": equity,
        "trades": trades,
        "orders": orders,
        "cashflows": cashflows,
        "events": events,
        "equity_rows": eq_rows,
    }


# ------------------------------------------------------------------ init


def _initial_portfolio_payload(
    *,
    portfolio_id: str,
    created_date: str,
    start_date: str,
    config: PermanentConfig,
) -> dict[str, Any]:
    return {
        "schema": PORTFOLIO_SCHEMA,
        "portfolio_id": portfolio_id,
        "created_date": created_date,
        "start_date": start_date,
        "last_run_date": None,
        "trading_days": 0,
        "config": config.to_dict(),
        "qfq_anchors": {},
        "cash_yield_source": None,
        "cash_yield_last_run_source": None,
        "cash_yield_sources_used": [],
        "cash_yield_fallback_annual_yield": float(config.cash_fallback_annual_yield),
        "cash_yield_path": None,
        "cash_yield_last_run_missing_dates": [],
        "unverified_tail": None,
    }


def init_portfolio(
    portfolio_root: str | Path,
    portfolio_id: str,
    *,
    start_date: Any,
    config_path: str | Path | None = None,
    initial_capital: float = 0.0,
    today: Any = None,
) -> dict[str, Any]:
    """创建永久组合核心账本（不自动创建真实账本；调用方显式指定根目录）。

    ``initial_capital`` 是 **核心层** 初始资金（总初始资金 × 95%，若家庭层有
    初始资金拆分；本模块不做 95/5 拆分）。它既写入 config 快照也种子化
    ``state.cash``；首次 run 的 ``initial`` 现金流金额就是它（核心层 100% 入
    核心，不再乘 95%）。``start_date`` 是账本起点（可非交易日；首次 run 取
    其后第一个指数交易日作为首日/首月贡献日）。

    返回摘要 dict；重复目录/非法参数抛 ValueError；配置文件不存在保持
    FileNotFoundError。创建失败会清理本次新建的目录。``init`` 不创建/不持有
    ``.lock``；``.lock`` 仅在 run/ack-error 写操作期间短暂存在（结束即删除）。
    """
    root = _require_root(portfolio_root)
    pid = _validate_portfolio_id(portfolio_id)
    if start_date is None:
        raise ValueError("start_date 必填（YYYYMMDD 或 YYYY-MM-DD）")
    start_ts = _parse_date(start_date, "start_date")
    capital = _nonneg_real(initial_capital, "initial_capital")
    created = _today_iso(today)
    config = load_permanent_config(
        config_path if config_path is not None else DEFAULT_CONFIG_PATH
    )
    snapshot = config.to_dict()
    snapshot["initial_capital"] = capital
    config = _config_from_snapshot(snapshot)
    ledger_dir = root / pid
    if ledger_dir.exists():
        raise ValueError(f"账本已存在，拒绝覆盖：{ledger_dir}")
    root.mkdir(parents=True, exist_ok=True)
    try:
        ledger_dir.mkdir(parents=False, exist_ok=False)
    except FileExistsError as exc:
        raise ValueError(f"账本已存在，拒绝覆盖：{ledger_dir}") from exc
    state = PermanentState(
        cash=capital,
        positions={code: [] for code in config.etf_codes},
        pending_orders=[],
        months_outside_band=0,
    )
    payload = _initial_portfolio_payload(
        portfolio_id=pid,
        created_date=created,
        start_date=_iso(start_ts),
        config=config,
    )
    header_files = (
        (EQUITY_CSV, list(LEDGER_EQUITY_COLUMNS)),
        (TRADES_CSV, list(TRADE_COLUMNS)),
        (ORDERS_CSV, list(ORDER_COLUMNS)),
        (CASHFLOWS_CSV, list(CASHFLOW_COLUMNS)),
    )
    try:
        _atomic_write_text(ledger_dir / STATE_JSON, _strict_json_text(_state_payload(state)))
        _atomic_write_text(
            ledger_dir / PORTFOLIO_JSON, _strict_json_text(payload, what="portfolio.json")
        )
        for name, columns in header_files:
            _atomic_write_text(ledger_dir / name, ",".join(columns) + "\n")
        _atomic_write_text(ledger_dir / EVENTS_JSONL, "")
    except BaseException:
        shutil.rmtree(ledger_dir, ignore_errors=True)
        raise
    return {
        "portfolio_id": pid,
        "portfolio_dir": str(ledger_dir),
        "portfolio_root": str(root),
        "start_date": _iso(start_ts),
        "initial_capital": capital,
        "created_date": created,
        "config": config.to_dict(),
        "files": list(LEDGER_FILES),
    }


# ------------------------------------------------------------------ ack-error


def _append_error_event(ledger_dir: Path, date_iso: str, exc: BaseException) -> None:
    """失败时向 events.jsonl 追加恰好一条 ``error`` 事件；不改其它文件。"""
    event = {
        "date": date_iso,
        "type": "error",
        "stage": "run",
        "message": str(exc),
    }
    try:
        path = ledger_dir / EVENTS_JSONL
        old = path.read_text(encoding="utf-8") if path.is_file() else ""
        text = _append_text(old, [_event_json_line(event, context="error")])
        _atomic_write_text(path, text)
    except Exception:
        # 记录失败本身不掩盖原始异常，也不重试（避免同一失败重复追加）。
        pass


def ack_portfolio_error(
    portfolio_root: str | Path,
    portfolio_id: str,
    *,
    today: Any = None,
) -> dict[str, Any]:
    """确认账本当前全部未处理错误事件（追加一条 error_ack，幂等）。

    在账本目录持有 ``.lock``；没有未处理错误时不追加任何事件、字节不变。
    """
    ledger_dir, pid = _ledger_dir_for(portfolio_root, portfolio_id, must_exist=True)
    today_iso = _today_iso(today)
    lock_path = _acquire_lock(ledger_dir)
    try:
        _load_portfolio_payload(ledger_dir, pid)  # 至少确认 portfolio.json 可读且匹配
        events = _read_events_file(ledger_dir / EVENTS_JSONL)
        unhandled = unhandled_error_events(events)
        if unhandled:
            ack_event = {
                "date": today_iso,
                "type": "error_ack",
                "acked": len(unhandled),
            }
            path = ledger_dir / EVENTS_JSONL
            old = path.read_text(encoding="utf-8")
            _atomic_write_text(
                path,
                _append_text(old, [_event_json_line(ack_event, context="error_ack")]),
            )
        return {
            "portfolio_id": pid,
            "date": today_iso,
            "acked": len(unhandled),
            "acked_errors": unhandled,
        }
    finally:
        _release_lock(lock_path)


# ------------------------------------------------------------------ status（只读）


def _cashflow_rows_from_frame(cashflows: pd.DataFrame) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw in cashflows.to_dict("records"):
        rows.append(
            {
                "date": str(raw["date"]),
                "kind": str(raw["kind"]),
                "amount": float(raw["amount"]),
            }
        )
    return rows


def status_portfolio(
    portfolio_root: str | Path, portfolio_id: str
) -> dict[str, Any]:
    """只读返回账本状态：核心明细、权重/目标换算、边界、现金收益来源、错误等。

    不加锁、不写任何文件。返回 dict 为严格 JSON 可序列化（无 NaN/inf）。
    """
    loaded = _load_ledger(portfolio_root, portfolio_id, check_consistency=True)
    ledger_dir = loaded["ledger_dir"]
    pid = loaded["portfolio_id"]
    payload = loaded["portfolio"]
    config = loaded["config"]
    state = loaded["state"]
    events = loaded["events"]
    eq_rows = loaded["equity_rows"]
    cashflow_rows = _cashflow_rows_from_frame(loaded["cashflows"])
    last = eq_rows[-1] if eq_rows else None
    unhandled = unhandled_error_events(events)

    metrics: dict[str, Any] | None = None
    holdings: list[dict[str, Any]] = []
    weights: dict[str, float] | None = None
    overall_equivalent: dict[str, float] | None = None
    if last is not None:
        twr_metrics = compute_twr_metrics(
            [{"date": r["date"], "equity": r["equity"]} for r in eq_rows],
            cashflow_rows,
        )
        trades = loaded["trades"]
        total_costs = (
            float(sum(float(v) for v in trades["cost"].tolist())) if len(trades) else 0.0
        )
        metrics = {
            "twr": twr_metrics["twr"],
            "annualized_twr": twr_metrics["annualized_twr"],
            "calendar_days": twr_metrics["calendar_days"],
            "twr_max_drawdown": twr_metrics["twr_max_drawdown"],
            "equity_max_drawdown": twr_metrics["equity_max_drawdown"],
            "annualized_volatility": twr_metrics["annualized_volatility"],
            "observations": twr_metrics["observations"],
            "total_contributions": float(sum(r["amount"] for r in cashflow_rows)),
            "total_costs": total_costs,
            "total_cash_yield": float(sum(r["cash_yield"] for r in eq_rows)),
            "ending_equity": last["equity"],
            "cash": last["cash"],
            "trading_days": len(eq_rows),
        }
        weights = {cls: float(last[f"{cls}_weight"]) for cls in BROAD_CLASSES}
        overall_equivalent = {
            cls: weights[cls] * float(config.core_share) for cls in BROAD_CLASSES
        }
        anchors = payload.get("qfq_anchors", {})
        for code in config.etf_codes:
            shares = sum(
                int(lot["shares"]) for lot in state.positions.get(code, [])
            )
            anchor = anchors.get(code) if isinstance(anchors, Mapping) else None
            close = None
            if isinstance(anchor, Mapping) and "close_qfq" in anchor:
                close = float(anchor["close_qfq"])
            market_value = float(shares * close) if close is not None else None
            holdings.append(
                {
                    "code": code,
                    "asset_class": ASSET_CLASS_BY_CODE[code],
                    "shares": int(shares),
                    "close_qfq": close,
                    "market_value": market_value,
                    "weight": (
                        float(market_value / last["equity"])
                        if market_value is not None and last["equity"] > 0
                        else 0.0
                    ),
                }
            )

    total_targets = dict(config.total_targets)
    total_broad = {
        "stock": float(total_targets.get("510880", 0.0))
        + float(total_targets.get("510300", 0.0)),
        "bond": float(total_targets.get("511010", 0.0)),
        "gold": float(total_targets.get("518880", 0.0)),
        "cash": float(total_targets.get("cash", 0.0)),
        "active": float(total_targets.get("active", 0.0)),
    }
    targets = {
        "core": {key: float(value) for key, value in config.core_targets.items()},
        "core_broad": {
            key: float(value) for key, value in config.core_broad_targets.items()
        },
        "total": {key: float(value) for key, value in total_targets.items()},
        "total_broad": total_broad,
        "core_share": float(config.core_share),
        "active_share": float(config.active_share),
        "overall_equivalent": overall_equivalent,
    }

    breaches: list[dict[str, Any]] = []
    if weights is not None:
        for cls in BROAD_CLASSES:
            weight = weights[cls]
            if weight < config.band_low:
                breaches.append(
                    {"asset_class": cls, "weight": weight, "kind": "below_min"}
                )
            elif weight > config.band_high:
                breaches.append(
                    {"asset_class": cls, "weight": weight, "kind": "above_max"}
                )
    last_month_end_check = next(
        (event for event in reversed(events) if event.get("type") == "month_end_check"),
        None,
    )
    boundaries = {
        "band_low": float(config.band_low),
        "band_high": float(config.band_high),
        "months_outside_band": int(state.months_outside_band),
        "outside": bool(breaches),
        "breaches": breaches,
        "checked_date": last["date"] if last is not None else None,
        "last_check": last_month_end_check,
    }
    recent_run = next(
        (event for event in reversed(events) if event.get("type") == "run"), None
    )
    recent_contribution = None
    for row in reversed(cashflow_rows):
        if row["kind"] == "contribution":
            recent_contribution = {"date": row["date"], "amount": row["amount"]}
            break
    sources_used = list(payload.get("cash_yield_sources_used", []))
    cash_yield = {
        "overall_source": payload.get("cash_yield_source"),
        "last_run_source": payload.get("cash_yield_last_run_source"),
        "sources_used": sources_used,
        "fallback_used": "fallback" in sources_used,
        "fallback_annual_yield": float(
            payload.get(
                "cash_yield_fallback_annual_yield",
                config.cash_fallback_annual_yield,
            )
        ),
        "path": payload.get("cash_yield_path"),
        "last_run_missing_dates": list(
            payload.get("cash_yield_last_run_missing_dates", [])
        ),
    }
    return {
        "portfolio_id": pid,
        "schema": payload["schema"],
        "portfolio_dir": str(ledger_dir),
        "created_date": payload["created_date"],
        "start_date": payload["start_date"],
        "last_run_date": payload["last_run_date"],
        "trading_days": int(payload["trading_days"]),
        "portfolio": payload,
        "config": config.to_dict(),
        "state": _state_payload(state),
        "last_equity": last,
        "metrics": metrics,
        "holdings": holdings,
        "weights": weights,
        "targets": targets,
        "boundaries": boundaries,
        "cash_yield": cash_yield,
        "recent_run": recent_run,
        "recent_contribution": recent_contribution,
        "unhandled_errors": unhandled,
        "events_tail": list(events[-_EVENT_TAIL:]),
        "note": None if last is not None else "尚无净值记录",
    }


# ------------------------------------------------------------------ 数据加载 / 校验


def _index_cache_name(index_code: str) -> str:
    baostock_code, _ = sources.normalize_code(index_code)
    return baostock_code.replace(".", "")


def _index_horizon(requested_end_ts: pd.Timestamp) -> pd.Timestamp:
    """月末判定取数地平线：目标所在自然月末 +20 天（尽量看到下月首个指数日）。"""
    month_end = requested_end_ts + pd.offsets.MonthEnd(0)
    return pd.Timestamp(month_end + pd.Timedelta(days=20)).normalize()


def _index_lookback_start(start_ts: pd.Timestamp) -> pd.Timestamp:
    return pd.Timestamp(start_ts - pd.Timedelta(days=_LOOKBACK_CALENDAR_DAYS)).normalize()


def _index_cache_bounds(
    cache_dir: str | Path | None, index_code: str
) -> tuple[pd.Timestamp, pd.Timestamp]:
    """读取指数缓存的最小/最大日期（仅用于 cache 模式的回看/地平线裁剪，不代替校验）。"""
    if cache_dir is None:
        raise ValueError("source='cache' 需要 cache_dir（没有缓存目录可读）")
    cache_path = Path(cache_dir) / "index" / f"{_index_cache_name(index_code)}.csv"
    if not cache_path.is_file():
        raise ValueError(
            f"source='cache' 无法使用缓存：指数缓存文件不存在：{cache_path}"
            f"（指数 {index_code}）"
        )
    try:
        raw = pd.read_csv(cache_path, usecols=["date"], dtype={"date": str})
        parsed = pd.to_datetime(raw["date"], errors="raise").dt.normalize()
        if parsed.empty:
            raise ValueError("缓存无数据行")
        return pd.Timestamp(parsed.min()), pd.Timestamp(parsed.max())
    except Exception as exc:  # noqa: BLE001 -- 统一转 ValueError 并点名缓存路径
        raise ValueError(
            f"source='cache' 无法读取指数缓存：{cache_path}（{exc}）"
        ) from exc


def _index_fetch_start(
    start_ts: pd.Timestamp,
    *,
    source: str,
    cache_dir: str | Path | None,
    index_code: str,
) -> pd.Timestamp:
    """指数请求起点：起点前约 30 自然日回看；cache 模式不越过缓存最小日。

    auto 模式下若本地指数缓存存在，也把回看起点截到缓存最小日（避免在
    数据边界处仅为回看而联网；缓存缺失/不可读时才从回看起点联网）。
    """
    lookback = _index_lookback_start(start_ts)
    if source == "cache":
        cache_min, _ = _index_cache_bounds(cache_dir, index_code)
        return max(lookback, cache_min)
    if cache_dir is None:
        return lookback
    cache_path = Path(cache_dir) / "index" / f"{_index_cache_name(index_code)}.csv"
    if not cache_path.is_file():
        return lookback
    try:
        cache_min, _ = _index_cache_bounds(cache_dir, index_code)
    except ValueError:
        return lookback
    return max(lookback, cache_min)


def _index_fetch_end(
    requested_end_ts: pd.Timestamp,
    *,
    source: str,
    cache_dir: str | Path | None,
    index_code: str,
) -> pd.Timestamp:
    horizon = _index_horizon(requested_end_ts)
    if source != "cache":
        # auto：若本地指数缓存已覆盖请求日，则只把地平线延伸到“缓存已有”的范围，
        # 不为看不到的未来日历强制联网；缓存缺请求日/不存在/损坏时才取到 horizon
        # （让 sources.fetch_daily 走联网刷新）。
        if cache_dir is None:
            return horizon
        cache_path = Path(cache_dir) / "index" / f"{_index_cache_name(index_code)}.csv"
        if not cache_path.is_file():
            return horizon
        try:
            _, cache_max = _index_cache_bounds(cache_dir, index_code)
        except ValueError:
            return horizon
        if cache_max < requested_end_ts:
            return horizon
        return min(horizon, cache_max)
    _, cache_max = _index_cache_bounds(cache_dir, index_code)
    return min(horizon, cache_max)


def _default_index_fetcher(
    code: str,
    start_iso: str,
    end_iso: str,
    *,
    source: str,
    refresh: bool,
    cache_dir: str | Path | None,
) -> pd.DataFrame:
    """指数只走既有 ``sources.fetch_daily``；``source='cache'`` 由它严格只读。"""
    return fetch_daily(
        code,
        start_iso,
        end_iso,
        asset="index",
        source=source,
        cache_dir=cache_dir,
        refresh=refresh,
        validate=False,
    )


def _read_etf_cache_strict(
    code: str,
    start_iso: str,
    end_iso: str,
    etf_cache_dir: str | Path | None,
) -> pd.DataFrame:
    """严格只读 ETF 缓存（Task 2 格式）：精确端点覆盖 + 基本内容校验；绝不触网。"""
    if etf_cache_dir is None:
        raise ValueError("source='cache' 需要 cache_dir（没有 ETF 缓存目录可读）")
    start_ts = _parse_date(start_iso, "start")
    end_ts = _parse_date(end_iso, "end")
    baostock_code, _ = sources.normalize_code(code)
    path = Path(etf_cache_dir) / f"{baostock_code.replace('.', '')}.csv"
    if not path.is_file():
        raise ValueError(
            f"source='cache' 无法使用 ETF 缓存：文件不存在：{path}"
            f"（代码 {code}，请求 {_iso(start_ts)} ~ {_iso(end_ts)}）"
        )
    try:
        raw = pd.read_csv(path, dtype={"date": str, "source": str, "snapshot_date": str})
    except Exception as exc:  # noqa: BLE001
        raise ValueError(
            f"source='cache' 无法读取 ETF 缓存：{path}（代码 {code}；{exc}）"
        ) from exc
    required = list(fund_data.ETF_COLUMNS)
    missing = [col for col in required if col not in raw.columns]
    if missing:
        raise ValueError(
            f"source='cache' ETF 缓存缺列 {missing}：{path}（代码 {code}）"
        )
    frame = raw.loc[:, required].copy()
    try:
        dates = _series_dates(frame["date"], f"ETF {code} 缓存")
        if dates.duplicated().any():
            dup = sorted({_iso(pd.Timestamp(d)) for d in dates[dates.duplicated(keep=False)].tolist()})
            raise ValueError(f"日期重复：{dup}")
        for col in (
            "open",
            "high",
            "low",
            "close",
            "prev_close",
            "volume",
            "amount",
            "tradestatus",
        ):
            frame[col] = pd.to_numeric(frame[col], errors="raise")
        frame["snapshot_date"] = pd.to_datetime(
            frame["snapshot_date"], errors="raise"
        ).astype("datetime64[ns]")
    except (ValueError, TypeError) as exc:
        raise ValueError(
            f"source='cache' ETF 缓存内容非法：{path}（代码 {code}；{exc}）"
        ) from exc
    if set(frame["source"].astype(str)) != {"baostock"}:
        raise ValueError(
            f"source='cache' ETF 缓存来源非 baostock（拒绝混源）：{path}（代码 {code}）"
        )
    frame["date"] = dates.to_numpy()
    if dates.min() > start_ts or dates.max() < end_ts:
        raise ValueError(
            f"source='cache' ETF 缓存未精确覆盖请求区间（代码 {code}，"
            f"缓存 {_iso(pd.Timestamp(dates.min()))} ~ {_iso(pd.Timestamp(dates.max()))}，"
            f"请求 {_iso(start_ts)} ~ {_iso(end_ts)}；差 1 天也算不覆盖）：{path}"
        )
    keep = (dates >= start_ts) & (dates <= end_ts)
    sliced = frame.loc[keep].sort_values("date", kind="mergesort").reset_index(drop=True)
    if sliced.empty:
        raise ValueError(
            f"source='cache' ETF 缓存裁剪后为空（代码 {code}，请求 {_iso(start_ts)} ~ {_iso(end_ts)}）"
        )
    return sliced


def _default_etf_fetcher(
    code: str,
    start_iso: str,
    end_iso: str,
    *,
    source: str,
    refresh: bool,
    cache_dir: str | Path | None,
) -> pd.DataFrame:
    """ETF 取数：auto 走 Task 2 ``fetch_etf_qfq_baostock``；cache 严格只读。"""
    etf_cache_dir = (Path(cache_dir) / "etf_bs") if cache_dir is not None else None
    if source == "cache":
        return _read_etf_cache_strict(code, start_iso, end_iso, etf_cache_dir)
    return fetch_etf_qfq_baostock(
        code,
        start_iso,
        end_iso,
        cache_dir=etf_cache_dir,
        refresh=refresh,
    )


def _default_cash_yield_loader(
    path: str | Path | None, fallback_annual_yield: float
) -> fund_data.CashYield:
    return fund_data.load_cash_yield(
        path, fallback_annual_yield=fallback_annual_yield
    )


def _validate_index_frame(
    frame: Any,
    *,
    index_code: str,
    fetch_start_ts: pd.Timestamp,
    fetch_end_ts: pd.Timestamp,
) -> list[pd.Timestamp]:
    """校验指数帧并返回 [fetch_start_ts, fetch_end_ts] 内的升序指数交易日历。

    这里只做形状/重复/范围校验；起点边界（回看覆盖、不可静默挪首日）由
    ``_resolve_start_boundary`` 判定，月末/终点由调用方判定。
    """
    if not isinstance(frame, pd.DataFrame):
        raise ValueError(
            f"指数 {index_code} 抓取结果必须是 pandas DataFrame，收到 {type(frame).__name__}"
        )
    if frame.empty:
        raise ValueError(
            f"数据尚未覆盖到请求区间：指数 {index_code} 在 {_iso(fetch_start_ts)} ~ "
            f"{_iso(fetch_end_ts)} 内无可用日线（结果为空）"
        )
    if "date" not in frame.columns:
        raise ValueError(f"指数 {index_code} 数据缺少 date 列")
    dates = _series_dates(frame["date"], f"指数 {index_code}")
    if dates.duplicated().any():
        dup = sorted(
            {_iso(pd.Timestamp(d)) for d in dates[dates.duplicated(keep=False)].tolist()}
        )
        raise ValueError(f"指数 {index_code} 日期重复：{dup}（数据缺失/重复硬失败）")
    keep = (dates >= fetch_start_ts) & (dates <= fetch_end_ts)
    kept = dates[keep]
    if kept.empty:
        raise ValueError(
            f"数据尚未覆盖到请求区间：指数 {index_code} 在 {_iso(fetch_start_ts)} ~ "
            f"{_iso(fetch_end_ts)} 内无可用日线"
        )
    return sorted({pd.Timestamp(d).normalize() for d in kept.tolist()})


def _resolve_start_boundary(
    calendar: Sequence[pd.Timestamp],
    start_ts: pd.Timestamp,
    *,
    index_code: str,
    context: str = "账本起点",
) -> pd.Timestamp:
    """确认请求起点边界并返回首个处理交易日（指数日 >= start_ts）。

    规则（不使用 7 天“最近交易日”启发式）：

    * ``start_ts`` 本身是指数交易日 → 接受，首处理日=start_ts。
    * 非交易日 → 仅当回看证据覆盖（返回日历包含回看起点后 14 天内的指数行，
      即 ``calendar[0] <= start_ts - 30d + 14d``）才接受首个交易日作为下个
      真实交易日；否则视为数据头部缺失/起点早于数据边界 → 硬失败，绝不静默
      把首处理日挪后（否则首月贡献/计息起点会错）。
    * 回看窗口缺数据（例如 cache 从 start 之后才开始）同样拒绝；start 恰为
      数据首个交易日（在日历中）由第一条接受。
    """
    ordered = sorted({pd.Timestamp(d).normalize() for d in calendar})
    if not ordered:
        raise ValueError(
            f"数据尚未覆盖到请求区间：{context} {_iso(start_ts)} 前后无可用指数日线"
            f"（指数 {index_code}）"
        )
    after = [d for d in ordered if d >= start_ts]
    if not after:
        raise ValueError(
            f"数据尚未覆盖到请求区间：{context} {_iso(start_ts)} 之后无可用指数日线"
            f"（指数 {index_code} 最新 {_iso(ordered[-1])}）"
        )
    first = after[0]
    if first == start_ts:
        return first
    lookback_start = _index_lookback_start(start_ts)
    earliest = ordered[0]
    if earliest > lookback_start + pd.Timedelta(days=_LOOKBACK_TOLERANCE_DAYS):
        raise ValueError(
            f"指数 {index_code} 未覆盖{context}回看窗口：请求起点 {_iso(start_ts)} "
            f"不是数据中的指数交易日，回看起点 {_iso(lookback_start)}，实际最早指数"
            f"交易日 {_iso(earliest)}；无法确认 {_iso(start_ts)} 是非交易日还是数据"
            f"头部缺失（拒绝静默把首个处理日挪到 {_iso(first)}）"
        )
    return first


def _check_etf_dates_within_calendar(
    etf_frames: Mapping[str, pd.DataFrame],
    codes: Sequence[str],
    calendar_set: set[pd.Timestamp],
    *,
    start_ts: pd.Timestamp,
    end_ts: pd.Timestamp,
    index_code: str,
) -> None:
    """ETF 日期并集必须落在指数日历内：ETF 有行而指数缺该日 → 硬失败并点名日期。"""
    for code in codes:
        frame = etf_frames.get(code) if isinstance(etf_frames, Mapping) else None
        if not isinstance(frame, pd.DataFrame) or "date" not in frame.columns:
            continue  # 形状错误由 _validate_etf_frames 给出更准确信息
        dates = _series_dates(frame["date"], f"ETF {code}")
        for raw in dates.tolist():
            day = pd.Timestamp(raw).normalize()
            if start_ts <= day <= end_ts and day not in calendar_set:
                raise ValueError(
                    f"指数日历缺口/不一致：ETF {code} 在 {_iso(day)} 有行情行，但指数 "
                    f"{index_code} 缺少该交易日（指数数据缺失交易日，硬失败，不静默跳过）"
                )


def _validate_one_etf_frame(
    code: str, frame: Any, index_dates: Sequence[pd.Timestamp]
) -> dict[pd.Timestamp, dict[str, Any]]:
    """校验单只 ETF 帧：每个待处理指数交易日必须有行，价格不得缺失/NaN。"""
    if not isinstance(frame, pd.DataFrame):
        raise ValueError(
            f"ETF {code} 抓取结果必须是 pandas DataFrame，收到 {type(frame).__name__}"
        )
    required = ("date", "open", "close", "prev_close", "volume", "tradestatus")
    missing_cols = [col for col in required if col not in frame.columns]
    if missing_cols:
        raise ValueError(f"ETF {code} 数据缺少列：{missing_cols}")
    dates = _series_dates(frame["date"], f"ETF {code}")
    if dates.duplicated().any():
        dup = sorted(
            {_iso(pd.Timestamp(d)) for d in dates[dates.duplicated(keep=False)].tolist()}
        )
        raise ValueError(f"ETF {code} 日期重复：{dup}（数据缺失/重复硬失败）")
    work = frame.copy()
    work["date"] = dates.to_numpy()
    by_date: dict[pd.Timestamp, dict[str, Any]] = {}
    for row in work.to_dict("records"):
        by_date[pd.Timestamp(row["date"]).normalize()] = row
    out: dict[pd.Timestamp, dict[str, Any]] = {}
    for day in index_dates:
        row = by_date.get(pd.Timestamp(day).normalize())
        if row is None:
            raise ValueError(
                f"ETF {code} 缺少指数交易日 {_iso(day)} 的行情行"
                "（四个 ETF 每个指数交易日都必须有行；缺行=数据缺失硬失败，不是停牌）"
            )
        context = f"ETF {code} {_iso(day)} 的"

        def _price(field: str) -> float:
            value = row.get(field)
            if _is_missing_scalar(value):
                raise ValueError(f"{context} {field} 缺失/NaN（价格字段不得缺失）")
            return _positive_real(value, f"{context} {field}")

        open_price = _price("open")
        close_price = _price("close")
        prev_close = _price("prev_close")
        volume_raw = row.get("volume")
        if _is_missing_scalar(volume_raw):
            volume = float("nan")  # 有行但 volume 缺失/NaN -> 停牌（core 语义）
        else:
            volume = _finite_real(volume_raw, f"{context} volume")
            if volume < 0.0:
                raise ValueError(f"{context} volume 不能为负：{volume_raw!r}")
        status_raw = row.get("tradestatus")
        if _is_missing_scalar(status_raw):
            raise ValueError(f"{context} tradestatus 缺失/NaN")
        status = _tradestatus(status_raw, f"{context} tradestatus")
        out[pd.Timestamp(day).normalize()] = {
            "open": open_price,
            "close": close_price,
            "prev_close": prev_close,
            "volume": volume,
            "tradestatus": status,
        }
    return out


def _validate_etf_frames(
    config: PermanentConfig,
    etf_frames: Any,
    index_dates: Sequence[pd.Timestamp],
) -> dict[pd.Timestamp, dict[str, dict[str, Any]]]:
    if not isinstance(etf_frames, Mapping):
        raise ValueError(
            f"ETF 行情必须是 Mapping（code -> DataFrame），收到 {type(etf_frames).__name__}"
        )
    missing = [code for code in config.etf_codes if code not in etf_frames]
    if missing:
        raise ValueError(f"ETF 行情数据缺失：{missing}（配置要求全部 ETF）")
    per_code = {
        code: _validate_one_etf_frame(code, etf_frames[code], index_dates)
        for code in config.etf_codes
    }
    return {
        day: {code: per_code[code][day] for code in config.etf_codes}
        for day in index_dates
    }


def _month_end_dates(calendar: Sequence[pd.Timestamp]) -> set[pd.Timestamp]:
    """指数日历中的月末日。

    非最后一日：下一指数交易日落在下个月 → 月末。最后一日：仅当它是该自然月
    最后一天才可判定为月末（数据在地平线内无更晚行时保守处理，避免把月中
    实盘日误判为月末）；回测/缓存可通过让日历多含一个下月交易日来精确判定。
    """
    result: set[pd.Timestamp] = set()
    ordered = list(calendar)
    for index, day in enumerate(ordered):
        if index + 1 < len(ordered):
            if ordered[index + 1].month != day.month:
                result.add(day)
        elif (day + pd.Timedelta(days=1)).month != day.month:
            result.add(day)
    return result


def _check_qfq_anchors(
    anchors: Any,
    last_run_date: str | None,
    config: PermanentConfig,
    bars_by_day: Mapping[pd.Timestamp, Mapping[str, Mapping[str, Any]]],
) -> None:
    """qfq 锚点漂移守卫：锚定日 close 相对偏差 >1e-6（阶段 2 同口径）→ 硬失败。"""
    if last_run_date is None:
        return
    anchor_ts = pd.Timestamp(last_run_date).normalize()
    for code in config.etf_codes:
        raw = anchors.get(code) if isinstance(anchors, Mapping) else None
        if not isinstance(raw, Mapping):
            raise ValueError(f"qfq 锚点缺失（代码 {code}，锚定日 {last_run_date}）")
        anchor_date = _iso(_parse_date(raw.get("date"), f"qfq_anchors[{code}].date"))
        if anchor_date != last_run_date:
            raise ValueError(
                f"qfq 锚点日期 {anchor_date} 与 last_run_date {last_run_date} 不一致（代码 {code}）"
            )
        anchor_close = _positive_real(
            raw.get("close_qfq"), f"qfq_anchors[{code}].close_qfq"
        )
        bars = bars_by_day.get(anchor_ts)
        if bars is None or code not in bars:
            raise ValueError(
                f"前复权基准核对失败：锚定日 {last_run_date} 在 {code} 当前前复权数据中缺失"
                "（前复权基准变动/疑似除权除息，需人工处理）"
            )
        now_close = float(bars[code]["close"])
        tolerance = _QFQ_ANCHOR_TOLERANCE * max(1.0, abs(anchor_close))
        if abs(now_close - anchor_close) > tolerance:
            raise ValueError(
                f"前复权基准变动/疑似除权除息，需人工处理：{code} 锚定日 {last_run_date} "
                f"的前复权收盘价由 {anchor_close!r} 变为 {now_close!r}（容差 {tolerance:.6g}）；"
                "请核对是否发生除权除息或数据源复权口径变化，确认后人工处理账本"
                "（不要手改账本文件）"
            )


def _lookup_ytd_yield(mapping: Mapping[Any, Any], day: pd.Timestamp) -> Any:
    for key in (
        day,
        day.date(),
        _iso(day),
        day.strftime("%Y%m%d"),
        int(day.year),
        str(day.year),
    ):
        try:
            if key in mapping:
                return mapping[key]
        except TypeError:
            continue
    return None


def _annual_yields_for_days(
    cash_yield: Any,
    days: Sequence[pd.Timestamp],
    *,
    config: PermanentConfig,
    ytd_yields: Mapping[Any, Any] | None = None,
) -> tuple[str, dict[pd.Timestamp, float], list[str]]:
    """解析每个处理日的年化现金收益率；任一天缺失 → 整体 fallback。

    返回 ``(source, {day: annual_yield}, missing_dates)``；source ∈
    {"file","fallback","provided"}。``provided`` 仅用于回测便捷参数
    ``cash_ytd_yields``（日期/年份 → 年化，非文件）。
    """
    normalized = [pd.Timestamp(day).normalize() for day in days]
    if cash_yield is not None:
        if not isinstance(cash_yield, fund_data.CashYield):
            raise ValueError(
                "cash_yield 必须是 fund_data.CashYield（来自 load_cash_yield 或直接构造）"
            )
        fallback = float(cash_yield.fallback_annual_yield)
        if cash_yield.source == "fallback":
            return "fallback", {day: fallback for day in normalized}, []
        if cash_yield.source != "file":
            raise ValueError(f"未知现金收益来源：{cash_yield.source!r}")
        values: dict[pd.Timestamp, float] = {}
        missing: list[str] = []
        for day in normalized:
            try:
                values[day] = float(cash_yield.annual_yield_on(day))
            except ValueError:
                missing.append(_iso(day))
        if missing:
            return "fallback", {day: fallback for day in normalized}, missing
        return "file", values, []
    if ytd_yields is not None:
        if not isinstance(ytd_yields, Mapping):
            raise ValueError("cash_ytd_yields 必须是 Mapping（日期/年份 -> 年化收益率）")
        fallback = float(config.cash_fallback_annual_yield)
        values = {}
        missing = []
        for day in normalized:
            raw = _lookup_ytd_yield(ytd_yields, day)
            if raw is None:
                missing.append(_iso(day))
            else:
                values[day] = _nonneg_real(raw, f"cash_ytd_yields[{_iso(day)}]")
        if missing:
            return "fallback", {day: fallback for day in normalized}, missing
        return "provided", values, []
    fallback = float(config.cash_fallback_annual_yield)
    return "fallback", {day: fallback for day in normalized}, []


def _cash_yield_rates(
    days: Sequence[pd.Timestamp],
    yields_by_day: Mapping[pd.Timestamp, float],
    *,
    first_day_prev: pd.Timestamp | None,
) -> dict[pd.Timestamp, float]:
    """按相邻处理日自然日间隔计算日初增长率：首日 0；其后 (1+y)^(Δdays/365)-1。"""
    rates: dict[pd.Timestamp, float] = {}
    prev = first_day_prev
    for raw_day in days:
        day = pd.Timestamp(raw_day).normalize()
        if prev is None:
            rates[day] = 0.0
        else:
            delta = int((day - prev).days)
            if delta <= 0:
                raise ValueError(
                    f"处理日 {_iso(day)} 不晚于上一处理日 {_iso(prev)}（日期不递增）"
                )
            annual = float(yields_by_day[day])
            rate = (1.0 + annual) ** (delta / 365.0) - 1.0
            if not math.isfinite(rate) or rate <= -1.0:
                raise ValueError(
                    f"{_iso(day)} 的现金收益率非法：annual={annual!r}，rate={rate!r}"
                )
            rates[day] = float(rate)
        prev = day
    return rates


def _ledger_equity_row(
    equity_row: Mapping[str, Any],
    *,
    cash_yield: float,
    months_outside_band: int,
    twr: float,
) -> dict[str, Any]:
    if not isinstance(equity_row, Mapping):
        raise ValueError("核心 equity_row 必须是 Mapping")
    if list(equity_row.keys()) != list(EQUITY_COLUMNS):
        raise ValueError(
            f"核心 equity_row 列/键顺序非法：期望 {list(EQUITY_COLUMNS)}，实际 {list(equity_row.keys())}"
        )
    row = {col: equity_row[col] for col in EQUITY_COLUMNS}
    row["cash_yield"] = float(cash_yield)
    row["months_outside_band"] = int(months_outside_band)
    row["twr"] = float(twr)
    return row


def _validate_ledger_equity_row(row: Mapping[str, Any], day_iso: str) -> None:
    if list(row.keys()) != list(LEDGER_EQUITY_COLUMNS):
        raise ValueError(f"{day_iso} 的账本权益行列/键顺序非法")
    if row.get("date") != day_iso:
        raise ValueError(f"账本权益行日期必须为 {day_iso}，收到 {row.get('date')!r}")
    for col in (
        "cash",
        "stock_value",
        "bond_value",
        "gold_value",
        "equity",
        "stock_weight",
        "bond_weight",
        "gold_weight",
        "cash_weight",
        "cash_yield",
        "twr",
    ):
        _finite_real(row.get(col), f"{day_iso} 的 {col}")
    months = row.get("months_outside_band")
    if isinstance(months, bool) or not isinstance(months, numbers.Integral) or int(months) < 0:
        raise ValueError(f"{day_iso} 的 months_outside_band 非法：{months!r}")
    total = row["cash"] + row["stock_value"] + row["bond_value"] + row["gold_value"]
    if abs(row["equity"] - total) > 1e-6 * max(1.0, abs(row["equity"])):
        raise ValueError(f"{day_iso} 的 equity 与分项之和不一致")
    weights = (
        row["stock_weight"] + row["bond_weight"] + row["gold_weight"] + row["cash_weight"]
    )
    if row["equity"] > 0 and abs(weights - 1.0) > 1e-6:
        raise ValueError(f"{day_iso} 的权重合计 {weights!r} 不等于 1")


def _warn_uncovered(requested_date: str, data_end: str) -> None:
    print(
        f"告警：数据只到 {data_end}（请求日 {requested_date} 非交易日或数据尚未更新）；"
        f"已按最新指数交易日 {data_end} 处理/核对",
        file=sys.stderr,
    )


def _noop_run_result(
    loaded: Mapping[str, Any],
    *,
    target_covered: bool,
    requested_date: str,
    data_end: str | None,
    unhandled_count: int,
) -> dict[str, Any]:
    payload = loaded["portfolio"]
    config = loaded["config"]
    state = loaded["state"]
    rows = loaded["equity_rows"]
    last = rows[-1] if rows else None
    return {
        "noop": True,
        "portfolio_id": loaded["portfolio_id"],
        "dates": [],
        "from_date": None,
        "to_date": payload["last_run_date"],
        "last_run_date": payload["last_run_date"],
        "trading_days": int(payload["trading_days"]),
        "equity": last["equity"] if last is not None else None,
        "cash": float(state.cash),
        "contributions": 0.0,
        "trades": [],
        "orders": [],
        "cashflows": [],
        "events_count": 0,
        "months_outside_band": int(state.months_outside_band),
        "pending_orders": copy.deepcopy(state.pending_orders),
        "cash_yield_source": payload.get("cash_yield_last_run_source"),
        "cash_yield_overall_source": payload.get("cash_yield_source"),
        "cash_yield_fallback_annual_yield": float(config.cash_fallback_annual_yield),
        "cash_yield_missing_dates": [],
        "target_covered": bool(target_covered),
        "requested_date": requested_date,
        "data_end": data_end,
        "first_run": False,
        "replayed_tail_month_end": False,
        "unverified_tail": copy.deepcopy(payload.get("unverified_tail")),
        "unhandled_errors": int(unhandled_count),
    }


# ------------------------------------------------------------------ run


def run_portfolio(
    portfolio_root: str | Path,
    portfolio_id: str,
    *,
    date: Any = None,
    source: str = "auto",
    refresh: bool = False,
    cache_dir: str | Path | None = DEFAULT_CACHE_DIR,
    cash_yield_path: str | Path | None = None,
    today: Any = None,
    index_fetcher: Callable[..., pd.DataFrame] | None = None,
    etf_fetcher: Callable[..., pd.DataFrame] | None = None,
    cash_yield_loader: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """把核心账本推进到目标指数交易日（幂等 + 补跑；失败不推进、记一条 error）。

    ``date`` 显式目标（YYYYMMDD / YYYY-MM-DD）必须是指数交易日且在覆盖内；
    省略时以 ``today``（默认本机今天）为请求日：若数据只到更早的最新指数
    交易日，则回落到该日并返回 ``target_covered=False`` + stderr 告警。

    指数请求窗口：起点前约 30 自然日回看（cache 模式不越过缓存最小日；auto 在
    缓存存在时也截到缓存最小日；用于
    确认起点边界/拒绝数据头部缺失）→ 目标所在自然月末 +20 天（尽量看到下月
    首个指数日以判定目标月月末；cache 模式截到缓存最大日；auto 模式在缓存已
    覆盖请求日时也截到缓存已有范围，不为未来日历强制联网）。ETF 请求下界 =
    请求起点（若为指数交易日）否则其前一个指数交易日（不早于可用缓存），上界
    ``effective_target``；ETF 日期并集从 requested start 起与指数日历比对
    （**不是**从首个处理日才比对），ETF 在 ``[start, target]`` 有行而指数缺
    该日 → 硬失败并点名日期（覆盖“指数缺 01-02/01-03 或整月但回看有效”的
    起点缺口）。
    若本次结束在“数据最后一个指数日且非自然月末”，会记录
    ``portfolio.json["unverified_tail"]``，下次 run 若确认其为月末则重放该日
    月末检查（见模块注释）。返回结果含 ``replayed_tail_month_end`` /
    ``unverified_tail``。

    ``index_fetcher`` / ``etf_fetcher`` 签名：
    ``(code, start_iso, end_iso, *, source, refresh, cache_dir) -> DataFrame``；
    ``cache_dir`` 是缓存根（默认 ``data/cache``；ETF 默认在其下 ``etf_bs/``）。
    ``cash_yield_loader(path, fallback_annual_yield) -> CashYield``。测试注入
    这些 fake 即可完全离线；CLI 走 ``_default_*`` 实现。
    """
    root = _require_root(portfolio_root)
    pid = _validate_portfolio_id(portfolio_id)
    if source not in ("auto", "cache"):
        raise ValueError(f"未知数据源：{source!r}（可选：auto / cache）")
    if source == "cache" and refresh:
        raise ValueError(
            "--refresh 不能与 --source cache 同时使用：仅读缓存无法强制刷新"
        )
    if source == "cache" and cache_dir is None:
        raise ValueError("source='cache' 需要 cache_dir（没有缓存目录可读）")
    ledger_dir, pid = _ledger_dir_for(root, pid, must_exist=True)
    lock_path = _acquire_lock(ledger_dir)
    try:
        error_date = _today_iso(today)
        try:
            explicit = date is not None
            if explicit:
                target_ts = _parse_date(date, "date")
                requested_ts = target_ts
                error_date = _iso(target_ts)
            else:
                requested_ts = _parse_date(
                    today if today is not None else date.today(), "today"
                )
                error_date = _iso(requested_ts)

            loaded = _load_ledger(root, pid, check_consistency=True)
            payload = loaded["portfolio"]
            config = loaded["config"]
            state = loaded["state"]
            eq_rows = loaded["equity_rows"]
            events = loaded["events"]
            unhandled = unhandled_error_events(events)
            start_ts = _parse_date(payload["start_date"], "start_date")
            last_iso = payload["last_run_date"]
            last_ts = (
                _parse_date(last_iso, "last_run_date") if last_iso is not None else None
            )

            # ---- 明确日期的快速校验（尽量在取数前拒绝）----
            if explicit:
                if target_ts < start_ts:
                    raise ValueError(
                        f"目标日期 {_iso(target_ts)} 早于账本起点 {payload['start_date']}"
                        "（不允许在起点前运行）"
                    )
                if last_ts is not None and target_ts < last_ts:
                    raise ValueError(
                        f"不允许倒退重跑：请求目标 {_iso(target_ts)} 早于账本"
                        f"上次运行日 {last_iso}"
                    )
                if last_ts is not None and target_ts == last_ts:
                    return _noop_run_result(
                        loaded,
                        target_covered=True,
                        requested_date=_iso(target_ts),
                        data_end=last_iso,
                        unhandled_count=len(unhandled),
                    )

            # ---- 指数日历（权威日历；先取指数）----
            fetch_start_ts = _index_fetch_start(
                start_ts,
                source=source,
                cache_dir=cache_dir,
                index_code=config.index_code,
            )
            fetch_end_ts = _index_fetch_end(
                requested_ts,
                source=source,
                cache_dir=cache_dir,
                index_code=config.index_code,
            )
            if fetch_end_ts < fetch_start_ts:
                raise ValueError(
                    f"指数缓存/数据区间不足：请求回看起点 {_iso(fetch_start_ts)} 晚于"
                    f"取数终点 {_iso(fetch_end_ts)}（指数 {config.index_code}）"
                )
            index_loader = (
                index_fetcher if index_fetcher is not None else _default_index_fetcher
            )
            index_frame = index_loader(
                config.index_code,
                _iso(fetch_start_ts),
                _iso(fetch_end_ts),
                source=source,
                refresh=refresh,
                cache_dir=cache_dir,
            )
            calendar = _validate_index_frame(
                index_frame,
                index_code=config.index_code,
                fetch_start_ts=fetch_start_ts,
                fetch_end_ts=fetch_end_ts,
            )
            calendar_set = set(calendar)
            # 起点边界：不允许用“最近交易日”启发式静默挪后首处理日；必须由
            # 回看数据确认非交易日或 start 本身是指数交易日。
            first_processed = _resolve_start_boundary(
                calendar, start_ts, index_code=config.index_code
            )
            eligible = [
                day for day in calendar if first_processed <= day <= requested_ts
            ]
            if not eligible:
                raise ValueError(
                    f"数据尚未覆盖到请求日期 {_iso(requested_ts)}：指数 "
                    f"{config.index_code} 在 {_iso(first_processed)} ~ {_iso(fetch_end_ts)} "
                    "内无可用日线"
                )
            candidate_end = eligible[-1]
            target_covered = candidate_end >= requested_ts
            if explicit:
                if target_ts > calendar[-1]:
                    raise ValueError(
                        f"数据尚未覆盖到请求日期 {_iso(target_ts)}"
                        f"（最新指数交易日 {_iso(calendar[-1])}）"
                    )
                if target_ts not in calendar_set:
                    raise ValueError(
                        f"目标日期 {_iso(target_ts)} 不是指数交易日或不在指数数据覆盖内"
                        f"（指数日历 {_iso(calendar[0])} ~ {_iso(calendar[-1])}）"
                    )
                effective_target = target_ts
            else:
                effective_target = candidate_end

            if last_ts is not None:
                if last_ts not in calendar_set:
                    raise ValueError(
                        f"账本上次运行日 {last_iso} 不在当前指数日历中"
                        "（数据缺失/覆盖不足或 last_run_date 损坏）"
                    )
                if effective_target < last_ts:
                    raise ValueError(
                        f"不允许倒退重跑：请求目标 {_iso(effective_target)} 早于账本"
                        f"上次运行日 {last_iso}"
                    )
            first_run = last_ts is None
            if first_run:
                dates_to_run = [
                    day for day in calendar if first_processed <= day <= effective_target
                ]
            else:
                dates_to_run = [
                    day for day in calendar if day > last_ts and day <= effective_target
                ]
            if last_ts is not None and len(dates_to_run) > MAX_CATCH_UP_DAYS:
                raise ValueError(
                    f"缺失 {len(dates_to_run)} 个交易日，超过单次补跑上限 "
                    f"{MAX_CATCH_UP_DAYS} 天"
                )
            if not dates_to_run:
                if not target_covered:
                    _warn_uncovered(_iso(requested_ts), _iso(effective_target))
                return _noop_run_result(
                    loaded,
                    target_covered=target_covered,
                    requested_date=_iso(requested_ts),
                    data_end=_iso(effective_target),
                    unhandled_count=len(unhandled),
                )

            # ---- ETF 取数（从请求起点或其前一个指数交易日整段取，用于暴露起点缺口）----
            # 关键（fix round 2）：不能从 first_processed 才开始取 ETF，否则若指数在
            # [requested start, first_processed) 缺了交易日、而 ETF 有行，缺口永远看不到。
            # 取数下界 = 请求起点本身（若它是指数交易日）；否则取其前一个指数交易日
            # （非交易日/缺口起点时向前多取一个交易日；对 cache 是可用缓存范围内的
            # 交易日，对 auto 也可避免非交易端点导致缓存精确覆盖失效/长假覆盖容差）。
            if first_processed == start_ts:
                etf_start = start_ts
            else:
                first_pos = calendar.index(first_processed)
                etf_start = calendar[first_pos - 1] if first_pos > 0 else start_ts
            etf_end = effective_target
            etf_index_dates = [
                day for day in calendar if first_processed <= day <= etf_end
            ]
            etf_loader = etf_fetcher if etf_fetcher is not None else _default_etf_fetcher
            etf_frames: dict[str, pd.DataFrame] = {}
            for code in config.etf_codes:
                etf_frames[code] = etf_loader(
                    code,
                    _iso(etf_start),
                    _iso(etf_end),
                    source=source,
                    refresh=refresh,
                    cache_dir=cache_dir,
                )
            # 指数日历缺口硬失败：ETF 在 [start, target] 内有行的任一交易日都
            # 必须出现在指数日历里；指数少了 ETF 有的交易日 → 点名日期报错。
            _check_etf_dates_within_calendar(
                etf_frames,
                config.etf_codes,
                calendar_set,
                start_ts=start_ts,
                end_ts=etf_end,
                index_code=config.index_code,
            )
            bars_by_day = _validate_etf_frames(config, etf_frames, etf_index_dates)
            _check_qfq_anchors(
                payload.get("qfq_anchors"), last_iso, config, bars_by_day
            )

            # ---- 未验证尾部月末补检（实盘最后交易日早于自然月末、暂无未来日历）----
            # 上次 run 若结束在“最后一个可用指数日且非自然月末”，当时无法确认它是
            # 否月末，故未做 month_end_check（记录在 portfolio.json["unverified_tail"]，
            # 含该日 step 前 state 与 flags）。本次取到更晚指数数据后：
            #   * 下一指数日落在下月 → 确认该日为月末：用存储的 step 前 state 在内存
            #     重放该日 step（纯函数、确定性；不重复记 trade/cashflow/equity 行），
            #     只补 month_end_check/boundary_breach/rebalance_triggered 事件、更新
            #     末行 months_outside_band 与 state.months_outside_band/pending_orders；
            #     若生成 pending，则其下一交易日（本次 dates_to_run 首日）开盘正常执行。
            #   * 下一指数日仍在同月 → 该日不是月末，无需补检（清掉旧标记）。
            replay_event_lines: list[str] = []
            replay_equity_row: dict[str, Any] | None = None
            replay_applied = False
            old_tail = payload.get("unverified_tail")
            pos = {day: i for i, day in enumerate(calendar)}
            if (
                last_ts is not None
                and isinstance(old_tail, Mapping)
                and old_tail.get("date") == last_iso
            ):
                tail_pos = pos.get(last_ts)
                next_after_tail = (
                    calendar[tail_pos + 1]
                    if tail_pos is not None and tail_pos + 1 < len(calendar)
                    else None
                )
                if next_after_tail is not None and next_after_tail.month != last_ts.month:
                    try:
                        tail_state_before = _state_from_payload(
                            old_tail["state_before"], config
                        )
                        replay_day = DayData(
                            trade_date=last_ts,
                            bars=bars_by_day[last_ts],
                            is_first_day=bool(old_tail["is_first_day"]),
                            is_contribution_day=bool(old_tail["is_contribution_day"]),
                            is_month_end=True,
                            cash_yield_rate=float(old_tail["cash_yield_rate"]),
                        )
                        replay = step_permanent_day(config, tail_state_before, replay_day)
                    except (KeyError, TypeError, ValueError) as exc:
                        raise ValueError(
                            f"未验证尾部月末补检失败（尾部 {last_iso}）：{exc}"
                        ) from exc
                    stored_last = eq_rows[-1]
                    tolerance = 1e-6 * max(1.0, abs(float(stored_last["equity"])))
                    if (
                        abs(float(replay.equity_row["equity"]) - float(stored_last["equity"]))
                        > tolerance
                        or abs(float(replay.equity_row["cash"]) - float(stored_last["cash"]))
                        > tolerance
                    ):
                        raise ValueError(
                            f"未验证尾部月末补检重放结果与已落盘权益不一致（尾部 {last_iso}；"
                            "账本可能被手改或行情数据漂移），需人工核对；不做补检"
                        )
                    tail_events = [
                        event
                        for event in replay.events
                        if event.get("type")
                        in ("month_end_check", "boundary_breach", "rebalance_triggered")
                    ]
                    replay_event_lines = [
                        _event_json_line(event, context=f"尾部月末补检 {last_iso}")
                        for event in tail_events
                    ]
                    replay_equity_row = dict(stored_last)
                    replay_equity_row["months_outside_band"] = int(
                        replay.state.months_outside_band
                    )
                    state = PermanentState(
                        cash=state.cash,
                        positions=copy.deepcopy(state.positions),
                        pending_orders=copy.deepcopy(replay.state.pending_orders),
                        months_outside_band=int(replay.state.months_outside_band),
                    )
                    replay_applied = True

            # ---- 现金收益：逐处理日精确匹配；任一缺失整体 fallback ----
            cy_loader = (
                cash_yield_loader
                if cash_yield_loader is not None
                else _default_cash_yield_loader
            )
            cy = cy_loader(cash_yield_path, config.cash_fallback_annual_yield)
            run_source, yields_by_day, missing_dates = _annual_yields_for_days(
                cy, dates_to_run, config=config
            )
            rates = _cash_yield_rates(
                dates_to_run, yields_by_day, first_day_prev=last_ts
            )
            month_end_set = _month_end_dates(calendar)
            pos = {day: i for i, day in enumerate(calendar)}

            # ---- 逐日推进（全部在内存；任何失败不落盘）----
            cur_state = PermanentState(
                cash=state.cash,
                positions=copy.deepcopy(state.positions),
                pending_orders=copy.deepcopy(state.pending_orders),
                months_outside_band=state.months_outside_band,
            )
            prev_equity = float(eq_rows[-1]["equity"]) if eq_rows else 0.0
            twr_wealth = (1.0 + float(eq_rows[-1]["twr"])) if eq_rows else 1.0
            prev_day = last_ts
            new_equity: list[dict[str, Any]] = []
            new_trades: list[dict[str, Any]] = []
            new_orders: list[dict[str, Any]] = []
            new_cashflows: list[dict[str, Any]] = []
            new_events: list[dict[str, Any]] = []
            total_contrib = 0.0
            tail_state_before_payload: dict[str, Any] | None = None
            tail_is_first = False
            tail_is_contrib = False
            tail_rate = 0.0

            for index, day in enumerate(dates_to_run):
                day_iso = _iso(day)
                is_first = bool(first_run and index == 0)
                prior_idx = calendar[pos[day] - 1] if pos[day] > 0 else None
                is_contrib = bool(
                    is_first
                    or (prior_idx is not None and prior_idx.month != day.month)
                )
                if config.monthly_total <= 0.0:
                    is_contrib = False
                rate = 0.0 if prev_day is None else rates[day]
                if index == len(dates_to_run) - 1:
                    # 记录最后处理日 step 前 state 与 flags：若该日恰为“数据最后
                    # 一个指数日且非自然月末”，月末检查无法判定，留待下次 run 补检。
                    tail_state_before_payload = _state_payload(cur_state)
                    tail_is_first = bool(is_first)
                    tail_is_contrib = bool(is_contrib)
                    tail_rate = float(rate)
                day_data = DayData(
                    trade_date=day,
                    bars=bars_by_day[day],
                    is_first_day=is_first,
                    is_contribution_day=is_contrib,
                    is_month_end=bool(day in month_end_set),
                    cash_yield_rate=float(rate),
                )
                output = step_permanent_day(config, cur_state, day_data)
                if list(output.equity_row.keys()) != list(EQUITY_COLUMNS):
                    raise ValueError(f"{day_iso} 的核心 equity_row 键顺序非法")
                for row in output.trades:
                    if list(row.keys()) != list(TRADE_COLUMNS):
                        raise ValueError(f"{day_iso} 的核心 trade 行键顺序非法")
                for row in output.orders:
                    if list(row.keys()) != list(ORDER_COLUMNS):
                        raise ValueError(f"{day_iso} 的核心 order 行键顺序非法")
                for row in output.cashflows:
                    if list(row.keys()) != list(CASHFLOW_COLUMNS):
                        raise ValueError(f"{day_iso} 的核心 cashflow 行键顺序非法")
                inflow = float(sum(float(row["amount"]) for row in output.cashflows))
                ending_equity = float(output.equity_row["equity"])
                base = prev_equity + inflow
                if base > 0.0:
                    twr_wealth *= ending_equity / base
                twr_cum = twr_wealth - 1.0
                cash_yield_amount = float(
                    sum(
                        float(event["amount"])
                        for event in output.events
                        if event.get("type") == "cash_yield"
                    )
                )
                equity_row = _ledger_equity_row(
                    output.equity_row,
                    cash_yield=cash_yield_amount,
                    months_outside_band=output.state.months_outside_band,
                    twr=twr_cum,
                )
                _validate_ledger_equity_row(equity_row, day_iso)
                new_equity.append(equity_row)
                new_trades.extend(output.trades)
                new_orders.extend(output.orders)
                new_cashflows.extend(output.cashflows)
                new_events.extend(output.events)
                total_contrib += inflow
                cur_state = output.state
                prev_equity = ending_equity
                prev_day = day

            last_day = dates_to_run[-1]
            last_day_iso = _iso(last_day)
            last_pos = pos[last_day]
            if last_pos + 1 < len(calendar) or (
                (last_day + pd.Timedelta(days=1)).month != last_day.month
            ):
                new_unverified_tail: dict[str, Any] | None = None
            else:
                if tail_state_before_payload is None:
                    raise ValueError("内部错误：未捕获尾部 step 前状态，无法记录未验证月末")
                new_unverified_tail = {
                    "date": last_day_iso,
                    "state_before": tail_state_before_payload,
                    "is_first_day": bool(tail_is_first),
                    "is_contribution_day": bool(tail_is_contrib),
                    "cash_yield_rate": float(tail_rate),
                }
            anchors: dict[str, dict[str, Any]] = {}
            for code in config.etf_codes:
                anchors[code] = {
                    "date": last_day_iso,
                    "close_qfq": float(bars_by_day[last_day][code]["close"]),
                }
            new_total_days = int(payload["trading_days"]) + len(dates_to_run)
            used_sources = sorted(
                set(payload.get("cash_yield_sources_used", [])) | {run_source}
            )
            if used_sources == ["file"]:
                overall_source = "file"
            elif used_sources == ["fallback"]:
                overall_source = "fallback"
            else:
                overall_source = "mixed"
            effective_cy_path = (
                str(Path(cash_yield_path))
                if cash_yield_path is not None
                else str(fund_data.DEFAULT_CASH_YIELD_PATH)
            )
            new_payload = dict(payload)
            new_payload.update(
                {
                    "last_run_date": last_day_iso,
                    "trading_days": new_total_days,
                    "qfq_anchors": anchors,
                    "cash_yield_source": overall_source,
                    "cash_yield_last_run_source": run_source,
                    "cash_yield_sources_used": used_sources,
                    "cash_yield_fallback_annual_yield": float(
                        config.cash_fallback_annual_yield
                    ),
                    "cash_yield_path": effective_cy_path,
                    "cash_yield_last_run_missing_dates": list(missing_dates),
                    "unverified_tail": copy.deepcopy(new_unverified_tail),
                }
            )
            last_eq = new_equity[-1]
            run_event = {
                "date": last_day_iso,
                "type": "run",
                "from_date": last_iso,
                "to_date": last_day_iso,
                "days": len(dates_to_run),
                "trading_days": new_total_days,
                "cash_yield_source": run_source,
                "cash_yield_fallback_annual_yield": float(
                    config.cash_fallback_annual_yield
                ),
                "cash_yield_missing_dates": list(missing_dates),
                "target_covered": bool(target_covered),
                "requested_date": _iso(requested_ts),
                "data_end": _iso(effective_target),
                "equity": float(last_eq["equity"]),
                "cash": float(cur_state.cash),
                "replayed_tail_month_end": bool(replay_applied),
            }
            run_event_line = _event_json_line(run_event, context="run")
            core_event_lines = [
                _event_json_line(event, context=f"事件 {last_day_iso}") for event in new_events
            ]
            equity_lines = [
                _csv_line(LEDGER_EQUITY_COLUMNS, row, row["date"]) for row in new_equity
            ]
            trade_lines = [
                _csv_line(TRADE_COLUMNS, row, row["date"]) for row in new_trades
            ]
            order_lines = [
                _csv_line(ORDER_COLUMNS, row, str(row["exec_date"])) for row in new_orders
            ]
            cashflow_lines = [
                _csv_line(CASHFLOW_COLUMNS, row, row["date"]) for row in new_cashflows
            ]

            def _existing(name: str) -> str:
                return (ledger_dir / name).read_text(encoding="utf-8")

            def _equity_text(existing: str) -> str:
                """若本次 run 补检了未验证尾部，先原位替换 equity.csv 末行的 months 列。"""
                if replay_equity_row is None:
                    return existing
                lines = existing.splitlines()
                position = len(lines) - 1
                while position >= 0 and not lines[position].strip():
                    position -= 1
                if position < 0:
                    raise ValueError(
                        "尾部月末补检：equity.csv 为空，无法更新末行（账本不一致）"
                    )
                lines[position] = _csv_line(
                    LEDGER_EQUITY_COLUMNS,
                    replay_equity_row,
                    replay_equity_row["date"],
                )
                return "\n".join(lines) + "\n"

            new_texts = {
                EQUITY_CSV: _append_text(
                    _equity_text(_existing(EQUITY_CSV)), equity_lines
                ),
                TRADES_CSV: _append_text(_existing(TRADES_CSV), trade_lines),
                ORDERS_CSV: _append_text(_existing(ORDERS_CSV), order_lines),
                CASHFLOWS_CSV: _append_text(_existing(CASHFLOWS_CSV), cashflow_lines),
                EVENTS_JSONL: _append_text(
                    _existing(EVENTS_JSONL),
                    [*replay_event_lines, *core_event_lines, run_event_line],
                ),
                STATE_JSON: _strict_json_text(
                    _state_payload(cur_state), what="state.json"
                ),
                PORTFOLIO_JSON: _strict_json_text(new_payload, what="portfolio.json"),
            }
            # 全部在内存中构造/校验完毕后再逐个原子替换（portfolio.json 最后写）。
            for name in (
                EQUITY_CSV,
                TRADES_CSV,
                ORDERS_CSV,
                CASHFLOWS_CSV,
                EVENTS_JSONL,
                STATE_JSON,
                PORTFOLIO_JSON,
            ):
                _atomic_write_text(ledger_dir / name, new_texts[name])
            if not target_covered:
                _warn_uncovered(_iso(requested_ts), _iso(effective_target))
            return {
                "noop": False,
                "portfolio_id": pid,
                "dates": [_iso(day) for day in dates_to_run],
                "from_date": dates_to_run[0] and _iso(dates_to_run[0]),
                "to_date": last_day_iso,
                "last_run_date": last_day_iso,
                "trading_days": new_total_days,
                "equity": float(last_eq["equity"]),
                "cash": float(cur_state.cash),
                "contributions": float(total_contrib),
                "trades": copy.deepcopy(new_trades),
                "orders": copy.deepcopy(new_orders),
                "cashflows": copy.deepcopy(new_cashflows),
                "events_count": len(replay_event_lines) + len(core_event_lines) + 1,
                "months_outside_band": int(cur_state.months_outside_band),
                "pending_orders": copy.deepcopy(cur_state.pending_orders),
                "replayed_tail_month_end": bool(replay_applied),
                "unverified_tail": copy.deepcopy(new_unverified_tail),
                "cash_yield_source": run_source,
                "cash_yield_overall_source": overall_source,
                "cash_yield_fallback_annual_yield": float(
                    config.cash_fallback_annual_yield
                ),
                "cash_yield_missing_dates": list(missing_dates),
                "target_covered": bool(target_covered),
                "requested_date": _iso(requested_ts),
                "data_end": _iso(effective_target),
                "first_run": bool(first_run),
                "unhandled_errors": len(unhandled),
            }
        except Exception as exc:  # noqa: BLE001 -- 必须记一条 error 再抛给 CLI/调用方
            _append_error_event(ledger_dir, error_date, exc)
            raise
    finally:
        _release_lock(lock_path)


# ------------------------------------------------------------------ TWR / 指标（纯函数）


def compute_twr_metrics(
    equity_rows: Sequence[Mapping[str, Any]],
    cashflow_rows: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """按开盘外部现金流切分的精确 TWR。

    公式（``github-research-accounting.md`` §3(a)）：
    ``r_t = E_t / (E_{t-1} + C_t) - 1``；``C_t`` = 当日开盘入金（initial +
    contribution，来自 cashflows，不含买卖/费用/利息）；首日前 ``E_{-1}=0``；
    ``E_{t-1} + C_t <= 0`` 的零资本日跳过；``TWR = Π(1+r_t) - 1``；
    年化 ``(1+TWR)^(365 / 区间自然日数) - 1``（区间=首末权益日之差；≤0 或
    无正资本观察 → 不年化 None）。回撤：TWR 财富曲线（起点 1.0）最大回撤与
    账户权益曲线最大回撤**分开**计算，均返回正的幅度（0.10 = 回撤 10%）。
    日波动年化用样本标准差 × sqrt(252)（仅作报告辅助；<2 个收益观察 → None）。

    ``equity_rows`` 每行至少含 date/equity；``cashflow_rows`` 每行含 date/amount
    （可选 kind，忽略）。现金流日期不在权益序列 → ValueError。返回严格 JSON
    可序列化 dict，``daily`` 含每日 ``equity / inflow / capital_base / return /
    wealth / twr / twr_drawdown / equity_drawdown``。
    """
    if isinstance(equity_rows, (str, bytes)) or not isinstance(equity_rows, Sequence):
        raise ValueError("equity_rows 必须是行序列")
    if cashflow_rows is not None and (
        isinstance(cashflow_rows, (str, bytes))
        or not isinstance(cashflow_rows, Sequence)
    ):
        raise ValueError("cashflow_rows 必须是行序列")
    rows: list[tuple[str, pd.Timestamp, float]] = []
    for index, raw in enumerate(equity_rows):
        if not isinstance(raw, Mapping):
            raise ValueError(f"equity_rows[{index}] 必须是 Mapping")
        if "date" not in raw or "equity" not in raw:
            raise ValueError(f"equity_rows[{index}] 缺少 date/equity")
        ts = _parse_date(raw["date"], f"equity_rows[{index}].date")
        equity = _finite_real(raw["equity"], f"equity_rows[{index}].equity")
        if equity < 0.0:
            raise ValueError(f"equity_rows[{index}].equity 不能为负：{equity!r}")
        rows.append((_iso(ts), ts, equity))
    for (_, prev_ts, _), (_, cur_ts, _) in zip(rows, rows[1:]):
        if cur_ts <= prev_ts:
            raise ValueError(
                f"equity_rows 日期必须严格递增：{_iso(prev_ts)} -> {_iso(cur_ts)}"
            )
    date_index = {iso: i for i, (iso, _, _) in enumerate(rows)}
    inflow_by_date: dict[str, float] = {}
    for index, raw in enumerate(cashflow_rows or []):
        if not isinstance(raw, Mapping):
            raise ValueError(f"cashflow_rows[{index}] 必须是 Mapping")
        if "date" not in raw or "amount" not in raw:
            raise ValueError(f"cashflow_rows[{index}] 缺少 date/amount")
        iso = _iso(_parse_date(raw["date"], f"cashflow_rows[{index}].date"))
        if iso not in date_index:
            raise ValueError(
                f"现金流日期 {iso} 不在权益序列中（无法作为外部入金切分 TWR）"
            )
        amount = _finite_real(raw["amount"], f"cashflow_rows[{index}].amount")
        if amount < 0.0:
            raise ValueError(f"cashflow_rows[{index}].amount 不能为负：{amount!r}")
        inflow_by_date[iso] = inflow_by_date.get(iso, 0.0) + amount
    if not rows:
        return {
            "twr": 0.0,
            "annualized_twr": None,
            "calendar_days": 0,
            "twr_max_drawdown": 0.0,
            "equity_max_drawdown": 0.0,
            "annualized_volatility": None,
            "observations": 0,
            "first_date": None,
            "last_date": None,
            "total_inflows": 0.0,
            "daily": [],
        }
    daily: list[dict[str, Any]] = []
    prev_equity = 0.0
    wealth = 1.0
    observations = 0
    for iso, _, equity in rows:
        inflow = float(inflow_by_date.get(iso, 0.0))
        base = prev_equity + inflow
        if base > 0.0:
            daily_return = equity / base - 1.0
            wealth *= 1.0 + daily_return
            observations += 1
        else:
            daily_return = None
        daily.append(
            {
                "date": iso,
                "equity": equity,
                "inflow": inflow,
                "capital_base": base,
                "return": daily_return,
                "wealth": wealth,
                "twr": wealth - 1.0,
            }
        )
        prev_equity = equity
    peak_twr = 1.0
    twr_drawdown = 0.0
    peak_equity: float | None = None
    equity_drawdown = 0.0
    for row in daily:
        if peak_twr > 0.0:
            twr_drawdown = max(twr_drawdown, (peak_twr - row["wealth"]) / peak_twr)
        peak_twr = max(peak_twr, row["wealth"])
        row["twr_drawdown"] = float(twr_drawdown)
        if peak_equity is None:
            peak_equity = row["equity"]
        if peak_equity > 0.0:
            equity_drawdown = max(
                equity_drawdown, (peak_equity - row["equity"]) / peak_equity
            )
        peak_equity = max(peak_equity, row["equity"])
        row["equity_drawdown"] = float(equity_drawdown)
    twr = wealth - 1.0
    calendar_days = int((rows[-1][1] - rows[0][1]).days)
    annualized: float | None = None
    if calendar_days > 0 and observations > 0:
        growth = 1.0 + twr
        if growth > 0.0:
            annualized = growth ** (365.0 / float(calendar_days)) - 1.0
        elif growth == 0.0:
            annualized = -1.0
    observed_returns = [row["return"] for row in daily if row["return"] is not None]
    volatility: float | None = None
    if len(observed_returns) >= 2:
        volatility = float(statistics.stdev(observed_returns) * math.sqrt(252.0))
    return {
        "twr": float(twr),
        "annualized_twr": None if annualized is None else float(annualized),
        "calendar_days": calendar_days,
        "twr_max_drawdown": float(twr_drawdown),
        "equity_max_drawdown": float(equity_drawdown),
        "annualized_volatility": volatility,
        "observations": observations,
        "first_date": rows[0][0],
        "last_date": rows[-1][0],
        "total_inflows": float(sum(inflow_by_date.values())),
        "daily": daily,
    }


# ------------------------------------------------------------------ 回测（纯函数单分支）


def _backtest_calendar(
    config: PermanentConfig,
    etf_frames: Mapping[str, pd.DataFrame],
    start_ts: pd.Timestamp,
    end_ts: pd.Timestamp,
    index_frame: pd.DataFrame | None,
) -> tuple[list[pd.Timestamp], list[pd.Timestamp]]:
    """返回 (从首个处理日到全部可用指数日的日历, 回测区间内处理的交易日)。

    * 起点：与 ``run_portfolio`` 相同的回看边界判定（``_resolve_start_boundary``）；
      不接受 7 天启发式静默挪后首日，也不接受数据头部缺失。
    * 终点：``end_ts`` 必须是真实且被数据覆盖的**指数交易日**；非交易日或超出
      数据 → 硬失败（不再容忍 7 天并静默缩短）。
    * 返回的日历可含 ``end_ts`` 之后的行（用于由完整日历判定最后月末）；
      ``processed`` 只含 ``<= end_ts`` 的交易日。
    """
    if index_frame is not None:
        if not isinstance(index_frame, pd.DataFrame):
            raise ValueError(
                f"index_frame 必须是 pandas DataFrame，收到 {type(index_frame).__name__}"
            )
        if index_frame.empty or "date" not in index_frame.columns:
            raise ValueError("index_frame 为空或缺少 date 列")
        dates = _series_dates(index_frame["date"], "index_frame")
        if dates.duplicated().any():
            dup = sorted(
                {_iso(pd.Timestamp(d)) for d in dates[dates.duplicated(keep=False)].tolist()}
            )
            raise ValueError(f"指数日期重复：{dup}（数据缺失/重复硬失败）")
        all_dates = sorted({pd.Timestamp(d).normalize() for d in dates.tolist()})
    else:
        if not isinstance(etf_frames, Mapping):
            raise ValueError("etf_frames 必须是 Mapping（code -> DataFrame）")
        missing = [code for code in config.etf_codes if code not in etf_frames]
        if missing:
            raise ValueError(f"ETF 行情数据缺失：{missing}（配置要求全部 ETF）")
        collected: set[pd.Timestamp] = set()
        for code in config.etf_codes:
            frame = etf_frames[code]
            if not isinstance(frame, pd.DataFrame) or "date" not in frame.columns:
                raise ValueError(f"ETF {code} 数据缺少 date 列或不是 DataFrame")
            dates = _series_dates(frame["date"], f"ETF {code}")
            for d in dates.tolist():
                collected.add(pd.Timestamp(d).normalize())
        all_dates = sorted(collected)
    if not all_dates:
        raise ValueError(
            f"回测区间起点 {_iso(start_ts)} 前后没有可用指数/ETF 交易日（请检查数据覆盖）"
        )
    first_processed = _resolve_start_boundary(
        all_dates, start_ts, index_code=config.index_code, context="回测起点"
    )
    all_set = set(all_dates)
    if end_ts not in all_set:
        if end_ts > all_dates[-1]:
            raise ValueError(
                f"数据尚未覆盖到回测终点 {_iso(end_ts)}（最新指数交易日 "
                f"{_iso(all_dates[-1])}）；不做静默缩短"
            )
        raise ValueError(
            f"回测结束日 {_iso(end_ts)} 不是指数交易日（必须为实际且被数据覆盖的"
            "指数交易日；不做静默缩短）"
        )
    calendar = [d for d in all_dates if d >= first_processed]
    processed = [d for d in calendar if d <= end_ts]
    if not processed:
        raise ValueError(
            f"回测区间 {_iso(start_ts)} ~ {_iso(end_ts)} 内无指数交易日"
        )
    return calendar, processed


def _average_weights(daily: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    if not daily:
        return {"stock": 0.0, "bond": 0.0, "gold": 0.0, "cash": 0.0}
    n = float(len(daily))
    return {
        cls: float(sum(float(row[f"{cls}_weight"]) for row in daily) / n)
        for cls in BROAD_CLASSES
    }


def _yearly_breakdown(
    daily: Sequence[Mapping[str, Any]],
    cashflows: Sequence[Mapping[str, Any]],
    trades: Sequence[Mapping[str, Any]],
    events: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    years = sorted({int(str(row["date"])[:4]) for row in daily})
    out: list[dict[str, Any]] = []
    for year in years:
        prefix = f"{year}-"
        rows = [row for row in daily if str(row["date"]).startswith(prefix)]
        first_index = next(
            i for i, row in enumerate(daily) if str(row["date"]).startswith(prefix)
        )
        opening_equity = float(daily[first_index - 1]["equity"]) if first_index > 0 else 0.0
        cfs = [c for c in cashflows if str(c["date"]).startswith(prefix)]
        trs = [t for t in trades if str(t["date"]).startswith(prefix)]
        evs = [e for e in events if str(e.get("date", "")).startswith(prefix)]
        wealth = 1.0
        peak_wealth = 1.0
        twr_dd = 0.0
        returns: list[float] = []
        for row in rows:
            daily_return = row["return"]
            if daily_return is not None:
                wealth *= 1.0 + float(daily_return)
                returns.append(float(daily_return))
                if peak_wealth > 0.0:
                    twr_dd = max(twr_dd, (peak_wealth - wealth) / peak_wealth)
                peak_wealth = max(peak_wealth, wealth)
        peak_equity = None
        equity_dd = 0.0
        for row in rows:
            equity = float(row["equity"])
            if peak_equity is None:
                peak_equity = equity
            if peak_equity > 0.0:
                equity_dd = max(equity_dd, (peak_equity - equity) / peak_equity)
            peak_equity = max(peak_equity, equity)
        month_end_checks = sum(
            1 for e in evs if e.get("type") == "month_end_check"
        )
        outside_month_ends = sum(
            1
            for e in evs
            if e.get("type") == "month_end_check" and e.get("outside_band")
        )
        triggered = [
            str(e.get("order_date", e.get("date")))
            for e in evs
            if e.get("type") == "rebalance_triggered"
        ]
        out.append(
            {
                "year": year,
                "start_date": str(rows[0]["date"]),
                "end_date": str(rows[-1]["date"]),
                "trading_days": len(rows),
                "opening_equity": opening_equity,
                "ending_equity": float(rows[-1]["equity"]),
                "contributions": float(sum(float(c["amount"]) for c in cfs)),
                "twr": float(wealth - 1.0),
                "twr_max_drawdown": float(twr_dd),
                "equity_max_drawdown": float(equity_dd),
                "annualized_volatility": (
                    float(statistics.stdev(returns) * math.sqrt(252.0))
                    if len(returns) >= 2
                    else None
                ),
                "total_costs": float(sum(float(t["cost"]) for t in trs)),
                "total_cash_yield": float(
                    sum(float(row["cash_yield"]) for row in rows)
                ),
                "rebalance_count": len(triggered),
                "rebalance_triggered_dates": triggered,
                "month_end_checks": month_end_checks,
                "outside_band_month_ends": outside_month_ends,
                "average_weights": _average_weights(rows),
            }
        )
    return out


def _buy_and_hold_benchmark(
    code: str,
    bars: Mapping[pd.Timestamp, Mapping[str, Any]],
    processed: Sequence[pd.Timestamp],
    cashflows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """同外部现金流买入持有基准：入金日开盘买入、零费用、可小数份额、收盘盯市。"""
    inflow_by_date: dict[str, float] = {}
    for row in cashflows:
        day = str(row["date"])
        inflow_by_date[day] = inflow_by_date.get(day, 0.0) + float(row["amount"])
    shares = 0.0
    equity_daily: list[dict[str, Any]] = []
    for day in processed:
        iso = _iso(day)
        bar = bars[day]
        inflow = inflow_by_date.get(iso, 0.0)
        if inflow > 0.0:
            shares += inflow / float(bar["open"])
        equity_daily.append(
            {"date": iso, "equity": shares * float(bar["close"]), "inflow": inflow}
        )
    cf_rows = [
        {"date": str(row["date"]), "amount": float(row["amount"])} for row in cashflows
    ]
    metrics = compute_twr_metrics(equity_daily, cf_rows)
    by_year: dict[int, list[dict[str, Any]]] = {}
    for row in metrics["daily"]:
        by_year.setdefault(int(row["date"][:4]), []).append(row)
    yearly: list[dict[str, Any]] = []
    for year in sorted(by_year):
        rows = by_year[year]
        wealth = 1.0
        peak = 1.0
        twr_dd = 0.0
        for row in rows:
            daily_return = row["return"]
            if daily_return is not None:
                wealth *= 1.0 + float(daily_return)
                if peak > 0.0:
                    twr_dd = max(twr_dd, (peak - wealth) / peak)
                peak = max(peak, wealth)
        yearly.append(
            {
                "year": year,
                "twr": float(wealth - 1.0),
                "twr_max_drawdown": float(twr_dd),
                "ending_equity": float(rows[-1]["equity"]),
                "contributions": float(sum(float(row["inflow"]) for row in rows)),
            }
        )
    return {
        "code": code,
        "method": (
            "same external cashflows as the branch; each inflow invested at that "
            f"day's open in {code}; fractional shares, zero costs; marked at close"
        ),
        "total_contributions": float(metrics["total_inflows"]),
        "ending_equity": (
            float(metrics["daily"][-1]["equity"]) if metrics["daily"] else 0.0
        ),
        "twr": float(metrics["twr"]),
        "annualized_twr": metrics["annualized_twr"],
        "calendar_days": int(metrics["calendar_days"]),
        "twr_max_drawdown": float(metrics["twr_max_drawdown"]),
        "equity_max_drawdown": float(metrics["equity_max_drawdown"]),
        "annualized_volatility": metrics["annualized_volatility"],
        "observations": int(metrics["observations"]),
        "yearly": yearly,
    }


def run_permanent_backtest(
    config: PermanentConfig,
    etf_frames: Mapping[str, pd.DataFrame],
    *,
    start_date: Any,
    end_date: Any,
    initial_capital: float = 0.0,
    monthly_total: float | None = None,
    cash_yield: Any = None,
    cash_ytd_yields: Mapping[Any, Any] | None = None,
    index_frame: pd.DataFrame | None = None,
    benchmark_code: str | None = BENCHMARK_CODE,
    branch: str = "main",
) -> dict[str, Any]:
    """单分支永久组合核心回测（纯函数：不读文件/不联网/不写账本）。

    与模拟盘共用 ``step_permanent_day``；``initial_capital`` 种子化 state.cash
    并在首日作为 ``initial`` 现金流；``monthly_total``（None=config 值）乘以
    ``config.core_share`` 作为核心月供（默认 5000 → 4750）；主动仓 250 不进入。
    固定本金分支应传 ``monthly_total=0.0``：此时所有日 ``is_contribution_day=False``
    （Task 3 裁定），只在首日用 initial 现金投入。

    ``cash_yield``：``fund_data.CashYield``（优先）；也可用 ``cash_ytd_yields``
    （日期/年份 → 年化小数）便捷传入；都为 None → fallback。任一处理日缺失
    → 整个分支 fallback 并标 ``cash_yield_source="fallback"``。
    ``index_frame`` 提供完整指数日历（可含 end_date 之后的行以判定最后月末）；
    省略时以 ETF 帧日期并集为日历。返回严格 JSON 可序列化指标/daily/交易。
    """
    if not isinstance(config, PermanentConfig):
        raise TypeError(
            f"config 必须是 PermanentConfig，收到 {type(config).__name__}"
        )
    if not isinstance(etf_frames, Mapping):
        raise ValueError("etf_frames 必须是 Mapping（code -> DataFrame）")
    if not isinstance(branch, str) or not branch:
        raise ValueError("branch 必须是非空字符串")
    if benchmark_code is not None and not isinstance(benchmark_code, str):
        raise ValueError("benchmark_code 必须是字符串或 None")
    initial = _nonneg_real(initial_capital, "initial_capital")
    monthly = (
        config.monthly_total
        if monthly_total is None
        else _nonneg_real(monthly_total, "monthly_total")
    )
    start_ts = _parse_date(start_date, "start_date")
    end_ts = _parse_date(end_date, "end_date")
    if end_ts < start_ts:
        raise ValueError(
            f"回测起止日期非法：start_date {_iso(start_ts)} 晚于 end_date {_iso(end_ts)}"
        )
    branch_config = replace(
        config, initial_capital=float(initial), monthly_total=float(monthly)
    )
    calendar, processed = _backtest_calendar(
        branch_config, etf_frames, start_ts, end_ts, index_frame
    )
    check_codes = list(branch_config.etf_codes)
    if (
        benchmark_code
        and benchmark_code not in check_codes
        and benchmark_code in etf_frames
    ):
        check_codes.append(benchmark_code)
    _check_etf_dates_within_calendar(
        etf_frames,
        check_codes,
        set(calendar),
        start_ts=start_ts,
        end_ts=processed[-1],
        index_code=config.index_code,
    )
    bars_by_day = _validate_etf_frames(branch_config, etf_frames, processed)
    month_end_set = _month_end_dates(calendar)
    pos = {day: i for i, day in enumerate(calendar)}
    run_source, yields_by_day, missing_dates = _annual_yields_for_days(
        cash_yield,
        processed,
        config=branch_config,
        ytd_yields=(cash_ytd_yields if cash_yield is None else None),
    )
    rates = _cash_yield_rates(processed, yields_by_day, first_day_prev=None)
    state = PermanentState(
        cash=float(initial),
        positions={code: [] for code in branch_config.etf_codes},
        pending_orders=[],
        months_outside_band=0,
    )
    raw_daily: list[dict[str, Any]] = []
    trades: list[dict[str, Any]] = []
    orders: list[dict[str, Any]] = []
    cashflows: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    for index, day in enumerate(processed):
        is_first = index == 0
        prior_idx = calendar[pos[day] - 1] if pos[day] > 0 else None
        is_contrib = bool(
            monthly > 0.0
            and (is_first or (prior_idx is not None and prior_idx.month != day.month))
        )
        day_data = DayData(
            trade_date=day,
            bars=bars_by_day[day],
            is_first_day=is_first,
            is_contribution_day=is_contrib,
            is_month_end=bool(day in month_end_set),
            cash_yield_rate=float(rates[day]),
        )
        output = step_permanent_day(branch_config, state, day_data)
        cash_yield_amount = float(
            sum(
                float(event["amount"])
                for event in output.events
                if event.get("type") == "cash_yield"
            )
        )
        row = _ledger_equity_row(
            output.equity_row,
            cash_yield=cash_yield_amount,
            months_outside_band=output.state.months_outside_band,
            twr=0.0,
        )
        raw_daily.append(row)
        trades.extend(copy.deepcopy(output.trades))
        orders.extend(copy.deepcopy(output.orders))
        cashflows.extend(copy.deepcopy(output.cashflows))
        events.extend(copy.deepcopy(output.events))
        state = output.state
    metrics = compute_twr_metrics(
        [{"date": row["date"], "equity": row["equity"]} for row in raw_daily],
        [
            {"date": row["date"], "kind": row["kind"], "amount": row["amount"]}
            for row in cashflows
        ],
    )
    daily: list[dict[str, Any]] = []
    for row, calc in zip(raw_daily, metrics["daily"]):
        merged = dict(row)
        merged["twr"] = calc["twr"]
        merged["inflow"] = calc["inflow"]
        merged["return"] = calc["return"]
        daily.append(merged)
    yearly = _yearly_breakdown(daily, cashflows, trades, events)
    stress_years = [entry for entry in yearly if entry["year"] in STRESS_YEARS]
    stress_years_missing = [
        year for year in STRESS_YEARS if year not in {entry["year"] for entry in yearly}
    ]
    triggered_dates = [
        str(event.get("order_date", event.get("date")))
        for event in events
        if event.get("type") == "rebalance_triggered"
    ]
    total_costs = float(sum(float(row["cost"]) for row in trades))
    total_cash_yield = float(sum(row["cash_yield"] for row in daily))
    benchmark = None
    if benchmark_code:
        if benchmark_code in branch_config.etf_codes:
            bench_bars = {day: bars_by_day[day][benchmark_code] for day in processed}
            benchmark = _buy_and_hold_benchmark(
                benchmark_code, bench_bars, processed, cashflows
            )
        elif benchmark_code in etf_frames and etf_frames[benchmark_code] is not None:
            bench_bars = _validate_one_etf_frame(
                benchmark_code, etf_frames[benchmark_code], processed
            )
            benchmark = _buy_and_hold_benchmark(
                benchmark_code, bench_bars, processed, cashflows
            )
    events_summary: dict[str, int] = {}
    for event in events:
        key = str(event.get("type"))
        events_summary[key] = events_summary.get(key, 0) + 1
    return {
        "branch": branch,
        "start_date": _iso(processed[0]),
        "end_date": _iso(processed[-1]),
        "requested_start_date": _iso(start_ts),
        "requested_end_date": _iso(end_ts),
        "trading_days": len(processed),
        "initial_capital": float(initial),
        "monthly_total": float(monthly),
        "monthly_core": float(branch_config.monthly_core),
        "core_share": float(branch_config.core_share),
        "total_contributions": float(
            sum(float(row["amount"]) for row in cashflows)
        ),
        "ending_equity": float(daily[-1]["equity"]),
        "twr": float(metrics["twr"]),
        "annualized_twr": metrics["annualized_twr"],
        "calendar_days": int(metrics["calendar_days"]),
        "observations": int(metrics["observations"]),
        "twr_max_drawdown": float(metrics["twr_max_drawdown"]),
        "equity_max_drawdown": float(metrics["equity_max_drawdown"]),
        "annualized_volatility": metrics["annualized_volatility"],
        "total_costs": total_costs,
        "total_cash_yield": total_cash_yield,
        "total_trades": len(trades),
        "total_orders": len(orders),
        "rebalance_count": len(triggered_dates),
        "rebalance_triggered_dates": triggered_dates,
        "cash_yield_source": run_source,
        "cash_yield_fallback_annual_yield": float(
            branch_config.cash_fallback_annual_yield
        ),
        "cash_yield_missing_dates": missing_dates,
        "average_weights": _average_weights(daily),
        "yearly": yearly,
        "stress_years": stress_years,
        "stress_years_missing": stress_years_missing,
        "benchmark": benchmark,
        "daily": daily,
        "trades": trades,
        "orders": orders,
        "cashflows": cashflows,
        "events_summary": dict(sorted(events_summary.items())),
    }


def run_backtest_branches(
    config: PermanentConfig,
    etf_frames: Mapping[str, pd.DataFrame],
    *,
    start_date: Any,
    end_date: Any,
    cash_yield: Any = None,
    cash_ytd_yields: Mapping[Any, Any] | None = None,
    index_frame: pd.DataFrame | None = None,
    main_initial_capital: float = 0.0,
    main_monthly_total: float | None = None,
    fixed_initial_capital: float = FIXED_CAPITAL_INITIAL,
    benchmark_code: str | None = BENCHMARK_CODE,
) -> dict[str, Any]:
    """跑主分支（定投：0 起始 + 月供总额 5000 → 核心 4750）与固定本金分支
    （100,000 起始、monthly_total=0、is_contribution_day=False），两者完全分开。"""
    if not isinstance(config, PermanentConfig):
        raise TypeError(f"config 必须是 PermanentConfig，收到 {type(config).__name__}")
    main = run_permanent_backtest(
        config,
        etf_frames,
        start_date=start_date,
        end_date=end_date,
        initial_capital=main_initial_capital,
        monthly_total=main_monthly_total,
        cash_yield=cash_yield,
        cash_ytd_yields=cash_ytd_yields,
        index_frame=index_frame,
        benchmark_code=benchmark_code,
        branch="main",
    )
    fixed = run_permanent_backtest(
        config,
        etf_frames,
        start_date=start_date,
        end_date=end_date,
        initial_capital=fixed_initial_capital,
        monthly_total=0.0,
        cash_yield=cash_yield,
        cash_ytd_yields=cash_ytd_yields,
        index_frame=index_frame,
        benchmark_code=benchmark_code,
        branch="fixed",
    )
    benchmark_meta = None
    if benchmark_code:
        benchmark_meta = {
            "code": benchmark_code,
            "method": (
                "same external cashflows as each branch; each inflow invested at that "
                "day's open; fractional shares, zero costs; marked at close"
            ),
        }
    return {
        "branches": {"main": main, "fixed": fixed},
        "benchmark": benchmark_meta,
    }


# ------------------------------------------------------------------ 回测编排 / Markdown


def _fmt_pct(value: Any, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "n/a"
    if not math.isfinite(number):
        return "n/a"
    return f"{number * 100.0:.{digits}f}%"


def _fmt_money(value: Any) -> str:
    if value is None:
        return "n/a"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "n/a"
    if not math.isfinite(number):
        return "n/a"
    return f"{number:,.2f}"


def render_backtest_markdown(report: Mapping[str, Any]) -> str:
    """把 ``run_backtest`` 的报告 dict 渲染为确定性 Markdown（中文）。"""
    if not isinstance(report, Mapping):
        raise ValueError("report 必须是 Mapping")
    req = report.get("requested", {})
    data = report.get("data", {})
    strategy = report.get("strategy", {})
    cy = report.get("cash_yield", {})
    branches = report.get("branches", {})
    main = branches.get("main", {})
    fixed = branches.get("fixed", {})
    lines: list[str] = []
    lines.append("# 永久组合核心回测报告")
    lines.append("")
    lines.append(f"- 组合标签：{report.get('portfolio', '')}")
    lines.append(f"- 生成日期：{report.get('generated_at', '')}")
    lines.append(
        f"- 请求区间：{req.get('start_date', '')} ~ {req.get('end_date', '')}；"
        f"实际处理：{data.get('start_date', '')} ~ {data.get('end_date', '')}"
        f"（{data.get('trading_days', 0)} 个指数交易日）"
    )
    lines.append(
        f"- 数据来源：source={data.get('source', '')}，refresh={data.get('refresh', '')}，"
        f"cache_dir={data.get('cache_dir')}；指数 {data.get('index_code', '')}"
        f"（{data.get('index_rows', 0)} 行）"
    )
    lines.append(
        f"- 主分支：初始资金 {_fmt_money(req.get('initial_capital'))}"
        f"；月供总额 {_fmt_money(strategy.get('total_monthly'))}"
        f" → 核心月供 {_fmt_money(strategy.get('monthly_core'))}"
        f" + 主动仓月供 {_fmt_money(strategy.get('monthly_active'))}"
        "（主动仓月供不进入核心回测）"
    )
    lines.append(
        f"- 固定本金分支：初始资金 {_fmt_money(strategy.get('fixed_initial_capital'))}，monthly_total=0，"
        "is_contribution_day=False；只投核心。"
    )
    lines.append("")
    lines.append("## 数据与现金收益")
    lines.append("")
    lines.append("| ETF | 行数 | 首日 | 末日 | snapshot_date | source |")
    lines.append("|---|---:|---|---|---|---|")
    for code, meta in data.get("etf", {}).items():
        lines.append(
            f"| {code} | {meta.get('rows', 0)} | {meta.get('first_date', '')} | "
            f"{meta.get('last_date', '')} | {', '.join(meta.get('snapshot_dates', [])) or 'n/a'} | "
            f"{', '.join(meta.get('sources', [])) or 'n/a'} |"
        )
    lines.append("")
    lines.append(
        f"- 现金收益来源：**{cy.get('source')}**；fallback 年化常数 "
        f"{_fmt_pct(cy.get('fallback_annual_yield'), 4)}；路径：{cy.get('path')}"
    )
    lines.append(f"- 说明：{cy.get('note', '')}")
    lines.append("")
    lines.append("## 主要结果")
    lines.append("")
    lines.append(
        "| 分支 | 初始资金 | 月供总额 | 核心月供 | 累计投入 | 期末权益 | TWR | TWR 年化 | "
        "TWR 最大回撤 | 权益最大回撤 | 年化波动 | 费用 | 再平衡次数 |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for label, row in (("主分支（定投）", main), ("固定本金分支", fixed)):
        lines.append(
            f"| {label} | {_fmt_money(row.get('initial_capital'))} | "
            f"{_fmt_money(row.get('monthly_total'))} | {_fmt_money(row.get('monthly_core'))} | "
            f"{_fmt_money(row.get('total_contributions'))} | {_fmt_money(row.get('ending_equity'))} | "
            f"{_fmt_pct(row.get('twr'))} | {_fmt_pct(row.get('annualized_twr'))} | "
            f"{_fmt_pct(row.get('twr_max_drawdown'))} | {_fmt_pct(row.get('equity_max_drawdown'))} | "
            f"{_fmt_pct(row.get('annualized_volatility'))} | {_fmt_money(row.get('total_costs'))} | "
            f"{row.get('rebalance_count', 0)} |"
        )
    lines.append("")
    lines.append(
        "> TWR：`r_t = E_t / (E_{t-1} + C_t) - 1`，`C_t` 为当日开盘外部入金（首日 initial + 当月 contribution），"
        "零资本日跳过，`TWR = Π(1+r_t) - 1`；年化 `=(1+TWR)^(365/区间自然日数)-1`。"
        "TWR 最大回撤基于 TWR 财富曲线（起点 1.0），权益最大回撤基于账户权益曲线；两者分开报告。"
        "年化波动=日收益样本标准差×sqrt(252)（辅助口径）。"
    )
    lines.append("")

    def _yearly_table(title: str, branch: Mapping[str, Any]) -> None:
        lines.append(title)
        lines.append("")
        lines.append(
            "| 年份 | 期初权益 | 期末权益 | 当年投入 | TWR | TWR 最大回撤 | 权益最大回撤 | "
            "年化波动 | 费用 | 越界月末数 | 触发再平衡月份 |"
        )
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
        for row in branch.get("yearly", []):
            triggered = ", ".join(row.get("rebalance_triggered_dates", [])) or "无"
            lines.append(
                f"| {row.get('year')} | {_fmt_money(row.get('opening_equity'))} | "
                f"{_fmt_money(row.get('ending_equity'))} | {_fmt_money(row.get('contributions'))} | "
                f"{_fmt_pct(row.get('twr'))} | {_fmt_pct(row.get('twr_max_drawdown'))} | "
                f"{_fmt_pct(row.get('equity_max_drawdown'))} | {_fmt_pct(row.get('annualized_volatility'))} | "
                f"{_fmt_money(row.get('total_costs'))} | {row.get('outside_band_month_ends', 0)} | "
                f"{triggered} |"
            )
        lines.append("")

    lines.append("## 年度结果")
    lines.append("")
    _yearly_table(
        f"### 主分支（定投：核心 {_fmt_money(main.get('monthly_core'))}/月）", main
    )
    _yearly_table(
        f"### 固定本金分支（{_fmt_money(fixed.get('initial_capital'))} 起始，无定投）",
        fixed,
    )

    lines.append("## 压力年（2015 / 2016 / 2018 / 2022）")
    lines.append("")
    lines.append(
        "| 年份 | 主分支 TWR | 主分支 TWR 回撤 | 主分支权益回撤 | 主分支越界月末数 | 主分支触发月份 | "
        "固定分支 TWR | 固定分支 TWR 回撤 | 固定分支权益回撤 |"
    )
    lines.append("|---|---:|---:|---:|---:|---|---:|---:|---:|")
    main_stress = {row["year"]: row for row in main.get("stress_years", [])}
    fixed_stress = {row["year"]: row for row in fixed.get("stress_years", [])}
    for year in STRESS_YEARS:
        m_row = main_stress.get(year)
        f_row = fixed_stress.get(year)
        if m_row is None or f_row is None:
            lines.append(f"| {year} | 未覆盖 | 未覆盖 | 未覆盖 | 未覆盖 | 未覆盖 | 未覆盖 | 未覆盖 | 未覆盖 |")
            continue
        lines.append(
            f"| {year} | {_fmt_pct(m_row.get('twr'))} | {_fmt_pct(m_row.get('twr_max_drawdown'))} | "
            f"{_fmt_pct(m_row.get('equity_max_drawdown'))} | {m_row.get('outside_band_month_ends', 0)} | "
            f"{', '.join(m_row.get('rebalance_triggered_dates', [])) or '无'} | "
            f"{_fmt_pct(f_row.get('twr'))} | {_fmt_pct(f_row.get('twr_max_drawdown'))} | "
            f"{_fmt_pct(f_row.get('equity_max_drawdown'))} |"
        )
    lines.append("")

    lines.append("## 510300 买入持有基准（与各分支相同外部现金流）")
    lines.append("")
    lines.append(
        "| 分支 | 基准 | 累计投入 | 期末权益 | TWR | TWR 年化 | TWR 最大回撤 | 权益最大回撤 | 年化波动 |"
    )
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for label, row in (("主分支（定投）", main), ("固定本金分支", fixed)):
        bench = row.get("benchmark")
        if not bench:
            lines.append(f"| {label} | 不可用 | n/a | n/a | n/a | n/a | n/a | n/a | n/a |")
            continue
        lines.append(
            f"| {label} | {bench.get('code')} | {_fmt_money(bench.get('total_contributions'))} | "
            f"{_fmt_money(bench.get('ending_equity'))} | {_fmt_pct(bench.get('twr'))} | "
            f"{_fmt_pct(bench.get('annualized_twr'))} | {_fmt_pct(bench.get('twr_max_drawdown'))} | "
            f"{_fmt_pct(bench.get('equity_max_drawdown'))} | {_fmt_pct(bench.get('annualized_volatility'))} |"
        )
    lines.append("")
    lines.append(
        "- 方法：与所比较分支完全相同的外部现金流；每笔入金在入金日开盘价买入 510300，"
        "允许小数份额、零交易成本、按收盘价盯市；不是可交易策略，仅作股票基准对照。"
    )
    lines.append("")
    lines.append("## 费用、成本与再平衡")
    lines.append("")
    for label, row in (("主分支", main), ("固定本金分支", fixed)):
        lines.append(
            f"- {label}：交易 {row.get('total_trades', 0)} 笔；委托 {row.get('total_orders', 0)} 笔；"
            f"费用合计 {_fmt_money(row.get('total_costs'))} 元；再平衡触发 {row.get('rebalance_count', 0)} 次；"
            f"现金利息合计 {_fmt_money(row.get('total_cash_yield'))} 元；"
            f"平均权重 股票 {_fmt_pct(row.get('average_weights', {}).get('stock'))} / "
            f"债 {_fmt_pct(row.get('average_weights', {}).get('bond'))} / "
            f"金 {_fmt_pct(row.get('average_weights', {}).get('gold'))} / "
            f"现金 {_fmt_pct(row.get('average_weights', {}).get('cash'))}。"
        )
    lines.append("")
    lines.append("## 限制与说明")
    lines.append("")
    for note in report.get("notes", []):
        lines.append(f"- {note}")
    lines.append(
        "- 本报告由 `python -m bubble.permanent backtest` 自动生成；数字来自仓库内纯函数回测，"
        "不含任何手写或文章引用数字。"
    )
    lines.append("")
    return "\n".join(lines)


def run_backtest(
    *,
    portfolio: str = "backtest",
    start_date: Any = DEFAULT_BACKTEST_START,
    end_date: Any = DEFAULT_BACKTEST_END,
    initial_capital: float = 0.0,
    monthly_total: float | None = None,
    core_share: float | None = None,
    config_path: str | Path | None = None,
    source: str = "auto",
    refresh: bool = False,
    cache_dir: str | Path | None = DEFAULT_CACHE_DIR,
    cash_yield_path: str | Path | None = None,
    json_out: str | Path | None = None,
    markdown_out: str | Path | None = None,
    benchmark_code: str | None = BENCHMARK_CODE,
    index_fetcher: Callable[..., pd.DataFrame] | None = None,
    etf_fetcher: Callable[..., pd.DataFrame] | None = None,
    cash_yield_loader: Callable[..., Any] | None = None,
    today: Any = None,
) -> dict[str, Any]:
    """回测编排：取数（指数→ETF→现金收益）→ 两分支 → 指标/年度/基准 → JSON/Markdown。

    不写任何账本；``json_out`` / ``markdown_out`` 仅在全部计算成功后才写文件
    （父目录自动创建；相对路径按当前工作目录解析）。``source="cache"`` 严格
    只读缓存、不触网（指数走 sources.fetch_daily(source="cache")；ETF 严格读
    ``<cache_dir>/etf_bs/*.csv``）。主分支参数：initial_capital（默认 0）+
    monthly_total（默认 config.monthly_total=5000，核心得 4750）；固定本金
    分支固定为 100,000 + monthly_total=0。``core_share`` 覆盖时按比例缩放核心
    权重并令 active=1-core_share。返回报告 dict（同时含 ``outputs`` 路径）。

    边界/日历：指数请求含起点前约 30 自然日回看与终点所在自然月末+20 天
    （cache 模式截到缓存 min/max；auto 在缓存已覆盖请求日时截到缓存已有范围）；
    ``start_date`` 非交易日仅在回看覆盖时接受
    （数据头部缺失 → 报错，不静默挪首日）；``end_date`` 必须是实际且被覆盖的
    指数交易日（非交易日/超出数据 → 报错，不静默缩短）；ETF 取数下界为请求
    起点（非交易日时为其前一个指数交易日），ETF 日期并集从 requested start 起
    与指数日历比对，ETF 有行而指数缺该日 → 报错点名日期。
    ``data.index_rows`` 是取到的指数行数（含回看/地平线），
    ``data.index_fetch_start/index_fetch_end`` 记录请求窗口。
    """
    if source not in ("auto", "cache"):
        raise ValueError(f"未知数据源：{source!r}（可选：auto / cache）")
    if source == "cache" and refresh:
        raise ValueError(
            "--refresh 不能与 --source cache 同时使用：仅读缓存无法强制刷新"
        )
    if source == "cache" and cache_dir is None:
        raise ValueError("source='cache' 需要 cache_dir（没有缓存目录可读）")
    if not isinstance(portfolio, str) or not portfolio:
        raise ValueError("portfolio 标签必须是非空字符串")
    if benchmark_code is not None and not isinstance(benchmark_code, str):
        raise ValueError("benchmark_code 必须是字符串或 None")
    config = load_permanent_config(
        config_path if config_path is not None else DEFAULT_CONFIG_PATH
    )
    if core_share is not None:
        cs = _finite_real(core_share, "core_share")
        if not (0.0 < cs < 1.0):
            raise ValueError(f"core_share 必须在 (0, 1) 内，收到 {core_share!r}")
        old = float(config.core_share)
        if abs(cs - old) > 1e-12:
            totals = {
                key: (1.0 - cs) if key == "active" else float(value) * cs / old
                for key, value in config.total_targets.items()
            }
            config = replace(config, core_share=cs, total_targets=totals)
    main_initial = _nonneg_real(initial_capital, "initial_capital")
    main_monthly = (
        config.monthly_total
        if monthly_total is None
        else _nonneg_real(monthly_total, "monthly_total")
    )
    fixed_initial = _nonneg_real(FIXED_CAPITAL_INITIAL, "fixed_initial_capital")
    start_ts = _parse_date(start_date, "start_date")
    end_ts = _parse_date(end_date, "end_date")
    if end_ts < start_ts:
        raise ValueError(
            f"回测起止日期非法：start_date {_iso(start_ts)} 晚于 end_date {_iso(end_ts)}"
        )

    # ---- 指数日历 ----
    index_loader = (
        index_fetcher if index_fetcher is not None else _default_index_fetcher
    )
    fetch_start_ts = _index_fetch_start(
        start_ts, source=source, cache_dir=cache_dir, index_code=config.index_code
    )
    fetch_end_ts = _index_fetch_end(
        end_ts, source=source, cache_dir=cache_dir, index_code=config.index_code
    )
    if fetch_end_ts < fetch_start_ts:
        raise ValueError(
            f"指数缓存/数据区间不足：回看起点 {_iso(fetch_start_ts)} 晚于取数终点 "
            f"{_iso(fetch_end_ts)}（指数 {config.index_code}）"
        )
    index_frame = index_loader(
        config.index_code,
        _iso(fetch_start_ts),
        _iso(fetch_end_ts),
        source=source,
        refresh=refresh,
        cache_dir=cache_dir,
    )
    index_calendar = _validate_index_frame(
        index_frame,
        index_code=config.index_code,
        fetch_start_ts=fetch_start_ts,
        fetch_end_ts=fetch_end_ts,
    )
    # 起点边界（回看确认；不允许静默挪后首处理日）
    start_eff = _resolve_start_boundary(
        index_calendar, start_ts, index_code=config.index_code, context="回测起点"
    )
    # 终点必须是实际且被覆盖的指数交易日（不静默缩短）
    if end_ts not in set(index_calendar):
        if end_ts > index_calendar[-1]:
            raise ValueError(
                f"数据尚未覆盖到回测终点 {_iso(end_ts)}（最新指数交易日 "
                f"{_iso(index_calendar[-1])}）；不做静默缩短"
            )
        raise ValueError(
            f"回测结束日 {_iso(end_ts)} 不是指数交易日（必须为实际且被数据覆盖的"
            "指数交易日；不做静默缩短）"
        )
    end_eff = end_ts
    # ETF 取数下界：请求起点本身（若为指数交易日），否则其前一个指数交易日，
    # 以暴露 [requested start, first_processed) 内“指数缺日但 ETF 有行”的缺口。
    if start_eff == start_ts:
        etf_start = start_ts
    else:
        first_pos = index_calendar.index(start_eff)
        etf_start = index_calendar[first_pos - 1] if first_pos > 0 else start_ts

    # ---- ETF（端点归一化为实际指数交易日）+ 基准 ----
    codes = list(config.etf_codes)
    if benchmark_code and benchmark_code not in codes:
        codes.append(benchmark_code)
    etf_loader = etf_fetcher if etf_fetcher is not None else _default_etf_fetcher
    frames: dict[str, pd.DataFrame] = {}
    for code in codes:
        frames[code] = etf_loader(
            code,
            _iso(etf_start),
            _iso(end_eff),
            source=source,
            refresh=refresh,
            cache_dir=cache_dir,
        )
    # 现金收益
    cy_loader = (
        cash_yield_loader
        if cash_yield_loader is not None
        else _default_cash_yield_loader
    )
    cy = cy_loader(cash_yield_path, config.cash_fallback_annual_yield)
    if not isinstance(cy, fund_data.CashYield):
        raise ValueError(
            "现金收益加载器必须返回 fund_data.CashYield 实例"
        )
    branches_result = run_backtest_branches(
        config,
        frames,
        start_date=start_ts,
        end_date=end_ts,
        cash_yield=cy,
        index_frame=index_frame,
        main_initial_capital=main_initial,
        main_monthly_total=main_monthly,
        fixed_initial_capital=fixed_initial,
        benchmark_code=benchmark_code,
    )
    main_branch = branches_result["branches"]["main"]
    fixed_branch = branches_result["branches"]["fixed"]
    # 数据元信息
    etf_meta: dict[str, dict[str, Any]] = {}
    for code in config.etf_codes:
        frame = frames[code]
        dates = _series_dates(frame["date"], f"ETF {code}")
        snapshot_dates: list[str] = []
        if "snapshot_date" in frame.columns:
            parsed_snap = pd.to_datetime(frame["snapshot_date"], errors="coerce")
            snapshot_dates = sorted(
                {_iso(pd.Timestamp(v)) for v in parsed_snap.dropna().tolist()}
            )
        sources_seen: list[str] = []
        if "source" in frame.columns:
            sources_seen = sorted(
                {str(v) for v in frame["source"].dropna().tolist()}
            )
        etf_meta[code] = {
            "rows": int(len(frame)),
            "first_date": _iso(pd.Timestamp(dates.min())),
            "last_date": _iso(pd.Timestamp(dates.max())),
            "snapshot_dates": snapshot_dates,
            "sources": sources_seen,
        }
    data_meta = {
        "index_code": config.index_code,
        "source": source,
        "refresh": bool(refresh),
        "cache_dir": str(cache_dir) if cache_dir is not None else None,
        "index_fetch_start": _iso(fetch_start_ts),
        "index_fetch_end": _iso(fetch_end_ts),
        "start_date": main_branch["start_date"],
        "end_date": main_branch["end_date"],
        "trading_days": main_branch["trading_days"],
        "index_rows": int(len(index_frame)),
        "etf": etf_meta,
    }
    cy_source = main_branch["cash_yield_source"]
    fallback_annual = float(config.cash_fallback_annual_yield)
    effective_cy_path = (
        str(Path(cash_yield_path))
        if cash_yield_path is not None
        else str(fund_data.DEFAULT_CASH_YIELD_PATH)
    )
    missing_dates = list(main_branch["cash_yield_missing_dates"])
    if cy_source == "file":
        cy_note = (
            "使用现金收益文件（对每个处理日精确匹配 annual_yield_on；无缺失）"
        )
    elif missing_dates:
        cy_note = (
            f"fallback：现金收益文件缺少 {len(missing_dates)} 个处理日，整体回退到"
            f"常数年化 {fallback_annual:.4%}（非真实余额宝数据）"
        )
    else:
        cy_note = (
            f"fallback：未提供/未命中现金收益文件，使用保守常数年化 "
            f"{fallback_annual:.4%}（非真实余额宝数据）"
        )
    cash_yield_meta = {
        "source": cy_source,
        "fallback_annual_yield": fallback_annual,
        "path": effective_cy_path,
        "missing_dates": missing_dates,
        "note": cy_note,
    }
    strategy = {
        "name": "permanent_core",
        "core_share": float(config.core_share),
        "active_share": float(config.active_share),
        "total_monthly": float(main_monthly),
        "monthly_total": float(main_monthly),
        "monthly_core": float(main_monthly * config.core_share),
        "monthly_active": float(main_monthly * (1.0 - config.core_share)),
        "fixed_initial_capital": float(fixed_initial),
        "note": (
            "核心月供 = monthly_total × core_share（默认 5000×0.95=4750）；"
            "主动仓月供 250 进入独立现金桶/账本，不进入核心回测。"
        ),
    }
    requested = {
        "start_date": _iso(start_ts),
        "end_date": _iso(end_ts),
        "initial_capital": float(main_initial),
        "monthly_total": float(main_monthly),
        "core_share": float(config.core_share),
        "fixed_initial_capital": float(fixed_initial),
        "benchmark_code": benchmark_code,
        "source": source,
        "refresh": bool(refresh),
    }
    notes = [
        "TWR 公式：r_t = E_t/(E_{t-1}+C_t)-1；C_t=当日开盘外部入金（首日 initial + 当月 contribution）；"
        "E_{t-1}+C_t<=0 的零资本日跳过；TWR=Π(1+r_t)-1；年化=(1+TWR)^(365/区间自然日数)-1。",
        "TWR 最大回撤（TWR 财富曲线，起点 1.0）与账户权益最大回撤分开报告；入金会抬高权益、不改变 TWR。",
        "主分支（定投）只把核心月供（默认 4750/月）记入永久组合核心；5% 主动仓 250/月不混入核心回测。",
        "固定本金分支：initial=100,000、monthly_total=0、is_contribution_day=False（Task 3 裁定）；"
        "仅首日以 initial 投入，后续不因闲置现金主动买入。",
        "510300 买入持有基准使用与各分支相同的外部现金流，入金日开盘买入、可小数份额、零成本、收盘盯市；仅为股票基准，不是可交易策略。",
        "费用沿用 bubble.cost.DEFAULT_PARAMS（最低佣金、卖出含印花税、过户费、滑点，偏保守）；成本从现金扣减。",
        "现金收益：日初对上一处理日收盘现金按 (1+y)^(Δdays/365)-1 计息，首日 rate=0；"
        "逐处理日精确匹配，任一缺失整分支回退常数 fallback 并在报告中标注。",
        "指数 sh000001 为唯一交易日历；四个 ETF 每个指数交易日必须有行；缺行/重复/NaN 硬失败；"
        "停牌（volume<=0/NaN 或 tradestatus=0）可盯市不可成交。",
        "边界/日历：指数取数含起点前约 30 自然日回看（cache 截到缓存最小日）与终点所在自然月末+20 天"
        "（cache 截到缓存最大日；auto 在缓存已覆盖请求日时截到缓存已有范围）；非交易日起点仅在回看覆盖时接受，数据头部缺失/超出终点数据/非交易终点"
        "均硬失败，不静默挪首日或缩短区间；ETF 有行而指数缺该日 → 硬失败点名日期。",
        "月末 = 该月最后一个指数交易日；完整指数日历可正确判定长假前最后交易日（如 2025-01-27）。"
        "回测若 index_frame 只到目标月内且最后一日非自然月末则无法判定月末；实盘 run 通过回看/未来日历"
        "或 unverified_tail 补检处理。",
        "回测为样本内历史模拟，不代表未来收益；不承诺任何年化数字；整手/T+1/涨跌停/费用/停牌均按模拟盘同一内核处理。",
    ]
    report: dict[str, Any] = {
        "schema": BACKTEST_SCHEMA,
        "generated_at": _today_iso(today),
        "portfolio": portfolio,
        "requested": requested,
        "config": config.to_dict(),
        "strategy": strategy,
        "data": data_meta,
        "cash_yield": cash_yield_meta,
        "benchmark": branches_result["benchmark"],
        "branches": {"main": main_branch, "fixed": fixed_branch},
        "notes": notes,
        "outputs": {
            "json": str(json_out) if json_out is not None else None,
            "markdown": str(markdown_out) if markdown_out is not None else None,
        },
    }
    # 严格 JSON 可序列化验证在写文件前完成
    _strict_json_text(report, what="回测报告")
    markdown_text = render_backtest_markdown(report)
    if json_out is not None:
        _atomic_write_text(Path(json_out), _strict_json_text(report, what="回测报告"))
    if markdown_out is not None:
        _atomic_write_text(Path(markdown_out), markdown_text)
    return report


# ------------------------------------------------------------------ 命令行


def _add_root_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--portfolio-root",
        default=str(PERMANENT_ROOT),
        help=f"永久组合账本根目录，默认 {PERMANENT_ROOT}",
    )


def _add_cache_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--source",
        choices=["auto", "cache"],
        default="auto",
        help="数据源：auto（缓存优先、缺失联网）/ cache（严格只读缓存，绝不触网）",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="跳过缓存强制重抓（不能与 --source cache 同用）",
    )
    parser.add_argument(
        "--cache-dir",
        default=str(DEFAULT_CACHE_DIR),
        help=(
            f"缓存根目录，默认 {DEFAULT_CACHE_DIR}；指数读 <cache-dir>/index/，"
            "ETF 读 <cache-dir>/etf_bs/"
        ),
    )
    parser.add_argument(
        "--cash-yield-path",
        default=None,
        help=(
            "现金收益文件（date,annual_yield 或 date,daily_yield）；省略=默认 "
            f"{fund_data.DEFAULT_CASH_YIELD_PATH}（不存在则 1.5%% fallback）"
        ),
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bubble.permanent",
        description=(
            "永久组合核心（95%）：init 建账 / run 每日运行 / status 状态 / "
            "ack-error 确认错误 / backtest 回测+TWR；家庭总览由 household 提供（本模块不提供）"
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="创建永久组合核心账本（核心层初始资金 = 总初始资金×95%%）")
    p_init.add_argument("--portfolio", required=True, help="账本 ID（字母/数字开头，1~64 字符）")
    p_init.add_argument("--start-date", required=True, help="账本起点（YYYYMMDD 或 YYYY-MM-DD；可非交易日）")
    p_init.add_argument(
        "--initial-capital",
        type=float,
        default=0.0,
        help="核心层初始资金（默认 0；核心层 100%% 入核心，种子化 state.cash）",
    )
    p_init.add_argument(
        "--config",
        default=None,
        help=f"总口径配置 JSON；省略=默认 {DEFAULT_CONFIG_PATH}",
    )
    p_init.add_argument("--today", default=None, help="建账日期（默认本机今天；测试用）")
    _add_root_argument(p_init)

    p_run = sub.add_parser("run", help="把账本推进到目标指数交易日（幂等+补跑；失败返回 2 且不推进）")
    p_run.add_argument("--portfolio", required=True, help="账本 ID")
    p_run.add_argument(
        "--date",
        default=None,
        help="显式目标交易日（YYYYMMDD/YYYY-MM-DD，必须是指数交易日且在覆盖内）；省略=今天/最新指数交易日",
    )
    p_run.add_argument("--today", default=None, help="请求日（默认本机今天；测试/回放用）")
    _add_cache_arguments(p_run)
    _add_root_argument(p_run)

    p_status = sub.add_parser("status", help="只读查看核心资产、权重/边界、现金收益来源、错误")
    p_status.add_argument("--portfolio", required=True, help="账本 ID")
    _add_root_argument(p_status)

    p_ack = sub.add_parser("ack-error", help="确认全部未处理错误事件（追加 error_ack；幂等）")
    p_ack.add_argument("--portfolio", required=True, help="账本 ID")
    p_ack.add_argument("--today", default=None, help="确认日期（默认本机今天）")
    _add_root_argument(p_ack)

    p_bt = sub.add_parser(
        "backtest", help="内存回测（主分支定投 + 固定本金分支 + 510300 基准 + TWR）"
    )
    p_bt.add_argument("--portfolio", default="backtest", help="报告标签（不写账本；默认 backtest）")
    p_bt.add_argument("--start", default=None, help=f"回测起始日；默认 {DEFAULT_BACKTEST_START}")
    p_bt.add_argument("--end", default=None, help=f"回测结束日；默认 {DEFAULT_BACKTEST_END}")
    p_bt.add_argument("--initial-capital", type=float, default=0.0, help="主分支初始资金（默认 0）")
    p_bt.add_argument(
        "--monthly-total",
        type=float,
        default=None,
        help="主分支月供总额（默认 config.monthly_total=5000；核心得 ×core_share=4750）",
    )
    p_bt.add_argument("--core-share", type=float, default=None, help="覆盖核心占比（默认 0.95；会按比例缩放核心权重）")
    p_bt.add_argument("--config", default=None, help=f"总口径配置 JSON；省略=默认 {DEFAULT_CONFIG_PATH}")
    p_bt.add_argument("--json-out", default=None, help="报告 JSON 输出路径（可选；父目录自动创建）")
    p_bt.add_argument("--markdown-out", default=None, help="报告 Markdown 输出路径（可选）")
    p_bt.add_argument(
        "--benchmark-code",
        default=BENCHMARK_CODE,
        help=f"买入持有基准 ETF 代码，默认 {BENCHMARK_CODE}；传空字符串关闭",
    )
    p_bt.add_argument("--today", default=None, help="报告生成日期（默认本机今天；测试用）")
    p_bt.add_argument("--portfolio-root", default=None, help=argparse.SUPPRESS)
    _add_cache_arguments(p_bt)
    return parser


def _print_tail_note(result: Mapping[str, Any]) -> None:
    if result.get("replayed_tail_month_end"):
        print(
            f"月末补检：已确认上轮未验证尾部 {result.get('from_date')} 为月末，"
            "补记 month_end_check/越界计数/触发（若有 pending，于本次首个交易日开盘执行）"
        )
    tail = result.get("unverified_tail")
    if isinstance(tail, Mapping) and tail.get("date"):
        print(
            f"月末待确认：{tail['date']} 为当前数据最后一个指数交易日且非自然月末；"
            "该日月末检查/越界计数待下次 run 取得后续日历后补检"
            "（unverified_tail；不是错误）"
        )


def _print_run_summary(portfolio_id: str, result: Mapping[str, Any]) -> None:
    if result.get("noop"):
        print(
            f"账本 {portfolio_id} 已运行至 {result.get('last_run_date') or '无'}，无操作"
        )
        _print_tail_note(result)
        return
    dates = result["dates"]
    print(
        f"永久组合核心 {portfolio_id} 运行完成：{dates[0]} ~ {dates[-1]}"
        f"（{len(dates)} 个交易日；累计 {result['trading_days']}）"
    )
    print(
        f"权益：{_fmt_money(result['equity'])}；现金：{_fmt_money(result['cash'])}；"
        f"本次投入：{_fmt_money(result['contributions'])}；"
        f"连续越界月数：{result['months_outside_band']}"
    )
    print(
        f"成交：{len(result['trades'])} 笔；委托：{len(result['orders'])} 笔；"
        f"事件：{result['events_count']} 条"
    )
    print(
        f"现金收益来源：{result['cash_yield_source']}（fallback 年化 "
        f"{_fmt_pct(result['cash_yield_fallback_annual_yield'], 4)}）"
    )
    pending = result.get("pending_orders") or []
    if pending:
        print(
            f"待次一交易日开盘撮合：{pending[0].get('intent')}（order_date "
            f"{pending[0].get('order_date')}）"
        )
    _print_tail_note(result)
    if result.get("unhandled_errors"):
        print(
            f"提示：仍有 {result['unhandled_errors']} 条未处理错误事件（排查后执行 ack-error）"
        )


def _print_status(info: Mapping[str, Any]) -> None:
    print(
        f"永久组合核心 {info['portfolio_id']}：起点 {info['start_date']}；"
        f"上次运行 {info['last_run_date'] or '无'}；已运行 {info['trading_days']} 个交易日"
    )
    cy = info["cash_yield"]
    print(
        f"现金收益来源：{cy['overall_source'] or '无（尚未运行）'}"
        f"（最近一次运行 {cy['last_run_source'] or '无'}；fallback 年化 "
        f"{_fmt_pct(cy['fallback_annual_yield'], 4)}；文件 {cy['path'] or '未使用'}）"
    )
    state = info["state"]
    print(
        f"当前状态：现金 {_fmt_money(state['cash'])}；"
        f"待撮合再平衡 {state['pending_orders'] or '无'}；"
        f"连续越界月数 {state['months_outside_band']}"
    )
    last = info.get("last_equity")
    if last is None:
        print("最新权益：尚无净值记录")
    else:
        print(
            f"最新权益：{last['date']} 权益 {_fmt_money(last['equity'])}"
            f"（现金 {_fmt_money(last['cash'])}，股票 {_fmt_money(last['stock_value'])}，"
            f"债 {_fmt_money(last['bond_value'])}，金 {_fmt_money(last['gold_value'])}）"
        )
        metrics = info["metrics"]
        print(
            f"TWR：{_fmt_pct(metrics['twr'])}；TWR 年化：{_fmt_pct(metrics['annualized_twr'])}；"
            f"TWR 最大回撤：{_fmt_pct(metrics['twr_max_drawdown'])}；"
            f"权益最大回撤：{_fmt_pct(metrics['equity_max_drawdown'])}；"
            f"累计投入：{_fmt_money(metrics['total_contributions'])}；费用：{_fmt_money(metrics['total_costs'])}"
        )
        weights = info["weights"]
        targets = info["targets"]
        print(
            "核心内部权重（实际/目标）："
            f"股票 {_fmt_pct(weights['stock'])}/{_fmt_pct(targets['core_broad']['stock'])}；"
            f"债 {_fmt_pct(weights['bond'])}/{_fmt_pct(targets['core_broad']['bond'])}；"
            f"金 {_fmt_pct(weights['gold'])}/{_fmt_pct(targets['core_broad']['gold'])}；"
            f"现金 {_fmt_pct(weights['cash'])}/{_fmt_pct(targets['core_broad']['cash'])}"
        )
        equiv = targets.get("overall_equivalent") or {}
        print(
            "总口径换算（核心实际×core_share，辅助）："
            f"股票 {_fmt_pct(equiv.get('stock'))}；债 {_fmt_pct(equiv.get('bond'))}；"
            f"金 {_fmt_pct(equiv.get('gold'))}；现金 {_fmt_pct(equiv.get('cash'))}；"
            f"主动仓 {_fmt_pct(targets['active_share'])}（独立账户）"
        )
        for item in info["holdings"]:
            print(
                f"  - {item['code']}（{item['asset_class']}）：{item['shares']} 份 × "
                f"{item['close_qfq'] if item['close_qfq'] is not None else 'n/a'} = "
                f"{_fmt_money(item['market_value'])}（权重 {_fmt_pct(item['weight'])}）"
            )
    boundaries = info["boundaries"]
    verdict = "越界" if boundaries["outside"] else "正常"
    print(
        f"边界：{_fmt_pct(boundaries['band_low'], 0)}–{_fmt_pct(boundaries['band_high'], 0)}；"
        f"当前 {verdict}；连续越界月数 {boundaries['months_outside_band']}；"
        f"最近月末检查 {(boundaries['last_check'] or {}).get('date', '无')}"
    )
    if boundaries["breaches"]:
        print(
            "  越界宽类："
            + "；".join(
                f"{b['asset_class']} {_fmt_pct(b['weight'])}（{b['kind']}）"
                for b in boundaries["breaches"]
            )
        )
    tail = (info.get("portfolio") or {}).get("unverified_tail")
    if isinstance(tail, Mapping) and tail.get("date"):
        print(
            f"未验证尾部：{tail['date']}（当前数据止于该指数交易日且非自然月末；"
            "月末检查/越界计数待下次 run 确认后补检；不是错误）"
        )
    recent_run = info.get("recent_run")
    if recent_run:
        print(
            f"最近运行：{recent_run['from_date'] or '首跑'} -> {recent_run['to_date']}"
            f"（{recent_run['days']} 日；现金收益 {recent_run['cash_yield_source']}）"
        )
    recent_contrib = info.get("recent_contribution")
    if recent_contrib:
        print(
            f"最近贡献：{recent_contrib['date']} {_fmt_money(recent_contrib['amount'])} 元"
        )
    unhandled = info.get("unhandled_errors", [])
    if unhandled:
        print(f"未处理错误事件：{len(unhandled)} 条（排查后执行 ack-error 确认）")
        for event in unhandled[-5:]:
            print(f"  - {event.get('date', '?')}：{event.get('message', '')}")
    else:
        print("未处理错误事件：无")


def run(argv: Sequence[str] | None = None) -> int:
    """CLI 入口：成功返回 0；参数/数据/账本错误打印 ``错误：...`` 到 stderr 返回 2。"""
    args = build_parser().parse_args(argv)
    try:
        if args.command == "init":
            result = init_portfolio(
                Path(args.portfolio_root),
                args.portfolio,
                start_date=args.start_date,
                config_path=args.config,
                initial_capital=args.initial_capital,
                today=args.today,
            )
            config = result["config"]
            core_share = float(config["core_share"])
            monthly_total = float(config["monthly_total"])
            print(f"永久组合核心账本已创建：{result['portfolio_id']}")
            print(f"账本目录：{result['portfolio_dir']}")
            print(
                f"起点：{result['start_date']}；核心层初始资金：{result['initial_capital']:.2f}"
                "（核心层口径 = 总初始资金 × core_share；核心层 100% 入核心，不再乘 95%）"
            )
            print(
                f"配置快照：core_share={core_share}；月供总额 {_fmt_money(monthly_total)} "
                f"→ 核心月供 {_fmt_money(monthly_total * core_share)}；主动仓月供 "
                f"{_fmt_money(monthly_total * (1.0 - core_share))}（不进入核心账本）"
            )
            return 0

        if args.command == "run":
            result = run_portfolio(
                Path(args.portfolio_root),
                args.portfolio,
                date=args.date,
                source=args.source,
                refresh=args.refresh,
                cache_dir=Path(args.cache_dir) if args.cache_dir else None,
                cash_yield_path=Path(args.cash_yield_path) if args.cash_yield_path else None,
                today=args.today,
            )
            _print_run_summary(args.portfolio, result)
            return 0

        if args.command == "status":
            info = status_portfolio(Path(args.portfolio_root), args.portfolio)
            _print_status(info)
            return 0

        if args.command == "ack-error":
            ack = ack_portfolio_error(
                Path(args.portfolio_root), args.portfolio, today=args.today
            )
            if ack["acked"] > 0:
                print(
                    f"已确认 {ack['acked']} 条未处理错误事件（账本 {ack['portfolio_id']}，"
                    f"确认日期 {ack['date']}）"
                )
            else:
                print(
                    f"账本 {ack['portfolio_id']} 没有未处理错误事件，无需确认"
                )
            return 0

        if args.command == "backtest":
            report = run_backtest(
                portfolio=args.portfolio,
                start_date=args.start or DEFAULT_BACKTEST_START,
                end_date=args.end or DEFAULT_BACKTEST_END,
                initial_capital=args.initial_capital,
                monthly_total=args.monthly_total,
                core_share=args.core_share,
                config_path=args.config,
                source=args.source,
                refresh=args.refresh,
                cache_dir=Path(args.cache_dir) if args.cache_dir else None,
                cash_yield_path=Path(args.cash_yield_path) if args.cash_yield_path else None,
                json_out=args.json_out,
                markdown_out=args.markdown_out,
                benchmark_code=(args.benchmark_code or None),
                today=args.today,
            )
            main = report["branches"]["main"]
            fixed = report["branches"]["fixed"]
            data = report["data"]
            print(
                f"永久组合核心回测完成：{report['portfolio']}；区间 {data['start_date']} ~ "
                f"{data['end_date']}（{data['trading_days']} 个指数交易日）"
            )
            print(
                f"主分支（定投：初始 {_fmt_money(main['initial_capital'])} + 月供总额 "
                f"{_fmt_money(main['monthly_total'])} → 核心月供 {_fmt_money(main['monthly_core'])}）："
                f"累计投入 {_fmt_money(main['total_contributions'])}；期末权益 "
                f"{_fmt_money(main['ending_equity'])}；TWR {_fmt_pct(main['twr'])}；"
                f"TWR 年化 {_fmt_pct(main['annualized_twr'])}；TWR 最大回撤 "
                f"{_fmt_pct(main['twr_max_drawdown'])}；权益最大回撤 "
                f"{_fmt_pct(main['equity_max_drawdown'])}；费用 {_fmt_money(main['total_costs'])}"
            )
            print(
                f"固定本金分支（初始 {_fmt_money(fixed['initial_capital'])}，月供 0）："
                f"累计投入 {_fmt_money(fixed['total_contributions'])}；期末权益 "
                f"{_fmt_money(fixed['ending_equity'])}；TWR {_fmt_pct(fixed['twr'])}；"
                f"TWR 年化 {_fmt_pct(fixed['annualized_twr'])}；TWR 最大回撤 "
                f"{_fmt_pct(fixed['twr_max_drawdown'])}；权益最大回撤 "
                f"{_fmt_pct(fixed['equity_max_drawdown'])}；费用 {_fmt_money(fixed['total_costs'])}"
            )
            for label, branch in (("主分支", main), ("固定本金分支", fixed)):
                bench = branch.get("benchmark")
                if bench:
                    print(
                        f"510300 买入持有基准（{label}同现金流）：TWR {_fmt_pct(bench['twr'])}；"
                        f"TWR 年化 {_fmt_pct(bench['annualized_twr'])}；TWR 最大回撤 "
                        f"{_fmt_pct(bench['twr_max_drawdown'])}"
                    )
            cy = report["cash_yield"]
            print(
                f"现金收益来源：{cy['source']}（fallback 年化 "
                f"{_fmt_pct(cy['fallback_annual_yield'], 4)}）；{cy['note']}"
            )
            outputs = report["outputs"]
            if outputs["json"]:
                print(f"JSON 输出：{outputs['json']}")
            if outputs["markdown"]:
                print(f"Markdown 输出：{outputs['markdown']}")
            return 0

        raise ValueError(f"未知子命令：{args.command}")  # pragma: no cover
    except (ValueError, OSError, TypeError, KeyError, pd.errors.ParserError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


def main(argv: Sequence[str] | None = None) -> int:
    return run(argv)


__all__ += [
    "PORTFOLIO_JSON",
    "STATE_JSON",
    "EQUITY_CSV",
    "TRADES_CSV",
    "ORDERS_CSV",
    "CASHFLOWS_CSV",
    "EVENTS_JSONL",
    "LOCK_FILE",
    "LEDGER_FILES",
    "LEDGER_EQUITY_COLUMNS",
    "PORTFOLIO_SCHEMA",
    "BACKTEST_SCHEMA",
    "DEFAULT_CACHE_DIR",
    "MAX_CATCH_UP_DAYS",
    "FIXED_CAPITAL_INITIAL",
    "DEFAULT_BACKTEST_START",
    "DEFAULT_BACKTEST_END",
    "BENCHMARK_CODE",
    "STRESS_YEARS",
    "init_portfolio",
    "run_portfolio",
    "status_portfolio",
    "ack_portfolio_error",
    "unhandled_error_events",
    "compute_twr_metrics",
    "run_permanent_backtest",
    "run_backtest_branches",
    "run_backtest",
    "render_backtest_markdown",
    "build_parser",
    "run",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
