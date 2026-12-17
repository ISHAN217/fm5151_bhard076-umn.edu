"""Long-only strategy using the last three closes."""
from collections import deque

from systrade.strategy import Strategy


class MomentumStrategy(Strategy):
    def __init__(self, symbol: str):
        super().__init__()
        self.symbol = symbol
        self.closes = deque(maxlen=3)

    def on_start(self):
        self.closes.clear()
        self.subscribe(self.symbol)

    def on_data(self, data):
        bar = data.get(self.symbol)
        if bar is None:
            return
        self.closes.append(bar.close)
        if len(self.closes) < 3:
            return

        old, prior, current = self.closes
        invested = self.portfolio.is_invested_in(self.symbol)
        if old < prior < current and not invested:
            shares = int(self.portfolio.cash() / current)
            if shares > 0:
                self.post_market_order(self.symbol, shares)
        elif old > prior > current and invested:
            self.post_market_order(self.symbol, -self.portfolio.position(self.symbol).qty)

    def on_execution(self, report):
        pass
