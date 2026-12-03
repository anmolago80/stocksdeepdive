"""
TASK 91 (Director-directed, 3 Dec 2026) - Weekly scan calendar: show
every universe, not just Australia + USA.

PROBLEM: app.py's Weekly scan calendar (_render_scan_calendar_html, ~line
33364 pre-fix) built its rows from ONLY scanner_engine.AUSTRALIA_UNIVERSES
+ USA_UNIVERSES, so FTSE 100/250, TSX 60/Composite, DAX, CAC 40, AEX, SMI,
OMX Stockholm 30, Nikkei 225, TOPIX 500 (and any future universe) never
appeared on the grid, even though they scan/reprice nightly like any
AU/US universe.

FIX (display only): a new _scan_calendar_extra_universe_rows(cadence, cal)
helper returns every universe beyond AU/US that appears in the live
cadence (scheduler_engine.nightly_universe_cadence()) OR has any scan/
reprice record in the 7-day `cal` dict, grouped by market
(_SCAN_CALENDAR_MARKET_GROUPS: UK, Canada, Europe, Japan, then anything
unnamed, alphabetically) in a stable order with no duplicates.
_render_scan_calendar_html() appends these rows after the unchanged
AUSTRALIA_UNIVERSES + USA_UNIVERSES list and loops over the combined list
with the SAME per-row logic as before (✓/◦/blank, red-outline, ⧉) - no
change to scanning, scheduling, the health/integrity sections, or
anything else.

Covers:
  PART 1: _scan_calendar_extra_universe_rows() grouping/ordering (UK,
          Canada, Europe, Japan) from a fixture cadence.
  PART 2: a universe with a scan/reprice record but NO cadence entry
          still appears.
  PART 3: a universe named in both cadence and cal appears exactly once
          (no duplicates); an AU/US universe is never duplicated into
          the extra list even if it happens to appear in `cal`.
  PART 4: an unnamed/future universe (not in any market group) is
          appended last, alphabetically, rather than dropped.
  PART 5: _render_scan_calendar_html() - AU/US rows and their relative
          order are byte-identical to before this fix; the new rows
          render after them in the HTML.
  PART 6: red-outline / ✓ / ◦ rendering rules apply identically to a new
          (non-AU/US) row as to an existing one.

Full suite, 0 failures required alongside this file.

Run: python3 tests/test_director_task91_scan_calendar_universes.py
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


import app
import scanner_engine

# ======================================================================
# PART 1: grouping/ordering from a fixture cadence.
# ======================================================================
print("PART 1: grouping/ordering")

_cadence_1 = {
    "S&P 500": "daily",            # AU/US - must be excluded
    "ASX 200": "daily",            # AU/US - must be excluded
    "TSX 60": "tue",
    "FTSE 100": "sun",
    "DAX": "mon",
    "Nikkei 225": "mon",
}
_cal_1 = {}
_rows_1 = app._scan_calendar_extra_universe_rows(_cadence_1, _cal_1)

check("S&P 500 excluded (AU/US)", "S&P 500" not in _rows_1)
check("ASX 200 excluded (AU/US)", "ASX 200" not in _rows_1)
check("FTSE 100 present", "FTSE 100" in _rows_1)
check("TSX 60 present", "TSX 60" in _rows_1)
check("DAX present", "DAX" in _rows_1)
check("Nikkei 225 present", "Nikkei 225" in _rows_1)
check("FTSE 100 (UK) before TSX 60 (Canada)",
      _rows_1.index("FTSE 100") < _rows_1.index("TSX 60"))
check("TSX 60 (Canada) before DAX (Europe)",
      _rows_1.index("TSX 60") < _rows_1.index("DAX"))
check("DAX (Europe) before Nikkei 225 (Japan)",
      _rows_1.index("DAX") < _rows_1.index("Nikkei 225"))
check("exactly 4 extra rows", len(_rows_1) == 4)

# ======================================================================
# PART 2: a universe with a scan/reprice record but NO cadence entry
# still appears.
# ======================================================================
print("PART 2: record-only universe still appears")

_cadence_2 = {"S&P 500": "daily"}
_cal_2 = {"TOPIX 500": {"2026-11-28": "scan"}, "S&P 500": {"2026-11-28": "scan"}}
_rows_2 = app._scan_calendar_extra_universe_rows(_cadence_2, _cal_2)

check("TOPIX 500 (no cadence entry, has a scan record) appears", "TOPIX 500" in _rows_2)
check("S&P 500 (AU/US) still excluded even though it has a cal record",
      "S&P 500" not in _rows_2)
check("TOPIX 500 is the only extra row here", _rows_2 == ["TOPIX 500"])

# ======================================================================
# PART 3: no duplicates - named in both cadence and cal; AU/US never
# leaks into the extra list via cal.
# ======================================================================
print("PART 3: no duplicates")

_cadence_3 = {"FTSE 100": "sun"}
_cal_3 = {"FTSE 100": {"2026-11-28": "scan"}, "Nasdaq 100": {"2026-11-28": "scan"}}
_rows_3 = app._scan_calendar_extra_universe_rows(_cadence_3, _cal_3)

check("FTSE 100 (in both cadence and cal) appears exactly once",
      _rows_3.count("FTSE 100") == 1)
check("Nasdaq 100 (AU/US, only in cal) excluded", "Nasdaq 100" not in _rows_3)
check("no duplicates across the whole extra-row list", len(_rows_3) == len(set(_rows_3)))

# ======================================================================
# PART 4: an unnamed/future universe sorts last, alphabetically, never
# dropped.
# ======================================================================
print("PART 4: unnamed future universe never dropped")

_cadence_4 = {"FTSE 100": "sun", "Zzz New Market": "mon", "Bovespa": "wed"}
_cal_4 = {}
_rows_4 = app._scan_calendar_extra_universe_rows(_cadence_4, _cal_4)

check("unnamed universe 'Zzz New Market' still appears", "Zzz New Market" in _rows_4)
check("unnamed universe 'Bovespa' still appears", "Bovespa" in _rows_4)
check("named group (FTSE 100) sorts before any unnamed universe",
      _rows_4.index("FTSE 100") < _rows_4.index("Bovespa")
      and _rows_4.index("FTSE 100") < _rows_4.index("Zzz New Market"))
check("unnamed universes sort alphabetically among themselves ('Bovespa' before 'Zzz New Market')",
      _rows_4.index("Bovespa") < _rows_4.index("Zzz New Market"))

# ======================================================================
# PART 5: _render_scan_calendar_html() - AU/US order unchanged; new rows
# render after them.
# ======================================================================
print("PART 5: AU/US order unchanged, new rows render after")

_day_list = [
    ("2026-11-27", "Fri 27"), ("2026-11-28", "Sat 28"), ("2026-11-29", "Sun 29"),
    ("2026-11-30", "Mon 30"), ("2026-12-01", "Tue 01"), ("2026-12-02", "Wed 02"),
    ("2026-12-03", "Thu 03"),
]
_cadence_5 = {"FTSE 100": "sun", "TSX 60": "tue", "DAX": "mon", "Nikkei 225": "mon"}
_cal_5 = {
    "FTSE 100": {"2026-11-29": "scan"},
    "ASX 200": {"2026-11-27": "scan"},
}
_html_5 = app._render_scan_calendar_html(_cal_5, _cadence_5, _day_list)

# Match the exact "<td>{name}[ ⧉]</td>" cell, not a bare substring -
# several AU universe names are substrings of each other (e.g. "ASX 20"
# inside "ASX 200"), which would otherwise give a false position
# reading; a derived universe's cell also carries a trailing " ⧉".
def _cell_pos(html, u):
    derived = u in scanner_engine.DERIVED_UNIVERSES
    marker = f"<td>{u}{' ⧉' if derived else ''}</td>"
    return html.index(marker)


_au_us = scanner_engine.AUSTRALIA_UNIVERSES + scanner_engine.USA_UNIVERSES
_last_au_us_pos = max(_cell_pos(_html_5, _u) for _u in _au_us)
_first_extra_pos = min(_cell_pos(_html_5, _u)
                        for _u in ["FTSE 100", "TSX 60", "DAX", "Nikkei 225"])
check("every AU/US universe still present in the rendered HTML",
      all(_cell_pos(_html_5, _u) >= 0 for _u in _au_us))
check("every AU/US universe appears BEFORE every new extra-universe row",
      _last_au_us_pos < _first_extra_pos)

_au_us_positions = [_cell_pos(_html_5, _u) for _u in _au_us]
check("AU/US rows appear in their original, unchanged relative order",
      _au_us_positions == sorted(_au_us_positions))

check("FTSE 100 row present", "FTSE 100" in _html_5)
check("TSX 60 row present", "TSX 60" in _html_5)
check("DAX row present", "DAX" in _html_5)
check("Nikkei 225 row present", "Nikkei 225" in _html_5)

# ======================================================================
# PART 6: red-outline / mark rendering rules apply identically to a new
# row as to an existing AU/US row.
# ======================================================================
print("PART 6: outline/mark rules identical for new rows")

# DAX is cadence 'mon' -> scheduled on 2026-11-30 (a Monday) with NO scan
# record that day in _cal_5 above -> must get the red-outline cell.
_dax_row_start = _html_5.index("<td>DAX</td>")
_dax_row_end = _html_5.index("</tr>", _dax_row_start)
_dax_row_html = _html_5[_dax_row_start:_dax_row_end]
check("DAX (scheduled Monday, no scan record that day) gets the red outline",
      "outline:2px solid #fb7185" in _dax_row_html)

# FTSE 100 is cadence 'sun' -> scheduled on 2026-11-29 (a Sunday), and
# DOES have a 'scan' record that day in _cal_5 -> no outline, shows a tick.
_ftse_row_start = _html_5.index("<td>FTSE 100</td>")
_ftse_row_end = _html_5.index("</tr>", _ftse_row_start)
_ftse_row_html = _html_5[_ftse_row_start:_ftse_row_end]
check("FTSE 100 (scheduled Sunday, has a scan record that day) shows a tick",
      "✓" in _ftse_row_html)

# A universe present only via a cal record (no cadence entry) never gets
# an outline anywhere (no schedule to compare against) - re-use TOPIX 500
# from PART 2's fixture shape.
_cadence_6 = {}
_cal_6 = {"TOPIX 500": {"2026-11-27": "scan"}}
_html_6 = app._render_scan_calendar_html(_cal_6, _cadence_6, _day_list)
check("TOPIX 500 (record-only, no cadence) renders with no red outline anywhere",
      "outline:2px solid #fb7185" not in _html_6[_html_6.index("<td>TOPIX 500</td>"):])
check("TOPIX 500 (record-only, no cadence) shows Scheduled='-'",
      "<td>TOPIX 500</td><td style='color:#8aa0b8'>-</td>" in _html_6)

# ======================================================================
print(f"\n{passed} passed, {failed} failed")
if failed:
    sys.exit(1)
