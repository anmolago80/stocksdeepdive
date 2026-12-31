"""
TASK 121B (Director-directed, urgent, 27 Dec 2026) - site protection:
PART B1 (library freeze - exact pins) and PART B6 (log noise - silence
streamlit's own "No runtime found, using MemoryCacheStorageManager"
warning in non-Streamlit-script-run contexts, never touching any
other log line).

Run: python3 tests/test_director_task121b_site_protection.py
"""
import logging
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

passed = 0
failed = 0


def check(label, condition):
    global passed, failed
    if condition:
        passed += 1
        print(f"  OK: {label}")
    else:
        failed += 1
        print(f"  FAIL: {label}")


print("PART B1: library freeze - exact version pins")

_req_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "requirements.txt")
with open(_req_path) as f:
    _req_lines = [
        line.strip() for line in f
        if line.strip() and not line.strip().startswith("#")
    ]

check("B1a: requirements.txt has at least 90 pinned package lines "
      "(direct + transitive - the full resolved closure)",
      len(_req_lines) >= 90)

_unpinned = [line for line in _req_lines if "==" not in line]
check("B1b: every single line is an EXACT == pin - zero lines still use "
      ">=, <, ~=, or a bare package name",
      not _unpinned)
if _unpinned:
    print(f"    unpinned lines found: {_unpinned}")

_dup_names = {}
for line in _req_lines:
    name = re.split(r"[=<>~\[]", line, maxsplit=1)[0].strip().lower()
    _dup_names[name] = _dup_names.get(name, 0) + 1
_dupes = {k: v for k, v in _dup_names.items() if v > 1}
check("B1c: no package is pinned twice (no duplicate/conflicting pin lines)",
      not _dupes)

# B1d: every package this codebase's own module docstrings/comments
# document as a REAL import (streamlit, yfinance, pandas, anthropic,
# fastapi, uvicorn, httpx, pywebpush, mcp, pypdf, markdown, scipy,
# scikit-learn, Pillow, tzdata, lxml, plotly, trendspy, newsapi-python,
# requests, openpyxl, Authlib, stripe, beautifulsoup4) is still present
# and still pinned - this task made no code changes, so nothing it
# actually needs can have silently dropped off the list.
_expected_direct = [
    "streamlit", "yfinance", "pandas", "trendspy", "newsapi-python", "requests",
    "lxml", "plotly", "openpyxl", "anthropic", "authlib", "stripe", "fastapi",
    "uvicorn", "httpx", "pywebpush", "mcp", "pypdf", "markdown", "scipy",
    "scikit-learn", "pillow", "tzdata", "beautifulsoup4",
]
_pinned_names = set(_dup_names.keys())
_missing_direct = [p for p in _expected_direct if p.lower() not in _pinned_names]
check("B1d: every previously->=-pinned direct dependency is still present "
      "(nothing dropped while rewriting the file)",
      not _missing_direct)
if _missing_direct:
    print(f"    missing: {_missing_direct}")

check("B1e: uvicorn keeps its [standard] extra (the extra's own sub-deps - "
      "uvloop/httptools/watchfiles/websockets/python-dotenv/pyyaml - are "
      "still separately pinned below, confirming the extra really is "
      "still being installed, not silently dropped)",
      any(line.startswith("uvicorn[standard]==") for line in _req_lines)
      and "uvloop" in _pinned_names and "httptools" in _pinned_names
      and "watchfiles" in _pinned_names)

print()
print("PART B6: log noise - silence cache_data_api's 'No runtime found' warning")

import scheduler_engine  # noqa: E402

_CACHE_LOGGER_NAME = "streamlit.runtime.caching.cache_data_api"

# Reset to a clean baseline before each check, since setLevel() is
# process-wide and this test file runs in the same process as every
# other test the sweep executes.
logging.getLogger(_CACHE_LOGGER_NAME).setLevel(logging.NOTSET)
logging.getLogger("httpx").setLevel(logging.NOTSET)
scheduler_engine._scheduler_thread = None

with mock.patch.object(scheduler_engine.threading, "Thread") as MockThread:
    MockThread.return_value.is_alive.return_value = True
    scheduler_engine.start(log=lambda *a, **k: None)

check("B6a: starting the scheduler raises cache_data_api's own logger "
      "level above WARNING (its one noisy line is now dropped before "
      "it reaches any handler)",
      logging.getLogger(_CACHE_LOGGER_NAME).getEffectiveLevel() > logging.WARNING)
check("B6b: a genuinely unrelated logger (httpx) is completely "
      "untouched by this fix - still NOTSET, not silently raised too",
      logging.getLogger("httpx").level == logging.NOTSET)
check("B6c: the root logger's own level is untouched (this fix is scoped "
      "to the ONE named logger only, never the root)",
      logging.getLogger().level != logging.getLogger(_CACHE_LOGGER_NAME).level
      or logging.getLogger().level == logging.WARNING)

# B6d: a DIFFERENT logger under the same streamlit.runtime.caching
# package (a sibling module) must stay completely unaffected - proves
# this isn't a package-wide silence, just the one exact logger name.
_sibling = logging.getLogger("streamlit.runtime.caching.cache_resource_api")
check("B6d: a sibling logger (cache_resource_api) is NOT silenced - "
      "this fix names exactly one logger, nothing broader",
      _sibling.getEffectiveLevel() <= logging.WARNING)

# B6e: the fix is idempotent - calling start() again (the lock already
# held, thread already "alive") is a no-op and doesn't error.
with mock.patch.object(scheduler_engine.threading, "Thread") as MockThread2:
    scheduler_engine.start(log=lambda *a, **k: None)
check("B6e: a second start() call (thread already alive) is a safe no-op",
      MockThread2.call_count == 0)

# Clean up process-wide state so this test file never leaks into
# another test's own logging expectations within the same sweep run.
logging.getLogger(_CACHE_LOGGER_NAME).setLevel(logging.NOTSET)
scheduler_engine._scheduler_thread = None


print()
print("PART B2: weekly dependency-update check")

import tempfile  # noqa: E402

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task121b_test_")

import dependency_check_store as dcs  # noqa: E402

check("B2a: dependency_check_store.get_latest() is None before any check "
      "has ever reported in", dcs.get_latest() is None)

dcs.save_latest(True, [{"package": "streamlit", "current": "1.69.0", "latest": "1.70.0"}])
_latest = dcs.get_latest()
check("B2b: save_latest()/get_latest() round-trips ok=True + the outdated list",
      _latest["ok"] is True and _latest["outdated"][0]["package"] == "streamlit")

dcs.save_latest(False, [], error_message="pip index timeout")
_latest2 = dcs.get_latest()
check("B2c: a later save_latest() call REPLACES the row (single-row table, "
      "only the latest result is kept)",
      _latest2["ok"] is False and _latest2["outdated"] == []
      and _latest2["error_message"] == "pip index timeout")

import server  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

_client = TestClient(server.app)

with mock.patch.dict(os.environ, {"ADMIN_REFRESH_KEY": "test-deps-check-key"}):
    _r_no_key = _client.post("/admin/deps-check-report", json={"ok": True, "outdated": []})
    check("B2d: POST /admin/deps-check-report with no X-Admin-Key header -> 403",
          _r_no_key.status_code == 403)

    _r_wrong_key = _client.post("/admin/deps-check-report", json={"ok": True, "outdated": []},
                                 headers={"X-Admin-Key": "wrong"})
    check("B2e: ...with the WRONG key -> 403", _r_wrong_key.status_code == 403)

    _r_ok = _client.post(
        "/admin/deps-check-report",
        json={"ok": True, "outdated": [{"package": "fastapi", "current": "0.168.5",
                                         "latest": "0.169.0"}]},
        headers={"X-Admin-Key": "test-deps-check-key"},
    )
    check("B2f: ...with the CORRECT key -> 204, and the result is saved",
          _r_ok.status_code == 204 and dcs.get_latest()["outdated"][0]["package"] == "fastapi")

    _r_bad_body = _client.post(
        "/admin/deps-check-report", content=b"not json",
        headers={"X-Admin-Key": "test-deps-check-key", "Content-Type": "application/json"},
    )
    check("B2g: a malformed (non-JSON) body -> 400", _r_bad_body.status_code == 400)

    for _ in range(8):
        _client.post("/admin/deps-check-report", json={"ok": True, "outdated": []},
                      headers={"X-Admin-Key": "wrong"})
    _r_locked = _client.post("/admin/deps-check-report", json={"ok": True, "outdated": []},
                              headers={"X-Admin-Key": "test-deps-check-key"})
    check("B2h: 8 failed attempts lock out even the CORRECT key (brute-force "
          "protection, same shape as server.py's own _admin_preview_ok())",
          _r_locked.status_code == 403)

# Reset the module-level lockout counter so this test file never leaks
# into another test's own expectations within the same sweep run.
server._deps_check_fail_times.clear()

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                 ".github", "scripts"))
import weekly_dependency_check as wdc  # noqa: E402

_req_text = (
    "# comment\nstreamlit==1.69.0\nfastapi==0.168.5\nuvicorn[standard]==0.34.0\n\nrequests==2.32.3\n"
)
_pinned = wdc.pinned_packages(_req_text)
check("B2i: pinned_packages() parses requirements.txt's own ==-pinned lines, "
      "skipping comments/blanks and stripping extras (uvicorn[standard] -> uvicorn)",
      _pinned == {"streamlit": "1.69.0", "fastapi": "0.168.5",
                  "uvicorn": "0.34.0", "requests": "2.32.3"})

check("B2j: latest_version_from_pip_index_output() picks the FIRST version "
      "from pip's own 'Available versions:' line",
      wdc.latest_version_from_pip_index_output(
          "Available versions: 1.70.0, 1.69.0, 1.68.0") == "1.70.0")
check("B2k: ...None when that line isn't present at all (never guessed from "
      "a different line)", wdc.latest_version_from_pip_index_output("garbage") is None)


class _FakeProc:
    def __init__(self, returncode, stdout, stderr):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


check("B2l: check_one_package() returns the latest version on a successful "
      "pip index lookup",
      wdc.check_one_package(
          "streamlit",
          runner=lambda cmd, **kw: _FakeProc(0, "Available versions: 1.70.0, 1.69.0", ""))
      == ("1.70.0", None))
check("B2m: ...an error message (never a raised exception) on a non-zero exit",
      wdc.check_one_package(
          "ghost-pkg",
          runner=lambda cmd, **kw: _FakeProc(1, "", "ERROR: No matching distribution"))
      == (None, "ERROR: No matching distribution"))
check("B2n: ...an error message (never a raised exception) when the runner "
      "itself raises (e.g. a subprocess timeout)",
      wdc.check_one_package(
          "slow-pkg", runner=lambda cmd, **kw: (_ for _ in ()).throw(TimeoutError("timed out")))
      == (None, "timed out"))

check("B2o: build_check_result() with every lookup succeeding and nothing "
      "newer -> ok=True, nothing outdated",
      wdc.build_check_result(_pinned, lambda name: (_pinned[name], None))
      == {"ok": True, "outdated": [], "error_message": None})

_one_newer = wdc.build_check_result(
    _pinned, lambda name: ("9.9.9", None) if name == "streamlit" else (_pinned[name], None))
check("B2p: ...one package newer than pinned -> ok=True (the CHECK itself "
      "ran fine), that one package listed in outdated",
      _one_newer["ok"] is True
      and _one_newer["outdated"] == [{"package": "streamlit", "current": "1.69.0", "latest": "9.9.9"}])

_all_fail = wdc.build_check_result(_pinned, lambda name: (None, "network error"))
check("B2q: EVERY package's own lookup failing -> ok=False (a systemic "
      "problem, not folded into 'nothing outdated')",
      _all_fail["ok"] is False and _all_fail["outdated"] == []
      and "network error" in _all_fail["error_message"])

_some_fail = wdc.build_check_result(
    _pinned, lambda name: (None, "flaky") if name == "requests" else (_pinned[name], None))
check("B2r: ONE package's own lookup failing (not every one) -> ok=True "
      "still - a single bad lookup never takes down the whole weekly check",
      _some_fail["ok"] is True)

check("B2s: needs_github_issue() is False only when ok=True and nothing outdated",
      wdc.needs_github_issue({"ok": True, "outdated": []}) is False
      and wdc.needs_github_issue({"ok": True, "outdated": [{"package": "x"}]}) is True
      and wdc.needs_github_issue({"ok": False, "outdated": []}) is True)

class _FakeHTTPResponse:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(204)):
    check("B2t: report_to_server() returns True on a 2xx response",
          wdc.report_to_server("https://example.com", "k", {"ok": True, "outdated": []}) is True)

with mock.patch("urllib.request.urlopen", side_effect=OSError("connection refused")):
    check("B2u: ...False (never raises) when the POST itself fails entirely",
          wdc.report_to_server("https://example.com", "k", {"ok": True, "outdated": []}) is False)


print()
print("PART B3: Admin 'Updates' tab")

import inspect  # noqa: E402

import app  # noqa: E402

check("B3a: '🔄 Updates' is one of the admin dashboard's own tab labels",
      "🔄 Updates" in inspect.getsource(app.page_admin_dashboard))

with mock.patch.object(app.st, "markdown"), mock.patch.object(app.st, "caption"), \
     mock.patch.object(app.st, "info") as _b3_info, \
     mock.patch.object(dcs, "get_latest", return_value=None):
    app._render_dependency_updates_admin_panel()
check("B3b: no weekly check has reported in yet -> st.info(), no crash",
      _b3_info.called)

with mock.patch.object(app.st, "markdown"), mock.patch.object(app.st, "caption"), \
     mock.patch.object(app.st, "success") as _b3_success, \
     mock.patch.object(app.st, "error") as _b3_error, mock.patch.object(app.st, "dataframe") as _b3_df:
    dcs.save_latest(True, [])
    app._render_dependency_updates_admin_panel()
check("B3c: ok=True, nothing outdated -> st.success(), no dataframe/error",
      _b3_success.called and not _b3_error.called and not _b3_df.called)

with mock.patch.object(app.st, "markdown"), mock.patch.object(app.st, "caption"), \
     mock.patch.object(app.st, "warning") as _b3_warning, \
     mock.patch.object(app.st, "error") as _b3_error2, mock.patch.object(app.st, "dataframe") as _b3_df2:
    dcs.save_latest(True, [{"package": "streamlit", "current": "1.69.0", "latest": "1.70.0"}])
    app._render_dependency_updates_admin_panel()
check("B3d: ok=True with outdated packages -> st.warning() + the outdated table "
      "rendered via st.dataframe(), no error()",
      _b3_warning.called and _b3_df2.called and not _b3_error2.called)

with mock.patch.object(app.st, "markdown"), mock.patch.object(app.st, "caption"), \
     mock.patch.object(app.st, "error") as _b3_error3, mock.patch.object(app.st, "dataframe") as _b3_df3:
    dcs.save_latest(False, [], error_message="pip index timeout")
    app._render_dependency_updates_admin_panel()
check("B3e: ok=False (the check itself failed) -> st.error(), never a table",
      _b3_error3.called and not _b3_df3.called)

check("B3f: the panel has no owner-gate of its own - same 'final section of "
      "this page, the outer owner check already covers it' pattern as every "
      "other admin panel in this file (never a second, redundant check)",
      "ai_gate.is_owner" not in inspect.getsource(app._render_dependency_updates_admin_panel))


print()
print("PART B4: notification bell + Director fix round (28 Dec 2026) - "
      "silent-failure (staleness) + CSS positioning")

import push_send
import ai_gate


def _set_watch_first_seen(days_ago):
    with dcs._conn() as conn:
        conn.execute(
            "INSERT INTO dependency_check_watch (id, first_seen_at) VALUES (1, ?) "
            "ON CONFLICT(id) DO UPDATE SET first_seen_at=excluded.first_seen_at",
            ((datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat(),),
        )


def _set_checked_at(days_ago):
    with dcs._conn() as conn:
        conn.execute(
            "UPDATE dependency_check SET checked_at=? WHERE id=1",
            ((datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat(),),
        )


with dcs._conn() as conn:
    conn.execute("DELETE FROM dependency_check")
    conn.execute("DELETE FROM dependency_check_watch")
check("B4a: never received, fresh (first_seen_at just created) -> not red",
      dcs.is_red() is False)

_set_watch_first_seen(9)
check("B4b: never received, 9 days since first_seen_at -> red (the ORIGINAL "
      "silent-failure bug this fix exists for: a missing ADMIN_REFRESH_KEY "
      "secret/disabled workflow would otherwise never be noticed)",
      dcs.is_red() is True)

_set_watch_first_seen(7)
check("B4c: never received, 7 days since first_seen_at -> NOT red yet "
      "(under STALE_DAYS_THRESHOLD)",
      dcs.is_red() is False)

dcs.save_latest(True, [])
check("B4d: fresh ok -> not red", dcs.is_red() is False)

dcs.save_latest(True, [{"package": "streamlit", "current": "1.69.0", "latest": "1.70.0"}])
check("B4e: fresh outdated -> red", dcs.is_red() is True)

dcs.save_latest(False, [], error_message="timeout")
check("B4f: fresh failed -> red", dcs.is_red() is True)

dcs.save_latest(True, [])
_set_checked_at(7)
check("B4g: a CLEAN report 7 days old -> not red",
      dcs.is_red() is False)

_set_checked_at(9)
check("B4h: a CLEAN report 9 days old -> red (stale), with a reason naming "
      "the GitHub workflow/secret",
      dcs.is_red() is True and "No update check received for 9 days" in dcs.red_reason())

check("B4i: _has_red_dependency_alert() (app.py) is a thin wrapper around "
      "dependency_check_store.is_red() - same single source of truth",
      app._has_red_dependency_alert() == dcs.is_red())

import owner_alerts_store as _b4_owner_alerts_store  # noqa: E402

# TASK 134 (Director-directed, owner-approved, 31 Dec 2026) wired
# check_and_alert_job_health() into the real scheduler loop - which
# `import app` above already started as a background thread (pre-
# existing side effect, same as every other scheduler job this test
# file already tolerates). On a fresh, empty admin_metrics_store it
# can race in a real owner_alerts_store row before this PART ever
# runs. B4j/B4k are testing dependency_check_store's OWN bell
# rendering in isolation (owner_alerts_store rendering has its own
# dedicated coverage in TASK 133/134's own test files), so that race
# is pinned out here rather than left to chance.
with mock.patch.object(_b4_owner_alerts_store, "recent_alerts", return_value=[]):
    _b4_markdown_calls = []
    with mock.patch.object(app.st, "markdown",
                            side_effect=lambda *a, **k: _b4_markdown_calls.append(a[0] if a else "")), \
         mock.patch.object(app.st, "popover") as _b4_popover, \
         mock.patch.object(app.st, "caption"), \
         mock.patch.object(app, "_render_dependency_updates_admin_panel") as _b4_panel:
        _b4_popover.return_value.__enter__ = mock.Mock(return_value=None)
        _b4_popover.return_value.__exit__ = mock.Mock(return_value=False)
        app._render_admin_bell()
check("B4j: a RED condition -> the FIRST markdown call is the CSS badge rule "
      "(st-key-admin_bell ::after), the popover shows the dependency-updates "
      "panel inside it",
      "st-key-admin_bell" in _b4_markdown_calls[0] and "::after" in _b4_markdown_calls[0]
      and "background: #fb7185" in _b4_markdown_calls[0]
      and _b4_popover.call_args == mock.call("🔔", key="admin_bell") and _b4_panel.called)

dcs.save_latest(True, [])
_b4_markdown_calls.clear()
with mock.patch.object(_b4_owner_alerts_store, "recent_alerts", return_value=[]), \
     mock.patch.object(_b4_owner_alerts_store, "has_unread_high_priority", return_value=False):
    with mock.patch.object(app.st, "markdown",
                            side_effect=lambda *a, **k: _b4_markdown_calls.append(a[0] if a else "")), \
         mock.patch.object(app.st, "popover") as _b4_popover2, \
         mock.patch.object(app.st, "caption") as _b4_caption2:
        _b4_popover2.return_value.__enter__ = mock.Mock(return_value=None)
        _b4_popover2.return_value.__exit__ = mock.Mock(return_value=False)
        app._render_admin_bell()
check("B4k: a CLEAN state -> the markdown call STILL happens every render "
      "(same call site, never conditionally skipped - the Director's own "
      "fix for the row-shifting bug), with no badge-dot rule (TASK 129 "
      "PART C folded its own vertical-align fix into this SAME clean-state "
      "string, so it's no longer a literal empty <style></style> - only "
      "the ::after badge-dot rule is still absent), and the popover shows "
      "the 'nothing to flag' caption",
      len(_b4_markdown_calls) == 1 and "::after" not in _b4_markdown_calls[0]
      and _b4_caption2.called)

check("B4l: the bell column is gated by ai_gate.is_owner() in "
      "_render_view_badge() (never shown to a non-owner full-view session)",
      "_bell" in inspect.getsource(app._render_view_badge)
      and inspect.getsource(app._render_view_badge).count("ai_gate.is_owner") >= 2)

print()
print("PART B5: capped phone push for red alerts - now driven by "
      "dependency_check_store.is_red()/red_reason(), same as the bell")

dcs.save_latest(True, [])
with mock.patch.object(push_send, "is_configured", return_value=True), \
     mock.patch.object(push_send, "send_to_email") as _b5_send1:
    dcs.maybe_push_alert()
check("B5a: a CLEAN result never sends a push", not _b5_send1.called)

with mock.patch.object(push_send, "is_configured", return_value=True), \
     mock.patch.object(push_send, "send_to_email") as _b5_send2, \
     mock.patch.object(ai_gate, "owner_email", return_value="owner@example.com"):
    dcs.save_latest(True, [{"package": "streamlit", "current": "1.69.0", "latest": "1.70.0"}])
    dcs.maybe_push_alert()
check("B5b: a RED result (outdated) pushes the OWNER's email specifically, "
      "and records the send",
      _b5_send2.called and _b5_send2.call_args[0][0] == "owner@example.com"
      and dcs.alerts_sent_today() == 1)

with mock.patch.object(push_send, "is_configured", return_value=True), \
     mock.patch.object(push_send, "send_to_email") as _b5_send3, \
     mock.patch.object(ai_gate, "owner_email", return_value="owner@example.com"):
    dcs.save_latest(False, [], error_message="pip index timeout")
    dcs.maybe_push_alert()
check("B5c: a RED result (the check itself FAILED) also pushes",
      _b5_send3.called and dcs.alerts_sent_today() == 2)

for _ in range(dcs.MAX_ALERTS_PER_DAY):
    dcs.record_alert_sent()
with mock.patch.object(push_send, "is_configured", return_value=True), \
     mock.patch.object(push_send, "send_to_email") as _b5_send4, \
     mock.patch.object(ai_gate, "owner_email", return_value="owner@example.com"):
    dcs.maybe_push_alert()
check("B5d: once MAX_ALERTS_PER_DAY is reached, no further push is sent today "
      "(a manual re-run/retried webhook can never spam the owner's phone)",
      not _b5_send4.called)

with mock.patch.object(push_send, "is_configured", return_value=False), \
     mock.patch.object(push_send, "send_to_email") as _b5_send5:
    dcs.maybe_push_alert()
check("B5e: push_send not configured at all -> no attempt, no crash",
      not _b5_send5.called)

dcs.save_latest(True, [])
_set_checked_at(9)
with dcs._conn() as conn:
    conn.execute("DELETE FROM dependency_check_alert_log")
with mock.patch.object(push_send, "is_configured", return_value=True), \
     mock.patch.object(push_send, "send_to_email") as _b5_send6, \
     mock.patch.object(ai_gate, "owner_email", return_value="owner@example.com"):
    dcs.maybe_push_alert()
check("B5f: a STALE report (clean when it arrived, but 9 days old - the "
      "silent-failure case the report endpoint alone can never catch, since "
      "nothing calls it when the workflow goes silent) ALSO pushes - proves "
      "the push uses the SAME is_red() the bell uses, not a narrower "
      "ok/outdated-only check",
      _b5_send6.called and "No update check received" in _b5_send6.call_args[0][2])

check("B5g: scheduler_engine.py has its own daily tick calling "
      "dependency_check_store.maybe_push_alert() - the ONLY thing that can "
      "catch total silence, since server.py's endpoint never runs again "
      "once the workflow stops reporting",
      "_run_deps_alert_check_if_due" in inspect.getsource(scheduler_engine)
      and "dependency_check_store.maybe_push_alert" in
      inspect.getsource(scheduler_engine._run_deps_alert_check_if_due))

check("B5h: server.py's report endpoint calls dependency_check_store."
      "maybe_push_alert() directly (no args) - no separate, second ok/"
      "outdated-based decision left in server.py that could silently "
      "drift from is_red()",
      "dependency_check_store.maybe_push_alert" in inspect.getsource(server.admin_deps_check_report)
      and not hasattr(server, "_maybe_send_deps_check_alert"))


print()
print("=" * 70)
print(f"TASK 121B RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
sys.exit(0 if failed == 0 else 1)
