"""
TASK 142 (Director-directed, owner-approved, 2 Jan 2027) - PART A:
Cyclical gems only submits every other day (collect-day/submit-day
alternation). PART B: the shared number check reads a hyphen inside a
word as a minus sign, and rejects a sign-only mismatch.

PART A ROOT CAUSE (live logs, 2 Jan 02:15 UTC): the Step 3 job
ingested the 1 Jan batch and then stopped - no 2 Jan batch was
submitted, although Step 1 passed 12 companies that day. cyclical_
gems_ai_engine.run_nightly_ai_job() used to return immediately
whenever poll_and_ingest_batch() returned anything at all (even a
just-finished, just-cleared batch), so the scheduler's own once-per-
day cadence made gems alternate collect-day/submit-day forever.

PART B ROOT CAUSE (live logs, 2 Jan 02:15 UTC):
- REX rejected "invented number: -5" from "the 3-of-5 FCF-positive
  record" - driver_engine._NUMBER_RE read the hyphen between "f" and
  "5" (ordinary word-hyphenation) as a minus sign.
- UPS rejected "invented number: -50.9" from "the gap between its
  -50.9% and the peers' +8.8%" - the figure WAS in the prompt, only
  the sign differed (a fall stated as a positive magnitude).
- TTAM's rejection of "42" ("roughly 42-point gap to peers", no 42 in
  the prompt - the AI did its own subtraction) is CORRECT and must
  stay rejected.

All fixtures are synthetic. No outbound network - every anthropic
call is mocked.

Run: python3 tests/test_director_task142_gems_job_and_number_check.py
"""
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_TESTVOL = tempfile.mkdtemp(prefix="task142_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TESTVOL
os.environ["CYCLICAL_GEMS_AI_LIVE"] = "1"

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


import cyclical_gems_ai_engine as cgai  # noqa: E402
import cyclical_gems_store as cgstore  # noqa: E402
import driver_engine as de  # noqa: E402
import industries_ai_engine as iae  # noqa: E402
import temp_setback_ai_engine as tsae  # noqa: E402


def _fake_ctx(ticker):
    return {
        "ticker": ticker, "company_name": f"{ticker} Co",
        "checks": {}, "fall_from_3y_high_pct": 35.0,
        "driver_text": "Price fell due to a sector-wide downturn.",
        "headlines": [], "allowed_numbers": [], "allowed_source_ids": [],
        "allowed_scaled_values": [],
    }


def _batch_result(custom_id, text):
    message = mock.Mock(content=[mock.Mock(type="text", text=text)],
                         usage=mock.Mock(input_tokens=1000, output_tokens=500), stop_reason="end_turn")
    result = mock.Mock(type="succeeded", message=message)
    return mock.Mock(custom_id=custom_id, result=result)


_GOOD_JSON = (
    '{"verdict": "cyclical", "confidence": "high", '
    '"what_turns_the_cycle": "Demand recovers with the broader cycle.", '
    '"peer_comparison": "In line with sector peers.", '
    '"watch_signals": ["Inventory levels normalise", "Pricing stabilises"], '
    '"what_would_be_structural": "A permanent loss of market share.", "source_ids": []}'
)

_GROUPS_A = {"new": ["AAA"], "further_fall": [], "new_results": [], "safety_net": [], "skipped": []}


print("=" * 70)
print("PART A: gems collect+submit in the same nightly run")
print("=" * 70)

# -- A1: a batch that finishes this run gets ingested AND a NEW batch
#    is submitted in the SAME call - the exact root-cause scenario
#    (1 Jan batch ingested, 2 Jan batch never submitted). -------------
with mock.patch.object(cgai, "_refresh_classification", return_value=_GROUPS_A), \
     mock.patch.object(cgai, "build_cycle_context", side_effect=lambda t, **kw: _fake_ctx(t)), \
     mock.patch("anthropic.Anthropic") as MockClient, \
     mock.patch("anthropic.types.message_create_params.MessageCreateParamsNonStreaming",
                side_effect=lambda **kw: kw), \
     mock.patch("anthropic.types.messages.batch_create_params.Request",
                side_effect=lambda **kw: kw):
    instance = MockClient.return_value
    instance.with_options.return_value.messages.batches.create.return_value = mock.Mock(
        id="msgbatch_day1")
    _day1_id = cgai.submit_batch()
check("[A1 setup] day 1's batch was submitted", _day1_id == "msgbatch_day1")
_day1_state = cgstore.get_batch_state()
_day1_ids = list(_day1_state["contexts"].keys())

with mock.patch.object(cgai, "_refresh_classification", return_value=_GROUPS_A), \
     mock.patch.object(cgai, "build_cycle_context", side_effect=lambda t, **kw: _fake_ctx(t)), \
     mock.patch("anthropic.Anthropic") as MockClient2, \
     mock.patch("anthropic.types.message_create_params.MessageCreateParamsNonStreaming",
                side_effect=lambda **kw: kw), \
     mock.patch("anthropic.types.messages.batch_create_params.Request",
                side_effect=lambda **kw: kw):
    instance2 = MockClient2.return_value
    instance2.with_options.return_value.messages.batches.retrieve.return_value = mock.Mock(
        processing_status="ended")
    instance2.with_options.return_value.messages.batches.results.return_value = iter(
        [_batch_result(cid, _GOOD_JSON) for cid in _day1_ids])
    instance2.with_options.return_value.messages.batches.create.return_value = mock.Mock(
        id="msgbatch_day2")
    _result_day2 = cgai.run_nightly_ai_job()

check("[A1a] day 1's batch was polled and ingested (1 ok, 0 failed) in this same call",
      _result_day2["polled"] is not None and _result_day2["polled"].get("ingested") == 1
      and _result_day2["polled"].get("failed") == 0)
check("[A1b] a NEW batch (day 2) was ALSO submitted in this SAME call - the actual fix "
      "(the old code returned right after polling and never reached this)",
      _result_day2["submitted"] == "msgbatch_day2")
check("[A1c] the store now holds day 2's batch state (a real new submission happened, "
      "not just a non-None return value)",
      cgstore.get_batch_state() is not None
      and cgstore.get_batch_state()["batch_id"] == "msgbatch_day2")

# -- A2: a batch still running this tick -> no submit (one-in-flight
#    rule unchanged). ---------------------------------------------------
with mock.patch("anthropic.Anthropic") as MockClient3:
    instance3 = MockClient3.return_value
    instance3.with_options.return_value.messages.batches.retrieve.return_value = mock.Mock(
        processing_status="in_progress")
    _result_running = cgai.run_nightly_ai_job()
check("[A2a] a still-running batch is reported as such by the poll phase",
      _result_running["polled"] is not None and _result_running["polled"].get("status") == "in_progress")
check("[A2b] NO new batch was submitted while one is still in flight",
      _result_running["submitted"] is None)
check("[A2c] the in-flight batch's own state is untouched (never cleared mid-flight)",
      cgstore.get_batch_state() is not None
      and cgstore.get_batch_state()["batch_id"] == "msgbatch_day2")

# Clear state for the next scenarios.
cgstore.clear_batch_state()

# -- A3: CYCLICAL_GEMS_AI_LIVE off -> zero calls of any kind. ----------
with mock.patch.dict(os.environ, {"CYCLICAL_GEMS_AI_LIVE": "0"}), \
     mock.patch("anthropic.Anthropic") as MockClient4:
    _result_off = cgai.run_nightly_ai_job()
check("[A3a] AI-off: poll makes no anthropic call (no batch state, returns None immediately)",
      _result_off["polled"] is None)
check("[A3b] AI-off: submit makes no anthropic call either",
      _result_off["submitted"] is None)
check("[A3c] AI-off: the anthropic client itself was never even constructed",
      MockClient4.call_count == 0)

# -- A4: monthly cap reached -> no submit. -----------------------------
with mock.patch.object(cgai, "under_monthly_cap", return_value=False), \
     mock.patch.object(cgai, "_refresh_classification", return_value=_GROUPS_A), \
     mock.patch("anthropic.Anthropic") as MockClient5:
    _result_cap = cgai.run_nightly_ai_job()
check("[A4a] cap reached: no new batch submitted",
      _result_cap["submitted"] is None)
check("[A4b] cap reached: the anthropic client was never constructed for a submit attempt",
      MockClient5.call_count == 0)

# -- A5: the $2/month cap, MAX_COMPANIES_PER_RUN, the AI_LIVE gate and
#    the one-in-flight rule are themselves unchanged (still the exact
#    same constants/functions this task's own hard lock names). ------
check("[A5a] MAX_COMPANIES_PER_RUN is unchanged at 20 (the top-20 cap itself)",
      cgai.MAX_COMPANIES_PER_RUN == 20)
check("[A5b] submit_batch() still has its own one-in-flight guard (reused unconditionally by "
      "run_nightly_ai_job(), never duplicated)",
      "store.get_batch_state() is not None" in __import__("inspect").getsource(cgai.submit_batch))


print("=" * 70)
print("PART B1: driver_engine - hyphen-in-word vs minus sign")
print("=" * 70)

_ok, _reason = de.find_invented_number_in_texts(["the 3-of-5 FCF-positive record"], [5.0, 3.0])
check("[B1a] REX: 'the 3-of-5 FCF-positive record' is ACCEPTED (the hyphen in 'of-5' is "
      "word-hyphenation, not a minus sign)", _ok)

_ok, _reason = de.find_invented_number_in_texts(
    ["the gap between its -50.9% and the peers' +8.8%"], [50.9, 8.8])
check("[B1b] UPS: '-50.9%' is ACCEPTED when 50.9 is in the prompt (sign-insensitive match)", _ok)

_ok, _reason = de.find_invented_number_in_texts(["roughly 42-point gap to peers"], [10.0, 20.0])
check("[B1c] TTAM: '42' with no 42 anywhere in the prompt is still REJECTED (the AI's own "
      "subtraction is a genuine invented number)", not _ok and "42" in _reason)

_ok, _reason = de.find_invented_number_in_texts(["-12.5% decline recorded"], [12.5])
check("[B1d] a '-' at the very start of the text is still read as a minus sign", _ok)

_ok, _reason = de.find_invented_number_in_texts(["a drop (-3.4%) recorded"], [3.4])
check("[B1e] a '-' right after '(' is still read as a minus sign", _ok)

_allowed_numbers, _allowed_scaled = de.allowed_numbers_and_scaled(
    "headline: $1.75 billion senior term loan", "some user text")
_ok, _reason = de.find_invented_number_in_texts(
    ["the company secured a $1.75bn term loan"], _allowed_numbers, _allowed_scaled)
check("[B1f] TASK 139's own CPRT case ($1.75bn) is still ACCEPTED - this fix didn't regress it",
      _ok)

_ok, _reason = de.find_invented_number_in_texts(["revenue grew 99.9% unexpectedly"], [5.0])
check("[B1g] a genuinely invented number is still REJECTED", not _ok and "99.9" in _reason)


print("=" * 70)
print("PART B2: gems - own validator rebuilt on the shared function")
print("=" * 70)

_src = __import__("inspect").getsource(cgai._validate_no_invented_numbers)
check("[B2a] gems' own validator delegates to driver_engine.find_invented_number_in_texts "
      "(no second copy of the scan loop)",
      "driver_engine.find_invented_number_in_texts(" in _src)
check("[B2b] gems' own _TIME_SPAN_RE masking is kept (watch_signals timing phrases)",
      "driver_engine._TIME_SPAN_RE" in _src)

_gems_ai_output = {"what_turns_the_cycle": "the 3-of-5 FCF-positive record",
                    "peer_comparison": "", "what_would_be_structural": "", "watch_signals": []}
_ok, _reason = cgai._validate_no_invented_numbers(_gems_ai_output, [5.0, 3.0])
check("[B2c] REX's own exact wording, run through gems' rebuilt validator, is ACCEPTED", _ok)

_gems_ai_output2 = {"what_turns_the_cycle": "",
                    "peer_comparison": "the gap between its -50.9% and the peers' +8.8%",
                    "what_would_be_structural": "", "watch_signals": []}
_ok, _reason = cgai._validate_no_invented_numbers(_gems_ai_output2, [50.9, 8.8])
check("[B2d] UPS's own exact wording, run through gems' rebuilt validator, is ACCEPTED", _ok)

_ctx_src = __import__("inspect").getsource(cgai.build_cycle_context)
check("[B2e] build_cycle_context() now builds allowed_scaled_values via "
      "driver_engine.allowed_numbers_and_scaled() - gems gets the TASK 139 unit-aware check too",
      "driver_engine.allowed_numbers_and_scaled(" in _ctx_src)

_gems_rejected_output = {"what_turns_the_cycle": "revenue grew 99.9% unexpectedly",
                          "peer_comparison": "", "what_would_be_structural": "", "watch_signals": []}
_logged = []
with mock.patch.object(cgai, "_refresh_classification", return_value=_GROUPS_A):
    _ok, _ai_out, _reason = cgai._ingest_ai_text(
        "AAA", _fake_ctx("AAA"), '{"verdict": "cyclical", "confidence": "low", '
        '"what_turns_the_cycle": "revenue grew 99.9% unexpectedly", '
        '"peer_comparison": "In line with sector peers.", '
        '"watch_signals": ["Inventory levels normalise"], '
        '"what_would_be_structural": "A permanent loss of market share.", "source_ids": []}',
        0.001, log=lambda m: _logged.append(m))
check("[B2f] a genuinely invented number is rejected via the real ingest path",
      not _ok and "invented number" in (_reason or ""))
check("[B2g] gems' own rejection log line now includes the closest-headline-match diagnostic "
      "(even if 'none found', since this fixture's ctx has no headlines)",
      any("rejected:" in m and "closest headline match" in m for m in _logged))


print("=" * 70)
print("PART B3: industries - already delegates to the shared validator")
print("=" * 70)

_validate_src = __import__("inspect").getsource(iae.validate_explanation)
check("[B3a] industries_ai_engine.validate_explanation() already calls "
      "driver_engine.validate_no_invented_numbers() directly (never a hand-rolled loop) - "
      "this fix reaches it with zero code changes needed there",
      "driver_engine.validate_no_invented_numbers(" in _validate_src)

_ok, _reason = de.validate_no_invented_numbers(
    {"summary": "the 3-of-5 FCF-positive record", "what_changed": "", "card_tailwind": "x",
     "card_headwind": "x", "what_would_change": ["a"]}, [5.0, 3.0])
check("[B3b] industries' own entry point (driver_engine.validate_no_invented_numbers) "
      "correctly accepts REX's own wording too", _ok)

_ingest_src = __import__("inspect").getsource(iae._ingest_ai_text) if hasattr(iae, "_ingest_ai_text") else ""
check("[B3c] industries' own rejection log line includes the closest-headline-match diagnostic",
      "driver_engine.closest_headline_match(" in __import__("inspect").getsource(iae))


print("=" * 70)
print("PART B4: closest_headline_match moved to driver_engine, V1 reuses it")
print("=" * 70)

_headlines = [{"id": "h1", "title": "Company secures $1.75 billion term loan"},
              {"id": "h2", "title": "Unrelated news here"}]
_diag = de.closest_headline_match("invented number: 1.75 (in: \"test sentence\")", _headlines)
check("[B4a] driver_engine.closest_headline_match() finds the right headline",
      _diag == " - closest headline match: [h1] Company secures $1.75 billion term loan")
check("[B4b] V1's own _closest_headline_match() is now a thin wrapper around the shared "
      "function (no second copy)",
      "driver_engine.closest_headline_match(" in __import__("inspect").getsource(tsae._closest_headline_match))
check("[B4c] V1's thin wrapper still produces the identical result",
      tsae._closest_headline_match("invented number: 1.75 (in: \"test sentence\")", _headlines) == _diag)
check("[B4d] a non-number rejection (shape/source-id) still returns '' - unchanged",
      de.closest_headline_match("invented source id: abc", _headlines) == "")
check("[B4e] no headline with any number at all -> 'none found', never a crash",
      de.closest_headline_match("invented number: 99.9 (in: \"x\")",
                                 [{"id": "h1", "title": "no numbers here"}])
      == " - closest headline match: none found")


print("=" * 70)
print("PART B5: hard lock - portfolio watchdog's own validator untouched")
print("=" * 70)

import subprocess  # noqa: E402

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_THIS_DIR)
_diff = subprocess.run(
    ["git", "diff", "--stat", "origin/main", "--", "portfolio_watchdog_engine.py"],
    cwd=_REPO_ROOT, capture_output=True, text=True, check=True,
).stdout.strip()
check("[B5a] portfolio_watchdog_engine.py (its own _BARE_NUMBER_RE) has zero diff vs main",
      _diff == "")


print()
print("=" * 70)
print(f"TASK 142 RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
if failed:
    sys.exit(1)
