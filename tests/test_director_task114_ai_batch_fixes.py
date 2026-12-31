"""
TASK 114 (Director-directed, URGENT, 25 Dec 2026) - three live AI-batch
failures found in production logs on 21+25 Dec:
  1. Commodities/Industries/Temporary setback batches rejected by the
     API (every result "errored") - missing additionalProperties:false
     on every object in their output_config json_schema. Also: log the
     real error type/message on a non-succeeded result, everywhere.
  2. Temporary setback batch submission failed outright - custom_id=
     ticker breaks the API's own pattern for a ticker with a dot (CSL.AX).
  3. Temporary setback Step 2 exceeded its 900s hard timeout - headlines
     for all 113 passers were fetched one at a time before submitting.

No check threshold, score, ranking, Top 200 rule, or public page changes
anywhere in this task.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task114_ai_batch_fixes.py
"""
import os
import subprocess
import sys
import tempfile
import time
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task114_test_")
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


import ai_client
import commodities_config as cc
import commodities_engine as ce
import commodities_store as cs
import driver_engine
import industries_ai_engine as ia
import industries_config as ic
import industries_store as istore
import temp_setback_ai_engine as tsa
import temp_setback_store as tss
import temp_setback_v2_ai_engine as tsv2
import top100_engine as t100

_repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ======================================================================
# PART 1: additionalProperties:false on EVERY object in every output_
# config schema in the repo - a generic walker, not a hand-picked list
# of fields, so a schema added later is covered automatically.
# ======================================================================
print("PART 1: additionalProperties:false audit, every schema, every object")


def _walk_schema_objects(schema, path=""):
    """Yield (path, node) for every dict node that is itself a
    'type':'object' schema - recurses into every dict/list value."""
    if isinstance(schema, dict):
        if schema.get("type") == "object":
            yield path, schema
        for key, value in schema.items():
            yield from _walk_schema_objects(value, f"{path}.{key}")
    elif isinstance(schema, list):
        for i, item in enumerate(schema):
            yield from _walk_schema_objects(item, f"{path}[{i}]")


_ALL_SCHEMAS = {
    "commodities": ce._RESPONSE_SCHEMA,
    "industries": ia._RESPONSE_SCHEMA,
    "temp_setback": tsa._RESPONSE_SCHEMA,
    # TASK 115B (Director-directed, 25 Dec 2026, Part B, deliberate/
    # documented addition - not a silent gap): "Temporary setback V2"'s
    # own, separate schema (temp_setback_v2_ai_engine.py) - a brand
    # new output_config call site this audit's own generic walker
    # picks up automatically, same as every schema already here.
    "temp_setback_v2": tsv2._RESPONSE_SCHEMA,
    "top100 (schema_mode=legacy)": t100._response_schema(schema_mode="legacy"),
    "top100 (schema_mode=ticker_first)": t100._response_schema(schema_mode="ticker_first"),
}

for name, schema in _ALL_SCHEMAS.items():
    violations = [p for p, node in _walk_schema_objects(schema) if node.get("additionalProperties") is not False]
    check(f"[1] {name}: every 'type':'object' node has additionalProperties:false "
          f"(violations: {violations})",
          not violations)

# Guard against a FUTURE schema anywhere in the repo skipping this -
# every output_config usage in the repo was exactly four call sites at
# TASK 114 (grepped once, pinned here so a NEW one silently appearing
# without this test file being updated is itself a finding, not a
# silent gap). TASK 115B (Director-directed, 25 Dec 2026, Part B,
# deliberate/documented update, not a silent workaround) added a
# genuine fifth: temp_setback_v2_ai_engine.py's own new schema, now
# itself included in _ALL_SCHEMAS above and covered by this same
# audit. TASK 119 (Director-directed, urgent, 26 Dec 2026, item 4,
# ALSO deliberate/documented) adds two more: ai_client.py itself (the
# new optional output_schema param on ask(), which forwards it to
# output_config - the plumbing, not a schema definition of its own)
# and cyclical_gems_ai_engine.py (its admin as-of path now passes its
# own _RESPONSE_SCHEMA too, AND its batch submission's own pre-
# existing bug - a non-existent "response_format" field - was fixed to
# use this same real output_config shape) - the count below is updated
# to 7 to match, not loosened to "at least 5".
_grep = subprocess.run(
    ["grep", "-rl", "output_config", "--include=*.py", "."],
    cwd=_repo_root, capture_output=True, text=True,
)
_output_config_files = {
    f.strip() for f in _grep.stdout.splitlines()
    if not f.strip().startswith("./tests/")
}
check(f"[1-inventory] output_config appears in exactly the 7 known files - got {_output_config_files}",
      _output_config_files == {
          "./commodities_engine.py", "./industries_ai_engine.py",
          "./temp_setback_ai_engine.py", "./temp_setback_v2_ai_engine.py", "./top100_engine.py",
          "./ai_client.py", "./cyclical_gems_ai_engine.py",
      })


# ======================================================================
# PART 2: real error type/message logged on a non-succeeded batch
# result, for commodities, industries, and temp_setback (top100 already
# had this - see its own _serialize_batch_result_error()/
# _batch_result_error_type(), untouched by this task).
# ======================================================================
print("PART 2: real error type/message logged, not just 'errored'")


class _FakeInnerError:
    def __init__(self, type_, message):
        self.type = type_
        self.message = message


class _FakeErrorResponse:
    """Mimics the real Anthropic SDK shape: the outer wrapper's own
    .type is always the literal 'error', with no .model_dump_json() -
    forces serialize_batch_result_error() down its json.dumps(default=
    str) fallback, same as a real un-mocked pydantic model would hit if
    this test used repr() instead; either way the INNER .error.type/
    .message must appear in the final logged string."""
    def __init__(self, inner):
        self.type = "error"
        self.error = inner

    def __repr__(self):
        return f"_FakeErrorResponse(type={self.error.type!r}, message={self.error.message!r})"


_inner = _FakeInnerError("invalid_request_error", "Schemas contains too many parameters")
_fake_error_response = _FakeErrorResponse(_inner)

check("[2a] ai_client.batch_result_error_type() reads the INNER .error.type, not the outer 'error'",
      ai_client.batch_result_error_type(_fake_error_response) == "invalid_request_error")
check("[2b] ai_client.batch_result_error_type(None) -> 'unknown', never a crash",
      ai_client.batch_result_error_type(None) == "unknown")
_detail = ai_client.serialize_batch_result_error(_fake_error_response)
check(f"[2c] ai_client.serialize_batch_result_error() includes the real message text - got {_detail!r}",
      "Schemas contains too many parameters" in _detail)
check("[2d] serialize_batch_result_error(None) -> 'null', never a crash",
      ai_client.serialize_batch_result_error(None) == "null")


def _batch_result(custom_id, succeeded=True, text="", error_response=None, input_tokens=1000, output_tokens=500):
    if succeeded:
        content_block = mock.Mock(type="text", text=text)
        usage = mock.Mock(input_tokens=input_tokens, output_tokens=output_tokens)
        message = mock.Mock(content=[content_block], usage=usage, stop_reason="end_turn")
        result = mock.Mock(type="succeeded", message=message, error=None)
    else:
        result = mock.Mock(type="errored", error=error_response)
    return mock.Mock(custom_id=custom_id, result=result)


os.environ["COMMODITIES_AI_LIVE"] = "1"
cs.save_prices("gold", "GC=F", False,
                [f"2026-{(i // 4) + 1:02d}-{(i % 4) * 7 + 1:02d}" for i in range(60)],
                [2600.0 + i for i in range(60)], "2026-12-18", 2660.0)
cs.save_batch_state("msgbatch_task114_commodities", {
    "gold": {"commodity": {"key": "gold", "name": "Gold", "unit": "oz"},
             "stats": {"available": False}, "label_state": {}, "drivers": [],
             "allowed_numbers": [], "allowed_source_ids": [], "headlines": [],
             "refresh_kind": "scheduled"},
})
with mock.patch.object(ce.ai_usage_store, "record_usage"), \
     mock.patch("anthropic.Anthropic") as MockClient:
    instance = MockClient.return_value
    instance.messages.batches.retrieve.return_value = mock.Mock(processing_status="ended")
    instance.messages.batches.results.return_value = iter(
        [_batch_result("gold", succeeded=False, error_response=_fake_error_response)])
    ce.poll_and_ingest_commodities_batch(log=lambda *a, **k: None)
_run = cs.last_refresh_run("gold")
check(f"[2e] commodities: a non-succeeded result's logged/stored error carries the real type and "
      f"message, not just the bare result type - got {_run['error']!r}",
      "invalid_request_error" in _run["error"] and "Schemas contains too many parameters" in _run["error"])

os.environ["INDUSTRIES_AI_LIVE"] = "1"
istore.save_batch_state("msgbatch_task114_industries", {
    "semiconductors": {"industry": {"key": "semiconductors", "name": "Semiconductors"},
                        "drivers": [], "allowed_numbers": [], "allowed_source_ids": [],
                        "headlines": [], "labels_by_universe": {}},
})
with mock.patch.object(ia.ai_usage_store, "record_usage"), \
     mock.patch("anthropic.Anthropic") as MockClient:
    instance = MockClient.return_value
    instance.messages.batches.retrieve.return_value = mock.Mock(processing_status="ended")
    instance.messages.batches.results.return_value = iter(
        [_batch_result("semiconductors", succeeded=False, error_response=_fake_error_response)])
    ia.poll_and_ingest_industries_batch(log=lambda *a, **k: None)
_irun = istore.last_refresh_run("semiconductors")
check(f"[2f] industries: same real-error fix - got {_irun['error']!r}",
      "invalid_request_error" in _irun["error"] and "Schemas contains too many parameters" in _irun["error"])


# ======================================================================
# PART 3: custom_id safety - temp_setback's own ticker-as-custom_id bug,
# plus an audit confirming commodities/industries never can hit it
# (their own "key" fields are config-defined, fixed, plain [a-z_]+
# strings - never arbitrary/user-sourced), and top100 already uses a
# safe synthetic id (unchanged by this task).
# ======================================================================
print("PART 3: custom_id safety")

import re as _re
_CUSTOM_ID_RE = _re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

_UNSAFE_TICKERS = ["CSL.AX", "BRK-B", "^GSPC", "7203.T", "X" * 70]
check(f"[3a] the test's own fixture tickers genuinely violate the API's custom_id pattern "
      f"(proving this is a real bug, not a theoretical one) - "
      f"{[t for t in _UNSAFE_TICKERS if not _CUSTOM_ID_RE.match(t)]}",
      all(not _CUSTOM_ID_RE.match(t) for t in _UNSAFE_TICKERS if t != "BRK-B"))
# BRK-B is itself already safe (no dot/caret) - included because the
# Director's own test list named it; kept in the mix to prove a SAFE
# ticker is handled identically to an unsafe one (no special-casing).
check("[3a-brkb] BRK-B happens to already match the safe pattern on its own",
      bool(_CUSTOM_ID_RE.match("BRK-B")))

tss.save_universe([
    {"ticker": t, "company_name": f"Company {i}", "source_tabs": ["top200_pool"]}
    for i, t in enumerate(_UNSAFE_TICKERS)
])
for t in _UNSAFE_TICKERS:
    tss.save_check_result(t, {"overall": "pass", "checks": {
        "price_fall": {"detail": "", "fall_from_3y_high_pct": 30, "fall_from_1y_high_pct": 20, "price_date": "2026-12-01"},
        "still_profitable": {"detail": ""}, "good_growth": {"detail": ""},
        "margins_intact": {"detail": ""}, "sound_finances": {"detail": ""}, "enough_history": {"detail": ""},
    }})

os.environ["TEMP_SETBACK_AI_LIVE"] = "1"
with mock.patch.object(tsa, "fetch_company_headlines_with_stats", return_value=([], {})), \
     mock.patch("anthropic.Anthropic") as MockClient, \
     mock.patch("anthropic.types.message_create_params.MessageCreateParamsNonStreaming",
                side_effect=lambda **kw: kw), \
     mock.patch("anthropic.types.messages.batch_create_params.Request",
                side_effect=lambda **kw: kw):
    instance = MockClient.return_value
    instance.with_options.return_value.messages.batches.create.return_value = mock.Mock(
        id="msgbatch_task114_ids")
    batch_id = tsa.submit_temp_setback_batch(log=lambda *a, **k: None)

check("[3b] submit_temp_setback_batch() with dotted/caret/70-char tickers submits without raising",
      batch_id == "msgbatch_task114_ids")
_state = tss.get_batch_state()
_ids = list(_state["contexts"].keys())
check(f"[3c] every generated custom_id matches the API's own required pattern - got {_ids}",
      all(_CUSTOM_ID_RE.match(cid) for cid in _ids))
check("[3d] every id is unique (one per ticker, no collisions)",
      len(_ids) == len(set(_ids)) == len(_UNSAFE_TICKERS))
_mapped_back_tickers = {ctx["ticker"] for ctx in _state["contexts"].values()}
check(f"[3e] every id maps back to its real ticker via the stored context - got {_mapped_back_tickers}",
      _mapped_back_tickers == set(_UNSAFE_TICKERS))

with mock.patch.object(tsa.ai_usage_store, "record_usage"), \
     mock.patch("anthropic.Anthropic") as MockClient:
    instance = MockClient.return_value
    instance.messages.batches.retrieve.return_value = mock.Mock(processing_status="ended")
    _good_ts_json = (
        '{"judged_lasting": false, "cause_type": "market_fear", '
        '"cause_sentence": "Market fear.", "why_temporary": "No real change.", '
        '"what_would_make_permanent": "A real earnings miss.", "source_ids": []}'
    )
    instance.messages.batches.results.return_value = iter(
        [_batch_result(cid, succeeded=True, text=_good_ts_json) for cid in _ids])
    poll_result = tsa.poll_and_ingest_temp_setback_batch(log=lambda *a, **k: None)
check(f"[3f] ingest resolves every safe id back to its REAL ticker (not the safe id itself) "
      f"in the ingested list - got {poll_result}",
      poll_result is not None and set(poll_result["ingested"]) == set(_UNSAFE_TICKERS))
for t in _UNSAFE_TICKERS:
    check(f"[3g] {t}: explanation actually saved under the real ticker, not under its safe id",
          tss.get_explanation(t) is not None and tss.get_explanation(t).get("cause_type") == "market_fear")

# Audit: commodities'/industries' own "key" fields can never hit this
# bug in the first place (fixed config, never arbitrary/user input).
_commodity_keys = [c["key"] for c in cc.COMMODITIES]
_industry_keys = [i["key"] for i in ic.INDUSTRIES]
check(f"[3h] every commodity key already matches the custom_id pattern - "
      f"violations: {[k for k in _commodity_keys if not _CUSTOM_ID_RE.match(k)]}",
      all(_CUSTOM_ID_RE.match(k) for k in _commodity_keys))
check(f"[3i] every industry key already matches the custom_id pattern - "
      f"violations: {[k for k in _industry_keys if not _CUSTOM_ID_RE.match(k)]}",
      all(_CUSTOM_ID_RE.match(k) for k in _industry_keys))
check("[3j] top100's own custom_id is already a safe synthetic id ('t100-<n>'), unchanged by this task",
      "custom_id = f\"t100-{i}\"" in open(os.path.join(_repo_root, "top100_engine.py")).read())


# ======================================================================
# PART 4: Step 2 - cap at 40, newest-passer-first then oldest-refresh
# ordering, deferred count, parallel headline fetch never blocks on one
# hung source.
# ======================================================================
print("PART 4: Step 2 due-selection cap + ordering + parallel headline fetch")

tss.clear_batch_state()
_all_tickers = [f"T{i}.AX" for i in range(113)]
tss.save_universe([
    {"ticker": t, "company_name": f"Company {i}", "source_tabs": ["top200_pool"]}
    for i, t in enumerate(_all_tickers)
])
_fixed_check = {"overall": "pass", "checks": {
    "price_fall": {"detail": "", "fall_from_3y_high_pct": 30, "fall_from_1y_high_pct": 20, "price_date": "2026-12-01"},
    "still_profitable": {"detail": ""}, "good_growth": {"detail": ""},
    "margins_intact": {"detail": ""}, "sound_finances": {"detail": ""}, "enough_history": {"detail": ""},
}}
for t in _all_tickers:
    tss.save_check_result(t, _fixed_check)
# None of these 113 has ever been attempted before (no explanation row
# at all, and none has a streak_started row from today either, since
# this fixture calls submit_temp_setback_batch() directly without Step
# 1 having run first) - TASK 108E's own _refresh_classification()
# falls every one of them into "safety_net" (last_good_at is None ->
# always due), none into "new"/"further_fall"/"new_results".
_groups = tsa._refresh_classification()
_due = _groups["new"] + _groups["further_fall"] + _groups["new_results"] + _groups["safety_net"]
check(f"[4a] all 113 never-attempted passers are due - got {len(_due)}", len(_due) == 113)
check(f"[4b] due list respects passed_step1_tickers() membership exactly - got set diff "
      f"{set(_due) ^ set(_all_tickers)}",
      set(_due) == set(_all_tickers))

with mock.patch.object(tsa, "fetch_company_headlines_with_stats", return_value=([], {})), \
     mock.patch("anthropic.Anthropic") as MockClient, \
     mock.patch("anthropic.types.message_create_params.MessageCreateParamsNonStreaming",
                side_effect=lambda **kw: kw), \
     mock.patch("anthropic.types.messages.batch_create_params.Request",
                side_effect=lambda **kw: kw):
    instance = MockClient.return_value
    instance.with_options.return_value.messages.batches.create.return_value = mock.Mock(
        id="msgbatch_task114_cap")
    _log_lines = []
    tsa.submit_temp_setback_batch(log=lambda m: _log_lines.append(m))

_submitted_tickers = {ctx["ticker"] for ctx in tss.get_batch_state()["contexts"].values()}
check(f"[4c] exactly 40 companies submitted this run (cap), not all 113 - got {len(_submitted_tickers)}",
      len(_submitted_tickers) == 40)
_step2_line = next((l for l in _log_lines if l.startswith("[temp_setback] Step 2:")), None)
# TASK 108E (25 Dec 2026) superseded this summary line with the event-
# driven "X new, Y new results, Z further fall, W safety net, V
# deferred, U skipped (no change)" format. All 113 new fixture tickers
# here land in "safety_net" (never attempted -> last_good_at is None,
# always due) and none in new/further_fall/new_results, since this
# fixture calls submit_temp_setback_batch() directly without Step 1's
# own nightly loop having run first to record today's streak. The 5
# _UNSAFE_TICKERS from PART 3 are STILL in the store too (save_
# universe()/save_check_result() are additive, never cleared between
# parts in this file) - they each got a successful explanation seconds
# ago in PART 3's own ingest, with no price/period-end on their fixture
# check result and no time elapsed since, so none of their triggers
# fire either: they land in "skipped (no change)", not "safety_net".
check(f"[4d] a 'Step 2: X new, Y new results, Z further fall, W safety net, V deferred, "
      f"U skipped' summary line was logged - got {_step2_line!r}",
      _step2_line == "[temp_setback] Step 2: 0 new, 0 new results, 0 further fall, "
                      "113 safety net, 0 insufficient re-check (0 fingerprint changed, 0 new results, "
                      "0 price fell, 0 days elapsed), 73 deferred, 5 skipped (no change)")

tss.clear_batch_state()


# TASK 108E (25 Dec 2026) superseded the old weekly-cadence ordering
# (never-attempted first, then oldest-attempt-first) with the event-
# driven safety-net group's own ordering: never-had-a-good-explanation
# sorts first (last_good_at is None - "older than any real date"),
# then oldest last_good_at first among the rest. Same shape as the old
# test, same ORD0-7 naming, now exercised via _refresh_classification().
tss.clear_batch_state()
import datetime as _dt
_now = _dt.datetime.now(_dt.timezone.utc)
_order_tickers = [f"ORD{i}.AX" for i in range(8)]
for t in _order_tickers:
    tss.save_check_result(t, _fixed_check)
# ORD0-ORD4: never attempted (last_good_at None). ORD5/6/7: a prior
# successful explanation 35/90/60 days ago respectively (all >=
# REFRESH_SAFETY_NET_DAYS=30, so all due again via the safety net).
_ages = {"ORD5.AX": 35, "ORD6.AX": 90, "ORD7.AX": 60}
for t, days_ago in _ages.items():
    tss.save_explanation_attempt(t, True, good_fields={
        "cause_type": "market_fear", "cause_sentence": "x", "why_temporary": "x",
        "what_would_make_permanent": "x", "source_ids": [], "cost_usd": 0.0,
    })
    # save_explanation_attempt stamps last_good_at=now - backdate it
    # directly via the store's own update so _refresh_classification()'s
    # real date math (not a mocked clock) is what's actually exercised.
    assert tss.get_explanation(t) is not None  # sanity: row exists
    _backdated = (_now - _dt.timedelta(days=days_ago)).isoformat()
    _conn = tss._conn()
    try:
        _conn.execute(
            "UPDATE temp_setback_explanations SET last_good_at = ? WHERE ticker = ?",
            (_backdated, t),
        )
        _conn.commit()
    finally:
        _conn.close()

_ord_groups = tsa._refresh_classification(now=_now)
_ordered = _ord_groups["safety_net"]
_never_attempted = [t for t in _order_tickers if t not in _ages]
check(f"[4e] never-attempted tickers sort before every already-attempted one - got {_ordered}",
      all(t in _ordered for t in _order_tickers)
      and all(_ordered.index(t) < _ordered.index("ORD5.AX") for t in _never_attempted)
      and all(_ordered.index(t) < _ordered.index("ORD6.AX") for t in _never_attempted)
      and all(_ordered.index(t) < _ordered.index("ORD7.AX") for t in _never_attempted))
check(f"[4f] among already-attempted tickers, oldest last_good_at (ORD6, 90d ago) comes before "
      f"ORD7 (60d ago) comes before ORD5 (35d ago) - got {_ordered}",
      _ordered.index("ORD6.AX") < _ordered.index("ORD7.AX") < _ordered.index("ORD5.AX"))

tss.clear_batch_state()


# TASK 122 (Director-directed, urgent, 27 Dec 2026): this block used to
# assert that a ticker whose fetch hangs past the per-ROUND timeout is
# EXCLUDED from the results dict - that round-based "whole round only
# gets HEADLINE_FETCH_TIMEOUT_SECONDS" design is the CONFIRMED root
# cause of live logs showing "40 of 40 batch-targeted ticker(s) dropped
# this run due to a headline timeout" every day (26/27 Dec 2026 - see
# TASK 122's own report). _fetch_headlines_parallel() is rewritten: a
# ticker is now NEVER dropped - a slow fetch ends up with zero
# headlines (still submitted - see TASK 122's own "insufficient_
# information" handling) rather than being excluded. This block now
# asserts THAT invariant instead - see tests/test_director_task122_
# live_ai_batch_fixes.py Part A2 for the fuller coverage (fast-sources-
# first, GDELT/NewsAPI conditional, the never-drop invariant under a
# shrunk test budget, insufficient_information end-to-end).
_fetch_tickers = [("SLOW.AX", "Slow Co"), ("FAST1.AX", "Fast 1"), ("FAST2.AX", "Fast 2")]
_fetch_log = []


def _stats_or_slow(ticker, name, now=None, deadline=None, log=print, use_drop_weeks=True):
    if ticker == "SLOW.AX":
        time.sleep(0.3)
        return [{"id": "h1", "title": "late", "date": "2026-12-01"}], {}
    return [{"id": "h1", "title": f"{ticker} headline", "date": "2026-12-01"}], {}


with mock.patch.object(tsa, "PER_TICKER_HEADLINE_BUDGET_SECONDS", 0.1), \
     mock.patch.object(tsa, "_OUTER_WAIT_SAFETY_CUSHION_SECONDS", 0.1), \
     mock.patch.object(tsa, "fetch_company_headlines_with_stats", side_effect=_stats_or_slow):
    _results, _stats = tsa._fetch_headlines_parallel(
        _fetch_tickers, now=_now, log=lambda m: _fetch_log.append(m))

check(f"[4g] a ticker is NEVER dropped from the results dict any more, even one whose own "
      f"fetch is the slowest - got {sorted(_results.keys())}",
      set(_results.keys()) == {"SLOW.AX", "FAST1.AX", "FAST2.AX"})
check("[4h] the fast tickers' real headlines still come through",
      len(_results.get("FAST1.AX") or []) == 1 and len(_results.get("FAST2.AX") or []) == 1)
check("[4i] the slow ticker still has SOME result (not dropped) - either its own headline or "
      "an empty list if the (shrunk, for this test) outer safety wait beat it",
      "SLOW.AX" in _results)


print(f"\nTASK 114 RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("ALL TASK 114 FIXTURES PASSED")
