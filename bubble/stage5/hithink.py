"""Official Hithink (同花顺) financial-data API: breadth for the whole A market.

Uses the public ``fuyao.aicubes.cn`` REST API.  The API key is read from the
``HITHINK_FINANCE_API_KEY`` environment variable, or (for exe launched from
Explorer before the env refresh) the current user's Environment registry.
The key is never logged or returned.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

import requests

from bubble.stage5.data import DataError

BASE = "https://fuyao.aicubes.cn"
SHANGHAI = timezone(timedelta(hours=8))


def api_key() -> str | None:
    key = os.environ.get("HITHINK_FINANCE_API_KEY")
    if key:
        return key.strip()
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as k:
            value, _ = winreg.QueryValueEx(k, "HITHINK_FINANCE_API_KEY")
            if value:
                return str(value).strip()
    except Exception:
        pass
    return None


def _get(session: Any, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    key = api_key()
    if not key:
        raise DataError("未配置 HITHINK_FINANCE_API_KEY")
    getter = session.get if session is not None else requests.get
    try:
        resp = getter(BASE + path, params=params, headers={"X-api-key": key}, timeout=30)
    except Exception as exc:  # noqa: BLE001
        raise DataError(f"同花顺官方 API 网络失败：{type(exc).__name__}: {exc}") from exc
    if getattr(resp, "status_code", 200) == 429:
        raise DataError("同花顺官方 API 触发限流（HTTP 429）：请降低频率/等待日额度重置")
    try:
        payload = resp.json()
    except Exception as exc:  # noqa: BLE001
        raise DataError(f"同花顺官方 API 返回非 JSON（HTTP {getattr(resp, 'status_code', '?')}）") from exc
    if payload.get("code") != 0:
        raise DataError(f"同花顺官方 API 错误 code={payload.get('code')}: {payload.get('message')}")
    return payload.get("data") or {}


def fetch_breadth(session: Any = None) -> dict[str, Any]:
    """Return whole-A-market breadth from the official snapshot + limit-down pool.

    Whole A includes 北交所 and ST stocks; up = last_price > prev_price among
    active quotes; limit-down count comes from the official limit-down pool
    (so ST's 5% limit is handled by the vendor, not guessed locally).
    """
    items: list[dict[str, Any]] = []
    offset = 0
    total = None
    ts = None
    while True:
        data = _get(session, "/api/a-share/prices/snapshot", {"limit": 1000, "offset": offset})
        total = int(data.get("total") or 0)
        page = data.get("item") or []
        items.extend(page)
        if data.get("timestamp"):
            ts = int(data["timestamp"])
        if not page or len(items) >= total:
            break
        offset += len(page)
    if not items or total is None:
        raise DataError("同花顺官方快照为空")
    now = datetime.fromtimestamp((ts or 0) / 1000, SHANGHAI) if ts else datetime.now(SHANGHAI)
    date = now.strftime("%Y-%m-%d")
    up = 0
    active = 0
    for row in items:
        last = row.get("last_price")
        prev = row.get("prev_price")
        if last is None or prev is None or last <= 0 or prev <= 0:
            continue
        active += 1
        if last > prev:
            up += 1
    day_start = datetime(now.year, now.month, now.day, tzinfo=SHANGHAI)
    date_ms = int(day_start.timestamp() * 1000)
    pool_items: list[dict[str, Any]] = []
    page_no = 1
    pool_total = 0
    while True:
        pd = _get(session, "/api/a-share/special-data/limit-down-pool",
                  {"date_ms": date_ms, "page": page_no, "size": 200})
        pg = pd.get("pagination") or {}
        pool_total = int(pg.get("total") or 0)
        pool_items.extend(pd.get("item") or [])
        if page_no >= int(pg.get("pages") or 1) or not (pd.get("item") or []):
            break
        page_no += 1
    # Prefer the vendor's total; fall back to collected rows if pagination is odd.
    limit_down = pool_total if pool_total else len(pool_items)
    return {
        "date": date, "as_of": now.strftime("%Y-%m-%d %H:%M:%S"),
        "up_count": up, "limit_down_count": limit_down, "total": active,
        "source": "hithink", "quotes": len(items), "limit_down_items": len(pool_items),
    }
