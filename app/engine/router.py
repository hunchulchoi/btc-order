from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Signal


def resolve_exchange(session_factory: sessionmaker, signal_id: str) -> str | None:
    with session_factory() as session:
        return session.execute(
            select(Signal.exchange).where(Signal.signal_id == signal_id)
        ).scalar_one_or_none()
