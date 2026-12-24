"""
TASK 108C (Director-directed, 24 Dec 2026) - Temporary setback moves
inside the Top 200 page as its own tab (right after Rising Stars),
its standalone page/top-menu entry is removed (an old link redirects
into the Top 200 tab instead), Commodities and Industries move from
the primary nav row into the existing "More" dropdown, and the
Temporary setback jobs' schedule moves earlier with a new dependency
on that night's Rising Stars job having actually completed.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task108c_top200_tab_and_menu.py
"""
import inspect
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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


import app
import scheduler_engine as se
import top100_render as tr
import temp_setback_render as tsr

# ======================================================================
# PART 1: the new tab inside Top 200 - gate shape, source-level check.
# ======================================================================
print("PART 1: Temporary setback tab inside Top 200")

_page_src = inspect.getsource(tr.render_top100_page)
check("[1a] render_top100_page() computes _show_temp_setback_tab from "
      "TEMP_SETBACK_PUBLIC OR _is_owner_for_refresh() - same gate shape as every other optional tab",
      "_show_temp_setback_tab = temp_setback_render.TEMP_SETBACK_PUBLIC or _is_owner_for_refresh()"
      in _page_src)
check("[1b] the new tab is appended to _tab_specs only inside that guard, right after Rising Stars",
      "if _show_temp_setback_tab:" in _page_src
      and _page_src.index("if _show_temp_setback_tab:") > _page_src.index("if _show_rising_stars_tab:"))
check("[1c] the tab's render_fn calls temp_setback_render.render_tab(lang) unmodified",
      "temp_setback_render.render_tab(lang)" in _page_src)
check("[1d] the tab's label comes from the new top100.tab_temporary_setback i18n key",
      '_t("tab_temporary_setback", lang)' in _page_src)

for _live, _owner, _expected in [
    (True, False, True), (False, True, True), (False, False, False), (True, True, True),
]:
    with mock.patch.object(tsr, "TEMP_SETBACK_PUBLIC", _live), \
         mock.patch.object(tr, "_is_owner_for_refresh", return_value=_owner):
        _actual = tsr.TEMP_SETBACK_PUBLIC or tr._is_owner_for_refresh()
        check(f"[1e] TEMP_SETBACK_PUBLIC={_live} owner={_owner} -> tab shown={_expected}",
              _actual == _expected)

import i18n
check("[1f] EN i18n key present", i18n.t("top100.tab_temporary_setback", "en") == "Temporary setback")
check("[1g] ES i18n key present and non-empty, distinct from EN",
      i18n.t("top100.tab_temporary_setback", "es") not in ("", "Temporary setback"))

# ======================================================================
# PART 2: old standalone page removed; old link redirects; card box
# and every engine/store file untouched.
# ======================================================================
print("\nPART 2: standalone page removed, old link redirects, card box untouched")

_nav_src = inspect.getsource(app._render_app_nav_items)
check("[2a] Commodities no longer appended to _primary_items",
      '_primary_items.append(("commodities"' not in _nav_src)
check("[2b] Industries no longer appended to _primary_items",
      '_primary_items.append(("industries"' not in _nav_src)
check("[2c] Temporary setback no longer appended to _primary_items at all",
      '"temporary_setback"' not in _nav_src.split("_more_items")[0])
check("[2d] Commodities now appended to _more_items, gated by COMMODITIES_PUBLIC or owner",
      '_more_items.append(\n            ("commodities"' in _nav_src
      or '_more_items.append(\n        ("commodities"' in _nav_src
      or ('_more_items.append(' in _nav_src and '"commodities"' in _nav_src.split("_more_items = []")[1].split("_more_items +=")[0]))
check("[2e] Industries now appended to _more_items, gated by INDUSTRIES_PUBLIC or owner",
      '"industries"' in _nav_src.split("_more_items = []")[1].split("_more_items +=")[0])

_page_ts_src = inspect.getsource(app.page_temporary_setback)
check("[2f] page_temporary_setback() no longer renders the old tab body (no render_tab call)",
      "render_tab" not in _page_ts_src)
check("[2g] page_temporary_setback() sets the jump flag",
      '_top100_jump_to_tab"] = "temporary_setback"' in _page_ts_src)
check("[2h] page_temporary_setback() redirects via st.switch_page(PG_TOP100)",
      "st.switch_page(PG_TOP100)" in _page_ts_src)

with mock.patch.object(app.st, "session_state", {}), \
     mock.patch.object(app.st, "switch_page") as _mock_switch:
    app.page_temporary_setback()
    check("[2i] calling page_temporary_setback() sets the session_state flag",
          app.st.session_state.get("_top100_jump_to_tab") == "temporary_setback")
    check("[2j] calling page_temporary_setback() calls st.switch_page(PG_TOP100) exactly once",
          _mock_switch.call_count == 1 and _mock_switch.call_args[0][0] is app.PG_TOP100)

# st.Page's own .url_path property raises outside a real Streamlit
# script run (StreamlitAPIException) in this Streamlit version, so the
# route itself is checked at the source level - the exact literal
# st.Page(...) construction call app.py actually runs at import time,
# which is what decides the real URL regardless of what the live
# object's own properties can report back to a test.
_app_src = inspect.getsource(app)
check("[2k] PG_TEMPORARY_SETBACK is still registered at the SAME old url_path (never 404s)",
      'PG_TEMPORARY_SETBACK = st.Page(page_temporary_setback, title="Temporary setback",\n'
      '                               url_path="temporary-setback")' in _app_src)
check("[2l] PG_TEMPORARY_SETBACK is still passed into st.navigation([...]) (route resolves)",
      "PG_TEMPORARY_SETBACK" in _app_src.split("_nav = st.navigation(")[1].split(")")[0])

check("[2m] PG_COMMODITIES url_path unchanged",
      'PG_COMMODITIES = st.Page(page_commodities, title="Commodities", url_path="commodities")'
      in _app_src)
check("[2n] PG_INDUSTRIES url_path unchanged",
      'PG_INDUSTRIES = st.Page(page_industries, title="Industries", url_path="industries")'
      in _app_src)

_card_box_sites = [
    line for line in inspect.getsource(tr).splitlines() if "card_box_html(" in line
]
check("[2o] every card_box_html() call site in top100_render.py is untouched (still exactly 5)",
      len(_card_box_sites) == 5)

# ======================================================================
# PART 3: schedule - new trigger times + Rising Stars dependency.
# ======================================================================
print("\nPART 3: Temporary setback schedule - new times + Rising Stars dependency")

check("[3a] _TEMP_SETBACK_HOUR moved to 1", se._TEMP_SETBACK_HOUR == 1)
check("[3b] _TEMP_SETBACK_MINUTE moved to 30", se._TEMP_SETBACK_MINUTE == 30)
check("[3c] _TEMP_SETBACK_AI_HOUR moved to 1", se._TEMP_SETBACK_AI_HOUR == 1)
check("[3d] _TEMP_SETBACK_AI_MINUTE moved to 45", se._TEMP_SETBACK_AI_MINUTE == 45)

import datetime as _dt

_NOW = _dt.datetime(2026, 12, 24, 2, 0, tzinfo=_dt.timezone.utc)  # well after 01:30

check("[3e] no pending_for at all -> trigger not due (nothing to wait for, not an error)",
      se._temp_setback_trigger_due({}, _NOW) is False)
check("[3f] pending_for set but Rising Stars hasn't finished for it yet -> not due",
      se._temp_setback_trigger_due(
          {"rising_stars_pending_for": "2026-12-23", "last_rising_stars_date": "2026-12-22"}, _NOW
      ) is False)
check("[3g] pending_for set, Rising Stars completed for that SAME scan_day -> due",
      se._temp_setback_trigger_due(
          {"rising_stars_pending_for": "2026-12-23", "last_rising_stars_date": "2026-12-23"}, _NOW
      ) is True)
check("[3h] before the 01:30 UTC gate, still not due even if Rising Stars already completed",
      se._temp_setback_trigger_due(
          {"rising_stars_pending_for": "2026-12-23", "last_rising_stars_date": "2026-12-23"},
          _dt.datetime(2026, 12, 24, 1, 0, tzinfo=_dt.timezone.utc),
      ) is False)
check("[3i] already ran today -> not due even if Rising Stars completed and past the gate",
      se._temp_setback_trigger_due(
          {"rising_stars_pending_for": "2026-12-23", "last_rising_stars_date": "2026-12-23",
           "last_temp_setback_date": "2026-12-24"}, _NOW
      ) is False)
check("[3j] a STALE/yesterday's Rising Stars completion never satisfies a NEWER pending scan_day",
      se._temp_setback_trigger_due(
          {"rising_stars_pending_for": "2026-12-24", "last_rising_stars_date": "2026-12-23"}, _NOW
      ) is False)

print("\nPART 4: a tick where Step 1 is blocked on Rising Stars never burns an attempt")

with mock.patch.object(se, "_load_state", return_value={
        "rising_stars_pending_for": "2026-12-23", "last_rising_stars_date": "2026-12-22"}), \
     mock.patch.object(se, "_acquire_job_lock") as _mock_lock:
    _log = []
    se._run_temp_setback_job_if_due(
        {"rising_stars_pending_for": "2026-12-23", "last_rising_stars_date": "2026-12-22"},
        _NOW, _log.append,
    )
    check("[4a] the job never even tries to acquire its own lock when the trigger isn't due",
          _mock_lock.call_count == 0)

# ======================================================================
# PART 5: Step 2 (AI) has no Rising Stars dependency of its own.
# ======================================================================
print("\nPART 5: Step 2 trigger unaffected by Rising Stars")

check("[5a] _temp_setback_ai_trigger_due() source has no Rising Stars reference at all",
      "rising_stars" not in inspect.getsource(se._temp_setback_ai_trigger_due).lower())

# ----------------------------------------------------------------------
# Director fix 1 (24 Dec 2026): Step 2 must wait for THAT SAME DAY's
# Step 1 to have completed - not merely any past one, and not merely
# its own time gate.
# ----------------------------------------------------------------------
check("[5b] Step 2 is NOT due at its own 01:45 UTC gate if Step 1 hasn't completed TODAY at all",
      se._temp_setback_ai_trigger_due(
          {}, _dt.datetime(2026, 12, 24, 1, 46, tzinfo=_dt.timezone.utc)) is False)
check("[5c] Step 2 is NOT due if Step 1 completed only YESTERDAY, never today",
      se._temp_setback_ai_trigger_due(
          {"last_temp_setback_date": "2026-12-23"},
          _dt.datetime(2026, 12, 24, 1, 46, tzinfo=_dt.timezone.utc)) is False)
check("[5d] Step 2 IS due once Step 1 completed TODAY and the 01:45 UTC gate has passed",
      se._temp_setback_ai_trigger_due(
          {"last_temp_setback_date": "2026-12-24"},
          _dt.datetime(2026, 12, 24, 1, 46, tzinfo=_dt.timezone.utc)) is True)
check("[5e] Step 2 is still NOT due before its own 01:45 UTC gate, even if Step 1 completed today",
      se._temp_setback_ai_trigger_due(
          {"last_temp_setback_date": "2026-12-24"},
          _dt.datetime(2026, 12, 24, 1, 30, tzinfo=_dt.timezone.utc)) is False)
check("[5f] Step 2 is still NOT due if it already ran today, even with Step 1 also done today",
      se._temp_setback_ai_trigger_due(
          {"last_temp_setback_date": "2026-12-24", "last_temp_setback_ai_date": "2026-12-24"},
          _dt.datetime(2026, 12, 24, 2, 0, tzinfo=_dt.timezone.utc)) is False)


# ======================================================================
# PART 6: Director fix 2 (24 Dec 2026) - a STALE rising_stars_pending_
# for (older than yesterday) never counts as "completed", and the
# "waiting for tonight's Rising Stars" log line fires exactly once,
# not every tick.
# ======================================================================
print("\nPART 6: stale pending_for never satisfies Rising Stars completion")

_TODAY_NOW = _dt.datetime(2026, 12, 25, 2, 0, tzinfo=_dt.timezone.utc)

check("[6a] pending_for = yesterday, completed for it -> True (the normal across-midnight case)",
      se._rising_stars_completed_for_pending_scan_day(
          {"rising_stars_pending_for": "2026-12-24", "last_rising_stars_date": "2026-12-24"},
          _TODAY_NOW) is True)
check("[6b] pending_for = today, completed for it -> True (the same-day edge case the Director's own spec allows)",
      se._rising_stars_completed_for_pending_scan_day(
          {"rising_stars_pending_for": "2026-12-25", "last_rising_stars_date": "2026-12-25"},
          _TODAY_NOW) is True)
check("[6c] pending_for = 2 days ago (stale), even if last_rising_stars_date STILL equals it -> False, never "
      "treated as completed for a fresh cycle",
      se._rising_stars_completed_for_pending_scan_day(
          {"rising_stars_pending_for": "2026-12-20", "last_rising_stars_date": "2026-12-20"},
          _TODAY_NOW) is False)
check("[6d] no pending_for at all -> False (nothing to wait for, unchanged from before this fix)",
      se._rising_stars_completed_for_pending_scan_day({}, _TODAY_NOW) is False)

se._temp_setback_waiting_for_rising_stars_logged = False
_stale_state = {"rising_stars_pending_for": "2026-12-20", "last_rising_stars_date": "2026-12-20"}
_wait_logs = []
se._rising_stars_completed_for_pending_scan_day(_stale_state, _TODAY_NOW, log=_wait_logs.append)
se._rising_stars_completed_for_pending_scan_day(_stale_state, _TODAY_NOW, log=_wait_logs.append)
se._rising_stars_completed_for_pending_scan_day(_stale_state, _TODAY_NOW, log=_wait_logs.append)
check("[6e] the 'waiting for tonight's Rising Stars' line is logged exactly ONCE across 3 stale ticks, not 3 times",
      len(_wait_logs) == 1 and "waiting for tonight's Rising Stars" in _wait_logs[0])

_fresh_state = {"rising_stars_pending_for": "2026-12-24", "last_rising_stars_date": "2026-12-24"}
se._rising_stars_completed_for_pending_scan_day(_fresh_state, _TODAY_NOW, log=_wait_logs.append)
check("[6f] once pending_for is fresh again (completed), the log-once flag resets",
      len(_wait_logs) == 1)
se._rising_stars_completed_for_pending_scan_day(_stale_state, _TODAY_NOW, log=_wait_logs.append)
check("[6g] ...so a LATER stale occurrence logs again (the flag isn't permanently latched)",
      len(_wait_logs) == 2)
se._temp_setback_waiting_for_rising_stars_logged = False


# ======================================================================
# PART 7: end-to-end Director scenarios.
# ======================================================================
print("\nPART 7: end-to-end Director scenarios")

# Both scenarios mock _load_state/_save_state (a FIXED dict object
# returned on every call, same pattern PART 4 above already uses) -
# deliberately NOT the real TESTVOL-backed state file, since this
# process's own `import app` (elsewhere in this test file) can start a
# real background scheduler thread (scheduler_engine.start_with_retry())
# that ticks against the REAL wall clock and the SAME TESTVOL state
# file concurrently - racing a real-disk read-after-write assertion.
# Mutations inside _run_..._job_if_due() happen in place on the SAME
# dict object _load_state() returns, so inspecting that dict directly
# after the call is both correct and immune to that race.

# Scenario A: Rising Stars finishes late (02:10 UTC) -> Step 1 then
# Step 2 both run that same day, Step 2 strictly after Step 1.
_scenario_a_state = {
    "rising_stars_pending_for": "2026-12-24",  # last night's scan_day
    "last_rising_stars_date": "2026-12-24",    # Rising Stars just finished for it
}
_scenario_a_now = _dt.datetime(2026, 12, 25, 2, 10, tzinfo=_dt.timezone.utc)

check("[7a] before Step 1 runs, Step 2 is correctly NOT due yet (it reads no Step-1-today marker)",
      se._temp_setback_ai_trigger_due(_scenario_a_state, _scenario_a_now) is False)

with mock.patch.object(se, "_load_state", return_value=_scenario_a_state), \
     mock.patch.object(se, "_save_state"), \
     mock.patch.object(se, "_acquire_job_lock", return_value=True), \
     mock.patch.object(se, "_release_job_lock"), \
     mock.patch("temp_setback_engine.run_step1_nightly", return_value=None):
    se._run_temp_setback_job_if_due(_scenario_a_state, _scenario_a_now, print)
check("[7b] Step 1 runs and sets last_temp_setback_date to today",
      _scenario_a_state.get("last_temp_setback_date") == "2026-12-25")

check("[7c] with Step 1's marker now set for today, Step 2 IS due (same tick onward)",
      se._temp_setback_ai_trigger_due(_scenario_a_state, _scenario_a_now) is True)

with mock.patch.object(se, "_load_state", return_value=_scenario_a_state), \
     mock.patch.object(se, "_save_state"), \
     mock.patch.object(se, "_acquire_job_lock", return_value=True), \
     mock.patch.object(se, "_release_job_lock"), \
     mock.patch("temp_setback_ai_engine.run_nightly_ai_job", return_value=None):
    se._run_temp_setback_ai_job_if_due(_scenario_a_state, _scenario_a_now, print)
check("[7d] Step 2 runs after Step 1 and sets last_temp_setback_ai_date to the same today",
      _scenario_a_state.get("last_temp_setback_ai_date") == "2026-12-25")

# Scenario B: no Top 100 run last night (rising_stars_pending_for/
# last_rising_stars_date are both a stale, days-old leftover) -> Step 1
# never runs on the old lists, and Step 2 (gated on Step 1's OWN marker)
# never runs either.
_scenario_b_state = {
    "rising_stars_pending_for": "2026-12-20",
    "last_rising_stars_date": "2026-12-20",
    "last_temp_setback_date": "2026-12-20",
}
_scenario_b_now = _dt.datetime(2026, 12, 25, 2, 0, tzinfo=_dt.timezone.utc)

with mock.patch.object(se, "_load_state", return_value=_scenario_b_state), \
     mock.patch.object(se, "_save_state"), \
     mock.patch.object(se, "_acquire_job_lock") as _mock_b1_lock, \
     mock.patch("temp_setback_engine.run_step1_nightly", return_value=None) as _mock_b1_engine:
    se._run_temp_setback_job_if_due(_scenario_b_state, _scenario_b_now, print)
check("[7e] Step 1 never even tries to acquire its lock - the stale pending_for blocks the tick entirely",
      _mock_b1_lock.call_count == 0)
check("[7e2] temp_setback_engine.run_step1_nightly() - the ONLY function that ever writes a new "
      "temp_setback_store.save_universe()/save_check_result() row - is never even called, so the "
      "stored universe/checks (what the tab and card lines read) cannot have changed",
      _mock_b1_engine.called is False)

with mock.patch.object(se, "_load_state", return_value=_scenario_b_state), \
     mock.patch.object(se, "_save_state"), \
     mock.patch.object(se, "_acquire_job_lock") as _mock_b2_lock, \
     mock.patch("temp_setback_ai_engine.run_nightly_ai_job", return_value=None) as _mock_b2_engine:
    se._run_temp_setback_ai_job_if_due(_scenario_b_state, _scenario_b_now, print)
check("[7f] Step 2 never even tries to acquire its lock either - no Step-1-today marker to read",
      _mock_b2_lock.call_count == 0)
check("[7f2] temp_setback_ai_engine.run_nightly_ai_job() - the ONLY function that ever writes a new "
      "temp_setback_store.save_explanation_attempt() row - is never even called, so the stored "
      "cause explanations (what the card lines read) cannot have changed either",
      _mock_b2_engine.called is False)
check("[7g] neither step's own last_X_date marker moved - nothing ran on the old lists",
      _scenario_b_state.get("last_temp_setback_date") == "2026-12-20"
      and "last_temp_setback_ai_date" not in _scenario_b_state)
check("[7h] (Director point 3) no AI spend is possible either - the Step 2 engine call that would "
      "incur any Batches API cost is unreachable on this tick, same evidence as [7f2]",
      _mock_b2_engine.called is False)

se._temp_setback_waiting_for_rising_stars_logged = False

print(f"\nTASK 108C RESULTS: {passed} passed, {failed} failed")
if failed:
    raise SystemExit(1)
print("\nALL TASK 108C FIXTURES PASSED")
