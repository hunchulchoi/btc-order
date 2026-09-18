import hmac
import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from sqlalchemy.orm import sessionmaker
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, RedirectResponse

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
            log.warning("adapter %s: DEMO mode, no API key — FakeAdapter fallback", name)
    if not adapters:
        raise RuntimeError(
            "no exchange adapters configured: set API keys, or DEMO_TRADING=true for FakeAdapter"
        )
    if not settings.demo_trading and any(isinstance(a, FakeAdapter) for a in adapters.values()):
        raise RuntimeError("DEMO_TRADING=false but some adapters have no API keys")
    return adapters


DASHBOARD_COOKIE = "dashboard_auth"


class DashboardAuthMiddleware(BaseHTTPMiddleware):
    """Protect /dashboard* and /api/dashboard*: X-API-Secret header, auth cookie,
    or ?secret= (sets httponly cookie for subsequent HTMX polls)."""

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if path.startswith("/dashboard") or path.startswith("/api/dashboard"):
            secret = settings.api_shared_secret
            via_query = False
            ok = False
            for cand in (
                request.headers.get("x-api-secret", ""),
                request.cookies.get(DASHBOARD_COOKIE, ""),
            ):
                if cand and hmac.compare_digest(cand, secret):
                    ok = True
            if not ok:
                cand = request.query_params.get("secret", "")
                if cand and hmac.compare_digest(cand, secret):
                    ok = True
                    via_query = True
            if not ok:
                return JSONResponse({"detail": {"code": "unauthorized"}}, status_code=401)
            response = await call_next(request)
            if via_query:
                is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
                response.set_cookie(DASHBOARD_COOKIE, secret, httponly=True,
                                    samesite="lax", secure=is_https)
            return response
        return await call_next(request)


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
    for ch in getattr(notifier, "_channels", []):
        close = getattr(ch, "close", None)
        if close:
            await close()


app = FastAPI(title="btc-order", lifespan=lifespan)
app.add_middleware(RequestIDMiddleware)
app.add_middleware(DashboardAuthMiddleware)
app.include_router(signals.router)
app.include_router(dashboard.router)
app.include_router(dashboard.html)


@app.get("/")
def root(request: Request):
    response = RedirectResponse("/dashboard")
    cand = request.query_params.get("secret", "")
    if cand and hmac.compare_digest(cand, settings.api_shared_secret):
        is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
        response.set_cookie(DASHBOARD_COOKIE, settings.api_shared_secret,
                            httponly=True, samesite="lax", secure=is_https)
    return response


@app.get("/healthz")
def healthz():
    return {"status": "ok"}
