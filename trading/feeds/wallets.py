"""On-chain flows of the watched Bitcoin wallets, from an Esplora explorer."""

from __future__ import annotations

from typing import Any

import httpx

from trading.config import WalletConfig
from trading.http import request_json
from trading.models import MarketUpdate, WalletTransfer

EXPLORER_URL = "https://blockstream.info/api"
REFRESH_SECONDS = 300
SATOSHI = 1e8


class WalletFeed:
    name = "wallets"

    def __init__(self, client: httpx.AsyncClient, wallets: list[WalletConfig]) -> None:
        self._client = client
        self._wallets = wallets
        self._next_refresh = 0.0

    async def poll(self, now: float) -> MarketUpdate:
        if now < self._next_refresh:
            return MarketUpdate()
        transfers = []
        for wallet in self._wallets:
            transactions = await request_json(
                self._client,
                "GET",
                f"{EXPLORER_URL}/address/{wallet.address}/txs",
                attempts=3,
            )
            transfers += [
                WalletTransfer(
                    wallet.asset,
                    float(tx["status"].get("block_time") or now),
                    net_amount(tx, wallet.address),
                    wallet.label,
                    wallet.is_exchange,
                    tx["txid"],
                )
                for tx in transactions
            ]
        self._next_refresh = now + REFRESH_SECONDS
        return MarketUpdate(transfers=transfers)


def net_amount(tx: Any, address: str) -> float:
    """Coins the address gained (or lost, if negative) in a transaction."""
    received = tx["vout"]
    spent = [vin["prevout"] for vin in tx["vin"] if vin.get("prevout")]

    def total(outputs: list[Any]) -> int:
        return sum(
            o["value"] for o in outputs if o.get("scriptpubkey_address") == address
        )

    return (total(received) - total(spent)) / SATOSHI
