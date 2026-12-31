"""
TASK 131 FIX (Director-directed, owner-approved, 31 Dec 2026) - same
branch (task131-review) as TASK 131's own two fixes:

1. driver_engine._TIME_SPAN_RE previously only masked the LAST number
   in a range when the two numbers were joined by a hyphen/en-dash/
   em-dash ("12-18 months") - for a WORD-joined range ("6 to 12
   months", "6 or 12 months", "between 6 and 12 months", "6-to-12
   months", "6 to 12-month", mixed decimals "1.5 to 2 years") only
   the SECOND number was masked, leaving the FIRST ("6") to still
   fail as an invented number. The regex now masks BOTH numbers for
   every one of these shapes, while still never masking a number
   that isn't followed by a real time unit ("18%", "18m", "$18",
   "18 per share", "6 to 12 per cent", "between 6 and 12 stores").

2. portfolio_news_engine._normalize_headline_title() now logs a
   repr() before/after line (plus ticker/source) for every title it
   actually changes, capped at 20 lines per process, so a live
   hidden-character case can be confirmed from the logs rather than
   guessed at.

All fixtures are synthetic. No outbound network.

Run: python3 tests/test_director_task131_fix_range_and_headline_log.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task131fix_test_")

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


import driver_engine  # noqa: E402
import portfolio_news_engine as pne  # noqa: E402
import temp_setback_v2_ai_engine as v2e  # noqa: E402


def _mask(text):
    return driver_engine._TIME_SPAN_RE.sub(lambda m: "#" * len(m.group(0)), text)


# ======================================================================
# PART 1: every phrase from item 1, masked vs not masked, asserting
# EXACTLY which numbers remain unmasked.
# ======================================================================
print("PART 1: word-joined range masking (item 1) - exact before/after")

_MASK_CASES = [
    # (label, input, expected masked output, which numbers must be
    # GONE - i.e. no longer present as bare digits in the result)
    ("word 'to', spaced", "in 6 to 12 months",
     "in ##############", ("6", "12")),
    ("word 'or', spaced", "6 or 12 months",
     "##############", ("6", "12")),
    ("'between X and Y'", "between 6 and 12 months",
     "#######################", ("6", "12")),
    ("'to' hyphenated both sides", "6-to-12 months",
     "##############", ("6", "12")),
    ("'to' spaced, unit hyphenated", "6 to 12-month",
     "#############", ("6", "12")),
    ("mixed decimals", "1.5 to 2 years",
     "##############", ("1.5", "2")),
    # Pre-existing shapes (hyphen/en-dash ranges, single numbers) -
    # confirmed UNCHANGED by this fix.
    ("pre-existing hyphen range", "Next 12-18 months",
     "Next ############", ("12", "18")),
    ("pre-existing en-dash range", "in 1\u20132 years",
     "in #########", ("1", "2")),
    ("pre-existing single number", "18 months",
     "#########", ("18",)),
    ("pre-existing hyphenated adjective", "an 18-month recovery",
     "an ######## recovery", ("18",)),
]
for label, text, expected, numbers in _MASK_CASES:
    got = _mask(text)
    check(f"[1-{label}] {text!r} -> {got!r} (expected {expected!r})", got == expected)
    for n in numbers:
        check(f"[1-{label}] '{n}' no longer appears as a bare number after masking",
              n not in got.replace("#", ""))

print()
print("PART 1b: exclusions - neither number may be masked at all")

_NO_MASK_CASES = [
    ("plain percent", "18% fall"),
    ("plain scale suffix", "$18m"),
    ("dollar amount", "$18"),
    ("per share", "18 per share"),
    ("word-range, non-time unit", "6 to 12 per cent"),
    ("between-range, non-time unit", "between 6 and 12 stores"),
    ("unrelated decimal", "23.6bn"),
    ("no numbers at all", "a second mine"),
]
for label, text in _NO_MASK_CASES:
    got = _mask(text)
    check(f"[1b-{label}] {text!r} is completely unchanged (no match at all)", got == text)


# ======================================================================
# PART 2: end-to-end V2 validation - an answer using the NEW range
# shapes passes; an answer with a genuinely invented number still
# fails.
# ======================================================================
print()
print("PART 2: end-to-end V2 validator with the new range shapes")


def _v2_ai_output(expected_timing="Next 6 to 12 months",
                   second_timing="between 1 and 2 years",
                   signal="Price recovers above support"):
    return {
        "trigger_sentence": "A one-off cost blew out earnings this quarter.",
        "trigger_tags": ["one_off_cost_or_incident"],
        "trigger_other_text": "",
        "scope_sentence": "Confined to one division.",
        "scope": "company_specific",
        "damage_sentence": "No lasting damage to earning power.",
        "damage_to_long_term_earnings": "none",
        "can_absorb_sentence": "Balance sheet easily absorbs this.",
        "earning_power_sentence": "Core earnings power is intact.",
        "precedent_sentence": "A similar past setback recovered within a year.",
        "market_expectation_sentence": "The market prices in a lasting earnings hit.",
        "evidence_against_sentence": "none found",
        "verdict": "temporary", "confidence": "medium",
        "recovery_signals": [
            {"signal": signal, "expected_timing": expected_timing},
            {"signal": "Margins normalise", "expected_timing": second_timing},
        ],
        "permanent_if": "If the division never recovers volume.",
        "source_ids": [],
    }


# allowed_numbers deliberately contains NEITHER 6, 12, 1 nor 2 (except
# the small-integer carve-out already covers 1/2 on its own) - the fix
# is proven by 6/12 passing purely because they're masked as a time
# span, never because they happen to be in the allowed set.
_allowed_numbers = [999.0]
ok, reason = v2e.validate_v2_output(_v2_ai_output(), _allowed_numbers, [])
check("[2a] 'Next 6 to 12 months' AND 'between 1 and 2 years' both pass - "
      f"neither 6 nor 12 is ever checked as an invented number (reason: {reason})",
      ok is True)

_bad_output = _v2_ai_output()
_bad_output["trigger_sentence"] = "Revenue fell by an invented 18% this quarter."
ok2, reason2 = v2e.validate_v2_output(_bad_output, _allowed_numbers, [])
check("[2b] an answer with a genuine invented number ('18%') elsewhere in the SAME "
      f"answer still correctly FAILS (reason: {reason2})",
      ok2 is False and "18" in (reason2 or ""))

# A genuine invented number INSIDE a range-shaped string must still be
# rejected too - the fix only masks numbers that are REALLY followed
# by a time unit, never loosens the check for anything else.
_bad_output2 = _v2_ai_output(expected_timing="A 6 to 12-store rollout")
ok3, reason3 = v2e.validate_v2_output(_bad_output2, _allowed_numbers, [])
check("[2c] '6 to 12-store rollout' (not a time unit) still correctly fails - the "
      f"fix never loosens the check for a non-timing range (reason: {reason3})",
      ok3 is False)


# ======================================================================
# PART 3: item 2 - repr() logging of changed headline titles, capped
# at 20/run.
# ======================================================================
print()
print("PART 3: headline-change repr() logging, capped at 20")

pne._headline_change_log_count = 0
_log_lines = []
_dirty = "\u200bVale SA\ufeff (VALE.US)"
_clean = pne._normalize_headline_title(_dirty, log=_log_lines.append, ticker="VALE", source="yfinance")
check("[3a] the title is actually normalized", _clean == "Vale SA (VALE.US)")
check("[3b] exactly ONE log line fired for this one change", len(_log_lines) == 1)
check("[3c] the line carries repr() of BOTH the old and new title, plus ticker/source",
      repr(_dirty) in _log_lines[0] and repr(_clean) in _log_lines[0]
      and "ticker='VALE'" in _log_lines[0] and "source='yfinance'" in _log_lines[0])

_log_lines2 = []
_unchanged = pne._normalize_headline_title("Already clean title", log=_log_lines2.append,
                                            ticker="X", source="asx")
check("[3d] a title that doesn't change logs NOTHING", _log_lines2 == [])

pne._headline_change_log_count = 0
_log_lines3 = []
for i in range(30):
    pne._normalize_headline_title(f"\u200bTitle {i}\ufeff", log=_log_lines3.append,
                                   ticker=f"T{i}", source="gdelt")
check("[3e] 30 DIFFERENT changed titles still log AT MOST 20 lines (the cap)",
      len(_log_lines3) == 20)
check("[3f] the 21st+ title is still correctly normalized even though it's no longer "
      "logged (the cap stops LOGGING, never the actual normalization)",
      pne._normalize_headline_title("\u200bTitle 25\ufeff", log=lambda *a: None,
                                     ticker="T25", source="gdelt") == "Title 25")
pne._headline_change_log_count = 0  # leave the module-level counter clean for any later test


print()
print(f"TASK 131 FIX RESULTS: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
