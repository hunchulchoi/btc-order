import itertools
import time
from decimal import Decimal

from app.adapters.base import OrderRequest, OrderResult, ResponseLost


class FakeAdapter:
    """In-memory exchange adapter for tests. Maintains an order book keyed by client_order_id."""

    def __init__(self, name: str, latency: float = 0.0):
        self.name = name
        self.latency = latency
        self.place_calls = 0
        self.drop_next_response = False
        self.fail_next_with: Exception | None = None
        self._orders: dict[str, OrderResult] = {}
        self._seq = itertools.count(1)

    async def get_ticker(self, inst_id: str) -> dict:
        return {
            "instId": inst_id,
            "last": Decimal("50000"),
            "bidPx": Decimal("49999.5"),
            "askPx": Decimal("50000.5"),
            "ts": int(time.time() * 1000),
            "demo": True,
        }

    async def get_candles(self, inst_id: str, bar: str = "1m",
                          limit: int = 100) -> list[dict]:
        now = int(time.time() * 1000)
        return [
            {"ts": now - i * 60_000, "o": Decimal("50000"), "h": Decimal("50010"),
             "l": Decimal("49990"), "c": Decimal("50005"), "vol": Decimal("1")}
            for i in range(min(limit, 10) - 1, -1, -1)
        ]

    async def place_order(self, req: OrderRequest) -> OrderResult:
        import asyncio

        self.place_calls += 1
        if self.latency:
            await asyncio.sleep(self.latency)
        if self.fail_next_with is not None:
            exc, self.fail_next_with = self.fail_next_with, None
            raise exc

        result = OrderResult(
            client_order_id=req.client_order_id,
            exchange_order_id=f"{self.name}-{next(self._seq)}",
            status="live",
            filled_sz=Decimal("0"),
        )
        self._orders[req.client_order_id] = result
        if self.drop_next_response:
            self.drop_next_response = False
            raise ResponseLost("response dropped after place")
        return result

    async def get_order_by_client_id(
        self, client_order_id: str, inst_id: str | None = None
    ) -> OrderResult | None:
        return self._orders.get(client_order_id)

    async def get_open_orders(self) -> list[OrderResult]:
        return [o for o in self._orders.values() if o.status in ("live", "partially_filled")]

    async def cancel_order(
        self, client_order_id: str, inst_id: str | None = None
    ) -> OrderResult | None:
        order = self._orders.get(client_order_id)
        if order is not None:
            order.status = "cancelled"
        return order

    def set_status(self, client_order_id: str, status: str, filled_sz: Decimal = Decimal("0")):
        self._orders[client_order_id].status = status
        self._orders[client_order_id].filled_sz = filled_sz
