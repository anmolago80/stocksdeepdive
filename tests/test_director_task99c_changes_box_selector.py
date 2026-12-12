"""
TASK 99c (Director/owner-directed, owner decision 12 Dec 2026) - the
owner reported TASK 99/99b's tab-following "what changed" box simply
never worked, desktop or mobile, and left an empty gap under the box
even when it didn't. Replaces that mechanism ENTIRELY with ONE box in
the same place above the tabs, holding a horizontal st.radio selector
(Top 200 / Quality on sale / Rising Stars) that picks which content
shows INSIDE that same box - no hidden elements, no injected script,
nothing that can leave a stray gap. st.tabs() itself stays untouched.

TASK 99's own label-matching script, the per-tab hidden st.container()
boxes (country/market tabs included), the show/hide <style> block,
_changes_box_plan()/_changes_box_script() and every country-tab
membership helper are all removed outright - see tests/test_director_
task99_changes_boxes_tab_following.py (trimmed to its own still-valid
engine-level coverage) for that history.

Covers:
  PART 1: the default option (no prior session_state) is "Top 200",
          and it shows the real Top 200 new/dropped/awaiting/not-rated
          content plus the "· Top 200" title.
  PART 2: selecting "Quality on sale" shows its own new (with date
          joined)/dropped content and "· Quality on sale" title;
          selecting "Rising Stars" (2+ saved runs) shows its own new/
          dropped content and "· Rising Stars" title.
  PART 3: the Rising Stars OPTION is offered only when show_rising_
          stars is True (the same gate the Rising Stars TAB itself
          uses) - absent from the radio's own options otherwise, and
          selecting it is impossible. TASK 99c fix (Director review,
          12 Dec 2026): Quality on sale is gated the SAME way, via a
          new show_qos param (the exact _show_quality_on_sale_tab
          gate - _quality_on_sale_live() or owner - render_top100_
          page() uses for that tab itself), replacing the original
          draft's "always offered" behaviour - a public viewer with
          the flag off sees options == ["top200"]; the owner sees
          all three.
  PART 4: fewer than 2 saved Rising Stars runs -> the task's own
          explicit caption ("Changes show after the second nightly
          run."), told apart from "2 runs, genuinely no diff" (which
          still shows the generic "no changes" caption).
  PART 5: the old mechanism is genuinely gone - no tab-following
          script, no _changes_box_plan()/_changes_box_script(), no
          country-tab membership helpers, no per-option hidden
          containers; _render_changes_box_selector()'s own source
          never touches st.components.v1.html (the removed script's
          own injection point) and creates exactly ONE st.container()
          - nothing left over that could leave an empty gap under the
          box.
  PART 6: a forced exception inside the selected option's own content
          render is caught, never propagated (same non-fatal pattern
          every other "what changed" box in this codebase already
          uses).

Run: python3 tests/test_director_task99c_changes_box_selector.py
"""
import inspect
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task99c_test_")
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


import top100_engine as te
import top100_render as tr
import top100_store as ts
import rising_stars_engine as rse
import rising_stars_store as rss

if os.path.exists(ts.DB_PATH):
    os.remove(ts.DB_PATH)

_EN_TOP200 = tr._t("changes_option_top200", "en")
_EN_QOS = tr._t("tab_quality_on_sale", "en")
_EN_RS = tr._t("tab_rising_stars", "en")

# A real pool new/dropped diff for the Top 200 option, and a real QoS
# new/dropped diff, and two saved Rising Stars runs with a real diff -
# all through the REAL store functions, same convention the rest of
# this codebase's own test suite uses (no fixture-shaped mocking for
# data that's cheap to set up for real).
ts.save_pool(
    [{"ticker": "OLDCO", "company_name": "Old Co", "universe": "Test", "value_score": 70,
      "mos_pct": 5, "price": 2, "intrinsic_value": 2.1, "currency": "AUD",
      "psychology": "neutral", "sector": "Energy", "dividend_yield_pct": 0,
      "cutoff_value_score": 65}],
    "2026-12-09",
)
ts.save_pool(
    [{"ticker": "NEWCO", "company_name": "New Co", "universe": "Test", "value_score": 80,
      "mos_pct": 10, "price": 1, "intrinsic_value": 1.1, "currency": "USD",
      "psychology": "neutral", "sector": "Tech", "dividend_yield_pct": 0,
      "cutoff_value_score": 65}],
    "2026-12-10",
)
_enriched = [{"ticker": "NEWCO", "value_score": 80, "currency": "USD", "score_row": {"not_rated": False}}]

ts.save_quality_on_sale_pool(["AAA", "BBB"], "2026-12-08")
ts.save_quality_on_sale_pool(["BBB", "CCC"], "2026-12-09")

_rs_payload_1 = {"rows": [{"ticker": "MU"}, {"ticker": "FIGR"}], "funnel": {},
                 "no_data_by_gate": {}, "near_misses": [], "passed_all_count": 2, "errors": 0}
rss.save_ranked_run("2026-12-08", _rs_payload_1)
_rs_payload_2 = {"rows": [{"ticker": "FIGR"}, {"ticker": "SEZL"}], "funnel": {},
                 "no_data_by_gate": {}, "near_misses": [], "passed_all_count": 2, "errors": 0}
rss.save_ranked_run("2026-12-09", _rs_payload_2)


def _run_selector(show_rising_stars, preset_option=None, show_qos=True):
    """Runs _render_changes_box_selector() with `st` mocked just enough
    to drive it like the real Streamlit runtime would: a real dict for
    session_state (so the function's own session_state read/write
    round-trips correctly), and st.radio() returning whatever that
    dict holds for its own key (simulating "the user already has this
    option selected", or the function's own default-reset for a first
    render). `show_qos` defaults to True so PARTs 1/2/4/6 (which exist
    to test content/caption behaviour, not the gate itself) keep their
    original "Quality on sale always visible" shape - PART 3 below is
    the one that actually varies it. Returns (markdown_calls,
    container_keys, captions)."""
    session_state = {}
    if preset_option is not None:
        session_state["sdd_chg_selected_option"] = preset_option
    markdown_calls = []
    container_keys = []
    captions = []
    with mock.patch.object(tr, "st") as fake_st:
        fake_st.session_state = session_state
        fake_st.radio.side_effect = lambda *a, key=None, **k: session_state.get(key)
        fake_st.markdown.side_effect = lambda *a, **k: markdown_calls.append(a[0] if a else "")
        fake_st.caption.side_effect = lambda *a, **k: captions.append(a[0] if a else "")

        def _container_side_effect(key=None, **k):
            container_keys.append(key)
            cm = mock.MagicMock()
            cm.__enter__ = mock.MagicMock(return_value=mock.MagicMock())
            cm.__exit__ = mock.MagicMock(return_value=False)
            return cm
        fake_st.container.side_effect = _container_side_effect

        tr._render_changes_box_selector(_enriched, "en", show_rising_stars=show_rising_stars,
                                         show_qos=show_qos)
    return markdown_calls, container_keys, captions


# ======================================================================
# PART 1 - default option (no prior session_state) is Top 200, and it
# shows the real Top 200 content + "· Top 200" title.
# ======================================================================
_md1, _keys1, _caps1 = _run_selector(show_rising_stars=True, preset_option=None)
check("[1a] exactly one box container is created (sdd_chg_box)",
      _keys1 == ["sdd_chg_box"])
check("[1b] the title line is 'What changed since the last selection · Top 200'",
      any(f"· {_EN_TOP200}" in m for m in _md1) and any(tr._t("changes_heading", "en") in m for m in _md1))
check("[1c] the real Top 200 new/dropped diff rendered - the content card "
      "('What changed since the last selection' heading, show_heading=False "
      "so it's not duplicated) is present via a chip for NEWCO/OLDCO",
      any("NEWCO" in m for m in _md1) and any("OLDCO" in m for m in _md1))
check("[1d] the content's own internal heading is suppressed (show_heading="
      "False) - the bare, un-suffixed heading never appears a second time",
      sum(1 for m in _md1 if m.strip() == f"**{tr._t('changes_heading', 'en')}**") == 0)


# ======================================================================
# PART 2 - each option shows its own content + title.
# ======================================================================
_md2, _, _ = _run_selector(show_rising_stars=True, preset_option="qos")
check("[2a] Quality on sale title is '... · Quality on sale'",
      any(f"· {_EN_QOS}" in m for m in _md2))
check("[2b] Quality on sale's own new/dropped content rendered (CCC new, "
      "AAA dropped)", any("CCC" in m for m in _md2) and any("AAA" in m for m in _md2))

_md3, _, _ = _run_selector(show_rising_stars=True, preset_option="rs")
check("[3a] Rising Stars title is '... · Rising Stars'",
      any(f"· {_EN_RS}" in m for m in _md3))
check("[3b] Rising Stars' own new/dropped content rendered (SEZL new, "
      "MU dropped, from the 2 saved runs set up above)",
      any("SEZL" in m for m in _md3) and any("MU" in m for m in _md3))


# ======================================================================
# PART 3 - the Rising Stars OPTION only exists when show_rising_stars
# is True; Quality on sale OPTION only exists when show_qos is True
# (TASK 99c fix, Director review 12 Dec 2026 - the SAME _show_quality_
# on_sale_tab gate render_top100_page() uses for that tab itself).
# ======================================================================
_captured_options = {}


def _capture_radio_options(label, options, **k):
    _captured_options["options"] = list(options)
    return options[0]


def _run_part3(show_rising_stars, show_qos):
    with mock.patch.object(tr, "st") as fake_st:
        fake_st.session_state = {}
        fake_st.radio.side_effect = _capture_radio_options
        fake_st.container.side_effect = lambda key=None, **k: mock.MagicMock(
            __enter__=mock.MagicMock(return_value=mock.MagicMock()), __exit__=mock.MagicMock(return_value=False))
        tr._render_changes_box_selector(_enriched, "en", show_rising_stars=show_rising_stars,
                                         show_qos=show_qos)
    return list(_captured_options["options"])


check("[4a] show_rising_stars=False, show_qos=True -> 'rs' is NOT one of "
      "the radio's own options at all (never offered, not just hidden)",
      "rs" not in _run_part3(show_rising_stars=False, show_qos=True))
check("[4b] show_rising_stars=False, show_qos=True -> 'qos' IS still one "
      "of the options", "qos" in _run_part3(show_rising_stars=False, show_qos=True))
check("[4c] 'top200' is always the first option",
      _run_part3(show_rising_stars=False, show_qos=True)[0] == "top200")
check("[4d] show_rising_stars=True, show_qos=True -> 'rs' IS one of the options",
      "rs" in _run_part3(show_rising_stars=True, show_qos=True))

check("[4e] public viewer, flag off (show_rising_stars=False, show_qos="
      "False) -> options == ['top200'] exactly - no Quality on sale, no "
      "Rising Stars offered at all",
      _run_part3(show_rising_stars=False, show_qos=False) == ["top200"])
check("[4f] owner (show_rising_stars=True, show_qos=True) -> options == "
      "['top200', 'qos', 'rs'] - all three offered",
      _run_part3(show_rising_stars=True, show_qos=True) == ["top200", "qos", "rs"])
check("[4g] show_qos=False, show_rising_stars=True -> 'qos' is NOT one of "
      "the options even though Rising Stars is",
      _run_part3(show_rising_stars=True, show_qos=False) == ["top200", "rs"])


# ======================================================================
# PART 4 - fewer than 2 saved Rising Stars runs -> the task's own
# explicit caption, told apart from "2 runs, no diff".
# ======================================================================
if os.path.exists(rss.DB_PATH):
    os.remove(rss.DB_PATH)
rss.save_ranked_run("2026-12-10", {"rows": [{"ticker": "ONLY"}], "funnel": {},
                                    "no_data_by_gate": {}, "near_misses": [],
                                    "passed_all_count": 1, "errors": 0})
_md6, _, _caps6 = _run_selector(show_rising_stars=True, preset_option="rs")
check("[5a] only ONE saved run exists -> the dedicated 'second nightly run' "
      "caption shows, not the generic 'no changes' one",
      any(tr._t("changes_rs_awaiting_second_run", "en") in c for c in _caps6)
      and not any(tr._t("changes_none", "en") in c for c in _caps6))

rss.save_ranked_run("2026-12-11", {"rows": [{"ticker": "ONLY"}], "funnel": {},
                                    "no_data_by_gate": {}, "near_misses": [],
                                    "passed_all_count": 1, "errors": 0})
_md7, _, _caps7 = _run_selector(show_rising_stars=True, preset_option="rs")
check("[5b] now 2 runs exist with IDENTICAL rows (genuinely no diff) -> the "
      "generic 'no changes' caption shows instead - NOT the 'second nightly "
      "run' one (this is a real, comparable diff, just an empty one)",
      any(tr._t("changes_none", "en") in c for c in _caps7)
      and not any(tr._t("changes_rs_awaiting_second_run", "en") in c for c in _caps7))

# Restore the 2-run fixture PART 2/3 above relied on, for anything after.
if os.path.exists(rss.DB_PATH):
    os.remove(rss.DB_PATH)
rss.save_ranked_run("2026-12-08", _rs_payload_1)
rss.save_ranked_run("2026-12-09", _rs_payload_2)


# ======================================================================
# PART 5 - the old mechanism is genuinely gone; the new one creates no
# hidden elements and never touches st.components.v1.html.
# ======================================================================
for _name in ("_changes_box_plan", "_changes_box_script", "_render_changes_boxes",
              "_au_country_tab_member", "_usa_country_tab_member",
              "_foreign_us_country_tab_member", "_market_country_tab_member",
              "_country_tab_row_lookup", "_filter_changes_for_member"):
    check(f"[6a] {_name}() no longer exists on the module", not hasattr(tr, _name))

def _body_only(fn):
    """The function's own CODE, with its docstring stripped out - so a
    docstring that MENTIONS "st.container()" in prose (explaining what
    was removed) isn't confused with an actual second st.container(
    call in the real code."""
    src = inspect.getsource(fn)
    first = src.find('"""')
    second = src.find('"""', first + 3)
    if first == -1 or second == -1:
        return src
    return src[:first] + src[second + 3:]


_src_selector = inspect.getsource(tr._render_changes_box_selector)
_body_selector = _body_only(tr._render_changes_box_selector)
check("[6b] _render_changes_box_selector()'s own source never touches "
      "st.components.v1.html (the removed script's injection point - the "
      "owner's own suspected source of the empty gap)",
      "components.v1.html" not in _src_selector and "_components.html" not in _src_selector)
check("[6c] no MutationObserver/setTimeout JS literal survives anywhere "
      "in this function's own source",
      "MutationObserver" not in _src_selector and "setTimeout" not in _src_selector)
check("[6d] exactly ONE st.container( call in this function's own CODE "
      "(docstring prose excluded) - the box itself, never a second "
      "(hidden) one per option",
      _body_selector.count("st.container(") == 1)

_src_render_page = inspect.getsource(tr.render_top100_page)
check("[6e] render_top100_page()'s own call site uses the new selector, "
      "not the removed _render_changes_boxes()",
      "_render_changes_box_selector(" in _src_render_page
      and "_render_changes_boxes(" not in _src_render_page)


# ======================================================================
# PART 6 - a forced exception inside the selected option's own content
# render is caught, never propagated.
# ======================================================================
with mock.patch.object(tr, "st") as fake_st6:
    fake_st6.session_state = {"sdd_chg_selected_option": "qos"}
    fake_st6.radio.side_effect = lambda *a, key=None, **k: fake_st6.session_state.get(key)
    _captions6 = []
    fake_st6.caption.side_effect = lambda *a, **k: _captions6.append(a[0] if a else "")
    fake_st6.container.side_effect = lambda key=None, **k: mock.MagicMock(
        __enter__=mock.MagicMock(return_value=mock.MagicMock()), __exit__=mock.MagicMock(return_value=False))
    with mock.patch.object(te, "qos_changes", side_effect=RuntimeError("forced qos crash")):
        tr._render_changes_box_selector(_enriched, "en", show_rising_stars=True, show_qos=True)
check("[7a] a forced exception inside the selected (Quality on sale) "
      "option's own render is caught - never raised to the caller (the "
      "call above completing at all proves this)", True)
check("[7b] ...and falls back to the generic 'no changes' caption rather "
      "than crashing the whole page", len(_captions6) >= 1)


print(f"\nTASK 99c RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 99c (CHANGES BOX SELECTOR) FIXTURES PASSED")
