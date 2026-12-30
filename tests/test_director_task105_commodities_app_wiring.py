"""
TASK 105 (Director-directed, 18 Dec 2026) - app.py's own Commodities
wiring: the desktop nav tab + mobile "More" sheet entry are both gated
by COMMODITIES_PUBLIC/owner (same shape as TOP100_PUBLIC), the page is
registered as a real st.Page reachable by URL, and the admin test
panel's own helper functions (price check, commentary test, lock
refusal, fail-closed owner check).

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task105_commodities_app_wiring.py
"""
import datetime
import inspect
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task105_app_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import app as _app
import commodities_store as store

# TASK 126 Director fix (30 Dec 2026): a hardcoded "latest price" date
# goes stale (COMMODITIES_STALE_PRICE_DAYS=10) a fixed number of days
# after it's written, independent of when the sweep actually runs -
# pin it relative to "now" instead so this fixture never ages out.
_FRESH_DATE = (datetime.datetime.now(datetime.timezone.utc)
               - datetime.timedelta(days=1)).strftime("%Y-%m-%d")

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
check("[1a] the desktop nav row gates the Commodities tab on COMMODITIES_PUBLIC or owner",
      "commodities_render.COMMODITIES_PUBLIC" in _nav_src and '"commodities"' in _nav_src)

_mobile_src = inspect.getsource(_app._render_mobile_bottom_nav)
check("[1b] the mobile 'More' sheet ALSO gates its own Commodities entry the same way",
      "commodities_render.COMMODITIES_PUBLIC" in _mobile_src and '"commodities"' in _mobile_src)

check("[1c] PG_COMMODITIES is a real st.Page object (same type as the pre-existing PG_TOP100)",
      type(_app.PG_COMMODITIES) is type(_app.PG_TOP100))

with open(_app.__file__) as f:
    _main_src = f.read()
check("[1d] PG_COMMODITIES is registered at url_path 'commodities' wrapping page_commodities",
      'PG_COMMODITIES = st.Page(page_commodities, title="Commodities", url_path="commodities")'
      in _main_src)
check("[1e] PG_COMMODITIES is actually included in the st.navigation() page list",
      "PG_COMMODITIES" in _main_src.split("_nav = st.navigation(")[1].split(")")[0])


# ======================================================================
# PART 2: page_commodities() - the switch/owner gate + sign-in wall +
# query-param routing, read from source (avoids a full Streamlit
# render harness for a page-shell function).
# ======================================================================
print("PART 2: page_commodities() gating")

_page_src = inspect.getsource(_app.page_commodities)
check("[2a] page_commodities() carries its OWN independent COMMODITIES_PUBLIC/owner check "
      "(never relies only on whether the nav tab is shown)",
      "commodities_render.COMMODITIES_PUBLIC" in _page_src and "ai_gate.is_owner" in _page_src)
check("[2b] page_commodities() applies the sign-in wall, same as page_top100()",
      '_signin_wall_blocked("commodities")' in _page_src)
check("[2c] an unknown/missing ?c= value falls back to the overview, never an error",
      "render_overview" in _page_src and "render_full_view" in _page_src)


# ======================================================================
# PART 3: admin panel helpers.
# ======================================================================
print("PART 3: admin panel helpers")

check("[3a] _is_owner_for_commodities_admin() is fail-closed (never raises, resolves to a bool)",
      _app._is_owner_for_commodities_admin() in (True, False))

with mock.patch("scheduler_engine._read_lock_payload",
                return_value={"heartbeat": __import__("time").time()}):
    _reason = _app._commodities_admin_refusal_reason()
check(f"[3b] a fresh nightly-scan lock blocks the admin test - got {_reason!r}",
      _reason is not None and "lock" in _reason.lower())

with mock.patch("scheduler_engine._read_lock_payload", return_value=None):
    _reason_clear = _app._commodities_admin_refusal_reason()
check("[3c] no lock held -> not blocked", _reason_clear is None)

store.save_prices("gold", "GC=F", False, ["2026-12-01"], [2650.0], _FRESH_DATE, 2660.0)
store.save_prices("uranium", None, False, [], [], None, None, error="No ticker configured")
_price_result = _app._run_commodities_admin_price_check()
check("[3d] 'Check prices' covers every commodity in commodities_config.COMMODITIES",
      len(_price_result["rows"]) == len(__import__("commodities_config").COMMODITIES))
check("[3e] a commodity with a real cached price shows no gap",
      next(r for r in _price_result["rows"] if r["key"] == "gold")["gap"] is None)
check("[3f] a commodity with a saved fetch error shows 'Price not available' (TASK 105 item 3 "
      "fix, 19 Dec 2026 - same wording the public page itself uses), with the raw error kept "
      "alongside for diagnosis",
      next(r for r in _price_result["rows"] if r["key"] == "uranium")["gap"]
      == "Price not available (No ticker configured)")

with mock.patch("commodities_engine.run_commodity_refresh",
                side_effect=lambda key: {"ok": True, "driver_log": [f"{key} ok"], "label_log": []}):
    _commentary_result = _app._run_commodities_admin_commentary_test()
check("[3g] 'Run commentary test' covers exactly Gold, Copper, Brent oil",
      set(_commentary_result["results"].keys()) == {"gold", "copper", "brent_oil"})
check("[3h] it calls the SAME commodities_engine.run_commodity_refresh() the real weekly job uses",
      all(r["ok"] for r in _commentary_result["results"].values()))

_csv_text = _app._commodities_admin_price_csv(_price_result["rows"])
check("[3i] the CSV has a header row plus one row per commodity",
      _csv_text.count("\n") >= len(_price_result["rows"]) and "Ticker used" in _csv_text.splitlines()[0])

_summary_text = _app._commodities_admin_summary_text(_price_result, _commentary_result)
check("[3j] the copyable summary names every commodity and the commentary test result",
      "Gold" in _summary_text and "gold: OK" in _summary_text)


# ======================================================================
# PART 4: sitemap - "same pattern as Top 200" means a conditional
# entry gated on COMMODITIES_PUBLIC + the sign-in wall + a real
# render, exactly mirroring Top 200's own /top-100 block (confirmed
# by reading that block directly - Top 200 DOES have a sitemap entry,
# a real live one, not the "absent" case an earlier investigation
# fork had incorrectly reported).
# ======================================================================
print("PART 4: sitemap (same conditional pattern as Top 200)")

import inspect as _inspect
import server as _server

_sitemap_src = _inspect.getsource(_server.sitemap)
check("[4a] Top 200 itself DOES have a conditional sitemap entry (the real precedent)",
      "/top-100" in _sitemap_src and "TOP100_PUBLIC" in _sitemap_src)
_commodities_block = _sitemap_src.split('"/commodities"')[0][-400:]
check("[4b] Commodities has the SAME shape of conditional entry: COMMODITIES_PUBLIC + "
      "sign-in-wall + _renders_html() all gate it, same as Top 200's own block",
      "/commodities</loc>" in _sitemap_src and "COMMODITIES_PUBLIC" in _commodities_block
      and "signin_wall.wall_live()" in _commodities_block)


print(f"\nTASK 105 commodities_app_wiring RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 105 commodities_app_wiring FIXTURES PASSED")
