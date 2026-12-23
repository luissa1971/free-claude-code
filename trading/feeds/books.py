"""Top of book from secondary crypto venues, used to find arbitrage."""

from __future__ import annotations

import httpx

from trading.http import HttpError, request_json
from trading.models import MarketUpdate, Quote

COINBASE_URL = "https://api.coinbase.com/api/v3/brokerage/market/product_book"
KRAKEN_URL = "https://api.kraken.com/0/public/Depth"


class CoinbaseFeed:
    name = "coinbase"

    def __init__(self, client: httpx.AsyncClient, symbols: list[str]) -> None:
        self._client = client
        self._symbols = symbols

    async def poll(self, now: float) -> MarketUpdate:
        quotes = []
        for symbol in self._symbols:
            data = await request_json(
                self._client,
                "GET",
                COINBASE_URL,
                params={"product_id": symbol.replace("/", "-"), "limit": 1},
                attempts=3,
            )
            book = data["pricebook"]
            if book["bids"] and book["asks"]:
                bid, ask = book["bids"][0], book["asks"][0]
                quotes.append(
                    Quote(
                        symbol,
                        self.name,
                        now,
                        float(bid["price"]),
                        float(ask["price"]),
                        float(bid["size"]),
                        float(ask["size"]),
                    )
                )
        return MarketUpdate(quotes=quotes)


class KrakenFeed:
    name = "kraken"

    def __init__(self, client: httpx.AsyncClient, symbols: list[str]) -> None:
        self._client = client
        self._symbols = symbols

    async def poll(self, now: float) -> MarketUpdate:
        quotes = []
        for symbol in self._symbols:
            pair = symbol.replace("BTC/", "XBT/").replace("/", "")
            data = await request_json(
                self._client,
                "GET",
                KRAKEN_URL,
                params={"pair": pair, "count": 1},
                attempts=3,
            )
            if data["error"]:
                raise HttpError(f"kraken: {data['error']}")
            book = next(iter(data["result"].values()))
            if book["bids"] and book["asks"]:
                (bid, bid_size, _), (ask, ask_size, _) = (
                    book["bids"][0],
                    book["asks"][0],
                )
                quotes.append(
                    Quote(
                        symbol,
                        self.name,
                        now,
                        float(bid),
                        float(ask),
                        float(bid_size),
                        float(ask_size),
                    )
                )
        return MarketUpdate(quotes=quotes)
