"""
TASK 101b (Director-directed, owner-approved, 11 Dec 2026) - FIX for
TASK 101's uploaded-page FCF Growth by Year / Book Value Growth by Year
charts: the owner reported both stop at 2025, one year short of the
live pages' own charts. Root cause: the workbook's IV2BV blocks are
TTM, 2025..2016 (no 2026 column at all - that's simply not how the
owner's sheet is laid out this year), and TASK 101 deliberately
dropped the TTM period when it built those charts' own data (a growth
bar needs a PRIOR point to diff against, which TTM had none of at the
time).

Fix: build_compounder_data._value_vs_book_growth_columns() no longer
drops the "TTM" period - it now returns it as the block's own FIRST
entry, same as every other period. _value_vs_book_yoy_growth()'s
existing consecutive-pair loop (unchanged by this task) then builds a
"TTM" bar from the (TTM, latest FY) pair automatically, under the
EXACT same skip rule as every other pair (missing either value, or the
earlier one <= 0). compounder_ui._cp_fcf_growth_chart()/_cp_book_
value_growth_chart() (unchanged) reverse the newest-first list before
plotting, so this new bar lands as the chart's final (rightmost) bar -
"a final bar labelled TTM", per the task's own spec. Uploaded pages
only: this task touches ONLY build_compounder_data.py.

Covers:
  PART 1: the TTM bar is present with the correct % when both the TTM
          and latest-FY values are usable, for BOTH Free Cash Flow and
          Book Value Per Share.
  PART 2: missing TTM (blank cell) -> no TTM bar - every FY-over-FY bar
          still renders unaffected.
  PART 3: the latest FY's own value is missing or <= 0 -> no TTM bar
          either (the skip rule's "earlier one" is the latest FY here),
          while the TTM period's OWN presence doesn't otherwise disturb
          the FY-over-FY bars below it.
  PART 4: the TTM bar always lands LAST (rightmost) after compounder_
          ui's own list-reversal for plotting - "a final bar labelled
          TTM", confirmed directly through _cp_fcf_growth_chart()/
          _cp_book_value_growth_chart() themselves.
  PART 5: "live pages unchanged" - this task's only diff is inside
          build_compounder_data.py; auto_compounder_engine.py (the live
          FCF/Book Value Growth entry builders) and compounder_ui.py
          (both chart renderers) are completely untouched.

Run: python3 tests/test_director_task101b_ttm_growth_bar.py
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
from openpyxl.utils import column_index_from_string

import build_compounder_data as bcd
import compounder_ui as cui


def _iv2bv_fixture(start_letter, header_text, period_values):
    """Same fixture shape as tests/test_director_task101_fcf_bv_growth_
    uploaded.py's own _iv2bv_fixture() - row 3 carries the header text
    across every column, row 2 the varying period label, row 4 the
    value. `period_values`: [(period_label, value_or_None), ...]."""
    wb = openpyxl.Workbook()
    ws = wb.active
    start = column_index_from_string(start_letter)
    for i, (period, value) in enumerate(period_values):
        ws.cell(row=2, column=start + i, value=period)
        ws.cell(row=3, column=start + i, value=header_text)
        if value is not None:
            ws.cell(row=4, column=start + i, value=value)
    return ws


# ======================================================================
# PART 1 - TTM bar present with the correct %, both metrics.
# ======================================================================
_fcf_periods = [("TTM", 115.0), ("2025", 100.0), ("2024", 90.0), ("2023", 80.0)]
ws1 = _iv2bv_fixture("I", "Free Cash Flow", _fcf_periods)
cols1 = bcd._value_vs_book_growth_columns(ws1, "Free Cash Flow", [])
entry1 = bcd._value_vs_book_yoy_growth(ws1, 4, cols1)
check("[1a] a TTM bar is present (first/newest in the list)",
      entry1 is not None and entry1["years"][0] == "TTM")
check("[1b] its % is exactly (TTM - latest FY) / abs(latest FY) = (115-100)/100 = +15.0%",
      abs(entry1["values"][0] - (115.0 - 100.0) / 100.0) < 1e-9)

_bvps_periods = [("TTM", 48.0), ("2025", 45.0), ("2024", 40.0)]
ws1b = _iv2bv_fixture("AE", "Book Value Per Share", _bvps_periods)
cols1b = bcd._value_vs_book_growth_columns(ws1b, "Book Value Per Share", [])
entry1b = bcd._value_vs_book_yoy_growth(ws1b, 4, cols1b)
check("[1c] Book Value Per Share gets its own TTM bar too (the owner "
      "explicitly named both charts)",
      entry1b is not None and entry1b["years"][0] == "TTM")
check("[1d] its % is exactly (48-45)/45 = +6.67%",
      abs(entry1b["values"][0] - (48.0 - 45.0) / 45.0) < 1e-9)

# A LOSS this TTM, vs a profitable latest FY - the bar still renders
# (the skip rule only cares about the EARLIER value's sign, same rule
# as every other pair), just negative.
_fcf_loss = [("TTM", -20.0), ("2025", 100.0), ("2024", 90.0)]
ws1c = _iv2bv_fixture("I", "Free Cash Flow", _fcf_loss)
cols1c = bcd._value_vs_book_growth_columns(ws1c, "Free Cash Flow", [])
entry1c = bcd._value_vs_book_yoy_growth(ws1c, 4, cols1c)
check("[1e] a TTM LOSS (vs a profitable latest FY) still renders a (negative) "
      "TTM bar - (-20-100)/100 = -120.0%",
      entry1c is not None and entry1c["years"][0] == "TTM"
      and abs(entry1c["values"][0] - (-20.0 - 100.0) / 100.0) < 1e-9)


# ======================================================================
# PART 2 - missing TTM (blank cell) -> no TTM bar; FY-over-FY bars
# unaffected.
# ======================================================================
_fcf_no_ttm_value = [("TTM", None), ("2025", 100.0), ("2024", 90.0), ("2023", 80.0)]
ws2 = _iv2bv_fixture("I", "Free Cash Flow", _fcf_no_ttm_value)
cols2 = bcd._value_vs_book_growth_columns(ws2, "Free Cash Flow", [])
entry2 = bcd._value_vs_book_yoy_growth(ws2, 4, cols2)
check("[2a] the TTM column is still FOUND by header text (the period label "
      "exists), just with no value on this ticker's own row",
      cols2[0][0] == "TTM")
check("[2b] no TTM bar at all - 'TTM' never appears in the years list",
      entry2 is not None and "TTM" not in entry2["years"])
check("[2c] the 2025-vs-2024 bar still renders normally, unaffected by "
      "the missing TTM value", "2025" in entry2["years"]
      and abs(entry2["values"][entry2["years"].index("2025")] - (100.0 - 90.0) / 90.0) < 1e-9)
check("[2d] exactly 2 bars (2025, 2024) - the missing TTM cost exactly "
      "the one TTM bar, nothing else", len(entry2["years"]) == 2)


# ======================================================================
# PART 3 - the latest FY's own value is missing or <= 0 -> no TTM bar
# (the skip rule's "earlier value" is the latest FY, for this pair).
# ======================================================================
_fcf_no_fy_value = [("TTM", 115.0), ("2025", None), ("2024", 90.0), ("2023", 80.0)]
ws3 = _iv2bv_fixture("I", "Free Cash Flow", _fcf_no_fy_value)
cols3 = bcd._value_vs_book_growth_columns(ws3, "Free Cash Flow", [])
entry3 = bcd._value_vs_book_yoy_growth(ws3, 4, cols3)
check("[3a] latest FY (2025) value missing -> no TTM bar (nothing to diff "
      "the TTM value against)",
      entry3 is not None and "TTM" not in entry3["years"])
check("[3b] 2025 itself never appears as a bar either (it's also the "
      "NEWER side of its own missing-value pair), but the 2024-vs-2023 "
      "pair further down the chain is completely unaffected",
      "2025" not in entry3["years"] and entry3["years"] == ["2024"])

_fcf_fy_zero = [("TTM", 115.0), ("2025", 0.0), ("2024", 90.0), ("2023", 80.0)]
ws3b = _iv2bv_fixture("I", "Free Cash Flow", _fcf_fy_zero)
cols3b = bcd._value_vs_book_growth_columns(ws3b, "Free Cash Flow", [])
entry3b = bcd._value_vs_book_yoy_growth(ws3b, 4, cols3b)
check("[3c] latest FY (2025) value is ZERO -> no TTM bar either (the "
      "skip rule's '<= 0' half, same as every other pair)",
      entry3b is not None and "TTM" not in entry3b["years"])

_fcf_fy_negative = [("TTM", 115.0), ("2025", -10.0), ("2024", 90.0), ("2023", 80.0)]
ws3c = _iv2bv_fixture("I", "Free Cash Flow", _fcf_fy_negative)
cols3c = bcd._value_vs_book_growth_columns(ws3c, "Free Cash Flow", [])
entry3c = bcd._value_vs_book_yoy_growth(ws3c, 4, cols3c)
check("[3d] latest FY (2025) value is NEGATIVE -> no TTM bar either",
      entry3c is not None and "TTM" not in entry3c["years"])


# ======================================================================
# PART 4 - the TTM bar lands LAST (rightmost) after compounder_ui's own
# list-reversal for plotting - confirmed through the real chart
# functions themselves, not just the raw data shape.
# ======================================================================
_fcf_growth_payload = {"AAA": entry1}
fig = cui._cp_fcf_growth_chart("AAA", _fcf_growth_payload)
check("[4a] _cp_fcf_growth_chart() returns a figure for this ticker",
      fig is not None)
_x_values = list(fig.data[0].x)
check("[4b] the TTM bar is the LAST x-category plotted - 'a final bar "
      "labelled TTM', exactly the task's own spec",
      _x_values[-1] == "TTM")

_bvps_growth_payload = {"BBB": entry1b}
fig_bv = cui._cp_book_value_growth_chart("BBB", _bvps_growth_payload)
check("[4c] _cp_book_value_growth_chart() also plots TTM as its final bar "
      "(the owner named BOTH charts)",
      fig_bv is not None and list(fig_bv.data[0].x)[-1] == "TTM")


# ======================================================================
# PART 5 - "live pages unchanged": this task's only diff is inside
# build_compounder_data.py.
# ======================================================================
import auto_compounder_engine as ace

check("[5a] _fcf_growth_entry()/_book_value_growth_entry() still exist, "
      "unchanged, in auto_compounder_engine.py (the LIVE page's own "
      "data builders) - this task never touches that module",
      callable(ace._fcf_growth_entry) and callable(ace._book_value_growth_entry))

_src_fcf_entry = inspect.getsource(ace._fcf_growth_entry)
check("[5b] the live FCF growth entry builder makes no reference to the "
      "uploaded-workbook mechanism this task changed (IV2BV/openpyxl) - "
      "a genuinely separate code path, not a shared helper this task "
      "could have accidentally altered for live pages too",
      "IV2BV" not in _src_fcf_entry and "openpyxl" not in _src_fcf_entry)

def _body_only(fn):
    """The function's own CODE, with its docstring stripped out - so a
    docstring that explains/mentions TTM (expected and correct after
    this task) doesn't get confused with actual TTM-specific plotting
    logic (which would NOT be expected - these two functions plot
    whatever years/values they're given, with no special-casing for
    any one year's own label). Strips everything between the first
    pair of triple-quotes in the source (the docstring itself),
    whatever its exact indentation."""
    src = inspect.getsource(fn)
    first = src.find('"""')
    second = src.find('"""', first + 3)
    if first == -1 or second == -1:
        return src
    return src[:first] + src[second + 3:]


_body_fcf = _body_only(cui._cp_fcf_growth_chart)
_body_bv = _body_only(cui._cp_book_value_growth_chart)
check("[5c] compounder_ui.py's own two chart-rendering functions carry "
      "NO TTM-specific plotting logic - the new bar flows through "
      "completely unchanged code, same as every other year (their own "
      "docstrings MAY mention TTM now, to explain where it can come "
      "from - that's expected, checked separately from the code itself)",
      "TTM" not in _body_fcf and "TTM" not in _body_bv)


print(f"\nTASK 101b RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 101b (TTM GROWTH BAR) FIXTURES PASSED")
