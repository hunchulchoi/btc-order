import uuid

from fastapi import FastAPI, Request
from starlette.middleware.base import BaseHTTPMiddleware

from app.api.routes import dashboard, signals


class RequestIDMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        request_id = request.headers.get("x-request-id", uuid.uuid4().hex)
        response = await call_next(request)
        response.headers["x-request-id"] = request_id
        return response


app = FastAPI(title="btc-order")
app.add_middleware(RequestIDMiddleware)
app.include_router(signals.router)
app.include_router(dashboard.router)
app.include_router(dashboard.html)


@app.get("/healthz")
def healthz():
    return {"status": "ok"}
