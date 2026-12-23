"""
industry_store.py

TASK 107 (Industries, 19 Dec 2026): a learn-once cache for Yahoo's own
`info["industry"]` string per ticker - the finer classification the
site never stored before this (only a broad sector, via sector_cache_
store.py). Cloned directly from that module's own exact pattern (same
_data_dir()/DB_PATH/_conn() convention, same "blanks never overwrite a
known value" / last-write-wins-on-a-real-value rule, same swallow-
every-error-here discipline) - see that file's own docstring for the
full rationale; nothing here diverges from it except the renamed
table/column and dropping the `source` column (every write here comes
from exactly one place, analyze_ticker_lite()'s own nightly info
fetch, so there's nothing to distinguish).

  industry_cache(ticker PRIMARY KEY, industry, learned_at)
    One row per ticker - a single current answer, not a history, same
    as sector_cache. Filled over roughly a week as the nightly scan's
    own per-ticker cadence works through every universe (TASK 107
    section 1's own "it fills over about a week" expectation) - zero
    extra Yahoo calls, since nightly_scan.py's existing info fetch
    already carries this field; this store only persists it.

Pure storage, no network - nightly_scan.py does the fetching and
passes the result in. Every function swallows its own errors - a
cache read/write must never break the scan or any page render.
"""

import os
import sqlite3
from datetime import datetime, timezone


def _data_dir():
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


DB_PATH = os.path.join(_data_dir(), "stocksdeepdive.db")


def _conn():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS industry_cache (
            ticker TEXT PRIMARY KEY,
            industry TEXT NOT NULL,
            learned_at TEXT NOT NULL
        )"""
    )
    return conn


def _now():
    return datetime.now(timezone.utc).isoformat()


def get(ticker):
    """This ticker's cached Yahoo industry string, or None - no cache
    row, blank ticker, or any DB error (never raises; a read failure
    here must degrade to "unknown", never crash a page)."""
    if not ticker:
        return None
    try:
        with _conn() as conn:
            row = conn.execute(
                "SELECT industry FROM industry_cache WHERE ticker = ?",
                (str(ticker).strip().upper(),),
            ).fetchone()
        return row[0] if row else None
    except Exception:
        return None


def get_many(tickers):
    """{ticker: industry} for every ticker in `tickers` that has a
    cache row - ONE query, not one per ticker. A ticker with no cache
    row is simply absent from the result dict. Never raises."""
    if not tickers:
        return {}
    upper = sorted({str(t).strip().upper() for t in tickers if t})
    if not upper:
        return {}
    try:
        placeholders = ",".join("?" for _ in upper)
        with _conn() as conn:
            rows = conn.execute(
                f"SELECT ticker, industry FROM industry_cache WHERE ticker IN ({placeholders})",
                upper,
            ).fetchall()
        return {r[0]: r[1] for r in rows}
    except Exception:
        return {}


def learn(ticker, industry):
    """UPSERT ticker -> industry. A no-op for a blank ticker or a
    blank/None industry - this cache must never learn "unknown" as if
    it were an answer. Last write wins on a re-learn (a genuine Yahoo
    industry reclassification is rare but real, and there's no local
    signal to tell a stale cached value from a wrong fresh fetch - the
    same tradeoff sector_cache_store.learn() itself makes). Always
    swallows its own errors."""
    if not ticker:
        return
    if not isinstance(industry, str) or not industry.strip():
        return
    try:
        with _conn() as conn:
            conn.execute(
                """INSERT INTO industry_cache (ticker, industry, learned_at)
                     VALUES (?, ?, ?)
                   ON CONFLICT(ticker) DO UPDATE SET
                     industry = excluded.industry,
                     learned_at = excluded.learned_at""",
                (str(ticker).strip().upper(), industry.strip(), _now()),
            )
    except Exception:
        pass
