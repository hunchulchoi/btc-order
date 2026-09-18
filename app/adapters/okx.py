import base64
import hashlib
import hmac
import json
from datetime import datetime, timezone
from decimal import Decimal

import httpx

from app.adapters.base import (
    ExchangeError,
    OrderRequest,
    OrderResult,
    ResponseLost,
)

BASE_URL = "https://www.okx.com"

STATE_MAP = {
    "live": "live",
    "partially_filled": "partially_filled",
    "filled": "filled",
    "canceled": "cancelled",
    "mmp_canceled": "cancelled",
}


class OkxAdapter:
    name = "okx"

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
        msg = f"{timestamp}{method}{path}{body}"
        mac = hmac.new(self._secret.encode(), msg.encode(), hashlib.sha256)
        return base64.b64encode(mac.digest()).decode()

    def _auth_headers(self, method: str, path: str, body: str = "") -> dict:
        ts = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        headers = {
            "OK-ACCESS-KEY": self._key,
            "OK-ACCESS-SIGN": self._sign(ts, method, path, body),
            "OK-ACCESS-TIMESTAMP": ts,
            "OK-ACCESS-PASSPHRASE": self._passphrase,
        }
        if self._demo:
            headers["x-simulated-trading"] = "1"
        return headers

    async def _public_get(self, path: str, params: dict) -> dict:
        try:
            resp = await self._client.get(path, params=params)
        except httpx.TimeoutException as e:
            raise ResponseLost(str(e)) from e
        payload = resp.json()
        if payload.get("code") != "0":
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
        if payload.get("code") != "0":
            raise ExchangeError(payload.get("code", "?"), payload.get("msg", ""))
        return payload

    async def get_candles(self, inst_id: str, bar: str = "1m",
                          limit: int = 100) -> list[dict]:
        payload = await self._public_get(
            "/api/v5/market/candles",
            {"instId": inst_id, "bar": bar, "limit": str(limit)},
        )
        rows = payload["data"]  # newest first: [ts,o,h,l,c,vol,...]
        return [
            {"ts": int(r[0]), "o": Decimal(r[1]), "h": Decimal(r[2]),
             "l": Decimal(r[3]), "c": Decimal(r[4]),
             "vol": Decimal(r[5]) if r[5] else None}
            for r in sorted(rows, key=lambda r: int(r[0]))
        ]

    async def get_ticker(self, inst_id: str) -> dict:
        payload = await self._public_get("/api/v5/market/ticker", {"instId": inst_id})
        d = payload["data"][0]
        return {
            "instId": d["instId"],
            "last": Decimal(d["last"]),
            "bidPx": Decimal(d["bidPx"]) if d.get("bidPx") else None,
            "askPx": Decimal(d["askPx"]) if d.get("askPx") else None,
            "vol24h": Decimal(d["vol24h"]) if d.get("vol24h") else None,
            "ts": d.get("ts"),
        }

    def _td_mode(self, req: OrderRequest) -> str:
        return "cash" if req.market == "spot" else "cross"

    async def place_order(self, req: OrderRequest) -> OrderResult:
        body = {
            "instId": req.inst_id,
            "tdMode": self._td_mode(req),
            "side": req.side,
            "ordType": req.ord_type,
            "clOrdId": req.client_order_id,
            "sz": str(req.sz),
        }
        if req.px is not None:
            body["px"] = str(req.px)
        if req.pos_side:
            body["posSide"] = req.pos_side
        if req.reduce_only is not None:
            body["reduceOnly"] = "true" if req.reduce_only else "false"

        payload = await self._private("POST", "/api/v5/trade/order", body=body)
        d = payload["data"][0]
        if d.get("sCode") != "0":
            raise ExchangeError(d.get("sCode", "?"), d.get("sMsg", ""))
        return OrderResult(
            client_order_id=req.client_order_id,
            exchange_order_id=d["ordId"],
            status="live",
            raw=d,
        )

    async def get_order_by_client_id(
        self, client_order_id: str, inst_id: str | None = None
    ) -> OrderResult | None:
        params = {"clOrdId": client_order_id}
        if inst_id:
            params["instId"] = inst_id
        payload = await self._private("GET", "/api/v5/trade/order", params=params)
        data = payload.get("data") or []
        if not data:
            return None
        d = data[0]
        return OrderResult(
            client_order_id=d.get("clOrdId", client_order_id),
            exchange_order_id=d["ordId"],
            status=STATE_MAP.get(d.get("state", ""), d.get("state", "live")),
            filled_sz=Decimal(d["fillSz"]) if d.get("fillSz") else Decimal("0"),
            avg_px=Decimal(d["avgPx"]) if d.get("avgPx") else None,
            raw=d,
        )

    async def get_open_orders(self) -> list[OrderResult]:
        payload = await self._private("GET", "/api/v5/trade/orders-pending")
        return [
            OrderResult(
                client_order_id=d.get("clOrdId", ""),
                exchange_order_id=d["ordId"],
                status=STATE_MAP.get(d.get("state", ""), "live"),
                filled_sz=Decimal(d["fillSz"]) if d.get("fillSz") else Decimal("0"),
                raw=d,
            )
            for d in payload.get("data", [])
        ]

    async def cancel_order(
        self, client_order_id: str, inst_id: str | None = None
    ) -> OrderResult | None:
        body = {"clOrdId": client_order_id}
        if inst_id:
            body["instId"] = inst_id
        payload = await self._private("POST", "/api/v5/trade/cancel-order", body=body)
        d = payload["data"][0]
        if d.get("sCode") != "0":
            raise ExchangeError(d.get("sCode", "?"), d.get("sMsg", ""))
        return OrderResult(
            client_order_id=client_order_id,
            exchange_order_id=d.get("ordId", ""),
            status="cancelled",
            raw=d,
        )
