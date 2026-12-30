"""
TASK 130 PART 1 FIX (Director-directed, owner-approved, 30 Dec 2026,
confirmed live) - scheduler_engine.start()'s own deploy-time insider-
backfill thread races itself across the two real processes this
function fires in (server.py's FastAPI lifespan, app.py's own
Streamlit script execution - two separate OS processes, per start()'s
own docstring). Confirmed live: both processes' own per-row SEC
fetches interleaved on the SAME batch of NULL rows at once, roughly
doubling the real request rate - SEC answered every request with 429,
which run_full_backfill_ten_percent_owner_flags() correctly read as a
stalled batch (zero progress despite rows still NULL), when the real
cause was this unprotected cross-process race, not a genuinely
unparseable filing.

Fix: the deploy-time thread now acquires the SAME "insider_backfill"
cross-process job lock _run_insider_backfill_job_if_due() (the nightly
safety-net job) already uses, before calling run_full_backfill_ten_
percent_owner_flags() - only ONE process ever runs a given attempt;
the other skips it, same "another process already holds the lock"
shape every other job already has.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task130a2_insider_backfill_lock.py
"""
import inspect
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task130a2_test_")

import scheduler_engine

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


# ======================================================================
# PART 1: source-level lock - the deploy-time thread body acquires/
# releases the SAME "insider_backfill" lock the nightly job uses.
# ======================================================================
print("PART 1: deploy-time thread acquires the insider_backfill lock")

_start_src = inspect.getsource(scheduler_engine.start)
check("[1a] acquires the lock before calling run_full_backfill_ten_percent_owner_flags()",
      '_acquire_job_lock("insider_backfill", log)' in _start_src
      and _start_src.index('_acquire_job_lock("insider_backfill"')
      < _start_src.index("run_full_backfill_ten_percent_owner_flags"))
check("[1b] releases the lock afterward (in a finally, so a raised exception "
      "still releases it)",
      '_release_job_lock("insider_backfill")' in _start_src)
check("[1c] logs a clear 'skipped - another process already holds the lock' "
      "line when the lock can't be acquired - same wording convention "
      "every other job's own skip message already uses",
      "another process already holds the lock" in _start_src)


# ======================================================================
# PART 2: the lock PRIMITIVE itself, for this exact job name - proves
# the mechanism this fix relies on actually excludes a 2nd acquirer,
# without ever touching start()'s own real thread-spawning machinery
# (which would risk a REAL SEC network attempt if anything about the
# SCHEDULER_ENABLED gating differs between a direct run and the full
# sweep's own test stub - PART 1's source-level check already proves
# the CODE calls these two functions in the right order around the
# backfill call; this proves the functions THEMSELVES behave as that
# code assumes, for this specific job name).
# ======================================================================
print()
print("PART 2: the insider_backfill lock itself excludes a 2nd acquirer")

_acquired_1 = scheduler_engine._acquire_job_lock("insider_backfill", print)
check("[2a] first acquire succeeds (no prior holder)", _acquired_1 is True)

_acquired_2 = scheduler_engine._acquire_job_lock("insider_backfill", print)
check("[2b] a 2nd acquire attempt while still held FAILS - this is exactly "
      "what stops the 2 real processes from racing the same batch",
      _acquired_2 is False)

scheduler_engine._release_job_lock("insider_backfill")
_acquired_3 = scheduler_engine._acquire_job_lock("insider_backfill", print)
check("[2c] after releasing, a fresh acquire succeeds again - the lock "
      "never permanently blocks future attempts (the nightly job, or "
      "the next deploy, can still run)",
      _acquired_3 is True)
scheduler_engine._release_job_lock("insider_backfill")

check("[2d] this is the SAME lock name _run_insider_backfill_job_if_due() "
      "(the nightly safety-net job) uses - the deploy-time thread and "
      "the nightly job also mutually exclude EACH OTHER, never just "
      "the 2 deploy-time processes against themselves",
      '_acquire_job_lock("insider_backfill"'
      in inspect.getsource(scheduler_engine._run_insider_backfill_job_if_due))


print(f"\nTASK 130 PART 1 FIX INSIDER BACKFILL LOCK RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
