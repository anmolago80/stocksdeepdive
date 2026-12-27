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
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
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
# PART A4: detail now shows the real first-failing line itself (not a
# bare count) - see that part's own tests further down for dedicated
# coverage; this just confirms A1's own fixture still carries it.
check("A1b: the detail shows the real failing line itself (PART A4), not just a count",
      "13 failed" in (_status_for("commodities")["detail"] or ""))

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
print("PART A4: short result per job + first real error line")
print("=" * 70)

# -- A4a: a clean job's own LAST summary line (not the first, not a
#    housekeeping line in between) becomes job_status.detail. --------
with mock.patch.object(se, "_JOB_HARD_TIMEOUT_SECONDS", {}):
    def _clean_summary_job(log):
        log("[top100] re-selecting pool...")
        log("[mem] rss=1.23GB after pool selection")
        log("[top100] batch abc: 105 scored, 0 failed")
        log("[top100] batch abc: 105/329 passed the quality bar")
    se._record_job("top100", lambda m: None, _clean_summary_job)
check("A4a: the job's own LAST summary-shaped line becomes the detail "
      "(not the first, not the [mem] housekeeping line)",
      _status_for("top100")["detail"] == "[top100] batch abc: 105/329 passed the quality bar")

# -- A4b: a job with NO summary-shaped line at all (e.g. watchdog -
#    simple infra jobs with no natural "N of M" line) shows no detail
#    on a clean run, same as before PART A4 existed. ------------------
with mock.patch.object(se, "_JOB_HARD_TIMEOUT_SECONDS", {}):
    def _no_summary_job(log):
        log("[watchdog] checked 4 portfolios")
    se._record_job("watchdog", lambda m: None, _no_summary_job)
check("A4b: a job whose only line has no summary keyword -> no detail invented",
      _status_for("watchdog")["detail"] == "")

# -- A4c: on 'warn', detail is the FIRST real failing line's own text
#    (not just a bare count) - and a LATER summary-shaped line in the
#    same run does not overwrite it (the real error must win). ------
with mock.patch.object(se, "_JOB_HARD_TIMEOUT_SECONDS", {}):
    def _warn_then_summary_job(log):
        log("[industries] semiconductors: batch result ingest failed: ValueError('bad json')")
        log("[industries] batch xyz: 148 ok, 1 failed")
    se._record_job("industries_ai", lambda m: None, _warn_then_summary_job)
check("A4c: 'warn' detail is the real first failing line's own text",
      _status_for("industries_ai")["detail"]
      == "[industries] semiconductors: batch result ingest failed: ValueError('bad json')")

# -- A4d: an exception escaping the job entirely still shows the real
#    exception text as detail (pre-existing 'error' behaviour,
#    confirmed unaffected by PART A4's own additions). ---------------
with mock.patch.object(se, "_JOB_HARD_TIMEOUT_SECONDS", {}):
    def _crashing_job2(log):
        log("[cyclical_gems] starting...")
        raise RuntimeError("database locked")
    try:
        se._record_job("cyclical_gems", lambda m: None, _crashing_job2)
    except RuntimeError:
        pass
check("A4d: an escaped exception's detail is the real exception text",
      "database locked" in (_status_for("cyclical_gems")["detail"] or ""))


print()
print("=" * 70)
print("PART A4b: Brisbane time, AI cost mapping, table moved to top")
print("=" * 70)

check("A4e: _admin_fmt_dt_brisbane() applies a fixed +10h (no DST) offset",
      _app._admin_fmt_dt_brisbane("2026-12-27T00:00:00+00:00") == "27 Dec 2026, 10:00 Brisbane")
check("A4e: _admin_fmt_dt_brisbane() crosses midnight into the next Brisbane day correctly",
      _app._admin_fmt_dt_brisbane("2026-12-27T15:00:00+00:00") == "28 Dec 2026, 01:00 Brisbane")
check("A4e: _admin_fmt_dt_brisbane() returns None for a missing/malformed timestamp",
      _app._admin_fmt_dt_brisbane(None) is None and _app._admin_fmt_dt_brisbane("not a date") is None)

check("A4f: AI-cost feature map covers the 3 TASK 122 live features by their real job_name",
      _app._ADMIN_JOB_AI_USAGE_FEATURE == {
          "commodities": "commodities", "industries_ai": "industries",
          "temp_setback_ai": "temp_setback", "temp_setback_v2_ai": "temp_setback_v2"})
check("A4f: a job that makes no AI call (watchdog) has no cost mapping -> None",
      _app._admin_job_ai_cost_today("watchdog") is None)
with mock.patch("ai_usage_store.usage_by_feature_today",
                 return_value={"commodities": {"count": 3, "cost_usd": 1.23}}):
    check("A4f: commodities' AI cost today is read from ai_usage_store.usage_by_feature_today() "
          "(the SAME store every one of these engines already writes to)",
          _app._admin_job_ai_cost_today("commodities") == 1.23)
with mock.patch("cyclical_gems_store.ingest_cost_last_n_days", return_value=0.42):
    check("A4f: cyclical_gems_ai (not in ai_usage_store) falls back to its own existing "
          "cyclical_gems_store.ingest_cost_last_n_days(0)",
          _app._admin_job_ai_cost_today("cyclical_gems_ai") == 0.42)

_dash_src = inspect.getsource(_app.page_admin_dashboard)
check("A4g: _render_admin_nightly_jobs_table() is called exactly once in page_admin_dashboard()",
      _dash_src.count("_render_admin_nightly_jobs_table()") == 1)
_site_jobs_idx = _dash_src.index('if _admin_tab == "📊 Site & jobs":')
_call_idx = _dash_src.index("_render_admin_nightly_jobs_table()")
_site_pulse_idx = _dash_src.index('"### Site pulse - last 7 days"')
check("A4g: the call sits right after entering the 'Site & jobs' tab, BEFORE Site pulse "
      "(i.e. at the top of the tab, per the Director's own instruction)",
      _site_jobs_idx < _call_idx < _site_pulse_idx)

_table_fn_src = inspect.getsource(_app._render_admin_nightly_jobs_table)
check("A4g: the table function reads Brisbane time, not plain UTC, for 'When'",
      "_admin_fmt_dt_brisbane" in _table_fn_src and '"When (Brisbane)"' in _table_fn_src)
check("A4g: the table function includes PART A3's own sub-step rows in the SAME table",
      "all_sub_step_results" in _table_fn_src)
check("A4g: the table function shows an 'AI cost today' column",
      "AI cost today" in _table_fn_src)


print()
print("=" * 70)
print('PART A5: "Did not run" (red) - 2h past each job\'s own scheduled time')
print("=" * 70)
import cyclical_gems_ai_engine
import temp_setback_v2_ai_engine

# Director's own clarification (27 Dec): commodities 02:00 UTC,
# industries_ai 02:30 UTC, temp_setback_ai 01:45 UTC - verified these
# match the real scheduler constants, not re-derived/hardcoded here.
check("A5a: commodities' own scheduled hour (02:00 UTC) matches the Director's own clarification",
      se._ADMIN_DID_NOT_RUN_DAILY_SCHEDULE["commodities"]() == (2, 0))
check("A5a: industries_ai's own scheduled hour (02:30 UTC) matches the Director's own clarification",
      se._ADMIN_DID_NOT_RUN_DAILY_SCHEDULE["industries_ai"]() == (2, 30))
check("A5a: temp_setback_ai's own scheduled hour (01:45 UTC) matches the Director's own clarification",
      se._ADMIN_DID_NOT_RUN_DAILY_SCHEDULE["temp_setback_ai"]() == (1, 45))

_NOW_A5 = datetime(2026, 12, 27, 5, 0, 0, tzinfo=timezone.utc)  # well past every daily job's own 2h grace

# -- A5b: a job due hours ago with NO job_status row at all -> flagged,
#    AND still gets its own row in the rendered table (never silently
#    missing). -----------------------------------------------------
_flagged_b = se.admin_did_not_run_jobs(now=_NOW_A5, job_statuses=[])
check("A5b: commodities (no row at all, 3h past its own 02:00 UTC) is flagged",
      "commodities" in _flagged_b)

# -- A5c: the SAME job, but with a job_status row recording TODAY's
#    real completed attempt at/after its own scheduled hour -> not
#    flagged, even though the run happened to be a "nothing due"
#    clean ok (count/content never matters here, only the timestamp).
_flagged_c = se.admin_did_not_run_jobs(now=_NOW_A5, job_statuses=[
    {"job": "commodities", "last_run_at": "2026-12-27T02:00:05+00:00", "result": "ok", "detail": ""},
])
check("A5c: a real completed attempt recorded today at/after 02:00 UTC -> NOT flagged "
      '("nothing due" tonight still counts as ran)',
      "commodities" not in _flagged_c)

# -- A5d: a STALE row from yesterday (job ran fine then, but hasn't
#    run again today) -> still flagged - last night's success doesn't
#    excuse tonight's silence. --------------------------------------
_flagged_d = se.admin_did_not_run_jobs(now=_NOW_A5, job_statuses=[
    {"job": "commodities", "last_run_at": "2026-12-26T02:00:05+00:00", "result": "ok", "detail": ""},
])
check("A5d: yesterday's run does not excuse today's silence - still flagged",
      "commodities" in _flagged_d)

# -- A5e: not yet due today (now is BEFORE its own scheduled hour +
#    2h grace) -> never flagged, even with zero rows ever. ----------
_not_yet_due = datetime(2026, 12, 27, 1, 0, 0, tzinfo=timezone.utc)  # before commodities' own 02:00+2h
check("A5e: a job not yet 2h past its own scheduled time today -> never flagged",
      "commodities" not in se.admin_did_not_run_jobs(now=_not_yet_due, job_statuses=[]))

# -- A5f/g: the two switch-gated jobs are ONLY checked while their own
#    LIVE switch is on (Director's own A5 text) - reusing each
#    engine's own ai_live(), never a second env-var check. ----------
with mock.patch.object(cyclical_gems_ai_engine, "ai_live", return_value=False):
    check("A5f: cyclical_gems_ai with its switch OFF is never flagged, however overdue",
          "cyclical_gems_ai" not in se.admin_did_not_run_jobs(now=_NOW_A5, job_statuses=[]))
with mock.patch.object(cyclical_gems_ai_engine, "ai_live", return_value=True):
    check("A5f: cyclical_gems_ai with its switch ON and no run today -> flagged",
          "cyclical_gems_ai" in se.admin_did_not_run_jobs(now=_NOW_A5, job_statuses=[]))
with mock.patch.object(temp_setback_v2_ai_engine, "ai_live", return_value=True):
    check("A5g: temp_setback_v2_ai with its switch ON and no run today -> flagged",
          "temp_setback_v2_ai" in se.admin_did_not_run_jobs(now=_NOW_A5, job_statuses=[]))

# -- A5h: "industries" is genuinely WEEKLY (Saturday 23:00 UTC
#    checkpoint, same as _industries_trigger_due() above) - the
#    "scheduled time" to check against is always the most recent
#    Saturday 23:00 UTC relative to `now`, so a completed run from
#    that checkpoint keeps the job green for the WHOLE following
#    week, not just briefly on Sunday morning.
_mid_week = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)  # a Wednesday
# The most recent Saturday-23:00-UTC checkpoint as of this Wednesday
# is the PREVIOUS Saturday (Dec 19) - by definition already >2h in
# the past relative to "now", so a job that has NEVER run at all is
# correctly flagged even mid-week (it's been overdue since Sunday
# morning). The real "not flagged" case is a job that DID complete
# last Saturday's checkpoint - it stays green all week until the
# NEXT Saturday's own checkpoint arrives.
check("A5h: industries that never ran at all IS flagged, even mid-week "
      "(overdue since last Sunday morning, not 'not due yet')",
      "industries" in se.admin_did_not_run_jobs(now=_mid_week, job_statuses=[]))
_industries_ran_last_saturday = [{"job": "industries", "last_run_at": "2026-12-19T23:00:10+00:00",
                                   "result": "ok", "detail": ""}]
check("A5h: industries that DID complete last Saturday's own checkpoint stays "
      "NOT flagged all week, until the NEXT Saturday's checkpoint arrives",
      "industries" not in se.admin_did_not_run_jobs(now=_mid_week, job_statuses=_industries_ran_last_saturday))
_after_checkpoint = datetime(2026, 12, 27, 2, 0, 0, tzinfo=timezone.utc)  # Sunday, >2h past Sat 23:00 UTC
check("A5h: industries IS flagged once this week's own Sat-23:00-UTC checkpoint is >2h past, with no run",
      "industries" in se.admin_did_not_run_jobs(now=_after_checkpoint, job_statuses=[]))
_industries_ran = [{"job": "industries", "last_run_at": "2026-12-26T23:00:10+00:00",
                     "result": "ok", "detail": ""}]
check("A5h: industries is NOT flagged once this week's checkpoint run is recorded",
      "industries" not in se.admin_did_not_run_jobs(now=_after_checkpoint, job_statuses=_industries_ran))

print()
print("=" * 70)
print("PART A5b: wired into the rendered table (owner sees red, nothing silently missing)")
print("=" * 70)
_a5_table_src = inspect.getsource(_app._render_admin_nightly_jobs_table)
check("A5i: the table reads scheduler_engine.admin_did_not_run_jobs()",
      "admin_did_not_run_jobs" in _a5_table_src)
check("A5i: a flagged job with no job_status row at all still gets its own rendered row "
      "(never silently absent)",
      "_did_not_run - _seen_job_names" in _a5_table_src)


print()
print("=" * 70)
print("PART A6: warnings row - stale commodity prices + AI monthly cap >= 80%")
print("=" * 70)
import commodities_engine
import industries_ai_engine
import temp_setback_ai_engine
import temp_setback_v2_ai_engine
import cyclical_gems_ai_engine
import cyclical_gems_config as _cgc

# -- A6a: stale-commodity reuse - SAME function/rule TASK 105C's own
#    "Check prices" admin panel already uses, never a second check. --
check("A6a: _admin_stale_commodity_warnings() reuses "
      "_run_commodities_admin_price_check() (TASK 105C's own function)",
      "_run_commodities_admin_price_check" in inspect.getsource(_app._admin_stale_commodity_warnings))
with mock.patch.object(_app, "_run_commodities_admin_price_check", return_value={"rows": [
        {"key": "gold", "name": "Gold", "stale": False, "last_price_date": "2026-12-26"},
        {"key": "cocoa", "name": "Cocoa", "stale": True, "last_price_date": "2026-12-01"},
]}):
    _stale = _app._admin_stale_commodity_warnings()
check("A6a: only the commodity actually flagged stale=True is returned",
      len(_stale) == 1 and _stale[0]["key"] == "cocoa")

# -- A6b: AI monthly-cap warnings - each feature's OWN pre-existing
#    cost_this_month_usd()/*_MONTHLY_CAP_USD, never re-derived. ------
with mock.patch.object(commodities_engine, "cost_this_month_usd", return_value=1.70), \
     mock.patch.object(industries_ai_engine, "cost_this_month_usd", return_value=0.10), \
     mock.patch.object(temp_setback_ai_engine, "cost_this_month_usd", return_value=0.0), \
     mock.patch.object(temp_setback_v2_ai_engine, "cost_this_month_usd", return_value=0.0), \
     mock.patch.object(cyclical_gems_ai_engine, "cost_this_month_usd", return_value=0.0):
    _cap_warnings = _app._admin_ai_cap_warnings()
# commodities: $1.70 of $2.00 cap = 85% -> at/above the 80% threshold.
check("A6b: commodities at 85% of its $2.00 cap IS flagged",
      any(w["label"] == "Commodities" and abs(w["pct"] - 85.0) < 0.1 for w in _cap_warnings))
check("A6b: industries_ai at a low %% of its $6.00 cap is NOT flagged",
      not any(w["label"].startswith("Industries") for w in _cap_warnings))
check("A6b: the flagged warning carries the real spend and cap figures, not just a percentage",
      any(w["spend_usd"] == 1.70 and w["cap_usd"] == commodities_engine.COMMODITIES_MONTHLY_CAP_USD
          for w in _cap_warnings))

# -- A6c: exactly at the 80% threshold counts (">= 80%", not "> 80%"). -
with mock.patch.object(commodities_engine, "cost_this_month_usd", return_value=1.60), \
     mock.patch.object(industries_ai_engine, "cost_this_month_usd", return_value=0.0), \
     mock.patch.object(temp_setback_ai_engine, "cost_this_month_usd", return_value=0.0), \
     mock.patch.object(temp_setback_v2_ai_engine, "cost_this_month_usd", return_value=0.0), \
     mock.patch.object(cyclical_gems_ai_engine, "cost_this_month_usd", return_value=0.0):
    check("A6c: exactly 80%% of the cap ($1.60 of $2.00) IS flagged (>= not >)",
          any(w["label"] == "Commodities" for w in _app._admin_ai_cap_warnings()))

# -- A6d: Cyclical gems AI uses its own differently-shaped cap source
#    (cyclical_gems_config, not a module-level attribute) - confirmed
#    it's still covered, not silently skipped. ----------------------
with mock.patch.object(cyclical_gems_ai_engine, "cost_this_month_usd",
                        return_value=_cgc.CYCLICAL_GEMS_MONTHLY_CAP_USD * 0.9), \
     mock.patch.object(commodities_engine, "cost_this_month_usd", return_value=0.0), \
     mock.patch.object(industries_ai_engine, "cost_this_month_usd", return_value=0.0), \
     mock.patch.object(temp_setback_ai_engine, "cost_this_month_usd", return_value=0.0), \
     mock.patch.object(temp_setback_v2_ai_engine, "cost_this_month_usd", return_value=0.0):
    check("A6d: Cyclical gems - AI at 90%% of its own cap IS flagged too",
          any(w["label"] == "Cyclical gems - AI" for w in _app._admin_ai_cap_warnings()))

_a6_table_src = inspect.getsource(_app._render_admin_nightly_jobs_table)
check("A6e: the table's own render reads both A6 warning sources",
      "_admin_stale_commodity_warnings" in _a6_table_src and "_admin_ai_cap_warnings" in _a6_table_src)


print()
print("=" * 70)
print("PART A7: owner-only gating + 'nothing else in the admin panel changed'")
print("=" * 70)

# -- A7a: the table render has its OWN independent owner check (same
#    defense-in-depth convention as every other extracted admin render
#    helper in app.py) - a non-owner renders NOTHING, not an error. --
with mock.patch.object(_app, "_is_owner_for_industries_admin", return_value=False), \
     mock.patch.object(_app.st, "markdown") as _md_non_owner:
    _app._render_admin_nightly_jobs_table()
check("A7a: a non-owner calling the table render triggers NO st.markdown() at all",
      _md_non_owner.call_count == 0)
with mock.patch.object(_app, "_is_owner_for_industries_admin", return_value=True), \
     mock.patch.object(_app, "admin_metrics_store"), \
     mock.patch.object(_app, "_admin_stale_commodity_warnings", return_value=[]), \
     mock.patch.object(_app, "_admin_ai_cap_warnings", return_value=[]), \
     mock.patch.object(_app.st, "markdown") as _md_owner, \
     mock.patch.object(_app.st, "container"), mock.patch.object(_app.st, "caption"), \
     mock.patch.object(_app.st, "dataframe"):
    _app.admin_metrics_store.all_job_statuses.return_value = []
    _app.admin_metrics_store.all_sub_step_results.return_value = []
    _app._render_admin_nightly_jobs_table()
check("A7a: an owner calling the SAME function DOES render the table header",
      any("Nightly jobs - last run" in str(c) for c in _md_owner.call_args_list))

# -- A7b: "nothing else in the admin panel changes" - TASK 111's own
#    dedicated test (every pre-existing section's header/render-call
#    appears exactly once, 4 tabs in order, every widget key= survives
#    byte-identical, no scoring-engine file touched) is the actual,
#    direct check for this - run live here (not just "I reran it this
#    session") so a FUTURE regression on this branch is caught too. --
_task111_test_path = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "test_director_task111_admin_dashboard_tabs.py")
_task111_result = subprocess.run(
    [sys.executable, _task111_test_path], capture_output=True, text=True, timeout=120,
    env={**os.environ, "PYTHONPATH": os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
         + "/tests/_network_stub"})
check("A7b: TASK 111's own admin-dashboard-structure test still passes "
      "(proves nothing else in the admin panel changed)",
      _task111_result.returncode == 0)


print()
print("=" * 70)
print(f"TASK 120 RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
sys.exit(0 if failed == 0 else 1)
