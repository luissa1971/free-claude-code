"""Small JSON client shared by feeds and brokers."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

import httpx

RETRY_STATUS = {429, 500, 502, 503, 504}


class HttpError(Exception):
    """A failed request. ``status`` is None when no response arrived."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


async def request_json(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    params: Mapping[str, str | int] | None = None,
    headers: Mapping[str, str] | None = None,
    body: Mapping[str, str] | None = None,
    attempts: int = 1,
    backoff: float = 0.5,
) -> Any:
    """Send a request; only idempotent calls may pass ``attempts`` above one.

    Errors carry the host and path but never the query, which may be signed.
    """
    target = httpx.URL(url)
    where = f"{method} {target.host}{target.path}"
    for attempt in range(1, attempts + 1):
        try:
            response = await client.request(
                method, url, params=params, headers=headers, json=body
            )
        except httpx.HTTPError as error:
            failure = HttpError(f"{where}: {type(error).__name__}")
        else:
            if response.is_success:
                try:
                    return response.json() if response.content else None
                except ValueError:
                    raise HttpError(f"{where}: invalid JSON") from None
            failure = HttpError(
                f"{where}: HTTP {response.status_code} {response.text[:200]}",
                response.status_code,
            )
            if response.status_code not in RETRY_STATUS:
                raise failure
        if attempt == attempts:
            raise failure
        await asyncio.sleep(backoff * 2 ** (attempt - 1))
    raise ValueError("attempts must be at least 1")
