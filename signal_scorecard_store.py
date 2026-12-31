"""
signal_scorecard_store.py

TASK 121D (Director-directed, owner-approved, 30 Dec 2026) - persistence
for the Signal scorecard: an independent, buy-and-hold track record of
how well Top 200 shortlisting performs. NOT shown on cards or in any
Top 200 tab - owner-only page, gated separately (see signal_scorecard_
render.py).

Why this is NOT built on signal_record/signal_cohort_result (TASK
121A/121A2), even though those tables already record nightly snapshots
and monthly-cohort returns for the exact same universe:
  - signal_record (and signal_record_index_close, pruned together) is
    retained only 2 YEARS (signal_record_store.prune_old_signal_
    records) - this feature needs price history for positions for up
    to 10 years, so a raw nightly row this feature depended on would
    be deleted out from under it long before most positions' own 10y
    checkpoint arrives.
  - signal_cohort_result re-enters EVERY still-qualifying ticker every
    month (a rolling cohort model - the Director's own spec elsewhere
    deliberately treats this as the "performance of what the model
    currently flags" lens) - this feature is the opposite: "bought
    ONCE, on the first night it ever appeared, held forever even after
    it drops out, re-entry keeps the ORIGINAL entry." Two genuinely
    different questions, kept as two genuinely different tables -
    signal_record/signal_cohort_result are read-only inputs here
    (yesterday's signal_record row tells us whether a ticker is NEW,
    and its own 6-signal fields at entry), never written to.

Three tables:

  signal_scorecard_position - one row per TICKER (the position
                           itself - "bought" exactly once). entry_date/
                           entry_price/entry_currency/entry_market are
                           captured ONCE and never overwritten by a
                           later re-entry (see upsert_position()'s own
                           docstring for the exact "already exists ->
                           no-op" contract this relies on). The 6
                           entry-night signal flags (sig_* columns) are
                           ALSO captured once, at entry, per the
                           Director's own "use the signals as recorded
                           on the position's entry night" instruction -
                           never recomputed later even if the company's
                           own current signals change. still_in_
                           top200 is the ONE field updated every night
                           (Table 6's own "still in / dropped out"
                           split) - not a historical fact, just
                           "true as of the last nightly update".
                           REBUILDABLE IN SPIRIT (first-entry date and
                           entry-night signals are both re-derivable
                           from signal_record's own history WHILE that
                           history still exists, i.e. within its own
                           2-year window) but kept as a real, standalone
                           HISTORY table since a position that's been
                           held for 3+ years has long outlived the
                           signal_record rows it could otherwise be
                           rebuilt from.

  signal_scorecard_price  - one row per (ticker, date): every tracked
                           position's own daily price, from its entry
                           date onward, continuing after it drops out
                           of Top 200 (unlike signal_ex_member_
                           tracking's own 12-month-only follow-up).
                           Retention: rolling 10 YEARS (same horizon
                           the scorecard's own longest check, 10y,
                           needs - a position's own price history is
                           worthless to this feature once it's older
                           than the longest check that could ever read
                           it).

  signal_scorecard_index_price - one row per (market, date): the SAME
                           close signal_record_index_close already
                           captures each night (signal_record_job.
                           capture_index_closes(), via INDEX_TICKERS),
                           copied into this table's own 10-year
                           retention so it outlives signal_record_
                           index_close's 2-year prune - this feature's
                           own "vs index" math needs the SAME 10-year
                           horizon its own position prices do.

Callers never touch SQL directly.
"""

import os
import sqlite3
from datetime import datetime, timedelta, timezone


def _data_dir():
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


DB_PATH = os.path.join(_data_dir(), "stocksdeepdive.db")

# The 6 entry-night signal columns, stored as 0/1 (never NULL - a
# position's own entry night always has a definite yes/no for every
# one of these, since compute_entry_signals() always returns a
# complete set of 6 booleans, never a partial one).
SIGNAL_COLUMNS = (
    "sig_top200_member", "sig_any_top20_tab", "sig_quality_on_sale",
    "sig_rising_stars", "sig_setback_or_gems", "sig_estimates_rising",
)


def _conn():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        f"""CREATE TABLE IF NOT EXISTS signal_scorecard_position (
            ticker TEXT PRIMARY KEY,
            entry_date TEXT NOT NULL,
            entry_price REAL NOT NULL,
            entry_currency TEXT,
            entry_market TEXT,
            entry_top20_tabs_json TEXT,
            entry_estimate_revision_direction TEXT,
            {", ".join(f"{c} INTEGER NOT NULL DEFAULT 0" for c in SIGNAL_COLUMNS)},
            signal_count INTEGER NOT NULL DEFAULT 0,
            still_in_top200 INTEGER NOT NULL DEFAULT 1,
            last_updated_date TEXT,
            created_at TEXT NOT NULL
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS signal_scorecard_price (
            ticker TEXT NOT NULL,
            date TEXT NOT NULL,
            price REAL,
            PRIMARY KEY (ticker, date)
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_scorecard_price_ticker "
                 "ON signal_scorecard_price(ticker)")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS signal_scorecard_index_price (
            market TEXT NOT NULL,
            date TEXT NOT NULL,
            close REAL,
            PRIMARY KEY (market, date)
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS signal_scorecard_job_state (
            key TEXT PRIMARY KEY,
            value TEXT
        )"""
    )
    return conn


LAST_PROCESSED_DATE_KEY = "last_processed_date"


def get_last_processed_date():
    """TASK 133 PART A1 (Director-directed, owner-approved, 31 Dec
    2026) - the most recent signal_record date the scorecard job has
    fully processed, or None if it has never run. Used by signal_
    scorecard_job.py's own catch-up loop to find every scan night
    still owed, starting from the EARLIEST saved night the first time
    it ever runs."""
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT value FROM signal_scorecard_job_state WHERE key = ?",
            (LAST_PROCESSED_DATE_KEY,))
        row = cur.fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def set_last_processed_date(date):
    """Set ONLY after a date's own 4-part update has fully succeeded -
    never before, so a crash mid-run is retried from the same date on
    the next call, never silently skipped."""
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO signal_scorecard_job_state (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (LAST_PROCESSED_DATE_KEY, date))
        conn.commit()
    finally:
        conn.close()


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _position_row_to_dict(row):
    (ticker, entry_date, entry_price, entry_currency, entry_market,
     entry_top20_tabs_json, entry_estimate_revision_direction) = row[:7]
    sig_values = row[7:7 + len(SIGNAL_COLUMNS)]
    signal_count, still_in_top200, last_updated_date, created_at = row[7 + len(SIGNAL_COLUMNS):]
    import json
    d = {
        "ticker": ticker, "entry_date": entry_date, "entry_price": entry_price,
        "entry_currency": entry_currency, "entry_market": entry_market,
        "entry_top20_tabs": json.loads(entry_top20_tabs_json) if entry_top20_tabs_json else [],
        "entry_estimate_revision_direction": entry_estimate_revision_direction,
        "signal_count": signal_count,
        "still_in_top200": bool(still_in_top200),
        "last_updated_date": last_updated_date, "created_at": created_at,
    }
    for col, val in zip(SIGNAL_COLUMNS, sig_values):
        d[col] = bool(val)
    return d


_POSITION_SELECT_COLS = (
    "ticker, entry_date, entry_price, entry_currency, entry_market, "
    "entry_top20_tabs_json, entry_estimate_revision_direction, "
    + ", ".join(SIGNAL_COLUMNS) +
    ", signal_count, still_in_top200, last_updated_date, created_at"
)


def create_position_if_new(ticker, entry_date, entry_price, entry_currency, entry_market,
                            entry_top20_tabs, entry_estimate_revision_direction, signals):
    """Creates ONE position row for `ticker`, ONLY if it doesn't
    already exist - a re-entry (the ticker already has a position from
    an earlier night) is a strict no-op, per the Director's own "if it
    leaves and comes back, it keeps its ORIGINAL entry (no new
    position)" instruction. `signals` is a dict of {col_name: bool}
    for every name in SIGNAL_COLUMNS (compute_entry_signals()'s own
    return shape) - signal_count is derived here, never passed in, so
    it can never drift from the individual flags. Returns True if a
    NEW position was created, False if one already existed (including
    on any race - the INSERT OR IGNORE below is atomic)."""
    import json
    conn = _conn()
    try:
        signal_count = sum(1 for c in SIGNAL_COLUMNS if signals.get(c))
        cols = ("ticker, entry_date, entry_price, entry_currency, entry_market, "
                "entry_top20_tabs_json, entry_estimate_revision_direction, "
                + ", ".join(SIGNAL_COLUMNS) +
                ", signal_count, still_in_top200, last_updated_date, created_at")
        placeholders = ", ".join("?" for _ in range(11 + len(SIGNAL_COLUMNS)))
        values = [
            ticker, entry_date, entry_price, entry_currency, entry_market,
            json.dumps(entry_top20_tabs or []), entry_estimate_revision_direction,
        ] + [1 if signals.get(c) else 0 for c in SIGNAL_COLUMNS] + [
            signal_count, 1, entry_date, _now_iso(),
        ]
        cur = conn.execute(
            f"INSERT OR IGNORE INTO signal_scorecard_position ({cols}) "
            f"VALUES ({placeholders})", values,
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def get_position(ticker):
    conn = _conn()
    try:
        cur = conn.execute(
            f"SELECT {_POSITION_SELECT_COLS} FROM signal_scorecard_position WHERE ticker = ?",
            (ticker,),
        )
        row = cur.fetchone()
        return _position_row_to_dict(row) if row else None
    finally:
        conn.close()


def all_positions():
    """Every position ever created, oldest first - the scorecard's own
    "every table is built from this" base set."""
    conn = _conn()
    try:
        cur = conn.execute(
            f"SELECT {_POSITION_SELECT_COLS} FROM signal_scorecard_position "
            "ORDER BY entry_date ASC"
        )
        return [_position_row_to_dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def all_position_tickers():
    """[ticker, ...] - every ticker that already has a position, for
    the nightly job's own "who's new tonight" check without pulling
    every position's full row just to read its ticker."""
    conn = _conn()
    try:
        cur = conn.execute("SELECT ticker FROM signal_scorecard_position")
        return [r[0] for r in cur.fetchall()]
    finally:
        conn.close()


def update_still_in_top200(ticker, still_in_top200, date):
    conn = _conn()
    try:
        conn.execute(
            "UPDATE signal_scorecard_position SET still_in_top200 = ?, last_updated_date = ? "
            "WHERE ticker = ?",
            (1 if still_in_top200 else 0, date, ticker),
        )
        conn.commit()
    finally:
        conn.close()


def append_price(ticker, date, price):
    """Idempotent (same convention as every other upsert in this
    codebase) - safe to call again for the same (ticker, date) if the
    nightly job ever re-runs for a night."""
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO signal_scorecard_price (ticker, date, price) VALUES (?, ?, ?) "
            "ON CONFLICT(ticker, date) DO UPDATE SET price = excluded.price",
            (ticker, date, price),
        )
        conn.commit()
    finally:
        conn.close()


def price_series(ticker, start_date=None, end_date=None):
    """[(date, price), ...] ascending, for `ticker` - the period-return
    math's own direct input (same shape signal_record_engine.compute_
    cohort_result()'s own `daily_prices` parameter already takes, so
    that module's _price_on_or_before()/_add_months() can be reused
    here unchanged)."""
    conn = _conn()
    try:
        sql = "SELECT date, price FROM signal_scorecard_price WHERE ticker = ?"
        params = [ticker]
        if start_date is not None:
            sql += " AND date >= ?"
            params.append(start_date)
        if end_date is not None:
            sql += " AND date <= ?"
            params.append(end_date)
        sql += " ORDER BY date ASC"
        cur = conn.execute(sql, params)
        return cur.fetchall()
    finally:
        conn.close()


def latest_price_date(ticker):
    """The most recent date this ticker has a price row for, or None -
    used by the nightly job to know whether tonight's own price has
    already been appended (idempotent re-run guard, cheaper than
    re-fetching a price just to upsert the same value again)."""
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT MAX(date) FROM signal_scorecard_price WHERE ticker = ?", (ticker,))
        row = cur.fetchone()
        return row[0] if row and row[0] else None
    finally:
        conn.close()


def append_index_price(market, date, close):
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO signal_scorecard_index_price (market, date, close) VALUES (?, ?, ?) "
            "ON CONFLICT(market, date) DO UPDATE SET close = excluded.close",
            (market, date, close),
        )
        conn.commit()
    finally:
        conn.close()


def index_price_series(market, start_date=None, end_date=None):
    conn = _conn()
    try:
        sql = "SELECT date, close FROM signal_scorecard_index_price WHERE market = ?"
        params = [market]
        if start_date is not None:
            sql += " AND date >= ?"
            params.append(start_date)
        if end_date is not None:
            sql += " AND date <= ?"
            params.append(end_date)
        sql += " ORDER BY date ASC"
        cur = conn.execute(sql, params)
        return cur.fetchall()
    finally:
        conn.close()


def prune_old_prices(log=print, retention_days=3650):
    """10-year rolling retention (the scorecard's own longest check) -
    same calling convention as signal_record_store's own prune_old_*
    functions (called from scheduler_engine's nightly volume-check
    job). Never raises. Position rows themselves (signal_scorecard_
    position) are NEVER pruned - a position's own entry fact/signals
    are the permanent record this whole feature exists to keep, even
    once its OWN price history has aged out."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).strftime("%Y-%m-%d")
    try:
        conn = _conn()
        try:
            cur1 = conn.execute("DELETE FROM signal_scorecard_price WHERE date < ?", (cutoff,))
            n1 = max(cur1.rowcount, 0)
            cur2 = conn.execute("DELETE FROM signal_scorecard_index_price WHERE date < ?", (cutoff,))
            n2 = max(cur2.rowcount, 0)
            conn.commit()
        finally:
            conn.close()
        if n1 or n2:
            log(f"[signal_scorecard_store] pruned {n1} price row(s), {n2} index-price row(s) "
                f"older than {cutoff}")
        return n1 + n2
    except Exception as e:
        log(f"[signal_scorecard_store] prune_old_prices failed: {e}")
        return 0


def estimated_table_size_bytes():
    """Same dbstat-first, row-count-estimate-fallback shape as signal_
    record_store.estimated_table_size_bytes() - the Director's own
    "report storage estimate" instruction, grounded in the real tables
    rather than a guess."""
    conn = _conn()
    try:
        total = 0
        for table in ("signal_scorecard_position", "signal_scorecard_price",
                      "signal_scorecard_index_price"):
            try:
                cur = conn.execute("SELECT SUM(pgsize) FROM dbstat WHERE name = ?", (table,))
                size = cur.fetchone()[0]
                if size:
                    total += size
            except sqlite3.OperationalError:
                cur = conn.execute(f"SELECT COUNT(*) FROM {table}")
                total += cur.fetchone()[0] * 60
        return total
    finally:
        conn.close()
