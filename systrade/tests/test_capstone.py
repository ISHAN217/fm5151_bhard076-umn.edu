from datetime import date, datetime, timezone

import pandas as pd
import pytest

from systrade.alpaca import AlpacaBroker, AlpacaLiveStockFeed
from systrade.data import Order, OrderType
from systrade.feed import HistoricalFeed
from systrade.history import BAR_COLUMNS, FileHistoryProvider, adjust_history


def test_history_provider_filters_and_replays(tmp_path):
    rows = [
        ["2026-11-30T14:30:00Z", "NVDA", 101, 102, 100, 101, 1000],
        ["2026-11-30T14:31:00Z", "NVDA", 102, 103, 101, 103, 1000],
        ["2026-11-30T14:31:00Z", "MSFT", 99, 100, 99, 100, 500],
    ]
    path = tmp_path / "bars.csv"
    pd.DataFrame(rows, columns=BAR_COLUMNS).to_csv(path, index=False)
    provider = FileHistoryProvider(path)
    filtered = provider.load(start="2026-11-30T14:31:00Z", symbols=["NVDA"])
    assert len(filtered) == 1
    assert str(filtered["Date"].dt.tz) == "UTC"
    feed = HistoricalFeed(provider, symbols=["NVDA"])
    feed.subscribe("NVDA")
    feed.start()
    assert feed.next_data()["NVDA"].close == 101
    assert feed.next_data()["NVDA"].close == 103
    assert not feed.is_running()


@pytest.mark.parametrize("interval,dates", [
    ("day", ["2026-11-30T00:00:00Z", "2026-12-01T00:00:00Z"]),
    ("minute", ["2026-11-30T20:59:00Z", "2026-12-01T14:30:00Z"]),
])
def test_corporate_actions_only_change_pre_ex_date_bars(interval, dates):
    bars = pd.DataFrame([
        [dates[0], "NVDA", 124, 125, 124, 125, 100],
        [dates[1], "NVDA", 60, 60, 60, 60, 200],
    ], columns=BAR_COLUMNS)
    daily = pd.DataFrame([["2026-11-30T00:00:00Z", "NVDA", 125]],
                         columns=["Date", "Symbol", "Close"])
    ex_date = date(2026, 12, 1)
    actions = pd.DataFrame([[ex_date, "NVDA", "SPLIT", 2],
                            [ex_date, "NVDA", "DIVIDEND", 2.5]],
                           columns=["ExDate", "Symbol", "Type", "Value"])
    adjusted = adjust_history(bars, actions, daily, interval)
    assert adjusted["Close"].tolist() == pytest.approx([60, 60])
    assert adjusted["Volume"].tolist() == [200, 200]
    assert bars["Close"].tolist() == [125, 60]


def test_poll_feed_carries_forward_missing_minute(monkeypatch):
    class FakeAPI:
        def bars(self, symbols, start, end, interval):
            if start.minute == 30:
                yield "NVDA", {"t": start.isoformat(), "o": 10, "h": 12, "l": 9, "c": 11, "v": 100}

    monkeypatch.setattr("systrade.alpaca.sleep", lambda _: None)
    feed = AlpacaLiveStockFeed(FakeAPI())
    feed.running = True
    feed.slots = iter([
        (pd.Timestamp("2026-01-05T14:30Z"), pd.Timestamp("2026-01-05T14:31Z")),
        (pd.Timestamp("2026-01-05T14:31Z"), pd.Timestamp("2026-01-05T14:32Z")),
    ])
    feed.subscribe("NVDA")
    assert feed.next_data()["NVDA"].volume == 100
    next_bar = feed.next_data()["NVDA"]
    assert next_bar.open == next_bar.close == 11
    assert next_bar.volume == 0
    assert not feed.next_data()
    assert not feed.is_running()


def test_broker_reports_each_increment_once():
    class FakeAPI:
        updates = iter([(2, 10, "partially_filled"), (2, 10, "partially_filled"),
                        (5, 11.2, "filled")])

        def request(self, path, **kwargs):
            if "order" in kwargs:
                assert kwargs["order"]["side"] == "sell"
                return {"id": "paper-1"}
            qty, price, status = next(self.updates)
            return {"filled_qty": qty, "filled_avg_price": price, "status": status,
                    "updated_at": "2026-01-05T15:00:00Z"}

    logs = []
    broker = AlpacaBroker(FakeAPI(), logs.append, allow_closed=True)
    broker.post_order(Order("1", "NVDA", -5, OrderType.MARKET, datetime.now(timezone.utc)))
    broker.poll()
    assert [(r.last_quantity, r.last_price) for r in broker.pop_latest()] == [(-2, 10)]
    broker.poll()
    assert broker.pop_latest() == []
    broker.poll()
    report, = broker.pop_latest()
    assert report.last_quantity == -3
    assert report.last_price == pytest.approx(12)
    assert report.rem_quantity == 0
    assert not broker.pending
    assert [event["event"] for event in logs] == ["submitted", "fill", "fill", "filled"]


def test_questdb_provider_uses_query_bounds_and_returns_common_columns(monkeypatch):
    from contextlib import nullcontext
    import sys
    from types import SimpleNamespace

    from systrade.history import QuestDBHistoryProvider

    queries = []

    class Cursor:
        def execute(self, sql, args):
            queries.append((sql, args))

        def fetchall(self):
            return [(datetime(2026, 1, 5, 14, 30), "NVDA", 100, 103, 99, 101, 200)]

    connection = SimpleNamespace(cursor=lambda: nullcontext(Cursor()))
    monkeypatch.setitem(sys.modules, "psycopg",
                        SimpleNamespace(connect=lambda dsn: nullcontext(connection)))
    provider = QuestDBHistoryProvider("fixture", interval="minute")
    bars = provider.load(start="2026-01-05T14:30Z", end="2026-01-05T20:00Z",
                         symbols=["NVDA"])
    assert list(bars.columns) == BAR_COLUMNS
    assert str(bars["Date"].dt.tz) == "UTC"
    sql, args = queries[0]
    assert "FROM equity_minute_bars" in sql
    assert "NVDA" not in sql
    assert args == ["ALPACA", "NVDA", datetime(2026, 1, 5, 14, 30),
                    datetime(2026, 1, 5, 20)]


def test_historical_feed_uses_any_provider():
    from systrade.history import HistoryProvider

    class MemoryHistory(HistoryProvider):
        def load(self, start=None, end=None, symbols=None):
            return pd.DataFrame([[pd.Timestamp("2026-01-05T14:30Z"), "NVDA", 1, 2, 1, 2, 10]],
                                columns=BAR_COLUMNS)

    feed = HistoricalFeed(MemoryHistory())
    feed.subscribe("NVDA")
    feed.start()
    assert feed.next_data()["NVDA"].close == 2
    assert not feed.is_running()


def test_poll_feed_accepts_daily_bar_and_marks_it_at_close():
    class FakeAPI:
        def bars(self, symbols, start, end, interval):
            assert interval == "day"
            yield "NVDA", {"t": "2026-01-05T05:00:00Z", "o": 10, "h": 12,
                            "l": 9, "c": 11, "v": 100}

    feed = AlpacaLiveStockFeed(FakeAPI(), interval="day")
    feed.running = True
    feed.slots = iter([(pd.Timestamp("2026-01-05T05:00Z"), pd.Timestamp("2026-01-05T21:00Z"))])
    feed.subscribe("NVDA")
    data = feed.next_data()
    assert data.as_of == pd.Timestamp("2026-01-05T21:00Z")
    assert data["NVDA"].close == 11


def test_live_feed_seeds_first_missing_bar():
    class FakeAPI:
        def bars(self, symbols, start, end, interval):
            if interval == "day":
                yield "NVDA", {"t": "2026-01-02T05:00:00Z", "c": 42}

    feed = AlpacaLiveStockFeed(FakeAPI())
    feed.seeded = False
    feed.running = True
    feed.slots = iter([(pd.Timestamp("2026-01-05T14:30Z"), pd.Timestamp("2026-01-05T14:31Z"))])
    feed.subscribe("NVDA")
    bar = feed.next_data()["NVDA"]
    assert bar.open == bar.high == bar.low == bar.close == 42
    assert bar.volume == 0


def test_portfolio_keeps_last_price_for_missing_symbol():
    from systrade.data import Bar, BarData
    from systrade.portfolio import Portfolio

    portfolio = Portfolio(100)
    portfolio.on_fill("NVDA", 10, 2)
    first = BarData(as_of=datetime(2026, 1, 5, tzinfo=timezone.utc))
    first["NVDA"] = Bar(close=12)
    portfolio.on_data(first)
    second = BarData(as_of=datetime(2026, 1, 6, tzinfo=timezone.utc))
    second["MSFT"] = Bar(close=100)
    portfolio.on_data(second)
    assert portfolio.value() == 104


def test_broker_recovers_timeout_by_client_id():
    import requests

    class FakeAPI:
        def request(self, path, **kwargs):
            if "order" in kwargs:
                self.client_id = kwargs["order"]["client_order_id"]
                raise requests.Timeout("Response lost")
            assert path == "/v2/orders:by_client_order_id"
            assert kwargs["params"]["client_order_id"] == self.client_id
            return {"id": "recovered"}

    broker = AlpacaBroker(FakeAPI(), allow_closed=True)
    broker.post_order(Order("1", "NVDA", 2, OrderType.MARKET, datetime.now(timezone.utc)))
    assert list(broker.pending) == ["recovered"]


def test_pagination_uses_all_pages_and_correct_timeframe():
    from systrade.alpaca import AlpacaAPI

    class Pages(AlpacaAPI):
        def __init__(self):
            self.feed = "iex"
            self.calls = 0

        def request(self, path, **kwargs):
            self.calls += 1
            assert kwargs["params"]["timeframe"] == "1Min"
            if self.calls == 1:
                return {"bars": {"NVDA": [{"t": "2026-01-05T14:30Z"}]}, "next_page_token": "next"}
            assert kwargs["params"]["page_token"] == "next"
            return {"bars": {"MSFT": [{"t": "2026-01-05T14:30Z"}]}, "next_page_token": None}

    api = Pages()
    rows = list(api.bars(["NVDA", "MSFT"], pd.Timestamp("2026-01-05T14:30Z"),
                         pd.Timestamp("2026-01-05T14:31Z"), "minute"))
    assert [symbol for symbol, row in rows] == ["NVDA", "MSFT"]


def test_application_entry_point_saves_replay_execution_records(monkeypatch, tmp_path):
    import importlib.util
    import json
    import sys
    from pathlib import Path
    from systrade.data import Bar, BarData

    module_path = Path(__file__).parents[1] / "app" / "trade.py"
    spec = importlib.util.spec_from_file_location("paper_application", module_path)
    application = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(application)

    class PaperFixture:
        def __init__(self, *args):
            self.orders = {}

        def request(self, path, **kwargs):
            if path == "/v2/positions":
                return []
            if path == "/v2/account":
                return {"cash": "1000"}
            if path == "/v2/clock":
                return {"is_open": True}
            if path == "/v2/orders":
                if "order" not in kwargs:
                    return []
                order_id = str(len(self.orders) + 1)
                self.orders[order_id] = kwargs["order"]
                return {"id": order_id}
            order = self.orders[path.rsplit("/", 1)[-1]]
            return {"filled_qty": order["qty"], "filled_avg_price": 12,
                    "status": "filled", "updated_at": "2026-01-05T15:00:00Z"}

    class BarFixture:
        def __init__(self, api, interval, sessions, callback):
            self.index = 0
            self.closes = [10, 11, 12, 13, 12, 11, 10]

        def start(self):
            pass

        def subscribe(self, symbol):
            pass

        def stop(self):
            self.index = len(self.closes)

        def is_running(self):
            return self.index < len(self.closes)

        def next_data(self):
            result = BarData(as_of=pd.Timestamp("2026-01-05T14:30Z") + pd.Timedelta(minutes=self.index))
            result["NVDA"] = Bar(open=12, high=13, low=10, close=self.closes[self.index], volume=100)
            self.index += 1
            return result

    monkeypatch.setattr(application, "AlpacaAPI", PaperFixture)
    monkeypatch.setattr(application, "AlpacaLiveStockFeed", BarFixture)
    monkeypatch.setenv("ALPACA_API_KEY", "test-fixture")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "test-fixture")
    monkeypatch.setattr(sys, "argv", ["trade.py", "--out", str(tmp_path)])
    application.main()
    run_dir, = tmp_path.iterdir()
    assert len(pd.read_csv(run_dir / "equity.csv")) == 7
    events = [json.loads(line) for line in (run_dir / "orders.jsonl").read_text().splitlines()]
    assert sum(event["event"] == "fill" for event in events) == 2
    assert json.loads((run_dir / "run.json").read_text())["status"] == "completed"
