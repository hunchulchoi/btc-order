import os
import re
import time
import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.db import models  # noqa: F401  (populate Base.metadata)
from app.db.base import Base

_TEST_DB_NAME = re.compile(r"(^|_)test(_|$)", re.IGNORECASE)
_ALEMBIC_INI = Path(__file__).resolve().parent.parent / "alembic.ini"
_SCHEMA_TTL_SEC = 3600

_schema: str | None = None


def _gc_stale_schemas(conn) -> None:
    """Drop pytest_* schemas left behind by killed runs. Only ones carrying
    our timestamped comment and older than the TTL are touched, so schemas
    of concurrently running suites survive."""
    rows = conn.execute(text(
        "SELECT nspname, obj_description(oid) FROM pg_namespace "
        "WHERE nspname LIKE 'pytest\\_%'"
    )).all()
    now = time.time()
    for name, desc in rows:
        try:
            created = float((desc or "").rsplit(" ", 1)[-1])
        except ValueError:
            continue
        if now - created > _SCHEMA_TTL_SEC:
            conn.execute(text(f'DROP SCHEMA "{name}" CASCADE'))


def pytest_configure(config):
    """Suite must run on a dedicated test DB (name guard), and even then all
    traffic is confined to a throwaway per-run schema. PGOPTIONS is set here —
    before test modules import the app's engine — so every libpq connection
    (app, fixtures, alembic) lands in the isolated schema."""
    global _schema
    db_name = make_url(settings.database_url).database or ""
    if not _TEST_DB_NAME.search(db_name):
        pytest.exit(
            f"refusing to run against non-test database {db_name!r}; "
            "set DATABASE_URL to a dedicated test database",
            returncode=4,
        )
    _schema = f"pytest_{uuid.uuid4().hex[:12]}"
    admin = create_engine(settings.database_url)
    try:
        with admin.begin() as conn:
            _gc_stale_schemas(conn)
            conn.execute(text(f'CREATE SCHEMA "{_schema}"'))
            conn.execute(text(
                f"COMMENT ON SCHEMA \"{_schema}\" IS 'pytest-run {time.time()}'"
            ))
    except Exception as e:
        pytest.exit(f"cannot create test schema on {db_name!r}: {e}", returncode=4)
    finally:
        admin.dispose()
    # NOTE: no `public` fallback — unqualified names must resolve only inside
    # the isolated schema, or stale objects in public would shadow lookups
    # (e.g. an old alembic_version would skip the upgrade entirely).
    os.environ["PGOPTIONS"] = f"-c search_path={_schema}"


def pytest_unconfigure(config):
    if _schema:
        os.environ.pop("PGOPTIONS", None)
        admin = create_engine(settings.database_url)
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{_schema}" CASCADE'))
        admin.dispose()


def _alembic_cfg() -> Config:
    cfg = Config(str(_ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    return cfg


def _ensure_head(eng, cfg) -> None:
    """Upgrade only when the schema isn't already at head — skips the
    alembic env boot for the common case."""
    head = ScriptDirectory.from_config(cfg).get_current_head()
    try:
        with eng.connect() as conn:
            cur = conn.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
    except Exception:
        cur = None
    if cur != head:
        command.upgrade(cfg, "head")


@pytest.fixture()
def db_engine(alembic_cfg):
    """Schema migrated to head (self-healing after downgrade tests) and all
    tables truncated — clean slate per test."""
    eng = create_engine(settings.database_url)
    _ensure_head(eng, alembic_cfg)
    tables = ", ".join(f'"{t}"' for t in Base.metadata.tables)
    with eng.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    yield eng
    eng.dispose()


@pytest.fixture()
def session(db_engine):
    with Session(db_engine) as s:
        yield s


@pytest.fixture()
def session_factory(db_engine):
    return sessionmaker(bind=db_engine, expire_on_commit=False)


@pytest.fixture()
def alembic_cfg():
    return _alembic_cfg()


@pytest.fixture()
def anyio_backend():
    return "asyncio"
