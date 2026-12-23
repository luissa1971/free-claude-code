from dataclasses import replace

import pytest

from tests.trading.fakes import NOW, make_bars, make_config, make_quote, make_view
from trading.models import Side, Signal, Trade, WalletTransfer
from trading.signals import SignalRouter, build_modules
from trading.signals.arbitrage import ArbitrageModule
from trading.signals.momentum import MomentumModule
from trading.signals.order_flow import OrderFlowModule, buy_volume
from trading.signals.volatility import VolatilityModule
from trading.signals.whales import WhaleModule

CONFIG = make_config()


def evaluate(module, view):
    return module.evaluate({view.symbol: view}, NOW)


def test_every_module_tolerates_missing_history():
    view = make_view(price=None, bars=[])
    assert [evaluate(module, view) for module in build_modules(CONFIG)] == [[]] * 5


@pytest.mark.parametrize(("bought", "sign"), [(9.0, 1), (1.0, -1)])
def test_order_flow_follows_pressure(bought, sign):
    bars = [replace(b, buy_volume=bought) for b in make_view().bars]
    (signal,) = evaluate(OrderFlowModule(CONFIG.order_flow), make_view(bars=bars))
    assert signal.score * sign > 0.5


def test_order_flow_flags_unusual_volume_and_blocks():
    bars = [replace(b, volume=10.0 + i % 3) for i, b in enumerate(make_view().bars)]
    bars[-1] = replace(bars[-1], volume=500.0, buy_volume=400.0)
    block = Trade("BTC/USDT", NOW, 100.0, 5000.0, Side.BUY)
    (signal,) = evaluate(
        OrderFlowModule(CONFIG.order_flow), make_view(bars=bars, trades=[block])
    )
    assert signal.confidence == 1.0
    assert signal.metrics["institutional"] == 1.0


def test_buy_volume_is_estimated_when_not_reported():
    bar = replace(make_bars([100])[0], buy_volume=None, low=90, high=110, close=105)
    assert buy_volume(bar) == pytest.approx(7.5)


@pytest.mark.parametrize("sign", [1, -1])
def test_momentum_detects_trend_and_breakout(sign):
    closes = [100 * 1.01 ** (sign * i) * (1 + 0.001 * (i % 2)) for i in range(60)]
    (signal,) = evaluate(
        MomentumModule(CONFIG.momentum), make_view(bars=make_bars(closes))
    )
    assert signal.score * sign > 0.5
    assert signal.metrics["breakout"] == sign


def test_volatility_flags_reversal_after_a_spike():
    closes = [100 + 0.1 * (i % 2) for i in range(129)] + [110.0]
    (signal,) = evaluate(VolatilityModule(CONFIG), make_view(bars=make_bars(closes)))
    assert signal.score < 0
    assert signal.metrics["regime_ratio"] > 1.5


def test_whales_treat_exchange_inflow_as_supply():
    transfer = WalletTransfer("BTC", NOW, 50_000.0, "w", True, "tx")
    module = WhaleModule(CONFIG.whales)
    (inflow,) = evaluate(module, make_view(transfers=[transfer]))
    (hoard,) = evaluate(
        module, make_view(transfers=[replace(transfer, is_exchange=False)])
    )
    assert (inflow.score, hoard.score) == (-1, 1)


def test_arbitrage_requires_an_edge_after_fees():
    module = ArbitrageModule(CONFIG.arbitrage)
    base = {"binance": make_quote(100)}
    small = make_view(quotes=base | {"kraken": make_quote(100.4, venue="kraken")})
    large = make_view(quotes=base | {"kraken": make_quote(102, venue="kraken")})
    assert evaluate(module, small) == []
    (signal,) = evaluate(module, large)
    assert signal.legs and signal.legs.buy.venue == "binance"
    assert 145 < signal.legs.net_edge_bps < 155


def vote(module, score, confidence=1.0):
    return Signal(module, "BTC/USDT", NOW, score, confidence, "")


def test_router_needs_agreement_to_buy_but_not_to_sell():
    router = SignalRouter(CONFIG.router)
    assert router.route([vote("momentum", 1.0)]) == []
    (buy,) = router.route([vote("momentum", 1.0), vote("order_flow", 0.5)])
    assert buy.side is Side.BUY
    assert buy.score == pytest.approx(0.8)
    (sell,) = router.route([vote("momentum", -1.0)])
    assert sell.side is Side.SELL


def test_router_ignores_neutral_and_unweighted_votes():
    router = SignalRouter(CONFIG.router)
    votes = [vote("momentum", 1.0, 0.0), vote("volatility", 0.0), vote("other", 1.0)]
    assert router.route(votes) == []
