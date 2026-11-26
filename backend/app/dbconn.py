"""Database connection that works with SQLite (local / Railway volume) or
PostgreSQL (Railway database, via DATABASE_URL).

The app's SQL is written in SQLite style; for Postgres it is translated:
  ?  -> %s,  REAL -> DOUBLE PRECISION,  AUTOINCREMENT -> SERIAL,
  INSERT OR IGNORE  -> ON CONFLICT DO NOTHING,
  INSERT OR REPLACE -> ON CONFLICT (primary key) DO UPDATE.
"""
import os
import re

# table -> (all columns in order, conflict key columns)
TABLES = {
    "daily_features": (["asset", "date", "close", "score", "confirmed", "features_json"], ["asset", "date"]),
    "holdings": (["ticker", "quantity", "avg_cost", "updated_at"], ["ticker"]),
    "watchlist": (["ticker", "added_at"], ["ticker"]),
    "asset_snapshots": (["ticker", "date", "data_json"], ["ticker", "date"]),
    "alert_log": (["key", "ts", "message"], ["key"]),
    "kv_state": (["key", "value"], ["key"]),
}

_INSERT_RE = re.compile(r"^\s*INSERT\s+OR\s+(REPLACE|IGNORE)\s+INTO\s+(\w+)\s*(\(([^)]*)\))?\s*VALUES",
                        re.IGNORECASE | re.DOTALL)


def database_url():
    url = os.getenv("DATABASE_URL", "")
    return url if url.startswith(("postgres://", "postgresql://")) else ""


def translate(sql):
    """Translate one SQLite-style statement to PostgreSQL."""
    s = sql
    s = re.sub(r"INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT", "SERIAL PRIMARY KEY", s, flags=re.IGNORECASE)
    s = re.sub(r"\bREAL\b", "DOUBLE PRECISION", s)
    m = _INSERT_RE.match(s)
    if m:
        mode, table, _, cols = m.group(1).upper(), m.group(2), m.group(3), m.group(4)
        s = _INSERT_RE.sub(f"INSERT INTO {table}{' (' + cols + ')' if cols else ''} VALUES", s, count=1)
        if mode == "IGNORE":
            s = s.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
        else:
            all_cols, keys = TABLES[table]
            used = [c.strip() for c in cols.split(",")] if cols else all_cols
            updates = ", ".join(f"{c}=EXCLUDED.{c}" for c in used if c not in keys)
            s = s.rstrip().rstrip(";") + f" ON CONFLICT ({', '.join(keys)}) DO " + \
                (f"UPDATE SET {updates}" if updates else "NOTHING")
    return s.replace("?", "%s")


class PgConnection:
    """Gives a psycopg connection the sqlite3-style `execute(sql, params)` the app uses."""

    def __init__(self, url):
        import psycopg
        self._c = psycopg.connect(url)

    def execute(self, sql, params=()):
        return self._c.execute(translate(sql), tuple(params))

    def commit(self):
        self._c.commit()

    def close(self):
        self._c.close()


def connect(sqlite_path):
    url = database_url()
    if url:
        return PgConnection(url)
    import sqlite3
    return sqlite3.connect(sqlite_path)
