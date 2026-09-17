from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings


@pytest.fixture()
def session_factory():
    eng = create_engine(settings.database_url)
    with eng.connect() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        conn.commit()
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(cfg, "head")
    yield sessionmaker(bind=eng, expire_on_commit=False)
    eng.dispose()


def seed_signal(sf, signal_id, exchange="okx", status="routed"):
    from app.db.models import Signal

    with sf() as s:
        sig = Signal(
            signal_id=signal_id, exchange=exchange, inst_id="BTC-USDT",
            market="spot", side="buy", ord_type="market", sz="0.01",
            status=status, raw_json={},
        )
        s.add(sig)
        s.commit()
        return sig.id


def seed_order(sf, sig_pk, signal_id, status="live", exchange="okx", cid=None):
    from app.db.models import Order
    from app.domain.idempotency import client_order_id

    with sf() as s:
        order = Order(
            signal_id=sig_pk, exchange=exchange,
            client_order_id=cid or client_order_id(exchange, signal_id),
            inst_id="BTC-USDT", side="buy", ord_type="market",
            sz=Decimal("0.01"), status=status,
        )
        s.add(order)
        s.commit()
        return order.id


def get_order_status(sf, order_pk):
    from app.db.models import Order

    with sf() as s:
        o = s.get(Order, order_pk)
        return o.status, o.filled_sz, o.exchange_order_id


async def test_open_order_reconciled_to_filled(session_factory):
    """Crash recovery: local 'live' order actually filled on exchange."""
    from app.adapters.fake import FakeAdapter
    from app.adapters.base import OrderResult
    from app.domain.idempotency import client_order_id
    from app.engine.recovery import recover

    adapter = FakeAdapter("okx")
    cid = client_order_id("okx", "sig-rec-1")
    adapter._orders[cid] = OrderResult(
        client_order_id=cid, exchange_order_id="okx-99",
        status="filled", filled_sz=Decimal("0.01"), avg_px=Decimal("50000"),
    )

    sig_pk = seed_signal(session_factory, "sig-rec-1", status="routed")
    order_pk = seed_order(session_factory, sig_pk, "sig-rec-1", status="live")

    await recover(session_factory, {"okx": adapter})

    status, filled, exid = get_order_status(session_factory, order_pk)
    assert status == "filled"
    assert filled == Decimal("0.01")
    assert exid == "okx-99"
    assert adapter.place_calls == 0  # no re-place during recovery


async def test_open_order_cancelled_on_exchange(session_factory):
    from app.adapters.base import OrderResult
    from app.adapters.fake import FakeAdapter
    from app.domain.idempotency import client_order_id
    from app.engine.recovery import recover

    adapter = FakeAdapter("okx")
    cid = client_order_id("okx", "sig-rec-2")
    adapter._orders[cid] = OrderResult(
        client_order_id=cid, exchange_order_id="okx-100", status="cancelled",
    )
    sig_pk = seed_signal(session_factory, "sig-rec-2", status="routed")
    order_pk = seed_order(session_factory, sig_pk, "sig-rec-2", status="live")

    await recover(session_factory, {"okx": adapter})
    status, _, _ = get_order_status(session_factory, order_pk)
    assert status == "cancelled"


async def test_order_missing_on_exchange_marked_failed(session_factory):
    from app.adapters.fake import FakeAdapter
    from app.db.models import ErrorEvent
    from app.engine.recovery import recover

    adapter = FakeAdapter("okx")  # empty book
    sig_pk = seed_signal(session_factory, "sig-rec-3", status="routed")
    order_pk = seed_order(session_factory, sig_pk, "sig-rec-3", status="live")

    await recover(session_factory, {"okx": adapter})
    status, _, _ = get_order_status(session_factory, order_pk)
    assert status == "failed"

    with session_factory() as s:
        ev = s.execute(select(ErrorEvent)).scalars().all()
        assert len(ev) == 1
        assert ev[0].code == "NOT_FOUND_ON_EXCHANGE"


async def test_routed_signal_without_order_replaced_once(session_factory):
    """kill -9 between 'routed' transition and place: recovery re-drives idempotently."""
    from app.adapters.fake import FakeAdapter
    from app.db.models import Order
    from app.engine.recovery import recover

    adapter = FakeAdapter("okx")
    seed_signal(session_factory, "sig-rec-4", status="routed")  # no order row

    await recover(session_factory, {"okx": adapter})
    assert adapter.place_calls == 1

    with session_factory() as s:
        orders = s.execute(select(Order)).scalars().all()
        assert len(orders) == 1
        assert orders[0].status == "live"

    # second recovery run — idempotent, no dup place
    await recover(session_factory, {"okx": adapter})
    assert adapter.place_calls == 1


async def test_received_signal_reprocessed(session_factory):
    """Signal stuck at 'received' (crash before consume) gets processed."""
    from app.adapters.fake import FakeAdapter
    from app.engine.recovery import recover

    adapter = FakeAdapter("okx")
    seed_signal(session_factory, "sig-rec-5", status="received")

    await recover(session_factory, {"okx": adapter})
    assert adapter.place_calls == 1
    from app.db.models import Signal
    with session_factory() as s:
        st = s.execute(select(Signal.status).where(Signal.signal_id == "sig-rec-5")).scalar_one()
        assert st == "done"
