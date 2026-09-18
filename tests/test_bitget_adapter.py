import json
from decimal import Decimal

import httpx
import pytest

from app.adapters.base import ExchangeError, OrderRequest


def make_adapter(handler, demo=True):
    from app.adapters.bitget import BitgetAdapter

    transport = httpx.MockTransport(handler)
    return BitgetAdapter(
        api_key="k", api_secret="s", passphrase="p",
        demo=demo, transport=transport,
    )


async def test_ticker_parse():
    def handler(request):
        assert request.url.path == "/api/v2/spot/market/tickers"
        assert request.url.params["symbol"] == "BTCUSDT"
        return httpx.Response(200, json={
            "code": "00000",
            "data": [{"symbol": "BTCUSDT", "lastPr": "51234.5", "bidPr": "51230",
                      "askPr": "51240", "baseVolume": "123.4", "ts": "1700000000000"}],
        })

    adapter = make_adapter(handler)
    t = await adapter.get_ticker("BTCUSDT")
    assert t["instId"] == "BTCUSDT"
    assert t["last"] == Decimal("51234.5")
    assert t["bidPx"] == Decimal("51230")
    await adapter.close()


async def test_ticker_normalizes_dashed_inst_id():
    """SNAPSHOT_INST_IDS uses OKX-style 'BTC-USDT'; Bitget spot needs 'BTCUSDT'."""
    def handler(request):
        assert request.url.params["symbol"] == "BTCUSDT"
        return httpx.Response(200, json={
            "code": "00000",
            "data": [{"symbol": "BTCUSDT", "lastPr": "51234.5", "bidPr": "51230",
                      "askPr": "51240", "baseVolume": "123.4", "ts": "1700000000000"}],
        })

    adapter = make_adapter(handler)
    t = await adapter.get_ticker("BTC-USDT")
    assert t["last"] == Decimal("51234.5")
    await adapter.close()


async def test_place_order_request_and_headers():
    captured = {}

    def handler(request):
        captured["headers"] = request.headers
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={
            "code": "00000",
            "data": {"orderId": "BG-1", "clientOid": "bo123"},
        })

    adapter = make_adapter(handler, demo=True)
    req = OrderRequest(
        client_order_id="bo123", inst_id="BTCUSDT", market="spot",
        side="buy", ord_type="limit", px=Decimal("50000"), sz=Decimal("0.01"),
    )
    result = await adapter.place_order(req)

    assert captured["headers"]["paptrading"] == "1"
    assert "ACCESS-KEY" in captured["headers"]
    assert "ACCESS-SIGN" in captured["headers"]
    assert captured["body"]["clientOid"] == "bo123"
    assert captured["body"]["orderType"] == "limit"
    assert captured["body"]["symbol"] == "BTCUSDT"
    assert result.exchange_order_id == "BG-1"
    assert result.status == "live"
    await adapter.close()


async def test_get_order_by_client_id_maps_states():
    def handler(request):
        assert request.url.path == "/api/v2/spot/trade/orderInfo"
        assert request.url.params["clientOid"] == "bo123"
        return httpx.Response(200, json={
            "code": "00000",
            "data": [{"orderId": "BG-1", "clientOid": "bo123", "status": "partially_filled",
                      "baseVolume": "0.005", "priceAvg": "50010"}],
        })

    adapter = make_adapter(handler)
    result = await adapter.get_order_by_client_id("bo123", inst_id="BTCUSDT")
    assert result.status == "partially_filled"
    assert result.filled_sz == Decimal("0.005")
    assert result.avg_px == Decimal("50010")
    await adapter.close()


async def test_get_order_not_found_returns_none():
    def handler(request):
        return httpx.Response(200, json={"code": "00000", "data": []})

    adapter = make_adapter(handler)
    assert await adapter.get_order_by_client_id("nope", inst_id="BTCUSDT") is None
    await adapter.close()


async def test_place_rejected_raises_exchange_error():
    def handler(request):
        return httpx.Response(200, json={
            "code": "43001", "msg": "Insufficient balance", "data": None,
        })

    adapter = make_adapter(handler)
    req = OrderRequest(
        client_order_id="bo1", inst_id="BTCUSDT", market="spot",
        side="buy", ord_type="market", px=None, sz=Decimal("0.01"),
    )
    with pytest.raises(ExchangeError) as e:
        await adapter.place_order(req)
    assert e.value.code == "43001"
    await adapter.close()


async def test_cancel_order():
    def handler(request):
        body = json.loads(request.content)
        assert body["clientOid"] == "bo123"
        return httpx.Response(200, json={"code": "00000", "data": {"orderId": "BG-1"}})

    adapter = make_adapter(handler)
    result = await adapter.cancel_order("bo123", inst_id="BTCUSDT")
    assert result is not None and result.status == "cancelled"
    await adapter.close()
