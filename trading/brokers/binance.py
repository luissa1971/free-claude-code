"""Binance spot market orders, on the testnet or on the live exchange."""

from __future__ import annotations

import hashlib
import hmac
import time
from decimal import ROUND_DOWN, Decimal
from typing import Any
from urllib.parse import urlencode

import httpx

from trading.brokers.base import Holdings, OrderRejected, OrderStateUnknown
from trading.config import Credentials
from trading.http import HttpError, request_json
from trading.models import Fill, Order, Side, SymbolView, base_asset

TESTNET_URL = "https://testnet.binance.vision"
LIVE_URL = "https://api.binance.com"
ORDER_NOT_FOUND = "-2013"


class BinanceBroker:
    name = "binance"

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        credentials: Credentials,
        symbols: list[str],
    ) -> None:
        self._client = client
        self._base_url = base_url
        self._credentials = credentials
        self._symbols = symbols
        self._steps: dict[str, Decimal] = {}

    async def submit(self, order: Order, view: SymbolView, now: float) -> Fill:
        market = order.symbol.replace("/", "")
        try:
            quantity = await self._round(market, order.quantity)
        except HttpError as error:
            raise OrderRejected(str(error)) from error
        if quantity <= 0:
            raise OrderRejected(f"{order.symbol} quantity is below the lot size")
        try:
            result = await self._signed(
                "POST",
                "/api/v3/order",
                {
                    "symbol": market,
                    "side": order.side.value.upper(),
                    "type": "MARKET",
                    "quantity": format(quantity, "f"),
                    "newClientOrderId": order.client_id,
                    "newOrderRespType": "FULL",
                },
            )
            fills = result["fills"]
        except HttpError as error:
            if error.status is not None and 400 <= error.status < 500:
                raise OrderRejected(str(error)) from error
            result, fills = await self._recover(order, market)
        if not fills:
            raise OrderRejected(f"{order.symbol} order executed nothing")
        ts = float(result.get("transactTime") or result["time"]) / 1000
        try:
            return await self._fill(order, ts, fills)
        except HttpError as error:
            # It executed, but its true cost could not be established.
            raise OrderStateUnknown(f"{order.client_id}: {error}") from error

    async def holdings(self) -> Holdings:
        account = await self._signed("GET", "/api/v3/account", {}, attempts=3)
        free = {b["asset"]: float(b["free"]) for b in account["balances"]}
        return Holdings(
            free.get("USDT", 0.0),
            {symbol: free.get(base_asset(symbol), 0.0) for symbol in self._symbols},
        )

    async def _recover(self, order: Order, market: str) -> tuple[Any, list[Any]]:
        """Find out what happened to an order whose response was lost."""
        try:
            result = await self._signed(
                "GET",
                "/api/v3/order",
                {"symbol": market, "origClientOrderId": order.client_id},
                attempts=4,
            )
            if result["status"] not in {"FILLED", "EXPIRED", "CANCELED", "REJECTED"}:
                raise OrderStateUnknown(f"{order.client_id} is {result['status']}")
            fills = await self._signed(
                "GET",
                "/api/v3/myTrades",
                {"symbol": market, "orderId": result["orderId"]},
                attempts=4,
            )
        except HttpError as error:
            if ORDER_NOT_FOUND in str(error):
                raise OrderRejected(f"{order.client_id} never arrived") from error
            raise OrderStateUnknown(f"{order.client_id}: {error}") from error
        if not fills and float(result["executedQty"]) > 0:
            raise OrderStateUnknown(f"{order.client_id} has no trade records yet")
        return result, fills

    async def _fill(self, order: Order, ts: float, fills: list[Any]) -> Fill:
        base = base_asset(order.symbol)
        quantity = sum(float(f["qty"]) for f in fills)
        gross = sum(float(f["qty"]) * float(f["price"]) for f in fills)
        fee = 0.0
        for item in fills:
            commission, asset = float(item["commission"]), item["commissionAsset"]
            if not commission:
                continue
            if asset == "USDT":
                fee += commission
            elif asset == base and order.side is Side.BUY:
                quantity -= commission
            else:
                fee += commission * await self._price(asset)
        return Fill(order, ts, quantity, gross / quantity, fee, self.name)

    async def _price(self, asset: str) -> float:
        ticker = await request_json(
            self._client,
            "GET",
            f"{self._base_url}/api/v3/ticker/price",
            params={"symbol": f"{asset}USDT"},
            attempts=3,
        )
        return float(ticker["price"])

    async def _round(self, market: str, quantity: float) -> Decimal:
        if market not in self._steps:
            info = await request_json(
                self._client,
                "GET",
                f"{self._base_url}/api/v3/exchangeInfo",
                params={"symbol": market},
                attempts=3,
            )
            filters = {f["filterType"]: f for f in info["symbols"][0]["filters"]}
            self._steps[market] = Decimal(filters["LOT_SIZE"]["stepSize"]).normalize()
        step = self._steps[market]
        return (Decimal(repr(quantity)) / step).to_integral_value(ROUND_DOWN) * step

    async def _signed(
        self, method: str, path: str, params: dict[str, Any], attempts: int = 1
    ) -> Any:
        query = urlencode(
            params | {"timestamp": int(time.time() * 1000), "recvWindow": 10000}
        )
        secret = self._credentials.secret.get_secret_value().encode()
        signature = hmac.new(secret, query.encode(), hashlib.sha256).hexdigest()
        return await request_json(
            self._client,
            method,
            f"{self._base_url}{path}?{query}&signature={signature}",
            headers={"X-MBX-APIKEY": self._credentials.key.get_secret_value()},
            attempts=attempts,
        )
