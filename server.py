"""
server.py - the process Railway actually starts.

WHY THIS EXISTS
---------------
StocksDeepDive is a Streamlit app. Streamlit sends the browser a
JavaScript shell and then streams every widget and every word of content
over a websocket. That is fine for a tool and fatal for search: a crawler
fetching https://stocksdeepdive.com/research gets an empty shell with one
generic <title> and no article text, and there is no way to serve
/robots.txt or /sitemap.xml from inside Streamlit at all. No Streamlit
page on this site can meaningfully be indexed.

So the blog is not built inside Streamlit. This module puts a thin ASGI
server in front of it:

    browser ──► server.py (this file, on $PORT)
                  ├─ /blog, /blog/<slug>, /blog/media/…   ← real HTML, rendered here
                  ├─ /sitemap.xml, /robots.txt, /feed.xml ← rendered here
                  └─ everything else ─────────────────────► Streamlit on 127.0.0.1:8501
                                                             (HTTP and websocket, proxied)

The app is untouched by a /blog request and behaves exactly as before on
every other URL. Posts get real URLs on the main domain
(stocksdeepdive.com/blog/<slug>) rather than a subdomain, so the links
they earn accrue to the domain the tools live on.

HEADER FIDELITY MATTERS
-----------------------
Streamlit's websocket handler accepts a connection when the Origin header
matches the Host header. The proxy therefore forwards the browser's real
Host and Origin upstream (for the websocket, by keeping the public host in
the URI and overriding only the TCP target), instead of the usual trick of
switching off Streamlit's CORS and XSRF protection. Same protection as
before, no config weakening.

ENV
---
PORT                            public port (set by Railway)
STREAMLIT_INTERNAL_PORT         where Streamlit is run  (default 8501)
PUBLIC_BASE_URL                 canonical origin used in canonical tags,
                                sitemap and feed (default
                                https://stocksdeepdive.com)
GOOGLE_SITE_VERIFICATION_FILE   e.g. google1a2b3c.html - served for Search
                                Console's HTML-file verification
GOOGLE_SITE_VERIFICATION_TAG    alternative: the meta-tag content value
DEFAULT_OG_IMAGE                absolute URL used as the social card image
                                for posts with no hero image
"""

import asyncio
import hashlib
import hmac
import html
import logging
import os
import re
import signal
import subprocess
import sys
import threading
import time
import warnings
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from datetime import datetime, timezone
from urllib.parse import urlparse, urlsplit

import httpx
from fastapi import FastAPI, Request, Response, WebSocket
from fastapi.responses import (FileResponse, HTMLResponse, PlainTextResponse,
                               RedirectResponse, StreamingResponse)
from fastapi.staticfiles import StaticFiles
# "One slow page must never freeze the whole site" (4 Oct 2026): every
# route below that does blocking synchronous work (file/JSON reads,
# SQLite, rendering a large HTML/XML string, pywebpush/Mailgun network
# calls) now runs that work through this - off the single asyncio event
# loop, in Starlette's own worker thread pool - instead of directly in
# the coroutine body, where it would stall every other request (the
# Streamlit proxy and websocket included) for its own full duration.
# See each route's own comment for what it moves and why that's safe.
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

import blog_comments_store
import blog_render
import blog_store
import dependency_check_store
import email_auth
import follow_store
import newsletter_store
import nightly_scan
import push_send
import push_store
import scheduler_engine
import site_content
import top100_engine
import top100_render
import commodities_render
import industries_render
import temp_setback_render
import signin_wall
import share_link_store

# AI-readiness roadmap Phase 1 (AI_ROADMAP_stocksdeepdive.md): the public
# snapshot pages + read-only JSON API. See api_v1.py / snapshot_render.py.
import api_v1
import og_card_render
import snapshot_render
import snapshot_store

# AI-readiness roadmap Phase 2: the MCP server exposing the same data as
# callable tools for AI assistants. See mcp_server.py.
import mcp_server

# AI-readiness roadmap Phase 4: citation helpers (llms.txt, the
# track-record page, author/organisation schema - the schema itself lives
# in blog_render.py/snapshot_render.py, reused as-is; only the new
# /track-record page needs its own render module and score_history read).
import score_history
import track_record_render

# Services batch 2, Part 4 (2026-09-01): the results calendar's indexable,
# server-rendered twin - see calendar_render.py's own docstring.
import calendar_render

# SEO Commit B (18 Sep 2026): the Money Tools SEO landing pages - see
# money_tools_render.py's own module docstring.
import money_tools_render

# SEO Commit C (18 Sep 2026): per-universe overnight scan snapshot pages
# (/s/universe/<slug>) - see universe_snapshot_render.py's own module
# docstring. scan_store is the same store scheduler_engine's overnight
# scans already write to; reading it here is a new READ-ONLY caller, no
# change to that module.
import scan_store
import universe_snapshot_render

# SEO Commit D (18 Sep 2026): per-company Rational Compounder research
# snapshot pages (/s/research/<slug>) - see research_snapshot_render.py's
# own module docstring (also explains why build_compounder_data/
# paywall_engine are deliberately NOT imported at module level here).
import research_snapshot_render

try:
    import metrics_store
except Exception:  # analytics must never be able to stop the site serving
    metrics_store = None

# Mega-batch Part 35.1: the new owner Admin Dashboard's "site pulse"
# counters - see admin_metrics_store.py's own docstring for the privacy
# rules and why this is a separate layer from metrics_store above.
try:
    import admin_metrics_store
except Exception:
    admin_metrics_store = None

# Admin Dashboard Analytics Commit 1 (26 Sep 2026): per-request traffic
# classification (human/known_crawler/automated_unknown/vuln_scanner) -
# see visitor_classify.py's own module docstring for the full design and
# why it wires into _pulse_counting_middleware below rather than
# _count_view(). Same defensive-import convention as every other
# optional analytics module on this page - a broken import here must
# never stop the site serving.
try:
    import visitor_classify
except Exception:
    visitor_classify = None

# Director's follow-up to 325a368 (14 Oct 2026): Railway's own log
# viewer marks every stderr line as "error" severity regardless of the
# Python log level it was actually emitted at - this call's own default
# stream (stderr, when none is given) was the real root cause behind
# scheduler_engine._as_routine_logger()'s own fix still showing some
# lines red. stream=sys.stdout alone was NOT enough: mcp_server.py's
# own `mcp = FastMCP(...)` (imported above, before this call) already
# runs mcp.server.fastmcp.utilities.logging.configure_logging() at
# import time, which calls logging.basicConfig() of its own first -
# installing a stderr StreamHandler on the root logger. basicConfig()
# is a documented no-op once the root logger already has a handler, so
# THIS call, without force=True, never took effect at all. force=True
# makes this call authoritative regardless of import order - level and
# message text are unchanged by either part of this fix.
logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                    stream=sys.stdout, force=True)
log = logging.getLogger("sdd.server")


class _RepeatedMessageRateGuard(logging.Filter):
    """TASK 117 item 4 (Director-directed, 26 Dec 2026) - "real problems
    must never be lost in log noise": a burst of identical (or near-
    identical, once %-args are substituted) log lines - the 26 Dec 00:43
    UTC ASGI-exception burst ("Messages dropped: 2550") is the live
    evidence - can blow straight through Railway's 500-logs/sec cap and
    take real, unrelated log lines down with it. This is a GENERIC
    guard, not tied to that burst or to any other specific message: it
    tracks (logger name, level, fully-%-formatted message text) seen in
    the current `_window_seconds`-wide window and, once a single key
    has been seen more than `_limit` times in that window, suppresses
    every further occurrence and - once per window, lazily, the next
    time ANY record passes through this filter after the window has
    elapsed - emits ONE synthetic line: "<message> (repeated N times)"
    where N is the total count seen that window (limit included).

    At or below the limit: every occurrence logs normally, unchanged -
    a one-off error and a handful of retries are never touched.

    Memory is bounded by construction: the per-window dict is simply
    thrown away and replaced by a fresh one every time the window
    rolls over (explicitly sanctioned by the Director's brief - "a
    plain in-memory counter reset every 60s is fine, no need for
    anything fancier" - this app's own per-minute log-line variety is
    nowhere near large enough for an unbounded dict to be a real risk,
    but a reset-per-window design can't grow unbounded even in theory).

    `now_fn` is injectable so tests can drive the window deterministically
    without a real 60-second sleep; production code (attach() below)
    always uses the default time.monotonic.
    """

    def __init__(self, limit=20, window_seconds=60.0, now_fn=time.monotonic):
        super().__init__()
        self._limit = limit
        self._window_seconds = window_seconds
        self._now = now_fn
        self._lock = threading.Lock()
        self._window_start = self._now()
        self._counts = {}
        self._handlers = []

    def attach(self, handler):
        """Register this filter on `handler` so it also knows where to
        emit the lazily-flushed "(repeated N times)" summary line for
        that handler (a plain logging.Filter has no way to inject a
        new record on its own - it can only allow/suppress the record
        it's given - so the handler reference is kept here instead)."""
        self._handlers.append(handler)
        handler.addFilter(self)
        return self

    def _flush_locked(self):
        for (logger_name, level, message), count in self._counts.items():
            if count > self._limit:
                summary = f"{message} (repeated {count} times)"
                record = logging.LogRecord(logger_name, level, "<rate-guard>",
                                           0, summary, (), None)
                for handler in self._handlers:
                    try:
                        handler.emit(record)
                    except Exception:
                        pass
        self._counts = {}
        self._window_start = self._now()

    def filter(self, record):
        try:
            message = record.getMessage()
        except Exception:
            # Malformed %-args etc. - never let this guard itself be the
            # reason a real log line goes missing.
            return True
        key = (record.name, record.levelno, message)
        with self._lock:
            if self._now() - self._window_start >= self._window_seconds:
                self._flush_locked()
            count = self._counts.get(key, 0) + 1
            self._counts[key] = count
            return count <= self._limit


# Attached to every handler basicConfig() just installed (there's
# normally exactly one - the stdout StreamHandler above) so it sees
# every record that would otherwise reach a handler, regardless of
# which logger it came from (handler-level filters run during
# propagation; a Logger-level filter would not).
for _h in logging.getLogger().handlers:
    _RepeatedMessageRateGuard().attach(_h)
del _h

# Audit fix A4 / Fable finding S3 (10 Oct 2026): httpx's own internal
# "HTTP Request: GET http://127.0.0.1:8501/...?..." line (emitted by
# _client.send() below for every proxied request, full query string
# included) logs at INFO - which this module's own basicConfig above
# would otherwise let through to the root handler. Redacting httpx's
# own log FORMAT isn't something this module can reach into, so the
# admin key (passed as ?admin=.../?preview=...) is kept out of the
# logs by raising this one logger's level instead - its "HTTP
# Request: ..." line is filtered before it ever reaches a handler.
logging.getLogger("httpx").setLevel(logging.WARNING)

# TASK 117 item 3 (Director-directed, 26 Dec 2026): yfinance's own
# scrapers/quote.py unconditionally does
# `warnings.warn("'Ticker.fast_info' is deprecated, use 'Ticker.info'
# instead.", DeprecationWarning)` inside FastInfo.__init__ - i.e. the
# warning fires as a side effect of constructing the object `.fast_info`
# itself returns, baked into the library, not something any call-site
# change here could avoid. `.info` is NOT a drop-in replacement for it:
# it's a full quoteSummary scrape (many more fields, one much heavier
# network call) rather than the deliberately lightweight "fast" quote
# endpoint fast_info exists to provide, and this codebase has heavy,
# carefully-reasoned, heavily-tested currency-detection logic (GBp/GBX
# pence-quoted LSE tickers) built on fast_info's specific dict-like
# shape and its specific "currency" field across fundamentals_data.py,
# market_cap_engine.py, portfolio_health_engine.py, quote_recorder.py
# and nightly_scan.py - swapping the accessor risks silently changing a
# currency-sensitive numeric value in five files for no behavioural
# gain. Per CLAUDE.md's "prefer additive changes over editing working
# code" and the Director's own explicitly-sanctioned fallback, this
# filters exactly that one message substring (never a blanket
# DeprecationWarning filter, which could hide an unrelated future
# deprecation) once, at process start - covering nightly_scan.py's
# fast_info calls too, since the nightly scheduler runs in this same
# process (scheduler_engine.start_with_retry(), called later in this
# same module, calls straight into nightly_scan.py - no subprocess).
warnings.filterwarnings("ignore", category=DeprecationWarning,
                        message=r"'Ticker\.fast_info' is deprecated")

PORT = int(os.environ.get("PORT", "8080"))
STREAMLIT_PORT = int(os.environ.get("STREAMLIT_INTERNAL_PORT", "8501"))
STREAMLIT_HOST = "127.0.0.1"
UPSTREAM = f"http://{STREAMLIT_HOST}:{STREAMLIT_PORT}"
DEFAULT_BASE_URL = os.environ.get(
    "PUBLIC_BASE_URL", "https://stocksdeepdive.com").rstrip("/")

# Streamlit's own app script - unchanged, still the whole app.
APP_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")

# PWA static assets (icons, offline fallback) - see scripts/generate_icons.py
# for the icons themselves. On disk this is still ./static (matches the
# brief), but it is deliberately mounted at URL prefix /pwa, NOT /static -
# Streamlit's own shell references its JS/CSS bundle at "./static/js/..."
# and "./static/css/..." relative to "/", i.e. at the URL /static/js/... on
# this site. Mounting our own assets at /static shadows that path entirely
# (StaticFiles 404s before the request ever reaches the proxy to Streamlit)
# and silently breaks the whole app - blank, unstyled page, no JS. Caught
# by hand-testing every route after wiring this up; do not rename this
# mount back to /static.
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

# Headers that describe one TCP hop and must not be copied to the next one.
HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade",
}

_streamlit_proc = None
_client: httpx.AsyncClient | None = None


# -----------------------------------
# STREAMLIT SUBPROCESS
# -----------------------------------

def _start_streamlit():
    """Launch Streamlit bound to loopback only. Nothing outside this
    container can reach it directly - every request arrives through the
    proxy below."""
    cmd = [
        sys.executable, "-m", "streamlit", "run", APP_SCRIPT,
        "--server.port", str(STREAMLIT_PORT),
        "--server.address", STREAMLIT_HOST,
        "--server.headless", "true",
        "--browser.gatherUsageStats", "false",
        # Streamlit is behind a proxy on the same machine; without this it
        # would keep trying to work out an external address for itself.
        "--server.fileWatcherType", "none",
    ]
    log.info("starting Streamlit: %s", " ".join(cmd))
    # TASK 12 (18 Oct 2026, Director-directed): SDD_PROCESS_ROLE=streamlit,
    # explicit in the child's own environment - scheduler_engine.
    # _process_role() reads this first, rather than guessing from
    # sys.argv[0] (which Streamlit's script-runner rewrites to app.py's
    # own path once it starts running the script, not to streamlit's
    # __main__.py - see that function's own TASK 12 docstring for why
    # the old guess was wrong in production). Labelling only - nothing
    # in this codebase gates behaviour on _process_role() any more.
    _env = os.environ.copy()
    _env["SDD_PROCESS_ROLE"] = "streamlit"
    return subprocess.Popen(cmd, env=_env)


async def _wait_for_streamlit(timeout=180):
    """Block until Streamlit answers its own health endpoint. The app
    imports pandas, yfinance, plotly and friends, so first boot is slow;
    serving proxy traffic before it is ready would show visitors a
    connection error instead of a loading app."""
    deadline = time.time() + timeout
    async with httpx.AsyncClient(timeout=5) as probe:
        while time.time() < deadline:
            if _streamlit_proc and _streamlit_proc.poll() is not None:
                log.error("Streamlit exited during startup (code %s)",
                          _streamlit_proc.returncode)
                return False
            try:
                r = await probe.get(f"{UPSTREAM}/_stcore/health")
                if r.status_code == 200:
                    log.info("Streamlit is up on port %s", STREAMLIT_PORT)
                    return True
            except Exception:
                pass
            await asyncio.sleep(0.5)
    log.error("Streamlit did not become healthy within %ss", timeout)
    return False


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _streamlit_proc, _client
    # 18 Sep 2026 boot-time fix: start the background scheduler HERE, at
    # FastAPI startup, instead of relying solely on app.py's
    # _start_background_scheduler() (an st.cache_resource-wrapped call
    # that only runs once a browser session actually connects to the
    # Streamlit subprocess - `streamlit run app.py` starts a server
    # process immediately, but does NOT execute app.py's own script,
    # including that call, until a client opens a session). That gap was
    # observed in production three times this week: missed 23:00 backups
    # Tue-Thu, and the lock-fix deploy this same morning sitting idle for
    # ~15 minutes with no scans/backups/watchdog running until a human
    # happened to open a page. scheduler_engine.start() is idempotent per
    # process (see its own docstring) - app.py's own call, once a session
    # eventually does open, is then a no-op in that (separate) process.
    # Never allowed to stop the site serving, same rule as every other
    # startup step below - starting a background thread essentially can't
    # fail, but there's no reason to risk it.
    #
    # CRITICAL (25 Sep 2026, owner-reported): `with suppress(Exception):`
    # was itself the single most likely place for "the scheduler isn't
    # running" to happen with zero trace anywhere - a start() failure
    # (not a tick failure inside the thread; the synchronous call here
    # creating the thread) vanished completely, indistinguishable in the
    # logs from a healthy, idle scheduler. start_with_retry() logs every
    # failed attempt loudly (full traceback) and retries with backoff on
    # its own short-lived thread, so it still can't block this lifespan
    # or fail startup - see its own docstring.
    scheduler_engine.start_with_retry(log=log.error)
    blog_store.ensure_media_dir()
    # One-time-per-post inference for posts that predate primary_ticker
    # (P3.2) - deterministic given the same title, so safe on every
    # startup; see blog_store.backfill_primary_tickers()'s own docstring.
    # Never allowed to stop the site serving.
    with suppress(Exception):
        blog_store.backfill_primary_tickers()
    # Fix 9 (2026-09-01): one-off, marker-file-guarded cleanup of the NaN
    # ASX 200/ASX 300 data saved by the 31 Aug 20:00 UTC run - see
    # nightly_scan.cleanup_fix9_nan_data()'s own docstring for the root
    # cause and what it removes. Same "never allowed to stop the site
    # serving" rule as backfill_primary_tickers() above.
    with suppress(Exception):
        nightly_scan.cleanup_fix9_nan_data()
    # Commit L (21 Sep 2026, owner-reported): one-off, marker-file-
    # guarded cleanup of any sector-universe scan (ASX A-REITs, ASX
    # Financials, etc.) that was actually saved as the WHOLE unfiltered
    # parent pool by get_universe_pool()'s old empty-filter fallback -
    # see nightly_scan.cleanup_sector_universe_pollution()'s own
    # docstring for how a polluted scan is detected and what happens to
    # it. Same "never allowed to stop the site serving" rule as the
    # Fix 9 cleanup right above.
    with suppress(Exception):
        nightly_scan.cleanup_sector_universe_pollution()
    # TASK 121C Director fix (28 Dec 2026): one-off (but harmless-to-
    # repeat) cleanup of pre-fix OG card cache files - see _og_cleanup_
    # prefix_version_cache()'s own docstring. Same "never allowed to
    # stop the site serving" rule as the two cleanups just above.
    with suppress(Exception):
        _og_cleanup_prefix_version_cache()
    # Commit 1 (23 Sep 2026, owner-reported): one-off, marker-file-
    # guarded cleanup of any ASX containment-chain/derived-universe
    # scan (All Ordinaries/ASX 300/200/100/50/20/ASX Small Ordinaries)
    # that fails scanner_engine.verify_universe_before_save() - see
    # nightly_scan.cleanup_universe_integrity_pollution()'s own
    # docstring for the root cause (ASX Small Ordinaries stuck on a
    # 79-ticker pre-Commit-I scan) and what happens to a failing scan.
    # Same "never allowed to stop the site serving" rule as the two
    # cleanups above.
    with suppress(Exception):
        nightly_scan.cleanup_universe_integrity_pollution()
    # Owner decision (28 Sep 2026): one-off, marker-file-guarded history
    # reset for the DCF growth-fade cutover (71f183b) - moves every
    # score_history row dated before the cutoff into an archive file on
    # the volume, then clears them from the live table, so every "over
    # time" chart/figure starts fresh from the corrected DCF - see
    # nightly_scan.archive_pre_growth_fade_history()'s own docstring.
    # Same "never allowed to stop the site serving" rule as the cleanups
    # above.
    with suppress(Exception):
        nightly_scan.archive_pre_growth_fade_history()
    # Commit O (21 Sep 2026, owner-verified): EBIT_FROM_PRETAX is a
    # Railway env var, not a code change - see nightly_scan.check_ebit_
    # switch_flip()'s own docstring for why flipping it needs a boot-time
    # check (a redeploy from a Railway env var change IS a fresh boot,
    # so this fires the same day the switch is flipped, not a day later
    # behind the 24h moat_cache/auto_cv_sections TTL). Same "never
    # allowed to stop the site serving" rule as the two cleanups above.
    with suppress(Exception):
        nightly_scan.check_ebit_switch_flip()
    # Commit 3 (23 Sep 2026, owner-reported): same reason as check_ebit_
    # switch_flip() right above, for MOAT_PRICING_LEVEL - see nightly_
    # scan.check_moat_pricing_level_switch_flip()'s own docstring.
    with suppress(Exception):
        nightly_scan.check_moat_pricing_level_switch_flip()
    # Commit 4 (23 Sep 2026, owner-reported): same reason, for
    # MOAT_TANGIBLE_ROIC - see nightly_scan.check_moat_tangible_roic_
    # switch_flip()'s own docstring.
    with suppress(Exception):
        nightly_scan.check_moat_tangible_roic_switch_flip()
    # Commit 5 (24 Sep 2026, owner-reported): same reason, for
    # MOAT_SLIDING - see nightly_scan.check_moat_sliding_switch_flip()'s
    # own docstring.
    with suppress(Exception):
        nightly_scan.check_moat_sliding_switch_flip()
    # URGENT Commit 1 (24 Sep 2026, owner-reported): one-off, marker-
    # guarded diagnostic retrieving tonight's 100%-errored Top 100 batch
    # (msgbatch_01XA46gE4evNBqLnZdy2EACR) directly and logging its real
    # errors verbatim - see top100_engine.diagnose_batch_01xa_once()'s
    # own docstring. Same "never allowed to stop the site serving" rule
    # as every other one-off cleanup above.
    with suppress(Exception):
        top100_engine.diagnose_batch_01xa_once()
    # TASK 66 (Director-directed, owner-approved, 16 Nov 2026): one-off,
    # marker-guarded queuing of OCL.AX into tonight's Top 100 batch, so
    # the owner can check tomorrow whether the new Recent-news-grounded
    # current_headwind now identifies one - see top100_engine.queue_
    # ocl_ax_oneoff_rescore_once()'s own docstring. Same "never allowed
    # to stop the site serving" rule as every other one-off above.
    with suppress(Exception):
        top100_engine.queue_ocl_ax_oneoff_rescore_once()
    # Newcomer persistence filter (1 Oct 2026, owner decision, v6 cost
    # task): one-off, marker-guarded seeding of pool_presence for the
    # first night the filter is active - see top100_engine.seed_pool_
    # presence_for_v6_once()'s own docstring. Same "never allowed to
    # stop the site serving" rule as every other one-off above.
    with suppress(Exception):
        top100_engine.seed_pool_presence_for_v6_once()
    # Resubmission pause (3 Oct 2026, owner-directed, resubmission-loop
    # investigation): one-off, marker-guarded - sets the pause ON for
    # the first boot after THIS deploy only, per the owner's own
    # explicit instruction, so tonight's run doesn't re-send the 69
    # tickers that came back "missing from packed batch response" on
    # 2 Oct until the root cause is understood. See top100_engine.
    # set_resubmit_pause_on_this_deploy_once()'s own docstring - same
    # "never allowed to stop the site serving" rule as every other
    # one-off above.
    with suppress(Exception):
        top100_engine.set_resubmit_pause_on_this_deploy_once()
    # Degenerate-response guard (3 Oct 2026, owner-directed): one-off,
    # marker-guarded retroactive sweep clearing any v6 score row saved
    # from a sentinel-filled template (all ten dimension scores
    # identical, every free-text field empty) rather than a real
    # judgement - see top100_engine.run_degenerate_sweep_once()'s own
    # docstring. Same "never allowed to stop the site serving" rule as
    # every other one-off above.
    with suppress(Exception):
        top100_engine.run_degenerate_sweep_once()
    # A1 (5 Oct 2026, owner-directed): one-off, marker-guarded sweep
    # converting every currently-stored "degenerate_response" failure
    # row to the new "request_blank" reason, so a ticker already
    # carrying one such strike from a whole-blank request (the ~23
    # from 4 Oct) can't be pushed to NOT RATED by a second blank
    # request tonight - see top100_engine.run_request_blank_strike_
    # conversion_once()'s own docstring for the identification method
    # and why the conversion is safe-direction-only. Same "never
    # allowed to stop the site serving" rule as every other one-off
    # above.
    with suppress(Exception):
        top100_engine.run_request_blank_strike_conversion_once()
    # Degenerate-response guard, task item 6 (3 Oct 2026, owner-
    # directed): the owner-approved release point for the resubmission
    # pause set_resubmit_pause_on_this_deploy_once() turned ON for the
    # ticker-echo-fix deploy - see top100_engine.release_resubmit_
    # pause_on_this_deploy_once()'s own docstring. Same "never allowed
    # to stop the site serving" rule as every other one-off above.
    with suppress(Exception):
        top100_engine.release_resubmit_pause_on_this_deploy_once()
    _client = httpx.AsyncClient(
        base_url=UPSTREAM, timeout=httpx.Timeout(None, connect=10.0),
        follow_redirects=False, limits=httpx.Limits(max_connections=200),
    )
    _streamlit_proc = _start_streamlit()
    # TASK 12 (18 Oct 2026, Director-directed): hand the Streamlit
    # child's own pid to scheduler_engine, so THIS process's own
    # _loop() (started above via start_with_retry(), always running
    # here at boot, in the FastAPI process) can read that child's RSS
    # directly from /proc/<pid>/status every 30 min, alongside this
    # process's own - see scheduler_engine.set_streamlit_pid()'s own
    # docstring. Never allowed to stop the site serving, same rule as
    # every other startup step in this function - reading a pid off an
    # already-created Popen handle essentially can't fail, but there's
    # no reason to risk it either.
    with suppress(Exception):
        scheduler_engine.set_streamlit_pid(_streamlit_proc.pid)
    # Don't block startup on it: /blog must answer even while the app is
    # still importing, and Railway's own health probe shouldn't time out.
    asyncio.create_task(_wait_for_streamlit())
    # Part 35.1: periodic off-request-path flush of the in-memory pulse
    # counters - see _pulse_flush_loop's own comment above for why this
    # can't be a per-request write.
    _pulse_task = asyncio.create_task(_pulse_flush_loop())
    # AI-readiness roadmap Phase 2: mcp_server.mcp is mounted below as a
    # Streamable HTTP sub-app (app.mount("/mcp", ...)), but Starlette does
    # NOT propagate this app's lifespan into a mounted sub-app on its own -
    # its session manager only starts accepting requests once its own
    # `.run()` async context has been entered. AsyncExitStack lets that
    # happen inside this same lifespan without restructuring the function
    # into nested `async with` blocks; it's exited automatically at
    # shutdown, right alongside everything below.
    async with AsyncExitStack() as mcp_stack:
        await mcp_stack.enter_async_context(mcp_server.mcp.session_manager.run())
        try:
            yield
        finally:
            # CRITICAL (26 Sep 2026, owner-reported): this whole teardown
            # used to be ONE shared `with suppress(Exception):` spanning
            # from "await _pulse_task" through the end of this block - but
            # asyncio.CancelledError has inherited from BaseException, not
            # Exception, since Python 3.8 (precisely so a broad except/
            # suppress handler can't swallow cancellation), so
            # suppress(Exception) never actually caught it: EVERY graceful
            # shutdown of this app raised CancelledError straight out of
            # this finally block ("Application shutdown failed. Exiting."
            # in the deploy logs), abandoning every step below it - the
            # flush, the Streamlit SIGTERM, and the httpx client close
            # never ran. Confirmed against real Railway deploy logs for
            # this exact service, before and after this fix - see this
            # commit's own report. The actual defect was never the
            # CancelledError itself, it was ONE shared handler making
            # every step's fate depend on every OTHER step's - so each
            # step below now gets its own try/except, logged loudly on
            # failure (never a silent suppress - the same "25 Sep 2026"
            # lesson this file already learned once above, applied here
            # too: a swallowed teardown failure is indistinguishable from
            # a clean one with zero trace anywhere).
            _pulse_task.cancel()
            try:
                await _pulse_task
            except asyncio.CancelledError:
                pass
            except Exception:
                log.warning("shutdown: pulse flush loop task raised on cancellation", exc_info=True)
            try:
                _pulse_flush_once()  # don't lose the last <60s of counts on shutdown
            except Exception:
                log.warning("shutdown: pulse flush failed", exc_info=True)
            # Signalling Streamlit to stop happens BEFORE the httpx client
            # close (reordered from before) - it's the step with a real
            # cost to delaying (Streamlit gets up to 10s to exit cleanly
            # below), and nothing about closing the httpx client helps
            # Streamlit shut down any sooner.
            try:
                if _streamlit_proc and _streamlit_proc.poll() is None:
                    log.info("stopping Streamlit")
                    _streamlit_proc.send_signal(signal.SIGTERM)
                    try:
                        _streamlit_proc.wait(timeout=10)
                    except Exception:
                        log.warning("shutdown: Streamlit did not exit within 10s of SIGTERM", exc_info=True)
            except Exception:
                log.warning("shutdown: failed to signal Streamlit to stop", exc_info=True)
            try:
                if _client:
                    await _client.aclose()
            except Exception:
                log.warning("shutdown: httpx client close failed", exc_info=True)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/pwa", StaticFiles(directory=STATIC_DIR), name="pwa_static")


# -----------------------------------------------------------------
# Mega-batch Part 35.1: fail-open HTTP-level "site pulse" counting.
#
# WHY THIS SEES DIFFERENT TRAFFIC THAN metrics_store.bump(): Streamlit is
# a single-page app - once the browser has the shell, in-session
# navigation (clicking between pages/tickers) happens over the
# persistent websocket (see this module's own docstring above), NOT as
# new HTTP requests through this middleware. So this only ever counts
# the FIRST HTTP request of a browser session: direct links, fresh
# loads/reloads, crawlers, and an article's `src=`-tagged click-through -
# a different, complementary signal from metrics_store's own per-render
# page-view counter (which fires on every Streamlit rerun/navigation,
# Streamlit-side). Both are real; neither is a duplicate of the other.
#
# WHY IN-MEMORY, NOT A DB WRITE PER REQUEST: this middleware sits in
# front of EVERY request the whole site serves, so a synchronous SQLite
# write (or even a read) on that path would be the one place a slow disk
# could show up as visible added latency for every visitor - directly
# against the instruction's own "fail-open... adds no measurable
# latency" rule. Counting a request costs two dict/set operations under
# a lock; the actual SQLite write happens later, off the request path,
# on a periodic background task (_pulse_flush_loop, started from
# lifespan()) - a missed flush (process restart mid-interval) just means
# that interval's counts are lost, which is the correct fail-open
# behaviour for a diagnostics counter, not a data-integrity one.
# -----------------------------------------------------------------
_PULSE_FLUSH_INTERVAL_SECONDS = 60

_pulse_lock = threading.Lock()
_pulse_counts: dict[str, int] = {}
_pulse_known_src_today: set[str] = set()
_pulse_known_src_day: str | None = None

# "The panel" (26 Sep 2026): top-pages-by-HUMAN-traffic tracking, same
# day-rotated-set-with-a-cap shape as _pulse_known_src_today/_day above,
# applied to page paths instead of src= tags - see
# _pulse_human_page_key()'s own docstring for the cap's reasoning and
# admin_metrics_store.MAX_NEW_HUMAN_PAGES_PER_DAY for the exact bound.
_pulse_known_human_pages_today: set[str] = set()
_pulse_known_human_pages_day: str | None = None

# Admin Dashboard Analytics Commit 3 (26 Sep 2026): (day, visitor_hash)
# pairs awaiting the next periodic flush - see admin_metrics_store.
# record_visitor_hashes()'s own docstring for why this is batched the
# same way _pulse_counts is, rather than writing to SQLite on every
# request. The hash itself is computed at REQUEST time (using the
# correct day for that exact moment), only the DISK WRITE is deferred -
# so a request in the last seconds before UTC midnight still credits
# the right day's bucket even if its flush lands just after rollover.
_pending_visitor_hashes: set[tuple[str, str]] = set()

# TASK 30 (Director-directed, 4 Nov 2026, Part B): (day, visitor_hash)
# pairs for the SEPARATE 30-day-rotating-salt hash (admin_metrics_store.
# _visitor_hash_30d()), awaiting the same periodic flush as
# _pending_visitor_hashes above - computed from the EXACT SAME ip/ua
# already read at the point below, under the EXACT SAME owner-IP-
# exclusion gate, so this table inherits that exclusion for free. Never
# joined with or substituted for _pending_visitor_hashes - see
# _visitor_hash_30d()'s own docstring for why these are two independent
# hashes answering two different questions.
_pending_visitor_hashes_30d: set[tuple[str, str]] = set()

# Admin Dashboard Analytics Commit 4 (26 Sep 2026): the asset-fetch
# promotion heuristic's in-memory, day-scoped state - "a real browser
# requests a page AND its manifest, icons or service worker within the
# same session; a scraper requests the page alone" (owner's own
# wording). This project has no cookie/session-id concept anywhere -
# the day-rotated visitor hash itself IS the closest thing to a
# "session" this design has, so "within the same session" is
# interpreted here as "this hash, today" (flagged explicitly in this
# commit's own report as a judgment call, not decided silently).
#
# _seen_page_view_hashes / _seen_asset_fetch_hashes hold hashes seen so
# far today on each side of the signal; the SAME day-rotation shape
# _pulse_known_src_today/_pulse_known_src_day already use above (a day
# tag + a clear-on-rollover set) - no separate size cap needed the way
# the cross-day-persistent DNS cache needed one, since these clear
# completely every UTC midnight and this site's own daily unique-
# visitor count (Commit 3: ~100/day on the 24 Sep replay) never
# approaches a size where a nightly-cleared, in-memory set is a
# concern. _promoted_human_hashes_today guards against re-promoting
# (and re-bumping the pulse counter for) a hash already promoted today.
# These three sets hold no path, no timestamp, no sequence - only "has
# this hash shown EITHER signal today" - cleared completely every day,
# exactly the same transient-in-memory character as the DNS
# verification cache the owner already reviewed and approved.
#
# _pending_page_buffer below is the one exception - see its own comment
# for why it's scoped to stay inside the same hard privacy rule anyway.
#
# Push 3 hardening (30 Sep 2026, owner-directed): the "never approaches
# a size where a nightly-cleared, in-memory set is a concern" reasoning
# above holds for this site's real ~100/day traffic, but has no ceiling
# of its own - a deliberate flood of fabricated IP/UA combinations
# within a single UTC day (the same threat _PENDING_PAGE_BUFFER_MAX_
# HASHES above already guards a different structure against) could
# otherwise grow these sets without bound until the next rollover.
# _ANALYTICS_HASH_SET_MAX caps each one - a hash beyond the cap is
# simply never added (same fail-safe-undercount direction as every
# other bound in this module), never evicting one already present.
_ANALYTICS_HASH_SET_MAX = 50_000
_asset_tracking_day: str | None = None
_seen_page_view_hashes: set[str] = set()
_seen_asset_fetch_hashes: set[str] = set()
_promoted_human_hashes_today: set[str] = set()

# "The panel" follow-up (26 Sep 2026, owner-specified): fixes a real gap
# the 24 Sep replay exposed - a session whose page view arrives BEFORE
# the asset fetch that confirms it human (the common real order: load a
# page, then its own icons/manifest - see the 24 Sep evidence in this
# follow-up's own commit report) had that page view permanently
# uncredited to "top pages by human traffic," because at the moment it
# arrived this hash wasn't known-human yet. This buffer holds a small,
# capped list of page paths PER UNCONFIRMED HASH, so that IF the hash
# later promotes to human (same UTC day - see _maybe_promote_to_human()
# below, which pops and credits a hash's buffer the instant it
# promotes), the pages it genuinely visited before confirmation get
# credited then - deferred attribution of a real event, never a
# fabricated one. A hash that never promotes has its buffer discarded
# at day rollover, contributing nothing - the same fail-safe-undercount
# direction as every other signal in this design.
#
# This IS the closest thing in this project to a per-visitor browsing
# trail, and the owner's own explicit call on where the hard privacy
# rule's line sits: judged to stay inside it because it is -
#   (a) in-memory only, never written to disk/DB;
#   (b) never logged - nothing in this module ever prints, logs, or
#       exc_info()'s this dict's contents;
#   (c) discarded the instant it's used (popped whole at promotion) or
#       at the next UTC day rollover, whichever comes first - never
#       carried across days, so two days' buffers can never be joined;
#   (d) bounded PER HASH at _PENDING_PAGE_BUFFER_MAX_PATHS_PER_HASH (5)
#       distinct paths - a real browser satisfies the asset-fetch
#       signal on its very first page load, so a hash buffering more
#       than a handful of distinct pages before ever showing one isn't
#       a real browser; further distinct pages for it are simply
#       dropped, never evicting an earlier one;
#   (e) bounded IN TOTAL at _PENDING_PAGE_BUFFER_MAX_HASHES (500)
#       distinct unconfirmed hashes tracked at once - an explicit
#       ceiling rather than an incidental one, so a deliberate flood of
#       fabricated IP/UA combinations (each showing one page view and
#       never confirming) can't grow this dict without limit; a hash
#       beyond that ceiling is simply never buffered, costing a
#       possible future credit, never fabricating one.
# If this reasoning is ever revisited and judged to cross the line
# after all, the fix is to delete this buffer and the top-pages-by-
# human-traffic feature with it, not to weaken these bounds - an absent
# tile beats a compromised one.
_PENDING_PAGE_BUFFER_MAX_PATHS_PER_HASH = 5
_PENDING_PAGE_BUFFER_MAX_HASHES = 500
_pending_page_buffer: dict[str, list[str]] = {}

# (day, visitor_hash) pairs newly promoted to human, awaiting the next
# periodic flush - identical batching treatment to _pending_visitor_
# hashes above, for the identical reason.
_pending_human_hashes: set[tuple[str, str]] = set()

# Admin Dashboard Analytics Commit 6 (26 Sep 2026, owner-specified):
# owner-traffic exclusion - keeps the owner's own sessions out of the
# "unique visitors"/"human sessions" figures (Commits 3-4) without ever
# silently dropping the fact that they happened; a NEW, always-bumped
# "owner_requests" pulse counter (see the middleware below) makes that
# count visible on its own, separately, regardless of whether exclusion
# is currently on.
#
# Identified by IP, not by ai_gate.is_owner()'s existing signed-in-email
# check - this middleware runs at the raw HTTP layer, before any
# Streamlit session (let alone a signed-in one) exists to check against;
# the only identity available this early is the source IP. Parsed once
# at import (same "prepared once, never per request" discipline
# visitor_classify.py's own tables already follow) from OWNER_TRAFFIC_
# IPS, a comma-separated env var - deliberately NOT the specific IP
# this project's own replay evidence already named (115.64.250.21)
# hardcoded into source control: an IP is exactly the kind of value
# this codebase already treats as config, not code (AUTH_COOKIE_SECRET,
# ADMIN_REFRESH_KEY, ...), and a home broadband IP can change. Empty by
# default - this toggle does nothing until OWNER_TRAFFIC_IPS is
# actually set (in Railway's own env var settings, not here).
_OWNER_TRAFFIC_IPS = frozenset(
    _ip.strip() for _ip in os.environ.get("OWNER_TRAFFIC_IPS", "").split(",") if _ip.strip()
)

# Toggle, default ON per the task's own wording - OWNER_TRAFFIC_EXCLUDE
# must be explicitly set to a falsy value ("0"/"false"/"no"/"off",
# case-insensitive) to let owner-IP traffic count toward visitor
# figures like anyone else's. Also parsed once at import - Railway env
# vars only change on a redeploy anyway, so there is no live-toggle
# behavior to lose by not re-reading os.environ per request.
_OWNER_TRAFFIC_EXCLUDE = os.environ.get("OWNER_TRAFFIC_EXCLUDE", "1").strip().lower() not in (
    "0", "false", "no", "off",
)


def _pulse_bump(key, n=1):
    with _pulse_lock:
        _pulse_counts[key] = _pulse_counts.get(key, 0) + n


def _pulse_reset_asset_tracking_if_new_day(day):
    """Must be called with _pulse_lock already held. Shared day-rollover
    for every asset-fetch-promotion structure - _seen_page_view_hashes/
    _seen_asset_fetch_hashes/_promoted_human_hashes_today (Commit 4) and
    _pending_page_buffer ("the panel" follow-up) - so whichever caller
    happens to see the new day first (buffering a page, or checking
    promotion) rolls over all four together in one place, never leaving
    one cleared and another not."""
    global _asset_tracking_day
    if _asset_tracking_day != day:
        _asset_tracking_day = day
        _seen_page_view_hashes.clear()
        _seen_asset_fetch_hashes.clear()
        _promoted_human_hashes_today.clear()
        _pending_page_buffer.clear()


def _pulse_buffer_pending_page(visitor_hash, day, path):
    """"The panel" follow-up (26 Sep 2026) - buffers a page path for an
    UNCONFIRMED hash (see _pending_page_buffer's own module-level
    comment for the full privacy reasoning and the two caps this
    enforces). Only ever called for a page-view request whose hash is
    NOT yet in _promoted_human_hashes_today - the middleware below is
    what decides that; this function has no opinion on promotion
    itself, only on what to remember in case it happens later.
    Deliberately never evicts an earlier path to make room for a new
    one once a hash's own per-hash cap is hit - the FIRST few pages a
    session shows are exactly the ones most likely to still be
    uncredited if promotion happens later, and there is no principled
    reason to prefer a later page over an earlier one, so this simply
    stops recording further distinct pages for that hash today."""
    with _pulse_lock:
        _pulse_reset_asset_tracking_if_new_day(day)
        bucket = _pending_page_buffer.get(visitor_hash)
        if bucket is None:
            if len(_pending_page_buffer) >= _PENDING_PAGE_BUFFER_MAX_HASHES:
                return
            bucket = []
            _pending_page_buffer[visitor_hash] = bucket
        if path not in bucket and len(bucket) < _PENDING_PAGE_BUFFER_MAX_PATHS_PER_HASH:
            bucket.append(path)


def _maybe_promote_to_human(visitor_hash, day, saw_page_view, saw_asset_fetch):
    """Admin Dashboard Analytics Commit 4 (26 Sep 2026): the asset-fetch
    positive signal, and ONLY a positive one - a hash is promoted to
    "human" the first time it has shown BOTH a page view and an
    asset-fetch request on the same UTC day (either order; both sets
    below persist across the whole day, not just one request), and
    NEVER un-promoted afterward. A privacy-hardened browser that blocks
    the manifest/icon/service-worker fetch simply never satisfies the
    second condition and stays automated_unknown for that day - it is
    never "erased" from anything, because nothing here ever removes a
    hash from _pending_visitor_hashes/daily_visitor_hashes; this
    function only ever ADDS a hash to the human set, on top of the
    visitor count Commit 3 already gives it.

    Bumps "req_class:human" ONCE PER PROMOTED HASH, not once per
    request - a meaningfully different counting rule from the OTHER
    three req_class:* keys (bumped once per matching REQUEST) - because
    "human" was never meant to be a per-request classification (see
    visitor_classify.py's own docstring: classify_request() itself
    never returns it). Summing this key for a day gives the count of
    DISTINCT sessions promoted that day, same as
    admin_metrics_store.unique_human_sessions_for_day() would report
    from the persisted hash rows - the two are expected to agree once
    process restarts are accounted for; the persisted table is the
    authority, this pulse counter is a live-dashboard convenience.

    "The panel" follow-up (26 Sep 2026): the moment a hash promotes,
    also pops whatever _pulse_buffer_pending_page() buffered for it (if
    anything) and credits each of those pages to human_page:<path> -
    outside the lock, since _pulse_human_page_key()/_pulse_bump() each
    take _pulse_lock themselves and it isn't reentrant. This is the
    ONLY place a buffered page is ever read back; it's popped (removed),
    not merely read, so a hash's buffer is credited at most once, ever."""
    buffered_pages_to_credit = None
    with _pulse_lock:
        _pulse_reset_asset_tracking_if_new_day(day)
        if saw_page_view and len(_seen_page_view_hashes) < _ANALYTICS_HASH_SET_MAX:
            _seen_page_view_hashes.add(visitor_hash)
        if saw_asset_fetch and len(_seen_asset_fetch_hashes) < _ANALYTICS_HASH_SET_MAX:
            _seen_asset_fetch_hashes.add(visitor_hash)
        if (
            visitor_hash not in _promoted_human_hashes_today
            and visitor_hash in _seen_page_view_hashes
            and visitor_hash in _seen_asset_fetch_hashes
            and len(_promoted_human_hashes_today) < _ANALYTICS_HASH_SET_MAX
        ):
            _promoted_human_hashes_today.add(visitor_hash)
            _pulse_counts["req_class:human"] = _pulse_counts.get("req_class:human", 0) + 1
            _pending_human_hashes.add((day, visitor_hash))
            buffered_pages_to_credit = _pending_page_buffer.pop(visitor_hash, None)
    if buffered_pages_to_credit:
        for buffered_path in buffered_pages_to_credit:
            _pulse_bump(_pulse_human_page_key(buffered_path))


_PULSE_SRC_SANITIZE_RE = re.compile(r"[^a-z0-9-]")


def _pulse_sanitize_src(raw):
    """Instruction, verbatim: "sanitize: strip non [a-z0-9-], truncate to
    40 chars" - applied before the tag ever reaches the distinct-tags-
    per-day cap below, so a hostile/junk src= value can't both flood the
    cap AND land unsanitized characters in the stored key."""
    return _PULSE_SRC_SANITIZE_RE.sub("", raw.strip().lower())[:40]


def _pulse_src_key(src):
    """Folds a sanitized `src=` query tag into a bounded 'src:<tag>' key,
    or 'src:other' once today has already seen
    admin_metrics_store.MAX_NEW_SRC_TAGS_PER_DAY distinct tags - see that
    constant's own docstring for why this cap exists and why it's
    enforced here, in memory, before anything ever reaches SQLite."""
    global _pulse_known_src_day
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    cap = admin_metrics_store.MAX_NEW_SRC_TAGS_PER_DAY if admin_metrics_store else 50
    with _pulse_lock:
        if _pulse_known_src_day != today:
            _pulse_known_src_day = today
            _pulse_known_src_today.clear()
        if src in _pulse_known_src_today:
            return f"src:{src}"
        if len(_pulse_known_src_today) >= cap:
            return "src:other"
        _pulse_known_src_today.add(src)
        return f"src:{src}"


def _pulse_human_page_key(path):
    """"The panel" (26 Sep 2026): folds a page path into a bounded
    'human_page:<path>' key, or 'human_page:other' once today has already
    seen admin_metrics_store.MAX_NEW_HUMAN_PAGES_PER_DAY distinct pages -
    the exact same cap-then-fold shape _pulse_src_key() above already
    uses for src= tags, applied here because a page path can also be
    visitor-influenced (a /s/<ticker> snapshot takes an arbitrary ticker
    segment) and this counter's caller (see the middleware below) only
    ever calls it for requests already gated to non-crawler/non-scanner,
    already-promoted-human hashes - real traffic, but still worth the
    same defensive bound as the src= cap, for the same reason: an
    enumerated flood of fake paths must fold into "other" rather than
    growing this key space without limit. request.url.path never
    includes the query string, so this is already the bare path, not a
    raw querystring-bearing URL; truncated to 80 chars as a second,
    independent guard against a pathological single value."""
    global _pulse_known_human_pages_day
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    cap = admin_metrics_store.MAX_NEW_HUMAN_PAGES_PER_DAY if admin_metrics_store else 50
    key_path = (path or "/")[:80]
    with _pulse_lock:
        if _pulse_known_human_pages_day != today:
            _pulse_known_human_pages_day = today
            _pulse_known_human_pages_today.clear()
        if key_path in _pulse_known_human_pages_today:
            return f"human_page:{key_path}"
        if len(_pulse_known_human_pages_today) >= cap:
            return "human_page:other"
        _pulse_known_human_pages_today.add(key_path)
        return f"human_page:{key_path}"


# Instruction, verbatim: "the ticker for /research?ticker=X and
# /deep-dive?ticker=X views" - these are the two st.Page url_path values
# (app.py's PG_RESEARCH/PG_DEEP_DIVE) that take a ?ticker= query param.
# Same "first HTTP hit of a session only" caveat as every other counter
# in this middleware - see the module-level comment above _pulse_counts.
_PULSE_TICKER_VIEW_PATHS = {"/research": "research", "/deep-dive": "deep_dive"}


def _pulse_flush_once():
    with _pulse_lock:
        batch = dict(_pulse_counts)
        _pulse_counts.clear()
        visitor_batch = set(_pending_visitor_hashes)
        _pending_visitor_hashes.clear()
        visitor_batch_30d = set(_pending_visitor_hashes_30d)
        _pending_visitor_hashes_30d.clear()
        human_batch = set(_pending_human_hashes)
        _pending_human_hashes.clear()
    if admin_metrics_store is None:
        return
    if batch:
        try:
            admin_metrics_store.bump_many(batch)
        except Exception:
            log.warning("pulse metrics flush failed - this interval's counts are lost")
    if visitor_batch:
        try:
            admin_metrics_store.record_visitor_hashes(visitor_batch)
        except Exception:
            log.warning("visitor-hash flush failed - this interval's unique-visitor hashes are lost")
    if visitor_batch_30d:
        try:
            admin_metrics_store.record_visitor_hashes_30d(visitor_batch_30d)
        except Exception:
            log.warning("30d-visitor-hash flush failed - this interval's returning-visitor hashes are lost")
    if human_batch:
        try:
            admin_metrics_store.record_human_hashes(human_batch)
        except Exception:
            log.warning("human-hash flush failed - this interval's promoted-session hashes are lost")


async def _pulse_flush_loop():
    while True:
        await asyncio.sleep(_PULSE_FLUSH_INTERVAL_SECONDS)
        _pulse_flush_once()


@app.middleware("http")
async def _pulse_counting_middleware(request: Request, call_next):
    """Fail-open request counter - see the module-level comment above
    _pulse_counts for the full design. The try/except around the
    counting itself (not around call_next) means a bug here can never
    turn into a 500 for a real visitor and never changes the response
    that _proxy/every other route already produced.

    Admin Dashboard Analytics Commit 1 (26 Sep 2026): also classifies
    this request (visitor_classify.classify_request - see that module's
    own docstring for the full design) and bumps a SEPARATE new
    "req_class:<label>" counter alongside "requests" - the existing
    "requests" bump above is completely untouched (same key, same
    unconditional every-request increment it's always had), and the
    four new req_class:* keys are additive series, never a redefinition
    of anything that already existed. Classification never touches
    disk/DB itself - see that module's own docstring - it just returns
    a short label string that this same in-memory pulse-counter path
    (already flushed periodically by _pulse_flush_once(), never
    per-request) eventually persists as an aggregate count, exactly
    like every other pulse counter here.

    Commit 2 (26 Sep 2026) adds two more additive, disk-shape-unchanged
    things, both wrapped in this same suppress-and-continue try/except:
    a "page_views" pulse counter, bumped only when
    visitor_classify.is_page_view_path() says this path is a real page
    (never for /_stcore/*, static assets, PWA icons, manifest/sw.js/
    robots.txt/sitemap.xml/llms*.txt/feed.xml/og-card/blog-media hits -
    see that function's own module for the exact list and the replay
    evidence behind it); and a fire-and-forget
    asyncio.create_task(...) of visitor_classify.maybe_verify_crawler_async()
    - NEVER awaited, so a slow/hanging DNS lookup can never delay this
    or any other request. Both call straight into visitor_classify,
    which does no I/O of its own - see that module's docstring.

    Commit 3 (26 Sep 2026) computes this request's day-rotated visitor
    hash (admin_metrics_store._visitor_hash(ip, ua, day) - the EXACT
    same construction _acct_hash()/record_signin() already use for the
    unique-signed-in-accounts figure, reused verbatim, but hashing IP+UA
    together rather than IP alone - see that function's own docstring
    for why: an IP is not an identity the way an email is, and hashing
    the UA in alongside it separates distinct devices sharing one
    address without making the record any more identifiable) ONLY when
    this request's label is neither known_crawler nor vuln_scanner -
    "unique visitors" excluding the two categories this project already
    knows for certain aren't visitors is a meaningfully less-misleading
    number than "unique IPs of any kind" would be, even though it is
    NOT yet "unique HUMAN visitors" (classify_request() never returns
    human on its own - that further narrowing is a later commit's job).
    The hash itself costs one sha256 call and a set.add() here - no
    I/O; the actual disk write is deferred to _pulse_flush_once() below
    via admin_metrics_store.record_visitor_hashes(), the SAME
    periodic-flush treatment the "requests"/"req_class:*"/"page_views"
    pulse counters already get, for the same reason: keep every
    per-request cost in this middleware off the disk-I/O path.

    Commit 4 (26 Sep 2026) adds the asset-fetch positive signal: when
    this same request is either a page view (is_page_view_path) or an
    asset fetch (visitor_classify.is_asset_fetch_path - manifest, icon,
    service worker) for a hash that ALSO shows the other side of that
    pair sometime the same day, _maybe_promote_to_human() (see its own
    docstring) promotes that hash to "human" - a POSITIVE-ONLY signal,
    never a demotion: a session that shows neither, or only one side,
    simply stays automated_unknown, exactly as it already was under
    Commit 3. This never runs for known_crawler/vuln_scanner requests,
    same gating as the visitor-hash write directly above.

    Commit 5 (26 Sep 2026) buckets this request's Referer header via
    visitor_classify.bucket_referrer() (x/google/reddit/linkedin/
    direct/other - see that function's own docstring) and bumps
    "referrer:<bucket>" - never the header's own value, which this
    middleware never even holds onto past this one line. Unlike the
    visitor-hash/human-promotion block above, this runs for EVERY
    request regardless of classify_request()'s label - a judgment
    call, not an assumption: the task names no such restriction, and a
    bucketed referrer stays a small, fixed-vocabulary counter no matter
    how many labels it's spread across; filtering this to human-only
    traffic, if wanted, is left to the eventual panel to decide.

    Commit 6 (26 Sep 2026) adds owner-traffic exclusion: a request from
    an IP in _OWNER_TRAFFIC_IPS always bumps "owner_requests" (visible
    on its own, never silently dropped), and - only when
    _OWNER_TRAFFIC_EXCLUDE is true, the default - is ALSO excluded from
    the visitor-hash/human-promotion block above entirely (never added
    to _pending_visitor_hashes, never considered for promotion), so the
    owner's own browsing never inflates "unique visitors" or "human
    sessions." req_class:*/page_views/referrer:* are untouched by this
    exclusion - those are raw request tallies, not visitor figures, and
    stay accurate for every request regardless of whose it is.

    "The panel" (26 Sep 2026, the project's final deliverable) adds one
    more counter: "human_page:<path>". A page-view request whose hash is
    ALREADY in _promoted_human_hashes_today at this exact point (known
    human from an earlier signal today) is credited immediately. A
    page-view request whose hash is NOT yet known human is instead
    buffered (_pulse_buffer_pending_page() - see _pending_page_buffer's
    own module-level comment for the full design and its privacy
    bounds) rather than dropped outright: if that hash goes on to
    promote later the same day, _maybe_promote_to_human() pops and
    credits every page genuinely buffered for it, including the
    session's very first page. A hash that never promotes has its
    buffer discarded at day rollover, contributing nothing - the
    original (26 Sep) version of this feature credited nothing at all
    for a session whose page view arrived before its confirming asset
    fetch, which the 24 Sep replay showed was the COMMON case (both of
    that day's two real human sessions loaded their one page, then
    their icons/manifest, a second later); this buffer is the owner-
    specified fix for that gap, still crediting only pages a hash
    genuinely showed - deferred attribution of a real event, never an
    invented one. Gated by the same enclosing block as the visitor-
    hash/promotion logic above, so it already excludes known_crawler/
    vuln_scanner and (by default) the owner's own IP without any
    separate check."""
    response = await call_next(request)
    try:
        _pulse_bump("requests")
        if response.status_code >= 500:
            _pulse_bump("requests_5xx")
        if visitor_classify is not None:
            ua = request.headers.get("user-agent", "")
            ip = _client_ip(request)
            path = request.url.path
            label = visitor_classify.classify_request(ua, ip, path)
            _pulse_bump(f"req_class:{label}")
            is_page_view = visitor_classify.is_page_view_path(path)
            if is_page_view:
                _pulse_bump("page_views")
            asyncio.create_task(visitor_classify.maybe_verify_crawler_async(ua, ip))
            is_owner_ip = bool(ip) and ip in _OWNER_TRAFFIC_IPS
            if is_owner_ip:
                _pulse_bump("owner_requests")
            if admin_metrics_store is not None and label not in (
                visitor_classify.KNOWN_CRAWLER, visitor_classify.VULN_SCANNER,
            ) and ip and ua and not (is_owner_ip and _OWNER_TRAFFIC_EXCLUDE):
                day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                h = admin_metrics_store._visitor_hash(ip, ua, day)
                h30 = admin_metrics_store._visitor_hash_30d(ip, ua, day)
                with _pulse_lock:
                    _pending_visitor_hashes.add((day, h))
                    _pending_visitor_hashes_30d.add((day, h30))
                is_asset_fetch = visitor_classify.is_asset_fetch_path(path)
                if is_page_view:
                    if h in _promoted_human_hashes_today:
                        _pulse_bump(_pulse_human_page_key(path))
                    else:
                        _pulse_buffer_pending_page(h, day, path)
                if is_page_view or is_asset_fetch:
                    _maybe_promote_to_human(h, day, is_page_view, is_asset_fetch)
            ref_bucket = visitor_classify.bucket_referrer(request.headers.get("referer", ""))
            _pulse_bump(f"referrer:{ref_bucket}")
        src = _pulse_sanitize_src(request.query_params.get("src") or "")
        if src:
            _pulse_bump(_pulse_src_key(src))
        _tv_key = _PULSE_TICKER_VIEW_PATHS.get(request.url.path)
        if _tv_key:
            ticker = (request.query_params.get("ticker") or "").strip().upper()[:12]
            if ticker:
                _pulse_bump(f"ticker_view:{_tv_key}:{ticker}")
    except Exception:
        pass
    return response


# "One slow page must never freeze the whole site" (4 Oct 2026, Director-
# directed, written on Andrew's request): a request slower than this
# logs a one-line warning so a future slow route - whatever it turns out
# to be - shows up in the Railway logs immediately, the same way this
# task's own live evidence (GET /es/calendar running 133s, GET /robots.txt
# blocked for the same 133s) would have been visible the moment it
# started, not only after Andrew noticed the site had frozen.
_SLOW_REQUEST_THRESHOLD_SECONDS = 5.0


@app.middleware("http")
async def _slow_request_logging_middleware(request: Request, call_next):
    """Logs ONLY - never changes the response, its status code, or its
    headers (this task's own explicit rule: "Log only. Change nothing
    about the response."). Measures wall-clock time around call_next()
    (the same measurement point _pulse_counting_middleware already uses
    for its own bookkeeping, just timed here instead of counted) and, for
    anything at or above _SLOW_REQUEST_THRESHOLD_SECONDS, logs exactly:
    "[slow] GET /calendar 12.3s" - method, PATH ONLY (never the query
    string, which can carry a ticker/email/token value that doesn't
    belong in a log line), one-decimal elapsed seconds. A separate
    middleware from _pulse_counting_middleware above rather than folded
    into it - that one's own try/except-wrapped body is already large
    and serves a different purpose (visitor analytics); this one is
    small, single-purpose, and easy to verify in isolation."""
    t0 = time.monotonic()
    response = await call_next(request)
    elapsed = time.monotonic() - t0
    if elapsed >= _SLOW_REQUEST_THRESHOLD_SECONDS:
        log.warning("[slow] %s %s %.1fs", request.method, request.url.path, elapsed)
    return response


# -----------------------------------
# HELPERS
# -----------------------------------

def _base_url(request: Request) -> str:
    """Canonical origin for links written into HTML/XML. Pinned to
    PUBLIC_BASE_URL by default so a page served on www. and on the apex
    still declares one canonical address (duplicate content across two
    hostnames splits ranking signals); falls back to the request's own
    origin when the env var is cleared, which is what makes local testing
    work."""
    if DEFAULT_BASE_URL:
        return DEFAULT_BASE_URL
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("host", f"localhost:{PORT}")
    return f"{proto}://{host}"


def _is_https(request: Request) -> bool:
    return request.headers.get("x-forwarded-proto", request.url.scheme) == "https"


def _same_origin(request: Request) -> bool:
    """True only when the request's own Origin (or, failing that, Referer)
    header names THIS site's own host - a real fetch() call from a page
    served by this app always sends one of these; a cross-site request
    (an <img>/<form> from another page, or a bare curl) generally won't
    have a matching one. Used to gate the auth-cookie-setting endpoints
    below against CSRF/session-fixation (see their own docstrings).

    Audit fix A3 / Fable finding S1 (10 Oct 2026): this used to be a
    plain substring check (`host in origin`), so a crafted Origin/
    Referer where the real host is merely a SUBSTRING - e.g.
    "https://stocksdeepdive.com.evil.com" (the real host as a prefix
    of an attacker domain) or "https://evil.com/?r=stocksdeepdive.com"
    (the real host embedded in a query string) - both wrongly passed.
    Now an EXACT netloc comparison via urllib.parse.urlsplit, with the
    Referer fallback held to the same exact standard - never a
    substring match either way."""
    host = request.headers.get("host", "")
    if not host:
        return False
    origin = request.headers.get("origin")
    if origin:
        return urlsplit(origin).netloc == host
    referer = request.headers.get("referer")
    if referer:
        return urlsplit(referer).netloc == host
    return False


def _signed_in_email(request: Request):
    """The visitor's signed-in email, resolved directly from the sdd_auth
    cookie (email_auth.session_email) - completely independent of
    Streamlit's own session state, since this process never talks to
    Streamlit for these calls. Used only by the /push/* routes below."""
    tok = request.cookies.get("sdd_auth")
    if not tok:
        return None
    try:
        return email_auth.session_email(tok)
    except Exception:
        return None


def _client_ip(request: Request) -> str:
    """Best-effort visitor IP for the comment rate-limit hash - Railway
    sits this process behind a proxy, so the socket peer (request.client)
    is the proxy, not the visitor; X-Forwarded-For's first hop is the
    real one when present."""
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else ""


# Audit fix (3.2): paywall_engine.write_auth_cookie() previously wrote the
# 90-day sdd_auth session cookie via client-side `document.cookie=...`
# (the only option available from inside Streamlit itself, which can't set
# real response headers) - meaning it had no HttpOnly flag and was fully
# readable by any JS on the page. That's a structural risk: a future XSS
# ANYWHERE on the site (this codebase's own blog CMS renders admin-authored
# HTML - see the admin-key hardening above) would be an immediate full
# account-takeover, not just page defacement, since the token itself is
# the only thing protecting a signed-in session. This process (server.py)
# DOES control real HTTP response headers, and proxies every request to
# the same origin Streamlit serves from - so Streamlit can fire a same-
# origin fetch() here instead of writing the cookie itself, and let this
# process set it properly. The session token's own generation/validation
# in email_auth.py is completely unchanged by this - only HOW the browser
# ends up holding it changes.
#
# POST (not GET) + the _same_origin() check together are what stop this
# becoming a session-fixation hole: a GET endpoint that sets a cookie from
# a plain query param would be triggerable from a bare <img src=...> tag
# planted on any other website, letting an attacker fixate a victim's
# cookie to a token the attacker already controls.
@app.post("/_auth/set-cookie", include_in_schema=False)
async def auth_set_cookie(request: Request):
    if not _same_origin(request):
        return Response(status_code=403)
    try:
        body = await request.json()
    except Exception:
        body = {}
    tok = (body.get("tok") or "").strip()
    if not tok or len(tok) > 256:
        return Response(status_code=400)
    # Audit fix A3 / Fable finding S2 (10 Oct 2026): same-origin alone
    # let a caller set sdd_auth to ANY string up to 256 chars, real
    # session or not - refuse unless the token actually resolves to a
    # currently-valid session, so this endpoint can never be used to
    # fixate a cookie to a token that isn't (or is no longer) real.
    email = await run_in_threadpool(email_auth.session_email, tok)
    if not email:
        return Response(status_code=403)
    resp = Response(status_code=204)
    resp.set_cookie("sdd_auth", tok, max_age=90 * 24 * 3600, path="/",
                     httponly=True, secure=_is_https(request), samesite="lax")
    return resp


@app.post("/_auth/clear-cookie", include_in_schema=False)
async def auth_clear_cookie(request: Request):
    if not _same_origin(request):
        return Response(status_code=403)
    resp = Response(status_code=204)
    resp.delete_cookie("sdd_auth", path="/")
    return resp


def _html(content, status=200, cache="public, max-age=300", extra_headers=None):
    headers = {"Cache-Control": cache}
    if extra_headers:
        headers.update(extra_headers)
    return HTMLResponse(content, status_code=status, headers=headers)


# -----------------------------------
# WHICH PAGES THIS SERVER RENDERS ITSELF
#
# /blog is always served here - it has no Streamlit equivalent. The app's
# own pages are a different matter: rendering them as HTML makes them
# indexable, but it also replaces the live Streamlit page a visitor sees,
# and that is a product decision rather than a technical one. So it is
# OFF by default and turned on per page with an environment variable:
#
#   INDEXABLE_PAGES=all
#   INDEXABLE_PAGES=/methodology,/about,/privacy
#
# Unset (the default), every app URL behaves exactly as it did before this
# server existed: proxied straight to Streamlit.
# -----------------------------------
_INDEXABLE_RAW = os.environ.get("INDEXABLE_PAGES", "").strip()
_INDEXABLE_ALL = _INDEXABLE_RAW.lower() in ("all", "*", "true", "yes")
_INDEXABLE = {p.strip() for p in _INDEXABLE_RAW.split(",") if p.strip()}


def _renders_html(path) -> bool:
    # Fix 3, AI fixes round 1 (2026-08-31): /how-we-use-ai is a NEW page
    # (added under AI-readiness roadmap Phase 10), not one of the three
    # legacy word-identical static pages this INDEXABLE_PAGES opt-in gate
    # was built for - it was falling through to the proxied Streamlit
    # shell (and picking up that path's x-robots-tag: noindex) unless an
    # operator remembered to also add it to INDEXABLE_PAGES. Served
    # unconditionally instead, the same way /s/* and /track-record
    # already are below (no _renders_html gate on either) - this is the
    # single gate function content_page() AND the sitemap builder both
    # call, so returning True here for this one path fixes indexing and
    # sitemap inclusion together, with zero change to how /methodology,
    # /about and /privacy behave (they still need INDEXABLE_PAGES).
    if path == "/how-we-use-ai":
        return True
    return _INDEXABLE_ALL or path in _INDEXABLE


# Audit fix 4.3: the specific query param keys that mean "this is a real
# use of the app, not a plain visit" - ?ticker=/?tickers= (a Deep
# Dive/Comparison/Scanner lookup), ?admin= (full-view unlock), ?code=/
# ?state= (Google's OAuth callback), ?app=1 (the explicit "give me the
# live app" link), ?src= (article attribution the app records). home()
# and tool_landing() used to gate on "any query string present at all",
# which also caught harmless marketing/tracking params (utm_source,
# utm_medium, gclid, fbclid, ...) - sending exactly the visitors most
# likely to convert (people who just clicked a link) to the slow,
# title-less JS shell instead of the fast indexed static page.
# content_page() already gets this right by ignoring the query entirely
# (its pages never behave differently based on query params).
#
# Español instruction, Part 2: "lang" joins this set so a bare
# ?lang=es on a tool-landing path (/deep-dive, /research, etc. - no
# ticker) still boots the interactive Streamlit app instead of the fast
# static landing page, which has no language switching of its own. This
# is exactly what "so the owner's Spanish Reddit posts can link straight
# in" (Part 1's architecture note) needs: a bare /deep-dive?lang=es link
# has to reach the app.py page that actually reads ?lang=, not the
# static shell. content_page()'s own four pages (methodology/about/
# privacy/how-we-use-ai) are unaffected either way - they're real /es/
# path twins now, not query-driven, and don't consult this set at all.
# Part 37: "universe" joins this set so a bare /scanner?universe=... pill
# link (app.py's new HTML-chip universe picker - see
# _scanner_universe_href, app.py) boots the interactive Streamlit app
# instead of the fast static landing page, exactly like "ticker" already
# does for /research and /deep-dive. No ?universe= link existed anywhere
# on the site before this Part.
# SEO Commit B (18 Sep 2026): "tool" added - /tools?tool=<id> is the
# live app's own existing deep-link (page_tools() already reads
# st.query_params.get("tool") with zero app.py changes needed - verified
# against the current app.py before this commit). Before this addition
# that URL fell through to the new curated /tools index page below
# instead of forcing straight through to Streamlit, which would have
# broken the Money Tools hub cards' own existing "/tools?tool=<id>"
# links (_tools_card_href() in app.py) the moment a curated /tools route
# existed - this one-line addition is what keeps that real, already-
# shipped in-app navigation working exactly as before.
_STREAMLIT_ONLY_PARAMS = {"ticker", "tickers", "admin", "code", "state", "app", "src", "lang",
                          "universe", "tool"}


def _needs_streamlit(request: Request) -> bool:
    return bool(set(request.query_params.keys()) & _STREAMLIT_ONLY_PARAMS)


def _count_view(page, ticker=None, lang=None):
    """Keep the admin Stats popover honest. These pages used to be counted
    by app.py's _bump_page_view; now that they are served here, the count
    has to happen here or the numbers silently stop.

    Commit F (18 Sep 2026): `lang` records this fast/static path's own
    language - callers that already compute a local `lang` var for their
    hreflang/rendering (every /es/-twinned route below) pass it straight
    through; a route with no /es/ twin (home, blog posts) omits it and
    falls back to "en", which is what it always is. Fails open to "en" on
    anything else too (None, "", garbage) - a language mis-detection must
    never break a render, same as every other counting call on this
    page."""
    if not metrics_store:
        return
    try:
        metrics_store.bump(page, ticker=ticker, lang=(lang or "en"))
    except Exception:
        pass


# Audit fix (3.1): this endpoint is a stateless GET with no session
# overhead - before this fix it was directly brute-forceable from a
# script with zero rate limiting anywhere. Same process-wide lockout
# shape as app.py's admin-key check (see _admin_key_locked_out() there);
# this is a separate process (server.py is the FastAPI proxy, app.py is
# the Streamlit process it launches as a subprocess - see this module's
# own docstring), so it needs its own counter rather than sharing state.
_ADMIN_PREVIEW_LOCKOUT_MAX_ATTEMPTS = 8
_ADMIN_PREVIEW_LOCKOUT_WINDOW_SECONDS = 600
_admin_preview_fail_times: list = []


def _admin_preview_locked_out() -> bool:
    now = time.time()
    while (_admin_preview_fail_times
           and now - _admin_preview_fail_times[0] > _ADMIN_PREVIEW_LOCKOUT_WINDOW_SECONDS):
        _admin_preview_fail_times.pop(0)
    return len(_admin_preview_fail_times) >= _ADMIN_PREVIEW_LOCKOUT_MAX_ATTEMPTS


def _admin_preview_ok(request: Request) -> bool:
    """Draft posts are viewable at their real URL only by the admin - the
    same ADMIN_REFRESH_KEY the app uses, passed as ?preview=<key>. Drafts
    are noindex, absent from the index, sitemap and feed."""
    key = os.environ.get("ADMIN_REFRESH_KEY", "").strip()
    if not key:
        return False
    supplied = (request.query_params.get("preview") or "").strip()
    if not supplied:
        return False
    if _admin_preview_locked_out():
        return False
    if hmac.compare_digest(supplied, key):
        return True
    _admin_preview_fail_times.append(time.time())
    return False


# TASK 121B PART B2 (Director-directed, urgent, 27 Dec 2026): the
# weekly dependency-update-check GitHub Actions workflow reports its
# result here. Same ADMIN_REFRESH_KEY + hmac.compare_digest + process-
# wide lockout-counter shape as _admin_preview_ok()/_admin_preview_
# locked_out() right above - its own SEPARATE counter, per that
# function's own comment ("needs its own counter rather than sharing
# state"), since this is a different caller (a GitHub Actions runner,
# not a browser) hitting a different route.
_DEPS_CHECK_LOCKOUT_MAX_ATTEMPTS = 8
_DEPS_CHECK_LOCKOUT_WINDOW_SECONDS = 600
_deps_check_fail_times: list = []


def _deps_check_locked_out() -> bool:
    now = time.time()
    while (_deps_check_fail_times
           and now - _deps_check_fail_times[0] > _DEPS_CHECK_LOCKOUT_WINDOW_SECONDS):
        _deps_check_fail_times.pop(0)
    return len(_deps_check_fail_times) >= _DEPS_CHECK_LOCKOUT_MAX_ATTEMPTS


def _deps_check_auth_ok(request: Request) -> bool:
    key = os.environ.get("ADMIN_REFRESH_KEY", "").strip()
    if not key:
        return False
    supplied = (request.headers.get("x-admin-key") or "").strip()
    if not supplied:
        return False
    if _deps_check_locked_out():
        return False
    if hmac.compare_digest(supplied, key):
        return True
    _deps_check_fail_times.append(time.time())
    return False


@app.post("/admin/deps-check-report", include_in_schema=False)
async def admin_deps_check_report(request: Request):
    """TASK 121B PART B2/B5: the weekly dependency-update-check
    workflow's own report endpoint - body: {"ok": bool, "outdated":
    [{"package", "current", "latest"}, ...], "error_message":
    str|None}. Stores the LATEST result only (dependency_check_store.
    save_latest()) for PART B3's own Admin "Updates" tab to read, then
    calls dependency_check_store.maybe_push_alert() - the SAME is_red()/
    red_reason() decision the bell and Updates tab use (Director fix
    round, 28 Dec 2026: this endpoint no longer makes its own separate
    ok/outdated-based red decision, since that silently missed "no
    report arrived at all" - see dependency_check_store.is_red()'s own
    docstring). This call only ever catches "a fresh report just
    turned red"; scheduler_engine.py's own daily tick is what catches
    the workflow going silent entirely, since nothing calls this
    endpoint at all in that case."""
    if not _deps_check_auth_ok(request):
        return Response(status_code=403)
    try:
        body = await request.json()
    except Exception:
        return Response(status_code=400)
    if not isinstance(body, dict):
        return Response(status_code=400)
    ok = bool(body.get("ok"))
    outdated = body.get("outdated")
    if not isinstance(outdated, list):
        outdated = []
    error_message = body.get("error_message")
    if error_message is not None:
        error_message = str(error_message)[:500]
    await run_in_threadpool(
        dependency_check_store.save_latest, ok, outdated, error_message)
    await run_in_threadpool(dependency_check_store.maybe_push_alert)
    return Response(status_code=204)


# -----------------------------------
# PWA ROUTES (Part 1/2) - manifest, service worker, favicon.
#
# Registered here, well before the catch-all proxy at the bottom of this
# file, so they answer directly instead of falling through to Streamlit.
# Icons themselves are plain files under STATIC_DIR, served by the
# app.mount("/pwa", ...) above - see scripts/generate_icons.py.
# -----------------------------------

_MANIFEST_JSON = """{
  "name": "StocksDeepDive",
  "short_name": "StocksDD",
  "start_url": "/",
  "scope": "/",
  "display": "standalone",
  "background_color": "#0b1220",
  "theme_color": "#0b1220",
  "description": "Free-data intrinsic value, quality and crowd-psychology research for any ASX or US stock.",
  "icons": [
    {"src": "/pwa/icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
    {"src": "/pwa/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
    {"src": "/pwa/icons/icon-512-maskable.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}
  ]
}
"""


@app.get("/manifest.webmanifest", include_in_schema=False)
async def manifest():
    return Response(_MANIFEST_JSON, media_type="application/manifest+json",
                    headers={"Cache-Control": "public, max-age=3600"})


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    path = os.path.join(STATIC_DIR, "icons", "favicon.ico")
    return FileResponse(
        path, media_type="image/x-icon",
        headers={"Cache-Control": "public, max-age=86400"})


# Part 2's minimal service worker. Served from the ROOT (not /static/sw.js)
# deliberately: a service worker's scope is capped at the directory it's
# served from, and Part 2 needs it controlling the whole origin (/) to
# intercept navigations on every page, not just /static/*.
@app.get("/sw.js", include_in_schema=False)
async def service_worker():
    path = os.path.join(STATIC_DIR, "sw.js")
    return FileResponse(
        path, media_type="application/javascript",
        # Never cached by the browser's HTTP cache - a stale SW.js would
        # keep re-registering old logic indefinitely (the browser only
        # checks for a new SW.js on navigation/registration, and an HTTP
        # cache hit would hide a real update from even that check).
        headers={"Cache-Control": "no-cache"})


# -----------------------------------
# WEB PUSH (Part 3) - subscribe/unsubscribe/test, plus the public key the
# browser needs to create a subscription in the first place.
#
# Identity for all three POST routes below comes ONLY from the sdd_auth
# cookie (see _signed_in_email above), resolved the exact same way
# email_auth/paywall_engine resolve it - never from anything the client
# claims about itself in the request body. This is what lets these routes
# work with zero Streamlit involvement: the browser's own push-subscribe
# JS (rendered inside the app via st.components.v1.html, since it needs a
# same-origin frame with real script execution - see app.py's
# _render_push_control) calls straight back to this process with
# credentials:'include', and this process alone decides whose account the
# subscription belongs to.
# -----------------------------------

@app.get("/push/vapid-public-key", include_in_schema=False)
async def push_vapid_public_key():
    """Public by design - this is the applicationServerKey every browser's
    pushManager.subscribe() call needs, not a secret. Empty string (not an
    error) when VAPID isn't configured yet, so the UI can show "not
    available yet" instead of a broken fetch."""
    key = os.environ.get("VAPID_PUBLIC_KEY", "").strip()
    return PlainTextResponse(key, headers={"Cache-Control": "public, max-age=3600"})


@app.post("/push/subscribe", include_in_schema=False)
async def push_subscribe(request: Request):
    if not _same_origin(request):
        return Response(status_code=403)
    email = _signed_in_email(request)
    if not email:
        return Response(status_code=401)
    try:
        body = await request.json()
    except Exception:
        return Response(status_code=400)
    ok = await run_in_threadpool(push_store.subscribe, email, body)
    if not ok:
        return Response(status_code=400)
    return Response(status_code=204)


@app.post("/push/unsubscribe", include_in_schema=False)
async def push_unsubscribe(request: Request):
    if not _same_origin(request):
        return Response(status_code=403)
    email = _signed_in_email(request)
    if not email:
        return Response(status_code=401)
    try:
        body = await request.json()
    except Exception:
        body = {}
    endpoint = (body.get("endpoint") or "").strip()
    # Only ever unsubscribe a device that actually belongs to the caller -
    # a signed-in visitor has no business deleting anyone else's
    # subscription even if they somehow knew (or guessed) its endpoint.
    await run_in_threadpool(_unsubscribe_push_sync, endpoint, email)
    return Response(status_code=204)


def _unsubscribe_push_sync(endpoint, email):
    if endpoint and push_store.endpoint_owner(endpoint) == email:
        push_store.unsubscribe(endpoint)


@app.post("/push/send-test", include_in_schema=False)
# Plain def, not async def - runs in Starlette's own worker thread
# pool automatically (no event-loop change needed); see the
# run_in_threadpool import's own comment at the top of this file.
def push_send_test(request: Request):
    """Backs the admin-only "send test notification to my devices" button
    (app.py gates who ever sees that button; this route itself just
    requires sign-in and always targets the caller's OWN devices, never
    an arbitrary email, so there is no privilege check to get wrong here)."""
    if not _same_origin(request):
        return Response(status_code=403)
    email = _signed_in_email(request)
    if not email:
        return Response(status_code=401)
    if not push_send.is_configured():
        return Response(status_code=503)
    summary = push_send.send_to_email(
        email, "StocksDeepDive test notification",
        "If you can see this, push notifications are working on this device.",
        url="/",
    )
    return Response(status_code=200, content=str(summary), media_type="text/plain")


# -----------------------------------
# BLOG ROUTES  (registered before the catch-all proxy)
# -----------------------------------

def _coverage():
    """Ticker -> {industry, sections} for the Rational Compounder cards on
    the homepage, read from the same compounder_data.json the app uses.
    Read per request rather than cached at import so an admin rebuild of
    the file shows up without a restart; the file is small and the
    homepage is not hot enough for that to matter.

    Mega-batch Part 9: now reads via build_compounder_data._cp_data_dir()
    (the attached Railway Volume when one exists) instead of this file's
    own script directory. Before Part 9 removed the repo-tracked seed
    copy, reading the script directory "worked" only because that seed
    file sat there forever, permanently stale, regardless of any admin
    rebuild (rebuilds write to the volume, never back into the repo
    checkout) - so this function would have silently gone blank after
    the very first live rebuild on a volume-backed deploy. Matches every
    other reader of this file in the codebase (app.py's own
    _load_compounder_data(), blog_render._covered_tickers(),
    blog_store._covered_ticker_symbols())."""
    import build_compounder_data
    path = os.path.join(build_compounder_data._cp_data_dir(), "compounder_data.json")
    try:
        import json
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        out = {}
        sections = data.get("sections", {}) or {}
        for tkr, meta in (data.get("tickers") or {}).items():
            n = sum(1 for s in sections.values()
                    if any((m.get("values") or {}).get(tkr) is not None
                           for m in s.get("metrics", [])))
            out[tkr] = {"industry": (meta or {}).get("industry") or "",
                        "sections": max(n, 1)}
        return out
    except Exception:
        return {}


@app.get("/", include_in_schema=False)
async def home(request: Request):
    """The indexable homepage - but ONLY for a bare "/".

    A query string containing one of _STREAMLIT_ONLY_PARAMS means this is
    not a plain visit: ?src= is an article attribution the app records,
    ?admin= is the full-view unlock, and ?code=/?state= is Google's OAuth
    callback landing back on the site. All of those have to reach
    Streamlit exactly as they did before. ?app=1 is the explicit "give me
    the live app" link on the static page, and works by the same rule.
    (Audit fix 4.3: this used to gate on ANY query string at all, which
    also sent harmless marketing/UTM links to the slow JS shell - see
    _needs_streamlit()'s comment above.)"""
    if _needs_streamlit(request) or not _renders_html("/"):
        return await _proxy(request)
    base_url = _base_url(request)
    html_out = await run_in_threadpool(_render_home_sync, base_url)
    return _html(html_out)


def _render_home_sync(base_url):
    """The blocking part of home() - _count_view() (SQLite write),
    blog_store.list_posts() (SQLite read) and _coverage() (file read +
    JSON parse) - moved here so home() can run it through run_in_
    threadpool(). Safe off the event loop: blog_store opens a fresh
    sqlite3 connection per call (never a shared one), and _coverage()
    only reads a file, never writes one."""
    _count_view("home")
    return blog_render.render_home(
        base_url,
        posts=blog_store.list_posts(limit=3),
        coverage=_coverage(),
    )


@app.get("/robots.txt", include_in_schema=False)
async def robots(request: Request):
    return PlainTextResponse(
        blog_render.render_robots(_base_url(request)),
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.get("/llms.txt", include_in_schema=False)
async def llms_txt(request: Request):
    """AI-readiness roadmap Phase 4 (citation helpers) - see
    blog_render.render_llms_txt()'s own docstring."""
    return PlainTextResponse(
        blog_render.render_llms_txt(_base_url(request)),
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.get("/llms-full.txt", include_in_schema=False)
async def llms_full_txt(request: Request):
    """Fix 3, AI fixes round 1 (2026-08-31): the llms-full.txt companion
    to /llms.txt above - see blog_render.render_llms_full_txt()'s own
    docstring for what it inlines (methodology + the current snapshot
    index) and why. Always served as real text/plain, no INDEXABLE_PAGES
    gate and no noindex header - same "no gate at all" treatment as
    /llms.txt itself and /s/*, not the opt-in _renders_html() gate the
    three legacy content pages use."""
    text = await run_in_threadpool(_render_llms_full_txt_sync, _base_url(request))
    return PlainTextResponse(text, headers={"Cache-Control": "public, max-age=3600"})


def _render_llms_full_txt_sync(base_url):
    """snapshot_store.all_snapshots() (SQLite, full-table read) is the
    blocking part - moved off the loop via run_in_threadpool. Safe: a
    fresh connection per call, read-only."""
    import scheduler_engine
    return blog_render.render_llms_full_txt(
        base_url,
        site_content.methodology_md(_FACTUAL),
        snapshot_store.all_snapshots(),
        universe_cadence=scheduler_engine._cfg()["universe_cadence"],
    )


def _snapshot_sitemap_urls(base_url):
    """<url> entries for every /s/<ticker> snapshot page, spliced into the
    existing sitemap XML below rather than changing blog_render.py's
    render_sitemap() signature - keeps that function (and every other
    caller of it) exactly as it was. AI-readiness roadmap Phase 1.

    Español completion, Part 3: each EN row now has an /es/s/... twin
    right after it, same "plain additional <url> entries, no sitemap-
    level hreflang" choice render_sitemap() already made for the four
    site_content.py pages - see that function's own comment."""
    from xml.sax.saxutils import escape as xml_escape
    rows = snapshot_store.all_snapshots()
    urls = [
        f"  <url><loc>{xml_escape(base_url)}/s/</loc>"
        f"<changefreq>daily</changefreq><priority>0.6</priority></url>",
        f"  <url><loc>{xml_escape(base_url)}/es/s/</loc>"
        f"<changefreq>daily</changefreq><priority>0.6</priority></url>",
    ]
    for r in rows:
        lastmod = (r.get("generated_at") or "")[:10]
        ticker = xml_escape(r["ticker"])
        lastmod_tag = f"<lastmod>{lastmod}</lastmod>" if lastmod else ""
        urls.append(
            f"  <url><loc>{xml_escape(base_url)}/s/{ticker}</loc>"
            + lastmod_tag
            + "<changefreq>daily</changefreq><priority>0.5</priority></url>"
        )
        urls.append(
            f"  <url><loc>{xml_escape(base_url)}/es/s/{ticker}</loc>"
            + lastmod_tag
            + "<changefreq>daily</changefreq><priority>0.5</priority></url>"
        )
    return urls


@app.get("/sitemap.xml", include_in_schema=False)
# Plain def, not async def - runs in Starlette's own worker thread
# pool automatically (no event-loop change needed); see the
# run_in_threadpool import's own comment at the top of this file.
def sitemap(request: Request):
    """Fix 7, AI fixes round 2 (2026-08-31): investigated the reported
    "/s/OCL.AX exists but sitemap.xml doesn't list it" symptom directly -
    _snapshot_sitemap_urls() below has never filtered by universe (a
    "live" row from Fix 2a's hook is included exactly like a nightly
    one) and always reads snapshot_store.all_snapshots() fresh on every
    request, no server-side caching. Confirmed live: the one snapshot
    currently in the store (CPRT) appears correctly in both /s/ and
    this route right now. The one real gap found: this route's own
    Cache-Control was max-age=900 (15 min) - a visitor's Deep Dive view
    can create a brand-new "live" snapshot (Fix 2a) that then doesn't
    show up here for up to 15 minutes if a browser/proxy is honouring
    that header, which plausibly explains what was observed. Cut to 60s
    - short enough that a freshly-created snapshot is reflected almost
    immediately, still long enough to absorb repeated crawler hits."""
    base = _base_url(request)
    xml = blog_render.render_sitemap(blog_store.list_posts(), base,
                                     renders_html=_renders_html)
    extra = "\n".join(_snapshot_sitemap_urls(base))
    # AI-readiness roadmap Phase 4: /track-record has no Streamlit
    # equivalent (always served as real HTML, same as /s/*) so it goes in
    # here rather than through blog_render.APP_PATHS's renders_html() gate,
    # exactly like the snapshot URLs just above.
    from xml.sax.saxutils import escape as _xml_escape
    extra += (f'\n  <url><loc>{_xml_escape(base)}/track-record</loc>'
              f'<changefreq>daily</changefreq><priority>0.4</priority></url>')
    # Services batch 2, Part 4: /calendar - same "no Streamlit
    # equivalent gate, always real HTML" treatment as /track-record just
    # above.
    extra += (f'\n  <url><loc>{_xml_escape(base)}/calendar</loc>'
              f'<changefreq>daily</changefreq><priority>0.4</priority></url>')
    # Español completion, Part 3: /es/ twins for the two pages just above,
    # same "plain additional <url> entry, no sitemap-level hreflang"
    # choice as render_sitemap()'s own four content-page twins.
    extra += (f'\n  <url><loc>{_xml_escape(base)}/es/track-record</loc>'
              f'<changefreq>daily</changefreq><priority>0.4</priority></url>')
    extra += (f'\n  <url><loc>{_xml_escape(base)}/es/calendar</loc>'
              f'<changefreq>daily</changefreq><priority>0.4</priority></url>')
    # /api and /ai (both EN) were never in APP_PATHS/the sitemap at all -
    # a pre-existing gap, not introduced here. Fixed while touching this
    # code so the new /es/api and /es/ai twins don't appear in the
    # sitemap with no EN counterpart, which would read as backwards.
    extra += (f'\n  <url><loc>{_xml_escape(base)}/api</loc>'
              f'<changefreq>monthly</changefreq><priority>0.3</priority></url>')
    extra += (f'\n  <url><loc>{_xml_escape(base)}/es/api</loc>'
              f'<changefreq>monthly</changefreq><priority>0.3</priority></url>')
    extra += (f'\n  <url><loc>{_xml_escape(base)}/ai</loc>'
              f'<changefreq>monthly</changefreq><priority>0.3</priority></url>')
    extra += (f'\n  <url><loc>{_xml_escape(base)}/es/ai</loc>'
              f'<changefreq>monthly</changefreq><priority>0.3</priority></url>')
    # SEO Commit B (18 Sep 2026): the Money Tools index + one row per
    # tool, EN + /es/ twins - same "plain additional <url> entry, no
    # sitemap-level hreflang" choice as every other pair appended here.
    extra += (f'\n  <url><loc>{_xml_escape(base)}/tools</loc>'
              f'<changefreq>weekly</changefreq><priority>0.6</priority></url>')
    extra += (f'\n  <url><loc>{_xml_escape(base)}/es/tools</loc>'
              f'<changefreq>weekly</changefreq><priority>0.6</priority></url>')
    for _slug in money_tools_render.MONEY_TOOL_SLUGS:
        extra += (f'\n  <url><loc>{_xml_escape(base)}/tools/{_slug}</loc>'
                  f'<changefreq>weekly</changefreq><priority>0.6</priority></url>')
        extra += (f'\n  <url><loc>{_xml_escape(base)}/es/tools/{_slug}</loc>'
                  f'<changefreq>weekly</changefreq><priority>0.6</priority></url>')
    # SEO Commit C (18 Sep 2026): one /s/universe/<slug> row per universe
    # that actually has a scan file on disk right now (self-discovered,
    # same "never a hardcoded list" choice as universe_snapshot_render.py
    # itself) - EN + /es/ twins, same plain-entry convention as above.
    #
    # Task 3 fix (19 Sep 2026): universe_snapshot_render._universe_slugs()
    # lists EVERY *.json scan file on disk, including "imported" - the
    # virtual, opportunistic-overflow universe screen_import_store.py/
    # nightly_scan.IMPORTED_UNIVERSE assembles from user watchlist
    # imports, which is intentionally non-public. It was landing in the
    # sitemap even though api_v1.get_scan()'s own gate already rejects it
    # (_resolve_universe("imported") is None - "imported" isn't in
    # scanner_engine.AUSTRALIA_UNIVERSES/USA_UNIVERSES, the exact list
    # _KNOWN_UNIVERSES is built from), sending crawlers to a dead URL.
    # Reusing api_v1._resolve_universe() here - rather than hardcoding
    # "imported" as a one-off skip - ties the sitemap to the SAME public/
    # non-public condition the API route already enforces, so a future
    # non-public universe (another virtual/opportunistic one, or a
    # universe deliberately kept internal) is auto-excluded the moment
    # it's excluded from _KNOWN_UNIVERSES, with nothing to remember to
    # update here. server.py already imports api_v1 (to mount its
    # sub-app), so no new import. Verified empirically (not just by
    # inspection) that _resolve_universe() round-trips correctly for
    # every one of scanner_engine's 30 real universes despite the two
    # modules using different slug separators (scan_store's filenames
    # use "_", api_v1's own _slug() uses "-" - _resolve_universe()'s own
    # _slug() call normalizes either before the lookup) - see this
    # commit's own verification note for the exact check.
    for _slug in universe_snapshot_render._universe_slugs():
        _slug_universe = api_v1._resolve_universe(_slug)
        if not _slug_universe:
            continue
        # TASK 60 (15 Nov 2026): once the wall is live, /s/universe/
        # <slug> itself redirects a signed-out visitor away from every
        # universe but the public S&P 500 one (see universe_snapshot_
        # page()'s own gate) - excluded from the sitemap the same way,
        # same condition, so crawlers are never sent to a URL that no
        # longer serves the real table for them.
        if signin_wall.wall_live() and not signin_wall.scanner_universe_is_public(_slug_universe):
            continue
        extra += (f'\n  <url><loc>{_xml_escape(base)}/s/universe/{_slug}</loc>'
                  f'<changefreq>daily</changefreq><priority>0.5</priority></url>')
        extra += (f'\n  <url><loc>{_xml_escape(base)}/es/s/universe/{_slug}</loc>'
                  f'<changefreq>daily</changefreq><priority>0.5</priority></url>')
    # SEO Commit D (18 Sep 2026): one /s/research/<slug> row per hand-
    # covered research company with real public content right now (self-
    # discovered - see research_snapshot_render._research_tickers()) -
    # EN + /es/ twins, same plain-entry convention as above. A missing/
    # not-yet-built compounder_data.json (this dev environment; a fresh
    # Railway volume before its first admin rebuild) yields an empty
    # slug list, not an error.
    # TASK 60b (15 Nov 2026): /s/research/<slug> is gated like the
    # Research page once the wall is live (research_snapshot_page()'s
    # own gate in server.py) - dropped from the sitemap under the same
    # condition, same pattern as Top 200/Currency Risk above.
    _research_data = research_snapshot_render._load_research_data()
    if _research_data and not signin_wall.wall_live():
        for _slug in research_snapshot_render.slug_map(_research_data):
            extra += (f'\n  <url><loc>{_xml_escape(base)}/s/research/{_slug}</loc>'
                      f'<changefreq>weekly</changefreq><priority>0.5</priority></url>')
            extra += (f'\n  <url><loc>{_xml_escape(base)}/es/s/research/{_slug}</loc>'
                      f'<changefreq>weekly</changefreq><priority>0.5</priority></url>')
    # Top 100 Commit 4 (25 Sep 2026, owner-reported): /top-100 is a
    # Streamlit-proxied page (st.Page url_path="top-100" in app.py, not
    # one of server.py's own server-rendered HTML routes like
    # /track-record above), so it follows the SAME _renders_html()/
    # INDEXABLE_PAGES opt-in convention every other Streamlit-shell page
    # in the sitemap already goes through (blog_render.APP_PATHS' own
    # /scanner entry, for one) - AND is further gated on top100_render.
    # TOP100_PUBLIC specifically, since indexing this page while that
    # flag is false would send crawlers to a URL that errors for every
    # non-owner visitor (page_top100()'s own gate in app.py). Both
    # conditions must hold, same "combined gate, standalone conditional
    # block" shape as the universe-slug loop above (api_v1._resolve_
    # universe() there).
    #
    # TASK 60 (15 Nov 2026): a THIRD condition, not signin_wall.
    # wall_live() - once the wall is live, Top 200 is sign-in-required
    # (app.py's page_top100() own new gate, on top of the pre-existing
    # TOP100_PUBLIC check) so indexing it would send crawlers to the
    # same sign-in prompt every other gated page now shows.
    if (top100_render.TOP100_PUBLIC and not signin_wall.wall_live()
            and _renders_html("/top-100")):
        extra += (f'\n  <url><loc>{_xml_escape(base)}/top-100</loc>'
                  f'<changefreq>daily</changefreq><priority>0.6</priority></url>')
    # Commodities (TASK 105, 18 Dec 2026): same Streamlit-proxied/
    # _renders_html() convention, gated the same way as /top-100 just
    # above (COMMODITIES_PUBLIC + the sign-in wall + a real render) -
    # "same pattern as Top 200" for the sitemap.
    if (commodities_render.COMMODITIES_PUBLIC and not signin_wall.wall_live()
            and _renders_html("/commodities")):
        extra += (f'\n  <url><loc>{_xml_escape(base)}/commodities</loc>'
                  f'<changefreq>daily</changefreq><priority>0.6</priority></url>')
    # Industries (TASK 107, 19 Dec 2026): same Streamlit-proxied/
    # _renders_html() convention, gated the same way as /commodities
    # just above (INDUSTRIES_PUBLIC + the sign-in wall + a real render).
    if (industries_render.INDUSTRIES_PUBLIC and not signin_wall.wall_live()
            and _renders_html("/industries")):
        extra += (f'\n  <url><loc>{_xml_escape(base)}/industries</loc>'
                  f'<changefreq>daily</changefreq><priority>0.6</priority></url>')
    # Temporary setback (TASK 108B, Director-directed): same Streamlit-
    # proxied/_renders_html() convention, gated the same way as
    # /industries just above (TEMP_SETBACK_PUBLIC + the sign-in wall +
    # a real render).
    if (temp_setback_render.TEMP_SETBACK_PUBLIC and not signin_wall.wall_live()
            and _renders_html("/temporary-setback")):
        extra += (f'\n  <url><loc>{_xml_escape(base)}/temporary-setback</loc>'
                  f'<changefreq>daily</changefreq><priority>0.6</priority></url>')
    # Currency Risk (25 Sep 2026, owner-approved mock): same Streamlit-
    # proxied/_renders_html() convention as /top-100 above. TASK 60 (15
    # Nov 2026): this page used to carry no sign-in gate at all - now
    # gated the same way as Top 200 once the wall is live (app.py's
    # page_currency_risk() own new gate), so it drops out of the
    # sitemap under the same condition.
    if not signin_wall.wall_live() and _renders_html("/currency-risk"):
        extra += (f'\n  <url><loc>{_xml_escape(base)}/currency-risk</loc>'
                  f'<changefreq>weekly</changefreq><priority>0.5</priority></url>')
    xml = xml.replace("</urlset>", extra + "\n</urlset>\n")
    return Response(xml, media_type="application/xml",
                    headers={"Cache-Control": "public, max-age=60"})


@app.get("/feed.xml", include_in_schema=False)
async def feed_alias():
    return RedirectResponse("/blog/feed.xml", status_code=301)


@app.get("/blog/feed.xml", include_in_schema=False)
# Plain def, not async def - runs in Starlette's own worker thread
# pool automatically (no event-loop change needed); see the
# run_in_threadpool import's own comment at the top of this file.
def feed(request: Request):
    xml = blog_render.render_feed(blog_store.list_posts(), _base_url(request))
    return Response(xml, media_type="application/rss+xml",
                    headers={"Cache-Control": "public, max-age=900"})


@app.get("/blog", include_in_schema=False)
@app.get("/es/blog", include_in_schema=False)
# Plain def, not async def - runs in Starlette's own worker thread
# pool automatically (no event-loop change needed); see the
# run_in_threadpool import's own comment at the top of this file.
def blog_index(request: Request):
    # Español instruction, Part 3: /es/blog is the SAME set of posts as
    # /blog, just reordered (ES first) and with EN posts labelled "en
    # inglés" - never a filtered subset, per the instruction's explicit
    # "never hidden" rule. See blog_render.render_index()'s own docstring.
    lang = "es" if request.url.path == "/es/blog" else "en"
    tag = (request.query_params.get("tag") or "").strip().lower() or None
    _count_view("blog", lang=lang)
    posts = blog_store.list_posts(tag=tag)
    html_out = blog_render.render_index(
        posts, _base_url(request), tag=tag,
        page_title=((f"Publicaciones etiquetadas “{tag}” | StocksDeepDive" if lang == "es"
                     else f"Posts tagged “{tag}” | StocksDeepDive")
                    if tag else None),
        # Tag pages are thin, near-duplicate listings of the main index -
        # crawled for their links, kept out of the index itself.
        noindex=bool(tag),
        lang=lang,
    )
    return _html(html_out)


@app.get("/blog/", include_in_schema=False)
async def blog_index_slash():
    return RedirectResponse("/blog", status_code=301)


@app.get("/es/blog/", include_in_schema=False)
async def blog_index_es_slash():
    return RedirectResponse("/es/blog", status_code=301)


@app.get("/blog/media/{name}", include_in_schema=False)
async def blog_media(name: str):
    path = blog_store.media_path(name)
    if not path:
        return Response("Not found", status_code=404)
    return FileResponse(
        path, headers={"Cache-Control": "public, max-age=31536000, immutable"})


@app.get("/blog/{slug}", include_in_schema=False)
# Plain def, not async def - runs in Starlette's own worker thread
# pool automatically (no event-loop change needed); see the
# run_in_threadpool import's own comment at the top of this file.
def blog_post(slug: str, request: Request):
    slug = slug.strip().lower().rstrip("/")
    base = _base_url(request)

    post = blog_store.get_post(slug)
    if not post:
        # A renamed post keeps its old address working, permanently, so an
        # indexed URL or a shared link never dies.
        target = blog_store.resolve_redirect(slug)
        if target:
            return RedirectResponse(f"/blog/{target}", status_code=301)
        draft = blog_store.get_post(slug, include_drafts=True)
        if draft and _admin_preview_ok(request):
            return _html(blog_render.render_post(draft, base),
                         cache="no-store")
        return _html(blog_render.render_not_found(base), status=404,
                     cache="no-store")

    _count_view(f"blog:{slug}")
    published = blog_store.list_posts()
    idx = next((i for i, p in enumerate(published) if p["slug"] == slug), None)
    newer = published[idx - 1] if idx not in (None, 0) else None
    older = (published[idx + 1] if idx is not None
             and idx + 1 < len(published) else None)
    comments = blog_comments_store.approved_for(slug)
    comment_status = request.query_params.get("comment")
    comment_msg = request.query_params.get("msg")
    newsletter_status = request.query_params.get("newsletter")
    newsletter_msg = request.query_params.get("nmsg")
    signed_in_email = _signed_in_email(request)
    html_out = blog_render.render_post(
        post, base, prev_post=older, next_post=newer, comments=comments,
        comment_status=comment_status, comment_msg=comment_msg,
        signed_in_email=signed_in_email,
        src=request.query_params.get("src"),
        newsletter_status=newsletter_status, newsletter_msg=newsletter_msg,
    )
    # A page carrying a one-time "thanks"/error banner from a just-submitted
    # comment (or, Part 36, a just-submitted newsletter signup) must never
    # be cached and handed to the next visitor. Also never cached for a
    # signed-in visitor - the Part 3 subscribe box's "You're on the list"/
    # hidden state and Part 36's own signed-in confirmed/pending state are
    # both visitor-specific, same reasoning as the comment banner just above.
    cache = ("no-store" if (comment_status or newsletter_status or signed_in_email)
             else "public, max-age=300")
    return _html(html_out, cache=cache)


@app.post("/blog/subscribe/send-code", include_in_schema=False)
async def blog_subscribe_send_code(request: Request):
    """Step 1 of the Part 3 end-of-post subscribe box's own email-code
    flow (blog_render._blog_subscribe_html) - same _same_origin CSRF gate
    as the comment form and the /_auth/* cookie endpoints just above."""
    if not _same_origin(request):
        return Response(status_code=403)
    try:
        body = await request.json()
    except Exception:
        body = {}
    email = str(body.get("email") or "").strip()
    # Español completion, Part 1b: `lang` (the blog post's own language -
    # see blog_render._blog_subscribe_html's docstring) picks the
    # returned message's template; defaults to "en" for any older client
    # script that doesn't send it.
    lang = str(body.get("lang") or "en").strip().lower()
    # email_auth.send_code() does a synchronous requests.post() to
    # Mailgun (timeout=15) plus SQLite rate-limit bookkeeping - moved
    # off the loop via run_in_threadpool.
    ok, msg = await run_in_threadpool(
        email_auth.send_code, email, client_ip=_client_ip(request), lang=lang)
    return {"ok": ok, "message": msg}


@app.post("/blog/subscribe/verify-code", include_in_schema=False)
async def blog_subscribe_verify_code(request: Request):
    """Step 2: on a correct code, creates the account (email_auth.verify_
    code already records the sign-up) and follows follow_store.ALL_TICKERS
    - the general research-updates list, same sentinel announce_engine
    already treats that way - not one specific ticker. Hands the new
    session token back to the page's own JS, which then posts it to the
    existing /_auth/set-cookie endpoint to complete sign-in in the
    browser."""
    if not _same_origin(request):
        return Response(status_code=403)
    try:
        body = await request.json()
    except Exception:
        body = {}
    email = str(body.get("email") or "").strip().lower()
    code = str(body.get("code") or "").strip()
    src = body.get("src") or None
    lang = str(body.get("lang") or "en").strip().lower()
    tok, msg = await run_in_threadpool(email_auth.verify_code, email, code, src=src, lang=lang)
    if not tok:
        return {"ok": False, "message": msg}
    await run_in_threadpool(_follow_all_tickers_sync, email)
    return {"ok": True, "message": msg, "token": tok}


def _follow_all_tickers_sync(email):
    try:
        follow_store.follow(email, follow_store.ALL_TICKERS)
    except Exception:
        pass


@app.post("/blog/{slug}/comments", include_in_schema=False)
async def blog_comment_submit(slug: str, request: Request):
    """Moderated comment submission (P2.2): a plain HTML form POST, no JS
    required. Same CSRF guard as the auth-cookie endpoints - a normal
    browser form submit from the post page itself sends a Referer header
    naming this host, which is exactly what _same_origin() checks for."""
    if not _same_origin(request):
        return Response(status_code=403)
    slug = slug.strip().lower().rstrip("/")
    post = await run_in_threadpool(blog_store.get_post, slug)
    if not post:
        return Response(status_code=404)
    try:
        form = await request.form()
    except Exception:
        form = {}
    name = str(form.get("name") or "").strip()
    body = str(form.get("body") or "").strip()
    honeypot = str(form.get("website") or "").strip()
    ip_hash = blog_comments_store.hash_ip(_client_ip(request))
    result = await run_in_threadpool(
        blog_comments_store.add_comment, slug, name, body, ip_hash, honeypot=honeypot)
    if result["ok"]:
        target = f"/blog/{slug}?comment=thanks#comments"
    else:
        from urllib.parse import quote
        msg = quote(result.get("reason") or "Something went wrong.")
        target = f"/blog/{slug}?comment=error&msg={msg}#comments"
    return RedirectResponse(target, status_code=303)


@app.post("/newsletter/subscribe", include_in_schema=False)
async def newsletter_subscribe(request: Request):
    """Mega-batch Part 36: plain HTML form POST from blog_render._
    newsletter_capture_html (and the equivalent Streamlit-side box on the
    research/home pages calls newsletter_store.subscribe() directly - it
    has a live Streamlit runtime and needs no HTTP round trip). Same
    _same_origin CSRF gate as blog_comment_submit just above - a normal
    browser form submit from a page this site served sends a Referer
    naming this host."""
    if not _same_origin(request):
        return Response(status_code=403)
    try:
        form = await request.form()
    except Exception:
        form = {}
    email = str(form.get("email") or "").strip()
    lang = str(form.get("lang") or "en").strip().lower()
    src = str(form.get("src") or "").strip() or None
    honeypot = str(form.get("website") or "").strip()
    return_to = str(form.get("return_to") or "/blog").strip()
    if not return_to.startswith("/"):
        return_to = "/blog"

    from urllib.parse import quote
    if honeypot:
        # Bot-filled hidden field - pretend success, never touch Mailgun
        # or the DB for it. Same "silently dropped" contract as the
        # sign-in popover's own honeypot (paywall_engine._render_signin_
        # control, see email_auth.py's module docstring).
        sep = "&" if "?" in return_to else "?"
        return RedirectResponse(f"{return_to}{sep}newsletter=sent", status_code=303)

    # newsletter_store.subscribe() does a synchronous requests.post() to
    # Mailgun (confirm email) plus SQLite - moved off the loop via
    # run_in_threadpool.
    ok, msg = await run_in_threadpool(
        newsletter_store.subscribe, email, lang=lang, src=src,
        client_ip=_client_ip(request))
    sep = "&" if "?" in return_to else "?"
    flag = "sent" if ok else "error"
    target = f"{return_to}{sep}newsletter={flag}&nmsg={quote(msg)}"
    return RedirectResponse(target, status_code=303)


@app.get("/newsletter/confirm", include_in_schema=False)
# Plain def, not async def - runs in Starlette's own worker thread
# pool automatically (no event-loop change needed); see the
# run_in_threadpool import's own comment at the top of this file.
def newsletter_confirm(request: Request):
    """Mega-batch Part 36: the emailed confirm link. GET (a clicked email
    link is inherently GET) - confirm() itself is idempotent, so a mail
    client's link-prefetch hitting this harmlessly re-confirms an already-
    confirmed row rather than doing anything destructive."""
    token = (request.query_params.get("token") or "").strip()
    ok, msg, lang = newsletter_store.confirm(token)
    html_out = blog_render.render_newsletter_confirm(_base_url(request), ok, msg, lang=lang)
    return _html(html_out, cache="no-store")


@app.get("/newsletter/unsubscribe", include_in_schema=False)
# Plain def, not async def - runs in Starlette's own worker thread
# pool automatically (no event-loop change needed); see the
# run_in_threadpool import's own comment at the top of this file.
def newsletter_unsubscribe(request: Request):
    """Mega-batch Part 36: one-click, immediate, no sign-in (Verify 3) -
    the DELETE happens on this GET itself, per the instruction's own
    "instantly" requirement, rather than requiring a second confirm
    click that would contradict "one-click". A mail client's link-
    prefetch unsubscribing someone early is a known, accepted trade-off
    of that choice - flagged in the deployment report."""
    token = (request.query_params.get("token") or "").strip()
    ok, msg, lang = newsletter_store.unsubscribe(token)
    html_out = blog_render.render_newsletter_unsubscribe(_base_url(request), ok, msg, lang=lang)
    return _html(html_out, cache="no-store")


# -----------------------------------
# CONTENT PAGES - served as HTML instead of proxied to Streamlit
#
# These three are pure prose with no interactivity, so serving them here
# costs the visitor nothing (they load instantly instead of booting a
# Streamlit session) and gains the site three genuinely indexable pages.
# The words come from site_content.py - the same source app.py renders -
# so the crawled page and the in-app page can never disagree.
# -----------------------------------

_FACTUAL = (os.environ.get("FACTUAL_MODE", "true").strip().lower()
            not in ("false", "0", "no", "off"))

# Español instruction, Part 2: title/description gain an "es" sibling
# next to the existing bare English string (kept unnamed/un-nested so
# EN behaviour - every existing reader of spec["title"]/spec["description"]
# doesn't exist outside this module - stays a non-issue; both keys are
# only ever read through _content_title()/_content_description() below).
_CONTENT_PAGES = {
    "/methodology": {
        "title": "How the scores work",
        "title_es": "Cómo funcionan los puntajes",
        "description": ("How StocksDeepDive computes intrinsic value, quality, "
                        "crowd psychology and discovery for any ASX or US "
                        "stock - every input, weight and assumption stated."),
        "description_es": ("Cómo calcula StocksDeepDive el valor intrínseco, la "
                        "calidad, la psicología de la multitud y el descubrimiento "
                        "para cualquier acción de la ASX o de EE. UU. - cada dato, "
                        "peso y supuesto declarado."),
        "page": "methodology",
    },
    "/about": {
        "title": "About",
        "title_es": "Acerca de",
        "description": ("StocksDeepDive is built and run by Andres Moreno, a "
                        "private investor in Australia - what the site is, and "
                        "the two principles it was built on."),
        "description_es": ("StocksDeepDive está creado y administrado por Andrés "
                        "Moreno, un inversor particular en Australia - qué es el "
                        "sitio y los dos principios sobre los que se construyó."),
        "page": "about",
    },
    "/privacy": {
        "title": "Privacy policy",
        "title_es": "Política de privacidad",
        "description": ("What StocksDeepDive collects, what it never does, and "
                        "how to have your data deleted. No ad trackers, no "
                        "third-party analytics, nothing sold."),
        "description_es": ("Qué recopila StocksDeepDive, qué nunca hace, y cómo "
                        "solicitar la eliminación de tus datos. Sin rastreadores "
                        "publicitarios, sin análisis de terceros, nada se vende."),
        "page": "privacy",
    },
    # AI-readiness roadmap Phase 10: "public 'How this site uses AI' page
    # (computed vs AI-written, always labelled)". Same opt-in-via-
    # INDEXABLE_PAGES pattern as the three pages above - add
    # /how-we-use-ai to that env var to serve it as indexable HTML here.
    "/how-we-use-ai": {
        "title": "How this site uses AI",
        "title_es": "Cómo este sitio usa la IA",
        "description": ("Which StocksDeepDive features use Claude (Anthropic's "
                        "AI model), which numbers are computed instead, and how "
                        "AI-written text is always labelled and gated."),
        "description_es": ("Qué funciones de StocksDeepDive usan Claude (el "
                        "modelo de IA de Anthropic), qué números son calculados "
                        "en cambio, y cómo el texto escrito por IA siempre está "
                        "etiquetado y controlado."),
        "page": "how_ai_is_used",
    },
}

# Español instruction, Part 2: one /es/ twin per canonical EN path above,
# same "page" view-count key (an ES and EN reader of the same page count
# toward the same total - there's one methodology page, in two
# languages, not two different pages) - see _content_page_spec() below.
_ES_CONTENT_PATHS = {f"/es{p}": p for p in _CONTENT_PAGES}


def _content_page_spec(path):
    """Resolves a requested path to (spec, canonical_en_path, lang).
    Returns (None, None, None) for anything not a known content page."""
    if path in _CONTENT_PAGES:
        return _CONTENT_PAGES[path], path, "en"
    if path in _ES_CONTENT_PATHS:
        en_path = _ES_CONTENT_PATHS[path]
        return _CONTENT_PAGES[en_path], en_path, "es"
    return None, None, None


def _content_title(spec, lang):
    return spec.get("title_es") if lang == "es" and spec.get("title_es") else spec["title"]


def _content_description(spec, lang):
    return (spec.get("description_es") if lang == "es" and spec.get("description_es")
            else spec["description"])


def _content_markdown(en_path, lang):
    if en_path == "/methodology":
        return site_content.methodology_md(_FACTUAL, lang=lang)
    if en_path == "/about":
        return site_content.about_md(_FACTUAL, lang=lang)
    if en_path == "/how-we-use-ai":
        return site_content.how_ai_is_used_md(lang=lang)
    return site_content.privacy_md(lang=lang)


@app.get("/methodology", include_in_schema=False)
@app.get("/about", include_in_schema=False)
@app.get("/privacy", include_in_schema=False)
@app.get("/how-we-use-ai", include_in_schema=False)
@app.get("/es/methodology", include_in_schema=False)
@app.get("/es/about", include_in_schema=False)
@app.get("/es/privacy", include_in_schema=False)
@app.get("/es/how-we-use-ai", include_in_schema=False)
async def content_page(request: Request):
    path = request.url.path.rstrip("/") or "/"
    spec, en_path, lang = _content_page_spec(path)
    # The ES gate deliberately reuses the EN path's own _renders_html()
    # check (INDEXABLE_PAGES is configured per canonical page, not per
    # language) - an operator who's opted /methodology in gets /es/
    # methodology indexable too, with no separate env var to remember.
    if not spec or not _renders_html(en_path):
        return await _proxy(request)
    base_url = _base_url(request)
    html_out = await run_in_threadpool(
        _render_content_page_sync, spec, en_path, lang, path, base_url)
    return _html(html_out)


def _render_content_page_sync(spec, en_path, lang, path, base_url):
    """_count_view() (SQLite write) and blog_render.render_content_page()
    (string build) - moved off the loop via run_in_threadpool."""
    _count_view(spec["page"], lang=lang)
    note = (site_content.METHODOLOGY_FACTUAL_NOTE
            if en_path == "/methodology" and _FACTUAL and lang == "en" else None)
    # hreflang: both directions of the EN<->ES pair, plus x-default=EN
    # per the instruction's architecture rule - a crawler (or a browser
    # respecting Accept-Language) can jump straight to the right one.
    hreflang_alternates = [
        ("en", f"{base_url}{en_path}"),
        ("es", f"{base_url}/es{en_path}"),
        ("x-default", f"{base_url}{en_path}"),
    ]
    return blog_render.render_content_page(
        title=_content_title(spec, lang),
        markdown_text=_content_markdown(en_path, lang),
        description=_content_description(spec, lang),
        path=path,
        base_url=base_url,
        intro_note=note,
        lang=lang,
        hreflang_alternates=hreflang_alternates,
    )


@app.get("/deep-dive", include_in_schema=False)
@app.get("/comparison", include_in_schema=False)
@app.get("/scanner", include_in_schema=False)
@app.get("/research", include_in_schema=False)
async def tool_landing(request: Request):
    """Same rule as the homepage: a BARE tool URL is the tool's front door
    and is served as an indexable page describing it; the instant the URL
    carries one of _STREAMLIT_ONLY_PARAMS (?ticker=, ?tickers=, ?app=1,
    ?src=, ?admin=, ?code=, ?state=, ?universe=) the request is a real use
    of the tool and goes straight to Streamlit. (Audit fix 4.3: previously gated on
    ANY query string at all, including harmless UTM/marketing params -
    see _needs_streamlit()'s comment above.)

    In-app navigation is unaffected - Streamlit switches pages inside the
    browser without a round trip, so these routes only ever see a fresh
    page load."""
    path = request.url.path.rstrip("/") or "/"
    if (_needs_streamlit(request) or path not in blog_render.TOOL_PAGES
            or not _renders_html(path)):
        return await _proxy(request)
    html_out = await run_in_threadpool(_render_tool_landing_sync, path, _base_url(request))
    return _html(html_out)


def _render_tool_landing_sync(path, base_url):
    """_count_view() (SQLite write), _coverage() (file read + JSON parse,
    /research only) and blog_render.render_tool_landing() (string build)
    - moved off the loop via run_in_threadpool."""
    _count_view(path.lstrip("/"))
    return blog_render.render_tool_landing(
        path, base_url,
        coverage=_coverage() if path == "/research" else None,
    )


# -----------------------------------
# SEO Commit B (18 Sep 2026, mocks/tool_landing_seo_mock.html): the Money
# Tools SEO landing pages - /tools (index) and /tools/<slug>, EN + /es/.
# Same "bare URL is the indexable front door, a query param that means a
# real use of the app forces straight through to Streamlit" rule as
# home()/tool_landing() above - see money_tools_render.py's own module
# docstring for why these live in their own sibling module rather than
# blog_render.py's TOOL_PAGES/render_tool_landing() (different, unrelated
# pages - /deep-dive, /comparison, /scanner, /research - despite the
# similar name).
# -----------------------------------

@app.get("/tools", include_in_schema=False)
@app.get("/es/tools", include_in_schema=False)
async def money_tools_index(request: Request):
    path = request.url.path.rstrip("/") or "/"
    lang = "es" if path == "/es/tools" else "en"
    if _needs_streamlit(request):
        return await _proxy(request)
    html_out = await run_in_threadpool(_render_money_tools_index_sync, _base_url(request), lang)
    return _html(html_out)


def _render_money_tools_index_sync(base_url, lang):
    """_count_view() (SQLite write) - moved off the loop via
    run_in_threadpool; render_money_tools_index() itself is a pure
    string build from a static spec dict, no store I/O of its own."""
    _count_view("money_tools_index", lang=lang)
    return money_tools_render.render_money_tools_index(base_url, lang=lang)


@app.get("/tools/{slug}", include_in_schema=False)
@app.get("/es/tools/{slug}", include_in_schema=False)
async def money_tool_landing(slug: str, request: Request):
    path = request.url.path.rstrip("/") or "/"
    lang = "es" if path.startswith("/es/") else "en"
    if slug not in money_tools_render.MONEY_TOOL_SLUGS:
        # Unknown slug: same "let an ordinary 404 do its job" treatment
        # as everywhere else on this site - never proxied (there is no
        # Streamlit page at /tools/<anything>, only at bare /tools).
        return _html(
            blog_render.render_not_found(_base_url(request), lang=lang), status=404)
    if _needs_streamlit(request):
        return await _proxy(request)
    html_out = await run_in_threadpool(
        _render_money_tool_landing_sync, slug, _base_url(request), lang)
    return _html(html_out)


def _render_money_tool_landing_sync(slug, base_url, lang):
    """_count_view() (SQLite write) - moved off the loop via
    run_in_threadpool; render_money_tool_landing() itself is a pure
    string build, no store I/O of its own."""
    _count_view(f"money_tool_{slug}", lang=lang)
    return money_tools_render.render_money_tool_landing(slug, base_url, lang=lang)


# -----------------------------------
# AI-readiness roadmap Phase 1 (AI_ROADMAP_stocksdeepdive.md): public
# snapshot pages + read-only JSON API. No AI key anywhere below; every
# byte served here already appears on the public Scanner/Deep Dive
# pages, built by the nightly scan (see scheduler_engine.py /
# snapshot_store.py). /api/v1/* is a separate FastAPI sub-app (api_v1.py)
# mounted below the routes, so it can carry its own CORS policy and its
# own /openapi.json without touching this app's docs_url=None.
# -----------------------------------

_TICKER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,14}$")


@app.get("/s/", include_in_schema=False)
@app.get("/es/s/", include_in_schema=False)
# Plain def, not async def - runs in Starlette's own worker thread
# pool automatically (no event-loop change needed); see the
# run_in_threadpool import's own comment at the top of this file.
def snapshot_index(request: Request):
    """/es/s/ (Español completion, Part 3): same inline lang-twin scheme
    as /es/calendar and /es/track-record above."""
    base_url = _base_url(request)
    path = request.url.path.rstrip("/") or "/"
    lang = "es" if path == "/es/s" else "en"
    # TASK 121C Director fix (28 Dec 2026): every scanned ticker's own
    # score, listed in one place - the Director's own owner decision
    # gates this the same way as /s/<ticker>. No single ticker to send
    # a blocked visitor to, so (same reasoning as universe_snapshot_
    # page()'s own redirect) this sends them to the nearest existing
    # equivalent that already has its own real sign-in prompt: /scanner
    # (a many-tickers-ranked view, S&P 500 public while signed out).
    if signin_wall.wall_live() and not _signed_in_email(request):
        return RedirectResponse(f"/{'es/' if lang == 'es' else ''}scanner", status_code=302)
    _count_view("snapshot_index", lang=lang)
    rows = snapshot_store.all_snapshots()
    hreflang_alternates = [
        ("en", f"{base_url}/s/"),
        ("es", f"{base_url}/es/s/"),
        ("x-default", f"{base_url}/s/"),
    ]
    _cache = "private, no-store" if signin_wall.wall_live() else "public, max-age=900"
    return _html(snapshot_render.render_index(
        rows, base_url, lang=lang, hreflang_alternates=hreflang_alternates),
        cache=_cache)


@app.get("/s/{ticker}", include_in_schema=False)
@app.get("/es/s/{ticker}", include_in_schema=False)
# Plain def, not async def - runs in Starlette's own worker thread
# pool automatically (no event-loop change needed); see the
# run_in_threadpool import's own comment at the top of this file.
def snapshot_page(ticker: str, request: Request):
    """/es/s/<ticker> (Español completion, Part 3): same inline lang-twin
    scheme - chrome/labels translate, the underlying scored data is the
    same snapshot either way."""
    ticker = ticker.strip().upper()
    base = _base_url(request)
    path = request.url.path.rstrip("/") or "/"
    lang = "es" if path.startswith("/es/s/") else "en"
    hreflang_alternates = [
        ("en", f"{base}/s/{ticker}"),
        ("es", f"{base}/es/s/{ticker}"),
        ("x-default", f"{base}/s/{ticker}"),
    ]
    if not _TICKER_RE.match(ticker):
        return _html(snapshot_render.render_snapshot_not_found(base, ticker, lang=lang),
                    status=404, cache="no-store")
    snap = snapshot_store.get_snapshot(ticker)
    if not snap:
        return _html(snapshot_render.render_snapshot_not_found(base, ticker, lang=lang),
                    status=404, cache="no-store")
    # TASK 121C (Director-directed, owner-approved, 28 Dec 2026): gated
    # like the Research snapshot page once the wall is live - a signed-
    # out visitor is redirected to the interactive /deep-dive?ticker=
    # <ticker> page (never an error; that page already shows its own
    # real inline sign-in prompt for this exact ticker - app.py's
    # page_deep_dive() gate, _signin_wall_blocked("deep_dive", ticker) +
    # _render_signin_wall_prompt(), which `return`s immediately after
    # rendering the prompt with no price/score/financial data below
    # it). Deliberately NO share-token bypass here (unlike research_
    # snapshot_page()'s own "research_snapshot" page_key) - this route
    # never had one before, and the Director's own spec says "no
    # exemptions" with no mention of one; a judgment call, flagged in
    # the report for Director review. No separate owner check either -
    # an owner IS signed in once actually signed in, same reasoning as
    # universe_snapshot_page()'s and research_snapshot_page()'s own
    # gates in this file.
    if signin_wall.wall_live() and not _signed_in_email(request):
        _redirect_qs = f"ticker={ticker}" + ("&lang=es" if lang == "es" else "")
        return RedirectResponse(f"/deep-dive?{_redirect_qs}", status_code=302)
    _count_view("snapshot", ticker=ticker, lang=lang)
    # TASK 121C Director fix (28 Dec 2026): once the wall is live, this
    # exact response only reaches a visitor BECAUSE they are signed in
    # (or the wall is off) - "public, max-age=1800" would let a shared/
    # CDN cache hand that signed-in-only render to a later signed-out
    # visitor. Only the wall-OFF case (every visitor sees the same
    # content regardless of sign-in state) is genuinely public.
    _cache = "private, no-store" if signin_wall.wall_live() else "public, max-age=1800"
    return _html(snapshot_render.render_snapshot(
        snap, base, lang=lang, hreflang_alternates=hreflang_alternates),
        cache=_cache)


# SEO Commit C (18 Sep 2026, mocks/seo_snapshots_mock2.html, frame 1):
# /s/universe/<slug> - one page per overnight-scanned universe (ASX 200,
# S&P 500, ...), always real server-rendered HTML like /s/{ticker} above
# (never proxied to Streamlit - there is no Streamlit-side equivalent of
# this exact top-10-table view to fall back to, so this route doesn't
# check _needs_streamlit() at all). {slug} is a single path segment, so
# it can never collide with /s/{ticker} above regardless of registration
# order - FastAPI's default {param} converter only matches one segment.
@app.get("/s/universe/{slug}", include_in_schema=False)
@app.get("/es/s/universe/{slug}", include_in_schema=False)
# Plain def, not async def - runs in Starlette's own worker thread
# pool automatically (no event-loop change needed); see the
# run_in_threadpool import's own comment at the top of this file.
def universe_snapshot_page(slug: str, request: Request):
    base = _base_url(request)
    path = request.url.path.rstrip("/") or "/"
    lang = "es" if path.startswith("/es/") else "en"
    universe = universe_snapshot_render.universe_name_for_slug(slug)
    if not universe:
        return _html(blog_render.render_not_found(base, lang=lang), status=404, cache="no-store")
    # TASK 60 (15 Nov 2026): this is a real server-rendered scan table
    # for WHATEVER universe {slug} names - without this check it would
    # let a signed-out visitor read any universe's overnight scan
    # straight from a direct URL, bypassing the Scanner page's own new
    # per-universe gate (app.py's page_scanner(), S&P 500 only while
    # signed out) entirely. Redirected to the public /scanner landing
    # rather than a 404 or an error - "never an error" (TASK 60 section
    # 1) - and rather than a bespoke sign-in page here, since this
    # route has no Streamlit page behind it to render the real inline
    # sign-in form into; /scanner already shows that exact prompt the
    # moment a visitor picks this same universe there.
    # This is "sign-in required", not "owner only" - any signed-in
    # visitor may see a non-private universe's scan, exactly like the
    # Scanner page itself. The owner is simply a signed-in visitor who
    # always sees everything by VIRTUE of owning the account (ai_gate.
    # is_owner, checked elsewhere); scan_store.load_scan() below still
    # defaults to allow_private=False, so a genuinely private universe
    # was never served from this route regardless of sign-in state.
    if (signin_wall.wall_live()
            and not signin_wall.scanner_universe_is_public(universe)
            and not _signed_in_email(request)):
        return RedirectResponse(f"/{'es/' if lang == 'es' else ''}scanner", status_code=302)
    payload = scan_store.load_scan(universe)
    if not payload:
        return _html(blog_render.render_not_found(base, lang=lang), status=404, cache="no-store")
    _count_view(f"universe_snapshot_{slug}", lang=lang)
    # TASK 121C Director fix (28 Dec 2026): a PUBLIC universe's scan is
    # genuinely the same for every visitor and stays cacheable; reaching
    # this line for a NON-public universe required being signed in, so
    # THAT render must never be cached/handed to a later signed-out
    # visitor by a shared/CDN cache - same reasoning as snapshot_page()'s
    # own fix just above.
    _personalized = signin_wall.wall_live() and not signin_wall.scanner_universe_is_public(universe)
    _cache = "private, no-store" if _personalized else "public, max-age=1800"
    return _html(
        universe_snapshot_render.render_universe_snapshot(universe, payload, base, lang=lang),
        cache=_cache)


# SEO Commit D (18 Sep 2026, mocks/seo_snapshots_mock2.html, frame 2):
# /s/research/<slug> - one page per hand-covered Rational Compounder
# research company, rendering exactly what a real signed-out visitor
# already sees on /research?ticker=<ticker> today (see research_snapshot_
# render.py's own module docstring for the full "what renders, what
# doesn't" rules - News tab and anything owner/subscriber-gated never
# reach this route). {slug} is a single path segment under /s/research/,
# so it can never collide with /s/{ticker} or /s/universe/{slug} above
# regardless of registration order, same reasoning as that route's own
# comment.
@app.get("/s/research/{slug}", include_in_schema=False)
@app.get("/es/s/research/{slug}", include_in_schema=False)
# Plain def, not async def - runs in Starlette's own worker thread
# pool automatically (no event-loop change needed); see the
# run_in_threadpool import's own comment at the top of this file.
def research_snapshot_page(slug: str, request: Request):
    base = _base_url(request)
    path = request.url.path.rstrip("/") or "/"
    lang = "es" if path.startswith("/es/") else "en"
    data = research_snapshot_render._load_research_data()
    if not data:
        return _html(blog_render.render_not_found(base, lang=lang), status=404, cache="no-store")
    ticker = research_snapshot_render.ticker_for_slug(slug, data)
    if not ticker:
        return _html(blog_render.render_not_found(base, lang=lang), status=404, cache="no-store")
    # TASK 60b (15 Nov 2026): gated like the Research page once the wall
    # is live - a signed-out visitor is redirected to the interactive
    # /research?ticker=<ticker> page (never an error; that page shows
    # its own sign-in prompt - app.py's page_research() gate), unless a
    # valid share token for this exact write-up is present. page_key
    # "research_snapshot" (distinct from app.py's own "research" scope)
    # since this is a different surface with its own per-ticker share
    # link - see page_research()'s own new "Create share link for this
    # write-up" control.
    if signin_wall.wall_live():
        _share_tok = (request.query_params.get("share") or "").strip()
        _authorized = bool(_signed_in_email(request)) or (
            bool(_share_tok)
            and share_link_store.resolve(_share_tok, "research_snapshot", ticker)
        )
        if not _authorized:
            _redirect_qs = f"ticker={ticker}" + ("&lang=es" if lang == "es" else "")
            return RedirectResponse(f"/research?{_redirect_qs}", status_code=302)
    _count_view(f"research_snapshot_{slug}", lang=lang)
    _extra_headers = {"X-Robots-Tag": "noindex"} if signin_wall.wall_live() else None
    # TASK 121C Director fix (28 Dec 2026): already "no-store" while the
    # wall is live (never cached at all), tightened to "private,
    # no-store" to match snapshot_page()'s/universe_snapshot_page()'s
    # own fix - this render can be reached via sign-in OR a per-visitor
    # share token, so it must never sit in a SHARED cache either way.
    return _html(
        research_snapshot_render.render_research_snapshot(ticker, data, base, lang=lang),
        cache="public, max-age=1800" if not signin_wall.wall_live() else "private, no-store",
        extra_headers=_extra_headers)


# -----------------------------------
# Part 39 (13 Sep 2026, mock: mocks/social_card_mock.html): social
# preview ("Open Graph") card PNGs. Registered here - BEFORE the
# catch_all() proxy at the bottom of this file - for the same reason
# /s/{ticker} above is: FastAPI matches routes in registration order, so
# a route defined after catch_all's "/{path:path}" would never be
# reached (catch_all matches everything).
#
# Caching: one PNG per key (ticker / "blog__<slug>" / "_default"),
# keep-latest-only (a re-render simply overwrites the same filename -
# never a growing history), on the SAME Railway Volume every other
# *_store.py already uses (see _og_data_dir() below - identical
# one-liner to portfolio_store.py/snapshot_store.py's own _data_dir()).
# "Render once per ticker per day" (the instruction's own words) is
# implemented as "reuse the cached file if its own mtime falls on
# today's UTC date" - no separate sidecar/index file needed, and
# volume_monitor.usage_breakdown() already walks every top-level
# directory under the volume generically (confirmed by reading it), so
# this new og_cache/ folder is automatically included in disk-usage
# accounting with zero changes there.
# -----------------------------------

_OG_CACHE_DIRNAME = "og_cache"
_OG_CACHE_HEADERS = "public, max-age=43200"  # 12h - long-ish per the instruction; well inside the once-a-day regen window

# TASK 121C Director fix (28 Dec 2026): a per-ticker card rendered
# EARLIER THE SAME UTC DAY (with the numbers this task just stripped)
# would otherwise keep being served from _og_read_or_render()'s own
# once-a-day cache hit straight through this exact deploy, until the
# day rolls over - plus another 12h on top of that from _OG_CACHE_
# HEADERS at any browser/CDN that already fetched it. Prefixing the
# cache KEY (not just bumping a version inside the PNG) makes a pre-
# fix file un-findable under its new name - a cache MISS, not a stale
# HIT - the instant this deploy lands, no matter how fresh that old
# file's mtime is. Ticker and research cards only (per the Director's
# own instruction) - the default/blog cards never carried numbers, so
# neither was ever part of this bug.
_OG_CARD_VERSION_PREFIX = "v2-"


def _og_data_dir():
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


def _og_cache_dir():
    path = os.path.join(_og_data_dir(), _OG_CACHE_DIRNAME)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    return path


def _og_safe_name(name):
    return "".join(c if (c.isalnum() or c in "._-") else "-" for c in name) or "_"


def _og_cache_path(name):
    return os.path.join(_og_cache_dir(), f"{_og_safe_name(name)}.png")


def _og_cached_today(path):
    try:
        mtime = datetime.fromtimestamp(os.path.getmtime(path), tz=timezone.utc)
    except OSError:
        return False
    return mtime.date() == datetime.now(timezone.utc).date()


def _og_read_or_render(name, render_fn):
    """Serve today's cached PNG for `name` if one exists, else call
    render_fn() (already guaranteed non-raising by every call site below
    - see each route's own try/except -> render_default_card() fail-
    safe), cache the result, and serve that. Logs a line either way so a
    second same-day request being served from cache is provable from the
    logs alone (Verify item f) without needing to inspect the volume."""
    path = _og_cache_path(name)
    if os.path.exists(path) and _og_cached_today(path):
        log.info("og card cache HIT: %s", name)
        with open(path, "rb") as f:
            return f.read()
    log.info("og card cache MISS (rendering): %s", name)
    png = render_fn()
    try:
        with open(path, "wb") as f:
            f.write(png)
    except OSError:
        log.warning("og card cache write failed for %s - serving uncached this request", name)
    return png


def _og_read_or_render_content_keyed(name, render_fn):
    """A content-addressed variant of _og_read_or_render() above, for
    cards whose `name` already encodes a hash of the exact content
    render_fn() would produce (see _research_card_context()'s own
    "token" field). Unlike that function's once-a-day mtime check, a
    cache HIT here needs no freshness check at all and is correct
    forever BY CONSTRUCTION: identical name means identical rendered
    bytes, so there is nothing to go stale. The flip side: a revision
    (a new token) is simply a cache MISS under its own new name - the
    old file for the old token is left on disk untouched (never
    actively read again, since nothing computes that old token anymore)
    rather than deleted - unbounded disk growth from years of revisions
    is a real, acknowledged tradeoff of this approach, not a gap in it;
    flagged in this commit's own report rather than solved here, since
    nothing asked for cache pruning and it's a separate concern from
    correctness."""
    path = _og_cache_path(name)
    if os.path.exists(path):
        log.info("og card cache HIT (content-addressed): %s", name)
        with open(path, "rb") as f:
            return f.read()
    log.info("og card cache MISS (content-addressed, rendering): %s", name)
    png = render_fn()
    try:
        with open(path, "wb") as f:
            f.write(png)
    except OSError:
        log.warning("og card cache write failed for %s - serving uncached this request", name)
    return png


def _og_cleanup_prefix_version_cache():
    """TASK 121C Director fix (28 Dec 2026) - removes every pre-fix
    ticker/research OG card PNG left in og_cache/ from before cards
    were versioned (see _OG_CARD_VERSION_PREFIX's own comment for the
    bug this closes). Only "_default.png" and "blog__*.png" are left
    alone - neither ever carried per-ticker numbers, so neither was
    ever part of this bug. Safe to run on every single restart
    forever, not just the first one: the files this removes can never
    be re-created once every ticker/research call site writes under
    the v2- prefix instead, so a second (or hundredth) run after the
    first real cleanup is just an empty no-op loop - no marker file
    needed, unlike the genuinely-non-idempotent one-off fixes nearby
    in lifespan() below. Called from lifespan() wrapped in `with
    suppress(Exception):`, same "never allowed to stop the site
    serving" rule as every other startup step there."""
    removed = 0
    for fname in os.listdir(_og_cache_dir()):
        if not fname.endswith(".png"):
            continue
        if fname == "_default.png" or fname.startswith("blog__") or fname.startswith(_OG_CARD_VERSION_PREFIX):
            continue
        try:
            os.remove(os.path.join(_og_cache_dir(), fname))
            removed += 1
        except OSError:
            pass
    if removed:
        log.info("og card cache cleanup: removed %d pre-fix ticker/research PNG(s)", removed)


def _og_default_png():
    return _og_read_or_render("_default", og_card_render.render_default_card)


@app.get("/og/default.png", include_in_schema=False)
# Plain def, not async def - runs in Starlette's own worker thread
# pool automatically (no event-loop change needed); see the
# run_in_threadpool import's own comment at the top of this file.
def og_default_card():
    """The site-default card - also the universal fail-safe every route
    below falls back to (per the instruction's own "any exception in
    card rendering returns the static default card; nothing here may
    ever 500 a share preview" rule)."""
    try:
        png = _og_default_png()
    except Exception:
        log.exception("default OG card render failed - serving an uncached render")
        png = og_card_render.render_default_card()
    return Response(png, media_type="image/png", headers={"Cache-Control": _OG_CACHE_HEADERS})


@app.get("/og/blog/{slug}.png", include_in_schema=False)
# Plain def, not async def - runs in Starlette's own worker thread
# pool automatically (no event-loop change needed); see the
# run_in_threadpool import's own comment at the top of this file.
def og_blog_card(slug: str):
    """A published post's own title card. An unknown/draft slug (never
    published, mistyped, or a draft preview link someone shared before
    realising it isn't public) gets the site-default card, HTTP 200 -
    never a 404 on a share-preview image, matching the ticker route's
    own "unknown -> default, never an error" rule below."""
    try:
        post = blog_store.get_post(slug)
        if not post:
            png = _og_default_png()
        else:
            png = _og_read_or_render(
                f"blog__{_og_safe_name(slug)}",
                lambda: og_card_render.render_blog_card(post.get("title")),
            )
    except Exception:
        log.exception("blog OG card render failed for slug=%s", slug)
        try:
            png = og_card_render.render_default_card()
        except Exception:
            log.exception("even the default OG card failed to render for slug=%s", slug)
            return Response(status_code=204)
    return Response(png, media_type="image/png", headers={"Cache-Control": _OG_CACHE_HEADERS})


@app.get("/og/{ticker}.png", include_in_schema=False)
# Plain def, not async def - runs in Starlette's own worker thread
# pool automatically (no event-loop change needed); see the
# run_in_threadpool import's own comment at the top of this file.
def og_ticker_card(ticker: str):
    """The per-ticker card (`render_ticker_card` in og_card_render.py) -
    data comes ONLY from snapshot_store.get_snapshot(ticker), the same
    already-scanned row /s/{ticker} and the research/deep-dive pages
    read - zero live/network fetching in this request path, per the
    instruction's own requirement. An unrecognised ticker shape or a
    ticker that has never been scanned both get the site-default card,
    HTTP 200 (Verify item c) - a share-preview image is never worth a
    404 or a 500."""
    ticker = ticker.strip().upper()
    try:
        if not _TICKER_RE.match(ticker):
            png = _og_default_png()
        else:
            snap = snapshot_store.get_snapshot(ticker)
            if not snap:
                png = _og_default_png()
            else:
                def _render(_snap=snap, _ticker=ticker):
                    pub = snapshot_store.public_view(_snap.get("data") or {})
                    return og_card_render.render_ticker_card(
                        _ticker, pub, _snap.get("generated_at"), moat=_snap.get("moat"))
                png = _og_read_or_render(f"{_OG_CARD_VERSION_PREFIX}{ticker}", _render)
    except Exception:
        log.exception("ticker OG card render failed for ticker=%s", ticker)
        try:
            png = og_card_render.render_default_card()
        except Exception:
            log.exception("even the default OG card failed to render for ticker=%s", ticker)
            return Response(status_code=204)
    return Response(png, media_type="image/png", headers={"Cache-Control": _OG_CACHE_HEADERS})


@app.get("/og/research/{ticker}.png", include_in_schema=False)
# Plain def, not async def - runs in Starlette's own worker thread
# pool automatically (no event-loop change needed); see the
# run_in_threadpool import's own comment at the top of this file.
def og_research_ticker_card(ticker: str):
    """The unversioned entry point for the hand-covered Rational
    Compounder research card - always a 302 to the current canonical
    /og/research/{ticker}/{token}.png below for a hand-covered ticker
    (see og_research_ticker_card_versioned()'s own docstring for why
    that URL, not this one, is what actually goes into the og:image
    meta tag), or the site-default card directly for anything else.
    Kept working - never a 404 - purely so nothing already published
    with this bare URL (from before the ?v=/path-token follow-up, or
    typed/bookmarked by hand) breaks."""
    ticker = ticker.strip().upper()
    try:
        if not _TICKER_RE.match(ticker):
            return Response(_og_default_png(), media_type="image/png",
                             headers={"Cache-Control": _OG_CACHE_HEADERS})
        ctx = _research_card_context(ticker)
        if not ctx["covered"]:
            return Response(_og_default_png(), media_type="image/png",
                             headers={"Cache-Control": _OG_CACHE_HEADERS})
        return RedirectResponse(f"/og/research/{ticker}/{ctx['token']}.png", status_code=302)
    except Exception:
        log.exception("research OG card redirect failed for ticker=%s", ticker)
        try:
            return Response(og_card_render.render_default_card(), media_type="image/png",
                             headers={"Cache-Control": _OG_CACHE_HEADERS})
        except Exception:
            log.exception("even the default OG card failed to render for ticker=%s", ticker)
            return Response(status_code=204)


@app.get("/og/research/{ticker}/{token}.png", include_in_schema=False)
# Plain def, not async def - runs in Starlette's own worker thread
# pool automatically (no event-loop change needed); see the
# run_in_threadpool import's own comment at the top of this file.
def og_research_ticker_card_versioned(ticker: str, token: str):
    """The hand-covered Rational Compounder research card - a SEPARATE
    route/image from /og/{ticker}.png above, because one image per
    ticker can't correctly serve both /research (hand-built figures)
    and /deep-dive (automated figures) - see _research_card_context()'s
    own docstring for the defect this whole route exists to fix.

    Content-versioned via a PATH segment, not a query string (follow-up,
    25 Sep 2026, owner-reported): `token` is derived from exactly what
    the card would render (_research_card_context()'s own "token"
    field) - a request whose token no longer matches the CURRENT one
    (Andrew has since revised the workbook) gets a 302 to the current
    canonical URL rather than ever being served directly. This is what
    makes a revision actually reach an already-shared link: a social
    platform (X in particular) caches an og:image by the exact URL it
    first crawled and will not re-fetch it for a link that's already
    been posted, no matter what Cache-Control says - the only way a
    stale image ever gets replaced in an already-live share is a URL
    that changes.

    A PATH segment rather than the `?v=` query param this follow-up
    originally shipped with: asked directly whether X/LinkedIn/Facebook/
    Slack/Discord's own og:image crawlers are all known to preserve a
    query string rather than normalising/stripping it before caching -
    that was never actually checked (this sandbox has no outbound
    network access to verify it, and it wasn't looked up before
    shipping the query-param version either - see this commit's own
    report for the plain admission). A path segment has no such
    platform-specific failure mode to even be unsure about, so it's the
    strictly safer choice for something whose entire job is defeating a
    cache. Deliberately NOT "{ticker}.{token}.png" (the shape first
    suggested) - a real hand-covered ticker can itself contain a literal
    "." (every ASX ticker in this codebase's own fixtures, e.g.
    "OCL.AX"), which would make a single dot-separated segment
    genuinely ambiguous to parse back into (ticker, token). A nested
    path segment has no such ambiguity: Starlette matches route shape
    by segment count, not by re-parsing one segment's own contents.

    The redirect itself only matters for a DIRECT re-fetch (a browser, a
    crawler, a monitoring tool) - a platform that has already cached the
    old, now-redirecting URL will simply never issue that re-fetch, per
    the same caching behaviour this fix works around; that's expected,
    not a gap this route could close from its own end.

    An uncovered ticker, or one whose token can't even be resolved
    (compounder_data.json unavailable etc.), falls to the site-default
    card directly rather than looping through a redirect that could
    never resolve to anything - the unversioned route above is the only
    one that ever decides "is this ticker covered at all"."""
    ticker = ticker.strip().upper()
    try:
        if not _TICKER_RE.match(ticker):
            png = _og_default_png()
        else:
            ctx = _research_card_context(ticker)
            if not ctx["covered"]:
                png = _og_default_png()
            elif token != ctx["token"]:
                return RedirectResponse(f"/og/research/{ticker}/{ctx['token']}.png", status_code=302)
            else:
                def _render(_ticker=ticker, _name=ctx["company_name"],
                            _fv=ctx["fair_value"], _gen=ctx["generated_at"]):
                    return og_card_render.render_research_ticker_card(_ticker, _name, _fv, _gen)

                png = _og_read_or_render_content_keyed(
                    f"{_OG_CARD_VERSION_PREFIX}research__{_og_safe_name(ticker)}__{ctx['token']}", _render)
    except Exception:
        log.exception("research OG card render failed for ticker=%s token=%s", ticker, token)
        try:
            png = og_card_render.render_default_card()
        except Exception:
            log.exception("even the default OG card failed to render for ticker=%s", ticker)
            return Response(status_code=204)
    return Response(png, media_type="image/png", headers={"Cache-Control": _OG_CACHE_HEADERS})


# -----------------------------------
# AI-readiness roadmap Phase 4 (AI_ROADMAP_stocksdeepdive.md): citation
# helpers. /track-record has no Streamlit equivalent (see
# track_record_render.py's own docstring for what it is and, just as
# importantly, what it deliberately is not) so - like /s/* above - it is
# always served as real HTML, with no INDEXABLE_PAGES/_renders_html gate.
# -----------------------------------

@app.get("/track-record", include_in_schema=False)
@app.get("/es/track-record", include_in_schema=False)
# Plain def, not async def - runs in Starlette's own worker thread
# pool automatically (no event-loop change needed); see the
# run_in_threadpool import's own comment at the top of this file.
def track_record(request: Request):
    """/es/track-record (Español completion, Part 3): same inline lang-
    twin scheme as /es/calendar just below."""
    base_url = _base_url(request)
    path = request.url.path.rstrip("/") or "/"
    lang = "es" if path == "/es/track-record" else "en"
    _count_view("track_record", lang=lang)
    # Director addendum 2, Part 2, item C (3 Oct 2026): score_history has
    # no universe column of its own, so tracked_summary() can't filter by
    # universe itself - this is the public read path's own gate, dropping
    # any ticker that's only ever been recorded under a private universe
    # (FTSE 100/250, TSX 60/Composite, Nikkei 225, TOPIX 500 by default -
    # see scan_store.is_private_only_ticker()'s own docstring). Filtering
    # here reads/deletes nothing from score_history itself - every row
    # stays on disk; this just decides what this one public page shows.
    # Incident fix (4 Oct 2026): is_private_only_ticker() in a per-row
    # loop re-read every saved universe file for every one of up to 500
    # tickers - build_private_only_ticker_index() computes the same
    # decision for every ticker in one pass (see its own docstring for
    # the /calendar outage this same pattern caused).
    _private_only_tickers = scan_store.build_private_only_ticker_index()
    rows = [r for r in score_history.tracked_summary()
            if (r.get("ticker") or "").strip().upper() not in _private_only_tickers]
    hreflang_alternates = [
        ("en", f"{base_url}/track-record"),
        ("es", f"{base_url}/es/track-record"),
        ("x-default", f"{base_url}/track-record"),
    ]
    return _html(
        track_record_render.render_track_record(
            rows, base_url, lang=lang, hreflang_alternates=hreflang_alternates),
        cache="public, max-age=1800",
    )


@app.get("/calendar", include_in_schema=False)
@app.get("/es/calendar", include_in_schema=False)
# Plain def, not async def - runs in Starlette's own worker thread
# pool automatically (no event-loop change needed); see the
# run_in_threadpool import's own comment at the top of this file.
def results_calendar(request: Request):
    """Services batch 2, Part 4: indexable, server-rendered twin of the
    Streamlit /results-calendar page - same "always real HTML, no
    INDEXABLE_PAGES/_renders_html gate" treatment as /s/* and
    /track-record just above (this page is public and unauthenticated,
    same stance those two already take - no "My tickers" filter here).

    /es/calendar (Español completion, Part 3): same lang-twin scheme as
    _content_page_spec()'s pages above, just resolved inline (a single
    page has no need for that dict-keyed machinery) - hreflang covers
    both directions plus x-default=EN."""
    base_url = _base_url(request)
    path = request.url.path.rstrip("/") or "/"
    lang = "es" if path == "/es/calendar" else "en"
    _count_view("results_calendar", lang=lang)
    hreflang_alternates = [
        ("en", f"{base_url}/calendar"),
        ("es", f"{base_url}/es/calendar"),
        ("x-default", f"{base_url}/calendar"),
    ]
    return _html(
        calendar_render.render_calendar_page(
            base_url, lang=lang, hreflang_alternates=hreflang_alternates),
        # Short TTL: a fresh nightly results-day pass or a newly-scraped
        # earnings date should show up here reasonably promptly, same
        # reasoning as the sitemap route's own 60s cut (see sitemap()'s
        # own comment) - this page changes far less often than that, so
        # a few minutes' cache is plenty.
        cache="public, max-age=300",
    )


_API_DOCS_TITLE = f"API | {blog_render.SITE_NAME}"
_API_DOCS_DESC = (
    "Read-only, free, public JSON API for StocksDeepDive's computed stock "
    "scores - value, quality, psychology, discovery and moat. No API key, "
    "GET only, rate-limited, attribution requested.")
# TASK 72 (Director-directed, owner-approved, 22 Nov 2026): the <meta
# description> used instead of _API_DOCS_DESC above while signin_wall.
# wall_live() is ON - see api_docs()'s own comment for why "No API key"
# alone is no longer the whole story.
_API_DOCS_DESC_WALL_ON = (
    "Free JSON API for StocksDeepDive's computed stock scores - value, "
    "quality, psychology, discovery and moat. S&P 500 scan open, no key; "
    "other endpoints need a free account. GET only, rate-limited, "
    "attribution requested.")


_API_DOCS_INTRO_ES = (
    "Esta página está en inglés porque documenta una API técnica de solo "
    "lectura; StocksDeepDive también existe en español - mira "
    "[Deep Dive](/deep-dive?lang=es) o [cómo funcionan los puntajes]"
    "(/es/methodology)."
)


@app.get("/api", include_in_schema=False)
@app.get("/es/api", include_in_schema=False)
async def api_docs(request: Request):
    """Human-readable docs for /api/v1/* (interactive Swagger UI lives at
    /api/v1/docs, generated straight from api_v1.py). A plain prose page
    here - example requests, the universe slugs, the attribution ask -
    is what makes the API discoverable and citable by both people and
    the AI systems the roadmap is aimed at.

    /es/api (Español completion, Part 3): the instruction's own scope for
    this page is lighter than the content-translation pages above - "one
    Spanish intro line, full docs stay English" - so /es/api reuses this
    exact function and the same English markdown_text, just adding one
    Spanish sentence via render_content_page's existing intro_note
    parameter (already used for the methodology page's factual note) and
    lang="es"/hreflang so the page's own <html lang> and header/footer
    chrome switch too. The technical prose itself (endpoints, rate
    limits, terms) is intentionally NOT translated - a JSON API's field
    names and example requests are the same regardless of the reader's
    language, and mistranslating a code sample would be worse than
    leaving it in English."""
    base = _base_url(request)
    path = request.url.path.rstrip("/") or "/"
    lang = "es" if path == "/es/api" else "en"
    universes = ", ".join(f"<code>{s}</code>" for s in
                          sorted(api_v1._SLUG_TO_UNIVERSE))
    # Fix 8c, AI fixes round 2 (2026-08-31): "the API/MCP docs and
    # /llms-full.txt list the universes and their cadence" - read live
    # from scheduler_engine's own config rather than a second hardcoded
    # copy, so this can never drift from what NIGHTLY_UNIVERSES actually
    # says. Deferred import, same convention as every other background-
    # job-module import in this codebase (server.py otherwise has no
    # reason to import scheduler_engine at module load).
    import scheduler_engine
    _cadence = scheduler_engine._cfg()["universe_cadence"]
    _daily = sorted(u for u, c in _cadence.items() if c == "daily")
    _weekly = sorted(u for u, c in _cadence.items() if c != "daily")
    _derived = sorted(scheduler_engine._DERIVED_UNIVERSE_PARENTS)
    coverage_md = (
        "**Updated nightly:** " + ", ".join(_daily) + ".\n\n"
        "**Updated weekly** (one day/week each, so the scan window fits "
        "before the next nightly run): " + ", ".join(_weekly) + ".\n\n"
        "**Derived** (no scan of their own - built by filtering an "
        "already-scanned parent universe, refreshed nightly): "
        + ", ".join(_derived) + "."
    )
    # TASK 72 (Director-directed, owner-approved, 22 Nov 2026): with
    # signin_wall.wall_live() ON, api_v1.py's own _require_signin_or_
    # share() gates every endpoint here except the S&P 500 scan (see
    # that function's own call sites) - this intro used to unconditionally
    # say "no key, no sign-in", which is false once the wall is live and
    # would make every one of those calls fail for an AI tool that
    # trusted this page. Still "free" either way - sign-in costs nothing.
    _api_intro = (
        "StocksDeepDive's stock scores are also available as a small, free, "
        "read-only JSON API - no key, no sign-in, GET requests only."
        if not signin_wall.wall_live() else
        "StocksDeepDive's stock scores are also available as a small, free "
        "JSON API - the S&P 500 scan is open, no key, no sign-in; every "
        "other endpoint needs a signed-in session (a free account, "
        "sign-in takes about 30 seconds), GET requests only."
    )
    markdown_text = f"""
{_api_intro} Every response includes
`attribution`, `disclaimer` and `as_of`/`link` fields; please attribute and
link back to the site when you use this data.

**Rate limit:** 60 requests/minute per IP. **CORS:** open to any origin, GET
only. **Interactive docs (Swagger):** [{base}/api/v1/docs]({base}/api/v1/docs) -
machine-readable schema at [{base}/api/v1/openapi.json]({base}/api/v1/openapi.json).

### Endpoints

- `GET /api/v1/deep-dive/{{ticker}}` - computed scores for one ticker, e.g.
  [{base}/api/v1/deep-dive/CSL.AX]({base}/api/v1/deep-dive/CSL.AX)
- `GET /api/v1/compare?tickers=A,B,C` - up to 10 tickers side by side, e.g.
  [{base}/api/v1/compare?tickers=CSL.AX,BHP.AX]({base}/api/v1/compare?tickers=CSL.AX,BHP.AX)
- `GET /api/v1/scan/{{universe}}` - the ranked overnight scan for a whole
  index, e.g. [{base}/api/v1/scan/asx-200]({base}/api/v1/scan/asx-200).
  Universe slugs: {universes}
- `GET /api/v1/research` - every published Rational Compounder research
  company (slug, ticker, company name, last updated, EN/ES availability),
  e.g. [{base}/api/v1/research]({base}/api/v1/research)
- `GET /api/v1/research/{{slug}}` - one research company's public sections
  (both languages), exactly what a signed-out visitor sees on
  `/s/research/{{slug}}` - never the News tab or anything gated.
- `GET /api/v1/blog` - every published blog post (title, date, language),
  e.g. [{base}/api/v1/blog]({base}/api/v1/blog)
- `GET /api/v1/blog/{{slug}}` - one published post's body, split into
  sections in source order.

### Coverage & update cadence

{coverage_md}

A ticker only has data once it has been through a scan for a universe that
covers it - if you get a 404, it may not be in a covered universe yet, or
(for a weekly one) this week's scan hasn't landed. Every scored ticker also
has a plain HTML page at `/s/<ticker>` (e.g. [{base}/s/CSL.AX]({base}/s/CSL.AX)),
and the whole covered list is at [{base}/s/]({base}/s/).

### Using this in an AI assistant

Prefer structured tool access over scraping the API by hand? See
[{base}/ai]({base}/ai) - an MCP server exposing this same data as callable
tools for Claude, ChatGPT and other MCP-compatible assistants.

### Terms

Free for any use, commercial or not, with attribution and a link back to
stocksdeepdive.com. Nothing in this API is financial advice - see the
disclaimer in every response. No user data (portfolios, watchlists, emails)
is ever served here or ever will be.
"""
    # TASK 72: same wall-aware swap as the intro paragraph above, for the
    # <meta description> an AI tool may read without fetching the body.
    _api_desc = _API_DOCS_DESC if not signin_wall.wall_live() else _API_DOCS_DESC_WALL_ON
    if lang == "es":
        return _html(blog_render.render_content_page(
            title=_API_DOCS_TITLE,
            markdown_text=markdown_text,
            description=_api_desc,
            path="/es/api",
            base_url=base,
            heading="API",
            intro_note=_API_DOCS_INTRO_ES,
            lang="es",
            hreflang_alternates=[
                ("en", f"{base}/api"),
                ("es", f"{base}/es/api"),
                ("x-default", f"{base}/api"),
            ],
        ), cache="public, max-age=1800")
    return _html(blog_render.render_content_page(
        title=_API_DOCS_TITLE,
        markdown_text=markdown_text,
        description=_api_desc,
        path="/api",
        base_url=base,
        heading="API",
    ), cache="public, max-age=1800")


app.mount("/api/v1", api_v1.api_app)


# -----------------------------------
# AI-readiness roadmap Phase 2 (AI_ROADMAP_stocksdeepdive.md): an MCP
# server over the same data as /api/v1/*, for AI assistants that speak
# MCP instead of raw HTTP. No AI key anywhere here either - see
# mcp_server.py's own docstring. /ai is linked from /api only (not the
# site nav/footer): it's aimed at assistants and the people configuring
# them, not casual visitors.
# -----------------------------------

_AI_DOCS_TITLE = f"AI / MCP | {blog_render.SITE_NAME}"
_AI_DOCS_DESC = (
    "MCP server for AI assistants: deep_dive, compare, scan, moat and "
    "research_notes tools over StocksDeepDive's public computed stock "
    "scores. No API key, no auth, Streamable HTTP at /mcp.")
# TASK 72 (Director-directed, owner-approved, 22 Nov 2026): the <meta
# description> used instead of _AI_DOCS_DESC above while signin_wall.
# wall_live() is ON - mcp_server.py's own _require_signin() gates every
# tool except scan()'s S&P 500 universe once the wall is live (see that
# module's own FastMCP `instructions` text, which already describes this
# dynamically) - "No API key, no auth" alone is no longer the whole story.
_AI_DOCS_DESC_WALL_ON = (
    "MCP server for AI assistants: deep_dive, compare, scan, moat and "
    "research_notes tools over StocksDeepDive's public computed stock "
    "scores. S&P 500 scan open, no key; other tools need a free account. "
    "Streamable HTTP at /mcp.")


_AI_DOCS_INTRO_ES = (
    "Esta página está en inglés porque documenta un servidor MCP técnico "
    "de solo lectura; StocksDeepDive también existe en español - mira "
    "[Deep Dive](/deep-dive?lang=es) o [la API en español](/es/api)."
)


@app.get("/ai", include_in_schema=False)
@app.get("/es/ai", include_in_schema=False)
async def ai_docs(request: Request):
    """Human-readable docs for the MCP server mounted at /mcp (see
    mcp_server.py). Linked from /api's "Using this in an AI assistant"
    section - deliberately not from the main nav or footer, since this
    page is aimed at assistants and the people configuring MCP clients,
    not casual visitors.

    /es/ai (Español completion, Part 3): same "one Spanish intro line,
    full docs stay English" treatment as /es/api just above - see that
    route's own docstring for why the technical body isn't translated."""
    base = _base_url(request)
    path = request.url.path.rstrip("/") or "/"
    lang = "es" if path == "/es/ai" else "en"
    # TASK 72 (Director-directed, owner-approved, 22 Nov 2026): with
    # signin_wall.wall_live() ON, mcp_server.py's own _require_signin()
    # gates every tool here except scan()'s S&P 500 universe - this used
    # to unconditionally say "No API key, no sign-in", which is false
    # once the wall is live. Still free either way - sign-in costs
    # nothing, it's just no longer "no account at all".
    _ai_no_signin_claim = (
        "No API key, no sign-in, nothing here is user data."
        if not signin_wall.wall_live() else
        "No API key - the S&P 500 scan tool stays open; every other "
        "tool needs a signed-in session (a free account, sign-in "
        "takes about 30 seconds). Nothing here is user data."
    )
    markdown_text = f"""
StocksDeepDive runs an [MCP](https://modelcontextprotocol.io) (Model Context
Protocol) server - the same read-only, public stock-score data as
[the JSON API]({base}/api), exposed as callable tools for AI assistants like
Claude and ChatGPT instead of raw HTTP endpoints. {_ai_no_signin_claim}

**Endpoint:** `{base}/mcp` (Streamable HTTP transport).

### Tools

- **deep_dive(ticker)** - computed value/quality/psychology/discovery/moat
  scores for one stock.
- **compare(tickers)** - the same scores for up to 10 stocks side by side.
- **scan(universe, top_n)** - the ranked overnight scan for a whole index
  (e.g. "ASX 200", "S&P 500"), highest score first. Most universes update
  nightly; a few large ones update weekly instead - see
  [{base}/api]({base}/api)'s "Coverage & update cadence" section for
  which is which.
- **moat(ticker)** - the cached Moat Score and erosion flag for one stock.
- **research_notes(ticker)** - any StocksDeepDive research notes written
  about that company, with links.

Every tool result includes `attribution`, `disclaimer` and `as_of`/`link`
fields, same as the JSON API - please attribute and link back to the site
when you surface this data to someone.

### Connecting a client

Most MCP clients (Claude Desktop, Claude Code, and others that support
Streamable HTTP) accept a server URL directly. Point yours at:

```
{base}/mcp
```

No headers, no authentication, no configuration beyond the URL.

### Prefer just reading pages?

[{base}/llms.txt]({base}/llms.txt) is a plain-Markdown index of the
site's worthwhile pages, meant to be fetched directly instead of
crawling the whole site - a lighter option than either the API or MCP
when all an assistant needs is to read, not call tools.

### Terms

Free for any use, commercial or not, with attribution and a link back to
stocksdeepdive.com. Nothing served here is financial advice - see the
disclaimer in every tool result. No user data (portfolios, watchlists,
emails) is ever served here or ever will be.
"""
    # TASK 72: same wall-aware swap as the intro paragraph above, for the
    # <meta description>.
    _ai_desc = _AI_DOCS_DESC if not signin_wall.wall_live() else _AI_DOCS_DESC_WALL_ON
    if lang == "es":
        return _html(blog_render.render_content_page(
            title=_AI_DOCS_TITLE,
            markdown_text=markdown_text,
            description=_ai_desc,
            path="/es/ai",
            base_url=base,
            heading="AI / MCP",
            intro_note=_AI_DOCS_INTRO_ES,
            lang="es",
            hreflang_alternates=[
                ("en", f"{base}/ai"),
                ("es", f"{base}/es/ai"),
                ("x-default", f"{base}/ai"),
            ],
        ), cache="public, max-age=1800")
    return _html(blog_render.render_content_page(
        title=_AI_DOCS_TITLE,
        markdown_text=markdown_text,
        description=_ai_desc,
        path="/ai",
        base_url=base,
        heading="AI / MCP",
    ), cache="public, max-age=1800")


@app.api_route("/mcp", methods=["GET", "POST", "DELETE"], include_in_schema=False)
async def mcp_bare_path_redirect():
    """Starlette's Mount("/mcp", ...) below only matches "/mcp/..." (a
    trailing slash or deeper), never the bare "/mcp" path itself - and
    because this app also registers a catch-all proxy route (further
    down, for Streamlit), an unmatched bare "/mcp" would silently fall
    through to THAT instead of ever reaching the MCP sub-app or getting
    Starlette's usual redirect-slash handling. Nearly every MCP client
    (including the official Python SDK, which always sets
    follow_redirects=True) is given a server URL without a trailing
    slash, so this exists purely to make plain {base}/mcp - the URL the
    /ai docs page and every client config actually uses - work. 307
    preserves the original method and body, so POST's JSON-RPC payload
    survives the redirect intact."""
    return RedirectResponse(url="/mcp/", status_code=307)


app.mount("/mcp", mcp_server.mcp.streamable_http_app())


@app.get("/{token}.html", include_in_schema=False)
async def gsc_verification(token: str, request: Request):
    """Google Search Console's HTML-file verification. The app's own pages
    can't carry a verification meta tag (Streamlit renders no <head> we
    control), so file verification is the practical route - set
    GOOGLE_SITE_VERIFICATION_FILE to the filename Google gives you."""
    want = os.environ.get("GOOGLE_SITE_VERIFICATION_FILE", "").strip()
    if want and want == f"{token}.html":
        return PlainTextResponse(f"google-site-verification: {want}")
    return await _proxy(request)


# -----------------------------------
# REVERSE PROXY - everything that is not the blog
# -----------------------------------

async def _proxy(request: Request):
    """Stream a request through to Streamlit and stream the response back.

    Streaming both ways matters: Streamlit's own /_stcore endpoints and
    static assets can be large, and buffering them in memory would make
    the proxy the slowest part of the app."""
    # Director task (verified in production logs, 13 Oct and 15 Oct
    # 15:58 UTC): a bot request whose path starts with "//" (e.g.
    # "//wp-login.php") made httpx.URL(path=...) below raise "InvalidURL:
    # Relative URLs cannot have a path starting with '//'" - unhandled,
    # a 500 for every such request. These paths never correspond to a
    # real route (Streamlit nor anything server.py serves itself), so a
    # plain 404 here is correct, not a workaround - and it's checked
    # before touching httpx/_client at all, so nothing else in this
    # function changes.
    if request.url.path.startswith("//"):
        return Response("Not Found", status_code=404)
    assert _client is not None
    url = httpx.URL(path=request.url.path, query=request.url.query.encode())

    headers = [(k, v) for k, v in request.headers.raw
               if k.decode().lower() not in HOP_BY_HOP]
    req = _client.build_request(
        request.method, url, headers=headers,
        content=request.stream(),
    )
    try:
        upstream = await _client.send(req, stream=True)
    except httpx.ConnectError:
        return HTMLResponse(
            "<h1>Starting up</h1><p>The app is still starting. "
            "Please refresh in a few seconds.</p>"
            '<p><a href="/blog">Read the blog</a> in the meantime.</p>',
            status_code=503, headers={"Retry-After": "10"},
        )
    except ClientDisconnect:
        # TASK 117 item 1 (Director-directed, 26 Dec 2026), root cause
        # confirmed against the 26 Dec 00:43:53-54 UTC production logs
        # ("Messages dropped: 2550"): `content=request.stream()` above
        # is consumed LAZILY by httpx while `_client.send()` writes the
        # request body upstream - so when the CLIENT (browser/bot)
        # disconnects mid-upload, `Request.stream()`'s own
        # `async for chunk in self._stream` raises
        # starlette.requests.ClientDisconnect from deep inside this
        # send() call. Before this fix nothing here caught it: it's not
        # an httpx exception, so it propagated straight up through both
        # of this app's `@app.middleware("http")` functions
        # (_pulse_counting_middleware, _slow_request_logging_middleware
        # - both BaseHTTPMiddleware-based, each wrapping call_next() in
        # an anyio task group), which turned ONE client disconnect into
        # an "ExceptionGroup: unhandled errors in a TaskGroup" that
        # uvicorn's run_asgi() then logged as a multi-hundred-line
        # "Exception in ASGI application" traceback (every frame of
        # both middleware layers, FastAPI's internals, httpx/httpcore
        # internals) - once per occurrence. A burst of such disconnects
        # (bots/scanners opening a connection then abandoning it
        # mid-request, or a real visitor navigating away mid-upload) in
        # a short window is exactly what blew through Railway's 500
        # logs/sec cap. The client is already gone - there is no one to
        # send a response to - so this logs ONE concise line and
        # returns a benign response (499, the conventional "client
        # closed request" code; never read by anyone, the client has
        # already disconnected) instead of letting the exception
        # propagate.
        log.warning("client disconnected mid-upload for %s %s - no response sent",
                    request.method, request.url.path)
        return Response(status_code=499)
    except httpx.RequestError as exc:
        log.warning("upstream error for %s: %s", request.url.path, exc)
        return Response("Bad gateway", status_code=502)

    # content-length is dropped because the body is re-chunked on the way
    # out; date and server are dropped because uvicorn writes its own and
    # two of each is a malformed response.
    _drop = HOP_BY_HOP | {"content-length", "date", "server"}
    resp_headers = [(k, v) for k, v in upstream.headers.raw
                    if k.decode().lower() not in _drop]

    # Audit fix 4.1: everything that reaches this function is proxied
    # straight through to the Streamlit JS shell - no server-rendered
    # <head>, so nothing anywhere in this codebase can otherwise mark
    # these noindex (no meta tag is possible on a page that's just a JS
    # bootstrap div). Every ?ticker=/?tickers= URL on /deep-dive,
    # /comparison, /scanner, /research lands here, and the server-rendered
    # homepage/research page both link crawlers into exactly these URLs
    # via ticker chips and the research coverage grid - without this
    # header, robots.txt's default-allow lets a crawler index a large
    # footprint of near-identical empty-shell pages, which can drag down
    # ranking for the pages that ARE real content. The response headers
    # here are already fully rewritable (see the content-length/date/
    # server stripping just above), so this needs no HTML changes and
    # applies uniformly to every proxied route, curated server-rendered
    # routes never reach _proxy() at all.
    resp_headers.append((b"x-robots-tag", b"noindex"))

    content_type = (upstream.headers.get("content-type") or "").lower()

    # PWA head-tag injection (Part 1c): the Streamlit shell is the ONLY
    # thing this proxy ever serves with content-type text/html - every
    # other proxied response (the /_stcore JS/CSS bundles, images, JSON
    # API calls) is some other type and falls straight through to the
    # streaming path below, completely untouched. Gated on content-type,
    # never on URL, per the brief: guessing by path (e.g. "/" or
    # "?ticker=") would silently miss a route this file doesn't know
    # about yet, where matching the actual header can't.
    #
    # The shell is a few KB (see Streamlit's static/index.html) - reading
    # it fully into memory here costs nothing, unlike buffering a large
    # asset or a long-lived /_stcore stream would.
    if content_type.startswith("text/html"):
        html_bytes = await upstream.aread()
        await upstream.aclose()
        html_bytes = _inject_pwa_head_tags(html_bytes, request)
        # aread() already transparently decompressed the body (httpx
        # decodes Content-Encoding for a normal .aread()/.content read,
        # unlike the raw passthrough in aiter_raw() below) - forwarding
        # the original Content-Encoding header here would tell the
        # browser to gunzip bytes that are no longer gzipped.
        html_headers = [(k, v) for k, v in resp_headers
                        if k.decode().lower() != "content-encoding"]
        html_headers.append((b"content-length", str(len(html_bytes)).encode()))
        response = HTMLResponse(html_bytes, status_code=upstream.status_code)
        response.raw_headers = html_headers
        return response

    # TASK 117 item 1 (Director-directed, 26 Dec 2026): the brief also
    # asked whether a client disconnecting on THIS side - while we're
    # still streaming Streamlit's response back to them, rather than
    # while we were reading their request body above - can also raise
    # a client-disconnect-shaped exception here (either in this body()
    # generator, or from the plain html_bytes = await upstream.aread()
    # + HTMLResponse(...) path above). Verified by reading this stack's
    # actual code (uvicorn 0.54's HttpToolsProtocol, starlette 1.7.0's
    # Response/StreamingResponse), not assumed:
    #   - uvicorn's own ASGI `send()` (httptools_impl.py) is a no-op
    #     ("if self.disconnected: return") once the client is gone - a
    #     disconnect during a plain Response's single send() call never
    #     raises anything into this function at all.
    #   - this app's own ASGI scope advertises "spec_version": "2.3"
    #     (below starlette's own >= (2, 4) cutoff for raising
    #     ClientDisconnect from StreamingResponse.__call__ on an
    #     OSError), so StreamingResponse instead runs stream_response()
    #     and listen_for_disconnect() as two tasks in one anyio task
    #     group; a disconnect makes listen_for_disconnect() return
    #     normally and cancel the OTHER task (this body() generator) -
    #     a plain, expected anyio cancellation of a task group's own
    #     making, not an unhandled exception, so it produces no
    #     "Exception in ASGI application" traceback either.
    # So, unlike the request-reading side above, no additional except
    # clause is needed here - this path is already silent on a
    # downstream disconnect with the libraries this app actually runs.
    # A genuine upstream failure (Streamlit itself erroring/dying
    # mid-response) raises a DIFFERENT, non-disconnect exception type
    # from aiter_raw() (e.g. an httpx.RemoteProtocolError) and is
    # correctly left to propagate with its full traceback - that is a
    # real bug, not a vanished client, and must not be swallowed.
    async def body():
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await upstream.aclose()

    response = StreamingResponse(body(), status_code=upstream.status_code)
    # raw_headers rather than a dict: a dict would collapse repeated
    # headers, and Set-Cookie legitimately repeats.
    response.raw_headers = resp_headers
    return response


_VIEWPORT_RE = re.compile(r'<meta\s+name="viewport"[^>]*/?>',
                          re.IGNORECASE | re.DOTALL)
# SEO Commit A (18 Sep 2026): matches the Streamlit shell's own static
# <title>Streamlit</title> so it can be swapped for a real one - see
# _plain_seo_tags_for_request/_inject_pwa_head_tags below.
_TITLE_RE = re.compile(r"<title>.*?</title>", re.IGNORECASE | re.DOTALL)


_SITE_DEFAULT_OG_TITLE = "StocksDeepDive — Value investing with every number shown"
_SITE_DEFAULT_OG_DESCRIPTION = (
    "Fair value, quality, and psychology for every stock — described "
    "calculations, not advice."
)
# Only these two proxied paths get a real per-ticker card (Part 39's own
# instruction text names exactly "research pages" and "deep-dive pages"
# for this treatment); every other proxied page - /scanner, /comparison,
# /portfolio, /tools, and research/deep-dive itself when no ticker is
# resolved - gets the site-default block below instead ("a site-default
# for everything else", same instruction).
_OG_TICKER_PATHS = {"/research", "/deep-dive"}


_RESEARCH_CARD_UNCOVERED_CONTEXT = {
    "covered": False, "company_name": None, "fair_value": None,
    "generated_at": None, "token": None,
}


def _research_card_context(ticker):
    """Everything /research's OG/share-card machinery needs for `ticker`,
    fetched once: is it HAND-COVERED, its hand-built Fair Value figure,
    its company name, compounder_data.json's own generated_at, and a
    short content `token` derived from exactly those rendered fields.

    Originally this was just (is_covered, fair_value) - the fix for a
    real defect (owner-reported, 25 Sep 2026): both _social_meta_tags_
    for_request() and _plain_seo_tags_for_request() used to read
    snapshot_store.public_view()["intrinsic_value"] - the AUTOMATED
    nightly-scan valuation - for /research exactly as they do for
    /deep-dive, keyed on ticker alone with no regard for which page was
    actually requested. So a hand-covered ticker's /research page
    advertised the automated model's fair value instead of Andrew's own
    hand-built one. fair_value here is the correct source instead:
    compounder_data.json's own hand-built Fair Value "DCF" figure - the
    SAME figure app.py's own _switch_get_iv() reads first (sections[
    "Fair Value"]["valuation_methods"][ticker]["dcf"]), before ITS OWN
    separate auto_compounder_engine fallback (irrelevant here - a
    research surface must never show the automated number, full stop,
    not even as a fallback).

    `covered` mirrors app.py's own page_research() ticker-resolution
    check EXACTLY (a raw key in compounder_data.json's own "tickers"
    dict - see that function's `if _qp_ticker and _qp_ticker in
    tickers` line): a ticker /research itself would silently drop and
    fall through to the shelf for (never rendering ANY per-ticker
    content) is never "covered" here either, so it never gets a
    per-ticker card - see each call site for why that's correct.

    `token` (follow-up, 25 Sep 2026, owner-reported): a short sha256
    prefix of exactly the fields render_research_ticker_card() draws
    (ticker/company_name/fair_value/generated_at). It changes precisely
    when a revision in compounder_data.json would change what the card
    renders, and nothing else - so it's used BOTH as the disk-cache key
    (via _og_read_or_render_content_keyed() - a revision can never be
    served from a stale cache entry, because the entry it would need is
    itself new) AND as a PATH segment in /og/research/{ticker}/{token}.png
    (a revision produces a genuinely new URL, which is what makes a
    social platform that has already cached the OLD url-as-shared
    re-fetch the image at all - see og_research_ticker_card_versioned()'s
    own docstring for the mechanics, including why this is a path
    segment and not the `?v=` query param an earlier version of this
    follow-up used). Before this, the disk cache alone was keyed on
    ticker only and refreshed once per calendar day regardless of
    content - a same-day revision could still serve the pre-revision
    PNG for up to ~24h, and even once that cache expired, the STABLE
    /og/research/{ticker}.png URL meant a platform that had already
    fetched and cached that exact URL for a previously-shared link would
    never re-fetch it at all, so the stale image could persist in a
    live share indefinitely - the same provenance error this whole
    commit exists to fix, just delayed rather than prevented.

    Reuses research_snapshot_render._load_research_data() and
    _company_name() (the exact same compounder_data.json/snapshot_store
    reads blog_render.py's own _covered_tickers() and research_
    snapshot_render.py itself already use) rather than a third copy of
    either - this FastAPI process can't import app.py itself (a
    Streamlit entrypoint - see research_snapshot_render.py's own module
    docstring for why), so the tiny "walk to the Fair Value dcf" piece
    below is duplicated from _switch_get_iv()'s hand-built branch by
    hand, same convention that module already documents for its own
    small duplicated pieces.

    Returns _RESEARCH_CARD_UNCOVERED_CONTEXT (covered=False, every other
    field None) when the ticker isn't hand-covered, compounder_data.json
    isn't available, or any lookup fails - never raises."""
    try:
        data = research_snapshot_render._load_research_data()
        if not data or ticker not in (data.get("tickers") or {}):
            return _RESEARCH_CARD_UNCOVERED_CONTEXT
        methods = ((data.get("sections") or {}).get("Fair Value") or {}).get("valuation_methods") or {}
        fair_value = (methods.get(ticker) or {}).get("dcf")
        if not isinstance(fair_value, (int, float)):
            fair_value = None
        generated_at = data.get("generated_at")
        company_name = research_snapshot_render._company_name(ticker)
        raw = f"{ticker}|{company_name or ''}|{fair_value if fair_value is not None else ''}|{generated_at or ''}"
        token = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10]
        return {
            "covered": True, "company_name": company_name, "fair_value": fair_value,
            "generated_at": generated_at, "token": token,
        }
    except Exception:
        return _RESEARCH_CARD_UNCOVERED_CONTEXT


def _social_meta_tags_for_request(request: Request, base_url: str) -> str:
    """Part 39 (13 Sep 2026): og:title / og:description / og:image /
    og:url / twitter:card for a PROXIED Streamlit page - the real gap
    this Part's own research confirmed: _proxy() has `request` in scope
    but never threaded it into the head-tag injector, so every one of
    these live app pages (unlike /blog and /s/<ticker>, which are
    server-rendered and already go through blog_render._head()) got NO
    page-specific head content at all before this change, just the
    generic PWA tags below. This function is the fix: called WITH the
    request, so it can actually tell "this is CPRT's /research page"
    from "this is /scanner" - see _OG_TICKER_PATHS above for exactly
    which paths get a real per-ticker card versus the site-default.

    Deliberately NOT the full blog_render._head() output (that would
    replace the Streamlit shell's own required tags, e.g. its own
    <title>/viewport - this only ever ADDS five tags into the existing
    shell, the same "splice into </head>" approach _inject_pwa_head_tags
    already uses for the PWA tags). Never raises: any lookup failure
    (bad query param, snapshot_store error) falls through to the site-
    default block rather than ever blocking the page itself from
    loading - a missing OG tag is invisible to the visitor actually
    using the app; only a shared LINK's preview would ever see it."""
    e = html.escape
    path = request.url.path.rstrip("/") or "/"
    ticker = (request.query_params.get("ticker") or "").strip().upper()

    title = _SITE_DEFAULT_OG_TITLE
    description = _SITE_DEFAULT_OG_DESCRIPTION
    image = f"{base_url}/og/default.png"
    canonical = f"{base_url}{request.url.path}"

    if path in _OG_TICKER_PATHS and ticker and _TICKER_RE.match(ticker):
        if path == "/research":
            # Hand-built figures only - see _research_card_context()'s
            # own docstring for the defect this fixes. A ticker that
            # ISN'T hand-covered gets no per-ticker card at all: title/
            # description/image/canonical all stay at the site-default
            # already set above, because page_research() itself shows no
            # per-ticker content for an uncovered ticker either (the
            # ?ticker= is silently dropped and the shelf renders
            # instead) - a ticker-specific card here would claim content
            # the real page doesn't have.
            ctx = _research_card_context(ticker)
            if ctx["covered"]:
                company_name = ctx["company_name"]
                title = (f"{ticker} — {company_name} | StocksDeepDive" if company_name
                         else f"{ticker} | StocksDeepDive")
                if ctx["fair_value"] is not None:
                    description = (
                        f"{company_name or ticker}: hand-covered Rational Compounder research "
                        f"— fair value ${ctx['fair_value']:,.2f} — every input shown, described "
                        "calculations, not advice."
                    )
                else:
                    description = (
                        f"{company_name or ticker}: hand-covered Rational Compounder research "
                        "— every input shown, described calculations, not advice."
                    )
                # Content-versioned (follow-up, 25 Sep 2026): the exact
                # URL a social platform will cache forever once crawled -
                # see og_research_ticker_card_versioned()'s own docstring
                # for why this MUST be the path-versioned URL directly,
                # not the unversioned path that merely redirects to it,
                # and why the token lives in the PATH rather than a `?v=`
                # query string.
                image = f"{base_url}/og/research/{ticker}/{ctx['token']}.png"
                canonical = f"{base_url}{path}?ticker={ticker}"
        else:
            try:
                snap = snapshot_store.get_snapshot(ticker)
            except Exception:
                snap = None
            if snap:
                try:
                    pub = snapshot_store.public_view(snap.get("data") or {})
                    company_name = pub.get("company_name")
                    title = (f"{ticker} — {company_name} | StocksDeepDive" if company_name
                             else f"{ticker} | StocksDeepDive")
                    _bits = []
                    if isinstance(pub.get("intrinsic_value"), (int, float)):
                        _bits.append(f"fair value ${pub['intrinsic_value']:,.2f}")
                    if pub.get("valuation_label"):
                        _bits.append(str(pub["valuation_label"]).lower())
                    if isinstance(pub.get("quality"), (int, float)):
                        _bits.append(f"quality {pub['quality']:.0f}")
                    description = (
                        (f"{company_name or ticker}: " + ", ".join(_bits) + " — every input "
                         "shown, described calculations, not advice.")
                        if _bits else
                        f"{company_name or ticker}: every input shown, described calculations, not advice."
                    )
                    image = f"{base_url}/og/{ticker}.png"
                    canonical = f"{base_url}{path}?ticker={ticker}"
                except Exception:
                    pass  # snapshot found but malformed - falls through with the site-default already set above

    return "\n".join([
        f'<meta property="og:title" content="{e(title)}">',
        f'<meta property="og:description" content="{e(description)}">',
        f'<meta property="og:image" content="{e(image)}">',
        f'<meta property="og:url" content="{e(canonical)}">',
        '<meta name="twitter:card" content="summary_large_image">',
        f'<meta name="twitter:title" content="{e(title)}">',
        f'<meta name="twitter:description" content="{e(description)}">',
        f'<meta name="twitter:image" content="{e(image)}">',
    ])


# SEO Commit A (18 Sep 2026, mocks/tool_landing_seo_mock.html's own head-
# fix note + next_task.md): a crawler or a browser tab hitting any
# proxied Streamlit shell page - /portfolio (no curated landing at all),
# /tools (no curated landing until its own SEO commit ships), or any
# curated tool path the instant a query param like ?ticker= sends it
# through to Streamlit anyway (see tool_landing() above) - got
# Streamlit's own static <title>Streamlit</title> with no meta
# description and no canonical link at all. _social_meta_tags_for_request
# above (Part 39) already covers the OG/Twitter share-card tags for these
# same pages; this is the same gap for the plain tags that matter for the
# browser tab and, on the rare page that IS indexable, organic search.
_SITE_DEFAULT_TITLE = "StocksDeepDive — Stock scanner, intrinsic value & money tools"
_SITE_DEFAULT_DESCRIPTION = (
    "Scan stocks by intrinsic value and quality, deep-dive any ticker, and "
    "use free money tools for budget, super, debt recycling and property — "
    "described calculations, not advice."
)
# Per-path <title> for a proxied Streamlit shell page with no ticker
# resolved - the task-listed paths only ("if cheap"); everything else
# (including /portfolio) gets the one default above. Deliberately
# independent of blog_render.TOOL_PAGES's own titles - those pages don't
# reach this code at all for a bare visit (tool_landing() above renders
# them as real HTML first), this dict only ever fires once a query param
# forces the SAME path through to the live Streamlit shell, or for a path
# with no curated landing at all.
_PATH_TITLES = {
    "/deep-dive": "Deep Dive — StocksDeepDive",
    "/scanner": "Scanner — StocksDeepDive",
    "/tools": "Money Tools — StocksDeepDive",
    "/portfolio": "Portfolio — StocksDeepDive",
    "/research": "Rational Compounder Research — StocksDeepDive",
}


def _plain_seo_tags_for_request(request: Request, base_url: str) -> dict:
    """Resolves the real <title> text plus a ready-made <meta
    name="description">/<link rel="canonical"> block for a PROXIED
    Streamlit shell page - see the module comment just above for which
    pages actually reach this.

    Deliberately a SEPARATE lookup from _social_meta_tags_for_request
    above, not a shared refactor of it - that OG/Twitter card machinery
    is already live and verified (Part 39, "reuse the OG-card machinery's
    default" is this task's own instruction); duplicating its ~15-line
    per-ticker snapshot lookup here costs nothing and means this new code
    can never change what that one already outputs. Same fail-open
    convention: any lookup failure just falls through to the site-default
    title/description already set below - a missing/wrong <title> is
    invisible to the visitor actually using the app."""
    path = request.url.path.rstrip("/") or "/"
    ticker = (request.query_params.get("ticker") or "").strip().upper()

    title = _PATH_TITLES.get(path, _SITE_DEFAULT_TITLE)
    description = _SITE_DEFAULT_DESCRIPTION
    canonical = f"{base_url}{request.url.path}"

    if path in _OG_TICKER_PATHS and ticker and _TICKER_RE.match(ticker):
        if path == "/research":
            # Same fix, same reasoning as _social_meta_tags_for_
            # request()'s own /research branch just above in this file -
            # see _research_card_context()'s docstring. Deliberately a
            # SEPARATE call, not shared with that function's own tag
            # building (this module's own standing convention - see this
            # function's own docstring for why) - though both now call
            # the same underlying _research_card_context() rather than
            # each re-deriving covered/company_name/fair_value by hand.
            ctx = _research_card_context(ticker)
            if ctx["covered"]:
                company_name = ctx["company_name"]
                title = (f"{ticker} — {company_name} | StocksDeepDive" if company_name
                         else f"{ticker} | StocksDeepDive")
                if ctx["fair_value"] is not None:
                    description = (
                        f"{company_name or ticker}: hand-covered Rational Compounder research "
                        f"— fair value ${ctx['fair_value']:,.2f} — every input shown, described "
                        "calculations, not advice."
                    )
                else:
                    description = (
                        f"{company_name or ticker}: hand-covered Rational Compounder research "
                        "— every input shown, described calculations, not advice."
                    )
                canonical = f"{base_url}{path}?ticker={ticker}"
        else:
            try:
                snap = snapshot_store.get_snapshot(ticker)
            except Exception:
                snap = None
            if snap:
                try:
                    pub = snapshot_store.public_view(snap.get("data") or {})
                    company_name = pub.get("company_name")
                    title = (f"{ticker} — {company_name} | StocksDeepDive" if company_name
                             else f"{ticker} | StocksDeepDive")
                    _bits = []
                    if isinstance(pub.get("intrinsic_value"), (int, float)):
                        _bits.append(f"fair value ${pub['intrinsic_value']:,.2f}")
                    if pub.get("valuation_label"):
                        _bits.append(str(pub["valuation_label"]).lower())
                    if isinstance(pub.get("quality"), (int, float)):
                        _bits.append(f"quality {pub['quality']:.0f}")
                    description = (
                        (f"{company_name or ticker}: " + ", ".join(_bits) + " — every input "
                         "shown, described calculations, not advice.")
                        if _bits else
                        f"{company_name or ticker}: every input shown, described calculations, not advice."
                    )
                    canonical = f"{base_url}{path}?ticker={ticker}"
                except Exception:
                    pass  # snapshot found but malformed - falls through with the site-default already set above

    e = html.escape
    return {
        "title": title,
        "meta": (
            f'<meta name="description" content="{e(description)}">\n'
            f'<link rel="canonical" href="{e(canonical)}">'
        ),
    }


def _inject_pwa_head_tags(html_bytes: bytes, request: Request = None) -> bytes:
    """Insert the manifest/icon/PWA meta tags and the service-worker
    registration snippet into the proxied Streamlit shell's own <head>,
    and add viewport-fit=cover to its existing viewport tag so the
    safe-area padding in app.py's top bar means something in standalone
    (installed) mode. blog_render.PWA_HEAD_TAGS is the SAME constant the
    server-rendered pages use (see blog_render._head()) - one source for
    both injection points, so they can't drift apart.

    `request` (Part 39, 13 Sep 2026): when given, also splices in the
    real OG/Twitter social-card tags via _social_meta_tags_for_request()
    above - optional (default None) purely so any other/future caller of
    this function that doesn't have a request handy still gets the PWA
    tags exactly as before; _proxy() (this function's only real caller)
    always passes one.

    Never raises on unexpected shell markup: a decode failure or a
    missing </head> just returns the original bytes untouched rather than
    risking a mangled page - a missing PWA tag is a MUCH smaller problem
    than a broken app shell."""
    try:
        text = html_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return html_bytes

    def _add_viewport_fit(match):
        tag = match.group(0)
        if "viewport-fit" in tag:
            return tag
        return re.sub(r'content="([^"]*)"', r'content="\1, viewport-fit=cover"',
                      tag, count=1)

    text = _VIEWPORT_RE.sub(_add_viewport_fit, text, count=1)

    _extra_tags = blog_render.PWA_HEAD_TAGS
    if request is not None:
        try:
            _social = _social_meta_tags_for_request(request, _base_url(request))
            _extra_tags = _social + "\n" + _extra_tags
        except Exception:
            log.exception("social meta tag injection failed for %s - PWA tags only", request.url.path)
        # SEO Commit A (18 Sep 2026): real <title> + <meta name="description">
        # + <link rel="canonical"> - see _plain_seo_tags_for_request's own
        # docstring. Swapped in ADDITION to (never instead of) the OG/Twitter
        # tags above; a failure here only costs a real page title, never the
        # page itself, so it's caught the same way.
        try:
            _seo = _plain_seo_tags_for_request(request, _base_url(request))
            text = _TITLE_RE.sub(
                lambda _m, _t=_seo["title"]: f"<title>{html.escape(_t)}</title>",
                text, count=1,
            )
            _extra_tags = _seo["meta"] + "\n" + _extra_tags
        except Exception:
            log.exception("plain SEO tag injection failed for %s - title/meta/canonical skipped", request.url.path)

    if "</head>" in text:
        text = text.replace("</head>", _extra_tags + "\n</head>", 1)
    return text.encode("utf-8")


# Push 3 hardening (30 Sep 2026, owner-directed): common automated-scan
# probe paths - never real routes on this site - used to fall through
# catch_all() into the Streamlit proxy (a wasted round trip to the
# subprocess, and a 200/whatever-the-SPA-shell-returns instead of an
# honest 404) every time a bot requests them, which happens constantly
# on any public site. Matched case-insensitively, with or without a
# leading path (".git" and "app/.git" both match, "wp-admin/setup.php"
# and "wp-login.php" both match). Checked before the proxy call so
# these never reach the Streamlit subprocess at all.
_PROBE_PATH_RE = re.compile(r"^(.*/)?(\.env|\.git|wp-admin|wp-login\.php)", re.IGNORECASE)


@app.api_route("/{path:path}", include_in_schema=False,
               methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD",
                        "OPTIONS"])
async def catch_all(path: str, request: Request):
    if _PROBE_PATH_RE.match(path):
        return PlainTextResponse("Not Found", status_code=404)
    return await _proxy(request)


# -----------------------------------
# WEBSOCKET PROXY  (/_stcore/stream - the app's entire lifeline)
# -----------------------------------

def _ws_connect():
    """websockets moved its client between versions; support both so a
    routine `pip install -U` can't break the site."""
    try:
        from websockets.asyncio.client import connect  # websockets >= 13
        return connect, "additional_headers"
    except Exception:
        from websockets.legacy.client import connect  # websockets < 13
        return connect, "extra_headers"


@app.websocket("/{path:path}")
async def ws_proxy(ws: WebSocket, path: str):
    connect, header_kw = _ws_connect()

    headers = {}
    for k, v in ws.scope.get("headers", []):
        key = k.decode().lower()
        # Host and Origin are forwarded deliberately: Streamlit accepts a
        # websocket when Origin matches Host, and the browser's real pair
        # matches. The handshake-specific headers are rebuilt by the client
        # library and must not be copied.
        if key in HOP_BY_HOP or key.startswith("sec-websocket") or key == "host":
            continue
        headers[k.decode()] = v.decode()

    query = ws.scope.get("query_string", b"").decode()
    public_host = None
    for k, v in ws.scope.get("headers", []):
        if k.decode().lower() == "host":
            public_host = v.decode()
            break
    # Keep the public host in the URI (so the upstream Host header is the
    # browser's), but point the actual TCP connection at loopback.
    uri = f"ws://{public_host or STREAMLIT_HOST}/{path}" + (f"?{query}" if query else "")
    subprotocols = ws.scope.get("subprotocols") or []

    kwargs = {
        header_kw: headers,
        "host": STREAMLIT_HOST,
        "port": STREAMLIT_PORT,
        "open_timeout": 20,
        "max_size": None,
        "ping_interval": 20,
        "ping_timeout": 60,
    }
    if subprotocols:
        kwargs["subprotocols"] = subprotocols

    try:
        upstream = await connect(uri, **kwargs)
    except TypeError:
        # Older/newer signature without host/port overrides - fall back to
        # addressing loopback directly.
        kwargs.pop("host", None)
        kwargs.pop("port", None)
        uri = f"ws://{STREAMLIT_HOST}:{STREAMLIT_PORT}/{path}" + (
            f"?{query}" if query else "")
        upstream = await connect(uri, **kwargs)
    except Exception as exc:
        log.warning("websocket upstream refused (%s): %s", path, exc)
        await ws.close(code=1013)  # try again later
        return

    negotiated = getattr(upstream, "subprotocol", None)
    await ws.accept(subprotocol=negotiated)

    async def browser_to_app():
        try:
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                if msg.get("text") is not None:
                    await upstream.send(msg["text"])
                elif msg.get("bytes") is not None:
                    await upstream.send(msg["bytes"])
        except Exception:
            pass
        finally:
            with suppress(Exception):
                await upstream.close()

    async def app_to_browser():
        try:
            async for message in upstream:
                if isinstance(message, bytes):
                    await ws.send_bytes(message)
                else:
                    await ws.send_text(message)
        except Exception:
            pass
        finally:
            with suppress(Exception):
                await ws.close()

    # Audit fix 4.4: asyncio.gather() joins both directions, but if one
    # side finishes (its finally block above closes the shared ws/upstream
    # resource) while the OTHER side is blocked on a stale/unresponsive
    # connection (closed laptop, dead network) rather than a clean
    # disconnect event, closing the resource from this side doesn't
    # reliably unblock a read that's stuck at the transport level - gather
    # then just waits forever for a task that will never finish, and this
    # accumulates over the normal churn of Streamlit session recycling.
    # asyncio.wait(..., FIRST_COMPLETED) + explicit cancellation of
    # whichever task is still pending is the standard bidirectional-proxy
    # fix: once either direction ends for any reason, the other is force-
    # cancelled rather than trusted to notice on its own.
    task_b2a = asyncio.create_task(browser_to_app())
    task_a2b = asyncio.create_task(app_to_browser())
    _, pending = await asyncio.wait(
        {task_b2a, task_a2b}, return_when=asyncio.FIRST_COMPLETED)
    for t in pending:
        t.cancel()
        with suppress(Exception):
            await t


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="info",
                ws_max_size=None, timeout_keep_alive=65,
                # Railway terminates TLS in front of us and passes the real
                # scheme/IP in X-Forwarded-*.
                proxy_headers=True, forwarded_allow_ips="*",
                # Audit fix A4 / Fable finding S3 (10 Oct 2026): uvicorn's
                # own access log would otherwise log every request's full
                # raw path INCLUDING its query string (e.g. a direct
                # "GET /?admin=..." before _proxy() even runs) - disabled
                # entirely, same rationale as the httpx logger change
                # just above (logging.getLogger("httpx").setLevel(...)).
                access_log=False)
