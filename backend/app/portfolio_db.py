"""Tables for holdings, watchlist, daily snapshots, TradingView alerts, alert
de-duplication and small pieces of state (reserve balance, last plan).
Uses the same SQLite file as the bottom monitor (DB_PATH)."""
import json
from datetime import datetime, timezone

from .store import conn


def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init_portfolio_tables():
    with conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS holdings(
            ticker TEXT PRIMARY KEY, quantity REAL NOT NULL DEFAULT 0,
            avg_cost REAL, updated_at TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS watchlist(
            ticker TEXT PRIMARY KEY, added_at TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS asset_snapshots(
            ticker TEXT, date TEXT, data_json TEXT, PRIMARY KEY(ticker, date))""")
        c.execute("""CREATE TABLE IF NOT EXISTS tv_alerts(
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, ticker TEXT,
            signal TEXT, name TEXT, price REAL, raw TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS alert_log(
            key TEXT PRIMARY KEY, ts TEXT, message TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS kv_state(
            key TEXT PRIMARY KEY, value TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS transactions(
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, ticker TEXT,
            quantity REAL, price REAL, note TEXT)""")


# ---------------------------------------------------------------- state
def get_state(key, default=None):
    with conn() as c:
        row = c.execute("SELECT value FROM kv_state WHERE key=?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row[0])
    except (TypeError, ValueError):
        return default


def set_state(key, value):
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO kv_state VALUES(?,?)", (key, json.dumps(value)))


# ------------------------------------------------------------- holdings
def seed_defaults(holdings, watchlist):
    """Insert default tickers once (quantity 0) so the tool works before setup."""
    if get_state("seeded"):
        return
    with conn() as c:
        for t in holdings:
            c.execute("INSERT OR IGNORE INTO holdings(ticker,quantity,avg_cost,updated_at) VALUES(?,?,?,?)",
                      (t, 0, None, utcnow()))
        for t in watchlist:
            c.execute("INSERT OR IGNORE INTO watchlist VALUES(?,?)", (t, utcnow()))
    set_state("seeded", True)


def list_holdings():
    with conn() as c:
        rows = c.execute("SELECT ticker,quantity,avg_cost,updated_at FROM holdings ORDER BY ticker").fetchall()
    return [{"ticker": r[0], "quantity": r[1], "avg_cost": r[2], "updated_at": r[3]} for r in rows]


def set_holding(ticker, quantity, avg_cost=None):
    ticker = ticker.upper()
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO holdings VALUES(?,?,?,?)", (ticker, float(quantity),
                  None if avg_cost is None else float(avg_cost), utcnow()))
        c.execute("DELETE FROM watchlist WHERE ticker=?", (ticker,))


def record_buy(ticker, quantity, price, note="buy"):
    """Add a purchase and update the average cost."""
    ticker = ticker.upper()
    quantity, price = float(quantity), float(price)
    current = {h["ticker"]: h for h in list_holdings()}.get(ticker)
    old_q = current["quantity"] if current else 0.0
    old_cost = current["avg_cost"] if current and current["avg_cost"] else price
    new_q = old_q + quantity
    if new_q <= 0:
        remove_holding(ticker)
    else:
        avg = ((old_q * old_cost) + (quantity * price)) / new_q if quantity > 0 else old_cost
        set_holding(ticker, new_q, avg)
    with conn() as c:
        c.execute("INSERT INTO transactions(ts,ticker,quantity,price,note) VALUES(?,?,?,?,?)",
                  (utcnow(), ticker, quantity, price, note))


def remove_holding(ticker):
    with conn() as c:
        c.execute("DELETE FROM holdings WHERE ticker=?", (ticker.upper(),))


def list_watchlist():
    with conn() as c:
        rows = c.execute("SELECT ticker FROM watchlist ORDER BY ticker").fetchall()
    return [r[0] for r in rows]


def add_watch(ticker):
    with conn() as c:
        c.execute("INSERT OR IGNORE INTO watchlist VALUES(?,?)", (ticker.upper(), utcnow()))


def remove_watch(ticker):
    with conn() as c:
        c.execute("DELETE FROM watchlist WHERE ticker=?", (ticker.upper(),))


def universe():
    held = [h["ticker"] for h in list_holdings()]
    return held + [t for t in list_watchlist() if t not in held]


# ------------------------------------------------------------ snapshots
def save_snapshot(ticker, date, data):
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO asset_snapshots VALUES(?,?,?)",
                  (ticker.upper(), date, json.dumps(data, default=str)))


def latest_snapshot(ticker, before_date=None):
    q = "SELECT date,data_json FROM asset_snapshots WHERE ticker=?"
    p = [ticker.upper()]
    if before_date:
        q += " AND date<?"
        p.append(before_date)
    q += " ORDER BY date DESC LIMIT 1"
    with conn() as c:
        row = c.execute(q, tuple(p)).fetchone()
    return json.loads(row[1]) if row else None


def snapshot_history(ticker, limit=365):
    with conn() as c:
        rows = c.execute("SELECT date,data_json FROM asset_snapshots WHERE ticker=? ORDER BY date DESC LIMIT ?",
                         (ticker.upper(), limit)).fetchall()
    return [{"date": d, **json.loads(j)} for d, j in reversed(rows)]


# ------------------------------------------------------ tradingview etc
def save_tv_alert(ticker, signal, name, price, raw):
    with conn() as c:
        c.execute("INSERT INTO tv_alerts(ts,ticker,signal,name,price,raw) VALUES(?,?,?,?,?,?)",
                  (utcnow(), ticker.upper(), signal, name, price, raw))


def recent_tv_alerts(ticker=None, days=7):
    from datetime import timedelta
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    q = "SELECT ts,ticker,signal,name,price FROM tv_alerts WHERE ts>=?"
    p = [since]
    if ticker:
        q += " AND ticker=?"
        p.append(ticker.upper())
    q += " ORDER BY ts DESC"
    with conn() as c:
        rows = c.execute(q, tuple(p)).fetchall()
    return [{"ts": r[0], "ticker": r[1], "signal": r[2], "name": r[3], "price": r[4]} for r in rows]


def alert_recently_sent(key, days=7):
    from datetime import timedelta
    with conn() as c:
        row = c.execute("SELECT ts FROM alert_log WHERE key=?", (key,)).fetchone()
    if not row:
        return False
    try:
        sent = datetime.fromisoformat(row[0])
    except ValueError:
        return False
    return datetime.now(timezone.utc) - sent < timedelta(days=days)


def mark_alert_sent(key, message):
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO alert_log VALUES(?,?,?)", (key, utcnow(), message))
