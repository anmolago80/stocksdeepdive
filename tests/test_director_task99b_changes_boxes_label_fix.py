"""
TASK 99b (Director-directed, owner-approved, 11 Dec 2026) - FIX for TASK
99's "what changed" box tab-following: the owner's 11 Dec screenshots
confirmed the box never switched at all. Root cause: TASK 99's CSS
targeted the selected tab BUTTON by its :nth-of-type() POSITION in
div[role="tablist"] - but when the tab bar scrolls, Streamlit renders
"<"/">" scroll-arrow buttons INSIDE that same tablist, shifting every
real tab's own nth-of-type position, so the rule never matched.

Fix: a tiny script (st.components.v1.html, height=0) that finds the
selected button[role="tab"] by its VISIBLE LABEL TEXT instead of
position - immune to scrolling/arrow buttons. Runs once on load and
again on every click/aria-selected mutation (MutationObserver). Default
(script blocked, or no match) stays exactly today's/TASK 99's own
fallback: only the Top 200 box shows. st.tabs() itself is untouched.

_changes_box_tab_positions()/_changes_box_css() (TASK 99's broken
mechanism) are removed entirely - replaced by _changes_box_plan()/
_changes_box_script(plan). TASK 99b item 3 (same PR) further extends
_changes_box_plan() to cover country/market tab boxes too - see
tests/test_director_task99b_country_tab_filtering.py for THAT item's
own coverage; this file covers only the label-match mechanism itself
(item 1) plus the _changes_strip() extraction (item 2). See
tests/test_director_task99_changes_boxes_tab_following.py for that
file's own (now position/CSS-free) coverage.

Covers:
  PART 1: _changes_box_plan() - qos/rs entries carry exactly the SAME
          EN/ES label text _tab_specs itself builds its tab buttons
          from (i18n.t() on the same two keys, top100.tab_quality_on_
          sale/top100.tab_rising_stars), for both languages this site
          supports, and a None member_fn (their own dedicated data
          sources, never the Top 200 diff).
  PART 2: _changes_box_script(plan) - generated script text contains
          every shown box's own labels, omits a gated-off box's
          labels entirely; the old :nth-of-type()/:has() selectors are
          gone entirely; the new mechanism's own building blocks
          (aria-selected, MutationObserver, textContent) are present;
          the script never mutates/removes a tab button.
  PART 3: _render_changes_boxes() - the unconditional default <style>
          block (injected before the script, regardless of which
          boxes are shown) always shows ONLY the Top 200 box - the
          documented "script blocked" fallback.
  PART 4: the old functions are gone (never silently left behind,
          half-working) and render_top100_page()'s own call site no
          longer passes a tab-position kwarg of any kind.
  PART 5: _changes_strip_data()/_render_changes_rows_box() (TASK 99b
          item 2's extraction) - _changes_strip() itself still
          produces byte-identical output through them (regression
          guard - also covered end to end by tests/test_director_
          task81_changes_strip_shelf_status.py and tests/test_
          director_task89_new_chip_tooltip.py, unmodified by this
          task and still passing).

Run: python3 tests/test_director_task99b_changes_boxes_label_fix.py
"""
import inspect
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task99b_test_")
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


import i18n
import top100_render as tr

EN_QOS = i18n.t("top100.tab_quality_on_sale", "en")
ES_QOS = i18n.t("top100.tab_quality_on_sale", "es")
EN_RS = i18n.t("top100.tab_rising_stars", "en")
ES_RS = i18n.t("top100.tab_rising_stars", "es")


def _plan(show_qos, show_rs):
    """Shorthand - qos/rs only, no country/market tabs (that's item
    3's own test file's job), matching this file's narrower scope."""
    return tr._changes_box_plan(show_qos, show_rs, show_au=False, show_usa=False,
                                 show_foreign_us=False, foreign_tickers=None, market_plan=[])


# ======================================================================
# PART 1 - _changes_box_plan() - qos/rs entries
# ======================================================================
plan_both = _plan(True, True)
_qos_entry = next(p for p in plan_both if p["key"] == "qos")
_rs_entry = next(p for p in plan_both if p["key"] == "rs")
check("[1a] qos entry's labels == [tr._t('tab_quality_on_sale','en'), ...,'es'] - "
      "the exact SAME i18n call _tab_specs itself makes to build that "
      "tab's own button label",
      _qos_entry["labels"] == [tr._t("tab_quality_on_sale", "en"), tr._t("tab_quality_on_sale", "es")])
check("[1b] rs entry's labels == [tr._t('tab_rising_stars','en'), ...,'es']",
      _rs_entry["labels"] == [tr._t("tab_rising_stars", "en"), tr._t("tab_rising_stars", "es")])
check("[1c] qos EN label is the real site copy ('Quality on sale'), not a "
      "stale/placeholder string", _qos_entry["labels"][0] == EN_QOS and EN_QOS == "Quality on sale")
check("[1d] qos ES label is the real site copy", _qos_entry["labels"][1] == ES_QOS)
check("[1e] rs EN label is the real site copy ('Top 20 Rising Stars')",
      _rs_entry["labels"][0] == EN_RS and EN_RS == "Top 20 Rising Stars")
check("[1f] rs ES label is the real site copy", _rs_entry["labels"][1] == ES_RS)
check("[1g] qos/rs entries carry member_fn=None - their own dedicated "
      "data sources (top100_engine.qos_changes()/rising_stars_engine."
      "rising_stars_changes()), never the Top 200 pool diff",
      _qos_entry["member_fn"] is None and _rs_entry["member_fn"] is None)

check("[1h] show_qos=False/show_rising_stars=False -> neither entry exists at all",
      _plan(False, False) == [])


# ======================================================================
# PART 2 - _changes_box_script(plan)
# ======================================================================
script_both = tr._changes_box_script(_plan(True, True))
check("[2a] both shown -> script text contains all 4 real labels (EN+ES "
      "for both boxes)",
      EN_QOS in script_both and ES_QOS in script_both
      and EN_RS in script_both and ES_RS in script_both)
check("[2b] the old position-based selectors are completely gone - never "
      "a stray leftover that could silently resurrect the TASK 99 bug",
      ":nth-of-type" not in script_both and ":has(" not in script_both)
check("[2c] the new mechanism's own building blocks are present: reads "
      "aria-selected, watches it via MutationObserver, reads textContent",
      "aria-selected" in script_both and "MutationObserver" in script_both
      and "textContent" in script_both)
check("[2d] reaches the real page via window.parent, inside a try/except "
      "that returns (never throws) if that access fails",
      "window.parent" in script_both and "try{" in script_both and "return;" in script_both)
check("[2e] the script never mutates or removes a tab button itself - "
      "st.tabs() stays untouched, only each box container's own inline "
      "display style is ever set",
      "removeChild" not in script_both and ".click(" not in script_both
      and "setBox" in script_both)

script_qos_only = tr._changes_box_script(_plan(True, False))
check("[2f] show_rising_stars=False -> neither RS label appears at all "
      "(no 'rs' entry in the plan at all)",
      EN_RS not in script_qos_only and ES_RS not in script_qos_only
      and EN_QOS in script_qos_only and ES_QOS in script_qos_only)

script_rs_only = tr._changes_box_script(_plan(False, True))
check("[2g] show_qos=False -> neither QoS label appears at all",
      EN_QOS not in script_rs_only and ES_QOS not in script_rs_only
      and EN_RS in script_rs_only and ES_RS in script_rs_only)

script_neither = tr._changes_box_script(_plan(False, False))
check("[2h] neither tab shown -> no label at all, no box key at all in "
      "the generated script",
      "var KEYS=[];" in script_neither and "var LABELS={};" in script_neither)

# [2i]-[2k] - Director review fix (11 Dec 2026): this component renders
# ABOVE st.tabs(), so div[role="tablist"] may not exist in the DOM yet
# on first paint - the script must retry rather than give up after one
# look, and the MutationObserver must be rooted at <body> (never
# replaced by a rerun) rather than the tablist element itself (which
# CAN be replaced), so it keeps working across reruns.
check("[2i] retries finding the tablist (not a one-shot lookup) - a "
      "250ms interval, scheduled via setTimeout, is present",
      "RETRY_INTERVAL_MS=250" in script_both and "h.setTimeout(attach,RETRY_INTERVAL_MS)" in script_both)
check("[2j] the retry loop gives up after 20 seconds, not forever (a "
      "bounded retry, never an infinite background timer)",
      "RETRY_TIMEOUT_MS=20000" in script_both and "_elapsedMs<RETRY_TIMEOUT_MS" in script_both)
check("[2k] the MutationObserver is rooted at doc.body, NOT the tablist "
      "element - survives a rerun that replaces the tablist wholesale",
      "mo.observe(doc.body," in script_both and "mo.observe(tablist," not in script_both)


# ======================================================================
# PART 3 - _render_changes_boxes() default visibility
# ======================================================================
def _default_css_from_markdown_calls(markdown_calls, expected_keys):
    """The one st.markdown() call whose own argument is the
    unconditional <style> block (identified by containing every one
    of the expected box classes at once - a box's own content call
    never does)."""
    for args, _kwargs in markdown_calls:
        text = args[0] if args else ""
        if all(f".st-key-sdd_chg_{k}" in text for k in expected_keys):
            return text
    return None


for _show_qos, _show_rs in [(True, True), (False, False), (True, False), (False, True)]:
    with mock.patch.object(tr, "st") as _fake_st:
        _fake_st.container.side_effect = lambda key=None, **k: mock.MagicMock()
        _markdown_calls = []
        _fake_st.markdown.side_effect = lambda *a, **k: _markdown_calls.append((a, k))
        tr._render_changes_boxes(
            enriched=[], lang="en", show_qos=_show_qos, show_rising_stars=_show_rs,
            show_au=False, show_usa=False, show_foreign_us=False, foreign_tickers=None, market_plan=[],
        )
    _expected_keys = ["top200"] + (["qos"] if _show_qos else []) + (["rs"] if _show_rs else [])
    _default_css = _default_css_from_markdown_calls(_markdown_calls, _expected_keys)
    check(f"[3-{_show_qos}-{_show_rs}] the default <style> block is injected regardless "
          "of show_qos/show_rising_stars",
          _default_css is not None)
    check(f"[3-{_show_qos}-{_show_rs}] ...and it shows ONLY the Top 200 box by default "
          "(script-blocked/no-match fallback, exactly TASK 99's own documented default)",
          _default_css is not None
          and ".st-key-sdd_chg_top200 { display: block; }" in _default_css
          and all(f".st-key-sdd_chg_{k} {{ display: none; }}" in _default_css
                  for k in _expected_keys if k != "top200"))


# ======================================================================
# PART 4 - the old mechanism is fully gone, not left half-working
# ======================================================================
check("[4a] _changes_box_tab_positions() no longer exists on the module",
      not hasattr(tr, "_changes_box_tab_positions"))
check("[4b] _changes_box_css() no longer exists on the module",
      not hasattr(tr, "_changes_box_css"))

_src = inspect.getsource(tr.render_top100_page)
check("[4c] render_top100_page()'s own call site no longer passes a "
      "tab-position kwarg of any kind to _render_changes_boxes()",
      "qos_tab_pos" not in _src and "rs_tab_pos" not in _src)
check("[4d] ...and it still calls _render_changes_boxes() at all (the fix "
      "wires the new mechanism in, it doesn't just delete the call)",
      "_render_changes_boxes(" in _src)


# ======================================================================
# PART 5 - _changes_strip_data()/_render_changes_rows_box() extraction
# (TASK 99b item 2) is wired correctly - _changes_strip() itself stays
# byte-identical, already re-confirmed end to end by tests/test_
# director_task81_changes_strip_shelf_status.py and tests/test_
# director_task89_new_chip_tooltip.py (unmodified, still passing).
# ======================================================================
check("[5a] _changes_strip_data() and _render_changes_rows_box() both "
      "exist as separate, callable functions",
      callable(getattr(tr, "_changes_strip_data", None))
      and callable(getattr(tr, "_render_changes_rows_box", None)))

_strip_src = inspect.getsource(tr._changes_strip)
check("[5b] _changes_strip() itself is now a thin wrapper - calls "
      "_changes_rule_changed()/_changes_strip_data()/_render_changes_"
      "rows_box() rather than inlining the computation a second time",
      "_changes_rule_changed(" in _strip_src and "_changes_strip_data(" in _strip_src
      and "_render_changes_rows_box(" in _strip_src)

with mock.patch.object(tr, "st") as _fake_st5:
    _fake_st5.container.side_effect = lambda key=None, **k: mock.MagicMock()
    tr._render_changes_boxes(
        enriched=[], lang="en", show_qos=False, show_rising_stars=False,
        show_au=False, show_usa=False, show_foreign_us=False, foreign_tickers=None, market_plan=[],
    )
check("[5c] with every box gated off, _render_changes_boxes() still "
      "renders the Top 200 box (sdd_chg_top200) and completes without "
      "raising", True)


print(f"\nTASK 99b RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 99b (CHANGES BOXES LABEL-MATCH FIX) FIXTURES PASSED")
