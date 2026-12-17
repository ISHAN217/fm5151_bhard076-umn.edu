"""Pick a source, load OHLCV history, and return a common bar table."""
from abc import ABC, abstractmethod

import pandas as pd


BAR_COLUMNS = ["Date", "Symbol", "Open", "High", "Low", "Close", "Volume"]
PRICE_COLUMNS = ["Open", "High", "Low", "Close"]
NY = "America/New_York"


def utc(value):
    timestamp = pd.Timestamp(value)
    if timestamp.tzinfo is None:
        return timestamp.tz_localize("UTC")
    return timestamp.tz_convert("UTC")


def filter_history(frame, start, end, symbols):
    frame = frame.copy()
    frame["Date"] = pd.to_datetime(frame["Date"], utc=True, format="mixed")
    if start is not None:
        frame = frame[frame["Date"] >= utc(start)]
    if end is not None:
        frame = frame[frame["Date"] <= utc(end)]
    if symbols is not None:
        frame = frame[frame["Symbol"].isin(symbols)]
    return frame.sort_values(["Date", "Symbol"]).reset_index(drop=True)


class HistoryProvider(ABC):
    @abstractmethod
    def load(self, start=None, end=None, symbols=None):
        """Return the common OHLCV columns with UTC Dates and inclusive bounds."""


class FileHistoryProvider(HistoryProvider):
    def __init__(self, path):
        self.path = path

    def load(self, start=None, end=None, symbols=None):
        frame = pd.read_csv(self.path, usecols=BAR_COLUMNS)
        return filter_history(frame, start, end, symbols)


def adjust_history(bars, actions, daily, interval):
    """Scale prices backward from each ex-date, keeping raw tables intact."""
    result = bars.copy().astype({name: float for name in [*PRICE_COLUMNS, "Volume"]})
    dates = pd.to_datetime(result["Date"], utc=True)
    sessions = dates.dt.date if interval == "day" else dates.dt.tz_convert(NY).dt.date
    daily_dates = pd.to_datetime(daily["Date"], utc=True).dt.date
    for (symbol, ex_date), events in actions.groupby(["Symbol", "ExDate"], sort=True):
        before = (result["Symbol"] == symbol) & (sessions < ex_date)
        if not before.any():
            continue
        factors = events.set_index("Type")["Value"]
        split = float(factors.get("SPLIT", 1))
        dividend = float(factors.get("DIVIDEND", 0))
        if not split > 0:
            raise ValueError("Split factor must be positive")
        price_factor = 1/split
        if dividend:
            previous = daily.loc[(daily["Symbol"] == symbol) & (daily_dates < ex_date)]
            if previous.empty:
                raise ValueError(f"Previous daily close missing for {symbol} on {ex_date}")
            previous_close = previous.sort_values("Date")["Close"].iloc[-1] / split
            if not 0 < dividend < previous_close:
                raise ValueError(f"Invalid dividend for {symbol} on {ex_date}")
            price_factor *= (previous_close-dividend)/previous_close
        result.loc[before, PRICE_COLUMNS] *= price_factor
        result.loc[before, "Volume"] *= split
    return result


class QuestDBHistoryProvider(HistoryProvider):
    def __init__(self, dsn, interval="day", adjusted=False):
        if interval not in {"day", "minute"}:
            raise ValueError("Use day or minute")
        self.dsn = dsn
        self.interval = interval
        self.adjusted = adjusted

    def load(self, start=None, end=None, symbols=None):
        import psycopg

        def fetch(table, sql_columns, names, src, since=None):
            clauses = ["source = %s"]
            args = [src]
            for symbol in symbols or ():
                args.append(symbol)
            if symbols:
                placeholders = ", ".join(["%s"]*len(symbols))
                clauses.append(f"symbol IN ({placeholders})")
            if since is not None:
                clauses.append("timestamp >= %s")
                args.append(utc(since).to_pydatetime().replace(tzinfo=None))
            if end is not None:
                clauses.append("timestamp <= %s")
                args.append(utc(end).to_pydatetime().replace(tzinfo=None))
            conditions = " AND ".join(clauses)
            cursor.execute(f"SELECT {sql_columns} FROM {table} WHERE {conditions}", args)
            return pd.DataFrame(cursor.fetchall(), columns=names)

        if symbols == []:
            return pd.DataFrame(columns=BAR_COLUMNS)
        with psycopg.connect(self.dsn) as conn, conn.cursor() as cursor:
            table = "equity_day_bars" if self.interval == "day" else "equity_minute_bars"
            src = "TIINGO" if self.interval == "day" else "ALPACA"
            bars = fetch(table, "timestamp, symbol, open, high, low, close, volume",
                         BAR_COLUMNS, src, start)
            if self.adjusted and not bars.empty:
                actions = fetch("equity_corporate_actions", "timestamp, symbol, type, value",
                                ["ExDate", "Symbol", "Type", "Value"], "TIINGO")
                actions["ExDate"] = pd.to_datetime(actions["ExDate"], utc=True).dt.date
                daily = fetch("equity_day_bars", "timestamp, symbol, close",
                              ["Date", "Symbol", "Close"], "TIINGO")
                bars = adjust_history(bars, actions, daily, self.interval)
        return filter_history(bars, start, end, symbols)
