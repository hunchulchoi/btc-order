import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings

EXPECTED_TABLES = {
    "signals", "orders", "fills", "error_events",
    "signal_state_events", "snapshots", "alembic_version",
}


@pytest.fixture()
def alembic_config():
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    return cfg


@pytest.fixture()
def engine():
    eng = create_engine(settings.database_url)
    with eng.connect() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        conn.commit()
    yield eng
    eng.dispose()


def test_upgrade_creates_all_tables(alembic_config, engine):
    command.upgrade(alembic_config, "head")
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert EXPECTED_TABLES <= tables


def test_upgrade_downgrade_roundtrip(alembic_config, engine):
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, "base")
    inspector = inspect(engine)
    assert "signals" not in inspector.get_table_names()
    command.upgrade(alembic_config, "head")
    assert EXPECTED_TABLES <= set(inspect(engine).get_table_names())


def test_duplicate_signal_id_rejected(alembic_config, engine):
    command.upgrade(alembic_config, "head")
    with Session(engine) as session:
        from app.db.models import Signal

        s1 = Signal(
            signal_id="sig-dup-1",
            exchange="okx",
            inst_id="BTC-USDT",
            market="spot",
            side="buy",
            ord_type="limit",
            px=50000,
            sz=1,
            raw_json={},
        )
        s2 = Signal(
            signal_id="sig-dup-1",
            exchange="bitget",
            inst_id="BTCUSDT",
            market="spot",
            side="buy",
            ord_type="market",
            sz=1,
            raw_json={},
        )
        session.add(s1)
        session.commit()
        session.add(s2)
        with pytest.raises(IntegrityError):
            session.commit()


def test_indexes_exist(alembic_config, engine):
    command.upgrade(alembic_config, "head")
    inspector = inspect(engine)

    signals_indexes = {ix["name"] for ix in inspector.get_indexes("signals")}
    assert "ix_signals_created_at" in signals_indexes
    signals_uq = {uq["name"] for uq in inspector.get_unique_constraints("signals")}
    assert "uq_signals_signal_id" in signals_uq

    orders_indexes = {ix["name"] for ix in inspector.get_indexes("orders")}
    assert "ix_orders_created_at" in orders_indexes
    orders_uq = {uq["name"] for uq in inspector.get_unique_constraints("orders")}
    assert "uq_orders_client_order_id" in orders_uq

    fills_indexes = {ix["name"] for ix in inspector.get_indexes("fills")}
    assert "ix_fills_ts" in fills_indexes
