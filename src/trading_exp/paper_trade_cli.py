from __future__ import annotations

import argparse
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
import time
from zoneinfo import ZoneInfo

from trading_exp.breakout import (
    BreakoutAlert,
    V1PositionPlan,
    build_v1_position_plan,
    check_15m_breakout,
)
from trading_exp.config import ScheduleConfig, load_breakout_config, load_symbols
from trading_exp.ibkr import IBKRBarClient
from trading_exp.paper_trade import IBKRPaperV1Trader, SubmittedPaperPlan, format_order_preview
from trading_exp.paper_trade_state import PersistedPlan, load_state, save_state
from trading_exp.scheduler import MarketSchedule


@dataclass(frozen=True)
class ActivePaperPlan:
    submitted: SubmittedPaperPlan
    plan: V1PositionPlan
    entry_expires_at: datetime | None = None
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
                active = _reattach_persisted(trader, config.execution.state_file)
                run_continuous_scanner(
                    config,
                    symbols_path,
                    symbols,
                    args,
                    trader,
                    active=active,
                    state_path=config.execution.state_file,
                )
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
    active: dict[str, ActivePaperPlan] | None = None,
    state_path: Path | None = None,
) -> None:
    schedule = _paper_scan_schedule(config)
    announced: set[tuple[str, str]] = set()
    active = active if active is not None else {}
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
            changed = False
            for symbol, tracked in list(active.items()):
                if not tracked.target_resolution_reported:
                    resolution = trader.poll_target_resolution(tracked.submitted, tracked.plan)
                    if resolution is not None:
                        print(f"{symbol}: {resolution}")
                        tracked = replace(tracked, target_resolution_reported=True)
                        active[symbol] = tracked
                        changed = True
                if _is_terminal(tracked.submitted):
                    print(f"{symbol}: paper plan complete; dropping from tracker.")
                    del active[symbol]
                    changed = True
            if changed:
                _persist_active(active, state_path)

        if now >= next_scan_at:
            if schedule.is_market_time(now):
                active = run_scan_cycle(
                    config, symbols_path, symbols, args, announced, trader, active, state_path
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
    state_path: Path | None = None,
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

    market_tz = ZoneInfo(config.schedule.timezone)
    lifetime = timedelta(minutes=config.execution.entry_lifetime_minutes)
    for symbol, alert, plan in new_candidates:
        announced.add((symbol, alert.timestamp))
        expires_at = _entry_expiry(alert.timestamp, market_tz, lifetime)
        print(f"Detected {symbol} from 15-minute bar {alert.timestamp}.")
        print(format_order_preview(symbol, plan, expires_at))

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
        f"Submitting detected candidate {symbol} to paper account. Entry waits for a "
        f"pullback to {plan.entry_price:.2f}; if no pullback occurs before the entry "
        "expires, the order is cancelled and the trade is skipped."
    )
    entry_expires_at = _entry_expiry(alert.timestamp, market_tz, lifetime)
    try:
        submitted = trader.submit(
            symbol,
            plan,
            config.watcher.position_budget,
            entry_expires_at,
        )
        print(
            f"Submitted {submitted.reference}; entry LMT valid until "
            f"{entry_expires_at.strftime('%Y-%m-%d %H:%M %Z')}; monitoring target-one "
            "handling while configured market scans continue."
        )
    except Exception as exc:
        print(f"Paper submission failed: {exc.__class__.__name__}: {exc}")
        return active
    active[symbol] = ActivePaperPlan(submitted, plan, entry_expires_at=entry_expires_at)
    _persist_active(active, state_path)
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


def _entry_expiry(alert_timestamp: str, market_tz: ZoneInfo, lifetime: timedelta) -> datetime:
    return datetime.fromisoformat(alert_timestamp).replace(tzinfo=market_tz) + lifetime


def _is_terminal(submitted: SubmittedPaperPlan) -> bool:
    trades = [
        submitted.target_profit_trade,
        submitted.target_stop_trade,
        submitted.runner_stop_trade,
    ]
    return all(trade is None or trade.isDone() for trade in trades)


def _persist_active(active: dict[str, ActivePaperPlan], state_path: Path | None) -> None:
    if state_path is None:
        return
    persisted = [
        PersistedPlan(
            symbol=tracked.submitted.symbol,
            reference=tracked.submitted.reference,
            entry_expires_at=tracked.entry_expires_at.isoformat()
            if tracked.entry_expires_at is not None
            else "",
            target_resolution_reported=tracked.target_resolution_reported,
            plan=tracked.plan,
        )
        for tracked in active.values()
    ]
    save_state(state_path, persisted)


def _reattach_persisted(
    trader: IBKRPaperV1Trader,
    state_path: Path | None,
) -> dict[str, ActivePaperPlan]:
    if state_path is None or not state_path.exists():
        return {}
    try:
        persisted_plans = load_state(state_path)
    except (ValueError, KeyError, OSError) as exc:
        print(
            f"Could not load paper trade state from {state_path}: "
            f"{exc.__class__.__name__}: {exc}"
        )
        return {}

    active: dict[str, ActivePaperPlan] = {}
    dropped = False
    for persisted in persisted_plans:
        submitted = trader.reattach(persisted.reference, persisted.symbol)
        if submitted is None:
            print(
                f"{persisted.symbol}: previously submitted {persisted.reference} has no "
                "live orders; dropping from tracker."
            )
            dropped = True
            continue
        entry_expires_at = (
            datetime.fromisoformat(persisted.entry_expires_at)
            if persisted.entry_expires_at
            else None
        )
        active[persisted.symbol] = ActivePaperPlan(
            submitted=submitted,
            plan=persisted.plan,
            entry_expires_at=entry_expires_at,
            target_resolution_reported=persisted.target_resolution_reported,
        )
        print(
            f"{persisted.symbol}: reattached existing paper plan {persisted.reference} "
            f"(target_resolved={persisted.target_resolution_reported})."
        )
    if dropped:
        _persist_active(active, state_path)
    return active


if __name__ == "__main__":
    raise SystemExit(main())
