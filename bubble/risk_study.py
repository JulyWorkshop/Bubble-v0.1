"""黑天鹅风控规则验证 harness：510300 ETF 暴露的 ``buy_hold`` / ``risk_overlay`` / ``clear_only`` 对照。

本模块是 **验证 harness**，不是生产 paper 账本（设计 §9.7）。它消费 ``bubble.risk`` 的
阈值/指标/状态机，只在纯内存的合成/真实日线帧上模拟 510300 的仓位 overlay；除 CLI 取数
与 JSON 输出外不做文件 IO。测试全部离线；真实取数只发生在 :func:`main`（``--source auto``）。

口径（与设计 §9.7、Task 7 brief、research-risk §3(c) 对齐；歧义处为本模块默认裁定）
------------------------------------------------------------------------------
- **标的与区间**：``index``（sh000001 指数，至少 ``date, market_close``）是唯一交易日历；
  ``breadth`` 必须覆盖 index 的每个交易日；``etf``（510300 前复权）必须在研究窗口的每个
  指数交易日都有一行（缺行 ``ValueError``）。研究窗口 = ``[start_date, end_date]`` 内的
  指数交易日；``start_date`` 之前、``end_date`` 之前的行可用于预热（真实数据 2014-01 起，
  2015-01-05 起算时已满 60 行预热）。边界允许与 ``bubble.data.validate_coverage`` 相同的
  7 个自然日容差（节假日/周末）；窗口内缺行、NaN、非法值一律硬失败，不静默跳过。
- **状态**：对 index 全量帧调用 ``compute_risk_frame``，再从 ``None`` 起逐行
  ``advance_risk_state`` 得到每个交易日的收盘后 ``risk_state``（不是 ``raw_level``）。
  ``risk_state`` 为 ``normal/insufficient/reduce/clear`` 四态之一。
- **暴露映射**：``normal`` 与 ``insufficient`` → 100%；``reduce`` → ``1 - config.reduce_fraction``
  （默认 0.5，即 50%）；``clear`` → 0% 暴露。``insufficient``（预热）按 100% 暴露处理、不产生
  信号，并计入 ``insufficient_days``。注意：``reduce`` 用权重口径（50% 权益），**不是**
  paper 账本的“进入时固定股数目标”；两者只共用触发/状态函数（research-risk §3(c) 注意事项）。
- **时序（无未来函数）**：t 日收盘得到 ``risk_state``；若目标暴露相对“当前已就位暴露档位”发生
  变化（或上次调仓因停牌/涨跌停/现金不足未完成），在 t+1 日开盘按 t+1 日开盘价调仓。首次
  建仓在研究首日开盘进行（目标暴露取首日前一指数交易日收盘状态；无前一日数据则按 normal）。
  研究最后一天收盘的信号不会被执行（没有下一个开盘）。研究窗口的日度收益只使用当日及之前数据。
- **调仓规则**：目标股数 = ``floor(target_exposure * equity_open / (open * 100)) * 100``，
  ``equity_open = cash + shares * open``；买入取 ``min(target_shares - shares, 最大可负担整手)``
  （含全部成本后现金不为负）；卖出取 ``shares - target_shares``（整手）。仅在目标暴露档位
  变化时调仓（失败重试除外）；**状态持续期间不做漂移再平衡**（reduce 期间实际暴露随行情漂移，
  ``actual_exposure`` 每日如实记录，``target_exposure`` 为当日开盘目标档位）。恢复 normal 时
  次一交易日开盘买回至 100% 目标（受成本/整手/现金约束，可能略低于 100%）。
- **起始状态（连续策略口径）**：对截至 ``end_date`` 的指数序列（含 start 之前预热）从
  ``None`` 起逐行推进状态机；研究首日开盘暴露 = start 前最后一个指数交易日收盘状态的映射
  （无前一日数据视为 normal）。真实数据 **2014-12-31 收盘为 ``clear``**（2014-12-22
  ``limit_down_ratio`` 触发、之后 raw reduce 维持 clear），故 ``reduce_clear`` / ``clear_only``
  **2015-01-05 以 0% 暴露起步、无初始买入**，直到恢复 normal 后（2015-01-14）次一交易日
  2015-01-15 开盘才买回；首条 episode ``entry_date=2015-01-05``、
  ``continuing_from_prior_data=True``。数据若从 start 才开始，则预热期 insufficient 按 100%
  暴露处理。报告必须披露该起始状态对 2015 年对比的影响。
- **约束**：整手 100 份；T+1（仅 ``buy_date < exec_date`` 的批次可卖；本设计买入与卖出都在
  开盘、且卖出信号来自前一收盘，结构上满足）；停牌（``volume`` NaN 或 ``<=0``，或
  ``tradestatus == 0``）不成交；涨跌停沿用 ``engine.LIMIT_THRESHOLDS['main'] = 9.7%``：
  买入可成交 ⇔ ``open < prev_close*(1+9.7%)``，卖出可成交 ⇔ ``open > prev_close*(1-9.7%)``。
  未成交委托记 ``status="expired"``（``block_reason`` 为 ``suspended`` / ``limit_up`` /
  ``limit_down`` / ``t_plus_one``），不伪造成交、不扣成本；**状态持续（或目标档位未达成）时
  次日按新的开盘权益重新计算目标并重试**；未成交卖单不假设回款。若状态先恢复 normal 而原
  卖单被拦，则按状态机恢复、不再强制卖。买单（初始建仓/恢复买回）被拦时次日继续尝试，
  除非目标档位改变。
- **成本/现金**：成交成本用 ``bubble.cost.DEFAULT_PARAMS``（含 ETF 卖出印花税，保守）与
  ``trade_cost``；无现金利息（现金收益 0）；无外部现金流。``NAV = equity / initial_capital``，
  因此账户权益回撤 = TWR 回撤；市场暴露回撤由 ``buy_hold`` 模式的 ``max_drawdown`` 对照。
- **``clear_only``**：状态机与 ``reduce_clear`` 完全相同（同一触发/状态函数），但 ``reduce``
  状态不改变暴露（目标仍 100%）；只有 ``clear`` 清仓。``episodes``/触发/漏触发等“可行动”
  统计只认 clear；``reduce_days`` 仍为状态天数（信息性），``exposure_reduce_days`` 为实际
  降暴露天数（clear_only 恒为 0）。
- **``buy_hold``**：研究首日开盘满仓买入 510300 并持有，不因行情再平衡；若首日停牌/涨停，
  次日开盘重试初始买入（只是完成初始建仓，不是再平衡）。无风险状态列；回撤/交易/成本与
  overlay 用同一价格、同一成本、同一约束。
- **episodes（可行动风险进入）**：``reduce_clear`` 记录进入 reduce（从 normal/insufficient）
  与进入 clear（从 normal/insufficient/reduce，reduce→clear 升级算新 episode）；
  ``clear_only`` 只记录进入 clear。episode 字段含进入日、结束日/原因（``recovered`` /
  ``escalated_to_clear`` / ``end_of_data``）、停留天数、触发原因与触发时指标、fwd5/fwd20/
  fwd60 的指数与 ETF 收盘收益、fwd20/fwd60 前向最大回撤、误触发/无实质压力/有效触发标记、
  whipsaw 标记。研究首日已处于风险态时也记一条 episode，``continuing_from_prior_data=True``
  表示状态在首日前已存在。
- **误触发/漏触发（预注册口径，research-risk §3(c)）**：
  - ``false_trigger_20d`` = ``fwd_20d_index > 0``（“20 日后指数更高”型误触发）；
  - ``no_stress_20d`` = fwd20 窗口内 ETF 最大回撤 ``> -5%``（无实质压力）；
  - ``effective_trigger_20d`` = ``fwd_20d_index < 0``（“有效触发”）；前向数据不足 → ``None``；
  - ``whipsaw`` = 某次可行动 episode 恢复 normal（首个 normal 交易日）后 **60 个交易日内**
    再次进入可行动风险状态；但 ``prev_state`` 已是本模式可行动风险态
    （reduce_clear: reduce/clear；clear_only: clear）的进入视为同一风险段内的升级/延续，
    **不重复计**（reduce_clear 的 reduce→clear 升级不计；clear_only 下 reduce 不是可行动态，
    故 reduce→clear 的 clear 进入仍可计一次）；
  - **漏触发（两种口径都报告，均按谷值日期归年、``buy_hold`` 不做漏触发判定=0）**：
    (a) ATH 周期口径（``major_drawdown_episodes`` / ``missed_drawdown_count`` /
    ``missed_drawdowns``）：510300 收盘价“滚动峰值 → 随后谷值”回撤 ``<= -15%`` 的区间
    （仅在新高后开启新周期；长期水下周期内的次级下跌可能不计入）；(b) 局部峰→谷摆动口径
    （``swing_drawdown_episodes`` / ``swing_drawdowns`` / ``missed_swing_drawdown_count`` /
    ``missed_swing_drawdowns``）：15% 反转确认 ZigZag（候选峰下跌≥15% 进入下跌段、候选谷
    反弹≥15% 确认谷，数据末未完成下跌段也记录），覆盖 2018/2022/2023-24 等水下周期内的
    局部下跌。区间 = 峰日..谷日（含端点）；区间内无任何可行动风险状态（reduce_clear:
    reduce/clear；clear_only: clear）→ 漏触发。不得仅凭 ATH 口径宣称“无 ≥15% 回撤漏触发”。
- **指标**：全期 + 全部自然年（``by_year``，字符串键）+ ``STUDY_YEARS`` 提示；含总收益、
  年化（252 交易日/年，分年同样按该年交易日数年化）、最大回撤（含峰/谷/恢复日）、样本波动
  （ddof=1 × sqrt(252)）、Calmar、平均/最小/最大实际暴露、成本明细、触发/状态天数、episode
  计数、whipsaw、误触发/两种口径漏触发计数等；**部分年（如 2025 仅 57 个交易日）的年化会
  按 252 放大，不代表完整年度收益，报告须注明**。所有 ``metrics`` / ``trades`` / ``episodes`` 与
  :func:`result_to_dict` 输出均为 JSON 可序列化（无 NaN/inf，缺失为 ``None``；日期为 ISO 串）。
- **收益归属**：只有建立仓位后的行情变化计入；成本计入 ``equity``/``NAV``/``total_cost``；
  forward 收益/回撤仅用于事后评估（用 entry 之后的数据），不参与任何交易决策。

概念/口径借鉴（独立实现，未复制源码；见 ``docs/superpowers/plans/phase3-briefs/github-research-risk.md``）：
``quantstats`` 的回撤/波动/Calmar 指标命名与 DD 序列口径；``pysystemtrade`` 风险 overlay 的
“多度量取最保守/档位缩放”思想（本模块只是固定 100/50/0 两档）；``freqtrade`` 的保护层语义
（失败重试、只锁风险）。实际公式与状态迁移均按设计文档自写。

CLI 示例::

    python -m bubble.risk_study --start 20150105 --end 20250331 \\
        --risk-config config/risk_rules.json --json-out output/risk_study.json --source auto

``--source cache`` 严格只读现有缓存（不触网）：指数 ``<index-cache-dir>/index/sh000001.csv``
（``sources`` 口径）、ETF ``<etf-cache-dir>/sh510300.csv``（``fund_data`` 口径）、广度
``--breadth``（默认 ``data/derived/breadth.csv``）。``--warmup-start`` 默认取 start 前一年的
1 月 1 日（如 2015-01-05 → 2014-01-01），用于给状态机预热。
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import math
import statistics
import sys
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from . import data as data_mod
from . import fund_data, sources
from .cost import DEFAULT_PARAMS, trade_cost
from .engine import LIMIT_THRESHOLDS
from .risk import (
    RiskConfig,
    advance_risk_state,
    compute_risk_frame,
    load_risk_config,
    risk_config_to_dict,
)

__all__ = [
    "PROJECT_ROOT",
    "STUDY_YEARS",
    "OVERLAY_MODES",
    "STUDY_MODES",
    "DEFAULT_INITIAL_CAPITAL",
    "DEFAULT_BREADTH_PATH",
    "DEFAULT_INDEX_CACHE_DIR",
    "DEFAULT_ETF_CACHE_DIR",
    "WHIPSAW_WINDOW_DAYS",
    "MISSED_DRAWDOWN_THRESHOLD",
    "NO_STRESS_DRAWDOWN_THRESHOLD",
    "TRIGGER_REASON_KEYS",
    "OVERLAY_DAILY_COLUMNS",
    "BUY_HOLD_DAILY_COLUMNS",
    "RiskOverlayResult",
    "run_risk_overlay",
    "run_buy_hold",
    "compare_risk_study",
    "result_to_dict",
    "format_summary",
    "main",
]

PROJECT_ROOT = Path(__file__).resolve().parent.parent

#: 设计 §9.7 指定的压力年（报告必须覆盖；实际数据缺某年时只作为“应覆盖”清单）。
STUDY_YEARS: tuple[int, ...] = (2015, 2016, 2018, 2022)
#: 需要 risk 状态的 overlay 模式。
OVERLAY_MODES: tuple[str, ...] = ("reduce_clear", "clear_only")
#: compare 支持的全部模式。
STUDY_MODES: tuple[str, ...] = ("buy_hold", "reduce_clear", "clear_only")

DEFAULT_INITIAL_CAPITAL = 100_000.0
DEFAULT_BREADTH_PATH = PROJECT_ROOT / "data" / "derived" / "breadth.csv"
# sources.py 的缓存根（其下 index/sh000001.csv）；fund_data.py 的 ETF 缓存目录（其下 sh510300.csv）
DEFAULT_INDEX_CACHE_DIR = PROJECT_ROOT / "data" / "cache"
DEFAULT_ETF_CACHE_DIR = fund_data.DEFAULT_ETF_CACHE_DIR

WHIPSAW_WINDOW_DAYS = 60
MISSED_DRAWDOWN_THRESHOLD = -0.15
NO_STRESS_DRAWDOWN_THRESHOLD = -0.05
FWD_HORIZONS: tuple[int, ...] = (5, 20, 60)
TRIGGER_REASON_KEYS: tuple[str, ...] = (
    "ret_1d",
    "ret_5d",
    "drawdown_60d",
    "limit_down_count",
    "limit_down_ratio",
    "vol_20d_ann",
)
_COST_KEYS: tuple[str, ...] = (
    "commission",
    "stamp_duty",
    "transfer_fee",
    "slippage",
    "total",
)
_LOT_SIZE = 100
_COVERAGE_TOLERANCE_DAYS = 7  # 与 bubble.data.validate_coverage / sources.py 一致
_RISK_FIXED_WARMUP = 60  # 与 bubble.risk 的有效预热公式一致：max(warmup_days, 60, 21, 6, ma_window)
_RISK_FIXED_WINDOWS = (21, 6)
_OVERLAY_ACTIONABLE = {"reduce_clear": frozenset({"reduce", "clear"}), "clear_only": frozenset({"clear"})}

OVERLAY_DAILY_COLUMNS: tuple[str, ...] = (
    "date",
    "market_close",
    "etf_open",
    "etf_close",
    "etf_prev_close",
    "risk_state",
    "raw_level",
    "trigger_reasons",
    "exposure_state",
    "target_exposure",
    "actual_exposure",
    "shares",
    "cash",
    "equity",
    "nav",
    "daily_return",
    "drawdown",
    "order_side",
    "order_status",
    "order_reason",
    "order_intended_shares",
    "order_shares",
)
BUY_HOLD_DAILY_COLUMNS: tuple[str, ...] = (
    "date",
    "etf_open",
    "etf_close",
    "etf_prev_close",
    "exposure_state",
    "target_exposure",
    "actual_exposure",
    "shares",
    "cash",
    "equity",
    "nav",
    "daily_return",
    "drawdown",
    "order_side",
    "order_status",
    "order_reason",
    "order_intended_shares",
    "order_shares",
)

_NOTES: tuple[str, ...] = (
    "信号在 t 日收盘判定，次一交易日开盘按开盘价成交；交易决策不使用 t 之后的数据。",
    "normal/insufficient=100% 暴露，reduce=1-config.reduce_fraction（默认 50%），clear=0%；仅在目标暴露档位变化（含失败重试）时调仓，状态持续期间不做漂移再平衡，actual_exposure 每日如实记录。",
    "insufficient 按 100% 暴露处理并计入 insufficient_days；clear_only 的状态序列与 reduce_clear 相同，但 reduce 不改变暴露（episodes/触发/漏触发只认 clear）。",
    "起始状态口径（连续策略）：对截至 end 的指数序列（含 start 之前预热）从 None 起逐行推进状态机；研究首日开盘暴露 = start 前最后一个指数交易日收盘状态（无前一日数据视为 normal）。真实数据 2014-12-31 收盘为 clear，故 2015-01-05 以 0% 起步（首条 episode continuing_from_prior_data=true），待恢复 normal 后次一交易日开盘才买回；数据若从 start 才开始，则预热期 insufficient 按 100% 暴露处理。报告必须披露该起始状态。",
    "无外部现金流、无现金利息；NAV=equity/initial_capital，账户权益回撤=TWR 回撤；市场暴露回撤对照 buy_hold 模式。",
    "整手 100 份；成本 DEFAULT_PARAMS（含 ETF 卖出印花税，保守）；T+1、停牌、涨跌停（主板 9.7%）约束；未成交记 expired 且不扣成本/不记成交，目标档位未达成时次日按新开盘权益重算目标再试。",
    "episodes 只记录可行动风险状态进入（reduce_clear: reduce/clear；clear_only: clear）；duration_days 为该档位停留天数；exit_reason 为 recovered/escalated_to_clear/end_of_data；trigger_reasons 按 entry_raw_level 归桶（正常进入时 entry_raw_level==level；continuing 且 raw 为 reduce/clear 才计入对应桶，raw normal/insufficient 不计入）。",
    "fwd5/20/60 为 entry 收盘起 5/20/60 个交易日后的 sh000001 与 510300 收盘收益；fwd*_max_drawdown 为窗口内（含 entry）峰值到谷值的最大回撤；false_trigger_20d=fwd20 指数>0；no_stress_20d=fwd20 ETF 最大回撤>-5%；effective_trigger_20d=fwd20 指数<0；数据末端不足时为 null。",
    "whipsaw=某次可行动 episode 恢复 normal 后 60 个交易日内再次进入可行动风险状态；但 prev_state 已是本模式可行动风险态（reduce_clear: reduce/clear；clear_only: clear）的进入视为同一风险段内的升级/延续，不重复计（reduce_clear 的 reduce→clear 升级不计；clear_only 下 reduce 不是可行动态，故 reduce→clear 的 clear 进入可计一次）。",
    "漏触发有两种口径，均判定峰→谷区间（含端点）内是否出现可行动风险状态（reduce_clear: reduce/clear；clear_only: clear），按谷值日期归年，buy_hold 不做漏触发判定（0）：(a) major_drawdown_episodes/missed_drawdown_count/missed_drawdowns = ATH 周期口径：510300 收盘滚动峰值→随后谷值、回撤<=-15%，仅在新高后开启新周期，长期水下周期内的次级下跌（如 2018/2022/2023-24）可能不计入；(b) swing_drawdown_episodes/swing_drawdowns/missed_swing_drawdown_count/missed_swing_drawdowns = 局部峰→谷摆动口径：15% 反转确认 ZigZag（从候选峰下跌>=15% 进入下跌段、从候选谷反弹>=15% 确认谷，数据末未完成下跌段也记录），覆盖水下周期内的局部峰。报告两者并说明覆盖差异，不得仅凭 ATH 口径宣称“无 >=15% 回撤漏触发”。",
    "分年指标以该年首个交易日的期初 NAV（上年末）为基准；年化按 252 交易日/年（分年按该年交易日数）；总成本按成交日归年；forward 评估使用 entry 之后的数据（仅评估，不参与交易）。部分年（如 2015-2025 区间中的 2025，仅 57 个交易日）的年化会按 252 放大，不代表完整年度收益，报告须注明。",
)


# --------------------------------------------------------------------------- 小工具


def _finish(value: Any) -> Any:
    """把值规整为 JSON 友好的纯 Python 类型；NaN/inf → None。"""
    if value is None:
        return None
    if isinstance(value, dict):
        return {str(key): _finish(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finish(item) for item in value]
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, (pd.Timestamp, _dt.datetime, _dt.date)):
        if pd.isna(value):
            return None
        return pd.Timestamp(value).strftime("%Y-%m-%d")
    if isinstance(value, str):
        return value
    if isinstance(value, np.str_):
        return str(value)
    raise TypeError(f"无法 JSON 序列化的值类型：{type(value).__name__}")


def _iso(ts: Any) -> str:
    return pd.Timestamp(ts).strftime("%Y-%m-%d")


def _float_or_none(value: Any) -> float | None:
    number = float(value)
    return number if math.isfinite(number) else None


def _round_or_none(value: float | None, digits: int = 10) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


# --------------------------------------------------------------------------- 日期 / 帧校验


def _parse_date_bound(value: Any, label: str) -> pd.Timestamp:
    """把 ``start_date`` / ``end_date`` 解析为无时区午夜 Timestamp（拒绝数值/布尔）。"""
    if isinstance(value, (bool, np.bool_)):
        raise ValueError(
            f"{label} 必须为日期（YYYY-MM-DD / YYYYMMDD / date / Timestamp），收到布尔值 {value!r}"
        )
    if isinstance(value, (int, np.integer, float, np.floating)):
        raise ValueError(
            f"{label} 必须为日期字符串/date/Timestamp，不接受数值 {value!r}"
            "（避免 20240102 被当作 epoch 纳秒时间戳）"
        )
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{label} 不能为空字符串（需 YYYY-MM-DD 或 YYYYMMDD）")
        try:
            if len(text) == 8 and text.isdigit():
                ts = pd.Timestamp(_dt.datetime.strptime(text, "%Y%m%d"))
            else:
                ts = pd.Timestamp(text)
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError(
                f"{label} 无法解析为日期：{value!r}（需 YYYY-MM-DD / YYYYMMDD）"
            ) from exc
    elif isinstance(value, (pd.Timestamp, _dt.datetime, _dt.date, np.datetime64)):
        try:
            ts = pd.Timestamp(value)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"{label} 无法解析为日期：{value!r}") from exc
    else:
        raise ValueError(
            f"{label} 必须为日期字符串/date/Timestamp，收到 {type(value).__name__}: {value!r}"
        )
    if ts is pd.NaT or pd.isna(ts):
        raise ValueError(f"{label} 不能为 NaT/空日期：{value!r}")
    if ts.tzinfo is not None:
        ts = ts.tz_localize(None)
    return ts.normalize()


def _parse_bound_pair(start_date: Any, end_date: Any) -> tuple[pd.Timestamp, pd.Timestamp]:
    start_ts = _parse_date_bound(start_date, "start_date")
    end_ts = _parse_date_bound(end_date, "end_date")
    if start_ts > end_ts:
        raise ValueError(
            f"start_date 晚于 end_date：{start_ts.date().isoformat()} > {end_ts.date().isoformat()}"
        )
    return start_ts, end_ts


def _validate_initial_capital(value: Any) -> float:
    if isinstance(value, (bool, np.bool_)):
        raise ValueError(f"initial_capital 必须是有限正数，收到布尔值 {value!r}")
    if not isinstance(value, (int, float, np.integer, np.floating)):
        raise ValueError(
            f"initial_capital 必须是有限正数，收到 {type(value).__name__}: {value!r}"
        )
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"initial_capital 必须是有限正数，收到 {value!r}")
    return number


def _validate_config(config: Any) -> RiskConfig:
    if not isinstance(config, RiskConfig):
        raise ValueError(f"config 必须是 RiskConfig，收到 {type(config).__name__}")
    return config


def _require_frame(frame: Any, label: str, columns: Sequence[str]) -> pd.DataFrame:
    if not isinstance(frame, pd.DataFrame):
        raise ValueError(f"{label} 必须是 pandas DataFrame，收到 {type(frame).__name__}")
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise ValueError(f"{label} 缺少必需列：{missing}；需要 {list(columns)}")
    if len(frame) == 0:
        raise ValueError(f"{label} 不能为空（至少需要 1 个交易日）")
    return frame


def _parse_date_series(series: pd.Series, label: str) -> pd.DatetimeIndex:
    """解析 ``date`` 列为无时区午夜 ``datetime64[ns]``；拒绝数值/布尔、NaT、重复、逆序。"""
    raw = series
    if pd.api.types.is_bool_dtype(raw.dtype) or pd.api.types.is_numeric_dtype(raw.dtype):
        raise ValueError(
            f"{label} 的 date 列必须是日期或日期字符串（不接受数值/布尔，"
            f"避免 20240102 被当作纳秒时间戳），收到 dtype={raw.dtype}"
        )
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            parsed = pd.to_datetime(raw, errors="raise")
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"{label} 的 date 列无法解析为日期：{exc}") from exc
    if isinstance(parsed.dtype, pd.DatetimeTZDtype):
        raise ValueError(f"{label} 的 date 列不能带时区（需本地交易日）：dtype={parsed.dtype}")
    parsed = pd.Series(parsed).astype("datetime64[ns]").reset_index(drop=True)
    if bool(parsed.isna().any()):
        bad_pos = int(np.flatnonzero(parsed.isna().to_numpy())[0])
        raise ValueError(
            f"{label} 的 date 列存在缺失/NaT（第 {bad_pos} 行，原值 {raw.iloc[bad_pos]!r}）"
        )
    duplicated = parsed.duplicated()
    if bool(duplicated.any()):
        dup_dates = [_iso(day) for day in parsed.loc[duplicated].tolist()]
        raise ValueError(f"{label} 的 date 存在重复日期：{dup_dates[:5]}")
    if len(parsed) > 1 and not bool(parsed.is_monotonic_increasing):
        values = parsed.to_numpy()
        bad_pos = int(np.flatnonzero(values[1:] < values[:-1])[0]) + 1
        raise ValueError(
            f"{label} 的 date 必须按升序排列（非单调）：第 {bad_pos} 行 {_iso(parsed.iloc[bad_pos])} "
            f"早于前一行 {_iso(parsed.iloc[bad_pos - 1])}"
        )
    return pd.DatetimeIndex(parsed)


def _risk_min_rows(config: RiskConfig) -> int:
    """与 ``bubble.risk`` 的有效预热行数一致：``max(warmup_days, 60, 21, 6, ma_window)``。"""
    return int(
        max(config.warmup_days, _RISK_FIXED_WARMUP, *_RISK_FIXED_WINDOWS, config.ma_window)
    )


def _check_window_coverage(
    first: pd.Timestamp, last: pd.Timestamp, start_ts: pd.Timestamp, end_ts: pd.Timestamp, label: str
) -> None:
    tolerance = pd.Timedelta(days=_COVERAGE_TOLERANCE_DAYS)
    if first > start_ts + tolerance:
        raise ValueError(
            f"{label} 未覆盖请求区间（起点）：请求 {_iso(start_ts)} ~ {_iso(end_ts)}，"
            f"窗口内首个交易日 {_iso(first)} 晚于 start_date+{_COVERAGE_TOLERANCE_DAYS} 天；"
            "拒绝静默缩短区间"
        )
    if last < end_ts - tolerance:
        raise ValueError(
            f"{label} 未覆盖请求区间（终点）：请求 {_iso(start_ts)} ~ {_iso(end_ts)}，"
            f"窗口内最后交易日 {_iso(last)} 早于 end_date-{_COVERAGE_TOLERANCE_DAYS} 天；"
            "拒绝静默缩短区间"
        )


# --------------------------------------------------------------------------- 输入准备


def _prepare_index_breadth(
    index: Any, breadth: Any, config: RiskConfig, end_ts: pd.Timestamp
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """截断到 ``end_ts``（保留更早的预热行）、校验长度并计算风控帧。"""
    _require_frame(index, "index", ("date", "market_close"))
    _require_frame(breadth, "breadth", ("date", "up_count", "limit_down_count", "total"))

    index_dates = _parse_date_series(index["date"], "index")
    breadth_dates = _parse_date_series(breadth["date"], "breadth")

    work_index = index.loc[:, ["date", "market_close"]].copy()
    work_index["date"] = index_dates
    work_index = work_index.loc[index_dates <= end_ts].reset_index(drop=True)
    work_breadth = breadth.loc[:, ["date", "up_count", "limit_down_count", "total"]].copy()
    work_breadth["date"] = breadth_dates
    work_breadth = work_breadth.loc[breadth_dates <= end_ts].reset_index(drop=True)

    if work_index.empty:
        raise ValueError(
            f"index 截至 {_iso(end_ts)} 没有任何交易日；请检查数据与区间"
        )
    min_rows = _risk_min_rows(config)
    if len(work_index) < min_rows:
        raise ValueError(
            f"样本长度不足：截至 {_iso(end_ts)} 仅有 {len(work_index)} 个指数交易日，"
            f"至少需要 {min_rows} 行（有效预热 {min_rows} 行）才能形成风控状态；"
            "请提供更早的预热数据或检查区间"
        )
    frame = compute_risk_frame(work_index, work_breadth, config)
    return frame, work_breadth


def _prepare_etf(etf: Any, start_ts: pd.Timestamp, end_ts: pd.Timestamp) -> pd.DataFrame:
    """校验 ETF 必需列并裁剪/定型到 ``[start_ts, end_ts]``；缺/坏数据硬失败。"""
    _require_frame(etf, "etf", ("date", "open", "close", "prev_close", "volume"))
    dates = _parse_date_series(etf["date"], "etf")
    work = etf.loc[:, [c for c in ("date", "open", "close", "prev_close", "volume", "tradestatus") if c in etf.columns]].copy()
    work["date"] = dates
    work = work.loc[(dates >= start_ts) & (dates <= end_ts)].reset_index(drop=True)
    if work.empty:
        raise ValueError(
            f"etf 在请求区间 {_iso(start_ts)} ~ {_iso(end_ts)} 内没有任何交易日行"
        )
    work_dates = pd.DatetimeIndex(work["date"])
    _check_window_coverage(work_dates[0], work_dates[-1], start_ts, end_ts, "etf")

    for column in ("open", "close", "prev_close"):
        raw = work[column]
        if pd.api.types.is_bool_dtype(raw.dtype) or not pd.api.types.is_numeric_dtype(raw.dtype):
            raise ValueError(
                f"etf 的 {column} 列必须是数值 dtype（不接受布尔/字符串），收到 dtype={raw.dtype}"
            )
        values = raw.to_numpy(dtype="float64", na_value=np.nan)
        bad = ~np.isfinite(values) | (values <= 0)
        if bool(bad.any()):
            bad_dates = ", ".join(_iso(day) for day in work_dates[bad][:5])
            raise ValueError(
                f"etf 的 {column} 列必须为有限正数（> 0），非法日期：{bad_dates}"
            )
    volume_raw = work["volume"]
    if pd.api.types.is_bool_dtype(volume_raw.dtype) or not pd.api.types.is_numeric_dtype(volume_raw.dtype):
        raise ValueError(
            f"etf 的 volume 列必须是数值 dtype（不接受布尔/字符串），收到 dtype={volume_raw.dtype}"
        )
    volume = volume_raw.to_numpy(dtype="float64", na_value=np.nan)
    bad_volume = (~np.isnan(volume)) & (~np.isfinite(volume) | (volume < 0))
    if bool(bad_volume.any()):
        bad_dates = ", ".join(_iso(day) for day in work_dates[bad_volume][:5])
        raise ValueError(
            f"etf 的 volume 列必须为有限且 >= 0（NaN 表示停牌），非法日期：{bad_dates}"
        )

    if "tradestatus" in work.columns:
        status_raw = work["tradestatus"]
        if pd.api.types.is_bool_dtype(status_raw.dtype) or not pd.api.types.is_numeric_dtype(status_raw.dtype):
            raise ValueError(
                f"etf 的 tradestatus 列必须是数值 dtype（0/1），收到 dtype={status_raw.dtype}"
            )
        status = status_raw.to_numpy(dtype="float64", na_value=np.nan)
        bad_status = ~np.isfinite(status) | ~np.isin(status, (0.0, 1.0))
        if bool(bad_status.any()):
            bad_dates = ", ".join(_iso(day) for day in work_dates[bad_status][:5])
            raise ValueError(f"etf 的 tradestatus 列必须为 0/1，非法日期：{bad_dates}")
        work["tradestatus"] = status.astype("int64")
    else:
        # 合成帧/旧口径可无 tradestatus；缺列按“仅用 volume 判断停牌”处理（不静默填 0/False）
        work["tradestatus"] = 1

    for column in ("open", "close", "prev_close", "volume"):
        work[column] = work[column].astype("float64")
    return work.reset_index(drop=True)


def _check_study_window(
    dates: pd.DatetimeIndex, start_ts: pd.Timestamp, end_ts: pd.Timestamp, label: str
) -> tuple[int, int]:
    """返回研究窗口在 ``dates`` 中的 ``[first_pos, last_pos]``（含端点）。"""
    mask = np.asarray((dates >= start_ts) & (dates <= end_ts), dtype=bool)
    positions = np.flatnonzero(mask)
    if positions.size == 0:
        raise ValueError(
            f"{label} 在请求区间 {_iso(start_ts)} ~ {_iso(end_ts)} 内没有交易日；"
            "请检查 start_date/end_date 与数据覆盖"
        )
    first_pos = int(positions[0])
    last_pos = int(positions[-1])
    _check_window_coverage(dates[first_pos], dates[last_pos], start_ts, end_ts, label)
    return first_pos, last_pos


def _advance_states(frame: pd.DataFrame, config: RiskConfig) -> list[str]:
    """从 ``None`` 起逐行推进 ``advance_risk_state``，返回每行收盘后状态。"""
    levels: list[str] = []
    state: str | None = None
    calm = 0
    for i in range(len(frame)):
        state, calm = advance_risk_state(
            state,
            calm,
            str(frame["raw_level"].iloc[i]),
            bool(frame["recovery_ok"].iloc[i]),
            config.recovery_days,
        )
        levels.append(state)
    return levels


# --------------------------------------------------------------------------- 撮合小工具


def _zero_cost() -> dict[str, float]:
    return {key: 0.0 for key in _COST_KEYS}


def _cost_for(side: str, price: float, shares: int) -> dict[str, float]:
    return trade_cost(
        {"side": side, "price": float(price), "shares": int(shares)}, DEFAULT_PARAMS
    )


def _max_affordable_shares(cash: float, price: float) -> int:
    """含全部买入成本后现金不为负的最大整手股数（同 paper._buy_cost 口径）。"""
    if not (math.isfinite(cash) and cash > 0.0 and math.isfinite(price) and price > 0.0):
        return 0
    rate = DEFAULT_PARAMS.commission_rate + DEFAULT_PARAMS.transfer_fee_rate + DEFAULT_PARAMS.slippage_rate

    def _cost(shares: int) -> float:
        return float(_cost_for("buy", price, shares)["total"])

    upper_lots = int(math.floor(cash / (price * _LOT_SIZE * (1.0 + rate))))
    shares = max(0, upper_lots) * _LOT_SIZE
    while shares >= _LOT_SIZE and shares * price + _cost(shares) > cash:
        shares -= _LOT_SIZE
    while (shares + _LOT_SIZE) * price + _cost(shares + _LOT_SIZE) <= cash:
        shares += _LOT_SIZE
    return int(shares) if shares >= _LOT_SIZE else 0


def _target_shares(exposure: float, equity_open: float, price: float) -> int:
    """``floor(exposure * equity_open / (price * 100)) * 100``；exposure<=0 → 0。"""
    if exposure <= 0.0:
        return 0
    lots = math.floor(exposure * equity_open / (price * _LOT_SIZE) + 1e-9)
    return int(max(0, lots)) * _LOT_SIZE


def _sellable_shares(lots: Sequence[Mapping[str, Any]], exec_date: pd.Timestamp) -> int:
    """T+1：仅 ``buy_date < exec_date`` 的批次可卖。"""
    return int(sum(int(lot["shares"]) for lot in lots if lot["buy_date"] < exec_date))


def _consume_lots(
    lots: Sequence[Mapping[str, Any]], shares: int, exec_date: pd.Timestamp
) -> list[dict[str, Any]]:
    """FIFO 消耗可卖批次；不足则抛 ``ValueError``（调用方应先校验可卖数）。"""
    remaining = int(shares)
    updated: list[dict[str, Any]] = []
    for lot in lots:
        if remaining <= 0:
            updated.append(dict(lot))
            continue
        if lot["buy_date"] < exec_date:
            take = min(int(lot["shares"]), remaining)
            remaining -= take
            if int(lot["shares"]) - take > 0:
                updated.append({"buy_date": lot["buy_date"], "shares": int(lot["shares"]) - take})
        else:
            updated.append(dict(lot))
    if remaining != 0:
        raise ValueError(f"T+1 可卖批次不足：仍缺 {remaining} 股（内部一致性错误）")
    return updated


def _tradability_block_reason(
    side: str, open_price: float, prev_close: float, *, suspended: bool
) -> str | None:
    """停牌/涨跌停约束：返回 ``suspended`` / ``limit_up`` / ``limit_down`` / None。"""
    if side not in ("buy", "sell"):
        raise ValueError(f"side 必须为 'buy'/'sell'，收到 {side!r}")
    if suspended:
        return "suspended"
    threshold = float(LIMIT_THRESHOLDS["main"])  # 主板 9.7%；ETF 保守沿用
    if side == "buy":
        return None if open_price < prev_close * (1.0 + threshold) else "limit_up"
    return None if open_price > prev_close * (1.0 - threshold) else "limit_down"


def _suspended_from_row(row: Mapping[str, Any]) -> bool:
    volume = row["volume"]
    if volume is None or (isinstance(volume, (float, np.floating)) and math.isnan(float(volume))):
        return True
    if float(volume) <= 0.0:
        return True
    return int(row["tradestatus"]) == 0


def _make_trade_record(
    *,
    exec_date: pd.Timestamp,
    signal_date: pd.Timestamp | None,
    side: str,
    reason: str,
    status: str,
    shares: int,
    intended_shares: int,
    price: float | None,
    turnover: float,
    cost: Mapping[str, float],
    equity_open: float,
    target_exposure: float,
    target_shares: int,
    shares_after: int,
    cash_after: float,
    block_reason: str | None,
) -> dict[str, Any]:
    cost_total = float(cost["total"]) if status == "filled" else 0.0
    return {
        "date": _iso(exec_date),
        "signal_date": _iso(signal_date) if signal_date is not None else None,
        "side": side,
        "reason": reason,
        "status": status,
        "shares": int(shares),
        "intended_shares": int(intended_shares),
        "price": float(price) if price is not None else None,
        "turnover": float(turnover),
        "cost": {key: float(cost[key]) for key in _COST_KEYS} if status == "filled" else _zero_cost(),
        "cost_total": cost_total,
        "target_exposure": float(target_exposure),
        "target_shares": int(target_shares),
        "equity_open": float(equity_open),
        "shares_after": int(shares_after),
        "cash_after": float(cash_after),
        "block_reason": block_reason,
    }


def _exposure_for_state(state: str, mode: str, config: RiskConfig) -> float:
    if mode == "clear_only":
        return 0.0 if state == "clear" else 1.0
    if state == "reduce":
        return float(1.0 - config.reduce_fraction)
    if state == "clear":
        return 0.0
    return 1.0


# --------------------------------------------------------------------------- 模拟：overlay / buy_hold


@dataclass
class RiskOverlayResult:
    """一次 overlay/买持模拟的结果。

    Attributes:
        daily: 研究窗口每个交易日一行（列见 ``OVERLAY_DAILY_COLUMNS`` / ``BUY_HOLD_DAILY_COLUMNS``）；
            ``date`` 为 ``datetime64[ns]``，数值/订单列已定型。overlay 的 ``trigger_reasons`` 为
            ``tuple[str, ...]``；buy_hold 无风险状态列。
        trades: 逐笔委托/成交（含 ``expired``）记录列表；均 JSON 可序列化（日期 ISO 串）。
        episodes: 可行动风险状态进入的 episode 列表（buy_hold 恒为空）；JSON 可序列化。
        metrics: 全期 + 分年 + 计数指标（见模块 docstring 与报告）；JSON 可序列化，无 NaN/inf。
    """

    daily: pd.DataFrame
    trades: list[dict[str, Any]]
    episodes: list[dict[str, Any]]
    metrics: dict[str, Any]


def _run_overlay_loop(
    study_etf: pd.DataFrame,
    *,
    levels: list[str],
    study_positions: list[int],
    frame: pd.DataFrame,
    config: RiskConfig,
    mode: str,
    initial_capital: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """逐日开盘调仓 + 收盘盯市；返回 ``(daily_rows, trades)``。"""
    n = len(study_etf)
    shares = 0
    lots: list[dict[str, Any]] = []
    cash = float(initial_capital)
    positioned: float | None = None  # 当前已就位的目标暴露档位；None=尚未建仓
    trades: list[dict[str, Any]] = []
    daily_rows: list[dict[str, Any]] = []
    peak_nav = 1.0
    prev_equity = float(initial_capital)

    for i in range(n):
        etf_row = study_etf.iloc[i]
        date = pd.Timestamp(etf_row["date"])
        open_price = float(etf_row["open"])
        close_price = float(etf_row["close"])
        prev_close = float(etf_row["prev_close"])
        suspended = _suspended_from_row(etf_row)

        pos = study_positions[i]
        risk_state = levels[pos]
        raw_level = str(frame["raw_level"].iloc[pos])
        reasons = tuple(str(reason) for reason in frame["trigger_reasons"].iloc[pos])
        if pos > 0:
            prior_state = levels[pos - 1]
            signal_date: pd.Timestamp | None = pd.Timestamp(frame["date"].iloc[pos - 1])
        else:
            prior_state = "normal"
            signal_date = None
        desired = _exposure_for_state(prior_state, mode, config)

        order_side: str | None = None
        order_status = "none"
        order_reason: str | None = None
        order_intended = 0
        order_filled = 0

        if positioned != desired:
            equity_open = cash + shares * open_price
            target_shares = _target_shares(desired, equity_open, open_price)
            if target_shares > shares:
                if positioned is None:
                    reason = "initial_buy"
                elif desired >= 1.0:
                    reason = "risk_recover"
                else:  # 理论上不会出现（状态机不会 clear→reduce）；保守归为 risk_reduce
                    reason = "risk_reduce"
                buy_shares = min(target_shares - shares, _max_affordable_shares(cash, open_price))
                order_side = "buy"
                order_reason = reason
                # 初始建仓不是风险信号触发，signal_date 记为 None；风险恢复买回带前一收盘日。
                trade_signal = None if reason == "initial_buy" else signal_date
                if buy_shares > 0:
                    order_intended = buy_shares
                    block = _tradability_block_reason(
                        "buy", open_price, prev_close, suspended=suspended
                    )
                    if block is not None:
                        trades.append(
                            _make_trade_record(
                                exec_date=date,
                                signal_date=trade_signal,
                                side="buy",
                                reason=reason,
                                status="expired",
                                shares=0,
                                intended_shares=buy_shares,
                                price=None,
                                turnover=0.0,
                                cost=_zero_cost(),
                                equity_open=equity_open,
                                target_exposure=desired,
                                target_shares=target_shares,
                                shares_after=shares,
                                cash_after=cash,
                                block_reason=block,
                            )
                        )
                        order_status = "expired"
                    else:
                        cost = _cost_for("buy", open_price, buy_shares)
                        cash -= buy_shares * open_price + float(cost["total"])
                        shares += buy_shares
                        lots.append({"buy_date": date, "shares": int(buy_shares)})
                        positioned = desired
                        order_filled = int(buy_shares)
                        order_status = "filled"
                        trades.append(
                            _make_trade_record(
                                exec_date=date,
                                signal_date=trade_signal,
                                side="buy",
                                reason=reason,
                                status="filled",
                                shares=buy_shares,
                                intended_shares=buy_shares,
                                price=open_price,
                                turnover=buy_shares * open_price,
                                cost=cost,
                                equity_open=equity_open,
                                target_exposure=desired,
                                target_shares=target_shares,
                                shares_after=shares,
                                cash_after=cash,
                                block_reason=None,
                            )
                        )
                else:
                    # 目标股数 > 当前持股但买不起一手（或目标为 0 手）：无单可下，档位视为已就位
                    order_side = None
                    order_reason = None
                    positioned = desired
            else:
                sell_shares = shares - target_shares
                if sell_shares > 0:
                    reason = "risk_clear" if desired <= 0.0 else "risk_reduce"
                    order_side = "sell"
                    order_reason = reason
                    order_intended = sell_shares
                    sellable = _sellable_shares(lots, date)
                    if sell_shares > sellable:
                        block = "t_plus_one"
                    else:
                        block = _tradability_block_reason(
                            "sell", open_price, prev_close, suspended=suspended
                        )
                    if block is not None:
                        trades.append(
                            _make_trade_record(
                                exec_date=date,
                                signal_date=signal_date,
                                side="sell",
                                reason=reason,
                                status="expired",
                                shares=0,
                                intended_shares=sell_shares,
                                price=None,
                                turnover=0.0,
                                cost=_zero_cost(),
                                equity_open=equity_open,
                                target_exposure=desired,
                                target_shares=target_shares,
                                shares_after=shares,
                                cash_after=cash,
                                block_reason=block,
                            )
                        )
                        order_status = "expired"
                    else:
                        cost = _cost_for("sell", open_price, sell_shares)
                        lots = _consume_lots(lots, sell_shares, date)
                        cash += sell_shares * open_price - float(cost["total"])
                        shares -= sell_shares
                        positioned = desired
                        order_filled = int(sell_shares)
                        order_status = "filled"
                        trades.append(
                            _make_trade_record(
                                exec_date=date,
                                signal_date=signal_date,
                                side="sell",
                                reason=reason,
                                status="filled",
                                shares=sell_shares,
                                intended_shares=sell_shares,
                                price=open_price,
                                turnover=sell_shares * open_price,
                                cost=cost,
                                equity_open=equity_open,
                                target_exposure=desired,
                                target_shares=target_shares,
                                shares_after=shares,
                                cash_after=cash,
                                block_reason=None,
                            )
                        )
                else:
                    # 目标股数与当前持股相同（整手/成本舍入）：档位视为已就位
                    positioned = desired

        equity = cash + shares * close_price
        nav = equity / initial_capital
        daily_return = equity / prev_equity - 1.0
        peak_nav = max(peak_nav, nav)
        drawdown = nav / peak_nav - 1.0
        actual_exposure = (shares * close_price / equity) if equity > 0 else 0.0
        daily_rows.append(
            {
                "date": date,
                "market_close": float(frame["market_close"].iloc[pos]),
                "etf_open": open_price,
                "etf_close": close_price,
                "etf_prev_close": prev_close,
                "risk_state": risk_state,
                "raw_level": raw_level,
                "trigger_reasons": reasons,
                "exposure_state": prior_state,
                "target_exposure": float(desired),
                "actual_exposure": float(actual_exposure),
                "shares": int(shares),
                "cash": float(cash),
                "equity": float(equity),
                "nav": float(nav),
                "daily_return": float(daily_return),
                "drawdown": float(drawdown),
                "order_side": order_side,
                "order_status": order_status,
                "order_reason": order_reason,
                "order_intended_shares": int(order_intended),
                "order_shares": int(order_filled),
            }
        )
        prev_equity = equity

    return daily_rows, trades


def _run_buy_hold_loop(
    study_etf: pd.DataFrame, *, initial_capital: float
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """首日开盘满仓买入并持有；首日停牌/涨停则次日开盘重试初始建仓，之后不交易。"""
    shares = 0
    cash = float(initial_capital)
    positioned = False
    trades: list[dict[str, Any]] = []
    daily_rows: list[dict[str, Any]] = []
    peak_nav = 1.0
    prev_equity = float(initial_capital)

    for i in range(len(study_etf)):
        etf_row = study_etf.iloc[i]
        date = pd.Timestamp(etf_row["date"])
        open_price = float(etf_row["open"])
        close_price = float(etf_row["close"])
        prev_close = float(etf_row["prev_close"])
        suspended = _suspended_from_row(etf_row)
        order_side: str | None = None
        order_status = "none"
        order_reason: str | None = None
        order_intended = 0
        order_filled = 0

        if not positioned:
            equity_open = cash + shares * open_price
            target_shares = _target_shares(1.0, equity_open, open_price)
            buy_shares = min(target_shares - shares, _max_affordable_shares(cash, open_price))
            order_side = "buy"
            order_reason = "initial_buy"
            if buy_shares > 0:
                order_intended = buy_shares
                block = _tradability_block_reason(
                    "buy", open_price, prev_close, suspended=suspended
                )
                if block is not None:
                    trades.append(
                        _make_trade_record(
                            exec_date=date,
                            signal_date=None,
                            side="buy",
                            reason="initial_buy",
                            status="expired",
                            shares=0,
                            intended_shares=buy_shares,
                            price=None,
                            turnover=0.0,
                            cost=_zero_cost(),
                            equity_open=equity_open,
                            target_exposure=1.0,
                            target_shares=target_shares,
                            shares_after=shares,
                            cash_after=cash,
                            block_reason=block,
                        )
                    )
                    order_status = "expired"
                else:
                    cost = _cost_for("buy", open_price, buy_shares)
                    cash -= buy_shares * open_price + float(cost["total"])
                    shares += buy_shares
                    positioned = True
                    order_filled = int(buy_shares)
                    order_status = "filled"
                    trades.append(
                        _make_trade_record(
                            exec_date=date,
                            signal_date=None,
                            side="buy",
                            reason="initial_buy",
                            status="filled",
                            shares=buy_shares,
                            intended_shares=buy_shares,
                            price=open_price,
                            turnover=buy_shares * open_price,
                            cost=cost,
                            equity_open=equity_open,
                            target_exposure=1.0,
                            target_shares=target_shares,
                            shares_after=shares,
                            cash_after=cash,
                            block_reason=None,
                        )
                    )
            else:
                # 资金买不起一手：无单可下，视为建仓完成（之后不再尝试）
                order_side = None
                order_reason = None
                positioned = True

        equity = cash + shares * close_price
        nav = equity / initial_capital
        daily_return = equity / prev_equity - 1.0
        peak_nav = max(peak_nav, nav)
        drawdown = nav / peak_nav - 1.0
        actual_exposure = (shares * close_price / equity) if equity > 0 else 0.0
        daily_rows.append(
            {
                "date": date,
                "etf_open": open_price,
                "etf_close": close_price,
                "etf_prev_close": prev_close,
                "exposure_state": "buy_hold",
                "target_exposure": 1.0,
                "actual_exposure": float(actual_exposure),
                "shares": int(shares),
                "cash": float(cash),
                "equity": float(equity),
                "nav": float(nav),
                "daily_return": float(daily_return),
                "drawdown": float(drawdown),
                "order_side": order_side,
                "order_status": order_status,
                "order_reason": order_reason,
                "order_intended_shares": int(order_intended),
                "order_shares": int(order_filled),
            }
        )
        prev_equity = equity

    return daily_rows, trades


# --------------------------------------------------------------------------- episodes / 回撤 / 指标


def _forward_return(series: np.ndarray, start: int, horizon: int) -> float | None:
    end = start + horizon
    if end >= len(series):
        return None
    return float((series[end] - series[start]) / series[start])


def _forward_max_drawdown(series: np.ndarray, start: int, horizon: int) -> float | None:
    """窗口 ``[start, start+horizon]`` 内（含 entry）的滚动峰值→谷值最大回撤（<=0）。"""
    end = start + horizon
    if end >= len(series):
        return None
    peak = float(series[start])
    worst = 0.0
    for pos in range(start + 1, end + 1):
        value = float(series[pos])
        if value > peak:
            peak = value
        dd = (value - peak) / peak
        if dd < worst:
            worst = dd
    return float(worst)


def _build_episodes(
    daily: pd.DataFrame,
    frame: pd.DataFrame,
    breadth: pd.DataFrame,
    *,
    levels: list[str],
    study_positions: list[int],
    mode: str,
) -> list[dict[str, Any]]:
    """按“可行动风险状态进入”构造 episodes（含 fwd、误触发、whipsaw 标记）。"""
    states = [str(value) for value in daily["risk_state"].tolist()]
    dates = [pd.Timestamp(value) for value in daily["date"].tolist()]
    n = len(states)
    actionable = _OVERLAY_ACTIONABLE[mode]

    index_closes = daily["market_close"].to_numpy(dtype=float)
    etf_closes = daily["etf_close"].to_numpy(dtype=float)
    breadth_count = {
        pd.Timestamp(day): int(count)
        for day, count in zip(pd.to_datetime(breadth["date"]).tolist(), breadth["limit_down_count"].tolist())
    }

    entries: list[int] = []
    for i, state in enumerate(states):
        if state in actionable and (i == 0 or state != states[i - 1]):
            entries.append(i)

    episodes: list[dict[str, Any]] = []
    for episode_id, i in enumerate(entries, start=1):
        level = states[i]
        last = i
        while last + 1 < n and states[last + 1] == level:
            last += 1
        exit_date: str | None
        if last + 1 < n:
            next_state = states[last + 1]
            exit_date = _iso(dates[last + 1])
            if next_state == "normal":
                exit_reason = "recovered"
            elif level == "reduce" and next_state == "clear":
                exit_reason = "escalated_to_clear"
            else:  # 状态机理论上只有 recovered / escalated 两种离开方式
                exit_reason = "other_transition"
        else:
            exit_date = None
            exit_reason = "end_of_data"

        prior_state = states[i - 1] if i > 0 else (levels[study_positions[0] - 1] if study_positions[0] > 0 else None)
        continuing = bool(i == 0 and prior_state == level)

        pos = study_positions[i]
        row = frame.iloc[pos]
        indicators = {
            "market_close": _float_or_none(row["market_close"]),
            "ret_1d": _float_or_none(row["ret_1d"]),
            "ret_5d": _float_or_none(row["ret_5d"]),
            "drawdown_60d": _float_or_none(row["drawdown_60d"]),
            "ma": _float_or_none(row["ma"]),
            "vol_20d_ann": _float_or_none(row["vol_20d_ann"]),
            "up_ratio": _float_or_none(row["up_ratio"]),
            "limit_down_ratio": _float_or_none(row["limit_down_ratio"]),
            "limit_down_count": breadth_count.get(pd.Timestamp(frame["date"].iloc[pos])),
        }
        reasons = [str(reason) for reason in row["trigger_reasons"]]

        fwd_5_index = _forward_return(index_closes, i, 5)
        fwd_20_index = _forward_return(index_closes, i, 20)
        fwd_60_index = _forward_return(index_closes, i, 60)
        fwd_20_dd_etf = _forward_max_drawdown(etf_closes, i, 20)
        episodes.append(
            {
                "episode_id": episode_id,
                "level": level,
                "prev_state": prior_state,
                "continuing_from_prior_data": continuing,
                "entry_date": _iso(dates[i]),
                "last_date": _iso(dates[last]),
                "exit_date": exit_date,
                "exit_reason": exit_reason,
                "duration_days": int(last - i + 1),
                "entry_raw_level": str(row["raw_level"]),
                "trigger_reasons": reasons,
                "entry_indicators": indicators,
                "fwd_5d_index": fwd_5_index,
                "fwd_5d_etf": _forward_return(etf_closes, i, 5),
                "fwd_20d_index": fwd_20_index,
                "fwd_20d_etf": _forward_return(etf_closes, i, 20),
                "fwd_60d_index": fwd_60_index,
                "fwd_60d_etf": _forward_return(etf_closes, i, 60),
                "fwd_20d_max_drawdown_index": _forward_max_drawdown(index_closes, i, 20),
                "fwd_20d_max_drawdown_etf": fwd_20_dd_etf,
                "fwd_60d_max_drawdown_index": _forward_max_drawdown(index_closes, i, 60),
                "fwd_60d_max_drawdown_etf": _forward_max_drawdown(etf_closes, i, 60),
                "false_trigger_20d": None if fwd_20_index is None else bool(fwd_20_index > 0.0),
                "no_stress_20d": None
                if fwd_20_dd_etf is None
                else bool(fwd_20_dd_etf > NO_STRESS_DRAWDOWN_THRESHOLD),
                "effective_trigger_20d": None if fwd_20_index is None else bool(fwd_20_index < 0.0),
                "is_whipsaw": False,
                "whipsaw_after_episode_id": None,
                "trading_days_since_recovery": None,
                # 内部字段：构造 whipsaw 后移除
                "_entry_index": i,
                "_exit_index": (last + 1 if last + 1 < n else None),
            }
        )

    recovery_events = [
        {"index": int(ep["_exit_index"]), "episode_id": int(ep["episode_id"])}
        for ep in episodes
        if ep["exit_reason"] == "recovered" and ep["_exit_index"] is not None
    ]
    for ep in episodes:
        entry_index = int(ep["_entry_index"])
        # 同一风险段内的升级/延续（如 reduce_clear 的 reduce→clear、clear_only 从 clear 延续）
        # 不是一次新的“恢复后再进入”，不重复计 whipsaw：其 prev_state 已是本模式的可行动风险态。
        # 注：clear_only 下 reduce 不是可行动态，故 reduce→clear 的 clear 进入仍可计一次 whipsaw。
        if ep["prev_state"] in actionable:
            continue
        prior_events = [event for event in recovery_events if event["index"] < entry_index]
        if prior_events:
            last_event = max(prior_events, key=lambda event: event["index"])
            gap = entry_index - int(last_event["index"])
            if 1 <= gap <= WHIPSAW_WINDOW_DAYS:
                ep["is_whipsaw"] = True
                ep["whipsaw_after_episode_id"] = int(last_event["episode_id"])
                ep["trading_days_since_recovery"] = int(gap)

    for ep in episodes:
        ep.pop("_entry_index", None)
        ep.pop("_exit_index", None)
    return episodes


def _find_drawdown_episodes(
    closes: np.ndarray, dates: Sequence[pd.Timestamp], *, threshold: float = MISSED_DRAWDOWN_THRESHOLD
) -> list[dict[str, Any]]:
    """研究窗口内收盘价的 峰→谷 回撤区间（``<= threshold``），含恢复日与索引。"""
    n = len(closes)
    if n == 0:
        return []
    episodes: list[dict[str, Any]] = []

    def _finalize(peak_idx: int, trough_idx: int) -> None:
        if trough_idx <= peak_idx:
            return
        drawdown = float((closes[trough_idx] - closes[peak_idx]) / closes[peak_idx])
        if drawdown > threshold:
            return
        recovery_idx: int | None = None
        for pos in range(trough_idx + 1, n):
            if closes[pos] >= closes[peak_idx]:
                recovery_idx = pos
                break
        episodes.append(
            {
                "peak_date": _iso(dates[peak_idx]),
                "trough_date": _iso(dates[trough_idx]),
                "recovery_date": _iso(dates[recovery_idx]) if recovery_idx is not None else None,
                "drawdown": drawdown,
                "_peak_index": int(peak_idx),
                "_trough_index": int(trough_idx),
            }
        )

    peak_idx = 0
    trough_idx = 0
    for i in range(1, n):
        if closes[i] > closes[peak_idx]:
            _finalize(peak_idx, trough_idx)
            peak_idx = i
            trough_idx = i
        elif closes[i] < closes[trough_idx]:
            trough_idx = i
    _finalize(peak_idx, trough_idx)
    return episodes


def _find_swing_drawdowns(
    closes: np.ndarray, dates: Sequence[pd.Timestamp], *, threshold: float = MISSED_DRAWDOWN_THRESHOLD
) -> list[dict[str, Any]]:
    """局部峰→谷摆动扫描（15% 反转确认 ZigZag；补充 ATH 周期口径漏掉的“水下”下跌）。

    ATH 周期口径（:func:`_find_drawdown_episodes`）只在新高后的完整峰→谷周期里找 ≥15% 回撤，
    长期水下周期内的次级下跌（如 2018、2022、2023-24）会被漏掉。本函数用同一 ``threshold``
    作为**反转确认阈值**识别局部峰/谷：

    - 从首日起跟踪候选峰（创新高就上移）；当某收盘价较候选峰下跌 ``<= threshold``（≥15%）时
      确认进入下跌段并跟踪最低收盘（候选谷，持续下移）；
    - 当某收盘价较候选谷反弹 ``>= |threshold|``（≥15%）时确认该谷，记录一笔摆动
      （peak→trough），并以该反弹日作为新的候选峰起点（后续更高收盘继续上移候选峰）；
    - 数据结束时仍处于下跌段 → 记录未完成的最后一笔（``recovery_date`` 可能为 null）。

    因此摆动与摆动之间不重叠、且至少间隔一次 ≥15% 的反弹确认；``recovery_date`` 为谷后
    首个收盘 ≥ 该局部峰收盘的日期（可能超出确认点或为 null）。返回值与
    :func:`_find_drawdown_episodes` 同构（含 ``_peak_index`` / ``_trough_index`` 供
    :func:`_classify_drawdowns` 判定区间内是否出现可行动风险状态）。
    """
    n = len(closes)
    if n == 0:
        return []
    swings: list[tuple[int, int]] = []
    peak_idx = 0
    trough_idx: int | None = None
    in_downswing = False
    for i in range(1, n):
        close = float(closes[i])
        if not in_downswing:
            if close > float(closes[peak_idx]):
                peak_idx = i
            elif close <= float(closes[peak_idx]) * (1.0 + float(threshold)):
                in_downswing = True
                trough_idx = i
        else:
            assert trough_idx is not None
            if close < float(closes[trough_idx]):
                trough_idx = i
            elif close >= float(closes[trough_idx]) * (1.0 - float(threshold)):
                swings.append((peak_idx, trough_idx))
                peak_idx = i
                trough_idx = None
                in_downswing = False
    if in_downswing and trough_idx is not None:
        swings.append((peak_idx, trough_idx))

    episodes: list[dict[str, Any]] = []
    for swing_peak, swing_trough in swings:
        drawdown = float((closes[swing_trough] - closes[swing_peak]) / closes[swing_peak])
        recovery_idx: int | None = None
        for pos in range(swing_trough + 1, n):
            if closes[pos] >= closes[swing_peak]:
                recovery_idx = pos
                break
        episodes.append(
            {
                "peak_date": _iso(dates[swing_peak]),
                "trough_date": _iso(dates[swing_trough]),
                "recovery_date": _iso(dates[recovery_idx]) if recovery_idx is not None else None,
                "drawdown": drawdown,
                "_peak_index": int(swing_peak),
                "_trough_index": int(swing_trough),
            }
        )
    return episodes


def _classify_drawdowns(
    drawdown_episodes: Sequence[Mapping[str, Any]], daily: pd.DataFrame, mode: str
) -> list[dict[str, Any]]:
    """标记每个 >=15% 回撤区间是否含可行动风险状态（overlay 模式）。"""
    states = [str(value) for value in daily["risk_state"].tolist()]
    actionable = _OVERLAY_ACTIONABLE[mode]
    classified: list[dict[str, Any]] = []
    for episode in drawdown_episodes:
        triggered = any(
            states[pos] in actionable
            for pos in range(int(episode["_peak_index"]), int(episode["_trough_index"]) + 1)
        )
        classified.append(
            {
                "peak_date": episode["peak_date"],
                "trough_date": episode["trough_date"],
                "recovery_date": episode["recovery_date"],
                "drawdown": float(episode["drawdown"]),
                "triggered": bool(triggered),
            }
        )
    return classified


def _max_drawdown_details(
    navs: Sequence[float], dates: Sequence[pd.Timestamp], start_ref_nav: float, start_ref_date: pd.Timestamp
) -> dict[str, Any]:
    """区间 NAV 路径（含期初参考点）的最大回撤及峰/谷/恢复日。"""
    path_nav = [float(start_ref_nav)] + [float(value) for value in navs]
    path_dates = [pd.Timestamp(start_ref_date)] + [pd.Timestamp(value) for value in dates]
    peak_value = path_nav[0]
    peak_idx = 0
    max_dd = 0.0
    max_peak_idx = 0
    max_trough_idx = 0
    for i in range(1, len(path_nav)):
        value = path_nav[i]
        if value > peak_value:
            peak_value = value
            peak_idx = i
        dd = value / peak_value - 1.0
        if dd < max_dd:
            max_dd = float(dd)
            max_peak_idx = peak_idx
            max_trough_idx = i
    if max_dd == 0.0:
        return {
            "max_drawdown": 0.0,
            "max_drawdown_peak_date": None,
            "max_drawdown_trough_date": None,
            "max_drawdown_recovery_date": None,
        }
    peak_value = path_nav[max_peak_idx]
    recovery_date: str | None = None
    for i in range(max_trough_idx + 1, len(path_nav)):
        if path_nav[i] >= peak_value:
            recovery_date = _iso(path_dates[i])
            break
    return {
        "max_drawdown": float(max_dd),
        "max_drawdown_peak_date": _iso(path_dates[max_peak_idx]),
        "max_drawdown_trough_date": _iso(path_dates[max_trough_idx]),
        "max_drawdown_recovery_date": recovery_date,
    }


def _period_metrics(
    daily: pd.DataFrame,
    indices: Sequence[int],
    *,
    start_ref_nav: float,
    start_ref_date: pd.Timestamp,
    initial_capital: float,
    mode: str,
    trades: Sequence[Mapping[str, Any]],
    episodes: Sequence[Mapping[str, Any]],
    drawdown_episodes: Sequence[Mapping[str, Any]],
    swing_drawdown_episodes: Sequence[Mapping[str, Any]],
    compute_missed: bool,
) -> dict[str, Any]:
    """一个区间（全期或某年）的基础指标 + counts。"""
    sub = daily.iloc[list(indices)]
    sub_dates = [pd.Timestamp(value) for value in sub["date"].tolist()]
    navs = [float(value) for value in sub["nav"].tolist()]
    first_iso = _iso(sub_dates[0])
    last_iso = _iso(sub_dates[-1])
    n_days = len(indices)

    returns: list[float] = []
    prev_nav = float(start_ref_nav)
    for value in navs:
        returns.append(value / prev_nav - 1.0)
        prev_nav = value
    end_nav = navs[-1]
    end_equity = float(sub["equity"].iloc[-1])
    total_return = end_nav / float(start_ref_nav) - 1.0
    annualized_return: float | None
    if n_days > 0:
        ratio = end_nav / float(start_ref_nav)
        annualized_return = float(ratio ** (252.0 / n_days) - 1.0)
    else:  # pragma: no cover - 区间不会为空
        annualized_return = None
    volatility: float | None = None
    if len(returns) >= 2:
        volatility = float(statistics.stdev(returns) * math.sqrt(252.0))
    dd = _max_drawdown_details(navs, sub_dates, start_ref_nav, start_ref_date)
    max_drawdown = float(dd["max_drawdown"])
    calmar: float | None = None
    if annualized_return is not None and max_drawdown < 0.0:
        calmar = float(annualized_return / abs(max_drawdown))

    exposures = [float(value) for value in sub["actual_exposure"].tolist()]
    avg_exposure = float(sum(exposures) / len(exposures))
    min_exposure = float(min(exposures))
    max_exposure = float(max(exposures))

    period_trades = [t for t in trades if first_iso <= t["date"] <= last_iso]
    filled = [t for t in period_trades if t["status"] == "filled"]
    expired = [t for t in period_trades if t["status"] == "expired"]
    buys = [t for t in filled if t["side"] == "buy"]
    sells = [t for t in filled if t["side"] == "sell"]
    cost_breakdown = {
        key: float(sum(float(t["cost"][key]) for t in filled)) for key in _COST_KEYS
    }
    total_cost = float(cost_breakdown["total"])
    expired_by_reason = {"suspended": 0, "limit_up": 0, "limit_down": 0, "t_plus_one": 0}
    for trade in expired:
        reason = str(trade.get("block_reason"))
        expired_by_reason[reason] = expired_by_reason.get(reason, 0) + 1

    entry_eps = [ep for ep in episodes if first_iso <= ep["entry_date"] <= last_iso]
    recovery_eps = [
        ep
        for ep in episodes
        if ep["exit_reason"] == "recovered" and ep["exit_date"] is not None and first_iso <= ep["exit_date"] <= last_iso
    ]
    recovery_dates = sorted(str(ep["exit_date"]) for ep in recovery_eps)
    whipsaw_eps = [ep for ep in entry_eps if ep["is_whipsaw"]]
    fwd20_eps = [ep for ep in entry_eps if ep["fwd_20d_index"] is not None]
    false_eps = [ep for ep in fwd20_eps if ep["false_trigger_20d"]]
    no_stress_eps = [ep for ep in fwd20_eps if ep["no_stress_20d"]]
    effective_eps = [ep for ep in fwd20_eps if ep["effective_trigger_20d"]]

    def _rate(count: int) -> float | None:
        return (count / len(fwd20_eps)) if fwd20_eps else None

    reduce_state_days = 0
    clear_state_days = 0
    normal_state_days = 0
    insufficient_days = 0
    if "risk_state" in sub.columns:
        for state in sub["risk_state"].tolist():
            if state == "reduce":
                reduce_state_days += 1
            elif state == "clear":
                clear_state_days += 1
            elif state == "normal":
                normal_state_days += 1
            elif state == "insufficient":
                insufficient_days += 1
    full_exposure_days = 0
    reduce_exposure_days = 0
    clear_exposure_days = 0
    for value in sub["target_exposure"].tolist():
        target = float(value)
        if target >= 1.0 - 1e-12:
            full_exposure_days += 1
        elif target <= 1e-12:
            clear_exposure_days += 1
        else:
            reduce_exposure_days += 1

    dd_period = [ep for ep in drawdown_episodes if first_iso <= ep["trough_date"] <= last_iso]
    missed_period = [ep for ep in dd_period if not ep["triggered"]] if compute_missed else []
    missed_public = [
        {
            "peak_date": ep["peak_date"],
            "trough_date": ep["trough_date"],
            "recovery_date": ep["recovery_date"],
            "drawdown": float(ep["drawdown"]),
        }
        for ep in missed_period
    ]
    swing_period = [
        ep for ep in swing_drawdown_episodes if first_iso <= ep["trough_date"] <= last_iso
    ]
    swing_missed_period = (
        [ep for ep in swing_period if not ep["triggered"]] if compute_missed else []
    )
    swing_missed_public = [
        {
            "peak_date": ep["peak_date"],
            "trough_date": ep["trough_date"],
            "recovery_date": ep["recovery_date"],
            "drawdown": float(ep["drawdown"]),
        }
        for ep in swing_missed_period
    ]
    swing_public = [
        {
            "peak_date": ep["peak_date"],
            "trough_date": ep["trough_date"],
            "recovery_date": ep["recovery_date"],
            "drawdown": float(ep["drawdown"]),
            "triggered": (None if ep["triggered"] is None else bool(ep["triggered"])),
        }
        for ep in swing_period
    ]

    reason_counts: dict[str, dict[str, int]] = {
        "reduce": {key: 0 for key in TRIGGER_REASON_KEYS},
        "clear": {key: 0 for key in TRIGGER_REASON_KEYS},
    }
    for ep in entry_eps:
        # 按 entry_raw_level 归桶：正常进入时 entry_raw_level == level；continuing episode
        # （研究首日已处于风险态）可能 raw 为 reduce/normal/insufficient——raw 为 reduce/clear
        # 才计入对应桶，raw normal/insufficient（无触发原因）自然不计入，避免把延续态错归到当前档位。
        bucket = str(ep["entry_raw_level"])
        if bucket not in reason_counts:
            continue
        for reason in ep["trigger_reasons"]:
            if reason in reason_counts[bucket]:
                reason_counts[bucket][reason] += 1

    counts: dict[str, Any] = {
        "episodes": len(entry_eps),
        "reduce_episodes": sum(1 for ep in entry_eps if ep["level"] == "reduce"),
        "clear_episodes": sum(1 for ep in entry_eps if ep["level"] == "clear"),
        "triggers": {
            "reduce": sum(1 for ep in entry_eps if ep["level"] == "reduce"),
            "clear": sum(1 for ep in entry_eps if ep["level"] == "clear"),
            "total": len(entry_eps),
        },
        "trigger_reasons": reason_counts,
        "episode_entries": [
            {
                "episode_id": int(ep["episode_id"]),
                "date": ep["entry_date"],
                "level": ep["level"],
                "trigger_reasons": list(ep["trigger_reasons"]),
                "continuing_from_prior_data": bool(ep["continuing_from_prior_data"]),
            }
            for ep in entry_eps
        ],
        "recovery_dates": recovery_dates,
        "whipsaw_count": len(whipsaw_eps),
        "whipsaw_episode_ids": [int(ep["episode_id"]) for ep in whipsaw_eps],
        "episodes_with_fwd20": len(fwd20_eps),
        "false_trigger_20d_count": len(false_eps),
        "false_trigger_20d_rate": _rate(len(false_eps)),
        "false_trigger_episode_ids": [int(ep["episode_id"]) for ep in false_eps],
        "no_stress_20d_count": len(no_stress_eps),
        "no_stress_20d_rate": _rate(len(no_stress_eps)),
        "no_stress_episode_ids": [int(ep["episode_id"]) for ep in no_stress_eps],
        "effective_trigger_20d_count": len(effective_eps),
        "effective_trigger_20d_rate": _rate(len(effective_eps)),
        "effective_trigger_episode_ids": [int(ep["episode_id"]) for ep in effective_eps],
        "reduce_days": reduce_state_days,
        "clear_days": clear_state_days,
        "normal_days": normal_state_days,
        "insufficient_days": insufficient_days,
        "exposure_days": {
            "full": full_exposure_days,
            "reduce": reduce_exposure_days,
            "clear": clear_exposure_days,
        },
        "exposure_reduce_days": reduce_exposure_days,
        "exposure_clear_days": clear_exposure_days,
        "defensive_days": reduce_exposure_days + clear_exposure_days,
        "trades_filled": len(filled),
        "trades_expired": len(expired),
        "buys": len(buys),
        "sells": len(sells),
        "expired_by_reason": expired_by_reason,
        "buy_amount": float(sum(float(t["turnover"]) for t in buys)),
        "sell_amount": float(sum(float(t["turnover"]) for t in sells)),
        "major_drawdown_episodes": len(dd_period),
        "missed_drawdown_count": len(missed_public),
        "missed_drawdowns": missed_public,
        "swing_drawdown_episodes": len(swing_period),
        "swing_drawdowns": swing_public,
        "missed_swing_drawdown_count": len(swing_missed_public),
        "missed_swing_drawdowns": swing_missed_public,
    }
    result = {
        "start_date": first_iso,
        "end_date": last_iso,
        "trading_days": int(n_days),
        "start_nav": float(start_ref_nav),
        "end_nav": float(end_nav),
        "start_equity": float(float(start_ref_nav) * float(initial_capital)),
        "end_equity": float(end_equity),
        "total_return": float(total_return),
        "annualized_return": annualized_return,
        "max_drawdown": max_drawdown,
        "max_drawdown_peak_date": dd["max_drawdown_peak_date"],
        "max_drawdown_trough_date": dd["max_drawdown_trough_date"],
        "max_drawdown_recovery_date": dd["max_drawdown_recovery_date"],
        "volatility": volatility,
        "calmar": calmar,
        "avg_exposure": avg_exposure,
        "min_exposure": min_exposure,
        "max_exposure": max_exposure,
        "total_cost": total_cost,
        "cost_breakdown": cost_breakdown,
        "counts": counts,
    }
    return result


def _build_metrics(
    daily: pd.DataFrame,
    *,
    mode: str,
    trades: list[dict[str, Any]],
    episodes: list[dict[str, Any]],
    drawdown_episodes: list[dict[str, Any]] | None,
    swing_drawdown_episodes: list[dict[str, Any]] | None,
    compute_missed: bool,
    start_iso: str,
    end_iso: str,
    initial_capital: float,
    warmup_rows: int,
) -> dict[str, Any]:
    dates = [pd.Timestamp(value) for value in daily["date"].tolist()]
    n = len(dates)
    dd_eps = list(drawdown_episodes) if drawdown_episodes is not None else []
    swing_eps = list(swing_drawdown_episodes) if swing_drawdown_episodes is not None else []
    full = _period_metrics(
        daily,
        range(n),
        start_ref_nav=1.0,
        start_ref_date=dates[0],
        initial_capital=initial_capital,
        mode=mode,
        trades=trades,
        episodes=episodes,
        drawdown_episodes=dd_eps,
        swing_drawdown_episodes=swing_eps,
        compute_missed=compute_missed,
    )
    years = sorted({ts.year for ts in dates})
    by_year: dict[str, Any] = {}
    for year in years:
        indices = [pos for pos, ts in enumerate(dates) if ts.year == year]
        first_pos = indices[0]
        if first_pos > 0:
            ref_nav = float(daily["nav"].iloc[first_pos - 1])
            ref_date = dates[first_pos - 1]
        else:
            ref_nav = 1.0
            ref_date = dates[first_pos]
        by_year[str(year)] = _period_metrics(
            daily,
            indices,
            start_ref_nav=ref_nav,
            start_ref_date=ref_date,
            initial_capital=initial_capital,
            mode=mode,
            trades=trades,
            episodes=episodes,
            drawdown_episodes=dd_eps,
            swing_drawdown_episodes=swing_eps,
            compute_missed=compute_missed,
        )
    return _finish(
        {
            "mode": mode,
            "start_date": start_iso,
            "end_date": end_iso,
            "study_start_date": _iso(dates[0]),
            "study_end_date": _iso(dates[-1]),
            "initial_capital": float(initial_capital),
            "warmup_rows": int(warmup_rows),
            "years": years,
            "study_years": [year for year in STUDY_YEARS if year in years],
            "full": full,
            "by_year": by_year,
            "counts": full["counts"],
            "notes": list(_NOTES),
        }
    )


# --------------------------------------------------------------------------- 公开入口


def run_risk_overlay(
    index: pd.DataFrame,
    breadth: pd.DataFrame,
    etf: pd.DataFrame,
    config: RiskConfig,
    *,
    start_date: Any,
    end_date: Any,
    mode: str = "reduce_clear",
    initial_capital: float = DEFAULT_INITIAL_CAPITAL,
) -> RiskOverlayResult:
    """模拟 510300 的风险 overlay（``reduce_clear`` 或 ``clear_only``）。

    Args:
        index: sh000001 指数日线，至少 ``date, market_close``；可含 start 前预热行。
        breadth: 市场广度，至少 ``date, up_count, limit_down_count, total``；覆盖 index 每个交易日。
        etf: 510300 前复权日线，至少 ``date, open, close, prev_close, volume``（可选 ``tradestatus``）；
            研究窗口每个指数交易日必须有一行。
        config: :class:`bubble.risk.RiskConfig`。
        start_date / end_date: 研究区间（``YYYY-MM-DD`` / ``YYYYMMDD`` / Timestamp 等）。
        mode: ``reduce_clear``（默认）或 ``clear_only``。
        initial_capital: 初始资金（>0）；初始资金在研究首日开盘可用。

    Returns:
        :class:`RiskOverlayResult`。

    Raises:
        ValueError: 参数/区间非法；样本长度不足；数据缺失/NaN/非法；日历不一致等。
    """
    config = _validate_config(config)
    if mode not in OVERLAY_MODES:
        raise ValueError(
            f"未知 mode：{mode!r}（可选：reduce_clear / clear_only；buy_hold 请用 run_buy_hold）"
        )
    start_ts, end_ts = _parse_bound_pair(start_date, end_date)
    capital = _validate_initial_capital(initial_capital)

    frame, work_breadth = _prepare_index_breadth(index, breadth, config, end_ts)
    index_dates = pd.DatetimeIndex(frame["date"])
    first_pos, last_pos = _check_study_window(index_dates, start_ts, end_ts, "index")

    etf_window = _prepare_etf(etf, start_ts, end_ts)
    etf_dates = pd.DatetimeIndex(etf_window["date"])
    study_index_dates = index_dates[first_pos : last_pos + 1]
    etf_set = set(etf_dates)
    missing = [day for day in study_index_dates if day not in etf_set]
    if missing:
        listed = ", ".join(_iso(day) for day in missing[:5])
        raise ValueError(
            f"etf 缺少指数交易日行（{len(missing)} 个）：{listed}；"
            "研究窗口内每个指数交易日必须有一行（与停牌行不同，缺行不视为停牌）"
        )
    study_etf = etf_window.set_index("date").reindex(study_index_dates).reset_index()
    study_etf = study_etf.loc[:, [c for c in etf_window.columns if c in study_etf.columns]].reset_index(drop=True)
    # 注：volume 的 NaN 表示停牌，是合法值，不能做整表 isna 校验；缺失日期已在上方拦截。

    levels = _advance_states(frame, config)
    study_positions = list(range(first_pos, last_pos + 1))
    daily_rows, trades = _run_overlay_loop(
        study_etf,
        levels=levels,
        study_positions=study_positions,
        frame=frame,
        config=config,
        mode=mode,
        initial_capital=capital,
    )
    daily = pd.DataFrame(daily_rows, columns=list(OVERLAY_DAILY_COLUMNS)).reset_index(drop=True)
    daily["date"] = pd.to_datetime(daily["date"]).astype("datetime64[ns]")
    for column in (
        "market_close",
        "etf_open",
        "etf_close",
        "etf_prev_close",
        "target_exposure",
        "actual_exposure",
        "cash",
        "equity",
        "nav",
        "daily_return",
        "drawdown",
    ):
        daily[column] = daily[column].astype("float64")
    for column in ("shares", "order_intended_shares", "order_shares"):
        daily[column] = daily[column].astype("int64")

    episodes = _build_episodes(
        daily,
        frame,
        work_breadth,
        levels=levels,
        study_positions=study_positions,
        mode=mode,
    )
    raw_dd = _find_drawdown_episodes(
        daily["etf_close"].to_numpy(dtype=float), daily["date"].tolist()
    )
    classified_dd = _classify_drawdowns(raw_dd, daily, mode)
    raw_swing = _find_swing_drawdowns(
        daily["etf_close"].to_numpy(dtype=float), daily["date"].tolist()
    )
    classified_swing = _classify_drawdowns(raw_swing, daily, mode)
    metrics = _build_metrics(
        daily,
        mode=mode,
        trades=trades,
        episodes=episodes,
        drawdown_episodes=classified_dd,
        swing_drawdown_episodes=classified_swing,
        compute_missed=True,
        start_iso=_iso(start_ts),
        end_iso=_iso(end_ts),
        initial_capital=capital,
        warmup_rows=first_pos,
    )
    return RiskOverlayResult(
        daily=daily,
        trades=_finish(trades),
        episodes=_finish(episodes),
        metrics=metrics,
    )


def run_buy_hold(
    etf: pd.DataFrame,
    *,
    start_date: Any,
    end_date: Any,
    initial_capital: float = DEFAULT_INITIAL_CAPITAL,
) -> RiskOverlayResult:
    """模拟 510300 买入持有基准：研究首日开盘满仓买入并持有，不因行情再平衡。

    首日停牌/涨停导致初始买入未成交时，次日开盘重试（只完成初始建仓）；若资金买不起一手，
    保持现金且不再尝试。无风险状态/触发/episode；其它口径（整手、成本、T+1、停牌/涨跌停）
    与 :func:`run_risk_overlay` 相同。
    """
    start_ts, end_ts = _parse_bound_pair(start_date, end_date)
    capital = _validate_initial_capital(initial_capital)
    etf_window = _prepare_etf(etf, start_ts, end_ts)
    etf_dates = pd.DatetimeIndex(etf_window["date"])
    _check_study_window(etf_dates, start_ts, end_ts, "etf")  # 边界覆盖校验（重复调用无害）
    daily_rows, trades = _run_buy_hold_loop(etf_window, initial_capital=capital)
    daily = pd.DataFrame(daily_rows, columns=list(BUY_HOLD_DAILY_COLUMNS)).reset_index(drop=True)
    daily["date"] = pd.to_datetime(daily["date"]).astype("datetime64[ns]")
    for column in (
        "etf_open",
        "etf_close",
        "etf_prev_close",
        "target_exposure",
        "actual_exposure",
        "cash",
        "equity",
        "nav",
        "daily_return",
        "drawdown",
    ):
        daily[column] = daily[column].astype("float64")
    for column in ("shares", "order_intended_shares", "order_shares"):
        daily[column] = daily[column].astype("int64")

    raw_dd = _find_drawdown_episodes(
        daily["etf_close"].to_numpy(dtype=float), daily["date"].tolist()
    )
    classified_dd = [
        {
            "peak_date": episode["peak_date"],
            "trough_date": episode["trough_date"],
            "recovery_date": episode["recovery_date"],
            "drawdown": float(episode["drawdown"]),
            "triggered": None,  # buy_hold 无风险规则：不做漏触发判定
        }
        for episode in raw_dd
    ]
    raw_swing = _find_swing_drawdowns(
        daily["etf_close"].to_numpy(dtype=float), daily["date"].tolist()
    )
    classified_swing = [
        {
            "peak_date": episode["peak_date"],
            "trough_date": episode["trough_date"],
            "recovery_date": episode["recovery_date"],
            "drawdown": float(episode["drawdown"]),
            "triggered": None,  # buy_hold 无风险规则：不做漏触发判定
        }
        for episode in raw_swing
    ]
    metrics = _build_metrics(
        daily,
        mode="buy_hold",
        trades=trades,
        episodes=[],
        drawdown_episodes=classified_dd,
        swing_drawdown_episodes=classified_swing,
        compute_missed=False,
        start_iso=_iso(start_ts),
        end_iso=_iso(end_ts),
        initial_capital=capital,
        warmup_rows=0,
    )
    return RiskOverlayResult(
        daily=daily, trades=_finish(trades), episodes=[], metrics=metrics
    )


def _normalize_modes(modes: Any) -> tuple[str, ...]:
    if isinstance(modes, str):
        raise ValueError(
            f"modes 必须为模式名序列（如 ('buy_hold', 'reduce_clear')），收到字符串 {modes!r}"
        )
    try:
        sequence = list(modes)
    except TypeError as exc:
        raise ValueError(f"modes 必须为模式名序列，收到 {type(modes).__name__}") from exc
    if not sequence:
        raise ValueError(f"modes 不能为空；可选：{' / '.join(STUDY_MODES)}")
    normalized: list[str] = []
    for mode in sequence:
        if not isinstance(mode, str) or mode not in STUDY_MODES:
            raise ValueError(
                f"未知 mode：{mode!r}；可选：{' / '.join(STUDY_MODES)}（不可重复）"
            )
        if mode in normalized:
            raise ValueError(f"modes 中存在重复模式：{mode!r}")
        normalized.append(mode)
    return tuple(normalized)


def compare_risk_study(
    index: pd.DataFrame,
    breadth: pd.DataFrame,
    etf: pd.DataFrame,
    config: RiskConfig,
    *,
    start_date: Any,
    end_date: Any,
    modes: Sequence[str] = ("buy_hold", "reduce_clear", "clear_only"),
    initial_capital: float = DEFAULT_INITIAL_CAPITAL,
) -> dict[str, Any]:
    """在同一数据/同一成本/同一约束下比较多个模式，返回 JSON 可序列化 dict。

    返回结构::

        {
          "meta": {start_date, end_date, study_start_date, study_end_date, trading_days,
                   warmup_rows, initial_capital, modes, study_years, config, cost_params, notes},
          "results": {mode: {"mode", "metrics", "trades", "episodes", "daily"}},
        }

    ``modes`` 可只含 ``buy_hold``（此时 index/breadth 不参与计算、可为 None）。所有模式的
    交易日序列必须完全一致（否则 ``ValueError``，避免拿不同日期集做对比）。
    """
    config = _validate_config(config)
    capital = _validate_initial_capital(initial_capital)
    normalized_modes = _normalize_modes(modes)
    start_ts, end_ts = _parse_bound_pair(start_date, end_date)

    built: dict[str, RiskOverlayResult] = {}
    for mode in normalized_modes:
        if mode == "buy_hold":
            built[mode] = run_buy_hold(
                etf, start_date=start_ts, end_date=end_ts, initial_capital=capital
            )
        else:
            built[mode] = run_risk_overlay(
                index,
                breadth,
                etf,
                config,
                start_date=start_ts,
                end_date=end_ts,
                mode=mode,
                initial_capital=capital,
            )

    reference_mode = normalized_modes[0]
    reference_dates = [pd.Timestamp(value) for value in built[reference_mode].daily["date"].tolist()]
    for mode in normalized_modes[1:]:
        other_dates = [pd.Timestamp(value) for value in built[mode].daily["date"].tolist()]
        if other_dates != reference_dates:
            raise ValueError(
                "各模式的交易日历不一致，拒绝对比不同日期集："
                f"{reference_mode} {len(reference_dates)} 日 vs {mode} {len(other_dates)} 日；"
                "请检查 etf 是否含 index 日历之外的日期（或缺失指数交易日）"
            )

    results = {mode: result_to_dict(built[mode]) for mode in normalized_modes}
    first = built[reference_mode]
    # buy_hold 没有预热需求（warmup_rows=0）；meta 的预热/年份信息优先取 overlay 模式。
    meta_source = next(
        (built[mode] for mode in normalized_modes if mode != "buy_hold"), first
    )
    meta = {
        "start_date": _iso(start_ts),
        "end_date": _iso(end_ts),
        "study_start_date": meta_source.metrics["study_start_date"],
        "study_end_date": meta_source.metrics["study_end_date"],
        "trading_days": int(meta_source.metrics["full"]["trading_days"]),
        "warmup_rows": int(meta_source.metrics["warmup_rows"]),
        "initial_capital": float(capital),
        "modes": list(normalized_modes),
        "study_years": list(meta_source.metrics["study_years"]),
        "config": risk_config_to_dict(config),
        "cost_params": {
            "commission_rate": float(DEFAULT_PARAMS.commission_rate),
            "commission_min": float(DEFAULT_PARAMS.commission_min),
            "stamp_duty_rate": float(DEFAULT_PARAMS.stamp_duty_rate),
            "transfer_fee_rate": float(DEFAULT_PARAMS.transfer_fee_rate),
            "slippage_rate": float(DEFAULT_PARAMS.slippage_rate),
            "cash_yield": 0.0,
            "note": "DEFAULT_PARAMS（含 ETF 卖出印花税，保守）；本 harness 现金不计息",
        },
        "notes": list(_NOTES),
    }
    return _finish({"meta": meta, "results": results})


def result_to_dict(result: RiskOverlayResult) -> dict[str, Any]:
    """把 :class:`RiskOverlayResult` 转为 JSON 可序列化 dict（daily 为逐日记录列表）。"""
    if not isinstance(result, RiskOverlayResult):
        raise ValueError(f"result 必须是 RiskOverlayResult，收到 {type(result).__name__}")
    records: list[dict[str, Any]] = []
    for row in result.daily.to_dict(orient="records"):
        item: dict[str, Any] = {}
        for key, value in row.items():
            if key == "trigger_reasons":
                item[key] = [str(reason) for reason in value]
            else:
                item[key] = value
        records.append(item)
    return _finish(
        {
            "mode": result.metrics.get("mode"),
            "metrics": result.metrics,
            "trades": result.trades,
            "episodes": result.episodes,
            "daily": records,
        }
    )


# --------------------------------------------------------------------------- 摘要 / CLI


def _pct(value: Any) -> str:
    if value is None:
        return "n/a"
    return f"{float(value) * 100:+.2f}%"


def _money(value: Any) -> str:
    if value is None:
        return "n/a"
    return f"{float(value):,.2f}"


def format_summary(comparison: Mapping[str, Any]) -> str:
    """把 :func:`compare_risk_study` 的结果格式化成便于终端阅读/报告摘录的中文摘要。"""
    meta = comparison["meta"]
    results = comparison["results"]
    lines: list[str] = []
    lines.append(
        "Bubble 风控 overlay 验证 —— 510300 前复权；指数 sh000001；"
        f"{meta['start_date']} ~ {meta['end_date']}"
    )
    lines.append(
        f"实际研究区间 {meta['study_start_date']} ~ {meta['study_end_date']}，"
        f"{meta['trading_days']} 个交易日，预热 {meta['warmup_rows']} 行；"
        f"初始资金 {_money(meta['initial_capital'])}；模式 {' / '.join(meta['modes'])}"
    )
    lines.append(
        "口径：t 收盘判定→t+1 开盘成交；整手 100 份；成本 DEFAULT_PARAMS（含卖出印花税）；"
        "现金不计息；无外部现金流（NAV 回撤=TWR 回撤）"
    )
    lines.append(
        "起始：研究首日暴露沿用 start 前最后收盘状态（连续策略口径；真实数据 2014-12-31 收盘 "
        "clear → 2015-01-05 以 0% 起步，恢复后才买回）；详见各模式“起始”行与 metrics.notes"
    )
    for mode in meta["modes"]:
        metrics = results[mode]["metrics"]
        full = metrics["full"]
        counts = full["counts"]
        lines.append("")
        lines.append(f"== {mode} ==")
        lines.append(
            f"全期 {full['start_date']} ~ {full['end_date']}：总收益 {_pct(full['total_return'])} | "
            f"年化 {_pct(full['annualized_return'])} | 最大回撤 {_pct(full['max_drawdown'])} | "
            f"波动 {_pct(full['volatility'])} | 成本 {_money(full['total_cost'])} | "
            f"买 {counts['buys']} / 卖 {counts['sells']} / 过期 {counts['trades_expired']}"
        )
        if mode != "buy_hold":
            first_day = results[mode]["daily"][0]
            trade_list = results[mode]["trades"]
            first_trade_text = (
                f"首笔成交 {trade_list[0]['date']} {trade_list[0]['reason']}"
                if trade_list
                else "区间内无成交"
            )
            lines.append(
                f"  起始：沿用 start 前收盘状态 {first_day['exposure_state']} → "
                f"首日目标暴露 {float(first_day['target_exposure']):.2f}、"
                f"首日收盘实际暴露 {float(first_day['actual_exposure']) * 100:.2f}%；"
                f"{first_trade_text}"
            )
        lines.append(
            f"  触发 {counts['triggers']['total']}（reduce {counts['triggers']['reduce']} / "
            f"clear {counts['triggers']['clear']}）；状态天数 reduce {counts['reduce_days']} / "
            f"clear {counts['clear_days']} / insufficient {counts['insufficient_days']}；"
            f"防御暴露日 {counts['defensive_days']}；whipsaw {counts['whipsaw_count']}；"
            f"漏触发(ATH周期) {counts['missed_drawdown_count']}/{counts['major_drawdown_episodes']}；"
            f"漏触发(局部摆动) {counts['missed_swing_drawdown_count']}/{counts['swing_drawdown_episodes']}；"
            f"误触发(fwd20 指数>0) {counts['false_trigger_20d_count']}/{counts['episodes_with_fwd20']}；"
            f"无实质压力(fwd20 ETF回撤>-5%) {counts['no_stress_20d_count']}/{counts['episodes_with_fwd20']}；"
            f"有效触发(fwd20 指数<0) {counts['effective_trigger_20d_count']}/{counts['episodes_with_fwd20']}"
        )
        reasons = counts["trigger_reasons"]
        lines.append(
            "  reduce 触发原因："
            + (", ".join(f"{k}={v}" for k, v in reasons["reduce"].items() if v) or "-")
            + "；clear 触发原因："
            + (", ".join(f"{k}={v}" for k, v in reasons["clear"].items() if v) or "-")
        )
        lines.append(
            "  年份  总收益    年化      最大回撤   波动      成本        触发(r/c)  防御日  "
            "漏ATH/周期  漏摆动/摆动"
        )
        for year in metrics["years"]:
            item = metrics["by_year"][str(year)]
            yc = item["counts"]
            lines.append(
                f"  {year}  {_pct(item['total_return']):>9} {_pct(item['annualized_return']):>9} "
                f"{_pct(item['max_drawdown']):>9} {_pct(item['volatility']):>9} "
                f"{_money(item['total_cost']):>10}  {yc['triggers']['total']} "
                f"({yc['triggers']['reduce']}/{yc['triggers']['clear']})      "
                f"{yc['defensive_days']:>5}   "
                f"{yc['missed_drawdown_count']}/{yc['major_drawdown_episodes']}         "
                f"{yc['missed_swing_drawdown_count']}/{yc['swing_drawdown_episodes']}"
            )
        partial_years = [
            f"{year}（{metrics['by_year'][str(year)]['trading_days']} 个交易日）"
            for year in metrics["years"]
            if metrics["by_year"][str(year)]["trading_days"] < 200
        ]
        if partial_years:
            lines.append(
                f"  注：{'、'.join(partial_years)} 为部分年；年化按 252 交易日放大，"
                "不代表完整年度收益，报告须注明。"
            )
    return "\n".join(lines)


def _default_warmup_start(start_ts: pd.Timestamp) -> pd.Timestamp:
    """默认预热起点：start 前一年的 1 月 1 日（2015-01-05 → 2014-01-01，≈1 年预热）。"""
    return pd.Timestamp(year=start_ts.year - 1, month=1, day=1)


def _load_breadth_csv(path: str | Path) -> pd.DataFrame:
    target = Path(path)
    if not target.is_file():
        raise ValueError(f"breadth 文件不存在：{target}")
    try:
        frame = pd.read_csv(target, encoding="utf-8-sig")
    except Exception as exc:  # noqa: BLE001 -- 空文件/编码/解析统一 ValueError
        raise ValueError(
            f"breadth 文件无法读取：{target}（{type(exc).__name__}: {exc}）"
        ) from exc
    if frame.empty:
        raise ValueError(f"breadth 文件为空（无数据行）：{target}")
    return frame


def _load_index_for_cli(
    data_start: pd.Timestamp,
    end_ts: pd.Timestamp,
    *,
    source: str,
    index_cache_dir: str | Path,
) -> pd.DataFrame:
    """指数取数：auto 走 sources.fetch_daily（baostock/akshare，带缓存）；cache 严格只读。"""
    raw = sources.fetch_daily(
        "sh000001",
        data_start.strftime("%Y%m%d"),
        end_ts.strftime("%Y%m%d"),
        asset="index",
        source="auto" if source == "auto" else "cache",
        cache_dir=index_cache_dir,
        validate=True,
    )
    if "date" not in raw.columns or "close" not in raw.columns:
        raise ValueError(
            f"指数数据缺少 date/close 列（来源 sources.fetch_daily，实际列：{list(raw.columns)}）"
        )
    frame = pd.DataFrame(
        {
            "date": pd.to_datetime(raw["date"]).astype("datetime64[ns]").to_numpy(),
            "market_close": pd.to_numeric(raw["close"], errors="raise").astype("float64").to_numpy(),
        }
    )
    return frame.reset_index(drop=True)


def _load_etf_for_cli(
    data_start: pd.Timestamp,
    end_ts: pd.Timestamp,
    *,
    source: str,
    etf_cache_dir: str | Path,
) -> pd.DataFrame:
    """ETF 取数：auto 走 fund_data.fetch_etf_qfq_baostock（带缓存）；cache 严格只读本地 CSV。"""
    if source == "auto":
        return fund_data.fetch_etf_qfq_baostock(
            "510300",
            data_start.strftime("%Y%m%d"),
            end_ts.strftime("%Y%m%d"),
            cache_dir=etf_cache_dir,
        )
    path = Path(etf_cache_dir) / "sh510300.csv"
    if not path.is_file():
        raise ValueError(
            f"--source cache 需要现有 ETF 缓存，但文件不存在：{path}"
            "（auto 模式会尝试联网抓取并写缓存；cache 模式严格不触网）"
        )
    try:
        raw = pd.read_csv(path, encoding="utf-8-sig")
    except Exception as exc:  # noqa: BLE001
        raise ValueError(
            f"ETF 缓存文件无法读取：{path}（{type(exc).__name__}: {exc}）"
        ) from exc
    if raw.empty:
        raise ValueError(f"ETF 缓存文件为空：{path}")
    try:
        data_mod.validate_coverage(
            raw,
            data_start.strftime("%Y-%m-%d"),
            end_ts.strftime("%Y-%m-%d"),
        )
    except ValueError as exc:
        raise ValueError(
            f"--source cache：ETF 缓存不满足请求区间 "
            f"{data_start.strftime('%Y-%m-%d')} ~ {end_ts.strftime('%Y-%m-%d')}：{exc}"
        ) from exc
    mask = (pd.to_datetime(raw["date"]) >= data_start) & (pd.to_datetime(raw["date"]) <= end_ts)
    sliced = raw.loc[mask].reset_index(drop=True)
    if sliced.empty:
        raise ValueError(f"--source cache：ETF 缓存在请求区间内没有数据行：{path}")
    return sliced


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bubble.risk_study",
        description=(
            "Bubble 风控 overlay 验证 harness：510300 前复权暴露的 buy_hold / reduce_clear / "
            "clear_only 对照（设计 §9.7）。纯函数见 run_risk_overlay / run_buy_hold / "
            "compare_risk_study；本 CLI 负责取数与 JSON/摘要输出。"
        ),
    )
    parser.add_argument("--start", required=True, help="研究起始日，YYYYMMDD 或 YYYY-MM-DD（如 20150105）")
    parser.add_argument("--end", required=True, help="研究结束日，YYYYMMDD 或 YYYY-MM-DD（如 20250331）")
    parser.add_argument(
        "--risk-config",
        default=None,
        help="风控阈值 JSON（默认 config/risk_rules.json；load_risk_config 校验）",
    )
    parser.add_argument("--json-out", default=None, help="把完整对比结果（含逐日/逐笔/episodes）写入该 JSON 路径")
    parser.add_argument(
        "--source",
        choices=("auto", "cache"),
        default="auto",
        help="auto=缓存优先/缺失时联网取数并写缓存；cache=严格只读现有缓存，不触网（默认 auto）",
    )
    parser.add_argument(
        "--warmup-start",
        default=None,
        help="预热起点（默认 start 前一年的 1 月 1 日，如 2015-01-05 → 2014-01-01）；index/ETF 需覆盖该起点",
    )
    parser.add_argument(
        "--breadth",
        default=str(DEFAULT_BREADTH_PATH),
        help=f"广度 CSV（date,up_count,limit_down_count,total；默认 {DEFAULT_BREADTH_PATH}）",
    )
    parser.add_argument(
        "--index-cache-dir",
        default=str(DEFAULT_INDEX_CACHE_DIR),
        help=(
            "sources 缓存根目录（其下 index/sh000001.csv；默认 data/cache）。"
            "仅 cache 模式强制要求覆盖；auto 模式缓存不覆盖时会联网重抓"
        ),
    )
    parser.add_argument(
        "--etf-cache-dir",
        default=str(DEFAULT_ETF_CACHE_DIR),
        help=(
            "ETF 缓存目录（其下 sh510300.csv；默认 data/cache/etf_bs）。"
            "cache 模式严格只读；auto 走 fund_data.fetch_etf_qfq_baostock"
        ),
    )
    parser.add_argument(
        "--initial-capital",
        type=float,
        default=DEFAULT_INITIAL_CAPITAL,
        help=f"初始资金（>0；默认 {DEFAULT_INITIAL_CAPITAL:g}）",
    )
    parser.add_argument(
        "--modes",
        nargs="+",
        choices=STUDY_MODES,
        default=list(STUDY_MODES),
        help="要比较的模式（默认全部：buy_hold reduce_clear clear_only）",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 入口：返回 0 成功、2 参数/数据/取数错误（错误信息写 stderr）。"""
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        config = load_risk_config(args.risk_config)
        start_ts = _parse_date_bound(args.start, "start_date")
        end_ts = _parse_date_bound(args.end, "end_date")
        if start_ts > end_ts:
            raise ValueError(
                f"start_date 晚于 end_date：{_iso(start_ts)} > {_iso(end_ts)}"
            )
        data_start = (
            _default_warmup_start(start_ts)
            if args.warmup_start is None
            else _parse_date_bound(args.warmup_start, "warmup_start")
        )
        if data_start > start_ts:
            raise ValueError(
                f"warmup_start 晚于 start_date：{_iso(data_start)} > {_iso(start_ts)}"
            )
        capital = _validate_initial_capital(args.initial_capital)

        index = _load_index_for_cli(
            data_start, end_ts, source=args.source, index_cache_dir=args.index_cache_dir
        )
        etf = _load_etf_for_cli(
            data_start, end_ts, source=args.source, etf_cache_dir=args.etf_cache_dir
        )
        breadth = _load_breadth_csv(args.breadth)
        comparison = compare_risk_study(
            index,
            breadth,
            etf,
            config,
            start_date=start_ts,
            end_date=end_ts,
            modes=tuple(args.modes),
            initial_capital=capital,
        )
        print(format_summary(comparison))
        if args.json_out:
            out_path = Path(args.json_out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(
                json.dumps(comparison, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                encoding="utf-8",
            )
            print(f"\nJSON 已写入：{out_path}")
        return 0
    except (ValueError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
