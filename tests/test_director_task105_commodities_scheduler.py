"""
TASK 105 (Director-directed, 18 Dec 2026) - the Commodities scheduler
job: _commodities_trigger_due()/_run_commodities_job_if_due() in
scheduler_engine.py. Confirms the job is gated by wall-clock time
only (no dependency on the main nightly scan), runs at most once a
day, takes its own lock (never colliding with another job), and a
failure inside commodities_engine.run_nightly_job() is caught and
logged rather than crashing the scheduler tick.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task105_commodities_scheduler.py
"""
import datetime
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import scheduler_engine as se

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


_NOW = datetime.datetime(2026, 12, 18, 2, 5, tzinfo=datetime.timezone.utc)

# ======================================================================
# PART 1: _commodities_trigger_due() - wall-clock only, once a day.
# ======================================================================
print("PART 1: _commodities_trigger_due()")

check("[1a] before today's own 02:00 UTC gate -> not due",
      se._commodities_trigger_due({}, _NOW.replace(hour=1, minute=59)) is False)
check("[1b] at/after today's own 02:00 UTC gate, never run today -> due",
      se._commodities_trigger_due({}, _NOW) is True)
check("[1c] already run today -> not due again, however late in the day",
      se._commodities_trigger_due({"last_commodities_date": "2026-12-18"},
                                   _NOW.replace(hour=23)) is False)
check("[1d] a NEW calendar day, even if yesterday ran -> due again",
      se._commodities_trigger_due({"last_commodities_date": "2026-12-17"}, _NOW) is True)


# ======================================================================
# PART 2: _run_commodities_job_if_due() - lock, isolation, state update.
# ======================================================================
print("PART 2: _run_commodities_job_if_due()")

with mock.patch.object(se, "_load_state", return_value={}), \
     mock.patch.object(se, "_save_state") as _save, \
     mock.patch.object(se, "_acquire_job_lock", return_value=True) as _acquire, \
     mock.patch.object(se, "_release_job_lock") as _release, \
     mock.patch("commodities_engine.run_nightly_job", return_value={"prices": {}, "refreshes": {}}) as _run:
    logs = []
    se._run_commodities_job_if_due({}, _NOW, logs.append)
check("[2a] when due, the job takes its OWN lock, named 'commodities'",
      _acquire.call_args[0][0] == "commodities")
check("[2b] commodities_engine.run_nightly_job() is actually called", _run.called)
check("[2c] the lock is released afterward", _release.called and _release.call_args[0][0] == "commodities")
check("[2d] last_commodities_date is persisted via _save_state()", _save.called)

with mock.patch.object(se, "_acquire_job_lock", return_value=True), \
     mock.patch.object(se, "_release_job_lock") as _release2, \
     mock.patch.object(se, "_load_state", return_value={}), \
     mock.patch.object(se, "_save_state"), \
     mock.patch("commodities_engine.run_nightly_job", side_effect=RuntimeError("boom")):
    error_logs = []
    se._run_commodities_job_if_due({}, _NOW, print, log_error=error_logs.append)
check("[2e] an exception inside the job is caught and logged, never raised",
      any("Commodities job failed" in m for m in error_logs))
check("[2f] the lock is still released even after a failure", _release2.called)

with mock.patch.object(se, "_acquire_job_lock", return_value=False) as _acquire_fail, \
     mock.patch("commodities_engine.run_nightly_job") as _run_not_called:
    logs2 = []
    se._run_commodities_job_if_due({"last_commodities_date": "2026-12-01"}, _NOW, logs2.append)
check("[2g] when another process already holds the lock, the job is skipped, never run",
      not _run_not_called.called and any("lock" in m.lower() for m in logs2))

with mock.patch.object(se, "_acquire_job_lock") as _acquire_not_due:
    se._run_commodities_job_if_due({"last_commodities_date": "2026-12-18"}, _NOW, print)
check("[2h] not due at all (already ran today) -> never even tries to take the lock",
      not _acquire_not_due.called)


print(f"\nTASK 105 commodities_scheduler RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 105 commodities_scheduler FIXTURES PASSED")
