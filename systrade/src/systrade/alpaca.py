"""Polling adapters for Alpaca stock bars and paper orders."""
from datetime import datetime, timezone
import logging
from time import sleep
from uuid import uuid4

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from systrade.broker import Broker
from systrade.data import Bar, BarData, ExecutionReport
from systrade.feed import Feed
from systrade.history import utc

NY = "America/New_York"


class AlpacaAPI:
    def __init__(self, key, secret, feed="iex"):
        self.session = requests.Session()
        self.session.headers.update({"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})
        retry = Retry(total=3, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504],
                      allowed_methods=["GET"])
        self.session.mount("https://", HTTPAdapter(max_retries=retry))
        self.feed = feed

    def request(self, path, *, data=False, params=None, order=None):
        host = "https://data.alpaca.markets" if data else "https://paper-api.alpaca.markets"
        if order is None:
            response = self.session.get(host+path, params=params, timeout=20)
        else:
            response = self.session.post(host+path, json=order, timeout=20)
        response.raise_for_status()
        return response.json()

    def bars(self, symbols, start, end, interval):
        params = {
            "symbols": ",".join(sorted(symbols)), "start": start.isoformat(),
            "end": end.isoformat(), "adjustment": "raw", "feed": self.feed,
            "timeframe": "1Min" if interval == "minute" else "1Day",
        }
        while True:
            result = self.request("/v2/stocks/bars", data=True, params=params)
            for symbol, records in (result.get("bars") or {}).items():
                for row in records:
                    yield symbol, row
            token = result.get("next_page_token")
            if not token:
                return
            params["page_token"] = token


class AlpacaLiveStockFeed(Feed):
    def __init__(self, api, interval="minute", sessions=2, between_polls=lambda: None):
        if interval not in {"minute", "day"} or sessions < 1:
            raise ValueError("Choose minute or day and at least one session")
        self.api = api
        self.interval = interval
        self.sessions = sessions
        self.between_polls = between_polls
        self.symbols = set()
        self.last_close = {}
        self.running = False

    def start(self):
        now = pd.Timestamp.now(tz=NY)
        calendar = self.api.request("/v2/calendar", params={
            "start": now.date().isoformat(), "end": (now+pd.Timedelta(days=21)).date().isoformat(),
        })
        slots = []
        for day in calendar:
            opening = utc(pd.Timestamp(f"{day['date']} {day['open']}", tz=NY))
            closing = utc(pd.Timestamp(f"{day['date']} {day['close']}", tz=NY))
            if closing <= now:
                continue
            if self.interval == "minute":
                bars = pd.date_range(opening, closing, freq="min", inclusive="left")
                slots.extend((bar, bar+pd.Timedelta(minutes=1)) for bar in bars
                             if bar+pd.Timedelta(minutes=1) > now)
            else:
                label = utc(pd.Timestamp(day["date"], tz=NY))
                slots.append((label, closing))
            if len({end.tz_convert(NY).date() for _, end in slots}) >= self.sessions:
                break
        if not slots:
            raise RuntimeError("No upcoming trading sessions returned by Alpaca")
        self.slots = iter(slots)
        self.running = True
        self.last_close.clear()
        self.seeded = False

    def stop(self):
        self.running = False

    def is_running(self):
        return self.running

    def subscribe(self, symbol):
        self.symbols.add(symbol)

    def next_data(self):
        slot = next(self.slots, None)
        if slot is None:
            for _ in range(6):
                self.between_polls()
                sleep(5)
            self.stop()
            return BarData()
        start, close = slot
        delay = pd.Timedelta(seconds=10 if self.interval == "minute" else 90)
        while self.running and pd.Timestamp.now(tz="UTC") < close + delay:
            self.between_polls()
            remaining = (close + delay - pd.Timestamp.now(tz="UTC")).total_seconds()
            sleep(min(5, max(remaining, 0)))
        if not self.running or not self.symbols:
            return BarData()

        if not getattr(self, "seeded", True):
            for symbol, row in self.api.bars(self.symbols, start - pd.Timedelta(days=7),
                                             start - pd.Timedelta(nanoseconds=1), "day"):
                self.last_close[symbol] = row["c"]
            self.seeded = True
        records = {symbol: row for symbol, row in self.api.bars(self.symbols, start, close, self.interval)
                   if utc(row["t"]) == start}
        data = BarData(as_of=close.to_pydatetime())
        for symbol in sorted(self.symbols):
            row = records.get(symbol)
            if row:
                bar = Bar(row["o"], row["h"], row["l"], row["c"], row["v"])
                self.last_close[symbol] = bar.close
                data[symbol] = bar
            elif symbol in self.last_close:
                price = self.last_close[symbol]
                data[symbol] = Bar(price, price, price, price, 0)
                logging.warning("Missing %s bar for %s at %s; carrying prior close",
                                self.interval, symbol, start)
        return data


class AlpacaBroker(Broker):
    """Turn cumulative order fills into one report per new fill increment."""
    terminal = {"filled", "canceled", "expired", "rejected", "replaced", "done_for_day"}

    def __init__(self, api, record=lambda event: None, allow_closed=False):
        self.api = api
        self.record = record
        self.allow_closed = allow_closed
        self.pending = {}
        self.reports = []

    def on_data(self, data):
        self.poll()

    def post_order(self, order):
        if order.quantity == 0:
            raise ValueError("Order quantity cannot be zero")
        if any(local.symbol == order.symbol for local, _, _ in self.pending.values()):
            return
        if not self.allow_closed and not self.api.request("/v2/clock")["is_open"]:
            return
        client_id = uuid4().hex
        body = {
            "symbol": order.symbol, "qty": str(abs(order.quantity)), "type": "market",
            "side": "buy" if order.quantity > 0 else "sell",
            "time_in_force": "day", "client_order_id": client_id,
        }
        try:
            remote = self.api.request("/v2/orders", order=body)
        except requests.HTTPError as error:
            if error.response is None or error.response.status_code not in {403, 422}:
                raise
            self.record({"event": "rejected", "symbol": order.symbol, "qty": order.quantity,
                         "timestamp": order.submit_time.isoformat(),
                         "status": error.response.status_code})
            return
        except (requests.ConnectionError, requests.Timeout):
            remote = self.api.request("/v2/orders:by_client_order_id",
                                      params={"client_order_id": client_id})
        self.pending[remote["id"]] = (order, 0.0, 0.0)
        self.record({"event": "submitted", "id": remote["id"], "symbol": order.symbol,
                     "qty": order.quantity, "timestamp": order.submit_time.isoformat()})

    def poll(self):
        for order_id, (order, prior_qty, prior_notional) in list(self.pending.items()):
            remote = self.api.request(f"/v2/orders/{order_id}")
            qty = float(remote["filled_qty"] or 0)
            notional = qty * float(remote["filled_avg_price"] or 0)
            if qty > prior_qty:
                sign = 1 if order.quantity > 0 else -1
                increment = qty - prior_qty
                price = (notional-prior_notional)/increment
                timestamp = remote.get("filled_at") or remote.get("updated_at")
                timestamp = utc(timestamp).to_pydatetime() if timestamp else datetime.now(timezone.utc)
                self.reports.append(ExecutionReport(
                    order, price, sign*increment, sign*qty, order.quantity-sign*qty, timestamp))
                self.record({"event": "fill", "id": order_id, "symbol": order.symbol,
                             "qty": sign*increment, "price": price, "timestamp": timestamp.isoformat()})
                self.pending[order_id] = (order, qty, notional)
            if remote["status"] in self.terminal:
                self.record({"event": remote["status"], "id": order_id, "symbol": order.symbol,
                             "timestamp": datetime.now(timezone.utc).isoformat()})
                del self.pending[order_id]

    def pop_latest(self):
        reports, self.reports = self.reports, []
        return reports
