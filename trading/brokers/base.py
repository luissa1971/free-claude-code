"""Contract every broker implements."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from trading.models import Fill, Order, SymbolView


class OrderRejected(Exception):
    """The order certainly did not execute."""


class OrderStateUnknown(Exception):
    """The order may have executed; a human must check before trading resumes."""


@dataclass(frozen=True, slots=True)
class Holdings:
    cash: float
    quantities: dict[str, float]


class Broker(Protocol):
    @property
    def name(self) -> str: ...

    async def submit(self, order: Order, view: SymbolView, now: float) -> Fill: ...

    async def holdings(self) -> Holdings | None:
        """Account contents, or None when the broker is simulated."""
        ...
