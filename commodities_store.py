"""
commodities_store.py

Persistence for TASK 105 (Director-directed, 18 Dec 2026) - the new
Commodities tab. Same SQLite file/volume-resolution rule as every
other *_store.py on this site (one shared stocksdeepdive.db, own
tables via CREATE TABLE IF NOT EXISTS).

  commodities_prices       - one row per commodity key, LATEST values
                              only (never a history - a fresh nightly
                              fetch simply overwrites it). 10y of
                              weekly closes plus the latest daily
                              close, as two JSON-encoded parallel
                              arrays (same "<name>_json" convention
                              rising_stars_store.py's own annual
                              fields use). `error` is set (and the
                              price columns left NULL) when a ticker
                              fails to resolve - the public page shows
                              "Price not available" from this, never a
                              made-up line (see commodities_engine.py).
  commodities_drivers      - one row per commodity key, the CURRENT
                              driver list (driver_engine.py's own
                              shape) as JSON. Overwritten each
                              refresh by driver_engine.merge_drivers()'s
                              own output - the permanent record of
                              every change lives in commodities_
                              change_log below, not here.
  commodities_label_state  - one row per commodity key: the effective
                              label, any pending candidate, and the
                              full "Past calls" history (kept
                              permanently - see decide_label()'s own
                              docstring in driver_engine.py).
  commodities_commentary   - one row per commodity key: the last
                              VALIDATED AI text (summary/what_changed/
                              card_tailwind/card_headwind/what_would_
                              change). A refresh whose output fails
                              driver_engine.validate_commentary()
                              never touches this row - the public
                              keeps reading the last good text, dated
                              by last_good_at, exactly as specced.
  commodities_change_log   - append-only. One row per driver_engine.py
                              log line (merge_drivers()/decide_label())
                              from every refresh, kept forever - "every
                              change is logged with date, reason and
                              source, and kept" (section 4) and "every
                              [label] change is kept permanently" is
                              additionally satisfied by the full
                              history array in commodities_label_state.
  commodities_refresh_runs - append-only. One row per AI refresh
                              attempt (ok/fail, headlines_used, cost_usd,
                              model, batch_id) - what the Admin
                              Dashboard's "Run commentary test" panel
                              and the real weekly job both read back to
                              show the owner exactly what happened.

commodities_prices is REBUILDABLE (db_backup_engine.REBUILDABLE_
TABLES - a fresh nightly fetch rebuilds it from Yahoo). The other four
hold AI-produced judgement/history that CANNOT be recomputed by
re-fetching Yahoo, so they belong under db_backup_engine.BACKUP_
TABLES["AI"], the same bucket top100_scores already uses.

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
        """CREATE TABLE IF NOT EXISTS commodities_prices (
            key TEXT PRIMARY KEY,
            ticker_used TEXT,
            is_proxy INTEGER,
            weekly_dates_json TEXT,
            weekly_prices_json TEXT,
            latest_daily_date TEXT,
            latest_daily_price REAL,
            fetched_at TEXT,
            error TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS commodities_drivers (
            key TEXT PRIMARY KEY,
            drivers_json TEXT NOT NULL,
            updated_at TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS commodities_label_state (
            key TEXT PRIMARY KEY,
            label TEXT,
            pending_label TEXT,
            pending_since TEXT,
            history_json TEXT NOT NULL,
            updated_at TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS commodities_commentary (
            key TEXT PRIMARY KEY,
            summary TEXT,
            what_changed TEXT,
            card_tailwind TEXT,
            card_headwind TEXT,
            what_would_change_json TEXT,
            last_good_at TEXT,
            last_attempt_at TEXT,
            last_attempt_ok INTEGER,
            last_attempt_error TEXT
        )"""
    )
    # TASK 115A (Director-directed, 25 Dec 2026, Part A) - "store with
    # each write-up: label, price/fund level, date" (date is already
    # last_good_at above). Guarded ALTER TABLE, this codebase's own
    # standard pattern for a purely additive column (e.g. top100_store.
    # py's own psychology/sector columns) - label_snapshot/price_level_
    # snapshot are the label and price LEVEL the AI's write-up was
    # actually written against, read back by commodities_engine.
    # refresh_trigger()'s own "has the label/price changed since the
    # last write-up" checks (a)/(b). NULL on a pre-existing row until
    # backfill_commentary_snapshot() (or a real new write-up) fills it.
    try:
        conn.execute("ALTER TABLE commodities_commentary ADD COLUMN label_snapshot TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        conn.execute("ALTER TABLE commodities_commentary ADD COLUMN price_level_snapshot REAL")
    except sqlite3.OperationalError:
        pass
    conn.execute(
        """CREATE TABLE IF NOT EXISTS commodities_change_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key TEXT NOT NULL,
            at TEXT NOT NULL,
            message TEXT NOT NULL
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS commodities_headlines (
            key TEXT PRIMARY KEY,
            headlines_json TEXT NOT NULL,
            updated_at TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS commodities_batch_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            batch_id TEXT NOT NULL,
            contexts_json TEXT NOT NULL,
            submitted_at TEXT NOT NULL
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS commodities_refresh_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key TEXT NOT NULL,
            at TEXT NOT NULL,
            ok INTEGER NOT NULL,
            error TEXT,
            headlines_used INTEGER,
            cost_usd REAL,
            model TEXT,
            batch_id TEXT,
            kind TEXT
        )"""
    )
    return conn


# ----------------------------------------------------------------------
# Prices.
# ----------------------------------------------------------------------

def save_prices(key, ticker_used, is_proxy, weekly_dates, weekly_prices,
                 latest_daily_date, latest_daily_price, error=None):
    """Overwrites this commodity's latest price row. Pass error=<reason>
    and leave the price fields None/empty when the fetch failed - the
    row is written either way (so "Price not available" + its reason
    is itself a real, displayable fact, not a missing row the page has
    to guess about)."""
    conn = _conn()
    try:
        conn.execute(
            """INSERT INTO commodities_prices
               (key, ticker_used, is_proxy, weekly_dates_json, weekly_prices_json,
                latest_daily_date, latest_daily_price, fetched_at, error)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET
                 ticker_used=excluded.ticker_used, is_proxy=excluded.is_proxy,
                 weekly_dates_json=excluded.weekly_dates_json,
                 weekly_prices_json=excluded.weekly_prices_json,
                 latest_daily_date=excluded.latest_daily_date,
                 latest_daily_price=excluded.latest_daily_price,
                 fetched_at=excluded.fetched_at, error=excluded.error""",
            (key, ticker_used, int(bool(is_proxy)), json.dumps(weekly_dates or []),
             json.dumps(weekly_prices or []), latest_daily_date, latest_daily_price,
             _now_iso(), error),
        )
        conn.commit()
    finally:
        conn.close()


def get_prices(key):
    """{"ticker_used", "is_proxy", "weekly_dates", "weekly_prices",
    "latest_daily_date", "latest_daily_price", "fetched_at", "error"}
    or None if nothing has ever been fetched for this key."""
    conn = _conn()
    try:
        row = conn.execute(
            """SELECT ticker_used, is_proxy, weekly_dates_json, weekly_prices_json,
                      latest_daily_date, latest_daily_price, fetched_at, error
               FROM commodities_prices WHERE key = ?""", (key,),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    return {
        "ticker_used": row[0], "is_proxy": bool(row[1]),
        "weekly_dates": json.loads(row[2] or "[]"), "weekly_prices": json.loads(row[3] or "[]"),
        "latest_daily_date": row[4], "latest_daily_price": row[5],
        "fetched_at": row[6], "error": row[7],
    }


def all_prices():
    """{key: get_prices(key)-shaped dict, ...} for every commodity ever
    fetched - the admin "Check prices" panel's own data source."""
    conn = _conn()
    try:
        rows = conn.execute(
            """SELECT key, ticker_used, is_proxy, weekly_dates_json, weekly_prices_json,
                      latest_daily_date, latest_daily_price, fetched_at, error
               FROM commodities_prices""",
        ).fetchall()
    finally:
        conn.close()
    out = {}
    for r in rows:
        out[r[0]] = {
            "ticker_used": r[1], "is_proxy": bool(r[2]),
            "weekly_dates": json.loads(r[3] or "[]"), "weekly_prices": json.loads(r[4] or "[]"),
            "latest_daily_date": r[5], "latest_daily_price": r[6],
            "fetched_at": r[7], "error": r[8],
        }
    return out


# ----------------------------------------------------------------------
# Drivers.
# ----------------------------------------------------------------------

def get_drivers(key):
    """[driver, ...] (driver_engine.py's own shape), or [] if none
    have ever been saved for this key."""
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT drivers_json FROM commodities_drivers WHERE key = ?", (key,),
        ).fetchone()
    finally:
        conn.close()
    return json.loads(row[0]) if row else []


def save_drivers(key, drivers):
    conn = _conn()
    try:
        conn.execute(
            """INSERT INTO commodities_drivers (key, drivers_json, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET drivers_json=excluded.drivers_json,
                                               updated_at=excluded.updated_at""",
            (key, json.dumps(drivers), _now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Label state.
# ----------------------------------------------------------------------

def get_label_state(key):
    """driver_engine's own label_state shape, defaulting to an UNSET
    label (None, no history) when nothing has been saved yet - TASK
    105 Director fix (19 Dec 2026): the earlier default of "neutral"
    made every brand-new commodity show a real "Neutral" badge for its
    first 2 weeks, which is not a call the AI ever actually made.
    driver_engine.decide_label() treats label=None as "no confirmed
    label yet" and applies the first dated-source-backed AI label
    immediately, skipping the two-week stability rule that only
    applies once a label has actually been confirmed."""
    conn = _conn()
    try:
        row = conn.execute(
            """SELECT label, pending_label, pending_since, history_json
               FROM commodities_label_state WHERE key = ?""", (key,),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return {"label": None, "pending_label": None, "pending_since": None, "history": []}
    return {
        "label": row[0], "pending_label": row[1], "pending_since": row[2],
        "history": json.loads(row[3] or "[]"),
    }


def save_label_state(key, label_state):
    conn = _conn()
    try:
        conn.execute(
            """INSERT INTO commodities_label_state
               (key, label, pending_label, pending_since, history_json, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET
                 label=excluded.label, pending_label=excluded.pending_label,
                 pending_since=excluded.pending_since, history_json=excluded.history_json,
                 updated_at=excluded.updated_at""",
            (key, label_state["label"], label_state.get("pending_label"),
             label_state.get("pending_since"), json.dumps(label_state.get("history") or []),
             _now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Commentary (the AI's last good text).
# ----------------------------------------------------------------------

def get_commentary(key):
    """The last GOOD (validated) text, or None if this commodity has
    never had a successful refresh. Always what the public page shows
    - a failed refresh never changes any of these fields (see
    save_commentary_attempt()). `label_snapshot`/`price_level_snapshot`
    (TASK 115A) are the label/price the write-up was actually written
    against - None on a row that predates that migration and hasn't
    been backfilled yet (see backfill_commentary_snapshot())."""
    conn = _conn()
    try:
        row = conn.execute(
            """SELECT summary, what_changed, card_tailwind, card_headwind,
                      what_would_change_json, last_good_at, label_snapshot,
                      price_level_snapshot
               FROM commodities_commentary WHERE key = ?""", (key,),
        ).fetchone()
    finally:
        conn.close()
    if not row or row[5] is None:
        return None
    return {
        "summary": row[0], "what_changed": row[1], "card_tailwind": row[2],
        "card_headwind": row[3], "what_would_change": json.loads(row[4] or "[]"),
        "last_good_at": row[5], "label_snapshot": row[6], "price_level_snapshot": row[7],
    }


def save_commentary_attempt(key, ok, good_fields=None, error=None):
    """Records one refresh attempt. When ok=True, `good_fields` (the
    dict get_commentary() returns, minus last_good_at) OVERWRITES the
    stored text and last_good_at is bumped to now. When ok=False, the
    stored text/last_good_at are left completely untouched - only
    last_attempt_at/last_attempt_ok/last_attempt_error move - this is
    the literal mechanism behind "keep the last good text"."""
    conn = _conn()
    now = _now_iso()
    try:
        existing = conn.execute(
            "SELECT 1 FROM commodities_commentary WHERE key = ?", (key,),
        ).fetchone()
        if not existing:
            conn.execute(
                """INSERT INTO commodities_commentary
                   (key, summary, what_changed, card_tailwind, card_headwind,
                    what_would_change_json, last_good_at, last_attempt_at,
                    last_attempt_ok, last_attempt_error, label_snapshot, price_level_snapshot)
                   VALUES (?, NULL, NULL, NULL, NULL, NULL, NULL, ?, ?, ?, NULL, NULL)""",
                (key, now, int(ok), error),
            )
        if ok:
            gf = good_fields or {}
            conn.execute(
                """UPDATE commodities_commentary SET
                     summary=?, what_changed=?, card_tailwind=?, card_headwind=?,
                     what_would_change_json=?, last_good_at=?,
                     last_attempt_at=?, last_attempt_ok=1, last_attempt_error=NULL,
                     label_snapshot=?, price_level_snapshot=?
                   WHERE key=?""",
                (gf.get("summary"), gf.get("what_changed"), gf.get("card_tailwind"),
                 gf.get("card_headwind"), json.dumps(gf.get("what_would_change") or []),
                 now, now, gf.get("label_snapshot"), gf.get("price_level_snapshot"), key),
            )
        else:
            conn.execute(
                """UPDATE commodities_commentary SET
                     last_attempt_at=?, last_attempt_ok=0, last_attempt_error=?
                   WHERE key=?""",
                (now, error, key),
            )
        conn.commit()
    finally:
        conn.close()


def backfill_commentary_snapshot(key, label_snapshot, price_level_snapshot):
    """TASK 115A one-off migration helper: fills label_snapshot/
    price_level_snapshot for an EXISTING commentary row that predates
    those two columns, ONLY when BOTH are still NULL (so this never
    overwrites a real snapshot an actual write-up already set, and -
    once either field is genuinely set by a real write-up - never
    fires again for that row). A no-op if this key has no commentary
    row at all (nothing to backfill; get_commentary(key) is already
    None, so refresh_trigger()'s own "no write-up yet" trigger (d)
    applies to it directly, not this backfill). Called once per
    nightly tick from submit_commodities_batch() - cheap (a single
    guarded UPDATE) and idempotent, so it is safe to call every night
    rather than track "has this already run once"."""
    conn = _conn()
    try:
        conn.execute(
            """UPDATE commodities_commentary SET label_snapshot=?, price_level_snapshot=?
               WHERE key=? AND last_good_at IS NOT NULL
                 AND label_snapshot IS NULL AND price_level_snapshot IS NULL""",
            (label_snapshot, price_level_snapshot, key),
        )
        conn.commit()
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Headlines (the most recent successful refresh's own set, so a
# driver's/removal's source_ids can be resolved back to a real
# title/date/link on the page - "dated source links").
# ----------------------------------------------------------------------

def save_headlines(key, headlines):
    conn = _conn()
    try:
        conn.execute(
            """INSERT INTO commodities_headlines (key, headlines_json, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET headlines_json=excluded.headlines_json,
                                               updated_at=excluded.updated_at""",
            (key, json.dumps(headlines or []), _now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


def get_headlines(key):
    """{"h1": {"id","title","date","link","source"}, ...} for the most
    recent successful refresh - [] -> {} if none yet."""
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT headlines_json FROM commodities_headlines WHERE key = ?", (key,),
        ).fetchone()
    finally:
        conn.close()
    headlines = json.loads(row[0]) if row else []
    return {h["id"]: h for h in headlines}


# ----------------------------------------------------------------------
# Batch state (one in-flight Batches API submission at a time - same
# singleton-row convention top100_store.get_batch_state() uses).
# ----------------------------------------------------------------------

def save_batch_state(batch_id, contexts):
    """`contexts`: {custom_id: {"key", "allowed_numbers", "allowed_source_ids",
    "headlines", "drivers", "label_state"}, ...} - everything poll_and_
    ingest_commodities_batch() needs to validate/merge each result
    later, SNAPSHOTTED at submission time (never re-read live at
    ingest time, which could by then differ from what the AI actually
    saw). TASK 124 PART B (27 Dec 2026): default=str on the json.
    dumps() below - same defensive convention as industries_store.
    py's own save_batch_state(), which hit a real date-not-
    serializable crash AFTER its batch was already submitted."""
    conn = _conn()
    try:
        conn.execute(
            """INSERT INTO commodities_batch_state (id, batch_id, contexts_json, submitted_at)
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
            "SELECT batch_id, contexts_json, submitted_at FROM commodities_batch_state WHERE id = 1",
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    return {"batch_id": row[0], "contexts": json.loads(row[1]), "submitted_at": row[2]}


def clear_batch_state():
    conn = _conn()
    try:
        conn.execute("DELETE FROM commodities_batch_state WHERE id = 1")
        conn.commit()
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Change log (append-only, kept forever) + refresh runs.
# ----------------------------------------------------------------------

def log_changes(key, messages):
    if not messages:
        return
    conn = _conn()
    now = _now_iso()
    try:
        conn.executemany(
            "INSERT INTO commodities_change_log (key, at, message) VALUES (?, ?, ?)",
            [(key, now, m) for m in messages],
        )
        conn.commit()
    finally:
        conn.close()


def change_log(key, limit=200):
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT at, message FROM commodities_change_log WHERE key = ? ORDER BY id DESC LIMIT ?",
            (key, limit),
        ).fetchall()
    finally:
        conn.close()
    return [{"at": r[0], "message": r[1]} for r in rows]


def record_refresh_run(key, ok, error=None, headlines_used=0, cost_usd=0.0, model=None, batch_id=None, kind=None):
    """`kind`: "auto" (TASK 115A: the unified label-change/big-move/
    staleness/first-write-up cadence - commodities_engine.AUTO_
    REFRESH_KIND), "manual" (the Admin Dashboard's own single-key "Run
    commentary test" button), "manual_batch" (the Admin Dashboard's
    "Refresh all commodities now" batch submission), or None for any
    caller that predates this field. commodities_engine.refresh_
    trigger()'s own retry-exhaustion safety rail reads back only
    kind="auto" rows via last_refresh_run_by_kind() - a "manual"/
    "manual_batch" admin run must never count toward, reset, or block
    the real cadence (TASK 105 Director fix, 19 Dec 2026, item 2 round
    2; kept unchanged by TASK 115A's own cadence rework)."""
    conn = _conn()
    try:
        conn.execute(
            """INSERT INTO commodities_refresh_runs
               (key, at, ok, error, headlines_used, cost_usd, model, batch_id, kind)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (key, _now_iso(), int(ok), error, headlines_used, cost_usd, model, batch_id, kind),
        )
        conn.commit()
    finally:
        conn.close()


def last_refresh_run(key):
    conn = _conn()
    try:
        row = conn.execute(
            """SELECT at, ok, error, headlines_used, cost_usd, model, batch_id, kind
               FROM commodities_refresh_runs WHERE key = ? ORDER BY id DESC LIMIT 1""",
            (key,),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    return {
        "at": row[0], "ok": bool(row[1]), "error": row[2], "headlines_used": row[3],
        "cost_usd": row[4], "model": row[5], "batch_id": row[6], "kind": row[7],
    }


def last_refresh_run_by_kind(key, kind):
    """The most recent refresh run of this EXACT `kind` for `key`, or
    None if none yet - the one query commodities_engine.refresh_
    trigger() needs to check its own retry-exhaustion safety rail
    against only kind="auto" rows (see record_refresh_run()'s own
    docstring)."""
    conn = _conn()
    try:
        row = conn.execute(
            """SELECT at, ok, error, headlines_used, cost_usd, model, batch_id, kind
               FROM commodities_refresh_runs WHERE key = ? AND kind = ? ORDER BY id DESC LIMIT 1""",
            (key, kind),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    return {
        "at": row[0], "ok": bool(row[1]), "error": row[2], "headlines_used": row[3],
        "cost_usd": row[4], "model": row[5], "batch_id": row[6], "kind": row[7],
    }


def refresh_attempt_count_since(key, kind, since_iso):
    """Count of commodities_refresh_runs rows for this key/kind at or
    after since_iso (ok or not) - commodities_engine.refresh_kind_
    due()'s own retry cap (TASK 105B item 4: "1 original + up to 2
    retries per commodity per week") counts every attempt of a kind
    since the checkpoint, not just failed ones, so the cap is a hard
    ceiling on total attempts regardless of why earlier ones failed."""
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM commodities_refresh_runs WHERE key = ? AND kind = ? AND at >= ?",
            (key, kind, since_iso),
        ).fetchone()
    finally:
        conn.close()
    return row[0] if row else 0


def refresh_attempts_since(key, kind, since_iso):
    """Every ("at", "error") pair for commodities_refresh_runs rows of
    this key/kind at or after `since_iso` - refresh_attempt_count_
    since()'s own row-level detail (TASK 119, Director-directed,
    urgent, 26 Dec 2026), needed so a caller can decide WHICH attempts
    actually count toward a retry cap (commodities_engine._retries_
    exhausted() ignoring TASK 114's own since-fixed schema-bug errors
    and anything from before that fix's own deploy), rather than
    treating every stored attempt, whatever it failed with, equally."""
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT at, error FROM commodities_refresh_runs WHERE key = ? AND kind = ? AND at >= ? ORDER BY id",
            (key, kind, since_iso),
        ).fetchall()
    finally:
        conn.close()
    return [{"at": r[0], "error": r[1]} for r in rows]


def refresh_runs_since(since_iso):
    """Every refresh run at or after `since_iso` (an ISO timestamp) -
    used to sum this calendar month's cost without needing a second,
    independent monthly-cost table (ai_usage_store.usage_by_feature_
    this_month() is the authoritative one the $2/month cap actually
    checks; this is only for the admin panel's own per-run detail)."""
    conn = _conn()
    try:
        rows = conn.execute(
            """SELECT key, at, ok, error, headlines_used, cost_usd, model, batch_id, kind
               FROM commodities_refresh_runs WHERE at >= ? ORDER BY id DESC""",
            (since_iso,),
        ).fetchall()
    finally:
        conn.close()
    return [
        {"key": r[0], "at": r[1], "ok": bool(r[2]), "error": r[3], "headlines_used": r[4],
         "cost_usd": r[5], "model": r[6], "batch_id": r[7], "kind": r[8]}
        for r in rows
    ]
