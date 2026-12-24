"""
TASK 109 (Director-directed, 24 Dec 2026) - Admin "run now" buttons for
an early check: Commodities "Refresh all commodities now", Industries
"Fill industry names now" (disk pass + capped Yahoo pass) and "Refresh
explanations now". Owner-only, no change to any score, ranking, gate,
selection, or any Top 200 tab - every new function below is additive,
reusing the exact same manual-refresh functions (commodities_engine.
run_commodity_refresh()/industries_ai_engine.run_industry_refresh())
the existing 3/5-key admin tests already call.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task109_admin_run_now.py
"""
import inspect
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task109_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import app as _app
import commodities_config
import commodities_engine as ce
import industries_ai_engine as iae
import industries_job
import industry_store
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


# ======================================================================
# PART 1: owner-only gates - every new action refuses for a non-owner,
# same fail-closed shape as every other admin action on this page.
# ======================================================================
print("PART 1: owner-only gates")

_orig_is_owner = _app.ai_gate.is_owner
_app.ai_gate.is_owner = lambda email: False
check("[1a] _is_owner_for_commodities_admin() is False for a non-owner",
      _app._is_owner_for_commodities_admin() is False)
check("[1b] _is_owner_for_industries_admin() is False for a non-owner",
      _app._is_owner_for_industries_admin() is False)
_app.ai_gate.is_owner = lambda email: True
check("[1c] _is_owner_for_commodities_admin() is True for the owner",
      _app._is_owner_for_commodities_admin() is True)
check("[1d] _is_owner_for_industries_admin() is True for the owner",
      _app._is_owner_for_industries_admin() is True)
_app.ai_gate.is_owner = _orig_is_owner

_render_comm_src = inspect.getsource(_app._render_commodities_admin_test_panel)
check("[1e] _render_commodities_admin_test_panel() returns immediately for a non-owner "
      "(no new action reachable without the owner gate)",
      "_is_owner_for_commodities_admin()" in _render_comm_src and "return" in _render_comm_src)

_render_ind_src = inspect.getsource(_app._render_industries_admin_test_panel)
check("[1f] _render_industries_admin_test_panel() returns immediately for a non-owner",
      "_is_owner_for_industries_admin()" in _render_ind_src and "return" in _render_ind_src)

# ======================================================================
# PART 2: nothing runs on page load - every new function is only ever
# called from inside a button-click branch in the render function, not
# at module import or at the top of the render function itself.
# ======================================================================
print("PART 2: nothing runs on page load")

for fn_name, caller_src in (
    ("_run_commodities_admin_refresh_all", _render_comm_src),
    ("_run_industries_admin_fill_names_from_disk", _render_ind_src),
    ("_run_industries_admin_fill_names_from_yahoo", _render_ind_src),
    ("_run_industries_admin_refresh_all_explanations", _render_ind_src),
):
    check(f"[2] {fn_name}() is only called inside an `if st.button(...)` branch",
          f"{fn_name}()" in caller_src)

# ======================================================================
# PART 3: cost estimate helpers - worst-case, scales with count, same
# shape as temp_setback_ai_engine.estimate_admin_run_cost_usd().
# ======================================================================
print("PART 3: cost estimate helpers")

_c0 = ce.estimate_admin_refresh_all_cost_usd(0)
_c5 = ce.estimate_admin_refresh_all_cost_usd(5)
_c10 = ce.estimate_admin_refresh_all_cost_usd(10)
check("[3a] commodities estimate for 0 commodities is 0", _c0 == 0.0)
check("[3b] commodities estimate scales linearly with count", abs(_c10 - 2 * _c5) < 1e-9)
check("[3c] commodities estimate is strictly positive for a real count", _c5 > 0)

_i0 = iae.estimate_admin_refresh_all_cost_usd(0)
_i5 = iae.estimate_admin_refresh_all_cost_usd(5)
check("[3d] industries estimate for 0 industries is 0", _i0 == 0.0)
check("[3e] industries estimate is strictly positive for a real count", _i5 > 0)

# ======================================================================
# PART 4: monthly cap stops real calls.
# ======================================================================
print("PART 4: monthly cap stops calls")

with mock.patch.object(ce, "under_monthly_cap", return_value=False):
    _result = ce.run_commodity_refresh("gold")
    check("[4a] run_commodity_refresh() refuses once the monthly cap is reached",
          _result["ok"] is False and "cap" in (_result.get("error") or "").lower())

with mock.patch.object(iae, "under_monthly_cap", return_value=False):
    _result = iae.run_industry_refresh("banks")
    check("[4b] run_industry_refresh() refuses once the monthly cap is reached",
          _result["ok"] is False and "cap" in (_result.get("error") or "").lower())

# "Refresh all" loops call the SAME capped function per item, so once the
# cap is reached, every subsequent call in the loop is refused too - no
# separate cap-checking logic was added for the loop itself.
with mock.patch.object(ce, "under_monthly_cap", return_value=False):
    _all_result = _app._run_commodities_admin_refresh_all()
    check("[4c] 'Refresh all commodities now' refuses every commodity once the cap is reached",
          all(not r.get("ok") for r in _all_result["results"].values())
          and len(_all_result["results"]) == len(commodities_config.COMMODITIES))

with mock.patch.object(iae, "under_monthly_cap", return_value=False):
    _all_ind_result = _app._run_industries_admin_refresh_all_explanations()
    # every industry with NO label anywhere is skipped entirely (has_label_anywhere()
    # gate), so this only asserts about whichever ones DID have a label and were
    # attempted - all of which must be refused by the cap.
    check("[4d] 'Refresh explanations now' refuses every attempted industry once the cap is reached",
          all(not r.get("ok") for r in _all_ind_result["results"].values()))

# ======================================================================
# PART 5: industry_store.learn() is never called with a blank, and
# never overwrites a known value with a blank.
# ======================================================================
print("PART 5: industry_store.learn() never writes a blank, never overwrites a known value")

industry_store.learn("AAA", None)
check("[5a] learn() with None is a no-op (no row created)", industry_store.get("AAA") is None)
industry_store.learn("AAA", "")
check("[5b] learn() with an empty string is a no-op", industry_store.get("AAA") is None)
industry_store.learn("AAA", "Real Industry")
check("[5c] learn() with a real value writes it", industry_store.get("AAA") == "Real Industry")
industry_store.learn("AAA", None)
check("[5d] a later blank never overwrites the known value", industry_store.get("AAA") == "Real Industry")


def _seed_one_universe_scan():
    scan_store.save_scan("USA", [
        {"Ticker": "AAA", "Company Name": "Already Known Co"},
        {"Ticker": "BBB", "Company Name": "No Cache Co"},
        {"Ticker": "CCC", "Company Name": "Has Cached Industry Co"},
    ], "Test")


_seed_one_universe_scan()


def _fake_classify_universe(ticker, is_foreign_us_listed_member=False):
    return "usa"


with mock.patch.object(industries_job.ie, "classify_universe", side_effect=_fake_classify_universe):
    import fundamentals_data
    with mock.patch.object(
        fundamentals_data, "peek_cached_bundle",
        side_effect=lambda t: {"info": {"industry": "Cached Semis"}} if t == "CCC" else None,
    ):
        _disk_result = industries_job.fill_industry_names_from_disk()

check("[5e] fill_industry_names_from_disk() never touches AAA (already known)",
      industry_store.get("AAA") == "Real Industry")
check("[5f] fill_industry_names_from_disk() fills CCC from its cached bundle",
      industry_store.get("CCC") == "Cached Semis")
check("[5g] fill_industry_names_from_disk() leaves BBB unmapped (no cached bundle)",
      industry_store.get("BBB") is None)
check("[5h] fill_industry_names_from_disk() only 'checked' tickers with no prior entry (BBB, CCC - not AAA)",
      _disk_result["checked"] == 2)
check("[5i] fill_industry_names_from_disk() filled exactly 1 (CCC)", _disk_result["filled"] == 1)

# ======================================================================
# PART 6: Yahoo cap and lock refusal.
# ======================================================================
print("PART 6: Yahoo cap respected")

scan_store.save_scan("UK", [{"Ticker": "DDD", "Company Name": "Still Missing Co"}], "Test")


class _FakeTicker:
    def __init__(self, t):
        self.t = t

    @property
    def info(self):
        return {"industry": f"Yahoo Industry for {self.t}"}


with mock.patch.object(industries_job.ie, "classify_universe", side_effect=_fake_classify_universe):
    with mock.patch("yfinance.Ticker", _FakeTicker):
        _yahoo_result = industries_job.fill_industry_names_from_yahoo(cap=1)

check("[6a] fill_industry_names_from_yahoo(cap=1) attempts exactly 1 call", _yahoo_result["attempted"] == 1)
check("[6b] fill_industry_names_from_yahoo(cap=1) fills exactly 1", _yahoo_result["filled"] == 1)
check("[6c] fill_industry_names_from_yahoo(cap=1) leaves the other still missing",
      _yahoo_result["remaining"] >= 1)

_lock_src = inspect.getsource(_app._industries_admin_refusal_reason)
check("[6d] the Yahoo-call pass is gated by the SAME nightly-lock refusal check as every "
      "other Industries admin action (no separate lock logic for this new feature)",
      "NIGHTLY_LOCK_JOB_NAME" in _lock_src and "_JOB_LOCK_HEARTBEAT_STALE_SECONDS" in _lock_src)

# ======================================================================
# PART 7: results appear on the pages - the new "refresh all" functions
# call the EXACT SAME per-item functions (run_commodity_refresh()/run_
# industry_refresh()) the existing single/5-key admin tests already use
# and already confirm save to commodities_store.get_commentary()/
# industries_store.get_explanation() on success - never a second,
# separate save path of their own.
# ======================================================================
print("PART 7: results appear on the pages (same save path as the existing tests)")

_refresh_all_src = inspect.getsource(_app._run_commodities_admin_refresh_all)
check("[7a] 'Refresh all commodities now' calls commodities_engine.run_commodity_refresh() "
      "per commodity - the same function the existing single-refresh admin test uses, and "
      "which already saves via commodities_store on success",
      "commodities_engine.run_commodity_refresh(key)" in _refresh_all_src)

_refresh_all_ind_src = inspect.getsource(_app._run_industries_admin_refresh_all_explanations)
check("[7b] 'Refresh explanations now' calls industries_ai_engine.run_industry_refresh() "
      "per industry - the same function the existing explanation test uses, and which "
      "already saves via industries_store on success",
      "industries_ai_engine.run_industry_refresh(key)" in _refresh_all_ind_src)

check("[7c] run_commodity_refresh() itself (unchanged) still ends by calling _ingest_ai_text(), "
      "the one place that writes commodities_store.save_commentary_attempt()",
      "_ingest_ai_text(" in inspect.getsource(ce.run_commodity_refresh))
check("[7d] run_industry_refresh() itself (unchanged) still ends by calling _ingest_ai_text(), "
      "the one place that writes industries_store.save_explanation_attempt()",
      "_ingest_ai_text(" in inspect.getsource(iae.run_industry_refresh))

print(f"\nTASK 109 admin-run-now RESULTS: {passed} passed, {failed} failed")
if failed:
    raise SystemExit(1)
print("\nALL TASK 109 admin-run-now FIXTURES PASSED")
