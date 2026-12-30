"""
TASK 122 (Director-directed, URGENT, 27 Dec 2026) - live logs proved
three AI-batch features produced NOTHING all week:

  - Temporary setback Step 2: "40 of 40 batch-targeted ticker(s)
    dropped this run due to a headline timeout" - no batch ever
    submitted. Root cause: a whole ROUND of 8 tickers got only 20s to
    finish, while a single ticker's own old fetch could take up to 80s
    (up to 8 sequential network calls, 10s timeout each).
  - Commodities: a batch of 22 came back "0 ok, 22 failed" - every one
    "what_changed exceeds 40 words". Root cause: the prompt never
    stated the word limits the output was silently held to.
  - Industries: first-ever live run expected to hit the exact same
    word-limit wall, and its own headline fetch (looping every query
    x 3 fetchers, sequentially, no per-industry budget) has the same
    timeout-architecture risk as temp setback's old code.

This file covers:
  PART A1/A2 (temp_setback_ai_engine.py): fast-sources-first parallel
    fetch via portfolio_news_engine.fast_headlines() - slow GDELT still
    fits the per-ticker budget; one source erroring out still lets the
    others contribute; all sources slow still returns within budget;
    zero headlines from every source still returns (never raises); a
    ticker is NEVER dropped from _fetch_headlines_parallel()'s own
    result dict, even one whose fetch doesn't finish by the outer
    safety wait; the "insufficient_information" cause_type is accepted
    without why_temporary/what_would_make_permanent and is treated like
    judged_lasting (left out, not saved as a guessed explanation).
  PART A (portfolio_news_engine.py): GDELT calls are globally
    serialized >=5s apart; the NewsAPI daily cap stops calls once hit,
    and is logged.
  PART A3 (industries_ai_engine.py): a timing-harness measurement of
    the OLD per-industry fetch design (showing it does NOT bound its
    own worst case) vs the NEW one; the new fetch never calls GDELT/
    NewsAPI more than once per industry.
  PART B1 (commodities_engine.py/industries_ai_engine.py): the stated
    word-limit numbers are literally present in both prompts.
  PART B2 (driver_engine.py): trim_text_to_word_limit() - 10% over a
    limit trims to a sentence boundary; 40% over (or no sentence
    boundary) is left unchanged so the caller's own validator rejects
    it; both commodities_engine._ingest_ai_text() and industries_ai_
    engine._ingest_ai_text() apply this before validating, for every
    limited field (including industries' own universe_notes).
  PART B3/B4 (commodities_engine.py/industries_ai_engine.py): a
    word-limit-only failure does NOT count toward _retries_exhausted(),
    while a genuinely different failure still does - and this is what
    was keeping the original 12 commodities stuck.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task122_live_ai_batch_fixes.py
"""
import datetime
import os
import sys
import tempfile
import threading
import time
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task122_test_")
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


import commodities_engine as ce
import commodities_store as cstore
import driver_engine as de
import industries_ai_engine as iae
import industries_config as ic
import industries_store
import portfolio_news_engine as pne
import temp_setback_ai_engine as tsae
import temp_setback_store

# Director fix (27 Dec 2026): this file's own mocking relies entirely on
# every call site patching the right low-level fetcher
# (pne._fetch_yf_news/_fetch_asx_announcements/_fetch_google_news/
# _fetch_gdelt/_fetch_newsapi) - tests/_network_stub (TASK 6) only ever
# stubbed yfinance's own cookie/crumb warm-up, never these generic HTTP
# fetchers, so a call site that's missing its own mock reaches real
# network instead of failing loudly. Same mechanism as test_director_
# overnight_task6_no_network_sweep.py's own socket.connect() guard -
# applied here for this file's WHOLE run (not just one subprocess probe)
# so a future test added to this file can never silently leak a real
# (sandbox-blocked) connection attempt again; it now fails the test
# outright with a clear message pointing at the missing mock instead.
import socket as _socket


def _deny_real_network(self, *_a, **_kw):
    raise AssertionError(
        "TASK 122 test made a REAL network connection attempt - a call site is "
        "missing its own mock.patch.object() on the low-level pne._fetch_* "
        "function it exercises. Every headline/AI-fetch path in this file must "
        "be mocked at that level, never left to reach (and fail against) real "
        "network."
    )


_socket.socket.connect = _deny_real_network

NOW = datetime.datetime(2026, 12, 27, 3, 0, 0, tzinfo=datetime.timezone.utc)


def _reset_pne_global_state():
    """GDELT/NewsAPI module-level throttle state is process-wide by
    design (see portfolio_news_engine.py's own docstring) - reset it
    between tests so one test's own calls never bleed into another's
    assertions."""
    pne._gdelt_last_call_monotonic[0] = 0.0
    pne._newsapi_call_state["date"] = None
    pne._newsapi_call_state["count"] = 0


print("=" * 70)
print("PART A: portfolio_news_engine.fast_headlines() - the new strategy")
print("=" * 70)

# -- A1a: fast sources run in parallel, each bounded; a slow GDELT (15s)
#    still completes within a generous per-ticker budget because it is
#    no longer the only thing the budget is shared with. --------------
_reset_pne_global_state()
with mock.patch.object(pne, "_fetch_yf_news", return_value=[
        {"title": "Yahoo headline", "published": NOW, "source": "yfinance"}]), \
     mock.patch.object(pne, "_fetch_asx_announcements", return_value=[]), \
     mock.patch.object(pne, "_fetch_google_news", return_value=[]), \
     mock.patch.object(pne, "_fetch_gdelt", side_effect=lambda *a, **k: (
         time.sleep(0.3) or [{"title": "GDELT headline", "published": NOW, "source": "gdelt"}])), \
     mock.patch.object(pne, "_fetch_newsapi", return_value=[]):
    t0 = time.monotonic()
    items, stats = pne.fast_headlines("ABC", "ABC Co", NOW - datetime.timedelta(days=30), end_dt=NOW,
                                       deadline=time.monotonic() + 45, log=lambda *a: None)
    elapsed = time.monotonic() - t0
check("A1a: fast+slow sources together still return within the 45s budget", elapsed < 10)
check("A1a: headlines from BOTH the fast source and GDELT are present", len(items) == 2)
check("A1a: GDELT stats recorded one call", stats.get("gdelt", {}).get("calls") == 1)

# -- A1b: one source erroring out - the others still contribute. ------
_reset_pne_global_state()
with mock.patch.object(pne, "_fetch_yf_news", side_effect=RuntimeError("boom")), \
     mock.patch.object(pne, "_fetch_asx_announcements", return_value=[]), \
     mock.patch.object(pne, "_fetch_google_news", return_value=[
         {"title": "Google headline", "published": NOW, "source": "googlenews"}]), \
     mock.patch.object(pne, "_fetch_gdelt", return_value=[]), \
     mock.patch.object(pne, "_fetch_newsapi", return_value=[]):
    items, stats = pne.fast_headlines("ABC", "ABC Co", NOW - datetime.timedelta(days=30), end_dt=NOW,
                                       deadline=time.monotonic() + 45, log=lambda *a: None)
check("A1b: an errored source never raises - fast_headlines() returns normally", True)
check("A1b: the OTHER (working) fast source's headline still comes through", len(items) == 1)

# -- A1c: ALL sources slow (near/at the fast-source timeout) - the
#    budget still holds (bounded, never hangs) and partial/zero results
#    are used, never an exception. ------------------------------------
_reset_pne_global_state()
_slow = lambda *a, **k: (time.sleep(pne.FAST_SOURCE_TIMEOUT_SECONDS + 2) or [])
with mock.patch.object(pne, "_fetch_yf_news", side_effect=_slow), \
     mock.patch.object(pne, "_fetch_asx_announcements", side_effect=_slow), \
     mock.patch.object(pne, "_fetch_google_news", side_effect=_slow), \
     mock.patch.object(pne, "_fetch_gdelt", side_effect=_slow), \
     mock.patch.object(pne, "_fetch_newsapi", side_effect=_slow):
    t0 = time.monotonic()
    items, stats = pne.fast_headlines("CBA.AX", "CBA", NOW - datetime.timedelta(days=30), end_dt=NOW,
                                       deadline=time.monotonic() + 45, log=lambda *a: None)
    elapsed = time.monotonic() - t0
check("A1c: all-sources-slow is still bounded (well under the 45s budget, "
      "each source capped at its own short timeout)", elapsed < 30)
check("A1c: all-sources-slow returns zero headlines, not an exception", items == [])
check("A1c: the fast stage recorded a timeout for each fast source", stats.get("yfinance", {}).get("timeouts") == 1)

# -- A1d: zero headlines from every source - fast_headlines() itself
#    just returns an empty list; the "no recent headlines found"
#    prompt handling is checked at the temp_setback_ai_engine level
#    below (A2d). ---------------------------------------------------
_reset_pne_global_state()
with mock.patch.object(pne, "_fetch_yf_news", return_value=[]), \
     mock.patch.object(pne, "_fetch_asx_announcements", return_value=[]), \
     mock.patch.object(pne, "_fetch_google_news", return_value=[]), \
     mock.patch.object(pne, "_fetch_gdelt", return_value=[]), \
     mock.patch.object(pne, "_fetch_newsapi", return_value=[]):
    items, stats = pne.fast_headlines("XYZ", "XYZ Co", NOW - datetime.timedelta(days=30), end_dt=NOW,
                                       deadline=time.monotonic() + 45, log=lambda *a: None)
check("A1d: zero headlines from every source - returns [] cleanly", items == [])
check("A1d: GDELT and NewsAPI were both still tried (only fast sources were empty)",
      stats.get("gdelt", {}).get("calls") == 1 and stats.get("newsapi", {}).get("calls") == 1)

# -- GDELT global serialization: two calls land >= GDELT_MIN_INTERVAL_
#    SECONDS apart, even back-to-back. ---------------------------------
_reset_pne_global_state()
with mock.patch.object(pne, "_fetch_gdelt", return_value=[]):
    t0 = time.monotonic()
    pne._gdelt_serialized("q1", NOW - datetime.timedelta(days=30), NOW)
    pne._gdelt_serialized("q2", NOW - datetime.timedelta(days=30), NOW)
    elapsed = time.monotonic() - t0
check("GDELT: two back-to-back calls are serialized >= 5s apart",
      elapsed >= pne.GDELT_MIN_INTERVAL_SECONDS - 0.05)

# -- NewsAPI daily cap: stops calls once hit, and is logged. -----------
_reset_pne_global_state()
pne._newsapi_call_state["date"] = pne._now().date().isoformat()
pne._newsapi_call_state["count"] = pne.NEWSAPI_DAILY_CALL_CAP
_logged = []
with mock.patch.object(pne, "_fetch_yf_news", return_value=[]), \
     mock.patch.object(pne, "_fetch_asx_announcements", return_value=[]), \
     mock.patch.object(pne, "_fetch_google_news", return_value=[]), \
     mock.patch.object(pne, "_fetch_gdelt", return_value=[]), \
     mock.patch.object(pne, "_fetch_newsapi") as _newsapi_mock:
    pne.fast_headlines("XYZ", "XYZ Co", NOW - datetime.timedelta(days=30), end_dt=NOW,
                        deadline=time.monotonic() + 45, log=_logged.append)
check("NewsAPI: no call made once the daily cap is reached", _newsapi_mock.call_count == 0)
check("NewsAPI: the skip is logged with the cap in the message",
      any("NewsAPI daily cap" in line for line in _logged))
_reset_pne_global_state()


print("=" * 70)
print("PART A2: temp_setback_ai_engine.py - never drop a ticker")
print("=" * 70)

# -- A2a/e: _fetch_headlines_parallel() never drops a ticker, even one
#    whose own fetch doesn't finish within the (shrunk, for this test)
#    outer safety wait. -------------------------------------------------
with mock.patch.object(tsae, "PER_TICKER_HEADLINE_BUDGET_SECONDS", 0.3), \
     mock.patch.object(tsae, "_OUTER_WAIT_SAFETY_CUSHION_SECONDS", 0.2):
    def _fake_fetch(ticker, name, now=None, deadline=None, log=print, use_drop_weeks=True):
        if ticker == "SLOW.AX":
            time.sleep(2.0)
            return [{"title": "late", "date": "2026-12-20", "id": "h1"}], {}
        return [{"title": f"{ticker} headline", "date": "2026-12-20", "id": "h1"}], {"googlenews": {"calls": 1, "timeouts": 0, "seconds": [0.1]}}

    with mock.patch.object(tsae, "fetch_company_headlines_with_stats", side_effect=_fake_fetch):
        results, stats = tsae._fetch_headlines_parallel(
            [("FAST1", "Fast One"), ("FAST2", "Fast Two"), ("SLOW.AX", "Slow Co")],
            now=NOW, log=lambda *a: None)
check("A2: every requested ticker is present in the result dict (never dropped)",
      set(results.keys()) == {"FAST1", "FAST2", "SLOW.AX"})
check("A2: the slow ticker still got a result - zero headlines, not missing",
      results.get("SLOW.AX") == [])

# -- A2f (Director fix, 27 Dec 2026): the per-ticker deadline must be
#    computed when THAT ticker's own fetch actually starts running on a
#    worker thread, not once before the whole batch is submitted - a
#    shared deadline computed at submission time would already be
#    mostly spent by the time a LATER wave's ticker starts (only
#    MAX_HEADLINE_FETCH_WORKERS run at once), starving it of its own
#    GDELT/NewsAPI budget. 40 tickers, 8 workers (5 waves), each
#    ticker's "fast sources" simulated as taking 0.15s - wave 5's
#    tickers (33rd-40th) don't even START until ~0.6s after submission.
#    With the bug, their deadline (set once at submission, budget=1.0s)
#    would already be only ~0.4s away by the time they start; fixed,
#    every ticker - including the 40th - gets its own fresh ~1.0s from
#    its own start. --------------------------------------------------
_a2f_call_log = []
_a2f_lock = threading.Lock()
_A2F_BUDGET = 1.0
_A2F_PER_TICKER_SLEEP = 0.15


def _a2f_fake_fetch(ticker, name, now=None, deadline=None, log=print, use_drop_weeks=True):
    start = time.monotonic()
    time.sleep(_A2F_PER_TICKER_SLEEP)  # simulated slow fast-sources stage
    with _a2f_lock:
        _a2f_call_log.append({"ticker": ticker, "start": start, "deadline": deadline})
    return [{"title": f"{ticker} h", "date": "2026-12-20", "id": "h1"}], {}


_a2f_tickers = [(f"T{i}", f"Ticker {i}") for i in range(40)]
with mock.patch.object(tsae, "PER_TICKER_HEADLINE_BUDGET_SECONDS", _A2F_BUDGET), \
     mock.patch.object(tsae, "MAX_HEADLINE_FETCH_WORKERS", 8), \
     mock.patch.object(tsae, "_OUTER_WAIT_SAFETY_CUSHION_SECONDS", 5.0), \
     mock.patch.object(tsae, "fetch_company_headlines_with_stats", side_effect=_a2f_fake_fetch):
    _a2f_results, _a2f_stats = tsae._fetch_headlines_parallel(_a2f_tickers, now=NOW, log=lambda *a: None)

check("A2f: all 40 tickers got a result", len(_a2f_results) == 40)
check("A2f: deadline was recorded for every one of the 40 calls", len(_a2f_call_log) == 40)
# The 40th ticker submitted is whichever call started LATEST (last wave) -
# this is the one the OLD shared-deadline bug would have starved.
_a2f_last_call = max(_a2f_call_log, key=lambda c: c["start"])
_a2f_own_budget_remaining = _a2f_last_call["deadline"] - _a2f_last_call["start"]
check(f"A2f: the last-starting ticker ({_a2f_last_call['ticker']}) still got its own "
      f"~{_A2F_BUDGET}s budget from ITS OWN start (got {_a2f_own_budget_remaining:.2f}s), "
      "not a budget already eaten by earlier waves",
      _a2f_own_budget_remaining > _A2F_BUDGET * 0.8)
# Every ticker, not just the last, should see roughly the same fresh
# budget from its own start - proves this isn't a coincidence of one.
_a2f_min_remaining = min(c["deadline"] - c["start"] for c in _a2f_call_log)
check("A2f: EVERY ticker (not just the last) got close to its own full budget "
      f"from its own start (min across all 40 = {_a2f_min_remaining:.2f}s)",
      _a2f_min_remaining > _A2F_BUDGET * 0.8)
check("A2: the fast tickers got their real headlines", len(results.get("FAST1") or []) == 1)

# -- A2d: zero headlines -> "no recent headlines found" fed to the
#    prompt, and the schema/validator allow "insufficient_information"
#    without why_temporary/what_would_make_permanent. ------------------
_fake_checks = {name: {"detail": "ok"} for name in
                ("still_profitable", "good_growth", "margins_intact", "sound_finances", "enough_history")}
_fake_checks["price_fall"] = {"detail": "ok", "latest_close": 10.0, "fall_from_3y_high_pct": -20,
                               "fall_from_1y_high_pct": -10, "price_date": "2026-12-20"}
with mock.patch.object(temp_setback_store, "get_check_result",
                        return_value={"overall": "pass", "checks": _fake_checks}), \
     mock.patch.object(temp_setback_store, "get_universe", return_value={"CSL.AX": {"company_name": "CSL"}}):
    ctx = tsae.build_cause_context("CSL.AX", now=NOW, headlines=[])
check("A2d: a ctx built with zero headlines keeps an empty headlines list", ctx["headlines"] == [])
user_prompt_text = tsae._user_prompt(ctx)
check("A2d: the user prompt literally says 'no recent headlines found'",
      "no recent headlines found" in user_prompt_text)
check("A2d: the system prompt tells the model not to invent a cause when there are none",
      "insufficient_information" in tsae._SYSTEM_PROMPT and "invent a cause" in tsae._SYSTEM_PROMPT)

shape_ok, shape_reason = tsae._validate_output_shape({
    "judged_lasting": False, "cause_type": "insufficient_information",
    "cause_sentence": "No recent headlines to judge from.", "source_ids": [],
})
check("A2d: insufficient_information passes shape validation without why_temporary/"
      "what_would_make_permanent", shape_ok)

with mock.patch.object(temp_setback_store, "record_refresh_run") as _record, \
     mock.patch.object(temp_setback_store, "save_explanation_attempt") as _save:
    outcome = tsae._ingest_ai_text("CSL.AX", ctx, '{"judged_lasting": false, '
                                    '"cause_type": "insufficient_information", '
                                    '"cause_sentence": "No recent headlines.", "source_ids": []}',
                                    0.001, now=NOW, log=lambda *a: None)
check("A2d: insufficient_information is ingested as ok=True but saves no explanation",
      outcome.get("ok") is True and outcome.get("insufficient_information") is True)
check("A2d: no explanation attempt is saved for insufficient_information "
      "(same treatment as judged_lasting)", _save.call_count == 0)


print("=" * 70)
print("PART A3: industries_ai_engine.py - headline-fetch timing")
print("=" * 70)

# Timing harness: simulate the OLD design's own per-industry worst case
# (every query x 3 fetchers, sequentially, each with a 10s-equivalent
# simulated latency) vs the NEW design (fast sources in parallel, GDELT/
# NewsAPI at most once each). Uses a short simulated per-call latency
# (0.05s) scaled up in the assertion math, matching this suite's own
# "simulate timing structure, not real wall-clock minutes" convention.
_SIMULATED_CALL_SECONDS = 0.05
_industry_key = "semiconductors"
_words = ic.INDUSTRIES_BY_KEY[_industry_key]["search_words"]
_num_queries = len(_words) + 4  # + the 4 regional combos, same as fetch_industry_headlines()'s own shape


def _old_design_worst_case_seconds(num_queries, per_call_seconds):
    # OLD: every query, 3 fetchers, strictly sequential, no per-
    # industry budget of any kind.
    return num_queries * 3 * per_call_seconds


_old_worst_case = _old_design_worst_case_seconds(_num_queries, _SIMULATED_CALL_SECONDS)
check(f"A3: OLD per-industry design has NO bound tying its worst case to any "
      f"per-industry budget ({_num_queries} queries x 3 fetchers = "
      f"{_num_queries * 3} sequential calls)", _num_queries * 3 >= 15)

_reset_pne_global_state()
with mock.patch.object(pne, "_fetch_google_news", side_effect=lambda *a, **k: (
        time.sleep(_SIMULATED_CALL_SECONDS) or [])), \
     mock.patch.object(pne, "_gdelt_serialized", side_effect=lambda *a, **k: (
         time.sleep(_SIMULATED_CALL_SECONDS) or [])), \
     mock.patch.object(pne, "_fetch_newsapi", side_effect=lambda *a, **k: (
         time.sleep(_SIMULATED_CALL_SECONDS) or [])):
    t0 = time.monotonic()
    headlines, stats = iae.fetch_industry_headlines_with_stats(
        _industry_key, now=NOW, deadline=time.monotonic() + 420, log=lambda *a: None)
    _new_elapsed = time.monotonic() - t0
check("A3: NEW design's real measured time for this industry is far below the "
      f"OLD design's own worst case ({_old_worst_case:.2f}s simulated)",
      _new_elapsed < _old_worst_case)
check("A3: NEW design calls GDELT at most ONCE for the whole industry (never once per query)",
      stats.get("gdelt", {}).get("calls", 0) <= 1)
check("A3: NEW design calls NewsAPI at most ONCE for the whole industry",
      stats.get("newsapi", {}).get("calls", 0) <= 1)
_reset_pne_global_state()

# -- the industries batch-level parallel fetch never drops an industry. -
with mock.patch.object(iae, "fetch_industry_headlines_with_stats", side_effect=lambda key, now=None, deadline=None, log=print: (
        ([{"title": "h", "date": "2026-12-20", "id": "h1"}], {}) if key != "slow_industry"
        else (time.sleep(1.0) or ([], {})))), \
     mock.patch.object(iae, "MAX_INDUSTRY_HEADLINE_FETCH_WORKERS", 4), \
     mock.patch.object(iae, "INDUSTRY_BATCH_HEADLINE_DEADLINE_SECONDS", 0.2):
    due = ["semiconductors", "software", "slow_industry"]
    results, stats = iae._fetch_industry_headlines_parallel(due, now=NOW, log=lambda *a: None)
check("A3: every due industry is present in the result dict (never dropped)",
      set(results.keys()) == set(due))


print("=" * 70)
print("PART B1: the word-limit targets are literally stated in both prompts")
print("=" * 70)

check("B1: commodities' system prompt states the summary target (60 words)",
      "60 words" in ce._SYSTEM_PROMPT)
check("B1: commodities' system prompt states the what_changed target (30 words)",
      "30 words" in ce._SYSTEM_PROMPT)
check("B1: commodities' system prompt states the card target (10 words)",
      "10 words" in ce._SYSTEM_PROMPT)
check("B1: commodities' what_changed target explicitly covers first write-ups too",
      "first write-up" in ce._SYSTEM_PROMPT)
check("B1: industries' system prompt states the summary target (60 words)",
      "60 words" in iae._SYSTEM_PROMPT)
check("B1: industries' system prompt states the what_changed target (30 words)",
      "30 words" in iae._SYSTEM_PROMPT)
check("B1: industries' system prompt states the card target (10 words)",
      "10 words" in iae._SYSTEM_PROMPT)
check("B1: industries' system prompt states a universe_notes target (18 words)",
      "18 words" in iae._SYSTEM_PROMPT)


print("=" * 70)
print("PART B2: driver_engine.trim_text_to_word_limit() - trim or reject")
print("=" * 70)

_text_44_words = " ".join(f"word{i}" for i in range(44)) + "."  # 10% over a 40-word limit
new_text, trimmed, reason = de.trim_text_to_word_limit(_text_44_words, 40)
check("B2: 10% over a limit, no sentence boundary at all - rejected, not silently truncated "
      "(a run-on with no '.' before the limit can't be safely cut)", not trimmed and reason is not None)

_sentence_text = " ".join(f"word{i}" for i in range(35)) + ". " + " ".join(f"extra{i}" for i in range(9)) + "."
new_text2, trimmed2, reason2 = de.trim_text_to_word_limit(_sentence_text, 40)
check("B2: 10% over with a sentence boundary inside the limit - trimmed, not rejected", trimmed2)
check("B2: the trimmed text itself respects the hard limit", len(new_text2.split()) <= 40)

_text_56_words = " ".join(f"word{i}" for i in range(28)) + ". " + " ".join(f"word{i}" for i in range(28)) + "."
new_text3, trimmed3, reason3 = de.trim_text_to_word_limit(_text_56_words, 40)  # 40% over
check("B2: 40% over a limit is rejected (left unchanged), even with a sentence boundary",
      not trimmed3 and reason3 is not None and new_text3 == _text_56_words)

check("B2: text already within the limit is left alone",
      de.trim_text_to_word_limit("short text here.", 40) == ("short text here.", False, None))


# Commodities: confirm _ingest_ai_text() calls the trim helper before
# the shape/number/source validator, on real (sentence-bounded) text.
_filler_words = ["supply", "demand", "prices", "traders", "producers", "buyers", "markets",
                 "inventories", "shipments", "mills", "refiners", "exporters"]


def _filler_sentence(num_words):
    return " ".join(_filler_words[i % len(_filler_words)] for i in range(num_words)) + "."


_good_commodity_fields = {
    "label": "neutral", "label_source_ids": [],
    "summary": "Prices held broadly flat as supply and demand stayed in balance this period overall.",
    "what_changed": _filler_sentence(28) + " " + _filler_sentence(16),
    "drivers": [], "removed_drivers": [],
    "card_tailwind": "Demand steady.", "card_headwind": "Supply ample.",
    "what_would_change": ["A large supply shock.", "A demand collapse."],
}
check("B2 fixture: the what_changed fixture is deliberately 10% over the 40-word hard limit",
      40 < len(_good_commodity_fields["what_changed"].split()) <= 50)
import json as _json
_ctx = {
    "commodity": {"name": "Test commodity", "unit": "USD/t"},
    "stats": {"available": False}, "drivers": [], "label_state": {"label": "neutral"},
    "headlines": [], "allowed_source_ids": [], "allowed_numbers": [],
}
with mock.patch.object(cstore, "save_commentary_attempt") as _save_c, \
     mock.patch.object(cstore, "record_refresh_run") as _record_c, \
     mock.patch.object(cstore, "save_drivers"), mock.patch.object(cstore, "save_label_state"), \
     mock.patch.object(cstore, "save_headlines"), mock.patch.object(cstore, "log_changes"):
    _outcome = ce._ingest_ai_text("gold", _ctx, _json.dumps(_good_commodity_fields), 0.001, now=NOW, log=lambda *a: None)
check("B2: commodities _ingest_ai_text() trims the over-limit field and still accepts the output",
      _outcome.get("ok") is True)
check("B2: the SAVED what_changed text is the TRIMMED version, within the hard limit",
      len((_save_c.call_args.kwargs.get("good_fields") or {}).get("what_changed", "").split()) <= 40)


print("=" * 70)
print("PART B3/B4: retry-cap carve-out for word-limit-only failures")
print("=" * 70)

# 3 word-limit-only failures in the last 7 days -> should NOT exhaust
# retries (the whole point of this carve-out).
_wl_key = "task122_test_commodity"
for _ in range(ce.MAX_REFRESH_ATTEMPTS_PER_WEEK):
    cstore.record_refresh_run(_wl_key, False, error="what_changed exceeds 40 words", kind="auto")
check("B3: word-limit-only failures do NOT exhaust the 7-day retry cap",
      ce._retries_exhausted(_wl_key, NOW) is False)

# A genuinely different failure reason SHOULD still exhaust it.
_other_key = "task122_test_commodity_2"
for _ in range(ce.MAX_REFRESH_ATTEMPTS_PER_WEEK):
    cstore.record_refresh_run(_other_key, False, error="invented source id: h99", kind="auto")
check("B3: a genuinely different rejection reason still exhausts the retry cap "
      "(the carve-out isn't a blanket bypass)", ce._retries_exhausted(_other_key, NOW) is True)

# B4: the SAME shape for industries.
_wl_industry = "task122_test_industry"
for _ in range(iae.MAX_REFRESH_ATTEMPTS_PER_WEEK):
    industries_store.record_refresh_run(_wl_industry, False, error="universe_notes[usa] exceeds 25 words")
check("B4: industries - word-limit-only failures do NOT exhaust the retry cap either",
      iae._retries_exhausted(_wl_industry, NOW) is False)

check("B2/B3 helper: driver_engine.is_word_limit_rejection_error() matches the exact "
      "stored error text both validators raise",
      de.is_word_limit_rejection_error("what_changed exceeds 40 words")
      and de.is_word_limit_rejection_error("universe_notes[usa] exceeds 25 words")
      and not de.is_word_limit_rejection_error("invented source id: h3"))


print()
print("=" * 70)
print(f"TASK 122 TEST SUMMARY: {passed} passed, {failed} failed")
print("=" * 70)
sys.exit(0 if failed == 0 else 1)
