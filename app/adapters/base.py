from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol


@dataclass
class OrderRequest:
    client_order_id: str
    inst_id: str
    market: str
    side: str
    ord_type: str
    px: Decimal | None
    sz: Decimal
    reduce_only: bool | None = None
    pos_side: str | None = None
    time_in_force: str | None = None


@dataclass
class OrderResult:
    client_order_id: str
    exchange_order_id: str
    status: str  # live | partially_filled | filled | cancelled
    filled_sz: Decimal = Decimal("0")
    avg_px: Decimal | None = None
    raw: dict | None = None


class ExchangeError(Exception):
    """Definitive exchange-side rejection."""

    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.retryable = retryable


class ResponseLost(Exception):
    """Request sent but response never arrived — order state unknown."""


class ExchangeAdapter(Protocol):
    name: str

    async def place_order(self, req: OrderRequest) -> OrderResult: ...
    async def get_order_by_client_id(
        self, client_order_id: str, inst_id: str | None = None
    ) -> OrderResult | None: ...
    async def get_open_orders(self) -> list[OrderResult]: ...
    async def cancel_order(
        self, client_order_id: str, inst_id: str | None = None
    ) -> OrderResult | None: ...
    async def get_ticker(self, inst_id: str) -> dict: ...
