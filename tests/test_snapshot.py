import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.adapters.fake import FakeAdapter
from app.config import settings
from app.db.models import Snapshot
from app.services.snapshot import collect_tickers, snapshot_loop


@pytest.fixture()
def client(db_engine, monkeypatch):
    import app.main as main_mod

    # keep tests hermetic — the lifespan collector would otherwise hit the
    # real public ticker endpoints on startup
    monkeypatch.setattr(
        main_mod, "build_market_adapters",
        lambda: {"okx": FakeAdapter("okx"), "bitget": FakeAdapter("bitget")},
    )
    with TestClient(main_mod.app) as c:
        c.headers["X-API-Secret"] = settings.api_shared_secret
        yield c


async def test_collect_writes_ticker_snapshot(session_factory):
    fake = FakeAdapter("okx")
    n = await collect_tickers(session_factory, {"okx": fake}, ["BTC-USDT"])
    assert n == 1
    with session_factory() as s:
        rows = s.execute(select(Snapshot)).scalars().all()
    assert len(rows) == 1
    assert rows[0].exchange == "okx"
    assert rows[0].kind == "ticker"
    assert rows[0].payload["instId"] == "BTC-USDT"
    assert rows[0].payload["data"]["last"]


async def test_collect_multiple_instruments_and_exchanges(session_factory):
    n = await collect_tickers(
        session_factory,
        {"okx": FakeAdapter("okx"), "bitget": FakeAdapter("bitget")},
        ["BTC-USDT", "ETH-USDT"],
    )
    assert n == 4


async def test_collect_skips_adapter_without_ticker(session_factory):
    class Bare:
        name = "bare"

    n = await collect_tickers(session_factory, {"bare": Bare()}, ["BTC-USDT"])
    assert n == 0
    with session_factory() as s:
        assert s.execute(select(Snapshot)).scalars().all() == []


async def test_collect_isolates_adapter_errors(session_factory):
    class Boom:
        name = "boom"

        async def get_ticker(self, inst_id):
            raise RuntimeError("exchange down")

    n = await collect_tickers(
        session_factory,
        {"boom": Boom(), "okx": FakeAdapter("okx")},
        ["BTC-USDT"],
    )
    assert n == 1


async def test_collect_payload_is_json_serializable(session_factory):
    """Decimal prices must land in JSONB as strings, not crash the insert."""
    fake = FakeAdapter("okx")
    await collect_tickers(session_factory, {"okx": fake}, ["BTC-USDT"])
    with session_factory() as s:
        row = s.execute(select(Snapshot)).scalar_one()
    assert isinstance(row.payload["data"]["last"], str)


async def test_snapshot_loop_ticks_until_cancelled(session_factory):
    calls = 0

    async def tick(sf, adapters, inst_ids):
        nonlocal calls
        calls += 1

    task = asyncio.create_task(
        snapshot_loop(session_factory, {}, [], interval=0.01, tick=tick)
    )
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert calls >= 1


def test_assets_page_lists_snapshot(client, session):
    session.add(Snapshot(
        exchange="okx", kind="ticker",
        payload={"instId": "BTC-USDT", "data": {"last": "50000"}},
    ))
    session.commit()
    resp = client.get("/dashboard/assets")
    assert resp.status_code == 200
    assert "BTC-USDT" in resp.text
    assert "50000" in resp.text
    assert '{"data":' not in resp.text  # summarized, not raw JSON dump


def test_assets_page_auto_refreshes(client):
    resp = client.get("/dashboard/assets")
    assert 'hx-trigger="every 5s"' in resp.text
    assert 'hx-get="/dashboard/assets"' in resp.text
    # hx-swap=outerHTML replaces the *target*; without an explicit target
    # the wrapper div itself is replaced and polling stops after one swap.
    # The target is the chart+table container so both stay fresh.
    assert 'hx-target="#assets-body"' in resp.text


def test_assets_page_title_and_disclaimer(client):
    """Issue #26: page must not be mistaken for balances/positions."""
    resp = client.get("/dashboard/assets")
    assert resp.status_code == 200
    assert ">시세</h2>" in resp.text
    assert "시세 스냅샷 (잔고/포지션 미연동)" in resp.text
    assert "자산·포지션" not in resp.text


def test_demo_ticker_rows_are_badged(client, session):
    """FakeAdapter placeholder rows must be visibly badged, not passed off
    as real marks."""
    session.add(Snapshot(
        exchange="okx", kind="ticker",
        payload={"instId": "BTC-USDT", "data": {"last": "50000", "demo": True}},
    ))
    session.commit()
    resp = client.get("/dashboard/assets")
    assert "placeholder" in resp.text


def test_assets_page_shows_ticker_chart(client, session):
    for _ in range(3):
        session.add(Snapshot(
            exchange="okx", kind="ticker",
            payload={"instId": "BTC-USDT", "data": {"last": "50000"}},
        ))
        session.add(Snapshot(
            exchange="bitget", kind="ticker",
            payload={"instId": "BTC-USDT", "data": {"last": "49900"}},
        ))
    session.commit()
    resp = client.get("/dashboard/assets")
    assert resp.status_code == 200
    assert "<svg" in resp.text
    # both exchange lines overlaid on ONE chart per instrument
    assert resp.text.count('class="card chart"') == 1
    assert resp.text.count("<polyline") >= 2
    assert "<polygon" in resp.text  # gradient area fill under the line
    assert "okx" in resp.text and "bitget" in resp.text


def test_market_adapters_are_real_without_keys(monkeypatch):
    """Ticker endpoints are public — the collector must use the real
    exchange adapters even when no API keys are configured (demo order
    mode still falls back to FakeAdapter for orders only)."""
    from app.adapters.bitget import BitgetAdapter
    from app.adapters.okx import OkxAdapter
    from app.main import build_market_adapters

    monkeypatch.setattr(settings, "okx_api_key", "")
    monkeypatch.setattr(settings, "bitget_api_key", "")
    adapters = build_market_adapters()
    assert isinstance(adapters["okx"], OkxAdapter)
    assert isinstance(adapters["bitget"], BitgetAdapter)


def test_signals_refresh_targets_table(client):
    """Signals table is client-rendered (TanStack) and polls the JSON feed
    every 5s so new rows appear without a manual refresh."""
    resp = client.get("/dashboard/signals")
    assert "/api/dashboard/signals" in resp.text
    assert "setInterval" in resp.text
