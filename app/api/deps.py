import hmac

from fastapi import Header, HTTPException

from app.config import settings


def verify_secret(x_api_secret: str = Header(default="")) -> None:
    if not settings.api_shared_secret or not x_api_secret:
        raise HTTPException(status_code=401, detail={"code": "unauthorized"})
    if not hmac.compare_digest(x_api_secret, settings.api_shared_secret):
        raise HTTPException(status_code=401, detail={"code": "unauthorized"})
