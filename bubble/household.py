"""Bubble 阶段 3 / Task 5：家庭 95/5 月供、独立主动仓现金桶与只读总览。

主口径（家庭总览首页）：**5% 主动仓 + 95% 永久组合核心**，整体目标
股票 25% / 债券 25% / 黄金 25% / 现金 25%。核心内部归一化权重
（总口径 ÷ core_share，如 510880 13.1579%）只作为 drill-down 明细。

本模块只读写自己的家庭账本：``<household_root>/<id>/`` 下
``household.json``、``active_cash.json``、``contributions.csv``、
``events.jsonl``，以及仅在写操作期间短暂存在的 ``.lock``。
核心永久账本（``bubble.permanent``）与可选主动 paper 账本（``bubble.paper``）
只读；不自动把每月 250 元注入旧 paper 账本、不自动跨账户调拨、不联网、
不产生交易。

月供规则：
- 每月**首个核心已处理交易日**（即核心 ``equity.csv`` 中该自然月的第一行；
  首月 = 核心首处理日）记录一笔 ``monthly_total = 5000``：
  核心 4750（95%，由核心账本自己的 ``cashflows.csv`` 记入，本模块不再写）
  + 主动仓现金桶 250（5%，只进本模块的 ``active_cash.json`` 余额）。
- ``run`` 以核心 ``equity.csv`` 的已处理日期为唯一权威日历；目标日必须已被
  核心处理。首次运行补齐到目标日（无上限）；之后单次最多补 10 个核心交易日。
- 同一目标日再次运行 → no-op，不写任何文件（逐字节不变）。
- 失败追加恰好一条 ``error`` 事件，不推进 ``active_cash``/``contributions.csv``。

只读总览 ``overview``：
- 实际股票 = 核心 510880 + 510300 市值 + 主动账本最后股票市值；
- 实际债券/黄金 = 核心 511010/518880；
- 实际现金 = 核心现金 + 主动现金桶余额 + 主动账本 ``state.cash``；
- 账户拆分 = 永久核心 vs 主动仓（现金桶 + 主动账本）；
- 合并权重严格 ``< 15%`` / ``> 35%`` 才告警（不自动交易）；
- 核对核心累计月供（``cashflows.csv`` 的 contribution）与家庭记录核心金额、
  主动入账与 95/5；不一致只告警（不静默补齐）。

``status`` 与 ``overview`` 共用 ``_contribution_audit`` 同一套月供 95/5 核对
（核心累计/次数 vs 家庭记录/计划/现金桶），不一致同样进入 ``warnings``；
``status`` 还提示核心未运行（``core_not_run``）与核心/家庭未处理错误。

初始资金：本模块只管理**月度** 95/5；不记录初始资金的 95/5 拆分（默认 0 起步）。
核心账本若有 ``initial_capital``（核心层口径 = 总初始资金 × 95%，Task 4），总览计入
核心权益并在 ``contributions.core.initial_total`` 单列，**不参与**月供 95/5 核对；
主动侧初始 5% 需人工另行安排，不自动进现金桶。
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import math
import numbers
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from bubble import paper, permanent

# ------------------------------------------------------------------ 常量 / 路径

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HOUSEHOLD_ROOT = PROJECT_ROOT / "data" / "portfolio" / "household"
PERMANENT_ROOT = permanent.PERMANENT_ROOT
PAPER_ROOT = paper.PAPER_ROOT

HOUSEHOLD_JSON = "household.json"
ACTIVE_CASH_JSON = "active_cash.json"
CONTRIBUTIONS_CSV = "contributions.csv"
EVENTS_JSONL = "events.jsonl"
LOCK_FILE = ".lock"
LEDGER_FILES: tuple[str, ...] = (
    HOUSEHOLD_JSON,
    ACTIVE_CASH_JSON,
    CONTRIBUTIONS_CSV,
    EVENTS_JSONL,
)
CONTRIBUTION_COLUMNS: tuple[str, ...] = (
    "date",
    "total",
    "core_amount",
    "active_amount",
)

HOUSEHOLD_SCHEMA = "bubble.household.plan.v1"
ACTIVE_CASH_SCHEMA = "bubble.household.active_cash.v1"
STATUS_SCHEMA = "bubble.household.status.v1"
OVERVIEW_SCHEMA = "bubble.household.overview.v1"

MAX_CATCH_UP_DAYS = 10
DEFAULT_MONTHLY_TOTAL = 5000.0
DEFAULT_CORE_SHARE = 0.95
_EVENT_TAIL = 10
_TOL = 1e-6

_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$", re.ASCII)
_DATE_PATTERN = re.compile(r"^(?:\d{8}|\d{4}-\d{2}-\d{2})$", re.ASCII)

_CLASS_LABELS: dict[str, str] = {
    "stock": "股票",
    "bond": "债券",
    "gold": "黄金",
    "cash": "现金",
}
_CLASSES: tuple[str, ...] = ("stock", "bond", "gold", "cash")

_HOUSEHOLD_KEYS = frozenset({
    "schema", "household_id", "created_date", "start_date",
    "core_portfolio", "active_books", "plan",
})
_PLAN_KEYS = frozenset({
    "monthly_total", "core_share", "active_share", "core_amount", "active_amount",
})
_ACTIVE_CASH_KEYS = frozenset({
    "schema", "household_id", "balance", "cumulative_contributed",
    "last_run_date", "last_contribution_date",
})


# ------------------------------------------------------------------ 基础工具


def _require_root(value: Any, label: str = "household_root") -> Path:
    if not isinstance(value, (str, Path)):
        raise ValueError(
            f"{label} 必须是 str 或 Path，收到 {type(value).__name__}"
        )
    return Path(value)


def _validate_id(value: Any, label: str) -> str:
    if not isinstance(value, str) or _ID_PATTERN.fullmatch(value) is None:
        raise ValueError(
            f"{label} 非法：{value!r}（只允许字母/数字开头，其后为字母/数字/"
            "下划线/连字符，长度 1~64）"
        )
    return value


def _parse_date(value: Any, label: str = "date") -> dt.date:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if _DATE_PATTERN.fullmatch(text) is None:
            raise ValueError(
                f"{label} 格式非法：{value!r}（只接受 YYYYMMDD 或 YYYY-MM-DD）"
            )
        fmt = "%Y%m%d" if len(text) == 8 else "%Y-%m-%d"
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError as exc:
            raise ValueError(
                f"{label} 不是合法日期：{value!r}（只接受 YYYYMMDD 或 YYYY-MM-DD）"
            ) from exc
    raise ValueError(
        f"{label} 必须是 YYYYMMDD / YYYY-MM-DD 字符串或日期对象，"
        f"收到 {value!r}（{type(value).__name__}）"
    )


def _iso(day: dt.date) -> str:
    return day.strftime("%Y-%m-%d")


def _today_iso(today: Any = None) -> str:
    if today is None:
        return dt.date.today().strftime("%Y-%m-%d")
    return _iso(_parse_date(today, "today"))


def _optional_iso(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label} 必须是 YYYY-MM-DD 字符串或 null，收到 {value!r}")
    day = _parse_date(value, label)
    if _iso(day) != value:
        raise ValueError(f"{label} 必须是规范 YYYY-MM-DD，收到 {value!r}")
    return value


def _finite_real(
    value: Any, name: str, *, minimum: float | None = None
) -> float:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise ValueError(f"{name} 必须是数值，收到 {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} 必须是有限数值（禁止 NaN/inf），收到 {value!r}")
    if minimum is not None and number < minimum:
        raise ValueError(f"{name} 不能小于 {minimum}，收到 {value!r}")
    return number


def _close(left: float, right: float) -> bool:
    return abs(left - right) <= _TOL * max(1.0, abs(left), abs(right))


def _fmt_pct(value: Any, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "n/a"
    if not math.isfinite(number):
        return "n/a"
    return f"{number * 100.0:.{digits}f}%"


def _fmt_money(value: Any) -> str:
    if value is None:
        return "n/a"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "n/a"
    if not math.isfinite(number):
        return "n/a"
    return f"{number:,.2f}"


def _strict_json_text(payload: Any, *, what: str = "JSON") -> str:
    try:
        return json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{what} 无法序列化为严格 JSON（禁止 NaN/inf）：{exc}") from exc


def _event_line(event: Mapping[str, Any], *, context: str = "event") -> str:
    if not isinstance(event, Mapping):
        raise ValueError(f"{context} 事件必须是 Mapping，收到 {type(event).__name__}")
    try:
        return json.dumps(dict(event), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"{context} 事件无法序列化为严格 JSON（禁止 NaN/inf）：{exc}"
        ) from exc


def _append_text(existing: str, lines: Sequence[str]) -> str:
    if not lines:
        return existing
    prefix = existing
    if prefix and not prefix.endswith("\n"):
        prefix += "\n"
    return prefix + "\n".join(lines) + "\n"


def _atomic_write_text(path: Path, text: str) -> None:
    """同目录临时文件 + fsync + ``os.replace`` 原子写出（UTF-8、LF）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except BaseException:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _acquire_lock(ledger_dir: Path) -> Path:
    """在家庭账本目录创建排他锁 ``.lock``（仅写操作期间短暂持有）。"""
    lock_path = ledger_dir / LOCK_FILE
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError as exc:
        raise ValueError(
            f"家庭账本正被另一个进程使用（锁文件 {lock_path}）；若确认无其他进程"
            "在运行（例如上次异常退出留下了残留锁），请人工核对后手动删除该锁"
            "文件再重试"
        ) from exc
    try:
        payload = (
            f"pid={os.getpid()}\n"
            f"time={dt.datetime.now().isoformat(timespec='seconds')}\n"
        )
        os.write(fd, payload.encode("utf-8"))
    finally:
        os.close(fd)
    return lock_path


def _release_lock(lock_path: Path) -> None:
    try:
        lock_path.unlink(missing_ok=True)
    except OSError:
        pass


# ------------------------------------------------------------------ 家庭账本读取 / 校验


def _read_json_file(path: Path, label: str) -> Any:
    if not path.is_file():
        raise ValueError(f"账本缺少 {label}：{path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
        raise ValueError(f"账本 {label} 无法解析：{path}（{exc}）") from exc


def _read_events_file(path: Path) -> tuple[list[dict[str, Any]], str]:
    if not path.is_file():
        raise ValueError(f"账本缺少 {EVENTS_JSONL}：{path}")
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError) as exc:
        raise ValueError(f"账本 events.jsonl 无法读取：{path}（{exc}）") from exc
    events: list[dict[str, Any]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"账本 events.jsonl 第 {lineno} 行不是合法 JSON：{path}（{exc}）"
            ) from exc
        if not isinstance(event, dict):
            raise ValueError(f"账本 events.jsonl 第 {lineno} 行必须是 JSON object")
        events.append(event)
    return events, text


def _unhandled_errors(events: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    last_ack = -1
    for index, event in enumerate(events):
        if isinstance(event, Mapping) and event.get("type") == "error_ack":
            last_ack = index
    return [
        dict(event)
        for event in events[last_ack + 1 :]
        if isinstance(event, Mapping) and event.get("type") == "error"
    ]


def _validate_plan(raw: Any) -> dict[str, float]:
    if not isinstance(raw, Mapping):
        raise ValueError("household.json 的 plan 必须是 JSON object")
    missing = sorted(_PLAN_KEYS - set(raw))
    extra = sorted(set(raw) - _PLAN_KEYS)
    if missing or extra:
        raise ValueError(
            f"household.json 的 plan 字段不符合要求：缺少 {missing}，多余 {extra}"
        )
    monthly_total = _finite_real(raw["monthly_total"], "plan.monthly_total")
    if monthly_total <= 0.0:
        raise ValueError(f"plan.monthly_total 必须为正数，收到 {raw['monthly_total']!r}")
    core_share = _finite_real(raw["core_share"], "plan.core_share")
    if not (0.0 < core_share < 1.0):
        raise ValueError(f"plan.core_share 必须在 (0, 1) 内，收到 {raw['core_share']!r}")
    active_share_raw = _finite_real(raw["active_share"], "plan.active_share")
    if not _close(active_share_raw, 1.0 - core_share):
        raise ValueError(
            f"plan.active_share={active_share_raw!r} 必须等于 1 - core_share="
            f"{1.0 - core_share!r}"
        )
    active_share = round(1.0 - core_share, 12)
    core_amount = _finite_real(raw["core_amount"], "plan.core_amount", minimum=0.0)
    active_amount = _finite_real(raw["active_amount"], "plan.active_amount", minimum=0.0)
    if not _close(core_amount, monthly_total * core_share):
        raise ValueError(
            f"plan.core_amount={core_amount!r} 必须等于 monthly_total×core_share="
            f"{monthly_total * core_share!r}"
        )
    if not _close(active_amount, monthly_total - monthly_total * core_share):
        raise ValueError(
            f"plan.active_amount={active_amount!r} 必须等于 monthly_total×(1-core_share)="
            f"{monthly_total - monthly_total * core_share!r}"
        )
    if not _close(core_amount + active_amount, monthly_total):
        raise ValueError(
            f"plan.core_amount + plan.active_amount 必须等于 plan.monthly_total="
            f"{monthly_total!r}"
        )
    return {
        "monthly_total": monthly_total,
        "core_share": core_share,
        "active_share": active_share,
        "core_amount": core_amount,
        "active_amount": active_amount,
    }


def _load_plan_doc(ledger_dir: Path, household_id: str) -> dict[str, Any]:
    payload = _read_json_file(ledger_dir / HOUSEHOLD_JSON, HOUSEHOLD_JSON)
    if not isinstance(payload, Mapping):
        raise ValueError("household.json 顶层必须是 JSON object")
    missing = sorted(_HOUSEHOLD_KEYS - set(payload))
    extra = sorted(set(payload) - _HOUSEHOLD_KEYS)
    if missing or extra:
        raise ValueError(
            f"household.json 字段不符合要求：缺少 {missing}，多余 {extra}"
        )
    if payload["schema"] != HOUSEHOLD_SCHEMA:
        raise ValueError(
            f"household.json schema 不支持：{payload['schema']!r}"
            f"（期望 {HOUSEHOLD_SCHEMA!r}）"
        )
    if payload["household_id"] != household_id:
        raise ValueError(
            f"household.json 的 household_id={payload['household_id']!r} 与请求 "
            f"{household_id!r} 不一致"
        )
    created = _optional_iso(payload["created_date"], "household.created_date")
    start = _optional_iso(payload["start_date"], "household.start_date")
    if created is None or start is None:
        raise ValueError("household.json 的 created_date/start_date 不能为空")
    core_portfolio = _validate_id(payload["core_portfolio"], "core_portfolio")
    raw_books = payload["active_books"]
    if not isinstance(raw_books, list):
        raise ValueError("household.json 的 active_books 必须是 list")
    seen: set[str] = set()
    books: list[str] = []
    for item in raw_books:
        _validate_id(item, "active_book")
        if item in seen:
            raise ValueError(f"household.json 的 active_books 含重复 id：{item!r}")
        seen.add(item)
        books.append(item)
    plan = _validate_plan(payload["plan"])
    doc = dict(payload)
    doc["active_books"] = books
    doc["plan"] = plan
    return doc


def _validate_active_cash(raw: Any, household_id: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError("active_cash.json 顶层必须是 JSON object")
    missing = sorted(_ACTIVE_CASH_KEYS - set(raw))
    extra = sorted(set(raw) - _ACTIVE_CASH_KEYS)
    if missing or extra:
        raise ValueError(
            f"active_cash.json 字段不符合要求：缺少 {missing}，多余 {extra}"
        )
    if raw["schema"] != ACTIVE_CASH_SCHEMA:
        raise ValueError(
            f"active_cash.json schema 不支持：{raw['schema']!r}"
            f"（期望 {ACTIVE_CASH_SCHEMA!r}）"
        )
    if raw["household_id"] != household_id:
        raise ValueError(
            f"active_cash.json 的 household_id={raw['household_id']!r} 与请求 "
            f"{household_id!r} 不一致"
        )
    balance = _finite_real(raw["balance"], "active_cash.balance", minimum=0.0)
    cumulative = _finite_real(
        raw["cumulative_contributed"], "active_cash.cumulative_contributed", minimum=0.0
    )
    if not _close(balance, cumulative):
        raise ValueError(
            f"active_cash.balance={balance!r} 与 cumulative_contributed={cumulative!r} "
            "不一致（V0.1 无提现/划出记录，二者应相等）"
        )
    last_run = _optional_iso(raw["last_run_date"], "active_cash.last_run_date")
    last_contrib = _optional_iso(
        raw["last_contribution_date"], "active_cash.last_contribution_date"
    )
    if last_contrib is not None and last_run is None:
        raise ValueError(
            "active_cash.last_contribution_date 非空但 last_run_date 为空"
        )
    return {
        "schema": ACTIVE_CASH_SCHEMA,
        "household_id": household_id,
        "balance": balance,
        "cumulative_contributed": cumulative,
        "last_run_date": last_run,
        "last_contribution_date": last_contrib,
    }


def _contributions_text(rows: Sequence[Mapping[str, Any]]) -> str:
    lines = [",".join(CONTRIBUTION_COLUMNS)]
    for row in rows:
        lines.append(
            ",".join([
                str(row["date"]),
                repr(float(row["total"])),
                repr(float(row["core_amount"])),
                repr(float(row["active_amount"])),
            ])
        )
    return "\n".join(lines) + "\n"


def _read_contributions(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise ValueError(f"账本缺少 {CONTRIBUTIONS_CSV}：{path}")
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError) as exc:
        raise ValueError(f"账本 contributions.csv 无法读取：{path}（{exc}）") from exc
    try:
        raw_rows = [row for row in csv.reader(io.StringIO(text)) if any(c.strip() for c in row)]
    except csv.Error as exc:
        raise ValueError(f"账本 contributions.csv 无法解析：{path}（{exc}）") from exc
    if not raw_rows:
        raise ValueError(f"账本 {CONTRIBUTIONS_CSV} 为空（缺少表头）：{path}")
    header = tuple(cell.strip() for cell in raw_rows[0])
    if header != CONTRIBUTION_COLUMNS:
        raise ValueError(
            f"贡献记录表头非法：期望 {list(CONTRIBUTION_COLUMNS)}，实际 {list(header)}"
            f"（{path}）"
        )
    rows: list[dict[str, Any]] = []
    for lineno, raw in enumerate(raw_rows[1:], start=2):
        if len(raw) != len(CONTRIBUTION_COLUMNS):
            raise ValueError(
                f"贡献记录第 {lineno} 行列数非法：期望 {len(CONTRIBUTION_COLUMNS)}，"
                f"实际 {len(raw)}（{path}）"
            )
        day_raw = raw[0].strip()
        try:
            day = _iso(_parse_date(day_raw, "contributions.date"))
        except ValueError as exc:
            raise ValueError(f"贡献记录第 {lineno} 行 date 非法：{exc}") from exc
        values: list[float] = []
        for col, text_value in zip(CONTRIBUTION_COLUMNS[1:], raw[1:]):
            try:
                number = float(text_value.strip())
            except ValueError as exc:
                raise ValueError(
                    f"贡献记录第 {lineno} 行 {col} 不是数值：{text_value!r}"
                ) from exc
            if not math.isfinite(number) or number < 0.0:
                raise ValueError(
                    f"贡献记录第 {lineno} 行 {col} 必须是非负有限数值，"
                    f"收到 {text_value!r}"
                )
            values.append(number)
        total, core_amount, active_amount = values
        if not _close(total, core_amount + active_amount):
            raise ValueError(
                f"贡献记录 {day} 的 total={total!r} 不等于 core_amount+active_amount="
                f"{core_amount + active_amount!r}"
            )
        rows.append({
            "date": day,
            "total": total,
            "core_amount": core_amount,
            "active_amount": active_amount,
        })
    for prev, cur in zip(rows, rows[1:]):
        if cur["date"] <= prev["date"]:
            raise ValueError(
                f"贡献记录日期不是严格递增：{prev['date']} -> {cur['date']}（{path}）"
            )
    return rows


def _load_ledger(ledger_dir: Path, household_id: str) -> dict[str, Any]:
    """结构/账本自检（不含核心日历核对）：任何不一致 → ValueError。"""
    prefix = "家庭账本不一致（可能上次写入中断），需人工核对"
    if not ledger_dir.is_dir():
        raise ValueError(f"家庭账本不存在：{ledger_dir}（请先执行 init --id {household_id}）")
    missing = [name for name in LEDGER_FILES if not (ledger_dir / name).is_file()]
    if missing:
        raise ValueError(
            f"{prefix}：缺少文件 {missing}（{ledger_dir}）；请人工核对，不要手改账本"
        )
    try:
        plan_doc = _load_plan_doc(ledger_dir, household_id)
        plan = plan_doc["plan"]
        raw_cash = _read_json_file(ledger_dir / ACTIVE_CASH_JSON, ACTIVE_CASH_JSON)
        active_cash = _validate_active_cash(raw_cash, household_id)
        rows = _read_contributions(ledger_dir / CONTRIBUTIONS_CSV)
        events, events_text = _read_events_file(ledger_dir / EVENTS_JSONL)

        total_active = float(sum(row["active_amount"] for row in rows))
        if not _close(total_active, active_cash["cumulative_contributed"]):
            raise ValueError(
                f"contributions.csv 主动金额合计 {total_active!r} 与 "
                f"active_cash.cumulative_contributed={active_cash['cumulative_contributed']!r} "
                "不一致"
            )
        if not _close(active_cash["balance"], total_active):
            raise ValueError(
                f"active_cash.balance={active_cash['balance']!r} 与 contributions.csv "
                f"主动金额合计 {total_active!r} 不一致"
            )
        expected_last = rows[-1]["date"] if rows else None
        if active_cash["last_contribution_date"] != expected_last:
            raise ValueError(
                f"active_cash.last_contribution_date={active_cash['last_contribution_date']!r} "
                f"与 contributions.csv 末行日期 {expected_last!r} 不一致"
            )
        last_run = active_cash["last_run_date"]
        if rows:
            if last_run is None:
                raise ValueError("contributions.csv 非空但 active_cash.last_run_date 为空")
            if last_run < rows[-1]["date"]:
                raise ValueError(
                    f"active_cash.last_run_date={last_run} 早于 contributions.csv 末行日期 "
                    f"{rows[-1]['date']}"
                )
        elif last_run is not None:
            raise ValueError("contributions.csv 为空但 active_cash.last_run_date 非空")
    except ValueError as exc:
        if str(exc).startswith("家庭账本不存在"):
            raise
        if str(exc).startswith(prefix):
            raise
        raise ValueError(f"{prefix}：{exc}（{ledger_dir}）") from exc
    return {
        "dir": ledger_dir,
        "household_id": household_id,
        "plan_doc": plan_doc,
        "plan": plan,
        "active_cash": active_cash,
        "contributions": rows,
        "events": events,
        "events_text": events_text,
    }


def _plan_issues(
    plan: Mapping[str, float], rows: Sequence[Mapping[str, Any]]
) -> list[dict[str, str]]:
    """家庭贡献记录 vs 月供计划（95/5）的差异（只告警/拒绝继续，不静默补齐）。"""
    issues: list[dict[str, str]] = []
    for row in rows:
        diffs: list[str] = []
        if not _close(row["total"], plan["monthly_total"]):
            diffs.append(f"total={_fmt_money(row['total'])}")
        if not _close(row["core_amount"], plan["core_amount"]):
            diffs.append(f"core_amount={_fmt_money(row['core_amount'])}")
        if not _close(row["active_amount"], plan["active_amount"]):
            diffs.append(f"active_amount={_fmt_money(row['active_amount'])}")
        if row["total"] > 0.0:
            if not _close(row["core_amount"] / row["total"], plan["core_share"]):
                diffs.append(f"core/total={row['core_amount'] / row['total']:.4f}")
            if not _close(row["active_amount"] / row["total"], plan["active_share"]):
                diffs.append(f"active/total={row['active_amount'] / row['total']:.4f}")
        if diffs:
            issues.append({
                "code": "ratio_household_plan_mismatch",
                "severity": "warning",
                "message": (
                    f"贡献记录 {row['date']} 与月供计划不一致（实际 {'、'.join(diffs)}；"
                    f"计划 total={_fmt_money(plan['monthly_total'])}、"
                    f"core={_fmt_money(plan['core_amount'])}、"
                    f"active={_fmt_money(plan['active_amount'])}）"
                ),
            })
    return issues


# ------------------------------------------------------------------ 核心账本 / 主动账本只读视图


def _read_core_cashflows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise ValueError(f"核心账本缺少 cashflows.csv：{path}")
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError) as exc:
        raise ValueError(f"核心账本 cashflows.csv 无法读取：{path}（{exc}）") from exc
    try:
        raw_rows = [row for row in csv.reader(io.StringIO(text)) if any(c.strip() for c in row)]
    except csv.Error as exc:
        raise ValueError(f"核心账本 cashflows.csv 无法解析：{path}（{exc}）") from exc
    header = tuple(cell.strip() for cell in raw_rows[0]) if raw_rows else ()
    if header != permanent.CASHFLOW_COLUMNS:
        raise ValueError(
            f"核心账本 cashflows.csv 表头非法：期望 {list(permanent.CASHFLOW_COLUMNS)}，"
            f"实际 {list(header)}（{path}）"
        )
    rows: list[dict[str, Any]] = []
    for lineno, raw in enumerate(raw_rows[1:], start=2):
        if len(raw) != len(permanent.CASHFLOW_COLUMNS):
            raise ValueError(f"核心账本 cashflows.csv 第 {lineno} 行列数非法：{path}")
        day_raw = raw[0].strip()
        day = _iso(_parse_date(day_raw, "cashflow.date"))
        kind = raw[1].strip()
        if kind not in ("initial", "contribution"):
            raise ValueError(
                f"核心账本 cashflows.csv 第 {lineno} 行 kind 非法：{kind!r}（{path}）"
            )
        try:
            amount = float(raw[2].strip())
        except ValueError as exc:
            raise ValueError(
                f"核心账本 cashflows.csv 第 {lineno} 行 amount 不是数值：{raw[2]!r}"
            ) from exc
        if not math.isfinite(amount) or amount < 0.0:
            raise ValueError(
                f"核心账本 cashflows.csv 第 {lineno} 行 amount 必须是非负有限数值：{raw[2]!r}"
            )
        rows.append({"date": day, "kind": kind, "amount": amount})
    return rows


def _read_core_equity_dates(path: Path) -> list[str]:
    if not path.is_file():
        raise ValueError(f"核心账本缺少 equity.csv：{path}")
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError) as exc:
        raise ValueError(f"核心账本 equity.csv 无法读取：{path}（{exc}）") from exc
    try:
        raw_rows = [row for row in csv.reader(io.StringIO(text)) if any(c.strip() for c in row)]
    except csv.Error as exc:
        raise ValueError(f"核心账本 equity.csv 无法解析：{path}（{exc}）") from exc
    header = tuple(cell.strip() for cell in raw_rows[0]) if raw_rows else ()
    if header != permanent.LEDGER_EQUITY_COLUMNS:
        raise ValueError(
            f"核心账本 equity.csv 表头非法：期望 {list(permanent.LEDGER_EQUITY_COLUMNS)}，"
            f"实际 {list(header)}（{path}）"
        )
    dates: list[str] = []
    for lineno, raw in enumerate(raw_rows[1:], start=2):
        day_raw = raw[0].strip() if raw else ""
        try:
            day = _iso(_parse_date(day_raw, "equity.date"))
        except ValueError as exc:
            raise ValueError(
                f"核心账本 equity.csv 第 {lineno} 行 date 非法：{exc}"
            ) from exc
        if day != day_raw:
            raise ValueError(
                f"核心账本 equity.csv 第 {lineno} 行 date 不是规范 YYYY-MM-DD：{day_raw!r}"
            )
        dates.append(day)
    return dates


def _core_view(permanent_root: Any, portfolio_id: Any) -> dict[str, Any]:
    """只读读取核心永久账本（复用 ``permanent.status_portfolio`` 的完整一致性自检）。"""
    status = permanent.status_portfolio(permanent_root, portfolio_id)
    core_dir = Path(permanent_root) / status["portfolio_id"]
    config = status["config"]
    state = status["state"]
    last = status["last_equity"]
    dates = _read_core_equity_dates(core_dir / permanent.EQUITY_CSV)
    if len(dates) != status["trading_days"]:
        raise ValueError(
            f"核心账本 {status['portfolio_id']} equity.csv 行数 {len(dates)} 与 "
            f"trading_days {status['trading_days']} 不一致"
        )
    if status["last_run_date"] is None:
        if dates:
            raise ValueError(f"核心账本 {status['portfolio_id']} last_run_date 为空但 equity.csv 非空")
    elif not dates or dates[-1] != status["last_run_date"]:
        raise ValueError(
            f"核心账本 {status['portfolio_id']} equity.csv 末行日期与 last_run_date "
            f"{status['last_run_date']} 不一致"
        )
    for prev, cur in zip(dates, dates[1:]):
        if cur <= prev:
            raise ValueError(f"核心账本 {status['portfolio_id']} equity.csv 日期不是严格递增：{prev} -> {cur}")

    if last is not None:
        equity = float(last["equity"])
        cash = float(last["cash"])
        stock_value = float(last["stock_value"])
        bond_value = float(last["bond_value"])
        gold_value = float(last["gold_value"])
        last_equity_date: str | None = last["date"]
        weights = status["weights"]
        internal_weights = {cls: float(weights[cls]) for cls in _CLASSES} if weights is not None else None
        stock_by_code = {"510880": 0.0, "510300": 0.0}
        for holding in status["holdings"]:
            if holding.get("asset_class") == "stock" and holding.get("code") in stock_by_code:
                market_value = holding.get("market_value")
                if market_value is None:
                    raise ValueError(
                        f"核心账本 {status['portfolio_id']} 持仓 {holding.get('code')} 缺少市值"
                    )
                stock_by_code[holding["code"]] = float(market_value)
        if not _close(sum(stock_by_code.values()), stock_value):
            raise ValueError(
                f"核心账本 {status['portfolio_id']} 的股票持仓市值合计 "
                f"{sum(stock_by_code.values())!r} 与 equity.stock_value {stock_value!r} 不一致"
            )
    else:
        equity = float(state["cash"])
        cash = equity
        stock_value = bond_value = gold_value = 0.0
        last_equity_date = None
        internal_weights = None
        stock_by_code = {"510880": 0.0, "510300": 0.0}

    if not _close(stock_value + bond_value + gold_value + cash, equity):
        raise ValueError(
            f"核心账本 {status['portfolio_id']} 权益分项之和与 equity.equity 不一致"
        )

    total_targets = config["total_targets"]
    core_share_value = float(config["core_share"])
    active_share_value = 1.0 - core_share_value
    try:
        active_target = float(total_targets.get("active", active_share_value))
        overall_targets = {
            "stock": float(total_targets["510880"]) + float(total_targets["510300"]) + active_target,
            "bond": float(total_targets["511010"]),
            "gold": float(total_targets["518880"]),
            "cash": float(total_targets["cash"]),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"核心账本 {status['portfolio_id']} 的 total_targets 不完整：{exc}") from exc
    if not _close(sum(overall_targets.values()), 1.0):
        raise ValueError(
            f"核心账本 {status['portfolio_id']} 的整体目标权重合计 "
            f"{sum(overall_targets.values())!r} 不等于 1"
        )
    core_broad = status["targets"]["core_broad"]
    internal_targets = {cls: float(core_broad[cls]) for cls in _CLASSES}

    cashflows = _read_core_cashflows(core_dir / permanent.CASHFLOWS_CSV)
    contributions = [
        {"date": row["date"], "amount": row["amount"]}
        for row in cashflows
        if row["kind"] == "contribution"
    ]
    initial_cashflows = [
        {"date": row["date"], "amount": row["amount"]}
        for row in cashflows
        if row["kind"] == "initial"
    ]

    return {
        "portfolio_id": status["portfolio_id"],
        "start_date": status["start_date"],
        "last_run_date": status["last_run_date"],
        "last_equity_date": last_equity_date,
        "trading_days": int(status["trading_days"]),
        "dates": dates,
        "equity": equity,
        "cash": cash,
        "stock_value": stock_value,
        "bond_value": bond_value,
        "gold_value": gold_value,
        "stock_by_code": stock_by_code,
        "holdings": [dict(item) for item in status["holdings"]],
        "internal_weights": internal_weights,
        "internal_targets": internal_targets,
        "overall_targets": overall_targets,
        "core_share": core_share_value,
        "active_share": active_share_value,
        "monthly_total": float(config["monthly_total"]),
        "monthly_core": float(config["monthly_total"]) * core_share_value,
        "band_low": float(config["band_low"]),
        "band_high": float(config["band_high"]),
        "initial_capital": float(config["initial_capital"]),
        "contributions": contributions,
        "initial_cashflows": initial_cashflows,
        "unhandled_errors": list(status["unhandled_errors"]),
    }


def _read_book_view(paper_root: Any, book_id: str) -> dict[str, Any]:
    """只读读取一个已登记主动 paper 账本；缺失/重复/损坏不抛错，标记状态。"""
    _validate_id(book_id, "active_book")
    view: dict[str, Any] = {
        "book_id": book_id,
        "status": "error",
        "dir_status": None,
        "date": None,
        "cash": 0.0,
        "stock_value": 0.0,
        "equity": 0.0,
        "shares": 0,
        "promoted_at": None,
        "frozen": False,
        "risk_level": None,
        "risk_enabled": False,
        "note": None,
        "message": None,
    }
    try:
        _book_dir, dir_status = paper.find_book(paper_root, book_id)
    except (ValueError, OSError) as exc:
        message = str(exc)
        if "未找到" in message:
            status = "missing"
        elif "重复" in message or "无法确定" in message:
            status = "ambiguous"
        else:
            status = "error"
        view["status"] = status
        view["message"] = message
        return view
    view["dir_status"] = dir_status
    try:
        info = paper.status_book(paper_root, book_id)
        state = info.get("state") or {}
        book = info.get("book") or {}
        last = info.get("last_equity")
        cash = _finite_real(state.get("cash"), f"主动账本 {book_id} 的 state.cash", minimum=0.0)
        shares_raw = state.get("shares", 0)
        if isinstance(shares_raw, bool) or not isinstance(shares_raw, numbers.Integral):
            raise ValueError(f"主动账本 {book_id} 的 state.shares 非法：{shares_raw!r}")
        if last is not None:
            stock_value = _finite_real(
                last.get("market_value"), f"主动账本 {book_id} 的 market_value", minimum=0.0
            )
            date = _iso(_parse_date(last.get("date"), "book.date"))
        else:
            stock_value = 0.0
            date = None
    except (ValueError, OSError, TypeError, KeyError) as exc:
        view["status"] = "error"
        view["message"] = str(exc)
        return view
    view.update({
        "status": "ok",
        "date": date,
        "cash": cash,
        "stock_value": stock_value,
        "equity": cash + stock_value,
        "shares": int(shares_raw),
        "promoted_at": book.get("promoted_at"),
        "frozen": book.get("promoted_at") is not None,
        "risk_level": state.get("risk_level"),
        "risk_enabled": bool(book.get("risk")),
        "note": info.get("note"),
    })
    return view


# ------------------------------------------------------------------ init


def init_household(
    household_root: str | Path,
    household_id: str,
    *,
    core_portfolio: str,
    start_date: Any,
    monthly_total: float | None = None,
    core_share: float | None = None,
    active_books: Sequence[str] | str | None = (),
    permanent_root: str | Path = PERMANENT_ROOT,
    today: Any = None,
) -> dict[str, Any]:
    """创建家庭账本（只写家庭目录；不写核心/paper 账本）。

    - 要求核心永久账本**存在且通过一致性自检**（``permanent.status_portfolio``）；
    - ``start_date`` 必须与核心账本 ``start_date`` 一致（规范化为 YYYY-MM-DD）；
    - ``monthly_total`` / ``core_share`` 省略时沿用核心配置快照；显式传入时必须
      与核心配置一致（不静默改写）；月供按 ``core_amount = total×core_share``、
      ``active_amount = total - core_amount`` 拆分（默认 4750 / 250）；
    - ``active_books`` 只校验 id（允许稍后再建 paper 账本），不要求当前存在；
    - 创建 ``household.json``、``active_cash.json``（0 余额）、
      ``contributions.csv``（仅表头）、``events.jsonl``（一条 init 事件）。
      目录已存在（含空目录）→ 拒绝覆盖；失败清理本次新建目录。
    """
    root = _require_root(household_root)
    hid = _validate_id(household_id, "household_id")
    if start_date is None:
        raise ValueError("start_date 必填（YYYYMMDD 或 YYYY-MM-DD）")
    start_iso = _iso(_parse_date(start_date, "start_date"))
    created = _today_iso(today)

    if active_books is None:
        books: list[str] = []
    elif isinstance(active_books, str):
        books = [active_books]
    else:
        try:
            books = list(active_books)
        except TypeError as exc:
            raise ValueError("active_books 必须是字符串序列或 None") from exc
    seen: set[str] = set()
    for item in books:
        _validate_id(item, "active_book")
        if item in seen:
            raise ValueError(f"active_books 含重复 id：{item!r}")
        seen.add(item)

    core = _core_view(permanent_root, core_portfolio)
    core_pid = core["portfolio_id"]
    if start_iso != core["start_date"]:
        raise ValueError(
            f"start_date {start_iso} 与核心账本 {core_pid} 的 start_date "
            f"{core['start_date']} 不一致；家庭账本必须与核心同起点（不自动改写）"
        )
    cfg_total = core["monthly_total"]
    cfg_share = core["core_share"]
    total = cfg_total if monthly_total is None else _finite_real(monthly_total, "monthly_total")
    if total <= 0.0:
        raise ValueError(f"monthly_total 必须为正数，收到 {monthly_total!r}")
    if not _close(total, cfg_total):
        raise ValueError(
            f"monthly_total={total!r} 与核心账本 {core_pid} 的 config.monthly_total="
            f"{cfg_total!r} 不一致；家庭账本必须沿用核心配置（不静默改写）"
        )
    share = cfg_share if core_share is None else _finite_real(core_share, "core_share")
    if not (0.0 < share < 1.0):
        raise ValueError(f"core_share 必须在 (0, 1) 内，收到 {core_share!r}")
    if not _close(share, cfg_share):
        raise ValueError(
            f"core_share={share!r} 与核心账本 {core_pid} 的 config.core_share="
            f"{cfg_share!r} 不一致；家庭账本必须沿用核心配置（不静默改写）"
        )
    core_amount = total * share
    active_amount = total - core_amount
    plan = {
        "monthly_total": total,
        "core_share": share,
        "active_share": round(1.0 - share, 12),
        "core_amount": core_amount,
        "active_amount": active_amount,
    }

    ledger_dir = root / hid
    if ledger_dir.exists():
        raise ValueError(f"家庭账本已存在，拒绝覆盖：{ledger_dir}")
    root.mkdir(parents=True, exist_ok=True)
    try:
        ledger_dir.mkdir(parents=False, exist_ok=False)
    except FileExistsError as exc:
        raise ValueError(f"家庭账本已存在，拒绝覆盖：{ledger_dir}") from exc

    plan_doc = {
        "schema": HOUSEHOLD_SCHEMA,
        "household_id": hid,
        "created_date": created,
        "start_date": start_iso,
        "core_portfolio": core_pid,
        "active_books": books,
        "plan": plan,
    }
    cash_doc = {
        "schema": ACTIVE_CASH_SCHEMA,
        "household_id": hid,
        "balance": 0.0,
        "cumulative_contributed": 0.0,
        "last_run_date": None,
        "last_contribution_date": None,
    }
    init_event = {
        "date": created,
        "type": "init",
        "household_id": hid,
        "core_portfolio": core_pid,
        "start_date": start_iso,
        "plan": dict(plan),
        "active_books": list(books),
    }
    try:
        _atomic_write_text(
            ledger_dir / HOUSEHOLD_JSON, _strict_json_text(plan_doc, what="household.json")
        )
        _atomic_write_text(
            ledger_dir / ACTIVE_CASH_JSON,
            _strict_json_text(cash_doc, what="active_cash.json"),
        )
        _atomic_write_text(
            ledger_dir / CONTRIBUTIONS_CSV, ",".join(CONTRIBUTION_COLUMNS) + "\n"
        )
        _atomic_write_text(
            ledger_dir / EVENTS_JSONL, _append_text("", [_event_line(init_event, context="init")])
        )
    except BaseException:
        shutil.rmtree(ledger_dir, ignore_errors=True)
        raise
    return {
        "household_id": hid,
        "household_dir": str(ledger_dir),
        "household_root": str(root),
        "created_date": created,
        "core_portfolio": core_pid,
        "start_date": start_iso,
        "plan": plan,
        "active_books": books,
        "files": list(LEDGER_FILES),
        "core_last_run_date": core["last_run_date"],
        "core_trading_days": core["trading_days"],
        "core_unhandled_errors": len(core["unhandled_errors"]),
        "initial_active_cash": 0.0,
    }


# ------------------------------------------------------------------ 日历 / run


def _contribution_dates(core_dates: Sequence[str]) -> list[str]:
    """核心已处理日历中每个自然月的第一行（首月 = 核心首处理日）。"""
    out: list[str] = []
    prev_month: str | None = None
    for day in core_dates:
        month = day[:7]
        if month != prev_month:
            out.append(day)
        prev_month = month
    return out


def _validate_against_core(
    plan_doc: Mapping[str, Any],
    active_cash: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    core: Mapping[str, Any],
) -> None:
    """家庭记录与核心账本日历/起点的交叉一致性（不一致 → ValueError，不含金额比例）。"""
    core_pid = core["portfolio_id"]
    if plan_doc["core_portfolio"] != core_pid:
        raise ValueError(
            f"household.json 的 core_portfolio={plan_doc['core_portfolio']!r} 与核心账本 "
            f"{core_pid!r} 不一致；家庭账本链接可能被改坏"
        )
    if plan_doc["start_date"] != core["start_date"]:
        raise ValueError(
            f"household.json 的 start_date={plan_doc['start_date']} 与核心账本 {core_pid} "
            f"的 start_date={core['start_date']} 不一致；请人工核对（不自动改写）"
        )
    dates = list(core["dates"])
    last = active_cash["last_run_date"]
    if last is not None and last not in dates:
        raise ValueError(
            f"active_cash.last_run_date={last} 不在核心账本 {core_pid} 已处理交易日中"
            "（核心账本可能被替换/修复过）；请人工核对，不自动重算"
        )
    expected = [
        day for day in _contribution_dates(dates) if last is not None and day <= last
    ]
    actual = [row["date"] for row in rows]
    if actual != expected:
        if len(actual) != len(expected):
            raise ValueError(
                f"contributions.csv 贡献记录 {len(actual)} 条与核心日历应有 {len(expected)} 条"
                f"（截至 {last or '尚未运行'}）不一致；请人工核对，不自动补齐"
            )
        diff = next(
            f"{a} != {e}" for a, e in zip(actual, expected) if a != e
        )
        raise ValueError(
            f"contributions.csv 的贡献日 {actual} 与核心日历（每月首个已处理交易日）"
            f"{expected} 不一致（首个差异 {diff}）；请人工核对"
        )


def _append_error_event(ledger_dir: Path, date_iso: str, exc: BaseException) -> None:
    """失败时向家庭 events.jsonl 追加恰好一条 ``error`` 事件；不改其它文件。"""
    event = {
        "date": date_iso,
        "type": "error",
        "stage": "run",
        "message": str(exc),
    }
    try:
        path = ledger_dir / EVENTS_JSONL
        old = path.read_text(encoding="utf-8") if path.is_file() else ""
        _atomic_write_text(
            path, _append_text(old, [_event_line(event, context="error")])
        )
    except Exception:
        # 记录失败本身不掩盖原始异常，也不重试（避免同一失败重复追加）。
        pass


def _run_result(
    *,
    noop: bool,
    hid: str,
    ledger_dir: Path,
    plan_doc: Mapping[str, Any],
    plan: Mapping[str, float],
    core: Mapping[str, Any],
    cash_doc: Mapping[str, Any],
    events: Sequence[Mapping[str, Any]],
    target: str,
    target_covered: bool,
    today_iso: str,
    from_date: str | None,
    new_dates: Sequence[str],
    new_contrib_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    unhandled = _unhandled_errors(events)
    total = plan["monthly_total"]
    return {
        "noop": noop,
        "household_id": hid,
        "household_dir": str(ledger_dir),
        "core_portfolio": plan_doc["core_portfolio"],
        "start_date": plan_doc["start_date"],
        "requested_date": today_iso,
        "target_date": target,
        "target_covered": bool(target_covered),
        "from_date": from_date,
        "to_date": cash_doc["last_run_date"],
        "last_run_date": cash_doc["last_run_date"],
        "processed_dates": list(new_dates),
        "trading_days": len(new_dates),
        "contributions": [dict(row) for row in new_contrib_rows],
        "contribution_count": len(new_contrib_rows),
        "monthly_total": total,
        "core_amount": plan["core_amount"],
        "active_amount": plan["active_amount"],
        "core_share": plan["core_share"],
        "active_share": plan["active_share"],
        "active_cash_balance": cash_doc["balance"],
        "cumulative_contributed": cash_doc["cumulative_contributed"],
        "core_last_run_date": core["last_run_date"],
        "core_unhandled_errors": len(core["unhandled_errors"]),
        "events_count": len(events),
        "unhandled_errors": len(unhandled),
    }


def _run_locked(
    ledger_dir: Path,
    hid: str,
    *,
    explicit: dt.date | None,
    today_iso: str,
    permanent_root: Any,
) -> dict[str, Any]:
    ledger = _load_ledger(ledger_dir, hid)
    plan_doc = ledger["plan_doc"]
    plan = ledger["plan"]
    cash_doc = ledger["active_cash"]
    rows = list(ledger["contributions"])

    core = _core_view(permanent_root, plan_doc["core_portfolio"])
    _validate_against_core(plan_doc, cash_doc, rows, core)

    plan_issues = _plan_issues(plan, rows)
    if plan_issues:
        raise ValueError(
            "贡献记录与月供计划不一致（需 95/5），拒绝继续："
            + plan_issues[0]["message"]
        )

    dates = list(core["dates"])
    if not dates:
        raise ValueError(
            f"核心账本 {core['portfolio_id']} 尚无已处理交易日（请先运行核心账本 "
            "run）；家庭账本不推进"
        )
    last = cash_doc["last_run_date"]
    if explicit is not None:
        target = _iso(explicit)
        if target not in dates:
            if target > dates[-1]:
                raise ValueError(
                    f"目标日期 {target} 尚未被核心账本 {core['portfolio_id']} 处理"
                    f"（核心最新已处理 {dates[-1]}）；请先运行核心账本 run"
                )
            raise ValueError(
                f"日期 {target} 不是核心账本 {core['portfolio_id']} 已处理的交易日"
                "（非交易日或早于核心起点）"
            )
        target_covered = True
    else:
        target = dates[-1]
        target_covered = target == today_iso
    if last is not None and target < last:
        raise ValueError(
            f"目标日期 {target} 早于家庭账本上次运行日 {last}；不能回退"
            "（如需重算请人工恢复备份，不自动回滚）"
        )

    if target == last:
        return _run_result(
            noop=True, hid=hid, ledger_dir=ledger_dir, plan_doc=plan_doc, plan=plan,
            core=core, cash_doc=cash_doc, events=ledger["events"], target=target,
            target_covered=target_covered, today_iso=today_iso, from_date=last,
            new_dates=[], new_contrib_rows=[],
        )

    if last is None:
        new_dates = [day for day in dates if day <= target]
    else:
        new_dates = [day for day in dates if last < day <= target]
    if last is not None and len(new_dates) > MAX_CATCH_UP_DAYS:
        raise ValueError(
            f"超过单次补跑上限 {MAX_CATCH_UP_DAYS} 个核心交易日（本次需补 "
            f"{len(new_dates)} 天：{new_dates[0]} ~ {new_dates[-1]}）；请分段运行"
        )

    first_days = set(_contribution_dates(dates))
    new_contrib_dates = [day for day in new_dates if day in first_days]
    new_contrib_rows = [
        {
            "date": day,
            "total": plan["monthly_total"],
            "core_amount": plan["core_amount"],
            "active_amount": plan["active_amount"],
        }
        for day in new_contrib_dates
    ]
    added_active = float(sum(row["active_amount"] for row in new_contrib_rows))
    new_balance = cash_doc["balance"] + added_active
    new_cumulative = cash_doc["cumulative_contributed"] + added_active
    new_cash_doc = {
        "schema": ACTIVE_CASH_SCHEMA,
        "household_id": hid,
        "balance": new_balance,
        "cumulative_contributed": new_cumulative,
        "last_run_date": target,
        "last_contribution_date": (
            new_contrib_dates[-1] if new_contrib_dates else cash_doc["last_contribution_date"]
        ),
    }
    new_rows = rows + new_contrib_rows
    run_event = {
        "date": target,
        "type": "run",
        "household_id": hid,
        "core_portfolio": core["portfolio_id"],
        "from_date": last,
        "to_date": target,
        "requested_date": today_iso,
        "target_covered": target_covered,
        "trading_days": len(new_dates),
        "dates": list(new_dates),
        "contribution_count": len(new_contrib_rows),
        "contributions": [dict(row) for row in new_contrib_rows],
        "active_cash_balance": new_balance,
        "cumulative_contributed": new_cumulative,
    }
    new_events = ledger["events"] + [run_event]

    # 先完成全部校验/序列化，再逐文件原子替换（contributions → active_cash → events）。
    contrib_text = _contributions_text(new_rows)
    cash_text = _strict_json_text(new_cash_doc, what="active_cash.json")
    events_text = _append_text(
        ledger["events_text"], [_event_line(run_event, context="run")]
    )
    _atomic_write_text(ledger_dir / CONTRIBUTIONS_CSV, contrib_text)
    _atomic_write_text(ledger_dir / ACTIVE_CASH_JSON, cash_text)
    _atomic_write_text(ledger_dir / EVENTS_JSONL, events_text)

    return _run_result(
        noop=False, hid=hid, ledger_dir=ledger_dir, plan_doc=plan_doc, plan=plan,
        core=core, cash_doc=new_cash_doc, events=new_events, target=target,
        target_covered=target_covered, today_iso=today_iso, from_date=last,
        new_dates=new_dates, new_contrib_rows=new_contrib_rows,
    )


def run_household(
    household_root: str | Path,
    household_id: str,
    *,
    date: Any = None,
    permanent_root: str | Path = PERMANENT_ROOT,
    today: Any = None,
) -> dict[str, Any]:
    """按核心 ``equity.csv`` 的已处理日历推进家庭账本并记入主动仓现金桶。

    - 目标日：显式 ``date`` 必须已在核心账本处理；省略 = 核心最新已处理日。
    - 首次运行：处理 ``[start_date, target]`` 的全部核心交易日（无 10 天上限）；
      之后：仅处理 ``(last_run_date, target]``，超过 10 个核心交易日报错且不推进。
    - 每月首个核心已处理交易日：主动现金桶 + ``active_amount``（默认 250），
      并追加 ``contributions.csv`` 一行（total=5000, core_amount=4750,
      active_amount=250）；核心 4750 已由核心账本自行记录，本模块不写核心。
    - 幂等：目标日 == ``last_run_date`` → no-op，不写任何文件。
    - 仅写家庭账本目录；不联网、不交易、不注入旧 paper 账本、不写核心账本。
    - 失败（核心/账本/日历/一致性）追加恰好一条 ``error`` 事件后原样抛出；
      锁冲突、参数错误、家庭账本不存在发生在写事件前（不追加 error）。
    """
    root = _require_root(household_root)
    hid = _validate_id(household_id, "household_id")
    explicit = _parse_date(date, "date") if date is not None else None
    today_iso = _today_iso(today)
    error_date = _iso(explicit) if explicit is not None else today_iso
    ledger_dir = root / hid
    if not ledger_dir.is_dir():
        raise ValueError(
            f"家庭账本不存在：{ledger_dir}（请先执行 init --id {hid}）"
        )
    lock_path = _acquire_lock(ledger_dir)
    try:
        try:
            return _run_locked(
                ledger_dir, hid, explicit=explicit, today_iso=today_iso,
                permanent_root=permanent_root,
            )
        except Exception as exc:
            _append_error_event(ledger_dir, error_date, exc)
            raise
    finally:
        _release_lock(lock_path)


# ------------------------------------------------------------------ status（只读）


_CONTRIBUTION_CHECK_KEYS: tuple[str, ...] = (
    "core_total_matches_household_core",
    "core_count_matches_household_count",
    "household_rows_match_plan",
    "household_split_is_95_5",
    "active_matches_core_at_95_5",
    "core_monthly_equals_plan",
    "active_cash_matches_household_active",
)


def _household_unhandled_message(count: int) -> str:
    return (
        f"家庭账本有 {count} 条未处理错误事件（家庭账本无 ack-error 子命令；"
        "请人工核对 events.jsonl）"
    )


def _contribution_audit(
    plan: Mapping[str, float],
    core: Mapping[str, Any],
    active_cash: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """月供 95/5 核对（核心 cashflows.csv vs 家庭记录 vs 主动现金桶），overview/status 共用。

    返回严格 JSON 可序列化 dict：``plan / household / core / checks / consistent / issues``。
    不一致只产生 warning 级 issue（不静默补齐）；``initial`` 现金流单列，不参与月供核对。
    """
    core_contribs = list(core.get("contributions") or [])
    core_initial = list(core.get("initial_cashflows") or [])
    core_count = len(core_contribs)
    core_total = float(sum(float(row["amount"]) for row in core_contribs))
    core_initial_total = float(sum(float(row["amount"]) for row in core_initial))
    hh_rows = list(rows)
    hh_count = len(hh_rows)
    hh_total = float(sum(float(row["total"]) for row in hh_rows))
    hh_core = float(sum(float(row["core_amount"]) for row in hh_rows))
    hh_active = float(sum(float(row["active_amount"]) for row in hh_rows))
    bucket_balance = float(active_cash["balance"])
    bucket_cumulative = float(active_cash["cumulative_contributed"])

    issues: list[dict[str, str]] = []
    plan_issues = _plan_issues(plan, hh_rows)
    for issue in plan_issues:
        issues.append({
            "code": issue["code"],
            "severity": issue["severity"],
            "message": issue["message"],
        })

    expected_active_from_core = core_total * (plan["active_share"] / plan["core_share"])
    checks = {
        "core_total_matches_household_core": _close(core_total, hh_core),
        "core_count_matches_household_count": core_count == hh_count,
        "household_rows_match_plan": not plan_issues,
        "household_split_is_95_5": (
            _close(hh_core, hh_total * plan["core_share"])
            and _close(hh_active, hh_total * plan["active_share"])
        ),
        "active_matches_core_at_95_5": _close(hh_active, expected_active_from_core),
        "core_monthly_equals_plan": all(
            _close(float(row["amount"]), plan["core_amount"]) for row in core_contribs
        ),
        "active_cash_matches_household_active": (
            _close(bucket_cumulative, hh_active) and _close(bucket_balance, hh_active)
        ),
    }
    if not checks["core_total_matches_household_core"]:
        issues.append({
            "code": "ratio_core_total_mismatch",
            "severity": "warning",
            "message": (
                f"核心累计月供 {_fmt_money(core_total)} 元与家庭记录核心月供 "
                f"{_fmt_money(hh_core)} 元不一致（差 {core_total - hh_core:+,.2f} 元）；"
                "请核对核心 cashflows.csv 与家庭 contributions.csv"
            ),
        })
    if not checks["core_count_matches_household_count"]:
        issues.append({
            "code": "ratio_core_count_mismatch",
            "severity": "warning",
            "message": (
                f"核心月供贡献次数 {core_count} 与家庭记录贡献次数 {hh_count} 不一致；"
                "请核对核心是否已领先（家庭尚未 run 补齐）或配置是否一致"
            ),
        })
    if not checks["household_split_is_95_5"]:
        issues.append({
            "code": "ratio_household_split_mismatch",
            "severity": "warning",
            "message": (
                f"家庭记录主动/核心拆分不是 95/5（计划核心占比 {_fmt_pct(plan['core_share'])}）："
                f"核心 {_fmt_money(hh_core)}、主动 {_fmt_money(hh_active)}、合计 "
                f"{_fmt_money(hh_total)}；不静默补齐，请人工核对"
            ),
        })
    if not checks["active_matches_core_at_95_5"]:
        issues.append({
            "code": "ratio_active_vs_core_mismatch",
            "severity": "warning",
            "message": (
                f"家庭记录主动入账 {_fmt_money(hh_active)} 元与核心累计月供 "
                f"{_fmt_money(core_total)} 元不满足 95/5（按计划应约 "
                f"{_fmt_money(expected_active_from_core)} 元）"
            ),
        })
    if not checks["core_monthly_equals_plan"]:
        issues.append({
            "code": "ratio_core_monthly_mismatch",
            "severity": "warning",
            "message": (
                f"核心每期月供与家庭计划核心月供 {_fmt_money(plan['core_amount'])} 元不一致"
                f"（核心实际合计 {_fmt_money(core_total)} 元，{core_count} 次）"
            ),
        })
    if not checks["active_cash_matches_household_active"]:
        issues.append({
            "code": "ratio_active_cash_mismatch",
            "severity": "warning",
            "message": (
                f"主动现金桶累计入账/余额（{_fmt_money(bucket_cumulative)}/"
                f"{_fmt_money(bucket_balance)}）与家庭记录主动金额 {_fmt_money(hh_active)} "
                "元不一致"
            ),
        })
    return {
        "plan": dict(plan),
        "household": {
            "count": hh_count,
            "total": hh_total,
            "core": hh_core,
            "active": hh_active,
            "first_date": hh_rows[0]["date"] if hh_rows else None,
            "last_date": hh_rows[-1]["date"] if hh_rows else None,
        },
        "core": {
            "count": core_count,
            "contribution_total": core_total,
            "initial_total": core_initial_total,
            "first_date": core_contribs[0]["date"] if core_contribs else None,
            "last_date": core_contribs[-1]["date"] if core_contribs else None,
        },
        "checks": checks,
        "consistent": bool(all(checks.values())),
        "issues": issues,
    }


def status_household(
    household_root: str | Path,
    household_id: str,
    *,
    permanent_root: str | Path = PERMANENT_ROOT,
) -> dict[str, Any]:
    """只读返回家庭账本状态：计划、主动现金桶、贡献记录、与核心的待补跑差异、错误。"""
    root = _require_root(household_root)
    hid = _validate_id(household_id, "household_id")
    ledger_dir = root / hid
    ledger = _load_ledger(ledger_dir, hid)
    plan_doc = ledger["plan_doc"]
    plan = ledger["plan"]
    cash_doc = ledger["active_cash"]
    rows = ledger["contributions"]
    core = _core_view(permanent_root, plan_doc["core_portfolio"])
    _validate_against_core(plan_doc, cash_doc, rows, core)

    dates = list(core["dates"])
    last = cash_doc["last_run_date"]
    pending_dates = [day for day in dates if last is None or day > last]
    first_days = set(_contribution_dates(dates))
    next_contrib = [day for day in pending_dates if day in first_days]
    up_to_date = not pending_dates
    unhandled = _unhandled_errors(ledger["events"])
    contrib_audit = _contribution_audit(plan, core, cash_doc, rows)

    # 与 overview 同一套 checks：核心↔家庭 95/5 不一致、计划不一致、核心未运行、
    # 核心/家庭未处理错误，全部显式进入 warnings（status 不能只显示 pending 而沉默）。
    issues: list[dict[str, str]] = [dict(issue) for issue in contrib_audit["issues"]]
    if core["last_run_date"] is None:
        issues.append({
            "code": "core_not_run",
            "severity": "warning",
            "message": (
                f"核心账本 {core['portfolio_id']} 尚无已处理交易日（尚无净值记录）；"
                "请先运行核心账本 run（当前按 state.cash 计为现金）"
            ),
        })
    if core["unhandled_errors"]:
        issues.append({
            "code": "core_unhandled_errors",
            "severity": "warning",
            "message": (
                f"核心账本 {core['portfolio_id']} 有 {len(core['unhandled_errors'])} 条未处理"
                "错误事件；请排查并执行核心 ack-error（status/overview 仍按核心已处理数据展示）"
            ),
        })
    if unhandled:
        issues.append({
            "code": "household_unhandled_errors",
            "severity": "warning",
            "message": _household_unhandled_message(len(unhandled)),
        })
    warnings = [issue["message"] for issue in issues if issue["severity"] == "warning"]

    return {
        "schema": STATUS_SCHEMA,
        "household_id": hid,
        "household_dir": str(ledger_dir),
        "household": plan_doc,
        "plan": plan,
        "active_cash": cash_doc,
        "contributions": {
            "count": len(rows),
            "total": float(sum(row["total"] for row in rows)),
            "core_amount": float(sum(row["core_amount"] for row in rows)),
            "active_amount": float(sum(row["active_amount"] for row in rows)),
            "first_date": rows[0]["date"] if rows else None,
            "last_date": rows[-1]["date"] if rows else None,
            "rows": [dict(row) for row in rows],
            "plan": contrib_audit["plan"],
            "household": contrib_audit["household"],
            "core": contrib_audit["core"],
            "checks": contrib_audit["checks"],
            "consistent": contrib_audit["consistent"],
        },
        "core": {
            "portfolio_id": core["portfolio_id"],
            "start_date": core["start_date"],
            "last_run_date": core["last_run_date"],
            "last_equity_date": core["last_equity_date"],
            "trading_days": core["trading_days"],
            "equity": core["equity"],
            "cash": core["cash"],
            "contribution_count": contrib_audit["core"]["count"],
            "contribution_total": contrib_audit["core"]["contribution_total"],
            "initial_total": contrib_audit["core"]["initial_total"],
            "unhandled_errors": len(core["unhandled_errors"]),
        },
        "pending": {
            "dates": pending_dates,
            "next_contribution_dates": next_contrib,
            "count": len(pending_dates),
            "up_to_date": up_to_date,
        },
        "up_to_date": up_to_date,
        "unhandled_errors": unhandled,
        "events_tail": ledger["events"][-_EVENT_TAIL:],
        "issues": issues,
        "warnings": warnings,
        "note": None if rows else "尚无贡献记录",
    }


# ------------------------------------------------------------------ overview（只读合并总览）


def build_overview(
    household_doc: Mapping[str, Any],
    core: Mapping[str, Any],
    active_cash: Mapping[str, Any],
    contributions: Sequence[Mapping[str, Any]],
    books: Sequence[Mapping[str, Any]],
    *,
    household_unhandled_errors: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """纯合并逻辑：输入家庭计划、核心快照、主动现金桶、贡献记录、主动账本视图。

    ``core`` 为 ``_core_view`` 同构 dict；``books`` 为 ``_read_book_view`` 同构列表。
    ``household_unhandled_errors`` 为家庭账本未处理 ``error`` 事件（``overview_household``
    传入；默认空，纯函数调用方可不传）。月供 95/5 核对与 ``status_household`` 共用
    ``_contribution_audit``，不一致只告警、不静默补齐。
    返回严格 JSON 可序列化的总览 dict（不读写任何文件）。核心快照分项不自洽时
    抛 ``ValueError``（账本损坏）；主动账本缺失/重复/出错只记 warning 并按 0 计入。
    """
    plan = household_doc["plan"]
    core_pid = core["portfolio_id"]
    band_low = float(core["band_low"])
    band_high = float(core["band_high"])
    overall_targets = {cls: float(core["overall_targets"][cls]) for cls in _CLASSES}

    issues: list[dict[str, str]] = []
    warnings: list[str] = []
    notes: list[str] = []

    def add_issue(code: str, severity: str, message: str) -> None:
        issues.append({"code": code, "severity": severity, "message": message})
        if severity == "warning":
            warnings.append(message)
        else:
            notes.append(message)

    # ---- 核心分项自洽（真实账本已由 permanent 校验；合成/损坏输入在此拒绝）
    core_stock = float(core["stock_value"])
    core_bond = float(core["bond_value"])
    core_gold = float(core["gold_value"])
    core_cash = float(core["cash"])
    core_equity = float(core["equity"])
    if not _close(core_stock + core_bond + core_gold + core_cash, core_equity):
        raise ValueError(
            f"核心账本 {core_pid} 分项之和与权益不一致："
            f"{core_stock}+{core_bond}+{core_gold}+{core_cash} != {core_equity}"
        )
    stock_by_code = {str(k): float(v) for k, v in core.get("stock_by_code", {}).items()}
    if not _close(sum(stock_by_code.values()), core_stock):
        raise ValueError(
            f"核心账本 {core_pid} 股票持仓市值合计 {sum(stock_by_code.values())!r} 与 "
            f"stock_value {core_stock!r} 不一致"
        )

    # ---- 主动账本：仅 status == "ok" 计入股票/现金；其余按 0 并告警
    normalized_books: list[dict[str, Any]] = []
    book_stock = 0.0
    book_cash = 0.0
    for raw in books:
        view: dict[str, Any] = {
            "book_id": raw.get("book_id"),
            "status": raw.get("status", "error"),
            "dir_status": raw.get("dir_status"),
            "date": raw.get("date"),
            "cash": 0.0,
            "stock_value": 0.0,
            "equity": 0.0,
            "shares": int(raw.get("shares", 0) or 0),
            "promoted_at": raw.get("promoted_at"),
            "frozen": bool(raw.get("frozen", False)),
            "risk_level": raw.get("risk_level"),
            "risk_enabled": bool(raw.get("risk_enabled", False)),
            "note": raw.get("note"),
            "message": raw.get("message"),
        }
        if view["status"] == "ok":
            cash = float(raw.get("cash", 0.0))
            stock_value = float(raw.get("stock_value", 0.0))
            if cash < 0.0 or stock_value < 0.0:
                raise ValueError(
                    f"主动账本 {view['book_id']!r} 的现金/市值不能为负："
                    f"cash={cash!r}, stock_value={stock_value!r}"
                )
            view["cash"] = cash
            view["stock_value"] = stock_value
            view["equity"] = cash + stock_value
            book_cash += cash
            book_stock += stock_value
        normalized_books.append(view)

    # ---- 合并口径：整体 5% 主动 + 95% 核心；目标 25/25/25/25
    bucket_balance = float(active_cash["balance"])
    bucket_cumulative = float(active_cash["cumulative_contributed"])
    active_equity = bucket_balance + book_stock + book_cash
    total = core_equity + active_equity
    amounts = {
        "stock": core_stock + book_stock,
        "bond": core_bond,
        "gold": core_gold,
        "cash": core_cash + bucket_balance + book_cash,
    }
    if not _close(sum(amounts.values()), total):
        raise ValueError(
            f"合并权益分项之和 {sum(amounts.values())!r} 与账户权益 {total!r} 不一致"
        )
    weights = {
        cls: (amounts[cls] / total if total > 0.0 else 0.0) for cls in _CLASSES
    }

    alerts: list[dict[str, Any]] = []
    if total > 0.0:
        for cls in _CLASSES:
            weight = weights[cls]
            if weight < band_low:
                alerts.append({
                    "asset_class": cls,
                    "label": _CLASS_LABELS[cls],
                    "kind": "below_min",
                    "weight": weight,
                    "threshold": band_low,
                    "message": (
                        f"{_CLASS_LABELS[cls]} {_fmt_pct(weight)} 低于 "
                        f"{_fmt_pct(band_low)} 下限（15%–35% 告警）"
                    ),
                })
            elif weight > band_high:
                alerts.append({
                    "asset_class": cls,
                    "label": _CLASS_LABELS[cls],
                    "kind": "above_max",
                    "weight": weight,
                    "threshold": band_high,
                    "message": (
                        f"{_CLASS_LABELS[cls]} {_fmt_pct(weight)} 高于 "
                        f"{_fmt_pct(band_high)} 上限（15%–35% 告警）"
                    ),
                })
    within_band = bool(total > 0.0 and not alerts)
    outside = bool(alerts)

    as_of = core.get("last_run_date")

    # ---- 主动账本问题与提示
    for view in normalized_books:
        bid = view["book_id"]
        status = view["status"]
        if status == "missing":
            add_issue(
                "active_book_missing", "warning",
                f"登记的主动账本 {bid!r} 未找到（按 0 计入）；若尚未建账，请先 "
                "bubble.paper init",
            )
        elif status == "ambiguous":
            add_issue(
                "active_book_ambiguous", "warning",
                f"登记的主动账本 {bid!r} 在多个状态目录重复存在（按 0 计入，请人工"
                f"清理）：{view['message'] or ''}",
            )
        elif status != "ok":
            add_issue(
                "active_book_error", "warning",
                f"主动账本 {bid!r} 读取失败（按 0 计入）：{view['message'] or '未知错误'}",
            )
        else:
            if view["frozen"]:
                add_issue(
                    "active_book_frozen", "warning",
                    f"主动账本 {bid!r} 为已冻结归档快照（promoted_at="
                    f"{view['promoted_at']}）；按最后状态计入，请确认无活跃副本",
                )
            if view["date"] is None:
                add_issue(
                    "active_book_not_run", "info",
                    f"主动账本 {bid!r} 尚未运行（无净值记录）；按 state.cash "
                    f"{_fmt_money(view['cash'])} 元计入现金",
                )
            elif as_of is not None and view["date"] < as_of:
                add_issue(
                    "active_book_stale", "warning",
                    f"主动账本 {bid!r} 最新净值日 {view['date']} 早于核心 {as_of}；"
                    "按最后市值计入",
                )
            view["weight_of_total"] = (view["equity"] / total if total > 0.0 else 0.0)
    for view in normalized_books:
        view.setdefault("weight_of_total", 0.0)

    # ---- 核心 / 总权益问题
    if core.get("last_run_date") is None:
        add_issue(
            "core_not_run", "warning",
            f"核心账本 {core_pid} 尚无已处理交易日（尚无净值记录）；请先运行核心"
            "账本 run（当前按 state.cash 计为现金）",
        )
    core_unhandled = list(core.get("unhandled_errors") or [])
    if core_unhandled:
        add_issue(
            "core_unhandled_errors", "warning",
            f"核心账本 {core_pid} 有 {len(core_unhandled)} 条未处理错误事件；总览按核心"
            "已处理数据展示，请排查并执行核心 ack-error",
        )
    household_unhandled = list(household_unhandled_errors)
    if household_unhandled:
        add_issue(
            "household_unhandled_errors", "warning",
            _household_unhandled_message(len(household_unhandled)),
        )
    if total <= 0.0:
        add_issue(
            "no_capital", "warning",
            "总权益为 0，无法计算合并权重；请先运行核心账本并记录月供",
        )

    # ---- 月供 95/5 核对：与 status_household 共用同一套 checks/告警
    contrib_audit = _contribution_audit(plan, core, active_cash, contributions)
    for issue in contrib_audit["issues"]:
        add_issue(issue["code"], issue["severity"], issue["message"])

    # ---- 说明（非错误）
    notes.extend([
        "主口径 = 5% 主动 + 95% 永久核心；核心内部归一化权重（总口径 ÷ core_share）"
        "仅在核心明细中展示，不作为家庭口径。",
        "总览只读：不产生交易、不跨账户调拨；15%–35% 越界只告警，不自动买卖。",
        "主动现金桶与主动账本现金均按现金计入；V0.1 不自动把月供划入 paper 账本，"
        "也不跟踪/扣减从现金桶手动划入主动账本的资金（如已手动划入，请人工核对"
        "避免重复计入）。",
    ])
    if bucket_balance > 0.0:
        notes.append(
            f"主动仓现金桶（尚未部署，计入现金）：{_fmt_money(bucket_balance)} 元"
            f"（占总权益 {_fmt_pct(bucket_balance / total if total > 0.0 else 0.0)}）；"
            "未投入主动账本，不自动买入。"
        )

    cash_bucket_out = {
        "balance": bucket_balance,
        "cumulative_contributed": bucket_cumulative,
        "last_run_date": active_cash.get("last_run_date"),
        "last_contribution_date": active_cash.get("last_contribution_date"),
        "uninvested": bucket_balance,
        "weight_of_total": (bucket_balance / total if total > 0.0 else 0.0),
    }
    return {
        "schema": OVERVIEW_SCHEMA,
        "household_id": household_doc["household_id"],
        "as_of": as_of,
        "primary_view": "overall_5_active_95_core",
        "targets": {
            "overall": overall_targets,
            "band": {"low": band_low, "high": band_high},
            "accounts": {
                "core_share": plan["core_share"],
                "active_share": plan["active_share"],
            },
        },
        "overall": {
            "actual": weights,
            "actual_amounts": amounts,
            "targets": overall_targets,
            "deviation": {cls: weights[cls] - overall_targets[cls] for cls in _CLASSES},
            "alerts": alerts,
            "within_band": within_band,
            "outside": outside,
            "total_equity": total,
            "active_cash_uninvested": bucket_balance,
            "active_cash_uninvested_weight": (
                bucket_balance / total if total > 0.0 else 0.0
            ),
        },
        "accounts": {
            "core": {
                "equity": core_equity,
                "share": core_equity / total if total > 0.0 else 0.0,
                "target_share": plan["core_share"],
            },
            "active": {
                "equity": active_equity,
                "share": active_equity / total if total > 0.0 else 0.0,
                "target_share": plan["active_share"],
                "cash_bucket": bucket_balance,
                "books_equity": book_stock + book_cash,
                "book_stock_value": book_stock,
                "book_cash": book_cash,
                "cash_total": bucket_balance + book_cash,
            },
            "total": {"equity": total},
        },
        "core": {
            "portfolio_id": core_pid,
            "start_date": core["start_date"],
            "last_run_date": as_of,
            "last_equity_date": core.get("last_equity_date"),
            "trading_days": int(core.get("trading_days", 0)),
            "equity": core_equity,
            "cash": core_cash,
            "stock_value": core_stock,
            "bond_value": core_bond,
            "gold_value": core_gold,
            "stock_by_code": stock_by_code,
            "holdings": [dict(item) for item in core.get("holdings", [])],
            "internal_weights": (
                {cls: float(core["internal_weights"][cls]) for cls in _CLASSES}
                if core.get("internal_weights") is not None
                else None
            ),
            "internal_targets": {
                cls: float(core["internal_targets"][cls]) for cls in _CLASSES
            },
            "unhandled_errors": len(core_unhandled),
            "config": {
                "core_share": plan["core_share"],
                "active_share": plan["active_share"],
                "monthly_total": plan["monthly_total"],
                "monthly_core": plan["core_amount"],
                "band_low": band_low,
                "band_high": band_high,
                "initial_capital": float(core.get("initial_capital", 0.0)),
                "overall_targets": overall_targets,
            },
        },
        "active": {
            "cash_bucket": cash_bucket_out,
            "books": normalized_books,
            "book_stock_value": book_stock,
            "book_cash": book_cash,
            "books_equity": book_stock + book_cash,
            "cash_total": bucket_balance + book_cash,
            "uninvested_cash": bucket_balance,
            "uninvested_weight": (
                bucket_balance / total if total > 0.0 else 0.0
            ),
            "equity": active_equity,
        },
        "contributions": {
            "plan": contrib_audit["plan"],
            "household": contrib_audit["household"],
            "core": contrib_audit["core"],
            "checks": contrib_audit["checks"],
            "consistent": contrib_audit["consistent"],
        },
        "household_unhandled_errors": len(household_unhandled),
        "core_unhandled_errors": len(core_unhandled),
        "issues": issues,
        "warnings": warnings,
        "notes": notes,
    }


def overview_household(
    household_root: str | Path,
    household_id: str,
    *,
    permanent_root: str | Path = PERMANENT_ROOT,
    paper_root: str | Path = PAPER_ROOT,
) -> dict[str, Any]:
    """只读合并总览（exe 首页数据源）：核心 95% + 主动现金桶 + 已登记主动 paper 账本。

    不写任何文件、不加锁、不联网、不交易。返回严格 JSON 可序列化的 dict。
    """
    root = _require_root(household_root)
    hid = _validate_id(household_id, "household_id")
    ledger_dir = root / hid
    ledger = _load_ledger(ledger_dir, hid)
    plan_doc = ledger["plan_doc"]
    core = _core_view(permanent_root, plan_doc["core_portfolio"])
    _validate_against_core(plan_doc, ledger["active_cash"], ledger["contributions"], core)
    books = [_read_book_view(paper_root, bid) for bid in plan_doc["active_books"]]
    return build_overview(
        plan_doc,
        core,
        ledger["active_cash"],
        ledger["contributions"],
        books,
        household_unhandled_errors=_unhandled_errors(ledger["events"]),
    )


# ------------------------------------------------------------------ CLI 输出


def _print_init_summary(result: Mapping[str, Any]) -> None:
    plan = result["plan"]
    print(f"家庭账本已创建：{result['household_id']}")
    print(f"账本目录：{result['household_dir']}")
    print(
        f"核心账本：{result['core_portfolio']}（起点 {result['start_date']}；已处理 "
        f"{result['core_trading_days']} 个交易日；最新已处理 "
        f"{result['core_last_run_date'] or '无'}）"
    )
    print(
        f"月供计划：总额 {_fmt_money(plan['monthly_total'])} 元 → 核心 "
        f"{_fmt_money(plan['core_amount'])}（{_fmt_pct(plan['core_share'])}）+ 主动现金桶 "
        f"{_fmt_money(plan['active_amount'])}（{_fmt_pct(plan['active_share'])}）"
    )
    print("主动仓现金桶：0.00 元（尚未部署；不自动注入旧 paper 账本）")
    books = result["active_books"]
    print("关联主动账本：" + ("、".join(books) if books else "无"))
    if result.get("core_unhandled_errors"):
        print(
            f"提示：核心账本仍有 {result['core_unhandled_errors']} 条未处理错误事件（见核心 status）"
        )
    print(
        f"下一步：先运行核心账本 run，再执行 python -m bubble.household run --id "
        f"{result['household_id']}"
    )


def _print_run_summary(household_id: str, result: Mapping[str, Any]) -> None:
    if result.get("noop"):
        print(
            f"家庭账本 {household_id} 已运行至 {result.get('last_run_date') or '无'}，无操作"
        )
        if result.get("core_unhandled_errors"):
            print(
                f"提示：核心账本仍有 {result['core_unhandled_errors']} 条未处理错误事件"
                "（请在核心 ack-error）"
            )
        return
    contrib = result["contributions"]
    print(
        f"家庭账本 {household_id} 运行完成：{result['from_date'] or '首跑'} -> "
        f"{result['to_date']}（本次处理 {result['trading_days']} 个核心交易日；累计至 "
        f"{result['to_date']}）"
    )
    if contrib:
        print(
            f"本次月供入账 {result['contribution_count']} 笔：合计 "
            f"{_fmt_money(sum(c['total'] for c in contrib))} 元（核心 "
            f"{_fmt_money(sum(c['core_amount'] for c in contrib))} / 主动现金桶 "
            f"{_fmt_money(sum(c['active_amount'] for c in contrib))} 元）"
        )
        print("贡献日：" + "、".join(c["date"] for c in contrib))
    else:
        print("本次无月供入账（区间内没有每月首个核心交易日）")
    print(
        f"月供计划：总额 {_fmt_money(result['monthly_total'])} 元 → 核心 "
        f"{_fmt_money(result['core_amount'])}（{_fmt_pct(result['core_share'])}）+ "
        f"主动 {_fmt_money(result['active_amount'])} 元（{_fmt_pct(result['active_share'])}）"
    )
    print(
        f"主动现金桶余额：{_fmt_money(result['active_cash_balance'])} 元（累计主动入账 "
        f"{_fmt_money(result['cumulative_contributed'])} 元；仅记账，不自动买入/不注入"
        "旧 paper 账本）"
    )
    print(f"核心账本最新已处理：{result['core_last_run_date'] or '无'}")
    if result.get("unhandled_errors"):
        print(
            f"提示：家庭账本有 {result['unhandled_errors']} 条未处理错误事件（无 ack-error "
            "子命令；请人工核对 events.jsonl）"
        )
    if result.get("core_unhandled_errors"):
        print(
            f"提示：核心账本有 {result['core_unhandled_errors']} 条未处理错误事件"
            "（请在核心 ack-error）"
        )


def _print_status(info: Mapping[str, Any]) -> None:
    plan = info["plan"]
    cash = info["active_cash"]
    contrib = info["contributions"]
    core = info["core"]
    print(
        f"家庭账本 {info['household_id']}：核心账本 "
        f"{info['household']['core_portfolio']}；起点 {info['household']['start_date']}；"
        f"家庭上次运行 {cash['last_run_date'] or '无'}；核心最新已处理 "
        f"{core['last_run_date'] or '无'}"
    )
    print(
        f"月供计划：总额 {_fmt_money(plan['monthly_total'])} 元 → 核心 "
        f"{_fmt_money(plan['core_amount'])}（{_fmt_pct(plan['core_share'])}）+ 主动现金桶 "
        f"{_fmt_money(plan['active_amount'])}（{_fmt_pct(plan['active_share'])}）"
    )
    print(
        f"主动现金桶：余额 {_fmt_money(cash['balance'])} 元（累计主动入账 "
        f"{_fmt_money(cash['cumulative_contributed'])} 元；最近入账 "
        f"{cash['last_contribution_date'] or '无'}；尚未部署，不自动注入旧 paper 账本）"
    )
    print(
        f"贡献记录：{contrib['count']} 笔；合计 {_fmt_money(contrib['total'])} 元（核心 "
        f"{_fmt_money(contrib['core_amount'])} / 主动 {_fmt_money(contrib['active_amount'])}"
        f"）；首笔 {contrib['first_date'] or '无'}；末笔 {contrib['last_date'] or '无'}"
    )
    print(
        f"核心月供记录（cashflows.csv）：{core['contribution_count']} 笔；合计 "
        f"{_fmt_money(core['contribution_total'])} 元（核心层初始资金 "
        f"{_fmt_money(core['initial_total'])} 元，单列、不参与 95/5 月供核对）"
    )
    verdict = "一致" if contrib["consistent"] else "不一致（见警告）"
    print(
        f"月供 95/5 核对：核心累计月供 {_fmt_money(core['contribution_total'])}（"
        f"{core['contribution_count']} 次）/ 家庭记录核心 {_fmt_money(contrib['core_amount'])}"
        f" + 主动 {_fmt_money(contrib['active_amount'])}（{contrib['count']} 次）；{verdict}"
    )
    books = info["household"]["active_books"]
    print("关联主动账本：" + ("、".join(books) if books else "无"))
    print(
        f"核心账本：{core['portfolio_id']}；最新权益 {_fmt_money(core['equity'])} 元"
        f"（{core['last_equity_date'] or '尚无净值记录'}）；未处理错误 "
        f"{core['unhandled_errors']} 条"
    )
    pending = info["pending"]
    if pending["up_to_date"]:
        print("补跑状态：已追上核心（待处理核心交易日 0 个）")
    else:
        print(
            f"补跑状态：待补 {pending['count']} 个核心交易日（{pending['dates'][0]} ~ "
            f"{pending['dates'][-1]}）；其中将入账月供 "
            f"{len(pending['next_contribution_dates'])} 次："
            + ("、".join(pending["next_contribution_dates"]) or "无")
        )
        print("提示：单次补跑上限 10 个核心交易日；超过请分段运行")
    unhandled = info["unhandled_errors"]
    if unhandled:
        print(
            f"未处理错误事件：{len(unhandled)} 条（家庭账本无 ack-error 子命令；"
            "请人工核对 events.jsonl）"
        )
        for event in unhandled[-5:]:
            print(f"  - {event.get('date', '?')}：{event.get('message', '')}")
    else:
        print("未处理错误事件：无")
    for warning in info["warnings"]:
        print(f"警告：{warning}")


def _print_overview(ov: Mapping[str, Any]) -> None:
    targets = ov["targets"]
    overall = ov["overall"]
    target = targets["overall"]
    actual = overall["actual"]
    amounts = overall["actual_amounts"]
    accounts = ov["accounts"]
    print(
        f"家庭总览 {ov['household_id']}（只读；主口径：5% 主动 + 95% 永久核心）｜截至 "
        f"{ov['as_of'] or '尚无核心净值记录'}"
    )
    print(
        f"整体目标：股票 {_fmt_pct(target['stock'])} / 债券 {_fmt_pct(target['bond'])} / "
        f"黄金 {_fmt_pct(target['gold'])} / 现金 {_fmt_pct(target['cash'])}；边界 "
        f"{_fmt_pct(targets['band']['low'], 0)}–{_fmt_pct(targets['band']['high'], 0)}"
    )
    print(
        f"整体实际：股票 {_fmt_pct(actual['stock'])}（{_fmt_money(amounts['stock'])}）/ "
        f"债券 {_fmt_pct(actual['bond'])}（{_fmt_money(amounts['bond'])}）/ "
        f"黄金 {_fmt_pct(actual['gold'])}（{_fmt_money(amounts['gold'])}）/ "
        f"现金 {_fmt_pct(actual['cash'])}（{_fmt_money(amounts['cash'])}）"
    )
    print(
        f"总权益：{_fmt_money(overall['total_equity'])} 元；账户拆分：永久核心 "
        f"{_fmt_money(accounts['core']['equity'])}（{_fmt_pct(accounts['core']['share'])}）"
        f" + 主动仓 {_fmt_money(accounts['active']['equity'])}（"
        f"{_fmt_pct(accounts['active']['share'])}）"
    )
    active = ov["active"]
    print(
        f"主动仓：主动现金桶（尚未部署，计入现金）"
        f"{_fmt_money(active['cash_bucket']['balance'])} 元（占总权益 "
        f"{_fmt_pct(overall['active_cash_uninvested_weight'])}）；主动账本 "
        f"{len(active['books'])} 个（股票市值 {_fmt_money(active['book_stock_value'])} / "
        f"现金 {_fmt_money(active['book_cash'])}）"
    )
    for book in active["books"]:
        if book["status"] == "ok":
            print(
                f"  - 主动账本 {book['book_id']}：{book['date'] or '尚未运行'}；股票市值 "
                f"{_fmt_money(book['stock_value'])} + 现金 {_fmt_money(book['cash'])} = "
                f"权益 {_fmt_money(book['equity'])}（占总权益 "
                f"{_fmt_pct(book['weight_of_total'])}）"
            )
        else:
            print(
                f"  - 主动账本 {book['book_id']}：{book['status']}（按 0 计入，见警告）"
            )
    if overall["alerts"]:
        print("15%–35% 告警：越界")
        for alert in overall["alerts"]:
            print(f"  - 告警：{alert['message']}")
    elif overall["total_equity"] > 0.0:
        print("15%–35% 告警：无越界（四类均在 15%–35% 内）")
    else:
        print("15%–35% 告警：无法判断（总权益为 0）")
    contrib = ov["contributions"]
    verdict = "一致" if contrib["consistent"] else "不一致（见警告）"
    print(
        f"月供 95/5 核对：核心累计月供 {_fmt_money(contrib['core']['contribution_total'])} "
        f"（{contrib['core']['count']} 次）/ 家庭记录核心 "
        f"{_fmt_money(contrib['household']['core'])} + 主动 "
        f"{_fmt_money(contrib['household']['active'])}（{contrib['household']['count']} 次）；"
        f"{verdict}"
    )
    core = ov["core"]
    internal = core["internal_weights"]
    internal_targets = core["internal_targets"]
    if internal is None or core["last_equity_date"] is None:
        print("核心内部归一化权重（仅明细，非家庭口径）：尚无净值记录")
    else:
        print(
            "核心内部归一化权重（仅明细，非家庭口径）："
            f"股票 {_fmt_pct(internal['stock'])}/目标 {_fmt_pct(internal_targets['stock'])}；"
            f"债券 {_fmt_pct(internal['bond'])}/目标 {_fmt_pct(internal_targets['bond'])}；"
            f"黄金 {_fmt_pct(internal['gold'])}/目标 {_fmt_pct(internal_targets['gold'])}；"
            f"现金 {_fmt_pct(internal['cash'])}/目标 {_fmt_pct(internal_targets['cash'])}"
        )
    for warning in ov["warnings"]:
        print(f"警告：{warning}")
    for note in ov["notes"]:
        print(f"提示：{note}")


# ------------------------------------------------------------------ CLI


def _add_common_arguments(parser: argparse.ArgumentParser, *, paper_root: bool = False) -> None:
    parser.add_argument(
        "--household-root",
        default=str(HOUSEHOLD_ROOT),
        help=f"家庭账本根目录，默认 {HOUSEHOLD_ROOT}",
    )
    parser.add_argument(
        "--permanent-root",
        default=str(PERMANENT_ROOT),
        help=f"永久组合核心账本根目录，默认 {PERMANENT_ROOT}",
    )
    if paper_root:
        parser.add_argument(
            "--paper-root",
            default=str(PAPER_ROOT),
            help=f"主动 paper 账本根目录，默认 {PAPER_ROOT}",
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bubble.household",
        description=(
            "家庭 95/5 月供与独立主动仓现金桶：init 建账 / run 记入月供 / status 状态 / "
            "overview 只读合并总览（主口径 5% 主动 + 95% 永久核心，目标 25/25/25/25）"
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser(
        "init", help="创建家庭账本（要求核心永久账本存在且一致；主动现金桶初始 0）"
    )
    p_init.add_argument("--id", required=True, help="家庭账本 ID（字母/数字开头，1~64 字符）")
    p_init.add_argument("--core-portfolio", required=True, help="已存在的永久组合核心账本 ID")
    p_init.add_argument(
        "--start-date", required=True,
        help="家庭账本起点（YYYYMMDD/YYYY-MM-DD；必须等于核心账本 start_date）",
    )
    p_init.add_argument(
        "--monthly-total", type=float, default=None,
        help="月供总额（默认沿用核心配置 5000；显式传入必须与核心配置一致）",
    )
    p_init.add_argument(
        "--core-share", type=float, default=None,
        help="核心占比（默认沿用核心配置 0.95；显式传入必须与核心配置一致）",
    )
    p_init.add_argument(
        "--active-book", action="append", default=None, metavar="BOOK_ID",
        help="登记一个主动 paper 账本 ID（可重复；只校验 id，不要求当前已存在）",
    )
    p_init.add_argument("--today", default=None, help="建账日期（默认本机今天；测试用）")
    _add_common_arguments(p_init, paper_root=True)

    p_run = sub.add_parser(
        "run", help="按核心已处理交易日推进家庭账本并记入主动现金桶（幂等；补跑≤10 天）"
    )
    p_run.add_argument("--id", required=True, help="家庭账本 ID")
    p_run.add_argument(
        "--date", default=None,
        help="显式目标交易日（YYYYMMDD/YYYY-MM-DD，必须已被核心账本处理）；省略=核心最新已处理日",
    )
    p_run.add_argument("--today", default=None, help="请求日（默认本机今天；测试/回放用）")
    _add_common_arguments(p_run)

    p_status = sub.add_parser("status", help="只读查看家庭计划、主动现金桶、待补跑与错误")
    p_status.add_argument("--id", required=True, help="家庭账本 ID")
    _add_common_arguments(p_status)

    p_overview = sub.add_parser(
        "overview",
        help="只读合并总览：5%% 主动 + 95%% 核心、整体目标 25/25/25/25、15%%–35%% 告警",
    )
    p_overview.add_argument("--id", required=True, help="家庭账本 ID")
    _add_common_arguments(p_overview, paper_root=True)
    return parser


def run(argv: Sequence[str] | None = None) -> int:
    """CLI 入口：成功返回 0；参数/数据/账本错误打印 ``错误：...`` 到 stderr 返回 2。"""
    args = build_parser().parse_args(argv)
    try:
        if args.command == "init":
            result = init_household(
                Path(args.household_root),
                args.id,
                core_portfolio=args.core_portfolio,
                start_date=args.start_date,
                monthly_total=args.monthly_total,
                core_share=args.core_share,
                active_books=args.active_book or [],
                permanent_root=Path(args.permanent_root),
                today=args.today,
            )
            _print_init_summary(result)
            return 0

        if args.command == "run":
            result = run_household(
                Path(args.household_root),
                args.id,
                date=args.date,
                permanent_root=Path(args.permanent_root),
                today=args.today,
            )
            _print_run_summary(args.id, result)
            return 0

        if args.command == "status":
            info = status_household(
                Path(args.household_root),
                args.id,
                permanent_root=Path(args.permanent_root),
            )
            _print_status(info)
            return 0

        if args.command == "overview":
            ov = overview_household(
                Path(args.household_root),
                args.id,
                permanent_root=Path(args.permanent_root),
                paper_root=Path(args.paper_root),
            )
            _print_overview(ov)
            return 0

        raise ValueError(f"未知子命令：{args.command}")  # pragma: no cover
    except (ValueError, OSError, TypeError, KeyError, csv.Error) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


def main(argv: Sequence[str] | None = None) -> int:
    return run(argv)


__all__ = [
    "PROJECT_ROOT",
    "HOUSEHOLD_ROOT",
    "PERMANENT_ROOT",
    "PAPER_ROOT",
    "HOUSEHOLD_JSON",
    "ACTIVE_CASH_JSON",
    "CONTRIBUTIONS_CSV",
    "EVENTS_JSONL",
    "LOCK_FILE",
    "LEDGER_FILES",
    "CONTRIBUTION_COLUMNS",
    "HOUSEHOLD_SCHEMA",
    "ACTIVE_CASH_SCHEMA",
    "STATUS_SCHEMA",
    "OVERVIEW_SCHEMA",
    "MAX_CATCH_UP_DAYS",
    "DEFAULT_MONTHLY_TOTAL",
    "DEFAULT_CORE_SHARE",
    "init_household",
    "run_household",
    "status_household",
    "overview_household",
    "build_overview",
    "build_parser",
    "run",
    "main",
]


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
