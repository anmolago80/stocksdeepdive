"""
TASK 107 final round (Director-directed): bringing TASK 105B's
driver_engine fixes into Industries' own AI pipeline (industries_ai_
engine.py) - the number check, per-failure logging, max_tokens 3000,
the retry cap, and INDUSTRIES_AI_LIVE actually stopping scheduled AI
calls (not just hiding already-saved text, industries_render.py's own
separate concern).

Uses a temp RAILWAY_VOLUME_MOUNT_PATH (industries_store.py's own
convention) - no network access; the Anthropic/news calls are mocked.

Covers:
  - build_explanation_context()'s allowed_numbers now comes from the
    shared driver_engine.allowed_numbers_from_prompt() (every number
    already in the full prompt, not a hand-picked subset) - a
    thousands-separated headline figure passes, an invented number
    still fails.
  - max_tokens is 3000 at both the synchronous and batch call sites.
  - ai_live() reads INDUSTRIES_AI_LIVE live via os.environ.get();
    submit_industries_batch() is gated by it, run_industry_refresh()
    is not.
  - MAX_REFRESH_ATTEMPTS_PER_WEEK caps retries of a failed refresh to
    3 attempts in a trailing 7-day window; a successful run is
    unaffected.
  - _ingest_ai_text() logs every rejection with its reason.

Run: python3 tests/test_director_task107_final_round.py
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
os.environ.pop("INDUSTRIES_AI_LIVE", None)

import driver_engine
import industries_store
import industries_ai_engine as iae
import industries_config as ic

importlib.reload(industries_store)
importlib.reload(iae)

NOW = datetime.datetime(2026, 12, 26, 12, 0, tzinfo=datetime.timezone.utc)


def _save_label(industry_key, universe, label, pct_change=12500.0, days_ago=0):
    industries_store.save_industry_result(
        industry_key, universe, {"label": label, "reason": None, "start_date": "2026-01-01",
                                  "approx": False, "weeks": 10,
                                  "pct_change_since_began": pct_change, "n_companies": 5, "events": []},
        pct_uptrend=50.0, now=(NOW - datetime.timedelta(days=days_ago)).isoformat(),
    )


# ======================================================================
# PART 1: build_explanation_context()'s number check now uses the
# shared driver_engine.allowed_numbers_from_prompt() helper.
# ======================================================================
print("PART 1: number check via driver_engine.allowed_numbers_from_prompt()")

_save_label("banks", "australia", "Long bull")
with mock.patch.object(
    iae, "fetch_industry_headlines",
    return_value=[{"id": "h1", "title": "Regulators flagged 12,500 new mortgages in the quarter",
                    "date": "2026-12-10", "link": None, "source": "x"}],
):
    ctx = iae.build_explanation_context("banks", now=NOW)

check("[1a] ctx is built", ctx is not None)
check("[1b] allowed_numbers includes the headline's thousands-comma figure (12500)",
      any(abs(n - 12500.0) < 0.01 for n in ctx["allowed_numbers"]))
check("[1c] allowed_numbers includes the per-universe pct_change_since_began figure",
      any(abs(n - 12500.0) < 0.01 for n in ctx["allowed_numbers"]))

ok, bad_num = driver_engine.validate_no_invented_numbers(
    {"summary": "Mortgage volume rose to 12,500 units, per regulators.", "what_changed": "x",
     "card_tailwind": "x", "card_headwind": "x", "drivers": [], "removed_drivers": []},
    ctx["allowed_numbers"])
check("[2a] a well-formed sentence using the headline's own 12,500 figure passes", ok)

ok, bad_num = driver_engine.validate_no_invented_numbers(
    {"summary": "Mortgage volume rose to 99,900 units, per regulators.", "what_changed": "x",
     "card_tailwind": "x", "card_headwind": "x", "drivers": [], "removed_drivers": []},
    ctx["allowed_numbers"])
check("[2b] an invented 99,900 figure is still rejected", not ok and bad_num.startswith("99900")
      # TASK 124 PART F (Director-directed, urgent, 27 Dec 2026): the
      # rejection reason is now "<number> (in: \"<sentence>\")", not a
      # bare number, so the next rejection can be judged without
      # re-running the batch to find it - the number is still the
      # exact first thing in the string.
      and "Mortgage volume rose to 99,900 units" in bad_num)


# ======================================================================
# PART 2: max_tokens raised to 3000.
# ======================================================================
print("PART 2: max_tokens 1400 -> 3000")

with mock.patch.object(iae.ai_client, "ask", return_value={"ok": False, "error": "x"}) as mock_ask, \
     mock.patch.object(iae.ai_client, "estimate_cost_usd", return_value=0.0), \
     mock.patch.object(iae, "under_monthly_cap", return_value=True), \
     mock.patch.object(iae, "build_explanation_context", return_value={
         "industry": ic.INDUSTRIES_BY_KEY["banks"], "labels_by_universe": {"australia": {"label": "Long bull"}},
         "drivers": [], "headlines": [], "allowed_numbers": [], "allowed_source_ids": [],
         "starting_notes": None}):
    iae.run_industry_refresh("banks", now=NOW, log=lambda *a: None)
check("[3a] run_industry_refresh()'s synchronous call uses max_tokens=3000",
      mock_ask.call_args.kwargs.get("max_tokens") == 3000)

batch_params = iae._batch_request_params({
    "industry": ic.INDUSTRIES_BY_KEY["banks"], "labels_by_universe": {}, "drivers": [],
    "headlines": [], "allowed_numbers": [], "allowed_source_ids": [], "starting_notes": None})
check("[3b] _batch_request_params() uses max_tokens=3000", batch_params["max_tokens"] == 3000)


# ======================================================================
# PART 3: ai_live() / INDUSTRIES_AI_LIVE gates the scheduled batch
# path only, read live (not cached at import).
# ======================================================================
print("PART 3: INDUSTRIES_AI_LIVE actually stops scheduled AI calls")

os.environ.pop("INDUSTRIES_AI_LIVE", None)
check("[4a] ai_live() is False when INDUSTRIES_AI_LIVE is unset", iae.ai_live() is False)
os.environ["INDUSTRIES_AI_LIVE"] = "0"
check("[4b] ai_live() is False when INDUSTRIES_AI_LIVE=0", iae.ai_live() is False)
os.environ["INDUSTRIES_AI_LIVE"] = "1"
check("[4c] ai_live() is True when INDUSTRIES_AI_LIVE=1 (read live, not cached)", iae.ai_live() is True)
os.environ.pop("INDUSTRIES_AI_LIVE", None)

logs = []
with mock.patch.object(iae, "ai_live", return_value=False):
    result = iae.submit_industries_batch(now=NOW, log=logs.append)
check("[4d] submit_industries_batch() returns None when ai_live() is False", result is None)
check("[4e] submit_industries_batch() logs why it skipped", any("INDUSTRIES_AI_LIVE" in m for m in logs))

with mock.patch.object(iae.ai_client, "ask", return_value={"ok": False, "error": "x"}), \
     mock.patch.object(iae.ai_client, "estimate_cost_usd", return_value=0.0), \
     mock.patch.object(iae, "under_monthly_cap", return_value=True), \
     mock.patch.object(iae, "ai_live", return_value=False), \
     mock.patch.object(iae, "build_explanation_context", return_value={
         "industry": ic.INDUSTRIES_BY_KEY["banks"], "labels_by_universe": {"australia": {"label": "Long bull"}},
         "drivers": [], "headlines": [], "allowed_numbers": [], "allowed_source_ids": [],
         "starting_notes": None}):
    out = iae.run_industry_refresh("banks", now=NOW, log=lambda *a: None)
check("[4f] run_industry_refresh() (the Admin Dashboard's own test button) is unaffected by ai_live()=False",
      out.get("error") == "x")


# ======================================================================
# PART 4: MAX_REFRESH_ATTEMPTS_PER_WEEK retry cap.
# ======================================================================
print("PART 4: retry cap - MAX_REFRESH_ATTEMPTS_PER_WEEK")

_TMP2 = tempfile.mkdtemp()
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = _TMP2
importlib.reload(industries_store)
importlib.reload(iae)

_save_label("payments", "australia", "Long bull")
check("[5a] due with no refresh history at all", iae.refresh_due("payments", now=NOW) is True)

with mock.patch.object(industries_store, "_now_iso", return_value=NOW.isoformat()):
    industries_store.record_refresh_run("payments", False, error="e1")
check("[5b] still due after 1 failed attempt (1 of 3 used)", iae.refresh_due("payments", now=NOW) is True)

with mock.patch.object(industries_store, "_now_iso", return_value=NOW.isoformat()):
    industries_store.record_refresh_run("payments", False, error="e2")
check("[5c] still due after 2 failed attempts (2 of 3 used)", iae.refresh_due("payments", now=NOW) is True)

with mock.patch.object(industries_store, "_now_iso", return_value=NOW.isoformat()):
    industries_store.record_refresh_run("payments", False, error="e3")
check("[5d] NOT due after 3 failed attempts in the trailing week (retries exhausted)",
      iae.refresh_due("payments", now=NOW) is False)
check("[5e] still not due a few hours later, same week",
      iae.refresh_due("payments", now=NOW + datetime.timedelta(hours=6)) is False)
check("[5f] due again once the oldest failed attempt ages out of the trailing 7-day window",
      iae.refresh_due("payments", now=NOW + datetime.timedelta(days=8)) is True)

# A SUCCESSFUL run is unaffected by the retry cap - the ordinary
# REFRESH_MIN_DAYS_BETWEEN weekly cooldown still applies on its own.
_save_label("shipping", "australia", "Long bull")
for _ in range(3):
    with mock.patch.object(industries_store, "_now_iso", return_value=NOW.isoformat()):
        industries_store.record_refresh_run("shipping", False, error="e")
check("[5g] shipping is exhausted after 3 failures, same as payments",
      iae.refresh_due("shipping", now=NOW) is False)
with mock.patch.object(industries_store, "_now_iso", return_value=NOW.isoformat()):
    industries_store.record_refresh_run("shipping", True, headlines_used=3, cost_usd=0.1, model="x")
check("[5h] a SUCCESSFUL run immediately after clears the retry-exhaustion gate "
      "(now governed by the normal weekly cooldown instead)",
      iae.refresh_due("shipping", now=NOW) is False)
check("[5i] ...and that successful run's own weekly cooldown lapses normally after 8 days",
      iae.refresh_due("shipping", now=NOW + datetime.timedelta(days=8)) is True)


# ======================================================================
# PART 5: _ingest_ai_text() logs every rejection.
# ======================================================================
print("PART 5: per-failure logging")

ctx = {"industry": ic.INDUSTRIES_BY_KEY["payments"], "labels_by_universe": {},
       "drivers": [], "headlines": [], "allowed_numbers": [], "allowed_source_ids": []}

logs = []
iae._ingest_ai_text("payments", ctx, "not json", 0.0, now=NOW, log=logs.append)
check("[6a] an invalid-JSON rejection is logged with the industry key and reason",
      any("payments" in m and "rejected" in m for m in logs))

logs = []
iae._ingest_ai_text("payments", ctx, "not json", 0.0, now=NOW, stop_reason="max_tokens", log=logs.append)
check("[6b] stop_reason=max_tokens is folded into the logged reason",
      any("max_tokens" in m for m in logs))

logs = []
iae._ingest_ai_text(
    "payments", ctx,
    '{"summary": "x", "what_changed": "x", "card_tailwind": "x", "card_headwind": "x", '
    '"drivers": [], "removed_drivers": [], "universe_notes": {}, '
    '"cycle_or_lasting": {"type": "cycle", "sentence": "x"}, "what_could_end": ["a", "b"]}',
    0.0, now=NOW, log=logs.append)
check("[6c] a valid ingest logs nothing", logs == [])


print(f"\nTASK 107 final round RESULTS: {passed} passed, {failed} failed")
if failed == 0:
    print("\nALL TASK 107 final round FIXTURES PASSED")
sys.exit(1 if failed else 0)
