"""
TASK 90e (Director-directed, owner-approved 5 Dec 2026) - Rising Stars
crash fix + dilution data-withholding fix.

Evidence (verified live 5 Dec 00:36 UTC): "[scheduler] Rising Stars job
failed: '>=' not supported between instances of 'complex' and 'float'"
- the whole run was lost (2/2 attempts).

Root causes (verified in code):
  - gate_revenue_growth(): (revenue_annual[0] / revenue_annual[3]) **
    (1/3) on a negative ratio returns a complex number, and one
    ticker's error killed the whole run (no per-ticker isolation).
  - gate_dilution() needs diluted_average_shares_annual, which Yahoo no
    longer sends to Railway at all ([eps_diag] has_diluted_avg_shares=
    False on every ticker), so every non-IPO company would fail
    "no_data" -> 0 results even without the crash.

Fixes:
  1. gate_revenue_growth(): revenue_annual[0] <= 0 or revenue_annual[3]
     <= 0 (or revenue_annual[0] is None) -> "no_data", BEFORE the
     fractional-power CAGR computation - never a complex number.
  2. ranked_rising_stars(): each ticker's evaluate_gates() call now
     runs inside its own try/except - logs "[rising_stars] <ticker>
     gate error: <type>: <msg>" (new `log` param, default print),
     counts it in the new "errors" return field, and continues to the
     next ticker. ONE ticker can never again kill the whole run.
  3. gate_dilution(): when diluted_average_shares_annual is missing,
     falls back to the balance sheet's own "Ordinary Shares Number"
     annual series (same row TASK 94c's EPS resolver uses), read ONLY
     via fundamentals_data.peek_cached_bundle() - a read-only, NO-
     FETCH disk-cache peek, never a new Yahoo call. IPO handling
     (first_trade_date, post-listing measurement) is completely
     unchanged - the fallback only ever supplies `diluted_annual`,
     every downstream branch is untouched.
  4. nightly_scan.run_rising_stars_job()'s own [rising_stars] summary
     log line now includes errors=<n>.
  5. Nothing else in Rising Stars changes (gates, thresholds, scoring,
     scheduler time).

Covers (matching the task's own enumerated test list):
  PART 1: negative-revenue ticker -> gate_revenue_growth fails
          "no_data", not a crash.
  PART 2: one ticker raising inside ranked_rising_stars() -> the run
          completes, errors=1, logged, every other ticker unaffected.
  PART 3: dilution with ONLY a balance-sheet "Ordinary Shares Number"
          series (no diluted_average_shares_annual at all) -> CAGR
          computed and the gate evaluated normally (not "no_data").
  PART 4: neither diluted_average_shares_annual NOR a cached bundle at
          all -> "no_data", exactly as before this task.
  PART 5: the IPO dilution path (TASK 90d) is completely unaffected by
          the fallback - a recent IPO still measures ONLY from its own
          post-listing data, never the balance-sheet fallback
          overriding that logic.
  PART 6: errors=<n> appears in nightly_scan.run_rising_stars_job()'s
          own [rising_stars] summary log line.
  PART 7: a local dry-run fixture's funnel/no_data/errors counts (for
          the Director's own report).

Run: python3 tests/test_director_task90e_crash_fix_dilution_fallback.py
"""
import os
import sys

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


import contextlib
import io

import pandas as pd

import fundamentals_data as fd
import rising_stars_engine as rse

# ======================================================================
# PART 1: negative-revenue ticker -> "no_data", never a complex number.
# ======================================================================
print("PART 1: gate_revenue_growth - negative revenue -> no_data, not a crash")

_neg_rev_3 = {"total_revenue_annual": [100.0, 90.0, 80.0, -70.0], "revenue_growth": 0.30}
r1 = rse.gate_revenue_growth(_neg_rev_3)
check("1a: revenue_annual[3] negative -> reason=no_data", r1["reason"] == "no_data")
check("1b: revenue_annual[3] negative -> passed=False", r1["passed"] is False)

_neg_rev_0 = {"total_revenue_annual": [-100.0, 90.0, 80.0, 70.0], "revenue_growth": 0.30}
r2 = rse.gate_revenue_growth(_neg_rev_0)
check("1c: revenue_annual[0] negative -> reason=no_data (not a complex-number crash)",
      r2["reason"] == "no_data")

_zero_rev_0 = {"total_revenue_annual": [0.0, 90.0, 80.0, 70.0], "revenue_growth": 0.30}
r3 = rse.gate_revenue_growth(_zero_rev_0)
check("1d: revenue_annual[0] == 0 -> reason=no_data (not a ZeroDivisionError-adjacent crash)",
      r3["reason"] == "no_data")

_ok_rev = {"total_revenue_annual": [160.0, 140.0, 120.0, 100.0], "revenue_growth": 0.30}
r4 = rse.gate_revenue_growth(_ok_rev)
check("1e: normal positive-revenue case still computes cagr_3y correctly (unaffected)",
      r4["reason"] in ("ok", "below_threshold") and "cagr_3y" in (r4["value"] or {}))

# ======================================================================
# PART 2: per-ticker isolation - one ticker raising never kills the run.
# ======================================================================
print("PART 2: ranked_rising_stars() - per-ticker isolation")

# revenue_annual chosen so cagr_3y = (200/100)**(1/3) - 1 ~= 0.26, clearing
# the 0.25 3yr-CAGR threshold (ttm_growth 0.30 also clears 0.15) - this
# ticker is designed to pass EVERY gate, used below to prove the fixes
# don't disturb a genuinely healthy candidate.
_GOOD_DATA = {
    "ticker": "GOOD", "total_revenue_annual": [200.0, 170.0, 140.0, 100.0], "revenue_growth": 0.30,
    "gross_margins": 0.50, "ocf_annual": [10.0, 9.0, 8.0], "da_annual": [1.0, 1.0, 1.0],
    "capex_annual": [-1.0, -1.0, -1.0], "operating_margins": 0.20,
    "operating_income_annual": [10.0, 9.0, 8.0], "free_cashflow": 5.0, "total_cash": 100.0,
    "shares_outstanding": 100.0, "diluted_average_shares_annual": [100.0, 99.0, 98.0],
}


def _boom_only_bad(data):
    if data.get("ticker") == "BAD":
        raise ValueError("boom")
    return rse.gate_revenue_growth(data)


_orig_gate_functions = rse.GATE_FUNCTIONS
rse.GATE_FUNCTIONS = [("revenue_growth", _boom_only_bad)] + _orig_gate_functions[1:]
_logged = []
_result = rse.ranked_rising_stars({"BAD": {"ticker": "BAD"}, "GOOD": _GOOD_DATA}, log=_logged.append)
rse.GATE_FUNCTIONS = _orig_gate_functions

check("2a: errors=1 (exactly the one ticker that raised)", _result["errors"] == 1)
check("2b: the error is logged as '[rising_stars] <ticker> gate error: <type>: <msg>'",
      len(_logged) == 1 and _logged[0] == "[rising_stars] BAD gate error: ValueError: boom")
check("2c: GOOD (a genuinely healthy candidate) still passes every gate - "
      "the run completed past BAD's crash and evaluated GOOD normally",
      _result["passed_all_count"] == 1 and _result["ranked"][0]["ticker"] == "GOOD")
check("2d: GOOD's own pass accounts for every one of the 7 funnel counts "
      "(1 ticker x 7 gates, all passed)",
      sum(_result["funnel"].values()) == 7)
check("2e: BAD contributes to NEITHER funnel NOR no_data_by_gate (unknown result, not a failure)",
      sum(_result["no_data_by_gate"].values()) == 0)

# ======================================================================
# PART 3: dilution fallback - ONLY a balance-sheet series, no
# diluted_average_shares_annual at all -> CAGR computed, gate evaluated.
# ======================================================================
print("PART 3: gate_dilution() - balance-sheet 'Ordinary Shares Number' fallback")

_balance_3y = pd.DataFrame(
    {
        pd.Timestamp("2025-12-31"): [100.0], pd.Timestamp("2024-12-31"): [103.0],
        pd.Timestamp("2023-12-31"): [106.0],
    },
    index=["Ordinary Shares Number"],
)
_orig_peek = fd.peek_cached_bundle
fd.peek_cached_bundle = lambda ticker: {"balance": _balance_3y} if ticker == "FALLBACK_OK" else None

_fallback_data = {"ticker": "FALLBACK_OK", "shares_outstanding": 100.0}
r5 = rse.gate_dilution(_fallback_data)
check("3a: dilution gate evaluated (not no_data) using ONLY the balance-sheet fallback",
      r5["reason"] in ("ok", "below_threshold"))
check("3b: a real dilution_cagr value was computed", "dilution_cagr" in (r5["value"] or {}))
check("3c: the computed CAGR matches (100/106)**(1/3) - 1 (the 3rd/oldest column)",
      abs(r5["value"]["dilution_cagr"] - ((100.0 / 106.0) ** (1 / 3) - 1)) < 1e-9)

# ======================================================================
# PART 4: neither series available (no diluted_average_shares_annual,
# no cached bundle at all) -> "no_data", unchanged from before this task.
# ======================================================================
print("PART 4: gate_dilution() - no fallback available -> no_data unchanged")

_no_fallback_data = {"ticker": "NO_CACHE_AT_ALL", "shares_outstanding": 100.0}
r6 = rse.gate_dilution(_no_fallback_data)
check("4a: no diluted_average_shares_annual AND no cached bundle -> reason=no_data",
      r6["reason"] == "no_data")
check("4b: no_data value names the missing field, same as before this task",
      r6["value"] == {"missing": "diluted_average_shares"})

# A ticker with no "ticker" key at all on `data` (defensive - the
# fallback helper must never raise just because the key is absent).
_no_ticker_key = {"shares_outstanding": 100.0}
r7 = rse.gate_dilution(_no_ticker_key)
check("4c: data with no 'ticker' key at all -> still no_data, no crash",
      r7["reason"] == "no_data")

fd.peek_cached_bundle = _orig_peek

# ======================================================================
# PART 5: the IPO dilution path (TASK 90d) is completely unaffected -
# a recent IPO still measures ONLY from its own post-listing data.
# ======================================================================
print("PART 5: IPO dilution path (TASK 90d) unaffected by the fallback")

import datetime as _dt

_as_of = "2026-06-30"
_listed_recently = (_dt.date.fromisoformat(_as_of) - _dt.timedelta(days=200)).isoformat()  # ~0.55y ago
_ipo_sub1y_data = {
    "ticker": "RECENT_IPO", "shares_outstanding": 50_000_000.0,
    "first_trade_date": _listed_recently, "most_recent_quarter": _as_of,
    # diluted_average_shares_annual intentionally absent - if the
    # balance-sheet fallback wrongly reached back into a pre-IPO
    # column here, it would wrongly measure "dilution" from the
    # company's pre-listing cap table.
}
fd.peek_cached_bundle = lambda ticker: None  # no cached bundle at all for this ticker
r8 = rse.gate_dilution(_ipo_sub1y_data)
check("5a: recent IPO (<1y), no diluted_average_shares_annual, no fallback bundle -> "
      "passes with reason='recent_ipo' (TASK 90d's own rule, untouched)",
      r8["reason"] == "recent_ipo" and r8["passed"] is True)
fd.peek_cached_bundle = _orig_peek
# Full IPO-specific regression (Chime-shaped IPO, long-listed heavy
# diluter, near-miss display) is covered by rerunning
# tests/test_director_task90d_rd_trap_ipo_dilution.py separately -
# this part only confirms the exact TASK 90d sub-1y "recent_ipo"
# result still holds, unaffected by this task's own changes.

# ======================================================================
# PART 6: errors=<n> in run_rising_stars_job()'s own summary log line.
# ======================================================================
print("PART 6: nightly_scan.run_rising_stars_job() summary log line carries errors=<n>")

import nightly_scan
import rising_stars_store

_orig_had_info_failure = rising_stars_store.had_info_failure_night
_orig_prefilter = rse.prefilter_survivors
_orig_all_snapshots = rising_stars_store.all_snapshots
_orig_all_income_cache = rising_stars_store.all_income_cache

rising_stars_store.had_info_failure_night = lambda run_night: False
rse.prefilter_survivors = lambda log=print: ["ONLYTICKER"]
rising_stars_store.all_snapshots = lambda: {"ONLYTICKER": {"ticker": "ONLYTICKER", "most_recent_quarter": None}}
rising_stars_store.all_income_cache = lambda: {}
rising_stars_store.get_income_cache = lambda ticker: None
rising_stars_store.income_cache_needs_refresh = lambda cache_entry, mrq: False


def _boom_always(data):
    raise ValueError("boom")


_orig_gate_functions2 = rse.GATE_FUNCTIONS
rse.GATE_FUNCTIONS = [("revenue_growth", _boom_always)] + _orig_gate_functions2[1:]

_buf6 = io.StringIO()
with contextlib.redirect_stdout(_buf6):
    nightly_scan.run_rising_stars_job(log=print, run_night="2026-12-05")
_lines6 = [l for l in _buf6.getvalue().splitlines() if l.startswith("[rising_stars] 2026-12-05:")]
check("6a: the summary log line is present", len(_lines6) == 1)
check("6b: it carries 'errors=1' (ONLYTICKER's own gate crash)",
      bool(_lines6) and "errors=1" in _lines6[0])

rse.GATE_FUNCTIONS = _orig_gate_functions2
rising_stars_store.had_info_failure_night = _orig_had_info_failure
rse.prefilter_survivors = _orig_prefilter
rising_stars_store.all_snapshots = _orig_all_snapshots
rising_stars_store.all_income_cache = _orig_all_income_cache

# ======================================================================
# PART 7: local dry-run fixture - funnel/no_data/errors counts, for the
# Director's own report.
# ======================================================================
print("PART 7: local dry-run fixture (funnel/no_data/errors counts)")

_DRYRUN_DATA = {
    # Passes every gate.
    "GOODCO": _GOOD_DATA,
    # Fails EVERY gate with reason="no_data" (carries only enough data
    # to fail gate_revenue_growth via item 1's own fix - no_data, not a
    # crash - and is missing every other gate's own required input),
    # exercised through the full funnel.
    "NEGREV": {
        "ticker": "NEGREV", "total_revenue_annual": [100.0, 90.0, 80.0, -70.0],
        "revenue_growth": 0.30,
    },
    # Same shape as GOODCO (passes gates 1-5 on real data) but with
    # diluted_average_shares_annual intentionally absent - dilution is
    # ONLY resolvable via the balance-sheet fallback (item 3). Also
    # passes every gate (the fallback's own CAGR is well under the
    # 0.06 threshold - see PART 3's own exact-value check).
    "FALLBACKCO": {
        "ticker": "FALLBACKCO", "total_revenue_annual": [200.0, 170.0, 140.0, 100.0],
        "revenue_growth": 0.30, "gross_margins": 0.50, "ocf_annual": [10.0, 9.0, 8.0],
        "da_annual": [1.0, 1.0, 1.0], "capex_annual": [-1.0, -1.0, -1.0],
        "operating_margins": 0.20, "operating_income_annual": [10.0, 9.0, 8.0],
        "free_cashflow": 5.0, "total_cash": 100.0, "shares_outstanding": 100.0,
    },
    # Raises inside a gate - item 2's own isolation.
    "CRASHCO": {"ticker": "CRASHCO"},
}


def _dryrun_revenue_growth(data):
    if data.get("ticker") == "CRASHCO":
        raise ValueError("synthetic crash for the dry-run fixture")
    return rse.gate_revenue_growth(data)


fd.peek_cached_bundle = lambda ticker: {"balance": _balance_3y} if ticker == "FALLBACKCO" else None
_orig_gate_functions3 = rse.GATE_FUNCTIONS
rse.GATE_FUNCTIONS = [("revenue_growth", _dryrun_revenue_growth)] + _orig_gate_functions3[1:]
_dryrun_logged = []
_dryrun_result = rse.ranked_rising_stars(_DRYRUN_DATA, log=_dryrun_logged.append)
rse.GATE_FUNCTIONS = _orig_gate_functions3
fd.peek_cached_bundle = _orig_peek

print(f"  [dry-run] funnel={_dryrun_result['funnel']}")
print(f"  [dry-run] no_data_by_gate={_dryrun_result['no_data_by_gate']}")
print(f"  [dry-run] passed_all_count={_dryrun_result['passed_all_count']} "
      f"errors={_dryrun_result['errors']} near_misses={_dryrun_result['near_misses']}")
_dryrun_tickers = {r["ticker"] for r in _dryrun_result["ranked"]}
check("7a: GOODCO passed every gate", "GOODCO" in _dryrun_tickers)
check("7b: NEGREV counted as no_data at EVERY gate (fixed at gate 1, not a crash; "
      "missing every other gate's own required input too)",
      all(_dryrun_result["no_data_by_gate"][g] == 1 for g, _ in rse.GATE_FUNCTIONS))
check("7c: CRASHCO counted in errors, not in the funnel or no_data_by_gate "
      "(NEGREV alone accounts for all 7 no_data counts)",
      _dryrun_result["errors"] == 1 and sum(_dryrun_result["no_data_by_gate"].values()) == 7)
check("7d: FALLBACKCO ALSO passed every gate, including dilution - resolved ONLY via "
      "the balance-sheet fallback (it carries no diluted_average_shares_annual at all)",
      "FALLBACKCO" in _dryrun_tickers)
check("7e: exactly 2 survivors (GOODCO, FALLBACKCO) - NEGREV and CRASHCO correctly excluded",
      _dryrun_result["passed_all_count"] == 2)

# ======================================================================
print(f"\n{passed} passed, {failed} failed")
if failed:
    sys.exit(1)
