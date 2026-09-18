import os
import re
import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.db import models  # noqa: F401  (populate Base.metadata)
from app.db.base import Base

_TEST_DB_NAME = re.compile(r"(^|_)test(_|$)", re.IGNORECASE)
_ALEMBIC_INI = Path(__file__).resolve().parent.parent / "alembic.ini"

_schema: str | None = None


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
            conn.execute(text(f'CREATE SCHEMA "{_schema}"'))
    except Exception as e:
        pytest.exit(f"cannot create test schema on {db_name!r}: {e}", returncode=4)
    finally:
        admin.dispose()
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


@pytest.fixture()
def db_engine():
    """Migrate to head (self-healing after downgrade tests) and truncate all
    tables — clean slate per test."""
    command.upgrade(_alembic_cfg(), "head")
    eng = create_engine(settings.database_url)
    tables = ", ".join(f'"{t}"' for t in Base.metadata.tables)
    with eng.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} CASCADE"))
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
