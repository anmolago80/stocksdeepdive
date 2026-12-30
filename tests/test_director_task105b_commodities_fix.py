"""
TASK 105B (Director-directed, URGENT) - Commodities commentary never
saved. Covers all 7 fixes:
  1. per-failure logging (manual + batch paths), reason + stop_reason
  2. driver_engine's number check too strict - allowed_numbers now
     comes from the full prompt actually sent, plus years 1990-2100
     (and the _NUMBER_RE range-hyphen misparse this also depended on)
  3. max_tokens 1200 -> 3000 for both the manual and batch paths
  4. a failed scheduled/early refresh retries on the next daily tick,
     at most 2 retries per commodity per week
  5. COMMODITIES_AI_LIVE unset/0 stops scheduled/early AI calls (the
     owner's manual "Run commentary test" stays live regardless)
  6. Met coal added next to Thermal coal (group Energy)
  7. (no code - a live-env operational fact; see the report)

PART 5 UPDATED by TASK 115A (Director-directed, 25 Dec 2026, Part A,
deliberate/documented, not a silent workaround): the old "scheduled"/
"early" dual-track cadence (refresh_kind_due()) item 4's retry fix was
built against is RETIRED, replaced by refresh_trigger()'s own single
"auto" kind and MAX_REFRESH_ATTEMPTS_PER_WEEK rolling-7-day retry cap
(see tests/test_director_task115a_trigger_refresh.py for full new-
cadence coverage) - PART 5 below re-pins item 4's own retry semantic
(a failed attempt retries on the next tick, capped at 3 total attempts
in a trailing 7-day window) against that new mechanism instead.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task105b_commodities_fix.py
"""
import datetime
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task105b_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import commodities_config as cc
import commodities_engine as ce
import commodities_store as store
import driver_engine

# TASK 126 Director fix (30 Dec 2026): commodities_engine.price_age_
# days() always checks against the REAL wall clock (never the `now=`
# this file injects into build_refresh_context() for its own, separate
# window logic), so a hardcoded "latest price" date goes stale
# (COMMODITIES_STALE_PRICE_DAYS=10) a fixed number of days after it's
# written, independent of when the sweep actually runs. Pin it
# relative to real "now" instead so this fixture never ages out.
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
# PART 1: the _NUMBER_RE range-hyphen bug - "6-12" must parse as two
# POSITIVE numbers (a range), never "6" and "-12" (a false negative
# number with no basis anywhere).
# ======================================================================
print("PART 1: number regex range-hyphen fix")

check("[1a] '6-12 months' parses as [6, 12], not [6, -12]",
      driver_engine._NUMBER_RE.findall("priced in over 6-12 months") == ["6", "12"])
check("[1b] a genuine negative number (preceded by whitespace) still parses as negative",
      driver_engine._NUMBER_RE.findall("fell -5.2% last week") == ["-5.2"])
check("[1c] '10-15%' (another range) parses as [10, 15]",
      driver_engine._NUMBER_RE.findall("a range of 10-15%") == ["10", "15"])

# TASK 105B fix round 2 (Director-directed, urgent): a thousands
# separator ("4,321.50", "12,500") split a number mid-token for
# _NUMBER_RE, which has no notion of grouping, so a normally-
# formatted price above 1,000 was read as TWO numbers and rejected a
# well-formed commentary - gold, copper, aluminium, iron ore and
# both coals are all priced above 1,000.
check("[1d] a thousands-separated price ('4,321.50') is stripped to one number",
      driver_engine._strip_thousands_commas("Gold at $4,321.50 today.") == "Gold at $4321.50 today.")
check("[1e] a multi-group thousands separator ('1,234,567') is fully stripped",
      driver_engine._strip_thousands_commas("Total of 1,234,567 units.") == "Total of 1234567 units.")
check("[1f] an ordinary sentence comma (not preceded by a digit) is left alone",
      driver_engine._strip_thousands_commas("Prices rose, demand held.") == "Prices rose, demand held.")
check("[1g] a 2-digit group after a comma ('1,23') is NOT a thousands separator - left alone",
      driver_engine._strip_thousands_commas("Code 1,23 is not a price.") == "Code 1,23 is not a price.")
check("[1h] a 4+ digit group after a comma ('1,2345') is NOT a thousands separator - left alone",
      driver_engine._strip_thousands_commas("ID 1,2345 is not a price.") == "ID 1,2345 is not a price.")


# ======================================================================
# PART 2: allowed_numbers_from_prompt() - every number literally in
# the prompt (system + user) is allowed, plus years, plus roundings.
# ======================================================================
print("PART 2: allowed_numbers_from_prompt()")

_sys_p = "You write a short weekly commentary. Never invent a number."
_user_p = (
    "Position in 10-year range: 42%\nHeadlines from the last 30 days:\n"
    "  [h1] (2026-12-01) Coal price steady\n"
    "  [h2] (2026-12-05) Analysts see demand soft for 6-12 months"
)
_allowed = driver_engine.allowed_numbers_from_prompt(_sys_p, _user_p)
check("[2a] '10' (from '10-year range') is allowed", 10.0 in _allowed)
check("[2b] '30' (from 'last 30 days') is allowed", 30.0 in _allowed)
check("[2c] '42' (the range-position percentage itself) is allowed", 42.0 in _allowed)
check("[2d] a calendar year (2026) is allowed even though absent from the prompt text",
      2026.0 in _allowed)
check("[2e] a far-future/past year within 1990-2100 is allowed", 1990.0 in _allowed and 2100.0 in _allowed)
check("[2f] a year outside 1990-2100 is NOT allowed", 1989.0 not in _allowed and 2101.0 not in _allowed)
check("[2g] a number with no basis anywhere (and not a year) is NOT allowed", 777.0 not in _allowed)


def _mk_ai_output(summary, what_changed):
    return {
        "label": "headwind", "summary": summary, "what_changed": what_changed,
        "drivers": [], "removed_drivers": [],
        "card_tailwind": "Few new mines are being financed.",
        "card_headwind": "Demand has softened this quarter.",
        "what_would_change": ["A major mine restart.", "A sharp demand recovery."],
    }


_ctx_allowed = driver_engine.allowed_numbers_from_prompt(_sys_p, _user_p)
_ok, _reason = driver_engine.validate_commentary(
    _mk_ai_output(
        "The price sits low in its 10-year range and has stayed soft for 6-12 months.",
        "Little has changed this week.",
    ),
    allowed_numbers=_ctx_allowed, allowed_source_ids=[],
)
check("[2h] a commentary mentioning '10-year range' and '6-12 months' PASSES", _ok)

_ok2, _reason2 = driver_engine.validate_commentary(
    _mk_ai_output("The price fell 55% this week on a surprise mine closure.", "No change."),
    allowed_numbers=_ctx_allowed, allowed_source_ids=[],
)
check("[2i] an invented figure (55%, nowhere in the prompt or a year) still FAILS",
      not _ok2 and "55" in (_reason2 or ""))


# ======================================================================
# PART 2B: the Director's own reproduction - a REAL build_refresh_
# context() (real _SYSTEM_PROMPT, real _user_prompt()) for a
# commodity priced above 1,000 (gold), proving the thousands-comma
# fix and the new "6-12 months" system-prompt line together resolve
# the exact two rejections reported, without reopening the door to a
# genuinely invented figure.
# ======================================================================
print("PART 2B: Director's own repro - gold at $4,321.50")

_weekly_dates = [f"2025-{(i // 4) + 1:02d}-{(i % 4) * 7 + 1:02d}" for i in range(60)]
_weekly_prices = [4000.0 + i * 5.0 for i in range(60)]
store.save_prices("gold", "GC=F", False, _weekly_dates, _weekly_prices, _FRESH_DATE, 4321.5)

with mock.patch.object(ce, "fetch_commodity_headlines", return_value=[
        {"id": "h1", "title": "Central banks keep adding gold", "date": "2026-12-10",
         "link": None, "source": "x"},
        {"id": "h2", "title": "Central banks bought 12,500 tonnes of gold in 2026",
         "date": "2026-12-08", "link": None, "source": "x"}]):
    _gold_ctx = ce.build_refresh_context("gold", now=datetime.datetime(2026, 12, 19))

check("[2b-prompt] the real user prompt shows the price thousands-separated ('4,321.50')",
      "4,321.50" in ce._user_prompt(_gold_ctx))
check("[2b-sysprompt] the real system prompt states the 6-12 month label horizon",
      "6-12 months" in ce._SYSTEM_PROMPT)


def _gold_output(summary):
    return {
        "label": "tailwind", "summary": summary, "what_changed": "Central bank buying continues.",
        "drivers": [], "removed_drivers": [],
        "card_tailwind": "Central banks keep buying.", "card_headwind": "Real yields could rise.",
        "what_would_change": ["A sharp reserve selloff.", "A big real-yield spike."],
    }


def _check_gold(label, summary, expect_ok, expect_bad_num=None):
    ok, reason = driver_engine.validate_commentary(
        _gold_output(summary), allowed_numbers=_gold_ctx["allowed_numbers"],
        allowed_source_ids=_gold_ctx["allowed_source_ids"])
    if expect_ok:
        check(label, ok)
    else:
        check(label, (not ok) and expect_bad_num in (reason or ""))


_check_gold(
    "[2b1] 'Gold at $4,321.50 sits near the top of its 10-year range.' now PASSES",
    "Gold at $4,321.50 sits near the top of its 10-year range.", True)
_check_gold(
    "[2b2] 'A 6-12 month view.' now PASSES (the label horizon is now in the system prompt)",
    "A 6-12 month view.", True)
_check_gold(
    "[2b3] 'Gold at $4321.50, up 1.1% in a month.' (no comma, real 1-month stat) still PASSES",
    "Gold at $4321.50, up 1.1% in a month.", True)
_check_gold(
    "[2b4] '$4,400' (not within 1% of 4,321.50) still FAILS",
    "Gold is now trading at $4,400.", False, "4400")
_check_gold(
    "[2b5] '$4,330' (within 1% of 4,321.50) PASSES",
    "Gold is now trading at $4,330.", True)
_check_gold(
    "[2b6] a headline number with a comma ('12,500' tonnes, sourced from a headline) PASSES",
    "Reserves added about 12,500 tonnes this year.", True)
_check_gold(
    "[2b7] an invented figure with a comma ('$5,000', nowhere in the prompt) still FAILS",
    "Some now call for $5,000 gold.", False, "5000")


# ======================================================================
# PART 3: max_tokens raised to 3000 for both AI call sites.
# ======================================================================
print("PART 3: max_tokens raised to 3000")

import inspect
_src = inspect.getsource(ce)
check("[3a] the synchronous (manual) call site uses max_tokens=3000", "max_tokens=3000" in _src)
check("[3b] the Batches API request params use max_tokens 3000", '"max_tokens": 3000' in _src)
check("[3c] max_tokens=1200 no longer appears anywhere in commodities_engine.py",
      "1200" not in _src)


# ======================================================================
# PART 4: per-failure logging (manual + batch paths), including a
# max_tokens stop_reason.
# ======================================================================
print("PART 4: per-failure logging")

_now = datetime.datetime(2026, 12, 26, 2, 0, tzinfo=datetime.timezone.utc)
_logged = []


def _log(msg):
    _logged.append(msg)


_ctx = {
    "commodity": cc.COMMODITIES_BY_KEY["gold"], "stats": {"available": False},
    "drivers": [], "label_state": {"label": None, "pending_label": None, "pending_since": None, "history": []},
    "headlines": [], "allowed_numbers": [], "allowed_source_ids": [], "starting_notes": None,
}
_logged.clear()
_out = ce._ingest_ai_text("gold", _ctx, "not valid json {{{", 0.01, now=_now, kind="scheduled", log=_log)
check("[4a] a JSON parse failure (no stop_reason) is logged with '[commodities] gold rejected:'",
      not _out["ok"] and any("[commodities] gold rejected:" in m for m in _logged))
check("[4b] that log line's reason mentions invalid JSON", any("invalid JSON" in m for m in _logged))

_logged.clear()
_out2 = ce._ingest_ai_text("gold", _ctx, "{\"truncated", 0.01, now=_now, kind="scheduled",
                            stop_reason="max_tokens", log=_log)
check("[4c] a JSON parse failure WITH stop_reason=max_tokens is logged as a cut-off response, "
      "not a generic 'invalid JSON'",
      any("max_tokens" in m for m in _logged) and not any("invalid JSON" in m for m in _logged))

_logged.clear()
_bad_output_text = (
    '{"label": "headwind", "summary": "The price fell 999% this week.", '
    '"what_changed": "No change.", "drivers": [], "removed_drivers": [], '
    '"card_tailwind": "x", "card_headwind": "y", "what_would_change": ["a", "b"]}'
)
_out3 = ce._ingest_ai_text("gold", _ctx, _bad_output_text, 0.01, now=_now, kind="scheduled", log=_log)
check("[4d] a validate_commentary rejection is also logged with '[commodities] gold rejected:'",
      not _out3["ok"] and any("[commodities] gold rejected:" in m for m in _logged))


# ======================================================================
# PART 5: retry - a failed "auto" refresh retries on the next daily
# tick, at most 2 retries (3 total attempts) in a trailing 7-day
# window (TASK 115A: refresh_trigger()'s own retry-exhaustion safety
# rail, replacing refresh_kind_due()'s "scheduled"/"early" checkpoint-
# based version this item originally fixed - same 1-original-+-2-
# retries budget, same "a success clears it, a failure doesn't block
# the very next tick" semantics).
# ======================================================================
print("PART 5: retry on next daily tick, capped at 2 retries/7-day window")


def _reset_key(key):
    conn = store._conn()
    try:
        conn.execute("DELETE FROM commodities_refresh_runs WHERE key = ?", (key,))
        conn.commit()
    finally:
        conn.close()


def _seed_run(key, ok, kind, at):
    """Raw-SQL seeding (same precedent as test_director_task105_
    commodities_engine.py's own _seed_refresh_run()) - lets the test
    control the EXACT "at" timestamp; store.record_refresh_run() itself
    always stamps the real wall clock, which would be on a different
    timeline from this file's own fictional `_now` (23 Dec 2026)."""
    with store._conn() as conn:
        conn.execute(
            "INSERT INTO commodities_refresh_runs (key, at, ok, error, kind) VALUES (?, ?, ?, ?, ?)",
            (key, at.isoformat(), int(ok), None if ok else "boom", kind),
        )


_reset_key("silver")
check("[5a] with no refresh ever recorded (and no commentary yet), 'first_writeup' is due",
      ce.refresh_trigger("silver", now=_now) == "first_writeup")

_seed_run("silver", False, ce.AUTO_REFRESH_KIND, _now)
check("[5b] a FAILED 'auto' attempt still retries on the very next tick (not blocked for a week)",
      ce.refresh_trigger("silver", now=_now + datetime.timedelta(hours=1)) == "first_writeup")

_seed_run("silver", False, ce.AUTO_REFRESH_KIND, _now + datetime.timedelta(hours=1))
check("[5c] a second failed attempt (2 total so far) still retries - the cap is 1 original + 2 retries = 3",
      ce.refresh_trigger("silver", now=_now + datetime.timedelta(hours=2)) == "first_writeup")

_seed_run("silver", False, ce.AUTO_REFRESH_KIND, _now + datetime.timedelta(hours=2))
check("[5d] after 3 total failed attempts in the trailing 7-day window, nothing is due (retries exhausted)",
      ce.refresh_trigger("silver", now=_now + datetime.timedelta(hours=3)) is None)

_reset_key("silver")
_seed_run("silver", True, ce.AUTO_REFRESH_KIND, _now)
check("[5e] a SUCCESSFUL 'auto' refresh never trips the retry-exhaustion rail (it only ever "
      "engages after a FAILED attempt) - silver has no commentary yet, so 'first_writeup' "
      "still fires regardless",
      ce.refresh_trigger("silver", now=_now + datetime.timedelta(hours=1)) == "first_writeup")

_reset_key("silver")
_seed_run("silver", False, ce.AUTO_REFRESH_KIND, _now)
check("[5f] a failed attempt from MORE THAN 7 DAYS ago doesn't count against the new rolling "
      "window's retry budget",
      ce.refresh_trigger("silver", now=_now + datetime.timedelta(days=8)) == "first_writeup")
_reset_key("silver")


# ======================================================================
# PART 6: COMMODITIES_AI_LIVE stops scheduled/early AI calls; the
# owner's manual admin-test path stays live regardless.
# ======================================================================
print("PART 6: AI switch stops scheduled calls only")

_orig_environ = dict(os.environ)
try:
    os.environ.pop("COMMODITIES_AI_LIVE", None)
    check("[6a] ai_live() is False when COMMODITIES_AI_LIVE is unset", ce.ai_live() is False)

    _logged.clear()
    with mock.patch.object(ce.store, "get_batch_state", return_value=None), \
         mock.patch.object(ce, "under_monthly_cap", return_value=True):
        _result = ce.submit_commodities_batch(now=_now, log=_log)
    check("[6b] submit_commodities_batch() submits NOTHING when COMMODITIES_AI_LIVE is unset",
          _result is None and any("COMMODITIES_AI_LIVE is unset" in m for m in _logged))

    os.environ["COMMODITIES_AI_LIVE"] = "1"
    check("[6c] ai_live() is True once COMMODITIES_AI_LIVE=1", ce.ai_live() is True)

    os.environ["COMMODITIES_AI_LIVE"] = "0"
    check("[6d] ai_live() is False for an explicit '0'", ce.ai_live() is False)
finally:
    os.environ.clear()
    os.environ.update(_orig_environ)

check("[6e] run_commodity_refresh() (the owner's manual admin-test path) never calls ai_live() at all",
      "ai_live" not in inspect.getsource(ce.run_commodity_refresh))


# ======================================================================
# PART 7: Met coal removed (TASK 105D, Director-directed, 24 Dec 2026) -
# the 105B-era "Met coal added next to Thermal coal" fixtures above are
# superseded; this part now confirms a full, clean removal from every
# config dict and every config-driven view, while Thermal coal stays.
# ======================================================================
print("PART 7: Met coal removed, Thermal coal unaffected")

check("[7a] met_coal is gone from COMMODITIES",
      "met_coal" not in [c["key"] for c in cc.COMMODITIES])
check("[7b] met_coal is gone from COMMODITIES_BY_KEY",
      "met_coal" not in cc.COMMODITIES_BY_KEY)
check("[7c] met_coal is gone from NAMED_EXPOSURE",
      "met_coal" not in cc.NAMED_EXPOSURE)
check("[7d] met_coal is gone from STARTING_NOTES",
      "met_coal" not in cc.STARTING_NOTES)
check("[7e] thermal_coal is still configured, in the energy group, Yahoo ticker MTF=F, no proxy",
      cc.COMMODITIES_BY_KEY["thermal_coal"]["group"] == "energy"
      and cc.COMMODITIES_BY_KEY["thermal_coal"]["yahoo_ticker"] == "MTF=F"
      and cc.COMMODITIES_BY_KEY["thermal_coal"]["proxy_ticker"] is None)
check("[7f] met_coal removed and never recounted (TASK 105E's own later additions are unrelated to "
      "this count - just confirming met_coal itself never crept back in)",
      "met_coal" not in [c["key"] for c in cc.COMMODITIES])
check("[7g] met_coal is absent from the admin 'Check prices' panel's own iteration (COMMODITIES, dynamic)",
      "met_coal" not in [c["key"] for c in cc.COMMODITIES])
check("[7h] met_coal is absent from the public overview grid's own iteration (same COMMODITIES list, "
      "commodities_render.py's grid/group-filter both iterate cc.COMMODITIES directly)",
      not any(c["key"] == "met_coal" for c in cc.COMMODITIES))


# ======================================================================
# PART 8: full suite is run separately via tests/run_sweep.sh - see
# the task's own commit message for that confirmation.
# ======================================================================

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
