from __future__ import annotations

from dataclasses import dataclass

from trading_exp.bars import Bar


@dataclass(frozen=True)
class MovingAverageAlert:
    symbol: str
    timestamp: str
    close: float
    low: float
    moving_average: float
    distance_pct: float
    period: int
    tolerance_pct: float
    reason: str


@dataclass(frozen=True)
class SymbolCheck:
    symbol: str
    ok: bool
    alert: MovingAverageAlert | None = None
    message: str = ""


def check_falling_near_sma(
    bars: list[Bar],
    period: int = 7,
    tolerance_pct: float = 0.5,
) -> SymbolCheck:
    """Alert when the latest daily bar is falling near its SMA line."""
    if not bars:
        return SymbolCheck(symbol="", ok=False, message="no bars returned")

    symbol = bars[-1].symbol
    if period <= 0:
        return SymbolCheck(symbol=symbol, ok=False, message="period must be positive")
    if tolerance_pct < 0:
        return SymbolCheck(symbol=symbol, ok=False, message="tolerance_pct cannot be negative")
    if len(bars) < period:
        return SymbolCheck(
            symbol=symbol,
            ok=False,
            message=f"need at least {period} bars, got {len(bars)}",
        )

    ordered = sorted(bars, key=lambda bar: bar.timestamp)
    latest = ordered[-1]
    previous = ordered[-2] if len(ordered) >= 2 else None
    sma = sum(bar.close for bar in ordered[-period:]) / period
    tolerance = tolerance_pct / 100

    close_distance_pct = (latest.close - sma) / sma * 100
    lower_zone = sma * (1 - tolerance)
    upper_zone = sma * (1 + tolerance)
    bar_touched_zone = latest.low <= upper_zone and latest.high >= lower_zone
    close_near_line = abs(close_distance_pct) <= tolerance_pct
    falling = previous is None or latest.close < previous.close or latest.low < previous.low

    if falling and (bar_touched_zone or close_near_line):
        reason_bits = []
        if bar_touched_zone:
            reason_bits.append("daily low touched MA zone")
        if close_near_line:
            reason_bits.append("close is near MA")
        return SymbolCheck(
            symbol=symbol,
            ok=True,
            alert=MovingAverageAlert(
                symbol=symbol,
                timestamp=latest.timestamp.date().isoformat(),
                close=latest.close,
                low=latest.low,
                moving_average=sma,
                distance_pct=close_distance_pct,
                period=period,
                tolerance_pct=tolerance_pct,
                reason=", ".join(reason_bits),
            ),
        )

    return SymbolCheck(
        symbol=symbol,
        ok=True,
        message=(
            f"no alert: close={latest.close:.2f}, low={latest.low:.2f}, "
            f"SMA{period}={sma:.2f}, distance={close_distance_pct:+.2f}%"
        ),
    )
