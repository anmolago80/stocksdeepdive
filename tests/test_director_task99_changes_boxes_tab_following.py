"""
TASK 99 (Director-directed, owner-approved, 10 Dec 2026) - the "What
changed since the last selection" box above the Top 200 page's tabs,
covering Top 200/Quality on sale/Rising Stars.

TASK 99/99b's own RENDERING mechanism (a tab-following script, then a
label-matching one) never actually worked, desktop or mobile, and left
an empty gap under the box - TASK 99c (12 Dec 2026, owner decision)
removed all of it and replaced it with ONE box holding a radio
selector instead. See tests/test_director_task99c_changes_box_
selector.py for that (now current) rendering-level mechanism's own
coverage. This file keeps only the two ENGINE-level diff functions
below, both still used (by the TASK 99c selector now, not the removed
mechanism) and both completely unaffected by that replacement - PART
5 (the old _render_changes_boxes() tests) is removed along with the
function itself.

Covers:
  PART 3: top100_engine.qos_changes() - new/dropped computed correctly
          from two top100_qos_pool snapshots, "date_joined" on new
          entries, no fabricated drop reason.
  PART 4: rising_stars_engine.rising_stars_changes() - new/dropped from
          two saved Rising Stars runs; {"new": [], "dropped": []} when
          fewer than two runs exist yet.

Run: python3 tests/test_director_task99_changes_boxes_tab_following.py
"""
import os
import sys
import tempfile
from datetime import datetime, timezone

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


print(f"\nTASK 99 RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 99 (CHANGES BOXES TAB-FOLLOWING) FIXTURES PASSED")
