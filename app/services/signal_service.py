from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Signal
from app.schemas.signal import SignalIn


def ingest_signal(session: Session, payload: SignalIn) -> tuple[Signal, bool]:
    """Persist a signal. Returns (signal, created). Idempotent on signal_id."""
    existing = session.execute(
        select(Signal).where(Signal.signal_id == payload.signal_id)
    ).scalar_one_or_none()
    if existing is not None:
        if existing.status == "received":
            from app.services.state_machine import transition

            transition(
                session, existing, "ignored_duplicate",
                actor="api", reason="duplicate signal_id",
            )
        return existing, False

    signal = Signal(
        signal_id=payload.signal_id,
        exchange=payload.exchange,
        inst_id=payload.inst_id,
        market=payload.market,
        side=payload.side,
        ord_type=payload.ord_type,
        px=payload.px,
        sz=payload.sz,
        status="received",
        raw_json=payload.model_dump(mode="json", by_alias=True),
    )
    session.add(signal)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        existing = session.execute(
            select(Signal).where(Signal.signal_id == payload.signal_id)
        ).scalar_one()
        return existing, False
    return signal, True
