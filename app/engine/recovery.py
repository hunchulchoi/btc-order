import asyncio
import logging

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.adapters.base import ExchangeAdapter
from app.db.models import Order, Signal
from app.engine.ratelimit import TokenBucket
from app.services.order_service import RECONCILE_STATUSES, place_order
from app.services.reconcile import reconcile_order
from app.services.state_machine import InvalidTransition, transition

log = logging.getLogger(__name__)

INCOMPLETE_SIGNAL_STATES = ("received", "accepted", "routed")


async def recover(
    session_factory: sessionmaker,
    adapters: dict[str, ExchangeAdapter],
    rate_per_sec: float = 5.0,
) -> dict:
    """Restart recovery: reconcile open orders vs exchange REST, then re-drive
    signals that never reached a terminal state. Idempotent — never double-places.
    Exchanges are recovered in parallel; per-item failures don't abort the rest."""
    stats = {"reconciled": 0, "replaced": 0, "failed": 0}

    async def _recover_exchange(name: str, adapter: ExchangeAdapter) -> dict:
        limiter = TokenBucket(rate_per_sec, capacity=1)
        local = {"reconciled": 0, "replaced": 0, "failed": 0}

        def _bump(field: str, n: int = 1):
            local[field] += n

        async def _reconcile_orders():
            with session_factory() as session:
                orders = session.execute(
                    select(Order).where(
                        Order.status.in_(RECONCILE_STATUSES), Order.exchange == name
                    )
                ).scalars().all()
                order_ids = [o.id for o in orders]
            for oid in order_ids:
                try:
                    await limiter.acquire()
                    with session_factory() as session:
                        order = session.get(Order, oid)
                        await reconcile_order(session, order, adapter)
                        _bump("reconciled")
                        if order.status == "failed":
                            _bump("failed")
                except Exception:
                    log.exception("recover: reconcile failed for order %s", oid)
                    _bump("failed")

        async def _redrive_signals():
            with session_factory() as session:
                signals = session.execute(
                    select(Signal.id).where(
                        Signal.status.in_(INCOMPLETE_SIGNAL_STATES),
                        Signal.exchange == name,
                    )
                ).scalars().all()
            for sig_pk in signals:
                try:
                    await limiter.acquire()
                    with session_factory() as session:
                        signal = session.get(Signal, sig_pk)
                        if signal.status == "received":
                            transition(session, signal, "accepted", actor="recovery")
                        if signal.status == "accepted":
                            transition(session, signal, "routed", actor="recovery")
                        order = await place_order(session, signal, adapter)
                        if order.status == "failed":
                            transition(session, signal, "failed", actor="recovery",
                                       reason="order failed during recovery")
                            _bump("failed")
                        elif order.status == "unknown":
                            log.warning("recovery: order %s still unknown",
                                        order.client_order_id)
                        else:
                            transition(session, signal, "done", actor="recovery")
                            _bump("replaced")
                except Exception:
                    log.exception("recover: re-drive failed for signal pk=%s", sig_pk)
                    _bump("failed")

        await _reconcile_orders()
        await _redrive_signals()
        return local

    results = await asyncio.gather(
        *(_recover_exchange(n, a) for n, a in adapters.items()),
        return_exceptions=True,
    )
    for r in results:
        if isinstance(r, Exception):
            log.exception("recover: exchange task crashed", exc_info=r)
            stats["failed"] += 1
        else:
            for k in stats:
                stats[k] += r[k]

    log.info("recovery complete: %s", stats)
    return stats
