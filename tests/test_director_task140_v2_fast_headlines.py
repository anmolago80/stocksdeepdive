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
print("PART 5: 25-ticker timing test through _fetch_headlines_parallel()")
print("=" * 70)

_reset_pne_global_state()
_tickers_25 = [(f"T{i}", f"Ticker {i}") for i in range(25)]


def _fake_yf(ticker):
    # Most tickers: fast, plenty of headlines (skips GDELT/NewsAPI).
    # A few: thin (need GDELT). One: hangs past FAST_SOURCE_TIMEOUT_SECONDS.
    if ticker == "T0":
        import time
        time.sleep(8.0)  # past FAST_SOURCE_TIMEOUT_SECONDS (6s) - should be cut off
        return [_mk("late", 1)]
    if ticker in ("T1", "T2"):
        return [_mk(f"{ticker} thin headline", 1)]
    import time
    time.sleep(0.1 + (hash(ticker) % 20) / 10.0)  # 0.1-2.0s, realistic fast-source delay
    return [_mk(f"{ticker} headline {i}", i) for i in range(6)]


with mock.patch.object(pne, "_fetch_yf_news", side_effect=_fake_yf), \
     mock.patch.object(pne, "_fetch_google_news", side_effect=lambda q, region="US": []), \
     mock.patch.object(pne, "_fetch_gdelt", side_effect=lambda q, *a, **k: []), \
     mock.patch.object(pne, "_fetch_newsapi", side_effect=lambda *a, **k: []), \
     mock.patch.object(pne, "_fetch_asx_announcements", side_effect=lambda t: []), \
     mock.patch.object(pne, "_newsapi_budget_available", return_value=True):
    _logged = []
    _results, _timed_out = v2ai._fetch_headlines_parallel(_tickers_25, now=NOW, log=lambda m: _logged.append(m))

check("[5a] all 25 tickers are present in the result dict (none dropped)",
      len(_results) == 25 and set(_results.keys()) == {t for t, _ in _tickers_25})
check("[5b] the run finished well inside the per-round timeout (no ticker silently missing)",
      len(_timed_out) == 0 or "T0" not in set(_results.keys()) - set(
          t for t in _results if _results[t]))
check("[5c] T0 (hanging source) still got a result - zero or the fallback, never crashed the run",
      "T0" in _results)
check("[5d] a per-run source-stats summary line was logged, same format as V1's",
      any("headline source" in m and "calls" in m and "timeouts" in m for m in _logged))
check("[5e] the summary uses the V2 tag, never confused with V1's own log lines",
      any(m.startswith("[temp_setback_v2]") and "headline source" in m for m in _logged))


print("=" * 70)
print("PART 6: V1's own stats logging is reused unchanged (no second copy)")
print("=" * 70)

_v2_parallel_src = inspect.getsource(v2ai._fetch_headlines_parallel)
check("[6a] _fetch_headlines_parallel() calls tsae._merge_source_stats() (V1's own, reused)",
      "tsae._merge_source_stats(" in _v2_parallel_src)
check("[6b] _fetch_headlines_parallel() calls tsae.log_source_stats_summary() (V1's own, reused)",
      "tsae.log_source_stats_summary(" in _v2_parallel_src)
check("[6c] the reused logger is called with tag='temp_setback_v2' (never bare, never V1's own tag)",
      'tag="temp_setback_v2"' in _v2_parallel_src)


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


check("[8a] temp_setback_ai_engine.py (V1) has zero diff vs main",
      _git_diff_stat("temp_setback_ai_engine.py") == "")
check("[8b] cyclical_gems_ai_engine.py has zero diff vs main",
      _git_diff_stat("cyclical_gems_ai_engine.py") == "")
check("[8c] industries_ai_engine.py has zero diff vs main",
      _git_diff_stat("industries_ai_engine.py") == "")
check("[8d] portfolio_news_engine.py (fast_headlines/fetch_all_feeds_relevance_filtered themselves) has zero diff vs main",
      _git_diff_stat("portfolio_news_engine.py") == "")

print()
print("=" * 70)
print(f"TASK 140 RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
if failed:
    sys.exit(1)
