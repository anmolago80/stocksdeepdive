"""
industries_store.py

Persistence for TASK 107 (Director-directed, 19 Dec 2026) - the new
Industries tab. Same SQLite file/volume-resolution rule as every other
*_store.py on this site (one shared stocksdeepdive.db, own tables via
CREATE TABLE IF NOT EXISTS).

  industries_weekly_closes - one row per (ticker, week_ending): the
                              SAME weekly closes support_levels_job.py
                              already resamples every night (no second
                              download - see that module's own hook,
                              right after its drop_chip_store.save()
                              call, wrapped in its own try/except so a
                              failure here can never affect support
                              levels or drop chips). Each night's
                              5-year download fully replaces a
                              ticker's own rows (save_weekly_closes()
                              upserts the new window, then prunes any
                              row older than it) - REBUILDABLE from
                              Yahoo the same way support_levels_store
                              is, not a permanent record of its own.
  industries_current       - one row per (industry_key, universe):
                              the CURRENT label, straight from
                              industries_engine.compute_industry_label()
                              plus the per-universe uptrend %.
                              Overwritten each weekly run - the
                              PERMANENT record of every label change
                              lives in industries_label_log below.
  industries_line_history  - one row per (industry_key, universe,
                              week_ending): the industry line's own
                              level/company-count/raw state, for the
                              page's own charts (bull/bear shading,
                              the 40-week average). Upserts are
                              idempotent (re-saving the same week with
                              the same inputs is a no-op in effect).
  industries_label_log     - append-only. One row per phase start/end
                              event industries_engine.derive_phases()
                              reports - "permanent label changes" (the
                              spec's own wording), kept forever, never
                              overwritten.
  industries_drivers       - one row per industry key, the CURRENT
                              driver list (driver_engine.py's own
                              shape, each carrying its own "universes"
                              field - see driver_engine.py's TASK 107
                              extension) as JSON. One AI call per
                              industry covers every universe, so
                              drivers are per-INDUSTRY, never per-cell.
  industries_explanations  - one row per industry key: the last
                              VALIDATED AI text (summary/what_changed/
                              card_tailwind/card_headwind/universe_
                              notes/cycle_or_lasting/what_could_end)
                              plus the label_snapshot it was written
                              against (per-universe labels at write
                              time, so a later label change in a
                              universe this text didn't see can be
                              detected and hidden - the spec's own
                              "Label changed <date>. Explanation due
                              at the next refresh" rule). A failed
                              refresh never touches any of this - the
                              public keeps reading the last good text,
                              dated by last_good_at, exactly as TASK
                              105's own commodities_commentary works.
  industries_headlines     - one row per industry key: the most
                              recent successful refresh's own headline
                              set, so a driver's source_ids resolve
                              back to a real title/date/link.
  industries_fund_check    - one row per industry key: the USA-only
                              fund cross-check's own last result
                              (industries_job.run_fund_cross_check()) -
                              the fund's own trend label and whether
                              it agrees with the industry's current
                              USA label. Never a label of its own -
                              purely a page display field ("US fund
                              agrees"/"US fund shows <label>").
  industries_batch_state   - one in-flight Batches API submission at a
                              time (same singleton-row convention as
                              commodities_batch_state/top100_batch_
                              state).
  industries_refresh_runs  - append-only. One row per AI refresh
                              attempt (ok/fail, headlines_used,
                              cost_usd, model, batch_id) - what the
                              Admin Dashboard's "Run explanation test"
                              panel and the real weekly job both read
                              back.

industries_weekly_closes/industries_line_history/industries_headlines/
industries_batch_state are REBUILDABLE (db_backup_engine.REBUILDABLE_
TABLES - a fresh download/next run rebuilds each). industries_current/
industries_label_log/industries_drivers/industries_explanations/
industries_refresh_runs hold judgement a re-scan/re-fetch can never
reconstruct, so they belong under db_backup_engine.BACKUP_TABLES["AI"].

Callers never touch SQL directly.
"""
import json
import os
import sqlite3
from datetime import date, datetime, timezone


def _data_dir():
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


DB_PATH = os.path.join(_data_dir(), "stocksdeepdive.db")


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _date_str(d):
    return d.isoformat() if isinstance(d, date) else str(d)


def _parse_date(s):
    return date.fromisoformat(s)


def _conn():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS industries_weekly_closes (
            ticker TEXT NOT NULL,
            week_ending TEXT NOT NULL,
            close REAL,
            PRIMARY KEY (ticker, week_ending)
        )"""
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_industries_weekly_closes_ticker "
        "ON industries_weekly_closes(ticker)"
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS industries_current (
            industry_key TEXT NOT NULL,
            universe TEXT NOT NULL,
            label TEXT,
            reason TEXT,
            start_date TEXT,
            approx INTEGER,
            weeks INTEGER,
            pct_change_since_began REAL,
            n_companies INTEGER,
            pct_uptrend REAL,
            computed_at TEXT,
            PRIMARY KEY (industry_key, universe)
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS industries_line_history (
            industry_key TEXT NOT NULL,
            universe TEXT NOT NULL,
            week_ending TEXT NOT NULL,
            level REAL,
            n_companies INTEGER,
            state TEXT,
            PRIMARY KEY (industry_key, universe, week_ending)
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS industries_label_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            industry_key TEXT NOT NULL,
            universe TEXT NOT NULL,
            event_type TEXT NOT NULL,
            direction TEXT,
            week_ending TEXT,
            logged_at TEXT NOT NULL
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS industries_membership (
            industry_key TEXT NOT NULL,
            universe TEXT NOT NULL,
            ticker TEXT NOT NULL,
            company_name TEXT,
            quality REAL,
            mos_pct REAL,
            PRIMARY KEY (industry_key, universe, ticker)
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS industries_drivers (
            industry_key TEXT PRIMARY KEY,
            drivers_json TEXT NOT NULL,
            updated_at TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS industries_explanations (
            industry_key TEXT PRIMARY KEY,
            summary TEXT,
            what_changed TEXT,
            card_tailwind TEXT,
            card_headwind TEXT,
            universe_notes_json TEXT,
            cycle_or_lasting TEXT,
            cycle_or_lasting_sentence TEXT,
            what_could_end_json TEXT,
            label_snapshot_json TEXT,
            cost_usd REAL,
            last_good_at TEXT,
            last_attempt_at TEXT,
            last_attempt_ok INTEGER,
            last_attempt_error TEXT
        )"""
    )
    # TASK 115A (Director-directed, 25 Dec 2026, Part A) - "store with
    # each write-up: label, price/fund level, date" (date is already
    # last_good_at above; label is already label_snapshot_json, which
    # TASK 107 already stores per write-up). fund_price_level_snapshot
    # is the ONLY new piece: the reference fund's own price level the
    # write-up was actually written against, read back by industries_
    # ai_engine.refresh_trigger()'s own trigger (b). Guarded ALTER
    # TABLE, same additive-column pattern as every other migration in
    # this codebase.
    try:
        conn.execute("ALTER TABLE industries_explanations ADD COLUMN fund_price_level_snapshot REAL")
    except sqlite3.OperationalError:
        pass
    conn.execute(
        """CREATE TABLE IF NOT EXISTS industries_headlines (
            industry_key TEXT PRIMARY KEY,
            headlines_json TEXT NOT NULL,
            updated_at TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS industries_batch_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            batch_id TEXT NOT NULL,
            contexts_json TEXT NOT NULL,
            submitted_at TEXT NOT NULL
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS industries_fund_check (
            industry_key TEXT PRIMARY KEY,
            fund TEXT,
            fund_label TEXT,
            fund_reason TEXT,
            agrees INTEGER,
            updated_at TEXT
        )"""
    )
    # TASK 115A (Director-directed, 25 Dec 2026, Part A) - the fund's
    # own latest weekly close, read back by industries_ai_engine.
    # refresh_trigger()'s own "has the fund moved >=15% since the last
    # write-up" check (b) for an industry that has a reference fund.
    # Guarded ALTER TABLE, same additive-column pattern as every other
    # migration in this codebase.
    try:
        conn.execute("ALTER TABLE industries_fund_check ADD COLUMN fund_price_level REAL")
    except sqlite3.OperationalError:
        pass
    conn.execute(
        """CREATE TABLE IF NOT EXISTS industries_refresh_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            industry_key TEXT NOT NULL,
            at TEXT NOT NULL,
            ok INTEGER NOT NULL,
            error TEXT,
            headlines_used INTEGER,
            cost_usd REAL,
            model TEXT,
            batch_id TEXT
        )"""
    )
    # TASK 107B (25 Dec 2026) - the drop-rule's own persisted company
    # count per industry, across every universe combined (see
    # industries_job.save_company_counts()'s own docstring). REBUILDABLE
    # (db_backup_engine.REBUILDABLE_TABLES) - a fresh weekly run always
    # recomputes every industry's own count from classified_companies(),
    # same convention as industries_weekly_closes/industries_line_history.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS industries_company_counts (
            industry_key TEXT PRIMARY KEY,
            total_companies INTEGER NOT NULL,
            updated_at TEXT
        )"""
    )
    return conn


# ----------------------------------------------------------------------
# Weekly closes (fed by support_levels_job.py's own nightly hook).
# ----------------------------------------------------------------------

def save_weekly_closes(ticker, dates_closes):
    """dates_closes: [(date, close), ...] - this ticker's own weekly
    bars, exactly as support_levels_job.py already resampled them
    tonight (no second download). Upserts every (ticker, week_ending)
    pair, then prunes any OLDER row for this ticker than the earliest
    date in this update - tonight's fresh 5y window fully replaces
    whatever this ticker had before, same "a fresh download replaces
    it" precedent as commodities_prices. A no-op for a blank ticker or
    an empty list - never raises (the caller wraps this in its own
    try/except regardless, per the spec's own "must never affect
    support levels or drop chips" instruction)."""
    if not ticker or not dates_closes:
        return
    rows = [(ticker, _date_str(d), float(c) if c is not None else None)
            for d, c in dates_closes if d is not None]
    if not rows:
        return
    earliest = min(r[1] for r in rows)
    conn = _conn()
    try:
        conn.executemany(
            "INSERT INTO industries_weekly_closes (ticker, week_ending, close) VALUES (?, ?, ?) "
            "ON CONFLICT(ticker, week_ending) DO UPDATE SET close = excluded.close",
            rows,
        )
        conn.execute(
            "DELETE FROM industries_weekly_closes WHERE ticker = ? AND week_ending < ?",
            (ticker, earliest),
        )
        conn.commit()
    finally:
        conn.close()


def get_weekly_closes(ticker):
    """[(date, close), ...] ascending for one ticker, or [] if none."""
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT week_ending, close FROM industries_weekly_closes WHERE ticker = ? ORDER BY week_ending",
            (ticker,),
        )
        return [(_parse_date(r[0]), r[1]) for r in cur.fetchall()]
    finally:
        conn.close()


def get_weekly_closes_many(tickers):
    """{ticker: [(date, close), ...]} for several tickers in one read -
    the shape industries_engine.build_industry_line() itself takes.
    Tickers with no stored rows are simply absent from the result
    (never an empty-list placeholder, so callers' own len()/company-
    count checks see them as not-yet-covered, not zero-history)."""
    tickers = [t for t in (tickers or []) if t]
    if not tickers:
        return {}
    conn = _conn()
    try:
        placeholders = ",".join("?" for _ in tickers)
        cur = conn.execute(
            f"SELECT ticker, week_ending, close FROM industries_weekly_closes "
            f"WHERE ticker IN ({placeholders}) ORDER BY ticker, week_ending",
            tickers,
        )
        out = {}
        for ticker, week_ending, close in cur.fetchall():
            out.setdefault(ticker, []).append((_parse_date(week_ending), close))
        return out
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Current label + permanent change log.
# ----------------------------------------------------------------------

def save_industry_result(industry_key, universe, result, pct_uptrend=None, now=None):
    """result: industries_engine.compute_industry_label()'s own output
    dict. Upserts the current row, then appends any phase start/end
    `events` in `result` to the permanent industries_label_log (never
    overwritten/deleted - "permanent label changes")."""
    now_iso = (now or _now_iso())
    start_date = result.get("start_date")
    conn = _conn()
    try:
        conn.execute(
            """INSERT INTO industries_current
               (industry_key, universe, label, reason, start_date, approx, weeks,
                pct_change_since_began, n_companies, pct_uptrend, computed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(industry_key, universe) DO UPDATE SET
                 label = excluded.label, reason = excluded.reason,
                 start_date = excluded.start_date, approx = excluded.approx,
                 weeks = excluded.weeks, pct_change_since_began = excluded.pct_change_since_began,
                 n_companies = excluded.n_companies, pct_uptrend = excluded.pct_uptrend,
                 computed_at = excluded.computed_at""",
            (industry_key, universe, result.get("label"), result.get("reason"),
             _date_str(start_date) if start_date else None,
             1 if result.get("approx") else 0, result.get("weeks"),
             result.get("pct_change_since_began"), result.get("n_companies"),
             pct_uptrend, now_iso),
        )
        for event in (result.get("events") or []):
            conn.execute(
                "INSERT INTO industries_label_log (industry_key, universe, event_type, "
                "direction, week_ending, logged_at) VALUES (?, ?, ?, ?, ?, ?)",
                (industry_key, universe, event.get("type"), event.get("direction"),
                 _date_str(event.get("date")) if event.get("date") else None, now_iso),
            )
        conn.commit()
    finally:
        conn.close()


def get_industry_result(industry_key, universe):
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT label, reason, start_date, approx, weeks, pct_change_since_began, "
            "n_companies, pct_uptrend, computed_at FROM industries_current "
            "WHERE industry_key = ? AND universe = ?",
            (industry_key, universe),
        )
        row = cur.fetchone()
        if not row:
            return None
        return {
            "label": row[0], "reason": row[1],
            "start_date": _parse_date(row[2]) if row[2] else None,
            "approx": bool(row[3]), "weeks": row[4], "pct_change_since_began": row[5],
            "n_companies": row[6], "pct_uptrend": row[7], "computed_at": row[8],
        }
    finally:
        conn.close()


def get_all_industry_results():
    """Every (industry_key, universe) row currently stored - the
    all-universes table view and the admin test panel's own company-
    count/gap reports read this instead of looping classify-and-
    recompute per cell."""
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT industry_key, universe, label, reason, start_date, approx, weeks, "
            "pct_change_since_began, n_companies, pct_uptrend, computed_at FROM industries_current"
        )
        out = []
        for row in cur.fetchall():
            out.append({
                "industry_key": row[0], "universe": row[1], "label": row[2], "reason": row[3],
                "start_date": _parse_date(row[4]) if row[4] else None, "approx": bool(row[5]),
                "weeks": row[6], "pct_change_since_began": row[7], "n_companies": row[8],
                "pct_uptrend": row[9], "computed_at": row[10],
            })
        return out
    finally:
        conn.close()


def get_label_log(industry_key, universe=None):
    """The permanent label-change log for one industry, every universe
    (universe=None) or one specific universe - ascending by id (insert
    order, which is also chronological since this is append-only)."""
    conn = _conn()
    try:
        if universe is None:
            cur = conn.execute(
                "SELECT universe, event_type, direction, week_ending, logged_at "
                "FROM industries_label_log WHERE industry_key = ? ORDER BY id",
                (industry_key,),
            )
        else:
            cur = conn.execute(
                "SELECT universe, event_type, direction, week_ending, logged_at "
                "FROM industries_label_log WHERE industry_key = ? AND universe = ? ORDER BY id",
                (industry_key, universe),
            )
        return [
            {"universe": r[0], "event_type": r[1], "direction": r[2],
             "week_ending": _parse_date(r[3]) if r[3] else None, "logged_at": r[4]}
            for r in cur.fetchall()
        ]
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Line history (for the page's own charts).
# ----------------------------------------------------------------------

def save_line_history(industry_key, universe, points):
    """points: industries_engine.build_industry_line()'s own list,
    optionally each merged with its own compute_weekly_states() "state"
    (points without a "state" key store NULL there - the chart layer
    treats a NULL state the same as "neutral" for shading purposes).
    Idempotent: re-saving the same week with the same values is a
    no-op in effect."""
    if not points:
        return
    rows = [
        (industry_key, universe, _date_str(p["date"]), p.get("level"),
         p.get("n_companies"), p.get("state"))
        for p in points
    ]
    conn = _conn()
    try:
        conn.executemany(
            "INSERT INTO industries_line_history "
            "(industry_key, universe, week_ending, level, n_companies, state) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(industry_key, universe, week_ending) DO UPDATE SET "
            "level = excluded.level, n_companies = excluded.n_companies, state = excluded.state",
            rows,
        )
        conn.commit()
    finally:
        conn.close()


def get_line_history(industry_key, universe, since=None):
    conn = _conn()
    try:
        if since is None:
            cur = conn.execute(
                "SELECT week_ending, level, n_companies, state FROM industries_line_history "
                "WHERE industry_key = ? AND universe = ? ORDER BY week_ending",
                (industry_key, universe),
            )
        else:
            cur = conn.execute(
                "SELECT week_ending, level, n_companies, state FROM industries_line_history "
                "WHERE industry_key = ? AND universe = ? AND week_ending >= ? ORDER BY week_ending",
                (industry_key, universe, _date_str(since)),
            )
        return [
            {"date": _parse_date(r[0]), "level": r[1], "n_companies": r[2], "state": r[3]}
            for r in cur.fetchall()
        ]
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Membership (which companies classify into which industry/universe
# cell, as of the last weekly run) - saved so the page's own Companies
# panel never has to re-sweep every scan_store universe on every page
# view; fully rebuildable from scan_store/industry_store at any time.
# ----------------------------------------------------------------------

def save_membership(industry_key, universe, companies):
    """companies: {ticker: {"company_name","quality","mos_pct"}, ...}
    (industries_job.classified_companies()'s own per-cell group).
    Fully REPLACES this cell's prior roster (never a partial merge -
    a company that dropped out of the industry/universe this week
    must disappear from here too)."""
    conn = _conn()
    try:
        conn.execute(
            "DELETE FROM industries_membership WHERE industry_key = ? AND universe = ?",
            (industry_key, universe),
        )
        if companies:
            conn.executemany(
                "INSERT INTO industries_membership "
                "(industry_key, universe, ticker, company_name, quality, mos_pct) VALUES (?, ?, ?, ?, ?, ?)",
                [(industry_key, universe, t, c.get("company_name"), c.get("quality"), c.get("mos_pct"))
                 for t, c in companies.items()],
            )
        conn.commit()
    finally:
        conn.close()


def get_membership(industry_key, universe):
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT ticker, company_name, quality, mos_pct FROM industries_membership "
            "WHERE industry_key = ? AND universe = ? ORDER BY ticker",
            (industry_key, universe),
        )
        return [
            {"ticker": r[0], "company_name": r[1], "quality": r[2], "mos_pct": r[3]}
            for r in cur.fetchall()
        ]
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Drivers (section 4) - one row per INDUSTRY (not per cell - one AI
# call covers every universe).
# ----------------------------------------------------------------------

def get_drivers(industry_key):
    """[driver, ...] (driver_engine.py's own shape, each optionally
    carrying "universes"), or [] if none have ever been saved."""
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT drivers_json FROM industries_drivers WHERE industry_key = ?", (industry_key,),
        ).fetchone()
    finally:
        conn.close()
    return json.loads(row[0]) if row else []


def save_drivers(industry_key, drivers):
    conn = _conn()
    try:
        conn.execute(
            """INSERT INTO industries_drivers (industry_key, drivers_json, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(industry_key) DO UPDATE SET drivers_json=excluded.drivers_json,
                                                        updated_at=excluded.updated_at""",
            (industry_key, json.dumps(drivers), _now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Explanations (section 5) - the AI's last good text, plus the
# per-universe label snapshot it was written against.
# ----------------------------------------------------------------------

def get_explanation(industry_key):
    """The last GOOD (validated) text, or None if this industry has
    never had a successful refresh. A failed refresh never changes
    any of these fields (see save_explanation_attempt()).
    `fund_price_level_snapshot` (TASK 115A) is the reference fund's
    own price level the write-up was actually written against - None
    for an industry with no reference fund, or one that predates this
    column and hasn't been backfilled yet (see backfill_explanation_
    fund_snapshot())."""
    conn = _conn()
    try:
        row = conn.execute(
            """SELECT summary, what_changed, card_tailwind, card_headwind,
                      universe_notes_json, cycle_or_lasting, cycle_or_lasting_sentence,
                      what_could_end_json, label_snapshot_json, cost_usd, last_good_at,
                      fund_price_level_snapshot
               FROM industries_explanations WHERE industry_key = ?""", (industry_key,),
        ).fetchone()
    finally:
        conn.close()
    if not row or row[10] is None:
        return None
    return {
        "summary": row[0], "what_changed": row[1], "card_tailwind": row[2],
        "card_headwind": row[3], "universe_notes": json.loads(row[4] or "{}"),
        "cycle_or_lasting": row[5], "cycle_or_lasting_sentence": row[6],
        "what_could_end": json.loads(row[7] or "[]"),
        "label_snapshot": json.loads(row[8] or "{}"),
        "cost_usd": row[9], "last_good_at": row[10], "fund_price_level_snapshot": row[11],
    }


def save_explanation_attempt(industry_key, ok, good_fields=None, error=None):
    """Records one refresh attempt. When ok=True, `good_fields` (the
    dict get_explanation() returns, minus last_good_at) OVERWRITES the
    stored text and last_good_at is bumped to now. When ok=False, the
    stored text/last_good_at are left completely untouched - same
    "keep the last good text" mechanism as commodities_store.
    save_commentary_attempt()."""
    conn = _conn()
    now = _now_iso()
    try:
        existing = conn.execute(
            "SELECT 1 FROM industries_explanations WHERE industry_key = ?", (industry_key,),
        ).fetchone()
        if not existing:
            conn.execute(
                """INSERT INTO industries_explanations
                   (industry_key, summary, what_changed, card_tailwind, card_headwind,
                    universe_notes_json, cycle_or_lasting, cycle_or_lasting_sentence,
                    what_could_end_json, label_snapshot_json, cost_usd, last_good_at,
                    last_attempt_at, last_attempt_ok, last_attempt_error, fund_price_level_snapshot)
                   VALUES (?, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL,
                           NULL, ?, ?, ?, NULL)""",
                (industry_key, now, int(ok), error),
            )
        if ok:
            gf = good_fields or {}
            conn.execute(
                """UPDATE industries_explanations SET
                     summary=?, what_changed=?, card_tailwind=?, card_headwind=?,
                     universe_notes_json=?, cycle_or_lasting=?, cycle_or_lasting_sentence=?,
                     what_could_end_json=?, label_snapshot_json=?, cost_usd=?, last_good_at=?,
                     last_attempt_at=?, last_attempt_ok=1, last_attempt_error=NULL,
                     fund_price_level_snapshot=?
                   WHERE industry_key=?""",
                (gf.get("summary"), gf.get("what_changed"), gf.get("card_tailwind"),
                 gf.get("card_headwind"), json.dumps(gf.get("universe_notes") or {}),
                 gf.get("cycle_or_lasting"), gf.get("cycle_or_lasting_sentence"),
                 json.dumps(gf.get("what_could_end") or []), json.dumps(gf.get("label_snapshot") or {}),
                 gf.get("cost_usd"), now, now, gf.get("fund_price_level_snapshot"), industry_key),
            )
        else:
            conn.execute(
                """UPDATE industries_explanations SET
                     last_attempt_at=?, last_attempt_ok=0, last_attempt_error=?
                   WHERE industry_key=?""",
                (now, error, industry_key),
            )
        conn.commit()
    finally:
        conn.close()


def backfill_explanation_fund_snapshot(industry_key, fund_price_level_snapshot):
    """TASK 115A one-off migration helper: fills fund_price_level_
    snapshot for an EXISTING explanation row that predates that
    column, ONLY when it is still NULL - same "never overwrite a real
    snapshot, never fires again once one is genuinely set" shape as
    commodities_store.backfill_commentary_snapshot(). A no-op for an
    industry with no reference fund (fund_price_level_snapshot is
    passed as None, so the UPDATE is a harmless no-op WHERE clause
    match) or with no explanation row at all."""
    conn = _conn()
    try:
        conn.execute(
            """UPDATE industries_explanations SET fund_price_level_snapshot=?
               WHERE industry_key=? AND last_good_at IS NOT NULL AND fund_price_level_snapshot IS NULL""",
            (fund_price_level_snapshot, industry_key),
        )
        conn.commit()
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Headlines (the most recent successful refresh's own set).
# ----------------------------------------------------------------------

def save_headlines(industry_key, headlines):
    conn = _conn()
    try:
        conn.execute(
            """INSERT INTO industries_headlines (industry_key, headlines_json, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(industry_key) DO UPDATE SET headlines_json=excluded.headlines_json,
                                                        updated_at=excluded.updated_at""",
            (industry_key, json.dumps(headlines or []), _now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


def get_headlines(industry_key):
    """{"h1": {"id","title","date","link","source"}, ...} for the most
    recent successful refresh - {} if none yet."""
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT headlines_json FROM industries_headlines WHERE industry_key = ?", (industry_key,),
        ).fetchone()
    finally:
        conn.close()
    headlines = json.loads(row[0]) if row else []
    return {h["id"]: h for h in headlines}


# ----------------------------------------------------------------------
# Fund cross-check (USA only) - industries_job.run_fund_cross_check()'s
# own last result, for the page's "US fund agrees"/"US fund shows
# <label>" line. Never a label of its own.
# ----------------------------------------------------------------------

def save_fund_check(industry_key, fund, fund_label, fund_reason, agrees, fund_price_level=None):
    """`fund_price_level` (TASK 115A): the fund's own LATEST weekly
    close from this week's download - optional/keyword so every
    pre-115A caller keeps working unchanged."""
    conn = _conn()
    try:
        conn.execute(
            """INSERT INTO industries_fund_check
               (industry_key, fund, fund_label, fund_reason, agrees, updated_at, fund_price_level)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(industry_key) DO UPDATE SET
                 fund=excluded.fund, fund_label=excluded.fund_label,
                 fund_reason=excluded.fund_reason, agrees=excluded.agrees,
                 updated_at=excluded.updated_at, fund_price_level=excluded.fund_price_level""",
            (industry_key, fund, fund_label, fund_reason,
             None if agrees is None else int(agrees), _now_iso(), fund_price_level),
        )
        conn.commit()
    finally:
        conn.close()


def get_fund_check(industry_key):
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT fund, fund_label, fund_reason, agrees, updated_at, fund_price_level "
            "FROM industries_fund_check WHERE industry_key = ?", (industry_key,),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    return {
        "fund": row[0], "fund_label": row[1], "fund_reason": row[2],
        "agrees": None if row[3] is None else bool(row[3]), "updated_at": row[4],
        "fund_price_level": row[5],
    }


# ----------------------------------------------------------------------
# Batch state (one in-flight Batches API submission at a time).
# ----------------------------------------------------------------------

def save_batch_state(batch_id, contexts):
    # TASK 124 PART B (Director-directed, urgent, 27 Dec 2026):
    # default=str - a real crash (labels_by_universe's own start_date
    # is a genuine datetime.date, not a string) AFTER the batch was
    # already submitted and billed, same established convention as
    # drop_chip_store.py/support_levels_store.py/top100_engine.py's
    # own json.dumps(..., default=str) call sites.
    conn = _conn()
    try:
        conn.execute(
            """INSERT INTO industries_batch_state (id, batch_id, contexts_json, submitted_at)
               VALUES (1, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET batch_id=excluded.batch_id,
                 contexts_json=excluded.contexts_json, submitted_at=excluded.submitted_at""",
            (batch_id, json.dumps(contexts, default=str), _now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


def get_batch_state():
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT batch_id, contexts_json, submitted_at FROM industries_batch_state WHERE id = 1",
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    return {"batch_id": row[0], "contexts": json.loads(row[1]), "submitted_at": row[2]}


def clear_batch_state():
    conn = _conn()
    try:
        conn.execute("DELETE FROM industries_batch_state WHERE id = 1")
        conn.commit()
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Refresh runs (append-only).
# ----------------------------------------------------------------------

def record_refresh_run(industry_key, ok, error=None, headlines_used=0, cost_usd=0.0, model=None, batch_id=None):
    conn = _conn()
    try:
        conn.execute(
            """INSERT INTO industries_refresh_runs
               (industry_key, at, ok, error, headlines_used, cost_usd, model, batch_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (industry_key, _now_iso(), int(ok), error, headlines_used, cost_usd, model, batch_id),
        )
        conn.commit()
    finally:
        conn.close()


def last_refresh_run(industry_key):
    conn = _conn()
    try:
        row = conn.execute(
            """SELECT at, ok, error, headlines_used, cost_usd, model, batch_id
               FROM industries_refresh_runs WHERE industry_key = ? ORDER BY id DESC LIMIT 1""",
            (industry_key,),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    return {
        "at": row[0], "ok": bool(row[1]), "error": row[2], "headlines_used": row[3],
        "cost_usd": row[4], "model": row[5], "batch_id": row[6],
    }


def refresh_attempt_count_since(industry_key, since_iso):
    """TASK 107 final round (Director-directed): how many refresh
    ATTEMPTS (ok or not) this industry has made at or after
    `since_iso` - industries_ai_engine._retries_exhausted()'s own
    trailing-7-day retry cap, same shape as commodities_store.
    refresh_attempt_count_since()."""
    conn = _conn()
    try:
        row = conn.execute(
            """SELECT COUNT(*) FROM industries_refresh_runs
               WHERE industry_key = ? AND at >= ?""",
            (industry_key, since_iso),
        ).fetchone()
    finally:
        conn.close()
    return int(row[0]) if row else 0


def refresh_attempts_since(industry_key, since_iso):
    """Every ("at", "error") pair for industries_refresh_runs rows of
    this industry at or after `since_iso` - refresh_attempt_count_
    since()'s own row-level detail (TASK 119, Director-directed,
    urgent, 26 Dec 2026), needed so a caller can decide WHICH attempts
    actually count toward the 7-day retry cap (industries_ai_engine.
    _retries_exhausted() ignoring TASK 114's own since-fixed schema-bug
    errors and anything from before that fix's own deploy), same shape
    as commodities_store.refresh_attempts_since()."""
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT at, error FROM industries_refresh_runs WHERE industry_key = ? AND at >= ? ORDER BY id",
            (industry_key, since_iso),
        ).fetchall()
    finally:
        conn.close()
    return [{"at": r[0], "error": r[1]} for r in rows]


def refresh_runs_since(since_iso):
    """Every refresh run at or after `since_iso` - used by the admin
    panel's own per-run detail (ai_usage_store.usage_by_feature_this_
    month() is the authoritative source the $3/month cap actually
    checks)."""
    conn = _conn()
    try:
        rows = conn.execute(
            """SELECT industry_key, at, ok, error, headlines_used, cost_usd, model, batch_id
               FROM industries_refresh_runs WHERE at >= ? ORDER BY id DESC""",
            (since_iso,),
        ).fetchall()
    finally:
        conn.close()
    return [
        {"industry_key": r[0], "at": r[1], "ok": bool(r[2]), "error": r[3],
         "headlines_used": r[4], "cost_usd": r[5], "model": r[6], "batch_id": r[7]}
        for r in rows
    ]


# ----------------------------------------------------------------------
# TASK 107B (25 Dec 2026) - company counts per industry, across every
# universe combined. The drop rule ("keep an industry only if it has
# at least 5 companies on the site across all markets") reads this
# instead of recomputing classified_companies() live - industries_
# render.py never calls scan_store/industry_store itself (see this
# module's own file docstring and industries_render.py's), so the
# weekly job (the one place that already builds classified_companies())
# persists each industry's own total here, and the render layer just
# reads it back, same "job computes, render only reads" split as every
# other field in this store.
# ----------------------------------------------------------------------

def save_company_counts(counts_by_key, now=None):
    """counts_by_key: {industry_key: total_companies} - MUST already
    include every industry key the caller cares about, even at 0 (the
    caller's job, not this function's - see industries_job.
    run_weekly_label_job()), so a company count is never left stale
    from a company that's since been reclassified or delisted."""
    now = now or _now_iso()
    conn = _conn()
    try:
        conn.executemany(
            """INSERT INTO industries_company_counts (industry_key, total_companies, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(industry_key) DO UPDATE SET
                 total_companies=excluded.total_companies, updated_at=excluded.updated_at""",
            [(key, int(count), now) for key, count in (counts_by_key or {}).items()],
        )
        conn.commit()
    finally:
        conn.close()


def get_company_counts():
    """{industry_key: total_companies} for every industry a weekly run
    has ever saved a count for - an industry key with NO row yet
    (never been through a weekly run) is simply absent, not 0, so a
    caller can tell "known to have under 5 companies" apart from
    "never computed yet" (the render layer's own default-permissive
    "show it" rule for the latter - see industries_render.py)."""
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT industry_key, total_companies FROM industries_company_counts",
        ).fetchall()
    finally:
        conn.close()
    return {r[0]: int(r[1]) for r in rows}
