"""
TASK 90f (Director-directed, owner-approved, 10 Dec 2026, FIX) -
Rising Stars tab went empty right after TASK 97's fundamentals_data.
BUNDLE_VERSION 11->12 bump, even though that night's 00:30 UTC job
had already passed 17 candidates (top MU, FIGR, SEZL, ONC, RDDT).

Root cause: top100_render._render_rising_stars_tab_inner() re-ran
rising_stars_engine.ranked_rising_stars() LIVE at every page render,
which re-evaluates every gate via evaluate_gates() - including
gate_dilution(), whose TASK 90e fallback (_diluted_shares_fallback_
annual()) reads fundamentals_data.peek_cached_bundle(), a disk cache
that TASK 97's BUNDLE_VERSION bump silently invalidated for every
ticker at once. Every candidate therefore failed dilution "no_data"
on every page view, discarding the job's own already-successful
result.

Fix (this task):
  1. nightly_scan.run_rising_stars_job() now ALSO fetches each
     candidate's balance sheet (same capped loop as its existing
     income_stmt fetch, non-fatal on failure) for the "Ordinary
     Shares Number" annual series, stored directly under the income
     cache's existing "diluted_average_shares_annual" column -
     gate_dilution() already prefers this key over the peek_cached_
     bundle() fallback, so the job's OWN gate evaluation no longer
     depends on that disk cache at all going forward.
  2. run_rising_stars_job() saves its own already-computed result
     (rows/funnel/no_data_by_gate/near_misses, via rising_stars_
     engine.build_ranked_rows()) to rising_stars_store.save_ranked_
     run() - ONE row, always overwritten (the latest run only).
  3. _render_rising_stars_tab_inner() reads rising_stars_store.
     get_saved_run() instead of ever recomputing ranked_rising_
     stars()/evaluate_gates() live - the Director's own 3 tests:
     "bundle cache empty -> tab still shows last saved run; new run
     replaces it; no saved run -> Building".

Run: python3 tests/test_director_task90f_rising_stars_saved_run.py
"""
import os
import sys
import tempfile
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task90f_test_")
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


import pandas as pd

import fundamentals_data
import i18n
import nightly_scan as ns
import rising_stars_engine as rse
import rising_stars_store as rss
import scan_store
import top100_render as tr


# ======================================================================
# PART 1 - rising_stars_store.save_ranked_run()/get_saved_run() round
# trip and "latest run only" overwrite semantics.
# ======================================================================
check("[1a] no saved run yet -> get_saved_run() is None", rss.get_saved_run() is None)
check("[1a2] ...and get_previous_saved_run() is also None (nothing to rotate yet)",
      rss.get_previous_saved_run() is None)

_payload_a = {
    "rows": [{"ticker": "AAA", "rank": 1, "company_name": "Alpha", "score": 90.0,
              "revenue_growth": 30.0, "gross_margin": 60.0, "owner_earnings": 10.0,
              "op_margin_value": {"operating_margin_now": 0.1, "operating_margin_past": 0.05},
              "runway_value": {"fcf": 100.0, "runway_years": None}, "dilution_pct": -1.0}],
    "funnel": {"revenue_growth": 1}, "no_data_by_gate": {}, "near_misses": [],
    "passed_all_count": 1, "errors": 0,
}
rss.save_ranked_run("2026-12-09", _payload_a)
_saved_a = rss.get_saved_run()
check("[1b] save_ranked_run() then get_saved_run() round-trips run_night",
      _saved_a is not None and _saved_a["run_night"] == "2026-12-09")
check("[1c] round-trips the rows/funnel/no_data_by_gate/near_misses/passed_all_count/errors "
      "payload intact", _saved_a["rows"] == _payload_a["rows"] and _saved_a["funnel"] == _payload_a["funnel"]
      and _saved_a["passed_all_count"] == 1 and _saved_a["errors"] == 0)
check("[1d] carries its own saved_at timestamp too", "saved_at" in _saved_a and _saved_a["saved_at"])

_payload_b = {
    "rows": [{"ticker": "BBB", "rank": 1, "company_name": "Beta", "score": 70.0,
              "revenue_growth": 20.0, "gross_margin": 50.0, "owner_earnings": 5.0,
              "op_margin_value": None, "runway_value": None, "dilution_pct": None}],
    "funnel": {"revenue_growth": 1}, "no_data_by_gate": {}, "near_misses": [],
    "passed_all_count": 1, "errors": 0,
}
rss.save_ranked_run("2026-12-10", _payload_b)
_saved_b = rss.get_saved_run()
check("[1e] a second save_ranked_run() call for a DIFFERENT night becomes the new "
      "'current' run", _saved_b["run_night"] == "2026-12-10")
check("[1f] the current run's own rows are the NEW rows, not the old ones",
      _saved_b["rows"] == _payload_b["rows"] and _saved_b["rows"] != _payload_a["rows"])
with rss._conn() as _conn:
    _row_count = _conn.execute("SELECT COUNT(*) FROM rising_stars_saved_run").fetchone()[0]
check("[1g] TASK 99: exactly TWO rows exist (current + previous), never an "
      "unbounded history", _row_count == 2)

# TASK 99 (10 Dec 2026, owner-approved): get_previous_saved_run() - the
# run saved immediately before the current one, used for the "what
# changed" box's own Rising Stars new/dropped diff.
check("[1h] get_previous_saved_run() now returns the FIRST night's run "
      "(2026-12-09), rotated out of 'current' by the second save",
      rss.get_previous_saved_run()["run_night"] == "2026-12-09"
      and rss.get_previous_saved_run()["rows"] == _payload_a["rows"])

_payload_c = dict(_payload_b)
_payload_c["rows"] = [{"ticker": "CCC", "rank": 1, "company_name": "Gamma", "score": 60.0,
                        "revenue_growth": 10.0, "gross_margin": 40.0, "owner_earnings": 2.0,
                        "op_margin_value": None, "runway_value": None, "dilution_pct": None}]
rss.save_ranked_run("2026-12-10", _payload_c)
check("[1i] a SAME-night re-save (e.g. a manual re-run) overwrites 'current' in "
      "place and does NOT advance 'previous' - it isn't a new night's result",
      rss.get_saved_run()["rows"] == _payload_c["rows"]
      and rss.get_previous_saved_run()["run_night"] == "2026-12-09")


# ======================================================================
# PART 2 - rising_stars_engine.extract_balance_sheet_shares_annual().
# ======================================================================
_BALANCE_DF = pd.DataFrame(
    {"2026-06-30": [1000.0], "2025-06-30": [950.0], "2024-06-30": [900.0], "2023-06-30": [800.0]},
    index=["Ordinary Shares Number"],
)
check("[2a] extracts the 'Ordinary Shares Number' row, newest-first, capped at 4 years",
      rse.extract_balance_sheet_shares_annual(_BALANCE_DF) == [1000.0, 950.0, 900.0, 800.0])
check("[2b] None balance sheet -> None (never a crash)",
      rse.extract_balance_sheet_shares_annual(None) is None)
check("[2c] empty DataFrame -> None",
      rse.extract_balance_sheet_shares_annual(pd.DataFrame()) is None)
_no_shares_df = pd.DataFrame({"2026-06-30": [1.0]}, index=["Some Other Row"])
check("[2d] a balance sheet with no 'Ordinary Shares Number' row at all -> None",
      rse.extract_balance_sheet_shares_annual(_no_shares_df) is None)
_all_null_df = pd.DataFrame({"2026-06-30": [None], "2025-06-30": [None]},
                             index=["Ordinary Shares Number"])
check("[2e] every value null -> None (never a fabricated series of Nones treated as data)",
      rse.extract_balance_sheet_shares_annual(_all_null_df) is None)


# ======================================================================
# PART 3 - gate_dilution() never reaches fundamentals_data.
# peek_cached_bundle() once diluted_average_shares_annual is populated
# directly (the whole point of this task's fix - it removes the live
# dependency on that disk cache, not just works around today's
# symptom).
# ======================================================================
_data_with_balance_fallback = {
    "shares_outstanding": 1_000_000.0,
    "diluted_average_shares_annual": [1_000_000.0, 950_000.0, 900_000.0, 850_000.0],
    "ticker": "ZZZ",
}
with mock.patch.object(fundamentals_data, "peek_cached_bundle",
                        side_effect=AssertionError("peek_cached_bundle() should never be called "
                                                    "when diluted_average_shares_annual is already on data")):
    _gate_result_3a = rse.gate_dilution(_data_with_balance_fallback)
check("[3a] gate_dilution() runs to completion without ever calling peek_cached_bundle() "
      "when diluted_average_shares_annual is already populated (TASK 90f's whole point)",
      _gate_result_3a["reason"] in ("ok", "below_threshold"))

_data_needs_old_fallback = {"shares_outstanding": 1_000_000.0, "ticker": "ZZZ"}
with mock.patch.object(fundamentals_data, "peek_cached_bundle", return_value=None) as _peek_3b:
    rse.gate_dilution(_data_needs_old_fallback)
check("[3b] sanity check - WITHOUT a pre-populated diluted_average_shares_annual, the OLD "
      "peek_cached_bundle() fallback path is still reached (proves [3a] isn't a no-op test)",
      _peek_3b.called)


# ======================================================================
# PART 4 - nightly_scan.run_rising_stars_job(): balance-sheet fetch
# integration (non-fatal, populates the income cache, saves the run).
# ======================================================================
scan_store.save_scan("S&P 500", [
    {"Ticker": "RS1", "Long Score": 80.0, "Company Name": "Rising One", "Price": 10.0,
     "Intrinsic Value": 15.0, "Is Fund": False, "Average Volume": 1_000_000,
     "Quality": 4.0, "MOS %": 30.0, "Psychology": 3.0, "Discovery": 2.0},
    {"Ticker": "RS2", "Long Score": 80.0, "Company Name": "Rising Two", "Price": 10.0,
     "Intrinsic Value": 15.0, "Is Fund": False, "Average Volume": 1_000_000,
     "Quality": 4.0, "MOS %": 30.0, "Psychology": 3.0, "Discovery": 2.0},
], source_label="test")
rss.save_snapshot([
    {"ticker": "RS1", "revenue_growth": 0.3, "gross_margins": 0.5, "most_recent_quarter": "2026-09-30"},
    {"ticker": "RS2", "revenue_growth": 0.3, "gross_margins": 0.5, "most_recent_quarter": "2026-09-30"},
], as_of="2026-12-09")

_INCOME_DF_NO_SHARES = pd.DataFrame(
    {"2026-06-30": [500.0, 225.0, 40.0], "2025-06-30": [400.0, 170.0, 20.0]},
    index=["Total Revenue", "Gross Profit", "Operating Income"],
)


class _Ticker4:
    def __init__(self, ticker):
        self._ticker = ticker
        self.income_stmt = _INCOME_DF_NO_SHARES

    @property
    def balance_sheet(self):
        if self._ticker == "RS2":
            raise RuntimeError("forced balance sheet fetch failure for RS2")
        return _BALANCE_DF


with mock.patch.object(ns.yf, "Ticker", side_effect=_Ticker4), \
     mock.patch.object(ns.time, "sleep"):
    _logs_4 = []
    ns.run_rising_stars_job(log=_logs_4.append, run_night="2026-12-09",
                             now=datetime(2026, 12, 9, 0, 31, tzinfo=timezone.utc))

check("[4a] RS1's income cache picked up the balance-sheet-derived diluted_average_shares_"
      "annual (income_stmt itself carries none)",
      rss.get_income_cache("RS1")["diluted_average_shares_annual"] == [1000.0, 950.0, 900.0, 800.0])
check("[4b] RS2's balance-sheet fetch failure is NON-FATAL - RS2 is still fetched/cached "
      "for income_stmt (never stops the whole night's run)",
      rss.get_income_cache("RS2") is not None)
check("[4c] RS2's own diluted_average_shares_annual is simply absent (no balance-sheet data "
      "available tonight), not a fabricated value", not rss.get_income_cache("RS2").get("diluted_average_shares_annual"))
check("[4d] RS2's balance-sheet failure was logged, non-fatally",
      any("RS2" in line and "balance sheet fetch failed" in line for line in _logs_4))

_saved_run_4 = rss.get_saved_run()
check("[4e] run_rising_stars_job() saved a ranked run for tonight",
      _saved_run_4 is not None and _saved_run_4["run_night"] == "2026-12-09")
check("[4f] the saved payload carries the shape build_ranked_rows()/ranked_rising_stars() "
      "produce (rows/funnel/no_data_by_gate/near_misses/passed_all_count/errors)",
      {"rows", "funnel", "no_data_by_gate", "near_misses", "passed_all_count", "errors"} <= set(_saved_run_4.keys()))


# ======================================================================
# PART 5 (Director's own 3 tests) - the tab itself: "bundle cache
# empty -> tab still shows last saved run; new run replaces it; no
# saved run -> Building".
# ======================================================================
with rss._conn() as _conn:
    _conn.execute("DELETE FROM rising_stars_saved_run")

with mock.patch.object(tr, "st") as _fake_st_5a:
    _captions_5a = []
    _fake_st_5a.caption.side_effect = lambda t, **k: _captions_5a.append(t)
    tr._render_rising_stars_tab_inner([], "en")
check("[5a] no saved run at all -> the tab shows the exact 'Building' caption",
      i18n.t("top100.rising_stars_building", "en") in _captions_5a)

_full_payload_5 = {
    "rows": [{"ticker": "RS1", "rank": 1, "company_name": "Rising One", "score": 88.0,
              "revenue_growth": 30.0, "gross_margin": 50.0, "owner_earnings": 12.0,
              "op_margin_value": {"operating_margin_now": 0.12, "operating_margin_past": 0.08},
              "runway_value": {"fcf": 50.0, "runway_years": None}, "dilution_pct": -2.0}],
    "funnel": {"revenue_growth": 1, "gross_margin": 1, "owner_earnings_before_growth": 1,
               "capex_scaling": 1, "operating_margin_improvement": 1, "cash_runway": 1, "dilution": 1},
    "no_data_by_gate": {}, "near_misses": [], "passed_all_count": 1, "errors": 0,
}
rss.save_ranked_run("2026-12-09", _full_payload_5)

with mock.patch.object(fundamentals_data, "peek_cached_bundle", return_value=None), \
     mock.patch.object(rse, "evaluate_gates", side_effect=AssertionError(
         "evaluate_gates() must never be called at render time (TASK 90f)")), \
     mock.patch.object(rse, "ranked_rising_stars", side_effect=AssertionError(
         "ranked_rising_stars() must never be called at render time (TASK 90f)")), \
     mock.patch.object(tr, "st") as _fake_st_5b:
    _dataframes_5b = []
    _fake_st_5b.dataframe.side_effect = lambda df, **k: _dataframes_5b.append(df)
    tr._render_rising_stars_tab_inner([], "en")
check("[5b] bundle cache empty (peek_cached_bundle -> None) AND gate re-evaluation forced "
      "to raise if ever called -> the tab STILL renders a table (reads the saved run, "
      "never recomputes)", len(_dataframes_5b) == 1)
check("[5c] the rendered table's own ticker column matches the SAVED run's row, not a "
      "fresh (and in this test, unreachable) live computation",
      list(_dataframes_5b[0]["ticker"]) == ["RS1"])

_payload_5d = dict(_full_payload_5)
_payload_5d["rows"] = [{"ticker": "RS2", "rank": 1, "company_name": "Rising Two", "score": 77.0,
                         "revenue_growth": 25.0, "gross_margin": 45.0, "owner_earnings": 8.0,
                         "op_margin_value": None, "runway_value": None, "dilution_pct": None}]
rss.save_ranked_run("2026-12-10", _payload_5d)
with mock.patch.object(tr, "st") as _fake_st_5d:
    _dataframes_5d = []
    _fake_st_5d.dataframe.side_effect = lambda df, **k: _dataframes_5d.append(df)
    tr._render_rising_stars_tab_inner([], "en")
check("[5d] a NEW saved run REPLACES what the tab shows - renders RS2 now, not the stale RS1",
      len(_dataframes_5d) == 1 and list(_dataframes_5d[0]["ticker"]) == ["RS2"])


print(f"\nTASK 90f RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 90f (RISING STARS SAVED RUN) FIXTURES PASSED")
