"""Replays history through the real engine and measures the outcome."""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from itertools import pairwise

from pydantic import BaseModel

from trading.brokers.paper import PaperBroker
from trading.config import TradingConfig
from trading.engine import Engine
from trading.execution import ExecutionRouter
from trading.models import AssetClass, Bar
from trading.replay import replay

DAY = 86400


class BacktestResult(BaseModel):
    synthetic: bool
    symbols: list[str]
    days: float
    final_equity: float
    total_return: float
    benchmark_return: float
    sharpe: float
    max_drawdown: float
    trades: int
    win_rate: float
    profit_factor: float | None  # None when no trade lost money
    fees: float
    halt_reason: str | None


def paper_execution(config: TradingConfig) -> ExecutionRouter:
    return ExecutionRouter(dict.fromkeys(AssetClass, PaperBroker(config.paper)))


async def run_backtest(
    config: TradingConfig, bars: Sequence[Bar], *, synthetic: bool
) -> BacktestResult:
    if not bars:
        raise ValueError("no historical bars to test")
    engine = Engine(config, paper_execution(config))
    peak = config.starting_capital
    drawdown = 0.0
    daily: dict[int, float] = {}
    first = last = 0.0
    for now, update in replay(config, bars):
        await engine.step(update, now)
        equity = engine.portfolio.equity
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
        # A bar closing at midnight belongs to the day that just ended.
        daily[math.ceil(now / DAY)] = equity
        first, last = first or now, now

    portfolio = engine.portfolio
    wins = [t.pnl for t in portfolio.closed if t.pnl > 0]
    losses = [-t.pnl for t in portfolio.closed if t.pnl <= 0]
    return BacktestResult(
        synthetic=synthetic,
        symbols=sorted({bar.symbol for bar in bars}),
        days=(last - first) / DAY,
        final_equity=portfolio.equity,
        total_return=portfolio.equity / config.starting_capital - 1,
        benchmark_return=engine.benchmark() / config.starting_capital - 1,
        sharpe=sharpe_ratio(
            [config.starting_capital, *daily.values()],
            365 if config.symbols.crypto else 252,
        ),
        max_drawdown=drawdown,
        trades=len(portfolio.closed),
        win_rate=len(wins) / len(portfolio.closed) if portfolio.closed else 0.0,
        profit_factor=sum(wins) / sum(losses) if sum(losses) else None,
        fees=portfolio.fees,
        halt_reason=engine.risk.state.halt_reason,
    )


def sharpe_ratio(equity: Sequence[float], periods_per_year: int) -> float:
    returns = [b / a - 1 for a, b in pairwise(equity)]
    if len(returns) < 2 or (spread := statistics.stdev(returns)) < 1e-12:
        return 0.0
    return statistics.fmean(returns) / spread * math.sqrt(periods_per_year)
