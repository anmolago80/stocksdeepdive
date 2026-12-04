"""
TASK 90d (Director-directed, owner-approved 4 Dec 2026) - Rising Stars:
"R&D trap" + "IPO dilution artifact" fix.

Evidence (owner's gate funnel, 4 Dec, 60 of 204 fetched): Owner
earnings 152 -> 13; Dilution 4 -> 0; near misses AXSM, BBIO, CAI, CHYM
all failed ONLY Dilution.

Covers (matching the task's own enumerated test list):
  1. A no-R&D company (research_and_development_annual missing/None)
     passes gate_owner_earnings_before_growth() when OCF - D&A > 0 -
     a missing R&D series is R&D = 0, never "no_data". OCF/D&A missing
     is still "no_data" (which field, for the near-miss display).
     Same R&D-as-0 rule in the capital-efficiency score term.
  2. A Chime-shaped recent IPO (first_trade_date ~1.3y before
     most_recent_quarter, 3 annual columns with small PRE-IPO share
     counts in the older columns) has its dilution measured ONLY from
     the first post-listing annual column - not the pre-IPO ones.
  3. A long-listed heavy diluter (BBIO-shaped: no first_trade_date, or
     a first_trade_date long enough ago to clear dilution_max_history_
     years) still fails dilution on its full, unrestricted history -
     TASK 90d must never let a genuine diluter pass.
  4. Funnel's "no data" broken down BY GATE (no_data_by_gate), not one
     combined count - item 4.
  5. Near-miss values are shown: a dilution below_threshold near-miss
     carries "dilution_cagr", a no_data near-miss carries "missing" -
     item 3's own display requirement, and top100_render.py's own
     _rising_stars_near_miss_detail() formats them correctly.

Run: python3 tests/test_director_task90d_rd_trap_ipo_dilution.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import rising_stars_engine as rse  # noqa: E402
import top100_render  # noqa: E402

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


# ======================================================================
# PART 1 (item 1): missing R&D series = R&D of 0, not "no_data".
# OCF/D&A missing is still "no_data", and names which field.
# ======================================================================
_NO_RD = {
    # research_and_development_annual intentionally absent.
    "ocf_annual": [50, 40, 30], "da_annual": [10, 8, 6],
}
_res_no_rd = rse.gate_owner_earnings_before_growth(_NO_RD)
check("[1a] no-R&D company passes gate 3 when OCF - D&A > 0 (50-10=40>0)",
      _res_no_rd["passed"] and _res_no_rd["reason"] == "ok")
check("[1b] its owner_earnings series is OCF - D&A (R&D added back as 0)",
      _res_no_rd["value"]["owner_earnings"][0] == 40.0)

_NO_RD_EXPLICIT_NONE = dict(_NO_RD, research_and_development_annual=None)
_res_no_rd_none = rse.gate_owner_earnings_before_growth(_NO_RD_EXPLICIT_NONE)
check("[1c] an explicit None R&D series behaves identically to a missing key",
      _res_no_rd_none["passed"] and _res_no_rd_none["value"]["owner_earnings"][0] == 40.0)

_MISSING_OCF = {"da_annual": [10, 8, 6], "research_and_development_annual": [5, 4, 3]}
_res_missing_ocf = rse.gate_owner_earnings_before_growth(_MISSING_OCF)
check("[1d] missing OCF is still 'no_data', naming OCF (near-miss display, item 3)",
      not _res_missing_ocf["passed"] and _res_missing_ocf["reason"] == "no_data"
      and _res_missing_ocf["value"]["missing"] == "OCF")

_MISSING_DA = {"ocf_annual": [50, 40, 30], "research_and_development_annual": [5, 4, 3]}
_res_missing_da = rse.gate_owner_earnings_before_growth(_MISSING_DA)
check("[1e] missing D&A is still 'no_data', naming D&A",
      not _res_missing_da["passed"] and _res_missing_da["reason"] == "no_data"
      and _res_missing_da["value"]["missing"] == "D&A")

_WITH_RD = {
    "ocf_annual": [50, 40, 30], "da_annual": [10, 8, 6],
    "research_and_development_annual": [20, 15, 10],
}
_res_with_rd = rse.gate_owner_earnings_before_growth(_WITH_RD)
check("[1f] a company that DOES report R&D still adds it back on top of OCF (50+20-10=60)",
      _res_with_rd["passed"] and _res_with_rd["value"]["owner_earnings"][0] == 60.0)

# The same R&D-as-0 rule in the capital-efficiency score term (inside
# rising_stars_score()) - a no-R&D company still gets a real capital-
# efficiency score instead of being dropped from scoring entirely.
_NO_RD_SCORE_CO = dict(
    revenue_growth=0.30, gross_margins=0.45, operating_margins=0.08,
    total_cash=200.0, shares_outstanding=100.0, free_cashflow=10.0,
    total_revenue_annual=[500, 400, 310, 240], gross_profit_annual=[225, 170, 124, 90],
    operating_income_annual=[40, 20, 5, -5],
    # research_and_development_annual intentionally absent.
    ocf_annual=[50, 35, 20, 10], capex_annual=[15, 12, 10, 8], da_annual=[10, 8, 6, 5],
    diluted_average_shares_annual=[102, 100, 98],
)
_scored_no_rd = rse.rising_stars_score({"NORD": _NO_RD_SCORE_CO})
check("[1g] rising_stars_score() scores a no-R&D company (capital-efficiency term is "
      "computable, not None, when R&D is simply absent)",
      0 <= _scored_no_rd["NORD"]["score"] <= 100)


# ======================================================================
# PART 2 (item 2): Chime-shaped recent IPO - dilution measured ONLY
# from the first post-listing annual column, not pre-IPO ones.
# ======================================================================
# IPO June 2025, most recent quarter ~16 months later -> years_since_
# listing ~1.33 (>= 1 and < dilution_max_history_years=3, so the
# capped-lookback branch fires, floor(1.33) = 1 -> n=1, comparing only
# against diluted_annual[0]).
_CHIME = {
    "first_trade_date": "2025-06-01",
    "most_recent_quarter": "2026-09-30",
    "shares_outstanding": 510.0,
    # most-recent-first: [0]=latest FY (post-IPO, big jump),
    # [1]/[2]=pre-IPO years (tiny share count - NOT genuine dilution).
    "diluted_average_shares_annual": [500.0, 120.0, 100.0],
}
_res_chime = rse.gate_dilution(_CHIME)
check("[2a] Chime-shaped recent IPO passes dilution (510/500-1=2%, well under the 6% cap)",
      _res_chime["passed"] and _res_chime["reason"] == "ok")
check("[2b] its CAGR is computed against the POST-listing column only (years=1), "
      "never the pre-IPO ones",
      _res_chime["value"]["years"] == 1
      and abs(_res_chime["value"]["dilution_cagr"] - (510.0 / 500.0 - 1)) < 1e-9)
check("[2c] sanity: the OLD unrestricted 3-year comparison against the pre-IPO column "
      "(100) would have wrongly failed this exact company",
      (510.0 / 100.0) ** (1 / 3) - 1 > rse.RISING_STARS_GATES["dilution_max_cagr"])

# Listed < 1 year ago -> direct 1-period comparison, no exponent.
_BRAND_NEW_IPO = {
    "first_trade_date": "2026-03-01", "most_recent_quarter": "2026-09-30",
    "shares_outstanding": 102.0, "diluted_average_shares_annual": [100.0, 40.0],
}
_res_brand_new = rse.gate_dilution(_BRAND_NEW_IPO)
check("[2d] listed <1yr ago: direct comparison against diluted_annual[0] only "
      "(102/100-1=2%), the pre-IPO 40 never enters it",
      _res_brand_new["passed"] and _res_brand_new["value"]["years"] == 1
      and abs(_res_brand_new["value"]["dilution_cagr"] - 0.02) < 1e-9)

# Listed <1yr ago with no usable post-listing annual column at all ->
# "recent_ipo" pass, never counted as a dilution failure.
_BRAND_NEW_NO_HISTORY = {
    "first_trade_date": "2026-03-01", "most_recent_quarter": "2026-09-30",
    "shares_outstanding": 102.0,
}
_res_no_hist = rse.gate_dilution(_BRAND_NEW_NO_HISTORY)
check("[2e] listed <1yr ago with no diluted-share history at all -> passes with "
      "reason 'recent_ipo', never a dilution failure",
      _res_no_hist["passed"] and _res_no_hist["reason"] == "recent_ipo"
      and _res_no_hist["value"].get("recent_ipo") is True)

# Listed >=1yr but data runs out before any post-listing column -> also "recent_ipo".
_CAPPED_TO_ZERO = {
    "first_trade_date": "2025-01-01", "most_recent_quarter": "2026-09-30",
    "shares_outstanding": 200.0, "diluted_average_shares_annual": None,
}
_res_capped_zero = rse.gate_dilution(_CAPPED_TO_ZERO)
check("[2f] listed >=1yr ago but no diluted-share history -> 'recent_ipo' pass, not a "
      "dilution failure",
      _res_capped_zero["passed"] and _res_capped_zero["reason"] == "recent_ipo")


# ======================================================================
# PART 3 (item 3): a long-listed heavy diluter (BBIO-shaped) still
# fails on its full, unrestricted history - the IPO fix never
# whitewashes a genuine long-term diluter.
# ======================================================================
_BBIO_NO_DATE = {
    # No first_trade_date on file at all (common for a long-listed
    # company nightly_scan never had to backfill) -> falls straight
    # through to the original, unrestricted behaviour.
    "shares_outstanding": 140.0,
    "diluted_average_shares_annual": [102.0, 100.0, 98.0],
}
_res_bbio_no_date = rse.gate_dilution(_BBIO_NO_DATE)
check("[3a] BBIO-shaped heavy diluter with no first_trade_date on file still fails "
      "dilution on the full 3-year history",
      not _res_bbio_no_date["passed"] and _res_bbio_no_date["reason"] == "below_threshold")

_BBIO_OLD_IPO = dict(_BBIO_NO_DATE, first_trade_date="2010-01-01", most_recent_quarter="2026-09-30")
_res_bbio_old = rse.gate_dilution(_BBIO_OLD_IPO)
check("[3b] BBIO-shaped heavy diluter listed long enough ago to clear dilution_max_"
      "history_years also still fails, via the explicit 'years_since_listing >= cap' path",
      not _res_bbio_old["passed"] and _res_bbio_old["reason"] == "below_threshold")
check("[3c] both long-listed paths (no date on file, and an old date) agree on the "
      "same CAGR - the IPO fix changes nothing for a genuinely long-listed company",
      abs(_res_bbio_no_date["value"]["dilution_cagr"] - _res_bbio_old["value"]["dilution_cagr"]) < 1e-9)


# ======================================================================
# PART 4 (item 4): funnel's "no data" broken down BY GATE.
# ======================================================================
_all_for_no_data_breakdown = {
    "MISSING_OCF": _MISSING_OCF,  # no_data at owner_earnings_before_growth
    "MISSING_DA": _MISSING_DA,    # no_data at owner_earnings_before_growth
    "EMPTY": {},                  # no_data at (at least) revenue_growth
}
_funnel_nd = rse.ranked_rising_stars(_all_for_no_data_breakdown)
check("[4a] no_data_by_gate counts owner_earnings_before_growth's no_data separately "
      "from other gates' no_data (both MISSING_OCF and MISSING_DA fired it)",
      _funnel_nd["no_data_by_gate"]["owner_earnings_before_growth"] >= 2)
check("[4b] no_data_by_gate is a per-gate dict covering every gate name, not a single "
      "combined counter",
      set(_funnel_nd["no_data_by_gate"].keys()) == {n for n, _ in rse.GATE_FUNCTIONS})


# ======================================================================
# PART 5 (item 3/5): near-miss values are shown - dilution carries
# "dilution_cagr", no_data carries "missing" - and top100_render.py's
# own formatter renders them the way the task's own examples show
# ("CHYM - Dilution (18.2%/yr)", "XYZ - Owner earnings (no data: OCF)").
# ======================================================================
_GOOD_FULL = {
    "revenue_growth": 0.30, "gross_margins": 0.45, "operating_margins": 0.08,
    "total_cash": 200.0, "shares_outstanding": 100.0, "free_cashflow": 10.0,
    "total_revenue_annual": [500, 400, 310, 240], "gross_profit_annual": [225, 170, 124, 90],
    "operating_income_annual": [40, 20, 5, -5], "research_and_development_annual": [60, 48, 38, 30],
    "ocf_annual": [50, 35, 20, 10], "capex_annual": [15, 12, 10, 8], "da_annual": [10, 8, 6, 5],
    "diluted_average_shares_annual": [102, 100, 98],
}
_CHYM = dict(_GOOD_FULL, shares_outstanding=182.0)  # heavy dilution vs history -> near-miss
_funnel_nm = rse.ranked_rising_stars({"GOOD": _GOOD_FULL, "CHYM": _CHYM})
_chym_nm = next(nm for nm in _funnel_nm["near_misses"] if nm["ticker"] == "CHYM")
check("[5a] CHYM-shaped near-miss (dilution only) carries a 'dilution_cagr' value",
      _chym_nm["failed_gate"] == "dilution" and "dilution_cagr" in _chym_nm["value"])
_chym_detail = top100_render._rising_stars_near_miss_detail(
    _chym_nm["failed_gate"], _chym_nm["value"], "en")
check("[5b] top100_render formats it as '(+NN.N%/yr)', matching the task's own example shape",
      _chym_detail.strip().startswith("(") and "%/yr)" in _chym_detail)

_NO_DATA_NM = {  # fails ONLY owner_earnings_before_growth, with 'no_data'/missing OCF
    "revenue_growth": 0.30, "gross_margins": 0.45, "operating_margins": 0.08,
    "total_cash": 200.0, "shares_outstanding": 100.0, "free_cashflow": 10.0,
    "total_revenue_annual": [500, 400, 310, 240], "gross_profit_annual": [225, 170, 124, 90],
    "operating_income_annual": [40, 20, 5, -5], "research_and_development_annual": [60, 48, 38, 30],
    # ocf_annual intentionally absent -> owner_earnings_before_growth = no_data (missing OCF)
    "capex_annual": [15, 12, 10, 8], "da_annual": [10, 8, 6, 5],
    "diluted_average_shares_annual": [102, 100, 98],
}
_funnel_nm2 = rse.ranked_rising_stars({"GOOD": _GOOD_FULL, "XYZ": _NO_DATA_NM})
_xyz_nm = next((nm for nm in _funnel_nm2["near_misses"] if nm["ticker"] == "XYZ"), None)
check("[5c] a ticker failing ONLY owner_earnings_before_growth (no_data, missing OCF) "
      "is a clean near-miss carrying the missing-field value",
      _xyz_nm is not None and _xyz_nm["failed_gate"] == "owner_earnings_before_growth"
      and _xyz_nm["value"].get("missing") == "OCF")
_xyz_detail = top100_render._rising_stars_near_miss_detail(
    _xyz_nm["failed_gate"], _xyz_nm["value"], "en")
check("[5d] top100_render formats it as '(no data: OCF)', matching the task's own example shape",
      "OCF" in _xyz_detail and "(" in _xyz_detail)

# Funnel/near-miss HTML renders without raising for both shapes, and
# includes the awaiting-statements-cap line (item 4's own 2nd half).
_html = top100_render._rising_stars_funnel_html(
    _funnel_nm2["funnel"], _funnel_nm2["no_data_by_gate"], _funnel_nm2["near_misses"], 42, "en")
check("[5e] _rising_stars_funnel_html() renders cleanly and includes the awaiting-cap count",
      isinstance(_html, str) and "42" in _html)
_html_es = top100_render._rising_stars_funnel_html(
    _funnel_nm2["funnel"], _funnel_nm2["no_data_by_gate"], _funnel_nm2["near_misses"], 0, "es")
check("[5f] same call renders in Spanish without raising",
      isinstance(_html_es, str) and len(_html_es) > 0)


print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
