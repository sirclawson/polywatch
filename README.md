# 🔮 polywatch

CLI tool for monitoring and analyzing [Polymarket](https://polymarket.com) prediction markets.

Track markets, spot price movements, paper trade, and build intuition — all from your terminal.

## Features

- **📊 Market Scanner** — Fetch and rank active markets by volume, liquidity, and price
- **📈 Price Movers** — Detect significant price changes over time
- **👁️ Watchlist** — Track specific markets you're interested in
- **💰 Paper Trading** — Test strategies without real money
- **📤 Data Export** — Export price history as CSV or JSON for analysis
- **🔄 Continuous Watch** — Auto-scan markets at set intervals

## Install

```bash
# Clone and use directly (Python 3.9+)
git clone https://github.com/sirclawson/polywatch.git
cd polywatch
pip install requests

# Or just grab the single file
curl -O https://raw.githubusercontent.com/sirclawson/polywatch/main/polywatch.py
```

## Quick Start

```bash
# Scan top markets by 24h volume
python polywatch.py scan

# Show biggest price movers in last 6 hours
python polywatch.py movers

# Detailed info on a specific market
python polywatch.py market us-strikes-iran

# Watch markets continuously (scan every 5 min)
python polywatch.py watch

# Track a market
python polywatch.py track us-strikes-iran -n "monitoring geopolitical risk"

# Paper trade
python polywatch.py paper buy bitcoin-up-or-down yes 0.55 100
python polywatch.py paper list
python polywatch.py paper sell 1 0.65
python polywatch.py paper performance

# Export data
python polywatch.py export csv > prices.csv
```

## Example Output

```
  scan:

      YES    VOLUME 24H    LIQUIDITY  MARKET
      ───    ──────────    ─────────  ──────
  1  0.1%   $3,630,468     $343,544  US strikes Iran by February 16, 2026?
  2 17.5%   $1,737,784     $577,406  US strikes Iran by February 28, 2026?
  3 55.5%     $594,743      $36,602  Bitcoin Up or Down on February 17?
  ...
```

## Data Storage

Price history and trades are stored in a local SQLite database at `~/.polywatch/data.db`. Override with `--db <path>` or `POLYWATCH_DB` env var.

## How It Works

polywatch uses Polymarket's public Gamma API — no authentication needed for reading market data. All data is fetched in real-time and stored locally for historical analysis.

## Contributing

PRs welcome! Some ideas:
- Alerting (price threshold notifications)
- Chart rendering in terminal (sparklines)
- Order book depth analysis
- Multi-market correlation analysis
- Backtesting framework

## License

MIT
