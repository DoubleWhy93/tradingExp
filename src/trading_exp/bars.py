from __future__ import annotations

from dataclasses import dataclass
from datetime import date as Date
from datetime import datetime


@dataclass(frozen=True)
class Bar:
    symbol: str
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int


def ibkr_date_to_datetime(value: object) -> datetime:
    """Convert an ib_insync bar date value into a naive datetime."""
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, Date):
        result = datetime(value.year, value.month, value.day)
    else:
        from ib_insync import util

        result = util.parseIBDatetime(value)

    return result.replace(tzinfo=None) if result.tzinfo is not None else result
