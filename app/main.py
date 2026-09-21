import asyncio
import contextlib
import hmac
import logging
import uuid
from contextlib import asynccontextmanager

from pathlib import Path

from fastapi import FastAPI, Request
from sqlalchemy.orm import sessionmaker
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse

from app.api.routes import dashboard, demo, signals
from app.config import settings
from app.db.session import engine as db_engine
from app.engine.consumer import Engine
from app.services.notify import build_notifier
from app.services.snapshot import snapshot_loop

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


def build_market_adapters() -> dict:
    """Public market-data adapters — ticker endpoints need no API keys,
    so snapshots use real exchange data even in demo order mode."""
    from app.adapters.bitget import BitgetAdapter
    from app.adapters.okx import OkxAdapter

    return {
        "okx": OkxAdapter(demo=settings.demo_trading),
        "bitget": BitgetAdapter(demo=settings.demo_trading),
    }


DASHBOARD_COOKIE = "dashboard_auth"


def _set_dashboard_cookie(request: Request, response, secret: str):
    is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    response.set_cookie(DASHBOARD_COOKIE, secret, httponly=True,
                        samesite="lax", secure=is_https)


class DashboardAuthMiddleware(BaseHTTPMiddleware):
    """Protect /dashboard* and /api/dashboard*: X-API-Secret header, auth cookie,
    or ?secret=. On HTML paths a successful ?secret= auth issues the httponly
    cookie via a clean-URL redirect so the secret never stays in the address
    bar or Referer; JSON API paths keep the cookie on the 200 response."""

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if not (path.startswith("/dashboard") or path.startswith("/api/dashboard")):
            return await call_next(request)
        # public demo: anyone can open the dashboard (clients get a bare
        # URL). Still strip ?secret= if a link happens to carry it.
        if settings.dashboard_is_public:
            if path.startswith("/dashboard") and "secret" in request.query_params:
                return RedirectResponse(request.url.path, status_code=303)
            return await call_next(request)
        # either the trade secret or the read-only view secret opens the
        # dashboard; only api_shared_secret can POST /signals (deps.verify_secret)
        secrets = {settings.api_shared_secret, settings.view_secret}
        def allowed(cand: str) -> bool:
            return bool(cand) and any(hmac.compare_digest(cand, s) for s in secrets)

        presented = ""
        via_query = False
        ok = False
        for cand in (
            request.headers.get("x-api-secret", ""),
            request.cookies.get(DASHBOARD_COOKIE, ""),
        ):
            if allowed(cand):
                presented, ok = cand, True
        if not ok:
            cand = request.query_params.get("secret", "")
            if allowed(cand):
                presented, via_query, ok = cand, True, True
        if not ok:
            if path.startswith("/api/"):
                return JSONResponse({"detail": {"code": "unauthorized"}},
                                    status_code=401)
            # self-serve visitors get a readable Korean page, not raw JSON
            body = (Path(__file__).parent / "templates" / "unauthorized.html").read_text()
            return HTMLResponse(body, status_code=401)
        if path.startswith("/dashboard") and "secret" in request.query_params:
            response = RedirectResponse(request.url.path, status_code=303)
            _set_dashboard_cookie(request, response, presented)
            return response
        response = await call_next(request)
        if via_query:
            _set_dashboard_cookie(request, response, presented)
        return response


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
    md_adapters = build_market_adapters()
    snap_task = asyncio.create_task(snapshot_loop(
        sf, md_adapters, settings.snapshot_inst_id_list,
        interval=settings.snapshot_interval_sec,
    ))
    app.state.engine = eng
    app.state.adapters = adapters
    app.state.market_adapters = md_adapters
    yield
    snap_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await snap_task
    await eng.stop()
    for a in md_adapters.values():
        close = getattr(a, "close", None)
        if close:
            await close()
    for ch in getattr(notifier, "_channels", []):
        close = getattr(ch, "close", None)
        if close:
            await close()


app = FastAPI(title="btc-order", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)  # dev tooling hidden (#31/#38)
app.add_middleware(RequestIDMiddleware)
app.add_middleware(DashboardAuthMiddleware)
app.include_router(signals.router)
app.include_router(dashboard.router)
app.include_router(dashboard.html)
app.include_router(demo.router)


@app.get("/")
def root(request: Request):
    response = RedirectResponse("/dashboard", status_code=303)
    cand = request.query_params.get("secret", "")
    if cand and any(hmac.compare_digest(cand, s)
                    for s in {settings.api_shared_secret, settings.view_secret}):
        _set_dashboard_cookie(request, response, cand)
    return response


@app.get("/healthz")
def healthz():
    return {"status": "ok"}
