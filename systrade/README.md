# Homework 8

[Paper trading results and comments](results/paper_summary.md) cover December 15 and 16. The notebooks in `example/` use synthetic data for offline demonstrations.

## Install and test

Use Python 3.12 or newer. From this directory run:

```sh
python -m pip install -e ".[test]"
python -m pytest
```

The package version is 0.0.2. The application lives in `app/` and imports the installed `systrade` package.

## Historical data

`HistoryProvider.load(start, end, symbols)` returns Date, Symbol, Open, High, Low, Close, and Volume, sorted by timestamp and symbol. Dates are UTC. Naive query timestamps are interpreted as UTC. Start and end are inclusive exact timestamps.

```python
from systrade import FileHistoryProvider, QuestDBHistoryProvider, HistoricalFeed

provider = FileHistoryProvider("example/replay_bars.csv")
feed = HistoricalFeed(provider, symbols=["NVDA"])

provider = QuestDBHistoryProvider(
    "host=localhost port=8812 dbname=qdb user=admin password=quest",
    interval="day", adjusted=True
)
bars = provider.load(start="2026-11-30T00:00:00Z",
                     end="2026-12-01T23:59:59Z", symbols=["NVDA"])
```

QuestDB uses the existing HW6 tables and schema. Minute queries select ALPACA bars; daily queries select TIINGO bars. Corporate actions are applied in memory. Splits divide earlier OHLC and multiply earlier volume. Dividends multiply earlier OHLC by (previous split-adjusted close minus dividend) / previous split-adjusted close. Raw reads are available with `adjusted=False`. The query's end bounds the actions used. Tiingo daily timestamps are session-date labels; minute timestamps are actual UTC instants converted to New York dates when matching an ex-date.

`HistoricalFeed` accepts either provider. `FileFeed` preserves the HW7 CSV interface. Daily and minute historical data use the same replay logic, with the bar interval determined by the input data. The notebooks in `example/` demonstrate both intervals, filtering, adjustments, and momentum replay.

## Paper application

Set `ALPACA_API_KEY` and `ALPACA_SECRET_KEY` in your shell using paper credentials. `ALPACA_DATA_FEED` defaults to `iex` and can select an entitled data feed. The broker endpoint is the Alpaca paper service.

```sh
python app/trade.py --symbol NVDA --interval minute --sessions 2 --out results
```

Use `--interval day` for completed daily bars. Minute bars are polled after each completed minute, daily bars after the session close. Exchange calendar sessions handle holidays, early closes and daylight saving. Missing bars use the previous close for OHLC and zero volume. The initial previous close is seeded from recent daily bars. Order updates are polled while waiting for bars. Each cumulative fill is converted into its new signed quantity and incremental fill price.

The momentum strategy buys whole shares affordable at the signal close after three strictly increasing closes, and sells the position after three strictly decreasing closes. The paper broker can reject a buy if the next execution price exceeds available cash. A pending order blocks another submission for the same symbol. Use a paper account containing cash or a long position in the selected symbol, and reconcile open orders before restarting.

Start before the market open to capture two full sessions. Each run creates a timestamped directory containing `run.json`, `orders.jsonl`, and `equity.csv`. Records are flushed during execution. The metadata records completed, interrupted or failed status and any pending orders. Review open orders after an interrupted run or ambiguous network failure.

## Docker

```sh
mkdir -p results
docker build -t hw8-momentum .
docker run -d --name hw8-momentum \
  -e ALPACA_API_KEY -e ALPACA_SECRET_KEY -e ALPACA_DATA_FEED \
  -v "$PWD/results:/app/results" \
  hw8-momentum --symbol NVDA --interval minute --sessions 2 --out /app/results
docker logs -f hw8-momentum
```

After the run, summarize the saved directory:

```sh
python app/summarize.py results/YOUR_RUN_DIRECTORY
```

Each dated folder in `results/` contains the order log, equity history, run metadata and daily summary.

## API references

[Alpaca bars](https://docs.alpaca.markets/us/reference/stockbars) and [Alpaca orders](https://docs.alpaca.markets/us/docs/working-with-orders).
