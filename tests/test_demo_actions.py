"""Dashboard demo action buttons (Plane #20-24): sample signals, duplicate
replay, refresh controls, open-order cancel — all demo-only, session auth."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.adapters.fake import FakeAdapter
from app.config import settings
from app.db.models import Order, Signal


@pytest.fixture()
def client(db_engine, monkeypatch):
    import app.main as main_mod

    monkeypatch.setattr(
        main_mod, "build_market_adapters",
        lambda: {"okx": FakeAdapter("okx"), "bitget": FakeAdapter("bitget")},
    )
    with TestClient(main_mod.app) as c:
        c.headers["X-API-Secret"] = settings.api_shared_secret
        yield c


def _signals(session):
    return session.execute(select(Signal)).scalars().all()


def _orders(session):
    return session.execute(select(Order)).scalars().all()


def test_demo_endpoints_require_auth(client, session, monkeypatch):
    monkeypatch.setattr(settings, "dashboard_public", False)
    anon = TestClient(client.app)
    resp = anon.post("/dashboard/demo/signal", data={"venue": "okx"})
    assert resp.status_code == 401


def test_sample_signal_creates_signal_and_toast(client, session):
    resp = client.post("/dashboard/demo/signal", data={
        "venue": "okx", "inst_id": "BTC-USDT", "side": "buy",
        "ord_type": "limit", "sz": "0.001", "px": "1",
    })
    assert resp.status_code == 200
    assert "모의" in resp.text
    sigs = _signals(session)
    assert len(sigs) == 1
    assert sigs[0].signal_id.startswith("demo-")
    assert sigs[0].exchange == "okx"
    # signals table refreshed out-of-band so the row appears without reload
    assert "hx-swap-oob" in resp.text


def test_sample_signal_both_venues(client, session):
    resp = client.post("/dashboard/demo/signal", data={
        "venue": "both", "inst_id": "BTC-USDT", "side": "buy",
        "ord_type": "limit", "sz": "0.001", "px": "1",
    })
    assert resp.status_code == 200
    sigs = _signals(session)
    assert {s.exchange for s in sigs} == {"okx", "bitget"}
    assert len({s.signal_id for s in sigs}) == 2  # distinct ids per venue
    assert "okx" in resp.text and "bitget" in resp.text


def test_duplicate_replays_last_signal_id(client, session):
    client.post("/dashboard/demo/signal", data={
        "venue": "okx", "inst_id": "BTC-USDT", "side": "buy",
        "ord_type": "limit", "sz": "0.001", "px": "1",
    })
    resp = client.post("/dashboard/demo/duplicate")
    assert resp.status_code == 200
    assert "중복 무시" in resp.text
    assert len(_signals(session)) == 1  # no second row
    assert len(_orders(session)) == 1  # no second order


def test_duplicate_without_prior_sample(client):
    resp = client.post("/dashboard/demo/duplicate")
    assert resp.status_code == 200
    assert "없" in resp.text  # nothing-to-replay toast


def test_cancel_latest_open_order(client, session):
    client.post("/dashboard/demo/signal", data={
        "venue": "okx", "inst_id": "BTC-USDT", "side": "buy",
        "ord_type": "limit", "sz": "0.001", "px": "1",
    })
    import time
    time.sleep(0.1)  # let the engine worker place the order
    resp = client.post("/dashboard/demo/cancel-latest")
    assert resp.status_code == 200
    orders = _orders(session)
    if orders:  # FakeAdapter places instantly
        assert orders[0].status == "cancelled"
    assert "취소" in resp.text


def test_cancel_with_no_open_orders(client):
    resp = client.post("/dashboard/demo/cancel-latest")
    assert resp.status_code == 200
    assert "없" in resp.text


def test_signals_page_has_demo_buttons(client):
    resp = client.get("/dashboard/signals")
    assert "샘플 신호 보내기" in resp.text
    assert "동시 샘플" in resp.text
    assert "중복 신호 테스트" in resp.text
    assert "모의" in resp.text


def test_orders_page_has_refresh_and_cancel(client):
    resp = client.get("/dashboard/orders")
    assert "새로고침" in resp.text
    assert "오픈 주문 취소" in resp.text


def test_errors_page_has_refresh_button(client):
    resp = client.get("/dashboard/errors")
    assert "새로고침" in resp.text


def test_sample_modal_has_no_market_order_type(client):
    resp = client.get("/dashboard/signals")
    assert resp.status_code == 200
    assert 'name="ord_type"' in resp.text
    assert 'value="market"' not in resp.text


def test_post_sample_market_rejected(client, session):
    resp = client.post("/dashboard/demo/signal", data={
        "venue": "okx", "inst_id": "BTC-USDT", "side": "buy",
        "ord_type": "market", "sz": "0.001",
    })
    assert resp.status_code == 200
    assert "시장가" in resp.text
    assert len(_signals(session)) == 0


def test_home_getting_started_guide(client):
    resp = client.get("/dashboard")
    assert resp.status_code == 200
    body = resp.text
    assert "시작하기" in body
    assert "모의 · 체결 데모 아님 · 시세만 (잔고 미연동)" in body
    assert "주소만 열면 되고" in body


def test_numbers_render_readable(client):
    """Numeric(36,18) values must not leak trailing zeros / exponent form."""
    client.post("/dashboard/demo/signal", data={
        "venue": "okx", "inst_id": "BTC-USDT", "side": "buy",
        "ord_type": "limit", "sz": "0.001", "px": "1",
    })
    body = client.get("/dashboard/signals").text
    assert "0.001000000000000000" not in body
    assert "E-" not in body
    assert "0.001" in body


def test_state_legend_present(client):
    signals = client.get("/dashboard/signals").text
    orders = client.get("/dashboard/orders").text
    assert "신호 처리 완료" in signals
    assert "주문 접수" in orders
    assert "취소" in orders


def test_bitget_symbol_display_normalized(client):
    """Bitget stores BTCUSDT but the UI must show the same BTC-USDT form."""
    client.post("/dashboard/demo/signal", data={
        "venue": "bitget", "inst_id": "BTC-USDT", "side": "buy",
        "ord_type": "limit", "sz": "0.001", "px": "1",
    })
    body = client.get("/dashboard/signals").text
    assert "BTC-USDT" in body
    assert "BTCUSDT" not in body


def test_orders_table_auto_polls(client):
    body = client.get("/dashboard/orders").text
    assert "/api/dashboard/orders" in body
    assert "setInterval" in body


def test_signals_table_uses_tanstack(client):
    body = client.get("/dashboard/signals").text
    assert "tanstack" in body.lower() or "table-core" in body
    assert "/api/dashboard/signals" in body


def test_orders_table_uses_tanstack(client):
    body = client.get("/dashboard/orders").text
    assert "tanstack" in body.lower() or "table-core" in body
    assert "/api/dashboard/orders" in body


def test_api_signals_json(client):
    client.post("/dashboard/demo/signal", data={
        "venue": "okx", "inst_id": "BTC-USDT", "side": "buy",
        "ord_type": "limit", "sz": "0.001", "px": "1",
    })
    resp = client.get("/api/dashboard/signals")
    assert resp.status_code == 200
    rows = resp.json()
    assert rows
    for k in ("signal_id", "exchange", "inst", "side", "ord_type",
              "px", "sz", "status", "created_at"):
        assert k in rows[0]
    assert rows[0]["inst"] == "BTC-USDT"


def test_api_orders_json(client):
    import time
    client.post("/dashboard/demo/signal", data={
        "venue": "okx", "inst_id": "BTC-USDT", "side": "buy",
        "ord_type": "limit", "sz": "0.001", "px": "1",
    })
    time.sleep(0.1)
    resp = client.get("/api/dashboard/orders")
    assert resp.status_code == 200
    rows = resp.json()
    assert rows
    for k in ("client_order_id", "exchange", "inst", "side",
              "sz", "filled_sz", "status", "created_at"):
        assert k in rows[0]


def test_api_tables_require_auth(client, monkeypatch):
    monkeypatch.setattr(settings, "dashboard_public", False)
    anon = TestClient(client.app)
    assert anon.get("/api/dashboard/signals").status_code == 401
    assert anon.get("/api/dashboard/orders").status_code == 401


def test_home_signals_auto_poll(client):
    body = client.get("/dashboard").text
    assert 'hx-get="/dashboard"' in body
    assert 'hx-trigger="every 5s"' in body


def test_cleanup_stale_open_orders(client, session):
    """Stale live orders (e.g. old e2e leftovers) get cancelled, not left confusing."""
    import time
    from datetime import datetime, timedelta, timezone
    client.post("/dashboard/demo/signal", data={
        "venue": "okx", "inst_id": "BTC-USDT", "side": "buy",
        "ord_type": "limit", "sz": "0.001", "px": "1",
    })
    time.sleep(0.1)
    for o in _orders(session):
        o.created_at = datetime.now(timezone.utc) - timedelta(hours=2)
    session.commit()
    resp = client.post("/dashboard/demo/cleanup-orders")
    assert resp.status_code == 200
    assert "정리" in resp.text
    for o in _orders(session):
        assert o.status == "cancelled"


def test_cleanup_keeps_fresh_orders(client, session):
    import time
    client.post("/dashboard/demo/signal", data={
        "venue": "okx", "inst_id": "BTC-USDT", "side": "buy",
        "ord_type": "limit", "sz": "0.001", "px": "1",
    })
    time.sleep(0.1)
    client.post("/dashboard/demo/cleanup-orders")
    assert _orders(session)[0].status == "live"  # fresh order untouched


def test_demo_reset_clears_data(client, session):
    client.post("/dashboard/demo/signal", data={
        "venue": "okx", "inst_id": "BTC-USDT", "side": "buy",
        "ord_type": "limit", "sz": "0.001", "px": "1",
    })
    resp = client.post("/dashboard/demo/reset")
    assert resp.status_code == 200
    assert "초기화" in resp.text
    assert len(_signals(session)) == 0
    assert len(_orders(session)) == 0


def test_demo_actions_hidden_when_not_demo(client, monkeypatch):
    monkeypatch.setattr(settings, "demo_trading", False)
    body = client.get("/dashboard/orders").text
    assert "데모 데이터 초기화" not in body
    assert "오래된 주문 정리" not in body


def test_demo_reset_blocked_when_not_demo(client, session, monkeypatch):
    monkeypatch.setattr(settings, "demo_trading", False)
    resp = client.post("/dashboard/demo/reset")
    assert resp.status_code == 200
    assert "데모" in resp.text


def test_events_endpoint_returns_demo_events(client, session):
    """Issue #36: browser notifications poll a small event feed."""
    client.post("/dashboard/demo/signal", data={
        "venue": "okx", "inst_id": "BTC-USDT", "side": "buy",
        "ord_type": "limit", "sz": "0.001", "px": "1",
    })
    import time
    time.sleep(0.2)  # engine worker: routed → done, order → live
    resp = client.get("/api/dashboard/events")
    assert resp.status_code == 200
    events = resp.json()
    kinds = {e["kind"] for e in events}
    assert "signal" in kinds
    assert "order" in kinds
    for e in events:
        assert e["id"] and e["msg"] and e["ts"]


def test_events_endpoint_requires_auth(client, monkeypatch):
    monkeypatch.setattr(settings, "dashboard_public", False)
    anon = TestClient(client.app)
    assert anon.get("/api/dashboard/events").status_code == 401


def test_notify_toggle_on_pages(client):
    body = client.get("/dashboard").text
    assert "알림" in body
    assert "Notification" in body  # standard Notification API JS


def test_cancel_by_client_order_id(client, session):
    """WebMCP cancel_open_order accepts an explicit client_order_id."""
    import time
    client.post("/dashboard/demo/signal", data={
        "venue": "okx", "inst_id": "BTC-USDT", "side": "buy",
        "ord_type": "limit", "sz": "0.001", "px": "1",
    })
    time.sleep(0.1)
    oid = _orders(session)[0].client_order_id
    resp = client.post("/dashboard/demo/cancel-latest",
                       data={"client_order_id": oid})
    assert resp.status_code == 200
    assert _orders(session)[0].status == "cancelled"


def test_status_endpoint_engine_and_version(client):
    """WebMCP get_engine_status needs a machine-readable status feed."""
    resp = client.get("/api/dashboard/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["engine"] in ("ok", "waking")
    assert "version" in body
    assert "demo" in body


def test_webmcp_tools_registered(client):
    """Dashboard pages register WebMCP tools when the browser supports them."""
    body = client.get("/dashboard").text
    assert "registerTool" in body
    for tool in ("list_signals", "list_orders", "send_sample_signal",
                 "send_dual_sample", "test_duplicate_signal",
                 "cancel_open_order", "get_engine_status"):
        assert tool in body
    assert "modelContext" in body


def test_webmcp_status_badge_and_notice(client):
    """Issue #43: unsupported browsers get a Korean notice instead of a
    silent early return; supported ones show a registered badge."""
    body = client.get("/dashboard").text
    assert "webmcp-badge" in body
    assert "미지원" in body
    assert "등록" in body


def test_table_state_seeds_all_keys(client):
    """Issue #41: table-core crashes in getHeaderGroups when feature state
    keys (columnPinning etc.) are absent from the controlled `state`."""
    body = client.get("/dashboard/signals").text
    for key in ("columnPinning", "columnVisibility", "rowSelection"):
        assert key in body


def test_home_kpis_poll_partial(client):
    """Home KPI cards must swap in fresh numbers (hx-swap=none was a no-op)."""
    resp = client.get("/dashboard")
    assert 'hx-get="/dashboard/_cards"' in resp.text
    cards = client.get("/dashboard/_cards")
    assert cards.status_code == 200
    assert "신호 총계" in cards.text
