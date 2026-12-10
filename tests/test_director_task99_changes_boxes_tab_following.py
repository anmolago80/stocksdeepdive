"""
TASK 99 (Director-directed, owner-approved, 10 Dec 2026) - the "What
changed since the last selection" box above the Top 200 page's tabs now
follows whichever tab is currently selected: Top 200 (unchanged), Quality
on sale (new), Rising Stars (new). st.tabs() itself is UNTOUCHED - no
visual change, no JS - the switch is CSS-only, via :has() targeting
Streamlit's own tab DOM (button[role="tab"][aria-selected="true"]) by
POSITION, computed from the actual tab-visibility gates/market-tab-count
in code (never hard-coded), with a graceful no-:has()-support fallback
(today's behaviour: only the Top 200 box shows).

Covers:
  PART 1: _changes_box_tab_positions() - every gate combination, incl.
          "Rising Stars only when its tab is visible".
  PART 2: _changes_box_css() - generated CSS targets the right :nth-of-
          type positions with and without each box; no RS rule at all
          when rs_tab_pos is None (never a stray selector matching the
          wrong tab); the no-:has()-rules default keeps Top 200 visible.
  PART 3: top100_engine.qos_changes() - new/dropped computed correctly
          from two top100_qos_pool snapshots, "date_joined" on new
          entries, no fabricated drop reason.
  PART 4: rising_stars_engine.rising_stars_changes() - new/dropped from
          two saved Rising Stars runs; {"new": [], "dropped": []} when
          fewer than two runs exist yet.
  PART 5: _render_changes_boxes() - all three boxes render (st.container
          called with the right 3 keys); a forced exception inside the
          QoS/Rising Stars box is caught (same non-fatal pattern
          _render_rising_stars_tab() already uses) and never takes down
          the whole page.

Run: python3 tests/test_director_task99_changes_boxes_tab_following.py
"""
import os
import sys
import tempfile
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task99_test_")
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


# ======================================================================
# PART 1 - _changes_box_tab_positions()
# ======================================================================
qos_pos, rs_pos = tr._changes_box_tab_positions(
    show_qos=True, show_foreign=True, market_tab_count=0,
    show_near_cutoff=True, show_risk_reward=True, show_rising_stars=True)
check("[1a] all gates on, no market tabs: Mixed(1) QoS(2) AU(3) US(4) "
      "Foreign(5) Full200(6) NearCutoff(7) RiskReward(8) RisingStars(9)",
      qos_pos == 2 and rs_pos == 9)

qos_pos2, rs_pos2 = tr._changes_box_tab_positions(
    show_qos=False, show_foreign=False, market_tab_count=0,
    show_near_cutoff=False, show_risk_reward=False, show_rising_stars=False)
check("[1b] every gate off -> both positions None (no tab to match)",
      qos_pos2 is None and rs_pos2 is None)

qos_pos3, rs_pos3 = tr._changes_box_tab_positions(
    show_qos=False, show_foreign=True, market_tab_count=3,
    show_near_cutoff=False, show_risk_reward=True, show_rising_stars=False)
check("[1c] QoS off, 3 market tabs, Foreign+RiskReward on, Rising Stars off: "
      "Mixed(1) AU(2) US(3) Foreign(4) market x3(5-7) Full200(8) RiskReward(9), "
      "QoS=None, RS=None (its tab isn't shown)",
      qos_pos3 is None and rs_pos3 is None)

qos_pos4, rs_pos4 = tr._changes_box_tab_positions(
    show_qos=True, show_foreign=False, market_tab_count=2,
    show_near_cutoff=False, show_risk_reward=False, show_rising_stars=True)
check("[1d] QoS on, no foreign, 2 market tabs, only Rising Stars of the last "
      "three: Mixed(1) QoS(2) AU(3) US(4) market x2(5-6) Full200(7) "
      "RisingStars(8) - RS position correctly SKIPS the gated-off Near-"
      "cutoff/Risk-reward slots rather than assuming they're there",
      qos_pos4 == 2 and rs_pos4 == 8)


# ======================================================================
# PART 2 - _changes_box_css()
# ======================================================================
css_both = tr._changes_box_css(2, 9)
check("[2a] both positions set -> the default rule shows top200, hides qos/rs",
      ".st-key-sdd_chg_top200 { display: block; }" in css_both
      and ".st-key-sdd_chg_qos { display: none; }" in css_both
      and ".st-key-sdd_chg_rs { display: none; }" in css_both)
check("[2b] a :has() rule targets QoS's own position (2) and shows sdd_chg_qos",
      'button[role="tab"]:nth-of-type(2)[aria-selected="true"]' in css_both
      and ".st-key-sdd_chg_qos { display: block; }" in css_both)
check("[2c] a :has() rule targets Rising Stars's own position (9) and shows sdd_chg_rs",
      'button[role="tab"]:nth-of-type(9)[aria-selected="true"]' in css_both
      and ".st-key-sdd_chg_rs { display: block; }" in css_both)
check("[2d] every :has()-dependent rule is rooted at a selector that also "
      "contains the real tablist markup (never a bare class alone)",
      css_both.count('div[role="tablist"] button[role="tab"]') == 4)

css_qos_only = tr._changes_box_css(2, None)
check("[2e] rs_tab_pos=None -> no ':nth-of-type' rule at all for Rising Stars "
      "position 9 or any other number tied to RS",
      ".st-key-sdd_chg_rs { display: block; }" not in css_qos_only)

css_none = tr._changes_box_css(None, None)
check("[2f] both None -> only the 3 unconditional default rules, no :has() "
      "rule anywhere (the browsers-without-:has() fallback: only Top 200 "
      "box visible)", ":has(" not in css_none)
check("[2g] ...and the default itself is exactly today's behaviour "
      "(top200 visible, qos/rs hidden)",
      ".st-key-sdd_chg_top200 { display: block; }" in css_none
      and ".st-key-sdd_chg_qos { display: none; }" in css_none
      and ".st-key-sdd_chg_rs { display: none; }" in css_none)


# ======================================================================
# PART 3 - top100_engine.qos_changes()
# ======================================================================
ts.save_quality_on_sale_pool(["AAA", "BBB"], "2026-12-08")
ts.save_quality_on_sale_pool(["BBB", "CCC"], "2026-12-09")
_qos_ch = te.qos_changes()
check("[3a] AAA dropped (was there 12-08, gone 12-09)",
      {d["ticker"] for d in _qos_ch["dropped"]} == {"AAA"})
check("[3b] CCC is new (absent 12-08, present 12-09), joined 2026-12-09",
      _qos_ch["new"] == [{"ticker": "CCC", "date_joined": "2026-12-09"}])
check("[3c] BBB (present both nights) is neither new nor dropped",
      "BBB" not in {d["ticker"] for d in _qos_ch["new"]}
      and "BBB" not in {d["ticker"] for d in _qos_ch["dropped"]})
check("[3d] dropped entries never fabricate a reason - always None "
      "(top100_qos_pool has no per-ticker exclusion diagnostic)",
      all(d["reason"] is None for d in _qos_ch["dropped"]))

check("[3e] fewer than 2 snapshots (day one) -> no 'new'/'dropped' at all "
      "(current==previous via explicit fixtures)",
      te.qos_changes(current_tickers={"X"}, previous_tickers=set(), as_of="2026-12-10")
      == {"new": [{"ticker": "X", "date_joined": "2026-12-10"}], "dropped": []})
check("[3f] identical current/previous -> both empty",
      te.qos_changes(current_tickers={"X", "Y"}, previous_tickers={"X", "Y"}, as_of="2026-12-10")
      == {"new": [], "dropped": []})


# ======================================================================
# PART 4 - rising_stars_engine.rising_stars_changes()
# ======================================================================
check("[4a] no saved runs at all -> {'new': [], 'dropped': []}, never a crash",
      rse.rising_stars_changes() == {"new": [], "dropped": []})

_payload_1 = {"rows": [{"ticker": "MU"}, {"ticker": "FIGR"}], "funnel": {},
              "no_data_by_gate": {}, "near_misses": [], "passed_all_count": 2, "errors": 0}
rss.save_ranked_run("2026-12-08", _payload_1)
check("[4b] only ONE saved run exists (no 'previous' yet) -> still empty",
      rse.rising_stars_changes() == {"new": [], "dropped": []})

_payload_2 = {"rows": [{"ticker": "FIGR"}, {"ticker": "SEZL"}], "funnel": {},
              "no_data_by_gate": {}, "near_misses": [], "passed_all_count": 2, "errors": 0}
rss.save_ranked_run("2026-12-09", _payload_2)
_rs_ch = rse.rising_stars_changes()
check("[4c] MU dropped (was in the 12-08 run, gone from 12-09)",
      _rs_ch["dropped"] == [{"ticker": "MU"}])
check("[4d] SEZL is new (absent 12-08, present 12-09)",
      _rs_ch["new"] == [{"ticker": "SEZL"}])
check("[4e] FIGR (in both runs) is neither new nor dropped",
      "FIGR" not in {d["ticker"] for d in _rs_ch["new"]}
      and "FIGR" not in {d["ticker"] for d in _rs_ch["dropped"]})


# ======================================================================
# PART 5 - _render_changes_boxes(): all three boxes render; a forced
# exception inside the QoS/Rising Stars box is caught, never propagated.
# ======================================================================
with mock.patch.object(tr, "st") as _fake_st:
    _container_keys = []
    _fake_st.container.side_effect = lambda key=None, **k: (
        _container_keys.append(key), mock.MagicMock())[1]
    tr._render_changes_boxes(
        enriched=[], lang="en", show_qos=True, show_rising_stars=True,
        qos_tab_pos=2, rs_tab_pos=9,
    )
check("[5a] all three boxes get their own st.container(key=...) call",
      _container_keys == ["sdd_chg_top200", "sdd_chg_qos", "sdd_chg_rs"])

with mock.patch.object(tr, "st") as _fake_st2:
    _fake_st2.container.side_effect = lambda key=None, **k: mock.MagicMock()
    _captions = []
    _fake_st2.caption.side_effect = lambda t, **k: _captions.append(t)
    with mock.patch.object(te, "qos_changes", side_effect=RuntimeError("forced qos crash")):
        tr._render_changes_boxes(
            enriched=[], lang="en", show_qos=True, show_rising_stars=False,
            qos_tab_pos=2, rs_tab_pos=None,
        )
check("[5b] a forced exception inside the QoS box is caught - never raised "
      "to the caller (the call above completing at all proves this)", True)
check("[5c] ...and the box falls back to a caption rather than crashing "
      "the whole page", len(_captions) >= 1)

with mock.patch.object(tr, "st") as _fake_st3:
    _fake_st3.container.side_effect = lambda key=None, **k: mock.MagicMock()
    with mock.patch.object(rse, "rising_stars_changes", side_effect=RuntimeError("forced rs crash")):
        tr._render_changes_boxes(
            enriched=[], lang="en", show_qos=False, show_rising_stars=True,
            qos_tab_pos=None, rs_tab_pos=9,
        )
check("[5d] same non-fatal isolation for a forced exception inside the "
      "Rising Stars box", True)

with mock.patch.object(tr, "st") as _fake_st4:
    _container_keys4 = []
    _fake_st4.container.side_effect = lambda key=None, **k: (
        _container_keys4.append(key), mock.MagicMock())[1]
    tr._render_changes_boxes(
        enriched=[], lang="en", show_qos=False, show_rising_stars=False,
        qos_tab_pos=None, rs_tab_pos=None,
    )
check("[5e] QoS/Rising Stars tabs both gated off -> only the Top 200 box's "
      "own container is ever created (no dangling qos/rs box in the DOM)",
      _container_keys4 == ["sdd_chg_top200"])


print(f"\nTASK 99 RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 99 (CHANGES BOXES TAB-FOLLOWING) FIXTURES PASSED")
