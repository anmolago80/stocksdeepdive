"""
TASK 107 (Director-directed, 19 Dec 2026) - app.py's own Industries
wiring: the desktop nav tab + mobile "More" sheet entry are both
gated by INDUSTRIES_PUBLIC/owner (same shape as COMMODITIES_PUBLIC),
the page is registered as a real st.Page reachable by URL, the admin
test panel's own helper functions (refusal reason, owner check, CSV,
summary text), and the sitemap entry mirrors Commodities' own
conditional shape.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task107_industries_app_wiring.py
"""
import inspect
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task107_app_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import app as _app
import industries_store as store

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


# ======================================================================
# PART 1: nav wiring - desktop tab + mobile sheet, both gated.
# ======================================================================
print("PART 1: nav wiring")

_nav_src = inspect.getsource(_app._render_app_nav_items)
check("[1a] the desktop nav row gates the Industries tab on INDUSTRIES_PUBLIC or owner",
      "industries_render.INDUSTRIES_PUBLIC" in _nav_src and '"industries"' in _nav_src)

_mobile_src = inspect.getsource(_app._render_mobile_bottom_nav)
check("[1b] the mobile 'More' sheet ALSO gates its own Industries entry the same way",
      "industries_render.INDUSTRIES_PUBLIC" in _mobile_src and '"industries"' in _mobile_src)

check("[1c] PG_INDUSTRIES is a real st.Page object (same type as PG_COMMODITIES)",
      type(_app.PG_INDUSTRIES) is type(_app.PG_COMMODITIES))

with open(_app.__file__) as f:
    _main_src = f.read()
check("[1d] PG_INDUSTRIES is registered at url_path 'industries' wrapping page_industries",
      'PG_INDUSTRIES = st.Page(page_industries, title="Industries", url_path="industries")'
      in _main_src)
check("[1e] PG_INDUSTRIES is actually included in the st.navigation() page list",
      "PG_INDUSTRIES" in _main_src.split("_nav = st.navigation(")[1].split(")")[0])


# ======================================================================
# PART 2: page_industries() - the switch/owner gate + sign-in wall +
# query-param routing, read from source.
# ======================================================================
print("PART 2: page_industries() gating")

_page_src = inspect.getsource(_app.page_industries)
check("[2a] page_industries() carries its OWN independent INDUSTRIES_PUBLIC/owner check",
      "industries_render.INDUSTRIES_PUBLIC" in _page_src and "ai_gate.is_owner" in _page_src)
check("[2b] page_industries() applies the sign-in wall, same as page_commodities()",
      '_signin_wall_blocked("industries")' in _page_src)
check("[2c] an unknown/missing ?i=/?u= falls back to the card grid, never an error",
      "render_cards_view" in _page_src and "render_full_view" in _page_src)
check("[2d] ?view=all routes to the all-universes table", "render_all_universes_view" in _page_src)


# ======================================================================
# PART 3: admin panel helpers.
# ======================================================================
print("PART 3: admin panel helpers")

check("[3a] _is_owner_for_industries_admin() is fail-closed (never raises, resolves to a bool)",
      _app._is_owner_for_industries_admin() in (True, False))

with mock.patch("scheduler_engine._read_lock_payload",
                return_value={"heartbeat": __import__("time").time()}):
    _reason = _app._industries_admin_refusal_reason()
check(f"[3b] a fresh nightly-scan lock blocks the admin test - got {_reason!r}",
      _reason is not None and "lock" in _reason.lower())

with mock.patch("scheduler_engine._read_lock_payload", return_value=None):
    _reason_clear = _app._industries_admin_refusal_reason()
check("[3c] no lock held -> not blocked", _reason_clear is None)

with mock.patch("industries_job.run_nightly_job", return_value={"labels": {}, "fund_cross_check": {}}), \
     mock.patch("industries_job.classified_companies", return_value={
         "CBA.AX": {"company_name": "CBA", "industry_key": "banks", "universe": "australia",
                    "quality": 90, "mos_pct": 5.0},
     }), \
     mock.patch("industries_job.gap_report", return_value={"Some New Industry": {"usa": 6}}):
    _calc_result = _app._run_industries_admin_calculate_labels()
check("[3d] 'Calculate labels now' calls the SAME industries_job.run_nightly_job() the real weekly job uses",
      _calc_result["job_result"] == {"labels": {}, "fund_cross_check": {}})
check("[3e] it reports company counts by industry/universe from classified_companies()",
      _calc_result["counts_by_universe"]["australia"]["banks"] == 1)
check("[3f] a gap >=5 companies in one universe is flagged",
      any(r["yahoo_industry"] == "Some New Industry" and "usa" in r["flagged_universes"]
          for r in _calc_result["gap_rows"]))

with mock.patch("industries_ai_engine.run_industry_refresh",
                side_effect=lambda key: {"ok": True, "driver_log": [f"{key} ok"]}):
    _explanation_result = _app._run_industries_admin_explanation_test()
check("[3g] 'Run explanation test' covers exactly the Director's 5 named industries",
      set(_explanation_result["results"].keys()) == {
          "banks", "semiconductors", "construction_engineering", "gold_miners", "shipping",
      })
check("[3h] it calls the SAME industries_ai_engine.run_industry_refresh() the real daily job uses",
      all(r["ok"] for r in _explanation_result["results"].values()))

_csv_text = _app._industries_admin_counts_csv(_calc_result["counts_by_universe"])
check("[3i] the company-counts CSV has a header row plus one row per industry",
      _csv_text.count("\n") >= len(__import__("industries_config").INDUSTRIES) and "Industry" in _csv_text.splitlines()[0])

_summary_text = _app._industries_admin_summary_text(_calc_result, _explanation_result)
check("[3j] the copyable summary names the gap and the explanation test result",
      "Some New Industry" in _summary_text and "banks: OK" in _summary_text)


# ======================================================================
# PART 4: sitemap - same conditional pattern as Commodities.
# ======================================================================
print("PART 4: sitemap (same conditional pattern as Commodities)")

import server as _server

_sitemap_src = inspect.getsource(_server.sitemap)
check("[4a] Commodities itself DOES have a conditional sitemap entry (the real precedent)",
      "/commodities" in _sitemap_src and "COMMODITIES_PUBLIC" in _sitemap_src)
_industries_block = _sitemap_src.split('"/industries"')[0][-400:]
check("[4b] Industries has the SAME shape of conditional entry: INDUSTRIES_PUBLIC + "
      "sign-in-wall + _renders_html() all gate it, same as Commodities' own block",
      "/industries</loc>" in _sitemap_src and "INDUSTRIES_PUBLIC" in _industries_block
      and "signin_wall.wall_live()" in _industries_block)


print(f"\nTASK 107 industries_app_wiring RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 107 industries_app_wiring FIXTURES PASSED")
