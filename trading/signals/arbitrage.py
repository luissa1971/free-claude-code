"""Cross-venue price gaps that survive taker fees on both legs."""

from __future__ import annotations

from collections.abc import Mapping

from trading.config import ArbitrageConfig
from trading.models import ArbitrageLegs, Quote, Signal, SymbolView


class ArbitrageModule:
    name = "arbitrage"

    def __init__(self, config: ArbitrageConfig) -> None:
        self._config = config

    def evaluate(self, views: Mapping[str, SymbolView], now: float) -> list[Signal]:
        signals = (self._evaluate(view, now) for view in views.values())
        return [signal for signal in signals if signal is not None]

    def _evaluate(self, view: SymbolView, now: float) -> Signal | None:
        fees = self._config.taker_fee_bps
        # A venue without a known fee or size cannot be priced honestly.
        quotes = [
            q
            for venue, q in view.quotes.items()
            if venue in fees and q.bid_size > 0 and q.ask_size > 0
        ]
        pairs = [(a, b) for a in quotes for b in quotes if a.venue != b.venue]
        if not pairs:
            return None
        buy, sell = max(pairs, key=lambda pair: self._net_edge_bps(*pair))
        edge = self._net_edge_bps(buy, sell)
        if edge < self._config.min_net_edge_bps:
            return None
        quantity = min(buy.ask_size, sell.bid_size, self._config.max_notional / buy.ask)
        return Signal(
            self.name,
            view.symbol,
            now,
            0.0,
            1.0,
            f"buy {buy.venue}, sell {sell.venue}: {edge:.1f} bps after fees",
            {"net_edge_bps": edge},
            ArbitrageLegs(buy, sell, quantity, edge),
        )

    def _net_edge_bps(self, buy: Quote, sell: Quote) -> float:
        fees = self._config.taker_fee_bps
        cost = buy.ask * (1 + fees[buy.venue] / 1e4)
        proceeds = sell.bid * (1 - fees[sell.venue] / 1e4)
        return (proceeds / cost - 1) * 1e4
