"""Run momentum on Alpaca paper bars and save each observed account update."""
import argparse
import csv
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from systrade.alpaca import AlpacaAPI, AlpacaBroker, AlpacaLiveStockFeed
from systrade.engine import Engine
from systrade.momentum import MomentumStrategy
from systrade.position import Position


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", default="NVDA")
    parser.add_argument("--interval", choices=["minute", "day"], default="minute")
    parser.add_argument("--sessions", type=int, default=2)
    parser.add_argument("--out", type=Path, default=Path("results"))
    args = parser.parse_args()
    if args.sessions < 1:
        parser.error("--sessions must be positive")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run_dir = args.out / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    run_dir.mkdir(parents=True)
    api = AlpacaAPI(os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"],
                    os.getenv("ALPACA_DATA_FEED", "iex"))
    if api.request("/v2/orders", params={"status": "open"}):
        raise RuntimeError("Reconcile the paper account's open orders before starting")
    positions = {}
    for item in api.request("/v2/positions"):
        qty = float(item["qty"])
        if item["symbol"] != args.symbol or qty < 0:
            raise RuntimeError("Use a paper account holding cash or this long symbol only")
        positions[args.symbol] = Position(args.symbol, qty)
    account = api.request("/v2/account")
    cash = float(account["cash"])
    metadata = {"symbol": args.symbol, "interval": args.interval, "sessions": args.sessions,
                "started": datetime.now(timezone.utc).isoformat(), "status": "running"}
    (run_dir / "run.json").write_text(json.dumps(metadata, indent=2))

    with (run_dir / "orders.jsonl").open("a", buffering=1) as journal, \
            (run_dir / "equity.csv").open("w", newline="", buffering=1) as equity:
        writer = csv.DictWriter(equity, fieldnames=["timestamp", "cash", "quantity", "value"])
        writer.writeheader()
        def save_equity(portfolio):
            qty = portfolio.position(args.symbol).qty if portfolio.is_invested_in(args.symbol) else 0
            writer.writerow({"timestamp": portfolio.as_of().isoformat(), "cash": portfolio.cash(),
                             "quantity": qty, "value": portfolio.value()})
            equity.flush()

        broker = AlpacaBroker(api, lambda row: journal.write(json.dumps(row) + "\n"),
                              allow_closed=args.interval == "day")
        feed = AlpacaLiveStockFeed(api, args.interval, args.sessions, broker.poll)
        engine = Engine(feed, broker, MomentumStrategy(args.symbol), cash, positions,
                        on_bar=save_equity)
        try:
            engine.run()
            metadata["status"] = "completed"
        except KeyboardInterrupt:
            feed.stop()
            metadata["status"] = "interrupted"
        except Exception:
            metadata["status"] = "failed"
            logging.exception("Trading run failed")
            raise
        finally:
            metadata["ended"] = datetime.now(timezone.utc).isoformat()
            metadata["pending_order_ids"] = list(broker.pending)
            (run_dir / "run.json").write_text(json.dumps(metadata, indent=2))
            print("Paper records saved in", run_dir)


if __name__ == "__main__":
    main()
