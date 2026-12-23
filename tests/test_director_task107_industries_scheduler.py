"""
TASK 107 (Director-directed, 19 Dec 2026) - the Industries scheduler
job: _industries_trigger_due()/_run_industries_job_if_due() in
scheduler_engine.py. Confirms the job is gated by the Saturday 23:00
UTC checkpoint only (no dependency on the main nightly scan), runs at
most once per checkpoint, takes its own lock (never colliding with
another job), and a failure inside industries_job.run_nightly_job()
is caught and logged rather than crashing the scheduler tick.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task107_industries_scheduler.py
"""
import datetime
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import scheduler_engine as se
import commodities_engine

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


# A Sunday, just after the Saturday 23:00 UTC checkpoint.
_NOW = datetime.datetime(2026, 12, 20, 1, 0, tzinfo=datetime.timezone.utc)
_CHECKPOINT = commodities_engine._most_recent_saturday_2300_utc(_NOW)
_PREV_CHECKPOINT = _CHECKPOINT - datetime.timedelta(days=7)

# ======================================================================
# PART 1: _industries_trigger_due() - checkpoint-gated, once per week.
# ======================================================================
print("PART 1: _industries_trigger_due()")

check("[1a] with last week's checkpoint already recorded, just BEFORE this week's own checkpoint "
      "(which _most_recent_saturday_2300_utc() still resolves to last week's) -> not due yet",
      se._industries_trigger_due({"last_industries_checkpoint": _PREV_CHECKPOINT.isoformat()},
                                  _CHECKPOINT - datetime.timedelta(minutes=1)) is False)
check("[1b] at/after the checkpoint, never run this week -> due",
      se._industries_trigger_due({}, _NOW) is True)
check("[1c] already run for THIS checkpoint -> not due again, however late in the week",
      se._industries_trigger_due({"last_industries_checkpoint": _CHECKPOINT.isoformat()},
                                  _NOW + datetime.timedelta(days=3)) is False)
check("[1d] a NEW checkpoint (last week's already ran) -> due again",
      se._industries_trigger_due({"last_industries_checkpoint": _PREV_CHECKPOINT.isoformat()}, _NOW) is True)


# ======================================================================
# PART 2: _run_industries_job_if_due() - lock, isolation, state update.
# ======================================================================
print("PART 2: _run_industries_job_if_due()")

with mock.patch.object(se, "_load_state", return_value={}), \
     mock.patch.object(se, "_save_state") as _save, \
     mock.patch.object(se, "_acquire_job_lock", return_value=True) as _acquire, \
     mock.patch.object(se, "_release_job_lock") as _release, \
     mock.patch("industries_job.run_nightly_job", return_value={"labels": {}, "fund_cross_check": {}}) as _run:
    logs = []
    se._run_industries_job_if_due({}, _NOW, logs.append)
check("[2a] when due, the job takes its OWN lock, named 'industries'",
      _acquire.call_args[0][0] == "industries")
check("[2b] industries_job.run_nightly_job() is actually called", _run.called)
check("[2c] the lock is released afterward", _release.called and _release.call_args[0][0] == "industries")
check("[2d] last_industries_checkpoint is persisted via _save_state()", _save.called)

with mock.patch.object(se, "_acquire_job_lock", return_value=True), \
     mock.patch.object(se, "_release_job_lock") as _release2, \
     mock.patch.object(se, "_load_state", return_value={}), \
     mock.patch.object(se, "_save_state"), \
     mock.patch("industries_job.run_nightly_job", side_effect=RuntimeError("boom")):
    error_logs = []
    se._run_industries_job_if_due({}, _NOW, print, log_error=error_logs.append)
check("[2e] an exception inside the job is caught and logged, never raised",
      any("Industries job failed" in m for m in error_logs))
check("[2f] the lock is still released even after a failure", _release2.called)

with mock.patch.object(se, "_acquire_job_lock", return_value=False), \
     mock.patch("industries_job.run_nightly_job") as _run_not_called:
    logs2 = []
    se._run_industries_job_if_due({}, _NOW, logs2.append)
check("[2g] when another process already holds the lock, the job is skipped, never run",
      not _run_not_called.called and any("lock" in m.lower() for m in logs2))

with mock.patch.object(se, "_acquire_job_lock") as _acquire_not_due:
    se._run_industries_job_if_due({"last_industries_checkpoint": _CHECKPOINT.isoformat()}, _NOW, print)
check("[2h] not due at all (already ran this checkpoint) -> never even tries to take the lock",
      not _acquire_not_due.called)


# ======================================================================
# PART 3: _industries_ai_trigger_due()/_run_industries_ai_job_if_due()
# - the AI pipeline's own DAILY tick (never the weekly checkpoint).
# ======================================================================
print("PART 3: _industries_ai_trigger_due()/_run_industries_ai_job_if_due()")

_AI_NOW = datetime.datetime(2026, 12, 18, 2, 35, tzinfo=datetime.timezone.utc)

check("[3a] before today's own 02:30 UTC gate -> not due",
      se._industries_ai_trigger_due({}, _AI_NOW.replace(hour=2, minute=29)) is False)
check("[3b] at/after today's own 02:30 UTC gate, never run today -> due",
      se._industries_ai_trigger_due({}, _AI_NOW) is True)
check("[3c] already run today -> not due again, however late in the day",
      se._industries_ai_trigger_due({"last_industries_ai_date": "2026-12-18"},
                                     _AI_NOW.replace(hour=23)) is False)
check("[3d] a NEW calendar day, even if yesterday ran -> due again",
      se._industries_ai_trigger_due({"last_industries_ai_date": "2026-12-17"}, _AI_NOW) is True)

with mock.patch.object(se, "_load_state", return_value={}), \
     mock.patch.object(se, "_save_state") as _ai_save, \
     mock.patch.object(se, "_acquire_job_lock", return_value=True) as _ai_acquire, \
     mock.patch.object(se, "_release_job_lock") as _ai_release, \
     mock.patch("industries_ai_engine.run_nightly_ai_job",
                 return_value={"poll_result": None, "submitted_batch_id": None}) as _ai_run:
    ai_logs = []
    se._run_industries_ai_job_if_due({}, _AI_NOW, ai_logs.append)
check("[3e] when due, the AI job takes its OWN lock, named 'industries_ai'",
      _ai_acquire.call_args[0][0] == "industries_ai")
check("[3f] industries_ai_engine.run_nightly_ai_job() is actually called", _ai_run.called)
check("[3g] the lock is released afterward",
      _ai_release.called and _ai_release.call_args[0][0] == "industries_ai")
check("[3h] last_industries_ai_date is persisted via _save_state()", _ai_save.called)

with mock.patch.object(se, "_acquire_job_lock", return_value=True), \
     mock.patch.object(se, "_release_job_lock") as _ai_release2, \
     mock.patch.object(se, "_load_state", return_value={}), \
     mock.patch.object(se, "_save_state"), \
     mock.patch("industries_ai_engine.run_nightly_ai_job", side_effect=RuntimeError("boom")):
    ai_error_logs = []
    se._run_industries_ai_job_if_due({}, _AI_NOW, print, log_error=ai_error_logs.append)
check("[3i] an exception inside the AI job is caught and logged, never raised",
      any("Industries AI job failed" in m for m in ai_error_logs))
check("[3j] the lock is still released even after a failure", _ai_release2.called)


print(f"\nTASK 107 industries_scheduler RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 107 industries_scheduler FIXTURES PASSED")
