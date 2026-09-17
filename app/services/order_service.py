from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.base import ExchangeAdapter, ExchangeError, OrderRequest, OrderResult, ResponseLost
from app.db.models import ErrorEvent, Order, Signal
from app.domain.idempotency import client_order_id

OPEN_STATUSES = {"created", "live", "partially_filled"}


def _to_request(signal: Signal, cid: str) -> OrderRequest:
    raw = signal.raw_json or {}
    return OrderRequest(
        client_order_id=cid,
        inst_id=signal.inst_id,
        market=signal.market,
        side=signal.side,
        ord_type=signal.ord_type,
        px=signal.px,
        sz=signal.sz,
        reduce_only=raw.get("reduceOnly"),
        pos_side=raw.get("posSide"),
        time_in_force=raw.get("timeInForce"),
    )


def _persist(session: Session, signal: Signal, cid: str, result: OrderResult | None,
             status: str) -> Order:
    order = Order(
        signal_id=signal.id,
        exchange=signal.exchange,
        client_order_id=cid,
        exchange_order_id=result.exchange_order_id if result else None,
        inst_id=signal.inst_id,
        side=signal.side,
        ord_type=signal.ord_type,
        px=signal.px,
        sz=signal.sz,
        filled_sz=result.filled_sz if result else 0,
        status=status,
        raw_json=result.raw if result else None,
    )
    session.add(order)
    session.commit()
    return order


def _record_error(session: Session, signal: Signal, code: str, message: str,
                  order: Order | None = None) -> None:
    session.add(ErrorEvent(
        signal_id=signal.id,
        order_id=order.id if order else None,
        code=code,
        message=message,
    ))
    session.commit()


def _local_by_cid(session: Session, cid: str) -> Order | None:
    return session.execute(
        select(Order).where(Order.client_order_id == cid)
    ).scalar_one_or_none()


async def place_order(session: Session, signal: Signal, adapter: ExchangeAdapter) -> Order:
    """Idempotent place. No blind retry: ambiguous results are resolved via
    get_order_by_client_id before any new place attempt."""
    cid = client_order_id(signal.exchange, signal.signal_id)

    existing = _local_by_cid(session, cid)
    if existing is not None:
        return existing

    remote = await adapter.get_order_by_client_id(cid)
    if remote is not None:
        return _persist(session, signal, cid, remote, remote.status)

    try:
        result = await adapter.place_order(_to_request(signal, cid))
    except ResponseLost:
        remote = await adapter.get_order_by_client_id(cid)
        if remote is not None:
            return _persist(session, signal, cid, remote, remote.status)
        order = _persist(session, signal, cid, None, "failed")
        _record_error(session, signal, "RESPONSE_LOST",
                      "place response lost and client-order lookup returned nothing", order)
        return order
    except ExchangeError as e:
        order = _persist(session, signal, cid, None, "failed")
        _record_error(session, signal, e.code, str(e), order)
        return order

    return _persist(session, signal, cid, result, result.status)
