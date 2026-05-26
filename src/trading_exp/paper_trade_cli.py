from __future__ import annotations

import argparse
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
import time

from trading_exp.breakout import (
    BreakoutAlert,
    V1PositionPlan,
    build_v1_position_plan,
    check_15m_breakout,
)
from trading_exp.config import ScheduleConfig, load_breakout_config, load_symbols
from trading_exp.ibkr import IBKRBarClient
from trading_exp.paper_trade import IBKRPaperV1Trader, SubmittedPaperPlan, format_order_preview
from trading_exp.scheduler import MarketSchedule


@dataclass(frozen=True)
class ActivePaperPlan:
    submitted: SubmittedPaperPlan
    plan: V1PositionPlan
    target_resolution_reported: bool = False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="paper-trade",
        description="Scan a symbol list for V1 breakouts and optionally submit one paper plan.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("config/breakout_15m_watcher.toml"),
        help="Breakout configuration including V1 size and paper execution client ID.",
    )
    parser.add_argument(
        "--symbols",
        type=Path,
        default=None,
        help="Override the configured candidate-symbol list.",
    )
    parser.add_argument(
        "--submit-paper",
        action="store_true",
        help="Submit one detected candidate to configured paper TWS and monitor target-one handling.",
    )
    parser.add_argument(
        "--submit-symbol",
        default=None,
        help="When several candidates qualify, submit only this qualifying symbol with --submit-paper.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = load_breakout_config(args.config)
    symbols_path = args.symbols or config.watcher.symbols_file
    symbols = load_symbols(symbols_path)
    if not symbols:
        print(f"No symbols found in {symbols_path}")
        return 2

    try:
        if args.submit_paper:
            with IBKRPaperV1Trader(config.ibkr, config.execution) as trader:
                run_continuous_scanner(config, symbols_path, symbols, args, trader)
        else:
            run_continuous_scanner(config, symbols_path, symbols, args, None)
    except KeyboardInterrupt:
        print("Paper V1 scanner stopped.")
    except Exception as exc:
        print(f"Paper trading scanner failed: {exc.__class__.__name__}: {exc}")
        return 1
    return 0


def run_continuous_scanner(
    config,
    symbols_path: Path,
    symbols: list[str],
    args,
    trader: IBKRPaperV1Trader | None,
) -> None:
    schedule = _paper_scan_schedule(config)
    announced: set[tuple[str, str]] = set()
    active: dict[str, ActivePaperPlan] = {}
    now = schedule.now()
    if config.execution.run_immediately and schedule.is_market_time(now):
        next_scan_at = now
    else:
        if config.execution.run_immediately:
            print(
                "Paper entry-scan window is closed; waiting for configured scan hours "
                f"({config.schedule.timezone})."
            )
        next_scan_at = now + timedelta(seconds=schedule.seconds_until_next_scan(now))
        _print_next_scan(next_scan_at)

    while True:
        now = schedule.now()
        if trader is not None:
            for symbol, tracked in list(active.items()):
                if tracked.target_resolution_reported:
                    continue
                resolution = trader.poll_target_resolution(tracked.submitted, tracked.plan)
                if resolution is not None:
                    print(f"{symbol}: {resolution}")
                    active[symbol] = replace(tracked, target_resolution_reported=True)

        if now >= next_scan_at:
            if schedule.is_market_time(now):
                active = run_scan_cycle(
                    config, symbols_path, symbols, args, announced, trader, active
                )
            wait_seconds = schedule.seconds_until_next_scan(schedule.now())
            next_scan_at = schedule.now() + timedelta(seconds=wait_seconds)
            _print_next_scan(next_scan_at)

        wait_seconds = max((next_scan_at - schedule.now()).total_seconds(), 1)
        if any(not tracked.target_resolution_reported for tracked in active.values()):
            wait_seconds = min(wait_seconds, 1)
        time.sleep(wait_seconds)


def run_scan_cycle(
    config,
    symbols_path: Path,
    symbols: list[str],
    args,
    announced: set[tuple[str, str]],
    trader: IBKRPaperV1Trader | None = None,
    active: dict[str, ActivePaperPlan] | None = None,
) -> dict[str, ActivePaperPlan]:
    active = active if active is not None else {}
    print(f"Scanning {len(symbols)} candidate symbols from {symbols_path} for V1 breakouts...")
    candidates, failures = scan_candidate_plans(config, symbols)
    for message in failures:
        print(message)
    new_candidates = [
        candidate
        for candidate in candidates
        if (candidate[0], candidate[1].timestamp) not in announced
    ]
    if not new_candidates:
        print("No new V1 breakout candidates detected.")
        return active

    for symbol, alert, plan in new_candidates:
        announced.add((symbol, alert.timestamp))
        print(f"Detected {symbol} from 15-minute bar {alert.timestamp}.")
        print(format_order_preview(symbol, plan))

    if not args.submit_paper:
        print("Dry run only. Add --submit-paper to submit one detected candidate to IBKR paper trading.")
        return active

    if active:
        reference = next(iter(active.values())).submitted.reference
        print(
            f"Active paper plan {reference} is already being managed; "
            "new candidate previews are not submitted without a concurrent-exposure rule."
        )
        return active

    selected = _selected_candidate(new_candidates, args.submit_symbol)
    if selected is None:
        if args.submit_symbol:
            print(f"Cannot submit: {args.submit_symbol.upper()} is not a detected V1 candidate.")
        else:
            print(
                "Cannot submit multiple detected candidates without an exposure rule. "
                "Use --submit-symbol SYMBOL to select one candidate."
            )
        return active
    symbol, _alert, plan = selected
    alert = selected[1]
    signal_date = date.fromisoformat(alert.timestamp[:10])
    session_date = MarketSchedule.from_config(config.schedule).now().date()
    if signal_date != session_date:
        print(
            f"Cannot submit stale detected candidate: {symbol} signal bar date is "
            f"{signal_date.isoformat()}, current configured-market date is "
            f"{session_date.isoformat()}."
        )
        return active
    if trader is None:
        raise RuntimeError("paper submission requires an active paper trader")
    print(
        f"Submitting detected candidate {symbol} to paper account. The breakout has already "
        "been observed; actual fill may differ from the planned trigger price."
    )
    try:
        submitted = trader.submit(symbol, plan, config.watcher.position_budget)
        print(
            f"Submitted {submitted.reference}; monitoring target-one handling while "
            "configured market scans continue."
        )
    except Exception as exc:
        print(f"Paper submission failed: {exc.__class__.__name__}: {exc}")
        return active
    active[symbol] = ActivePaperPlan(submitted, plan)
    return active


def scan_candidate_plans(
    config,
    symbols: list[str],
) -> tuple[list[tuple[str, BreakoutAlert, V1PositionPlan]], list[str]]:
    candidates: list[tuple[str, BreakoutAlert, V1PositionPlan]] = []
    failures: list[str] = []
    try:
        with IBKRBarClient(config.ibkr, config.watcher) as client:
            for symbol in symbols:
                try:
                    check = check_15m_breakout(
                        client.fetch(symbol),
                        breakout_buffer_pct=config.watcher.breakout_buffer_pct,
                        volume_lookback=config.watcher.volume_lookback,
                        volume_multiplier=config.watcher.volume_multiplier,
                        min_volume=config.watcher.min_volume,
                        market_open=config.schedule.market_open,
                        require_volume_confirmation=config.watcher.require_volume_confirmation,
                        position_budget=config.watcher.position_budget,
                        max_loss_pct_of_position=config.watcher.max_loss_pct_of_position,
                    )
                except Exception as exc:
                    failures.append(f"{symbol}: {exc.__class__.__name__}: {exc}")
                    continue
                if not check.ok:
                    failures.append(f"{symbol}: {check.message}")
                elif check.alert is not None:
                    alert = check.alert
                    plan = build_v1_position_plan(
                        alert.entry_price,
                        alert.initial_stop_price,
                        config.watcher.position_budget,
                        config.watcher.max_loss_pct_of_position,
                    )
                    candidates.append((symbol, alert, plan))
    except Exception as exc:
        failures.append(f"IBKR scan failed: {exc.__class__.__name__}: {exc}")
    return candidates, failures


def _selected_candidate(candidates, requested_symbol: str | None):
    if requested_symbol is not None:
        symbol = requested_symbol.upper()
        return next((candidate for candidate in candidates if candidate[0] == symbol), None)
    return candidates[0] if len(candidates) == 1 else None


def _paper_scan_schedule(config) -> MarketSchedule:
    return MarketSchedule.from_config(
        ScheduleConfig(
            loop=True,
            interval_minutes=config.execution.interval_minutes,
            timezone=config.schedule.timezone,
            market_open=config.execution.scan_start,
            market_close=config.execution.scan_end,
            run_immediately=config.execution.run_immediately,
        )
    )


def _print_next_scan(next_scan_at) -> None:
    print(f"Next paper V1 scan around {next_scan_at.strftime('%Y-%m-%d %H:%M:%S %Z')}.")


if __name__ == "__main__":
    raise SystemExit(main())
