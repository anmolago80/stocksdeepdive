"""
TASK 107 (Director-directed, 19 Dec 2026) sections 4/5 -
industries_ai_engine.py: the AI-owned driver/explanation pipeline
built on top of driver_engine.py (reused verbatim) and
industries_store.py.

Uses a temp RAILWAY_VOLUME_MOUNT_PATH (industries_store.py's own
convention) - no network access; the Anthropic/news calls are mocked.

Covers:
  - refresh_due()/refresh_trigger() (TASK 115A, 25 Dec 2026, Part A,
    deliberate/documented update - see that task's own test file
    tests/test_director_task115a_trigger_refresh.py for full new-
    cadence coverage): no label anywhere -> never due; a successful
    refresh within 7 days -> not due again; missing explanation ->
    due ('first_writeup'); an explanation >=90 days old -> due
    ('safety_net', replacing the pre-existing monthly-checkpoint-
    forced-refresh rule this PART originally exercised here); a USA
    or Australia direction change -> due ('label_change'); a change
    in >=2 OTHER universes -> due; a single non-USA/AU change alone
    -> not due; Long<->Short alone is NOT a direction change.
  - validate_explanation(): a well-formed output passes; an invalid
    universe key in universe_notes fails; an invalid cycle_or_lasting
    type fails; an invented source id fails; an invented number
    fails; an ordinary small integer is not flagged.
  - _ingest_ai_text(): drivers are merged via driver_engine.merge_
    drivers() (universes field survives); the label_snapshot is
    saved with the explanation; AI output NEVER touches
    industries_current (no label set/changed).
  - run_industry_refresh(): skipped (no AI call, no cost) when no
    label exists anywhere for that industry; skipped when the
    monthly cap is already reached.

Run: python3 tests/test_director_task107_industries_ai_engine.py
"""
import datetime
import importlib
import os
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


_TMP = tempfile.mkdtemp()
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TMP

import industries_store
import industries_ai_engine as iae
import industries_config as ic

importlib.reload(industries_store)
importlib.reload(iae)

NOW = datetime.datetime(2026, 12, 19, 12, 0, tzinfo=datetime.timezone.utc)


def _save_label(industry_key, universe, label, days_ago=0):
    industries_store.save_industry_result(
        industry_key, universe, {"label": label, "reason": None if label else "too_few_companies",
                                  "start_date": None, "approx": False, "weeks": 0,
                                  "pct_change_since_began": 1.0, "n_companies": 5, "events": []},
        pct_uptrend=50.0, now=(NOW - datetime.timedelta(days=days_ago)).isoformat(),
    )


# ======================================================================
# PART 1: refresh_due()
# ======================================================================
print("PART 1: refresh_due()")

check("[1a] no label anywhere ever -> never due", iae.refresh_due("banks", now=NOW) is False)

_save_label("banks", "australia", "Short bull")
# record_refresh_run() always stamps the real wall-clock time (no
# `now` override - correct for a real run) - pin it to the fixture's
# own NOW so every day-offset check below is stable regardless of
# the real calendar date this file happens to run on.
with mock.patch.object(industries_store, "_now_iso", return_value=NOW.isoformat()):
    industries_store.record_refresh_run("banks", True, headlines_used=5, cost_usd=0.05, model="x")
check("[1b] a successful refresh just now -> not due again this week",
      iae.refresh_due("banks", now=NOW) is False)

check("[1c] a successful refresh 8 days ago -> due again (weekly cap has lapsed)",
      iae.refresh_due("banks", now=NOW + datetime.timedelta(days=8)) is True)

# No explanation saved yet at all -> missing -> due (rule a), once the
# weekly cap from [1b]'s run has lapsed.
check("[1d] missing explanation (never written) -> due, once the weekly cap allows it",
      iae.refresh_due("banks", now=NOW + datetime.timedelta(days=8)) is True)

industries_store.save_explanation_attempt("banks", True, good_fields={
    "summary": "s", "what_changed": "wc", "card_tailwind": "ct", "card_headwind": "ch",
    "universe_notes": {}, "cycle_or_lasting": "cycle", "cycle_or_lasting_sentence": "x",
    "what_could_end": ["a", "b"], "label_snapshot": {"australia": "Short bull"}, "cost_usd": 0.1,
    "fund_price_level_snapshot": None,
})
check("[1e] a fresh explanation (just written), same label snapshot, no change -> not due",
      iae.refresh_due("banks", now=NOW + datetime.timedelta(days=8)) is False)

# save_explanation_attempt() always stamps last_good_at at the real
# wall-clock time - pin it to NOW directly (same precedent as [1b]'s
# own _now_iso patch above) so the 90-day staleness check below is
# stable regardless of the real calendar date this file happens to
# run on.
with industries_store._conn() as conn:
    conn.execute("UPDATE industries_explanations SET last_good_at = ? WHERE industry_key = ?",
                  (NOW.isoformat(), "banks"))
check("[1f-under] 89 days after the explanation was written -> not stale yet, not due",
      iae.refresh_due("banks", now=NOW + datetime.timedelta(days=89)) is False)
check("[1f] 90 days after the explanation was written -> due ('safety_net', TASK 115A's "
      "staleness trigger (c), replacing the pre-existing monthly-checkpoint-forced-refresh "
      "rule this check originally exercised)",
      iae.refresh_due("banks", now=NOW + datetime.timedelta(days=90)) is True)

_save_label("banks", "australia", "Long bear")
check("[1g] Australia's direction flipped bull->bear since the snapshot -> due (rule b, AU)",
      iae.refresh_due("banks", now=NOW + datetime.timedelta(days=8)) is True)

_save_label("banks", "australia", "Long bull")
check("[1g2] Long vs Short alone (still 'bull') is NOT a direction change -> not due",
      iae.refresh_due("banks", now=NOW + datetime.timedelta(days=8)) is False)

_save_label("banks", "uk", "Short bear")
check("[1h] a single non-USA/AU universe change alone -> not due (only 1 of the >=2 rule)",
      iae.refresh_due("banks", now=NOW + datetime.timedelta(days=8)) is False)

_save_label("banks", "canada", "Short bear")
check("[1i] a SECOND non-USA/AU universe change -> due (>=2 universes changed)",
      iae.refresh_due("banks", now=NOW + datetime.timedelta(days=8)) is True)


# ======================================================================
# PART 2: validate_explanation()
# ======================================================================
print("PART 2: validate_explanation()")

GOOD = {
    "summary": "A short summary.", "what_changed": "Nothing much.",
    "drivers": [{"title": "Demand", "sentence": "Demand is strong.", "direction": "tailwind",
                 "strength": "strong", "type": "recent", "source_ids": ["h1"]}],
    "removed_drivers": [],
    "card_tailwind": "Strong demand", "card_headwind": "Rate risk",
    "universe_notes": {"australia": "Local lending steady."},
    "cycle_or_lasting": {"type": "cycle", "sentence": "This looks cyclical."},
    "what_could_end": ["A rate cut", "A credit event"],
}
ok, reason = iae.validate_explanation(GOOD, allowed_numbers=[5.0], allowed_source_ids=["h1"])
check(f"[2a] a well-formed output passes validation - got {reason!r}", ok is True)

bad_universe = dict(GOOD, universe_notes={"mars": "nope"})
ok, reason = iae.validate_explanation(bad_universe, allowed_numbers=[5.0], allowed_source_ids=["h1"])
check("[2b] an invalid universe key in universe_notes fails shape validation", ok is False)

bad_cycle = dict(GOOD, cycle_or_lasting={"type": "sometimes", "sentence": "x"})
ok, reason = iae.validate_explanation(bad_cycle, allowed_numbers=[5.0], allowed_source_ids=["h1"])
check("[2c] an invalid cycle_or_lasting.type fails shape validation", ok is False)

bad_source = dict(GOOD, drivers=[dict(GOOD["drivers"][0], source_ids=["invented"])])
ok, reason = iae.validate_explanation(bad_source, allowed_numbers=[5.0], allowed_source_ids=["h1"])
check("[2d] a driver citing an invented source id fails validation", ok is False)

bad_number = dict(GOOD, what_could_end=["A 47% drop in demand", "A credit event"])
ok, reason = iae.validate_explanation(bad_number, allowed_numbers=[5.0], allowed_source_ids=["h1"])
check(f"[2e] a number (47) not among the facts given, hidden inside what_could_end, is rejected - got {reason!r}",
      ok is False)

small_int_ok = dict(GOOD, what_changed="A second lender raised rates.")
ok, reason = iae.validate_explanation(small_int_ok, allowed_numbers=[5.0], allowed_source_ids=["h1"])
check(f"[2f] an ordinary small integer (2) in plain language is NOT flagged - got {reason!r}", ok is True)


# ======================================================================
# PART 3: _ingest_ai_text() - driver merge, label_snapshot, never
# touches industries_current.
# ======================================================================
print("PART 3: _ingest_ai_text()")

before = industries_store.get_industry_result("banks", "australia")
ctx = {
    "industry": ic.INDUSTRIES_BY_KEY["banks"],
    "labels_by_universe": {u: industries_store.get_industry_result("banks", u) for u in ic.UNIVERSES},
    "drivers": [], "headlines": [{"id": "h1", "title": "Banks lending steady", "date": "2026-12-18",
                                   "link": None, "source": None}],
    "allowed_numbers": [5.0], "allowed_source_ids": ["h1"], "starting_notes": None,
}
raw_text = __import__("json").dumps(dict(GOOD, drivers=[
    dict(GOOD["drivers"][0], universes=["australia", "uk"]),
]))
outcome = iae._ingest_ai_text("banks", ctx, raw_text, cost_usd=0.07, now=NOW)
check("[3a] a valid ingest reports ok", outcome["ok"] is True)

saved_drivers = industries_store.get_drivers("banks")
check("[3b] the new driver's universes field survived merge_drivers()",
      len(saved_drivers) == 1 and saved_drivers[0]["universes"] == ["australia", "uk"])

explanation = industries_store.get_explanation("banks")
check("[3c] the label_snapshot was saved alongside the explanation",
      explanation["label_snapshot"].get("australia") == "Long bull")
check("[3d] the explanation's own cost_usd is recorded", explanation["cost_usd"] == 0.07)

after = industries_store.get_industry_result("banks", "australia")
check("[3e] AI ingest NEVER touches industries_current (the label before/after ingest is identical)",
      before == after)


# ======================================================================
# PART 4: run_industry_refresh() - skip paths (no AI call, no cost).
# ======================================================================
print("PART 4: run_industry_refresh() skip paths")

with mock.patch("portfolio_news_engine._fetch_gdelt", return_value=[]), \
     mock.patch("portfolio_news_engine._fetch_google_news", return_value=[]), \
     mock.patch("portfolio_news_engine._fetch_newsapi", return_value=[]), \
     mock.patch("ai_client.ask") as _ask:
    result = iae.run_industry_refresh("semiconductors", now=NOW)
check("[4a] an industry with no label anywhere is skipped before any AI call",
      result["ok"] is False and not _ask.called)

with mock.patch.object(iae, "under_monthly_cap", return_value=False), \
     mock.patch("ai_client.ask") as _ask2:
    result2 = iae.run_industry_refresh("banks", now=NOW)
check("[4b] the monthly cap being reached skips the AI call entirely",
      result2["ok"] is False and "cap" in result2["error"] and not _ask2.called)


print(f"\nTASK 107 industries_ai_engine RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 107 industries_ai_engine FIXTURES PASSED")
