from __future__ import annotations

import argparse
from datetime import time
from pathlib import Path

from trading_exp.trade_analysis import (
    bars_path,
    case_events,
    entry_diagnostics,
    extract_events_for_analysis,
    fetch_case_bars,
    load_trade_analysis_config,
    read_bars_csv,
    write_diagnostics,
    position_sequence,
    write_sequence,
)
from trading_exp.trade_plot import render_trade_chart


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Analyze explicit WeChat trade hints against IBKR bars.")
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("config/trade_hint_analysis.toml"),
        help="Trade-analysis TOML configuration.",
    )
    parser.add_argument(
        "command",
        choices=["extract", "fetch", "plot", "run"],
        nargs="?",
        default="run",
        help="extract messages, fetch IBKR bars, plot saved bars, or perform all steps.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = load_trade_analysis_config(args.config)
    events = extract_events_for_analysis(config)
    unavailable_cases: set[str] = set()
    has_missing_bars = False
    print(f"Extracted {len(events)} explicit trade events.")

    if args.command in {"fetch", "run"}:
        unavailable_cases = set(fetch_case_bars(config, config.cases))
        has_missing_bars = bool(unavailable_cases)
        if unavailable_cases:
            print(
                "No IBKR historical bars for "
                + ", ".join(sorted(unavailable_cases))
                + "; sequences and no-bar diagnostics will still be recorded."
            )
        print(f"Saved bars for {len(config.cases) - len(unavailable_cases)} of {len(config.cases)} analysis cases.")

    if args.command in {"plot", "run"}:
        market_open = _parse_time(config.analysis.chart_market_open)
        market_close = _parse_time(config.analysis.chart_market_close)
        for case in config.cases:
            selected_events = case_events(events, case)
            sequence = position_sequence(selected_events)
            path = bars_path(config, case)
            if case.id in unavailable_cases or not path.exists():
                has_missing_bars = True
                write_diagnostics(
                    entry_diagnostics([], selected_events, config.analysis),
                    config.analysis.output_dir / "diagnostics" / f"{case.id}.json",
                )
                write_sequence(
                    sequence,
                    config.analysis.output_dir / "sequences" / f"{case.id}.json",
                )
                print(f"Skipped charts for {case.id}: no IBKR historical bars.")
                continue
            bars = read_bars_csv(path)
            diagnostics = entry_diagnostics(bars, selected_events, config.analysis)
            write_diagnostics(
                diagnostics,
                config.analysis.output_dir / "diagnostics" / f"{case.id}.json",
            )
            write_sequence(
                sequence,
                config.analysis.output_dir / "sequences" / f"{case.id}.json",
            )
            assumed_prices = {
                event.event_id: event.analysis_price
                for event in sequence
                if event.reported_price is None and event.analysis_price is not None
            }
            chart_symbol = (
                case.symbol
                if not case.market_symbol or case.market_symbol == case.symbol
                else f"{case.symbol} (IBKR {case.market_symbol})"
            )
            render_trade_chart(
                bars,
                selected_events,
                case.trading_date,
                chart_symbol,
                config.analysis.output_dir / "charts" / f"{case.id}.png",
                market_open,
                market_close,
                assumed_prices=assumed_prices,
            )
            render_trade_chart(
                bars,
                selected_events,
                case.trading_date,
                chart_symbol,
                config.analysis.output_dir / "charts" / f"{case.id}_context.png",
                market_open,
                market_close,
                prior_sessions=config.analysis.context_sessions,
                assumed_prices=assumed_prices,
            )
            print(f"Rendered {case.id} with {len(selected_events)} explicit trade events.")

    return 1 if has_missing_bars else 0


def _parse_time(value: str) -> time:
    hour, minute = value.split(":", 1)
    return time(int(hour), int(minute))


if __name__ == "__main__":
    raise SystemExit(main())
