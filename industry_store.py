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
    # TASK 119 (Director-directed, urgent, 26 Dec 2026, item 7) - a
    # SEPARATE table (never a blank/None row in industry_cache itself -
    # learn() below refuses those by design) recording that a real
    # Yahoo .info fetch for a ticker succeeded but had no usable
    # "industry" field at all (a fund/ETF, a delisted/thinly-traded
    # share - genuinely unmappable, not a fetch failure). industries_
    # job.fill_industry_names_from_yahoo()'s own 30-day "don't keep
    # retrying this on every press" cooldown reads this table.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS industry_unmapped (
            ticker TEXT PRIMARY KEY,
            checked_at TEXT NOT NULL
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
    swallows its own errors.

    TASK 119 (item 7): also clears any "no industry on Yahoo" marker
    for this ticker - a real industry string learned here (e.g. a
    later Yahoo reclassification, or the ticker relisting with real
    data) means that marker no longer reflects reality."""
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
            conn.execute("DELETE FROM industry_unmapped WHERE ticker = ?", (str(ticker).strip().upper(),))
    except Exception:
        pass


def mark_no_industry_on_yahoo(ticker):
    """Records that a real Yahoo .info fetch for `ticker` succeeded but
    had no usable "industry" field at all - industries_job.fill_
    industry_names_from_yahoo()'s own 30-day "don't keep retrying this
    on every press" cooldown (see no_industry_on_yahoo_since()).
    UPSERT - re-marking refreshes the cooldown's own start date. Always
    swallows its own errors."""
    if not ticker:
        return
    try:
        with _conn() as conn:
            conn.execute(
                """INSERT INTO industry_unmapped (ticker, checked_at) VALUES (?, ?)
                   ON CONFLICT(ticker) DO UPDATE SET checked_at = excluded.checked_at""",
                (str(ticker).strip().upper(), _now()),
            )
    except Exception:
        pass


def no_industry_on_yahoo_since(since_iso):
    """{ticker, ...} - every ticker marked "no industry on Yahoo" at or
    after `since_iso` (an ISO timestamp) - industries_job.fill_
    industry_names_from_yahoo()'s own exclusion set for its 30-day
    cooldown. Never raises (an empty set on any DB error - degrading to
    "nothing is on cooldown" is the safe direction, never silently
    hiding a real ticker from being looked up again)."""
    try:
        with _conn() as conn:
            rows = conn.execute(
                "SELECT ticker FROM industry_unmapped WHERE checked_at >= ?",
                (since_iso,),
            ).fetchall()
        return {r[0] for r in rows}
    except Exception:
        return set()
