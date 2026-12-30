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
"watchdog_results") so other features can add their own alerts later
without a schema change - never a watchdog-only table in disguise.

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

# An alert older than this is dropped regardless of read state - an
# admin feed, not a permanent log (see prune_old_alerts()).
DEFAULT_RETENTION_DAYS = 90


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
            read_at TEXT
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_owner_alerts_read_at ON owner_alerts(read_at)")
    return conn


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def add_alert(source, text, priority=PRIORITY_NORMAL, link=None):
    """Creates one new, unread alert. `priority` falls back to
    "normal" for any value outside PRIORITY_NORMAL/PRIORITY_HIGH -
    never raises on a typo'd caller."""
    if priority not in _VALID_PRIORITIES:
        priority = PRIORITY_NORMAL
    with _conn() as conn:
        conn.execute(
            "INSERT INTO owner_alerts (source, text, priority, link, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (source, text, priority, link, _now_iso()),
        )


def _row_to_dict(row):
    return {"id": row[0], "source": row[1], "text": row[2], "priority": row[3],
            "link": row[4], "created_at": row[5], "read_at": row[6]}


def recent_alerts(limit=50):
    """Every alert, newest first, read or not - for the popover's own
    "recent" list."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT id, source, text, priority, link, created_at, read_at "
            "FROM owner_alerts ORDER BY created_at DESC LIMIT ?",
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
