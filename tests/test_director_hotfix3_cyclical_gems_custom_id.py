"""
HOTFIX 3 (Director-directed, owner-approved, 31 Dec 2026) - cyclical
gems AI had never once run as a batch (confirmed in Railway logs 31
Dec 02:20:36 UTC: "[cyclical_gems] batch submission failed: 400
requests.1.custom_id: String should match pattern
'^[a-zA-Z0-9_-]{1,64}$'"). Root cause: cyclical_gems_ai_engine.py's
own submit_batch() used Request(custom_id=ticker, ...) directly -
tickers with a dot (BHP.AX, RIO.L, VALE3.SA) break that pattern, and
the WHOLE batch submission is rejected, not just that one request -
so every gems card showed "Assessment pending" forever.

Same bug, same fix TASK 114 already applied to temp_setback_ai_
engine.py's own submit_temp_setback_batch(): index-based safe ids
("gem-0", "gem-1", ...), never derived from the ticker itself, stored
in the batch state's own contexts dict (keyed by the safe id, each
value carrying the real ticker) - mapped back to the real ticker on
ingest via ctx["ticker"], never from custom_id itself.

Audit of every OTHER batch submitter in the codebase (per the
Director's own "check every other batch submitter" instruction),
confirmed via direct source inspection - none of them has this bug:
  - commodities_engine.py / industries_ai_engine.py: custom_id is a
    commodity/industry "key" field - a fixed, config-defined
    lowercase-plus-underscore slug (e.g. "gold", "hardware_
    electronics"), never arbitrary/user-sourced, so it can never
    contain a character outside the safe pattern. Confirmed
    programmatically below (every key in commodities_config.py/
    industries_config.py matches the pattern).
  - temp_setback_ai_engine.py: already fixed by TASK 114 (ts-{i}).
  - temp_setback_v2_ai_engine.py: already uses index-based ids
    (tsv2-{i}), same TASK 114-style pattern, confirmed by source
    inspection.
  - top100_engine.py: already uses an index-based id (t100-{i}),
    confirmed by source inspection (same check TASK 114's own test
    already made).
  - portfolio_watchdog_engine.py ("watchdog thesis"): never calls the
    Batch API at all (no "batches"/"custom_id" reference anywhere in
    the file) - it only ever makes synchronous ai_client calls, so
    this bug class does not apply to it.

All fixtures are synthetic. No outbound network - every anthropic
call below is mocked.

Run: python3 tests/test_director_hotfix3_cyclical_gems_custom_id.py
"""
import os
import re
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_TESTVOL = tempfile.mkdtemp(prefix="hotfix3_test_")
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


import commodities_config as cc  # noqa: E402
import cyclical_gems_ai_engine as cgai  # noqa: E402
import cyclical_gems_store as store  # noqa: E402
import industries_config as ic  # noqa: E402

_CUSTOM_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

# ======================================================================
# PART 1: the live bug, reproduced and proven real.
# ======================================================================
print("PART 1: custom_id safety for cyclical gems")

_UNSAFE_TICKERS = ["BHP.AX", "RIO.L", "VALE3.SA", "VALE"]
check(f"[1a] 3 of these 4 fixture tickers genuinely violate the API's custom_id pattern "
      f"(proving this is a real bug, not a theoretical one) - "
      f"{[t for t in _UNSAFE_TICKERS if not _CUSTOM_ID_RE.match(t)]}",
      sum(1 for t in _UNSAFE_TICKERS if not _CUSTOM_ID_RE.match(t)) == 3)
check("[1a-vale] VALE itself already matches the safe pattern on its own (no dot) - "
      "kept in the mix to prove a SAFE ticker is handled identically to an unsafe one",
      bool(_CUSTOM_ID_RE.match("VALE")))


def _fake_ctx(ticker):
    return {
        "ticker": ticker, "company_name": f"{ticker} Co",
        "checks": {}, "fall_from_3y_high_pct": 35.0,
        "driver_text": "Price fell due to a sector-wide downturn.",
        "headlines": [], "allowed_numbers": [], "allowed_source_ids": [],
    }


_groups = {"new": list(_UNSAFE_TICKERS), "further_fall": [], "new_results": [], "safety_net": [], "skipped": []}

with mock.patch.object(cgai, "_refresh_classification", return_value=_groups), \
     mock.patch.object(cgai, "build_cycle_context", side_effect=lambda t, **kw: _fake_ctx(t)), \
     mock.patch("anthropic.Anthropic") as MockClient, \
     mock.patch("anthropic.types.message_create_params.MessageCreateParamsNonStreaming",
                side_effect=lambda **kw: kw), \
     mock.patch("anthropic.types.messages.batch_create_params.Request",
                side_effect=lambda **kw: kw):
    instance = MockClient.return_value
    instance.with_options.return_value.messages.batches.create.return_value = mock.Mock(
        id="msgbatch_hotfix3")
    batch_id = cgai.submit_batch()

check("[1b] submit_batch() with dotted tickers (BHP.AX, RIO.L, VALE3.SA) plus a plain one "
      "(VALE) submits without raising",
      batch_id == "msgbatch_hotfix3")

_state = store.get_batch_state()
check("[1c] a batch state was actually saved", _state is not None)
_ids = list(_state["contexts"].keys())
check(f"[1d] every generated custom_id matches the API's own required pattern - got {_ids}",
      all(_CUSTOM_ID_RE.match(cid) for cid in _ids))
check("[1e] every id is unique (one per ticker, no collisions) and there are exactly 4",
      len(_ids) == len(set(_ids)) == 4)
_mapped_back_tickers = {ctx["ticker"] for ctx in _state["contexts"].values()}
check(f"[1f] every id maps back to its real ticker via the stored context - got {_mapped_back_tickers}",
      _mapped_back_tickers == set(_UNSAFE_TICKERS))

# ======================================================================
# PART 2: ingest maps each safe id back to the RIGHT real ticker.
# ======================================================================
print("\nPART 2: ingest resolves every safe id back to its real ticker")


def _batch_result(custom_id, text):
    message = mock.Mock(content=[mock.Mock(type="text", text=text)],
                         usage=mock.Mock(input_tokens=1000, output_tokens=500), stop_reason="end_turn")
    result = mock.Mock(type="succeeded", message=message)
    return mock.Mock(custom_id=custom_id, result=result)


_good_json = (
    '{"verdict": "cyclical", "confidence": "high", '
    '"what_turns_the_cycle": "Demand recovers with the broader cycle.", '
    '"peer_comparison": "In line with sector peers.", '
    '"watch_signals": ["Inventory levels normalise", "Pricing stabilises"], '
    '"what_would_be_structural": "A permanent loss of market share.", "source_ids": []}'
)

with mock.patch("anthropic.Anthropic") as MockClient:
    instance = MockClient.return_value
    instance.with_options.return_value.messages.batches.retrieve.return_value = mock.Mock(
        processing_status="ended")
    instance.with_options.return_value.messages.batches.results.return_value = iter(
        [_batch_result(cid, _good_json) for cid in _ids])
    poll_result = cgai.poll_and_ingest_batch()

check(f"[2a] poll_and_ingest_batch() reports all 4 ingested, 0 failed - got {poll_result}",
      poll_result is not None and poll_result.get("ingested") == 4 and poll_result.get("failed") == 0)
for t in _UNSAFE_TICKERS:
    _explanation = store.get_explanation(t)
    check(f"[2b] {t}: explanation actually saved under the REAL ticker (not under its safe id)",
          _explanation is not None and _explanation.get("verdict") == "cyclical")
check("[2c] the batch state was cleared after a fully-ended poll",
      store.get_batch_state() is None)

# ======================================================================
# PART 3: audit of every other batch submitter in the codebase.
# ======================================================================
print("\nPART 3: audit of every other batch submitter")

_commodity_keys = [c["key"] for c in cc.COMMODITIES]
_industry_keys = [i["key"] for i in ic.INDUSTRIES]
check(f"[3a] every commodity key already matches the custom_id pattern - "
      f"violations: {[k for k in _commodity_keys if not _CUSTOM_ID_RE.match(k)]}",
      all(_CUSTOM_ID_RE.match(k) for k in _commodity_keys))
check(f"[3b] every industry key already matches the custom_id pattern - "
      f"violations: {[k for k in _industry_keys if not _CUSTOM_ID_RE.match(k)]}",
      all(_CUSTOM_ID_RE.match(k) for k in _industry_keys))

_top100_src = open(os.path.join(_repo_root, "top100_engine.py")).read()
check("[3c] top100's own custom_id is already a safe synthetic id ('t100-<n>'), untouched by this task",
      'custom_id = f"t100-{i}"' in _top100_src)

_tsv2_src = open(os.path.join(_repo_root, "temp_setback_v2_ai_engine.py")).read()
check("[3d] temp_setback_v2's own custom_id is already a safe synthetic id ('tsv2-<n>'), untouched",
      'contexts_by_id[f"tsv2-{i}"]' in _tsv2_src)

_ts_src = open(os.path.join(_repo_root, "temp_setback_ai_engine.py")).read()
check("[3e] temp_setback's own custom_id is already a safe synthetic id ('ts-<n>') from TASK 114, untouched",
      'contexts_by_id[f"ts-{i}"]' in _ts_src)

_watchdog_src = open(os.path.join(_repo_root, "portfolio_watchdog_engine.py")).read()
check("[3f] portfolio_watchdog_engine.py ('watchdog thesis') never calls the Batch API at all - "
      "this bug class does not apply to it",
      "batches" not in _watchdog_src and "custom_id" not in _watchdog_src)

# ======================================================================
# PART 4: the fixed cyclical_gems_ai_engine.py source itself.
# ======================================================================
print("\nPART 4: cyclical_gems_ai_engine.py's own fix, confirmed by source")

_cg_src = open(os.path.join(_repo_root, "cyclical_gems_ai_engine.py")).read()
check("[4a] submit_batch() builds safe synthetic ids ('gem-<n>'), never the raw ticker",
      'contexts_by_id[f"gem-{i}"]' in _cg_src)
check("[4b] the Request() call itself uses the safe id, not a bare ticker variable",
      "Request(custom_id=cid," in _cg_src)
check("[4c] poll_and_ingest_batch() reads the real ticker back from the stored context, "
      "never from entry.custom_id directly",
      'ticker = ctx["ticker"]' in _cg_src.split("def poll_and_ingest_batch")[1][:2000])


print()
print(f"HOTFIX 3 RESULTS: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
