"""Trend strength, price acceleration and range breakouts."""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping

from trading.config import MomentumConfig
from trading.models import Signal, SymbolView, clamp
from trading.signals.base import log_returns


class MomentumModule:
    name = "momentum"

    def __init__(self, config: MomentumConfig) -> None:
        self._config = config

    def evaluate(self, views: Mapping[str, SymbolView], now: float) -> list[Signal]:
        signals = (self._evaluate(view, now) for view in views.values())
        return [signal for signal in signals if signal is not None]

    def _evaluate(self, view: SymbolView, now: float) -> Signal | None:
        config = self._config
        if len(view.bars) < max(config.slow, config.breakout) + 1:
            return None
        returns = log_returns(view.bars[-config.slow - 1 :])
        noise = statistics.pstdev(returns)
        if noise <= 1e-12:
            return None

        # Trend is a t-statistic; acceleration compares fast and slow drift.
        drift = statistics.fmean(returns)
        fast_drift = statistics.fmean(returns[-config.fast :])
        trend = drift / noise * math.sqrt(config.slow)
        acceleration = (fast_drift - drift) / noise * math.sqrt(config.fast)

        close = view.bars[-1].close
        prior = view.bars[-config.breakout - 1 : -1]
        breakout = 0
        if close > max(bar.high for bar in prior):
            breakout = 1
        elif close < min(bar.low for bar in prior):
            breakout = -1

        score = clamp(
            0.5 * math.tanh(trend / 2)
            + 0.25 * math.tanh(acceleration / 2)
            + 0.25 * breakout
        )
        reason = f"trend t={trend:+.1f}, acceleration {acceleration:+.1f}"
        if breakout:
            reason += f", {'upside' if breakout > 0 else 'downside'} breakout"
        return Signal(
            self.name,
            view.symbol,
            now,
            score,
            clamp(0.4 + abs(trend) / 5, 0, 1),
            reason,
            {
                "trend": trend,
                "acceleration": acceleration,
                "breakout": float(breakout),
            },
        )
