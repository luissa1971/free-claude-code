"""US equity bars, quotes and trades from Alpaca's free IEX feed."""

from __future__ import annotations

from datetime import UTC, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from trading.config import Credentials, TradingConfig
from trading.http import request_json
from trading.models import Bar, MarketUpdate, Quote, Side, Trade

DATA_URL = "https://data.alpaca.markets/v2/stocks"
TIMEFRAMES = {"1m": "1Min", "5m": "5Min", "15m": "15Min", "1h": "1Hour", "1d": "1Day"}
NEW_YORK = ZoneInfo("America/New_York")
SESSION_SHARE = 5.0  # calendar time per hour of regular session, holidays included


def parse_time(value: str) -> float:
    return datetime.fromisoformat(value).timestamp()


def format_time(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def in_regular_session(start: float, end: float) -> bool:
    ended = datetime.fromtimestamp(end, NEW_YORK)
    began = datetime.fromtimestamp(start, NEW_YORK)
    return ended.time() > time(9, 30) and began.time() < time(16)


class AlpacaFeed:
    name = "alpaca"

    def __init__(
        self,
        client: httpx.AsyncClient,
        config: TradingConfig,
        credentials: Credentials,
    ) -> None:
        self._client = client
        self._config = config
        self._headers = credentials.alpaca_headers()
        self._symbols = ",".join(config.symbols.equity)
        self._bars_from: float | None = None
        self._trades_from: float | None = None

    async def poll(self, now: float) -> MarketUpdate:
        interval = self._config.interval_seconds
        warmup = self._config.history_bars * interval * SESSION_SHARE + 5 * 86400
        start = now - warmup if self._bars_from is None else self._bars_from
        update = MarketUpdate(bars=await self.history(start, now))
        # Re-read a little: thinly traded bars can be published late.
        self._bars_from = now - 3 * interval

        latest = await self._get("/quotes/latest", {})
        update.quotes = [
            Quote(
                symbol,
                self.name,
                parse_time(quote["t"]),
                float(quote["bp"]),
                float(quote["ap"]),
                float(quote["bs"]),
                float(quote["as"]),
            )
            for symbol, quote in latest["quotes"].items()
        ]
        mids = {quote.symbol: quote.mid for quote in update.quotes}
        since = self._trades_from or now - self._config.poll_seconds
        rows = await self._pages(
            "/trades", "trades", {"start": format_time(since), "end": format_time(now)}
        )
        # The tape has no aggressor flag, so compare with the latest midpoint.
        update.trades = [
            Trade(
                symbol,
                parse_time(row["t"]),
                float(row["p"]),
                float(row["s"]),
                Side.BUY if row["p"] >= mids.get(symbol, row["p"]) else Side.SELL,
            )
            for symbol, row in rows
        ]
        self._trades_from = now
        return update

    async def history(self, start: float, end: float) -> list[Bar]:
        interval = self._config.interval_seconds
        rows = await self._pages(
            "/bars",
            "bars",
            {
                "timeframe": TIMEFRAMES[self._config.bar_interval],
                "adjustment": "split",
                "start": format_time(start),
                "end": format_time(end),
            },
        )
        bars = []
        for symbol, row in rows:
            opened = parse_time(row["t"])
            closed = opened + interval
            intraday = interval < 86400
            if closed > end or (intraday and not in_regular_session(opened, closed)):
                continue
            bars.append(
                Bar(
                    symbol,
                    closed,
                    *(float(row[key]) for key in ("o", "h", "l", "c", "v")),
                )
            )
        return bars

    async def _pages(
        self, path: str, key: str, params: dict[str, str | int]
    ) -> list[tuple[str, Any]]:
        rows: list[tuple[str, Any]] = []
        params = params | {"limit": 10000}
        while True:
            data = await self._get(path, params)
            for symbol, items in (data[key] or {}).items():
                rows += [(symbol, item) for item in items]
            if not data.get("next_page_token"):
                return rows
            params["page_token"] = data["next_page_token"]

    async def _get(self, path: str, params: dict[str, str | int]) -> Any:
        return await request_json(
            self._client,
            "GET",
            DATA_URL + path,
            params=params | {"symbols": self._symbols, "feed": "iex"},
            headers=self._headers,
            attempts=3,
        )
