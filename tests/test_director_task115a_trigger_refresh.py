"""
TASK 115A (Director-directed, 25 Dec 2026, Part A) - "AI write-up only
when something changed", replacing the old monthly-all-commodities/
weekly-big-move (commodities) and monthly-all-industries/label-
direction-change (industries) dual-track cadences with ONE unified
rule for each: a commodity/industry gets an AI write-up in the next
overnight batch only when (a) its label changed since its last
write-up; (b) its price/fund moved >=15% since its last write-up;
(c) its last write-up is >=90 days old; or (d) it has no write-up
yet. Otherwise no AI call.

Covers the Director's own TESTS list for Part A: each trigger in
isolation; an unchanged item never gets a call; the one-off start
sends only items with literally no text; the admin "refresh all"
buttons submit via the Batches API. Plus this session's own judgment
calls, pinned as tests:
  - commodities has NO blanket pacing cooldown (a trigger fires
    immediately even <7 days after the last write-up) - only the
    retry-exhaustion safety rail (after a FAILED attempt) paces it.
  - industries KEEPS its pre-existing blanket 7-day REFRESH_MIN_DAYS_
    BETWEEN cooldown, checked before any trigger - a genuinely new
    trigger within 7 days of a SUCCESSFUL write-up is held back.
  - a pre-existing (pre-TASK-115A) write-up with no label/price (or
    fund) snapshot yet is backfilled to its CURRENT values rather than
    wrongly swept into the "no write-up at all" one-off batch.
  - an industry with no reference fund never evaluates trigger (b).

Uses a temp RAILWAY_VOLUME_MOUNT_PATH (same convention as every other
*_store.py-backed test here) - no network access.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task115a_trigger_refresh.py
"""
import datetime
import os
import re
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task115a_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import commodities_config as cc
import commodities_engine as ce
import commodities_store as cstore
import industries_config as ic
import industries_ai_engine as iae
import industries_store as istore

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


def _age_commodity_commentary(key, days_old, now):
    """Directly back-dates a commodity's own last_good_at - the one
    field refresh_trigger()'s safety-net trigger (c) reads - to
    simulate a write-up that happened `days_old` days before `now`."""
    at = (now - datetime.timedelta(days=days_old)).isoformat()
    with cstore._conn() as conn:
        conn.execute("UPDATE commodities_commentary SET last_good_at = ? WHERE key = ?", (at, key))


def _age_industry_explanation(key, days_old, now):
    at = (now - datetime.timedelta(days=days_old)).isoformat()
    with istore._conn() as conn:
        conn.execute("UPDATE industries_explanations SET last_good_at = ? WHERE industry_key = ?", (at, key))


def _seed_commodity_prices(key, price, now):
    dates = [(now - datetime.timedelta(weeks=i)).strftime("%Y-%m-%d") for i in range(10, 0, -1)]
    prices = [price] * len(dates)
    cstore.save_prices(key, f"{key.upper()}=F", False, dates, prices,
                        now.strftime("%Y-%m-%d"), price)


def _seed_commodity_refresh_run(key, ok, kind, at):
    """Same raw-SQL seeding precedent as test_director_task105_
    commodities_engine.py's own _seed_refresh_run() - lets the test
    control the EXACT "at" timestamp (record_refresh_run() itself
    always stamps the real wall clock, which would be on a totally
    different timeline from this file's own fictional `NOW`)."""
    with cstore._conn() as conn:
        conn.execute(
            "INSERT INTO commodities_refresh_runs (key, at, ok, kind) VALUES (?, ?, ?, ?)",
            (key, at.isoformat(), int(ok), kind),
        )


def _seed_industry_refresh_run(industry_key, ok, at):
    with istore._conn() as conn:
        conn.execute(
            "INSERT INTO industries_refresh_runs (industry_key, at, ok) VALUES (?, ?, ?)",
            (industry_key, at.isoformat(), int(ok)),
        )


NOW = datetime.datetime(2026, 6, 15, tzinfo=datetime.timezone.utc)


# ======================================================================
# PART 1: commodities refresh_trigger() - trigger (d), first_writeup.
# ======================================================================
print("PART 1: commodities refresh_trigger() - first_writeup (d)")

check("[1a] a commodity with no commentary at all is 'first_writeup'",
      ce.refresh_trigger("gold", now=NOW) == "first_writeup")
check("[1b] should_refresh_now() agrees (thin bool wrapper)",
      ce.should_refresh_now("gold", now=NOW) is True)


# ======================================================================
# PART 2: commodities refresh_trigger() - trigger (a), label_change.
# ======================================================================
print("PART 2: commodities refresh_trigger() - label_change (a)")

_seed_commodity_prices("copper", 100.0, NOW)
cstore.save_label_state("copper", {"label": "tailwind", "pending_label": None,
                                    "pending_since": None, "history": []})
cstore.save_commentary_attempt("copper", True, good_fields={
    "summary": "s", "what_changed": "c", "card_tailwind": "t", "card_headwind": "h",
    "what_would_change": [], "label_snapshot": "tailwind", "price_level_snapshot": 100.0,
})
check("[2a] label and price both unchanged since the write-up -> no trigger",
      ce.refresh_trigger("copper", now=NOW) is None)

cstore.save_label_state("copper", {"label": "headwind", "pending_label": None,
                                    "pending_since": None, "history": []})
check("[2b] the label changed since the snapshot -> 'label_change'",
      ce.refresh_trigger("copper", now=NOW) == "label_change")


# ======================================================================
# PART 3: commodities refresh_trigger() - trigger (b), big_move,
# boundary at exactly 15%.
# ======================================================================
print("PART 3: commodities refresh_trigger() - big_move (b), 15% boundary")

cstore.save_label_state("silver", {"label": "neutral", "pending_label": None,
                                    "pending_since": None, "history": []})
cstore.save_commentary_attempt("silver", True, good_fields={
    "summary": "s", "what_changed": "c", "card_tailwind": "t", "card_headwind": "h",
    "what_would_change": [], "label_snapshot": "neutral", "price_level_snapshot": 100.0,
})
_seed_commodity_prices("silver", 114.9, NOW)
check("[3a] a 14.9% move is below the 15% trigger - no call",
      ce.refresh_trigger("silver", now=NOW) is None)
_seed_commodity_prices("silver", 115.0, NOW)
check("[3b] a move of EXACTLY 15% fires 'big_move' (>=, not >)",
      ce.refresh_trigger("silver", now=NOW) == "big_move")
_seed_commodity_prices("silver", 85.0, NOW)
check("[3c] a 15% move DOWN also fires 'big_move' (absolute move, either direction)",
      ce.refresh_trigger("silver", now=NOW) == "big_move")


# ======================================================================
# PART 4: commodities refresh_trigger() - trigger (c), safety_net,
# boundary at exactly 90 days.
# ======================================================================
print("PART 4: commodities refresh_trigger() - safety_net (c), 90-day boundary")

cstore.save_label_state("platinum", {"label": "neutral", "pending_label": None,
                                      "pending_since": None, "history": []})
cstore.save_commentary_attempt("platinum", True, good_fields={
    "summary": "s", "what_changed": "c", "card_tailwind": "t", "card_headwind": "h",
    "what_would_change": [], "label_snapshot": "neutral", "price_level_snapshot": 100.0,
})
_seed_commodity_prices("platinum", 100.0, NOW)
_age_commodity_commentary("platinum", 89, NOW)
check("[4a] a write-up 89 days old (label/price unchanged) - not stale yet, no call",
      ce.refresh_trigger("platinum", now=NOW) is None)
_age_commodity_commentary("platinum", 90, NOW)
check("[4b] a write-up EXACTLY 90 days old fires 'safety_net' (>=, not >)",
      ce.refresh_trigger("platinum", now=NOW) == "safety_net")


# ======================================================================
# PART 5: commodities - a genuinely unchanged item never gets a call.
# ======================================================================
print("PART 5: commodities - unchanged item -> no call")

cstore.save_label_state("palladium", {"label": "headwind", "pending_label": None,
                                       "pending_since": None, "history": []})
cstore.save_commentary_attempt("palladium", True, good_fields={
    "summary": "s", "what_changed": "c", "card_tailwind": "t", "card_headwind": "h",
    "what_would_change": [], "label_snapshot": "headwind", "price_level_snapshot": 50.0,
})
_seed_commodity_prices("palladium", 51.0, NOW)  # a 2% move - well under the 15% trigger
_age_commodity_commentary("palladium", 5, NOW)
check("[5a] same label, <15% move, recent write-up -> None (no AI call)",
      ce.refresh_trigger("palladium", now=NOW) is None)


# ======================================================================
# PART 6: commodities - retry-exhaustion safety rail (MAX_REFRESH_
# ATTEMPTS_PER_WEEK, trailing 7-day window, only after a FAILED
# attempt - never blocks a run of genuinely separate successes).
# ======================================================================
print("PART 6: commodities - retry-exhaustion safety rail")

# TASK 119 (Director-directed, urgent, 26 Dec 2026): a LOCAL "now" anchor,
# after TASK 114's own schema-bug-fix deploy cutoff (2026-12-25T06:43Z) -
# this PART's own seeded attempts have no error text at all (ok=False with
# no `error` column set), so _retries_exhausted()'s new carve-out would
# otherwise exclude EVERY one of them by date alone (the file's own global
# NOW, 2026-06-15, predates that cutoff) and silently defeat this PART's
# whole point. Scoped to this PART only - every other PART keeps using the
# file's own global NOW, untouched.
_NOW6 = datetime.datetime(2026, 12, 26, 2, 0, tzinfo=datetime.timezone.utc)

_seed_commodity_refresh_run("aluminium", False, ce.AUTO_REFRESH_KIND, _NOW6)
_seed_commodity_refresh_run("aluminium", False, ce.AUTO_REFRESH_KIND, _NOW6 + datetime.timedelta(hours=1))
check("[6a] 2 of 3 failed attempts this week - still due (retries not yet exhausted)",
      ce.refresh_trigger("aluminium", now=_NOW6 + datetime.timedelta(hours=2)) == "first_writeup")
_seed_commodity_refresh_run("aluminium", False, ce.AUTO_REFRESH_KIND, _NOW6 + datetime.timedelta(hours=2))
check("[6b] a 3rd failed attempt in the same 7-day window exhausts retries - no call",
      ce.refresh_trigger("aluminium", now=_NOW6 + datetime.timedelta(hours=3)) is None)
check("[6c] once 7 days pass since that 3rd failure, retries are no longer exhausted",
      ce.refresh_trigger("aluminium", now=_NOW6 + datetime.timedelta(days=8)) == "first_writeup")

_seed_commodity_refresh_run("steel_hrc", True, ce.AUTO_REFRESH_KIND, _NOW6)
_seed_commodity_refresh_run("steel_hrc", True, ce.AUTO_REFRESH_KIND, _NOW6 + datetime.timedelta(hours=1))
_seed_commodity_refresh_run("steel_hrc", True, ce.AUTO_REFRESH_KIND, _NOW6 + datetime.timedelta(hours=2))
check("[6d] 3 SUCCESSFUL attempts in the same week never trip the retry-exhaustion rail "
      "(it only ever engages after a FAILED attempt)",
      ce.refresh_trigger("steel_hrc", now=_NOW6 + datetime.timedelta(hours=3)) == "first_writeup")

_seed_commodity_refresh_run("wti_oil", False, "manual", _NOW6)
check("[6e] a 'manual' (admin single-key test) failed attempt is invisible to the 'auto' "
      "retry-exhaustion rail - wti_oil is still due",
      ce.refresh_trigger("wti_oil", now=_NOW6 + datetime.timedelta(hours=1)) == "first_writeup")


# ======================================================================
# PART 7: JUDGMENT CALL - commodities has NO blanket pacing cooldown;
# a genuine trigger fires even minutes after the last write-up.
# ======================================================================
print("PART 7: JUDGMENT CALL - commodities has no blanket cooldown")

cstore.save_label_state("brent_oil", {"label": "tailwind", "pending_label": None,
                                       "pending_since": None, "history": []})
cstore.save_commentary_attempt("brent_oil", True, good_fields={
    "summary": "s", "what_changed": "c", "card_tailwind": "t", "card_headwind": "h",
    "what_would_change": [], "label_snapshot": "tailwind", "price_level_snapshot": 80.0,
})
_age_commodity_commentary("brent_oil", 0, NOW)  # written up "just now"
cstore.save_label_state("brent_oil", {"label": "headwind", "pending_label": None,
                                       "pending_since": None, "history": []})
check("[7a] a label change fires IMMEDIATELY even though the last write-up was just now - "
      "no blanket cooldown for commodities (unlike industries, see PART 11)",
      ce.refresh_trigger("brent_oil", now=NOW + datetime.timedelta(minutes=1)) == "label_change")


# ======================================================================
# PART 8: backfill_missing_commentary_snapshots() - a pre-115A row
# (text but no label/price snapshot) is backfilled to its CURRENT
# values, not swept into the "no write-up at all" one-off batch.
# ======================================================================
print("PART 8: commodities - pre-existing-row backfill")

cstore.save_label_state("rare_earths", {"label": "neutral", "pending_label": None,
                                         "pending_since": None, "history": []})
_seed_commodity_prices("rare_earths", 42.0, NOW)
# A "legacy" write-up - good_fields carries NO label_snapshot/price_level_snapshot
# keys at all, exactly what a pre-TASK-115A row looks like.
cstore.save_commentary_attempt("rare_earths", True, good_fields={
    "summary": "s", "what_changed": "c", "card_tailwind": "t", "card_headwind": "h",
    "what_would_change": [],
})
check("[8a] setup: the legacy row genuinely has no snapshot yet",
      cstore.get_commentary("rare_earths")["label_snapshot"] is None
      and cstore.get_commentary("rare_earths")["price_level_snapshot"] is None)
check("[8b] before backfill, refresh_trigger() does NOT wrongly fire 'first_writeup' for it "
      "(get_commentary() is not None) and does not wrongly fire label_change either "
      "(no snapshot to compare against yet)",
      ce.refresh_trigger("rare_earths", now=NOW) is None)

ce.backfill_missing_commentary_snapshots(now=NOW, log=lambda *a, **k: None)
_after = cstore.get_commentary("rare_earths")
check("[8c] backfill fills label_snapshot to the CURRENT label",
      _after["label_snapshot"] == "neutral")
check("[8d] backfill fills price_level_snapshot to the CURRENT price",
      _after["price_level_snapshot"] == 42.0)
check("[8e] after backfill, an unchanged item is still skipped (no spurious call)",
      ce.refresh_trigger("rare_earths", now=NOW) is None)

# Idempotency: backfill never overwrites a REAL subsequent write-up's
# own snapshot.
cstore.save_label_state("rare_earths", {"label": "tailwind", "pending_label": None,
                                         "pending_since": None, "history": []})
cstore.save_commentary_attempt("rare_earths", True, good_fields={
    "summary": "s2", "what_changed": "c2", "card_tailwind": "t", "card_headwind": "h",
    "what_would_change": [], "label_snapshot": "tailwind", "price_level_snapshot": 50.0,
})
ce.backfill_missing_commentary_snapshots(now=NOW, log=lambda *a, **k: None)
check("[8f] backfill never overwrites a REAL write-up's own snapshot",
      cstore.get_commentary("rare_earths")["label_snapshot"] == "tailwind"
      and cstore.get_commentary("rare_earths")["price_level_snapshot"] == 50.0)


# ======================================================================
# PART 9: one-off start - submit_commodities_batch() sweeps in ONLY
# items with literally no write-up yet, never every pre-existing item.
# ======================================================================
print("PART 9: commodities - one-off start sends only items with no text")

os.environ["COMMODITIES_AI_LIVE"] = "1"

# iron_ore: a genuinely UNCHANGED pre-existing item (its own snapshot
# matches its own current label/price exactly) - a fresh key, never
# touched by an earlier PART, so nothing here is coincidentally stale.
cstore.save_label_state("iron_ore", {"label": "neutral", "pending_label": None,
                                      "pending_since": None, "history": []})
_seed_commodity_prices("iron_ore", 95.0, NOW)
cstore.save_commentary_attempt("iron_ore", True, good_fields={
    "summary": "s", "what_changed": "c", "card_tailwind": "t", "card_headwind": "h",
    "what_would_change": [], "label_snapshot": "neutral", "price_level_snapshot": 95.0,
})

with mock.patch.object(ce.cc, "COMMODITIES",
                        [cc.COMMODITIES_BY_KEY["gold"], cc.COMMODITIES_BY_KEY["iron_ore"]]), \
     mock.patch("portfolio_news_engine._fetch_gdelt", return_value=[]), \
     mock.patch("portfolio_news_engine._fetch_google_news", return_value=[]), \
     mock.patch("portfolio_news_engine._fetch_newsapi", return_value=[]), \
     mock.patch("anthropic.Anthropic") as MockClient, \
     mock.patch("anthropic.types.message_create_params.MessageCreateParamsNonStreaming",
                side_effect=lambda **kw: kw), \
     mock.patch("anthropic.types.messages.batch_create_params.Request",
                side_effect=lambda **kw: kw):
    instance = MockClient.return_value
    instance.with_options.return_value.messages.batches.create.return_value = mock.Mock(id="msgbatch_oneoff")
    _logged = []
    oneoff_batch_id = ce.submit_commodities_batch(now=NOW, log=lambda m: _logged.append(m))

check("[9a] gold (no write-up) and iron_ore (unchanged, has a write-up) -> only gold is swept in",
      oneoff_batch_id == "msgbatch_oneoff"
      and set(cstore.get_batch_state()["contexts"].keys()) == {"gold"})
check("[9b] the run logged the exact Director-specified count format",
      any(re.search(r"\d+ label change, \d+ big move, \d+ safety net, \d+ first write-up, \d+ skipped", m)
          for m in _logged))
cstore.clear_batch_state()


# ======================================================================
# PART 10: AI off -> no calls, regardless of any trigger.
# ======================================================================
print("PART 10: commodities - COMMODITIES_AI_LIVE off -> no calls")

os.environ["COMMODITIES_AI_LIVE"] = ""
with mock.patch("anthropic.Anthropic") as MockClient:
    off_result = ce.submit_commodities_batch(now=NOW, log=lambda *a, **k: None)
check("[10a] with the switch off, nothing is submitted even though gold is clearly due",
      off_result is None and not MockClient.called)
os.environ["COMMODITIES_AI_LIVE"] = "1"


# ======================================================================
# PART 11: industries refresh_trigger() - all 4 triggers, the fund-
# move trigger's "no reference fund" exclusion, and the kept-unchanged
# REFRESH_MIN_DAYS_BETWEEN cooldown-vs-trigger interaction.
# ======================================================================
print("PART 11: industries refresh_trigger()")

istore.save_industry_result("hardware_electronics", "usa", {"label": "Long bull"})
check("[11a] an industry with no explanation at all is 'first_writeup'",
      iae.refresh_trigger("hardware_electronics", now=NOW) == "first_writeup")
check("[11b] has_label_anywhere() False -> None, never a trigger",
      iae.refresh_trigger("never_labelled_key_xyz", now=NOW) is None)

istore.save_explanation_attempt("hardware_electronics", True, good_fields={
    "summary": "s", "what_changed": "c", "card_tailwind": "t", "card_headwind": "h",
    "universe_notes": {}, "cycle_or_lasting": "cycle", "cycle_or_lasting_sentence": "x",
    "what_could_end": ["a", "b"], "label_snapshot": {"usa": "Long bull"},
    "fund_price_level_snapshot": None,
})
_age_industry_explanation("hardware_electronics", 10, NOW)
check("[11c] hardware_electronics has NO reference fund - big_move can never fire for it, "
      "and nothing else changed -> no call",
      iae.refresh_trigger("hardware_electronics", now=NOW) is None)

istore.save_industry_result("hardware_electronics", "usa", {"label": "Long bear"})
check("[11d] USA direction changed (bull -> bear) -> 'label_change'",
      iae.refresh_trigger("hardware_electronics", now=NOW) == "label_change")

# banks: HAS a reference fund (KBE) - exercise the fund-move trigger.
istore.save_industry_result("banks", "usa", {"label": "Long bull"})
istore.save_fund_check("banks", "KBE", "Long bull", "trend up", True, fund_price_level=40.0)
istore.save_explanation_attempt("banks", True, good_fields={
    "summary": "s", "what_changed": "c", "card_tailwind": "t", "card_headwind": "h",
    "universe_notes": {}, "cycle_or_lasting": "cycle", "cycle_or_lasting_sentence": "x",
    "what_could_end": ["a", "b"], "label_snapshot": {"usa": "Long bull"},
    "fund_price_level_snapshot": 40.0,
})
_age_industry_explanation("banks", 10, NOW)
check("[11e] banks: same USA direction, fund unchanged, not stale -> no call",
      iae.refresh_trigger("banks", now=NOW) is None)
istore.save_fund_check("banks", "KBE", "Long bull", "trend up", True, fund_price_level=45.9)
check("[11f] banks: fund moved 14.75% (<15%) -> still no call",
      iae.refresh_trigger("banks", now=NOW) is None)
istore.save_fund_check("banks", "KBE", "Long bull", "trend up", True, fund_price_level=46.0)
check("[11g] banks: fund moved exactly 15% -> 'big_move'",
      iae.refresh_trigger("banks", now=NOW) == "big_move")

# payments: safety-net staleness, everything else unchanged.
istore.save_industry_result("payments", "usa", {"label": "Neutral"})
istore.save_explanation_attempt("payments", True, good_fields={
    "summary": "s", "what_changed": "c", "card_tailwind": "t", "card_headwind": "h",
    "universe_notes": {}, "cycle_or_lasting": "cycle", "cycle_or_lasting_sentence": "x",
    "what_could_end": ["a", "b"], "label_snapshot": {"usa": "Neutral"},
    "fund_price_level_snapshot": None,
})
_age_industry_explanation("payments", 89, NOW)
check("[11h] payments: 89 days old -> not stale yet",
      iae.refresh_trigger("payments", now=NOW) is None)
_age_industry_explanation("payments", 90, NOW)
check("[11i] payments: exactly 90 days old -> 'safety_net'",
      iae.refresh_trigger("payments", now=NOW) == "safety_net")


# ======================================================================
# PART 12: JUDGMENT CALL - industries KEEPS its blanket 7-day
# REFRESH_MIN_DAYS_BETWEEN cooldown; a genuinely new trigger within
# 7 days of a SUCCESSFUL write-up is held back (unlike commodities).
# ======================================================================
print("PART 12: JUDGMENT CALL - industries keeps the 7-day cooldown")

istore.save_industry_result("insurance", "usa", {"label": "Long bull"})
istore.save_explanation_attempt("insurance", True, good_fields={
    "summary": "s", "what_changed": "c", "card_tailwind": "t", "card_headwind": "h",
    "universe_notes": {}, "cycle_or_lasting": "cycle", "cycle_or_lasting_sentence": "x",
    "what_could_end": ["a", "b"], "label_snapshot": {"usa": "Long bull"},
    "fund_price_level_snapshot": None,
})
_age_industry_explanation("insurance", 0, NOW)  # written up "just now"
# The cooldown gate reads industries_refresh_runs (record_refresh_run()),
# a SEPARATE table from industries_explanations - a real successful
# write-up always logs both (via _ingest_ai_text()), so seed this one too.
_seed_industry_refresh_run("insurance", True, NOW)
istore.save_industry_result("insurance", "usa", {"label": "Long bear"})
check("[12a] a label change within 7 days of the last SUCCESSFUL write-up is HELD BACK "
      "by the blanket cooldown (industries, unlike commodities - see PART 7)",
      iae.refresh_trigger("insurance", now=NOW + datetime.timedelta(days=1)) is None)
check("[12b] once 7 days pass, the (still-pending) label change fires",
      iae.refresh_trigger("insurance", now=NOW + datetime.timedelta(days=8)) == "label_change")


# ======================================================================
# PART 13: industries retry-exhaustion safety rail (unchanged by this
# task, but re-pinned here against refresh_trigger()'s new return
# shape rather than the old bool).
# ======================================================================
print("PART 13: industries - retry-exhaustion safety rail")

# TASK 119: same LOCAL post-cutoff "now" anchor as PART 6 above, and for
# the same reason - this PART's own seeded attempts carry no error text,
# so the file's own global (pre-cutoff) NOW would otherwise have every
# one of them excluded by date alone, silently defeating this PART.
_NOW13 = datetime.datetime(2026, 12, 26, 2, 0, tzinfo=datetime.timezone.utc)

istore.save_industry_result("capital_markets", "usa", {"label": "Long bull"})
_seed_industry_refresh_run("capital_markets", False, _NOW13)
_seed_industry_refresh_run("capital_markets", False, _NOW13 + datetime.timedelta(hours=1))
_seed_industry_refresh_run("capital_markets", False, _NOW13 + datetime.timedelta(hours=2))
check("[13a] 3 failed attempts in the trailing 7-day window exhausts retries - no call "
      "even though capital_markets has no explanation yet",
      iae.refresh_trigger("capital_markets", now=_NOW13 + datetime.timedelta(hours=3)) is None)
check("[13b] once 7 days pass, retries are no longer exhausted",
      iae.refresh_trigger("capital_markets", now=_NOW13 + datetime.timedelta(days=8)) == "first_writeup")


# ======================================================================
# PART 14: backfill_missing_fund_snapshots() - a pre-115A row (text,
# has a reference fund, but no fund_price_level_snapshot yet) is
# backfilled to the fund's CURRENT price level.
# ======================================================================
print("PART 14: industries - pre-existing-row fund backfill")

istore.save_industry_result("software", "usa", {"label": "Long bull"})
istore.save_fund_check("software", "IGV", "Long bull", "trend up", True, fund_price_level=70.0)
# A "legacy" write-up - no fund_price_level_snapshot key at all.
istore.save_explanation_attempt("software", True, good_fields={
    "summary": "s", "what_changed": "c", "card_tailwind": "t", "card_headwind": "h",
    "universe_notes": {}, "cycle_or_lasting": "cycle", "cycle_or_lasting_sentence": "x",
    "what_could_end": ["a", "b"], "label_snapshot": {"usa": "Long bull"},
})
check("[14a] setup: the legacy row genuinely has no fund snapshot yet",
      istore.get_explanation("software")["fund_price_level_snapshot"] is None)
_age_industry_explanation("software", 10, NOW)
check("[14b] before backfill, big_move can't be evaluated (no snapshot) - no spurious call",
      iae.refresh_trigger("software", now=NOW) is None)

iae.backfill_missing_fund_snapshots(log=lambda *a, **k: None)
check("[14c] backfill fills fund_price_level_snapshot to the fund's CURRENT level",
      istore.get_explanation("software")["fund_price_level_snapshot"] == 70.0)
check("[14d] after backfill, an unchanged fund level still means no call",
      iae.refresh_trigger("software", now=NOW) is None)
istore.save_fund_check("software", "IGV", "Long bull", "trend up", True, fund_price_level=81.0)
check("[14e] after backfill, a genuine >=15% fund move now fires 'big_move'",
      iae.refresh_trigger("software", now=NOW) == "big_move")


# ======================================================================
# PART 15: one-off start + exact logging format for industries.
# ======================================================================
print("PART 15: industries - one-off start + logging format")

os.environ["INDUSTRIES_AI_LIVE"] = "1"
istore.save_industry_result("cybersecurity", "usa", {"label": "Long bull"})  # no explanation yet

with mock.patch.object(iae.ic, "INDUSTRIES_BY_KEY", {"cybersecurity": ic.INDUSTRIES_BY_KEY["cybersecurity"],
                                                       "insurance": ic.INDUSTRIES_BY_KEY["insurance"]}), \
     mock.patch("portfolio_news_engine._fetch_gdelt", return_value=[]), \
     mock.patch("portfolio_news_engine._fetch_google_news", return_value=[]), \
     mock.patch("portfolio_news_engine._fetch_newsapi", return_value=[]), \
     mock.patch("anthropic.Anthropic") as MockClient, \
     mock.patch("anthropic.types.message_create_params.MessageCreateParamsNonStreaming",
                side_effect=lambda **kw: kw), \
     mock.patch("anthropic.types.messages.batch_create_params.Request",
                side_effect=lambda **kw: kw):
    instance = MockClient.return_value
    instance.with_options.return_value.messages.batches.create.return_value = mock.Mock(id="msgbatch_ind_oneoff")
    _ilogged = []
    # NOW+2 days: still within insurance's own 7-day post-write-up
    # cooldown (its last SUCCESSFUL run was seeded at NOW in PART 12),
    # so it stays held back here even though its label has genuinely
    # changed - cybersecurity has no write-up at all yet, so trigger
    # (d) applies to it regardless of any cooldown.
    ind_batch_id = iae.submit_industries_batch(now=NOW + datetime.timedelta(days=2), log=lambda m: _ilogged.append(m))

check("[15a] cybersecurity (no write-up) is swept in; insurance (cooldown-held-back) is not",
      ind_batch_id == "msgbatch_ind_oneoff"
      and set(istore.get_batch_state()["contexts"].keys()) == {"cybersecurity"})
check("[15b] the run logged the exact Director-specified count format",
      any(re.search(r"\d+ label change, \d+ big move, \d+ safety net, \d+ first write-up, \d+ skipped", m)
          for m in _ilogged))
istore.clear_batch_state()

os.environ["INDUSTRIES_AI_LIVE"] = ""
with mock.patch("anthropic.Anthropic") as MockClient:
    ind_off_result = iae.submit_industries_batch(now=NOW, log=lambda *a, **k: None)
check("[15c] industries: with the switch off, nothing is submitted",
      ind_off_result is None and not MockClient.called)
os.environ["INDUSTRIES_AI_LIVE"] = "1"


# ======================================================================
# PART 16: admin "Refresh all now" buttons submit via the Batches API
# (half price, results next run) rather than the old synchronous loop.
# ======================================================================
print("PART 16: admin 'refresh all now' buttons use the Batches API")

check("[16a] commodities_engine.estimate_admin_refresh_all_batch_cost_usd() is cheaper than "
      "the full synchronous estimate (batch=True pricing)",
      0 < ce.estimate_admin_refresh_all_batch_cost_usd(10) < ce.estimate_admin_refresh_all_cost_usd(10))
check("[16b] industries_ai_engine.estimate_admin_refresh_all_batch_cost_usd() likewise",
      0 < iae.estimate_admin_refresh_all_batch_cost_usd(10) < iae.estimate_admin_refresh_all_cost_usd(10))

cstore.clear_batch_state()
with mock.patch.object(ce.cc, "COMMODITIES", [cc.COMMODITIES_BY_KEY["gold"]]), \
     mock.patch("portfolio_news_engine._fetch_gdelt", return_value=[]), \
     mock.patch("portfolio_news_engine._fetch_google_news", return_value=[]), \
     mock.patch("portfolio_news_engine._fetch_newsapi", return_value=[]), \
     mock.patch("anthropic.Anthropic") as MockClient, \
     mock.patch("anthropic.types.message_create_params.MessageCreateParamsNonStreaming",
                side_effect=lambda **kw: kw), \
     mock.patch("anthropic.types.messages.batch_create_params.Request",
                side_effect=lambda **kw: kw):
    instance = MockClient.return_value
    instance.with_options.return_value.messages.batches.create.return_value = mock.Mock(id="msgbatch_refresh_all")
    os.environ["COMMODITIES_AI_LIVE"] = ""  # deliberately OFF
    refresh_all_batch_id = ce.submit_admin_refresh_all_batch(now=NOW, log=lambda *a, **k: None)
check("[16c] submit_admin_refresh_all_batch() works even with COMMODITIES_AI_LIVE off - an "
      "explicit owner action, not a scheduled one",
      refresh_all_batch_id == "msgbatch_refresh_all")
check("[16d] the submission (once ingested) will be recorded under kind='manual_batch', never "
      "'auto' - inspect the saved batch context directly",
      cstore.get_batch_state()["contexts"]["gold"]["refresh_kind"] == "manual_batch")
cstore.clear_batch_state()
os.environ["COMMODITIES_AI_LIVE"] = "1"

import app as _app
import inspect

_comm_src = inspect.getsource(_app._run_commodities_admin_refresh_all)
check("[16e] app._run_commodities_admin_refresh_all() calls submit_admin_refresh_all_batch(), "
      "never the old per-commodity synchronous run_commodity_refresh(key) loop call",
      "submit_admin_refresh_all_batch" in _comm_src and "run_commodity_refresh(key)" not in _comm_src)

_ind_src = inspect.getsource(_app._run_industries_admin_refresh_all_explanations)
check("[16f] app._run_industries_admin_refresh_all_explanations() calls submit_admin_refresh_"
      "all_batch(), never the old per-industry synchronous run_industry_refresh(key) loop call",
      "submit_admin_refresh_all_batch" in _ind_src and "run_industry_refresh(key)" not in _ind_src)


# ======================================================================
# PART 17: TASK 114's fixes are still present after this rework.
# ======================================================================
print("PART 17: TASK 114 fixes still present")

_ce_src = inspect.getsource(ce)
_iae_src = inspect.getsource(iae)
check("[17a] commodities_engine.py still carries additionalProperties:false on every nested "
      "schema object", _ce_src.count("additionalProperties") >= 4)
check("[17b] commodities_engine.py still uses ai_client.serialize_batch_result_error()/"
      "batch_result_error_type()",
      "serialize_batch_result_error" in _ce_src and "batch_result_error_type" in _ce_src)
check("[17c] industries_ai_engine.py still carries additionalProperties:false on every nested "
      "schema object", _iae_src.count("additionalProperties") >= 5)
check("[17d] industries_ai_engine.py still uses ai_client.serialize_batch_result_error()/"
      "batch_result_error_type()",
      "serialize_batch_result_error" in _iae_src and "batch_result_error_type" in _iae_src)


print(f"\nTASK 115A trigger_refresh RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 115A trigger_refresh FIXTURES PASSED")
