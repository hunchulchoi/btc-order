from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import verify_secret
from app.config import settings
from app.db.session import get_session
from app.schemas.signal import SignalIn, SignalOut
from app.services.signal_service import ingest_signal

router = APIRouter(dependencies=[Depends(verify_secret)])

# Demo deployments are shared via read-only links — never accept order
# types that can cross the spread, regardless of which secret presented.
DEMO_ALLOWED_ORD_TYPES = {"limit", "post_only"}


@router.post("/signals", response_model=SignalOut, status_code=status.HTTP_201_CREATED)
async def create_signal(
    payload: SignalIn,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
):
    if settings.demo_trading and payload.ord_type not in DEMO_ALLOWED_ORD_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"demo mode allows ordType {sorted(DEMO_ALLOWED_ORD_TYPES)} only",
        )
    signal, created = ingest_signal(session, payload)
    if not created:
        response.status_code = status.HTTP_409_CONFLICT
        return SignalOut(signal_id=signal.signal_id, status="ignored_duplicate")
    engine = getattr(request.app.state, "engine", None)
    if engine is not None:
        await engine.submit(signal.signal_id)
    return SignalOut(signal_id=signal.signal_id, status=signal.status)
