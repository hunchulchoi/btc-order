"""Candle chart data (Plane #34): public OHLC endpoints normalized for the
lightweight-charts frontend — candles route, adapter parsing, page markup."""

from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.fake import FakeAdapter
from app.config import settings


@pytest.fixture()
def client(db_engine, monkeypatch):
    import app.main as main_mod

    monkeypatch.setattr(
        main_mod, "build_market_adapters",
        lambda: {"okx": FakeAdapter("okx"), "bitget": FakeAdapter("bitget")},
    )
    with TestClient(main_mod.app) as c:
        c.headers["X-API-Secret"] = settings.api_shared_secret
        yield c


async def test_okx_candles_parse():
    from app.adapters.okx import OkxAdapter

    def handler(request):
        assert request.url.path == "/api/v5/market/candles"
        assert request.url.params["instId"] == "BTC-USDT"
        assert request.url.params["bar"] == "1m"
        return httpx.Response(200, json={
            "code": "0",
            "data": [  # newest first: ts,o,h,l,c,vol,...
                ["1700000060000", "77010", "77020", "77000", "77015", "3.1", "0", "0", "1"],
                ["1700000000000", "77000", "77012", "76990", "77010", "2.5", "0", "0", "1"],
            ],
        })

    adapter = OkxAdapter(transport=httpx.MockTransport(handler))
    candles = await adapter.get_candles("BTC-USDT", "1m")
    assert [c["ts"] for c in candles] == [1700000000000, 1700000060000]  # chronological
    assert candles[0]["o"] == Decimal("77000")
    assert candles[0]["c"] == Decimal("77010")
    assert candles[0]["vol"] == Decimal("2.5")
    await adapter.close()


async def test_bitget_candles_parse_and_symbol_map():
    from app.adapters.bitget import BitgetAdapter

    def handler(request):
        assert request.url.path == "/api/v2/spot/market/candles"
        assert request.url.params["symbol"] == "BTCUSDT"  # dash stripped
        assert request.url.params["granularity"] == "5min"
        return httpx.Response(200, json={
            "code": "00000",
            "data": [  # Bitget returns OLDEST first (verified live API)
                ["1700000000000", "77000", "77012", "76990", "77010", "2.5", "0"],
                ["1700000060000", "77010", "77020", "77000", "77015", "3.1", "0"],
            ],
        })

    adapter = BitgetAdapter(transport=httpx.MockTransport(handler))
    candles = await adapter.get_candles("BTC-USDT", "5m")
    assert [c["ts"] for c in candles] == [1700000000000, 1700000060000]
    assert candles[1]["h"] == Decimal("77020")
    await adapter.close()


def test_candles_route_returns_ohlc(client):
    resp = client.get("/api/dashboard/candles?exchange=okx&inst=BTC-USDT&bar=1m")
    assert resp.status_code == 200
    rows = resp.json()
    assert rows
    for k in ("time", "open", "high", "low", "close"):
        assert k in rows[0]


def test_candles_route_bad_exchange(client):
    resp = client.get("/api/dashboard/candles?exchange=kraken")
    assert resp.status_code == 400


def test_candles_route_requires_auth(client, monkeypatch):
    monkeypatch.setattr(settings, "dashboard_public", False)
    anon = TestClient(client.app)
    assert anon.get("/api/dashboard/candles?exchange=okx").status_code == 401


def test_assets_page_has_candle_chart_markup(client):
    body = client.get("/dashboard/assets").text
    assert "lightweight-charts" in body
    for chip in ("1m", "5m", "15m", "1H"):
        assert chip in body
    assert "candle" in body.lower()
