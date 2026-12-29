import json
import sys
import threading
import urllib.error
import urllib.request
from datetime import datetime as _dt
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bubble.stage5 import webapp
from bubble.stage5.service import Stage5Service
from bubble.stage5.data import MarketSnapshot, Quote
from bubble.stage5.simulation import Position
from bubble.stage5.simulation import SimAccount


def _service(tmp_path):
    root = tmp_path / "run"
    (root).mkdir(parents=True)
    (root / "settings.json").write_text(json.dumps({
        "initial_cash": 100000, "boards": ["main"], "auto_time": "23:59",
    }), encoding="utf-8")
    return Stage5Service(root=root)


def test_state_is_sim_only_and_placeholder(tmp_path):
    svc = _service(tmp_path)
    s = svc.state()
    assert s["live"]["available"] is False
    assert "实盘" in s["live"]["message"]
    assert s["accounts"]["main"]["equity"] == 100000.0
    assert len(s["stages"]) == 3
    assert all(e["status"] == "unvalidated" for e in s["stages"])
    assert s["scenario"] is None


def test_import_manual_approval_and_invalidation(tmp_path):
    svc = _service(tmp_path)
    data = {
        "schema_version": 2, "stage_id": "new_stage", "name": "新 stage",
        "scenarios": ["bull"], "open_condition": ["1 == 1"],
        "buy_condition": ["close > ma(close, 5)"],
        "stop_loss": ["close < entry_price * 0.9"],
        "close_condition": {"direction": "down", "price": "entry_price * 0.5"},
        "take_profit": {"direction": "up", "price": "entry_price * 1.1"},
    }
    e = svc.import_stage_text(json.dumps(data, ensure_ascii=False), "new_stage.stage.json")
    assert e["status"] == "unvalidated"
    e = svc.manual_approve("new_stage", "测试特批")
    assert e["status"] == "manual_approved"
    assert e["manual_approval"]["reason"] == "测试特批"
    svc.set_pool(["main", "chinext"])
    e = next(x for x in svc.stages() if x["stage_id"] == "new_stage")
    assert e["status"] == "unvalidated"


def test_priority_category_initial_cash_settings(tmp_path):
    svc = _service(tmp_path)
    assert svc.set_priority("ma_cross_volume", 1)["priority"] == 1
    assert svc.set_category("ma_cross_volume", "short")["category"] == "short"
    out = svc.set_initial_cash(250000)
    assert out["initial_cash"] == 250000
    # existing account unchanged
    assert svc.account("main")["initial_cash"] == 100000.0
    with pytest.raises(ValueError):
        svc.set_initial_cash(-1)


def test_delete_stage_removes_files_and_blocks_open_positions(tmp_path):
    svc = _service(tmp_path)
    SimAccount.create(svc.root, "validation", stage_id="breakout_20", initial_cash=100000.0).save()
    svc.main.positions["sh600000"] = Position(
        code="sh600000", shares=100, entry_price=10.0, entry_date="2026-12-25",
        owner_stage="breakout_20", stage_ids=("breakout_20",), entry_cost=1000.0,
    )
    svc.main.save()
    with pytest.raises(ValueError, match="持仓"):
        svc.delete_stage("breakout_20")
    assert any(e["stage_id"] == "breakout_20" for e in svc.stages())
    svc.main.positions.clear()
    svc.main.save()
    out = svc.delete_stage("breakout_20")
    assert out["deleted"] == "breakout_20"
    assert all(e["stage_id"] != "breakout_20" for e in svc.stages())
    assert not (svc.root / "stages" / "breakout_20.stage.json").exists()
    assert not (svc.root / "sim" / "validation" / "breakout_20").exists()
    # main ledger is kept for audit; unknown stage cannot be deleted twice
    assert (svc.root / "sim" / "main" / "account.json").exists()
    with pytest.raises(KeyError):
        svc.delete_stage("breakout_20")


def test_import_accepts_plain_json_filename(tmp_path):
    svc = _service(tmp_path)
    data = {
        "schema_version": 2, "stage_id": "foo", "name": "foo",
        "scenarios": ["bull"], "open_condition": ["1 == 1"],
        "buy_condition": ["close > ma(close, 5)"],
        "stop_loss": ["close < entry_price * 0.9"],
        "close_condition": {"direction": "down", "price": "entry_price * 0.5"},
        "take_profit": {"direction": "up", "price": "entry_price * 1.1"},
    }
    e = svc.import_stage_text(json.dumps(data, ensure_ascii=False), "foo.json")
    assert e["stage_id"] == "foo"
    e2 = svc.import_stage_text(json.dumps({**data, "stage_id": "bar", "name": "bar"}), "bar")
    assert e2["stage_id"] == "bar"


def test_import_overwrite_accepts_positional_flag_from_web_bridge(tmp_path):
    svc = _service(tmp_path)
    data = {
        "schema_version": 2, "stage_id": "ov_stage", "name": "第一版",
        "scenarios": ["bull"], "open_condition": ["1 == 1"],
        "buy_condition": ["close > ma(close, 5)"],
        "stop_loss": ["close < entry_price * 0.9"],
        "close_condition": {"direction": "down", "price": "entry_price * 0.5"},
        "take_profit": {"direction": "up", "price": "entry_price * 1.1"},
    }
    svc.import_stage_text(json.dumps(data, ensure_ascii=False), "ov_stage.stage.json")
    with pytest.raises(ValueError, match="已存在"):
        svc.import_stage_text(json.dumps({**data, "name": "第二版"}, ensure_ascii=False), "ov_stage.stage.json")
    # webapp dispatches JSON args positionally; the 4th positional arg is overwrite
    e = svc.import_stage_text(json.dumps({**data, "name": "第二版"}, ensure_ascii=False), "ov_stage.stage.json", True)
    assert e["name"] == "第二版"


def test_chart_rejects_non_index_etf(tmp_path):
    svc = _service(tmp_path)
    try:
        svc.chart_data("sh600000")
        raise AssertionError("should reject active stock")
    except ValueError as exc:
        assert "指数/ETF" in str(exc)


def test_chart_data_allowed_with_mocked_source(tmp_path, monkeypatch):
    svc = _service(tmp_path)
    import pandas as pd
    frame = pd.DataFrame({
        "date": ["2025-01-02", "2025-01-03", "2025-01-06", "2025-01-07", "2025-01-08"],
        "open": [3000.0] * 5, "high": [3010.0] * 5, "low": [2990.0] * 5,
        "close": [3001.0, 3002.0, 3003.0, 3004.0, 3005.0],
        "volume": [1e8] * 5, "amount": [1e9] * 5,
    })
    # chart_data calls md.fetch_tencent_klines; mock the module fetch.
    import bubble.stage5.data as md
    monkeypatch.setattr(md, "fetch_tencent_klines", lambda *a, **k: {"sh000001": frame})
    out = svc.chart_data("sh000001", 5)
    assert out["name"] == "上证指数"
    assert len(out["bars"]) == 5
    assert out["bars"][-1]["close"] == 3005.0


def _post(base, method, args, content_type="application/json"):
    req = urllib.request.Request(
        base + "api/" + method, data=json.dumps(args).encode("utf-8"),
        headers={"Content-Type": content_type}, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8")


def test_webapp_requires_json_and_rejects_bad_stage(tmp_path):
    svc = _service(tmp_path)
    server, base = webapp.start_server(svc, ROOT / "bubble" / "stage5" / "ui")
    try:
        code, body = _post(base, "state", [])
        assert code == 200 and "simulation-only" in body
        code, body = _post(base, "state", [], content_type="text/plain")
        assert code == 415
        code, body = _post(base, "account", ["validation", "../../etc"])
        assert code == 500 and "stage_id" in body
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(
    _dt.now().weekday() >= 5 or _dt.now().hour < 15,
    reason="service uses real wall clock for the 15:00 guard; this mocked run needs a weekday after 15:00",
)
def test_service_run_survives_suspended_held_position(tmp_path, monkeypatch):
    from datetime import datetime
    from types import SimpleNamespace
    import pandas as pd
    import bubble.stage5.data as md
    import bubble.stage5.service as svc_mod

    today = datetime.now().strftime("%Y-%m-%d")
    dates = pd.bdate_range(end=today, periods=40).strftime("%Y-%m-%d").tolist()

    def frame(start):
        closes = [start + i * 0.1 for i in range(40)]
        return pd.DataFrame({
            "date": dates, "open": closes, "high": [x * 1.01 for x in closes],
            "low": [x * 0.99 for x in closes], "close": closes,
            "volume": [1e6] * 40, "amount": [1e7] * 40,
        })

    idx = frame(3000)
    active = frame(10)
    suspended = Quote(code="sh600000", name="停牌股", close=10.0, prev_close=10.0, open=0.0,
                      high=0.0, low=0.0, volume=0.0, amount=0.0, limit_up=11.0,
                      limit_down=-1.0, date=today, as_of=f"{today} 15:00:00")
    okq = Quote(code="sh600004", name="正常股", close=10.0, prev_close=9.9, open=9.9,
                high=10.1, low=9.8, volume=1e6, amount=1e7, limit_up=10.9,
                limit_down=8.9, date=today, as_of=f"{today} 15:00:00")
    snap = MarketSnapshot(date=today, as_of=f"{today} 15:00:00",
                          quotes={"sh600000": suspended, "sh600004": okq}, source="fake")

    def fake_fetch(codes, **kw):
        out = {}
        for c in codes:
            if c == "sh000001":
                out[c] = idx
            elif c == "sh510300":
                out[c] = idx
            elif c == "sh600004":
                out[c] = active
        return out

    svc = _service(tmp_path)
    monkeypatch.setattr(svc, "_universe_codes", lambda: ["sh600000", "sh600004"])
    monkeypatch.setattr(md, "fetch_market_snapshot", lambda *a, **k: snap)
    monkeypatch.setattr(md, "fetch_tencent_klines", fake_fetch)
    svc.main.positions["sh600000"] = Position(
        code="sh600000", shares=100, entry_price=10.0, entry_date="2026-12-23",
        owner_stage="ma_cross_volume", stage_ids=("ma_cross_volume",), entry_cost=1000.0,
    )
    svc.main.save()
    result = svc.run_simulation()
    assert result["date"] == today
    assert "sh600000" in svc.main.positions  # suspended holding stays (never sold at 0)
    assert any("停牌" in n for n in svc.account("main")["notes"])


import pytest  # noqa: E402  (used by tests above)
