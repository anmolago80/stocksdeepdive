"""
cyclical_gems_store.py

Persistence for TASK 116 ("Cyclical gems" + freight cards, Director-
directed, 26 Dec 2026). Same SQLite file/volume-resolution rule as
every other *_store.py on this site (one shared stocksdeepdive.db, own
tables via CREATE TABLE IF NOT EXISTS) - cloned from temp_setback_
store.py's own exact pattern (same _data_dir()/DB_PATH/_conn()
convention), since this is the closest existing analog (a daily Step 0/
Step 1/Step 2/Step 3 pipeline with its own card box).

  cyclical_gems_universe  - one row per ticker: the latest Step 0
                             snapshot (cyclical_gems_engine.cyclical_
                             universe()'s own result).
  cyclical_gems_checks    - one row per ticker: the latest Step 1
                             result (cyclical_gems_engine.check()'s own
                             dict, as JSON) plus overall/rank_score/
                             colour/in_top20 for fast filtering.
  cyclical_gems_explanations - one row per ticker: the last VALIDATED
                             Step 3 AI text (verdict/confidence/what_
                             turns_the_cycle/peer_comparison/watch_
                             signals/what_would_be_structural/sources)
                             plus cost/attempt bookkeeping - same "last
                             good text persists" convention as every
                             other AI pipeline here.
  cyclical_gems_batch_state  - one in-flight Batches API submission at
                             a time (singleton row, same convention as
                             temp_setback_batch_state).
  cyclical_gems_refresh_runs - append-only AI refresh attempt log.

cyclical_gems_universe/cyclical_gems_checks/cyclical_gems_batch_state
are REBUILDABLE (a fresh nightly run rebuilds each). cyclical_gems_
explanations/cyclical_gems_refresh_runs hold judgement/history a re-run
can never reconstruct and belong under db_backup_engine.BACKUP_
TABLES["AI"] (see this task's own db_backup_engine.py edit).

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
        """CREATE TABLE IF NOT EXISTS cyclical_gems_universe (
            ticker TEXT PRIMARY KEY,
            company_name TEXT,
            industry_key TEXT,
            computed_at TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS cyclical_gems_checks (
            ticker TEXT PRIMARY KEY,
            as_of TEXT,
            overall TEXT,
            rank_score REAL,
            in_top20 INTEGER NOT NULL DEFAULT 0,
            colour TEXT,
            result_json TEXT NOT NULL,
            computed_at TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS cyclical_gems_explanations (
            ticker TEXT PRIMARY KEY,
            verdict TEXT,
            confidence TEXT,
            what_turns_the_cycle TEXT,
            peer_comparison TEXT,
            watch_signals_json TEXT,
            what_would_be_structural TEXT,
            sources_json TEXT,
            source_ids_json TEXT,
            cost_usd REAL,
            fall_at_refresh REAL,
            last_good_at TEXT,
            last_attempt_at TEXT,
            last_attempt_ok INTEGER,
            last_attempt_error TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS cyclical_gems_headlines (
            ticker TEXT PRIMARY KEY,
            headlines_json TEXT NOT NULL,
            updated_at TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS cyclical_gems_batch_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            batch_id TEXT NOT NULL,
            contexts_json TEXT NOT NULL,
            submitted_at TEXT NOT NULL
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS cyclical_gems_refresh_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticker TEXT NOT NULL,
            at TEXT NOT NULL,
            ok INTEGER NOT NULL,
            error TEXT,
            cost_usd REAL,
            model TEXT,
            batch_id TEXT
        )"""
    )
    return conn


def _date_str(d):
    return d.isoformat() if hasattr(d, "isoformat") else str(d)


def _parse_date(s):
    from datetime import date as _date
    return _date.fromisoformat(s) if s else None


# ----------------------------------------------------------------------
# Step 0 - the cyclical universe.
# ----------------------------------------------------------------------

def save_universe(entries):
    """entries: {ticker: {"company_name", "industry_key"}} - fully
    replaces the previous snapshot."""
    now = _now_iso()
    rows = [(t, e.get("company_name"), e.get("industry_key"), now) for t, e in (entries or {}).items()]
    conn = _conn()
    try:
        conn.execute("DELETE FROM cyclical_gems_universe")
        if rows:
            conn.executemany(
                "INSERT INTO cyclical_gems_universe (ticker, company_name, industry_key, computed_at) "
                "VALUES (?, ?, ?, ?)",
                rows,
            )
        conn.commit()
    finally:
        conn.close()


def get_universe():
    conn = _conn()
    try:
        cur = conn.execute("SELECT ticker, company_name, industry_key, computed_at FROM cyclical_gems_universe")
        return {
            r[0]: {"company_name": r[1], "industry_key": r[2], "computed_at": r[3]}
            for r in cur.fetchall()
        }
    finally:
        conn.close()


def is_cyclical(ticker):
    """True if `ticker` is in the LAST SAVED Step 0 snapshot - the cheap,
    store-level membership check temp_setback_engine.assessed_universe()
    uses for its own exclusion (item 1's "Cyclical companies are NEVER
    assessed by Temporary setback"), so that nightly loop never has to
    recompute cyclical_gems_engine.cyclical_universe() (a Rising-Stars-
    scale, non-trivial computation) a second time just for a membership
    test. Relies on Cyclical gems' own Step 0 having run at least once
    since the last deploy - empty/missing is simply "not cyclical" (no
    exclusion applied), never an error, so Temporary setback's own job
    can never be blocked by this feature being new/not-yet-run."""
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT 1 FROM cyclical_gems_universe WHERE ticker = ?", (ticker,),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def all_cyclical_tickers():
    conn = _conn()
    try:
        return {r[0] for r in conn.execute("SELECT ticker FROM cyclical_gems_universe").fetchall()}
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Step 1/2 - checks, rank, colour.
# ----------------------------------------------------------------------

def save_check_result(ticker, result, rank_score=None, in_top20=False, colour=None, now=None):
    now_iso = now or _now_iso()
    conn = _conn()
    try:
        conn.execute(
            """INSERT INTO cyclical_gems_checks
               (ticker, as_of, overall, rank_score, in_top20, colour, result_json, computed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(ticker) DO UPDATE SET
                 as_of = excluded.as_of, overall = excluded.overall, rank_score = excluded.rank_score,
                 in_top20 = excluded.in_top20, colour = excluded.colour,
                 result_json = excluded.result_json, computed_at = excluded.computed_at""",
            (ticker, result.get("as_of"), result.get("overall"), rank_score,
             1 if in_top20 else 0, colour, json.dumps(result), now_iso),
        )
        conn.commit()
    finally:
        conn.close()


def prune_checks_not_in(tickers):
    tickers = [t for t in (tickers or []) if t]
    conn = _conn()
    try:
        if not tickers:
            conn.execute("DELETE FROM cyclical_gems_checks")
        else:
            placeholders = ",".join("?" for _ in tickers)
            conn.execute(f"DELETE FROM cyclical_gems_checks WHERE ticker NOT IN ({placeholders})", tickers)
        conn.commit()
    finally:
        conn.close()


def get_check_result(ticker):
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT overall, rank_score, in_top20, colour, result_json, computed_at "
            "FROM cyclical_gems_checks WHERE ticker = ?",
            (ticker,),
        ).fetchone()
        if not row:
            return None
        return {
            "overall": row[0], "rank_score": row[1], "in_top20": bool(row[2]), "colour": row[3],
            "result": json.loads(row[4]), "computed_at": row[5],
        }
    finally:
        conn.close()


def passed_step1_tickers():
    conn = _conn()
    try:
        return [r[0] for r in conn.execute(
            "SELECT ticker FROM cyclical_gems_checks WHERE overall = 'pass'",
        ).fetchall()]
    finally:
        conn.close()


def top20_tickers():
    conn = _conn()
    try:
        return [r[0] for r in conn.execute(
            "SELECT ticker FROM cyclical_gems_checks WHERE in_top20 = 1 ORDER BY rank_score DESC",
        ).fetchall()]
    finally:
        conn.close()


def all_colours():
    """{ticker: colour} for every ticker with a saved colour (never
    None) - the tab's own fast read, avoiding a JSON parse per row."""
    conn = _conn()
    try:
        return {
            r[0]: r[1] for r in conn.execute(
                "SELECT ticker, colour FROM cyclical_gems_checks WHERE colour IS NOT NULL",
            ).fetchall()
        }
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Step 3 - AI explanations.
# ----------------------------------------------------------------------

def get_explanation(ticker):
    conn = _conn()
    try:
        cur = conn.execute(
            """SELECT verdict, confidence, what_turns_the_cycle, peer_comparison,
                      watch_signals_json, what_would_be_structural, sources_json,
                      source_ids_json, cost_usd, fall_at_refresh, last_good_at,
                      last_attempt_at, last_attempt_ok, last_attempt_error
               FROM cyclical_gems_explanations WHERE ticker = ?""",
            (ticker,),
        )
        row = cur.fetchone()
        if not row:
            return None
        return {
            "verdict": row[0], "confidence": row[1], "what_turns_the_cycle": row[2],
            "peer_comparison": row[3], "watch_signals": json.loads(row[4]) if row[4] else [],
            "what_would_be_structural": row[5], "sources": json.loads(row[6]) if row[6] else [],
            "source_ids": json.loads(row[7]) if row[7] else [],
            "cost_usd": row[8], "fall_at_refresh": row[9], "last_good_at": row[10],
            "last_attempt_at": row[11], "last_attempt_ok": bool(row[12]) if row[12] is not None else None,
            "last_attempt_error": row[13],
        }
    finally:
        conn.close()


def save_explanation_attempt(ticker, ok, good_fields=None, error=None, cost_usd=0.0,
                              fall_at_refresh=None, now=None):
    """Same "last good text persists across a failed attempt" convention
    as temp_setback_store.save_explanation_attempt()/industries_store.
    save_explanation_attempt(): `good_fields` (a dict with every
    verdict/confidence/... field) is only written on ok=True; a failed
    attempt updates only the attempt-bookkeeping columns, never
    clobbering whatever good text is already on file."""
    now_iso = now or _now_iso()
    conn = _conn()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO cyclical_gems_explanations (ticker) VALUES (?)", (ticker,),
        )
        if ok and good_fields:
            conn.execute(
                """UPDATE cyclical_gems_explanations SET
                     verdict = ?, confidence = ?, what_turns_the_cycle = ?, peer_comparison = ?,
                     watch_signals_json = ?, what_would_be_structural = ?, sources_json = ?,
                     source_ids_json = ?, cost_usd = ?, fall_at_refresh = ?, last_good_at = ?,
                     last_attempt_at = ?, last_attempt_ok = 1, last_attempt_error = NULL
                   WHERE ticker = ?""",
                (good_fields.get("verdict"), good_fields.get("confidence"),
                 good_fields.get("what_turns_the_cycle"), good_fields.get("peer_comparison"),
                 json.dumps(good_fields.get("watch_signals") or []),
                 good_fields.get("what_would_be_structural"),
                 json.dumps(good_fields.get("sources") or []),
                 json.dumps(good_fields.get("source_ids") or []),
                 cost_usd, fall_at_refresh, now_iso, now_iso, ticker),
            )
        else:
            conn.execute(
                """UPDATE cyclical_gems_explanations SET
                     last_attempt_at = ?, last_attempt_ok = 0, last_attempt_error = ?
                   WHERE ticker = ?""",
                (now_iso, error, ticker),
            )
        conn.commit()
    finally:
        conn.close()


def save_headlines(ticker, headlines):
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO cyclical_gems_headlines (ticker, headlines_json, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(ticker) DO UPDATE SET headlines_json = excluded.headlines_json, "
            "updated_at = excluded.updated_at",
            (ticker, json.dumps(headlines or []), _now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


def get_headlines(ticker):
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT headlines_json FROM cyclical_gems_headlines WHERE ticker = ?", (ticker,),
        ).fetchone()
        return json.loads(row[0]) if row else []
    finally:
        conn.close()


def get_batch_state():
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT batch_id, contexts_json, submitted_at FROM cyclical_gems_batch_state WHERE id = 1",
        ).fetchone()
        if not row:
            return None
        return {"batch_id": row[0], "contexts": json.loads(row[1]), "submitted_at": row[2]}
    finally:
        conn.close()


def save_batch_state(batch_id, contexts):
    conn = _conn()
    try:
        conn.execute(
            """INSERT INTO cyclical_gems_batch_state (id, batch_id, contexts_json, submitted_at)
               VALUES (1, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                 batch_id = excluded.batch_id, contexts_json = excluded.contexts_json,
                 submitted_at = excluded.submitted_at""",
            (batch_id, json.dumps(contexts, default=str), _now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


def clear_batch_state():
    conn = _conn()
    try:
        conn.execute("DELETE FROM cyclical_gems_batch_state WHERE id = 1")
        conn.commit()
    finally:
        conn.close()


def record_refresh_run(ticker, ok, error=None, cost_usd=0.0, model=None, batch_id=None, now=None):
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO cyclical_gems_refresh_runs (ticker, at, ok, error, cost_usd, model, batch_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (ticker, now or _now_iso(), 1 if ok else 0, error, cost_usd, model, batch_id),
        )
        conn.commit()
    finally:
        conn.close()


def ingest_cost_last_n_days(n_days):
    conn = _conn()
    try:
        cutoff = datetime.now(timezone.utc)
        cutoff = cutoff.replace(hour=0, minute=0, second=0, microsecond=0)
        from datetime import timedelta
        cutoff = (cutoff - timedelta(days=n_days)).isoformat()
        row = conn.execute(
            "SELECT COALESCE(SUM(cost_usd), 0) FROM cyclical_gems_refresh_runs WHERE at >= ? AND ok = 1",
            (cutoff,),
        ).fetchone()
        return row[0] or 0.0
    finally:
        conn.close()
