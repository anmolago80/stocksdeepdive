"""
rising_stars_store.py

Persistence for TASK 90 (Director-directed, owner-approved 3 Dec
2026) - the "Top 20 Rising Stars" tab. Three tables, same SQLite
file/volume-resolution rule as every other *_store.py on this site:

  rising_stars_snapshot      - one row per ticker, LATEST values only
                                (never a history), captured from the
                                `info`/`cashflow_df` objects nightly_
                                scan.py's own analyze_ticker_lite()
                                already fetches for every scanned
                                ticker - no new Yahoo call. A missing
                                field is NULL, never 0 or guessed (see
                                nightly_scan.py's own capture comment
                                for why this matters for the gates
                                below).
  rising_stars_income_cache  - one row per ticker, cached ONLY for a
                                pre-filter survivor whose income
                                statement rising_stars_engine.py's
                                own conditional job actually fetched
                                (the "no unconditional new Yahoo call
                                per ticker per night" rule - see that
                                job's own docstring in nightly_scan.py)
                                - never refetched inside 90 days unless
                                a newer mostRecentQuarter shows up.
  rising_stars_info_failure_nights - one row per UTC calendar date on
                                which the MAIN nightly scan logged an
                                ".info fetch failure" warning for any
                                universe (nightly_scan.INFO_FAILURE_
                                RATE_DEGRADED_THRESHOLD) - the signal
                                the Rising Stars job's own "skip the
                                whole night" rule reads, so it never
                                piles a second round of Yahoo calls on
                                top of a night Yahoo was already
                                unhappy with. Recorded by nightly_scan.
                                py itself, in a non-fatal try/except
                                (same convention as top100_store.
                                save_selection_diag()'s own call site) -
                                a failure here never breaks the main
                                scan.

  rising_stars_saved_run     - TASK 90f (10 Dec 2026): the nightly
                                job's own already-computed ranking
                                result (rows/funnel/no_data_by_gate/
                                near_misses) for its MOST RECENT run
                                only - the Rising Stars tab renders
                                this saved result, never recomputing
                                ranked_rising_stars()/evaluate_gates()
                                live at render time.

All four are REBUILDABLE (db_backup_engine.REBUILDABLE_TABLES) - a
fresh snapshot/cache/saved-run rebuilds itself from next night's
scan, and a missing info-failure-night row only ever means "assume
no failure", never a correctness problem worth backing up.

Callers never touch SQL directly.
"""

import json
import os
import sqlite3
from datetime import datetime, timezone


def _data_dir():
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


DB_PATH = os.path.join(_data_dir(), "stocksdeepdive.db")

# rising_stars_snapshot's own 9 `info`-sourced NUMERIC fields - kept as
# one tuple so save_snapshot()/get_snapshot()/all_snapshots() share a
# single source of truth for the column list, rather than three places
# that could silently drift apart.
_SNAPSHOT_INFO_FIELDS = (
    "total_revenue", "revenue_growth", "gross_margins", "operating_margins",
    "total_cash", "shares_outstanding", "operating_cashflow", "free_cashflow",
)
# Plain-text fields (never REAL) - company_name is the same free-ride
# capture as the numeric info fields (nightly_scan.py's own "Company
# Name" row value), kept here so the ranked table (top100_render.
# _render_rising_stars_tab()) never needs a second lookup just for a
# display name. first_trade_date (TASK 90d, 4 Dec 2026): info["first
# TradeDateEpochUtc"], as an ISO date string - the SAME free `info`
# object nightly_scan.py's own analyze_ticker_lite() already has in
# hand (no new Yahoo call) - used by rising_stars_engine.gate_dilution()
# to exclude a recent IPO's own share-count jump from its dilution
# measurement.
_SNAPSHOT_TEXT_FIELDS = ("most_recent_quarter", "company_name", "first_trade_date")
# The 5 cashflow_df-sourced annual arrays (latest 4 years where present,
# most-recent-first) - stored as JSON text, same "<name>_json" column
# convention top100_store.py's own dims/custom_id_map columns use.
_SNAPSHOT_ANNUAL_FIELDS = ("ocf_annual", "capex_annual", "fcf_annual", "da_annual", "sbc_annual")

_INCOME_CACHE_ANNUAL_FIELDS = (
    "total_revenue_annual", "gross_profit_annual", "operating_income_annual",
    "research_and_development_annual", "diluted_average_shares_annual",
)


def _conn():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        f"""CREATE TABLE IF NOT EXISTS rising_stars_snapshot (
            ticker TEXT PRIMARY KEY,
            as_of TEXT,
            {", ".join(f"{f} REAL" for f in _SNAPSHOT_INFO_FIELDS)},
            {", ".join(f"{f} TEXT" for f in _SNAPSHOT_TEXT_FIELDS)},
            {", ".join(f"{f}_json TEXT" for f in _SNAPSHOT_ANNUAL_FIELDS)}
        )"""
    )
    conn.execute(
        f"""CREATE TABLE IF NOT EXISTS rising_stars_income_cache (
            ticker TEXT PRIMARY KEY,
            fetched_at TEXT,
            most_recent_quarter_at_fetch TEXT,
            {", ".join(f"{f}_json TEXT" for f in _INCOME_CACHE_ANNUAL_FIELDS)}
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS rising_stars_info_failure_nights (
            run_night TEXT PRIMARY KEY
        )"""
    )
    # TASK 90f (10 Dec 2026): the nightly job's own already-computed
    # ranking, so the Rising Stars tab always reads the MOST RECENT
    # night's result instead of recomputing ranked_rising_stars()/
    # evaluate_gates() live at render time. TASK 99 (10 Dec 2026,
    # owner-approved): extended from ONE row to TWO (id=1 "current",
    # id=2 "previous") - its own "what changed" box needs tonight's
    # Rising Stars list diffed against the PREVIOUS saved run, which a
    # single always-overwritten row can't support. See save_ranked_
    # run()/get_saved_run()/get_previous_saved_run() below.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS rising_stars_saved_run (
            id INTEGER PRIMARY KEY CHECK (id IN (1, 2)),
            run_night TEXT NOT NULL,
            saved_at TEXT NOT NULL,
            payload_json TEXT NOT NULL
        )"""
    )
    # TASK 90d (4 Dec 2026): first_trade_date was added after TASK 90's
    # own rising_stars_snapshot table may already be live on production -
    # CREATE TABLE IF NOT EXISTS above is a no-op against an existing
    # table, so a guarded ALTER TABLE is the only way an already-
    # deployed DB picks up the new column (same pattern blog_store.py/
    # portfolio_store.py already use - sqlite has no "ADD COLUMN IF NOT
    # EXISTS"; ignored once the column is already there).
    try:
        conn.execute("ALTER TABLE rising_stars_snapshot ADD COLUMN first_trade_date TEXT")
    except sqlite3.OperationalError:
        pass
    # TASK 90c (Director-directed, 4 Dec 2026, fiscal-year alignment
    # fix): the snapshot (cashflow_df, captured every night) and the
    # income cache (income_stmt, fetched conditionally and cached up
    # to RISING_STARS_INCOME_CACHE_MAX_AGE_DAYS) are refreshed on
    # independent schedules - their own annual arrays can silently
    # drift a fiscal year apart. Each table now also stores the ISO
    # date (most-recent-first, same order/length as its own annual
    # arrays) its own statement's columns actually carry, so rising_
    # stars_engine.py can align two series by their REAL fiscal year
    # instead of assuming index 0 of one array is the same year as
    # index 0 of another. Guarded ALTER, same reason as first_trade_
    # date above (both tables' own CREATE TABLE IF NOT EXISTS may
    # already be live on production without this column).
    try:
        conn.execute("ALTER TABLE rising_stars_snapshot ADD COLUMN snapshot_fiscal_years_json TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        conn.execute("ALTER TABLE rising_stars_income_cache ADD COLUMN income_fiscal_years_json TEXT")
    except sqlite3.OperationalError:
        pass
    # TASK 98 (Director-directed, 10 Dec 2026) - the nightly AI research-
    # scoring queue for the Rising Stars top 20 (see nightly_scan.run_
    # rising_stars_job()'s own item-1 block and top100_engine.submit_
    # nightly_batch()'s own injection of this queue). Same "claim before
    # acting" shape as top100_store's own top100_oneoff_queue - a ticker
    # queued here is picked up and cleared by the very next submit_
    # nightly_batch() call. Separate table (not a reuse of top100_
    # oneoff_queue) because a Rising Stars entrant is typically OUTSIDE
    # tonight's Top 200 pool, so it needs its own company_name carried
    # alongside the ticker - top100_oneoff_queue's own injection block
    # looks the ticker up in `pool` and has no row data of its own at
    # all, which would silently drop every Rising Stars entrant.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS rising_stars_rescore_queue (
            ticker TEXT PRIMARY KEY,
            company_name TEXT,
            queued_at TEXT NOT NULL
        )"""
    )
    # TASK 90g (12 Dec 2026, owner-directed): one row per ticker whose
    # income_stmt fetch most recently came back failed/empty in run_
    # rising_stars_job() - read by rising_stars_engine.income_fetch_
    # recently_failed() so a ticker Yahoo has nothing for (e.g.
    # AHTS.OL) is skipped on sight for RISING_STARS_EMPTY_FETCH_SKIP_
    # DAYS instead of burning a fetch slot on it again every night.
    # REPLACES any prior row for the same ticker (same "latest only"
    # shape as rising_stars_income_cache above) - a later SUCCESSFUL
    # fetch clears the row entirely (see clear_income_fetch_failure()).
    conn.execute(
        """CREATE TABLE IF NOT EXISTS rising_stars_income_fetch_failures (
            ticker TEXT PRIMARY KEY,
            failed_at TEXT NOT NULL
        )"""
    )
    # TASK 98c (Director-directed, 12 Dec 2026) - one row per ticker
    # per night it appeared in the Rising Stars ranked list, kept 90
    # days (rising_stars_saved_run above keeps only the latest 2 runs,
    # which isn't enough history to show a card's own "days in list"/
    # "date joined" - see record_membership()/days_in_list_map()
    # below for the streak algorithm, the SAME walk-backward-through-
    # consecutive-dates rule top100_store.current_streak_start_dates()
    # already uses for the Top 200 "Recently added" badge).
    conn.execute(
        """CREATE TABLE IF NOT EXISTS rising_stars_membership_history (
            ticker TEXT NOT NULL,
            run_date TEXT NOT NULL,
            PRIMARY KEY (ticker, run_date)
        )"""
    )
    return conn


_MEMBERSHIP_HISTORY_RETENTION_DAYS = 90


def record_membership(tickers, run_date):
    """TASK 98c (12 Dec 2026): idempotent per (ticker, run_date) -
    INSERT OR IGNORE, so calling this twice for the same night (a
    manual re-run) never creates a duplicate or double-counts a day.
    Also prunes any row older than _MEMBERSHIP_HISTORY_RETENTION_DAYS
    (90) relative to `run_date`, same "a fresh write opportunistically
    prunes" convention as every other store module's own retention
    logic in this codebase."""
    import datetime as _dt

    try:
        cutoff = (_dt.date.fromisoformat(run_date) - _dt.timedelta(
            days=_MEMBERSHIP_HISTORY_RETENTION_DAYS)).isoformat()
    except ValueError:
        cutoff = None
    with _conn() as conn:
        if cutoff is not None:
            conn.execute("DELETE FROM rising_stars_membership_history WHERE run_date < ?", (cutoff,))
        for ticker in tickers:
            conn.execute(
                "INSERT OR IGNORE INTO rising_stars_membership_history (ticker, run_date) VALUES (?, ?)",
                (ticker, run_date),
            )


def membership_history_dates(limit=_MEMBERSHIP_HISTORY_RETENTION_DAYS):
    """Distinct run_date values ever recorded, most-recent-first,
    capped at `limit` (default: the full retention window)."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT DISTINCT run_date FROM rising_stars_membership_history "
            "ORDER BY run_date DESC LIMIT ?", (limit,),
        ).fetchall()
    return [r[0] for r in rows]


def days_in_list_map(tickers):
    """{ticker: (days_in_list, date_joined)} for each ticker in
    `tickers` that is present on the LATEST recorded run_date - a
    ticker not present on that date is skipped entirely (same "absent
    from the latest snapshot -> skipped" contract top100_store.
    current_streak_start_dates() already uses). `days_in_list` is the
    length of the ticker's current UNBROKEN run of consecutive
    recorded nights (walking backward from the latest date, stopping
    at the first gap - same algorithm as that function, applied to
    this table's own dates instead of the Top 200 pool's own table);
    `date_joined` is
    the run_date that streak started on. A ticker present on every one
    of the retained dates gets that oldest date as date_joined - a
    safe lower bound, same caveat current_streak_start_dates() already
    documents (the true first appearance may be older than the 90-day
    retention window)."""
    if not tickers:
        return {}
    dates = membership_history_dates()
    if not dates:
        return {}
    wanted = set(tickers)
    with _conn() as conn:
        placeholders = ",".join("?" * len(dates))
        rows = conn.execute(
            f"SELECT run_date, ticker FROM rising_stars_membership_history "
            f"WHERE run_date IN ({placeholders})", dates,
        ).fetchall()
    membership_by_date = {}
    for run_date, ticker in rows:
        if ticker in wanted:
            membership_by_date.setdefault(run_date, set()).add(ticker)

    out = {}
    latest = dates[0]
    for ticker in wanted:
        if ticker not in membership_by_date.get(latest, ()):
            continue
        start = latest
        count = 1
        for run_date in dates[1:]:
            if ticker in membership_by_date.get(run_date, ()):
                start = run_date
                count += 1
            else:
                break
        out[ticker] = (count, start)
    return out


def save_snapshot(rows, as_of):
    """Upserts `rows` (each a dict with "ticker" plus any of _SNAPSHOT_
    INFO_FIELDS/_SNAPSHOT_ANNUAL_FIELDS - a key simply absent, or
    present as None, both store NULL) into rising_stars_snapshot,
    REPLACING any prior row for that same ticker - "latest values
    only", per the task's own item 1, never a history table. An
    annual-array field's value is JSON-encoded if given as a real
    list, left NULL if None/absent (never an empty list standing in
    for "missing")."""
    cols = (["ticker", "as_of"] + list(_SNAPSHOT_INFO_FIELDS) + list(_SNAPSHOT_TEXT_FIELDS)
            + [f"{f}_json" for f in _SNAPSHOT_ANNUAL_FIELDS] + ["snapshot_fiscal_years_json"])
    placeholders = ", ".join("?" for _ in cols)
    sql = f"INSERT OR REPLACE INTO rising_stars_snapshot ({', '.join(cols)}) VALUES ({placeholders})"
    with _conn() as conn:
        for row in rows:
            ticker = row.get("ticker")
            if not ticker:
                continue
            values = [ticker, as_of]
            for f in _SNAPSHOT_INFO_FIELDS:
                values.append(row.get(f))
            for f in _SNAPSHOT_TEXT_FIELDS:
                values.append(row.get(f))
            for f in _SNAPSHOT_ANNUAL_FIELDS:
                v = row.get(f)
                values.append(json.dumps(v) if v is not None else None)
            fy = row.get("snapshot_fiscal_years")
            values.append(json.dumps(fy) if fy is not None else None)
            conn.execute(sql, values)


def _snapshot_row_to_dict(r):
    out = {"ticker": r["ticker"], "as_of": r["as_of"]}
    for f in _SNAPSHOT_INFO_FIELDS:
        out[f] = r[f]
    for f in _SNAPSHOT_TEXT_FIELDS:
        out[f] = r[f]
    for f in _SNAPSHOT_ANNUAL_FIELDS:
        raw = r[f"{f}_json"]
        out[f] = json.loads(raw) if raw is not None else None
    raw_fy = r["snapshot_fiscal_years_json"]
    out["snapshot_fiscal_years"] = json.loads(raw_fy) if raw_fy is not None else None
    return out


def get_snapshot(ticker):
    """One ticker's latest snapshot dict, or None if never captured."""
    with _conn() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            "SELECT * FROM rising_stars_snapshot WHERE ticker = ?", (ticker,)
        ).fetchone()
    return _snapshot_row_to_dict(r) if r else None


def all_snapshots():
    """{ticker: snapshot dict} for every ticker ever captured."""
    with _conn() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM rising_stars_snapshot").fetchall()
    return {r["ticker"]: _snapshot_row_to_dict(r) for r in rows}


def save_income_cache(ticker, fields, fetched_at, most_recent_quarter):
    """Upserts one ticker's income-statement cache - `fields` is a
    dict with any of _INCOME_CACHE_ANNUAL_FIELDS as real lists (None/
    absent stores NULL, same convention as save_snapshot()). REPLACES
    any prior cache row for this ticker (the whole point of a cache -
    rising_stars_engine.py's own staleness check decides whether to
    re-fetch and call this again, not this function)."""
    cols = ["ticker", "fetched_at", "most_recent_quarter_at_fetch"] + [
        f"{f}_json" for f in _INCOME_CACHE_ANNUAL_FIELDS] + ["income_fiscal_years_json"]
    placeholders = ", ".join("?" for _ in cols)
    sql = f"INSERT OR REPLACE INTO rising_stars_income_cache ({', '.join(cols)}) VALUES ({placeholders})"
    values = [ticker, fetched_at, most_recent_quarter]
    for f in _INCOME_CACHE_ANNUAL_FIELDS:
        v = fields.get(f)
        values.append(json.dumps(v) if v is not None else None)
    fy = fields.get("income_fiscal_years")
    values.append(json.dumps(fy) if fy is not None else None)
    with _conn() as conn:
        conn.execute(sql, values)


def _income_cache_row_to_dict(r):
    out = {
        "ticker": r["ticker"], "fetched_at": r["fetched_at"],
        "most_recent_quarter_at_fetch": r["most_recent_quarter_at_fetch"],
    }
    for f in _INCOME_CACHE_ANNUAL_FIELDS:
        raw = r[f"{f}_json"]
        out[f] = json.loads(raw) if raw is not None else None
    raw_fy = r["income_fiscal_years_json"]
    out["income_fiscal_years"] = json.loads(raw_fy) if raw_fy is not None else None
    return out


def get_income_cache(ticker):
    """One ticker's cached income-statement arrays, or None if never
    fetched."""
    with _conn() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            "SELECT * FROM rising_stars_income_cache WHERE ticker = ?", (ticker,)
        ).fetchone()
    return _income_cache_row_to_dict(r) if r else None


def all_income_cache():
    """{ticker: cache dict} for every ticker ever fetched."""
    with _conn() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM rising_stars_income_cache").fetchall()
    return {r["ticker"]: _income_cache_row_to_dict(r) for r in rows}


def record_income_fetch_failure(ticker, failed_at):
    """TASK 90g (12 Dec 2026): upserts `ticker`'s most recent failed/
    empty income_stmt fetch timestamp - REPLACES any prior row for
    this ticker, same "latest only" shape as save_income_cache()."""
    with _conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO rising_stars_income_fetch_failures (ticker, failed_at) "
            "VALUES (?, ?)", (ticker, failed_at),
        )


def get_income_fetch_failure(ticker):
    """One ticker's {"ticker", "failed_at"} dict, or None if it has
    never failed (or its failure row was cleared by a later success)."""
    with _conn() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            "SELECT * FROM rising_stars_income_fetch_failures WHERE ticker = ?", (ticker,)
        ).fetchone()
    return {"ticker": r["ticker"], "failed_at": r["failed_at"]} if r else None


def clear_income_fetch_failure(ticker):
    """Removes `ticker`'s failure row, if any - called after a
    SUCCESSFUL income_stmt fetch so a ticker that failed once but
    recovers isn't skipped for the rest of the 7-day window."""
    with _conn() as conn:
        conn.execute("DELETE FROM rising_stars_income_fetch_failures WHERE ticker = ?", (ticker,))


def record_info_failure_night(run_night):
    """Idempotent - marks `run_night` (a "YYYY-MM-DD" string) as a
    night the main scan logged an .info fetch failure warning for at
    least one universe. Safe to call once per universe per night
    (INSERT OR IGNORE - the second and later calls for the same night
    are no-ops, never an error)."""
    with _conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO rising_stars_info_failure_nights (run_night) VALUES (?)",
            (run_night,),
        )


def had_info_failure_night(run_night):
    """True if record_info_failure_night(run_night) was ever called for
    this exact night."""
    with _conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM rising_stars_info_failure_nights WHERE run_night = ?", (run_night,)
        ).fetchone()
    return row is not None


# -----------------------------------------------------------------
# TASK 98 (Director-directed, 10 Dec 2026) - the Rising Stars top-20
# AI research-scoring queue (see rising_stars_rescore_queue's own
# CREATE TABLE comment above).
# -----------------------------------------------------------------

def queue_research_rescore(ticker, company_name):
    """Queues `ticker` to be research-scored in the next nightly AI
    batch. Idempotent - queuing an already-queued ticker again just
    refreshes its queued_at timestamp and company_name, never creates
    a second row (same convention as top100_store.queue_oneoff_
    rescore())."""
    with _conn() as conn:
        conn.execute(
            """INSERT INTO rising_stars_rescore_queue (ticker, company_name, queued_at)
                 VALUES (?, ?, ?)
               ON CONFLICT(ticker) DO UPDATE SET
                 company_name = excluded.company_name,
                 queued_at = excluded.queued_at""",
            (ticker.upper(), company_name, datetime.now(timezone.utc).isoformat()),
        )


def pop_research_rescore_queue():
    """Atomically reads and clears the WHOLE queue - returns [{"ticker",
    "company_name"}, ...] (oldest-queued first, possibly empty) and
    leaves the table empty, so each entrant is claimed by exactly the
    one submit_nightly_batch() call that acts on it."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT ticker, company_name FROM rising_stars_rescore_queue ORDER BY queued_at"
        ).fetchall()
        conn.execute("DELETE FROM rising_stars_rescore_queue")
    return [{"ticker": r[0], "company_name": r[1]} for r in rows]


def _saved_run_row(conn, row_id):
    row = conn.execute(
        "SELECT run_night, saved_at, payload_json FROM rising_stars_saved_run WHERE id = ?",
        (row_id,),
    ).fetchone()
    if not row:
        return None
    payload = json.loads(row[2])
    payload["run_night"] = row[0]
    payload["saved_at"] = row[1]
    return payload


def save_ranked_run(run_night, payload):
    """TASK 90f (10 Dec 2026) - persists nightly_scan.run_rising_
    stars_job()'s own already-computed result for this `run_night`.
    `payload`: {"rows", "funnel", "no_data_by_gate", "near_misses",
    "passed_all_count", "errors"} (rising_stars_engine.build_ranked_
    rows()'s own row shape plus ranked_rising_stars()'s other return
    fields) - JSON-serialized whole.

    TASK 99 (10 Dec 2026, owner-approved): before writing the new run
    to id=1 ("current"), rotates whatever is CURRENTLY at id=1 into
    id=2 ("previous") - but ONLY when that existing row is for a
    DIFFERENT run_night (a same-night re-save, e.g. a manual re-run,
    overwrites id=1 in place and never advances "previous" - it isn't
    a new night's result). get_saved_run() is completely unaffected
    (still just id=1); get_previous_saved_run() reads id=2."""
    saved_at = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        existing = conn.execute(
            "SELECT run_night, saved_at, payload_json FROM rising_stars_saved_run WHERE id = 1"
        ).fetchone()
        if existing and existing[0] != run_night:
            conn.execute(
                "INSERT INTO rising_stars_saved_run (id, run_night, saved_at, payload_json) "
                "VALUES (2, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET run_night=excluded.run_night, "
                "saved_at=excluded.saved_at, payload_json=excluded.payload_json",
                existing,
            )
        conn.execute(
            "INSERT INTO rising_stars_saved_run (id, run_night, saved_at, payload_json) "
            "VALUES (1, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET run_night=excluded.run_night, "
            "saved_at=excluded.saved_at, payload_json=excluded.payload_json",
            (run_night, saved_at, json.dumps(payload)),
        )


def get_saved_run():
    """The last-saved Rising Stars run (TASK 90f) - {"run_night",
    "saved_at", "rows", "funnel", "no_data_by_gate", "near_misses",
    "passed_all_count", "errors"} - or None if run_rising_stars_job()
    has never saved one yet (e.g. right after this task's own deploy,
    before the first 00:30 UTC run since). top100_render._render_
    rising_stars_tab_inner() renders THIS, never recomputing ranked_
    rising_stars()/evaluate_gates() live."""
    with _conn() as conn:
        return _saved_run_row(conn, 1)


def get_previous_saved_run():
    """TASK 99 (10 Dec 2026, owner-approved): the run saved immediately
    before the current one (get_saved_run()) - same shape, or None if
    fewer than two runs have ever been saved yet. Used ONLY by the
    "what changed" box's own Rising Stars new/dropped diff - every
    other Rising Stars caller keeps reading get_saved_run() alone,
    unaffected by this function's existence."""
    with _conn() as conn:
        return _saved_run_row(conn, 2)
