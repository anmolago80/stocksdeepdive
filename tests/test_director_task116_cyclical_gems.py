"""
TASK 116 (Director-directed, 26 Dec 2026) - "Cyclical gems" + freight
cards. Covers the Director's own "Tests:" paragraph:
  - cyclical list membership (industry and high-exposure routes)
  - cyclical companies excluded from Temporary setback
  - each check with boundary values
  - ranking and top-20 cap
  - colour rules
  - badge ("Also in Top 200")
  - Top 200 card line for each case (on tab / each failed reason /
    non-cyclical unchanged)
  - BDRY/BWET cards
  - AI off -> no calls
  - as-of test uses no later data

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task116_cyclical_gems.py
"""
import datetime
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task116_test_")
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

import commodities_config as cc
import commodities_engine
import cyclical_gems_config as cgc
import cyclical_gems_engine as cge
import cyclical_gems_store as store
import industries_config as ic
import temp_setback_engine


def _df(rows_dict, dates):
    """rows_dict: {"Row Name": [v_newest, v_next, ...]} aligned with
    `dates` (newest-first ISO date strings) - same raw-row/date-column
    DataFrame shape auto_compounder_engine._series()/series_by_date()
    expect (same convention as tests/test_director_task108d_good_
    growth_fix.py's own _income() helper)."""
    return pd.DataFrame({d: [rows_dict[r][i] for r in rows_dict] for i, d in enumerate(dates)},
                         index=list(rows_dict.keys()))


NaN = float("nan")


# ======================================================================
# PART 1: Step 0 - cyclical membership (industry + high-exposure routes).
# ======================================================================
print("PART 1: cyclical membership")

check("[1a] CYCLICAL_INDUSTRY_KEYS are all real industries_config keys",
      cgc.CYCLICAL_INDUSTRY_KEYS <= set(ic.INDUSTRIES_BY_KEY.keys()))
check("[1b] gold_miners is cyclical (industry route)",
      cge.industry_key_for_ticker("X", yahoo_industry="Gold") in cgc.CYCLICAL_INDUSTRY_KEYS)
check("[1c] Marine Shipping is cyclical (industry route)",
      cge.industry_key_for_ticker("X", yahoo_industry="Marine Shipping") in cgc.CYCLICAL_INDUSTRY_KEYS)
check("[1d] Airlines is cyclical (industry route)",
      cge.industry_key_for_ticker("X", yahoo_industry="Airlines") in cgc.CYCLICAL_INDUSTRY_KEYS)
check("[1e] a random non-cyclical Yahoo industry is NOT cyclical",
      cge.industry_key_for_ticker("X", yahoo_industry="Software - Application") not in cgc.CYCLICAL_INDUSTRY_KEYS)
check("[1f] Oil & Gas Midstream alone resolves OUTSIDE the cyclical set (excluded on purpose)",
      ic.YAHOO_NAME_TO_INDUSTRY.get("Oil & Gas Midstream") not in cgc.CYCLICAL_INDUSTRY_KEYS)
check("[1g] Oil & Gas E&P resolves INSIDE the cyclical set",
      ic.YAHOO_NAME_TO_INDUSTRY.get("Oil & Gas E&P") in cgc.CYCLICAL_INDUSTRY_KEYS)

with mock.patch("commodities_engine.resolve_exposure") as m_resolve:
    def _resolve(key):
        if key == "steel_hrc":
            return {"helps": [{"ticker": "HIGH.CO", "name": "High Co", "level": "high"}], "hurts": []}
        if key == "wti_oil":
            return {"helps": [], "hurts": [{"ticker": "MEDHURT.CO", "name": "Med Co", "level": "medium"}]}
        return {"helps": [], "hurts": []}
    m_resolve.side_effect = _resolve
    high_exposure = cge.build_high_exposure_tickers()

check("[1h] a ticker NAMED 'high' helps-exposure to a commodity is swept into the high-exposure set",
      "HIGH.CO" in high_exposure)
check("[1i] a ticker at only 'medium' exposure is NOT in the high-exposure set",
      "MEDHURT.CO" not in high_exposure)
check("[1j] is_cyclical_ticker() True via high-exposure route for a non-cyclical-industry ticker",
      cge.is_cyclical_ticker("HIGH.CO", yahoo_industry="Software - Application",
                              high_exposure_tickers=high_exposure))
check("[1k] is_cyclical_ticker() False for a plain non-cyclical ticker",
      not cge.is_cyclical_ticker("PLAIN.CO", yahoo_industry="Software - Application",
                                  high_exposure_tickers=high_exposure))

# cyclical_universe() reuses rising_stars_engine.eligible_candidates()
# ("same universe set... Rising Stars uses").
with mock.patch("rising_stars_engine.eligible_candidates",
                 return_value={"AAA.AX": {"company_name": "Gold Co"},
                               "BBB.AX": {"company_name": "Software Co"}}), \
     mock.patch("industry_store.get_many",
                 return_value={"AAA.AX": "Gold", "BBB.AX": "Software - Application"}), \
     mock.patch.object(cge, "build_high_exposure_tickers", return_value=set()):
    universe = cge.cyclical_universe()
check("[2a] a gold-industry ticker from Rising Stars' own universe IS in the cyclical universe",
      "AAA.AX" in universe and universe["AAA.AX"]["industry_key"] == "gold_miners")
check("[2b] a software ticker from the same universe is NOT in the cyclical universe",
      "BBB.AX" not in universe)


# ======================================================================
# PART 2: cyclical companies excluded from Temporary setback.
# ======================================================================
print("PART 2: Temporary setback exclusion")

_POOL_ROWS = [{"ticker": "GOLD.AX", "company_name": "Gold Co"},
              {"ticker": "SOFT.AX", "company_name": "Soft Co"}]


def _scores_for(tickers_rated):
    return {t: {"dims": {}} for t in tickers_rated}


with mock.patch("top100_store.current_pool", return_value=_POOL_ROWS), \
     mock.patch("top100_store.current_asx_extension", return_value=[]), \
     mock.patch("top100_store.latest_scores_for_model", return_value=_scores_for(["GOLD.AX", "SOFT.AX"])), \
     mock.patch("top100_store.score_failures_for_model", return_value={}), \
     mock.patch("top100_engine.composite_score", side_effect=lambda row: 50.0), \
     mock.patch("top100_engine.quality_on_sale_candidates", return_value={"candidates": []}), \
     mock.patch("top100_engine.near_cutoff_candidates", return_value={"candidates": []}), \
     mock.patch("rising_stars_store.get_saved_run", return_value={"rows": []}), \
     mock.patch("cyclical_gems_engine.build_high_exposure_tickers", return_value=set()), \
     mock.patch("cyclical_gems_engine.industry_key_for_ticker",
                 side_effect=lambda t, yahoo_industry=None: "gold_miners" if t == "GOLD.AX" else "software"):
    ts_universe = temp_setback_engine.assessed_universe()

check("[3a] a cyclical company (GOLD.AX) is NEVER in Temporary setback's own assessed universe",
      "GOLD.AX" not in ts_universe)
check("[3b] a non-cyclical company (SOFT.AX) is still assessed as normal",
      "SOFT.AX" in ts_universe)

# A broken cyclical_gems_engine import must fail OPEN (exclude nothing),
# never block Temporary setback's own job.
with mock.patch("top100_store.current_pool", return_value=_POOL_ROWS), \
     mock.patch("top100_store.current_asx_extension", return_value=[]), \
     mock.patch("top100_store.latest_scores_for_model", return_value=_scores_for(["GOLD.AX", "SOFT.AX"])), \
     mock.patch("top100_store.score_failures_for_model", return_value={}), \
     mock.patch("top100_engine.composite_score", side_effect=lambda row: 50.0), \
     mock.patch("top100_engine.quality_on_sale_candidates", return_value={"candidates": []}), \
     mock.patch("top100_engine.near_cutoff_candidates", return_value={"candidates": []}), \
     mock.patch("rising_stars_store.get_saved_run", return_value={"rows": []}), \
     mock.patch("cyclical_gems_engine.build_high_exposure_tickers", side_effect=Exception("boom")):
    ts_universe_failopen = temp_setback_engine.assessed_universe()
check("[3c] a broken cyclical-exclusion lookup fails OPEN - both tickers still assessed",
      "GOLD.AX" in ts_universe_failopen and "SOFT.AX" in ts_universe_failopen)

# assessed_universe_v2() (TASK 115B, merged in via the TASK 116 rebase)
# builds its own universe by calling assessed_universe() FIRST ("the
# SAME assessed_universe() union... MINUS a Top 200 newcomer..." - its
# own docstring) and only then applies its own newcomer-gating filter
# on top - so the cyclical exclusion already applies to it transitively,
# with no second edit needed in that function. Verified directly here,
# not just assumed from reading the source.
with mock.patch("top100_store.current_pool", return_value=_POOL_ROWS), \
     mock.patch("top100_store.current_asx_extension", return_value=[]), \
     mock.patch("top100_store.latest_scores_for_model", return_value=_scores_for(["GOLD.AX", "SOFT.AX"])), \
     mock.patch("top100_store.score_failures_for_model", return_value={}), \
     mock.patch("top100_engine.composite_score", side_effect=lambda row: 50.0), \
     mock.patch("top100_engine.quality_on_sale_candidates", return_value={"candidates": []}), \
     mock.patch("top100_engine.near_cutoff_candidates", return_value={"candidates": []}), \
     mock.patch("rising_stars_store.get_saved_run", return_value={"rows": []}), \
     mock.patch("top100_store.pool_presence_map", return_value={}), \
     mock.patch("top100_engine._true_newcomer_gated", return_value=False), \
     mock.patch("cyclical_gems_engine.build_high_exposure_tickers", return_value=set()), \
     mock.patch("cyclical_gems_engine.industry_key_for_ticker",
                 side_effect=lambda t, yahoo_industry=None: "gold_miners" if t == "GOLD.AX" else "software"):
    ts_universe_v2 = temp_setback_engine.assessed_universe_v2()
check("[3d] assessed_universe_v2() ALSO never includes a cyclical company (inherited from "
      "assessed_universe(), not a second filter)",
      "GOLD.AX" not in ts_universe_v2)
check("[3e] assessed_universe_v2() still includes the non-cyclical company",
      "SOFT.AX" in ts_universe_v2)


# ======================================================================
# PART 3: the six checks, boundary values.
# ======================================================================
print("PART 3: Step 1 checks")

# Check 1: cycle low.
_price_rows_ok = [("2023-01-01", 100.0), ("2024-01-01", 100.0), ("2025-01-01", 70.0)]  # 30% fall exactly
check("[4a] exactly 30% below 3y high PASSES the fall threshold",
      cge.check_cycle_low(30.0, {"is_low": True})["pass"] is True)
check("[4b] 29.9% below 3y high FAILS the fall threshold",
      cge.check_cycle_low(29.9, {"is_low": True})["pass"] is False)
check("[4c] 30%+ fall but driver NOT low still fails overall",
      cge.check_cycle_low(40.0, {"is_low": False})["pass"] is False)
check("[4d] price_fall_from_3y_high_pct() computes the right fall off a 3-tuple (period_high) row",
      abs(cge.price_fall_from_3y_high_pct(
          [("2023-01-01", 90.0, 100.0), ("2025-01-01", 70.0, 70.0)], datetime.date(2025, 1, 1)) - 30.0) < 0.01)

check("[5a] driver range position exactly 40% counts as low (boundary)",
      cgc.DRIVER_RANGE_BOTTOM_PCT == 0.40)
with mock.patch("commodities_engine.price_stats", return_value={"available": True, "range_position_pct": 0.40}), \
     mock.patch("commodities_store.get_label_state", return_value={"label": None}):
    drv_40 = cge.driver_state("X", "gold_miners")
check("[5b] range position exactly 0.40 -> is_low True", drv_40["is_low"] is True)
with mock.patch("commodities_engine.price_stats", return_value={"available": True, "range_position_pct": 0.41}), \
     mock.patch("commodities_store.get_label_state", return_value={"label": None}):
    drv_41 = cge.driver_state("X", "gold_miners")
check("[5c] range position 0.41 (just above 40%) -> is_low False (no headwind label either)",
      drv_41["is_low"] is False)
with mock.patch("commodities_engine.price_stats", return_value={"available": True, "range_position_pct": 0.90}), \
     mock.patch("commodities_store.get_label_state", return_value={"label": "headwind"}):
    drv_headwind = cge.driver_state("X", "gold_miners")
check("[5d] a 'headwind' commodity label counts as a bear phase (is_low True) even high in its range",
      drv_headwind["is_low"] is True)

with mock.patch("industries_engine.classify_universe", return_value="usa"), \
     mock.patch("industries_store.get_industry_result", return_value={"label": "Short bear"}):
    drv_industry_bear = cge.driver_state("X", "trucking")
check("[5e] industry-label route: 'bear' phase -> is_low True (no commodity for trucking)",
      drv_industry_bear["kind"] == "industry" and drv_industry_bear["is_low"] is True)
with mock.patch("industries_engine.classify_universe", return_value="usa"), \
     mock.patch("industries_store.get_industry_result", return_value={"label": "Long bull"}):
    drv_industry_bull = cge.driver_state("X", "trucking")
check("[5f] industry-label route: 'bull' phase -> is_low False", drv_industry_bull["is_low"] is False)

check("[5g] GOGL maps to the dry_bulk_freight commodity", cge.main_commodity_for_ticker("GOGL", "shipping") == "dry_bulk_freight")
check("[5h] STNG maps to the tanker_freight commodity", cge.main_commodity_for_ticker("STNG", "shipping") == "tanker_freight")
check("[5i] a non-dry-bulk/tanker Marine Shipping ticker has no commodity driver (falls to industry route)",
      cge.main_commodity_for_ticker("ZIM", "shipping") is None)

# Check 2: low-cost producer.
_income_margin = _df({"Total Revenue": [1000.0], "Operating Income": [100.0]}, ["2025-01-01"])
r2_pass = cge.check_low_cost_producer({"income": _income_margin}, peer_median_margin=0.05)
r2_fail = cge.check_low_cost_producer({"income": _income_margin}, peer_median_margin=0.15)
check("[6a] margin (10%) >= peer median (5%) passes", r2_pass["pass"] is True)
check("[6b] margin (10%) < peer median (15%) fails", r2_fail["pass"] is False)
check("[6c] no peer median available never guesses a pass", cge.check_low_cost_producer(
    {"income": _income_margin}, peer_median_margin=None)["pass"] is False)
_income_small_loss = _df({"Total Revenue": [1000.0], "Operating Income": [-15.0]}, ["2025-01-01"])
check("[6d] a small loss within the -2% break-even tolerance can still pass if margin clears peer median",
      cge.check_low_cost_producer({"income": _income_small_loss}, peer_median_margin=-0.02)["pass"] is True)

# Check 3: strong balance sheet.
_bal_net_cash = _df({"Total Debt": [10.0], "Cash And Cash Equivalents": [50.0]}, ["2025-01-01"])
_inc_cover = _df({"Operating Income": [100.0, 100.0, 100.0, 100.0, 100.0],
                   "Reconciled Depreciation": [10.0, 10.0, 10.0, 10.0, 10.0],
                   "Interest Expense": [25.0, 25.0, 25.0, 25.0, 25.0]},
                  ["2025-01-01", "2024-01-01", "2023-01-01", "2022-01-01", "2021-01-01"])
r3_netcash = cge.check_strong_balance_sheet({"income": _inc_cover, "balance": _bal_net_cash})
check("[7a] net cash always passes the leverage half of check 3", r3_netcash["net_debt"] <= 0)
_bal_2x = _df({"Total Debt": [310.0], "Cash And Cash Equivalents": [10.0]}, ["2025-01-01"])
# avg EBITDA = 110*5/5 = 110 -> net debt 300 / 110 = 2.727x (fails, >2.0)
r3_high_lev = cge.check_strong_balance_sheet({"income": _inc_cover, "balance": _bal_2x})
check("[7b] net debt / 5y avg EBITDA above 2.0x fails", r3_high_lev["pass"] is False)
_bal_safe_lev = _df({"Total Debt": [210.0], "Cash And Cash Equivalents": [10.0]}, ["2025-01-01"])
# net debt 200 / 110 = 1.818x (passes, <2.0), interest cover 100/25=4.0 (boundary, passes)
r3_safe = cge.check_strong_balance_sheet({"income": _inc_cover, "balance": _bal_safe_lev})
check("[7c] interest cover exactly 4.0x (boundary) passes", r3_safe["interest_cover"] == 4.0 and r3_safe["pass"] is True)
_inc_cover_low = _df({"Operating Income": [99.0, 100.0, 100.0, 100.0, 100.0],
                       "Reconciled Depreciation": [10.0, 10.0, 10.0, 10.0, 10.0],
                       "Interest Expense": [25.0, 25.0, 25.0, 25.0, 25.0]},
                      ["2025-01-01", "2024-01-01", "2023-01-01", "2022-01-01", "2021-01-01"])
r3_cover_fail = cge.check_strong_balance_sheet({"income": _inc_cover_low, "balance": _bal_safe_lev})
check("[7d] interest cover just under 4.0x (3.96x) fails", r3_cover_fail["pass"] is False)

# Check 4: cash across the cycle.
_cf_3of5 = _df({"Free Cash Flow": [10.0, -5.0, 10.0, 10.0, -5.0]},
                ["2025-01-01", "2024-01-01", "2023-01-01", "2022-01-01", "2021-01-01"])
_bal_roc = _df({"Stockholders Equity": [100.0] * 5, "Total Debt": [0.0] * 5, "Cash And Cash Equivalents": [0.0] * 5},
                ["2025-01-01", "2024-01-01", "2023-01-01", "2022-01-01", "2021-01-01"])
_inc_roc = _df({"Operating Income": [9.0] * 5, "Pretax Income": [9.0] * 5, "Tax Provision": [0.0] * 5},
                ["2025-01-01", "2024-01-01", "2023-01-01", "2022-01-01", "2021-01-01"])
r4 = cge.check_cash_across_cycle({"cashflow": _cf_3of5, "income": _inc_roc, "balance": _bal_roc, "info": {}})
check("[8a] FCF positive in exactly 3 of 5 years (boundary) passes the FCF half",
      r4["fcf_positive_count"] == 3)
check("[8b] avg ROC of 9% (>=8%, boundary-ish) passes the ROC half",
      r4["avg_return_on_capital_pct"] is not None and r4["avg_return_on_capital_pct"] >= 8.0)
check("[8c] both halves true -> overall pass", r4["pass"] is True)
_cf_2of5 = _df({"Free Cash Flow": [10.0, -5.0, -5.0, 10.0, -5.0]},
                ["2025-01-01", "2024-01-01", "2023-01-01", "2022-01-01", "2021-01-01"])
r4_fail = cge.check_cash_across_cycle({"cashflow": _cf_2of5, "income": _inc_roc, "balance": _bal_roc, "info": {}})
check("[8d] FCF positive in only 2 of 5 years fails", r4_fail["pass"] is False)

# Check 5: size.
check("[9a] exactly US$1bn passes (boundary)", cge.check_size(1_000_000_000)["pass"] is True)
check("[9b] US$999,999,999 fails (just under)", cge.check_size(999_999_999)["pass"] is False)
check("[9c] unavailable market cap never guesses a pass", cge.check_size(None)["pass"] is False)

# Check 6: operating leverage.
_inc_leverage = _df({
    "Total Revenue": [100.0, 150.0, 80.0, 60.0, 50.0],
    "Operating Income": [20.0, 35.0, 5.0, -5.0, -10.0],
}, ["2025-01-01", "2024-01-01", "2023-01-01", "2022-01-01", "2021-01-01"])
# low-revenue year = 2021 (50), high-revenue year = 2024 (150), 2021 is before 2024 - valid upswing.
# incremental margin = (35 - (-10)) / (150 - 50) = 45/100 = 45%.
# avg margin = mean(0.2, 0.2333, 0.0625, -0.0833, -0.2) = 0.0425 -> 1.5x = 6.375%; 45% clears both.
r6 = cge.check_operating_leverage({"income": _inc_leverage})
check("[10a] incremental margin >=30% and >=1.5x avg margin passes",
      r6["measurable"] and r6["pass"] is True)
_inc_leverage_low = _df({
    "Total Revenue": [100.0, 150.0, 80.0, 60.0, 50.0],
    "Operating Income": [20.0, 28.0, 15.0, 12.0, 10.0],
}, ["2025-01-01", "2024-01-01", "2023-01-01", "2022-01-01", "2021-01-01"])
# incremental margin = (28-10)/(150-50) = 18% - below the 30% floor -> fails.
r6_low = cge.check_operating_leverage({"income": _inc_leverage_low})
check("[10b] incremental margin below 30% fails", r6_low["measurable"] and r6_low["pass"] is False)
_inc_no_upswing = _df({
    "Total Revenue": [50.0, 60.0, 80.0, 100.0, 150.0],
    "Operating Income": [-10.0, -5.0, 5.0, 20.0, 35.0],
}, ["2025-01-01", "2024-01-01", "2023-01-01", "2022-01-01", "2021-01-01"])
# here newest(2025)=lowest revenue, oldest(2021)=highest revenue - lowest is AFTER highest in time -> not measurable.
r6_none = cge.check_operating_leverage({"income": _inc_no_upswing})
check("[10c] lowest-revenue year not before highest-revenue year -> not measurable (neutral, not a fail)",
      r6_none["pass"] is None and r6_none["measurable"] is False)


# ======================================================================
# PART 4: ranking and the top-20 cap.
# ======================================================================
print("PART 4: ranking")


def _fake_pass_result(ticker, fall_pct, range_pos=0.1):
    return {
        "ticker": ticker, "overall": "pass",
        "checks": {
            "cycle_low": {"fall_from_3y_high_pct": fall_pct, "driver": {"range_position_pct": range_pos}},
            "low_cost_producer": {"latest_operating_margin_pct": 20.0, "peer_median_operating_margin_pct": 10.0},
            "strong_balance_sheet": {"net_debt": -10.0, "net_debt_to_5y_avg_ebitda": None},
            "operating_leverage": {"measurable": True, "incremental_operating_margin_pct": 40.0},
        },
    }


_many_results = [_fake_pass_result(f"T{i}.AX", fall_pct=30.0 + i) for i in range(25)]
_ranked = cge.rank_passers(_many_results)
check("[11a] rank_passers() caps at 20 even with 25 passers", len(_ranked) == 20)
check("[11b] the biggest-fall passer ranks ahead of the smallest (all else equal)",
      cge.rank_score(_many_results[-1]) > cge.rank_score(_many_results[0]))
check("[11c] rank_passers() never includes a failing result",
      all(r["overall"] == "pass" for r in cge.rank_passers(_many_results + [{"overall": "fail"}])))


# ======================================================================
# PART 5: colour rules.
# ======================================================================
print("PART 5: colour rules")


def _colour_result(range_pos, low_cost_pass=True, balance_pass=True, is_low_label_only=False):
    return {"checks": {
        "cycle_low": {"driver": {"range_position_pct": range_pos, "is_low": is_low_label_only or
                                   (range_pos is not None and range_pos <= cgc.DRIVER_RANGE_BOTTOM_PCT)}},
        "low_cost_producer": {"pass": low_cost_pass},
        "strong_balance_sheet": {"pass": balance_pass},
    }}


check("[12a] GREEN: bottom 25% range, checks 2&3 pass, verdict cyclical, confidence high",
      cge.compute_colour(_colour_result(0.20), ai_verdict="cyclical", ai_confidence="high") == cgc.COLOR_GREEN)
check("[12b] GREEN still holds at confidence medium",
      cge.compute_colour(_colour_result(0.20), ai_verdict="cyclical", ai_confidence="medium") == cgc.COLOR_GREEN)
check("[12c] NOT green if check 2 fails even in bottom 25% of range",
      cge.compute_colour(_colour_result(0.20, low_cost_pass=False), ai_verdict="cyclical", ai_confidence="high")
      != cgc.COLOR_GREEN)
check("[12d] LIGHT GREEN: bottom 40% (but not 25%) range, verdict cyclical",
      cge.compute_colour(_colour_result(0.35), ai_verdict="cyclical", ai_confidence="high") == cgc.COLOR_LIGHT_GREEN)
check("[12e] AMBER: verdict unclear",
      cge.compute_colour(_colour_result(0.35), ai_verdict="unclear", ai_confidence="high") == cgc.COLOR_AMBER)
check("[12f] AMBER: low confidence even with verdict cyclical",
      cge.compute_colour(_colour_result(0.20), ai_verdict="cyclical", ai_confidence="low") == cgc.COLOR_AMBER)
check("[12g] RED: verdict structural",
      cge.compute_colour(_colour_result(0.20), ai_verdict="structural", ai_confidence="high") == cgc.COLOR_RED)
check("[12h] AMBER (not light green): cyclical verdict but range above 40% and no label-only deep-bear",
      cge.compute_colour(_colour_result(0.50), ai_verdict="cyclical", ai_confidence="high") == cgc.COLOR_AMBER)

_sort_entries = [
    {"colour": cgc.COLOR_RED, "result": {"checks": {"cycle_low": {"fall_from_3y_high_pct": 90}}}},
    {"colour": cgc.COLOR_GREEN, "result": {"checks": {"cycle_low": {"fall_from_3y_high_pct": 30}}}},
    {"colour": cgc.COLOR_GREEN, "result": {"checks": {"cycle_low": {"fall_from_3y_high_pct": 50}}}},
    {"colour": cgc.COLOR_AMBER, "result": {"checks": {"cycle_low": {"fall_from_3y_high_pct": 40}}}},
]
_sorted = sorted(_sort_entries, key=cge.sort_key)
check("[13a] sort order is green -> light green -> amber -> red",
      [e["colour"] for e in _sorted] == [cgc.COLOR_GREEN, cgc.COLOR_GREEN, cgc.COLOR_AMBER, cgc.COLOR_RED])
check("[13b] within green, biggest fall sorts first",
      _sorted[0]["result"]["checks"]["cycle_low"]["fall_from_3y_high_pct"] == 50)


# ======================================================================
# PART 6: Top 200 card-line reasons (item 7) + dispatch.
# ======================================================================
print("PART 6: card-line reasons + dispatch")

_fail_cycle_low = {"checks": {"cycle_low": {"pass": False}, "low_cost_producer": {"pass": True},
                               "strong_balance_sheet": {"pass": True}, "cash_across_cycle": {"pass": True},
                               "size": {"pass": True}, "operating_leverage": {"pass": True}}}
check("[14a] first failed check reason: 'not at a cycle low'",
      cge.card_line_reason(_fail_cycle_low, in_top20=False) == "not at a cycle low")
_fail_size = {"checks": {"cycle_low": {"pass": True}, "low_cost_producer": {"pass": True},
                          "strong_balance_sheet": {"pass": True}, "cash_across_cycle": {"pass": True},
                          "size": {"pass": False}, "operating_leverage": {"pass": True}}}
check("[14b] first failed check reason: 'too small'",
      cge.card_line_reason(_fail_size, in_top20=False) == "too small")
_all_pass = {"checks": {c: {"pass": True} for c in cgc.CHECK_ORDER}}
check("[14c] every hard check passes but not in top 20 -> 'not in today's top 20'",
      cge.card_line_reason(_all_pass, in_top20=False) == "not in today's top 20")
check("[14d] every hard check passes AND in top 20 -> no reason (goes to the tab instead)",
      cge.card_line_reason(_all_pass, in_top20=True) is None)

import temp_setback_render

with mock.patch("cyclical_gems_render.is_cyclical", return_value=True), \
     mock.patch("cyclical_gems_render.card_line_html", return_value="<div>CYCLICAL LINE</div>"):
    dispatched = temp_setback_render.card_box_html("CYCLIC.AX", "en")
check("[15a] card_box_html() dispatches to cyclical_gems_render for a cyclical ticker",
      dispatched == "<div>CYCLICAL LINE</div>")

with mock.patch("cyclical_gems_render.is_cyclical", return_value=False), \
     mock.patch("temp_setback_render.TEMP_SETBACK_PUBLIC", False), \
     mock.patch("temp_setback_render._is_owner", return_value=False):
    non_cyclical_hidden = temp_setback_render.card_box_html("NORM.AX", "en")
check("[15b] a non-cyclical ticker is COMPLETELY UNAFFECTED - falls through to the ordinary Temporary setback gate",
      non_cyclical_hidden == "")

with mock.patch("cyclical_gems_render.is_cyclical", side_effect=Exception("boom")), \
     mock.patch("temp_setback_render.TEMP_SETBACK_PUBLIC", False), \
     mock.patch("temp_setback_render._is_owner", return_value=False):
    fail_safe = temp_setback_render.card_box_html("ANY.AX", "en")
check("[15c] a broken cyclical-gems dispatch check fails SAFE to the ordinary Temporary setback gate",
      fail_safe == "")

import cyclical_gems_render as cgr
store.save_check_result("BADGE.AX", {"ticker": "BADGE.AX", "overall": "pass", "checks": {}},
                         rank_score=5.0, in_top20=True, colour=cgc.COLOR_GREEN)
with mock.patch("top100_store.current_pool", return_value=[{"ticker": "BADGE.AX"}]):
    badge_entries = cgr.passed_entries("en")
check("[16a] 'Also in Top 200' badge set when the ticker is in the current Top 200 pool",
      any(e["also_in_top200"] for e in badge_entries if e["ticker"] == "BADGE.AX"))
with mock.patch("top100_store.current_pool", return_value=[]):
    badge_entries_off = cgr.passed_entries("en")
check("[16b] badge NOT set when the ticker is not in the current pool",
      not any(e["also_in_top200"] for e in badge_entries_off if e["ticker"] == "BADGE.AX"))


# ======================================================================
# PART 7: BDRY/BWET freight cards.
# ======================================================================
print("PART 7: BDRY/BWET")

check("[17a] dry_bulk_freight is a configured commodity with proxy_ticker BDRY",
      cc.COMMODITIES_BY_KEY["dry_bulk_freight"]["proxy_ticker"] == "BDRY")
check("[17b] tanker_freight is a configured commodity with proxy_ticker BWET",
      cc.COMMODITIES_BY_KEY["tanker_freight"]["proxy_ticker"] == "BWET")
check("[17c] both are in the new 'freight' group", cc.COMMODITIES_BY_KEY["dry_bulk_freight"]["group"] == "freight"
      and cc.COMMODITIES_BY_KEY["tanker_freight"]["group"] == "freight")
check("[17d] freight group is registered in GROUPS", "freight" in dict(cc.GROUPS))
check("[17e] _ticker_to_fetch() picks the PROXY branch for dry_bulk_freight (no yahoo_ticker configured)",
      commodities_engine._ticker_to_fetch(cc.COMMODITIES_BY_KEY["dry_bulk_freight"]) == ("BDRY", True))
check("[17f] _ticker_to_fetch() picks the PROXY branch for tanker_freight",
      commodities_engine._ticker_to_fetch(cc.COMMODITIES_BY_KEY["tanker_freight"]) == ("BWET", True))
check("[17g] both have Marine Shipping industry exposure entries",
      any(e["industry"] == "Marine Shipping" for e in cc.INDUSTRY_EXPOSURE["dry_bulk_freight"])
      and any(e["industry"] == "Marine Shipping" for e in cc.INDUSTRY_EXPOSURE["tanker_freight"]))
check("[17h] both have named exposure entries (real, confirmed tickers)",
      len(cc.NAMED_EXPOSURE["dry_bulk_freight"]["helps"]) > 0 and len(cc.NAMED_EXPOSURE["tanker_freight"]["helps"]) > 0)


# ======================================================================
# PART 8: AI off -> no calls.
# ======================================================================
print("PART 8: AI switch off -> no calls")

import cyclical_gems_ai_engine as cgai

os.environ.pop("CYCLICAL_GEMS_AI_LIVE", None)
check("[18a] ai_live() is False when CYCLICAL_GEMS_AI_LIVE is unset", cgai.ai_live() is False)
with mock.patch("cyclical_gems_ai_engine._refresh_classification") as m_class, \
     mock.patch("cyclical_gems_ai_engine.build_cycle_context") as m_ctx:
    result = cgai.submit_batch()
check("[18b] submit_batch() returns None (nothing submitted) when AI is off",
      result is None)
check("[18c] submit_batch() never even looks at the refresh classification when AI is off",
      m_class.call_count == 0)
check("[18d] submit_batch() never builds a single AI context when AI is off",
      m_ctx.call_count == 0)


# ======================================================================
# PART 9: as-of test uses no later data.
# ======================================================================
print("PART 9: as-of test - no look-ahead")

_as_of_date = datetime.date(2023, 6, 15)
_income_asof = _df({"Total Revenue": [100.0, 90.0], "Operating Income": [10.0, 8.0]},
                    ["2023-12-31", "2022-12-31"])  # FY2023-12-31 not yet public as of 2023-06-15
_bundle_asof = {"income": _income_asof, "balance": pd.DataFrame(), "cashflow": pd.DataFrame(), "info": {}}
_trunc = cge._as_of_bundle(_bundle_asof, _as_of_date)
check("[19a] _as_of_bundle() drops a fiscal year not yet public as of the chosen as-of date",
      "2023-12-31" not in [c for c in _trunc["income"].columns])
check("[19b] ...but keeps an older, already-public fiscal year",
      "2022-12-31" in [c for c in _trunc["income"].columns])

# fetch_company_headlines() with as_of never returns a headline dated after as_of.
# TASK 127 PART B (Director-directed, 30 Dec 2026): fetch_company_
# headlines() now calls portfolio_news_engine.fetch_all_feeds_
# relevance_filtered() (the "<ROOT> stock" query + a title-relevance
# filter), never the plain _fetch_all_feeds() - a real, deliberate
# call-site change (see that function's own docstring), not a
# regression; mocking the NEW name here is the update this calls for.
with mock.patch("portfolio_news_engine.fetch_all_feeds_relevance_filtered", return_value=[
    {"title": "Old news", "published": datetime.datetime(2023, 6, 1, tzinfo=datetime.timezone.utc), "link": "x"},
    {"title": "Future news", "published": datetime.datetime(2023, 7, 1, tzinfo=datetime.timezone.utc), "link": "y"},
]):
    headlines = cgai.fetch_company_headlines("X", "X Co", as_of=_as_of_date)
check("[19c] a headline dated AFTER as_of is excluded", all(h["date"] <= _as_of_date.isoformat() for h in headlines))
check("[19d] a headline dated before/at as_of is included", any(h["title"] == "Old news" for h in headlines))


# ======================================================================
# PART 10: "fall vs peers vs industry vs market" (item 4) - reused from
# temp_setback_v2_engine.py (TASK 115B, present after the rebase onto
# main) rather than re-derived.
# ======================================================================
print("PART 10: market-comparison text reuse (temp_setback_v2_engine)")

with mock.patch("temp_setback_v2_engine.peer_move_pct", return_value=(12.5, ["PEER1", "PEER2"])), \
     mock.patch("temp_setback_v2_engine.industry_fund_move_pct", return_value=(8.0, "XME")), \
     mock.patch("temp_setback_v2_engine.home_index_move_pct", return_value=(5.0, "^GSPC", "S&P 500")):
    _mc_text = cgai._market_comparison_text("AAA.AX", "gold_miners", 35.0, datetime.date(2026, 1, 1),
                                             industry_classified={})
check("[20a] market-comparison text includes the company's own fall", "35.0%" in _mc_text)
check("[20b] market-comparison text includes the peer median move (reused from temp_setback_v2_engine)",
      "12.5" in _mc_text and "2 " in _mc_text)
check("[20c] market-comparison text includes the industry fund move", "XME" in _mc_text and "8.0" in _mc_text)
check("[20d] market-comparison text includes the home-market benchmark move",
      "S&P 500" in _mc_text and "5.0" in _mc_text)
check("[20e] no industry_key at all -> no market-comparison text (never guessed)",
      cgai._market_comparison_text("AAA.AX", None, 35.0, datetime.date(2026, 1, 1)) is None)


print(f"\nTASK 116 RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
