"""
TASK 105E (Director-directed, 24 Dec 2026) - commodities overhaul.

SECOND round (this file's own PART 1/2 rewritten): the Director's own
review REVERSED the first round's drop rule - "no commodity is
discarded" - and replaced the old static helps/hurts EXPOSURE dict
with a two-layer system (see commodities_config.py's own module-level
comment above NAMED_EXPOSURE for the full rule):
  1. All 22 of the Director's own candidates are now configured (34
     commodities total: 12 original minus met_coal, plus all 22).
  2. "Every commodity is linked to every company in our scanned
     universes that it materially affects" via NAMED_EXPOSURE (hand-
     researched companies, each with a level) + INDUSTRY_EXPOSURE (a
     commodity -> Yahoo industry name mapping, auto-matched against
     every scanned company's industry_store entry at render time via
     commodities_engine.resolve_exposure()).
  3. GLOBAL RULE (unchanged from round 1): Commodities' and
     Industries' scheduled AI write-up now runs monthly (1st of the
     month, 00:00 UTC), not weekly/daily - the existing early-refresh
     trigger (big price/label move) and its own weekly retry/cooldown
     mechanics are UNCHANGED.
  4. Uranium's proxy switched from URA to Sprott Physical Uranium
     Trust (SRUUF primary, U-UN.TO CAD-denominated fallback, FX-
     converted per date) - unchanged from round 1.
  5. driver_engine.py's ageing rules (90-day drop, 3-refreshes-to-
     long-term, 180-day reconfirm) need NO code change - confirmed and
     tested here - unchanged from round 1.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task105e_commodities_overhaul.py
"""
import datetime
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task105e_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import commodities_config as cc
import commodities_engine as ce
import commodities_store as store
import currency_risk_engine
import driver_engine
import industries_ai_engine as iae
import industries_config as ic
import industries_store
import scanner_engine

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
# PART 1: no commodity discarded - all 22 candidates configured, every
# one linked to at least one company via resolve_exposure().
# ======================================================================
print("PART 1: no commodity discarded, every one has >=1 linked company")

_ALL_22 = {
    "platinum": ("PL=F", "precious"), "palladium": ("PA=F", "precious"),
    "steel_hrc": ("HRC=F", "industrial_metals"), "wti_oil": ("CL=F", "energy"),
    "gasoline": ("RB=F", "energy"), "heating_oil": ("HO=F", "energy"),
    "corn": ("ZC=F", "grains"), "soybeans": ("ZS=F", "grains"),
    "soybean_oil": ("ZL=F", "grains"), "soybean_meal": ("ZM=F", "grains"),
    "oats": ("ZO=F", "grains"), "rice": ("ZR=F", "grains"),
    "sugar": ("SB=F", "softs"), "cotton": ("CT=F", "softs"),
    "orange_juice": ("OJ=F", "softs"), "cocoa": ("CC=F", "softs"), "lumber": ("LBR=F", "softs"),
    "live_cattle": ("LE=F", "livestock_dairy"), "feeder_cattle": ("GF=F", "livestock_dairy"),
    "lean_hogs": ("HE=F", "livestock_dairy"), "milk_class_iii": ("DC=F", "livestock_dairy"),
    "rare_earths": (None, "battery_nuclear"),
}

for key, (ticker, group) in _ALL_22.items():
    c = cc.COMMODITIES_BY_KEY.get(key)
    check(f"[1a-{key}] present with the expected ticker/group - NOT discarded",
          c is not None and c["group"] == group
          and (c.get("yahoo_ticker") == ticker if ticker else c.get("yahoo_ticker") is None))
    check(f"[1c-{key}] has a STARTING_NOTES entry", key in cc.STARTING_NOTES
          and cc.STARTING_NOTES[key].get("tailwind") and cc.STARTING_NOTES[key].get("headwind"))

check("[1e] rare_earths is a proxy (REMX), no direct Yahoo futures contract",
      cc.COMMODITIES_BY_KEY["rare_earths"]["yahoo_ticker"] is None
      and cc.COMMODITIES_BY_KEY["rare_earths"]["proxy_ticker"] == "REMX")

check("[1f] no duplicate keys", len(cc.COMMODITIES) == len(set(c["key"] for c in cc.COMMODITIES)))
_tickers = [c.get("yahoo_ticker") or c.get("proxy_ticker") for c in cc.COMMODITIES]
check("[1g] no reused ticker across two different commodities", len(_tickers) == len(set(_tickers)))

# TASK 116 (Director-directed, 26 Dec 2026, item 8) added two more
# commodities (dry_bulk_freight/tanker_freight, BDRY/BWET) on top of
# TASK 105E's own 34 - this count is a dynamic "34 + however many later
# tasks have added since" rather than a frozen literal, so a later
# task's own commodity addition doesn't have to keep re-discovering and
# re-fixing this same assertion (the "same dynamic-base-lookup
# discipline" this engagement's own fix history already established).
_POST_105E_COMMODITY_COUNT = 34
_KNOWN_LATER_ADDITIONS = {"dry_bulk_freight", "tanker_freight"}  # TASK 116
check(f"[1h] total commodity count is {_POST_105E_COMMODITY_COUNT} (12 original minus met_coal, plus all 22 "
      f"candidates) plus {len(_KNOWN_LATER_ADDITIONS)} known later addition(s) ({sorted(_KNOWN_LATER_ADDITIONS)})",
      len(cc.COMMODITIES) == _POST_105E_COMMODITY_COUNT + len(_KNOWN_LATER_ADDITIONS)
      and _KNOWN_LATER_ADDITIONS <= set(cc.COMMODITIES_BY_KEY.keys()))

# The Director's own hard rule this round: every commodity has >=1
# linked company (helps or hurts combined) via resolve_exposure() -
# a zero is a real gap now, never a valid drop trigger.
_zero_exposure = []
for c in cc.COMMODITIES:
    exp = ce.resolve_exposure(c["key"])
    if not (exp["helps"] or exp["hurts"]):
        _zero_exposure.append(c["key"])
check(f"[1i] every one of the 34 commodities has >=1 linked company via resolve_exposure() "
      f"(zero found for: {_zero_exposure})", not _zero_exposure)

# Every level used anywhere is valid, with a non-empty reason.
_bad_levels = []
for c in cc.COMMODITIES:
    exp = ce.resolve_exposure(c["key"])
    for side in ("helps", "hurts"):
        for e in exp[side]:
            if e["level"] not in ("high", "medium", "low") or not e.get("reason"):
                _bad_levels.append((c["key"], side, e["ticker"]))
check(f"[1j] every resolved exposure entry has a valid level and a non-empty reason "
      f"(bad: {_bad_levels})", not _bad_levels)

# Spot-check a representative sample of named-layer tickers against
# this site's own actual universe lists (same spot-check discipline
# the earlier, now-superseded drop-rule round used).
_universe_spot_check = {
    "NUE": "steel_hrc", "STLD": "steel_hrc",  # S&P 500 steel producers
    "F": "platinum", "GM": "platinum",  # Dow 30 / S&P 500 automakers
    "DPZ": "milk_class_iii", "PZZA": "milk_class_iii",  # S&P 500 / Nasdaq pizza chains
    "SAP.TO": "milk_class_iii",  # TSX-listed (TSX 60/Composite is a covered universe)
    "GIL": "cotton", "HBI": "cotton",  # NYSE/TSX-dual and NYSE apparel manufacturers
}
check("[1k] spot-checked named-layer tickers resolve into their commodity's own exposure",
      all(any(e["ticker"] == t for e in ce.resolve_exposure(k)["helps"] + ce.resolve_exposure(k)["hurts"])
          for t, k in _universe_spot_check.items()))


# ======================================================================
# PART 2: GROUPS restructuring.
# ======================================================================
print("PART 2: GROUPS restructuring")

_EXPECTED_GROUP_KEYS = {"precious", "industrial_metals", "energy", "battery_nuclear",
                         "grains", "softs", "livestock_dairy"}
# TASK 116 (Director-directed, 26 Dec 2026, item 8) added one more
# group ("freight", for the two new BDRY/BWET freight-rate cards) on
# top of TASK 105E's own 7 - same "known later addition" discipline as
# [1h] above, not a frozen literal.
_KNOWN_LATER_GROUP_ADDITIONS = {"freight"}  # TASK 116
check("[2a] exactly the Director's 7 final group headings plus any known later addition, "
      "no leftover 'agriculture'",
      {k for k, _ in cc.GROUPS} == _EXPECTED_GROUP_KEYS | _KNOWN_LATER_GROUP_ADDITIONS)
check("[2b] 'precious' label renamed to 'Precious metals'",
      cc.GROUP_LABELS["precious"] == "Precious metals")
check("[2c] wheat moved from the old 'agriculture' group to 'grains'",
      cc.COMMODITIES_BY_KEY["wheat"]["group"] == "grains")
check("[2d] coffee moved from the old 'agriculture' group to 'softs'",
      cc.COMMODITIES_BY_KEY["coffee"]["group"] == "softs")
check("[2e] wheat's own ticker/unit/search_words are untouched by the regroup",
      cc.COMMODITIES_BY_KEY["wheat"]["yahoo_ticker"] == "ZW=F"
      and cc.COMMODITIES_BY_KEY["wheat"]["unit"] == "US cents per bushel")
check("[2f] every commodity's group field is one of the valid GROUPS keys",
      all(c["group"] in (_EXPECTED_GROUP_KEYS | _KNOWN_LATER_GROUP_ADDITIONS) for c in cc.COMMODITIES))


# ======================================================================
# PART 3: uranium's SRUUF primary / U-UN.TO CAD fallback.
# ======================================================================
print("PART 3: uranium price source change")

check("[3a] uranium config: SRUUF primary, U-UN.TO CAD fallback, Sprott label",
      cc.COMMODITIES_BY_KEY["uranium"]["yahoo_ticker"] is None
      and cc.COMMODITIES_BY_KEY["uranium"]["proxy_ticker"] == "SRUUF"
      and cc.COMMODITIES_BY_KEY["uranium"]["fallback_ticker"] == "U-UN.TO"
      and cc.COMMODITIES_BY_KEY["uranium"]["fallback_currency"] == "CAD"
      and cc.COMMODITIES_BY_KEY["uranium"]["proxy_name"] == "Sprott Physical Uranium Trust")
check("[3b] uranium's NAMED_EXPOSURE companies/reasons are unchanged (PDN.AX/CCJ, empty hurts) - "
      "only the new 'level' field was added, per this round's own rework",
      cc.NAMED_EXPOSURE["uranium"] == {
          "helps": [
              {"ticker": "PDN.AX", "name": "Paladin Energy", "level": "high",
               "reason": "A uranium producer restarting Namibian production."},
              {"ticker": "CCJ", "name": "Cameco", "level": "high",
               "reason": "One of the world's largest listed uranium producers."},
          ],
          "hurts": [],
      })
check("[3c] uranium's STARTING_NOTES is byte-for-byte unchanged",
      cc.STARTING_NOTES["uranium"] == {
          "tailwind": "Reactor restarts and life extensions lift demand.",
          "headwind": "Utilities can delay contracts when prices spike.",
      })


class _FakeHistDF:
    def __init__(self, dates, closes):
        self.index = [datetime.datetime.fromisoformat(d) for d in dates]
        self._closes = closes
        self.empty = len(dates) == 0
        self.columns = ["Close"] if dates else []

    def __getitem__(self, col):
        return _FakeCol(self._closes)


class _FakeCol:
    def __init__(self, vals):
        self._vals = vals

    def tolist(self):
        return self._vals

    @property
    def iloc(self):
        return self._vals


def _make_ticker_by_symbol(responses):
    """responses: {symbol: (weekly_dates, weekly_closes, daily_dates, daily_closes) or None for empty}."""
    class _T:
        def __init__(self, symbol):
            self.symbol = symbol

        def history(self, period, interval, auto_adjust=False):
            resp = responses.get(self.symbol)
            if resp is None:
                return _FakeHistDF([], [])
            weekly_dates, weekly_closes, daily_dates, daily_closes = resp
            if interval == "1wk":
                return _FakeHistDF(weekly_dates, weekly_closes)
            return _FakeHistDF(daily_dates, daily_closes)

    return _T


_ur_weekly_dates = [f"2026-{m:02d}-15" for m in range(1, 13)]
_ur_weekly_closes = [float(20 + i) for i in range(len(_ur_weekly_dates))]

with mock.patch("yfinance.Ticker", _make_ticker_by_symbol({
        "SRUUF": (_ur_weekly_dates, _ur_weekly_closes, ["2026-12-23"], [25.0]),
    })):
    ok, err = ce.fetch_commodity_prices("uranium")
check("[3d] SRUUF succeeding is used directly, no FX conversion applied", ok and err is None)
row = store.get_prices("uranium")
check("[3e] ticker_used is SRUUF when it succeeds", row["ticker_used"] == "SRUUF")
check("[3f] the saved price is SRUUF's own raw close (no conversion)",
      row["latest_daily_price"] == 25.0 and row["weekly_prices"] == _ur_weekly_closes)

with mock.patch("yfinance.Ticker", _make_ticker_by_symbol({
        "SRUUF": None,
        "U-UN.TO": (_ur_weekly_dates, _ur_weekly_closes, ["2026-12-23"], [30.0]),
    })), mock.patch.object(
        currency_risk_engine, "historical_fx_rate", return_value=(1.4, "historical")):
    ok, err = ce.fetch_commodity_prices("uranium")
check("[3g] SRUUF failing falls back to U-UN.TO", ok and err is None)
row = store.get_prices("uranium")
check("[3h] ticker_used is U-UN.TO when SRUUF fails", row["ticker_used"] == "U-UN.TO")
check("[3i] the saved latest price is the CAD close times the mocked FX rate (30.0 * 1.4 = 42.0), "
      "never the raw CAD close",
      abs(row["latest_daily_price"] - 42.0) < 1e-9)
check("[3j] every weekly price is converted the same way (20.0 * 1.4 = 28.0 for the first point)",
      abs(row["weekly_prices"][0] - (_ur_weekly_closes[0] * 1.4)) < 1e-9)


# ======================================================================
# PART 4: cadence - commodities_engine.refresh_trigger().
#
# UPDATED by TASK 115A (Director-directed, 25 Dec 2026, Part A,
# deliberate/documented, not a silent workaround): the monthly-all-
# commodities "scheduled" track and the >=10%-weekly-move "early"
# track this PART originally covered are BOTH retired, replaced by
# refresh_trigger()'s own unified label-change/big-move(>=15%)/
# 90-day-staleness/first-write-up rule - see tests/test_director_
# task115a_trigger_refresh.py for full new-cadence coverage. This PART
# now re-pins the one piece of THIS task's own narrative still true
# under the new rule: a commodity with a real, unchanged write-up is
# NOT due again just because a calendar month boundary passed (there
# is no more monthly checkpoint at all), and a big price move still
# fires regardless of when in the cycle it happens.
# ======================================================================
print("PART 4: commodities refresh_trigger() (TASK 115A cadence)")

check("[4a] _most_recent_month_start_utc() itself is harmlessly still present (TASK 115A kept "
      "it, unused by the new cadence) and still returns the 1st of the month, 00:00 UTC",
      ce._most_recent_month_start_utc(datetime.datetime(2026, 2, 15, 7, 30, tzinfo=datetime.timezone.utc))
      == datetime.datetime(2026, 2, 1, 0, 0, tzinfo=datetime.timezone.utc))

store.save_prices("copper", "HG=F", False, ["2026-01-01"], [4.0], "2026-01-01", 4.0, error=None)
_feb1 = datetime.datetime(2026, 2, 1, 1, 0, tzinfo=datetime.timezone.utc)
check("[4b] no write-up at all yet -> 'first_writeup' is due",
      ce.refresh_trigger("copper", now=_feb1) == "first_writeup")

store.save_label_state("copper", {"label": "neutral", "pending_label": None,
                                   "pending_since": None, "history": []})
store.save_commentary_attempt("copper", True, good_fields={
    "summary": "s", "what_changed": "c", "card_tailwind": "t", "card_headwind": "h",
    "what_would_change": [], "label_snapshot": "neutral", "price_level_snapshot": 4.0,
})
_feb28 = datetime.datetime(2026, 2, 28, 23, 0, tzinfo=datetime.timezone.utc)
check("[4c] already written up, unchanged -> not due, even weeks later - there is no more "
      "monthly checkpoint to force a refresh purely on a calendar boundary",
      ce.refresh_trigger("copper", now=_feb28) is None)
_mar1 = datetime.datetime(2026, 3, 1, 1, 0, tzinfo=datetime.timezone.utc)
check("[4d] crossing into March changes nothing by itself - still unchanged, still not due "
      "(confirms the old 'new month -> due again' rule is genuinely gone)",
      ce.refresh_trigger("copper", now=_mar1) is None)

store.save_prices("copper", "HG=F", False, ["2026-01-01", "2026-02-01"], [4.0, 4.48],
                   "2026-02-01", 4.48, error=None)
check("[4e] a 12% move is below the NEW 15% threshold (replacing the old 10% 'early' "
      "threshold) - still not due",
      ce.refresh_trigger("copper", now=_feb1 + datetime.timedelta(days=5)) is None)
store.save_prices("copper", "HG=F", False, ["2026-01-01", "2026-02-01"], [4.0, 4.60],
                   "2026-02-01", 4.60, error=None)
check("[4f] a 15% move fires 'big_move', regardless of mid-month timing - the threshold "
      "moved from 10% to 15% but a big move still fires any time, not just mid-cycle",
      ce.refresh_trigger("copper", now=_feb1 + datetime.timedelta(days=5)) == "big_move")


# ======================================================================
# PART 5: industries cadence - industries_ai_engine.refresh_trigger().
#
# UPDATED by TASK 115A (Director-directed, 25 Dec 2026, Part A,
# deliberate/documented, not a silent workaround): the monthly-all-
# industries "due regardless" checkpoint this PART originally covered
# is RETIRED - an industry with a genuinely unchanged write-up is no
# longer forced to refresh just because a calendar month passed. It is
# replaced by refresh_trigger()'s own unified label-change/fund-move
# (>=15%)/90-day-staleness/first-write-up rule (full coverage in
# tests/test_director_task115a_trigger_refresh.py). The pre-existing
# REFRESH_MIN_DAYS_BETWEEN (7-day) cooldown and the label-direction-
# change "early" trigger are UNCHANGED, as this PART originally
# covered - re-pinned below against refresh_trigger()'s new string
# return rather than the old bool.
# ======================================================================
print("PART 5: industries refresh_trigger() (TASK 115A cadence)")

_NOW5 = datetime.datetime(2026, 12, 19, 12, 0, tzinfo=datetime.timezone.utc)


def _save_label(industry_key, universe, label, days_ago=0):
    industries_store.save_industry_result(
        industry_key, universe,
        {"label": label, "reason": None if label else "too_few_companies",
         "start_date": None, "approx": False, "weeks": 0,
         "pct_change_since_began": 1.0, "n_companies": 5, "events": []},
        pct_uptrend=50.0, now=(_NOW5 - datetime.timedelta(days=days_ago)).isoformat(),
    )


def _seed_industry_run(industry_key, ok, at):
    """Raw-SQL seeding, controlling the EXACT "at" timestamp - record_
    refresh_run() itself always stamps the real wall clock, a
    different timeline from this file's own fictional `_NOW5`."""
    with industries_store._conn() as conn:
        conn.execute(
            "INSERT INTO industries_refresh_runs (industry_key, at, ok) VALUES (?, ?, ?)",
            (industry_key, at.isoformat(), int(ok)),
        )


def _age_industry_explanation(industry_key, at):
    with industries_store._conn() as conn:
        conn.execute("UPDATE industries_explanations SET last_good_at = ? WHERE industry_key = ?",
                      (at.isoformat(), industry_key))


_save_label("utilities", "australia", "Short bull")
check("[5a] never refreshed at all -> 'first_writeup' is due", iae.refresh_trigger("utilities", now=_NOW5) == "first_writeup")

_seed_industry_run("utilities", True, _NOW5)
check("[5b] a successful refresh just now -> not due (the unchanged 7-day cooldown)",
      iae.refresh_trigger("utilities", now=_NOW5) is None)
check("[5c] 8 days later, cooldown lapsed, still no explanation written -> 'first_writeup' is due",
      iae.refresh_trigger("utilities", now=_NOW5 + datetime.timedelta(days=8)) == "first_writeup")

industries_store.save_explanation_attempt("utilities", True, good_fields={
    "summary": "s", "what_changed": "wc", "card_tailwind": "ct", "card_headwind": "ch",
    "universe_notes": {}, "cycle_or_lasting": "cycle", "cycle_or_lasting_sentence": "x",
    "what_could_end": ["a", "b"], "label_snapshot": {"australia": "Short bull"}, "cost_usd": 0.1,
    "fund_price_level_snapshot": None,
})
check("[5d] explanation now exists with the SAME label snapshot, cooldown lapsed -> not due",
      iae.refresh_trigger("utilities", now=_NOW5 + datetime.timedelta(days=8)) is None)

_age_industry_explanation("utilities", _NOW5)
_jan_next = _NOW5 + datetime.timedelta(days=45)
check("[5e] crossing into the next calendar month changes NOTHING by itself any more - still "
      "unchanged, still not due (confirms the old monthly-checkpoint 'due regardless' rule is "
      "genuinely gone) - the write-up is also still well under the new 90-day staleness trigger",
      iae.refresh_trigger("utilities", now=_jan_next) is None)

_save_label("utilities", "australia", "Long bear")
check("[5f] Australia's direction flipped since the snapshot, cooldown lapsed -> "
      "'label_change' is due (the unchanged 'early' direction-change trigger, now returning "
      "that trigger's name rather than a bare bool)",
      iae.refresh_trigger("utilities", now=_NOW5 + datetime.timedelta(days=8)) == "label_change")


# ======================================================================
# PART 6: driver_engine.py needs NO code change for the monthly cadence.
# ======================================================================
print("PART 6: driver_engine.py ageing rules unchanged, confirmed cadence-agnostic")

check("[6a] RECENT_AUTO_DROP_DAYS (90), LONG_TERM_CONFIRM_DAYS (180), PROMOTE_AFTER_REFRESHES (3) "
      "are all untouched by this task",
      driver_engine.RECENT_AUTO_DROP_DAYS == 90
      and driver_engine.LONG_TERM_CONFIRM_DAYS == 180
      and driver_engine.PROMOTE_AFTER_REFRESHES == 3)
check("[6b] PROMOTE_AFTER_REFRESHES counts REFRESH EVENTS (refresh_support_count), not calendar "
      "days - cadence-agnostic by construction, confirmed by reading merge_drivers()'s own source",
      "refresh_support_count" in driver_engine.merge_drivers.__doc__)


# ======================================================================
# PART 6b: resolve_exposure()'s two-layer combine - industry matches
# picked up automatically, named entries suppress industry duplicates,
# display truncation/badging logic.
# ======================================================================
print("PART 6b: resolve_exposure() two-layer combine + display logic")

with mock.patch("scan_store.all_scanned_companies",
                 return_value={"FAKE.AX": "Fake Gold Co", "NEM": "Newmont"}), \
     mock.patch("industry_store.get_many", return_value={"FAKE.AX": "Gold"}):
    _exp_gold = ce.resolve_exposure("gold")
check("[6c] a scanned company whose industry_store entry matches an INDUSTRY_EXPOSURE rule is "
      "picked up automatically, tagged source='industry'",
      any(e["ticker"] == "FAKE.AX" and e["source"] == "industry" and e["level"] == "high"
          for e in _exp_gold["helps"]))

with mock.patch("scan_store.all_scanned_companies", return_value={"NEM": "Newmont"}), \
     mock.patch("industry_store.get_many", return_value={"NEM": "Gold"}):
    _exp_gold2 = ce.resolve_exposure("gold")
_nem_entries = [e for e in _exp_gold2["helps"] if e["ticker"] == "NEM"]
check("[6d] a NAMED_EXPOSURE entry suppresses its own industry-layer duplicate - NEM appears "
      "exactly once, as source='named', never twice",
      len(_nem_entries) == 1 and _nem_entries[0]["source"] == "named")

check("[6e] resolve_exposure() returns the FULL list, no truncation (that's commodities_render.py's "
      "own display concern)", len(ce.resolve_exposure("sugar")["hurts"]) >= 4)

import commodities_render as cr

_many_entries = [{"ticker": f"T{i}", "name": f"Company {i}", "level": "high", "reason": "x", "source": "named"}
                  for i in range(15)]
with mock.patch.object(ce, "resolve_exposure", return_value={"helps": _many_entries, "hurts": []}):
    _html_default = cr._exposure_box_html("gold", "helps", "en", show_all=False)
    _html_all = cr._exposure_box_html("gold", "helps", "en", show_all=True)
check("[6f] the exposure box shows exactly 10 entries by default (>10 available)",
      _html_default.count("font-family:ui-monospace") == 10)
check("[6g] show_all=True renders every entry",
      _html_all.count("font-family:ui-monospace") == 15)

with mock.patch.object(ce, "resolve_exposure", return_value={
        "helps": [{"ticker": "H1", "name": "High Co", "level": "high", "reason": "x", "source": "named"},
                  {"ticker": "M1", "name": "Med Co", "level": "medium", "reason": "x", "source": "named"},
                  {"ticker": "L1", "name": "Low Co", "level": "low", "reason": "x", "source": "named"}],
        "hurts": []}):
    _chip = cr._exposure_tickers_html("gold")
check("[6h] the card 'Exposed:' chip shows only the HIGH-level ticker, not medium/low",
      _chip == "H1")

print("PART 6b: PASS")


# ======================================================================
# PART 7: no change to scores/rankings/selection or any other page.
#
# The base commit is found dynamically (the earliest commit whose own
# message matches this task, then ITS OWN parent) rather than a fixed
# hash - this branch has since been rebuilt on a later main (25 Dec
# 2026), so a hardcoded old ancestor would no longer be this branch's
# own true base and the diff below would silently compare against the
# wrong state entirely.
#
# TASK 115C (Director-directed, 25 Dec 2026, Part C, deliberate/
# documented fix, not a silent workaround - same "hardcoded-baseline"
# class of issue this session has hit and fixed before in TASK 111's/
# 105E's own rebuilds): [7a] used to assume NOTHING would ever touch
# scheduler_engine.py/temp_setback_engine.py again after TASK 105E.
# TASK 115B legitimately (and correctly, per its own Director spec)
# added a new nightly-job wire-up to scheduler_engine.py and a new
# assessed_universe_v2() to temp_setback_engine.py - neither file is
# itself a scores/rankings/selection engine (scheduler_engine.py is
# job orchestration; temp_setback_engine.py is the Temporary Setback
# feature); they were only ever included here as a belt-and-braces
# blast-radius check for 105E's own purposes. The GENUINE scores/
# rankings/selection engines below (top100/support_levels/drop_chip/
# rising_stars/industries) still get the hard "zero diff, ever" check.
# scheduler_engine.py/temp_setback_engine.py instead get a dynamically
# resolved base: the MOST RECENT of (the 105E base) and (the latest
# commit, up to HEAD, whose own message matches one of
# _LATER_LEGITIMATE_TASK_GREPS below) - so a genuinely NEW, undisclosed
# change to either file by some future task this list hasn't been
# updated for still fails [7a-sched], exactly as [7a] always did.
# ======================================================================
print("PART 7: no change to scores/rankings/selection")

import subprocess
_repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_first_105e_commit = subprocess.run(
    ["git", "log", "--format=%H", "--grep=TASK 105E"],
    cwd=_repo_root, capture_output=True, text=True, check=True,
).stdout.strip().splitlines()[-1]
_base_sha = f"{_first_105e_commit}~1"

# Every LATER task this test file has been deliberately updated to
# account for legitimately touching scheduler_engine.py and/or
# temp_setback_engine.py - add a new entry here (with a one-line "what
# it touched and why" note) the next time a real, disclosed task needs
# to extend this allowlist; never to silently paper over an unrelated
# regression.
_LATER_LEGITIMATE_TASK_GREPS = [
    # TASK 115B (Director-directed, 25 Dec 2026, Part B) - "Temporary
    # setback V2": a new scheduler_engine.py nightly-job wire-up
    # (_run_temp_setback_v2_ai_job_if_due()) + a new temp_setback_
    # engine.py assessed_universe_v2().
    "TASK 115B",
    # TASK 116 (Director-directed, 26 Dec 2026) - "Cyclical gems": two
    # new scheduler_engine.py nightly-job wire-ups (_run_cyclical_
    # gems_job_if_due()/_run_cyclical_gems_ai_job_if_due(), plus their
    # own _INTERRUPTIBLE_JOB_NAMES/_INTERRUPTED_JOB_ATTEMPTS_KEY
    # entries) + a new temp_setback_engine.py exclusion inside
    # assessed_universe() (item 1's "cyclical companies are never
    # assessed by Temporary setback").
    "TASK 116",
    # TASK 120 (Director-directed, 27 Dec 2026) - "Admin nightly jobs
    # table truthfulness": scheduler_engine.py PART A1 (false-positive
    # "failed" detection fix), A3 (Top 200 sub-step result recording
    # inside _run_top100(), each wrapped in its own non-fatal try/
    # except), A4 (first_failure_line/last_summary_line capture in
    # _record_job()), A5 (admin_did_not_run_jobs() - a pure read-only
    # function reading existing job_status rows, writes nothing) - all
    # admin-table/logging additions, no scheduling cadence, retry
    # count, or job-selection logic changed (NIGHTLY_UNIVERSES and
    # every *_HOUR/*_MINUTE constant this task READS are untouched).
    "TASK 120",
    # TASK 121A (Director-directed, urgent, 27 Dec 2026, PART A1/A8) -
    # the nightly signal record: a new "signal_record_hour" cfg key
    # (default 3, its own env var), a new _run_signal_record() job
    # function, and a new scheduling block (same one-calendar-day-
    # per-run guard/own lock shape as volume_check right next to it) -
    # plus two new retention-prune calls inside _run_volume_check()'s
    # existing body (signal_record_store.prune_old_signal_records()/
    # prune_old_cohort_results(), same "log on failure only" contract
    # as every prune already there). No existing cadence, retry
    # count, or job-selection logic changed.
    "TASK 121A",
    # TASK 121A2 (Director-directed, urgent, 27 Dec 2026, PART A4) -
    # monthly cohort results: a new "signal_cohort_hour" cfg key
    # (default 4, its own env var), a new _run_signal_cohort_job_
    # if_due() job function (same restart-safe shape as _run_signal_
    # record_job_if_due() right next to it), and its own scheduling
    # block/_INTERRUPTIBLE_JOB_NAMES/_INTERRUPTED_JOB_ATTEMPTS_KEY/
    # _interrupted_job_next_run_hour_minute() entries. No existing
    # cadence, retry count, or job-selection logic changed.
    "TASK 121A2",
    # TASK 121B (Director-directed, urgent, 27 Dec 2026) PART B6 - log
    # noise: scheduler_engine.start() now raises the "streamlit.
    # runtime.caching.cache_data_api" logger to ERROR right before
    # spawning its own background thread (silences a known-harmless
    # ~47-per-start warning), plus the new `import logging` that
    # needs. No scheduling cadence, retry count, or job-selection
    # logic changed.
    "TASK 121B",
    # TASK 129 PART D4 (Director-directed, owner-approved, 30 Dec 2026)
    # - insider 10%-holder backfill: scheduler_engine.start() now also
    # spawns a 2nd, independent daemon thread ("sdd-insider-backfill")
    # right after its own "sdd-scheduler" thread, inside the SAME
    # guarded, once-per-process block - calling insider_engine.
    # backfill_ten_percent_owner_flags() (a one-off, idempotent SEC
    # re-fetch for stored Form 4 rows missing the is_ten_percent_owner
    # flag), gated by SCHEDULER_ENABLED the same way the recurring job
    # loop already is, wrapped in its own try/except so a failure there
    # can never affect the real scheduler thread. No existing
    # scheduling cadence, retry count, or job-selection logic changed.
    "TASK 129",
    # TASK 130 PART 1 (Director-directed, owner-approved, 30 Dec 2026)
    # - insider backfill completion: insider_engine.run_full_backfill_
    # ten_percent_owner_flags() (loops batches until none remain, or
    # stalls safely), a new "insider_backfill_hour" cfg key, a new
    # _run_insider_backfill_job_if_due() nightly safety-net job (same
    # restart-safe shape as signal_record/signal_cohort), its own
    # entries in _INTERRUPTIBLE_JOB_NAMES/_INTERRUPTED_JOB_ATTEMPTS_
    # KEY/_interrupted_job_next_run_hour_minute(), and scheduler_
    # engine.start()'s own deploy-time thread now calling the new
    # keep-going function instead of the old single-batch one. No
    # existing scheduling cadence, retry count, or job-selection logic
    # changed.
    "TASK 130",
    # TASK 121D (Director-directed, owner-approved, 30 Dec 2026) - the
    # Signal scorecard's own nightly update: a new "signal_scorecard_
    # hour" cfg key (default 3, SAME as signal_record_hour, its own
    # env var), a new _run_signal_scorecard_job_if_due() job function
    # (same restart-safe shape as _run_signal_record_job_if_due()
    # right next to it, called immediately after it in _loop()'s own
    # sequence), and its own entries in _INTERRUPTIBLE_JOB_NAMES/
    # _INTERRUPTED_JOB_ATTEMPTS_KEY/_interrupted_job_next_run_hour_
    # minute(). No existing scheduling cadence, retry count, or job-
    # selection logic changed.
    "TASK 121D",
    # TASK 134 (Director-directed, owner-approved, 31 Dec 2026) - puts
    # the same job failures the Admin Dashboard's own "Nightly jobs"
    # table shows into the owner-only admin bell: a new guarded
    # owner_alerts_store import, admin_did_not_run_jobs()'s own new
    # grace_hours override param (the Admin Dashboard's own display
    # still uses its original 2h grace by default), a new
    # check_and_alert_job_health()/_job_failure_due_time()/_push_job_
    # failure_to_owner(), and one new call to check_and_alert_job_
    # health() per _loop() tick (own try/except, never blocks the
    # real scan/job work). No existing scheduling cadence, retry
    # count, or job-selection logic changed.
    "TASK 134",
    # TASK 137 (Director-directed, owner-approved, 31 Dec 2026) PART
    # A2 - the one-off is_ten_percent_owner re-check: scheduler_
    # engine.py's existing deploy-time insider-backfill thread
    # (_run_insider_ten_percent_backfill(), inside start()) now also
    # calls insider_engine.reset_ten_percent_owner_flags_for_recheck_
    # once() once, inside the SAME pre-existing "insider_backfill"
    # lock, right before the pre-existing run_full_backfill_ten_
    # percent_owner_flags() call - one new line, no existing
    # scheduling cadence, lock, retry, or job-selection logic changed.
    # temp_setback_engine.py is untouched by this task.
    "TASK 137",
    # TASK 138 PART A (Director-directed, owner-approved, 31 Dec
    # 2026) - the Card extras nightly refresh: a new scheduler_
    # engine.py nightly-job wire-up (_card_extras_trigger_due()/
    # _run_card_extras_job()/_run_card_extras_job_if_due(), its own
    # cfg["card_extras_hour"/"card_extras_minute"] entries, its own
    # _ADMIN_DID_NOT_RUN_DAILY_SCHEDULE entry), plus one new line in
    # the EXISTING _run_top100_job_if_due() (sets state["card_extras_
    # pending_for"] the moment Top 200 succeeds, same "always track
    # only the latest" convention rising_stars_pending_for already
    # uses right next to it) - own lock/own hour/own attempts-cap key,
    # never touching rising_stars'/top100's own scheduling cadence,
    # retry count, or job-selection logic. temp_setback_engine.py is
    # untouched by this task.
    "TASK 138",
]

# TASK 120 (Director-directed, 27 Dec 2026, PART A3) legitimately (and
# correctly, per its own Director spec - "no change to any score,
# ranking, selection... " which this diff satisfies) added a return
# value to top100_engine.py's pre-existing log_quality_on_sale_
# nightly_summary() (was implicitly None - every existing log line/
# return path it had is unchanged) and one brand-new sibling function,
# log_near_cutoff_nightly_summary(), calling the pre-existing near_
# cutoff_candidates() exactly once and only logging+returning what it
# already computes - neither touches DIMENSIONS/WEIGHT_RETURN/select_
# top100_pool()/any scoring or selection math. top100_engine.py is
# still, deliberately, NOT given the same unconditional pass as
# scheduler_engine.py/temp_setback_engine.py above (it genuinely is a
# scores/rankings/selection engine, unlike those two orchestration
# files) - [7a-top100] below only excuses this one disclosed, verified
# addition, via the exact same dynamic-base mechanism, so a future
# UNDISCLOSED change to the file's real scoring logic still fails it.
_LATER_LEGITIMATE_TOP100_GREPS = [
    "TASK 120",
]


def _latest_known_legitimate_base(default_base_sha, greps, repo_root):
    """The earliest commit on HEAD's own first-parent chain (main's
    real merge sequence, since every merge this session performs is a
    normal 2-parent `git merge`, never a squash) that is already a
    descendant of `default_base_sha` AND of every commit up to HEAD
    whose own message matches one of `greps` - `default_base_sha`
    itself if no grep matches anything.

    TASK 135 Step 1 fix (Director-directed merge-to-main sweep, 31 Dec
    2026): an EARLIER version of this picked a single "most recent"
    grep match by reachable-commit count. That breaks once more than
    one legitimate review branch is merged into main in the same
    sweep (e.g. TASK 121D/TASK 132/TASK 134 here): two such branches
    are SIBLINGS (neither an ancestor of the other, both only
    converging at HEAD via separate merge commits) and no single one
    of them ever contains the OTHER's own changes - the real "zero
    diff left over" point is necessarily a MERGE commit on main
    itself, the first one that has absorbed every legitimate branch.
    Walking main's own first-parent chain (oldest match first) finds
    exactly that join point directly, rather than guessing at a single
    side-branch tip and hoping it happens to be a superset of every
    other legitimate change - robust to any number of simultaneously-
    merged legitimate branches, not just a pairwise tie."""
    candidates = [default_base_sha]
    for grep in greps:
        found = subprocess.run(
            ["git", "log", "--format=%H", f"--grep={grep}"],
            cwd=repo_root, capture_output=True, text=True,
        ).stdout.strip().splitlines()
        candidates.extend(found)
    candidates = [
        c for c in candidates
        if subprocess.run(["git", "merge-base", "--is-ancestor", c, "HEAD"], cwd=repo_root).returncode == 0
    ]
    if not candidates:
        return default_base_sha

    mainline = subprocess.run(
        ["git", "rev-list", "--first-parent", "--reverse", f"{default_base_sha}..HEAD"],
        cwd=repo_root, capture_output=True, text=True,
    ).stdout.strip().splitlines()
    mainline.append(default_base_sha)  # default_base_sha trivially "contains" itself
    for m in mainline:
        if all(subprocess.run(["git", "merge-base", "--is-ancestor", c, m],
                               cwd=repo_root).returncode == 0 for c in candidates):
            return m
    # No point on the mainline (up to and including HEAD) contains every
    # candidate - should only happen if a candidate isn't actually
    # reachable from HEAD via the first-parent chain at all; fall back
    # to HEAD itself (still correct: HEAD contains everything merged
    # into it, first-parent or not).
    return "HEAD"


_scheduler_temp_setback_base = _latest_known_legitimate_base(
    _base_sha, _LATER_LEGITIMATE_TASK_GREPS, _repo_root)
_top100_base = _latest_known_legitimate_base(
    _base_sha, _LATER_LEGITIMATE_TOP100_GREPS, _repo_root)

_diff = subprocess.run(
    ["git", "diff", _base_sha, "HEAD", "--stat", "--", "support_levels_engine.py",
     "drop_chip_engine.py", "rising_stars_engine.py", "industries_engine.py"],
    cwd=_repo_root, capture_output=True, text=True,
)
check("[7a] zero diff against this task's own true base (the first TASK 105E commit's own parent) "
      "on every GENUINE scores/rankings/selection engine file (top100_engine.py is checked "
      "separately by [7a-top100] below, same dynamic-base reasoning as [7a-sched])",
      _diff.stdout.strip() == "" and _diff.returncode == 0)

_diff_top100 = subprocess.run(
    ["git", "diff", _top100_base, "HEAD", "--stat", "--", "top100_engine.py"],
    cwd=_repo_root, capture_output=True, text=True,
)
check(f"[7a-top100] top100_engine.py: zero diff against the LATEST known-legitimate base "
      f"({_top100_base[:8]}, resolved from the 105E base plus {_LATER_LEGITIMATE_TOP100_GREPS}) - "
      f"a genuinely NEW, undisclosed change to the file's real scoring/selection logic would still "
      f"fail this",
      _diff_top100.stdout.strip() == "" and _diff_top100.returncode == 0)

_diff_sched_ts = subprocess.run(
    ["git", "diff", _scheduler_temp_setback_base, "HEAD", "--stat", "--",
     "scheduler_engine.py", "temp_setback_engine.py"],
    cwd=_repo_root, capture_output=True, text=True,
)
check(f"[7a-sched] scheduler_engine.py/temp_setback_engine.py: zero diff against the LATEST "
      f"known-legitimate base ({_scheduler_temp_setback_base[:8]}, resolved from the 105E base "
      f"plus {_LATER_LEGITIMATE_TASK_GREPS}) - a genuinely NEW, undisclosed change to either "
      f"file would still fail this",
      _diff_sched_ts.stdout.strip() == "" and _diff_sched_ts.returncode == 0)

_merge_base = subprocess.run(
    ["git", "merge-base", "HEAD", _base_sha],
    cwd=_repo_root, capture_output=True, text=True,
).stdout.strip()
_resolved_base_sha = subprocess.run(
    ["git", "rev-parse", _base_sha],
    cwd=_repo_root, capture_output=True, text=True,
).stdout.strip()
check("[7b] that base really is this branch's own ancestor (merge-base check, not just trusting "
      "the bare ref name, per this session's own worktree-shared-ref lesson)",
      _merge_base == _resolved_base_sha)


print(f"\nTASK 105E RESULTS: {passed} passed, {failed} failed")
if failed:
    print("SOME TASK 105E FIXTURES FAILED")
    sys.exit(1)
print("ALL TASK 105E FIXTURES PASSED")
