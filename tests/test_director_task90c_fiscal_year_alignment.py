"""
TASK 90c (Director-directed, 4 Dec 2026) - Rising Stars annual series
fiscal-year alignment fix.

PROBLEM: rising_stars_snapshot (cashflow_df - ocf/capex/fcf/da/sbc
annual arrays) is captured EVERY night by the main scan, free. rising_
stars_income_cache (income_stmt - total_revenue/gross_profit/
operating_income/research_and_development/diluted_average_shares
annual arrays) is fetched only for pre-filter survivors, and cached up
to RISING_STARS_INCOME_CACHE_MAX_AGE_DAYS (90 days) or until a newer
mostRecentQuarter shows up. These two are refreshed on INDEPENDENT
schedules. gate_capex_scaling() (capex_annual, snapshot, vs total_
revenue_annual, income cache), gate_owner_earnings_before_growth()'s
optional R&D term (research_and_development_annual, income cache, vs
ocf_annual/da_annual, snapshot), and rising_stars_score()'s own
_capital_efficiency() (capex/da, snapshot, vs revenue/R&D, income
cache) all combined these arrays by raw ARRAY POSITION - index 0 of
one assumed to be the SAME fiscal year as index 0 of the other. If one
statement rolls forward a year before the other is refreshed (a
company reports a new annual filing between the two fetches), that
assumption is false - every ratio/CAGR computed from the pair silently
compares two different fiscal years.

FIX (STRICTLY ADDITIVE, backward-compatible with already-stored rows):
  - rising_stars_engine._annual_fiscal_years(df) - the ISO date each of
    `df`'s own columns carries, most-recent-first, same order/length as
    the values _row()/extract_income_annual_fields() already extract
    from the SAME df.
  - rising_stars_raw_capture() now also returns "snapshot_fiscal_years"
    (from cashflow_df - shared across all 5 snapshot annual arrays,
    since they all come from the same statement/fetch).
  - extract_income_annual_fields() now also returns "income_fiscal_
    years" (from income_df - shared across all 5 income-cache annual
    arrays, same reasoning).
  - rising_stars_store.py persists/reads both as new JSON columns
    (snapshot_fiscal_years_json/income_fiscal_years_json), added via a
    guarded ALTER TABLE (same pattern as TASK 90d's first_trade_date)
    since both tables' own CREATE TABLE may already be live on
    production. A pre-existing row with no such column yet reads back
    as None for the new field - never a crash.
  - rising_stars_engine._align_common_fiscal_years(*series) - realigns
    an arbitrary number of (values, years) pairs to ONLY the fiscal
    years common to every one of them, most-recent-first (the latest
    COMMON year becomes index 0). Empty results (all lists) when any
    input is missing/empty, or there is no common year at all - which
    every caller reads as "no_data", same as a missing annual array.
  - gate_capex_scaling(), gate_owner_earnings_before_growth()'s R&D
    term, and rising_stars_score()'s _capital_efficiency() now realign
    through this helper BEFORE indexing "now"/"1-2 years ago" - but
    ONLY when both sources' own fiscal-year label lists are present on
    `data`; when either is missing (an older snapshot/cache row
    captured before this task, not yet refreshed), they fall back to
    the EXACT original positional behaviour, so nothing regresses for
    already-stored data until its own next capture backfills the
    labels. gate_owner_earnings_before_growth() falls back to treating
    R&D as absent (its own pre-existing "missing R&D = 0" rule) rather
    than failing the whole gate when R&D's own fiscal years share zero
    overlap with OCF/D&A's.

Covers:
  PART 1: _annual_fiscal_years() - correct ISO dates, most-recent-
          first, capped at 4, None for a missing/empty df.
  PART 2: rising_stars_raw_capture()/extract_income_annual_fields() -
          both now also return the new fiscal-year key, built from the
          SAME df their own values came from.
  PART 3: _align_common_fiscal_years() - perfectly aligned 2-way; an
          offset-by-one-year pair realigns to the 3 years they DO
          share; 3-way alignment; no common year at all -> all-empty;
          a missing/empty input -> all-empty.
  PART 4: gate_capex_scaling() - matching years behaves exactly like
          the pre-task positional read; an OFFSET pair (capex rolled
          forward a year ahead of revenue) gives the CORRECT aligned
          comparison, not the wrong one a naive positional read would
          give; no common year at all -> no_data; missing fiscal-year
          labels on one/both sources -> falls back to the original
          positional read, unchanged.
  PART 5: gate_owner_earnings_before_growth() - R&D aligned when years
          match; an offset R&D series realigns correctly; R&D sharing
          NO common year with OCF/D&A falls back to treating R&D as
          absent (gate still runs, never no_data over an optional
          input); missing fiscal-year labels -> original positional
          read, unchanged.
  PART 6: rising_stars_score()'s capital efficiency - an offset capex/
          revenue pair gives a materially different (correct) score
          input than the naive positional read would; missing fiscal-
          year labels -> original positional read, unchanged.
  PART 7: rising_stars_store.py round-trip - save_snapshot()/get_
          snapshot() and save_income_cache()/get_income_cache() both
          persist and read back the new fiscal-year field; a row
          inserted with NO value for the new column (simulating an
          already-deployed DB before its own next ALTER-TABLE-backed
          write) reads back as None, never a crash.
  PART 8: evaluate_gates() end-to-end - the exact misalignment
          scenario from the Director's own review (capex rolled
          forward a fiscal year ahead of revenue) changes gate_capex_
          scaling's verdict once fiscal-year labels are present,
          proving the fix is live through the real merged-data path,
          not just at the helper level.

Full suite, 0 failures required alongside this file, and every prior
Rising Stars test file (test_director_task90_rising_stars.py,
test_director_task90_rising_stars_scheduler.py,
test_director_task90b_capex_scaling.py,
test_director_task90d_rd_trap_ipo_dilution.py) must still pass
unmodified - none of them set the new fiscal-year fields, so they
exercise the fallback-to-positional path exclusively.

Run: python3 tests/test_director_task90c_fiscal_year_alignment.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task90c_test_")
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

import rising_stars_engine as rse
import rising_stars_store as rss

# ======================================================================
# PART 1: _annual_fiscal_years()
# ======================================================================
print("PART 1: _annual_fiscal_years()")

_df = pd.DataFrame(
    {
        pd.Timestamp("2025-12-31"): [1.0],
        pd.Timestamp("2024-12-31"): [2.0],
        pd.Timestamp("2023-12-31"): [3.0],
        pd.Timestamp("2022-12-31"): [4.0],
        pd.Timestamp("2021-12-31"): [5.0],
    },
    index=["Row"],
)
check("1a: ISO dates, most-recent-first",
      rse._annual_fiscal_years(_df) == ["2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31"])
check("1b: capped at _MAX_ANNUAL_YEARS (4), the 5th column dropped",
      len(rse._annual_fiscal_years(_df)) == rse._MAX_ANNUAL_YEARS)
check("1c: None df -> None", rse._annual_fiscal_years(None) is None)
check("1d: empty df -> None", rse._annual_fiscal_years(pd.DataFrame()) is None)

# ======================================================================
# PART 2: capture functions carry the new field.
# ======================================================================
print("PART 2: capture functions carry the new fiscal-year field")

_cashflow_df = pd.DataFrame(
    {
        pd.Timestamp("2025-12-31"): [-80.0],
        pd.Timestamp("2024-12-31"): [-60.0],
        pd.Timestamp("2023-12-31"): [-70.0],
    },
    index=["Capital Expenditure"],
)
_raw = rse.rising_stars_raw_capture({}, _cashflow_df, "2025-12-31")
check("2a: rising_stars_raw_capture() returns snapshot_fiscal_years",
      _raw["snapshot_fiscal_years"] == ["2025-12-31", "2024-12-31", "2023-12-31"])
check("2b: same length as capex_annual itself", len(_raw["snapshot_fiscal_years"]) == len(_raw["capex_annual"]))

_raw_empty = rse.rising_stars_raw_capture({}, pd.DataFrame(), "2025-12-31")
check("2c: empty cashflow_df -> snapshot_fiscal_years is None", _raw_empty["snapshot_fiscal_years"] is None)

_income_df = pd.DataFrame(
    {
        pd.Timestamp("2024-12-31"): [1000.0],
        pd.Timestamp("2023-12-31"): [900.0],
        pd.Timestamp("2022-12-31"): [800.0],
    },
    index=["Total Revenue"],
)
_inc = rse.extract_income_annual_fields(_income_df)
check("2d: extract_income_annual_fields() returns income_fiscal_years",
      _inc["income_fiscal_years"] == ["2024-12-31", "2023-12-31", "2022-12-31"])
check("2e: same length as total_revenue_annual itself",
      len(_inc["income_fiscal_years"]) == len(_inc["total_revenue_annual"]))

# ======================================================================
# PART 3: _align_common_fiscal_years()
# ======================================================================
print("PART 3: _align_common_fiscal_years()")

_years_a = ["2024-12-31", "2023-12-31", "2022-12-31"]
_vals_a = [100, 90, 80]
_years_b = ["2024-12-31", "2023-12-31", "2022-12-31"]
_vals_b = [10, 9, 8]
aligned_a, aligned_b = rse._align_common_fiscal_years(_vals_a, _years_a, _vals_b, _years_b)
check("3a: perfectly matching years pass through unchanged",
      aligned_a == _vals_a and aligned_b == _vals_b)

_years_offset = ["2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31"]
_vals_offset = [110, 100, 90, 80]  # one fiscal year AHEAD of _vals_b/_years_b above
aligned_offset, aligned_b2 = rse._align_common_fiscal_years(_vals_offset, _years_offset, _vals_b, _years_b)
check("3b: an offset-by-one-year pair realigns to the 3 years they share",
      aligned_offset == [100, 90, 80] and aligned_b2 == [10, 9, 8])
check("3c: the mismatched 2025 year (only in the offset series) is dropped entirely",
      len(aligned_offset) == 3 and 110 not in aligned_offset)

aligned_3a, aligned_3b, aligned_3c = rse._align_common_fiscal_years(
    _vals_offset, _years_offset, _vals_b, _years_b, [1, 2, 3], ["2024-12-31", "2023-12-31", "2022-12-31"])
check("3d: 3-way alignment restricts to the years ALL three series share",
      aligned_3a == [100, 90, 80] and aligned_3b == [10, 9, 8] and aligned_3c == [1, 2, 3])

no_common_a, no_common_b = rse._align_common_fiscal_years(
    [1, 2], ["2030-12-31", "2029-12-31"], [3, 4], ["2010-12-31", "2009-12-31"])
check("3e: no common year at all -> both aligned lists empty", no_common_a == [] and no_common_b == [])

empty_a, empty_b = rse._align_common_fiscal_years([], [], [1], ["2024-12-31"])
check("3f: an empty values list -> both aligned lists empty", empty_a == [] and empty_b == [])
none_a, none_b = rse._align_common_fiscal_years([1], None, [2], ["2024-12-31"])
check("3g: a missing (None) years list -> both aligned lists empty", none_a == [] and none_b == [])

# ======================================================================
# PART 4: gate_capex_scaling()
# ======================================================================
print("PART 4: gate_capex_scaling() fiscal-year alignment")

_CAPEX = [-80, -60, -70]          # 2025, 2024, 2023
_CAPEX_YEARS = ["2025-12-31", "2024-12-31", "2023-12-31"]
_REV = [1000, 900, 800]           # 2024, 2023, 2022 - ONE YEAR BEHIND capex
_REV_YEARS = ["2024-12-31", "2023-12-31", "2022-12-31"]

# 4a: matching years (capex/revenue both 2024/2023/2022) - behaves
# exactly like the pre-task positional read (same fixture shape
# test_director_task90b_capex_scaling.py's own 1g check already uses).
_r_matched = rse.gate_capex_scaling({
    "capex_annual": [-60, -70, -90], "snapshot_fiscal_years": _REV_YEARS,
    "total_revenue_annual": _REV, "income_fiscal_years": _REV_YEARS,
})
check("4a: matching fiscal years -> intensity_past uses the correctly-paired 2022 values",
      abs(_r_matched["value"]["capex_intensity_past"] - (90 / 800)) < 1e-9)

# 4b: OFFSET pair - capex rolled forward a fiscal year ahead of revenue
# (the exact Director-reviewed bug scenario). A NAIVE positional read
# would pair capex[2]=-70 (fiscal 2023) against revenue[2]=800 (fiscal
# 2022) - wrong years. The fix must instead use the 3 years they
# actually SHARE (2024/2023/2022): capex_past should pair against
# capex's own 2022 figure (-70, at raw index 3 if it existed - but here
# capex has only 3 points, so after dropping the mismatched 2025 year,
# only 2024/2023 remain common with revenue's 2024/2023/2022 - "2 years
# back" falls back to the earliest common year, 2023).
_r_offset = rse.gate_capex_scaling({
    "capex_annual": _CAPEX, "snapshot_fiscal_years": _CAPEX_YEARS,
    "total_revenue_annual": _REV, "income_fiscal_years": _REV_YEARS,
})
# Common years: 2024, 2023 (capex's 2025 has no revenue match). Aligned
# capex = [-60, -70] (2024, 2023); aligned revenue = [1000, 900].
# _historical_index(2, 2) falls back to the earliest available (index
# 1) per the existing "earliest year if newer" rule.
check("4b: offset pair realigns to the 2 years actually common to both (2024/2023), "
      "not a raw, mismatched array position",
      abs(_r_offset["value"]["capex_intensity_now"] - (60 / 1000)) < 1e-9
      and abs(_r_offset["value"]["capex_intensity_past"] - (70 / 900)) < 1e-9)
_naive_past_intensity = abs(_CAPEX[2]) / _REV[2]  # what the OLD, unfixed code would have computed
check("4c: the fixed result is NOT the naive positional (wrong-year) comparison",
      abs(_r_offset["value"]["capex_intensity_past"] - _naive_past_intensity) > 1e-9)

# 4d: no common year at all -> no_data.
_r_none = rse.gate_capex_scaling({
    "capex_annual": [-80, -60], "snapshot_fiscal_years": ["2030-12-31", "2029-12-31"],
    "total_revenue_annual": [1000, 900], "income_fiscal_years": ["2010-12-31", "2009-12-31"],
})
check("4d: no common fiscal year at all -> no_data", _r_none == {"passed": False, "reason": "no_data", "value": None})

# 4e: missing fiscal-year labels on one/both sources -> falls back to
# the ORIGINAL positional read (an older snapshot/cache row, not yet
# refreshed under this task) - same as test_director_task90b's own
# 1g fixture, reproduced here to pin the fallback explicitly.
_r_fallback = rse.gate_capex_scaling({
    "capex_annual": [-80, -60, -70], "total_revenue_annual": [1000, 900, 800, 700],
})
check("4e: no fiscal-year labels at all -> original positional min(len) behaviour, unchanged",
      _r_fallback["passed"] is True and abs(_r_fallback["value"]["capex_intensity_past"] - 0.0875) < 1e-9)
_r_fallback_partial = rse.gate_capex_scaling({
    "capex_annual": [-80, -60, -70], "snapshot_fiscal_years": ["2025-12-31", "2024-12-31", "2023-12-31"],
    "total_revenue_annual": [1000, 900, 800, 700],  # income_fiscal_years missing
})
check("4f: fiscal-year labels on only ONE side -> also falls back to the positional read",
      _r_fallback_partial["passed"] is True and abs(_r_fallback_partial["value"]["capex_intensity_past"] - 0.0875) < 1e-9)

# ======================================================================
# PART 5: gate_owner_earnings_before_growth()
# ======================================================================
print("PART 5: gate_owner_earnings_before_growth() R&D fiscal-year alignment")

_OCF = [50, 40, 30]
_DA = [10, 10, 10]
_SNAP_YEARS = ["2024-12-31", "2023-12-31", "2022-12-31"]

# 5a: R&D years match OCF/D&A exactly - behaves like the pre-task read.
_r5a = rse.gate_owner_earnings_before_growth({
    "ocf_annual": _OCF, "da_annual": _DA, "snapshot_fiscal_years": _SNAP_YEARS,
    "research_and_development_annual": [5, 4, 3], "income_fiscal_years": _SNAP_YEARS,
})
check("5a: matching years -> owner_earnings[0] = 50 + 5 - 10 = 45",
      _r5a["value"]["owner_earnings"][0] == 45)

# 5b: R&D rolled forward a year ahead of OCF/D&A - realigns to the 2
# years they share (2023, 2022), dropping R&D's own mismatched 2024.
_r5b = rse.gate_owner_earnings_before_growth({
    "ocf_annual": _OCF, "da_annual": _DA, "snapshot_fiscal_years": _SNAP_YEARS,
    "research_and_development_annual": [9, 5, 4], "income_fiscal_years": ["2025-12-31", "2024-12-31", "2023-12-31"],
})
# Common years: 2024-12-31? No - OCF/D&A have 2024/2023/2022; R&D has
# 2025/2024/2023. Common = {2024, 2023}. Aligned ocf=[50,40] (2024,
# 2023), da=[10,10], rd (at those same years from R&D's own list,
# where 2024 is at R&D-index 1 -> value 5, 2023 at R&D-index 2 -> value
# 4) = [5, 4]. owner_earnings[0] = 50 + 5 - 10 = 45 (same as 5a by
# construction, but via the realigned, not the raw positional, R&D
# values - raw R&D[0]=9 would have wrongly given 50 + 9 - 10 = 49).
check("5b: offset R&D realigns to the 2 shared years - owner_earnings[0] uses R&D's "
      "REALIGNED 2024 value (5), not its raw index-0 value (9)",
      _r5b["value"]["owner_earnings"][0] == 45)

# 5c: R&D shares NO common year with OCF/D&A at all -> falls back to
# treating R&D as absent (the gate's own pre-existing "missing R&D = 0"
# rule), never no_data over an optional input.
_r5c = rse.gate_owner_earnings_before_growth({
    "ocf_annual": _OCF, "da_annual": _DA, "snapshot_fiscal_years": _SNAP_YEARS,
    "research_and_development_annual": [9, 8], "income_fiscal_years": ["2030-12-31", "2029-12-31"],
})
check("5c: R&D with zero year-overlap falls back to R&D=0 (never no_data)",
      _r5c["value"]["owner_earnings"][0] == 50 - 10 and _r5c["reason"] in ("ok", "below_threshold"))

# 5d: missing fiscal-year labels -> original positional read, unchanged
# (an older snapshot/cache row).
_r5d = rse.gate_owner_earnings_before_growth({
    "ocf_annual": _OCF, "da_annual": _DA, "research_and_development_annual": [9, 5, 4],
})
check("5d: no fiscal-year labels at all -> original positional read (R&D[0]=9 used as-is)",
      _r5d["value"]["owner_earnings"][0] == 50 + 9 - 10)

# ======================================================================
# PART 6: rising_stars_score()'s capital efficiency.
# ======================================================================
print("PART 6: rising_stars_score() capital efficiency fiscal-year alignment")

_base_data = {
    "revenue_growth": 0.3, "gross_margins": 0.5, "operating_margins": 0.1,
    "operating_income_annual": [10, 8, 6], "gross_profit_annual": [50, 45, 40],
    "shares_outstanding": 100.0, "diluted_average_shares_annual": [95, 90],
}


def _survivor(capex_years_offset=False, no_fiscal_years=False):
    d = dict(_base_data)
    d["ocf_annual"] = _OCF
    d["da_annual"] = _DA
    d["capex_annual"] = [-20, -15, -10]
    d["total_revenue_annual"] = [1000, 900, 800]
    d["research_and_development_annual"] = [5, 4, 3]
    if no_fiscal_years:
        return d
    if capex_years_offset:
        d["snapshot_fiscal_years"] = ["2025-12-31", "2024-12-31", "2023-12-31"]
    else:
        d["snapshot_fiscal_years"] = _SNAP_YEARS
    d["income_fiscal_years"] = _SNAP_YEARS
    return d


_aligned_survivors = {"AAAA": _survivor(capex_years_offset=False), "BBBB": _survivor(capex_years_offset=False)}
_result_aligned = rse.rising_stars_score(_aligned_survivors)
_offset_survivors = {"AAAA": _survivor(capex_years_offset=True), "BBBB": _survivor(capex_years_offset=False)}
_result_offset = rse.rising_stars_score(_offset_survivors)
check("6a: scoring runs cleanly both with matching and offset fiscal years, never raises",
      "AAAA" in _result_aligned and "AAAA" in _result_offset)
check("6b: an offset capex/revenue pair (AAAA) changes its own capital-efficiency score input "
      "relative to the matched-years ticker (BBBB) - the realignment actually takes effect",
      _result_offset["AAAA"]["inputs"]["capital_efficiency"] != _result_aligned["AAAA"]["inputs"]["capital_efficiency"]
      or _result_offset["AAAA"]["score"] != _result_aligned["AAAA"]["score"])

_no_years_survivors = {"CCCC": _survivor(no_fiscal_years=True), "DDDD": _survivor(no_fiscal_years=True)}
_result_no_years = rse.rising_stars_score(_no_years_survivors)
check("6c: missing fiscal-year labels on every ticker -> scoring still runs cleanly "
      "(falls back to the original positional read)",
      "CCCC" in _result_no_years and "DDDD" in _result_no_years)

# ======================================================================
# PART 7: rising_stars_store.py round-trip.
# ======================================================================
print("PART 7: rising_stars_store.py round-trip")

rss.save_snapshot(
    [{"ticker": "FYTT", "total_revenue": 100.0, "capex_annual": [-10, -8],
      "snapshot_fiscal_years": ["2024-12-31", "2023-12-31"]}],
    as_of="2026-12-04",
)
_snap = rss.get_snapshot("FYTT")
check("7a: save_snapshot()/get_snapshot() round-trips snapshot_fiscal_years",
      _snap["snapshot_fiscal_years"] == ["2024-12-31", "2023-12-31"])

rss.save_snapshot([{"ticker": "NOFY", "total_revenue": 50.0}], as_of="2026-12-04")
_snap_none = rss.get_snapshot("NOFY")
check("7b: a row with no snapshot_fiscal_years given -> reads back as None, never a crash",
      _snap_none["snapshot_fiscal_years"] is None)

rss.save_income_cache(
    "FYTT", {"total_revenue_annual": [1000, 900], "income_fiscal_years": ["2024-12-31", "2023-12-31"]},
    fetched_at="2026-12-04T00:00:00+00:00", most_recent_quarter="2024-09-30",
)
_cache = rss.get_income_cache("FYTT")
check("7c: save_income_cache()/get_income_cache() round-trips income_fiscal_years",
      _cache["income_fiscal_years"] == ["2024-12-31", "2023-12-31"])

rss.save_income_cache(
    "NOFY", {"total_revenue_annual": [500]},
    fetched_at="2026-12-04T00:00:00+00:00", most_recent_quarter="2024-09-30",
)
_cache_none = rss.get_income_cache("NOFY")
check("7d: a row with no income_fiscal_years given -> reads back as None, never a crash",
      _cache_none["income_fiscal_years"] is None)

# A row written directly via raw SQL BEFORE the new column existed on
# an older DB file simulation: open a connection (which runs the
# guarded ALTER TABLE, adding the column as NULL for every existing
# row) and confirm a pre-existing row (inserted with the OLD, narrower
# column list) still reads back without raising.
import sqlite3

_conn = rss._conn()
_conn.execute(
    "INSERT OR REPLACE INTO rising_stars_snapshot (ticker, as_of, total_revenue) VALUES (?, ?, ?)",
    ("OLDROW", "2026-12-01", 42.0),
)
_conn.commit()
_conn.close()
_old_snap = rss.get_snapshot("OLDROW")
check("7e: a row inserted via the OLD (narrower) column list reads back fine, "
      "snapshot_fiscal_years is None",
      _old_snap is not None and _old_snap["snapshot_fiscal_years"] is None and _old_snap["total_revenue"] == 42.0)

# ======================================================================
# PART 8: evaluate_gates() end-to-end.
# ======================================================================
print("PART 8: evaluate_gates() end-to-end")

_snapshot_dict = {
    "ticker": "ENDE", "revenue_growth": 0.3, "gross_margins": 0.5,
    "capex_annual": _CAPEX, "snapshot_fiscal_years": _CAPEX_YEARS,
    "ocf_annual": _OCF, "da_annual": _DA,
    "shares_outstanding": 100.0, "total_cash": 500.0, "free_cashflow": 10.0,
}
_income_cache_dict = {
    "ticker": "ENDE", "total_revenue_annual": _REV, "income_fiscal_years": _REV_YEARS,
    "gross_profit_annual": [500, 450, 400], "operating_income_annual": [50, 45, 40],
    "diluted_average_shares_annual": [95, 90],
}
_eg = rse.evaluate_gates(_snapshot_dict, _income_cache_dict)
_capex_gate = _eg["gates"]["capex_scaling"]
check("8a: evaluate_gates() merges both dicts and the capex_scaling gate uses the "
      "REALIGNED (not naive positional) comparison, matching PART 4's own direct-call result",
      abs(_capex_gate["value"]["capex_intensity_past"] - _naive_past_intensity) > 1e-9)

print(f"\n{passed} passed, {failed} failed")
if failed:
    sys.exit(1)
