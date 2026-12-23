"""Turns historical bars into the updates a live feed would have produced."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator, Sequence

from trading.config import TradingConfig
from trading.market import PRIMARY_VENUE
from trading.models import Bar, MarketUpdate, Quote


def replay(
    config: TradingConfig, bars: Sequence[Bar]
) -> Iterator[tuple[float, MarketUpdate]]:
    """Yield one update per bar close.

    Signals see bars up to that close. Orders fill at the *next* bar's open, which
    arrives as the quote, so overnight gaps hit both entries and stops.
    """
    classes = config.symbols.by_class()
    by_symbol: dict[str, list[Bar]] = defaultdict(list)
    for bar in sorted(bars, key=lambda b: b.ts):
        by_symbol[bar.symbol].append(bar)
    updates: dict[float, MarketUpdate] = defaultdict(MarketUpdate)
    half_spread = config.paper.spread_bps / 2e4
    for symbol, series in by_symbol.items():
        venue = PRIMARY_VENUE[classes[symbol]]
        for index, bar in enumerate(series):
            update = updates[bar.ts]
            update.bars.append(bar)
            following = series[index + 1] if index + 1 < len(series) else None
            price = following.open if following else bar.close
            update.quotes.append(
                Quote(
                    symbol,
                    venue,
                    bar.ts,
                    price * (1 - half_spread),
                    price * (1 + half_spread),
                )
            )
    yield from sorted(updates.items())
