"""One trading step: market -> signals -> decisions -> risk -> execution."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from loguru import logger

from trading.brokers.base import OrderRejected, OrderStateUnknown
from trading.config import TradingConfig
from trading.execution import ExecutionRouter
from trading.market import MarketData
from trading.models import Fill, MarketUpdate, Side, Signal, SymbolView
from trading.portfolio import Portfolio, Position
from trading.risk import RiskManager, RiskState
from trading.signals import SignalModule, SignalRouter, build_modules

CURVE_POINTS = 2000


@dataclass(slots=True)
class ModuleStatus:
    signals: int = 0
    latency_ms: float = 0.0
    error: str | None = None


@dataclass(frozen=True, slots=True)
class CurvePoint:
    ts: float
    equity: float
    benchmark: float


class Engine:
    def __init__(
        self,
        config: TradingConfig,
        execution: ExecutionRouter,
        portfolio: Portfolio | None = None,
        risk_state: RiskState | None = None,
        modules: Sequence[SignalModule] | None = None,
        persist: Callable[[Portfolio, RiskState], None] | None = None,
    ) -> None:
        """``persist`` runs around every order and after every step."""
        self.config = config
        self.execution = execution
        self.portfolio = portfolio or Portfolio(config.starting_capital)
        equity = self.portfolio.equity
        self.risk = RiskManager(config, risk_state or RiskState(equity, equity))
        self.market = MarketData(config)
        self.modules = build_modules(config) if modules is None else list(modules)
        self.router = SignalRouter(config.router)
        self.module_status = {m.name: ModuleStatus() for m in self.modules}
        self.signals: list[Signal] = []
        self.views: Mapping[str, SymbolView] = {}
        self.curve: deque[CurvePoint] = deque(maxlen=CURVE_POINTS)
        self.events: deque[dict[str, Any]] = deque(maxlen=100)
        self.now = 0.0
        self._persist = persist
        self.session_start_equity = equity
        self._base_prices: dict[str, float] = {}
        self._last_prices: dict[str, float] = {}

    async def step(self, update: MarketUpdate, now: float) -> None:
        self.now = now
        self.market.apply(update)
        self.views = self.market.views(now)
        prices = {s: v.price for s, v in self.views.items() if v.price is not None}
        self._last_prices |= prices
        self._base_prices = prices | self._base_prices
        self.portfolio.mark(prices)
        self.signals = self.evaluate(now)
        self.risk.update(self.portfolio.equity, now)
        if not self.risk.state.frozen:
            try:
                await self._trade(now)
            except OrderStateUnknown as error:
                self.risk.halt(f"unknown order state: {error}", freeze=True)
                self._event("halt", str(error))
        self.curve.append(CurvePoint(now, self.portfolio.equity, self.benchmark()))
        self._save()

    def evaluate(self, now: float) -> list[Signal]:
        """Run every module; one that fails cannot take the others down."""
        signals: list[Signal] = []
        for module in self.modules:
            status = self.module_status[module.name]
            started = time.perf_counter()
            try:
                found = module.evaluate(self.views, now)
            except Exception as error:
                logger.exception("signal module {} failed", module.name)
                status.signals, status.error = 0, f"{type(error).__name__}: {error}"
            else:
                signals += found
                status.signals, status.error = len(found), None
            status.latency_ms = (time.perf_counter() - started) * 1000
        return signals

    def benchmark(self) -> float:
        """Equal-weight buy and hold of every symbol, from the first price seen."""
        base = self._base_prices
        if not base:
            return self.session_start_equity
        growth = sum(self._last_prices[s] / p for s, p in base.items()) / len(base)
        return self.session_start_equity * growth

    async def _trade(self, now: float) -> None:
        halted = self.risk.state.halt_reason
        for position in list(self.portfolio.positions.values()):
            reason = "engine halted" if halted else self.risk.exit_reason(position)
            if reason and await self._close(position, reason, now) and not halted:
                self.risk.start_cooldown(position.symbol, now)
        if halted:
            return
        for decision in self.router.route(self.signals):
            position = self.portfolio.positions.get(decision.symbol)
            view = self.views[decision.symbol]
            label = f"score {decision.score:+.2f} ({', '.join(decision.modules)})"
            if decision.side is Side.SELL:
                if position:
                    await self._close(position, label, now)
            elif position is None:
                quantity, _ = self.risk.size_entry(view, self.portfolio, now)
                if quantity:
                    await self._execute(view, Side.BUY, quantity, label, now)

    async def _close(self, position: Position, reason: str, now: float) -> bool:
        view = self.views[position.symbol]
        if view.price is None:
            return False  # market closed or feed down; retried on the next step
        fill = await self._execute(view, Side.SELL, position.quantity, reason, now)
        return fill is not None

    async def _execute(
        self, view: SymbolView, side: Side, quantity: float, reason: str, now: float
    ) -> Fill | None:
        # Recorded before sending: a crash mid-order is detected on restart.
        state = self.risk.state
        state.in_flight = f"{side.value} {quantity:.6g} {view.symbol}"
        self._save()
        try:
            fill = await self.execution.execute(view, side, quantity, reason, now)
        except OrderRejected as error:
            state.in_flight = None
            self._event("rejected", f"{side.value} {view.symbol}: {error}")
            return None
        self.portfolio.apply(
            fill, view.asset_class, dust=self.config.risk.min_order_notional
        )
        state.in_flight = None
        self._save()
        self._event(
            "fill",
            f"{side.value} {fill.quantity:.6g} {view.symbol} @ {fill.price:,.2f}: {reason}",
        )
        return fill

    def _save(self) -> None:
        if self._persist:
            self._persist(self.portfolio, self.risk.state)

    def _event(self, kind: str, text: str) -> None:
        self.events.append({"ts": self.now, "kind": kind, "text": text})
        logger.info("[{}] {}", kind, text)

    def snapshot(self) -> dict[str, Any]:
        """JSON-ready state for the dashboard."""
        portfolio, risk = self.portfolio, self.risk
        equity = portfolio.equity
        return {
            "ts": self.now,
            "equity": equity,
            "cash": portfolio.cash,
            "growth": equity / self.config.starting_capital - 1,
            "session_pnl": equity - self.session_start_equity,
            "session_return": equity / self.session_start_equity - 1,
            "benchmark_return": self.benchmark() / self.session_start_equity - 1,
            "realized": portfolio.realized,
            "fees": portfolio.fees,
            "curve": [asdict(point) for point in self.curve],
            "positions": [
                asdict(p)
                | {
                    "entry_price": p.entry_price,
                    "value": p.value,
                    "unrealized": p.unrealized,
                }
                for p in portfolio.positions.values()
            ],
            "modules": [
                {"name": name} | asdict(status)
                for name, status in self.module_status.items()
            ],
            "router": [
                asdict(decision) for decision in self.router.route(self.signals)
            ],
            "signals": [asdict(signal) for signal in self.signals],
            "coverage": [
                {
                    "symbol": view.symbol,
                    "asset_class": view.asset_class,
                    "price": view.price,
                    "venues": sorted(view.quotes),
                    "bars": len(view.bars),
                }
                for view in self.views.values()
            ],
            "execution": asdict(self.execution.stats),
            "risk": {
                "halt_reason": risk.state.halt_reason,
                "drawdown": risk.drawdown(equity),
                "max_drawdown": self.config.risk.max_drawdown,
                "daily_loss": risk.daily_loss(equity),
                "max_daily_loss": self.config.risk.max_daily_loss,
                "exposure": portfolio.exposure() / equity if equity else 0.0,
                "max_exposure": self.config.risk.max_gross_exposure,
            },
            "events": list(self.events)[::-1],
        }
