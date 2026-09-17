from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.api.deps import verify_secret
from app.db.session import get_session
from app.schemas.signal import SignalIn, SignalOut
from app.services.signal_service import ingest_signal

router = APIRouter(dependencies=[Depends(verify_secret)])


@router.post("/signals", response_model=SignalOut, status_code=status.HTTP_201_CREATED)
def create_signal(
    payload: SignalIn,
    response: Response,
    session: Session = Depends(get_session),
):
    signal, created = ingest_signal(session, payload)
    if not created:
        response.status_code = status.HTTP_409_CONFLICT
        return SignalOut(signal_id=signal.signal_id, status="ignored_duplicate")
    return SignalOut(signal_id=signal.signal_id, status=signal.status)
