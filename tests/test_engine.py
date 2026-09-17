import asyncio
import time

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings


@pytest.fixture()
def db_setup():
    eng = create_engine(settings.database_url)
    with eng.connect() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        conn.commit()
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(cfg, "head")
    yield sessionmaker(bind=eng, expire_on_commit=False)
    eng.dispose()


def make_signal(session_factory, signal_id, exchange, ord_type="market", px=None):
    from app.db.models import Signal

    with session_factory() as s:
        sig = Signal(
            signal_id=signal_id, exchange=exchange, inst_id="BTC-USDT",
            market="spot", side="buy", ord_type=ord_type, px=px, sz="0.01",
            status="received", raw_json={},
        )
        s.add(sig)
        s.commit()
        return sig.id


def get_signal_status(session_factory, signal_id):
    from app.db.models import Signal

    with session_factory() as s:
        return s.execute(
            select(Signal.status).where(Signal.signal_id == signal_id)
        ).scalar_one()


def get_order(session_factory, signal_id):
    from app.db.models import Order, Signal

    with session_factory() as s:
        sig = s.execute(select(Signal).where(Signal.signal_id == signal_id)).scalar_one()
        return s.execute(select(Order).where(Order.signal_id == sig.id)).scalar_one_or_none()


async def test_token_bucket_limits_rate():
    from app.engine.ratelimit import TokenBucket

    bucket = TokenBucket(rate=10, capacity=2)
    t0 = time.monotonic()
    for _ in range(4):
        await bucket.acquire()
    elapsed = time.monotonic() - t0
    assert elapsed >= 0.15  # 2 extra tokens at 10/s ≈ 0.2s


async def test_exchanges_isolated_no_head_of_line_blocking(db_setup):
    from app.adapters.fake import FakeAdapter
    from app.engine.consumer import Engine

    okx = FakeAdapter("okx", latency=0.3)
    bitget = FakeAdapter("bitget", latency=0.0)
    engine = Engine(db_setup, {"okx": okx, "bitget": bitget})
    await engine.start()

    make_signal(db_setup, "sig-eng-okx", "okx")
    make_signal(db_setup, "sig-eng-btg", "bitget")

    t0 = time.monotonic()
    await engine.submit("sig-eng-okx")
    await engine.submit("sig-eng-btg")

    await engine.wait_done("sig-eng-btg", timeout=2)
    fast_done = time.monotonic() - t0
    assert fast_done < 0.3  # bitget finished while okx still in flight
    assert get_signal_status(db_setup, "sig-eng-btg") == "done"

    await engine.wait_done("sig-eng-okx", timeout=2)
    assert get_signal_status(db_setup, "sig-eng-okx") == "done"
    await engine.stop()


async def test_rate_limit_applied_in_worker(db_setup):
    from app.adapters.fake import FakeAdapter
    from app.engine.consumer import Engine

    adapter = FakeAdapter("okx")
    engine = Engine(db_setup, {"okx": adapter}, rate_per_sec=20, burst=1)
    await engine.start()

    for i in range(3):
        make_signal(db_setup, f"sig-rl-{i}", "okx")
        await engine.submit(f"sig-rl-{i}")

    t0 = time.monotonic()
    for i in range(3):
        await engine.wait_done(f"sig-rl-{i}", timeout=3)
    elapsed = time.monotonic() - t0
    # burst=1, 20/s → 2 extra acquires ≈ 0.1s minimum
    assert elapsed >= 0.08
    assert adapter.place_calls == 3
    await engine.stop()


async def test_failure_marks_signal_failed_and_error_event(db_setup):
    from app.adapters.base import ExchangeError
    from app.adapters.fake import FakeAdapter
    from app.engine.consumer import Engine

    adapter = FakeAdapter("okx")
    adapter.fail_next_with = ExchangeError("51000", "insufficient balance")
    engine = Engine(db_setup, {"okx": adapter})
    await engine.start()

    make_signal(db_setup, "sig-eng-fail", "okx")
    await engine.submit("sig-eng-fail")
    await engine.wait_done("sig-eng-fail", timeout=2)

    assert get_signal_status(db_setup, "sig-eng-fail") == "failed"
    order = get_order(db_setup, "sig-eng-fail")
    assert order is not None and order.status == "failed"

    from app.db.models import ErrorEvent
    with db_setup() as s:
        ev = s.execute(select(ErrorEvent)).scalars().all()
        assert len(ev) == 1
        assert ev[0].code == "51000"
    await engine.stop()


async def test_graceful_shutdown_drains_queue(db_setup):
    from app.adapters.fake import FakeAdapter
    from app.engine.consumer import Engine

    adapter = FakeAdapter("okx", latency=0.05)
    engine = Engine(db_setup, {"okx": adapter})
    await engine.start()

    for i in range(3):
        make_signal(db_setup, f"sig-sd-{i}", "okx")
        await engine.submit(f"sig-sd-{i}")

    await engine.stop(timeout=5)  # drains in-flight + queued
    assert adapter.place_calls == 3
    for i in range(3):
        assert get_signal_status(db_setup, f"sig-sd-{i}") == "done"
