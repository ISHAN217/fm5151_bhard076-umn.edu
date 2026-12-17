from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional, override

import pandas as pd

from systrade.data import Bar, BarData
from systrade.history import FileHistoryProvider, HistoryProvider, NY


class Feed(ABC):
    @abstractmethod
    def start(self) -> None:
        """Start streaming"""

    @abstractmethod
    def stop(self) -> None:
        """Stop streaming"""

    @abstractmethod
    def is_running(self) -> bool:
        """Whether feed is currently running"""

    @abstractmethod
    def subscribe(self, symbol: str) -> None:
        """Subscribe to a symbol"""

    @abstractmethod
    def next_data(self) -> BarData:
        """Block until returning the next available data for subscribed
        symbols"""


class HistoricalFeed(Feed):
    def __init__(self, provider: HistoryProvider, start=None, end=None, symbols=None):
        self._df = provider.load(start=start, end=end, symbols=symbols)
        self._groups = list(self._df.groupby("Date", sort=True))
        self._symbols = set(self._df["Symbol"])
        self._subscriptions: set[str] = set()
        self._next_index = 0
        self._started = False

    @property
    def df(self) -> pd.DataFrame:
        return self._df.copy()

    @override
    def start(self) -> None:
        self._next_index = 0
        self._started = True

    @override
    def stop(self) -> None:
        self._started = False

    @override
    def is_running(self) -> bool:
        return self._started and self._next_index < len(self._groups)

    @override
    def subscribe(self, symbol: str) -> None:
        if symbol not in self._symbols:
            raise ValueError(f"No data available for {symbol}")
        self._subscriptions.add(symbol)

    @override
    def next_data(self) -> BarData:
        if not self.is_running() or not self._subscriptions:
            return BarData()

        while self.is_running():
            timestamp, rows = self._groups[self._next_index]
            self._next_index += 1
            rows = rows[rows["Symbol"].isin(self._subscriptions)]
            if not rows.empty:
                break
        else:
            return BarData()

        result = BarData(as_of=timestamp.to_pydatetime())
        for row in rows.itertuples(index=False):
            result[row.Symbol] = Bar(
                open=row.Open,
                high=row.High,
                low=row.Low,
                close=row.Close,
                volume=row.Volume,
            )
        return result



class FileFeed(HistoricalFeed):
    """Compatibility wrapper for the original inclusive New York dates."""

    def __init__(self, path: str | Path, start: Optional[str] = None, end: Optional[str] = None):
        lower = pd.Timestamp(start, tz=NY) if start is not None else None
        upper = None
        if end is not None:
            next_day = pd.Timestamp(end) + pd.DateOffset(days=1)
            upper = next_day.tz_localize(NY) - pd.Timedelta(nanoseconds=1)
        super().__init__(FileHistoryProvider(path), start=lower, end=upper)
        self._df["Date"] = self._df["Date"].dt.tz_convert(NY)
        self._groups = list(self._df.groupby("Date", sort=True))
