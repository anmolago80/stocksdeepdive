"""
temp_setback_store.py

Persistence for TASK 108B (Director-directed) - the "Temporary setback"
tab and card box. Same SQLite file/volume-resolution rule as every other
*_store.py on this site (one shared stocksdeepdive.db, own tables via
CREATE TABLE IF NOT EXISTS).

  temp_setback_universe   - one row per ticker: the latest Step 0 "who is
                             assessed" snapshot (temp_setback_engine.
                             assessed_universe()'s own result) - company_
                             name, source_tabs_json (list of tab labels
                             this ticker appears on today), computed_at.
                             Fully REBUILT every nightly run (old rows for
                             tickers no longer assessed are pruned) - a
                             page view never re-derives this, it only
                             reads the last saved snapshot.
  temp_setback_checks     - one row per ticker: the latest Step 1 result
                             (temporary_setback.check()'s own dict, as
                             JSON) plus overall/price_source/as_of for
                             fast filtering without a JSON parse.
  temp_setback_headlines  - one row per ticker: the most recent successful
                             Step 2 refresh's own headline set, so a
                             source id resolves back to a real title/
                             date/link. Same shape as industries_
                             headlines.
  temp_setback_explanations - one row per ticker: the last VALIDATED
                             Step 2 AI text (cause_type/cause_sentence/
                             why_temporary/what_would_make_permanent)
                             plus cost/attempt bookkeeping - same
                             "public keeps reading last good text"
                             convention as industries_explanations/
                             commodities_commentary.
  temp_setback_batch_state - one in-flight Batches API submission at a
                             time (same singleton-row convention as
                             industries_batch_state/commodities_batch_
                             state).
  temp_setback_refresh_runs - append-only. One row per AI refresh
                             attempt (ok/fail, headlines_used, cost_usd,
                             model, batch_id).
  temp_setback_yahoo_fallback_log - append-only. One row per nightly
                             Step 1 Yahoo price fallback call actually
                             made (ticker, date, reason) - the "capped
                             and logged" record for a company with no
                             stored weekly_raw_closes rows.
  temp_setback_weekly_raw_closes - one row per (ticker, week_ending):
                             TASK 108B Director fix (23 Dec 2026) - the
                             RAW (un-adjusted) weekly last/highest close,
                             resampled from the SAME daily frame support_
                             levels_job.py already downloads each night
                             (no second Yahoo call - see that module's
                             own _weekly_raw_from_daily() hook, right
                             after its industries_store.save_weekly_
                             closes() call, wrapped in its own
                             try/except). Replaces industries_store's
                             own ADJUSTED weekly closes as Step 1's price
                             source - a dividend-adjusted close
                             understates a real price fall, which this
                             fix exists to correct. Each night's 5-year
                             download fully replaces a ticker's own rows
                             (upserts the new window, then prunes any
                             row older than it) - REBUILDABLE, not a
                             permanent record of its own, same
                             convention as industries_weekly_closes.

temp_setback_universe/temp_setback_checks/temp_setback_headlines/
temp_setback_batch_state/temp_setback_yahoo_fallback_log/temp_setback_
weekly_raw_closes are REBUILDABLE (a fresh nightly run rebuilds each -
the fallback log only ever resets today's own cap count to 0, never a
loss of judgement). temp_setback_explanations/temp_setback_refresh_runs
hold judgement/history a re-run can never reconstruct (the AI's own
cause text, the cost/attempt audit trail) and belong under db_backup_
engine.BACKUP_TABLES["AI"].

Callers never touch SQL directly.
"""
import json
import os
import sqlite3
from datetime import datetime, timezone


def _data_dir():
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


DB_PATH = os.path.join(_data_dir(), "stocksdeepdive.db")


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _conn():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS temp_setback_universe (
            ticker TEXT PRIMARY KEY,
            company_name TEXT,
            source_tabs_json TEXT NOT NULL,
            computed_at TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS temp_setback_checks (
            ticker TEXT PRIMARY KEY,
            as_of TEXT,
            overall TEXT,
            price_source TEXT,
            result_json TEXT NOT NULL,
            computed_at TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS temp_setback_headlines (
            ticker TEXT PRIMARY KEY,
            headlines_json TEXT NOT NULL,
            updated_at TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS temp_setback_explanations (
            ticker TEXT PRIMARY KEY,
            cause_type TEXT,
            cause_sentence TEXT,
            why_temporary TEXT,
            what_would_make_permanent TEXT,
            source_ids_json TEXT,
            cost_usd REAL,
            last_good_at TEXT,
            last_attempt_at TEXT,
            last_attempt_ok INTEGER,
            last_attempt_error TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS temp_setback_batch_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            batch_id TEXT NOT NULL,
            contexts_json TEXT NOT NULL,
            submitted_at TEXT NOT NULL
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS temp_setback_refresh_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticker TEXT NOT NULL,
            at TEXT NOT NULL,
            ok INTEGER NOT NULL,
            error TEXT,
            headlines_used INTEGER,
            cost_usd REAL,
            model TEXT,
            batch_id TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS temp_setback_yahoo_fallback_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticker TEXT NOT NULL,
            at TEXT NOT NULL,
            reason TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS temp_setback_weekly_raw_closes (
            ticker TEXT NOT NULL,
            week_ending TEXT NOT NULL,
            raw_last_close REAL,
            raw_highest_close REAL,
            PRIMARY KEY (ticker, week_ending)
        )"""
    )
    # TASK 108E (25 Dec 2026): guarded ALTERs, same pattern fx_decision_
    # store.py/blog_store.py/portfolio_store.py already use - sqlite has
    # no "ADD COLUMN IF NOT EXISTS"; each is a no-op once the column is
    # already there (an already-deployed DB from before this task reaches
    # this exact path every call until it's added once). last_passed_date
    # is overwritten every time a ticker passes Step 1 (used to measure
    # the gap for the NEXT pass); streak_started only changes when that
    # gap is new_passer_gap_days or more (or there's no prior pass at
    # all) - see save_check_result()'s own docstring for why two columns
    # are needed rather than one.
    for _col_sql in (
        "ALTER TABLE temp_setback_checks ADD COLUMN last_passed_date TEXT",
        "ALTER TABLE temp_setback_checks ADD COLUMN streak_started TEXT",
        # TASK 108E item 2's own event-driven refresh triggers (c) FURTHER
        # FALL and (b) NEW RESULTS compare against what was true the last
        # time THIS ticker's explanation was actually (successfully)
        # refreshed - never the live/current price or period end, which
        # would make every ticker look "changed" on every run.
        "ALTER TABLE temp_setback_explanations ADD COLUMN price_at_refresh REAL",
        "ALTER TABLE temp_setback_explanations ADD COLUMN period_end_used TEXT",
        # TASK 135 Step 2D (Director-directed, owner-approved, 31 Dec
        # 2026) - a ticker judged insufficient/lasting never gets a
        # save_explanation_attempt() row at all (so price_at_refresh/
        # period_end_used above never apply to it) - these 4 columns
        # are its own separate "last insufficient check" record, so a
        # later run can tell real change from "still nothing new".
        "ALTER TABLE temp_setback_explanations ADD COLUMN insufficient_checked_at TEXT",
        "ALTER TABLE temp_setback_explanations ADD COLUMN insufficient_headline_fingerprint TEXT",
        "ALTER TABLE temp_setback_explanations ADD COLUMN insufficient_price REAL",
        "ALTER TABLE temp_setback_explanations ADD COLUMN insufficient_period_end TEXT",
    ):
        try:
            conn.execute(_col_sql)
        except sqlite3.OperationalError:
            pass

    # TASK 115B (Director-directed, 25 Dec 2026, Part B) - "Temporary
    # setback V2": a SEPARATE explanation/headline/batch/refresh-run
    # set of tables, own names, own columns - never touches a single
    # V1 table/column above. Behind TEMP_SETBACK_V2_LIVE (default
    # off); V1's own tables/behaviour are byte-for-byte unaffected
    # whether or not these exist or are ever written to. "colour"/
    # "colour_label" are the CODE-computed opportunity colour (temp_
    # setback_v2_engine.compute_colour()'s own output) - stored
    # alongside the AI's own fields so the tab/card can sort and badge
    # without recomputing on every read.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS temp_setback_v2_explanations (
            ticker TEXT PRIMARY KEY,
            trigger_sentence TEXT,
            trigger_tags_json TEXT,
            scope TEXT,
            damage_to_long_term_earnings TEXT,
            can_absorb_sentence TEXT,
            earning_power_sentence TEXT,
            precedent_sentence TEXT,
            market_expectation_sentence TEXT,
            evidence_against_sentence TEXT,
            verdict TEXT,
            confidence TEXT,
            recovery_signals_json TEXT,
            permanent_if TEXT,
            source_ids_json TEXT,
            colour TEXT,
            colour_label TEXT,
            fall_pct REAL,
            moat_score REAL,
            cost_usd REAL,
            last_good_at TEXT,
            last_attempt_at TEXT,
            last_attempt_ok INTEGER,
            last_attempt_error TEXT,
            price_at_refresh REAL,
            period_end_used TEXT
        )"""
    )
    # TASK 135 Step 2B (Director-directed, owner-approved, 31 Dec
    # 2026) - "market belief vs evidence": temp_setback_v2_explanations
    # is already live in production, so these two new columns (already
    # in the CREATE TABLE above for a fresh DB) need the same guarded
    # ALTER the checks/explanations tables use above.
    for _v2_col_sql in (
        "ALTER TABLE temp_setback_v2_explanations ADD COLUMN market_expectation_sentence TEXT",
        "ALTER TABLE temp_setback_v2_explanations ADD COLUMN evidence_against_sentence TEXT",
    ):
        try:
            conn.execute(_v2_col_sql)
        except sqlite3.OperationalError:
            pass
    conn.execute(
        """CREATE TABLE IF NOT EXISTS temp_setback_v2_headlines (
            ticker TEXT PRIMARY KEY,
            headlines_json TEXT NOT NULL,
            updated_at TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS temp_setback_v2_batch_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            batch_id TEXT NOT NULL,
            contexts_json TEXT NOT NULL,
            submitted_at TEXT NOT NULL
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS temp_setback_v2_refresh_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticker TEXT NOT NULL,
            at TEXT NOT NULL,
            ok INTEGER NOT NULL,
            error TEXT,
            headlines_used INTEGER,
            cost_usd REAL,
            model TEXT,
            batch_id TEXT
        )"""
    )
    return conn


# ----------------------------------------------------------------------
# Weekly RAW (un-adjusted) closes - TASK 108B Director fix, 23 Dec 2026.
# Same upsert-then-prune-older-rows shape as industries_store.save_
# weekly_closes()/get_weekly_closes_many(), just with the extra "highest
# close that week" column Step 1's price-fall check also needs.
# ----------------------------------------------------------------------

def _date_str(d):
    return d.isoformat() if hasattr(d, "isoformat") else str(d)


def _parse_date(s):
    from datetime import date as _date
    return _date.fromisoformat(s) if s else None


def save_weekly_raw_closes(ticker, rows):
    """rows: [(week_ending_date, raw_last_close, raw_highest_close), ...]
    - this ticker's own RAW weekly bars, exactly as support_levels_job.py
    already resampled them tonight from the SAME daily frame it downloads
    for support levels/drop chips (no second download). Upserts every
    (ticker, week_ending) pair, then prunes any OLDER row for this ticker
    than the earliest date in this update - tonight's fresh 5y window
    fully replaces whatever this ticker had before, same precedent as
    industries_store.save_weekly_closes(). A no-op for a blank ticker or
    an empty list - never raises (the caller wraps this in its own
    try/except regardless)."""
    if not ticker or not rows:
        return
    clean = [
        (ticker, _date_str(d), float(last) if last is not None else None,
         float(high) if high is not None else None)
        for d, last, high in rows if d is not None
    ]
    if not clean:
        return
    earliest = min(r[1] for r in clean)
    conn = _conn()
    try:
        conn.executemany(
            "INSERT INTO temp_setback_weekly_raw_closes "
            "(ticker, week_ending, raw_last_close, raw_highest_close) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(ticker, week_ending) DO UPDATE SET "
            "raw_last_close = excluded.raw_last_close, raw_highest_close = excluded.raw_highest_close",
            clean,
        )
        conn.execute(
            "DELETE FROM temp_setback_weekly_raw_closes WHERE ticker = ? AND week_ending < ?",
            (ticker, earliest),
        )
        conn.commit()
    finally:
        conn.close()


def get_weekly_raw_closes_many(tickers):
    """{ticker: [(week_ending_date, raw_last_close, raw_highest_close), ...]}
    ascending, for several tickers in one read. Tickers with no stored
    rows are simply absent from the result (never an empty-list
    placeholder), same convention as industries_store.get_weekly_closes_
    many()."""
    tickers = [t for t in (tickers or []) if t]
    if not tickers:
        return {}
    conn = _conn()
    try:
        placeholders = ",".join("?" for _ in tickers)
        cur = conn.execute(
            f"SELECT ticker, week_ending, raw_last_close, raw_highest_close "
            f"FROM temp_setback_weekly_raw_closes WHERE ticker IN ({placeholders}) "
            f"ORDER BY ticker, week_ending",
            tickers,
        )
        out = {}
        for ticker, week_ending, raw_last_close, raw_highest_close in cur.fetchall():
            out.setdefault(ticker, []).append(
                (_parse_date(week_ending), raw_last_close, raw_highest_close)
            )
        return out
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Step 0 - the assessed universe.
# ----------------------------------------------------------------------

def save_universe(entries):
    """entries: [{"ticker", "company_name", "source_tabs": [str, ...]}, ...]
    - fully replaces the previous snapshot (deletes every row not in this
    update, then upserts each one) - "today's" assessed list only, never
    an accumulating history. A no-op for an empty list (never wipes the
    table on a clearly-broken call - the caller's own try/except around
    the whole nightly job is the real guard, this is belt-and-braces)."""
    if not entries:
        return
    now = _now_iso()
    rows = [(e["ticker"], e.get("company_name"), json.dumps(sorted(e["source_tabs"])), now)
            for e in entries]
    tickers = [r[0] for r in rows]
    conn = _conn()
    try:
        placeholders = ",".join("?" for _ in tickers)
        conn.execute(f"DELETE FROM temp_setback_universe WHERE ticker NOT IN ({placeholders})", tickers)
        conn.executemany(
            "INSERT INTO temp_setback_universe (ticker, company_name, source_tabs_json, computed_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(ticker) DO UPDATE SET "
            "company_name = excluded.company_name, source_tabs_json = excluded.source_tabs_json, "
            "computed_at = excluded.computed_at",
            rows,
        )
        conn.commit()
    finally:
        conn.close()


def get_universe():
    """{ticker: {"company_name", "source_tabs": [str, ...], "computed_at"}}
    - the full current assessed list, or {} if the nightly job has never
    saved one yet."""
    conn = _conn()
    try:
        cur = conn.execute("SELECT ticker, company_name, source_tabs_json, computed_at FROM temp_setback_universe")
        return {
            ticker: {"company_name": company_name, "source_tabs": json.loads(tabs_json), "computed_at": at}
            for ticker, company_name, tabs_json, at in cur.fetchall()
        }
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Step 1 - the six checks.
# ----------------------------------------------------------------------

def save_check_result(ticker, result, new_passer_gap_days=None):
    """`result`: temporary_setback.check()'s own return dict (already
    carries "ticker"/"as_of"). Upserts one row - always the LATEST
    result for this ticker, never a history.

    TASK 108E (25 Dec 2026): when `result["overall"] == "pass"` and
    `new_passer_gap_days` is given, also updates this ticker's own pass-
    streak bookkeeping and returns whether TODAY starts a NEW streak
    (first pass ever, or its last recorded pass is `new_passer_gap_days`
    or more days before `result["as_of"]`) - temp_setback_engine.py's
    own Step 1 nightly loop is the only caller that passes this, since
    it's the only one that runs once per real calendar day and can
    meaningfully measure a gap. The admin test panel's own "as of a past
    date" caller (app.py) and this module's own tests may call either
    with or without it; omitting it (the default) leaves last_passed_
    date/streak_started untouched, matching this function's exact pre-
    TASK-108E behaviour.

    Two columns, not one: last_passed_date is overwritten on EVERY pass
    (it's the anchor the NEXT pass measures its own gap against);
    streak_started only changes when a pass starts a genuinely new
    streak, so temp_setback_ai_engine.py can later ask "whose streak
    started exactly today" (new_passer_tickers_on() below) regardless of
    how many more times this ticker passes later that same streak - if
    last_passed_date played double duty as the "is new" signal too, it
    would get overwritten by the very save that needs to read it, losing
    the information before anything downstream could use it.

    A ticker that FAILS keeps whatever last_passed_date/streak_started
    it already had (never cleared) - so a later re-pass correctly
    measures the gap since it was last SEEN passing, not since it last
    failed, and "first time ever" vs "fell off, came back" stay
    distinguishable no matter how many failing nights sit in between.

    Returns False when `result["overall"] != "pass"` or `new_passer_gap_
    days` is None (nothing to report - not an error)."""
    now = _now_iso()
    checks = result.get("checks") or {}
    price_source = (checks.get("price_fall") or {}).get("price_source")
    overall = result.get("overall")
    as_of = result.get("as_of")
    conn = _conn()
    try:
        is_new_passer = False
        if overall == "pass" and new_passer_gap_days is not None and as_of:
            from datetime import date as _date
            row = conn.execute(
                "SELECT last_passed_date, streak_started FROM temp_setback_checks WHERE ticker = ?",
                (ticker,),
            ).fetchone()
            prior_last_passed, prior_streak_started = row if row else (None, None)
            if prior_last_passed:
                gap_days = (_date.fromisoformat(as_of) - _date.fromisoformat(prior_last_passed)).days
            else:
                gap_days = None
            is_new_passer = gap_days is None or gap_days >= new_passer_gap_days
            streak_started = as_of if is_new_passer else (prior_streak_started or as_of)
            conn.execute(
                "INSERT INTO temp_setback_checks "
                "(ticker, as_of, overall, price_source, result_json, computed_at, "
                "last_passed_date, streak_started) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(ticker) DO UPDATE SET "
                "as_of = excluded.as_of, overall = excluded.overall, price_source = excluded.price_source, "
                "result_json = excluded.result_json, computed_at = excluded.computed_at, "
                "last_passed_date = excluded.last_passed_date, streak_started = excluded.streak_started",
                (ticker, as_of, overall, price_source, json.dumps(result), now, as_of, streak_started),
            )
        else:
            conn.execute(
                "INSERT INTO temp_setback_checks (ticker, as_of, overall, price_source, result_json, computed_at) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(ticker) DO UPDATE SET "
                "as_of = excluded.as_of, overall = excluded.overall, price_source = excluded.price_source, "
                "result_json = excluded.result_json, computed_at = excluded.computed_at",
                (ticker, as_of, overall, price_source, json.dumps(result), now),
            )
        conn.commit()
        return is_new_passer
    finally:
        conn.close()


def new_passer_tickers_on(as_of_iso):
    """[ticker, ...] - every ticker currently passing Step 1 whose pass
    streak started on `as_of_iso` - temp_setback_ai_engine.py's own
    same-day-AI routing reads this to know which of today's passers are
    genuinely new (first time, or new_passer_gap_days+ off the list),
    independent of whether Step 2 runs in the same tick as Step 1 or a
    later one that same day."""
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT ticker FROM temp_setback_checks WHERE overall = 'pass' AND streak_started = ?",
            (as_of_iso,),
        )
        return [r[0] for r in cur.fetchall()]
    finally:
        conn.close()


def get_check_result(ticker):
    """The last-saved temporary_setback.check() result for `ticker`, or
    None if never saved."""
    conn = _conn()
    try:
        cur = conn.execute("SELECT result_json FROM temp_setback_checks WHERE ticker = ?", (ticker,))
        row = cur.fetchone()
        return json.loads(row[0]) if row else None
    finally:
        conn.close()


def get_check_results_many(tickers):
    """{ticker: result_dict} for every ticker in `tickers` that has a
    saved Step 1 result; a ticker with none is simply absent."""
    tickers = [t for t in (tickers or []) if t]
    if not tickers:
        return {}
    conn = _conn()
    try:
        placeholders = ",".join("?" for _ in tickers)
        cur = conn.execute(
            f"SELECT ticker, result_json FROM temp_setback_checks WHERE ticker IN ({placeholders})", tickers)
        return {ticker: json.loads(result_json) for ticker, result_json in cur.fetchall()}
    finally:
        conn.close()


def passed_step1_tickers():
    """[ticker, ...] - every ticker whose last-saved Step 1 result is
    overall == "pass" (applicable and every one of the six checks
    passed). Step 2's own candidate list."""
    conn = _conn()
    try:
        cur = conn.execute("SELECT ticker FROM temp_setback_checks WHERE overall = 'pass'")
        return [r[0] for r in cur.fetchall()]
    finally:
        conn.close()


def prune_checks_not_in(tickers):
    """Deletes every temp_setback_checks row whose ticker is no longer in
    `tickers` (the current assessed universe) - a company dropped from
    every Top 200 page tab is never assessed again, per the task's own
    rule, and its stale Step 1 result shouldn't linger either. A no-op
    for an empty list (belt-and-braces, same reasoning as save_universe())."""
    if not tickers:
        return
    conn = _conn()
    try:
        placeholders = ",".join("?" for _ in tickers)
        conn.execute(f"DELETE FROM temp_setback_checks WHERE ticker NOT IN ({placeholders})", tickers)
        conn.commit()
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Step 2 - the AI cause explanation.
# ----------------------------------------------------------------------

def save_headlines(ticker, headlines):
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO temp_setback_headlines (ticker, headlines_json, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(ticker) DO UPDATE SET headlines_json = excluded.headlines_json, "
            "updated_at = excluded.updated_at",
            (ticker, json.dumps(headlines), _now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


def get_headlines(ticker):
    conn = _conn()
    try:
        cur = conn.execute("SELECT headlines_json FROM temp_setback_headlines WHERE ticker = ?", (ticker,))
        row = cur.fetchone()
        return json.loads(row[0]) if row else []
    finally:
        conn.close()


def save_explanation_attempt(ticker, ok, good_fields=None, error=None):
    """Same convention as industries_store.save_explanation_attempt():
    a successful attempt overwrites the good fields AND last_good_at; a
    failed attempt touches only last_attempt_at/last_attempt_ok/last_
    attempt_error, leaving the last good text (if any) exactly as it
    was - "the public keeps reading the last good text" rule.

    TASK 108E (25 Dec 2026): a successful attempt's `good_fields` may
    also carry "price" and "period_end" - the live price and the latest
    known fiscal-year/interim period end AT THE TIME of this refresh,
    stored as price_at_refresh/period_end_used so the NEXT run's own
    (c) FURTHER FALL / (b) NEW RESULTS triggers have something fixed to
    compare today's live values against. A failed attempt never touches
    either (same "last good state untouched" rule as everything else
    here)."""
    now = _now_iso()
    conn = _conn()
    try:
        if ok:
            gf = good_fields or {}
            conn.execute(
                "INSERT INTO temp_setback_explanations "
                "(ticker, cause_type, cause_sentence, why_temporary, what_would_make_permanent, "
                "source_ids_json, cost_usd, last_good_at, last_attempt_at, last_attempt_ok, last_attempt_error, "
                "price_at_refresh, period_end_used) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, NULL, ?, ?) "
                "ON CONFLICT(ticker) DO UPDATE SET "
                "cause_type = excluded.cause_type, cause_sentence = excluded.cause_sentence, "
                "why_temporary = excluded.why_temporary, "
                "what_would_make_permanent = excluded.what_would_make_permanent, "
                "source_ids_json = excluded.source_ids_json, cost_usd = excluded.cost_usd, "
                "last_good_at = excluded.last_good_at, last_attempt_at = excluded.last_attempt_at, "
                "last_attempt_ok = 1, last_attempt_error = NULL, "
                "price_at_refresh = excluded.price_at_refresh, period_end_used = excluded.period_end_used",
                (ticker, gf.get("cause_type"), gf.get("cause_sentence"), gf.get("why_temporary"),
                 gf.get("what_would_make_permanent"), json.dumps(gf.get("source_ids") or []),
                 gf.get("cost_usd"), now, now, gf.get("price"), gf.get("period_end")),
            )
        else:
            conn.execute(
                "INSERT INTO temp_setback_explanations "
                "(ticker, last_attempt_at, last_attempt_ok, last_attempt_error) VALUES (?, ?, 0, ?) "
                "ON CONFLICT(ticker) DO UPDATE SET last_attempt_at = excluded.last_attempt_at, "
                "last_attempt_ok = 0, last_attempt_error = excluded.last_attempt_error",
                (ticker, now, error),
            )
        conn.commit()
    finally:
        conn.close()


def save_insufficient_attempt(ticker, headline_fingerprint, price, period_end):
    """TASK 135 Step 2D (Director-directed, owner-approved, 31 Dec
    2026) - records a ticker judged insufficient_information/judged_
    lasting WITHOUT touching last_good_at or any of the good-cause
    columns (save_explanation_attempt() above is never called for
    this outcome - see _ingest_ai_text()'s own docstring for why: a
    company must never show stale cause text from a since-revised
    "lasting"/insufficient judgement). Own 4 columns only, so
    _refresh_classification() can later tell "nothing's actually
    changed since the last insufficient check" apart from "no check
    EVER recorded" (period_end_used/price_at_refresh stay None
    forever for a ticker that only ever lands here - that was the
    root cause of the re-send-every-night bug this task fixes).
    `headline_fingerprint`: the sorted, comma-joined source_ids this
    attempt's own ctx used (ctx["allowed_source_ids"] - already the
    exact "which headlines were actually used" set, so no separate
    fingerprint computation is needed)."""
    now_iso = _now_iso()
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO temp_setback_explanations "
            "(ticker, last_attempt_at, last_attempt_ok, last_attempt_error, "
            "insufficient_checked_at, insufficient_headline_fingerprint, "
            "insufficient_price, insufficient_period_end) "
            "VALUES (?, ?, 1, NULL, ?, ?, ?, ?) "
            "ON CONFLICT(ticker) DO UPDATE SET "
            "last_attempt_at = excluded.last_attempt_at, last_attempt_ok = 1, last_attempt_error = NULL, "
            "insufficient_checked_at = excluded.insufficient_checked_at, "
            "insufficient_headline_fingerprint = excluded.insufficient_headline_fingerprint, "
            "insufficient_price = excluded.insufficient_price, "
            "insufficient_period_end = excluded.insufficient_period_end",
            (ticker, now_iso, now_iso, headline_fingerprint, price, period_end),
        )
        conn.commit()
    finally:
        conn.close()


def get_explanation(ticker):
    """{"cause_type", "cause_sentence", "why_temporary", "what_would_make_
    permanent", "source_ids", "cost_usd", "last_good_at", "last_attempt_at",
    "last_attempt_ok", "last_attempt_error", "price_at_refresh",
    "period_end_used", "insufficient_checked_at",
    "insufficient_headline_fingerprint", "insufficient_price",
    "insufficient_period_end"} or None if never attempted at all (NOT
    even an insufficient/lasting one - see save_insufficient_attempt()
    above). The price_at_refresh/period_end_used pair is None for a
    ticker that predates TASK 108E's own columns, has only ever FAILED
    (never had a good_fields save), or has only ever been insufficient/
    lasting (TASK 135 Step 2D's own insufficient_* columns are that
    case's real reference point instead)."""
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT cause_type, cause_sentence, why_temporary, what_would_make_permanent, "
            "source_ids_json, cost_usd, last_good_at, last_attempt_at, last_attempt_ok, last_attempt_error, "
            "price_at_refresh, period_end_used, insufficient_checked_at, "
            "insufficient_headline_fingerprint, insufficient_price, insufficient_period_end "
            "FROM temp_setback_explanations WHERE ticker = ?", (ticker,))
        row = cur.fetchone()
        if not row:
            return None
        (cause_type, cause_sentence, why_temporary, what_would_make_permanent,
         source_ids_json, cost_usd, last_good_at, last_attempt_at, last_attempt_ok, last_attempt_error,
         price_at_refresh, period_end_used, insufficient_checked_at,
         insufficient_headline_fingerprint, insufficient_price, insufficient_period_end) = row
        return {
            "cause_type": cause_type, "cause_sentence": cause_sentence, "why_temporary": why_temporary,
            "what_would_make_permanent": what_would_make_permanent,
            "source_ids": json.loads(source_ids_json) if source_ids_json else [],
            "cost_usd": cost_usd, "last_good_at": last_good_at, "last_attempt_at": last_attempt_at,
            "last_attempt_ok": bool(last_attempt_ok), "last_attempt_error": last_attempt_error,
            "price_at_refresh": price_at_refresh, "period_end_used": period_end_used,
            "insufficient_checked_at": insufficient_checked_at,
            "insufficient_headline_fingerprint": insufficient_headline_fingerprint,
            "insufficient_price": insufficient_price, "insufficient_period_end": insufficient_period_end,
        }
    finally:
        conn.close()


def get_explanations_many(tickers):
    """{ticker: explanation_dict} for every ticker in `tickers` with a
    saved row; a ticker with none is simply absent."""
    tickers = [t for t in (tickers or []) if t]
    if not tickers:
        return {}
    return {t: e for t in tickers if (e := get_explanation(t)) is not None}


def passed_step2_tickers():
    """[ticker, ...] - every ticker with a last-GOOD (ever-validated)
    Step 2 explanation on file. The tab's own "passed both steps" list
    is passed_step1_tickers() intersected with this."""
    conn = _conn()
    try:
        cur = conn.execute("SELECT ticker FROM temp_setback_explanations WHERE last_good_at IS NOT NULL")
        return [r[0] for r in cur.fetchall()]
    finally:
        conn.close()


def record_refresh_run(ticker, ok, error=None, headlines_used=None, cost_usd=None, model=None, batch_id=None):
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO temp_setback_refresh_runs (ticker, at, ok, error, headlines_used, cost_usd, model, batch_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (ticker, _now_iso(), 1 if ok else 0, error, headlines_used, cost_usd, model, batch_id),
        )
        conn.commit()
    finally:
        conn.close()


def ingest_cost_last_n_days(days=30):
    """Total cost_usd recorded in temp_setback_refresh_runs over the
    trailing `days` days - the monthly-cap check's own spend figure,
    same convention as top100_store.ingest_cost_last_n_days()."""
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT COALESCE(SUM(cost_usd), 0) FROM temp_setback_refresh_runs "
            "WHERE at >= datetime('now', ?)", (f"-{int(days)} days",))
        return float(cur.fetchone()[0] or 0.0)
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Batches API in-flight state (singleton row).
# ----------------------------------------------------------------------

def save_batch_state(batch_id, contexts_by_ticker):
    conn = _conn()
    try:
        conn.execute("DELETE FROM temp_setback_batch_state")
        conn.execute(
            "INSERT INTO temp_setback_batch_state (id, batch_id, contexts_json, submitted_at) VALUES (1, ?, ?, ?)",
            (batch_id, json.dumps(contexts_by_ticker, default=str), _now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


def get_batch_state():
    conn = _conn()
    try:
        cur = conn.execute("SELECT batch_id, contexts_json, submitted_at FROM temp_setback_batch_state WHERE id = 1")
        row = cur.fetchone()
        if not row:
            return None
        batch_id, contexts_json, submitted_at = row
        return {"batch_id": batch_id, "contexts": json.loads(contexts_json), "submitted_at": submitted_at}
    finally:
        conn.close()


def clear_batch_state():
    conn = _conn()
    try:
        conn.execute("DELETE FROM temp_setback_batch_state")
        conn.commit()
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Nightly Yahoo price fallback - capped+logged record.
# ----------------------------------------------------------------------

def log_yahoo_fallback(ticker, reason):
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO temp_setback_yahoo_fallback_log (ticker, at, reason) VALUES (?, ?, ?)",
            (ticker, _now_iso(), reason),
        )
        conn.commit()
    finally:
        conn.close()


def yahoo_fallback_count_today():
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT COUNT(*) FROM temp_setback_yahoo_fallback_log WHERE at >= datetime('now', '-1 day')")
        return int(cur.fetchone()[0] or 0)
    finally:
        conn.close()


# ----------------------------------------------------------------------
# TASK 115B (Director-directed, 25 Dec 2026, Part B) - "Temporary
# setback V2". Same "public keeps reading the last good text"/"keep
# the last good state untouched on a failed attempt" conventions as
# V1's own save_explanation_attempt()/get_explanation() above - a
# completely separate set of tables (see _conn()'s own comment), so
# nothing here ever reads or writes a V1 row.
# ----------------------------------------------------------------------

def save_v2_headlines(ticker, headlines):
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO temp_setback_v2_headlines (ticker, headlines_json, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(ticker) DO UPDATE SET headlines_json = excluded.headlines_json, "
            "updated_at = excluded.updated_at",
            (ticker, json.dumps(headlines), _now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


def get_v2_headlines(ticker):
    conn = _conn()
    try:
        cur = conn.execute("SELECT headlines_json FROM temp_setback_v2_headlines WHERE ticker = ?", (ticker,))
        row = cur.fetchone()
        return json.loads(row[0]) if row else []
    finally:
        conn.close()


_V2_EXPLANATION_COLUMNS = (
    "trigger_sentence", "trigger_tags_json", "scope", "damage_to_long_term_earnings",
    "can_absorb_sentence", "earning_power_sentence", "precedent_sentence",
    "market_expectation_sentence", "evidence_against_sentence", "verdict",
    "confidence", "recovery_signals_json", "permanent_if", "source_ids_json",
    "colour", "colour_label", "fall_pct", "moat_score", "cost_usd",
)


def save_v2_explanation_attempt(ticker, ok, good_fields=None, error=None):
    """Same convention as save_explanation_attempt(): a successful
    attempt overwrites every good field AND last_good_at; a failed
    attempt touches only last_attempt_at/last_attempt_ok/last_attempt_
    error, leaving the last good V2 analysis (if any) exactly as it
    was. `good_fields` (when ok=True) may carry "price"/"period_end"
    (-> price_at_refresh/period_end_used, TASK 115B's own reuse of
    TASK 108E's event-driven refresh triggers) plus every column in
    _V2_EXPLANATION_COLUMNS above - trigger_tags/recovery_signals are
    JSON-encoded lists, everything else is stored as given."""
    now = _now_iso()
    conn = _conn()
    try:
        if ok:
            gf = good_fields or {}
            set_clause = ", ".join(f"{c} = excluded.{c}" for c in _V2_EXPLANATION_COLUMNS)
            conn.execute(
                "INSERT INTO temp_setback_v2_explanations "
                "(ticker, trigger_sentence, trigger_tags_json, scope, damage_to_long_term_earnings, "
                "can_absorb_sentence, earning_power_sentence, precedent_sentence, "
                "market_expectation_sentence, evidence_against_sentence, verdict, confidence, "
                "recovery_signals_json, permanent_if, source_ids_json, colour, colour_label, fall_pct, "
                "moat_score, cost_usd, last_good_at, last_attempt_at, last_attempt_ok, last_attempt_error, "
                "price_at_refresh, period_end_used) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, NULL, ?, ?) "
                "ON CONFLICT(ticker) DO UPDATE SET "
                f"{set_clause}, last_good_at = excluded.last_good_at, "
                "last_attempt_at = excluded.last_attempt_at, last_attempt_ok = 1, last_attempt_error = NULL, "
                "price_at_refresh = excluded.price_at_refresh, period_end_used = excluded.period_end_used",
                (ticker, gf.get("trigger_sentence"), json.dumps(gf.get("trigger_tags") or []),
                 gf.get("scope"), gf.get("damage_to_long_term_earnings"), gf.get("can_absorb_sentence"),
                 gf.get("earning_power_sentence"), gf.get("precedent_sentence"),
                 gf.get("market_expectation_sentence"), gf.get("evidence_against_sentence"), gf.get("verdict"),
                 gf.get("confidence"), json.dumps(gf.get("recovery_signals") or []), gf.get("permanent_if"),
                 json.dumps(gf.get("source_ids") or []), gf.get("colour"), gf.get("colour_label"),
                 gf.get("fall_pct"), gf.get("moat_score"), gf.get("cost_usd"), now, now,
                 gf.get("price"), gf.get("period_end")),
            )
        else:
            conn.execute(
                "INSERT INTO temp_setback_v2_explanations (ticker, last_attempt_at, last_attempt_ok, "
                "last_attempt_error) VALUES (?, ?, 0, ?) ON CONFLICT(ticker) DO UPDATE SET "
                "last_attempt_at = excluded.last_attempt_at, last_attempt_ok = 0, "
                "last_attempt_error = excluded.last_attempt_error",
                (ticker, now, error),
            )
        conn.commit()
    finally:
        conn.close()


def get_v2_explanation(ticker):
    """Same shape family as get_explanation(), V2's own richer field
    set - None if never attempted."""
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT trigger_sentence, trigger_tags_json, scope, damage_to_long_term_earnings, "
            "can_absorb_sentence, earning_power_sentence, precedent_sentence, "
            "market_expectation_sentence, evidence_against_sentence, verdict, confidence, "
            "recovery_signals_json, permanent_if, source_ids_json, colour, colour_label, fall_pct, "
            "moat_score, cost_usd, last_good_at, last_attempt_at, last_attempt_ok, last_attempt_error, "
            "price_at_refresh, period_end_used "
            "FROM temp_setback_v2_explanations WHERE ticker = ?", (ticker,))
        row = cur.fetchone()
        if not row:
            return None
        (trigger_sentence, trigger_tags_json, scope, damage, can_absorb, earning_power, precedent,
         market_expectation, evidence_against, verdict, confidence, recovery_signals_json, permanent_if,
         source_ids_json, colour, colour_label, fall_pct, moat_score, cost_usd, last_good_at,
         last_attempt_at, last_attempt_ok, last_attempt_error, price_at_refresh, period_end_used) = row
        return {
            "trigger_sentence": trigger_sentence, "trigger_tags": json.loads(trigger_tags_json or "[]"),
            "scope": scope, "damage_to_long_term_earnings": damage, "can_absorb_sentence": can_absorb,
            "earning_power_sentence": earning_power, "precedent_sentence": precedent,
            "market_expectation_sentence": market_expectation,
            "evidence_against_sentence": evidence_against, "verdict": verdict,
            "confidence": confidence, "recovery_signals": json.loads(recovery_signals_json or "[]"),
            "permanent_if": permanent_if, "source_ids": json.loads(source_ids_json or "[]"),
            "colour": colour, "colour_label": colour_label, "fall_pct": fall_pct, "moat_score": moat_score,
            "cost_usd": cost_usd, "last_good_at": last_good_at, "last_attempt_at": last_attempt_at,
            "last_attempt_ok": bool(last_attempt_ok), "last_attempt_error": last_attempt_error,
            "price_at_refresh": price_at_refresh, "period_end_used": period_end_used,
        }
    finally:
        conn.close()


def get_v2_explanations_many(tickers):
    tickers = [t for t in (tickers or []) if t]
    if not tickers:
        return {}
    return {t: e for t in tickers if (e := get_v2_explanation(t)) is not None}


def passed_step2_v2_tickers():
    """[ticker, ...] - every ticker with a last-GOOD V2 analysis on
    file (V2's own analogue of passed_step2_tickers())."""
    conn = _conn()
    try:
        cur = conn.execute("SELECT ticker FROM temp_setback_v2_explanations WHERE last_good_at IS NOT NULL")
        return [r[0] for r in cur.fetchall()]
    finally:
        conn.close()


def record_v2_refresh_run(ticker, ok, error=None, headlines_used=None, cost_usd=None, model=None, batch_id=None):
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO temp_setback_v2_refresh_runs (ticker, at, ok, error, headlines_used, cost_usd, "
            "model, batch_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (ticker, _now_iso(), 1 if ok else 0, error, headlines_used, cost_usd, model, batch_id),
        )
        conn.commit()
    finally:
        conn.close()


def v2_last_refresh_run(ticker):
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT at, ok FROM temp_setback_v2_refresh_runs WHERE ticker = ? ORDER BY id DESC LIMIT 1",
            (ticker,),
        )
        row = cur.fetchone()
        return {"at": row[0], "ok": bool(row[1])} if row else None
    finally:
        conn.close()


def v2_ingest_cost_last_n_days(days=30):
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT COALESCE(SUM(cost_usd), 0) FROM temp_setback_v2_refresh_runs "
            "WHERE at >= datetime('now', ?)", (f"-{int(days)} days",))
        return float(cur.fetchone()[0] or 0.0)
    finally:
        conn.close()


def save_v2_batch_state(batch_id, contexts_by_ticker):
    conn = _conn()
    try:
        conn.execute("DELETE FROM temp_setback_v2_batch_state")
        conn.execute(
            "INSERT INTO temp_setback_v2_batch_state (id, batch_id, contexts_json, submitted_at) "
            "VALUES (1, ?, ?, ?)",
            (batch_id, json.dumps(contexts_by_ticker, default=str), _now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


def get_v2_batch_state():
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT batch_id, contexts_json, submitted_at FROM temp_setback_v2_batch_state WHERE id = 1")
        row = cur.fetchone()
        if not row:
            return None
        batch_id, contexts_json, submitted_at = row
        return {"batch_id": batch_id, "contexts": json.loads(contexts_json), "submitted_at": submitted_at}
    finally:
        conn.close()


def clear_v2_batch_state():
    conn = _conn()
    try:
        conn.execute("DELETE FROM temp_setback_v2_batch_state")
        conn.commit()
    finally:
        conn.close()
