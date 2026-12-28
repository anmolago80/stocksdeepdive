"""
card_extras_store.py

TASK 123 Stage 1 (Director-directed, urgent, 28 Dec 2026) - storage
for card_extras_engine.py's own latest full-roster check run (one row
per ticker, upserted on each run). Same SQLite file / volume-
resolution rule as follow_store.py/watchlist_store.py (see follow_
store.py's own module docstring for why SQLite over a hand-rolled
JSON file).

Pure storage: this module runs no checks itself - the owner-only
"Card extras check" admin panel (app.py, Code verification -> Feature
tests) calls card_extras_engine.check_company() for every current Top
200 company and saves each result here via save_result(), then reads
the whole table back via all_results() to render its own table +
counts. Nothing else in the site reads this table in Stage 1 - no
card, Deep Dive, or scoring code is touched."""
import json
import os
import sqlite3
from datetime import datetime, timezone


def _data_dir():
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


DB_PATH = os.path.join(_data_dir(), "stocksdeepdive.db")


def _conn():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS card_extras_check (
            ticker TEXT PRIMARY KEY,
            checked_at TEXT NOT NULL,
            insider_json TEXT,
            fixed_costs_label TEXT,
            fixed_costs_reason TEXT,
            error TEXT
        )"""
    )
    return conn


def save_result(ticker, result):
    """Upserts one ticker's latest check_company() result. `result`:
    {"insider": {...}|None, "fixed_costs": {"label","reason"},
    "error": str|None} (the "ticker" key inside `result`, if present,
    is ignored - the `ticker` argument is authoritative)."""
    insider = result.get("insider")
    fixed_costs = result.get("fixed_costs") or {}
    with _conn() as conn:
        conn.execute(
            "INSERT INTO card_extras_check "
            "(ticker, checked_at, insider_json, fixed_costs_label, fixed_costs_reason, error) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(ticker) DO UPDATE SET checked_at=excluded.checked_at, "
            "insider_json=excluded.insider_json, fixed_costs_label=excluded.fixed_costs_label, "
            "fixed_costs_reason=excluded.fixed_costs_reason, error=excluded.error",
            (ticker.strip().upper(), datetime.now(timezone.utc).isoformat(),
             json.dumps(insider) if insider is not None else None,
             fixed_costs.get("label"), fixed_costs.get("reason"),
             result.get("error")),
        )


def all_results():
    """Every stored row, ticker ascending - [{"ticker", "checked_at",
    "insider", "fixed_costs_label", "fixed_costs_reason", "error"},
    ...]. `insider` is the decoded dict or None."""
    with _conn() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM card_extras_check ORDER BY ticker"
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["insider"] = json.loads(d.pop("insider_json")) if d.get("insider_json") else None
        out.append(d)
    return out


def clear_all():
    """Wipes every stored row - used before a fresh full-roster run so
    a ticker that DROPS OUT of the current Top 200 pool doesn't linger
    in the admin table forever as stale data."""
    with _conn() as conn:
        conn.execute("DELETE FROM card_extras_check")
