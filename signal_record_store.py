"""
signal_record_store.py

Persistence for TASK 121A (Director-directed, urgent, 27 Dec 2026,
PART A) - the nightly "signal record": one full row per company per
scan day for every company shown on the Top 200 page in ANY tab (Top
200, every Top 20 tab, Quality on sale, Near the cut-off, Risk/
reward, Top 20 Rising Stars, Temporary setback, Cyclical gems), plus
the estimate-revision figures (A3), the market index closes used to
benchmark those companies (A1's own instruction), ex-member price-
only follow-up rows (A2), and the monthly cohort result lines every
scorecard table (TASK 121D) is built from (A4).

This is NEW, genuinely HISTORICAL data - the site's own track record,
real to lose, same bucket as score_history/top100_pool (db_backup_
engine.BACKUP_TABLES["HISTORY"]), never REBUILDABLE: a missed night
can never be reconstructed after the fact (the Top 200/Rising Stars/
Temp setback/Cyclical gems pages do not keep their own daily history
either - see this module's own retention functions for the exact
precedent and reasoning).

Four tables:

  signal_record         - one row per (date, ticker). row_type is
                           "full" (the company was shown on the Top
                           200 page in some tab that night) or
                           "price_only" (an ex-member still inside its
                           12-month follow-up window - see A2). A full
                           row's own per-tab/per-score fields are
                           NULL (with a reason recorded in missing_
                           reason_json) when that tab's own job hadn't
                           finished for the night yet - never 0/false,
                           same "NULL means unknown, never guessed"
                           convention rising_stars_snapshot already
                           uses (see that module's own docstring).
                           Retention: rolling 2 YEARS (A5).

  signal_record_index_close - one row per (date, market): that
                           market's benchmark index close for that
                           scan day (A1's "store each market's index
                           close each day"). Same 2-year retention as
                           signal_record (it exists only to pair
                           against signal_record rows).

  signal_ex_member_tracking - one row per ticker: the LAST night it
                           had a "full" row, and the date its price-
                           only follow-up window closes (last_full_
                           date + 12 months). Drives A2: a ticker
                           missing from tonight's "shown on the page"
                           set, but still inside its own tracking_
                           until date, gets a price_only row tonight;
                           once tracking_until passes, it's left
                           alone (no further rows at all) until it
                           returns to the page and starts a new full-
                           row streak. REBUILDABLE in spirit (it is
                           fully re-derivable from signal_record's own
                           history), but kept small and separate so
                           nightly writers never need to scan the full
                           history table just to know who to follow.

  signal_cohort_result  - one row per (cohort_date, window_months,
                           ticker) (A4): the monthly cohort's own
                           result lines, computed once each window
                           FINISHES (1/3/6/12 months after cohort_
                           date) and never recomputed afterward.
                           Retention: rolling 10 YEARS (A5) - this is
                           what every TASK 121D scorecard table reads,
                           so it outlives the raw nightly rows it was
                           computed from on purpose.

Callers never touch SQL directly.
"""

import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone


def _data_dir():
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


DB_PATH = os.path.join(_data_dir(), "stocksdeepdive.db")

# signal_record's own non-key columns, kept as one tuple so the
# CREATE TABLE/INSERT/row-to-dict conversion all share a single
# source of truth rather than three places that could drift apart
# (same convention rising_stars_store._SNAPSHOT_INFO_FIELDS uses).
_RECORD_FIELDS = (
    "currency", "price",
    "top200_member", "top200_rank",
    "top20_tabs_json",
    "quality_on_sale",
    "near_cutoff", "near_cutoff_gap",
    "risk_reward_business_risk", "risk_reward_upside_pct",
    "rising_stars", "rising_stars_rank",
    "temp_setback_pass", "temp_setback_colour", "temp_setback_verdict",
    "cyclical_gems_pass", "cyclical_gems_colour",
    "value_score", "quality_score", "moat_label",
    "dimension_scores_json",
    "support_near", "support_distance_pct",
    "next_year_eps", "next_year_revenue",
    "estimate_revision_90d_pct", "estimate_revision_direction",
    "industry_label", "industry_tailwind_headwind",
    "missing_reason_json",
    # TASK 141 (Director-directed, owner-approved, 1 Jan 2027) -
    # "pool" | "tab_entry" | "fallback" | None (None means missing_
    # reason["price"] is set instead) - where THIS row's own price/
    # currency actually came from, see signal_record_engine.build_
    # signal_row()'s own docstring.
    "price_source",
)

# Which of the above are booleans (stored as 0/1/NULL) vs free-form -
# used only by _row_to_dict() to convert back to True/False/None on
# read, since SQLite itself has no boolean type.
_BOOL_FIELDS = (
    "top200_member", "quality_on_sale", "near_cutoff", "rising_stars",
    "temp_setback_pass", "cyclical_gems_pass", "support_near",
)


def _conn():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        f"""CREATE TABLE IF NOT EXISTS signal_record (
            date TEXT NOT NULL,
            ticker TEXT NOT NULL,
            market TEXT,
            row_type TEXT NOT NULL,
            {", ".join(f"{f} TEXT" if f.endswith("_json") or f in
                       ("currency", "temp_setback_colour", "temp_setback_verdict",
                        "cyclical_gems_colour", "moat_label", "estimate_revision_direction",
                        "industry_label", "industry_tailwind_headwind", "price_source")
                       else f"{f} REAL" if f in
                       ("price", "near_cutoff_gap", "risk_reward_business_risk",
                        "risk_reward_upside_pct", "value_score", "quality_score",
                        "support_distance_pct", "next_year_eps", "next_year_revenue",
                        "estimate_revision_90d_pct")
                       else f"{f} INTEGER" for f in _RECORD_FIELDS)},
            created_at TEXT NOT NULL,
            PRIMARY KEY (date, ticker)
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_signal_record_ticker ON signal_record(ticker)")
    # TASK 141 (Director-directed, owner-approved, 1 Jan 2027) - guarded
    # ALTER, same pattern fx_decision_store.py/temp_setback_store.py
    # already use (sqlite has no "ADD COLUMN IF NOT EXISTS"; a no-op
    # once the column is already there on an already-deployed DB).
    try:
        conn.execute("ALTER TABLE signal_record ADD COLUMN price_source TEXT")
    except sqlite3.OperationalError:
        pass
    conn.execute(
        """CREATE TABLE IF NOT EXISTS signal_record_index_close (
            date TEXT NOT NULL,
            market TEXT NOT NULL,
            index_ticker TEXT,
            close REAL,
            PRIMARY KEY (date, market)
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS signal_ex_member_tracking (
            ticker TEXT PRIMARY KEY,
            last_full_date TEXT NOT NULL,
            tracking_until TEXT NOT NULL
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS signal_cohort_result (
            cohort_date TEXT NOT NULL,
            window_months INTEGER NOT NULL,
            ticker TEXT NOT NULL,
            market TEXT,
            signals_json TEXT,
            signal_count INTEGER,
            return_pct REAL,
            index_return_pct REAL,
            worst_drawdown_pct REAL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (cohort_date, window_months, ticker)
        )"""
    )
    return conn


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _row_to_dict(date, ticker, market, row_type, values, created_at):
    d = {"date": date, "ticker": ticker, "market": market, "row_type": row_type,
         "created_at": created_at}
    for field, value in zip(_RECORD_FIELDS, values):
        if field.endswith("_json"):
            d[field[:-5]] = json.loads(value) if value is not None else None
        elif field in _BOOL_FIELDS:
            d[field] = bool(value) if value is not None else None
        else:
            d[field] = value
    return d


def save_signal_record(date, ticker, market, row_type, fields):
    """Upserts ONE row for (date, ticker). `fields` is a dict using
    the PLAIN names (e.g. "top20_tabs" not "top20_tabs_json", "top200_
    member" as True/False/None) - this function handles the JSON/bool
    encoding. Any field not given is stored as NULL (the "missing
    reason" convention belongs in fields["missing_reason"], a dict of
    {field_name: reason}). Idempotent: calling this again for the same
    (date, ticker) overwrites the row - the nightly job's own "idempotent"
    requirement (A1) relies on this rather than a separate upsert-vs-
    insert branch."""
    conn = _conn()
    try:
        values = []
        for field in _RECORD_FIELDS:
            plain = field[:-5] if field.endswith("_json") else field
            raw = fields.get(plain)
            if field.endswith("_json"):
                values.append(json.dumps(raw) if raw is not None else None)
            elif field in _BOOL_FIELDS and raw is not None:
                values.append(1 if raw else 0)
            else:
                values.append(raw)
        now = _now_iso()
        cols = ", ".join(["date", "ticker", "market", "row_type"] + list(_RECORD_FIELDS) + ["created_at"])
        placeholders = ", ".join("?" for _ in range(4 + len(_RECORD_FIELDS) + 1))
        updates = ", ".join(f"{f} = excluded.{f}" for f in list(_RECORD_FIELDS) + ["created_at", "market"])
        conn.execute(
            f"INSERT INTO signal_record ({cols}) VALUES ({placeholders}) "
            f"ON CONFLICT(date, ticker) DO UPDATE SET {updates}",
            [date, ticker, market, row_type] + values + [now],
        )
        conn.commit()
    finally:
        conn.close()


def get_signal_record(date, ticker):
    """One row (as a dict, see _row_to_dict()) or None."""
    conn = _conn()
    try:
        cur = conn.execute(
            f"SELECT market, row_type, {', '.join(_RECORD_FIELDS)}, created_at "
            "FROM signal_record WHERE date = ? AND ticker = ?",
            (date, ticker),
        )
        row = cur.fetchone()
        if not row:
            return None
        market, row_type = row[0], row[1]
        values = row[2:2 + len(_RECORD_FIELDS)]
        created_at = row[-1]
        return _row_to_dict(date, ticker, market, row_type, values, created_at)
    finally:
        conn.close()


def get_signal_history(ticker, limit=None):
    """Every saved row for `ticker`, NEWEST FIRST (A7's own "Signal
    history" Deep Dive table reads this directly). `limit` caps how
    many rows come back; None (default) returns the ticker's full
    2-year retained history."""
    conn = _conn()
    try:
        sql = (f"SELECT date, market, row_type, {', '.join(_RECORD_FIELDS)}, created_at "
               "FROM signal_record WHERE ticker = ? ORDER BY date DESC")
        params = [ticker]
        if limit:
            sql += " LIMIT ?"
            params.append(limit)
        cur = conn.execute(sql, params)
        out = []
        for row in cur.fetchall():
            date, market, row_type = row[0], row[1], row[2]
            values = row[3:3 + len(_RECORD_FIELDS)]
            created_at = row[-1]
            out.append(_row_to_dict(date, ticker, market, row_type, values, created_at))
        return out
    finally:
        conn.close()


def get_latest_estimate_revisions(tickers):
    """TASK 121A2 PART A3 (display): {ticker: {"direction", "pct",
    "date"}} for every ticker in `tickers` that has at least one
    saved signal_record row with a non-None estimate_revision_
    direction - the LATEST such row per ticker. One query for the
    whole batch (built to render up to ~200 Top 200 cards without 200
    separate DB reads, same "batch read, not N reads" convention as
    every other per-card data source on that page). A ticker absent
    from the result simply has no estimate-revision data yet - never
    a KeyError, the caller treats a missing key the same as None."""
    tickers = [t for t in (tickers or []) if t]
    if not tickers:
        return {}
    conn = _conn()
    try:
        placeholders = ",".join("?" for _ in tickers)
        cur = conn.execute(
            f"SELECT ticker, date, estimate_revision_direction, estimate_revision_90d_pct "
            f"FROM signal_record WHERE ticker IN ({placeholders}) "
            f"AND estimate_revision_direction IS NOT NULL "
            f"AND date = (SELECT MAX(date) FROM signal_record AS s2 "
            f"WHERE s2.ticker = signal_record.ticker AND s2.estimate_revision_direction IS NOT NULL)",
            tickers,
        )
        out = {}
        for ticker, date, direction, pct in cur.fetchall():
            out[ticker] = {"direction": direction, "pct": pct, "date": date}
        return out
    finally:
        conn.close()


def tickers_with_full_row(date):
    """[ticker, ...] - every ticker that already has a "full" row for
    `date` - used by the nightly job to know which of tonight's ex-
    member candidates to SKIP (already written fresh tonight) and, the
    morning after, by the ex-member sweep to know who just dropped off
    the page."""
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT ticker FROM signal_record WHERE date = ? AND row_type = 'full'", (date,))
        return [r[0] for r in cur.fetchall()]
    finally:
        conn.close()


def distinct_full_row_dates(since_date=None):
    """TASK 133 PART A1 (Director-directed, owner-approved, 31 Dec
    2026) - every distinct date that has at least one "full" row,
    ascending - used by signal_scorecard_job.py's own catch-up loop to
    find every scan night it hasn't processed yet, starting from the
    EARLIEST saved night (never just "tonight"). `since_date`
    (optional) filters to date >= since_date, so a catch-up run only
    re-reads nights after its own last-processed marker, not the
    entire history every time."""
    conn = _conn()
    try:
        sql = "SELECT DISTINCT date FROM signal_record WHERE row_type = 'full'"
        params = []
        if since_date is not None:
            sql += " AND date >= ?"
            params.append(since_date)
        sql += " ORDER BY date ASC"
        cur = conn.execute(sql, params)
        return [r[0] for r in cur.fetchall()]
    finally:
        conn.close()


def save_index_close(date, market, index_ticker, close):
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO signal_record_index_close (date, market, index_ticker, close) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(date, market) DO UPDATE SET "
            "index_ticker = excluded.index_ticker, close = excluded.close",
            (date, market, index_ticker, close),
        )
        conn.commit()
    finally:
        conn.close()


def get_index_close(date, market):
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT close FROM signal_record_index_close WHERE date = ? AND market = ?",
            (date, market))
        row = cur.fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def index_close_series(market, start_date, end_date):
    """[(date, close), ...] ascending, for cohort-window return math
    (A4) - both bounds inclusive."""
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT date, close FROM signal_record_index_close "
            "WHERE market = ? AND date >= ? AND date <= ? ORDER BY date ASC",
            (market, start_date, end_date))
        return cur.fetchall()
    finally:
        conn.close()


def mark_full_row_tonight(ticker, date):
    """A2: upserts this ticker's own tracking row so its 12-month
    follow-up window restarts from TONIGHT - called once per ticker
    that gets a "full" signal_record row tonight (whether it's a
    brand-new company or a returning ex-member). last_full_date is
    always today's date; tracking_until is last_full_date + 12
    months (365 days - the spec's own "12 months", no calendar-month
    arithmetic needed for a rolling window this coarse)."""
    conn = _conn()
    try:
        until = (datetime.strptime(date, "%Y-%m-%d") + timedelta(days=365)).strftime("%Y-%m-%d")
        conn.execute(
            "INSERT INTO signal_ex_member_tracking (ticker, last_full_date, tracking_until) "
            "VALUES (?, ?, ?) ON CONFLICT(ticker) DO UPDATE SET "
            "last_full_date = excluded.last_full_date, tracking_until = excluded.tracking_until",
            (ticker, date, until),
        )
        conn.commit()
    finally:
        conn.close()


def ex_members_due_for_price_only(date, exclude_tickers=()):
    """A2: [ticker, ...] - every ticker whose OWN tracking_until is
    still >= `date` (its 12-month follow-up window hasn't closed yet)
    AND isn't in `exclude_tickers` (tonight's own full-row set - a
    ticker already getting a full row tonight never ALSO gets a price-
    only row). A ticker past its own tracking_until is simply absent
    from this list - the caller writes nothing further for it, per
    A2's own "then stop" instruction; its tracking row is left in
    place (harmless, tiny, and it's the only record of when it was
    last seen) rather than deleted."""
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT ticker FROM signal_ex_member_tracking WHERE tracking_until >= ?", (date,))
        candidates = [r[0] for r in cur.fetchall()]
        exclude = set(exclude_tickers or ())
        return [t for t in candidates if t not in exclude]
    finally:
        conn.close()


def save_cohort_result(cohort_date, window_months, ticker, market, signals, signal_count,
                        return_pct, index_return_pct, worst_drawdown_pct):
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO signal_cohort_result (cohort_date, window_months, ticker, market, "
            "signals_json, signal_count, return_pct, index_return_pct, worst_drawdown_pct, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(cohort_date, window_months, ticker) DO UPDATE SET "
            "market = excluded.market, signals_json = excluded.signals_json, "
            "signal_count = excluded.signal_count, return_pct = excluded.return_pct, "
            "index_return_pct = excluded.index_return_pct, "
            "worst_drawdown_pct = excluded.worst_drawdown_pct, created_at = excluded.created_at",
            (cohort_date, window_months, ticker, market, json.dumps(signals or []),
             signal_count, return_pct, index_return_pct, worst_drawdown_pct, _now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


def cohort_results(window_months=None, since_date=None):
    """[{"cohort_date", "window_months", "ticker", "market", "signals",
    "signal_count", "return_pct", "index_return_pct", "worst_drawdown_
    pct"}, ...] - TASK 121D's scorecard tables read this. Both filters
    optional; `since_date` filters on cohort_date >= since_date."""
    conn = _conn()
    try:
        sql = ("SELECT cohort_date, window_months, ticker, market, signals_json, signal_count, "
               "return_pct, index_return_pct, worst_drawdown_pct FROM signal_cohort_result WHERE 1=1")
        params = []
        if window_months is not None:
            sql += " AND window_months = ?"
            params.append(window_months)
        if since_date is not None:
            sql += " AND cohort_date >= ?"
            params.append(since_date)
        cur = conn.execute(sql, params)
        out = []
        for row in cur.fetchall():
            out.append({
                "cohort_date": row[0], "window_months": row[1], "ticker": row[2], "market": row[3],
                "signals": json.loads(row[4]) if row[4] else [],
                "signal_count": row[5], "return_pct": row[6],
                "index_return_pct": row[7], "worst_drawdown_pct": row[8],
            })
        return out
    finally:
        conn.close()


def prune_old_signal_records(log=print, retention_days=730):
    """A5: deletes signal_record + signal_record_index_close rows
    older than `retention_days` (2 years, per the spec) - called from
    scheduler_engine's nightly volume-check job, same convention/same
    slot as admin_metrics_store.prune_old_signin_hashes() and every
    other rolling-retention prune there. Never raises."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).strftime("%Y-%m-%d")
    try:
        conn = _conn()
        try:
            cur1 = conn.execute("DELETE FROM signal_record WHERE date < ?", (cutoff,))
            n1 = max(cur1.rowcount, 0)
            cur2 = conn.execute("DELETE FROM signal_record_index_close WHERE date < ?", (cutoff,))
            n2 = max(cur2.rowcount, 0)
            conn.commit()
        finally:
            conn.close()
        if n1 or n2:
            log(f"[signal_record_store] pruned {n1} signal_record row(s), {n2} index-close row(s) "
                f"older than {cutoff}")
        return n1 + n2
    except Exception as e:
        log(f"[signal_record_store] prune_old_signal_records failed: {e}")
        return 0


def prune_old_cohort_results(log=print, retention_days=3650):
    """A5: deletes signal_cohort_result rows older than `retention_
    days` (10 years, per the spec) - same calling convention as
    prune_old_signal_records() above. Never raises."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).strftime("%Y-%m-%d")
    try:
        conn = _conn()
        try:
            cur = conn.execute("DELETE FROM signal_cohort_result WHERE cohort_date < ?", (cutoff,))
            n = max(cur.rowcount, 0)
            conn.commit()
        finally:
            conn.close()
        if n:
            log(f"[signal_record_store] pruned {n} signal_cohort_result row(s) older than {cutoff}")
        return n
    except Exception as e:
        log(f"[signal_record_store] prune_old_cohort_results failed: {e}")
        return 0


def row_count_for_date(date):
    conn = _conn()
    try:
        cur = conn.execute("SELECT COUNT(*) FROM signal_record WHERE date = ?", (date,))
        return cur.fetchone()[0]
    finally:
        conn.close()


def estimated_table_size_bytes():
    """A5's own "measured row size... projected size" requirement -
    reads SQLite's own page accounting for just this module's 4
    tables (dbstat is unavailable on some builds, so this falls back
    to a row-count x average-row-size estimate rather than failing)."""
    conn = _conn()
    try:
        total = 0
        for table in ("signal_record", "signal_record_index_close",
                       "signal_ex_member_tracking", "signal_cohort_result"):
            try:
                cur = conn.execute(
                    "SELECT SUM(pgsize) FROM dbstat WHERE name = ?", (table,))
                size = cur.fetchone()[0]
                if size:
                    total += size
            except sqlite3.OperationalError:
                # dbstat virtual table not compiled in - estimate instead.
                cur = conn.execute(f"SELECT COUNT(*) FROM {table}")
                total += cur.fetchone()[0] * 500
        return total
    finally:
        conn.close()
