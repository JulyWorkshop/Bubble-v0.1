"""多标的组合回测：按目标权重与日历再平衡，产出与单标的引擎一致的 BacktestResult。

职责边界
--------
本模块做**组合层资金分配与调仓**：给定若干标的的前复权日线与目标权重，
在共同交易日历上逐日盯市，并在再平衡信号日的下一交易日开盘执行整手调仓。
不做信号生成、不拉取数据、不修改调用方传入的 ``data`` / ``weights``。

规则摘要
--------
- 交易日历 = 所有**正权重**标的 ``date`` 的并集升序（``data`` 中多出的非权重
  标的/零权重标的日期不进入日历，不影响期间末端判定）；收盘 ``close_qfq`` 按
  日历 forward-fill 用于盯市；某标的当日有行才可交易（缺行则跳过其订单、持仓不变）。
- 期间末端判定：某日 t 与下一交易日 t+1 的周期键不同（``M``=(year, month)、
  ``Q``=(year, quarter)、``W``=ISO (year, week)、``D``=每个交易日），
  则 t 为信号日，**t+1 开盘**执行调仓；``rebalance=None`` 仅首次建仓。
- 首次建仓在日历首日开盘执行一次调仓（无卖出）。
- 开盘调仓：``equity_open = cash + Σ shares[c] * (今日可交易 ? open_qfq : 上一交易日收盘)``；
  ``target_shares = floor(w[c] * equity_open / (price * 100)) * 100``；不可交易标的保持现股数。
  先卖后买；买入所需现金（含成本）超过可用现金时按现金比例缩放整手股数
  （迭代 ``scale *= cash / needed``，最多 50 次），确保现金永不为负。
- 每笔成交：``{"date", "side", "price", "shares", "code"}``，前 4 个为 canonical
  固定字段、``code`` 为组合层追加；成本由 ``trade_cost`` 计算并即时从现金扣减。
- 成本参数默认使用 ``bubble.cost.DEFAULT_PARAMS``（保守上限，不可调低）。
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping
from typing import Any

import pandas as pd

from bubble.cost import DEFAULT_PARAMS, CostParams, trade_cost
from bubble.engine import INITIAL_CAPITAL, LOT_SIZE, BacktestResult

__all__ = [
    "normalize_weights",
    "run_portfolio_backtest",
]

_REQUIRED_COLUMNS = ("date", "open_qfq", "close_qfq")
_VALID_REBALANCE = (None, "D", "W", "M", "Q")
_MAX_SCALE_ITER = 50


# --------------------------------------------------------------- weights


def normalize_weights(weights: Mapping[str, float]) -> dict[str, float]:
    """校验并归一化目标权重，返回按输入顺序、和为 1 的新 dict。

    规则：非空；每个值为有限数值且 >= 0；至少一个 > 0；否则 ``ValueError``
    （负值/非有限值点名问题 key）。
    """
    if not isinstance(weights, Mapping):
        raise ValueError(
            f"weights 必须是 Mapping，收到 {type(weights).__name__}"
        )
    if not weights:
        raise ValueError("weights 不能为空")

    cleaned: dict[str, float] = {}
    for code, raw in weights.items():
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise ValueError(
                f"权重 {code!r} 不是数值：{raw!r}"
            ) from None
        if not math.isfinite(value):
            raise ValueError(
                f"权重 {code!r} 必须是有限数值，收到 {raw!r}"
            )
        if value < 0.0:
            raise ValueError(f"权重 {code!r} 不能为负：{value!r}")
        cleaned[code] = value

    total = sum(cleaned.values())
    if total <= 0.0:
        raise ValueError("weights 至少需要一个正的权重")
    return {code: value / total for code, value in cleaned.items()}


# --------------------------------------------------------------- helpers


def _period_key(date: pd.Timestamp, rebalance: str):
    """返回日期在指定再平衡模式下的周期键。"""
    if rebalance == "D":
        return date.date()
    if rebalance == "W":
        iso = date.isocalendar()
        return (iso[0], iso[1])
    if rebalance == "M":
        return (date.year, date.month)
    if rebalance == "Q":
        return (date.year, (date.month - 1) // 3 + 1)
    raise ValueError(f"非法 rebalance 模式：{rebalance!r}")


def _prepare_frames(
    data: Mapping[str, pd.DataFrame],
    calendar_codes: Collection[str],
) -> tuple[dict[str, pd.DataFrame], list[pd.Timestamp]]:
    """校验每个标的 frame 并返回副本；日历仅取 ``calendar_codes`` 的 date 并集升序。"""
    frames: dict[str, pd.DataFrame] = {}
    all_dates: set[pd.Timestamp] = set()
    calendar_set = set(calendar_codes)
    for code, df in data.items():
        if not isinstance(df, pd.DataFrame):
            raise ValueError(
                f"标的 {code!r} 的数据必须是 DataFrame，收到 {type(df).__name__}"
            )
        if df.empty:
            raise ValueError(f"标的 {code!r} 的 DataFrame 为空")
        missing = [col for col in _REQUIRED_COLUMNS if col not in df.columns]
        if missing:
            raise ValueError(f"标的 {code!r} 缺少必需列：{missing}")

        work = df.loc[:, list(_REQUIRED_COLUMNS)].copy()
        work["date"] = pd.to_datetime(work["date"])
        work["open_qfq"] = pd.to_numeric(work["open_qfq"], errors="raise")
        work["close_qfq"] = pd.to_numeric(work["close_qfq"], errors="raise")
        work = work.sort_values("date", kind="mergesort").reset_index(drop=True)
        frames[code] = work
        if code in calendar_set:
            all_dates.update(work["date"].tolist())

    calendar = sorted(all_dates)
    return frames, calendar


def _check_open_price(code: str, day: pd.Timestamp, price: float) -> float:
    """开盘成交价必须为正的有限数。"""
    if not math.isfinite(price) or price <= 0.0:
        raise ValueError(
            f"标的 {code!r} 在 {day} 的开盘价无效：{price!r}"
        )
    return float(price)


def _execute_buys(
    buys: list[tuple[str, int, float]],
    cash: float,
    day: pd.Timestamp,
    shares: dict[str, int],
    trades: list[dict[str, Any]],
    cost_params: CostParams | Mapping[str, float] | None,
) -> float:
    """执行买单：全买 → 按现金比例缩放整手（最多 50 次）→ 逐笔保底。

    返回成交后的现金（保证 >= 0）。
    """

    def make_plan(scale: float) -> list[tuple[str, int, float, dict[str, Any], float]]:
        plan: list[tuple[str, int, float, dict[str, Any], float]] = []
        for code, desire, price in buys:
            qty = int(math.floor(desire * scale / LOT_SIZE)) * LOT_SIZE
            if qty <= 0:
                continue
            trade: dict[str, Any] = {
                "date": day,
                "side": "buy",
                "price": float(price),
                "shares": int(qty),
                "code": code,
            }
            cost = float(trade_cost(trade, cost_params)["total"])
            plan.append((code, int(qty), float(price), trade, cost))
        return plan

    def needed_of(plan: list[tuple[str, int, float, dict[str, Any], float]]) -> float:
        return sum(qty * price + cost for _, qty, price, _, cost in plan)

    scale = 1.0
    chosen: list[tuple[str, int, float, dict[str, Any], float]] | None = None
    for _ in range(_MAX_SCALE_ITER):
        plan = make_plan(scale)
        if not plan:
            chosen = []
            break
        needed = needed_of(plan)
        if needed <= cash:
            chosen = plan
            break
        if cash <= 0.0:
            chosen = []
            break
        scale *= cash / needed

    if chosen is None:
        # 50 次缩放仍未收敛：按权重顺序逐笔尝试可负担的整手，确保现金非负
        chosen = []
        available = cash
        for code, desire, price in buys:
            qty = int(desire)
            while qty > 0:
                trade = {
                    "date": day,
                    "side": "buy",
                    "price": float(price),
                    "shares": int(qty),
                    "code": code,
                }
                cost = float(trade_cost(trade, cost_params)["total"])
                if qty * price + cost <= available:
                    chosen.append((code, int(qty), float(price), trade, cost))
                    available -= qty * price + cost
                    break
                qty -= LOT_SIZE

    total = needed_of(chosen)
    if total > cash:
        # 理论上的保底：只保留现金可负担的前序订单
        affordable: list[tuple[str, int, float, dict[str, Any], float]] = []
        remaining = cash
        for item in chosen:
            amount = item[1] * item[2] + item[4]
            if amount <= remaining:
                affordable.append(item)
                remaining -= amount
        chosen = affordable
        total = needed_of(chosen)

    for code, qty, _price, trade, _cost in chosen:
        shares[code] += qty
        trades.append(trade)
    return cash - total


# --------------------------------------------------------------- public API


def run_portfolio_backtest(
    data: Mapping[str, pd.DataFrame],
    weights: Mapping[str, float],
    *,
    initial_capital: float = INITIAL_CAPITAL,
    rebalance: str | None = "M",
    cost_params: CostParams | Mapping[str, float] | None = None,
) -> BacktestResult:
    """多标的组合回测：目标权重 + 日历再平衡 + A 股整手与成本。

    Args:
        data: ``{code: DataFrame}``，每个 frame 至少含 ``date, open_qfq,
            close_qfq``；不要求按日期排序，不会被修改。``data`` 可含未出现在
            ``weights`` 或权重为 0 的额外标的（仍校验其 frame 合法性，但其
            日期不进入交易日历）。
        weights: ``{code: weight}``，须非空、key 均在 ``data`` 中、值为有限
            非负数且不全为 0；内部按和归一化，顺序保留。交易日历只取归一化后
            权重 > 0 的标的日期并集。
        initial_capital: 初始现金，必须 > 0；默认 10 万元。
        rebalance: ``None | "D" | "W" | "M" | "Q"``，默认 ``"M"``（月末信号、
            下一交易日开盘执行）；``None`` 仅首次建仓。
        cost_params: ``CostParams`` / 费率 dict / None（默认保守费率）。

    Returns:
        ``BacktestResult``：``daily_equity`` 列固定为 ``date, cash,
        market_value, equity``；``trades`` 按日期顺序、同日先卖后买，每笔
        含 canonical 字段 ``date, side, price, shares`` 与追加的 ``code``；
        ``equity_curve`` 为日期索引的 ``equity`` Series；``max_drawdown`` 与
        ``bubble.engine`` 相同的峰值回撤算法。
    """
    if rebalance not in _VALID_REBALANCE:
        raise ValueError(
            "rebalance 必须是 None/'D'/'W'/'M'/'Q' 之一，"
            f"收到 {rebalance!r}"
        )
    if not isinstance(data, Mapping):
        raise ValueError(
            f"data 必须是 Mapping，收到 {type(data).__name__}"
        )
    if not data:
        raise ValueError("data 不能为空")

    try:
        capital = float(initial_capital)
    except (TypeError, ValueError):
        raise ValueError(
            f"initial_capital 必须是数值，收到 {initial_capital!r}"
        ) from None
    if not math.isfinite(capital) or capital <= 0.0:
        raise ValueError(
            f"initial_capital 必须为有限正数，收到 {initial_capital!r}"
        )

    if cost_params is not None and not isinstance(cost_params, (CostParams, Mapping)):
        raise TypeError(
            "cost_params 必须是 CostParams / Mapping / None，"
            f"收到 {type(cost_params).__name__}"
        )
    params: CostParams | Mapping[str, float] | None = (
        DEFAULT_PARAMS if cost_params is None else cost_params
    )

    norm = normalize_weights(weights)
    unknown = [code for code in norm if code not in data]
    if unknown:
        raise ValueError(
            f"weights 含未知代码（不在 data 中）：{unknown}"
        )

    calendar_codes = [code for code, weight in norm.items() if weight > 0.0]
    frames, calendar = _prepare_frames(data, calendar_codes)

    # 预构建每标的 {date: (open, close)}
    rows_by_code: dict[str, dict[pd.Timestamp, tuple[float, float]]] = {}
    for code, work in frames.items():
        rows_by_code[code] = {
            day: (float(open_p), float(close_p))
            for day, open_p, close_p in zip(
                work["date"].tolist(),
                work["open_qfq"].tolist(),
                work["close_qfq"].tolist(),
            )
        }

    weighted_codes = list(norm.keys())
    shares: dict[str, int] = {code: 0 for code in weighted_codes}
    last_close: dict[str, float] = {}
    cash = capital
    trades: list[dict[str, Any]] = []
    daily: list[dict[str, Any]] = []

    # 期间末端判定：t 与 t+1 周期键不同 → t 为信号日，t+1 开盘执行
    rebalance_at: set[int] = set()
    if rebalance is not None:
        for i in range(1, len(calendar)):
            if _period_key(calendar[i - 1], rebalance) != _period_key(
                calendar[i], rebalance
            ):
                rebalance_at.add(i)

    for i, day in enumerate(calendar):
        if i == 0 or i in rebalance_at:
            # 今日可交易标的及其开盘价
            open_today: dict[str, float] = {}
            for code in weighted_codes:
                row = rows_by_code[code].get(day)
                if row is not None:
                    open_today[code] = _check_open_price(code, day, row[0])

            # 开盘权益：可交易用今日开盘价，不可交易用上一交易日收盘 ffill
            equity_open = cash
            for code in weighted_codes:
                qty = shares[code]
                if qty <= 0:
                    continue
                if code in open_today:
                    ref_price = open_today[code]
                else:
                    previous = last_close.get(code)
                    if previous is None:
                        raise ValueError(
                            f"标的 {code!r} 在 {day} 缺少可用估值价格"
                        )
                    ref_price = previous
                equity_open += qty * ref_price

            # 目标股数：可交易按目标权重整手下取整；不可交易保持现股数
            targets: dict[str, int] = {}
            for code in weighted_codes:
                if code in open_today:
                    price = open_today[code]
                    targets[code] = (
                        int(
                            math.floor(
                                norm[code] * equity_open / (price * LOT_SIZE)
                            )
                        )
                        * LOT_SIZE
                    )
                else:
                    targets[code] = shares[code]

            # 先卖
            for code in weighted_codes:
                if code not in open_today:
                    continue
                diff = shares[code] - targets[code]
                if diff <= 0:
                    continue
                price = open_today[code]
                trade: dict[str, Any] = {
                    "date": day,
                    "side": "sell",
                    "price": float(price),
                    "shares": int(diff),
                    "code": code,
                }
                cost = float(trade_cost(trade, params)["total"])
                cash += diff * price - cost
                shares[code] -= diff
                trades.append(trade)

            # 后买（差额买入，超出可用现金时按比例缩放整手）
            buys: list[tuple[str, int, float]] = []
            for code in weighted_codes:
                if code not in open_today:
                    continue
                diff = targets[code] - shares[code]
                if diff > 0:
                    buys.append((code, int(diff), open_today[code]))
            if buys:
                cash = _execute_buys(buys, cash, day, shares, trades, params)

        # 收盘价前向填充更新（NaN 不覆盖上一有效收盘）
        for code in weighted_codes:
            row = rows_by_code[code].get(day)
            if row is not None:
                close_price = row[1]
                if pd.isna(close_price):
                    continue
                if not math.isfinite(close_price) or close_price <= 0.0:
                    raise ValueError(
                        f"标的 {code!r} 在 {day} 的收盘价无效：{close_price!r}"
                    )
                last_close[code] = float(close_price)

        # 收盘盯市
        market_value = 0.0
        for code in weighted_codes:
            qty = shares[code]
            if qty <= 0:
                continue
            close_ref = last_close.get(code)
            if close_ref is None:
                raise ValueError(f"标的 {code!r} 在 {day} 缺少收盘价，无法盯市")
            market_value += qty * close_ref

        daily.append({
            "date": day,
            "cash": float(cash),
            "market_value": float(market_value),
            "equity": float(cash + market_value),
        })

    daily_equity = pd.DataFrame(
        daily, columns=["date", "cash", "market_value", "equity"]
    )
    index = pd.Index([row["date"] for row in daily], name="date")
    curve = pd.Series(
        [row["equity"] for row in daily],
        index=index,
        name="equity",
        dtype=float,
    )

    peak = capital
    max_drawdown = 0.0
    for value in curve:
        value_f = float(value)
        peak = max(peak, value_f)
        if peak > 0.0:
            max_drawdown = max(max_drawdown, (peak - value_f) / peak)

    final_amount = float(curve.iloc[-1]) if not curve.empty else float(capital)

    return BacktestResult(
        daily_equity=daily_equity,
        trades=trades,
        equity_curve=curve,
        max_drawdown=max_drawdown,
        final_amount=final_amount,
    )
