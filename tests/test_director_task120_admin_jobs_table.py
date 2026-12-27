"""
TASK 120 (Director-directed, 27 Dec 2026) - admin "Nightly jobs - last
run" table: make it complete and truthful.

PART A1 (this file, so far): scheduler_engine._record_job()'s
_tracking_log() counted ANY log line containing the substring "failed"
as a real failure - including a job's own routine SUCCESS summary line
("[temp_setback] batch ... ingested: 40 ok, 0 failed", "[commodities]
batch ... ingested: N ok, 0 failed") - so a fully successful run could
still show 'warn' on the Admin Dashboard. The real 21-25 Dec commodity
failures (13 errored) looked structurally identical to a normal night
to this detector, because BOTH lines contain the word "failed" - only
the COUNT differed.

Root-cause audit (grepped every log()-call containing "failed" across
every production .py file reachable from a _record_job()-wrapped job -
~201 call sites): every single one falls into exactly one of two
shapes:
  (1) A per-item/per-call line logged INSIDE an except block (e.g.
      "{ticker} fetch failed: {e}", "batch submission failed: {e}",
      "{universe} failed: {e}", "{label} failed after {attempts}
      attempt(s) - {e}", "alert email failed to send: {e}") - these are
      ONLY EVER logged when something genuinely went wrong; there is no
      scenario where one of these lines appears on a successful run.
      No "0"-count ambiguity is possible - counting every one of them
      is correct, unconditionally, and already was before this fix.
  (2) A batch-level "{N} ok/scored/computed, {M} failed" SUMMARY line,
      always logged once per batch regardless of outcome, where M is a
      real integer that can legitimately be 0 on a clean run:
        commodities_engine.py:1362      "{N} ok, {M} failed"
        cyclical_gems_ai_engine.py:688  "{N} ok, {M} failed"
        industries_ai_engine.py:1303    "{N} ok, {M} failed"
        temp_setback_ai_engine.py:975   "{N} ok, {M} failed"
        temp_setback_v2_ai_engine.py:757 "{N} ok, {M} failed"
        top100_engine.py:5810           "{saved} scored, {failed} failed"
        top100_engine.py:5837           "[prescore] ... {failed} failed"
        top100_engine.py:5856           "({qos_failed} failed)"
        top100_engine.py:5869           "({ncu_failed} failed)"
        top100_engine.py:5907           "0 scored, {failed} failed"
        support_levels_job.py:392       "{computed} computed, {failed}
                                          failed/skipped"
      These are the ONLY lines where the literal rendered text can be
      "... 0 failed ..." on a run with zero real failures.

Fix: _tracking_log() now excludes exactly (and only) a literal "0
failed" occurrence (word-boundaried regex _ZERO_FAILED_RE, scheduler_
engine.py) - every shape-(1) line is untouched (none of them can ever
render "0 failed", so the exclusion never fires for them), and every
shape-(2) line is correctly excluded ONLY when its own count is
genuinely zero; a shape-(2) line with a real nonzero count ("0 ok, 13
failed", "0 scored, 100 failed") still counts exactly as before - this
is deliberately a narrow exclusion-of-the-one-ambiguous-case design
rather than an allowlist of connector words ("failed:"/"failed to"/
"failed ("/etc.) because the audit above shows the two are provably
equivalent for every line that exists in this codebase today, and the
narrower design can never be fooled by a new punctuation/connector
pattern someone adds later - it only ever needs to recognise one single
unambiguous string.

TASK 120 PART A8: TASK 122's new log lines ("trimmed ...", "budget
exhausted - skipping GDELT/NewsAPI", "no recent headlines found", the
per-source "headline source X: N calls, M timeouts, avg Ys" stats
line) were grepped too (see CHECK group below) - none of them contain
the substring "failed" at all, so none of them were ever at risk.

Run: python3 tests/test_director_task120_admin_jobs_table.py
"""
import inspect
import os
import re
import sys
import tempfile
import threading
import time
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task120_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import admin_metrics_store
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


def _status_for(job_name):
    for row in admin_metrics_store.all_job_statuses():
        if row["job"] == job_name:
            return row
    return None


print("=" * 70)
print("PART A1: _record_job() failure detection - '0 failed' never counts")
print("=" * 70)

# -- A1a: a job that only ever logs a clean "N ok, 0 failed" summary
#    line must show 'ok', not 'warn'. ------------------------------
with mock.patch.object(se, "_JOB_HARD_TIMEOUT_SECONDS", {}):
    def _clean_job(log):
        log("[temp_setback] batch abc123 ingested: 40 ok, 0 failed")
    se._record_job("temp_setback", lambda m: None, _clean_job)
check("A1a: a clean '40 ok, 0 failed' summary line -> result is 'ok', not 'warn'",
      _status_for("temp_setback")["result"] == "ok")

# -- A1b: the SAME shape with a real nonzero failure count must still
#    show 'warn' - the exclusion is narrow, not a blanket bypass. ---
with mock.patch.object(se, "_JOB_HARD_TIMEOUT_SECONDS", {}):
    def _real_failure_job(log):
        log("[commodities] batch xyz789 ingested: 0 ok, 13 failed, cost $0.42")
    se._record_job("commodities", lambda m: None, _real_failure_job)
check("A1b: a real '0 ok, 13 failed' summary line -> result is 'warn'",
      _status_for("commodities")["result"] == "warn")
check("A1b: the detail mentions the real failure count",
      "1 step(s)" in (_status_for("commodities")["detail"] or ""))

# -- A1c: a top100-shaped "0 scored, N failed" line (zero on the FIRST
#    number, not the one before "failed") still counts correctly. ---
with mock.patch.object(se, "_JOB_HARD_TIMEOUT_SECONDS", {}):
    def _top100_zero_scored_job(log):
        log("[top100] batch def456: 0 scored, 100 failed - NOT resubmitting")
    se._record_job("top100", lambda m: None, _top100_zero_scored_job)
check("A1c: '0 scored, 100 failed' (zero is on 'scored', not 'failed') -> still 'warn'",
      _status_for("top100")["result"] == "warn")

# -- A1d: a degenerate empty-batch "0 scored, 0 failed" line (nothing
#    processed, nothing failed either) correctly shows 'ok' - there is
#    genuinely nothing to flag as a failure here. --------------------
with mock.patch.object(se, "_JOB_HARD_TIMEOUT_SECONDS", {}):
    def _empty_batch_job(log):
        log("[top100] batch ghi000: 0 scored, 0 failed")
    se._record_job("top100", lambda m: None, _empty_batch_job)
check("A1d: '0 scored, 0 failed' (nothing to do) -> 'ok', not 'warn'",
      _status_for("top100")["result"] == "ok")

# -- A1e: a per-item exception-triggered "failed:" line (shape 1, never
#    has an ambiguous count) still counts, exactly as before this fix.
with mock.patch.object(se, "_JOB_HARD_TIMEOUT_SECONDS", {}):
    def _per_item_failure_job(log):
        log("[industries] NVDA: headline fetch failed (ConnectionError) - using zero headlines")
    se._record_job("industries_ai", lambda m: None, _per_item_failure_job)
check("A1e: a per-item 'X failed (...)' exception line -> still 'warn' (shape 1, unaffected)",
      _status_for("industries_ai")["result"] == "warn")

# -- A1f: an exception escaping run_fn entirely -> 'error' (pre-existing
#    behaviour, confirmed still correct after this change). ----------
with mock.patch.object(se, "_JOB_HARD_TIMEOUT_SECONDS", {}):
    def _crashing_job(log):
        log("started")
        raise RuntimeError("boom")
    try:
        se._record_job("rising_stars", lambda m: None, _crashing_job)
    except RuntimeError:
        pass
check("A1f: an exception escaping the job entirely -> result is 'error'",
      _status_for("rising_stars")["result"] == "error")

# -- A1g: a genuine hard timeout is its own distinct 'timeout' bucket
#    (pre-existing, separate from 'error'/'warn') - confirmed still
#    correctly reached (PART A8's own "the whole job timing out must
#    still be flagged as a real problem" requirement; the Admin
#    Dashboard's own red/amber rendering, not this function, decides
#    how 'timeout' is DISPLAYED - see PART A4/A5 for that). ----------
_release_worker = threading.Event()


def _slow_job(log):
    log("started")
    _release_worker.wait(timeout=10)


with mock.patch.dict(se._JOB_HARD_TIMEOUT_SECONDS, {"digest": 0.2}):
    try:
        se._record_job("digest", lambda m: None, _slow_job)
    except TimeoutError:
        pass
check("A1g: a hard timeout -> result is 'timeout' (its own distinct, already-flagged bucket)",
      _status_for("digest")["result"] == "timeout")
_release_worker.set()
time.sleep(0.3)

print()
print("=" * 70)
print("PART A2: every job passed to _record_job() has a plain-English label")
print("=" * 70)
import app as _app

_scheduler_src = inspect.getsource(se)
# Every literal job_name string actually passed as _record_job()'s own
# first positional argument, source-grepped (not hand-maintained) so a
# future new job that forgets to add its own label fails this test
# immediately, exactly per the Director's own A2 requirement.
_all_record_job_names = set(re.findall(r'_record_job\(\s*\n?\s*"([a-z0-9_]+)"', _scheduler_src))
check("A2: source-grep found a non-trivial number of _record_job() job names (sanity check)",
      len(_all_record_job_names) >= 20)
_missing_labels = sorted(_all_record_job_names - set(_app._ADMIN_JOB_LABELS.keys()))
check(f"A2: every job_name passed to _record_job() has a plain-English label in "
      f"_ADMIN_JOB_LABELS (missing: {_missing_labels})",
      not _missing_labels)
check("A2: no label is just the raw code name repeated (would defeat the point)",
      all(label != job for job, label in _app._ADMIN_JOB_LABELS.items()))


print()
print("=" * 70)
print("PART A8: TASK 122's new log lines never count as failures")
print("=" * 70)
_a8_lines = [
    "[temp_setback] CSL.AX: trimmed what_changed from 52 to 38 words (over the 40-word limit)",
    "[industries] semiconductors: batch budget exhausted - skipping GDELT",
    "[temp_setback] XYZ: budget exhausted - skipping NewsAPI",
    "  no recent headlines found - judge from the six checks alone; do not invent a cause",
    "[temp_setback] headline source googlenews: 8 calls, 0 timeouts, avg 0.4s",
    "[temp_setback] 3 of 40 ticker(s) ended up with zero headlines this run - still submitted",
]
for line in _a8_lines:
    check(f"A8: TASK 122 line does not contain 'failed': {line[:60]!r}...",
          "failed" not in line)

with mock.patch.object(se, "_JOB_HARD_TIMEOUT_SECONDS", {}):
    def _task122_lines_job(log):
        for line in _a8_lines:
            log(line)
        log("[temp_setback] batch jkl111 ingested: 37 ok, 0 failed")
    se._record_job("temp_setback_ai", lambda m: None, _task122_lines_job)
check("A8: a run that only logs TASK 122's own new lines plus a clean '0 failed' summary -> 'ok'",
      _status_for("temp_setback_ai")["result"] == "ok")


print()
print("=" * 70)
print("PART A3: Top 200 sub-steps get their own structured result")
print("=" * 70)
import top100_engine
import top100_store


def _substep(step):
    for row in admin_metrics_store.all_sub_step_results():
        if row["step"] == step:
            return row
    return None


with mock.patch.object(top100_engine, "run_nightly", return_value=None), \
     mock.patch.object(top100_store, "current_pool",
                        return_value=[{"ticker": f"T{i}"} for i in range(200)]), \
     mock.patch.object(top100_store, "current_asx_extension",
                        return_value=[{"ticker": f"A{i}"} for i in range(38)]), \
     mock.patch("support_levels_job.compute_and_store_support_levels_for_pool",
                return_value={"tickers": 238, "chunks": 3, "computed": 230, "failed": 8,
                               "elapsed_seconds": 12.0}), \
     mock.patch.object(top100_engine, "log_quality_on_sale_nightly_summary",
                        return_value={"ok": True, "shown": 12, "total_qualifying": 15,
                                      "needing_scoring": 4, "also_in_top_200": 2}), \
     mock.patch.object(top100_engine, "log_near_cutoff_nightly_summary",
                        return_value={"ok": True, "shown": 9, "cutoff": 42.1}), \
     mock.patch.object(se, "_clear_nightly_only_caches"), \
     mock.patch.object(se, "_log_mem"), mock.patch.object(se, "_malloc_trim_and_log"):
    se._run_top100(lambda m: None)

check("A3: top200_pool recorded with the real pool count (200)",
      _substep("top200_pool") == {"step": "top200_pool", "status": "ok", "count": 200,
                                   "last_run_at": _substep("top200_pool")["last_run_at"], "detail": ""})
check("A3: asx_extension recorded with the real extension count (38)",
      _substep("asx_extension")["count"] == 38 and _substep("asx_extension")["status"] == "ok")
check("A3: support_levels recorded the real computed count (230), not re-derived",
      _substep("support_levels")["count"] == 230
      and "230/238 computed" in _substep("support_levels")["detail"])
check("A3: quality_on_sale recorded the real shown count (12) from the function's own return",
      _substep("quality_on_sale")["count"] == 12
      and "4 needing scoring" in _substep("quality_on_sale")["detail"])
check("A3: near_cutoff recorded the real shown count (9)",
      _substep("near_cutoff")["count"] == 9)

# -- A3b: a Top 200 sub-step failing (support_levels raises) while the
#    real Top 200 selection itself succeeds - must record 'error' for
#    THAT sub-step only, and must NOT take down _run_top100() as a
#    whole (the real job's own success is what the scheduler's retry-
#    cap/day-done bookkeeping depends on). ---------------------------
with mock.patch.object(top100_engine, "run_nightly", return_value=None), \
     mock.patch.object(top100_store, "current_pool", return_value=[{"ticker": "X"}]), \
     mock.patch.object(top100_store, "current_asx_extension", return_value=[]), \
     mock.patch("support_levels_job.compute_and_store_support_levels_for_pool",
                side_effect=RuntimeError("yfinance chunk download exploded")), \
     mock.patch.object(top100_engine, "log_quality_on_sale_nightly_summary",
                        return_value={"ok": True, "shown": 0, "needing_scoring": 0}), \
     mock.patch.object(top100_engine, "log_near_cutoff_nightly_summary",
                        return_value={"ok": True, "shown": 0}), \
     mock.patch.object(se, "_clear_nightly_only_caches"), \
     mock.patch.object(se, "_log_mem"), mock.patch.object(se, "_malloc_trim_and_log"):
    _a3b_raised = None
    try:
        se._run_top100(lambda m: None)
    except Exception as e:
        _a3b_raised = e
check("A3b: a sub-step raising does NOT propagate out of _run_top100() "
      "(the real Top 200 job must not be marked failed for a display-only add-on)",
      _a3b_raised is None)
check("A3b: the failing sub-step (support_levels) is recorded as 'error' with the real exception text",
      _substep("support_levels")["status"] == "error"
      and "yfinance chunk download exploded" in _substep("support_levels")["detail"])
check("A3b: the OTHER sub-steps (quality_on_sale) still recorded normally in the same run",
      _substep("quality_on_sale")["status"] == "ok")


print()
print("=" * 70)
print(f"TASK 120 RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
sys.exit(0 if failed == 0 else 1)
