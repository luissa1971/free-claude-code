"""Long-only spot portfolio: cash, positions and realised results."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from trading.models import AssetClass, Fill, Side


@dataclass(slots=True)
class Position:
    symbol: str
    asset_class: AssetClass
    quantity: float
    cost: float  # cash paid, entry fees included
    opened_ts: float
    price: float
    peak: float

    @property
    def entry_price(self) -> float:
        return self.cost / self.quantity

    @property
    def value(self) -> float:
        return self.quantity * self.price

    @property
    def unrealized(self) -> float:
        return self.value - self.cost


@dataclass(frozen=True, slots=True)
class ClosedTrade:
    symbol: str
    opened_ts: float
    closed_ts: float
    pnl: float
    reason: str


@dataclass(slots=True)
class Portfolio:
    cash: float
    positions: dict[str, Position] = field(default_factory=dict)
    closed: list[ClosedTrade] = field(default_factory=list)
    fees: float = 0.0

    @property
    def equity(self) -> float:
        return self.cash + self.exposure()

    @property
    def realized(self) -> float:
        return sum(trade.pnl for trade in self.closed)

    def exposure(self, asset_class: AssetClass | None = None) -> float:
        return sum(
            p.value
            for p in self.positions.values()
            if asset_class is None or p.asset_class is asset_class
        )

    def mark(self, prices: Mapping[str, float]) -> None:
        for symbol, position in self.positions.items():
            if symbol in prices:
                position.price = prices[symbol]
                position.peak = max(position.peak, position.price)

    def apply(self, fill: Fill, asset_class: AssetClass, dust: float = 0.0) -> None:
        """Book a fill. Sale remainders worth less than ``dust`` are written off."""
        symbol = fill.order.symbol
        position = self.positions.get(symbol)
        if fill.order.side is Side.BUY:
            if position is None:
                position = Position(
                    symbol, asset_class, 0.0, 0.0, fill.ts, fill.price, fill.price
                )
                self.positions[symbol] = position
            position.quantity += fill.quantity
            position.cost -= fill.cash_delta
        else:
            if position is None or fill.quantity > position.quantity * (1 + 1e-9):
                raise ValueError(f"cannot sell more {symbol} than is held")
            remaining = max(0.0, position.quantity - fill.quantity)
            if remaining * fill.price < max(dust, 1e-6):
                remaining = 0.0
            sold_cost = position.cost * (1 - remaining / position.quantity)
            self.closed.append(
                ClosedTrade(
                    symbol,
                    position.opened_ts,
                    fill.ts,
                    fill.cash_delta - sold_cost,
                    fill.order.reason,
                )
            )
            if remaining:
                position.quantity = remaining
                position.cost -= sold_cost
            else:
                del self.positions[symbol]
        self.cash += fill.cash_delta
        self.fees += fill.fee
