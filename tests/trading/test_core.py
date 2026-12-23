import pytest
from pydantic import ValidationError

from tests.trading.fakes import NOW, make_bars, make_config, make_quote, make_view
from trading.market import MarketData
from trading.models import AssetClass, Fill, MarketUpdate, Order, Side, WalletTransfer
from trading.portfolio import Portfolio
from trading.risk import RiskManager, RiskState
from trading.state import load_state, save_state

CRYPTO = AssetClass.CRYPTO


def fill(side, quantity, price, fee=0.0):
    return Fill(
        Order("id", "BTC/USDT", side, quantity, "why"), NOW, quantity, price, fee, "v"
    )


def make_risk(config=None, equity=10_000.0):
    return RiskManager(config or make_config(), RiskState(equity, equity))


@pytest.mark.parametrize(
    "override",
    [
        {"history_bars": 50},
        {"momentum__fast": 48},
        {"symbols__crypto": ["BTC-USD"]},
        {"risk__max_class_exposure": {"crypto": 0.4}},
        {"validation__min_iterations": 9},
        {"risk__stop_loss": 0},
    ],
)
def test_invalid_configuration_is_rejected(override):
    with pytest.raises(ValidationError):
        make_config(**override)


def test_market_merges_and_deduplicates():
    market = MarketData(make_config())
    bars = make_bars([1, 2, 3])
    transfer = WalletTransfer("BTC", NOW, 1.0, "w", True, "tx")
    update = MarketUpdate(bars=bars, quotes=[make_quote()], transfers=[transfer] * 2)
    market.apply(update)
    market.apply(update)
    view = market.views(NOW)["BTC/USDT"]
    assert [b.close for b in view.bars] == [1, 2, 3]
    assert (view.price, len(view.transfers)) == (100.0, 1)


def test_market_drops_stale_unknown_and_crossed_quotes():
    market = MarketData(make_config())
    crossed = make_quote(symbol="ETH/USDT")
    object.__setattr__(crossed, "ask", 1.0)
    market.apply(MarketUpdate(quotes=[make_quote(), make_quote(symbol="X"), crossed]))
    views = market.views(NOW + 121)
    assert views["BTC/USDT"].price is None
    assert market.views(NOW)["ETH/USDT"].price is None
    assert "X" not in views


def test_portfolio_round_trip_accounts_for_fees():
    portfolio = Portfolio(1000.0)
    portfolio.apply(fill(Side.BUY, 5, 100, 1), CRYPTO)
    assert portfolio.cash == 499
    portfolio.mark({"BTC/USDT": 110})
    assert portfolio.equity == pytest.approx(1049)
    portfolio.apply(fill(Side.SELL, 2, 110, 1), CRYPTO)
    portfolio.apply(fill(Side.SELL, 3, 110, 1), CRYPTO)
    assert portfolio.positions == {}
    assert portfolio.realized == pytest.approx(47)
    assert portfolio.equity == pytest.approx(1047)


def test_portfolio_writes_off_dust_and_refuses_overselling():
    portfolio = Portfolio(1000.0)
    portfolio.apply(fill(Side.BUY, 5, 100), CRYPTO)
    with pytest.raises(ValueError, match="cannot sell more"):
        portfolio.apply(fill(Side.SELL, 6, 100), CRYPTO)
    portfolio.apply(fill(Side.SELL, 4.99, 100), CRYPTO, dust=25)
    assert portfolio.positions == {}
    assert portfolio.realized == pytest.approx(-1)


def test_sizing_respects_position_class_and_gross_limits():
    risk, portfolio = make_risk(), Portfolio(10_000.0)
    quantity, _ = risk.size_entry(make_view(), portfolio, NOW)
    assert 0 < quantity * 100 <= 1500
    portfolio.apply(fill(Side.BUY, 40, 100), CRYPTO)
    assert risk.size_entry(make_view(), portfolio, NOW)[0] == 0


def test_sizing_shrinks_with_volatility():
    risk, portfolio = make_risk(), Portfolio(10_000.0)
    calm = make_view(bars=make_bars([100 + 0.01 * (i % 2) for i in range(50)]))
    wild = make_view(bars=make_bars([100 + 10 * (i % 2) for i in range(50)]))
    assert (
        risk.size_entry(wild, portfolio, NOW)[0]
        < risk.size_entry(calm, portfolio, NOW)[0]
    )


def test_entries_blocked_by_daily_loss_cooldown_and_missing_price():
    risk, portfolio = make_risk(), Portfolio(9_790.0)
    assert risk.size_entry(make_view(), portfolio, NOW) == (0.0, "daily loss limit")
    portfolio.cash = 10_000.0
    assert risk.size_entry(make_view(None), portfolio, NOW) == (0.0, "no fresh price")
    risk.start_cooldown("BTC/USDT", NOW)
    assert risk.size_entry(make_view(), portfolio, NOW) == (0.0, "cooldown after stop")
    assert risk.size_entry(make_view(), portfolio, NOW + 6 * 3600)[0] > 0


def test_drawdown_halts_until_reset():
    risk = make_risk()
    risk.update(9_001, NOW)
    assert risk.state.halt_reason is None
    risk.update(8_999, NOW)
    risk.update(12_000, NOW)
    assert risk.state.halt_reason
    risk.reset(12_000)
    assert risk.state.halt_reason is None


def test_stop_loss_and_trailing_stop():
    risk, portfolio = make_risk(), Portfolio(10_000.0)
    portfolio.apply(fill(Side.BUY, 1, 100), CRYPTO)
    position = portfolio.positions["BTC/USDT"]
    portfolio.mark({"BTC/USDT": 97.5})
    assert risk.exit_reason(position) is None
    portfolio.mark({"BTC/USDT": 97})
    assert risk.exit_reason(position) == "stop-loss"
    portfolio.mark({"BTC/USDT": 120})
    portfolio.mark({"BTC/USDT": 114})
    assert risk.exit_reason(position) == "trailing stop"


def test_state_round_trip_and_interrupted_order(tmp_path):
    path = tmp_path / "paper.json"
    assert load_state(path) is None
    portfolio, state = Portfolio(1000.0), RiskState(1000.0, 1000.0)
    portfolio.apply(fill(Side.BUY, 5, 100), CRYPTO)
    save_state(path, portfolio, state)
    loaded = load_state(path)
    assert loaded and loaded.portfolio == portfolio and loaded.risk == state
    state.in_flight = "buy 1 BTC/USDT"
    save_state(path, portfolio, state)
    loaded = load_state(path)
    assert loaded and loaded.risk.frozen and loaded.risk.halt_reason
