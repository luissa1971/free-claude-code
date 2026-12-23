"""Data types shared by every layer. All timestamps are UTC epoch seconds."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum


class AssetClass(StrEnum):
    CRYPTO = "crypto"
    EQUITY = "equity"


class Environment(StrEnum):
    PAPER = "paper"
    TESTNET = "testnet"
    LIVE = "live"


class Side(StrEnum):
    BUY = "buy"
    SELL = "sell"


@dataclass(frozen=True, slots=True)
class Bar:
    """A closed OHLCV bar. ``ts`` is the close time."""

    symbol: str
    ts: float
    open: float
    high: float
    low: float
    close: float
    volume: float
    buy_volume: float | None = None


@dataclass(frozen=True, slots=True)
class Quote:
    """Top of book. A size of zero means the venue did not report it."""

    symbol: str
    venue: str
    ts: float
    bid: float
    ask: float
    bid_size: float = 0.0
    ask_size: float = 0.0

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2


@dataclass(frozen=True, slots=True)
class Trade:
    symbol: str
    ts: float
    price: float
    size: float
    side: Side

    @property
    def notional(self) -> float:
        return self.price * self.size


@dataclass(frozen=True, slots=True)
class WalletTransfer:
    """Net flow of a watched wallet; positive ``amount`` means coins arrived."""

    asset: str
    ts: float
    amount: float
    wallet: str
    is_exchange: bool
    tx_id: str


@dataclass(slots=True)
class MarketUpdate:
    """One batch of raw data from a feed."""

    bars: list[Bar] = field(default_factory=list)
    quotes: list[Quote] = field(default_factory=list)
    trades: list[Trade] = field(default_factory=list)
    transfers: list[WalletTransfer] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class SymbolView:
    """Consolidated, point-in-time state of one symbol."""

    symbol: str
    asset_class: AssetClass
    bars: Sequence[Bar]
    quotes: dict[str, Quote]
    trades: Sequence[Trade]
    transfers: Sequence[WalletTransfer]
    quote: Quote | None
    price: float | None


@dataclass(frozen=True, slots=True)
class ArbitrageLegs:
    buy: Quote
    sell: Quote
    max_quantity: float
    net_edge_bps: float


@dataclass(frozen=True, slots=True)
class Signal:
    """Structured module output. ``score`` runs from -1 (sell) to 1 (buy)."""

    module: str
    symbol: str
    ts: float
    score: float
    confidence: float
    reason: str
    metrics: dict[str, float] = field(default_factory=dict)
    legs: ArbitrageLegs | None = None


@dataclass(frozen=True, slots=True)
class Decision:
    symbol: str
    side: Side
    score: float
    modules: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Order:
    client_id: str
    symbol: str
    side: Side
    quantity: float
    reason: str


@dataclass(frozen=True, slots=True)
class Fill:
    """An execution. ``quantity`` and ``price`` are net of base-asset fees."""

    order: Order
    ts: float
    quantity: float
    price: float
    fee: float
    venue: str

    @property
    def cash_delta(self) -> float:
        gross = self.quantity * self.price
        return -gross - self.fee if self.order.side is Side.BUY else gross - self.fee


def base_asset(symbol: str) -> str:
    return symbol.partition("/")[0]


def clamp(value: float, low: float = -1.0, high: float = 1.0) -> float:
    return max(low, min(high, value))
