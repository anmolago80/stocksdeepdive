"""
TASK 115C (Director-directed, 25 Dec 2026, Part C) - small fix to the
Admin Dashboard's "Interrupted jobs" banner:
  1. the duplicate "UTC UTC" text (app.py's own _interrupted_job_
     started_display(), factored out of the render loop for this fix
     so it's directly unit-testable without Streamlit).
  2. "will retry automatically on the next scheduler tick" shown even
     once a job has genuinely used up today's _DAILY_JOB_RETRY_CAP
     attempts - now "attempts used up for today - runs again tomorrow
     at <time>" with the REAL per-job next-run time (scheduler_engine.
     _interrupted_job_what_is_left()), while a job that hasn't yet
     used up its attempts keeps the existing message.

Judgment calls covered (see scheduler_engine.py's own module-level
comment above _INTERRUPTED_JOB_ATTEMPTS_KEY for the full reasoning):
  - "nightly" has no job-level attempts concept at all (only a PER-
    UNIVERSE catch-up backoff) - always keeps its own distinct text,
    unconditionally.
  - "industries" DOES have a real attempts counter, but keyed by the
    WEEKLY checkpoint, not a daily key - "tomorrow" would be wrong
    once exhausted, so it always keeps the generic default message.
  - "top100"/"rising_stars" ARE covered, each keyed by its own pending
    scan day (not wall-clock "today") - correctly found despite the
    Director's own grounding note not locating a "top100_attempts" key
    on first read.

Uses a temp RAILWAY_VOLUME_MOUNT_PATH (same convention as every other
*_store.py-backed test here) - no network access.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task115c_interrupted_jobs_banner.py
"""
import os
import sys
import tempfile
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task115c_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import app as _app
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


def _dt(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=timezone.utc)


CFG = se._cfg()

NOW = _dt(2026, 12, 25, 3, 0)


# ======================================================================
# PART 1: the duplicate "UTC UTC" fix.
# ======================================================================
print("PART 1: _interrupted_job_started_display() - 'UTC' exactly once")

_good_iso = "2026-12-24T02:00:00+00:00"
_display_good = _app._interrupted_job_started_display(_good_iso)
check("[1a] a real timestamp: _admin_fmt_dt() succeeds, 'UTC' appears exactly once",
      _display_good.count("UTC") == 1)
check("[1b] the formatted date/time is still present (the fix didn't drop the timestamp itself)",
      "24 Dec 2026" in _display_good and "02:00" in _display_good)

_bad_iso = "not-a-real-timestamp"
_display_bad = _app._interrupted_job_started_display(_bad_iso)
check("[1c] a malformed timestamp (the _admin_fmt_dt()->None fallback branch): 'UTC' STILL "
      f"appears exactly once - got {_display_bad!r}",
      _display_bad.count("UTC") == 1)
check("[1d] the fallback branch still shows the raw value (never silently drops it)",
      "not-a-real-timestamp" in _display_bad)

_none_display = _app._interrupted_job_started_display(None)
check("[1e] a missing (None) timestamp also hits the fallback branch, 'UTC' exactly once",
      _none_display.count("UTC") == 1)

check("[1f] the real render loop in app.py uses this helper (never a second, un-fixed copy "
      "of the old duplicated-UTC construction)",
      "_interrupted_job_started_display(_ij['started_at'])" in
      __import__("inspect").getsource(_app).replace('"', "'"))


# ======================================================================
# PART 2: attempts-exhausted -> "attempts used up for today - runs
# again tomorrow at <time>", with the REAL per-job time - for at
# least two different jobs, to prove it isn't a hardcoded single time.
# ======================================================================
print("PART 2: attempts-exhausted banner text, real per-job times")


def _seed_started_and_attempts(job_name, started_key, attempts_key, attempts_value):
    se._save_state({})
    se._mark_job_started(job_name, started_key, NOW)
    state = se._load_state()
    state[attempts_key] = {started_key: attempts_value}
    se._save_state(state)


with mock.patch.object(se, "_job_lock_is_live", return_value=False):
    _seed_started_and_attempts("commodities", "2026-12-25", "commodities_attempts", se._DAILY_JOB_RETRY_CAP)
    _items_commodities = se.interrupted_jobs_banner_items(now=NOW)
    check(f"[2a] commodities, attempts exhausted -> the new message with its OWN real time "
          f"(02:00 UTC) - got {_items_commodities[0]['what_is_left']!r}",
          _items_commodities[0]["what_is_left"]
          == "attempts used up for today - runs again tomorrow at 02:00 UTC")

    _seed_started_and_attempts("temp_setback_ai", "2026-12-25", "temp_setback_ai_attempts", se._DAILY_JOB_RETRY_CAP)
    _items_tsa = se.interrupted_jobs_banner_items(now=NOW)
    check(f"[2b] temp_setback_ai, attempts exhausted -> its OWN DIFFERENT real time "
          f"(01:45 UTC, not commodities' 02:00) - got {_items_tsa[0]['what_is_left']!r}",
          _items_tsa[0]["what_is_left"]
          == "attempts used up for today - runs again tomorrow at 01:45 UTC")

    # top100: keyed by its own PENDING scan day, not wall-clock today -
    # the Director's own grounding note didn't find this key on first
    # read; it genuinely exists, just under a different key than the
    # other jobs use.
    se._save_state({})
    se._mark_job_started("top100", "2026-12-24", NOW)
    _state = se._load_state()
    _state["top100_pending_for"] = "2026-12-24"
    _state["top100_attempts"] = {"2026-12-24": se._DAILY_JOB_RETRY_CAP}
    se._save_state(_state)
    _items_top100 = se.interrupted_jobs_banner_items(now=NOW, state=se._load_state())
    check(f"[2c] top100, attempts exhausted (keyed by top100_pending_for, not wall-clock "
          f"today) -> its own real time (cfg['top100_hour']=23:00 UTC) - got "
          f"{_items_top100[0]['what_is_left']!r}",
          _items_top100[0]["what_is_left"]
          == "attempts used up for today - runs again tomorrow at 23:00 UTC")

    # rising_stars: also keyed by its own pending scan day.
    se._save_state({})
    se._mark_job_started("rising_stars", "2026-12-24", NOW)
    _state = se._load_state()
    _state["rising_stars_pending_for"] = "2026-12-24"
    _state["rising_stars_attempts"] = {"2026-12-24": se._DAILY_JOB_RETRY_CAP}
    se._save_state(_state)
    _items_rs = se.interrupted_jobs_banner_items(now=NOW, state=se._load_state())
    check(f"[2d] rising_stars, attempts exhausted (keyed by rising_stars_pending_for) -> its "
          f"own real time (00:30 UTC by default cfg) - got {_items_rs[0]['what_is_left']!r}",
          _items_rs[0]["what_is_left"]
          == "attempts used up for today - runs again tomorrow at 00:30 UTC")


# ======================================================================
# PART 3: not-yet-exhausted -> the existing retry-tonight message.
# ======================================================================
print("PART 3: not-yet-exhausted -> unchanged generic/retry message")

with mock.patch.object(se, "_job_lock_is_live", return_value=False):
    _seed_started_and_attempts("commodities", "2026-12-25", "commodities_attempts", 1)
    _items_1of2 = se.interrupted_jobs_banner_items(now=NOW)
    check("[3a] commodities with only 1 of 2 attempts used -> the EXISTING generic message, "
          "not the new attempts-exhausted text",
          _items_1of2[0]["what_is_left"] == se._INTERRUPTED_JOB_WHAT_IS_LEFT_DEFAULT)

    _seed_started_and_attempts("commodities", "2026-12-25", "commodities_attempts", 0)
    _items_0of2 = se.interrupted_jobs_banner_items(now=NOW)
    check("[3b] commodities with 0 attempts recorded (e.g. a crash before the attempts "
          "counter was even written) -> also the existing generic message",
          _items_0of2[0]["what_is_left"] == se._INTERRUPTED_JOB_WHAT_IS_LEFT_DEFAULT)


# ======================================================================
# PART 4: JUDGMENT CALLS - "nightly" (no job-level attempts concept)
# and "industries" (weekly-keyed, not daily) are excluded from the
# new attempts-exhausted wording, unconditionally.
# ======================================================================
print("PART 4: JUDGMENT CALLS - nightly and industries excluded")

with mock.patch.object(se, "_job_lock_is_live", return_value=False):
    se._save_state({})
    se._mark_job_started("nightly", "2026-12-25", NOW, universes=["S&P 500"])
    _items_nightly = se.interrupted_jobs_banner_items(now=NOW)
    check("[4a] 'nightly' is not in _INTERRUPTED_JOB_ATTEMPTS_KEY at all",
          "nightly" not in se._INTERRUPTED_JOB_ATTEMPTS_KEY)
    check("[4b] 'nightly' always shows its own distinct text, regardless of any counter",
          _items_nightly[0]["what_is_left"] == se._INTERRUPTED_JOB_WHAT_IS_LEFT["nightly"])

    # "industries": a real attempts counter exists, keyed by the WEEKLY
    # checkpoint - even maxed out, it must NEVER show "tomorrow"
    # (misleading for a weekly cadence).
    import commodities_engine
    _checkpoint = commodities_engine._most_recent_saturday_2300_utc(NOW)
    se._save_state({})
    se._mark_job_started("industries", _checkpoint.isoformat(), NOW)
    _state = se._load_state()
    _state["industries_attempts"] = {_checkpoint.isoformat(): se._DAILY_JOB_RETRY_CAP}
    se._save_state(_state)
    _items_industries = se.interrupted_jobs_banner_items(now=NOW, state=se._load_state())
    check("[4c] 'industries' is not in _INTERRUPTED_JOB_ATTEMPTS_KEY at all (weekly-keyed, "
          "not daily)", "industries" not in se._INTERRUPTED_JOB_ATTEMPTS_KEY)
    check(f"[4d] 'industries' with its own weekly attempts maxed out STILL shows the generic "
          f"message, never a misleading 'tomorrow' - got {_items_industries[0]['what_is_left']!r}",
          _items_industries[0]["what_is_left"] == se._INTERRUPTED_JOB_WHAT_IS_LEFT_DEFAULT)


print(f"\nTASK 115C interrupted_jobs_banner RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 115C interrupted_jobs_banner FIXTURES PASSED")
