import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bubble.stage5 import data as md


QUOTE_SH = (
    'v_sh600000="1~浦发银行~600000~10.81~10.86~10.79~437424~241524~195900~'
    '10.81~587~10.80~2482~10.79~388~10.78~1099~10.77~222~10.82~1026~10.83~4~'
    '10.84~53~10.85~196~10.86~1327~~20261224154335~-0.05~-0.46~10.95~10.78~'
    '10.81/437424/474905676~437424~47491~0.13~6.95~~10.95~10.78~1.57~3600.36~'
    '3600.36~0.47~11.95~9.77~0.76~"'
)
QUOTE_SZ = QUOTE_SH.replace("v_sh600000", "v_sz000001").replace(
    "浦发银行", "平安银行"
).replace("~600000~", "~000001~")


def test_parse_quote_line_fields_and_units():
    q = md.parse_tencent_quote(QUOTE_SH)
    assert q.code == "sh600000"
    assert q.name == "浦发银行"
    assert q.close == 10.81
    assert q.prev_close == 10.86
    assert q.open == 10.79
    assert q.high == 10.95
    assert q.low == 10.78
    assert q.volume == 437424 * 100  # 手 -> 股
    assert q.amount == pytest.approx(47491 * 10000)
    assert q.limit_up == 11.95
    assert q.limit_down == 9.77
    assert q.date == "2026-12-24"


def test_parse_snapshot_rejects_missing_codes():
    text = "v_sh600000=\"" + QUOTE_SH.split('="', 1)[1]
    with pytest.raises(md.DataError):
        md.parse_tencent_snapshot(text, expected_codes=["sh600000", "sz000001"])


def test_compute_breadth_counts_up_and_limit_down():
    base = dict(
        name="测试", open=10.0, high=11.0, low=9.0, volume=1, amount=1,
        limit_up=11.0, limit_down=9.0, date="2026-12-24",
        as_of="2026-12-24 15:00:00",
    )
    up = md.Quote(code="sh600000", close=10.5, prev_close=10.0, **base)
    flat = md.Quote(code="sz000001", close=10.0, prev_close=10.0, **base)
    down_limit = md.Quote(code="sz000002", close=9.0, prev_close=10.0, **base)
    br = md.compute_breadth({"a": up, "b": flat, "c": down_limit})
    assert br.up_count == 1
    assert br.limit_down_count == 1
    assert br.total == 3


def test_parse_tencent_kline_maps_ohlcv_and_amount():
    payload = {"data": {"sh600000": {"qfqday": [
        ["2026-12-23", "10.600", "10.860", "10.880", "10.550", "738854.000"],
        ["2026-12-24", "10.79", "10.81", "10.95", "10.78", "437424"],
    ]}}}
    frame = md.parse_tencent_kline(payload, "sh600000")
    assert list(frame.columns) == ["date", "open", "high", "low", "close", "volume", "amount"]
    assert frame["close"].tolist() == [10.86, 10.81]
    assert frame["high"].tolist() == [10.88, 10.95]
    assert frame["low"].tolist() == [10.55, 10.78]
    assert frame["volume"].tolist() == [73885400.0, 43742400.0]
    assert pd.api.types.is_numeric_dtype(frame["amount"])


def test_fetch_market_snapshot_public_api_accepts_injected_session():
    class Resp:
        status_code = 200
        text = QUOTE_SH + "\n" + QUOTE_SZ
        def raise_for_status(self):
            return None
    class Session:
        def __init__(self):
            self.urls = []
        def get(self, url, **kwargs):
            self.urls.append(url)
            return Resp()
    s = Session()
    snap = md.fetch_market_snapshot(["sh600000", "sz000001"], session=s, batch_size=10)
    assert set(snap.quotes) == {"sh600000", "sz000001"}
    assert snap.source == "tencent"
    assert all("qt.gtimg.cn" in u for u in s.urls)
