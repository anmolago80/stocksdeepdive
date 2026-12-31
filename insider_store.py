"""
insider_store.py

Services batch, Part 2: insider dealings & buybacks. Pure storage module
(no network) for director/insider transactions and buyback status pulled
by insider_engine.py from ASX announcements and SEC EDGAR Form 4s - same
_data_dir()/DB_PATH/_conn() convention as every other store module (see
follow_store.py's docstring).

  insider_filings   - one row per director/insider transaction notice
                       (ASX Appendix 3X/3Y/3Z, or a US Form 4). Deduplicated
                       on (ticker, source, link) so a re-fetch of the same
                       announcement/filing never doubles up.
  insider_fetch_log - last-refreshed-at per ticker, the same TTL-cache
                       shape portfolio_news_engine.py's news_fetch_log
                       uses (REFETCH_STALE_HOURS there = 6; this module's
                       own 24h constant lives in insider_engine.py per the
                       Part 2 spec).
  buyback_summary   - one factual status line per ticker (ASX: latest
                       buy-back notice figures; US: last-FY repurchases
                       from the cash-flow statement) - a single row, not a
                       history, since the Deep Dive panel only ever shows
                       the current status.

Every function does exactly one focused SQL statement; ticker is always
.strip().upper(), same convention as every other store module.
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
        """CREATE TABLE IF NOT EXISTS insider_filings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticker TEXT NOT NULL,
            source TEXT NOT NULL,
            filing_type TEXT NOT NULL,
            filed_at TEXT,
            person TEXT,
            action TEXT,
            quantity REAL,
            price REAL,
            link TEXT,
            raw_title TEXT,
            created_at TEXT NOT NULL,
            UNIQUE(ticker, source, link)
        )"""
    )
    # TASK 127 PART D4 (Director-directed, 30 Dec 2026): guarded ALTER,
    # same pattern fx_decision_store.py/rising_stars_store.py/blog_
    # store.py already use - sqlite has no "ADD COLUMN IF NOT EXISTS";
    # a no-op once the column exists. NULL = unknown/not applicable
    # (every ASX 3Y row, and any US Form 4 row whose XML this session
    # parsed before this column existed, or whose <reportingOwner
    # Relationship> this parse couldn't read); 0 = a director/officer
    # reporting owner; 1 = a reporting owner who is ONLY a 10% holder
    # (no isDirector/isOfficer flag set) - card_extras_engine.py's own
    # check_insider_activity() counts only 0/NULL rows in its main
    # direction/count/value, reporting 1-rows as a separate line.
    try:
        conn.execute("ALTER TABLE insider_filings ADD COLUMN is_ten_percent_owner INTEGER")
    except sqlite3.OperationalError:
        pass
    conn.execute(
        """CREATE TABLE IF NOT EXISTS insider_fetch_log (
            ticker TEXT PRIMARY KEY,
            last_fetched_at TEXT NOT NULL
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS buyback_summary (
            ticker TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            text TEXT NOT NULL,
            amount REAL,
            currency TEXT,
            filed_at TEXT,
            updated_at TEXT NOT NULL
        )"""
    )
    # TASK 129 PART D5 (Director-directed, 30 Dec 2026): cache for
    # insider_engine.is_foreign_private_issuer_sec()'s own SEC-filing-
    # type detection (20-F/40-F annual report = foreign private
    # issuer) - a company-level fact that essentially never changes,
    # so a repeat check never re-hits SEC. is_foreign is 0/1, never
    # NULL - a row only exists once a real check has actually run.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS foreign_issuer_flag (
            ticker TEXT PRIMARY KEY,
            is_foreign INTEGER NOT NULL,
            checked_at TEXT NOT NULL
        )"""
    )
    # TASK 137 PART A2 (Director-directed, owner-approved, 31 Dec
    # 2026) - a single-row marker (CHECK(id = 1) makes a second row
    # impossible) guarding the one-off is_ten_percent_owner reset
    # (see reset_false_ten_percent_owner_flags()'s own docstring)
    # from ever repeating on a later deploy.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS ten_percent_flag_recheck (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            done_at TEXT NOT NULL
        )"""
    )
    return conn


def _now():
    return datetime.now(timezone.utc).isoformat()


# --------------------------------------------------------------------
# Filings
# --------------------------------------------------------------------

def add_filing(ticker, source, filing_type, filed_at=None, person=None,
               action=None, quantity=None, price=None, link=None, raw_title=None,
               is_ten_percent_owner=None):
    """UPSERT on the (ticker, source, link) uniqueness - a re-fetch of an
    announcement/filing already stored never creates a duplicate row. A
    filing whose parse failed still gets a row (person/action/quantity/
    price all None) - "a listed filing is valuable even unparsed" per the
    Part 2 spec.

    Root-caused live (CPRT, 2026-08-31): this used to be INSERT OR IGNORE,
    which meant a filing whose parse failed on its first fetch stayed
    permanently blank forever, even after the parser itself got fixed -
    a later refresh's successful parse had nowhere to land, since the
    (ticker, source, link) row already existed and IGNORE is a no-op on
    conflict. Every one of CPRT's Form 4 rows was stuck exactly this way.
    Now an UPSERT: filed_at/raw_title are refreshed unconditionally
    (cheap, and a filing's own type never changes), while person/action/
    quantity/price use COALESCE so a later refresh can fill in a field
    this one didn't parse, but never overwrites an already-successfully-
    parsed value with a fresh None (e.g. a transient fetch hiccup on a
    later re-check doesn't erase an earlier good parse)."""
    if not ticker or not link:
        return
    with _conn() as conn:
        conn.execute(
            """INSERT INTO insider_filings
                 (ticker, source, filing_type, filed_at, person, action,
                  quantity, price, link, raw_title, created_at, is_ten_percent_owner)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(ticker, source, link) DO UPDATE SET
                 filed_at = excluded.filed_at,
                 person = COALESCE(excluded.person, person),
                 action = COALESCE(excluded.action, action),
                 quantity = COALESCE(excluded.quantity, quantity),
                 price = COALESCE(excluded.price, price),
                 raw_title = excluded.raw_title,
                 is_ten_percent_owner = COALESCE(excluded.is_ten_percent_owner, is_ten_percent_owner)""",
            (ticker.strip().upper(), source, filing_type, filed_at, person,
             action, quantity, price, link, raw_title, _now(), is_ten_percent_owner),
        )


def filings_for(ticker, months=12):
    """Filings for `ticker` filed within the last `months`, newest first.
    A filing with no parseable filed_at date sorts last (still shown, just
    not date-orderable) rather than being dropped."""
    if not ticker:
        return []
    with _conn() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """SELECT * FROM insider_filings WHERE ticker = ?
                 ORDER BY (filed_at IS NULL), filed_at DESC""",
            (ticker.strip().upper(),),
        ).fetchall()
    out = [dict(r) for r in rows]
    if months is None:
        return out
    cutoff = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    from datetime import timedelta
    cutoff = (datetime.now(timezone.utc) - timedelta(days=months * 30.44)).strftime("%Y-%m-%d")
    return [r for r in out if r["filed_at"] is None or r["filed_at"][:10] >= cutoff]


def sec_filings_missing_ten_percent_flag(limit=50):
    """TASK 129 PART D4 (Director-directed, 30 Dec 2026): every stored
    'sec' Form 4 row whose is_ten_percent_owner is still NULL - the
    filings fetched BEFORE TASK 127 PART D4 added that column, which
    the ordinary COALESCE upsert in add_filing() never retroactively
    fills in on its own (nothing re-fetches an already-stored filing
    unless something asks it to). Used by insider_engine.py's own
    backfill_ten_percent_owner_flags() to find rows worth re-parsing.
    Oldest `created_at` first, so a capped run makes steady progress
    across the whole backlog instead of being stuck behind whatever
    sorts first alphabetically."""
    with _conn() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """SELECT ticker, filing_type, filed_at, person, action, quantity,
                      price, link, raw_title
                 FROM insider_filings
                 WHERE source = 'sec' AND is_ten_percent_owner IS NULL
                   AND link IS NOT NULL
                 ORDER BY created_at ASC
                 LIMIT ?""",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def count_sec_filings_missing_ten_percent_flag():
    """TASK 132 (Director-directed, urgent, 30 Dec 2026) - the TOTAL
    count of NULL is_ten_percent_owner rows (never capped by a LIMIT,
    unlike sec_filings_missing_ten_percent_flag() itself) - used by
    insider_engine.run_full_backfill_ten_percent_owner_flags() to size
    its own hard ceiling on SEC requests for one run."""
    with _conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM insider_filings "
            "WHERE source = 'sec' AND is_ten_percent_owner IS NULL AND link IS NOT NULL"
        ).fetchone()
    return row[0] if row else 0


def get_ten_percent_owner_flag(ticker, link):
    """TASK 132 (Director-directed, urgent, 30 Dec 2026) - the CURRENT
    is_ten_percent_owner value for one exact (ticker, source='sec',
    link) row, read straight back from the table - used by insider_
    engine.backfill_ten_percent_owner_flags() to verify a write
    actually landed (True/False) rather than trusting the parse
    result alone counted as "updated". None if the row is missing
    (shouldn't happen for a link this function's own caller just
    upserted) OR if the column is still genuinely NULL."""
    with _conn() as conn:
        row = conn.execute(
            "SELECT is_ten_percent_owner FROM insider_filings "
            "WHERE ticker = ? AND source = 'sec' AND link = ?",
            (ticker.strip().upper() if ticker else ticker, link),
        ).fetchone()
    if row is None or row[0] is None:
        return None
    return bool(row[0])


def ten_percent_flag_recheck_done():
    """True once the TASK 137 PART A2 one-off is_ten_percent_owner
    reset has already run - checked BEFORE reset_false_ten_percent_
    owner_flags() so it never repeats on a later deploy."""
    with _conn() as conn:
        row = conn.execute("SELECT 1 FROM ten_percent_flag_recheck WHERE id = 1").fetchone()
    return row is not None


def mark_ten_percent_flag_recheck_done():
    with _conn() as conn:
        conn.execute(
            "INSERT INTO ten_percent_flag_recheck (id, done_at) VALUES (1, ?) "
            "ON CONFLICT(id) DO NOTHING",
            (_now(),),
        )


def reset_false_ten_percent_owner_flags():
    """TASK 137 PART A2 (Director-directed, owner-approved, 31 Dec
    2026, confirmed live on SEC): insider_engine._flag() used to only
    match the literal text "1" - newer SEC filings write "true"/
    "false" instead, so every one of those silently stored is_ten_
    percent_owner=False (never NULL - the parse genuinely ran, it
    just read the wrong answer). Sets is_ten_percent_owner back to
    NULL for every 'sec' row CURRENTLY stored as False/0 (NEVER a row
    already NULL, and NEVER a row already True - this is a re-check
    of a specific wrong answer, not a blanket wipe) so the EXISTING
    backfill machinery (run_full_backfill_ten_percent_owner_flags() -
    same lock, 0.25s pacing, hard ceiling, verified re-read) re-parses
    them with the now-fixed _flag(). Returns the number of rows
    reset - the caller (insider_engine.reset_ten_percent_owner_flags_
    for_recheck_once()) logs it."""
    with _conn() as conn:
        cur = conn.execute(
            "UPDATE insider_filings SET is_ten_percent_owner = NULL "
            "WHERE source = 'sec' AND is_ten_percent_owner = 0"
        )
        return cur.rowcount


def get_foreign_issuer_flag(ticker):
    """True/False (cached), or None if never checked yet -
    insider_engine.is_foreign_private_issuer_sec()'s own cache read."""
    if not ticker:
        return None
    with _conn() as conn:
        row = conn.execute(
            "SELECT is_foreign FROM foreign_issuer_flag WHERE ticker = ?",
            (ticker.strip().upper(),),
        ).fetchone()
    return bool(row[0]) if row else None


def set_foreign_issuer_flag(ticker, is_foreign):
    if not ticker:
        return
    with _conn() as conn:
        conn.execute(
            """INSERT INTO foreign_issuer_flag (ticker, is_foreign, checked_at)
               VALUES (?, ?, ?)
               ON CONFLICT(ticker) DO UPDATE SET
                 is_foreign = excluded.is_foreign, checked_at = excluded.checked_at""",
            (ticker.strip().upper(), 1 if is_foreign else 0, _now()),
        )


def should_refetch(ticker, max_age_hours=24):
    if not ticker:
        return True
    with _conn() as conn:
        row = conn.execute(
            "SELECT last_fetched_at FROM insider_fetch_log WHERE ticker = ?",
            (ticker.strip().upper(),),
        ).fetchone()
    if not row:
        return True
    try:
        last = datetime.fromisoformat(row[0])
    except ValueError:
        return True
    from datetime import timedelta
    return (datetime.now(timezone.utc) - last) > timedelta(hours=max_age_hours)


def mark_fetched(ticker):
    with _conn() as conn:
        conn.execute(
            """INSERT INTO insider_fetch_log (ticker, last_fetched_at) VALUES (?, ?)
               ON CONFLICT(ticker) DO UPDATE SET last_fetched_at = excluded.last_fetched_at""",
            (ticker.strip().upper(), _now()),
        )


# --------------------------------------------------------------------
# Buyback summary - one row per ticker, overwritten on every refresh.
# --------------------------------------------------------------------

def set_buyback_summary(ticker, kind, text, amount=None, currency=None, filed_at=None):
    with _conn() as conn:
        conn.execute(
            """INSERT INTO buyback_summary (ticker, kind, text, amount, currency, filed_at, updated_at)
                 VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(ticker) DO UPDATE SET
                 kind = excluded.kind, text = excluded.text, amount = excluded.amount,
                 currency = excluded.currency, filed_at = excluded.filed_at,
                 updated_at = excluded.updated_at""",
            (ticker.strip().upper(), kind, text, amount, currency, filed_at, _now()),
        )


def get_buyback_summary(ticker):
    if not ticker:
        return None
    with _conn() as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM buyback_summary WHERE ticker = ?", (ticker.strip().upper(),)
        ).fetchone()
    return dict(row) if row else None


# --------------------------------------------------------------------
# Scanner roll-up: net insider buying/selling value over the last 12
# months, for the Scanner's "Insider net 12m" column - computed from
# whatever filings DO have quantity+price (an unparsed filing simply
# doesn't contribute a number, same red-flag-free "no data" convention
# every other Scanner column already uses for a missing value).
# --------------------------------------------------------------------

def net_insider_value_12m(ticker):
    rows = filings_for(ticker, months=12)
    total = 0.0
    have_any = False
    for r in rows:
        if r["action"] not in ("BUY", "SELL"):
            continue
        if r["quantity"] is None or r["price"] is None:
            continue
        have_any = True
        value = r["quantity"] * r["price"]
        total += value if r["action"] == "BUY" else -value
    return round(total, 2) if have_any else None


def net_insider_values_for(tickers):
    """Batched version of net_insider_value_12m for a Scanner-sized list
    of tickers (the "Insider net 12m" column) - ONE query + one in-Python
    pass instead of opening a fresh SQLite connection per row, which a
    500-ticker scan table would otherwise do. {ticker: value or None}."""
    if not tickers:
        return {}
    upper = [t.strip().upper() for t in tickers if t]
    from datetime import timedelta
    cutoff = (datetime.now(timezone.utc) - timedelta(days=366)).strftime("%Y-%m-%d")
    placeholders = ",".join("?" for _ in upper)
    with _conn() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            f"""SELECT ticker, action, quantity, price FROM insider_filings
                  WHERE ticker IN ({placeholders}) AND action IN ('BUY', 'SELL')
                    AND quantity IS NOT NULL AND price IS NOT NULL
                    AND (filed_at IS NULL OR filed_at >= ?)""",
            (*upper, cutoff),
        ).fetchall()
    totals = {}
    for r in rows:
        v = r["quantity"] * r["price"]
        totals[r["ticker"]] = totals.get(r["ticker"], 0.0) + (v if r["action"] == "BUY" else -v)
    return {t: (round(totals[t], 2) if t in totals else None) for t in upper}
