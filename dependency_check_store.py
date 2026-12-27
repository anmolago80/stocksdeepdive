"""
dependency_check_store.py

TASK 121B PART B2/B3 (Director-directed, urgent, 27 Dec 2026) -
storage for the weekly dependency-update check's own latest result.
Same SQLite file / volume-resolution rule as push_store.py/follow_
store.py (see push_store.py's own module docstring for why SQLite
over a hand-rolled JSON file).

The check itself runs in a GitHub Actions workflow (.github/workflows/
weekly-dependency-check.yml), not on this server - a GitHub-hosted
runner has pip's own index access this server's own outbound network
policy may not, and keeps the live site from ever running `pip list
--outdated` itself. The workflow POSTs its result to server.py's
/admin/deps-check-report endpoint (HMAC-style ADMIN_REFRESH_KEY auth,
same convention as server.py's own _admin_preview_ok()), which calls
save_latest() below. Only the LATEST result is kept - PART B3's own
Admin "Updates" tab only ever needs "what did the last run find", and
a failed/outdated check from last week is superseded by this week's,
never accumulated into a history table.
"""
import json
import os
import sqlite3
from datetime import datetime, timezone


def _data_dir():
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


DB_PATH = os.path.join(_data_dir(), "stocksdeepdive.db")


def _conn():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS dependency_check (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            checked_at TEXT NOT NULL,
            ok INTEGER NOT NULL,
            outdated_json TEXT NOT NULL,
            error_message TEXT
        )"""
    )
    # TASK 121B PART B5 (Director-directed, urgent, 27 Dec 2026): one
    # row per push alert actually sent - server.py's own endpoint
    # checks alerts_sent_today() < MAX_ALERTS_PER_DAY before sending
    # another, so a red condition can never push the owner's phone
    # more than a handful of times in one day (e.g. a manual
    # workflow_dispatch re-run, or a retried webhook delivery).
    conn.execute(
        """CREATE TABLE IF NOT EXISTS dependency_check_alert_log (
            sent_at TEXT NOT NULL
        )"""
    )
    return conn


MAX_ALERTS_PER_DAY = 5


def alerts_sent_today():
    """Count of dependency-check push alerts already sent today (UTC
    calendar day) - PART B5's own cap, checked by the caller BEFORE
    deciding to send another."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with _conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM dependency_check_alert_log WHERE sent_at LIKE ?",
            (f"{today}%",),
        ).fetchone()
    return row[0] if row else 0


def record_alert_sent():
    with _conn() as conn:
        conn.execute(
            "INSERT INTO dependency_check_alert_log (sent_at) VALUES (?)",
            (datetime.now(timezone.utc).isoformat(),),
        )


def save_latest(ok, outdated, error_message=None):
    """Upserts the single latest-result row (id is always 1 - see the
    table's own CHECK constraint above, matching this module's own
    "only ever one row, no history" contract). `outdated`: [{"package",
    "current", "latest"}, ...] (empty list when ok=True and nothing is
    outdated). `error_message`: the check's own failure reason when
    ok=False and the check itself couldn't complete (e.g. pip's own
    index was unreachable) - distinct from ok=True with a non-empty
    `outdated` list (the check ran fine, it just found updates)."""
    with _conn() as conn:
        conn.execute(
            "INSERT INTO dependency_check (id, checked_at, ok, outdated_json, error_message) "
            "VALUES (1, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET checked_at=excluded.checked_at, "
            "ok=excluded.ok, outdated_json=excluded.outdated_json, "
            "error_message=excluded.error_message",
            (datetime.now(timezone.utc).isoformat(), 1 if ok else 0,
             json.dumps(outdated or []), error_message),
        )


def get_latest():
    """{"checked_at", "ok", "outdated", "error_message"} or None if the
    weekly check has never reported in yet."""
    with _conn() as conn:
        row = conn.execute(
            "SELECT checked_at, ok, outdated_json, error_message "
            "FROM dependency_check WHERE id = 1"
        ).fetchone()
    if not row:
        return None
    checked_at, ok, outdated_json, error_message = row
    return {
        "checked_at": checked_at, "ok": bool(ok),
        "outdated": json.loads(outdated_json) if outdated_json else [],
        "error_message": error_message,
    }
