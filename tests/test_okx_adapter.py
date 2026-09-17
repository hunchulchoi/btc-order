import json
from decimal import Decimal

import httpx
import pytest

from app.adapters.base import ExchangeError, OrderRequest


def make_adapter(handler, demo=True):
    from app.adapters.okx import OkxAdapter

    transport = httpx.MockTransport(handler)
    return OkxAdapter(
        api_key="k", api_secret="s", passphrase="p",
        demo=demo, transport=transport,
    )


async def test_ticker_parse():
    def handler(request):
        assert request.url.path == "/api/v5/market/ticker"
        assert request.url.params["instId"] == "BTC-USDT"
        return httpx.Response(200, json={
            "code": "0",
            "data": [{"instId": "BTC-USDT", "last": "51234.5", "bidPx": "51230",
                      "askPx": "51240", "vol24h": "123.4", "ts": "1700000000000"}],
        })

    adapter = make_adapter(handler)
    t = await adapter.get_ticker("BTC-USDT")
    assert t["instId"] == "BTC-USDT"
    assert t["last"] == Decimal("51234.5")
    assert t["bidPx"] == Decimal("51230")
    await adapter.close()


async def test_place_order_request_and_headers():
    captured = {}

    def handler(request):
        captured["headers"] = request.headers
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={
            "code": "0",
            "data": [{"sCode": "0", "ordId": "ORD-1", "clOrdId": "bo123"}],
        })

    adapter = make_adapter(handler, demo=True)
    req = OrderRequest(
        client_order_id="bo123", inst_id="BTC-USDT", market="spot",
        side="buy", ord_type="limit", px=Decimal("50000"), sz=Decimal("0.01"),
    )
    result = await adapter.place_order(req)

    assert captured["headers"]["x-simulated-trading"] == "1"
    assert "OK-ACCESS-KEY" in captured["headers"]
    assert "OK-ACCESS-SIGN" in captured["headers"]
    assert captured["body"]["clOrdId"] == "bo123"
    assert captured["body"]["ordType"] == "limit"
    assert captured["body"]["tdMode"] == "cash"
    assert result.exchange_order_id == "ORD-1"
    assert result.status == "live"
    await adapter.close()


async def test_get_order_by_client_id_maps_states():
    def handler(request):
        assert request.url.path == "/api/v5/trade/order"
        assert request.url.params["clOrdId"] == "bo123"
        return httpx.Response(200, json={
            "code": "0",
            "data": [{"ordId": "ORD-1", "clOrdId": "bo123", "state": "partially_filled",
                      "fillSz": "0.005", "avgPx": "50010"}],
        })

    adapter = make_adapter(handler)
    result = await adapter.get_order_by_client_id("bo123", inst_id="BTC-USDT")
    assert result.status == "partially_filled"
    assert result.filled_sz == Decimal("0.005")
    assert result.avg_px == Decimal("50010")
    await adapter.close()


async def test_get_order_not_found_returns_none():
    def handler(request):
        return httpx.Response(200, json={"code": "0", "data": []})

    adapter = make_adapter(handler)
    assert await adapter.get_order_by_client_id("nope", inst_id="BTC-USDT") is None
    await adapter.close()


async def test_place_rejected_raises_exchange_error():
    def handler(request):
        return httpx.Response(200, json={
            "code": "0",
            "data": [{"sCode": "51010", "sMsg": "Account mode unsupported"}],
        })

    adapter = make_adapter(handler)
    req = OrderRequest(
        client_order_id="bo1", inst_id="BTC-USDT", market="spot",
        side="buy", ord_type="market", px=None, sz=Decimal("0.01"),
    )
    with pytest.raises(ExchangeError) as e:
        await adapter.place_order(req)
    assert e.value.code == "51010"
    await adapter.close()


async def test_cancel_order():
    def handler(request):
        body = json.loads(request.content)
        assert body["clOrdId"] == "bo123"
        return httpx.Response(200, json={"code": "0", "data": [{"sCode": "0", "ordId": "ORD-1"}]})

    adapter = make_adapter(handler)
    result = await adapter.cancel_order("bo123", inst_id="BTC-USDT")
    assert result is not None and result.status == "cancelled"
    await adapter.close()
