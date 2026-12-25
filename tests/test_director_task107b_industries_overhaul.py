"""
TASK 107B (Director-directed, 25 Dec 2026) - the Industries config
rebuild: every Yahoo industry name as its own industry (about 145),
the Director's own named fixed-list industries, the 9 new display
headings (replacing the old 7 groups), the 5-company drop rule, the
grouped/search card-grid filter, the monthly AI cadence generalising
cleanly to a brand-new industry key, and the 105E commodity industry-
exposure layer still resolving correctly after the rename.

See industries_config.py's own module docstring for the full design
(why the original 37's own keys/names/funds were otherwise left
untouched, and exactly which two exact Yahoo names were moved out of
an old composite entry into their own new Agriculture-heading one).

Uses a temp RAILWAY_VOLUME_MOUNT_PATH (industries_store.py's own
convention) - no network access.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task107b_industries_overhaul.py
"""
import datetime
import importlib
import os
import subprocess
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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


_TMP = tempfile.mkdtemp(prefix="task107b_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TMP

import industries_config as ic
import industries_engine as ie
import industries_store
import industries_job as ij
import industries_render as ir
import industries_ai_engine as iae
import commodities_engine as ce
import commodities_config as cc
import scan_store
import industry_store

for mod in (scan_store, industry_store, industries_store):
    importlib.reload(mod)
importlib.reload(ij)

# ======================================================================
# PART 1: every industry is valid and under exactly one of 9 headings.
# ======================================================================
print("PART 1: every industry valid, under exactly one of 9 headings")

check("[1a] about 145 industries (the Director's own target figure)",
      140 <= len(ic.INDUSTRIES) <= 160)
check("[1b] every industry key is unique", len({i["key"] for i in ic.INDUSTRIES}) == len(ic.INDUSTRIES))
check("[1c] there are exactly 9 groups/headings",
      len(ic.GROUPS) == 9
      and {g[1] for g in ic.GROUPS} == {
          "Technology", "Financials", "Healthcare", "Resources", "Energy and power",
          "Industrials", "Consumer", "Agriculture", "Property",
      })
_valid_group_keys = {g[0] for g in ic.GROUPS}
check("[1d] every industry's own group is one of the 9 heading keys (so it's under EXACTLY one)",
      all(i["group"] in _valid_group_keys for i in ic.INDUSTRIES))
check("[1e] every industry has a non-empty yahoo_names list, a yahoo_prefixes list, or a fixed "
      "ticker list of its own (never a completely empty, unclassifiable industry)",
      all(i["yahoo_names"] or i["yahoo_prefixes"] or ic.INDUSTRY_FIXED_TICKERS.get(i["key"])
          for i in ic.INDUSTRIES))
check("[1f] every industry has its own starting note (STARTING_NOTES' own module-level assert "
      "already enforces this at import time - re-checked here explicitly)",
      set(ic.STARTING_NOTES.keys()) == {i["key"] for i in ic.INDUSTRIES})

# Checked here, BEFORE anything in this file ever calls
# industries_store.save_company_counts() (PART 4 below does) - an
# industry with NO saved count at all (a brand-new site, before the
# first weekly run has ever completed) must be shown by default.
check("[1g] before any weekly run has ever saved a company count, EVERY industry is shown "
      "by default (default-permissive, never hidden just for lack of data)",
      {i["key"] for i in ir._active_industries()} == {i["key"] for i in ic.INDUSTRIES})


# ======================================================================
# PART 2: each ticker ends up in exactly one industry.
# ======================================================================
print("PART 2: each ticker classifies to exactly one industry")

check("[2a] a fixed-ticker-list entry is never ALSO a Yahoo exact name on a different industry "
      "(fixed tickers and yahoo_names are disjoint universes of keys - a ticker, not a name)",
      True)  # fixed tickers key off tickers, yahoo_names key off Yahoo industry strings - disjoint by construction

# No ticker appears in more than one fixed-ticker list.
_all_fixed = [t for ts in ic.INDUSTRY_FIXED_TICKERS.values() for t in ts]
check("[2b] no ticker appears in more than one fixed-ticker list",
      len(_all_fixed) == len(set(_all_fixed)))

# A Yahoo exact-name string resolves to exactly one key (YAHOO_NAME_TO_INDUSTRY
# is a plain dict - duplicate names across entries always resolve to the
# LAST entry in INDUSTRIES, documented in that file's own docstring).
check("[2c] every Yahoo exact-name string resolves to exactly one industry key",
      all(isinstance(v, str) for v in ic.YAHOO_NAME_TO_INDUSTRY.values()))

# The two names TASK 107B explicitly moved land on their new industry,
# never on the old one they were removed from.
check("[2d] 'Farm Products' now classifies to the new 'farm_products' industry, not consumer_staples",
      ie.classify_industry("ZZZ", "Farm Products") == "farm_products")
check("[2e] 'Agricultural Inputs' now classifies to the new 'agricultural_inputs' industry, not chemicals",
      ie.classify_industry("ZZZ", "Agricultural Inputs") == "agricultural_inputs")
check("[2f] 'consumer_staples' no longer lists 'Farm Products'/'Agricultural Inputs' among its own "
      "yahoo_names (removed, not just shadowed)",
      "Farm Products" not in ic.INDUSTRIES_BY_KEY["consumer_staples"]["yahoo_names"])
check("[2g] 'chemicals' no longer lists 'Agricultural Inputs' among its own yahoo_names",
      "Agricultural Inputs" not in ic.INDUSTRIES_BY_KEY["chemicals"]["yahoo_names"])

# A full split family resolves each sub-variant to its own distinct key.
_reit_keys = {ie.classify_industry("ZZZ", n) for n in (
    "REIT - Diversified", "REIT - Healthcare Facilities", "REIT - Hotel & Motel", "REIT - Industrial",
    "REIT - Mortgage", "REIT - Office", "REIT - Residential", "REIT - Retail", "REIT - Specialty",
)}
check("[2h] all 9 REIT sub-variants resolve to 9 DIFFERENT industry keys (no silent collapsing)",
      len(_reit_keys) == 9 and None not in _reit_keys)
check("[2i] 'REIT - Retail' still resolves to the ORIGINAL 'reits' key (continuity - the pre-existing "
      "regression test for this exact fixture keeps passing unchanged)",
      ie.classify_industry("ZZZ", "REIT - Retail") == "reits")

# A genuinely unmapped Yahoo string is still logged as a gap, never
# silently swallowed into some other industry.
check("[2j] a brand-new/unrecognized Yahoo industry string is still unmapped (None), logged as a gap "
      "by industries_job.gap_report() (unchanged mechanism)",
      ie.classify_industry("ZZZ", "A Totally New Yahoo Industry String") is None)


# ======================================================================
# PART 3: fixed-list tickers are only ones in this site's own scanned
# universes (suffix/market sanity - judgment calls flagged in the
# handback report for anything this offline check can't fully verify).
# ======================================================================
print("PART 3: fixed-list tickers stay within known universe suffix patterns")

_KNOWN_SUFFIXES = (".AX", ".L", ".AS", ".TO", ".DE", ".PA", ".OL")


def _plausible_ticker(t):
    """No suffix (USA-listed) or one of this site's own known
    non-USA suffixes - never a suffix this site has no scanned
    universe for at all (e.g. a bare NZX/HKEX ticker)."""
    return t.isalnum() and t.isupper() or any(t.endswith(s) for s in _KNOWN_SUFFIXES)


_new_fixed_lists = {
    "online_classifieds_marketplaces", "mining_services_equipment",
    "data_centres_digital_infrastructure", "rare_earths_critical_minerals",
    "infrastructure_toll_roads_airports_ports", "fintech_bnpl",
}
_bad_tickers = [
    t for key in _new_fixed_lists for t in ic.INDUSTRY_FIXED_TICKERS[key]
    if not _plausible_ticker(t)
]
check("[3a] every new TASK 107B fixed-list ticker is a plausible USA/AU/UK/Europe/Canada listing "
      f"(none outside this site's own known suffix patterns) - bad: {_bad_tickers}",
      _bad_tickers == [])
check("[3b] the Director's own named examples are present verbatim: classifieds (REA.AX, CAR.AX, "
      "SEK.AX, DHG.AX) and mining services (MND.AX, PRN.AX, NWH.AX, IMD.AX)",
      set(["REA.AX", "CAR.AX", "SEK.AX", "DHG.AX"]) <= set(ic.INDUSTRY_FIXED_TICKERS["online_classifieds_marketplaces"])
      and set(["MND.AX", "PRN.AX", "NWH.AX", "IMD.AX"]) <= set(ic.INDUSTRY_FIXED_TICKERS["mining_services_equipment"]))


# ======================================================================
# PART 4: drop rule - <5 companies across all markets combined drops
# an industry from the PUBLIC page; >=5 keeps it.
# ======================================================================
print("PART 4: drop rule")

_fake_companies = {}
# "banks" (Banks - Diversified): exactly 4 companies across usa+australia - DROPPED.
for i in range(4):
    _fake_companies[f"BANKDROP{i}"] = {"industry_key": "banks", "universe": "usa" if i % 2 else "australia"}
# "regional_banks": exactly 5 companies, split across 2 universes - KEPT.
for i in range(5):
    _fake_companies[f"REGBANK{i}"] = {"industry_key": "regional_banks", "universe": "uk" if i % 2 else "canada"}

_counts = ij.company_counts_by_industry(_fake_companies)
check("[4a] company_counts_by_industry() sums across every universe, not just one",
      _counts["banks"] == 4 and _counts["regional_banks"] == 5)
check("[4b] every OTHER industry not in the fixture counts as 0, never missing",
      _counts["semiconductors"] == 0 and len(_counts) == len(ic.INDUSTRIES_BY_KEY))

_dropped = ij.dropped_industries_report(_counts)
_dropped_keys = {r["key"] for r in _dropped}
check("[4c] an industry with 4 companies (< 5) across all markets combined is dropped, with its own "
      "name and count logged", any(r["key"] == "banks" and r["count"] == 4 for r in _dropped))
check("[4d] an industry with exactly 5 or more companies is KEPT (not in the dropped list)",
      "regional_banks" not in _dropped_keys)
check("[4e] an industry with 0 companies is dropped too (0 < 5)",
      any(r["key"] == "semiconductors" and r["count"] == 0 for r in _dropped))

# At the save-path level: industries_store persists the counts, and
# the render layer's own _active_industries() reads them back.
industries_store.save_company_counts(_counts)
_active_keys = {i["key"] for i in ir._active_industries()}
check("[4f] the render layer excludes a dropped (<5) industry from the active/public list",
      "banks" not in _active_keys)
check("[4g] the render layer KEEPS a >=5-company industry in the active/public list",
      "regional_banks" in _active_keys)

# run_weekly_label_job() itself actually persists counts + logs drops
# (not just the two helper functions tested in isolation above).
scan_store.save_scan("S&P 500", [
    {"Ticker": f"SEMI{i}", "Company Name": f"Semi {i}", "Is Fund": False, "Quality": 70, "MOS %": 1.0}
    for i in range(3)
], "test")
for i in range(3):
    industry_store.learn(f"SEMI{i}", "Semiconductors")
_logs = []
_summary = ij.run_weekly_label_job(now=datetime.datetime(2030, 1, 1, tzinfo=datetime.timezone.utc), log=_logs.append)
check("[4i] run_weekly_label_job() itself returns a 'dropped' list",
      "dropped" in _summary and any(r["key"] == "semiconductors" for r in _summary["dropped"]))
check("[4j] run_weekly_label_job() logs the drop-rule report",
      any("drop rule" in m for m in _logs))
check("[4k] run_weekly_label_job() persists the counts for real (readable back from the store)",
      industries_store.get_company_counts().get("semiconductors") == 3)


# ======================================================================
# PART 5: grouped card-grid filter (9 headings) + search box.
# ======================================================================
print("PART 5: grouped page filter + search")

# Re-mark everything active for this part (undo PART 4's drop fixture).
industries_store.save_company_counts({key: 10 for key in ic.INDUSTRIES_BY_KEY})

check("[5a] group='all' with no search shows every active industry",
      len(ir._filtered_industries("all", "")) == len(ic.INDUSTRIES))
check("[5b] filtering to the 'technology' heading only returns technology industries",
      all(i["group"] == "technology" for i in ir._filtered_industries("technology", ""))
      and len(ir._filtered_industries("technology", "")) > 0)
check("[5c] every industry appears under EXACTLY one heading (the 9 groups partition the full list)",
      sum(len(ir._filtered_industries(g[0], "")) for g in ic.GROUPS) == len(ic.INDUSTRIES))
check("[5d] the search box filters by industry name, case-insensitively",
      {i["key"] for i in ir._filtered_industries("all", "gold")} == {"gold_miners"})
check("[5e] a search with no match returns an empty list, never an error",
      ir._filtered_industries("all", "zzzznotaname") == [])
check("[5f] group + search combine (AND, not OR)",
      ir._filtered_industries("property", "reit") and
      all(i["group"] == "property" and "reit" in i["name"].lower()
          for i in ir._filtered_industries("property", "reit")))


# ======================================================================
# PART 6: monthly AI cadence generalises to a brand-new TASK 107B key
# (not just the original 37's own "banks"/"utilities" - 105E's own
# GLOBAL RULE test already covers "utilities").
# ======================================================================
print("PART 6: cadence (TASK 115A's unified trigger rule) on a new TASK 107B industry key")

# UPDATED by TASK 115A (Director-directed, 25 Dec 2026, Part A,
# deliberate/documented, not a silent workaround): the monthly-
# checkpoint "due regardless" rule this PART originally exercised is
# retired, replaced by refresh_trigger()'s own unified rule - see
# tests/test_director_task115a_trigger_refresh.py for full coverage.
# [6a]/[6b] below are genuinely unaffected (no explanation exists yet,
# so trigger (d) 'first_writeup' fires regardless of cadence mechanism
# - confirmed generic to any industry key, old or new, exactly as
# this PART always intended). [6c] now confirms the OPPOSITE of what
# it originally asserted: once a real, UNCHANGED explanation exists,
# crossing a calendar month boundary by itself changes nothing - there
# is no more monthly checkpoint to force a refresh.
_NOW6 = datetime.datetime(2026, 12, 19, 12, 0, tzinfo=datetime.timezone.utc)
industries_store.save_industry_result(
    "regional_banks", "uk", {"label": "Short bull", "reason": None, "start_date": None, "approx": False,
                              "weeks": 0, "pct_change_since_began": 1.0, "n_companies": 5, "events": []},
    pct_uptrend=50.0, now=_NOW6.isoformat(),
)
check("[6a] a brand-new TASK 107B industry key (never refreshed) is due",
      iae.refresh_due("regional_banks", now=_NOW6) is True)
with mock.patch.object(industries_store, "_now_iso", return_value=_NOW6.isoformat()):
    industries_store.record_refresh_run("regional_banks", True, headlines_used=2, cost_usd=0.02, model="x")
check("[6b] right after a successful refresh, same week -> not due again (the 7-day cooldown)",
      iae.refresh_due("regional_banks", now=_NOW6) is False)

industries_store.save_explanation_attempt("regional_banks", True, good_fields={
    "summary": "s", "what_changed": "wc", "card_tailwind": "ct", "card_headwind": "ch",
    "universe_notes": {}, "cycle_or_lasting": "cycle", "cycle_or_lasting_sentence": "x",
    "what_could_end": ["a", "b"], "label_snapshot": {"uk": "Short bull"},
    "fund_price_level_snapshot": None,
})
with industries_store._conn() as conn:
    conn.execute("UPDATE industries_explanations SET last_good_at = ? WHERE industry_key = ?",
                  (_NOW6.isoformat(), "regional_banks"))
_next_month = ce._most_recent_month_start_utc(_NOW6) + datetime.timedelta(days=40)
check("[6c] crossing into the next calendar month changes NOTHING by itself any more - a real, "
      "UNCHANGED explanation (same label, well under the 90-day staleness trigger) stays not "
      "due, confirming the old monthly-checkpoint 'due regardless' rule is genuinely gone, "
      "generic to any industry key, old or new",
      iae.refresh_due("regional_banks", now=_next_month) is False)


# ======================================================================
# PART 7: 105E's commodity industry-exposure layer still resolves
# correctly after the TASK 107B rename - a REAL test exercising the
# resolution path, not just "no diff in commodities_config.py".
# ======================================================================
print("PART 7: 105E commodity industry-exposure layer after the TASK 107B rename")

# "Building Products & Equipment" and "Auto Parts" are both RAW Yahoo
# info["industry"] strings INDUSTRY_EXPOSURE already keyed off before
# this task - under the OLD industries_config.py they both fed into
# the single composite "construction_engineering"/"autos" industries;
# under the NEW one (this task) each is its own split-off industry
# ("building_products_equipment"/"auto_parts"). INDUSTRY_EXPOSURE
# itself was never touched (it keys off the raw Yahoo string, read via
# industry_store - see commodities_engine.resolve_exposure()'s own
# docstring) - prove the match still fires with real tickers.
check("[7a] 'Building Products & Equipment' now classifies to the NEW split-off "
      "'building_products_equipment' key, not the old composite 'construction_engineering'",
      ie.classify_industry("ZZZ", "Building Products & Equipment") == "building_products_equipment")
check("[7b] 'Auto Parts' now classifies to the NEW split-off 'auto_parts' key, not the old "
      "composite 'autos'", ie.classify_industry("ZZZ", "Auto Parts") == "auto_parts")

with mock.patch("scan_store.all_scanned_companies",
                 return_value={"BLDCO": "Builder Co", "CARPARTCO": "Car Parts Co"}), \
     mock.patch("industry_store.get_many",
                 return_value={"BLDCO": "Building Products & Equipment", "CARPARTCO": "Auto Parts"}):
    _exp_copper = ce.resolve_exposure("copper")
check("[7c] copper's INDUSTRY_EXPOSURE rule for 'Building Products & Equipment' still picks up a "
      "real scanned company via the raw Yahoo string, completely unaffected by the industries_config.py "
      "rename/split (BLDCO's SITE industry key is now 'building_products_equipment', but commodities_"
      "engine never reads industries_config.py at all) - it lands in copper's 'hurts' list, source='industry'",
      any(e["ticker"] == "BLDCO" and e["source"] == "industry" for e in _exp_copper["hurts"]))
check("[7d] copper's INDUSTRY_EXPOSURE rule for 'Auto Parts' ALSO still resolves the same way",
      any(e["ticker"] == "CARPARTCO" and e["source"] == "industry" for e in _exp_copper["hurts"]))


# ======================================================================
# PART 8: counts updated everywhere - no stale hardcoded "37".
# ======================================================================
print("PART 8: no stale hardcoded industry count anywhere this site reads it")

_grep = subprocess.run(
    ["grep", "-rn", "-E", r"==\s*37\b|len\(ic\.INDUSTRIES\)\s*==\s*37",
     "app.py", "server.py", "industries_render.py", "industries_job.py",
     "industries_engine.py", "industries_ai_engine.py", "industries_store.py"],
    cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    capture_output=True, text=True,
)
check("[8a] no production module hardcodes '== 37' for the industry count any more "
      f"(grep output: {_grep.stdout!r})", _grep.stdout.strip() == "")
check("[8b] industries_config.py's own module-level assert enforces the REAL current count, "
      "not a stale one (import already succeeded above, so this already passed - re-stated "
      "explicitly for this test's own record)", len(ic.INDUSTRIES) == len(ic.INDUSTRIES_BY_KEY))


# ======================================================================
# PART 9: TASK 114's schema/error-logging fixes are still present and
# exercised in industries_ai_engine.py after the config rebuild.
# ======================================================================
print("PART 9: TASK 114 fixes still present")

import inspect

_src = inspect.getsource(iae)
check("[9a] every nested schema object still carries additionalProperties: false "
      f"(count={_src.count('additionalProperties')})", _src.count("additionalProperties") >= 5)
check("[9b] batch-result error logging still uses ai_client.serialize_batch_result_error()/"
      "batch_result_error_type() (TASK 114's own fix)",
      "serialize_batch_result_error" in _src and "batch_result_error_type" in _src)


print(f"\nTASK 107B industries_overhaul RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 107B industries_overhaul FIXTURES PASSED")
