from sqlalchemy.orm import Session

from app.db.models import Signal, SignalStateEvent
from app.domain.signal_state import can_transition


class InvalidTransition(Exception):
    pass


def transition(
    session: Session,
    signal: Signal,
    to_state: str,
    *,
    actor: str,
    reason: str | None = None,
) -> Signal:
    """Move signal to to_state if legal, persist the transition event atomically."""
    if not can_transition(signal.status, to_state):
        raise InvalidTransition(f"{signal.status} -> {to_state}")

    event = SignalStateEvent(
        signal_id=signal.id,
        from_state=signal.status,
        to_state=to_state,
        actor=actor,
        reason=reason,
    )
    signal.status = to_state
    session.add(event)
    session.commit()
    return signal
