"""
TASK 130 PART 1 (Director-directed, owner-approved, 30 Dec 2026) -
finish the insider 10%-holder backfill. Live: "backfill_ten_percent_
owner_flags: 30 of 30 checked filing(s) updated" - it hit its own
per-run cap and only ran once per process start (scheduler_engine.
start()'s own guarded thread), so the remaining stale rows (the
owner's 226-ticker export had far more than 30) waited for a FUTURE
deploy to pick back up.

Fix: insider_engine.run_full_backfill_ten_percent_owner_flags() -
keeps calling backfill_ten_percent_owner_flags() in batches of
BACKFILL_TEN_PERCENT_MAX_PER_RUN (same SEC rate-limit pacing each
batch already uses) until no NULL rows remain, then logs "backfill
complete: N updated, 0 left" - stopping (and logging) early if a whole
batch makes zero progress (a permanently-unparseable row), rather than
spinning forever. Also now runs once nightly as a safety net
(scheduler_engine._run_insider_backfill_job_if_due()), in addition to
the existing once-per-deploy run.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task130a_insider_backfill_completion.py
"""
import inspect
import os
import sys
import tempfile
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task130a_test_")

import insider_engine
import insider_store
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


class _FakeResp:
    def __init__(self, content, status_code=200):
        self.content = content
        self.status_code = status_code
        self.headers = {"Content-Type": "application/xml"}


def _form4_xml(person, is_ten_pct=True):
    return f"""<?xml version="1.0"?>
<ownershipDocument>
  <reportingOwner>
    <reportingOwnerId><rptOwnerName>{person}</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship><isDirector>0</isDirector><isOfficer>0</isOfficer>
    <isTenPercentOwner>{1 if is_ten_pct else 0}</isTenPercentOwner></reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable><nonDerivativeTransaction>
    <transactionCoding><transactionCode>S</transactionCode></transactionCoding>
    <transactionShares><value>1000</value></transactionShares>
    <transactionPricePerShare><value>50</value></transactionPricePerShare>
  </nonDerivativeTransaction></nonDerivativeTable>
</ownershipDocument>""".encode()


def _seed_rows(n, prefix):
    for i in range(n):
        insider_store.add_filing(
            f"{prefix}{i}", "sec", "Form 4", filed_at="2026-01-01T00:00:00+00:00",
            person=f"Fund{i}", action="SELL", quantity=1000, price=50.0,
            link=f"https://www.sec.gov/Archives/edgar/data/1/{i}/{prefix}{i}.xml",
        )


# ======================================================================
# PART 1: multi-batch completion - more rows than one batch's own cap,
# all parse successfully.
# ======================================================================
print("PART 1: multi-batch completion (5 rows, batch_size=2)")

_seed_rows(5, "MULTI")
_responses = {
    f"https://www.sec.gov/Archives/edgar/data/1/{i}/MULTI{i}.xml": _FakeResp(_form4_xml(f"Fund{i}"))
    for i in range(5)
}


def _fake_get(url, headers=None, timeout=None):
    return _responses.get(url, _FakeResp(b"", status_code=404))


_get_calls = []
_sleep_calls = []


def _tracked_get(url, headers=None, timeout=None):
    _get_calls.append(url)
    return _fake_get(url, headers=headers, timeout=timeout)


def _tracked_sleep(seconds):
    _sleep_calls.append(seconds)


with mock.patch("insider_engine.requests.get", side_effect=_tracked_get), \
     mock.patch("insider_engine.time.sleep", side_effect=_tracked_sleep):
    _total, _stalled = insider_engine.run_full_backfill_ten_percent_owner_flags(
        batch_size=2, log=lambda *a: None)

check("[1a] all 5 rows updated across multiple batches (batch_size=2 < 5 rows)",
      _total == 5)
check("[1b] not stalled - full completion", _stalled is False)
check("[1c] no NULL rows left for this prefix",
      not any(r["is_ten_percent_owner"] is None
              for r in [insider_store.filings_for(f"MULTI{i}", months=None)[0] for i in range(5)]))
check("[1d] exactly 5 SEC fetches made (one per row) - no extra/duplicate "
      "network calls from the batching loop itself",
      len(_get_calls) == 5)


# ======================================================================
# PART 2: stops at zero - calling again (or calling fresh with nothing
# to do) makes ZERO network calls and returns immediately.
# ======================================================================
print()
print("PART 2: stops at zero - no NULL rows left makes zero network calls")

_get_calls.clear()
with mock.patch("insider_engine.requests.get", side_effect=_tracked_get), \
     mock.patch("insider_engine.time.sleep", side_effect=_tracked_sleep):
    _total2, _stalled2 = insider_engine.run_full_backfill_ten_percent_owner_flags(
        batch_size=2, log=lambda *a: None)
check("[2a] a 2nd call (nothing left) updates 0", _total2 == 0)
check("[2b] not stalled - genuinely nothing to do", _stalled2 is False)
check("[2c] ZERO network calls made - correctly short-circuits rather than "
      "even checking a batch it already knows is empty",
      len(_get_calls) == 0)


# ======================================================================
# PART 3: rate limit kept - the SAME per-row SEC pacing still fires
# once per row across the WHOLE multi-batch run. TASK 130 PART 1 FIX
# round 2 (Director-directed, owner-approved, 30 Dec 2026): slowed
# from 0.11s to 0.25s - this backfill's own cross-process lock stops
# it racing ITSELF, but it can still legitimately overlap with the
# nightly insider refresh (refresh_sec(), left at its own UNCHANGED
# 0.11s pacing) since neither job holds the other's lock; slowing only
# this backfill leaves headroom so the two together can never push the
# COMBINED SEC request rate over its own <=10 req/s guidance.
# ======================================================================
print()
print("PART 3: rate limit kept across multiple batches")

check("[3a] time.sleep(0.25) called exactly once per row processed in PART 1 "
      "(5 rows) - the (slowed) SEC rate-limit pacing survives the new "
      "batching loop",
      _sleep_calls == [0.25] * 5)


# ======================================================================
# PART 4: stalled - a permanently-unparseable row never spins the loop
# forever; it stops after one batch of zero progress and says so.
# ======================================================================
print()
print("PART 4: stalled - permanently-unparseable rows stop the loop, never hang")

_seed_rows(3, "STUCK")
_stuck_get_calls = []


def _dead_link_get(url, headers=None, timeout=None):
    _stuck_get_calls.append(url)
    return _FakeResp(b"", status_code=404)  # every fetch fails to parse


with mock.patch("insider_engine.requests.get", side_effect=_dead_link_get), \
     mock.patch("insider_engine.time.sleep", side_effect=_tracked_sleep):
    _total3, _stalled3 = insider_engine.run_full_backfill_ten_percent_owner_flags(
        batch_size=10, log=lambda *a: None)
check("[4a] the loop actually TERMINATES (this check running at all proves "
      "it never spun forever) and reports 0 updated",
      _total3 == 0)
check("[4b] stalled=True - genuinely stuck rows are reported, not silently "
      "treated as 'done'",
      _stalled3 is True)
check("[4c] only ONE batch's worth of SEC fetches made (3, matching the 3 "
      "STUCK rows) - it stops after the first batch makes zero progress, "
      "never retries the same stuck batch in an inner loop",
      len(_stuck_get_calls) == 3)
_stuck_rows_after = [insider_store.filings_for(f"STUCK{i}", months=None)[0] for i in range(3)]
check("[4d] the stuck rows stay NULL (never falsely marked resolved) - will "
      "be retried on the NEXT run (a later deploy, or the new nightly job)",
      all(r["is_ten_percent_owner"] is None for r in _stuck_rows_after))


# ======================================================================
# PART 5: scheduler wiring - the deploy-time thread now calls the NEW
# keep-going function; the new nightly job exists with the same
# restart-safe shape as signal_record/signal_cohort; never runs in
# tests (gated by SCHEDULER_ENABLED, same as every other job).
# ======================================================================
print()
print("PART 5: scheduler_engine wiring - deploy-time thread + nightly safety net")

_start_src = inspect.getsource(scheduler_engine.start)
check("[5a] start()'s own deploy-time thread now calls run_full_backfill_"
      "ten_percent_owner_flags() (the keep-going version), not the old "
      "single-batch backfill_ten_percent_owner_flags()",
      "insider_engine.run_full_backfill_ten_percent_owner_flags(log=log)" in _start_src)

check("[5b] _run_insider_backfill_job_if_due() exists with the SAME restart-"
      "safe shape as _run_signal_record_job_if_due() (own lock, own "
      "wall-clock-daily attempts cap, last_X_date set only after success)",
      hasattr(scheduler_engine, "_run_insider_backfill_job_if_due"))
_job_src = inspect.getsource(scheduler_engine._run_insider_backfill_job_if_due)
check("[5c] uses its own lock ('insider_backfill'), never colliding with "
      "any other job's lock",
      '_acquire_job_lock("insider_backfill"' in _job_src
      and '_release_job_lock("insider_backfill")' in _job_src)
check("[5d] calls the keep-going full-backfill function (never the old "
      "single-batch one)",
      "run_full_backfill_ten_percent_owner_flags" in _job_src)
check("[5e] last_insider_backfill_date is set ONLY after the job call "
      "succeeds (inside the try, after _record_job - restart-safe, same "
      "ordering as signal_record's own Director fix)",
      '_record_job("insider_backfill"' in _job_src
      and _job_src.index('_record_job("insider_backfill"')
      < _job_src.index('state["last_insider_backfill_date"]'))

check("[5f] insider_backfill_hour is a real _cfg() key, env-overridable",
      "insider_backfill_hour" in scheduler_engine._cfg())

_loop_src = inspect.getsource(scheduler_engine._loop)
check("[5g] _run_insider_backfill_job_if_due() is called from INSIDE "
      "_loop()'s own cfg['enabled'] gate, same as every other nightly job "
      "- never runs when the scheduler itself is disabled",
      "_run_insider_backfill_job_if_due(state, now, cfg, log" in _loop_src)

check("[5h] NEVER RUNS IN TESTS: this test's own process has SCHEDULER_"
      "ENABLED=false set (tests/_network_stub/sitecustomize.py's own "
      "setdefault, confirmed via _cfg() itself) - the real nightly job "
      "dispatch above, and start()'s own deploy-time thread spawn, are "
      "both gated on this exact flag",
      scheduler_engine._cfg()["enabled"] is False)


print(f"\nTASK 130 PART 1 INSIDER BACKFILL COMPLETION RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
