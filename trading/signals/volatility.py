"""Volatility regime, cross-symbol ranking and stretched-price reversals."""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence

from trading.config import TradingConfig
from trading.models import Bar, Signal, SymbolView, clamp
from trading.signals.base import log_returns, zscore


def daily_volatility(bars: Sequence[Bar], bars_per_day: float) -> float | None:
    if len(bars) < 3:
        return None
    return statistics.stdev(log_returns(bars)) * math.sqrt(bars_per_day)


class VolatilityModule:
    name = "volatility"

    def __init__(self, config: TradingConfig) -> None:
        self._trading = config
        self._config = config.volatility

    def evaluate(self, views: Mapping[str, SymbolView], now: float) -> list[Signal]:
        config = self._config
        needed = config.window + config.baseline
        measured = {
            symbol: volatility
            for symbol, view in views.items()
            if len(view.bars) >= needed
            and (volatility := self._volatility(view, view.bars[-config.window :]))
        }
        ranking = sorted(measured, key=measured.__getitem__, reverse=True)
        return [
            self._signal(views[symbol], measured[symbol], rank, now)
            for rank, symbol in enumerate(ranking, start=1)
        ]

    def _volatility(self, view: SymbolView, bars: Sequence[Bar]) -> float | None:
        return daily_volatility(bars, self._trading.bars_per_day(view.asset_class))

    def _signal(
        self, view: SymbolView, volatility: float, rank: int, now: float
    ) -> Signal:
        config = self._config
        baseline = view.bars[-config.window - config.baseline : -config.window]
        usual = self._volatility(view, baseline) or volatility
        ratio = volatility / usual
        regime = "high" if ratio > 1.5 else "low" if ratio < 0.67 else "normal"
        closes = [bar.close for bar in view.bars[-config.window - 1 : -1]]
        stretch = zscore(view.bars[-1].close, closes)

        # Only a stretched price is directional; the regime alone is not.
        score = 0.0
        reason = f"{regime} volatility ({volatility:.1%}/day, rank {rank})"
        if abs(stretch) >= config.reversal_zscore:
            score = clamp(-stretch / (2 * config.reversal_zscore))
            reason += f", possible reversal z={stretch:+.1f}"
        return Signal(
            self.name,
            view.symbol,
            now,
            score,
            0.6 if score else 0.0,
            reason,
            {
                "daily_volatility": volatility,
                "regime_ratio": ratio,
                "rank": float(rank),
                "stretch": stretch,
            },
        )
