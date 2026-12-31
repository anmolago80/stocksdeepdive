"""
owner_alerts_store.py

TASK 133 PART B6 (Director-directed, owner-approved, 31 Dec 2026) -
the owner-only admin bell (app.py's _render_admin_bell(), driven
today by the single dependency_check_store.is_red() boolean) has no
per-entry storage: it can't hold a dated list of alerts, each with
its own priority. This module adds exactly that, scoped to the admin
bell only - NOT a new user-facing notification system (the Director's
own decision: non-owner users get push only for now; the thesis check
itself is owner-only until WATCHDOG_THESIS_LIVE=1 anyway).

Every alert carries a `source` tag (e.g. "watchdog_nightly",
"watchdog_results", "job_failure", "cost_cap", "ai_rejected") so other
features can add their own alerts later without a schema change -
never a watchdog-only table in disguise.

TASK 134 (Director-directed, owner-approved, 31 Dec 2026): add_alert()
now takes an optional `dedup_key` - when given, an existing row under
the same key is UPDATED in place (text/priority/link refreshed,
read_at cleared) instead of a new row being added, satisfying every
one-entry-per-job-per-day/one-per-feature-per-month rule TASK 134's
own 3 new sources need. add_alert() ALSO now never raises itself - a
write failure is logged (via the caller's own `log`, defaulting to
print) and swallowed, so a bad alert write can never take a real job
down; callers never need their own try/except around it. Popover
window tightened to 30 entries / 30 days retention (was 50/20/90 -
TASK 134's own explicit numbers).

Rebuildable (not HISTORY) - losing this table only means the owner
loses old alert text; it is never a 2nd source of truth for anything
a score/ranking/Deep Dive touches, and nothing here is reconstructed
from it (see db_backup_engine.py's own REBUILDABLE_TABLES comment).
"""
import os
import sqlite3
from datetime import datetime, timedelta, timezone


def _data_dir():
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


DB_PATH = os.path.join(_data_dir(), "stocksdeepdive.db")

PRIORITY_NORMAL = "normal"
PRIORITY_HIGH = "high"
_VALID_PRIORITIES = (PRIORITY_NORMAL, PRIORITY_HIGH)

# TASK 134 (Director-directed, owner-approved, 31 Dec 2026): the
# popover's own "newest first, max 30" + "pruned after 30 days".
POPOVER_LIMIT = 30
DEFAULT_RETENTION_DAYS = 30


def _conn():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS owner_alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            text TEXT NOT NULL,
            priority TEXT NOT NULL DEFAULT 'normal',
            link TEXT,
            created_at TEXT NOT NULL,
            read_at TEXT,
            dedup_key TEXT UNIQUE
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_owner_alerts_read_at ON owner_alerts(read_at)")
    return conn


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def add_alert(source, text, priority=PRIORITY_NORMAL, link=None, dedup_key=None, log=print):
    """Creates one new, unread alert - or, when `dedup_key` is given
    and a row under that SAME key already exists, updates that row in
    place (text/priority/link refreshed, created_at bumped, read_at
    cleared back to unread) instead of adding a duplicate. This is
    how every TASK 134 source gets its own "one per job per day" /
    "one per feature per month" rule: the caller builds a dedup_key
    that already encodes the job/feature + the day/month, and this
    function does the rest.

    `priority` falls back to "normal" for any value outside
    PRIORITY_NORMAL/PRIORITY_HIGH - never raises on a typo'd caller.

    NEVER RAISES (TASK 134's own "never let alert-writing break a
    job" rule) - a write failure is passed to `log` (defaulting to
    print, so a bare call from a module with no logger of its own
    still surfaces it) and swallowed.

    Returns True if this call created a BRAND NEW row (worth a push,
    for the one source - job_failure - that pushes), False if it
    updated an existing deduped row (a routine re-check, never a 2nd
    push for the same still-ongoing issue) or if the write itself
    failed."""
    if priority not in _VALID_PRIORITIES:
        priority = PRIORITY_NORMAL
    now = _now_iso()
    try:
        with _conn() as conn:
            if dedup_key:
                existing = conn.execute(
                    "SELECT 1 FROM owner_alerts WHERE dedup_key = ?", (dedup_key,)).fetchone()
                conn.execute(
                    "INSERT INTO owner_alerts (source, text, priority, link, created_at, dedup_key) "
                    "VALUES (?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(dedup_key) DO UPDATE SET "
                    "text = excluded.text, priority = excluded.priority, "
                    "link = excluded.link, created_at = excluded.created_at, read_at = NULL",
                    (source, text, priority, link, now, dedup_key),
                )
                return existing is None
            conn.execute(
                "INSERT INTO owner_alerts (source, text, priority, link, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (source, text, priority, link, now),
            )
            return True
    except Exception as e:
        try:
            log(f"[owner_alerts_store] add_alert failed (source={source!r}, "
                f"dedup_key={dedup_key!r}): {e}")
        except Exception:
            pass
        return False


def _row_to_dict(row):
    return {"id": row[0], "source": row[1], "text": row[2], "priority": row[3],
            "link": row[4], "created_at": row[5], "read_at": row[6]}


def recent_alerts(limit=POPOVER_LIMIT):
    """Every alert, newest first, read or not - for the popover's own
    "recent" list."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT id, source, text, priority, link, created_at, read_at "
            "FROM owner_alerts ORDER BY created_at DESC, id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def unread_count():
    with _conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM owner_alerts WHERE read_at IS NULL").fetchone()
    return row[0] if row else 0


def has_unread_high_priority():
    """True if any UNREAD alert is high priority - the admin bell's
    own red-dot condition, OR'd with dependency_check_store.is_red()
    (see app.py's _render_admin_bell())."""
    with _conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM owner_alerts WHERE read_at IS NULL AND priority = ? LIMIT 1",
            (PRIORITY_HIGH,),
        ).fetchone()
    return row is not None


def mark_all_read():
    """TASK 133 PART B6: the Director's own spec says "opening the
    popover marks entries read" - Streamlit's st.popover has no
    Python-visible "was just opened" event (its context body runs on
    every script rerun regardless of open/closed state, same as
    st.expander), so there is no reliable way to fire this purely on
    open. Call this instead from an explicit "Mark all read" button
    inside the popover (see app.py's _render_admin_bell()) - the
    closest honest equivalent given that constraint."""
    now = _now_iso()
    with _conn() as conn:
        conn.execute("UPDATE owner_alerts SET read_at = ? WHERE read_at IS NULL", (now,))


def prune_old_alerts(retention_days=DEFAULT_RETENTION_DAYS):
    cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with _conn() as conn:
        cur = conn.execute("DELETE FROM owner_alerts WHERE created_at < ?", (cutoff,))
        return cur.rowcount


# ----------------------------------------------------------------- #
# TASK 134 (Director-directed, owner-approved, 31 Dec 2026) - shared
# helpers for the 3 new sources, so every call site across the
# scheduler/AI engines is a single line, never its own re-derivation
# of the dedup-key/text shape.
# ----------------------------------------------------------------- #

def admin_dashboard_link():
    """The Admin Dashboard page's own URL - every TASK 134 alert's
    own default `link`, shared here so every engine module calls ONE
    implementation instead of each duplicating it. Its 4 tabs (TASK
    111) are a plain st.radio keyed by session_state, never a URL
    query param, so a specific TAB can't actually be deep-linked -
    this is the closest honest "right tab where possible" gets."""
    site = (os.environ.get("SITE_BASE_URL", "").strip() or "https://stocksdeepdive.com").rstrip("/")
    return f"{site}/admin-dashboard"


def alert_job_failure(job_name, reason, link=None, log=print):
    """source="job_failure", HIGH priority - one entry per job per
    UTC day (dedup_key encodes job_name + today's date), updated in
    place on every later check the same day rather than duplicated.
    Returns True iff this is a BRAND NEW alert today for this job -
    the caller's own cue to also push once (see scheduler_engine.
    check_and_alert_job_health())."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    text = f"{job_name} ({today}): {reason}"
    return add_alert(source="job_failure", text=text, priority=PRIORITY_HIGH,
                      link=link or admin_dashboard_link(),
                      dedup_key=f"job_failure:{job_name}:{today}", log=log)


def alert_cost_cap_reached(feature, cap_usd, spend_usd, link=None, log=print):
    """source="cost_cap", HIGH priority - one entry per feature per
    calendar month (dedup_key encodes feature + year-month)."""
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    text = f"{feature}: ${spend_usd:.2f} of ${cap_usd:.2f} monthly cap reached - AI work skipped"
    add_alert(source="cost_cap", text=text, priority=PRIORITY_HIGH,
              link=link or admin_dashboard_link(), dedup_key=f"cost_cap:{feature}:{month}", log=log)


def alert_ai_rejected(job_label, rejected, total, examples, link=None, log=print):
    """source="ai_rejected", NORMAL priority - ONE entry per job RUN
    (never per ticker/per rejected answer - `examples` is already the
    caller's own capped-at-10 [(ticker, reason), ...] list). No
    dedup_key - every run is its own distinct event, never collapsed
    with an earlier one."""
    listed = ", ".join(f"{t} ({r})" for t, r in examples[:10])
    text = f"{job_label}: {rejected} of {total} answers rejected - {listed}"
    add_alert(source="ai_rejected", text=text, priority=PRIORITY_NORMAL,
              link=link or admin_dashboard_link(), log=log)
