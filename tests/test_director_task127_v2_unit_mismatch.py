"""
TASK 127 PART A (Director-directed, owner-approved, 30 Dec 2026) -
temp_setback_v2_ai_engine.py's "invented number" false-rejection: a
unit mismatch, not an invented fact. Live admin rejections (CSL.AX
23.6, OCL.AX 1.54, WMS 3.68) traced to _numbers_block_text() writing
big money values as raw floats (operating income TTM, market value
lost) or as a comma-grouped raw figure baked into a check's own
`detail` string (revenue) - the AI naturally writes these back human-
style ("23.6bn"), which the OLD validator rejected outright.

Fix: (1) every money value in the V2 prompt is now rendered in human
units ("23.6bn", "638m"); (2) _validate_no_invented_numbers() checks
a scale-suffixed AI figure at its REAL scale against the real raw
context values, never against its own bare leading digits.
check_operating_leverage() and every other shared check function are
untouched - only how the V2 prompt PRESENTS a copy of their output.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task127_v2_unit_mismatch.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task127_v2_unit_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import temp_setback_v2_ai_engine as v2ai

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
# PART 1: _humanize_money() - the Director's own exact examples.
# ======================================================================
print("PART 1: _humanize_money()")

check("[1a] 23.6bn (1 decimal, <100 scaled)", v2ai._humanize_money(23_600_000_000) == "23.6bn")
check("[1b] 638m (0 decimals, >=100 scaled)", v2ai._humanize_money(638_000_000) == "638m")
check("[1c] 72.1bn (1 decimal, <100 scaled)", v2ai._humanize_money(72_100_000_000) == "72.1bn")
check("[1d] a negative value keeps its sign", v2ai._humanize_money(-6_090_000_000) == "-6.1bn")
check("[1e] a sub-1000 value is never scaled", v2ai._humanize_money(42) == "42")
check("[1f] not a number -> 'not available'", v2ai._humanize_money(None) == "not available")
check("[1g] currency prefix, when explicitly given",
      v2ai._humanize_money(638_000_000, currency="AUD") == "AUD 638m")


# ======================================================================
# PART 2: _humanize_money_in_detail() - reformats a raw comma-grouped
# figure baked into a check's own `detail` string, never touching
# temporary_setback.py itself.
# ======================================================================
print("PART 2: _humanize_money_in_detail()")

_detail = "TTM revenue 23,600,000,000 vs prior TTM 22,100,000,000 (+6.8%)"
_humanized_detail = v2ai._humanize_money_in_detail(_detail)
check("[2a] the TTM revenue figure is humanized", "23.6bn" in _humanized_detail)
check("[2b] the prior TTM figure is humanized too", "22.1bn" in _humanized_detail)
check("[2c] the percentage figure is left alone (not comma-grouped, never touched)",
      "+6.8%" in _humanized_detail)
check("[2d] a detail with no big money figure at all passes through unchanged",
      v2ai._humanize_money_in_detail("fewer than 2 fiscal years of revenue on file")
      == "fewer than 2 fiscal years of revenue on file")
_interim_detail = v2ai._humanize_money_in_detail(
    "latest interim revenue 638,000,000 vs same period a year ago 600,000,000 (+6.3%)")
check("[2e] a comma-grouped money figure inside an interim-revenue detail is humanized too",
      "638m" in _interim_detail and "600m" in _interim_detail and "+6.3%" in _interim_detail)


# ======================================================================
# PART 3: _numbers_block_text() actually uses the humanizers.
# ======================================================================
print("PART 3: _numbers_block_text() end-to-end")

_numbers = {
    "fall": {"fall_from_1y_high_pct": 20.0, "fall_from_3y_high_pct": 30.0, "price_date": "2026-12-29",
              "window_start": "2026-01-01", "window_end": "2026-12-29", "route_passed": "3y",
              "industry_key": "x", "industry_label": "x", "industry_fund": "x",
              "industry_fund_move_pct": 1.0, "peer_count": 3, "peers_median_move_pct": 1.0,
              "home_index_label": "x", "home_index_move_pct": 1.0},
    "business": {
        "checks": {"price_fall": {"detail": "fell"}, "still_profitable": {"detail": "profitable"},
                   "good_growth": {"detail": "TTM revenue 23,600,000,000 vs prior TTM 22,100,000,000 (+6.8%)"},
                   "margins_intact": {"detail": "ok"}, "sound_finances": {"detail": "ok"},
                   "enough_history": {"detail": "ok"}},
        "operating_income_ttm": 6_090_000_000,
        # TASK 129 PART B (Director-directed, 30 Dec 2026): the REAL
        # shape temporary_setback.py's own check_still_profitable()
        # actually returns - a list of {"period_end", "fcf"} dicts, each
        # a raw float - never a bare list of small ints (that was this
        # fixture's own inaccurate simplification, which a bare-int
        # list never exercises _numbers_block_text()'s own per-year
        # humanization against; this fcf_last_3_years fix is the TASK
        # 129 PART B one, see that task's own dedicated test file for
        # the full live-rejection coverage).
        "fcf_last_3_years": [
            {"period_end": "2026-06-30", "fcf": 1_000_000_000},
            {"period_end": "2025-06-30", "fcf": 2_000_000_000},
            {"period_end": "2024-06-30", "fcf": 3_000_000_000},
        ],
        "revenue_cagr_pct": 5.0, "latest_fy_growth_pct": 5.0,
        "net_debt_to_ebitda": 1.0, "interest_coverage": 5.0, "guidance": None,
    },
    "commodity": {}, "do_not_repeat": {}, "top200_score": 80, "moat_score": 4,
    "market_value_lost": 1_500_000_000,
}
_block = v2ai._numbers_block_text(_numbers)
check("[3a] operating income TTM is humanized in the real prompt text", "operating income TTM: 6.1bn" in _block)
check("[3b] market value lost is humanized in the real prompt text", "MARKET VALUE LOST IN THE FALL: 1.5bn" in _block)
check("[3c] the good_growth check's own revenue figure is humanized too", "23.6bn" in _block and "22.1bn" in _block)
check("[3d] no raw comma-grouped billion-scale figure survives anywhere in the block",
      "23,600,000,000" not in _block and "6090000000" not in _block)


# ======================================================================
# PART 4: _validate_no_invented_numbers() - the scale-aware check,
# using _allowed_numbers_and_scaled() exactly as build_v2_context()
# now does.
# ======================================================================
print("PART 4: scale-aware validator - the Director's own 4 test cases")

_system_prompt = "You are an analyst."
_user_prompt = v2ai._numbers_block_text(_numbers)
_allowed_numbers, _allowed_scaled = v2ai._allowed_numbers_and_scaled(_system_prompt, _user_prompt)

check("[4a] the bare '6.1' from '6.1bn' is masked OUT of the ordinary allowed-numbers set",
      6.1 not in _allowed_numbers)
check("[4b] the real scaled operating-income value (as the prompt itself now rounds and "
      "displays it, '6.1bn') IS in allowed_scaled_values",
      any(abs(a - 6_100_000_000) < 1 for a in _allowed_scaled))

check("[4c] the real rejected case: '6.1bn' (operating income) now PASSES",
      v2ai._validate_no_invented_numbers(
          {"trigger_sentence": "Operating income TTM was 6.1bn."}, _allowed_numbers, _allowed_scaled)[0])
check("[4d] the real rejected case: '1.5bn' (market value lost) now PASSES",
      v2ai._validate_no_invented_numbers(
          {"trigger_sentence": "Market value lost in the fall was 1.5bn."}, _allowed_numbers, _allowed_scaled)[0])
check("[4e] the real rejected case: '23.6bn' (revenue) now PASSES",
      v2ai._validate_no_invented_numbers(
          {"trigger_sentence": "TTM revenue reached 23.6bn."}, _allowed_numbers, _allowed_scaled)[0])

check("[4f] '99.9bn' not anywhere in the input STILL FAILS",
      not v2ai._validate_no_invented_numbers(
          {"trigger_sentence": "Revenue reached 99.9bn."}, _allowed_numbers, _allowed_scaled)[0])

check("[4g] plain '23.6' with NO unit, when the input only ever shows '23.6bn', STILL FAILS "
      "(a bare 23.6 means something a billion times smaller - not the same fact)",
      not v2ai._validate_no_invented_numbers(
          {"trigger_sentence": "Revenue reached 23.6."}, _allowed_numbers, _allowed_scaled)[0])

check("[4h] the small-integer carve-out (0-3) is untouched for an ORDINARY bare number "
      "(never applied to a scale-suffixed one - see [4g]/[4f])",
      v2ai._validate_no_invented_numbers(
          {"trigger_sentence": "This is one of 2 recovery signals."}, _allowed_numbers, _allowed_scaled)[0])

check("[4i] an allowed_scaled_values of None (a caller that never threaded it through) "
      "never raises - just falls back to rejecting every scale-suffixed figure",
      not v2ai._validate_no_invented_numbers(
          {"trigger_sentence": "Operating income TTM was 6.1bn."}, _allowed_numbers, None)[0])


# ======================================================================
# PART 5: validate_v2_output() threads allowed_scaled_values through,
# and build_v2_context() populates it on a real context build.
# ======================================================================
print("PART 5: validate_v2_output() + build_v2_context() wiring")

import temp_setback_store
import temporary_setback

_checks = {
    "price_fall": {"pass": True, "detail": "fell", "latest_close": 50.0},
    "still_profitable": {"pass": True, "detail": "profitable"},
    "good_growth": {"pass": True, "detail": "TTM revenue 23,600,000,000 vs prior TTM 22,100,000,000 (+6.8%)"},
    "margins_intact": {"pass": True, "detail": "ok"},
    "sound_finances": {"pass": True, "detail": "ok"},
    "enough_history": {"pass": True, "detail": "ok"},
}
temp_setback_store.save_check_result("V2UNIT", {
    "ticker": "V2UNIT", "applicable": True, "overall": "pass", "checks": _checks, "notes": [],
})
temp_setback_store.save_universe([{"ticker": "V2UNIT", "company_name": "V2 Unit Co", "source_tabs": ["US Top 200"]}])

import unittest.mock as mock
with mock.patch.object(v2ai, "fetch_company_headlines", return_value=[]), \
     mock.patch.object(v2ai.v2e, "build_numbers_block", return_value=_numbers), \
     mock.patch.object(temporary_setback, "latest_known_period_end", return_value=None):
    _ctx = v2ai.build_v2_context("V2UNIT")

check("[5a] build_v2_context() populates allowed_scaled_values",
      _ctx is not None and bool(_ctx.get("allowed_scaled_values")))
check("[5b] a real humanized figure from this real context now validates clean",
      v2ai.validate_v2_output(
          {"trigger_sentence": "Operating income TTM was 6.1bn.", "trigger_tags": ["other"],
           "trigger_other_text": "x", "scope": v2ai.SCOPE_VALUES[0],
           "damage_to_long_term_earnings": v2ai.DAMAGE_VALUES[0], "verdict": v2ai.VERDICT_VALUES[0],
           "confidence": v2ai.CONFIDENCE_VALUES[0], "can_absorb_sentence": "x",
           "earning_power_sentence": "x", "precedent_sentence": "x", "permanent_if": "x",
           "market_expectation_sentence": "x", "evidence_against_sentence": "none found",
           "recovery_signals": [{"signal": "a", "expected_timing": "b"}, {"signal": "c", "expected_timing": "d"}],
           "source_ids": []},
          _ctx["allowed_numbers"], _ctx["allowed_source_ids"], _ctx["allowed_scaled_values"])[0])


# ======================================================================
# PART 6: report which other driver_engine-validated feature (if any)
# shares this raw-value pattern.
# ======================================================================
print("PART 6: driver_engine's shared validator - scope check")

import inspect
_raw_pattern_hits = []
for mod_name in ("commodities_engine", "industries_ai_engine", "cyclical_gems_ai_engine", "temp_setback_ai_engine"):
    try:
        mod = __import__(mod_name)
    except ImportError:
        continue
    src = inspect.getsource(mod)
    # The exact same tell-tale line V2 had before this task's own fix:
    # a check's own `detail` string embedded in the prompt VERBATIM,
    # with no humanization step at all - and that `detail` string
    # comes from the SAME temporary_setback.py check functions (whose
    # own f-strings bake in a raw, comma-grouped revenue figure).
    if 'f"  - {name}: {detail}"' in src:
        _raw_pattern_hits.append(mod_name)
check("[6a] temp_setback_ai_engine.py (V1) is confirmed to share the EXACT same raw-revenue-"
      "in-check-detail pattern (via the SAME temporary_setback.py check details V2 reads) - "
      "flagged for a follow-up, NOT fixed here (out of this task's own explicit V2-only scope) - "
      f"found in: {_raw_pattern_hits}",
      "temp_setback_ai_engine" in _raw_pattern_hits)
check("[6b] none of commodities/industries/cyclical_gems (driver_engine's own shared "
      "validator users) share this pattern - the shared driver_engine.validate_no_invented_"
      "numbers()/allowed_numbers_from_prompt() do NOT need this scale-aware fix applied",
      not any(m in _raw_pattern_hits for m in
              ("commodities_engine", "industries_ai_engine", "cyclical_gems_ai_engine")))


print()
print("=" * 70)
print(f"TASK 127 PART A V2 UNIT MISMATCH RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
sys.exit(0 if failed == 0 else 1)
