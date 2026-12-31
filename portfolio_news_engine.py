"""
portfolio_news_engine.py

News Intelligence for "My Portfolio" holdings - ported from the desktop
Portfolio Health Monitor app's news_sources.py + news_intel_engine.py +
news_store.py, adapted for a multi-tenant web app:

  - STORAGE: the desktop app kept one JSON file per ticker under
    ./data/news/. News about a ticker is the same regardless of which
    signed-in user holds it, so here it's one shared SQLite table (same
    DB/volume convention as every other store in this app) keyed by
    (ticker, dedup_key) - a global cache, not per-user. Only the
    RELEVANCE check (thesis drivers) is evaluated per holding, at read
    time, from that shared event pool.
  - RATE LIMITING (new - the desktop app was a manually-run script, this
    is a website that re-executes on every click): a holding's feeds are
    only actually re-queried if the last fetch was more than
    REFETCH_STALE_HOURS ago (see news_fetch_log). Every render still
    reclassifies whatever's already stored - fresh classification is
    cheap and lets a thesis-driver edit re-apply instantly - only the
    network calls are throttled.

Same idea as the original: NOT ALL NEWS IS EQUAL. Every headline is
classified on two axes - SEVERITY (noise -> temporary -> material ->
thesis-breaking) and RELEVANCE (does it touch this holding's thesis?) -
and only news that is BOTH relevant AND at least material is allowed to
move the News Risk Score (0-100, starts at 100, pulled down by relevant
bad news, recency-weighted, capped per day so five outlets covering one
event can't quintuple the penalty).

Feeds (each wrapped so a dead/slow one returns [] instead of breaking a
run - same philosophy as the source app):
    GDELT        free, HISTORICAL (back to the purchase date) - the
                 backbone of "news since you bought this".
    ASX          official announcements for .AX tickers.
    Google News  RSS, breadth on recent coverage, no key.
    NewsAPI      optional - same NEWS_API_KEY resolution (st.secrets or
                 env var) this site's own news_engine.py already uses;
                 skipped entirely if no key is configured.
    yfinance     the ticker's own recent news feed, already a site
                 dependency.
"""

import concurrent.futures
import datetime as _dt
import os
import re
import sqlite3
import threading
import time
import unicodedata
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

import requests
import yfinance as yf

import asx_announcements
import asx_code_status_store
import owner_alerts_store

REFETCH_STALE_HOURS = 6
_UA = {"User-Agent": "StocksDeepDive/1.0 (+https://stocksdeepdive.com)"}
_TIMEOUT = 10

# TASK 131 PART B (Director-directed, owner-approved, 30 Dec 2026) -
# live symptom: a stored headline title (Vale SA (VALE.US)) rendered
# one character per line in the "C6. Headline relevance check" admin
# panel - TASK 129 Part E's own fix (wrapping a bare string into a
# list before "; ".join()) was NOT the cause here; the TITLE TEXT
# ITSELF carried hidden characters between its own letters (a known
# failure mode of some news aggregators/RSS feeds - zero-width
# spaces/joiners, a BOM, a soft hyphen, or a Unicode line/paragraph
# separator used in place of an ordinary space). ONE shared helper,
# called by every fetcher below right where it extracts a raw title
# from its own source, so this is fixed for the AI input and the
# relevance filter - not just the display, which only happened to be
# where it was FIRST noticed:
#   1. Unicode NFKC normalization (collapses compatibility/
#      presentation-form variants to their ordinary equivalents).
#   2. Strips every Unicode category Cf ("format") character - this
#      ALONE covers zero-width space/non-joiner/joiner (U+200B/C/D),
#      the BOM (U+FEFF), and the soft hyphen (U+00AD) in one pass,
#      since all five share that one Unicode category.
#   3. Turns every line separator (U+2028), paragraph separator
#      (U+2029), and ordinary newline/carriage-return into a plain
#      space (category Cf's own filter does NOT catch these - they're
#      categories Zl/Zp, not Cf).
#   4. Collapses any run of whitespace left behind by the above into
#      one space, then strips the ends.
# Title text that was already clean round-trips through this
# unchanged.
_HEADLINE_LINE_PARA_SEP_RE = re.compile(r"[\u2028\u2029\r\n]+")
_HEADLINE_WHITESPACE_RE = re.compile(r"\s+")

# TASK 131 FIX (Director-directed, owner-approved, 31 Dec 2026) - item
# 2: logs a repr() before/after line for every headline whose title
# this function actually changes, so a live hidden-character case
# (like VALE's own) can be confirmed from the logs rather than
# guessed at. Capped at _HEADLINE_CHANGE_LOG_CAP lines PER PROCESS
# (a module-level counter, not per-ticker/per-run) so a feed that
# returns hundreds of titles with, say, a BOM on every one can never
# flood the log - this module never restarts mid-scan, so "per
# process" and "per nightly run" are the same thing in practice.
_HEADLINE_CHANGE_LOG_CAP = 20
_headline_change_log_count = 0


def _normalize_headline_title(title, log=print, ticker=None, source=None):
    if not title:
        return title
    t = unicodedata.normalize("NFKC", title)
    t = "".join(ch for ch in t if unicodedata.category(ch) != "Cf")
    t = _HEADLINE_LINE_PARA_SEP_RE.sub(" ", t)
    t = _HEADLINE_WHITESPACE_RE.sub(" ", t)
    result = t.strip()
    if result != title:
        global _headline_change_log_count
        if _headline_change_log_count < _HEADLINE_CHANGE_LOG_CAP:
            _headline_change_log_count += 1
            log(f"[portfolio_news_engine] headline title normalized "
                f"(ticker={ticker!r}, source={source!r}): "
                f"{title!r} -> {result!r}")
    return result


def is_health_news_v2_live():
    """PART B STEP B3 (Director, 6 Oct 2026): the switch - same unset/
    ""/0/off=OFF, 1/on=ON pattern as currency_view_engine.
    is_currency_view_live()/top100_engine.is_backfill_live()/
    financials_classifier.is_financials_store_live(). Re-read on every
    call (cheap - one env var lookup) so Andrew's own go takes effect
    on the next request without a redeploy. Claude Code never sets
    this - the Director does, on Railway, after Andrew has checked the
    STEP B2 owner-only comparison panel."""
    raw = (os.environ.get("HEALTH_NEWS_V2_LIVE") or "").strip().lower()
    return raw in ("1", "on")


def _data_dir():
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


DB_PATH = os.path.join(_data_dir(), "stocksdeepdive.db")


def _conn():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    # Audit fix 2.9: see metrics_store.py's identical comment - same
    # shared stocksdeepdive.db file, same WAL rationale.
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS news_events (
            ticker TEXT NOT NULL,
            dedup_key TEXT NOT NULL,
            event_date TEXT,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            publisher TEXT NOT NULL DEFAULT '',
            link TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT '',
            domain TEXT NOT NULL DEFAULT '',
            fetched_at TEXT NOT NULL,
            PRIMARY KEY (ticker, dedup_key)
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS news_fetch_log (
            ticker TEXT PRIMARY KEY,
            last_fetched_at TEXT NOT NULL
        )"""
    )
    return conn


def _now():
    return _dt.datetime.utcnow()


def _iso(dt):
    return dt.isoformat() if isinstance(dt, _dt.datetime) else None


def _dedup_key(title, date):
    t = (title or "").strip().lower()
    t = "".join(ch for ch in t if ch.isalnum() or ch == " ")
    t = " ".join(t.split())[:70]
    day = date.strftime("%Y-%m-%d") if isinstance(date, _dt.datetime) else "undated"
    return f"{day}|{t}"


# --------------------------------------------------------------------------- #
# Persistent event store (shared across every user holding this ticker)
# --------------------------------------------------------------------------- #

def _load_events(ticker):
    with _conn() as conn:
        rows = conn.execute(
            "SELECT event_date, title, description, publisher, link, source, domain "
            "FROM news_events WHERE ticker = ?", (ticker,),
        ).fetchall()
    out = []
    for d, title, desc, pub, link, source, domain in rows:
        date = None
        if d:
            try:
                date = _dt.datetime.fromisoformat(d)
            except Exception:
                date = None
        out.append({"date": date, "title": title, "description": desc,
                     "publisher": pub, "link": link, "source": source, "domain": domain})
    return out


def _merge_and_save(ticker, fresh_events, max_keep=800):
    """Merge freshly-fetched items into the stored history, de-dup by
    (day, normalised title), prefer the richer record (one with a real
    date), prune to the newest `max_keep`, persist, return the merged
    list."""
    existing = _load_events(ticker)
    by_key = {}
    for e in existing + fresh_events:
        k = _dedup_key(e.get("title"), e.get("date"))
        prev = by_key.get(k)
        if prev is None or (not prev.get("date") and e.get("date")):
            by_key[k] = e
    merged = list(by_key.values())
    merged.sort(key=lambda e: e.get("date") or _dt.datetime.min, reverse=True)
    merged = merged[:max_keep]

    now_iso = _iso(_now())
    with _conn() as conn:
        conn.execute("DELETE FROM news_events WHERE ticker = ?", (ticker,))
        conn.executemany(
            "INSERT OR REPLACE INTO news_events "
            "(ticker, dedup_key, event_date, title, description, publisher, "
            " link, source, domain, fetched_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            [
                (ticker, _dedup_key(e.get("title"), e.get("date")), _iso(e.get("date")),
                 e.get("title") or "", e.get("description") or "", e.get("publisher") or "",
                 e.get("link") or "", e.get("source") or "", e.get("domain") or "", now_iso)
                for e in merged
            ],
        )
    return merged


def _should_refetch(ticker, max_age_hours=REFETCH_STALE_HOURS):
    with _conn() as conn:
        row = conn.execute(
            "SELECT last_fetched_at FROM news_fetch_log WHERE ticker = ?", (ticker,)
        ).fetchone()
    if not row:
        return True
    try:
        last = _dt.datetime.fromisoformat(row[0])
    except Exception:
        return True
    return (_now() - last) > _dt.timedelta(hours=max_age_hours)


def _mark_fetched(ticker):
    now_iso = _iso(_now())
    with _conn() as conn:
        conn.execute(
            "INSERT INTO news_fetch_log (ticker, last_fetched_at) VALUES (?, ?) "
            "ON CONFLICT(ticker) DO UPDATE SET last_fetched_at = excluded.last_fetched_at",
            (ticker, now_iso),
        )


def _claim_fetch(ticker, max_age_hours=REFETCH_STALE_HOURS):
    """Atomic check-and-claim, replacing the separate _should_refetch() /
    _mark_fetched() pair at the actual call site below (both functions are
    left in place since other code may still reason about staleness alone,
    but the fetch path itself now uses this instead).

    Audit fix 2.6: _should_refetch/_mark_fetched used to be independent,
    non-atomic reads/writes with the mark happening AFTER the fetch
    completed - two users loading the same held ticker within the same
    few seconds (most likely right after a redeploy, when the fetch log
    is empty) both saw "stale" and both triggered a full 5-feed news
    fetch concurrently.

    This claims the row (writes last_fetched_at = now) BEFORE fetching,
    inside a single BEGIN IMMEDIATE transaction, which takes SQLite's
    write lock up front - a second concurrent caller's BEGIN IMMEDIATE
    blocks until the first one commits its claim, then reads the
    just-updated (fresh) timestamp and correctly backs off instead of
    fetching again. Returns True if THIS caller won the claim and should
    proceed to fetch; False if another caller already claimed it (or it's
    genuinely still fresh) - the caller should read the already-stored
    events instead, same as the old is-fresh path."""
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.isolation_level = None  # manual transaction control
    try:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS news_fetch_log (
                ticker TEXT PRIMARY KEY,
                last_fetched_at TEXT NOT NULL
            )"""
        )
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT last_fetched_at FROM news_fetch_log WHERE ticker = ?", (ticker,)
        ).fetchone()
        due = True
        if row:
            try:
                last = _dt.datetime.fromisoformat(row[0])
                due = (_now() - last) > _dt.timedelta(hours=max_age_hours)
            except Exception:
                due = True
        if due:
            now_iso = _iso(_now())
            conn.execute(
                "INSERT INTO news_fetch_log (ticker, last_fetched_at) VALUES (?, ?) "
                "ON CONFLICT(ticker) DO UPDATE SET last_fetched_at = excluded.last_fetched_at",
                (ticker, now_iso),
            )
        conn.execute("COMMIT")
        return due
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# Feed fetchers (ported near-verbatim from the desktop app's news_sources.py)
# --------------------------------------------------------------------------- #

def _fetch_gdelt(query, start_dt, end_dt=None, max_records=120):
    end_dt = end_dt or _now()
    params = {
        "query": f'"{query}"', "mode": "artlist", "format": "json",
        "maxrecords": str(max_records), "sort": "datedesc",
        "startdatetime": start_dt.strftime("%Y%m%d%H%M%S"),
        "enddatetime": end_dt.strftime("%Y%m%d%H%M%S"),
    }
    try:
        r = requests.get("https://api.gdeltproject.org/api/v2/doc/doc",
                          params=params, headers=_UA, timeout=_TIMEOUT)
        if r.status_code != 200 or not r.text.strip().startswith("{"):
            return []
        out = []
        for a in (r.json() or {}).get("articles", []) or []:
            title = _normalize_headline_title(a.get("title") or "", ticker=query, source="gdelt")
            if not title:
                continue
            out.append({
                "title": title, "description": "", "publisher": a.get("domain", "") or "GDELT",
                "link": a.get("url", ""), "published": _parse_gdelt_date(a.get("seendate")),
                "source": "gdelt", "domain": a.get("domain", ""),
            })
        return out
    except Exception:
        return []


def _parse_gdelt_date(s):
    if not s:
        return None
    try:
        return _dt.datetime.strptime(s[:15], "%Y%m%dT%H%M%S")
    except Exception:
        try:
            return _dt.datetime.strptime(s[:8], "%Y%m%d")
        except Exception:
            return None


def _fetch_asx_announcements(ticker, count=80):
    """Fix 11 (2026-09-01): fetches via the shared asx_announcements.fetch()
    (insider_engine.py's ASX path uses the exact same module) - the JSON
    endpoint this used to call directly returns 404 for every ticker; see
    asx_announcements.py's own docstring for the replacement source.
    `count` is kept in the signature for call-site compatibility but is
    no longer used - the replacement endpoint is windowed by `period`
    (asx_announcements.fetch's own default, "M6" = 6 months) rather than
    a row-count cap.

    TASK 136 (Director-directed, owner-approved, 31 Dec 2026): a code
    ASX itself reports as retired (asx_announcements.AsxCodeNotInUse)
    is "not listed on ASX" - a real, stable fact about the ticker, not
    a fetch failure, so it's never logged as an error and never
    retried for 30 days (asx_code_status_store's own cache, shared
    with insider_engine.refresh_asx() - checked FIRST, before any
    network call this run)."""
    if not ticker.upper().endswith(".AX"):
        return []
    code = ticker.split(".")[0].upper()
    if not asx_code_status_store.should_recheck(ticker):
        return []
    try:
        data = asx_announcements.fetch(code, period="M6")
    except asx_announcements.AsxCodeNotInUse as e:
        asx_code_status_store.set_not_in_use(ticker, past_companies=e.past_companies)
        owner_alerts_store.add_alert(
            "asx_code_not_in_use",
            f"{ticker}: ASX code {e.code} is not in use"
            + (f" (previously: {', '.join(e.past_companies)})" if e.past_companies else ""),
            priority=owner_alerts_store.PRIORITY_NORMAL,
            dedup_key=f"asx_code_not_in_use:{ticker.upper()}",
        )
        return []
    except asx_announcements.AsxFetchError as e:
        # A detected failure (WAF rejection page, non-200, unrecognized
        # page shape) must never be silently read as "no ASX news" - so
        # this is logged, distinctly from a genuine empty result - but
        # still returns [] like every other feed in this module does on
        # failure (see the module docstring's "each wrapped so a dead/
        # slow one returns [] instead of breaking a run").
        print(f"[portfolio_news_engine] ASX announcements fetch failed for {ticker}: {e}")
        return []
    except Exception:
        return []

    out = []
    for a in data:
        headline = _normalize_headline_title(a.get("headline") or "", ticker=ticker, source="asx")
        if not headline:
            continue
        title = f"[ASX] {headline}" + (" (price-sensitive)" if a.get("price_sensitive") else "")
        out.append({
            "title": title, "description": headline, "publisher": f"ASX:{code}",
            "link": a.get("pdf_url") or "",
            "published": _parse_asx_date(a.get("date")),
            "source": "asx", "domain": "asx.com.au",
        })
    return out


def _parse_asx_date(s):
    if not s:
        return None
    s = str(s)
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d",
                "%d/%m/%Y %H:%M:%S", "%d/%m/%Y"):
        try:
            return _dt.datetime.strptime(s[:19], fmt)
        except Exception:
            continue
    return None


def _fetch_google_news(query, region="AU"):
    hl = "en-AU" if region == "AU" else "en-US"
    ceid = "AU:en" if region == "AU" else "US:en"
    try:
        r = requests.get(
            "https://news.google.com/rss/search",
            params={"q": query, "hl": hl, "gl": region, "ceid": ceid},
            headers=_UA, timeout=_TIMEOUT,
        )
        if r.status_code != 200:
            return []
        try:
            root = ET.fromstring(r.text)
        except Exception:
            return []
        out = []
        for item in root.iter("item"):
            title = _normalize_headline_title((item.findtext("title") or "").strip(),
                                               ticker=query, source="googlenews")
            if not title:
                continue
            src = item.find("{*}source")
            publisher = (src.text if src is not None else None) or "Google News"
            out.append({
                "title": title, "description": (item.findtext("description") or "")[:400],
                "publisher": publisher, "link": item.findtext("link") or "",
                "published": _parse_rfc822(item.findtext("pubDate")),
                "source": "googlenews", "domain": "",
            })
        return out
    except Exception:
        return []


def _parse_rfc822(s):
    if not s:
        return None
    try:
        dt = parsedate_to_datetime(s)
        return dt.replace(tzinfo=None) if dt else None
    except Exception:
        return None


def _newsapi_key():
    try:
        import streamlit as st
        if "NEWS_API_KEY" in st.secrets:
            return st.secrets["NEWS_API_KEY"]
    except Exception:
        pass
    return os.environ.get("NEWS_API_KEY", "")


def _fetch_newsapi(query, from_dt=None, page_size=80):
    api_key = _newsapi_key()
    if not api_key:
        return []
    params = {"q": query, "language": "en", "sortBy": "publishedAt",
              "pageSize": min(page_size, 100), "apiKey": api_key}
    if from_dt:
        earliest = _now() - _dt.timedelta(days=29)  # free tier: ~30d history only
        params["from"] = max(from_dt, earliest).strftime("%Y-%m-%d")
    try:
        r = requests.get("https://newsapi.org/v2/everything", params=params,
                          headers=_UA, timeout=_TIMEOUT)
        if r.status_code != 200:
            return []
        out = []
        for a in (r.json() or {}).get("articles", []) or []:
            title = _normalize_headline_title(a.get("title") or "", ticker=query, source="newsapi")
            if not title:
                continue
            out.append({
                "title": title, "description": a.get("description") or "",
                "publisher": (a.get("source") or {}).get("name", "NewsAPI"),
                "link": a.get("url", ""), "published": _parse_iso(a.get("publishedAt")),
                "source": "newsapi", "domain": "",
            })
        return out
    except Exception:
        return []


def _parse_iso(s):
    if not s:
        return None
    try:
        return _dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).replace(tzinfo=None)
    except Exception:
        return None


def _fetch_yf_news(ticker):
    """yfinance's `.news` schema has shifted across releases (a nested
    'content' dict in newer versions, flatter keys in older ones) -
    handled defensively, per item, so one malformed entry never drops the
    rest."""
    out = []
    try:
        raw = yf.Ticker(ticker).news or []
    except Exception:
        return out
    for it in raw:
        try:
            content = it.get("content") if isinstance(it.get("content"), dict) else it
            title = _normalize_headline_title(
                (content.get("title") or it.get("title") or "").strip(),
                ticker=ticker, source="yfinance")
            if not title:
                continue
            link = ""
            ctu = content.get("clickThroughUrl")
            if isinstance(ctu, dict):
                link = ctu.get("url") or ""
            link = link or it.get("link") or ""
            publisher = "Yahoo Finance"
            provider = content.get("provider")
            if isinstance(provider, dict) and provider.get("displayName"):
                publisher = provider["displayName"]
            elif it.get("publisher"):
                publisher = it["publisher"]
            pub_date = _parse_iso(content.get("pubDate") or content.get("displayTime"))
            if pub_date is None and it.get("providerPublishTime"):
                try:
                    pub_date = _dt.datetime.utcfromtimestamp(int(it["providerPublishTime"]))
                except Exception:
                    pub_date = None
            out.append({
                "title": title, "description": content.get("summary", "") or "",
                "publisher": publisher, "link": link, "published": pub_date,
                "source": "yfinance", "domain": "",
            })
        except Exception:
            continue
    return out


def _queries(name, ticker):
    qs = []
    if name:
        qs.append(name)
    root = ticker.split(".")[0]
    # 1b fix: never search on the bare ticker root when it's a plain
    # English/boilerplate word (e.g. "GOLD") - that alone was pulling in
    # every unrelated story containing the word, not just this holding's.
    if (root and root.upper() not in {q.upper() for q in qs}
            and root.lower() not in _NON_DISTINCTIVE_WORDS):
        qs.append(root)
    return qs


def _fetch_all_feeds(ticker, name, start_dt, end_dt=None):
    end_dt = end_dt or _now()
    region = "AU" if ticker.upper().endswith(".AX") else "US"
    items = list(_fetch_yf_news(ticker))
    items += _fetch_asx_announcements(ticker)
    for q in _queries(name, ticker):
        items += _fetch_gdelt(q, start_dt, end_dt, max_records=150)
        items += _fetch_google_news(q, region=region)
        items += _fetch_newsapi(q, from_dt=start_dt)
    return items


# --------------------------------------------------------------------------- #
# TASK 127 PART B (Director-directed, owner-approved, 30 Dec 2026) - a root
# cause confirmed by the owner's own live cyclical_gems VALE test: _queries()
# above searches the bare ticker root ("VALE") as its own, second query -
# when that root happens to be a common word (a surname, a place name, a
# sports club), it pulls in every unrelated story that merely contains it.
# _NON_DISTINCTIVE_WORDS already excludes OBVIOUS English words (TASK 1b's
# own "GOLD" fix), but can never enumerate every real-world name collision
# ("VALE" isn't an English word, so it was never on that list, and never
# could be without the list growing unboundedly).
#
# Fix, for cyclical_gems_ai_engine.py and temp_setback_v2_ai_engine.py's own
# headline fetch ONLY - _fetch_all_feeds()/_queries() above are UNCHANGED,
# so the portfolio news page (and V1's own temp_setback_ai_engine.py, which
# never called _queries() to begin with) are completely untouched:
#   1. The bare-ticker-root query becomes "<ROOT> stock" - never the bare
#      root alone - biasing the search itself toward financial content.
#   2. Every result (however it was found) is passed through relevant_
#      headlines() below - a second, independent filter requiring the
#      headline's own TITLE to mention the company's own distinctive name
#      word(s) or the ticker root - reusing _is_relevant() (the SAME
#      relevance check the portfolio page's own severity classifier
#      already uses) rather than re-deriving the logic a second time.
# Never drops a ticker to zero - this returns whatever survives (possibly
# an empty list); each caller's own "never drop a ticker" handling is
# unchanged by this filter.
# --------------------------------------------------------------------------- #

def _queries_for_relevance_filtered_fetch(name, ticker):
    """Same shape as _queries() but the bare ticker root query becomes
    "<ROOT> stock" - never the bare root alone."""
    qs = []
    if name:
        qs.append(name)
    root = ticker.split(".")[0]
    if root and root.upper() not in {q.upper() for q in qs}:
        qs.append(f"{root} stock")
    return qs


def relevant_headlines(items, name, ticker):
    """Drops any item whose own TITLE mentions neither the company
    name's distinctive word(s) nor the ticker root - reuses _is_
    relevant()'s own exact check (thesis_drivers=[], since neither
    caller here has any to pass)."""
    return [item for item in items
            if _is_relevant(item.get("title") or "", name, ticker, [], item.get("source"))]


def fetch_all_feeds_relevance_filtered(ticker, name, start_dt, end_dt=None, log=print):
    """cyclical_gems_ai_engine.py/temp_setback_v2_ai_engine.py's own
    headline fetch (regular, current-news path) - see this section's
    own module-level comment above for the full rationale. Logs
    "fetched X, kept Y" per call, per the Director's own "Log fetched
    vs kept per run" instruction."""
    end_dt = end_dt or _now()
    region = "AU" if ticker.upper().endswith(".AX") else "US"
    items = list(_fetch_yf_news(ticker))
    items += _fetch_asx_announcements(ticker)
    for q in _queries_for_relevance_filtered_fetch(name, ticker):
        items += _fetch_gdelt(q, start_dt, end_dt, max_records=150)
        items += _fetch_google_news(q, region=region)
        items += _fetch_newsapi(q, from_dt=start_dt)
    kept = relevant_headlines(items, name, ticker)
    log(f"[portfolio_news_engine] {name or ticker}: headlines fetched {len(items)}, kept {len(kept)}")
    return kept


# --------------------------------------------------------------------------- #
# TASK 122 (Director-directed, urgent, 27 Dec 2026) Part A - a NEW, additive
# headline-fetch orchestration used by temp_setback_ai_engine.py and
# industries_ai_engine.py ONLY (see each module's own fast_headlines() call
# site). _fetch_all_feeds() above, and every one of its own existing
# callers, is left completely unchanged - this is a second, parallel
# strategy built on the SAME individual fetchers (_fetch_yf_news/
# _fetch_asx_announcements/_fetch_google_news/_fetch_gdelt/_fetch_newsapi),
# never a new fetcher of its own, per CLAUDE.md's "reuse rather than
# re-derive" precedent.
#
# Root cause this fixes (live logs, confirmed by reading the code): the
# old design called up to 8 fetchers ONE AFTER ANOTHER per ticker/industry,
# each with its own 10s HTTP timeout, inside a single outer round/loop
# timeout far shorter than that worst case - so almost everything got
# dropped, every run, in production (where it's sandbox has no network
# access to test against). The fix: run the FAST sources in parallel with
# a short per-source timeout, and only reach for the two slow/rate-limited
# sources (GDELT, NewsAPI) when the fast sources didn't already return
# enough - and cap the work those two can do globally across an entire
# run, not per item, since GDELT's own published rate limit and NewsAPI's
# free-tier daily cap are both PROCESS-wide limits, not per-ticker ones.
# --------------------------------------------------------------------------- #

FAST_SOURCE_TIMEOUT_SECONDS = 6
MIN_HEADLINES_BEFORE_SLOW_SOURCES = 5

# GDELT's own published rate limit: no more than one request every 5s.
# Enforced with a single process-wide lock + last-call timestamp so EVERY
# caller across EVERY ticker/industry in a run - however many threads are
# fetching in parallel - is serialized onto this one global throttle,
# never a per-caller copy of it (a per-caller lock would let N parallel
# callers each make their own call every 5s, i.e. N requests/5s, not one).
GDELT_MIN_INTERVAL_SECONDS = 5.0
_gdelt_rate_lock = threading.Lock()
_gdelt_last_call_monotonic = [0.0]

# NewsAPI free tier: 100 requests/day. Kept well under that (80) so a
# busy day never risks tipping the account into a 24h lockout; counted
# per UTC calendar day, process-wide, and reset automatically on day
# rollover. NOTE: this is an in-memory counter - it resets on every
# process restart/redeploy, so it is a best-effort guard against bursts
# within one run/day, not a hard guarantee across restarts; flagged in
# TASK 122's own report.
NEWSAPI_DAILY_CALL_CAP = 80
_newsapi_call_lock = threading.Lock()
_newsapi_call_state = {"date": None, "count": 0}


def _gdelt_serialized(query, start_dt, end_dt=None, max_records=120):
    """Calls _fetch_gdelt() but first waits, if needed, so this call
    lands at least GDELT_MIN_INTERVAL_SECONDS after the last GDELT call
    ANY thread in this process made - never call _fetch_gdelt() directly
    from code that might run concurrently across many tickers/industries;
    call this instead. Holds the lock for the full wait + the request
    itself, which is the point: it fully serializes every GDELT call in
    the process onto one queue, >=5s apart, exactly as GDELT asks."""
    with _gdelt_rate_lock:
        wait = GDELT_MIN_INTERVAL_SECONDS - (time.monotonic() - _gdelt_last_call_monotonic[0])
        if wait > 0:
            time.sleep(wait)
        try:
            return _fetch_gdelt(query, start_dt, end_dt=end_dt, max_records=max_records)
        finally:
            _gdelt_last_call_monotonic[0] = time.monotonic()


def _newsapi_budget_available():
    """True and increments the counter iff today's NewsAPI call count is
    still under NEWSAPI_DAILY_CALL_CAP - a caller that gets False back
    must skip the NewsAPI call entirely for this item, not just log and
    call it anyway."""
    today = _now().date().isoformat()
    with _newsapi_call_lock:
        if _newsapi_call_state["date"] != today:
            _newsapi_call_state["date"] = today
            _newsapi_call_state["count"] = 0
        if _newsapi_call_state["count"] >= NEWSAPI_DAILY_CALL_CAP:
            return False
        _newsapi_call_state["count"] += 1
        return True


def newsapi_calls_made_today():
    """Read-only - today's NewsAPI call count so far, for admin/log
    display (e.g. PART C's headline-fetch test panel)."""
    today = _now().date().isoformat()
    with _newsapi_call_lock:
        return _newsapi_call_state["count"] if _newsapi_call_state["date"] == today else 0


def _run_with_timeout(fn, timeout, stats, source_name):
    """Runs `fn` (a zero-arg callable) in its own thread, bounded to
    `timeout` seconds, recording {"calls", "timeouts", "seconds": [...]}
    into stats[source_name]. Returns [] (never raises) on timeout or any
    exception - same "a dead/slow source returns []" convention every
    fetcher in this module already follows, just enforced here at the
    orchestration level too, for sources whose own fetch function has no
    timeout of its own (e.g. a single query takes several calls)."""
    bucket = stats.setdefault(source_name, {"calls": 0, "timeouts": 0, "seconds": []})
    bucket["calls"] += 1
    start = time.monotonic()
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    future = pool.submit(fn)
    try:
        result = future.result(timeout=timeout)
        bucket["seconds"].append(time.monotonic() - start)
        return result or []
    except concurrent.futures.TimeoutError:
        bucket["timeouts"] += 1
        bucket["seconds"].append(time.monotonic() - start)
        return []
    except Exception:
        bucket["seconds"].append(time.monotonic() - start)
        return []
    finally:
        pool.shutdown(wait=False)


def fast_headlines(ticker, name, start_dt, end_dt=None, deadline=None, is_asx=None, log=print):
    """TASK 122 Part A1/A3 - headlines for ONE ticker or industry-style
    item, fast sources first:
      1. Yahoo news (only when `ticker` looks like a real stock ticker -
         never called for an industry, which has no single ticker),
         ASX announcements (only when the ticker is a ".AX" one, or
         `is_asx` says so) and Google News (on `name`) run IN PARALLEL,
         each individually bounded to FAST_SOURCE_TIMEOUT_SECONDS - one
         slow/hung source can never block the other two.
      2. GDELT is only called if step 1 returned fewer than MIN_
         HEADLINES_BEFORE_SLOW_SOURCES headlines, as ONE query (`name`
         only, never also a ticker root), via _gdelt_serialized() above
         so it's globally rate-limited across the whole run.
      3. NewsAPI is only called if STILL fewer than MIN_HEADLINES_
         BEFORE_SLOW_SOURCES after GDELT, and only while
         _newsapi_budget_available() says today's free-tier budget
         isn't already used up (skipped, and logged, once it is).
    `deadline`: an optional time.monotonic() timestamp - GDELT/NewsAPI
    (step 2/3) are skipped entirely (logged) once this has passed, so a
    caller's own overall per-item time budget is always respected; step
    1's own fast sources run regardless (they're individually capped at
    FAST_SOURCE_TIMEOUT_SECONDS already, so they can never blow a
    reasonable budget on their own).
    Returns (items, stats) - `stats` is {source_name: {"calls",
    "timeouts", "seconds": [...]}} for PART A4's own structured per-run
    logging; never raises."""
    end_dt = end_dt or _now()
    stats = {}
    is_asx_ticker = is_asx if is_asx is not None else bool(ticker and ticker.upper().endswith(".AX"))
    region = "AU" if is_asx_ticker else "US"

    fast_jobs = []
    if ticker:
        fast_jobs.append(("yfinance", lambda: _fetch_yf_news(ticker)))
    if ticker and is_asx_ticker:
        fast_jobs.append(("asx", lambda: _fetch_asx_announcements(ticker)))
    if name:
        fast_jobs.append(("googlenews", lambda: _fetch_google_news(name, region=region)))

    items = []
    if fast_jobs:
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=len(fast_jobs))
        try:
            future_to_source = {
                pool.submit(_run_with_timeout, fn, FAST_SOURCE_TIMEOUT_SECONDS, stats, source_name): source_name
                for source_name, fn in fast_jobs
            }
            # Each _run_with_timeout() call is already individually bounded
            # to FAST_SOURCE_TIMEOUT_SECONDS, so waiting for all of them can
            # never exceed that (plus a small cushion for scheduling) -
            # never a reason by itself to drop a result.
            done, _ = concurrent.futures.wait(future_to_source, timeout=FAST_SOURCE_TIMEOUT_SECONDS + 2)
            for future in done:
                try:
                    items.extend(future.result() or [])
                except Exception:
                    pass
        finally:
            pool.shutdown(wait=False)

    if len(items) < MIN_HEADLINES_BEFORE_SLOW_SOURCES:
        if deadline is not None and time.monotonic() > deadline:
            log(f"[portfolio_news_engine] {name or ticker}: budget exhausted - skipping GDELT")
        else:
            gdelt_items = _run_with_timeout(
                lambda: _gdelt_serialized(name or ticker, start_dt, end_dt, max_records=150),
                FAST_SOURCE_TIMEOUT_SECONDS + GDELT_MIN_INTERVAL_SECONDS + 10,
                stats, "gdelt",
            )
            items.extend(gdelt_items)

    if len(items) < MIN_HEADLINES_BEFORE_SLOW_SOURCES:
        if deadline is not None and time.monotonic() > deadline:
            log(f"[portfolio_news_engine] {name or ticker}: budget exhausted - skipping NewsAPI")
        elif not _newsapi_budget_available():
            log(f"[portfolio_news_engine] {name or ticker}: NewsAPI daily cap "
                f"({NEWSAPI_DAILY_CALL_CAP}/day) reached - skipping")
        else:
            newsapi_items = _run_with_timeout(
                lambda: _fetch_newsapi(name or ticker, from_dt=start_dt),
                FAST_SOURCE_TIMEOUT_SECONDS, stats, "newsapi",
            )
            items.extend(newsapi_items)

    return items, stats


# --------------------------------------------------------------------------- #
# Classification lexicons (verbatim from the desktop app - transparent,
# extend the lists rather than hiding logic behind a model)
# --------------------------------------------------------------------------- #

THESIS_BREAKING = [
    "fraud", "accounting scandal", "restates earnings", "earnings restatement",
    "material weakness", "sec investigation", "asic investigation", "delisting",
    "bankruptcy", "insolvency", "going concern", "chapter 11",
    "guidance withdrawn", "withdraws guidance", "dividend suspended",
    "suspends dividend", "class action", "ceo resigns", "cfo resigns",
    "ceo steps down", "cfo steps down", "patent expired", "loss of exclusivity",
    "trial failed", "phase 3 failure", "fda rejection", "complete response letter",
    "profit warning", "slashes guidance", "credit rating cut to junk",
    "major recall", "licence revoked", "covenant breach",
]
MATERIAL_RISK = [
    "misses estimates", "misses expectations", "cuts guidance",
    "lowers guidance", "lowered outlook", "downgrade", "downgraded",
    "cut to sell", "margin pressure", "shrinking margins", "impairment",
    "writedown", "write-down", "lawsuit", "sued", "regulatory probe",
    "investigation", "antitrust", "layoffs", "job cuts", "restructuring",
    "slowing growth", "declining sales", "falling revenue", "loses contract",
    "market share loss", "rising costs", "cost overrun", "recall",
    "short seller", "short report", "guidance miss", "weak outlook",
    "dividend cut", "credit downgrade",
]
TEMPORARY_ISSUE = [
    "supply chain", "one-off", "one off", "temporary", "weather", "delay",
    "delayed", "short-term", "short term", "seasonal", "currency headwind",
    "fx headwind", "logistics", "outage", "strike", "shortage",
]
POSITIVE = [
    "beats estimates", "beats expectations", "record revenue", "record profit",
    "record quarter", "raises guidance", "lifts guidance", "upgrade",
    "upgraded", "buy rating", "outperform", "price target raised",
    "fda approval", "approval granted", "new contract", "wins contract",
    "expansion", "buyback", "share buyback", "dividend increase",
    "raises dividend", "strong results", "accretive acquisition",
    "market share gain", "guidance raised", "milestone", "breakthrough",
]
_TYPE_BY_SEVERITY = {
    "positive": "positive", "noise": "neutral", "temporary": "warning",
    "material": "warning", "thesis-breaking": "thesis-threatening",
}
SEVERITY_HIT = {
    "thesis-breaking": 38.0, "material": 13.0, "temporary": 4.0,
    "positive": -6.0, "noise": 0.0,
}
NEWS_IMPACT = 0.55
NEWS_PERDAY_EXTRA = 0.40
SEVERITY_DEFS = [
    ("Noise", "noise", "Generic coverage, round-ups, unrelated peers, price "
     "chatter with no substance.", "No effect."),
    ("Temporary issue", "temporary", "A real but likely short-lived problem "
     "(supply chain, weather, one-off delay).", "Small, decaying effect if "
     "thesis-relevant."),
    ("Material risk", "material", "A substantive negative that affects the "
     "business (guidance cut, downgrade, lawsuit, margin pressure).",
     "Reduces the score when thesis-relevant."),
    ("Thesis-breaking", "thesis-breaking", "Strikes at why you bought "
     "(fraud, going concern, dividend suspended, trial failure, guidance "
     "withdrawn).", "Heavily reduces the score; caps the Thesis component at 30."),
    ("Positive", "positive", "Beats, upgrades, approvals, buybacks, dividend "
     "raises.", "Adds a little back when thesis-relevant."),
]
_NAME_STOPWORDS = {"the", "ltd", "limited", "inc", "corp", "corporation",
                    "group", "holdings", "company", "co", "plc",
                    # TASK 127 PART B (Director-directed, 30 Dec 2026):
                    # "S.A." (the legal suffix, e.g. "Vale S.A.") - the
                    # Director's own exact list of legal suffixes to
                    # strip ("S.A./Ltd/Inc/plc/Group") was missing only
                    # this one; the rest were already here.
                    "s.a"}

# 1b fix: fund/company boilerplate AND plain-English common words - neither
# can be used on their own to establish relevance, and neither is used as a
# standalone search query term. Without this, GOLD.AX's ticker root "GOLD"
# (a common word, not a distinctive identifier) pulled in every gold-MINING
# story on the wire ("…strikes 225.7m gold…" reads as "relevant" news about
# a physical-gold ETF that holds no mining exposure at all).
_FUND_BOILERPLATE = {
    "etf", "fund", "funds", "index", "trust", "series", "class", "shares",
    "share", "structured", "physical", "resources", "ishares", "betashares",
    "vanguard", "vaneck", "spdr", "x", "s&p", "500", "global", "australian",
    "international", "national",
}
_COMMON_ENGLISH_WORDS = {
    "gold", "silver", "coal", "oil", "gas", "air", "water", "star", "one",
    "first", "capital", "growth", "income", "value", "energy", "metals",
    "mining", "bank", "financial", "property", "real", "estate", "health",
    "care", "technology", "tech",
}
_NON_DISTINCTIVE_WORDS = _NAME_STOPWORDS | _FUND_BOILERPLATE | _COMMON_ENGLISH_WORDS


def _distinctive_name_tokens(name):
    """Name words with boilerplate AND common English words stripped - the
    only words allowed to establish relevance (or be used as a search
    query) on their own. A name like "Global X Physical Gold Structured"
    has nothing distinctive left after stripping - by design, so relevance
    falls back to the full quoted name instead of any one of its words."""
    out = []
    for w in (name or "").lower().replace(",", " ").split():
        w = w.strip(".()")
        if len(w) > 2 and w not in _NON_DISTINCTIVE_WORDS:
            out.append(w)
    return out


def _classify_severity(text):
    t = (text or "").lower()
    if any(k in t for k in THESIS_BREAKING):
        return "thesis-breaking"
    _has = lambda words: any(w in t for w in words)
    _severe_verbs = ("withdraw", "suspend", "slash", "scrap")
    _neg_verbs = ("cut", "lower", "trim", "reduce", "weak", "miss", "warn",
                  "downgrade", "disappoint", "soft")
    _guidance = ("guidance", "outlook", "forecast", "full-year", "fy26",
                 "fy25", "profit", "earnings")
    if _has(_guidance) and _has(_severe_verbs):
        return "thesis-breaking"
    if _has(_guidance) and _has(_neg_verbs):
        return "material"
    if any(k in t for k in POSITIVE):
        return "positive"
    if any(k in t for k in MATERIAL_RISK):
        return "material"
    if any(k in t for k in TEMPORARY_ISSUE):
        return "temporary"
    return "noise"


def _is_relevant(text, name, ticker, thesis_drivers, source):
    if source == "asx":
        return True
    t = (text or "").lower()
    distinctive = _distinctive_name_tokens(name)
    if distinctive:
        if any(word in t for word in distinctive):
            return True
    elif name and name.strip().lower() in t:
        # Nothing distinctive survived stripping the name (e.g. "Global X
        # Physical Gold Structured") - fall back to requiring the exact
        # full name, so a headline merely containing "gold" can't pass.
        return True
    root = ticker.split(".")[0].lower()
    if len(root) >= 3 and root not in _NON_DISTINCTIVE_WORDS and root in t:
        return True
    for driver in (thesis_drivers or []):
        if driver.lower() in t:
            return True
    return False


def _recency_weight(published, buy_dt, now):
    if published is None:
        return 0.75
    span = (now - buy_dt).days or 1
    age = (now - published).days
    frac = 1.0 - max(0.0, min(age / span, 1.0))
    return 0.5 + 0.5 * frac


def _sev_rank(sev):
    return {"thesis-breaking": 3, "material": 2, "temporary": 1,
            "positive": 0, "noise": 0}.get(sev, 0)


def _parse_date(s):
    if not s:
        return None
    try:
        return _dt.datetime.strptime(str(s)[:10], "%Y-%m-%d")
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# Main entry point
# --------------------------------------------------------------------------- #

EXCLUDED_ETF_EXPLAIN = (
    "News intelligence applies to individual companies. ETFs are monitored "
    "by price and trend only."
)


def _excluded_result(explain=EXCLUDED_ETF_EXPLAIN):
    """The stub returned for ETFs/funds (1b: ETF mode) - no feeds are
    fetched at all, so a fund never accidentally inherits a component's or
    sector's news. news_risk_score is None (excluded), not 100 (scored as
    clean) - the Health blend for ETFs drops News entirely rather than
    treating 'nothing fetched' as 'nothing wrong'."""
    return {
        "news_risk_score": None, "material": False, "timeline": [], "today": [],
        "counts": {"positive": 0, "neutral": 0, "warning": 0, "thesis-threatening": 0},
        "all_relevant": 0, "scanned": 0, "source_counts": {}, "explain": explain,
        "excluded": True,
    }


def analyze_holding_news(ticker, name=None, thesis_drivers=None, buy_date=None, now=None, is_etf=False):
    """
    Full News Intelligence result for one holding - same shape as the
    desktop app's news_intel_engine.analyse():
        {news_risk_score, material, timeline, today, counts, all_relevant,
         scanned, source_counts, explain}
    Each event: {date, title, publisher, link, source, severity, type,
                 relevant, weight}

    Feeds are only actually re-queried if this ticker hasn't been fetched
    in the last REFETCH_STALE_HOURS - every call still reclassifies
    whatever's already stored, so editing a holding's thesis re-applies
    instantly without waiting on a refetch.

    is_etf=True (1b) skips company news intelligence entirely - no feeds
    fetched, nothing classified - and returns a stub result explaining why,
    instead of risking an unrelated sector/commodity story (a physical-gold
    ETF pulling in gold-MINING news) being misread as thesis-relevant.
    """
    if is_etf:
        return _excluded_result()

    now = now or _now()
    buy_dt = _parse_date(buy_date) or (now - _dt.timedelta(days=365))
    ticker = ticker.upper()

    # Audit fix 2.6: _claim_fetch() atomically checks staleness AND marks
    # the ticker fetched in one step, before the fetch itself runs - see
    # its own docstring. Replaces the old _should_refetch() / ...
    # _mark_fetched() pair, which left a race window open between the two.
    if _claim_fetch(ticker):
        raw = _fetch_all_feeds(ticker, name, buy_dt, now)
        fresh = []
        for it in raw:
            title = (it.get("title") or "").strip()
            if not title:
                continue
            fresh.append({
                "date": it.get("published"), "title": title,
                "description": it.get("description", "") or "",
                "publisher": it.get("publisher", ""), "link": it.get("link", ""),
                "source": it.get("source", ""), "domain": it.get("domain", ""),
            })
        merged = _merge_and_save(ticker, fresh)
    else:
        merged = _load_events(ticker)

    events, source_counts = [], {}
    for it in merged:
        pub = it.get("date")
        if pub is not None and pub < buy_dt - _dt.timedelta(days=3):
            continue
        text = f"{it.get('title', '')} . {it.get('description', '')}"
        severity = _classify_severity(text)
        relevant = _is_relevant(text, name, ticker, thesis_drivers, it.get("source"))
        ttype = _TYPE_BY_SEVERITY[severity]
        if not relevant and severity in ("material", "temporary", "thesis-breaking"):
            ttype = "neutral"
        source_counts[it.get("source", "?")] = source_counts.get(it.get("source", "?"), 0) + 1
        events.append({
            "date": pub, "title": it.get("title", ""), "publisher": it.get("publisher", ""),
            "link": it.get("link", ""), "source": it.get("source", ""), "severity": severity,
            "type": ttype, "relevant": relevant, "weight": _recency_weight(pub, buy_dt, now),
        })

    material = False
    by_day = {}
    for e in events:
        if not e["relevant"] or SEVERITY_HIT.get(e["severity"], 0.0) == 0.0:
            continue
        day = e["date"].strftime("%Y-%m-%d") if e.get("date") else "undated"
        by_day.setdefault(day, []).append(e)

    score = 100.0
    for day, day_events in by_day.items():
        day_events.sort(key=lambda e: abs(SEVERITY_HIT[e["severity"]]) * e["weight"], reverse=True)
        for i, e in enumerate(day_events):
            hit = SEVERITY_HIT[e["severity"]] * e["weight"]
            hit *= 1.0 if i == 0 else NEWS_PERDAY_EXTRA
            score -= hit
            if e["severity"] in ("material", "thesis-breaking"):
                material = True
    score = round(max(0.0, min(score, 100.0)), 1)

    significant = [e for e in events if e["type"] != "neutral" or e["severity"] == "positive"]
    significant.sort(key=lambda e: e["date"] or _dt.datetime.min, reverse=True)

    recent_cut = now - _dt.timedelta(days=3)
    today = [
        e for e in events
        if e["relevant"] and e["severity"] in ("material", "thesis-breaking", "temporary")
        and (e["date"] is None or e["date"] >= recent_cut)
    ]
    today.sort(key=lambda e: (_sev_rank(e["severity"]), e["date"] or _dt.datetime.min), reverse=True)

    counts = {"positive": 0, "neutral": 0, "warning": 0, "thesis-threatening": 0}
    for e in significant:
        counts[e["type"]] = counts.get(e["type"], 0) + 1

    if not material:
        explain = ("No thesis-relevant material news found - news is not dragging "
                   "the health score.")
    elif counts.get("thesis-threatening"):
        explain = ("Thesis-threatening news detected - this is materially reducing "
                   "the health score and warrants immediate review.")
    else:
        explain = ("Relevant material news is weighing on the score; monitor whether "
                   "it proves temporary or structural.")

    return {
        "news_risk_score": score, "material": material, "timeline": significant,
        "today": today[:5], "counts": counts,
        "all_relevant": sum(1 for e in events if e["relevant"]), "scanned": len(events),
        "source_counts": source_counts, "explain": explain,
    }


# =========================================================================== #
# PART B STEP B1 (Director, 6 Oct 2026, instruction_portfolio_scoring_and_
# currency_table.md): the v2 news-scoring method, built BESIDE the v1
# functions above - none of which are edited by a single character in this
# section. The owner's own report (CSL.AX: Health 0, Thesis "Intact", action
# REVIEW/REDUCE) traced to four structural problems in v1, all fixed here:
#   1. Substring keyword matching ("soft" in "software", "miss" in
#      "commission", "cut" in "exeCUTive", "lower" in "folLOWER", "warn" in
#      "Warner") -> whole-word/whole-phrase regex matching everywhere,
#      v2's own explicit inflected verb lists (no stemming library).
#   2. Nothing expires (weight never below 0.5) -> a straight-line decay to
#      ZERO, not a floor.
#   3. No de-duplication beyond "same day" -> grouping by (severity, date
#      within NEWS_V2_GROUP_WINDOW_DAYS of the group's own first item), one
#      hit per GROUP (its heaviest item), not one hit per item.
#   4. News counted twice (35% of Thesis, then another cut to overall) with
#      no ceiling -> Thesis v2 is fundamentals-only (news no longer blends
#      into it at all, only the existing thesis-breaking cap carries over,
#      now gated on a LIVE - i.e. not yet decayed to zero weight - event);
#      the overall-score cut is capped at NEWS_V2_CUT_CAP_DEFAULT points
#      unless a live thesis-breaking event exists, in which case the cap
#      widens to NEWS_V2_CUT_CAP_THESIS_BREAKING (the same ceiling v1's own
#      NEWS_IMPACT*100 could reach) - a single bad quarter can no longer
#      walk a healthy company's Health score down to zero on its own.
#
# These four numbers (7/30/90/180 days, default cap) were the Director's
# own PROPOSALS, named as constants here specifically so Andrew could see
# and adjust them from the owner-only comparison panel (STEP B2) before
# ever setting HEALTH_NEWS_V2_LIVE.
#
# PART 1 STEP 1.1 (Director, 8 Oct 2026, instruction_health_fixes_chart_
# and_new_markets.md): Andrew's own decision, 8 Oct 2026, provisional,
# confirmed after he reads CSL's event table - NEWS_V2_CUT_CAP_DEFAULT
# moves from 15 to 10. Reason given: "ordinary bad news should be able to
# move a holding about one label step, not decide it; only a thesis-
# breaking story may push a holding into REVIEW / REDUCE on news alone,
# and that limit stays 55" - NEWS_V2_CUT_CAP_THESIS_BREAKING is untouched.
# The comparison panel keeps showing limit 15 beside the new default 10
# (portfolio_health_engine.compute_health_v2()'s own `default_cut_limit`
# parameter) so the choice can still be checked on real data.
# =========================================================================== #

NEWS_V2_GROUP_WINDOW_DAYS = 7
NEWS_V2_DECAY_FULL_DAYS = 30  # weight stays 1.0 through this many days old
NEWS_V2_DECAY_ZERO_DAYS = {  # weight reaches exactly 0.0 at this many days old
    "positive": 90, "temporary": 90, "material": 90, "thesis-breaking": 180,
}
NEWS_V2_UNDATED_WEIGHT = 0.75
NEWS_V2_UNDATED_FRESH_DAYS = 30  # an undated item keeps weight 0.75 only if
                                 # first STORED (fetched_at) within this many
                                 # days; otherwise its weight is 0.0, never a
                                 # flat "forever-0.75" the way v1 treated it
NEWS_V2_CUT_CAP_DEFAULT = 10.0
NEWS_V2_CUT_CAP_THESIS_BREAKING = 55.0

# Whole-word/whole-phrase versions of _classify_severity()'s own two local
# verb tuples (THESIS_BREAKING/MATERIAL_RISK/TEMPORARY_ISSUE/POSITIVE above
# are reused as-is for v2 too - matched via _contains_any_v2()'s word-
# boundary regex instead of v1's own substring "in" check, which is the
# only change those four lists need; no new phrases added to them).
_GUIDANCE_WORDS_V2 = (
    "guidance", "outlook", "forecast", "full-year", "fy26", "fy25",
    "profit", "earnings",
)
_NEG_VERBS_V2 = (
    "cut", "cuts", "cutting",
    "lower", "lowers", "lowered", "lowering",
    "trim", "trims", "trimmed", "trimming",
    "reduce", "reduces", "reduced", "reducing",
    "weak", "weaker", "weakest", "weakening",
    "miss", "misses", "missed", "missing",
    "warn", "warns", "warned", "warning",
    "downgrade", "downgrades", "downgraded", "downgrading",
    "disappoint", "disappoints", "disappointed", "disappointing",
    "soft", "softer", "softest", "softening",
)
_SEVERE_VERBS_V2 = (
    "withdraw", "withdraws", "withdrew", "withdrawn", "withdrawing",
    "suspend", "suspends", "suspended", "suspending",
    "slash", "slashes", "slashed", "slashing",
    "scrap", "scraps", "scrapped", "scrapping",
)

_WORD_PATTERN_CACHE_V2 = {}


def _word_pattern_v2(phrase):
    pat = _WORD_PATTERN_CACHE_V2.get(phrase)
    if pat is None:
        # \b on both ends - exact for a single word; for a multi-word
        # phrase (e.g. "cut to sell") this still correctly requires a
        # non-word boundary immediately before/after the WHOLE phrase,
        # while the spaces inside match literally - never a stem/
        # substring hit on any word inside the phrase either.
        pat = re.compile(r"\b" + re.escape(phrase) + r"\b")
        _WORD_PATTERN_CACHE_V2[phrase] = pat
    return pat


def _contains_any_v2(text, phrases):
    return any(_word_pattern_v2(p).search(text) for p in phrases)


def _classify_severity_v2(text):
    """Whole-word/whole-phrase replacement for _classify_severity() -
    same five-way decision tree, same four keyword lists (THESIS_
    BREAKING/MATERIAL_RISK/TEMPORARY_ISSUE/POSITIVE), same "guidance
    word + severe/negative verb" combination rule, but every match is
    now a regex word boundary (_contains_any_v2()) instead of a plain
    Python "in" substring test - never a stemming library, per the
    Director's own instruction; every inflection that matters is
    listed explicitly in _NEG_VERBS_V2/_SEVERE_VERBS_V2 above."""
    t = (text or "").lower()
    if _contains_any_v2(t, THESIS_BREAKING):
        return "thesis-breaking"
    if _contains_any_v2(t, _GUIDANCE_WORDS_V2) and _contains_any_v2(t, _SEVERE_VERBS_V2):
        return "thesis-breaking"
    if _contains_any_v2(t, _GUIDANCE_WORDS_V2) and _contains_any_v2(t, _NEG_VERBS_V2):
        return "material"
    if _contains_any_v2(t, POSITIVE):
        return "positive"
    if _contains_any_v2(t, MATERIAL_RISK):
        return "material"
    if _contains_any_v2(t, TEMPORARY_ISSUE):
        return "temporary"
    return "noise"


def _load_events_with_fetched_at(ticker):
    """A SEPARATE reader of the SAME news_events table _load_events()
    already reads - never edits that function - adding the one extra
    column (fetched_at) v2's own decay formula needs for an undated
    item ("first stored within the last 30 days"), which v1 has no use
    for and which _load_events()'s own return shape has therefore
    never carried."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT event_date, title, description, publisher, link, source, "
            "domain, fetched_at FROM news_events WHERE ticker = ?", (ticker,),
        ).fetchall()
    out = []
    for d, title, desc, pub, link, source, domain, fetched_at in rows:
        date = None
        if d:
            try:
                date = _dt.datetime.fromisoformat(d)
            except Exception:
                date = None
        fetched = None
        if fetched_at:
            try:
                fetched = _dt.datetime.fromisoformat(fetched_at)
            except Exception:
                fetched = None
        out.append({"date": date, "title": title, "description": desc,
                     "publisher": pub, "link": link, "source": source,
                     "domain": domain, "fetched_at": fetched})
    return out


def _news_v2_weight(event_date, fetched_at, severity, now):
    """1.0 for the first NEWS_V2_DECAY_FULL_DAYS days old, then a
    straight-line fall to exactly 0.0 at NEWS_V2_DECAY_ZERO_DAYS[severity]
    days old (90 for material/temporary/positive, 180 for thesis-
    breaking) - unlike v1's _recency_weight(), which never fell below
    0.5 no matter how old an item was. An undated item keeps
    NEWS_V2_UNDATED_WEIGHT (0.75) only if it was first STORED within
    NEWS_V2_UNDATED_FRESH_DAYS days - otherwise 0.0, never v1's flat,
    permanent 0.75 for every undated item regardless of age."""
    if event_date is None:
        if fetched_at is not None and (now - fetched_at).days <= NEWS_V2_UNDATED_FRESH_DAYS:
            return NEWS_V2_UNDATED_WEIGHT
        return 0.0
    zero_at = NEWS_V2_DECAY_ZERO_DAYS.get(severity, 90)
    age = (now - event_date).days
    if age <= NEWS_V2_DECAY_FULL_DAYS:
        return 1.0
    if age >= zero_at:
        return 0.0
    span = zero_at - NEWS_V2_DECAY_FULL_DAYS
    return max(0.0, 1.0 - (age - NEWS_V2_DECAY_FULL_DAYS) / span)


def _group_events_v2_blocks(events):
    """FIXED 7-day BLOCKS grouping - groups RELEVANT, scoring-eligible
    events (severity has a non-zero SEVERITY_HIT) by severity, then
    within each severity by date proximity: sorted ascending, a new
    item joins the current group if it falls within NEWS_V2_GROUP_
    WINDOW_DAYS of that GROUP's own FIRST item (never a re-based
    sliding window - a long run of headlines spaced just under 7 days
    apart still eventually starts a new group once the gap from the
    group's FIRST item exceeds 7, so one continuously-covered event
    does NOT stay one group forever under this method).

    PART 1 STEP 1.4 (Director, 8 Oct 2026, instruction_health_fixes_
    chart_and_new_markets.md): this was v2's ONLY grouping method
    (PART B STEP B1) until this step, when _group_events_v2_rolling()
    below became the real default. Kept here, unchanged, as a pure
    function the owner-only comparison panel calls PURELY for side-
    by-side comparison ("Events (7-day blocks)") - analyze_holding_
    news_v2()/compare_events_v1_v2() no longer call this by default.

    Undated items sort last (datetime.max) and group together with
    each other, never with a dated item. Returns [[event, ...], ...] -
    one list per group, never flattened - callers take each group's own
    heaviest item for the one hit it contributes."""
    by_severity = {}
    for e in events:
        if not e["relevant"] or SEVERITY_HIT.get(e["severity"], 0.0) == 0.0:
            continue
        by_severity.setdefault(e["severity"], []).append(e)
    groups = []
    for items in by_severity.values():
        items_sorted = sorted(items, key=lambda e: e["date"] or _dt.datetime.max)
        current, group_start = [], None
        for e in items_sorted:
            e_date = e["date"] or _dt.datetime.max
            if current and (e_date - group_start).days <= NEWS_V2_GROUP_WINDOW_DAYS:
                current.append(e)
            else:
                if current:
                    groups.append(current)
                current, group_start = [e], e_date
        if current:
            groups.append(current)
    return groups


def _group_events_v2_rolling(events):
    """ROLLING grouping - PART 1 STEP 1.4 (Director, 8 Oct 2026,
    instruction_health_fixes_chart_and_new_markets.md): the v2
    DEFAULT, replacing _group_events_v2_blocks() above. Reason given:
    "eleven events in ninety days for CSL is about one a week. With
    fixed 7-day blocks, a company that is in the news every week gets
    a new 'event' every week." Same per-severity partition and same
    NEWS_V2_GROUP_WINDOW_DAYS constant as the blocks method - the only
    difference is which date in the open group an item is measured
    against: here, an item joins the open group of its severity if it
    falls within NEWS_V2_GROUP_WINDOW_DAYS of that group's own LATEST
    item (not its first), so the group's own "clock" resets every time
    a new item extends it. A story that keeps running - fresh coverage
    at least once a week - is therefore ONE event indefinitely, never
    forced into a new group just because enough wall-clock time has
    passed since the story FIRST broke.

    Thesis-breaking items keep their own groups, so a new serious
    story is never merged into an older lesser one: this holds exactly
    as it does under blocks grouping, and for the same reason - the
    per-severity partition below (`by_severity`) is unchanged between
    the two methods, so a thesis-breaking item only ever joins another
    thesis-breaking item's group, rolling or not. Rolling adds no
    separate special case for this - it falls out of the same
    partition every grouping method here has always used.

    Undated items sort last (datetime.max) and group together with
    each other, never with a dated item - identical to blocks (every
    undated item is exactly NEWS_V2_GROUP_WINDOW_DAYS*0 = 0 days from
    the group's own latest undated item, so they still all merge into
    one group together)."""
    by_severity = {}
    for e in events:
        if not e["relevant"] or SEVERITY_HIT.get(e["severity"], 0.0) == 0.0:
            continue
        by_severity.setdefault(e["severity"], []).append(e)
    groups = []
    for items in by_severity.values():
        items_sorted = sorted(items, key=lambda e: e["date"] or _dt.datetime.max)
        current, group_latest = [], None
        for e in items_sorted:
            e_date = e["date"] or _dt.datetime.max
            if current and (e_date - group_latest).days <= NEWS_V2_GROUP_WINDOW_DAYS:
                current.append(e)
                group_latest = e_date
            else:
                if current:
                    groups.append(current)
                current, group_latest = [e], e_date
        if current:
            groups.append(current)
    return groups


_GROUPING_FUNCS_V2 = {"rolling": _group_events_v2_rolling, "blocks": _group_events_v2_blocks}


def analyze_holding_news_v2(ticker, name=None, thesis_drivers=None, buy_date=None,
                             now=None, is_etf=False, grouping="rolling"):
    """v2 of analyze_holding_news() - SAME return shape (news_risk_score,
    material, timeline, today, counts, all_relevant, scanned,
    source_counts, explain), plus one new key, "thesis_breaking_live"
    (True only while a thesis-breaking event with weight > 0 currently
    exists - i.e. NOT yet decayed past 180 days - the decay-aware
    replacement for v1's own "counts.get('thesis-threatening')" check,
    which never distinguished a live thesis-breaking event from one
    that happened 11 months ago and has long since stopped mattering).

    grouping (PART 1 STEP 1.4, 8 Oct 2026, instruction_health_fixes_
    chart_and_new_markets.md): "rolling" (the v2 DEFAULT, Andrew's own
    8 Oct decision) or "blocks" - selects _group_events_v2_rolling()
    or _group_events_v2_blocks() (see either's own docstring for the
    difference). Every real caller leaves this at its default; the
    owner-only comparison panel is the ONLY caller that ever passes
    "blocks" explicitly, to compute its own side-by-side "Events
    (7-day blocks)" column from this SAME function rather than a
    second, independently-written scoring path.

    Reuses analyze_holding_news()'s own fetch/storage/relevance
    machinery UNCHANGED (_claim_fetch, _fetch_all_feeds, _merge_and_save,
    _is_relevant) - fetching and relevance are not part of this step's
    scope; only severity classification, grouping/de-duplication, decay
    and the thesis/overall caps change. Reads via _load_events_with_
    fetched_at() (a separate reader, never _load_events() itself) so
    v1's own function and return shape stay completely untouched."""
    if is_etf:
        return _excluded_result()

    now = now or _now()
    buy_dt = _parse_date(buy_date) or (now - _dt.timedelta(days=365))
    ticker = ticker.upper()

    if _claim_fetch(ticker):
        raw = _fetch_all_feeds(ticker, name, buy_dt, now)
        fresh = []
        for it in raw:
            title = (it.get("title") or "").strip()
            if not title:
                continue
            fresh.append({
                "date": it.get("published"), "title": title,
                "description": it.get("description", "") or "",
                "publisher": it.get("publisher", ""), "link": it.get("link", ""),
                "source": it.get("source", ""), "domain": it.get("domain", ""),
            })
        _merge_and_save(ticker, fresh)
    merged = _load_events_with_fetched_at(ticker)

    events, source_counts = [], {}
    for it in merged:
        pub = it.get("date")
        if pub is not None and pub < buy_dt - _dt.timedelta(days=3):
            continue
        text = f"{it.get('title', '')} . {it.get('description', '')}"
        severity = _classify_severity_v2(text)
        relevant = _is_relevant(text, name, ticker, thesis_drivers, it.get("source"))
        ttype = _TYPE_BY_SEVERITY[severity]
        if not relevant and severity in ("material", "temporary", "thesis-breaking"):
            ttype = "neutral"
        source_counts[it.get("source", "?")] = source_counts.get(it.get("source", "?"), 0) + 1
        events.append({
            "date": pub, "title": it.get("title", ""), "publisher": it.get("publisher", ""),
            "link": it.get("link", ""), "source": it.get("source", ""), "severity": severity,
            "type": ttype, "relevant": relevant,
            "weight": _news_v2_weight(pub, it.get("fetched_at"), severity, now),
        })

    groups = _GROUPING_FUNCS_V2[grouping](events)
    score = 100.0
    material = False
    thesis_breaking_live = False
    for group in groups:
        heaviest = max(group, key=lambda e: abs(SEVERITY_HIT[e["severity"]]) * e["weight"])
        hit = SEVERITY_HIT[heaviest["severity"]] * heaviest["weight"]
        score -= hit
        # PART 1 STEP 1.2 (Director, 8 Oct 2026, instruction_health_
        # fixes_chart_and_new_markets.md): v2 ONLY - `material` used to
        # be set on severity alone, so a fully-decayed (weight == 0,
        # past NEWS_V2_DECAY_ZERO_DAYS) material/thesis-breaking group
        # still fired compute_health_v2()'s own news cut even though it
        # no longer moves news_risk_score at all (hit = SEVERITY_HIT *
        # 0 = 0) - a cut applied for a story that, by this same
        # function's own decay rule, no longer counts. Now gated on
        # `heaviest["weight"] > 0`, the SAME "still live" test
        # thesis_breaking_live already used one line below - a decayed
        # group can set neither flag any more. v1's analyze_holding_
        # news() (line ~803) is untouched - its own `material` still
        # fires on severity alone, exactly as before this step.
        if heaviest["severity"] in ("material", "thesis-breaking") and heaviest["weight"] > 0:
            material = True
        if heaviest["severity"] == "thesis-breaking" and heaviest["weight"] > 0:
            thesis_breaking_live = True
    score = round(max(0.0, min(score, 100.0)), 1)

    significant = [e for e in events if e["type"] != "neutral" or e["severity"] == "positive"]
    significant.sort(key=lambda e: e["date"] or _dt.datetime.min, reverse=True)

    recent_cut = now - _dt.timedelta(days=3)
    today = [
        e for e in events
        if e["relevant"] and e["severity"] in ("material", "thesis-breaking", "temporary")
        and (e["date"] is None or e["date"] >= recent_cut)
    ]
    today.sort(key=lambda e: (_sev_rank(e["severity"]), e["date"] or _dt.datetime.min), reverse=True)

    counts = {"positive": 0, "neutral": 0, "warning": 0, "thesis-threatening": 0}
    for e in significant:
        counts[e["type"]] = counts.get(e["type"], 0) + 1

    if not material:
        explain = ("No thesis-relevant material news found - news is not dragging "
                   "the health score. (v2 method)")
    elif thesis_breaking_live:
        explain = ("Thesis-threatening news detected - this is materially reducing "
                   "the health score and warrants immediate review. (v2 method)")
    else:
        explain = ("Relevant material news is weighing on the score; monitor whether "
                   "it proves temporary or structural. (v2 method)")

    return {
        "news_risk_score": score, "material": material, "thesis_breaking_live": thesis_breaking_live,
        "timeline": significant, "today": today[:5], "counts": counts,
        "all_relevant": sum(1 for e in events if e["relevant"]), "scanned": len(events),
        # "event_groups" (STEP B2, Director-directed): the deduplicated
        # event count the comparison panel shows as "Events counted
        # new" - len(groups), never len(events) - so the panel can show
        # the actual de-duplication effect against v1's own "Items
        # counted old" (analyze_holding_news()'s plain "all_relevant").
        "event_groups": len(groups),
        "source_counts": source_counts, "explain": explain,
    }


def compare_events_v1_v2(ticker, name=None, thesis_drivers=None, buy_date=None, now=None,
                          grouping="rolling"):
    """PART B STEP B2 (Director, 6 Oct 2026): the per-headline, side-by-
    side table the owner-only comparison panel's own per-ticker
    expander shows - every stored headline's OLD vs NEW severity/
    weight, and which v2 event-group it fell into. Read-only (no fetch
    triggered - callers that want a fresh fetch first call analyze_
    holding_news()/analyze_holding_news_v2() themselves beforehand;
    this only reads whatever's already stored). Not a third scoring
    method - it reuses _classify_severity()/_classify_severity_v2()/
    _recency_weight()/_news_v2_weight()/_is_relevant()/_group_events_
    v2_rolling()/_group_events_v2_blocks() exactly, never a fourth,
    independently-written comparison.

    grouping (PART 1 STEP 1.4, 8 Oct 2026, instruction_health_fixes_
    chart_and_new_markets.md): "rolling" (the default, matching
    analyze_holding_news_v2()'s own v2 default) or "blocks" - see
    _GROUPING_FUNCS_V2.

    Returns [{"date", "title", "publisher", "age_days", "old_severity",
    "new_severity", "relevant", "old_weight", "new_weight",
    "event_group"}, ...], newest first. event_group is a small,
    human-readable label ("material-1", "material-2", ...), unique only
    within this one call - purely so a reader can see which rows v2
    merged together, never a persisted id."""
    now = now or _now()
    ticker = ticker.upper()
    buy_dt = _parse_date(buy_date) or (now - _dt.timedelta(days=365))
    merged = _load_events_with_fetched_at(ticker)
    rows = []
    v2_shaped = []
    for it in merged:
        pub = it.get("date")
        if pub is not None and pub < buy_dt - _dt.timedelta(days=3):
            continue
        text = f"{it.get('title', '')} . {it.get('description', '')}"
        old_severity = _classify_severity(text)
        new_severity = _classify_severity_v2(text)
        relevant = _is_relevant(text, name, ticker, thesis_drivers, it.get("source"))
        new_weight = _news_v2_weight(pub, it.get("fetched_at"), new_severity, now)
        row = {
            "date": pub, "title": it.get("title", ""), "publisher": it.get("publisher", ""),
            "age_days": (now - pub).days if pub else None,
            "old_severity": old_severity, "new_severity": new_severity, "relevant": relevant,
            "old_weight": _recency_weight(pub, buy_dt, now), "new_weight": new_weight,
            "event_group": "-",
        }
        rows.append(row)
        v2_shaped.append({"date": pub, "severity": new_severity, "weight": new_weight,
                           "relevant": relevant, "_row": row})
    _group_counter = {}
    for group in _GROUPING_FUNCS_V2[grouping](v2_shaped):
        severity = group[0]["severity"]
        _group_counter[severity] = _group_counter.get(severity, 0) + 1
        label = f"{severity}-{_group_counter[severity]}"
        for e in group:
            e["_row"]["event_group"] = label
    rows.sort(key=lambda r: r["date"] or _dt.datetime.min, reverse=True)
    return rows


def summarize_event_groups_v2(ticker, name=None, thesis_drivers=None, buy_date=None, now=None):
    """PART 1 STEP 1.3 (Director, 8 Oct 2026, instruction_health_fixes_
    chart_and_new_markets.md): one row per v2 event GROUP, never one
    row per stored headline - the per-ticker expander lists one row
    per headline (712 for CSL.AX), which the Director's own words call
    unreadable. This is purely an AGGREGATION of compare_events_v1_v2()
    's own rows - same severity/weight/grouping call chain, nothing
    re-derived a second way; this function's only new work is grouping
    those existing rows by their own "event_group" label and summing/
    picking across each group.

    Returns [{"group", "severity", "first_date", "last_date",
    "item_count", "publisher_count", "heaviest_title", "heaviest_weight",
    "points_taken"}, ...], sorted by "points_taken" descending (the
    single biggest hit first). "points_taken" is the SAME quantity
    analyze_holding_news_v2()'s own scoring loop computes for this
    group - SEVERITY_HIT[severity] * heaviest_weight - so it is
    POSITIVE for a material/thesis-breaking group (points actually
    subtracted from the News Risk Score) and NEGATIVE for a "positive"
    group (points added back) - reported as-is, never clamped or
    relabelled, since a reader comparing this table against analyze_
    holding_news_v2()'s own score change needs the same signed number.
    "heaviest" is the SAME item analyze_holding_news_v2() itself picks
    to represent the group (max by abs(SEVERITY_HIT[severity]) *
    weight - a constant factor here since every row in one group
    shares the same severity, so this reduces to "heaviest by weight,"
    but kept in the same shape for a reader cross-checking the two
    functions side by side). Rows compare_events_v1_v2() marked
    event_group == "-" (not relevant, or SEVERITY_HIT == 0 i.e.
    "noise") never formed a group in the first place and are excluded,
    exactly like _group_events_v2() itself excludes them."""
    rows = compare_events_v1_v2(ticker, name=name, thesis_drivers=thesis_drivers,
                                 buy_date=buy_date, now=now)
    by_group = {}
    for r in rows:
        if r["event_group"] == "-":
            continue
        by_group.setdefault(r["event_group"], []).append(r)

    summaries = []
    for label, group_rows in by_group.items():
        severity = group_rows[0]["new_severity"]
        dated = [r["date"] for r in group_rows if r["date"] is not None]
        heaviest = max(group_rows,
                        key=lambda r: abs(SEVERITY_HIT[r["new_severity"]]) * r["new_weight"])
        points_taken = SEVERITY_HIT[severity] * heaviest["new_weight"]
        summaries.append({
            "group": label,
            "severity": severity,
            "first_date": min(dated) if dated else None,
            "last_date": max(dated) if dated else None,
            "item_count": len(group_rows),
            "publisher_count": len({r["publisher"] for r in group_rows if r["publisher"]}),
            "heaviest_title": heaviest["title"],
            "heaviest_weight": round(heaviest["new_weight"], 2),
            "points_taken": round(points_taken, 1),
        })
    summaries.sort(key=lambda s: s["points_taken"], reverse=True)
    return summaries


_SEVERITY_COLOR = {
    "thesis-breaking": "#d03b3b", "material": "#e0912f",
    "temporary": "#c9a227", "positive": "#0ca30c", "noise": "#9aa0a6",
}


def timeline_html(events, limit=20):
    """Plain HTML/CSS event list (no matplotlib-to-PNG, matching the site's
    own component_bars_html() convention) for the Health tab's news
    sections - a left colour bar per event keyed to severity, title linked
    out to the source where available."""
    import html as _html

    if not events:
        return "<div style='color:#8aa0b8;font-size:13px;'>No significant news events found.</div>"
    rows = []
    for e in events[:limit]:
        color = _SEVERITY_COLOR.get(e.get("severity"), "#9aa0a6")
        d = e["date"].strftime("%d %b %Y") if e.get("date") else "Undated"
        title = _html.escape(e.get("title") or "")
        publisher = _html.escape(e.get("publisher") or "")
        link = e.get("link") or ""
        sev = _html.escape((e.get("severity") or "").replace("-", " ").title())
        title_html = (f"<a href='{_html.escape(link)}' target='_blank' rel='noopener' "
                       f"style='color:#c7d2e0;text-decoration:none;'>{title}</a>") if link else title
        rows.append(
            "<div style='display:flex;gap:10px;align-items:flex-start;margin:8px 0;padding-left:10px;"
            f"border-left:3px solid {color};'>"
            f"<div style='min-width:88px;color:#8aa0b8;font-size:12px;'>{d}</div>"
            "<div style='flex:1;'>"
            f"<div style='font-size:13px;'>{title_html}</div>"
            f"<div style='font-size:11px;color:#8aa0b8;'>{publisher}"
            f" · <span style='color:{color};font-weight:700;'>{sev}</span></div>"
            "</div></div>"
        )
    return "<div>" + "".join(rows) + "</div>"


def summarise(analysis, limit=6):
    events = list(analysis.get("timeline", []))
    events.sort(key=lambda e: (e.get("relevant", False), _sev_rank(e["severity"]),
                               e["date"] or _dt.datetime.min), reverse=True)
    out = []
    for e in events[:limit]:
        d = e["date"].strftime("%d %b") if e.get("date") else "recent"
        tag = e["severity"].replace("-", " ")
        out.append(f"{d} — {e['title'].strip()} ({tag})")
    if not out:
        out.append("No significant news found in the window.")
    return out
