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
        signal_id="sig-sm-1",
        exchange="okx",
        inst_id="BTC-USDT",
        market="spot",
        side="buy",
        ord_type="limit",
        px=50000,
        sz=1,
        status="received",
        raw_json={},
    )
    session.add(s)
    session.commit()
    return s


def test_valid_transition_logged(session, signal):
    from app.services.state_machine import transition

    transition(session, signal, "accepted", actor="engine", reason="validated")
    assert signal.status == "accepted"

    from app.db.models import SignalStateEvent

    events = session.execute(
        select(SignalStateEvent).where(SignalStateEvent.signal_id == signal.id)
    ).scalars().all()
    assert len(events) == 1
    assert events[0].from_state == "received"
    assert events[0].to_state == "accepted"
    assert events[0].actor == "engine"
    assert events[0].reason == "validated"
    from datetime import timedelta

    assert events[0].created_at.tzinfo is not None
    assert events[0].created_at.utcoffset() == timedelta(0)


def test_full_happy_path(session, signal):
    from app.services.state_machine import transition

    transition(session, signal, "accepted", actor="engine")
    transition(session, signal, "routed", actor="engine")
    transition(session, signal, "done", actor="engine")
    assert signal.status == "done"


def test_illegal_transition_rejected(session, signal):
    from app.services.state_machine import InvalidTransition, transition

    with pytest.raises(InvalidTransition):
        transition(session, signal, "done", actor="engine")

    session.refresh(signal)
    assert signal.status == "received"

    from app.db.models import SignalStateEvent

    count = session.execute(
        select(SignalStateEvent).where(SignalStateEvent.signal_id == signal.id)
    ).scalars().all()
    assert len(count) == 0


def test_terminal_states_no_further_transition(session, signal):
    from app.services.state_machine import InvalidTransition, transition

    transition(session, signal, "ignored_duplicate", actor="engine")
    assert signal.status == "ignored_duplicate"

    with pytest.raises(InvalidTransition):
        transition(session, signal, "accepted", actor="engine")

    signal2 = type(signal)(
        signal_id="sig-sm-2", exchange="okx", inst_id="BTC-USDT", market="spot",
        side="buy", ord_type="market", sz=1, status="received", raw_json={},
    )
    session.add(signal2)
    session.commit()
    transition(session, signal2, "accepted", actor="engine")
    transition(session, signal2, "routed", actor="engine")
    transition(session, signal2, "failed", actor="engine", reason="exchange error")
    with pytest.raises(InvalidTransition):
        transition(session, signal2, "routed", actor="engine")


def test_duplicate_ingest_does_not_mutate_original(session, signal):
    from app.services.signal_service import ingest_signal
    from app.schemas.signal import SignalIn

    payload = SignalIn(
        signal_id="sig-sm-1", exchange="okx", instId="BTC-USDT", market="spot",
        side="buy", ordType="limit", px="50000", sz="1",
    )
    _, created = ingest_signal(session, payload)
    assert created is False
    session.refresh(signal)
    assert signal.status == "received"


def test_failed_transition_from_accepted(session, signal):
    from app.services.state_machine import transition

    transition(session, signal, "accepted", actor="engine")
    transition(session, signal, "failed", actor="engine", reason="validation")
    session.refresh(signal)
    assert signal.status == "failed"
