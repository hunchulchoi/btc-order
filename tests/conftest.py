import pytest

from app.config import settings


def pytest_configure(config):
    """Hard guard: fixtures drop and rebuild the public schema, so the suite
    must never point at a real database. Require a dedicated test DB."""
    db_name = settings.database_url.rsplit("/", 1)[-1].split("?")[0]
    if "test" not in db_name.lower():
        pytest.exit(
            f"refusing to run against non-test database {db_name!r}; "
            "set DATABASE_URL to a dedicated test database",
            returncode=4,
        )


@pytest.fixture()
def anyio_backend():
    return "asyncio"
