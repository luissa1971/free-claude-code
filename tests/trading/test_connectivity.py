"""Feeds, brokers, the testnet loop and the live gate, over fake HTTP."""

import time

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from tests.trading.fakes import NOW, FakeExchange, make_config, make_view
from trading.backtest import BacktestResult
from trading.brokers.alpaca import AlpacaBroker
from trading.brokers.base import OrderRejected, OrderStateUnknown
from trading.brokers.binance import BinanceBroker
from trading.cli import build_parser, run
from trading.config import Credentials
from trading.dashboard import create_app
from trading.engine import Engine
from trading.feeds.alpaca import AlpacaFeed
from trading.feeds.binance import BinanceFeed
from trading.feeds.books import CoinbaseFeed, KrakenFeed
from trading.feeds.wallets import net_amount
from trading.http import HttpError, request_json
from trading.live import SetupError, build_execution, build_feeds, check_accounts
from trading.models import AssetClass, Environment, Order, Side
from trading.validation import (
    Iteration,
    ValidationReport,
    require_validation,
    run_iteration,
    save_report,
)

CONFIG = make_config(
    symbols__crypto=["BTC/USDT"], symbols__equity=["AAPL"], whales__wallets=[]
)
KEYS = Credentials(SecretStr("key"), SecretStr("secret"))
VIEW = make_view()
STOCK = make_view(symbol="AAPL", asset_class=AssetClass.EQUITY)


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    async def instant(_):
        return None

    monkeypatch.setattr("trading.http.asyncio.sleep", instant)


@pytest.fixture
def credentials(monkeypatch):
    for prefix in ("BINANCE_TESTNET", "ALPACA_PAPER"):
        monkeypatch.setenv(f"{prefix}_API_KEY", "key")
        monkeypatch.setenv(f"{prefix}_API_SECRET", "secret")


def binance(exchange):
    return BinanceBroker(exchange.client(), "https://x", KEYS, ["BTC/USDT"])


def alpaca(exchange):
    return AlpacaBroker(exchange.client(), "https://x", KEYS, poll_delay=0)


def order(side=Side.BUY, quantity=1.0, symbol="BTC/USDT"):
    return Order("cid", symbol, side, quantity, "why")


@pytest.mark.asyncio
async def test_binance_fill_is_net_of_base_commission():
    exchange = FakeExchange()
    fill = await binance(exchange).submit(order(quantity=1.0000099), VIEW, NOW)
    assert fill.quantity == pytest.approx(0.999)
    assert fill.cash_delta == pytest.approx(-100)
    sent = next(r for r in exchange.requests if r.method == "POST")
    assert sent.url.params["quantity"] == "1.00000"
    assert len(sent.url.params["signature"]) == 64
    assert sent.headers["X-MBX-APIKEY"] == "key"


@pytest.mark.asyncio
async def test_binance_converts_bnb_commission():
    exchange = FakeExchange()
    exchange.commission_asset = "BNB"
    fill = await binance(exchange).submit(order(), VIEW, NOW)
    assert (fill.quantity, fill.fee) == (1.0, pytest.approx(60))


@pytest.mark.asyncio
async def test_lost_response_is_recovered_without_a_second_order():
    exchange = FakeExchange()
    exchange.lose_response = True
    assert (await binance(exchange).submit(order(), VIEW, NOW)).quantity > 0
    stock = await alpaca(exchange).submit(order(symbol="AAPL"), STOCK, NOW)
    assert stock.quantity == 1
    assert sum(r.method == "POST" for r in exchange.requests) == 2


@pytest.mark.asyncio
async def test_order_that_never_arrived_is_a_rejection():
    exchange = FakeExchange()
    exchange.drop_order = True
    with pytest.raises(OrderRejected, match="never arrived"):
        await binance(exchange).submit(order(), VIEW, NOW)


@pytest.mark.asyncio
async def test_unverifiable_order_is_unknown():
    exchange = FakeExchange()
    exchange.lose_response = True
    exchange.fail_paths = {"/api/v3/myTrades"}
    with pytest.raises(OrderStateUnknown):
        await binance(exchange).submit(order(), VIEW, NOW)


@pytest.mark.asyncio
async def test_orders_below_lot_size_or_out_of_hours_are_rejected():
    exchange = FakeExchange()
    exchange.market_open = False
    with pytest.raises(OrderRejected, match="lot size"):
        await binance(exchange).submit(order(quantity=1e-6), VIEW, NOW)
    with pytest.raises(OrderRejected, match="closed"):
        await alpaca(exchange).submit(order(symbol="AAPL"), STOCK, NOW)
    assert exchange.orders == {}


@pytest.mark.asyncio
async def test_binance_feed_pages_and_skips_the_open_bar():
    feed = BinanceFeed(FakeExchange().client(), CONFIG)
    start = NOW // 3600 * 3600
    bars = await feed.history(start, start + 1500.5 * 3600)
    assert len(bars) == 1500
    assert len({bar.ts for bar in bars}) == 1500
    update = await feed.poll(time.time())
    assert update.trades[0].side is Side.SELL
    assert update.quotes[0].bid == 99.99


@pytest.mark.asyncio
async def test_alpaca_feed_keeps_regular_session_and_infers_side():
    feed = AlpacaFeed(FakeExchange().client(), CONFIG, KEYS)
    update = await feed.poll(time.time())
    assert len(update.bars) == 1  # the 07:00 New York bar is pre-market
    assert update.trades[0].side is Side.BUY


@pytest.mark.asyncio
async def test_secondary_books_are_parsed():
    def reply(request):
        if "kraken" in request.url.host:
            assert request.url.params["pair"] == "XBTUSDT"
            book = {"bids": [["9", "1", 0]], "asks": [["10", "2", 0]]}
            return httpx.Response(200, json={"error": [], "result": {"X": book}})
        side = {"price": "9", "size": "1"}
        return httpx.Response(200, json={"pricebook": {"bids": [side], "asks": [side]}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
    for feed in (CoinbaseFeed(client, ["BTC/USDT"]), KrakenFeed(client, ["BTC/USDT"])):
        (quote,) = (await feed.poll(NOW)).quotes
        assert (quote.bid, quote.bid_size, quote.venue) == (9, 1, feed.name)


def test_wallet_net_amount():
    def output(address, value):
        return {"scriptpubkey_address": address, "value": value}

    tx = {
        "vin": [{"prevout": output("me", 5e8)}, {"prevout": None}],
        "vout": [output("me", 1e8), output("you", 4e8)],
    }
    assert net_amount(tx, "me") == -4


@pytest.mark.asyncio
async def test_http_errors_hide_signed_queries_and_retry():
    calls = []

    def reply(request):
        calls.append(request)
        return httpx.Response(503, text="busy")

    client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
    with pytest.raises(HttpError) as caught:
        await request_json(client, "GET", "https://x/a?signature=zz", attempts=3)
    assert "zz" not in str(caught.value)
    assert len(calls) == 3


@pytest.mark.asyncio
async def test_failed_feed_does_not_stop_the_others(credentials):
    exchange = FakeExchange()
    exchange.fail_paths = {"/api/v3/klines"}
    hub = build_feeds(CONFIG, Environment.TESTNET, exchange.client())
    update = await hub.poll(time.time())
    assert hub.status["binance"].error and not hub.status["alpaca"].error
    assert {q.symbol for q in update.quotes} == {"AAPL"}


def make_report(iterations, **backtest):
    fields = {
        "synthetic": False,
        "symbols": ["AAPL", "BTC/USDT"],
        "days": 180,
        "final_equity": 11_000,
        "total_return": 0.1,
        "benchmark_return": 0.05,
        "sharpe": 1.0,
        "max_drawdown": 0.05,
        "trades": 60,
        "win_rate": 0.5,
        "profit_factor": 1.5,
        "fees": 10,
        "halt_reason": None,
    }
    return ValidationReport(
        config_fingerprint=CONFIG.fingerprint(),
        created_ts=time.time(),
        backtest=BacktestResult.model_validate(fields | backtest),
        iterations=iterations,
    )


GOOD = [Iteration(ts=NOW, signals=1, round_trips=list(AssetClass)) for _ in range(10)]


@pytest.mark.asyncio
async def test_ten_iterations_against_fake_testnets_unlock_live(credentials, tmp_path):
    exchange = FakeExchange()
    client = exchange.client()
    engine = Engine(CONFIG, build_execution(CONFIG, Environment.TESTNET, client))
    await check_accounts(engine)
    hub = build_feeds(CONFIG, Environment.TESTNET, client)
    iterations = [await run_iteration(engine, hub, time.time()) for _ in range(10)]
    assert [i.errors for i in iterations] == [[]] * 10
    assert engine.execution.stats.filled == 40
    save_report(tmp_path / "r.json", make_report(iterations))
    require_validation(tmp_path / "r.json", CONFIG)


@pytest.mark.asyncio
async def test_iteration_records_failures(credentials):
    exchange = FakeExchange()
    exchange.market_open = False
    client = exchange.client()
    engine = Engine(CONFIG, build_execution(CONFIG, Environment.TESTNET, client))
    hub = build_feeds(CONFIG, Environment.TESTNET, client)
    result = await run_iteration(engine, hub, time.time())
    assert result.round_trips == [AssetClass.CRYPTO]
    assert "closed" in result.errors[0]


@pytest.mark.parametrize(
    ("report", "reason"),
    [
        (make_report(GOOD, synthetic=True), "synthetic"),
        (make_report(GOOD, symbols=["AAPL"]), "every configured symbol"),
        (make_report(GOOD, days=10), "days"),
        (make_report(GOOD, trades=3), "trades"),
        (make_report(GOOD, total_return=-0.1), "return"),
        (make_report(GOOD, sharpe=0.1), "Sharpe"),
        (make_report(GOOD, max_drawdown=0.2), "drawdown"),
        (make_report(GOOD[:9]), "iterations"),
        (make_report([*GOOD, Iteration(ts=NOW, errors=["x"])]), "iterations"),
        (
            make_report(GOOD).model_copy(
                update={"created_ts": time.time() - 8 * 86400}
            ),
            "older",
        ),
        (
            make_report(GOOD).model_copy(update={"config_fingerprint": "x"}),
            "configuration changed",
        ),
    ],
)
def test_live_gate_rejects_weak_reports(tmp_path, report, reason):
    save_report(tmp_path / "r.json", report)
    with pytest.raises(SetupError, match=reason):
        require_validation(tmp_path / "r.json", CONFIG)


@pytest.mark.asyncio
async def test_live_run_is_locked_by_default(tmp_path):
    parser = build_parser()
    base = ["--state-dir", str(tmp_path), "run", "--env", "live"]
    with pytest.raises(SetupError, match="confirm-live"):
        await run(parser.parse_args(base), CONFIG)
    with pytest.raises(SetupError, match="validate command"):
        await run(parser.parse_args([*base, "--confirm-live"]), CONFIG)


@pytest.mark.asyncio
async def test_underfunded_or_mismatched_accounts_block_the_start(credentials):
    exchange = FakeExchange()
    client = exchange.client()
    engine = Engine(CONFIG, build_execution(CONFIG, Environment.TESTNET, client))
    exchange.cash = 100
    with pytest.raises(SetupError, match="fund it"):
        await check_accounts(engine)
    exchange.cash = 50_000
    fill = await binance(exchange).submit(order(), VIEW, NOW)
    engine.portfolio.apply(fill, AssetClass.CRYPTO)
    exchange.held["BTC"] = 0
    with pytest.raises(SetupError, match="saved state expects"):
        await check_accounts(engine)


def test_missing_testnet_keys_are_explained(monkeypatch):
    monkeypatch.delenv("BINANCE_TESTNET_API_KEY", raising=False)
    with pytest.raises(SetupError, match="BINANCE_TESTNET_API_KEY"):
        build_execution(CONFIG, Environment.TESTNET, FakeExchange().client())


def test_dashboard_serves_state_to_local_hosts_only():
    app = create_app(lambda: {"equity": 1})
    local = TestClient(app, base_url="http://127.0.0.1")
    assert local.get("/api/state").json() == {"equity": 1}
    assert "Painel" in local.get("/").text
    assert TestClient(app, base_url="http://evil.test").get("/").status_code == 400
