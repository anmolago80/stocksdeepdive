"""
TASK 123 Stage 1 (Director-directed, urgent, 28 Dec 2026) - Card
extras: insider buying/selling + fixed-costs label, CHECK ONLY.

New standalone module card_extras_engine.py + card_extras_store.py.
Owner-only admin view under Code verification -> Feature tests ->
"Card extras check". Zero edits to any existing card, scoring,
scheduler, or Deep Dive code.

Insider: ASX = Appendix 3Y only; US = SEC Form 4 only; every other
market shows nothing (never guessed). Window: last 90 days. Reuses
insider_store.filings_for() unchanged - the SAME function app.py's
Deep Dive insider panel (_render_insider_panel()) already calls.

Fixed costs: cyclical_gems_engine.check_operating_leverage() unchanged,
via fundamentals_data.get_bundle() + cyclical_gems_engine._as_of_bundle()
- the exact same path cyclical_gems_engine.check()'s own entry point
uses internally.

Run: python3 tests/test_director_task123_card_extras_stage1.py
"""
import datetime
import os
import sys
import tempfile
from datetime import timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task123_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import pandas as pd

import card_extras_engine as cee
import card_extras_store as ces
import insider_store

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


def _dt(days_ago):
    return (datetime.datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%Y-%m-%d")


print("PART 1: market detection - never guess")

check("1a: '.AX' suffix -> ASX", cee._market_for_ticker("BHP.AX") == "ASX")
check("1b: no dot in ticker -> US", cee._market_for_ticker("AAPL") == "US")
check("1c: a hyphenated US class-share ticker ('BRK-B', no literal dot) -> US",
      cee._market_for_ticker("BRK-B") == "US")
check("1d: '.L' (London) -> None (unsupported, never guessed)",
      cee._market_for_ticker("VOD.L") is None)
check("1e: '.OL' (Oslo) -> None", cee._market_for_ticker("EQNR.OL") is None)
check("1f: '.TO' (Canada) -> None", cee._market_for_ticker("SHOP.TO") is None)
check("1g: empty/None ticker -> None, no crash",
      cee._market_for_ticker("") is None and cee._market_for_ticker(None) is None)


print()
print("PART 2: insider activity - Buying / Selling / Mixed / None")

insider_store.add_filing("BHP.AX", "asx", "3Y", filed_at=_dt(10), person="Alice",
                          action="BUY", quantity=1000, price=40.0, link="t123-l1")
_r = cee.check_insider_activity("BHP.AX")
check("2a: ASX Buying - direction/count/total_value/source all correct",
      _r == {"direction": "Buying", "count": 1, "total_value": 40000.0,
             "most_recent_date": _dt(10), "source": "ASX Appendix 3Y",
             "ten_percent_holder": None})

# insider_store.set_foreign_issuer_flag(ticker, False) called explicitly
# below for every US-market ticker that isn't itself testing TASK 129
# PART D5's own foreign-private-issuer gate - pre-populates insider_
# engine.is_foreign_private_issuer_sec()'s own cache (a company-level
# fact, never network-fetched once cached) so these calls stay the
# same pure, no-network DB read they always were. (TASK 127 PART D5's
# own info={} guard played this role before TASK 129 PART D5 replaced
# the currency-mismatch heuristic `info` fed with this SEC-filing-type
# cache - see card_extras_engine.check_insider_activity()'s own
# docstring.)
insider_store.set_foreign_issuer_flag("TEST_SELL", False)
insider_store.add_filing("TEST_SELL", "sec", "Form 4", filed_at=_dt(5), person="Bob",
                          action="SELL", quantity=500, price=200.0, link="t123-l2")
_r = cee.check_insider_activity("TEST_SELL")
check("2b: US Selling - negative total_value, correct source",
      _r == {"direction": "Selling", "count": 1, "total_value": -100000.0,
             "most_recent_date": _dt(5), "source": "US SEC Form 4",
             "ten_percent_holder": None})

insider_store.set_foreign_issuer_flag("TEST_MIXED", False)
insider_store.add_filing("TEST_MIXED", "sec", "Form 4", filed_at=_dt(8), person="Carol",
                          action="SELL", quantity=200, price=50.0, link="t123-l3")
insider_store.add_filing("TEST_MIXED", "sec", "Form 4", filed_at=_dt(3), person="Dave",
                          action="BUY", quantity=300, price=50.0, link="t123-l4")
_r = cee.check_insider_activity("TEST_MIXED")
check("2c: Mixed (both a BUY and a SELL within the window) - direction, count=2",
      _r["direction"] == "Mixed" and _r["count"] == 2)

insider_store.set_foreign_issuer_flag("TEST_NOTHING", False)
_r = cee.check_insider_activity("TEST_NOTHING")
check("2d: None (no qualifying filings at all) - count=0, total_value=0.0",
      _r == {"direction": "None", "count": 0, "total_value": 0.0,
             "most_recent_date": None, "source": "US SEC Form 4",
             "ten_percent_holder": None})

check("2e: a non-ASX/non-US market returns None (no line at all, never a "
      "guessed empty result)", cee.check_insider_activity("VOD.L") is None)

insider_store.set_foreign_issuer_flag("TEST_OLD", False)
insider_store.add_filing("TEST_OLD", "asx", "3Y", filed_at=_dt(120), person="Eve",
                          action="BUY", quantity=10, price=5.0, link="t123-l5")
_r = cee.check_insider_activity("TEST_OLD")
check("2f: a filing OUTSIDE the 90-day window is excluded",
      _r["direction"] == "None")

insider_store.set_foreign_issuer_flag("TEST_EXERCISE", False)
insider_store.add_filing("TEST_EXERCISE", "sec", "Form 4", filed_at=_dt(5), person="Frank",
                          action=None, quantity=50, price=300.0, link="t123-l6")
_r = cee.check_insider_activity("TEST_EXERCISE")
check("2g: an option exercise/grant (insider_engine.py's own Form 4 parser "
      "leaves action=None for any transaction code other than 'P'/'S') is "
      "excluded - already handled upstream, no extra SEC-XML parsing needed here",
      _r["direction"] == "None")

insider_store.set_foreign_issuer_flag("TEST_ASX_OTHER", False)
insider_store.add_filing("TEST_ASX_OTHER", "asx", "3X", filed_at=_dt(5), person="Grace",
                          action="BUY", quantity=100, price=10.0, link="t123-l7")
_r = cee.check_insider_activity("TEST_ASX_OTHER")
check("2h: an ASX filing that ISN'T Appendix 3Y (e.g. 3X, initial notice) "
      "is excluded - 3Y only, per the Director's own spec",
      _r["direction"] == "None")


print()
print("PART 3: fixed-costs label - boundaries (29.9c/30c/15c, 1.5x)")


def _label(incr, avg, pass_=None, measurable=True, detail="x"):
    if pass_ is None:
        pass_ = measurable and incr >= 30.0 and avg is not None and avg > 0 and incr >= 1.5 * avg
    r = {"pass": pass_, "measurable": measurable,
         "incremental_operating_margin_pct": incr, "avg_operating_margin_pct": avg,
         "detail": detail}
    return cee._fixed_costs_label(r)


label, reason, _cents = _label(30.0, 10.0)
check("3a: incr=30.0c, avg=10.0 (>=30 AND >=1.5x avg) -> High",
      label == "High" and "30c" in reason)

label, reason, _cents = _label(29.9, 10.0)
check("3b: incr=29.9c (just under the 30c High threshold) -> NOT High "
      "(falls to Medium, since 29.9 >= 15)", label == "Medium")

label, reason, _cents = _label(15.0, 10.0, pass_=False)
check("3c: incr=15.0c exactly (Medium's own lower boundary) -> Medium",
      label == "Medium")

label, reason, _cents = _label(14.9, 10.0, pass_=False)
check("3d: incr=14.9c (just under 15) -> Low", label == "Low")

label, reason, _cents = _label(30.0, 25.0)
check("3e: incr=30.0c but avg=25.0 (1.5x avg = 37.5 > 30, so the 1.5x "
      "multiple gate fails upstream even though the raw 30c alone would "
      "pass) -> NOT High (falls through to the Medium/Low band by its "
      "own incr value, 30 >= 15 -> Medium)",
      label == "Medium")

label, reason, _cents = _label(None, None, pass_=None, measurable=False,
                        detail="fewer than 2 usable fiscal years on file")
check("3f: measurable=False -> Not measurable, reason passed through verbatim",
      label == "Not measurable" and "fewer than 2" in reason)


print()
print("PART 4: fixed-costs end-to-end (real DataFrame through the "
      "unchanged cyclical_gems_engine.check_operating_leverage())")

_cols = ["2020-12-31", "2021-12-31", "2022-12-31", "2023-12-31", "2024-12-31"]
_income_high = pd.DataFrame({
    _cols[0]: {"Total Revenue": 100.0, "Operating Income": 10.0},
    _cols[1]: {"Total Revenue": 120.0, "Operating Income": 18.0},
    _cols[2]: {"Total Revenue": 140.0, "Operating Income": 26.0},
    _cols[3]: {"Total Revenue": 160.0, "Operating Income": 34.0},
    _cols[4]: {"Total Revenue": 200.0, "Operating Income": 52.0},
})
_bundle_high = {"income": _income_high, "balance": None, "cashflow": None,
                "income_q": None, "cashflow_q": None}
_r = cee.check_fixed_costs("T_HIGH", as_of_date=datetime.date(2026, 1, 1), bundle=_bundle_high)
check("4a: a real high-incremental-margin income statement -> label High, "
      "plain-English reason with the ~c figure",
      _r["label"] == "High" and "~42c" in _r["reason"])

_income_fell = pd.DataFrame({
    _cols[0]: {"Total Revenue": 200.0, "Operating Income": 40.0},
    _cols[1]: {"Total Revenue": 180.0, "Operating Income": 30.0},
    _cols[2]: {"Total Revenue": 160.0, "Operating Income": 20.0},
    _cols[3]: {"Total Revenue": 140.0, "Operating Income": 10.0},
    _cols[4]: {"Total Revenue": 100.0, "Operating Income": 5.0},
})
_bundle_fell = {"income": _income_fell, "balance": None, "cashflow": None,
                "income_q": None, "cashflow_q": None}
_r = cee.check_fixed_costs("T_FELL", as_of_date=datetime.date(2026, 1, 1), bundle=_bundle_fell)
check("4b: revenue FELL across the lookback window -> Not measurable "
      "(cyclical_gems_engine's own 'no upswing' guard)",
      _r["label"] == "Not measurable")

_r = cee.check_fixed_costs(
    "T_MISSING", as_of_date=datetime.date(2026, 1, 1),
    bundle={"income": None, "balance": None, "cashflow": None, "income_q": None, "cashflow_q": None})
check("4c: missing income statement entirely -> Not measurable, no crash",
      _r["label"] == "Not measurable")

_r = cee.check_fixed_costs(
    "T_EXC", as_of_date=datetime.date(2026, 1, 1),
    bundle={"income": "not a dataframe", "balance": None, "cashflow": None,
            "income_q": None, "cashflow_q": None})
check("4d: a non-DataFrame 'income' value -> cyclical_gems_engine's own "
      "getattr(income, 'empty', True) guard treats it as unavailable "
      "gracefully (Not measurable, no crash) - this codebase's own "
      "existing robustness, not something card_extras_engine adds",
      _r["label"] == "Not measurable" and "unavailable" in _r["reason"])

_r = cee.check_fixed_costs("T_EXC2", as_of_date=datetime.date(2026, 1, 1), bundle=42)
check("4e: a bundle that genuinely can't be processed at all (not even "
      "dict-like) -> check_fixed_costs() catches the exception itself - "
      "Not measurable with an error-carrying reason, never raises out "
      "to the caller",
      _r["label"] == "Not measurable" and "error" in _r["reason"].lower())


print()
print("PART 5: check_company() - combined, never raises for one bad ticker")

_r = cee.check_company("BHP.AX", bundle=_bundle_high)
check("5a: check_company() returns both insider and fixed_costs for a "
      "supported-market ticker",
      _r["ticker"] == "BHP.AX" and _r["insider"] is not None
      and _r["fixed_costs"]["label"] == "High" and _r["error"] is None)

_r = cee.check_company("VOD.L", bundle=_bundle_high)
check("5b: check_company() for an unsupported insider market still returns "
      "fixed_costs - insider is simply None, not an error",
      _r["insider"] is None and _r["fixed_costs"]["label"] == "High")


print()
print("PART 6: card_extras_store.py - persistence")

ces.clear_all()
check("6a: all_results() is empty after clear_all()", ces.all_results() == [])

ces.save_result("BHP.AX", {"insider": {"direction": "Buying", "count": 1,
                                        "total_value": 40000.0, "most_recent_date": _dt(10),
                                        "source": "ASX Appendix 3Y"},
                            "fixed_costs": {"label": "High", "reason": "High fixed costs..."},
                            "error": None})
ces.save_result("VOD.L", {"insider": None,
                           "fixed_costs": {"label": "Low", "reason": "Low fixed costs..."},
                           "error": None})
_results = ces.all_results()
check("6b: all_results() returns both saved rows, ticker-ascending",
      [r["ticker"] for r in _results] == ["BHP.AX", "VOD.L"])
check("6c: a row with insider data round-trips the full dict through JSON",
      _results[0]["insider"]["direction"] == "Buying" and _results[0]["insider"]["count"] == 1)
check("6d: a row with insider=None stays None after round-trip (not an "
      "empty dict or a JSON null string)",
      _results[1]["insider"] is None)

ces.save_result("BHP.AX", {"insider": None,
                            "fixed_costs": {"label": "Not measurable", "reason": "updated"},
                            "error": "some error"})
_results = ces.all_results()
check("6e: save_result() for an EXISTING ticker upserts (still exactly 2 "
      "rows), with the new values replacing the old",
      len(_results) == 2
      and [r for r in _results if r["ticker"] == "BHP.AX"][0]["fixed_costs_label"] == "Not measurable"
      and [r for r in _results if r["ticker"] == "BHP.AX"][0]["error"] == "some error")

ces.clear_all()
check("6f: clear_all() wipes every row", ces.all_results() == [])


print()
print("PART 7: run_full_check() - the admin panel's own entry point, "
      "reads the CURRENT Top 200 roster, never crashes the whole run on "
      "one bad ticker")

_fake_roster = [
    {"ticker": "BHP.AX", "universe": "ASX 200"},
    {"ticker": "AAPL", "universe": "S&P 500"},
    {"ticker": "VOD.L", "universe": "FTSE 100"},
]
with mock.patch("top100_store.current_pool", return_value=_fake_roster), \
     mock.patch("top100_store.current_asx_extension", return_value=[]), \
     mock.patch.object(cee, "check_company",
                        side_effect=lambda t, **kw: {
                            "ticker": t,
                            "insider": {"direction": "Buying", "count": 1, "total_value": 1.0,
                                        "most_recent_date": _dt(1), "source": "ASX Appendix 3Y"}
                            if t == "BHP.AX" else (None if t == "VOD.L" else
                                                    {"direction": "None", "count": 0,
                                                     "total_value": 0.0, "most_recent_date": None,
                                                     "source": "US SEC Form 4"}),
                            "fixed_costs": {"label": "High", "reason": "r"} if t != "AAPL"
                            else {"label": "Not measurable", "reason": "r2"},
                            # TASK 123B: check_company()'s real shape now also
                            # carries capital_to_grow - this mock's own fixed
                            # dict must match it so run_full_check()'s lookup
                            # of result["capital_to_grow"] doesn't KeyError.
                            # TASK 123B Part B added a nested "payback" sub-
                            # dict (always present) to capital_to_grow's own
                            # real shape - this mock's fixed dict must carry
                            # it too, or run_full_check()'s own payback-band
                            # lookup KeyErrors.
                            "capital_to_grow": {"band": "Not measurable", "reason": "r3",
                                                "payback": {"band": "Not measurable", "reason": "r4"}},
                            "error": "boom" if t == "AAPL" else None,
                        }):
    _counts = cee.run_full_check()
check("7a: run_full_check() checks every roster ticker (current_pool() + "
      "current_asx_extension(), de-duplicated) and returns the right totals",
      _counts["total"] == 3)
check("7b: counts classify insider_found/not_applicable correctly",
      _counts["insider_found"] == 1 and _counts["insider_not_applicable"] == 1)
check("7c: counts classify fixed_costs_measurable/not_measurable correctly",
      _counts["fixed_costs_measurable"] == 2 and _counts["fixed_costs_not_measurable"] == 1)
check("7d: a ticker whose check_company() itself reported an error is "
      "still counted (errors=1), the run doesn't abort",
      _counts["errors"] == 1)
check("7e: every roster ticker's result was actually saved to the store",
      {r["ticker"] for r in ces.all_results()} == {"BHP.AX", "AAPL", "VOD.L"})

_fake_pool = [{"ticker": "DUP1", "universe": "USA"}]
_fake_ext = [{"ticker": "DUP1", "universe": "Australia"}, {"ticker": "DUP2", "universe": "Australia"}]
with mock.patch("top100_store.current_pool", return_value=_fake_pool), \
     mock.patch("top100_store.current_asx_extension", return_value=_fake_ext):
    _roster = cee.current_top200_roster()
check("7f: current_top200_roster() de-duplicates by ticker across "
      "current_pool() + current_asx_extension()",
      [r["ticker"] for r in _roster] == ["DUP1", "DUP2"])


print()
print("PART 8: nothing in Stage 1 touches any existing card/scoring/"
      "scheduler/Deep Dive code path")

check("8a: card_extras_engine.py never imports/calls anything from "
      "top100_render.py/scheduler_engine.py/deep_dive_engine.py (no "
      "accidental coupling into an existing render/scoring/scheduling "
      "path)",
      not any(mod in open("card_extras_engine.py").read()
              for mod in ("top100_render", "scheduler_engine", "deep_dive_engine")))

_app_src = open("app.py").read()
_panel_start = _app_src.index("def _render_card_extras_check_admin_panel():")
_panel_end = _app_src.index("\ndef ", _panel_start + 10)
_panel_src = _app_src[_panel_start:_panel_end]
check("8b: the admin panel has no owner-gate of its own - relies on "
      "page_admin_dashboard()'s own single outer gate, same convention "
      "as every sibling panel in this file",
      "ai_gate.is_owner" not in _panel_src)
check("8c: the panel's actual CALL to card_extras_engine.run_full_check() "
      "(as opposed to its mention in the function's own docstring) sits "
      "inside the 'if st.button(...)' block - no auto-run on page load",
      "if st.button(" in _panel_src
      and _panel_src.index("card_extras_engine.run_full_check()") > _panel_src.index("if st.button("))


print()
print("=" * 70)
print(f"TASK 123 STAGE 1 RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
sys.exit(0 if failed == 0 else 1)
