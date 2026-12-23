"""Typed configuration loaded from TOML."""

from __future__ import annotations

import hashlib
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from trading.models import AssetClass

DEFAULT_CONFIG = Path(__file__).with_name("default.toml")
INTERVAL_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "1d": 86400}

Fraction = Annotated[float, Field(gt=0, le=1)]
Positive = Annotated[float, Field(gt=0)]
NonNegative = Annotated[float, Field(ge=0)]
Window = Annotated[int, Field(ge=2)]


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SymbolsConfig(Section):
    crypto: list[str] = []
    equity: list[str] = []

    @model_validator(mode="after")
    def _check(self) -> Self:
        symbols = [*self.crypto, *self.equity]
        if not symbols:
            raise ValueError("configure at least one symbol")
        if len(set(symbols)) != len(symbols):
            raise ValueError("symbols must be unique")
        if any(not s.endswith("/USDT") for s in self.crypto):
            raise ValueError("crypto symbols must look like BTC/USDT")
        return self

    def by_class(self) -> dict[str, AssetClass]:
        return dict.fromkeys(self.crypto, AssetClass.CRYPTO) | dict.fromkeys(
            self.equity, AssetClass.EQUITY
        )


class RouterWeights(Section):
    order_flow: NonNegative
    momentum: NonNegative
    volatility: NonNegative
    whales: NonNegative


class RouterConfig(Section):
    entry_threshold: Fraction
    exit_threshold: Annotated[float, Field(ge=-1, lt=0)]
    min_modules: Annotated[int, Field(ge=1, le=4)]
    weights: RouterWeights


class OrderFlowConfig(Section):
    window: Window
    baseline: Window
    unusual_zscore: Positive
    block_notional: Positive


class MomentumConfig(Section):
    fast: Window
    slow: Window
    breakout: Window

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.fast >= self.slow:
            raise ValueError("momentum.fast must be below momentum.slow")
        return self


class VolatilityConfig(Section):
    window: Window
    baseline: Window
    reversal_zscore: Positive


class WalletConfig(Section):
    label: str
    asset: Literal["BTC"]
    address: Annotated[str, Field(pattern=r"^[A-Za-z0-9]{26,90}$")]
    is_exchange: bool


class WhalesConfig(Section):
    min_trade_notional: Positive
    min_transfer_notional: Positive
    wallets: list[WalletConfig] = []


class ArbitrageConfig(Section):
    min_net_edge_bps: NonNegative
    max_notional: Positive
    taker_fee_bps: dict[str, NonNegative]


class RiskConfig(Section):
    risk_per_trade: Fraction
    stop_loss: Fraction
    trailing_stop: Annotated[float, Field(ge=0, lt=1)]
    target_daily_volatility: Positive
    max_position: Fraction
    max_gross_exposure: Fraction
    max_class_exposure: dict[AssetClass, Fraction]
    max_open_positions: Annotated[int, Field(ge=1)]
    max_daily_loss: Fraction
    max_drawdown: Fraction
    cooldown_bars: Annotated[int, Field(ge=0)]
    min_order_notional: Positive


class PaperConfig(Section):
    spread_bps: NonNegative
    slippage_bps: NonNegative
    fee_bps: dict[AssetClass, NonNegative]


class ValidationConfig(Section):
    min_iterations: Annotated[int, Field(ge=10)]
    probe_notional: Positive
    max_age_days: Positive
    min_backtest_days: Positive
    min_trades: Annotated[int, Field(ge=1)]
    min_return: float
    min_sharpe: float
    max_drawdown: Fraction


class TradingConfig(Section):
    starting_capital: Positive
    bar_interval: Literal["1m", "5m", "15m", "1h", "1d"]
    poll_seconds: Positive
    history_bars: Annotated[int, Field(ge=10, le=1000)]
    max_quote_age_seconds: Positive
    flow_window_seconds: Positive
    symbols: SymbolsConfig
    router: RouterConfig
    order_flow: OrderFlowConfig
    momentum: MomentumConfig
    volatility: VolatilityConfig
    whales: WhalesConfig
    arbitrage: ArbitrageConfig
    risk: RiskConfig
    paper: PaperConfig
    validation: ValidationConfig

    @model_validator(mode="after")
    def _check(self) -> Self:
        needed = max(
            self.momentum.slow,
            self.momentum.breakout,
            self.order_flow.window + self.order_flow.baseline,
            self.volatility.window + self.volatility.baseline,
        )
        if self.history_bars <= needed:
            raise ValueError(f"history_bars must exceed {needed} for these windows")
        for asset_class in set(self.symbols.by_class().values()):
            if asset_class not in self.risk.max_class_exposure:
                raise ValueError(f"risk.max_class_exposure lacks {asset_class}")
            if asset_class not in self.paper.fee_bps:
                raise ValueError(f"paper.fee_bps lacks {asset_class}")
        return self

    @property
    def interval_seconds(self) -> int:
        return INTERVAL_SECONDS[self.bar_interval]

    def bars_per_day(self, asset_class: AssetClass) -> float:
        session = 86400 if asset_class is AssetClass.CRYPTO else 23400
        return max(1.0, session / self.interval_seconds)

    def fingerprint(self) -> str:
        """Identify the exact configuration a validation report covers."""
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


def load_config(path: Path | None = None) -> TradingConfig:
    with (path or DEFAULT_CONFIG).open("rb") as handle:
        return TradingConfig.model_validate(tomllib.load(handle))


@dataclass(frozen=True, slots=True)
class Credentials:
    key: SecretStr
    secret: SecretStr

    @classmethod
    def from_env(cls, prefix: str) -> Credentials | None:
        key = os.environ.get(f"{prefix}_API_KEY")
        secret = os.environ.get(f"{prefix}_API_SECRET")
        return cls(SecretStr(key), SecretStr(secret)) if key and secret else None

    def alpaca_headers(self) -> dict[str, str]:
        return {
            "APCA-API-KEY-ID": self.key.get_secret_value(),
            "APCA-API-SECRET-KEY": self.secret.get_secret_value(),
        }
