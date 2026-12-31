"""
TASK 135 Step 2 (Director-directed, owner-approved, 31 Dec 2026) -
Temporary setback tab upgrade. No change to Top 200 rules, scores,
ranking or selection anywhere in this task - every item below only
changes DISPLAY (A/B) or an existing Step 1/Step 2 CHECK/re-send rule
(C/D), never Top 100's own scoring/selection engines.

A. Standard cards - temp_setback_render._render_standard_cards()
   replaces _entry_card_html() (removed): a RATED entry gets the SAME
   top100_render._render_row() every other tab uses (with the setback
   box embedded, same as always); an unrated entry gets the site's own
   standard "Not rated" card (_not_rated_row_html()/_not_rated_row_
   detail()), also with the setback box. Filters/sort/empty-state
   untouched.
B. V2 "market belief vs evidence" - two new required AI fields
   (market_expectation_sentence/evidence_against_sentence), validated
   for invented numbers same as every other V2 field, shown under one
   "Market view vs evidence" label in the card and full analysis, old
   stored V2 rows (missing these 2 keys) still render fine.
C. Narrow margin rule - _check_margins_intact() gets a second pass
   route (latest margin > 0, 5-year average >= 15%, good_growth
   passes), computed only when the original 70%-of-average route
   already failed. Cyclical gems never calls this function at all.
D. Insufficient-information re-send fix - a ticker that only ever came
   back insufficient/judged lasting is re-sent only on 4 real triggers
   (headline fingerprint changed, new results period, price fell a
   further 10%, or 7 days elapsed) - never on every single run.

All fixtures are synthetic. No outbound network - every AI/fetch call
below is mocked.

Run: python3 tests/test_director_task135_setback_upgrade.py
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_TESTVOL = tempfile.mkdtemp(prefix="task135_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TESTVOL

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


import temp_setback_ai_engine as tsa  # noqa: E402
import temp_setback_render as tsr  # noqa: E402
import temp_setback_store as tss  # noqa: E402
import temp_setback_v2_ai_engine as tsv2  # noqa: E402
import temporary_setback as tset  # noqa: E402
import top100_engine as te  # noqa: E402
import top100_render as tr  # noqa: E402
import top100_store as ts  # noqa: E402

_NOW = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)


# ======================================================================
# PART A: standard card parity.
# ======================================================================
print("PART A: standard card parity + filters/sort unchanged")

check("[A0] _entry_card_html is gone - removed, not just unused",
      not hasattr(tsr, "_entry_card_html"))
check("[A0b] the 'Checks passed' i18n key is no longer referenced anywhere in temp_setback_render.py",
      "checks_passed_label" not in open(os.path.join(REPO_ROOT, "temp_setback_render.py")).read())

_dims = {k: {"score": 4, "justification": "j", "source_period": "FY25"} for k in te.DIMENSION_KEYS}
ts.save_pool(
    [{"ticker": "AAA", "company_name": "Alpha Co", "universe": "S&P 500", "value_score": 80.0,
      "mos_pct": 40.0, "price": 10.0, "intrinsic_value": 14.0, "currency": "USD",
      "generated_at": _NOW.isoformat(), "pool_selection_rule": "freshest_v1"}],
    as_of=_NOW.strftime("%Y-%m-%d"),
)
ts.save_score(ticker="AAA", quarter="RP2026-09-30-AAA", model=te.MODEL_TOP100, rubric_version=te.RUBRIC_VERSION,
              dims=_dims, not_rated=False, inversion_scenario=None, inversion_severity=None,
              prompt="{}", raw_response="{}", market_structure="monopoly", one_foot_hurdle="yes",
              munger_quality="yes", big_wave="tailwind")

_enriched = {r["ticker"]: r for r in tr._enriched_pool()}
check("[A1] AAA is enriched as a RATED row (composite present, not not_rated)",
      _enriched["AAA"].get("composite") is not None
      and not (_enriched["AAA"].get("score_row") or {}).get("not_rated"))

_render_row_calls = []
with mock.patch.object(tr, "_render_row", side_effect=lambda *a, **k: _render_row_calls.append((a, k))), \
     mock.patch.object(tr, "_not_rated_row_html") as _mock_not_rated:
    tsr._render_standard_cards([{"ticker": "AAA", "company_name": "Alpha Co"}], "en")
check("[A2] a RATED entry dispatches to top100_render._render_row() (the SAME card the other tabs use)",
      len(_render_row_calls) == 1 and not _mock_not_rated.called)
_rr_args, _rr_kwargs = _render_row_calls[0]
check("[A3] _render_row() is called with the SAME enriched row shape _enriched_pool() itself returns "
      "for AAA (same composite and score_row values - the SAME enrichment pipeline, never a second, "
      "independently re-derived row)",
      _rr_args[1]["ticker"] == "AAA" and _rr_args[1]["composite"] == _enriched["AAA"]["composite"]
      and _rr_args[1]["score_row"] == _enriched["AAA"]["score_row"])

# Unrated entry (never pooled/scored at all) -> the standard "Not rated" card.
_render_row_calls.clear()
_not_rated_calls = []
with mock.patch.object(tr, "_render_row", side_effect=lambda *a, **k: _render_row_calls.append((a, k))), \
     mock.patch.object(tr, "_not_rated_row_html", side_effect=lambda *a, **k: _not_rated_calls.append((a, k)) or ""), \
     mock.patch.object(tr.top100_engine, "_build_best_by_ticker", return_value=({}, {})), \
     mock.patch("streamlit.markdown"):
    tsr._render_standard_cards([{"ticker": "ZZZNOTPOOLED", "company_name": "Zed Co"}], "en")
check("[A4] a never-pooled/never-scored entry dispatches to the standard NOT RATED card, never _render_row()",
      len(_render_row_calls) == 0 and len(_not_rated_calls) == 1)
check("[A5] that NOT RATED card's own detail carries the entry's own ticker/company name",
      _not_rated_calls[0][0][0]["ticker"] == "ZZZNOTPOOLED"
      and _not_rated_calls[0][0][0]["company_name"] == "Zed Co")

# Both paths embed the setback box (card_box_html) - confirmed by source
# inspection (card_box_html is called unconditionally inside both
# top100_render._render_row() and _not_rated_row_html(), unrelated to
# this task's own edits - grep-verified rather than re-reading 2000+
# lines of unrelated card markup).
_top100_src = open(os.path.join(REPO_ROOT, "top100_render.py")).read()
check("[A6] _render_row() embeds the setback box (card_box_html) - confirmed present in top100_render.py",
      "temp_setback_render.card_box_html(ticker, lang)" in _top100_src)
check("[A7] _not_rated_row_html() also embeds the setback box",
      '+ temp_setback_render.card_box_html(detail["ticker"], lang)' in _top100_src)

# Filters/sort/empty-state untouched - source-level confirmation (these
# lines are byte-for-byte unchanged by this task).
_tsr_src = open(os.path.join(REPO_ROOT, "temp_setback_render.py")).read()
check("[A8] the source-tab/universe/cause-type filter selectboxes are all still present",
      'key="ts_filter_source_tab"' in _tsr_src and 'key="ts_filter_universe"' in _tsr_src
      and 'key="ts_filter_cause"' in _tsr_src)
check("[A9] passed_entries() still sorts by price_fall_pct descending (biggest fall first)",
      "sort(key=lambda e: (e[\"price_fall_pct\"] is None, -(e[\"price_fall_pct\"] or 0)))" in _tsr_src)
check("[A10] the empty-state caption is still rendered for both the fully-empty and filtered-to-empty cases",
      _tsr_src.count('_t("temp_setback.empty", lang)') == 2)


# ======================================================================
# PART B: V2 "market belief vs evidence".
# ======================================================================
print()
print("PART B: V2 market belief vs evidence")

_schema_props = tsv2._RESPONSE_SCHEMA["properties"]
check("[B1] market_expectation_sentence/evidence_against_sentence are in the V2 schema",
      "market_expectation_sentence" in _schema_props and "evidence_against_sentence" in _schema_props
      and _schema_props["market_expectation_sentence"]["type"] == "string"
      and _schema_props["evidence_against_sentence"]["type"] == "string")
check("[B2] both are required",
      "market_expectation_sentence" in tsv2._RESPONSE_SCHEMA["required"]
      and "evidence_against_sentence" in tsv2._RESPONSE_SCHEMA["required"])
check("[B3] the system prompt asks for them",
      "market_expectation_sentence" in tsv2._SYSTEM_PROMPT and "evidence_against_sentence" in tsv2._SYSTEM_PROMPT)

_base_output = {
    "trigger_sentence": "t", "trigger_tags": ["other"], "trigger_other_text": "x", "scope": "company_specific",
    "scope_sentence": "s", "damage_to_long_term_earnings": "minor", "damage_sentence": "d",
    "can_absorb_sentence": "a", "earning_power_sentence": "e", "precedent_sentence": "none found",
    "market_expectation_sentence": "The market prices in permanent decline",
    "evidence_against_sentence": "Backlog is up 18% year over year",
    "verdict": "temporary", "confidence": "high",
    "recovery_signals": [{"signal": "x", "expected_timing": "y"}, {"signal": "z", "expected_timing": "w"}],
    "permanent_if": "p", "source_ids": ["h1"],
}
ok, reason = tsv2._validate_output_shape(_base_output)
check("[B4] a fully-populated output (incl. the 2 new fields) passes shape validation", ok)

_missing = dict(_base_output)
del _missing["market_expectation_sentence"]
ok2, reason2 = tsv2._validate_output_shape(_missing)
check("[B5] a missing market_expectation_sentence fails shape validation",
      not ok2 and "market_expectation_sentence" in reason2)

_invented = dict(_base_output)
_invented["evidence_against_sentence"] = "Backlog is up 37% year over year"
ok3, reason3 = tsv2._validate_no_invented_numbers(_invented, allowed_numbers=[18.0])
check("[B6] an invented number (37, not in allowed_numbers=[18.0]) INSIDE evidence_against_sentence "
      "is caught by the same number-invention scan every other V2 field already goes through",
      not ok3)
ok4, reason4 = tsv2._validate_no_invented_numbers(_base_output, allowed_numbers=[18.0])
check("[B7] the real 18.0 figure (present in allowed_numbers) passes",
      ok4)

# good_fields persists both new fields (store round-trip, already
# smoke-tested directly in PART A of this session - re-verified here
# as a formal check).
tss.save_v2_explanation_attempt("NEWCO", True, good_fields={
    "trigger_sentence": "t", "trigger_tags": ["other"], "scope": "company_specific",
    "damage_to_long_term_earnings": "minor", "can_absorb_sentence": "a", "earning_power_sentence": "e",
    "precedent_sentence": "none found", "market_expectation_sentence": "Market expects no recovery",
    "evidence_against_sentence": "Orders rebounded last quarter", "verdict": "temporary", "confidence": "high",
    "recovery_signals": [{"signal": "x", "expected_timing": "y"}], "permanent_if": "p", "source_ids": [],
    "colour": "green", "colour_label": "Green", "fall_pct": 10.0, "moat_score": 50.0, "cost_usd": 0.01,
})
_explanation = tss.get_v2_explanation("NEWCO")
check("[B8] a saved V2 explanation round-trips both new fields exactly",
      _explanation["market_expectation_sentence"] == "Market expects no recovery"
      and _explanation["evidence_against_sentence"] == "Orders rebounded last quarter")
_card_html = tsr.v2_card_html("NEWCO", "en")
_full_html = tsr.v2_full_analysis_html("NEWCO", "en")
check("[B9] the V2 card shows both sentences under the 'Market view vs evidence' label",
      "Market view vs evidence" in _card_html and "Market expects no recovery" in _card_html
      and "Orders rebounded last quarter" in _card_html)
check("[B10] the V2 full analysis also shows both sentences under the same label",
      "Market view vs evidence" in _full_html and "Market expects no recovery" in _full_html
      and "Orders rebounded last quarter" in _full_html)

# Old stored V2 answer (predates this task, missing both new columns
# entirely at the SQL level, not merely empty strings) still renders.
_conn = tss._conn()
_conn.execute(
    "INSERT INTO temp_setback_v2_explanations (ticker, trigger_sentence, scope, "
    "damage_to_long_term_earnings, can_absorb_sentence, earning_power_sentence, precedent_sentence, "
    "verdict, confidence, permanent_if, last_good_at) VALUES "
    "('OLDCO', 'trig', 'company_specific', 'minor', 'absorb', 'power', 'none found', "
    "'temporary', 'high', 'perm', '2026-01-01')")
_conn.commit()
_conn.close()
_raised = False
try:
    _old_card = tsr.v2_card_html("OLDCO", "en")
    _old_full = tsr.v2_full_analysis_html("OLDCO", "en")
except Exception:
    _raised = True
check("[B11] an old V2 row (missing the 2 new columns entirely) renders both card and full analysis "
      "with no exception", not _raised)
check("[B12] ... with no 'Market view vs evidence' line in the compact card (nothing to show)",
      "Market view vs evidence" not in _old_card)
check("[B13] ... but the full analysis still shows the label itself (value simply empty)",
      "Market view vs evidence" in _old_full)


# ======================================================================
# PART C: narrow margin rule.
# ======================================================================
print()
print("PART C: narrow margin rule in _check_margins_intact")


def _bundle_with_margins(revenue, oi):
    import pandas as pd
    dates = [f"202{6 - i}-06-30" for i in range(5)]
    income = pd.DataFrame({"dummy": [0] * 5}, index=dates)
    oi_map = dict(zip(dates, oi))
    rev_map = dict(zip(dates, revenue))
    return {"income": income}, oi_map, rev_map


_rev = [1085.0, 1005.0, 930.0, 860.0, 800.0]

# Example 1: avg=20.0%, latest=13.0%, growth passes -> PASS (route B).
_oi1 = [13.0 / 100 * _rev[0]] + [21.75 / 100 * r for r in _rev[1:]]
_bundle1, _oi_map1, _rev_map1 = _bundle_with_margins(_rev, _oi1)
with mock.patch.object(tset.ace, "series_by_date",
                        side_effect=lambda df, col: _oi_map1 if col == "operating_income" else _rev_map1), \
     mock.patch.object(tset, "_check_good_growth", return_value={"pass": True, "detail": "growth ok"}):
    _r1 = tset._check_margins_intact(_bundle1)
check("[C1] avg 20.0%, latest 13.0%, growth passes -> PASS",
      _r1["pass"] is True and abs(_r1["trailing_avg_operating_margin_pct"] - 20.0) < 0.01)
check("[C1b] detail matches the Director's own exact example text",
      _r1["detail"] == "margin dip allowed: strong 5-yr average 20.0%, growth intact")

# Example 2: avg=8%, latest=4% -> FAIL (regardless of growth).
_oi2 = [4.0 / 100 * _rev[0]] + [8.4 / 100 * r for r in _rev[1:]]  # avg works out near 8%
_oi2 = [0.04 * _rev[0], 0.084 * _rev[1], 0.084 * _rev[2], 0.084 * _rev[3], 0.084 * _rev[4]]
# Recompute exactly: want avg=8%, latest=4% -> others average (5*8-4)/4=9%.
_oi2 = [0.04 * _rev[0]] + [0.09 * r for r in _rev[1:]]
_bundle2, _oi_map2, _rev_map2 = _bundle_with_margins(_rev, _oi2)
with mock.patch.object(tset.ace, "series_by_date",
                        side_effect=lambda df, col: _oi_map2 if col == "operating_income" else _rev_map2), \
     mock.patch.object(tset, "_check_good_growth", return_value={"pass": True, "detail": "growth ok"}):
    _r2 = tset._check_margins_intact(_bundle2)
check("[C2] avg ~8%, latest 4% -> FAIL even with growth passing",
      _r2["pass"] is False)

# Example 3: avg=20.0%, latest=13.0%, growth FAILS -> FAIL.
with mock.patch.object(tset.ace, "series_by_date",
                        side_effect=lambda df, col: _oi_map1 if col == "operating_income" else _rev_map1), \
     mock.patch.object(tset, "_check_good_growth", return_value={"pass": False, "detail": "growth bad"}):
    _r3 = tset._check_margins_intact(_bundle1)
check("[C3] avg 20.0%, latest 13.0%, growth FAILS -> FAIL",
      _r3["pass"] is False)

# The original 70%-of-average route is untouched - a healthy, stable
# margin profile still passes without ever needing route B.
_oi_healthy = [0.1567 * r for r in _rev]
_bundle_h, _oi_map_h, _rev_map_h = _bundle_with_margins(_rev, _oi_healthy)
with mock.patch.object(tset.ace, "series_by_date",
                        side_effect=lambda df, col: _oi_map_h if col == "operating_income" else _rev_map_h), \
     mock.patch.object(tset, "_check_good_growth") as _mock_growth:
    _r_healthy = tset._check_margins_intact(_bundle_h)
check("[C4] a flat, healthy margin (latest within 70% of average) passes via the ORIGINAL route alone "
      "- _check_good_growth() is never even called", _r_healthy["pass"] is True and not _mock_growth.called)

# Cyclical gems never calls this function at all.
_cge_src = open(os.path.join(REPO_ROOT, "cyclical_gems_engine.py")).read()
check("[C5] cyclical_gems_engine.py never calls temporary_setback._check_margins_intact "
      "(its own margin-shaped checks - check_low_cost_producer/check_operating_leverage - are separate)",
      "_check_margins_intact" not in _cge_src)


# ======================================================================
# PART D: insufficient-information re-send fix.
# ======================================================================
print()
print("PART D: insufficient-ticker re-send fix")

tss.save_universe([{"ticker": "INSUFF", "company_name": "Insuff Co", "source_tabs": ["top_200"]}])
tss.save_check_result("INSUFF", {"overall": "pass",
                                   "checks": {"price_fall": {"fall_from_3y_high_pct": 30.0, "latest_close": 7.0}}})
tss.save_insufficient_attempt("INSUFF", "h1,h2", 7.0, "2026-09-30")
_conn = tss._conn()
_conn.execute("UPDATE temp_setback_explanations SET insufficient_checked_at = ? WHERE ticker = 'INSUFF'",
              ((_NOW - timedelta(days=1)).isoformat(),))
_conn.commit()
_conn.close()

_explanation_insuff = tss.get_explanation("INSUFF")
check("[D1] an insufficient attempt is recorded WITHOUT ever setting last_good_at",
      _explanation_insuff["last_good_at"] is None and _explanation_insuff["insufficient_checked_at"] is not None)
check("[D2] passed_step2_tickers() never includes an insufficient-only ticker",
      "INSUFF" not in tss.passed_step2_tickers())

with mock.patch.object(tsa.temporary_setback, "latest_known_period_end", return_value="2026-09-30"), \
     mock.patch.object(tsa, "fetch_company_headlines", return_value=[{"id": "h1"}, {"id": "h2"}]):
    _groups_noop = tsa._refresh_classification(now=_NOW)
check("[D3] nothing changed (same fingerprint/period/price, only 1 day elapsed) -> NOT re-sent",
      "INSUFF" not in _groups_noop["insufficient_resend"] and "INSUFF" in _groups_noop["skipped"])

tss.save_check_result("INSUFF", {"overall": "pass",
                                   "checks": {"price_fall": {"fall_from_3y_high_pct": 30.0, "latest_close": 6.0}}})
with mock.patch.object(tsa.temporary_setback, "latest_known_period_end", return_value="2026-09-30"), \
     mock.patch.object(tsa, "fetch_company_headlines", return_value=[{"id": "h1"}, {"id": "h2"}]):
    _groups_price = tsa._refresh_classification(now=_NOW)
check("[D4] price fell a further 10%+ (7.0 -> 6.0) -> re-sent, reason=price_fell",
      "INSUFF" in _groups_price["insufficient_resend"] and _groups_price["insufficient_reasons"]["price_fell"] == 1)

tss.save_check_result("INSUFF", {"overall": "pass",
                                   "checks": {"price_fall": {"fall_from_3y_high_pct": 30.0, "latest_close": 7.0}}})
with mock.patch.object(tsa.temporary_setback, "latest_known_period_end", return_value="2026-12-31"), \
     mock.patch.object(tsa, "fetch_company_headlines", return_value=[{"id": "h1"}, {"id": "h2"}]):
    _groups_results = tsa._refresh_classification(now=_NOW)
check("[D5] a new results period appeared (2026-12-31 > 2026-09-30) -> re-sent, reason=new_results",
      "INSUFF" in _groups_results["insufficient_resend"]
      and _groups_results["insufficient_reasons"]["new_results"] == 1)

with mock.patch.object(tsa.temporary_setback, "latest_known_period_end", return_value="2026-09-30"), \
     mock.patch.object(tsa, "fetch_company_headlines", return_value=[{"id": "h1"}, {"id": "h3"}]):
    _groups_fp = tsa._refresh_classification(now=_NOW)
check("[D6] the headline set changed (h1,h2 -> h1,h3) -> re-sent, reason=fingerprint_changed",
      "INSUFF" in _groups_fp["insufficient_resend"]
      and _groups_fp["insufficient_reasons"]["fingerprint_changed"] == 1)

_conn = tss._conn()
_conn.execute("UPDATE temp_setback_explanations SET insufficient_checked_at = ? WHERE ticker = 'INSUFF'",
              ((_NOW - timedelta(days=8)).isoformat(),))
_conn.commit()
_conn.close()
with mock.patch.object(tsa.temporary_setback, "latest_known_period_end", return_value="2026-09-30"), \
     mock.patch.object(tsa, "fetch_company_headlines", return_value=[{"id": "h1"}, {"id": "h2"}]):
    _groups_days = tsa._refresh_classification(now=_NOW)
check("[D7] 7+ days elapsed (8 days) since the last check -> re-sent, reason=days_elapsed",
      "INSUFF" in _groups_days["insufficient_resend"]
      and _groups_days["insufficient_reasons"]["days_elapsed"] == 1)

# A ticker with NO insufficient history yet (first-ever check pending)
# is unaffected - still lands in safety_net, same as before this task.
tss.save_universe([{"ticker": "INSUFF", "company_name": "Insuff Co", "source_tabs": ["top_200"]},
                    {"ticker": "BRANDNEW", "company_name": "Brand New Co", "source_tabs": ["top_200"]}])
tss.save_check_result("BRANDNEW", {"overall": "pass",
                                     "checks": {"price_fall": {"fall_from_3y_high_pct": 30.0, "latest_close": 5.0}}})
with mock.patch.object(tsa.temporary_setback, "latest_known_period_end", return_value=None), \
     mock.patch.object(tsa, "fetch_company_headlines", return_value=[]):
    _groups_new = tsa._refresh_classification(now=_NOW)
check("[D8] a ticker never checked at all (no insufficient history) still lands in safety_net, "
      "unaffected by this task's own new branch", "BRANDNEW" in _groups_new["safety_net"])

# A real good-cause ticker (last_good_at set) is completely unaffected
# by the new branch - it never enters it at all.
tss.save_universe([{"ticker": "INSUFF", "company_name": "Insuff Co", "source_tabs": ["top_200"]},
                    {"ticker": "GOODCO", "company_name": "Good Co", "source_tabs": ["top_200"]}])
tss.save_check_result("GOODCO", {"overall": "pass",
                                   "checks": {"price_fall": {"fall_from_3y_high_pct": 30.0, "latest_close": 9.0}}})
tss.save_explanation_attempt("GOODCO", True, good_fields={
    "cause_type": "market_fear", "cause_sentence": "x", "why_temporary": "y",
    "what_would_make_permanent": "z", "source_ids": [], "cost_usd": 0.01, "price": 9.0,
    "period_end": "2026-09-30",
})
with mock.patch.object(tsa.temporary_setback, "latest_known_period_end", return_value="2026-09-30"), \
     mock.patch.object(tsa, "fetch_company_headlines", return_value=[]):
    _groups_good = tsa._refresh_classification(now=_NOW)
check("[D9] a real good-cause ticker with nothing changed lands in skipped, never insufficient_resend",
      "GOODCO" in _groups_good["skipped"] and "GOODCO" not in _groups_good["insufficient_resend"])


print()
print(f"TASK 135 STEP 2 RESULTS: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
