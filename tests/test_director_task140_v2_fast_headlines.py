"""
TASK 140 (Director-directed, owner-approved, 1 Jan 2027) - V2 setback
headline fetch switches to the fast method, fixing every company
timing out.

Root cause (live logs, 1 Jan 01:46-01:47 UTC): "25 of 25 batch-
targeted ticker(s) dropped this run due to a headline timeout", CPRT
included, zero V2 results on its first nightly run. temp_setback_v2_
ai_engine.fetch_company_headlines() called portfolio_news_engine.
fetch_all_feeds_relevance_filtered() (TASK 127's own sequential path,
up to 8 fetchers ONE AFTER ANOTHER per ticker, ~10s timeout each)
inside _fetch_headlines_parallel()'s own 20s-per-round budget. V1's
own identical-shaped fetch that same night had 0 timeouts (it already
uses portfolio_news_engine.fast_headlines() - TASK 122's own fix).

Fix: fetch_company_headlines() now gets raw items via pne.fast_
headlines() (same call shape V1's own fetch_company_headlines_with_
stats() uses), then TASK 127's own relevance filter (pne.relevant_
headlines()) still applies, then the existing _dedupe_headlines().
Never raises; an empty result stays an empty list. fetch_all_feeds_
relevance_filtered() itself, and cyclical_gems_ai_engine.py's own use
of it, are untouched - this is the ONLY call site switched. New
fetch_company_headlines_with_stats() (mirroring V1's own split) lets
_fetch_headlines_parallel() aggregate and log one per-run per-source
summary line, reusing temp_setback_ai_engine.py's own _merge_source_
stats()/log_source_stats_summary() unchanged (no second copy).

HARD LOCKS (unchanged): Top 200 rules/scores/ranking/selection
untouched. Exit grade stays display-only, never sent to AI. No
variable changes. Workbook never committed. V1 (temp_setback_ai_
engine.py), cyclical gems and industries headline code unchanged.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task140_v2_fast_headlines.py
"""
import datetime
import os
import socket as _socket
import sys
import tempfile
import threading
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task140_test_")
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


import inspect

import portfolio_news_engine as pne
import temp_setback_ai_engine as tsae
import temp_setback_v2_ai_engine as v2ai


def _deny_real_network(self, *_a, **_kw):
    raise AssertionError(
        "TASK 140 test made a REAL network connection attempt - a call site is "
        "missing its own mock.patch.object() on the low-level pne._fetch_* "
        "function it exercises."
    )


_socket.socket.connect = _deny_real_network

NOW = datetime.datetime(2027, 1, 1, 3, 0, 0, tzinfo=datetime.timezone.utc)


def _reset_pne_global_state():
    pne._gdelt_last_call_monotonic[0] = 0.0
    pne._newsapi_call_state["date"] = None
    pne._newsapi_call_state["count"] = 0


def _mk(title, n=0):
    return {"title": title, "published": NOW, "link": None, "source": "x"}


print("=" * 70)
print("PART 1: fetch_company_headlines() now uses the fast strategy")
print("=" * 70)

_src1 = inspect.getsource(v2ai.fetch_company_headlines_with_stats)
check("[1a] fetch_company_headlines_with_stats() calls pne.fast_headlines()",
      "pne.fast_headlines(" in _src1)
check("[1b] fetch_company_headlines_with_stats() does NOT call the old sequential path",
      "pne.fetch_all_feeds_relevance_filtered(" not in _src1)
check("[1c] fetch_company_headlines_with_stats() still applies TASK 127's relevance filter",
      "pne.relevant_headlines(" in _src1)
check("[1d] fetch_company_headlines() itself is a thin wrapper delegating to the _with_stats version",
      "fetch_company_headlines_with_stats(" in inspect.getsource(v2ai.fetch_company_headlines))

_reset_pne_global_state()
with mock.patch.object(pne, "_fetch_yf_news", side_effect=lambda t: [_mk("CPRT wins auction contract", 1)]), \
     mock.patch.object(pne, "_fetch_google_news", side_effect=lambda q, region="US": [_mk("Copart reports earnings", 2)]), \
     mock.patch.object(pne, "_fetch_gdelt", side_effect=lambda *a, **k: (_ for _ in ()).throw(AssertionError("GDELT should not be called - fast sources already returned >=5"))), \
     mock.patch.object(pne, "_fetch_newsapi", side_effect=lambda *a, **k: (_ for _ in ()).throw(AssertionError("NewsAPI should not be called"))), \
     mock.patch.object(pne, "_fetch_asx_announcements", side_effect=lambda t: []):
    # 5+ headlines from fast sources alone - repeat yfinance fixture to
    # simulate a company with plenty of Yahoo news, so GDELT/NewsAPI are
    # never reached (tests PART 3 below covers the <5 case).
    with mock.patch.object(pne, "_fetch_yf_news",
                            side_effect=lambda t: [_mk(f"CPRT headline {i}", i) for i in range(6)]):
        _headlines = v2ai.fetch_company_headlines("CPRT", "Copart", now=NOW, log=lambda *a, **k: None)
check("[1e] fetch_company_headlines() returns a plain list (not a tuple)", isinstance(_headlines, list))
check("[1f] headlines were actually fetched via the fast path", len(_headlines) > 0)


print("=" * 70)
print("PART 2: relevance filter still applied (VALE-style fixture)")
print("=" * 70)

_reset_pne_global_state()
_vale_items = [
    _mk("Local club wins regional derby 2-0", 1),
    _mk("Award ceremony honors community volunteers", 2),
    _mk("Vale iron ore output rises on strong demand", 3),
    _mk("Vale SA reports higher copper shipments", 4),
    _mk("A note on quarterly earnings season broadly", 5),
]
with mock.patch.object(pne, "_fetch_yf_news", side_effect=lambda t: _vale_items), \
     mock.patch.object(pne, "_fetch_google_news", side_effect=lambda q, region="US": []), \
     mock.patch.object(pne, "_fetch_gdelt", side_effect=lambda *a, **k: []), \
     mock.patch.object(pne, "_fetch_newsapi", side_effect=lambda *a, **k: []), \
     mock.patch.object(pne, "_fetch_asx_announcements", side_effect=lambda t: []):
    _vale_kept = v2ai.fetch_company_headlines("VALE", "Vale S.A.", now=NOW, log=lambda *a, **k: None)
_vale_titles = {h["title"] for h in _vale_kept}
check("[2a] 'Vale iron ore output rises on strong demand' is kept",
      "Vale iron ore output rises on strong demand" in _vale_titles)
check("[2b] 'Vale SA reports higher copper shipments' is kept",
      "Vale SA reports higher copper shipments" in _vale_titles)
check("[2c] the sports headline (no mention of Vale at all) is dropped",
      "Local club wins regional derby 2-0" not in _vale_titles)
check("[2d] the person/award headline (no mention of Vale at all) is dropped",
      "Award ceremony honors community volunteers" not in _vale_titles)


print("=" * 70)
print("PART 3: GDELT/NewsAPI only called when fast sources return <5")
print("=" * 70)

_reset_pne_global_state()
_gdelt_calls = []
_newsapi_calls = []
with mock.patch.object(pne, "_fetch_yf_news", side_effect=lambda t: [_mk("Thin Co news", 1)]), \
     mock.patch.object(pne, "_fetch_google_news", side_effect=lambda q, region="US": []), \
     mock.patch.object(pne, "_fetch_gdelt", side_effect=lambda q, *a, **k: (_gdelt_calls.append(q) or [])), \
     mock.patch.object(pne, "_fetch_newsapi", side_effect=lambda q, *a, **k: (_newsapi_calls.append(q) or [])), \
     mock.patch.object(pne, "_fetch_asx_announcements", side_effect=lambda t: []), \
     mock.patch.object(pne, "_newsapi_budget_available", return_value=True):
    v2ai.fetch_company_headlines("THIN", "Thin Co", now=NOW, log=lambda *a, **k: None)
check("[3a] GDELT WAS called (fast sources returned only 1, below the 5-headline floor)",
      len(_gdelt_calls) == 1)
check("[3b] GDELT was called with exactly ONE query (name or ticker), never two",
      _gdelt_calls == ["Thin Co"])
check("[3c] NewsAPI WAS also called (still short after GDELT) with ONE query",
      _newsapi_calls == ["Thin Co"])

_reset_pne_global_state()
_gdelt_calls2 = []
with mock.patch.object(pne, "_fetch_yf_news", side_effect=lambda t: [_mk(f"Rich Co news {i}", i) for i in range(6)]), \
     mock.patch.object(pne, "_fetch_google_news", side_effect=lambda q, region="US": []), \
     mock.patch.object(pne, "_fetch_gdelt", side_effect=lambda q, *a, **k: (_gdelt_calls2.append(q) or [])), \
     mock.patch.object(pne, "_fetch_newsapi", side_effect=lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not reach NewsAPI"))), \
     mock.patch.object(pne, "_fetch_asx_announcements", side_effect=lambda t: []):
    v2ai.fetch_company_headlines("RICH", "Rich Co", now=NOW, log=lambda *a, **k: None)
check("[3d] GDELT was NOT called (fast sources alone already returned >=5)",
      len(_gdelt_calls2) == 0)

# GDELT calls go through the process-wide _gdelt_serialized() throttle -
# confirm fast_headlines() itself (unchanged by this task) is the one
# enforcing it, by checking its own source references the throttle.
check("[3e] fast_headlines()'s own GDELT stage goes through _gdelt_serialized()",
      "_gdelt_serialized(" in inspect.getsource(pne.fast_headlines))


print("=" * 70)
print("PART 4: no bare-ticker-root query anywhere on this path")
print("=" * 70)

check("[4a] fast_headlines() itself never calls _queries()/_queries_for_relevance_filtered_fetch()",
      "_queries_for_relevance_filtered_fetch(" not in inspect.getsource(pne.fast_headlines)
      and "_queries(" not in inspect.getsource(pne.fast_headlines))
check("[4b] the root-query builder is ONLY used by the old sequential path, confirmed unused here",
      "_queries_for_relevance_filtered_fetch" not in inspect.getsource(v2ai.fetch_company_headlines_with_stats))


print("=" * 70)
print("PART 5: 25-ticker timing test, 8 thin tickers through the REAL")
print("GDELT throttle, per-ticker deadline (TASK 140 FIX)")
print("=" * 70)

import time as _time

_reset_pne_global_state()
# TIC00.."TIC24" - 5-char roots (never the 2-char "T0" style that fails
# _is_relevant()'s own `len(root) >= 3` floor and gets every headline
# wrongly dropped by the relevance filter regardless of this fix).
_THIN_TICKERS = {f"TIC{i:02d}" for i in range(8)}  # one full worker-wave's worth
_tickers_25 = [(f"TIC{i:02d}", f"TIC{i:02d} Co") for i in range(25)]


def _fake_yf_25(ticker):
    if ticker in _THIN_TICKERS:
        return [_mk(f"{ticker} thin fast-source headline", 1)]
    _time.sleep(0.1 + (hash(ticker) % 20) / 10.0)  # 0.1-2.0s, realistic fast-source delay
    return [_mk(f"{ticker} headline {i}", i) for i in range(6)]


def _fake_gdelt_25(query, *a, **k):
    # Only the 8 thin tickers' own name ("TIC00 Co".."TIC07 Co") ever
    # reach here (rich tickers already have >=5 from yfinance alone) -
    # returns 4 more so 1 (yf) + 4 (gdelt) = 5, meeting MIN_HEADLINES_
    # BEFORE_SLOW_SOURCES and stopping before NewsAPI is ever reached.
    return [_mk(f"{query} gdelt headline {i}", i) for i in range(4)]


with mock.patch.object(pne, "_fetch_yf_news", side_effect=_fake_yf_25), \
     mock.patch.object(pne, "_fetch_google_news", side_effect=lambda q, region="US": []), \
     mock.patch.object(pne, "_fetch_gdelt", side_effect=_fake_gdelt_25), \
     mock.patch.object(pne, "_fetch_newsapi",
                        side_effect=lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("NewsAPI should never be reached - GDELT already brought thin tickers to 5"))), \
     mock.patch.object(pne, "_fetch_asx_announcements", side_effect=lambda t: []):
    _logged = []
    _t0 = _time.monotonic()
    _results, _agg_stats = v2ai._fetch_headlines_parallel(_tickers_25, now=NOW, log=lambda m: _logged.append(m))
    _elapsed = _time.monotonic() - _t0

check("[5a] all 25 tickers are present in the result dict (none dropped)",
      len(_results) == 25 and set(_results.keys()) == {t for t, _ in _tickers_25})
check("[5b] every one of the 8 thin tickers still has its own fast-source headline "
      "(the real, serialized GDELT throttle never starved or dropped it)",
      all(any(h["title"] == f"{t} thin fast-source headline" for h in _results[t]) for t in _THIN_TICKERS))
_thin_got_gdelt = [t for t in _THIN_TICKERS if any("gdelt headline" in h["title"] for h in _results[t])]
# Not every one of the 8 is guaranteed to get GDELT's own extra
# headlines - fast_headlines()'s own per-source GDELT stage has its
# OWN internal timeout (FAST_SOURCE_TIMEOUT_SECONDS + GDELT_MIN_
# INTERVAL_SECONDS + 10 = 21s, pre-existing, untouched by this task),
# and a ticker queued late enough behind the real, serialized 5s/call
# throttle (backlog of 4+ ahead of it) can legitimately exceed that
# and time out waiting for ITS OWN turn - this is correct, expected
# behaviour, not a bug this fix needs to prevent. What this fix DOES
# guarantee (and [5b] above already proves) is that such a ticker is
# NEVER dropped - it still keeps its own fast-source headline.
check(f"[5c] at least some of the 8 thin tickers got GDELT's own extra headlines "
      f"(GDELT was genuinely reached, not universally skipped - {len(_thin_got_gdelt)}/8 succeeded, "
      "the rest legitimately timed out waiting for the real serialized throttle)",
      len(_thin_got_gdelt) >= 1)
_GDELT_WORST_CASE = len(_THIN_TICKERS) * pne.GDELT_MIN_INTERVAL_SECONDS  # ~40s, fully serialized
check(f"[5d] the whole 25-ticker run finished in a bounded time (measured {_elapsed:.1f}s, "
      f"stated bound 90s - comfortably above the ~{_GDELT_WORST_CASE:.0f}s worst-case serialized "
      "GDELT wait for 8 thin tickers, nowhere near the OLD design's per-round drop)",
      _elapsed < 90)
check("[5e] agg_stats actually aggregated real per-source call counts (yfinance + gdelt)",
      _agg_stats.get("yfinance", {}).get("calls", 0) > 0 and _agg_stats.get("gdelt", {}).get("calls", 0) == 8)
tsae.log_source_stats_summary(_agg_stats, log=lambda m: _logged.append(m), tag="temp_setback_v2")
check("[5f] log_source_stats_summary(agg_stats, tag='temp_setback_v2') - the caller's own "
      "post-call logging (same split as V1's own caller) - produces the same format as V1's",
      any("headline source" in m and "calls" in m and "timeouts" in m for m in _logged))
check("[5g] the summary uses the V2 tag, never confused with V1's own log lines",
      any(m.startswith("[temp_setback_v2]") and "headline source" in m for m in _logged))
check("[5h] _fetch_headlines_parallel() no longer logs the old, misleading "
      "\"dropped due to a headline timeout\" wording anywhere",
      not any("dropped" in m and "timeout" in m for m in _logged))


print("=" * 70)
print("PART 5b: a ticker whose every source hangs still completes with []")
print("=" * 70)

_reset_pne_global_state()


def _hang_yf(ticker):
    _time.sleep(8.0)  # past FAST_SOURCE_TIMEOUT_SECONDS (6s) - must be cut off there
    return [_mk("too late", 1)]


def _hang_google(q, region="US"):
    _time.sleep(8.0)
    return [_mk("also too late", 2)]


with mock.patch.object(pne, "_fetch_yf_news", side_effect=_hang_yf), \
     mock.patch.object(pne, "_fetch_google_news", side_effect=_hang_google), \
     mock.patch.object(pne, "_fetch_gdelt", side_effect=lambda *a, **k: []), \
     mock.patch.object(pne, "_fetch_newsapi", side_effect=lambda *a, **k: []), \
     mock.patch.object(pne, "_fetch_asx_announcements", side_effect=lambda t: []):
    _t0b = _time.monotonic()
    _hang_results, _hang_stats = v2ai._fetch_headlines_parallel(
        [("HANG", "Hang Co")], now=NOW, log=lambda *a, **k: None)
    _elapsed_b = _time.monotonic() - _t0b

check("[5h2] the all-sources-hang ticker is still present in the result dict",
      "HANG" in _hang_results)
check("[5i2] it ended up with an empty list, never crashed the run",
      _hang_results["HANG"] == [])
check("[5j2] the run completed well within its own per-ticker budget, not the full outer safety wait",
      _elapsed_b < tsae.PER_TICKER_HEADLINE_BUDGET_SECONDS + tsae._OUTER_WAIT_SAFETY_CUSHION_SECONDS)


print("=" * 70)
print("PART 5c: deadline starts when the WORKER starts, not at submission -")
print("a 4th-wave ticker (25 tickers, 8 workers) still gets its own full budget")
print("=" * 70)

_reset_pne_global_state()
_call_log = []
_call_lock = threading.Lock()
_PER_TICKER_SLEEP = 0.2


def _fake_fetch_with_stats(ticker, name, now=None, deadline=None, log=print):
    start = _time.monotonic()
    _time.sleep(_PER_TICKER_SLEEP)  # simulated fast-source stage
    with _call_lock:
        _call_log.append({"ticker": ticker, "start": start, "deadline": deadline})
    return [_mk(f"{ticker} h", 1)], {}


_tickers_4waves = [(f"W{i}", f"Wave Co {i}") for i in range(25)]
with mock.patch.object(v2ai, "fetch_company_headlines_with_stats", side_effect=_fake_fetch_with_stats):
    v2ai._fetch_headlines_parallel(_tickers_4waves, now=NOW, log=lambda *a, **k: None)

check("[5k] all 25 tickers (4 waves of 8, 8, 8, 1) were actually called",
      len(_call_log) == 25)
_last_call = max(_call_log, key=lambda c: c["start"])
_budget_remaining = _last_call["deadline"] - _last_call["start"]
check(f"[5l] the last-starting ticker ({_last_call['ticker']}) still got its own "
      f"~{tsae.PER_TICKER_HEADLINE_BUDGET_SECONDS}s budget from ITS OWN start "
      f"(got {_budget_remaining:.2f}s), not a budget already eaten by earlier waves",
      _budget_remaining > tsae.PER_TICKER_HEADLINE_BUDGET_SECONDS * 0.9)
_min_remaining = min(c["deadline"] - c["start"] for c in _call_log)
check("[5m] EVERY ticker (not just the last) got close to its own full budget "
      f"from its own start (min across all 25 = {_min_remaining:.2f}s)",
      _min_remaining > tsae.PER_TICKER_HEADLINE_BUDGET_SECONDS * 0.9)


print("=" * 70)
print("PART 6: V1's own stats logging is reused unchanged (no second copy)")
print("=" * 70)

_v2_parallel_src = inspect.getsource(v2ai._fetch_headlines_parallel)
check("[6a] _fetch_headlines_parallel() calls tsae._merge_source_stats() (V1's own, reused)",
      "tsae._merge_source_stats(" in _v2_parallel_src)
# TASK 140 FIX: same split as V1's own design - _fetch_headlines_
# parallel() only AGGREGATES per-source stats and returns them; the
# CALLER (submit_temp_setback_v2_batch(), the real nightly batch
# submit, matching V1's own submit_temp_setback_batch()'s identical
# split) does the actual per-run logging.
_v2_submit_src = inspect.getsource(v2ai.submit_temp_setback_v2_batch)
check("[6b] submit_temp_setback_v2_batch() (the caller) logs tsae.log_source_stats_summary() "
      "(V1's own, reused - same split as V1's own caller)",
      "tsae.log_source_stats_summary(" in _v2_submit_src)
check("[6c] the reused logger is called with tag='temp_setback_v2' (never bare, never V1's own tag)",
      'tag="temp_setback_v2"' in _v2_submit_src)


print("=" * 70)
print("PART 7: TASK 139's run-now (full news) panel uses the same new fetch")
print("=" * 70)

_run_now_src = inspect.getsource(v2ai.run_now_test_v2)
check("[7a] run_now_test_v2() calls fetch_company_headlines() - the SAME function just fixed",
      "fetch_company_headlines(" in _run_now_src and "fetch_company_headlines_as_of(" not in _run_now_src)
check("[7b] run_now_test_v2() never calls the as-of/GDELT-only fetcher",
      "fetch_company_headlines_as_of" not in _run_now_src)


print("=" * 70)
print("PART 8: hard locks - V1, gems, industries headline code untouched")
print("=" * 70)

import subprocess

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_THIS_DIR)


def _git_diff_stat(path):
    # origin/main (not the local "main" branch ref, which this worktree
    # never fast-forwards on its own and can go stale across worktrees
    # sharing the same .git) - fetched fresh before this branch was cut.
    return subprocess.run(
        ["git", "diff", "--stat", "origin/main", "--", path],
        cwd=_REPO_ROOT, capture_output=True, text=True, check=True,
    ).stdout.strip()


def _git_diff_text(path):
    return subprocess.run(
        ["git", "diff", "origin/main", "--", path],
        cwd=_REPO_ROOT, capture_output=True, text=True, check=True,
    ).stdout


# TASK 142 (Director-directed, owner-approved, 2 Jan 2027) legitimately
# touches temp_setback_ai_engine.py/cyclical_gems_ai_engine.py/
# industries_ai_engine.py too - moving the shared _closest_headline_
# match()/driver_engine.allowed_numbers_and_scaled() wiring into gems'
# own number-check validator, and (V1) deleting the now-redundant
# _REASON_NUMBER_RE/_closest_headline_match duplicate in favour of the
# shared driver_engine one - none of it headline-FETCH code. So once
# TASK 142 lands on main, a bare whole-file zero-diff check here would
# always fail for a reason that has nothing to do with THIS task's own
# "headline fetch code untouched" hard lock - narrowed instead to
# confirming the diff never touches a headline-FETCH function by name.
_HEADLINE_FETCH_FUNCTION_NAMES = (
    "fetch_company_headlines", "_fetch_headlines_parallel", "fast_headlines",
    "fetch_all_feeds_relevance_filtered",
)


def _touches_headline_fetch_code(path):
    diff_text = _git_diff_text(path)
    return any(name in diff_text for name in _HEADLINE_FETCH_FUNCTION_NAMES)


check("[8a] temp_setback_ai_engine.py (V1): whatever diff exists (e.g. TASK 142's own, "
      "unrelated number-check change) never touches a headline-FETCH function by name",
      not _touches_headline_fetch_code("temp_setback_ai_engine.py"))
check("[8b] cyclical_gems_ai_engine.py: same - its own headline-fetch functions are untouched",
      not _touches_headline_fetch_code("cyclical_gems_ai_engine.py"))
check("[8c] industries_ai_engine.py: same - its own headline-fetch functions are untouched",
      not _touches_headline_fetch_code("industries_ai_engine.py"))
check("[8d] portfolio_news_engine.py (fast_headlines/fetch_all_feeds_relevance_filtered themselves) has zero diff vs main",
      _git_diff_stat("portfolio_news_engine.py") == "")

print()
print("=" * 70)
print(f"TASK 140 RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
if failed:
    sys.exit(1)
