"""Command line entry point: backtest, demo, run, validate and reset."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import signal
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv
from loguru import logger

from trading.backtest import BacktestResult, paper_execution, run_backtest
from trading.config import TradingConfig, load_config
from trading.dashboard import HOST, DashboardServer
from trading.engine import Engine
from trading.feeds.alpaca import AlpacaFeed
from trading.feeds.base import HistoryFeed
from trading.feeds.binance import BinanceFeed
from trading.feeds.synthetic import synthetic_bars
from trading.http import HttpError
from trading.live import (
    SetupError,
    alpaca_data_credentials,
    build_execution,
    build_feeds,
    check_accounts,
    run_loop,
)
from trading.models import Bar, Environment
from trading.replay import replay
from trading.risk import RiskManager
from trading.state import load_state, save_state
from trading.validation import (
    ValidationReport,
    require_validation,
    run_iteration,
    save_report,
)

DAY = 86400
STATE_DIR = Path.home() / ".fcc-trading"
Snapshot = Callable[[], dict[str, Any]]


async def market_history(
    config: TradingConfig, days: float, client: httpx.AsyncClient
) -> list[Bar]:
    feeds: list[HistoryFeed] = []
    if config.symbols.crypto:
        feeds.append(BinanceFeed(client, config))
    if config.symbols.equity:
        credentials = alpaca_data_credentials()
        if credentials is None:
            raise SetupError(
                "equity history needs ALPACA_PAPER_API_KEY and ALPACA_PAPER_API_SECRET"
            )
        feeds.append(AlpacaFeed(client, config, credentials))
    end = time.time()
    batches = await asyncio.gather(*(f.history(end - days * DAY, end) for f in feeds))
    return [bar for batch in batches for bar in batch]


async def backtest(args: argparse.Namespace, config: TradingConfig) -> None:
    if args.synthetic:
        end = time.time()
        bars = synthetic_bars(config, end - args.days * DAY, end, args.seed)
    else:
        async with httpx.AsyncClient(timeout=20) as client:
            bars = await market_history(config, args.days, client)
    print_result(await run_backtest(config, bars, synthetic=args.synthetic))


async def demo(args: argparse.Namespace, config: TradingConfig) -> None:
    """Show the whole system on synthetic prices, one bar per ``delay``."""
    engine = Engine(config, paper_execution(config))
    end = time.time()
    bars = synthetic_bars(config, end - args.days * DAY, end, args.seed)

    async def loop(stop: asyncio.Event) -> None:
        for now, update in replay(config, bars):
            if stop.is_set():
                return
            await engine.step(update, now)
            await asyncio.sleep(args.delay)
        logger.info("replay finished; press Ctrl+C to close the dashboard")
        await stop.wait()

    def snapshot() -> dict[str, Any]:
        feeds = {"synthetic": {"last_success": engine.now, "error": None}}
        return engine.snapshot() | {"environment": "demo", "feeds": feeds}

    await serve(loop, snapshot, args.port)


async def run(args: argparse.Namespace, config: TradingConfig) -> None:
    environment = Environment(args.env)
    if environment is Environment.LIVE:
        if not args.confirm_live:
            raise SetupError("live trading uses real money: add --confirm-live")
        require_validation(report_path(args), config)
    state_file = state_path(args)
    async with httpx.AsyncClient(timeout=20) as client:
        hub = build_feeds(config, environment, client)
        saved = load_state(state_file)
        engine = Engine(
            config,
            build_execution(config, environment, client),
            saved.portfolio if saved else None,
            saved.risk if saved else None,
            persist=lambda portfolio, risk: save_state(state_file, portfolio, risk),
        )
        await check_accounts(engine)

        def snapshot() -> dict[str, Any]:
            feeds = {name: asdict(status) for name, status in hub.status.items()}
            return engine.snapshot() | {"environment": environment, "feeds": feeds}

        await serve(
            lambda stop: run_loop(engine, hub, stop, args.iterations),
            snapshot,
            args.port,
        )


async def validate(args: argparse.Namespace, config: TradingConfig) -> None:
    count = max(args.iterations, config.validation.min_iterations)
    async with httpx.AsyncClient(timeout=20) as client:
        execution = build_execution(config, Environment.TESTNET, client)
        bars = await market_history(config, args.days, client)
        result = await run_backtest(config, bars, synthetic=False)
        print_result(result)
        hub = build_feeds(config, Environment.TESTNET, client)
        engine = Engine(config, execution)
        iterations = []
        for index in range(1, count + 1):
            iteration = await run_iteration(engine, hub, time.time())
            iterations.append(iteration)
            outcome = "; ".join(iteration.errors) or "ok"
            print(f"testnet iteration {index}/{count}: {outcome}")
    report = ValidationReport(
        config_fingerprint=config.fingerprint(),
        created_ts=time.time(),
        backtest=result,
        iterations=iterations,
    )
    save_report(report_path(args), report)
    print(f"report: {report_path(args)}")
    if failures := report.failures(config, time.time()):
        raise SetupError("validation failed:\n- " + "\n- ".join(failures))
    print("validation passed; live trading is unlocked for this configuration")


async def reset(args: argparse.Namespace, config: TradingConfig) -> None:
    saved = load_state(state_path(args))
    if saved is None:
        raise SetupError(f"no saved state for {args.env}")
    print(f"clearing halt: {saved.risk.halt_reason}")
    RiskManager(config, saved.risk).reset(saved.portfolio.equity)
    save_state(state_path(args), saved.portfolio, saved.risk)


async def serve(
    loop: Callable[[asyncio.Event], Awaitable[None]], snapshot: Snapshot, port: int
) -> None:
    """Run the trading loop beside the dashboard until it ends or Ctrl+C."""
    stop = asyncio.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):  # Windows
            asyncio.get_running_loop().add_signal_handler(name, stop.set)
    server = DashboardServer(snapshot, port) if port else None
    web = asyncio.create_task(server.serve()) if server else None
    if server:
        print(f"dashboard: http://{HOST}:{port}")
    try:
        await loop(stop)
    finally:
        if server and web:
            server.should_exit = True
            await web


def state_path(args: argparse.Namespace) -> Path:
    return args.state_dir / f"{args.env}.json"


def report_path(args: argparse.Namespace) -> Path:
    return args.state_dir / "validation.json"


def print_result(result: BacktestResult) -> None:
    source = "SYNTHETIC prices, not evidence" if result.synthetic else "market history"
    factor = "n/a" if result.profit_factor is None else f"{result.profit_factor:.2f}"
    print(
        f"backtest on {source}: {result.days:.0f} days, {len(result.symbols)} symbols\n"
        f"  final equity   ${result.final_equity:,.2f}\n"
        f"  return         {result.total_return:+.2%}\n"
        f"  buy and hold   {result.benchmark_return:+.2%}\n"
        f"  Sharpe         {result.sharpe:.2f}\n"
        f"  max drawdown   {result.max_drawdown:.2%}\n"
        f"  closed trades  {result.trades} ({result.win_rate:.0%} won)\n"
        f"  profit factor  {factor}\n"
        f"  fees           ${result.fees:,.2f}\n"
        f"  halted         {result.halt_reason or 'no'}"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fcc-trade", description=__doc__)
    parser.add_argument("--config", type=Path, help="TOML file (default: built in)")
    parser.add_argument("--state-dir", type=Path, default=STATE_DIR)
    parser.add_argument("--verbose", action="store_true")
    commands = parser.add_subparsers(required=True)

    command = commands.add_parser("backtest", help="replay history")
    command.add_argument("--days", type=float, default=180)
    command.add_argument("--synthetic", action="store_true")
    command.add_argument("--seed", type=int, default=1)
    command.set_defaults(handler=backtest)

    command = commands.add_parser("demo", help="offline demo with the dashboard")
    command.add_argument("--days", type=float, default=60)
    command.add_argument("--seed", type=int, default=1)
    command.add_argument("--delay", type=float, default=0.05)
    command.add_argument("--port", type=int, default=8090)
    command.set_defaults(handler=demo)

    command = commands.add_parser("run", help="trade on market data")
    command.add_argument("--env", choices=list(Environment), default=Environment.PAPER)
    command.add_argument("--iterations", type=int, help="stop after this many steps")
    command.add_argument("--port", type=int, default=8090, help="0 disables it")
    command.add_argument("--confirm-live", action="store_true")
    command.set_defaults(handler=run)

    command = commands.add_parser("validate", help="backtest plus testnet round trips")
    command.add_argument("--days", type=float, default=180)
    command.add_argument("--iterations", type=int, default=10)
    command.set_defaults(handler=validate)

    command = commands.add_parser("reset", help="clear a halt after reviewing it")
    command.add_argument("--env", choices=list(Environment), required=True)
    command.set_defaults(handler=reset)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    logger.remove()
    logger.add(sys.stderr, level="INFO" if args.verbose else "WARNING")
    load_dotenv()
    try:
        config = load_config(args.config)
        asyncio.run(args.handler(args, config))
    except (SetupError, HttpError, OSError, ValueError) as error:
        sys.exit(f"error: {error}")
    except KeyboardInterrupt:
        sys.exit(130)
