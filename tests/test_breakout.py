from datetime import datetime, timedelta

from trading_exp.bars import Bar
from trading_exp.breakout import check_15m_breakout, format_breakout_alert


def make_bars(
    closes: list[float],
    highs: list[float],
    volumes: list[int],
) -> list[Bar]:
    start = datetime(2026, 1, 1, 9, 30)
    return [
        Bar(
            symbol="NVDA",
            timestamp=start + timedelta(minutes=15 * idx),
            open=close - 0.5,
            high=highs[idx],
            low=close - 1,
            close=close,
            volume=volumes[idx],
        )
        for idx, close in enumerate(closes)
    ]


def test_alerts_when_latest_bar_breaks_previous_high_and_reports_volume() -> None:
    bars = make_bars(
        closes=[100, 101, 102, 103, 104, 106],
        highs=[101, 102, 103, 104, 105, 107],
        volumes=[1000, 1000, 1000, 1000, 1000, 2500],
    )

    check = check_15m_breakout(bars, volume_lookback=5, volume_multiplier=2.0)

    assert check.ok is True
    assert check.alert is not None
    assert check.alert.symbol == "NVDA"
    assert check.alert.relative_volume == 2.5
    assert check.alert.volume_reference == "average prior 5 candle volume"


def test_v1_does_not_require_volume_confirmation() -> None:
    bars = make_bars(
        closes=[100, 101, 102, 103, 104, 106],
        highs=[101, 102, 103, 104, 105, 107],
        volumes=[1000, 1000, 1000, 1000, 1000, 1200],
    )

    check = check_15m_breakout(bars, volume_lookback=5, volume_multiplier=2.0)

    assert check.ok is True
    assert check.alert is not None
    assert check.alert.volume_confirmed is False


def test_optional_volume_gate_can_still_suppress_plan() -> None:
    bars = make_bars(
        closes=[100, 101, 102, 103, 104, 106],
        highs=[101, 102, 103, 104, 105, 107],
        volumes=[1000, 1000, 1000, 1000, 1000, 1200],
    )

    check = check_15m_breakout(
        bars,
        volume_lookback=5,
        volume_multiplier=2.0,
        require_volume_confirmation=True,
    )

    assert check.ok is True
    assert check.alert is None


def test_does_not_alert_without_price_breakout() -> None:
    bars = make_bars(
        closes=[100, 101, 102, 103, 104, 104.5],
        highs=[101, 102, 103, 104, 105, 105],
        volumes=[1000, 1000, 1000, 1000, 1000, 3000],
    )

    check = check_15m_breakout(bars, volume_lookback=5, volume_multiplier=2.0)

    assert check.ok is True
    assert check.alert is None


def test_opening_candle_compares_volume_to_previous_trading_day_open() -> None:
    bars = [
        Bar("NVDA", datetime(2026, 1, 1, 9, 30), 99, 101, 98, 100, 1000),
        Bar("NVDA", datetime(2026, 1, 1, 16, 0), 100, 102, 99, 101, 2000),
        Bar("NVDA", datetime(2026, 1, 2, 9, 15), 101, 103, 100, 102, 500),
        Bar("NVDA", datetime(2026, 1, 2, 9, 30), 102, 106, 101, 104, 2500),
    ]

    check = check_15m_breakout(bars, volume_lookback=20, volume_multiplier=2.0)

    assert check.ok is True
    assert check.alert is not None
    assert check.alert.previous_high == 103
    assert check.alert.relative_volume == 2.5
    assert check.alert.volume_reference == "previous trading day opening volume"


def test_opening_candle_skips_without_previous_trading_day_open() -> None:
    bars = [
        Bar("NVDA", datetime(2026, 1, 2, 9, 15), 101, 103, 100, 102, 500),
        Bar("NVDA", datetime(2026, 1, 2, 9, 30), 102, 106, 101, 104, 2500),
    ]

    check = check_15m_breakout(bars, volume_lookback=20, volume_multiplier=2.0)

    assert check.ok is True
    assert check.alert is not None
    assert check.alert.relative_volume is None


def test_v1_trade_plan_splits_budget_position_into_target_and_runner_legs() -> None:
    bars = [
        Bar("NVDA", datetime(2026, 1, 2, 9, 15), 95, 100, 90, 97, 1000),
        Bar("NVDA", datetime(2026, 1, 2, 9, 30), 99, 101, 98, 100.50, 900),
    ]

    check = check_15m_breakout(bars)

    assert check.alert is not None
    assert check.alert.entry_price == 100
    assert check.alert.initial_stop_price == 90
    assert check.alert.risk_per_share == 10
    assert check.alert.first_target_fraction == 0.5
    assert check.alert.first_target_price == 110
    assert check.alert.stop_after_first_target == 100
    assert check.alert.position_budget == 10_000
    assert check.alert.budget_limited_quantity == 100
    assert check.alert.risk_limited_quantity == 20
    assert check.alert.total_quantity == 20
    assert check.alert.target_leg_quantity == 10
    assert check.alert.runner_leg_quantity == 10
    assert check.alert.deployed_capital == 2000
    assert check.alert.planned_initial_loss == 200
    assert check.alert.planned_initial_loss_pct == 2
    assert check.alert.max_loss_amount == 200
    assert check.alert.quantity_constraint == "risk_cap"
    alert_text = format_breakout_alert(check.alert)
    assert "target_leg=10@110.00" in alert_text
    assert "runner_leg=10@no_fixed_target" in alert_text
    assert "deployed=2000.00/10000.00 (risk_cap)" in alert_text


def test_v1_trade_plan_deploys_full_budget_when_budget_is_tighter_constraint() -> None:
    bars = [
        Bar("NVDA", datetime(2026, 1, 2, 9, 15), 99, 100, 98.50, 99.5, 1000),
        Bar("NVDA", datetime(2026, 1, 2, 9, 30), 100, 100.25, 99.9, 100.1, 900),
    ]

    check = check_15m_breakout(bars, position_budget=10_000, max_loss_pct_of_position=2.0)

    assert check.alert is not None
    assert check.alert.total_quantity == 100
    assert check.alert.planned_initial_loss == 150
    assert check.alert.quantity_constraint == "position_budget"
    assert "deployed=10000.00/10000.00 (position_budget)" in format_breakout_alert(check.alert)


def test_v1_trade_plan_requires_enough_risk_capacity_for_two_legs() -> None:
    bars = [
        Bar("NVDA", datetime(2026, 1, 2, 9, 15), 100, 150, 0, 125, 1000),
        Bar("NVDA", datetime(2026, 1, 2, 9, 30), 150, 151, 149, 150.1, 900),
    ]

    check = check_15m_breakout(bars, position_budget=10_000, max_loss_pct_of_position=2.0)

    assert check.ok is False
    assert "loss cap must permit at least 2 shares" in check.message


def test_v1_triggers_after_intracandle_breakout_even_if_close_is_below_entry() -> None:
    bars = [
        Bar("NVDA", datetime(2026, 1, 2, 9, 15), 95, 100, 90, 97, 1000),
        Bar("NVDA", datetime(2026, 1, 2, 9, 30), 99, 101, 95, 96, 900),
    ]

    check = check_15m_breakout(bars)

    assert check.alert is not None
    assert check.alert.entry_price == 100


def test_invalid_ibkr_bar_values_are_reported_as_data_quality_error() -> None:
    bars = [
        Bar("NVDA", datetime(2026, 1, 2, 9, 15), -1, -1, -1, -1, 0),
        Bar("NVDA", datetime(2026, 1, 2, 9, 30), -1, -1, -1, -1, 0),
    ]

    check = check_15m_breakout(bars)

    assert check.ok is False
    assert check.alert is None
    assert "invalid non-positive or inverted IBKR bar values" in check.message
