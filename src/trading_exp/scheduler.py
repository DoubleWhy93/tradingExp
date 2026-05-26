from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from trading_exp.config import ScheduleConfig


@dataclass(frozen=True)
class MarketSchedule:
    timezone: ZoneInfo
    market_open: time
    market_close: time
    interval: timedelta

    @classmethod
    def from_config(cls, config: ScheduleConfig) -> "MarketSchedule":
        return cls(
            timezone=ZoneInfo(config.timezone),
            market_open=_parse_hhmm(config.market_open),
            market_close=_parse_hhmm(config.market_close),
            interval=timedelta(minutes=config.interval_minutes),
        )

    def now(self) -> datetime:
        return datetime.now(self.timezone)

    def is_market_time(self, moment: datetime | None = None) -> bool:
        moment = moment or self.now()
        local = moment.astimezone(self.timezone)
        if local.weekday() >= 5:
            return False
        current = local.time()
        return self.market_open <= current <= self.market_close

    def seconds_until_next_scan(self, moment: datetime | None = None) -> float:
        moment = moment or self.now()
        local = moment.astimezone(self.timezone)
        if self.is_market_time(local):
            return max(self.interval.total_seconds(), 1)

        next_open = datetime.combine(local.date(), self.market_open, self.timezone)
        if local.time() > self.market_close or local.weekday() >= 5:
            next_open += timedelta(days=1)

        while next_open.weekday() >= 5:
            next_open += timedelta(days=1)

        return max((next_open - local).total_seconds(), 1)


def _parse_hhmm(value: str) -> time:
    hour, minute = value.split(":", 1)
    return time(hour=int(hour), minute=int(minute))
