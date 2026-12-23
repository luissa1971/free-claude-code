"""Independent signal modules plus the router that combines them."""

from trading.config import TradingConfig
from trading.signals.arbitrage import ArbitrageModule
from trading.signals.base import SignalModule
from trading.signals.momentum import MomentumModule
from trading.signals.order_flow import OrderFlowModule
from trading.signals.router import SignalRouter
from trading.signals.volatility import VolatilityModule
from trading.signals.whales import WhaleModule

__all__ = ["SignalModule", "SignalRouter", "build_modules"]


def build_modules(config: TradingConfig) -> list[SignalModule]:
    return [
        OrderFlowModule(config.order_flow),
        MomentumModule(config.momentum),
        VolatilityModule(config),
        WhaleModule(config.whales),
        ArbitrageModule(config.arbitrage),
    ]
