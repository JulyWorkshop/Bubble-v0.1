"""数据源与缓存（Bubble 阶段 1）。

统一入口 ``fetch_daily`` 按资产类型选择数据源并读写本地 CSV 缓存：

  - 股票日线（前复权）：baostock 主（``adjustflag="2"``）、akshare 备
    （``stock_zh_a_hist(adjust="qfq")``）。
  - ETF 日线（前复权）：akshare ``fund_etf_hist_em(adjust="qfq")``。
  - 指数日线：baostock 主、akshare ``stock_zh_index_daily_em`` 备；指数代码必须
    显式带 ``sh``/``sz`` 前缀（如 ``sh000001``），避免 ``000001`` 被误判为深市股票。

输出列统一为 ``SOURCE_COLUMNS = UNIFIED_COLUMNS + ["is_st"]``：``date`` /
``snapshot_date`` 为 ``datetime64[ns]``、``adjust_available`` 恒为 ``True``、
``source`` ∈ ``{"baostock", "akshare"}``、``is_st`` 为 bool；``snapshot_date`` 为
抓取当天（缓存命中时保留缓存里的原快照日）。

规则摘要：
  - ``normalize_code``：``sh600000`` / ``600000`` / ``sh.600000`` -> ``("sh.600000",
    "600000")``；无前缀按首字符 5/6/9 -> ``sh``，其余 -> ``sz``；非法 -> ``ValueError``。
  - 每个源最多尝试 ``RETRIES`` 次；``source="auto"`` 股票/指数用
    ``[baostock, akshare]``、ETF 用 ``[akshare]``；全部失败抛 ``ValueError``，
    消息以「所有数据源均失败」开头并列出每个源与最后一次异常。
  - 缓存路径 ``<cache_dir>/<asset>/<exchange><digits>.csv``；命中条件 = 文件存在、
    列齐全且 ``date`` 覆盖请求区间（复用 ``bubble.data.validate_coverage`` 的 7 天
    容差）；命中后按请求区间裁剪返回（不把晚于 ``end`` 的行带进回测）；不命中 /
    缺列则重抓并覆盖写；``refresh=True`` 跳过读缓存；``cache_dir=None`` 不读写缓存；
    ``source="cache"`` 只读缓存，缺失 / 缺列 / 不覆盖一律 ``ValueError``。
  - ``validate=True`` 时对抓取结果调用 ``bubble.data.validate_coverage``，短区间抛
    ``ValueError``（消息含请求区间、实际区间与源名）；覆盖不足属数据问题，不回退到
    下一个源。``validate=False`` 跳过该检查（pipeline 多取预热后自行校验）；校验
    失败的抓取结果不写入缓存。

``baostock`` / ``akshare`` 均为惰性导入（``_load_baostock`` / ``_load_akshare``），
测试通过 monkeypatch 注入假实现，全程离线。
"""

from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

import pandas as pd

from bubble import data

__all__ = [
    "RETRIES",
    "SOURCE_COLUMNS",
    "ETF_PREFIXES",
    "STOCK_PREFIXES",
    "normalize_code",
    "fetch_stock_qfq",
    "fetch_etf_qfq",
    "fetch_index_daily",
    "fetch_daily",
]

# 每个数据源的最大尝试次数（含首次）
RETRIES = 2

# 统一输出列：bubble.data 的 UNIFIED_COLUMNS + is_st（baostock isST 或 akshare 恒 False）
SOURCE_COLUMNS = list(data.UNIFIED_COLUMNS) + ["is_st"]

ETF_PREFIXES = ("15", "16", "18", "50", "51", "52", "56", "58")
STOCK_PREFIXES = ("00", "30", "60", "68", "8", "4")
ASSETS = ("stock", "etf", "index")
SOURCE_CHOICES = ("auto", "baostock", "akshare", "cache")

# baostock 股票日线字段（brief 指定逐字）；指数无 isST/tradestatus，单列字段集。
_BAOSTOCK_STOCK_FIELDS = "date,open,high,low,close,preclose,volume,amount,tradestatus,isST,pctChg"
_BAOSTOCK_INDEX_FIELDS = "date,open,high,low,close,preclose,volume,amount"

# akshare 中文列名（stock_zh_a_hist / fund_etf_hist_em 共用）-> 统一中间列名
_AKSHARE_COLUMN_MAP = {
    "日期": "date",
    "开盘": "open",
    "最高": "high",
    "最低": "low",
    "收盘": "close",
    "成交量": "volume",
}
_AKSHARE_OHLCV = ["open", "high", "low", "close", "volume"]
_AKSHARE_INDEX_COLUMNS = ["date", "open", "high", "low", "close", "volume"]

# 统一输出里需要转数值 / 直接透传的列
_NUMERIC_COLUMNS = ["open", "high", "low", "close", "volume", "prev_close"]
_PASSTHROUGH_COLUMNS = ["date", "open", "high", "low", "close", "volume", "prev_close", "is_st"]

_CODE_PATTERN = re.compile(r"^(?:(sh|sz)\.?)?(\d{6})$")


# --------------------------------------------------------------------------- 惰性入口


def _today() -> _dt.date:
    """返回抓取当天；单独抽出便于测试固定快照日期。"""
    return _dt.date.today()


def _load_baostock():
    """惰性导入 baostock；测试可 monkeypatch 本函数注入假实现。"""
    import baostock  # noqa: PLC0415 -- 惰性导入是有意的

    return baostock


def _load_akshare():
    """惰性导入 akshare；测试可 monkeypatch 本函数注入假实现。"""
    import akshare  # noqa: PLC0415 -- 惰性导入是有意的

    return akshare


# --------------------------------------------------------------------------- 代码与日期归一化


@dataclass(frozen=True)
class _Code:
    """归一化后的代码信息。"""

    exchange: str  # "sh" / "sz"
    digits: str  # 6 位数字
    explicit: bool  # 输入是否显式带 sh/sz 前缀

    @property
    def baostock_code(self) -> str:
        return f"{self.exchange}.{self.digits}"

    @property
    def akshare_symbol(self) -> str:
        return self.digits

    @property
    def prefixed(self) -> str:
        return f"{self.exchange}{self.digits}"


def _parse_code(code: str) -> _Code:
    raw = str(code).strip()
    match = _CODE_PATTERN.match(raw.lower())
    if match is None:
        raise ValueError(
            f"非法证券代码：{raw!r}（应为 6 位数字，可带 sh/sz 或 sh./sz. 前缀，如 sh600000、600000）"
        )
    exchange, digits = match.groups()
    explicit = exchange is not None
    if not explicit:
        # 无前缀：首字符 5/6/9 -> 沪市，其余 -> 深市
        exchange = "sh" if digits[0] in ("5", "6", "9") else "sz"
    return _Code(exchange=exchange, digits=digits, explicit=explicit)


def normalize_code(code: str) -> tuple[str, str]:
    """归一化证券代码为 ``(baostock 代码, akshare 代码)``。

    ``sh600000`` / ``600000`` / ``sh.600000`` -> ``("sh.600000", "600000")``；
    ``510300`` -> ``("sh.510300", "510300")``（无前缀按首字符 5/6/9 -> ``sh``，
    其余 -> ``sz``）；非 6 位数字或非法前缀 -> ``ValueError``。
    """
    info = _parse_code(code)
    return info.baostock_code, info.akshare_symbol


def _require_explicit_exchange(info: _Code, code: str) -> None:
    """指数代码必须显式带 sh/sz 前缀。"""
    if not info.explicit:
        raise ValueError(
            f"指数代码必须显式带 sh/sz 前缀（如 sh000001，收到 {code!r}）："
            "无前缀代码会按股票规则被误判（000001 会落到深市）"
        )


def _parse_date(value: object, *, label: str) -> _dt.date:
    """接受 ``YYYYMMDD`` / ``YYYY-MM-DD`` 字符串或日期对象，返回 ``datetime.date``。"""
    if isinstance(value, pd.Timestamp):
        return value.date()
    if isinstance(value, _dt.datetime):
        return value.date()
    if isinstance(value, _dt.date):
        return value
    text = str(value).strip()
    for fmt in ("%Y%m%d", "%Y-%m-%d"):
        try:
            return _dt.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"非法{label}日期：{value!r}（应为 YYYYMMDD 或 YYYY-MM-DD）")


def _parse_range(start: object, end: object) -> tuple[_dt.date, _dt.date]:
    start_d = _parse_date(start, label="起始")
    end_d = _parse_date(end, label="结束")
    if start_d > end_d:
        raise ValueError(f"请求区间起点晚于终点：{start_d.isoformat()} > {end_d.isoformat()}")
    return start_d, end_d


def _compact(day: _dt.date) -> str:
    """``YYYYMMDD``（akshare 入参）。"""
    return day.strftime("%Y%m%d")


# --------------------------------------------------------------------------- 资产识别与源选择


def _resolve_asset(info: _Code, asset: str) -> str:
    """``asset="auto"`` 时按 6 位代码前缀识别 ETF / 股票；其他无法识别 -> ValueError。"""
    if asset not in ("auto",) + ASSETS:
        raise ValueError(f"未知资产类型：{asset!r}（可选：auto / {' / '.join(ASSETS)}）")
    if asset != "auto":
        return asset
    if info.digits.startswith(ETF_PREFIXES):
        return "etf"
    if info.digits.startswith(STOCK_PREFIXES):
        return "stock"
    raise ValueError(
        f"无法从代码 {info.digits} 推断资产类型"
        f"（ETF 前缀 {'/'.join(ETF_PREFIXES)}；股票前缀 {'/'.join(STOCK_PREFIXES)}），"
        "请显式传入 asset（stock / etf / index）"
    )


def _unsupported_source_message(asset: str, source: str) -> str:
    supported = " / ".join(sorted(_FETCHERS[asset]))
    return (
        f"{asset.upper()} 不支持数据源 {source}：{asset} 可用数据源为 {supported}"
        "（另可用 auto / cache）"
    )


# --------------------------------------------------------------------------- 统一收尾


def _finalize(df: pd.DataFrame, *, source: str, snapshot_date: _dt.date) -> pd.DataFrame:
    """统一列顺序与 dtype：``date``/``snapshot_date`` 为 datetime64[ns]，``is_st`` 为 bool。"""
    out = pd.DataFrame(df).copy()
    missing = [col for col in _PASSTHROUGH_COLUMNS if col not in out.columns]
    if missing:
        raise ValueError(f"{source} 结果缺少列：{missing}")
    out = out.loc[:, _PASSTHROUGH_COLUMNS].copy()
    out["date"] = pd.to_datetime(out["date"], errors="raise").astype("datetime64[ns]")
    for col in _NUMERIC_COLUMNS:
        out[col] = pd.to_numeric(out[col], errors="raise")
    if out["is_st"].dtype != bool:
        raise ValueError(f"is_st 列必须为 bool，实际 dtype={out['is_st'].dtype}")
    out["source"] = source
    stamps = pd.Series([pd.Timestamp(snapshot_date)] * len(out), index=out.index)
    out["snapshot_date"] = stamps.astype("datetime64[ns]")
    out["adjust_available"] = True
    return out.loc[:, SOURCE_COLUMNS].reset_index(drop=True)


def _require_columns(df: pd.DataFrame, columns: Sequence[str], *, label: str) -> None:
    missing = [col for col in columns if col not in df.columns]
    if missing:
        raise RuntimeError(f"{label} 返回缺少列：{missing}")


# --------------------------------------------------------------------------- baostock


def _baostock_query(
    bs,
    *,
    code: str,
    fields: str,
    start_d: _dt.date,
    end_d: _dt.date,
    adjustflag: str,
) -> pd.DataFrame:
    """登录 -> 查询 -> 逐行读取 -> 登出（``finally`` 保证登出）；空结果视为失败。"""
    login = bs.login()
    if getattr(login, "error_code", None) != "0":
        raise RuntimeError(
            f"baostock 登录失败：error_code={getattr(login, 'error_code', None)!r}，"
            f"{getattr(login, 'error_msg', '')}"
        )
    try:
        result = bs.query_history_k_data_plus(
            code=code,
            fields=fields,
            start_date=start_d.isoformat(),
            end_date=end_d.isoformat(),
            frequency="d",
            adjustflag=adjustflag,
        )
        if getattr(result, "error_code", None) != "0":
            raise RuntimeError(
                f"baostock 查询失败（{code}）：error_code={getattr(result, 'error_code', None)!r}，"
                f"{getattr(result, 'error_msg', '')}"
            )
        rows: list[list[str]] = []
        while result.next():
            rows.append(list(result.get_row_data()))
        columns = list(getattr(result, "fields", None) or [f.strip() for f in fields.split(",")])
    finally:
        try:
            bs.logout()
        except Exception:  # noqa: BLE001 -- 登出失败不应掩盖抓取结果或原始异常
            pass
    if not rows:
        raise RuntimeError(
            f"baostock 返回空结果（{code} {start_d.isoformat()} ~ {end_d.isoformat()}）"
        )
    return pd.DataFrame(rows, columns=columns)


def _fill_blank_volume(raw: pd.DataFrame) -> pd.DataFrame:
    """baostock 停牌日（tradestatus=0）volume 为空串：记为 0.0 表示停牌。

    若不处理，``pd.to_numeric`` 会把空串转成 NaN；引擎虽按成交量缺失判停牌，
    但引用 volume 的信号表达式会在预热期后因 NaN 报错。只替换 volume 空串，
    其余价格列的空串不会在本函数被静默吞掉。
    """
    out = raw.copy()
    blank = out["volume"].astype(str).str.strip() == ""
    if blank.any():
        out.loc[blank, "volume"] = "0"
    return out


def _fetch_stock_baostock(info: _Code, start_d: _dt.date, end_d: _dt.date) -> pd.DataFrame:
    """baostock 股票前复权日线（``adjustflag="2"``）。"""
    bs = _load_baostock()
    raw = _baostock_query(
        bs,
        code=info.baostock_code,
        fields=_BAOSTOCK_STOCK_FIELDS,
        start_d=start_d,
        end_d=end_d,
        adjustflag="2",
    )
    required = ["date", "open", "high", "low", "close", "preclose", "volume", "isST"]
    _require_columns(raw, required, label="baostock")
    raw = _fill_blank_volume(raw)
    df = raw.loc[:, required].rename(columns={"preclose": "prev_close"}).copy()
    df["is_st"] = df["isST"].astype(str).str.strip() == "1"
    return _finalize(df, source="baostock", snapshot_date=_today())


def _fetch_index_baostock(info: _Code, start_d: _dt.date, end_d: _dt.date) -> pd.DataFrame:
    """baostock 指数日线（指数不复权：``adjustflag="3"``，无 isST 字段 -> is_st=False）。"""
    bs = _load_baostock()
    raw = _baostock_query(
        bs,
        code=info.baostock_code,
        fields=_BAOSTOCK_INDEX_FIELDS,
        start_d=start_d,
        end_d=end_d,
        adjustflag="3",
    )
    required = ["date", "open", "high", "low", "close", "preclose", "volume"]
    _require_columns(raw, required, label="baostock 指数")
    raw = _fill_blank_volume(raw)
    df = raw.loc[:, required].rename(columns={"preclose": "prev_close"}).copy()
    df["is_st"] = False
    return _finalize(df, source="baostock", snapshot_date=_today())


# --------------------------------------------------------------------------- akshare


def _akshare_ohlcv(raw, *, label: str) -> pd.DataFrame:
    """akshare 中文列日线（日期/开盘/最高/最低/收盘/成交量）-> 中间列 + prev_close shift。"""
    df = pd.DataFrame(raw)
    if df.empty:
        raise RuntimeError(f"{label} 返回空结果")
    _require_columns(df, list(_AKSHARE_COLUMN_MAP), label=label)
    df = df.loc[:, list(_AKSHARE_COLUMN_MAP)].rename(columns=_AKSHARE_COLUMN_MAP).copy()
    df["date"] = pd.to_datetime(df["date"], errors="raise")
    for col in _AKSHARE_OHLCV:
        df[col] = pd.to_numeric(df[col], errors="raise")
    df = df.sort_values("date", kind="mergesort").reset_index(drop=True)
    df["prev_close"] = df["close"].shift(1)
    df["is_st"] = False
    return df


def _fetch_stock_akshare(info: _Code, start_d: _dt.date, end_d: _dt.date) -> pd.DataFrame:
    """akshare 股票前复权日线：``stock_zh_a_hist(adjust="qfq")``。"""
    akshare = _load_akshare()
    raw = akshare.stock_zh_a_hist(
        symbol=info.akshare_symbol,
        period="daily",
        start_date=_compact(start_d),
        end_date=_compact(end_d),
        adjust="qfq",
    )
    df = _akshare_ohlcv(raw, label="akshare stock_zh_a_hist")
    return _finalize(df, source="akshare", snapshot_date=_today())


def _fetch_etf_akshare(info: _Code, start_d: _dt.date, end_d: _dt.date) -> pd.DataFrame:
    """akshare ETF 前复权日线：``fund_etf_hist_em(adjust="qfq")``。"""
    akshare = _load_akshare()
    raw = akshare.fund_etf_hist_em(
        symbol=info.akshare_symbol,
        period="daily",
        start_date=_compact(start_d),
        end_date=_compact(end_d),
        adjust="qfq",
    )
    df = _akshare_ohlcv(raw, label="akshare fund_etf_hist_em")
    return _finalize(df, source="akshare", snapshot_date=_today())


def _fetch_index_akshare(info: _Code, start_d: _dt.date, end_d: _dt.date) -> pd.DataFrame:
    """akshare 指数日线：``stock_zh_index_daily_em(symbol="sh000001")``，裁剪到请求区间。"""
    akshare = _load_akshare()
    label = "akshare stock_zh_index_daily_em"
    symbol = info.prefixed
    raw = akshare.stock_zh_index_daily_em(symbol=symbol)
    df = pd.DataFrame(raw)
    if df.empty:
        raise RuntimeError(f"{label} 返回空结果（{symbol}）")
    _require_columns(df, _AKSHARE_INDEX_COLUMNS, label=label)
    df = df.loc[:, _AKSHARE_INDEX_COLUMNS].copy()
    df["date"] = pd.to_datetime(df["date"], errors="raise")
    for col in _AKSHARE_OHLCV:
        df[col] = pd.to_numeric(df[col], errors="raise")
    mask = (df["date"] >= pd.Timestamp(start_d)) & (df["date"] <= pd.Timestamp(end_d))
    df = df.loc[mask].sort_values("date", kind="mergesort").reset_index(drop=True)
    if df.empty:
        raise RuntimeError(
            f"{label} 在 {start_d.isoformat()} ~ {end_d.isoformat()} 无数据（{symbol}）"
        )
    df["prev_close"] = df["close"].shift(1)
    df["is_st"] = False
    return _finalize(df, source="akshare", snapshot_date=_today())


# --------------------------------------------------------------------------- 重试与回退

_Fetcher = Callable[[_Code, _dt.date, _dt.date], pd.DataFrame]

_FETCHERS: dict[str, dict[str, _Fetcher]] = {
    "stock": {"baostock": _fetch_stock_baostock, "akshare": _fetch_stock_akshare},
    "etf": {"akshare": _fetch_etf_akshare},
    "index": {"baostock": _fetch_index_baostock, "akshare": _fetch_index_akshare},
}
_AUTO_ORDER: dict[str, tuple[str, ...]] = {
    "stock": ("baostock", "akshare"),
    "etf": ("akshare",),
    "index": ("baostock", "akshare"),
}


def _fetch_with_fallback(
    attempts: Sequence[tuple[str, Callable[[], pd.DataFrame]]], *, label: str
) -> pd.DataFrame:
    """依次尝试各源（每源最多 ``RETRIES`` 次）；全部失败抛 ``ValueError`` 点名各源。"""
    failures: list[tuple[str, Exception]] = []
    for name, fetch in attempts:
        errors: list[Exception] = []
        for _ in range(RETRIES):
            try:
                return fetch()
            except Exception as exc:  # noqa: BLE001 -- 任意源异常都按该源失败处理
                errors.append(exc)
        failures.append((name, errors[-1]))
    detail = "；".join(
        f"{name}（重试 {RETRIES} 次）：{type(exc).__name__}: {exc}" for name, exc in failures
    )
    raise ValueError(f"所有数据源均失败（{label}）：{detail}")


def _fetch_from_sources(
    info: _Code, asset: str, source: str, start_d: _dt.date, end_d: _dt.date
) -> pd.DataFrame:
    """按资产与 ``source`` 组装尝试序列并执行回退。"""
    fetchers = _FETCHERS[asset]
    if source == "auto":
        names = list(_AUTO_ORDER[asset])
    else:
        if source not in fetchers:
            raise ValueError(_unsupported_source_message(asset, source))
        names = [source]
    attempts = [(name, lambda name=name: fetchers[name](info, start_d, end_d)) for name in names]
    label = f"{asset} {info.prefixed} {start_d.isoformat()} ~ {end_d.isoformat()}"
    return _fetch_with_fallback(attempts, label=label)


# --------------------------------------------------------------------------- 缓存


def _cache_path(cache_dir: str | Path, asset: str, info: _Code) -> Path:
    """缓存路径：``<cache_dir>/<asset>/<exchange><digits>.csv``（如 ``stock/sh600000.csv``）。"""
    return Path(cache_dir) / asset / f"{info.prefixed}.csv"


def _normalize_cache_frame(raw: pd.DataFrame) -> pd.DataFrame:
    """把缓存 CSV 读回的统一列规整为与在线抓取一致的 dtype。"""
    out = raw.copy()
    out["date"] = pd.to_datetime(out["date"], errors="raise").astype("datetime64[ns]")
    out["snapshot_date"] = pd.to_datetime(out["snapshot_date"], errors="raise").astype(
        "datetime64[ns]"
    )
    for col in _NUMERIC_COLUMNS:
        out[col] = pd.to_numeric(out[col], errors="raise")
    for col in ("adjust_available", "is_st"):
        if out[col].dtype != bool:
            raise ValueError(f"列 {col} 不是布尔值（dtype={out[col].dtype}）")
    return out.loc[:, SOURCE_COLUMNS].reset_index(drop=True)


def _read_cache_file(path: Path) -> pd.DataFrame:
    """读取缓存 CSV 并校验列齐全；任何不可用都抛 ``ValueError`` 点名路径。"""
    if not path.is_file():
        raise ValueError(f"缓存文件不存在：{path}")
    try:
        raw = pd.read_csv(path)
    except Exception as exc:  # noqa: BLE001 -- 空文件 / 编码 / 解析错误统一转 ValueError
        raise ValueError(f"缓存文件无法读取：{path}（{type(exc).__name__}: {exc}）") from exc
    missing = [col for col in SOURCE_COLUMNS if col not in raw.columns]
    if missing:
        raise ValueError(f"缓存文件缺列 {missing}：{path}")
    try:
        return _normalize_cache_frame(raw)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"缓存文件内容非法：{path}（{exc}）") from exc


def _write_cache(path: Path, df: pd.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False, encoding="utf-8")


def _coverage_ok(df: pd.DataFrame, start_d: _dt.date, end_d: _dt.date) -> bool:
    """复用 ``data.validate_coverage`` 的 7 天容差探测是否覆盖 ``[start, end]``。"""
    try:
        data.validate_coverage(df, start_d.isoformat(), end_d.isoformat())
    except ValueError:
        return False
    return True


def _slice_range(df: pd.DataFrame, start_d: _dt.date, end_d: _dt.date) -> pd.DataFrame:
    """按请求区间裁剪（含端点），重置索引。"""
    mask = (df["date"] >= pd.Timestamp(start_d)) & (df["date"] <= pd.Timestamp(end_d))
    return df.loc[mask].reset_index(drop=True)


def _try_read_cache(path: Path, start_d: _dt.date, end_d: _dt.date) -> pd.DataFrame | None:
    """命中条件：文件存在、列齐全、覆盖请求区间且裁剪后仍覆盖；否则返回 None 触发重抓。"""
    if not path.is_file():
        return None
    try:
        df = _read_cache_file(path)
    except ValueError:
        return None
    if not _coverage_ok(df, start_d, end_d):
        return None
    sliced = _slice_range(df, start_d, end_d)
    if sliced.empty or not _coverage_ok(sliced, start_d, end_d):
        return None
    return sliced


def _read_cache_strict(path: Path, start_d: _dt.date, end_d: _dt.date) -> pd.DataFrame:
    """``source="cache"``：只读缓存；缺失 / 缺列 / 不覆盖 -> ``ValueError``。"""
    try:
        df = _read_cache_file(path)
    except ValueError as exc:
        raise ValueError(f"source='cache' 无法使用缓存：{exc}") from exc
    try:
        data.validate_coverage(df, start_d.isoformat(), end_d.isoformat())
    except ValueError as exc:
        raise ValueError(
            f"source='cache' 缓存文件不满足请求区间（缓存文件：{path}）：{exc}"
        ) from exc
    sliced = _slice_range(df, start_d, end_d)
    if sliced.empty or not _coverage_ok(sliced, start_d, end_d):
        raise ValueError(
            f"source='cache' 缓存文件在请求区间内无可用数据（缓存文件：{path}，"
            f"请求 {start_d.isoformat()} ~ {end_d.isoformat()}）"
        )
    return sliced


# --------------------------------------------------------------------------- 公开抓取接口


def fetch_stock_qfq(code: str, start: str, end: str) -> pd.DataFrame:
    """抓取股票前复权日线（baostock 主、akshare 备），返回统一列（含 ``is_st``）。"""
    info = _parse_code(code)
    start_d, end_d = _parse_range(start, end)
    return _fetch_from_sources(info, "stock", "auto", start_d, end_d)


def fetch_etf_qfq(code: str, start: str, end: str) -> pd.DataFrame:
    """抓取 ETF 前复权日线（akshare ``fund_etf_hist_em(adjust="qfq")``），返回统一列。"""
    info = _parse_code(code)
    start_d, end_d = _parse_range(start, end)
    return _fetch_from_sources(info, "etf", "auto", start_d, end_d)


def fetch_index_daily(code: str, start: str, end: str) -> pd.DataFrame:
    """抓取指数日线（baostock 主、akshare 备）；代码必须显式带 sh/sz 前缀。"""
    info = _parse_code(code)
    _require_explicit_exchange(info, code)
    start_d, end_d = _parse_range(start, end)
    return _fetch_from_sources(info, "index", "auto", start_d, end_d)


def fetch_daily(
    code: str,
    start: str,
    end: str,
    *,
    asset: str = "auto",
    source: str = "auto",
    cache_dir: str | Path | None = None,
    refresh: bool = False,
    validate: bool = True,
) -> pd.DataFrame:
    """统一取数入口：资产识别 -> 缓存命中/抓取 -> 覆盖校验 -> 写缓存。

    Args:
        code: 证券代码（``sh600000`` / ``600000`` / ``sh.600000`` / ``510300`` /
            指数 ``sh000001``）。
        start: 起始日（``YYYYMMDD`` 或 ``YYYY-MM-DD``）。
        end: 结束日（同 ``start``）。
        asset: ``auto``（按代码前缀识别）/ ``stock`` / ``etf`` / ``index``。
        source: ``auto`` / ``baostock`` / ``akshare`` / ``cache``（只读缓存）。
        cache_dir: 缓存根目录；``None`` 不读写缓存。
        refresh: ``True`` 跳过读缓存直接重抓并覆盖写。
        validate: ``True`` 时用 ``bubble.data.validate_coverage`` 校验抓取结果覆盖
            请求区间；``False`` 跳过（校验失败的抓取结果不会写入缓存）。
    """
    start_d, end_d = _parse_range(start, end)
    info = _parse_code(code)
    resolved_asset = _resolve_asset(info, asset)
    if resolved_asset == "index":
        _require_explicit_exchange(info, code)
    if source not in SOURCE_CHOICES:
        raise ValueError(f"未知数据源：{source!r}（可选：{' / '.join(SOURCE_CHOICES)}）")
    if source not in ("auto", "cache") and source not in _FETCHERS[resolved_asset]:
        raise ValueError(_unsupported_source_message(resolved_asset, source))

    cache_path = (
        _cache_path(cache_dir, resolved_asset, info) if cache_dir is not None else None
    )

    if source == "cache":
        if refresh:
            raise ValueError("source='cache' 不能与 refresh=True 同时使用：仅读缓存无法强制刷新")
        if cache_path is None:
            raise ValueError("source='cache' 需要提供 cache_dir（没有缓存目录可读）")
        return _read_cache_strict(cache_path, start_d, end_d)

    if cache_path is not None and not refresh:
        cached = _try_read_cache(cache_path, start_d, end_d)
        if cached is not None:
            return cached

    df = _fetch_from_sources(info, resolved_asset, source, start_d, end_d)
    if validate:
        try:
            data.validate_coverage(df, start_d.isoformat(), end_d.isoformat())
        except ValueError as exc:
            source_name = str(df["source"].iloc[0])
            raise ValueError(
                f"数据覆盖校验失败（来源 {source_name}，{resolved_asset} {info.prefixed}）：{exc}"
            ) from exc
    if cache_path is not None:
        _write_cache(cache_path, df)
    return df
