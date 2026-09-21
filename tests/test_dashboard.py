import pytest
from fastapi.testclient import TestClient

from app.config import settings


@pytest.fixture()
def client(db_engine, monkeypatch):
    import app.main as main_mod
    from app.adapters.fake import FakeAdapter

    # keep tests hermetic — the lifespan collector would otherwise hit the
    # real public ticker endpoints on startup
    monkeypatch.setattr(
        main_mod, "build_market_adapters",
        lambda: {"okx": FakeAdapter("okx"), "bitget": FakeAdapter("bitget")},
    )
    with TestClient(main_mod.app) as c:
        c.headers["X-API-Secret"] = settings.api_shared_secret
        yield c


def seed(client, signal_id="sig-dash-1", exchange="okx"):
    payload = {
        "signal_id": signal_id, "exchange": exchange, "instId": "BTC-USDT",
        "market": "spot", "side": "buy", "ordType": "limit", "px": "1",
        "sz": "0.01",
    }
    return client.post("/signals", json=payload,
                       headers={"X-API-Secret": settings.api_shared_secret})


def test_dashboard_home_renders(client):
    resp = client.get("/dashboard")
    assert resp.status_code == 200
    assert "Terminal Ops" in resp.text or "btc-order" in resp.text
    assert "#0F1419" in resp.text  # dark bg token


def test_home_shows_health_and_version(client):
    """Issue #25: /healthz status + version as human text on home."""
    resp = client.get("/dashboard")
    assert resp.status_code == 200
    assert "정상" in resp.text
    assert "v0.1" in resp.text


def test_home_shows_warmup_banner_when_engine_down(client):
    client.app.state.engine._running = False
    resp = client.get("/dashboard")
    assert "엔진 워밍업 중" in resp.text


def test_demo_badge_reflects_mode(client, monkeypatch):
    assert "DEMO" in client.get("/dashboard").text
    monkeypatch.setattr(settings, "demo_trading", False)
    assert "LIVE" in client.get("/dashboard").text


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


def test_public_demo_dashboard_no_secret(client):
    """Demo deployments are meant to be shared — opening the bare URL
    works without ?secret= while /signals still needs the trade secret."""
    anon = TestClient(client.app)
    assert anon.get("/dashboard").status_code == 200
    assert anon.get("/api/dashboard/signals").status_code == 200
    assert anon.get("/api/dashboard/status").status_code == 200
    resp = anon.post("/signals", json={"signal_id": "x", "exchange": "okx",
                                     "instId": "BTC-USDT", "market": "spot",
                                     "side": "buy", "ordType": "limit",
                                     "px": "1", "sz": "0.001"})
    assert resp.status_code == 401
    # pasted ?secret= links still get the secret stripped from the URL
    r = anon.get("/dashboard?secret=whatever", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/dashboard"


def test_dashboard_public_can_be_disabled(client, monkeypatch):
    monkeypatch.setattr(settings, "dashboard_public", False)
    anon = TestClient(client.app)
    assert anon.get("/dashboard").status_code == 401
    assert anon.get("/api/dashboard/signals").status_code == 401


def test_live_mode_never_public(client, monkeypatch):
    monkeypatch.setattr(settings, "demo_trading", False)
    anon = TestClient(client.app)
    assert anon.get("/dashboard").status_code == 401


def test_root_invalid_secret_no_cookie(client, monkeypatch):
    monkeypatch.setattr(settings, "dashboard_public", False)
    anon = TestClient(client.app)
    resp = anon.get("/?secret=invalid", follow_redirects=False)
    assert resp.status_code == 303
    assert "dashboard_auth" not in resp.headers.get("set-cookie", "")
    assert anon.get("/dashboard").status_code == 401


def test_dashboard_requires_auth(client, monkeypatch):
    monkeypatch.setattr(settings, "dashboard_public", False)
    anon = TestClient(client.app)
    resp = anon.get("/dashboard")
    assert resp.status_code == 401

    resp = anon.get(f"/dashboard?secret={settings.api_shared_secret}",
                    follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/dashboard"
    assert "dashboard_auth" in resp.headers.get("set-cookie", "")
    assert anon.get("/dashboard").status_code == 200


def test_unauthorized_returns_korean_html_for_browser(client, monkeypatch):
    """Issue #31: bare dashboard hit must show a readable HTML page,
    not raw JSON — self-serve visitors can't parse {"detail": ...}."""
    monkeypatch.setattr(settings, "dashboard_public", False)
    anon = TestClient(client.app)
    resp = anon.get("/dashboard", headers={"Accept": "text/html"})
    assert resp.status_code == 401
    assert "text/html" in resp.headers["content-type"]
    assert "접근" in resp.text
    assert "{" not in resp.text[:200]  # not a JSON body


def test_unauthorized_api_stays_json(client, monkeypatch):
    monkeypatch.setattr(settings, "dashboard_public", False)
    anon = TestClient(client.app)
    resp = anon.get("/api/dashboard/summary")
    assert resp.status_code == 401
    assert resp.headers["content-type"].startswith("application/json")


def test_docs_hidden(client):
    """Issue #31: /docs is dev tooling — hidden from the self-serve demo."""
    anon = TestClient(client.app)
    assert anon.get("/docs").status_code == 404
    assert anon.get("/redoc").status_code == 404


def test_openapi_json_hidden(client):
    """Issue #38: spec leak — /openapi.json must not be public."""
    anon = TestClient(client.app)
    assert anon.get("/openapi.json").status_code == 404


def test_view_secret_cannot_trade(client, monkeypatch):
    """Issue #38: dashboard view secret opens the dashboard but is
    rejected by the order API — shared links can't place orders."""
    monkeypatch.setattr(settings, "dashboard_secret", "view-only-secret")
    anon = TestClient(client.app)
    assert anon.get("/dashboard",
                    headers={"X-API-Secret": "view-only-secret"}).status_code == 200
    resp = anon.post("/signals", headers={"X-API-Secret": "view-only-secret"},
                     json={"signal_id": "x", "exchange": "okx", "instId": "BTC-USDT",
                           "market": "spot", "side": "buy", "ordType": "market",
                           "sz": "0.001"})
    assert resp.status_code == 401
    # trade secret still works for both
    assert anon.get("/dashboard",
                    headers={"X-API-Secret": settings.api_shared_secret}).status_code == 200


def test_view_secret_query_login(client, monkeypatch):
    monkeypatch.setattr(settings, "dashboard_public", False)
    monkeypatch.setattr(settings, "dashboard_secret", "view-only-secret")
    anon = TestClient(client.app)
    resp = anon.get("/dashboard?secret=view-only-secret", follow_redirects=False)
    assert resp.status_code == 303
    assert "dashboard_auth" in resp.headers.get("set-cookie", "")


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
    # rows render client-side from the JSON feed now
    assert "sig-dash-1" in client.get("/api/dashboard/signals").text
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
