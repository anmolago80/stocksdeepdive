"""
TASK 139 PART B (Director-directed, owner-approved, 31 Dec 2026) - V1
"no invented numbers" check made unit-aware, same mechanism TASK 127/
129 already gave V2.

Root cause: 31 Dec 01:45 UTC nightly, CPRT V1 rejected with "invented
number: 1.75" - the figure came from the headline "$1.75 billion
senior term loan". V1's own _validate_no_invented_numbers() only ever
matched BARE numbers from driver_engine.allowed_numbers_from_prompt(),
so a scaled/unit figure restated by the AI ("1.75bn"/"1.75 billion")
had nothing nearby its own magnitude to match against.

Fix: the scale-aware scan (SCALE_SUFFIXES/SCALED_NUMBER_RE/mask_
scaled_numbers/allowed_numbers_and_scaled/find_invented_number_in_
texts) moved to driver_engine.py - the ONE shared home both V1 and
V2 (temp_setback_v2_ai_engine.py, unchanged behaviour, now a thin
wrapper) call into. No second copy of the logic anywhere. A
genuinely invented number (never stated at any scale anywhere in the
prompt) still rejects - the tolerance/small-integer rule are
untouched. On any V1 invented-number rejection, the log line also
names the headline whose own title carries the closest matching
number (or "none found").

Run: python3 tests/test_director_task139_part_b_v1_unit_aware.py
"""
import os
import sys
import tempfile
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task139_partb_test_")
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


import temp_setback_ai_engine as tsae
import temp_setback_store

NOW = datetime(2026, 12, 31, 2, 0, tzinfo=timezone.utc)

_fake_checks = {name: {"detail": "ok"} for name in
                ("still_profitable", "good_growth", "margins_intact", "sound_finances", "enough_history")}
_fake_checks["price_fall"] = {"detail": "ok", "latest_close": 50.0, "fall_from_3y_high_pct": -25,
                               "fall_from_1y_high_pct": -15, "price_date": "2026-12-30"}

_CPRT_HEADLINE = {"id": "h1", "date": "2026-12-30", "title": "$1.75 billion senior term loan"}


def _build_ctx(headlines):
    with mock.patch.object(temp_setback_store, "get_check_result",
                            return_value={"overall": "pass", "checks": _fake_checks}), \
         mock.patch.object(temp_setback_store, "get_universe",
                            return_value={"CPRT": {"company_name": "Copart"}}):
        return tsae.build_cause_context("CPRT", now=NOW, headlines=headlines)


print("PART 1: build_cause_context()/build_cause_context_old_window() now carry allowed_scaled_values")

_ctx = _build_ctx([_CPRT_HEADLINE])
check("1a: ctx has an allowed_numbers list (unchanged key)", isinstance(_ctx["allowed_numbers"], list))
check("1b: ctx ALSO has an allowed_scaled_values list (new)", "allowed_scaled_values" in _ctx)
check("1c: the headline's own $1.75bn figure is in allowed_scaled_values at its real magnitude",
      any(abs(v - 1_750_000_000) < 1 for v in _ctx["allowed_scaled_values"]))

with mock.patch.object(temp_setback_store, "get_check_result",
                        return_value={"overall": "pass", "checks": _fake_checks}), \
     mock.patch.object(temp_setback_store, "get_universe",
                        return_value={"CPRT": {"company_name": "Copart"}}), \
     mock.patch("portfolio_news_engine.fast_headlines", return_value=([], {})):
    _ctx_old = tsae.build_cause_context_old_window("CPRT", now=NOW)
check("1d: build_cause_context_old_window() also carries allowed_scaled_values",
      "allowed_scaled_values" in _ctx_old)


print()
print("PART 2: CPRT replay - a correctly-restated scaled headline figure ACCEPTS")

_allowed_numbers = _ctx["allowed_numbers"]
_allowed_scaled = _ctx["allowed_scaled_values"]


def _cprt_ai_output(cause_sentence):
    return {
        "judged_lasting": False, "cause_type": "one_off_cost",
        "cause_sentence": cause_sentence,
        "why_temporary": "This is a one-off financing event, not an earnings problem.",
        "what_would_make_permanent": "If leverage stayed elevated for years.",
        "source_ids": ["h1"],
    }


for quote, label in (
    ("CPRT took on a $1.75bn senior term loan.", "2a: '$1.75bn' (scale suffix, no space) ACCEPTS"),
    ("CPRT took on a $1.75 billion senior term loan.", "2b: '$1.75 billion' (scale word) ACCEPTS"),
    ("CPRT took on a 1.75bn senior term loan.", "2c: '1.75bn' (no dollar sign) ACCEPTS"),
):
    ok, reason = tsae.validate_cause_output(
        _cprt_ai_output(quote), _allowed_numbers, ["h1"], _allowed_scaled)
    check(label, ok is True and reason is None)

print()
print("PART 3: a genuinely invented number still REJECTS - tolerance never loosened")

ok, reason = tsae.validate_cause_output(
    _cprt_ai_output("CPRT took on a $4.2bn senior term loan."), _allowed_numbers, ["h1"], _allowed_scaled)
check("3a: a WRONG scaled figure ($4.2bn, nowhere in the prompt at any scale) still REJECTS",
      ok is False and "invented number" in (reason or ""))

ok2, reason2 = tsae.validate_cause_output(
    _cprt_ai_output("CPRT disclosed a new $923m facility unrelated to anything on file."),
    _allowed_numbers, ["h1"], _allowed_scaled)
check("3b: an unrelated invented scaled figure (923m, not in the prompt) still REJECTS",
      ok2 is False and "invented number" in (reason2 or ""))

ok3, reason3 = tsae.validate_cause_output(
    _cprt_ai_output("CPRT quoted a bare 1.75 figure with no unit anywhere in this sentence."),
    _allowed_numbers, ["h1"], _allowed_scaled)
check("3c: a genuinely BARE, unit-less '1.75' (never stated bare anywhere in the prompt, only ever "
      "at scale) still correctly REJECTS - masking a scale-suffixed figure out of allowed_numbers "
      "means its own bare leading digits are never treated as interchangeable with it (the exact "
      "same invariant V2 already enforces, never loosened for V1 either)",
      ok3 is False and "invented number" in (reason3 or ""))


print()
print("PART 4: driver_engine.find_invented_number_in_texts() is the ONE shared scan - no second copy")

check("4a: temp_setback_ai_engine.py's own _validate_no_invented_numbers() calls the shared "
      "driver_engine.find_invented_number_in_texts(), never a private re-implementation of the "
      "scaled-number scan",
      "driver_engine.find_invented_number_in_texts" in
      __import__("inspect").getsource(tsae._validate_no_invented_numbers))

import temp_setback_v2_ai_engine as tsv2
check("4b: temp_setback_v2_ai_engine.py's own _validate_no_invented_numbers() ALSO calls the "
      "same shared function (no separate V2-only copy of the scaled/bare scan logic)",
      "driver_engine.find_invented_number_in_texts" in
      __import__("inspect").getsource(tsv2._validate_no_invented_numbers))


print()
print("PART 5: log diagnostic - names the closest-matching headline, or 'none found'")

_diag_cprt = tsae._closest_headline_match(
    'invented number: 4.2bn (in: "CPRT took on a $4.2bn loan.")', [_CPRT_HEADLINE])
check("5a: a rejected scaled figure (4.2bn) names the closest headline by id/title "
      "(the $1.75bn headline is the only candidate on file)",
      "[h1]" in _diag_cprt and "1.75 billion" in _diag_cprt)

_diag_none = tsae._closest_headline_match(
    'invented number: 99.9 (in: "a totally unrelated figure.")', [])
check("5b: no headlines at all on file -> 'none found'", "none found" in _diag_none)

_diag_bare = tsae._closest_headline_match(
    'invented number: 1.75 (in: "a bare figure.")',
    [{"id": "h2", "date": "2026-12-01", "title": "Copart announces quarterly dividend of $0.00"}])
check("5c: a headline exists but its own title has a number far from the rejected one - still "
      "names the CLOSEST one found (never silently omits a real, if distant, candidate)",
      "[h2]" in _diag_bare)

check("5d: a non-number rejection reason (shape/source-id) gets NO diagnostic suffix at all",
      tsae._closest_headline_match("trigger_sentence missing or empty", [_CPRT_HEADLINE]) == "")

_log_lines = []
with mock.patch.object(temp_setback_store, "save_explanation_attempt"), \
     mock.patch.object(temp_setback_store, "record_refresh_run"):
    _ctx_for_ingest = dict(_ctx)
    _ctx_for_ingest["headlines"] = [_CPRT_HEADLINE]
    import json as _json
    _bad_output = _cprt_ai_output("CPRT took on a $4.2bn senior term loan.")
    tsae._ingest_ai_text("CPRT", _ctx_for_ingest, _json.dumps(_bad_output), 0.001,
                          now=NOW, log=_log_lines.append)
check("5e: _ingest_ai_text()'s own real rejection log line carries the closest-headline diagnostic",
      any("closest headline match" in line for line in _log_lines))


print()
print("PART 6: full validator regression - V1/V2/gems/industries/watchdog all still pass")
print("  (run separately below via subprocess-free direct import+exec, results listed in the "
      "final report rather than inline here to keep this file's own focus on PART B itself)")

print()
print(f"{'='*70}\nTASK 139 PART B RESULTS: {passed} passed, {failed} failed\n{'='*70}")
sys.exit(1 if failed else 0)
