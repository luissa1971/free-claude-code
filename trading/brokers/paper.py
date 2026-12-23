"""Simulated fills with spread, slippage and fees. No money, no network."""

from __future__ import annotations

from trading.brokers.base import Holdings, OrderRejected
from trading.config import PaperConfig
from trading.models import Fill, Order, Side, SymbolView


class PaperBroker:
    name = "paper"

    def __init__(self, config: PaperConfig) -> None:
        self._config = config

    async def submit(self, order: Order, view: SymbolView, now: float) -> Fill:
        if view.quote is None:
            raise OrderRejected(f"no fresh price for {order.symbol}")
        buying = order.side is Side.BUY
        direction = 1 if buying else -1
        touch = view.quote.ask if buying else view.quote.bid
        price = touch * (1 + direction * self._config.slippage_bps / 1e4)
        fee = order.quantity * price * self._config.fee_bps[view.asset_class] / 1e4
        return Fill(order, now, order.quantity, price, fee, self.name)

    async def holdings(self) -> Holdings | None:
        return None
