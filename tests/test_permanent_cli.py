"""Task 4 账本 IO / CLI 测试（全部离线：tmp_path + 注入 fake 数据加载器）。

不联网、不写真实 ``data/portfolio``；缓存 CSV 只写到 ``tmp_path``。
覆盖：init / run / status / ack-error、文件 schema、幂等字节不变、首跑无上限、
后续补跑 10 天上限、错误事件恰好一条 + 不推进、qfq 锚点、现金收益覆盖/回退、
严格 ``--source cache`` 不触网、锁与启动一致性、CLI 端到端。
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from bubble import fund_data, permanent, sources

BASES = {"510880": 1.0, "510300": 4.0, "511010": 10.0, "518880": 5.0}
ALL_DATES = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2025-01-02", "2025-03-31")]


# --------------------------------------------------------------------------- helpers


def _index_frame(dates, *, level=3000.0):
    dates = list(dates)
    return pd.DataFrame(
        {
            "date": pd.to_datetime(dates),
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
        }
    )


def _etf_frame(dates, *, base=1.0, drift=0.001, volume=100_000.0, tradestatus=1):
    rows = []
    prev_close = base
    for i, day in enumerate(dates):
        open_price = base * (1.0 + drift) ** i
        close_price = open_price * 1.0005
        rows.append(
            {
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
            }
        )
        prev_close = close_price
    return pd.DataFrame(rows)


def _dataset(dates=None):
    dates = list(dates or ALL_DATES)
    index = _index_frame(dates)
    etfs = {code: _etf_frame(dates, base=base) for code, base in BASES.items()}
    return index, etfs


def _fetchers(index, etfs, calls=None):
    def index_fetcher(code, start, end, *, source, refresh, cache_dir):
        if calls is not None:
            calls.append(("index", code, start, end, source, refresh, cache_dir))
        return index.copy()

    def etf_fetcher(code, start, end, *, source, refresh, cache_dir):
        if calls is not None:
            calls.append(("etf", code, start, end, source, refresh, cache_dir))
        return etfs[code].copy()

    return index_fetcher, etf_fetcher


def _setup_ledger(tmp_path, *, start_date="2025-01-02", initial_capital=0.0, dates=None):
    index, etfs = _dataset(dates)
    calls = []
    index_fetcher, etf_fetcher = _fetchers(index, etfs, calls)
    root = tmp_path / "permanent"
    init = permanent.init_portfolio(
        root,
        "P1",
        start_date=start_date,
        initial_capital=initial_capital,
        today=start_date,
    )
    return {
        "root": root,
        "dir": root / "P1",
        "index": index,
        "etfs": etfs,
        "calls": calls,
        "index_fetcher": index_fetcher,
        "etf_fetcher": etf_fetcher,
        "init": init,
    }


def _run(env, tmp_path, **kwargs):
    kwargs.setdefault("today", "2025-03-31")
    kwargs.setdefault("index_fetcher", env["index_fetcher"])
    kwargs.setdefault("etf_fetcher", env["etf_fetcher"])
    kwargs.setdefault("cash_yield_path", tmp_path / "cash_yield_missing.csv")
    return permanent.run_portfolio(env["root"], "P1", **kwargs)


def _events(ledger_dir):
    path = Path(ledger_dir) / "events.jsonl"
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _snapshot(ledger_dir):
    return {
        p.name: p.read_bytes() for p in sorted(Path(ledger_dir).iterdir()) if p.is_file()
    }


def _read_csv(path):
    return pd.read_csv(path)


def _write_cache(cache_dir, dates=None, etfs=None, *, index=None):
    dates = list(dates or ALL_DATES)
    if index is None:
        index, default_etfs = _dataset(dates)
    else:
        default_etfs = _etf_frame(dates)
    etfs = etfs or {code: _etf_frame(dates, base=base) for code, base in BASES.items()}
    index_path = Path(cache_dir) / "index" / "sh000001.csv"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index.to_csv(index_path, index=False)
    etf_dir = Path(cache_dir) / "etf_bs"
    etf_dir.mkdir(parents=True, exist_ok=True)
    for code in BASES:
        etfs[code].to_csv(etf_dir / f"sh{code}.csv", index=False)
    return cache_dir


# --------------------------------------------------------------------------- init


def test_init_creates_files_schema(tmp_path):
    root = tmp_path / "permanent"
    result = permanent.init_portfolio(
        root, "P1", start_date="20250102", initial_capital=9500.0, today="2025-01-02"
    )
    ledger = root / "P1"
    for name in (
        "portfolio.json",
        "state.json",
        "equity.csv",
        "trades.csv",
        "orders.csv",
        "cashflows.csv",
        "events.jsonl",
    ):
        assert (ledger / name).is_file(), name
    assert not (ledger / ".lock").exists()  # 锁只在写操作期间短暂存在
    assert result["portfolio_id"] == "P1"
    assert result["start_date"] == "2025-01-02"
    assert result["initial_capital"] == 9500.0
    assert Path(result["portfolio_dir"]) == ledger
    assert result["config"]["initial_capital"] == 9500.0
    assert result["config"]["monthly_total"] == 5000.0

    payload = json.loads((ledger / "portfolio.json").read_text(encoding="utf-8"))
    assert payload["schema"] == permanent.PORTFOLIO_SCHEMA
    assert payload["portfolio_id"] == "P1"
    assert payload["start_date"] == "2025-01-02"
    assert payload["created_date"] == "2025-01-02"
    assert payload["last_run_date"] is None
    assert payload["trading_days"] == 0
    assert payload["qfq_anchors"] == {}
    assert payload["cash_yield_source"] is None
    assert payload["cash_yield_fallback_annual_yield"] == 0.015
    assert set(payload["config"]) == {
        "total_targets",
        "core_share",
        "band_low",
        "band_high",
        "max_wait_months",
        "monthly_total",
        "cash_fallback_annual_yield",
        "index_code",
        "etf_codes",
        "initial_capital",
    }
    assert payload["config"]["monthly_total"] == 5000.0

    state = json.loads((ledger / "state.json").read_text(encoding="utf-8"))
    assert state == {
        "cash": 9500.0,
        "positions": {code: [] for code in permanent.ETF_CODES},
        "pending_orders": [],
        "months_outside_band": 0,
    }

    assert (ledger / "equity.csv").read_text(encoding="utf-8").strip() == ",".join(
        permanent.LEDGER_EQUITY_COLUMNS
    )
    assert (ledger / "trades.csv").read_text(encoding="utf-8").strip() == ",".join(
        permanent.TRADE_COLUMNS
    )
    assert (ledger / "orders.csv").read_text(encoding="utf-8").strip() == ",".join(
        permanent.ORDER_COLUMNS
    )
    assert (ledger / "cashflows.csv").read_text(encoding="utf-8").strip() == ",".join(
        permanent.CASHFLOW_COLUMNS
    )
    assert (ledger / "events.jsonl").read_bytes() == b""
    # 真实 data/portfolio 未被创建/改动
    assert not (permanent.PROJECT_ROOT / "data" / "portfolio" / "permanent" / "P1").exists()


@pytest.mark.parametrize(
    "portfolio_id",
    ["", " P1", "bad id", "../x", "_bad", "a" * 65, "P.1", "中文"],
)
def test_init_rejects_bad_portfolio_id(tmp_path, portfolio_id):
    with pytest.raises(ValueError, match="portfolio_id|账本"):
        permanent.init_portfolio(
            tmp_path / "perm", portfolio_id, start_date="2025-01-02", today="2025-01-02"
        )
    assert not (tmp_path / "perm" / portfolio_id).exists()


@pytest.mark.parametrize("start_date", [None, "", "not-a-date", "2025-13-40", "20250102x"])
def test_init_rejects_bad_start_date(tmp_path, start_date):
    with pytest.raises(ValueError):
        permanent.init_portfolio(
            tmp_path / "perm", "P1", start_date=start_date, today="2025-01-02"
        )


@pytest.mark.parametrize("capital", [-1.0, float("nan"), float("inf"), True, "100"])
def test_init_rejects_bad_initial_capital(tmp_path, capital):
    with pytest.raises(ValueError):
        permanent.init_portfolio(
            tmp_path / "perm",
            "P1",
            start_date="2025-01-02",
            initial_capital=capital,
            today="2025-01-02",
        )


def test_init_rejects_duplicate_and_missing_config(tmp_path):
    root = tmp_path / "perm"
    permanent.init_portfolio(root, "P1", start_date="2025-01-02", today="2025-01-02")
    before = _snapshot(root / "P1")
    with pytest.raises(ValueError, match="已存在|拒绝覆盖"):
        permanent.init_portfolio(root, "P1", start_date="2025-01-03", today="2025-01-03")
    assert _snapshot(root / "P1") == before
    with pytest.raises(FileNotFoundError):
        permanent.init_portfolio(
            root,
            "P2",
            start_date="2025-01-02",
            config_path=tmp_path / "no_such_config.json",
        )
    assert not (root / "P2").exists()


def test_init_custom_config_snapshot_and_date_normalization(tmp_path):
    cfg = json.loads(permanent.DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    cfg["monthly_total"] = 6000.0
    cfg["cash_fallback_annual_yield"] = 0.02
    path = tmp_path / "cfg.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    root = tmp_path / "perm"
    result = permanent.init_portfolio(
        root,
        "fund-A_1",
        start_date="2025-01-15",
        config_path=path,
        initial_capital=10000,
        today="2026-12-21",
    )
    assert result["created_date"] == "2026-12-21"
    payload = json.loads((root / "fund-A_1" / "portfolio.json").read_text(encoding="utf-8"))
    assert payload["config"]["monthly_total"] == 6000.0
    assert payload["config"]["cash_fallback_annual_yield"] == 0.02
    assert payload["config"]["initial_capital"] == 10000.0
    assert payload["start_date"] == "2025-01-15"
    state = json.loads((root / "fund-A_1" / "state.json").read_text(encoding="utf-8"))
    assert state["cash"] == 10000.0


# --------------------------------------------------------------------------- run: first run / catch-up


def test_first_run_backfills_from_start_through_target_without_cap(tmp_path):
    env = _setup_ledger(tmp_path, start_date="2025-01-15")
    first_expected = "2025-01-15"
    processed = [d for d in ALL_DATES if first_expected <= d <= "2025-02-28"]
    assert len(processed) > 10  # > 补跑上限，但首跑不受限
    result = _run(env, tmp_path, date="20250228", source="auto")
    assert result["noop"] is False
    assert result["dates"] == processed
    assert result["last_run_date"] == "2025-02-28"
    assert result["trading_days"] == len(processed)
    assert result["target_covered"] is True
    assert result["requested_date"] == "2025-02-28"
    assert result["data_end"] == "2025-02-28"

    # 指数先取；ETF 端点归一化到指数交易日（首日=start_date 后首个指数日，末日=目标日）
    kinds = [c[0] for c in env["calls"]]
    assert kinds[0] == "index"
    assert kinds.count("index") == 1
    etf_calls = [c for c in env["calls"] if c[0] == "etf"]
    assert [c[1] for c in etf_calls] == list(permanent.ETF_CODES)
    for call in etf_calls:
        assert call[2] == first_expected
        assert call[3] == "2025-02-28"
        assert call[4] == "auto"
        assert call[5] is False

    # 贡献日：首月=start_date 规则（01-15，非 1 月首个交易日），其后=每月首个指数交易日
    cfs = _read_csv(env["dir"] / "cashflows.csv")
    assert list(cfs["date"]) == ["2025-01-15", "2025-02-03"]
    assert list(cfs["kind"]) == ["contribution", "contribution"]
    assert list(cfs["amount"]) == [4750.0, 4750.0]
    assert result["contributions"] == 9500.0
    assert result["cashflows"] == [
        {"date": "2025-01-15", "kind": "contribution", "amount": 4750.0},
        {"date": "2025-02-03", "kind": "contribution", "amount": 4750.0},
    ]

    payload = json.loads((env["dir"] / "portfolio.json").read_text(encoding="utf-8"))
    assert payload["last_run_date"] == "2025-02-28"
    assert payload["trading_days"] == len(processed)
    assert set(payload["qfq_anchors"]) == set(permanent.ETF_CODES)
    for code in permanent.ETF_CODES:
        anchor = payload["qfq_anchors"][code]
        assert anchor["date"] == "2025-02-28"
        assert anchor["close_qfq"] == pytest.approx(
            float(env["etfs"][code].set_index("date").loc["2025-02-28", "close"])
        )

    eq = _read_csv(env["dir"] / "equity.csv")
    assert list(eq.columns) == list(permanent.LEDGER_EQUITY_COLUMNS)
    assert list(eq["date"]) == processed
    assert len(eq) == result["trading_days"]
    # 权益 = 现金 + 三类市值；权重合计 1（权益 > 0）
    last = eq.iloc[-1]
    assert last["equity"] == pytest.approx(
        last["cash"] + last["stock_value"] + last["bond_value"] + last["gold_value"]
    )
    assert (
        last["stock_weight"]
        + last["bond_weight"]
        + last["gold_weight"]
        + last["cash_weight"]
        == pytest.approx(1.0)
    )
    # 首日 rate=0；之后按自然日间隔计息（fallback 1.5%）
    assert eq.iloc[0]["cash_yield"] == 0.0
    assert (eq["cash_yield"] > 0).any()
    # 首次月末（2025-01-31，processed 第 13 天）才检查；首月建仓期可能越界
    assert list(eq["months_outside_band"][:12]) == [0] * 12
    assert list(eq["months_outside_band"])[-1] == result["months_outside_band"]

    events = _events(env["dir"])
    assert sum(1 for e in events if e["type"] == "run") == 1
    run_event = [e for e in events if e["type"] == "run"][0]
    assert run_event["date"] == "2025-02-28"
    assert run_event["from_date"] is None
    assert run_event["to_date"] == "2025-02-28"
    assert run_event["days"] == len(processed)
    assert run_event["cash_yield_source"] == "fallback"
    assert run_event["target_covered"] is True
    assert run_event["from_date"] is None and run_event["trading_days"] == len(processed)
    assert result["cash_yield_source"] == "fallback"


def test_second_run_catchup_and_ten_day_cap(tmp_path):
    env = _setup_ledger(tmp_path)
    _run(env, tmp_path, date="20250228")
    env["calls"].clear()
    # 3 个交易日补跑（03-03/03-04/03-05），03-03 为 3 月首个指数交易日 -> 贡献 4750
    result = _run(env, tmp_path, date="20250305")
    assert result["dates"] == ["2025-03-03", "2025-03-04", "2025-03-05"]
    assert result["trading_days"] == len([d for d in ALL_DATES if d <= "2025-02-28"]) + 3
    assert result["contributions"] == 4750.0
    assert result["target_covered"] is True
    first_etf = [c for c in env["calls"] if c[0] == "etf"][0]
    assert first_etf[2] == "2025-01-02"  # 每次以起始交易日为左端，最大化缓存命中
    assert first_etf[3] == "2025-03-05"

    before = _snapshot(env["dir"])
    events_before = len(_events(env["dir"]))
    # 目标超过 10 个交易日：03-06 起第 11 个交易日是 03-20
    eleventh = [d for d in ALL_DATES if d > "2025-03-05"][10]
    with pytest.raises(ValueError, match="超过单次补跑上限 10 天"):
        _run(env, tmp_path, date=eleventh)
    after = _snapshot(env["dir"])
    # 仅 events.jsonl 追加恰好一条 error，其余字节不变、不推进
    for name, data in before.items():
        if name != "events.jsonl":
            assert after[name] == data, name
    new_events = _events(env["dir"])[events_before:]
    assert [e["type"] for e in new_events] == ["error"]
    assert new_events[0]["stage"] == "run"
    assert new_events[0]["date"] == eleventh
    payload = json.loads((env["dir"] / "portfolio.json").read_text(encoding="utf-8"))
    assert payload["last_run_date"] == "2025-03-05"
    # 恰好 10 个交易日允许
    tenth = [d for d in ALL_DATES if d > "2025-03-05"][9]
    ok = _run(env, tmp_path, date=tenth)
    assert ok["dates"] == [d for d in ALL_DATES if "2025-03-05" < d <= tenth]
    assert len(ok["dates"]) == 10


def test_same_date_noop_bytes_unchanged(tmp_path, capsys):
    env = _setup_ledger(tmp_path)
    result = _run(env, tmp_path, date="20250131")
    assert result["noop"] is False
    before = _snapshot(env["dir"])
    env["calls"].clear()
    for target in ("20250131", "2025-01-31"):
        again = _run(env, tmp_path, date=target)
        assert again["noop"] is True
        assert again["dates"] == []
        assert again["last_run_date"] == "2025-01-31"
        assert again["target_covered"] is True
        assert _snapshot(env["dir"]) == before
    assert env["calls"] == []  # 同日 no-op 不取数
    capsys.readouterr()
    # date=None 且 today == 已运行交易日：解析到同一日 -> no-op 成功，bytes 不变
    env["calls"].clear()
    again = _run(env, tmp_path, date=None, today="2025-01-31")
    assert again["noop"] is True
    assert again["target_covered"] is True
    assert _snapshot(env["dir"]) == before
    assert capsys.readouterr().err == ""


def test_noop_when_latest_index_day_already_processed(tmp_path, capsys):
    env = _setup_ledger(tmp_path)
    _run(env, tmp_path, date="20250331")
    before = _snapshot(env["dir"])
    res = _run(env, tmp_path, date=None, today="20250401")  # 数据只到 03-31，已全部处理
    assert res["noop"] is True
    assert res["target_covered"] is False
    assert res["requested_date"] == "2025-04-01"
    assert res["data_end"] == "2025-03-31"
    assert "告警" in capsys.readouterr().err
    assert _snapshot(env["dir"]) == before


# --------------------------------------------------------------------------- run: explicit date errors


def test_explicit_date_before_start_or_last_rejected_before_fetch(tmp_path):
    env = _setup_ledger(tmp_path)
    _run(env, tmp_path, date="20250228")
    before = _snapshot(env["dir"])
    events_before = len(_events(env["dir"]))
    env["calls"].clear()
    with pytest.raises(ValueError, match="早于账本"):
        _run(env, tmp_path, date="20250210")
    with pytest.raises(ValueError, match="早于账本起点"):
        _run(env, tmp_path, date="20250101")
    assert env["calls"] == []
    assert len(_events(env["dir"])) == events_before + 2
    assert [e["type"] for e in _events(env["dir"])[events_before:]] == ["error", "error"]
    after = _snapshot(env["dir"])
    for name, data in before.items():
        if name != "events.jsonl":
            assert after[name] == data, name


def test_explicit_non_trading_or_beyond_coverage_errors(tmp_path):
    env = _setup_ledger(tmp_path)
    before = _snapshot(env["dir"])
    # 周六（非指数交易日）
    with pytest.raises(ValueError, match="不是指数交易日"):
        _run(env, tmp_path, date="20250104")
    # 晚于最后一个指数交易日
    with pytest.raises(ValueError, match="尚未覆盖到请求日期"):
        _run(env, tmp_path, date="20250401")
    # 未提供日期：today 超出数据 -> 回落到最新指数交易日
    result = _run(env, tmp_path, date=None, today="20250401")
    assert result["target_covered"] is False
    assert result["data_end"] == "2025-03-31"
    assert result["dates"][-1] == "2025-03-31"
    events = _events(env["dir"])
    errs = [e for e in events if e["type"] == "error"]
    assert len(errs) == 2
    assert env["calls"]  # 前两个错误发生在取数前？非交易日需日历所以取数后；此处仅确认 run 正常
    # 状态未因失败推进：只处理了 today 回落的全部日期
    payload = json.loads((env["dir"] / "portfolio.json").read_text(encoding="utf-8"))
    assert payload["last_run_date"] == "2025-03-31"
    assert before["equity.csv"].count(b"\n") + len(result["dates"]) == (
        (env["dir"] / "equity.csv").read_bytes().count(b"\n")
    )


def test_default_date_covered_and_uncovered_warning(tmp_path, capsys):
    # today 为数据内交易日 -> 覆盖；无告警
    env = _setup_ledger(tmp_path)
    result = _run(env, tmp_path, date=None, today="2025-01-31")
    assert result["target_covered"] is True
    assert result["requested_date"] == "2025-01-31"
    assert result["data_end"] == "2025-01-31"
    assert capsys.readouterr().err == ""

    # 另一本账：today 超出数据 -> target_covered=False + stderr 告警
    env2 = _setup_ledger(tmp_path / "other")
    res2 = _run(env2, tmp_path / "other", date=None, today="2025-03-31")
    assert res2["target_covered"] is True
    res3 = _run(
        _setup_ledger(tmp_path / "other2"), tmp_path / "other2", date=None, today="2025-04-02"
    )
    err = capsys.readouterr().err
    assert res3["target_covered"] is False
    assert res3["data_end"] == "2025-03-31"
    assert "告警" in err and "2025-03-31" in err and "2025-04-02" in err


# --------------------------------------------------------------------------- run: data validation


def test_missing_etf_row_hard_fails_without_advance(tmp_path):
    env = _setup_ledger(tmp_path)
    dates = list(ALL_DATES)
    env["etfs"]["511010"] = env["etfs"]["511010"].loc[
        env["etfs"]["511010"]["date"] != pd.Timestamp("2025-01-21")
    ].reset_index(drop=True)
    before = _snapshot(env["dir"])
    with pytest.raises(ValueError, match="511010.*2025-01-21|2025-01-21.*511010"):
        _run(env, tmp_path, date="20250131")
    after = _snapshot(env["dir"])
    for name, data in before.items():
        if name != "events.jsonl":
            assert after[name] == data, name
    errs = [e for e in _events(env["dir"]) if e["type"] == "error"]
    assert len(errs) == 1
    assert "511010" in errs[0]["message"] and "2025-01-21" in errs[0]["message"]
    assert len(dates) == len(ALL_DATES)


@pytest.mark.parametrize(
    "field,value,needle",
    [
        ("close", float("nan"), "close"),
        ("open", float("nan"), "open"),
        ("prev_close", float("nan"), "prev_close"),
        ("prev_close", None, "prev_close"),
        ("tradestatus", float("nan"), "tradestatus"),
        ("tradestatus", 2, "tradestatus"),
        ("volume", float("inf"), "volume"),
    ],
)
def test_bad_etf_field_values_hard_fail(tmp_path, field, value, needle):
    env = _setup_ledger(tmp_path)
    env["etfs"]["510300"].loc[3, field] = value
    with pytest.raises(ValueError, match=needle):
        _run(env, tmp_path, date="20250131")
    errs = [e for e in _events(env["dir"]) if e["type"] == "error"]
    assert len(errs) == 1
    assert "510300" in errs[0]["message"]
    assert not (env["dir"] / "equity.csv").read_text(encoding="utf-8").splitlines()[1:]


def test_suspended_rows_allowed_and_volume_nan_is_suspended(tmp_path):
    # 全部 ETF 在 2025-01-21 停牌（有行：volume=0 / NaN、tradestatus=0）：不成交但不报错
    env = _setup_ledger(tmp_path)
    for code, frame in env["etfs"].items():
        mask = frame["date"] == pd.Timestamp("2025-01-21")
        frame.loc[mask, "volume"] = float("nan") if code == "510880" else 0.0
        frame.loc[mask, "tradestatus"] = 0
    res = _run(env, tmp_path, date="20250131")
    assert res["dates"][-1] == "2025-01-31"
    assert res["target_covered"] is True
    # 该日没有任何成交
    assert all(row["date"] != "2025-01-21" for row in res["trades"])
    eq = _read_csv(env["dir"] / "equity.csv").set_index("date")
    # 无成交：现金只增加当日的日初利息
    assert eq.loc["2025-01-21", "cash"] == pytest.approx(
        eq.loc["2025-01-20", "cash"] + eq.loc["2025-01-21", "cash_yield"]
    )


def test_duplicate_rows_and_nan_index_dates_hard_fail(tmp_path):
    env = _setup_ledger(tmp_path)
    env["etfs"]["518880"] = pd.concat(
        [env["etfs"]["518880"], env["etfs"]["518880"].iloc[[5]]], ignore_index=True
    )
    with pytest.raises(ValueError, match="重复"):
        _run(env, tmp_path, date="20250131")

    env2 = _setup_ledger(tmp_path / "b")
    env2["index"].loc[4, "date"] = pd.NaT
    with pytest.raises(ValueError, match="date|日期"):
        _run(env2, tmp_path / "b", date="20250131")


# --------------------------------------------------------------------------- qfq anchors


def test_qfq_anchor_drift_guard(tmp_path):
    env = _setup_ledger(tmp_path)
    _run(env, tmp_path, date="20250131")
    payload = json.loads((env["dir"] / "portfolio.json").read_text(encoding="utf-8"))
    assert payload["qfq_anchors"]["510880"]["date"] == "2025-01-31"
    before = _snapshot(env["dir"])
    events_before = len(_events(env["dir"]))

    # 锚定日 510880 收盘相对漂移 0.01（>>1e-6）-> 硬失败
    mask = env["etfs"]["510880"]["date"] == pd.Timestamp("2025-01-31")
    env["etfs"]["510880"].loc[mask, "close"] = (
        env["etfs"]["510880"].loc[mask, "close"] + 0.01
    )
    with pytest.raises(ValueError, match="前复权"):
        _run(env, tmp_path, date="20250210")
    after = _snapshot(env["dir"])
    for name, data in before.items():
        if name != "events.jsonl":
            assert after[name] == data, name
    errs = _events(env["dir"])[events_before:]
    assert [e["type"] for e in errs] == ["error"]
    assert "510880" in errs[0]["message"] and "2025-01-31" in errs[0]["message"]

    # 恢复锚定值后（但价格后续有变）可以继续
    env["etfs"]["510880"].loc[mask, "close"] = (
        env["etfs"]["510880"].loc[mask, "close"] - 0.01
    )
    res = _run(env, tmp_path, date="20250210")
    assert res["noop"] is False
    assert res["last_run_date"] == "2025-02-10"
    assert json.loads((env["dir"] / "portfolio.json").read_text(encoding="utf-8"))[
        "qfq_anchors"
    ]["510880"]["date"] == "2025-02-10"


def test_qfq_anchor_missing_date_and_tiny_change(tmp_path):
    env = _setup_ledger(tmp_path)
    _run(env, tmp_path, date="20250131")
    # 微小变化（<=1e-6 容差）不触发
    mask = env["etfs"]["510880"]["date"] == pd.Timestamp("2025-01-31")
    original = float(env["etfs"]["510880"].loc[mask, "close"].iloc[0])
    env["etfs"]["510880"].loc[mask, "close"] = original + 1e-9
    _run(env, tmp_path, date="20250210")
    # 锚定日与 last_run_date 不一致（账本被手改/损坏）-> 一致性硬失败
    payload_path = env["dir"] / "portfolio.json"
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    payload["qfq_anchors"]["510880"]["date"] = "2025-01-01"
    payload_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="前复权|锚定日|账本不一致|锚点"):
        _run(env, tmp_path, date="20250211")


# --------------------------------------------------------------------------- cash yield


def _cash_yield_file(tmp_path, values, *, name="cash_yield.csv"):
    path = tmp_path / name
    lines = ["date,annual_yield"]
    for day, value in values.items():
        lines.append(f"{day},{value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _dates_until(end):
    return [d for d in ALL_DATES if d <= end]


def test_cash_yield_file_used_and_rate_formula(tmp_path):
    env = _setup_ledger(tmp_path)
    days = _dates_until("2025-01-31")
    path = _cash_yield_file(tmp_path, {d: 0.03 for d in days})
    res = _run(env, tmp_path, date="20250131", cash_yield_path=path)
    assert res["cash_yield_source"] == "file"
    payload = json.loads((env["dir"] / "portfolio.json").read_text(encoding="utf-8"))
    assert payload["cash_yield_source"] == "file"
    assert payload["cash_yield_last_run_source"] == "file"
    assert payload["cash_yield_sources_used"] == ["file"]
    events = _events(env["dir"])
    yields = [e for e in events if e["type"] == "cash_yield"]
    assert yields  # 首日 rate=0 不产生计息事件；第二日起有
    for event in yields:
        idx = days.index(event["date"])
        prev = days[idx - 1]
        delta = (pd.Timestamp(event["date"]) - pd.Timestamp(prev)).days
        expected_rate = (1.03) ** (delta / 365.0) - 1.0
        assert event["rate"] == pytest.approx(expected_rate)
        assert event["amount"] == pytest.approx(event["cash_before"] * expected_rate)
    eq = _read_csv(env["dir"] / "equity.csv").set_index("date")
    assert eq.loc[days[0], "cash_yield"] == 0.0
    assert eq.loc[days[1], "cash_yield"] == pytest.approx(
        [e for e in yields if e["date"] == days[1]][0]["amount"]
    )
    assert payload["cash_yield_path"] == str(path)


def test_cash_yield_sparse_file_falls_back_entire_run(tmp_path):
    env = _setup_ledger(tmp_path)
    days = _dates_until("2025-01-31")
    # 缺 2025-01-10 一天
    values = {d: 0.03 for d in days if d != "2025-01-10"}
    path = _cash_yield_file(tmp_path, values)
    res = _run(env, tmp_path, date="20250131", cash_yield_path=path)
    assert res["cash_yield_source"] == "fallback"
    assert res["cash_yield_missing_dates"] == ["2025-01-10"]
    payload = json.loads((env["dir"] / "portfolio.json").read_text(encoding="utf-8"))
    assert payload["cash_yield_source"] == "fallback"
    assert payload["cash_yield_last_run_source"] == "fallback"
    assert payload["cash_yield_sources_used"] == ["fallback"]
    events = _events(env["dir"])
    yields = [e for e in events if e["type"] == "cash_yield"]
    assert yields
    # 全部按 fallback 1.5% 计，不得部分使用文件里的 3%
    for event in yields:
        idx = days.index(event["date"])
        delta = (pd.Timestamp(event["date"]) - pd.Timestamp(days[idx - 1])).days
        assert event["rate"] == pytest.approx((1.015) ** (delta / 365.0) - 1.0)
    run_event = [e for e in events if e["type"] == "run"][0]
    assert run_event["cash_yield_source"] == "fallback"
    assert run_event["cash_yield_missing_dates"] == ["2025-01-10"]


def test_cash_yield_mixed_sources_across_runs(tmp_path):
    env = _setup_ledger(tmp_path)
    # 第一次 run：文件缺失 -> fallback
    res1 = _run(env, tmp_path, date="20250214", cash_yield_path=tmp_path / "none.csv")
    assert res1["cash_yield_source"] == "fallback"
    # 第二次 run：文件覆盖本次处理日（02-17..02-28，10 个交易日）-> file
    feb = [d for d in ALL_DATES if "2025-02-17" <= d <= "2025-02-28"]
    path = _cash_yield_file(tmp_path, {d: 0.02 for d in feb}, name="cy2.csv")
    res2 = _run(env, tmp_path, date="20250228", cash_yield_path=path)
    assert res2["cash_yield_source"] == "file"
    payload = json.loads((env["dir"] / "portfolio.json").read_text(encoding="utf-8"))
    assert payload["cash_yield_source"] == "mixed"
    assert payload["cash_yield_last_run_source"] == "file"
    assert payload["cash_yield_sources_used"] == ["fallback", "file"]
    status = permanent.status_portfolio(env["root"], "P1")
    assert status["cash_yield"]["overall_source"] == "mixed"
    assert status["cash_yield"]["last_run_source"] == "file"
    assert status["cash_yield"]["fallback_used"] is True
    assert status["cash_yield"]["fallback_annual_yield"] == 0.015


# --------------------------------------------------------------------------- initial capital / cashflows


def test_initial_capital_is_core_level_and_cashflows_order(tmp_path):
    env = _setup_ledger(tmp_path, initial_capital=9500.0)
    res = _run(env, tmp_path, date="20250131")
    cfs = _read_csv(env["dir"] / "cashflows.csv")
    assert list(cfs["kind"]) == ["initial", "contribution"]
    assert list(cfs["amount"]) == [9500.0, 4750.0]
    assert list(cfs["date"]) == ["2025-01-02", "2025-01-02"]
    assert res["contributions"] == 14250.0
    events = _events(env["dir"])
    initial_events = [e for e in events if e["type"] == "initial"]
    contribution_events = [e for e in events if e["type"] == "contribution"]
    assert len(initial_events) == 1 and initial_events[0]["amount"] == 9500.0
    assert len(contribution_events) == 1 and contribution_events[0]["amount"] == 4750.0
    # 没有把 initial 再乘 95%；核心现金种子 = 9500 + 4750，再按开盘价买入
    trades = _read_csv(env["dir"] / "trades.csv")
    assert len(trades) > 0
    assert list(trades.columns) == list(permanent.TRADE_COLUMNS)
    assert set(trades["reason"]) == {"initial_buy"}
    first_day = trades[trades["date"] == "2025-01-02"]
    spent = float((first_day["price"] * first_day["shares"]).sum() + first_day["cost"].sum())
    state = json.loads((env["dir"] / "state.json").read_text(encoding="utf-8"))
    eq = _read_csv(env["dir"] / "equity.csv")
    last = eq.iloc[-1]
    # 首日收盘现金 = 核心初始资金 9500 + 核心月供 4750 - 首日买入花费（之后日初计息会增加现金）
    assert eq.iloc[0]["cash"] == pytest.approx(14250.0 - spent)
    assert eq.iloc[0]["cash"] + spent == pytest.approx(14250.0)
    assert state["cash"] == pytest.approx(last["cash"])
    assert last["equity"] == pytest.approx(
        last["cash"] + last["stock_value"] + last["bond_value"] + last["gold_value"]
    )
    # TWR 首日：r = E_1 / C_1 - 1（C_1 = initial + contribution = 14250）
    twr_first = last["twr"] if len(eq) == 1 else eq.iloc[0]["twr"]
    expected_first = eq.iloc[0]["equity"] / 14250.0 - 1.0
    assert twr_first == pytest.approx(expected_first)


def test_contribution_only_4750_never_5000_and_active_untouched(tmp_path):
    env = _setup_ledger(tmp_path)
    res = _run(env, tmp_path, date="20250331")
    cfs = _read_csv(env["dir"] / "cashflows.csv")
    contrib = cfs[cfs["kind"] == "contribution"]
    assert len(contrib) == 3
    assert list(contrib["amount"]) == [4750.0] * 3
    assert res["contributions"] == 14250.0
    assert 5000.0 not in list(contrib["amount"])
    assert not (env["root"].parent / "household").exists()
    assert not (permanent.PROJECT_ROOT / "data" / "portfolio" / "household").exists()


# --------------------------------------------------------------------------- strict cache


def test_strict_cache_no_network_and_missing_cache_errors(tmp_path, monkeypatch):
    cache = _write_cache(tmp_path / "cache")
    root = tmp_path / "perm"
    permanent.init_portfolio(root, "C1", start_date="2025-01-02", today="2025-01-02")

    def _boom(*args, **kwargs):  # 任何网络/baostock 调用都视为失败
        raise AssertionError("strict cache run must not touch network")

    monkeypatch.setattr(fund_data, "_load_baostock", _boom)
    monkeypatch.setattr(sources, "_load_baostock", _boom)
    monkeypatch.setattr(sources, "_load_akshare", _boom)

    res = permanent.run_portfolio(
        root,
        "C1",
        date="20250214",
        source="cache",
        cache_dir=cache,
        cash_yield_path=tmp_path / "none.csv",
        today="2025-02-14",
    )
    assert res["noop"] is False
    assert res["last_run_date"] == "2025-02-14"
    assert res["target_covered"] is True
    # 第二次带 --date 继续（02-17..02-28 恰 10 个交易日；缓存覆盖整段，严格只读）
    res2 = permanent.run_portfolio(
        root,
        "C1",
        date="20250228",
        source="cache",
        cache_dir=cache,
        cash_yield_path=tmp_path / "none.csv",
        today="2025-02-28",
    )
    assert res2["dates"][-1] == "2025-02-28"
    assert len(res2["dates"]) == 10
    assert res2["contributions"] == 0.0

    # 删掉一只 ETF 缓存 -> 严格模式报错、不触网、不推进、恰好一条 error
    (cache / "etf_bs" / "sh518880.csv").unlink()
    before = _snapshot(root / "C1")
    events_before = len(_events(root / "C1"))
    with pytest.raises(ValueError, match="518880|缓存"):
        permanent.run_portfolio(
            root,
            "C1",
            date="20250314",
            source="cache",
            cache_dir=cache,
            cash_yield_path=tmp_path / "none.csv",
            today="2025-03-14",
        )
    after = _snapshot(root / "C1")
    for name in before:
        if name != "events.jsonl":
            assert after[name] == before[name], name
    assert [e["type"] for e in _events(root / "C1")[events_before:]] == ["error"]

    # cache + refresh 是参数错误（不取数、不写 error）
    events_now = len(_events(root / "C1"))
    with pytest.raises(ValueError, match="refresh"):
        permanent.run_portfolio(
            root,
            "C1",
            date="20250314",
            source="cache",
            refresh=True,
            cache_dir=cache,
            cash_yield_path=tmp_path / "none.csv",
        )
    assert len(_events(root / "C1")) == events_now


def test_strict_cache_rejects_stale_endpoint_one_day_short(tmp_path):
    cache = _write_cache(tmp_path / "cache")
    root = tmp_path / "perm"
    permanent.init_portfolio(root, "C2", start_date="2025-01-02", today="2025-01-02")
    # 缓存截到 2025-01-30，但请求到 2025-01-31（差 1 天也算不覆盖）
    for path in list((cache / "etf_bs").glob("*.csv")):
        df = pd.read_csv(path)
        df = df[df["date"] <= "2025-01-30"]
        df.to_csv(path, index=False)
    with pytest.raises(ValueError, match="缓存|覆盖|518880|510880"):
        permanent.run_portfolio(
            root,
            "C2",
            date="20250131",
            source="cache",
            cache_dir=cache,
            cash_yield_path=tmp_path / "none.csv",
            today="2025-01-31",
        )
    assert not _read_csv(root / "C2" / "equity.csv").shape[0]


# --------------------------------------------------------------------------- lock / consistency / errors


def test_lock_conflict_does_not_write_or_fetch(tmp_path):
    env = _setup_ledger(tmp_path)
    lock = env["dir"] / ".lock"
    lock.write_text("held\n", encoding="utf-8")
    before = _snapshot(env["dir"])
    env["calls"].clear()
    with pytest.raises(ValueError, match="锁"):
        _run(env, tmp_path, date="20250131")
    assert env["calls"] == []
    assert _snapshot(env["dir"]) == before
    assert lock.exists()


def test_startup_consistency_checks(tmp_path):
    env = _setup_ledger(tmp_path)
    _run(env, tmp_path, date="20250131")
    ledger = env["dir"]

    # 1) equity.csv 少一行 -> 与 trading_days 不一致
    eq_path = ledger / "equity.csv"
    original = eq_path.read_text(encoding="utf-8")
    lines = original.strip().splitlines()
    eq_path.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    env["calls"].clear()
    with pytest.raises(ValueError, match="账本不一致"):
        _run(env, tmp_path, date="20250210")
    assert env["calls"] == []
    errs = [e for e in _events(ledger) if e["type"] == "error"]
    assert len(errs) == 1 and "账本不一致" in errs[0]["message"]
    eq_path.write_text(original, encoding="utf-8")

    # 2) state.cash 与 equity 末行现金不一致
    state_path = ledger / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["cash"] = state["cash"] + 1.0
    state_path.write_text(json.dumps(state), encoding="utf-8")
    with pytest.raises(ValueError, match="账本不一致"):
        permanent.status_portfolio(env["root"], "P1")
    with pytest.raises(ValueError, match="账本不一致"):
        _run(env, tmp_path, date="20250210")


def test_errors_ack_cycle_and_status(tmp_path):
    env = _setup_ledger(tmp_path)
    _run(env, tmp_path, date="20250131")
    state_before = (env["dir"] / "state.json").read_bytes()
    events_before = len(_events(env["dir"]))
    # 触发一个数据缺失错误
    env["etfs"]["510880"] = env["etfs"]["510880"].loc[
        env["etfs"]["510880"]["date"] != pd.Timestamp("2025-02-05")
    ].reset_index(drop=True)
    with pytest.raises(ValueError):
        _run(env, tmp_path, date="20250210")
    assert (env["dir"] / "state.json").read_bytes() == state_before
    events = _events(env["dir"])
    assert len(events) == events_before + 1
    assert events[-1]["type"] == "error" and events[-1]["stage"] == "run"
    assert "2025-02-05" in events[-1]["message"]
    assert events[-1]["date"] == "2025-02-10"

    status = permanent.status_portfolio(env["root"], "P1")
    assert status["last_run_date"] == "2025-01-31"
    assert len(status["unhandled_errors"]) == 1
    assert status["unhandled_errors"][0]["message"] == events[-1]["message"]

    ack = permanent.ack_portfolio_error(env["root"], "P1", today="2025-02-10")
    assert ack["acked"] == 1
    assert ack["portfolio_id"] == "P1"
    assert ack["date"] == "2025-02-10"
    events2 = _events(env["dir"])
    assert events2[-1]["type"] == "error_ack"
    assert events2[-1]["date"] == "2025-02-10"
    assert permanent.status_portfolio(env["root"], "P1")["unhandled_errors"] == []

    # 幂等：没有未处理错误时不追加任何事件、字节不变
    before = _snapshot(env["dir"])
    ack2 = permanent.ack_portfolio_error(env["root"], "P1", today="2025-02-11")
    assert ack2["acked"] == 0
    assert _snapshot(env["dir"]) == before

    # 错误不阻塞后续成功 run；run 结果标注未处理错误数
    env["etfs"]["510880"] = _etf_frame(ALL_DATES, base=1.0)
    # 恢复锚定日（01-31）的 close 不匹配问题：重建数据后 close 与原锚点一致？
    # 原锚点来自 drift=0.001 的合成帧，重建完全相同 -> 锚点一致。
    res = _run(env, tmp_path, date="20250210")
    assert res["noop"] is False
    assert res["unhandled_errors"] == 0  # ack 之后无未处理
    assert res["last_run_date"] == "2025-02-10"
    run_event = [e for e in _events(env["dir"]) if e["type"] == "run"][-1]
    assert run_event["to_date"] == "2025-02-10"
    assert run_event["from_date"] == "2025-01-31"


def test_ack_on_missing_portfolio_errors(tmp_path):
    with pytest.raises(ValueError, match="不存在|未找到"):
        permanent.ack_portfolio_error(tmp_path / "perm", "NOPE", today="2025-01-02")
    with pytest.raises(ValueError, match="不存在|未找到"):
        permanent.status_portfolio(tmp_path / "perm", "NOPE")
    with pytest.raises(ValueError, match="不存在|未找到"):
        permanent.run_portfolio(tmp_path / "perm", "NOPE", date="20250102")


# --------------------------------------------------------------------------- status


def test_status_before_and_after_run_read_only(tmp_path):
    env = _setup_ledger(tmp_path)
    before_any = _snapshot(env["dir"])
    status0 = permanent.status_portfolio(env["root"], "P1")
    assert status0["portfolio_id"] == "P1"
    assert status0["start_date"] == "2025-01-02"
    assert status0["last_run_date"] is None
    assert status0["trading_days"] == 0
    assert status0["last_equity"] is None
    assert status0["metrics"] is None
    assert status0["unhandled_errors"] == []
    assert status0["recent_run"] is None
    assert status0["recent_contribution"] is None
    assert status0["state"]["cash"] == 0.0
    assert status0["note"] is not None
    assert _snapshot(env["dir"]) == before_any

    res = _run(env, tmp_path, date="20250331")
    snapshot = _snapshot(env["dir"])
    status = permanent.status_portfolio(env["root"], "P1")
    assert _snapshot(env["dir"]) == snapshot  # 只读，不写文件、不加锁
    assert status["last_run_date"] == "2025-03-31"
    assert status["trading_days"] == res["trading_days"] == len(ALL_DATES)
    last_equity = status["last_equity"]
    assert last_equity["date"] == "2025-03-31"
    assert last_equity["equity"] == pytest.approx(res["equity"])
    assert last_equity["cash"] == pytest.approx(res["cash"])
    metrics = status["metrics"]
    assert metrics["ending_equity"] == pytest.approx(res["equity"])
    assert metrics["total_contributions"] == pytest.approx(14250.0)
    assert metrics["twr"] == pytest.approx(last_equity["twr"])
    assert metrics["twr_max_drawdown"] >= 0.0
    assert metrics["equity_max_drawdown"] >= 0.0
    assert metrics["total_costs"] == pytest.approx(
        sum(float(t["cost"]) for t in res["trades"])
    )
    assert metrics["total_cash_yield"] == pytest.approx(float(_read_csv(env["dir"] / "equity.csv")["cash_yield"].sum()))

    weights = status["weights"]
    assert set(weights) == {"stock", "bond", "gold", "cash"}
    assert sum(weights.values()) == pytest.approx(1.0)
    targets = status["targets"]
    assert targets["core"]["510880"] == pytest.approx(0.125 / 0.95)
    assert targets["total_broad"]["stock"] == pytest.approx(0.2)
    assert targets["total_broad"]["bond"] == pytest.approx(0.25)
    assert targets["total_broad"]["gold"] == pytest.approx(0.25)
    assert targets["total_broad"]["cash"] == pytest.approx(0.25)
    assert targets["total"]["active"] == pytest.approx(0.05)
    assert targets["overall_equivalent"]["stock"] == pytest.approx(weights["stock"] * 0.95)
    assert targets["core_share"] == 0.95

    holdings = status["holdings"]
    assert [h["code"] for h in holdings] == list(permanent.ETF_CODES)
    state = status["state"]
    for item in holdings:
        shares = sum(lot["shares"] for lot in state["positions"][item["code"]])
        assert item["shares"] == shares
        assert item["market_value"] == pytest.approx(shares * item["close_qfq"])
    assert sum(h["market_value"] for h in holdings) == pytest.approx(
        last_equity["stock_value"] + last_equity["bond_value"] + last_equity["gold_value"]
    )
    boundaries = status["boundaries"]
    assert boundaries["band_low"] == 0.15 and boundaries["band_high"] == 0.35
    assert boundaries["months_outside_band"] == res["months_outside_band"]
    assert boundaries["outside"] == bool(boundaries["breaches"])
    assert boundaries["last_check"]["type"] == "month_end_check"
    assert status["cash_yield"]["overall_source"] == "fallback"
    assert status["cash_yield"]["fallback_annual_yield"] == 0.015
    assert status["cash_yield"]["fallback_used"] is True
    assert status["recent_run"]["type"] == "run" and status["recent_run"]["to_date"] == "2025-03-31"
    assert status["recent_contribution"] == {"date": "2025-03-03", "amount": 4750.0}
    assert "events_tail" in status and status["events_tail"][-1]["type"] == "run"
    json.dumps(status, allow_nan=False)


# --------------------------------------------------------------------------- default loaders / CLI


def test_default_loaders_called_with_expected_args(tmp_path, monkeypatch):
    env = _setup_ledger(tmp_path)
    calls = []

    def fake_index(code, start, end, **kwargs):
        calls.append(("index", code, start, end, dict(kwargs)))
        return env["index"].copy()

    def fake_etf(code, start, end, **kwargs):
        calls.append(("etf", code, start, end, dict(kwargs)))
        return env["etfs"][code].copy()

    monkeypatch.setattr(permanent, "fetch_daily", fake_index, raising=False)
    monkeypatch.setattr(permanent, "fetch_etf_qfq_baostock", fake_etf, raising=False)
    # 同时确认默认 ETf 缓存目录映射：<cache_dir>/etf_bs
    cache_root = tmp_path / "cache_root"
    res = permanent.run_portfolio(
        env["root"],
        "P1",
        date="20250131",
        source="auto",
        refresh=True,
        cache_dir=cache_root,
        cash_yield_path=tmp_path / "none.csv",
        today="2025-01-31",
    )
    assert res["last_run_date"] == "2025-01-31"
    assert calls[0][0] == "index"
    assert calls[0][1] == "sh000001"
    assert calls[0][4]["asset"] == "index"
    assert calls[0][4]["source"] == "auto"
    assert calls[0][4]["refresh"] is True
    assert Path(calls[0][4]["cache_dir"]) == cache_root
    etf_calls = [c for c in calls if c[0] == "etf"]
    assert [c[1] for c in etf_calls] == list(permanent.ETF_CODES)
    for c in etf_calls:
        assert c[2] == "2025-01-02" and c[3] == "2025-01-31"
        assert c[4]["refresh"] is True
        assert Path(c[4]["cache_dir"]) == cache_root / "etf_bs"


def test_cli_end_to_end_with_cache(tmp_path, capsys):
    cache = _write_cache(tmp_path / "cache")
    root = tmp_path / "perm"
    common = ["--portfolio-root", str(root)]
    rc = permanent.run(
        [
            "init",
            "--portfolio",
            "P1",
            "--start-date",
            "20250102",
            "--initial-capital",
            "9500",
            "--today",
            "2025-01-02",
            *common,
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "P1" in out and "9500" in out

    run_args = [
        "run",
        "--portfolio",
        "P1",
        "--date",
        "20250131",
        "--source",
        "cache",
        "--cache-dir",
        str(cache),
        "--cash-yield-path",
        str(tmp_path / "none.csv"),
        *common,
    ]
    assert permanent.run(run_args) == 0
    out = capsys.readouterr().out
    assert "运行完成" in out and "2025-01-02" in out and "2025-01-31" in out
    assert "现金收益来源" in out and "fallback" in out

    # 同日再次运行：no-op，返回 0，字节不变
    before = _snapshot(root / "P1")
    assert permanent.run(run_args) == 0
    assert "无操作" in capsys.readouterr().out
    assert _snapshot(root / "P1") == before

    assert permanent.run(["status", "--portfolio", "P1", *common]) == 0
    out = capsys.readouterr().out
    assert "权益" in out and "现金收益来源" in out and "未处理错误事件：无" in out
    assert "越界" in out

    # 目标超出缓存覆盖：返回 2、stderr 错误、恰好一条 error、不推进
    bad_args = [
        "run",
        "--portfolio",
        "P1",
        "--date",
        "20250401",
        "--source",
        "cache",
        "--cache-dir",
        str(cache),
        "--cash-yield-path",
        str(tmp_path / "none.csv"),
        *common,
    ]
    assert permanent.run(bad_args) == 2
    captured = capsys.readouterr()
    assert "错误：" in captured.err
    assert [e["type"] for e in _events(root / "P1")][-1] == "error"
    assert permanent.run(["status", "--portfolio", "P1", *common]) == 0
    out = capsys.readouterr().out
    assert "未处理错误事件：1 条" in out

    assert permanent.run(["ack-error", "--portfolio", "P1", "--today", "2025-04-01", *common]) == 0
    assert "已确认 1 条" in capsys.readouterr().out
    assert permanent.run(["status", "--portfolio", "P1", *common]) == 0
    assert "未处理错误事件：无" in capsys.readouterr().out
    assert permanent.run(["ack-error", "--portfolio", "P1", *common]) == 0
    assert "没有未处理错误事件" in capsys.readouterr().out


def test_cli_help_and_error_paths(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        permanent.run(["--help"])
    assert exc.value.code == 0
    help_text = capsys.readouterr().out
    for word in ("init", "run", "status", "ack-error", "backtest"):
        assert word in help_text
    assert "overview" not in help_text

    parser = permanent.build_parser()
    parsed = parser.parse_args(
        ["backtest", "--portfolio", "BT", "--start", "20150105", "--end", "20250331"]
    )
    assert parsed.command == "backtest"
    assert parsed.start == "20150105" and parsed.end == "20250331"

    rc = permanent.run(["run", "--portfolio", "NO_SUCH", "--portfolio-root", str(tmp_path / "p")])
    assert rc == 2
    assert "错误：" in capsys.readouterr().err

    root = tmp_path / "perm"
    permanent.init_portfolio(root, "P1", start_date="2025-01-02", today="2025-01-02")
    rc = permanent.run(
        ["run", "--portfolio", "P1", "--date", "20250102", "--source", "cache",
         "--refresh", "--portfolio-root", str(root)]
    )
    assert rc == 2
    assert "--refresh" in capsys.readouterr().err or "refresh" in capsys.readouterr().err
    assert _events(root / "P1") == []

    rc = permanent.run(["status", "--portfolio", "P1", "--portfolio-root", str(root)])
    assert rc == 0
    assert "尚无净值记录" in capsys.readouterr().out


def test_run_refresh_arg_and_invalid_source(tmp_path):
    env = _setup_ledger(tmp_path)
    with pytest.raises(ValueError, match="refresh|refresh"):
        _run(env, tmp_path, date="20250131", source="cache", refresh=True)
    with pytest.raises(ValueError, match="未知数据源"):
        _run(env, tmp_path, date="20250131", source="baostock")
    assert _events(env["dir"]) == []


def test_run_multi_day_failure_leaves_no_partial_rows(tmp_path):
    env = _setup_ledger(tmp_path)
    # 第 10 个交易日 510300 close 置 NaN；前面 9 天本可成交，但整次 run 必须不落盘
    env["etfs"]["510300"].loc[12, "close"] = float("nan")
    before = _snapshot(env["dir"])
    with pytest.raises(ValueError, match="close"):
        _run(env, tmp_path, date="20250210")
    after = _snapshot(env["dir"])
    for name, data in before.items():
        if name != "events.jsonl":
            assert after[name] == data, name
    assert len([e for e in _events(env["dir"]) if e["type"] == "error"]) == 1
    assert not _read_csv(env["dir"] / "equity.csv").shape[0]
    assert json.loads((env["dir"] / "portfolio.json").read_text(encoding="utf-8"))["last_run_date"] is None


# --------------------------------------------------------------------------- 边界 / 日历缺口 / 月末补检（fix round 1）

HOLIDAY_FROM = "2025-01-28"
HOLIDAY_TO = "2025-02-04"  # 真实 2025 春节休市（最后交易日 01-27，下一交易日 02-05）


def _holiday_dates(start="2024-02-01", end="2025-02-28"):
    """真实形状的 A 股日历：工作日 + 春节缺口（2025-01-28~02-04 无交易日）。"""
    return [
        d.strftime("%Y-%m-%d")
        for d in pd.bdate_range(start, end)
        if not (pd.Timestamp(HOLIDAY_FROM) <= d <= pd.Timestamp(HOLIDAY_TO))
    ]


def _custom_config(tmp_path, **overrides):
    cfg = json.loads(permanent.DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    cfg.update(overrides)
    path = tmp_path / "custom_config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path


def _drift_dataset(dates, drifts):
    index = _index_frame(dates)
    etfs = {
        code: _etf_frame(dates, base=BASES[code], drift=drifts.get(code, 0.0002))
        for code in BASES
    }
    return index, etfs


def test_index_hole_where_etf_has_row_hard_fails(tmp_path):
    env = _setup_ledger(tmp_path)
    env["index"] = env["index"].loc[
        env["index"]["date"] != pd.Timestamp("2025-01-15")
    ].reset_index(drop=True)
    env["index_fetcher"], env["etf_fetcher"] = _fetchers(
        env["index"], env["etfs"], env["calls"]
    )
    before = _snapshot(env["dir"])
    with pytest.raises(ValueError, match="2025-01-15"):
        _run(env, tmp_path, date="20250131")
    after = _snapshot(env["dir"])
    for name, data in before.items():
        if name != "events.jsonl":
            assert after[name] == data, name
    errs = [e for e in _events(env["dir"]) if e["type"] == "error"]
    assert len(errs) == 1
    assert "2025-01-15" in errs[0]["message"] and "指数" in errs[0]["message"]
    assert not _read_csv(env["dir"] / "equity.csv").shape[0]


def test_missing_head_start_is_rejected_not_silently_shifted(tmp_path):
    # 请求起点 2025-01-02（真实交易日），但指数/ETF 数据从 2025-01-06 才开始：
    # 不得静默把首处理日挪到 01-06（否则首月贡献/计息起点错）。
    dates = [d for d in ALL_DATES if d >= "2025-01-06"]
    index, etfs = _dataset(dates)
    calls = []
    index_fetcher, etf_fetcher = _fetchers(index, etfs, calls)
    root = tmp_path / "permanent"
    permanent.init_portfolio(root, "P1", start_date="2025-01-02", today="2025-01-02")
    before = _snapshot(root / "P1")
    with pytest.raises(ValueError, match="回看|头部缺失|起点"):
        permanent.run_portfolio(
            root,
            "P1",
            date="20250131",
            index_fetcher=index_fetcher,
            etf_fetcher=etf_fetcher,
            cash_yield_path=tmp_path / "none.csv",
            today="2025-01-31",
        )
    after = _snapshot(root / "P1")
    for name, data in before.items():
        if name != "events.jsonl":
            assert after[name] == data, name
    errs = [e for e in _events(root / "P1") if e["type"] == "error"]
    assert len(errs) == 1
    assert "回看" in errs[0]["message"] or "头部缺失" in errs[0]["message"]
    assert not _read_csv(root / "P1" / "equity.csv").shape[0]
    assert calls and calls[0][0] == "index"


def test_long_holiday_start_accepted_first_processed_is_next_index_day(tmp_path):
    dates = _holiday_dates()
    index, etfs = _dataset(dates)
    calls = []
    index_fetcher, etf_fetcher = _fetchers(index, etfs, calls)
    root = tmp_path / "permanent"
    permanent.init_portfolio(
        root, "P1", start_date="2025-01-28", today="2025-01-28"
    )
    res = permanent.run_portfolio(
        root,
        "P1",
        date="20250228",
        index_fetcher=index_fetcher,
        etf_fetcher=etf_fetcher,
        cash_yield_path=tmp_path / "none.csv",
        today="2025-02-28",
    )
    assert res["dates"][0] == "2025-02-05"  # 春节后首个交易日，不是 01-28
    assert res["dates"][-1] == "2025-02-28"
    assert res["target_covered"] is True
    cfs = _read_csv(root / "P1" / "cashflows.csv")
    assert list(cfs["date"]) == ["2025-02-05"]  # 首处理日即首月贡献日
    assert list(cfs["amount"]) == [4750.0]
    assert res["contributions"] == 4750.0
    # 指数请求含回看（start-30d=2024-12-29）；ETF 取数下界=请求起点（非交易日）
    # 的前一个指数交易日 2025-01-27（整段取，避免隐藏起点缺口），上界=目标日。
    # 联合校验仍从 requested start（2025-01-28）起；ETF 在假期无行 -> 通过。
    assert calls[0][0] == "index" and calls[0][2] == "2024-12-29"
    etf_calls = [c for c in calls if c[0] == "etf"]
    assert all(c[2] == "2025-01-27" and c[3] == "2025-02-28" for c in etf_calls)


def test_run_explicit_target_just_beyond_data_is_rejected(tmp_path):
    dates = [d for d in ALL_DATES if d <= "2025-01-27"]
    env = _setup_ledger(tmp_path, dates=dates)
    with pytest.raises(ValueError, match="尚未覆盖到请求日期 2025-01-29"):
        _run(env, tmp_path, date="20250129", today="2025-01-29")
    errs = [e for e in _events(env["dir"]) if e["type"] == "error"]
    assert len(errs) == 1
    assert not _read_csv(env["dir"] / "equity.csv").shape[0]


def test_unverified_tail_replays_holiday_month_end_and_executes_pending(tmp_path):
    """实盘形状：1 月数据只到 2025-01-27（春节前最后交易日），当时不知是月末；
    下次取到 2 月数据（02-05 开市）后确认 01-27 为月末并补检：第 12 个连续越界
    月末触发完整再平衡，pending 于 02-05 开盘执行（先卖后买/整手/成本走同一内核）。
    """
    dates = _holiday_dates("2024-02-01", "2025-02-28")
    # 股票漂移较高，使 2025-01-27 的完整再平衡存在可成交的卖/买腿
    index, etfs = _drift_dataset(
        dates, {"510880": 0.0015, "510300": 0.0015, "511010": 0.0001, "518880": 0.0001}
    )
    available = {"end": "2025-01-27"}
    calls = []

    def index_fetcher(code, start, end, *, source, refresh, cache_dir):
        calls.append(("index", code, start, end))
        cutoff = min(pd.Timestamp(end), pd.Timestamp(available["end"]))
        return index.loc[index["date"] <= cutoff].copy()

    def etf_fetcher(code, start, end, *, source, refresh, cache_dir):
        calls.append(("etf", code, start, end))
        cutoff = min(pd.Timestamp(end), pd.Timestamp(available["end"]))
        return etfs[code].loc[etfs[code]["date"] <= cutoff].copy()

    root = tmp_path / "permanent"
    cfg = _custom_config(tmp_path, band_low=0.33, band_high=0.34)
    permanent.init_portfolio(
        root, "H1", start_date="2024-02-01", config_path=cfg, today="2024-02-01"
    )
    run1 = permanent.run_portfolio(
        root,
        "H1",
        date="20250127",
        index_fetcher=index_fetcher,
        etf_fetcher=etf_fetcher,
        cash_yield_path=tmp_path / "none.csv",
        today="2025-01-27",
    )
    assert run1["dates"][-1] == "2025-01-27"
    events1 = _events(root / "H1")
    me1 = [e for e in events1 if e["type"] == "month_end_check"]
    assert [e["date"] for e in me1][0] == "2024-02-29"
    assert all(e["date"] != "2025-01-27" for e in me1)
    assert len(me1) == 11  # 2024-02 .. 2024-12 已检查；2025-01-27 当时无法判定
    assert run1["months_outside_band"] == 11
    assert all(e["outside_band"] for e in me1)
    payload1 = json.loads((root / "H1" / "portfolio.json").read_text(encoding="utf-8"))
    assert payload1["unverified_tail"]["date"] == "2025-01-27"
    eq1 = _read_csv(root / "H1" / "equity.csv").set_index("date")
    assert eq1.loc["2025-01-27", "months_outside_band"] == 11

    # 第二次 run：数据到 2025-02-18（含 02-05 开市；01-28..02-18 恰 10 个交易日，在补跑上限内）
    available["end"] = "2025-02-18"
    run2 = permanent.run_portfolio(
        root,
        "H1",
        date="20250218",
        index_fetcher=index_fetcher,
        etf_fetcher=etf_fetcher,
        cash_yield_path=tmp_path / "none.csv",
        today="2025-02-18",
    )
    assert run2["replayed_tail_month_end"] is True
    assert run2["dates"][0] == "2025-02-05"
    events = _events(root / "H1")
    tail_checks = [
        e for e in events if e["type"] == "month_end_check" and e["date"] == "2025-01-27"
    ]
    assert len(tail_checks) == 1
    assert tail_checks[0]["months_outside_band"] == 12
    assert tail_checks[0]["outside_band"] is True
    assert any(
        e["type"] == "boundary_breach" and e["date"] == "2025-01-27" for e in events
    )
    triggers = [
        e for e in events if e["type"] == "rebalance_triggered" and e["date"] == "2025-01-27"
    ]
    assert len(triggers) == 1
    assert triggers[0]["order_date"] == "2025-01-27"
    assert triggers[0]["months_outside_band"] == 12
    # 补检生成的 pending 在 2025-02-05 开盘执行（order_date=01-27）
    tail_orders = [o for o in run2["orders"] if o["order_date"] == "2025-01-27"]
    assert tail_orders, "01-27 补检触发的再平衡应在 02-05 产生订单"
    assert all(o["exec_date"] == "2025-02-05" for o in tail_orders)
    assert any(o["status"] == "filled" for o in tail_orders)
    assert any(t["date"] == "2025-02-05" for t in run2["trades"])
    tail_trades = [t for t in run2["trades"] if t["date"] == "2025-02-05"]
    # 02-05 既是节后首日（pending 再平衡开盘执行）又是 2 月首个交易日（贡献投入）
    assert any(t["reason"] in ("rebalance_sell", "rebalance_buy") for t in tail_trades)
    assert all(
        t["reason"] in ("rebalance_sell", "rebalance_buy", "contribution_buy")
        for t in tail_trades
    )
    # 01-27 的 equity 行 months 被原位修正为 12；02-05 执行后 pending 已清空
    eq2 = _read_csv(root / "H1" / "equity.csv").set_index("date")
    assert eq2.loc["2025-01-27", "months_outside_band"] == 12
    assert eq2.loc["2025-02-18", "months_outside_band"] == 12
    assert run2["months_outside_band"] == 12
    payload2 = json.loads((root / "H1" / "portfolio.json").read_text(encoding="utf-8"))
    assert payload2["unverified_tail"]["date"] == "2025-02-18"
    assert payload2["unverified_tail"]["date"] == run2["last_run_date"]
    assert run2["pending_orders"] == []

    # 第三次 run 补齐到 2025-02-28（8 个交易日）：仍越界 -> 第 13 个月末再次触发
    available["end"] = "2025-02-28"
    run3 = permanent.run_portfolio(
        root,
        "H1",
        date="20250228",
        index_fetcher=index_fetcher,
        etf_fetcher=etf_fetcher,
        cash_yield_path=tmp_path / "none.csv",
        today="2025-02-28",
    )
    assert run3["dates"] == [
        "2025-02-19", "2025-02-20", "2025-02-21", "2025-02-24",
        "2025-02-25", "2025-02-26", "2025-02-27", "2025-02-28",
    ]
    assert run3["replayed_tail_month_end"] is False
    events3 = _events(root / "H1")
    feb_checks = [
        e for e in events3 if e["type"] == "month_end_check" and e["date"] == "2025-02-28"
    ]
    assert len(feb_checks) == 1 and feb_checks[0]["months_outside_band"] == 13
    eq3 = _read_csv(root / "H1" / "equity.csv").set_index("date")
    assert eq3.loc["2025-02-28", "months_outside_band"] == 13
    assert run3["months_outside_band"] == 13
    payload3 = json.loads((root / "H1" / "portfolio.json").read_text(encoding="utf-8"))
    # 2025-02-28 是自然月末（下一日进入 3 月）-> 已可判定，不再是未验证尾部
    assert payload3["unverified_tail"] is None
    # 02-28 新触发的 pending 尚未执行（等 3 月数据）
    assert [p["order_date"] for p in run3["pending_orders"]] == ["2025-02-28"]
    # 账本一致性（含 TWR 复算）在 status 中再次校验通过
    status = permanent.status_portfolio(root, "H1")
    assert status["last_run_date"] == "2025-02-28"
    assert status["unhandled_errors"] == []


def test_unverified_tail_mid_month_is_not_replayed(tmp_path):
    dates = _holiday_dates("2024-02-01", "2025-02-28")
    index, etfs = _drift_dataset(
        dates, {"510880": 0.0015, "510300": 0.0015, "511010": 0.0001, "518880": 0.0001}
    )
    available = {"end": "2025-01-15"}
    calls = []

    def index_fetcher(code, start, end, *, source, refresh, cache_dir):
        calls.append(("index", code, start, end))
        cutoff = min(pd.Timestamp(end), pd.Timestamp(available["end"]))
        return index.loc[index["date"] <= cutoff].copy()

    def etf_fetcher(code, start, end, *, source, refresh, cache_dir):
        calls.append(("etf", code, start, end))
        cutoff = min(pd.Timestamp(end), pd.Timestamp(available["end"]))
        return etfs[code].loc[etfs[code]["date"] <= cutoff].copy()

    root = tmp_path / "permanent"
    cfg = _custom_config(tmp_path, band_low=0.33, band_high=0.34)
    permanent.init_portfolio(
        root, "M1", start_date="2024-02-01", config_path=cfg, today="2024-02-01"
    )
    run1 = permanent.run_portfolio(
        root, "M1", date="20250115", index_fetcher=index_fetcher,
        etf_fetcher=etf_fetcher, cash_yield_path=tmp_path / "none.csv", today="2025-01-15",
    )
    assert run1["months_outside_band"] == 11
    assert json.loads((root / "M1" / "portfolio.json").read_text(encoding="utf-8"))[
        "unverified_tail"
    ]["date"] == "2025-01-15"

    # 01-16..02-06 恰 10 个交易日（含 01-27 月末与 02-05 节后首日）
    available["end"] = "2025-02-06"
    run2 = permanent.run_portfolio(
        root, "M1", date="20250206", index_fetcher=index_fetcher,
        etf_fetcher=etf_fetcher, cash_yield_path=tmp_path / "none.csv", today="2025-02-06",
    )
    assert run2["replayed_tail_month_end"] is False  # 01-16 同月 -> 01-15 不是月末
    events = _events(root / "M1")
    jan_checks = [
        e for e in events if e["type"] == "month_end_check" and e["date"] == "2025-01-27"
    ]
    assert len(jan_checks) == 1  # 正常在本次循环内检查一次，无补检重复
    assert jan_checks[0]["months_outside_band"] == 12
    triggers = [
        e for e in events if e["type"] == "rebalance_triggered" and e["date"] == "2025-01-27"
    ]
    assert len(triggers) == 1
    assert [p["order_date"] for p in run2["pending_orders"]] == []
    assert run2["months_outside_band"] == 12
    assert any(o["order_date"] == "2025-01-27" and o["exec_date"] == "2025-02-05" for o in run2["orders"])
    eq = _read_csv(root / "M1" / "equity.csv").set_index("date")
    assert eq.loc["2025-01-27", "months_outside_band"] == 12
    # 02-06 是数据最后一日且非自然月末 -> 记录新的未验证尾部
    payload2 = json.loads((root / "M1" / "portfolio.json").read_text(encoding="utf-8"))
    assert payload2["unverified_tail"]["date"] == "2025-02-06"
    assert permanent.status_portfolio(root, "M1")["unhandled_errors"] == []


def _bdate_range(start, end):
    return [d.strftime("%Y-%m-%d") for d in pd.bdate_range(start, end)]


def _start_hole_env(tmp_path, index_dates, etf_dates, *, portfolio_id="P1"):
    """index 与 ETF 使用不同日期集（ETF 含指数缺失的交易日）；start=2025-01-02。"""
    index = _index_frame(index_dates)
    etfs = {code: _etf_frame(etf_dates, base=base) for code, base in BASES.items()}
    calls = []
    index_fetcher, etf_fetcher = _fetchers(index, etfs, calls)
    root = tmp_path / "permanent"
    permanent.init_portfolio(root, portfolio_id, start_date="2025-01-02", today="2025-01-02")
    return root, index_fetcher, etf_fetcher, calls


def test_start_hole_small_with_valid_lookback_hard_fails(tmp_path):
    """回看有效（2024-12 指数行在），但指数缺 2025-01-02/01-03、ETF 有行：
    必须硬失败点名 2025-01-02，不能静默把首处理日/首贡献挪到 2025-01-06。
    """
    all_dates = _bdate_range("2024-12-02", "2025-01-31")
    index_dates = [d for d in all_dates if d not in ("2025-01-02", "2025-01-03")]
    root, index_fetcher, etf_fetcher, calls = _start_hole_env(tmp_path, index_dates, all_dates)
    before = _snapshot(root / "P1")
    with pytest.raises(ValueError, match="2025-01-02"):
        permanent.run_portfolio(
            root,
            "P1",
            date="20250131",
            index_fetcher=index_fetcher,
            etf_fetcher=etf_fetcher,
            cash_yield_path=tmp_path / "none.csv",
            today="2025-01-31",
        )
    after = _snapshot(root / "P1")
    for name, data in before.items():
        if name != "events.jsonl":
            assert after[name] == data, name
    errs = [e for e in _events(root / "P1") if e["type"] == "error"]
    assert len(errs) == 1
    assert "2025-01-02" in errs[0]["message"] and "指数" in errs[0]["message"]
    assert not _read_csv(root / "P1" / "equity.csv").shape[0]
    # ETF 取数下界必须是请求起点或更早（该合成日历里 2025-01-01 也是指数交易日），
    # 而不是首处理日 2025-01-06
    etf_calls = [c for c in calls if c[0] == "etf"]
    assert etf_calls and all(c[2] == "2025-01-01" for c in etf_calls)
    assert all(c[3] == "2025-01-31" for c in etf_calls)


def test_start_hole_all_january_missing_hard_fails(tmp_path):
    """回看有效（2024-12 有行），但指数整个 2025-01 缺失、2 月才有行，ETF 有 1 月行：
    不能把首处理日/首贡献静默挪到 2025-02-03；必须硬失败点名缺失的 1 月交易日。
    """
    all_dates = _bdate_range("2024-12-02", "2025-02-28")
    index_dates = [d for d in all_dates if not ("2025-01-01" <= d <= "2025-01-31")]
    assert index_dates[-1] >= "2025-02-03" and "2025-01-06" in all_dates
    root, index_fetcher, etf_fetcher, calls = _start_hole_env(tmp_path, index_dates, all_dates)
    with pytest.raises(ValueError, match="2025-01-02"):
        permanent.run_portfolio(
            root,
            "P1",
            date="20250228",
            index_fetcher=index_fetcher,
            etf_fetcher=etf_fetcher,
            cash_yield_path=tmp_path / "none.csv",
            today="2025-02-28",
        )
    errs = [e for e in _events(root / "P1") if e["type"] == "error"]
    assert len(errs) == 1 and "2025-01-02" in errs[0]["message"]
    assert not _read_csv(root / "P1" / "equity.csv").shape[0]
    etf_calls = [c for c in calls if c[0] == "etf"]
    assert etf_calls and all(c[2] == "2024-12-31" for c in etf_calls)
    assert all(c[3] == "2025-02-28" for c in etf_calls)


def test_noop_includes_tail_fields_and_cli_surfaces_pending_tail(tmp_path, monkeypatch, capsys):
    dates = [d for d in ALL_DATES if d <= "2025-01-15"]
    env = _setup_ledger(tmp_path, dates=dates)
    res = _run(env, tmp_path, date="20250115", today="2025-01-15")
    assert res["unverified_tail"]["date"] == "2025-01-15"
    before = _snapshot(env["dir"])
    noop = _run(env, tmp_path, date="20250115", today="2025-01-15")
    assert noop["noop"] is True
    assert noop["replayed_tail_month_end"] is False
    assert noop["unverified_tail"]["date"] == "2025-01-15"
    assert _snapshot(env["dir"]) == before

    # CLI：同日期 no-op 与 status 都能看到待确认的未验证尾部（不修改文件）
    monkeypatch.setattr(permanent, "_default_index_fetcher", env["index_fetcher"])
    monkeypatch.setattr(permanent, "_default_etf_fetcher", env["etf_fetcher"])
    common = [
        "--portfolio", "P1", "--portfolio-root", str(env["root"]),
        "--cash-yield-path", str(tmp_path / "none.csv"),
        "--cache-dir", str(tmp_path / "nocache"), "--source", "auto",
    ]
    rc = permanent.run(["run", *common, "--date", "20250115", "--today", "2025-01-15"])
    out = capsys.readouterr().out
    assert rc == 0 and "无操作" in out and "月末待确认" in out and "2025-01-15" in out
    rc = permanent.run(["status", "--portfolio", "P1", "--portfolio-root", str(env["root"])])
    out = capsys.readouterr().out
    assert rc == 0 and "未验证尾部" in out and "2025-01-15" in out
    assert _snapshot(env["dir"]) == before
