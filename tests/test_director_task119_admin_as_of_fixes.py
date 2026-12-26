"""
TASK 119 (Director-directed, URGENT, 26 Dec 2026) - seven real bugs the
owner hit using the Admin Dashboard / watching the nightly log:

  1. Temporary setback V2 admin "as of" test crashed with
     AttributeError: 'datetime.date' object has no attribute 'date' -
     build_numbers_block() (and several other V2/Cyclical gems/108A/
     115B functions) didn't accept a plain date for now/as_of.
  2. The 12 original commodities were locked out of a real refresh for
     7 days by now-obsolete TASK 114 schema-bug failures.
  3. Cyclical gems/V2 admin as-of tests showed a plain FAIL for checks
     2-4 when there are genuinely no financial statements on file for
     the chosen date, instead of a clear informational message.
  4. Admin/as-of AI calls returned "bad JSON" because ai_client.ask()
     was never given the structured-output schema the batch path uses;
     a bad-JSON/validation rejection also incorrectly reported cost
     0.0 even though real tokens had already been spent.
  5. Cyclical gems' "low cost producer" check's industry peer median
     was dragged down by tiny loss-making peers with no size filter.
  6. Yahoo industry "Aluminum" had no mapping at all - Alcoa/South32
     and ~22 other companies were invisible to Industries/Cyclical gems.
  7. "Continue with Yahoo lookups" retried genuinely unmappable tickers
     (funds, delisted shares) on every single press forever.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task119_admin_as_of_fixes.py
"""
import datetime
import inspect
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task119_test_")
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


import pandas as pd

import ai_client
import app as _app
import commodities_engine as ce
import commodities_store as cstore
import cyclical_gems_ai_engine as cgai
import cyclical_gems_config as cgc
import cyclical_gems_engine as cge
import industries_ai_engine as iae
import industries_config as ic
import industries_job
import industry_store
import temp_setback_ai_engine as tsae
import temp_setback_engine as tse
import temp_setback_v2_ai_engine as v2ai
import temp_setback_v2_engine as v2e
import temporary_setback

NOW_DT = datetime.datetime(2026, 12, 26, 2, 0, tzinfo=datetime.timezone.utc)


def _df(rows_dict, dates):
    """Same raw-row/date-column DataFrame shape auto_compounder_engine
    expects - same convention as test_director_task116_cyclical_gems.
    py's own _df() helper."""
    return pd.DataFrame({d: [rows_dict[r][i] for r in rows_dict] for i, d in enumerate(dates)},
                         index=list(rows_dict.keys()))


# ======================================================================
# ITEM 1: now/as_of accepts either a date or a datetime everywhere on
# the V2/Cyclical gems admin as-of path, plus two genuine end-to-end
# fixture tests (no network) proving the real admin entry points never
# raise AttributeError with a plain date.
# ======================================================================
print("ITEM 1: date-vs-datetime normalization + end-to-end as-of fixtures")

check("[1a] build_numbers_block() no longer crashes on a plain date (confirmed root cause)",
      "as_of = now.date() if hasattr(now, \"date\") else now" in inspect.getsource(v2e.build_numbers_block))
check("[1b] commodities_engine.price_age_days() (the one downstream function actually "
      "reachable from the V2 as-of path via commodity_moves()->price_stats()) is guarded too",
      "now.date() if hasattr(now, \"date\") else now" in inspect.getsource(ce.price_age_days))

# Confirmed-safe-already / not-reachable functions this task checked, documented inline.
check("[1c] temporary_setback.check() was ALREADY correctly guarded before this task",
      "isinstance(as_of_date, datetime.datetime)" in inspect.getsource(temporary_setback.check))
check("[1d] cyclical_gems_engine.check() was ALREADY correctly guarded before this task",
      "isinstance(as_of_date, datetime.datetime)" in inspect.getsource(cge.check))

_PASS_STEP1 = {
    "ticker": "CSL.AX", "as_of": "2026-07-15", "applicable": True, "not_applicable_reason": None,
    "overall": "pass", "no_statements_as_of": False,
    "checks": {c: {"pass": True, "detail": "ok"} for c in temporary_setback.CHECK_ORDER},
    "notes": [],
}
_PASS_STEP1["checks"]["price_fall"] = {
    "pass": True, "price_date": "2026-07-15", "latest_close": 70.0,
    "fall_from_1y_high_pct": 30.0, "fall_from_3y_high_pct": 40.0, "fall_from_3m_high_pct": 10.0,
    "route_passed": "1y", "detail": "fell",
}

with mock.patch("industries_store.get_weekly_closes_many", return_value={}), \
     mock.patch("industries_store.get_industry_result", return_value={"label": None}), \
     mock.patch("portfolio_charts_engine.fetch_history_from", return_value=None), \
     mock.patch("portfolio_charts_engine._benchmark_for", return_value=("^GSPC", "S&P 500")), \
     mock.patch("commodities_engine.resolve_exposure", return_value={"helps": [], "hurts": []}), \
     mock.patch("top100_engine.quality_moat_by_ticker", return_value={}), \
     mock.patch("top100_store.latest_score_for_ticker", return_value=None), \
     mock.patch("industries_job.classified_companies", return_value={}), \
     mock.patch("temporary_setback.check", return_value=_PASS_STEP1), \
     mock.patch.object(v2ai, "fetch_company_headlines_as_of", return_value=([], True)), \
     mock.patch("ai_client.ask", return_value={
         "ok": True, "text": "not valid json", "input_tokens": 500, "output_tokens": 200,
         "error": None, "stop_reason": "end_turn"}) as mock_ask_v2:
    _v2_result = _app._temp_setback_v2_admin_run(["CSL.AX"], datetime.date(2026, 7, 15))

check("[1e] _temp_setback_v2_admin_run() with a PLAIN datetime.date never raises AttributeError "
      "and returns a normal result dict",
      isinstance(_v2_result, dict) and "CSL.AX" in _v2_result["results"])
check("[1f] ...Step 1 passed, Step 2 genuinely ran (reached the AI call, proving build_numbers_block() "
      "itself never crashed on the plain date)", mock_ask_v2.called)
check("[1g] ...a bad-JSON Step 2 rejection still reports the REAL cost, not a hardcoded 0.0 (item 4's "
      "own fix, exercised here too)", _v2_result["results"]["CSL.AX"]["step2"]["cost_usd"] > 0)

_CG_PASS_RESULT = {
    "ticker": "VALE", "as_of": "2026-12-26", "industry_key": "diversified_miners",
    "overall": "pass", "no_statements_as_of": False,
    "checks": {name: {"pass": True, "detail": "ok"} for name in cgc.CHECK_ORDER},
    "operating_leverage_neutral": False,
}
_CG_CTX = {
    "ticker": "VALE", "company_name": "Vale SA",
    "checks": {"cycle_low": {"driver": {"kind": "commodity", "key": "iron_ore", "label": "tailwind",
                                          "range_position_pct": 0.1}},
               "low_cost_producer": {}, "strong_balance_sheet": {"detail": "net cash"},
               "cash_across_cycle": {"detail": "FCF positive"}, "operating_leverage": {"detail": "n/a"}},
    "driver_text": "Commodity/freight driver: iron_ore, tailwind for producers.",
    "market_comparison_text": None, "headlines": [], "allowed_numbers": [], "allowed_source_ids": [],
}

with mock.patch("industry_store.get_many", return_value={}), \
     mock.patch.object(cge, "build_high_exposure_tickers", return_value={"VALE", "BHP.AX", "RIO.AX"}), \
     mock.patch.object(cge, "admin_price_rows", return_value=None), \
     mock.patch.object(cge, "check", return_value=_CG_PASS_RESULT), \
     mock.patch.object(cgai, "build_cycle_context", return_value=_CG_CTX), \
     mock.patch("ai_client.ask", return_value={
         "ok": True, "text": "not valid json", "input_tokens": 500, "output_tokens": 200,
         "error": None, "stop_reason": "end_turn"}) as mock_ask_cg:
    _cg_result = _app._cyclical_gems_admin_run(["VALE", "BHP.AX", "RIO.AX"], datetime.date(2026, 12, 26))

check("[1h] _cyclical_gems_admin_run() with a PLAIN datetime.date never raises AttributeError "
      "and returns a normal result dict",
      isinstance(_cg_result, dict) and len(_cg_result["rows"]) == 3)
check("[1i] ...Step 1/2 passed, Step 3 genuinely ran for every ticker", mock_ask_cg.call_count == 3)
check("[1j] ...a bad-JSON Step 3 rejection still reports the REAL cost, not a hardcoded 0.0",
      all(r["ai"]["cost_usd"] > 0 for r in _cg_result["rows"]))


# ======================================================================
# ITEM 2: commodities/industries _retries_exhausted() ignores TASK 114
# schema-bug failures and anything before its deploy cutoff; a genuine
# recent failure still counts; temp setback has no such mechanism.
# ======================================================================
print("ITEM 2: retry-cap carve-out for the TASK 114 schema bug")

_SCHEMA_ERR = ("output_config.format.schema: For 'object' type, 'additionalProperties' "
               "must be explicitly set to false")


def _seed_commodities_run(key, at_iso, error):
    with cstore._conn() as conn:
        conn.execute(
            "INSERT INTO commodities_refresh_runs (key, at, ok, error, kind) VALUES (?, ?, ?, ?, ?)",
            (key, at_iso, 0, error, ce.AUTO_REFRESH_KIND),
        )


for _at in ("2026-12-21T10:00:00+00:00", "2026-12-22T10:00:00+00:00", "2026-12-23T10:00:00+00:00"):
    _seed_commodities_run("gold", _at, _SCHEMA_ERR)
check("[2a] commodities: 3 pre-cutoff schema-bug failures do NOT exhaust the retry cap",
      ce._retries_exhausted("gold", NOW_DT) is False)

for _i in range(3):
    _seed_commodities_run("silver", "2026-12-25T20:00:00+00:00", "a genuine real validation failure")
check("[2b] commodities: 3 GENUINE recent failures DO exhaust the retry cap",
      ce._retries_exhausted("silver", NOW_DT) is True)

# A schema-bug error AFTER the cutoff (hypothetically re-occurring) is NOT excluded by date,
# but IS excluded by matching the error text itself - confirm the error-text branch alone works.
for _i in range(3):
    _seed_commodities_run("copper", "2026-12-26T01:00:00+00:00", _SCHEMA_ERR)
check("[2c] commodities: even a POST-cutoff schema-bug-text failure is excluded (matched by "
      "text, not just by date) - the OR condition's error-text branch works standalone",
      ce._retries_exhausted("copper", NOW_DT) is False)


def _seed_industries_run(industry_key, at_iso, error):
    with iae.industries_store._conn() as conn:
        conn.execute(
            "INSERT INTO industries_refresh_runs (industry_key, at, ok, error) VALUES (?, ?, ?, ?)",
            (industry_key, at_iso, 0, error),
        )


for _at in ("2026-12-21T10:00:00+00:00", "2026-12-22T10:00:00+00:00", "2026-12-23T10:00:00+00:00"):
    _seed_industries_run("banks", _at, _SCHEMA_ERR)
check("[2d] industries: 3 pre-cutoff schema-bug failures do NOT exhaust the retry cap",
      iae._retries_exhausted("banks", NOW_DT) is False)

for _i in range(3):
    _seed_industries_run("insurance", "2026-12-25T20:00:00+00:00", "a genuine real validation failure")
check("[2e] industries: 3 GENUINE recent failures DO exhaust the retry cap",
      iae._retries_exhausted("insurance", NOW_DT) is True)

_tsae_src = inspect.getsource(tsae)
check("[2f] temp setback V1 has NO retry-exhaustion/blocking mechanism left to fix - TASK 108E "
      "removed it (REFRESH_MIN_DAYS_BETWEEN/MAX_REFRESH_ATTEMPTS_PER_WEEK both gone) and it's "
      "purely event-driven now; confirmed by reading the whole file - no '_retries_exhausted' "
      "or similar function exists",
      "_retries_exhausted" not in _tsae_src and "def refresh_due" not in _tsae_src)
_v2ai_src = inspect.getsource(v2ai)
check("[2g] temp setback V2 likewise has no retry-exhaustion mechanism of its own",
      "_retries_exhausted" not in _v2ai_src)


# ======================================================================
# ITEM 3: "no financial statements on file for this date" is a distinct
# state from a genuine fail, surfaced by both check() functions and
# both admin render panels; the date_input's earliest date is 4 years
# ago in both panels.
# ======================================================================
print("ITEM 3: 'no financial statements on file' vs a genuine fail")

_OLD_DATE = datetime.date(2015, 1, 1)
check("[3a] temporary_setback.check(): zero as-of-eligible fiscal years -> no_statements_as_of=True",
      temporary_setback._eligible_fy_count({}) == 0)

with mock.patch("fundamentals_data.get_bundle", return_value={"info": {}}):
    _no_data_result = temporary_setback.check("ZZZ", as_of=_OLD_DATE)
check("[3b] temporary_setback.check() with an empty bundle sets no_statements_as_of=True",
      _no_data_result["no_statements_as_of"] is True)

_THIN_INCOME = _df({"Total Revenue": [1000.0], "Operating Income": [-50.0]}, ["2014-06-30"])
with mock.patch("fundamentals_data.get_bundle",
                 return_value={"info": {}, "income": _THIN_INCOME, "balance": pd.DataFrame(),
                               "cashflow": pd.DataFrame()}):
    _genuine_fail_result = temporary_setback.check("ZZZ", as_of=datetime.date(2026, 12, 26))
check("[3c] temporary_setback.check() with REAL (if thin) statement data on file does NOT set "
      "no_statements_as_of - a genuine fail is never silently upgraded",
      _genuine_fail_result["no_statements_as_of"] is False and _genuine_fail_result["overall"] == "fail")

with mock.patch.object(cge, "fundamentals_data") as _fd, \
     mock.patch.object(cge, "peer_median_operating_margin", return_value={
         "median": None, "peer_count": 0, "peer_set_label": None, "widened": False}), \
     mock.patch.object(cge, "market_cap_usd", return_value=None), \
     mock.patch.object(cge, "driver_state", return_value=None):
    _fd.get_bundle.return_value = {}
    _cg_no_data = cge.check("ZZZ", "diversified_miners", as_of=_OLD_DATE, price_rows=None)
check("[3d] cyclical_gems_engine.check() with an empty bundle ALSO sets no_statements_as_of=True",
      _cg_no_data["no_statements_as_of"] is True)

_render_cg_src = inspect.getsource(_app._render_cyclical_gems_admin_test_panel)
check("[3e] the Cyclical gems admin panel shows the exact client-approved info message for "
      "a statement-dependent check when no_statements_as_of is set",
      "no financial statements on file for this date - Yahoo keeps" in _render_cg_src
      and "about 4-5 years; choose a date within that range" in _render_cg_src
      and "cgc.STATEMENT_DEPENDENT_CHECKS" in _render_cg_src)
check("[3f] ...and never for a check that genuinely failed on its merits (gated on both "
      "no_statements_as_of AND the specific check's own pass=False)",
      'chk.get("pass") is False' in _render_cg_src)

_render_v2_src = inspect.getsource(_app._render_temp_setback_v2_admin_test_panel)
check("[3g] the V2 admin panel shows the same exact info message when Step 1's own "
      "no_statements_as_of is set",
      "no financial statements on file for this date - Yahoo keeps" in _render_v2_src
      and "about 4-5 years; choose a date within that range" in _render_v2_src)

check("[3h] cyclical_gems_config.STATEMENT_DEPENDENT_CHECKS names exactly the 3 statement-"
      "dependent checks (2-4), never cycle_low/size/operating_leverage",
      set(cgc.STATEMENT_DEPENDENT_CHECKS) == {"low_cost_producer", "strong_balance_sheet", "cash_across_cycle"})

check("[3i] the Cyclical gems date_input's earliest choosable date is 4 years ago",
      "min_value=_date.today() - timedelta(days=365 * 4)" in _render_cg_src)
check("[3j] the V2 date_input's earliest choosable date is ALSO 4 years ago",
      "min_value=_date.today() - timedelta(days=365 * 4)" in _render_v2_src)


# ======================================================================
# ITEM 4: ai_client.ask()'s own output_schema plumbing, every admin/as-
# of call site passing its own schema, and real cost on a rejection.
# ======================================================================
print("ITEM 4: structured-output schema + real cost on rejection")

os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test-key-not-real"


class _FakeUsage:
    def __init__(self, i, o):
        self.input_tokens, self.output_tokens = i, o


class _FakeBlock:
    def __init__(self, text):
        self.type, self.text = "text", text


class _FakeResponse:
    def __init__(self, text):
        self.content = [_FakeBlock(text)]
        self.usage = _FakeUsage(100, 50)
        self.stop_reason = "end_turn"


class _FakeMessages:
    def __init__(self, text):
        self._text = text
        self.last_kwargs = None

    def create(self, **kwargs):
        self.last_kwargs = kwargs
        return _FakeResponse(self._text)


class _FakeAnthropicClient:
    def __init__(self, text):
        self.messages = _FakeMessages(text)

    def __call__(self, api_key=None):
        return self


_fenced_client = _FakeAnthropicClient("Sure, here you go:\n```json\n{\"a\": 1}\n```")
with mock.patch("anthropic.Anthropic", _fenced_client):
    _fenced_result = ai_client.ask("sys", "user", output_schema={"type": "object", "properties": {}})
check("[4a] ask(output_schema=...) reaches output_config in the real client.messages.create() call",
      _fenced_client.messages.last_kwargs.get("output_config")
      == {"format": {"type": "json_schema", "schema": {"type": "object", "properties": {}}}})
check("[4b] a structured-output response still parses fine via the existing text-block logic "
      "(no parsing change needed - confirmed: resp.content's block.type is still 'text')",
      _fenced_result["ok"] is True and _fenced_result["text"].startswith("Sure"))

_plain_client = _FakeAnthropicClient("plain prose answer")
with mock.patch("anthropic.Anthropic", _plain_client):
    ai_client.ask("sys", "user")
check("[4c] without output_schema (every pre-existing caller), NO output_config key is sent at "
      "all - byte-identical to before this parameter existed",
      "output_config" not in _plain_client.messages.last_kwargs)

# Each admin/as-of call site passes its OWN already-defined schema object.
_comm_src = inspect.getsource(ce.run_commodity_refresh)
check("[4d] commodities_engine.run_commodity_refresh() (admin commentary test) passes its own "
      "_RESPONSE_SCHEMA to ask()", "output_schema=_RESPONSE_SCHEMA" in _comm_src)
_ind_src = inspect.getsource(iae.run_industry_refresh)
check("[4e] industries_ai_engine.run_industry_refresh() (admin test) passes its own _RESPONSE_SCHEMA",
      "output_schema=_RESPONSE_SCHEMA" in _ind_src)
_tsae_refresh_src = inspect.getsource(tsae.run_company_refresh)
check("[4f] temp_setback_ai_engine.run_company_refresh() (admin path) passes its own _RESPONSE_SCHEMA",
      "output_schema=_RESPONSE_SCHEMA" in _tsae_refresh_src)
_v2_refresh_src = inspect.getsource(v2ai.run_company_refresh_v2)
check("[4g] temp_setback_v2_ai_engine.run_company_refresh_v2() (admin test path) passes its own "
      "_RESPONSE_SCHEMA", "output_schema=_RESPONSE_SCHEMA" in _v2_refresh_src)
_v2_asof_src = inspect.getsource(v2ai.run_as_of_test_v2)
check("[4h] temp_setback_v2_ai_engine.run_as_of_test_v2() (the owner's OWN as-of path) passes "
      "its own _RESPONSE_SCHEMA - this is the exact function item 1's crash lived in",
      "output_schema=_RESPONSE_SCHEMA" in _v2_asof_src)
_cgai_refresh_src = inspect.getsource(cgai.run_company_refresh)
check("[4i] cyclical_gems_ai_engine.run_company_refresh() (the owner's OWN VALE bug) passes "
      "its own _RESPONSE_SCHEMA", "output_schema=_RESPONSE_SCHEMA" in _cgai_refresh_src)

# Fixed batch-path bug found along the way: cyclical_gems's own batch submission used a
# field name ("response_format") that doesn't exist on this SDK's MessageCreateParams at all.
_cgai_batch_src = inspect.getsource(cgai.submit_batch)
check("[4j] cyclical_gems_ai_engine's batch submission now uses the SAME output_config shape "
      "every other batch pipeline on this site uses (was the non-existent 'response_format' "
      "field, which the SDK's MessageCreateParamsNonStreaming TypedDict has no such key for)",
      'output_config={"format": {"type": "json_schema", "schema": _RESPONSE_SCHEMA}}' in _cgai_batch_src
      and "response_format={" not in _cgai_batch_src)

# Real cost on a rejection (not a hardcoded 0.0) - already exercised end-to-end in item 1's
# own [1g]/[1j] above (both show cost_usd > 0 on a bad-JSON rejection); a direct unit check too:
_cg_ctx_direct = dict(_CG_CTX)
with mock.patch.object(cgai, "build_cycle_context", return_value=_cg_ctx_direct), \
     mock.patch("ai_client.ask", return_value={
         "ok": True, "text": "not json at all", "input_tokens": 1000, "output_tokens": 300,
         "error": None, "stop_reason": "end_turn"}):
    _direct_reject = cgai.run_company_refresh("VALE", _CG_PASS_RESULT, as_of=datetime.date(2026, 12, 26))
check("[4k] cyclical_gems_ai_engine.run_company_refresh()'s bad-JSON rejection reports the REAL "
      "cost (computed from the real input/output token counts), never a hardcoded 0.0",
      _direct_reject["ok"] is False and _direct_reject["cost_usd"] > 0
      and abs(_direct_reject["cost_usd"]
              - ai_client.estimate_cost_usd(cgai.CYCLICAL_GEMS_MODEL, 1000, 300, batch=False)) < 1e-9)
with mock.patch.object(cgai, "build_cycle_context", return_value=None):
    _never_called_reject = cgai.run_company_refresh("VALE", _CG_PASS_RESULT, as_of=datetime.date(2026, 12, 26))
check("[4l] ...but cost is genuinely 0.0 when the AI was never even reached (not a Step 1 passer) "
      "- 0.0 is correct there, never upgraded to a fake non-zero figure",
      _never_called_reject["cost_usd"] == 0.0)


# ======================================================================
# ITEM 5: Cyclical gems' peer-median operating margin - size filter
# (>=US$1bn, same rule as check 5) + widen-to-group when thin.
# ======================================================================
print("ITEM 5: peer-median size filter + widen-to-group")


def _bundle(mcap, margin_pct):
    income = _df({"Total Revenue": [1000.0], "Operating Income": [margin_pct * 10.0]}, ["2025-01-01"])
    info = {"marketCap": mcap, "currency": "USD"} if mcap is not None else {}
    return {"income": income, "info": info}


_NARROW_5 = {
    "BIGA": _bundle(5e9, 20.0), "BIGB": _bundle(2e9, 25.0), "BIGC": _bundle(1.2e9, 30.0),
    "BIGD": _bundle(3e9, 10.0), "BIGE": _bundle(1e9, 5.0),  # BIGE exactly at the US$1bn boundary
    "JUNIOR1": _bundle(50e6, -80.0), "JUNIOR2": _bundle(10e6, -120.0),
}


def _fake_membership_5a(industry_key, universe):
    if industry_key == "diversified_miners" and universe == "usa":
        return [{"ticker": t} for t in _NARROW_5]
    return []


with mock.patch("industries_store.get_membership", side_effect=_fake_membership_5a), \
     mock.patch("fundamentals_data.peek_cached_bundle", side_effect=lambda t: _NARROW_5.get(t)):
    _peer_5a = cge.peer_median_operating_margin("diversified_miners", exclude_ticker="VALE")

check("[5a] 5 size-qualifying peers (>=US$1bn) found directly in the narrow industry - no widening",
      _peer_5a["widened"] is False and _peer_5a["peer_count"] == 5)
check("[5b] the median reflects ONLY the 5 qualifying peers (0.05,0.10,0.20,0.25,0.30 -> 0.20), "
      "the two tiny loss-making juniors never dragging it down",
      abs(_peer_5a["median"] - 0.20) < 1e-9)
check("[5c] a peer exactly AT the US$1bn boundary (BIGE) is INCLUDED (>=, not >) - confirmed by "
      "peer_count being 5, not 4", _peer_5a["peer_count"] == 5)

_NARROW_5B = {"BIGA": _bundle(5e9, 20.0), "BIGB": _bundle(2e9, 25.0), "JUNIOR1": _bundle(50e6, -80.0)}
_GOLD_5B = {"GOLDA": _bundle(3e9, 15.0), "GOLDB": _bundle(1e9, 10.0), "GOLDC": _bundle(1.5e9, 12.0)}
_ALL_5B = {**_NARROW_5B, **_GOLD_5B}


def _fake_membership_5b(industry_key, universe):
    if universe != "usa":
        return []
    if industry_key == "diversified_miners":
        return [{"ticker": t} for t in _NARROW_5B]
    if industry_key == "gold_miners":
        return [{"ticker": t} for t in _GOLD_5B]
    return []


with mock.patch("industries_store.get_membership", side_effect=_fake_membership_5b), \
     mock.patch("fundamentals_data.peek_cached_bundle", side_effect=lambda t: _ALL_5B.get(t)):
    _peer_5b = cge.peer_median_operating_margin("diversified_miners", exclude_ticker="VALE")

check("[5d] fewer than 5 qualifying peers in the narrow industry (only 2: BIGA, BIGB) -> widens "
      "to the related cyclical group", _peer_5b["widened"] is True)
check("[5e] the widened set is metals & mining (gold_miners included) and the label says so",
      "widened to metals & mining" in _peer_5b["peer_set_label"]
      and "diversified_miners" in _peer_5b["peer_set_label"])
check("[5f] the widened median reflects all 5 qualifying peers across both industries "
      "(0.10,0.12,0.15,0.20,0.25 -> 0.15)", abs(_peer_5b["median"] - 0.15) < 1e-9)

_detail_narrow = cge.check_low_cost_producer(
    {"income": _df({"Total Revenue": [1000.0], "Operating Income": [295.0]}, ["2025-01-01"])},
    peer_median_margin=0.074, peer_set_label="diversified_miners", peer_count=4,
)
check("[5g] check_low_cost_producer()'s own detail text names the peer count and narrow industry "
      "when not widened", "4 peers, diversified_miners" in _detail_narrow["detail"])

_detail_widened = cge.check_low_cost_producer(
    {"income": _df({"Total Revenue": [1000.0], "Operating Income": [295.0]}, ["2025-01-01"])},
    peer_median_margin=0.15, peer_set_label="widened to metals & mining - fewer than 5 qualifying "
                                             "diversified_miners peers", peer_count=5,
)
check("[5h] ...and the widened wording when it was widened",
      "widened to metals & mining" in _detail_widened["detail"] and "5 peers" in _detail_widened["detail"])

_detail_back_compat = cge.check_low_cost_producer(
    {"income": _df({"Total Revenue": [1000.0], "Operating Income": [50.0]}, ["2025-01-01"])},
    peer_median_margin=0.05,
)
check("[5i] check_low_cost_producer() called the OLD way (a bare float, no peer_set_label) is "
      "byte-identical to before this task - no '(' peer-set suffix appended",
      "(" not in _detail_back_compat["detail"])


# ======================================================================
# ITEM 6: Aluminium industry mapping.
# ======================================================================
print("ITEM 6: Aluminium industry mapping")

check("[6a] industries_config.py now has a dedicated 'aluminium' industry, group Resources, "
      "mapped from Yahoo's own 'Aluminum' industry string",
      ic.INDUSTRIES_BY_KEY.get("aluminium") is not None
      and ic.INDUSTRIES_BY_KEY["aluminium"]["group"] == "resources"
      and "Aluminum" in ic.INDUSTRIES_BY_KEY["aluminium"]["yahoo_names"])
check("[6b] no fund was invented - 'fund' is None since no verified liquid pure-play aluminium "
      "producer ETF could be confirmed in this sandboxed (no-network) environment",
      ic.INDUSTRIES_BY_KEY["aluminium"]["fund"] is None)
check("[6c] classify_industry() correctly maps a mocked Alcoa-shaped ticker (Yahoo industry "
      "'Aluminum') to the new 'aluminium' key",
      ic.YAHOO_NAME_TO_INDUSTRY.get("Aluminum") == "aluminium")

import industries_engine as ie
check("[6d] industries_engine.classify_industry('AA', 'Aluminum') resolves to 'aluminium'",
      ie.classify_industry("AA", "Aluminum") == "aluminium")
check("[6e] industries_engine.classify_industry('S32.AX', 'Aluminum') resolves to 'aluminium' too",
      ie.classify_industry("S32.AX", "Aluminum") == "aluminium")

check("[6f] cyclical_gems_config.CYCLICAL_INDUSTRY_KEYS now includes 'aluminium' (metals & mining)",
      "aluminium" in cgc.CYCLICAL_INDUSTRY_KEYS
      and cgc.CYCLICAL_GROUP_BY_INDUSTRY_KEY["aluminium"] == "metals_mining")
check("[6g] cyclical_gems_engine.is_cyclical_ticker() treats the new key as cyclical via Route A",
      cge.is_cyclical_ticker("AA", yahoo_industry="Aluminum", high_exposure_tickers=set()) is True)

import commodities_config as cc
import commodities_store as comm_store
import scan_store as _scan_store

with mock.patch.object(_scan_store, "all_scanned_companies",
                        return_value={"AA": "Alcoa Corp", "S32.AX": "South32"}), \
     mock.patch.object(industry_store, "get_many",
                        return_value={"AA": "Aluminum", "S32.AX": "Aluminum"}):
    _alu_exposure = ce.resolve_exposure("aluminium")
check("[6h] the 105E aluminium commodity industry layer (already configured with the exact "
      "Yahoo string 'Aluminum', previously dormant since nothing was ever classified under it) "
      "now actually resolves real companies once their raw Yahoo industry is 'Aluminum' - "
      "AA/S32.AX both land in aluminium's own 'helps' list",
      {"AA", "S32.AX"} <= {e["ticker"] for e in _alu_exposure["helps"]})

check("[6i] cyclical_gems_config.py's own module docstring no longer says aluminium is an open "
      "gap - it now documents the mapping as CLOSED",
      "ALUMINIUM: CLOSED" in (cgc.__doc__ or ""))
check("[6j] the now-false ALUMINIUM_LEFT_OUT_REASON constant was removed rather than left stale",
      not hasattr(cgc, "ALUMINIUM_LEFT_OUT_REASON"))


# ======================================================================
# ITEM 7: "Continue with Yahoo lookups" - 30-day cooldown for tickers
# Yahoo genuinely has no industry for.
# ======================================================================
print("ITEM 7: no-industry-on-Yahoo 30-day cooldown")

industry_store.learn("KEEPME", "Software - Application")  # already resolved - never touched


class _FakeTickerNoIndustry:
    def __init__(self, t):
        self.t = t

    @property
    def info(self):
        return {}  # genuinely no industry field - a fund/ETF/delisted share


class _FakeTickerWithIndustry:
    def __init__(self, t):
        self.t = t

    @property
    def info(self):
        return {"industry": f"Yahoo Industry for {self.t}"}


with mock.patch.object(industries_job, "_every_company_ticker", return_value=["NOINDCO", "KEEPME"]), \
     mock.patch("yfinance.Ticker", _FakeTickerNoIndustry):
    _r7a = industries_job.fill_industry_names_from_yahoo(cap=10)
check("[7a] a ticker whose real Yahoo .info has no industry field is marked, not just logged "
      "and forgotten", "NOINDCO" in industry_store.no_industry_on_yahoo_since(
          (industries_job._now() - datetime.timedelta(days=1)).isoformat()))
check("[7b] the returned shape separates filled / no_industry_on_yahoo / remaining",
      _r7a == {"attempted": 1, "filled": 0, "no_industry_on_yahoo": 1, "remaining": 0})

with mock.patch.object(industries_job, "_every_company_ticker", return_value=["NOINDCO", "KEEPME"]), \
     mock.patch("yfinance.Ticker", _FakeTickerWithIndustry):
    _r7c = industries_job.fill_industry_names_from_yahoo(cap=10)
check("[7c] the SAME ticker is SKIPPED on the very next call (within the 30-day cooldown) - "
      "no Yahoo call wasted on it again (attempted=0: it was excluded from `missing` entirely)",
      _r7c["attempted"] == 0)

with industry_store._conn() as _conn:
    _conn.execute("UPDATE industry_unmapped SET checked_at = ? WHERE ticker = ?",
                   ((industries_job._now() - datetime.timedelta(days=31)).isoformat(), "NOINDCO"))

with mock.patch.object(industries_job, "_every_company_ticker", return_value=["NOINDCO", "KEEPME"]), \
     mock.patch("yfinance.Ticker", _FakeTickerWithIndustry):
    _r7d = industries_job.fill_industry_names_from_yahoo(cap=10)
check("[7d] once the marker is >=30 days old, the ticker becomes eligible again and IS retried",
      _r7d["attempted"] == 1 and _r7d["filled"] == 1)
check("[7e] a ticker that NOW resolves to a real industry has its 'no industry on Yahoo' marker "
      "cleared (learn() removes it)",
      "NOINDCO" not in industry_store.no_industry_on_yahoo_since("2000-01-01T00:00:00+00:00"))


# ======================================================================
print(f"\nTASK 119 RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 119 FIXTURES PASSED")
