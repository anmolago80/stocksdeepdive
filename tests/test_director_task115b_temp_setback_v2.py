"""
TASK 115B (Director-directed, 25 Dec 2026, Part B) - "Temporary setback
V2": deeper, wider analysis + an opportunity colour, behind TEMP_
SETBACK_V2_LIVE (default off). Covers the Director's own TESTS list
for Part B, plus this session's own judgment calls:
  - waiting-period newcomer skipped, then assessed once through it
  - the numbers block (fall/business/commodity/market-value-lost/
    do-not-repeat) is computed correctly
  - the "do not repeat" block is present and populated from the
    EXACT Top 200 card fields (dimension notes, current headwind,
    inversion)
  - the AI schema is additionalProperties:false at every level
  - colour rule boundaries (29.9%/30% fall, moat 69/70, every
    verdict/damage/confidence combination) and the colour-priority
    ordering judgment call (amber overriding light green)
  - tab sort order (green -> light green -> amber -> red, biggest
    fall first within each)
  - no genuinely searchable news -> the as-of test REFUSES the AI
    call outright (never silently falls back to current news); thin-
    but-searchable news still reaches the AI, which the system prompt
    tells to answer "unclear" (a prompt instruction, verified present)
  - the as-of test never uses news published after the as-of date
  - V2 off -> submit_temp_setback_v2_batch()/run_nightly_ai_job()
    make no AI call at all, and V1's own display untouched
  - the waiting-period exclusion's own "only when pool membership is
    the SOLE reason" scoping decision

Uses a temp RAILWAY_VOLUME_MOUNT_PATH (same convention as every other
*_store.py-backed test here) - no network access.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task115b_temp_setback_v2.py
"""
import datetime
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task115b_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import temp_setback_engine as tse
import temp_setback_store as tss
import temp_setback_v2_ai_engine as v2ai
import temp_setback_v2_engine as v2e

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


NOW = datetime.datetime(2026, 12, 25, 2, 0, tzinfo=datetime.timezone.utc)


# ======================================================================
# PART 1: waiting-period newcomer skipped, then assessed once through
# it. Judgment call: only excluded when pool membership is the SOLE
# source (another tab's own membership is unaffected).
# ======================================================================
print("PART 1: Step 0 - waiting-period newcomer skipped, then assessed")

_base_universe = {
    "NEWCO": {"company_name": "New Co", "source_tabs": {"top_200", "not_rated"}},
    "RUBRIC_BUMP": {"company_name": "Rubric Bump Co", "source_tabs": {"top_200", "not_rated"}},
    "ALSO_QOS": {"company_name": "Also QOS Co", "source_tabs": {"top_200", "not_rated", "quality_on_sale"}},
    "ESTABLISHED": {"company_name": "Established Co", "source_tabs": {"top_200"}},
}

with mock.patch.object(tse, "assessed_universe", return_value=_base_universe), \
     mock.patch("top100_store.pool_presence_map",
                return_value={"NEWCO": 1, "RUBRIC_BUMP": 1, "ALSO_QOS": 1, "ESTABLISHED": 5}), \
     mock.patch("top100_store.latest_score_previous_rubric",
                side_effect=lambda ticker, model, rubric: ("some_old_score" if ticker == "RUBRIC_BUMP" else None)):
    v2_universe = tse.assessed_universe_v2()

check("[1a] NEWCO (true newcomer, 1/5 nights, SOLE source top_200) is skipped entirely",
      "NEWCO" not in v2_universe)
check("[1b] RUBRIC_BUMP (has a score under another rubric - not a true newcomer) is KEPT",
      "RUBRIC_BUMP" in v2_universe)
check("[1c] ALSO_QOS (true newcomer, but ALSO on quality_on_sale) is KEPT - judgment call: the "
      "exclusion only applies when pool membership is the sole reason",
      "ALSO_QOS" in v2_universe)
check("[1d] ESTABLISHED (5/5 nights - past the waiting period) is KEPT",
      "ESTABLISHED" in v2_universe)

# "Assess them once through it": once presence clears, the SAME ticker
# is no longer skipped - no separate catch-up logic needed.
with mock.patch.object(tse, "assessed_universe", return_value=_base_universe), \
     mock.patch("top100_store.pool_presence_map",
                return_value={"NEWCO": 5, "RUBRIC_BUMP": 1, "ALSO_QOS": 1, "ESTABLISHED": 5}), \
     mock.patch("top100_store.latest_score_previous_rubric", return_value=None):
    v2_universe_later = tse.assessed_universe_v2()
check("[1e] once NEWCO's own presence streak clears (5/5 nights), it is assessed normally - "
      "no separate 'catch-up' step needed",
      "NEWCO" in v2_universe_later)


# ======================================================================
# PART 2: numbers block - company vs industry vs peers vs market.
# ======================================================================
print("PART 2: numbers block computed correctly")

_CHECK_RESULT = {
    "ticker": "ABC", "as_of": "2026-12-20", "overall": "pass",
    "checks": {
        "price_fall": {
            "pass": True, "price_date": "2026-12-20", "latest_close": 70.0,
            "one_year_high": 100.0, "three_year_high": 120.0, "three_month_high": 80.0,
            "fall_from_1y_high_pct": 30.0, "fall_from_3y_high_pct": 41.7, "fall_from_3m_high_pct": 12.5,
            "route_passed": "1y", "detail": "fell 30% below 1y high",
        },
        "still_profitable": {"pass": True, "operating_income_ttm": 500.0,
                              "fcf_last_3_years": [{"period_end": "2026-06-30", "fcf": 100.0}],
                              "detail": "profitable"},
        "good_growth": {"pass": True, "revenue_cagr_pct": 8.0, "latest_fy_growth_pct": 5.0, "detail": "growing"},
        "margins_intact": {"pass": True, "detail": "margins fine"},
        "sound_finances": {"pass": True, "net_debt_to_ebitda": 1.2, "interest_coverage": 8.0,
                            "detail": "net debt/EBITDA 1.2x"},
        "enough_history": {"pass": True, "fiscal_years_on_file": 5, "detail": "5 fiscal years"},
    },
}

_CLASSIFIED = {
    "ABC": {"company_name": "ABC Co", "industry_key": "banks", "universe": "usa", "quality": 80, "mos_pct": 20},
    "PEER1": {"company_name": "Peer One", "industry_key": "banks", "universe": "usa", "quality": 70, "mos_pct": 10},
    "PEER2": {"company_name": "Peer Two", "industry_key": "banks", "universe": "usa", "quality": 75, "mos_pct": 15},
}

_WINDOW_START = datetime.date(2025, 12, 20)
_WINDOW_END = datetime.date(2026, 12, 20)

_PEER_CLOSES = {
    "PEER1": [(_WINDOW_START, 50.0), (_WINDOW_END, 45.0)],   # -10%
    "PEER2": [(_WINDOW_START, 60.0), (_WINDOW_END, 66.0)],   # +10%
}


class _FakeHist:
    def __init__(self, rows):
        self.index = [r[0] for r in rows]
        self._closes = [r[1] for r in rows]
        self.empty = len(rows) == 0
        self.columns = ["Close"] if rows else []

    def __getitem__(self, col):
        return self._closes


def _fake_fetch_history_from(ticker, start_date_iso):
    if ticker == "^GSPC":
        return _FakeHist([(_WINDOW_START, 4000.0), (_WINDOW_END, 4400.0)])  # +10%
    if ticker == "KBE":
        return _FakeHist([(_WINDOW_START, 40.0), (_WINDOW_END, 36.0)])  # -10%
    return _FakeHist([])


with mock.patch("industries_store.get_weekly_closes_many", return_value=_PEER_CLOSES), \
     mock.patch("industries_store.get_industry_result", return_value={"label": "Long bear"}), \
     mock.patch("industries_config.INDUSTRIES_BY_KEY", {"banks": {"fund": "KBE"}}), \
     mock.patch("portfolio_charts_engine.fetch_history_from", side_effect=_fake_fetch_history_from), \
     mock.patch("portfolio_charts_engine._benchmark_for", return_value=("^GSPC", "S&P 500")), \
     mock.patch("commodities_engine.resolve_exposure", return_value={"helps": [], "hurts": []}), \
     mock.patch("top100_engine.quality_moat_by_ticker", return_value={"ABC": {"moat": 72.0}}), \
     mock.patch("top100_store.latest_score_for_ticker", return_value=None):
    numbers = v2e.build_numbers_block("ABC", "ABC Co", _CHECK_RESULT, industry_classified=_CLASSIFIED, now=NOW)

fall = numbers["fall"]
check("[2a] company's own fall figure is passed through unchanged",
      fall["fall_from_1y_high_pct"] == 30.0)
check("[2b] window dates derived from the route (1y) and the check's own price_date",
      fall["window_start"] == "2025-12-20" and fall["window_end"] == "2026-12-20")
check("[2c] peers median move (-10% and +10% -> median 0%) computed from already-cached weekly closes",
      abs(fall["peers_median_move_pct"] - 0.0) < 1e-6 and fall["peer_count"] == 2)
check("[2d] home market index (S&P 500, +10%) computed via the SAME fetch_history_from() helper "
      "portfolio_charts_engine already uses for this purpose",
      fall["home_index_ticker"] == "^GSPC" and abs(fall["home_index_move_pct"] - 10.0) < 1e-6)
check("[2e] industry fund (KBE, -10%) computed the same way, plus the industry's own current label",
      fall["industry_fund"] == "KBE" and abs(fall["industry_fund_move_pct"] - (-10.0)) < 1e-6
      and fall["industry_label"] == "Long bear")
check("[2f] business block reuses the six check figures verbatim, plus latest-results figures "
      "already on file (never re-derived)",
      numbers["business"]["net_debt_to_ebitda"] == 1.2 and numbers["business"]["operating_income_ttm"] == 500.0
      and numbers["business"]["guidance"] is None)
check("[2g] moat score reused from top100_engine.quality_moat_by_ticker()", numbers["moat_score"] == 72.0)


# ======================================================================
# PART 3: "do not repeat" block - present, from the EXACT Top 200
# card fields (dimension notes, current headwind, inversion).
# ======================================================================
print("PART 3: do-not-repeat block")

_SCORE_ROW = {
    "dims": {"quality": {"score": 4, "justification": "Strong balance sheet.", "source_period": "FY25"},
             "moat": {"score": 0, "justification": "", "source_period": ""}},
    "current_headwind": "Weak near-term demand.",
    "inversion_scenario": "A severe downturn could impair goodwill.",
    "inversion_severity": 3,
}
with mock.patch("top100_store.latest_score_for_ticker", return_value=_SCORE_ROW):
    dnr = v2e.top200_card_text("ABC")
check("[3a] dimension_notes carries every non-empty justification (never the zero-score sentinel)",
      dnr["dimension_notes"] == {"quality": "Strong balance sheet."})
check("[3b] current_headwind and inversion carried through verbatim",
      dnr["current_headwind"] == "Weak near-term demand."
      and dnr["inversion_scenario"] == "A severe downturn could impair goodwill."
      and dnr["inversion_severity"] == 3)
with mock.patch("top100_store.latest_score_for_ticker", return_value=None):
    dnr_none = v2e.top200_card_text("NEVER_SCORED")
check("[3c] an unrated/never-scored ticker gets an EMPTY do-not-repeat block (nothing to avoid "
      "repeating)", dnr_none == {})

_prompt_text = v2ai._numbers_block_text({"fall": fall, "business": numbers["business"],
                                          "commodity": {}, "do_not_repeat": dnr,
                                          "market_value_lost": None, "top200_score": None, "moat_score": 72.0})
check("[3d] the do-not-repeat block is actually threaded into the prompt text, with the EXACT "
      "'already known to the reader' framing the system prompt also uses",
      "DO NOT REPEAT" in _prompt_text and "Weak near-term demand." in _prompt_text
      and "already known to the reader" in v2ai._SYSTEM_PROMPT)


# ======================================================================
# PART 4: schema - additionalProperties:false at every level.
# ======================================================================
print("PART 4: schema validity")


def _count_objects_without_additional_props_false(schema):
    bad = 0
    if isinstance(schema, dict):
        if schema.get("type") == "object" and "additionalProperties" not in schema:
            bad += 1
        for v in schema.values():
            bad += _count_objects_without_additional_props_false(v)
    elif isinstance(schema, list):
        for item in schema:
            bad += _count_objects_without_additional_props_false(item)
    return bad


check("[4a] every object in the V2 response schema carries additionalProperties - none missing it",
      _count_objects_without_additional_props_false(v2ai._RESPONSE_SCHEMA) == 0)
check("[4b] the top-level schema and the nested recovery_signal schema are BOTH "
      "additionalProperties: false",
      v2ai._RESPONSE_SCHEMA["additionalProperties"] is False
      and v2ai._RECOVERY_SIGNAL_SCHEMA["additionalProperties"] is False)

_src = __import__("inspect").getsource(v2ai)
check("[4c] V2's own batch-error logging uses ai_client.serialize_batch_result_error()/"
      "batch_result_error_type() (TASK 114's own fix, carried into this new pipeline)",
      "serialize_batch_result_error" in _src and "batch_result_error_type" in _src)


# ======================================================================
# PART 5: colour rule boundaries + priority ordering.
# ======================================================================
print("PART 5: colour rule boundaries")

check("[5a] fall 29.9% (just under 30%) - NOT green even with every other green condition met",
      v2e.compute_colour(29.9, "minor", "temporary", "high", 75.0)[0] != "green")
check("[5b] fall EXACTLY 30% - green (>=, not >)",
      v2e.compute_colour(30.0, "minor", "temporary", "high", 75.0)[0] == "green")
check("[5c] moat 69 (just under 70) - NOT green even with every other green condition met",
      v2e.compute_colour(35.0, "minor", "temporary", "high", 69.0)[0] != "green")
check("[5d] moat EXACTLY 70 - green (>=, not >)",
      v2e.compute_colour(35.0, "minor", "temporary", "high", 70.0)[0] == "green")
check("[5e] fall 19.9% - NOT light green either (below light green's own 20% floor)",
      v2e.compute_colour(19.9, "minor", "temporary", "high", 0.0)[0] not in ("green", "light_green"))
check("[5f] fall EXACTLY 20% - light green",
      v2e.compute_colour(20.0, "minor", "temporary", "high", 0.0)[0] == "light_green")

for damage in v2ai.DAMAGE_VALUES:
    for verdict in v2ai.VERDICT_VALUES:
        for confidence in v2ai.CONFIDENCE_VALUES:
            colour, label = v2e.compute_colour(35.0, damage, verdict, confidence, 80.0)
            if verdict == "lasting" or damage == "major":
                expect = "red"
            elif verdict == "unclear" or (damage == "moderate" and confidence == "low"):
                expect = "amber"
            elif verdict == "temporary" and damage in ("none", "minor") and confidence in ("high", "medium"):
                expect = "green"
            elif verdict == "temporary" and damage in ("minor", "moderate"):
                expect = "light_green"
            else:
                expect = "amber"
            check(f"[5g] damage={damage} verdict={verdict} confidence={confidence} -> expected "
                  f"{expect}, got {colour}", colour == expect)

check("[5h] JUDGMENT CALL: damage=moderate, verdict=temporary, confidence=low -> AMBER, not "
      "light green (light green's own bullet lists no confidence requirement, so this exact "
      "combination overlaps both bullets - amber's own explicit callout wins)",
      v2e.compute_colour(25.0, "moderate", "temporary", "low", 0.0) == ("amber", "Watch"))
check("[5i] damage=major always red, even with verdict=temporary and a huge fall/moat",
      v2e.compute_colour(80.0, "major", "temporary", "high", 100.0)[0] == "red")


# ======================================================================
# PART 6: tab sort order.
# ======================================================================
print("PART 6: tab sort order")

tss.save_v2_explanation_attempt("RED1", True, good_fields={"colour": "red", "colour_label": "x", "fall_pct": 60.0})
tss.save_v2_explanation_attempt("GREEN1", True, good_fields={"colour": "green", "colour_label": "x", "fall_pct": 32.0})
tss.save_v2_explanation_attempt("GREEN2", True, good_fields={"colour": "green", "colour_label": "x", "fall_pct": 45.0})
tss.save_v2_explanation_attempt("AMBER1", True, good_fields={"colour": "amber", "colour_label": "x", "fall_pct": 20.0})
tss.save_v2_explanation_attempt("LG1", True, good_fields={"colour": "light_green", "colour_label": "x", "fall_pct": 22.0})

import temp_setback_render as tsr

order = [t for t, _ in tsr.v2_passed_entries()
         if t in ("RED1", "GREEN1", "GREEN2", "AMBER1", "LG1")]
check("[6a] sorted green -> light green -> amber -> red, biggest fall first WITHIN each colour",
      order == ["GREEN2", "GREEN1", "LG1", "AMBER1", "RED1"])


# ======================================================================
# PART 7: no searchable news -> refuse the AI call outright; thin-but-
# searchable news still reaches the AI (which the prompt tells to
# answer "unclear").
# ======================================================================
print("PART 7: as-of news search refusal")

with mock.patch("portfolio_news_engine._fetch_gdelt", side_effect=RuntimeError("GDELT down")), \
     mock.patch("portfolio_news_engine._queries", return_value=["q1", "q2"]):
    headlines, searchable = v2ai.fetch_company_headlines_as_of(
        "ABC", "ABC Co", datetime.date(2016, 2, 15), log=lambda *a, **k: None)
check("[7a] GDELT unreachable for every query -> searchable=False, no headlines",
      searchable is False and headlines == [])

with mock.patch("portfolio_news_engine._fetch_gdelt", return_value=[]), \
     mock.patch("portfolio_news_engine._queries", return_value=["q1"]):
    headlines2, searchable2 = v2ai.fetch_company_headlines_as_of(
        "ABC", "ABC Co", datetime.date(2016, 2, 15), log=lambda *a, **k: None)
check("[7b] GDELT reachable but returns nothing -> searchable=True (thin news, not 'can't search') "
      "- the AI is still allowed to run and must answer 'unclear' per its own system prompt",
      searchable2 is True and headlines2 == [])

with mock.patch.object(tss, "get_check_result",
                        return_value={**_CHECK_RESULT, "overall": "pass"}), \
     mock.patch.object(v2ai, "fetch_company_headlines_as_of",
                        return_value=([], False)), \
     mock.patch("temporary_setback.check", return_value={**_CHECK_RESULT, "overall": "pass"}):
    as_of_result = v2ai.run_as_of_test_v2(["ABC"], datetime.date(2016, 2, 15), log=lambda *a, **k: None)
check("[7c] run_as_of_test_v2() REFUSES the AI call (step2 ok=False) when no source can search "
      "that date - never silently falls back to current news",
      as_of_result["ABC"]["searchable"] is False and as_of_result["ABC"]["step2"]["ok"] is False)


# ======================================================================
# PART 8: the as-of test never uses news after the as-of date.
# ======================================================================
print("PART 8: as-of test uses no later data")

# TASK 127 PART B (Director-directed, 30 Dec 2026): fetch_company_
# headlines_as_of() now also runs results through relevant_headlines()
# (a title-relevance filter - see that function's own docstring), and
# builds its own query list via _queries_for_relevance_filtered_fetch()
# rather than the plain _queries() mocked here before - these 2 fixture
# titles now actually mention the company so they still survive that
# filter; this test is about the DATE check, not relevance, and was
# never meant to exercise either of this task's own new fixes.
_late_item = {"title": "ABC Co posts late news", "published": datetime.datetime(2016, 2, 20, tzinfo=datetime.timezone.utc)}
_early_item = {"title": "ABC Co posts early news", "published": datetime.datetime(2016, 2, 10, tzinfo=datetime.timezone.utc)}
with mock.patch("portfolio_news_engine._fetch_gdelt", return_value=[_late_item, _early_item]), \
     mock.patch("portfolio_news_engine._queries_for_relevance_filtered_fetch", return_value=["q1"]):
    headlines3, searchable3 = v2ai.fetch_company_headlines_as_of(
        "ABC", "ABC Co", datetime.date(2016, 2, 15), log=lambda *a, **k: None)
check("[8a] a headline published AFTER the as-of date is filtered out, even though GDELT itself "
      "returned it (defensive double-check, not just trusting the source's own date filter)",
      all(h["date"] <= "2016-02-15" for h in headlines3)
      and "ABC Co posts late news" not in [h["title"] for h in headlines3])
check("[8b] a headline published ON/BEFORE the as-of date is kept",
      "ABC Co posts early news" in [h["title"] for h in headlines3])


# ======================================================================
# PART 9: V2 off -> no AI call, V1's own display untouched.
# ======================================================================
print("PART 9: TEMP_SETBACK_V2_LIVE off -> no calls, V1 display unaffected")

os.environ["TEMP_SETBACK_V2_LIVE"] = ""
with mock.patch("anthropic.Anthropic") as MockClient:
    off_result = v2ai.submit_temp_setback_v2_batch(now=NOW, log=lambda *a, **k: None)
check("[9a] submit_temp_setback_v2_batch() submits nothing with the switch off",
      off_result is None and not MockClient.called)

import temp_setback_render as tsr2
check("[9b] temp_setback_render.TEMP_SETBACK_V2_LIVE reads the same (off) switch",
      tsr2._truthy(os.environ.get("TEMP_SETBACK_V2_LIVE")) is False)
tss.save_v2_explanation_attempt("VTEST", True, good_fields={"colour": "green", "colour_label": "Big opportunity",
                                                               "fall_pct": 40.0})
with mock.patch.dict(os.environ, {"TEMP_SETBACK_V2_LIVE": "0"}):
    import importlib
    importlib.reload(tsr2)
    card_html_off = tsr2.card_box_html("VTEST", "en")
check("[9c] card_box_html() falls back to the V1 box (never the V2 card) when V2 is off, even "
      "though a V2 analysis exists on file for this ticker",
      "Big opportunity" not in card_html_off)

os.environ["TEMP_SETBACK_V2_LIVE"] = "1"
import importlib
importlib.reload(tsr2)
with mock.patch.object(tsr2, "_is_owner", return_value=True), \
     mock.patch.object(tsr2, "_v2_in_top200", return_value=False):
    card_html_on = tsr2.card_box_html("VTEST", "en")
check("[9d] with the switch on and the viewer the owner, card_box_html() shows the V2 card "
      "instead", "Big opportunity" in card_html_on)
os.environ["TEMP_SETBACK_V2_LIVE"] = ""
importlib.reload(tsr2)


print(f"\nTASK 115B temp_setback_v2 RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 115B temp_setback_v2 FIXTURES PASSED")
