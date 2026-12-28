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
    # Director fix round (28 Dec 2026): a single lazily-created marker
    # - "when did anything in this process first go looking for a
    # report" - used ONLY as the staleness reference point for the
    # "no report has EVER arrived" case (is_red()/days_since_last_
    # report() below). Created once, on the first call that finds no
    # dependency_check row at all, and never overwritten after that -
    # it stands in for "since first deploy" without this module
    # needing any real deploy-timestamp source.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS dependency_check_watch (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            first_seen_at TEXT NOT NULL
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


# Director fix round (28 Dec 2026) - PART B4/B5 silent-failure fix: the
# original is_red()/bell logic only ever looked at the LATEST stored
# result, so if no report ever arrives at all (a missing/rotated
# ADMIN_REFRESH_KEY secret, the GitHub Actions workflow disabled, or
# failing before it can POST) the bell stayed quiet forever - exactly
# the silent failure this whole feature exists to catch. Now "red"
# also fires once a report is more than STALE_DAYS_THRESHOLD days old
# (or, if none has EVER arrived, once that many days have passed since
# _first_seen_at()'s own lazily-created marker) - same threshold, same
# single definition, used by the bell (app.py), the Updates tab, AND
# the PART B5 push (maybe_push_alert() below), so all three always
# agree on what "red" means.
STALE_DAYS_THRESHOLD = 8


def _first_seen_at():
    """The first moment anything in this process went looking for a
    report and found none - created once, lazily, the first time
    get_latest() would return None, and never overwritten after that.
    Stands in for 'since first deploy' as the staleness reference for
    the 'no report has EVER arrived' case, since this module has no
    real deploy-timestamp source of its own."""
    with _conn() as conn:
        row = conn.execute(
            "SELECT first_seen_at FROM dependency_check_watch WHERE id = 1"
        ).fetchone()
        if row:
            return datetime.fromisoformat(row[0])
        now = datetime.now(timezone.utc)
        conn.execute(
            "INSERT INTO dependency_check_watch (id, first_seen_at) VALUES (1, ?)",
            (now.isoformat(),),
        )
        return now


def days_since_last_report():
    """Days since the last report arrived - or, if none ever has,
    days since _first_seen_at()'s own marker (lazily created on this
    very call if it doesn't exist yet, so a fresh deploy never starts
    out already looking 'stale'). Always returns a float, never None."""
    latest = get_latest()
    now = datetime.now(timezone.utc)
    if latest is not None:
        checked_at = datetime.fromisoformat(latest["checked_at"])
    else:
        checked_at = _first_seen_at()
    return (now - checked_at).total_seconds() / 86400.0


def is_red():
    """True iff the bell/push should flag red: the last report itself
    was bad (ok=False, or outdated non-empty), OR no report has
    arrived recently enough (days_since_last_report() over
    STALE_DAYS_THRESHOLD) - covering both 'it told us something is
    wrong' and 'it stopped telling us anything at all'."""
    latest = get_latest()
    if latest is not None and (not latest["ok"] or latest["outdated"]):
        return True
    return days_since_last_report() > STALE_DAYS_THRESHOLD


def red_reason():
    """Plain-English reason for the current red state, or None if not
    red. Staleness is checked FIRST - a report that was clean when it
    arrived but hasn't been renewed in over a week is more urgent than
    restating its own now-stale "all good"."""
    days = days_since_last_report()
    if days > STALE_DAYS_THRESHOLD:
        return (f"No update check received for {int(days)} days - check "
                f"the GitHub workflow / ADMIN_REFRESH_KEY secret")
    latest = get_latest()
    if latest is None:
        return None
    if not latest["ok"]:
        return f"Weekly dependency check failed: {latest['error_message'] or 'unknown error'}"
    if latest["outdated"]:
        return f"{len(latest['outdated'])} dependency update(s) available"
    return None


def maybe_push_alert(log=print):
    """Push the owner's phone if is_red() and today's alerts_sent_
    today() cap isn't hit yet - the SAME is_red()/red_reason() the
    bell and Updates tab use, so the push can never disagree with
    what's displayed. Called from two places: server.py's own report-
    arrival endpoint (an immediate signal the moment a fresh report
    turns red) AND scheduler_engine.py's own daily tick (the ONLY
    thing that can catch the 'no report ever arrives again' silent-
    failure case, since nothing else runs when the workflow itself
    goes quiet). Never raises - a failed alert about a problem must
    never itself raise a second problem."""
    if not is_red():
        return
    try:
        import push_send
        import ai_gate
        if not push_send.is_configured():
            return
        if alerts_sent_today() >= MAX_ALERTS_PER_DAY:
            return
        owner = ai_gate.owner_email()
        title = "Dependency check needs attention"
        body = (red_reason() or "")[:180]
        push_send.send_to_email(owner, title, body, url="/admin-dashboard")
        record_alert_sent()
    except Exception as e:
        log(f"[dependency_check_store] push alert failed: {e}")
