import asyncio
import logging

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.adapters.base import ExchangeAdapter
from app.db.models import ErrorEvent, Signal
from app.engine.queues import ExchangeQueues
from app.engine.ratelimit import TokenBucket
from app.engine.router import resolve_exchange
from app.services.order_service import place_order
from app.services.state_machine import InvalidTransition, transition

log = logging.getLogger(__name__)


class Engine:
    def __init__(
        self,
        session_factory: sessionmaker,
        adapters: dict[str, ExchangeAdapter],
        rate_per_sec: float = 5.0,
        burst: float = 5.0,
        notifier=None,
    ):
        self.notifier = notifier
        self._sf = session_factory
        self._adapters = adapters
        self._queues = ExchangeQueues(list(adapters))
        self._limiters = {n: TokenBucket(rate_per_sec, burst) for n in adapters}
        self._workers: list[asyncio.Task] = []
        self._done: dict[str, asyncio.Event] = {}
        self._running = False

    async def start(self) -> None:
        self._running = True
        for name in self._queues.names():
            self._workers.append(
                asyncio.create_task(self._worker(name), name=f"worker-{name}")
            )

    async def submit(self, signal_id: str) -> bool:
        exchange = resolve_exchange(self._sf, signal_id)
        if exchange is None or exchange not in self._adapters:
            return False
        self._done.setdefault(signal_id, asyncio.Event())
        await self._queues.get(exchange).put(signal_id)
        return True

    async def wait_done(self, signal_id: str, timeout: float = 10.0) -> None:
        ev = self._done.setdefault(signal_id, asyncio.Event())
        await asyncio.wait_for(ev.wait(), timeout)

    async def _worker(self, exchange: str) -> None:
        q = self._queues.get(exchange)
        while True:
            signal_id = await q.get()
            try:
                await self._process(exchange, signal_id)
            except Exception:
                log.exception("engine worker failed for %s", signal_id)
                self._record_crash(signal_id)
            finally:
                q.task_done()
                ev = self._done.get(signal_id)
                if ev is not None:
                    ev.set()

    async def _process(self, exchange: str, signal_id: str) -> None:
        with self._sf() as session:
            signal = session.execute(
                select(Signal).where(Signal.signal_id == signal_id)
            ).scalar_one()
            try:
                transition(session, signal, "accepted", actor="engine")
                transition(session, signal, "routed", actor="engine")
            except InvalidTransition:
                log.info("signal %s not processable (status=%s)", signal_id, signal.status)
                return

            log.info("rate-limit acquire exchange=%s signal=%s", exchange, signal_id)
            await self._limiters[exchange].acquire()
            order = await place_order(session, signal, self._adapters[exchange],
                                      notifier=self.notifier)
            if order.status == "failed":
                transition(session, signal, "failed", actor="engine", reason="order failed")
            elif order.status == "unknown":
                log.warning("order %s outcome unknown, leaving signal routed for reconcile",
                            order.client_order_id)
            else:
                transition(session, signal, "done", actor="engine")

    def _record_crash(self, signal_id: str) -> None:
        try:
            with self._sf() as session:
                signal = session.execute(
                    select(Signal).where(Signal.signal_id == signal_id)
                ).scalar_one_or_none()
                session.add(ErrorEvent(
                    signal_id=signal.id if signal else None,
                    code="ENGINE_WORKER_CRASH",
                    message=f"unhandled exception processing {signal_id}",
                ))
                if signal is not None:
                    try:
                        transition(session, signal, "failed", actor="engine",
                                   reason="worker crash")
                    except InvalidTransition:
                        pass
                session.commit()
        except Exception:
            log.exception("failed to record crash for %s", signal_id)

    async def stop(self, timeout: float = 10.0) -> None:
        """Graceful: drain queued signals, then cancel workers."""
        self._running = False
        try:
            await self._queues.drain_all(timeout)
        except TimeoutError:
            log.warning("drain timeout, cancelling workers with pending items")
        finally:
            for w in self._workers:
                w.cancel()
            await asyncio.gather(*self._workers, return_exceptions=True)
            self._workers.clear()
