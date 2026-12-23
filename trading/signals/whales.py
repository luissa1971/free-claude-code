"""Very large trades and flows through watched wallets."""

from __future__ import annotations

import math
from collections.abc import Mapping

from trading.config import WhalesConfig
from trading.models import Side, Signal, SymbolView, clamp


class WhaleModule:
    name = "whales"

    def __init__(self, config: WhalesConfig) -> None:
        self._config = config

    def evaluate(self, views: Mapping[str, SymbolView], now: float) -> list[Signal]:
        signals = (self._evaluate(view, now) for view in views.values())
        return [signal for signal in signals if signal is not None]

    def _evaluate(self, view: SymbolView, now: float) -> Signal | None:
        config = self._config
        if view.price is None:
            return None
        flows = [
            trade.notional if trade.side is Side.BUY else -trade.notional
            for trade in view.trades
            if trade.notional >= config.min_trade_notional
        ]
        traded = len(flows)
        for transfer in view.transfers:
            value = transfer.amount * view.price
            if abs(value) >= config.min_transfer_notional:
                # Coins sent to an exchange are potential supply.
                flows.append(-value if transfer.is_exchange else value)
        if not flows:
            return None

        net, gross = sum(flows), sum(map(abs, flows))
        transfers = len(flows) - traded
        return Signal(
            self.name,
            view.symbol,
            now,
            clamp(net / gross),
            clamp(0.2 + 0.2 * math.log2(1 + len(flows)), 0, 0.8),
            f"{traded} whale trades, {transfers} wallet moves, net ${net:,.0f}",
            {"net": net, "gross": gross, "transfers": float(transfers)},
        )
