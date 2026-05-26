from datetime import date, datetime
from pathlib import Path

from trading_exp.bars import Bar
from trading_exp.config import IBKRConfig
from trading_exp.trade_analysis import (
    AnalysisCase,
    AnalysisDataConfig,
    TradeAnalysisConfig,
    entry_diagnostics,
    fetch_case_bars,
    position_sequence,
)
from trading_exp.trade_messages import TradeEvent


def test_open_entry_uses_prior_day_open_volume_and_prior_extended_hours_high() -> None:
    config = AnalysisDataConfig(
        messages_file=None,
        output_dir=None,
        message_timezone="America/New_York",
        duration="2 D",
        bar_size="15 mins",
        what_to_show="TRADES",
        use_rth=False,
        volume_lookback=20,
        volume_multiplier=2.0,
    )
    bars = [
        Bar("NVDL", datetime(2025, 5, 28, 9, 30), 50, 52, 50, 51, 1000),
        Bar("NVDL", datetime(2025, 5, 29, 9, 15), 57, 58, 56, 57.5, 400),
        Bar("NVDL", datetime(2025, 5, 29, 9, 30), 57.5, 60, 57, 59, 2500),
    ]
    event = TradeEvent(
        local_id=79,
        timestamp=datetime.fromisoformat("2025-05-29T09:33:55-04:00"),
        symbol="NVDL",
        side="BUY",
        action="买入了",
        action_type="BUY",
        reported_price=58.57,
        message="58.57买入了nvdl",
    )

    diagnostic = entry_diagnostics(bars, [event], config)[0]

    assert diagnostic.previous_high == 58
    assert diagnostic.above_previous_high is True
    assert diagnostic.reference_volume == 1000
    assert diagnostic.final_relative_volume == 2.5
    assert diagnostic.price_comparable_to_bars is True


def test_position_sequence_separates_full_exit_from_later_new_buy() -> None:
    events = [
        TradeEvent(1, datetime.fromisoformat("2025-05-29T09:33:55-04:00"), "NVDL", "BUY", "买入了", "BUY", 58.57, ""),
        TradeEvent(2, datetime.fromisoformat("2025-05-29T09:37:59-04:00"), "NVDL", "SELL", "清仓了", "FULL_EXIT", 58.81, ""),
        TradeEvent(3, datetime.fromisoformat("2025-05-29T10:14:18-04:00"), "NVDL", "BUY", "买入了", "BUY", 55.98, ""),
    ]

    sequence = position_sequence(events)

    assert sequence[0].sequence_id == 1
    assert sequence[1].sequence_id == 1
    assert sequence[2].sequence_id == 2


def test_position_sequence_calculates_explicit_losing_add() -> None:
    events = [
        TradeEvent(1, datetime.fromisoformat("2025-06-02T09:31:47-04:00"), "NVDL", "BUY", "买入了", "BUY", 53.47, ""),
        TradeEvent(2, datetime.fromisoformat("2025-06-02T10:02:16-04:00"), "NVDL", "BUY", "加仓了", "ADD", 52.97, ""),
    ]

    sequence = position_sequence(events)

    assert sequence[1].action_type == "ADD"
    assert round(sequence[1].price_vs_first_entry_pct, 2) == -0.94


def test_position_sequence_derives_no_price_flat_exit_from_single_buy() -> None:
    events = [
        TradeEvent(1, datetime.fromisoformat("2025-06-04T09:32:56-04:00"), "LABU", "BUY", "买入了", "BUY", 57.56, ""),
        TradeEvent(2, datetime.fromisoformat("2025-06-04T10:08:17-04:00"), "LABU", "SELL", "平出了", "BREAKEVEN_EXIT", None, ""),
    ]

    sequence = position_sequence(events)

    assert sequence[1].reported_price is None
    assert sequence[1].analysis_price == 57.56
    assert "user convention" in sequence[1].price_basis
    assert sequence[1].exit_interpretation == "break-even exit at cost by user convention"


def test_position_sequence_records_break_even_exit_after_add_without_inventing_cost() -> None:
    events = [
        TradeEvent(1, datetime.fromisoformat("2025-06-04T09:32:56-04:00"), "LABU", "BUY", "买入了", "BUY", 57.56, ""),
        TradeEvent(2, datetime.fromisoformat("2025-06-04T09:45:00-04:00"), "LABU", "BUY", "加仓了", "ADD", 56.00, ""),
        TradeEvent(3, datetime.fromisoformat("2025-06-04T10:08:17-04:00"), "LABU", "SELL", "平出了", "BREAKEVEN_EXIT", None, ""),
    ]

    sequence = position_sequence(events)

    assert sequence[2].analysis_price is None
    assert "numeric cost is unavailable without entry quantities" in sequence[2].price_basis
    assert sequence[2].exit_interpretation == "break-even exit at cost by user convention"


def test_position_sequence_labels_demonstrable_profit_taking_exit() -> None:
    events = [
        TradeEvent(1, datetime.fromisoformat("2025-06-04T09:32:56-04:00"), "LABU", "BUY", "买入了", "BUY", 57.56, ""),
        TradeEvent(2, datetime.fromisoformat("2025-06-04T10:08:17-04:00"), "LABU", "SELL", "卖掉一半日内仓位", "PARTIAL_EXIT", 58.10, ""),
    ]

    sequence = position_sequence(events)

    assert sequence[1].price_vs_first_entry_pct > 0
    assert sequence[1].exit_interpretation == "reported profit taking above the posted entry price"


def test_position_sequence_preserves_break_even_meaning_without_selected_entry() -> None:
    events = [
        TradeEvent(1, datetime.fromisoformat("2025-06-04T10:08:17-04:00"), "LABU", "SELL", "平出了", "BREAKEVEN_EXIT", None, ""),
    ]

    sequence = position_sequence(events)

    assert sequence[0].analysis_price is None
    assert sequence[0].exit_interpretation == "break-even exit at cost by user convention"
    assert "without a linked entry" in sequence[0].price_basis


def test_diagnostic_marks_corporate_action_price_scale_mismatch() -> None:
    config = AnalysisDataConfig(
        messages_file=None,
        output_dir=None,
        message_timezone="America/New_York",
        duration="2 D",
        bar_size="15 mins",
        what_to_show="TRADES",
        use_rth=False,
    )
    bars = [
        Bar("MSTX", datetime(2025, 6, 5, 9, 15), 370, 375, 365, 372, 1000),
        Bar("MSTX", datetime(2025, 6, 5, 9, 30), 370, 378, 360, 368, 3000),
    ]
    event = TradeEvent(
        1,
        datetime.fromisoformat("2025-06-05T09:30:57-04:00"),
        "MSTX",
        "BUY",
        "买入了",
        "BUY",
        37.56,
        "",
    )

    diagnostic = entry_diagnostics(bars, [event], config)[0]

    assert diagnostic.price_comparable_to_bars is False
    assert diagnostic.above_previous_high is None


def test_fetch_returns_unavailable_case_without_aborting_other_analysis(
    monkeypatch,
    tmp_path: Path,
) -> None:
    class FakeClient:
        def __init__(self, *_args) -> None:
            pass

        def __enter__(self) -> "FakeClient":
            return self

        def __exit__(self, *_args) -> None:
            pass

        def fetch(self, _symbol: str, end_datetime: object = "") -> list[Bar]:
            return []

    monkeypatch.setattr("trading_exp.trade_analysis.IBKRBarClient", FakeClient)
    analysis = AnalysisDataConfig(
        messages_file=tmp_path / "messages.json",
        output_dir=tmp_path,
        message_timezone="America/New_York",
        duration="2 D",
        bar_size="15 mins",
        what_to_show="TRADES",
        use_rth=False,
    )
    case = AnalysisCase("clcr_2025_06_05", "CLCR", date(2025, 6, 5))
    config = TradeAnalysisConfig(IBKRConfig(), analysis, [case])

    assert fetch_case_bars(config, [case]) == ["clcr_2025_06_05"]


def test_fetch_uses_market_symbol_override(monkeypatch, tmp_path: Path) -> None:
    requested_symbols: list[str] = []

    class FakeClient:
        def __init__(self, *_args) -> None:
            pass

        def __enter__(self) -> "FakeClient":
            return self

        def __exit__(self, *_args) -> None:
            pass

        def fetch(self, symbol: str, end_datetime: object = "") -> list[Bar]:
            requested_symbols.append(symbol)
            return []

    monkeypatch.setattr("trading_exp.trade_analysis.IBKRBarClient", FakeClient)
    analysis = AnalysisDataConfig(
        messages_file=tmp_path / "messages.json",
        output_dir=tmp_path,
        message_timezone="America/New_York",
        duration="2 D",
        bar_size="15 mins",
        what_to_show="TRADES",
        use_rth=False,
    )
    case = AnalysisCase("clcr_2025_06_05", "CLCR", date(2025, 6, 5), market_symbol="CRCL")
    config = TradeAnalysisConfig(IBKRConfig(), analysis, [case])

    fetch_case_bars(config, [case])

    assert requested_symbols == ["CRCL"]
