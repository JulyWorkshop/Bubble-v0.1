import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bubble.stage5 import hithink
from bubble.stage5 import data as md


class _Resp:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload


class _Session:
    def __init__(self):
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=30):
        self.calls.append((url, dict(params or {})))
        if url.endswith("/prices/snapshot"):
            return _Resp({"code": 0, "message": "success", "data": {
                "timestamp": 1798182000000,  # 2026-12-25 15:00 +08
                "total": 5, "item": [
                    {"thscode": "600519.SH", "last_price": 10.5, "prev_price": 10.0},
                    {"thscode": "000001.SZ", "last_price": 10.0, "prev_price": 10.0},
                    {"thscode": "920001.BJ", "last_price": 9.5, "prev_price": 10.0},
                    {"thscode": "600000.SH", "last_price": None, "prev_price": 10.0},
                    {"thscode": "000002.SZ", "last_price": 0, "prev_price": 0},
                ]}})
        if url.endswith("/special-data/limit-down-pool"):
            return _Resp({"code": 0, "message": "success", "data": {
                "pagination": {"total": 2, "pages": 1, "size": 200, "page": 1},
                "item": [{"thscode": "600136.SH", "name": "ST明诚"}, {"thscode": "920001.BJ"}],
            }})
        raise AssertionError(url)


def test_hithink_breadth_uses_whole_a_snapshot_and_limit_down_pool(monkeypatch):
    monkeypatch.setenv("HITHINK_FINANCE_API_KEY", "test-key-not-real")
    sess = _Session()
    out = hithink.fetch_breadth(session=sess)
    assert out["date"] == "2026-12-25"
    assert out["up_count"] == 1       # only 600519 above prev; BJ is down
    assert out["limit_down_count"] == 2  # official pool total (incl ST/BJ)
    assert out["total"] == 3           # valid last & prev > 0
    assert out["source"] == "hithink"
    assert out["quotes"] == 5
    # requests include pagination params and never put the key in query params
    assert all("X-api-key" not in str(p) for _, p in sess.calls)


def test_tencent_fallback_limit_down_includes_st():
    base = dict(open=10.0, high=11.0, low=9.0, volume=1, amount=1,
                limit_up=11.0, limit_down=9.0, date="2026-12-25", as_of="2026-12-25 15:00:00")
    st = md.Quote(code="sh600136", name="ST明诚", close=9.0, prev_close=10.0, **base)
    normal = md.Quote(code="sz000001", name="平安银行", close=9.0, prev_close=10.0, **base)
    br = md.compute_breadth({"a": st, "b": normal})
    assert br.limit_down_count == 2
