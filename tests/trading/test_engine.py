from dataclasses import replace

import pytest

from tests.trading.fakes import NOW, make_bars, make_config, make_quote
from trading.backtest import paper_execution, run_backtest, sharpe_ratio
from trading.brokers.base import OrderRejected, OrderStateUnknown
from trading.brokers.paper import PaperBroker
from trading.engine import Engine
from trading.execution import ExecutionRouter
from trading.feeds.synthetic import synthetic_bars
from trading.models import AssetClass, MarketUpdate, Side, Signal
from trading.replay import replay

CONFIG = make_config(
    symbols__crypto=["BTC/USDT"], symbols__equity=[], whales__wallets=[]
)


class Scripted:
    """A module whose vote the test controls."""

    def __init__(self, name):
        self.name = name
        self.score = 1.0

    def evaluate(self, views, now):
        return [Signal(self.name, s, now, self.score, 1.0, "script") for s in views]


class Broken:
    name = "broken"

    def evaluate(self, views, now):
        raise RuntimeError("boom")


class FailingBroker(PaperBroker):
    def __init__(self, error):
        super().__init__(CONFIG.paper)
        self.error = error

    async def submit(self, order, view, now):
        raise self.error


def make_engine(**kwargs):
    modules = [Scripted("momentum"), Scripted("order_flow")]
    kwargs.setdefault("execution", paper_execution(CONFIG))
    return Engine(CONFIG, modules=modules, **kwargs), modules


def warmup():
    return make_bars([100 + 0.1 * (i % 2) for i in range(130)])


async def step(engine, price, minutes, bars=()):
    now = NOW + 60 * minutes
    await engine.step(
        MarketUpdate(bars=list(bars), quotes=[make_quote(price, ts=now)]), now
    )


@pytest.mark.asyncio
async def test_signals_open_and_close_a_position():
    engine, modules = make_engine()
    await step(engine, 100, 0, warmup())
    assert "BTC/USDT" in engine.portfolio.positions
    await step(engine, 101, 1)
    assert engine.execution.stats.filled == 1
    for module in modules:
        module.score = -1.0
    await step(engine, 102, 2)
    assert engine.portfolio.positions == {}
    assert engine.portfolio.realized > 0


@pytest.mark.asyncio
async def test_stop_loss_exits_and_blocks_reentry():
    engine, _ = make_engine()
    await step(engine, 100, 0, warmup())
    await step(engine, 96, 1)
    await step(engine, 96, 2)
    assert engine.portfolio.positions == {}
    assert engine.portfolio.closed[0].reason == "stop-loss"
    assert engine.execution.stats.submitted == 2


@pytest.mark.asyncio
async def test_drawdown_closes_everything_and_stops_trading():
    engine, _ = make_engine()
    await step(engine, 100, 0, warmup())
    engine.risk.halt("test")
    await step(engine, 100, 1)
    await step(engine, 100, 2)
    assert engine.portfolio.positions == {}
    assert engine.execution.stats.submitted == 2


@pytest.mark.asyncio
async def test_rejected_order_changes_nothing():
    broker = FailingBroker(OrderRejected("no"))
    engine, _ = make_engine(execution=ExecutionRouter({AssetClass.CRYPTO: broker}))
    await step(engine, 100, 0, warmup())
    assert engine.portfolio.equity == CONFIG.starting_capital
    assert engine.risk.state.in_flight is None
    assert engine.events[-1]["kind"] == "rejected"


@pytest.mark.asyncio
async def test_unknown_order_freezes_the_engine():
    broker = FailingBroker(OrderStateUnknown("?"))
    engine, _ = make_engine(execution=ExecutionRouter({AssetClass.CRYPTO: broker}))
    await step(engine, 100, 0, warmup())
    await step(engine, 100, 1)
    assert engine.risk.state.frozen
    assert engine.execution.stats.submitted == 1


@pytest.mark.asyncio
async def test_state_is_saved_before_and_after_each_order():
    saved = []
    engine, _ = make_engine(
        persist=lambda p, r: saved.append((r.in_flight, len(p.positions)))
    )
    await step(engine, 100, 0, warmup())
    assert saved[0][0].startswith("buy") and saved[0][1] == 0
    assert saved[1] == (None, 1)


@pytest.mark.asyncio
async def test_broken_module_is_isolated_and_reported():
    engine = Engine(
        CONFIG, paper_execution(CONFIG), modules=[Broken(), Scripted("momentum")]
    )
    await step(engine, 100, 0)
    modules = {m["name"]: m for m in engine.snapshot()["modules"]}
    assert modules["broken"]["error"] == "RuntimeError: boom"
    assert modules["momentum"]["signals"] == 1


@pytest.mark.asyncio
async def test_paper_fill_costs_spread_slippage_and_fee():
    engine, _ = make_engine()
    await step(engine, 100, 0)
    view = engine.views["BTC/USDT"]
    buy = await engine.execution.execute(view, Side.BUY, 1, "", NOW)
    assert buy.price == pytest.approx(100.03)
    assert buy.fee == pytest.approx(0.10003)


def test_replay_fills_at_the_next_open_without_showing_the_next_bar():
    bars = make_bars([100, 110])
    object.__setattr__(bars[1], "open", 105.0)
    (_, first), (_, last) = replay(CONFIG, bars)
    assert first.bars == [bars[0]]
    assert first.quotes[0].mid == pytest.approx(105)
    assert last.quotes[0].mid == pytest.approx(110)


@pytest.mark.asyncio
async def test_backtest_with_every_module_is_reproducible():
    config = make_config()
    bars = synthetic_bars(config, NOW, NOW + 30 * 86400, seed=4)
    first = await run_backtest(config, bars, synthetic=True)
    assert first == await run_backtest(config, bars, synthetic=True)
    assert first.trades > 0
    assert first.fees > 0
    assert first.max_drawdown < config.risk.max_drawdown
    assert len(first.symbols) == 6


@pytest.mark.asyncio
async def test_backtest_does_not_peek_at_the_future():
    """Changing later bars must not change earlier equity."""
    bars = synthetic_bars(CONFIG, NOW, NOW + 20 * 86400, seed=4)
    cut = len(bars) // 2
    changed = bars[:cut] + [
        replace(bar, open=500.0, high=500.0, low=500.0, close=500.0)
        for bar in bars[cut:]
    ]
    curves = []
    for series in (bars, changed):
        engine = Engine(CONFIG, paper_execution(CONFIG))
        for now, update in replay(CONFIG, series):
            await engine.step(update, now)
        curves.append([p.equity for p in engine.curve][: cut - 1])
    assert curves[0] == curves[1]


@pytest.mark.asyncio
async def test_backtest_without_data_fails():
    with pytest.raises(ValueError, match="no historical bars"):
        await run_backtest(CONFIG, [], synthetic=True)


def test_sharpe_of_a_flat_curve_is_zero():
    assert sharpe_ratio([1, 1, 1], 365) == 0
