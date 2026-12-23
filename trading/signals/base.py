"""Contract every signal module implements, and the maths they share."""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from itertools import pairwise
from typing import Protocol

from trading.models import Bar, Signal, SymbolView


class SignalModule(Protocol):
    @property
    def name(self) -> str: ...

    def evaluate(self, views: Mapping[str, SymbolView], now: float) -> list[Signal]: ...


def log_returns(bars: Sequence[Bar]) -> list[float]:
    return [
        math.log(current.close / previous.close) for previous, current in pairwise(bars)
    ]


def zscore(value: float, sample: Sequence[float]) -> float:
    """Standard score of ``value``; zero when the sample has no spread."""
    if len(sample) < 2:
        return 0.0
    spread = statistics.stdev(sample)
    return (value - statistics.fmean(sample)) / spread if spread > 1e-12 else 0.0
