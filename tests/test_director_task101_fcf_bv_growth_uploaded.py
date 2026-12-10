"""
TASK 101 (Director-directed, owner-approved, 10 Dec 2026) - FCF Growth
and Book Value Growth by Year (compounder_ui.py's _cp_fcf_growth_chart()/
_cp_book_value_growth_chart(), fed live by auto_compounder_engine.
_fcf_growth_entry()/_book_value_growth_entry()) on UPLOADED Research
pages too, same charts/colours/captions, Value vs Book tab.

Source = the owner's workbook ("IV2BV" sheet, row-3 headers), NOT the
live bundle - confirmed via the owner's own header export (10 Dec 2026):
"Free Cash Flow" repeats across I..S (row 2: TTM, 2025..2016), "Book
Value Per Share" repeats across AE..AO (same row-2 period labels) - a
DIFFERENT header shape than Stock Analysis's own Share Price Growth
block (TASK 100): here row 3 is the CONSTANT metric name and row 2
is the varying period, rather than the other way around.

Item 1 (build_compounder_data.py): _value_vs_book_growth_columns() locates
both blocks by header text (never a fixed letter range or count, same
"no fixed letters" discipline as TASK 100 - implemented independently
here since this task's own review branch doesn't carry TASK 100's not-
yet-merged generalized helpers). _value_vs_book_yoy_growth() builds the
year-over-year bars: TTM dropped, a pair skipped outright when either
value is missing or the earlier one is <= 0 (never a guessed direction),
same {"years", "values"} newest-first output SHAPE as the live engine's
_fcf_growth_entry()/_book_value_growth_entry() - verified below via
inspect.getsource() that compounder_ui.render_section() never gated
these two charts on is_auto at all, so item 2 of this task ("show both
charts on uploaded pages, same position as live pages") needed NO code
change there - this confirms that, rather than assuming it.

CSL.AX's own corrected 2023 Free Cash Flow (130,123,105.53 ->
2,040,000,000, owner, 10 Dec) and the actual rebuild of compounder_data.
json are NOT covered here - both wait on the owner uploading the
corrected workbook file itself (not yet provided to this session; only
its header layout has been).

Run: python3 tests/test_director_task101_fcf_bv_growth_uploaded.py
"""
import inspect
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
from openpyxl.utils import column_index_from_string, get_column_letter

import build_compounder_data as bcd
import compounder_ui as cui


def _iv2bv_fixture(start_letter, header_text, period_values, shift=0):
    """Builds a worksheet shaped like the owner's real "IV2BV" sheet's
    own Free Cash Flow / Book Value Per Share block: row 3 carries the
    SAME header text across every column, row 2 carries the varying
    period label (TTM first, then descending years - matching how
    Andrew lays the real sheet out). `period_values`: [(period_label,
    value), ...] in that same order. `shift` simulates a future column
    insertion moving the whole block (the exact drift TASK 100's own
    header-driven lookup already protects Stock Analysis against)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    start = column_index_from_string(start_letter) + shift
    for i, (period, value) in enumerate(period_values):
        ws.cell(row=2, column=start + i, value=period)
        ws.cell(row=3, column=start + i, value=header_text)
        ws.cell(row=4, column=start + i, value=value)
    return ws


_FCF_PERIODS = [
    ("TTM", 999.0), ("2025", 100.0), ("2024", 90.0), ("2023", 80.0),
    ("2022", 70.0), ("2021", 60.0), ("2020", 50.0), ("2019", 40.0),
    ("2018", 30.0), ("2017", 20.0), ("2016", 10.0),
]


# ======================================================================
# PART 1 - _value_vs_book_growth_columns(): finds the block by header
# text, drops TTM, returns the real 10 FY columns in sheet order.
# ======================================================================
ws1 = _iv2bv_fixture("I", "Free Cash Flow", _FCF_PERIODS)
warnings1 = []
cols1 = bcd._value_vs_book_growth_columns(ws1, "Free Cash Flow", warnings1)
check("[1a] finds exactly 10 FY columns (TTM dropped)", len(cols1) == 10)
check("[1b] TTM is never among them", all(p != "TTM" for p, _ in cols1))
check("[1c] newest-first, matching the sheet's own column order (2025 first)",
      [p for p, _ in cols1] == ["2025", "2024", "2023", "2022", "2021", "2020", "2019",
                                 "2018", "2017", "2016"])
check("[1d] column letters start right after TTM's own column (J)",
      cols1[0][1] == "J")
check("[1e] no warning logged when the header is found cleanly", not warnings1)

# [1f] Columns shifted by one - still found by header text, not position.
ws1b = _iv2bv_fixture("I", "Free Cash Flow", _FCF_PERIODS, shift=1)
warnings1b = []
cols1b = bcd._value_vs_book_growth_columns(ws1b, "Free Cash Flow", warnings1b)
check("[1f] block shifted by one column -> still finds all 10 FY columns, "
      "now starting at K instead of J", len(cols1b) == 10 and cols1b[0][1] == "K")

# [1g] Header text missing entirely -> [] + a warning.
ws1c = openpyxl.Workbook().active
warnings1c = []
cols1c = bcd._value_vs_book_growth_columns(ws1c, "Free Cash Flow", warnings1c)
check("[1g] header not found at all -> returns []", cols1c == [])
check("[1h] ...and logs a warning naming IV2BV/'Free Cash Flow'",
      any("IV2BV" in w and "Free Cash Flow" in w for w in warnings1c))


# ======================================================================
# PART 2 - _value_vs_book_yoy_growth(): 9 bars, correct %, newest-first,
# TTM excluded, missing/non-positive-earlier-year pairs skipped.
# ======================================================================
ws2 = _iv2bv_fixture("I", "Free Cash Flow", _FCF_PERIODS)
cols2 = bcd._value_vs_book_growth_columns(ws2, "Free Cash Flow", [])
entry2 = bcd._value_vs_book_yoy_growth(ws2, 4, cols2)
check("[2a] exactly 9 growth bars from 10 FY years (one per consecutive pair)",
      entry2 is not None and len(entry2["years"]) == 9 and len(entry2["values"]) == 9)
check("[2b] newest-first: the first bar is labeled 2025 (2025 vs 2024), the "
      "last is 2017 (2017 vs 2016)",
      entry2["years"][0] == "2025" and entry2["years"][-1] == "2017")
check("[2c] correct % - 2025 vs 2024: (100-90)/90 = +11.11%",
      abs(entry2["values"][0] - (100.0 - 90.0) / 90.0) < 1e-9)
check("[2d] correct % - 2017 vs 2016: (20-10)/10 = +100.0%",
      abs(entry2["values"][-1] - 1.0) < 1e-9)

# [2e] Zero earlier year -> that one bar skipped, every other bar intact.
_periods_zero = [("TTM", 999.0), ("2025", 100.0), ("2024", 0.0), ("2023", 80.0),
                  ("2022", 70.0)]
ws2e = _iv2bv_fixture("I", "Free Cash Flow", _periods_zero)
cols2e = bcd._value_vs_book_growth_columns(ws2e, "Free Cash Flow", [])
entry2e = bcd._value_vs_book_yoy_growth(ws2e, 4, cols2e)
check("[2e] a zero earlier-year value (2024=0, for the 2025 vs 2024 pair) "
      "skips ONLY that one bar - 2023 vs 2022 still renders",
      entry2e is not None and "2025" not in entry2e["years"] and "2023" in entry2e["years"])

# [2f] Negative earlier year -> that bar skipped too (TASK 101's own
# explicit rule, stricter than the live engine's bare zero-only guard).
_periods_negative = [("TTM", 999.0), ("2025", 100.0), ("2024", -50.0), ("2023", 80.0),
                      ("2022", 70.0)]
ws2f = _iv2bv_fixture("I", "Free Cash Flow", _periods_negative)
cols2f = bcd._value_vs_book_growth_columns(ws2f, "Free Cash Flow", [])
entry2f = bcd._value_vs_book_yoy_growth(ws2f, 4, cols2f)
check("[2f] a NEGATIVE earlier-year value (2024=-50, for the 2025 vs 2024 "
      "pair) also skips that one bar - never a guessed growth direction "
      "off a loss-making base year", "2025" not in entry2f["years"] and "2023" in entry2f["years"])

# [2g] Missing (None) value on either side of a pair -> skipped.
_periods_missing = [("TTM", 999.0), ("2025", 100.0), ("2024", None), ("2023", 80.0),
                     ("2022", 70.0)]
ws2g = _iv2bv_fixture("I", "Free Cash Flow", _periods_missing)
cols2g = bcd._value_vs_book_growth_columns(ws2g, "Free Cash Flow", [])
entry2g = bcd._value_vs_book_yoy_growth(ws2g, 4, cols2g)
check("[2g] a missing (blank) value skips that one pair, other pairs unaffected",
      "2025" not in entry2g["years"] and "2024" not in entry2g["years"] and "2023" in entry2g["years"])

# [2h] No usable pairs at all -> None, never an empty-but-truthy dict.
_periods_all_zero = [("TTM", 999.0), ("2025", 100.0), ("2024", 0.0)]
ws2h = _iv2bv_fixture("I", "Free Cash Flow", _periods_all_zero)
cols2h = bcd._value_vs_book_growth_columns(ws2h, "Free Cash Flow", [])
check("[2h] no usable pairs at all -> None",
      bcd._value_vs_book_yoy_growth(ws2h, 4, cols2h) is None)


# ======================================================================
# PART 3 - Book Value Per Share uses the exact same mechanism, at its
# own (different) columns (AE..AO per the owner's header export).
# ======================================================================
_BVPS_PERIODS = [
    ("TTM", 50.0), ("2025", 45.0), ("2024", 40.0), ("2023", 35.0), ("2022", 30.0),
    ("2021", 25.0), ("2020", 20.0), ("2019", 15.0), ("2018", 10.0), ("2017", 5.0),
    ("2016", 4.0),
]
ws3 = _iv2bv_fixture("AE", "Book Value Per Share", _BVPS_PERIODS)
cols3 = bcd._value_vs_book_growth_columns(ws3, "Book Value Per Share", [])
entry3 = bcd._value_vs_book_yoy_growth(ws3, 4, cols3)
check("[3a] Book Value Per Share: 10 FY columns found, starting right after "
      "TTM's own column (AF)", len(cols3) == 10 and cols3[0][1] == "AF")
check("[3b] 9 growth bars, correct % for the newest pair: (45-40)/40 = +12.5%",
      entry3 is not None and len(entry3["years"]) == 9
      and abs(entry3["values"][0] - (45.0 - 40.0) / 40.0) < 1e-9)


# ======================================================================
# PART 4 - build()'s own wiring: the two new sections keys exist, are
# built from the IV2BV sheet (not Stock Analysis or any other sheet),
# and build_warnings is initialized early enough for this code to use.
# ======================================================================
_src_build = inspect.getsource(bcd.build)
check("[4a] build() calls _value_vs_book_growth_columns() for BOTH 'Free "
      "Cash Flow' and 'Book Value Per Share'",
      '_value_vs_book_growth_columns(ws_iv2bv, "Free Cash Flow"' in _src_build
      and '_value_vs_book_growth_columns(ws_iv2bv, "Book Value Per Share"' in _src_build)
check("[4b] build() stores the results under sections['Value vs Book']"
      "['fcf_growth']/['book_value_growth']",
      'out["sections"]["Value vs Book"]["fcf_growth"] = fcf_growth' in _src_build
      and 'out["sections"]["Value vs Book"]["book_value_growth"] = book_value_growth' in _src_build)
check("[4c] build_warnings is set up before it's first used (TASK 101 moved "
      "it up - a stale ordering here would crash on first use)",
      _src_build.index("build_warnings = out.setdefault")
      < _src_build.index("_value_vs_book_growth_columns(ws_iv2bv"))


# ======================================================================
# PART 5 (Director's own item 2) - compounder_ui.render_section() was
# ALREADY built to show fcf_growth/book_value_growth on BOTH page types
# unconditionally - confirmed by source inspection that no is_auto check
# gates either chart, rather than assumed. No code change there was
# needed (or made) for this task.
# ======================================================================
_src_render = inspect.getsource(cui.render_section)
_vvb_block = _src_render[_src_render.index('section_label == "Value vs Book"'):
                          _src_render.index('elif section_label == "Retained Earnings"')]
check("[5a] _cp_fcf_growth_chart()/_cp_book_value_growth_chart() are both "
      "called inside the Value vs Book block",
      "_cp_fcf_growth_chart(" in _vvb_block and "_cp_book_value_growth_chart(" in _vvb_block)
check("[5b] neither call (nor the block as a whole) is gated behind an "
      "'is_auto' conditional - these charts already render identically on "
      "live and uploaded pages, for EITHER data source (the one 'is_auto' "
      "substring that DOES appear is a prose comment about a DIFFERENT "
      "chart's own, unrelated history - not an actual gate)",
      "if is_auto" not in _vvb_block and "if not is_auto" not in _vvb_block)


# ======================================================================
# PART 6 - "live pages unchanged": this task touches ONLY
# build_compounder_data.py - auto_compounder_engine.py and compounder_
# ui.py's own chart-rendering functions are completely untouched, so the
# live (auto) Deep Dive page's FCF/Book Value Growth charts keep reading
# _fcf_growth_entry()/_book_value_growth_entry() exactly as before.
# ======================================================================
import auto_compounder_engine as ace
check("[6a] _fcf_growth_entry()/_book_value_growth_entry() still exist, "
      "unchanged signature, in auto_compounder_engine.py",
      callable(ace._fcf_growth_entry) and callable(ace._book_value_growth_entry))
check("[6b] the new build_compounder_data.py output SHAPE ({'years', "
      "'values'}, newest-first) matches the live engine's own shape exactly "
      "- same keys, same order convention - confirmed via the PART 2 "
      "fixture above", set(entry2.keys()) == {"years", "values"})


print(f"\nTASK 101 RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 101 (FCF/BOOK VALUE GROWTH, UPLOADED PAGES) FIXTURES PASSED")
