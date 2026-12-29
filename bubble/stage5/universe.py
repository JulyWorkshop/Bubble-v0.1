"""Board classification and the user-selected tradable stock pool."""

from __future__ import annotations

from typing import Iterable

__all__ = [
    "BOARD_LABELS",
    "DEFAULT_BOARDS",
    "AUTO_BOARDS",
    "normalize_code",
    "classify_board",
    "is_stock",
    "eligible",
    "validate_boards",
]

BOARD_LABELS = {
    "main": "沪深主板", "chinext": "创业板", "star": "科创板",
    "bse": "北交所", "other": "其他",
}
DEFAULT_BOARDS: frozenset[str] = frozenset({"main"})
# v0.1 自动模拟/未来自动交易范围：北交所盘后定价条款未施行，不自动纳入。
AUTO_BOARDS: frozenset[str] = frozenset({"main", "chinext", "star"})
ALL_BOARDS: frozenset[str] = frozenset(BOARD_LABELS)


def normalize_code(value: str) -> str:
    raw = str(value).strip().lower()
    if raw.startswith(("sh", "sz", "bj")) and len(raw) == 8:
        return raw
    if raw.isdigit() and len(raw) == 6:
        if raw.startswith(("60", "68", "689")):
            return "sh" + raw
        if raw.startswith(("00", "30")):
            return "sz" + raw
        if raw.startswith(("8", "4", "920")):
            return "bj" + raw
    raise ValueError(f"无法识别股票代码：{value!r}（需要 sh/sz/bj 前缀或 6 位数字）")


def classify_board(code: str) -> str:
    c = str(code).strip().lower()
    if c.startswith(("sh60", "sh601", "sh603", "sh605", "sz00")):
        return "main"
    if c.startswith(("sz30",)):
        return "chinext"
    if c.startswith(("sh688", "sh689")):
        return "star"
    if c.startswith("bj") or c.startswith(("8", "4", "920")):
        return "bse"
    return "other"


def is_stock(code: str) -> bool:
    return classify_board(code) in ("main", "chinext", "star", "bse")


def validate_boards(boards: Iterable[str]) -> frozenset[str]:
    chosen = frozenset(str(b) for b in boards)
    unknown = chosen - ALL_BOARDS
    if unknown:
        raise ValueError(f"未知板块：{sorted(unknown)}")
    if "bse" in chosen:
        raise ValueError("北交所 v0.1 不自动交易；请只选沪深主板/创业板/科创板")
    if not chosen:
        raise ValueError("至少选择一个板块")
    return chosen


def eligible(code: str, name: str, boards: Iterable[str]) -> bool:
    """ST / new stocks are intentionally NOT excluded by name.

    Only the user-selected board set and the stock/non-stock distinction
    apply.  The user's real account permission is not pre-queried.
    """
    chosen = validate_boards(boards)
    c = str(code).strip().lower()
    if not is_stock(c):
        return False
    return classify_board(c) in chosen
