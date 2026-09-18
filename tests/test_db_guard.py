import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("db_name", [
    "btc-order",          # the actual prod name — this is what got wiped
    "btc_order_latest",   # contains "test" as substring only
    "backtest_prod",      # contains "test" as substring only
])
def test_suite_refuses_non_test_database(db_name):
    env = {
        **os.environ,
        "DATABASE_URL": f"postgresql+psycopg://u:p@localhost:5432/{db_name}",
    }
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "tests", "--collect-only", "-q"],
        cwd=REPO, env=env, capture_output=True, text=True, timeout=60,
    )
    assert r.returncode != 0
    assert "test database" in (r.stdout + r.stderr)
