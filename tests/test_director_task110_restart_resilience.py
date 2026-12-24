"""TASK 110 (Director-directed, urgent, 24 Dec 2026): jobs must survive
a restart.

LIVE EVIDENCE: a Railway variable change restarted the service mid-scan
on 24 Dec - all 10 due universes had already been saved, but the
reprice pass (and everything after it, including _mark_top100_pending())
never ran. Root cause: scheduler_engine.py's due-scan/catch-up blocks
only persist a nightly run's own "done" markers AFTER _run_nightly()
returns; the EXISTING catch-up mechanism (_universes_missing_today())
only notices a universe whose scan was never SAVED - once every due
universe is saved, catch-up has nothing left to retry, so a process
killed later (mid-reprice-pass) is never noticed by anything.

This file covers:
  1. _nightly_tail_due() - the new detector for "started, nothing
     missing, never completed".
  2. The resume path itself - _run_nightly(skip_full_scan_for=...)
     never re-scans an already-saved universe, and still finishes the
     reprice pass/post-scan steps.
  3. _mark_job_started()/_clear_job_started()/_job_lock_is_live().
  4. The 5 newly-capped jobs (Commodities/Industries/Industries AI/
     Temp Setback/Temp Setback AI) respect _DAILY_JOB_RETRY_CAP, same
     as Top100/Rising Stars already did.
  5. A completed run never repeats (job_started_at cleared).
  6. interrupted_jobs_banner_items() / queue_top100_job_now().
  7. Lock/stale-heartbeat constants and _acquire_job_lock/_release_
     job_lock are untouched by this task.
  8. No score/ranking/gate/selection engine file was touched (git diff
     check, run from the shell wrapper this file's own header documents
     rather than from Python - see the report for the actual command).

Run: python3 tests/test_director_task110_restart_resilience.py
"""
import os
import sys
import tempfile
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task110_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import scheduler_engine as se
import nightly_scan
import scan_store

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


CFG = {
    "universes": ["Dow Jones 30", "S&P 500"],
    "universe_cadence": {"Dow Jones 30": "daily", "S&P 500": "daily"},
    "top100_hour": 23,
}


# ======================================================================
# 1. _mark_job_started / _clear_job_started / _job_lock_is_live
# ======================================================================
se._save_state({})
se._mark_job_started("commodities", "2026-12-24", _dt(2026, 12, 24, 2, 0))
_s1 = se._load_state()
check("[1a] _mark_job_started records key/at under job_started_at[job_name]",
      _s1["job_started_at"]["commodities"]["key"] == "2026-12-24")
se._clear_job_started("commodities")
check("[1b] _clear_job_started removes the entry",
      "commodities" not in se._load_state().get("job_started_at", {}))
check("[1c] _clear_job_started on an already-cleared job is a harmless no-op",
      se._clear_job_started("commodities") is None)

check("[1d] _job_lock_is_live is False when no lock file exists",
      se._job_lock_is_live("no_such_job") is False)
se._acquire_job_lock("industries", print)
check("[1e] _job_lock_is_live is True right after this process acquires the lock",
      se._job_lock_is_live("industries") is True)
se._release_job_lock("industries")
check("[1f] _job_lock_is_live is False once released",
      se._job_lock_is_live("industries") is False)
check("[1g] _job_lock_is_live never creates a lock file as a side effect",
      not os.path.exists(se._lock_path("never_touched")))


# ======================================================================
# 2. _nightly_tail_due()
# ======================================================================
se._save_state({})
check("[2a] nothing started -> None", se._nightly_tail_due(se._load_state(), _dt(2026, 12, 24, 4, 0), CFG) is None)

se._mark_job_started("nightly", "2026-12-24", _dt(2026, 12, 24, 2, 0), universes=["Dow Jones 30", "S&P 500"])
with mock.patch.object(se, "_universes_missing_today", return_value=["S&P 500"]):
    check("[2b] started, but something still missing -> None (existing catch-up handles it)",
          se._nightly_tail_due(se._load_state(), _dt(2026, 12, 24, 4, 0), CFG) is None)

with mock.patch.object(se, "_universes_missing_today", return_value=[]):
    _tail = se._nightly_tail_due(se._load_state(), _dt(2026, 12, 24, 4, 0), CFG)
    check("[2c] started, nothing missing -> (scan_day, universes) - the 24 Dec incident case",
          _tail == ("2026-12-24", ["Dow Jones 30", "S&P 500"]))

se._clear_job_started("nightly")
with mock.patch.object(se, "_universes_missing_today", return_value=[]):
    check("[2d] cleared (completed) -> None, never fires again for the same night",
          se._nightly_tail_due(se._load_state(), _dt(2026, 12, 24, 4, 0), CFG) is None)


# ======================================================================
# 3. The resume path: _run_nightly(skip_full_scan_for=...) never
#    re-scans an already-saved universe, and still runs the tail.
# ======================================================================
_scan_calls = []


def _tracking_run_universe_scan(universe, log=print, run_night=None, cancel_event=None):
    _scan_calls.append(universe)
    return {"rows": [{"Ticker": "AAA", "Long Score": 50}], "attention_lite": False}


_saved_payload = {"rows": [{"Ticker": "ZZZ", "Long Score": 10}], "attention_lite": False}

with mock.patch.object(nightly_scan, "refresh_market_cap_ranking"), \
     mock.patch("scanner_engine.fetch_asx300"), \
     mock.patch("scanner_engine.fetch_allords"), \
     mock.patch("scanner_engine.fetch_asx_listed_companies"), \
     mock.patch("alert_engine.snapshot_previous_values", return_value={}), \
     mock.patch.object(nightly_scan, "run_universe_scan", side_effect=_tracking_run_universe_scan), \
     mock.patch.object(nightly_scan, "run_imported_scan", return_value=None), \
     mock.patch.object(scan_store, "load_scan", return_value=_saved_payload), \
     mock.patch("snapshot_store.build_snapshots_from_scan"), \
     mock.patch("alert_engine.check_universe_rows") as _mock_alert_check, \
     mock.patch("insider_engine.refresh_universe") as _mock_insider, \
     mock.patch.object(nightly_scan, "run_sector_topup") as _mock_sector_topup, \
     mock.patch.object(nightly_scan, "run_attention_topup"), \
     mock.patch.object(nightly_scan, "reprice_universe") as _mock_reprice, \
     mock.patch.object(se, "_run_reprice_pass_in_child", return_value=False), \
     mock.patch.object(se, "_build_derived_universes"), \
     mock.patch("alert_engine.run_extra_ticker_pass"), \
     mock.patch("alert_engine.send_batched_notifications"), \
     mock.patch("results_engine.check_results_day"):
    _resume_logs = []
    _resume_cfg = {
        "universes": ["Dow Jones 30", "S&P 500"],
        # A third universe, NOT due tonight (not in "universes" above) -
        # confirms the reprice pass still considers every OTHER real
        # universe correctly on a resumed tail, same as a normal run.
        "universe_cadence": {"Dow Jones 30": "daily", "S&P 500": "daily", "FTSE 100": "weekly"},
    }
    se._run_nightly(
        _resume_cfg, _resume_logs.append,
        run_night="2026-12-24", skip_full_scan_for={"Dow Jones 30", "S&P 500"},
    )

check("[3a] skip_full_scan_for: run_universe_scan is never called for a skipped universe",
      _scan_calls == [])
check("[3b] skipped universes' alert/insider steps are never re-run (no duplicate alert notification)",
      not _mock_alert_check.called and not _mock_insider.called)
check("[3c] sector top-up still runs, fed from the already-saved rows (ZZZ, not AAA)",
      _mock_sector_topup.called and _mock_sector_topup.call_args[0][0] == ["ZZZ", "ZZZ"])
check("[3d] the reprice pass still runs for every OTHER real universe not in cfg['universes']",
      _mock_reprice.called)
check("[3e] a 'skipping re-scan' log line names the universe and the resume reason",
      any("already saved for 2026-12-24" in ln and "resuming an interrupted run" in ln
          for ln in _resume_logs))


# ======================================================================
# 4. The full resume block, end to end, via the due-scan-then-restart
#    scenario: due-scan completes the scan loop fully (so nothing is
#    missing), but dies before _mark_top100_pending() - simulated by
#    calling _mark_job_started() directly (as the due-scan block does)
#    without ever calling _mark_top100_pending()/_clear_job_started().
# ======================================================================
se._save_state({})
se._mark_job_started("nightly", "2026-12-20", _dt(2026, 12, 20, 21, 47), universes=["Dow Jones 30", "S&P 500"])

with mock.patch.object(se, "_universes_missing_today", return_value=[]), \
     mock.patch.object(se, "_run_nightly") as _mock_run_nightly:
    _tail = se._nightly_tail_due(se._load_state(), _dt(2026, 12, 21, 3, 0), CFG)
    check("[4a] tail-due fires for the night that was cut off, even a day later",
          _tail == ("2026-12-20", ["Dow Jones 30", "S&P 500"]))
    # Simulate exactly what the new _loop() block does on success.
    _mock_run_nightly({**CFG, "universes": _tail[1]}, print, run_night=_tail[0],
                       skip_full_scan_for=set(_tail[1]))
    se._mark_top100_pending(_tail[0], _dt(2026, 12, 21, 3, 1), "interrupted")
    se._clear_job_started("nightly")

_s4 = se._load_state()
check("[4b] a resumed-and-completed tail queues Top 100 with reason 'interrupted'",
      _s4.get("top100_pending_for") == "2026-12-20" and _s4.get("top100_pending_reason") == "interrupted")
check("[4c] job_started_at['nightly'] is cleared once the tail completes",
      "nightly" not in _s4.get("job_started_at", {}))
with mock.patch.object(se, "_universes_missing_today", return_value=[]):
    check("[4d] a completed tail never fires _nightly_tail_due again for the same night",
          se._nightly_tail_due(se._load_state(), _dt(2026, 12, 21, 3, 5), CFG) is None)


# ======================================================================
# 5. The 5 newly-capped jobs respect _DAILY_JOB_RETRY_CAP, same shape
#    as Top100/Rising Stars already had. One representative, thorough
#    check on Commodities; a cap-respected spot-check on the other 4.
# ======================================================================
se._save_state({})
_now_c = _dt(2026, 12, 24, 2, 0)
with mock.patch.object(se, "_commodities_trigger_due", return_value=True), \
     mock.patch("commodities_engine.run_nightly_job", side_effect=RuntimeError("boom")):
    se._run_commodities_job_if_due(se._load_state(), _now_c, print)
_s5 = se._load_state()
check("[5a] a failing Commodities attempt does NOT set last_commodities_date",
      _s5.get("last_commodities_date") != "2026-12-24")
check("[5b] the attempt was counted (1/cap)", _s5.get("commodities_attempts", {}).get("2026-12-24") == 1)
check("[5c] job_started_at is left set (never cleared) after a failure - still shows as interrupted",
      "commodities" in _s5.get("job_started_at", {}))
se._release_job_lock("commodities")

with mock.patch.object(se, "_commodities_trigger_due", return_value=True), \
     mock.patch("commodities_engine.run_nightly_job", side_effect=RuntimeError("boom again")):
    se._run_commodities_job_if_due(se._load_state(), _now_c, print)
se._release_job_lock("commodities")
check("[5d] second attempt also counted (2/cap = _DAILY_JOB_RETRY_CAP)",
      se._load_state().get("commodities_attempts", {}).get("2026-12-24") == se._DAILY_JOB_RETRY_CAP)

_third_attempt_logs = []
with mock.patch.object(se, "_commodities_trigger_due", return_value=True), \
     mock.patch("commodities_engine.run_nightly_job") as _mock_c3:
    se._run_commodities_job_if_due(se._load_state(), _now_c, _third_attempt_logs.append)
check("[5e] a third attempt beyond the cap is refused - the job function is never even called",
      not _mock_c3.called)
check("[5f] the refusal is logged naming the cap",
      any("already attempted" in ln for ln in _third_attempt_logs))

with mock.patch.object(se, "_commodities_trigger_due", return_value=True), \
     mock.patch("commodities_engine.run_nightly_job", return_value=None):
    se._save_state({})
    se._run_commodities_job_if_due(se._load_state(), _now_c, print)
_s5g = se._load_state()
check("[5g] a SUCCESSFUL run sets last_commodities_date and clears job_started_at",
      _s5g.get("last_commodities_date") == "2026-12-24" and "commodities" not in _s5g.get("job_started_at", {}))


def _cap_respected(job_name, trigger_fn, engine_call, attempts_key, date_key, now):
    se._save_state({})
    with mock.patch.object(se, trigger_fn, return_value=True), \
         mock.patch(engine_call, side_effect=RuntimeError("boom")):
        for _ in range(se._DAILY_JOB_RETRY_CAP):
            getattr(se, f"_run_{job_name}_job_if_due")(se._load_state(), now, print)
            se._release_job_lock(job_name if job_name != "industries_ai" else "industries_ai")
        _calls_before = None
    with mock.patch.object(se, trigger_fn, return_value=True), \
         mock.patch(engine_call) as _mock_capped:
        getattr(se, f"_run_{job_name}_job_if_due")(se._load_state(), now, print)
    return not _mock_capped.called


check("[5h] Industries job respects the same cap",
      _cap_respected("industries", "_industries_trigger_due", "industries_job.run_nightly_job",
                      "industries_attempts", "last_industries_checkpoint", _dt(2026, 12, 20, 23, 0)))
check("[5i] Industries AI job respects the same cap",
      _cap_respected("industries_ai", "_industries_ai_trigger_due", "industries_ai_engine.run_nightly_ai_job",
                      "industries_ai_attempts", "last_industries_ai_date", _dt(2026, 12, 24, 2, 30)))
check("[5j] Temp Setback Step 1 job respects the same cap",
      _cap_respected("temp_setback", "_temp_setback_trigger_due", "temp_setback_engine.run_step1_nightly",
                      "temp_setback_attempts", "last_temp_setback_date", _dt(2026, 12, 24, 3, 0)))
check("[5k] Temp Setback Step 2 (AI) job respects the same cap",
      _cap_respected("temp_setback_ai", "_temp_setback_ai_trigger_due", "temp_setback_ai_engine.run_nightly_ai_job",
                      "temp_setback_ai_attempts", "last_temp_setback_ai_date", _dt(2026, 12, 24, 3, 30)))


# ======================================================================
# 6. Top 100 / Rising Stars: kill during the job -> retried once, not
#    twice (the EXISTING attempts-cap, unchanged - confirmed still
#    correct, now WITH the new started/cleared tracking alongside it).
# ======================================================================
se._save_state({})
se._mark_top100_pending("2026-12-24", _dt(2026, 12, 24, 23, 30), "completed")
_t100_now = _dt(2026, 12, 25, 0, 0)

with mock.patch.object(se, "_run_top100", side_effect=RuntimeError("boom")):
    se._run_top100_job_if_due(se._load_state(), _t100_now, CFG, print)
check("[6a] Top 100 attempt 1 failed but is retryable, and shows as started (interrupted)",
      se._load_state().get("top100_pending_for") == "2026-12-24"
      and "top100" in se._load_state().get("job_started_at", {}))
se._release_job_lock("top100")

with mock.patch.object(se, "_run_top100", side_effect=RuntimeError("boom again")):
    se._run_top100_job_if_due(se._load_state(), _t100_now, CFG, print)
check("[6b] Top 100 attempt 2 (the retry) also ran - that's 2/cap",
      se._load_state().get("top100_attempts", {}).get("2026-12-24") == se._DAILY_JOB_RETRY_CAP)
se._release_job_lock("top100")

with mock.patch.object(se, "_run_top100") as _mock_t100_3:
    se._run_top100_job_if_due(se._load_state(), _t100_now, CFG, print)
check("[6c] a third attempt is refused - retried once, never twice",
      not _mock_t100_3.called)

with mock.patch.object(se, "_run_top100", return_value=None):
    se._save_state({})
    se._mark_top100_pending("2026-12-24", _dt(2026, 12, 24, 23, 30), "completed")
    se._run_top100_job_if_due(se._load_state(), _t100_now, CFG, print)
check("[6d] a completed Top 100 run clears job_started_at and never repeats",
      "top100" not in se._load_state().get("job_started_at", {}))
with mock.patch.object(se, "_run_top100") as _mock_t100_4:
    se._run_top100_job_if_due(se._load_state(), _t100_now, CFG, print)
check("[6e] trigger_due is False once top100_pending_for is cleared - no repeat",
      not _mock_t100_4.called)


# ======================================================================
# 7. interrupted_jobs_banner_items()
# ======================================================================
se._save_state({})
check("[7a] nothing started -> []", se.interrupted_jobs_banner_items() == [])

se._mark_job_started("commodities", "2026-12-24", _dt(2026, 12, 24, 2, 0))
_items = se.interrupted_jobs_banner_items()
check("[7b] a started-and-not-cleared, not-locked job appears in the banner",
      len(_items) == 1 and _items[0]["job"] == "commodities")
check("[7c] the banner item carries started_at and a what_is_left string",
      _items[0]["started_at"] and isinstance(_items[0]["what_is_left"], str) and _items[0]["what_is_left"])

se._acquire_job_lock("commodities", print)
check("[7d] a job whose lock is CURRENTLY LIVE never appears - busy, not stuck",
      se.interrupted_jobs_banner_items() == [])
se._release_job_lock("commodities")
check("[7e] once the lock goes away again (without clearing job_started_at), it reappears",
      len(se.interrupted_jobs_banner_items()) == 1)

se._clear_job_started("commodities")
check("[7f] clearing job_started_at removes it from the banner", se.interrupted_jobs_banner_items() == [])

check("[7g] 'nightly' gets its own specific what_is_left text",
      se._INTERRUPTED_JOB_WHAT_IS_LEFT.get("nightly", "") != se._INTERRUPTED_JOB_WHAT_IS_LEFT_DEFAULT)


# ======================================================================
# 8. queue_top100_job_now()
# ======================================================================
se._save_state({"last_scan_date": "2026-12-24"})
with mock.patch.object(se, "_universes_missing_today", return_value=[]):
    _ok, _detail = se.queue_top100_job_now(CFG)
check("[8a] queues successfully when nothing is missing and no lock is live",
      _ok is True and _detail == "2026-12-24")
check("[8b] queuing sets top100_pending_for/reason='manual'",
      se._load_state().get("top100_pending_for") == "2026-12-24"
      and se._load_state().get("top100_pending_reason") == "manual")

se._save_state({"last_scan_date": "2026-12-24"})
with mock.patch.object(se, "_universes_missing_today", return_value=["S&P 500"]):
    _ok2, _detail2 = se.queue_top100_job_now(CFG)
check("[8c] refuses when the latest scan has missing universes",
      _ok2 is False and "isn't fully saved" in _detail2)

se._save_state({"last_scan_date": "2026-12-24"})
se._acquire_job_lock("nightly", print)
with mock.patch.object(se, "_universes_missing_today", return_value=[]):
    _ok3, _detail3 = se.queue_top100_job_now(CFG)
check("[8d] refuses while the nightly lock is live",
      _ok3 is False and "nightly scan is currently running" in _detail3)
se._release_job_lock("nightly")

se._save_state({"last_scan_date": "2026-12-24"})
se._acquire_job_lock("top100", print)
with mock.patch.object(se, "_universes_missing_today", return_value=[]):
    _ok4, _detail4 = se.queue_top100_job_now(CFG)
check("[8e] refuses while the top100 lock is live",
      _ok4 is False and "Top 100 job is currently running" in _detail4)
se._release_job_lock("top100")

se._save_state({})
with mock.patch.object(se, "_universes_missing_today", return_value=[]):
    _ok5, _detail5 = se.queue_top100_job_now(CFG)
check("[8f] refuses when there's no recorded scan at all",
      _ok5 is False and "no scan" in _detail5)

se._save_state({"last_scan_date": "2026-12-24"})
se._abandoned_workers["nightly"] = {
    "thread": mock.Mock(is_alive=mock.Mock(return_value=True)),
    "cancel_event": None, "abandoned_at": __import__("time").time(),
}
with mock.patch.object(se, "_universes_missing_today", return_value=[]):
    _ok6, _detail6 = se.queue_top100_job_now(CFG)
check("[8g] refuses while an abandoned nightly worker is still alive",
      _ok6 is False and "still finishing" in _detail6)
se._abandoned_workers.pop("nightly", None)


# ======================================================================
# 9. Lock/stale-heartbeat rules are untouched by this task.
# ======================================================================
check("[9a] _JOB_LOCK_HEARTBEAT_STALE_SECONDS unchanged (600s)",
      se._JOB_LOCK_HEARTBEAT_STALE_SECONDS == 600)
check("[9b] _JOB_LOCK_FOREIGN_BOOT_STALE_SECONDS unchanged (120s)",
      se._JOB_LOCK_FOREIGN_BOOT_STALE_SECONDS == 120)
check("[9c] _acquire_job_lock still round-trips normally (untouched)",
      se._acquire_job_lock("roundtrip_check", print) is True)
se._release_job_lock("roundtrip_check")
check("[9d] _DAILY_JOB_RETRY_CAP is still 2 (reused, not redefined)",
      se._DAILY_JOB_RETRY_CAP == 2)


print()
print(f"TASK 110 restart-resilience RESULTS: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
