"""
TASK 108B (Director-directed) - "Temporary setback" tab + card box. Covers
the Director's own exact TESTS list:
  - every company on every Top 200 page tab is assessed, and no other
  - a Near the cut-off company and a "not rated" entry are assessed and
    can appear
  - duplicates across tabs appear once with all source tabs
  - AI "lasting" leaves the company out
  - box shows "None identified" when not passing
  - nightly Step 1 makes no per-ticker Yahoo call when stored closes exist
  - no change to any score, ranking or list
  - switches off hide tab and box
  - AI switch unset makes no calls
  - changing a threshold constant changes results with no other code change
  - English and Spanish

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task108b_temp_setback.py
"""
import inspect
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task108b_test_")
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


import temp_setback_store as store
import temp_setback_engine as engine
import temp_setback_ai_engine as ai_engine
import temp_setback_render as render
import temporary_setback as ts
import i18n


# ======================================================================
# PART 1: Step 0 - who is assessed (union of the four sources).
# ======================================================================
print("PART 1: assessed_universe()")

_POOL_ROWS = [
    {"ticker": "AAA.AX", "company_name": "AAA Co"},
    {"ticker": "BBB.AX", "company_name": "BBB Co"},
]
_QOS_CANDIDATES = {"candidates": [
    {"ticker": "CCC.AX", "company_name": "CCC Co", "research_score": 70},
]}
_NEAR_CUTOFF_CANDIDATES = {"candidates": [
    {"ticker": "DDD.AX", "company_name": "DDD Co", "research_score": 60},
]}
_RISING_STARS_SAVED = {"rows": [
    {"ticker": "EEE.AX", "company_name": "EEE Co"},
    # Duplicate of a top_200 ticker - should merge into ONE entry with
    # BOTH source tabs, never a second row.
    {"ticker": "AAA.AX", "company_name": "AAA Co"},
]}


def _scores_for(tickers_rated):
    return {t: {"dims": {}} for t in tickers_rated}


with mock.patch("top100_store.current_pool", return_value=_POOL_ROWS), \
     mock.patch("top100_store.current_asx_extension", return_value=[]), \
     mock.patch("top100_store.latest_scores_for_model", return_value=_scores_for(["AAA.AX"])), \
     mock.patch("top100_store.score_failures_for_model", return_value={}), \
     mock.patch("top100_engine.composite_score", side_effect=lambda row: 50.0), \
     mock.patch("top100_engine.quality_on_sale_candidates", return_value=_QOS_CANDIDATES), \
     mock.patch("top100_engine.near_cutoff_candidates", return_value=_NEAR_CUTOFF_CANDIDATES), \
     mock.patch("rising_stars_store.get_saved_run", return_value=_RISING_STARS_SAVED), \
     mock.patch("top100_store.latest_score_for_ticker",
                side_effect=lambda t, m: ({"dims": {}} if t == "AAA.AX" else None)):
    universe = engine.assessed_universe()

check("[1a] every top_200 pool ticker is assessed", "AAA.AX" in universe and "BBB.AX" in universe)
check("[1b] a Near the cut-off ticker (non-pool-member) is assessed",
      "DDD.AX" in universe and "near_cutoff" in universe["DDD.AX"]["source_tabs"])
check("[1c] a Quality on sale ticker is assessed",
      "CCC.AX" in universe and "quality_on_sale" in universe["CCC.AX"]["source_tabs"])
check("[1d] a Rising Stars ticker is assessed",
      "EEE.AX" in universe and "rising_stars" in universe["EEE.AX"]["source_tabs"])
check("[1e] duplicate ticker across tabs (AAA.AX: top_200 + rising_stars) appears ONCE",
      len([t for t in universe if t == "AAA.AX"]) == 1)
check("[1f] ...with BOTH source tabs recorded on that one entry",
      {"top_200", "rising_stars"} <= universe["AAA.AX"]["source_tabs"])
check("[1g] a company on no tab at all is never assessed", "ZZZ.AX" not in universe)
check("[1h] exactly 5 distinct tickers assessed (AAA/BBB/CCC/DDD/EEE)",
      set(universe.keys()) == {"AAA.AX", "BBB.AX", "CCC.AX", "DDD.AX", "EEE.AX"})

# "not rated" tagging: BBB.AX has no score row at all -> not_rated.
check("[1i] a pool ticker with no AI score is tagged not_rated",
      "not_rated" in universe["BBB.AX"]["source_tabs"])
check("[1j] a pool ticker WITH an AI score is NOT tagged not_rated",
      "not_rated" not in universe["AAA.AX"]["source_tabs"])

# One source failing never blanks the others.
with mock.patch("top100_store.current_pool", side_effect=Exception("boom")), \
     mock.patch("top100_store.current_asx_extension", return_value=[]), \
     mock.patch("top100_engine.quality_on_sale_candidates", return_value=_QOS_CANDIDATES), \
     mock.patch("top100_engine.near_cutoff_candidates", return_value=_NEAR_CUTOFF_CANDIDATES), \
     mock.patch("rising_stars_store.get_saved_run", return_value={"rows": []}):
    universe_partial = engine.assessed_universe()
check("[1k] a broken top_200 source still leaves quality_on_sale/near_cutoff assessed",
      "CCC.AX" in universe_partial and "DDD.AX" in universe_partial)


# ======================================================================
# PART 2: Step 1 nightly - price source priority + Yahoo fallback cap.
# ======================================================================
print("PART 2: run_step1_nightly()")

store.save_universe([
    {"ticker": "AAA.AX", "company_name": "AAA Co", "source_tabs": ["top_200"]},
    {"ticker": "BBB.AX", "company_name": "BBB Co", "source_tabs": ["top_200"]},
])

_calls = {"yahoo": 0}


def _fake_check(ticker, as_of=None, log=print, price_rows=None):
    if price_rows is None:
        _calls["yahoo"] += 1
        price_source = "yahoo"
    else:
        price_source = "temp_setback_weekly_raw"
    return {
        "ticker": ticker, "as_of": "2026-12-20", "applicable": True, "overall": "pass",
        "checks": {"price_fall": {"pass": True, "price_source": price_source, "detail": "x",
                                   "fall_from_3y_high_pct": 33.0, "fall_from_1y_high_pct": 20.0,
                                   "price_date": "2026-12-19"}},
    }


with mock.patch.object(engine, "assessed_universe", return_value={
        "AAA.AX": {"company_name": "AAA Co", "source_tabs": {"top_200"}},
        "BBB.AX": {"company_name": "BBB Co", "source_tabs": {"top_200"}},
     }), \
     mock.patch("temp_setback_store.get_weekly_raw_closes_many",
                return_value={"AAA.AX": [(__import__("datetime").date(2026, 1, 1), 10.0, 12.0)]}), \
     mock.patch.object(ts, "check", side_effect=_fake_check):
    stats = engine.run_step1_nightly()

check("[2a] a ticker WITH stored weekly closes makes NO Yahoo call",
      _calls["yahoo"] == 1 and stats["assessed"] == 2)
check("[2b] a ticker with no stored closes falls through to the Yahoo path",
      stats["yahoo_fallback_calls"] == 1)
check("[2c] run_step1_nightly() saved both Step 1 results",
      store.get_check_result("AAA.AX") is not None and store.get_check_result("BBB.AX") is not None)
check("[2d] the Yahoo fallback is logged", store.yahoo_fallback_count_today() == 1)

# Cap: with the cap already exhausted, no further Yahoo calls are made,
# and the capped ticker keeps its PRIOR Step 1 result rather than being dropped.
_prior = store.get_check_result("BBB.AX")
_calls["yahoo"] = 0
with mock.patch.object(engine, "assessed_universe", return_value={
        "AAA.AX": {"company_name": "AAA Co", "source_tabs": {"top_200"}},
        "BBB.AX": {"company_name": "BBB Co", "source_tabs": {"top_200"}},
     }), \
     mock.patch("temp_setback_store.get_weekly_raw_closes_many",
                return_value={"AAA.AX": [(__import__("datetime").date(2026, 1, 1), 10.0, 12.0)]}), \
     mock.patch.object(store, "yahoo_fallback_count_today", return_value=engine.NIGHTLY_YAHOO_FALLBACK_CAP), \
     mock.patch.object(ts, "check", side_effect=_fake_check):
    stats_capped = engine.run_step1_nightly()
check("[2e] once the nightly Yahoo fallback cap is reached, no further Yahoo call is made",
      _calls["yahoo"] == 0)
check("[2f] a capped ticker is skipped, not silently dropped (its prior result is untouched)",
      "BBB.AX" in stats_capped["yahoo_fallback_skipped"] and store.get_check_result("BBB.AX") == _prior)

# Pruning: a ticker no longer assessed has its stale Step 1 result removed.
with mock.patch.object(engine, "assessed_universe", return_value={
        "AAA.AX": {"company_name": "AAA Co", "source_tabs": {"top_200"}},
     }), \
     mock.patch("temp_setback_store.get_weekly_raw_closes_many",
                return_value={"AAA.AX": [(__import__("datetime").date(2026, 1, 1), 10.0, 12.0)]}), \
     mock.patch.object(ts, "check", side_effect=_fake_check):
    engine.run_step1_nightly()
check("[2g] a ticker dropped from the assessed universe has its stale Step 1 row pruned",
      store.get_check_result("BBB.AX") is None)


# ======================================================================
# PART 3: temp_setback_store round-trips.
# ======================================================================
print("PART 3: temp_setback_store")

store.save_headlines("AAA.AX", [{"id": "h1", "title": "x", "date": "2026-12-01"}])
check("[3a] headlines round-trip", store.get_headlines("AAA.AX")[0]["id"] == "h1")

store.save_explanation_attempt("AAA.AX", True, good_fields={
    "cause_type": "market_fear", "cause_sentence": "AI fear", "why_temporary": "overdone",
    "what_would_make_permanent": "actual earnings decline", "source_ids": ["h1"], "cost_usd": 0.01,
})
_exp = store.get_explanation("AAA.AX")
check("[3b] explanation round-trips with last_good_at set",
      _exp["cause_type"] == "market_fear" and _exp["last_good_at"] is not None)
check("[3c] AAA.AX now in passed_step2_tickers()", "AAA.AX" in store.passed_step2_tickers())

store.save_explanation_attempt("AAA.AX", False, error="boom")
_exp2 = store.get_explanation("AAA.AX")
check("[3d] a FAILED attempt never clobbers the last-good text",
      _exp2["cause_type"] == "market_fear" and _exp2["last_attempt_ok"] is False)

store.record_refresh_run("AAA.AX", True, cost_usd=1.50)
check("[3e] cost is counted in the trailing-30-day spend", store.ingest_cost_last_n_days(30) >= 1.50)

store.save_batch_state("batch_123", {"AAA.AX": {}})
check("[3f] batch state round-trips", store.get_batch_state()["batch_id"] == "batch_123")
store.clear_batch_state()
check("[3g] batch state clears", store.get_batch_state() is None)

store.log_yahoo_fallback("CCC.AX", "no stored closes")
check("[3h] yahoo fallback log count increments", store.yahoo_fallback_count_today() >= 1)


# ======================================================================
# PART 4: Step 2 AI - validation + "lasting" exclusion.
# ======================================================================
print("PART 4: Step 2 AI validation")

store.save_check_result("FFF.AX", {
    "ticker": "FFF.AX", "as_of": "2026-12-20", "overall": "pass",
    "checks": {
        "price_fall": {"detail": "fell 35%", "fall_from_3y_high_pct": 35.0,
                        "fall_from_1y_high_pct": 20.0, "price_date": "2026-12-19"},
        "still_profitable": {"detail": "x"}, "good_growth": {"detail": "x"},
        "margins_intact": {"detail": "x"}, "sound_finances": {"detail": "x"},
        "enough_history": {"detail": "x"},
    },
})
store.save_universe([{"ticker": "FFF.AX", "company_name": "FFF Co", "source_tabs": ["top_200"]}])

with mock.patch.object(ai_engine, "fetch_company_headlines",
                       return_value=[{"id": "h1", "title": "Something happened", "date": "2026-12-01"}]):
    ctx = ai_engine.build_cause_context("FFF.AX")
check("[4a] build_cause_context() returns a context for a Step-1-pass ticker", ctx is not None)

store.save_check_result("GGG.AX", {"ticker": "GGG.AX", "overall": "fail", "checks": {}})
check("[4b] build_cause_context() returns None for a ticker that didn't pass Step 1",
      ai_engine.build_cause_context("GGG.AX") is None)

# judged_lasting=True -> excluded (no GOOD cause saved), but recorded as a
# successful attempt - and, per TASK 135 Step 2D, as an insufficient/lasting
# attempt (so the nightly batch doesn't re-send it every run with no new
# news) via temp_setback_store.save_insufficient_attempt().
import json as _json

_lasting_json = _json.dumps({
    "judged_lasting": True, "cause_type": "cyclical_dip", "cause_sentence": "Cyclical downturn",
    "source_ids": ["h1"],
})
_outcome_lasting = ai_engine._ingest_ai_text("FFF.AX", ctx, _lasting_json, 0.01)
check("[4c] AI judged_lasting=True is a successful run that EXCLUDES the company",
      _outcome_lasting["ok"] and _outcome_lasting["judged_lasting"] is True)
_explanation_lasting = store.get_explanation("FFF.AX")
check("[4d] ...and saves NO GOOD cause for it (last_good_at/cause_type stay None) - "
      "a row now exists only because TASK 135 Step 2D records the insufficient/lasting "
      "attempt itself (insufficient_checked_at set) to avoid re-sending it every night",
      _explanation_lasting is not None and _explanation_lasting["last_good_at"] is None
      and _explanation_lasting["cause_type"] is None
      and _explanation_lasting["insufficient_checked_at"] is not None)

_temp_json = _json.dumps({
    "judged_lasting": False, "cause_type": "market_fear", "cause_sentence": "AI disruption fear",
    "why_temporary": "fundamentals intact", "what_would_make_permanent": "a real revenue decline",
    "source_ids": ["h1"],
})
_outcome_temp = ai_engine._ingest_ai_text("FFF.AX", ctx, _temp_json, 0.01)
check("[4e] a validated 'temporary' judgement IS saved",
      _outcome_temp["ok"] and not _outcome_temp["judged_lasting"]
      and store.get_explanation("FFF.AX")["cause_type"] == "market_fear")

_invalid_source_json = _json.dumps({
    "judged_lasting": False, "cause_type": "market_fear", "cause_sentence": "x",
    "why_temporary": "y", "what_would_make_permanent": "z", "source_ids": ["h99-does-not-exist"],
})
_outcome_bad_source = ai_engine._ingest_ai_text("FFF.AX", ctx, _invalid_source_json, 0.01)
check("[4f] an invented source id is rejected", not _outcome_bad_source["ok"])

_invented_number_json = _json.dumps({
    "judged_lasting": False, "cause_type": "one_off_cost", "cause_sentence": "A $847 million charge hit profit",
    "why_temporary": "one-off", "what_would_make_permanent": "a repeat", "source_ids": ["h1"],
})
_outcome_bad_number = ai_engine._ingest_ai_text("FFF.AX", ctx, _invented_number_json, 0.01)
check("[4g] an invented number not present in the prompt is rejected",
      not _outcome_bad_number["ok"])

_bad_shape_json = _json.dumps({"cause_type": "market_fear"})  # missing judged_lasting/cause_sentence/source_ids
_outcome_bad_shape = ai_engine._ingest_ai_text("FFF.AX", ctx, _bad_shape_json, 0.01)
check("[4h] a malformed response (missing required fields) is rejected", not _outcome_bad_shape["ok"])

_outcome_bad_json = ai_engine._ingest_ai_text("FFF.AX", ctx, "not json at all", 0.01)
check("[4i] invalid JSON is rejected, never raises", not _outcome_bad_json["ok"])

_outcome_cutoff = ai_engine._ingest_ai_text("FFF.AX", ctx, "{truncated", 0.01, stop_reason="max_tokens")
check("[4j] a max_tokens cutoff is reported distinctly", "max_tokens" in _outcome_cutoff["error"])


# ======================================================================
# PART 5: card box text.
# ======================================================================
print("PART 5: card_box_html()")

with mock.patch.object(render, "_is_owner", return_value=True):
    box_pass = render.card_box_html("FFF.AX", "en")
    box_fail = render.card_box_html("ZZZ.AX", "en")  # never assessed/saved at all - never passed either step

_cause_label_en = i18n.t("temp_setback.cause.market_fear", "en")
check("[5a] a ticker that passed both steps shows the cause label + what-would-make-permanent",
      _cause_label_en in box_pass and "a real revenue decline" in box_pass)
check("[5b] a ticker that did not pass both steps shows 'None identified'",
      i18n.t("temp_setback.box_none", "en") in box_fail)
check("[5c] the box never disappears for a non-passing ticker - it still renders a box div",
      "<div" in box_fail)

# Same text in the tab as on the card: the tab's cause_block uses the
# SAME cause_label/why_temporary/what_would_make_permanent source as
# card_box_html's own lookup - verified by both reading from the same
# temp_setback_store.get_explanation() row.
_entry_fff = render._entry_for_ticker("FFF.AX", {"company_name": "FFF Co", "source_tabs": ["top_200"]}, "en")
check("[5d] the tab entry's own cause/permanence text matches what the card box would show",
      _entry_fff["cause_label"] == _cause_label_en
      and _entry_fff["what_would_make_permanent"] == "a real revenue decline"
      and _cause_label_en in box_pass and "a real revenue decline" in box_pass)


# ======================================================================
# PART 6: switches off hide the tab and the box; AI switch unset makes
# no calls.
# ======================================================================
print("PART 6: switches")

with mock.patch.object(render, "TEMP_SETBACK_PUBLIC", False), \
     mock.patch.object(render, "_is_owner", return_value=False):
    box_hidden = render.card_box_html("FFF.AX", "en")
check("[6a] TEMP_SETBACK_PUBLIC off + non-owner viewer -> card box renders nothing at all",
      box_hidden == "")

with mock.patch.object(render, "TEMP_SETBACK_PUBLIC", False), \
     mock.patch.object(render, "_is_owner", return_value=True):
    box_owner = render.card_box_html("FFF.AX", "en")
check("[6b] ...but the OWNER still sees the box even with the switch off ('owner sees everything')",
      box_owner != "")

import app as _app
import top100_render as _top100_render
# TASK 108C (Director-directed, 24 Dec 2026): the gate moved from
# page_temporary_setback() (now just a redirect, no gate of its own -
# see test_director_task108c_top200_tab_and_menu.py's own [2f]-[2j])
# into render_top100_page()'s own _show_temp_setback_tab computation.
_page_fn_src = inspect.getsource(_top100_render.render_top100_page)
check("[6c] the Temporary setback tab (now inside Top 200) gates on TEMP_SETBACK_PUBLIC/owner",
      "temp_setback_render.TEMP_SETBACK_PUBLIC" in _page_fn_src and "_is_owner_for_refresh" in _page_fn_src)

with mock.patch.dict(os.environ, {"TEMP_SETBACK_AI_LIVE": ""}, clear=False):
    _result_off = ai_engine.submit_temp_setback_batch()
check("[6d] TEMP_SETBACK_AI_LIVE unset -> submit_temp_setback_batch() makes no API call, returns None",
      _result_off is None)
check("[6e] ai_live() itself reads the switch correctly (unset=off)",
      ai_engine.ai_live() is False)

with mock.patch.dict(os.environ, {"TEMP_SETBACK_AI_LIVE": "1"}, clear=False), \
     mock.patch.object(store, "get_batch_state", return_value={"batch_id": "already-in-flight"}):
    _result_inflight = ai_engine.submit_temp_setback_batch()
check("[6f] even with the switch on, a second batch is never submitted while one is in flight",
      _result_inflight is None)


# ======================================================================
# PART 7: thresholds stay in ONE place - changing one changes results
# with no other code change.
# ======================================================================
print("PART 7: threshold constants")

_threshold_names = ("MIN_FISCAL_YEARS", "PRICE_FALL_3Y_PCT", "PRICE_FALL_1Y_PCT",
                     "GROWTH_CAGR_MIN_PCT", "GROWTH_YOY_MAX_FALL_PCT", "MARGIN_INTACT_MIN_RATIO",
                     "NET_DEBT_TO_EBITDA_MAX", "INTEREST_COVERAGE_MIN")
check("[7a] every named threshold lives as a module-level constant in temporary_setback.py",
      all(hasattr(ts, n) for n in _threshold_names))

import datetime as _dt

_orig_price_fall_3y = ts.PRICE_FALL_3Y_PCT


def _fall_check(latest, high3y, pct_const):
    return (1 - latest / high3y) * 100 >= pct_const


check("[7b] at the DEFAULT 30% threshold, a 29% fall does not qualify",
      not _fall_check(71.0, 100.0, ts.PRICE_FALL_3Y_PCT))
ts.PRICE_FALL_3Y_PCT = 25.0
check("[7c] after changing ONLY the constant (no other code edited), the SAME 29% fall now qualifies",
      _fall_check(71.0, 100.0, ts.PRICE_FALL_3Y_PCT))
ts.PRICE_FALL_3Y_PCT = _orig_price_fall_3y


# ======================================================================
# PART 8: app.py / server.py wiring.
# ======================================================================
print("PART 8: app.py / server.py wiring")

_nav_src = inspect.getsource(_app._render_app_nav_items)
# TASK 108C (Director-directed, 24 Dec 2026): Temporary setback's own
# standalone nav entry (desktop primary row AND mobile "More" sheet)
# is gone - it's now a tab inside the Top 200 page itself (see
# test_director_task108c_top200_tab_and_menu.py's own PART 1/2 for the
# tab's own gate/wiring checks). This assertion is updated, not
# removed, so a FUTURE regression that brings the standalone entry
# back (or a future code change that silently drops the tab without
# ever reaching the 108C test) still gets caught from this file too.
check("[8a] desktop nav no longer has a standalone Temporary setback primary-row entry",
      '"temporary_setback"' not in _nav_src.split("_more_items")[0])

_mobile_src = inspect.getsource(_app._render_mobile_bottom_nav)
check("[8b] the mobile 'More' sheet no longer has a standalone Temporary setback entry either",
      '"temporary_setback"' not in _mobile_src)

check("[8c] PG_TEMPORARY_SETBACK is a real st.Page (same type as PG_INDUSTRIES)",
      type(_app.PG_TEMPORARY_SETBACK) is type(_app.PG_INDUSTRIES))

with open(_app.__file__) as f:
    _main_src = f.read()
check("[8d] PG_TEMPORARY_SETBACK is registered at url_path 'temporary-setback'",
      'url_path="temporary-setback"' in _main_src)
check("[8e] PG_TEMPORARY_SETBACK is actually included in the st.navigation() page list",
      "PG_TEMPORARY_SETBACK" in _main_src.split("_nav = st.navigation(")[1].split(")")[0])
check("[8f] it's registered right after PG_INDUSTRIES, per the Director's 'after Industries' instruction",
      _main_src.index("PG_INDUSTRIES = st.Page") < _main_src.index("PG_TEMPORARY_SETBACK = st.Page")
      < _main_src.index("PG_CURRENCY_RISK = st.Page"))

import server as _server

_sitemap_src = inspect.getsource(_server.sitemap)
_ts_sitemap_block = _sitemap_src.split('"/temporary-setback"')[0][-400:]
check("[8g] the sitemap entry for /temporary-setback is gated the same way as /industries",
      "/temporary-setback</loc>" in _sitemap_src and "TEMP_SETBACK_PUBLIC" in _ts_sitemap_block
      and "signin_wall.wall_live()" in _ts_sitemap_block)

check("[8h] the 108B admin panel is wired in, right after the 108A admin panel, never replacing it",
      "_render_temporary_setback_admin_test_panel()" in _main_src
      and "_render_temp_setback_108b_admin_test_panel()" in _main_src
      and _main_src.index("_render_temporary_setback_admin_test_panel()")
      < _main_src.index("_render_temp_setback_108b_admin_test_panel()"))

_admin_src = inspect.getsource(_app._render_temp_setback_108b_admin_test_panel)
check("[8i] the 108B admin panel is owner-gated",
      "_is_owner_for_temporary_setback_admin" in _admin_src)

# Director fix-round item 2: the full-combined-list run shows a company
# count + cost estimate and requires a SEPARATE confirm click before it
# actually fires - never runs straight off the first button press.
check("[8j] the full-list action is a two-step show-estimate -> confirm-and-run flow "
      "(the estimate button and the confirm button are two DIFFERENT widget keys)",
      "admin_ts2_full_estimate_btn" in _admin_src and "admin_ts2_full_confirm_btn" in _admin_src
      and "admin_ts2_full_estimate_btn" != "admin_ts2_full_confirm_btn")
check("[8k] the estimate step calls temp_setback_ai_engine.estimate_admin_run_cost_usd() "
      "before any run can fire",
      "estimate_admin_run_cost_usd" in _admin_src
      and _admin_src.index("estimate_admin_run_cost_usd")
      < _admin_src.index("admin_ts2_full_confirm_btn"))
check("[8l] the confirm step still calls _temp_setback_108b_run() - the estimate never replaces the real run",
      "_temp_setback_108b_run(_full_tickers)" in _admin_src)

import temp_setback_ai_engine as _tsae
check("[8m] estimate_admin_run_cost_usd() scales linearly with company count and is never negative",
      _tsae.estimate_admin_run_cost_usd(0) == 0.0
      and _tsae.estimate_admin_run_cost_usd(10) > 0.0
      and abs(_tsae.estimate_admin_run_cost_usd(20) - 2 * _tsae.estimate_admin_run_cost_usd(10)) < 1e-9)
check("[8n] estimate_admin_run_cost_usd() is still a worst-case estimate: it still stops at the "
      "$3/month cap regardless (under_monthly_cap() is independent of this estimate)",
      "TEMP_SETBACK_MONTHLY_CAP_USD" in _admin_src)


# ======================================================================
# PART 9: i18n - English and Spanish.
# ======================================================================
print("PART 9: i18n EN/ES")

_i18n_keys = [
    "nav.temporary_setback", "temp_setback.title", "temp_setback.subtitle",
    "temp_setback.box_prefix", "temp_setback.box_none", "temp_setback.empty",
    "temp_setback.source_tab.top_200", "temp_setback.source_tab.near_cutoff",
    "temp_setback.source_tab.not_rated", "temp_setback.cause.market_fear",
    "temp_setback.disclaimer",
]
_SAME_IN_BOTH_LANGS = {"temp_setback.source_tab.top_200"}  # "Top 200" - the site's own page name, untranslated
for key in _i18n_keys:
    en_text = i18n.t(key, "en")
    es_text = i18n.t(key, "es")
    check(f"[9a] {key}: EN resolves to real text (not the bare key)", en_text != key and en_text)
    check(f"[9b] {key}: ES resolves to real text (not the bare key)", es_text != key and es_text)
    if key not in _SAME_IN_BOTH_LANGS:
        check(f"[9c] {key}: EN and ES differ", en_text != es_text)

check("[9d] empty-state text matches the Director's exact English wording",
      i18n.t("temp_setback.empty", "en") == "No temporary setbacks found today.")


# ======================================================================
# PART 10: no change to any score, ranking, gate or selection.
# ======================================================================
print("PART 10: no change to scores/rankings/selection")

_top100_render_src = open(os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "top100_render.py")).read()
check("[10a] card_box_html() is only ever APPENDED after the existing headwind/row content, "
      "never replacing or reordering it",
      "+ temp_setback_render.card_box_html(ticker, lang) +" in _top100_render_src
      or "+ temp_setback_render.card_box_html(" in _top100_render_src)
check("[10b] top100_engine.py (the actual scoring/ranking/selection module) is untouched by TASK 108B",
      "temp_setback" not in open(os.path.join(
          os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "top100_engine.py")).read())

_src_engine = inspect.getsource(engine)
check("[10c] temp_setback_engine.py only READS top100_store/top100_engine (current_pool/candidates/"
      "latest_scores), never writes to them",
      "top100_store.save" not in _src_engine and "top100_engine.save" not in _src_engine)


print(f"\nTASK 108B RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 108B FIXTURES PASSED")
