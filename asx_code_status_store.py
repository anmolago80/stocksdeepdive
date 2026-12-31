"""
asx_code_status_store.py

TASK 136 (Director-directed, owner-approved, 31 Dec 2026) - caches
which ASX codes `asx_announcements.AsxCodeNotInUse` has actually been
raised for, shared by every caller of `asx_announcements.fetch()`
(insider_engine.refresh_asx(), portfolio_news_engine._fetch_asx_
announcements()) so BOTH stop hitting ASX for the same retired code
every night, with a single 30-day no-retry window rather than two
independently-drifting ones. Same _data_dir()/DB_PATH/_conn()
convention as every other store module (see insider_store.py's own
docstring).

Deliberately NOT inside asx_announcements.py itself: that module is a
pure fetch/parse layer with no persistence of its own (its own
docstring's standing description) - "should we even bother asking ASX
again today" is the CALLER's decision, matching the engine/store split
every other feature in this codebase already uses.

Rebuildable (not HISTORY) - losing this table only means a retired
code's own 30-day cache resets and gets re-checked once (one extra
AsxCodeNotInUse hit, then re-cached) - never a 2nd source of truth for
anything a score/ranking/Deep Dive touches (see db_backup_engine.py's
own REBUILDABLE_TABLES comment).
"""
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone

RECHECK_DAYS = 30


def _data_dir():
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


DB_PATH = os.path.join(_data_dir(), "stocksdeepdive.db")


def _conn():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS asx_code_not_in_use (
            ticker TEXT PRIMARY KEY,
            found_at TEXT NOT NULL,
            past_companies TEXT
        )"""
    )
    return conn


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get(ticker):
    """{"found_at", "past_companies"} (past_companies always a list,
    [] if none were ever recorded) for `ticker`, or None if it has
    never been recorded as not-in-use at all."""
    if not ticker:
        return None
    with _conn() as conn:
        row = conn.execute(
            "SELECT found_at, past_companies FROM asx_code_not_in_use WHERE ticker = ?",
            (ticker.strip().upper(),),
        ).fetchone()
    if not row:
        return None
    try:
        past_companies = json.loads(row[1]) if row[1] else []
    except (TypeError, ValueError):
        past_companies = []
    return {"found_at": row[0], "past_companies": past_companies}


def set_not_in_use(ticker, past_companies=None):
    """Records `ticker` as not-in-use as of now, overwriting any prior
    record (found_at/past_companies both refreshed) - a caller only
    ever calls this right after a fresh AsxCodeNotInUse, so "now" is
    always the real, current check date."""
    if not ticker:
        return
    with _conn() as conn:
        conn.execute(
            """INSERT INTO asx_code_not_in_use (ticker, found_at, past_companies)
               VALUES (?, ?, ?)
               ON CONFLICT(ticker) DO UPDATE SET
                 found_at = excluded.found_at, past_companies = excluded.past_companies""",
            (ticker.strip().upper(), _now_iso(), json.dumps(past_companies or [])),
        )


def should_recheck(ticker, max_age_days=RECHECK_DAYS):
    """True if `ticker` has never been recorded as not-in-use, or was
    last recorded more than `max_age_days` ago (worth asking ASX again
    - it may have been reissued to a new company by then). False means
    a caller should skip calling asx_announcements.fetch() entirely
    for this ticker today."""
    record = get(ticker)
    if not record:
        return True
    try:
        found_at = datetime.strptime(record["found_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return True
    return (datetime.now(timezone.utc) - found_at) > timedelta(days=max_age_days)


def list_all():
    """[{"ticker", "found_at", "past_companies"}, ...] newest-found-
    first - the Admin Dashboard's own "ASX codes not in use" list."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT ticker, found_at, past_companies FROM asx_code_not_in_use "
            "ORDER BY found_at DESC"
        ).fetchall()
    out = []
    for ticker, found_at, past_companies_json in rows:
        try:
            past_companies = json.loads(past_companies_json) if past_companies_json else []
        except (TypeError, ValueError):
            past_companies = []
        out.append({"ticker": ticker, "found_at": found_at, "past_companies": past_companies})
    return out
