"""Read-only local dashboard."""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

PAGE = Path(__file__).with_name("dashboard.html")
HOST = "127.0.0.1"


def create_app(snapshot: Callable[[], dict[str, Any]]) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    # Blocks other websites from reading the portfolio through DNS rebinding.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[HOST, "localhost"])

    @app.get("/")
    async def page() -> FileResponse:
        return FileResponse(PAGE)

    @app.get("/api/state")
    async def state() -> dict[str, Any]:
        return snapshot()

    return app


class DashboardServer(uvicorn.Server):
    """A server that leaves signal handling to the trading loop."""

    def __init__(self, snapshot: Callable[[], dict[str, Any]], port: int) -> None:
        super().__init__(
            uvicorn.Config(
                create_app(snapshot), host=HOST, port=port, log_level="warning"
            )
        )

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield
