"""US equity market orders through Alpaca, paper or live."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from trading.brokers.base import Holdings, OrderRejected, OrderStateUnknown
from trading.config import Credentials
from trading.http import HttpError, request_json
from trading.models import Fill, Order, SymbolView

PAPER_URL = "https://paper-api.alpaca.markets"
LIVE_URL = "https://api.alpaca.markets"
FINAL = {"filled", "canceled", "expired", "rejected", "done_for_day"}


class AlpacaBroker:
    name = "alpaca"

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        credentials: Credentials,
        *,
        poll_delay: float = 0.5,
    ) -> None:
        self._client = client
        self._base_url = base_url
        self._headers = credentials.alpaca_headers()
        self._poll_delay = poll_delay

    async def submit(self, order: Order, view: SymbolView, now: float) -> Fill:
        try:
            clock = await self._call("GET", "/v2/clock", attempts=3)
        except HttpError as error:
            raise OrderRejected(str(error)) from error
        if not clock["is_open"]:
            raise OrderRejected("the US equity market is closed")
        quantity = int(order.quantity * 1e6) / 1e6
        if quantity <= 0:
            raise OrderRejected(f"{order.symbol} quantity is too small")
        try:
            placed = await self._call(
                "POST",
                "/v2/orders",
                body={
                    "symbol": order.symbol,
                    "qty": f"{quantity:.6f}",
                    "side": order.side.value,
                    "type": "market",
                    "time_in_force": "day",
                    "client_order_id": order.client_id,
                },
            )
        except HttpError as error:
            if error.status is not None and 400 <= error.status < 500:
                raise OrderRejected(str(error)) from error
            placed = await self._recover(order)
        result = await self._settle(order, placed)
        filled = float(result["filled_qty"] or 0)
        if not filled:
            raise OrderRejected(f"{order.symbol} order {result['status']}, no fill")
        price = float(result["filled_avg_price"])
        return Fill(order, now, filled, price, 0.0, self.name)

    async def holdings(self) -> Holdings:
        account = await self._call("GET", "/v2/account", attempts=3)
        positions = await self._call("GET", "/v2/positions", attempts=3)
        return Holdings(
            float(account["cash"]), {p["symbol"]: float(p["qty"]) for p in positions}
        )

    async def _recover(self, order: Order) -> Any:
        try:
            return await self._call(
                "GET",
                "/v2/orders:by_client_order_id",
                params={"client_order_id": order.client_id},
                attempts=4,
            )
        except HttpError as error:
            if error.status == 404:
                raise OrderRejected(f"{order.client_id} never arrived") from error
            raise OrderStateUnknown(f"{order.client_id}: {error}") from error

    async def _settle(self, order: Order, placed: Any) -> Any:
        """Wait for the order to finish, cancelling whatever stays open."""
        path = f"/v2/orders/{placed['id']}"
        try:
            for attempt in range(20):
                if placed["status"] in FINAL:
                    return placed
                if attempt == 10:
                    await self._cancel(path)
                await asyncio.sleep(self._poll_delay)
                placed = await self._call("GET", path, attempts=4)
        except HttpError as error:
            raise OrderStateUnknown(f"{order.client_id}: {error}") from error
        raise OrderStateUnknown(f"{order.client_id} is still {placed['status']}")

    async def _cancel(self, path: str) -> None:
        try:
            await self._call("DELETE", path)
        except HttpError as error:
            if error.status != 422:  # 422: it finished before the cancel arrived
                raise

    async def _call(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str | int] | None = None,
        body: dict[str, str] | None = None,
        attempts: int = 1,
    ) -> Any:
        return await request_json(
            self._client,
            method,
            self._base_url + path,
            params=params,
            headers=self._headers,
            body=body,
            attempts=attempts,
        )
