from __future__ import annotations

import argparse
from datetime import timedelta
from pathlib import Path
import time

from trading_exp.alerts import format_check
from trading_exp.breakout import check_15m_breakout, format_breakout_alert
from trading_exp.config import load_breakout_config, load_symbols
from trading_exp.ibkr import IBKRBarClient
from trading_exp.scheduler import MarketSchedule


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="breakout-watch",
        description="Watch for 15-minute candle breakouts.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("config/breakout_15m_watcher.toml"),
        help="Path to TOML config.",
    )
    parser.add_argument(
        "--symbols",
        type=Path,
        default=None,
        help="Override the symbol file configured in TOML.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run one scan and exit, ignoring the config loop setting.",
    )
    parser.add_argument(
        "--show-ok",
        action="store_true",
        help="Print non-alert symbol checks too.",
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

    loop = config.schedule.loop and not args.once
    schedule = MarketSchedule.from_config(config.schedule)
    alerted: set[tuple[str, str]] = set()

    if not loop:
        return run_scan(config, symbols, args.show_ok, alerted)

    if config.schedule.run_immediately and schedule.is_market_time():
        run_scan(config, symbols, args.show_ok, alerted)
    elif config.schedule.run_immediately:
        print(
            "Market is closed; waiting for market hours "
            f"({config.schedule.timezone})."
        )

    while True:
        wait_seconds = schedule.seconds_until_next_scan()
        wake_at = schedule.now() + timedelta(seconds=wait_seconds)
        print(f"Next breakout scan around {wake_at.strftime('%Y-%m-%d %H:%M:%S %Z')}.")

        time.sleep(wait_seconds)
        if schedule.is_market_time():
            run_scan(config, symbols, args.show_ok, alerted)


def run_scan(config, symbols: list[str], show_ok: bool, alerted: set[tuple[str, str]]) -> int:
    errors = 0
    print(f"Scanning {len(symbols)} symbols for 15-minute breakouts...")
    with IBKRBarClient(config.ibkr, config.watcher) as client:
        for symbol in symbols:
            try:
                bars = client.fetch(symbol)
                check = check_15m_breakout(
                    bars,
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
                check = type(
                    "ErroredCheck",
                    (),
                    {
                        "symbol": symbol,
                        "ok": False,
                        "alert": None,
                        "message": f"{exc.__class__.__name__}: {exc}",
                    },
                )()

            if check.alert is not None:
                alert_key = (check.alert.symbol, check.alert.timestamp)
                if alert_key not in alerted:
                    print(format_breakout_alert(check.alert, config.watcher.format))
                    alerted.add(alert_key)
            elif not check.ok:
                print(format_check(check))
                errors += 1
            elif show_ok:
                print(format_check(check))

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
