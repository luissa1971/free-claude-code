"""Sixth module: turns independent signals into one decision per symbol."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from trading.config import RouterConfig
from trading.models import Decision, Side, Signal


class SignalRouter:
    name = "signal_router"

    def __init__(self, config: RouterConfig) -> None:
        self._config = config
        self._weights: dict[str, float] = config.weights.model_dump()

    def route(self, signals: Iterable[Signal]) -> list[Decision]:
        """Return entry/exit decisions, strongest first."""
        grouped: dict[str, list[Signal]] = defaultdict(list)
        for signal in signals:
            # Neutral readings are informative but carry no vote.
            if signal.legs is None and signal.score and signal.confidence:
                grouped[signal.symbol].append(signal)
        decisions = [
            decision
            for symbol, votes in grouped.items()
            if (decision := self._decide(symbol, votes))
        ]
        return sorted(decisions, key=lambda d: abs(d.score), reverse=True)

    def _decide(self, symbol: str, votes: list[Signal]) -> Decision | None:
        weight = sum(self._weights.get(v.module, 0.0) for v in votes)
        if weight <= 0:
            return None
        score = (
            sum(
                self._weights.get(v.module, 0.0) * v.score * v.confidence for v in votes
            )
            / weight
        )
        side = Side.BUY if score > 0 else Side.SELL
        agreeing = tuple(
            v.module
            for v in votes
            if v.score * score > 0 and self._weights.get(v.module, 0.0) > 0
        )
        if side is Side.BUY:
            enough = len(agreeing) >= self._config.min_modules
            if score < self._config.entry_threshold or not enough:
                return None
        elif score > self._config.exit_threshold:
            return None
        return Decision(symbol, side, score, agreeing)
