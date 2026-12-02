# market-watch

Daily closing prices for FX, equity indices, rates, commodities and crypto, kept as CSV.

- `scripts/fetch_prices.py`: fetches daily bars from Yahoo Finance via yfinance. The first run backfills about 10 years; later runs fetch the last three weeks and merge.
- `data/daily/<NAME>.csv`: one file per market (`date,open,high,low,close,volume`).
- `data/latest.md`: one table of the latest close with 1/5/20-day change and position in the 52-week range.
- `data/status.json`: which symbols were fetched in the last run.
- `data/predictions.csv`: ledger of YouTube commentators' predictions, one per row. Claude appends rows; nothing is deleted.
- `scripts/judge_predictions.py`: settles numeric and direction predictions against the daily highs, lows and closes, then writes `data/judged_recent.md`, `data/open_predictions.md` and `data/channel_stats.md`. Word-only views stay open for Claude to judge.

Runs each morning at 06:13, 07:13 and 08:13 JST, with backups at 10:13 and 13:13 JST, from GitHub Actions (`.github/workflows/fetch.yml`). To add a market, add a line to `SYMBOLS` in the script.

The data is for personal study and demo-account verification only. It is not investment advice.
