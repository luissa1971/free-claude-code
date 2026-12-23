"""The gate in front of live trading: a real backtest plus testnet round trips."""

from __future__ import annotations

import time
from pathlib import Path

from loguru import logger
from pydantic import BaseModel, ValidationError

from trading.backtest import BacktestResult
from trading.brokers.base import OrderRejected, OrderStateUnknown
from trading.config import TradingConfig
from trading.engine import Engine
from trading.http import HttpError
from trading.live import FeedHub, SetupError
from trading.models import AssetClass, Side, SymbolView
from trading.state import write_atomic

DAY = 86400


class Iteration(BaseModel):
    ts: float
    signals: int = 0
    round_trips: list[AssetClass] = []
    errors: list[str] = []


class ValidationReport(BaseModel):
    config_fingerprint: str
    created_ts: float
    backtest: BacktestResult
    iterations: list[Iteration]

    def failures(self, config: TradingConfig, now: float) -> list[str]:
        """Every reason this report does not authorise live trading."""
        rules, test = config.validation, self.backtest
        configured = config.symbols.by_class()
        classes = set(configured.values())
        good = [
            i
            for i in self.iterations
            if not i.errors and i.signals and set(i.round_trips) == classes
        ]
        checks = [
            (
                self.config_fingerprint == config.fingerprint(),
                "the configuration changed after validation",
            ),
            (
                0 <= now - self.created_ts <= rules.max_age_days * DAY,
                f"the report is older than {rules.max_age_days:g} days",
            ),
            (not test.synthetic, "the backtest used synthetic prices"),
            (
                set(test.symbols) == set(configured),
                "the backtest does not cover every configured symbol",
            ),
            (
                test.days >= rules.min_backtest_days,
                f"backtest covers {test.days:.0f} of {rules.min_backtest_days:g} days",
            ),
            (
                test.trades >= rules.min_trades,
                f"backtest closed {test.trades} of {rules.min_trades} trades",
            ),
            (
                test.total_return > rules.min_return,
                f"backtest return {test.total_return:.2%} is not above "
                f"{rules.min_return:.2%}",
            ),
            (
                test.sharpe >= rules.min_sharpe,
                f"backtest Sharpe {test.sharpe:.2f} is below {rules.min_sharpe:g}",
            ),
            (
                test.max_drawdown <= rules.max_drawdown and not test.halt_reason,
                f"backtest drawdown {test.max_drawdown:.1%} breached the limit",
            ),
            (
                len(good) >= rules.min_iterations and len(good) == len(self.iterations),
                f"{len(good)} of {len(self.iterations)} testnet iterations passed, "
                f"{rules.min_iterations} required and none may fail",
            ),
        ]
        return [message for passed, message in checks if not passed]


async def run_iteration(engine: Engine, hub: FeedHub, now: float) -> Iteration:
    """Poll, evaluate every module and trade a probe on each testnet venue."""
    result = Iteration(ts=now)
    engine.market.apply(await hub.poll(now))
    engine.views = engine.market.views(now)
    result.signals = len(engine.evaluate(now))
    result.errors += [
        f"module {name}: {status.error}"
        for name, status in engine.module_status.items()
        if status.error
    ]
    for asset_class in engine.execution.brokers:
        candidates = [
            view
            for view in engine.views.values()
            if view.asset_class is asset_class and view.price
        ]
        if not candidates:
            result.errors.append(f"{asset_class.value}: no fresh price")
            continue
        try:
            await _round_trip(engine, candidates[0], now)
        except (OrderRejected, OrderStateUnknown, HttpError) as error:
            result.errors.append(f"{asset_class.value}: {error}")
        else:
            result.round_trips.append(asset_class)
    return result


async def _round_trip(engine: Engine, view: SymbolView, now: float) -> None:
    broker = engine.execution.brokers[view.asset_class]
    probe = engine.config.validation.probe_notional
    if view.price is None:
        raise OrderRejected(f"no fresh price for {view.symbol}")
    before = await broker.holdings()
    execute = engine.execution.execute
    bought = await execute(view, Side.BUY, probe / view.price, "probe", now)
    sold = await execute(view, Side.SELL, bought.quantity, "probe", now)
    after = await broker.holdings()
    if before is None or after is None:
        raise OrderRejected(f"{broker.name} is simulated, not a testnet")
    drift = after.quantities.get(view.symbol, 0.0) - before.quantities.get(
        view.symbol, 0.0
    )
    expected = bought.quantity - sold.quantity
    if abs(drift - expected) * view.price > probe * 0.05:
        raise OrderRejected(f"{view.symbol} balance moved by {drift:g} unexpectedly")


def save_report(path: Path, report: ValidationReport) -> None:
    write_atomic(path, report.model_dump_json(indent=2).encode())


def require_validation(path: Path, config: TradingConfig) -> None:
    """Raise unless a fresh, passing report covers this exact configuration."""
    if not path.exists():
        raise SetupError("live trading needs a report: run the validate command first")
    try:
        report = ValidationReport.model_validate_json(path.read_bytes())
    except ValidationError as error:
        raise SetupError(f"{path} is not a valid report") from error
    if failures := report.failures(config, time.time()):
        raise SetupError("live trading is locked:\n- " + "\n- ".join(failures))
    logger.info("validation report accepted: {}", path)
