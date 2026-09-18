import asyncio
import json
import logging

from sqlalchemy.orm import sessionmaker

from app.adapters.base import ExchangeAdapter
from app.db.models import Snapshot

log = logging.getLogger(__name__)


def _jsonable(data) -> dict:
    """JSONB-safe copy: Decimal and friends become strings."""
    return json.loads(json.dumps(data, default=str))


async def collect_tickers(
    sf: sessionmaker,
    adapters: dict[str, ExchangeAdapter],
    inst_ids: list[str],
) -> int:
    """Fetch tickers from each adapter that supports it; one Snapshot row per
    (exchange, instId). Per-adapter failures are logged and skipped."""
    rows = []
    for name, adapter in adapters.items():
        get_ticker = getattr(adapter, "get_ticker", None)
        if get_ticker is None:
            continue
        for inst_id in inst_ids:
            try:
                data = await get_ticker(inst_id)
            except Exception:
                log.warning("ticker fetch failed: %s %s", name, inst_id, exc_info=True)
                continue
            rows.append(Snapshot(
                exchange=name, kind="ticker",
                payload={"instId": inst_id, "data": _jsonable(data)},
            ))
    if rows:
        with sf() as session:
            session.add_all(rows)
            session.commit()
    return len(rows)


async def snapshot_loop(
    sf: sessionmaker,
    adapters: dict[str, ExchangeAdapter],
    inst_ids: list[str],
    interval: float = 60.0,
    tick=collect_tickers,
) -> None:
    """Collect snapshots every `interval` seconds until cancelled."""
    while True:
        try:
            await tick(sf, adapters, inst_ids)
        except Exception:
            log.exception("snapshot tick failed")
        await asyncio.sleep(interval)
