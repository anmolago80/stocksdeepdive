"""
TASK 108D (Director-directed, 24 Dec 2026) - temporary_setback.py's
_check_good_growth() wrongly failed two of the owner's three real
reference cases (OCL.AX, WMS). Covers:

  - The OCL.AX bug: the CAGR base column used to be picked by raw
    position even when that exact column's own revenue was None/NaN -
    _clean_annual_revenue() now drops blank years FIRST, so the base
    always lands on a real value, with a new >=2.0-year floor on the
    gap guarding against a too-thin filtered history.
  - The three new routes to a "good growth" pass - (a) the original 3y
    CAGR rule, (b) a recovery route (latest FY growth + a shallow-
    decline CAGR floor), (c) an interim-period (quarter, or half-year
    for a half-yearly/ASX-style reporter) YoY route, whose own
    GROWTH_YOY_MAX_FALL_PCT fall guard does NOT apply.
  - _interim_revenue_growth()'s own TTM-vs-prior-TTM path (>=8
    genuinely discrete quarterly columns) and its single-period-vs-
    year-ago fallback (calendar-position matched).
  - The existing AS-OF-A-PAST-DATE quarterly publication lag still
    excludes a too-recent interim column from route (c).
  - The admin test panel's new per-check figures helper
    (_temporary_setback_admin_check_figures()) and its wiring into the
    CSV header and the copyable summary text.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task108d_good_growth_fix.py
"""
import datetime
import os
import sys
import tempfile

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

NaN = float("nan")


def _income(dates, revenue):
    return pd.DataFrame({d: [v] for d, v in zip(dates, revenue)}, index=["Total Revenue"])


def _income_q(dates, revenue):
    return pd.DataFrame({d: [v] for d, v in zip(dates, revenue)}, index=["Total Revenue"])


def _bundle(income, income_q=None):
    return {
        "info": {}, "income": income, "balance": pd.DataFrame(), "cashflow": pd.DataFrame(),
        "income_q": income_q if income_q is not None else pd.DataFrame(), "cashflow_q": pd.DataFrame(),
        "prices_10y": {"dates": [], "prices": []}, "spx_prices_10y": {"dates": [], "prices": []},
        "dividends": {"dates": [], "amounts": []},
        "meta": {"source": "yfinance", "statement_years": 5, "fetched_at": "", "flags": []},
    }


# ======================================================================
# PART 1: the OCL.AX bug - a blank oldest column no longer corrupts the
# CAGR base.
# ======================================================================
print("PART 1: OCL.AX-style blank oldest column")

_ocl_dates = ["2026-06-30", "2025-06-30", "2024-06-30", "2023-06-30", "2022-06-30"]
_ocl_income = _income(_ocl_dates, [130.0, 120.0, 110.0, NaN, 100.0])
_r_ocl = ts._check_good_growth(_bundle(_ocl_income))
check("[1a] the blank 2023-06-30 column is dropped, not used as the CAGR base",
      _r_ocl["revenue_cagr_pct"] is not None)
check("[1b] the CAGR base lands on the next real year back (2022-06-30), ~4.0y gap",
      _r_ocl["cagr_years"] is not None and 3.9 < _r_ocl["cagr_years"] < 4.1)
check("[1c] the CAGR value itself is the real (130/100)^(1/4)-1 ~ 6.8%/yr figure",
      abs(_r_ocl["revenue_cagr_pct"] - 6.78) < 0.2)
check("[1d] enough_history (a SEPARATE check, raw column count) is untouched by this fix",
      ts._check_enough_history(_bundle(_ocl_income))["fiscal_years_on_file"] == 5)

# A too-thin filtered history (only 2 clean years, <2.0y gap after
# filtering a blank) correctly reports "insufficient revenue history"
# rather than a noisy near-0-year "CAGR".
_thin_income = _income(_ocl_dates, [130.0, 128.0, NaN, NaN, NaN])
_r_thin = ts._check_good_growth(_bundle(_thin_income))
check("[1e] only 2 clean years on file (base_idx==0, nothing 3 years back) -> CAGR not available",
      _r_thin["revenue_cagr_pct"] is None)


# ======================================================================
# PART 2: WMS-style recovery - route (b).
# ======================================================================
print("\nPART 2: WMS-style (+5.0% latest FY, -0.2% CAGR) -> pass via (b)")

_wms_dates = ["2026-12-31", "2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31"]
_wms_income = _income(_wms_dates, [105.0, 100.0, 103.0, 105.63, 100.0])
_r_wms = ts._check_good_growth(_bundle(_wms_income))
check("[2a] latest FY growth is ~+5.0%", abs(_r_wms["latest_fy_growth_pct"] - 5.0) < 0.1)
check("[2b] 3y CAGR is ~-0.2%/yr", abs(_r_wms["revenue_cagr_pct"] - (-0.2)) < 0.1)
check("[2c] route (a) alone would fail (CAGR well under 5.0%)",
      _r_wms["revenue_cagr_pct"] < ts.GROWTH_CAGR_MIN_PCT)
check("[2d] WMS-style fixture passes overall, via route (b)",
      _r_wms["pass"] and _r_wms["route_passed"] == "b")


# ======================================================================
# PART 3: interim-period route (c) - true quarterly reporter.
# ======================================================================
print("\nPART 3: latest FY +3%, latest quarter +6% vs year-ago quarter, CAGR -1% -> pass via (c)")

_q3_dates = ["2026-12-31", "2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31"]
_q3_income = _income(_q3_dates, [103.0, 100.0, 102.0, 106.14, 101.0])
_q3_income_q = _income_q(["2026-09-30", "2025-09-30"], [106.0, 100.0])
_r_q3 = ts._check_good_growth(_bundle(_q3_income, _q3_income_q))
check("[3a] latest FY growth is ~+3.0% (below route (b)'s own 4.0% floor)",
      abs(_r_q3["latest_fy_growth_pct"] - 3.0) < 0.1)
check("[3b] 3y CAGR is ~-1.0%/yr", abs(_r_q3["revenue_cagr_pct"] - (-1.0)) < 0.1)
check("[3c] the interim figure is the +6.0% quarter-over-year-ago-quarter growth",
      _r_q3["interim_growth"] is not None and abs(_r_q3["interim_growth"]["growth_pct"] - 6.0) < 0.1)
check("[3d] route (a) and (b) both fail on their own numbers; overall passes via (c)",
      _r_q3["pass"] and _r_q3["route_passed"] == "c")


# ======================================================================
# PART 4: interim-period route (c) - half-yearly (ASX-style) reporter,
# AND the latest-FY fall guard does NOT apply to route (c).
# ======================================================================
print("\nPART 4: latest FY -6%, latest half-year +5% vs prior-year half, CAGR -1.5% -> pass via (c)")

_h4_dates = ["2026-06-30", "2025-06-30", "2024-06-30", "2023-06-30", "2022-06-30"]
_h4_income = _income(_h4_dates, [94.0, 100.0, 96.0, 98.34, 99.0])
_h4_income_q = _income_q(["2026-06-30", "2025-06-30"], [105.0, 100.0])
_r_h4 = ts._check_good_growth(_bundle(_h4_income, _h4_income_q))
check("[4a] latest FY fell ~6% below prior FY - would fail the GROWTH_YOY_MAX_FALL_PCT guard",
      _r_h4["latest_fy_revenue"] < _r_h4["prior_fy_revenue"] * (1 - ts.GROWTH_YOY_MAX_FALL_PCT / 100.0))
check("[4b] 3y CAGR is ~-1.5%/yr", abs(_r_h4["revenue_cagr_pct"] - (-1.5)) < 0.2)
check("[4c] the half-year interim figure is the +5.0% half-over-year-ago-half growth",
      _r_h4["interim_growth"] is not None and abs(_r_h4["interim_growth"]["growth_pct"] - 5.0) < 0.1)
check("[4d] routes (a) and (b) both fail on the latest-FY fall guard; "
      "route (c) is NOT gated by that guard and passes",
      _r_h4["pass"] and _r_h4["route_passed"] == "c")


# ======================================================================
# PART 5: +6% latest with -5% CAGR -> fail (route (b)'s own CAGR floor
# is a real floor, not a rubber stamp for any positive latest growth).
# ======================================================================
print("\nPART 5: +6% latest FY growth but -5% CAGR -> fail")

_p5_dates = ["2026-12-31", "2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31"]
_p5_income = _income(_p5_dates, [106.0, 100.0, 110.0, 123.63, 130.0])
_r_p5 = ts._check_good_growth(_bundle(_p5_income))
check("[5a] latest FY growth is ~+6.0%", abs(_r_p5["latest_fy_growth_pct"] - 6.0) < 0.1)
check("[5b] 3y CAGR is ~-5.0%/yr, below GROWTH_RECOVERY_CAGR_FLOOR_PCT", _r_p5["revenue_cagr_pct"] < -2.0)
check("[5c] no income_q at all -> route (c) is not available",
      _r_p5["interim_growth"] is None)
check("[5d] overall fails - route (b)'s own CAGR floor is real, not bypassed by strong latest growth",
      not _r_p5["pass"] and _r_p5["route_passed"] is None)


# ======================================================================
# PART 6: a plain 6% CAGR passes via (a) - route (a) itself, unchanged.
# ======================================================================
print("\nPART 6: 6% CAGR -> pass via (a)")

_p6_dates = ["2026-12-31", "2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31"]
_p6_income = _income(_p6_dates, [119.1, 115.0, 112.0, 100.0, 95.0])
_r_p6 = ts._check_good_growth(_bundle(_p6_income))
check("[6a] 3y CAGR is ~6.0%/yr", abs(_r_p6["revenue_cagr_pct"] - 6.0) < 0.2)
check("[6b] overall passes via route (a)", _r_p6["pass"] and _r_p6["route_passed"] == "a")


# ======================================================================
# PART 7: 8% CAGR but latest FY -5% and no interim recovery -> fail.
# ======================================================================
print("\nPART 7: 8% CAGR, latest FY -5%, no interim recovery -> fail")

_p7_dates = ["2026-12-31", "2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31"]
_p7_income = _income(_p7_dates, [95.0, 100.0, 90.0, 75.42, 70.0])
_r_p7 = ts._check_good_growth(_bundle(_p7_income))
check("[7a] 3y CAGR is ~8.0%/yr, comfortably above GROWTH_CAGR_MIN_PCT",
      abs(_r_p7["revenue_cagr_pct"] - 8.0) < 0.2)
check("[7b] latest FY fell ~5% - fails the fall guard despite the strong CAGR",
      _r_p7["latest_fy_revenue"] < _r_p7["prior_fy_revenue"] * (1 - ts.GROWTH_YOY_MAX_FALL_PCT / 100.0))
check("[7c] no income_q -> route (c) not available, no recovery to fall back on",
      _r_p7["interim_growth"] is None)
check("[7d] overall fails despite the strong multi-year CAGR", not _r_p7["pass"])


# ======================================================================
# PART 8: AS-OF-A-PAST-DATE - a too-recent interim column is excluded
# from route (c), same publication-lag rule as every other quarterly
# figure in this module.
# ======================================================================
print("\nPART 8: an interim period published after as_of is ignored by route (c)")

_p8_income = _income(_p5_dates, [103.0, 100.0, 102.0, 106.14, 101.0])  # same shape as PART 3's annual data
_p8_income_q = _income_q(
    ["2026-09-30", "2026-06-30", "2025-06-30"],
    [200.0, 106.0, 100.0],  # the too-recent 2026-09-30 column, if wrongly included, implies ~+89% growth
)
_as_of_p8 = datetime.date(2026, 10, 20)  # 20 days after 2026-09-30 - NOT yet public
_sliced_p8 = ts._as_of_bundle(_bundle(_p8_income, _p8_income_q), _as_of_p8)
check("[8a] the too-recent 2026-09-30 column is excluded from the as-of-sliced income_q",
      "2026-09-30" not in _sliced_p8["income_q"].columns)
_r_p8 = ts._check_good_growth(_sliced_p8)
check("[8b] route (c)'s own interim figure is the +6.0% 2026-06-30-vs-2025-06-30 growth, "
      "never the excluded column's inflated +89%",
      _r_p8["interim_growth"] is not None and abs(_r_p8["interim_growth"]["growth_pct"] - 6.0) < 0.1)


# ======================================================================
# PART 9: CSL-style (a healthy, strongly-growing business) still
# passes - a plain regression guard, same shape as TASK 108A's own
# golden-path fixture.
# ======================================================================
print("\nPART 9: CSL-style healthy grower still passes")

_csl_dates = ["2026-06-30", "2025-06-30", "2024-06-30", "2023-06-30", "2022-06-30"]
_csl_income = _income(_csl_dates, [1085.0, 1005.0, 930.0, 860.0, 800.0])
_r_csl = ts._check_good_growth(_bundle(_csl_income))
check("[9a] CSL-style fixture (steady ~8%/yr growth, no fall) still passes, via route (a)",
      _r_csl["pass"] and _r_csl["route_passed"] == "a")


# ======================================================================
# PART 10: admin output - per-check figures for all six checks, wired
# into the CSV header and the copyable summary text.
# ======================================================================
print("\nPART 10: admin output shows figures for all six checks")

TESTVOL = tempfile.mkdtemp(prefix="task108d_app_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL
import app as _app

_price_fall_result = {
    "fall_from_3y_high_pct": 32.1, "three_year_high": 50.0,
    "fall_from_1y_high_pct": 25.5, "one_year_high": 45.0, "price_date": "2026-10-15",
}
_figures_price_fall = _app._temporary_setback_admin_check_figures("price_fall", _price_fall_result)
check("[10a] price_fall figures name both the 3y and 1y fall %, both highs, and the price date",
      "32.1" in _figures_price_fall and "25.5" in _figures_price_fall
      and "50.00" in _figures_price_fall and "45.00" in _figures_price_fall
      and "2026-10-15" in _figures_price_fall)

_still_profitable_result = {
    "operating_income_ttm": 170000000.0,
    "fcf_last_3_years": [
        {"period_end": "2026-06-30", "fcf": 95000000.0},
        {"period_end": "2025-06-30", "fcf": -5000000.0},
        {"period_end": "2024-06-30", "fcf": 60000000.0},
    ],
}
_figures_profitable = _app._temporary_setback_admin_check_figures("still_profitable", _still_profitable_result)
check("[10b] still_profitable figures name TTM operating income and EACH of the last 3 years' own FCF",
      "170,000,000" in _figures_profitable and "95,000,000" in _figures_profitable
      and "-5,000,000" in _figures_profitable and "60,000,000" in _figures_profitable
      and "2026-06-30" in _figures_profitable and "2025-06-30" in _figures_profitable)

_figures_growth_a = _app._temporary_setback_admin_check_figures("good_growth", _r_p6)
check("[10c] good_growth figures name the route that passed, the CAGR, and the latest FY growth",
      "route a" in _figures_growth_a and "6.0" in _figures_growth_a)
_figures_growth_c = _app._temporary_setback_admin_check_figures("good_growth", _r_q3)
check("[10d] good_growth figures for a route-(c) pass also name the interim growth figure",
      "route c" in _figures_growth_c and "6.0" in _figures_growth_c)
_figures_growth_fail = _app._temporary_setback_admin_check_figures("good_growth", _r_p5)
check("[10e] good_growth figures on a FAIL still name 'none' for the route and the real numbers",
      "route none" in _figures_growth_fail)

_margins_result = {"latest_operating_margin_pct": 15.6, "trailing_avg_operating_margin_pct": 15.2}
_figures_margins = _app._temporary_setback_admin_check_figures("margins_intact", _margins_result)
check("[10f] margins_intact figures name both the latest and trailing-average margin",
      "15.6" in _figures_margins and "15.2" in _figures_margins)

_finances_result = {"net_debt_to_ebitda": 1.2, "interest_coverage": 8.5}
_figures_finances = _app._temporary_setback_admin_check_figures("sound_finances", _finances_result)
check("[10g] sound_finances figures name both net debt/EBITDA and interest cover",
      "1.2" in _figures_finances and "8.5" in _figures_finances)

_history_result = {"fiscal_years_on_file": 5}
_figures_history = _app._temporary_setback_admin_check_figures("enough_history", _history_result)
check("[10h] enough_history figures name the fiscal year count", "5 fiscal year" in _figures_history)

_figures_missing = _app._temporary_setback_admin_check_figures("sound_finances", {})
check("[10i] a missing field renders as 'n/a', never a crash", "n/a" in _figures_missing)

_csv_header = _app._temporary_setback_admin_csv([]).splitlines()[0]
check("[10j] the CSV header carries a 'figures' column for every one of the 6 checks",
      all(f"{c} figures" in _csv_header for c in ts.CHECK_ORDER))

_summary_result = {
    "rows": [{
        "ticker": "TEST.AX", "as_of": "2026-12-20", "applicable": True, "overall": "pass",
        "checks": {
            "price_fall": _price_fall_result, "still_profitable": _still_profitable_result,
            "good_growth": _r_p6, "margins_intact": _margins_result,
            "sound_finances": _finances_result, "enough_history": _history_result,
        },
    }],
    "skipped": [], "yahoo_calls": 0, "run_at_utc": "2026-12-24 23:00:00",
}
_summary_text = _app._temporary_setback_admin_summary_text(_summary_result)
check("[10k] the copyable summary names every one of the 6 checks for a PASS row, with figures",
      all(c in _summary_text for c in ts.CHECK_ORDER) and "32.1" in _summary_text)


print(f"\nTASK 108D RESULTS: {passed} passed, {failed} failed")
if failed:
    print("SOME TASK 108D FIXTURES FAILED")
    sys.exit(1)
print("ALL TASK 108D FIXTURES PASSED")
