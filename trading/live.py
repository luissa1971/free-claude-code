"""Connects feeds and brokers to the engine and keeps it running."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Sequence
from dataclasses import dataclass

import httpx
from loguru import logger

from trading.backtest import paper_execution
from trading.brokers import alpaca as alpaca_broker
from trading.brokers import binance as binance_broker
from trading.brokers.alpaca import AlpacaBroker
from trading.brokers.base import Broker
from trading.brokers.binance import BinanceBroker
from trading.config import Credentials, TradingConfig
from trading.engine import Engine
from trading.execution import ExecutionRouter
from trading.feeds.alpaca import AlpacaFeed
from trading.feeds.base import Feed
from trading.feeds.binance import DATA_URL, BinanceFeed
from trading.feeds.books import CoinbaseFeed, KrakenFeed
from trading.feeds.wallets import WalletFeed
from trading.models import AssetClass, Environment, MarketUpdate

BINANCE_PREFIX = {
    Environment.TESTNET: "BINANCE_TESTNET",
    Environment.LIVE: "BINANCE_LIVE",
}
ALPACA_PREFIX = {
    Environment.TESTNET: "ALPACA_PAPER",
    Environment.LIVE: "ALPACA_LIVE",
}


class SetupError(Exception):
    """The configuration, credentials or accounts do not allow a start."""


@dataclass(slots=True)
class FeedStatus:
    last_success: float | None = None
    error: str | None = None


class FeedHub:
    """Polls every feed at once and isolates the ones that fail."""

    def __init__(self, feeds: Sequence[Feed]) -> None:
        self._feeds = list(feeds)
        self.status = {feed.name: FeedStatus() for feed in feeds}

    async def poll(self, now: float) -> MarketUpdate:
        merged = MarketUpdate()
        results = await asyncio.gather(
            *(feed.poll(now) for feed in self._feeds), return_exceptions=True
        )
        for feed, result in zip(self._feeds, results, strict=True):
            status = self.status[feed.name]
            if isinstance(result, MarketUpdate):
                status.last_success, status.error = now, None
                merged.bars += result.bars
                merged.quotes += result.quotes
                merged.trades += result.trades
                merged.transfers += result.transfers
            elif isinstance(result, Exception):
                status.error = f"{type(result).__name__}: {result}"
                logger.warning("feed {} failed: {}", feed.name, status.error)
            else:
                raise result
        return merged


def alpaca_data_credentials() -> Credentials | None:
    """Market data accepts either key pair."""
    return Credentials.from_env("ALPACA_PAPER") or Credentials.from_env("ALPACA_LIVE")


def build_feeds(
    config: TradingConfig, environment: Environment, client: httpx.AsyncClient
) -> FeedHub:
    symbols = config.symbols
    testnet = environment is Environment.TESTNET
    feeds: list[Feed] = []
    if symbols.crypto:
        # The testnet has its own book, so its orders need its own prices.
        url = binance_broker.TESTNET_URL if testnet else DATA_URL
        feeds.append(BinanceFeed(client, config, url))
        if not testnet:
            feeds.append(CoinbaseFeed(client, symbols.crypto))
            feeds.append(KrakenFeed(client, symbols.crypto))
        if config.whales.wallets:
            feeds.append(WalletFeed(client, config.whales.wallets))
    credentials = alpaca_data_credentials() if symbols.equity else None
    if credentials:
        feeds.append(AlpacaFeed(client, config, credentials))
    hub = FeedHub(feeds)
    if symbols.equity and not credentials:
        hub.status["alpaca"] = FeedStatus(error="set ALPACA_PAPER_API_KEY and _SECRET")
    return hub


def build_execution(
    config: TradingConfig, environment: Environment, client: httpx.AsyncClient
) -> ExecutionRouter:
    if environment is Environment.PAPER:
        return paper_execution(config)
    live = environment is Environment.LIVE
    brokers: dict[AssetClass, Broker] = {}
    if config.symbols.crypto:
        brokers[AssetClass.CRYPTO] = BinanceBroker(
            client,
            binance_broker.LIVE_URL if live else binance_broker.TESTNET_URL,
            _credentials(BINANCE_PREFIX[environment]),
            config.symbols.crypto,
        )
    if config.symbols.equity:
        brokers[AssetClass.EQUITY] = AlpacaBroker(
            client,
            alpaca_broker.LIVE_URL if live else alpaca_broker.PAPER_URL,
            _credentials(ALPACA_PREFIX[environment]),
        )
    return ExecutionRouter(brokers)


def _credentials(prefix: str) -> Credentials:
    credentials = Credentials.from_env(prefix)
    if credentials is None:
        raise SetupError(
            f"set {prefix}_API_KEY and {prefix}_API_SECRET, "
            "or remove that asset class from [symbols]"
        )
    return credentials


async def check_accounts(engine: Engine) -> None:
    """Refuse to start when an account cannot back the recorded portfolio."""
    portfolio, limits = engine.portfolio, engine.config.risk.max_class_exposure
    for asset_class, broker in engine.execution.brokers.items():
        holdings = await broker.holdings()
        if holdings is None:
            continue
        for position in portfolio.positions.values():
            held = holdings.quantities.get(position.symbol, 0.0)
            if (
                position.asset_class is asset_class
                and held < position.quantity * 0.999999
            ):
                raise SetupError(
                    f"{broker.name} holds {held:g} {position.symbol} but the saved "
                    f"state expects {position.quantity:g}"
                )
        budget = limits[asset_class] * portfolio.equity
        needed = min(portfolio.cash, budget - portfolio.exposure(asset_class))
        if holdings.cash < needed:
            raise SetupError(
                f"{broker.name} has ${holdings.cash:,.2f} but may need "
                f"${needed:,.2f}; fund it or lower starting_capital"
            )


async def run_loop(
    engine: Engine, hub: FeedHub, stop: asyncio.Event, iterations: int | None
) -> None:
    done = 0
    while not stop.is_set():
        now = time.time()
        await engine.step(await hub.poll(now), now)
        done += 1
        if done == iterations:
            return
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), engine.config.poll_seconds)
