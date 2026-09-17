import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from sqlalchemy.orm import sessionmaker
from starlette.middleware.base import BaseHTTPMiddleware

from app.api.routes import dashboard, signals
from app.config import settings
from app.db.session import engine as db_engine
from app.engine.consumer import Engine
from app.services.notify import build_notifier

log = logging.getLogger(__name__)


def build_adapters() -> dict:
    """Real adapters when API keys configured; FakeAdapter fallback in demo mode."""
    from app.adapters.fake import FakeAdapter

    adapters = {}
    if settings.okx_api_key:
        from app.adapters.okx import OkxAdapter

        adapters["okx"] = OkxAdapter(
            settings.okx_api_key, settings.okx_api_secret,
            settings.okx_passphrase, demo=settings.demo_trading,
        )
    elif settings.demo_trading:
        adapters["okx"] = FakeAdapter("okx")
    if settings.bitget_api_key:
        from app.adapters.bitget import BitgetAdapter

        adapters["bitget"] = BitgetAdapter(
            settings.bitget_api_key, settings.bitget_api_secret,
            settings.bitget_passphrase, demo=settings.demo_trading,
        )
    elif settings.demo_trading:
        adapters["bitget"] = FakeAdapter("bitget")
    for name, a in adapters.items():
        if isinstance(a, FakeAdapter):
            log.warning("adapter %s: no API key — FakeAdapter fallback", name)
    return adapters


class RequestIDMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        request_id = request.headers.get("x-request-id", uuid.uuid4().hex)
        response = await call_next(request)
        response.headers["x-request-id"] = request_id
        return response


@asynccontextmanager
async def lifespan(app: FastAPI):
    sf = sessionmaker(bind=db_engine, expire_on_commit=False)
    adapters = build_adapters()
    notifier = build_notifier(settings)
    eng = Engine(sf, adapters, notifier=notifier)
    await eng.start()
    app.state.engine = eng
    app.state.adapters = adapters
    yield
    await eng.stop()


app = FastAPI(title="btc-order", lifespan=lifespan)
app.add_middleware(RequestIDMiddleware)
app.include_router(signals.router)
app.include_router(dashboard.router)
app.include_router(dashboard.html)


@app.get("/healthz")
def healthz():
    return {"status": "ok"}
