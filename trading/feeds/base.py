"""Contract every market data source implements."""

from __future__ import annotations

from typing import Protocol

from trading.models import Bar, MarketUpdate


class Feed(Protocol):
    @property
    def name(self) -> str: ...

    async def poll(self, now: float) -> MarketUpdate:
        """Return everything new since the previous poll."""
        ...


class HistoryFeed(Feed, Protocol):
    async def history(self, start: float, end: float) -> list[Bar]:
        """Return the closed bars of every symbol in the range."""
        ...
