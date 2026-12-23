"""Crypto bars, book and trades from Binance's public market data API."""

from __future__ import annotations

import json
from typing import Any

import httpx

from trading.config import TradingConfig
from trading.http import request_json
from trading.models import Bar, MarketUpdate, Quote, Side, Trade

DATA_URL = "https://data-api.binance.vision"
PAGE = 1000
MAX_TRADE_PAGES = 5


class BinanceFeed:
    name = "binance"

    def __init__(
        self,
        client: httpx.AsyncClient,
        config: TradingConfig,
        base_url: str = DATA_URL,
    ) -> None:
        self._client = client
        self._base_url = base_url
        self._config = config
        self._markets = {s.replace("/", ""): s for s in config.symbols.crypto}
        self._last_bar: dict[str, float] = {}
        self._next_trade: dict[str, int] = {}

    async def poll(self, now: float) -> MarketUpdate:
        update = MarketUpdate()
        lookback = (self._config.history_bars + 1) * self._config.interval_seconds
        for market, symbol in self._markets.items():
            start = self._last_bar.get(market, now - lookback)
            bars = await self._bars(market, symbol, start, now)
            if bars:
                self._last_bar[market] = bars[-1].ts
            update.bars += bars
            update.trades += await self._trades(market, symbol)
        books = await self._get(
            "/api/v3/ticker/bookTicker",
            {"symbols": json.dumps(list(self._markets), separators=(",", ":"))},
        )
        update.quotes = [
            Quote(
                self._markets[book["symbol"]],
                self.name,
                now,
                float(book["bidPrice"]),
                float(book["askPrice"]),
                float(book["bidQty"]),
                float(book["askQty"]),
            )
            for book in books
        ]
        return update

    async def history(self, start: float, end: float) -> list[Bar]:
        bars: list[Bar] = []
        for market, symbol in self._markets.items():
            bars += await self._bars(market, symbol, start, end)
        return bars

    async def _bars(
        self, market: str, symbol: str, start: float, end: float
    ) -> list[Bar]:
        bars: list[Bar] = []
        while True:
            rows = await self._get(
                "/api/v3/klines",
                {
                    "symbol": market,
                    "interval": self._config.bar_interval,
                    "startTime": int(start * 1000),
                    "limit": PAGE,
                },
            )
            closed = [row for row in rows if (row[6] + 1) / 1000 <= end]
            bars += [
                Bar(
                    symbol,
                    (row[6] + 1) / 1000,
                    *(float(value) for value in row[1:6]),
                    buy_volume=float(row[9]),
                )
                for row in closed
            ]
            if len(closed) < PAGE:
                return bars
            start = bars[-1].ts

    async def _trades(self, market: str, symbol: str) -> list[Trade]:
        trades: list[Trade] = []
        for _ in range(MAX_TRADE_PAGES):
            params: dict[str, str | int] = {"symbol": market, "limit": PAGE}
            if market in self._next_trade:
                params["fromId"] = self._next_trade[market]
            rows = await self._get("/api/v3/aggTrades", params)
            if rows:
                self._next_trade[market] = rows[-1]["a"] + 1
            trades += [
                Trade(
                    symbol,
                    row["T"] / 1000,
                    float(row["p"]),
                    float(row["q"]),
                    Side.SELL if row["m"] else Side.BUY,
                )
                for row in rows
            ]
            if len(rows) < PAGE or "fromId" not in params:
                return trades
        # Too far behind to page through; resume from the latest trades.
        del self._next_trade[market]
        return trades

    async def _get(self, path: str, params: dict[str, str | int]) -> Any:
        return await request_json(
            self._client, "GET", self._base_url + path, params=params, attempts=3
        )
