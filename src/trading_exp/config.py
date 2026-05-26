from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import tomllib


@dataclass(frozen=True)
class IBKRConfig:
    host: str = "127.0.0.1"
    port: int = 7497
    client_id: int = 31
    exchange: str = "SMART"
    currency: str = "USD"


@dataclass(frozen=True)
class WatcherConfig:
    symbols_file: Path = Path("trend_following_trade.txt")
    ma_period: int = 7
    tolerance_pct: float = 0.5
    duration: str = "30 D"
    bar_size: str = "1 day"
    what_to_show: str = "TRADES"
    use_rth: bool = True
    format: str = "text"


@dataclass(frozen=True)
class BreakoutWatcherConfig:
    symbols_file: Path = Path("breakout_trade.txt")
    duration: str = "2 D"
    bar_size: str = "15 mins"
    what_to_show: str = "TRADES"
    use_rth: bool = True
    format: str = "text"
    breakout_buffer_pct: float = 0.0
    volume_lookback: int = 20
    volume_multiplier: float = 2.0
    min_volume: int = 1
    require_volume_confirmation: bool = False
    position_budget: float = 10_000.0
    max_loss_pct_of_position: float = 2.0


@dataclass(frozen=True)
class ScheduleConfig:
    loop: bool = True
    interval_minutes: int = 60
    timezone: str = "America/New_York"
    market_open: str = "09:30"
    market_close: str = "16:00"
    run_immediately: bool = True


@dataclass(frozen=True)
class PaperExecutionConfig:
    client_id: int = 34
    outside_rth: bool = False
    interval_minutes: int = 5
    scan_start: str = "09:30"
    scan_end: str = "16:00"
    run_immediately: bool = True
    entry_lifetime_minutes: int = 120
    state_file: Path = Path("output/paper_trade_state.json")


@dataclass(frozen=True)
class AppConfig:
    ibkr: IBKRConfig
    watcher: WatcherConfig
    schedule: ScheduleConfig


@dataclass(frozen=True)
class BreakoutAppConfig:
    ibkr: IBKRConfig
    watcher: BreakoutWatcherConfig
    schedule: ScheduleConfig
    execution: PaperExecutionConfig


def load_config(path: Path) -> AppConfig:
    with path.open("rb") as handle:
        raw = tomllib.load(handle)

    watcher = raw.get("watcher", {})
    symbols_file = Path(str(watcher.get("symbols_file", WatcherConfig.symbols_file)))
    if not symbols_file.is_absolute():
        symbols_file = path.parent / symbols_file

    return AppConfig(
        ibkr=_load_ibkr(raw),
        watcher=WatcherConfig(
            symbols_file=symbols_file,
            ma_period=int(watcher.get("ma_period", WatcherConfig.ma_period)),
            tolerance_pct=float(watcher.get("tolerance_pct", WatcherConfig.tolerance_pct)),
            duration=str(watcher.get("duration", WatcherConfig.duration)),
            bar_size=str(watcher.get("bar_size", WatcherConfig.bar_size)),
            what_to_show=str(watcher.get("what_to_show", WatcherConfig.what_to_show)),
            use_rth=bool(watcher.get("use_rth", WatcherConfig.use_rth)),
            format=str(watcher.get("format", WatcherConfig.format)),
        ),
        schedule=_load_schedule(raw),
    )


def load_breakout_config(path: Path) -> BreakoutAppConfig:
    with path.open("rb") as handle:
        raw = tomllib.load(handle)

    watcher = raw.get("watcher", {})
    symbols_file = Path(str(watcher.get("symbols_file", BreakoutWatcherConfig.symbols_file)))
    if not symbols_file.is_absolute():
        symbols_file = path.parent / symbols_file

    return BreakoutAppConfig(
        ibkr=_load_ibkr(raw),
        watcher=BreakoutWatcherConfig(
            symbols_file=symbols_file,
            duration=str(watcher.get("duration", BreakoutWatcherConfig.duration)),
            bar_size=str(watcher.get("bar_size", BreakoutWatcherConfig.bar_size)),
            what_to_show=str(watcher.get("what_to_show", BreakoutWatcherConfig.what_to_show)),
            use_rth=bool(watcher.get("use_rth", BreakoutWatcherConfig.use_rth)),
            format=str(watcher.get("format", BreakoutWatcherConfig.format)),
            breakout_buffer_pct=float(
                watcher.get("breakout_buffer_pct", BreakoutWatcherConfig.breakout_buffer_pct)
            ),
            volume_lookback=int(watcher.get("volume_lookback", BreakoutWatcherConfig.volume_lookback)),
            volume_multiplier=float(
                watcher.get("volume_multiplier", BreakoutWatcherConfig.volume_multiplier)
            ),
            min_volume=int(watcher.get("min_volume", BreakoutWatcherConfig.min_volume)),
            require_volume_confirmation=bool(
                watcher.get(
                    "require_volume_confirmation",
                    BreakoutWatcherConfig.require_volume_confirmation,
                )
            ),
            position_budget=float(
                watcher.get("position_budget", BreakoutWatcherConfig.position_budget)
            ),
            max_loss_pct_of_position=float(
                watcher.get(
                    "max_loss_pct_of_position",
                    BreakoutWatcherConfig.max_loss_pct_of_position,
                )
            ),
        ),
        schedule=_load_schedule(raw),
        execution=_load_paper_execution(raw),
    )


def load_symbols(path: Path) -> list[str]:
    symbols: list[str] = []
    seen: set[str] = set()

    for line in path.read_text(encoding="utf-8").splitlines():
        symbol = line.split("#", 1)[0].strip().upper()
        if not symbol or symbol in seen:
            continue
        symbols.append(symbol)
        seen.add(symbol)

    return symbols


def _load_ibkr(raw: dict) -> IBKRConfig:
    ibkr = raw.get("ibkr", {})
    return IBKRConfig(
        host=str(ibkr.get("host", IBKRConfig.host)),
        port=int(ibkr.get("port", IBKRConfig.port)),
        client_id=int(ibkr.get("client_id", IBKRConfig.client_id)),
        exchange=str(ibkr.get("exchange", IBKRConfig.exchange)),
        currency=str(ibkr.get("currency", IBKRConfig.currency)),
    )


def _load_schedule(raw: dict) -> ScheduleConfig:
    schedule = raw.get("schedule", {})
    return ScheduleConfig(
        loop=bool(schedule.get("loop", ScheduleConfig.loop)),
        interval_minutes=int(schedule.get("interval_minutes", ScheduleConfig.interval_minutes)),
        timezone=str(schedule.get("timezone", ScheduleConfig.timezone)),
        market_open=str(schedule.get("market_open", ScheduleConfig.market_open)),
        market_close=str(schedule.get("market_close", ScheduleConfig.market_close)),
        run_immediately=bool(schedule.get("run_immediately", ScheduleConfig.run_immediately)),
    )


def _load_paper_execution(raw: dict) -> PaperExecutionConfig:
    execution = raw.get("execution", {})
    return PaperExecutionConfig(
        client_id=int(execution.get("client_id", PaperExecutionConfig.client_id)),
        outside_rth=bool(execution.get("outside_rth", PaperExecutionConfig.outside_rth)),
        interval_minutes=int(
            execution.get("interval_minutes", PaperExecutionConfig.interval_minutes)
        ),
        scan_start=str(execution.get("scan_start", PaperExecutionConfig.scan_start)),
        scan_end=str(execution.get("scan_end", PaperExecutionConfig.scan_end)),
        run_immediately=bool(
            execution.get("run_immediately", PaperExecutionConfig.run_immediately)
        ),
        entry_lifetime_minutes=int(
            execution.get(
                "entry_lifetime_minutes",
                PaperExecutionConfig.entry_lifetime_minutes,
            )
        ),
        state_file=Path(str(execution.get("state_file", PaperExecutionConfig.state_file))),
    )
