from datetime import datetime, timedelta

from trading_exp.bars import Bar
from trading_exp.signals import check_falling_near_sma


def make_bars(closes: list[float], lows: list[float] | None = None) -> list[Bar]:
    start = datetime(2026, 1, 1)
    lows = lows or closes
    return [
        Bar(
            symbol="AAPL",
            timestamp=start + timedelta(days=idx),
            open=close + 1,
            high=close + 2,
            low=lows[idx],
            close=close,
            volume=1000,
        )
        for idx, close in enumerate(closes)
    ]


def test_alerts_when_latest_bar_falls_into_sma_zone() -> None:
    bars = make_bars(
        [100, 101, 102, 103, 104, 105, 106, 103],
        lows=[99, 100, 101, 102, 103, 104, 105, 103],
    )

    check = check_falling_near_sma(bars, period=7, tolerance_pct=0.5)

    assert check.ok is True
    assert check.alert is not None
    assert check.alert.symbol == "AAPL"
    assert check.alert.period == 7


def test_does_not_alert_when_price_is_far_above_sma() -> None:
    bars = make_bars(
        [100, 101, 102, 103, 104, 105, 106, 120],
        lows=[99, 100, 101, 102, 103, 104, 105, 119],
    )

    check = check_falling_near_sma(bars, period=7, tolerance_pct=0.5)

    assert check.ok is True
    assert check.alert is None


def test_does_not_alert_when_price_is_far_below_sma_zone() -> None:
    bars = make_bars(
        [100, 101, 102, 103, 104, 105, 106, 90],
        lows=[99, 100, 101, 102, 103, 104, 105, 89],
    )

    check = check_falling_near_sma(bars, period=7, tolerance_pct=0.5)

    assert check.ok is True
    assert check.alert is None


def test_requires_enough_bars() -> None:
    check = check_falling_near_sma(make_bars([100, 101]), period=7)

    assert check.ok is False
    assert "need at least 7 bars" in check.message
