"""
TASK 127 PART B (Director-directed, owner-approved, 30 Dec 2026) -
news query noise (cyclical_gems + temp_setback V2 headline fetch
ONLY; portfolio news page behaviour unchanged).

Root cause confirmed by the owner's own live VALE test: portfolio_
news_engine._queries() searches the bare ticker root ("VALE") as its
own separate query - a root that happens to be a common word pulls in
unrelated news whatever entity GDELT/NewsAPI's own fuzzy matching
happens to tag it under, even when the returned title never mentions
the company at all.

Fix: (1) the bare-root query becomes "<ROOT> stock"; (2) every result
is passed through a title-relevance filter (reusing _is_relevant(),
the SAME check the portfolio news page's own severity classifier
already uses - never re-derived). _fetch_all_feeds()/_queries() stay
completely unchanged - the portfolio news page is untouched.

Run: PYTHONPATH=tests/_network_stub python3 tests/test_director_task127_news_query_noise.py
"""
import datetime
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task127_news_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import portfolio_news_engine as pne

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


def _mk(title, date=datetime.datetime(2026, 12, 1), source="googlenews"):
    return {"title": title, "description": "", "publisher": "x", "link": "",
            "published": date, "source": source, "domain": ""}


# ======================================================================
# PART 1: _queries_for_relevance_filtered_fetch() - the "<ROOT> stock"
# query construction, keeping the company-name query.
# ======================================================================
print("PART 1: _queries_for_relevance_filtered_fetch()")

_q = pne._queries_for_relevance_filtered_fetch("Vale S.A.", "VALE")
check("[1a] the company-name query is kept", "Vale S.A." in _q)
check("[1b] the bare ticker root query is REPLACED with '<ROOT> stock'", "VALE stock" in _q)
check("[1c] the bare root alone is NEVER sent as its own query", "VALE" not in _q)

_q2 = pne._queries_for_relevance_filtered_fetch(None, "CSL.AX")
check("[1d] with no company name, the root-only query still gets the 'stock' qualifier",
      _q2 == ["CSL stock"])

_q3 = pne._queries_for_relevance_filtered_fetch("Vale S.A.", "VALE.AX")
check("[1e] the .AX suffix is stripped before the root is used", "VALE stock" in _q3)


# ======================================================================
# PART 2: relevant_headlines() - the VALE fixture (Director's own
# exact test: "sports/person headlines dropped, 'Vale iron ore output'
# kept").
# ======================================================================
print("PART 2: relevant_headlines() - the VALE fixture")

_vale_items = [
    _mk("Local club wins regional derby 2-0"),
    _mk("Award ceremony honors community volunteers"),
    _mk("Vale iron ore output rises on strong demand"),
    _mk("Vale SA reports higher copper shipments"),
    _mk("A note on quarterly earnings season broadly"),
]
_kept = pne.relevant_headlines(_vale_items, "Vale S.A.", "VALE")
_kept_titles = {i["title"] for i in _kept}
check("[2a] 'Vale iron ore output rises on strong demand' is kept",
      "Vale iron ore output rises on strong demand" in _kept_titles)
check("[2b] 'Vale SA reports higher copper shipments' is kept",
      "Vale SA reports higher copper shipments" in _kept_titles)
check("[2c] the sports headline (no mention of Vale at all) is dropped",
      "Local club wins regional derby 2-0" not in _kept_titles)
check("[2d] the person/award headline (no mention of Vale at all) is dropped",
      "Award ceremony honors community volunteers" not in _kept_titles)
check("[2e] a generic earnings-season note with no company reference is dropped",
      "A note on quarterly earnings season broadly" not in _kept_titles)
check("[2f] exactly 2 of 5 survive", len(_kept) == 2)


# ======================================================================
# PART 3: a DISTINCTIVE root is unaffected (nothing new to filter out,
# since a distinctive name/root barely ever matches noise in the
# first place).
# ======================================================================
print("PART 3: a distinctive ticker root is unchanged")

_distinctive_items = [
    _mk("CSL announces new vaccine trial results"),
    _mk("CSL Limited reports record half-year profit"),
    _mk("Totally unrelated story about something else entirely"),
]
_kept_distinctive = pne.relevant_headlines(_distinctive_items, "CSL Limited", "CSL.AX")
check("[3a] both real CSL headlines survive", len(_kept_distinctive) == 2)
check("[3b] the unrelated story is dropped",
      "Totally unrelated story about something else entirely"
      not in {i["title"] for i in _kept_distinctive})


# ======================================================================
# PART 4: zero-left is still a valid (empty) result - never raises,
# never forces a fallback.
# ======================================================================
print("PART 4: zero-left handling")

_all_noise = [_mk("Completely unrelated headline one"), _mk("Completely unrelated headline two")]
_kept_none = pne.relevant_headlines(_all_noise, "Vale S.A.", "VALE")
check("[4a] a ticker whose every fetched headline is irrelevant ends up with "
      "an empty (not missing, not raising) list", _kept_none == [])


# ======================================================================
# PART 5: fetch_all_feeds_relevance_filtered() - the real fetch
# wrapper, mocking the underlying individual fetchers (never a real
# network call).
# ======================================================================
print("PART 5: fetch_all_feeds_relevance_filtered() - end to end")

_captured_queries = []


def _fake_google_news(query, region="AU"):
    _captured_queries.append(query)
    if "stock" in query:
        return [_mk("Vale iron ore output rises")]
    return [_mk("Local club wins regional derby")]


_start = datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc)
with mock.patch.object(pne, "_fetch_yf_news", return_value=[]), \
     mock.patch.object(pne, "_fetch_asx_announcements", return_value=[]), \
     mock.patch.object(pne, "_fetch_gdelt", return_value=[]), \
     mock.patch.object(pne, "_fetch_newsapi", return_value=[]), \
     mock.patch.object(pne, "_fetch_google_news", side_effect=_fake_google_news):
    _log_lines = []
    _result = pne.fetch_all_feeds_relevance_filtered(
        "VALE", "Vale S.A.", _start, log=lambda m: _log_lines.append(m))
check("[5a] the query actually sent uses 'VALE stock', never bare 'VALE'",
      any("VALE stock" in q for q in _captured_queries) and not any(q == "VALE" for q in _captured_queries))
check("[5b] the kept result only has the relevant headline",
      len(_result) == 1 and _result[0]["title"] == "Vale iron ore output rises")
check("[5c] a 'fetched X, kept Y' log line was written",
      any("fetched" in line and "kept" in line for line in _log_lines))


# ======================================================================
# PART 6: cyclical_gems_ai_engine.fetch_company_headlines() and temp_
# setback_v2_ai_engine's own two fetch paths now call the relevance-
# filtered fetcher, never the plain _fetch_all_feeds()/_queries().
# ======================================================================
print("PART 6: wiring - cyclical_gems + temp_setback V2 both call the new fetcher")

import inspect
import cyclical_gems_ai_engine as gems
import temp_setback_v2_ai_engine as v2ai

_gems_src = inspect.getsource(gems.fetch_company_headlines)
check("[6a] cyclical_gems_ai_engine.fetch_company_headlines() calls the relevance-"
      "filtered fetcher, not the plain _fetch_all_feeds()",
      "fetch_all_feeds_relevance_filtered" in _gems_src and "pne._fetch_all_feeds(" not in _gems_src)

_v2_regular_src = inspect.getsource(v2ai.fetch_company_headlines)
check("[6b] temp_setback_v2_ai_engine.fetch_company_headlines() (the real nightly "
      "path) calls the relevance-filtered fetcher too",
      "fetch_all_feeds_relevance_filtered" in _v2_regular_src and "pne._fetch_all_feeds(" not in _v2_regular_src)

_v2_asof_src = inspect.getsource(v2ai.fetch_company_headlines_as_of)
check("[6c] temp_setback_v2_ai_engine.fetch_company_headlines_as_of() (GDELT-only) "
      "actually CALLS the '<ROOT> stock' query builder, never a real call to the "
      "plain _queries() (the docstring's own prose explaining that may still "
      "mention the old name, so this checks the real call line specifically)",
      "pne._queries_for_relevance_filtered_fetch(company_name, ticker)" in _v2_asof_src
      and "pne._queries(company_name, ticker)" not in _v2_asof_src)
check("[6d] the as-of path also runs results through relevant_headlines()",
      "relevant_headlines" in _v2_asof_src)

# TASK 126/127's own tests/_network_stub/sitecustomize.py REPLACES
# portfolio_news_engine._fetch_all_feeds at IMPORT TIME with a no-op
# stub (so no test can ever make an accidental real network call
# through it) - inspect.getsource() on the live, imported attribute
# would show the STUB's own body, not this module's real one. Read
# the real .py file straight off disk instead, sidestepping that.
with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "portfolio_news_engine.py")) as _f:
    _pne_file_src = _f.read()
_fetch_all_feeds_src = _pne_file_src.split("def _fetch_all_feeds(")[1].split("\n\n\n")[0]
check("[6e] portfolio_news_engine._fetch_all_feeds()/_queries() themselves are "
      "UNCHANGED on disk - still the plain bare-root query, still no relevance "
      "filter (the portfolio news page's own behaviour is untouched)",
      "_queries(name, ticker)" in _fetch_all_feeds_src and "relevant_headlines" not in _fetch_all_feeds_src)


# ======================================================================
# PART 7: cyclical_gems's real fetch_company_headlines() end-to-end,
# proving the VALE case through the actual production function (not
# just the portfolio_news_engine helper directly).
# ======================================================================
print("PART 7: cyclical_gems_ai_engine.fetch_company_headlines() end-to-end (VALE)")

with mock.patch.object(pne, "fetch_all_feeds_relevance_filtered",
                        return_value=[_mk("Vale iron ore output rises", date=datetime.datetime(
                            2026, 12, 1))]) as _mock_fetch:
    _gems_headlines = gems.fetch_company_headlines("VALE", "Vale S.A.", now=datetime.datetime(
        2026, 12, 15, tzinfo=datetime.timezone.utc))
check("[7a] fetch_company_headlines() calls the relevance-filtered fetcher with "
      "the real ticker/company name", _mock_fetch.call_args[0][:2] == ("VALE", "Vale S.A."))
check("[7b] never drops the ticker even with a thin result - 1 real headline comes through",
      len(_gems_headlines) == 1 and _gems_headlines[0]["title"] == "Vale iron ore output rises")

with mock.patch.object(pne, "fetch_all_feeds_relevance_filtered", return_value=[]):
    _gems_empty = gems.fetch_company_headlines("VALE", "Vale S.A.", now=datetime.datetime(
        2026, 12, 15, tzinfo=datetime.timezone.utc))
check("[7c] zero kept headlines still returns a valid (empty) list, never raises, "
      "never blocks the ticker", _gems_empty == [])


print()
print("=" * 70)
print(f"TASK 127 PART B NEWS QUERY NOISE RESULTS: {passed} passed, {failed} failed")
print("=" * 70)
sys.exit(0 if failed == 0 else 1)
