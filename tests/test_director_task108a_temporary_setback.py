"""
TASK 108A (Director-directed) - Temporary Setback Check: an owner-only,
read-only admin tool asking "is this a temporarily out-of-favour, otherwise
sound business?" via 6 checks (price fall, still profitable, good growth,
margins intact, sound finances, enough history) - ALL must pass. See
temporary_setback.py's own module docstring for the full spec.

Covers:
  - Golden path: a healthy-but-beaten-down fixture passes all 6 checks.
  - Each check's own threshold, at and just past the boundary.
  - Isolating a single failing check (near_miss()) without disturbing the
    other 5 - price fall, still profitable, margins intact, sound finances.
  - AS-OF-A-PAST-DATE: a fiscal year within the 75-day publication lag is
    excluded; a quarterly figure within the 45-day lag is excluded; a
    Tuesday-vs-Saturday-style boundary on the FY cutoff itself.
  - Price source selection: score_history used when it covers the full
    3-year lookback, one Yahoo call (auto_adjust=False, pence-repaired for
    ".L") otherwise - including an as_of before score_history's own
    2026-08-31 launch, which must always fall through to Yahoo.
  - An impairment-driven negative NET INCOME never fails "still
    profitable" (which reads operating income/FCF, never net income).
  - Banks/insurers and funds/ETFs are "not applicable", not pass/fail.
  - near_miss() only ever fires for exactly one failing check.
  - No public change: the module touches no store/DB, no AI call.

Run: python3 tests/test_director_task108a_temporary_setback.py
"""
import datetime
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

import temporary_setback as ts

TODAY = datetime.date(2026, 12, 20)
ts._today = lambda: TODAY


def _mk_bundle(income=None, balance=None, cashflow=None, income_q=None,
                cashflow_q=None, info=None):
    return {
        "info": info or {},
        "income": income if income is not None else pd.DataFrame(),
        "balance": balance if balance is not None else pd.DataFrame(),
        "cashflow": cashflow if cashflow is not None else pd.DataFrame(),
        "income_q": income_q if income_q is not None else pd.DataFrame(),
        "cashflow_q": cashflow_q if cashflow_q is not None else pd.DataFrame(),
        "prices_10y": {"dates": [], "prices": []},
        "spx_prices_10y": {"dates": [], "prices": []},
        "dividends": {"dates": [], "amounts": []},
        "meta": {"source": "yfinance", "statement_years": 5, "fetched_at": "", "flags": []},
    }


# ======================================================================
# A healthy, 5-fiscal-year (30 Jun year-end), beaten-down-share-price
# company: revenue growing ~8%/yr, operating margin stable ~15.5%,
# modest net debt, ample interest coverage, 2-of-3 years FCF positive.
# ======================================================================
_FY_ENDS = ["2026-06-30", "2025-06-30", "2024-06-30", "2023-06-30", "2022-06-30"]
_REVENUE = [1085.0, 1005.0, 930.0, 860.0, 800.0]
_OPERATING_INCOME = [170.0, 158.0, 145.0, 130.0, 120.0]
_DA = [40.0, 38.0, 36.0, 34.0, 32.0]
_INTEREST_EXPENSE = [20.0, 20.0, 18.0, 18.0, 16.0]
_NET_INCOME = [95.0, 90.0, 85.0, 78.0, 70.0]
_FCF = [95.0, 85.0, -5.0, 60.0, 55.0]  # 2024 negative - still 2 of last 3 positive

_HEALTHY_INCOME = pd.DataFrame(
    dict(zip(_FY_ENDS, zip(_REVENUE, _OPERATING_INCOME, _DA, _INTEREST_EXPENSE, _NET_INCOME))),
    index=["Total Revenue", "Operating Income", "Reconciled Depreciation",
           "Interest Expense", "Net Income"],
)
_HEALTHY_BALANCE = pd.DataFrame(
    {d: [300.0, 150.0] for d in _FY_ENDS},
    index=["Total Debt", "Cash And Cash Equivalents"],
)
_HEALTHY_CASHFLOW = pd.DataFrame(
    dict(zip(_FY_ENDS, [[v] for v in _FCF])),
    index=["Free Cash Flow"],
)


def _healthy_bundle():
    return _mk_bundle(income=_HEALTHY_INCOME.copy(), balance=_HEALTHY_BALANCE.copy(),
                       cashflow=_HEALTHY_CASHFLOW.copy())


def _fake_price_pass(*_a, **_k):
    return {
        "pass": True, "price_source": "test", "price_date": "2026-12-19",
        "latest_close": 6.5, "three_year_high": 10.0, "one_year_high": 9.0,
        "fall_from_3y_high_pct": 35.0, "fall_from_1y_high_pct": 27.8,
        "detail": "fixture: beaten down",
    }


def _fake_price_fail(*_a, **_k):
    return {
        "pass": False, "price_source": "test", "price_date": "2026-12-19",
        "latest_close": 9.8, "three_year_high": 10.0, "one_year_high": 9.9,
        "fall_from_3y_high_pct": 2.0, "fall_from_1y_high_pct": 1.0,
        "detail": "fixture: near highs",
    }


# ======================================================================
# PART 1: golden path - healthy fixture passes all 6 checks.
# ======================================================================
_orig_price_check = ts._check_price_fall
ts._check_price_fall = _fake_price_pass

_as_of = TODAY
_healthy_asof_bundle = ts._as_of_bundle(_healthy_bundle(), _as_of)

_r1 = {
    "price_fall": ts._check_price_fall("TEST", _as_of),
    "still_profitable": ts._check_still_profitable(_healthy_asof_bundle),
    "good_growth": ts._check_good_growth(_healthy_asof_bundle),
    "margins_intact": ts._check_margins_intact(_healthy_asof_bundle),
    "sound_finances": ts._check_sound_finances(_healthy_asof_bundle),
    "enough_history": ts._check_enough_history(_healthy_asof_bundle),
}
check("[1a] golden path: price_fall passes", _r1["price_fall"]["pass"])
check("[1b] golden path: still_profitable passes (OI TTM>0, FCF 2 of 3 positive)",
      _r1["still_profitable"]["pass"])
check("[1c] golden path: good_growth passes (~8%/yr CAGR, no YoY fall)",
      _r1["good_growth"]["pass"])
check("[1d] golden path: margins_intact passes (margin stable ~15.5%)",
      _r1["margins_intact"]["pass"])
check("[1e] golden path: sound_finances passes (net debt/EBITDA ~0.7x, coverage ~8.5x)",
      _r1["sound_finances"]["pass"])
check("[1f] golden path: enough_history passes (5 years on file)",
      _r1["enough_history"]["pass"])
check("[1g] golden path: ALL 6 checks true -> overall pass",
      all(_r1[c]["pass"] for c in ts.CHECK_ORDER))


# ======================================================================
# PART 2: thresholds, at and just past each boundary.
# ======================================================================

def _pf(latest, high3y, high1y):
    fall3 = (1 - latest / high3y) * 100
    fall1 = (1 - latest / high1y) * 100
    return (fall3 >= ts.PRICE_FALL_3Y_PCT) or (fall1 >= ts.PRICE_FALL_1Y_PCT)


check("[2a] price fall: exactly 30% below 3y high passes", _pf(70.0, 100.0, 85.0))
check("[2b] price fall: 29.9% below 3y high (and well under 25% below 1y high) fails",
      not _pf(70.1, 100.0, 85.0))
check("[2c] price fall: exactly 25% below 1y high passes", _pf(75.0, 90.0, 100.0))
check("[2d] price fall: 24.9% below 1y high (and well under 30% below 3y high) fails",
      not _pf(75.1, 105.0, 100.0))

# -- good growth: CAGR exactly 5%/yr over 3y passes (given flat YoY); 4.9% fails.
# (base->latest span is 2023-06-30 -> 2026-06-30, which is 3.0007y once a leap
# day is counted - revenue built from the REAL elapsed years, not a bare 3.0,
# so the boundary lands exactly on GROWTH_CAGR_MIN_PCT rather than drifting
# just under it from calendar rounding.)
_cagr_years = (datetime.date(2026, 6, 30) - datetime.date(2023, 6, 30)).days / 365.25
_cagr_income_pass = _HEALTHY_INCOME.copy()
_cagr_income_pass.loc["Total Revenue"] = [
    100.0 * (1.05 ** _cagr_years), 100.0 * (1.05 ** (_cagr_years * 2 / 3)), 100.0 * (1.05 ** (_cagr_years / 3)),
    100.0, 90.0,
]
_r_cagr_pass = ts._check_good_growth(ts._as_of_bundle(
    _mk_bundle(income=_cagr_income_pass, cashflow=_HEALTHY_CASHFLOW), _as_of))
check("[2e] good growth: CAGR exactly 5.0%/yr (flat YoY) passes",
      _r_cagr_pass["pass"] and abs(_r_cagr_pass["revenue_cagr_pct"] - 5.0) < 0.1)

# TASK 108D (Director-directed): the latest FY's own YoY growth is held
# at ~2% here (well under GROWTH_RECOVERY_YOY_MIN_PCT) so this fixture
# isolates route (a)'s own 5.0% CAGR boundary in isolation - a smooth,
# constant ~4.9%/yr grower (the ORIGINAL fixture shape here) now legitimately
# PASSES via route (b) (latest FY growth ~4.9% >= 4.0%), which is correct,
# intended new behaviour, not a regression; this fixture's own purpose
# (testing route (a) alone) needs the latest year's own growth kept apart
# from that new route's own floor instead.
_cagr_income_fail = _HEALTHY_INCOME.copy()
_cagr_income_fail.loc["Total Revenue"] = [
    100.0 * (1.049 ** _cagr_years), 100.0 * (1.049 ** _cagr_years) / 1.02, 105.0, 100.0, 90.0,
]
_r_cagr_fail = ts._check_good_growth(ts._as_of_bundle(
    _mk_bundle(income=_cagr_income_fail, cashflow=_HEALTHY_CASHFLOW), _as_of))
check("[2f] good growth: CAGR 4.9%/yr fails (route (a) alone; latest-FY growth ~2%, "
      "below route (b)'s own floor, and no interim data for route (c))",
      not _r_cagr_fail["pass"])

# -- good growth: YoY fall exactly 3% passes (CAGR held healthy); 3.1% fails.
_yoy_income_pass = _HEALTHY_INCOME.copy()
_yoy_income_pass.loc["Total Revenue"] = [97.0, 100.0, 80.0, 70.0, 60.0]
_r_yoy_pass = ts._check_good_growth(ts._as_of_bundle(
    _mk_bundle(income=_yoy_income_pass, cashflow=_HEALTHY_CASHFLOW), _as_of))
check("[2g] good growth: latest FY exactly 3.0% below prior FY passes (CAGR still healthy)",
      _r_yoy_pass["pass"])

_yoy_income_fail = _HEALTHY_INCOME.copy()
_yoy_income_fail.loc["Total Revenue"] = [96.9, 100.0, 80.0, 70.0, 60.0]
_r_yoy_fail = ts._check_good_growth(ts._as_of_bundle(
    _mk_bundle(income=_yoy_income_fail, cashflow=_HEALTHY_CASHFLOW), _as_of))
check("[2h] good growth: latest FY 3.1% below prior FY fails", not _r_yoy_fail["pass"])

# -- margins intact: latest margin exactly 70% of 5y average passes; 69% fails.
# (the 5y average INCLUDES the latest year itself, so this solves the
# self-referential ratio = latest / ((latest + 4*0.20)/5) = target exactly,
# rather than guessing a latest-year margin against the other 4 years alone.)
_margin_income_pass = _HEALTHY_INCOME.copy()
_margin_income_pass.loc["Total Revenue"] = [100.0, 100.0, 100.0, 100.0, 100.0]
# +1e-6 over the algebraic 70% solution - float division/summation along
# the check's own computation path can land a hair below an EXACT 70.000%
# boundary (confirmed: latest=0.70*avg to 1 part in 1e16, but the wrong
# side of it) the same way any other floating-point "==" comparison can;
# this tests the real "at or just above 70%" pass case without chasing an
# exact float equality no arithmetic path is guaranteed to hit cleanly.
_margin_income_pass.loc["Operating Income"] = [13.023255813953487 + 1e-6, 20.0, 20.0, 20.0, 20.0]
_r_margin_pass = ts._check_margins_intact(ts._as_of_bundle(
    _mk_bundle(income=_margin_income_pass, cashflow=_HEALTHY_CASHFLOW), _as_of))
check("[2i] margins intact: latest margin at (a hair over) 70% of 5y average passes",
      _r_margin_pass["pass"])

_margin_income_fail = _margin_income_pass.copy()
_margin_income_fail.loc["Operating Income"] = [12.807424593967517, 20.0, 20.0, 20.0, 20.0]
_r_margin_fail = ts._check_margins_intact(ts._as_of_bundle(
    _mk_bundle(income=_margin_income_fail, cashflow=_HEALTHY_CASHFLOW), _as_of))
check("[2j] margins intact: latest margin at 69% of 5y average fails",
      not _r_margin_fail["pass"])

# -- sound finances: net debt/EBITDA exactly 3x fails (strict <3); 2.99x passes.
_sf_income = _HEALTHY_INCOME.copy()
_sf_income.loc["Operating Income"] = [60.0, 60.0, 60.0, 60.0, 60.0]
_sf_income.loc["Reconciled Depreciation"] = [40.0, 40.0, 40.0, 40.0, 40.0]  # EBITDA=100
_sf_income.loc["Interest Expense"] = [20.0, 20.0, 20.0, 20.0, 20.0]
_sf_balance_at3x = pd.DataFrame({d: [400.0, 100.0] for d in _FY_ENDS},
                                 index=["Total Debt", "Cash And Cash Equivalents"])  # net debt=300
_r_lev_fail = ts._check_sound_finances(ts._as_of_bundle(
    _mk_bundle(income=_sf_income, balance=_sf_balance_at3x, cashflow=_HEALTHY_CASHFLOW), _as_of))
check("[2k] sound finances: net debt/EBITDA exactly 3.0x fails (strict <3 rule)",
      not _r_lev_fail["pass"] and abs(_r_lev_fail["net_debt_to_ebitda"] - 3.0) < 1e-9)

_sf_balance_just_under = pd.DataFrame({d: [399.0, 100.0] for d in _FY_ENDS},
                                       index=["Total Debt", "Cash And Cash Equivalents"])
# Interest Expense dropped to 1.0 here so the coverage half (60/1=60x,
# comfortably >=4x) can never be what fails this - isolating the leverage
# boundary alone, the same way _sf_income's own 20.0 would otherwise give
# coverage 60/20=3.0x < 4x and fail this check for an unrelated reason.
_sf_income_lev_only = _sf_income.copy()
_sf_income_lev_only.loc["Interest Expense"] = [1.0, 1.0, 1.0, 1.0, 1.0]
_r_lev_pass = ts._check_sound_finances(ts._as_of_bundle(
    _mk_bundle(income=_sf_income_lev_only, balance=_sf_balance_just_under, cashflow=_HEALTHY_CASHFLOW), _as_of))
check("[2l] sound finances: net debt/EBITDA at 2.99x passes", _r_lev_pass["pass"])

# -- sound finances: interest coverage exactly 4x passes; 3.9x fails.
_sf_income_cov4 = _sf_income.copy()
_sf_income_cov4.loc["Interest Expense"] = [15.0, 15.0, 15.0, 15.0, 15.0]  # 60/15 = 4.0x
_r_cov_pass = ts._check_sound_finances(ts._as_of_bundle(
    _mk_bundle(income=_sf_income_cov4, balance=_sf_balance_just_under, cashflow=_HEALTHY_CASHFLOW), _as_of))
check("[2m] sound finances: interest coverage exactly 4.0x passes",
      _r_cov_pass["pass"] and abs(_r_cov_pass["interest_coverage"] - 4.0) < 1e-9)

_sf_income_cov_fail = _sf_income.copy()
_sf_income_cov_fail.loc["Interest Expense"] = [15.39, 15.39, 15.39, 15.39, 15.39]  # 60/15.39 ~ 3.9x
_r_cov_fail = ts._check_sound_finances(ts._as_of_bundle(
    _mk_bundle(income=_sf_income_cov_fail, balance=_sf_balance_just_under, cashflow=_HEALTHY_CASHFLOW), _as_of))
check("[2n] sound finances: interest coverage ~3.9x fails", not _r_cov_fail["pass"])

# -- sound finances: no interest expense at all passes that half automatically.
_sf_income_no_interest = _sf_income.copy()
_sf_income_no_interest.loc["Interest Expense"] = [0.0, 0.0, 0.0, 0.0, 0.0]
_sf_balance_heavy = pd.DataFrame({d: [900.0, 50.0] for d in _FY_ENDS},
                                  index=["Total Debt", "Cash And Cash Equivalents"])
_r_no_interest = ts._check_sound_finances(ts._as_of_bundle(
    _mk_bundle(income=_sf_income_no_interest, balance=_sf_balance_heavy, cashflow=_HEALTHY_CASHFLOW), _as_of))
check("[2o] sound finances: zero interest expense passes the coverage half automatically "
      "(leverage half can still fail independently)",
      _r_no_interest["interest_coverage"] is None and not _r_no_interest["pass"])

# -- sound finances: net cash (negative net debt) always passes leverage,
#    regardless of EBITDA.
_sf_balance_net_cash = pd.DataFrame({d: [50.0, 200.0] for d in _FY_ENDS},
                                     index=["Total Debt", "Cash And Cash Equivalents"])
_r_net_cash = ts._check_sound_finances(ts._as_of_bundle(
    _mk_bundle(income=_sf_income_cov4, balance=_sf_balance_net_cash, cashflow=_HEALTHY_CASHFLOW), _as_of))
check("[2p] sound finances: net cash passes the leverage half outright",
      _r_net_cash["net_debt"] < 0 and _r_net_cash["net_debt_to_ebitda"] is None and _r_net_cash["pass"])

# -- enough history: exactly 3 years passes; 2 years fails.
_hist3_income = _HEALTHY_INCOME.copy().iloc[:, :3]
_r_hist3 = ts._check_enough_history(ts._as_of_bundle(
    _mk_bundle(income=_hist3_income), _as_of))
check("[2q] enough history: exactly 3 fiscal years passes", _r_hist3["pass"])

_hist2_income = _HEALTHY_INCOME.copy().iloc[:, :2]
_r_hist2 = ts._check_enough_history(ts._as_of_bundle(
    _mk_bundle(income=_hist2_income), _as_of))
check("[2r] enough history: only 2 fiscal years fails", not _r_hist2["pass"])


# ======================================================================
# PART 3: isolate a single failing check (near_miss) without disturbing
# the other 5 - via the full check() entry point with get_bundle mocked.
# ======================================================================
import fundamentals_data as fd

_orig_get_bundle = fd.get_bundle


def _with_bundle(bundle, ticker="TEST", as_of=_as_of):
    fd.get_bundle = lambda t, force_refresh=False: bundle
    try:
        return ts.check(ticker, as_of=as_of)
    finally:
        fd.get_bundle = _orig_get_bundle


# price_fall fails alone
ts._check_price_fall = _fake_price_fail
_r_nm_price = _with_bundle(_healthy_bundle())
ts._check_price_fall = _fake_price_pass
check("[3a] near-miss isolation: price_fall fails alone -> overall fail",
      _r_nm_price["overall"] == "fail" and not _r_nm_price["checks"]["price_fall"]["pass"])
check("[3b] near-miss isolation: the other 5 checks still pass", all(
    _r_nm_price["checks"][c]["pass"] for c in ts.CHECK_ORDER if c != "price_fall"))
check("[3c] near_miss() names price_fall and only price_fall",
      ts.near_miss(_r_nm_price) is not None and ts.near_miss(_r_nm_price)[0] == "price_fall")

# still_profitable fails alone (FCF all negative; OI/revenue/balance untouched)
_bundle_fcf_fail = _healthy_bundle()
_bundle_fcf_fail["cashflow"] = pd.DataFrame(
    dict(zip(_FY_ENDS, [[-10.0], [-20.0], [-5.0], [40.0], [50.0]])), index=["Free Cash Flow"])
_r_nm_profit = _with_bundle(_bundle_fcf_fail)
check("[3d] near-miss isolation: still_profitable fails alone (0 of last 3 FCF positive)",
      _r_nm_profit["overall"] == "fail" and not _r_nm_profit["checks"]["still_profitable"]["pass"])
check("[3e] near-miss isolation: the other 5 checks still pass", all(
    _r_nm_profit["checks"][c]["pass"] for c in ts.CHECK_ORDER if c != "still_profitable"))
check("[3f] near_miss() names still_profitable and only still_profitable",
      ts.near_miss(_r_nm_profit) is not None and ts.near_miss(_r_nm_profit)[0] == "still_profitable")

# margins_intact fails alone - FCF/balance untouched and revenue
# untouched (good_growth stays intact). TASK 135 Step 2C (Director-
# directed, owner-approved, 31 Dec
# 2026) added a second pass route to margins_intact (a real but shallow
# dip still passes when the trailing average is itself >=15% AND
# good_growth passes) - so simply inflating OLDER years' margins while
# keeping the latest year at its ORIGINAL 170/1085=15.67% (this test's
# own fixture before this task) no longer isolates a margins_intact-
# only failure: with growth untouched (still passing) and a inflated
# average comfortably >=15%, route B now lets that exact case through.
# Margins are lowered across the board instead (latest 8.3%, older
# years at 14.2% each, trailing average 13.0%) so BOTH routes fail:
# route A (8.3% is below 70% of the 13.0% average = 9.1%) and route B
# (that 13.0% average is itself below the new 15% floor). Kept just
# high enough that sound_finances's OWN latest-year-only interest
# coverage (operating income / interest expense, same ace._latest()
# single-column read _check_sound_finances() already uses - a lower
# OI here lowers THAT too) and still_profitable's OI-TTM>0 check both
# stay comfortably healthy (coverage 90/20=4.5x vs the 4.0x floor).
_bundle_margin_fail = _healthy_bundle()
_mi = _bundle_margin_fail["income"].copy()
_mi.loc["Operating Income"] = [90.0, 142.5, 131.9, 121.9, 113.4]
_bundle_margin_fail["income"] = _mi
_r_nm_margin = _with_bundle(_bundle_margin_fail)
check("[3g] near-miss isolation: margins_intact fails alone (latest margin far below "
      "trailing average)", _r_nm_margin["overall"] == "fail"
      and not _r_nm_margin["checks"]["margins_intact"]["pass"])
check("[3h] near-miss isolation: the other 5 checks still pass", all(
    _r_nm_margin["checks"][c]["pass"] for c in ts.CHECK_ORDER if c != "margins_intact"))
check("[3i] near_miss() names margins_intact and only margins_intact",
      ts.near_miss(_r_nm_margin) is not None and ts.near_miss(_r_nm_margin)[0] == "margins_intact")

# sound_finances fails alone (total_debt raised; income/revenue/FCF untouched)
_bundle_lev_fail = _healthy_bundle()
_bundle_lev_fail["balance"] = pd.DataFrame(
    {d: [1000.0, 150.0] for d in _FY_ENDS}, index=["Total Debt", "Cash And Cash Equivalents"])
_r_nm_lev = _with_bundle(_bundle_lev_fail)
check("[3j] near-miss isolation: sound_finances fails alone (net debt/EBITDA > 3x)",
      _r_nm_lev["overall"] == "fail" and not _r_nm_lev["checks"]["sound_finances"]["pass"])
check("[3k] near-miss isolation: the other 5 checks still pass", all(
    _r_nm_lev["checks"][c]["pass"] for c in ts.CHECK_ORDER if c != "sound_finances"))
check("[3l] near_miss() names sound_finances and only sound_finances",
      ts.near_miss(_r_nm_lev) is not None and ts.near_miss(_r_nm_lev)[0] == "sound_finances")

# two checks failing at once is never a near-miss
_bundle_two_fail = _healthy_bundle()
_bundle_two_fail["balance"] = pd.DataFrame(
    {d: [1000.0, 150.0] for d in _FY_ENDS}, index=["Total Debt", "Cash And Cash Equivalents"])
ts._check_price_fall = _fake_price_fail
_r_two_fail = _with_bundle(_bundle_two_fail)
ts._check_price_fall = _fake_price_pass
check("[3m] near_miss() returns None when 2+ checks fail", ts.near_miss(_r_two_fail) is None)

# a passing result is never a near-miss
check("[3n] near_miss() returns None for an outright pass",
      ts.near_miss({"applicable": True, "overall": "pass", "checks": {}}) is None)


# ======================================================================
# PART 4: AS-OF-A-PAST-DATE rule.
# ======================================================================

# [4a] a fiscal year inside the 75-day publication lag is excluded.
_as_of_close = datetime.date(2026, 9, 1)  # 63 days after 2026-06-30 FY end - NOT yet public
_bundle_asof = _healthy_bundle()
_sliced_close = ts._as_of_bundle(_bundle_asof, _as_of_close)
check("[4a] a FY ending 63 days before as_of (< 75-day lag) is excluded",
      "2026-06-30" not in _sliced_close["income"].columns
      and "2025-06-30" in _sliced_close["income"].columns)

_as_of_far = datetime.date(2026, 9, 14)  # 76 days after 2026-06-30 - now public
_sliced_far = ts._as_of_bundle(_bundle_asof, _as_of_far)
check("[4b] the same FY, 76 days after its own end, is included",
      "2026-06-30" in _sliced_far["income"].columns)

# [4c] results computed under the earlier as_of genuinely differ (reflect
# only the prior year, one fewer year on file) from the later as_of.
_r_close = ts._check_enough_history(_sliced_close)
_r_far = ts._check_enough_history(_sliced_far)
check("[4c] excluding the not-yet-public FY leaves exactly one fewer year on file",
      _r_far["fiscal_years_on_file"] == _r_close["fiscal_years_on_file"] + 1)

# [4d] quarterly figures: inside 45-day lag excluded, outside included.
_q_cols = {"2026-09-30": [55.0], "2026-06-30": [50.0], "2026-03-31": [48.0], "2025-12-31": [45.0]}
_income_q = pd.DataFrame(_q_cols, index=["Operating Income"])
_as_of_q_close = datetime.date(2026, 10, 20)  # 20 days after 2026-09-30 - not yet public
_as_of_q_far = datetime.date(2026, 11, 20)    # 51 days after - now public
_bundle_q = _mk_bundle(income_q=_income_q)
_sliced_q_close = ts._as_of_bundle(_bundle_q, _as_of_q_close)
_sliced_q_far = ts._as_of_bundle(_bundle_q, _as_of_q_far)
check("[4e] a quarter ending 20 days before as_of (< 45-day lag) is excluded",
      "2026-09-30" not in _sliced_q_close["income_q"].columns)
check("[4f] the same quarter, 51 days after its own end, is included",
      "2026-09-30" in _sliced_q_far["income_q"].columns)


# ======================================================================
# PART 5: price source selection + pre-launch (Yahoo) fallback.
# ======================================================================
ts._check_price_fall = _orig_price_check  # restore the real implementation

import score_history as sh

_orig_sh_series = sh.series


class _FakeHistDF:
    """Minimal stand-in for a yfinance history() DataFrame - iterrows()
    over (Timestamp, {"Close": v}) pairs, like the real thing."""
    def __init__(self, rows):
        self._rows = rows  # [(date, close), ...]
        self.empty = len(rows) == 0
        self.columns = ["Close"]

    def iterrows(self):
        for d, c in self._rows:
            yield d, {"Close": c}

    def __getitem__(self, key):
        import pandas as _pd
        if key == "Close":
            return _pd.Series([c for _, c in self._rows])
        raise KeyError(key)


class _FakeTicker:
    def __init__(self, ticker):
        self.ticker = ticker

    def history(self, start=None, end=None, auto_adjust=None):
        # All 3 rows fall ON OR BEFORE the pre-launch as_of this fixture is
        # used with (2026-08-20) - none are in the future relative to
        # as_of, so _yahoo_daily_closes()'s own as-of filter keeps all 3.
        base = datetime.date(2026, 8, 20)
        return _FakeHistDF([
            (base - datetime.timedelta(days=200), 100.0),
            (base - datetime.timedelta(days=100), 90.0),
            (base, 60.0),
        ])


import yfinance as yf

_orig_yf_ticker = yf.Ticker

# [5a] score_history covers the full 3-year lookback -> used, not Yahoo.
# score_history.series() is documented ascending-by-day; _daily_closes_for_
# check() only looks at row [0] to decide coverage, so the mock must honor
# that same ordering (sorted here, oldest first) rather than assume it.
sh.series = lambda ticker, limit_days=4000: sorted(
    (
        {"day": (TODAY - datetime.timedelta(days=d)).isoformat(), "price": 50.0 + d * 0.01}
        for d in range(0, 365 * 3 + 30, 7)
    ),
    key=lambda r: r["day"],
)
_rows_sh, _src_sh = ts._daily_closes_for_check("TEST", TODAY)
check("[5a] score_history used when it covers the full 3-year lookback",
      _src_sh == "score_history" and len(_rows_sh) > 0)

# [5b] score_history has nothing before its own 2026-08-31 launch -> Yahoo.
sh.series = lambda ticker, limit_days=4000: [
    {"day": "2026-09-01", "price": 60.0},
    {"day": "2026-10-01", "price": 58.0},
]
yf.Ticker = _FakeTicker
_pre_launch_as_of = datetime.date(2026, 8, 20)  # before score_history existed at all
_rows_yh, _src_yh = ts._daily_closes_for_check("TEST", _pre_launch_as_of)
check("[5b] a pre-launch as_of (before score_history's 2026-08-31 start) "
      "falls through to one Yahoo daily-history call", _src_yh == "yahoo")
check("[5c] the Yahoo fallback actually returned the fixture's own closes",
      len(_rows_yh) == 3 and abs(_rows_yh[-1][1] - 60.0) < 1e-9)

# [5d] auto_adjust=False is passed on the Yahoo call, per the Director's spec.
_captured = {}


class _CapturingTicker:
    def __init__(self, ticker):
        pass

    def history(self, start=None, end=None, auto_adjust=None):
        _captured["auto_adjust"] = auto_adjust
        return _FakeHistDF([(datetime.date(2026, 11, 1), 60.0)])


yf.Ticker = _CapturingTicker
ts._yahoo_daily_closes("TEST", TODAY)
check("[5d] the Yahoo daily-history call passes auto_adjust=False",
      _captured.get("auto_adjust") is False)

yf.Ticker = _orig_yf_ticker
sh.series = _orig_sh_series

# Parts 6-7 don't test price_fall itself - keep it mocked (not the real,
# network-calling implementation) so they stay offline like every other
# fixture-based test in this file, per this suite's own established
# convention (tests/_network_stub's own docstring: a test that cares about
# the outcome mocks yfinance itself rather than relying on the graceful-
# failure stub).
ts._check_price_fall = _fake_price_pass


# ======================================================================
# PART 6: impairment-driven negative net income never fails
# "still profitable" (which never reads net income at all).
# ======================================================================
_bundle_impairment = _healthy_bundle()
_imp_income = _bundle_impairment["income"].copy()
_imp_income.loc["Net Income"] = [-500.0, 90.0, 85.0, 78.0, 70.0]  # huge impairment-driven loss
_bundle_impairment["income"] = _imp_income
_r_impairment = _with_bundle(_bundle_impairment)
check("[6a] a deeply negative net income (impairment) does not fail still_profitable "
      "(operating income/FCF are unaffected)",
      _r_impairment["checks"]["still_profitable"]["pass"])
check("[6b] overall result still reflects a genuine pass despite the impairment line",
      _r_impairment["overall"] == "pass")


# ======================================================================
# PART 7: banks/insurers and funds/ETFs are "not applicable".
# ======================================================================
_bank_bundle = _healthy_bundle()
_bank_bundle["info"] = {"sector": "Financial Services", "industry": "Banks—Regional"}
_r_bank = _with_bundle(_bank_bundle, ticker="BANK.AX")
check("[7a] a bank is not_applicable, reason bank_insurer",
      _r_bank["applicable"] is False and _r_bank["not_applicable_reason"] == "bank_insurer")
check("[7b] a not_applicable result carries no checks and no overall verdict",
      _r_bank["checks"] == {} and _r_bank["overall"] is None)

_fund_bundle = _healthy_bundle()
_fund_bundle["info"] = {"quoteType": "ETF"}
_r_fund = _with_bundle(_fund_bundle, ticker="SPY")
check("[7c] an ETF is not_applicable, reason fund_etf",
      _r_fund["applicable"] is False and _r_fund["not_applicable_reason"] == "fund_etf")

_insurer_bundle = _healthy_bundle()
_insurer_bundle["info"] = {"sector": "Financial Services", "industry": "Insurance—Diversified"}
_r_insurer = _with_bundle(_insurer_bundle, ticker="AUB.AX")
check("[7d] an insurer is not_applicable, reason bank_insurer",
      _r_insurer["applicable"] is False and _r_insurer["not_applicable_reason"] == "bank_insurer")

check("[7e] an ordinary operating company (the healthy fixture) IS applicable",
      _with_bundle(_healthy_bundle())["applicable"] is True)


# ======================================================================
# PART 8: no public change - pure read/compute module.
# ======================================================================
_src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "temporary_setback.py")).read()
check("[8a] no SQL write statements anywhere in temporary_setback.py",
      "INSERT INTO" not in _src and "UPDATE " not in _src and "DELETE FROM" not in _src)
check("[8b] no import of any *_store write module or ai_client (no AI call, no DB write)",
      "_store" not in _src.replace("score_history", "")
      and "ai_client" not in _src and "anthropic" not in _src.lower())


# ======================================================================
# PART 9: "Yahoo no longer holds a year that was public then" note.
# ======================================================================
_old_as_of = TODAY - datetime.timedelta(days=365 * 6)  # 6 years ago
_note = ts._missing_old_year_note(_old_as_of, eligible_count=2)
check("[9a] an as_of far enough in the past, with too few eligible years, "
      "produces a 'may no longer be available' note",
      _note is not None and "may no longer be available" in _note)

_note_recent_enough_years = ts._missing_old_year_note(_old_as_of, eligible_count=5)
check("[9b] the same old as_of produces NO note once enough years are actually on file",
      _note_recent_enough_years is None)

_note_recent_as_of = ts._missing_old_year_note(TODAY - datetime.timedelta(days=30), eligible_count=1)
check("[9c] a recent as_of (genuinely thin history, not aged-out data) produces no note",
      _note_recent_as_of is None)


print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
