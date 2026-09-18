import base64
import hashlib
import hmac
import json
import time
from decimal import Decimal

import httpx

from app.adapters.base import (
    ExchangeError,
    OrderRequest,
    OrderResult,
    ResponseLost,
)

BASE_URL = "https://api.bitget.com"

STATE_MAP = {
    "live": "live",
    "new": "live",
    "partially_filled": "partially_filled",
    "filled": "filled",
    "cancelled": "cancelled",
    "canceled": "cancelled",
}


class BitgetAdapter:
    name = "bitget"

    def __init__(
        self,
        api_key: str = "",
        api_secret: str = "",
        passphrase: str = "",
        demo: bool = True,
        base_url: str = BASE_URL,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._key = api_key
        self._secret = api_secret
        self._passphrase = passphrase
        self._demo = demo
        self._client = httpx.AsyncClient(
            base_url=base_url, timeout=10.0, transport=transport
        )

    async def close(self) -> None:
        await self._client.aclose()

    def _sign(self, timestamp: str, method: str, path: str, body: str) -> str:
        msg = f"{timestamp}{method.upper()}{path}{body}"
        mac = hmac.new(self._secret.encode(), msg.encode(), hashlib.sha256)
        return base64.b64encode(mac.digest()).decode()

    def _auth_headers(self, method: str, path: str, body: str = "") -> dict:
        ts = str(int(time.time() * 1000))
        headers = {
            "ACCESS-KEY": self._key,
            "ACCESS-SIGN": self._sign(ts, method, path, body),
            "ACCESS-TIMESTAMP": ts,
            "ACCESS-PASSPHRASE": self._passphrase,
            "Content-Type": "application/json",
        }
        if self._demo:
            headers["paptrading"] = "1"
        return headers

    async def _public_get(self, path: str, params: dict) -> dict:
        try:
            resp = await self._client.get(path, params=params)
        except httpx.TimeoutException as e:
            raise ResponseLost(str(e)) from e
        payload = resp.json()
        if payload.get("code") != "00000":
            raise ExchangeError(payload.get("code", "?"), payload.get("msg", ""))
        return payload

    async def _private(self, method: str, path: str, params: dict | None = None,
                       body: dict | None = None) -> dict:
        body_str = json.dumps(body, separators=(",", ":")) if body else ""
        full_path = path
        if params:
            qs = "&".join(f"{k}={v}" for k, v in params.items())
            full_path = f"{path}?{qs}"
        headers = self._auth_headers(method, full_path, body_str)
        try:
            if method == "GET":
                resp = await self._client.get(path, params=params, headers=headers)
            else:
                resp = await self._client.post(path, content=body_str, headers=headers)
        except httpx.TimeoutException as e:
            raise ResponseLost(str(e)) from e
        payload = resp.json()
        if payload.get("code") != "00000":
            raise ExchangeError(payload.get("code", "?"), payload.get("msg", ""))
        return payload

    _GRANULARITY = {"1m": "1min", "5m": "5min", "15m": "15min", "1H": "1h"}

    async def get_candles(self, inst_id: str, bar: str = "1m",
                          limit: int = 100) -> list[dict]:
        payload = await self._public_get(
            "/api/v2/spot/market/candles",
            {"symbol": inst_id.replace("-", ""),
             "granularity": self._GRANULARITY.get(bar, bar),
             "limit": str(limit)},
        )
        rows = payload["data"]  # oldest first: [ts,o,h,l,c,baseVol,quoteVol]
        return [
            {"ts": int(r[0]), "o": Decimal(r[1]), "h": Decimal(r[2]),
             "l": Decimal(r[3]), "c": Decimal(r[4]),
             "vol": Decimal(r[5]) if r[5] else None}
            for r in sorted(rows, key=lambda r: int(r[0]))
        ]

    async def get_ticker(self, inst_id: str) -> dict:
        # Bitget spot symbols have no separator: BTC-USDT -> BTCUSDT
        payload = await self._public_get(
            "/api/v2/spot/market/tickers", {"symbol": inst_id.replace("-", "")}
        )
        d = payload["data"][0]
        return {
            "instId": d["symbol"],
            "last": Decimal(d["lastPr"]),
            "bidPx": Decimal(d["bidPr"]) if d.get("bidPr") else None,
            "askPx": Decimal(d["askPr"]) if d.get("askPr") else None,
            "vol24h": Decimal(d["baseVolume"]) if d.get("baseVolume") else None,
            "ts": d.get("ts"),
        }

    async def place_order(self, req: OrderRequest) -> OrderResult:
        if req.market != "spot":
            raise ExchangeError("UNSUPPORTED", "Bitget adapter supports spot only (MVP)")
        body = {
            "symbol": req.inst_id,
            "side": req.side,
            "orderType": req.ord_type,
            "clientOid": req.client_order_id,
            "size": str(req.sz),
        }
        if req.ord_type == "market":
            body["force"] = "normal"
            if req.side == "buy":
                # Bitget spot market buy expects quote amount; keep size passthrough per spec
                pass
        else:
            body["force"] = "gtc"
            if req.px is not None:
                body["price"] = str(req.px)

        payload = await self._private("POST", "/api/v2/spot/trade/place-order", body=body)
        d = payload["data"]
        return OrderResult(
            client_order_id=req.client_order_id,
            exchange_order_id=d["orderId"],
            status="live",
            raw=d,
        )

    async def get_order_by_client_id(
        self, client_order_id: str, inst_id: str | None = None
    ) -> OrderResult | None:
        params = {"clientOid": client_order_id}
        payload = await self._private(
            "GET", "/api/v2/spot/trade/orderInfo", params=params
        )
        data = payload.get("data") or []
        if not data:
            return None
        d = data[0]
        return OrderResult(
            client_order_id=d.get("clientOid", client_order_id),
            exchange_order_id=d["orderId"],
            status=STATE_MAP.get(d.get("status", ""), d.get("status", "live")),
            filled_sz=Decimal(d["baseVolume"]) if d.get("baseVolume") else Decimal("0"),
            avg_px=Decimal(d["priceAvg"]) if d.get("priceAvg") else None,
            raw=d,
        )

    async def get_open_orders(self) -> list[OrderResult]:
        payload = await self._private("GET", "/api/v2/spot/trade/unfilled-orders")
        return [
            OrderResult(
                client_order_id=d.get("clientOid", ""),
                exchange_order_id=d["orderId"],
                status=STATE_MAP.get(d.get("status", ""), "live"),
                filled_sz=Decimal(d["baseVolume"]) if d.get("baseVolume") else Decimal("0"),
                raw=d,
            )
            for d in payload.get("data", [])
        ]

    async def cancel_order(
        self, client_order_id: str, inst_id: str | None = None
    ) -> OrderResult | None:
        body = {"clientOid": client_order_id}
        if inst_id:
            body["symbol"] = inst_id
        payload = await self._private("POST", "/api/v2/spot/trade/cancel-order", body=body)
        d = payload["data"]
        return OrderResult(
            client_order_id=client_order_id,
            exchange_order_id=d.get("orderId", ""),
            status="cancelled",
            raw=d,
        )
