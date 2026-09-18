import re

import pytest
from sqlalchemy.engine import make_url

from app.config import settings

_TEST_DB_NAME = re.compile(r"(^|_)test(_|$)", re.IGNORECASE)


def pytest_configure(config):
    """Hard guard: fixtures drop and rebuild the public schema, so the suite
    must never point at a real database. Require a dedicated test DB whose
    name carries a `test`/`test_`/`_test` boundary token — substring matching
    alone would let e.g. `btc_order_latest` slip through."""
    db_name = make_url(settings.database_url).database or ""
    if not _TEST_DB_NAME.search(db_name):
        pytest.exit(
            f"refusing to run against non-test database {db_name!r}; "
            "set DATABASE_URL to a dedicated test database",
            returncode=4,
        )


@pytest.fixture()
def anyio_backend():
    return "asyncio"
