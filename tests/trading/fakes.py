"""Shared builders and an in-memory exchange that speaks the real HTTP APIs."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs

import httpx

from trading.config import TradingConfig, load_config
from trading.models import AssetClass, Bar, Quote, SymbolView

NOW = 1_750_000_000.0
PRICE = 100.0


def make_config(**overrides: Any) -> TradingConfig:
    """Default config with ``section__field=value`` overrides."""
    data = load_config().model_dump()
    for path, value in overrides.items():
        *parents, leaf = path.split("__")
        target = data
        for parent in parents:
            target = target[parent]
        target[leaf] = value
    return TradingConfig.model_validate(data)


def make_bars(closes: list[float], symbol: str = "BTC/USDT") -> list[Bar]:
    return [
        Bar(symbol, NOW + 3600 * i, c, c * 1.001, c * 0.999, c, 10.0, 5.0)
        for i, c in enumerate(closes)
    ]


def make_quote(
    price: float = PRICE, symbol: str = "BTC/USDT", venue: str = "binance", **kw: float
) -> Quote:
    return Quote(symbol, venue, kw.get("ts", NOW), price, price, 10.0, 10.0)


def make_view(price: float | None = PRICE, **overrides: Any) -> SymbolView:
    quote = make_quote(price) if price else None
    fields: dict[str, Any] = {
        "symbol": "BTC/USDT",
        "asset_class": AssetClass.CRYPTO,
        "bars": make_bars([100 + i % 2 for i in range(130)]),
        "quotes": {"binance": quote} if quote else {},
        "trades": [],
        "transfers": [],
        "quote": quote,
        "price": price,
    }
    return SymbolView(**(fields | overrides))


class FakeExchange:
    """Binance and Alpaca, reduced to what the adapters call."""

    def __init__(self) -> None:
        self.cash = 50_000.0
        self.held = {"BTC": 0.0, "AAPL": 0.0}
        self.orders: dict[str, dict[str, Any]] = {}
        self.requests: list[httpx.Request] = []
        self.market_open = True
        self.lose_response = False  # accept the order, then drop the reply
        self.drop_order = False  # drop the request before it arrives
        self.fail_paths: set[str] = set()
        self.commission_asset = "BTC"

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path in self.fail_paths:
            return httpx.Response(400, json={"msg": "broken"})
        params = {k: v[0] for k, v in parse_qs(request.url.query.decode()).items()}
        if path == "/v2/orders" and request.method == "POST":
            return self._alpaca_order(json.loads(request.content))
        if path == "/api/v3/order":
            return self._binance_order(request, params)
        now = datetime.now(UTC)
        replies: dict[str, Any] = {
            "/api/v3/account": {
                "balances": [
                    {"asset": "USDT", "free": str(self.cash)},
                    {"asset": "BTC", "free": str(self.held["BTC"])},
                ]
            },
            "/api/v3/exchangeInfo": {
                "symbols": [
                    {"filters": [{"filterType": "LOT_SIZE", "stepSize": "0.00001000"}]}
                ]
            },
            "/api/v3/ticker/price": {"price": "600"},
            "/api/v3/klines": self._klines(params),
            "/api/v3/aggTrades": [
                {"a": 7, "p": "100", "q": "2", "T": now.timestamp() * 1000, "m": True}
            ],
            "/api/v3/ticker/bookTicker": [
                {
                    "symbol": "BTCUSDT",
                    "bidPrice": "99.99",
                    "askPrice": "100.01",
                    "bidQty": "5",
                    "askQty": "5",
                }
            ],
            "/v2/clock": {"is_open": self.market_open},
            "/v2/account": {"cash": str(self.cash)},
            "/v2/positions": [{"symbol": "AAPL", "qty": str(self.held["AAPL"])}],
            "/v2/stocks/bars": {
                "bars": {
                    "AAPL": [
                        {"t": t, "o": 1, "h": 2, "l": 1, "c": 2, "v": 9}
                        for t in ("2025-06-16T11:00:00Z", "2025-06-16T14:00:00Z")
                    ]
                }
            },
            "/v2/stocks/quotes/latest": {
                "quotes": {
                    "AAPL": {
                        "t": now.isoformat(),
                        "bp": 99.9,
                        "ap": 100.1,
                        "bs": 1,
                        "as": 1,
                    }
                }
            },
            "/v2/stocks/trades": {
                "trades": {"AAPL": [{"t": now.isoformat(), "p": 100.1, "s": 5}]}
            },
        }
        if path == "/api/v3/myTrades":
            order = next(
                o
                for o in self.orders.values()
                if str(o["orderId"]) == params["orderId"]
            )
            return httpx.Response(200, json=order["fills"])
        if path == "/v2/orders:by_client_order_id":
            order = self.orders.get(params["client_order_id"])
            return httpx.Response(200 if order else 404, json=order or {})
        return httpx.Response(200 if path in replies else 404, json=replies.get(path))

    def _klines(self, params: dict[str, str]) -> list[list[Any]]:
        opened = int(params.get("startTime", "0"))
        hour = 3_600_000
        opened = -(-opened // hour) * hour
        limit = int(params.get("limit", "0"))
        price = [100 + (i % 7) / 10 for i in range(limit)]
        return [
            [t := opened + i * hour, p, p, p, p, "10", t + hour - 1, 0, 0, "6", 0, 0]
            for i, p in enumerate(price)
        ]

    def _binance_order(
        self, request: httpx.Request, params: dict[str, str]
    ) -> httpx.Response:
        if request.method == "GET":
            order = self.orders.get(params["origClientOrderId"])
            missing = {"code": -2013, "msg": "Order does not exist."}
            return httpx.Response(200 if order else 400, json=order or missing)
        if self.drop_order:
            raise httpx.ConnectError("down")
        quantity = float(params["quantity"])
        buying = params["side"] == "BUY"
        in_base = buying and self.commission_asset == "BTC"
        commission = quantity * 0.001 if in_base else 0.1
        self.held["BTC"] += (
            quantity - (commission if in_base else 0) if buying else -quantity
        )
        fill = {
            "price": "100",
            "qty": str(quantity),
            "commission": str(commission),
            "commissionAsset": "BTC"
            if in_base
            else "USDT"
            if self.commission_asset == "BTC"
            else self.commission_asset,
        }
        order = {
            "orderId": len(self.orders) + 1,
            "status": "FILLED",
            "executedQty": str(quantity),
            "time": NOW * 1000,
            "fills": [fill],
        }
        self.orders[params["newClientOrderId"]] = order
        if self.lose_response:
            raise httpx.ReadTimeout("lost")
        return httpx.Response(200, json=order | {"transactTime": NOW * 1000})

    def _alpaca_order(self, body: dict[str, str]) -> httpx.Response:
        quantity = float(body["qty"])
        self.held["AAPL"] += quantity if body["side"] == "buy" else -quantity
        order = {
            "id": str(len(self.orders)),
            "status": "filled",
            "filled_qty": body["qty"],
            "filled_avg_price": "100",
        }
        self.orders[body["client_order_id"]] = order
        if self.lose_response:
            raise httpx.ReadTimeout("lost")
        return httpx.Response(200, json=order)
