from systrade.broker import Broker
from systrade.feed import Feed
from systrade.portfolio import Portfolio, PortfolioView
from systrade.position import Position
from systrade.strategy import Strategy


class Engine:
    """Orchestrator for the different components"""

    def __init__(
        self, feed: Feed, broker: Broker, strategy: Strategy, cash: float,
        positions: dict[str, Position] | None = None, on_bar=None
    ) -> None:
        self._feed = feed
        self._broker = broker
        self._strategy = strategy
        self._on_bar = on_bar
        self._portfolio = Portfolio(cash, current_positions=positions)

    def run(self) -> None:
        """Run the strategy"""
        self._strategy.setup_context(
            self._feed.subscribe, self._broker.post_order, self._portfolio
        )

        self._feed.start()
        self._strategy.on_start()
        while self._feed.is_running():
            data = self._feed.next_data()
            if data:
                self._strategy.current_time = data.as_of

            self._broker.on_data(data)
            exec_reports = self._broker.pop_latest()
            for report in exec_reports:
                self._portfolio.on_fill(
                    report.order.symbol,
                    price=report.last_price,
                    qty=report.last_quantity,
                )
                self._strategy.on_execution(report)

            if not data:
                continue
            self._portfolio.on_data(data)
            if self._on_bar is not None:
                self._on_bar(self._portfolio)
            self._strategy.on_data(data)

    @property
    def portfolio(self) -> PortfolioView:
        return self._portfolio
