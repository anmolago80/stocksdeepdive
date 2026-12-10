"""
TASK 94c (Director-directed, owner priority, 4 Dec 2026) - EPS period-
end-shares resolver tier, replacing the TASK 94b-diag raw-payload
diagnostic now that root cause is confirmed.

ROOT CAUSE (verified live, MCD, 11:45 UTC 4 Dec 2026, via TASK 94b-
diag's own [eps_raw]/[eps_raw_full] lines, now removed): Railway asks
Yahoo's fundamentals-timeseries endpoint for annualBasicEPS/
DilutedEPS/DilutedAverageShares and gets http=200 back with ONLY
annualTotalRevenue populated (with_data=46, has_BasicEPS=False). The
IDENTICAL request from a residential browser returns them. Yahoo
withholds per-share series from Railway's own server IP specifically -
not fixable on our side.

FIX: auto_compounder_engine._resolve_eps_at_col() gets a new tier,
inserted AFTER "computed_avg_shares" and BEFORE "computed_current_
shares": Net Income / the balance sheet's own "Ordinary Shares
Number" at the period end matching this income column's own date
(within _PERIOD_END_SHARES_MAX_DAYS = 10 days) - method "computed_
period_end_shares", NOT flagged/estimated (a real, dated share count,
just from a different statement than a weighted-average row would
have come from). This codebase fetches only the ANNUAL balance sheet
anywhere (no quarterly one - "no new Yahoo calls" per this task's own
instruction), so every caller passes bundle["balance"] regardless of
whether the income column is annual or quarterly/TTM; the date window
means the tier simply never fires for a quarterly column that doesn't
happen to land on (or very near) the annual balance's own date -
exactly as if no balance_df had been passed.

Also:
  - fundamentals_data._log_eps_diag(): new has_ord_shares_annual/
    has_ord_shares_q fields; both _resolve_eps_at_col() calls now pass
    balance_df=bundle.get("balance").
  - "EPS (TTM)" extra_note (_build_retained_earnings()): a new elif
    branch for _latest_eps_method == "computed_period_end_shares" ->
    "Calculated from net income / period-end shares (Yahoo does not
    supply EPS to our server)."
  - auto_compounder_engine.ENGINE_VERSION 57 -> 58 (this tier changes
    _resolve_eps_at_col()'s own output for any ticker Yahoo withholds
    per-share rows from).
  - TASK 94b-diag's own real-network raw-payload diagnostic (_log_eps_
    raw_diag()/_eps_raw_diag_url()/_fetch_eps_raw_timeseries()/_eps_
    raw_diag_parse_types(), the [eps_raw]/[eps_raw_full] log lines,
    and its own test file) is REMOVED - diagnostic done, no fix
    expected from it going forward.

Covers:
  PART 1: _ordinary_shares_near() - exact date match; a near match (a
          few days apart, still within the 10-day window); outside the
          window (>10 days) -> None; no "Ordinary Shares Number" row
          at all -> None; missing/empty balance_df -> None; multiple
          balance columns -> picks the CLOSEST one, not just the
          first within range.
  PART 2: _resolve_eps_at_col() tier integration - MCD/PEP-shaped
          (no EPS row, no avg-shares row, balance HAS Ordinary Shares
          Number at a matching date) -> "computed_period_end_shares",
          value = NI / period-end shares; tier 1 (reported)/tier 2
          (avg shares) still take priority over tier 3 when present;
          balance row/column missing -> falls through to tier 4
          ("computed_current_shares"); a >10-day date gap -> tier 3
          not used, same fallback.
  PART 3: _eps_series_detailed()/_eps_ttm_core() integration through
          the real bundle - annual FY columns get the new tier when
          bundle["balance"] has a matching date; a TTM quarter whose
          own date happens to equal the annual balance's own date
          (Q4/FYE) ALSO gets it; a TTM quarter that doesn't align
          falls through to tier 4, same as before this task (since
          there's no quarterly balance sheet to match against).
  PART 4: _eps_series_estimated() - a "computed_period_end_shares" row
          is NOT marked estimated (unlike "computed_current_shares").
  PART 5: _build_retained_earnings()'s "EPS (TTM)" extra_note reads
          "Calculated from net income / period-end shares (Yahoo does
          not supply EPS to our server)." when the latest FY's own
          method is "computed_period_end_shares".
  PART 6: the share-class/ADR basis-mismatch guard still fires on top
          of a period-end-shares-computed TTM figure when it disagrees
          badly with info["trailingEps"] - the guard runs independent
          of which tier produced the value (BRK-B-shaped scenario).
  PART 7: fundamentals_data._log_eps_diag()'s new has_ord_shares_
          annual/has_ord_shares_q fields and eps_method reflecting the
          new tier, on a real MCD-shaped bundle.
  PART 8: auto_compounder_engine.ENGINE_VERSION bumped to >= 58.
  PART 9: the TASK 94b-diag raw-payload diagnostic is fully removed
          from fundamentals_data (no _log_eps_raw_diag/_eps_raw_diag_
          url/_fetch_eps_raw_timeseries/_eps_raw_diag_parse_types left
          on the module).

Full suite, 0 failures required alongside this file, and
test_director_task92b_eps_diag_log.py/test_director_task94_eps_
resolver.py/test_director_task94a_eps_estimated_propagation.py and
every ENGINE_VERSION-asserting test file must still pass.

Run: python3 tests/test_director_task94c_eps_period_end_shares.py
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


import pandas as pd

import auto_compounder_engine as ace
import fundamentals_data as fd

# ======================================================================
# PART 1: _ordinary_shares_near()
# ======================================================================
print("PART 1: _ordinary_shares_near()")

_balance = pd.DataFrame(
    {
        pd.Timestamp("2023-12-31"): [1000.0],
        pd.Timestamp("2022-12-31"): [1010.0],
        pd.Timestamp("2021-12-31"): [1020.0],
    },
    index=["Ordinary Shares Number"],
)
check("1a: exact date match", ace._ordinary_shares_near(_balance, pd.Timestamp("2023-12-31")) == 1000.0)
check("1b: a near match (5 days off) still within the 10-day window",
      ace._ordinary_shares_near(_balance, pd.Timestamp("2023-12-26")) == 1000.0)
check("1c: outside the 10-day window -> None",
      ace._ordinary_shares_near(_balance, pd.Timestamp("2023-06-30")) is None)
check("1d: no 'Ordinary Shares Number' row at all -> None",
      ace._ordinary_shares_near(pd.DataFrame({pd.Timestamp("2023-12-31"): [1.0]}, index=["Other Row"]),
                                 pd.Timestamp("2023-12-31")) is None)
check("1e: None balance_df -> None", ace._ordinary_shares_near(None, pd.Timestamp("2023-12-31")) is None)
check("1f: empty balance_df -> None", ace._ordinary_shares_near(pd.DataFrame(), pd.Timestamp("2023-12-31")) is None)
check("1g: unparseable col -> None", ace._ordinary_shares_near(_balance, "not-a-date") is None)

_balance_multi = pd.DataFrame(
    {
        pd.Timestamp("2023-12-28"): [500.0],
        pd.Timestamp("2023-12-31"): [900.0],
    },
    index=["Ordinary Shares Number"],
)
check("1h: multiple columns within range -> picks the CLOSEST one (exact 2023-12-31 over the 3-day-off column)",
      ace._ordinary_shares_near(_balance_multi, pd.Timestamp("2023-12-31")) == 900.0)

# ======================================================================
# PART 2: _resolve_eps_at_col() tier integration.
# ======================================================================
print("PART 2: _resolve_eps_at_col() tier integration")

_MCD_INCOME = pd.DataFrame(
    {
        pd.Timestamp("2023-12-31"): [8000.0],
        pd.Timestamp("2022-12-31"): [7500.0],
    },
    index=["Net Income"],
)
_MCD_BALANCE = pd.DataFrame(
    {
        pd.Timestamp("2023-12-31"): [740.0],
        pd.Timestamp("2022-12-31"): [750.0],
    },
    index=["Ordinary Shares Number"],
)

v, m = ace._resolve_eps_at_col(_MCD_INCOME, pd.Timestamp("2023-12-31"), current_shares=742.0, balance_df=_MCD_BALANCE)
check("2a: MCD/PEP-shaped (no EPS row, no avg-shares row, balance has matching Ordinary Shares Number) -> "
      "computed_period_end_shares", m == "computed_period_end_shares")
check("2b: value = NI / period-end shares - TASK 96 item 1 (10 Dec 2026): now the "
      "OPENING/CLOSING average (740+750)/2 = 745, not closing (740) alone, since "
      "_MCD_BALANCE carries both this column's own closing date (2023-12-31, 740) and "
      "the prior fiscal year's own closing = opening (2022-12-31, 750)",
      abs(v - (8000.0 / 745.0)) < 1e-9)

v2, m2 = ace._resolve_eps_at_col(_MCD_INCOME, pd.Timestamp("2023-12-31"), current_shares=742.0, balance_df=None)
check("2c: balance_df missing entirely -> falls through to tier 4 (computed_current_shares)",
      m2 == "computed_current_shares" and abs(v2 - (8000.0 / 742.0)) < 1e-9)

_balance_far = pd.DataFrame({pd.Timestamp("2010-12-31"): [900.0]}, index=["Ordinary Shares Number"])
v3, m3 = ace._resolve_eps_at_col(_MCD_INCOME, pd.Timestamp("2023-12-31"), current_shares=742.0, balance_df=_balance_far)
check("2d: balance only has a column >10 days away -> tier 3 not used, falls to tier 4",
      m3 == "computed_current_shares" and abs(v3 - (8000.0 / 742.0)) < 1e-9)

# Tier 1 (reported) and tier 2 (avg shares) still take priority over the new tier 3.
_reported_income = pd.DataFrame(
    {pd.Timestamp("2023-12-31"): [8000.0, 10.5]}, index=["Net Income", "Basic EPS"],
)
v4, m4 = ace._resolve_eps_at_col(_reported_income, pd.Timestamp("2023-12-31"), current_shares=742.0, balance_df=_MCD_BALANCE)
check("2e: a reported Basic EPS row still wins over the new tier (tier 1 unchanged)",
      m4 == "reported" and v4 == 10.5)

_avg_shares_income = pd.DataFrame(
    {pd.Timestamp("2023-12-31"): [8000.0, 760.0]}, index=["Net Income", "Diluted Average Shares"],
)
v5, m5 = ace._resolve_eps_at_col(_avg_shares_income, pd.Timestamp("2023-12-31"), current_shares=742.0, balance_df=_MCD_BALANCE)
check("2f: a Diluted Average Shares row still wins over the new tier (tier 2 unchanged)",
      m5 == "computed_avg_shares" and abs(v5 - (8000.0 / 760.0)) < 1e-9)

# ======================================================================
# PART 3: _eps_series_detailed()/_resolve_eps_sum()/_half_year_
# cumulative_ttm() integration - all thread balance_df correctly.
# ======================================================================
print("PART 3: annual + quarterly integration")

_mcd_bundle = {
    "income": _MCD_INCOME, "income_q": pd.DataFrame(), "balance": _MCD_BALANCE,
    "dividends": {"dates": [], "amounts": []}, "prices_10y": {},
    "info": {"currentPrice": 300.0, "sharesOutstanding": 742.0},
}
_fy_detailed = ace._eps_series_detailed(_mcd_bundle)
check("3a: annual FY column gets computed_period_end_shares when bundle['balance'] has a matching date",
      _fy_detailed[0][2] == "computed_period_end_shares")
check("3b: the FY value matches NI / period-end shares - TASK 96 item 1: the opening/"
      "closing average (745), same as CHECK 2b above",
      abs(_fy_detailed[0][1] - (8000.0 / 745.0)) < 1e-9)

# TASK 94c's own limitation (no quarterly balance sheet anywhere in
# this codebase, "no new Yahoo calls"): a quarterly TTM sum only gets
# the new tier for whichever ONE of its columns happens to land on the
# single annual balance sheet's own date (here, 2023-12-31) - the
# other 3 quarters still fall through to current_shares, exactly as
# before this task. Proven by comparing the resolved TOTAL with and
# without balance_df: only the matching quarter's own contribution
# changes (the period-end divisor - TASK 96: the opening/closing
# average, 745 here - vs 742 current shares).
_mcd_q = pd.DataFrame(
    {
        pd.Timestamp("2023-12-31"): [2100.0], pd.Timestamp("2023-09-30"): [1900.0],
        pd.Timestamp("2023-06-30"): [2000.0], pd.Timestamp("2023-03-31"): [1850.0],
    },
    index=["Net Income"],
)
_q_cols = [(c, c.date()) for c in _mcd_q.columns]
_sum, _any_flagged = ace._resolve_eps_sum(_mcd_q, _q_cols, current_shares=742.0, balance_df=_MCD_BALANCE)
_sum_nb, _any_flagged_nb = ace._resolve_eps_sum(_mcd_q, _q_cols, current_shares=742.0, balance_df=None)
check("3c: _resolve_eps_sum() resolves a real value either way", _sum is not None and _sum_nb is not None)
check("3d: passing balance_df changes the total - the 2023-12-31 quarter now uses the matching "
      "period-end share count (740) instead of current_shares (742)",
      abs(_sum - _sum_nb) > 1e-9)
check("3e: without balance_df, every quarter falls through to current_shares (still flagged)",
      _any_flagged_nb is True)

# _half_year_cumulative_ttm() also threads balance_df - a full-fiscal-
# year-gap column (330-400 days after last_annual_end) returns v_newest
# alone, which itself goes through the new tier when its own date
# matches the balance sheet's.
_half_q = pd.DataFrame(
    {pd.Timestamp("2023-12-31"): [2100.0], pd.Timestamp("2022-12-31"): [1950.0]}, index=["Net Income"],
)
_half_cols = [(c, c.date()) for c in _half_q.columns]
v7, _ = ace._half_year_cumulative_ttm(
    _half_q, _half_cols, last_annual_end=pd.Timestamp("2022-12-31").date(),
    current_shares=742.0, balance_df=_MCD_BALANCE)
v7_nb, _ = ace._half_year_cumulative_ttm(
    _half_q, _half_cols, last_annual_end=pd.Timestamp("2022-12-31").date(),
    current_shares=742.0, balance_df=None)
check("3f: _half_year_cumulative_ttm() also threads balance_df through to a real value difference",
      v7 is not None and v7_nb is not None and abs(v7 - v7_nb) > 1e-9)

# A quarter that does NOT align with any annual balance date falls
# through to tier 4 (current_shares) - exactly the pre-task behaviour.
v6, m6 = ace._resolve_eps_at_col(_mcd_q, pd.Timestamp("2023-09-30"), current_shares=742.0, balance_df=_MCD_BALANCE)
check("3g: a quarterly column far from any annual balance date falls through to computed_current_shares",
      m6 == "computed_current_shares")

# ======================================================================
# PART 4: _eps_series_estimated() - NOT estimated.
# ======================================================================
print("PART 4: _eps_series_estimated() - computed_period_end_shares is NOT estimated")

_rows, _basis_mismatch = ace._eps_series_estimated(_mcd_bundle)
check("4a: the FY row's own 'estimated' flag is False for computed_period_end_shares",
      _rows[0][2] is False)
check("4b: basis_mismatch itself is False (no trailingEps in this fixture's info to compare against)",
      _basis_mismatch is False)

# Contrast: a current-shares (tier 4) row IS estimated.
_mcd_bundle_no_balance = dict(_mcd_bundle)
_mcd_bundle_no_balance["balance"] = None
_rows_nb, _ = ace._eps_series_estimated(_mcd_bundle_no_balance)
check("4c: contrast - with no balance sheet at all, the same FY row falls to tier 4 and IS estimated",
      _rows_nb[0][2] is True)

# ======================================================================
# PART 5: "EPS (TTM)" extra_note.
# ======================================================================
print("PART 5: _build_retained_earnings() EPS (TTM) extra_note")

# The note is driven by the LATEST FY's own resolver method (already
# proven "computed_period_end_shares" in PART 3a), independent of how
# the TTM figure itself resolves - give the quarterly statement a
# plainly-reported Basic EPS row (tier 1, never flagged) dated well
# after the annual statement's own latest column, so the TTM branch
# computes cleanly rather than falling back to a missing trailingEps.
_mcd_bundle_ttm_ok = dict(_mcd_bundle)
_mcd_bundle_ttm_ok["income_q"] = pd.DataFrame(
    {
        pd.Timestamp("2024-09-30"): [1.0], pd.Timestamp("2024-06-30"): [1.1],
        pd.Timestamp("2024-03-31"): [0.9], pd.Timestamp("2023-12-31"): [1.2],
    },
    index=["Basic EPS"],
)
_sections = ace._build_retained_earnings(_mcd_bundle_ttm_ok, "MCD", ref={})
_eps_ttm_metric = next(m for m in _sections["metrics"] if m["label"] == "EPS (TTM)")
check("5a: EPS (TTM)'s own comment carries the period-end-shares note (extra_note, with no "
      "workbook reference comment to prepend since ref={} here)",
      _eps_ttm_metric["comment"] == "Calculated from net income / period-end shares "
                                     "(Yahoo does not supply EPS to our server).")
check("5b: EPS (TTM) is NOT flagged red (period-end-shares is not an estimate)",
      _eps_ttm_metric["flagged"] is False)

# ======================================================================
# PART 6: share-class/ADR basis-mismatch guard still fires.
# ======================================================================
print("PART 6: basis-mismatch guard still fires on top of the new tier")

_brkb_income = pd.DataFrame(
    {
        pd.Timestamp("2023-12-31"): [9000.0],
        pd.Timestamp("2022-12-31"): [8500.0],
    },
    index=["Net Income"],
)
_brkb_balance = pd.DataFrame(
    {pd.Timestamp("2023-12-31"): [1.5], pd.Timestamp("2022-12-31"): [1.5]},  # BRK-A-shaped: tiny share count
    index=["Ordinary Shares Number"],
)
_brkb_bundle = {
    "income": _brkb_income, "income_q": pd.DataFrame(), "balance": _brkb_balance,
    "dividends": {"dates": [], "amounts": []}, "prices_10y": {},
    # trailingEps shaped like BRK-B's OWN (much smaller) per-share basis - computing
    # NI / 1.5 shares gives a huge number, wildly outside [0.67, 1.5] x trailingEps.
    "info": {"currentPrice": 300.0, "sharesOutstanding": 1.5, "trailingEps": 4.0},
}
_, _, _brkb_basis_mismatch, _ = ace._eps_ttm_core(_brkb_bundle, ticker="BRKB")
check("6: the basis-mismatch guard still fires for a wildly-off period-end-shares computation",
      _brkb_basis_mismatch is True)

# ======================================================================
# PART 7: fundamentals_data._log_eps_diag() new fields.
# ======================================================================
print("PART 7: _log_eps_diag() has_ord_shares_annual/has_ord_shares_q + eps_method")

import contextlib
import io

_buf = io.StringIO()
with contextlib.redirect_stdout(_buf):
    fd._log_eps_diag("MCD", {
        "income": _MCD_INCOME, "income_q": pd.DataFrame(), "balance": _MCD_BALANCE,
        "info": {"sharesOutstanding": 742.0}, "meta": {"source": "yfinance", "statement_years": 2},
    })
_line = next(l for l in _buf.getvalue().splitlines() if l.startswith("[eps_diag] MCD"))
check("7a: has_ord_shares_annual=True (the balance sheet carries the row)", "has_ord_shares_annual=True" in _line)
check("7b: has_ord_shares_q=False (no quarterly balance sheet exists anywhere in this codebase)",
      "has_ord_shares_q=False" in _line)
check("7c: eps_method=computed_period_end_shares", "eps_method=computed_period_end_shares" in _line)

# ======================================================================
# PART 8: ENGINE_VERSION bump.
# ======================================================================
print("PART 8: ENGINE_VERSION bump")

check("8: ENGINE_VERSION is >= 58 (bumped from 57 for TASK 94c's new resolver tier)",
      ace.ENGINE_VERSION >= 58)

# ======================================================================
# PART 9: TASK 94b-diag's raw-payload diagnostic fully removed.
# ======================================================================
print("PART 9: TASK 94b-diag raw-payload diagnostic removed")

for _name in ("_log_eps_raw_diag", "_eps_raw_diag_url", "_fetch_eps_raw_timeseries", "_eps_raw_diag_parse_types"):
    check(f"9: fundamentals_data.{_name} no longer exists", not hasattr(fd, _name))

# ======================================================================
print(f"\n{passed} passed, {failed} failed")
if failed:
    sys.exit(1)
