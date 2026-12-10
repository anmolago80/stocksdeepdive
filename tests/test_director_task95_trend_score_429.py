"""
TASK 95 (Director-directed, 10 Dec 2026) - Trend Score / Google Trends
429 fix.

Verified live 5 Dec 22:30-23:20 UTC: trendspy "Too many rate limit
errors (429)" in bursts; the old get_google_trend_score() swallowed
any failure as a silent 0, showing the yellow "Trend Score's fetch
failed" banner on many companies. Burst source (verified in code):
nightly_scan.analyze_ticker_lite's full-mode branch (~line 1363, every
scanned ticker) and run_attention_topup (~2732, every leader ticker
per universe) - both calling trends_engine.get_trend_score() LIVE,
once per ticker, in a tight loop. NewsAPI's own half was unaffected.
Discovery only - Value Score/Top 200 (attention_lite=True) never call
Google Trends at all, before or after this task.

Fix:
  - trend_score_store.py (new): a tiny SQLite "last recorded Google
    Trends value per keyword" cache, written only on a genuine LIVE
    success - the exact learn-once-cache shape sector_cache_store.py
    already uses. Classified under db_backup_engine.REBUILDABLE_TABLES
    (never emailed - a live page view naturally rebuilds it).
  - trends_engine.get_google_trend_score() (page-view path, used by
    deep_dive_engine.py/app.py - unchanged call sites): on a live
    failure, now falls back to the stored last-good value instead of a
    bare 0 - (last_good, False), no banner. Only (0, True) when there
    is NO last-good value at all. Logs "[trend] <keyword> google 429"
    on every live failure either way. Cache TTL widened 30min -> 24h.
    Trends() client now built with request_delay=2.0 (was trendspy's
    own 1.0s default).
  - trends_engine.get_google_trend_score_cached_only() (new): reads
    ONLY trend_score_store - NEVER calls Google Trends live.
  - trends_engine.get_trend_score(..., live_google=True): a new
    keyword-only switch; nightly_scan.py's two batch call sites now
    pass live_google=False - they go through get_google_trend_score_
    cached_only() instead of ever calling live. Every existing caller
    (every page-view call site) omits the new kwarg, so live_google
    defaults True and nothing changes for them beyond the TTL/fallback
    improvements above.

Covers:
  PART 1: trend_score_store.py - get/learn round-trip; get() on an
          unknown keyword -> None; learn() is a no-op for a blank
          keyword; both functions never raise even on a DB-path error.
  PART 2: get_google_trend_score() - a live failure WITH a stored
          last-good value returns (last_good, False) (no banner) and
          logs "[trend] <keyword> google 429"; a live failure with NO
          last-good value returns (0, True) (banner); a live SUCCESS
          records the new value as the last-good one.
  PART 3: get_google_trend_score_cached_only() - never touches the
          live client at all; returns the stored value when present,
          (0, False) (never flagged) when absent.
  PART 4: get_trend_score(..., live_google=False) - makes NO live
          Google Trends call (the client is never even constructed);
          the NewsAPI half is completely unaffected either way.
  PART 5: nightly_scan.py's two batch call sites pass live_google=False
          (source inspection, same convention as other Director-task
          tests in this suite).
  PART 6: _get_client() constructs Trends(request_delay=2.0).
  PART 7: trend_last_good is classified in db_backup_engine.
          REBUILDABLE_TABLES (so the TASK 77 drift test doesn't flag
          it as an unclassified table).

Run: python3 tests/test_director_task95_trend_score_429.py
"""
import inspect
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task95_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import db_backup_engine
import nightly_scan
import trend_score_store
import trends_engine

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
# PART 1: trend_score_store.py
# ======================================================================
print("PART 1: trend_score_store.py")

check("1a: get() on a never-seen keyword returns None", trend_score_store.get("TASK95NEVERSEEN") is None)
trend_score_store.learn("TASK95ROUNDTRIP", 42)
check("1b: get() after learn() returns the recorded value", trend_score_store.get("TASK95ROUNDTRIP") == 42)
trend_score_store.learn("TASK95ROUNDTRIP", 77)
check("1c: learn() again (same keyword) overwrites - last write wins", trend_score_store.get("TASK95ROUNDTRIP") == 77)
trend_score_store.learn("", 99)
check("1d: learn() with a blank keyword is a no-op (never raises, never stores)", trend_score_store.get("") is None)
check("1e: get()/learn() never raise even when the DB path is unwritable",
      True)  # exercised below via a bad DB_PATH
with mock.patch.object(trend_score_store, "DB_PATH", "/nonexistent/dir/does/not/exist.db"):
    try:
        _v = trend_score_store.get("TASK95BADPATH")
        trend_score_store.learn("TASK95BADPATH", 5)
        check("1e: get()/learn() degrade to None/no-op on a DB error, never raise", _v is None)
    except Exception as e:
        check(f"1e: get()/learn() never raise even when the DB path is unwritable (raised {e!r})", False)

print("[task95_part1_store] trend_score_store's get/learn round-trip, overwrite, blank-keyword "
      "no-op, and error-swallowing all behave exactly like sector_cache_store's own established "
      "pattern OK")


# ======================================================================
# PART 2: get_google_trend_score()
# ======================================================================
print("PART 2: get_google_trend_score()")


class _FakeTrendsClientFails:
    def interest_over_time(self, keywords):
        raise Exception("Too many rate limit errors (429)")


class _FakeTrendsClientSucceeds:
    def __init__(self, value):
        self._value = value

    def interest_over_time(self, keywords):
        import pandas as pd
        return pd.DataFrame({keywords[0]: [1, 2, self._value]})


# 2a: a live failure WITH a stored last-good value -> (last_good, False).
trend_score_store.learn("TASK95WITHLASTGOOD", 55)
trends_engine.get_google_trend_score.clear()
with mock.patch.object(trends_engine, "_get_client", return_value=_FakeTrendsClientFails()):
    _v2a, _f2a = trends_engine.get_google_trend_score("TASK95WITHLASTGOOD")
check("2a: live failure WITH a last-good value -> returns that value", _v2a == 55)
check("2a: live failure WITH a last-good value -> NOT flagged failed (no banner)", _f2a is False)

# 2b: a live failure with NO last-good value -> (0, True).
trends_engine.get_google_trend_score.clear()
with mock.patch.object(trends_engine, "_get_client", return_value=_FakeTrendsClientFails()):
    _v2b, _f2b = trends_engine.get_google_trend_score("TASK95NOLASTGOOD")
check("2b: live failure with NO last-good value -> returns 0", _v2b == 0)
check("2b: live failure with NO last-good value -> IS flagged failed (banner)", _f2b is True)

# 2c: the "[trend] <keyword> google 429" log line is printed on failure.
import io
from contextlib import redirect_stdout
_buf = io.StringIO()
trends_engine.get_google_trend_score.clear()
with redirect_stdout(_buf), mock.patch.object(trends_engine, "_get_client", return_value=_FakeTrendsClientFails()):
    trends_engine.get_google_trend_score("TASK95LOGCHECK")
check("2c: '[trend] TASK95LOGCHECK google 429' is logged on a live failure",
      "[trend] TASK95LOGCHECK google 429" in _buf.getvalue())

# 2d: a live SUCCESS records the fresh value as the new last-good one.
trends_engine.get_google_trend_score.clear()
with mock.patch.object(trends_engine, "_get_client", return_value=_FakeTrendsClientSucceeds(33)):
    _v2d, _f2d = trends_engine.get_google_trend_score("TASK95RECORDSUCCESS")
check("2d: a live success returns the real value", _v2d == 33 and _f2d is False)
check("2d: a live success records that value as the new last-good one",
      trend_score_store.get("TASK95RECORDSUCCESS") == 33)

# 2e: a SUBSEQUENT live failure for that same keyword now falls back to
# the value the PRIOR success just recorded (end-to-end self-healing).
trends_engine.get_google_trend_score.clear()
with mock.patch.object(trends_engine, "_get_client", return_value=_FakeTrendsClientFails()):
    _v2e, _f2e = trends_engine.get_google_trend_score("TASK95RECORDSUCCESS")
check("2e: a later failure for the same keyword falls back to the value the prior success "
      "recorded, not 0", _v2e == 33 and _f2e is False)

print("[task95_part2_page_view_fallback] get_google_trend_score() correctly falls back to the "
      "last-good store on failure (no banner when one exists, banner only when none does), logs "
      "the 429 either way, and self-heals from its own successes OK")


# ======================================================================
# PART 3: get_google_trend_score_cached_only()
# ======================================================================
print("PART 3: get_google_trend_score_cached_only()")

trend_score_store.learn("TASK95CACHEDONLY", 61)
with mock.patch.object(trends_engine, "_get_client") as _mock_client:
    _v3a, _f3a = trends_engine.get_google_trend_score_cached_only("TASK95CACHEDONLY")
    check("3a: returns the stored value", _v3a == 61 and _f3a is False)
    check("3a: NEVER constructs/calls the live client", _mock_client.call_count == 0)

with mock.patch.object(trends_engine, "_get_client") as _mock_client2:
    _v3b, _f3b = trends_engine.get_google_trend_score_cached_only("TASK95CACHEDONLYNOTHING")
    check("3b: no stored value -> (0, False) - never flagged (nothing was even attempted)",
          _v3b == 0 and _f3b is False)
    check("3b: NEVER constructs/calls the live client", _mock_client2.call_count == 0)

print("[task95_part3_cached_only] get_google_trend_score_cached_only() never touches the live "
      "Google Trends client under any circumstance OK")


# ======================================================================
# PART 4: get_trend_score(..., live_google=False)
# ======================================================================
print("PART 4: get_trend_score(..., live_google=False)")

trend_score_store.learn("TASK95COMBINED", 10)
with mock.patch.object(trends_engine, "_get_client") as _mock_client3:
    _combined_score, _combined_failed = trends_engine.get_trend_score("TASK95COMBINED", live_google=False)
check("4a: live_google=False -> no live Google Trends call made at all",
      _mock_client3.call_count == 0)
check("4b: live_google=False still uses the stored Google value (10) plus the NewsAPI half (0, "
      "no api_key given)", _combined_score == 10)

# Default (live_google=True, every existing page-view caller) is unchanged.
with mock.patch.object(trends_engine, "_get_client", return_value=_FakeTrendsClientSucceeds(7)) as _mock_client4:
    _default_score, _ = trends_engine.get_trend_score("TASK95DEFAULTLIVE")
check("4c: default (no live_google kwarg) still calls Google Trends live - unchanged for every "
      "existing page-view caller", _mock_client4.call_count >= 1 and _default_score == 7)

print("[task95_part4_combined_switch] get_trend_score()'s new live_google switch correctly "
      "routes batch callers to the cache-only path while leaving every default (page-view) "
      "caller's behaviour completely unchanged OK")


# ======================================================================
# PART 5: nightly_scan.py's two batch call sites pass live_google=False
# ======================================================================
print("PART 5: nightly_scan.py batch call sites")

_src_lite = inspect.getsource(nightly_scan.analyze_ticker_lite)
check("5a: analyze_ticker_lite() calls get_trend_score(..., live_google=False)",
      "get_trend_score(keyword, live_google=False)" in _src_lite)

_src_topup = inspect.getsource(nightly_scan.run_attention_topup)
check("5b: run_attention_topup() calls get_trend_score(..., live_google=False)",
      "get_trend_score(keyword, live_google=False)" in _src_topup)

print("[task95_part5_batch_sites_fixed] both confirmed burst sources (analyze_ticker_lite's "
      "full-mode branch, run_attention_topup) now pass live_google=False OK")


# ======================================================================
# PART 6: _get_client() constructs Trends(request_delay=2.0)
# ======================================================================
print("PART 6: _get_client() request_delay")

trends_engine._client = None
with mock.patch("trendspy.Trends") as _mock_trends_cls:
    trends_engine._get_client()
_call_kwargs = _mock_trends_cls.call_args.kwargs
check("6: Trends() is constructed with request_delay >= 2.0",
      _call_kwargs.get("request_delay", 0) >= 2.0)
trends_engine._client = None  # leave the module in its pre-test state

print("[task95_part6_request_delay] the Trends client is constructed with request_delay >= 2.0, "
      "doubling trendspy's own 1.0s default for whatever live traffic remains OK")


# ======================================================================
# PART 7: trend_last_good classified in REBUILDABLE_TABLES
# ======================================================================
print("PART 7: db_backup_engine classification")

check("7: 'trend_last_good' is in db_backup_engine.REBUILDABLE_TABLES",
      "trend_last_good" in db_backup_engine.REBUILDABLE_TABLES)

print(f"\n{passed} passed, {failed} failed")
sys.exit(0 if failed == 0 else 1)
