"""Position sizing, protective exits and portfolio-level circuit breakers."""

from __future__ import annotations

from dataclasses import dataclass, field

from trading.config import TradingConfig
from trading.models import SymbolView
from trading.portfolio import Portfolio, Position
from trading.signals.volatility import daily_volatility

DAY = 86400


@dataclass(slots=True)
class RiskState:
    peak_equity: float
    day_start_equity: float
    day: int = -1
    halt_reason: str | None = None
    frozen: bool = False  # an order's outcome is unknown: do not trade at all
    in_flight: str | None = None  # order sent, result not yet recorded
    cooldowns: dict[str, float] = field(default_factory=dict)


class RiskManager:
    def __init__(self, config: TradingConfig, state: RiskState) -> None:
        self._trading = config
        self._config = config.risk
        self.state = state

    def update(self, equity: float, now: float) -> None:
        state = self.state
        if (day := int(now // DAY)) != state.day:
            state.day = day
            state.day_start_equity = equity
        state.peak_equity = max(state.peak_equity, equity)
        if self.drawdown(equity) >= self._config.max_drawdown:
            self.halt(f"drawdown reached {self.drawdown(equity):.1%}")

    def halt(self, reason: str, *, freeze: bool = False) -> None:
        self.state.halt_reason = self.state.halt_reason or reason
        self.state.frozen = self.state.frozen or freeze

    def reset(self, equity: float) -> None:
        """Clear a halt after a human has reviewed it."""
        self.state.halt_reason = None
        self.state.frozen = False
        self.state.in_flight = None
        self.state.peak_equity = equity

    def drawdown(self, equity: float) -> float:
        return max(0.0, 1 - equity / self.state.peak_equity)

    def daily_loss(self, equity: float) -> float:
        return max(0.0, 1 - equity / self.state.day_start_equity)

    def exit_reason(self, position: Position) -> str | None:
        config = self._config
        if position.price <= position.entry_price * (1 - config.stop_loss):
            return "stop-loss"
        if config.trailing_stop and position.price <= position.peak * (
            1 - config.trailing_stop
        ):
            return "trailing stop"
        return None

    def start_cooldown(self, symbol: str, now: float) -> None:
        wait = self._config.cooldown_bars * self._trading.interval_seconds
        self.state.cooldowns[symbol] = now + wait

    def size_entry(
        self, view: SymbolView, portfolio: Portfolio, now: float
    ) -> tuple[float, str]:
        """Return the quantity to buy, or zero and why the entry is blocked."""
        config = self._config
        equity = portfolio.equity
        if self.state.halt_reason:
            return 0.0, "engine halted"
        if view.price is None:
            return 0.0, "no fresh price"
        if self.daily_loss(equity) >= config.max_daily_loss:
            return 0.0, "daily loss limit"
        if now < self.state.cooldowns.get(view.symbol, 0.0):
            return 0.0, "cooldown after stop"
        if len(portfolio.positions) >= config.max_open_positions:
            return 0.0, "too many open positions"
        volatility = daily_volatility(
            view.bars[-self._trading.volatility.window :],
            self._trading.bars_per_day(view.asset_class),
        )
        if volatility is None:
            return 0.0, "not enough history to size"

        target = min(
            config.risk_per_trade / config.stop_loss, config.max_position
        ) * min(1.0, config.target_daily_volatility / max(volatility, 1e-9))
        class_limit = config.max_class_exposure[view.asset_class] * equity
        notional = min(
            target * equity,
            config.max_gross_exposure * equity - portfolio.exposure(),
            class_limit - portfolio.exposure(view.asset_class),
            portfolio.cash * 0.99,  # leaves room for fees and slippage
        )
        if notional < config.min_order_notional:
            return 0.0, "exposure limit or below minimum order"
        return notional / view.price, "ok"
