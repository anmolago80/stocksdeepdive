"""
TASK 127 PART B follow-up (Director-directed, 30 Dec 2026) - apply PART
B's own fix (title-relevance filter against a same-named unrelated
entity's story, never drop a ticker to zero headlines, log fetched vs
kept) to the MAIN Temporary setback path (temp_setback_ai_engine.py)
too - both the recency fetch (portfolio_news_engine.fast_headlines())
and the drop-week fetch (_fetch_drop_week_headlines(), added by TASK
126) now run their own results through portfolio_news_engine.
relevant_headlines() before deduping/capping, exactly like cyclical_
gems_ai_engine.py/temp_setback_v2_ai_engine.py already do (TASK 127
PART B) via fetch_all_feeds_relevance_filtered().

fast_headlines() itself is left completely UNCHANGED (a shared
function industries_ai_engine.py also calls, for an industry item with
no single ticker) - the filter is applied at temp_setback_ai_engine.py's
own two call sites instead, never inside the shared fetcher.

build_cause_context_old_window() (TASK 126's own deliberate "what would
the old code have done" comparison helper) is explicitly NOT touched -
applying the new filter there would defeat its entire purpose.

Run: python3 tests/test_director_task127b_v1_news_query_noise.py
"""
import datetime
import inspect
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = tempfile.mkdtemp(prefix="task127b_test_")

import temp_setback_ai_engine as tsae
import temp_setback_store as store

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


def _mk(title, date_str, source="googlenews"):
    return {"title": title, "published": datetime.datetime.strptime(date_str, "%Y-%m-%d")
            .replace(tzinfo=datetime.timezone.utc), "source": source}


_NOW = datetime.datetime(2026, 12, 30, tzinfo=datetime.timezone.utc)


# ======================================================================
# PART 1: fetch_company_headlines_with_stats() - the recency fetch via
# pne.fast_headlines() now filters through relevant_headlines().
# ======================================================================
print("PART 1: recency fetch (pne.fast_headlines) - relevance filter")


def _fast_headlines_mixed(ticker, name, start_dt, end_dt=None, deadline=None, log=print):
    return [
        _mk("Vale iron ore output rises on strong demand", "2026-12-28"),
        _mk("Local club wins regional derby 2-0", "2026-12-29"),
    ], {}


with mock.patch("portfolio_news_engine.fast_headlines", side_effect=_fast_headlines_mixed):
    _headlines, _stats = tsae.fetch_company_headlines_with_stats(
        "VALE", "Vale S.A.", now=_NOW, use_drop_weeks=False)
check("[1a] a genuine Vale headline (mentions the company) is kept",
      any("Vale iron ore" in h["title"] for h in _headlines))
check("[1b] the unrelated sports headline (mentions neither Vale nor VALE) is dropped",
      not any("regional derby" in h["title"] for h in _headlines))


def _fast_headlines_all_noise(ticker, name, start_dt, end_dt=None, deadline=None, log=print):
    return [_mk("Local club wins regional derby 2-0", "2026-12-29"),
            _mk("Award ceremony honors community volunteers", "2026-12-28")], {}


with mock.patch("portfolio_news_engine.fast_headlines", side_effect=_fast_headlines_all_noise):
    _headlines_empty, _ = tsae.fetch_company_headlines_with_stats(
        "VALE", "Vale S.A.", now=_NOW, use_drop_weeks=False)
check("[1c] every fetched headline being irrelevant still returns an empty "
      "(not missing, not raising) list - never drops the ticker",
      _headlines_empty == [])


_logged = []


def _log_capture(msg):
    _logged.append(msg)


with mock.patch("portfolio_news_engine.fast_headlines", side_effect=_fast_headlines_mixed):
    tsae.fetch_company_headlines_with_stats(
        "VALE", "Vale S.A.", now=_NOW, use_drop_weeks=False, log=_log_capture)
check("[1d] a 'recency headlines fetched X, kept Y' log line was written",
      any("recency headlines fetched 2, kept 1" in m for m in _logged))


# ======================================================================
# PART 2: _fetch_drop_week_headlines() - the drop-week fetch (TASK 126)
# now ALSO filters through relevant_headlines().
# ======================================================================
print()
print("PART 2: drop-week fetch (_fetch_drop_week_headlines) - relevance filter")

_dw_one = [{"week_ending": datetime.date(2026, 8, 11), "fall_pct": 14.0}]


def _fake_google_news_mixed(query, region="AU"):
    return [
        _mk("Vale SA reports higher copper shipments", "2026-08-12"),
        _mk("Local club wins regional derby 2-0", "2026-08-13"),
    ]


with mock.patch("portfolio_news_engine._fetch_google_news", side_effect=_fake_google_news_mixed), \
     mock.patch("portfolio_news_engine._fetch_asx_announcements", return_value=[]):
    _result = tsae._fetch_drop_week_headlines("VALE", "Vale S.A.", _dw_one, is_asx=False)
check("[2a] a genuine Vale drop-week headline is kept",
      any("copper shipments" in h["title"] for h in _result["2026-08-11"]))
check("[2b] the unrelated sports headline is dropped",
      not any("regional derby" in h["title"] for h in _result["2026-08-11"]))


def _fake_google_news_all_noise(query, region="AU"):
    return [_mk("Local club wins regional derby 2-0", "2026-08-12")]


with mock.patch("portfolio_news_engine._fetch_google_news", side_effect=_fake_google_news_all_noise), \
     mock.patch("portfolio_news_engine._fetch_asx_announcements", return_value=[]):
    _result_empty = tsae._fetch_drop_week_headlines("VALE", "Vale S.A.", _dw_one, is_asx=False)
check("[2c] every fetched drop-week headline being irrelevant still returns "
      "an empty (not missing) list for that week - never drops the ticker",
      _result_empty["2026-08-11"] == [])

_logged.clear()
with mock.patch("portfolio_news_engine._fetch_google_news", side_effect=_fake_google_news_mixed), \
     mock.patch("portfolio_news_engine._fetch_asx_announcements", return_value=[]):
    tsae._fetch_drop_week_headlines("VALE", "Vale S.A.", _dw_one, is_asx=False, log=_log_capture)
check("[2d] a 'drop-week ... headlines fetched X, kept Y' log line was written",
      any("drop-week 2026-08-11 headlines fetched 2, kept 1" in m for m in _logged))

# ASX announcements are filtered through the SAME relevance check as
# the Google News portion (matching portfolio_news_engine.fetch_all_
# feeds_relevance_filtered()'s own established precedent, which
# combines yf_news + ASX + query-based items into one list before
# filtering) - a genuine company announcement survives, an irrelevant
# one (hypothetically mixed into the same pool) would not.
with mock.patch("portfolio_news_engine._fetch_google_news", return_value=[]), \
     mock.patch("portfolio_news_engine._fetch_asx_announcements",
                 return_value=[_mk("Vale S.A. announces dividend", "2026-08-12", source="asx")]):
    _asx_result = tsae._fetch_drop_week_headlines("VALE", "Vale S.A.", _dw_one, is_asx=True)
check("[2e] a genuine ASX announcement mentioning the company survives the filter",
      any("announces dividend" in h["title"] for h in _asx_result["2026-08-11"]))


# ======================================================================
# PART 3: never drops a ticker end-to-end - a ticker whose EVERY source
# (recency + every drop week) returns only irrelevant headlines still
# proceeds with an empty (not missing) headline list, never raises.
# ======================================================================
print()
print("PART 3: end-to-end - never drops a ticker")

store.save_weekly_raw_closes("NOISE.AX", [
    (datetime.date(2026, 6, 1), 200.0, 200.0),
    (datetime.date(2026, 8, 11), 140.0, 200.0),
    (datetime.date(2026, 12, 29), 140.0, 200.0),
])

with mock.patch("portfolio_news_engine.fast_headlines", side_effect=_fast_headlines_all_noise), \
     mock.patch("portfolio_news_engine._fetch_google_news", side_effect=_fake_google_news_all_noise), \
     mock.patch("portfolio_news_engine._fetch_asx_announcements", return_value=[]):
    _headlines_full, _stats_full = tsae.fetch_company_headlines_with_stats(
        "NOISE.AX", "Noise Co", now=_NOW, use_drop_weeks=True)
check("[3a] a ticker whose every source returns only irrelevant headlines "
      "still returns a valid (empty) list, never raises, never blocks the ticker",
      _headlines_full == [] and isinstance(_stats_full, dict))


# ======================================================================
# PART 4: build_cause_context_old_window() is explicitly UNTOUCHED - it
# must keep reproducing the exact OLD (pre-fix) behaviour for the
# admin "Setback news window test" comparison, per its own docstring.
# ======================================================================
print()
print("PART 4: build_cause_context_old_window() stays unaffected (by design)")

_old_window_src = inspect.getsource(tsae.build_cause_context_old_window)
check("[4a] build_cause_context_old_window() does NOT call relevant_headlines() - "
      "it must keep showing what the OLD, unfiltered code would have produced",
      "relevant_headlines" not in _old_window_src)


# ======================================================================
# PART 5: fast_headlines() itself (the shared function industries_ai_
# engine.py also calls) is completely untouched by this task.
# ======================================================================
print()
print("PART 5: portfolio_news_engine.fast_headlines() itself is unchanged")

import portfolio_news_engine as pne

_fast_headlines_src = inspect.getsource(pne.fast_headlines)
check("[5a] fast_headlines() itself never calls relevant_headlines() - the "
      "filter lives at temp_setback_ai_engine.py's own call sites instead, "
      "never inside the shared fetcher industries_ai_engine.py also uses",
      "relevant_headlines" not in _fast_headlines_src)


print(f"\nTASK 127B V1 NEWS QUERY NOISE RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
