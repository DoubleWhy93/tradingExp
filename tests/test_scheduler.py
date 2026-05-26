from datetime import datetime

from trading_exp.config import ScheduleConfig
from trading_exp.scheduler import MarketSchedule


def test_market_schedule_detects_market_hours() -> None:
    schedule = MarketSchedule.from_config(ScheduleConfig())
    moment = datetime(2026, 5, 20, 10, 0, tzinfo=schedule.timezone)

    assert schedule.is_market_time(moment) is True


def test_market_schedule_skips_weekends() -> None:
    schedule = MarketSchedule.from_config(ScheduleConfig())
    moment = datetime(2026, 5, 23, 10, 0, tzinfo=schedule.timezone)

    assert schedule.is_market_time(moment) is False
