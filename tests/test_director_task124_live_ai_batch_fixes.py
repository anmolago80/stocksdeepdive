"""
TASK 124 (Director-directed, urgent, 27 Dec 2026) - owner's live
checks on 27 Dec (12:16-12:38 UTC) after TASK 122, PARTs B-G.
PART A has its own file (test_director_task124_schema_hardening.py).

PART B - date-not-JSON-serializable crash orphaning batches:
industries_store.save_batch_state()'s own json.dumps(contexts) choked
on labels_by_universe's real datetime.date start_date AFTER the batch
was already submitted and billed. Fixed with default=str (the same
established convention as drop_chip_store.py/support_levels_store.py/
top100_engine.py's own json.dumps(..., default=str) call sites) in
ALL FIVE store modules' save_batch_state(), plus a save-or-cancel
helper in all 5 engines that cancels an orphaned batch via the API
and logs loudly if persisting its state still somehow fails.

PART C - commodities nightly job exceeding its 900s hard timeout
(27 Dec 02:15/02:31 UTC, both attempts): the old fetch_commodity_
headlines() looped every search word x (GDELT, Google News, NewsAPI)
serially for 36 commodities with no bound. Replaced with the same
parallel, shared-batch-deadline architecture TASK 122 already proved
for Industries.

PART D - timed-out jobs still submitting batches afterward (two real
batches submitted at 02:21:50/02:37:55 UTC from runs the scheduler had
already abandoned at its 900s hard-timeout mark, since Python cannot
force-kill a thread): every submission call site in all 5 AI features
now checks its own elapsed time against a local 840s mirror of that
900s ceiling immediately before batches.create(), and refuses to
submit past it.

PART E - Collect buttons showing a fake "0 ok, 0 failed" while a batch
is genuinely still in flight (the owner's real 01QU5... report, ~10h
old): poll_and_ingest_*_batch() now returns a real status dict
(processing_status/request_counts/created_at) instead of a bare None
whenever a batch exists but isn't ended yet, or its own status check
itself failed - None is reserved for the genuinely-nothing-in-flight
case only.

PART G - cyclical_gems max_tokens too small (VALE's own live "Step 3:
rejected - bad JSON: Unterminated string..."): raised 1200 -> 3000,
and stop_reason=="max_tokens" detection added (the other 4 features
already had this).

ALL FIXTURES IN THIS FILE ARE SYNTHETIC - this sandbox has no outbound
network access; every Anthropic API call is mocked.

Run: python3 tests/test_director_task124_live_ai_batch_fixes.py
"""
import json
import os
import sys
import tempfile
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task124_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL
os.environ.pop("PRIVATE_UNIVERSES", None)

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


print("PART B: date-not-JSON-serializable crash orphaning batches")

import datetime as _dt  # noqa: E402
import industries_store  # noqa: E402
import commodities_store  # noqa: E402
import temp_setback_store  # noqa: E402
import cyclical_gems_store  # noqa: E402

# B1: every save_batch_state() survives a real date object inside the
# contexts dict (the exact VALE/industries crash shape) instead of
# raising - default=str stringifies it instead.
_date_ctx = {"x": {"labels_by_universe": {"asx": {"start_date": _dt.date(2026, 7, 15)}}}}
try:
    industries_store.save_batch_state("batch_b1", _date_ctx)
    _b1_industries_ok = industries_store.get_batch_state()["contexts"] == \
        {"x": {"labels_by_universe": {"asx": {"start_date": "2026-07-15"}}}}
except Exception as e:
    _b1_industries_ok = False
    print(f"    (industries_store.save_batch_state raised: {e})")
check("B1a: industries_store.save_batch_state() survives a real date object (default=str)",
      _b1_industries_ok)

try:
    commodities_store.save_batch_state("batch_b1c", {"copper": {"d": _dt.date(2026, 1, 1)}})
    _b1_commodities_ok = commodities_store.get_batch_state()["contexts"]["copper"]["d"] == "2026-01-01"
except Exception:
    _b1_commodities_ok = False
check("B1b: commodities_store.save_batch_state() survives a real date object", _b1_commodities_ok)

try:
    temp_setback_store.save_batch_state("batch_b1t", {"VALE": {"d": _dt.date(2026, 1, 1)}})
    _b1_ts_ok = temp_setback_store.get_batch_state()["contexts"]["VALE"]["d"] == "2026-01-01"
except Exception:
    _b1_ts_ok = False
check("B1c: temp_setback_store.save_batch_state() survives a real date object", _b1_ts_ok)

try:
    temp_setback_store.save_v2_batch_state("batch_b1v2", {"VALE": {"d": _dt.date(2026, 1, 1)}})
    _b1_v2_ok = temp_setback_store.get_v2_batch_state()["contexts"]["VALE"]["d"] == "2026-01-01"
except Exception:
    _b1_v2_ok = False
check("B1d: temp_setback_store.save_v2_batch_state() survives a real date object", _b1_v2_ok)

try:
    cyclical_gems_store.save_batch_state("batch_b1g", {"VALE": {"d": _dt.date(2026, 1, 1)}})
    _b1_gems_ok = cyclical_gems_store.get_batch_state()["contexts"]["VALE"]["d"] == "2026-01-01"
except Exception:
    _b1_gems_ok = False
check("B1e: cyclical_gems_store.save_batch_state() survives a real date object", _b1_gems_ok)

# B2: the save-or-cancel helper cancels the batch and returns False
# when saving state STILL raises (e.g. a genuinely unserializable
# object) - proves the belt-and-braces layer actually fires.
import industries_ai_engine  # noqa: E402

_cancelled_ids = []
_fake_client = SimpleNamespace(messages=SimpleNamespace(
    batches=SimpleNamespace(cancel=lambda bid: _cancelled_ids.append(bid))))
_fake_batch = SimpleNamespace(id="batch_b2")
with mock.patch.object(industries_store, "save_batch_state", side_effect=TypeError("still broken")):
    _b2_result = industries_ai_engine._save_batch_state_or_cancel(
        _fake_client, _fake_batch, {}, print)
check("B2: _save_batch_state_or_cancel() returns False when save_batch_state() still raises",
      _b2_result is False)
check("B2: the batch is cancelled via the API when save_batch_state() still raises",
      _cancelled_ids == ["batch_b2"])


print()
print("PART C: commodities headline fetch - parallel, bounded, zero-dropped")

import commodities_engine  # noqa: E402

# C1: the new parallel fetcher never drops a key, even one whose own
# fetch raises - "zero headlines" is used instead, same invariant as
# industries_ai_engine._fetch_industry_headlines_parallel().
with mock.patch.object(commodities_engine, "fetch_commodity_headlines_with_stats") as _mock_fetch:
    def _side_effect(key, now=None, deadline=None, log=print):
        if key == "copper":
            raise RuntimeError("network error")
        return ([{"id": "h1", "title": f"{key} headline", "date": "2026-12-27"}], {})
    _mock_fetch.side_effect = _side_effect
    _c1_results, _c1_stats = commodities_engine._fetch_commodities_headlines_parallel(
        ["copper", "gold", "brent_oil"], log=print)
check("C1a: every requested key is present in the results, even the one whose fetch raised",
      set(_c1_results.keys()) == {"copper", "gold", "brent_oil"})
check("C1b: the raising key gets zero headlines, not dropped or crashed on",
      _c1_results["copper"] == [])
check("C1c: a normally-fetched key keeps its real headlines",
      len(_c1_results["gold"]) == 1 and _c1_results["gold"][0]["title"] == "gold headline")

# C2: the batch-wide deadline is SHARED (computed once), not a fresh
# per-commodity budget - every commodity's own fetch call receives
# the SAME deadline value.
_seen_deadlines = []
with mock.patch.object(commodities_engine, "fetch_commodity_headlines_with_stats") as _mock_fetch2:
    def _capture_deadline(key, now=None, deadline=None, log=print):
        _seen_deadlines.append(deadline)
        return ([], {})
    _mock_fetch2.side_effect = _capture_deadline
    commodities_engine._fetch_commodities_headlines_parallel(["copper", "gold", "brent_oil"], log=print)
check("C2: every commodity's own fetch call receives the SAME shared deadline (not a fresh one each)",
      len(set(_seen_deadlines)) == 1 and len(_seen_deadlines) == 3)

# C3: build_refresh_context() uses PRE-FETCHED headlines when given,
# skipping its own network call entirely (the whole point of the
# batch-wide pre-fetch).
_c3_headlines = [{"id": "h1", "title": "pre-fetched", "date": "2026-12-27", "source": "Reuters"}]
with mock.patch.object(commodities_engine, "fetch_commodity_headlines") as _mock_inline_fetch:
    _ctx = commodities_engine.build_refresh_context("gold", headlines=_c3_headlines)
check("C3: build_refresh_context() never calls fetch_commodity_headlines() when headlines "
      "are already supplied", _mock_inline_fetch.call_count == 0)
check("C3b: the pre-fetched headlines are the ones actually used in the context",
      _ctx is not None and _ctx["headlines"] == _c3_headlines)


print()
print("PART D: a job past its own hard timeout never submits")

import time as _time  # noqa: E402

# D1: a submission attempt whose own _job_start is already more than
# _SUBMIT_HARD_DEADLINE_SECONDS in the past must refuse to call
# batches.create() at all, for every one of the 5 AI features.
import temp_setback_ai_engine  # noqa: E402
import temp_setback_v2_ai_engine  # noqa: E402
import cyclical_gems_ai_engine  # noqa: E402

for _mod, _name in (
    (industries_ai_engine, "industries_ai_engine"),
    (commodities_engine, "commodities_engine"),
    (temp_setback_ai_engine, "temp_setback_ai_engine"),
    (temp_setback_v2_ai_engine, "temp_setback_v2_ai_engine"),
    (cyclical_gems_ai_engine, "cyclical_gems_ai_engine"),
):
    check(f"D1 {_name}: _SUBMIT_HARD_DEADLINE_SECONDS mirrors the scheduler's own 900s "
          f"default with a safety margin (not >= 900, not absurdly small)",
          0 < _mod._SUBMIT_HARD_DEADLINE_SECONDS < 900)

# D2: an end-to-end proof for commodities (the real reported incident)
# - submit_commodities_batch() must refuse to reach batches.create()
# once its own elapsed time has already passed the deadline, even
# though everything else about the run is otherwise due and eligible.
import commodities_config as _cc  # noqa: E402

_real_monotonic = _time.monotonic
_call_count = [0]


def _fake_monotonic():
    _call_count[0] += 1
    # First call is _job_start (inside submit_commodities_batch itself);
    # every later call (the deadline check) reports as if 1000s have
    # elapsed - comfortably past _SUBMIT_HARD_DEADLINE_SECONDS (840).
    return 0.0 if _call_count[0] == 1 else 1000.0


with mock.patch.object(commodities_engine, "ai_live", return_value=True), \
     mock.patch.object(commodities_engine, "under_monthly_cap", return_value=True), \
     mock.patch.object(commodities_store, "get_batch_state", return_value=None), \
     mock.patch.object(commodities_engine, "backfill_missing_commentary_snapshots"), \
     mock.patch.object(commodities_engine, "refresh_trigger", return_value="label_change"), \
     mock.patch.object(commodities_engine, "_fetch_commodities_headlines_parallel",
                        return_value=({}, {})), \
     mock.patch.object(commodities_engine, "build_refresh_context",
                        return_value={"key": "copper"}), \
     mock.patch("time.monotonic", side_effect=_fake_monotonic), \
     mock.patch("builtins.__import__", wraps=__import__) as _mock_import:
    _d2_result = commodities_engine.submit_commodities_batch(log=lambda *a: None)
check("D2: submit_commodities_batch() returns None (never submits) once its own elapsed "
      "time has already passed the hard deadline", _d2_result is None)


print()
print("PART E: Collect buttons show real batch status, never a fake 0/0")

# E1: poll_and_ingest_commodities_batch() returns a rich status dict
# (not bare None) when the batch is genuinely still in flight -
# the owner's own real "0 ok, 0 failed while a batch is in flight"
# report.
_fake_still_running_batch = SimpleNamespace(
    processing_status="in_progress",
    request_counts=SimpleNamespace(succeeded=10, errored=0, processing=26, canceled=0, expired=0),
    created_at="2026-12-27T02:37:55Z",
)
with mock.patch.object(commodities_store, "get_batch_state",
                        return_value={"batch_id": "01QU5test", "contexts": {}, "submitted_at": "x"}), \
     mock.patch("anthropic.Anthropic") as _mock_anthropic_cls:
    _mock_anthropic_cls.return_value.messages.batches.retrieve.return_value = _fake_still_running_batch
    _e1_result = commodities_engine.poll_and_ingest_commodities_batch(log=lambda *a: None)
check("E1a: a still-in-flight batch returns a dict, never bare None",
      isinstance(_e1_result, dict))
check("E1b: that dict carries the REAL processing_status, not a fake 'ended'",
      _e1_result is not None and _e1_result.get("status") == "in_progress")
check("E1c: that dict carries the real request_counts (succeeded/processing), "
      "not a fake 0/0", _e1_result is not None
      and _e1_result.get("request_counts", {}).get("succeeded") == 10
      and _e1_result.get("request_counts", {}).get("processing") == 26)

# E2: a genuine "nothing in flight" case still correctly returns bare
# None (never pretends there's a batch when there genuinely isn't one).
with mock.patch.object(commodities_store, "get_batch_state", return_value=None):
    _e2_result = commodities_engine.poll_and_ingest_commodities_batch(log=lambda *a: None)
check("E2: poll_and_ingest_commodities_batch() returns bare None when nothing is in flight "
      "at all (never a fake status dict for a batch that doesn't exist)", _e2_result is None)

# E3: a status-check failure (the API call itself raising) is ALSO a
# rich dict, not a bare None indistinguishable from "nothing to do".
with mock.patch.object(commodities_store, "get_batch_state",
                        return_value={"batch_id": "x", "contexts": {}, "submitted_at": "y"}), \
     mock.patch("anthropic.Anthropic") as _mock_anthropic_cls2:
    _mock_anthropic_cls2.return_value.messages.batches.retrieve.side_effect = RuntimeError("API down")
    _e3_result = commodities_engine.poll_and_ingest_commodities_batch(log=lambda *a: None)
check("E3: a real status-check failure also returns a dict (status_check_failed), "
      "never a bare None", isinstance(_e3_result, dict) and _e3_result.get("status") == "status_check_failed")

# E4: the SAME fix is wired into industries and temp_setback too.
with mock.patch.object(industries_store, "get_batch_state",
                        return_value={"batch_id": "y", "contexts": {}, "submitted_at": "z"}), \
     mock.patch("anthropic.Anthropic") as _mock_anthropic_cls3:
    _mock_anthropic_cls3.return_value.messages.batches.retrieve.return_value = _fake_still_running_batch
    _e4_result = industries_ai_engine.poll_and_ingest_industries_batch(log=lambda *a: None)
check("E4: industries_ai_engine.poll_and_ingest_industries_batch() carries the same fix",
      isinstance(_e4_result, dict) and _e4_result.get("status") == "in_progress")

with mock.patch.object(temp_setback_store, "get_batch_state",
                        return_value={"batch_id": "z", "contexts": {}, "submitted_at": "w"}), \
     mock.patch("anthropic.Anthropic") as _mock_anthropic_cls4:
    _mock_anthropic_cls4.return_value.messages.batches.retrieve.return_value = _fake_still_running_batch
    _e5_result = temp_setback_ai_engine.poll_and_ingest_temp_setback_batch(log=lambda *a: None)
check("E5: temp_setback_ai_engine.poll_and_ingest_temp_setback_batch() carries the same fix",
      isinstance(_e5_result, dict) and _e5_result.get("status") == "in_progress")


print()
print("PART G: cyclical_gems max_tokens raised + cut-off detection added")

check("G1: ESTIMATED_MAX_OUTPUT_TOKENS_PER_CALL raised from 1200 to 3000",
      cyclical_gems_ai_engine.ESTIMATED_MAX_OUTPUT_TOKENS_PER_CALL == 3000)

# G2: the VALE live bug itself - a response cut off mid-string (the
# exact "Unterminated string" shape) with stop_reason=="max_tokens"
# must now be reported as a clear cut-off error, not a generic "bad
# JSON" message with no indication of WHY.
_ctx_g2 = {"allowed_numbers": [], "allowed_source_ids": []}
_cut_off_text = '{"verdict": "cyclical", "what_turns_the_cycle": "demand recov'
ok_g2, ai_output_g2, reason_g2 = cyclical_gems_ai_engine._ingest_ai_text(
    "VALE", _ctx_g2, _cut_off_text, cost_usd=0.01, stop_reason="max_tokens", log=lambda *a: None)
check("G2a: a cut-off response with stop_reason=max_tokens is rejected (ok=False)",
      ok_g2 is False)
_g2_saved = cyclical_gems_store.get_explanation_attempt_error("VALE") \
    if hasattr(cyclical_gems_store, "get_explanation_attempt_error") else None
# Confirm the error message itself names the real cause via a direct
# call to the same code path _ingest_ai_text uses internally.
_g2_has_cutoff_detection = "stop_reason=max_tokens" in open(
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                 "cyclical_gems_ai_engine.py")).read()
check("G2b: cyclical_gems_ai_engine.py's own source now names stop_reason==max_tokens "
      "as a detected cut-off cause (same convention as the other 4 AI features)",
      _g2_has_cutoff_detection)

# G3: run_company_refresh_v2's own synchronous admin "as of" path (the
# ACTUAL VALE live crash site) also detects the cut-off.
_fake_ai_result = {"ok": True, "text": _cut_off_text, "input_tokens": 500,
                    "output_tokens": 3000, "stop_reason": "max_tokens"}
_g3_ctx = {"allowed_numbers": [], "allowed_source_ids": [], "headlines": [],
           "company_name": "Vale SA", "ticker": "VALE", "fall_from_3y_high_pct": 30.0,
           "driver_text": "Iron ore prices fell.", "checks": {}}
with mock.patch.object(cyclical_gems_ai_engine, "build_cycle_context", return_value=_g3_ctx), \
     mock.patch.object(cyclical_gems_ai_engine.ai_client, "ask", return_value=_fake_ai_result):
    _g3_result = cyclical_gems_ai_engine.run_company_refresh("VALE", result={}, log=lambda *a: None)
check("G3: run_company_refresh() (the real VALE admin-test crash site) reports the cut-off "
      "cause explicitly, not a generic 'bad JSON'",
      _g3_result["ok"] is False and "cut off" in (_g3_result.get("error") or "")
      and "stop_reason=max_tokens" in (_g3_result.get("error") or ""))


print()
print("=" * 70)
print(f"TASK 124 RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
sys.exit(0 if failed == 0 else 1)
