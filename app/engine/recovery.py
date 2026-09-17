import logging

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.adapters.base import ExchangeAdapter
from app.db.models import Order, Signal
from app.services.order_service import OPEN_STATUSES, place_order
from app.services.reconcile import reconcile_order
from app.services.state_machine import InvalidTransition, transition

log = logging.getLogger(__name__)

INCOMPLETE_SIGNAL_STATES = ("received", "accepted", "routed")


async def recover(session_factory: sessionmaker, adapters: dict[str, ExchangeAdapter]) -> dict:
    """Restart recovery: reconcile open orders vs exchange REST, then re-drive
    signals that never reached a terminal state. Idempotent — never double-places."""
    stats = {"reconciled": 0, "replaced": 0, "failed": 0}

    with session_factory() as session:
        open_orders = session.execute(
            select(Order).where(Order.status.in_(OPEN_STATUSES))
        ).scalars().all()
        for order in open_orders:
            adapter = adapters.get(order.exchange)
            if adapter is None:
                continue
            await reconcile_order(session, order, adapter)
            stats["reconciled"] += 1
            if order.status == "failed":
                stats["failed"] += 1

        stuck = session.execute(
            select(Signal).where(Signal.status.in_(INCOMPLETE_SIGNAL_STATES))
        ).scalars().all()
        for signal in stuck:
            adapter = adapters.get(signal.exchange)
            if adapter is None:
                continue
            try:
                if signal.status == "received":
                    transition(session, signal, "accepted", actor="recovery")
                if signal.status == "accepted":
                    transition(session, signal, "routed", actor="recovery")
                order = await place_order(session, signal, adapter)
                if order.status == "failed":
                    transition(session, signal, "failed", actor="recovery",
                               reason="order failed during recovery")
                    stats["failed"] += 1
                else:
                    transition(session, signal, "done", actor="recovery")
                    stats["replaced"] += 1
            except InvalidTransition:
                log.warning("signal %s stuck at %s", signal.signal_id, signal.status)

    log.info("recovery complete: %s", stats)
    return stats
