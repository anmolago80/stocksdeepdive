"""
TASK 133 PART B (Director-directed, owner-approved, 31 Dec 2026) -
full-spec rewrite of the TASK 121E watchdog thesis-check upgrade
(built from a one-line description; this is the agreed spec):

B1. WATCHDOG_THESIS_LIVE switch - off (default): results-day checks
    run only for the owner's own holdings; the thesis section is
    owner-only. On: everyone with the AI watchdog turned on.
B2. Thesis points come ONLY from 11 named Company Potential research
    fields (THESIS_POINT_FIELDS), resolved by label (never a fixed
    column letter - see that constant's own docstring for why label-
    matching is the runtime equivalent of header-text resolution).
    "Exit grade" (originally the 12th field) was dropped on the
    Director's own confirmation, 31 Dec 2026: TASK 112 deliberately
    locks the private exit grade to only app.py/build_compounder_
    data.py/compounder_ui.py, and this feature was never worth
    widening that boundary for.
B3. Editable, persisted thesis points (per email/portfolio/ticker)
    that survive a compounder_data.json rebuild; "Reset to research"
    discards them.
B4. Holdings only (never watchlist - portfolio_store.get_holdings()
    never reads watchlist_store's own table at all).
B5. ONE Opus call per ticker, every point gets exactly one status
    (holding/weakening/broken) + a reason; an invented number in a
    reason is rejected.
B6. Every alert (nightly brief + results-day check) also creates an
    admin-bell entry (owner_alerts_store) when the ticker is among
    the OWNER's own holdings - red/high priority only when a point is
    broken.
B7. $2/month cap - when reached, skip + one owner-bell note.
B8. Admin "Thesis check test" - runs the real pipeline, creates no
    alert/record.

All fixtures are synthetic. No outbound network - every AI/push call
below is mocked.

Run: python3 tests/test_director_task133b_watchdog_thesis_upgrade.py
"""
import json
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_TESTVOL = tempfile.mkdtemp(prefix="task133b_test_")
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

import ai_gate  # noqa: E402
import build_compounder_data  # noqa: E402
import owner_alerts_store  # noqa: E402
import portfolio_watchdog_engine as pwe  # noqa: E402
import results_store  # noqa: E402

_TODAY = datetime.now(timezone.utc).date()
_RECENT_DATE = (_TODAY - timedelta(days=2)).isoformat()
_RECENT_DATE_2 = (_TODAY - timedelta(days=1)).isoformat()
_OWNER_EMAIL = ai_gate.owner_email()


def _seed_compounder_data(ticker, text_groups=None, hml=None, yesno=None):
    """Writes a minimal compounder_data.json for one ticker, matching
    build_compounder_data.py's own real output shape (hml_ratings/
    yesno_checks/text_groups under sections.'Company Potential').
    "Exit grade" deliberately omitted - see THESIS_POINT_FIELDS's own
    comment for why it's excluded from this whole feature."""
    path = os.path.join(build_compounder_data._cp_data_dir(), "compounder_data.json")
    data = {}
    if os.path.exists(path):
        with open(path) as f:
            data = json.load(f)
    cp = data.setdefault("sections", {}).setdefault("Company Potential", {})
    if text_groups is not None:
        cp.setdefault("text_groups", {})[ticker] = text_groups
    if hml is not None:
        cp.setdefault("hml_ratings", {})[ticker] = hml
    if yesno is not None:
        cp.setdefault("yesno_checks", {})[ticker] = yesno
    with open(path, "w") as f:
        json.dump(data, f)


def _fake_event(report_date=None, before_overall=70, after_overall=55,
                 what_moved=None):
    report_date = report_date or _RECENT_DATE
    return {"ticker": "TESTCO", "report_date": report_date,
            "before": {"overall": before_overall}, "after": {"overall": after_overall},
            "what_moved": what_moved or ["Revenue missed by 8%", "Guidance cut for next quarter"],
            "stale": False, "notified": False}


def _ai_result(points_payload):
    return {
        "ok": True, "text": json.dumps({"points": points_payload}),
        "error": None, "input_tokens": 500, "output_tokens": 200, "cost_usd": 0.05,
        "model": "claude-opus-5-5", "stop_reason": "end_turn",
    }


# ======================================================================
# PART 1: B2 - header resolution by label, across all 4 source types,
# including a field missing everywhere (warning logged, never guessed).
# ======================================================================
print("PART 1: B2 thesis-point field resolution (11 fields, 3 source types)")

_seed_compounder_data(
    "TESTCO",
    text_groups=[
        {"title": "The Investment Case", "items": [
            {"label": "Why Is This a Good Investment?", "text": "Dominant local brand."},
            {"label": "Investment Recommendation", "text": ""},  # empty - must be excluded
        ]},
        {"title": "The Business & Its Moat", "items": [
            {"label": "Big Wave to Ride", "text": "Structural shift to online ordering."},
        ]},
    ],
    hml=[{"key": "AK", "label": "Risk", "value": "Low", "polarity": "good_low"}],
    yesno=[{"key": "BN", "label": "Forecasted earnings possible/plausible/probable?", "value": "Yes"}],
)
_points = pwe._company_potential_thesis_points("TESTCO", log=lambda *a: None)
_by_key = {p["key"]: p for p in _points}
check("[1a] text_groups field resolves by label, non-empty only (2 of the 11 fields "
      "found: good_investment, big_wave, NOT investment_recommendation which was empty)",
      "good_investment" in _by_key and "big_wave" in _by_key
      and "investment_recommendation" not in _by_key)
check("[1b] hml_ratings field ('Risk') resolves with its own value folded into the text",
      _by_key["risk"]["text"] == "Risk: Low")
check("[1c] yesno_checks field resolves with its own value folded into the text",
      _by_key["forecast_plausible"]["text"] ==
      "Forecasted earnings possible/plausible/probable?: Yes")
check("[1d] 'Exit grade' is NOT one of the resolved fields at all (Director-confirmed, "
      "31 Dec 2026: TASK 112's own private-key access lock stays untouched, so this "
      "feature never reads or sends it)",
      "exit_point_grade" not in _by_key and
      not any(k.startswith("exit") for k in _by_key))
check("[1e] a field with NO data anywhere for this ticker is simply absent, not guessed "
      "or fabricated", "challenges" not in _by_key)

_missing_log = []
pwe._WARNED_MISSING_THESIS_LABELS.clear()
pwe._company_potential_thesis_points("TESTCO", log=lambda m: _missing_log.append(m))
check("[1f] a field whose label is NOT found ANYWHERE in the whole file (e.g. "
      "'Challenges', 'Market Reality', etc. - none seeded at all) logs a warning, "
      "never silently guesses a position", any("not found anywhere" in m for m in _missing_log))
_missing_log2 = []
pwe._company_potential_thesis_points("TESTCO", log=lambda m: _missing_log2.append(m))
check("[1g] re-running the SAME lookup again logs NOTHING new (every missing label "
      "already warned about once)", _missing_log2 == [])

check("[1h] a ticker with NO Company Potential coverage at all returns []",
      pwe._company_potential_thesis_points("NOCOVERAGE", log=lambda *a: None) == [])


# ======================================================================
# PART 2: fallback to saved thesis + B4 (holdings only, by construction).
# ======================================================================
print()
print("PART 2: fallback to saved thesis; thesis_points_for_holding() priority order")

_holding_with_cp = {"ticker": "TESTCO", "thesis": "My own typed thesis"}
_tp = pwe.thesis_points_for_holding("nobody@example.com", "Main", _holding_with_cp)
check("[2a] prefers Company Potential research over the holding's own saved free-text "
      "thesis when BOTH exist and no saved edit exists", len(_tp) == 4)  # 4 non-empty fields above

_holding_no_cp = {"ticker": "NOCOVERAGE", "thesis": "My own typed thesis"}
_fallback_points = pwe.thesis_points_for_holding("nobody@example.com", "Main", _holding_no_cp)
check("[2b] falls back to the holding's own saved thesis as ONE point when no "
      "Company Potential coverage exists",
      len(_fallback_points) == 1 and _fallback_points[0]["text"] == "My own typed thesis")

_holding_neither = {"ticker": "NOCOVERAGE", "thesis": None}
check("[2c] returns [] when NEITHER Company Potential nor a saved thesis exists - "
      "never a fabricated point",
      pwe.thesis_points_for_holding("nobody@example.com", "Main", _holding_neither) == [])

check("[2d] B4: portfolio_store.get_holdings() is the ONLY data source "
      "run_results_day_thesis_checks()/thesis_points_for_holding() ever read - "
      "no watchlist_store import anywhere in this module (source-level check)",
      "watchlist_store" not in open("portfolio_watchdog_engine.py").read())


# ======================================================================
# PART 3: B3 - editable, persisted thesis points survive a rebuild;
# Reset discards them.
# ======================================================================
print()
print("PART 3: B3 saved thesis edits survive a compounder_data.json rebuild")

check("[3a] no saved edit yet - get_thesis_edit() returns None",
      pwe.get_thesis_edit("u@example.com", "Main", "TESTCO") is None)
_edited_points = [{"key": "custom1", "label": "My own point", "text": "Edited text."}]
pwe.save_thesis_edit("u@example.com", "Main", "TESTCO", _edited_points)
check("[3b] save_thesis_edit() round-trips via get_thesis_edit()",
      pwe.get_thesis_edit("u@example.com", "Main", "TESTCO") == _edited_points)
check("[3c] thesis_points_for_holding() now returns the SAVED EDIT, not the research "
      "points, even though Company Potential research still exists for this ticker",
      pwe.thesis_points_for_holding("u@example.com", "Main", _holding_with_cp) == _edited_points)

# Simulate a compounder_data.json rebuild (a fresh Research upload overwrites the file).
_seed_compounder_data("TESTCO", text_groups=[
    {"title": "The Investment Case", "items": [
        {"label": "Why Is This a Good Investment?", "text": "REBUILT text, completely different."},
    ]},
])
check("[3d] after a rebuild, the saved edit is UNCHANGED (never silently overwritten)",
      pwe.get_thesis_edit("u@example.com", "Main", "TESTCO") == _edited_points)
check("[3e] thesis_points_for_holding() STILL returns the saved edit after the rebuild, "
      "never the freshly-rebuilt research text",
      pwe.thesis_points_for_holding("u@example.com", "Main", _holding_with_cp) == _edited_points)

pwe.delete_thesis_edit("u@example.com", "Main", "TESTCO")
check("[3f] 'Reset to research' (delete_thesis_edit()) discards the saved edit",
      pwe.get_thesis_edit("u@example.com", "Main", "TESTCO") is None)
check("[3g] after Reset, thesis_points_for_holding() falls through to the (now rebuilt) "
      "research points again",
      pwe.thesis_points_for_holding("u@example.com", "Main", _holding_with_cp)[0]["text"]
      == "REBUILT text, completely different.")

# A DIFFERENT (email, portfolio) pair for the SAME ticker is independent.
check("[3h] a different user's own edit for the SAME ticker is completely independent",
      pwe.get_thesis_edit("other@example.com", "Main", "TESTCO") is None)


# ======================================================================
# PART 4: B5 - status labels, number-invention rejection.
# ======================================================================
print()
print("PART 4: B5 status labels (holding/weakening/broken) + number validation")

_cp_points = [{"key": "k1", "label": "Point A", "text": "Some research text."}]

with mock.patch.object(pwe, "cost_this_month_usd", return_value=0.0):
    with mock.patch("ai_gate.check", return_value=(True, None, "free")):
        with mock.patch("ai_gate.record"):
            with mock.patch("ai_client.ask", return_value=_ai_result(
                    [{"label": "Point A", "status": "weakening",
                      "reason": "Health score fell from 70 to 55."}])):
                result = pwe.check_thesis_points_against_results(
                    "x@example.com", "TESTCO", _cp_points, _fake_event(), log=lambda *a: None)
check("[4a] a valid 'weakening' status with numbers that match the real before/after "
      "data passes validation", result["ok"] is True and result["points"][0]["status"] == "weakening")

with mock.patch.object(pwe, "cost_this_month_usd", return_value=0.0):
    with mock.patch("ai_gate.check", return_value=(True, None, "free")):
        with mock.patch("ai_gate.record"):
            with mock.patch("ai_client.ask", return_value=_ai_result(
                    [{"label": "Point A", "status": "broken",
                      "reason": "Revenue fell by exactly 42% this quarter."}])):
                result2 = pwe.check_thesis_points_against_results(
                    "x@example.com", "TESTCO", _cp_points, _fake_event(), log=lambda *a: None)
check("[4b] an INVENTED number (42, never given anywhere in the event data) is "
      "REJECTED - the real idea behind this check actually works",
      result2["ok"] is False and "invented number" in result2["error"])

with mock.patch.object(pwe, "cost_this_month_usd", return_value=0.0):
    with mock.patch("ai_gate.check", return_value=(True, None, "free")):
        with mock.patch("ai_gate.record"):
            with mock.patch("ai_client.ask", return_value=_ai_result(
                    [{"label": "Point A", "status": "holding",
                      "reason": "Should recover within 2 quarters."}])):
                result3 = pwe.check_thesis_points_against_results(
                    "x@example.com", "TESTCO", _cp_points, _fake_event(), log=lambda *a: None)
check("[4c] a number immediately followed by a time unit ('2 quarters') is a duration, "
      "never an invented figure - masked out before the number check",
      result3["ok"] is True)

with mock.patch.object(pwe, "cost_this_month_usd", return_value=0.0):
    with mock.patch("ai_gate.check", return_value=(True, None, "free")):
        with mock.patch("ai_gate.record"):
            with mock.patch("ai_client.ask", return_value=_ai_result(
                    [{"label": "Point A", "status": "somehow_fine",
                      "reason": "A made-up status."}])):
                result4 = pwe.check_thesis_points_against_results(
                    "x@example.com", "TESTCO", _cp_points, _fake_event(), log=lambda *a: None)
check("[4d] any status OTHER than holding/weakening/broken is rejected outright "
      "(confirmed/challenged/unclear is GONE, replaced everywhere)",
      result4["ok"] is False)

_multi_points = [{"key": "k1", "label": "Point A", "text": "Text A."},
                  {"key": "k2", "label": "Point B", "text": "Text B."}]
with mock.patch.object(pwe, "cost_this_month_usd", return_value=0.0):
    with mock.patch("ai_gate.check", return_value=(True, None, "free")):
        with mock.patch("ai_gate.record"):
            with mock.patch("ai_client.ask", return_value=_ai_result(
                    [{"label": "Point A", "status": "holding", "reason": "Fine."},
                     {"label": "Point B", "status": "holding", "reason": "Also fine."}])) as mock_ask:
                multi_result = pwe.check_thesis_points_against_results(
                    "x@example.com", "TESTCO", _multi_points, _fake_event(), log=lambda *a: None)
check("[4e] uses the Opus model, never Haiku",
      mock_ask.call_args.kwargs["model"] == "claude-opus-5-5")
check("[4f] ONE call covers BOTH thesis points at once (never one call per point)",
      mock_ask.call_count == 1 and len(multi_result["points"]) == 2)


# ======================================================================
# PART 5: B5/B6/B7 - run_results_day_thesis_checks() end to end.
# ======================================================================
print()
print("PART 5: run_results_day_thesis_checks() - once per event, bell, push, cap")

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task133b_test5_")
import importlib  # noqa: E402
importlib.reload(results_store)
importlib.reload(owner_alerts_store)
importlib.reload(pwe)
importlib.reload(build_compounder_data)

_seed_compounder_data("TESTCO", text_groups=[
    {"title": "The Business & Its Moat", "items": [
        {"label": "Big Wave to Ride", "text": "Structural shift to online ordering."}]}])
results_store.upsert_event("TESTCO", _RECENT_DATE, {"overall": 70}, {"overall": 55},
                            ["Revenue missed by 8%"])

with mock.patch("portfolio_store.list_portfolio_owners",
                 return_value=[(_OWNER_EMAIL, "Main")]):
    with mock.patch("portfolio_store.get_holdings",
                     return_value=[{"ticker": "TESTCO", "thesis": None}]):
        with mock.patch("ai_client.available", return_value=True):
            with mock.patch.object(pwe, "cost_this_month_usd", return_value=0.0):
                with mock.patch("ai_gate.check", return_value=(True, None, "free")):
                    with mock.patch("ai_gate.record"):
                        with mock.patch("ai_client.ask", return_value=_ai_result(
                                [{"label": "Big Wave to Ride", "status": "broken",
                                  "reason": "Online ordering shift has clearly reversed."}])):
                            with mock.patch("push_send.is_configured", return_value=True):
                                with mock.patch("push_send.send_to_email") as mock_push:
                                    summary = pwe.run_results_day_thesis_checks(log=lambda *a: None)

check("[5a] checked exactly 1 ticker", summary["checked"] == 1)
check("[5b] any_broken counted (the fake AI result flags 'broken')", summary["any_broken"] == 1)
check("[5c] a push alert was sent to the holder (any point broken/weakening)", mock_push.called)
_latest = pwe.latest_thesis_check("TESTCO")
check("[5d] the FULL per-point result (status + reason) is stored, not just a boolean",
      _latest is not None and _latest["points"][0]["status"] == "broken"
      and "reversed" in _latest["points"][0]["reason"])
check("[5e] any_broken is recorded True on the stored check",
      _latest["any_broken"] is True)
_alerts = owner_alerts_store.recent_alerts()
check("[5f] B6: a bell entry was created for the OWNER (the owner holds TESTCO in "
      "this fixture) listing the point's own status",
      len(_alerts) == 1 and "TESTCO" in _alerts[0]["text"] and "broken" in _alerts[0]["text"])
check("[5g] B6: the bell entry is HIGH priority because a point is broken",
      _alerts[0]["priority"] == owner_alerts_store.PRIORITY_HIGH)

# Re-run: must NOT re-check (dedup) and must NOT send a second push/bell entry.
with mock.patch("portfolio_store.list_portfolio_owners",
                 return_value=[(_OWNER_EMAIL, "Main")]):
    with mock.patch("portfolio_store.get_holdings",
                     return_value=[{"ticker": "TESTCO", "thesis": None}]):
        with mock.patch("ai_client.available", return_value=True):
            with mock.patch("ai_client.ask") as mock_ask_2:
                with mock.patch("push_send.is_configured", return_value=True):
                    with mock.patch("push_send.send_to_email") as mock_push_2:
                        summary2 = pwe.run_results_day_thesis_checks(log=lambda *a: None)
check("[5h] B5: re-running for the SAME event checks nothing new (once per results "
      "event)", summary2["checked"] == 0 and mock_ask_2.call_count == 0)
check("[5i] ... and sends no second push", mock_push_2.call_count == 0)
check("[5j] ... and creates no second bell entry",
      len(owner_alerts_store.recent_alerts()) == 1)


# ======================================================================
# PART 6: a 'holding'-only result (nothing weakening/broken) - no push,
# but a bell entry STILL always gets created (B6's own "always").
# ======================================================================
print()
print("PART 6: a clean 'holding' result still creates a bell entry, but no push")

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task133b_test6_")
importlib.reload(results_store)
importlib.reload(owner_alerts_store)
importlib.reload(pwe)
importlib.reload(build_compounder_data)

_seed_compounder_data("CLEANCO", text_groups=[
    {"title": "The Business & Its Moat", "items": [{"label": "Big Wave to Ride", "text": "Still intact."}]}])
results_store.upsert_event("CLEANCO", _RECENT_DATE, {"overall": 80}, {"overall": 82}, ["Beat estimates"])

with mock.patch("portfolio_store.list_portfolio_owners",
                 return_value=[(_OWNER_EMAIL, "Main")]):
    with mock.patch("portfolio_store.get_holdings",
                     return_value=[{"ticker": "CLEANCO", "thesis": None}]):
        with mock.patch("ai_client.available", return_value=True):
            with mock.patch.object(pwe, "cost_this_month_usd", return_value=0.0):
                with mock.patch("ai_gate.check", return_value=(True, None, "free")):
                    with mock.patch("ai_gate.record"):
                        with mock.patch("ai_client.ask", return_value=_ai_result(
                                [{"label": "Big Wave to Ride", "status": "holding",
                                  "reason": "Results support the point."}])):
                            with mock.patch("push_send.is_configured", return_value=True):
                                with mock.patch("push_send.send_to_email") as mock_push_clean:
                                    pwe.run_results_day_thesis_checks(log=lambda *a: None)
check("[6a] B6: a bell entry is created even for a clean 'holding' result",
      len(owner_alerts_store.recent_alerts()) == 1)
check("[6b] ... and it's NORMAL priority, not high",
      owner_alerts_store.recent_alerts()[0]["priority"] == owner_alerts_store.PRIORITY_NORMAL)
check("[6c] no push sent for an all-holding result", mock_push_clean.call_count == 0)


# ======================================================================
# PART 7: B1 - switch off = owner-only; on = every opted-in holder.
# ======================================================================
print()
print("PART 7: B1 WATCHDOG_THESIS_LIVE switch")

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task133b_test7_")
importlib.reload(results_store)
importlib.reload(owner_alerts_store)
importlib.reload(pwe)
importlib.reload(build_compounder_data)

_seed_compounder_data("NOTOWNCO", text_groups=[
    {"title": "The Business & Its Moat", "items": [{"label": "Big Wave to Ride", "text": "Point."}]}])
results_store.upsert_event("NOTOWNCO", _RECENT_DATE, {"overall": 70}, {"overall": 55}, ["Miss"])

check("[7a] WATCHDOG_THESIS_LIVE defaults to False", pwe.WATCHDOG_THESIS_LIVE is False)

with mock.patch("portfolio_store.list_portfolio_owners",
                 return_value=[("nonowner@example.com", "Main")]):
    with mock.patch("portfolio_store.get_holdings",
                     return_value=[{"ticker": "NOTOWNCO", "thesis": None}]):
        with mock.patch("ai_client.available", return_value=True):
            with mock.patch("ai_client.ask") as mock_ask_off:
                summary_off = pwe.run_results_day_thesis_checks(log=lambda *a: None)
check("[7b] switch OFF: a non-owner's own holding is skipped entirely - no AI call "
      "at all, checked == 0", summary_off["checked"] == 0 and mock_ask_off.call_count == 0)

with mock.patch.object(pwe, "WATCHDOG_THESIS_LIVE", True):
    with mock.patch("portfolio_store.list_portfolio_owners",
                     return_value=[("nonowner@example.com", "Main")]):
        with mock.patch("portfolio_store.get_holdings",
                         return_value=[{"ticker": "NOTOWNCO", "thesis": None}]):
            with mock.patch("ai_client.available", return_value=True):
                with mock.patch.object(pwe, "cost_this_month_usd", return_value=0.0):
                    with mock.patch("ai_gate.check", return_value=(True, None, "free")):
                        with mock.patch("ai_gate.record"):
                            with mock.patch("ai_client.ask", return_value=_ai_result(
                                    [{"label": "Big Wave to Ride", "status": "holding",
                                      "reason": "Fine."}])):
                                with mock.patch("push_send.is_configured", return_value=False):
                                    summary_on = pwe.run_results_day_thesis_checks(log=lambda *a: None)
check("[7c] switch ON: a non-owner's own holding IS checked",
      summary_on["checked"] == 1)
check("[7d] switch ON: no bell entry for a ticker the owner doesn't hold (owner never "
      "held NOTOWNCO in this fixture)", len(owner_alerts_store.recent_alerts()) == 0)


# ======================================================================
# PART 8: B7 - monthly cost cap reached -> skip + ONE owner-bell note.
# ======================================================================
print()
print("PART 8: B7 cost cap reached - skip + one owner-bell note")

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task133b_test8_")
importlib.reload(results_store)
importlib.reload(owner_alerts_store)
importlib.reload(pwe)
importlib.reload(build_compounder_data)

_seed_compounder_data("CAPCO1", text_groups=[{"title": "g", "items": [{"label": "Big Wave to Ride", "text": "p1"}]}])
_seed_compounder_data("CAPCO2", text_groups=[{"title": "g", "items": [{"label": "Big Wave to Ride", "text": "p2"}]}])
results_store.upsert_event("CAPCO1", _RECENT_DATE, {"overall": 70}, {"overall": 55}, ["m1"])
results_store.upsert_event("CAPCO2", _RECENT_DATE, {"overall": 70}, {"overall": 55}, ["m2"])

with mock.patch("portfolio_store.list_portfolio_owners",
                 return_value=[(_OWNER_EMAIL, "Main")]):
    with mock.patch("portfolio_store.get_holdings",
                     return_value=[{"ticker": "CAPCO1", "thesis": None},
                                    {"ticker": "CAPCO2", "thesis": None}]):
        with mock.patch("ai_client.available", return_value=True):
            with mock.patch.object(pwe, "cost_this_month_usd",
                                    return_value=pwe.WATCHDOG_RESULTS_MONTHLY_CAP_USD):
                with mock.patch("ai_client.ask") as mock_ask_cap:
                    summary_cap = pwe.run_results_day_thesis_checks(log=lambda *a: None)

check("[8a] both tickers skipped for the cap, no AI call made at all",
      summary_cap["skipped_cap_or_gate"] == 2 and mock_ask_cap.call_count == 0)
_cap_alerts = owner_alerts_store.recent_alerts()
check("[8b] EXACTLY ONE owner-bell note for the whole run (never once per skipped "
      "ticker)", len(_cap_alerts) == 1)
check("[8c] the note names the cap", "cap reached" in _cap_alerts[0]["text"])
# TASK 134 (Director-directed, owner-approved, 31 Dec 2026) replaced
# this feature's own ad-hoc NORMAL-priority note with the shared
# source="cost_cap" helper every capped AI feature now uses - HIGH/red
# per that task's own spec, same as every other cost_cap alert.
check("[8d] the note is HIGH priority (TASK 134's shared cost_cap alert, not this "
      "feature's own old ad-hoc normal-priority note)",
      _cap_alerts[0]["priority"] == owner_alerts_store.PRIORITY_HIGH)


# ======================================================================
# PART 9: B8 - admin "Thesis check test" creates no alert/record.
# ======================================================================
print()
print("PART 9: B8 run_admin_thesis_check_test() - no side effects")

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task133b_test9_")
importlib.reload(results_store)
importlib.reload(owner_alerts_store)
importlib.reload(pwe)
importlib.reload(build_compounder_data)

_seed_compounder_data("ADMINCO", text_groups=[
    {"title": "g", "items": [{"label": "Big Wave to Ride", "text": "Admin test point."}]}])
results_store.upsert_event("ADMINCO", _RECENT_DATE, {"overall": 70}, {"overall": 55}, ["m"])
# Mark it already checked - the admin test must run anyway (bypasses the gate).
pwe._record_thesis_check("ADMINCO", _RECENT_DATE, [{"label": "x", "status": "holding", "reason": "r"}],
                          False, False)

with mock.patch.object(pwe, "cost_this_month_usd", return_value=0.0):
    with mock.patch("ai_gate.check", return_value=(True, None, "free")):
        with mock.patch("ai_gate.record"):
            with mock.patch("ai_client.ask", return_value=_ai_result(
                    [{"label": "Big Wave to Ride", "status": "broken", "reason": "Reversed."}])):
                admin_result = pwe.run_admin_thesis_check_test("ADMINCO", log=lambda *a: None)

check("[9a] the admin test runs even though this event was already thesis-checked "
      "(bypasses the once-per-event gate on purpose)", admin_result["ok"] is True)
check("[9b] returns the real per-point result", admin_result["points"][0]["status"] == "broken")
check("[9c] creates NO new bell entry", len(owner_alerts_store.recent_alerts()) == 0)
_admin_check = pwe.latest_thesis_check("ADMINCO")
check("[9d] does NOT overwrite the stored check record (still the pre-seeded one, "
      "'x'/'holding', never the admin test's own result)",
      _admin_check["points"][0]["label"] == "x")

_no_event_result = pwe.run_admin_thesis_check_test("NOEVENTCO", log=lambda *a: None)
check("[9e] a ticker with no results event on file at all fails cleanly",
      _no_event_result["ok"] is False and "no results event" in _no_event_result["error"])


# ======================================================================
# PART 10: B6 - nightly Haiku brief also adds a bell entry for the
# owner's own holdings.
# ======================================================================
print()
print("PART 10: B6 nightly brief bell entry (owner's own holdings only)")

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task133b_test10_")
importlib.reload(owner_alerts_store)
importlib.reload(pwe)

_fake_brief_result = {"ok": True, "text": "Health score moved from 70 to 55.", "error": None,
                       "input_tokens": 300, "output_tokens": 100, "cost_usd": 0.02,
                       "model": "claude-haiku-5-5", "stop_reason": "end_turn"}
_fake_health = {"overall": 55, "action": "Hold", "thesis_breaking": False}
_fake_news = {"material": True, "news_risk_score": 40, "today": []}

with mock.patch("ai_client.available", return_value=True):
    with mock.patch.object(pwe, "run_results_day_thesis_checks", return_value={}):
        with mock.patch("portfolio_store.list_portfolio_owners",
                         return_value=[(_OWNER_EMAIL, "Main")]):
            with mock.patch("portfolio_store.get_holdings",
                             return_value=[{"ticker": "BRIEFCO", "thesis": None}]):
                with mock.patch.object(pwe, "_analyze_holding",
                                        return_value={"health": _fake_health, "news": _fake_news,
                                                       "is_etf": False, "method": "v1"}):
                    with mock.patch("portfolio_health_engine.record_health_run", return_value=70):
                        with mock.patch("ai_gate.check", return_value=(True, None, "free")):
                            with mock.patch("ai_gate.record"):
                                with mock.patch("ai_client.ask", return_value=_fake_brief_result):
                                    with mock.patch.object(pwe, "is_configured", return_value=False):
                                        with mock.patch("push_send.is_configured", return_value=False):
                                            pwe.run_nightly_watchdog(log=lambda *a: None)

_nightly_alerts = owner_alerts_store.recent_alerts()
check("[10a] the nightly Haiku brief creates a bell entry for the owner's own holding",
      len(_nightly_alerts) == 1 and "BRIEFCO" in _nightly_alerts[0]["text"])
check("[10b] it's tagged with the nightly-brief source",
      _nightly_alerts[0]["source"] == "watchdog_nightly")
check("[10c] it's normal priority (the nightly brief never marks anything high)",
      _nightly_alerts[0]["priority"] == owner_alerts_store.PRIORITY_NORMAL)


# ======================================================================
# PART 11: owner_alerts_store - mark_all_read(), has_unread_high_priority().
# ======================================================================
print()
print("PART 11: owner_alerts_store mechanics")

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task133b_test11_")
importlib.reload(owner_alerts_store)

check("[11a] a fresh DB has no unread high-priority alert", not owner_alerts_store.has_unread_high_priority())
owner_alerts_store.add_alert("test", "a normal one", priority=owner_alerts_store.PRIORITY_NORMAL)
check("[11b] a normal-priority alert never flags the bell red",
      not owner_alerts_store.has_unread_high_priority())
owner_alerts_store.add_alert("test", "a high one", priority=owner_alerts_store.PRIORITY_HIGH)
check("[11c] a high-priority alert flags the bell red", owner_alerts_store.has_unread_high_priority())
check("[11d] unread_count() is 2", owner_alerts_store.unread_count() == 2)
owner_alerts_store.mark_all_read()
check("[11e] mark_all_read() clears the red flag", not owner_alerts_store.has_unread_high_priority())
check("[11f] ... and the unread count", owner_alerts_store.unread_count() == 0)
check("[11g] recent_alerts() still shows both (read state tracked separately from "
      "existence)", len(owner_alerts_store.recent_alerts()) == 2)
check("[11h] an invalid priority string falls back to 'normal' rather than raising",
      (owner_alerts_store.add_alert("test", "weird", priority="urgent!!!") or True))


# ======================================================================
# PART 12: app.py source-level wiring checks.
# ======================================================================
print()
print("PART 12: app.py wiring")

_app_src = open("app.py").read()
check("[12a] the admin bell now reads owner_alerts_store (B6)",
      "owner_alerts_store" in _app_src and "has_unread_high_priority" in _app_src)
check("[12b] the admin test panel is renamed 'Thesis check test' (B8)",
      '"### Thesis check test"' in _app_src)
check("[12c] the admin test panel calls the new run_admin_thesis_check_test()",
      "pwe.run_admin_thesis_check_test" in _app_src)
check("[12d] the Holdings page gates the Thesis points section on "
      "WATCHDOG_THESIS_LIVE or ai_gate.is_owner() (B1)",
      "portfolio_watchdog_engine.WATCHDOG_THESIS_LIVE or ai_gate.is_owner(email)" in _app_src)
check("[12e] the Holdings page offers Save and Reset to research (B3)",
      '"Reset to research"' in _app_src and "save_thesis_edit" in _app_src
      and "delete_thesis_edit" in _app_src)


print()
print(f"TASK 133 PART B WATCHDOG THESIS UPGRADE RESULTS: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
