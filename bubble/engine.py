"""逐日撮合引擎：消费前复权价格 + StageConfig，产出回测结果。

职责边界
--------
本模块只做**撮合执行**：决定信号在哪一天、以哪个价格成交，并施加 A 股交易
约束（涨跌停不成交、停牌不成交、100 股整手、T+1）。它不解释 StageConfig 的
结构化条件表达式——那些字段是**声明式元数据**，本任务不解析表达式、不计算
MA / 突破等指标。

信号接口（固定）
----------------
``df`` 必须包含 ``signal`` 列，取值 ``1`` = 买入意图，``0`` = 卖出意图。
缺列或出现 0/1 以外的值一律 ``ValueError``，绝不静默退化为零成交。

Stage 4 收盘成交（用户 2026-12-21 21:25 决定）
----------------------------------------------
唯一合法 timing 为 ``收盘``（``stage.TIMINGS``）；旧成交时点分支已彻底
删除，传入立即 ``ValueError``。T 日收盘后评估，按当日
``close_qfq[T]`` 成交：

    ``signal==1``（未 latch、现金足够、可成交） -> T 日收盘价买入
    ``signal==0``（T+1 可卖、可成交）           -> T 日收盘价卖出（含止损/平仓）

``take_profit_price`` 仍为日内止盈：``high_qfq[T] >= tp`` 触发，成交价
``max(open_qfq[T], tp)``（高开越过止盈价按开盘价），先于当日收盘信号执行。
``stop_loss_price`` 仅保留列校验（NaN 或 >0），**已弃用、不再产生任何盘中
止损成交**；止损由 ``stop_loss`` 条件的收盘信号（signal==0）→ 收盘卖出承担。
不再有隔夜委托；被停牌、涨跌停拦截的订单当日作废，不顺延。

``signal_depends_on_close`` 声明
---------------------------------
该标志不属于 StageConfig 的 7 个固定字段，必须由调用方**显式**传给
``run_backtest``（bool）。省略 / None / 非 bool 均立即 ``ValueError``；
不从 ``df.attrs`` / stage 属性猜测，也不默认 False。``True`` + ``收盘`` 合法
（盘后固定价格交易），不再回退其他成交时点。

涨跌停阈值
----------
``LIMIT_THRESHOLDS`` 预留四档：沪深主板 9.7%（邢不行经验阈值）、ST 5%、
创业板/科创板 20%。默认取主板档；可用 ``board`` 列逐行切换，或用
``limit_threshold`` 参数整体覆盖。判定：成交价 >= 前收 * (1+阈值) 视为涨停
（不买）；<= 前收 * (1-阈值) 视为跌停（不卖）。

前收价与首行
------------
优先使用上游提供的 ``prev_close_qfq`` 列（已调整的前复权前收价）；否则用
``close_qfq.shift(1)`` 派生。若成交时缺少有效前收价（典型为首行收盘成交），
**显式报错**而不是当作"非涨停"放行，避免涨停被误买。

成本
----
本任务**不内置任何成本**。通过 ``cost_hook(trade) -> float`` 预留钩子：若传入，
每笔成交按返回值从现金中额外扣减。钩子收到的是成交记录的**副本**，无法改写
固定字段 ``date, side, price, shares``。Task 5 可据此接入成本模型。

可选盘中止盈 / 弃用止损价
-------------------------
输入 ``df`` 可含可选列 ``take_profit_price`` / ``stop_loss_price``（NaN = 当日
不挂单，非 NaN 且 <= 0 报 ValueError）。``take_profit_price`` 于每日收盘信号
处理之前检查（仅对 T+1 可卖份额）：``high_qfq >= take_profit_price`` 时按
``max(open_qfq, take_profit_price)`` 成交，走既有 ``_can_trade``（跌停/停牌
不卖）与 ``cost_hook``；成交后置 latch，其后 ``signal==1`` 不再触发任何买入
（含当日收盘），直到出现 ``signal==0`` 解除。``stop_loss_price`` 已弃用：只做
非正价格校验，不参与撮合，旧盘中止损语义删除（止损由收盘信号承担）。两列均
缺失时不启用止盈逻辑。

产出
----
``BacktestResult`` 固定字段：``daily_equity, trades, equity_curve, max_drawdown,
final_amount``；每笔成交固定字段：``date, side, price, shares``，``side`` 取
``"buy"`` / ``"sell"``。``equity_curve`` 为以日期为索引的 pandas Series。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pandas as pd

__all__ = [
    "LIMIT_THRESHOLDS",
    "LOT_SIZE",
    "INITIAL_CAPITAL",
    "BacktestResult",
    "run_backtest",
]

QFQ_COLUMNS = ("open_qfq", "high_qfq", "low_qfq", "close_qfq")
_OPTIONAL_PRICE_COLUMNS = ("take_profit_price", "stop_loss_price")
_REQUIRED_COLUMNS = {"date", "signal", *QFQ_COLUMNS}

LOT_SIZE = 100
INITIAL_CAPITAL = 100_000.0

# 涨跌停判定阈值（预留 ST / 创业板 / 科创板）
LIMIT_THRESHOLDS: dict[str, float] = {
    "main": 0.097,      # 沪深主板：邢不行经验阈值
    "ST": 0.05,
    "创业板": 0.20,
    "科创板": 0.20,
}


@dataclass(frozen=True)
class BacktestResult:
    """撮合结果；字段集合由计划锁定，Task 5/6 按此消费。"""

    daily_equity: pd.DataFrame
    trades: list[dict[str, Any]]
    equity_curve: pd.Series
    max_drawdown: float
    final_amount: float


# --------------------------------------------------------------- helpers


def _prepare(df: pd.DataFrame) -> pd.DataFrame:
    """校验必需列与信号取值、按日期排序、派生前收复权价（不动原始对象）。"""
    missing = _REQUIRED_COLUMNS - set(df.columns)
    if missing:
        raise ValueError(f"缺少必需列：{sorted(missing)}")
    if df.empty:
        raise ValueError("输入 DataFrame 为空，无法撮合")

    out = df.copy()
    out["date"] = pd.to_datetime(out["date"])
    # 脏价格显式报错，不静默 coerce 成 NaN 后跳过成交
    for col in QFQ_COLUMNS:
        out[col] = pd.to_numeric(out[col], errors="raise")
    out["signal"] = pd.to_numeric(out["signal"], errors="raise")
    if out["signal"].isna().any():
        raise ValueError("signal 列存在缺失值，只允许 0/1")
    invalid = sorted(set(out["signal"].unique()) - {0, 1})
    if invalid:
        raise ValueError(f"signal 列只允许 0/1，发现非法值：{invalid}")

    out = out.sort_values("date").reset_index(drop=True)
    # 可选盘中止盈/止损价：NaN 合法（当日不挂单），非 NaN 且 <= 0 显式报错
    for col in _OPTIONAL_PRICE_COLUMNS:
        if col in out.columns:
            values = pd.to_numeric(out[col], errors="raise")
            if (values.notna() & (values <= 0.0)).any():
                raise ValueError(f"{col} 列存在非正价格（必须 > 0 或为 NaN）")
            out[f"_{col}"] = values
    if "prev_close_qfq" in out.columns:
        out["_prev_close_qfq"] = pd.to_numeric(out["prev_close_qfq"],
                                               errors="raise")
    else:
        out["_prev_close_qfq"] = out["close_qfq"].shift(1)
    return out


def _require_close_timing(timing: Any, field: str) -> str:
    """Stage 4 仅允许 ``收盘``；旧成交时点值显式拒绝。"""
    if not isinstance(timing, str) or timing != "收盘":
        raise ValueError(f"{field} 非法值 {timing!r}；只允许 '收盘'")
    return timing


def _resolve_close_dependence(explicit: bool | None) -> bool:
    """收盘成交仍须显式声明信号是否依赖收盘价；None / 非 bool 一律拒绝。

    ``True`` + 收盘 合法（盘后固定价格交易）：返回值只表示声明本身，
    不再改变成交时点。
    """
    if explicit is None:
        raise ValueError(
            "收盘成交必须显式传入 signal_depends_on_close 布尔值；"
            "不得依赖默认值或从 df/stage 猜测"
        )
    if not isinstance(explicit, bool):
        raise ValueError(
            "signal_depends_on_close 必须是 bool，收到 "
            f"{type(explicit).__name__}"
        )
    return explicit


def _threshold_for_row(
    df: pd.DataFrame,
    i: int,
    limit_threshold: float | None,
) -> float:
    """逐行涨跌停阈值：显式覆盖 > board 列 > 主板默认。"""
    if limit_threshold is not None:
        return float(limit_threshold)
    board = df["board"].iloc[i] if "board" in df.columns else None
    if isinstance(board, str) and board in LIMIT_THRESHOLDS:
        return LIMIT_THRESHOLDS[board]
    return LIMIT_THRESHOLDS["main"]


def _is_suspended(df: pd.DataFrame, i: int) -> bool:
    """成交量为 0 / 缺失视为停牌。"""
    if "volume" not in df.columns:
        return False
    volume = df["volume"].iloc[i]
    return bool(pd.isna(volume)) or float(volume) <= 0.0


def _can_trade(
    df: pd.DataFrame,
    i: int,
    price: float,
    *,
    is_buy: bool,
    limit_threshold: float | None,
) -> bool:
    """涨跌停 / 停牌 / 价格异常过滤；前收缺失时显式报错而非放行。"""
    if _is_suspended(df, i):
        return False
    if pd.isna(price) or price <= 0.0:
        raise ValueError(f"第 {i} 行成交价格无效：{price!r}")
    prev = df["_prev_close_qfq"].iloc[i]
    if pd.isna(prev) or prev <= 0.0:
        raise ValueError(
            f"第 {i} 行缺少有效前复权前收价，无法判定涨跌停；"
            "请提供 prev_close_qfq 列，或避免首行收盘成交"
        )
    threshold = _threshold_for_row(df, i, limit_threshold)
    if is_buy:
        return price < prev * (1.0 + threshold)
    return price > prev * (1.0 - threshold)


def _available_shares(lots: list[list[int | float]], i: int) -> int:
    """T+1：仅买入日 < 当日 的份额可卖。"""
    return sum(int(s) for day, s in lots if int(day) < i)


def _buy(
    i: int,
    price: float,
    cash: float,
    lots: list[list[int | float]],
    trades: list[dict[str, Any]],
    date: pd.Timestamp,
    cost_hook: Callable[[dict[str, Any]], float] | None,
) -> float:
    """满仓买入，股数取 100 的整数倍且不透支现金。"""
    if cash <= 0.0:
        return cash
    shares = int(cash // (price * LOT_SIZE)) * LOT_SIZE
    if shares <= 0:
        return cash
    trade: dict[str, Any] = {
        "date": date,
        "side": "buy",
        "price": float(price),
        "shares": shares,
    }
    cash -= shares * price
    if cost_hook is not None:
        cash -= float(cost_hook(dict(trade)))  # 传副本，保护固定字段
    trades.append(trade)
    lots.append([i, shares])
    return cash


def _sell(
    i: int,
    price: float,
    cash: float,
    lots: list[list[int | float]],
    trades: list[dict[str, Any]],
    date: pd.Timestamp,
    cost_hook: Callable[[dict[str, Any]], float] | None,
) -> float:
    """卖出可卖筹码：仅买入日 < 当日 的份额（T+1），先买先卖。"""
    available = _available_shares(lots, i)
    if available <= 0:
        return cash
    remaining = available
    kept: list[list[int | float]] = []
    for day, size in lots:
        size = int(size)
        if int(day) < i and remaining > 0:
            taken = min(size, remaining)
            remaining -= taken
            size -= taken
        if size > 0:
            kept.append([day, size])
    lots[:] = kept

    trade: dict[str, Any] = {
        "date": date,
        "side": "sell",
        "price": float(price),
        "shares": available,
    }
    cash += available * price
    if cost_hook is not None:
        cash -= float(cost_hook(dict(trade)))  # 传副本，保护固定字段
    trades.append(trade)
    return cash


# --------------------------------------------------------------- public API


def run_backtest(
    df: pd.DataFrame,
    stage: Any,
    *,
    signal_depends_on_close: bool | None = None,
    cost_hook: Callable[[dict[str, Any]], float] | None = None,
    initial_capital: float = INITIAL_CAPITAL,
    limit_threshold: float | None = None,
) -> BacktestResult:
    """在前复权日线上逐日撮合，返回 BacktestResult。

    Args:
        df: 含 ``date, open_qfq, high_qfq, low_qfq, close_qfq, signal`` 的日线；
            ``signal`` 为 1(买)/0(卖)，可选 ``volume`` / ``board`` /
            ``prev_close_qfq`` / ``take_profit_price`` / ``stop_loss_price``。
        stage: ``StageConfig``，只用其 ``entry_timing`` / ``exit_timing``；
            两者都必须为 ``收盘``（旧 timing 报错）；条件字段为声明式元数据，
            不参与撮合。
        signal_depends_on_close: 信号是否依赖当日收盘价。**必须显式传入
            bool**；``True`` + ``收盘`` 合法（盘后固定价格交易），不再回退。
            省略 / None / 非 bool 均 ``ValueError``。
        cost_hook: 可选成本回调 ``(trade_copy) -> cost``；本任务默认无成本。
        initial_capital: 初始资金，默认 10 万元。
        limit_threshold: 覆盖涨跌停阈值；默认按 ``board`` 列/主板档选取。
    """
    work = _prepare(df)
    # Stage 4：唯一合法 timing 为 收盘；旧成交时点分支彻底删除。
    _require_close_timing(getattr(stage, "entry_timing", None), "entry_timing")
    _require_close_timing(getattr(stage, "exit_timing", None), "exit_timing")
    # 声明仍须显式 bool；True + 收盘 合法，不再改变成交时点。
    _resolve_close_dependence(signal_depends_on_close)
    signals = work["signal"].astype(int).tolist()

    cash = float(initial_capital)
    lots: list[list[int | float]] = []  # [买入日索引, 股数]
    trades: list[dict[str, Any]] = []
    latch = False  # 盘中止盈离场后冻结买入，signal==0 才解除
    take_profit = (
        work["_take_profit_price"] if "_take_profit_price" in work.columns
        else None
    )
    # ``stop_loss_price`` 已弃用：_prepare 仍校验非正价格，但撮合不再读取它。
    daily: list[dict[str, Any]] = []

    for i in range(len(work)):
        date = work["date"].iloc[i]
        open_price = float(work["open_qfq"].iloc[i])
        close_price = float(work["close_qfq"].iloc[i])

        # 1) 盘中止盈（仅 take_profit_price；仅对 T+1 可卖份额生效，先于收盘信号）
        #    stop_loss_price 已弃用、不产生盘中止损；止损由收盘 signal==0 承担。
        if _available_shares(lots, i) > 0:
            high_price = float(work["high_qfq"].iloc[i])
            tp_price = (
                float(take_profit.iloc[i]) if take_profit is not None
                else float("nan")
            )
            if (
                not pd.isna(tp_price)
                and not pd.isna(high_price)
                and high_price >= tp_price
            ):
                fill_price = max(open_price, tp_price)
                if _can_trade(
                    work, i, fill_price, is_buy=False,
                    limit_threshold=limit_threshold,
                ):
                    cash = _sell(i, fill_price, cash, lots, trades, date,
                                 cost_hook)
                    latch = True

        # 2) 今日收盘信号：1=收盘买，0=收盘卖（含止损/平仓）；T+1 由 _sell 约束。
        #    不再有隔夜订单；被拦截的订单当日作废，次日重评。
        if signals[i] == 1:
            if not latch:
                if cash > 0.0 and _can_trade(
                    work, i, close_price, is_buy=True,
                    limit_threshold=limit_threshold,
                ):
                    cash = _buy(i, close_price, cash, lots, trades, date,
                                cost_hook)
        else:
            latch = False
            if _available_shares(lots, i) > 0 and _can_trade(
                work, i, close_price, is_buy=False,
                limit_threshold=limit_threshold,
            ):
                cash = _sell(i, close_price, cash, lots, trades, date,
                             cost_hook)

        # 3) 收盘盯市
        shares = sum(int(s) for _, s in lots)
        market_value = shares * close_price if not pd.isna(close_price) else 0.0
        daily.append({
            "date": date,
            "cash": cash,
            "shares": shares,
            "close_qfq": close_price,
            "market_value": market_value,
            "equity": cash + market_value,
        })

    index = pd.Index([row["date"] for row in daily], name="date")
    curve = pd.Series(
        [row["equity"] for row in daily], index=index, name="equity", dtype=float
    )
    daily_equity = pd.DataFrame(daily)

    peak = float(initial_capital)
    max_drawdown = 0.0
    for value in curve:
        peak = max(peak, float(value))
        if peak > 0.0:
            max_drawdown = max(max_drawdown, (peak - float(value)) / peak)

    final_amount = float(curve.iloc[-1]) if not curve.empty else float(initial_capital)

    return BacktestResult(
        daily_equity=daily_equity,
        trades=trades,
        equity_curve=curve,
        max_drawdown=max_drawdown,
        final_amount=final_amount,
    )
