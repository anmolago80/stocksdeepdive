"""
trend_score_store.py

TASK 95 (Director-directed, 10 Dec 2026, live case): Google Trends'
unofficial endpoint (trendspy - see trends_engine.py's own module
docstring) rate-limits ("Too many rate limit errors (429)") under the
request bursts nightly_scan.py's own batch jobs generate - every
scanned ticker in a full-mode (attention_lite=False) universe scan
(analyze_ticker_lite) and every leader ticker in run_attention_topup(),
both calling trends_engine.get_trend_score() LIVE, once per ticker, in
a tight loop. The old get_google_trend_score() swallowed any failure
as a silent 0, which showed up site-wide as the yellow "Trend Score's
fetch failed" banner on many companies and an understated Discovery
term - NewsAPI's own half of get_trend_score() was fine throughout.

Fix (see trends_engine.py's own updated docstring for the full
mechanism): batch jobs now read ONLY this store (trends_engine.
get_google_trend_score_cached_only()) - never a live Google Trends
call - so they can never burst the endpoint, whatever the universe
size. Page views stay live (a real visitor looking at one ticker is
the legitimate, low-frequency use this endpoint was always meant for),
but on a LIVE failure now fall back to whatever this store last
recorded for that ticker instead of a bare 0 - a live SUCCESS always
re-records the fresh value here, so this store self-heals over time
purely from ordinary page-view traffic, with zero extra network calls
of its own.

Same _data_dir()/DB_PATH/_conn() convention as every other store
module (see sector_cache_store.py's own docstring, the closest analog
to this one - a learn-once per-keyword cache, same "last write wins,
no history" shape). Classified under db_backup_engine.REBUILDABLE_
TABLES (never emailed) - this is a cache a live page view naturally
rebuilds the moment it next succeeds for that keyword, exactly like
sector_cache.

  trend_last_good(keyword TEXT PRIMARY KEY, value INTEGER NOT NULL,
                   updated_at TEXT NOT NULL)
    One row per Google Trends `keyword` (trends_engine.py's own
    ticker.split(".")[0] convention) - the most recent value a LIVE
    fetch actually succeeded with. No history, no expiry - a stale
    reading (the stock's own real search interest moved since) is
    still a far more honest Trend Score than a flat 0 with no
    disclosure, which is exactly the problem this task fixes.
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
        """CREATE TABLE IF NOT EXISTS trend_last_good (
            keyword TEXT PRIMARY KEY,
            value INTEGER NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )
    return conn


def _now():
    return datetime.now(timezone.utc).isoformat()


def get(keyword):
    """This keyword's last recorded Google Trends value, or None - no
    row yet, a blank keyword, or any DB error (never raises; a read
    failure here must degrade to "no last-good value", never crash the
    page or scan that asked for one)."""
    if not keyword:
        return None
    try:
        with _conn() as conn:
            row = conn.execute(
                "SELECT value FROM trend_last_good WHERE keyword = ?",
                (str(keyword).strip(),),
            ).fetchone()
        return int(row[0]) if row else None
    except Exception:
        return None


def learn(keyword, value):
    """UPSERT keyword -> value, called only after a LIVE Google Trends
    fetch genuinely succeeded (see trends_engine.get_google_trend_
    score()). A no-op for a blank keyword - never records a placeholder
    as if it were a real reading. Always swallows its own errors - a
    cache write is a side effect, never allowed to break the page/scan
    that produced the value."""
    if not keyword:
        return
    try:
        with _conn() as conn:
            conn.execute(
                """INSERT INTO trend_last_good (keyword, value, updated_at)
                     VALUES (?, ?, ?)
                   ON CONFLICT(keyword) DO UPDATE SET
                     value = excluded.value,
                     updated_at = excluded.updated_at""",
                (str(keyword).strip(), int(value), _now()),
            )
    except Exception:
        pass
