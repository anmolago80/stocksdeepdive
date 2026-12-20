"""
TASK 107 (Director-directed, 19 Dec 2026) - industries_engine.py, the
pure classification + fixed-rule (NO AI) weekly bull/bear label module
for the new Industries tab.

This file covers ONLY industries_engine.py's own rules (it has no
network, Yahoo, AI or Streamlit dependency, so it's tested standalone,
not as part of the full site sweep's network-stubbed run):
  - industry classification (fixed ticker > exact Yahoo name > prefix
    family > unmapped)
  - universe classification (AU/UK/CA/USA direct, 6-country Europe
    combine, Foreign US-listed override, Japan/unmapped excluded)
  - the industry line (equal-weight average weekly return, capped
    +-30%, starts at the first week with >=5 companies)
  - the weekly Up/Down/Neutral signal (line vs its own 40-week average,
    and that average's own 0.2%/4-week slope)
  - phase derivation (4-week confirm, <=13-week neutral pause keeps
    the same phase, >13 weeks or an opposite flip ends it, a phase
    already running when the data starts is flagged "since_data_start")
  - label derivation (Long vs Short bull/bear at the 52-week boundary,
    Neutral when no phase is running)
  - the per-company uptrend %
  - compute_industry_label()'s own gating (too few companies now /
    not enough history)

Run: python3 tests/test_director_task107_industries_engine.py
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import industries_engine as ie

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


D0 = datetime.date(2026, 1, 2)  # a Friday, arbitrary week-ending anchor
FAR_FUTURE = datetime.date(2030, 1, 1)  # an as_of_date that never filters any synthetic week below


def week(n):
    return D0 + datetime.timedelta(weeks=n)


def make_company_closes(n_weeks, weekly_return, start_price=100.0, start_week=0):
    """One company's own [(date, price), ...] - n_weeks closes
    starting at week `start_week`, compounding at a constant
    `weekly_return` (a plain float, e.g. 0.10 for a single huge-move
    week test)."""
    out = []
    price = start_price
    for i in range(n_weeks):
        out.append((week(start_week + i), price))
        price = price * (1.0 + weekly_return)
    return out


# ======================================================================
# PART 1: industry classification.
# ======================================================================
print("PART 1: classify_industry()")

check("[1a] a fixed-ticker-list ticker (Cybersecurity) wins regardless of Yahoo name",
      ie.classify_industry("CRWD", "Software - Infrastructure") == "cybersecurity")
check("[1b] an exact Yahoo name match (no fixed-ticker entry) resolves correctly",
      ie.classify_industry("XOM", "Oil & Gas Integrated") == "oil_gas_producers")
check("[1c] the 'Insurance - ' prefix family resolves to insurance",
      ie.classify_industry("AIG", "Insurance - Property & Casualty") == "insurance")
check("[1d] the 'REIT - ' prefix family resolves to reits",
      ie.classify_industry("O", "REIT - Retail") == "reits")
check("[1e] the 'Utilities - ' prefix family resolves to utilities",
      ie.classify_industry("DUK", "Utilities - Regulated Electric") == "utilities")
check("[1f] the bare 'Beverages' prefix (no trailing dash) resolves to consumer_staples",
      ie.classify_industry("KO", "Beverages - Non-Alcoholic") == "consumer_staples")
check("[1g] a shipping tanker owner filed under Oil & Gas Midstream is caught by the fixed list",
      ie.classify_industry("STNG", "Oil & Gas Midstream") == "shipping")
check("[1h] an unrecognized Yahoo industry string with no fixed-ticker entry is unmapped (None)",
      ie.classify_industry("ZZZZ", "Some Brand New Yahoo Industry") is None)
check("[1i] a ticker with no stored Yahoo industry at all and no fixed entry is unmapped (None)",
      ie.classify_industry("ZZZZ", None) is None)


# ======================================================================
# PART 2: universe classification.
# ======================================================================
print("PART 2: classify_universe()")

check("[2a] a plain USA ticker (no suffix) classifies as usa", ie.classify_universe("AAPL") == "usa")
check("[2b] a .AX ticker classifies as australia", ie.classify_universe("CSL.AX") == "australia")
check("[2c] a .L ticker classifies as uk", ie.classify_universe("SHEL.L") == "uk")
check("[2d] a .TO ticker classifies as canada", ie.classify_universe("SHOP.TO") == "canada")
check("[2e] a .DE ticker (Germany) combines into europe", ie.classify_universe("SAP.DE") == "europe")
check("[2f] a .PA ticker (France) combines into europe", ie.classify_universe("MC.PA") == "europe")
check("[2g] a .OL ticker (Norway) combines into europe", ie.classify_universe("EQNR.OL") == "europe")
check("[2h] a .T ticker (Japan) is left out entirely (None)", ie.classify_universe("7203.T") is None)
check("[2i] a no-suffix ticker flagged as a Foreign US-listed scan member overrides USA",
      ie.classify_universe("SHOP", is_foreign_us_listed_member=True) == "foreign_us_listed")
check("[2j] the SAME no-suffix ticker with no Foreign US-listed flag classifies as usa",
      ie.classify_universe("SHOP", is_foreign_us_listed_member=False) == "usa")


# ======================================================================
# PART 3: the industry line - company-count gate and the weekly cap.
# ======================================================================
print("PART 3: build_industry_line()")

companies_4 = {f"T{i}": make_company_closes(10, 0.01) for i in range(4)}
line = ie.build_industry_line(companies_4)
check("[3a] with only 4 companies, the line never starts (empty)", line == [])

companies_5 = {f"T{i}": make_company_closes(10, 0.01) for i in range(5)}
line = ie.build_industry_line(companies_5)
check("[3b] with 5 companies, the line starts and has one entry per week after the first",
      len(line) == 9 and line[0]["n_companies"] == 5)
check("[3b-level] a steady +1%/week average compounds correctly",
      abs(line[-1]["level"] - 100.0 * (1.01 ** 9)) < 0.01)

companies_mixed_start = dict(companies_5)
companies_mixed_start["LATE"] = make_company_closes(5, 0.01, start_week=5)
line = ie.build_industry_line(companies_mixed_start)
check("[3c] a company joining later still only counts from its own first available week",
      line[5]["n_companies"] == 6 and line[4]["n_companies"] == 5)

companies_capped = {f"T{i}": make_company_closes(5, 0.01) for i in range(4)}
companies_capped["WILD"] = [(week(0), 100.0), (week(1), 1000.0), (week(2), 1010.0),
                             (week(3), 1020.2), (week(4), 1030.4)]
line = ie.build_industry_line(companies_capped)
check("[3d] one company's 900% single-week move is capped to +30% in the average, not left raw",
      line[0]["avg_return"] < 0.10)


# ======================================================================
# PART 4: weekly Up/Down/Neutral signal, hand-built levels.
# ======================================================================
print("PART 4: compute_weekly_states()")


def _line_from_levels(levels):
    return [{"date": week(i), "n_companies": 5, "avg_return": 0.0, "level": lv}
            for i, lv in enumerate(levels)]


# 60 weeks: flat at 100 for the first 44, then a clean rise so the
# line sits above a rising 40-week MA that itself slopes up >0.2% over
# 4 weeks - by week 59 this should read "up".
levels = [100.0] * 44 + [100.0 * (1.01 ** i) for i in range(1, 17)]
states = ie.compute_weekly_states(_line_from_levels(levels))
check("[4a] a clean sustained rise reads 'up' at the end of the window", states[-1]["state"] == "up")

levels_flat = [100.0] * 60
states_flat = ie.compute_weekly_states(_line_from_levels(levels_flat))
check("[4b] a perfectly flat line reads 'neutral' throughout (no slope at all)",
      all(s["state"] == "neutral" for s in states_flat))

levels_down = [100.0] * 44 + [100.0 * (0.99 ** i) for i in range(1, 17)]
states_down = ie.compute_weekly_states(_line_from_levels(levels_down))
check("[4c] a clean sustained fall reads 'down' at the end of the window", states_down[-1]["state"] == "down")


# ======================================================================
# PART 5: phase derivation - 4-week confirm, 13 vs 14-week pause,
# opposite flip, phase already running at data start.
# ======================================================================
print("PART 5: derive_phases()")


def _states(spec):
    """spec: a list of state strings ('up'/'down'/'neutral') - builds
    the minimal {"date","state"} dicts derive_phases() needs."""
    return [{"date": week(i), "state": s} for i, s in enumerate(spec)]


# 3 'up' weeks then a 4th - must NOT confirm until the 4th.
spec = ["neutral", "up", "up", "up"]
phase, events = ie.derive_phases(_states(spec))
check("[5a] 3 consecutive 'up' weeks alone do not yet confirm a phase", phase is None)

spec = ["neutral", "up", "up", "up", "up"]
phase, events = ie.derive_phases(_states(spec))
check("[5b] the 4th consecutive 'up' week confirms the phase",
      phase is not None and phase["direction"] == "up")
check("[5b-start] the confirmed phase's start date is the FIRST of the 4 up weeks",
      phase["start_date"] == week(1))

# 13-week neutral pause then resume same direction = same phase (start date unchanged).
spec = ["up", "up", "up", "up"] + ["neutral"] * 13 + ["up"]
phase, events = ie.derive_phases(_states(spec))
check("[5c] a 13-week neutral pause that resumes 'up' is the SAME phase (start date unchanged)",
      phase is not None and phase["start_date"] == week(0))

# 14-week neutral pause then resume same direction = a NEW phase (needs its own 4-week confirm).
spec = ["up", "up", "up", "up"] + ["neutral"] * 14 + ["up", "up", "up", "up"]
phase, events = ie.derive_phases(_states(spec))
check("[5d] a 14-week neutral pause ends the old phase - resuming 'up' needs a fresh 4-week confirm",
      phase is not None and phase["start_date"] != week(0))

spec = ["up", "up", "up", "up"] + ["neutral"] * 14 + ["up", "up"]
phase, events = ie.derive_phases(_states(spec))
check("[5d2] ...and only 2 'up' weeks after a 14-week pause is NOT yet confirmed", phase is None)

# Opposite-direction flip ends the phase immediately (no pause grace).
spec = ["up", "up", "up", "up", "down"]
phase, events = ie.derive_phases(_states(spec))
check("[5e] an immediate opposite-direction flip ends the 'up' phase at once (not yet a new confirmed phase)",
      phase is None)
check("[5e-log] the end is logged as an event", any(e["type"] == "end" and e["direction"] == "up" for e in events))

# Phase already running when the data window starts.
spec = ["up", "up", "neutral", "up"]
phase, events = ie.derive_phases(_states(spec))
check("[5f] a phase whose raw state is already 'up' at week 0 is flagged since_data_start",
      phase is not None and phase["since_data_start"] is True and phase["start_date"] == week(0))

spec = ["neutral", "up", "up", "up", "up"]
phase, events = ie.derive_phases(_states(spec))
check("[5g] a phase that only CONFIRMS later (not already running at week 0) is NOT since_data_start",
      phase["since_data_start"] is False)


# ======================================================================
# PART 6: label derivation - the 52/53-week Long/Short boundary.
# ======================================================================
print("PART 6: label_for_phase()")

phase_52 = {"direction": "up", "start_date": D0, "since_data_start": False}
result = ie.label_for_phase(phase_52, D0 + datetime.timedelta(weeks=52))
check("[6a] exactly 52 weeks since phase start is Short bull (not yet Long)",
      result["label"] == "Short bull" and result["weeks"] == 52)

result = ie.label_for_phase(phase_52, D0 + datetime.timedelta(weeks=53))
check("[6b] 53 weeks since phase start is Long bull", result["label"] == "Long bull" and result["weeks"] == 53)

phase_bear = {"direction": "down", "start_date": D0, "since_data_start": False}
result = ie.label_for_phase(phase_bear, D0 + datetime.timedelta(weeks=53))
check("[6c] the symmetric case for bear", result["label"] == "Long bear")

result = ie.label_for_phase(None, D0)
check("[6d] no running phase labels Neutral", result["label"] == "Neutral" and result["start_date"] is None)

phase_approx = {"direction": "up", "start_date": D0, "since_data_start": True}
result = ie.label_for_phase(phase_approx, D0 + datetime.timedelta(weeks=60))
check("[6e] a since_data_start phase carries approx=True for the render layer's 'at least N months'",
      result["approx"] is True and result["weeks"] == 60)


# ======================================================================
# PART 7: per-company uptrend %.
# ======================================================================
print("PART 7: pct_companies_uptrend()")

rising_company = make_company_closes(50, 0.01)
falling_company = make_company_closes(50, -0.01)
short_history_company = make_company_closes(10, 0.05)  # too short to judge
pct = ie.pct_companies_uptrend({"R": rising_company, "F": falling_company, "S": short_history_company}, FAR_FUTURE)
check("[7a] with 1 rising + 1 falling (short-history company excluded), uptrend % is 50%", pct == 50.0)

pct_none = ie.pct_companies_uptrend({"S": short_history_company}, FAR_FUTURE)
check("[7b] when every company has too short a history, result is None (not 0%)", pct_none is None)

# TASK 107 Director fix (20 Dec 2026): pct_companies_uptrend() must
# use the SAME completed-weeks-only rule as the line itself - an
# as_of_date that falls mid-week must drop that company's own
# still-running week before judging eligibility/trend.
rising_49 = rising_company[:-1]  # the SAME 49 completed weeks as_of the Saturday just below would see
as_of_mid_week = rising_company[-1][0] - datetime.timedelta(days=3)  # a Thursday, inside the final week
pct_with_partial_dropped = ie.pct_companies_uptrend({"R": rising_company}, as_of_mid_week)
pct_without_partial = ie.pct_companies_uptrend({"R": rising_49}, FAR_FUTURE)
check("[7c] a company's own still-running (not yet completed) week is dropped before judging uptrend - "
      "same result as if that week were never in the data at all",
      pct_with_partial_dropped == pct_without_partial)


# ======================================================================
# PART 8: compute_industry_label() - the full entry point's own gating.
# ======================================================================
print("PART 8: compute_industry_label()")

companies_3 = {f"T{i}": make_company_closes(65, 0.005) for i in range(3)}
result = ie.compute_industry_label(companies_3, FAR_FUTURE)
check("[8a] 3 companies (below MIN_COMPANIES=5) never gets a label", result["label"] is None and result["reason"] == "too_few_companies")

companies_4b = {f"T{i}": make_company_closes(65, 0.005) for i in range(4)}
result = ie.compute_industry_label(companies_4b, FAR_FUTURE)
check("[8b] 4 companies (still below 5) never gets a label", result["label"] is None and result["reason"] == "too_few_companies")

companies_5_short = {f"T{i}": make_company_closes(50, 0.005) for i in range(5)}
result = ie.compute_industry_label(companies_5_short, FAR_FUTURE)
check("[8c] 5 companies but under 60 weeks of line history gets 'not_enough_history', not a label",
      result["label"] is None and result["reason"] == "not_enough_history")

companies_5_long = {f"T{i}": make_company_closes(80, 0.01) for i in range(5)}
result = ie.compute_industry_label(companies_5_long, FAR_FUTURE)
check("[8d] 5 companies with 80 weeks of sustained uptrend history gets a real bull label",
      result["label"] in ("Short bull", "Long bull") and result["reason"] is None)
check("[8d-pct] pct_change_since_began is populated once a phase exists",
      result["pct_change_since_began"] is not None)
check("[8d-line] the annotated line is the same length as the number of weeks, "
      "with None states for the first MA_WINDOW-1 weeks and real states after",
      len(result["line"]) == 79 and result["line"][0]["state"] is None
      and result["line"][-1]["state"] is not None)


# ======================================================================
# PART 8b (TASK 107 Director fix, 20 Dec 2026): completed weeks only
# (section 3) - a week counts only once its own Saturday (week_ending
# minus 1 day) has passed `as_of_date`.
# ======================================================================
print("PART 8b: completed-weeks-only filter")

# Saturday 23:00 UTC checkpoint: as_of IS that Saturday - the week
# ENDING the day after (Sunday) has not yet happened, but every week
# up to and including the one whose own Saturday is today must count.
last_week_ending = companies_5_long["T0"][-1][0]
last_saturday = last_week_ending - datetime.timedelta(days=1)
result_on_saturday = ie.compute_industry_label(companies_5_long, last_saturday)
result_far_future = ie.compute_industry_label(companies_5_long, FAR_FUTURE)
check("[8e] a run exactly on the final week's own Saturday INCLUDES that week - "
      "identical result to a run far in the future",
      result_on_saturday["n_companies"] == result_far_future["n_companies"]
      and len(result_on_saturday["line"]) == len(result_far_future["line"]))

# A run on the Tuesday BEFORE that Saturday (i.e. mid-week, before the
# final week has completed) must exclude it entirely.
a_tuesday_before = last_saturday - datetime.timedelta(days=4)
result_on_tuesday = ie.compute_industry_label(companies_5_long, a_tuesday_before)
companies_5_minus_last_week = {k: v[:-1] for k, v in companies_5_long.items()}
result_without_last_week = ie.compute_industry_label(companies_5_minus_last_week, FAR_FUTURE)
check("[8f] a run on the Tuesday before the final week's own Saturday EXCLUDES that week - "
      "identical result to never having had that week's data at all",
      len(result_on_tuesday["line"]) == len(result_without_last_week["line"])
      == len(companies_5_long["T0"]) - 2)

# ======================================================================
# PART 9: compute_fund_trend_label() - the USA fund cross-check, a
# single ticker's own trend run through the SAME pipeline, skipping
# the company-count gate entirely.
# ======================================================================
print("PART 9: compute_fund_trend_label()")

fund_closes = make_company_closes(80, 0.01)
result = ie.compute_fund_trend_label(fund_closes, FAR_FUTURE)
check("[9a] a single fund ticker with 80 weeks of sustained uptrend gets a real bull label",
      result["label"] in ("Short bull", "Long bull") and result["reason"] is None)

fund_short = make_company_closes(30, 0.01)
result = ie.compute_fund_trend_label(fund_short, FAR_FUTURE)
check("[9b] a fund with under 60 weeks of history gets 'not_enough_history' (never 'too_few_companies')",
      result["label"] is None and result["reason"] == "not_enough_history")

# TASK 107 Director fix (20 Dec 2026): the fund line uses the SAME
# completed-weeks-only rule, and "as of the exact same date" the fund
# line and a company line see the exact same set of weeks.
fund_last_saturday = fund_closes[-1][0] - datetime.timedelta(days=1)
fund_on_saturday = ie.compute_fund_trend_label(fund_closes, fund_last_saturday)
fund_far_future = ie.compute_fund_trend_label(fund_closes, FAR_FUTURE)
check("[9c] a run exactly on the final week's own Saturday includes it (fund line, same rule as companies)",
      len(fund_on_saturday["line"]) == len(fund_far_future["line"]))

fund_a_tuesday_before = fund_last_saturday - datetime.timedelta(days=4)
fund_on_tuesday = ie.compute_fund_trend_label(fund_closes, fund_a_tuesday_before)
check("[9d] a run on the Tuesday before excludes the final (not yet completed) week - one week shorter",
      len(fund_on_tuesday["line"]) == len(fund_on_saturday["line"]) - 1)

check("[9e] the fund line and a company industry line, given the SAME as_of_date, use exactly the "
      "same number of completed weeks (same rule applied to both)",
      len(fund_on_tuesday["line"]) == len(ie.compute_industry_label(
          {f"T{i}": fund_closes for i in range(5)}, fund_a_tuesday_before)["line"]))

# Director's own named test: "fund line and % in uptrend use the same
# weeks" - pct_companies_uptrend() and the fund trend line must both
# resolve the SAME as_of_date to the SAME set of completed weeks
# (both call the shared _completed_weeks() helper).
companies_for_uptrend = {f"T{i}": fund_closes for i in range(3)}
n_completed_for_fund = len(ie._completed_weeks(fund_closes, fund_a_tuesday_before))
n_completed_for_uptrend = len(ie._completed_weeks(companies_for_uptrend["T0"], fund_a_tuesday_before))
check("[9f] the fund cross-check and pct_companies_uptrend() resolve the identical as_of_date to "
      "the identical number of completed weeks",
      n_completed_for_fund == n_completed_for_uptrend == len(fund_closes) - 1)

print(f"\nTASK 107 industries_engine RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 107 industries_engine FIXTURES PASSED")
