import asyncio

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.adapters.base import ExchangeAdapter, ExchangeError, OrderRequest, OrderResult, ResponseLost
from app.db.models import ErrorEvent, Order, Signal
from app.domain.idempotency import client_order_id
from app.services.notify import Notifier

OPEN_STATUSES = {"created", "live", "partially_filled"}
RECONCILE_STATUSES = OPEN_STATUSES | {"unknown"}
CONFIRM_RETRIES = 3
CONFIRM_BACKOFF = 0.2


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


def _record_error(session: Session, signal: Signal, code: str, message: str,
                  order: Order | None = None) -> None:
    session.add(ErrorEvent(
        signal_id=signal.id,
        order_id=order.id if order else None,
        code=code,
        message=message,
    ))


def _local_by_cid(session: Session, cid: str) -> Order | None:
    return session.execute(
        select(Order).where(Order.client_order_id == cid)
    ).scalar_one_or_none()


def _claim(session: Session, signal: Signal, cid: str) -> Order | None:
    """Insert a 'created' placeholder to claim the client_order_id.
    Returns None if another process already claimed it."""
    order = Order(
        signal_id=signal.id,
        exchange=signal.exchange,
        client_order_id=cid,
        inst_id=signal.inst_id,
        side=signal.side,
        ord_type=signal.ord_type,
        px=signal.px,
        sz=signal.sz,
        status="created",
    )
    session.add(order)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        return None
    return order


def _apply_remote(order: Order, result: OrderResult) -> None:
    order.exchange_order_id = result.exchange_order_id
    order.status = result.status
    order.filled_sz = result.filled_sz
    order.raw_json = result.raw


async def _confirm(adapter: ExchangeAdapter, cid: str) -> OrderResult | None:
    """GET-confirm with backoff — exchange read replicas can lag a just-placed order."""
    for attempt in range(CONFIRM_RETRIES):
        remote = await adapter.get_order_by_client_id(cid)
        if remote is not None:
            return remote
        if attempt < CONFIRM_RETRIES - 1:
            await asyncio.sleep(CONFIRM_BACKOFF * (2 ** attempt))
    return None


async def place_order(
    session: Session,
    signal: Signal,
    adapter: ExchangeAdapter,
    notifier: Notifier | None = None,
) -> Order:
    """Idempotent place. No blind retry: ambiguous results are resolved via
    get_order_by_client_id before any new place attempt."""
    cid = client_order_id(signal.exchange, signal.signal_id)

    existing = _local_by_cid(session, cid)
    if existing is not None:
        return existing

    remote = await adapter.get_order_by_client_id(cid)
    if remote is not None:
        order = _claim(session, signal, cid)
        if order is None:
            return _local_by_cid(session, cid)
        _apply_remote(order, remote)
        session.commit()
        return order

    order = _claim(session, signal, cid)
    if order is None:
        return _local_by_cid(session, cid)

    try:
        result = await adapter.place_order(_to_request(signal, cid))
    except ResponseLost:
        remote = await _confirm(adapter, cid)
        if remote is not None:
            _apply_remote(order, remote)
        else:
            order.status = "unknown"
            _record_error(session, signal, "RESPONSE_LOST",
                          "place response lost; client-order lookup empty after retries", order)
            if notifier:
                await notifier.send("주문 상태 불명", f"signal={signal.signal_id} cid={cid}")
    except ExchangeError as e:
        order.status = "failed"
        _record_error(session, signal, e.code, str(e), order)
        if notifier:
            await notifier.send("주문 실패", f"signal={signal.signal_id} {e.code}: {e}")
    else:
        _apply_remote(order, result)

    session.commit()
    return order
