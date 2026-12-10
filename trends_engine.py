"""
trends_engine.py

Per-ticker "is anyone searching/talking about this stock right now" score,
combined from two sources:
  - Google Trends search interest (via trendspy, no key needed)
  - NewsAPI mention count, past 7 days (needs the same NewsAPI key used for
    News Score - see news_engine.py)

NOTE ON THE SWITCH FROM pytrends: this used to run on `pytrends`, which was
archived in April 2025 and is now broken - Google changed its session/cookie
flow, so pytrends' first call returns a 429 before ever reaching real data.
That almost certainly means Trend Score has been silently returning 0 for a
while, the same "silent zero" issue News Score had (see news_engine.py).
`trendspy` is a maintained replacement that handles the current flow
correctly as of this writing - but it's ALSO sitting on an unofficial Google
endpoint, so if Google changes something again, this could break the same
way. Every call here fails safe (returns 0), so a future break shows up as
"Trend Score always 0" again, not a crashed app - same contract as before.

NOTE ON THE SWITCH FROM REDDIT: the Reddit-mentions half used to query
Reddit's public search.json endpoint (no key needed). Reddit deprecated
anonymous access to its .json endpoints on 28 May 2026 (see mood_engine.py's
docstring for details) - every unauthenticated request now gets a flat 403,
no workaround short of OAuth. NewsAPI mention count (last 7 days, reusing
the key already configured for News Score) took its place. This does mean
Trend Score's second half and News Score now both draw on NewsAPI - Trend
Score uses a strict rolling 7-day window (site-wide "buzz this week"), while
News Score uses NewsAPI's own default window (looser, ~30 days on the free
tier) - so they're not identical reads, but they're not fully independent
signals anymore either, unlike the old Reddit-vs-NewsAPI split.

TASK 95 (Director-directed, 10 Dec 2026): verified live 5 Dec 22:30-
23:20 UTC - trendspy's own rate limit ("Too many rate limit errors
(429)") fires in BURSTS, root-caused to nightly_scan.py's own batch
jobs (analyze_ticker_lite's full-mode branch, run_attention_topup)
each calling get_trend_score() LIVE, once per ticker, in a tight loop
- NOT to ordinary page-view traffic, which is far lower-frequency.
Those two batch call sites now pass live_google=False (see get_trend_
score()'s own docstring) so they read trend_score_store.py's own
last-good cache instead of ever calling Google Trends live - a batch
job can no longer burst the endpoint, whatever the universe size.
Page views stay live, but a live failure now falls back to that same
last-good store (recorded by this module's own most recent live
success) rather than a bare 0 - see get_google_trend_score()'s own
docstring. request_delay is also doubled (1.0s -> 2.0s) for whatever
live traffic remains. NewsAPI's own half was never the burst source
and is unaffected by any of this.
"""

from datetime import datetime, timedelta, timezone

import streamlit as st

import trend_score_store

_client = None

# TASK 95 (Director-directed, 10 Dec 2026, live case): verified live
# 5 Dec 22:30-23:20 UTC - trendspy "Too many rate limit errors (429)"
# in bursts, root-caused to nightly_scan.py's own batch jobs
# (analyze_ticker_lite/run_attention_topup) each calling this live,
# once per ticker, in a tight loop. 2.0s (double trendspy's own 1.0s
# default) spaces out the requests THIS process still makes live (page
# views only, after the fix below) - a real, but much smaller,
# mitigation on top of batch jobs no longer calling live at all.
_REQUEST_DELAY_SECONDS = 2.0


def _get_client():
    global _client
    if _client is None:
        from trendspy import Trends
        _client = Trends(request_delay=_REQUEST_DELAY_SECONDS)
    return _client


@st.cache_data(ttl=86400, show_spinner=False, max_entries=400)
def get_google_trend_score(keyword):
    """Google Trends interest-over-time value (0-100 scale) for `keyword`,
    most recent point in the last 3 months. Returns (0, False) when the
    call succeeds but genuinely has nothing to report (no data for this
    keyword) - a real reading, not a failure.

    TASK 95 (10 Dec 2026): on a failure (rate limit, broken session
    flow, network issue), this now falls back to trend_score_store's
    own last-good value for this keyword (recorded by this exact
    function's own most recent SUCCESS, below) instead of a bare 0 -
    returns (last_good_value, False), no banner, since a possibly-
    stale-but-real reading is more honest than a flat 0 with no
    disclosure. Returns (0, True) ONLY when the call raised AND there
    is no last-good value at all for this keyword yet - see get_trend_
    score's own docstring for why the caller needs that distinction.
    Logs "[trend] <keyword> google 429" on every live failure, whether
    or not a last-good fallback was available, so a burst is visible in
    Railway logs either way.

    Cached (24-hour TTL, keyed by keyword - widened from 30 minutes by
    TASK 95, since a page-view caller re-fetching the same ticker's
    search interest more than once a day gains nothing real and only
    adds to this already-fragile unofficial endpoint's own request
    volume) - trendspy sits on an unofficial Google endpoint that's
    already known to be fragile under aggressive request patterns (see
    module docstring), so on top of avoiding redundant refetches for a
    popular ticker, this also directly reduces how often this app hits
    that endpoint under concurrent traffic.
    """
    try:
        tr = _get_client()
        data = tr.interest_over_time([keyword])
        if data is None or data.empty or keyword not in data.columns:
            return 0, False
        value = int(data[keyword].iloc[-1])
        trend_score_store.learn(keyword, value)
        return value, False
    except Exception:
        print(f"[trend] {keyword} google 429")
        last_good = trend_score_store.get(keyword)
        if last_good is not None:
            return last_good, False
        return 0, True


def get_google_trend_score_cached_only(keyword):
    """(value, False) read ONLY from trend_score_store - NEVER calls
    Google Trends live. TASK 95 (10 Dec 2026): nightly_scan.py's own
    batch jobs (analyze_ticker_lite in full/attention_lite=False mode,
    run_attention_topup) used to call get_google_trend_score() live
    once per ticker in a tight loop - the exact burst source that
    tripped trendspy's own rate limit. Those two call sites now go
    through this instead: 0 for a keyword with no last-good value yet
    (not a failure - this function never even attempts a live fetch,
    so there is nothing to have failed; that keyword simply has no
    stored reading until some page view for it succeeds), or the
    stored last-good value otherwise. `False` (never flagged) either
    way - nightly_scan.py's own batch path has no UI to surface a
    disclosure through anyway (see its own comment at the call site),
    and "no data yet for a ticker nobody has viewed" is not itself an
    error."""
    value = trend_score_store.get(keyword)
    return (value, False) if value is not None else (0, False)


@st.cache_data(ttl=10800, show_spinner=False, max_entries=400)
def get_news_trend_score(keyword, api_key=None):
    """Count of NewsAPI articles mentioning `keyword`, strictly in the last 7
    days - the crowd-attention signal that used to come from Reddit mentions
    (see module docstring). Needs a NewsAPI key - pass api_key through from
    app.py's "NewsAPI Key" box (same key News Score uses); returns (0,
    False) if none is available - a missing key is an expected, configured
    state, not a failure. Returns (0, True) only on an actual fetch failure
    (rate limit, network issue) - this is still a nice-to-have signal,
    never something that should break a scan, but the caller can now tell
    "fetch broke" apart from "zero real mentions."

    Cached at the same longer 3-hour TTL as news_engine.get_news_score(),
    for the same reason: this also spends NewsAPI's free-tier daily quota,
    which is shared across every visitor to this site."""
    if not api_key:
        return 0, False
    try:
        from newsapi import NewsApiClient
        client = NewsApiClient(api_key=api_key)
        since = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d")
        resp = client.get_everything(
            q=keyword, language="en", from_param=since, page_size=100
        )
        return len(resp.get("articles", [])), False
    except Exception:
        return 0, True


def get_trend_score(keyword, api_key=None, live_google=True):
    """Combined score: Google Trends interest + NewsAPI mention count (past
    7 days). `api_key`, if passed, is the NewsAPI key from app.py - without
    it, the NewsAPI half is always (0, False) and this is Google Trends
    alone.

    Returns (score, failed). `failed=True` means at least one half's fetch
    actually raised and silently fell back to 0 - as opposed to a
    legitimate zero (no search interest, no matching articles, or simply
    no NewsAPI key configured). Root-caused live on CPRT (2026-08-30): the
    Comparison table showed Discovery=68 while the Deep Dive page for the
    same ticker, computed moments later, showed 89 - a fresh scan matched
    Deep Dive exactly, confirming the 68 reading was this exact silent
    fallback (Trend Score's Google half briefly failed and returned 0
    instead of its real ~21), not a bug in the Discovery formula or the
    caching architecture. Callers use `failed` to disclose that instead of
    presenting a fetch failure as if it were a confirmed reading.

    `live_google` (TASK 95, 10 Dec 2026): True (the default - unchanged
    for every existing caller, all of them page-view call sites in
    deep_dive_engine.py/app.py) calls Google Trends live, same as
    before this task. nightly_scan.py's own two batch-job call sites
    (analyze_ticker_lite's full-mode branch, run_attention_topup) now
    pass False - get_google_trend_score_cached_only() is used instead
    of a live fetch, so a batch job can never burst the endpoint again,
    whatever the universe size. The NewsAPI half is NEVER affected by
    this flag - it was never the burst source (see trends_engine.py's
    own module docstring)."""
    if live_google:
        google_value, google_failed = get_google_trend_score(keyword)
    else:
        google_value, google_failed = get_google_trend_score_cached_only(keyword)
    news_value, news_failed = get_news_trend_score(keyword, api_key=api_key)
    return google_value + news_value, (google_failed or news_failed)
