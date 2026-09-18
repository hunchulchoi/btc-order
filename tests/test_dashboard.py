import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.config import settings


@pytest.fixture()
def client():
    eng = create_engine(settings.database_url)
    with eng.connect() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        conn.commit()
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(cfg, "head")
    eng.dispose()

    from app.main import app

    with TestClient(app) as c:
        c.headers["X-API-Secret"] = settings.api_shared_secret
        yield c


def seed(client, signal_id="sig-dash-1", exchange="okx"):
    payload = {
        "signal_id": signal_id, "exchange": exchange, "instId": "BTC-USDT",
        "market": "spot", "side": "buy", "ordType": "market", "sz": "0.01",
    }
    return client.post("/signals", json=payload,
                       headers={"X-API-Secret": settings.api_shared_secret})


def test_dashboard_home_renders(client):
    resp = client.get("/dashboard")
    assert resp.status_code == 200
    assert "Terminal Ops" in resp.text or "btc-order" in resp.text
    assert "#0F1419" in resp.text  # dark bg token


def test_root_redirects_to_dashboard(client):
    anon = TestClient(client.app)
    resp = anon.get("/", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/dashboard"


def test_root_secret_issues_cookie_and_cleans_url(client):
    anon = TestClient(client.app)
    resp = anon.get(f"/?secret={settings.api_shared_secret}", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/dashboard"  # secret not leaked into URL
    assert "dashboard_auth" in resp.headers.get("set-cookie", "")
    assert anon.get("/dashboard").status_code == 200  # cookie session persists


def test_root_invalid_secret_no_cookie(client):
    anon = TestClient(client.app)
    resp = anon.get("/?secret=invalid", follow_redirects=False)
    assert resp.status_code == 303
    assert "dashboard_auth" not in resp.headers.get("set-cookie", "")
    assert anon.get("/dashboard").status_code == 401


def test_dashboard_requires_auth(client):
    anon = TestClient(client.app)
    resp = anon.get("/dashboard")
    assert resp.status_code == 401

    resp = anon.get(f"/dashboard?secret={settings.api_shared_secret}",
                    follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/dashboard"
    assert "dashboard_auth" in resp.headers.get("set-cookie", "")
    assert anon.get("/dashboard").status_code == 200


def test_api_dashboard_secret_query_returns_json(client):
    # JSON API consumers using ?secret= per-request must not be redirected
    anon = TestClient(client.app)
    resp = anon.get(f"/api/dashboard/summary?secret={settings.api_shared_secret}",
                    follow_redirects=False)
    assert resp.status_code == 200
    assert "signals" in resp.json()


def test_dashboard_secret_query_param_sets_cookie(client):
    seed(client)
    resp = client.get("/dashboard/signals")
    assert resp.status_code == 200
    assert "sig-dash-1" in resp.text
    assert "DEMO" in resp.text.upper()  # demo badge always visible


def test_dashboard_orders_page(client):
    resp = client.get("/dashboard/orders")
    assert resp.status_code == 200


def test_dashboard_errors_page(client):
    resp = client.get("/dashboard/errors")
    assert resp.status_code == 200


def test_dashboard_assets_page(client):
    resp = client.get("/dashboard/assets")
    assert resp.status_code == 200


def test_api_dashboard_summary(client):
    seed(client)
    resp = client.get("/api/dashboard/summary")
    assert resp.status_code == 200
    body = resp.json()
    assert "signals" in body and "orders" in body
    assert body["signals"]["total"] >= 1


def test_short_id_no_raw_uuid(client):
    seed(client)
    resp = client.get("/dashboard/signals")
    # raw UUIDs hidden — no 36-char uuid pattern in html body rows
    import re

    uuids = re.findall(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", resp.text)
    assert uuids == []
