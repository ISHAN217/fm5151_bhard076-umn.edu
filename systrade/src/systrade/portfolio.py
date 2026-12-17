from abc import ABC, abstractmethod
from datetime import datetime
from typing import Optional, override

import pandas as pd

from systrade.data import BarData
from systrade.position import Position


class PortfolioActivity:
    """History of portfolio activity along with metrics"""

    def __init__(self, records: list[dict]) -> None:
        self._records = records
        self._df = pd.DataFrame.from_records(records)
        if not self._df.empty:
            self._df["timestamp"] = pd.to_datetime(self._df["timestamp"]).dt.as_unit(
                "us"
            )

    def total_return(self) -> float:
        """Total return on portfolio"""
        return self._df["value"].iloc[-1] / self._df["value"].iloc[0] - 1

    def equity_curve(self) -> pd.Series:
        """The total value of the portfolio at each point in time"""
        return self._df["value"]

    def df(self, condensed=True) -> pd.DataFrame:
        """Return all portfolio activity. If condensed, will keep individual
        position information packed in lists"""
        if condensed:
            result = self._df.copy()
        else:
            result = self._df.explode(
                ["symbols", "quantities", "prices", "asset_values"]
            )
        return result


class PortfolioView(ABC):
    """A read-only portfolio view"""

    @abstractmethod
    def cash(self) -> float:
        """Current cash balance"""

    @abstractmethod
    def asset_value(self) -> float:
        """Current market value of all assets"""

    @abstractmethod
    def asset_value_of(self, symbol: str) -> float:
        """Current market value of symbol"""

    @abstractmethod
    def value(self) -> float:
        """Current market value of assets + cash"""

    @abstractmethod
    def as_of(self) -> datetime:
        """As of timestamp"""

    @abstractmethod
    def is_invested(self) -> bool:
        """Whether portfolio currently has asset exposure"""

    @abstractmethod
    def is_invested_in(self, symbol: str) -> bool:
        """Whether portfolio is currently invested in symbol"""

    @abstractmethod
    def position(self, symbol) -> Position:
        """Return position in symbol"""

    @abstractmethod
    def activity(self) -> PortfolioActivity:
        """Return portfolio activity"""


class Portfolio(PortfolioView):
    _zero_tolerance = 1e-8

    def __init__(
        self,
        cash: float,
        current_positions: Optional[dict[str, Position]] = None,
        current_prices: Optional[BarData] = None,
    ) -> None:
        self._cash = cash
        self._current_positions = current_positions or {}
        self._current_prices = (
            current_prices if current_prices is not None else BarData()
        )
        self._portfolio_activity = list[dict]()

    @override
    def cash(self) -> float:
        return self._cash

    @override
    def asset_value(self) -> float:
        return sum(self.asset_value_of(symbol) for symbol in self._current_positions)

    @override
    def asset_value_of(self, symbol: str) -> float:
        position = self._current_positions.get(symbol)
        if position is None:
            raise ValueError(f"No position in {symbol}")
        bar = self._current_prices.get(symbol)
        if bar is None:
            raise RuntimeError(f"No current price for {symbol}")
        return position.value(bar.close)

    @override
    def value(self) -> float:
        return self.cash() + self.asset_value()

    @override
    def as_of(self) -> datetime:
        return self._current_prices.as_of

    @override
    def is_invested(self) -> bool:
        return bool(self._current_positions)

    @override
    def is_invested_in(self, symbol: str) -> bool:
        return symbol in self._current_positions

    @override
    def position(self, symbol) -> Position:
        position = self._current_positions.get(symbol)
        if position is None:
            raise ValueError(f"No position in {symbol}")
        return position

    @override
    def activity(self) -> PortfolioActivity:
        return PortfolioActivity(self._portfolio_activity)

    def on_data(self, data: BarData) -> None:
        """Cache latest data to use in calculating latest values"""
        merged = BarData(as_of=data.as_of)
        for symbol, bar in self._current_prices.bars():
            merged[symbol] = bar
        for symbol, bar in data.bars():
            merged[symbol] = bar
        self._current_prices = merged
        symbols = list(self._current_positions.keys())
        positions = list(self._current_positions.values())
        record = {}
        record["timestamp"] = self.as_of()
        record["cash"] = self.cash()
        record["symbols"] = symbols
        record["quantities"] = [p.qty for p in positions]
        record["prices"] = [merged[sym].close for sym in symbols]
        record["asset_values"] = [self.asset_value_of(sym) for sym in symbols]
        record["asset_value"] = self.asset_value()
        record["value"] = self.value()
        self._portfolio_activity.append(record)

    def on_fill(self, symbol: str, price: float, qty: float) -> None:
        """Update portfolio with a fill information (negative qty indicates
        sell). If a fill takes the quantity down to 0 (within tolerance) it
        should be removed from tracking"""

        self._cash -= price * qty
        position = self._current_positions.get(symbol)
        new_quantity = qty if position is None else position.qty + qty

        if abs(new_quantity) <= self._zero_tolerance:
            self._current_positions.pop(symbol, None)
        elif position is None:
            self._current_positions[symbol] = Position(symbol, new_quantity)
        else:
            position.qty = new_quantity
