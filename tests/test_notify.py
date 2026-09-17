import httpx
import pytest

from app.services.notify import Notifier, TelegramNotifier, build_notifier


async def test_telegram_notifier_sends():
    captured = {}

    def handler(request):
        captured["url"] = str(request.url)
        captured["body"] = request.content.decode()
        return httpx.Response(200, json={"ok": True})

    n = TelegramNotifier("tok123", "chat9", transport=httpx.MockTransport(handler))
    await n.send("주문 실패", "sig-1 insufficient balance")
    assert "bot tok123" in captured["url"].replace("bottok123", "bottok123") or "tok123" in captured["url"]
    assert "chat9" in captured["body"]
    assert "주문 실패" in captured["body"]
    await n.close()


async def test_notifier_disabled_noop():
    n = Notifier()
    await n.send("x", "y")  # no channels configured — must not raise


async def test_build_notifier_from_settings(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tok")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "chat")
    monkeypatch.setenv("ALERT_CHANNEL", "telegram")
    from app.config import Settings

    s = Settings()
    n = build_notifier(s)
    assert n._channels  # at least one channel wired


async def test_order_failure_triggers_alert(session_and_signal):
    session, signal = session_and_signal
    from app.adapters.base import ExchangeError
    from app.adapters.fake import FakeAdapter
    from app.services.order_service import place_order

    sent = []

    class SpyChannel:
        async def send(self, title, message):
            sent.append((title, message))

    adapter = FakeAdapter("okx")
    adapter.fail_next_with = ExchangeError("51000", "no balance")

    order = await place_order(session, signal, adapter, notifier=Notifier(channels=[SpyChannel()]))
    assert order.status == "failed"
    assert len(sent) == 1


@pytest.fixture()
def session_and_signal():
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session

    from app.config import settings

    eng = create_engine(settings.database_url)
    with eng.connect() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        conn.commit()
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(cfg, "head")
    with Session(eng) as s:
        from app.db.models import Signal

        sig = Signal(
            signal_id="sig-notify-1", exchange="okx", inst_id="BTC-USDT",
            market="spot", side="buy", ord_type="market", sz="0.01",
            status="received", raw_json={},
        )
        s.add(sig)
        s.commit()
        yield s, sig
    eng.dispose()
