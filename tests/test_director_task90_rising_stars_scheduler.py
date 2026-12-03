"""
TASK 90 (Director-directed, owner-approved 3 Dec 2026) - "Top 20
Rising Stars" job scheduling: 00:30 UTC, only after that night's Top
200 selection has finished.

Covers:
  - _run_top100_job_if_due() sets state["rising_stars_pending_for"]
    to the same scan_day the moment Top 200 succeeds (never on a
    failed run).
  - _rising_stars_trigger_due(): fires at/after scan_day+1's own
    00:30 UTC gate, never on scan_day's own 00:30 (too early), never
    when already done, never with nothing pending.
  - _run_rising_stars_job_if_due(): acquires its own lock, calls
    nightly_scan.run_rising_stars_job(), persists last_rising_stars_
    date ONLY on success, retries (within the daily cap) on failure,
    never touches NIGHTLY_UNIVERSES or any other job's own state keys.

Run: python3 tests/test_director_task90_rising_stars_scheduler.py
"""
import os
import sys
import tempfile
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task90_scheduler_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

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


import nightly_scan
import scheduler_engine as se

if os.path.exists(se.STATE_PATH):
    os.remove(se.STATE_PATH)


# ======================================================================
# PART 1: _run_top100_job_if_due() sets rising_stars_pending_for the
# moment Top 200 succeeds, never on a failed run.
# ======================================================================
se._save_state({
    "top100_pending_for": "2026-12-01", "top100_pending_finished_at": "23:05",
})
cfg = se._cfg()
with mock.patch.object(se, "_run_top100", return_value=None):
    se._run_top100_job_if_due(se._load_state(), datetime(2026, 12, 1, 23, 5, tzinfo=timezone.utc), cfg, print)
_state_after_success = se._load_state()
check("[1a] a successful Top 200 run sets rising_stars_pending_for to that scan_day",
      _state_after_success.get("rising_stars_pending_for") == "2026-12-01")
check("[1b] last_top100_date is also set (unchanged pre-existing behaviour)",
      _state_after_success.get("last_top100_date") == "2026-12-01")

se._save_state({
    "top100_pending_for": "2026-12-02", "top100_pending_finished_at": "23:05",
    "rising_stars_pending_for": "2026-12-01", "last_rising_stars_date": "2026-12-01",
})
with mock.patch.object(se, "_run_top100", side_effect=RuntimeError("boom")):
    se._run_top100_job_if_due(se._load_state(), datetime(2026, 12, 2, 23, 5, tzinfo=timezone.utc), cfg, print,
                               log_error=lambda *a, **k: None)
_state_after_failure = se._load_state()
check("[1c] a FAILED Top 200 run never advances rising_stars_pending_for "
      "(stays at the last real success)",
      _state_after_failure.get("rising_stars_pending_for") == "2026-12-01")


# ======================================================================
# PART 2: _rising_stars_trigger_due() - the 00:30 UTC gate, the day
# AFTER scan_day (never scan_day's own 00:30).
# ======================================================================
_pending_state = {"rising_stars_pending_for": "2026-12-02", "last_rising_stars_date": None}
check("[2a] before the gate (00:29 UTC the day after) -> not due",
      not se._rising_stars_trigger_due(_pending_state, datetime(2026, 12, 3, 0, 29, tzinfo=timezone.utc)))
check("[2b] at the gate (00:30 UTC the day after) -> due",
      se._rising_stars_trigger_due(_pending_state, datetime(2026, 12, 3, 0, 30, tzinfo=timezone.utc)))
check("[2c] well after the gate (06:00 UTC the day after) -> still due",
      se._rising_stars_trigger_due(_pending_state, datetime(2026, 12, 3, 6, 0, tzinfo=timezone.utc)))
check("[2d] scan_day's OWN 00:30 (same day, too early - before Top 200 even runs) -> NOT due",
      not se._rising_stars_trigger_due(_pending_state, datetime(2026, 12, 2, 0, 30, tzinfo=timezone.utc)))
_done_state = dict(_pending_state, last_rising_stars_date="2026-12-02")
check("[2e] already done for this scan_day -> not due again",
      not se._rising_stars_trigger_due(_done_state, datetime(2026, 12, 3, 6, 0, tzinfo=timezone.utc)))
check("[2f] nothing pending at all -> not due",
      not se._rising_stars_trigger_due({}, datetime(2026, 12, 3, 6, 0, tzinfo=timezone.utc)))
check("[2g] respects a custom hour/minute gate (e.g. hour=1, minute=0)",
      se._rising_stars_trigger_due(_pending_state, datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc), hour=1, minute=0)
      and not se._rising_stars_trigger_due(_pending_state, datetime(2026, 12, 3, 0, 59, tzinfo=timezone.utc), hour=1, minute=0))


# ======================================================================
# PART 3: _run_rising_stars_job_if_due() - lock, attempts cap, only
# persists last_rising_stars_date on success.
# ======================================================================
se._save_state({"rising_stars_pending_for": "2026-12-02"})
_calls = []
with mock.patch.object(nightly_scan, "run_rising_stars_job", side_effect=lambda log=print: _calls.append(1)):
    se._run_rising_stars_job_if_due(
        se._load_state(), datetime(2026, 12, 3, 0, 30, tzinfo=timezone.utc), cfg, print)
check("[3a] due -> nightly_scan.run_rising_stars_job() is called exactly once", len(_calls) == 1)
_state3 = se._load_state()
check("[3b] success -> last_rising_stars_date is set to the scan_day",
      _state3.get("last_rising_stars_date") == "2026-12-02")
check("[3c] its own attempts counter is tracked under 'rising_stars_attempts', "
      "separate from top100_attempts/backup_attempts",
      _state3.get("rising_stars_attempts", {}).get("2026-12-02") == 1)

# A second tick, already done -> no second call.
_calls.clear()
with mock.patch.object(nightly_scan, "run_rising_stars_job", side_effect=lambda log=print: _calls.append(1)):
    se._run_rising_stars_job_if_due(
        se._load_state(), datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc), cfg, print)
check("[3d] already done for this scan_day -> never called again", not _calls)

# A failing run - retried next tick, within the cap.
se._save_state({"rising_stars_pending_for": "2026-12-03"})
_fail_calls = []
with mock.patch.object(nightly_scan, "run_rising_stars_job",
                        side_effect=lambda log=print: (_fail_calls.append(1), (_ for _ in ()).throw(RuntimeError("boom")))[1]):
    se._run_rising_stars_job_if_due(
        se._load_state(), datetime(2026, 12, 4, 0, 30, tzinfo=timezone.utc), cfg, print,
        log_error=lambda *a, **k: None)
_state_fail = se._load_state()
check("[3e] a failed run never persists last_rising_stars_date (stays retryable)",
      _state_fail.get("last_rising_stars_date") != "2026-12-03")
check("[3f] the attempt was still counted (1/cap)",
      _state_fail.get("rising_stars_attempts", {}).get("2026-12-03") == 1)
with mock.patch.object(nightly_scan, "run_rising_stars_job",
                        side_effect=lambda log=print: (_fail_calls.append(1), (_ for _ in ()).throw(RuntimeError("boom")))[1]):
    se._run_rising_stars_job_if_due(
        se._load_state(), datetime(2026, 12, 4, 1, 0, tzinfo=timezone.utc), cfg, print,
        log_error=lambda *a, **k: None)
check("[3g] retried a 2nd time (within the 2-attempt cap)", len(_fail_calls) == 2)
with mock.patch.object(nightly_scan, "run_rising_stars_job",
                        side_effect=lambda log=print: _fail_calls.append(1)):
    se._run_rising_stars_job_if_due(
        se._load_state(), datetime(2026, 12, 4, 2, 0, tzinfo=timezone.utc), cfg, print,
        log_error=lambda *a, **k: None)
check("[3h] a 3rd attempt is skipped - already attempted 2/2 times today",
      len(_fail_calls) == 2)


# ======================================================================
# PART 4: NIGHTLY_UNIVERSES/its own cadence config is never touched
# by any of this task's new code.
# ======================================================================
import inspect

_src = inspect.getsource(se._rising_stars_trigger_due) + inspect.getsource(se._run_rising_stars_job_if_due)
check("[4a] neither new scheduler function references NIGHTLY_UNIVERSES or "
      "nightly_universe_cadence() - this task never touches scan cadence config",
      "NIGHTLY_UNIVERSES" not in _src and "nightly_universe_cadence" not in _src)
check("[4b] rising_stars_hour/minute config keys exist and default to 0/30",
      cfg["rising_stars_hour"] == 0 and cfg["rising_stars_minute"] == 30)


print(f"\nTASK 90 SCHEDULER RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 90 SCHEDULER FIXTURES PASSED")
