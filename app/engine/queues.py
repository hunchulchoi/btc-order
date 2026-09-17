import asyncio


class ExchangeQueues:
    """One FIFO queue per exchange — signals for different exchanges never block each other."""

    def __init__(self, exchanges: list[str]):
        self._queues = {name: asyncio.Queue() for name in exchanges}

    def get(self, exchange: str) -> asyncio.Queue:
        return self._queues[exchange]

    def names(self) -> list[str]:
        return list(self._queues)

    async def drain_all(self, timeout: float) -> None:
        await asyncio.wait_for(
            asyncio.gather(*(q.join() for q in self._queues.values())), timeout
        )
