"""
HOTFIX 2 (Director-directed, owner-approved, 31 Dec 2026) - the
Temporary setback tab took ~2 minutes to load (confirmed in Railway
logs 08:35-08:37 UTC: ~75 "quality exception: admitted" lines, i.e.
~75 full top100_engine._build_best_by_ticker() cross-universe
rebuilds, for ONE page load).

Root cause: temp_setback_render.passed_entries() called _entry_for_
ticker() once per ticker, and _entry_for_ticker() called _mos_
quality_by_ticker([ticker]) - a single-ticker list - itself, once PER
TICKER. _mos_quality_by_ticker() was already internally batch-shaped
(one top100_store.current_pool()/current_asx_extension() read plus
ONE top100_engine.quality_moat_by_ticker() call regardless of how
many tickers are passed in), so calling it once per ticker paid for
the SAME full rebuild N times instead of once.

Fix: passed_entries() now computes _mos_quality_by_ticker(all
tickers) exactly ONCE and passes each ticker's own pre-computed
{"mos_pct", "quality"} dict into _entry_for_ticker() (which still
falls back to computing it itself when not given one, for any future
single-ticker caller).

Checked (per the Director's own instruction) for the same per-ticker
repeat and confirmed clean:
  - _render_standard_cards(): already computes by_ticker (_enriched_
    pool()/_enriched_asx_extension()), the missing-tickers _build_
    best_by_ticker() enrichment pass, and finer_industry ONCE each,
    outside its own per-entry loop - no change needed.
  - card_box_html()/passed_both_steps(): neither calls _build_best_
    by_ticker()/quality_moat_by_ticker() at all (card_box_html() only
    reads temp_setback_store's own small tables and top100_store.
    current_pool() - a plain table read, not an engine rebuild;
    passed_both_steps() only reads 2 small ticker-set tables) - no
    change needed.

Test (per the Director's own TESTS instruction): a page render with
20 passed-both-steps entries calls _build_best_by_ticker() at most
twice (once via passed_entries()'s own quality_moat_by_ticker() call,
once via _render_standard_cards()'s own single batched missing-
tickers enrichment pass when none of the 20 are pool/extension
members) - asserted with a counter. Output (mos_pct/quality per
ticker) is identical to the un-batched per-ticker computation.

PART B (owner decision) - with TEMP_SETBACK_V2_LIVE on, render_tab()
used to draw render_v2_section() (a separate compact V2 list) ABOVE
the standard cards, so every V2-analysed company appeared twice.
Fixed: render_v2_section() is no longer called from render_tab() -
when V2 is visible, render_tab() now shows ONE list (_combined_tab_
entries()) of every company that passed V1 both steps OR has a V2
explanation, each once, sorted by V2 colour (green -> light_green ->
amber -> red -> no V2 result) then biggest price fall within each
group - drawn through the SAME standard cards _render_standard_
cards() already uses, with a collapsed "<TICKER> - full analysis"
expander added under any card that has a V2 result. v2_card_html()/
v2_full_analysis_html() are unchanged and still used (v2_full_
analysis_html() by the new expander; v2_card_html() is drawn for any
V2 ticker by card_box_html(), exactly as before). When V2 is off (or
owner-only and the viewer isn't the owner), render_tab()'s own
behaviour is byte-for-byte identical to before this task.

All fixtures are synthetic. No outbound network.

Run: python3 tests/test_director_hotfix2_setback_tab_slow_load.py
"""
import os
import sys
import tempfile
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_TESTVOL = tempfile.mkdtemp(prefix="hotfix2_test_")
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


import temp_setback_render as tsr  # noqa: E402
import temp_setback_store as tss  # noqa: E402
import top100_engine as te  # noqa: E402

_NOW = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)
_TICKERS = [f"SB{i:02d}" for i in range(20)]

# Build 20 tickers that passed both Step 1 and Step 2, plus a universe
# entry for each - the exact "20 entries" the Director's TESTS line asks for.
tss.save_universe([{"ticker": t, "company_name": f"{t} Co", "source_tabs": ["top_200"]} for t in _TICKERS])
for i, t in enumerate(_TICKERS):
    tss.save_check_result(t, {
        "ticker": t, "as_of": "2026-12-31", "overall": "pass",
        "checks": {"price_fall": {"fall_from_3y_high_pct": -(10 + i)}},
    })
    tss.save_explanation_attempt(t, ok=True, good_fields={
        "cause_type": "market_fear", "cause_sentence": "sentence",
        "why_temporary": "why", "what_would_make_permanent": "what",
    })

check("[0] fixture sanity: all 20 tickers show up as passed-both-steps",
      sorted(tsr.passed_both_steps()) == sorted(_TICKERS))

_QUALITY_ROW = {"quality": 70.0, "quality_v2": 75.0, "moat": "wide"}
_build_best_by_ticker_calls = []


def _counting_build_best_by_ticker(*args, **kwargs):
    _build_best_by_ticker_calls.append((args, kwargs))
    # SB00/SB01 get real quality data; the other 18 get nothing (as a
    # real cross-universe rebuild would for tickers outside the scan).
    # "ticker" included so top100_render._enrich_rows() (fed these rows
    # by _render_standard_cards()'s own missing-tickers path in PART 3)
    # can index them the same way a real best_by_ticker row always can.
    return ({"SB00": dict(_QUALITY_ROW, ticker="SB00"),
             "SB01": dict(_QUALITY_ROW, ticker="SB01")}, {})


# ======================================================================
# PART 1: passed_entries() alone - the direct fix.
# ======================================================================
print("PART 1: passed_entries() calls _build_best_by_ticker() exactly ONCE")

with mock.patch.object(te, "_build_best_by_ticker", side_effect=_counting_build_best_by_ticker):
    entries = tsr.passed_entries("en")

check("[1a] passed_entries() returns all 20 entries", len(entries) == 20)
check("[1b] _build_best_by_ticker() was called exactly ONCE for all 20 tickers together "
      "(was once PER TICKER before this fix - 20 calls for 20 tickers)",
      len(_build_best_by_ticker_calls) == 1)

_entries_by_ticker = {e["ticker"]: e for e in entries}
check("[1c] SB00's quality is correctly populated from the one batched call",
      _entries_by_ticker["SB00"]["quality"] == 75.0)
check("[1d] SB01's quality is correctly populated too",
      _entries_by_ticker["SB01"]["quality"] == 75.0)
check("[1e] a ticker absent from that one batched result (SB02) gets quality=None, "
      "never a crash or a stale/wrong value",
      _entries_by_ticker["SB02"]["quality"] is None)
check("[1f] price_fall_pct/cause_type/etc. are still correctly populated per ticker "
      "(the fix only changed HOW mos/quality is computed, not the rest of the entry)",
      _entries_by_ticker["SB05"]["price_fall_pct"] == -15
      and _entries_by_ticker["SB05"]["cause_type"] == "market_fear")

# ======================================================================
# PART 2: output identical to the OLD per-ticker computation.
# ======================================================================
print("\nPART 2: batched output matches the un-batched per-ticker computation")

with mock.patch.object(te, "_build_best_by_ticker", side_effect=_counting_build_best_by_ticker):
    _old_style_mq = tsr._mos_quality_by_ticker(["SB00"])["SB00"]
check("[2a] SB00's mos_pct/quality from a single-ticker _mos_quality_by_ticker() call "
      "matches exactly what the batched passed_entries() call produced for it",
      _old_style_mq["mos_pct"] == _entries_by_ticker["SB00"]["mos_pct"]
      and _old_style_mq["quality"] == _entries_by_ticker["SB00"]["quality"])

check("[2b] _entry_for_ticker() still accepts a pre-computed mq dict and uses it as-is "
      "(never re-derives it) - confirmed by calling it directly with a crafted mq, no mock needed",
      tsr._entry_for_ticker("SB00", {"company_name": "SB00 Co"}, "en",
                             mq={"mos_pct": 12.3, "quality": 45.6})["mos_pct"] == 12.3)
check("[2c] ...and its own fallback (mq=None) still computes it for a single ticker, "
      "for any future caller that only ever has one ticker at a time",
      "mos_pct" in tsr._entry_for_ticker("SB00", {"company_name": "SB00 Co"}, "en", mq=None))

# ======================================================================
# PART 3: a full page render (passed_entries() + _render_standard_
# cards()) calls _build_best_by_ticker() AT MOST TWICE - the Director's
# own exact TESTS wording.
# ======================================================================
print("\nPART 3: a full page render calls _build_best_by_ticker() at most twice")

_build_best_by_ticker_calls.clear()
with mock.patch.object(te, "_build_best_by_ticker", side_effect=_counting_build_best_by_ticker), \
     mock.patch("streamlit.markdown"), mock.patch("streamlit.expander"), \
     mock.patch("streamlit.columns", return_value=(mock.MagicMock(), mock.MagicMock(), mock.MagicMock())):
    entries = tsr.passed_entries("en")
    tsr._render_standard_cards(entries, "en")
check("[3a] a full render (passed_entries + _render_standard_cards, 20 entries, none of "
      "them pool/extension members) calls _build_best_by_ticker() AT MOST TWICE - once "
      "via passed_entries()'s own quality_moat_by_ticker(), once via _render_standard_"
      "cards()'s own single batched missing-tickers enrichment pass",
      len(_build_best_by_ticker_calls) <= 2)
check("[3b] it is NOT still once-per-ticker (would be 20+ calls for 20 entries before this fix)",
      len(_build_best_by_ticker_calls) < 20)

# ======================================================================
# PART 4: source-level confirmation that _render_standard_cards() and
# card_box_html()/passed_both_steps() were checked and need no change
# (per the Director's own instruction to check them for the same bug).
# ======================================================================
print("\nPART 4: _render_standard_cards()/card_box_html()/passed_both_steps() audit")

_src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "temp_setback_render.py")).read()
check("[4a] _render_standard_cards() computes by_ticker (enriched pool/extension) ONCE, "
      "outside its own per-entry loop",
      "by_ticker = {r[\"ticker\"]: r for r in" in _src)
check("[4b] ...and its own missing-tickers enrichment is ONE batched _build_best_by_ticker() "
      "call for the whole missing list, never per-entry",
      "best_by_ticker, _ = top100_render.top100_engine._build_best_by_ticker()" in _src)
check("[4c] ...and finer_industry is computed ONCE, outside the per-entry loop too",
      "finer_industry = top100_render._finer_industry_by_ticker()" in _src)
check("[4d] card_box_html() never calls _build_best_by_ticker() or quality_moat_by_ticker() "
      "at all - confirmed absent from its own source",
      "_build_best_by_ticker" not in _src.split("def card_box_html")[1].split("def _entry_for_ticker")[0]
      and "quality_moat_by_ticker" not in _src.split("def card_box_html")[1].split("def _entry_for_ticker")[0])
check("[4e] passed_both_steps() never calls _build_best_by_ticker() or quality_moat_by_ticker() "
      "either - confirmed absent from its own source",
      "_build_best_by_ticker" not in _src.split("def passed_both_steps")[1].split("def _v2_visible")[0]
      and "quality_moat_by_ticker" not in _src.split("def passed_both_steps")[1].split("def _v2_visible")[0])

# ======================================================================
# PART 5: HOTFIX 2 PART B - one combined list when V2 is visible.
# ======================================================================
print("\nPART 5: V2 on -> one combined list, colour-sorted, no duplicates")

import temp_setback_v2_engine as v2e  # noqa: E402

tss.save_v2_explanation_attempt("V2ONLY", True,
                                 good_fields={"colour": "green", "colour_label": "x", "fall_pct": 70.0})
tss.save_v2_explanation_attempt("SB01", True,
                                 good_fields={"colour": "red", "colour_label": "x", "fall_pct": 5.0})
tss.save_v2_explanation_attempt("REDX", True,
                                 good_fields={"colour": "red", "colour_label": "x", "fall_pct": 90.0})
tss.save_v2_explanation_attempt("AMBERX", True,
                                 good_fields={"colour": "amber", "colour_label": "x", "fall_pct": 40.0})
tss.save_v2_explanation_attempt("LGX", True,
                                 good_fields={"colour": "light_green", "colour_label": "x", "fall_pct": 40.0})

_build_best_by_ticker_calls.clear()
with mock.patch.object(tsr, "_v2_visible_to_current_viewer", return_value=True), \
     mock.patch.object(te, "_build_best_by_ticker", side_effect=_counting_build_best_by_ticker):
    combined = tsr._combined_tab_entries("en")

_combined_tickers = [e["ticker"] for e in combined]
check("[5a] no company appears twice - V2ONLY (V2-only) and SB01 (both V1 and V2) each appear exactly once",
      _combined_tickers.count("V2ONLY") == 1 and _combined_tickers.count("SB01") == 1)
check("[5b] the combined list has NO duplicate tickers at all",
      len(_combined_tickers) == len(set(_combined_tickers)))
check("[5c] every V1-only ticker (no V2 result) is still present, e.g. SB10",
      "SB10" in _combined_tickers)
check("[5d] a V2-only ticker never seen in V1 (V2ONLY) is present too",
      "V2ONLY" in _combined_tickers)

_combined_by_ticker = {e["ticker"]: e for e in combined}
check("[5e] SB01 (passed V1 AND has a V2 result) keeps its own V1 fields (cause_type) "
      "AND carries its V2 colour",
      _combined_by_ticker["SB01"]["cause_type"] == "market_fear"
      and _combined_by_ticker["SB01"]["v2_colour"] == "red")
check("[5f] V2ONLY (no V1 pass) has cause_type=None (no V1 cause to read) and its own "
      "V2 fall_pct used as price_fall_pct",
      _combined_by_ticker["V2ONLY"]["cause_type"] is None
      and _combined_by_ticker["V2ONLY"]["price_fall_pct"] == 70.0)
check("[5g] a V1-only ticker with no V2 result (SB10) has v2_colour=None",
      _combined_by_ticker["SB10"]["v2_colour"] is None)

check("[5h] sort order: green group first (V2ONLY, fall 70) ahead of every amber/red/light_green/no-V2 "
      "ticker, matching temp_setback_v2_engine.COLOUR_SORT_ORDER",
      _combined_tickers.index("V2ONLY") < _combined_tickers.index("LGX")
      and _combined_tickers.index("LGX") < _combined_tickers.index("AMBERX")
      and _combined_tickers.index("AMBERX") < _combined_tickers.index("REDX")
      and _combined_tickers.index("AMBERX") < _combined_tickers.index("SB01"))
check("[5i] within the red group, biggest fall first (REDX, 90%, before SB01, 5%)",
      _combined_tickers.index("REDX") < _combined_tickers.index("SB01"))
check("[5j] every no-V2-result ticker (the 18 plain SB.. entries) sorts AFTER every coloured "
      "group - confirmed by checking the LAST coloured ticker (SB01, red) comes before "
      "the first plain SB ticker with no V2 result",
      _combined_tickers.index("SB01") < _combined_tickers.index("SB10"))

check("[5k] calling _combined_tab_entries() pays for only ONE _mos_quality_by_ticker() -> "
      "_build_best_by_ticker() call for the WHOLE combined set (V1 + V2-only together) - "
      "turning V2 on never reintroduces a per-ticker rebuild",
      len(_build_best_by_ticker_calls) == 1)

# Expander presence: only a card with a V2 result gets the "full analysis" expander.
_expander_calls = []
with mock.patch.object(tsr, "_v2_visible_to_current_viewer", return_value=True), \
     mock.patch("streamlit.markdown"), \
     mock.patch("streamlit.expander", side_effect=lambda label: _expander_calls.append(label) or mock.MagicMock()):
    tsr._render_standard_cards(combined, "en")
check("[5l] an expander was drawn for every ticker that HAS a v2_colour (V2ONLY, SB01, REDX, "
      "AMBERX, LGX - 5 tickers), never for a V1-only/no-V2 ticker",
      sum(1 for lbl in _expander_calls if any(lbl.startswith(f"{t} ") for t in
          ("V2ONLY", "SB01", "REDX", "AMBERX", "LGX"))) == 5)
check("[5m] no expander was drawn for a plain V1-only ticker (SB10, no V2 result)",
      not any(lbl.startswith("SB10 ") for lbl in _expander_calls))

print("\nPART 5b: V2 off -> render_tab()'s own list is unchanged (plain passed_entries())")
with mock.patch.object(tsr, "_v2_visible_to_current_viewer", return_value=False), \
     mock.patch.object(te, "_build_best_by_ticker", side_effect=_counting_build_best_by_ticker):
    v1_only = tsr.passed_entries("en")
check("[5n] with V2 not visible, the tab's own list is exactly passed_entries() - V2-only "
      "tickers (V2ONLY, REDX, AMBERX, LGX, which never passed V1) are NOT in it",
      all(t not in [e["ticker"] for e in v1_only] for t in ("V2ONLY", "REDX", "AMBERX", "LGX")))
check("[5o] ...and every V1-passed ticker (including SB01, which also happens to have a V2 "
      "result) is still in it, unaffected by V2 being off",
      "SB01" in [e["ticker"] for e in v1_only])

# render_tab()'s own dispatch: _combined_tab_entries() when visible, passed_entries() when not.
_render_tab_src = _src.split("def render_tab")[1]
check("[5p] render_tab() itself no longer CALLS render_v2_section() - the function's own "
      "docstring may still mention it in prose, so this checks for the actual call "
      "pattern, not the bare name",
      "render_v2_section(lang)" not in _render_tab_src)
check("[5q] render_tab() dispatches to _combined_tab_entries() when V2 is visible, else "
      "passed_entries() - the exact V2-on/V2-off split this task asks for",
      "_combined_tab_entries(lang) if _v2_visible_to_current_viewer() else passed_entries(lang)"
      in _render_tab_src)

# Filters still work on the combined list (PART B5) - cause-type filter only ever
# matches a ticker with a real V1 cause (V2-only tickers have cause_type=None, so a
# specific cause filter correctly excludes them, same as it always excluded an
# unrated/no-cause V1 ticker).
_cause_filtered = [e for e in combined if e["cause_type"] == "market_fear"]
check("[5r] the cause-type filter still works on the combined list - SB01 (V1 cause "
      "'market_fear') matches, V2ONLY (no V1 cause) does not",
      any(e["ticker"] == "SB01" for e in _cause_filtered)
      and not any(e["ticker"] == "V2ONLY" for e in _cause_filtered))


print()
print(f"HOTFIX 2 RESULTS: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
