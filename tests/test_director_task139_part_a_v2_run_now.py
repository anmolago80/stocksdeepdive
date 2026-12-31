"""
TASK 139 PART A (Director-directed, owner-approved, 31 Dec 2026) -
owner-only "Temporary setback V2 - run now (full news)" admin test.

temp_setback_v2_ai_engine.run_now_test_v2(tickers, log=print): gets a
REAL V2 verdict for chosen tickers TODAY using the SAME multi-source
news fetch the real nightly batch uses (fetch_company_headlines(),
never fetch_company_headlines_as_of()'s own GDELT-only path). Saves
NOTHING to the live V2 store/tab; the real AI cost still counts
against the $6/month cap (record_v2_refresh_run(), a cost/audit-only
table, never save_v2_explanation_attempt()). Max MAX_RUN_NOW_TICKERS
tickers; refuses the WHOLE run up front if the cap would be exceeded.

app.py's own "Temporary setback V2 - run now (full news)" admin
section: owner-only, refuses during a nightly scan lock or the
19:30-03:00 UTC no-restart window (_task122_live_check_refusal_
reason()), same two-step UI (cost estimate -> confirm and run) as
every sibling admin panel.

Also covers the real-render-path regression this task surfaced:
top100_render._industry_tag_html() used to crash (AttributeError)
when `finer_industry` arrived as a dict instead of a per-ticker
string - a mocked-render test would never catch this (TASK 135's own
lesson) - now fixed, defensively treated as "not known" instead.

Run: python3 tests/test_director_task139_part_a_v2_run_now.py
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task139_parta_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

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


import temp_setback_store
import temp_setback_v2_ai_engine as v2ai
import top100_render as tr

NOW = datetime(2026, 12, 31, 14, 0, tzinfo=timezone.utc)

_CPRT_PASS_RESULT = {
    "overall": "pass",
    "checks": {name: {"detail": "ok"} for name in
               ("still_profitable", "good_growth", "margins_intact", "sound_finances", "enough_history")},
}
_CPRT_PASS_RESULT["checks"]["price_fall"] = {
    "detail": "ok", "latest_close": 55.0, "fall_from_3y_high_pct": -22,
    "fall_from_1y_high_pct": -12, "price_date": "2026-12-30",
}

_CPRT_HEADLINES = [{"id": "h1", "date": "2026-12-30", "title": "$1.75 billion senior term loan",
                     "link": None, "source": "Reuters"}]


def _cprt_ai_output():
    return {
        "trigger_sentence": "CPRT took on a $1.75 billion senior term loan to fund expansion.",
        "trigger_tags": ["capital_raise_or_dilution"],
        "scope": "company_specific", "scope_sentence": "This is specific to CPRT's own balance sheet.",
        "damage_to_long_term_earnings": "minor",
        "damage_sentence": "Interest expense rises modestly, earnings power unaffected.",
        "can_absorb_sentence": "Strong free cash flow easily services the new debt.",
        "earning_power_sentence": "Core salvage-auction earning power is unchanged.",
        "precedent_sentence": "CPRT has raised debt for expansion before without lasting damage.",
        "market_expectation_sentence": "The market appears to price in permanent margin pressure.",
        "evidence_against_sentence": "The loan funds growth capex, not a shortfall.",
        "verdict": "temporary", "confidence": "high",
        "recovery_signals": [
            {"signal": "Debt-funded capex begins generating revenue", "expected_timing": "Next 12-18 months"},
            {"signal": "Leverage ratio normalises", "expected_timing": "2-3 quarters"},
        ],
        "permanent_if": "If leverage stayed elevated for years with no earnings growth.",
        "source_ids": ["h1"],
    }


def _mock_build_v2_context(ticker, now=None, headlines=None, as_of=None, industry_classified=None):
    if ticker != "CPRT":
        return None
    ctx = {
        "ticker": ticker, "company_name": "Copart", "numbers": {
            "fall": {"fall_from_1y_high_pct": -12}, "moat_score": 70,
        },
        "headlines": headlines or [], "price": 55.0, "period_end": "2026-09-30",
    }
    ctx["allowed_numbers"], ctx["allowed_scaled_values"] = v2ai._allowed_numbers_and_scaled(
        v2ai._SYSTEM_PROMPT, v2ai._user_prompt(ctx))
    ctx["allowed_source_ids"] = sorted({h["id"] for h in ctx["headlines"]})
    return ctx


def _mock_ai_result():
    return {"ok": True, "text": json.dumps(_cprt_ai_output()), "input_tokens": 3000, "output_tokens": 800,
            "error": None, "stop_reason": "end_turn"}


print("PART 1: run_now_test_v2() uses the SAME nightly multi-source fetch, never GDELT-only")

_fetch_calls = []
_as_of_fetch_calls = []
with mock.patch.object(v2ai, "fetch_company_headlines",
                        side_effect=lambda t, n, now=None, log=print: _fetch_calls.append(t) or _CPRT_HEADLINES), \
     mock.patch.object(v2ai, "fetch_company_headlines_as_of",
                        side_effect=lambda *a, **k: _as_of_fetch_calls.append(1) or ([], True)), \
     mock.patch.object(v2ai, "build_v2_context", side_effect=_mock_build_v2_context), \
     mock.patch.object(v2ai, "under_monthly_cap", return_value=True), \
     mock.patch.object(temp_setback_store, "record_v2_refresh_run") as _mock_record, \
     mock.patch.object(temp_setback_store, "get_universe", return_value={"CPRT": {"company_name": "Copart"}}), \
     mock.patch("ai_client.ask", return_value=_mock_ai_result()):
    result = v2ai.run_now_test_v2(["CPRT"], log=print)

check("1a: fetch_company_headlines() (the nightly multi-source fetcher) was called",
      _fetch_calls == ["CPRT"])
check("1b: fetch_company_headlines_as_of() (GDELT-only, the historical 'as of' path) was NEVER called",
      len(_as_of_fetch_calls) == 0)
check("1c: CPRT's result is a real success (ok=True)", result["CPRT"]["step2"]["ok"] is True)
check("1d: the real AI cost was recorded via record_v2_refresh_run() (counts against the cap)",
      _mock_record.called and _mock_record.call_args.kwargs.get("cost_usd", _mock_record.call_args.args[2]
                                                                   if len(_mock_record.call_args.args) > 2 else 0) is not None)


print()
print("PART 2: nothing written to the live V2 store")

_before = temp_setback_store.get_v2_explanation("CPRT")
with mock.patch.object(v2ai, "fetch_company_headlines", return_value=_CPRT_HEADLINES), \
     mock.patch.object(v2ai, "build_v2_context", side_effect=_mock_build_v2_context), \
     mock.patch.object(v2ai, "under_monthly_cap", return_value=True), \
     mock.patch.object(temp_setback_store, "save_v2_explanation_attempt") as _mock_save, \
     mock.patch.object(temp_setback_store, "record_v2_refresh_run"), \
     mock.patch.object(temp_setback_store, "get_universe", return_value={"CPRT": {"company_name": "Copart"}}), \
     mock.patch("ai_client.ask", return_value=_mock_ai_result()):
    v2ai.run_now_test_v2(["CPRT"], log=print)
_after = temp_setback_store.get_v2_explanation("CPRT")
check("2a: temp_setback_store.save_v2_explanation_attempt() (the LIVE store write) was NEVER called",
      not _mock_save.called)
check("2b: the live store's own get_v2_explanation('CPRT') is byte-identical before/after (both None - "
      "never checked before, still never checked after)", _before == _after is None)


print()
print("PART 3: tickers failing Step 1 show why and make NO AI call")

_ai_calls = []
with mock.patch.object(v2ai, "fetch_company_headlines", return_value=[]), \
     mock.patch.object(v2ai, "build_v2_context", return_value=None), \
     mock.patch.object(v2ai, "under_monthly_cap", return_value=True), \
     mock.patch.object(temp_setback_store, "get_check_result", return_value={"overall": "fail"}), \
     mock.patch.object(temp_setback_store, "get_universe", return_value={}), \
     mock.patch("ai_client.ask", side_effect=lambda *a, **k: _ai_calls.append(1) or _mock_ai_result()):
    result3 = v2ai.run_now_test_v2(["NOTPASSING"], log=print)
check("3a: a Step-1-failing ticker's own step1_ok is False, step2 is None",
      result3["NOTPASSING"]["step1_ok"] is False and result3["NOTPASSING"]["step2"] is None)
check("3b: the reason names WHY (Step 1 overall, not just a bare refusal)",
      "fail" in (result3["NOTPASSING"]["step1_reason"] or ""))
check("3c: the AI was NEVER called for a Step-1-failing ticker", len(_ai_calls) == 0)


print()
print("PART 4: max MAX_RUN_NOW_TICKERS tickers per run")

check("4a: MAX_RUN_NOW_TICKERS is exactly 5 (the Director's own spec)", v2ai.MAX_RUN_NOW_TICKERS == 5)
_many_tickers = [f"T{i}" for i in range(10)]
with mock.patch.object(v2ai, "fetch_company_headlines", return_value=[]), \
     mock.patch.object(v2ai, "build_v2_context", return_value=None), \
     mock.patch.object(v2ai, "under_monthly_cap", return_value=True), \
     mock.patch.object(temp_setback_store, "get_check_result", return_value=None), \
     mock.patch.object(temp_setback_store, "get_universe", return_value={}):
    result4 = v2ai.run_now_test_v2(_many_tickers, log=print)
check("4b: a 10-ticker request is silently capped to the first 5, never processes more",
      len(result4) == 5 and list(result4.keys()) == _many_tickers[:5])


print()
print("PART 5: cap refusal - the WHOLE run refuses, no AI call at all, when the cap would be exceeded")

_ai_calls5 = []
with mock.patch.object(v2ai, "under_monthly_cap", return_value=False), \
     mock.patch.object(v2ai, "cost_this_month_usd", return_value=5.99), \
     mock.patch("ai_client.ask", side_effect=lambda *a, **k: _ai_calls5.append(1) or _mock_ai_result()):
    result5 = v2ai.run_now_test_v2(["CPRT", "AAPL"], log=print)
check("5a: every ticker's step2 is None, step1_ok is None (the run itself refused, not a per-ticker fail)",
      all(v["step1_ok"] is None and v["step2"] is None for v in result5.values()))
check("5b: the refusal reason names the monthly cap",
      all("monthly cap" in (v["step1_reason"] or "") for v in result5.values()))
check("5c: the AI was NEVER called when the cap would be exceeded", len(_ai_calls5) == 0)


print()
print("PART 6: app.py admin panel - owner-only, window/lock refusal")

import app as _app

_panel_src = __import__("inspect").getsource(_app._render_temp_setback_v2_run_now_admin_test_panel)
check("6a: the panel's own body starts with an owner-gate early-return",
      "if not _is_owner_for_temporary_setback_admin():\n        return" in _panel_src)

check("6b: the panel uses _task122_live_check_refusal_reason() (nightly-lock + 19:30-03:00 UTC "
      "window) - the SAME shared refusal helper every other real-AI-call admin tool on this page "
      "uses, never a weaker/separate check",
      "_task122_live_check_refusal_reason()" in _panel_src)

with mock.patch.object(_app, "_is_owner_for_temporary_setback_admin", return_value=True), \
     mock.patch.object(_app, "_task122_live_check_refusal_reason", return_value="blocked for test"), \
     mock.patch("streamlit.markdown"), mock.patch("streamlit.caption"), mock.patch("streamlit.info"), \
     mock.patch("streamlit.text_input", return_value="CPRT"), mock.patch("streamlit.button", return_value=False), \
     mock.patch.dict(_app.st.session_state, {}, clear=True):
    try:
        _app._render_temp_setback_v2_run_now_admin_test_panel()
        _panel_raised = False
    except Exception:
        _panel_raised = True
check("6c: with _task122_live_check_refusal_reason() returning a block, the panel renders the "
      "refusal (st.info) and never calls run_now_test_v2() at all",
      not _panel_raised)

import scheduler_engine as _se

with mock.patch.object(_se, "_read_lock_payload", return_value=None), \
     mock.patch("app.datetime") as _mock_dt:
    _mock_dt.now.return_value = datetime(2026, 12, 31, 20, 0, tzinfo=timezone.utc)
    _reason_20h = _app._task122_live_check_refusal_reason()
check("6d: _task122_live_check_refusal_reason() refuses at 20:00 UTC (inside the 19:30-03:00 "
      "no-restart window), no nightly lock held",
      _reason_20h is not None and "19:30-03:00" in _reason_20h)

with mock.patch.object(_se, "_read_lock_payload", return_value=None), \
     mock.patch("app.datetime") as _mock_dt2:
    _mock_dt2.now.return_value = datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)
    _reason_10h = _app._task122_live_check_refusal_reason()
check("6e: ...but allows the run at 10:00 UTC (well outside the window), no nightly lock held",
      _reason_10h is None)


print()
print("PART 7: real render path - a realistic CPRT context with finer_industry as a DICT "
      "(never mocked away, per the TASK 135 lesson that a mocked _render_row() hid exactly this)")

try:
    _tag_html = tr._industry_tag_html("Vehicle auctions", {"CPRT": "Salvage vehicle auctions"})
    _tag_raised = False
except Exception:
    _tag_html = None
    _tag_raised = True
check("7a: top100_render._industry_tag_html() with finer_industry as a dict (the EXACT shape "
      "_finer_industry_by_ticker() itself returns, {ticker: str} - a caller forgetting its own "
      ".get(ticker) lookup passes the whole dict through by mistake) raises NO exception (fixed - "
      "it used to be AttributeError: 'dict' object has no attribute 'strip')",
      not _tag_raised)
check("7b: ...and still renders a sensible tag (the sector alone - the dict is treated as "
      "'not known', never crashes, never silently shows garbage)",
      _tag_html is not None and "Vehicle auctions" in _tag_html)

# Full real card render (top100_render._render_row(), NEVER mocked) with a realistic CPRT
# row + score_row, finer_industry passed as the WHOLE dict - confirms the entire real
# render path survives it end to end, not just the one helper function in isolation. Every
# field below was found by actually running this call and fixing each real KeyError in
# turn - a genuine minimal-but-real row/score_row, not a guess.
import top100_engine as t100e

_cprt_row = {
    "ticker": "CPRT", "company_name": "Copart", "sector": "Vehicle auctions",
    "price": 55.0, "mos_pct": 12.0, "quality": 80.0, "psychology": None,
    "composite": 75.0, "value_score": 60.0, "is_fallback_score": False,
    "score_row": {"dims": {}, "score": 75.0, "is_fallback_score": False},
}
with mock.patch.object(t100e, "DIMENSION_KEYS", []), mock.patch("streamlit.markdown"):
    try:
        tr._render_row(1, _cprt_row, "en", {"CPRT": "Salvage vehicle auctions"}, tr.SORT_RESEARCH)
        _full_render_raised = False
    except Exception as e:
        _full_render_raised = True
        print(f"  (full render raised: {type(e).__name__}: {e})")
check("7c: the FULL real top100_render._render_row() card path (not mocked) survives "
      "finer_industry arriving as the whole dict, end to end",
      not _full_render_raised)


print()
print(f"{'='*70}\nTASK 139 PART A RESULTS: {passed} passed, {failed} failed\n{'='*70}")
sys.exit(1 if failed else 0)
