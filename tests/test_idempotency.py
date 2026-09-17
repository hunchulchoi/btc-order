import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.config import settings


@pytest.fixture()
def session():
    eng = create_engine(settings.database_url)
    with eng.connect() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        conn.commit()
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(cfg, "head")
    with Session(eng) as s:
        yield s
    eng.dispose()


@pytest.fixture()
def signal(session):
    from app.db.models import Signal

    s = Signal(
        signal_id="sig-idem-1",
        exchange="okx",
        inst_id="BTC-USDT",
        market="spot",
        side="buy",
        ord_type="limit",
        px="50000",
        sz="0.01",
        status="received",
        raw_json={},
    )
    session.add(s)
    session.commit()
    return s


def test_client_order_id_deterministic():
    from app.domain.idempotency import client_order_id

    a = client_order_id("okx", "sig-1")
    b = client_order_id("okx", "sig-1")
    assert a == b
    assert len(a) <= 32
    assert a.isalnum() or all(c.isalnum() or c in "-_" for c in a)


def test_client_order_id_differs_per_exchange_and_signal():
    from app.domain.idempotency import client_order_id

    assert client_order_id("okx", "sig-1") != client_order_id("bitget", "sig-1")
    assert client_order_id("okx", "sig-1") != client_order_id("okx", "sig-2")


@pytest.mark.asyncio
async def test_place_creates_order_with_deterministic_client_id(session, signal):
    from app.adapters.fake import FakeAdapter
    from app.services.order_service import place_order

    adapter = FakeAdapter("okx")
    order = await place_order(session, signal, adapter)
    assert order.client_order_id
    assert order.exchange_order_id is not None
    assert adapter.place_calls == 1


@pytest.mark.asyncio
async def test_retry_same_signal_does_not_double_place(session, signal):
    from app.adapters.fake import FakeAdapter
    from app.services.order_service import place_order

    adapter = FakeAdapter("okx")
    o1 = await place_order(session, signal, adapter)
    o2 = await place_order(session, signal, adapter)
    assert o1.client_order_id == o2.client_order_id
    assert adapter.place_calls == 1

    from app.db.models import Order

    rows = session.execute(select(Order)).scalars().all()
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_lost_response_with_no_remote_marks_unknown(session, signal):
    """Response lost AND exchange has no order -> 'unknown' (not failed), recoverable."""
    from app.adapters.fake import FakeAdapter
    from app.services.order_service import place_order

    adapter = FakeAdapter("okx")
    adapter.place_order = _place_raises_lost  # type: ignore[method-assign]

    order = await place_order(session, signal, adapter)
    assert order.status == "unknown"

    from app.db.models import ErrorEvent
    ev = session.execute(select(ErrorEvent)).scalars().all()
    assert len(ev) == 1 and ev[0].code == "RESPONSE_LOST"


async def _place_raises_lost(req):
    from app.adapters.base import ResponseLost

    raise ResponseLost("lost")


@pytest.mark.asyncio
async def test_lost_response_recovers_via_client_id_lookup(session, signal):
    """Place succeeded on exchange but response lost: re-place must GET-confirm, not blind retry."""
    from app.adapters.fake import FakeAdapter
    from app.services.order_service import place_order

    adapter = FakeAdapter("okx")
    adapter.drop_next_response = True  # place lands on exchange, response never returns

    order1 = await place_order(session, signal, adapter)
    assert order1.status in ("live", "placed", "created")
    assert order1.exchange_order_id is not None  # recovered via lookup

    order2 = await place_order(session, signal, adapter)
    assert adapter.place_calls == 1
    assert order2.client_order_id == order1.client_order_id
