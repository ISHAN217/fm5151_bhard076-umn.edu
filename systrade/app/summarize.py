"""Summarize one saved Alpaca paper run."""
import argparse
import json
from pathlib import Path

import pandas as pd


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    equity = pd.read_csv(args.run / "equity.csv")
    if equity.empty:
        raise ValueError("No recorded bars to summarize")
    equity["timestamp"] = pd.to_datetime(equity["timestamp"], utc=True)
    days = equity["timestamp"].dt.tz_convert("America/New_York").dt.date
    summary = equity.groupby(days)["value"].agg(["first", "last", "min", "max"])
    events = [json.loads(line) for line in (args.run / "orders.jsonl").read_text().splitlines() if line]
    fills = sum(event.get("event") == "fill" for event in events)
    metadata = json.loads((args.run / "run.json").read_text())
    change = equity["value"].iloc[-1] - equity["value"].iloc[0]
    drawdown = (equity["value"] / equity["value"].cummax() - 1).min()
    summary.to_csv(args.run / "daily_summary.csv")
    text = (f"Observed trading sessions: {len(summary)}. Run status: {metadata['status']}.\n"
            f"Recorded fill increments: {fills}. Marked portfolio P&L: ${change:,.2f}.\n"
            f"Maximum marked drawdown: {drawdown:.2%}.\n"
            "The strategy buys after three rising closes and exits after three falling closes. "
            "These results reflect the recorded paper fills and prices over this run.\n")
    if len(summary) < 2 or metadata["status"] != "completed" or metadata["pending_order_ids"]:
        text += "The run needs review before it is used as the two-session homework result.\n"
    (args.run / "comments.txt").write_text(text)
    print(summary.to_string())
    print(text)


if __name__ == "__main__":
    main()
