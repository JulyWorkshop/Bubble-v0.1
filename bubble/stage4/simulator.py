"""Stage 4 全市场股票筛选模拟器（设计 §4.2 / §6 / §7.4 / §8.4 / §16）。

本模块只做历史样本内的日线组合模拟，不联网、不写任何文件、不接实盘：

- 数据：``load_local_market(start, end, ...)`` 装配日历与可按需加载的股票；
  ``require_index`` / ``require_breadth`` 由 stage 全部表达式（open/buy/stop/price）
  的 ``required_columns`` 并集自动推断；不引用的外部数据不读取。
- 每只股票只 ``load_stock`` 一次（全历史 qfq，含 ``start`` 前预热）；只交易
  ``market.calendar`` 内的日期，``end`` 之后的行全部丢弃（无未来数据）。
- 信号在每日收盘后评估：``open_condition`` 全部真 AND ``buy_condition`` 全部真；
  已有持仓（buy_date < T）先按日内 ``close_condition`` → 日内 ``take_profit`` →
  收盘 ``stop_loss`` 的顺序退出；已触发但被跌停/成交价非法阻断的规则当日不穿透；
  T+1；停牌（缺行）不评估、不交易、不计 ``holding_days``、按最后收盘价盯市。
- 买入：候选（非持仓、当日未卖、有效 bar、entry 条件真、非退市、收盘非涨停）按
  ``(bonus_score desc, 6 位数字代码 asc, 交易所前缀 asc)`` 排序并赋 ``rank``（1..N，
  覆盖全部候选）；先剔除一手总成本（含买入费用）> C 的 ``unaffordable``；在可负担
  子集 M 上从 k=M 向下找最大 k 使前 k 只每只一手总成本 ≤ C/k；target=C/k；按排序
  逐只买不超过 target 与当前现金的最大 100 股整手；余钱留存、不重新分配、不加仓。
- 成本：``bubble.cost.DEFAULT_PARAMS`` / ``trade_cost``；卖出回款=成交额-费用，
  当日可用于买入；现金不得为负（仅用极小容差吸收浮点噪声并夹到 0）。
- 非有限：原始缺失/非法由 expr / local_data 硬失败；有效数据上的算术非有限只对
  eligible 行计数（entry：区间内 ready 行；exit：实际被评估到的持仓行），不触发，
  ``strict_nonfinite=True`` 时抛 ``ValueError``。``nonfinite_examples`` 按
  ``(date, code, rule)`` 保留最早 20 条；``nonfinite_by_rule`` 给出逐规则计数。
- 预热与外部列：``local_data`` 只返回 ``[start, end]`` 区间内的指数/广度；为了让
  ``ma(market_close, n)`` 等指标也能使用 ``start`` 前历史，本模块只读地读取
  ``index_path`` / ``breadth_path`` 中 ``start`` 之前的行补齐预热（区间内仍以
  ``load_local_market`` 校验后的序列为准）；若文件没有区间前历史，则从首个可用
  外部数据行开始计算该表达式的 lookback（不会把缺失当 0 或静默硬失败）。
- 输出：``SimulationResult`` 的 ``summary`` 为 JSON 安全 dict（无 NaN/Inf，缺失用
  None）；``daily/trades/candidates/positions`` 为固定列的 pandas DataFrame。
  ``metrics`` / ``yearly`` / ``trade_stats`` 直接复用 Task 4 metrics（daily 以
  initial_capital 为起始基线）。``trades.cost`` 是**费用金额**（非费率）。
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from bubble.cost import DEFAULT_PARAMS, trade_cost
from bubble.patterns import detect_patterns
from bubble.stage4.expr import Evaluation, ParsedExpression
from bubble.stage4.local_data import (
    DEFAULT_BREADTH_PATH,
    DEFAULT_INDEX_PATH,
    STOCK_DATA_DIR,
    LocalMarket,
    load_local_market,
)
from bubble.stage4.metrics import performance_metrics, round_trip_stats, yearly_performance
from bubble.stage4.schema import StageSpec

__all__ = ["SimulationResult", "run_stock_simulation"]

_EXT_COLUMNS = frozenset({"market_close", "up_count", "limit_down_count"})
_RAW_COLUMNS = frozenset({"open", "high", "low", "close", "volume", "amount", "prev_close"})
_ENGINE_COLUMNS = ("open", "high", "low", "close", "prev_close")
_PREFIX_ORDER = {"sh": 0, "sz": 1, "bj": 2}
_NONFINITE_EXAMPLE_LIMIT = 20
_EPS = 1e-9
_BUY_REASON = "entry"

DAILY_COLUMNS = ["date", "cash", "market_value", "equity", "positions_count"]
TRADE_COLUMNS = [
    "date",
    "code",
    "side",
    "price",
    "shares",
    "cost",
    "reason",
    "entry_price",
    "holding_days",
    "pattern_score",
    "rank",
    "target_amount",
]
CANDIDATE_COLUMNS = [
    "date",
    "code",
    "bullish_engulfing",
    "harami",
    "harami_cross",
    "bonus_score",
    "rank",
    "selected",
    "reason",
    "target_amount",
]
POSITION_COLUMNS = [
    "code",
    "shares",
    "entry_date",
    "entry_price",
    "last_close",
    "market_value",
    "holding_days",
]

_QFQ_NOTE = (
    "价格与成交按本地前收盘价链式前复权（近似 qfq；末日锚定，不单独派现；"
    "与 baostock 前复权非逐分一致）。"
)
_KLINE_SCORE_NOTE = (
    "bonus_score 来自 bubble.patterns.detect_patterns 的 0/1/2 加分，仅用于资金不足时"
    "排序与审计记录；未验证其有效性，不构成收益承诺。"
)
_CONSTRAINTS_NOTE = (
    "T 日收盘价买入/止损收盘价卖出；close_condition/take_profit 按日内 high/low/open "
    "区间触发与成交；T+1、100 股整手、涨停不买/跌停不卖、停牌不交易、退市整理不新买；"
    "成本按 DEFAULT_PARAMS；不加仓、不强制期末平仓。"
)
_BREADTH_WARNING = (
    "使用了 data/derived/breadth.csv 的旧固定阈值口径（limit_down_count 不含 ST、"
    "创业板 2020-08-24 前阈值未做日期感知）；本轮未重算。"
)


@dataclass
class SimulationResult:
    """全市场股票模拟结果（接口固定；summary JSON 安全，表为 DataFrame）。"""

    summary: dict[str, Any]
    daily: pd.DataFrame
    trades: pd.DataFrame
    candidates: pd.DataFrame
    positions: pd.DataFrame


# ---------------------------------------------------------------------------
# 内部数据结构
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _StockData:
    """一只股票在本轮保留的数据（只保留退出/交易需要列，控制内存）。"""

    code: str
    first_cal_row: int          # 第一个区间内行在完整前缀中的下标
    cal_positions: np.ndarray   # 区间内行对应的日历下标（int32，升序）
    n: int                      # 完整前缀行数（截至 end）
    arrays: dict[str, np.ndarray]  # 保留的个股列（open/high/low/close/prev_close/limit_threshold/delisting + 退出所需 raw）
    exit_ext: dict[str, np.ndarray]  # 退出表达式引用的外部列（完整前缀对齐，缺处 NaN）

    def ext_start_for(self, ext_req: frozenset[str]) -> int:
        if not ext_req:
            return 0
        ok = np.ones(self.n, dtype=bool)
        for column in ext_req:
            ok &= np.isfinite(self.exit_ext[column])
        bad = np.flatnonzero(~ok)
        return int(bad[-1]) + 1 if len(bad) else 0


@dataclass(slots=True)
class _Candidate:
    code: str
    row: int
    price: float
    bullish_engulfing: bool
    harami: bool
    harami_cross: bool
    bonus_score: int


@dataclass(slots=True)
class _ExitRuleEval:
    """某持仓的退出规则求值结果（已切片到 entry_idx 起；下标 rel = row - entry_idx）。

    ``start_index`` 是该切片首元素在表达式所评估序列中的 0 基下标；行就绪条件为
    ``start_index + rel >= lookback``（保留完整预热前缀后再切片，不丢 lookback）。
    """

    values: np.ndarray
    nonfinite: np.ndarray
    lookback: int
    start_index: int

    def ready_at(self, rel: int) -> bool:
        return (self.start_index + rel) >= self.lookback


@dataclass(slots=True)
class _Position:
    code: str
    shares: int
    entry_date: pd.Timestamp
    entry_price: float
    entry_idx: int
    entry_pattern_score: int
    entry_rank: int
    entry_target_amount: float
    last_close: float
    last_bar_idx: int
    holding_days: int
    close_eval: _ExitRuleEval | None = None
    tp_eval: _ExitRuleEval | None = None
    stop_evals: list[_ExitRuleEval] = field(default_factory=list)


class _NonfiniteTracker:
    """累计非有限事件；按 (date, code, rule) 保留最早 limit 条示例。"""

    def __init__(self, fields: dict[str, tuple[int, int]], limit: int = _NONFINITE_EXAMPLE_LIMIT) -> None:
        self._orders = fields
        self._limit = limit
        self.by_rule: dict[str, int] = {name: 0 for name in fields}
        self.total = 0
        self._items: list[tuple[tuple[Any, ...], dict[str, str]]] = []

    def add(
        self,
        field_name: str,
        *,
        count: int = 1,
        items: Sequence[tuple[int, str, str, str]] = (),
    ) -> None:
        if count <= 0:
            return
        self.by_rule[field_name] += int(count)
        self.total += int(count)
        order = self._orders[field_name]
        for date_int, date_iso, code, expr_source in items:
            key = (date_int, code, order, expr_source)
            record = {
                "date": date_iso,
                "code": code,
                "field": field_name,
                "expr": expr_source,
            }
            self._offer(key, record)

    def _offer(self, key: tuple[Any, ...], record: dict[str, str]) -> None:
        if len(self._items) < self._limit:
            self._items.append((key, record))
            return
        worst_i = 0
        worst_key = self._items[0][0]
        for i in range(1, len(self._items)):
            if self._items[i][0] > worst_key:
                worst_i = i
                worst_key = self._items[i][0]
        if key < worst_key:
            self._items[worst_i] = (key, record)

    def examples(self) -> list[dict[str, str]]:
        return [record for _, record in sorted(self._items, key=lambda pair: pair[0])]

    def earliest(self) -> dict[str, str]:
        return min(self._items, key=lambda pair: pair[0])[1]


# ---------------------------------------------------------------------------
# 小工具：校验 / 成本 / 事件口径
# ---------------------------------------------------------------------------


def _validate_initial_capital(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(
        value, (int, float, np.integer, np.floating)
    ):
        raise ValueError(
            f"initial_capital 必须是有限正数，收到 {value!r}（{type(value).__name__}）"
        )
    capital = float(value)
    if not math.isfinite(capital) or capital <= 0.0:
        raise ValueError(f"initial_capital 必须是有限正数（>0），收到 {value!r}")
    return capital


def _buy_fee(price: float, shares: int) -> float:
    return float(
        trade_cost(
            {"side": "buy", "price": float(price), "shares": int(shares)}, DEFAULT_PARAMS
        )["total"]
    )


def _buy_total(price: float, shares: int) -> float:
    return float(price) * int(shares) + _buy_fee(price, shares)


def _sell_cash_and_fee(cash: float, shares: int, fill: float) -> tuple[float, float]:
    fee = float(
        trade_cost(
            {"side": "sell", "price": float(fill), "shares": int(shares)}, DEFAULT_PARAMS
        )["total"]
    )
    proceeds = float(fill) * int(shares) - fee
    new_cash = cash + proceeds
    if new_cash < 0.0 and new_cash > -_EPS * max(1.0, abs(cash)):
        new_cash = 0.0
    return new_cash, fee


def _size_buy(
    price: float,
    target_amount: float,
    cash: float,
    *,
    eps: float = 0.0,
    cash_slack: float = 0.0,
) -> tuple[int, float, float]:
    """按 target 与当前现金求最大整手数（含买入费用）；返回 (shares, total, fee)。

    - ``eps``：吸收浮点边界噪声的预算容差（由调用方按 C 计算，量级 1e-9*C）；
    - ``cash_slack``：此前买入因浮点边界超出 target 的累计量（量级 k*eps），只用于
      让等权目标合计=C 的现金约束不被浮点舍入误伤；目标上限仍是 ``target_amount+eps``。
    """
    target_limit = float(target_amount) + eps
    cash_limit = float(cash) + float(cash_slack) + eps
    budget = min(target_limit, cash_limit)
    if not math.isfinite(budget) or budget <= 0.0 or not math.isfinite(price) or price <= 0.0:
        return 0, 0.0, 0.0
    lots = int(budget // (price * 100.0))
    if lots <= 0:
        return 0, 0.0, 0.0
    while lots > 0:
        shares = lots * 100
        fee = _buy_fee(price, shares)
        total = price * shares + fee
        if total <= target_limit and total <= cash_limit:
            return shares, total, fee
        lots -= 1
    return 0, 0.0, 0.0


def _price_fill(
    direction: str, target: float, open_: float, high: float, low: float
) -> float | None:
    """日内价格规则：返回成交价；未触发返回 None。"""
    if direction == "up":
        if high >= target:
            return max(open_, target)
        return None
    if direction == "down":
        if low <= target:
            return min(open_, target)
        return None
    raise ValueError(f"不支持的 price 规则方向：{direction!r}（仅 up/down）")


def _is_limit_up(price: float, prev_close: float, threshold: float) -> bool:
    if not (math.isfinite(prev_close) and prev_close > 0.0):
        return False
    return price >= prev_close * (1.0 + threshold)


def _sell_blocked(fill: float, prev_close: float, threshold: float) -> bool:
    if not math.isfinite(fill) or fill <= 0.0:
        return True
    if math.isfinite(prev_close) and prev_close > 0.0:
        return fill <= prev_close * (1.0 - threshold)
    return False


def _rule_field_orders(stage: StageSpec) -> dict[str, tuple[int, int]]:
    fields: dict[str, tuple[int, int]] = {}
    for i in range(len(stage.open_conditions)):
        fields[f"open_condition[{i}]"] = (0, i)
    for i in range(len(stage.buy_conditions)):
        fields[f"buy_condition[{i}]"] = (1, i)
    fields["close_condition.price"] = (2, 0)
    fields["take_profit.price"] = (3, 0)
    for i in range(len(stage.stop_loss)):
        fields[f"stop_loss[{i}]"] = (4, i)
    return fields


def _evaluate(expr: ParsedExpression, columns: Mapping[str, Any], length: int, code: str) -> Evaluation:
    try:
        return expr.evaluate(columns, length=length)
    except ValueError as exc:
        raise ValueError(f"股票 {code}：{exc}") from exc


def _code_sort_key(candidate: _Candidate) -> tuple[Any, ...]:
    code = candidate.code
    prefix = code[:2]
    digits = code[2:]
    return (-candidate.bonus_score, digits, _PREFIX_ORDER.get(prefix, 9), code)


def _iso(day: pd.Timestamp) -> str:
    return day.strftime("%Y-%m-%d")


# ---------------------------------------------------------------------------
# 外部列（指数 / 广度）的 start 前预热读取（只读；区间内仍用 load_local_market）
# ---------------------------------------------------------------------------


def _read_text_csv(path: str | Path, *, label: str) -> pd.DataFrame:
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"{label}文件不存在：{path}")
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return pd.read_csv(path, encoding=encoding, dtype=str, keep_default_na=False)
        except UnicodeDecodeError:
            continue
        except pd.errors.EmptyDataError as exc:
            raise ValueError(f"{label}文件为空或没有表头：{path}") from exc
    raise ValueError(f"{label}编码无法识别（已尝试 UTF-8-SIG 与 GB18030）：{path}")


def _warmup_dates(series: pd.Series, *, label: str, path: Path) -> pd.DatetimeIndex:
    text = series.astype("string").str.strip()
    parsed = pd.to_datetime(text, errors="coerce")
    bad = parsed.isna().to_numpy()
    if bad.any():
        row = int(np.flatnonzero(bad)[0])
        raise ValueError(f"{label} 预热数据第 {row + 1} 行日期无法解析：{series.iloc[row]!r}（文件：{path}）")
    return pd.DatetimeIndex(parsed).astype("datetime64[ns]")


def _load_prestart_index(path: str | Path, *, start: pd.Timestamp) -> pd.Series:
    path = Path(path)
    frame = _read_text_csv(path, label="指数数据")
    if "date" not in frame.columns:
        raise ValueError(f"指数数据缺少必需列：date（文件：{path}）")
    close_column = "market_close" if "market_close" in frame.columns else ("close" if "close" in frame.columns else None)
    if close_column is None:
        raise ValueError(f"指数数据缺少必需列：close 或 market_close（文件：{path}）")
    dates = _warmup_dates(frame["date"], label="指数", path=path)
    values = pd.to_numeric(frame[close_column], errors="coerce").astype("float64").to_numpy()
    mask = dates < start
    dates = dates[mask]
    values = values[mask]
    bad = ~np.isfinite(values) | (values <= 0.0)
    if bad.any():
        row = int(np.flatnonzero(bad)[0])
        raise ValueError(
            f"指数 预热数据第 {row + 1} 行 market_close 必须为有限正数（文件：{path}）"
        )
    if dates.duplicated().any():
        raise ValueError(f"指数 预热数据存在重复日期（文件：{path}）")
    return pd.Series(values, index=dates, dtype="float64")


def _load_prestart_breadth(path: str | Path, *, start: pd.Timestamp) -> dict[str, pd.Series]:
    path = Path(path)
    frame = _read_text_csv(path, label="广度数据")
    required = ["date", "up_count", "limit_down_count"]
    missing = [column for column in required if column not in frame.columns]
    if missing:
        raise ValueError(f"广度数据缺少必需列：{', '.join(missing)}（文件：{path}）")
    dates = _warmup_dates(frame["date"], label="广度", path=path)
    mask = dates < start
    dates = dates[mask]
    if dates.duplicated().any():
        raise ValueError(f"广度 预热数据存在重复日期（文件：{path}）")
    out: dict[str, pd.Series] = {}
    for column in ("up_count", "limit_down_count"):
        values = pd.to_numeric(frame[column], errors="coerce").astype("float64").to_numpy()
        values = values[mask]
        bad = ~np.isfinite(values) | (values < 0.0) | (values != np.floor(values))
        if bad.any():
            row = int(np.flatnonzero(bad)[0])
            raise ValueError(f"广度 预热数据第 {row + 1} 行 {column} 必须为非负整数（文件：{path}）")
        out[column] = pd.Series(values.astype("float64"), index=dates, dtype="float64")
    return out


def _build_external_series(
    market: LocalMarket,
    *,
    required_ext: frozenset[str],
    start_ts: pd.Timestamp,
    index_path: str | Path,
    breadth_path: str | Path,
) -> dict[str, pd.Series]:
    """构造外部列按日期的完整序列（start 前预热行 + 区间内校验后的行）。"""
    series: dict[str, pd.Series] = {}
    if "market_close" in required_ext:
        index_frame = market.index
        if index_frame is None:
            raise ValueError("内部错误：require_index=True 但 market.index 为 None")
        base = pd.Series(
            index_frame["market_close"].to_numpy(dtype=np.float64),
            index=pd.DatetimeIndex(index_frame["date"]),
            dtype="float64",
        )
        pre = _load_prestart_index(index_path, start=start_ts)
        base = base[~base.index.isin(pre.index)]
        series["market_close"] = pd.concat([pre, base]).sort_index()
    if required_ext & {"up_count", "limit_down_count"}:
        breadth_frame = market.breadth
        if breadth_frame is None:
            raise ValueError("内部错误：require_breadth=True 但 market.breadth 为 None")
        pre_breadth = _load_prestart_breadth(breadth_path, start=start_ts)
        base_index = pd.DatetimeIndex(breadth_frame["date"])
        for column in ("up_count", "limit_down_count"):
            if column not in required_ext:
                continue
            base = pd.Series(
                breadth_frame[column].to_numpy(dtype=np.float64),
                index=base_index,
                dtype="float64",
            )
            pre = pre_breadth[column]
            base = base[~base.index.isin(pre.index)]
            series[column] = pd.concat([pre, base]).sort_index()
    return series


# ---------------------------------------------------------------------------
# 退出规则求值器（按持仓构建；entry_price/holding_days 用有限占位数组）
# ---------------------------------------------------------------------------


def _build_exit_evals(
    sd: _StockData, pos: _Position, stage: StageSpec
) -> tuple[_ExitRuleEval, _ExitRuleEval, list[_ExitRuleEval]]:
    """为单个持仓求值 close/take_profit/stop_loss 规则数组。

    - ``entry_price``：entry_idx 之前用 0.0 占位（若 price 规则引用则这些未持仓行会
      被 expr 标成 nonfinite，但切片从 entry_idx 起，绝不计入/不触发）；
    - ``holding_days``：买入日=0，之后每个有效交易日 +1（数组下标即行号）；
    - 完整预热前缀参与求值，再按 entry_idx 切片，保留 lookback 就绪语义；
    - 外部列（如 stop_loss 引用 market_close）从首个可用行开始求值。
    """
    n = sd.n
    entry_idx = pos.entry_idx
    entry_price_full = np.zeros(n, dtype=np.float64)
    entry_price_full[entry_idx:] = float(pos.entry_price)
    holding_days_full = np.zeros(n, dtype=np.float64)
    holding_days_full[entry_idx:] = np.arange(n - entry_idx, dtype=np.float64)

    price_columns = {
        "entry_price": entry_price_full,
        "open": sd.arrays["open"],
        "prev_close": sd.arrays["prev_close"],
    }

    def _price_eval(expr: ParsedExpression) -> _ExitRuleEval:
        ev = _evaluate(expr, price_columns, n, sd.code)
        return _ExitRuleEval(
            values=np.asarray(ev.values)[entry_idx:],
            nonfinite=np.asarray(ev.nonfinite, dtype=bool)[entry_idx:],
            lookback=int(expr.lookback),
            start_index=entry_idx,
        )

    close_eval = _price_eval(stage.close_condition.price)
    tp_eval = _price_eval(stage.take_profit.price)

    stop_evals: list[_ExitRuleEval] = []
    for expr in stage.stop_loss:
        required = set(expr.required_columns)
        ext_req = frozenset(required & _EXT_COLUMNS)
        base = sd.ext_start_for(ext_req) if ext_req else 0
        if entry_idx < base:
            raise ValueError(
                f"股票 {sd.code}：持仓行（{entry_idx}）早于退出表达式外部列可用起点（{base}），无法求值"
            )
        columns: dict[str, Any] = {}
        for column in required:
            if column in _EXT_COLUMNS:
                columns[column] = sd.exit_ext[column][base:]
            elif column == "entry_price":
                columns[column] = entry_price_full[base:]
            elif column == "holding_days":
                columns[column] = holding_days_full[base:]
            else:
                columns[column] = sd.arrays[column][base:]
        ev = _evaluate(expr, columns, n - base, sd.code)
        start = entry_idx - base
        stop_evals.append(
            _ExitRuleEval(
                values=np.asarray(ev.values, dtype=bool)[start:],
                nonfinite=np.asarray(ev.nonfinite, dtype=bool)[start:],
                lookback=int(expr.lookback),
                start_index=start,
            )
        )
    return close_eval, tp_eval, stop_evals


# ---------------------------------------------------------------------------
# 结果表构造
# ---------------------------------------------------------------------------


def _make_frame(
    rows: Sequence[Mapping[str, Any]],
    columns: Sequence[str],
    *,
    date_cols: Sequence[str] = (),
    float_cols: Sequence[str] = (),
    int_cols: Sequence[str] = (),
    bool_cols: Sequence[str] = (),
) -> pd.DataFrame:
    frame = pd.DataFrame(rows, columns=list(columns))
    for column in date_cols:
        frame[column] = (
            pd.to_datetime(frame[column]).astype("datetime64[ns]")
            if len(frame)
            else pd.Series([], dtype="datetime64[ns]")
        )
    for column in float_cols:
        frame[column] = (
            pd.to_numeric(frame[column], errors="raise").astype("float64")
            if len(frame)
            else pd.Series([], dtype="float64")
        )
    for column in int_cols:
        frame[column] = (
            pd.to_numeric(frame[column], errors="raise").astype("int64")
            if len(frame)
            else pd.Series([], dtype="int64")
        )
    for column in bool_cols:
        frame[column] = (
            frame[column].astype(bool) if len(frame) else pd.Series([], dtype="bool")
        )
    return frame[list(columns)]


def _build_daily_frame(rows: Sequence[Mapping[str, Any]]) -> pd.DataFrame:
    return _make_frame(
        rows,
        DAILY_COLUMNS,
        date_cols=("date",),
        float_cols=("cash", "market_value", "equity"),
        int_cols=("positions_count",),
    )


def _build_trade_frame(rows: Sequence[Mapping[str, Any]]) -> pd.DataFrame:
    return _make_frame(
        rows,
        TRADE_COLUMNS,
        date_cols=("date",),
        float_cols=("price", "cost", "entry_price", "target_amount"),
        int_cols=("shares", "holding_days", "pattern_score", "rank"),
    )


def _build_candidate_frame(rows: Sequence[Mapping[str, Any]]) -> pd.DataFrame:
    return _make_frame(
        rows,
        CANDIDATE_COLUMNS,
        date_cols=("date",),
        float_cols=("target_amount",),
        int_cols=("bonus_score", "rank"),
        bool_cols=("bullish_engulfing", "harami", "harami_cross", "selected"),
    )


def _build_position_frame(rows: Sequence[Mapping[str, Any]]) -> pd.DataFrame:
    return _make_frame(
        rows,
        POSITION_COLUMNS,
        date_cols=("entry_date",),
        float_cols=("entry_price", "last_close", "market_value"),
        int_cols=("shares", "holding_days"),
    )


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------


def run_stock_simulation(
    stage: StageSpec,
    *,
    start: str,
    end: str,
    initial_capital: float = 100_000.0,
    codes: Sequence[str] | None = None,
    data_dir: str | Path = STOCK_DATA_DIR,
    index_path: str | Path = DEFAULT_INDEX_PATH,
    breadth_path: str | Path = DEFAULT_BREADTH_PATH,
    strict_nonfinite: bool = False,
    allowed_dates: Sequence[str] | None = None,
) -> SimulationResult:
    """运行 Stage 4 全市场（或 ``codes`` 子集）股票筛选模拟。

    ``allowed_dates``（可选；Stage 5 研究用）：只在给定日期（YYYY-MM-DD）
    允许新开仓；其它日期仍正常评估已有持仓的退出。默认 None＝不限制。
    """
    if not isinstance(stage, StageSpec):
        raise ValueError(f"stage 必须是 StageSpec（由 load_stage_dict/load_stage_file 得到），收到 {type(stage).__name__}")
    capital = _validate_initial_capital(initial_capital)
    strict = bool(strict_nonfinite)
    allowed: set[str] | None = set(map(str, allowed_dates)) if allowed_dates is not None else None

    all_exprs: list[ParsedExpression] = [
        *stage.open_conditions,
        *stage.buy_conditions,
        *stage.stop_loss,
        stage.close_condition.price,
        stage.take_profit.price,
    ]
    required_ext: set[str] = set()
    for expr in all_exprs:
        required_ext |= set(expr.required_columns) & _EXT_COLUMNS
    required_ext_fs = frozenset(required_ext)
    require_index = "market_close" in required_ext_fs
    require_breadth = bool(required_ext_fs & {"up_count", "limit_down_count"})

    market = load_local_market(
        start=start,
        end=end,
        data_dir=data_dir,
        codes=codes,
        index_path=index_path,
        breadth_path=breadth_path,
        require_index=require_index,
        require_breadth=require_breadth,
    )
    calendar = market.calendar
    calendar_ns = calendar.to_numpy(dtype="datetime64[ns]").astype("int64").copy()
    calendar_values = calendar.to_numpy(dtype="datetime64[ns]")
    n_days = len(calendar)
    start_iso = _iso(calendar[0])
    end_iso = _iso(calendar[-1])
    end_ns = np.datetime64(calendar[-1].to_datetime64(), "ns")

    ext_series: dict[str, pd.Series] = {}
    if required_ext_fs:
        ext_series = _build_external_series(
            market,
            required_ext=required_ext_fs,
            start_ts=calendar[0],
            index_path=index_path,
            breadth_path=breadth_path,
        )

    tracker = _NonfiniteTracker(_rule_field_orders(stage))
    entry_specs: list[tuple[str, int, ParsedExpression]] = []
    for i, expr in enumerate(stage.open_conditions):
        entry_specs.append((f"open_condition[{i}]", i, expr))
    for i, expr in enumerate(stage.buy_conditions):
        entry_specs.append((f"buy_condition[{i}]", i, expr))

    exit_exprs: list[ParsedExpression] = [*stage.stop_loss, stage.close_condition.price, stage.take_profit.price]
    exit_raw_required: set[str] = set(_ENGINE_COLUMNS)
    exit_ext_required: set[str] = set()
    for expr in exit_exprs:
        required = set(expr.required_columns)
        exit_raw_required |= required & _RAW_COLUMNS
        exit_ext_required |= required & _EXT_COLUMNS

    # ---- 预计算：逐只股票 load 一次，求 entry 信号 / 非有限 / 候选 / 保留退出所需列 ----
    day_candidates: list[list[_Candidate]] = [[] for _ in range(n_days)]
    stocks: dict[str, _StockData] = {}
    skipped_empty = 0
    skipped_no_range = 0

    for code in market.codes:
        frame = market.load_stock(code)  # 每只股票只加载一次（全历史 qfq）
        if frame.empty:
            skipped_empty += 1
            continue
        dates = frame["date"].to_numpy(dtype="datetime64[ns]")
        keep = dates <= end_ns
        if not keep.all():
            frame = frame.loc[keep].reset_index(drop=True)
            dates = dates[keep]
        if frame.empty:
            skipped_no_range += 1
            continue
        n = len(frame)

        dates_i = dates.astype("int64")
        pos = np.searchsorted(calendar_ns, dates_i)
        clipped = np.clip(pos, 0, n_days - 1)
        in_cal = (pos < n_days) & (calendar_ns[clipped] == dates_i)
        cal_rows = np.flatnonzero(in_cal)
        if len(cal_rows) == 0:
            skipped_no_range += 1
            continue
        first_cal_row = int(cal_rows[0])
        if cal_rows[-1] - first_cal_row + 1 != len(cal_rows):
            raise ValueError(
                f"股票 {code}：区间内行不是完整前缀的后缀（内部错误），"
                f"cal_rows={cal_rows[:5].tolist()}..."
            )
        cal_positions = pos[cal_rows].astype(np.int32)

        raw: dict[str, np.ndarray] = {
            column: frame[column].to_numpy(dtype=np.float64)
            for column in ("open", "high", "low", "close", "prev_close", "volume", "amount")
        }
        limit_threshold = frame["limit_threshold"].to_numpy(dtype=np.float64)
        delisting = frame["delisting"].to_numpy(dtype=bool)

        ext_arrays: dict[str, np.ndarray] = {}
        if required_ext_fs:
            stock_index = pd.DatetimeIndex(dates)
            for column in required_ext_fs:
                ext_arrays[column] = ext_series[column].reindex(stock_index).to_numpy(
                    dtype=np.float64, na_value=np.nan
                )
        ext_start_cache: dict[frozenset[str], int] = {}

        def _ext_start(ext_req: frozenset[str]) -> int:
            if not ext_req:
                return 0
            cached = ext_start_cache.get(ext_req)
            if cached is not None:
                return cached
            ok = np.ones(n, dtype=bool)
            for column in ext_req:
                ok &= np.isfinite(ext_arrays[column])
            bad = np.flatnonzero(~ok)
            value = int(bad[-1]) + 1 if len(bad) else 0
            ext_start_cache[ext_req] = value
            return value

        # ---- entry 条件（逐表达式；ext 表达式用 start 前预热后的后缀） ----
        entry_pass = np.ones(len(cal_positions), dtype=bool)
        for field_name, _, expr in entry_specs:
            required = set(expr.required_columns)
            ext_req = frozenset(required & _EXT_COLUMNS)
            base = _ext_start(ext_req) if ext_req else 0
            if base > first_cal_row:
                raise ValueError(
                    f"股票 {code}：{field_name} 引用的外部列 {sorted(ext_req)} 在区间首日缺失"
                    f"（首个完整可用行 {base} > 区间首行 {first_cal_row}）；请检查指数/广度覆盖"
                )
            columns: dict[str, Any] = {}
            for column in required:
                if column in _EXT_COLUMNS:
                    columns[column] = ext_arrays[column][base:]
                else:
                    columns[column] = raw[column][base:]
            ev = _evaluate(expr, columns, n - base, code)
            ev_idx = cal_rows - base
            pass_bool = np.asarray(ev.values, dtype=bool)[ev_idx]
            entry_pass &= pass_bool
            nf = np.asarray(ev.nonfinite, dtype=bool)[ev_idx]
            nf_rel = np.flatnonzero(nf)
            if len(nf_rel):
                items: list[tuple[int, str, str, str]] = []
                for rel in nf_rel[:_NONFINITE_EXAMPLE_LIMIT]:
                    day_idx = int(cal_positions[rel])
                    items.append(
                        (int(calendar_ns[day_idx]), _iso(calendar[day_idx]), code, expr.source)
                    )
                tracker.add(field_name, count=int(len(nf_rel)), items=items)

        # ---- 候选项（entry 信号 + 非退市 + 收盘非涨停；是否已持仓/当日已卖在日循环过滤） ----
        signal_rel = np.flatnonzero(entry_pass)
        if len(signal_rel):
            rows = first_cal_row + signal_rel
            close_v = raw["close"][rows]
            prev_v = raw["prev_close"][rows]
            thr_v = limit_threshold[rows]
            delist_v = delisting[rows]
            with np.errstate(invalid="ignore"):
                can_limit = np.isfinite(prev_v) & (prev_v > 0.0)
                limit_up = can_limit & (close_v >= prev_v * (1.0 + thr_v))
            buyable = ~delist_v & ~limit_up
            patterns = detect_patterns(frame[["open", "high", "low", "close"]])
            be_all = patterns["bullish_engulfing"].to_numpy(dtype=bool)
            harami_all = patterns["harami"].to_numpy(dtype=bool)
            hc_all = patterns["harami_cross"].to_numpy(dtype=bool)
            bonus_all = patterns["bonus_score"].to_numpy(dtype=np.int64)
            for offset in np.flatnonzero(buyable):
                rel = int(signal_rel[offset])
                row = first_cal_row + rel
                day_idx = int(cal_positions[rel])
                day_candidates[day_idx].append(
                    _Candidate(
                        code=code,
                        row=row,
                        price=float(close_v[offset]),
                        bullish_engulfing=bool(be_all[row]),
                        harami=bool(harami_all[row]),
                        harami_cross=bool(hc_all[row]),
                        bonus_score=int(bonus_all[row]),
                    )
                )

        retained: dict[str, np.ndarray] = {}
        for column in exit_raw_required:
            retained[column] = raw[column]
        retained["limit_threshold"] = limit_threshold
        retained["delisting"] = delisting
        stocks[code] = _StockData(
            code=code,
            first_cal_row=first_cal_row,
            cal_positions=cal_positions,
            n=n,
            arrays=retained,
            exit_ext={column: ext_arrays[column] for column in exit_ext_required},
        )
        # 释放本只股票的完整 DataFrame / 临时数组（保留的 ndarray 仍被引用）
        del frame, raw, ext_arrays

    # ---- 日循环：退出 → 候选/买入 → 收盘盯市 ----
    cash = float(capital)
    positions: dict[str, _Position] = {}
    daily_rows: list[dict[str, Any]] = []
    trade_rows: list[dict[str, Any]] = []
    candidate_rows: list[dict[str, Any]] = []
    counts: dict[str, int] = {
        "candidates_total": 0,
        "buys": 0,
        "sells": 0,
        "selected": 0,
        "skipped_unaffordable": 0,
        "skipped_not_selected": 0,
        "blocked_closes": 0,
        "blocked_take_profits": 0,
        "blocked_stops": 0,
        "blocked_buys": 0,
        "nonfinite_events": 0,
    }

    for day_idx in range(n_days):
        today = calendar[day_idx]
        date_iso = _iso(today)
        date_int = int(calendar_ns[day_idx])
        sold_today: set[str] = set()

        # 1) 已有持仓（均为 buy_date < T）的退出：close → take_profit → stop_loss
        for code in sorted(positions.keys()):
            pos = positions.get(code)
            if pos is None:  # pragma: no cover - 单只单仓，防御
                continue
            sd = stocks[code]
            cal_pos = sd.cal_positions
            rel_day = int(np.searchsorted(cal_pos, day_idx))
            if rel_day >= len(cal_pos) or int(cal_pos[rel_day]) != day_idx:
                continue  # 停牌：无 bar → 不评估、不交易、holding_days 不增、last_close 不变
            row = sd.first_cal_row + rel_day
            hd_today = row - pos.entry_idx
            if hd_today <= 0:
                continue  # 防御性 T+1（已有持仓理论恒 >=1）
            arrays = sd.arrays
            pos.last_close = float(arrays["close"][row])
            pos.last_bar_idx = day_idx
            pos.holding_days = hd_today
            open_ = float(arrays["open"][row])
            high = float(arrays["high"][row])
            low = float(arrays["low"][row])
            close_ = float(arrays["close"][row])
            prev_close = float(arrays["prev_close"][row])
            threshold = float(arrays["limit_threshold"][row])
            rel_eval = hd_today  # row - entry_idx == 切片下标
            exited = False
            was_blocked = False

            # 1a) close_condition（日内）
            close_rule = stage.close_condition
            close_eval = pos.close_eval
            assert close_eval is not None
            if close_eval.ready_at(rel_eval):
                if bool(close_eval.nonfinite[rel_eval]):
                    tracker.add(
                        "close_condition.price",
                        count=1,
                        items=[(date_int, date_iso, code, close_rule.price.source)],
                    )
                else:
                    target = float(close_eval.values[rel_eval])
                    fill = _price_fill(close_rule.direction, target, open_, high, low)
                    if fill is not None:
                        if _sell_blocked(fill, prev_close, threshold):
                            counts["blocked_closes"] += 1
                            was_blocked = True
                        else:
                            cash, fee = _sell_cash_and_fee(cash, pos.shares, fill)
                            trade_rows.append(
                                {
                                    "date": today,
                                    "code": code,
                                    "side": "sell",
                                    "price": float(fill),
                                    "shares": int(pos.shares),
                                    "cost": float(fee),
                                    "reason": "close_condition",
                                    "entry_price": float(pos.entry_price),
                                    "holding_days": int(hd_today),
                                    "pattern_score": int(pos.entry_pattern_score),
                                    "rank": int(pos.entry_rank),
                                    "target_amount": float(pos.entry_target_amount),
                                }
                            )
                            counts["sells"] += 1
                            del positions[code]
                            sold_today.add(code)
                            exited = True
            if exited or was_blocked:
                continue

            # 1b) take_profit（日内；仅当 close_condition 未触发/未阻断）
            tp_rule = stage.take_profit
            tp_eval = pos.tp_eval
            assert tp_eval is not None
            if tp_eval.ready_at(rel_eval):
                if bool(tp_eval.nonfinite[rel_eval]):
                    tracker.add(
                        "take_profit.price",
                        count=1,
                        items=[(date_int, date_iso, code, tp_rule.price.source)],
                    )
                else:
                    target = float(tp_eval.values[rel_eval])
                    fill = _price_fill(tp_rule.direction, target, open_, high, low)
                    if fill is not None:
                        if _sell_blocked(fill, prev_close, threshold):
                            counts["blocked_take_profits"] += 1
                            was_blocked = True
                        else:
                            cash, fee = _sell_cash_and_fee(cash, pos.shares, fill)
                            trade_rows.append(
                                {
                                    "date": today,
                                    "code": code,
                                    "side": "sell",
                                    "price": float(fill),
                                    "shares": int(pos.shares),
                                    "cost": float(fee),
                                    "reason": "take_profit",
                                    "entry_price": float(pos.entry_price),
                                    "holding_days": int(hd_today),
                                    "pattern_score": int(pos.entry_pattern_score),
                                    "rank": int(pos.entry_rank),
                                    "target_amount": float(pos.entry_target_amount),
                                }
                            )
                            counts["sells"] += 1
                            del positions[code]
                            sold_today.add(code)
                            exited = True
            if exited or was_blocked:
                continue

            # 1c) stop_loss（收盘；仅当两条日内规则都未触发）
            stop_triggered = False
            for j, stop_eval in enumerate(pos.stop_evals):
                if not stop_eval.ready_at(rel_eval):
                    continue
                if bool(stop_eval.nonfinite[rel_eval]):
                    tracker.add(
                        f"stop_loss[{j}]",
                        count=1,
                        items=[(date_int, date_iso, code, stage.stop_loss[j].source)],
                    )
                elif bool(stop_eval.values[rel_eval]):
                    stop_triggered = True
            if stop_triggered:
                if _sell_blocked(close_, prev_close, threshold):
                    counts["blocked_stops"] += 1
                else:
                    cash, fee = _sell_cash_and_fee(cash, pos.shares, close_)
                    trade_rows.append(
                        {
                            "date": today,
                            "code": code,
                            "side": "sell",
                            "price": float(close_),
                            "shares": int(pos.shares),
                            "cost": float(fee),
                            "reason": "stop_loss",
                            "entry_price": float(pos.entry_price),
                            "holding_days": int(hd_today),
                            "pattern_score": int(pos.entry_pattern_score),
                            "rank": int(pos.entry_rank),
                            "target_amount": float(pos.entry_target_amount),
                        }
                    )
                    counts["sells"] += 1
                    del positions[code]
                    sold_today.add(code)
                    exited = True

        # 2) 候选与等权买入（C = 当日卖出回款后的现金）
        available_cash = cash
        raw_list = [
            cand
            for cand in day_candidates[day_idx]
            if cand.code not in positions and cand.code not in sold_today
        ]
        if allowed is not None and date_iso not in allowed:
            raw_list = []
        if raw_list:
            raw_list.sort(key=_code_sort_key)
            n_candidates = len(raw_list)
            counts["candidates_total"] += n_candidates
            one_lot_costs = np.array(
                [_buy_total(cand.price, 100) for cand in raw_list], dtype=np.float64
            )
            affordable_mask = one_lot_costs <= available_cash
            m_affordable = int(np.count_nonzero(affordable_mask))
            k = 0
            target_amount = 0.0
            eps_c = _EPS * max(1.0, abs(available_cash))
            if m_affordable > 0:
                affordable_costs = one_lot_costs[affordable_mask]
                prefix_max = np.maximum.accumulate(affordable_costs)
                for kk in range(m_affordable, 0, -1):
                    if float(prefix_max[kk - 1]) <= available_cash / kk + eps_c:
                        k = kk
                        break
                if k > 0:
                    target_amount = available_cash / k

            day_overshoot = 0.0  # 当日此前买入超过 target 的纯浮点噪声累计（只用于现金容差）
            affordable_seen = 0
            for rank, (cand, one_lot) in enumerate(zip(raw_list, one_lot_costs), start=1):
                if one_lot > available_cash:
                    counts["skipped_unaffordable"] += 1
                    candidate_rows.append(
                        {
                            "date": today,
                            "code": cand.code,
                            "bullish_engulfing": cand.bullish_engulfing,
                            "harami": cand.harami,
                            "harami_cross": cand.harami_cross,
                            "bonus_score": cand.bonus_score,
                            "rank": rank,
                            "selected": False,
                            "reason": "unaffordable",
                            "target_amount": 0.0,
                        }
                    )
                    continue
                affordable_seen += 1
                if affordable_seen > k:
                    counts["skipped_not_selected"] += 1
                    candidate_rows.append(
                        {
                            "date": today,
                            "code": cand.code,
                            "bullish_engulfing": cand.bullish_engulfing,
                            "harami": cand.harami,
                            "harami_cross": cand.harami_cross,
                            "bonus_score": cand.bonus_score,
                            "rank": rank,
                            "selected": False,
                            "reason": "not_selected_score",
                            "target_amount": 0.0,
                        }
                    )
                    continue

                # 前 k 只：选中（selected 表示被 k 规则选中；执行失败记 blocked_buy）
                counts["selected"] += 1
                sd = stocks[cand.code]
                row = cand.row
                price = float(cand.price)
                block_reason: str | None = None
                if bool(sd.arrays["delisting"][row]):
                    block_reason = "delisting"
                elif _is_limit_up(
                    price,
                    float(sd.arrays["prev_close"][row]),
                    float(sd.arrays["limit_threshold"][row]),
                ):
                    block_reason = "limit_up"
                elif not (math.isfinite(price) and price > 0.0):
                    block_reason = "invalid_price"
                elif cand.code in positions:
                    block_reason = "already_held"
                shares = 0
                total = 0.0
                fee = 0.0
                if block_reason is None:
                    shares, total, fee = _size_buy(
                        price,
                        target_amount,
                        cash,
                        eps=eps_c,
                        cash_slack=day_overshoot,
                    )
                    if shares <= 0:
                        block_reason = "zero_lots"
                if block_reason is not None:
                    counts["blocked_buys"] += 1
                    candidate_rows.append(
                        {
                            "date": today,
                            "code": cand.code,
                            "bullish_engulfing": cand.bullish_engulfing,
                            "harami": cand.harami,
                            "harami_cross": cand.harami_cross,
                            "bonus_score": cand.bonus_score,
                            "rank": rank,
                            "selected": True,
                            "reason": "blocked_buy",
                            "target_amount": float(target_amount),
                        }
                    )
                    continue

                if total > cash:
                    # _size_buy 已保证 total <= cash + day_overshoot + eps_c；此处只可能
                    # 是此前浮点边界买入累计超出 target 的极小量：现金夹到 0，不融资。
                    cash = 0.0
                else:
                    cash -= total
                day_overshoot += max(0.0, total - target_amount)
                if cash < 0.0:  # 防御
                    cash = 0.0

                pos = _Position(
                    code=cand.code,
                    shares=int(shares),
                    entry_date=today,
                    entry_price=price,
                    entry_idx=row,
                    entry_pattern_score=int(cand.bonus_score),
                    entry_rank=int(rank),
                    entry_target_amount=float(target_amount),
                    last_close=price,
                    last_bar_idx=day_idx,
                    holding_days=0,
                )
                close_eval, tp_eval, stop_evals = _build_exit_evals(sd, pos, stage)
                pos.close_eval = close_eval
                pos.tp_eval = tp_eval
                pos.stop_evals = stop_evals
                positions[cand.code] = pos
                counts["buys"] += 1
                trade_rows.append(
                    {
                        "date": today,
                        "code": cand.code,
                        "side": "buy",
                        "price": price,
                        "shares": int(shares),
                        "cost": float(fee),
                        "reason": _BUY_REASON,
                        "entry_price": price,
                        "holding_days": 0,
                        "pattern_score": int(cand.bonus_score),
                        "rank": int(rank),
                        "target_amount": float(target_amount),
                    }
                )
                candidate_rows.append(
                    {
                        "date": today,
                        "code": cand.code,
                        "bullish_engulfing": cand.bullish_engulfing,
                        "harami": cand.harami,
                        "harami_cross": cand.harami_cross,
                        "bonus_score": cand.bonus_score,
                        "rank": rank,
                        "selected": True,
                        "reason": "selected",
                        "target_amount": float(target_amount),
                    }
                )

        # 3) 收盘盯市
        market_value = 0.0
        for pos in positions.values():
            market_value += float(pos.shares) * float(pos.last_close)
        equity = cash + market_value
        daily_rows.append(
            {
                "date": today,
                "cash": float(cash),
                "market_value": float(market_value),
                "equity": float(equity),
                "positions_count": int(len(positions)),
            }
        )

    # ---- strict 非有限：收集后硬失败（首例最早；不返回部分结果）----
    if strict and tracker.total > 0:
        first = tracker.earliest()
        raise ValueError(
            f"strict_nonfinite=True：检测到 {tracker.total} 个有效数据上的算术非有限事件；"
            f"首例：股票 {first['code']} 日期 {first['date']} 字段 {first['field']} "
            f"表达式 {first['expr']!r}；关闭 strict_nonfinite 后按“不触发”处理并计数。"
        )

    counts["nonfinite_events"] = int(tracker.total)

    # ---- 结果表 ----
    daily = _build_daily_frame(daily_rows)
    trades = _build_trade_frame(trade_rows)
    candidates = _build_candidate_frame(candidate_rows)

    position_rows: list[dict[str, Any]] = []
    for code in sorted(positions.keys()):
        pos = positions[code]
        position_rows.append(
            {
                "code": code,
                "shares": int(pos.shares),
                "entry_date": pos.entry_date,
                "entry_price": float(pos.entry_price),
                "last_close": float(pos.last_close),
                "market_value": float(int(pos.shares) * float(pos.last_close)),
                "holding_days": int(pos.holding_days),
            }
        )
    stale_codes = [
        code for code in sorted(positions.keys()) if positions[code].last_bar_idx < n_days - 1
    ]
    positions_frame = _build_position_frame(position_rows)

    # ---- 指标 / summary ----
    metrics = performance_metrics(daily, capital)
    yearly = yearly_performance(daily, capital)
    trade_stats = round_trip_stats(trades)

    warnings: list[str] = []
    if tracker.total > 0:
        warnings.append(
            f"存在 {tracker.total} 个有效数据上的算术非有限事件（已按不触发处理并计数；"
            "详见 nonfinite_examples / nonfinite_by_rule）。"
        )
    blocked_exits = (
        counts["blocked_closes"] + counts["blocked_take_profits"] + counts["blocked_stops"]
    )
    if blocked_exits > 0:
        warnings.append(
            f"有 {blocked_exits} 次已触发退出因跌停/成交价限制被阻断（不穿透到低优先级规则，"
            "次日重新评估；明细见 counts）。"
        )
    if counts["blocked_buys"] > 0:
        warnings.append(
            f"有 {counts['blocked_buys']} 次已选中买入在执行时被拦截（跳过、不重新分配资金）。"
        )
    if stale_codes:
        warnings.append(
            "期末持有仓位对应股票数据在区间结束前已无新行情（按最后可用收盘价估值，"
            "未强制平仓）：" + "、".join(stale_codes) + "。"
        )
    if skipped_empty or skipped_no_range:
        warnings.append(
            f"有 {skipped_empty} 只股票为空/全停牌、{skipped_no_range} 只股票在区间内无有效行情，"
            "已跳过（不产生信号/交易）。"
        )
    if require_breadth:
        warnings.append(_BREADTH_WARNING)

    data_summary: dict[str, Any] = {
        "stocks_in_universe": int(len(market.codes)),
        "stocks_simulated": int(len(stocks)),
        "stocks_skipped_empty": int(skipped_empty),
        "stocks_skipped_no_data_in_range": int(skipped_no_range),
        "trading_days": int(n_days),
        "start_date": start_iso,
        "end_date": end_iso,
        "require_index": bool(require_index),
        "require_breadth": bool(require_breadth),
        "qfq_note": _QFQ_NOTE,
        "kline_score_note": _KLINE_SCORE_NOTE,
        "breadth_note": _BREADTH_WARNING if require_breadth else None,
        "constraints_note": _CONSTRAINTS_NOTE,
        "end_positions_count": int(len(position_rows)),
        "end_positions_without_recent_bar": stale_codes,
    }

    summary: dict[str, Any] = {
        "stage_id": stage.stage_id,
        "stage_name": stage.name,
        "start_date": start_iso,
        "end_date": end_iso,
        "initial_capital": float(capital),
        "metrics": metrics,
        "yearly": yearly,
        "trade_stats": trade_stats,
        "counts": counts,
        "data_summary": data_summary,
        "warnings": warnings,
        "strict_nonfinite": bool(strict),
        "nonfinite_examples": tracker.examples(),
        "nonfinite_by_rule": dict(tracker.by_rule),
    }

    return SimulationResult(
        summary=summary,
        daily=daily,
        trades=trades,
        candidates=candidates,
        positions=positions_frame,
    )
