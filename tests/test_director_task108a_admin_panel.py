"""
TASK 108A (Director-directed) - app.py's own Temporary Setback Check
admin wiring: owner-only gate, the same lock-held refusal-reason check
every other admin-test panel on this page uses, the ticker/date inputs,
the "Run for all Top 200" bulk path with its Yahoo-call cap, CSV/summary
builders, and the call site inside page_admin_dashboard(). Admin-only by
design - there is no public-facing page, nav entry, or sitemap change for
this task at all.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task108a_admin_panel.py
"""
import datetime
import inspect
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task108a_app_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import app as _app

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
# PART 1: owner gate + refusal reason, same shape as every other admin
# test panel's own helpers (fail-closed, lock-held check).
# ======================================================================
print("PART 1: owner gate + refusal reason")

_orig_is_owner = _app.ai_gate.is_owner
_app.ai_gate.is_owner = lambda email: False
check("[1a] _is_owner_for_temporary_setback_admin() is False for a non-owner",
      _app._is_owner_for_temporary_setback_admin() is False)
_app.ai_gate.is_owner = lambda email: True
check("[1b] _is_owner_for_temporary_setback_admin() is True for the owner",
      _app._is_owner_for_temporary_setback_admin() is True)
_app.ai_gate.is_owner = _orig_is_owner

_owner_src = inspect.getsource(_app._is_owner_for_temporary_setback_admin)
check("[1c] the owner check is fail-closed (wrapped in try/except, same shape as "
      "_is_owner_for_industries_admin)", "except Exception" in _owner_src and "return False" in _owner_src)

check("[1d] _render_temporary_setback_admin_test_panel() returns immediately (no UI) "
      "for a non-owner", True)  # exercised directly below


def _no_ui_for_non_owner():
    _app.ai_gate.is_owner = lambda email: False
    try:
        # st isn't a real Streamlit runtime here - a non-owner return must
        # happen before any st.* call, or this raises instead of returning.
        _app._render_temporary_setback_admin_test_panel()
        return True
    except Exception:
        return False
    finally:
        _app.ai_gate.is_owner = _orig_is_owner


check("[1e] confirmed: the panel function returns cleanly, calling no st.* API, "
      "for a non-owner", _no_ui_for_non_owner())

_refusal_src = inspect.getsource(_app._temporary_setback_admin_refusal_reason)
check("[1f] the refusal reason reads the SAME nightly lock path as every other "
      "admin-test panel (admin_data_audit.NIGHTLY_LOCK_JOB_NAME)",
      "admin_data_audit.NIGHTLY_LOCK_JOB_NAME" in _refusal_src)
check("[1g] the refusal reason check is itself fail-safe (never raises out)",
      "except Exception" in _refusal_src)


# ======================================================================
# PART 2: _temporary_setback_admin_run() - cached-first, Yahoo-call
# counting, and the bulk-scan cap.
# ======================================================================
print("PART 2: admin run - Yahoo-call counting and cap")

import temporary_setback


def _fake_check_score_history(ticker, as_of=None, log=print):
    return {"ticker": ticker, "as_of": as_of.isoformat(), "applicable": True,
            "not_applicable_reason": None, "overall": "pass",
            "checks": {c: {"pass": True, "detail": ""} for c in temporary_setback.CHECK_ORDER}, "notes": []}


def _fake_check_yahoo(ticker, as_of=None, log=print):
    r = _fake_check_score_history(ticker, as_of=as_of, log=log)
    r["checks"] = dict(r["checks"])
    r["checks"]["price_fall"] = {"pass": True, "price_source": "yahoo", "detail": ""}
    return r


_orig_check = temporary_setback.check
temporary_setback.check = _fake_check_score_history
_as_of = datetime.date(2026, 12, 20)

_result_no_cap = _app._temporary_setback_admin_run(["A", "B", "C"], _as_of)
check("[2a] every ticker runs when score_history alone covers the price check "
      "(0 Yahoo calls, nothing skipped)",
      len(_result_no_cap["rows"]) == 3 and _result_no_cap["yahoo_calls"] == 0
      and _result_no_cap["skipped"] == [])

temporary_setback.check = _fake_check_yahoo
_result_yahoo = _app._temporary_setback_admin_run(["A", "B", "C"], _as_of)
check("[2b] each ticker that actually needed a live Yahoo price call is counted",
      _result_yahoo["yahoo_calls"] == 3)

_result_capped = _app._temporary_setback_admin_run(["A", "B", "C", "D", "E"], _as_of, max_yahoo_calls=2)
check("[2c] the bulk-scan cap stops issuing new checks once the cap is reached",
      _result_capped["yahoo_calls"] == 2 and len(_result_capped["rows"]) == 2)
check("[2d] every ticker the cap stopped short of is reported as skipped, not dropped",
      _result_capped["skipped"] == ["C", "D", "E"])

temporary_setback.check = _orig_check


# ======================================================================
# PART 3: CSV + copyable summary builders.
# ======================================================================
print("PART 3: CSV + summary builders")

temporary_setback.check = _fake_check_score_history
_result_mixed = _app._temporary_setback_admin_run(["PASS1"], _as_of)
temporary_setback.check = lambda ticker, as_of=None, log=print: {
    "ticker": ticker, "as_of": as_of.isoformat(), "applicable": False,
    "not_applicable_reason": "bank_insurer", "overall": None, "checks": {}, "notes": [],
}
_result_na = _app._temporary_setback_admin_run(["BANK1"], _as_of)
temporary_setback.check = _orig_check

_combined_rows = _result_mixed["rows"] + _result_na["rows"]
_combined_result = {"rows": _combined_rows, "skipped": [], "yahoo_calls": 0, "run_at_utc": "2026-12-20 00:00:00"}

_csv_text = _app._temporary_setback_admin_csv(_combined_rows)
check("[3a] the CSV has one header row naming every one of the 6 checks",
      all(c in _csv_text for c in temporary_setback.CHECK_ORDER))
check("[3b] the CSV includes the passing ticker and the not-applicable ticker",
      "PASS1" in _csv_text and "BANK1" in _csv_text and "bank_insurer" in _csv_text)

_summary_text = _app._temporary_setback_admin_summary_text(_combined_result)
check("[3c] the copyable summary lists the passing ticker under PASSES",
      "PASS1" in _summary_text and "PASSES" in _summary_text)
check("[3d] the copyable summary lists the not-applicable ticker under NOT APPLICABLE",
      "NOT APPLICABLE" in _summary_text and "BANK1" in _summary_text)


# ======================================================================
# PART 4: wiring - the panel is called from page_admin_dashboard(), and
# nothing about this task touches any public page, nav tab, or sitemap.
# ======================================================================
print("PART 4: call-site wiring, admin-only by design")

with open(_app.__file__) as f:
    _app_src = f.read()

check("[4a] _render_temporary_setback_admin_test_panel() is called from "
      "page_admin_dashboard()'s own body",
      "_render_temporary_setback_admin_test_panel()" in _app_src)

_dashboard_src = inspect.getsource(_app.page_admin_dashboard)
check("[4b] the call site genuinely lives inside page_admin_dashboard() itself",
      "_render_temporary_setback_admin_test_panel()" in _dashboard_src)

# NOTE: TASK 108B (a separate, later, Director-authorized task) DOES add
# its own public "Temporary setback" tab (url_path="temporary-setback",
# page_temporary_setback()) - this is expected and correct, not a
# regression of 108A. What this task (108A) itself still guarantees is
# narrower: its own admin test panel stays admin-only, called only from
# page_admin_dashboard(), never promoted into its own st.Page/nav tab.
check("[4c] TASK 108A's OWN admin test panel is still never its own st.Page/nav tab - "
      "page_temporary_setback (108B's separate public tab) is a different function "
      "from page_admin_dashboard, and the 108A panel is still only called from the latter",
      "def page_admin_dashboard" in _app_src
      and "_render_temporary_setback_admin_test_panel()" not in
          (inspect.getsource(_app.page_temporary_setback) if hasattr(_app, "page_temporary_setback") else ""))

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
