from sqlalchemy.orm import Session

from app.adapters.base import ExchangeAdapter
from app.db.models import ErrorEvent, Order


async def reconcile_order(session: Session, order: Order, adapter: ExchangeAdapter) -> Order:
    """Sync local order state with exchange REST truth."""
    remote = await adapter.get_order_by_client_id(order.client_order_id)
    if remote is None:
        order.status = "failed"
        session.add(ErrorEvent(
            signal_id=order.signal_id,
            order_id=order.id,
            code="NOT_FOUND_ON_EXCHANGE",
            message=f"client_order_id {order.client_order_id} not found on {order.exchange}",
        ))
    else:
        order.status = remote.status
        order.filled_sz = remote.filled_sz
        order.exchange_order_id = remote.exchange_order_id
        order.raw_json = remote.raw
    session.commit()
    return order
