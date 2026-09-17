from app.config import Settings


def test_database_url_auto_converts_postgresql_schema():
    # If user provides postgresql://, it should be auto converted to postgresql+psycopg://
    s = Settings(database_url="postgresql://user:pass@localhost:5432/db")
    assert s.database_url == "postgresql+psycopg://user:pass@localhost:5432/db"


def test_database_url_preserves_postgresql_psycopg_schema():
    s = Settings(database_url="postgresql+psycopg://user:pass@localhost:5432/db")
    assert s.database_url == "postgresql+psycopg://user:pass@localhost:5432/db"


def test_database_url_auto_converts_legacy_postgres_schema():
    s = Settings(database_url="postgres://user:pass@localhost:5432/db")
    assert s.database_url == "postgresql+psycopg://user:pass@localhost:5432/db"

