from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
import json
from pathlib import Path
import tomllib
from zoneinfo import ZoneInfo

from trading_exp.bars import Bar
from trading_exp.config import IBKRConfig
from trading_exp.ibkr import IBKRBarClient
from trading_exp.trade_messages import TradeEvent, extract_explicit_trade_events, write_events_csv


@dataclass(frozen=True)
class AnalysisDataConfig:
    messages_file: Path
    output_dir: Path
    message_timezone: str
    duration: str
    bar_size: str
    what_to_show: str
    use_rth: bool
    format: str = "text"
    chart_market_open: str = "09:30"
    chart_market_close: str = "16:00"
    context_sessions: int = 1
    volume_lookback: int = 20
    volume_multiplier: float = 2.0


@dataclass(frozen=True)
class AnalysisCase:
    id: str
    symbol: str
    trading_date: date
    market_symbol: str | None = None


@dataclass(frozen=True)
class TradeAnalysisConfig:
    ibkr: IBKRConfig
    analysis: AnalysisDataConfig
    cases: list[AnalysisCase]


@dataclass(frozen=True)
class EntryDiagnostic:
    event_id: int
    event_time: str
    symbol: str
    reported_price: float
    candle_time: str | None
    previous_high: float | None
    above_previous_high: bool | None
    price_above_previous_high_pct: float | None
    final_candle_volume: int | None
    reference_volume: float | None
    volume_reference: str | None
    final_relative_volume: float | None
    final_volume_confirmed: bool | None
    price_comparable_to_bars: bool | None
    price_data_note: str | None


@dataclass(frozen=True)
class PositionSequenceEvent:
    event_id: int
    event_time: str
    symbol: str
    action: str
    action_type: str
    reported_price: float | None
    analysis_price: float | None
    price_basis: str | None
    sequence_id: int | None
    first_entry_price: float | None
    price_vs_first_entry_pct: float | None
    exit_interpretation: str | None
    note: str


def load_trade_analysis_config(path: Path) -> TradeAnalysisConfig:
    with path.open("rb") as handle:
        raw = tomllib.load(handle)
    ibkr = raw.get("ibkr", {})
    analysis = raw["analysis"]

    def relative(value: str) -> Path:
        result = Path(value)
        return result if result.is_absolute() else path.parent / result

    return TradeAnalysisConfig(
        ibkr=IBKRConfig(
            host=str(ibkr.get("host", IBKRConfig.host)),
            port=int(ibkr.get("port", IBKRConfig.port)),
            client_id=int(ibkr.get("client_id", IBKRConfig.client_id)),
            exchange=str(ibkr.get("exchange", IBKRConfig.exchange)),
            currency=str(ibkr.get("currency", IBKRConfig.currency)),
        ),
        analysis=AnalysisDataConfig(
            messages_file=relative(str(analysis["messages_file"])),
            output_dir=relative(str(analysis["output_dir"])),
            message_timezone=str(analysis.get("message_timezone", "America/New_York")),
            duration=str(analysis.get("duration", "2 D")),
            bar_size=str(analysis.get("bar_size", "15 mins")),
            what_to_show=str(analysis.get("what_to_show", "TRADES")),
            use_rth=bool(analysis.get("use_rth", False)),
            chart_market_open=str(analysis.get("chart_market_open", "09:30")),
            chart_market_close=str(analysis.get("chart_market_close", "16:00")),
            context_sessions=int(analysis.get("context_sessions", 1)),
            volume_lookback=int(analysis.get("volume_lookback", 20)),
            volume_multiplier=float(analysis.get("volume_multiplier", 2.0)),
        ),
        cases=[
            AnalysisCase(
                id=str(case["id"]),
                symbol=str(case["symbol"]).upper(),
                trading_date=date.fromisoformat(case["trading_date"]),
                market_symbol=str(case.get("market_symbol", case["symbol"])).upper(),
            )
            for case in raw.get("cases", [])
        ],
    )


def extract_events_for_analysis(config: TradeAnalysisConfig) -> list[TradeEvent]:
    events = extract_explicit_trade_events(
        config.analysis.messages_file,
        config.analysis.message_timezone,
    )
    write_events_csv(events, config.analysis.output_dir / "explicit_trade_events.csv")
    return events


def fetch_case_bars(config: TradeAnalysisConfig, cases: list[AnalysisCase]) -> list[str]:
    timezone = ZoneInfo(config.analysis.message_timezone)
    missing: list[str] = []
    with IBKRBarClient(config.ibkr, config.analysis) as client:
        for case in cases:
            end_datetime = datetime.combine(case.trading_date, time(20, 0), timezone)
            bars = client.fetch(case.market_symbol or case.symbol, end_datetime=end_datetime)
            if not bars:
                missing.append(case.id)
                continue
            write_bars_csv(bars, bars_path(config, case))
    return missing


def write_bars_csv(bars: list[Bar], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["symbol", "timestamp", "open", "high", "low", "close", "volume"])
        for bar in bars:
            writer.writerow(
                [bar.symbol, bar.timestamp.isoformat(), bar.open, bar.high, bar.low, bar.close, bar.volume]
            )


def read_bars_csv(path: Path) -> list[Bar]:
    with path.open(newline="", encoding="utf-8") as handle:
        return [
            Bar(
                symbol=row["symbol"],
                timestamp=datetime.fromisoformat(row["timestamp"]),
                open=float(row["open"]),
                high=float(row["high"]),
                low=float(row["low"]),
                close=float(row["close"]),
                volume=int(float(row["volume"])),
            )
            for row in csv.DictReader(handle)
        ]


def bars_path(config: TradeAnalysisConfig, case: AnalysisCase) -> Path:
    return config.analysis.output_dir / "bars" / f"{case.id}_15m.csv"


def case_events(events: list[TradeEvent], case: AnalysisCase) -> list[TradeEvent]:
    return [
        event
        for event in events
        if event.symbol == case.symbol and event.timestamp.date() == case.trading_date
    ]


def entry_diagnostics(
    bars: list[Bar],
    events: list[TradeEvent],
    analysis: AnalysisDataConfig,
) -> list[EntryDiagnostic]:
    result: list[EntryDiagnostic] = []
    candle_minutes = 15
    market_open = _parse_hhmm(analysis.chart_market_open)

    for event in events:
        if event.side != "BUY" or event.reported_price is None:
            continue
        index = _containing_bar_index(bars, event.timestamp.replace(tzinfo=None), candle_minutes)
        if index is None or index == 0:
            result.append(
                EntryDiagnostic(
                    event_id=event.local_id,
                    event_time=event.timestamp.isoformat(),
                    symbol=event.symbol,
                    reported_price=event.reported_price,
                    candle_time=None,
                    previous_high=None,
                    above_previous_high=None,
                    price_above_previous_high_pct=None,
                    final_candle_volume=None,
                    reference_volume=None,
                    volume_reference=None,
                    final_relative_volume=None,
                    final_volume_confirmed=None,
                    price_comparable_to_bars=None,
                    price_data_note="no matching bar found for reported entry time",
                )
            )
            continue

        current = bars[index]
        previous = bars[index - 1]
        price_comparable, price_note = _price_comparability(event.reported_price, current)
        if not price_comparable:
            result.append(
                EntryDiagnostic(
                    event_id=event.local_id,
                    event_time=event.timestamp.isoformat(),
                    symbol=event.symbol,
                    reported_price=event.reported_price,
                    candle_time=current.timestamp.isoformat(),
                    previous_high=None,
                    above_previous_high=None,
                    price_above_previous_high_pct=None,
                    final_candle_volume=current.volume,
                    reference_volume=None,
                    volume_reference=None,
                    final_relative_volume=None,
                    final_volume_confirmed=None,
                    price_comparable_to_bars=False,
                    price_data_note=price_note,
                )
            )
            continue
        pct = (event.reported_price - previous.high) / previous.high * 100
        reference_label, reference_volume = _volume_reference(bars, index, market_open, analysis.volume_lookback)
        relative_volume = (
            current.volume / reference_volume if reference_volume is not None and reference_volume > 0 else None
        )
        result.append(
            EntryDiagnostic(
                event_id=event.local_id,
                event_time=event.timestamp.isoformat(),
                symbol=event.symbol,
                reported_price=event.reported_price,
                candle_time=current.timestamp.isoformat(),
                previous_high=previous.high,
                above_previous_high=event.reported_price > previous.high,
                price_above_previous_high_pct=pct,
                final_candle_volume=current.volume,
                reference_volume=reference_volume,
                volume_reference=reference_label,
                final_relative_volume=relative_volume,
                final_volume_confirmed=(
                    relative_volume >= analysis.volume_multiplier if relative_volume is not None else None
                ),
                price_comparable_to_bars=True,
                price_data_note=None,
            )
        )

    return result


def write_diagnostics(diagnostics: list[EntryDiagnostic], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps([diagnostic.__dict__ for diagnostic in diagnostics], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def position_sequence(events: list[TradeEvent]) -> list[PositionSequenceEvent]:
    """Map the literal posted action words into position episodes."""
    active = False
    sequence_id = 0
    first_entry_price: float | None = None
    has_multiple_entry_prices = False
    result: list[PositionSequenceEvent] = []

    for event in sorted(events, key=lambda item: item.timestamp):
        note = ""
        event_sequence: int | None = sequence_id if active else None
        price_delta: float | None = None
        analysis_price = event.reported_price
        price_basis = "posted price" if event.reported_price is not None else None
        exit_interpretation: str | None = None

        if event.action_type in {"BUY", "BUY_BACK"}:
            if not active:
                sequence_id += 1
                active = True
                event_sequence = sequence_id
                first_entry_price = event.reported_price
                has_multiple_entry_prices = False
                note = "new position episode from posted buy wording"
            else:
                event_sequence = sequence_id
                has_multiple_entry_prices = True
                note = "buy posted while a position appears open; not labelled as add"
        elif event.action_type == "ADD":
            event_sequence = sequence_id if active else None
            if active:
                has_multiple_entry_prices = True
            if active and first_entry_price and event.reported_price is not None:
                price_delta = (event.reported_price - first_entry_price) / first_entry_price * 100
                note = "explicit add compared with first posted entry price"
            else:
                note = "explicit add without a prior open entry in selected messages"
        elif event.action_type == "PARTIAL_EXIT":
            event_sequence = sequence_id if active else None
            note = "partial exit wording; remaining quantity is not specified exactly"
            if active and first_entry_price and event.reported_price is not None:
                price_delta = (event.reported_price - first_entry_price) / first_entry_price * 100
                if not has_multiple_entry_prices and price_delta > 0:
                    exit_interpretation = "reported profit taking above the posted entry price"
                elif has_multiple_entry_prices and price_delta > 0:
                    exit_interpretation = (
                        "reported exit above the first entry; exact profit versus cost basis is unknown"
                    )
                elif price_delta == 0:
                    exit_interpretation = "reported exit at the first posted entry price"
        elif event.action_type in {"FULL_EXIT", "BREAKEVEN_EXIT", "STOP_OUT"}:
            event_sequence = sequence_id if active else None
            note = "position episode closed by posted wording"
            if event.action_type == "BREAKEVEN_EXIT":
                exit_interpretation = "break-even exit at cost by user convention"
                if active and first_entry_price is not None and not has_multiple_entry_prices:
                    analysis_price = first_entry_price
                    price_basis = "user convention: 平出了 equals the posted buying price"
                    price_delta = 0.0
                    note += "; analysis exit price uses the stated break-even convention"
                elif active and has_multiple_entry_prices:
                    price_basis = (
                        "user convention: 平出了 equals position cost basis; "
                        "numeric cost is unavailable without entry quantities"
                    )
                    note += "; numeric break-even price is unresolved because the episode has multiple entries"
                else:
                    price_basis = (
                        "user convention: 平出了 equals position cost basis; "
                        "numeric cost is unavailable without a linked entry in selected messages"
                    )
                    note += "; no linked open entry is present in selected messages"
            elif event.action_type == "STOP_OUT":
                exit_interpretation = "stop-out wording"
            elif active and first_entry_price and event.reported_price is not None:
                price_delta = (event.reported_price - first_entry_price) / first_entry_price * 100
                if not has_multiple_entry_prices and price_delta > 0:
                    exit_interpretation = "reported profitable full exit above the posted entry price"
                elif has_multiple_entry_prices and price_delta > 0:
                    exit_interpretation = (
                        "reported full exit above the first entry; exact profit versus cost basis is unknown"
                    )

        result.append(
            PositionSequenceEvent(
                event_id=event.local_id,
                event_time=event.timestamp.isoformat(),
                symbol=event.symbol,
                action=event.action,
                action_type=event.action_type,
                reported_price=event.reported_price,
                analysis_price=analysis_price,
                price_basis=price_basis,
                sequence_id=event_sequence,
                first_entry_price=first_entry_price if event_sequence is not None else None,
                price_vs_first_entry_pct=price_delta,
                exit_interpretation=exit_interpretation,
                note=note,
            )
        )
        if event.action_type in {"FULL_EXIT", "BREAKEVEN_EXIT", "STOP_OUT"}:
            active = False
            first_entry_price = None
            has_multiple_entry_prices = False

    return result


def write_sequence(events: list[PositionSequenceEvent], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps([event.__dict__ for event in events], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _containing_bar_index(bars: list[Bar], timestamp: datetime, minutes: int) -> int | None:
    width = timedelta(minutes=minutes)
    for index, bar in enumerate(bars):
        if bar.timestamp <= timestamp < bar.timestamp + width:
            return index
    return None


def _volume_reference(
    bars: list[Bar],
    index: int,
    market_open: time,
    lookback: int,
) -> tuple[str | None, float | None]:
    current = bars[index]
    if current.timestamp.time() == market_open:
        previous_opening = [
            bar
            for bar in bars[:index]
            if bar.timestamp.date() < current.timestamp.date() and bar.timestamp.time() == market_open
        ]
        if previous_opening:
            return "previous trading day opening candle", float(previous_opening[-1].volume)
        return "previous trading day opening candle", None
    if index < lookback:
        return f"prior {lookback}-candle average", None
    prior = bars[index - lookback:index]
    return f"prior {lookback}-candle average", sum(bar.volume for bar in prior) / lookback


def _parse_hhmm(value: str) -> time:
    hour, minute = value.split(":", 1)
    return time(int(hour), int(minute))


def _price_comparability(reported_price: float, candle: Bar) -> tuple[bool, str | None]:
    if candle.low * 0.5 <= reported_price <= candle.high * 1.5:
        return True, None
    return (
        False,
        "posted execution price and IBKR historical bar are on different price scales; "
        "possible corporate-action adjustment",
    )
