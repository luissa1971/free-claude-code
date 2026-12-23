"""Buy/sell pressure, unusual volume and institutional-size prints."""

from __future__ import annotations

from collections.abc import Mapping

from trading.config import OrderFlowConfig
from trading.models import Bar, Side, Signal, SymbolView, clamp
from trading.signals.base import zscore


def buy_volume(bar: Bar) -> float:
    """Reported taker-buy volume, or an estimate from the close's location."""
    if bar.buy_volume is not None:
        return bar.buy_volume
    if bar.high <= bar.low:
        return bar.volume / 2
    return bar.volume * (bar.close - bar.low) / (bar.high - bar.low)


class OrderFlowModule:
    name = "order_flow"

    def __init__(self, config: OrderFlowConfig) -> None:
        self._config = config

    def evaluate(self, views: Mapping[str, SymbolView], now: float) -> list[Signal]:
        signals = (self._evaluate(view, now) for view in views.values())
        return [signal for signal in signals if signal is not None]

    def _evaluate(self, view: SymbolView, now: float) -> Signal | None:
        config = self._config
        if len(view.bars) < config.window + config.baseline:
            return None
        recent = view.bars[-config.window :]
        baseline = view.bars[-config.window - config.baseline : -config.window]
        volume = sum(bar.volume for bar in recent)
        if volume <= 0:
            return None

        pressure = 2 * sum(buy_volume(bar) for bar in recent) / volume - 1
        unusual = zscore(recent[-1].volume, [bar.volume for bar in baseline])
        blocks = [t for t in view.trades if t.notional >= config.block_notional]
        block_total = sum(t.notional for t in blocks)
        block_net = sum(
            t.notional if t.side is Side.BUY else -t.notional for t in blocks
        )
        institutional = block_net / block_total if block_total else 0.0
        book = 0.0
        if view.quote and view.quote.bid_size and view.quote.ask_size:
            depth = view.quote.bid_size + view.quote.ask_size
            book = (view.quote.bid_size - view.quote.ask_size) / depth

        reasons = [f"pressure {pressure:+.0%}"]
        confidence = 0.5
        if unusual >= config.unusual_zscore:
            confidence += 0.25
            reasons.append(f"unusual volume z={unusual:.1f}")
        if blocks:
            confidence += 0.25
            reasons.append(f"{len(blocks)} block trades net {institutional:+.0%}")
        score = clamp(2 * pressure + 0.3 * institutional + 0.1 * book)
        return Signal(
            self.name,
            view.symbol,
            now,
            score,
            confidence,
            ", ".join(reasons),
            {
                "pressure": pressure,
                "volume_zscore": unusual,
                "institutional": institutional,
                "book_imbalance": book,
            },
        )
