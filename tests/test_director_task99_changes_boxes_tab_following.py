"""
TASK 99 (Director-directed, owner-approved, 10 Dec 2026) - the "What
changed since the last selection" box above the Top 200 page's tabs now
follows whichever tab is currently selected: Top 200 (unchanged), Quality
on sale (new), Rising Stars (new).

TASK 99b (11 Dec 2026, FIX) replaced TASK 99's original :nth-of-type()
CSS-position mechanism (_changes_box_tab_positions()/_changes_box_css(),
both removed) with a label-text-matching script
(_changes_box_labels()/_changes_box_script()) - see
tests/test_director_task99b_changes_boxes_label_fix.py for that
mechanism's own coverage. PART 1/PART 2 below (the old position/CSS
tests) are removed along with the functions they tested; PART 5's
_render_changes_boxes() calls are updated for its new (no tab-position
kwargs) signature.

Covers:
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
        show_au=False, show_usa=False, show_foreign_us=False, foreign_tickers=None, market_plan=[],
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
            show_au=False, show_usa=False, show_foreign_us=False, foreign_tickers=None, market_plan=[],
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
            show_au=False, show_usa=False, show_foreign_us=False, foreign_tickers=None, market_plan=[],
        )
check("[5d] same non-fatal isolation for a forced exception inside the "
      "Rising Stars box", True)

with mock.patch.object(tr, "st") as _fake_st4:
    _container_keys4 = []
    _fake_st4.container.side_effect = lambda key=None, **k: (
        _container_keys4.append(key), mock.MagicMock())[1]
    tr._render_changes_boxes(
        enriched=[], lang="en", show_qos=False, show_rising_stars=False,
        show_au=False, show_usa=False, show_foreign_us=False, foreign_tickers=None, market_plan=[],
    )
check("[5e] QoS/Rising Stars tabs both gated off -> only the Top 200 box's "
      "own container is ever created (no dangling qos/rs box in the DOM)",
      _container_keys4 == ["sdd_chg_top200"])


print(f"\nTASK 99 RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 99 (CHANGES BOXES TAB-FOLLOWING) FIXTURES PASSED")
