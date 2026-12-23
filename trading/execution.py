"""Routes orders to the broker of each asset class and measures the results."""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from uuid import uuid4

from trading.brokers.base import Broker, OrderRejected
from trading.models import AssetClass, Fill, Order, Side, SymbolView


@dataclass(slots=True)
class ExecutionStats:
    submitted: int = 0
    filled: int = 0
    rejected: int = 0
    latency_ms: float = 0.0  # mean over every submitted order
    slippage_bps: float = 0.0  # mean cost against the mid price, fills only


class ExecutionRouter:
    def __init__(self, brokers: Mapping[AssetClass, Broker]) -> None:
        self.brokers = dict(brokers)
        self.stats = ExecutionStats()

    async def execute(
        self, view: SymbolView, side: Side, quantity: float, reason: str, now: float
    ) -> Fill:
        order = Order(f"fcc-{uuid4().hex[:24]}", view.symbol, side, quantity, reason)
        stats = self.stats
        stats.submitted += 1
        started = time.perf_counter()
        try:
            fill = await self.brokers[view.asset_class].submit(order, view, now)
        except OrderRejected:
            stats.rejected += 1
            raise
        finally:
            elapsed = (time.perf_counter() - started) * 1000
            stats.latency_ms += (elapsed - stats.latency_ms) / stats.submitted
        stats.filled += 1
        if view.price:
            direction = 1 if side is Side.BUY else -1
            cost = direction * (fill.price / view.price - 1) * 1e4
            stats.slippage_bps += (cost - stats.slippage_bps) / stats.filled
        return fill
