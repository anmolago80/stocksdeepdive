"""
TASK 125 (Director-directed, urgent, 28 Dec 2026) - fix two real live
batch rejection bugs confirmed from the 28 Dec 02:00 UTC commodities
collect (msgbatch_01CDuK8myEJ4mQr3tpDKwYQN: 9 ok, 25 failed).

PART A - "number not in input" false rejections (22 of 25): the
prompt states a signed change ("1-month change: -4.9%"), so
_NUMBER_RE captures -4.9 into the allowed-numbers list, but a model
restating it in prose naturally drops the sign in favor of a
direction word ("down 4.9%") - the unsigned 4.9 was nowhere in the
allowlist. Fixed in driver_engine.allowed_numbers_from_prompt() by
also adding abs(n) (and its own 0/1/2-decimal roundings) for every
number - tolerance and the small-integer rule are UNCHANGED. This is
the ONE shared function all 5 AI features (commodities, industries,
temp_setback, temp_setback_v2, cyclical_gems) call to build their own
allowed-numbers list (confirmed: none of the 3 private per-feature
validators re-derive their own list - they only compare against the
one passed in), so the one fix covers all 5.

PART B - "what_would_change must be a list of 2-3 items" (3 of 25):
the schema's own array field was unbounded and the system prompt
never stated a count. Fixed: the system prompt now states "exactly 2
or 3 short items" (commodities and industries, which has the
identical bug under the name what_could_end); the shape-check now
TRUNCATES an over-long list to the first 3 (mutating ai_output in
place) rather than rejecting outright, and still rejects a
genuinely-too-short (<2) list, with the actual count in the reason
string (every existing "... rejected: {reason}" log call site shows
it automatically - no separate logging change needed).

Run: python3 tests/test_director_task125_number_check_and_schema_count.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import driver_engine
import commodities_engine
import industries_ai_engine
import temp_setback_ai_engine
import temp_setback_v2_ai_engine
import cyclical_gems_ai_engine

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


print("PART A: allowed_numbers_from_prompt() - signed prompt figure, "
      "unsigned restatement")

_PROMPT = "1-month change: -4.9%. Copper: 1-month change: -1.1%. Silver: 1-month change: -44.5%."
_allowed = driver_engine.allowed_numbers_from_prompt(_PROMPT, "")
check("A1: the signed value itself is still allowed (unchanged behavior)",
      any(abs(a - (-4.9)) <= 0.001 for a in _allowed))
check("A2: the UNSIGNED restatement (model wrote 'down 4.9%') is now allowed too",
      any(abs(a - 4.9) <= 0.001 for a in _allowed))
check("A3: copper's own unsigned 1.1 is allowed",
      any(abs(a - 1.1) <= 0.001 for a in _allowed))
check("A4: silver's own unsigned 44.5 is allowed",
      any(abs(a - 44.5) <= 0.001 for a in _allowed))

_r1, _reason1 = driver_engine.validate_no_invented_numbers(
    {"summary": "Copper fell", "what_changed": "Copper prices fell 1.1% over the month.",
     "card_tailwind": "x", "card_headwind": "y"}, _allowed)
check("A5: 'fell 1.1%' (unsigned restatement of a -1.1 prompt figure) now PASSES",
      _r1 is True)

_r2, _reason2 = driver_engine.validate_no_invented_numbers(
    {"summary": "x", "what_changed": "The price genuinely invented a 999.9% move.",
     "card_tailwind": "y", "card_headwind": "z"}, _allowed)
check("A6: a genuinely INVENTED number (999.9, nowhere in the prompt, no "
      "sign relationship to anything real) still FAILS",
      _r2 is False and "999.9" in _reason2)


print()
print("PART A (real log evidence, 28 Dec 02:00 UTC batch "
      "msgbatch_01CDuK8myEJ4mQr3tpDKwYQN) - the 5 concrete rejected "
      "sentences named in the Director's own report")

_real_prompt = (
    "Copper: 1-month change: -1.1%. Brent oil: 1-month change: -4.9%. "
    "Silver: 1-month change: -44.5%. Wheat: 1-month change: -2.9%. "
    "Sugar: 1-month change: -6.8%."
)
_real_allowed = driver_engine.allowed_numbers_from_prompt(_real_prompt, "")
for commodity, pct, sentence in [
    ("copper", 1.1, "Copper prices are down 1.1% over the past month."),
    ("brent_oil", 4.9, "Brent oil is down 4.9% on the month."),
    ("silver", 44.5, "Silver has fallen sharply, down 44.5% over the period."),
    ("wheat", 2.9, "Wheat is down 2.9%."),
    ("sugar", 6.8, "Sugar prices fell, down 6.8% over the month."),
]:
    ok, reason = driver_engine.validate_no_invented_numbers(
        {"summary": sentence, "what_changed": "x", "card_tailwind": "y", "card_headwind": "z"},
        _real_allowed)
    check(f"A-real ({commodity}): '{sentence}' now passes (was rejected live as "
          f"'number not in input: {pct}')", ok is True)


print()
print("PART B: what_would_change / what_could_end - truncate >3, reject <2, "
      "count in the rejection reason")


def _wwc_output(items):
    return {
        "label": "neutral", "summary": "x " * 5, "what_changed": "y " * 5,
        "card_tailwind": "z", "card_headwind": "w",
        "what_would_change": items, "drivers": [], "removed_drivers": [],
    }


_ok, _ = driver_engine.validate_commentary_shape(_wwc_output(["a", "b"]))
check("B1: exactly 2 items passes unchanged", _ok is True)

_ok, _ = driver_engine.validate_commentary_shape(_wwc_output(["a", "b", "c"]))
check("B2: exactly 3 items passes unchanged", _ok is True)

_out4 = _wwc_output(["a", "b", "c", "d"])
_ok, _reason = driver_engine.validate_commentary_shape(_out4)
check("B3: 4 items PASSES (truncated, not rejected)", _ok is True)
check("B4: the output dict was mutated in place to the first 3 items",
      _out4["what_would_change"] == ["a", "b", "c"])

_out5 = _wwc_output(["a", "b", "c", "d", "e"])
_ok, _ = driver_engine.validate_commentary_shape(_out5)
check("B5: 5 items also passes, truncated to exactly 3",
      _ok is True and _out5["what_would_change"] == ["a", "b", "c"])

_ok, _reason = driver_engine.validate_commentary_shape(_wwc_output(["a"]))
check("B6: 1 item (too few) still REJECTS",
      _ok is False and "at least 2 items" in _reason)
check("B6b: the rejection reason carries the ACTUAL count (1)", "(got 1)" in _reason)

_ok, _reason = driver_engine.validate_commentary_shape(_wwc_output([]))
check("B7: 0 items still rejects, reason shows count 0",
      _ok is False and "(got 0)" in _reason)

check("B8: commodities_engine._SYSTEM_PROMPT states the exact count",
      "exactly 2 or 3 short items" in commodities_engine._SYSTEM_PROMPT)


def _wce_output(items):
    return {
        "summary": "x " * 5, "what_changed": "y " * 5,
        "card_tailwind": "z", "card_headwind": "w",
        "universe_notes": {}, "cycle_or_lasting": {"type": "cycle", "sentence": "s"},
        "what_could_end": items, "drivers": [],
    }


_ok, _ = industries_ai_engine._validate_explanation_shape(_wce_output(["a", "b"]))
check("B9: industries' own what_could_end, exactly 2 items passes", _ok is True)

_out_ind4 = _wce_output(["a", "b", "c", "d"])
_ok, _ = industries_ai_engine._validate_explanation_shape(_out_ind4)
check("B10: industries' own what_could_end, 4 items truncates to 3 (same fix)",
      _ok is True and _out_ind4["what_could_end"] == ["a", "b", "c"])

_ok, _reason = industries_ai_engine._validate_explanation_shape(_wce_output(["a"]))
check("B11: industries' own what_could_end, 1 item still rejects with the count",
      _ok is False and "(got 1)" in _reason)

check("B12: industries_ai_engine._SYSTEM_PROMPT states the exact count",
      "exactly 2 or 3 short items" in industries_ai_engine._SYSTEM_PROMPT)


print()
print("PART C: the shared number-check fix reaches all 5 features (no "
      "private re-derivation of the allowed-numbers list)")

import inspect

for mod, fn_name in [
    (temp_setback_ai_engine, "_validate_no_invented_numbers"),
    (temp_setback_v2_ai_engine, "_validate_no_invented_numbers"),
    (cyclical_gems_ai_engine, "_validate_no_invented_numbers"),
]:
    src = inspect.getsource(getattr(mod, fn_name))
    check(f"C-{mod.__name__}: its own private validator takes allowed_numbers as "
          f"a parameter (never rebuilding its own list) - confirmed by source "
          f"inspection (no call to allowed_numbers_from_prompt inside it)",
          "allowed_numbers_from_prompt(" not in src
          and "allowed_numbers" in inspect.signature(getattr(mod, fn_name)).parameters)

# End-to-end proof for one of the three private-validator features
# (temp_setback) that the SAME abs()-fix benefits it too, via the one
# shared list-builder.
_ts_allowed = driver_engine.allowed_numbers_from_prompt(
    "Revenue 1-year change: -12.3%.", "")
_ts_ok, _ts_reason = temp_setback_ai_engine._validate_no_invented_numbers(
    {"cause_sentence": "Revenue is down 12.3% over the past year.",
     "why_temporary": "x", "what_would_make_permanent": "y"},
    _ts_allowed)
check("C-temp_setback end-to-end: a signed prompt figure (-12.3) restated "
      "unsigned ('down 12.3%') now passes through the shared list fix",
      _ts_ok is True)


print()
print("=" * 70)
print(f"TASK 125 RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
sys.exit(0 if failed == 0 else 1)
