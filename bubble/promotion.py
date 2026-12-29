"""晋级评估：模拟盘账本的表现汇总与晋级六项检查（阶段 2 Task 5）。

本模块只做**纯计算**：读一份按日权益曲线（equity）与成交台账（trades），
汇总邢不行 class7 口径的绩效指标，并按六项门槛给出是否"指标达标"的结论；
不读写账本目录、不冻结/复制账本、不执行任何晋级动作（晋级必须由用户
显式运行 ``promote`` 命令 + ``--confirm`` 人工确认，绝不自动晋级）。
本模块也不检查"未处理错误事件"——那由账本状态在调用方另行把关。

指标口径（邢不行 class7）
------------------------
记 ``first`` / ``last`` 为 equity 帧按日期升序后的首末日期，
``calendar_days = (last - first).days + 1``（至少 1），
``capital = initial_capital``，``final = equity[-1]``：

- ``trading_days = len(equity)``（权益曲线行数）；
- ``total_return = final / capital - 1``（相对初始资金，而非首行权益）；
- ``annual_return = (1 + total_return) ** (365 / calendar_days) - 1``；
  当 ``1 + total_return <= 0`` 时记 ``-1.0``；增长因子极大导致幂运算溢出时
  记 ``+inf``；
- ``benchmark_return = index_close[-1] / index_close[0] - 1``；
  ``benchmark_annual`` 用同一套年化公式与 ``calendar_days``；
- ``excess_annual = annual_return - benchmark_annual``；
- ``max_drawdown = abs(min(equity / expanding_max - 1))``（非负；无回撤为 0.0）。
  峰谷起止日按 expanding max 法：谷 = 回撤最深（取首个最小值）的位置；
  峰 = 不晚于谷、且权益等于谷处 running max 的**最后一个**位置。
  因此零回撤时起止日均为首日；
- ``annual_over_drawdown = annual_return / max_drawdown``（``max_drawdown > 0``）；
  零回撤特判：``total_return > 0`` → ``float("inf")``，否则 ``0.0``；
  注意 ``inf`` 会保留在 metrics 中（Python ``json.dumps`` 默认输出 ``Infinity``，
  非严格 JSON；如需严格 JSON 请在序列化层处理，本模块不把 inf 改成字符串）；
- 日收益序列：首日相对初始资金 ``equity[0] / capital - 1``，其后逐日
  ``equity[i] / equity[i-1] - 1``；``daily_std`` 为其样本标准差（ddof=1），
  仅 1 行权益时样本不足，记 ``0.0``。

完整平仓与交易统计（FIFO）
--------------------------
trades 先按 ``date`` 升序稳定排序（同一日期保持输入顺序），逐条处理：

- ``buy`` 进入 FIFO 队列（记录价格、剩余股数、剩余成本）；
- ``sell`` 必须由队首未平仓买单足额覆盖，否则视为无效台账 → ``ValueError``
  点名该卖出日期；一笔卖出依次消耗多个买单、或一笔买单被多笔卖出分批平仓
  均支持；
- **每一组 (买单, 卖出) 配对算 1 笔完整平仓**：配对股数 = 双方交集股数；
  买入成本按 ``剩余成本 * 配股数 / 买单剩余股数`` 分摊，卖出费用（cost）按
  ``cost * 配股数 / 卖出股数`` 分摊；
- 单笔盈亏 ``pnl = (卖价 - 买价) * 配股数 - 分摊买入成本 - 分摊卖出费用``；
- 期末仍未被卖出的买单（含部分平仓后的剩余股数）不计入完整平仓，直接忽略；
- ``closed_trades`` = 配对笔数；
- ``win_rate = 盈利笔数 / closed_trades``（``pnl > 0`` 为盈利，``pnl == 0`` 既非
  盈利也非亏损）；0 笔平仓 → ``None``；
- ``profit_loss_ratio = avg_win / abs(avg_loss)``（仅用 ``pnl > 0`` / ``pnl < 0``
  的配对）；无亏损 → ``None``；有亏损但无盈利 → ``0.0``；0 笔平仓 → ``None``；
- ``avg_trade_pnl`` = 全部配对 pnl 的均值；0 笔平仓 → ``0.0``；
- ``max_single_loss`` = 最大单笔亏损额（非负）；无亏损或 0 笔平仓 → ``0.0``。

六项检查（顺序固定）
--------------------
``evaluate_promotion`` 依次检查：

1. ``trading_days``：``metrics["trading_days"] >= config.min_trading_days``；
2. ``closed_trades``：``>= config.min_closed_trades``；
3. ``total_return``：``> config.min_total_return``（默认 0.0 → 严格大于 0）；
4. ``excess_annual``：``> 0.0``；
5. ``max_drawdown``：``<= config.max_drawdown``；
6. ``annual_over_drawdown``：``>= config.min_annual_over_drawdown``。

``passed = all(checks)``；``failures`` 为未通过检查的中文说明列表。
每项 check 固定为 ``{"key", "label", "passed", "actual", "threshold"}``；
结果顶层固定为 ``{"passed", "checks", "metrics", "failures"}``。
metrics 中的日期一律为 ``YYYY-MM-DD`` 字符串（可 JSON 序列化）。

输入校验（一律 ``ValueError`` 显式点名，不静默吞掉）
--------------------------------------------------
- equity 必须是 ``DataFrame``，含 ``date, equity, index_close``（额外列忽略），
  至少 1 行；``date`` 可解析、不带时区、无 NaT、无重复；升序排序在副本上进行，
  不修改输入帧；
- ``equity`` 每行必须为有限正数；``index_close`` 列必须是数值类型且首行、末行
  为有限正数（中间行可为 NaN，因只用到首末值）；
- trades 必须是 ``DataFrame``（可空：空帧不看列）；非空时需
  ``date, side, price, shares, cost``；``date`` 可解析、不带时区、无 NaT；
  ``side`` 只能是小写 ``"buy"`` / ``"sell"``；``price`` 有限正数；
  ``shares`` 为正整数股（接受 ``100.0`` 这类整数值浮点）；``cost`` 有限非负数；
  卖出可配对持仓不足 → ``ValueError`` 点名该卖出日期（无效台账）；
- ``initial_capital`` 为有限正数（拒绝 bool / 字符串）。

配置
----
``PromotionConfig`` 为不可变 dataclass，构造时即校验：计数字段为非负 ``int``
（拒绝 bool/浮点/字符串）；``max_drawdown`` 为有限数值且 ``0 < x <= 1``；
``min_annual_over_drawdown`` 与 ``min_total_return`` 为有限数值且 ``>= 0``；
浮点字段接受整数输入并规范化为 ``float``。
``load_promotion_config`` 读取 UTF-8（可带 BOM）JSON 对象，必须恰含
``PROMOTION_CONFIG_KEYS`` 五个键；文件缺失/非合法 JSON/缺键/未知键/非法值
一律 ``ValueError`` 并点名路径或键。``evaluate_promotion`` 的 ``config`` 为
``None`` 时调用 ``load_promotion_config()`` 读取默认配置文件。

版本记录
--------
- Task 5（2026-12-21）：初版——``PromotionConfig``、
  ``load_promotion_config``、``summarize_performance``、``evaluate_promotion``、
  ``config/promotion.json``。
"""

from __future__ import annotations

import json
import math
import warnings
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

__all__ = [
    "DEFAULT_PROMOTION_CONFIG_PATH",
    "PROJECT_ROOT",
    "PROMOTION_CONFIG_KEYS",
    "PromotionConfig",
    "evaluate_promotion",
    "load_promotion_config",
    "summarize_performance",
]

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PROMOTION_CONFIG_PATH = PROJECT_ROOT / "config" / "promotion.json"

PROMOTION_CONFIG_KEYS: tuple[str, ...] = (
    "min_trading_days",
    "min_closed_trades",
    "max_drawdown",
    "min_annual_over_drawdown",
    "min_total_return",
)

_EQUITY_COLUMNS: tuple[str, ...] = ("date", "equity", "index_close")
_TRADE_COLUMNS: tuple[str, ...] = ("date", "side", "price", "shares", "cost")
_TRADE_SIDES: tuple[str, ...] = ("buy", "sell")

# (key, label, 比较符, 阈值取值来源)
_CHECK_SPECS: tuple[tuple[str, str, str, str], ...] = (
    ("trading_days", "交易日数", ">=", "min_trading_days"),
    ("closed_trades", "完整平仓笔数", ">=", "min_closed_trades"),
    ("total_return", "总收益率", ">", "min_total_return"),
    ("excess_annual", "年化超额收益", ">", "zero"),
    ("max_drawdown", "最大回撤", "<=", "max_drawdown"),
    ("annual_over_drawdown", "年化收益/最大回撤", ">=", "min_annual_over_drawdown"),
)


# ------------------------------------------------------------- 配置


def _require_int(value: Any, name: str, *, minimum: int) -> int:
    """校验配置值为 ``int``（拒绝 bool/浮点/字符串）且 ``>= minimum``。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            f"晋级配置 {name} 必须是整数（不接受 bool/浮点/字符串），"
            f"收到 {value!r}（类型 {type(value).__name__}）"
        )
    if value < minimum:
        raise ValueError(f"晋级配置 {name} 必须 >= {minimum}，收到 {value!r}")
    return value


def _require_finite_number(value: Any, name: str) -> float:
    """校验配置值为有限数值（拒绝 bool/字符串/NaN/inf）并规范化为 ``float``。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"晋级配置 {name} 必须是数值（不接受 bool/字符串），"
            f"收到 {value!r}（类型 {type(value).__name__}）"
        )
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"晋级配置 {name} 必须是有限数值，收到 {value!r}")
    return number


@dataclass(frozen=True)
class PromotionConfig:
    """不可变的晋级门槛（默认值与 ``config/promotion.json`` 一致）。"""

    min_trading_days: int = 60
    min_closed_trades: int = 5
    max_drawdown: float = 0.15
    min_annual_over_drawdown: float = 1.0
    min_total_return: float = 0.0

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "min_trading_days",
            _require_int(self.min_trading_days, "min_trading_days", minimum=0),
        )
        object.__setattr__(
            self,
            "min_closed_trades",
            _require_int(self.min_closed_trades, "min_closed_trades", minimum=0),
        )
        drawdown = _require_finite_number(self.max_drawdown, "max_drawdown")
        if not (0.0 < drawdown <= 1.0):
            raise ValueError(
                f"晋级配置 max_drawdown 必须在 (0, 1] 内，收到 {self.max_drawdown!r}"
            )
        object.__setattr__(self, "max_drawdown", drawdown)
        calmar = _require_finite_number(
            self.min_annual_over_drawdown, "min_annual_over_drawdown"
        )
        if calmar < 0.0:
            raise ValueError(
                f"晋级配置 min_annual_over_drawdown 必须 >= 0，"
                f"收到 {self.min_annual_over_drawdown!r}"
            )
        object.__setattr__(self, "min_annual_over_drawdown", calmar)
        total = _require_finite_number(self.min_total_return, "min_total_return")
        if total < 0.0:
            raise ValueError(
                f"晋级配置 min_total_return 必须 >= 0，收到 {self.min_total_return!r}"
            )
        object.__setattr__(self, "min_total_return", total)


def load_promotion_config(path: str | Path | None = None) -> PromotionConfig:
    """读取晋级门槛 JSON（默认 ``DEFAULT_PROMOTION_CONFIG_PATH``）并校验。

    JSON 必须是对象且恰含 ``PROMOTION_CONFIG_KEYS`` 五个键，值为满足范围的
    整数/数值；空文件/非法 JSON/非对象/缺键/未知键/非法值 → ``ValueError``
    并点名路径或键。文件不存在 → ``ValueError`` 点名路径。
    """
    if path is not None and not isinstance(path, (str, Path)):
        raise ValueError(
            f"path 必须是 str、Path 或 None，收到 {type(path).__name__}"
        )
    source = Path(path) if path is not None else Path(DEFAULT_PROMOTION_CONFIG_PATH)
    if not source.is_file():
        raise ValueError(f"晋级配置文件不存在：{source}")
    try:
        text = source.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ValueError(f"晋级配置文件无法读取：{source}：{exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"晋级配置文件不是合法 JSON：{source}：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(
            f"晋级配置必须是 JSON 对象，收到 {type(data).__name__}（文件：{source}）"
        )
    extra = [key for key in data if key not in PROMOTION_CONFIG_KEYS]
    if extra:
        raise ValueError(
            f"晋级配置含未知键：{[repr(key) for key in extra]}；"
            f"只允许 {list(PROMOTION_CONFIG_KEYS)}（文件：{source}）"
        )
    missing = [key for key in PROMOTION_CONFIG_KEYS if key not in data]
    if missing:
        raise ValueError(
            f"晋级配置缺少键：{missing}；需要 {list(PROMOTION_CONFIG_KEYS)}"
            f"（文件：{source}）"
        )
    try:
        return PromotionConfig(
            min_trading_days=data["min_trading_days"],
            min_closed_trades=data["min_closed_trades"],
            max_drawdown=data["max_drawdown"],
            min_annual_over_drawdown=data["min_annual_over_drawdown"],
            min_total_return=data["min_total_return"],
        )
    except ValueError as exc:
        raise ValueError(f"{exc}（文件：{source}）") from exc


# ------------------------------------------------------------- 输入校验


def _parse_dates(raw: pd.Series, label: str) -> pd.Series:
    """把 ``raw`` 解析为无时区的 ``datetime64[ns]``（拒绝带时区/非法/NaT）。"""
    if pd.api.types.is_bool_dtype(raw.dtype) or pd.api.types.is_numeric_dtype(
        raw.dtype
    ):
        raise ValueError(
            f"{label} 的 date 列必须是日期或日期字符串（不接受数值/布尔，"
            f"避免 20240102 被当作纳秒时间戳），收到 dtype={raw.dtype}"
        )
    try:
        # 混合格式时 pandas 会发 UserWarning 并回退 dateutil；解析结果仍由
        # 下面的 NaT/时区/重复校验把关，这里避免 -W error 下告警变成异常。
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
        bad_pos = int(np.flatnonzero(parsed.isna().to_numpy())[0])
        raise ValueError(
            f"{label} 的 date 列存在缺失/NaT（第 {bad_pos} 行，原值 {raw.iloc[bad_pos]!r}）"
        )
    return parsed


def _numeric_column(frame: pd.DataFrame, column: str, label: str) -> np.ndarray:
    """取 ``frame[column]`` 为 float64 数组；要求数值 dtype（拒绝 bool/字符串）。"""
    raw = frame[column]
    if pd.api.types.is_bool_dtype(raw.dtype) or not pd.api.types.is_numeric_dtype(
        raw.dtype
    ):
        raise ValueError(
            f"{label} 的 {column} 列必须是数值（不接受 bool/字符串），"
            f"收到 dtype={raw.dtype}"
        )
    return raw.to_numpy(dtype="float64", na_value=np.nan)


def _require_positive_capital(initial_capital: Any) -> float:
    """校验 ``initial_capital`` 为有限正数（拒绝 bool/字符串/NaN/inf）。"""
    if isinstance(initial_capital, bool) or not isinstance(
        initial_capital, (int, float, np.integer, np.floating)
    ):
        raise ValueError(
            f"initial_capital 必须是数值（不接受 bool/字符串），"
            f"收到 {initial_capital!r}（类型 {type(initial_capital).__name__}）"
        )
    value = float(initial_capital)
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"initial_capital 必须是有限正数，收到 {initial_capital!r}")
    return value


def _prepare_equity(equity: pd.DataFrame) -> pd.DataFrame:
    """校验 equity 帧并返回按日期升序的规范化副本（date, equity, index_close）。"""
    if not isinstance(equity, pd.DataFrame):
        raise ValueError(
            f"equity 必须是 pandas.DataFrame，收到 {type(equity).__name__}"
        )
    missing = [column for column in _EQUITY_COLUMNS if column not in equity.columns]
    if missing:
        raise ValueError(
            f"equity 缺少必需列：{missing}；需要 {list(_EQUITY_COLUMNS)}"
        )
    if len(equity) == 0:
        raise ValueError("equity 不得为空：至少需要 1 行（列 date, equity, index_close）")

    dates = _parse_dates(equity["date"], "equity")
    duplicated = dates.duplicated()
    if bool(duplicated.any()):
        dup_dates = [f"{d:%Y-%m-%d}" for d in dates.loc[duplicated].tolist()]
        raise ValueError(f"equity 的 date 存在重复日期：{dup_dates[:5]}")

    values = _numeric_column(equity, "equity", "equity")
    for pos in range(len(values)):
        day = f"{dates.iloc[pos]:%Y-%m-%d}"
        value = values[pos]
        if not math.isfinite(value) or value <= 0:
            raise ValueError(
                f"equity 的 equity 列在第 {pos} 行（{day}）必须为有限正数，"
                f"收到 {value!r}"
            )
    index_close = _numeric_column(equity, "index_close", "equity")

    frame = pd.DataFrame({
        "date": dates.to_numpy(),
        "equity": values,
        "index_close": index_close,
    })
    frame = frame.sort_values("date", kind="mergesort").reset_index(drop=True)

    # 基准只用到首末收盘：只要求首末为有限正数（中间行允许缺失）
    for pos, label in ((0, "首行"), (-1, "末行")):
        day = f"{frame['date'].iloc[pos]:%Y-%m-%d}"
        value = float(frame["index_close"].iloc[pos])
        if not math.isfinite(value) or value <= 0:
            raise ValueError(
                f"equity 的 index_close 在{label}（{day}）必须为有限正数，"
                f"收到 {value!r}"
            )
    return frame


def _prepare_trades(trades: pd.DataFrame) -> pd.DataFrame:
    """校验 trades 帧并返回按 ``(date, 输入顺序)`` 稳定排序的规范化副本。"""
    if not isinstance(trades, pd.DataFrame):
        raise ValueError(
            f"trades 必须是 pandas.DataFrame，收到 {type(trades).__name__}"
        )
    if len(trades) == 0:
        return pd.DataFrame({
            "date": pd.Series(dtype="datetime64[ns]"),
            "side": pd.Series(dtype="object"),
            "price": pd.Series(dtype="float64"),
            "shares": pd.Series(dtype="float64"),
            "cost": pd.Series(dtype="float64"),
        })
    missing = [column for column in _TRADE_COLUMNS if column not in trades.columns]
    if missing:
        raise ValueError(
            f"trades 缺少必需列：{missing}；需要 {list(_TRADE_COLUMNS)}"
        )

    dates = _parse_dates(trades["date"], "trades")
    sides: list[str] = []
    for pos, value in enumerate(trades["side"].tolist()):
        if not isinstance(value, str) or value not in _TRADE_SIDES:
            day = f"{dates.iloc[pos]:%Y-%m-%d}"
            raise ValueError(
                f"trades 第 {pos} 行（{day}）的 side 必须是 'buy' 或 'sell'，"
                f"收到 {value!r}"
            )
        sides.append(value)

    price = _numeric_column(trades, "price", "trades")
    shares = _numeric_column(trades, "shares", "trades")
    cost = _numeric_column(trades, "cost", "trades")

    for pos in range(len(trades)):
        day = f"{dates.iloc[pos]:%Y-%m-%d}"
        p = price[pos]
        if not math.isfinite(p) or p <= 0:
            raise ValueError(
                f"trades 第 {pos} 行（{day}）的 price 必须为有限正数，收到 {p!r}"
            )
        s = shares[pos]
        if not math.isfinite(s) or s <= 0 or not float(s).is_integer():
            raise ValueError(
                f"trades 第 {pos} 行（{day}）的 shares 必须为正整数股，收到 {s!r}"
            )
        c = cost[pos]
        if not math.isfinite(c) or c < 0:
            raise ValueError(
                f"trades 第 {pos} 行（{day}）的 cost 必须为有限非负数，收到 {c!r}"
            )

    frame = pd.DataFrame({
        "date": dates.to_numpy(),
        "side": sides,
        "price": price,
        "shares": shares,
        "cost": cost,
        "_pos": np.arange(len(trades), dtype="int64"),
    })
    frame = frame.sort_values(["date", "_pos"], kind="mergesort").reset_index(
        drop=True
    )
    return frame.drop(columns="_pos")


# ------------------------------------------------------------- 计算助手


def _annualize_return(total_return: float, calendar_days: int) -> float:
    """按 ``(1+total)**(365/calendar_days)-1`` 年化。

    ``1+total <= 0`` → ``-1.0``（亏光）；增长因子极大导致幂运算溢出 → ``+inf``。
    """
    growth = 1.0 + total_return
    if growth <= 0:
        return -1.0
    try:
        return float(growth ** (365.0 / calendar_days) - 1.0)
    except OverflowError:
        return float("inf")


def _fifo_closed_trade_pnls(trades: pd.DataFrame) -> list[float]:
    """FIFO 配对已排序的 trades，返回每笔完整平仓的盈亏（元）。"""
    lots: deque[dict[str, float]] = deque()
    pnls: list[float] = []
    for row in trades.itertuples(index=False):
        day = f"{row.date:%Y-%m-%d}"
        if row.side == "buy":
            lots.append({
                "price": float(row.price),
                "remaining": float(row.shares),
                "cost_remaining": float(row.cost),
            })
            continue
        quantity = float(row.shares)
        available = sum(lot["remaining"] for lot in lots)
        if quantity > available:
            raise ValueError(
                f"trades 台账无效：{day} 卖出 {quantity:g} 股，"
                f"但此前未平仓买入仅 {available:g} 股可配对（FIFO）"
            )
        sell_cost_per_share = float(row.cost) / quantity
        to_sell = quantity
        while to_sell > 0:
            lot = lots[0]
            matched = min(lot["remaining"], to_sell)
            buy_cost_alloc = lot["cost_remaining"] * (matched / lot["remaining"])
            pnl = (
                (float(row.price) - lot["price"]) * matched
                - buy_cost_alloc
                - sell_cost_per_share * matched
            )
            pnls.append(pnl)
            lot["remaining"] -= matched
            lot["cost_remaining"] -= buy_cost_alloc
            to_sell -= matched
            if lot["remaining"] == 0:
                lots.popleft()
    return pnls


# ------------------------------------------------------------- 指标汇总


def summarize_performance(
    equity: pd.DataFrame,
    trades: pd.DataFrame,
    initial_capital: float,
) -> dict:
    """汇总权益曲线与 FIFO 平仓交易的表现指标（口径见模块文档）。"""
    capital = _require_positive_capital(initial_capital)
    eq_frame = _prepare_equity(equity)
    trade_frame = _prepare_trades(trades)

    row_count = len(eq_frame)
    first_date = eq_frame["date"].iloc[0]
    last_date = eq_frame["date"].iloc[-1]
    calendar_days = int((last_date - first_date).days) + 1
    values = eq_frame["equity"].to_numpy(dtype="float64")

    total_return = float(values[-1]) / capital - 1.0
    annual_return = _annualize_return(total_return, calendar_days)

    index_first = float(eq_frame["index_close"].iloc[0])
    index_last = float(eq_frame["index_close"].iloc[-1])
    benchmark_return = index_last / index_first - 1.0
    benchmark_annual = _annualize_return(benchmark_return, calendar_days)
    excess_annual = annual_return - benchmark_annual

    running_max = np.maximum.accumulate(values)
    drawdowns = values / running_max - 1.0
    trough_pos = int(np.argmin(drawdowns))
    max_drawdown = float(abs(drawdowns[trough_pos]))
    peak_value = running_max[trough_pos]
    peak_candidates = np.flatnonzero(values[: trough_pos + 1] == peak_value)
    peak_pos = int(peak_candidates[-1])
    max_drawdown_start = f"{eq_frame['date'].iloc[peak_pos]:%Y-%m-%d}"
    max_drawdown_end = f"{eq_frame['date'].iloc[trough_pos]:%Y-%m-%d}"

    if max_drawdown > 0:
        annual_over_drawdown = annual_return / max_drawdown
    else:
        annual_over_drawdown = float("inf") if total_return > 0 else 0.0

    daily_returns = np.empty(row_count, dtype="float64")
    daily_returns[0] = values[0] / capital - 1.0
    if row_count > 1:
        daily_returns[1:] = values[1:] / values[:-1] - 1.0
    daily_std = float(np.std(daily_returns, ddof=1)) if row_count >= 2 else 0.0

    pnls = _fifo_closed_trade_pnls(trade_frame)
    closed_trades = len(pnls)
    if closed_trades == 0:
        win_rate: float | None = None
        profit_loss_ratio: float | None = None
        avg_trade_pnl = 0.0
        max_single_loss = 0.0
    else:
        pnl_array = np.asarray(pnls, dtype="float64")
        wins = pnl_array[pnl_array > 0]
        losses = pnl_array[pnl_array < 0]
        win_rate = float(len(wins) / closed_trades)
        if len(losses) == 0:
            profit_loss_ratio = None
        elif len(wins) == 0:
            profit_loss_ratio = 0.0
        else:
            profit_loss_ratio = float(wins.mean()) / abs(float(losses.mean()))
        avg_trade_pnl = float(pnl_array.mean())
        max_single_loss = float(-losses.min()) if len(losses) > 0 else 0.0

    return {
        "trading_days": int(row_count),
        "total_return": float(total_return),
        "annual_return": float(annual_return),
        "benchmark_return": float(benchmark_return),
        "benchmark_annual": float(benchmark_annual),
        "excess_annual": float(excess_annual),
        "max_drawdown": float(max_drawdown),
        "max_drawdown_start": max_drawdown_start,
        "max_drawdown_end": max_drawdown_end,
        "annual_over_drawdown": float(annual_over_drawdown),
        "closed_trades": int(closed_trades),
        "win_rate": win_rate,
        "profit_loss_ratio": profit_loss_ratio,
        "avg_trade_pnl": float(avg_trade_pnl),
        "max_single_loss": float(max_single_loss),
        "daily_std": float(daily_std),
    }


# ------------------------------------------------------------- 晋级评估


def _compare(actual: float, operator: str, threshold: float) -> bool:
    if operator == ">=":
        return bool(actual >= threshold)
    if operator == ">":
        return bool(actual > threshold)
    if operator == "<=":
        return bool(actual <= threshold)
    raise AssertionError(f"未知比较符：{operator!r}")


def _format_value(value: Any) -> str:
    """把指标/阈值格式化为失败说明里的短文本。"""
    if isinstance(value, bool) or value is None:
        return str(value)
    if isinstance(value, (int, np.integer)):
        return str(int(value))
    if isinstance(value, (float, np.floating)):
        number = float(value)
        if math.isinf(number):
            return "inf" if number > 0 else "-inf"
        if math.isnan(number):
            return "nan"
        return f"{number:.6g}"
    return str(value)


def _threshold_for(source: str, config: PromotionConfig) -> int | float:
    if source == "zero":
        return 0.0
    return getattr(config, source)


def evaluate_promotion(
    equity: pd.DataFrame,
    trades: pd.DataFrame,
    initial_capital: float,
    config: PromotionConfig | None = None,
) -> dict:
    """按六项门槛评估账本是否指标达标（不执行晋级动作）。

    返回 ``{"passed", "checks", "metrics", "failures"}``；``config`` 为 ``None``
    时读取默认配置文件 ``config/promotion.json``。
    """
    if config is None:
        config = load_promotion_config()
    elif not isinstance(config, PromotionConfig):
        raise ValueError(
            f"config 必须是 PromotionConfig 或 None，收到 {type(config).__name__}"
        )

    metrics = summarize_performance(equity, trades, initial_capital)

    checks: list[dict] = []
    failures: list[str] = []
    for key, label, operator, source in _CHECK_SPECS:
        actual = metrics[key]
        threshold = _threshold_for(source, config)
        passed = _compare(actual, operator, threshold)
        checks.append({
            "key": key,
            "label": label,
            "passed": passed,
            "actual": actual,
            "threshold": threshold,
        })
        if not passed:
            failures.append(
                f"{label}不达标：实际 {_format_value(actual)}，"
                f"要求 {operator} {_format_value(threshold)}"
            )

    return {
        "passed": bool(all(check["passed"] for check in checks)),
        "checks": checks,
        "metrics": metrics,
        "failures": failures,
    }
