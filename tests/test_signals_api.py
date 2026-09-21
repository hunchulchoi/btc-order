import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import settings

VALID_SIGNAL = {
    "signal_id": "sig-api-1",
    "exchange": "okx",
    "inst_id": "BTC-USDT",
    "market": "spot",
    "side": "buy",
    "ord_type": "limit",
    "px": "50000.5",
    "sz": "0.01",
}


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
        yield c


def auth_headers():
    return {"X-API-Secret": settings.api_shared_secret}


def test_demo_mode_rejects_market_orders(client):
    """Issue #42: even with the trade secret, demo mode refuses market
    ordTypes — shared-link deployments can't place marketable orders."""
    payload = {**VALID_SIGNAL, "ord_type": "market", "px": None,
               "signal_id": "sig-mkt-1"}
    payload.pop("px")
    resp = client.post("/signals", json=payload, headers=auth_headers())
    assert resp.status_code == 400


def test_demo_mode_allows_limit_and_post_only(client):
    for ot in ("limit", "post_only"):
        payload = {**VALID_SIGNAL, "ord_type": ot,
                   "signal_id": f"sig-{ot}-1"}
        resp = client.post("/signals", json=payload, headers=auth_headers())
        assert resp.status_code == 201, ot


def test_live_mode_allows_market(client, monkeypatch):
    monkeypatch.setattr(settings, "demo_trading", False)
    payload = {**VALID_SIGNAL, "ord_type": "market", "signal_id": "sig-mkt-2"}
    payload.pop("px")
    resp = client.post("/signals", json=payload, headers=auth_headers())
    assert resp.status_code == 201


def test_valid_signal_stored(client, db_engine):
    resp = client.post("/signals", json=VALID_SIGNAL, headers=auth_headers())
    assert resp.status_code == 201
    body = resp.json()
    assert body["signal_id"] == "sig-api-1"
    assert body["status"] == "received"

    with Session(db_engine) as session:
        from app.db.models import Signal

        row = session.query(Signal).filter_by(signal_id="sig-api-1").one()
        assert row.exchange == "okx"
        assert row.raw_json["instId"] == "BTC-USDT"


def test_missing_auth_rejected(client):
    resp = client.post("/signals", json=VALID_SIGNAL)
    assert resp.status_code == 401


def test_wrong_secret_rejected(client):
    resp = client.post("/signals", json=VALID_SIGNAL, headers={"X-API-Secret": "wrong"})
    assert resp.status_code == 401


def test_missing_required_fields_rejected(client):
    resp = client.post("/signals", json={"signal_id": "x"}, headers=auth_headers())
    assert resp.status_code == 422


def test_invalid_exchange_rejected(client):
    bad = {**VALID_SIGNAL, "signal_id": "sig-api-bad", "exchange": "binance"}
    resp = client.post("/signals", json=bad, headers=auth_headers())
    assert resp.status_code == 422


def test_duplicate_signal_id_no_second_row(client, db_engine):
    resp1 = client.post("/signals", json=VALID_SIGNAL, headers=auth_headers())
    assert resp1.status_code == 201

    resp2 = client.post("/signals", json=VALID_SIGNAL, headers=auth_headers())
    assert resp2.status_code == 409
    assert resp2.json()["status"] == "ignored_duplicate"

    with Session(db_engine) as session:
        from app.db.models import Signal

        count = session.query(Signal).filter_by(signal_id="sig-api-1").count()
        assert count == 1


def test_duplicate_with_different_payload_keeps_original(client, db_engine):
    resp1 = client.post("/signals", json=VALID_SIGNAL, headers=auth_headers())
    assert resp1.status_code == 201

    with Session(db_engine) as session:
        from app.db.models import Signal

        before = session.query(Signal).filter_by(signal_id="sig-api-1").one()
        updated_before, px_before = before.updated_at, before.px

    different = {**VALID_SIGNAL, "px": "99999", "sz": "5"}
    resp2 = client.post("/signals", json=different, headers=auth_headers())
    assert resp2.status_code == 409

    with Session(db_engine) as session:
        from app.db.models import Signal

        row = session.query(Signal).filter_by(signal_id="sig-api-1").one()
        assert row.px == px_before
        assert row.raw_json["sz"] == "0.01"
        assert row.updated_at == updated_before


def test_json_float_px_rejected(client):
    bad = {**VALID_SIGNAL, "signal_id": "sig-api-float", "px": 50000.5}
    resp = client.post("/signals", json=bad, headers=auth_headers())
    assert resp.status_code == 422


def test_limit_order_without_px_rejected(client):
    bad = {**VALID_SIGNAL, "signal_id": "sig-api-nopx"}
    del bad["px"]
    resp = client.post("/signals", json=bad, headers=auth_headers())
    assert resp.status_code == 422


def test_decimal_precision_preserved(client, db_engine):
    precise = {**VALID_SIGNAL, "signal_id": "sig-api-precise", "px": "0.00000001", "sz": "12345.123456789012345678"}
    resp = client.post("/signals", json=precise, headers=auth_headers())
    assert resp.status_code == 201

    with Session(db_engine) as session:
        from app.db.models import Signal

        from decimal import Decimal

        row = session.query(Signal).filter_by(signal_id="sig-api-precise").one()
        assert row.px == Decimal("0.00000001")
        assert row.sz == Decimal("12345.123456789012345678")


def test_response_has_request_id(client):
    resp = client.post("/signals", json=VALID_SIGNAL, headers=auth_headers())
    assert "x-request-id" in resp.headers
