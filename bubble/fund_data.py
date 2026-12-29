"""ETF 前复权日线（baostock）与现金收益序列（Bubble 阶段 3 / Task 2）。

本模块是新 ETF 取数入口，**不改** ``bubble/sources.py`` 的既有 ETF 行为（旧入口仍只走
akshare、``source="baostock"`` 对 ETF 仍报不支持）。阶段 3 的永久组合/风险验证统一用
``fetch_etf_qfq_baostock`` 取数，用 ``load_cash_yield`` 读取现金收益或回退到假设利率。

ETF 数据来源与口径
------------------
- 数据源：baostock ``query_history_k_data_plus``，``adjustflag="2"``（前复权），
  ``frequency="d"``，字段逐字为 ``date,open,high,low,close,preclose,volume,amount,tradestatus``
  （见 ``_BAOSTOCK_FIELDS``）。``open/high/low/close`` 即 baostock 返回的 qfq 价，
  **原值保留**（不取整、不平移、不由 close 反推）；``prev_close`` 直接取 ``preclose``，
  **不由前一行 close 补齐**（baostock 某行 preclose 为空时保留 NaN，消费方按自身规则
  决定是否硬失败）；``volume`` 的空串/空白/缺失记为 ``0.0`` 表示停牌；``amount`` 缺失
  保留 NaN；``tradestatus`` 只接受 0/1（可写成 ``"1.0"`` 等数值字符串），输出 int64。
- 输出列固定为 ``ETF_COLUMNS``（11 列）::

      date, open, high, low, close, prev_close, volume, amount,
      tradestatus, source, snapshot_date

  ``date`` / ``snapshot_date`` 为 ``datetime64[ns]``；OHLC/prev_close/volume/amount 为
  float64；``tradestatus`` 为 int64；``source`` 恒为 ``"baostock"``；``snapshot_date``
  为抓取当天（缓存命中保留缓存里的原快照日）。**没有**旧 ``sources.py`` 的 ``is_st``
  / ``adjust_available`` 列（ETF 不适用 ST 判断；来源即 qfq）。
- 代码：用 ``bubble.sources.normalize_code`` 归一化，``510300`` / ``sh510300`` /
  ``sh.510300`` 均查询 ``sh.510300``。输出顺序按日期升序；重复日期是数据错误
  （硬失败，不去重）。
- 校验（全部在写入缓存/返回之前）：baostock 原始列齐全；``date`` 可解析且唯一；
  OHLC 每行有限且严格 > 0（**停牌行也必须是正的昨收价**，0/NaN/inf 一律硬失败）；
  ``volume`` 有限且 >= 0；``amount`` 有限且 >= 0（允许缺失）；``tradestatus`` ∈ {0,1}；
  最后用 ``bubble.data.validate_coverage``（7 个自然日容差）校验覆盖请求区间，并按
  请求区间裁剪、再校验一次裁剪结果。覆盖不足、区间内无行均硬失败，绝不静默缩短。

缓存口径
--------
- 路径：``<cache_dir>/<exchange><digits>.csv``，默认 ``data/cache/etf_bs``（独立于旧
  akshare 的 ``data/cache/etf``，避免混源），如 ``data/cache/etf_bs/sh510300.csv``。
- 命中条件：文件存在、``ETF_COLUMNS`` 列齐全、所有行 ``source == "baostock"``、内容
  通过同样的数据校验、且**精确覆盖请求端点**（``min(date) <= start`` 且
  ``max(date) >= end``；按请求区间裁剪后仍满足）。缓存命中**不使用** 7 天容差：
  否则请求 ``[start, T+1]`` 会命中只到 ``T`` 的旧缓存而漏掉最新一天，或者请求
  ``[T-1, end]`` 命中起点晚一天的旧缓存。因此调用方（Task 4/8）应把 ``start``/``end``
  归一化为**实际交易日**（如指数日历的首/末交易日）；非交易日端点即使数据在抓取
  容差内可取得，也不会命中缓存（会重抓）。命中后按请求区间裁剪返回、保留缓存中的
  ``snapshot_date``、不触网。中间缺行、停牌行、目标交易日是否缺失仍由 Task 4 的
  指数日历校验负责（本模块只保证端点覆盖与行内容合法）。
- 未命中（不存在 / 缺列 / 损坏 / 来源混杂 / 端点未覆盖）→ 视为无缓存，走 baostock
  重抓并覆盖写整段请求结果。``refresh=True`` 跳过读缓存直接重抓并覆盖写。
  ``cache_dir=None`` 不读也不写缓存。只使用 baostock 单一来源，绝不把旧缓存或其它源
  的行拼进来；缓存不可用且网络失败时最终抛 ``ValueError``。
- 写入内容 = 本次返回的裁剪后 DataFrame（列顺序即 ``ETF_COLUMNS``，UTF-8 CSV）；
  写入失败（``OSError``，如缓存路径被文件占用）包装为点名代码/区间/来源的
  ``ValueError``。

网络与重试
----------
- ``_load_baostock`` 惰性导入 baostock，测试可 monkeypatch 注入 fake；全程不联网。
- **分页检测（重要）**：baostock ``ResultData`` 每页 2000 行；翻页失败时 ``next()``
  可能只返回 ``False`` 而不抛异常，``error_code`` 甚至保持 ``"0"``（静默截断）。因此
  每次尝试读完行后显式检查：
  (a) 循环结束后 ``result.error_code`` 必须仍为 ``"0"``（非 0 → 分页/查询失败）；
  (b) 最后一页仍为满页（``len(result.data) == per_page_count``，默认 2000）却已停止
      翻页 → 分页未完成/静默截断（真实 baostock 正常终止时末页 < 2000 或已清空）；
  (c) 返回行的最大日期早于 ``end - 7 天`` → 未覆盖请求终点/疑似截断。
  三者都抛 ``RuntimeError`` 交给重试循环（首次分页失败、重试成功即返回完整数据）。
- 登录/查询/空结果/分页失败/loader 异常等“传输或服务类”失败，每次调用最多尝试
  ``RETRIES``（3）次，失败间隔 ``RETRY_DELAY_SECONDS * attempt`` 秒（0.5、1.0；测试可
  monkeypatch ``_sleep``）；每次尝试结束都在 ``finally`` 中 ``logout()``（登出失败不
  掩盖原结果/异常）。baostock 0.9.x 不提供逐次调用超时参数，故每次尝试期间临时设置
  ``socket.setdefaulttimeout(SOCKET_TIMEOUT_SECONDS)`` 并在 ``finally`` 恢复（进程级
  全局设置，本模块按顺序取数、非线程并发场景使用）。
- 行内容校验失败（非法 OHLC/volume/amount/tradestatus、重复/非法日期、缺列等）属于
  数据问题，**不重试**，也不写缓存；覆盖不足中“起点过晚”/“区间内无行”同样不重试，
  但“终点未达容差边界”会先在 ``_query_once`` 内按 (c) 作为疑似分页截断重试，最终
  仍以 ``ValueError`` 报告覆盖不足。全部失败抛 ``ValueError``，消息统一包含 baostock
  代码、请求区间（``YYYY-MM-DD ~ YYYY-MM-DD``）与 ``来源 baostock``；原始异常保留为
  ``__cause__``。调用方（Task 4/8）需要有限失败、快速失败时可调小 ``RETRIES`` /
  ``SOCKET_TIMEOUT_SECONDS`` 或 monkeypatch ``_load_baostock``。

现金收益（§10.6）
-----------------
- ``load_cash_yield(path=None, fallback_annual_yield=0.015)`` 读取
  ``data/derived/cash_yield.csv``（``path=None`` 时取 ``DEFAULT_CASH_YIELD_PATH``）。
  列：``date,annual_yield`` 或 ``date,daily_yield``（两者都有时**优先 annual_yield**；
  多余列忽略）。收益率为**小数**（``0.015`` = 1.5%），须有限且 >= 0；不按百分数换算。
- ``daily_yield`` 视为日收益率小数，按 ``(1 + daily_yield) ** 365 - 1`` 年化后放入
  ``annual_yields``，与消费方 ``(1 + y) ** (Δdays / 365) - 1`` 的计息口径一致。
- 文件**不存在 / 为空（0 字节或仅空白） / 只有表头无数据行** → 回退：
  ``CashYield(source="fallback", annual_yields={}, fallback_annual_yield=fallback)``。
  文件存在但无法读取/解析、缺列、日期非法、重复日期、收益率非数值/空/负/inf 等 →
  ``ValueError``（消息含 ``cash_yield`` 与路径），**不会**把坏文件静默降级为 fallback。
  文件来源也会保留 ``fallback_annual_yield``，供消费方在覆盖不足时自行回退并标注。
- 日期归一化为午夜 ``datetime64[ns]`` / ``pd.Timestamp``，输出映射按日期升序、唯一；
  文件行顺序任意（会排序），同一天重复（含 ``2024-01-02`` 与 ``2024-01-02 00:00:00``）
  报错。``load_cash_yield`` **不要求任何区间覆盖**（不知道消费方区间），由消费方校验。
- ``CashYield.annual_yield_on(day)``：
  * ``source == "fallback"``：恒返回 ``fallback_annual_yield``；
  * ``source == "file"``：**严格按自然日精确匹配**——``day``（``pd.Timestamp`` / 日期
    字符串 / ``date``，归一化到午夜）必须在 ``annual_yields`` 中，否则 ``ValueError``；
    **不沿用旧值/不前向填充**。稀疏文件（如仅两行跨十年）只有那两天可取值，其余日期
    全部报错，不会把旧利率当成真实余额宝数据。
- **Task 4 覆盖交接**：消费方必须对每个处理/计息日调用 ``annual_yield_on(day)``（或检查
  ``day in annual_yields``）；只要有一天缺失，就整体回退到 ``fallback_annual_yield`` 并
  标注 ``cash_yield_source="fallback"``（或按设计硬失败），**不得**把稀疏/不连续文件
  标注为真实 ``"file"``。文件来源仍保留 ``fallback_annual_yield`` 供该回退使用。
- TWR/IRR 只借口径、不引入任何新依赖；本模块不做计息、不读写账本、不联网抓余额宝。
"""

from __future__ import annotations

import datetime as _dt
import socket
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Mapping

import numpy as np
import pandas as pd

from bubble import data, sources

__all__ = [
    "PROJECT_ROOT",
    "DEFAULT_ETF_CACHE_DIR",
    "DEFAULT_CASH_YIELD_PATH",
    "ETF_COLUMNS",
    "RETRIES",
    "RETRY_DELAY_SECONDS",
    "SOCKET_TIMEOUT_SECONDS",
    "DEFAULT_FALLBACK_ANNUAL_YIELD",
    "CashYield",
    "fetch_etf_qfq_baostock",
    "load_cash_yield",
]

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# ETF 缓存独立命名空间：不与旧 sources.fetch_daily 的 akshare cache（cache/etf）混用
DEFAULT_ETF_CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "etf_bs"
# 现金收益真实序列默认位置；缺失时回退到 fallback_annual_yield
DEFAULT_CASH_YIELD_PATH = PROJECT_ROOT / "data" / "derived" / "cash_yield.csv"

# 输出列契约（11 列，无 is_st / adjust_available）
ETF_COLUMNS = (
    "date",
    "open",
    "high",
    "low",
    "close",
    "prev_close",
    "volume",
    "amount",
    "tradestatus",
    "source",
    "snapshot_date",
)

# 每个 baostock 调用最多尝试次数（含首次）；仅对传输/服务类失败重试
RETRIES = 3
# 第 attempt 次失败后等待 RETRY_DELAY_SECONDS * attempt 秒（0.5、1.0）
RETRY_DELAY_SECONDS = 0.5
# 单次网络尝试期间临时设置的 socket 默认超时（秒）；baostock 无逐次 timeout 参数。
# 实测全历史（2014-01~2025-03，约 2733 行）一次查询约 7~15 秒，服务器繁忙时可能更久；
# Task 8 若仍频繁超时可调大本常量或缩小单次请求区间（注意缓存不合并分段，见模块说明）。
SOCKET_TIMEOUT_SECONDS = 30.0

DEFAULT_FALLBACK_ANNUAL_YIELD = 0.015

# baostock 请求字段（逐字；顺序即请求顺序）
_BAOSTOCK_FIELDS = "date,open,high,low,close,preclose,volume,amount,tradestatus"
_REQUIRED_RAW_COLUMNS = tuple(_BAOSTOCK_FIELDS.split(","))
_OHLC_COLUMNS = ("open", "high", "low", "close")
_FLOAT_COLUMNS = ("open", "high", "low", "close", "prev_close", "volume", "amount")
# baostock ResultData 默认每页行数（baostock.common.contants.BAOSTOCK_PER_PAGE_COUNT）；
# 不 import baostock（惰性加载），仅在 fake 未提供 per_page_count 时作为回退。
_BAOSTOCK_PAGE_SIZE = 2000


# --------------------------------------------------------------------------- 惰性入口 / 可测钩子


def _today() -> _dt.date:
    """返回抓取当天；单独抽出便于测试固定 ``snapshot_date``。"""
    return _dt.date.today()


def _load_baostock():
    """惰性导入 baostock；测试 monkeypatch 本函数注入 fake，不触网。"""
    import baostock  # noqa: PLC0415 -- 惰性导入是有意的

    return baostock


def _sleep(seconds: float) -> None:
    """重试退避；测试 monkeypatch 为记录函数以避免真实等待。"""
    time.sleep(seconds)


@contextmanager
def _socket_timeout(seconds: float) -> Iterator[None]:
    """单次尝试期间临时设置 socket 默认超时，``finally`` 恢复原值。

    baostock 0.9.x 的 ``query_history_k_data_plus`` 不暴露超时参数、内部也未设置
    socket 超时；不设超时可能在网络半开时无限阻塞。``socket.setdefaulttimeout`` 是
    进程级设置，不适合多线程并发取数——本模块/CLI/回测均按顺序取数。
    """
    previous = socket.getdefaulttimeout()
    socket.setdefaulttimeout(seconds)
    try:
        yield
    finally:
        socket.setdefaulttimeout(previous)


# --------------------------------------------------------------------------- 日期 / 数值解析


def _clean_date_value(value: object) -> object:
    """把 CSV 读出的整数/整值浮点日期（如 ``20240102``）转字符串，避免被当 epoch 纳秒。"""
    if isinstance(value, (bool, np.bool_)):
        return value
    if isinstance(value, (int, np.integer)):
        return str(int(value))
    if isinstance(value, (float, np.floating)) and not np.isnan(value):
        if float(value).is_integer():
            return str(int(value))
    return value


def _normalize_day(value: object) -> pd.Timestamp:
    """把 ``pd.Timestamp`` / 日期字符串 / date 归一化为午夜 ``datetime64[ns]``。"""
    value = _clean_date_value(value)
    try:
        ts = pd.Timestamp(value)  # type: ignore[arg-type]
    except Exception as exc:  # noqa: BLE001 -- 任何解析失败统一 ValueError
        raise ValueError(
            f"非法日期：{value!r}（需 YYYY-MM-DD / YYYYMMDD / pd.Timestamp）"
        ) from exc
    if ts is pd.NaT or pd.isna(ts):
        raise ValueError(f"非法日期：{value!r}（日期为空/NaT）")
    if ts.tzinfo is not None:
        ts = ts.tz_localize(None)  # 统一为 naive，按本地墙上日期处理
    return ts.normalize()


def _parse_bound(value: object, *, label: str, code: str) -> pd.Timestamp:
    """解析请求区间端点；失败信息点名代码与端点标签。"""
    if not isinstance(value, (str, pd.Timestamp, _dt.datetime, _dt.date)):
        raise ValueError(
            f"ETF 日线请求区间非法（代码 {code}，来源 baostock）：{label}日期 {value!r} 类型不支持"
            "（需 YYYY-MM-DD / YYYYMMDD / pd.Timestamp）"
        )
    text = value.strip() if isinstance(value, str) else value
    try:
        return _normalize_day(text)
    except ValueError as exc:
        raise ValueError(
            f"ETF 日线请求区间非法（代码 {code}，来源 baostock）：{label}日期 {value!r} 无法解析"
            "（需 YYYY-MM-DD / YYYYMMDD / pd.Timestamp）"
        ) from exc


def _parse_range(start: object, end: object, *, code: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    """解析并校验请求区间（含端点、升序）。"""
    start_ts = _parse_bound(start, label="起始", code=code)
    end_ts = _parse_bound(end, label="结束", code=code)
    if start_ts > end_ts:
        raise ValueError(
            f"ETF 日线请求区间非法（代码 {code}，来源 baostock）：起点 "
            f"{start_ts.date().isoformat()} 晚于终点 {end_ts.date().isoformat()}"
        )
    return start_ts, end_ts


def _range_label(start_ts: pd.Timestamp, end_ts: pd.Timestamp) -> str:
    return f"{start_ts.date().isoformat()} ~ {end_ts.date().isoformat()}"


def _fetch_error(
    code: str, start_ts: pd.Timestamp, end_ts: pd.Timestamp, detail: str
) -> ValueError:
    """统一的 fetch 失败信息：点名代码、请求区间、来源 baostock。"""
    return ValueError(
        f"ETF 前复权日线获取失败（代码 {code}，请求区间 {_range_label(start_ts, end_ts)}，"
        f"来源 baostock）：{detail}"
    )


def _coerce_date_series(series: pd.Series, *, label: str) -> pd.Series:
    """把日期列解析为午夜 ``datetime64[ns]``；非法文本抛 ``ValueError``（含列名）。"""
    try:
        if pd.api.types.is_datetime64_any_dtype(series):
            parsed = pd.Series(pd.to_datetime(series), index=series.index)
        else:
            cleaned = series.astype(object).map(
                lambda value: (
                    value.strip() if isinstance(value, str) else _clean_date_value(value)
                )
            )
            parsed = pd.to_datetime(cleaned, errors="raise", format="mixed")
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{label} 列存在非法日期：{exc}") from exc
    if parsed.dt.tz is not None:
        parsed = parsed.dt.tz_localize(None)
    return parsed.dt.normalize().astype("datetime64[ns]")


def _coerce_numeric(series: pd.Series, column: str) -> pd.Series:
    """数值列转 float64：去空白；空串/空白→NaN；非数值文本抛 ``ValueError``（含列名）。"""
    if pd.api.types.is_numeric_dtype(series):
        numeric = pd.to_numeric(series, errors="raise")
    else:
        cleaned = series.astype(object).map(
            lambda value: (
                np.nan
                if isinstance(value, str) and value.strip() == ""
                else value.strip() if isinstance(value, str) else value
            )
        )
        try:
            numeric = pd.to_numeric(cleaned, errors="raise")
        except (ValueError, TypeError) as exc:
            raise ValueError(f"{column} 列存在非数值内容：{exc}") from exc
    return numeric.astype("float64")


def _coerce_tradestatus(values: pd.Series) -> pd.Series:
    """``tradestatus`` 只接受数值 0/1，输出 int64；其他值（含空/NaN/2）→ ValueError。"""
    array = values.to_numpy(dtype="float64")
    valid = np.isfinite(array) & np.isin(array, (0.0, 1.0))
    if not valid.all():
        bad = values.index[~valid][:5]
        sample = [repr(values.loc[index]) for index in bad]
        raise ValueError(f"tradestatus 必须为数值 0 或 1（非法值样例：{sample}）")
    return pd.Series(array.round().astype("int64"), index=values.index, dtype="int64")


# --------------------------------------------------------------------------- 校验 / 规整


def _bad_dates(dates: pd.Series, mask: np.ndarray) -> list[str]:
    """把布尔掩码对应的日期转成 ISO 字符串（最多 5 个，用于错误信息）。"""
    return [ts.date().isoformat() for ts in dates[mask][:5]]


def _validate_etf_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """按 ``ETF_COLUMNS`` 契约校验并定型；失败抛 ``ValueError``（由调用方补上下文）。

    入参 frame 必须已有 ``ETF_COLUMNS`` 的 11 列且为已解析类型；本函数负责：日期非空、
    唯一、升序；OHLC 有限正数；prev_close 有限正数或 NaN（允许缺失、不补值）；volume
    有限且 >= 0；amount 有限且 >= 0 或 NaN；tradestatus ∈ {0,1}；snapshot_date 非空；
    source 恒为 baostock；最后统一 dtype/列顺序/索引。
    """
    out = frame.copy()
    out["date"] = pd.to_datetime(out["date"]).astype("datetime64[ns]")
    if out["date"].isna().any():
        raise ValueError("date 列存在缺失日期")
    duplicated = out["date"].duplicated(keep=False)
    if duplicated.any():
        duplicate_dates = sorted(
            {ts.date().isoformat() for ts in out["date"][duplicated]}
        )
        raise ValueError(f"date 列存在重复日期：{duplicate_dates}")
    out = out.sort_values("date", kind="mergesort").reset_index(drop=True)
    dates = out["date"]

    for column in _OHLC_COLUMNS:
        values = out[column].to_numpy(dtype="float64")
        bad = ~np.isfinite(values) | (values <= 0)
        if bad.any():
            raise ValueError(
                f"OHLC 校验失败：{column} 必须为有限正数（> 0），"
                f"非法日期：{_bad_dates(dates, bad)}"
            )

    prev_close = out["prev_close"].to_numpy(dtype="float64")
    prev_present = ~np.isnan(prev_close)
    bad_prev = prev_present & (~np.isfinite(prev_close) | (prev_close <= 0))
    if bad_prev.any():
        raise ValueError(
            "prev_close 必须为有限正数或缺失（不补值），"
            f"非法日期：{_bad_dates(dates, bad_prev)}"
        )

    volume = out["volume"].to_numpy(dtype="float64")
    bad_volume = ~np.isfinite(volume) | (volume < 0)
    if bad_volume.any():
        raise ValueError(
            f"volume 必须为有限且 >= 0 的数值，非法日期：{_bad_dates(dates, bad_volume)}"
        )

    amount = out["amount"].to_numpy(dtype="float64")
    amount_present = ~np.isnan(amount)
    bad_amount = amount_present & (~np.isfinite(amount) | (amount < 0))
    if bad_amount.any():
        raise ValueError(
            "amount 必须为有限且 >= 0 的数值或缺失，"
            f"非法日期：{_bad_dates(dates, bad_amount)}"
        )

    tradestatus = out["tradestatus"].to_numpy()
    if not np.isin(tradestatus, (0, 1)).all():
        raise ValueError("tradestatus 必须为 0 或 1")

    snapshot = pd.to_datetime(out["snapshot_date"]).astype("datetime64[ns]")
    if snapshot.isna().any():
        raise ValueError("snapshot_date 列存在缺失值")

    out["date"] = dates.astype("datetime64[ns]")
    for column in _FLOAT_COLUMNS:
        out[column] = out[column].astype("float64")
    out["tradestatus"] = out["tradestatus"].astype("int64")
    out["source"] = pd.Series(["baostock"] * len(out), index=out.index, dtype=object)
    out["snapshot_date"] = pd.Series(
        snapshot.to_numpy(), index=out.index, dtype="datetime64[ns]"
    )
    return out.loc[:, list(ETF_COLUMNS)].reset_index(drop=True)


def _normalize_baostock_frame(raw: pd.DataFrame, *, snapshot: pd.Timestamp) -> pd.DataFrame:
    """baostock 原始结果（按列名映射）→ ``ETF_COLUMNS`` 契约帧（尚未裁剪/覆盖校验）。"""
    missing = [column for column in _REQUIRED_RAW_COLUMNS if column not in raw.columns]
    if missing:
        raise ValueError(f"baostock 返回缺少列：{missing}")

    out = pd.DataFrame(index=raw.index)
    out["date"] = _coerce_date_series(raw["date"], label="date")
    for column in _OHLC_COLUMNS:
        out[column] = _coerce_numeric(raw[column], column)
    out["prev_close"] = _coerce_numeric(raw["preclose"], "preclose")
    out["volume"] = _coerce_numeric(raw["volume"], "volume").fillna(0.0)
    out["amount"] = _coerce_numeric(raw["amount"], "amount")
    out["tradestatus"] = _coerce_tradestatus(
        _coerce_numeric(raw["tradestatus"], "tradestatus")
    )
    out["source"] = pd.Series(["baostock"] * len(out), index=out.index, dtype=object)
    out["snapshot_date"] = pd.Series(
        [pd.Timestamp(snapshot)] * len(out), index=out.index, dtype="datetime64[ns]"
    )
    return _validate_etf_frame(out)


def _normalize_cache_frame(raw: pd.DataFrame) -> pd.DataFrame:
    """缓存 CSV 帧 → 与在线抓取一致的 ``ETF_COLUMNS`` 契约帧；任何不符抛 ValueError。"""
    missing = [column for column in ETF_COLUMNS if column not in raw.columns]
    if missing:
        raise ValueError(f"缓存文件缺列 {missing}")
    source_text = raw["source"].astype(str).str.strip()
    foreign = sorted(set(source_text[source_text != "baostock"]))
    if foreign:
        raise ValueError(f"缓存 source 非 baostock（可能混源）：{foreign}")

    out = pd.DataFrame(index=raw.index)
    out["date"] = _coerce_date_series(raw["date"], label="date")
    for column in ("open", "high", "low", "close"):
        out[column] = _coerce_numeric(raw[column], column)
    out["prev_close"] = _coerce_numeric(raw["prev_close"], "prev_close")
    out["volume"] = _coerce_numeric(raw["volume"], "volume").fillna(0.0)
    out["amount"] = _coerce_numeric(raw["amount"], "amount")
    out["tradestatus"] = _coerce_tradestatus(
        _coerce_numeric(raw["tradestatus"], "tradestatus")
    )
    out["source"] = pd.Series(["baostock"] * len(out), index=out.index, dtype=object)
    out["snapshot_date"] = _coerce_date_series(
        raw["snapshot_date"], label="snapshot_date"
    )
    return _validate_etf_frame(out)


# --------------------------------------------------------------------------- baostock 查询


def _result_page_size(result) -> int:
    """结果集声明的每页行数；缺失/非法时回退 baostock 默认 2000。"""
    raw = getattr(result, "per_page_count", None)
    try:
        size = int(raw)
    except (TypeError, ValueError):
        size = 0
    return size if size > 0 else _BAOSTOCK_PAGE_SIZE


def _check_pagination_complete(
    result,
    rows: list[list[str]],
    columns: list[str],
    bs_code: str,
    start_ts: pd.Timestamp,
    end_ts: pd.Timestamp,
) -> None:
    """读完行后检查 baostock 分页是否完整；不完整/失败抛 ``RuntimeError`` 触发重试。

    baostock ``ResultData.next()`` 翻页失败时可能只返回 ``False``（不抛异常），
    ``error_code`` 也可能保持 ``"0"``（发送/接收失败或页码异常时）。这里显式检查：

    1. 循环结束后 ``result.error_code`` 必须仍为 ``"0"``；
    2. 最后一页仍是满页（``len(result.data) == per_page_count``）却已停止翻页
       → 分页未完成/静默截断（正常终止时末页不足一页，或下一页为空页被清空）；
    3. 返回行最大日期早于 ``end - 7 天``（``data.COVERAGE_TOLERANCE_DAYS``）
       → 未覆盖请求终点，疑似分页截断（无分页元数据的 fake 也能被兜住）。

    以上均视为可重试的传输/服务类问题；行内容校验仍由后续规整负责（不重试）。
    """
    error_code = getattr(result, "error_code", "0")
    if str(error_code) != "0":
        raise RuntimeError(
            f"baostock 分页查询失败（{bs_code}，{_range_label(start_ts, end_ts)}）："
            f"error_code={error_code!r}，{getattr(result, 'error_msg', '')}"
        )

    page_data = getattr(result, "data", None)
    try:
        page_len = len(page_data) if page_data is not None else 0
    except TypeError:  # 非序列的 data 属性：无分页元数据可用，交给下面的日期兜底
        page_len = 0
    if page_len > 0:
        page_size = _result_page_size(result)
        if page_len == page_size:
            raise RuntimeError(
                f"baostock 分页未完成（{bs_code}，{_range_label(start_ts, end_ts)}）："
                f"最后一页仍为满页 {page_size} 行但 next() 已停止，疑似后续页失败/静默截断"
                f"（已收到 {len(rows)} 行）"
            )

    if not rows or "date" not in columns:
        return
    date_index = columns.index("date")
    raw_dates = [row[date_index] for row in rows if len(row) > date_index]
    if not raw_dates:
        return
    try:
        parsed = pd.to_datetime(
            pd.Series(raw_dates, dtype=object), errors="coerce", format="mixed"
        )
    except (ValueError, TypeError):  # 日期格式怪癖交给后续行校验给出明确错误
        return
    if parsed.notna().any():
        last_date = parsed.max().normalize()
        cutoff = end_ts - pd.Timedelta(days=data.COVERAGE_TOLERANCE_DAYS)
        if last_date < cutoff:
            raise RuntimeError(
                f"baostock 返回数据未覆盖请求终点（{bs_code}，{_range_label(start_ts, end_ts)}）："
                f"末日 {last_date.date().isoformat()} 早于终点容差边界 {cutoff.date().isoformat()}，"
                f"疑似分页未完成/数据截断（已收到 {len(rows)} 行）"
            )


def _query_once(
    bs_code: str, start_ts: pd.Timestamp, end_ts: pd.Timestamp
) -> pd.DataFrame:
    """一次登录→查询→逐行读取→分页检查→登出；任何失败抛异常（由上层重试/包装）。"""
    bs = _load_baostock()
    login = bs.login()
    if getattr(login, "error_code", None) != "0":
        raise RuntimeError(
            f"baostock 登录失败：error_code={getattr(login, 'error_code', None)!r}，"
            f"{getattr(login, 'error_msg', '')}"
        )
    try:
        result = bs.query_history_k_data_plus(
            code=bs_code,
            fields=_BAOSTOCK_FIELDS,
            start_date=start_ts.date().isoformat(),
            end_date=end_ts.date().isoformat(),
            frequency="d",
            adjustflag="2",
        )
        if getattr(result, "error_code", None) != "0":
            raise RuntimeError(
                f"baostock 查询失败（{bs_code}，{_range_label(start_ts, end_ts)}）："
                f"error_code={getattr(result, 'error_code', None)!r}，"
                f"{getattr(result, 'error_msg', '')}"
            )
        rows: list[list[str]] = []
        while result.next():
            rows.append(list(result.get_row_data()))
        columns = list(getattr(result, "fields", None) or _BAOSTOCK_FIELDS.split(","))
    finally:
        try:
            bs.logout()
        except Exception:  # noqa: BLE001 -- 登出失败不应掩盖抓取结果或原始异常
            pass
    # 分页失败可能只表现为 next() 返回 False（error_code 甚至仍为 "0"）：必须显式检查，
    # 抛 RuntimeError 让 _query_with_retries 重试，而不是静默截断或零重试覆盖报错。
    _check_pagination_complete(result, rows, columns, bs_code, start_ts, end_ts)
    if not rows:
        raise RuntimeError(
            f"baostock 返回空结果（{bs_code}，{_range_label(start_ts, end_ts)}）"
        )
    try:
        return pd.DataFrame(rows, columns=columns)
    except Exception as exc:  # noqa: BLE001 -- 行宽与 fields 不一致等结构问题
        raise RuntimeError(
            f"baostock 返回结构非法（{bs_code}）：{type(exc).__name__}: {exc}"
        ) from exc


def _query_with_retries(
    bs_code: str, start_ts: pd.Timestamp, end_ts: pd.Timestamp
) -> pd.DataFrame:
    """有限重试（含首次最多 ``RETRIES`` 次）；全部失败抛点名代码/区间/来源的 ValueError。"""
    failures: list[Exception] = []
    for attempt in range(1, RETRIES + 1):
        try:
            with _socket_timeout(SOCKET_TIMEOUT_SECONDS):
                return _query_once(bs_code, start_ts, end_ts)
        except Exception as exc:  # noqa: BLE001 -- 传输/服务类失败统一重试
            failures.append(exc)
            if attempt < RETRIES:
                _sleep(RETRY_DELAY_SECONDS * attempt)
    last = failures[-1]
    detail = "；".join(
        f"第 {index} 次：{type(exc).__name__}: {exc}"
        for index, exc in enumerate(failures, start=1)
    )
    raise _fetch_error(
        bs_code,
        start_ts,
        end_ts,
        f"baostock 重试 {RETRIES} 次均失败（{detail}）",
    ) from last


# --------------------------------------------------------------------------- 缓存读写 / 覆盖


def _cache_path(cache_dir: str | Path, bs_code: str, symbol: str) -> Path:
    """缓存路径 ``<cache_dir>/<exchange><digits>.csv``（如 ``sh510300.csv``）。"""
    exchange = bs_code.split(".", 1)[0]
    return Path(cache_dir) / f"{exchange}{symbol}.csv"


def _read_cache_frame(path: Path) -> pd.DataFrame:
    """读取并校验缓存 CSV；不可读/缺列/内容非法均抛 ValueError 点名路径。"""
    try:
        raw = pd.read_csv(path, encoding="utf-8-sig")
    except Exception as exc:  # noqa: BLE001 -- 空文件/编码/解析问题统一 ValueError
        raise ValueError(
            f"缓存文件无法读取：{path}（{type(exc).__name__}: {exc}）"
        ) from exc
    try:
        return _normalize_cache_frame(raw)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"缓存文件内容非法：{path}（{exc}）") from exc


def _write_cache(path: Path, df: pd.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False, encoding="utf-8")


def _cache_exactly_covers(
    df: pd.DataFrame, start_ts: pd.Timestamp, end_ts: pd.Timestamp
) -> bool:
    """缓存命中判定：必须**精确覆盖请求端点**（``min(date) <= start`` 且 ``max(date) >= end``）。

    这里刻意**不用** ``data.validate_coverage`` 的 7 天容差：否则请求 ``[start, T+1]``
    会命中只到 ``T`` 的旧缓存（漏掉最新一天），请求 ``[T-1, end]`` 会命中起点晚一天
    的旧缓存。调用方应把端点归一化为实际交易日（Task 4/8 用指数交易日历）。
    中间缺行/停牌/目标日存在性不在本函数职责内（由 Task 4 指数日历校验负责）。
    """
    if df.empty or "date" not in df.columns:
        return False
    dates = df["date"]
    return bool(dates.min() <= start_ts and dates.max() >= end_ts)


def _slice_range(
    df: pd.DataFrame, start_ts: pd.Timestamp, end_ts: pd.Timestamp
) -> pd.DataFrame:
    """按请求区间裁剪（含端点），重置索引。"""
    mask = (df["date"] >= start_ts) & (df["date"] <= end_ts)
    return df.loc[mask].reset_index(drop=True)


def _try_read_cache(
    path: Path, start_ts: pd.Timestamp, end_ts: pd.Timestamp
) -> pd.DataFrame | None:
    """命中条件：存在、列齐全、来源全为 baostock、内容合法、**精确覆盖请求端点**；否则 None。

    精确端点覆盖（非 7 天容差）确保缓存不会把早一天结束/晚一天开始的旧数据当作最新。
    缓存文件损坏/缺列/混源同样返回 None（由调用方重新抓取并覆盖）。
    """
    if not path.is_file():
        return None
    try:
        df = _read_cache_frame(path)
    except ValueError:
        return None
    if not _cache_exactly_covers(df, start_ts, end_ts):
        return None
    sliced = _slice_range(df, start_ts, end_ts)
    if sliced.empty or not _cache_exactly_covers(sliced, start_ts, end_ts):
        return None
    return sliced


def _validate_coverage(
    df: pd.DataFrame, start_ts: pd.Timestamp, end_ts: pd.Timestamp
) -> None:
    """用 ``data.validate_coverage`` 校验覆盖；失败转为带“覆盖”字样的 ValueError。"""
    try:
        data.validate_coverage(
            df, start_ts.date().isoformat(), end_ts.date().isoformat()
        )
    except ValueError as exc:
        raise ValueError(f"数据覆盖校验失败：{exc}") from exc


# --------------------------------------------------------------------------- 公开 ETF 接口


def fetch_etf_qfq_baostock(
    code: str,
    start: str | pd.Timestamp,
    end: str | pd.Timestamp,
    *,
    cache_dir: str | Path | None = DEFAULT_ETF_CACHE_DIR,
    refresh: bool = False,
) -> pd.DataFrame:
    """取 ETF 前复权（baostock qfq）日线，带独立 CSV 缓存与严格校验。

    Args:
        code: 证券代码；``510300`` / ``sh510300`` / ``sh.510300`` 均归一化为
            ``sh.510300``（经 ``bubble.sources.normalize_code``）。
        start: 起始日；``YYYY-MM-DD`` / ``YYYYMMDD`` 字符串或 ``pd.Timestamp``。
        end: 结束日；同 ``start``，须 >= ``start``。
        cache_dir: 缓存目录；默认 ``DEFAULT_ETF_CACHE_DIR``（``data/cache/etf_bs``）；
            ``None`` 不读不写缓存。
        refresh: ``True`` 跳过读缓存、直接重抓并覆盖写。

    Returns:
        ``ETF_COLUMNS`` 契约的 DataFrame：按 ``date`` 升序、区间裁剪（含端点）、
        index 为 ``RangeIndex``；``source="baostock"``；``snapshot_date`` 为抓取当天
        （缓存命中保留缓存中的原快照日）；OHLC 为 baostock qfq 原值；停牌日空 volume
        为 0.0。

    缓存命中要求缓存**精确覆盖请求端点**（``min(date) <= start`` 且
    ``max(date) >= end``，不用 7 天容差）；调用方应把 ``start``/``end`` 归一化为实际
    交易日（Task 4/8 用指数交易日历），否则非交易日端点不会命中缓存而会重抓。
    新抓取仍用 ``data.validate_coverage`` 的 7 天容差校验端点；baostock 翻页失败
    （含 ``next()`` 只返回 False / 静默截断）与终点未覆盖会在重试循环内有限重试。

    Raises:
        ValueError: 代码/日期非法；baostock 登录/查询/空结果重试后仍失败；原始列缺失；
            OHLC 非有限正数；volume/amount/tradestatus 非法；重复日期；覆盖不足或
            区间内无数据；缓存不可用且网络失败；缓存写入失败。消息点名代码、请求区间
            与来源 baostock。
    """
    try:
        bs_code, symbol = sources.normalize_code(code)
    except ValueError as exc:
        raise ValueError(
            f"ETF 前复权日线获取失败（代码 {code!r}，来源 baostock）：{exc}"
        ) from exc
    start_ts, end_ts = _parse_range(start, end, code=bs_code)
    cache_path = (
        _cache_path(cache_dir, bs_code, symbol) if cache_dir is not None else None
    )

    # 1) 读缓存（refresh 时跳过）；命中即返回裁剪后的缓存帧（保留原 snapshot_date）
    if cache_path is not None and not refresh:
        cached = _try_read_cache(cache_path, start_ts, end_ts)
        if cached is not None:
            return cached

    # 2) 未命中 → baostock 重抓（单一来源；有限重试；失败信息已含 code/range/source）
    raw = _query_with_retries(bs_code, start_ts, end_ts)

    # 3) 规整 + 数据校验 + 覆盖校验 + 裁剪；任何数据问题不重试、不写缓存
    snapshot = _normalize_day(_today())
    try:
        df = _normalize_baostock_frame(raw, snapshot=snapshot)
        _validate_coverage(df, start_ts, end_ts)
        sliced = _slice_range(df, start_ts, end_ts)
        if sliced.empty:
            raise ValueError(f"请求区间 {_range_label(start_ts, end_ts)} 内没有数据行")
        _validate_coverage(sliced, start_ts, end_ts)
    except ValueError as exc:
        raise _fetch_error(bs_code, start_ts, end_ts, f"数据校验失败：{exc}") from exc

    # 4) 覆盖写缓存（内容 = 本次返回的裁剪结果）；写失败也包装为点名 code/range/source 的 ValueError
    if cache_path is not None:
        try:
            _write_cache(cache_path, sliced)
        except OSError as exc:
            raise _fetch_error(
                bs_code,
                start_ts,
                end_ts,
                f"缓存写入失败（{cache_path}）：{type(exc).__name__}: {exc}",
            ) from exc
    return sliced


# --------------------------------------------------------------------------- 现金收益


@dataclass(frozen=True)
class CashYield:
    """现金收益序列及回退利率（§10.6）。

    Attributes:
        source: ``"file"``（来自真实序列文件）或 ``"fallback"``（文件缺失/为空，
            使用假设年化）。
        annual_yields: 归一化日期（午夜 ``pd.Timestamp``）→ 年化收益率小数（0.015=1.5%）
            的升序映射；``fallback`` 时为 ``{}``。映射按只读约定使用。
        fallback_annual_yield: 回退年化利率（小数，有限且 >= 0）；文件来源也保留，
            供消费方在覆盖不足时自行回退并标注 ``source="fallback"``。
    """

    source: str
    annual_yields: Mapping[pd.Timestamp, float]
    fallback_annual_yield: float

    def __post_init__(self) -> None:
        if self.source not in ("file", "fallback"):
            raise ValueError(
                f"CashYield.source 必须为 'file' 或 'fallback'，收到 {self.source!r}"
            )
        fallback = float(self.fallback_annual_yield)
        if not np.isfinite(fallback) or fallback < 0:
            raise ValueError(
                "CashYield.fallback_annual_yield 必须为有限且 >= 0 的数值"
                f"（收到 {self.fallback_annual_yield!r}）"
            )
        object.__setattr__(self, "fallback_annual_yield", fallback)
        normalized: dict[pd.Timestamp, float] = {}
        for key, value in dict(self.annual_yields).items():
            day = _normalize_day(key)
            rate = float(value)
            if not np.isfinite(rate) or rate < 0:
                raise ValueError(
                    f"CashYield.annual_yields[{day.date()}] 必须为有限且 >= 0 的数值"
                    f"（收到 {value!r}）"
                )
            if day in normalized:
                raise ValueError(f"CashYield.annual_yields 日期重复：{day.date()}")
            normalized[day] = rate
        object.__setattr__(
            self,
            "annual_yields",
            dict(sorted(normalized.items(), key=lambda item: item[0])),
        )

    def annual_yield_on(self, day: pd.Timestamp) -> float:
        """返回 ``day`` 当天的年化收益率（小数）；file 来源严格要求该日有记录。

        - ``fallback``：恒返回 ``fallback_annual_yield``（任意日期）。
        - ``file``：按自然日归一化后**精确匹配** ``annual_yields`` 的键；缺失即抛
          ``ValueError``，**不沿用更早的记录/不前向填充**。消费方必须检查每个处理/
          计息日；只要有一天缺失，就整体回退到 ``fallback_annual_yield`` 并标注
          ``cash_yield_source="fallback"``（或按设计硬失败）。
        """
        if self.source == "fallback":
            return float(self.fallback_annual_yield)
        target = _normalize_day(day)
        if target not in self.annual_yields:
            if self.annual_yields:
                first = min(self.annual_yields).date().isoformat()
                last = max(self.annual_yields).date().isoformat()
                detail = f"文件记录范围 {first} ~ {last}（共 {len(self.annual_yields)} 天）"
            else:
                detail = "序列为空"
            raise ValueError(
                f"现金收益序列缺少 {target.date().isoformat()} 的年度收益率"
                f"（{detail}），不得沿用旧值；请校验日期覆盖或改用 fallback 并标注"
            )
        return float(self.annual_yields[target])


def _validate_fallback(fallback_annual_yield: object) -> float:
    """校验回退年化利率：有限且 >= 0 的小数。"""
    try:
        value = float(fallback_annual_yield)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"fallback_annual_yield 必须为有限且 >= 0 的数值（收到 {fallback_annual_yield!r}）"
        ) from exc
    if not np.isfinite(value) or value < 0:
        raise ValueError(
            f"fallback_annual_yield 必须为有限且 >= 0 的数值（收到 {fallback_annual_yield!r}）"
        )
    return value


def _cash_parse_dates(series: pd.Series, path: Path) -> pd.Series:
    """现金收益文件日期列：解析、归一化午夜；空/非法/时区不合法 → ValueError。"""
    cleaned = series.astype(object).map(
        lambda value: value.strip() if isinstance(value, str) else _clean_date_value(value)
    )
    try:
        parsed = pd.to_datetime(cleaned, errors="raise", format="mixed")
    except (ValueError, TypeError) as exc:
        raise ValueError(
            f"cash_yield 文件的 date 列存在非法日期（文件：{path}）：{exc}"
        ) from exc
    if parsed.isna().any():
        raise ValueError(f"cash_yield 文件的 date 列存在空日期（文件：{path}）")
    if parsed.dt.tz is not None:
        parsed = parsed.dt.tz_localize(None)
    return parsed.dt.normalize().astype("datetime64[ns]")


def _cash_parse_yields(series: pd.Series, column: str, path: Path) -> pd.Series:
    """现金收益文件收益率列：有限且 >= 0 的小数；空/非数值/负/inf → ValueError。"""
    cleaned = series.astype(object).map(
        lambda value: (
            np.nan
            if isinstance(value, str) and value.strip() == ""
            else value.strip() if isinstance(value, str) else value
        )
    )
    try:
        numeric = pd.to_numeric(cleaned, errors="raise").astype("float64")
    except (ValueError, TypeError) as exc:
        raise ValueError(
            f"cash_yield 文件的 {column} 列存在非数值内容（文件：{path}）：{exc}"
        ) from exc
    array = numeric.to_numpy(dtype="float64")
    if (~np.isfinite(array) | (array < 0)).any():
        raise ValueError(
            f"cash_yield 文件的 {column} 列必须为有限且 >= 0 的数值（文件：{path}）"
        )
    return numeric


def _annualize_daily(daily: pd.Series, path: Path) -> pd.Series:
    """日收益率小数 → 年化：``(1 + daily) ** 365 - 1``；溢出/非有限 → ValueError。"""
    array = daily.to_numpy(dtype="float64")
    with np.errstate(over="ignore", invalid="ignore"):
        annual = np.power(1.0 + array, 365.0) - 1.0
    if not np.isfinite(annual).all():
        raise ValueError(
            "cash_yield 文件的 daily_yield 列年化后出现非有限值"
            f"（需有限且 >= 0 的日收益小数；文件：{path}）"
        )
    return pd.Series(annual, index=daily.index, dtype="float64")


def load_cash_yield(
    path: str | Path | None = None,
    *,
    fallback_annual_yield: float = DEFAULT_FALLBACK_ANNUAL_YIELD,
) -> CashYield:
    """加载现金收益序列；缺失/空文件回退，坏文件硬失败。

    Args:
        path: CSV 路径；``None`` 用 ``DEFAULT_CASH_YIELD_PATH``
            （``data/derived/cash_yield.csv``）。
        fallback_annual_yield: 回退年化利率小数（默认 0.015 = 1.5%）；有限且 >= 0。

    Returns:
        ``CashYield``：真实文件 ``source="file"`` 且 ``annual_yields`` 为升序归一化映射；
        文件缺失/为空/仅表头时 ``source="fallback"``、``annual_yields={}``、
        ``fallback_annual_yield`` 为给定回退值。

    Raises:
        ValueError: 回退值非法；文件存在但不可读/无法解析/缺列/日期非法/重复日期/
            收益率非数值、空、负或非有限；``daily_yield`` 年化溢出。

    说明：不要求文件覆盖任何区间（消费方校验）；``annual_yield_on`` 为**按自然日精确
    匹配**（缺失即 ``ValueError``，不前向填充）。消费方必须检查每个处理/计息日，任一
    天缺失就整体回退到 ``fallback_annual_yield`` 并标注 fallback。文件列 ``date`` +
    ``annual_yield``（或 ``date`` + ``daily_yield``；两者都有时优先 ``annual_yield``）。
    文件来源也保留 ``fallback_annual_yield`` 供消费方按覆盖回退。
    """
    fallback = _validate_fallback(fallback_annual_yield)
    target = DEFAULT_CASH_YIELD_PATH if path is None else Path(path)

    if not target.exists():
        return CashYield(
            source="fallback", annual_yields={}, fallback_annual_yield=fallback
        )

    try:
        text = target.read_text(encoding="utf-8-sig")
    except Exception as exc:  # noqa: BLE001 -- 目录/权限/编码/IO 错误统一 ValueError
        raise ValueError(
            f"cash_yield 文件无法读取：{target}（{type(exc).__name__}: {exc}）"
        ) from exc
    if text.strip() == "":
        return CashYield(
            source="fallback", annual_yields={}, fallback_annual_yield=fallback
        )

    try:
        raw = pd.read_csv(target, encoding="utf-8-sig")
    except pd.errors.EmptyDataError:
        return CashYield(
            source="fallback", annual_yields={}, fallback_annual_yield=fallback
        )
    except Exception as exc:  # noqa: BLE001 -- 解析错误统一 ValueError
        raise ValueError(
            f"cash_yield 文件无法解析：{target}（{type(exc).__name__}: {exc}）"
        ) from exc
    if raw.empty:
        return CashYield(
            source="fallback", annual_yields={}, fallback_annual_yield=fallback
        )

    columns = list(raw.columns)
    if "date" not in columns:
        raise ValueError(
            f"cash_yield 文件缺少列 ['date']（需 date + annual_yield 或 daily_yield）：{target}"
        )
    has_annual = "annual_yield" in columns
    has_daily = "daily_yield" in columns
    if not has_annual and not has_daily:
        raise ValueError(
            "cash_yield 文件缺少收益率列 ['annual_yield']"
            f"（需 date + annual_yield 或 daily_yield）：{target}"
        )

    dates = _cash_parse_dates(raw["date"], target)
    duplicated = dates.duplicated(keep=False)
    if duplicated.any():
        duplicate_dates = sorted({ts.date().isoformat() for ts in dates[duplicated]})
        raise ValueError(
            f"cash_yield 文件的 date 列存在重复日期：{duplicate_dates}（文件：{target}）"
        )

    if has_annual:
        annual = _cash_parse_yields(raw["annual_yield"], "annual_yield", target)
    else:
        daily = _cash_parse_yields(raw["daily_yield"], "daily_yield", target)
        annual = _annualize_daily(daily, target)

    ordered = pd.DataFrame({"date": dates.to_numpy(), "annual": annual.to_numpy()})
    ordered = ordered.sort_values("date", kind="mergesort").reset_index(drop=True)
    annual_yields: dict[pd.Timestamp, float] = {
        pd.Timestamp(day): float(rate)
        for day, rate in zip(ordered["date"], ordered["annual"])
    }
    return CashYield(
        source="file",
        annual_yields=annual_yields,
        fallback_annual_yield=fallback,
    )
