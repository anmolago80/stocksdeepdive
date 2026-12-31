"""
card_extras_store.py

TASK 123 Stage 1 (Director-directed, urgent, 28 Dec 2026) - storage
for card_extras_engine.py's own latest full-roster check run (one row
per ticker, upserted on each run). Same SQLite file / volume-
resolution rule as follow_store.py/watchlist_store.py (see follow_
store.py's own module docstring for why SQLite over a hand-rolled
JSON file).

TASK 123B (Director-directed, owner-approved spec, 28 Dec 2026) added
the capital_to_grow_json column - the SAME upsert-one-row-per-ticker
table, additive columns only (CREATE TABLE IF NOT EXISTS already
leaves an existing table/its existing rows untouched; a fresh
ALTER TABLE is needed for a table created before this column existed,
handled below the same way db migrations elsewhere in this codebase
add a column to an existing SQLite table).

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
    existing_cols = {row[1] for row in conn.execute("PRAGMA table_info(card_extras_check)").fetchall()}
    if "capital_to_grow_json" not in existing_cols:
        conn.execute("ALTER TABLE card_extras_check ADD COLUMN capital_to_grow_json TEXT")
    if "fixed_costs_cents" not in existing_cols:
        # TASK 138 PART C (Director-directed, owner-approved, 31 Dec
        # 2026) - card_extras_engine.check_fixed_costs()'s own
        # additive "incremental_margin_cents" field (the same signed
        # cents-per-$1 figure its "reason" text already states in
        # prose, as a plain number) - the Top 200 card chip reads this
        # directly rather than regex-parsing it back out of the
        # stored reason string.
        conn.execute("ALTER TABLE card_extras_check ADD COLUMN fixed_costs_cents REAL")
    return conn


def save_result(ticker, result):
    """Upserts one ticker's latest check_company() result. `result`:
    {"insider": {...}|None, "fixed_costs": {"label","reason",
    "incremental_margin_cents"}, "capital_to_grow": {...},
    "error": str|None} (the "ticker" key inside `result`, if present,
    is ignored - the `ticker` argument is authoritative)."""
    insider = result.get("insider")
    fixed_costs = result.get("fixed_costs") or {}
    capital_to_grow = result.get("capital_to_grow")
    with _conn() as conn:
        conn.execute(
            "INSERT INTO card_extras_check "
            "(ticker, checked_at, insider_json, fixed_costs_label, fixed_costs_reason, "
            "error, capital_to_grow_json, fixed_costs_cents) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(ticker) DO UPDATE SET checked_at=excluded.checked_at, "
            "insider_json=excluded.insider_json, fixed_costs_label=excluded.fixed_costs_label, "
            "fixed_costs_reason=excluded.fixed_costs_reason, error=excluded.error, "
            "capital_to_grow_json=excluded.capital_to_grow_json, "
            "fixed_costs_cents=excluded.fixed_costs_cents",
            (ticker.strip().upper(), datetime.now(timezone.utc).isoformat(),
             json.dumps(insider) if insider is not None else None,
             fixed_costs.get("label"), fixed_costs.get("reason"),
             result.get("error"),
             json.dumps(capital_to_grow) if capital_to_grow is not None else None,
             fixed_costs.get("incremental_margin_cents")),
        )


def get_result(ticker):
    """One ticker's own stored row - {"ticker", "checked_at", "insider",
    "fixed_costs_label", "fixed_costs_reason", "capital_to_grow",
    "error"} (same shape as one row of all_results()), or None if this
    ticker has never been checked. TASK 138 (Director-directed, owner-
    approved, 31 Dec 2026) - the single-ticker lookup the Top 200 card
    chip row and the Deep Dive "Growth economics" section both need,
    never re-reading the whole table (all_results()) just for one row."""
    if not ticker:
        return None
    with _conn() as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM card_extras_check WHERE ticker = ?",
            (ticker.strip().upper(),),
        ).fetchone()
    if row is None:
        return None
    d = dict(row)
    d["insider"] = json.loads(d.pop("insider_json")) if d.get("insider_json") else None
    d["capital_to_grow"] = (
        json.loads(d.pop("capital_to_grow_json")) if d.get("capital_to_grow_json") else None
    )
    return d


def all_results():
    """Every stored row, ticker ascending - [{"ticker", "checked_at",
    "insider", "fixed_costs_label", "fixed_costs_reason",
    "capital_to_grow", "error"}, ...]. `insider`/`capital_to_grow` are
    the decoded dict or None."""
    with _conn() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM card_extras_check ORDER BY ticker"
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["insider"] = json.loads(d.pop("insider_json")) if d.get("insider_json") else None
        d["capital_to_grow"] = (
            json.loads(d.pop("capital_to_grow_json")) if d.get("capital_to_grow_json") else None
        )
        out.append(d)
    return out


def clear_all():
    """Wipes every stored row - used before a fresh full-roster run so
    a ticker that DROPS OUT of the current Top 200 pool doesn't linger
    in the admin table forever as stale data."""
    with _conn() as conn:
        conn.execute("DELETE FROM card_extras_check")
