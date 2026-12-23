"""Central layer that consolidates every feed into point-in-time views."""

from __future__ import annotations

from collections import defaultdict

from trading.config import TradingConfig
from trading.models import (
    AssetClass,
    Bar,
    MarketUpdate,
    Quote,
    SymbolView,
    Trade,
    WalletTransfer,
    base_asset,
)

# The venue where each class is executed; its book prices the portfolio.
PRIMARY_VENUE = {AssetClass.CRYPTO: "binance", AssetClass.EQUITY: "alpaca"}


class MarketData:
    def __init__(self, config: TradingConfig) -> None:
        self._config = config
        self._classes = config.symbols.by_class()
        self._bars: dict[str, list[Bar]] = {symbol: [] for symbol in self._classes}
        self._quotes: dict[str, dict[str, Quote]] = defaultdict(dict)
        self._trades: dict[str, list[Trade]] = defaultdict(list)
        self._transfers: dict[tuple[str, str], WalletTransfer] = {}

    def apply(self, update: MarketUpdate) -> None:
        """Merge a batch. Unknown symbols, stale and invalid data are ignored."""
        for bar in sorted(update.bars, key=lambda b: b.ts):
            bars = self._bars.get(bar.symbol)
            if bars is None or min(bar.open, bar.high, bar.low, bar.close) <= 0:
                continue
            if not bars or bar.ts > bars[-1].ts:
                bars.append(bar)
                if len(bars) > 2 * self._config.history_bars:
                    del bars[: -self._config.history_bars]
        for quote in update.quotes:
            known = self._quotes[quote.symbol].get(quote.venue)
            valid = quote.symbol in self._classes and 0 < quote.bid <= quote.ask
            if valid and (known is None or quote.ts >= known.ts):
                self._quotes[quote.symbol][quote.venue] = quote
        for trade in update.trades:
            self._trades[trade.symbol].append(trade)
        for transfer in update.transfers:
            self._transfers[(transfer.tx_id, transfer.wallet)] = transfer

    def views(self, now: float) -> dict[str, SymbolView]:
        horizon = now - self._config.flow_window_seconds
        self._transfers = {k: t for k, t in self._transfers.items() if t.ts >= horizon}
        return {
            symbol: self._view(symbol, asset_class, now, horizon)
            for symbol, asset_class in self._classes.items()
        }

    def _view(
        self, symbol: str, asset_class: AssetClass, now: float, horizon: float
    ) -> SymbolView:
        config = self._config
        trades = [t for t in self._trades[symbol] if t.ts >= horizon]
        self._trades[symbol] = trades
        bars = self._bars[symbol][-config.history_bars :]
        quotes = {
            venue: quote
            for venue, quote in self._quotes[symbol].items()
            if now - quote.ts <= config.max_quote_age_seconds
        }
        quote = quotes.get(PRIMARY_VENUE[asset_class])
        transfers = [
            t
            for t in self._transfers.values()
            if asset_class is AssetClass.CRYPTO and t.asset == base_asset(symbol)
        ]
        return SymbolView(
            symbol,
            asset_class,
            bars,
            quotes,
            trades,
            transfers,
            quote,
            quote.mid if quote else None,
        )
