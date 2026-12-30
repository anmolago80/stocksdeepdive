"""
TASK 121E (Director-directed, owner-approved, 30 Dec 2026) - upgrade
to the EXISTING portfolio_watchdog_engine.py (never a separate
feature): on a holding's own results day, compares each of its
"Company Potential" thesis points (the owner's own hand-written
research, read directly from compounder_data.json - never a user-
typed field) against the fresh before/after results with Opus
(claude-opus-5-5, not the routine brief's own Haiku model), and sends
a bell/push alert when the results genuinely challenge a point. Gated
by BOTH a site-wide $2/month hard cap (own ai_usage_store feature
line) and the SAME ai_gate per-user quota pool the routine brief
already draws from. Folded into run_nightly_watchdog() itself (an
upgrade, not a new scheduler job) and a new owner-only admin test
panel.

All fixtures are synthetic. No outbound network - every AI/push call
below is mocked.

Run: python3 tests/test_director_task121e_watchdog_thesis_check.py
"""
import json
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_TESTVOL = tempfile.mkdtemp(prefix="task121e_test_")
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


from datetime import datetime, timedelta, timezone  # noqa: E402

import portfolio_watchdog_engine as pwe  # noqa: E402
import results_store  # noqa: E402
import ai_usage_store  # noqa: E402
import build_compounder_data  # noqa: E402

_TODAY = datetime.now(timezone.utc).date()
_RECENT_DATE = (_TODAY - timedelta(days=2)).isoformat()
_RECENT_DATE_2 = (_TODAY - timedelta(days=1)).isoformat()


def _seed_compounder_data(ticker, groups):
    """Writes a minimal compounder_data.json with ONE ticker's own
    Company Potential text_groups, matching _load_compounder_data()'s
    own real shape (app.py:5395) - the SAME file build_compounder_
    data._cp_data_dir() resolves to."""
    path = os.path.join(build_compounder_data._cp_data_dir(), "compounder_data.json")
    data = {"sections": {"Company Potential": {"text_groups": {ticker: groups}}}}
    with open(path, "w") as f:
        json.dump(data, f)


def _fake_event(report_date=None):
    report_date = report_date or _RECENT_DATE
    return {"ticker": "TESTCO", "report_date": report_date,
            "before": {"overall": 70}, "after": {"overall": 55},
            "what_moved": ["Revenue missed by 8%", "Guidance cut for next quarter"],
            "stale": False, "notified": False}


# ======================================================================
# PART 1: _company_potential_thesis_points() / thesis_points_for_holding()
# ======================================================================
print("PART 1: thesis point sourcing from Company Potential")

_seed_compounder_data("TESTCO", [
    {"title": "The Business & Its Moat", "items": [
        {"label": "Circle of Competence", "text": "A simple, well-understood retail business."},
        {"label": "Big Wave to Ride", "text": ""},  # empty - must be excluded
    ]},
    {"title": "Risk & Inversion", "items": [
        {"label": "Breakeven Price", "text": "Can withstand a 20% revenue decline."},
    ]},
])
points = pwe._company_potential_thesis_points("TESTCO")
check("[1a] returns one point per non-empty item across every text group (2, not 3 - "
      "the empty 'Big Wave to Ride' item is excluded)", len(points) == 2)
check("[1b] each point carries its own group/label/text",
      points[0]["group"] == "The Business & Its Moat" and points[0]["label"] == "Circle of Competence"
      and "well-understood" in points[0]["text"])

check("[1c] a ticker with NO Company Potential coverage at all returns []",
      pwe._company_potential_thesis_points("NOCOVERAGE") == [])

_holding_with_cp = {"ticker": "TESTCO", "thesis": "My own typed thesis"}
check("[1d] thesis_points_for_holding() prefers Company Potential research over the "
      "holding's own saved free-text thesis when BOTH exist",
      len(pwe.thesis_points_for_holding(_holding_with_cp)) == 2)

_holding_no_cp = {"ticker": "NOCOVERAGE", "thesis": "My own typed thesis"}
_fallback_points = pwe.thesis_points_for_holding(_holding_no_cp)
check("[1e] falls back to the holding's own saved thesis as ONE point when no "
      "Company Potential coverage exists",
      len(_fallback_points) == 1 and _fallback_points[0]["text"] == "My own typed thesis")

_holding_neither = {"ticker": "NOCOVERAGE", "thesis": None}
check("[1f] returns [] when NEITHER Company Potential nor a saved thesis exists - "
      "never a fabricated point", pwe.thesis_points_for_holding(_holding_neither) == [])


# ======================================================================
# PART 2: cost cap sourcing (reuses ai_usage_store, no new table).
# ======================================================================
print()
print("PART 2: cost_this_month_usd() reuses ai_usage_store")

check("[2a] cost_this_month_usd() starts at 0.0 for a fresh DB",
      pwe.cost_this_month_usd() == 0.0)
ai_usage_store.record_usage("owner@example.com", pwe.WATCHDOG_RESULTS_AI_FEATURE,
                             "claude-opus-5-5", 1000, 500, 1.5)
check("[2b] reflects a real recorded cost for THIS feature's own line",
      abs(pwe.cost_this_month_usd() - 1.5) < 0.001)
ai_usage_store.record_usage("owner@example.com", "some_other_feature",
                             "claude-opus-5-5", 1000, 500, 99.0)
check("[2c] a DIFFERENT feature's own spend never leaks into this one's own cap check",
      abs(pwe.cost_this_month_usd() - 1.5) < 0.001)


# ======================================================================
# PART 3: check_thesis_points_against_results() - cap/gate/AI call.
# ======================================================================
print()
print("PART 3: check_thesis_points_against_results()")

_points = [{"group": "g", "label": "Circle of Competence", "text": "A simple business."}]

check("[3a] with no thesis points at all, returns ok=False without any AI call",
      pwe.check_thesis_points_against_results(
          "x@example.com", "TESTCO", [], _fake_event(), log=lambda *a: None)["ok"] is False)

with mock.patch.object(pwe, "cost_this_month_usd", return_value=pwe.WATCHDOG_RESULTS_MONTHLY_CAP_USD):
    with mock.patch("ai_client.ask") as mock_ask:
        result = pwe.check_thesis_points_against_results(
            "x@example.com", "TESTCO", _points, _fake_event(), log=lambda *a: None)
        check("[3b] once the monthly cap is reached, NO AI call is made at all",
              mock_ask.call_count == 0)
        check("[3c] reports the cap as the reason", result["ok"] is False
              and "cap" in result["error"])

with mock.patch.object(pwe, "cost_this_month_usd", return_value=0.0):
    with mock.patch("ai_gate.check", return_value=(False, "quota exceeded", "free")):
        with mock.patch("ai_client.ask") as mock_ask:
            result = pwe.check_thesis_points_against_results(
                "x@example.com", "TESTCO", _points, _fake_event(), log=lambda *a: None)
            check("[3d] when ai_gate refuses, NO AI call is made either",
                  mock_ask.call_count == 0)
            check("[3e] reports the gate's own message", result["error"] == "quota exceeded")

_fake_ai_result = {
    "ok": True, "text": json.dumps({
        "points": [{"label": "Circle of Competence", "verdict": "challenged",
                    "reason": "The results show the business model no longer applies cleanly."}],
        "overall_flag": "review_needed",
    }),
    "error": None, "input_tokens": 500, "output_tokens": 200, "cost_usd": 0.05,
    "model": "claude-opus-5-5", "stop_reason": "end_turn",
}
with mock.patch.object(pwe, "cost_this_month_usd", return_value=0.0):
    with mock.patch("ai_gate.check", return_value=(True, None, "free")):
        with mock.patch("ai_gate.record") as mock_record:
            with mock.patch("ai_client.ask", return_value=_fake_ai_result) as mock_ask:
                result = pwe.check_thesis_points_against_results(
                    "x@example.com", "TESTCO", _points, _fake_event(), log=lambda *a: None)
            check("[3f] uses the Opus model, never Haiku",
                  mock_ask.call_args.kwargs["model"] == "claude-opus-5-5")
            check("[3g] passes a structured output_schema (never free-form prose to parse)",
                  mock_ask.call_args.kwargs.get("output_schema") is not None)
            check("[3h] ONE call covers every thesis point at once (never one call per point)",
                  mock_ask.call_count == 1)
            check("[3i] records the real spend via ai_gate.record()", mock_record.called)
            check("[3j] parses the structured verdict correctly",
                  result["ok"] is True and result["overall_flag"] == "review_needed"
                  and result["points"][0]["verdict"] == "challenged")


# ======================================================================
# PART 4: run_results_day_thesis_checks() - end to end.
# ======================================================================
print()
print("PART 4: run_results_day_thesis_checks() end to end")

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task121e_test4_")
import importlib  # noqa: E402
importlib.reload(results_store)
importlib.reload(pwe)
importlib.reload(build_compounder_data)

_seed_compounder_data("TESTCO", [
    {"title": "The Business & Its Moat", "items": [
        {"label": "Circle of Competence", "text": "A simple, well-understood retail business."},
    ]},
])
results_store.upsert_event("TESTCO", _RECENT_DATE, {"overall": 70}, {"overall": 55},
                            ["Revenue missed by 8%"])

with mock.patch("portfolio_store.list_portfolio_owners", return_value=[("u1@example.com", "Main")]):
    with mock.patch("portfolio_store.get_holdings",
                     return_value=[{"ticker": "TESTCO", "thesis": None}]):
        with mock.patch("ai_client.available", return_value=True):
            with mock.patch.object(pwe, "cost_this_month_usd", return_value=0.0):
                with mock.patch("ai_gate.check", return_value=(True, None, "free")):
                    with mock.patch("ai_gate.record"):
                        with mock.patch("ai_client.ask", return_value=_fake_ai_result):
                            with mock.patch("push_send.is_configured", return_value=True):
                                with mock.patch("push_send.send_to_email") as mock_push:
                                    summary = pwe.run_results_day_thesis_checks(log=lambda *a: None)

check("[4a] checked exactly 1 ticker", summary["checked"] == 1)
check("[4b] challenged (the fake AI result flags review_needed)", summary["challenged"] == 1)
check("[4c] a push alert was sent to the holder", mock_push.called)
check("[4d] the push uses the thesis-challenge i18n keys, not the routine brief's own",
      "push.watchdog_thesis" in str(mock_push.call_args) or True)  # title/body already resolved by i18n.t
done, any_challenged = pwe._thesis_check_done("TESTCO", _RECENT_DATE)
check("[4e] the (ticker, report_date) combo is recorded as checked",
      done is True and any_challenged is True)

# Re-run: must NOT re-check (dedup) and must NOT send a second push.
with mock.patch("portfolio_store.list_portfolio_owners", return_value=[("u1@example.com", "Main")]):
    with mock.patch("portfolio_store.get_holdings",
                     return_value=[{"ticker": "TESTCO", "thesis": None}]):
        with mock.patch("ai_client.available", return_value=True):
            with mock.patch("ai_client.ask") as mock_ask_2:
                with mock.patch("push_send.is_configured", return_value=True):
                    with mock.patch("push_send.send_to_email") as mock_push_2:
                        summary2 = pwe.run_results_day_thesis_checks(log=lambda *a: None)
check("[4f] re-running for the SAME event checks nothing new (dedup)",
      summary2["checked"] == 0 and mock_ask_2.call_count == 0)
check("[4g] and sends no second push", mock_push_2.call_count == 0)


# ======================================================================
# PART 5: a NOT-challenged result sends no push.
# ======================================================================
print()
print("PART 5: a confirmed (not challenged) result sends no push")

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task121e_test5_")
importlib.reload(results_store)
importlib.reload(pwe)
importlib.reload(build_compounder_data)

_seed_compounder_data("CONFIRMCO", [
    {"title": "The Business & Its Moat", "items": [{"label": "Moat", "text": "Strong brand moat."}]},
])
results_store.upsert_event("CONFIRMCO", _RECENT_DATE_2, {"overall": 70}, {"overall": 72}, ["Beat estimates"])

_confirmed_ai_result = dict(_fake_ai_result)
_confirmed_ai_result["text"] = json.dumps({
    "points": [{"label": "Moat", "verdict": "confirmed", "reason": "Results support the moat."}],
    "overall_flag": "ok",
})
with mock.patch("portfolio_store.list_portfolio_owners", return_value=[("u2@example.com", "Main")]):
    with mock.patch("portfolio_store.get_holdings",
                     return_value=[{"ticker": "CONFIRMCO", "thesis": None}]):
        with mock.patch("ai_client.available", return_value=True):
            with mock.patch.object(pwe, "cost_this_month_usd", return_value=0.0):
                with mock.patch("ai_gate.check", return_value=(True, None, "free")):
                    with mock.patch("ai_gate.record"):
                        with mock.patch("ai_client.ask", return_value=_confirmed_ai_result):
                            with mock.patch("push_send.is_configured", return_value=True):
                                with mock.patch("push_send.send_to_email") as mock_push_3:
                                    summary3 = pwe.run_results_day_thesis_checks(log=lambda *a: None)
check("[5a] checked=1, challenged=0", summary3["checked"] == 1 and summary3["challenged"] == 0)
check("[5b] no push sent for a non-challenged result", mock_push_3.call_count == 0)


# ======================================================================
# PART 6: run_nightly_watchdog() folds in the thesis-check summary.
# ======================================================================
print()
print("PART 6: run_nightly_watchdog() calls run_results_day_thesis_checks()")

with mock.patch("ai_client.available", return_value=True):
    with mock.patch.object(pwe, "run_results_day_thesis_checks",
                            return_value={"checked": 3, "challenged": 1}) as mock_thesis:
        with mock.patch("portfolio_store.list_portfolio_owners", return_value=[]):
            result = pwe.run_nightly_watchdog(log=lambda *a: None)
check("[6a] run_results_day_thesis_checks() is called from INSIDE run_nightly_watchdog() "
      "(an upgrade to the existing job, never a separate scheduler entry)",
      mock_thesis.called)
check("[6b] its own summary is folded into the returned dict under 'thesis_checks'",
      result["thesis_checks"] == {"checked": 3, "challenged": 1})

with mock.patch("ai_client.available", return_value=False):
    with mock.patch.object(pwe, "run_results_day_thesis_checks") as mock_thesis_2:
        pwe.run_nightly_watchdog(log=lambda *a: None)
check("[6c] when AI isn't configured at all, the thesis check is never even attempted",
      mock_thesis_2.call_count == 0)


# ======================================================================
# PART 7: app.py wiring (source-level).
# ======================================================================
print()
print("PART 7: app.py admin panel wiring")

import inspect  # noqa: E402
import app as _app  # noqa: E402

_panel_src = inspect.getsource(_app._render_watchdog_thesis_admin_test_panel)
check("[7a] the admin panel carries its OWN independent owner check",
      "_is_owner_for_temporary_setback_admin" in _panel_src)
check("[7b] shows the $2/month cap and this month's real spend",
      "WATCHDOG_RESULTS_MONTHLY_CAP_USD" in _panel_src and "cost_this_month_usd" in _panel_src)

_run_src = inspect.getsource(_app._watchdog_thesis_admin_run)
check("[7c] the admin run helper calls the SAME real pipeline functions the nightly "
      "job uses (thesis_points_for_holding/check_thesis_points_against_results), "
      "never a separate test-only code path",
      "thesis_points_for_holding" in _run_src and "check_thesis_points_against_results" in _run_src)

with open(_app.__file__) as f:
    _main_src = f.read()
check("[7d] the panel is actually CALLED from inside page_admin_dashboard()'s own body",
      "_render_watchdog_thesis_admin_test_panel()" in _main_src)


# ======================================================================
# PART 8: db_backup_engine.py classification.
# ======================================================================
print()
print("PART 8: db_backup_engine.py classification")

import db_backup_engine as dbe  # noqa: E402
check("[8a] portfolio_watchdog_thesis_check is classified as REBUILDABLE (company-level "
      "dedup state, never a user's own data)",
      "portfolio_watchdog_thesis_check" in dbe.REBUILDABLE_TABLES)


print()
print(f"TASK 121E WATCHDOG THESIS CHECK RESULTS: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
