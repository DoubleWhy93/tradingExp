from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from trading_exp.bars import Bar, ibkr_date_to_datetime
from trading_exp.config import BreakoutWatcherConfig, IBKRConfig, WatcherConfig


class IBKRBarClient:
    """Thin wrapper around ib_insync for stock bars."""

    def __init__(
        self,
        ibkr_config: IBKRConfig,
        watcher_config: WatcherConfig | BreakoutWatcherConfig,
    ) -> None:
        self._ibkr_config = ibkr_config
        self._watcher_config = watcher_config
        self._ib = None

    def __enter__(self) -> "IBKRBarClient":
        from ib_insync import IB

        self._ib = IB()
        self._ib.connect(
            self._ibkr_config.host,
            self._ibkr_config.port,
            clientId=self._ibkr_config.client_id,
        )
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._ib is not None:
            self._ib.disconnect()
            self._ib = None

    def fetch(self, symbol: str, end_datetime: datetime | str = "") -> list[Bar]:
        if self._ib is None:
            raise RuntimeError("IBKRBarClient must be used as a context manager")

        from ib_insync import Stock

        contract = Stock(
            symbol,
            self._ibkr_config.exchange,
            self._ibkr_config.currency,
        )
        raw_bars = self._ib.reqHistoricalData(
            contract,
            endDateTime=end_datetime,
            durationStr=self._watcher_config.duration,
            barSizeSetting=self._watcher_config.bar_size,
            whatToShow=self._watcher_config.what_to_show,
            useRTH=self._watcher_config.use_rth,
            formatDate=1,
            keepUpToDate=False,
        )
        return list(_to_bars(symbol, raw_bars))


IBKRDailyBarClient = IBKRBarClient


def _to_bars(symbol: str, raw_bars: Iterable[object]) -> Iterable[Bar]:
    for item in raw_bars:
        yield Bar(
            symbol=symbol,
            timestamp=ibkr_date_to_datetime(item.date),
            open=float(item.open),
            high=float(item.high),
            low=float(item.low),
            close=float(item.close),
            volume=int(item.volume),
        )
