"""Stage 4 共用绩效指标（权益曲线 / 年度表现 / FIFO 往返交易统计）。

设计 §6.5、§9 与 Controller 口径裁定（2026-12-21）：
- 总收益 = ``final_equity / initial_capital - 1``；
- 年化 = ``(1 + total_return) ** (365 / calendar_days) - 1``，
  ``calendar_days = (last_date - first_date).days + 1``（首尾自然日均计入）；
- 最大回撤为正幅度分数（0.107963 表示回撤 10.7963%）；running peak **以
  ``initial_capital`` 为起始基线**（期初虚拟点）：首日权益相对 initial 的下跌
  （例如 ETF 买入费用）也计入回撤；若最大回撤的峰就是初始基线，
  ``max_drawdown_peak_date`` 为 ``None``，``max_drawdown_trough_date`` 仍为实际谷值日；
  若峰来自实际某日（权益严格高于此前峰值），返回该实际日期。权益恰等于初始基线
  不算严格新高，峰仍记初始基线。最大回撤取首次达到最深幅度的位置；无回撤
  （``max_drawdown == 0.0``）时峰/谷日期均为 ``None``；
- 年化波动：日收益样本标准差（``ddof=1``）× ``sqrt(252)``。日收益序列含首日
  ``equity[0] / initial_capital - 1``，其后为 ``equity[t] / equity[t-1] - 1``；
  观察不足 2 个 → ``None``；前一日权益 <= 0 的不可定义收益不进入样本（正常
  无杠杆权益曲线不会出现）；
- Calmar = ``annualized_return / max_drawdown``（``max_drawdown > 0`` 且年化有定义）；
  零回撤 → ``None``；
- 年化边界：``1 + total_return <= 0``（本金全部损失或更差）→ 年化 ``-1.0``
  （按 -100% 封顶，不产生复数/NaN）；年化指数溢出（极短区间极高增长）→ ``None``；
- 所有输出均为严格 JSON 安全（有限 float / int / str / None），绝不输出 NaN/Inf；
- 输入校验一律 ``ValueError`` 并点名：``daily`` 必须是 DataFrame，含 ``date, equity``，
  非空、日期可解析、无重复、严格升序；equity 有限（允许 0 或负值以保持指标函数稳健，
  正常无杠杆回测不应出现负权益）；``initial_capital`` 为有限正数（拒绝 bool / 字符串）。

``yearly_performance``
----------------------
按自然年分组，每年返回
``year, start_date, end_date, start_equity, end_equity, return, max_drawdown, trading_days``：
- ``start_equity``：首年 = ``initial_capital``，之后 = 上一年最后一个权益行的权益；
- ``return = end_equity / start_equity - 1``（简单收益；``start_equity <= 0`` 时
  不定义 → ``None``）；
- ``max_drawdown``：以 ``start_equity`` 为起始基线的年内回撤（与全期口径一致；
  若起始权益 <= 0，则从年内首个正权益峰起算；无正峰 → 0.0）；
- ``trading_days`` = 该年权益行数；部分年（如 2025 截至 03-31）原样输出，不年化。
日期均为 ``YYYY-MM-DD`` 字符串；年度记录恰好包含上述 8 个键。

``round_trip_stats``
--------------------
输入 trades 至少含 ``code, side, price, shares``；``cost``（该笔费用金额）与
``date`` 可选。非空时校验：side 只能是 buy/sell；price 有限正数；shares 有限正数；
cost 有限非负；date 若存在须可解析。按 ``date`` 稳定升序（同一日期保持输入顺序；
无 date 列则保持输入顺序）逐笔处理，**按 code 分别 FIFO**：
- buy 入队（记录价格、剩余股数、剩余费用）；sell 由同一 code 的队首买单依次消耗；
  卖出数量超过可配对数量 → ``ValueError``（无效台账，点名行/code/可配对股数）；
- 每一段 (买单 lot, 卖出) 的匹配股数算 **1 笔完整往返**（与
  ``bubble.promotion`` 的 FIFO 完整平仓口径一致：部分卖出/一笔卖出穿多 lot 时
  每个匹配段各计 1 笔）；期末未卖出的买单（含部分卖出后的剩余）不计入、不报错；
- 单笔（净）盈亏 ``pnl = (卖价 - 买价) * 匹配股数 - 分摊买入费用 - 分摊卖出费用``；
  买入费用按匹配股数占 lot 剩余股数比例分摊，卖出费用按匹配股数占该笔卖出股数
  比例分摊；``cost`` 缺列视为 0（即毛盈亏）；
- ``return = pnl / (买入成交额 + 分摊买入费用)``（净收益 / 含买入费用的成本）；
- 盈亏绝对值在 ``1e-9 × max(1, 买入成交额, 卖出成交额)`` 容差内视为 0（保本，
  既非盈利也非亏损），避免浮点噪声把保本交易误记为盈/亏。

返回键（至少包含 ``round_trips, win_rate, avg_profit, avg_return``）::

    {
      "round_trips": int,          # 完整往返笔数
      "wins": int,                 # pnl > 0 的笔数
      "losses": int,               # pnl < 0 的笔数
      "win_rate": float | None,    # wins / round_trips；0 笔 → None
      "total_profit": float,       # 全部往返净盈亏之和
      "avg_profit": float,         # 平均每笔净盈亏；0 笔 → 0.0
      "avg_return": float,         # 平均每笔净收益率；0 笔 → 0.0
      "profit_factor": float | None,  # 盈利总额 / 亏损总额绝对值；无亏损 → None；
                                      # 有亏损但无盈利 → 0.0；0 笔 → None
    }

空 trades（无列或 0 行）→ 上述 0/None 统计，不报错、不校验列。
"""

from __future__ import annotations

import math
from collections import deque
from typing import Any

import numpy as np
import pandas as pd

__all__ = ["performance_metrics", "yearly_performance", "round_trip_stats"]

_TRADING_DAYS_PER_YEAR = 252.0
_CALENDAR_DAYS_PER_YEAR = 365.0
_PNL_EPS = 1e-9
_SHARE_EPS = 1e-9


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------


def _iso(day: pd.Timestamp) -> str:
    """Timestamp → ``YYYY-MM-DD``（不依赖平台 strftime 的补零行为）。"""
    return f"{int(day.year):04d}-{int(day.month):02d}-{int(day.day):02d}"


def _validate_initial_capital(value: Any, name: str = "initial_capital") -> float:
    """initial_capital 必须是有限正数；拒绝 bool 与字符串（不静默强转）。"""
    if isinstance(value, (bool, np.bool_)):
        raise ValueError(f"{name} 必须为有限正数（不能是 bool），实际值 {value!r}")
    if isinstance(value, (str, bytes)):
        raise ValueError(f"{name} 必须为有限正数（不能是字符串），实际值 {value!r}")
    try:
        capital = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} 必须为有限正数，实际值 {value!r}") from None
    if not math.isfinite(capital) or capital <= 0.0:
        raise ValueError(f"{name} 必须为有限正数，实际值 {value!r}")
    return capital


def _parse_date_series(series: pd.Series) -> pd.DatetimeIndex:
    """把一列日期解析为无时区的 ``datetime64[ns]`` 日粒度索引（非法 → NaT）。"""
    if pd.api.types.is_datetime64_any_dtype(series.dtype):
        parsed = pd.to_datetime(series, errors="coerce")
    else:
        text = series.astype("string").str.strip()
        parsed = pd.to_datetime(text, format="mixed", errors="coerce")
    if getattr(parsed.dt, "tz", None) is not None:
        parsed = parsed.dt.tz_localize(None)
    parsed = parsed.dt.normalize().astype("datetime64[ns]")
    return pd.DatetimeIndex(parsed)


def _validate_daily(daily: Any, initial_capital: Any) -> tuple[pd.DatetimeIndex, np.ndarray, float]:
    """校验 daily 与 initial_capital，返回 (日期索引, equity ndarray, 资金)。"""
    capital = _validate_initial_capital(initial_capital)
    if not isinstance(daily, pd.DataFrame):
        raise ValueError(f"daily 必须是 pandas.DataFrame，实际为 {type(daily).__name__}")
    missing = [column for column in ("date", "equity") if column not in daily.columns]
    if missing:
        raise ValueError(f"daily 缺少必需列：{', '.join(missing)}（需 date, equity）")
    if daily.empty:
        raise ValueError("daily 为空：至少需要 1 行权益数据（date, equity）")

    work = daily.reset_index(drop=True)
    dates = _parse_date_series(work["date"])

    bad_date = np.asarray(pd.isna(dates), dtype=bool)
    if bad_date.any():
        row = int(np.flatnonzero(bad_date)[0])
        raise ValueError(
            f"daily 第 {row + 1} 行：date 无法解析：{work['date'].iloc[row]!r}"
            "（需 YYYY-MM-DD 或可解析日期）"
        )
    duplicated = np.asarray(dates.duplicated(keep=False), dtype=bool)
    if duplicated.any():
        row = int(np.flatnonzero(duplicated)[0])
        raise ValueError(f"daily 的 date 有重复：{_iso(dates[row])}（同一日期出现多次）")
    if len(dates) > 1 and not dates.is_monotonic_increasing:
        decreasing = np.asarray(dates[1:] <= dates[:-1], dtype=bool)
        row = 1 + int(np.flatnonzero(decreasing)[0])
        raise ValueError(
            f"daily 的 date 必须严格升序：第 {row + 1} 行 {_iso(dates[row])} "
            f"不晚于上一行 {_iso(dates[row - 1])}"
        )

    raw_equity = work["equity"]
    numeric = pd.to_numeric(raw_equity, errors="coerce")
    equity = numeric.to_numpy(dtype="float64", copy=True)
    bad_equity = ~np.isfinite(equity)
    if bad_equity.any():
        row = int(np.flatnonzero(bad_equity)[0])
        raise ValueError(
            f"daily 第 {row + 1} 行：equity 必须为有限数值，实际值 {raw_equity.iloc[row]!r}"
        )
    return dates, equity, capital


def _annualize_return(total_return: float, calendar_days: int) -> float | None:
    """年化收益（365 自然日）；0 天/溢出 → None；1+total<=0 → -1.0。

    ``calendar_days`` 为含首尾自然日的天数（``(last - first).days + 1``）。
    """
    if calendar_days <= 0:  # pragma: no cover - 非空 daily 至少 1 个自然日
        return None
    growth = 1.0 + float(total_return)
    if not math.isfinite(growth):
        return None
    if growth <= 0.0:
        return -1.0
    try:
        annualized = growth ** (_CALENDAR_DAYS_PER_YEAR / float(calendar_days)) - 1.0
    except OverflowError:
        return None
    if not math.isfinite(annualized):
        return None
    return float(annualized)


def _max_drawdown_details(
    values: np.ndarray,
    dates: pd.DatetimeIndex,
    *,
    start_equity: float,
) -> dict[str, Any]:
    """以 ``start_equity`` 为起始基线的最大回撤（正幅度分数）及峰/谷日期。

    峰日期为 ``None`` 表示峰就是起始基线；谷日期为首次达到最深回撤的实际日期；
    无回撤（0.0）时峰/谷均为 ``None``。起始权益 <= 0 时在首个正权益峰出现前
    不计算相对回撤（仅年度边界可能用到；全期 initial_capital 恒 > 0）。
    """
    peak = float(start_equity)
    peak_date: str | None = None
    max_drawdown = 0.0
    max_peak_date: str | None = None
    max_trough_date: str | None = None
    for raw_value, day in zip(values, dates):
        value = float(raw_value)
        if value > peak:
            peak = value
            peak_date = _iso(day)
        if peak > 0.0:
            drawdown = (peak - value) / peak
            if math.isfinite(drawdown) and drawdown > max_drawdown:
                max_drawdown = float(drawdown)
                max_peak_date = peak_date
                max_trough_date = _iso(day)
    if max_drawdown == 0.0:
        return {"max_drawdown": 0.0, "peak_date": None, "trough_date": None}
    return {
        "max_drawdown": float(max_drawdown),
        "peak_date": max_peak_date,
        "trough_date": max_trough_date,
    }


def _daily_returns(
    equity: np.ndarray,
    initial_capital: float,
) -> np.ndarray:
    """日收益：首日相对 initial_capital，其后相邻权益行；不可定义处为 NaN。

    ``prev <= 0`` 时（本金归零/负权益后的下一行）收益不可定义 → NaN，由调用方剔除。
    """
    count = len(equity)
    returns = np.full(count, np.nan, dtype="float64")
    if count == 0:  # pragma: no cover - 上游已拒绝空 daily
        return returns
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        returns[0] = equity[0] / float(initial_capital) - 1.0
        for position in range(1, count):
            previous = float(equity[position - 1])
            if previous > 0.0:
                returns[position] = float(equity[position]) / previous - 1.0
    finite = np.isfinite(returns)
    returns[~finite] = np.nan
    return returns


# ---------------------------------------------------------------------------
# performance_metrics
# ---------------------------------------------------------------------------


def performance_metrics(daily: pd.DataFrame, initial_capital: float) -> dict[str, Any]:
    """全期权益曲线绩效指标（口径见模块文档）。

    Args:
        daily: 至少含 ``date, equity`` 的 DataFrame；按日期严格升序、无重复、非空；
            额外列（cash/market_value 等）忽略。
        initial_capital: 有限正数；作为总收益基数、回撤起始基线、首日收益基数。

    Returns:
        严格 JSON 安全 dict，键：``initial_capital, final_equity, total_return,
        annualized_return, max_drawdown, max_drawdown_peak_date,
        max_drawdown_trough_date, annualized_volatility, calmar, trading_days,
        calendar_days, start_date, end_date``。

    Raises:
        ValueError: daily / initial_capital 非法时（点名行/列/实际值）。
    """
    dates, equity, capital = _validate_daily(daily, initial_capital)
    count = len(equity)
    start_date = _iso(dates[0])
    end_date = _iso(dates[-1])
    calendar_days = int((dates[-1] - dates[0]).days) + 1
    final_equity = float(equity[-1])
    total_return = final_equity / capital - 1.0
    if not math.isfinite(total_return):
        raise ValueError(
            f"无法计算有限总收益：final_equity={final_equity!r}, initial_capital={capital!r}"
        )
    annualized_return = _annualize_return(total_return, calendar_days)

    drawdown = _max_drawdown_details(equity, dates, start_equity=capital)
    max_drawdown = float(drawdown["max_drawdown"])

    returns = _daily_returns(equity, capital)
    observed = returns[np.isfinite(returns)]
    annualized_volatility: float | None = None
    if len(observed) >= 2:
        volatility = float(np.std(observed, ddof=1) * math.sqrt(_TRADING_DAYS_PER_YEAR))
        if math.isfinite(volatility):
            annualized_volatility = volatility

    calmar: float | None = None
    if annualized_return is not None and max_drawdown > 0.0:
        ratio = annualized_return / max_drawdown
        if math.isfinite(ratio):
            calmar = float(ratio)

    return {
        "initial_capital": float(capital),
        "final_equity": final_equity,
        "total_return": float(total_return),
        "annualized_return": annualized_return,
        "max_drawdown": max_drawdown,
        "max_drawdown_peak_date": drawdown["peak_date"],
        "max_drawdown_trough_date": drawdown["trough_date"],
        "annualized_volatility": annualized_volatility,
        "calmar": calmar,
        "trading_days": int(count),
        "calendar_days": int(calendar_days),
        "start_date": start_date,
        "end_date": end_date,
    }


# ---------------------------------------------------------------------------
# yearly_performance
# ---------------------------------------------------------------------------


def yearly_performance(daily: pd.DataFrame, initial_capital: float) -> list[dict[str, Any]]:
    """按自然年汇总收益 / 回撤（口径见模块文档）。

    每年返回恰好 8 个键：``year, start_date, end_date, start_equity,
    end_equity, return, max_drawdown, trading_days``；``start_equity`` 首年为
    ``initial_capital``，之后为上年末权益；年度回撤以 ``start_equity`` 为起始基线。
    """
    dates, equity, capital = _validate_daily(daily, initial_capital)
    count = len(equity)
    years = np.asarray(dates.year, dtype="int64")
    out: list[dict[str, Any]] = []
    start_equity = float(capital)
    position = 0
    while position < count:
        year = int(years[position])
        end_position = position + 1
        while end_position < count and int(years[end_position]) == year:
            end_position += 1
        year_equity = equity[position:end_position]
        year_dates = dates[position:end_position]
        end_equity = float(year_equity[-1])
        year_return: float | None
        if start_equity > 0.0:
            year_return = end_equity / start_equity - 1.0
            if not math.isfinite(year_return):
                raise ValueError(
                    f"{year} 年无法计算有限收益：start_equity={start_equity!r}, "
                    f"end_equity={end_equity!r}（daily 第 {position + 1}~{end_position} 行）"
                )
        else:
            year_return = None
        drawdown = _max_drawdown_details(
            year_equity, year_dates, start_equity=start_equity
        )
        out.append(
            {
                "year": year,
                "start_date": _iso(year_dates[0]),
                "end_date": _iso(year_dates[-1]),
                "start_equity": float(start_equity),
                "end_equity": end_equity,
                "return": None if year_return is None else float(year_return),
                "max_drawdown": float(drawdown["max_drawdown"]),
                "trading_days": int(end_position - position),
            }
        )
        start_equity = end_equity
        position = end_position
    return out


# ---------------------------------------------------------------------------
# round_trip_stats
# ---------------------------------------------------------------------------


def _empty_round_trip_stats() -> dict[str, Any]:
    return {
        "round_trips": 0,
        "wins": 0,
        "losses": 0,
        "win_rate": None,
        "total_profit": 0.0,
        "avg_profit": 0.0,
        "avg_return": 0.0,
        "profit_factor": None,
    }


def _trade_number(raw: Any, column: str, row: int, *, allow_zero: bool) -> float:
    """校验单笔 trades 数值列（有限、正/非负），错误点名行与列。"""
    requirement = "有限非负数" if allow_zero else "有限正数"
    if isinstance(raw, (bool, np.bool_)):
        raise ValueError(f"trades 第 {row} 行：{column} 必须为{requirement}（不能是 bool），实际值 {raw!r}")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ValueError(f"trades 第 {row} 行：{column} 必须为{requirement}，实际值 {raw!r}") from None
    if not math.isfinite(value):
        raise ValueError(f"trades 第 {row} 行：{column} 必须为{requirement}，实际值 {raw!r}")
    if allow_zero:
        if value < 0.0:
            raise ValueError(f"trades 第 {row} 行：{column} 必须为{requirement}，实际值 {raw!r}")
    elif value <= 0.0:
        raise ValueError(f"trades 第 {row} 行：{column} 必须为{requirement}，实际值 {raw!r}")
    return value


def _pnl_sign(pnl: float, buy_notional: float, sell_notional: float) -> int:
    """净盈亏符号；按成交额规模容差把浮点噪声视为保本（0）。"""
    tolerance = _PNL_EPS * max(1.0, abs(buy_notional), abs(sell_notional))
    if pnl > tolerance:
        return 1
    if pnl < -tolerance:
        return -1
    return 0


def round_trip_stats(trades: pd.DataFrame) -> dict[str, Any]:
    """按 code FIFO 配对的完整往返交易统计（口径见模块文档）。

    空 trades（无列或 0 行）→ 0 笔 / ``win_rate=None`` 的零统计；只有买入的未平仓
    交易不计入、不报错。卖出无法由同 code 的既有买入足额配对 → ``ValueError``。
    """
    if not isinstance(trades, pd.DataFrame):
        raise ValueError(f"trades 必须是 pandas.DataFrame，实际为 {type(trades).__name__}")
    if trades.empty:
        return _empty_round_trip_stats()

    required = ["code", "side", "price", "shares"]
    missing = [column for column in required if column not in trades.columns]
    if missing:
        raise ValueError(
            f"trades 缺少必需列：{', '.join(missing)}（需 code, side, price, shares；cost/date 可选）"
        )

    work = trades.reset_index(drop=True)
    count = len(work)
    has_date = "date" in work.columns
    has_cost = "cost" in work.columns
    parsed_dates: pd.DatetimeIndex | None = None
    if has_date:
        parsed_dates = _parse_date_series(work["date"])
        bad_date = np.asarray(pd.isna(parsed_dates), dtype=bool)
        if bad_date.any():
            row = int(np.flatnonzero(bad_date)[0])
            raise ValueError(
                f"trades 第 {row + 1} 行：date 无法解析：{work['date'].iloc[row]!r}"
                "（需 YYYY-MM-DD 或可解析日期）"
            )

    rows: list[dict[str, Any]] = []
    for position in range(count):
        row_number = position + 1
        raw_code = work["code"].iloc[position]
        missing_code = raw_code is None
        if not missing_code:
            try:
                missing_code = bool(pd.isna(raw_code))
            except (TypeError, ValueError):  # pragma: no cover - 非标量 code
                missing_code = False
        if missing_code or str(raw_code).strip() == "":
            raise ValueError(f"trades 第 {row_number} 行：code 不能为空，实际值 {raw_code!r}")
        code = str(raw_code)
        raw_side = work["side"].iloc[position]
        if not isinstance(raw_side, str) or raw_side.strip().lower() not in ("buy", "sell"):
            raise ValueError(
                f"trades 第 {row_number} 行：side 只能是 'buy'/'sell'，实际值 {raw_side!r}"
            )
        side = raw_side.strip().lower()
        price = _trade_number(work["price"].iloc[position], "price", row_number, allow_zero=False)
        shares = _trade_number(work["shares"].iloc[position], "shares", row_number, allow_zero=False)
        cost = 0.0
        if has_cost:
            raw_cost = work["cost"].iloc[position]
            if raw_cost is None or (isinstance(raw_cost, (float, np.floating)) and math.isnan(raw_cost)):
                raise ValueError(
                    f"trades 第 {row_number} 行：cost 必须为有限非负数，实际值 {raw_cost!r}"
                )
            cost = _trade_number(raw_cost, "cost", row_number, allow_zero=True)
        day = parsed_dates[position] if parsed_dates is not None else None
        rows.append(
            {
                "row": row_number,
                "code": code,
                "side": side,
                "price": price,
                "shares": shares,
                "cost": cost,
                "date": day,
            }
        )

    if parsed_dates is not None:
        # Python sort 稳定：同一日期保持输入顺序。
        rows.sort(key=lambda item: item["date"])

    lots_by_code: dict[str, deque[dict[str, Any]]] = {}
    pnls: list[float] = []
    returns: list[float] = []
    for trade in rows:
        code = trade["code"]
        queue = lots_by_code.setdefault(code, deque())
        shares = float(trade["shares"])
        price = float(trade["price"])
        cost = float(trade["cost"])
        if trade["side"] == "buy":
            queue.append(
                {
                    "price": price,
                    "remaining": shares,
                    "cost_remaining": cost,
                    "row": trade["row"],
                }
            )
            continue

        available = float(sum(float(lot["remaining"]) for lot in queue))
        if shares > available + _SHARE_EPS:
            where = f"第 {trade['row']} 行" + (
                f"（{_iso(trade['date'])}）" if trade["date"] is not None else ""
            )
            raise ValueError(
                f"trades 台账无效：{where} code {code} 卖出 {shares:g} 股，"
                f"但此前未平仓买入仅 {available:g} 股可配对（FIFO）"
            )

        sell_cost_per_share = cost / shares
        to_sell = shares
        while to_sell > _SHARE_EPS:
            while queue and float(queue[0]["remaining"]) <= _SHARE_EPS:
                queue.popleft()
            if not queue:  # pragma: no cover - 上面 available 检查已兜底
                break
            lot = queue[0]
            lot_remaining = float(lot["remaining"])
            matched = min(lot_remaining, to_sell)
            buy_cost_alloc = float(lot["cost_remaining"]) * (matched / lot_remaining)
            sell_cost_alloc = sell_cost_per_share * matched
            buy_notional = float(lot["price"]) * matched
            sell_notional = price * matched
            pnl = (price - float(lot["price"])) * matched - buy_cost_alloc - sell_cost_alloc
            sign = _pnl_sign(pnl, buy_notional, sell_notional)
            if sign == 0:
                pnl = 0.0
            basis = buy_notional + buy_cost_alloc
            trade_return = pnl / basis if basis > 0.0 else 0.0
            pnls.append(float(pnl))
            returns.append(float(trade_return))

            lot["remaining"] = lot_remaining - matched
            lot["cost_remaining"] = float(lot["cost_remaining"]) - buy_cost_alloc
            to_sell -= matched
            if float(lot["remaining"]) <= _SHARE_EPS:
                queue.popleft()

    round_trips = len(pnls)
    if round_trips == 0:
        return _empty_round_trip_stats()

    # 配对时已把容差内的浮点噪声归零（保本），这里按归零后的 pnl 判断胜/负。
    wins = sum(1 for pnl in pnls if pnl > 0.0)
    losses = sum(1 for pnl in pnls if pnl < 0.0)
    total_profit = float(sum(pnls))
    gross_profit = float(sum(pnl for pnl in pnls if pnl > 0.0))
    gross_loss = float(-sum(pnl for pnl in pnls if pnl < 0.0))
    profit_factor: float | None
    if gross_loss > 0.0:
        profit_factor = float(gross_profit / gross_loss)
    else:
        profit_factor = None
    return {
        "round_trips": int(round_trips),
        "wins": int(wins),
        "losses": int(losses),
        "win_rate": float(wins / round_trips),
        "total_profit": total_profit,
        "avg_profit": float(total_profit / round_trips),
        "avg_return": float(sum(returns) / round_trips),
        "profit_factor": profit_factor,
    }
