"""Seeded artificial prices for demos and tests. Never evidence of an edge."""

from __future__ import annotations

import math
import random
from datetime import datetime

from trading.config import TradingConfig
from trading.feeds.alpaca import NEW_YORK, in_regular_session
from trading.models import AssetClass, Bar

DAILY_VOLATILITY = {AssetClass.CRYPTO: 0.03, AssetClass.EQUITY: 0.012}


def synthetic_bars(
    config: TradingConfig, start: float, end: float, seed: int
) -> list[Bar]:
    """Random walks without drift, so no strategy can have a real edge on them."""
    interval = config.interval_seconds
    bars: list[Bar] = []
    for symbol, asset_class in config.symbols.by_class().items():
        rng = random.Random(f"{seed}:{symbol}")
        noise = DAILY_VOLATILITY[asset_class] / math.sqrt(
            config.bars_per_day(asset_class)
        )
        price = 100.0
        for opened in range(
            math.ceil(start / interval) * interval, int(end) - interval + 1, interval
        ):
            closed = opened + interval
            if asset_class is AssetClass.EQUITY and not _equity_open(opened, closed):
                continue
            close = price * math.exp(rng.gauss(-(noise**2) / 2, noise))
            high = max(price, close) * math.exp(abs(rng.gauss(0, noise / 3)))
            low = min(price, close) * math.exp(-abs(rng.gauss(0, noise / 3)))
            volume = 1000 * math.exp(rng.gauss(0, 0.4))
            lean = 0.5 + 0.2 * math.tanh((close / price - 1) / noise)
            bars.append(
                Bar(symbol, closed, price, high, low, close, volume, volume * lean)
            )
            price = close
    return bars


def _equity_open(opened: float, closed: float) -> bool:
    weekday = datetime.fromtimestamp(opened, NEW_YORK).weekday() < 5
    return weekday and (closed - opened >= 86400 or in_regular_session(opened, closed))
