"""E2E QA script: signal ingest -> engine place -> dedup -> state check.

Usage: uv run python scripts/e2e_demo.py [base_url]
Requires: app running (uvicorn or docker compose up), .env configured.
"""
import sys
import time
import uuid

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"

import os

SECRET = os.environ.get("API_SHARED_SECRET", "dev-secret-change-me")
HEADERS = {"X-API-Secret": SECRET}


def main() -> int:
    failures = []

    def check(name, cond, extra=""):
        print(("PASS" if cond else "FAIL"), name, extra)
        if not cond:
            failures.append(name)

    # 1. health
    r = httpx.get(f"{BASE}/healthz", timeout=5)
    check("healthz", r.status_code == 200)

    # 2. signal ingest (okx)
    sid = f"e2e-{uuid.uuid4().hex[:12]}"
    payload = {
        "signal_id": sid, "exchange": "okx", "instId": "BTC-USDT",
        "market": "spot", "side": "buy", "ordType": "limit", "px": "1",
        "sz": "0.001",
    }
    r = httpx.post(f"{BASE}/signals", json=payload, headers=HEADERS, timeout=5)
    check("signal accepted 201", r.status_code == 201, r.text[:200])

    # 3. duplicate -> 409, no second order
    r2 = httpx.post(f"{BASE}/signals", json=payload, headers=HEADERS, timeout=5)
    check("duplicate 409 ignored_duplicate",
          r2.status_code == 409 and r2.json().get("status") == "ignored_duplicate")

    # 4. no auth -> 401
    r3 = httpx.post(f"{BASE}/signals", json=payload, timeout=5)
    check("no auth 401", r3.status_code == 401)

    # 5. engine processed (poll summary)
    done = False
    for _ in range(20):
        r4 = httpx.get(f"{BASE}/api/dashboard/summary", timeout=5)
        if r4.status_code == 200 and r4.json()["orders"]["total"] >= 1:
            done = True
            break
        time.sleep(0.5)
    check("order placed by engine", done)

    # 6. dashboard pages render
    for page in ("/dashboard", "/dashboard/signals", "/dashboard/orders",
                 "/dashboard/errors", "/dashboard/assets"):
        rr = httpx.get(f"{BASE}{page}", timeout=5)
        check(f"GET {page} 200", rr.status_code == 200)
        if page == "/dashboard/signals":
            check("signal visible on dashboard", sid in rr.text)

    print()
    if failures:
        print("FAILED:", failures)
        return 1
    print("ALL E2E CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
