"""
TASK 90b (Director-directed, owner-approved, 3 Dec 2026) - Rising Stars
Gate 3b "capex scaling", plus two scoring-formula fixes raised alongside
it (same branch, same report).

GATE 3b (new): gate 3 (gate_owner_earnings_before_growth) is kept exactly
as built. gate_capex_scaling(data) is a SEPARATE, additional gate run
right after gate 3 (gate order 1, 2, 3, 3b, 4, 5, 6) so a capex-heavy
grower whose OCF never turns positive (and so never reaches gate 3's own
"owner earnings before growth > 0"/"improving 2 of 3 years" branches) is
still assessed on whether its capex is scaling sensibly against revenue.
PASSES if EITHER (a) capex intensity (|capex|/revenue) is lower now than
2 years ago, OR (b) revenue growth over 2 years is at least
capex_growth_multiple (2.0) x capex growth over the same 2 years (both
abs(capex) - Yahoo's own capex figure is a cash OUTFLOW, negative).
Also passes outright when capex intensity is below capex_asset_light_
threshold (1%) in BOTH years (nothing to scale). Missing/unusable data
fails with reason "no_data", same rule as every other gate.

ADDITION A (bug fix): rising_stars_score()'s own _capital_efficiency()
computed spend_2y = rd + capex - da using Yahoo's signed (negative)
capex, SUBTRACTING it instead of adding it - a capex-heavy grower often
got spend_2y <= 0 -> None -> the WORST percentile for that input, exactly
backwards from the metric's own intent. Fixed to spend_2y = rd +
abs(capex) - da.

ADDITION B (spec gap): the gross-margin score input must be level AND
trend, not level alone: 0.5 x percentile(gross margin now) + 0.5 x
percentile(gross margin now - 2 years ago). When the 2-years-ago margin
is missing, the level percentile alone is used (no penalty for missing
trend - unlike capital efficiency's own "missing = worst" treatment).

No other change to weights or gates.

Covers:
  PART 1: gate_capex_scaling() - pass via (a) intensity fell; pass via
          (b) intensity rose but revenue growth >= 2x capex growth; fail
          when intensity rose AND revenue growth < 2x capex growth;
          asset-light pass; negative-capex sign handling; missing data
          (no capex_annual / no total_revenue_annual / zero revenue /
          zero historical capex) -> "no_data"; fiscal-year alignment
          when the revenue and capex annual arrays differ in length.
  PART 2: gate order / funnel wiring - GATE_FUNCTIONS has capex_scaling
          at position 3 (right after owner_earnings_before_growth, right
          before operating_margin_improvement); RISING_STARS_GATES
          carries the 2 new constants; top100_render._RISING_STARS_
          GATE_LABEL_KEYS maps it; the EN/ES i18n labels exist.
  PART 3 (Addition A): capital efficiency sign fix - a negative-capex
          fixture that the OLD (buggy) formula would score as spend <= 0
          (None, worst percentile) now gets a real, positive value.
  PART 4 (Addition B): gross margin level+trend blend changes the score
          relative to level alone when trend disagrees with level; a
          ticker missing its 2-years-ago margin falls back to the level
          percentile alone (no trend penalty).

Full suite, 0 failures required alongside this file, and both TASK 90
test files (test_director_task90_rising_stars.py,
test_director_task90_rising_stars_scheduler.py) must still pass
unmodified.

Run: python3 tests/test_director_task90b_capex_scaling.py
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


import i18n
import rising_stars_engine as rse
import top100_render as tr

g = rse.RISING_STARS_GATES

# ======================================================================
# PART 1: gate_capex_scaling()
# ======================================================================
print("PART 1: gate_capex_scaling()")

# 1a: pass via (a) - capex intensity fell (0.08 now < 0.0875 2y ago).
r = rse.gate_capex_scaling({
    "capex_annual": [-80, -60, -70, -90],
    "total_revenue_annual": [1000, 900, 800, 700],
})
check("1a: passes via (a) when intensity fell", r["passed"] is True and r["reason"] == "ok")
check("1a: value carries both intensities", abs(r["value"]["capex_intensity_now"] - 0.08) < 1e-9
      and abs(r["value"]["capex_intensity_past"] - 0.0875) < 1e-9)

# 1b: pass via (b) - intensity rose (capex shrank less than revenue
# shrank, so intensity still rose: 0.08 now > 0.0714 2y ago) but revenue
# decline is not worse than 2x the capex decline.
r = rse.gate_capex_scaling({
    "capex_annual": [-40, None, -50],
    "total_revenue_annual": [500, None, 700],
})
check("1b: intensity did rise (precondition for this case)",
      (40 / 500) > (50 / 700))
check("1b: passes via (b) when revenue decline <= 2x capex decline",
      r["passed"] is True and r["reason"] == "ok")
check("1b: value carries the 2y growth figures",
      abs(r["value"]["revenue_growth_2y"] - (500 / 700 - 1)) < 1e-9
      and abs(r["value"]["capex_growth_2y"] - (40 / 50 - 1)) < 1e-9)

# 1c: fail - intensity rose AND revenue growth < 2x capex growth.
r = rse.gate_capex_scaling({
    "capex_annual": [-110, None, -50],
    "total_revenue_annual": [2000, None, 1000],
})
check("1c: intensity rose (precondition)", (110 / 2000) > (50 / 1000))
check("1c: fails below_threshold when revenue growth < 2x capex growth",
      r["passed"] is False and r["reason"] == "below_threshold")

# 1d: asset-light pass - both years' intensity under the 1% threshold.
r = rse.gate_capex_scaling({
    "capex_annual": [-5, None, -3],
    "total_revenue_annual": [2000, None, 1500],
})
check("1d: asset-light passes outright", r["passed"] is True and r["value"].get("asset_light") is True)

# 1e: negative-capex sign handling - intensities must come out positive
# even though every capex figure in the fixture is negative.
r = rse.gate_capex_scaling({
    "capex_annual": [-80, None, -70],
    "total_revenue_annual": [1000, None, 800],
})
check("1e: capex_intensity_now is positive despite negative capex input",
      r["value"]["capex_intensity_now"] > 0)
check("1e: capex_intensity_past is positive despite negative capex input",
      r["value"]["capex_intensity_past"] > 0)

# 1f: missing data -> no_data.
check("1f: missing capex_annual -> no_data",
      rse.gate_capex_scaling({"total_revenue_annual": [1000, 900, 800]})
      == {"passed": False, "reason": "no_data", "value": None})
check("1f: missing total_revenue_annual -> no_data",
      rse.gate_capex_scaling({"capex_annual": [-80, -60, -70]})
      == {"passed": False, "reason": "no_data", "value": None})
r = rse.gate_capex_scaling({"capex_annual": [-80, None, -70], "total_revenue_annual": [0, None, 800]})
check("1f: zero current revenue -> no_data", r == {"passed": False, "reason": "no_data", "value": None})
r = rse.gate_capex_scaling({"capex_annual": [-80, None, 0], "total_revenue_annual": [2000, None, 800]})
check("1f: zero historical capex (not asset-light) -> no_data (avoids division by zero)",
      r["passed"] is False and r["reason"] == "no_data")

# 1g: fiscal-year alignment when revenue and capex years differ in
# length - the shorter array bounds the historical index (same
# min(len(...), ...) convention every other 2-years-back gate uses),
# not the longer array's own index 3.
r = rse.gate_capex_scaling({
    "capex_annual": [-80, -60, -70],              # 3 years
    "total_revenue_annual": [1000, 900, 800, 700],  # 4 years
})
check("1g: alignment uses min(len) - passes via (a) exactly as the matched-length case",
      r["passed"] is True and abs(r["value"]["capex_intensity_past"] - 0.0875) < 1e-9)
r2 = rse.gate_capex_scaling({
    "capex_annual": [-80, -60, -70, -90],          # 4 years
    "total_revenue_annual": [1000, 900, 800],       # 3 years
})
check("1g: alignment is symmetric when capex is the longer array",
      r2["passed"] is True and abs(r2["value"]["capex_intensity_past"] - 0.0875) < 1e-9)

# ======================================================================
# PART 2: gate order / funnel wiring
# ======================================================================
print("PART 2: gate order / funnel wiring")

gate_names = [name for name, _ in rse.GATE_FUNCTIONS]
check("gate order is 1,2,3,3b,4,5,6",
      gate_names == ["revenue_growth", "gross_margin", "owner_earnings_before_growth",
                      "capex_scaling", "operating_margin_improvement", "cash_runway", "dilution"])
check("RISING_STARS_GATES has capex_growth_multiple=2.0", g["capex_growth_multiple"] == 2.0)
check("RISING_STARS_GATES has capex_asset_light_threshold=0.01", g["capex_asset_light_threshold"] == 0.01)
check("score weights still sum to 1.0 (unchanged)",
      abs(sum(g[k] for k in g if k.startswith("score_weight_")) - 1.0) < 1e-9)
check("top100_render._RISING_STARS_GATE_LABEL_KEYS maps capex_scaling",
      tr._RISING_STARS_GATE_LABEL_KEYS.get("capex_scaling") == "rising_stars_gate_capex_scaling")
check("EN label is 'Capex scaling'",
      i18n.t("top100.rising_stars_gate_capex_scaling", "en") == "Capex scaling")
check("ES label is 'Escalado del capex'",
      i18n.t("top100.rising_stars_gate_capex_scaling", "es") == "Escalado del capex")

# evaluate_gates() runs every gate without short-circuiting, so a
# ticker's gate dict must include the new "capex_scaling" key.
result = rse.evaluate_gates({})
check("evaluate_gates() includes capex_scaling in its gates dict", "capex_scaling" in result["gates"])
check("evaluate_gates() includes capex_scaling among failed_gates when data is empty",
      "capex_scaling" in result["failed_gates"])

# ======================================================================
# PART 3 (Addition A): capital efficiency sign fix
# ======================================================================
print("PART 3: capital efficiency sign fix")

survivor_data = {
    "CAPX": {
        "total_revenue_annual": [1000, 900, 700],
        "ocf_annual": [10, 10, 10],
        "research_and_development_annual": [100, 100, 100],
        "capex_annual": [-500, -600, -700],
        "da_annual": [30, 30, 30],
    }
}
out = rse.rising_stars_score(survivor_data)
cap_eff = out["CAPX"]["inputs"]["capital_efficiency"]
# OLD (buggy) formula for documentation/contrast: rd + capex - da (signed)
# -> (100-500-30)+(100-600-30) = -960 <= 0 -> None (the bug).
_old_buggy_spend = (100 + (-500) - 30) + (100 + (-600) - 30)
check("sanity: the OLD signed-capex formula would have been <= 0 (the bug)", _old_buggy_spend <= 0)
check("capital_efficiency is no longer None for a capex-heavy grower", cap_eff is not None)
# NEW fixed formula: rd + abs(capex) - da -> (100+500-30)+(100+600-30) = 1240;
# revenue_added = 1000-700 = 300 -> 300/1240.
check("capital_efficiency matches the fixed abs(capex) formula",
      cap_eff is not None and abs(cap_eff - (300 / 1240)) < 1e-9)

# ======================================================================
# PART 4 (Addition B): gross margin level+trend blend
# ======================================================================
print("PART 4: gross margin level+trend blend")

# Two survivors whose LEVEL and TREND disagree in direction, with every
# other scored input identical/missing (so the 4 other weighted
# components tie identically for both, isolating the gross-margin
# component's effect on the final score).
survivor_data_2 = {
    "AAAA": {
        "gross_margins": 0.30,                       # lower level
        "total_revenue_annual": [1000, 900, 800],
        "gross_profit_annual": [300, 250, 80],        # idx2: 80/800 = 0.10 -> trend = +0.20
    },
    "BBBB": {
        "gross_margins": 0.50,                       # higher level
        "total_revenue_annual": [700, 650, 600],
        "gross_profit_annual": [350, 320, 360],       # idx2: 360/600 = 0.60 -> trend = -0.10
    },
}
out2 = rse.rising_stars_score(survivor_data_2)
check("AAAA's trend is detected as +0.20",
      abs(out2["AAAA"]["inputs"]["gross_margin_trend"] - 0.20) < 1e-9)
check("BBBB's trend is detected as -0.10",
      abs(out2["BBBB"]["inputs"]["gross_margin_trend"] - (-0.10)) < 1e-9)
# Level alone would rank AAAA (0.30) worst and BBBB (0.50) best (0 vs
# 100), giving very different scores; the blended trend (AAAA's trend
# is the best of the two, BBBB's the worst) pulls them to an EXACT tie -
# proof the trend component is actually influencing the score, not a
# no-op alongside the level.
check("level-only would have scored AAAA and BBBB differently (sanity)",
      out2["AAAA"]["inputs"]["gross_margin"] != out2["BBBB"]["inputs"]["gross_margin"])
check("blended level+trend score ties AAAA and BBBB exactly",
      abs(out2["AAAA"]["score"] - out2["BBBB"]["score"]) < 1e-9)
check("blended score matches the hand-computed 90.0 (80 base + 0.20*50)",
      abs(out2["AAAA"]["score"] - 90.0) < 1e-6 and abs(out2["BBBB"]["score"] - 90.0) < 1e-6)

# A ticker missing its 2-years-ago margin falls back to the level
# percentile alone - no trend penalty, unlike capital efficiency's own
# "missing = worst" treatment. CCCC has no gross_profit_annual/total_
# revenue_annual (so no trend); DDDD has a full trend.
survivor_data_3 = {
    "CCCC": {"gross_margins": 0.40},
    "DDDD": {
        "gross_margins": 0.20,
        "total_revenue_annual": [1000, 900, 800],
        "gross_profit_annual": [200, 200, 400],   # idx2: 400/800 = 0.50 -> trend = 0.20-0.50 = -0.30
    },
}
out3 = rse.rising_stars_score(survivor_data_3)
check("CCCC (no historical gross profit/revenue) has no trend", out3["CCCC"]["inputs"]["gross_margin_trend"] is None)
check("DDDD's trend is detected as -0.30",
      abs(out3["DDDD"]["inputs"]["gross_margin_trend"] - (-0.30)) < 1e-9)
# CCCC: level-only fallback -> p_gm = 100 (highest level) -> score = 80 + 0.20*100 = 100.
# DDDD: blended -> p_gm = 0.5*0 (lowest level) + 0.5*100 (single-item trend pop, always 100) = 50
#       -> score = 80 + 0.20*50 = 90.
check("CCCC (missing trend, level-only fallback) scores 100.0",
      abs(out3["CCCC"]["score"] - 100.0) < 1e-6)
check("DDDD (has trend, blended) scores 90.0",
      abs(out3["DDDD"]["score"] - 90.0) < 1e-6)

# ======================================================================
print(f"\n{passed} passed, {failed} failed")
if failed:
    sys.exit(1)
