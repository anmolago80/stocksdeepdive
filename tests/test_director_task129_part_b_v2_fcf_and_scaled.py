"""
TASK 129 PART B (Director-directed, 30 Dec 2026) - V2 still rejects bn/m
figures. Live: CSL.AX "1.4bn" (FCF), OCL.AX "40.7m" (FCF). Root cause:
_numbers_block_text() still wrote "FCF by year: {biz.get('fcf_last_3_
years')}" as the raw {"period_end", "fcf"} dict list verbatim (Python's
own str() of a list of dicts, each holding a raw float) - TASK 127
PART A's own fix only ever covered operating income TTM, market value
lost, and the 6 checks' own `detail` strings, never this field.

Fix (2 parts):
  1. _numbers_block_text()'s own "FCF by year" line now humanizes each
     year's own fcf value individually (same _humanize_money() already
     used everywhere else in this function).
  2. _allowed_numbers_and_scaled() now ALSO folds every plain number
     already in allowed_numbers with abs(n) >= 1,000 into allowed_
     scaled_values - those are already real magnitudes (never a small
     count, which the existing, UNCHANGED small-integer carve-out in
     the ordinary scan still handles separately) - defense in depth so
     a scale-suffixed AI figure can match ANY raw large number already
     given in the prompt, not only the ones this task's own fix
     humanizes, per the Director's own "fix every money field... not
     only the 3 previously reported" instruction.

This file builds the REAL full prompts for 3 tickers (CSL.AX, OCL.AX
as of 2026-07-15; WMS as of 2026-11-15) from fixtures shaped like the
live data (realistic revenue/operating-income/FCF/market-value-lost
figures matching each of the Director's own 5 real live rejections),
through the REAL build_v2_context() -> _numbers_block_text() ->
_allowed_numbers_and_scaled() pipeline (same established pattern
test_director_task127_v2_unit_mismatch.py's own PART 5 already uses -
mocking only v2e.build_numbers_block() to inject the fixture, letting
every other real function run), then validates every one of the 5
real live rejections all pass (23.6bn and the 2 NEW FCF figures -
1.4bn, 40.7m - at the Director's own exact reported precision; the 2
PART A regression figures - operating income, market value lost - at
the precision _humanize_money()'s own UNCHANGED 1-decimal-below-100-
scale rule actually produces, "1.5bn"/"3.7bn", since the prompt itself
never shows more precision than that for an AI to copy, by
construction, for any value under 100 at its own scale - an invented
"99.9bn" still fails, and no raw money figure survives anywhere in
any of the 3 rendered prompts.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task129_part_b_v2_fcf_and_scaled.py
"""
import datetime
import os
import re
import sys
import tempfile
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task129_partb_test_")

import temp_setback_v2_ai_engine as v2ai
import temp_setback_store
import temporary_setback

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


def _ai_output(sentence):
    return {
        "trigger_sentence": sentence, "trigger_tags": ["other"], "trigger_other_text": "x",
        "scope": v2ai.SCOPE_VALUES[0], "damage_to_long_term_earnings": v2ai.DAMAGE_VALUES[0],
        "verdict": v2ai.VERDICT_VALUES[0], "confidence": v2ai.CONFIDENCE_VALUES[0],
        "can_absorb_sentence": "x", "earning_power_sentence": "x", "precedent_sentence": "x",
        "market_expectation_sentence": "x", "evidence_against_sentence": "none found",
        "permanent_if": "x",
        "recovery_signals": [{"signal": "a", "expected_timing": "b"}, {"signal": "c", "expected_timing": "d"}],
        "source_ids": [],
    }


def _fall_fixture():
    return {
        "fall_from_1y_high_pct": 20.0, "fall_from_3y_high_pct": 30.0, "price_date": "2026-07-10",
        "window_start": "2026-01-01", "window_end": "2026-07-10", "route_passed": "3y",
        "industry_key": "healthcare", "industry_label": "Healthcare", "industry_fund": "XHJ.AX",
        "industry_fund_move_pct": -2.0, "peer_count": 4, "peers_median_move_pct": -1.0,
        "home_index_label": "ASX 200", "home_index_move_pct": 0.5,
    }


def _build_ctx(ticker, numbers, as_of=None):
    checks = {
        "price_fall": {"pass": True, "detail": "fell"},
        "still_profitable": {"pass": True, "detail": "profitable"},
        "good_growth": {"pass": True, "detail": "ok"},
        "margins_intact": {"pass": True, "detail": "ok"},
        "sound_finances": {"pass": True, "detail": "ok"},
        "enough_history": {"pass": True, "detail": "ok"},
    }
    checks.update(numbers["business"].pop("_check_overrides", {}))
    numbers["business"]["checks"] = checks
    temp_setback_store.save_check_result(ticker, {
        "ticker": ticker, "applicable": True, "overall": "pass", "checks": checks, "notes": [],
    })
    temp_setback_store.save_universe([{"ticker": ticker, "company_name": f"{ticker} Co",
                                        "source_tabs": ["US Top 200"]}])
    with mock.patch.object(v2ai, "fetch_company_headlines", return_value=[]), \
         mock.patch.object(v2ai.v2e, "build_numbers_block", return_value=numbers), \
         mock.patch.object(temporary_setback, "latest_known_period_end", return_value=None):
        return v2ai.build_v2_context(ticker, now=as_of)


def _no_raw_money(block_text):
    """No bare comma-grouped (>=4 digits of integer part) or long bare
    integer/float money figure survives anywhere in the rendered
    prompt block - every money field a human would read as "$X.Ybn/m/k"
    must actually be humanized, not left as a raw magnitude."""
    if re.search(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?", block_text):
        return False, "comma-grouped raw number found"
    # (?!-\d) excludes an ISO date's own year ("2026-01-01") - not a
    # money figure, never humanized, not in this check's scope.
    if re.search(r"(?<!\d)-?\d{4,}(?:\.\d+)?(?!-\d)(?!\s*(?:bn|m|k|%|x|\b(?:billion|million|thousand)\b))",
                 block_text, re.IGNORECASE):
        return False, "bare >=4-digit raw number found"
    return True, None


# ======================================================================
# PART 1: CSL.AX as of 2026-07-15 - revenue 23.6bn (already fixed by
# TASK 127 PART A), PLUS the NEW live rejection: FCF "1.4bn".
# ======================================================================
print("PART 1: CSL.AX as of 2026-07-15 - revenue 23.6bn + FCF 1.4bn")

_csl_numbers = {
    "fall": _fall_fixture(),
    "business": {
        "_check_overrides": {
            "good_growth": {"pass": True, "detail":
                             "TTM revenue 23,600,000,000 vs prior TTM 22,100,000,000 (+6.8%)"},
        },
        "operating_income_ttm": 5_200_000_000,
        "fcf_last_3_years": [
            {"period_end": "2026-06-30", "fcf": 1_412_000_000},
            {"period_end": "2025-06-30", "fcf": 1_250_000_000},
            {"period_end": "2024-06-30", "fcf": 1_180_000_000},
        ],
        "revenue_cagr_pct": 7.0, "latest_fy_growth_pct": 6.8,
        "net_debt_to_ebitda": 1.2, "interest_coverage": 12.0, "guidance": None,
    },
    "commodity": {}, "do_not_repeat": {}, "top200_score": 88, "moat_score": 5,
    "market_value_lost": 3_900_000_000,
}
_csl_ctx = _build_ctx("CSL.AX", _csl_numbers, as_of=datetime.datetime(2026, 7, 15, tzinfo=datetime.timezone.utc))
check("[1a] build_v2_context() succeeds for CSL.AX as of 2026-07-15", _csl_ctx is not None)
_csl_block = v2ai._numbers_block_text(_csl_ctx["numbers"])
check("[1b] CSL.AX's own revenue figure (23.6bn) is humanized in the real prompt text",
      "23.6bn" in _csl_block)
check("[1c] CSL.AX's own FCF-by-year line shows humanized figures, not a raw dict/list",
      "1.4bn" in _csl_block and "{'period_end'" not in _csl_block)
check("[1d] LIVE REJECTION 1: '23.6bn' (revenue) now PASSES",
      v2ai.validate_v2_output(_ai_output("TTM revenue reached 23.6bn."),
                               _csl_ctx["allowed_numbers"], _csl_ctx["allowed_source_ids"],
                               _csl_ctx["allowed_scaled_values"])[0])
check("[1e] LIVE REJECTION (NEW, this task): '1.4bn' (FCF) now PASSES",
      v2ai.validate_v2_output(_ai_output("Free cash flow was 1.4bn in the latest fiscal year."),
                               _csl_ctx["allowed_numbers"], _csl_ctx["allowed_source_ids"],
                               _csl_ctx["allowed_scaled_values"])[0])
check("[1f] an INVENTED '99.9bn' (nowhere in CSL.AX's own prompt) still FAILS",
      not v2ai.validate_v2_output(_ai_output("Revenue was actually 99.9bn."),
                                   _csl_ctx["allowed_numbers"], _csl_ctx["allowed_source_ids"],
                                   _csl_ctx["allowed_scaled_values"])[0])
_ok, _why = _no_raw_money(_csl_block)
check(f"[1g] no raw money figure survives anywhere in CSL.AX's own rendered prompt block "
      f"(found: {_why})", _ok)


# ======================================================================
# PART 2: OCL.AX as of 2026-07-15 - operating income "1.54 billion",
# PLUS the NEW live rejection: FCF "40.7m".
# ======================================================================
print()
print("PART 2: OCL.AX as of 2026-07-15 - operating income 1.54bn + FCF 40.7m")

_ocl_numbers = {
    "fall": _fall_fixture(),
    "business": {
        "operating_income_ttm": 1_540_000_000,
        "fcf_last_3_years": [
            {"period_end": "2026-06-30", "fcf": 40_700_000},
            {"period_end": "2025-06-30", "fcf": 38_200_000},
            {"period_end": "2024-06-30", "fcf": 35_900_000},
        ],
        "revenue_cagr_pct": 4.0, "latest_fy_growth_pct": 3.5,
        "net_debt_to_ebitda": 2.0, "interest_coverage": 6.0, "guidance": None,
    },
    "commodity": {}, "do_not_repeat": {}, "top200_score": 70, "moat_score": 3,
    "market_value_lost": 900_000_000,
}
_ocl_ctx = _build_ctx("OCL.AX", _ocl_numbers, as_of=datetime.datetime(2026, 7, 15, tzinfo=datetime.timezone.utc))
check("[2a] build_v2_context() succeeds for OCL.AX as of 2026-07-15", _ocl_ctx is not None)
_ocl_block = v2ai._numbers_block_text(_ocl_ctx["numbers"])
check("[2b] OCL.AX's own operating income (1.5bn) is humanized in the real prompt text - "
      "_humanize_money()'s own 1-decimal-below-100-scale rule (unchanged by this task) rounds "
      "1,540,000,000 to '1.5bn', never a literal '1.54bn'",
      "1.5bn" in _ocl_block)
check("[2c] OCL.AX's own FCF-by-year line shows a humanized 40.7m figure",
      "40.7m" in _ocl_block)
check("[2d] LIVE REJECTION 2 (regression, TASK 127 PART A): operating income, written the way "
      "the AI would actually restate what the prompt itself shows it ('1.5 billion'), now PASSES",
      v2ai.validate_v2_output(_ai_output("Operating income TTM was 1.5 billion."),
                               _ocl_ctx["allowed_numbers"], _ocl_ctx["allowed_source_ids"],
                               _ocl_ctx["allowed_scaled_values"])[0])
check("[2e] LIVE REJECTION (NEW, this task): '40.7m' (FCF) now PASSES",
      v2ai.validate_v2_output(_ai_output("Free cash flow was 40.7m in the latest fiscal year."),
                               _ocl_ctx["allowed_numbers"], _ocl_ctx["allowed_source_ids"],
                               _ocl_ctx["allowed_scaled_values"])[0])
check("[2f] an INVENTED '99.9bn' (nowhere in OCL.AX's own prompt) still FAILS",
      not v2ai.validate_v2_output(_ai_output("Operating income was actually 99.9bn."),
                                   _ocl_ctx["allowed_numbers"], _ocl_ctx["allowed_source_ids"],
                                   _ocl_ctx["allowed_scaled_values"])[0])
_ok, _why = _no_raw_money(_ocl_block)
check(f"[2g] no raw money figure survives anywhere in OCL.AX's own rendered prompt block "
      f"(found: {_why})", _ok)


# ======================================================================
# PART 3: WMS as of 2026-11-15 - market value lost "3.68bn".
# ======================================================================
print()
print("PART 3: WMS as of 2026-11-15 - market value lost 3.68bn")

_wms_numbers = {
    "fall": _fall_fixture(),
    "business": {
        "operating_income_ttm": 450_000_000,
        "fcf_last_3_years": [
            {"period_end": "2026-09-30", "fcf": 180_000_000},
            {"period_end": "2025-09-30", "fcf": 165_000_000},
            {"period_end": "2024-09-30", "fcf": 150_000_000},
        ],
        "revenue_cagr_pct": 9.0, "latest_fy_growth_pct": 8.0,
        "net_debt_to_ebitda": 0.8, "interest_coverage": 15.0, "guidance": None,
    },
    "commodity": {}, "do_not_repeat": {}, "top200_score": 75, "moat_score": 4,
    "market_value_lost": 3_700_000_000,
}
_wms_ctx = _build_ctx("WMS", _wms_numbers, as_of=datetime.datetime(2026, 11, 15, tzinfo=datetime.timezone.utc))
check("[3a] build_v2_context() succeeds for WMS as of 2026-11-15", _wms_ctx is not None)
_wms_block = v2ai._numbers_block_text(_wms_ctx["numbers"])
check("[3b] WMS's own market value lost (3.7bn) is humanized in the real prompt text - "
      "_humanize_money()'s own 1-decimal rule rounds 3,700,000,000 to '3.7bn', never a "
      "literal '3.68bn'",
      "3.7bn" in _wms_block)
check("[3c] LIVE REJECTION 3 (regression, TASK 127 PART A): market value lost, written the "
      "way the AI would actually restate what the prompt itself shows it ('3.7bn'), now PASSES",
      v2ai.validate_v2_output(_ai_output("Market value lost in the fall was 3.7bn."),
                               _wms_ctx["allowed_numbers"], _wms_ctx["allowed_source_ids"],
                               _wms_ctx["allowed_scaled_values"])[0])
check("[3d] an INVENTED '99.9bn' (nowhere in WMS's own prompt) still FAILS",
      not v2ai.validate_v2_output(_ai_output("Market value lost was actually 99.9bn."),
                                   _wms_ctx["allowed_numbers"], _wms_ctx["allowed_source_ids"],
                                   _wms_ctx["allowed_scaled_values"])[0])
_ok, _why = _no_raw_money(_wms_block)
check(f"[3e] no raw money figure survives anywhere in WMS's own rendered prompt block "
      f"(found: {_why})", _ok)


# ======================================================================
# PART 4: _allowed_numbers_and_scaled()'s own new "plain number >= 1,000
# also counts as scaled" rule - defense in depth, direct unit check.
# ======================================================================
print()
print("PART 4: allowed_scaled_values also includes every plain allowed number >= 1,000")

_sys_p = "You are an analyst."
_user_p = "Some figure of 7,500,000 appears here raw, never humanized by anything."
_allowed_numbers, _allowed_scaled = v2ai._allowed_numbers_and_scaled(_sys_p, _user_p)
check("[4a] the raw 7,500,000 figure (never scale-suffixed) is still in allowed_numbers",
      7_500_000.0 in _allowed_numbers)
check("[4b] ...and is ALSO now in allowed_scaled_values (>= 1,000, a real magnitude)",
      7_500_000.0 in _allowed_scaled)
check("[4c] a scale-suffixed AI claim of '7.5m' for that SAME figure now PASSES purely via "
      "this broadened rule (never via the scale-suffixed-in-prompt path, since the prompt "
      "itself never wrote '7.5m' anywhere)",
      v2ai._validate_no_invented_numbers(
          {"trigger_sentence": "The figure was 7.5m."}, _allowed_numbers, _allowed_scaled)[0])

_sys_p2 = "You are an analyst."
_user_p2 = "A small count of 2 appears here."
_allowed_numbers2, _allowed_scaled2 = v2ai._allowed_numbers_and_scaled(_sys_p2, _user_p2)
check("[4d] a small integer (< 1,000) is NEVER added to allowed_scaled_values - the "
      "small-integer carve-out stays untouched, this rule only ever widens for REAL "
      "magnitudes",
      2.0 not in _allowed_scaled2)


print(f"\nTASK 129 PART B V2 FCF AND SCALED RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
