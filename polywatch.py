#!/usr/bin/env python3
"""
polywatch — CLI tool for monitoring and analyzing Polymarket prediction markets.

Usage:
    polywatch scan              Fetch and display top markets
    polywatch watch             Continuously monitor markets (scan every N minutes)
    polywatch movers [hours]    Show markets with biggest price changes
    polywatch market <slug>     Show detailed info for a specific market
    polywatch track <slug>      Add a market to your watchlist
    polywatch watchlist         Show tracked markets with current prices
    polywatch paper buy <slug> <side> <price> <shares>   Paper trade: buy
    polywatch paper sell <trade_id> <price>               Paper trade: sell
    polywatch paper list        Show open paper trades
    polywatch paper performance Show paper trading stats
    polywatch export [format]   Export price history (csv/json)
"""

import argparse
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timedelta

import requests

__version__ = "0.1.0"

DEFAULT_DB = os.path.expanduser("~/.polywatch/data.db")
GAMMA_API = "https://gamma-api.polymarket.com"


def get_db(path=None):
    db_path = path or os.environ.get("POLYWATCH_DB", DEFAULT_DB)
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    _init_db(conn)
    return conn


def _init_db(conn):
    c = conn.cursor()
    c.executescript("""
        CREATE TABLE IF NOT EXISTS markets (
            id TEXT PRIMARY KEY,
            question TEXT,
            slug TEXT,
            outcomes TEXT,
            outcome_prices TEXT,
            volume REAL,
            volume_24h REAL,
            liquidity REAL,
            end_date TEXT,
            created_at TEXT,
            updated_at TEXT,
            clob_token_ids TEXT,
            min_tick_size REAL,
            last_scanned TEXT
        );
        CREATE TABLE IF NOT EXISTS price_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            market_id TEXT,
            yes_price REAL,
            no_price REAL,
            volume_24h REAL,
            liquidity REAL,
            recorded_at TEXT
        );
        CREATE TABLE IF NOT EXISTS watchlist (
            market_id TEXT PRIMARY KEY,
            added_at TEXT,
            notes TEXT
        );
        CREATE TABLE IF NOT EXISTS paper_trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            market_id TEXT,
            question TEXT,
            side TEXT,
            entry_price REAL,
            shares REAL,
            entry_time TEXT,
            exit_price REAL,
            exit_time TEXT,
            outcome TEXT,
            pnl REAL,
            notes TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_ph_market ON price_history(market_id);
        CREATE INDEX IF NOT EXISTS idx_ph_time ON price_history(recorded_at);
    """)
    conn.commit()


def fetch_markets(limit=50):
    resp = requests.get(f"{GAMMA_API}/markets", params={
        "active": "true", "closed": "false",
        "order": "volume24hr", "ascending": "false",
        "limit": limit
    }, timeout=15)
    resp.raise_for_status()
    return resp.json()


def store_markets(conn, markets):
    now = datetime.utcnow().isoformat()
    c = conn.cursor()
    for m in markets:
        prices = m.get("outcomePrices", "[]")
        c.execute("""INSERT OR REPLACE INTO markets
            (id, question, slug, outcomes, outcome_prices, volume, volume_24h,
             liquidity, end_date, created_at, updated_at, clob_token_ids,
             min_tick_size, last_scanned)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (m.get("id"), m.get("question"), m.get("slug"),
             m.get("outcomes", "[]"), prices,
             m.get("volumeNum", 0), m.get("volume24hr", 0),
             m.get("liquidityNum", 0), m.get("endDate"),
             m.get("createdAt"), m.get("updatedAt"),
             m.get("clobTokenIds", "[]"),
             m.get("orderPriceMinTickSize", 0.01), now))
        try:
            pl = json.loads(prices) if isinstance(prices, str) else prices
            yp = float(pl[0]) if pl else 0
            np_ = float(pl[1]) if len(pl) > 1 else 0
        except (json.JSONDecodeError, ValueError, IndexError):
            yp, np_ = 0, 0
        c.execute("""INSERT INTO price_history
            (market_id, yes_price, no_price, volume_24h, liquidity, recorded_at)
            VALUES (?,?,?,?,?,?)""",
            (m.get("id"), yp, np_, m.get("volume24hr", 0), m.get("liquidityNum", 0), now))
    conn.commit()


# ─── Commands ───────────────────────────────────────────────────────

def cmd_scan(args):
    conn = get_db(args.db)
    markets = fetch_markets(args.limit)
    store_markets(conn, markets)

    print(f"\n{'':>3} {'YES':>6}  {'VOLUME 24H':>12}  {'LIQUIDITY':>12}  MARKET")
    print(f"{'':>3} {'───':>6}  {'──────────':>12}  {'─────────':>12}  {'──────'}")

    for i, m in enumerate(markets[:args.limit], 1):
        try:
            pl = json.loads(m.get("outcomePrices", "[]"))
            yp = float(pl[0])
        except (json.JSONDecodeError, ValueError, IndexError):
            yp = 0
        vol = m.get("volume24hr", 0)
        liq = m.get("liquidityNum", 0)
        q = m.get("question", "?")[:60]

        color = ""
        reset = ""
        if sys.stdout.isatty():
            if yp >= 0.7:
                color, reset = "\033[32m", "\033[0m"
            elif yp <= 0.3:
                color, reset = "\033[31m", "\033[0m"
            elif 0.4 <= yp <= 0.6:
                color, reset = "\033[33m", "\033[0m"

        print(f"{i:>3} {color}{yp:>5.1%}{reset}  ${vol:>11,.0f}  ${liq:>11,.0f}  {q}")

    print(f"\n  {len(markets)} markets scanned. Data stored in {args.db or DEFAULT_DB}")
    conn.close()


def cmd_movers(args):
    conn = get_db(args.db)
    # Refresh data first
    markets = fetch_markets(50)
    store_markets(conn, markets)

    cutoff = (datetime.utcnow() - timedelta(hours=args.hours)).isoformat()
    c = conn.cursor()

    # Get latest and earliest prices in window
    c.execute("""
        WITH latest AS (
            SELECT market_id, yes_price, recorded_at,
                ROW_NUMBER() OVER (PARTITION BY market_id ORDER BY recorded_at DESC) rn
            FROM price_history
        ),
        earliest AS (
            SELECT market_id, yes_price, recorded_at,
                ROW_NUMBER() OVER (PARTITION BY market_id ORDER BY recorded_at ASC) rn
            FROM price_history WHERE recorded_at >= ?
        )
        SELECT l.market_id, m.question,
               e.yes_price as old_price, l.yes_price as new_price,
               l.yes_price - e.yes_price as change,
               m.volume_24h
        FROM latest l
        JOIN earliest e ON l.market_id = e.market_id AND e.rn = 1
        JOIN markets m ON m.id = l.market_id
        WHERE l.rn = 1 AND ABS(l.yes_price - e.yes_price) >= ?
        AND m.volume_24h > 10000
        ORDER BY ABS(l.yes_price - e.yes_price) DESC
        LIMIT 20
    """, (cutoff, args.min_change))

    rows = c.fetchall()
    if not rows:
        print(f"\nNo significant movers in the last {args.hours}h (need more data points)")
        print("Run 'polywatch scan' periodically to build price history.")
        conn.close()
        return

    print(f"\n  Price movers (last {args.hours}h, >{args.min_change:.0%} change):\n")
    print(f"  {'CHG':>7}  {'NOW':>6}  {'WAS':>6}  {'VOL 24H':>12}  MARKET")
    print(f"  {'───':>7}  {'───':>6}  {'───':>6}  {'───────':>12}  {'──────'}")

    for r in rows:
        arrow = "📈" if r["change"] > 0 else "📉"
        q = r["question"][:55] if r["question"] else "?"
        print(f"  {arrow}{r['change']:>+5.1%}  {r['new_price']:>5.1%}  {r['old_price']:>5.1%}  ${r['volume_24h']:>11,.0f}  {q}")

    conn.close()


def cmd_market(args):
    conn = get_db(args.db)
    c = conn.cursor()
    c.execute("SELECT * FROM markets WHERE slug LIKE ? OR id = ?",
              (f"%{args.slug}%", args.slug))
    row = c.fetchone()
    if not row:
        print(f"Market not found: {args.slug}")
        print("Try running 'polywatch scan' first.")
        conn.close()
        return

    prices = json.loads(row["outcome_prices"])
    outcomes = json.loads(row["outcomes"])

    print(f"\n  {row['question']}")
    print(f"  {'─' * len(row['question'])}")
    for i, (outcome, price) in enumerate(zip(outcomes, prices)):
        print(f"  {outcome}: {float(price):.1%}")
    print(f"\n  Volume (total): ${row['volume']:>,.0f}")
    print(f"  Volume (24h):   ${row['volume_24h']:>,.0f}")
    print(f"  Liquidity:      ${row['liquidity']:>,.0f}")
    print(f"  End date:       {row['end_date']}")
    print(f"  Slug:           {row['slug']}")
    print(f"  URL:            https://polymarket.com/event/{row['slug']}")

    # Price history
    c.execute("""SELECT yes_price, recorded_at FROM price_history
        WHERE market_id = ? ORDER BY recorded_at DESC LIMIT 10""", (row["id"],))
    history = c.fetchall()
    if len(history) > 1:
        print(f"\n  Recent price history:")
        for h in reversed(history):
            print(f"    {h['recorded_at'][:16]}  {h['yes_price']:.1%}")

    conn.close()


def cmd_track(args):
    conn = get_db(args.db)
    c = conn.cursor()
    c.execute("SELECT id, question FROM markets WHERE slug LIKE ?", (f"%{args.slug}%",))
    row = c.fetchone()
    if not row:
        print(f"Market not found. Run 'polywatch scan' first.")
        conn.close()
        return
    c.execute("INSERT OR REPLACE INTO watchlist (market_id, added_at, notes) VALUES (?,?,?)",
              (row["id"], datetime.utcnow().isoformat(), args.notes or ""))
    conn.commit()
    print(f"  ✓ Tracking: {row['question'][:70]}")
    conn.close()


def cmd_watchlist(args):
    conn = get_db(args.db)
    c = conn.cursor()
    c.execute("""SELECT w.market_id, m.question, m.outcome_prices, m.volume_24h, m.liquidity, w.notes
        FROM watchlist w JOIN markets m ON m.id = w.market_id""")
    rows = c.fetchall()
    if not rows:
        print("  Watchlist is empty. Use 'polywatch track <slug>' to add markets.")
        conn.close()
        return

    print(f"\n  {'YES':>6}  {'VOL 24H':>12}  MARKET")
    print(f"  {'───':>6}  {'───────':>12}  {'──────'}")
    for r in rows:
        prices = json.loads(r["outcome_prices"])
        yp = float(prices[0]) if prices else 0
        print(f"  {yp:>5.1%}  ${r['volume_24h']:>11,.0f}  {r['question'][:60]}")
        if r["notes"]:
            print(f"         Note: {r['notes']}")
    conn.close()


def cmd_paper(args):
    conn = get_db(args.db)
    c = conn.cursor()

    if args.paper_action == "buy":
        c.execute("SELECT id, question FROM markets WHERE slug LIKE ?", (f"%{args.slug}%",))
        row = c.fetchone()
        if not row:
            print("Market not found. Run 'polywatch scan' first.")
            conn.close()
            return
        c.execute("""INSERT INTO paper_trades
            (market_id, question, side, entry_price, shares, entry_time, notes)
            VALUES (?,?,?,?,?,?,?)""",
            (row["id"], row["question"], args.side, args.price, args.shares,
             datetime.utcnow().isoformat(), ""))
        conn.commit()
        cost = args.price * args.shares
        print(f"  ✓ Paper trade #{c.lastrowid}: {args.side.upper()} {args.shares:.0f} shares @ ${args.price:.3f}")
        print(f"    Market: {row['question'][:60]}")
        print(f"    Cost: ${cost:.2f} | Max profit: ${args.shares - cost:.2f}")

    elif args.paper_action == "sell":
        c.execute("SELECT * FROM paper_trades WHERE id = ? AND exit_price IS NULL", (args.trade_id,))
        row = c.fetchone()
        if not row:
            print(f"Open trade #{args.trade_id} not found.")
            conn.close()
            return
        pnl = (args.price - row["entry_price"]) * row["shares"]
        if row["side"].lower() == "no":
            pnl = -pnl
        c.execute("UPDATE paper_trades SET exit_price=?, exit_time=?, pnl=? WHERE id=?",
                  (args.price, datetime.utcnow().isoformat(), round(pnl, 4), args.trade_id))
        conn.commit()
        emoji = "✅" if pnl > 0 else "❌"
        print(f"  {emoji} Closed trade #{args.trade_id}: P&L ${pnl:+.2f}")

    elif args.paper_action == "list":
        c.execute("SELECT * FROM paper_trades WHERE exit_price IS NULL")
        rows = c.fetchall()
        if not rows:
            print("  No open paper trades.")
        else:
            print(f"\n  {'ID':>4}  {'SIDE':>4}  {'ENTRY':>6}  {'SHARES':>7}  MARKET")
            print(f"  {'──':>4}  {'────':>4}  {'─────':>6}  {'──────':>7}  {'──────'}")
            for r in rows:
                print(f"  #{r['id']:<3}  {r['side']:>4}  {r['entry_price']:>5.3f}  {r['shares']:>7.0f}  {r['question'][:50]}")

    elif args.paper_action == "performance":
        c.execute("""SELECT COUNT(*) total,
            SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) wins,
            SUM(CASE WHEN pnl <= 0 THEN 1 ELSE 0 END) losses,
            SUM(pnl) total_pnl,
            AVG(pnl) avg_pnl,
            MAX(pnl) best,
            MIN(pnl) worst
            FROM paper_trades WHERE exit_price IS NOT NULL""")
        r = c.fetchone()
        if not r["total"]:
            print("  No closed trades yet.")
        else:
            wr = (r["wins"] or 0) / max(r["total"], 1) * 100
            print(f"\n  Paper Trading Performance")
            print(f"  {'─' * 30}")
            print(f"  Closed trades:  {r['total']}")
            print(f"  Win rate:       {wr:.1f}%")
            print(f"  Total P&L:      ${r['total_pnl'] or 0:+.2f}")
            print(f"  Avg P&L:        ${r['avg_pnl'] or 0:+.2f}")
            print(f"  Best trade:     ${r['best'] or 0:+.2f}")
            print(f"  Worst trade:    ${r['worst'] or 0:+.2f}")

    conn.close()


def cmd_watch(args):
    print(f"  Watching markets every {args.interval}m. Press Ctrl+C to stop.\n")
    try:
        while True:
            conn = get_db(args.db)
            markets = fetch_markets(args.limit)
            store_markets(conn, markets)
            ts = datetime.now().strftime("%H:%M:%S")
            print(f"  [{ts}] Scanned {len(markets)} markets", end="")

            # Check for movers since last scan
            cutoff = (datetime.utcnow() - timedelta(minutes=args.interval * 2)).isoformat()
            c = conn.cursor()
            c.execute("""
                WITH latest AS (
                    SELECT market_id, yes_price,
                        ROW_NUMBER() OVER (PARTITION BY market_id ORDER BY recorded_at DESC) rn
                    FROM price_history
                ),
                prev AS (
                    SELECT market_id, yes_price,
                        ROW_NUMBER() OVER (PARTITION BY market_id ORDER BY recorded_at DESC) rn
                    FROM price_history WHERE recorded_at < ?
                )
                SELECT l.market_id, m.question, l.yes_price - p.yes_price as change
                FROM latest l
                JOIN prev p ON l.market_id = p.market_id AND p.rn = 1
                JOIN markets m ON m.id = l.market_id
                WHERE l.rn = 1 AND ABS(l.yes_price - p.yes_price) >= 0.02
                ORDER BY ABS(l.yes_price - p.yes_price) DESC LIMIT 3
            """, (cutoff,))
            movers = c.fetchall()
            if movers:
                print(" | Movers:", end="")
                for mv in movers:
                    arrow = "↑" if mv["change"] > 0 else "↓"
                    print(f" {arrow}{abs(mv['change']):.1%} {mv['question'][:30]}", end="")
            print()
            conn.close()
            time.sleep(args.interval * 60)
    except KeyboardInterrupt:
        print("\n  Stopped.")


def cmd_export(args):
    conn = get_db(args.db)
    c = conn.cursor()
    c.execute("""SELECT ph.market_id, m.question, m.slug, ph.yes_price, ph.no_price,
        ph.volume_24h, ph.liquidity, ph.recorded_at
        FROM price_history ph JOIN markets m ON m.id = ph.market_id
        ORDER BY ph.recorded_at""")
    rows = c.fetchall()

    if args.format == "csv":
        print("market_id,question,slug,yes_price,no_price,volume_24h,liquidity,recorded_at")
        for r in rows:
            q = r["question"].replace('"', '""') if r["question"] else ""
            print(f'{r["market_id"]},"{q}",{r["slug"]},{r["yes_price"]},{r["no_price"]},{r["volume_24h"]},{r["liquidity"]},{r["recorded_at"]}')
    else:
        data = [dict(r) for r in rows]
        print(json.dumps(data, indent=2))

    conn.close()


def main():
    parser = argparse.ArgumentParser(
        prog="polywatch",
        description="CLI tool for monitoring and analyzing Polymarket prediction markets",
    )
    parser.add_argument("--version", action="version", version=f"polywatch {__version__}")
    parser.add_argument("--db", default=None, help=f"Database path (default: {DEFAULT_DB})")
    sub = parser.add_subparsers(dest="command")

    # scan
    p = sub.add_parser("scan", help="Fetch and display top markets")
    p.add_argument("-n", "--limit", type=int, default=20, help="Number of markets")

    # watch
    p = sub.add_parser("watch", help="Continuously monitor markets")
    p.add_argument("-i", "--interval", type=int, default=5, help="Scan interval in minutes")
    p.add_argument("-n", "--limit", type=int, default=50, help="Markets per scan")

    # movers
    p = sub.add_parser("movers", help="Show biggest price movers")
    p.add_argument("hours", nargs="?", type=int, default=6, help="Lookback hours")
    p.add_argument("-m", "--min-change", type=float, default=0.02, help="Min price change")

    # market
    p = sub.add_parser("market", help="Detailed market info")
    p.add_argument("slug", help="Market slug or ID")

    # track
    p = sub.add_parser("track", help="Add market to watchlist")
    p.add_argument("slug", help="Market slug")
    p.add_argument("-n", "--notes", default="", help="Notes")

    # watchlist
    sub.add_parser("watchlist", help="Show tracked markets")

    # paper trading
    p = sub.add_parser("paper", help="Paper trading")
    psub = p.add_subparsers(dest="paper_action")

    pb = psub.add_parser("buy", help="Open a paper position")
    pb.add_argument("slug", help="Market slug")
    pb.add_argument("side", choices=["yes", "no"], help="Side to buy")
    pb.add_argument("price", type=float, help="Entry price")
    pb.add_argument("shares", type=float, help="Number of shares")

    ps = psub.add_parser("sell", help="Close a paper position")
    ps.add_argument("trade_id", type=int, help="Trade ID")
    ps.add_argument("price", type=float, help="Exit price")

    psub.add_parser("list", help="Show open positions")
    psub.add_parser("performance", help="Show trading stats")

    # export
    p = sub.add_parser("export", help="Export price history")
    p.add_argument("format", nargs="?", choices=["csv", "json"], default="csv")

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        return

    cmds = {
        "scan": cmd_scan, "watch": cmd_watch, "movers": cmd_movers,
        "market": cmd_market, "track": cmd_track, "watchlist": cmd_watchlist,
        "paper": cmd_paper, "export": cmd_export,
    }
    cmds[args.command](args)


if __name__ == "__main__":
    main()
