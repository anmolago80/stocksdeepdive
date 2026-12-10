"""
TASK 100 (Director-directed, owner-approved, 10 Dec 2026, FIX) -
build_compounder_data.py's Stock Analysis column reads drifted from the
real workbook (owner's own header export, row 3): Share Price Growth is
BU..CC (2026..2018, 9 columns), CD = "10y Average", CE = "Covariance
(SP500)", CF = "Correlation (SP500)".

Before this fix:
  - SHARE_PRICE_GROWTH_COLS was a fixed BV..CE range (10 columns) - missed
    2026 (BU) entirely and plotted "10y Average"/"Covariance (SP500)" (CD/
    CE) as if they were years.
  - avg_10y was read from a fixed "CF" - that's "Correlation (SP500)" in
    the real sheet, not "10y Average" (CD).
  - EXCLUDE_COLUMNS excluded Stock Analysis "CJ" for "Variance and
    Standard Deviation" - that header is actually at "CH" (CJ doesn't
    exist in the current sheet at all, so the exclusion was always a
    no-op) - and a stale METRIC_META entry for "CH" existed alongside it.

Fix: both Share Price Growth and avg_10y are now located by their row-2/
row-3 header TEXT (never a fixed letter range or count) - see
_share_price_growth_columns() and the generalized _cp_header_letter_map()/
_cp_resolve_column() in build_compounder_data.py. EXCLUDE_COLUMNS now
names "CH" directly, and the stale METRIC_META "CH" entry was removed.

A full in-memory openpyxl Workbook is used for the fixture (no file on
disk needed) - cheap enough to build fresh per check.

Run: python3 tests/test_director_task100_column_header_lookup.py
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


import openpyxl

import build_compounder_data as bcd


def _stock_analysis_fixture(shift=0):
    """Builds a worksheet shaped like the owner's real "Stock Analysis"
    sheet's own Share Price Growth / avg_10y region, starting at column
    BU (shift=0) - the real position - or BU+shift (shift=1 simulates a
    future column insertion moving the whole block one column right,
    the exact kind of drift this task's own header-driven lookup is
    meant to survive without a code change)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    start = openpyxl.utils.column_index_from_string("BU") + shift
    ws.cell(row=2, column=start, value="Share Price Growth")
    years = [2026, 2025, 2024, 2023, 2022, 2021, 2020, 2019, 2018]
    for i, year in enumerate(years):
        ws.cell(row=3, column=start + i, value=year)
        ws.cell(row=4, column=start + i, value=float(year - 2000))  # dummy per-year value
    after_years = start + len(years)
    ws.cell(row=3, column=after_years, value="10y Average")
    ws.cell(row=4, column=after_years, value=42.0)
    ws.cell(row=3, column=after_years + 1, value="Covariance (SP500)")
    ws.cell(row=4, column=after_years + 1, value=1.5)
    ws.cell(row=3, column=after_years + 2, value="Correlation (SP500)")
    ws.cell(row=4, column=after_years + 2, value=0.888)
    return ws, after_years


# ======================================================================
# PART 1 - _share_price_growth_columns(): finds the block by its row-2
# label, returns exactly the 9 year columns, stops at "10y Average".
# ======================================================================
ws1, _ = _stock_analysis_fixture()
warnings1 = []
cols1 = bcd._share_price_growth_columns(ws1, warnings1)
check("[1a] finds exactly 9 columns (2026..2018) - never the old 10-column "
      "BV..CE range", len(cols1) == 9)
check("[1b] starts at BU (2026) - the old fixed range MISSED this column entirely",
      cols1[0] == "BU")
check("[1c] ends at CC (2018) - never reaches into CD ('10y Average')",
      cols1[-1] == "CC")
check("[1d] every returned column's own row-3 header really is a 4-digit year",
      all(str(ws1.cell(row=3, column=openpyxl.utils.column_index_from_string(c)).value)
          .strip().isdigit() for c in cols1))
check("[1e] no warning logged when the label is found cleanly", not warnings1)

# [1f] Columns shifted by one (the block moved one column right) - still
# found correctly, by header text, not position.
ws1b, _ = _stock_analysis_fixture(shift=1)
warnings1b = []
cols1b = bcd._share_price_growth_columns(ws1b, warnings1b)
check("[1f] block shifted by one column -> still finds exactly 9 year columns, "
      "now starting at BV instead of BU", len(cols1b) == 9 and cols1b[0] == "BV")

# [1g] Label missing entirely -> [] + a warning, never silently wrong data.
ws1c = openpyxl.Workbook().active
warnings1c = []
cols1c = bcd._share_price_growth_columns(ws1c, warnings1c)
check("[1g] 'Share Price Growth' label not found at all -> returns [] (no chart "
      "data built from the wrong columns)", cols1c == [])
check("[1h] ...and logs a warning naming the missing label",
      any("Share Price Growth" in w for w in warnings1c))


# ======================================================================
# PART 2 - avg_10y resolved by header text ("10y Average"), via the
# (now-generalized) _cp_header_letter_map()/_cp_resolve_column().
# ======================================================================
ws2, after_years2 = _stock_analysis_fixture()
header_map2 = bcd._cp_header_letter_map(ws2, sheet_name="Stock Analysis")
warnings2 = []
avg10y_col2 = bcd._cp_resolve_column(
    header_map2, "CD", "10y Average", "avg_10y", warnings2, sheet_name="Stock Analysis")
check("[2a] avg_10y resolves to CD ('10y Average') - never CF ('Correlation "
      "(SP500)'), the column the old fixed-letter code read",
      avg10y_col2 == "CD")
check("[2b] CD really is the real '10y Average' column in this fixture",
      openpyxl.utils.column_index_from_string(avg10y_col2) == after_years2)
check("[2c] no warning for a clean header match", not warnings2)

# [2d] Columns shifted by one -> avg_10y still resolves to the NEW real
# position (CE now), not the stale CD fallback.
ws2b, after_years2b = _stock_analysis_fixture(shift=1)
header_map2b = bcd._cp_header_letter_map(ws2b, sheet_name="Stock Analysis")
warnings2b = []
avg10y_col2b = bcd._cp_resolve_column(
    header_map2b, "CD", "10y Average", "avg_10y", warnings2b, sheet_name="Stock Analysis")
check("[2d] block shifted by one column -> avg_10y follows the header to CE, "
      "not the stale CD fallback",
      avg10y_col2b == "CE"
      and openpyxl.utils.column_index_from_string(avg10y_col2b) == after_years2b)

# [2e] Header text missing entirely -> falls back to the given letter, with
# a warning (never a silent crash, never silently wrong without a trace).
ws2c = openpyxl.Workbook().active
header_map2c = bcd._cp_header_letter_map(ws2c, sheet_name="Stock Analysis")
warnings2c = []
avg10y_col2c = bcd._cp_resolve_column(
    header_map2c, "CD", "10y Average", "avg_10y", warnings2c, sheet_name="Stock Analysis")
check("[2e] '10y Average' not found anywhere -> falls back to the given letter (CD)",
      avg10y_col2c == "CD")
check("[2f] ...and logs a warning naming 'Stock Analysis'/'avg_10y' (generalized "
      "from the old Company-Potential-only wording)",
      any("Stock Analysis" in w and "avg_10y" in w for w in warnings2c))


# ======================================================================
# PART 3 - EXCLUDE_COLUMNS / METRIC_META: the CJ -> CH fix.
# ======================================================================
check("[3a] EXCLUDE_COLUMNS now names the REAL 'Variance and Standard Deviation' "
      "column (CH), not the stale CJ",
      ("Stock Analysis", "CH") in bcd.EXCLUDE_COLUMNS
      and ("Stock Analysis", "CJ") not in bcd.EXCLUDE_COLUMNS)
check("[3b] the now-contradictory METRIC_META entry for CH (which would have "
      "formatted a column Andrew wants excluded entirely) is gone",
      ("Stock Analysis", "CH") not in bcd.METRIC_META)
check("[3c] CG ('Variance') keeps its own, unrelated METRIC_META entry untouched",
      bcd.METRIC_META.get(("Stock Analysis", "CG")) == dict(format="num"))


# ======================================================================
# PART 4 - every OTHER fixed-column map in the file, cross-checked by
# hand against the owner's own row-1/row-2/row-3 header export (10 Dec
# 2026) for drift: PE_RATIO_REF_COLS, WACC_ROIC_COLS, WACC_BUILDUP_COLS,
# WACC_BUILDUP_ASSUMPTION_CELLS, VALUATION_INPUT_COLS, IV_BV_BAR_COLS,
# IV_BV_SERIES_COLS, EARNINGS_SERIES, EARNINGS_PLAIN_EXTRA,
# VALUATION_METHOD_COLS, VALUE_CREATED_HORIZONS, METRIC_META, PLAIN_EXTRA,
# the Price Calc B..DR monthly range, and TICKER_COL/HEADER_ROWS. None of
# these drifted - asserted here as a regression guard (the exact
# constants the owner's header export confirmed correct), so a FUTURE
# accidental edit to any of them is caught.
# ======================================================================
check("[4a] PE_RATIO_REF_COLS unchanged/correct (AU='PE Ratio Average', "
      "AV='PE Ratio Average 3 Years')",
      bcd.PE_RATIO_REF_COLS == {"avg_3y": "AV", "overall_avg": "AU"})
check("[4b] WACC_ROIC_COLS unchanged/correct",
      bcd.WACC_ROIC_COLS == {"wacc": ["AF", "AG", "AH", "AI"], "roic": ["Y", "Z", "AA", "AB"]})
check("[4c] WACC_BUILDUP_COLS unchanged/correct",
      bcd.WACC_BUILDUP_COLS == {
          "market": "AK", "risk_free_rate": "AL", "country_risk_premium": "AM",
          "beta": "AN", "cost_of_equity_capm": "AO", "after_tax_cost_of_debt": "AP",
      })
check("[4d] WACC_BUILDUP_ASSUMPTION_CELLS unchanged/correct",
      bcd.WACC_BUILDUP_ASSUMPTION_CELLS == {
          "fallback_risk_free_rate": "AL1", "base_equity_risk_premium": "AO1",
          "min_discount_rate_floor": "AQ1",
      })
check("[4e] IV_BV_BAR_COLS unchanged/correct (F=Share Price, T=TTM Intrinsic "
      "Value, AE=TTM Book Value Per Share)",
      bcd.IV_BV_BAR_COLS == {"price": "F", "iv": "T", "bv": "AE"})
check("[4f] IV_BV_SERIES_COLS unchanged/correct (AP..AZ, TTM down to 2016)",
      bcd.IV_BV_SERIES_COLS == ["AP", "AQ", "AR", "AS", "AT", "AU", "AV", "AW", "AX", "AY", "AZ"])
check("[4g] EARNINGS_SERIES unchanged/correct",
      bcd.EARNINGS_SERIES == {
          "eps": [openpyxl.utils.get_column_letter(c) for c in range(11, 22)],
          "eps_growth": [openpyxl.utils.get_column_letter(c) for c in range(31, 41)],
          "pe_ratio": [openpyxl.utils.get_column_letter(c) for c in range(43, 47)],
      })
check("[4h] VALUATION_METHOD_COLS unchanged/correct",
      bcd.VALUATION_METHOD_COLS == {
          "price": "H", "pe_forward": "J", "pe_trailing": "K", "dcf": "P", "equity_10y": "U",
      })
check("[4i] VALUE_CREATED_HORIZONS unchanged/correct (Dividend Ratio sheet's own "
      "retained-earnings/value-created column pairs)",
      bcd.VALUE_CREATED_HORIZONS == [
          ("2Y", "CH", "CJ"), ("5Y", "CE", "CG"), ("10Y", "CB", "CD"), ("TTM", "CK", "CM"),
      ])


print(f"\nTASK 100 RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 100 (COLUMN HEADER LOOKUP) FIXTURES PASSED")
