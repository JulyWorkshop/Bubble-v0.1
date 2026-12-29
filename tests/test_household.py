"""Task 5 测试：家庭 95/5 月供、独立主动仓现金桶与只读总览（全部离线 tmp_path）。

覆盖：
- ``init``：文件/计划 schema、核心账本存在/一致性/起点/配置校验、ID 校验、零主动现金；
- ``run``：4750/250 精确拆分、每月首个核心交易日入账、幂等（字节不变）、首跑、
  10 个核心交易日补跑上限、月边界、显式错误 + 单条 error 事件 + 不推进、锁；
- ``overview``：主口径整体 25/25/25/25、账户拆分、主动现金桶计入现金、主动账本
  （股票=最后市值、现金=state.cash、未运行/缺失/重复/落后）、15%–35% 严格边界、
  核心/家庭月供 95/5 核对告警（与 status 共用同一套 checks）、只读（逐字节不变）；
- ``status``：只读、待补跑、核心↔家庭 95/5 不一致告警（核心领先未补齐 / 补齐后清除）、
  核心尚未首跑 ``core_not_run``、核心/家庭未处理错误（与 overview 同 code/message）；
- 纯函数 ``build_overview``：精确权重/目标/告警/比例核对；
- CLI ``init/run/status/overview`` 与错误返回码。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pandas as pd
import pytest

from bubble import household, paper, permanent

CORE_ID = "P1"
HH_ID = "H1"
BASES = {"510880": 1.0, "510300": 4.0, "511010": 10.0, "518880": 5.0}
ALL_DATES = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2025-01-02", "2025-03-31")]
APR_DATES = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2025-01-02", "2025-04-30")]
FIRST_DAYS_Q1 = ["2025-01-02", "2025-02-03", "2025-03-03"]
FIRST_DAYS_Q1_APR = FIRST_DAYS_Q1 + ["2025-04-01"]


# --------------------------------------------------------------------------- 数据/账本夹具


def _index_frame(dates, *, level=3000.0):
    return pd.DataFrame({
        "date": pd.to_datetime(list(dates)),
        "open": level,
        "high": level * 1.01,
        "low": level * 0.99,
        "close": level,
        "volume": 1_000_000_000.0,
        "prev_close": level,
        "source": "baostock",
        "snapshot_date": pd.Timestamp("2026-12-21"),
        "adjust_available": True,
        "is_st": False,
    })


def _etf_frame(dates, *, base=1.0, drift=0.001, volume=100_000.0, tradestatus=1):
    rows = []
    prev_close = base
    for i, day in enumerate(dates):
        open_price = base * (1.0 + drift) ** i
        close_price = open_price * 1.0005
        rows.append({
            "date": pd.Timestamp(day),
            "open": open_price,
            "high": max(open_price, close_price) * 1.001,
            "low": min(open_price, close_price) * 0.999,
            "close": close_price,
            "prev_close": prev_close,
            "volume": volume,
            "amount": 1_000_000.0,
            "tradestatus": tradestatus,
            "source": "baostock",
            "snapshot_date": pd.Timestamp("2026-12-21"),
        })
        prev_close = close_price
    return pd.DataFrame(rows)


def _build_core(
    root,
    *,
    run_to="2025-03-31",
    start_date="2025-01-02",
    initial_capital=0.0,
    dates=None,
    portfolio_id=CORE_ID,
    today="2026-12-21",
):
    """在 tmp 根目录建真实永久核心账本，并注入 fake 行情（不联网、不读写真实数据）。"""
    dates = list(dates or ALL_DATES)
    index = _index_frame(dates)
    etfs = {code: _etf_frame(dates, base=base) for code, base in BASES.items()}
    cash_yield_path = Path(root).parent / "cash_yield_missing.csv"

    def index_fetcher(code, start, end, *, source, refresh, cache_dir):
        return index.copy()

    def etf_fetcher(code, start, end, *, source, refresh, cache_dir):
        return etfs[code].copy()

    def run(date=None, **extra):
        return permanent.run_portfolio(
            Path(root),
            portfolio_id,
            date=date,
            today=today,
            index_fetcher=index_fetcher,
            etf_fetcher=etf_fetcher,
            cash_yield_path=cash_yield_path,
            **extra,
        )

    permanent.init_portfolio(
        Path(root),
        portfolio_id,
        start_date=start_date,
        initial_capital=initial_capital,
        today=today,
    )
    if run_to is not None:
        run(date=run_to)
    return {
        "root": Path(root),
        "dir": Path(root) / portfolio_id,
        "pid": portfolio_id,
        "run": run,
        "dates": dates,
        "index": index,
        "etfs": etfs,
    }


def _core_status(core):
    return permanent.status_portfolio(core["root"], core["pid"])


def _init_hh(core, tmp_path, *, hid=HH_ID, hh_root=None, start_date=None, **kwargs):
    hh_root = Path(hh_root) if hh_root is not None else Path(tmp_path) / "household"
    if start_date is None:
        start_date = _core_status(core)["start_date"]
    kwargs.setdefault("permanent_root", core["root"])
    kwargs.setdefault("today", "2026-12-21")
    result = household.init_household(
        hh_root, hid, core_portfolio=core["pid"], start_date=start_date, **kwargs
    )
    return {"root": hh_root, "dir": hh_root / hid, "hid": hid, "init": result, "core": core}


def _run_hh(hh, date=None, **kwargs):
    kwargs.setdefault("permanent_root", hh["core"]["root"])
    kwargs.setdefault("today", "2025-03-31")
    return household.run_household(hh["root"], hh["hid"], date=date, **kwargs)


def _overview_hh(hh, tmp_path, *, paper_root=None):
    if paper_root is None:
        paper_root = Path(tmp_path) / "paper"
    return household.overview_household(
        hh["root"], hh["hid"], permanent_root=hh["core"]["root"], paper_root=paper_root
    )


def _status_hh(hh):
    return household.status_household(
        hh["root"], hh["hid"], permanent_root=hh["core"]["root"]
    )


def _snapshot(root):
    root = Path(root)
    if not root.exists():
        return {}
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _read_events(ledger_dir):
    path = Path(ledger_dir) / "events.jsonl"
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _contrib_rows(ledger_dir):
    lines = (Path(ledger_dir) / "contributions.csv").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "date,total,core_amount,active_amount"
    rows = []
    for line in lines[1:]:
        date, total, core_amount, active_amount = line.split(",")
        rows.append({
            "date": date,
            "total": float(total),
            "core_amount": float(core_amount),
            "active_amount": float(active_amount),
        })
    return rows


# --------------------------------------------------------------------------- 主动 paper 账本夹具


LAX_SCENARIO = {
    "index_ma_window": 20,
    "breadth_up_threshold": 100,
    "limit_down_threshold": 50,
    "false_reversal_lookback_days": 2,
}
LAX_PROMOTION = {
    "min_trading_days": 0,
    "min_closed_trades": 0,
    "max_drawdown": 1.0,
    "min_annual_over_drawdown": 0.0,
    "min_total_return": 0.0,
}


def _paper_config(tmp_path):
    cfg = Path(tmp_path) / "paper_cfg"
    cfg.mkdir(parents=True, exist_ok=True)
    spec = Path(tmp_path) / "household_demo.signal.json"
    spec.write_text(
        json.dumps({
            "name": "household-demo",
            "entry_timing": "收盘",
            "signal_depends_on_close": True,
            "entry": ["close > ma(close, 2)"],
            "exit": ["close < ma(close, 2)"],
            "stop_loss": [],
            "take_profit": {"condition": "high >= 999999"},
            "unevaluated_rules": [],
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    (cfg / "state_machine.json").write_text(
        json.dumps({"bull": str(spec), "oscillation": None, "bear": None, "insufficient": None}),
        encoding="utf-8",
    )
    (cfg / "scenario_rules.json").write_text(json.dumps(LAX_SCENARIO), encoding="utf-8")
    (cfg / "promotion.json").write_text(json.dumps(LAX_PROMOTION), encoding="utf-8")
    return cfg, spec


def _make_paper_book(
    tmp_path,
    paper_root,
    book_id,
    *,
    run=True,
    cash=1000.0,
    market_value=4000.0,
    shares=400,
    date="2025-03-31",
):
    """建真实 paper 账本；run=True 时手写一行可被 status_book 读取的 state/equity。

    ``market_value`` 为最后市值（股票）；未运行账本 ``cash`` 即初始资金，
    ``last_equity is None``、股票市值 0。
    """
    cfg, spec = _paper_config(tmp_path)
    capital = cash + market_value if run else cash
    paper.init_book(
        paper_root,
        book_id,
        code="sh600000",
        spec_path=spec,
        capital=capital,
        config_dir=cfg,
        today="2025-01-02",
    )
    book_dir = Path(paper_root) / "unvalidated" / book_id
    if run:
        state = {
            "cash": float(cash),
            "shares": int(shares),
            "buy_date": "2025-01-02" if shares > 0 else None,
            "owner_spec": str(spec) if shares > 0 else None,
            "pending_order": None,
            "scenario": "bull",
            "previous_scenario": None,
            "streak": 0,
            "latch": False,
        }
        (book_dir / "state.json").write_text(
            json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        columns = ",".join(paper.EQUITY_COLUMNS)
        equity = float(cash) + float(market_value)
        (book_dir / "equity.csv").write_text(
            columns + "\n"
            + f"{date},{float(cash)!r},{float(market_value)!r},{equity!r},"
            + f"3000.0,bull,{spec}\n",
            encoding="utf-8",
        )
    return book_dir, spec


# =========================================================================== A. init


def test_init_creates_plan_files_and_zero_active_cash(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to="2025-02-14")
    core_before = _snapshot(core["root"])
    hh_root = tmp_path / "household"

    result = household.init_household(
        hh_root,
        "H1",
        core_portfolio="P1",
        start_date="20250102",
        active_books=["A1", "A2"],
        permanent_root=core["root"],
        today="2026-12-21",
    )

    ledger = hh_root / "H1"
    for name in ("household.json", "active_cash.json", "contributions.csv", "events.jsonl"):
        assert (ledger / name).is_file(), name
    assert not (ledger / ".lock").exists()  # 锁只在写操作期间短暂存在
    assert result["household_id"] == "H1"
    assert Path(result["household_dir"]) == ledger
    assert result["core_portfolio"] == "P1"
    assert result["start_date"] == "2025-01-02"
    assert result["created_date"] == "2026-12-21"
    assert result["active_books"] == ["A1", "A2"]
    assert result["files"] == list(household.LEDGER_FILES)
    assert result["core_last_run_date"] == "2025-02-14"
    assert result["core_trading_days"] == _core_status(core)["trading_days"]
    assert result["plan"] == {
        "monthly_total": 5000.0,
        "core_share": 0.95,
        "active_share": 0.05,
        "core_amount": 4750.0,
        "active_amount": 250.0,
    }

    plan_doc = _read_json(ledger / "household.json")
    assert plan_doc["schema"] == household.HOUSEHOLD_SCHEMA
    assert plan_doc["household_id"] == "H1"
    assert plan_doc["core_portfolio"] == "P1"
    assert plan_doc["start_date"] == "2025-01-02"
    assert plan_doc["active_books"] == ["A1", "A2"]
    assert plan_doc["plan"]["core_amount"] == 4750.0
    assert plan_doc["plan"]["active_amount"] == 250.0
    assert plan_doc["created_date"] == "2026-12-21"

    cash_doc = _read_json(ledger / "active_cash.json")
    assert cash_doc["schema"] == household.ACTIVE_CASH_SCHEMA
    assert cash_doc["household_id"] == "H1"
    assert cash_doc["balance"] == 0.0
    assert cash_doc["cumulative_contributed"] == 0.0
    assert cash_doc["last_run_date"] is None
    assert cash_doc["last_contribution_date"] is None

    assert (ledger / "contributions.csv").read_text(encoding="utf-8") == (
        "date,total,core_amount,active_amount\n"
    )
    events = _read_events(ledger)
    assert [e["type"] for e in events] == ["init"]
    assert events[0]["date"] == "2026-12-21"
    assert events[0]["plan"]["active_amount"] == 250.0
    assert _snapshot(core["root"]) == core_before  # init 只读核心
    assert not (tmp_path / "paper").exists()  # 不创建/不注入 paper 账本


def test_init_derives_plan_from_core_config_when_flags_omitted(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to=None)
    hh = _init_hh(core, tmp_path)
    assert hh["init"]["plan"]["monthly_total"] == 5000.0
    assert hh["init"]["plan"]["core_share"] == 0.95
    assert hh["init"]["plan"]["core_amount"] == 4750.0
    assert hh["init"]["plan"]["active_amount"] == 250.0
    assert hh["init"]["core_last_run_date"] is None
    assert hh["init"]["core_trading_days"] == 0


def test_init_requires_existing_and_consistent_core_ledger(tmp_path):
    hh_root = tmp_path / "household"
    with pytest.raises(ValueError, match="账本不存在"):
        household.init_household(
            hh_root, "H1", core_portfolio="P1", start_date="20250102",
            permanent_root=tmp_path / "no_such_core", today="2026-12-21",
        )
    assert not hh_root.exists()

    core = _build_core(tmp_path / "permanent", run_to="2025-01-31")
    (core["dir"] / "state.json").write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ValueError):
        household.init_household(
            hh_root, "H1", core_portfolio="P1", start_date="20250102",
            permanent_root=core["root"], today="2026-12-21",
        )
    assert not hh_root.exists()

    # 核心不一致：equity 与分项和不符
    core2 = _build_core(tmp_path / "permanent2", run_to="2025-01-31")
    equity_path = core2["dir"] / "equity.csv"
    text = equity_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    parts = lines[-1].split(",")
    parts[4] = "999999.0"  # cash 列改坏
    lines[-1] = ",".join(parts)
    equity_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="账本不一致"):
        household.init_household(
            hh_root, "H1", core_portfolio="P1", start_date="20250102",
            permanent_root=core2["root"], today="2026-12-21",
        )
    assert not hh_root.exists()


@pytest.mark.parametrize(
    "bad_id, match",
    [("", "household_id"), ("bad id", "household_id"), ("../escape", "household_id"),
     ("-lead", "household_id"), ("x" * 65, "household_id")],
)
def test_init_validates_household_id(tmp_path, bad_id, match):
    core = _build_core(tmp_path / "permanent", run_to=None)
    with pytest.raises(ValueError, match=match):
        household.init_household(
            tmp_path / "household", bad_id, core_portfolio="P1",
            start_date="20250102", permanent_root=core["root"], today="2026-12-21",
        )
    assert not (tmp_path / "household").exists()


def test_init_validates_links_start_and_plan_against_core(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to=None)
    hh_root = tmp_path / "household"
    common = {"permanent_root": core["root"], "today": "2026-12-21"}

    with pytest.raises(ValueError, match="portfolio_id"):
        household.init_household(
            hh_root, "H1", core_portfolio="bad id", start_date="20250102", **common
        )
    for bad_book in ("", "bad id", "../A1", "A1, A2"):
        with pytest.raises(ValueError, match="active_book|book_id"):
            household.init_household(
                hh_root, "H1", core_portfolio="P1", start_date="20250102",
                active_books=[bad_book], **common,
            )
    with pytest.raises(ValueError, match="重复"):
        household.init_household(
            hh_root, "H1", core_portfolio="P1", start_date="20250102",
            active_books=["A1", "A1"], **common,
        )
    with pytest.raises(ValueError, match="start_date"):
        household.init_household(
            hh_root, "H1", core_portfolio="P1", start_date="2025-01-03", **common
        )
    with pytest.raises(ValueError, match="start_date"):
        household.init_household(
            hh_root, "H1", core_portfolio="P1", start_date="2025/01/02", **common
        )
    with pytest.raises(ValueError, match="monthly_total"):
        household.init_household(
            hh_root, "H1", core_portfolio="P1", start_date="20250102",
            monthly_total=4000.0, **common,
        )
    with pytest.raises(ValueError, match="core_share"):
        household.init_household(
            hh_root, "H1", core_portfolio="P1", start_date="20250102",
            core_share=0.9, **common,
        )
    for bad_total in (0.0, -100.0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="monthly_total|有限"):
            household.init_household(
                hh_root, "H1", core_portfolio="P1", start_date="20250102",
                monthly_total=bad_total, **common,
            )
    for bad_share in (0.0, 1.0, -0.2, 1.2, float("nan")):
        with pytest.raises(ValueError, match="core_share|有限"):
            household.init_household(
                hh_root, "H1", core_portfolio="P1", start_date="20250102",
                core_share=bad_share, **common,
            )
    assert not hh_root.exists()

    # 显式传入与核心配置一致的值 → 允许
    result = household.init_household(
        hh_root, "H1", core_portfolio="P1", start_date="20250102",
        monthly_total=5000.0, core_share=0.95, **common,
    )
    assert result["plan"]["core_amount"] == 4750.0
    # 已存在目录（含空目录）拒绝覆盖、不改已有字节
    before = _snapshot(hh_root)
    with pytest.raises(ValueError, match="已存在"):
        household.init_household(
            hh_root, "H1", core_portfolio="P1", start_date="20250102", **common
        )
    assert _snapshot(hh_root) == before
    empty = tmp_path / "household_empty" / "H2"
    empty.mkdir(parents=True)
    with pytest.raises(ValueError, match="已存在"):
        household.init_household(
            tmp_path / "household_empty", "H2", core_portfolio="P1",
            start_date="20250102", **common,
        )
    assert not (empty / "household.json").exists()


# =========================================================================== B. run


def test_run_splits_exact_4750_250_and_records_monthly_contributions(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to="2025-03-31")
    hh = _init_hh(core, tmp_path)
    core_before = _snapshot(core["root"])
    paper_root = tmp_path / "paper"

    result = _run_hh(hh, today="2025-03-31")

    assert result["noop"] is False
    assert result["household_id"] == "H1"
    assert result["core_portfolio"] == "P1"
    assert result["target_date"] == "2025-03-31"
    assert result["from_date"] is None
    assert result["to_date"] == "2025-03-31"
    assert result["last_run_date"] == "2025-03-31"
    assert result["trading_days"] == len(ALL_DATES) == 63
    assert result["processed_dates"][0] == "2025-01-02"
    assert result["processed_dates"][-1] == "2025-03-31"
    assert result["contribution_count"] == 3
    assert [c["date"] for c in result["contributions"]] == FIRST_DAYS_Q1
    assert result["monthly_total"] == 5000.0
    assert result["core_amount"] == 4750.0
    assert result["active_amount"] == 250.0
    assert result["active_cash_balance"] == 750.0
    assert result["cumulative_contributed"] == 750.0
    assert result["target_covered"] is True
    assert result["unhandled_errors"] == 0
    assert result["core_unhandled_errors"] == 0
    assert result["events_count"] == 2  # init + run

    rows = _contrib_rows(hh["dir"])
    assert rows == [
        {"date": d, "total": 5000.0, "core_amount": 4750.0, "active_amount": 250.0}
        for d in FIRST_DAYS_Q1
    ]
    assert [c["date"] for c in rows] == FIRST_DAYS_Q1
    for row in rows:
        assert row["core_amount"] == pytest.approx(row["total"] * 0.95)
        assert row["active_amount"] == pytest.approx(row["total"] * 0.05)
        assert row["core_amount"] + row["active_amount"] == pytest.approx(row["total"])

    cash_doc = _read_json(hh["dir"] / "active_cash.json")
    assert cash_doc["balance"] == pytest.approx(750.0)
    assert cash_doc["cumulative_contributed"] == pytest.approx(750.0)
    assert cash_doc["last_run_date"] == "2025-03-31"
    assert cash_doc["last_contribution_date"] == "2025-03-03"
    assert not (hh["dir"] / ".lock").exists()

    # events：init 后恰好一条 run（含贡献明细）
    events = _read_events(hh["dir"])
    assert [e["type"] for e in events] == ["init", "run"]
    run_event = events[1]
    assert run_event["from_date"] is None
    assert run_event["to_date"] == "2025-03-31"
    assert run_event["date"] == "2025-03-31"
    assert run_event["trading_days"] == len(ALL_DATES)
    assert [c["date"] for c in run_event["contributions"]] == FIRST_DAYS_Q1
    assert run_event["active_cash_balance"] == pytest.approx(750.0)

    # 核心账本只读；不自动注入旧 paper 账本；不创建 paper 目录
    assert _snapshot(core["root"]) == core_before
    assert not paper_root.exists()

    # 核心侧月供确实是 3 × 4750（只由核心账本记录），家庭侧主动为 3 × 250
    core_contribs = [
        row for row in _core_status(core)["metrics"].items() if row[0] == "total_contributions"
    ]
    assert dict(core_contribs)["total_contributions"] == pytest.approx(14250.0)
    assert sum(c["active_amount"] for c in rows) == pytest.approx(750.0)
    assert sum(c["core_amount"] for c in rows) == pytest.approx(14250.0)


def test_run_is_idempotent_noop_and_bytes_unchanged(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to="2025-03-31")
    hh = _init_hh(core, tmp_path)
    first = _run_hh(hh)
    assert first["noop"] is False
    before = _snapshot(hh["dir"])

    again = _run_hh(hh, today="2025-03-31")
    assert again["noop"] is True
    assert again["contribution_count"] == 0
    assert again["contributions"] == []
    assert again["processed_dates"] == []
    assert again["trading_days"] == 0
    assert again["last_run_date"] == "2025-03-31"
    assert again["active_cash_balance"] == pytest.approx(750.0)
    assert _snapshot(hh["dir"]) == before  # 逐字节不变（含 events.jsonl）

    explicit_same = _run_hh(hh, date="2025-03-31")
    assert explicit_same["noop"] is True
    assert explicit_same["target_covered"] is True
    assert _snapshot(hh["dir"]) == before

    # 不同 today（核心已处理仍到 03-31）且 date=None → 仍对齐核心最新日 → no-op
    later_today = _run_hh(hh, today="2025-04-15")
    assert later_today["noop"] is True
    assert later_today["target_date"] == "2025-03-31"
    assert later_today["target_covered"] is False  # 核心尚未覆盖 today
    assert _snapshot(hh["dir"]) == before


def test_run_month_boundary_first_run_catches_up_all_and_does_not_double_pay(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to="2025-01-31")
    hh = _init_hh(core, tmp_path)

    # 首跑（1 月）：只入 1 月首个核心交易日 1 次
    jan = _run_hh(hh, date="2025-01-31", today="2025-01-31")
    assert jan["contribution_count"] == 1
    assert [c["date"] for c in jan["contributions"]] == ["2025-01-02"]
    assert jan["active_cash_balance"] == pytest.approx(250.0)
    assert jan["processed_dates"][0] == "2025-01-02"
    assert jan["processed_dates"][-1] == "2025-01-31"
    assert jan["target_covered"] is True

    # 核心推进到 2 月中（月中）→ 家庭只补 2 月首个交易日 1 次，不重复 1 月
    core["run"](date="2025-02-14")
    mid_feb = _run_hh(hh, date="2025-02-14", today="2025-02-14")
    assert [c["date"] for c in mid_feb["contributions"]] == ["2025-02-03"]
    assert mid_feb["from_date"] == "2025-01-31"
    assert mid_feb["to_date"] == "2025-02-14"
    assert mid_feb["processed_dates"][0] == "2025-02-03"
    assert mid_feb["processed_dates"][-1] == "2025-02-14"
    assert mid_feb["contribution_count"] == 1
    assert mid_feb["active_cash_balance"] == pytest.approx(500.0)
    assert [r["date"] for r in _contrib_rows(hh["dir"])] == [
        "2025-01-02", "2025-02-03",
    ]

    # 再推进到 2 月末：无新月首日 → 不新增贡献，只推进 last_run_date
    core["run"](date="2025-02-28")
    late_feb = _run_hh(hh, date="2025-02-28", today="2025-02-28")
    assert late_feb["contribution_count"] == 0
    assert late_feb["contributions"] == []
    assert late_feb["trading_days"] > 0
    assert late_feb["to_date"] == "2025-02-28"
    assert late_feb["active_cash_balance"] == pytest.approx(500.0)
    assert _read_json(hh["dir"] / "active_cash.json")["last_run_date"] == "2025-02-28"

    # 3 月有 21 个核心交易日 → 核心与家庭都受单次补跑 10 天上限约束，需分段推进
    core["run"](date="2025-03-14")
    core["run"](date="2025-03-28")
    core["run"](date="2025-03-31")
    mar1 = _run_hh(hh, date="2025-03-14", today="2025-03-14")
    assert mar1["trading_days"] == 10
    assert [c["date"] for c in mar1["contributions"]] == ["2025-03-03"]
    assert mar1["active_cash_balance"] == pytest.approx(750.0)
    mar2 = _run_hh(hh, date="2025-03-28", today="2025-03-28")
    assert mar2["trading_days"] == 10
    assert mar2["contribution_count"] == 0
    assert mar2["active_cash_balance"] == pytest.approx(750.0)
    mar3 = _run_hh(hh, date="2025-03-31", today="2025-03-31")
    assert mar3["trading_days"] == 1
    assert mar3["contribution_count"] == 0
    assert mar3["to_date"] == "2025-03-31"
    assert mar3["active_cash_balance"] == pytest.approx(750.0)
    assert [r["date"] for r in _contrib_rows(hh["dir"])] == FIRST_DAYS_Q1


def test_run_first_run_has_no_10_day_cap_but_later_catch_up_is_capped(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to="2025-03-31")
    hh = _init_hh(core, tmp_path)

    # 首跑直接到 03-31：63 个核心交易日、3 次贡献，无 10 天上限
    first = _run_hh(hh, date="2025-03-31", today="2025-03-31")
    assert first["trading_days"] == len(ALL_DATES) == 63
    assert first["contribution_count"] == 3
    assert first["active_cash_balance"] == pytest.approx(750.0)

    # 另建一个家庭：首跑仅 01-02，再尝试一次补 62 天 → 超过 10 天上限
    hh2 = _init_hh(core, tmp_path, hid="H2")
    small = _run_hh(hh2, date="2025-01-02", today="2025-01-02")
    assert small["trading_days"] == 1
    assert small["contribution_count"] == 1
    before = _snapshot(hh2["dir"])

    with pytest.raises(ValueError, match="补跑上限 10"):
        _run_hh(hh2, date="2025-03-31", today="2025-03-31")
    after = _snapshot(hh2["dir"])
    # 只有 events 多了一条 error；其余文件逐字节不变
    assert {k: v for k, v in after.items() if k != "events.jsonl"} == {
        k: v for k, v in before.items() if k != "events.jsonl"
    }
    events = _read_events(hh2["dir"])
    assert [e["type"] for e in events] == ["init", "run", "error"]
    assert events[-1]["stage"] == "run"
    assert events[-1]["date"] == "2025-03-31"
    assert "补跑上限 10" in events[-1]["message"]
    assert _read_json(hh2["dir"] / "active_cash.json")["last_run_date"] == "2025-01-02"
    assert _read_json(hh2["dir"] / "active_cash.json")["balance"] == pytest.approx(250.0)

    # 边界：01-16 恰好是第 10 个待处理核心交易日 → 允许
    ok = _run_hh(hh2, date="2025-01-16", today="2025-01-16")
    assert ok["noop"] is False
    assert ok["trading_days"] == 10
    assert ok["processed_dates"][0] == "2025-01-03"
    assert ok["processed_dates"][-1] == "2025-01-16"
    assert ok["contribution_count"] == 0
    assert ok["active_cash_balance"] == pytest.approx(250.0)
    assert ok["unhandled_errors"] == 1  # 未处理 error 不阻塞后续 run（但可见）

    # 再补 01-17（1 天）正常；错误事件仍可见于 status
    nxt = _run_hh(hh2, date="2025-01-17", today="2025-01-17")
    assert nxt["trading_days"] == 1
    assert nxt["to_date"] == "2025-01-17"
    info = _status_hh(hh2)
    assert len(info["unhandled_errors"]) == 1
    assert info["up_to_date"] is False
    # 已处理 1（首跑 01-02）+ 10 + 1 = 12 个核心交易日；其余 51 个待补
    assert info["pending"]["count"] == len(ALL_DATES) - 12
    assert info["pending"]["dates"][0] == "2025-01-20"


def test_run_explicit_errors_are_explicit_and_do_not_advance(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to="2025-03-31")
    hh = _init_hh(core, tmp_path)
    _run_hh(hh, date="2025-02-28", today="2025-02-28")
    before = _snapshot(hh["dir"])

    def snapshot_wo_events(snap):
        return {k: v for k, v in snap.items() if k != "events.jsonl"}

    # 1) 非核心交易日（周六）
    with pytest.raises(ValueError, match="不是核心账本"):
        _run_hh(hh, date="2025-03-01")
    # 2) 晚于核心已处理最新日
    core_latest = _core_status(core)["last_run_date"]
    assert core_latest == "2025-03-31"
    # 核心只到 2 月时，请求 3 月应报"尚未被核心账本处理"
    core_partial = _build_core(tmp_path / "permanent_partial", run_to="2025-02-28")
    hh_partial = _init_hh(core_partial, tmp_path, hid="HP")
    _run_hh(hh_partial, date="2025-02-28", today="2025-02-28")
    with pytest.raises(ValueError, match="尚未被核心账本"):
        _run_hh(hh_partial, date="2025-03-31", today="2025-03-31")
    # 3) 早于家庭上次运行日
    with pytest.raises(ValueError, match="早于家庭账本上次运行日"):
        _run_hh(hh, date="2025-02-14")
    after = _snapshot(hh["dir"])
    assert snapshot_wo_events(after) == snapshot_wo_events(before)
    events = _read_events(hh["dir"])
    assert [e["type"] for e in events] == ["init", "run", "error", "error"]
    for err in events[-2:]:
        assert err["stage"] == "run"
        assert err["message"]
    assert _read_json(hh["dir"] / "active_cash.json")["last_run_date"] == "2025-02-28"

    # 4) 日期格式非法：解析在加锁/加载前失败，不写 error 事件
    n_events = len(events)
    with pytest.raises(ValueError, match="date"):
        _run_hh(hh, date="2025/02/14")
    assert len(_read_events(hh["dir"])) == n_events
    assert _snapshot(hh["dir"]) == after


def test_run_reports_no_processed_core_dates_and_bad_targets(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to=None)
    hh = _init_hh(core, tmp_path)
    before = _snapshot(hh["dir"])

    # 1) date=None：失败追加恰好一条 error（date=today），其他文件不变
    with pytest.raises(ValueError, match="尚无已处理交易日"):
        _run_hh(hh, date=None)
    events = _read_events(hh["dir"])
    assert [e["type"] for e in events] == ["init", "error"]
    assert events[-1]["date"] == "2025-03-31"
    assert events[-1]["stage"] == "run"
    assert {k: v for k, v in _snapshot(hh["dir"]).items() if k != "events.jsonl"} == {
        k: v for k, v in before.items() if k != "events.jsonl"
    }
    # 2) 显式 date：再追加一条 error（date=目标日），仍不推进
    with pytest.raises(ValueError, match="尚无已处理交易日"):
        _run_hh(hh, date="2025-01-02")
    events = _read_events(hh["dir"])
    assert [e["type"] for e in events] == ["init", "error", "error"]
    assert events[-1]["date"] == "2025-01-02"
    assert {k: v for k, v in _snapshot(hh["dir"]).items() if k != "events.jsonl"} == {
        k: v for k, v in before.items() if k != "events.jsonl"
    }
    assert _read_json(hh["dir"] / "active_cash.json")["last_run_date"] is None
    assert not (hh["dir"] / ".lock").exists()


def test_run_lock_conflict_refuses_without_writing(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to="2025-03-31")
    hh = _init_hh(core, tmp_path)
    before = _snapshot(hh["dir"])
    lock = hh["dir"] / ".lock"
    lock.write_text("pid=999999\n", encoding="utf-8")
    try:
        with pytest.raises(ValueError, match="锁文件"):
            _run_hh(hh)
    finally:
        lock.unlink()
    assert _snapshot(hh["dir"]) == before  # 未追加 error、未推进、未改 active_cash
    assert not lock.exists()

    # 锁释放后可正常运行；运行结束锁不残留
    result = _run_hh(hh)
    assert result["noop"] is False
    assert not lock.exists()


def test_run_detects_tampered_household_ledger(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to="2025-03-31")
    hh = _init_hh(core, tmp_path)
    _run_hh(hh, date="2025-01-31", today="2025-01-31")
    cash_path = hh["dir"] / "active_cash.json"
    cash_doc = _read_json(cash_path)
    cash_doc["balance"] = 999.0  # 与 contributions 合计 + cumulative 不一致
    cash_path.write_text(json.dumps(cash_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    before = _snapshot(hh["dir"])

    with pytest.raises(ValueError, match="家庭账本不一致"):
        _run_hh(hh, date="2025-02-28", today="2025-02-28")
    after = _snapshot(hh["dir"])
    assert {k: v for k, v in after.items() if k != "events.jsonl"} == {
        k: v for k, v in before.items() if k != "events.jsonl"
    }
    events = _read_events(hh["dir"])
    assert events[-1]["type"] == "error"
    assert "家庭账本不一致" in events[-1]["message"]

    # overview/status 也拒绝结构不一致的家庭账本
    with pytest.raises(ValueError, match="家庭账本不一致"):
        _overview_hh(hh, tmp_path)
    with pytest.raises(ValueError, match="家庭账本不一致"):
        _status_hh(hh)


# =========================================================================== C. overview 纯函数


def _core_snapshot(
    *,
    s880=12500.0,
    s300=7500.0,
    bond=25000.0,
    gold=25000.0,
    cash=25000.0,
    last="2025-03-31",
    core_id="P1",
    contributions=None,
    initial=0.0,
    unhandled=None,
):
    """最小 core_view（与 household._core_view 同构），用于精确权重/告警断言。"""
    stock = float(s880) + float(s300)
    equity = float(stock + bond + gold + cash)
    classes = {"stock": stock, "bond": float(bond), "gold": float(gold), "cash": float(cash)}
    internal = (
        {key: value / equity for key, value in classes.items()}
        if last is not None and equity > 0
        else None
    )
    rows = [{"date": d, "amount": float(a)} for d, a in (contributions or [])]
    return {
        "portfolio_id": core_id,
        "start_date": "2025-01-02",
        "last_run_date": last,
        "last_equity_date": last,
        "trading_days": 0 if last is None else 60,
        "equity": equity,
        "cash": float(cash),
        "stock_value": float(stock),
        "bond_value": float(bond),
        "gold_value": float(gold),
        "stock_by_code": {"510880": float(s880), "510300": float(s300)},
        "holdings": [],
        "internal_weights": internal,
        "internal_targets": {
            "stock": 20.0 / 95.0, "bond": 25.0 / 95.0,
            "gold": 25.0 / 95.0, "cash": 25.0 / 95.0,
        },
        "overall_targets": {"stock": 0.25, "bond": 0.25, "gold": 0.25, "cash": 0.25},
        "core_share": 0.95,
        "active_share": 0.05,
        "monthly_total": 5000.0,
        "monthly_core": 4750.0,
        "band_low": 0.15,
        "band_high": 0.35,
        "initial_capital": float(initial),
        "contributions": rows,
        "initial_cashflows": ([{"date": "2025-01-02", "amount": float(initial)}] if initial else []),
        "unhandled_errors": list(unhandled or []),
    }


def _household_doc(*, books=(), core_id="P1", hh_id="H1", start="2025-01-02"):
    return {
        "schema": household.HOUSEHOLD_SCHEMA,
        "household_id": hh_id,
        "created_date": "2026-12-21",
        "start_date": start,
        "core_portfolio": core_id,
        "active_books": list(books),
        "plan": {
            "monthly_total": 5000.0,
            "core_share": 0.95,
            "active_share": 0.05,
            "core_amount": 4750.0,
            "active_amount": 250.0,
        },
    }


def _bucket(balance, *, cumulative=None, last_run="2025-03-31", last_contrib="2025-03-03"):
    if cumulative is None:
        cumulative = balance
    return {
        "schema": household.ACTIVE_CASH_SCHEMA,
        "household_id": "H1",
        "balance": float(balance),
        "cumulative_contributed": float(cumulative),
        "last_run_date": last_run,
        "last_contribution_date": last_contrib,
    }


def _rows(dates, *, total=5000.0, core=4750.0, active=250.0):
    return [
        {"date": d, "total": float(total), "core_amount": float(core), "active_amount": float(active)}
        for d in dates
    ]


def _book(book_id="A1", *, status="ok", cash=5000.0, stock=0.0, date="2025-03-31", **extra):
    view = {
        "book_id": book_id,
        "status": status,
        "date": date,
        "cash": float(cash),
        "stock_value": float(stock),
        "equity": float(cash) + float(stock),
        "shares": 0,
        "promoted_at": None,
        "frozen": False,
        "risk_level": None,
        "note": None,
        "message": None,
    }
    view.update(extra)
    return view


def _build(core, *, household_doc=None, bucket=None, rows=None, books=()):
    return household.build_overview(
        household_doc or _household_doc(),
        core,
        bucket or _bucket(0.0, last_run=None, last_contrib=None),
        list(rows or []),
        list(books),
    )


def _codes(overview):
    return [issue["code"] for issue in overview["issues"]]


def test_build_overview_exact_25_25_25_25_primary_view(tmp_path):
    """总权益 100,000：核心 95,000（股 20,000/债 25,000/金 25,000/现金 25,000）+ 主动股票 5,000。"""
    core = _core_snapshot()
    books = [_book("A1", cash=0.0, stock=5000.0)]
    ov = _build(core, books=books)

    assert ov["schema"] == household.OVERVIEW_SCHEMA
    assert ov["primary_view"] == "overall_5_active_95_core"
    assert ov["targets"]["overall"] == {
        "stock": 0.25, "bond": 0.25, "gold": 0.25, "cash": 0.25,
    }
    assert ov["targets"]["accounts"] == {"core_share": 0.95, "active_share": 0.05}
    assert ov["targets"]["band"] == {"low": 0.15, "high": 0.35}

    overall = ov["overall"]
    assert overall["total_equity"] == pytest.approx(100000.0)
    assert overall["actual_amounts"] == {
        "stock": pytest.approx(25000.0),
        "bond": pytest.approx(25000.0),
        "gold": pytest.approx(25000.0),
        "cash": pytest.approx(25000.0),
    }
    for cls in ("stock", "bond", "gold", "cash"):
        assert overall["actual"][cls] == pytest.approx(0.25)
        assert overall["deviation"][cls] == pytest.approx(0.0)
    assert overall["alerts"] == []
    assert overall["within_band"] is True
    assert overall["outside"] is False
    assert overall["active_cash_uninvested"] == 0.0
    assert overall["active_cash_uninvested_weight"] == 0.0
    assert ov["warnings"] == []
    assert ov["issues"] == []

    # 账户拆分：按账户看 95% 核心 + 5% 主动
    accounts = ov["accounts"]
    assert accounts["core"]["equity"] == pytest.approx(95000.0)
    assert accounts["core"]["share"] == pytest.approx(0.95)
    assert accounts["active"]["equity"] == pytest.approx(5000.0)
    assert accounts["active"]["share"] == pytest.approx(0.05)
    assert accounts["active"]["cash_bucket"] == 0.0
    assert accounts["active"]["books_equity"] == pytest.approx(5000.0)
    assert accounts["total"]["equity"] == pytest.approx(100000.0)

    # 核心内部归一化权重只作明细（股票 20/95 ≠ 家庭股票 25%）
    core_block = ov["core"]
    assert core_block["internal_weights"]["stock"] == pytest.approx(20.0 / 95.0)
    assert core_block["internal_weights"]["cash"] == pytest.approx(25.0 / 95.0)
    assert core_block["internal_targets"]["stock"] == pytest.approx(20.0 / 95.0)
    assert core_block["stock_value"] == pytest.approx(20000.0)
    assert core_block["stock_by_code"] == {
        "510880": pytest.approx(12500.0), "510300": pytest.approx(7500.0),
    }
    assert core_block["equity"] == pytest.approx(95000.0)

    active = ov["active"]
    assert active["book_stock_value"] == pytest.approx(5000.0)
    assert active["book_cash"] == 0.0
    assert active["equity"] == pytest.approx(5000.0)
    assert active["cash_bucket"]["balance"] == 0.0
    assert active["books"][0]["book_id"] == "A1"
    assert active["books"][0]["weight_of_total"] == pytest.approx(0.05)


def test_build_overview_uninvested_active_cash_counts_as_cash(tmp_path):
    """核心 95,000 达标 + 主动现金桶 750（未部署）；3 期 95/5 月供一致。"""
    core = _core_snapshot(contributions=[(d, 4750.0) for d in FIRST_DAYS_Q1])
    rows = _rows(FIRST_DAYS_Q1)
    bucket = _bucket(750.0)
    ov = _build(core, bucket=bucket, rows=rows)

    total = 95000.0 + 750.0
    overall = ov["overall"]
    assert overall["total_equity"] == pytest.approx(total)
    assert overall["actual_amounts"]["stock"] == pytest.approx(20000.0)
    assert overall["actual_amounts"]["bond"] == pytest.approx(25000.0)
    assert overall["actual_amounts"]["gold"] == pytest.approx(25000.0)
    assert overall["actual_amounts"]["cash"] == pytest.approx(25000.0 + 750.0)
    assert overall["actual"]["stock"] == pytest.approx(20000.0 / total)
    assert overall["actual"]["cash"] == pytest.approx(25750.0 / total)
    assert overall["actual"]["cash"] > 0.25  # 未部署的 750 计入现金 → 现金高于目标
    assert overall["actual"]["stock"] < 0.25  # 股票暴露低于目标 25%（真实状态，不伪造满仓）

    # 20.89% 股票仍落在 15%–35% 内 → 不告警，但相对 25% 目标低配（如实展示偏差）
    assert overall["alerts"] == []
    assert overall["within_band"] is True
    assert overall["outside"] is False
    assert overall["deviation"]["stock"] == pytest.approx(20000.0 / total - 0.25)
    assert overall["deviation"]["stock"] < 0.0
    assert overall["deviation"]["cash"] == pytest.approx(25750.0 / total - 0.25)
    assert overall["deviation"]["cash"] > 0.0

    # 主动现金桶清晰可见、计入现金、未部署
    assert overall["active_cash_uninvested"] == pytest.approx(750.0)
    assert overall["active_cash_uninvested_weight"] == pytest.approx(750.0 / total)
    assert ov["active"]["uninvested_cash"] == pytest.approx(750.0)
    assert ov["active"]["cash_total"] == pytest.approx(750.0)
    assert ov["active"]["equity"] == pytest.approx(750.0)
    assert ov["active"]["cash_bucket"]["balance"] == pytest.approx(750.0)
    assert ov["accounts"]["core"]["share"] == pytest.approx(95000.0 / total)
    assert ov["accounts"]["active"]["share"] == pytest.approx(750.0 / total)

    assert ov["contributions"]["consistent"] is True
    assert all(ov["contributions"]["checks"].values())
    assert ov["warnings"] == []
    assert _codes(ov) == []
    # 现金桶未部署是如实提示（不是错误告警）
    assert any("主动仓现金桶" in note and "尚未部署" in note for note in ov["notes"])


def test_build_overview_band_alerts_are_strict_15_35():
    # 恰好 35%：不告警
    core = _core_snapshot(s880=18000.0, s300=12000.0, bond=20000.0, gold=20000.0, cash=25000.0)
    ov = _build(core, books=[_book("A1", cash=0.0, stock=5000.0)])
    assert ov["overall"]["actual"]["stock"] == pytest.approx(0.35)
    assert ov["overall"]["alerts"] == []
    assert ov["overall"]["within_band"] is True

    # 35.1%：仅股票 above_max
    core = _core_snapshot(s880=18060.0, s300=12040.0, bond=22000.0, gold=22000.0, cash=20900.0)
    ov = _build(core, books=[_book("A1", cash=0.0, stock=5000.0)])
    assert ov["overall"]["actual"]["stock"] == pytest.approx(0.351)
    alerts = ov["overall"]["alerts"]
    assert [(a["asset_class"], a["kind"]) for a in alerts] == [("stock", "above_max")]
    assert alerts[0]["threshold"] == 0.35
    assert "高于" in alerts[0]["message"]
    assert ov["overall"]["within_band"] is False

    # 恰好 15%：不告警（核心股票 15,000 + 主动现金桶 5,000；总 100,000）
    core = _core_snapshot(s880=9000.0, s300=6000.0, bond=26000.0, gold=26000.0, cash=28000.0)
    ov = _build(core, bucket=_bucket(5000.0, last_run=None, last_contrib=None))
    assert ov["overall"]["actual"]["stock"] == pytest.approx(0.15)
    assert ov["overall"]["alerts"] == []
    assert ov["overall"]["within_band"] is True

    # 14.9%：仅股票 below_min（核心股票 14,900 + 主动现金桶 5,000；总 100,000）
    core = _core_snapshot(s880=8940.0, s300=5960.0, bond=26000.0, gold=26000.0, cash=28100.0)
    ov = _build(core, bucket=_bucket(5000.0, last_run=None, last_contrib=None))
    assert ov["overall"]["actual"]["stock"] == pytest.approx(0.149)
    alerts = ov["overall"]["alerts"]
    assert [(a["asset_class"], a["kind"]) for a in alerts] == [("stock", "below_min")]
    assert alerts[0]["threshold"] == 0.15
    assert "低于" in alerts[0]["message"]

    # 黄金 10% below_min + 现金 45% above_max 同时告警
    core = _core_snapshot(s880=12000.0, s300=8000.0, bond=25000.0, gold=10000.0, cash=40000.0)
    ov = _build(core, bucket=_bucket(5000.0, last_run=None, last_contrib=None))
    alerts = {(a["asset_class"], a["kind"]) for a in ov["overall"]["alerts"]}
    assert alerts == {("gold", "below_min"), ("cash", "above_max")}
    assert ov["overall"]["within_band"] is False


def test_build_overview_ratio_mismatch_warnings_from_core_and_household_records():
    # 基准：一致
    core = _core_snapshot(contributions=[(d, 4750.0) for d in FIRST_DAYS_Q1])
    rows = _rows(FIRST_DAYS_Q1)
    ok = _build(core, bucket=_bucket(750.0), rows=rows)
    assert ok["contributions"]["consistent"] is True
    assert ok["contributions"]["checks"] == {
        "core_total_matches_household_core": True,
        "core_count_matches_household_count": True,
        "household_rows_match_plan": True,
        "household_split_is_95_5": True,
        "active_matches_core_at_95_5": True,
        "core_monthly_equals_plan": True,
        "active_cash_matches_household_active": True,
    }
    assert ok["contributions"]["household"]["count"] == 3
    assert ok["contributions"]["household"]["total"] == pytest.approx(15000.0)
    assert ok["contributions"]["household"]["core"] == pytest.approx(14250.0)
    assert ok["contributions"]["household"]["active"] == pytest.approx(750.0)
    assert ok["contributions"]["core"]["count"] == 3
    assert ok["contributions"]["core"]["contribution_total"] == pytest.approx(14250.0)

    # 核心每期少投（3800 而非 4750）→ 核心金额/每期/主动 95/5 均告警
    core_low = _core_snapshot(contributions=[(d, 3800.0) for d in FIRST_DAYS_Q1])
    bad = _build(core_low, bucket=_bucket(750.0), rows=rows)
    checks = bad["contributions"]["checks"]
    assert checks["core_total_matches_household_core"] is False
    assert checks["core_count_matches_household_count"] is True
    assert checks["core_monthly_equals_plan"] is False
    assert checks["active_matches_core_at_95_5"] is False
    assert checks["household_rows_match_plan"] is True
    assert checks["household_split_is_95_5"] is True
    assert bad["contributions"]["consistent"] is False
    codes = _codes(bad)
    assert "ratio_core_total_mismatch" in codes
    assert "ratio_core_monthly_mismatch" in codes
    assert "ratio_active_vs_core_mismatch" in codes
    assert "ratio_core_count_mismatch" not in codes
    joined = "；".join(bad["warnings"])
    assert "14,250.00" in joined and "11,400.00" in joined
    assert "95/5" in joined

    # 核心领先一个月（4 次 vs 3 次）→ 次数 + 金额 + 主动不匹配
    core_ahead = _core_snapshot(
        contributions=[(d, 4750.0) for d in FIRST_DAYS_Q1] + [("2025-04-01", 4750.0)]
    )
    ahead = _build(core_ahead, bucket=_bucket(750.0), rows=rows)
    checks = ahead["contributions"]["checks"]
    assert checks["core_count_matches_household_count"] is False
    assert checks["core_total_matches_household_core"] is False
    assert checks["active_matches_core_at_95_5"] is False
    assert {"ratio_core_count_mismatch", "ratio_core_total_mismatch"} <= set(_codes(ahead))
    assert any("次数 4" in w and "3" in w for w in ahead["warnings"])

    # 家庭记录本身不是 95/5（4800/200）且主动现金桶 600 与记录一致
    rows_bad = _rows(FIRST_DAYS_Q1, core=4800.0, active=200.0)
    tampered = _build(core, bucket=_bucket(600.0), rows=rows_bad)
    checks = tampered["contributions"]["checks"]
    assert checks["household_rows_match_plan"] is False
    assert checks["household_split_is_95_5"] is False
    assert checks["core_total_matches_household_core"] is False  # 14250 vs 14400
    assert checks["active_matches_core_at_95_5"] is False  # 600 vs 约750
    assert checks["active_cash_matches_household_active"] is True  # 600 == 600
    assert tampered["contributions"]["consistent"] is False
    codes = _codes(tampered)
    assert "ratio_household_plan_mismatch" in codes
    assert "ratio_household_split_mismatch" in codes
    assert "ratio_core_total_mismatch" in codes
    assert "ratio_active_vs_core_mismatch" in codes
    assert any("不是 95/5" in w for w in tampered["warnings"])

    # 主动现金桶与记录不一致
    bucket_bad = _build(core, bucket=_bucket(500.0), rows=rows)
    assert bucket_bad["contributions"]["checks"]["active_cash_matches_household_active"] is False
    assert "ratio_active_cash_mismatch" in _codes(bucket_bad)


def test_build_overview_only_ok_books_counted_and_book_issues_are_reported():
    core = _core_snapshot(contributions=[(d, 4750.0) for d in FIRST_DAYS_Q1])
    rows = _rows(FIRST_DAYS_Q1)
    bucket = _bucket(750.0)
    books = [
        _book("A1", cash=0.0, stock=5000.0),
        _book("MISSING", status="missing", cash=0.0, stock=0.0, date=None, message="未找到"),
        _book("DUP", status="ambiguous", cash=0.0, stock=0.0, date=None, message="重复"),
        _book("BAD", status="error", cash=0.0, stock=0.0, date=None, message="坏了"),
        _book("OLD", cash=0.0, stock=1000.0, date="2025-02-14"),
        _book("NEW", status="ok", cash=500.0, stock=0.0, date=None, note="尚无净值记录"),
        _book("FROZEN", cash=500.0, stock=0.0, date="2025-03-31", frozen=True,
              promoted_at="2026-01-01"),
    ]
    ov = _build(core, bucket=bucket, rows=rows, books=books)
    active = ov["active"]
    assert active["book_stock_value"] == pytest.approx(6000.0)  # 5000 + 1000；错账本不计
    assert active["book_cash"] == pytest.approx(1000.0)  # NEW 500 + FROZEN 500
    total = 95000.0 + 750.0 + 6000.0 + 1000.0
    assert ov["overall"]["total_equity"] == pytest.approx(total)
    assert ov["overall"]["actual_amounts"]["stock"] == pytest.approx(26000.0)
    assert ov["overall"]["actual_amounts"]["cash"] == pytest.approx(25000.0 + 750.0 + 1000.0)
    by_id = {b["book_id"]: b for b in active["books"]}
    assert by_id["MISSING"]["status"] == "missing"
    assert by_id["DUP"]["status"] == "ambiguous"
    assert by_id["BAD"]["status"] == "error"
    assert by_id["OLD"]["weight_of_total"] == pytest.approx(1000.0 / total)
    assert by_id["A1"]["weight_of_total"] == pytest.approx(5000.0 / total)

    codes = _codes(ov)
    for code in (
        "active_book_missing", "active_book_ambiguous", "active_book_error",
        "active_book_stale", "active_book_not_run", "active_book_frozen",
    ):
        assert code in codes, code
    assert "active_book_not_run" in codes
    # 未运行/冻结等仍计入：NEW 与 FROZEN 的现金各 500；OLD 的旧市值 1000 按最后市值计入
    assert ov["contributions"]["consistent"] is True
    # 信息级提示（未运行）不进入 warnings；其余进入
    assert not any("尚未运行" in w for w in ov["warnings"])
    assert any("尚未运行" in n for n in ov["notes"])
    assert any("早于核心" in w for w in ov["warnings"])
    assert any("未找到" in w for w in ov["warnings"])
    assert any("重复" in w for w in ov["warnings"])
    for issue in ov["issues"]:
        assert set(issue) == {"code", "severity", "message"}
        assert issue["severity"] in {"warning", "info"}


def test_build_overview_no_capital_and_core_issues():
    core = _core_snapshot(
        s880=0.0, s300=0.0, bond=0.0, gold=0.0, cash=0.0, last=None,
        unhandled=[{"date": "2025-01-02", "type": "error", "message": "boom"}],
    )
    ov = _build(core)
    assert ov["as_of"] is None
    assert ov["overall"]["total_equity"] == 0.0
    assert ov["overall"]["actual"] == {"stock": 0.0, "bond": 0.0, "gold": 0.0, "cash": 0.0}
    assert ov["overall"]["actual_amounts"] == {
        "stock": 0.0, "bond": 0.0, "gold": 0.0, "cash": 0.0,
    }
    assert ov["overall"]["alerts"] == []
    assert ov["overall"]["within_band"] is False
    assert ov["overall"]["outside"] is False
    assert ov["core"]["internal_weights"] is None
    assert ov["accounts"]["total"]["equity"] == 0.0
    assert ov["accounts"]["core"]["share"] == 0.0
    assert ov["accounts"]["active"]["share"] == 0.0
    codes = _codes(ov)
    assert "core_not_run" in codes
    assert "core_unhandled_errors" in codes
    assert "no_capital" in codes
    assert any("尚无已处理交易日" in w for w in ov["warnings"])
    assert any("未处理错误" in w for w in ov["warnings"])
    assert any("总权益为 0" in w for w in ov["warnings"])
    assert all(issue["severity"] == "warning" for issue in ov["issues"])


# =========================================================================== D. overview 集成


def test_overview_reads_core_and_household_and_is_read_only(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to="2025-03-31")
    hh = _init_hh(core, tmp_path)
    run = _run_hh(hh, today="2025-03-31")
    assert run["active_cash_balance"] == pytest.approx(750.0)
    paper_root = tmp_path / "paper"

    hh_before = _snapshot(hh["root"])
    core_before = _snapshot(core["root"])
    ov = _overview_hh(hh, tmp_path, paper_root=paper_root)

    # 只读：家庭/核心账本逐字节不变；不创建 paper 目录
    assert _snapshot(hh["root"]) == hh_before
    assert _snapshot(core["root"]) == core_before
    assert not paper_root.exists()

    # 可严格 JSON 序列化（CLI/报告直接可 dump）
    dumped = json.dumps(ov, ensure_ascii=False, allow_nan=False)
    assert json.loads(dumped) == ov

    status = _core_status(core)
    last = status["last_equity"]
    total = last["equity"] + 750.0
    assert ov["household_id"] == "H1"
    assert ov["as_of"] == "2025-03-31"
    assert ov["primary_view"] == "overall_5_active_95_core"
    assert ov["targets"]["overall"] == {
        "stock": 0.25, "bond": 0.25, "gold": 0.25, "cash": 0.25,
    }
    # 主口径实际 = 核心分项 + 主动现金桶（现金）
    amounts = ov["overall"]["actual_amounts"]
    assert amounts["stock"] == pytest.approx(last["stock_value"])
    assert amounts["bond"] == pytest.approx(last["bond_value"])
    assert amounts["gold"] == pytest.approx(last["gold_value"])
    assert amounts["cash"] == pytest.approx(last["cash"] + 750.0)
    assert ov["overall"]["total_equity"] == pytest.approx(total)
    for cls in ("stock", "bond", "gold", "cash"):
        assert ov["overall"]["actual"][cls] == pytest.approx(amounts[cls] / total)
    assert sum(ov["overall"]["actual"].values()) == pytest.approx(1.0)

    # 15%–35% 告警与实际权重一致（股票低于 25%、现金高于 25%；是否越界如实）
    expected_alerts = {
        (cls, "below_min") for cls in ("stock", "bond", "gold", "cash")
        if ov["overall"]["actual"][cls] < 0.15
    } | {
        (cls, "above_max") for cls in ("stock", "bond", "gold", "cash")
        if ov["overall"]["actual"][cls] > 0.35
    }
    assert {(a["asset_class"], a["kind"]) for a in ov["overall"]["alerts"]} == expected_alerts
    assert ov["overall"]["within_band"] is (not expected_alerts)

    # 总权益构成对账：核心权益 + 主动现金桶
    assert ov["accounts"]["core"]["equity"] == pytest.approx(last["equity"])
    assert ov["accounts"]["active"]["equity"] == pytest.approx(750.0)
    assert ov["accounts"]["total"]["equity"] == pytest.approx(total)

    # 核心明细（drill-down）来自真实核心账本：归一化内部权重与内部目标
    assert ov["core"]["internal_weights"]["stock"] == pytest.approx(status["weights"]["stock"])
    assert ov["core"]["internal_weights"]["cash"] == pytest.approx(status["weights"]["cash"])
    assert ov["core"]["internal_targets"]["stock"] == pytest.approx(20.0 / 95.0)
    assert ov["core"]["internal_targets"]["cash"] == pytest.approx(25.0 / 95.0)
    assert ov["core"]["stock_by_code"]["510880"] == pytest.approx(
        next(h["market_value"] for h in status["holdings"] if h["code"] == "510880")
    )
    assert ov["core"]["stock_by_code"]["510300"] == pytest.approx(
        next(h["market_value"] for h in status["holdings"] if h["code"] == "510300")
    )
    assert ov["core"]["portfolio_id"] == "P1"
    assert ov["core"]["last_run_date"] == "2025-03-31"
    assert ov["core"]["trading_days"] == len(ALL_DATES)
    assert ov["core"]["unhandled_errors"] == 0

    # 主动仓只有未部署现金桶 750
    assert ov["active"]["cash_bucket"]["balance"] == pytest.approx(750.0)
    assert ov["active"]["cash_bucket"]["cumulative_contributed"] == pytest.approx(750.0)
    assert ov["active"]["cash_bucket"]["last_contribution_date"] == "2025-03-03"
    assert ov["active"]["uninvested_cash"] == pytest.approx(750.0)
    assert ov["active"]["books"] == []
    assert ov["overall"]["active_cash_uninvested"] == pytest.approx(750.0)

    # 月供 95/5 核对：核心 3 × 4750 == 家庭记录核心；主动 3 × 250 == 现金桶
    contrib = ov["contributions"]
    assert contrib["consistent"] is True
    assert all(contrib["checks"].values())
    assert contrib["core"]["count"] == 3
    assert contrib["core"]["contribution_total"] == pytest.approx(14250.0)
    assert contrib["household"]["count"] == 3
    assert contrib["household"]["core"] == pytest.approx(14250.0)
    assert contrib["household"]["active"] == pytest.approx(750.0)
    assert contrib["household"]["total"] == pytest.approx(15000.0)
    assert ov["warnings"] == []
    assert ov["issues"] == []
    assert any("主动仓现金桶" in note for note in ov["notes"])
    assert any("95% 永久核心" in note or "5% 主动" in note for note in ov["notes"])


def test_overview_core_initial_capital_is_not_counted_as_monthly_contribution(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to="2025-03-31", initial_capital=9500.0)
    hh = _init_hh(core, tmp_path)
    # 初始资金不参与 95/5 月供核对（core initial 9,500 单独列示，不要求家庭记录 95/5）
    run = _run_hh(hh, today="2025-03-31")
    assert run["contribution_count"] == 3
    assert run["active_cash_balance"] == pytest.approx(750.0)
    ov = _overview_hh(hh, tmp_path)
    contrib = ov["contributions"]
    assert contrib["consistent"] is True
    assert contrib["core"]["initial_total"] == pytest.approx(9500.0)
    assert contrib["core"]["contribution_total"] == pytest.approx(14250.0)
    assert contrib["core"]["count"] == 3
    assert contrib["household"]["core"] == pytest.approx(14250.0)
    assert contrib["household"]["active"] == pytest.approx(750.0)
    assert ov["warnings"] == []
    assert ov["overall"]["total_equity"] == pytest.approx(
        _core_status(core)["last_equity"]["equity"] + 750.0
    )


def test_overview_merges_active_books_stock_and_cash(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to="2025-03-31")
    paper_root = tmp_path / "paper"
    cfg, spec = _paper_config(tmp_path)
    a1_dir, _ = _make_paper_book(
        tmp_path, paper_root, "A1", cash=1000.0, market_value=4000.0, shares=400,
        date="2025-02-14",  # 旧于核心最新日 → stale 告警，但按最后市值计入
    )
    a2_dir, _ = _make_paper_book(
        tmp_path, paper_root, "A2", run=False, cash=1500.0,
    )
    paper_before = _snapshot(paper_root)

    hh = _init_hh(core, tmp_path, active_books=["A1", "A2"])
    run = _run_hh(hh, today="2025-03-31")
    assert run["active_cash_balance"] == pytest.approx(750.0)

    ov = _overview_hh(hh, tmp_path, paper_root=paper_root)
    assert _snapshot(paper_root) == paper_before  # 只读：不改 paper 账本
    assert json.loads(json.dumps(ov, ensure_ascii=False, allow_nan=False)) == ov

    status = _core_status(core)
    last = status["last_equity"]
    total = last["equity"] + 750.0 + 5000.0 + 1500.0
    amounts = ov["overall"]["actual_amounts"]
    assert amounts["stock"] == pytest.approx(last["stock_value"] + 4000.0)
    assert amounts["bond"] == pytest.approx(last["bond_value"])
    assert amounts["gold"] == pytest.approx(last["gold_value"])
    assert amounts["cash"] == pytest.approx(last["cash"] + 750.0 + 1000.0 + 1500.0)
    assert ov["overall"]["total_equity"] == pytest.approx(total)
    for cls in ("stock", "bond", "gold", "cash"):
        assert ov["overall"]["actual"][cls] == pytest.approx(amounts[cls] / total)
    assert sum(ov["overall"]["actual"].values()) == pytest.approx(1.0)

    by_id = {b["book_id"]: b for b in ov["active"]["books"]}
    a1 = by_id["A1"]
    assert a1["status"] == "ok"
    assert a1["date"] == "2025-02-14"
    assert a1["cash"] == pytest.approx(1000.0)
    assert a1["stock_value"] == pytest.approx(4000.0)
    assert a1["equity"] == pytest.approx(5000.0)
    assert a1["weight_of_total"] == pytest.approx(5000.0 / total)
    a2 = by_id["A2"]
    assert a2["status"] == "ok"
    assert a2["date"] is None
    assert a2["cash"] == pytest.approx(1500.0)
    assert a2["stock_value"] == 0.0
    assert a2["equity"] == pytest.approx(1500.0)
    assert a2["note"] == "尚无净值记录"

    assert ov["active"]["book_stock_value"] == pytest.approx(4000.0)
    assert ov["active"]["book_cash"] == pytest.approx(2500.0)
    assert ov["active"]["cash_total"] == pytest.approx(750.0 + 2500.0)
    assert ov["active"]["equity"] == pytest.approx(750.0 + 2500.0 + 4000.0)
    assert ov["accounts"]["active"]["equity"] == pytest.approx(7250.0)
    assert ov["overall"]["active_cash_uninvested"] == pytest.approx(750.0)
    assert ov["active"]["cash_bucket"]["balance"] == pytest.approx(750.0)

    codes = _codes(ov)
    assert "active_book_stale" in codes
    assert "active_book_not_run" in codes
    stale = next(i for i in ov["issues"] if i["code"] == "active_book_stale")
    assert stale["severity"] == "warning" and "2025-02-14" in stale["message"]
    not_run = next(i for i in ov["issues"] if i["code"] == "active_book_not_run")
    assert not_run["severity"] == "info"
    assert ov["contributions"]["consistent"] is True
    assert {c for c in codes if c.startswith("ratio_")} == set()


def test_overview_missing_and_ambiguous_books_warn_and_count_zero(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to="2025-03-31")
    paper_root = tmp_path / "paper"
    hh = _init_hh(core, tmp_path, active_books=["LATE", "MISSING", "DUP"])
    # 建账后才出现（init 只校验 id，不要求当时存在）；DUP 在两个状态目录重复
    _make_paper_book(tmp_path, paper_root, "LATE", cash=1000.0, market_value=2000.0)
    dup_dir, _ = _make_paper_book(tmp_path, paper_root, "DUP", cash=500.0, market_value=500.0)
    shutil.copytree(dup_dir, paper_root / "validated" / "DUP")
    _run_hh(hh, today="2025-03-31")
    paper_before = _snapshot(paper_root)

    ov = _overview_hh(hh, tmp_path, paper_root=paper_root)
    assert _snapshot(paper_root) == paper_before
    assert json.loads(json.dumps(ov, ensure_ascii=False, allow_nan=False)) == ov

    by_id = {b["book_id"]: b for b in ov["active"]["books"]}
    assert by_id["LATE"]["status"] == "ok"
    assert by_id["MISSING"]["status"] == "missing"
    assert by_id["DUP"]["status"] == "ambiguous"
    assert by_id["MISSING"]["equity"] == 0.0
    assert by_id["DUP"]["equity"] == 0.0
    assert by_id["DUP"]["stock_value"] == 0.0

    status = _core_status(core)
    last = status["last_equity"]
    total = last["equity"] + 750.0 + 3000.0  # LATE 3,000；MISSING/DUP 按 0
    assert ov["overall"]["total_equity"] == pytest.approx(total)
    assert ov["overall"]["actual_amounts"]["stock"] == pytest.approx(
        last["stock_value"] + 2000.0
    )
    assert ov["overall"]["actual_amounts"]["cash"] == pytest.approx(
        last["cash"] + 750.0 + 1000.0
    )
    codes = _codes(ov)
    assert "active_book_missing" in codes
    assert "active_book_ambiguous" in codes
    warnings = ov["warnings"]
    assert any("MISSING" in w and "未找到" in w for w in warnings)
    assert any("DUP" in w and "重复" in w for w in warnings)
    # 问题不阻断总览；95/5 核对仍独立成立
    assert ov["contributions"]["consistent"] is True


def test_overview_end_to_end_ratio_mismatch_when_household_ledger_not_95_5(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to="2025-03-31")
    hh = _init_hh(core, tmp_path)
    _run_hh(hh, today="2025-03-31")
    # 篡改家庭记录：每期 4800/200（96/4），并保持 active_cash 与记录一致（结构合法）
    lines = ["date,total,core_amount,active_amount"]
    lines += [f"{d},5000.0,4800.0,200.0" for d in FIRST_DAYS_Q1]
    (hh["dir"] / "contributions.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    cash_doc = _read_json(hh["dir"] / "active_cash.json")
    cash_doc["balance"] = 600.0
    cash_doc["cumulative_contributed"] = 600.0
    (hh["dir"] / "active_cash.json").write_text(
        json.dumps(cash_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    ov = _overview_hh(hh, tmp_path)
    contrib = ov["contributions"]
    checks = contrib["checks"]
    assert ov["household_id"] == "H1"
    assert checks["household_rows_match_plan"] is False
    assert checks["household_split_is_95_5"] is False
    assert checks["core_total_matches_household_core"] is False
    assert checks["active_matches_core_at_95_5"] is False
    assert checks["active_cash_matches_household_active"] is True
    assert checks["core_count_matches_household_count"] is True
    assert contrib["consistent"] is False
    assert contrib["household"]["core"] == pytest.approx(14400.0)
    assert contrib["household"]["active"] == pytest.approx(600.0)
    codes = _codes(ov)
    assert "ratio_household_plan_mismatch" in codes
    assert "ratio_household_split_mismatch" in codes
    assert "ratio_core_total_mismatch" in codes
    assert "ratio_active_vs_core_mismatch" in codes
    assert any("95/5" in w for w in ov["warnings"])
    # 总览仍展示真实合并值（主动现金桶 600 计入现金）
    assert ov["overall"]["total_equity"] == pytest.approx(
        _core_status(core)["last_equity"]["equity"] + 600.0
    )
    assert ov["overall"]["active_cash_uninvested"] == pytest.approx(600.0)

    # run 拒绝继续一份不符合月供计划（非 95/5）的账本：不推进、不静默补齐；仅追加 error
    before = _snapshot(hh["dir"])
    with pytest.raises(ValueError, match="月供计划不一致"):
        _run_hh(hh, today="2025-03-31")
    after = _snapshot(hh["dir"])
    assert {k: v for k, v in after.items() if k != "events.jsonl"} == {
        k: v for k, v in before.items() if k != "events.jsonl"
    }
    events = _read_events(hh["dir"])
    assert events[-1]["type"] == "error"
    assert "95/5" in events[-1]["message"]


def test_overview_warns_when_core_is_ahead_then_clean_after_catch_up(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to="2025-04-30", dates=APR_DATES)
    hh = _init_hh(core, tmp_path)
    _run_hh(hh, date="2025-03-31", today="2025-03-31")

    ov = _overview_hh(hh, tmp_path)
    assert ov["as_of"] == "2025-04-30"
    contrib = ov["contributions"]
    assert contrib["core"]["count"] == 4
    assert contrib["household"]["count"] == 3
    assert contrib["core"]["contribution_total"] == pytest.approx(19000.0)
    assert contrib["household"]["core"] == pytest.approx(14250.0)
    assert contrib["household"]["active"] == pytest.approx(750.0)
    checks = contrib["checks"]
    assert checks["core_count_matches_household_count"] is False
    assert checks["core_total_matches_household_core"] is False
    assert checks["active_matches_core_at_95_5"] is False
    assert checks["household_split_is_95_5"] is True
    assert contrib["consistent"] is False
    codes = _codes(ov)
    assert {"ratio_core_count_mismatch", "ratio_core_total_mismatch"} <= set(codes)
    assert any("次数 4" in w and "3" in w for w in ov["warnings"])

    # 家庭补跑到 04-30（22 个核心交易日 → 分 3 段）：4 月首个交易日 04-01 入账一次
    catch1 = _run_hh(hh, date="2025-04-14", today="2025-04-14")
    assert catch1["trading_days"] == 10
    assert [c["date"] for c in catch1["contributions"]] == ["2025-04-01"]
    assert catch1["active_cash_balance"] == pytest.approx(1000.0)
    catch2 = _run_hh(hh, date="2025-04-28", today="2025-04-28")
    assert catch2["trading_days"] == 10
    assert catch2["contribution_count"] == 0
    catch3 = _run_hh(hh, date="2025-04-30", today="2025-04-30")
    assert catch3["trading_days"] == 2
    assert catch3["contribution_count"] == 0
    assert catch3["active_cash_balance"] == pytest.approx(1000.0)
    ov2 = _overview_hh(hh, tmp_path)
    assert ov2["contributions"]["consistent"] is True
    assert all(ov2["contributions"]["checks"].values())
    assert ov2["warnings"] == []
    assert _codes(ov2) == []
    assert [r["date"] for r in _contrib_rows(hh["dir"])] == FIRST_DAYS_Q1_APR


def test_overview_core_not_run_initial_capital_and_unhandled_errors(tmp_path):
    # 1) 核心未运行、初始资金 0：总权益 0，不编造权重/告警
    core = _build_core(tmp_path / "permanent", run_to=None, initial_capital=0.0)
    hh = _init_hh(core, tmp_path)
    ov = _overview_hh(hh, tmp_path)
    assert ov["as_of"] is None
    assert ov["overall"]["total_equity"] == 0.0
    assert ov["overall"]["actual"] == {"stock": 0.0, "bond": 0.0, "gold": 0.0, "cash": 0.0}
    assert ov["overall"]["alerts"] == []
    assert ov["overall"]["within_band"] is False
    assert "core_not_run" in _codes(ov)
    assert "no_capital" in _codes(ov)
    assert ov["core"]["internal_weights"] is None
    assert ov["core"]["last_equity_date"] is None
    assert json.loads(json.dumps(ov, ensure_ascii=False, allow_nan=False)) == ov

    # 2) 核心未运行但有核心层初始资金 9,500：按 state.cash 计为现金 → 股票/债/金低于 15%
    core2 = _build_core(
        tmp_path / "permanent_init_only", run_to=None, initial_capital=9500.0
    )
    hh2 = _init_hh(core2, tmp_path, hid="H2")
    ov2 = _overview_hh(hh2, tmp_path)
    assert ov2["as_of"] is None
    assert ov2["overall"]["total_equity"] == pytest.approx(9500.0)
    assert ov2["overall"]["actual"]["cash"] == pytest.approx(1.0)
    assert ov2["overall"]["actual"]["stock"] == 0.0
    alerts = {(a["asset_class"], a["kind"]) for a in ov2["overall"]["alerts"]}
    assert alerts == {
        ("stock", "below_min"), ("bond", "below_min"),
        ("gold", "below_min"), ("cash", "above_max"),
    }
    assert "core_not_run" in _codes(ov2)
    assert "no_capital" not in _codes(ov2)

    # 3) 核心存在未处理 error 事件：总览/状态/后续 run 都可见，不静默当完整
    core3 = _build_core(tmp_path / "permanent_error", run_to="2025-03-31")
    hh3 = _init_hh(core3, tmp_path, hid="H3")
    with pytest.raises(ValueError):
        core3["run"](date="2025-01-04")  # 非交易日 → 核心写一条 error，不推进
    assert len(_core_status(core3)["unhandled_errors"]) == 1

    result = _run_hh(hh3, today="2025-03-31")
    assert result["core_unhandled_errors"] == 1  # 不阻塞，但明确暴露
    assert result["unhandled_errors"] == 0
    ov3 = _overview_hh(hh3, tmp_path)
    issue = next(i for i in ov3["issues"] if i["code"] == "core_unhandled_errors")
    assert issue["severity"] == "warning"
    assert "未处理错误" in issue["message"]
    assert ov3["core"]["unhandled_errors"] == 1
    info = _status_hh(hh3)
    assert info["core"]["unhandled_errors"] == 1
    assert any("未处理错误" in w for w in info["warnings"])


# =========================================================================== E. status


def test_status_shows_plan_cash_pending_errors_and_is_read_only(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to="2025-02-14")
    core_dates = [d for d in ALL_DATES if d <= "2025-02-14"]
    all_after_jan = [d for d in core_dates if d > "2025-01-31"]
    hh = _init_hh(core, tmp_path, active_books=["A1"])
    _run_hh(hh, date="2025-01-31", today="2025-01-31")
    before = _snapshot(hh["root"])

    info = _status_hh(hh)
    assert _snapshot(hh["root"]) == before  # 只读
    assert info["schema"] == household.STATUS_SCHEMA
    assert info["household_id"] == "H1"
    assert info["plan"]["core_amount"] == 4750.0
    assert info["plan"]["active_amount"] == 250.0
    assert info["household"]["core_portfolio"] == "P1"
    assert info["household"]["active_books"] == ["A1"]
    assert info["active_cash"]["balance"] == pytest.approx(250.0)
    assert info["active_cash"]["last_run_date"] == "2025-01-31"
    assert info["active_cash"]["last_contribution_date"] == "2025-01-02"
    contrib = info["contributions"]
    assert contrib["count"] == 1
    assert contrib["total"] == pytest.approx(5000.0)
    assert contrib["core_amount"] == pytest.approx(4750.0)
    assert contrib["active_amount"] == pytest.approx(250.0)
    assert contrib["first_date"] == "2025-01-02"
    assert contrib["last_date"] == "2025-01-02"
    assert contrib["rows"] == [
        {"date": "2025-01-02", "total": 5000.0, "core_amount": 4750.0, "active_amount": 250.0}
    ]
    # status 与 overview 共用同一套 95/5 核对：核心已记 2 期（9,500）而家庭只 1 期（4,750）
    assert contrib["core"]["count"] == 2
    assert contrib["core"]["contribution_total"] == pytest.approx(9500.0)
    assert contrib["household"]["count"] == 1
    assert contrib["household"]["core"] == pytest.approx(4750.0)
    assert contrib["household"]["active"] == pytest.approx(250.0)
    assert contrib["checks"] == {
        "core_total_matches_household_core": False,
        "core_count_matches_household_count": False,
        "household_rows_match_plan": True,
        "household_split_is_95_5": True,
        "active_matches_core_at_95_5": False,
        "core_monthly_equals_plan": True,
        "active_cash_matches_household_active": True,
    }
    assert contrib["consistent"] is False
    assert info["core"]["portfolio_id"] == "P1"
    assert info["core"]["last_run_date"] == "2025-02-14"
    assert info["core"]["last_equity_date"] == "2025-02-14"
    assert info["core"]["trading_days"] == len(core_dates)
    assert info["core"]["contribution_count"] == 2
    assert info["core"]["contribution_total"] == pytest.approx(9500.0)
    assert info["core"]["initial_total"] == 0.0
    assert info["core"]["unhandled_errors"] == 0

    pending = info["pending"]
    assert pending["dates"] == all_after_jan
    assert pending["count"] == len(all_after_jan)
    assert pending["next_contribution_dates"] == ["2025-02-03"]
    assert pending["up_to_date"] is False
    assert info["up_to_date"] is False
    assert info["unhandled_errors"] == []
    codes = _codes(info)
    assert {"ratio_core_total_mismatch", "ratio_core_count_mismatch",
            "ratio_active_vs_core_mismatch"} <= set(codes)
    assert all(issue["severity"] == "warning" for issue in info["issues"])
    assert any("9,500.00" in w and "4,750.00" in w for w in info["warnings"])
    assert any("95/5" in w for w in info["warnings"])
    assert [e["type"] for e in info["events_tail"]] == ["init", "run"]
    assert json.loads(json.dumps(info, ensure_ascii=False, allow_nan=False)) == info

    # 追上核心（02-03 ~ 02-14 恰 10 天）后 up_to_date；error 后未处理错误可见
    _run_hh(hh, date="2025-02-14", today="2025-02-14")
    with pytest.raises(ValueError, match="早于家庭账本上次运行日"):
        _run_hh(hh, date="2025-01-17")
    info2 = _status_hh(hh)
    assert info2["up_to_date"] is True
    assert info2["pending"]["dates"] == []
    assert info2["pending"]["next_contribution_dates"] == []
    assert info2["contributions"]["count"] == 2
    assert info2["contributions"]["consistent"] is True
    assert all(info2["contributions"]["checks"].values())
    assert info2["active_cash"]["balance"] == pytest.approx(500.0)
    assert info2["active_cash"]["last_run_date"] == "2025-02-14"
    assert len(info2["unhandled_errors"]) == 1
    assert info2["unhandled_errors"][0]["type"] == "error"
    # 95/5 告警随补齐消失；只剩家庭未处理 error 的提示
    assert _codes(info2) == ["household_unhandled_errors"]
    assert any("未处理错误" in w for w in info2["warnings"])
    assert info2["events_tail"][-1]["type"] == "error"


def test_status_after_init_before_core_run(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to=None)
    hh = _init_hh(core, tmp_path)
    before = _snapshot(hh["root"])
    info = _status_hh(hh)
    assert _snapshot(hh["root"]) == before
    assert info["up_to_date"] is True
    assert info["pending"] == {
        "dates": [],
        "next_contribution_dates": [],
        "count": 0,
        "up_to_date": True,
    }
    assert info["core"]["last_run_date"] is None
    assert info["active_cash"]["balance"] == 0.0
    assert info["contributions"]["count"] == 0
    assert info["contributions"]["first_date"] is None
    assert info["contributions"]["last_date"] is None
    # 核心尚未首跑：status 也明确告警 core_not_run（不应静默显示“已追上核心”）
    assert _codes(info) == ["core_not_run"]
    assert any("尚无已处理交易日" in w for w in info["warnings"])
    assert info["contributions"]["consistent"] is True
    assert info["core"]["contribution_count"] == 0
    assert info["core"]["contribution_total"] == 0.0
    assert [e["type"] for e in info["events_tail"]] == ["init"]
    assert json.loads(json.dumps(info, ensure_ascii=False, allow_nan=False)) == info


def test_status_warns_when_core_ahead_and_clears_after_catch_up(tmp_path, capsys):
    """回归：核心领先（4 期 19,000）而家庭仅 3 期（14,250）时 status 必须告警 95/5 不一致。"""
    core = _build_core(tmp_path / "permanent", run_to="2025-04-30", dates=APR_DATES)
    hh = _init_hh(core, tmp_path)
    _run_hh(hh, date="2025-03-31", today="2025-03-31")
    before = _snapshot(hh["root"])

    info = _status_hh(hh)
    assert _snapshot(hh["root"]) == before  # 只读
    assert info["core"]["last_run_date"] == "2025-04-30"
    assert info["core"]["contribution_count"] == 4
    assert info["core"]["contribution_total"] == pytest.approx(19000.0)
    contrib = info["contributions"]
    assert contrib["count"] == 3
    assert contrib["core_amount"] == pytest.approx(14250.0)
    assert contrib["active_amount"] == pytest.approx(750.0)
    assert contrib["core"]["count"] == 4
    assert contrib["core"]["contribution_total"] == pytest.approx(19000.0)
    assert contrib["household"]["count"] == 3
    assert contrib["household"]["core"] == pytest.approx(14250.0)
    assert contrib["household"]["active"] == pytest.approx(750.0)
    checks = contrib["checks"]
    assert checks["core_total_matches_household_core"] is False
    assert checks["core_count_matches_household_count"] is False
    assert checks["active_matches_core_at_95_5"] is False
    assert checks["household_split_is_95_5"] is True
    assert contrib["consistent"] is False
    assert info["unhandled_errors"] == []

    codes = _codes(info)
    assert {"ratio_core_total_mismatch", "ratio_core_count_mismatch",
            "ratio_active_vs_core_mismatch"} <= set(codes)
    assert info["warnings"] == [issue["message"] for issue in info["issues"]]
    assert any("次数 4" in w and "3" in w for w in info["warnings"])
    assert any("19,000.00" in w and "14,250.00" in w for w in info["warnings"])
    # 待补跑信息照常：4 月 22 个核心交易日，下次入账日 04-01
    assert info["up_to_date"] is False
    assert info["pending"]["count"] == len(APR_DATES) - len(ALL_DATES)
    assert info["pending"]["next_contribution_dates"] == ["2025-04-01"]
    assert json.loads(json.dumps(info, ensure_ascii=False, allow_nan=False)) == info
    # CLI 同样把 95/5 不一致打印为“不一致（见警告）”+ 警告行（不只显示 pending）
    rc = _cli(
        "status", "--id", hh["hid"],
        "--household-root", str(hh["root"]), "--permanent-root", str(core["root"]),
    )
    out = capsys.readouterr()
    assert rc == 0, out.err
    assert "核心月供记录" in out.out and "19,000.00" in out.out
    assert "月供 95/5 核对" in out.out and "不一致（见警告）" in out.out
    assert "警告：" in out.out and "19,000.00" in out.out
    assert "4,750.00" in out.out and "14,250.00" in out.out

    # 补齐 4 月首日（04-01）后 95/5 告警即清除；交易日尚有余量但比例已一致
    _run_hh(hh, date="2025-04-14", today="2025-04-14")
    mid = _status_hh(hh)
    assert mid["contributions"]["count"] == 4
    assert mid["contributions"]["consistent"] is True
    assert all(mid["contributions"]["checks"].values())
    assert mid["warnings"] == []
    assert mid["issues"] == []
    assert mid["unhandled_errors"] == []
    assert mid["up_to_date"] is False  # 仍有 04-15 ~ 04-30 待补，但月供比例已一致
    assert mid["core"]["contribution_count"] == 4
    assert mid["core"]["contribution_total"] == pytest.approx(19000.0)
    assert mid["active_cash"]["balance"] == pytest.approx(1000.0)
    rc = _cli(
        "status", "--id", hh["hid"],
        "--household-root", str(hh["root"]), "--permanent-root", str(core["root"]),
    )
    out = capsys.readouterr()
    assert rc == 0, out.err
    assert "月供 95/5 核对" in out.out and "一致" in out.out
    assert "警告：" not in out.out

    # 全部追上后 pending 清空，warnings 仍为空
    _run_hh(hh, date="2025-04-28", today="2025-04-28")
    _run_hh(hh, date="2025-04-30", today="2025-04-30")
    done = _status_hh(hh)
    assert done["up_to_date"] is True
    assert done["pending"]["count"] == 0
    assert done["contributions"]["consistent"] is True
    assert done["warnings"] == []
    assert done["issues"] == []
    assert done["active_cash"]["balance"] == pytest.approx(1000.0)


def test_overview_exposes_unhandled_household_errors(tmp_path):
    core = _build_core(tmp_path / "permanent", run_to="2025-03-31")
    hh = _init_hh(core, tmp_path)
    _run_hh(hh, today="2025-03-31")
    with pytest.raises(ValueError, match="早于家庭账本上次运行日"):
        _run_hh(hh, date="2025-02-14")  # 回退失败 → 家庭 events 追加一条 error

    ov = _overview_hh(hh, tmp_path)
    assert ov["household_unhandled_errors"] == 1
    issue = next(i for i in ov["issues"] if i["code"] == "household_unhandled_errors")
    assert issue["severity"] == "warning"
    assert "1 条未处理错误事件" in issue["message"]
    assert any("家庭账本有 1 条未处理错误事件" in w for w in ov["warnings"])
    # 月供 95/5 仍一致（错误不影响已入账记录）；错误单独作为 warning 暴露
    assert ov["contributions"]["consistent"] is True
    assert ov["warnings"] == [issue["message"]]
    assert json.loads(json.dumps(ov, ensure_ascii=False, allow_nan=False)) == ov
    # status 用同一 code、同一 message
    info = _status_hh(hh)
    assert [i for i in info["issues"] if i["code"] == "household_unhandled_errors"] == [issue]


# =========================================================================== F. CLI


def _cli(*args):
    return household.run(list(args))


def test_cli_end_to_end_and_error_codes(tmp_path, capsys):
    core = _build_core(tmp_path / "permanent", run_to="2025-03-31")
    paper_root = tmp_path / "paper"
    _make_paper_book(tmp_path, paper_root, "A1", cash=1000.0, market_value=4000.0)
    hh_root = tmp_path / "household"
    common = [
        "--household-root", str(hh_root),
        "--permanent-root", str(core["root"]),
    ]

    parser = household.build_parser()
    sub_actions = [
        action for action in parser._actions if action.dest == "command"
    ]
    assert sub_actions and set(sub_actions[0].choices) == {
        "init", "run", "status", "overview",
    }
    help_text = parser.format_help()
    for token in ("init", "run", "status", "overview", "5% 主动", "95% 核心"):
        assert token in help_text, token
    for subcommand in ("init", "run", "status", "overview"):
        subparser = sub_actions[0].choices[subcommand]
        assert subparser.format_help()  # 不因 help 字符串里的 % 崩溃

    rc = _cli(
        "init", "--id", "H1", "--core-portfolio", "P1", "--start-date", "20250102",
        "--monthly-total", "5000", "--core-share", "0.95",
        "--active-book", "A1", "--paper-root", str(paper_root),
        "--today", "2026-12-21", *common,
    )
    out = capsys.readouterr()
    assert rc == 0, out.err
    assert "H1" in out.out and "已创建" in out.out
    assert "4,750.00" in out.out and "250.00" in out.out
    assert (hh_root / "H1" / "household.json").is_file()

    # 不会自动向旧 paper 账本注入 250
    paper_before = _snapshot(paper_root)

    rc = _cli("run", "--id", "H1", "--date", "20250331", "--today", "2025-03-31", *common)
    out = capsys.readouterr()
    assert rc == 0, out.err
    assert "运行完成" in out.out
    assert "2025-01-02" in out.out and "2025-03-31" in out.out
    assert "4,750.00" in out.out and "250.00" in out.out
    assert "750.00" in out.out
    assert "2025-02-03" in out.out and "2025-03-03" in out.out
    assert _snapshot(paper_root) == paper_before
    assert _read_json(hh_root / "H1" / "active_cash.json")["balance"] == pytest.approx(750.0)

    rc = _cli("run", "--id", "H1", "--date", "20250331", *common)
    out = capsys.readouterr()
    assert rc == 0, out.err
    assert "无操作" in out.out
    assert "2025-03-31" in out.out

    rc = _cli("status", "--id", "H1", *common)
    out = capsys.readouterr()
    assert rc == 0, out.err
    for token in (
        "家庭账本 H1", "月供计划", "4,750.00", "250.00", "主动现金桶", "750.00",
        "已追上核心", "核心月供记录", "14,250.00", "月供 95/5 核对",
    ):
        assert token in out.out, token

    before = _snapshot(hh_root)
    core_before = _snapshot(core["root"])
    rc = _cli(
        "overview", "--id", "H1", "--paper-root", str(paper_root), *common,
    )
    out = capsys.readouterr()
    assert rc == 0, out.err
    for token in (
        "家庭总览 H1", "主口径：5% 主动 + 95% 永久核心", "整体目标",
        "股票 25.00%", "债券 25.00%", "黄金 25.00%", "现金 25.00%",
        "整体实际", "主动现金桶", "核心内部归一化权重", "月供 95/5 核对",
        "15%–35%",
    ):
        assert token in out.out, token
    assert _snapshot(hh_root) == before
    assert _snapshot(core["root"]) == core_before

    # 错误：不存在的家庭账本 → 2 + 错误：... 到 stderr
    rc = _cli("status", "--id", "NOPE", *common)
    out = capsys.readouterr()
    assert rc == 2
    assert "错误：" in out.err and "不存在" in out.err
    rc = _cli(
        "init", "--id", "H2", "--core-portfolio", "P1", "--start-date", "2025-01-03",
        "--today", "2026-12-21", *common,
    )
    out = capsys.readouterr()
    assert rc == 2
    assert "错误：" in out.err and "start_date" in out.err
    assert not (hh_root / "H2").exists()


def test_cli_run_error_returns_2_and_writes_single_error_event(tmp_path, capsys):
    core = _build_core(tmp_path / "permanent", run_to="2025-01-31")
    hh_root = tmp_path / "household"
    common = [
        "--household-root", str(hh_root),
        "--permanent-root", str(core["root"]),
    ]
    assert _cli(
        "init", "--id", "H1", "--core-portfolio", "P1", "--start-date", "20250102",
        "--today", "2026-12-21", *common,
    ) == 0
    capsys.readouterr()
    rc = _cli("run", "--id", "H1", "--date", "20250331", "--today", "2025-03-31", *common)
    out = capsys.readouterr()
    assert rc == 2
    assert "错误：" in out.err
    assert "尚未被核心账本" in out.err
    events = _read_events(hh_root / "H1")
    assert [e["type"] for e in events] == ["init", "error"]
    assert _read_json(hh_root / "H1" / "active_cash.json")["last_run_date"] is None
