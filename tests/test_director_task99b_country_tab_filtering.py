"""
TASK 99b item 3 (Director-directed, owner-approved, 11 Dec 2026) -
extends TASK 99b's "what changed" boxes to the country/market tabs too:
Australia, USA, Foreign US-listed, and every per-market tab (UK, Europe,
Canada, ...) each get their OWN box showing the Top 200 new/dropped/
awaiting/not-rated diff (_changes_strip_data()) FILTERED down to that
tab's own company set, using the EXACT same selection rule that tab's
own render/export function already applies - never a second,
independently-derived rule. Mixed/Full 200/Near the cut-off/Risk vs
reward keep showing the full, unfiltered Top 200 box (they're simply
never given a dedicated entry in _changes_box_plan(), so the tab-
following script's own default/fallback - top200 - covers them for
free). Quality on sale/Rising Stars keep their own TASK 99 boxes,
untouched by this item.

Covers:
  PART 1: the 4 membership predicates (_au_country_tab_member()/
          _usa_country_tab_member()/_foreign_us_country_tab_member()/
          _market_country_tab_member()) - each matches the EXACT rule
          its real tab (_render_top20_tab()/_render_top20_australia_
          tab()/_new_market_tab_plan()) applies; a ticker with no row
          at all is never a fabricated member of anything.
  PART 2: _country_tab_row_lookup() - merges today's enriched rows with
          yesterday's previous_pool() rows, enriched winning on the
          (nonexistent, by construction) overlap - so a DROPPED
          ticker's own currency is still resolvable from its last-
          known pool row.
  PART 3: _filter_changes_for_member() - filters all 4 "what changed"
          lists (new/dropped/awaiting_chips/not_rated_chips) down to
          just the tickers a given member_fn accepts.
  PART 4: _changes_box_plan() - one entry per shown country/market tab,
          the real label text (EN+ES) for each, and a market entry per
          _new_market_tab_plan() group actually present (never hand-
          listed).
  PART 5 (the task's own test ask): end to end through _render_changes_
          boxes() - each country/market box's own rendered new/dropped/
          awaiting/not-rated lists contain ONLY the tickers its tab's
          own rule accepts - an Australia ticker never leaks into the
          USA box, a UK ticker never leaks into Foreign US-listed, etc.

Run: python3 tests/test_director_task99b_country_tab_filtering.py
"""
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task99b_country_test_")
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


import top100_render as tr
import top100_store as ts

if os.path.exists(ts.DB_PATH):
    os.remove(ts.DB_PATH)


# ======================================================================
# PART 1 - the 4 membership predicates
# ======================================================================
check("[1a] AUD row -> Australia tab member",
      tr._au_country_tab_member("ABC.AX", {"currency": "AUD"}) is True)
check("[1b] USD row -> NOT an Australia tab member",
      tr._au_country_tab_member("ABC", {"currency": "USD"}) is False)
check("[1c] no row at all -> never a fabricated Australia membership",
      tr._au_country_tab_member("ABC.AX", None) is False)

check("[2a] USD row, not in foreign_tickers -> USA tab member",
      tr._usa_country_tab_member("USCO", {"currency": "USD"}, {"OTHER"}) is True)
check("[2b] USD row, IN foreign_tickers -> NOT a USA tab member (it's "
      "Foreign US-listed's own territory instead)",
      tr._usa_country_tab_member("USCO", {"currency": "USD"}, {"USCO"}) is False)
check("[2c] AUD row -> never a USA tab member regardless of foreign_tickers",
      tr._usa_country_tab_member("ABC", {"currency": "AUD"}, set()) is False)
check("[2d] no row -> never fabricated",
      tr._usa_country_tab_member("USCO", None, set()) is False)

check("[3a] USD row, IN foreign_tickers -> Foreign US-listed member",
      tr._foreign_us_country_tab_member("USCO2", {"currency": "USD"}, {"USCO2"}) is True)
check("[3b] USD row, NOT in foreign_tickers -> not a Foreign US-listed member",
      tr._foreign_us_country_tab_member("USCO", {"currency": "USD"}, {"USCO2"}) is False)
check("[3c] no row -> never fabricated",
      tr._foreign_us_country_tab_member("USCO2", None, {"USCO2"}) is False)

check("[4a] .L ticker -> 'United Kingdom' market tab member",
      tr._market_country_tab_member("UKCO.L", "United Kingdom") is True)
check("[4b] .L ticker is NOT a member of a different market tab",
      tr._market_country_tab_member("UKCO.L", "Canada") is False)
check("[4c] a continental-European ticker (.DE) collapses into the "
      "'Europe' group key, same as _new_market_tab_plan() itself",
      tr._market_country_tab_member("GERCO.DE", "Europe") is True)
check("[4d] market membership needs no row at all - works for a ticker "
      "that's no longer in any current pool row",
      tr._market_country_tab_member("UKCO.L", "United Kingdom") is True)


# ======================================================================
# PART 2 - _country_tab_row_lookup()
# ======================================================================
ts.save_pool(
    [{"ticker": "OLDCO", "company_name": "Old Co", "universe": "Test", "value_score": 70,
      "mos_pct": 5, "price": 2, "intrinsic_value": 2.1, "currency": "AUD",
      "psychology": "neutral", "sector": "Energy", "dividend_yield_pct": 0}],
    "2026-12-09",
)
ts.save_pool(
    [{"ticker": "NEWCO", "company_name": "New Co", "universe": "Test", "value_score": 80,
      "mos_pct": 10, "price": 1, "intrinsic_value": 1.1, "currency": "USD",
      "psychology": "neutral", "sector": "Tech", "dividend_yield_pct": 0}],
    "2026-12-10",
)
_enriched_p2 = [{"ticker": "NEWCO", "value_score": 80, "currency": "USD"}]
_lookup = tr._country_tab_row_lookup(_enriched_p2)
check("[5a] today's enriched ticker (NEWCO) is in the lookup, from `enriched` itself",
      _lookup.get("NEWCO", {}).get("currency") == "USD")
check("[5b] yesterday's previous_pool() ticker (OLDCO, gone from enriched - a "
      "'dropped' candidate) is STILL resolvable, from previous_pool()",
      _lookup.get("OLDCO", {}).get("currency") == "AUD")

_enriched_p2b = [{"ticker": "OLDCO", "value_score": 99, "currency": "GBP"}]
_lookup2 = tr._country_tab_row_lookup(_enriched_p2b)
check("[5c] on an (impossible in practice, but checked anyway) overlap, "
      "`enriched`'s own row wins over previous_pool()'s",
      _lookup2.get("OLDCO", {}).get("currency") == "GBP")


# ======================================================================
# PART 3 - _filter_changes_for_member()
# ======================================================================
_new = [{"ticker": "A"}, {"ticker": "B"}, {"ticker": "C"}]
_dropped = [{"ticker": "D"}, {"ticker": "E"}]
_awaiting = [("F", "cap-f"), ("G", "cap-g")]
_not_rated = [("H", "cap-h")]
_rows = {"A": {"currency": "USD"}, "B": {"currency": "AUD"}, "C": {"currency": "USD"},
         "D": {"currency": "USD"}, "E": {"currency": "AUD"},
         "F": {"currency": "USD"}, "G": {"currency": "AUD"}, "H": {"currency": "USD"}}


def _usd_member(ticker, row):
    return bool(row) and row.get("currency") == "USD"


f_new, f_dropped, f_awaiting, f_not_rated = tr._filter_changes_for_member(
    _new, _dropped, _awaiting, _not_rated, _rows, _usd_member)
check("[6a] new filtered to USD-only tickers (A, C)",
      {d["ticker"] for d in f_new} == {"A", "C"})
check("[6b] dropped filtered to USD-only tickers (D)",
      {d["ticker"] for d in f_dropped} == {"D"})
check("[6c] awaiting filtered to USD-only tickers (F)",
      {t for t, _c in f_awaiting} == {"F"})
check("[6d] not_rated filtered to USD-only tickers (H)",
      {t for t, _c in f_not_rated} == {"H"})

f_new2, f_dropped2, f_awaiting2, f_not_rated2 = tr._filter_changes_for_member(
    _new, _dropped, _awaiting, _not_rated, {}, _usd_member)
check("[6e] a ticker with no row at all (empty lookup) is excluded "
      "everywhere, never a fabricated membership",
      f_new2 == [] and f_dropped2 == [] and f_awaiting2 == [] and f_not_rated2 == [])


# ======================================================================
# PART 4 - _changes_box_plan()
# ======================================================================
_plan = tr._changes_box_plan(
    show_qos=False, show_rising_stars=False, show_au=True, show_usa=True,
    show_foreign_us=True, foreign_tickers={"USCO2"}, market_plan=[("United Kingdom", [])],
)
_keys = [p["key"] for p in _plan]
check("[7a] one entry each for au/usa/foreign_us, plus one per market_plan "
      "group (never hand-listed)",
      _keys == ["au", "usa", "foreign_us", "market_united_kingdom"])

_au_p = next(p for p in _plan if p["key"] == "au")
check("[7b] au entry's labels match tr._t('tab_au', ...) for both languages",
      _au_p["labels"] == [tr._t("tab_au", "en"), tr._t("tab_au", "es")])
check("[7c] au entry's member_fn IS _au_country_tab_member itself",
      _au_p["member_fn"] is tr._au_country_tab_member)

_usa_p = next(p for p in _plan if p["key"] == "usa")
check("[7d] usa entry's labels match tr._t('tab_us', ...)",
      _usa_p["labels"] == [tr._t("tab_us", "en"), tr._t("tab_us", "es")])
check("[7e] usa entry's member_fn correctly excludes a foreign_tickers "
      "member (closed over foreign_tickers={'USCO2'})",
      _usa_p["member_fn"]("USCO2", {"currency": "USD"}) is False
      and _usa_p["member_fn"]("USCO", {"currency": "USD"}) is True)

_fus_p = next(p for p in _plan if p["key"] == "foreign_us")
check("[7f] foreign_us entry's labels match tr._t('tab_us_foreign', ...)",
      _fus_p["labels"] == [tr._t("tab_us_foreign", "en"), tr._t("tab_us_foreign", "es")])
check("[7g] foreign_us entry's member_fn correctly ACCEPTS the foreign_tickers member",
      _fus_p["member_fn"]("USCO2", {"currency": "USD"}) is True)

_mkt_p = next(p for p in _plan if p["key"] == "market_united_kingdom")
check("[7h] market entry's labels == _market_tab_label('United Kingdom', ...) "
      "for both languages - the exact call _tab_specs itself makes",
      _mkt_p["labels"] == [tr._market_tab_label("United Kingdom", "en"),
                            tr._market_tab_label("United Kingdom", "es")])
check("[7i] market entry's member_fn correctly scopes to ITS OWN group_key only",
      _mkt_p["member_fn"]("UKCO.L", None) is True
      and _mkt_p["member_fn"]("CANCO.TO", None) is False)

_plan_gated_off = tr._changes_box_plan(
    show_qos=False, show_rising_stars=False, show_au=False, show_usa=False,
    show_foreign_us=False, foreign_tickers=None, market_plan=[],
)
check("[7j] every gate off, no market tabs -> an empty plan",
      _plan_gated_off == [])

# Two market tabs in the same call - a classic Python closure-in-loop
# bug would make BOTH entries' member_fn resolve to the LAST group_key
# iterated; confirm each keeps its own.
_plan_two_markets = tr._changes_box_plan(
    show_qos=False, show_rising_stars=False, show_au=False, show_usa=False,
    show_foreign_us=False, foreign_tickers=None,
    market_plan=[("United Kingdom", []), ("Canada", [])],
)
_uk_entry = next(p for p in _plan_two_markets if p["key"] == "market_united_kingdom")
_ca_entry = next(p for p in _plan_two_markets if p["key"] == "market_canada")
check("[7k] two market tabs in the same plan each keep their OWN group_key "
      "(no late-binding closure bug)",
      _uk_entry["member_fn"]("UKCO.L", None) is True
      and _uk_entry["member_fn"]("CANCO.TO", None) is False
      and _ca_entry["member_fn"]("CANCO.TO", None) is True
      and _ca_entry["member_fn"]("UKCO.L", None) is False)


# ======================================================================
# PART 5 (the task's own test ask) - end to end through _render_changes_
# boxes(): each country/market box's own rendered lists contain ONLY
# the tickers its tab's own rule accepts.
# ======================================================================
_NEW = [
    {"ticker": "AUCO.AX", "value_score": 80, "cutoff": 70},
    {"ticker": "USCO", "value_score": 75, "cutoff": 70},
    {"ticker": "UKCO.L", "value_score": 72, "cutoff": 70},
    {"ticker": "USCO2", "value_score": 71, "cutoff": 70},
]
_DROPPED = [
    {"ticker": "AUCO2.AX", "reason_kind": "below_cutoff", "value_score": 60, "cutoff": 70},
]
_AWAITING = [("USCO3", "caption-usco3")]
_NOT_RATED = [("UKCO2.L", "caption-ukco2")]
_ROW_LOOKUP = {
    "AUCO.AX": {"currency": "AUD"}, "USCO": {"currency": "USD"},
    "UKCO.L": {"currency": "GBP"}, "USCO2": {"currency": "USD"},
    "AUCO2.AX": {"currency": "AUD"}, "USCO3": {"currency": "USD"},
    "UKCO2.L": {"currency": "GBP"},
}
_FOREIGN_TICKERS = {"USCO2"}
_MARKET_PLAN = [("United Kingdom", [])]

_current_key = [None]


def _container_side_effect(key=None, **_k):
    cm = mock.MagicMock()

    def _enter(*_a, **_kw):
        _current_key[0] = key
        return mock.MagicMock()

    cm.__enter__ = _enter
    cm.__exit__ = mock.MagicMock(return_value=False)
    return cm


_captured = {}


def _capture_rows(new, dropped, awaiting_chips, not_rated_chips, _lang):
    _captured[_current_key[0]] = (new, dropped, awaiting_chips, not_rated_chips)


with mock.patch.object(tr, "st") as _fake_st:
    _fake_st.container.side_effect = _container_side_effect
    with mock.patch.object(tr, "_changes_strip_data", return_value=(_NEW, _DROPPED, _AWAITING, _NOT_RATED)):
        with mock.patch.object(tr, "_country_tab_row_lookup", return_value=_ROW_LOOKUP):
            with mock.patch.object(tr, "_changes_rule_changed", return_value=False):
                with mock.patch.object(tr, "_render_changes_rows_box", side_effect=_capture_rows):
                    tr._render_changes_boxes(
                        enriched=[], lang="en", show_qos=False, show_rising_stars=False,
                        show_au=True, show_usa=True, show_foreign_us=True,
                        foreign_tickers=_FOREIGN_TICKERS, market_plan=_MARKET_PLAN,
                    )

check("[8a] every expected box key was rendered",
      set(_captured.keys()) == {"sdd_chg_top200", "sdd_chg_au", "sdd_chg_usa", "sdd_chg_foreign_us", "sdd_chg_market_united_kingdom"})

_au_new, _au_dropped, _au_awaiting, _au_not_rated = _captured["sdd_chg_au"]
check("[8b] Australia box: new contains ONLY AUCO.AX",
      {d["ticker"] for d in _au_new} == {"AUCO.AX"})
check("[8c] Australia box: dropped contains ONLY AUCO2.AX",
      {d["ticker"] for d in _au_dropped} == {"AUCO2.AX"})
check("[8d] Australia box: no USA/UK ticker leaked into awaiting/not_rated",
      _au_awaiting == [] and _au_not_rated == [])

_usa_new, _usa_dropped, _usa_awaiting, _usa_not_rated = _captured["sdd_chg_usa"]
check("[8e] USA box: new contains ONLY USCO - USCO2 (foreign-home) excluded, "
      "AUCO.AX/UKCO.L excluded",
      {d["ticker"] for d in _usa_new} == {"USCO"})
check("[8f] USA box: awaiting contains ONLY USCO3",
      {t for t, _c in _usa_awaiting} == {"USCO3"})
check("[8g] USA box: dropped/not_rated are empty (no Australian/UK ticker ever "
      "leaked in)", _usa_dropped == [] and _usa_not_rated == [])

_fus_new, _fus_dropped, _fus_awaiting, _fus_not_rated = _captured["sdd_chg_foreign_us"]
check("[8h] Foreign US-listed box: new contains ONLY USCO2 - the plain USA "
      "ticker (USCO) never leaks in here",
      {d["ticker"] for d in _fus_new} == {"USCO2"})
check("[8i] Foreign US-listed box: dropped/awaiting/not_rated all empty",
      _fus_dropped == [] and _fus_awaiting == [] and _fus_not_rated == [])

_uk_new, _uk_dropped, _uk_awaiting, _uk_not_rated = _captured["sdd_chg_market_united_kingdom"]
check("[8j] UK market box: new contains ONLY UKCO.L",
      {d["ticker"] for d in _uk_new} == {"UKCO.L"})
check("[8k] UK market box: not_rated contains ONLY UKCO2.L",
      {t for t, _c in _uk_not_rated} == {"UKCO2.L"})
check("[8l] UK market box: dropped/awaiting empty (no AU/USA ticker leaked in)",
      _uk_dropped == [] and _uk_awaiting == [])

_top_new, _top_dropped, _top_awaiting, _top_not_rated = _captured["sdd_chg_top200"]
check("[8m] the Top 200 box itself still shows the FULL, UNFILTERED diff - "
      "every one of the 4 new tickers, both dropped/awaiting/not-rated",
      {d["ticker"] for d in _top_new} == {"AUCO.AX", "USCO", "UKCO.L", "USCO2"}
      and {d["ticker"] for d in _top_dropped} == {"AUCO2.AX"}
      and {t for t, _c in _top_awaiting} == {"USCO3"}
      and {t for t, _c in _top_not_rated} == {"UKCO2.L"})


print(f"\nTASK 99b (COUNTRY TAB FILTERING) RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 99b (COUNTRY TAB FILTERING) FIXTURES PASSED")
