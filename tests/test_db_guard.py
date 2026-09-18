import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def test_suite_refuses_non_test_database():
    env = {
        **os.environ,
        "DATABASE_URL": "postgresql+psycopg://u:p@localhost:5432/btc-order",
    }
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_state_machine.py",
         "--collect-only", "-q"],
        cwd=REPO, env=env, capture_output=True, text=True, timeout=60,
    )
    assert r.returncode != 0
    assert "test database" in (r.stdout + r.stderr)
