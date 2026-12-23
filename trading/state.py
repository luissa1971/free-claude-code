"""Crash-safe persistence of the portfolio and risk state."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from pydantic import TypeAdapter

from trading.portfolio import Portfolio
from trading.risk import RiskState


@dataclass(slots=True)
class SavedState:
    portfolio: Portfolio
    risk: RiskState


_ADAPTER = TypeAdapter(SavedState)


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with temporary.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(path)


def save_state(path: Path, portfolio: Portfolio, risk: RiskState) -> None:
    write_atomic(path, _ADAPTER.dump_json(SavedState(portfolio, risk), indent=1))


def load_state(path: Path) -> SavedState | None:
    """Load the last state, freezing it if an order was in flight."""
    if not path.exists():
        return None
    state = _ADAPTER.validate_json(path.read_bytes())
    if state.risk.in_flight:
        state.risk.frozen = True
        state.risk.halt_reason = f"stopped during an order: {state.risk.in_flight}"
    return state
