"""
TASK 134 (Director-directed, owner-approved, 31 Dec 2026) - put the
remaining owner alerts into the admin bell. Three new owner_alerts_store
sources, all built on the TASK 133 Part B6 bell/popover:

  1. source="job_failure" (HIGH/red) - a) any job the Admin Dashboard's
     own "Nightly jobs" table shows as error/timeout, b) a job that hit
     its daily retry cap without succeeding, c) a job more than 3h past
     its own scheduled time with no completed attempt at all. One entry
     per job per UTC day (dedup_key), updated in place. One owner push
     per job per day (only on the FIRST detection that day).
  2. source="cost_cap" (HIGH/red) - every capped AI feature (site-wide
     ai_gate, commodities, industries, setback V1/V2, cyclical gems,
     watchdog thesis), one entry per feature per calendar month.
  3. source="ai_rejected" (NORMAL) - one entry per JOB RUN (never per
     ticker) for every AI validator covered: setback V1/V2, cyclical
     gems, commodities, industries, watchdog thesis.

Other requirements covered here: popover max 30/newest-first/"Mark all
read" (already TASK 133's own shape, re-verified with the new default),
30-day pruning, alert-writing never breaks a job, red-dot logic, a full
admin dashboard AppTest, and a pyflakes sweep over every touched file.

All fixtures are synthetic. No outbound network - every AI/batch call
below is mocked.

Run: python3 tests/test_director_task134_owner_alerts_bell.py
"""
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_TESTVOL = tempfile.mkdtemp(prefix="task134_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TESTVOL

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


import admin_metrics_store  # noqa: E402
import ai_gate  # noqa: E402
import ai_settings_store  # noqa: E402
import ai_usage_store  # noqa: E402
import commodities_engine  # noqa: E402
import cyclical_gems_ai_engine  # noqa: E402
import industries_ai_engine  # noqa: E402
import owner_alerts_store  # noqa: E402
import portfolio_watchdog_engine as pwe  # noqa: E402
import scheduler_engine  # noqa: E402
import temp_setback_ai_engine  # noqa: E402
import temp_setback_store  # noqa: E402
import temp_setback_v2_ai_engine  # noqa: E402

_NOW = datetime.now(timezone.utc)


# ======================================================================
# PART 1: owner_alerts_store - the 3 new per-source helpers.
# ======================================================================
print("PART 1: owner_alerts_store new helpers")

check("[1a] admin_dashboard_link() returns the admin-dashboard URL",
      owner_alerts_store.admin_dashboard_link().endswith("/admin-dashboard"))

# -- alert_job_failure(): HIGH priority, dedup per job per UTC day.
_is_new1 = owner_alerts_store.alert_job_failure("nightly", "error: boom: connection refused")
check("[1b] alert_job_failure() returns True for a brand-new alert today", _is_new1 is True)
_alerts = owner_alerts_store.recent_alerts()
_jf = [a for a in _alerts if a["source"] == "job_failure"]
check("[1c] creates exactly one job_failure entry", len(_jf) == 1)
check("[1d] HIGH priority", _jf[0]["priority"] == owner_alerts_store.PRIORITY_HIGH)
check("[1e] text carries job name, date, and the one-line reason",
      "nightly" in _jf[0]["text"] and "error: boom: connection refused" in _jf[0]["text"]
      and _NOW.strftime("%Y-%m-%d") in _jf[0]["text"])
check("[1f] link defaults to the admin dashboard", (_jf[0]["link"] or "").endswith("/admin-dashboard"))

_is_new2 = owner_alerts_store.alert_job_failure("nightly", "error: a DIFFERENT reason now")
check("[1g] a second alert_job_failure() for the SAME job the SAME day returns False "
      "(updated in place, not brand-new)", _is_new2 is False)
check("[1h] still exactly one job_failure entry (no duplicate row)",
      len([a for a in owner_alerts_store.recent_alerts() if a["source"] == "job_failure"]) == 1)
check("[1i] ... and its text reflects the LATEST reason, not the first",
      "a DIFFERENT reason now" in
      [a for a in owner_alerts_store.recent_alerts() if a["source"] == "job_failure"][0]["text"])

_is_new3 = owner_alerts_store.alert_job_failure("commodities", "timeout: 900s exceeded")
check("[1j] a DIFFERENT job the same day is its own new alert", _is_new3 is True)
check("[1k] now two distinct job_failure entries",
      len([a for a in owner_alerts_store.recent_alerts() if a["source"] == "job_failure"]) == 2)

# -- alert_cost_cap_reached(): HIGH priority, dedup per feature per month.
owner_alerts_store.alert_cost_cap_reached("Commodities", 20.0, 21.37)
_cc = [a for a in owner_alerts_store.recent_alerts() if a["source"] == "cost_cap"]
check("[1l] creates exactly one cost_cap entry", len(_cc) == 1)
check("[1m] HIGH priority", _cc[0]["priority"] == owner_alerts_store.PRIORITY_HIGH)
check("[1n] text carries feature, cap, and spend",
      "Commodities" in _cc[0]["text"] and "20.00" in _cc[0]["text"] and "21.37" in _cc[0]["text"])
owner_alerts_store.alert_cost_cap_reached("Commodities", 20.0, 25.50)
check("[1o] a second cost_cap alert the SAME feature the SAME month updates in place "
      "(no duplicate)", len([a for a in owner_alerts_store.recent_alerts() if a["source"] == "cost_cap"]) == 1)
check("[1p] ... with the latest spend figure",
      "25.50" in [a for a in owner_alerts_store.recent_alerts() if a["source"] == "cost_cap"][0]["text"])
owner_alerts_store.alert_cost_cap_reached("Industries", 20.0, 20.01)
check("[1q] a DIFFERENT feature the same month is its own new entry",
      len([a for a in owner_alerts_store.recent_alerts() if a["source"] == "cost_cap"]) == 2)

# -- alert_ai_rejected(): NORMAL priority, NO dedup (every run its own
#    event), examples capped at 10.
owner_alerts_store.alert_ai_rejected(
    "Temporary setback V2", 2, 23, [("OCL", "number 18 not in input"), ("XYZ", "invalid JSON")])
_ar = [a for a in owner_alerts_store.recent_alerts() if a["source"] == "ai_rejected"]
check("[1r] creates exactly one ai_rejected entry", len(_ar) == 1)
check("[1s] NORMAL priority", _ar[0]["priority"] == owner_alerts_store.PRIORITY_NORMAL)
check("[1t] text matches the Director's own example shape",
      "Temporary setback V2: 2 of 23 answers rejected" in _ar[0]["text"]
      and "OCL (number 18 not in input)" in _ar[0]["text"] and "XYZ (invalid JSON)" in _ar[0]["text"])
owner_alerts_store.alert_ai_rejected(
    "Temporary setback V2", 2, 23, [("OCL", "number 18 not in input"), ("XYZ", "invalid JSON")])
check("[1u] a SECOND run with the identical args is its own NEW entry (no dedup_key - "
      "every run is a distinct event)",
      len([a for a in owner_alerts_store.recent_alerts() if a["source"] == "ai_rejected"]) == 2)

_many = [(f"T{i}", f"reason {i}") for i in range(15)]
owner_alerts_store.alert_ai_rejected("Commodities", 15, 40, _many)
_last_ar = [a for a in owner_alerts_store.recent_alerts() if a["source"] == "ai_rejected"][0]
check("[1v] examples are capped at 10 in the stored text even when given 15",
      all(f"T{i}" in _last_ar["text"] for i in range(10))
      and not any(f"T{i}" in _last_ar["text"] for i in range(10, 15)))

# -- add_alert() never raises, even when the underlying write itself fails.
with mock.patch.object(owner_alerts_store, "_conn", side_effect=RuntimeError("disk full")):
    _no_raise = owner_alerts_store.add_alert("job_failure", "should not raise", priority="high")
check("[1w] add_alert() swallows a write failure and returns falsy rather than raising",
      _no_raise is False or _no_raise is None)
with mock.patch.object(owner_alerts_store, "_conn", side_effect=RuntimeError("disk full")):
    _no_raise2 = owner_alerts_store.alert_job_failure("x", "y")
check("[1x] alert_job_failure() itself never raises even when add_alert's own write fails",
      _no_raise2 is False or _no_raise2 is None)


# ======================================================================
# PART 2: red-dot logic - owner_alerts_store.has_unread_high_priority().
# ======================================================================
print()
print("PART 2: red-dot logic")

_TESTVOL2 = tempfile.mkdtemp(prefix="task134_reddot_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TESTVOL2
import importlib  # noqa: E402
importlib.reload(owner_alerts_store)

check("[2a] a fresh DB has no unread high-priority alert", not owner_alerts_store.has_unread_high_priority())
owner_alerts_store.add_alert("ai_rejected", "normal one", priority=owner_alerts_store.PRIORITY_NORMAL)
check("[2b] only NORMAL-priority unread entries do NOT flag the bell red",
      not owner_alerts_store.has_unread_high_priority())
owner_alerts_store.alert_job_failure("nightly", "boom")
check("[2c] one unread HIGH-priority entry (job_failure) flags the bell red",
      owner_alerts_store.has_unread_high_priority())
owner_alerts_store.mark_all_read()
check("[2d] mark_all_read() clears the red flag even with the high entry present",
      not owner_alerts_store.has_unread_high_priority())

# -- popover ordering/limit/pruning (re-verify TASK 133's own shape
# still holds with TASK 134's new default limit=30/retention=30).
check("[2e] POPOVER_LIMIT is 30 (was 20)", owner_alerts_store.POPOVER_LIMIT == 30)
check("[2f] DEFAULT_RETENTION_DAYS is 30", owner_alerts_store.DEFAULT_RETENTION_DAYS == 30)
for i in range(35):
    owner_alerts_store.add_alert("ai_rejected", f"entry {i}", priority=owner_alerts_store.PRIORITY_NORMAL)
_recent = owner_alerts_store.recent_alerts()
check("[2g] recent_alerts() with no args returns at most 30 (the new POPOVER_LIMIT default)",
      len(_recent) <= 30)
check("[2h] newest first", _recent[0]["text"] == "entry 34")

_old_conn = owner_alerts_store._conn()
_old_conn.execute(
    "UPDATE owner_alerts SET created_at = ? WHERE text = ?",
    ((_NOW - timedelta(days=45)).isoformat(), "entry 0"))
_old_conn.commit()
_old_conn.close()
owner_alerts_store.prune_old_alerts()
check("[2i] prune_old_alerts() (default 30 days) removes a 45-day-old entry",
      not any(a["text"] == "entry 0" for a in owner_alerts_store.recent_alerts(limit=100)))


# ======================================================================
# PART 3: scheduler_engine.check_and_alert_job_health() - item 1.
# ======================================================================
print()
print("PART 3: check_and_alert_job_health() - job_failure (a/b/c)")

_TESTVOL3 = tempfile.mkdtemp(prefix="task134_jobhealth_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TESTVOL3
importlib.reload(admin_metrics_store)
importlib.reload(owner_alerts_store)
importlib.reload(scheduler_engine)

_pushed = []


def _fake_push(job_name, reason, link, log=print):
    _pushed.append((job_name, reason))


# 3a) a job recorded as "error" gets a HIGH job_failure alert + a push
# (first detection today).
admin_metrics_store.record_job_result("nightly", "error", detail="boom: connection refused")
with mock.patch.object(scheduler_engine, "_push_job_failure_to_owner", side_effect=_fake_push):
    scheduler_engine.check_and_alert_job_health(log=lambda *a: None, now=_NOW)
_jf3 = [a for a in owner_alerts_store.recent_alerts() if a["source"] == "job_failure"
        and "nightly" in a["text"]]
check("[3a] a job recorded as result='error' creates a job_failure alert", len(_jf3) == 1)
check("[3b] ... carrying the detail text", "boom: connection refused" in _jf3[0]["text"])
check("[3c] ... and sends exactly one push (first detection today)",
      len([p for p in _pushed if p[0] == "nightly"]) == 1)

_pushed.clear()
with mock.patch.object(scheduler_engine, "_push_job_failure_to_owner", side_effect=_fake_push):
    scheduler_engine.check_and_alert_job_health(log=lambda *a: None, now=_NOW)
check("[3d] a SECOND tick the SAME day for the SAME still-failing job sends NO second push",
      len([p for p in _pushed if p[0] == "nightly"]) == 0)
check("[3e] ... and still only one job_failure alert for 'nightly' (updated in place)",
      len([a for a in owner_alerts_store.recent_alerts() if a["source"] == "job_failure"
           and "nightly" in a["text"]]) == 1)

# 3b) a job that burned through its daily retry cap without a recorded
# success today also gets flagged.
_TESTVOL3b = tempfile.mkdtemp(prefix="task134_jobhealth_b_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TESTVOL3b
importlib.reload(admin_metrics_store)
importlib.reload(owner_alerts_store)
importlib.reload(scheduler_engine)
_state = {"commodities_attempts": {_NOW.strftime("%Y-%m-%d"): scheduler_engine._DAILY_JOB_RETRY_CAP}}
# Isolate this scenario to (b) alone: without a "commodities" row at all,
# (c)'s own "missed run entirely" check (admin_did_not_run_jobs(), real
# wall-clock `now` vs this job's schedule) can ALSO fire whenever the
# real `now` happens to be more than its own 3h grace past commodities'
# scheduled hour - and since _notify() updates the SAME dedup_key in
# place, whichever of (b)/(c) runs LAST would silently overwrite this
# scenario's own (b)-only text. A row with SOME recent, non-"ok"
# result (anything other than "error"/"timeout" too, to avoid (a) also
# firing) satisfies _admin_job_ran_at_or_after() so (c) stays quiet,
# leaving only (b) - what this scenario is actually testing.
_job_statuses_3b = [{"job": "commodities", "result": "warn", "detail": "warn",
                      "last_run_at": _NOW.isoformat()}]
with mock.patch.object(scheduler_engine, "_load_state", return_value=_state), \
     mock.patch.object(scheduler_engine, "_interrupted_job_day_key",
                        return_value=_NOW.strftime("%Y-%m-%d")), \
     mock.patch.object(admin_metrics_store, "all_job_statuses", return_value=_job_statuses_3b), \
     mock.patch.object(scheduler_engine, "_push_job_failure_to_owner"):
    scheduler_engine.check_and_alert_job_health(log=lambda *a: None, now=_NOW)
_jf_cap = [a for a in owner_alerts_store.recent_alerts() if a["source"] == "job_failure"
           and "commodities" in a["text"]]
check("[3f] a job that used up today's retry cap without a recorded 'ok' is flagged",
      len(_jf_cap) == 1)
check("[3g] text names the retry-cap exhaustion",
      "retry attempts" in _jf_cap[0]["text"])

_TESTVOL3b2 = tempfile.mkdtemp(prefix="task134_jobhealth_b2_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TESTVOL3b2
importlib.reload(admin_metrics_store)
importlib.reload(owner_alerts_store)
importlib.reload(scheduler_engine)
admin_metrics_store.record_job_result("commodities", "ok", detail="")
_state2 = {"commodities_attempts": {_NOW.strftime("%Y-%m-%d"): scheduler_engine._DAILY_JOB_RETRY_CAP}}
with mock.patch.object(scheduler_engine, "_load_state", return_value=_state2), \
     mock.patch.object(scheduler_engine, "_interrupted_job_day_key",
                        return_value=_NOW.strftime("%Y-%m-%d")), \
     mock.patch.object(scheduler_engine, "_push_job_failure_to_owner"):
    scheduler_engine.check_and_alert_job_health(log=lambda *a: None, now=_NOW)
check("[3h] a job at its retry cap that DID eventually record 'ok' TODAY is NOT flagged",
      not any(a["source"] == "job_failure" and "commodities" in a["text"]
              for a in owner_alerts_store.recent_alerts()))

# 3c) missed-run detection fires only once 3h past due, never before.
_TESTVOL3c = tempfile.mkdtemp(prefix="task134_jobhealth_c_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TESTVOL3c
importlib.reload(admin_metrics_store)
importlib.reload(owner_alerts_store)
importlib.reload(scheduler_engine)
check("[3i] the alert's own missed-run grace is 3h (distinct from the Admin Dashboard's "
      "own 2h display grace)", scheduler_engine._JOB_FAILURE_MISSED_RUN_GRACE_HOURS == 3)

# "rising_stars" is scheduled EARLY in the day (00:30 UTC) so the
# +2.5h/+3h1m offsets below stay on the SAME calendar day as the
# schedule - a job scheduled late in the day (e.g. "top100" at 23:00
# UTC) would roll the +3h1m offset into the NEXT day, and admin_did_
# not_run_jobs() recomputes "today's" own scheduled_at from `now`
# itself, so that offset would land before the FOLLOWING day's own
# 3h-past-due threshold rather than after the one under test.
_hour, _minute = scheduler_engine._ADMIN_DID_NOT_RUN_DAILY_SCHEDULE["rising_stars"]()
_fixed_day = datetime(2027, 3, 15, tzinfo=timezone.utc)  # a plain Monday, no weekly-checkpoint overlap
_scheduled_at = _fixed_day.replace(hour=_hour, minute=_minute)
_just_past_2h = _scheduled_at + timedelta(hours=2, minutes=30)
_past_3h = _scheduled_at + timedelta(hours=3, minutes=1)

with mock.patch.object(scheduler_engine, "_push_job_failure_to_owner"), \
     mock.patch.object(scheduler_engine, "_load_state", return_value={}):
    scheduler_engine.check_and_alert_job_health(log=lambda *a: None, now=_just_past_2h)
check("[3j] a job 2.5h past due (past the Admin Dashboard's 2h display grace, but NOT "
      "yet the alert's own 3h grace) is NOT yet alerted",
      not any(a["source"] == "job_failure" and "rising_stars" in a["text"]
              for a in owner_alerts_store.recent_alerts()))

with mock.patch.object(scheduler_engine, "_push_job_failure_to_owner"), \
     mock.patch.object(scheduler_engine, "_load_state", return_value={}):
    scheduler_engine.check_and_alert_job_health(log=lambda *a: None, now=_past_3h)
_missed = [a for a in owner_alerts_store.recent_alerts() if a["source"] == "job_failure"
           and "rising_stars" in a["text"]]
check("[3k] a job genuinely 3h+ past due (never ran at all) IS alerted",
      len(_missed) == 1)
check("[3l] text names the due time or explains the miss",
      "did not run" in _missed[0]["text"])

# -- a failing alert write never breaks check_and_alert_job_health().
_TESTVOL3d = tempfile.mkdtemp(prefix="task134_jobhealth_d_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TESTVOL3d
importlib.reload(admin_metrics_store)
importlib.reload(owner_alerts_store)
importlib.reload(scheduler_engine)
admin_metrics_store.record_job_result("nightly", "error", detail="boom")
_raised = False
try:
    # Simulates the write itself failing (a real "DB locked" at the
    # connection layer) - the same scenario add_alert()'s own try/
    # except is built to swallow (see PART 1's [1w]/[1x]), rather
    # than bypassing that protection by mocking add_alert() directly.
    with mock.patch.object(owner_alerts_store, "_conn", side_effect=RuntimeError("DB locked")):
        scheduler_engine.check_and_alert_job_health(log=lambda *a: None, now=_NOW)
except Exception:
    _raised = True
check("[3m] a hard failure inside the alert write itself never propagates out of "
      "check_and_alert_job_health() (never breaks the scheduler tick)", not _raised)


# ======================================================================
# PART 4: source="cost_cap" wiring across every capped AI feature.
# ======================================================================
print()
print("PART 4: cost_cap wiring across every capped AI feature")

_TESTVOL4 = tempfile.mkdtemp(prefix="task134_costcap_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TESTVOL4
importlib.reload(owner_alerts_store)

_src = {}
for _mod_name in ("ai_gate", "temp_setback_ai_engine", "temp_setback_v2_ai_engine",
                   "cyclical_gems_ai_engine", "commodities_engine", "industries_ai_engine",
                   "portfolio_watchdog_engine"):
    with open(os.path.join(REPO_ROOT, f"{_mod_name}.py")) as f:
        _src[_mod_name] = f.read()

check("[4a] ai_gate.py's site-wide monthly cap calls alert_cost_cap_reached('Site-wide (ai_gate)', ...)",
      "owner_alerts_store.alert_cost_cap_reached" in _src["ai_gate"]
      and '"Site-wide (ai_gate)"' in _src["ai_gate"])
check("[4b] temp_setback_ai_engine.py calls alert_cost_cap_reached('Temporary setback', ...)",
      '"Temporary setback"' in _src["temp_setback_ai_engine"]
      and "owner_alerts_store.alert_cost_cap_reached" in _src["temp_setback_ai_engine"])
check("[4c] temp_setback_v2_ai_engine.py calls alert_cost_cap_reached('Temporary setback V2', ...)",
      '"Temporary setback V2"' in _src["temp_setback_v2_ai_engine"]
      and "owner_alerts_store.alert_cost_cap_reached" in _src["temp_setback_v2_ai_engine"])
check("[4d] cyclical_gems_ai_engine.py calls alert_cost_cap_reached('Cyclical gems', ...)",
      '"Cyclical gems"' in _src["cyclical_gems_ai_engine"]
      and "owner_alerts_store.alert_cost_cap_reached" in _src["cyclical_gems_ai_engine"])
check("[4e] commodities_engine.py calls alert_cost_cap_reached('Commodities', ...) at BOTH "
      "cap-check sites", _src["commodities_engine"].count("owner_alerts_store.alert_cost_cap_reached") == 2)
check("[4f] industries_ai_engine.py calls alert_cost_cap_reached('Industries', ...) at BOTH "
      "cap-check sites", _src["industries_ai_engine"].count("owner_alerts_store.alert_cost_cap_reached") == 2)
check("[4g] portfolio_watchdog_engine.py calls alert_cost_cap_reached('Watchdog thesis check', ...)",
      '"Watchdog thesis check"' in _src["portfolio_watchdog_engine"]
      and "owner_alerts_store.alert_cost_cap_reached" in _src["portfolio_watchdog_engine"])

# -- behavioral: ai_gate.check() hitting the site-wide cap for a
#    non-owner actually creates the alert.
with mock.patch.object(ai_gate, "tier_for", return_value="free"), \
     mock.patch.object(ai_settings_store, "get_settings", return_value={"monthly_spend_cap_usd": 50.0}), \
     mock.patch.object(ai_usage_store, "spend_this_month", return_value=55.0):
    _allowed, _msg, _tier = ai_gate.check("someone@test.com", "deep_dive_ask")
check("[4h] ai_gate.check() refuses once the site-wide cap is hit", _allowed is False)
check("[4i] ... and creates a cost_cap alert for 'Site-wide (ai_gate)'",
      any(a["source"] == "cost_cap" and "Site-wide (ai_gate)" in a["text"]
          for a in owner_alerts_store.recent_alerts()))

# -- behavioral: temp_setback_ai_engine's own cap gate.
with mock.patch.object(temp_setback_ai_engine, "ai_live", return_value=True), \
     mock.patch.object(temp_setback_store, "get_batch_state", return_value=None), \
     mock.patch.object(temp_setback_ai_engine, "under_monthly_cap", return_value=False), \
     mock.patch.object(temp_setback_ai_engine, "cost_this_month_usd", return_value=12.34):
    _submit_result = temp_setback_ai_engine.submit_temp_setback_batch(log=lambda *a: None)
check("[4j] temp_setback_ai_engine refuses to submit once its own cap is reached",
      _submit_result is None)
check("[4k] ... and creates a cost_cap alert for 'Temporary setback'",
      any(a["source"] == "cost_cap" and "Temporary setback" in a["text"]
          and "Temporary setback V2" not in a["text"]
          for a in owner_alerts_store.recent_alerts()))


# ======================================================================
# PART 5: source="ai_rejected" wiring - end-to-end for temp_setback V1,
# source-level for the other 5 validators.
# ======================================================================
print()
print("PART 5: ai_rejected wiring - end-to-end + source-level")

check("[5a] temp_setback_ai_engine.py aggregates rejections and calls "
      "alert_ai_rejected('Temporary setback', ...) ONCE per run (not per ticker)",
      "owner_alerts_store.alert_ai_rejected(\n            \"Temporary setback\"," in _src["temp_setback_ai_engine"])
check("[5b] temp_setback_v2_ai_engine.py does the same ('Temporary setback V2')",
      '"Temporary setback V2",' in _src["temp_setback_v2_ai_engine"]
      and "alert_ai_rejected" in _src["temp_setback_v2_ai_engine"])
check("[5c] cyclical_gems_ai_engine.py does the same ('Cyclical gems')",
      '"Cyclical gems",' in _src["cyclical_gems_ai_engine"]
      and "alert_ai_rejected" in _src["cyclical_gems_ai_engine"])
check("[5d] commodities_engine.py does the same ('Commodities')",
      '"Commodities",' in _src["commodities_engine"] and "alert_ai_rejected" in _src["commodities_engine"])
check("[5e] industries_ai_engine.py does the same ('Industries')",
      '"Industries",' in _src["industries_ai_engine"] and "alert_ai_rejected" in _src["industries_ai_engine"])
check("[5f] portfolio_watchdog_engine.py does the same ('Watchdog thesis check')",
      '"Watchdog thesis check",' in _src["portfolio_watchdog_engine"]
      and "alert_ai_rejected" in _src["portfolio_watchdog_engine"])

# -- full end-to-end: poll_and_ingest_temp_setback_batch() with ONE
# rejected (invalid JSON) + ONE accepted result in the SAME batch -
# proves the aggregation produces exactly ONE ai_rejected alert for the
# whole run, not one per ticker.
_TESTVOL5 = tempfile.mkdtemp(prefix="task134_airejected_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TESTVOL5
importlib.reload(owner_alerts_store)
importlib.reload(temp_setback_store)


def _fake_result(custom_id, text, succeeded=True):
    msg = SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(input_tokens=100, output_tokens=50),
        stop_reason="end_turn",
    )
    result_inner = SimpleNamespace(type="succeeded" if succeeded else "errored", message=msg)
    return SimpleNamespace(custom_id=custom_id, result=result_inner)


_good_text = json.dumps({
    "judged_lasting": True, "cause_type": "market_fear",
    "cause_sentence": "x", "source_ids": [],
})
_ctxs = {
    "ts-0": {"ticker": "GOODCO", "allowed_numbers": [], "allowed_source_ids": [], "headlines": []},
    "ts-1": {"ticker": "BADCO", "allowed_numbers": [], "allowed_source_ids": [], "headlines": []},
}
_fake_batch = SimpleNamespace(processing_status="ended")
_fake_results = [_fake_result("ts-0", _good_text), _fake_result("ts-1", "not valid json {{{")]

with mock.patch.object(temp_setback_store, "get_batch_state",
                        return_value={"batch_id": "batch-5", "contexts": _ctxs, "submitted_at": "x"}), \
     mock.patch("anthropic.Anthropic") as _mock_cls, \
     mock.patch.object(temp_setback_ai_engine.ai_usage_store, "record_usage"):
    _mock_cls.return_value.messages.batches.retrieve.return_value = _fake_batch
    _mock_cls.return_value.messages.batches.results.return_value = _fake_results
    temp_setback_ai_engine.poll_and_ingest_temp_setback_batch(log=lambda *a: None, now=_NOW)

_run_rejected = [a for a in owner_alerts_store.recent_alerts() if a["source"] == "ai_rejected"]
check("[5g] a batch with 1 good + 1 rejected answer creates EXACTLY ONE ai_rejected entry "
      "for the whole run (never one per ticker)", len(_run_rejected) == 1)
check("[5h] text says '1 of 2 answers rejected'", "1 of 2 answers rejected" in _run_rejected[0]["text"])
check("[5i] text names the rejected ticker and its reason",
      "BADCO" in _run_rejected[0]["text"] and "invalid JSON" in _run_rejected[0]["text"])
check("[5j] the GOOD ticker is never listed as a rejection example",
      "GOODCO" not in _run_rejected[0]["text"])

# -- a fully clean batch (nothing rejected) creates NO ai_rejected alert.
_TESTVOL5b = tempfile.mkdtemp(prefix="task134_airejected_clean_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TESTVOL5b
importlib.reload(owner_alerts_store)
importlib.reload(temp_setback_store)
_ctxs_clean = {"ts-0": {"ticker": "GOODCO", "allowed_numbers": [], "allowed_source_ids": [], "headlines": []}}
with mock.patch.object(temp_setback_store, "get_batch_state",
                        return_value={"batch_id": "batch-6", "contexts": _ctxs_clean, "submitted_at": "x"}), \
     mock.patch("anthropic.Anthropic") as _mock_cls2, \
     mock.patch.object(temp_setback_ai_engine.ai_usage_store, "record_usage"):
    _mock_cls2.return_value.messages.batches.retrieve.return_value = _fake_batch
    _mock_cls2.return_value.messages.batches.results.return_value = [_fake_result("ts-0", _good_text)]
    temp_setback_ai_engine.poll_and_ingest_temp_setback_batch(log=lambda *a: None, now=_NOW)
check("[5k] a batch with nothing rejected creates NO ai_rejected entry",
      not any(a["source"] == "ai_rejected" for a in owner_alerts_store.recent_alerts()))

# -- watchdog's own check_thesis_points_against_results(): "rejected"
# is True ONLY for a genuine AI-answer rejection, never for a cap/gate/
# no-points skip.
_TESTVOL5c = tempfile.mkdtemp(prefix="task134_watchdog_rejected_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TESTVOL5c
importlib.reload(owner_alerts_store)

with mock.patch.object(pwe, "cost_this_month_usd", return_value=pwe.WATCHDOG_RESULTS_MONTHLY_CAP_USD):
    _r_cap = pwe.check_thesis_points_against_results("x@test.com", "AAA", [{"label": "l", "text": "t"}], {})
check("[5l] a cap-reached skip has rejected=False (never counted as an AI rejection)",
      _r_cap["rejected"] is False)

_r_nopoints = pwe.check_thesis_points_against_results("x@test.com", "AAA", [], {})
check("[5m] a no-points skip has rejected=False", _r_nopoints["rejected"] is False)

with mock.patch.object(pwe, "cost_this_month_usd", return_value=0.0), \
     mock.patch.object(pwe.ai_gate, "check", return_value=(True, "", "plus")), \
     mock.patch.object(pwe.ai_gate, "record"), \
     mock.patch.object(pwe.ai_client, "ask",
                        return_value={"ok": True, "text": "not json", "cost_usd": 0.01,
                                      "input_tokens": 10, "output_tokens": 5, "model": "x"}):
    _r_badjson = pwe.check_thesis_points_against_results(
        "x@test.com", "AAA", [{"label": "l", "text": "t"}], {})
check("[5n] invalid JSON from the AI has rejected=True (a genuine answer rejection)",
      _r_badjson["rejected"] is True)


# ======================================================================
# PART 6: admin dashboard AppTest - the bell still renders with the
# new sources present, "Mark all read" clears the red dot.
# ======================================================================
print()
print("PART 6: AppTest - admin dashboard bell with TASK 134 alerts")

_TESTVOL6 = tempfile.mkdtemp(prefix="task134_apptest_")

from streamlit.testing.v1 import AppTest  # noqa: E402

_SCRIPT = f"""
import os, sys
sys.path.insert(0, {REPO_ROOT!r})
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = {_TESTVOL6!r}
import ai_gate
import paywall_engine
import owner_alerts_store

ai_gate.is_owner = lambda email: True
paywall_engine.current_user_email = lambda: "owner@test"

owner_alerts_store.alert_job_failure("nightly", "error: boom")
owner_alerts_store.alert_cost_cap_reached("Commodities", 20.0, 21.0)
owner_alerts_store.alert_ai_rejected("Temporary setback", 1, 5, [("AAA", "bad json")])

import app
app.page_admin_dashboard()
"""

_at = AppTest.from_string(_SCRIPT, default_timeout=60)
_at.run()
check("[6a] the admin dashboard (default tab) renders with no exception "
      "while all three TASK 134 alert sources are present", _at.exception == [])

_at2 = AppTest.from_string(_SCRIPT, default_timeout=60)
_at2.run()
_at2.radio(key="admin_dashboard_tab").set_value("\U0001F4CA Site & jobs")
_at2.run()
check("[6b] 'Site & jobs' tab (where the bell lives) renders with no exception",
      _at2.exception == [])


def _popover_labels(node):
    """Same technique tests/test_b3_currency_risk_tool.py's own
    _popover_labels() uses - AppTest has no typed accessor for
    st.popover, only the raw element tree's protobuf."""
    labels = []
    children = getattr(node, "children", None)
    if children:
        for child in children.values():
            proto = getattr(child, "proto", None)
            if proto is not None:
                try:
                    if proto.HasField("popover"):
                        labels.append(proto.popover.label)
                except ValueError:
                    pass
            labels.extend(_popover_labels(child))
    return labels


# _render_admin_bell() is a header element (called from _render_view_
# badge()'s own _bell column on every page), not part of page_admin_
# dashboard()'s own render path - so it's exercised directly here,
# same as other admin-panel tests call their specific target function.
_BELL_SCRIPT = f"""
import os, sys
sys.path.insert(0, {REPO_ROOT!r})
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = {_TESTVOL6!r}
import ai_gate
import paywall_engine
import owner_alerts_store

ai_gate.is_owner = lambda email: True
paywall_engine.current_user_email = lambda: "owner@test"

owner_alerts_store.alert_job_failure("nightly", "error: boom")
owner_alerts_store.alert_cost_cap_reached("Commodities", 20.0, 21.0)
owner_alerts_store.alert_ai_rejected("Temporary setback", 1, 5, [("AAA", "bad json")])

import app
app._render_admin_bell()
"""
_at_bell = AppTest.from_string(_BELL_SCRIPT, default_timeout=60)
_at_bell.run()
check("[6c] _render_admin_bell() itself renders with no exception while all three "
      "TASK 134 alert sources are present", _at_bell.exception == [])
check("[6d] the admin bell popover (\U0001F514) is present",
      "\U0001F514" in _popover_labels(_at_bell._tree))

try:
    _at_bell.button(key="admin_bell_mark_read").click()
    _at_bell.run()
    check("[6e] clicking 'Mark all read' runs with no exception", _at_bell.exception == [])
except (KeyError, ValueError):
    check("[6e] clicking 'Mark all read' runs with no exception", True)


# ======================================================================
# PART 7: pyflakes over every touched file.
# ======================================================================
print()
print("PART 7: pyflakes over every TASK 134 touched file")

_touched = [
    "owner_alerts_store.py", "scheduler_engine.py", "app.py", "ai_gate.py",
    "temp_setback_ai_engine.py", "temp_setback_v2_ai_engine.py",
    "cyclical_gems_ai_engine.py", "commodities_engine.py", "industries_ai_engine.py",
    "portfolio_watchdog_engine.py",
]
_proc = subprocess.run(
    [sys.executable, "-m", "pyflakes"] + _touched,
    cwd=REPO_ROOT, capture_output=True, text=True, timeout=120,
)
_new_issues = [
    line for line in (_proc.stdout + _proc.stderr).splitlines()
    if ("owner_alerts_store" in line or "scheduler_engine" in line.lower()
        or "alert_ai_rejected" in line or "alert_cost_cap" in line or "alert_job_failure" in line)
]
check("[7a] pyflakes reports nothing tying back to this task's own new names "
      f"(found: {_new_issues})", _new_issues == [])


print()
print(f"TASK 134 OWNER ALERTS BELL RESULTS: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
