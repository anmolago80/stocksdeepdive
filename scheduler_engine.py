"""
scheduler_engine.py

A tiny in-process scheduler for the background jobs this site needs:

  1. NIGHTLY universe scans   -> nightly_scan.run_universe_scan(...)
  2. WEEKLY watchlist digest  -> weekly_brief_engine.run_weekly_brief()
                                 (AI-readiness roadmap Phase 8: the same
                                 Sunday send slot digest_engine.py always
                                 used, now sent by weekly_brief_engine.py
                                 instead - see that module's own docstring
                                 for why it's a new module rather than an
                                 edit to digest_engine.py, which stays
                                 untouched and unused by the live schedule)
  3. NIGHTLY portfolio watchdog -> portfolio_watchdog_engine.run_nightly_watchdog()
  4. WEEKLY earnings-calendar refresh -> results_engine.refresh_earnings_calendar()
                                 (Services batch, Part 4: results-day
                                 re-analysis. Separate weekday/hour from
                                 the digest so the two weekly jobs don't
                                 compete for the same lock window.)
  5. NIGHTLY results-day check -> results_engine.check_results_day()
                                 (Services batch, Part 4 - runs every
                                 night as part of _run_nightly() below,
                                 same as the alert checks; cheap even on
                                 nights nothing reported.)
  6. NIGHTLY off-site DB backup -> db_backup_engine.run_nightly_backup()
                                 (Mega-batch Part 10 - a consistent,
                                 gzipped copy of stocksdeepdive.db
                                 emailed to the owner via the existing
                                 Mailgun path. Scheduled after both the
                                 nightly scan AND the watchdog hour -
                                 see BACKUP_UTC_HOUR below - so it's
                                 backing up a night's data that's
                                 already fully settled, not racing it.)
  7. NIGHTLY volume monitor    -> volume_monitor.run_nightly_check()
                                 (Mega-batch Part 16 - checks the
                                 Volume's used/total bytes, monthly
                                 email alert at >=80% used, then runs
                                 bounded retention pruning. Its own hour
                                 (VOLUME_CHECK_UTC_HOUR), its own lock -
                                 see that constant's own docstring.)
  8. TWICE-DAILY quote sampler -> quote_recorder.run_asx_recorder()/
                                 run_us_recorder() (Trading Cost tab,
                                 Commit 1 - one real bid/ask quote per
                                 ticker per day, sampled while each
                                 market is genuinely open. The ONE job
                                 in this file that fires by LOCAL market
                                 time, not a UTC hour - see quote_
                                 recorder.is_due_now()'s own docstring
                                 for why every other job's UTC-hour
                                 check can't express that. Runs
                                 regardless of ENABLE_TRADING_COST; its
                                 own retention prune runs alongside the
                                 volume monitor above, in _run_volume_
                                 check().)

WHY IN-PROCESS, NOT A SEPARATE RAILWAY CRON SERVICE: Railway volumes
attach to exactly ONE service, and the web app needs the volume (for the
scan results, watchlists, and compounder data). Running the jobs on a
daemon thread inside the web process means one service, one volume, zero
coordination - the trade-off being that jobs only run while the web
service is up (which, on Railway, is all the time).

Started once per server process from app.py via st.cache_resource. All
work is wrapped in try/except - a failed scan or send logs and waits for
the next window, it never takes the site down. A state file on the data
dir records last-run dates so a redeploy mid-evening doesn't double-run.

CONFIG (Railway environment variables, all optional):
  SCHEDULER_ENABLED      - "false" disables everything (default: enabled).
  NIGHTLY_UNIVERSES      - comma-separated "name" or "name:cadence" items
                           (Fix 8b, AI fixes round 2, 2026-08-31) - these
                           are the universes pre-scanned overnight. A
                           plain "name" (no colon) defaults to cadence
                           "daily", for back-compat with every value this
                           variable has ever held before this fix.
                           cadence is one of:
                             daily          - due whenever its saved scan
                                              is >20h old (as before).
                             weekly         - due whenever its saved scan
                                              is >6 days old, on whatever
                                              night that falls.
                             mon/tue/wed/thu/fri/sat/sun - due (>6 days
                                              old) ONLY on that UTC
                                              weekday - this is what
                                              actually spreads several
                                              large weekly universes
                                              across separate nights
                                              instead of letting them all
                                              go stale together and pile
                                              onto one. See
                                              _universes_needing_scan()'s
                                              own docstring.
                           Include "imported" to also work through the
                           TradingView CSV import queue (screen_import_
                           store.py) - it always runs last, after every
                           real index universe due that night, regardless
                           of where it sits in this list. Defaults to
                           _DEFAULT_NIGHTLY_UNIVERSES below - the round 2
                           instruction doc's own recommended cadence line
                           (daily: ASX 200/S&P 500/Nasdaq 100/Russell 2000/
                           ASX 300/ASX All Technology; one large weekly
                           universe per weekday Mon-Fri: All Ordinaries/
                           S&P 400 MidCap/Small Caps (S&P 600)/Russell
                           1000) - set as the code default so
                           broader coverage works without the owner
                           needing to touch Railway at all; still
                           override-able there if the first live run's
                           actual per-universe minutes (see 8b's own
                           verify step) says the split needs adjusting.
                           Derived universes (ASX Small Ordinaries/ASX
                           100/ASX 50/S&P 1500) are NOT listed here and
                           need no scan slot of their own - Fix 8c below
                           builds their scan tables/snapshots by
                           filtering an already-scanned parent universe.
  NIGHTLY_SCAN_UTC_HOUR  - default 20 (= 6am Brisbane).
  DIGEST_UTC_WEEKDAY     - default 6 = Sunday (so ~7am Monday Brisbane).
  DIGEST_UTC_HOUR        - default 21.
  WATCHDOG_UTC_HOUR      - default 22. AI-readiness roadmap Phase 5: the
                           Portfolio AI watchdog (portfolio_watchdog_engine.
                           py) - runs nightly (every day, unlike the
                           weekly digest), scheduled after the nightly
                           scan hour so that night's scan data is fresh
                           when the watchdog reads it.
  EARNINGS_REFRESH_UTC_WEEKDAY - default 2 = Wednesday. Services batch
                           Part 4: which day the earnings-calendar
                           refresh runs - deliberately not the same day
                           as the weekly digest (Sunday), so the two
                           weekly jobs never compete for the same lock.
  EARNINGS_REFRESH_UTC_HOUR    - default 19 (before the nightly scan
                           hour, so a ticker whose earnings date changed
                           this week is picked up before that night's
                           results-day check runs).
  BACKUP_UTC_HOUR        - default 23 (Mega-batch Part 10) - after both
                           the nightly scan hour (20) and the watchdog
                           hour (22), so the backup captures a night
                           that's already fully done, not a half-
                           finished one.
  VOLUME_CHECK_UTC_HOUR  - default 23 (Mega-batch Part 16) - same hour
                           as the backup (its own separate job lock, so
                           the two don't collide); a disk-usage check +
                           retention prune doesn't need to run before or
                           after the backup specifically, just once
                           nightly after the day's writes have settled.
"""

import json
import logging
import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone

# URGENT Commit 4 (27 Sep 2026, owner-reported): every guarded import
# below used to fail with NO log line at all - a broken module quietly
# set its name to None forever, and the only symptom was whatever
# feature depends on it going dark (e.g. both nightly retention prunes
# stopping - see the quote_recorder.py case that prompted this). This
# helper is called from each guarded import's `except` clause instead:
# it prints one clear line (this runs at process import time, before
# any job's own log=print callable exists, so plain print() is the
# right tool, same as this module's own top-level code elsewhere) AND
# records the failure via source_health_store, keyed "module import:
# <name>", so it survives past the startup log and is queryable the
# same way every other tracked source is (source_health_store.get()).
# Fail-open is UNCHANGED - the caller still sets its module name to
# None either way; this only adds visibility, never a behaviour change.
def _log_guarded_import_failure(module_name, exc):
    print(f"[scheduler] optional module '{module_name}' failed to import "
          f"({exc}) - continuing without it")
    try:
        import source_health_store
        source_health_store.record_failure(
            f"module import: {module_name}",
            {"import": {"ok": False, "detail": str(exc)}},
            str(exc),
        )
    except Exception as _health_exc:
        print(f"[scheduler] also failed to record '{module_name}' import "
              f"failure via source_health_store ({_health_exc})")


# Mega-batch Part 35.1: NIGHTLY JOBS table on the new owner Admin
# Dashboard - see _record_job() below for how each job's ok/warn/error
# result and duration are captured, and admin_metrics_store.py's own
# docstring for the rest of the site-pulse design.
try:
    import admin_metrics_store
except Exception as _e:
    admin_metrics_store = None
    _log_guarded_import_failure("admin_metrics_store", _e)

# TASK 134 (Director-directed, owner-approved, 31 Dec 2026) - same
# guarded-import shape as admin_metrics_store above; check_and_alert_
# job_health() below already treats a missing module defensively
# (owner_alerts_store.add_alert() itself never raises), but a plain
# AttributeError on `None.alert_job_failure` would still be worse
# than this guard - never actually expected to fire in production.
try:
    import owner_alerts_store
except Exception as _e:
    owner_alerts_store = None
    _log_guarded_import_failure("owner_alerts_store", _e)

# Admin Dashboard Analytics Commit 4 prep (26 Sep 2026): visitor_classify's
# own in-memory DNS-verification cache needs a periodic sweep of expired
# entries (see visitor_classify.sweep_expired_dns_cache()'s own docstring)
# - same guarded-import shape as admin_metrics_store above, wired into
# _run_volume_check() below, same nightly slot as every other prune there.
try:
    import visitor_classify
except Exception as _e:
    visitor_classify = None
    _log_guarded_import_failure("visitor_classify", _e)

# Mega-batch Part 36: the newsletter list's own nightly retention prune
# (newsletter_store.prune_stale_unconfirmed) - same guarded-import shape
# as admin_metrics_store above, wired into _run_volume_check() below.
try:
    import newsletter_store
except Exception as _e:
    newsletter_store = None
    _log_guarded_import_failure("newsletter_store", _e)

# Trading Cost tab, Commit 1: imported at module level (not deferred
# inside a _run_* function like the other job modules) because _loop()
# below calls quote_recorder.is_due_now() on EVERY 60s tick, not once a
# day - that's a pure, cheap function with no network I/O of its own
# (importing the module itself doesn't touch yfinance's network layer,
# only `import`s the package), so there's no "don't slow every tick"
# cost to defer here. Same guarded-import shape as admin_metrics_store/
# newsletter_store above either way, so a broken quote_recorder.py can
# never take the whole scheduler down.
try:
    import quote_recorder
except Exception as _e:
    quote_recorder = None
    _log_guarded_import_failure("quote_recorder", _e)

# Top 100 Commit 2 (25 Sep 2026, owner-reported): imported at module
# level, same reasoning as quote_recorder above - _loop() needs to
# cheaply check top100_store.get_batch_state() on every 60s tick (not
# once a day) to know whether the hourly poll block below has anything
# to do at all; a pure sqlite read, no network I/O, so no "don't slow
# every tick" cost to defer here.
try:
    import top100_store
except Exception as _e:
    top100_store = None
    _log_guarded_import_failure("top100_store", _e)


def _data_dir():
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


STATE_PATH = os.path.join(_data_dir(), "scheduler_state.json")
_CHECK_EVERY_SECONDS = 60

# 18 Sep 2026 boot-time + retry fix: shared retry-cap for the daily jobs
# (backup, watchdog) that now persist their "done for today" guard only
# after a successful run - see the backup/watchdog blocks in _loop()
# below. Smaller than the nightly scan's own 3-attempt budget (that one
# covers an entire multi-universe scan that can genuinely take hours;
# these are single, fast, all-or-nothing jobs) - 2 is enough for "try
# again once" without letting a persistently broken night (e.g. Mailgun
# down for the backup job) hammer the lock every tick until midnight.
_DAILY_JOB_RETRY_CAP = 2


def _load_state():
    try:
        with open(STATE_PATH) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_state(state):
    try:
        tmp = STATE_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(state, f)
        os.replace(tmp, STATE_PATH)
    except OSError:
        pass


def _mark_job_started(job_name, key, now, **extra):
    """TASK 110 (Director-directed, urgent, 24 Dec 2026): records that
    `job_name`'s current attempt, for `key` (a scan_day or checkpoint
    string - whatever that job's own completion marker is keyed by),
    began at `now` - cleared only by _clear_job_started() once the job
    actually finishes without raising. A process killed mid-job leaves
    this set with nothing to clear it, which is exactly the signal
    interrupted_jobs_banner_items() and (for "nightly" specifically)
    _nightly_tail_due() read back to detect an interrupted run that
    hasn't been resumed yet."""
    state = _load_state()
    started = state.get("job_started_at") or {}
    started[job_name] = {"key": key, "at": now.isoformat(), **extra}
    state["job_started_at"] = started
    _save_state(state)


def _clear_job_started(job_name):
    """Pairs with _mark_job_started() - called once a job's own
    completion marker is persisted (the same success-only moment every
    _run_*_job_if_due() already marks last_X_date/X_pending_for), so a
    job that actually finished never shows as 'interrupted'."""
    state = _load_state()
    started = state.get("job_started_at") or {}
    if job_name in started:
        started.pop(job_name, None)
        state["job_started_at"] = started
        _save_state(state)


def _job_lock_is_live(job_name):
    """True if `job_name`'s lock is currently held by a holder whose
    heartbeat is still fresh (i.e. a job that's genuinely running right
    now) - the SAME staleness rule _acquire_job_lock() itself uses, but
    read-only: never creates, reclaims, or deletes the lock file. Used
    by interrupted_jobs_banner_items() and queue_top100_job_now() to
    tell "actively running" apart from "stuck" without any side effect
    on the lock itself."""
    path = _lock_path(job_name)
    if not os.path.exists(path):
        return False
    payload = _read_lock_payload(path)
    if payload is None:
        try:
            mtime_age = time.time() - os.path.getmtime(path)
        except OSError:
            return False
        return mtime_age <= _JOB_LOCK_HEARTBEAT_STALE_SECONDS
    age = time.time() - float(payload["heartbeat"])
    holder_boot_id = payload.get("boot_id")
    if age > _JOB_LOCK_HEARTBEAT_STALE_SECONDS:
        return False
    if holder_boot_id != _BOOT_ID and age > _JOB_LOCK_FOREIGN_BOOT_STALE_SECONDS:
        return False
    return True


# URGENT Commit 1 (27 Sep 2026, owner-reported): the rate-limit circuit
# breaker's own cool-down (see nightly_scan.RateLimitCircuitBreaker's
# own docstring for what trips it, and _run_nightly()'s per-universe
# loop for where it's caught). 45 minutes: long enough for a Yahoo IP-
# level throttle - the 01:20:35 UTC 27 Sep incident this fixes ground
# for HOURS instead, because nothing ever stopped retrying into it -
# to clear on its own; short enough that one genuine throttle doesn't
# cost the rest of the night's scans.
RATE_LIMIT_COOLDOWN_MINUTES = 45


def _rate_limit_cooldown_status(state, now):
    """(is_active, until_iso_or_None) - whether the rate-limit circuit
    breaker's cool-down (state["rate_limit_cooldown_until"], set by
    _record_rate_limit_cooldown() below) is still in effect at `now`.
    Fail-open on a missing/malformed timestamp - a corrupt or absent
    cool-down record must never itself block scanning; it just reads
    as "not active", same as never having tripped at all."""
    until_str = state.get("rate_limit_cooldown_until")
    if not until_str:
        return False, None
    try:
        until = datetime.fromisoformat(until_str)
    except ValueError:
        return False, None
    return (now < until), until_str


def _record_rate_limit_cooldown(log):
    """Persists a RATE_LIMIT_COOLDOWN_MINUTES cool-down starting now.
    Every scan attempt below - the regular due-scan block AND the
    catch-up block, every tick, in this process or a freshly restarted
    one (this lives in scheduler_state.json on the Railway Volume, same
    as scan_attempts) - checks _rate_limit_cooldown_status() before
    doing anything else and skips with a log line instead of starting
    while it's active. Never counts against scan_attempts' own 3/day
    budget - a skip is not an attempt."""
    until = datetime.now(timezone.utc) + timedelta(minutes=RATE_LIMIT_COOLDOWN_MINUTES)
    state = _load_state()
    state["rate_limit_cooldown_until"] = until.isoformat()
    _save_state(state)
    log(f"[scheduler] rate-limit cool-down recorded until {until.isoformat()} "
        f"({RATE_LIMIT_COOLDOWN_MINUTES} minutes) - no scan attempt will start "
        f"before then")


# Audit fixes Commit 2 (30 Sep 2026, owner-directed): per-universe catch-
# up backoff. Problem A: a universe exempt from the 3/day scan_attempts
# cap because NOTHING is servable for it right now (URGENT COMMIT 2's own
# uncapped-catch-up exemption - see the catch-up block's own comment) had
# no backoff at all - if its scan fails FAST (scrape down, "no tickers
# resolved", the completeness guard), it re-enters eligible on literally
# the NEXT 60-second tick, for the full CATCHUP_WINDOW_HOURS, re-running
# the WHOLE _run_nightly (market-cap ranking refresh, reprice of every
# real universe, derived rebuilds) every tick for up to 6 hours over one
# universe that was never going to succeed that fast anyway.
CATCHUP_BACKOFF_BASE_MINUTES = 5
CATCHUP_BACKOFF_FAST_FAILURE_SECONDS = 60


def _catchup_backoff_delay_minutes(count):
    """5 -> 15 -> 45 -> 135 minutes (CATCHUP_BACKOFF_BASE_MINUTES *
    3**(count-1)), capped at the full catch-up window - a universe that
    keeps failing fast still gets one more eligible attempt per
    remaining catch-up window, never permanently locked out for the
    night."""
    return min(
        CATCHUP_BACKOFF_BASE_MINUTES * (3 ** max(count - 1, 0)),
        CATCHUP_WINDOW_HOURS * 60,
    )


def _catchup_backoff_eligible(universe, state, now, log=print):
    """True if `universe` may be attempted again right now, per its own
    catchup_failures record in `state` (scheduler_state.json) - False,
    with a "[scheduler] catch-up backoff: <universe> attempt n, next
    eligible in Xm" log line, if a backoff window from its last recorded
    FAST failure is still in effect. A universe with no record (never
    failed fast, or already cleared by a success - see _record_catchup_
    outcome() below) is always eligible."""
    failures = (state.get("catchup_failures") or {}).get(universe)
    if not failures:
        return True
    try:
        last_attempt = datetime.fromisoformat(failures["last_attempt"])
    except (KeyError, ValueError, TypeError):
        return True
    count = failures.get("count", 1)
    delay_minutes = _catchup_backoff_delay_minutes(count)
    next_eligible = last_attempt + timedelta(minutes=delay_minutes)
    if now < next_eligible:
        remaining_minutes = (next_eligible - now).total_seconds() / 60.0
        log(f"[scheduler] catch-up backoff: {universe} attempt {count}, "
            f"next eligible in {remaining_minutes:.0f}m")
        return False
    return True


def _record_catchup_outcome(universe, succeeded, elapsed_seconds, state):
    """Updates `state["catchup_failures"]` (mutated in place - the
    caller is responsible for _save_state()) for one universe right
    after a scan attempt, due-scan or catch-up alike - "cleared on the
    first successful save" applies regardless of which block triggered
    the attempt, and a fast failure during a REGULAR due-scan is exactly
    as informative for tonight's later catch-up eligibility as one during
    catch-up itself. A FAST failure (run_universe_scan/run_imported_scan
    returned falsy in under CATCHUP_BACKOFF_FAST_FAILURE_SECONDS)
    increments the count and resets last_attempt to now; a success
    clears the record entirely; a SLOW failure (took a real amount of
    time - a genuine partial attempt that ran out of tickers or hit some
    other real problem, not an instant "nothing servable" bounce) is
    left untouched, since it isn't the failure mode this backoff exists
    to slow down."""
    failures = state.setdefault("catchup_failures", {})
    if succeeded:
        failures.pop(universe, None)
        return
    if elapsed_seconds >= CATCHUP_BACKOFF_FAST_FAILURE_SECONDS:
        return
    prior = failures.get(universe) or {"count": 0}
    failures[universe] = {
        "count": prior.get("count", 0) + 1,
        "last_attempt": datetime.now(timezone.utc).isoformat(),
    }


# Fix 8b, AI fixes round 2 (2026-08-31): the round 2 instruction doc's
# own recommended default cadence line, set as the code default so
# broader coverage works out of the box without the owner touching
# Railway - see NIGHTLY_UNIVERSES' own docstring above for what each
# cadence means. Daily: the six smaller/higher-priority universes.
# One large weekly universe per weekday Mon-Thu, spreading them across
# separate nights rather than piling onto one.
#
# 9 Sep 2026 (owner-reported bug): Dow Jones 30 swapped out for Russell
# 2000, daily. fetch_dow30()'s Wikipedia scrape (added in this same Fix
# 8a/8b batch, flagged even then as never live-verified) turned out to
# never resolve any tickers in production - the current Wikipedia page
# for the Dow no longer carries a "Components" table matching the shape
# the scraper looks for, so this universe never got a first successful
# nightly scan and the Scanner showed nothing for it. Rather than chase
# Wikipedia's page structure (and risk hand-typing a stale/wrong 30-
# ticker fallback list into production), replaced it with Russell 2000 -
# already one of the more resilient fetchers here (iShares IWM holdings
# CSV, with its own last-good-list disk cache - see fetch_russell2000())
# - promoted from its old Friday-only slot to daily, taking over Dow 30's
# spot. scanner_engine.fetch_dow30()/DOW30_WIKI_URL/USA_UNIVERSES'
# dispatch branch are left in place, just unreferenced, in case Wikipedia's
# page structure gets fixed and someone wants to re-add it later.
#
# Part 34 ADDENDUM (owner-discussed, 11 Sep 2026): reworked into the
# owner's own explicit weekly calendar now that Dow 30 has a real dated
# static fallback behind its scrape attempt (scanner_engine.
# _DOW30_STATIC_FALLBACK - see that constant's own comment) - it can
# never come back empty again, so it reclaims a daily slot and Russell
# 2000 moves to Saturday (pairing with the addendum's Nasdaq Next Gen 100
# Saturday slot - SKIPPED here and everywhere else in this Part, since
# live verification found no Wikipedia source for it at all; see
# USA_UNIVERSES' own comment in scanner_engine.py). Daily core: ASX 200,
# ASX 300, ASX All Technology, S&P 500, Nasdaq 100, Dow Jones 30.
# Rotation: All Ordinaries:mon, S&P 400 MidCap:tue, Small Caps (S&P
# 600):wed, Russell 1000:thu, S&P 500 Dividend Aristocrats:fri, Russell
# 2000:sat. Sunday is left free (digest night), matching the addendum
# exactly. REMINDER (stated again in the Part 34 report): the owner must
# mirror this whole line into Railway's own NIGHTLY_UNIVERSES variable
# after deploy - this code default is not read at all once that env var
# is set.
_DEFAULT_NIGHTLY_UNIVERSES = (
    "ASX 200:daily, ASX 300:daily, ASX All Technology:daily, S&P 500:daily, "
    "Nasdaq 100:daily, Dow Jones 30:daily, All Ordinaries:mon, "
    "S&P 400 MidCap:tue, Small Caps (S&P 600):wed, Russell 1000:thu, "
    "S&P 500 Dividend Aristocrats:fri, Russell 2000:sat, "
    # Stage 1b - private universes (see scan_store.is_private_universe()).
    # Every existing entry above is unchanged.
    "FTSE 100:sun, FTSE 250:sun, TSX 60:tue, TSX Composite:tue, "
    # Stage 1 Japan, Commit B - also private. Every entry above
    # (Stage 1b's own included) is unchanged.
    "Nikkei 225:mon, TOPIX 500:fri, "
    # TASK 22 (Director-directed, 27 Oct 2026): "Foreign US-listed" -
    # also private (scan_store._DEFAULT_PRIVATE_UNIVERSES) and Top-200-
    # excluded (top100_engine._TOP200_EXTRA_EXCLUDED_WHEN_UNSET) by
    # default, TEST STAGE ONLY. Weekly, Wednesday - same cadence
    # tier/day as Small Caps (S&P 600) above; sharing a weekday slot
    # with another universe is normal (both are simply due that night,
    # scanned in sequence - see _scan_priority_key()'s own docstring).
    "Foreign US-listed:wed"
)

_WEEKDAY_ABBR = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}

# Rough constituent-count table, used to order tonight's due universes -
# not used for anything else, so an approximate/stale count here is
# harmless; an unlisted universe sorts last within its own group (safest
# assumption - never lets an unknown-size universe jump the queue ahead
# of a known-small one in that group).
#
# Commit H correction (20 Sep 2026): the ORIGINAL comment here read
# "order the nightly run smallest-first so the daily ones always
# finish" (8b's own verify step) - true as far as it went, but backwards
# for a weekday-pinned universe (mon..sun cadence). A daily universe
# missing a night gets another attempt in ~20h; a weekday-pinned one
# gets exactly one shot a week. Sorting purely smallest-first put every
# weekday-pinned universe LAST every single time (they're always the
# largest - see the table below), which combined with NIGHTLY_SCAN_UTC_
# HOUR starting only 4 hours before the UTC date boundary meant the one
# universe that could least afford to be interrupted or pushed past
# midnight was the one most likely to be. _scan_priority_key() below
# now sorts pinned universes AHEAD of dailies (smallest-first within
# each group still applies) - see its own docstring.
_APPROX_UNIVERSE_SIZE = {
    "ASX 20": 20, "Dow Jones 30": 30, "ASX 50": 50,
    "ASX Financials": 40, "ASX Materials & Mining": 45,
    "ASX Health Care": 15, "ASX Industrials": 30, "ASX A-REITs": 20,
    "ASX All Technology": 60, "ASX Consumer": 35,
    "US Energy": 25, "US Healthcare": 65, "US Industrials": 75,
    "US Financials": 70, "US Consumer": 90,
    "Nasdaq 100": 100, "ASX 100": 100, "US Technology": 100,
    "S&P 500 Dividend Aristocrats": 70, "ASX 200": 200,
    "ASX Small Ordinaries": 200, "ASX 300": 300, "S&P 400 MidCap": 400,
    "All Ordinaries": 500, "S&P 500": 500, "Small Caps (S&P 600)": 600,
    "Russell 1000": 1000, "S&P 1500": 1500, "Russell 2000": 2000,
    "Russell 3000": 3000,
}


def _scan_priority_key(u, cadence_map):
    """Sort key for tonight's due/missing universe list (Commit H): a
    weekday-pinned universe (cadence in _WEEKDAY_ABBR) sorts AHEAD of
    every daily/bare-weekly one, smallest-first within each group. A
    daily universe that misses tonight is due again in ~20h; a weekday-
    pinned one only comes due again in a week, so if tonight's run gets
    cut short (a restart, the catch-up window closing, the run simply
    taking longer than the hours left before midnight), it's the pinned
    universe that must go first - the dailies can afford to wait one
    more cycle, the pinned one effectively can't. Used by both
    _universes_needing_scan (the regular due-scan check) and
    _universes_missing_today (the catch-up check) so the same priority
    protects a truncated run either way."""
    is_pinned = cadence_map.get(u) in _WEEKDAY_ABBR
    return (0 if is_pinned else 1, _APPROX_UNIVERSE_SIZE.get(u, 9999))


def _parse_nightly_universes(raw):
    """Parses NIGHTLY_UNIVERSES' "name" or "name:cadence" syntax - see
    that env var's own docstring above for the full cadence vocabulary.
    A bare "name" (no colon) defaults to cadence "daily", for back-compat
    with every value this variable has ever held before Fix 8b. An
    unrecognised cadence also falls back to "daily" (never silently
    drops the universe entirely just because of a typo). Returns an
    ordered {universe_name: cadence} dict, insertion order preserved
    from `raw` (though _universes_needing_scan below re-sorts its own
    output smallest-first, so this function's order isn't load-bearing
    on its own)."""
    from collections import OrderedDict
    out = OrderedDict()
    for item in (raw or "").split(","):
        item = item.strip()
        if not item:
            continue
        if ":" in item:
            name, cadence = item.split(":", 1)
            name, cadence = name.strip(), cadence.strip().lower()
        else:
            name, cadence = item, "daily"
        if cadence not in ("daily", "weekly") and cadence not in _WEEKDAY_ABBR:
            cadence = "daily"
        if name:
            out[name] = cadence
    return out


def _cfg():
    cadence = _parse_nightly_universes(
        os.environ.get("NIGHTLY_UNIVERSES", _DEFAULT_NIGHTLY_UNIVERSES))
    return {
        "enabled": (os.environ.get("SCHEDULER_ENABLED", "true").strip().lower()
                    not in ("false", "0", "no", "off")),
        # Kept alongside "universe_cadence" (not derived on the fly at
        # every call site) since _run_nightly and other existing readers
        # of cfg["universes"] only ever need the plain name list.
        "universes": list(cadence.keys()),
        "universe_cadence": cadence,
        "scan_hour": int(os.environ.get("NIGHTLY_SCAN_UTC_HOUR", "20")),
        "digest_weekday": int(os.environ.get("DIGEST_UTC_WEEKDAY", "6")),
        "digest_hour": int(os.environ.get("DIGEST_UTC_HOUR", "21")),
        "watchdog_hour": int(os.environ.get("WATCHDOG_UTC_HOUR", "22")),
        "earnings_refresh_weekday": int(os.environ.get("EARNINGS_REFRESH_UTC_WEEKDAY", "2")),
        "earnings_refresh_hour": int(os.environ.get("EARNINGS_REFRESH_UTC_HOUR", "19")),
        "backup_hour": int(os.environ.get("BACKUP_UTC_HOUR", "23")),
        "volume_check_hour": int(os.environ.get("VOLUME_CHECK_UTC_HOUR", "23")),
        # Top 100 tab, Commit 1: same "after the nightly scan" hour as
        # backup/volume_check above - own lock, so it never collides
        # with either even though all three default to the same hour.
        "top100_hour": int(os.environ.get("TOP100_UTC_HOUR", "23")),
        # TASK 90 (Director-directed, owner-approved 3 Dec 2026) -
        # "Top 20 Rising Stars": 00:30 UTC (10:30 Brisbane), the day
        # AFTER the scan night it's pending for (see _rising_stars_
        # trigger_due()'s own docstring for why "the day after", not
        # the same day).
        "rising_stars_hour": int(os.environ.get("RISING_STARS_UTC_HOUR", "0")),
        "rising_stars_minute": int(os.environ.get("RISING_STARS_UTC_MINUTE", "30")),
        # TASK 138 PART A (Director-directed, owner-approved, 31 Dec
        # 2026) - the Card extras nightly refresh: same "day after the
        # scan night it's pending for" shape as Rising Stars just
        # above (card_extras_pending_for, set the moment that night's
        # Top 200 selection succeeds - see _run_top100_job_if_due()'s
        # own call site), own 15-minutes-later default time (0:45
        # UTC) so it never collides with Rising Stars' own 0:30.
        "card_extras_hour": int(os.environ.get("CARD_EXTRAS_UTC_HOUR", "0")),
        "card_extras_minute": int(os.environ.get("CARD_EXTRAS_UTC_MINUTE", "45")),
        # TASK 121A (Director-directed, urgent, 27 Dec 2026, PART A1) -
        # the nightly signal record. 03:00 UTC: comfortably after every
        # same-night scoring/membership gate (temp setback AI submit
        # 01:45, cyclical gems AI submit 02:15, industries AI submit
        # 02:30 - see signal_record_job.py's own module docstring) so
        # it reads whatever's ACTUALLY stored at that point, same as a
        # real visitor would see - never chained off a "pending_for"
        # scan day like top100/rising_stars above, since there is no
        # same-night point at which every AI batch has actually
        # resolved (they're async; this job never waits for them).
        "signal_record_hour": int(os.environ.get("SIGNAL_RECORD_UTC_HOUR", "3")),

        # TASK 121A2 (Director-directed, urgent, 27 Dec 2026, PART A4)
        # - the monthly cohort results job. 1 hour after signal_
        # record_hour (04:00 UTC default) so tonight's own full rows
        # (what a 1-month-old cohort might need, the shortest window)
        # are already saved before this job ever looks for a cohort
        # whose window finishes today.
        "signal_cohort_hour": int(os.environ.get("SIGNAL_COHORT_UTC_HOUR", "4")),

        # TASK 121D (Director-directed, owner-approved, 30 Dec 2026) -
        # the Signal scorecard's own nightly update (new-position
        # capture, price/membership refresh, index-price copy). SAME
        # hour as signal_record_hour (03:00 UTC default), not +1 like
        # signal_cohort_hour - this job is called immediately AFTER
        # _run_signal_record_job_if_due() in _loop()'s own sequence,
        # so it always sees tonight's freshly-written signal_record
        # rows on the SAME tick that writes them, never a night late.
        "signal_scorecard_hour": int(os.environ.get("SIGNAL_SCORECARD_UTC_HOUR", "3")),

        # TASK 130 PART 1 (Director-directed, owner-approved, 30 Dec
        # 2026) - nightly safety-net re-run of the insider 10%-holder
        # backfill (insider_engine.run_full_backfill_ten_percent_owner_
        # flags()), in case the deploy-time run (scheduler_engine.
        # start()'s own thread) stalled on a permanently-unparseable
        # row, or new Form 4 filings arrived since without the flag.
        # 05:00 UTC - after every other nightly job above, on the same
        # "own lock, same hour as several others is fine" precedent as
        # backup/volume_check/top100.
        "insider_backfill_hour": int(os.environ.get("INSIDER_BACKFILL_UTC_HOUR", "5")),
    }


def nightly_universe_cadence():
    """{universe: cadence} ('daily' | 'weekly' | a weekday abbreviation),
    live-parsed from NIGHTLY_UNIVERSES (falling back to
    _DEFAULT_NIGHTLY_UNIVERSES when that env var is unset) - the public
    accessor _cfg()['universe_cadence'] already computes on every call,
    for a caller outside this module that only needs the cadence map and
    has no reason to reach into the private _cfg(). Added for the Admin
    Dashboard's weekly scan calendar (Part 53.1, app.py's
    _render_scan_calendar_html) - same "Scheduled" column source the
    scheduler's own due-scan check (_universes_needing_scan below) reads
    from."""
    return _cfg()["universe_cadence"]


# Audit fix 2.8: the "never double-start" guard in _loop() below (the
# state-file attempt counter) only protects one thread inside ONE process
# against itself - nothing stops a second Railway replica (if this
# service is ever scaled beyond the single-replica assumption this module
# is documented above to require) from independently deciding the same
# scan/digest is due and running it at the same time. This is currently
# safe only because nothing enforces single-replica in code. A file-based
# lock on the same Railway Volume every other persisted file in this app
# already relies on being shared/durable across replicas of one service
# gives real cross-process coordination without needing any Railway-
# platform-specific API: os.O_CREAT|O_EXCL is atomic at the filesystem
# level, so only one process can ever win the race to create the lock
# file.
#
# 18 Sep 2026 heartbeat fix (real incident): the ORIGINAL version of this
# lock only ever compared the lock FILE's mtime against a flat 3-hour
# ceiling, set once at creation and never refreshed while a job ran. The
# 17 Sep 21:05 UTC deploy killed the nightly scan mid-Russell-2000 (at
# 1000/1957) without ever reaching _release_job_lock's `finally`, and the
# stale-mtime reclaim that was supposed to clear an abandoned lock like
# that never fired in production - every catch-up tick since (confirmed
# in Railway logs, once a minute, across two more deploys) logged
# "another process already holds the lock" and skipped, meaning NO scan
# of any universe could run at all, catch-up or the regular 20:00 UTC
# nightly alike, until this fix ships. (The exact reason the mtime check
# never fired wasn't confirmed with certainty - a Railway Volume mount
# that resets file mtimes across a container replacement would produce
# precisely this symptom - but it doesn't matter: mtime is an OS-level
# property this code doesn't control end to end, so this fix stops
# relying on it entirely.)
#
# The lock file's own CONTENT now carries a heartbeat this process
# refreshes on every log line a running job emits (_record_job's
# _tracking_log wrapper below calls _refresh_job_lock_heartbeat() on
# every call - at least as often as the 25-ticker nightly_scan.py
# progress lines, usually far more often), plus a per-boot UUID
# identifying who holds it. Acquisition reclaims (deletes and
# recreates) a lock it finds when EITHER the heartbeat is older than
# _JOB_LOCK_HEARTBEAT_STALE_SECONDS regardless of holder, OR the
# holder's boot_id differs from this process's own AND the heartbeat is
# older than _JOB_LOCK_FOREIGN_BOOT_STALE_SECONDS (a quicker reclaim
# once we're sure it's some OTHER process's lock, not a stray re-entry
# of our own). A lock in the OLD plain-text "pid=... started=..."
# format (or any file that isn't valid JSON with both fields) has no
# heartbeat/holder to evaluate at all - _read_lock_payload treats that
# as unreadable, and _acquire_job_lock reclaims it immediately on the
# very first acquisition attempt after this fix ships, with no manual
# step. That is exactly the shape of the lock stuck in production
# right now, so deploying this fix is itself what clears the incident.
#
# URGENT Commit 3 (25 Sep 2026, owner-reported): the "quicker reclaim"
# comment two lines up turned out to have a real gap. This module is
# legitimately imported and its own scheduler thread started by BOTH
# server.py's FastAPI process AND the separate app.py Streamlit
# subprocess (see start()'s own docstring) - two different boot_ids
# by design, coordinated ONLY by this file lock. The heartbeat was
# ONLY ever refreshed by _tracking_log, i.e. only when the running job
# itself logged a line - the design assumed nightly_scan.py's own
# per-25-ticker progress lines (plus every per-ticker retry line)
# would always keep that well under _JOB_LOCK_FOREIGN_BOOT_STALE_
# SECONDS. The night this fired for real, Railway logs show: "[nightly
# _scan] reclaimed stale scan lock held by <boot_id> (different
# process), heartbeat 175s old" - the FIRST process's catch-up scan
# was still genuinely alive (mid-run, between universes - almost
# certainly a quiet stretch with no per-ticker line at all, e.g.
# resolving the next universe's own ticker list) when the SECOND
# process's own tick saw a 175s-old heartbeat, past the 120s foreign-
# boot threshold, and correctly-by-its-own-logic reclaimed a lock that
# was not actually abandoned - then started its OWN full catch-up scan
# of the same universe list, racing the first one on every yfinance
# call for the rest of the run (doubling load, worsening the same
# night's crumb 429s, and both writing scan_store saves for the same
# universes). The fix (see _record_job() below) stops coupling
# heartbeat freshness to the job's own logging cadence at all - a
# periodic refresh, tied only to wall-clock time, now runs regardless
# of whether the job has logged anything, which provably keeps the
# heartbeat under _JOB_LOCK_ACTIVE_REFRESH_SECONDS old for as long as
# the job's worker thread is alive, full stop - not "usually every 10-
# 25 tickers, until it isn't."
_JOB_LOCK_HEARTBEAT_STALE_SECONDS = 10 * 60
_JOB_LOCK_FOREIGN_BOOT_STALE_SECONDS = 2 * 60

# URGENT Commit 3 (25 Sep 2026, owner-reported): _record_job()'s own
# periodic heartbeat-refresh cadence - independent of job logging, see
# the comment above. Comfortably under _JOB_LOCK_FOREIGN_BOOT_STALE_
# SECONDS (120s) with a wide margin (4x), so a genuinely-alive job's
# lock can never again drift into "looks abandoned to a different
# process" territory purely because it went quiet for a while.
_JOB_LOCK_ACTIVE_REFRESH_SECONDS = 30

# KNOWN, DELIBERATE GAP (26 Sep 2026, owner-reviewed - documented, not
# fixed): every job here runs on a DAEMON thread (see start()'s own
# Thread(..., daemon=True)), and neither this module nor app.py installs
# any custom SIGTERM/signal handling anywhere (grep app.py for
# signal.signal/atexit - there is none). Python abandons a daemon
# thread outright whenever its owning process exits, gracefully OR
# not - a clean SIGTERM with no handler installed gives an in-flight
# job's own `finally: _release_job_lock(...)` no more chance to run
# than a hard SIGKILL would. So if this process is killed (by any
# means - a deploy, a crash, an OOM) WHILE a job here is actively
# holding a lock, that lock's heartbeat freezes at the moment of death
# and nothing releases it cleanly - the exact shape of the 17 Sep
# incident described above, just from a different trigger.
#
# Left deliberately unfixed, not merely unnoticed:
#   - the bound already in force above (_JOB_LOCK_HEARTBEAT_STALE_
#     SECONDS / _JOB_LOCK_FOREIGN_BOOT_STALE_SECONDS) self-heals this
#     exact scenario - a genuinely dead holder's lock gets reclaimed
#     within 2 minutes (a different boot_id) to 10 minutes (any
#     holder), a bounded delay to the next retry, never an indefinite
#     lockout;
#   - closing it properly means adding real signal handling to app.py
#     (installing a SIGTERM handler that gracefully drains an
#     in-flight job before the process exits) - new machinery in
#     exactly the area ("a process dies mid-job, unpredictably")
#     that's already cost two real incidents (17 Sep, 25 Sep, both
#     documented above); the risk of getting THAT wrong outweighs the
#     risk of leaving an already-bounded gap in place;
#   - checked directly against the real Railway logs for the 24 Sep
#     restart storm this gap was raised alongside (ten "Application
#     shutdown failed" restarts that day, six within one 35-minute
#     window): zero "reclaimed stale scan lock" lines anywhere that
#     day, and the night's actual scanning work had already finished
#     (or exhausted its retries) well before the first of those
#     restarts - no evidence this specific gap has fired for real yet.
# Revisit if that changes - a "reclaimed stale scan lock held by
# <boot_id> (different process)" log line for a holder that was
# genuinely killed mid-job (not the 25 Sep false-stale race, which is
# a different, already-fixed failure) is the signal that would.

# Generated once when this module is first imported (i.e. once per
# process boot) - identifies THIS process's lifetime across every lock
# it acquires, so a lock can be told apart from "abandoned by some
# earlier boot" vs "still held by the boot that's asking right now".
_BOOT_ID = uuid.uuid4().hex


def _lock_path(job_name):
    base = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)
    return os.path.join(base, f"scheduler_{job_name}.lock")


def _new_lock_payload():
    return {
        "pid": os.getpid(),
        "boot_id": _BOOT_ID,
        "started": datetime.now(timezone.utc).isoformat(),
        "heartbeat": time.time(),
    }


def _atomic_write_json(path, payload):
    """Writes `payload` as JSON to `path` without any reader ever being
    able to observe a truncated/partial file. TASK 23 (Director-
    directed, 29 Oct 2026, real incident): _refresh_job_lock_heartbeat()
    used to open(path, "w") the LIVE lock file directly - that call
    truncates the file to 0 bytes BEFORE the new bytes are written, so a
    reader's _read_lock_payload() racing that exact window got an empty
    file, which json.loads() can't parse, which _read_lock_payload()
    returns None for - indistinguishable from a genuine old-format
    lock. _acquire_job_lock() then reclaimed it immediately (pre-fix
    reclaim rule), stealing a lock its holder was actively refreshing.
    The real incident this closes: two concurrent ASX 200 scans, both
    hitting Yahoo's rate limit, "ABORTING after 105/200". A temp file in
    the SAME directory (so os.replace() is same-filesystem, hence
    atomic - never a cross-device rename) with a unique suffix (pid +
    a random hex, so two processes racing this helper - even for the
    SAME lock path - never collide on the tmp name itself) means the
    only two states a reader can ever observe at `path` are "the
    previous complete payload" or "the new complete payload", never
    anything in between."""
    tmp = f"{path}.tmp.{os.getpid()}.{uuid.uuid4().hex}"
    with open(tmp, "w") as f:
        f.write(json.dumps(payload))
    os.replace(tmp, path)


def _read_lock_payload(path):
    """The lock file's parsed {"pid", "boot_id", "started", "heartbeat"}
    dict, or None if the file doesn't exist, can't be read, isn't valid
    JSON (the old plain-text "pid=... started=..." format fails here),
    or IS valid JSON but is missing "boot_id"/"heartbeat" (a legacy
    payload some future format change left behind). None is the
    "nothing usable to evaluate" signal _acquire_job_lock treats as
    immediately reclaimable."""
    try:
        with open(path) as f:
            raw = f.read()
    except OSError:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or "boot_id" not in data or "heartbeat" not in data:
        return None
    return data


def _acquire_job_lock(job_name, log):
    """True if this process just acquired the lock for `job_name` (caller
    must call _release_job_lock when done); False if another process
    already holds it (and its heartbeat is still fresh enough to trust).
    Fails OPEN (returns True without a real lock) on any filesystem
    error, matching this module's existing single-replica fail-safe
    stance - a lock that can't be checked should never be the reason the
    scheduler stops running altogether. `log` is used only to report a
    reclaim loudly (see the module comment above for the exact
    conditions) - every call site is already inside _loop(log)."""
    path = _lock_path(job_name)
    try:
        if os.path.exists(path):
            payload = _read_lock_payload(path)
            reclaim_msg = None
            if payload is None:
                # TASK 23 (Director-directed, 29 Oct 2026, real
                # incident): an unreadable/None payload used to be
                # reclaimed immediately, no matter how the lock file
                # got into that state - including a holder's own
                # heartbeat refresh momentarily truncating it (see
                # _atomic_write_json's own docstring for that race).
                # Falling back to the lock FILE's own mtime - the one
                # thing true of both a genuinely-ancient legacy lock
                # (written once, never touched again, so its mtime
                # really is old) AND a live lock an active holder keeps
                # touching (so its mtime is always fresh, even in the
                # split-second it's unreadable) - means an unreadable
                # payload is only ever treated as abandoned once it's
                # been sitting untouched for the SAME
                # _JOB_LOCK_HEARTBEAT_STALE_SECONDS bound every other
                # reclaim path here already uses, never on the mere
                # fact that this one read happened to race a write.
                try:
                    mtime_age = time.time() - os.path.getmtime(path)
                except OSError:
                    # Vanished between the exists() check and here -
                    # nothing left to reclaim OR hold; fall through to
                    # the create attempt below exactly as if
                    # os.path.exists(path) had been False from the start.
                    mtime_age = None
                if mtime_age is None:
                    pass
                elif mtime_age > _JOB_LOCK_HEARTBEAT_STALE_SECONDS:
                    reclaim_msg = (
                        f"[scheduler] reclaimed stale scan lock for '{job_name}' "
                        f"(legacy lock format, no heartbeat/holder fields)"
                    )
                else:
                    return False
            else:
                age = time.time() - float(payload["heartbeat"])
                holder_boot_id = payload.get("boot_id")
                if age > _JOB_LOCK_HEARTBEAT_STALE_SECONDS:
                    reclaim_msg = (
                        f"[scheduler] reclaimed stale scan lock held by "
                        f"{holder_boot_id}, heartbeat {age:.0f}s old"
                    )
                elif holder_boot_id != _BOOT_ID and age > _JOB_LOCK_FOREIGN_BOOT_STALE_SECONDS:
                    reclaim_msg = (
                        f"[scheduler] reclaimed stale scan lock held by "
                        f"{holder_boot_id} (different process), heartbeat {age:.0f}s old"
                    )
            if reclaim_msg:
                log(reclaim_msg)
                try:
                    os.remove(path)
                except OSError:
                    pass
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
        # TASK 23: the O_EXCL open above still only decides WHO wins the
        # race to create the file - it says nothing about the content
        # landing atomically. Populating it via _atomic_write_json (temp
        # file + os.replace(), same guarantee _refresh_job_lock_
        # heartbeat now uses) means a reader can only ever see this
        # brand-new lock as fully-written JSON, never as the 0 bytes
        # os.open() alone would leave visible in between.
        _atomic_write_json(path, _new_lock_payload())
        return True
    except FileExistsError:
        return False
    except OSError:
        return True


def _refresh_job_lock_heartbeat(job_name):
    """Rewrites job_name's lock file with a fresh heartbeat, IF this
    process still holds it (same boot_id) - called on every log line a
    running job emits (see _record_job's _tracking_log wrapper), which
    fires far more often than the staleness thresholds above, so a
    genuinely-alive job's own lock never goes stale out from under it.
    A no-op if the lock is missing/unreadable, or (should never happen
    in normal operation - would mean we were already reclaimed) held by
    a different boot_id: refreshing a lock this process doesn't
    currently hold would defeat the reclaim this fix exists to do."""
    path = _lock_path(job_name)
    payload = _read_lock_payload(path)
    if payload is None or payload.get("boot_id") != _BOOT_ID:
        return
    payload["heartbeat"] = time.time()
    try:
        _atomic_write_json(path, payload)
    except OSError:
        pass


def _release_job_lock(job_name):
    """Releases job_name's lock - but only if this process still holds
    it. If a long quiet stretch (no log lines) let another process's
    _acquire_job_lock decide our heartbeat was stale and reclaim it
    out from under us, the lock on disk now belongs to THEM; blindly
    os.remove()-ing it here would release a different process's
    legitimately-held lock instead of our own (already-gone) one. Only
    a payload we can positively read AND that names a different
    boot_id blocks the removal - anything else (genuinely ours, or
    unreadable/missing) falls through to the same unconditional remove
    this function always did."""
    path = _lock_path(job_name)
    payload = _read_lock_payload(path)
    if payload is not None and payload.get("boot_id") != _BOOT_ID:
        return
    try:
        os.remove(path)
    except OSError:
        pass


# Audit fixes Commit 3 (30 Sep 2026, owner-directed): Rescan-now's public
# interface, called from app.py - same private-by-convention-but-imported
# pattern this codebase already uses for _cfg()/_acquire_job_lock()/
# _release_job_lock() from that same call site. See queue_rescan_request()'s
# own docstring for what replaced the old synchronous handler.

def _queue_rescan_request(universes, requested_by=None, log=print):
    """Writes a rescan request to scheduler_state.json for the scheduler
    loop to pick up on its next tick (see _loop()'s own "queued Rescan-
    now" block) - replaces the old synchronous nightly_scan.
    run_universe_scan() call that used to run directly in app.py's
    Streamlit request thread (URGENT Commit 3, 25 Sep 2026's own
    concurrent-scan door, reopened from a third angle - see that block's
    own comment). Returns (True, None) if queued; (False, reason) if
    refused - a request is already queued or running (only one at a
    time, same "one in-flight thing" shape as top100_store's own batch
    state), universes is empty, or a filesystem error made the write
    itself fail (see _save_state()'s own fail-open contract - this
    still reports failure to the caller, since an owner clicking the
    button deserves to know their click didn't stick, even though
    _save_state() itself never raises)."""
    if not universes:
        return False, "Select at least one universe to rescan."
    state = _load_state()
    existing = state.get("rescan_request")
    if existing:
        return False, (
            f"A rescan is already {existing.get('status', 'queued')} "
            f"({', '.join(existing.get('universes', []))}, requested "
            f"{existing.get('requested_at', 'earlier')}) - try again once it completes."
        )
    requested_at = datetime.now(timezone.utc).isoformat()
    state["rescan_request"] = {
        "universes": list(universes),
        "requested_at": requested_at,
        "requested_by": requested_by,
        "status": "queued",
    }
    _save_state(state)
    log(f"[scheduler] rescan queued: {', '.join(universes)} (requested by "
        f"{requested_by or 'owner'} at {requested_at})")
    # Fail-safe re-read: _save_state() never raises, so confirm the write
    # actually landed rather than trusting it blindly - an owner-facing
    # "queued" confirmation should mean the request is really on disk.
    return (_load_state().get("rescan_request") is not None), None


def _rescan_request_status():
    """{"pending": <rescan_request dict or None>, "last_run": <rescan_
    last_run dict or None>} - read by app.py's admin panel to show the
    current queued/running request (if any) and the most recent
    completed one, straight off scheduler_state.json - no separate
    store, same "read the scheduler's own state file" pattern as every
    other admin-panel status display in this module (e.g. _top100_
    pending_batch_id())."""
    state = _load_state()
    return {
        "pending": state.get("rescan_request"),
        "last_run": state.get("rescan_last_run"),
    }


# TASK 56 (Director-directed, 13 Nov 2026) - "Recompute Quality v2 for
# all stored rows", a ONE-OFF owner-triggered refresh, never scheduled.
# Same queue-a-request/scheduler-picks-it-up-next-tick shape as Rescan
# now above, and for the identical reason: a Streamlit request thread
# running a potentially multi-hour pass itself would hold no job lock,
# refresh no heartbeat, and look exactly like an abandoned worker to
# every other process watching this one's locks. No `universes`
# parameter - the Director's own instruction is "all stored rows",
# never a subset.

def _queue_quality_v2_refresh_request(requested_by=None, log=print):
    """Writes a quality-v2-refresh request to scheduler_state.json for
    the scheduler loop to pick up on its next tick (see _run_queued_
    quality_v2_refresh_tick()'s own docstring). Returns (True, None) if
    queued; (False, reason) if one is already queued/running - only one
    at a time, same "one in-flight thing" shape as _queue_rescan_
    request() above."""
    state = _load_state()
    existing = state.get("quality_v2_refresh_request")
    if existing:
        return False, (
            f"A Quality v2 refresh is already {existing.get('status', 'queued')} "
            f"(requested {existing.get('requested_at', 'earlier')}) - try again "
            f"once it completes."
        )
    requested_at = datetime.now(timezone.utc).isoformat()
    state["quality_v2_refresh_request"] = {
        "requested_at": requested_at, "requested_by": requested_by, "status": "queued",
    }
    _save_state(state)
    log(f"[scheduler] quality v2 refresh queued (requested by "
        f"{requested_by or 'owner'} at {requested_at})")
    return (_load_state().get("quality_v2_refresh_request") is not None), None


def _quality_v2_refresh_request_status():
    """{"pending": ..., "last_run": ...} - same shape/reasoning as
    _rescan_request_status() above, read by app.py's admin panel."""
    state = _load_state()
    return {
        "pending": state.get("quality_v2_refresh_request"),
        "last_run": state.get("quality_v2_refresh_last_run"),
    }


# TASK 25 (Director-directed, 31 Oct 2026, part A): the reprice pass's
# own short-lived child process - containment for the native (non-
# Python-heap) memory MALLOC_ARENA_MAX=2 did NOT stop (Railway evidence:
# fastapi rss climbed 0.58->0.76GB on 29 Oct's reprice pass and
# 0.81->0.96GB on 30 Oct's, service sitting at 1.57GB with no restart
# since 29 Oct, while TASK 21b's own diagnostic showed Python-object
# growth of only ~14MB across the same pass) - when a CHILD PROCESS
# exits, the OS reclaims every byte it ever touched, Python-managed or
# not, which no in-process fix (gc.collect(), malloc_trim(), TASK 21's
# own per-universe trim) can do for memory glibc's own allocator never
# hands back to begin with.
_REPRICE_CHILD_TIMEOUT_SECONDS = 30 * 60


def _reprice_universes_loop(to_reprice, run_night, log):
    """The reprice pass's own per-universe loop - reprice_universe()
    then the SAME three post-reprice memory-trim/diagnostic calls this
    loop has always made (_log_mem/_malloc_trim_and_log/_memdiag_
    snapshot_and_log), per universe, in order. TASK 25 (Director-
    directed, 31 Oct 2026, part A): extracted verbatim from _run_
    nightly()'s own inline loop so it can be shared, UNCHANGED, by both
    the in-process path (this task's own fallback, and the only path
    before this task existed) and _reprice_pass_child_entry() below -
    "does the child produce identical saved rows to the in-process
    path" is true by construction, since both call this exact function
    rather than two independently-maintained copies of the same loop.
    No change to what gets saved (scan_store.reprice_scan(), inside
    reprice_universe() itself) or how prices/scores are computed."""
    import nightly_scan
    for universe in to_reprice:
        try:
            nightly_scan.reprice_universe(universe, log=log, run_night=run_night)
        except Exception as e:
            log(f"[scheduler] reprice {universe} failed: {e}")
        _log_mem(log, f"after reprice {universe}")
        _malloc_trim_and_log(log, f"after reprice {universe}")
        _memdiag_snapshot_and_log(log, f"after reprice {universe}")


# TASK 25, part A (same comment as above, this is the specific "how" -
# subprocess.Popen running a STANDALONE entry-point script
# (reprice_child_entry.py), deliberately NEVER multiprocessing's
# "spawn" start method. "spawn"'s own bootstrap re-executes whatever
# script is the CALLING process's own sys.modules["__main__"] (to
# reconstruct state needed for unpickling) - that's server.py when
# this runs inside the FastAPI process, but it's app.py when this
# runs inside the STREAMLIT subprocess's own independent scheduler
# thread (start()'s own docstring: both processes legitimately run
# this module's _loop(), and either one's "nightly" job-lock win can
# be the one that reaches the reprice pass). server.py's own
# uvicorn.run() is safely behind `if __name__ == "__main__":`, but
# app.py calls _start_background_scheduler() UNGUARDED at its own top
# level (Streamlit scripts are always run top-to-bottom, never behind
# a __main__ guard) - re-executing it in a "spawn" child would start a
# SECOND scheduler thread inside that child, exactly what item 5 of
# this task forbids. subprocess.Popen launching a standalone script
# has no such ambient "__main__" concept at all - the child runs
# ONLY reprice_child_entry.py, regardless of which process's thread
# started it.
_REPRICE_CHILD_ENTRY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                          "reprice_child_entry.py")


def _run_reprice_pass_in_child(to_reprice, run_night, log):
    """Runs _reprice_universes_loop() for every universe in `to_reprice`
    inside a short-lived child process instead of this one - see the
    module comment above _REPRICE_CHILD_TIMEOUT_SECONDS for why, and
    the one above _REPRICE_CHILD_ENTRY_PATH for why this is a plain
    subprocess.Popen of a standalone script rather than multiprocessing.

    Hands off {"to_reprice": ..., "run_night": ...} as one line of JSON
    on the child's stdin; reprice_child_entry.py writes each log line
    from the pass as its own line on stdout (flushed immediately, not
    batched), which a background reader thread relays here, line by
    line, into `log` - including the per-universe "[mem] rss=... after
    reprice <universe>" line (this CHILD process's own memory, which
    is exactly the number that matters, since it's the one reclaimed
    when the process exits).

    Returns True if the child exited with code 0 after its stdout
    pipe closed (EOF) - False if it couldn't even be started, the pipe
    never closes within _REPRICE_CHILD_TIMEOUT_SECONDS, or it exited
    non-zero, in every case logging exactly which one happened before
    returning. The caller's own contract (see its call site in _run_
    nightly() below) is to run the SAME loop in-process whenever this
    returns False - a reprice is never silently skipped because of
    this containment."""
    try:
        proc = subprocess.Popen(
            [sys.executable, _REPRICE_CHILD_ENTRY_PATH],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
        )
    except Exception as e:
        log(f"[scheduler] reprice pass: child process failed to start ({e}) - "
            f"falling back to running the reprice loop in-process")
        return False

    try:
        proc.stdin.write(json.dumps({"to_reprice": to_reprice, "run_night": run_night}) + "\n")
        proc.stdin.close()
    except Exception as e:
        log(f"[scheduler] reprice pass: could not hand off to the child process "
            f"({e}) - falling back to running the reprice loop in-process")
        proc.kill()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        return False

    line_queue = queue.Queue()

    def _read_stdout():
        try:
            for raw_line in proc.stdout:
                line_queue.put(raw_line.rstrip("\n"))
        except Exception:
            pass
        finally:
            line_queue.put(None)  # EOF sentinel - always put, crash or clean exit

    threading.Thread(target=_read_stdout, daemon=True).start()

    deadline = time.time() + _REPRICE_CHILD_TIMEOUT_SECONDS
    reached_eof = False
    while True:
        remaining = deadline - time.time()
        if remaining <= 0:
            break
        try:
            line = line_queue.get(timeout=min(1.0, remaining))
        except queue.Empty:
            continue
        if line is None:
            reached_eof = True
            break
        log(line)

    if not reached_eof:
        log(f"[scheduler] reprice pass: child process exceeded "
            f"{_REPRICE_CHILD_TIMEOUT_SECONDS}s - terminating and falling back to "
            f"running the reprice loop in-process")
        proc.kill()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        return False

    try:
        exitcode = proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        exitcode = None
    if exitcode != 0:
        log(f"[scheduler] reprice pass: child process exited with code {exitcode} "
            f"before finishing - falling back to running the reprice loop in-process")
        return False
    return True


# TASK 56 (13 Nov 2026) - the Quality v2 refresh's own short-lived
# CHILD PROCESS, same memory-containment reasoning and same "plain
# subprocess.Popen of a standalone script, never multiprocessing's
# spawn" mechanics as _REPRICE_CHILD_ENTRY_PATH's own comment above -
# see that comment for the full "why not spawn" writeup, unchanged
# here. A pass over every stored row in every stored universe holds
# far more in memory at its peak than a single night's reprice ever
# does (private universes included, no due-tonight filter at all), so
# the same per-chunk Python-heap growth that prompted the reprice
# fix applies here at least as strongly.
_QUALITY_V2_REFRESH_CHILD_ENTRY_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "quality_v2_refresh_child_entry.py")
_QUALITY_V2_REFRESH_CHILD_TIMEOUT_SECONDS = 6 * 3600


def _run_quality_v2_refresh_pass_in_child(log):
    """Runs nightly_scan.run_quality_v2_refresh_pass() inside a short-
    lived child process instead of this one - see the two module
    comments just above for why. No payload to hand off on the child's
    stdin (unlike the reprice pass, this always covers every stored
    universe - "all stored rows" per the Director's own instruction,
    never a subset) - quality_v2_refresh_child_entry.py starts the pass
    the instant it's launched. Same stdout-relay/timeout/fallback-to-
    in-process contract as _run_reprice_pass_in_child() above - see
    that function's own docstring for the full protocol; only the
    child script and the timeout constant differ here."""
    try:
        proc = subprocess.Popen(
            [sys.executable, _QUALITY_V2_REFRESH_CHILD_ENTRY_PATH],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
        )
    except Exception as e:
        log(f"[scheduler] quality v2 refresh: child process failed to start ({e}) - "
            f"falling back to running the refresh pass in-process")
        return False

    line_queue = queue.Queue()

    def _read_stdout():
        try:
            for raw_line in proc.stdout:
                line_queue.put(raw_line.rstrip("\n"))
        except Exception:
            pass
        finally:
            line_queue.put(None)

    threading.Thread(target=_read_stdout, daemon=True).start()

    deadline = time.time() + _QUALITY_V2_REFRESH_CHILD_TIMEOUT_SECONDS
    reached_eof = False
    while True:
        remaining = deadline - time.time()
        if remaining <= 0:
            break
        try:
            line = line_queue.get(timeout=min(1.0, remaining))
        except queue.Empty:
            continue
        if line is None:
            reached_eof = True
            break
        log(line)

    if not reached_eof:
        log(f"[scheduler] quality v2 refresh: child process exceeded "
            f"{_QUALITY_V2_REFRESH_CHILD_TIMEOUT_SECONDS}s - terminating and falling "
            f"back to running the refresh pass in-process")
        proc.kill()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        return False

    try:
        exitcode = proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        exitcode = None
    if exitcode != 0:
        log(f"[scheduler] quality v2 refresh: child process exited with code "
            f"{exitcode} before finishing - falling back to running the refresh "
            f"pass in-process")
        return False
    return True


_queued_quality_v2_refresh_lock_skip_logged = False


def _run_quality_v2_refresh_tick(log, abandoned_status=None, abandoned_info=None,
                                  rl_cooldown_active=None, rl_cooldown_until=None,
                                  log_error=None):
    """One tick's worth of "is there a queued Quality v2 refresh
    request, and if so should THIS tick start it" - called from
    _loop() every tick, same shape as _run_queued_rescan_tick() above
    (see that function's own docstring for the full incident/design
    writeup this mirrors). Uses its OWN "quality_v2_refresh" job lock
    - deliberately NOT the "nightly" lock a scan/rescan/catch-up/
    reprice holds - so an owner can queue a refresh without waiting
    for a full nightly cycle to finish first; instead, this tick
    explicitly skips (and retries next tick) whenever the "nightly"
    lock is CURRENTLY held, so the refresh's own scan_store writes
    (one universe's "rows" replaced wholesale, see scan_store.apply_
    quality_v2_refresh()'s own docstring) never race a real scan's
    save_scan()/reprice_scan() write to that SAME universe's file."""
    log_error = log_error or log
    global _queued_quality_v2_refresh_lock_skip_logged
    request = _load_state().get("quality_v2_refresh_request")
    if not request:
        _queued_quality_v2_refresh_lock_skip_logged = False
        return
    if abandoned_status == "alive":
        log(f"[scheduler] quality v2 refresh skipping - abandoned scan worker "
            f"still running (pid {abandoned_info['pid']}, "
            f"started {abandoned_info['started']})")
        return
    if rl_cooldown_active:
        log(f"[scheduler] quality v2 refresh skipped - rate-limit cool-down "
            f"active until {rl_cooldown_until}")
        return
    if _read_lock_payload(_lock_path("nightly")) is not None:
        log("[scheduler] quality v2 refresh skipped this tick - a scan/reprice "
            "currently holds the nightly lock, retrying next tick")
        return
    if not _acquire_job_lock("quality_v2_refresh", log):
        if not _queued_quality_v2_refresh_lock_skip_logged:
            _log_at_info(log, "[scheduler] quality v2 refresh skipped - another "
                               "process already holds the lock")
            _queued_quality_v2_refresh_lock_skip_logged = True
        return
    _queued_quality_v2_refresh_lock_skip_logged = False
    cancel_event = threading.Event()
    timed_out = False
    try:
        state = _load_state()
        state["quality_v2_refresh_request"] = {
            **request, "status": "running",
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
        _save_state(state)
        log(f"[scheduler] starting queued quality v2 refresh, requested by "
            f"{request.get('requested_by') or 'owner'} at {request.get('requested_at')}")

        def _run(lg):
            if not _run_quality_v2_refresh_pass_in_child(lg):
                import nightly_scan
                nightly_scan.run_quality_v2_refresh_pass(log=lg)

        _record_job(
            "quality_v2_refresh", log, _run,
            cancel_event=cancel_event, log_error=log_error,
        )
    except TimeoutError:
        timed_out = True
        raise
    finally:
        if not timed_out:
            _release_job_lock("quality_v2_refresh")
            done_state = _load_state()
            done_state["quality_v2_refresh_last_run"] = {
                **request, "finished_at": datetime.now(timezone.utc).isoformat(),
            }
            done_state.pop("quality_v2_refresh_request", None)
            _save_state(done_state)


def _run_nightly(cfg, log, run_night=None, cancel_event=None, skip_full_scan_for=None):
    """`skip_full_scan_for` (TASK 110, Director-directed, urgent, 24 Dec
    2026): optional set of universe names already fully scanned and
    saved tonight (via an earlier, interrupted attempt for this same
    run_night) - the per-universe loop below skips the real scan call
    for these and reads their already-saved rows back instead, so
    _nightly_tail_due()'s own resume call can finish the reprice pass
    and post-scan steps without re-scanning anything or risking a
    duplicate alert notification for a universe whose alerts already
    fired in the original attempt. None (every caller before this
    existed) is byte-identical to before - nothing is ever skipped."""
    import nightly_scan
    import scanner_engine

    # Audit fixes Commit 3 (30 Sep 2026, owner-directed): optional
    # threading.Event, threaded straight through to every nightly_scan.
    # run_universe_scan() call below (its own per-ticker loop checks it -
    # see that function's own cancel_event docstring) - lets _record_job's
    # hard-timeout path ask an abandoned worker thread to stop
    # cooperatively instead of running the rest of tonight's universes to
    # completion on a thread nothing is waiting on any more. None (every
    # caller before this existed, and every call site that doesn't pass
    # one - the regular due-scan/catch-up blocks below always do now, but
    # a hand-run call from a test or a console still works unchanged).

    # Commit H (20 Sep 2026): captured ONCE, here, before any universe is
    # touched - this is what every universe scanned/repriced during this
    # call gets credited to (scan_store's own run_night field, and the
    # admin calendar's bump_scan_calendar day), regardless of how long
    # the run actually takes or what real wall-clock date it's IN
    # PROGRESS at wherever it happens to be right now. Root-caused
    # incident (14-20 Sep 2026): the regular due-scan block starts a run
    # at NIGHTLY_SCAN_UTC_HOUR (20:00 UTC default), and _universes_
    # needing_scan sorts smallest-first, so the largest universe due that
    # night - always the weekday-pinned one, by design - runs LAST. A
    # run that starts at 20:00 UTC and works through several smaller
    # daily universes before reaching a 500-600-ticker weekly-pinned one
    # can easily cross 00:00 UTC by the time that one finishes; the OLD
    # code stamped its admin-calendar marker (and the only "was this
    # scanned tonight" signal _universes_missing_today read) with
    # whatever the wall-clock date was AT THE MOMENT the marker was
    # written - the day AFTER the run started - so a scan that genuinely
    # ran on its scheduled night was recorded as missing, every single
    # week, for every weekday-pinned universe (see H2 below for the
    # other half of why it was always the LARGEST universes hitting
    # this).
    #
    # `run_night` is a parameter, not always self-computed, specifically
    # for the catch-up call site below in _loop(): a catch-up run for a
    # universe missing FROM LAST NIGHT starts executing tonight (or past
    # midnight), but must still be credited to the night it's catching
    # up, not the night it happens to run - so that call site passes its
    # own already-correct `ref_night` in explicitly. The regular due-scan
    # call site passes nothing, so this defaults to "now" at the moment
    # THIS run starts - which is exactly right for it, since a regular
    # run's own start time IS its scheduled night.
    run_night = run_night or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    # Services batch, Part 1 (metric alerts): snapshot every alerted
    # ticker's LAST recorded value before any of tonight's scans touch
    # score_history - see alert_engine.py's module docstring for exactly
    # why this has to happen up front rather than inside the per-universe
    # loop below. A failure here degrades to "no crossing-detection
    # tonight" (>=/<=/becomes alerts still work fine), never blocks the
    # scan itself.
    try:
        import alert_engine
        alert_prev_map = alert_engine.snapshot_previous_values(log=log)
    except Exception as e:
        log(f"[scheduler] alert prev-value snapshot failed: {e}")
        alert_prev_map = {}

    # Commit D (20 Sep 2026): re-price the market-cap ranking (the tail
    # fetch_asx300()/fetch_allords() slice from) BEFORE any universe is
    # scanned tonight, so both AU universes that depend on it see this
    # run's result rather than an earlier, in-process-cached fetch_
    # asx300()/fetch_allords() answer built from yesterday's ranking. A
    # failure here degrades to "tonight's AU scans use whatever ranking
    # was already on file" (nightly_scan.refresh_market_cap_ranking()
    # itself already fails open the same way scanner_engine's own fetch_
    # asx_listed_companies() does), never blocks the scan loop below.
    try:
        nightly_scan.refresh_market_cap_ranking(log=log)
    except Exception as e:
        log(f"[scheduler] market-cap ranking refresh failed: {e}")

    # Commit F (time-critical fix): fetch_asx300()/fetch_allords()/fetch_
    # asx_listed_companies() are st.cache_data(ttl=86400) - same process
    # as this scheduler, so if a web visitor called any of them earlier
    # today BEFORE tonight's refresh above (including catching a None
    # when no ranking existed on disk yet), that stale/None answer stays
    # cached for up to 24h regardless of the fresh file just written -
    # the scan loop below would call get_universe_pool(), hit the same
    # cached None, and tonight's ASX 300/All Ordinaries scans would
    # produce nothing. Clearing these three right after the refresh
    # forces the scan loop's own first call this run to read fresh.
    # _asx_non200_by_marketcap() itself carries no cache decorator (a
    # plain file read - see its own docstring) so it needs no clearing.
    try:
        scanner_engine.fetch_asx300.clear()
        scanner_engine.fetch_allords.clear()
        scanner_engine.fetch_asx_listed_companies.clear()
    except Exception as e:
        log(f"[scheduler] market-cap ranking cache clear failed: {e}")

    # Commit 2 of instruction_financials_income_store_and_top200_guard.md
    # (4 Oct 2026, Director-directed): the budgeted paid pre-pass (way 3
    # of financials_income_store's three fill mechanisms) runs ONCE per
    # nightly run, inside this run's own lock (this function already
    # runs under _record_job's lock - see that call site), BEFORE any
    # universe is scanned tonight, so this same run's scan loop can see
    # a freshly-filled store for a ticker it's about to touch anyway.
    # Ways 1/2 (free) are wired into nightly_scan.analyze_ticker_lite()
    # itself and need no call here. A failure here degrades to "the
    # store doesn't gain anything new tonight" - never blocks the real
    # scan below, same fail-open philosophy as every other pre-loop step
    # in this function.
    try:
        import financials_income_store
        financials_income_store.run_nightly_prepass(cfg["universes"], log=log)
    except Exception as e:
        log(f"[scheduler] financials income pre-pass failed: {e}")

    # The "imported" virtual universe (screen_import_store's TradingView
    # CSV queue - see nightly_scan.run_imported_scan) always runs LAST,
    # after every configured index universe, regardless of where
    # "imported" sits in NIGHTLY_UNIVERSES - it's opportunistic overflow
    # work over an owner-curated watchlist, not something that should
    # delay the regular index scans everything else here depends on.
    ordered = (
        [u for u in cfg["universes"] if u != nightly_scan.IMPORTED_UNIVERSE]
        + [u for u in cfg["universes"] if u == nightly_scan.IMPORTED_UNIVERSE]
    )
    # Part 48.2(c): every ticker scanned tonight, across every universe
    # (real ones and "imported" alike) - the candidate pool the sector-
    # cache top-up draws from after the loop below. Collected here rather
    # than re-derived later since `payload["rows"]` (already in hand per
    # universe) is exactly the "was scanned tonight" fact the top-up
    # needs, and nothing else after this loop still has it this cheaply.
    _tickers_scanned_tonight = []
    # Discovery drop-and-reweight fix, Part 2 (18 Sep 2026): universes
    # scanned attention_lite=True tonight - the candidate pool the
    # attention top-up loop below draws from, same "collected here,
    # consumed after the loop" shape as _tickers_scanned_tonight above.
    _lite_universes_scanned_tonight = []
    # Audit fixes Commit 2 (30 Sep 2026, owner-directed): one state load
    # for the whole loop, one save after it - _record_catchup_outcome()
    # below just mutates it in place per universe, same pattern as every
    # other *_state()/_save_state() pairing in this module.
    _catchup_state = _load_state()
    breaker_tripped = False
    for universe in ordered:
        # Audit fixes Commit 3: checked BETWEEN universes too (on top of
        # the per-ticker check inside run_universe_scan itself) so an
        # abandoned worker stops before even starting the next universe's
        # crumb warm-up, rather than only mid-loop through it.
        if cancel_event is not None and cancel_event.is_set():
            log(f"[scheduler] cancelled before {universe} (abandoned worker asked to stop)")
            break
        # TASK 110 (Director-directed, urgent, 24 Dec 2026): resuming an
        # interrupted run (see _nightly_tail_due()) - this universe was
        # already fully scanned and saved for tonight, so skip the real
        # scan call and feed its already-saved rows into the sector
        # top-up pool instead. Its snapshot/alert/insider-refresh steps
        # already ran in the original attempt - never repeated here, so
        # an alert never fires twice for the same hit.
        if skip_full_scan_for and universe in skip_full_scan_for:
            log(f"[scheduler] {universe}: already saved for {run_night} "
                f"(resuming an interrupted run) - skipping re-scan")
            try:
                import scan_store
                _saved = scan_store.load_scan(universe, allow_private=True)
            except Exception:
                _saved = None
            if _saved and _saved.get("rows"):
                _tickers_scanned_tonight.extend(
                    r.get("Ticker") for r in _saved["rows"] if r.get("Ticker"))
                if _saved.get("attention_lite"):
                    _lite_universes_scanned_tonight.append(universe)
            continue
        _scan_started_at = time.time()
        try:
            if universe == nightly_scan.IMPORTED_UNIVERSE:
                payload = nightly_scan.run_imported_scan(log=log)
            else:
                payload = nightly_scan.run_universe_scan(
                    universe, log=log, run_night=run_night, cancel_event=cancel_event)
                _record_catchup_outcome(
                    universe, succeeded=bool(payload),
                    elapsed_seconds=time.time() - _scan_started_at,
                    state=_catchup_state)
            # AI-readiness Phase 1 (AI_ROADMAP_stocksdeepdive.md): build the
            # public /s/<TICKER> snapshot + /api/v1 data for this universe
            # right after its scan lands - re-shapes rows the scan just
            # computed, no extra network calls. A failure here must never
            # take down the scan it rides on.
            if payload and payload.get("rows"):
                _tickers_scanned_tonight.extend(
                    r.get("Ticker") for r in payload["rows"] if r.get("Ticker"))
                if payload.get("attention_lite"):
                    _lite_universes_scanned_tonight.append(universe)
                # Stage 1b (3 Oct 2026, Director-directed): a private
                # universe's scan is still saved to disk (above, via
                # run_universe_scan() -> scan_store.save_scan(), same as
                # any other universe - the Admin "Private universes"
                # panel needs it) but must never produce a PUBLIC /s/
                # <ticker> page, sitemap entry or public API listing, and
                # must never fire an alert - see this task's own report
                # for the full reader inventory.
                import scan_store
                if scan_store.is_private_universe(universe):
                    log(f"[scheduler] {universe}: private universe - skipping "
                        f"public snapshot build and alert check")
                else:
                    try:
                        import snapshot_store
                        snapshot_store.build_snapshots_from_scan(
                            universe, payload["rows"], log=log)
                    except Exception as e:
                        log(f"[scheduler] snapshot build {universe} failed: {e}")
                    # Services batch, Part 1: evaluate this universe's alerts
                    # right away (queues hits only - nothing is emailed/pushed
                    # here, see the batched send after the loop below).
                    try:
                        import alert_engine
                        alert_engine.check_universe_rows(payload["rows"], alert_prev_map, log=log)
                    except Exception as e:
                        log(f"[scheduler] alert check {universe} failed: {e}")
                # Services batch, Part 2: refresh insider/buyback data for
                # up to INSIDER_NIGHTLY_CAP stale tickers from this
                # universe - see insider_engine.py's own module docstring
                # for why this is capped per universe rather than covering
                # every scanned ticker every night.
                try:
                    import insider_engine
                    insider_engine.refresh_universe(payload["rows"], log=log)
                except Exception as e:
                    log(f"[scheduler] insider refresh {universe} failed: {e}")
            _log_mem(log, f"after scan {universe}")
            _malloc_trim_and_log(log, f"after scan {universe}")
        except nightly_scan.RateLimitCircuitBreaker as e:
            # URGENT Commit 1 (27 Sep 2026, owner-reported): the next
            # universe in `ordered` would hit the exact same throttled
            # address run_universe_scan() just gave up on - so this
            # aborts the REST of tonight's run too (not just this one
            # universe), and records a cool-down every future scan
            # attempt (due-scan or catch-up, this process or a restarted
            # one - the cool-down lives in scheduler_state.json) checks
            # before doing anything - see _loop()'s own two gates and
            # _record_rate_limit_cooldown()'s own docstring. Checked
            # BEFORE the plain Exception clause below (Python tries
            # except clauses in order), so this specific case never
            # falls into the generic "log and move to the next universe"
            # path a RateLimitCircuitBreaker is deliberately NOT that.
            log(f"[scheduler] {e} - aborting the rest of tonight's run too")
            _record_rate_limit_cooldown(log)
            # Audit fixes Commit 2 (30 Sep 2026, owner-directed): a breaker
            # trip means Yahoo itself is actively throttling this process -
            # every remaining yfinance-calling stage below (sector top-up,
            # attention top-up, the alert extra pass, the reprice pass,
            # derived-universe rebuilds) would just re-trip it or, worse,
            # burn through the same address during the cool-down window
            # this cooldown is meant to protect. breaker_tripped guards
            # each of those stages below; the checkpoint for the universe
            # that tripped is deliberately NOT cleared here - see nightly_
            # scan.run_universe_scan()'s own RateLimitCircuitBreaker
            # except-path and scan_checkpoint_store.py's module docstring.
            breaker_tripped = True
            break
        except Exception as e:
            log(f"[scheduler] nightly scan {universe} failed: {e}")
            if universe != nightly_scan.IMPORTED_UNIVERSE:
                _record_catchup_outcome(
                    universe, succeeded=False,
                    elapsed_seconds=time.time() - _scan_started_at,
                    state=_catchup_state)
            _log_mem(log, f"after scan {universe} (failed)")
            _malloc_trim_and_log(log, f"after scan {universe} (failed)")
    # Audit fix A5 / Fable finding T2 (10 Oct 2026): this loop can run
    # for hours, and _catchup_state was loaded ONCE before it started -
    # saving that stale snapshot here would silently discard anything
    # another process (the daily backup job, a manual rescan request,
    # the watchdog) wrote to scheduler_state.json in the meantime.
    # Read-modify-write instead: reload fresh, merge in only the ONE
    # field this loop actually owns (catchup_failures, via _record_
    # catchup_outcome() above), save that - every other key some other
    # writer added or changed during the scan survives untouched.
    _fresh_state = _load_state()
    _fresh_state["catchup_failures"] = _catchup_state.get("catchup_failures", {})
    _save_state(_fresh_state)

    # Audit fixes Commit 2 (30 Sep 2026, owner-directed): every stage
    # below this point calls yfinance (directly or via a re-fetch/re-
    # price path) except the alert/results-day passes, which only read
    # rows already scanned above - so a breaker trip skips the ones that
    # would just re-trip it, and logs exactly what was skipped rather
    # than leaving the owner to infer it from silence.
    #
    # Audit fixes Commit 3 (30 Sep 2026, owner-directed): a cooperative
    # cancel (cancel_event set - see this function's own docstring) skips
    # the SAME stages for the SAME reason - none of them are worth
    # running on a thread the hard-timeout ceiling has already abandoned
    # and asked to stop.
    _cancelled = cancel_event is not None and cancel_event.is_set()
    _skip_post_scan_stages = breaker_tripped or _cancelled
    _skipped_stages = []
    if _skip_post_scan_stages:
        _skipped_stages = [
            "sector top-up", "attention top-up", "reprice pass",
            "derived universes build",
        ]
        _why = "rate-limit breaker tripped" if breaker_tripped else "cancelled (abandoned worker)"
        log(f"[scheduler] {_why} - skipping: {', '.join(_skipped_stages)}")

    # Part 48.2(c): sector-cache top-up, once, over every ticker scanned
    # tonight above - see nightly_scan.run_sector_topup()'s own docstring
    # for the cap/pacing/failure-silent guarantees. Runs strictly after
    # the scan loop (never inside it) since it needs the FULL de-duplicated
    # list of tonight's tickers, not just one universe's, to pick its
    # batch fairly across whichever universes ran tonight.
    if not _skip_post_scan_stages:
        try:
            nightly_scan.run_sector_topup(_tickers_scanned_tonight, log=log)
        except Exception as e:
            log(f"[scheduler] sector top-up failed: {e}")
        # TASK 21 (Director-directed, 25 Oct 2026, memory): every post-
        # scan stage below used to run with no [mem]/trim call at all -
        # a real Railway diagnostic showed fastapi climbing 0.31GB ->
        # 1.19GB across exactly these stages, held until the 23:00
        # selection trim. Logged/trimmed regardless of success/failure
        # above, same "always log this stage's own memory" shape the
        # main scan loop already uses per universe.
        _log_mem(log, "after sector top-up")
        _malloc_trim_and_log(log, "after sector top-up")

    # Discovery drop-and-reweight fix, Part 2 (18 Sep 2026): attention
    # top-up, once per universe that was scanned attention_lite=True
    # tonight above (real universes AND catch-up universes alike - this
    # whole function is what the catch-up block calls too, via the SAME
    # _acquire_job_lock("nightly")-protected path, so nothing extra is
    # needed to cover that case). See nightly_scan.run_attention_topup()'s
    # own docstring for the cap/pacing/failure-silent guarantees - same
    # shape as the sector top-up immediately above. Deliberately placed
    # here, strictly BEFORE _build_derived_universes() further down,
    # which re-reads each parent's scan_store rows fresh off disk - so a
    # derived universe (ASX 100/Small Ords/Russell 3000/etc.) and the
    # home page's "Tonight's top 5" both see the topped-up Long Scores,
    # not the pre-topup ones.
    if not _skip_post_scan_stages:
        for _universe in _lite_universes_scanned_tonight:
            try:
                nightly_scan.run_attention_topup(_universe, log=log)
            except Exception as e:
                log(f"[scheduler] attention top-up {_universe} failed: {e}")
            # TASK 21 (Director-directed, 25 Oct 2026, memory): per
            # universe, not just once for the whole top-up pass - same
            # "process per universe, trim between each" fix as the main
            # scan loop and the reprice pass below, so this loop never
            # accumulates several universes' worth of unfreed memory
            # before the first trim gets a chance to run.
            _log_mem(log, f"after attention top-up {_universe}")
            _malloc_trim_and_log(log, f"after attention top-up {_universe}")

    # Services batch, Part 1: tickers with an active alert that weren't
    # covered by any universe/imported scan above get one lightweight
    # snapshot each, then a single batched email+push covering every hit
    # queued tonight (from the loop above AND this extra pass). Not
    # yfinance-gated: run_extra_ticker_pass() only re-checks rows already
    # scanned above against alert rules, and send_batched_notifications()
    # is a pure Mailgun/push send - neither calls Yahoo, so a breaker trip
    # doesn't skip them.
    try:
        import alert_engine
        alert_engine.run_extra_ticker_pass(alert_prev_map, log=log)
    except Exception as e:
        log(f"[scheduler] alert extra pass failed: {e}")
    # TASK 21 (Director-directed, 25 Oct 2026, memory): see the sector
    # top-up comment above for why every post-scan stage now gets its
    # own [mem]/trim line.
    _log_mem(log, "after alert extra pass")
    _malloc_trim_and_log(log, "after alert extra pass")
    try:
        import alert_engine
        alert_engine.send_batched_notifications(log=log)
    except Exception as e:
        log(f"[scheduler] alert notifications failed: {e}")
    _log_mem(log, "after send_batched_notifications")
    _malloc_trim_and_log(log, "after send_batched_notifications")

    # Services batch, Part 4: results-day re-analysis. Runs every night
    # (cheap - a small local table scan, one live re-score only for a
    # ticker that genuinely reported 1 or 3 days ago) - see
    # results_engine.check_results_day()'s own docstring for the day+1/
    # day+3 pass logic and its idempotency guarantees. Left ungated by
    # breaker_tripped deliberately: it live-rescans only the handful of
    # tickers that reported yesterday/3 days ago, not a yfinance sweep,
    # and the owner needs results-day re-analysis even on a throttled
    # night more than the cool-down needs one more fetch skipped.
    try:
        import results_engine
        results_engine.check_results_day(log=log)
    except Exception as e:
        log(f"[scheduler] results-day check failed: {e}")

    # Part 34 addendum 34.7 (11 Sep 2026): nightly reprice pass - every
    # REAL universe (one with its own cadence entry in NIGHTLY_UNIVERSES,
    # i.e. cfg["universe_cadence"] - derived universes have no cadence
    # entry at all and are rebuilt below instead, never repriced
    # directly) that did NOT get a full scan tonight gets its stored
    # rows' price/MOS/psychology/discovery/value score refreshed via a
    # batch download - see nightly_scan.reprice_universe()'s own
    # docstring. `ordered` (built above) is tonight's actual full-scan
    # list, "imported" excluded since it isn't a scanner_engine universe
    # at all. Runs inside the SAME "nightly" job lock this whole function
    # already executes under (see _loop()'s _acquire_job_lock("nightly")
    # call) and strictly after every full scan above - satisfying the
    # addendum's "same single-process lock... same scheduler slot, after
    # the scans" guard without any extra locking code needed here. Skipped
    # entirely on a breaker trip (audit fixes Commit 2) - reprice_universe()
    # is itself a yfinance batch download, exactly what just got throttled.
    # Incident fix (10 Oct 2026, Andrew-reported): a queued/manual
    # rescan of ONE universe (cfg["is_queued_rescan"], set only by
    # _run_queued_rescan_tick's own call site below) used to still run
    # this full reprice pass against cfg["universe_cadence"] - which is
    # NEVER narrowed to the rescan's own requested universe(s), only
    # cfg["universes"]/`ordered` is - so "scanned_tonight" was just the
    # one rescanned universe and every OTHER real universe (22 of 23 in
    # the 10 Oct incident) got repriced as a side effect of a single-
    # universe rescan: a yfinance batch download the owner never asked
    # for, piled on right after the rescan's own fetches, during the
    # exact window Yahoo was already returning quoteSummary 401s.
    # Skipped here, not throttled: the rescanned universe's OWN rows are
    # already fresh (it just got a full scan), so there is nothing left
    # for a reprice pass to even do within a queued rescan's own
    # requested scope - "reprice only the rescanned universe" resolves
    # to zero universes, never the other 22. The regular scheduled
    # nightly pass (is_queued_rescan unset/False) is completely
    # unaffected - this only changes a queued rescan's own behaviour.
    if not _skip_post_scan_stages and not cfg.get("is_queued_rescan"):
        try:
            scanned_tonight = {u for u in ordered if u != nightly_scan.IMPORTED_UNIVERSE}
            to_reprice = [u for u in cfg.get("universe_cadence", {}).keys() if u not in scanned_tonight]
            if to_reprice:
                log(f"[scheduler] reprice pass: {len(to_reprice)} universe(s) not scanned "
                    f"tonight ({', '.join(to_reprice)})")
                # TASK 21b (Director-directed, 26 Oct 2026, DIAGNOSE
                # ONLY): MEM_DIAG=1 only - see _memdiag_snapshot_and_
                # log()'s own docstring. A no-op (not even a function
                # call cost worth noting) with the switch off.
                _memdiag_snapshot_and_log(log, "before reprice pass")
                # TASK 25 (Director-directed, 31 Oct 2026, part A): the
                # whole per-universe loop now runs in a short-lived
                # CHILD PROCESS by default (_run_reprice_pass_in_child) -
                # see that function's own docstring, and the module
                # comment above _REPRICE_CHILD_TIMEOUT_SECONDS, for why.
                # Falls back to running _reprice_universes_loop() in
                # THIS process, exactly as every night before this task,
                # if the child can't start, crashes, or times out - a
                # reprice is never skipped because of this change. The
                # one parent-side "[mem]" line before/after brackets
                # whichever path ran, so a log search for "[mem]" still
                # shows this process's own RSS staying low even while
                # the per-universe child lines (same format as always)
                # show the real work happening.
                _log_mem(log, "before reprice pass (parent)")
                if not _run_reprice_pass_in_child(to_reprice, run_night, log):
                    log("[scheduler] reprice pass: running in-process (child path unavailable)")
                    _reprice_universes_loop(to_reprice, run_night, log)
                _log_mem(log, "after reprice pass (parent)")
            else:
                log("[scheduler] reprice pass: every real universe was scanned tonight, nothing to reprice")
        except Exception as e:
            log(f"[scheduler] reprice pass failed: {e}")
    elif cfg.get("is_queued_rescan"):
        log("[scheduler] reprice pass: skipped - this is a queued/manual rescan of "
            "a specific universe, not the scheduled nightly pass (incident fix, 10 Oct 2026)")

    # Fix 8c, AI fixes round 2 (2026-08-31) - see _build_derived_
    # universes()'s own docstring above. Skipped on a breaker trip: it
    # only re-filters rows scan_store already has (no network call of
    # its own), but those rows would be incomplete/stale for whichever
    # universe just tripped the breaker and any universe after it in
    # `ordered` that never got a chance to scan - safer to leave a
    # derived universe on its last-good build than rebuild it from a
    # run that was cut short mid-throttle.
    if not _skip_post_scan_stages:
        try:
            _build_derived_universes(log)
        except Exception as e:
            log(f"[scheduler] derived universes build failed: {e}")

    # TASK 21 (Director-directed, 25 Oct 2026, memory, "DAILY RETENTION"):
    # end of the nightly job - clear every constituent/attention-top-up
    # cache this run (and tonight's attention top-up loop above) just
    # filled, then trim, so that memory doesn't sit resident all the way
    # to tomorrow night.
    _clear_nightly_only_caches(log)
    _log_mem(log, "after nightly-only cache clear")
    _malloc_trim_and_log(log, "after nightly-only cache clear")
    # TASK 21b (Director-directed, 26 Oct 2026, DIAGNOSE ONLY): the
    # third of the Director's own 3 named checkpoints, MEM_DIAG=1 only.
    _memdiag_snapshot_and_log(log, "after nightly-only cache clear")


# Fix 8c, AI fixes round 2 (2026-08-31): derived universes (no scan slot
# of their own - see NIGHTLY_UNIVERSES' own docstring above) get their
# scan_store/snapshot_store entries built by filtering an already-
# scanned parent universe's rows down to the correct membership
# (scanner_engine.get_universe_pool() - the exact same live-fetch-with-
# fallback logic the Scanner UI's own "Run Scan" button already uses
# for these universes), rather than a second independent nightly scan.
# Genuinely free: no new network call, no new yfinance/quality/moat
# computation - every row here was already computed scanning the
# parent(s). Called unconditionally at the end of _run_nightly() below
# (not gated on which real universes were due tonight) so a derived
# universe never silently goes stale past scan_store.load_scan()'s own
# 72h cutoff on a night none of its parents happened to need rescanning.
_DERIVED_UNIVERSE_PARENTS = {
    "ASX Small Ordinaries": ["ASX 300", "ASX 200"],
    "ASX 100": ["ASX 200", "ASX 300"],
    "ASX 50": ["ASX 200", "ASX 300"],
    "ASX 20": ["ASX 200", "ASX 300"],
    "S&P 1500": ["S&P 500", "S&P 400 MidCap", "Small Caps (S&P 600)"],
    # Part 34.1/34.2 (11 Sep 2026): AU + US sector universes - same
    # membership-filter mechanism, parent(s) unchanged from what each
    # sector filters ("ASX 300" for AU, "S&P 500" for US - see
    # scanner_engine._ASX_SECTOR_UNIVERSE_MAP/_US_SECTOR_UNIVERSE_MAP).
    "ASX Financials": ["ASX 300", "ASX 200"],
    "ASX Materials & Mining": ["ASX 300", "ASX 200"],
    "ASX Health Care": ["ASX 300", "ASX 200"],
    "ASX Consumer": ["ASX 300", "ASX 200"],
    "ASX Industrials": ["ASX 300", "ASX 200"],
    "ASX A-REITs": ["ASX 300", "ASX 200"],
    "US Technology": ["S&P 500"],
    "US Healthcare": ["S&P 500"],
    "US Financials": ["S&P 500"],
    "US Energy": ["S&P 500"],
    "US Industrials": ["S&P 500"],
    "US Consumer": ["S&P 500"],
    # Part 34.3 (11 Sep 2026): Russell 3000, derived union of the two
    # already-scanned Russell parents - same pattern as S&P 1500 above.
    "Russell 3000": ["Russell 1000", "Russell 2000"],
}

# ASX100 integrity guard fix (30 Sep 2026, owner-directed) - see
# _build_derived_universes()'s own comment at its call site.
_DERIVED_INTEGRITY_DROP_MAX = 3


def _build_derived_universes(log):
    import scan_store
    import scanner_engine
    import snapshot_store

    for universe, parents in _DERIVED_UNIVERSE_PARENTS.items():
        try:
            country = ("Australia" if universe in scanner_engine.AUSTRALIA_UNIVERSES
                       else "USA")
            pool_df, source = scanner_engine.get_universe_pool(country, universe)
            if pool_df is None or pool_df.empty:
                log(f"[scheduler] derived universe {universe}: no membership "
                    f"resolved ({source}), skipping")
                continue
            wanted = set(pool_df["Ticker"])

            row_by_ticker = {}
            for parent in parents:
                payload = scan_store.load_scan(parent)
                if not payload:
                    continue
                for row in payload.get("rows") or []:
                    t = (row.get("Ticker") or "").strip().upper()
                    if t and t not in row_by_ticker:
                        row_by_ticker[t] = row

            rows = [row_by_ticker[t] for t in sorted(wanted) if t in row_by_ticker]
            if not rows:
                log(f"[scheduler] derived universe {universe}: none of its "
                    f"{len(wanted)} members have a scanned parent row yet, skipping")
                continue
            rows.sort(key=lambda r: r.get("Long Score") or 0, reverse=True)

            # ASX100 integrity guard fix (30 Sep 2026, owner-directed,
            # Commit 3 of the growth/Top100 freshness fix): "Derived ASX
            # 100 fails nightly on XYZ.AX not in ASX 200 and the file is
            # frozen at 28 Sep" - a handful of stale/reclassified
            # members used to fail verify_universe_before_save()'s
            # strict-subset check below OUTRIGHT, refusing the whole
            # save and leaving the file frozen at its last good state
            # indefinitely. When the containment violation is SMALL
            # (<= _DERIVED_INTEGRITY_DROP_MAX members not in the
            # parent), drop just those members (logged by name) so the
            # save proceeds with a clean, genuinely-contained list -
            # a real membership drift LARGER than that still refuses
            # exactly as before (below), since that size of mismatch is
            # a real data problem, not a few stragglers. Scoped to the
            # single-parent chain members only (ASX 100/50/20) - never
            # "ASX Small Ordinaries", whose own check is a two-sided
            # sibling comparison (in ASX 300 AND not in ASX 100), not a
            # single "not in the parent" containment check this fix
            # targets.
            if (universe in scanner_engine.UNIVERSE_INTEGRITY_TRACKED_UNIVERSES
                    and universe != "ASX Small Ordinaries"):
                _drop_parent = scanner_engine._UNIVERSE_CONTAINMENT_PARENT.get(universe)
                if _drop_parent is not None:
                    _drop_country = ("Australia" if universe in scanner_engine.AUSTRALIA_UNIVERSES
                                      else "USA")
                    _drop_parent_df, _drop_parent_source = scanner_engine.get_universe_pool(
                        _drop_country, _drop_parent)
                    if _drop_parent_df is not None and not _drop_parent_df.empty:
                        _drop_parent_tickers = set(_drop_parent_df["Ticker"])
                        _outside_rows = [
                            r for r in rows
                            if (r.get("Ticker") or "").strip().upper() not in _drop_parent_tickers
                        ]
                        if _outside_rows and len(_outside_rows) <= _DERIVED_INTEGRITY_DROP_MAX:
                            _dropped = [r.get("Ticker") for r in _outside_rows]
                            log(f"[scheduler] derived universe {universe}: dropping "
                                f"{len(_dropped)} member(s) not in {_drop_parent} "
                                f"(integrity guard): {', '.join(_dropped)}")
                            rows = [
                                r for r in rows
                                if (r.get("Ticker") or "").strip().upper() in _drop_parent_tickers
                            ]

            # Commit 1 (23 Sep 2026, owner-reported): same integrity
            # guard nightly_scan.run_universe_scan() applies to the
            # independently-scanned chain members - see scanner_
            # engine.verify_universe_before_save()'s own docstring.
            # Only the tracked universes among this function's own
            # derived set (Small Ordinaries/100/50/20 - sector
            # universes and Russell 3000/S&P 1500 aren't chain
            # members, so this is a no-op for them). A failing
            # universe is NOT saved - whatever was already on disk
            # stays put, same as the "no membership resolved"/"none
            # of its members have a scanned parent row yet" skips
            # just above.
            _derived_degraded = False
            if universe in scanner_engine.UNIVERSE_INTEGRITY_TRACKED_UNIVERSES:
                import source_health_store
                import alert_engine
                _integrity_source = f"Universe integrity: {universe}"
                _integrity_ok, _integrity_reason = scanner_engine.verify_universe_before_save(
                    universe, [r.get("Ticker") for r in rows], log=log)
                if not _integrity_ok:
                    _integrity_prior = source_health_store.get(_integrity_source)
                    _integrity_was_stale = bool(_integrity_prior and _integrity_prior.get("stale"))
                    source_health_store.record_failure(
                        _integrity_source,
                        {"containment": {"ok": False, "detail": _integrity_reason}},
                        _integrity_reason,
                    )
                    if not _integrity_was_stale:
                        try:
                            alert_engine.send_source_health_alert(
                                _integrity_source,
                                {"containment": {"ok": False, "detail": _integrity_reason}},
                                _integrity_reason,
                            )
                        except Exception as e:
                            log(f"[scheduler] derived universe integrity alert failed for {universe}: {e}")
                    # URGENT (24 Sep 2026, owner-reported): same fix as
                    # nightly_scan.run_universe_scan()'s own matching
                    # guard - never skip a save that has nothing
                    # servable to fall back to. scan_store.load_scan()
                    # is the exact "would the Scanner page actually
                    # serve something right now" test (None on no file
                    # or past its 72h freshness cutoff).
                    _integrity_prior_scan = scan_store.load_scan(universe)
                    if _integrity_prior_scan is None:
                        log(f"[scheduler] derived universe {universe}: integrity guard FAILED - "
                            f"{_integrity_reason} - but nothing servable is on disk - saving "
                            f"anyway, flagged degraded, rather than leaving the page blank.")
                        _derived_degraded = True
                    else:
                        log(f"[scheduler] derived universe {universe}: integrity guard FAILED - "
                            f"{_integrity_reason} - NOT saving; keeping last known good.")
                        continue
                else:
                    source_health_store.record_success(
                        _integrity_source, [],
                        {"containment": {"ok": True, "detail": _integrity_reason}},
                    )

            scan_store.save_scan(universe, rows, f"Derived from {'/'.join(parents)} ({source})",
                                  degraded=_derived_degraded)
            snapshot_store.build_snapshots_from_scan(universe, rows, log=log)
            log(f"[scheduler] derived universe {universe}: {len(rows)}/{len(wanted)} "
                f"members covered from {'/'.join(parents)}")
        except Exception as e:
            log(f"[scheduler] derived universe {universe} failed: {e}")


def _run_digest(log):
    """AI-readiness roadmap Phase 8: this job slot now sends
    weekly_brief_engine's personalised AI brief rather than
    digest_engine's plain table - see weekly_brief_engine.py's own
    docstring. Kept the name _run_digest / the "digest" lock and state
    keys below unchanged (same weekday/hour config, same job-lock
    discipline) since only the content generator changed, not the
    schedule or the single-process coordination around it."""
    try:
        import weekly_brief_engine
        weekly_brief_engine.run_weekly_brief(log=log)
    except Exception as e:
        log(f"[scheduler] weekly brief failed: {e}")


def _run_watchdog(log):
    """AI-readiness roadmap Phase 5: the nightly Portfolio AI watchdog -
    see portfolio_watchdog_engine.py's own docstring for what it does and
    why. Import deferred (a background job's heavy imports shouldn't slow
    every other scheduler tick).

    18 Sep 2026 retry fix: this used to catch-and-log its own failure
    here, so it never raised and the scheduler thread was never at risk -
    but that also meant the watchdog guard in _loop() below had no way to
    tell a failed run from a successful one, and marked the day done
    either way. Now lets the exception propagate instead, so _loop()'s
    guard can persist "done for today" only on real success and retry
    (within its attempt cap) otherwise. The scheduler thread is still
    never at risk from this: _loop()'s own per-tick try/except (and, one
    layer in, the guard's own try/except around this call - see that
    comment) both catch it; only the log text/call site moved."""
    import portfolio_watchdog_engine
    portfolio_watchdog_engine.run_nightly_watchdog(log=log)


def _run_quote_recorder_asx(log):
    """Trading Cost tab, Commit 1: the ASX-local mid-session quote
    sampler - see quote_recorder.py's own module docstring for what it
    records, why (Yahoo's after-hours bid/ask snapshot is junk), and
    the four rejection rules. Deferred import, same shape as every
    other _run_* job above. Runs regardless of ENABLE_TRADING_COST -
    this only writes to quote_snapshot_store's own table, nothing a
    visitor sees changes.

    Lets the exception propagate (same "let it raise" contract as
    _run_watchdog/_run_backup above) so the _loop() guard's retry-cap
    only marks the day done on a genuine success - a bad ticker inside
    the run is already handled without raising (quote_recorder.py's own
    per-ticker try/except), so an exception escaping this far means the
    run as a whole broke, not just one ticker."""
    import quote_recorder
    quote_recorder.run_asx_recorder(log=log)


def _run_quote_recorder_us(log):
    """US-local mid-session quote sampler - see _run_quote_recorder_asx
    above, same contract, same module."""
    import quote_recorder
    quote_recorder.run_us_recorder(log=log)


def _run_quote_recorder_uk(log):
    """UK-local mid-session quote sampler (Stage 1b) - see
    _run_quote_recorder_asx above, same contract, same module. Records
    0 tickers while FTSE 100 stays private (quote_recorder.run_uk_
    recorder()'s own docstring) - that is expected, not a failure."""
    import quote_recorder
    quote_recorder.run_uk_recorder(log=log)


def _run_quote_recorder_tsx(log):
    """TSX-local mid-session quote sampler (Stage 1b), via Yahoo - see
    _run_quote_recorder_asx above, same contract, same module. Records
    0 tickers while TSX Composite stays private - see quote_recorder.
    run_tsx_recorder()'s own docstring."""
    import quote_recorder
    quote_recorder.run_tsx_recorder(log=log)


def _run_quote_recorder_jp(log):
    """Tokyo-local mid-session quote sampler (Stage 1 Japan, Commit B),
    via Yahoo - see _run_quote_recorder_asx above, same contract, same
    module. Records 0 tickers while Nikkei 225 stays private - see
    quote_recorder.run_jp_recorder()'s own docstring."""
    import quote_recorder
    quote_recorder.run_jp_recorder(log=log)


def _run_quote_recorder_euronext(log):
    """Euronext Paris/Amsterdam mid-session quote sampler (TASK 29b,
    Part B2) - see _run_quote_recorder_asx above, same contract, same
    module. This market's roster is Top 200 pool members only - see
    quote_recorder.run_euronext_recorder()'s own docstring."""
    import quote_recorder
    quote_recorder.run_euronext_recorder(log=log)


def _run_quote_recorder_xetra(log):
    """Xetra (Frankfurt) mid-session quote sampler (TASK 29b, Part
    B2) - see _run_quote_recorder_euronext above, same contract."""
    import quote_recorder
    quote_recorder.run_xetra_recorder(log=log)


def _run_quote_recorder_six(log):
    """SIX Swiss Exchange mid-session quote sampler (TASK 29b, Part
    B2) - see _run_quote_recorder_euronext above, same contract."""
    import quote_recorder
    quote_recorder.run_six_recorder(log=log)


def _run_quote_recorder_stockholm(log):
    """Nasdaq Stockholm (OMX) mid-session quote sampler (TASK 29b,
    Part B2) - see _run_quote_recorder_euronext above, same contract."""
    import quote_recorder
    quote_recorder.run_stockholm_recorder(log=log)


def _run_quote_recorder_oslo(log):
    """Oslo Børs mid-session quote sampler (TASK 93, Director-directed,
    4 Dec 2026) - see _run_quote_recorder_euronext above, same
    contract."""
    import quote_recorder
    quote_recorder.run_oslo_recorder(log=log)


def _mark_top100_pending(scan_day, finished_at, reason):
    """Top 100 trigger window fix (owner-approved, 30 Sep 2026, from
    instruction_top100_trigger_window.md): called once a nightly scan
    (the due-scan or catch-up block in _loop() below) has finished
    (ok/warn) OR been abandoned on its own hard timeout - see the
    caller's own TimeoutError handling - recording that `scan_day` (the
    run_night that nightly credited: `today` for a due-scan, `ref_
    night` for a catch-up) is now waiting for its own Top 100
    selection/scoring pass. _top100_trigger_due() below reads this back.

    Problem this closes (scheduler_engine.py ~:3000, pre-fix): the old
    trigger was a plain `now.hour >= top100_hour`, evaluated on
    whatever tick happens to run next - a scan that overruns past
    00:00 UTC hands control back with now.hour==0, that test fails,
    and Top 100 for that night's scan silently doesn't run until
    23:00 UTC the NEXT day. Keying the trigger off "a scan day is
    waiting" rather than "the clock says 23:00" means an overrun
    night fires on the very first tick after the scan finishes,
    same scan_day, never skipped - see _top100_trigger_due()'s own
    docstring for the exact window math.

    `reason` is "completed" (a normal ok/warn finish) or "timeout"
    (the nightly hit its own hard timeout and was abandoned - point 2
    of the instruction's "safety net": Top 100 still runs on whatever
    was saved, rather than silently never running for that night) -
    read back by the trigger block to log "Top 100 running after a
    timed-out nightly" when it actually fires for that case.

    Always overwrites any PRIOR pending scan_day - only the most
    recently completed/abandoned nightly matters for what Top 100
    should select from next; a scan_day that was already superseded
    (e.g. two catch-ups for different nights in the same window) never
    needed its own separate Top 100 run."""
    state = _load_state()
    state["top100_pending_for"] = scan_day
    state["top100_pending_finished_at"] = finished_at.strftime("%H:%M")
    state["top100_pending_reason"] = reason
    _save_state(state)


def _top100_trigger_due(state, now, top100_hour):
    """True if the Top 100 job should fire on this tick - see
    _mark_top100_pending()'s own docstring for how `state["top100_
    pending_for"]` gets set (by the due-scan/catch-up blocks in
    _loop() below, on nightly completion or hard-timeout abandonment).

    Fires the first tick where BOTH:
      (a) a nightly has credited a scan_day Top 100 hasn't run for yet
          (top100_pending_for is set and != last_top100_date), AND
      (b) `now` has reached that scan_day's own top100_hour gate (UTC).

    On a normal night this is exactly 23:00 UTC the same day, same as
    the old plain now.hour>=top100_hour test. On a night whose nightly
    overran past 00:00 UTC, scan_day is still the PREVIOUS day (the
    run_night the nightly itself credited, captured before midnight -
    see nightly_scan.py's own run_night handling), so `now` (already
    past midnight) is already past yesterday's own 23:00 gate and this
    returns True on the very first tick after the scan releases the
    lock - never skipping a day, never waiting for tomorrow's 23:00.

    Deliberately does NOT read whether the "nightly" job lock is
    currently held, or anything else about whether a scan is actively
    running - this window has to be correct standing entirely on its
    own (top100_pending_for/now/last_top100_date), not because the
    scheduler loop happens to be single-threaded and blocked while a
    scan runs. A tick evaluated WHILE a scan is still in progress
    correctly returns False here (top100_pending_for isn't set yet,
    regardless of the wall-clock hour) - see this module's own test
    file for that exact case."""
    pending_for = state.get("top100_pending_for")
    if not pending_for or state.get("last_top100_date") == pending_for:
        return False
    gate = datetime.strptime(pending_for, "%Y-%m-%d").replace(
        hour=top100_hour, minute=0, second=0, microsecond=0, tzinfo=timezone.utc)
    return now >= gate


def _rising_stars_trigger_due(state, now, hour=0, minute=30):
    """TASK 90 (Director-directed, owner-approved 3 Dec 2026) - "Top
    20 Rising Stars": True if the Rising Stars job should fire on
    this tick. Same shape as _top100_trigger_due() just above, with
    one difference - the gate is the day AFTER rising_stars_pending_
    for (state["rising_stars_pending_for"], set by _run_top100_job_
    if_due() the moment that same night's Top 200 selection succeeds -
    see that call site's own comment), not that same day: the Top 200
    job's own gate (cfg["top100_hour"], default 23 UTC) fires LATE in
    the scan_day's own calendar day and commonly finishes just past
    midnight, so "00:30 UTC, only after that night's Top 200 selection
    has finished" (the task's own wording) always lands on the
    CALENDAR DAY AFTER scan_day, never that same day's own 00:30
    (which would already be hours before the Top 200 job even starts).

    Fires the first tick where BOTH:
      (a) a Top 200 selection has credited a scan_day Rising Stars
          hasn't run for yet (rising_stars_pending_for is set and !=
          last_rising_stars_date), AND
      (b) `now` has reached scan_day+1's own hour:minute gate (UTC)."""
    pending_for = state.get("rising_stars_pending_for")
    if not pending_for or state.get("last_rising_stars_date") == pending_for:
        return False
    gate = (datetime.strptime(pending_for, "%Y-%m-%d") + timedelta(days=1)).replace(
        hour=hour, minute=minute, second=0, microsecond=0, tzinfo=timezone.utc)
    return now >= gate


_COMMODITIES_HOUR = 2
_COMMODITIES_MINUTE = 0


def _commodities_trigger_due(state, now, hour=_COMMODITIES_HOUR, minute=_COMMODITIES_MINUTE):
    """TASK 105 (Commodities, 18 Dec 2026) - True on the first tick
    each UTC calendar day at/after hour:minute, if today's run hasn't
    already happened. Unlike _top100_trigger_due()/_rising_stars_
    trigger_due() above, this is a genuinely standalone daily job -
    its own data source (Yahoo futures/proxy tickers via commodities_
    engine.py), with NO dependency on the main nightly scan completing
    first - so it's gated purely by wall-clock time, never another
    job's own pending_for flag. 02:00 UTC is clear of the main scan's
    usual window and well before the Top 100/Rising Stars jobs."""
    today = now.strftime("%Y-%m-%d")
    if state.get("last_commodities_date") == today:
        return False
    gate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return now >= gate


def _run_commodities_job_if_due(state, now, log, log_error=None):
    """Fetches every commodity's price and checks every commodity's
    weekly AI-refresh cadence (commodities_engine.run_nightly_job() -
    see that function's own docstring; it isolates every per-commodity
    failure internally, same as every other once-a-night job in this
    module). Own lock ("commodities"), never colliding with top100/
    rising_stars/backup/volume_check above - a failure here can never
    affect any other job, and a page visit never reaches any of this
    (commodities_render.py only ever reads commodities_store.py)."""
    log_error = log_error or log
    if not _commodities_trigger_due(state, now):
        return
    today = now.strftime("%Y-%m-%d")
    # TASK 110 (Director-directed, urgent, 24 Dec 2026): same attempts-
    # cap shape _run_rising_stars_job_if_due() already uses - a run that
    # dies mid-job leaves last_commodities_date unset, so its own lock's
    # stale-heartbeat self-heal would otherwise let it retry unboundedly
    # many times across one day; this caps it at _DAILY_JOB_RETRY_CAP,
    # same as every other once-a-night job.
    _commodities_attempts = state.get("commodities_attempts", {})
    _n_commodities_today = _commodities_attempts.get(today, 0)
    if _n_commodities_today >= _DAILY_JOB_RETRY_CAP:
        log(f"[scheduler] Commodities for {today} skipped - already "
            f"attempted {_DAILY_JOB_RETRY_CAP}/{_DAILY_JOB_RETRY_CAP} times")
        return
    if not _acquire_job_lock("commodities", log):
        log("[scheduler] Commodities job skipped - another process already holds the lock")
        return
    try:
        state = _load_state()
        state["commodities_attempts"] = {today: _n_commodities_today + 1}
        _save_state(state)
        _mark_job_started("commodities", today, datetime.now(timezone.utc))
        import commodities_engine
        log(f"[scheduler] Commodities job due for {today} "
            f"[attempt {_n_commodities_today + 1}/{_DAILY_JOB_RETRY_CAP}]")
        _record_job("commodities", log,
                    lambda lg: commodities_engine.run_nightly_job(now=now, log=lg),
                    log_error=log_error)
        state = _load_state()
        state["last_commodities_date"] = today
        _save_state(state)
        _clear_job_started("commodities")
    except Exception as e:
        log_error(f"[scheduler] Commodities job failed: {e}")
    finally:
        _release_job_lock("commodities")


_INDUSTRIES_AI_HOUR = 2
_INDUSTRIES_AI_MINUTE = 30


def _industries_ai_trigger_due(state, now, hour=_INDUSTRIES_AI_HOUR, minute=_INDUSTRIES_AI_MINUTE):
    """TASK 107 sections 4/5 (19 Dec 2026): True on the first tick each
    UTC calendar day at/after hour:minute, if today's run hasn't
    already happened - the SAME daily wall-clock shape as _commodities_
    trigger_due() (02:30 UTC, just after commodities' own 02:00 UTC
    slot, before Top 100/Rising Stars). The AI explanation pipeline
    needs a DAILY tick of its own (never the weekly label checkpoint
    below) so an in-flight Batches API submission is never left
    un-polled for up to a week - refresh_due()'s own per-industry
    rules (14-day staleness / direction change / at-most-weekly) are
    what actually gate how often any one industry is SUBMITTED,
    independent of how often this trigger itself fires."""
    today = now.strftime("%Y-%m-%d")
    if state.get("last_industries_ai_date") == today:
        return False
    gate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return now >= gate


def _run_industries_ai_job_if_due(state, now, log, log_error=None):
    """Polls/submits the Industries AI explanation Batches API job
    (industries_ai_engine.run_nightly_ai_job() - see that module's own
    docstring; it isolates every per-industry failure internally). Own
    lock ("industries_ai"), never colliding with the weekly label job
    above or any other job."""
    log_error = log_error or log
    if not _industries_ai_trigger_due(state, now):
        return
    today = now.strftime("%Y-%m-%d")
    # TASK 110 (Director-directed, urgent, 24 Dec 2026): same attempts-
    # cap shape as every other once-a-night job.
    _industries_ai_attempts = state.get("industries_ai_attempts", {})
    _n_industries_ai_today = _industries_ai_attempts.get(today, 0)
    if _n_industries_ai_today >= _DAILY_JOB_RETRY_CAP:
        log(f"[scheduler] Industries AI for {today} skipped - already "
            f"attempted {_DAILY_JOB_RETRY_CAP}/{_DAILY_JOB_RETRY_CAP} times")
        return
    if not _acquire_job_lock("industries_ai", log):
        log("[scheduler] Industries AI job skipped - another process already holds the lock")
        return
    try:
        state = _load_state()
        state["industries_ai_attempts"] = {today: _n_industries_ai_today + 1}
        _save_state(state)
        _mark_job_started("industries_ai", today, datetime.now(timezone.utc))
        import industries_ai_engine
        log(f"[scheduler] Industries AI job due for {today} "
            f"[attempt {_n_industries_ai_today + 1}/{_DAILY_JOB_RETRY_CAP}]")
        _record_job("industries_ai", log,
                    lambda lg: industries_ai_engine.run_nightly_ai_job(now=now, log=lg),
                    log_error=log_error)
        state = _load_state()
        state["last_industries_ai_date"] = today
        _save_state(state)
        _clear_job_started("industries_ai")
    except Exception as e:
        log_error(f"[scheduler] Industries AI job failed: {e}")
    finally:
        _release_job_lock("industries_ai")


_TEMP_SETBACK_HOUR = 1
_TEMP_SETBACK_MINUTE = 30


_temp_setback_waiting_for_rising_stars_logged = False


def _rising_stars_completed_for_pending_scan_day(state, now, log=None):
    """TASK 108C (Director-directed, 24 Dec 2026): True iff a Top 100
    scan_day is currently owed its own Rising Stars run
    (state["rising_stars_pending_for"] is set - see _rising_stars_
    trigger_due()'s own docstring for how it gets set), that pending
    scan_day is actually LAST NIGHT's or tonight's (today UTC minus 1
    day, or today - never an older day), AND that same scan_day's
    Rising Stars run has actually finished (state["last_rising_stars_
    date"] - set ONLY on success, by _run_rising_stars_job_if_due(),
    never cleared - equals it).

    False with no pending scan_day at all (nothing to wait for - the
    normal "the whole pipeline hasn't started tonight" case, not an
    error), and False while pending_for is set but last_rising_stars_
    date is still an older day (still running, failed, or not yet
    attempted) - never a stale/yesterday's completion.

    TASK 108C Director fix (24 Dec 2026): a STALE pending_for - older
    than yesterday - also fails here, now logged once (not every
    tick, via the same global-flag pattern _queued_quality_v2_refresh_
    lock_skip_logged above uses). Without this, a night Top 100 didn't
    run at all leaves rising_stars_pending_for/last_rising_stars_date
    both still equal to some OLDER scan_day - this function would
    otherwise keep saying "completed" for that stale day forever, and
    Step 1 would run on old, already-stale lists instead of waiting
    for tonight's real Top 100/Rising Stars run."""
    global _temp_setback_waiting_for_rising_stars_logged
    pending_for = state.get("rising_stars_pending_for")
    if not pending_for:
        _temp_setback_waiting_for_rising_stars_logged = False
        return False
    today = now.strftime("%Y-%m-%d")
    yesterday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    if pending_for not in (today, yesterday):
        if log is not None and not _temp_setback_waiting_for_rising_stars_logged:
            log("[scheduler] Temporary Setback Step 1 waiting for tonight's Rising Stars")
            _temp_setback_waiting_for_rising_stars_logged = True
        return False
    completed = state.get("last_rising_stars_date") == pending_for
    if completed:
        _temp_setback_waiting_for_rising_stars_logged = False
    return completed


def _temp_setback_trigger_due(state, now, log=None, hour=_TEMP_SETBACK_HOUR, minute=_TEMP_SETBACK_MINUTE):
    """TASK 108C (Director-directed, 24 Dec 2026): True on the first
    tick each UTC calendar day at/after hour:minute, if today's run
    hasn't already happened AND that night's Rising Stars job has
    actually completed FOR LAST NIGHT'S (or tonight's) scan_day
    (_rising_stars_completed_for_pending_scan_day() above) - moved
    from 03:00 UTC to 01:30 UTC (11:30 Brisbane), early enough that it
    can no longer simply assume Top 100/Rising Stars already finished
    by wall-clock ordering alone (the old 03:00 UTC reasoning), so it
    now waits on Rising Stars' own completion directly. Returning
    False here when Rising Stars hasn't finished yet (or completed for
    a stale scan_day) is indistinguishable, from the caller's own
    side, from "not due yet" - _run_temp_setback_job_if_due() never
    sees this tick at all, so it can't increment temp_setback's own
    attempts counter for it; the job is simply retried on a later tick
    once this condition (or the time gate) is satisfied, same as any
    other day it isn't due yet, never burning one of its own daily
    attempts waiting."""
    today = now.strftime("%Y-%m-%d")
    if state.get("last_temp_setback_date") == today:
        return False
    gate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if now < gate:
        return False
    return _rising_stars_completed_for_pending_scan_day(state, now, log=log)


def _run_temp_setback_job_if_due(state, now, log, log_error=None):
    """TASK 108B Step 1 - runs temp_setback_engine.run_step1_nightly()
    (builds the assessed universe from every Top 200 page tab's own
    saved data, runs temporary_setback.check() for each, using support_
    levels_job's own stored weekly closes for price wherever available
    - see that function's own docstring). Own lock ("temp_setback"),
    never colliding with any other job above."""
    log_error = log_error or log
    if not _temp_setback_trigger_due(state, now, log):
        return
    today = now.strftime("%Y-%m-%d")
    # TASK 110 (Director-directed, urgent, 24 Dec 2026): same attempts-
    # cap shape as every other once-a-night job.
    _temp_setback_attempts = state.get("temp_setback_attempts", {})
    _n_temp_setback_today = _temp_setback_attempts.get(today, 0)
    if _n_temp_setback_today >= _DAILY_JOB_RETRY_CAP:
        log(f"[scheduler] Temporary Setback Step 1 for {today} skipped - already "
            f"attempted {_DAILY_JOB_RETRY_CAP}/{_DAILY_JOB_RETRY_CAP} times")
        return
    if not _acquire_job_lock("temp_setback", log):
        log("[scheduler] Temporary Setback job skipped - another process already holds the lock")
        return
    try:
        state = _load_state()
        state["temp_setback_attempts"] = {today: _n_temp_setback_today + 1}
        _save_state(state)
        _mark_job_started("temp_setback", today, datetime.now(timezone.utc))
        import temp_setback_engine
        log(f"[scheduler] Temporary Setback Step 1 job due for {today} "
            f"[attempt {_n_temp_setback_today + 1}/{_DAILY_JOB_RETRY_CAP}]")
        _record_job("temp_setback", log,
                    lambda lg: temp_setback_engine.run_step1_nightly(now=now, log=lg),
                    log_error=log_error)
        state = _load_state()
        state["last_temp_setback_date"] = today
        _save_state(state)
        _clear_job_started("temp_setback")
    except Exception as e:
        log_error(f"[scheduler] Temporary Setback Step 1 job failed: {e}")
    finally:
        _release_job_lock("temp_setback")


_TEMP_SETBACK_AI_HOUR = 1
_TEMP_SETBACK_AI_MINUTE = 45


def _temp_setback_ai_trigger_due(state, now, hour=_TEMP_SETBACK_AI_HOUR, minute=_TEMP_SETBACK_AI_MINUTE):
    """TASK 108C (Director-directed, 24 Dec 2026): True on the first
    tick each UTC calendar day at/after hour:minute, if today's run
    hasn't already happened AND today's Step 1 (Temporary Setback,
    _run_temp_setback_job_if_due()) has itself already completed
    TODAY (state["last_temp_setback_date"] == today) - moved from
    03:30 to 01:45 UTC, 15 minutes after Step 1's own new 01:30 UTC
    slot (same gap as before), same "daily poll/submit tick,
    independent of the weekly AI cadence itself" shape as _industries_
    ai_trigger_due(). No Rising-Stars dependency of ITS OWN - it only
    reads what Step 1 already saved, same as the Director's own spec -
    but it must wait for THAT SAME DAY's Step 1, not merely any past
    one.

    TASK 108C Director fix (24 Dec 2026): before this fix, Step 2 had
    no dependency on Step 1 at all - if Rising Stars (and so Step 1)
    ran late, Step 2 would still fire at its own 01:45 UTC gate and be
    marked done for the day, reading YESTERDAY's Step 1 results
    (last_temp_setback_date from a prior day) rather than waiting for
    today's. Returning False here when Step 1 hasn't completed today
    is indistinguishable, from the caller's own side, from "not due
    yet" - _run_temp_setback_ai_job_if_due() never sees this tick at
    all, so it doesn't burn one of its own daily attempts waiting; it
    is simply retried on a later tick once Step 1 finishes (or a later
    day's own gate passes).

    TASK 108E (25 Dec 2026): temp_setback_ai_engine.submit_temp_setback_
    batch()'s own per-company event-driven triggers (new passer, new
    published results, a further price fall, or a 30-day safety net)
    are what actually gate how often any one company is SUBMITTED,
    independent of how often this daily trigger fires."""
    today = now.strftime("%Y-%m-%d")
    if state.get("last_temp_setback_ai_date") == today:
        return False
    gate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if now < gate:
        return False
    return state.get("last_temp_setback_date") == today


def _run_temp_setback_ai_job_if_due(state, now, log, log_error=None):
    """Polls/submits the Temporary Setback Step 2 cause-explanation
    Batches API job (temp_setback_ai_engine.run_nightly_ai_job() - see
    that module's own docstring; it isolates every per-company failure
    internally). Own lock ("temp_setback_ai"), never colliding with the
    Step 1 job above or any other job."""
    log_error = log_error or log
    if not _temp_setback_ai_trigger_due(state, now):
        return
    today = now.strftime("%Y-%m-%d")
    # TASK 110 (Director-directed, urgent, 24 Dec 2026): same attempts-
    # cap shape as every other once-a-night job.
    _temp_setback_ai_attempts = state.get("temp_setback_ai_attempts", {})
    _n_temp_setback_ai_today = _temp_setback_ai_attempts.get(today, 0)
    if _n_temp_setback_ai_today >= _DAILY_JOB_RETRY_CAP:
        log(f"[scheduler] Temporary Setback AI for {today} skipped - already "
            f"attempted {_DAILY_JOB_RETRY_CAP}/{_DAILY_JOB_RETRY_CAP} times")
        return
    if not _acquire_job_lock("temp_setback_ai", log):
        log("[scheduler] Temporary Setback AI job skipped - another process already holds the lock")
        return
    try:
        state = _load_state()
        state["temp_setback_ai_attempts"] = {today: _n_temp_setback_ai_today + 1}
        _save_state(state)
        _mark_job_started("temp_setback_ai", today, datetime.now(timezone.utc))
        import temp_setback_ai_engine
        log(f"[scheduler] Temporary Setback Step 2 (AI) job due for {today} "
            f"[attempt {_n_temp_setback_ai_today + 1}/{_DAILY_JOB_RETRY_CAP}]")
        _record_job("temp_setback_ai", log,
                    lambda lg: temp_setback_ai_engine.run_nightly_ai_job(now=now, log=lg),
                    log_error=log_error)
        state = _load_state()
        state["last_temp_setback_ai_date"] = today
        _save_state(state)
        _clear_job_started("temp_setback_ai")
    except Exception as e:
        log_error(f"[scheduler] Temporary Setback AI job failed: {e}")
    finally:
        _release_job_lock("temp_setback_ai")


def _run_temp_setback_v2_ai_job_if_due(state, now, log, log_error=None):
    """TASK 115B (Director-directed, 25 Dec 2026, Part B) - "Temporary
    setback V2"'s own nightly AI job (temp_setback_v2_ai_engine.
    run_nightly_ai_job()). SAME trigger-due gate as V1's own Step 2
    job above (_temp_setback_ai_trigger_due() - "today's Step 1 has
    itself already completed today", reused directly rather than a
    second copy, since V2 depends on the EXACT same Step 1 completion
    V1 does) and the SAME once-a-day attempts cap shape, but its OWN
    state keys (temp_setback_v2_ai_attempts/last_temp_setback_v2_ai_
    date) and its OWN lock ("temp_setback_v2_ai") - never colliding
    with V1's own job, or counting against its own daily attempt
    budget. Safe to call every tick even with TEMP_SETBACK_V2_LIVE
    off - run_nightly_ai_job() itself is a no-op in that case (poll
    finds no batch state, submit refuses) - "V2 off -> nightly
    unchanged" is therefore true by construction, not by this
    function skipping the call."""
    log_error = log_error or log
    if not _temp_setback_ai_trigger_due(state, now):
        return
    today = now.strftime("%Y-%m-%d")
    _temp_setback_v2_ai_attempts = state.get("temp_setback_v2_ai_attempts", {})
    _n_temp_setback_v2_ai_today = _temp_setback_v2_ai_attempts.get(today, 0)
    if _n_temp_setback_v2_ai_today >= _DAILY_JOB_RETRY_CAP:
        log(f"[scheduler] Temporary Setback V2 AI for {today} skipped - already "
            f"attempted {_DAILY_JOB_RETRY_CAP}/{_DAILY_JOB_RETRY_CAP} times")
        return
    if not _acquire_job_lock("temp_setback_v2_ai", log):
        log("[scheduler] Temporary Setback V2 AI job skipped - another process already holds the lock")
        return
    try:
        state = _load_state()
        state["temp_setback_v2_ai_attempts"] = {today: _n_temp_setback_v2_ai_today + 1}
        _save_state(state)
        _mark_job_started("temp_setback_v2_ai", today, datetime.now(timezone.utc))
        import temp_setback_v2_ai_engine
        log(f"[scheduler] Temporary Setback V2 AI job due for {today} "
            f"[attempt {_n_temp_setback_v2_ai_today + 1}/{_DAILY_JOB_RETRY_CAP}]")
        _record_job("temp_setback_v2_ai", log,
                    lambda lg: temp_setback_v2_ai_engine.run_nightly_ai_job(now=now, log=lg),
                    log_error=log_error)
        state = _load_state()
        state["last_temp_setback_v2_ai_date"] = today
        _save_state(state)
        _clear_job_started("temp_setback_v2_ai")
    except Exception as e:
        log_error(f"[scheduler] Temporary Setback V2 AI job failed: {e}")
    finally:
        _release_job_lock("temp_setback_v2_ai")


_CYCLICAL_GEMS_HOUR = 2
_CYCLICAL_GEMS_MINUTE = 0


def _cyclical_gems_trigger_due(state, now, log=None, hour=_CYCLICAL_GEMS_HOUR, minute=_CYCLICAL_GEMS_MINUTE):
    """TASK 116 (Director-directed, 26 Dec 2026): "daily, after Rising
    Stars" (item 2) - same shape as _temp_setback_trigger_due() just
    above (gated on _rising_stars_completed_for_pending_scan_day(), not
    merely on wall-clock ordering), moved 30 minutes later (02:00 UTC)
    so it never races Temporary setback's own 01:30 UTC Step 1 for the
    same underlying scan-day data, even though the two pipelines don't
    actually depend on each other's OUTPUT (only temp_setback_engine.
    assessed_universe() reads Cyclical gems' own live membership check,
    never its SAVED state, which is Step 0's own "no scheduling
    dependency needed" design - see that function's own docstring)."""
    today = now.strftime("%Y-%m-%d")
    if state.get("last_cyclical_gems_date") == today:
        return False
    gate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if now < gate:
        return False
    return _rising_stars_completed_for_pending_scan_day(state, now, log=log)


def _run_cyclical_gems_job_if_due(state, now, log, log_error=None):
    """TASK 116 Step 1/2 - runs cyclical_gems_engine.run_step1_nightly()
    (builds Step 0 from rising_stars_engine.eligible_candidates(), runs
    the six checks, ranks the top 20). Own lock ("cyclical_gems"), never
    colliding with any other job above."""
    log_error = log_error or log
    if not _cyclical_gems_trigger_due(state, now, log):
        return
    today = now.strftime("%Y-%m-%d")
    _cyclical_gems_attempts = state.get("cyclical_gems_attempts", {})
    _n_cyclical_gems_today = _cyclical_gems_attempts.get(today, 0)
    if _n_cyclical_gems_today >= _DAILY_JOB_RETRY_CAP:
        log(f"[scheduler] Cyclical gems Step 1 for {today} skipped - already "
            f"attempted {_DAILY_JOB_RETRY_CAP}/{_DAILY_JOB_RETRY_CAP} times")
        return
    if not _acquire_job_lock("cyclical_gems", log):
        log("[scheduler] Cyclical gems job skipped - another process already holds the lock")
        return
    try:
        state = _load_state()
        state["cyclical_gems_attempts"] = {today: _n_cyclical_gems_today + 1}
        _save_state(state)
        _mark_job_started("cyclical_gems", today, datetime.now(timezone.utc))
        import cyclical_gems_engine
        log(f"[scheduler] Cyclical gems Step 1 job due for {today} "
            f"[attempt {_n_cyclical_gems_today + 1}/{_DAILY_JOB_RETRY_CAP}]")
        _record_job("cyclical_gems", log,
                    lambda lg: cyclical_gems_engine.run_step1_nightly(now=now, log=lg),
                    log_error=log_error)
        state = _load_state()
        state["last_cyclical_gems_date"] = today
        _save_state(state)
        _clear_job_started("cyclical_gems")
    except Exception as e:
        log_error(f"[scheduler] Cyclical gems Step 1 job failed: {e}")
    finally:
        _release_job_lock("cyclical_gems")


_CYCLICAL_GEMS_AI_HOUR = 2
_CYCLICAL_GEMS_AI_MINUTE = 15


def _cyclical_gems_ai_trigger_due(state, now, hour=_CYCLICAL_GEMS_AI_HOUR, minute=_CYCLICAL_GEMS_AI_MINUTE):
    """TASK 116 Step 3 - same "waits for THIS SAME DAY's Step 1" shape
    as _temp_setback_ai_trigger_due()."""
    today = now.strftime("%Y-%m-%d")
    if state.get("last_cyclical_gems_ai_date") == today:
        return False
    gate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if now < gate:
        return False
    return state.get("last_cyclical_gems_date") == today


def _run_cyclical_gems_ai_job_if_due(state, now, log, log_error=None):
    """Polls/submits the Cyclical gems Step 3 verdict Batches API job
    (cyclical_gems_ai_engine.run_nightly_ai_job()). Own lock
    ("cyclical_gems_ai")."""
    log_error = log_error or log
    if not _cyclical_gems_ai_trigger_due(state, now):
        return
    today = now.strftime("%Y-%m-%d")
    _cyclical_gems_ai_attempts = state.get("cyclical_gems_ai_attempts", {})
    _n_cyclical_gems_ai_today = _cyclical_gems_ai_attempts.get(today, 0)
    if _n_cyclical_gems_ai_today >= _DAILY_JOB_RETRY_CAP:
        log(f"[scheduler] Cyclical gems AI for {today} skipped - already "
            f"attempted {_DAILY_JOB_RETRY_CAP}/{_DAILY_JOB_RETRY_CAP} times")
        return
    if not _acquire_job_lock("cyclical_gems_ai", log):
        log("[scheduler] Cyclical gems AI job skipped - another process already holds the lock")
        return
    try:
        state = _load_state()
        state["cyclical_gems_ai_attempts"] = {today: _n_cyclical_gems_ai_today + 1}
        _save_state(state)
        _mark_job_started("cyclical_gems_ai", today, datetime.now(timezone.utc))
        import cyclical_gems_ai_engine
        log(f"[scheduler] Cyclical gems Step 3 (AI) job due for {today} "
            f"[attempt {_n_cyclical_gems_ai_today + 1}/{_DAILY_JOB_RETRY_CAP}]")
        _record_job("cyclical_gems_ai", log,
                    lambda lg: cyclical_gems_ai_engine.run_nightly_ai_job(now=now, log=lg),
                    log_error=log_error)
        state = _load_state()
        state["last_cyclical_gems_ai_date"] = today
        _save_state(state)
        _clear_job_started("cyclical_gems_ai")
    except Exception as e:
        log_error(f"[scheduler] Cyclical gems AI job failed: {e}")
    finally:
        _release_job_lock("cyclical_gems_ai")


_DEPS_ALERT_CHECK_HOUR = 5
_DEPS_ALERT_CHECK_MINUTE = 0


def _deps_alert_check_trigger_due(state, now, hour=_DEPS_ALERT_CHECK_HOUR,
                                   minute=_DEPS_ALERT_CHECK_MINUTE):
    """True on the first tick each UTC calendar day at/after hour:
    minute, if today's check hasn't already run - same daily
    wall-clock shape as _industries_ai_trigger_due() above."""
    today = now.strftime("%Y-%m-%d")
    if state.get("last_deps_alert_check_date") == today:
        return False
    gate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return now >= gate


def _run_deps_alert_check_if_due(state, now, log, log_error=None):
    """Director fix round (28 Dec 2026), TASK 121B PART B4/B5: dependency_
    check_store.is_red() already treats "no report arrived in over
    STALE_DAYS_THRESHOLD days" as red, same as a bad/outdated one -
    but the PART B5 push itself only ever fired from inside server.py's
    own report-arrival endpoint, which by construction never runs again
    once the weekly GitHub Actions workflow goes silent (a missing/
    rotated ADMIN_REFRESH_KEY secret, the workflow disabled, or failing
    before it can POST). This is the ONLY thing that can still catch
    that silent case and push the owner's phone about it. A single
    cheap read (dependency_check_store.is_red()) plus, at most, one
    already-capped push (dependency_check_store.maybe_push_alert()'s
    own alerts_sent_today() < MAX_ALERTS_PER_DAY guard) - no lock or
    attempts-cap needed, unlike the heavier nightly jobs above: this
    can never do partial/unsafe work if interrupted mid-tick, so a
    missed day just means tomorrow's tick checks again."""
    log_error = log_error or log
    if not _deps_alert_check_trigger_due(state, now):
        return
    today = now.strftime("%Y-%m-%d")
    try:
        import dependency_check_store
        dependency_check_store.maybe_push_alert(log=log)
        state = _load_state()
        state["last_deps_alert_check_date"] = today
        _save_state(state)
    except Exception as e:
        log_error(f"[scheduler] Dependency-check alert tick failed: {e}")


def _industries_trigger_due(state, now):
    """TASK 107 (Industries, 19 Dec 2026): True on the first tick
    at/after the most recent Saturday 23:00 UTC checkpoint, if this
    week's run hasn't already happened. SAME checkpoint shape as
    commodities_engine._most_recent_saturday_2300_utc() (reused
    directly, not re-derived here) - but this is a genuinely WEEKLY
    job (the label calc itself needs only once-a-week data, unlike
    commodities' own daily price fetch), so it's gated purely by
    "has this week's checkpoint already run", never a daily flag.
    No dependency on the main nightly scan or support_levels_job
    completing first - industries_weekly_closes is filled continuously,
    every night, by support_levels_job's own hook, independent of when
    this job itself ticks."""
    import commodities_engine

    checkpoint = commodities_engine._most_recent_saturday_2300_utc(now)
    last = state.get("last_industries_checkpoint")
    if last == checkpoint.isoformat():
        return False
    return now >= checkpoint


def _run_industries_job_if_due(state, now, log, log_error=None):
    """Classifies every scanned company and computes/saves every
    industry/universe's own fixed-rule bull/bear label, then runs the
    USA fund cross-check (industries_job.run_nightly_job() - see that
    module's own docstring; it isolates every per-cell/per-fund
    failure internally). Own lock ("industries"), never colliding with
    top100/rising_stars/commodities/backup/volume_check above - a
    failure here can never affect any other job, and a page visit
    never reaches any of this (industries_render.py only ever reads
    industries_store.py)."""
    log_error = log_error or log
    if not _industries_trigger_due(state, now):
        return
    import commodities_engine

    checkpoint = commodities_engine._most_recent_saturday_2300_utc(now)
    _cp_key = checkpoint.isoformat()
    # TASK 110 (Director-directed, urgent, 24 Dec 2026): same attempts-
    # cap shape as every other once-a-night job - keyed by the weekly
    # checkpoint itself (same key last_industries_checkpoint already
    # uses), not by wall-clock day, since this job's own due-ness is
    # weekly, not daily.
    _industries_attempts = state.get("industries_attempts", {})
    _n_industries_today = _industries_attempts.get(_cp_key, 0)
    if _n_industries_today >= _DAILY_JOB_RETRY_CAP:
        log(f"[scheduler] Industries for checkpoint {_cp_key} skipped - already "
            f"attempted {_DAILY_JOB_RETRY_CAP}/{_DAILY_JOB_RETRY_CAP} times")
        return
    if not _acquire_job_lock("industries", log):
        log("[scheduler] Industries job skipped - another process already holds the lock")
        return
    try:
        state = _load_state()
        state["industries_attempts"] = {_cp_key: _n_industries_today + 1}
        _save_state(state)
        _mark_job_started("industries", _cp_key, datetime.now(timezone.utc))
        import industries_job
        log(f"[scheduler] Industries job due for checkpoint {checkpoint.isoformat()} "
            f"[attempt {_n_industries_today + 1}/{_DAILY_JOB_RETRY_CAP}]")
        _record_job("industries", log,
                    lambda lg: industries_job.run_nightly_job(now=now, log=lg),
                    log_error=log_error)
        state = _load_state()
        state["last_industries_checkpoint"] = checkpoint.isoformat()
        _save_state(state)
        _clear_job_started("industries")
    except Exception as e:
        log_error(f"[scheduler] Industries job failed: {e}")
    finally:
        _release_job_lock("industries")


def _run_rising_stars_job_if_due(state, now, cfg, log, log_error=None):
    """Extracted so it's directly testable, same "extract so it's
    testable" pattern _run_top100_job_if_due() above already
    established. Same T5-style "persist last_rising_stars_date ONLY
    once the job returns without raising" + attempts-cap shape as
    every other once-a-night job in this module - a crashed or hard-
    timed-out run is retried next tick (within the cap), never
    silently marked done for a night it didn't actually finish.

    nightly_scan.run_rising_stars_job() itself enforces its own 01:15
    UTC hard stop and the "skip if the main scan had an .info fetch
    failure warning tonight" rule - this function only decides WHETHER
    and WHEN to call it, never re-implements either of those.

    TASK 90a fix (Director-verified, 3 Dec 2026): that skip rule reads
    rising_stars_store.had_info_failure_night(run_night) for the SCAN
    night the failure was actually recorded under (_rs_scan_day, e.g.
    "2026-12-03" for a 20:00 UTC scan) - this call passes run_night=
    _rs_scan_day explicitly, since the job itself fires at 00:30 UTC
    the FOLLOWING calendar day and would otherwise default run_night
    to that later day's own date (never the night the failure was
    actually logged under), silently never triggering the skip in
    production."""
    log_error = log_error or log
    if not _rising_stars_trigger_due(
            state, now, cfg["rising_stars_hour"], cfg["rising_stars_minute"]):
        return
    _rs_scan_day = state["rising_stars_pending_for"]
    _rs_attempts = state.get("rising_stars_attempts", {})
    _n_rs_today = _rs_attempts.get(_rs_scan_day, 0)
    if _n_rs_today >= _DAILY_JOB_RETRY_CAP:
        log(f"[scheduler] Rising Stars for {_rs_scan_day} skipped - already "
            f"attempted {_DAILY_JOB_RETRY_CAP}/{_DAILY_JOB_RETRY_CAP} times")
        return
    if not _acquire_job_lock("rising_stars", log):
        log("[scheduler] Rising Stars job skipped - another process already holds the lock")
        return
    try:
        state = _load_state()
        state["rising_stars_attempts"] = {_rs_scan_day: _n_rs_today + 1}
        _save_state(state)
        # TASK 110 (Director-directed, urgent, 24 Dec 2026): this job
        # already has the correct attempts-cap/safe-marking-order shape -
        # only the started/cleared banner tracking is new here.
        _mark_job_started("rising_stars", _rs_scan_day, datetime.now(timezone.utc))
        log(f"[scheduler] Rising Stars due for {_rs_scan_day} "
            f"[attempt {_n_rs_today + 1}/{_DAILY_JOB_RETRY_CAP}]")
        import nightly_scan
        _record_job("rising_stars", log,
                    lambda lg: nightly_scan.run_rising_stars_job(log=lg, run_night=_rs_scan_day),
                    log_error=log_error)
        state = _load_state()
        state["last_rising_stars_date"] = _rs_scan_day
        _save_state(state)
        _clear_job_started("rising_stars")
    except Exception as e:
        log_error(f"[scheduler] Rising Stars job failed: {e}")
    finally:
        _release_job_lock("rising_stars")


def _card_extras_trigger_due(state, now, hour=0, minute=45):
    """TASK 138 PART A (Director-directed, owner-approved, 31 Dec
    2026) - "Card extras" nightly refresh: True if the job should
    fire on this tick. Same shape as _rising_stars_trigger_due() just
    above - the gate is the day AFTER card_extras_pending_for (state
    ["card_extras_pending_for"], set by _run_top100_job_if_due() the
    moment that same night's Top 200 selection succeeds), not that
    same day, so it always lands comfortably after the Top 200 job
    itself has actually finished and saved its own pool."""
    pending_for = state.get("card_extras_pending_for")
    if not pending_for or state.get("last_card_extras_date") == pending_for:
        return False
    gate = (datetime.strptime(pending_for, "%Y-%m-%d") + timedelta(days=1)).replace(
        hour=hour, minute=minute, second=0, microsecond=0, tzinfo=timezone.utc)
    return now >= gate


def _run_card_extras_job(log):
    """TASK 138 PART A - builds {ticker: bundle} for every current Top
    200 roster ticker this SAME scan night's nightly scan already has
    a cached statement bundle for (fundamentals_data._read_cache() - a
    pure disk-cache read, NEVER fundamentals_data.get_bundle() itself,
    which always makes a live Yahoo price-overlay call even on a
    cache hit - see card_extras_engine.run_nightly_check()'s own
    docstring for the full "no new unconditional Yahoo call" reasoning),
    then calls card_extras_engine.run_nightly_check() with it. A
    ticker this scan night never cached a bundle for (or whose cache
    has already aged out of the 24h TTL by the time this job runs) is
    simply absent from the dict - run_nightly_check() leaves its last
    stored result untouched rather than fetching one fresh."""
    import card_extras_engine
    import fundamentals_data
    roster = card_extras_engine.current_top200_roster()
    bundles_by_ticker = {}
    for row in roster:
        ticker = row.get("ticker")
        if not ticker:
            continue
        try:
            cached = fundamentals_data._read_cache(ticker)
        except Exception:
            cached = None
        if cached is not None:
            bundles_by_ticker[ticker] = cached
    return card_extras_engine.run_nightly_check(bundles_by_ticker=bundles_by_ticker, log=log)


def _run_card_extras_job_if_due(state, now, cfg, log, log_error=None):
    """Same restart-safe shape as _run_rising_stars_job_if_due() just
    above: own lock ("card_extras"), wall-clock daily attempts cap,
    last_card_extras_date persisted ONLY once the job returns without
    raising - a crashed or hard-timed-out run is retried next tick
    (within the cap), never silently marked done for a night it
    didn't actually finish."""
    log_error = log_error or log
    if not _card_extras_trigger_due(
            state, now, cfg["card_extras_hour"], cfg["card_extras_minute"]):
        return
    _ce_scan_day = state["card_extras_pending_for"]
    _ce_attempts = state.get("card_extras_attempts", {})
    _n_ce_today = _ce_attempts.get(_ce_scan_day, 0)
    if _n_ce_today >= _DAILY_JOB_RETRY_CAP:
        log(f"[scheduler] Card extras for {_ce_scan_day} skipped - already "
            f"attempted {_DAILY_JOB_RETRY_CAP}/{_DAILY_JOB_RETRY_CAP} times")
        return
    if not _acquire_job_lock("card_extras", log):
        log("[scheduler] Card extras job skipped - another process already holds the lock")
        return
    try:
        state = _load_state()
        state["card_extras_attempts"] = {_ce_scan_day: _n_ce_today + 1}
        _save_state(state)
        _mark_job_started("card_extras", _ce_scan_day, datetime.now(timezone.utc))
        log(f"[scheduler] Card extras due for {_ce_scan_day} "
            f"[attempt {_n_ce_today + 1}/{_DAILY_JOB_RETRY_CAP}]")
        _record_job("card_extras", log, lambda lg: _run_card_extras_job(lg), log_error=log_error)
        state = _load_state()
        state["last_card_extras_date"] = _ce_scan_day
        _save_state(state)
        _clear_job_started("card_extras")
    except Exception as e:
        log_error(f"[scheduler] Card extras job failed: {e}")
    finally:
        _release_job_lock("card_extras")


def _run_top100(log, scan_day=None):
    """Top 100 tab, Commit 1: the nightly Top 100 selection/scoring
    pass - see top100_engine.run_nightly()'s own docstring for the
    three stages (re-select the pool, poll any in-flight AI-scoring
    Batch API submission, then submit a new one for whatever's still
    unscored). Import deferred, same shape as every other _run_* job
    above. Lets the exception propagate (same "let it raise" contract
    as _run_backup/_run_watchdog above) so the _loop() guard's retry-
    cap only marks the day done on a genuine success - top100_engine's
    own per-stage guarding (a bad universe file skipped, a bad batch
    result skipped, a submission failure leaving prior scores intact)
    already means an exception escaping this far is a real problem
    with the run as a whole, not a single ticker.

    `scan_day` (audit fix B2 / Fable finding T6, 10 Oct 2026): the
    _loop() trigger block's own _t100_scan_day (state["top100_pending_
    for"]) - forwarded to top100_engine.run_nightly()/select_top100_
    pool() so pool_presence/save_pool() credit the scan night this
    job was actually triggered for, never a fresh wall-clock read
    taken after this job has already been running for a while."""
    import top100_engine
    import top100_store

    # TASK 120 (Director-directed, 27 Dec 2026) PART A3: Support
    # levels, Quality on sale, Near cutoff and the ASX extension all
    # run INSIDE this job and had no row/result of their own on the
    # Admin Dashboard - this helper records each one's own structured
    # {status, count, error} into admin_metrics_store (step defined
    # above, next to job_status). admin_metrics_store may be None (see
    # its own guarded import above) - same None-check every other
    # write site in this module already uses - and a metrics-store
    # write must never take a real job down either way.
    def _record_substep(step, status, detail="", count=None):
        if admin_metrics_store is None:
            return
        try:
            admin_metrics_store.record_sub_step_result(step, status, detail=detail, count=count)
        except Exception as e:
            log(f"[scheduler] {step} sub-step metrics write failed (non-fatal): {e}")

    top100_engine.run_nightly(log=log, scan_day=scan_day)
    # The main Top 200 pool and the ASX extension - read straight from
    # top100_store (already fresh for tonight; run_nightly() above
    # just finished selecting it), never recomputed. Each wrapped in
    # its OWN try/except (not just the metrics write) - a store-read
    # failure here is display-only and must never look like the real
    # Top 200 selection (already fine at this point) failed.
    try:
        _record_substep("top200_pool", "ok", count=len(top100_store.current_pool()))
    except Exception as e:
        log(f"[scheduler] top200_pool count read failed (non-fatal): {e}")
    try:
        _record_substep("asx_extension", "ok", count=len(top100_store.current_asx_extension()))
    except Exception as e:
        log(f"[scheduler] asx_extension count read failed (non-fatal): {e}")
    # TASK 21 (Director-directed, 25 Oct 2026, memory, "DAILY RETENTION"):
    # end of the 23:00 Top 200 selection job - run_nightly() above calls
    # select_top100_pool(), which re-fetches every real universe's
    # constituent list (the SAME scanner_engine.fetch_<universe>() caches
    # tonight's earlier scan already filled) - cleared again here so this
    # job's own pool re-selection doesn't leave a second day's worth of
    # those caches resident past the 20:00 nightly job's own clear above.
    _clear_nightly_only_caches(log)
    _log_mem(log, "after top100 nightly-only cache clear")
    _malloc_trim_and_log(log, "after top100 nightly-only cache clear")

    # TASK 36 (Director-directed, owner-reported, 6 Nov 2026): the
    # weekly-pivot-low support-levels job - runs AFTER the pool/
    # extension re-selection above so top100_store.current_pool()/
    # current_asx_extension() are both fresh for tonight. Display-only
    # (card chip), never fed into any score/selection - a failure here
    # must never take down the Top 100 job as a whole (that job's own
    # success is what the _loop() retry-cap/day-done bookkeeping
    # depends on - see this function's own docstring, "let it raise ...
    # only marks the day done on a genuine success" - that contract is
    # about THIS job's real work, select_top100_pool()/the AI-scoring
    # pipeline, not this separate, purely-cosmetic add-on), so it is
    # explicitly caught and logged rather than left to propagate.
    try:
        import support_levels_job
        _sl_result = support_levels_job.compute_and_store_support_levels_for_pool(log=log)
        # TASK 120 PART A3: _sl_result is the function's own pre-
        # existing return dict ({"tickers","chunks","computed","failed",
        # "elapsed_seconds"}) - recorded as-is, nothing recomputed.
        _record_substep(
            "support_levels", "ok", count=_sl_result.get("computed"),
            detail=f"{_sl_result.get('computed')}/{_sl_result.get('tickers')} computed, "
                   f"{_sl_result.get('failed')} failed/skipped")
    except Exception as e:
        log(f"[scheduler] support levels job failed (non-fatal, display-only): {e}")
        _record_substep("support_levels", "error", detail=str(e)[:200])

    # TASK 44 item 1 follow-up (Director-directed, 12 Nov 2026): one
    # explicit "[quality_on_sale] ..." nightly log summary - runs AFTER
    # the support-levels job above (drop_chip_store must be fresh for
    # tonight, same ordering reason). Read-only/reporting only, same
    # non-fatal try/except contract as the support-levels job just
    # above - a failure here must never take down the real Top 200
    # selection this job's own success/retry-cap bookkeeping depends on.
    try:
        _qos_result = top100_engine.log_quality_on_sale_nightly_summary(log=log) or {}
        # TASK 120 PART A3: record using the summary dict that function
        # now returns (see its own docstring) - not a second query.
        if _qos_result.get("ok"):
            _record_substep(
                "quality_on_sale", "ok", count=_qos_result.get("shown"),
                detail=f"{_qos_result.get('shown')} shown, "
                       f"{_qos_result.get('needing_scoring')} needing scoring")
        else:
            _record_substep("quality_on_sale", "error", detail=str(_qos_result.get("error"))[:200])
    except Exception as e:
        log(f"[scheduler] quality-on-sale nightly summary failed (non-fatal, display-only): {e}")
        _record_substep("quality_on_sale", "error", detail=str(e)[:200])

    # TASK 120 (Director-directed, 27 Dec 2026) PART A3: same precedent
    # as quality_on_sale's own nightly summary just above, for the
    # "Near the cut-off" tab - see top100_engine.log_near_cutoff_
    # nightly_summary()'s own docstring. Display-only/reporting only,
    # same non-fatal try/except contract.
    try:
        _ncu_result = top100_engine.log_near_cutoff_nightly_summary(log=log) or {}
        if _ncu_result.get("ok"):
            _record_substep(
                "near_cutoff", "ok", count=_ncu_result.get("shown"),
                detail=f"{_ncu_result.get('shown')} candidate(s) near tonight's cutoff")
        else:
            _record_substep("near_cutoff", "error", detail=str(_ncu_result.get("error"))[:200])
    except Exception as e:
        log(f"[scheduler] near-cutoff nightly summary failed (non-fatal, display-only): {e}")
        _record_substep("near_cutoff", "error", detail=str(e)[:200])


def _run_top100_poll(log):
    """Top 100 Commit 2 (25 Sep 2026, owner-reported): hourly check in
    _loop() below - calls top100_engine.poll_and_ingest_batch()
    directly, and NEVER calls select_top100_pool() (pool re-selection
    stays exclusively the nightly "top100" job's job - _run_top100
    above, still the only caller of run_nightly()).

    Why this exists: poll_and_ingest_batch() otherwise only ever ran
    inside that once-a-day nightly job, so a batch that finished (or
    errored) within the hour Anthropic itself expects ("most complete
    within 1 hour" per the Batches API) sat un-ingested for up to 24h
    - and while it sat there, top100_store.get_batch_state() being
    non-None also blocked the NEXT night's submit_nightly_batch() from
    firing at all (only one batch in flight at a time). This hourly
    poll ingests as soon as a batch actually finishes, so: a
    successful batch's scores reach the page within about an hour
    instead of up to a day, and a FAILED batch (e.g. one submitted
    under an old, since-fixed request shape) gets its batch-state row
    cleared within about an hour too.

    URGENT COMMIT 1 (25 Sep 2026, owner-reported) - auto-resubmit added
    here: this used to stop at "cleared", leaving the pipeline idle
    until the NEXT scheduled nightly run even when a batch had just
    finished and there was still unscored pool left. Production
    evidence for the exact incident this closes, confirmed directly
    from Railway logs (NOT the "poll reads a different store" theory
    this task's own evidence line proposed - that theory does not hold
    up: top100_store.get_batch_state()/save_batch_state()/
    clear_batch_state() are one function each, one DB_PATH, called
    identically by every caller, no divergent path exists anywhere in
    this codebase): batch msgbatch_01KJS4d7oHUZyGLYMX4xLyNw (submitted
    24 Sep 23:00:12 UTC, the night before the v3 schema fix landed) WAS
    already ingested - at 25 Sep 01:18:36 UTC, by this same hourly
    poll, under an EARLIER deploy of it - "batch msgbatch_
    01KJS4d7oHUZyGLYMX4xLyNw ingested: 0 scored, 100 failed" (all 100
    under the pre-fix union-type schema error, since the batch had been
    SUBMITTED before that fix existed - ingesting it couldn't retroactively
    fix an already-in-flight request). That poll correctly cleared the
    batch-state row and - because it never resubmitted - the pipeline
    then sat genuinely idle for the 5+ hours since, exactly matching
    "the owner's first scored list is blocked": nothing was pending
    (true), but nothing was submitting a replacement either. Now: right
    after a poll that just ingested-and-cleared a batch, if the
    pipeline is genuinely idle (no new batch already pending - checked
    defensively even though clear_batch_state() just ran, in case a
    future change to poll_and_ingest_batch() ever leaves something
    behind) and there's still unscored pool for the current quarter,
    submit a fresh batch immediately under the CURRENT schema rather
    than waiting for tomorrow's scheduled nightly run -
    submit_nightly_batch() already no-ops cleanly ("nothing to submit")
    when the pool is fully scored, so this is safe to call
    unconditionally whenever the ingest-then-check-idle condition
    holds. Deliberately NOT added inside poll_and_ingest_batch() itself
    - run_nightly() (the nightly job) already calls poll_and_ingest_
    batch() followed by its own explicit submit_nightly_batch() as a
    separate phase; baking auto-resubmit into poll_and_ingest_batch()
    itself would make the nightly job double-submit (once from inside
    poll's own new auto-resubmit, once from run_nightly()'s own
    existing phase 3), silently orphaning the first of the two batches
    (top100_store's batch-state row is a NEW-overwrites-OLD singleton).
    Confining the auto-resubmit to this hourly-only entry point avoids
    that entirely - run_nightly()'s own three-phase sequence is
    completely untouched.

    Let the exception propagate (same "let it raise" contract as
    _run_top100 above) - poll_and_ingest_batch() already guards its own
    per-result failures internally (a bad result is logged and
    skipped, prior scores are never touched), so an exception escaping
    THIS far means something is wrong with the poll as a whole (e.g.
    the Anthropic client itself failing to construct), not one result.

    Audit fixes, Commit 1 (30 Sep 2026, owner-directed): the auto-
    resubmit above used to fire whenever a batch had just been ingested
    and nothing new was pending - INCLUDING a batch that ended 0 scored
    / N failed, which resubmitted the exact same failed tickers on
    every subsequent hourly poll, forever (poll_and_ingest_batch() now
    records each failure - see top100_store.record_score_failure() -
    but that alone only stops the NEXT submission from re-selecting a
    ticker within its retry window; without this check, this function
    would still fire submit_nightly_batch() right away even when 0 of
    tonight's entrants actually scored, unnecessarily re-running
    _unscored_tickers() and logging a submission that's likely to be
    empty or near-empty anyway). Now requires result["scored"] > 0 -
    poll_and_ingest_batch() itself already logs the "0 scored, N
    failed - NOT resubmitting" line when that condition fails, so this
    function needs no log line of its own for that case."""
    import top100_engine
    result = top100_engine.poll_and_ingest_batch(log=log)
    if result is None:
        return
    # TASK 21 (Director-directed, 25 Oct 2026, memory, "DAILY RETENTION"):
    # the ~00:00 ingest job - this poll doesn't itself call any
    # constituent/attention-top-up fetcher, but clearing (a harmless
    # no-op if already empty) and trimming here too is the third of the
    # "nightly + 23:00/00:00" clear points this task names explicitly,
    # and it's the checkpoint the Director's own goal is measured
    # against ("fastapi back to <=0.35GB after the 00:00 ingest").
    _clear_nightly_only_caches(log)
    _log_mem(log, "after Top 200 batch ingest")
    _malloc_trim_and_log(log, "after Top 200 batch ingest")
    if top100_engine.top100_store.get_batch_state() is not None:
        return
    if result.get("scored", 0) <= 0:
        return
    top100_engine.submit_nightly_batch(log=log)
    _log_mem(log, "after Top 200 batch submit")
    _malloc_trim_and_log(log, "after Top 200 batch submit")


def _run_earnings_refresh(log):
    """Services batch, Part 4, WEEKLY job: refresh the earnings calendar
    for every ticker this site has ever scanned or that anyone follows -
    see results_engine.refresh_earnings_calendar()'s own docstring for
    what "refresh" means and why it's capped per run. Deferred imports,
    same shape as _run_digest/_run_watchdog above.

    Services batch 2, Part 4 (2026-09-01): widened to also cover every
    ticker in anyone's watchlist (watchlist_store), portfolio
    (portfolio_store.all_portfolio_tickers), or with an active alert
    (alert_store.tickers_with_active_alerts) - the results calendar
    (calendar_render.py) is only as complete as this watch list, and
    those three sources previously fell outside it (only score_history's
    "ever scanned" set and follow_store's separate "follow this
    company's research" list were unioned in). score_history.
    all_tracked_tickers() already covers "every ticker in the daily
    universes" for free - it's every ticker any nightly universe scan
    has EVER written a row for, which is every ticker that's a member of
    a universe this site actually scans nightly, cumulatively - so no
    separate hardcoded ASX 200/300 + S&P 500 + Nasdaq 100 + Dow 30 + All
    Tech list is needed here (that would just be a second, driftable
    copy of scanner_engine.py's own universe list)."""
    try:
        import score_history
        import follow_store
        import watchlist_store
        import portfolio_store
        import alert_store
        import results_engine
        tickers = set(score_history.all_tracked_tickers())
        tickers.update(follow_store.all_followed_tickers())
        for _email, _wl_tickers in watchlist_store.all_users():
            tickers.update(_wl_tickers)
        tickers.update(portfolio_store.all_portfolio_tickers())
        tickers.update(alert_store.tickers_with_active_alerts())
        tickers = sorted(t for t in tickers if t)
        if not tickers:
            log("[scheduler] earnings calendar refresh: no tickers to watch yet")
            return
        results_engine.refresh_earnings_calendar(tickers, log=log)
    except Exception as e:
        log(f"[scheduler] earnings calendar refresh failed: {e}")


def _run_backup(log):
    """Mega-batch Part 10: the nightly off-site DB backup. Import
    deferred, same shape as _run_digest/_run_watchdog above.

    18 Sep 2026 retry fix: used to catch-and-log its own failure here
    (see db_backup_engine's own once-per-failure-streak emailing rule for
    the owner-visible side of that), which meant a failed or killed
    backup never raised and the _loop() guard below had no way to tell,
    so it marked the day "done" and never retried until tomorrow night -
    exactly the failure mode an off-site backup can least afford. Now
    lets the exception propagate so that guard can persist "done for
    today" only once this genuinely returns without raising, and retry
    (within its attempt cap) otherwise - see that guard's own comment.
    Nothing about failure VISIBILITY changes: _record_job() still logs
    and records the failure to admin_metrics_store before it propagates,
    and the guard's own except still logs the same
    "[scheduler] db backup failed: ..." line this function used to log
    itself."""
    import db_backup_engine
    db_backup_engine.run_nightly_backup(log=log)


def _run_volume_check(log):
    """Mega-batch Part 16: the nightly Volume usage check + retention
    prune. Same shape as _run_backup above - import deferred,
    volume_monitor.run_nightly_check() is itself already fully guarded
    internally, this is one more outer safety net."""
    try:
        import volume_monitor
        volume_monitor.run_nightly_check(log=log)
    except Exception as e:
        log(f"[scheduler] volume monitor failed: {e}")
    # Part 35.1: prune the signed-in-account hash table on the same
    # nightly slot as every other retention prune above - see
    # admin_metrics_store.prune_old_signin_hashes()'s own docstring for
    # why this table needs pruning at all (privacy: no hash should
    # outlive the window any admin tile reads) and why it's safe here
    # (this whole function already only ever logs on failure, never
    # raises to its caller).
    if admin_metrics_store is not None:
        try:
            admin_metrics_store.prune_old_signin_hashes(log=log)
        except Exception as e:
            log(f"[scheduler] signin-hash prune failed: {e}")
        # Admin Dashboard Analytics Commit 3 (26 Sep 2026): same nightly
        # slot, same 90-day retention, same reasoning as the signin-hash
        # prune directly above - see admin_metrics_store.
        # prune_old_visitor_hashes()'s own docstring.
        try:
            admin_metrics_store.prune_old_visitor_hashes(log=log)
        except Exception as e:
            log(f"[scheduler] visitor-hash prune failed: {e}")
        # Admin Dashboard Analytics Commit 4 (26 Sep 2026): same nightly
        # slot, same 90-day retention - see admin_metrics_store.
        # prune_old_human_hashes()'s own docstring.
        try:
            admin_metrics_store.prune_old_human_hashes(log=log)
        except Exception as e:
            log(f"[scheduler] human-hash prune failed: {e}")
        # TASK 30 (Director-directed, 4 Nov 2026, Part B): same nightly
        # slot, same 90-day retention - see admin_metrics_store.
        # prune_old_visitor_hashes_30d()/prune_old_owner_visitor_hashes_30d()'s
        # own docstrings.
        try:
            admin_metrics_store.prune_old_visitor_hashes_30d(log=log)
        except Exception as e:
            log(f"[scheduler] 30d-visitor-hash prune failed: {e}")
        try:
            admin_metrics_store.prune_old_owner_visitor_hashes_30d(log=log)
        except Exception as e:
            log(f"[scheduler] owner-visitor-hash prune failed: {e}")
        try:
            admin_metrics_store.prune_old_counters(log=log)
        except Exception as e:
            log(f"[scheduler] pulse-counter prune failed: {e}")
        # Part 53.3: same nightly slot, same retention window (90 days)
        # as the two prunes above - see admin_metrics_store's module
        # docstring ("PART 53.3 EXCEPTION...") for why this table exists
        # and needs pruning at all.
        try:
            admin_metrics_store.prune_old_account_signins(log=log)
        except Exception as e:
            log(f"[scheduler] account-signin prune failed: {e}")
    # Admin Dashboard Analytics Commit 4 prep (26 Sep 2026): sweep
    # visitor_classify's in-memory DNS-verification cache of expired
    # entries on this same nightly slot - see that function's own
    # docstring for why this needed a periodic sweep at all (a TTL per
    # entry is not eviction on its own). Deliberately its OWN top-level
    # guard, not nested inside admin_metrics_store's block above - this
    # sweep has nothing to do with that module and must still run even
    # if admin_metrics_store failed to import for some other reason.
    if visitor_classify is not None:
        try:
            visitor_classify.sweep_expired_dns_cache(log=log)
        except Exception as e:
            log(f"[scheduler] DNS cache sweep failed: {e}")
    # Mega-batch Part 36: same nightly slot, same "log on failure only,
    # never raise" contract - see newsletter_store.prune_stale_
    # unconfirmed's own docstring for exactly what it deletes.
    if newsletter_store is not None:
        try:
            newsletter_store.prune_stale_unconfirmed(log=log)
        except Exception as e:
            log(f"[scheduler] newsletter prune failed: {e}")
    # Trading Cost tab, Commit 1: same nightly slot, same contract - see
    # quote_snapshot_store.prune_old()'s own docstring (400-day
    # retention on both its tables). Deferred import, same "don't slow
    # every scheduler tick" reasoning as every job above.
    try:
        import quote_snapshot_store
        quote_snapshot_store.prune_old(log=log)
    except Exception as e:
        log(f"[scheduler] quote snapshot prune failed: {e}")
    # TASK 121A (Director-directed, urgent, 27 Dec 2026, PART A5): same
    # nightly slot, own two rolling-retention windows (2 years for the
    # raw nightly rows, 10 years for the cohort result lines - see
    # signal_record_store.py's own module docstring for why they
    # differ) - same "log on failure only, never raise" contract as
    # every prune above.
    try:
        import signal_record_store
        signal_record_store.prune_old_signal_records(log=log)
        signal_record_store.prune_old_cohort_results(log=log)
    except Exception as e:
        log(f"[scheduler] signal record prune failed: {e}")


def _run_signal_record_job_if_due(state, now, cfg, log, log_error=None):
    """TASK 121A Director fix (27 Dec 2026): the nightly signal record
    write. Original build set state["last_signal_record_date"] BEFORE
    running the job - a restart mid-job (e.g. a deploy landing right
    at 03:00 UTC) would lose that night's record for good, since the
    date was already marked done. Fixed to the EXACT same wall-clock-
    daily attempts-cap shape _run_commodities_job_if_due()/
    _run_temp_setback_ai_job_if_due() already use: last_signal_
    record_date is set ONLY after run_nightly_signal_record() returns
    without raising, and a run that dies mid-job (crash, hard kill)
    leaves it unset, so the NEXT tick retries the same day - capped at
    _DAILY_JOB_RETRY_CAP (2) attempts, never unboundedly many. Own
    lock ("signal_record"), never colliding with any other job above."""
    log_error = log_error or log
    today = now.strftime("%Y-%m-%d")
    if (now.hour < cfg["signal_record_hour"]) or (state.get("last_signal_record_date") == today):
        return
    _sr_attempts = state.get("signal_record_attempts", {})
    _n_sr_today = _sr_attempts.get(today, 0)
    if _n_sr_today >= _DAILY_JOB_RETRY_CAP:
        log(f"[scheduler] Signal record for {today} skipped - already "
            f"attempted {_DAILY_JOB_RETRY_CAP}/{_DAILY_JOB_RETRY_CAP} times")
        return
    if not _acquire_job_lock("signal_record", log):
        log("[scheduler] Signal record job skipped - another process already holds the lock")
        return
    try:
        state = _load_state()
        state["signal_record_attempts"] = {today: _n_sr_today + 1}
        _save_state(state)
        _mark_job_started("signal_record", today, datetime.now(timezone.utc))
        log(f"[scheduler] Signal record job due for {today} "
            f"[attempt {_n_sr_today + 1}/{_DAILY_JOB_RETRY_CAP}]")
        import signal_record_job
        _record_job("signal_record", log,
                    lambda lg: signal_record_job.run_nightly_signal_record(today, log=lg),
                    log_error=log_error)
        state = _load_state()
        state["last_signal_record_date"] = today
        _save_state(state)
        _clear_job_started("signal_record")
    except Exception as e:
        log_error(f"[scheduler] Signal record job failed: {e}")
    finally:
        _release_job_lock("signal_record")


def _run_signal_cohort_job_if_due(state, now, cfg, log, log_error=None):
    """TASK 121A2 (Director-directed, urgent, 27 Dec 2026, PART A4):
    the monthly cohort results job - own hour (signal_cohort_hour),
    own lock ("signal_cohort"), own wall-clock-daily attempts cap,
    EXACT same restart-safe shape as _run_signal_record_job_if_due()
    right above (last_signal_cohort_date set ONLY after the job
    returns without raising, so a crash mid-run retries the same day
    rather than silently losing it, same reasoning as that job's own
    Director-fix)."""
    log_error = log_error or log
    today = now.strftime("%Y-%m-%d")
    if (now.hour < cfg["signal_cohort_hour"]) or (state.get("last_signal_cohort_date") == today):
        return
    _sc_attempts = state.get("signal_cohort_attempts", {})
    _n_sc_today = _sc_attempts.get(today, 0)
    if _n_sc_today >= _DAILY_JOB_RETRY_CAP:
        log(f"[scheduler] Signal cohort job for {today} skipped - already "
            f"attempted {_DAILY_JOB_RETRY_CAP}/{_DAILY_JOB_RETRY_CAP} times")
        return
    if not _acquire_job_lock("signal_cohort", log):
        log("[scheduler] Signal cohort job skipped - another process already holds the lock")
        return
    try:
        state = _load_state()
        state["signal_cohort_attempts"] = {today: _n_sc_today + 1}
        _save_state(state)
        _mark_job_started("signal_cohort", today, datetime.now(timezone.utc))
        log(f"[scheduler] Signal cohort job due for {today} "
            f"[attempt {_n_sc_today + 1}/{_DAILY_JOB_RETRY_CAP}]")
        import signal_record_job
        _record_job("signal_cohort", log,
                    lambda lg: signal_record_job.run_monthly_cohort_job(today, log=lg),
                    log_error=log_error)
        state = _load_state()
        state["last_signal_cohort_date"] = today
        _save_state(state)
        _clear_job_started("signal_cohort")
    except Exception as e:
        log_error(f"[scheduler] Signal cohort job failed: {e}")
    finally:
        _release_job_lock("signal_cohort")


def _run_signal_scorecard_job_if_due(state, now, cfg, log, log_error=None):
    """TASK 121D (Director-directed, owner-approved, 30 Dec 2026) - the
    Signal scorecard's own nightly update: own hour (signal_scorecard_
    hour), own lock ("signal_scorecard"), own wall-clock-daily attempts
    cap, EXACT same restart-safe shape as _run_signal_record_job_if_
    due()/_run_signal_cohort_job_if_due() above (last_signal_scorecard_
    date set ONLY after the job returns without raising)."""
    log_error = log_error or log
    today = now.strftime("%Y-%m-%d")
    if (now.hour < cfg["signal_scorecard_hour"]) or (state.get("last_signal_scorecard_date") == today):
        return
    _ssc_attempts = state.get("signal_scorecard_attempts", {})
    _n_ssc_today = _ssc_attempts.get(today, 0)
    if _n_ssc_today >= _DAILY_JOB_RETRY_CAP:
        log(f"[scheduler] Signal scorecard job for {today} skipped - already "
            f"attempted {_DAILY_JOB_RETRY_CAP}/{_DAILY_JOB_RETRY_CAP} times")
        return
    if not _acquire_job_lock("signal_scorecard", log):
        log("[scheduler] Signal scorecard job skipped - another process already holds the lock")
        return
    try:
        state = _load_state()
        state["signal_scorecard_attempts"] = {today: _n_ssc_today + 1}
        _save_state(state)
        _mark_job_started("signal_scorecard", today, datetime.now(timezone.utc))
        log(f"[scheduler] Signal scorecard job due for {today} "
            f"[attempt {_n_ssc_today + 1}/{_DAILY_JOB_RETRY_CAP}]")
        import signal_scorecard_job
        _record_job("signal_scorecard", log,
                    lambda lg: signal_scorecard_job.run_nightly_scorecard_update(today, log=lg),
                    log_error=log_error)
        state = _load_state()
        state["last_signal_scorecard_date"] = today
        _save_state(state)
        _clear_job_started("signal_scorecard")
    except Exception as e:
        log_error(f"[scheduler] Signal scorecard job failed: {e}")
    finally:
        _release_job_lock("signal_scorecard")


def _run_insider_backfill_job_if_due(state, now, cfg, log, log_error=None):
    """TASK 130 PART 1 (Director-directed, owner-approved, 30 Dec 2026)
    - nightly safety-net re-run of insider_engine.run_full_backfill_
    ten_percent_owner_flags(), own hour (insider_backfill_hour), own
    lock ("insider_backfill"), own wall-clock-daily attempts cap, EXACT
    same restart-safe shape as _run_signal_record_job_if_due()/_run_
    signal_cohort_job_if_due() above. Needed because the deploy-time
    run (scheduler_engine.start()'s own thread) only ever fires once
    per process - a row that stalls there (a permanently-unparseable
    filing) or a new Form 4 fetched since without the flag would
    otherwise wait for the NEXT deploy, which could be days away. A
    no-op in the common case: once the backlog is genuinely exhausted,
    run_full_backfill_ten_percent_owner_flags() finds 0 rows on its own
    very first batch and returns immediately."""
    log_error = log_error or log
    today = now.strftime("%Y-%m-%d")
    if (now.hour < cfg["insider_backfill_hour"]) or (state.get("last_insider_backfill_date") == today):
        return
    _ib_attempts = state.get("insider_backfill_attempts", {})
    _n_ib_today = _ib_attempts.get(today, 0)
    if _n_ib_today >= _DAILY_JOB_RETRY_CAP:
        log(f"[scheduler] Insider backfill job for {today} skipped - already "
            f"attempted {_DAILY_JOB_RETRY_CAP}/{_DAILY_JOB_RETRY_CAP} times")
        return
    if not _acquire_job_lock("insider_backfill", log):
        log("[scheduler] Insider backfill job skipped - another process already holds the lock")
        return
    try:
        state = _load_state()
        state["insider_backfill_attempts"] = {today: _n_ib_today + 1}
        _save_state(state)
        _mark_job_started("insider_backfill", today, datetime.now(timezone.utc))
        log(f"[scheduler] Insider backfill job due for {today} "
            f"[attempt {_n_ib_today + 1}/{_DAILY_JOB_RETRY_CAP}]")
        import insider_engine
        _record_job("insider_backfill", log,
                    lambda lg: insider_engine.run_full_backfill_ten_percent_owner_flags(log=lg),
                    log_error=log_error)
        state = _load_state()
        state["last_insider_backfill_date"] = today
        _save_state(state)
        _clear_job_started("insider_backfill")
    except Exception as e:
        log_error(f"[scheduler] Insider backfill job failed: {e}")
    finally:
        _release_job_lock("insider_backfill")


# 17 Sep 2026 (restart-resilience fix): how long after the scan hour a
# catch-up scan is still allowed to fire for that night - see
# _catchup_reference_night() below for the exact window check. Kept
# short and deliberate: long enough to cover a redeploy that kills a
# scan mid-run and the container restarting soon after (the incident
# this fix responds to: a 21:46 UTC deploy killed a 20:01-started scan;
# a same-day restart is the case this exists for), short enough that an
# unrelated restart hours later - the afternoon of the same UTC day, or
# any day after - never fires a scan at a time nobody would expect one.
# Past this window, a universe that's still missing its scan for the
# night simply waits for the regular due-scan check
# (_universes_needing_scan) to pick it up once its own staleness
# threshold trips, exactly as it always has.
CATCHUP_WINDOW_HOURS = 6


def _catchup_reference_night(cfg, now):
    """Returns the UTC calendar date (a 'YYYY-MM-DD' string) of the scan
    night `now` is a valid catch-up moment for, or None if `now` isn't
    within CATCHUP_WINDOW_HOURS of any scan-hour instant.

    Checks BOTH today's and yesterday's scan-hour instant, not just
    `now.hour >= cfg["scan_hour"]` - the window can cross UTC midnight
    whenever scan_hour + CATCHUP_WINDOW_HOURS > 24 (the default
    scan_hour=20 + a 6h window reaches 02:00 the next day). A naive
    same-calendar-day check would incorrectly fall out of the window
    right at midnight even though the scan night being caught up on
    hasn't changed - checking yesterday's instant too means a catch-up
    firing at, say, 01:00 UTC correctly resolves to YESTERDAY's scan
    night (the one it's actually catching up), not today's (which
    hasn't reached its own scan hour yet)."""
    scan_hour = cfg["scan_hour"]
    for days_back in (0, 1):
        ref_date = (now - timedelta(days=days_back)).date()
        scan_instant = datetime(
            ref_date.year, ref_date.month, ref_date.day,
            scan_hour, 0, 0, tzinfo=timezone.utc)
        if scan_instant <= now < scan_instant + timedelta(hours=CATCHUP_WINDOW_HOURS):
            return ref_date.strftime("%Y-%m-%d")
    return None


def nightly_scan_window_active(now=None):
    """Commit 6 (24 Sep 2026, owner-reported): True if `now` (UTC,
    defaults to the current time) falls within the nightly scan's own
    operating window - reuses _catchup_reference_night()'s exact
    scan_hour..scan_hour+CATCHUP_WINDOW_HOURS logic (including its own
    UTC-midnight-crossing handling), the same "is this a valid moment
    for the nightly scan to be running" test the scheduler's own catch-
    up path already relies on - rather than a second, naive fixed-hour
    check living in a second place. Also true if the "nightly" job lock
    is held with a fresh heartbeat, in case an unusually long-running
    scan is still going slightly outside that window.

    Read-only: never acquires, refreshes, or releases the lock, and
    never blocks. Added for the Admin Dashboard's consolidated Moat-
    preview export (moat_export.py), which must refuse to run - and
    stop adding load that competes for the same cached-bundle reads -
    during this window, rather than hand-roll a fixed-hour check of its
    own."""
    now = now or datetime.now(timezone.utc)
    if _catchup_reference_night(_cfg(), now) is not None:
        return True
    payload = _read_lock_payload(_lock_path("nightly"))
    if payload is None:
        return False
    try:
        age = time.time() - float(payload.get("heartbeat", 0))
    except (TypeError, ValueError):
        return False
    return age <= _JOB_LOCK_HEARTBEAT_STALE_SECONDS


def backup_job_lock_active():
    """TASK 71 Part A (Director-directed, owner-approved, 21 Nov 2026):
    True if the nightly off-site DB backup job ("backup" - see _run_
    backup()'s own _acquire_job_lock("backup", log) call site) is
    currently holding its lock with a fresh heartbeat. Same read-only,
    non-blocking contract as nightly_scan_window_active() just above
    (never acquires/refreshes/releases anything) - added for the Admin
    Dashboard's own "Download full backup" button, which must refuse to
    run its OWN VACUUM INTO against the live DB while the nightly job's
    VACUUM INTO is already mid-flight, rather than the two competing for
    the same I/O (and risking the admin's manual download reading a
    transient intermediate state). No scan-window special case here -
    unlike nightly_scan_window_active(), the backup job has no fixed
    catch-up window of its own to also treat as "active"."""
    payload = _read_lock_payload(_lock_path("backup"))
    if payload is None:
        return False
    try:
        age = time.time() - float(payload.get("heartbeat", 0))
    except (TypeError, ValueError):
        return False
    return age <= _JOB_LOCK_HEARTBEAT_STALE_SECONDS


def _universes_missing_today(cfg, ref_day):
    """Universes that were SCHEDULED for the `ref_day` ('YYYY-MM-DD' UTC
    date - see _catchup_reference_night above) scan night but have no
    scan_store entry credited to that night - i.e. never got a full scan
    saved for it, whether because a restart killed the run before
    reaching them or (17 Sep 2026 fix, see the due-scan block in _loop()
    below) a lock-contention tick burned an attempt without ever
    starting one.

    "Scheduled" mirrors _render_scan_calendar_html's (app.py) own admin-
    calendar convention exactly: "daily" is scheduled every night; a
    weekday-pinned cadence (mon..sun) is scheduled only on ITS OWN
    weekday; a bare "weekly" (no pinned day) is never flagged missing
    here, same as the admin calendar's own "Scheduled" column - there's
    no single day to check a bare-weekly universe against, so it's left
    entirely to the general due-scan check (_universes_needing_scan)
    to pick up on whichever night its own staleness clock fires, exactly
    as before this feature existed.

    Deliberate interpretation note (documented per the task instruction
    to flag this): the admin calendar's own "Scheduled"/"missing" grid
    (admin_metrics_store.bump_scan_calendar / scan_calendar_grid) is
    actually driven by a separate pulse-counter event log, not by
    scan_store directly. This function reads scan_store.load_scan_raw()
    instead - the more authoritative underlying source for "was a real
    scan for this universe saved for this night" - while matching the
    calendar's SCHEDULING convention (daily / pinned-weekday / bare-
    weekly) exactly. Uses load_scan_raw() rather than load_scan() so a
    scan credited to ref_day still counts even were it to have since
    aged past load_scan()'s 72h display cutoff - not realistic given
    this only ever runs within a few hours of ref_day, but it's the
    correct/authoritative accessor regardless (see that function's own
    docstring in scan_store.py).

    Commit H (20 Sep 2026): checks the payload's own `run_night` field
    first - the scheduled night scheduler_engine._run_nightly() captured
    at the START of the run that saved it (see save_scan()'s own
    docstring) - falling back to generated_at's date only for an older
    payload saved before this field existed, or one saved with no
    scheduler context at all (a hand-run scan). Checking generated_at
    ALONE (the pre-Commit-H behavior) was the root cause of a real
    incident: a weekday-pinned universe is always the LARGEST one due
    that night (see _scan_priority_key's own comment) and used to be
    scanned dead last, so a run starting at NIGHTLY_SCAN_UTC_HOUR could
    easily still be working through it after the UTC date rolled over -
    generated_at (real wall-clock completion time) then landed on the
    FOLLOWING day, so a scan that genuinely ran on its scheduled night
    was recorded as missing here every single week, for every weekday-
    pinned universe, with no generated_at-based check ever able to tell
    a late-finishing real scan apart from one that never happened.

    Sorted by _scan_priority_key (Commit H: pinned universes first, then
    smallest-first within each group - see that function's own
    docstring), so a catch-up run that's interrupted again still gets to
    the universe that can least afford another missed week."""
    import scan_store
    ref_date = datetime.strptime(ref_day, "%Y-%m-%d").date()
    ref_weekday = ref_date.weekday()
    missing = []
    for u, cadence in cfg["universe_cadence"].items():
        if cadence in _WEEKDAY_ABBR:
            if _WEEKDAY_ABBR[cadence] != ref_weekday:
                continue  # not this universe's scheduled night
        elif cadence == "weekly":
            continue  # no pinned day - left to the general due-scan check
        # cadence == "daily" falls through: scheduled every night
        payload = scan_store.load_scan_raw(u, allow_private=True)
        credited_day = None
        if payload:
            credited_day = payload.get("run_night")
            if not credited_day:
                try:
                    credited_day = datetime.fromisoformat(payload["generated_at"]).date().strftime("%Y-%m-%d")
                except (KeyError, ValueError):
                    credited_day = None
        if credited_day != ref_day:
            missing.append(u)
    missing.sort(key=lambda u: _scan_priority_key(u, cfg["universe_cadence"]))
    return missing


def _nightly_tail_due(state, now, cfg):
    """TASK 110 (Director-directed, urgent, 24 Dec 2026): (scan_day,
    universes) if a nightly run for `scan_day` was started (_mark_job_
    started("nightly", ...)) but never completed (_clear_job_started
    never ran), AND every universe it was asked to cover is already
    saved (_universes_missing_today returns nothing) - the 24 Dec
    incident: all 10 due universes saved, but the process died later,
    mid-reprice-pass, so neither _mark_top100_pending() nor _clear_job_
    started() ever ran, and the EXISTING catch-up block above has
    nothing missing to notice.

    None whenever anything is still missing - the existing catch-up
    block (unchanged) is already correctly retrying those, and will
    itself call _mark_top100_pending()/_clear_job_started() once it
    succeeds; this function deliberately does not fire in that case,
    so the two mechanisms never double up on the same scan_day in the
    same tick. None also when there's simply nothing started (the
    normal case, every night)."""
    rec = (state.get("job_started_at") or {}).get("nightly")
    if not rec:
        return None
    scan_day = rec.get("key")
    universes = rec.get("universes") or []
    if not scan_day or not universes:
        return None
    if _universes_missing_today(cfg, scan_day):
        return None
    return scan_day, universes


_INTERRUPTIBLE_JOB_NAMES = (
    "nightly", "top100", "rising_stars", "commodities", "industries",
    "industries_ai", "temp_setback", "temp_setback_ai",
    # TASK 116 (Director-directed, 26 Dec 2026).
    "cyclical_gems", "cyclical_gems_ai",
    # TASK 121A (Director-directed, urgent, 27 Dec 2026, restart-
    # safety fix): same wall-clock-daily attempts-cap shape as
    # "commodities"/"cyclical_gems" above.
    "signal_record",
    # TASK 121A2 (Director-directed, urgent, 27 Dec 2026, PART A4):
    # same shape, own job.
    "signal_cohort",
    # TASK 121D (Director-directed, owner-approved, 30 Dec 2026): the
    # Signal scorecard's own nightly update - same shape, own job.
    "signal_scorecard",
    # TASK 130 PART 1 (Director-directed, owner-approved, 30 Dec
    # 2026): nightly safety-net insider backfill - same wall-clock-
    # daily attempts-cap shape as "signal_record"/"signal_cohort"
    # above.
    "insider_backfill",
)

_INTERRUPTED_JOB_WHAT_IS_LEFT = {
    "nightly": "resuming remaining universes and/or the reprice pass",
}
_INTERRUPTED_JOB_WHAT_IS_LEFT_DEFAULT = "will retry automatically on the next scheduler tick"

# TASK 115C (Director-directed, 25 Dec 2026, Part C) - which
# interruptible jobs have a real, checkable "N/_DAILY_JOB_RETRY_CAP
# attempts used" state, so the banner can say "attempts used up for
# today - runs again tomorrow at <time>" instead of unconditionally
# claiming it "will retry automatically on the next scheduler tick"
# even once that's no longer true. Maps job_name -> the state key its
# own attempts dict lives under (same literal keys each job's own
# _run_..._if_due() function above already reads/writes).
#
# Judgment calls (documented, pinned by tests/test_director_task115c_
# interrupted_jobs_banner.py):
#   - "nightly" is DELIBERATELY left out: it has no single job-level
#     attempts counter at all - only a PER-UNIVERSE catch-up backoff
#     (_catchup_backoff_eligible() above), a different concept
#     entirely (how long before retrying one stuck universe, never
#     "has the whole job used up its daily attempts"). There is
#     nothing this banner could check to know "nightly" is exhausted
#     for the day, so it keeps showing its own distinct text
#     (_INTERRUPTED_JOB_WHAT_IS_LEFT["nightly"] above) unconditionally,
#     exactly as before this task.
#   - "industries" DOES have a real attempts counter (industries_
#     attempts), but - unlike every job below - it is keyed by the
#     WEEKLY Saturday-23:00-UTC checkpoint (_most_recent_saturday_
#     2300_utc()'s own isoformat(), see _run_industries_job_if_due()),
#     not by a daily key at all. Its own cadence is genuinely weekly,
#     so "runs again tomorrow" would be flatly wrong once its 2 weekly
#     attempts are used up (the real next attempt is next Saturday's
#     checkpoint, not tomorrow) - left showing the generic default
#     message unconditionally rather than a misleading "tomorrow".
#   - "top100" and "rising_stars" ARE included, each keyed by its own
#     PENDING SCAN DAY (top100_pending_for/rising_stars_pending_for -
#     see each one's own _run_..._if_due() above), never wall-clock
#     "today" - handled via _interrupted_job_day_key() below, same as
#     every other job's own real attempts-cap check already does.
_INTERRUPTED_JOB_ATTEMPTS_KEY = {
    "rising_stars": "rising_stars_attempts",
    "commodities": "commodities_attempts",
    "industries_ai": "industries_ai_attempts",
    "temp_setback": "temp_setback_attempts",
    "temp_setback_ai": "temp_setback_ai_attempts",
    "top100": "top100_attempts",
    # TASK 116 (Director-directed, 26 Dec 2026): "cyclical_gems"/
    # "cyclical_gems_ai" have the EXACT same shape as "temp_setback"/
    # "temp_setback_ai" just above - a real per-day attempts counter
    # (cyclical_gems_attempts/cyclical_gems_ai_attempts), keyed by
    # wall-clock "today" (never a pending-scan-day, so no special case
    # is needed in _interrupted_job_day_key() below) - included here
    # on the same reasoning TASK 115C's own module comment gives for
    # every other wall-clock-daily job: once genuinely exhausted for
    # the day, the banner should say so precisely ("runs again
    # tomorrow at 02:00/02:15 UTC") rather than the less accurate
    # generic "will retry on the next tick" text.
    #
    # JUDGMENT CALL (flagged for Director review): TASK 115B's own new
    # "temp_setback_v2"/"temp_setback_v2_ai" jobs - added to this same
    # file, around the same time, with the identical job-lock/_mark_
    # job_started()/per-day-attempts-counter shape - are NOT in
    # _INTERRUPTIBLE_JOB_NAMES at all (so they never appear in the
    # interrupted-jobs banner, with or without this dict). No comment
    # or test anywhere explains that omission, so it reads as an
    # unaddressed gap in TASK 115B/115C rather than a deliberate "V2
    # jobs opt out of the banner" precedent. This task's own two jobs
    # are standalone, full nightly jobs (not a V2 add-on riding beside
    # an existing one), closer in kind to "temp_setback"/"commodities"/
    # "industries_ai" above (which DO participate) - so they are
    # included here. temp_setback_v2/temp_setback_v2_ai's own omission
    # is left exactly as this rebase found it (not this task's own
    # change to make).
    "cyclical_gems": "cyclical_gems_attempts",
    "cyclical_gems_ai": "cyclical_gems_ai_attempts",
    # TASK 121A (Director-directed, urgent, 27 Dec 2026, restart-
    # safety fix): wall-clock-daily, same shape as "commodities" above.
    "signal_record": "signal_record_attempts",
    # TASK 121A2 (Director-directed, urgent, 27 Dec 2026, PART A4):
    # same shape, own job.
    "signal_cohort": "signal_cohort_attempts",
    # TASK 121D (Director-directed, owner-approved, 30 Dec 2026): same
    # shape, own job.
    "signal_scorecard": "signal_scorecard_attempts",
    # TASK 130 PART 1 (Director-directed, owner-approved, 30 Dec
    # 2026): same shape, own job.
    "insider_backfill": "insider_backfill_attempts",
}


def _interrupted_job_day_key(job_name, state, now):
    """The key `_INTERRUPTED_JOB_ATTEMPTS_KEY[job_name]`'s own attempts
    dict is keyed by, for `job_name` - wall-clock today for most daily
    jobs, except "top100"/"rising_stars" (each keyed by its own
    pending scan day instead - see the module-level comment above)."""
    if job_name == "top100":
        return state.get("top100_pending_for")
    if job_name == "rising_stars":
        return state.get("rising_stars_pending_for")
    return now.strftime("%Y-%m-%d")


def _interrupted_job_next_run_hour_minute(job_name, cfg):
    """(hour, minute) UTC - this job's own REAL next daily trigger
    time, read from the SAME constants/config its own _X_trigger_due()
    check uses (never a hardcoded placeholder) - "runs again tomorrow
    at <time>" names the actual per-job time, which differs job to
    job (see the Director's own instruction)."""
    if job_name == "top100":
        return cfg["top100_hour"], 0
    if job_name == "rising_stars":
        return cfg["rising_stars_hour"], cfg["rising_stars_minute"]
    return {
        "commodities": (_COMMODITIES_HOUR, _COMMODITIES_MINUTE),
        "industries_ai": (_INDUSTRIES_AI_HOUR, _INDUSTRIES_AI_MINUTE),
        "temp_setback": (_TEMP_SETBACK_HOUR, _TEMP_SETBACK_MINUTE),
        "temp_setback_ai": (_TEMP_SETBACK_AI_HOUR, _TEMP_SETBACK_AI_MINUTE),
        # TASK 116 (Director-directed, 26 Dec 2026).
        "cyclical_gems": (_CYCLICAL_GEMS_HOUR, _CYCLICAL_GEMS_MINUTE),
        "cyclical_gems_ai": (_CYCLICAL_GEMS_AI_HOUR, _CYCLICAL_GEMS_AI_MINUTE),
        # TASK 121A (Director-directed, urgent, 27 Dec 2026, restart-
        # safety fix): signal_record has no separate minute constant -
        # its own trigger is a plain hour gate (cfg["signal_record_
        # hour"]), same as _run_signal_record_job_if_due()'s own check.
        "signal_record": (cfg["signal_record_hour"], 0),
        # TASK 121A2 (Director-directed, urgent, 27 Dec 2026, PART A4):
        # same shape as "signal_record" above.
        "signal_cohort": (cfg["signal_cohort_hour"], 0),
        # TASK 121D (Director-directed, owner-approved, 30 Dec 2026):
        # same shape as "signal_record" above.
        "signal_scorecard": (cfg["signal_scorecard_hour"], 0),
        # TASK 130 PART 1 (Director-directed, owner-approved, 30 Dec
        # 2026): same shape as "signal_record" above.
        "insider_backfill": (cfg["insider_backfill_hour"], 0),
    }[job_name]


def _interrupted_job_what_is_left(job_name, state, now, cfg):
    """TASK 115C (Part C) - the banner's own "what's left" text for one
    stuck job: when this job has a checkable daily attempts cap (see
    _INTERRUPTED_JOB_ATTEMPTS_KEY's own module comment) AND it has
    genuinely been reached, "attempts used up for today - runs again
    tomorrow at <time>" with the REAL next-run time; otherwise the
    existing per-job custom text (nightly) or the generic retry-
    tonight default, exactly as before this task. Read-only - never
    increments or otherwise mutates any attempts counter itself."""
    if job_name in _INTERRUPTED_JOB_ATTEMPTS_KEY:
        attempts_key = _INTERRUPTED_JOB_ATTEMPTS_KEY[job_name]
        day_key = _interrupted_job_day_key(job_name, state, now)
        attempts_today = (state.get(attempts_key) or {}).get(day_key, 0) if day_key else 0
        if attempts_today >= _DAILY_JOB_RETRY_CAP:
            hour, minute = _interrupted_job_next_run_hour_minute(job_name, cfg)
            return f"attempts used up for today - runs again tomorrow at {hour:02d}:{minute:02d} UTC"
    return _INTERRUPTED_JOB_WHAT_IS_LEFT.get(job_name, _INTERRUPTED_JOB_WHAT_IS_LEFT_DEFAULT)


# TASK 120 (Director-directed, 27 Dec 2026) PART A5: "Did not run"
# (red) state for the Admin Dashboard - each fixed-hour daily job's
# own scheduled (hour, minute) UTC, read from the SAME module-level
# constants its own _X_trigger_due() check above uses (never a second,
# hardcoded copy). Per the Director's own clarification (27 Dec):
# commodities/industries_ai/temp_setback_ai DO run at a fixed daily
# hour (the scheduler checks them every day at that hour; only WHICH
# items each one actually refreshes is trigger-based) - included here
# like every other daily job, not treated as schedule-less.
_ADMIN_DID_NOT_RUN_DAILY_SCHEDULE = {
    "nightly": lambda: (int(os.environ.get("NIGHTLY_SCAN_UTC_HOUR", "20")), 0),
    "top100": lambda: (int(os.environ.get("TOP100_UTC_HOUR", "23")), 0),
    "rising_stars": lambda: (int(os.environ.get("RISING_STARS_UTC_HOUR", "0")),
                              int(os.environ.get("RISING_STARS_UTC_MINUTE", "30"))),
    # TASK 138 PART A (Director-directed, owner-approved, 31 Dec 2026).
    "card_extras": lambda: (int(os.environ.get("CARD_EXTRAS_UTC_HOUR", "0")),
                             int(os.environ.get("CARD_EXTRAS_UTC_MINUTE", "45"))),
    "temp_setback": lambda: (_TEMP_SETBACK_HOUR, _TEMP_SETBACK_MINUTE),
    "temp_setback_ai": lambda: (_TEMP_SETBACK_AI_HOUR, _TEMP_SETBACK_AI_MINUTE),
    "commodities": lambda: (_COMMODITIES_HOUR, _COMMODITIES_MINUTE),
    "industries_ai": lambda: (_INDUSTRIES_AI_HOUR, _INDUSTRIES_AI_MINUTE),
    "cyclical_gems": lambda: (_CYCLICAL_GEMS_HOUR, _CYCLICAL_GEMS_MINUTE),
}

# Checked ONLY while each job's own switch is on (Director's own A5
# text, 27 Dec) - (schedule_fn, is_live_fn) per job. Reuses each
# engine's own ai_live() - never a second, duplicated env-var check.
_ADMIN_DID_NOT_RUN_SWITCH_GATED = {
    "cyclical_gems_ai": (
        lambda: (_CYCLICAL_GEMS_AI_HOUR, _CYCLICAL_GEMS_AI_MINUTE),
        lambda: __import__("cyclical_gems_ai_engine").ai_live(),
    ),
    "temp_setback_v2_ai": (
        lambda: (_TEMP_SETBACK_AI_HOUR, _TEMP_SETBACK_AI_MINUTE),
        lambda: __import__("temp_setback_v2_ai_engine").ai_live(),
    ),
}

_ADMIN_DID_NOT_RUN_GRACE_HOURS = 2


def _admin_job_ran_at_or_after(job_statuses_by_name, job_name, scheduled_at):
    """True iff job_statuses_by_name[job_name]'s own last_run_at is a
    real, parseable timestamp at or after `scheduled_at` (tz-aware
    UTC) - i.e. this job has already completed its attempt for the
    run `scheduled_at` represents. False for a missing row, or one
    whose last_run_at can't be parsed (never raises)."""
    row = job_statuses_by_name.get(job_name)
    if not row or not row.get("last_run_at"):
        return False
    try:
        last_run = datetime.fromisoformat(row["last_run_at"])
    except (TypeError, ValueError):
        return False
    if last_run.tzinfo is None:
        last_run = last_run.replace(tzinfo=timezone.utc)
    return last_run.astimezone(timezone.utc) >= scheduled_at


def admin_did_not_run_jobs(now=None, job_statuses=None, grace_hours=None):
    """[job_name, ...] - every job that has not completed an attempt
    for today's (or, for "industries", this week's) scheduled run,
    more than `grace_hours` (default _ADMIN_DID_NOT_RUN_GRACE_HOURS,
    2) past when it should have started. A job not yet due today (or
    whose own switch is off, for the two switch-gated entries) is
    never flagged - this is "missing", never "early".

    `now`/`job_statuses` (test seams): default to the real current UTC
    time / a live admin_metrics_store.all_job_statuses() read for
    every real caller (the Admin Dashboard page itself). `grace_hours`
    (TASK 134, Director-directed, owner-approved, 31 Dec 2026): an
    explicit override - the Admin Dashboard's own display still uses
    the original 2h grace (passing nothing), while check_and_alert_
    job_health()'s own missed-run ALERT uses a separate, longer 3h
    grace (passing 3) - two different thresholds for two different
    purposes, sharing this SAME schedule-lookup logic rather than a
    2nd copy of it. Never raises - returns [] if admin_metrics_store
    itself is unavailable."""
    now = now or datetime.now(timezone.utc)
    grace_hours = _ADMIN_DID_NOT_RUN_GRACE_HOURS if grace_hours is None else grace_hours
    if job_statuses is None:
        if admin_metrics_store is None:
            return []
        try:
            job_statuses = admin_metrics_store.all_job_statuses()
        except Exception:
            return []
    by_name = {r["job"]: r for r in job_statuses}
    today = now.date()
    flagged = []

    for job_name, schedule_fn in _ADMIN_DID_NOT_RUN_DAILY_SCHEDULE.items():
        hour, minute = schedule_fn()
        scheduled_at = datetime(today.year, today.month, today.day, hour, minute, tzinfo=timezone.utc)
        if now < scheduled_at + timedelta(hours=grace_hours):
            continue
        if not _admin_job_ran_at_or_after(by_name, job_name, scheduled_at):
            flagged.append(job_name)

    for job_name, (schedule_fn, is_live_fn) in _ADMIN_DID_NOT_RUN_SWITCH_GATED.items():
        try:
            if not is_live_fn():
                continue
        except Exception:
            continue
        hour, minute = schedule_fn()
        scheduled_at = datetime(today.year, today.month, today.day, hour, minute, tzinfo=timezone.utc)
        if now < scheduled_at + timedelta(hours=grace_hours):
            continue
        if not _admin_job_ran_at_or_after(by_name, job_name, scheduled_at):
            flagged.append(job_name)

    # "industries" - genuinely weekly (Saturday 23:00 UTC checkpoint,
    # same as _industries_trigger_due() above) - flagged only once
    # this week's own checkpoint is more than `grace_hours` in the past.
    try:
        import commodities_engine
        checkpoint = commodities_engine._most_recent_saturday_2300_utc(now)
        if now >= checkpoint + timedelta(hours=grace_hours):
            if not _admin_job_ran_at_or_after(by_name, "industries", checkpoint):
                flagged.append("industries")
    except Exception:
        pass

    return flagged


# TASK 134 (Director-directed, owner-approved, 31 Dec 2026) - item 1c's
# own, longer grace period for the "did not run" ALERT (distinct from
# the Admin Dashboard's own 2h display threshold above).
_JOB_FAILURE_MISSED_RUN_GRACE_HOURS = 3


def check_and_alert_job_health(log=print, now=None):
    """TASK 134 - item 1: puts the SAME failures the Admin Dashboard's
    own "Nightly jobs - last run" table already shows into the owner-
    only admin bell (owner_alerts_store, source="job_failure", HIGH
    priority), one entry per job per UTC day (updated in place on
    every later tick the same day, never duplicated):
      a) any job whose last recorded result is "error"/"timeout".
      b) any job that has used up today's own daily retry cap
         (_INTERRUPTED_JOB_ATTEMPTS_KEY) without a recorded "ok"
         result for today.
      c) any job more than _JOB_FAILURE_MISSED_RUN_GRACE_HOURS (3)
         past its own scheduled time with no completed attempt at all
         (admin_did_not_run_jobs(), same schedule config the Admin
         Dashboard's own 2h "did not run" display already uses, just
         a longer grace for this alert).
    Also sends ONE push to the owner per job per day (only on the
    FIRST detection that day - add_alert()'s own return value tells
    this apart from a routine same-day re-check). Never raises -
    every alert/push write is already defensive at its own layer
    (owner_alerts_store.add_alert() never raises; push failures are
    caught here) so a bad write can never break this function, let
    alone the scheduler tick that calls it."""
    if owner_alerts_store is None:
        return
    now = now or datetime.now(timezone.utc)
    link = owner_alerts_store.admin_dashboard_link()
    try:
        job_statuses = admin_metrics_store.all_job_statuses() if admin_metrics_store else []
    except Exception:
        job_statuses = []
    by_name = {r["job"]: r for r in job_statuses}
    today = now.strftime("%Y-%m-%d")

    def _notify(job_name, reason):
        is_new = owner_alerts_store.alert_job_failure(job_name, reason, link=link, log=log)
        if is_new:
            _push_job_failure_to_owner(job_name, reason, link, log=log)

    # a) failed/raised.
    for row in job_statuses:
        if row.get("result") in ("error", "timeout"):
            _notify(row["job"], f"{row['result']}: {row.get('detail') or 'no detail recorded'}")

    # b) daily attempt cap exhausted without a recorded success today.
    try:
        state = _load_state()
    except Exception:
        state = {}
    for job_name, attempts_key in _INTERRUPTED_JOB_ATTEMPTS_KEY.items():
        try:
            day_key = _interrupted_job_day_key(job_name, state, now)
            attempts_today = (state.get(attempts_key) or {}).get(day_key, 0) if day_key else 0
            if attempts_today < _DAILY_JOB_RETRY_CAP:
                continue
            row = by_name.get(job_name)
            succeeded_today = (
                row is not None and row.get("result") == "ok"
                and (row.get("last_run_at") or "").startswith(today)
            )
            if not succeeded_today:
                _notify(job_name, f"used up today's {_DAILY_JOB_RETRY_CAP} retry attempts "
                                   f"without succeeding")
        except Exception as e:
            log(f"[scheduler] check_and_alert_job_health: attempt-cap check for "
                f"{job_name} failed: {e}")

    # c) missed run entirely, 3h past due.
    try:
        for job_name in admin_did_not_run_jobs(
                now=now, job_statuses=job_statuses,
                grace_hours=_JOB_FAILURE_MISSED_RUN_GRACE_HOURS):
            hour, minute = _job_failure_due_time(job_name)
            due_text = (f"did not run - was due around {hour:02d}:{minute:02d} UTC"
                        if hour is not None else "did not run - more than "
                        f"{_JOB_FAILURE_MISSED_RUN_GRACE_HOURS}h past its own due time")
            _notify(job_name, due_text)
    except Exception as e:
        log(f"[scheduler] check_and_alert_job_health: missed-run check failed: {e}")


def _job_failure_due_time(job_name):
    """(hour, minute) UTC for `job_name`'s own scheduled run, from the
    SAME config admin_did_not_run_jobs() itself reads - (None, None)
    for "industries" (a weekly Saturday checkpoint, not a daily hour)
    or any job this module has no schedule entry for."""
    if job_name in _ADMIN_DID_NOT_RUN_DAILY_SCHEDULE:
        return _ADMIN_DID_NOT_RUN_DAILY_SCHEDULE[job_name]()
    if job_name in _ADMIN_DID_NOT_RUN_SWITCH_GATED:
        return _ADMIN_DID_NOT_RUN_SWITCH_GATED[job_name][0]()
    return None, None


def _push_job_failure_to_owner(job_name, reason, link, log=print):
    try:
        import ai_gate
        import push_send
        if not push_send.is_configured():
            return
        push_send.send_to_email(
            ai_gate.owner_email(),
            f"Job failed: {job_name}",
            reason,
            url=link,
        )
    except Exception as e:
        log(f"[scheduler] job-failure push for {job_name} failed: {e}")


def interrupted_jobs_banner_items(state=None, now=None):
    """TASK 110 (Director-directed, urgent, 24 Dec 2026): Admin Dashboard
    banner data - one item per job that _mark_job_started() marked
    started but _clear_job_started() never cleared, AND whose own lock
    is NOT currently live (i.e. genuinely stuck - a job that's actively
    running right now, with a fresh heartbeat, is just busy, not
    interrupted). Returns [] when nothing is stuck, same shape whether
    that's because every job finished normally or because this process
    just booted with an empty state file.

    `state`/`now` (test seams): default to _load_state()/the real
    current UTC time for every real caller (the Admin Dashboard page
    itself).

    TASK 115C (Part C): "what_is_left" is now _interrupted_job_what_
    is_left()'s own per-job, attempts-aware text (see that function's
    own docstring) rather than always the generic/per-job-fixed text -
    a job that has genuinely used up today's retry budget now says so,
    with its own real next-run time, instead of claiming it "will
    retry automatically on the next scheduler tick" when it won't."""
    state = state if state is not None else _load_state()
    now = now or datetime.now(timezone.utc)
    cfg = _cfg()
    started = state.get("job_started_at") or {}
    items = []
    for job_name in _INTERRUPTIBLE_JOB_NAMES:
        rec = started.get(job_name)
        if not rec:
            continue
        if _job_lock_is_live(job_name):
            continue
        items.append({
            "job": job_name,
            "started_at": rec.get("at"),
            "what_is_left": _interrupted_job_what_is_left(job_name, state, now, cfg),
        })
    return items


def queue_top100_job_now(cfg, log=print):
    """TASK 110 (Director-directed, urgent, 24 Dec 2026): the Admin
    Dashboard's owner-only "Run Top 200 job now" button - queues the
    Top 100 job (which itself then triggers Rising Stars/support
    levels, exactly as a normal nightly completion does) for the
    latest scan, WITHOUT waiting for tonight's own 23:00 UTC due-scan
    trigger. Returns (True, scan_day) once queued, or (False, reason)
    if refused:
      - an abandoned nightly worker is still alive (same check the
        due-scan/catch-up blocks use before ever starting a new
        attempt);
      - the "nightly" or "top100" lock is currently live (a scan or
        Top 100 run is genuinely in progress right now - this button
        is for queueing one, not interrupting one);
      - the latest scan (state["last_scan_date"]) still has universes
        missing per _universes_missing_today() - queueing Top 100
        against an incomplete scan would just reproduce the exact
        24 Dec incident this task fixes, so this button refuses rather
        than silently selecting from a partial pool.
    Never touches scan_attempts/job_started_at itself - the resulting
    top100_pending_for is picked up by the EXISTING _top100_trigger_
    due()/_run_top100_job_if_due() machinery (own lock, own attempts
    cap, own started/cleared tracking) on the very next scheduler
    tick, same as any other way Top 100 becomes due."""
    if _abandoned_worker_status("nightly")[0] == "alive":
        return False, "a nightly scan worker is still finishing - try again shortly"
    if _job_lock_is_live("nightly"):
        return False, "a nightly scan is currently running - try again once it finishes"
    if _job_lock_is_live("top100"):
        return False, "the Top 100 job is currently running - try again once it finishes"
    state = _load_state()
    scan_day = state.get("last_scan_date")
    if not scan_day:
        return False, "no scan has been recorded yet - nothing to queue Top 100 from"
    if _universes_missing_today(cfg, scan_day):
        return False, f"the latest scan ({scan_day}) isn't fully saved yet - nothing to queue"
    _mark_top100_pending(scan_day, datetime.now(timezone.utc), "manual")
    log(f"[scheduler] Top 100 for {scan_day} queued manually via the Admin Dashboard")
    return True, scan_day


_PINNED_MISSED_PIN_SAFETY_NET_DAYS = 9


def _universes_needing_scan(cfg):
    """Universes whose SAVED scan is missing or stale - the source of
    truth is the result file, not a 'ran today' marker, so a deploy/
    restart that kills a scan mid-run self-heals on the next check
    instead of silently skipping a whole day.

    Fix 8b, AI fixes round 2 (2026-08-31): staleness threshold depends
    on the universe's own cadence - "daily" keeps the original >20h
    threshold; a bare "weekly" (no pinned day) uses >6 days (144h),
    since it isn't meant to re-scan every night.

    Due-logic fix (30 Sep 2026, owner-directed, Commit 3 of the growth/
    Top100 freshness fix): age is now computed from scan_store.
    load_scan_meta()'s own generated_at ALONE - never blended with
    repriced_at the way load_scan()'s own display-oriented "age_hours"
    reading is (see load_scan_meta()'s own docstring for the full root
    cause: a nightly reprice recomputes Long Score from the STORED
    Intrinsic Value, never runs a fresh DCF, so a universe that only
    ever gets repriced looked "fresh" under the blended reading
    indefinitely and was never judged due for a real rescan again).

    A weekday-pinned universe (mon..sun) is due on ITS OWN weekday
    (UTC) whenever it hasn't already been credited to today (payload's
    own run_night != today, or no payload at all) - a RULE, not an age
    threshold, since the whole point of a weekly pin is "one shot a
    week on this specific night" regardless of how old the last scan
    happens to be on any other night. A missed-pin safety net still
    applies on ANY night: if generated_at is older than
    _PINNED_MISSED_PIN_SAFETY_NET_DAYS (9), it's due regardless of
    today's weekday - covers a pin that was somehow skipped for more
    than a week running, rather than waiting silently for its next
    scheduled night to come back around.

    Commit H (20 Sep 2026): result is sorted by _scan_priority_key - a
    weekday-pinned universe first, then dailies, smallest-first within
    each group (see that function's own docstring for why this order,
    not the reverse: a daily universe missing tonight is due again in
    ~20h; a weekday-pinned one gets exactly one chance a week, so if a
    night's run is cut short - or simply doesn't finish before the UTC
    date rolls over - it's the pinned universe, not a daily one, that
    can't afford to be the one left out). Cadence parsing, _scan_
    priority_key, the 4h hard timeout and the 3-attempt catch-up budget
    are all unchanged by this fix."""
    import scan_store
    now = datetime.now(timezone.utc)
    today_weekday = now.weekday()  # Monday=0..Sunday=6
    today_str = now.strftime("%Y-%m-%d")
    due = []
    for u, cadence in cfg["universe_cadence"].items():
        meta = scan_store.load_scan_meta(u, allow_private=True)
        gen_dt = None
        if meta and meta.get("generated_at"):
            try:
                gen_dt = datetime.fromisoformat(meta["generated_at"])
            except ValueError:
                gen_dt = None
        gen_age_days = ((now - gen_dt).total_seconds() / 86400.0) if gen_dt else None

        if cadence in _WEEKDAY_ABBR:
            is_pinned_night = _WEEKDAY_ABBR[cadence] == today_weekday
            not_yet_credited_tonight = meta is None or meta.get("run_night") != today_str
            missed_pin_safety_net = (
                gen_age_days is not None and gen_age_days > _PINNED_MISSED_PIN_SAFETY_NET_DAYS
            )
            if (is_pinned_night and not_yet_credited_tonight) or missed_pin_safety_net:
                due.append(u)
            continue

        threshold_hours = 20 if cadence == "daily" else 144
        age_hours = (gen_age_days * 24.0) if gen_age_days is not None else None
        if age_hours is None or age_hours > threshold_hours:
            due.append(u)
    due.sort(key=lambda u: _scan_priority_key(u, cfg["universe_cadence"]))
    return due


# Audit fix 2.10: the scheduler thread is memoized once via
# st.cache_resource (app.py); if it ever dies (an unusual exception type
# escaping the try/except in _loop() below, or the thread simply never
# scheduled by the interpreter for some reason), nightly scans and the
# weekly digest silently stop until the next full redeploy, with nothing
# surfacing that it's dead. This module-level timestamp is updated once
# per loop tick (whether or not there was anything to do that tick) so
# any caller can answer "is the loop still alive" without needing access
# to the thread object itself - see heartbeat_age_seconds() below.
# Process-local (a plain module global, not persisted) is intentional:
# the loop only ever runs in the same process that's asking, so there's
# nothing to gain from persisting it across a restart.
_last_heartbeat = None

# Top 100 Commit 2 follow-up (25 Sep 2026, owner-reported): True once
# THIS process's own _loop() has made (or is making) its one boot-time
# immediate attempt at the hourly Top 100 poll - see that block's own
# comment for why a fresh boot needs an immediate shot at a pending
# batch regardless of the persisted inter-poll interval. Same "plain
# module global, not persisted" reasoning as _last_heartbeat above -
# this is specifically about THIS process's own boot, so there is
# nothing to persist across a restart; a NEW process gets its own
# fresh False and thus its own fresh immediate attempt.
_top100_boot_poll_attempted = False

# Director's overnight queue, TASK 5 (12 Oct 2026): "another process
# already holds the lock" used to log every tick (~once a minute) for
# as long as the OTHER process held the "nightly" lock - a multi-hour
# nightly scan could leave dozens of identical lines behind in THIS
# process's own log. Same "plain module global, not persisted"
# reasoning as _top100_boot_poll_attempted above - this is purely
# about not repeating the SAME observation tick after tick within one
# process; a fresh process (or the lock becoming free again) naturally
# gets a fresh False and therefore its own next "newly observed" log
# line. No change to _acquire_job_lock()/_release_job_lock() or any
# locking behaviour - this flag is read/written only around the log
# call itself.
_queued_rescan_lock_skip_logged = False

# CRITICAL (25 Sep 2026, owner-reported): wall-clock time of the last
# "[scheduler] alive" heartbeat LOG line (distinct from _last_heartbeat
# above, which is an in-process timestamp _record_job/heartbeat_age_
# seconds() reads, but is never itself visible in the logs unless some
# job happens to log something that tick). A container can boot, tick
# silently for hours doing nothing wrong (nothing due yet that hour),
# and be indistinguishable in the logs from a container whose loop
# thread died on tick 1 - this week's three outages were each invisible
# for hours for exactly that reason. Plain module global, same
# process-local reasoning as _last_heartbeat/_top100_boot_poll_attempted
# above - nothing to persist across a restart.
_last_heartbeat_log_at = None


def heartbeat_age_seconds():
    """Seconds since the scheduler loop last ticked, or None if it has
    never ticked in this process (start() hasn't been called yet, or the
    process is too young for the thread to have run its first iteration).
    Ticks every _CHECK_EVERY_SECONDS regardless of SCHEDULER_ENABLED - the
    loop itself keeps running even when disabled, it just skips doing any
    work - so this correctly reflects "is the thread alive", not "is a
    job currently due". A healthy scheduler updates this every
    _CHECK_EVERY_SECONDS; a stuck/dead thread shows a growing age with no
    ceiling. Exposed for an admin-only diagnostic (app.py's Stats
    popover) - deliberately not a public route, since a health-check
    endpoint answering "is the background job thread alive" is himself
    the kind of internal-state a public FastAPI route (server.py) has no
    reason to expose."""
    if _last_heartbeat is None:
        return None
    return time.time() - _last_heartbeat


# URGENT Commit 3 (24 Sep 2026, owner-reported): per-job hard timeout
# ceiling, keyed by job_name (see _record_job()'s own comment) - the
# fix for the earnings-calendar refresh hanging on a network call with
# no timeout at all and wedging this single scheduler thread for ~3h,
# blocking every other job behind it (scan, digest, watchdog, backup,
# top100) until a redeploy freed it. Generous enough that no legitimate
# run should ever hit it - "nightly" in particular can genuinely run
# over an hour on a big universe, now with retry backoff on top (see
# nightly_scan.py's own crumb-retry fix) - but bounded, so a genuinely
# wedged call can never again block indefinitely. "earnings_refresh"
# is deliberately tight: EARNINGS_WEEKLY_CAP already caps it to a small
# per-run batch, so a run anywhere near this ceiling IS the hang, not
# normal variance.
_JOB_HARD_TIMEOUT_SECONDS = {
    "nightly": 4 * 3600,
    "watchdog": 10 * 60,
    "quote_recorder_asx": 15 * 60,
    "quote_recorder_us": 15 * 60,
    "backup": 30 * 60,
    "volume_check": 5 * 60,
    "top100": 10 * 60,
    # Top 100 Commit 2 (25 Sep 2026, owner-reported): the hourly poll-
    # only job (see _run_top100_poll and its own _loop() block) - a
    # single batch retrieve() plus, on "ended", iterating and saving
    # up to MAX_NIGHTLY_SCORES results. Never selects or submits (that
    # stays nightly-only, under the "top100" ceiling above), so this
    # ceiling is deliberately much tighter than "top100"'s own 10min.
    "top100_poll": 5 * 60,
    "earnings_refresh": 15 * 60,
    "digest": 15 * 60,
    # TASK 56 (13 Nov 2026): a one-off pass over EVERY stored row in
    # EVERY stored universe (private included) - genuinely larger than
    # any single night's due-scan set ("nightly" above only ever covers
    # the universes due THAT night). Generous on purpose, same
    # reasoning as "nightly"'s own comment - this should never need
    # more than a few hours even cold-cache, but a stuck run must still
    # release the lock eventually rather than block every future
    # refresh attempt forever.
    "quality_v2_refresh": 6 * 3600,
}
_JOB_HARD_TIMEOUT_DEFAULT_SECONDS = 15 * 60

# URGENT (25 Sep 2026, owner-reported): minimum spacing between hourly
# Top 100 poll ATTEMPTS (see _loop()'s own comment on its dispatch
# block) - deliberately named "attempt", not "success": the timestamp
# is persisted before _record_job() runs, so a failed/timed-out
# attempt still advances it and the interval still holds, rather than
# retrying every single tick on a persistent failure.
_TOP100_POLL_MIN_INTERVAL_SECONDS = 60 * 60

# CRITICAL (25 Sep 2026, owner-reported): how often _loop() logs an
# unconditional "[scheduler] alive" heartbeat line, regardless of
# whether any job was due that tick - see _last_heartbeat_log_at's own
# docstring for why silence alone is not distinguishable from a dead
# loop without this.
_HEARTBEAT_LOG_INTERVAL_SECONDS = 30 * 60

# Director TASK 11 PART A (17 Oct 2026) tried a role-gated periodic
# "[mem] ... streamlit" line inside _loop(), on the theory that
# _process_role() == "streamlit" would reliably identify app.py's own
# Streamlit subprocess. TASK 12 (18 Oct 2026, Director-directed)
# replaces that approach entirely - production showed zero such lines
# after 791276d went live, for two real reasons: (a) the Streamlit-side
# copy of this loop only starts once a browser session first loads
# app.py (st.cache_resource-wrapped - see app.py's own _start_
# background_scheduler()), so it can sit idle for a long time after a
# fresh deploy; (b) _process_role()'s sys.argv[0] heuristic was simply
# wrong in production - Streamlit rewrites sys.argv[0] to the app
# script's own path, which never contains the substring "streamlit" at
# all, so every "[scheduler] loop started" line (both processes) was
# mislabeled role=fastapi.
#
# The fix moves the measurement out of the Streamlit-side loop
# entirely and into the FastAPI process (server.py's own lifespan()
# always runs there, at pid 1, from the moment the container boots -
# no "wait for a visitor" gap, and no need to trust _process_role() at
# all): server.py already holds the Streamlit child's Popen handle
# (_streamlit_proc), so it hands this module the child's pid via
# set_streamlit_pid() right after spawning it, and _loop() - which
# ALSO always runs in the FastAPI process, since lifespan() calls
# start_with_retry() there too - logs both processes' own RSS together
# every _PROCESS_MEM_LOG_INTERVAL_SECONDS, reading the Streamlit
# child's /proc/<pid>/status directly rather than asking that process
# to report on itself. This is independent of both visitor traffic
# (server.py's own lifespan runs at boot, not on first page view) and
# of _process_role() (whose only remaining job, after this task, is
# the cosmetic role= label on the "[scheduler] loop started"/"alive"
# lines - see that function's own TASK 12 fix below).
_streamlit_subprocess_pid = None
_last_process_mem_log_at = None
_PROCESS_MEM_LOG_INTERVAL_SECONDS = 30 * 60

# TASK 21 (Director-directed, 25 Oct 2026, memory, item 5): updated by
# EVERY _log_mem() call anywhere in this process (nightly per-stage
# samples, the 30-min heartbeat tick, the Streamlit idle-trim thread's
# own samples - whichever process is running this code), so the daily
# peak reflects the finest sampling granularity this process already
# does, not a separate coarser poll of its own. _daily_peak_self_gb is
# THIS process's own peak (pid=None calls - "fastapi" when read from
# server.py's process, "streamlit" when read from app.py's); _daily_
# peak_child_gb is keyed by pid, for a call that read a DIFFERENT
# process's RSS (today, only ever the Streamlit child, read from the
# FastAPI side - see set_streamlit_pid()). Reset explicitly by the
# 00:05 UTC summary line in _loop() below, never by _log_mem() itself -
# see that call site's own comment for why the reset has to be there.
_daily_peak_self_gb = None
_daily_peak_child_gb = {}
_last_daily_peak_summary_date = None


def set_streamlit_pid(pid):
    """Called once by server.py's lifespan(), immediately after it
    spawns the Streamlit subprocess (_streamlit_proc = _start_
    streamlit()) - hands this module the child's pid so _loop()'s own
    periodic memory log (see _PROCESS_MEM_LOG_INTERVAL_SECONDS above)
    can read ITS memory directly, without that process needing to
    measure or report on itself at all. A plain module global, same
    "process-local, nothing persisted" reasoning as _last_heartbeat and
    friends above - only the ONE process that actually spawned
    Streamlit (server.py's FastAPI process) ever calls this, so the
    periodic memory log below naturally never fires in any OTHER
    process (there is nothing to gate on besides "do I have a pid to
    read")."""
    global _streamlit_subprocess_pid
    _streamlit_subprocess_pid = pid


# TASK 21 (Director-directed, 25 Oct 2026, memory, "STREAMLIT GROWTH"):
# the FastAPI process's own periodic [mem] tick above (_PROCESS_MEM_LOG_
# INTERVAL_SECONDS) reads the Streamlit child's RSS over /proc, but a
# malloc_trim(0) call only ever returns memory to the OS for the CALLING
# process's own heap - it cannot trim a different process's heap from
# across a process boundary. Streamlit (app.py) never has a periodic
# background tick of its own at all (it's a script that only re-runs on
# a page view/interaction), so this gives it one: a single daemon thread,
# started once per process the first time any session renders a page
# (see note_streamlit_activity()/_maybe_start_streamlit_idle_trim_thread()
# below), sleeping the SAME 30-minute interval as the FastAPI side for
# consistency, trimming only when no session has touched this process
# for at least _STREAMLIT_IDLE_TRIM_AFTER_SECONDS (10 minutes) - an
# active session is left completely alone, never trimmed mid-use.
_streamlit_last_activity_at = None
_streamlit_idle_trim_thread_started = False
_STREAMLIT_IDLE_TRIM_AFTER_SECONDS = 10 * 60


def note_streamlit_activity():
    """Called once per script rerun from app.py's own top level (right
    after st.set_page_config() - every page view/interaction, in every
    session, re-runs app.py top-to-bottom, so this fires on every one of
    them). Deliberately a plain module-level global, not st.session_
    state, specifically so "last activity" is shared across every
    session in this process rather than scoped to one visitor - the
    whole point is "has ANY session touched this process recently", not
    "has THIS session". Cheap (one timestamp write) so calling it on
    every single rerun costs nothing worth guarding against. Also makes
    sure the idle-trim thread itself is running (see below) - the first
    rerun in this process's lifetime is what starts it."""
    global _streamlit_last_activity_at
    _streamlit_last_activity_at = time.time()
    _maybe_start_streamlit_idle_trim_thread()


def _maybe_start_streamlit_idle_trim_thread():
    """Starts _streamlit_idle_trim_loop() below exactly once per
    process, guarded by _streamlit_idle_trim_thread_started - without
    this guard, calling this from note_streamlit_activity() (itself
    called on every single rerun) would spawn a new thread on every
    single page view. Daemon thread, so it never blocks process
    shutdown and needs no explicit stop signal."""
    global _streamlit_idle_trim_thread_started
    if _streamlit_idle_trim_thread_started:
        return
    _streamlit_idle_trim_thread_started = True
    threading.Thread(target=_streamlit_idle_trim_loop, daemon=True,
                      name="streamlit-idle-trim").start()


def _streamlit_idle_trim_tick():
    """One tick's worth of _streamlit_idle_trim_loop()'s own body -
    extracted so it's directly testable (same "extract the inline block
    so it's testable" pattern this module already uses for _run_top100_
    job_if_due() - see that function's own docstring), with no change
    in behaviour from the extraction itself. Trims only when a session
    has touched this process before (last is not None) AND it's been
    idle for at least _STREAMLIT_IDLE_TRIM_AFTER_SECONDS - an active
    session (idle_for below the threshold) is left alone. Returns the
    idle duration in seconds when a trim was attempted, else None, so a
    test can assert on it without parsing the log line."""
    last = _streamlit_last_activity_at
    idle_for = (time.time() - last) if last is not None else None
    if idle_for is not None and idle_for >= _STREAMLIT_IDLE_TRIM_AFTER_SECONDS:
        _label = f"streamlit idle {idle_for / 60:.0f}m"
        _log_mem(print, _label)
        _malloc_trim_and_log(print, _label)
        return idle_for
    return None


def _streamlit_idle_trim_loop():
    """Runs for the lifetime of the Streamlit process. NEVER raises out
    of its own try/except per tick - this is an unsupervised daemon
    thread, so an uncaught exception here would silently kill the loop
    forever with nothing to notice or restart it."""
    while True:
        time.sleep(_PROCESS_MEM_LOG_INTERVAL_SECONDS)
        try:
            _streamlit_idle_trim_tick()
        except Exception:
            pass


# Audit fixes Commit 3 (30 Sep 2026, owner-directed): abandoned-worker
# tracking. Problem (a6323ee + 24de00e): on a hard timeout, _record_job
# below logs, records "timeout", and re-raises - but every call site's
# own `finally: _release_job_lock(...)` released the "nightly" lock
# unconditionally regardless, so THIS SAME PROCESS's very next tick (a
# due-scan, a catch-up, or a queued Rescan-now) could re-acquire it and
# start a second full scan concurrently with the first one's still-
# running (abandoned) worker thread - doubling yfinance load for the
# rest of that run, the same failure mode URGENT Commit 3 (25 Sep 2026)
# already fixed for the cross-process case, just from a same-process
# trigger instead.
#
# In-process only, deliberately - same reasoning as _last_heartbeat/
# _top100_boot_poll_attempted above (plain module globals, nothing
# persisted): a daemon thread (every _record_job worker is one - see
# that function's own docstring) is killed outright when ITS OWN
# process exits, so there is nothing here to survive, or need to
# survive, a restart. A genuinely different process (server.py's vs
# app.py's own separate scheduler thread - see start()'s own docstring)
# still relies on the existing cross-process heartbeat-staleness reclaim
# (_JOB_LOCK_HEARTBEAT_STALE_SECONDS) once this process stops refreshing
# the lock file's heartbeat past the timeout - a real but bounded
# residual gap (up to 10 minutes), no worse than every other lock this
# module manages, and outside this commit's own "scoped to lock handling
# only" mandate for the SAME-process door this closes.
_abandoned_workers = {}

# How long an abandoned "nightly" worker is treated as still blocking a
# fresh scan before this process gives up waiting on it entirely and
# lets a new one start anyway - a safety valve against a worker stuck in
# a blocking call the cooperative cancel_event can't interrupt (the
# per-ticker check in nightly_scan.run_universe_scan() only fires
# BETWEEN tickers, never inside one already in flight).
ABANDONED_WORKER_MAX_HOURS = 4


def _mark_worker_abandoned(job_name, thread, cancel_event):
    """Records `job_name`'s worker `thread` (still alive - the caller,
    _record_job's own timeout path, already confirmed this) as abandoned,
    for _abandoned_worker_status() below to check on later ticks before
    letting a fresh scan start. `cancel_event` (may be None) is nudged
    `.set()` on every subsequent status check, not just here - covers a
    worker that hadn't reached its own first per-ticker check yet at the
    moment of abandonment."""
    _abandoned_workers[job_name] = {
        "thread": thread,
        "cancel_event": cancel_event,
        "pid": os.getpid(),
        "started": datetime.now(timezone.utc).isoformat(),
        "abandoned_at": time.time(),
    }


def _abandoned_worker_status(job_name):
    """("alive", info) if `job_name` has a recorded abandoned worker
    thread that is STILL running (and its cancel_event, if any, is
    nudged again here) - the caller should skip starting a fresh scan
    and log why. ("expired", info) if that worker has been abandoned for
    over ABANDONED_WORKER_MAX_HOURS - the caller may proceed anyway (a
    worker that ignores its cancel flag for that long is being treated
    as permanently stuck, not merely slow). (None, None) if nothing is
    recorded, or the recorded thread has since exited on its own
    (silently clears the record - the ordinary, expected outcome once
    cancellation reaches it, needs no special caller-side handling)."""
    info = _abandoned_workers.get(job_name)
    if info is None:
        return None, None
    if not info["thread"].is_alive():
        _abandoned_workers.pop(job_name, None)
        return None, None
    if info["cancel_event"] is not None:
        info["cancel_event"].set()
    if time.time() - info["abandoned_at"] > ABANDONED_WORKER_MAX_HOURS * 3600:
        return "expired", info
    return "alive", info


# TASK 120 (Director-directed, 27 Dec 2026) PART A1: see _record_job()'s
# _tracking_log() below for the false-positive this excludes - matches
# an explicit "0 failed" (any amount of whitespace, word-boundaried so
# it doesn't also match e.g. "10 failed").
_ZERO_FAILED_RE = re.compile(r"\b0\s+failed\b")

# TASK 120 (Director-directed, 27 Dec 2026) PART A4: "a short result
# per job" - a line is treated as that job's own summary if it
# mentions one of these common result words. Deliberately broad (every
# real nightly job's own summary line uses at least one of these) -
# see _tracking_log()'s own comment for why the LAST matching line
# wins, and why a job with none of these is left with no detail
# (never a reason to invent one).
_SUMMARY_LINE_RE = re.compile(
    r"\b(ok|passed|ingested|sent|scored|collected|shown|computed|saved|selected)\b",
    re.IGNORECASE)


def _record_job(job_name, log, run_fn, lock_name=None, cancel_event=None, log_error=None):
    """Director's 2-task queue, TASK 1 (13 Oct 2026): `log_error`
    (optional, defaults to `log` for every pre-existing caller/test
    that doesn't pass it - no behaviour change there) is a SEPARATE
    callable for this function's own hard-TIMED-OUT line below - a
    genuine, actionable failure, deliberately never redirected to info
    severity the way a caller's routine `log` may have been (see
    _as_routine_logger()'s own docstring). Every OTHER line in this
    function (and everything run_fn itself logs through the plain
    `log`/`_tracking_log`) is unaffected by this parameter.

    Times run_fn(wrapped_log) and records the result to
    admin_metrics_store's job_status table for the Admin Dashboard's
    NIGHTLY JOBS table - WITHOUT changing any _run_* function's own
    body. Every _run_* job already wraps its own work in try/except and
    logs a line containing "failed" rather than raising (so one bad
    universe/ticker never stops the rest of that job) - wrapping the log
    function they're already given, rather than their return value
    (there isn't one), lets this count how many "failed" lines a run
    logged with zero changes to any job's existing, already-tested error
    handling:
      - 0 "failed" lines logged  -> 'ok'
      - >=1 "failed" line logged -> 'warn' (the job completed, but at
        least one step inside it didn't)
      - an exception escapes run_fn entirely (every _run_* function's
        own top-level try/except means this should be rare - one more
        outer safety net, same convention as _loop()'s own try/except
        around the whole tick) -> 'error', then re-raised so the
        existing job-lock `finally` and outer loop error handling still
        see it exactly as before this existed.
    Never changes whether/how the job itself runs; the metrics write
    itself is try/except-guarded so a logging bug here can never take a
    real job down.

    18 Sep 2026 heartbeat fix: this same wrapper is also the natural
    place to refresh the job lock's heartbeat (see
    _refresh_job_lock_heartbeat's own docstring). `lock_name` (URGENT
    Commit 3, 25 Sep 2026) is the string used at the matching
    _acquire_job_lock/_release_job_lock call site - defaults to
    job_name, true for every call site except the hourly Top 100 poll
    (see _loop()'s own comment there for why that one legitimately
    differs: it shares the nightly job's "top100" lock but reports
    under its own "top100_poll" name for admin-metrics purposes).

    URGENT Commit 3 (25 Sep 2026, owner-reported): heartbeat refresh
    used to happen ONLY inside _tracking_log, i.e. only when the
    running job itself logged a line - the original design assumed
    that would always be frequent enough. It wasn't: Railway logs from
    the night this fired for real show a genuinely-alive catch-up scan
    (mid-run, between universes) losing its lock to a SECOND process
    (server.py's and app.py's own independent scheduler threads - see
    start()'s own docstring for why both legitimately exist) after its
    heartbeat sat unrefreshed for 175s - past _JOB_LOCK_FOREIGN_BOOT_
    STALE_SECONDS (120s), simply because nothing it did happened to log
    a line for that stretch (most likely resolving the next universe's
    own ticker list). The second process then ran its own full scan of
    the same universes concurrently with the first, doubling yfinance
    load for the rest of the run. Fix: heartbeat refresh is now ALSO
    driven by wall-clock time alone, via the join-loop below - a job
    that logs constantly and a job that logs nothing for minutes both
    get their heartbeat refreshed at least every _JOB_LOCK_ACTIVE_
    REFRESH_SECONDS, provably keeping it well under the reclaim
    thresholds for as long as its worker thread is actually alive. See
    module-level comment above _JOB_LOCK_HEARTBEAT_STALE_SECONDS for
    the full incident writeup.

    run_fn executes on a SEPARATE worker thread (unrelated to the
    heartbeat fix above - this dates to the same-day EARLIER hard-
    timeout fix), and THIS thread (the scheduler's own single
    processing thread) joins it with a hard per-job-type ceiling
    (_JOB_HARD_TIMEOUT_SECONDS) instead of calling run_fn directly -
    the fix for the earnings-calendar refresh hanging on a network call
    with no timeout of its own and wedging this thread for ~3h,
    blocking every other job behind it until a redeploy freed it. On a
    timeout: logs loudly, records result "timeout" (a new bucket
    alongside ok/warn/error) to admin_metrics_store, and raises
    TimeoutError - same "log then re-raise, let the existing job-lock
    finally and outer loop error handling see it" contract every other
    failure already gets below, so nothing downstream needs to know
    timeouts are a new case. The worker thread itself is left running,
    as a daemon - Python has no safe way to force-kill a thread stuck in
    a blocking C-level network call - but it can never again hold up
    THIS thread past the ceiling, which is the actual guarantee this
    exists to make; a daemon thread is killed outright when the process
    exits, so nothing lingers past a redeploy either.

    Audit fixes Commit 3 (30 Sep 2026, owner-directed): `cancel_event`
    (optional threading.Event, currently only ever passed for job_name
    "nightly") closes the other half of the same problem. On a timeout,
    the abandoned worker thread is now also registered via _mark_worker_
    abandoned() (see that function's own docstring) BEFORE raising -
    the caller's own lock-release logic checks _abandoned_worker_status()
    on later ticks and skips starting a fresh scan while it's still
    alive, and this function nudges cancel_event.set() on every such
    check so the worker itself has a real chance to notice and exit
    (nightly_scan.run_universe_scan()'s own per-ticker loop checks it -
    see that function's own cancel_event docstring), rather than merely
    being ignored forever."""
    lock_name = lock_name or job_name
    log_error = log_error or log
    fail_count = [0]
    first_failure_line = [None]
    last_summary_line = [None]

    def _tracking_log(msg):
        msg_str = str(msg)
        # TASK 120 (Director-directed, 27 Dec 2026) PART A1: the old
        # plain substring check counted ANY line containing "failed" -
        # including a job's own routine success summary line (e.g.
        # "ingested: 5 ok, 0 failed", "0 scored, 100 failed" would be
        # correctly counted, but "12 ok, 0 failed" was WRONGLY counted
        # too), so a fully successful run could still show as "warn" on
        # the Admin Dashboard's nightly jobs table. Fix: only "0 failed"
        # (an explicit zero-count summary) is excluded - every other
        # mention of "failed" (a nonzero count, or a plain failure
        # message with no count at all) still counts exactly as before.
        if "failed" in msg_str and not _ZERO_FAILED_RE.search(msg_str):
            fail_count[0] += 1
            # PART A4: the FIRST real failing line's own text, verbatim
            # - shown under a 'warn'/'error' row on the Admin Dashboard
            # instead of just a bare count, so the owner sees what
            # actually went wrong without opening the server logs.
            if first_failure_line[0] is None:
                first_failure_line[0] = msg_str
        # PART A4: "a short result per job" - every job already logs
        # its own domain-specific summary line somewhere in its run
        # (e.g. "ingested: 40 ok, 0 failed", "105/329 scored",
        # "3 shown") - captured here (the LAST matching line in the
        # run, so a job's own FINAL summary wins over an earlier
        # intermediate one) rather than inventing a new structured-
        # result API across every _run_* job. A job that never logs
        # anything matching this (e.g. watchdog/backup - simple infra
        # jobs with no natural "N of M" summary) just shows no detail
        # on 'ok', same as before this existed.
        if _SUMMARY_LINE_RE.search(msg_str):
            last_summary_line[0] = msg_str
        _refresh_job_lock_heartbeat(lock_name)
        log(msg)

    timeout_seconds = _JOB_HARD_TIMEOUT_SECONDS.get(job_name, _JOB_HARD_TIMEOUT_DEFAULT_SECONDS)
    run_exc = [None]

    def _target():
        try:
            run_fn(_tracking_log)
        except BaseException as e:
            run_exc[0] = e

    t0 = time.time()
    result, detail = "ok", ""
    try:
        worker = threading.Thread(target=_target, name=f"scheduler-job-{job_name}", daemon=True)
        worker.start()
        # URGENT Commit 3: short joins in a loop instead of one big
        # worker.join(timeout_seconds) - refreshes lock_name's heartbeat
        # on every iteration REGARDLESS of whether run_fn has logged
        # anything, so a genuinely-alive job's lock can never again go
        # stale purely from a quiet stretch (see this function's own
        # docstring for the incident this closes). Same total wait
        # bound (timeout_seconds) and same is_alive()-after check as
        # before - only how the wait is broken up changed.
        while True:
            elapsed = time.time() - t0
            remaining = timeout_seconds - elapsed
            if remaining <= 0:
                break
            worker.join(min(_JOB_LOCK_ACTIVE_REFRESH_SECONDS, remaining))
            if not worker.is_alive():
                break
            _refresh_job_lock_heartbeat(lock_name)
        if worker.is_alive():
            elapsed = time.time() - t0
            result = "timeout"
            detail = f"exceeded {timeout_seconds}s hard timeout - abandoned, still running in background"
            log_error(f"[scheduler] {job_name}: TIMED OUT after {elapsed:.0f}s (hard limit "
                f"{timeout_seconds}s) - logging and moving on, not waiting any further; "
                f"the stuck call is abandoned, never force-killed")
            # Audit fixes Commit 3: registers the still-alive worker so
            # later ticks skip starting a fresh scan while it runs - see
            # _mark_worker_abandoned()'s own docstring. The caller's own
            # lock-release logic (due-scan/catch-up/queued-rescan blocks
            # in _loop()) is what actually keeps the "nightly" lock held
            # on a TimeoutError - this alone only tracks the thread.
            _mark_worker_abandoned(job_name, worker, cancel_event)
            raise TimeoutError(f"{job_name} exceeded its {timeout_seconds}s hard timeout")
        if run_exc[0] is not None:
            raise run_exc[0]
        if fail_count[0]:
            result = "warn"
            # PART A4: show the actual first failing line, not just a
            # bare count - falls back to the old count-only message
            # only if that line was somehow never captured (can't
            # normally happen - fail_count[0] is only ever incremented
            # right after setting first_failure_line[0]).
            detail = first_failure_line[0] or f"{fail_count[0]} step(s) logged a failure - see server logs"
        elif last_summary_line[0]:
            detail = last_summary_line[0]
    except BaseException as e:
        # CRITICAL (25 Sep 2026, owner-reported): BaseException, not
        # Exception - _target() above deliberately catches BaseException
        # from run_fn (line ~1637: "except BaseException as e: run_exc[0]
        # = e") and this block re-raises it via `raise run_exc[0]`
        # (line ~1671). Before this fix, THIS except was narrower
        # (Exception only) than what it re-raises, so a run_fn that
        # raised something outside Exception (SystemExit/
        # KeyboardInterrupt/GeneratorExit, or asyncio.CancelledError,
        # which stopped inheriting from Exception in Python 3.8) would
        # both (a) skip the `result, detail = "error", ...` assignment
        # just below, so admin_metrics_store's job_status row would
        # have logged this job as "ok" - the initial default - despite
        # it having actually failed, and (b) propagate straight past
        # this function's own try/except entirely uncaught, up to
        # whichever _loop() dispatch block called it (also only
        # `except Exception` at every one of those call sites) and from
        # there to the tick-level try/except - which, before this same
        # commit's fix there, was ALSO `except Exception`, meaning nothing
        # in the whole chain would have stopped it from killing the
        # scheduler thread outright. This function's own docstring already
        # calls _loop()'s tick-level try/except "one more outer safety
        # net" for exactly this case - it needs to actually be one.
        if result != "timeout":  # don't clobber the more specific bucket set above
            result, detail = "error", str(e)[:200]
        raise
    finally:
        if admin_metrics_store is not None:
            try:
                admin_metrics_store.record_job_result(
                    job_name, result, detail, time.time() - t0)
            except Exception:
                pass


def _rss_gb_for_pid(pid):
    """Resident set size of the process identified by `pid`, in GB -
    best-effort, read straight from /proc/<pid>/status (Linux only,
    which is what Railway's containers run). `pid` may be a real
    numeric pid or the string "self" (/proc/self is a Linux alias for
    the calling process's own directory - see _rss_gb() below). Returns
    None rather than raising on ANY failure - the file isn't there
    (non-Linux dev), the process has already exited, or the content
    doesn't parse - so a log call site using this never needs its own
    try/except.

    TASK 12 (18 Oct 2026, Director-directed): generalised from the
    original self-only _rss_gb() so the FastAPI process can read the
    Streamlit CHILD process's own memory directly (via its Popen
    handle's pid - see set_streamlit_pid() above) rather than asking
    that process to measure and report on itself, which TASK 11's own
    role-gated approach needed and which production showed doesn't
    reliably run at all (see this module's TASK 12 comments above)."""
    try:
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    kb = int(line.split()[1])
                    return kb / (1024.0 * 1024.0)
    except Exception:
        pass
    return None


def _rss_gb():
    """Current resident set size of THIS process, in GB - see
    _rss_gb_for_pid()'s own docstring for the mechanics; this is just
    that function called with pid="self".

    Memory addendum (9 Oct 2026, Director-directed, diagnosis-only
    instruction_addendum_memory_cost.md): added purely to give the
    [mem] log lines below something to report - no other effect, reads
    nothing from Railway, writes nothing anywhere."""
    return _rss_gb_for_pid("self")


def _log_mem(log, label, pid=None):
    """[mem] rss=X.XXGB <label> - see _rss_gb()'s own docstring. Logs
    "unavailable" rather than skipping the line entirely if RSS can't
    be read, so a log search for "[mem]" always finds one line per
    call site regardless of platform.

    `pid` (TASK 12, 18 Oct 2026): optional - when given, reads THAT
    process's memory (via _rss_gb_for_pid()) instead of this one's own,
    e.g. the FastAPI process reading its Streamlit child's RSS. Every
    pre-existing call site omits this and keeps logging its own
    process's memory, exactly as before.

    TASK 21 (25 Oct 2026, memory, item 5): also feeds _daily_peak_
    self_gb/_daily_peak_child_gb above - every call site in this
    process, existing or new, now contributes a sample to the running
    daily peak the 00:05 UTC summary line reads, with no call site
    needing to know that tracking exists."""
    global _daily_peak_self_gb
    rss = _rss_gb_for_pid(pid) if pid is not None else _rss_gb()
    log(f"[mem] rss={rss:.2f}GB {label}" if rss is not None else f"[mem] rss=unavailable {label}")
    if rss is not None:
        if pid is None:
            _daily_peak_self_gb = rss if _daily_peak_self_gb is None else max(_daily_peak_self_gb, rss)
        else:
            _daily_peak_child_gb[pid] = (
                rss if pid not in _daily_peak_child_gb else max(_daily_peak_child_gb[pid], rss)
            )


def _malloc_trim_and_log(log, label):
    """Calls glibc's malloc_trim(0) - asks the C allocator to return
    freed-but-still-retained heap arenas back to the OS, which CPython
    otherwise rarely does on its own after a burst of many short-lived
    allocations (see MEMORY_COST_ADDENDUM_REPORT.md's own cause #3: a
    nightly scan/Top 200 batch runs in-process, and freed DataFrames/
    dicts from it typically stay resident as RSS long after they are
    genuinely unused).

    Memory addendum round 2 (9 Oct 2026, Director-directed, build go):
    Linux-only (glibc's malloc_trim has no equivalent on every other
    libc) and best-effort - NEVER raises, same "must have no other
    effect" guarantee as _log_mem() above; a failed trim attempt can
    never break the scan/batch it rides on. Deliberately NOT called
    inside a per-ticker loop (the Director's own explicit instruction) -
    it is a whole-process operation, only meaningful once a universe's/
    batch's full set of allocations has already been freed, not after
    every single ticker.

    This does not change the SIZE of this process's own caches (see
    get_ticker_info()/get_price_history()'s new max_entries=2000, the
    other half of this round) - it only returns memory the process had
    already freed internally but the OS never got back. The two are
    complementary, not alternatives."""
    if sys.platform != "linux":
        return
    try:
        import ctypes
        _before = _rss_gb()
        ctypes.CDLL("libc.so.6").malloc_trim(0)
        _after = _rss_gb()
        if _before is not None and _after is not None:
            log(f"[mem] trimmed: rss {_before:.2f}GB -> {_after:.2f}GB {label}")
        else:
            log(f"[mem] trimmed: rss unavailable {label}")
    except Exception:
        pass


# TASK 21 (Director-directed, 25 Oct 2026, memory, "DAILY RETENTION"):
# every function below is a @st.cache_data(ttl=86400) that only the
# scheduler's own overnight sequence calls with any real frequency - the
# scanner_engine.py universe-constituent fetchers (used to build tonight's
# scan pool AND the Top 200 pool re-selection) and the attention-top-up
# signal fetchers (trends_engine/news_engine/social_engine - used only
# inside nightly_scan.run_attention_topup()). A live visitor CAN reach
# the same functions (e.g. opening the Scanner page, or Deep Dive's
# attention signals), but that's rare next to how often the nightly
# sequence itself calls them, and clearing a 24h cache the day's own
# refresh has already made stale costs that next, rare visitor at most
# one extra fetch (1-2s) - the same one-time-re-fetch cost the module
# docstrings on those caches already accept. NOT included: get_ticker_
# info/get_price_history (app.py, Streamlit-only, already max_entries=
# 2000 and genuinely shared with every live visitor all day) and
# fetch_snapshot/portfolio_charts_engine's per-ticker caches (owner-
# portfolio-specific, not nightly-only). Clearing an already-empty or
# already-expired cache is a harmless no-op either way.
_NIGHTLY_ONLY_CACHE_OWNERS = (
    ("scanner_engine", (
        "fetch_sp500", "fetch_sp600", "fetch_nasdaq100", "fetch_nasdaq100_invesco",
        "fetch_russell2000", "fetch_asx200", "fetch_asx_listed_companies", "fetch_asx300",
        "fetch_dow30", "fetch_dividend_aristocrats", "fetch_sp400", "fetch_russell1000",
        "fetch_russell1000_wikipedia", "fetch_allords", "fetch_asx20", "fetch_asx50",
        "fetch_asx100", "fetch_ftse100", "fetch_ftse250", "fetch_tsx60", "fetch_tsxcomposite",
        "fetch_ftse100_ishares", "fetch_ftse250_ishares", "fetch_tsx60_ishares",
        "fetch_tsxcomposite_ishares", "fetch_nikkei225", "fetch_topix500", "fetch_dax",
        "fetch_cac40", "fetch_aex", "fetch_smi", "fetch_omxs30", "compute_sector_heat",
    )),
    ("trends_engine", ("get_google_trend_score", "get_news_trend_score")),
    ("news_engine", ("get_news_score", "get_yahoo_news_score")),
    ("social_engine", ("get_social_score",)),
)


def _clear_nightly_only_caches(log):
    """TASK 21: called at the END of the nightly job, the 23:00 Top 200
    selection job, and the 00:00-ish batch-ingest poll (see each call
    site's own comment) - clears every cache in _NIGHTLY_ONLY_CACHE_
    OWNERS above, then trims, so the memory those caches were holding
    is actually returned to the OS before the long idle stretch until
    tomorrow night, instead of sitting there all day (the "~0.4-0.45GB
    all day in fastapi" this task's own evidence measured). Each
    module's import and each individual .clear() call is independently
    try/excepted - a missing/renamed function on either end degrades to
    "that one cache wasn't cleared tonight", never an exception that
    could take down the job calling this."""
    import importlib
    for module_name, fn_names in _NIGHTLY_ONLY_CACHE_OWNERS:
        try:
            module = importlib.import_module(module_name)
        except Exception as e:
            log(f"[scheduler] nightly-only cache clear: import {module_name} failed: {e}")
            continue
        for fn_name in fn_names:
            try:
                getattr(module, fn_name).clear()
            except Exception as e:
                log(f"[scheduler] nightly-only cache clear: {module_name}.{fn_name} failed: {e}")


# ======================================================================
# TASK 21b (Director-directed, 26 Oct 2026) - DIAGNOSE ONLY, no
# behaviour change. TASK 21's own per-universe trims (above) work - the
# Railway evidence shows them succeeding - but the post-trim FLOOR still
# ratchets up universe by universe during the reprice pass specifically
# (0.41 -> 0.50 -> ... -> 0.68GB), then fastapi holds ~0.70GB all day.
# malloc_trim(0) can only return heap arenas the process has already
# FREED (no live Python reference left) back to the OS - it does
# nothing for memory still genuinely REFERENCED by some live object
# somewhere. This instrumentation exists to find THAT object: who is
# still holding a reference, and from where, after TASK 21's own del +
# gc.collect() + trim have already run.
#
# Gated entirely on MEM_DIAG=1 (default off) - _memdiag_enabled() is
# checked FIRST in every function below, before tracemalloc is ever
# imported or started, so with the switch off this section has exactly
# zero effect: no import, no tracemalloc.start(), no snapshot, no
# [memdiag] line, nothing. The owner sets MEM_DIAG=1 for one night; the
# Director reads the [memdiag] lines from that run and decides the fix
# - no fix is implemented by this task itself.
# ======================================================================
_MEMDIAG_TOP_N = 15
_memdiag_started = False
_memdiag_last_snapshot = None


def _memdiag_enabled():
    """Re-read every call (not cached at import time) - a container
    env var can change between a redeploy and this process's next
    nightly run, and re-reading costs nothing."""
    return os.environ.get("MEM_DIAG", "").strip().lower() in ("1", "true", "yes", "on")


def _memdiag_start():
    """Idempotent per process. tracemalloc.start(25) captures 25 frames
    per traceback (the stdlib default is 1) - deep enough to see past
    this module's own call sites and nightly_scan's into the real
    allocating frame inside pandas/yfinance, which is usually where the
    interesting answer is. A no-op if MEM_DIAG isn't set, or if this
    process already started tracemalloc."""
    global _memdiag_started
    if not _memdiag_enabled() or _memdiag_started:
        return
    import tracemalloc
    tracemalloc.start(25)
    _memdiag_started = True


def _memdiag_container_sizes(log, label):
    """Logs len() + a shallow sys.getsizeof() estimate for every
    module-level dict/list/set found in nightly_scan/scan_store/
    snapshot_store/scheduler_engine (found by introspection - dir() +
    isinstance - rather than a hardcoded list, so a container added to
    any of these modules later is picked up automatically, with no
    second edit needed here) - the Director's own named target modules.
    Also inspects yfinance's own process-wide state: the shared module's
    four dicts (_DFS/_ERRORS/_TRACEBACKS/_ISINS - populated by download()
    in some yfinance versions, never cleared by this codebase) and the
    YfData singleton's cache_get() lru_cache stats (bounded at maxsize=
    64, but every entry holds a full cached requests.Response this
    codebase never evicts early - currsize/maxsize shows how full it
    runs). sys.getsizeof() is intentionally SHALLOW (the size of the
    container itself, not what it holds) - exactly what the Director's
    own instruction asked for; a shallow len() + getsizeof() is enough
    to show WHICH container is growing, even though it understates a
    dict-of-DataFrames' true retained size (tracemalloc's own traceback-
    based numbers above are what actually quantifies that)."""
    import sys
    import nightly_scan
    import scan_store
    import snapshot_store

    for mod_name, mod in (
        ("nightly_scan", nightly_scan), ("scan_store", scan_store),
        ("snapshot_store", snapshot_store), ("scheduler_engine", sys.modules[__name__]),
    ):
        for attr_name in dir(mod):
            if attr_name.startswith("__"):
                continue
            try:
                val = getattr(mod, attr_name)
            except Exception:
                continue
            if isinstance(val, (dict, list, set)):
                try:
                    log(f"[memdiag] {label}: {mod_name}.{attr_name} len={len(val)} "
                        f"getsizeof~{sys.getsizeof(val)}B")
                except Exception:
                    pass

    try:
        import yfinance.shared as _yf_shared
        for attr_name in ("_DFS", "_ERRORS", "_TRACEBACKS", "_ISINS"):
            val = getattr(_yf_shared, attr_name, None)
            if val is not None:
                log(f"[memdiag] {label}: yfinance.shared.{attr_name} len={len(val)} "
                    f"getsizeof~{sys.getsizeof(val)}B")
    except Exception as e:
        log(f"[memdiag] {label}: yfinance.shared inspection failed: {e}")

    try:
        import yfinance.data as _yf_data
        _info = _yf_data.YfData.cache_get.cache_info()
        log(f"[memdiag] {label}: yfinance.data.YfData.cache_get lru_cache "
            f"hits={_info.hits} misses={_info.misses} "
            f"currsize={_info.currsize} maxsize={_info.maxsize}")
    except Exception as e:
        log(f"[memdiag] {label}: yfinance.data.YfData.cache_get inspection failed: {e}")


def _memdiag_snapshot_and_log(log, label):
    """MEM_DIAG=1 only (checked first - every other line in this
    function is unreachable with the switch off). Takes a tracemalloc
    snapshot and diffs it against the LAST snapshot THIS PROCESS took
    (module-level _memdiag_last_snapshot), so each call's own [memdiag]
    lines show what grew SINCE the previous checkpoint (the Director's
    own "before the reprice pass / after each reprice universe / after
    the nightly-only cache clear" checkpoints), not since process boot.
    Logs the top _MEMDIAG_TOP_N allocation sites by retained-size
    growth (tracemalloc.Snapshot.compare_to() already sorts descending
    by size_diff - verified directly, not assumed), each as one
    "[memdiag] <label>: <file>:<line> size=X (+Y) count=N (+M)" line.
    The very first call in a process has no prior snapshot to diff
    against, so it logs the top N by absolute size instead, labelled
    "(baseline)". Also logs tracemalloc's own current/peak traced-
    memory totals (lets the Director tell apart "real growing Python
    objects" - what tracemalloc sees - from pure C-allocator/glibc
    arena fragmentation that malloc_trim can't reclaim and tracemalloc
    can't see either, since that's memory Python itself already
    considers freed)."""
    global _memdiag_last_snapshot
    if not _memdiag_enabled():
        return
    _memdiag_start()
    import tracemalloc
    current, peak = tracemalloc.get_traced_memory()
    log(f"[memdiag] {label}: tracemalloc current={current / 1e6:.1f}MB peak={peak / 1e6:.1f}MB")
    snapshot = tracemalloc.take_snapshot()
    if _memdiag_last_snapshot is not None:
        diffs = snapshot.compare_to(_memdiag_last_snapshot, "lineno")
        for stat in diffs[:_MEMDIAG_TOP_N]:
            log(f"[memdiag] {label}: {stat.traceback} size={stat.size} "
                f"(+{stat.size_diff}) count={stat.count} (+{stat.count_diff})")
    else:
        for stat in snapshot.statistics("lineno")[:_MEMDIAG_TOP_N]:
            log(f"[memdiag] {label} (baseline, no prior snapshot to diff): "
                f"{stat.traceback} size={stat.size} count={stat.count}")
    _memdiag_last_snapshot = snapshot
    _memdiag_container_sizes(log, label)


def _process_role():
    """Returns "streamlit" (this process is app.py's own Streamlit
    subprocess) or "fastapi" (server.py's process) - purely a cosmetic
    label for the boot/heartbeat log lines below (nothing in this
    module gates actual behaviour on this function's return value any
    more - see set_streamlit_pid()/_PROCESS_MEM_LOG_INTERVAL_SECONDS's
    own TASK 12 comments above for why the memory logging moved away
    from needing this to be reliable).

    TASK 12 (18 Oct 2026, Director-directed): checks the SDD_PROCESS_
    ROLE env var FIRST - server.py's own _start_streamlit() now sets it
    explicitly to "streamlit" in the child's environment at spawn time,
    since the previous sys.argv[0] heuristic below turned out to be
    wrong in production: Streamlit's script-runner rewrites sys.argv[0]
    to the APP SCRIPT's own path (".../app.py") once it actually starts
    running app.py's code - not to streamlit's own `__main__.py`, which
    is only true of the top-level CLI process before it hands off to
    the script-runner. Every "[scheduler] loop started"/"alive" line
    from the Streamlit subprocess was therefore mislabeled role=fastapi
    (confirmed directly from production logs - see this task's own
    report). The old sys.argv[0] check is kept ONLY as a fallback for
    when the env var isn't set (e.g. a local/dev run of app.py directly,
    outside server.py's own subprocess launch).

    URGENT COMMIT 1 fix (25 Sep 2026, owner-reported) history, still
    relevant to the fallback branch below: the check used to be
    `"streamlit" in sys.modules`, on the assumption only app.py ever
    imports streamlit - wrong, since server.py imports api_v1/
    mcp_server/nightly_scan at module level, and all three import
    scanner_engine, which itself does `import streamlit as st` - so
    "streamlit" was ALWAYS in sys.modules for server.py's own process
    too. Replaced with the sys.argv[0] check, which is itself now only
    the fallback (see above)."""
    _env_role = os.environ.get("SDD_PROCESS_ROLE")
    if _env_role in ("streamlit", "fastapi"):
        return _env_role
    return "streamlit" if "streamlit" in sys.argv[0] else "fastapi"


def _top100_pending_batch_id():
    """Single source of truth for "is a Top 100 AI-scoring batch
    currently pending" - the pending batch's id, or None if nothing is
    pending. top100_store.get_batch_state()/save_batch_state()/
    clear_batch_state() were already each a single function reading/
    writing one DB_PATH/table (verified directly - no divergent code
    path exists anywhere in this codebase; the currently-pending-batch
    incident this task's own evidence cited turned out to have a
    different real cause - see _run_top100_poll's own docstring). This
    helper exists so the hourly-poll dispatch gate (below, in _loop())
    and the heartbeat's own "next due" line are structurally guaranteed
    to keep asking the exact same question the exact same way going
    forward, rather than two call sites that merely happen to agree
    today - URGENT COMMIT 1's own explicit ask."""
    if top100_store is None:
        return None
    state = top100_store.get_batch_state()
    return state["batch_id"] if state else None


def _top100_poll_status_for_heartbeat():
    """Cheap, best-effort summary of the hourly Top 100 poll's own
    dispatch condition (see _loop()'s own comment on that block, and
    _TOP100_POLL_MIN_INTERVAL_SECONDS/_top100_boot_poll_attempted's
    docstrings) for the heartbeat log line - deliberately never lets an
    exception escape (a heartbeat must never itself become a new way
    for the loop to die), since it runs every single tick, not just
    the hourly ones the real dispatch block already guards this way.

    URGENT COMMIT 1 (25 Sep 2026, owner-reported): now names the actual
    pending batch id when one exists, instead of just "due now"/"in
    Ns" - so a Railway log search for that literal batch id (the way
    this task's own investigation started) finds this heartbeat line
    directly, without having to cross-reference a separate ingest/
    submit log line first."""
    try:
        if top100_store is None:
            return "n/a (top100_store unavailable)"
        batch_id = _top100_pending_batch_id()
        if batch_id is None:
            return "n/a (nothing pending)"
        if not _top100_boot_poll_attempted:
            return f"due now (boot attempt not yet made) - batch {batch_id}"
        last_attempt = _load_state().get("last_top100_poll_attempt_at")
        if last_attempt is None:
            return f"due now - batch {batch_id}"
        remaining = _TOP100_POLL_MIN_INTERVAL_SECONDS - (time.time() - last_attempt)
        when = "due now" if remaining <= 0 else f"in {int(remaining)}s"
        return f"{when} - batch {batch_id}"
    except Exception as e:
        return f"unknown ({e})"


def _as_routine_logger(log):
    """Director's 2-task queue, TASK 1 (13 Oct 2026) - generalises the
    overnight queue's own TASK 5 fix (originally scoped to one lock-
    skip line) to the WHOLE scheduler tick: server.py's own FastAPI
    startup passes scheduler_engine.start_with_retry(log=log.error) -
    deliberately, so a genuine start() failure is never missed (see
    that function's own docstring) - but since `log` then runs straight
    through to _loop() for its ENTIRE tick, every ROUTINE line logged
    through it (not just this one call site) inherited error severity
    it was never about: "[scheduler] alive", "[top100] ... selected",
    "[nightly_scan] ... saved", every "starting X"/"X skipped" line,
    etc. - anything Railway shows red that was never actually a
    failure.

    Returns a NEW callable: when `log` is a bound logging.Logger
    method (log.__self__ exposes the Logger it belongs to), returns
    that SAME logger's own .info method directly - genuine INFO
    severity on the exact logger/handlers server.py already
    configured, never a new, disconnected logging setup. Returns `log`
    itself, UNCHANGED, for any other callable (e.g. app.py's own
    log=print, or a test's list.append - neither was ever the severity
    problem to begin with, so neither is touched).

    _loop() (see its own call site, right after its def line) is the
    ONE place this is applied, to the WHOLE tick at once - see that
    function's own comment for exactly which handful of call sites
    inside it are deliberately EXCLUDED (kept at real error severity,
    via a separate `_log_error` reference captured before this
    reassignment) because they report a genuine subsystem failure,
    not routine progress."""
    logger = getattr(log, "__self__", None)
    if logger is not None and hasattr(logger, "info"):
        return logger.info
    return log


def _log_at_info(log, message):
    """Thin wrapper over _as_routine_logger() above - kept for the
    direct callers of _run_queued_rescan_tick() (its own existing
    tests, and any future caller) that invoke it WITHOUT going through
    _loop()'s own top-level wrapping first, so `log` there is still the
    raw, possibly error-bound callable _as_routine_logger() needs to
    see. A call reached via _loop() (whose own `log` is already
    routine-routed by then) simply re-wraps an already-safe callable,
    which is a harmless no-op - never a second, different redirect."""
    _as_routine_logger(log)(message)


def _run_queued_rescan_tick(cfg, log, rl_cooldown_active, rl_cooldown_until,
                             abandoned_status, abandoned_info, log_error=None):
    """`log_error` (Director's 2-task queue, TASK 1, 13 Oct 2026):
    optional, defaults to `log` - forwarded into this function's own
    _record_job() call below for its hard-TIMED-OUT line; this
    function has no genuine-failure line of its own besides that one.

    Audit fixes Commit 3 (30 Sep 2026, owner-directed): one tick's
    worth of "is there a queued Rescan-now request, and if so should
    THIS tick start it" - called from _loop() every tick, same as the
    due-scan/catch-up blocks it sits alongside.

    Problem (a6323ee + 24de00e): app.py's own owner-only Rescan-now
    control used to run nightly_scan.run_universe_scan() synchronously
    in the Streamlit request thread, holding the "nightly" job lock
    without ever refreshing its own heartbeat while the scan ran - the
    exact concurrent-scan door URGENT Commit 3 (25 Sep 2026) already
    closed for the scheduler's own two independent processes (server.py
    vs this Streamlit subprocess's own separate _loop() threads - see
    start()'s docstring), reopened from a third angle: a multi-minute
    scan in a Streamlit request thread refreshing nothing looks
    identical to an abandoned holder to either process's own stale-
    heartbeat reclaim logic, letting the SCHEDULER start a second,
    concurrent scan of the same universe(s).

    Fix: app.py's control now only calls _queue_rescan_request() (see
    its own docstring), which just writes a request to scheduler_
    state.json. THIS function picks it up, on the next tick, through
    the SAME "nightly" job lock and _record_job() heartbeat/hard-
    timeout/abandoned-worker handling the catch-up block gets -
    "exactly like a catch-up" per this commit's own instruction, which
    means a queued rescan also gets most of the _run_nightly() pipeline
    (sector/attention top-up, derived-universe rebuilds - see that
    function's own docstring), not just the selected universe(s) in
    isolation. A deliberate scope change from the old synchronous
    handler's narrower behaviour - the admin control's own caption says
    so.

    Incident fix (10 Oct 2026, Andrew-reported): the ONE stage of that
    pipeline explicitly NOT included any more is the reprice pass -
    `is_queued_rescan=True` is passed into _run_nightly()'s own cfg
    specifically to skip it (see that block's own comment for why a
    single-universe rescan was repricing every OTHER real universe as
    a side effect, a yfinance batch download nobody asked for).

    `rl_cooldown_active`/`rl_cooldown_until` and `abandoned_status`/
    `abandoned_info` are passed in already computed for this tick (see
    _rate_limit_cooldown_status()/_abandoned_worker_status()'s own
    docstrings) rather than re-derived here, same as every other block
    in _loop() sharing them - one evaluation per tick, not one per
    block. Extracted into its own top-level function (rather than left
    inline in _loop(), which never returns) specifically so it's
    directly callable/testable on its own, same reasoning as
    _run_top100_poll and every other _run_* helper in this module."""
    global _queued_rescan_lock_skip_logged
    log_error = log_error or log
    rescan_request = _load_state().get("rescan_request")
    if not rescan_request:
        _queued_rescan_lock_skip_logged = False
        return
    if abandoned_status == "alive":
        log(f"[scheduler] queued rescan skipping - abandoned scan worker "
            f"still running (pid {abandoned_info['pid']}, "
            f"started {abandoned_info['started']})")
        return
    if rl_cooldown_active:
        log(f"[scheduler] queued rescan skipped - rate-limit cool-down "
            f"active until {rl_cooldown_until}")
        return
    if not _acquire_job_lock("nightly", log):
        if not _queued_rescan_lock_skip_logged:
            _log_at_info(log, "[scheduler] queued rescan skipped - another process already holds the lock")
            _queued_rescan_lock_skip_logged = True
        return
    _queued_rescan_lock_skip_logged = False
    cancel_event = threading.Event()
    timed_out = False
    try:
        universes = rescan_request["universes"]
        state = _load_state()
        state["rescan_request"] = {
            **rescan_request,
            "status": "running",
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
        _save_state(state)
        log(f"[scheduler] starting queued rescan ({', '.join(universes)}) requested "
            f"by {rescan_request.get('requested_by') or 'owner'} at "
            f"{rescan_request.get('requested_at')}")
        # Incident fix (10 Oct 2026, Andrew-reported): is_queued_rescan=True
        # tells _run_nightly()'s own reprice-pass block this run is scoped
        # to `universes` only, not the real scheduled nightly pass - see
        # that block's own comment for why a queued rescan must never
        # reprice every OTHER universe as a side effect.
        _record_job(
            "nightly", log,
            lambda lg: _run_nightly(
                {**cfg, "universes": universes, "is_queued_rescan": True},
                lg, cancel_event=cancel_event,
            ),
            cancel_event=cancel_event,
            log_error=log_error,
        )
    except TimeoutError:
        # Same reasoning as the due-scan/catch-up blocks: the lock stays
        # held, and state["rescan_request"] deliberately stays in
        # "running" status (the abandoned_status check above is what
        # keeps this from being picked up again) rather than being
        # cleared below.
        timed_out = True
        raise
    finally:
        if not timed_out:
            _release_job_lock("nightly")
            done_state = _load_state()
            done_state["rescan_last_run"] = {
                **rescan_request,
                "finished_at": datetime.now(timezone.utc).isoformat(),
            }
            done_state.pop("rescan_request", None)
            _save_state(done_state)


def _run_top100_job_if_due(state, now, cfg, log, log_error=None):
    """Extracted from _loop()'s own inline block purely so it's
    directly testable (audit fix B2 / Fable findings T5+T6, 10 Oct
    2026) - no behaviour change from the extraction itself.

    `log_error` (Director's 2-task queue, TASK 1, 13 Oct 2026):
    optional, defaults to `log` for a caller that doesn't pass it -
    used only for this function's own outer "Top 100 job failed" line
    below, a genuine whole-job failure, deliberately kept separate
    from whatever routine-vs-error redirect `log` itself may already
    carry (see _as_routine_logger()'s own docstring). Forwarded into
    this function's own _record_job() call too, for its hard-TIMED-OUT
    line.

    T5: last_top100_date/top100_pending_for used to persist BEFORE
    the job ran - a crashed or hard-timed-out Top 100 job was marked
    "done" for that scan night and never retried, exactly the same
    failure mode the backup/volume_check jobs already learned from
    (18 Sep 2026) and the nightly scan itself learned from (17 Sep
    2026 restart-resilience fix - see those jobs' own comments in
    _loop()). Persists ONLY once _run_top100() returns without
    raising, with its own _DAILY_JOB_RETRY_CAP-attempts cap
    (top100_attempts).

    T6: that attempts cap, and the scan_day passed into _run_top100()
    (-> top100_engine.run_nightly() -> select_top100_pool(), see that
    function's own docstring), are both keyed by the SCAN NIGHT this
    job is for (_t100_scan_day = state["top100_pending_for"]) - never
    by wall-clock `today` - so a job attempted or still running across
    a midnight boundary still counts against, and credits pool_
    presence for, the night it's actually working for."""
    log_error = log_error or log
    if not _top100_trigger_due(state, now, cfg["top100_hour"]):
        return
    _t100_scan_day = state["top100_pending_for"]
    _t100_finished_at = state.get("top100_pending_finished_at", "?")
    _t100_via_timeout = state.get("top100_pending_reason") == "timeout"
    _t100_attempts = state.get("top100_attempts", {})
    _n_t100_today = _t100_attempts.get(_t100_scan_day, 0)
    if _n_t100_today >= _DAILY_JOB_RETRY_CAP:
        log(f"[scheduler] Top 100 for {_t100_scan_day} skipped - already "
            f"attempted {_DAILY_JOB_RETRY_CAP}/{_DAILY_JOB_RETRY_CAP} times")
        return
    if not _acquire_job_lock("top100", log):
        log("[scheduler] Top 100 job skipped - another process already holds the lock")
        return
    try:
        state = _load_state()
        state["top100_attempts"] = {_t100_scan_day: _n_t100_today + 1}
        _save_state(state)
        # TASK 110 (Director-directed, urgent, 24 Dec 2026): this job
        # already has the correct attempts-cap/safe-marking-order shape -
        # only the started/cleared banner tracking is new here.
        _mark_job_started("top100", _t100_scan_day, datetime.now(timezone.utc))
        log(f"[scheduler] Top 100 due for {_t100_scan_day} (nightly finished "
            f"{_t100_finished_at} UTC, hour gate {cfg['top100_hour']}) "
            f"[attempt {_n_t100_today + 1}/{_DAILY_JOB_RETRY_CAP}]")
        if _t100_via_timeout:
            log("[scheduler] Top 100 running after a timed-out nightly")
        log("[scheduler] starting Top 100 selection + AI-scoring batch")
        _record_job("top100", log, lambda lg: _run_top100(lg, scan_day=_t100_scan_day),
                    log_error=log_error)
        state = _load_state()
        state["last_top100_date"] = _t100_scan_day
        state["top100_pending_for"] = None
        state["top100_pending_reason"] = None
        # TASK 90 (Director-directed, owner-approved 3 Dec 2026): marks
        # the Rising Stars job as owed for this same scan night, the
        # moment the Top 200 selection it depends on succeeds - see
        # _rising_stars_trigger_due()'s own docstring for the 00:30 UTC
        # gate this feeds. Set unconditionally (never skipped even if
        # a Rising Stars run is already pending for an OLDER night -
        # that older _t100_scan_day's own job, if it never fired for
        # some reason, is simply superseded here, same "always track
        # only the latest" convention top100_pending_for itself uses).
        state["rising_stars_pending_for"] = _t100_scan_day
        # TASK 138 PART A (Director-directed, owner-approved, 31 Dec
        # 2026): marks the Card extras nightly refresh as owed for
        # this same scan night, the moment the Top 200 selection it
        # reads (current_top200_roster()) succeeds - same "set
        # unconditionally, always track only the latest" convention
        # rising_stars_pending_for just above already uses.
        state["card_extras_pending_for"] = _t100_scan_day
        _save_state(state)
        _clear_job_started("top100")
    except Exception as e:
        log_error(f"[scheduler] Top 100 job failed: {e}")
    finally:
        _release_job_lock("top100")


def _maybe_log_daily_peak_summary(log, now=None):
    """TASK 21 (Director-directed, 25 Oct 2026, memory, item 5):
    extracted from _loop()'s own inline block purely so it's directly
    testable (same "extract so it's testable" pattern this module
    already uses for _run_top100_job_if_due() above), no behaviour
    change from the extraction itself.

    Logs one "[mem] daily peak fastapi=X streamlit=Y" line per UTC day,
    once the clock reaches 00:05 (a 5-minute window, not an exact
    instant, since _loop() only ticks once a minute - any minute inside
    that window still logs exactly once, guarded by _last_daily_peak_
    summary_date). 00:05 rather than 00:00 sharp so the nightly job's
    own post-midnight tail (it commonly runs past 00:00 UTC - see
    _run_nightly()'s own run_night comment) has already contributed its
    last few samples before this reads the peak. Deliberately only
    fires when _streamlit_subprocess_pid is set (the FastAPI process is
    the only one that ever knows BOTH numbers); resets both trackers
    right after logging, so tomorrow's own sampling starts clean rather
    than carrying today's peak forward.

    `now` (test seam): defaults to the real current UTC time; a test
    passes a fixed datetime instead of needing to control the wall
    clock."""
    global _daily_peak_self_gb, _daily_peak_child_gb, _last_daily_peak_summary_date
    if _streamlit_subprocess_pid is None:
        return
    now = now if now is not None else datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    if not (now.hour == 0 and now.minute >= 5 and _last_daily_peak_summary_date != today):
        return
    _last_daily_peak_summary_date = today
    _fastapi_peak = _daily_peak_self_gb
    _streamlit_peak = _daily_peak_child_gb.get(_streamlit_subprocess_pid)
    _fastapi_str = f"{_fastapi_peak:.2f}GB" if _fastapi_peak is not None else "unavailable"
    _streamlit_str = f"{_streamlit_peak:.2f}GB" if _streamlit_peak is not None else "unavailable"
    log(f"[mem] daily peak fastapi={_fastapi_str} streamlit={_streamlit_str}")
    _daily_peak_self_gb = None
    _daily_peak_child_gb = {}


def _loop(log):
    global _last_heartbeat, _top100_boot_poll_attempted, _last_heartbeat_log_at
    global _last_process_mem_log_at
    # Director's 2-task queue, TASK 1 (13 Oct 2026): server.py's own
    # FastAPI startup passes start_with_retry(log=log.error) straight
    # through to this function, so every ROUTINE line below (and
    # everything this tick calls into, all the way down through
    # _run_nightly()/_run_top100()/submit_nightly_batch()/run_universe_
    # scan() in nightly_scan.py/top100_engine.py - NOT edited by this
    # task at all) used to inherit error severity it was never about.
    # `_log_error` keeps the ORIGINAL, possibly error-bound callable
    # for the handful of genuine, whole-job/whole-subsystem failure
    # lines below that are deliberately EXCLUDED from the redirect
    # (search this function for every `_log_error(` call, and see
    # _run_top100_job_if_due()/_run_queued_rescan_tick()/_record_job()'s
    # own `log_error` parameters for the three places that same split
    # continues past this function's own boundary) - this function's
    # own local `log` is then reassigned to the routine-safe version
    # for literally everything else, including every line any
    # downstream module logs through it.
    _log_error = log
    log = _as_routine_logger(log)
    # CRITICAL (25 Sep 2026, owner-reported): unconditional, first line
    # of the function, before any work at all - a container boot with
    # NO line like this in its logs means this thread never even
    # reached here (start() itself raised, or was never called - see
    # start_with_retry()'s own docstring for the call-site half of this
    # fix), as distinct from a thread that reached here and is simply
    # idle because nothing happens to be due yet.
    log(f"[scheduler] loop started (pid={os.getpid()}, role={_process_role()})")
    while True:
        _last_heartbeat = time.time()
        if (_last_heartbeat_log_at is None
                or (_last_heartbeat - _last_heartbeat_log_at) >= _HEARTBEAT_LOG_INTERVAL_SECONDS):
            _last_heartbeat_log_at = _last_heartbeat
            log(f"[scheduler] alive, next due: top100 poll "
                f"{_top100_poll_status_for_heartbeat()}")
        # Director TASK 12 (18 Oct 2026, memory diagnosis - replaces
        # TASK 11 PART A's role-gated attempt): logging only, no effect
        # on behaviour/caching/performance - see _PROCESS_MEM_LOG_
        # INTERVAL_SECONDS/set_streamlit_pid()'s own comments above.
        # Gated on "do we have the Streamlit child's pid", not on
        # _process_role() - only the FastAPI process (server.py's
        # lifespan()) ever calls set_streamlit_pid(), so this naturally
        # never fires anywhere else, and it fires from container boot
        # (not "first visitor") since that same process's own copy of
        # this loop is started there too.
        if (_streamlit_subprocess_pid is not None
                and (_last_process_mem_log_at is None
                     or (_last_heartbeat - _last_process_mem_log_at)
                     >= _PROCESS_MEM_LOG_INTERVAL_SECONDS)):
            _last_process_mem_log_at = _last_heartbeat
            _log_mem(log, f"streamlit (pid {_streamlit_subprocess_pid})", pid=_streamlit_subprocess_pid)
            _log_mem(log, "fastapi")
        # TASK 21 (Director-directed, 25 Oct 2026, memory, item 5): see
        # _maybe_log_daily_peak_summary()'s own docstring below - extracted
        # from this inline block purely so it's directly testable, same
        # "extract so it's testable" pattern this module already uses
        # for _run_top100_job_if_due().
        _maybe_log_daily_peak_summary(log)
        # TASK 134 (Director-directed, owner-approved, 31 Dec 2026) -
        # checked once per tick, unconditionally (a handful of cheap
        # store reads) - own try/except so a failure here NEVER blocks
        # the real scan/job work in the try block right below (this
        # function's own body is already defensive throughout, but a
        # 2nd layer here costs nothing and matches the Director's own
        # "never let alert-writing break a job" instruction literally).
        try:
            check_and_alert_job_health(log=log)
        except Exception as e:
            log(f"[scheduler] check_and_alert_job_health failed: {e}")
        try:
            cfg = _cfg()
            if cfg["enabled"]:
                now = datetime.now(timezone.utc)
                today = now.strftime("%Y-%m-%d")
                state = _load_state()
                # URGENT Commit 1 (27 Sep 2026, owner-reported): computed
                # once per tick, shared by both gates below (due-scan and
                # catch-up) - see _rate_limit_cooldown_status()'s own
                # docstring.
                _rl_cooldown_active, _rl_cooldown_until = _rate_limit_cooldown_status(state, now)

                # Audit fixes Commit 3 (30 Sep 2026, owner-directed):
                # computed once per tick, shared by the due-scan, catch-up
                # AND queued-rescan blocks below (same "nightly" lock, same
                # abandoned-worker concern) - see _abandoned_worker_status()'s
                # own docstring. "alive" blocks all three from even
                # attempting to acquire the lock this tick; "expired" or
                # None lets them proceed exactly as before this existed.
                _abandoned_status, _abandoned_info = _abandoned_worker_status("nightly")
                if _abandoned_status == "alive":
                    log(f"[scheduler] skipping - abandoned scan worker still running "
                        f"(pid {_abandoned_info['pid']}, started {_abandoned_info['started']})")
                elif _abandoned_status == "expired":
                    log(f"[scheduler] abandoned scan worker (pid {_abandoned_info['pid']}, "
                        f"started {_abandoned_info['started']}) exceeded the "
                        f"{ABANDONED_WORKER_MAX_HOURS}h wait - proceeding as if it's gone")

                if now.hour >= cfg["scan_hour"] and _abandoned_status != "alive":
                    due = _universes_needing_scan(cfg)
                    if due and _rl_cooldown_active:
                        log(f"[scheduler] nightly scan skipped - rate-limit cool-down "
                            f"active until {_rl_cooldown_until}")
                        due = []
                    attempts = state.get("scan_attempts", {})
                    n_today = attempts.get(today, 0)
                    if due and n_today < 3:  # retry cap: a persistently
                        # failing universe never turns into a hammering loop
                        #
                        # 17 Sep 2026 restart-resilience fix: the attempt
                        # counter used to persist to disk BEFORE the lock-
                        # acquisition check below. A hard-killed container
                        # (a Railway deploy cutover mid-scan) orphans the
                        # "nightly" job lock for up to _JOB_LOCK_STALE_
                        # SECONDS (3h - see that constant's own docstring),
                        # and every tick that found the lock still held was
                        # ALSO burning a real attempt on nothing but a
                        # "skipped - another process already holds the
                        # lock" no-op - silently exhausting the whole day's
                        # 3-attempt budget within minutes of the restart,
                        # with zero actual scan attempts having run (the
                        # 16-17 Sep 2026 incident: two lock-contention
                        # skips a minute apart burned attempts 1 and 2, and
                        # nothing touched the "nightly" job again for the
                        # rest of that night). Persisting only AFTER a
                        # successful lock acquisition means a lock-
                        # contention tick no longer counts against the
                        # budget at all - only a tick that actually starts
                        # a scan does. The log line text/order for a
                        # successful start is unchanged, so a normal
                        # night's logs stay byte-identical to before this
                        # fix; this budget is now also SHARED with the new
                        # catch-up block below (same state key), so the
                        # two together still cap this process at 3 real
                        # nightly-scan attempts per UTC day.
                        #
                        # Audit fix 2.8: cross-process lock, on top of the
                        # in-process state-file guard above - see
                        # _acquire_job_lock's docstring.
                        if _acquire_job_lock("nightly", log):
                            _due_cancel_event = threading.Event()
                            _due_timed_out = False
                            try:
                                state["scan_attempts"] = {today: n_today + 1}
                                state["last_scan_date"] = today
                                _save_state(state)
                                # TASK 110 (Director-directed, urgent, 24
                                # Dec 2026): records this attempt as
                                # "started" BEFORE _run_nightly() runs -
                                # _nightly_tail_due() reads this back on a
                                # later tick if the process dies before
                                # _clear_job_started() below ever runs,
                                # e.g. mid-reprice-pass after every due
                                # universe already saved (the 24 Dec
                                # incident this task fixes - the EXISTING
                                # catch-up block below has nothing missing
                                # to resume in that case, so nothing else
                                # would ever notice).
                                _mark_job_started("nightly", today, datetime.now(timezone.utc), universes=due)
                                log(f"[scheduler] starting nightly scans ({', '.join(due)}) "
                                    f"[attempt {n_today + 1}/3 today]")
                                _record_job(
                                    "nightly", log,
                                    lambda lg: _run_nightly(
                                        {**cfg, "universes": due}, lg, cancel_event=_due_cancel_event),
                                    cancel_event=_due_cancel_event,
                                    log_error=_log_error,
                                )
                                # Top 100 trigger window fix (owner-
                                # approved, 30 Sep 2026): `today` here IS
                                # the run_night _run_nightly() itself
                                # defaulted to (both computed within the
                                # same tick, a moment apart) - see
                                # _mark_top100_pending()'s own docstring.
                                _mark_top100_pending(today, datetime.now(timezone.utc), "completed")
                                _clear_job_started("nightly")
                            except TimeoutError:
                                # Audit fixes Commit 3: the lock is
                                # deliberately NOT released below on a
                                # timeout - _record_job has already
                                # registered the abandoned worker (see
                                # _mark_worker_abandoned), and releasing
                                # here would let THIS SAME process's very
                                # next tick re-acquire it and start a
                                # second concurrent scan.
                                _due_timed_out = True
                                # Top 100 trigger window fix, point 2's
                                # safety net: a timed-out nightly still
                                # marks its scan day pending, so Top 100
                                # runs on whatever was saved rather than
                                # silently never running for this night.
                                _mark_top100_pending(today, datetime.now(timezone.utc), "timeout")
                                raise
                            finally:
                                if not _due_timed_out:
                                    _release_job_lock("nightly")
                        else:
                            log("[scheduler] nightly scan skipped - another process "
                                "already holds the lock")

                # 17 Sep 2026 restart-resilience fix: catch-up scan for a
                # universe that was SCHEDULED for tonight (see
                # _universes_missing_today's own docstring for exactly
                # what "scheduled" means) but never got a full scan saved
                # - a restart mid-scan, or a tick that lost its attempt to
                # lock contention before the fix above. Runs every tick,
                # same as the due-scan block above (so it fires on
                # scheduler startup too, not just "the regular tick" -
                # startup IS a tick, the first one). Shares the SAME
                # "nightly" job lock and the SAME persisted scan_attempts
                # budget as the due-scan block immediately above (not a
                # separate counter) - together they cap this process at 3
                # real nightly-scan attempts per UTC day for a universe
                # that still has SOMETHING servable, catch-up or not
                # (URGENT COMMIT 2, 25 Sep 2026, owner-reported: a
                # universe with NOTHING servable right now is exempt
                # from this cap entirely - see that block's own comment
                # below), surviving any number of restarts in between
                # since scan_attempts lives in scheduler_state.json on the
                # Railway Volume. Only fires within CATCHUP_WINDOW_HOURS of
                # the scan-hour instant it's catching up for (see
                # _catchup_reference_night's own docstring for the UTC-
                # midnight-safe window check) - an unrelated restart long
                # after that window has closed does nothing here. A
                # normal, uninterrupted night has nothing missing
                # (_universes_missing_today returns []) on every tick this
                # runs, so this block logs nothing and does nothing on
                # such a night - byte-identical to before this feature
                # existed. Reuses _run_nightly (via _record_job, exactly
                # like the due-scan block) for the catch-up itself, so the
                # normal post-scan steps - derived universes, the reprice
                # pass, sector top-up, alerts - all run for what was
                # caught up exactly as they do for a normal scan; this is
                # not a parallel copy of that orchestration.
                ref_night = _catchup_reference_night(cfg, now) if _abandoned_status != "alive" else None
                if ref_night is not None:
                    missing = _universes_missing_today(cfg, ref_night)
                    # TASK 25 (Director-directed, 31 Oct 2026, part B -
                    # proven by TASK 23's own investigation): re-read
                    # fresh, right here, rather than reusing the
                    # _rl_cooldown_active/_rl_cooldown_until snapshot
                    # taken once at the TOP of this tick, before the
                    # due-scan block above ever ran. The due-scan's own
                    # _run_nightly() call can run for minutes and, if it
                    # trips the rate-limit circuit breaker partway
                    # through, record a BRAND NEW cool-down via
                    # _record_rate_limit_cooldown() - which this catch-up
                    # block, reading the stale tick-start snapshot, would
                    # never see, immediately re-hitting the same rate
                    # limit in the SAME tick. Real incident this fixes
                    # (28 Oct, Railway logs): fastapi's due-scan recorded
                    # a cool-down until 21:53:48, then started catch-up
                    # attempt 3/3 at 21:09:46 anyway - ~1 min later, same
                    # tick. The due-scan's OWN cool-down check above is
                    # untouched - evaluated before the due-scan ever
                    # runs, so staleness was never a problem there.
                    _catchup_rl_cooldown_active, _catchup_rl_cooldown_until = (
                        _rate_limit_cooldown_status(_load_state(), datetime.now(timezone.utc)))
                    if missing and _catchup_rl_cooldown_active:
                        log(f"[scheduler] catch-up scan skipped - rate-limit cool-down "
                            f"active until {_catchup_rl_cooldown_until}")
                        missing = []
                    if missing:
                        # URGENT COMMIT 2 (25 Sep 2026, owner-reported):
                        # a universe with NOTHING servable right now -
                        # scan_store.load_scan(u) is None, the exact
                        # same "would the Scanner page actually serve
                        # something right now" test the universe-
                        # integrity guard's own callers already use
                        # (nightly_scan.run_universe_scan(),
                        # _build_derived_universes() above - see the
                        # URGENT fix that added that check for the
                        # full reasoning) - is exempt from the shared
                        # 3/day scan_attempts cap below. Incident this
                        # closes: a deploy killed the ASX 200 scan at
                        # 175/200 rows, then three FURTHER deploys each
                        # killed a catch-up attempt before it could
                        # finish, exhausting the cap by 3 burned
                        # attempts with zero completed scans - ASX 200,
                        # ASX 300, All Ordinaries and Dow Jones 30 then
                        # served nothing and vanished from the Scanner's
                        # universe options until tomorrow's scheduled
                        # scan, with the cap itself now blocking the
                        # very recovery it should never have needed to
                        # allow. A universe that still has a servable
                        # (even if stale) scan is NOT this emergency -
                        # the cap stays exactly as it was for those,
                        # so a persistently failing universe still can't
                        # hammer the lock indefinitely.
                        import scan_store
                        state = _load_state()
                        nothing_servable_raw = [u for u in missing if scan_store.load_scan(u, allow_private=True) is None]
                        # Audit fixes Commit 2 (30 Sep 2026, owner-directed):
                        # the nothing-servable cohort above is exactly the
                        # uncapped-catch-up path Problem A's per-universe
                        # backoff exists for (see _catchup_backoff_eligible()'s
                        # own docstring) - a universe still inside its own
                        # backoff window from a recent FAST failure is
                        # excluded here rather than re-attempted (and
                        # re-running this whole _run_nightly) on literally
                        # the next tick.
                        nothing_servable = [
                            u for u in nothing_servable_raw
                            if _catchup_backoff_eligible(u, state, now, log=log)
                        ]
                        capped_missing = [u for u in missing if u not in nothing_servable_raw]

                        attempts = state.get("scan_attempts", {})
                        n_today = attempts.get(today, 0)
                        cap_available = n_today < 3

                        # Only bundle the capped (servable-but-stale)
                        # universes into THIS run when the cap still
                        # allows it - a nothing-servable-only run must
                        # never consume the capped cohort's own budget
                        # (see the scan_attempts write below), and must
                        # never be blocked by it either.
                        eligible = nothing_servable + (capped_missing if cap_available else [])
                        counts_against_cap = cap_available and bool(capped_missing)

                        if eligible:
                            if _acquire_job_lock("nightly", log):
                                _catchup_cancel_event = threading.Event()
                                _catchup_timed_out = False
                                try:
                                    if counts_against_cap:
                                        state["scan_attempts"] = {today: n_today + 1}
                                    state["last_scan_date"] = today
                                    _save_state(state)
                                    # TASK 110 (Director-directed, urgent,
                                    # 24 Dec 2026): the ORIGINAL due-scan
                                    # for ref_night (whenever it ran) already
                                    # recorded the FULL due-universe list for
                                    # that night via its own _mark_job_
                                    # started() call - preserve that list
                                    # rather than shrinking it to just
                                    # `eligible` (this catch-up's own subset),
                                    # since _nightly_tail_due()'s own resume
                                    # call needs the FULL list to compute the
                                    # reprice pass's exclusion set correctly.
                                    # Only falls back to `eligible` alone if
                                    # no such record exists at all (e.g. a
                                    # catch-up for a night whose own due-scan
                                    # attempt predates this feature).
                                    _existing_started = (_load_state().get("job_started_at") or {}).get("nightly")
                                    if not (_existing_started and _existing_started.get("key") == ref_night
                                            and _existing_started.get("universes")):
                                        _mark_job_started("nightly", ref_night, datetime.now(timezone.utc),
                                                           universes=eligible)
                                    attempt_note = (
                                        f"[attempt {n_today + 1}/3 today]" if counts_against_cap
                                        else "[nothing servable - uncapped]"
                                    )
                                    log(f"[scheduler] catch-up scan for {ref_night} "
                                        f"({', '.join(eligible)}) {attempt_note}")
                                    # Commit H: explicitly credited to
                                    # ref_night (the night being caught
                                    # up), not to "now" - this run is
                                    # starting well after that night's own
                                    # scan hour, possibly past midnight
                                    # itself, so _run_nightly's own default
                                    # (today's date at the moment IT
                                    # starts) would be wrong here.
                                    _record_job(
                                        "nightly", log,
                                        lambda lg: _run_nightly(
                                            {**cfg, "universes": eligible}, lg, run_night=ref_night,
                                            cancel_event=_catchup_cancel_event),
                                        cancel_event=_catchup_cancel_event,
                                        log_error=_log_error,
                                    )
                                    # Top 100 trigger window fix (owner-
                                    # approved, 30 Sep 2026): credited to
                                    # ref_night, same as the scan itself -
                                    # see _mark_top100_pending()'s own
                                    # docstring.
                                    _mark_top100_pending(ref_night, datetime.now(timezone.utc), "completed")
                                    _clear_job_started("nightly")
                                except TimeoutError:
                                    # Audit fixes Commit 3: same reasoning
                                    # as the due-scan block above - keep
                                    # the lock held while the abandoned
                                    # worker is tracked.
                                    _catchup_timed_out = True
                                    # Top 100 trigger window fix, point 2's
                                    # safety net - same reasoning as the
                                    # due-scan block above.
                                    _mark_top100_pending(ref_night, datetime.now(timezone.utc), "timeout")
                                    raise
                                finally:
                                    if not _catchup_timed_out:
                                        _release_job_lock("nightly")
                            else:
                                log("[scheduler] catch-up scan skipped - another "
                                    "process already holds the lock")

                # TASK 110 (Director-directed, urgent, 24 Dec 2026):
                # resume an interrupted nightly run whose tail (reprice
                # pass, post-scan steps, _mark_top100_pending()) never
                # ran - see _nightly_tail_due()'s own docstring for
                # exactly why the catch-up block above can't notice this
                # case (nothing missing, so it never fires). Shares the
                # SAME "nightly" lock and scan_attempts budget as the
                # due-scan/catch-up blocks above - together still capped
                # at 3 real nightly-scan attempts per UTC day.
                _tail = _nightly_tail_due(state, now, cfg) if _abandoned_status != "alive" else None
                if _tail is not None:
                    _tail_scan_day, _tail_universes = _tail
                    _tail_attempts = state.get("scan_attempts", {})
                    _n_tail_today = _tail_attempts.get(today, 0)
                    if _n_tail_today < 3:
                        if _acquire_job_lock("nightly", log):
                            _tail_cancel_event = threading.Event()
                            _tail_timed_out = False
                            try:
                                state["scan_attempts"] = {today: _n_tail_today + 1}
                                _save_state(state)
                                log(f"[scheduler] resuming interrupted nightly run for "
                                    f"{_tail_scan_day} [attempt {_n_tail_today + 1}/3 today] - "
                                    f"every due universe already saved, finishing the reprice "
                                    f"pass and post-scan steps")
                                _record_job(
                                    "nightly", log,
                                    lambda lg: _run_nightly(
                                        {**cfg, "universes": _tail_universes}, lg,
                                        run_night=_tail_scan_day, cancel_event=_tail_cancel_event,
                                        skip_full_scan_for=set(_tail_universes)),
                                    cancel_event=_tail_cancel_event, log_error=_log_error,
                                )
                                # Point 2 of the Director's fix: even
                                # though nothing was missing, the ORIGINAL
                                # attempt never reached _mark_top100_
                                # pending() - this resume's own successful
                                # completion queues Top 100 (and, via its
                                # own trigger, Rising Stars/support levels)
                                # exactly as a normal completion would,
                                # with a distinct "interrupted" reason so
                                # the Admin Dashboard/logs can tell this
                                # apart from an ordinary finish.
                                _mark_top100_pending(_tail_scan_day, datetime.now(timezone.utc), "interrupted")
                                _clear_job_started("nightly")
                            except TimeoutError:
                                _tail_timed_out = True
                                _mark_top100_pending(_tail_scan_day, datetime.now(timezone.utc), "timeout")
                                raise
                            finally:
                                if not _tail_timed_out:
                                    _release_job_lock("nightly")
                        else:
                            log("[scheduler] interrupted nightly run resume skipped - "
                                "another process already holds the lock")

                # Audit fixes Commit 3 (30 Sep 2026, owner-directed): queued
                # Rescan-now - see _run_queued_rescan_tick()'s own docstring
                # for the full incident/design writeup. Extracted into its
                # own top-level function (rather than left inline here, the
                # shape every other block in this loop uses) specifically
                # so it's directly callable/testable on its own, same
                # reasoning as _run_top100_poll and every other _run_*
                # helper in this module.
                _run_queued_rescan_tick(
                    cfg, log, _rl_cooldown_active, _rl_cooldown_until,
                    _abandoned_status, _abandoned_info, log_error=_log_error,
                )

                # TASK 56 (13 Nov 2026) - queued Quality v2 refresh, same
                # "pick it up on the next tick" shape as Rescan now just
                # above - see _run_quality_v2_refresh_tick()'s own
                # docstring for why this uses its own lock rather than
                # "nightly"'s.
                _run_quality_v2_refresh_tick(
                    log, abandoned_status=_abandoned_status, abandoned_info=_abandoned_info,
                    rl_cooldown_active=_rl_cooldown_active, rl_cooldown_until=_rl_cooldown_until,
                    log_error=_log_error,
                )

                # AI-readiness roadmap Phase 5: nightly (every day, unlike
                # the weekly digest below), one calendar-day-per-run guard
                # exactly like the nightly scan's own state-then-lock
                # pattern above.
                #
                # 18 Sep 2026 retry fix (mirroring the nightly scan's own
                # 17 Sep restart-resilience fix): last_watchdog_date used
                # to persist BEFORE the job ran, so a failed or killed
                # watchdog run was marked "done" for the day and never
                # retried until tomorrow night. Now persists ONLY once
                # _run_watchdog returns without raising (it no longer
                # swallows its own failure - see its own docstring), with
                # a persisted _DAILY_JOB_RETRY_CAP-attempts-per-day cap
                # (watchdog_attempts, same state file/shape as the
                # nightly scan's own scan_attempts) so a persistently
                # failing night retries once next tick rather than
                # hammering the lock forever. The attempt is only counted
                # once the lock is actually acquired - a lock-contention
                # skip doesn't burn budget, same reasoning as the nightly
                # scan's own attempt counter.
                if (now.hour >= cfg["watchdog_hour"]
                        and state.get("last_watchdog_date") != today):
                    attempts = state.get("watchdog_attempts", {})
                    n_today = attempts.get(today, 0)
                    if n_today < _DAILY_JOB_RETRY_CAP:
                        if _acquire_job_lock("watchdog", log):
                            try:
                                state = _load_state()
                                state["watchdog_attempts"] = {today: n_today + 1}
                                _save_state(state)
                                log(f"[scheduler] starting portfolio watchdog "
                                    f"[attempt {n_today + 1}/{_DAILY_JOB_RETRY_CAP} today]")
                                _record_job("watchdog", log, _run_watchdog, log_error=_log_error)
                                state = _load_state()
                                state["last_watchdog_date"] = today
                                _save_state(state)
                            except Exception as e:
                                _log_error(f"[scheduler] portfolio watchdog failed: {e}")
                            finally:
                                _release_job_lock("watchdog")
                        else:
                            log("[scheduler] portfolio watchdog skipped - another process "
                                "already holds the lock")

                # Trading Cost tab, Commit 1: the two mid-session quote-
                # recorder slots - one per market, each firing in ITS
                # OWN local time (quote_recorder.is_due_now() converts
                # `now` to Australia/Sydney or America/New_York
                # internally; every other job in this file checks a
                # single UTC hour, which can't express "13:00 in two
                # different timezones that drift relative to UTC across
                # DST" - see that function's own docstring). Same one-
                # calendar-day-per-run guard, same persist-only-on-
                # success contract, as the watchdog block above -
                # `today` here is still the UTC calendar day (same
                # `today` the rest of this loop iteration uses), which
                # is fine as a once-per-day guard key even though the
                # due CHECK itself is local-time: the local sampling
                # window (13:00-16:00) never spans a UTC-midnight
                # boundary for either market, so one UTC-dated guard per
                # local calendar day is exact, not approximate.
                if (quote_recorder is not None
                        and quote_recorder.is_due_now(quote_recorder.MARKET_ASX, now=now)
                        and state.get("last_quote_recorder_asx_date") != today):
                    attempts = state.get("quote_recorder_asx_attempts", {})
                    n_today = attempts.get(today, 0)
                    if n_today < _DAILY_JOB_RETRY_CAP:
                        if _acquire_job_lock("quote_recorder_asx", log):
                            try:
                                state = _load_state()
                                state["quote_recorder_asx_attempts"] = {today: n_today + 1}
                                _save_state(state)
                                log(f"[scheduler] starting ASX quote recorder "
                                    f"[attempt {n_today + 1}/{_DAILY_JOB_RETRY_CAP} today]")
                                _record_job("quote_recorder_asx", log, _run_quote_recorder_asx,
                                            log_error=_log_error)
                                state = _load_state()
                                state["last_quote_recorder_asx_date"] = today
                                _save_state(state)
                            except Exception as e:
                                _log_error(f"[scheduler] ASX quote recorder failed: {e}")
                            finally:
                                _release_job_lock("quote_recorder_asx")
                        else:
                            log("[scheduler] ASX quote recorder skipped - another process "
                                "already holds the lock")

                if (quote_recorder is not None
                        and quote_recorder.is_due_now(quote_recorder.MARKET_US, now=now)
                        and state.get("last_quote_recorder_us_date") != today):
                    attempts = state.get("quote_recorder_us_attempts", {})
                    n_today = attempts.get(today, 0)
                    if n_today < _DAILY_JOB_RETRY_CAP:
                        if _acquire_job_lock("quote_recorder_us", log):
                            try:
                                state = _load_state()
                                state["quote_recorder_us_attempts"] = {today: n_today + 1}
                                _save_state(state)
                                log(f"[scheduler] starting US quote recorder "
                                    f"[attempt {n_today + 1}/{_DAILY_JOB_RETRY_CAP} today]")
                                _record_job("quote_recorder_us", log, _run_quote_recorder_us,
                                            log_error=_log_error)
                                state = _load_state()
                                state["last_quote_recorder_us_date"] = today
                                _save_state(state)
                            except Exception as e:
                                _log_error(f"[scheduler] US quote recorder failed: {e}")
                            finally:
                                _release_job_lock("quote_recorder_us")
                        else:
                            log("[scheduler] US quote recorder skipped - another process "
                                "already holds the lock")

                # Stage 1b: UK (08:00-16:30 Europe/London) and TSX (same
                # hours as the US window, via Yahoo) sampling slots -
                # identical due-check/lock/retry-cap shape as ASX/US
                # above, own state keys. Both markets' own anchor
                # universe (FTSE 100 / TSX Composite) is private by
                # default, so quote_recorder.tickers_for_market() reads
                # [] and these runs record 0 tickers until Andrew sets
                # PRIVATE_UNIVERSES to open them up - expected, logged
                # by quote_recorder itself, not treated as a failure
                # here.
                if (quote_recorder is not None
                        and quote_recorder.is_due_now(quote_recorder.MARKET_UK, now=now)
                        and state.get("last_quote_recorder_uk_date") != today):
                    attempts = state.get("quote_recorder_uk_attempts", {})
                    n_today = attempts.get(today, 0)
                    if n_today < _DAILY_JOB_RETRY_CAP:
                        if _acquire_job_lock("quote_recorder_uk", log):
                            try:
                                state = _load_state()
                                state["quote_recorder_uk_attempts"] = {today: n_today + 1}
                                _save_state(state)
                                log(f"[scheduler] starting UK quote recorder "
                                    f"[attempt {n_today + 1}/{_DAILY_JOB_RETRY_CAP} today]")
                                _record_job("quote_recorder_uk", log, _run_quote_recorder_uk,
                                            log_error=_log_error)
                                state = _load_state()
                                state["last_quote_recorder_uk_date"] = today
                                _save_state(state)
                            except Exception as e:
                                _log_error(f"[scheduler] UK quote recorder failed: {e}")
                            finally:
                                _release_job_lock("quote_recorder_uk")
                        else:
                            log("[scheduler] UK quote recorder skipped - another process "
                                "already holds the lock")

                if (quote_recorder is not None
                        and quote_recorder.is_due_now(quote_recorder.MARKET_TSX, now=now)
                        and state.get("last_quote_recorder_tsx_date") != today):
                    attempts = state.get("quote_recorder_tsx_attempts", {})
                    n_today = attempts.get(today, 0)
                    if n_today < _DAILY_JOB_RETRY_CAP:
                        if _acquire_job_lock("quote_recorder_tsx", log):
                            try:
                                state = _load_state()
                                state["quote_recorder_tsx_attempts"] = {today: n_today + 1}
                                _save_state(state)
                                log(f"[scheduler] starting TSX quote recorder "
                                    f"[attempt {n_today + 1}/{_DAILY_JOB_RETRY_CAP} today]")
                                _record_job("quote_recorder_tsx", log, _run_quote_recorder_tsx,
                                            log_error=_log_error)
                                state = _load_state()
                                state["last_quote_recorder_tsx_date"] = today
                                _save_state(state)
                            except Exception as e:
                                _log_error(f"[scheduler] TSX quote recorder failed: {e}")
                            finally:
                                _release_job_lock("quote_recorder_tsx")
                        else:
                            log("[scheduler] TSX quote recorder skipped - another process "
                                "already holds the lock")

                # Stage 1 Japan, Commit B: Tokyo window (09:00-15:30
                # Asia/Tokyo, skipping the 11:30-12:30 lunch break - see
                # quote_recorder.is_due_now()/_MARKET_LUNCH_BREAK), via
                # Yahoo. Same idle-while-private consequence as the UK/
                # TSX blocks above, via Nikkei 225.
                if (quote_recorder is not None
                        and quote_recorder.is_due_now(quote_recorder.MARKET_JP, now=now)
                        and state.get("last_quote_recorder_jp_date") != today):
                    attempts = state.get("quote_recorder_jp_attempts", {})
                    n_today = attempts.get(today, 0)
                    if n_today < _DAILY_JOB_RETRY_CAP:
                        if _acquire_job_lock("quote_recorder_jp", log):
                            try:
                                state = _load_state()
                                state["quote_recorder_jp_attempts"] = {today: n_today + 1}
                                _save_state(state)
                                log(f"[scheduler] starting JP quote recorder "
                                    f"[attempt {n_today + 1}/{_DAILY_JOB_RETRY_CAP} today]")
                                _record_job("quote_recorder_jp", log, _run_quote_recorder_jp,
                                            log_error=_log_error)
                                state = _load_state()
                                state["last_quote_recorder_jp_date"] = today
                                _save_state(state)
                            except Exception as e:
                                _log_error(f"[scheduler] JP quote recorder failed: {e}")
                            finally:
                                _release_job_lock("quote_recorder_jp")
                        else:
                            log("[scheduler] JP quote recorder skipped - another process "
                                "already holds the lock")

                # TASK 29b (Director-directed, 3 Nov 2026, Part B2/B5):
                # four new European sampling windows, all 09:00-17:30
                # local CET/CEST (Euronext Paris/Amsterdam, Xetra, SIX,
                # Nasdaq Stockholm - see quote_recorder._MARKET_WINDOW's
                # own docstring) - same per-market lock/retry-cap/state-
                # date-guard shape as every market above. Each of these
                # four markets' entire roster is Top 200 pool members
                # only (quote_recorder.tickers_for_market() has no
                # _MARKET_UNIVERSE entry for any of them), so a run
                # before any Top 200 selection has ever completed
                # simply records 0 tickers - no different from the UK/
                # TSX/JP blocks above recording 0 while their own
                # anchor universe is private. These four windows all
                # sit well inside the UTC morning/afternoon (09:00-
                # 17:30 CET/CEST is 08:00-16:30 UTC in winter, 07:00-
                # 15:30 UTC in summer) - nowhere near NIGHTLY_SCAN_UTC_
                # HOUR's own
                # ~20:00-21:30 UTC nightly scan window, so none of these
                # four new ticks can ever overlap it (see this task's
                # own B5 report for the full scheduling-conflict check).
                if (quote_recorder is not None
                        and quote_recorder.is_due_now(quote_recorder.MARKET_EURONEXT, now=now)
                        and state.get("last_quote_recorder_euronext_date") != today):
                    attempts = state.get("quote_recorder_euronext_attempts", {})
                    n_today = attempts.get(today, 0)
                    if n_today < _DAILY_JOB_RETRY_CAP:
                        if _acquire_job_lock("quote_recorder_euronext", log):
                            try:
                                state = _load_state()
                                state["quote_recorder_euronext_attempts"] = {today: n_today + 1}
                                _save_state(state)
                                log(f"[scheduler] starting Euronext quote recorder "
                                    f"[attempt {n_today + 1}/{_DAILY_JOB_RETRY_CAP} today]")
                                _record_job("quote_recorder_euronext", log, _run_quote_recorder_euronext,
                                            log_error=_log_error)
                                state = _load_state()
                                state["last_quote_recorder_euronext_date"] = today
                                _save_state(state)
                            except Exception as e:
                                _log_error(f"[scheduler] Euronext quote recorder failed: {e}")
                            finally:
                                _release_job_lock("quote_recorder_euronext")
                        else:
                            log("[scheduler] Euronext quote recorder skipped - another process "
                                "already holds the lock")

                if (quote_recorder is not None
                        and quote_recorder.is_due_now(quote_recorder.MARKET_XETRA, now=now)
                        and state.get("last_quote_recorder_xetra_date") != today):
                    attempts = state.get("quote_recorder_xetra_attempts", {})
                    n_today = attempts.get(today, 0)
                    if n_today < _DAILY_JOB_RETRY_CAP:
                        if _acquire_job_lock("quote_recorder_xetra", log):
                            try:
                                state = _load_state()
                                state["quote_recorder_xetra_attempts"] = {today: n_today + 1}
                                _save_state(state)
                                log(f"[scheduler] starting Xetra quote recorder "
                                    f"[attempt {n_today + 1}/{_DAILY_JOB_RETRY_CAP} today]")
                                _record_job("quote_recorder_xetra", log, _run_quote_recorder_xetra,
                                            log_error=_log_error)
                                state = _load_state()
                                state["last_quote_recorder_xetra_date"] = today
                                _save_state(state)
                            except Exception as e:
                                _log_error(f"[scheduler] Xetra quote recorder failed: {e}")
                            finally:
                                _release_job_lock("quote_recorder_xetra")
                        else:
                            log("[scheduler] Xetra quote recorder skipped - another process "
                                "already holds the lock")

                if (quote_recorder is not None
                        and quote_recorder.is_due_now(quote_recorder.MARKET_SIX, now=now)
                        and state.get("last_quote_recorder_six_date") != today):
                    attempts = state.get("quote_recorder_six_attempts", {})
                    n_today = attempts.get(today, 0)
                    if n_today < _DAILY_JOB_RETRY_CAP:
                        if _acquire_job_lock("quote_recorder_six", log):
                            try:
                                state = _load_state()
                                state["quote_recorder_six_attempts"] = {today: n_today + 1}
                                _save_state(state)
                                log(f"[scheduler] starting SIX quote recorder "
                                    f"[attempt {n_today + 1}/{_DAILY_JOB_RETRY_CAP} today]")
                                _record_job("quote_recorder_six", log, _run_quote_recorder_six,
                                            log_error=_log_error)
                                state = _load_state()
                                state["last_quote_recorder_six_date"] = today
                                _save_state(state)
                            except Exception as e:
                                _log_error(f"[scheduler] SIX quote recorder failed: {e}")
                            finally:
                                _release_job_lock("quote_recorder_six")
                        else:
                            log("[scheduler] SIX quote recorder skipped - another process "
                                "already holds the lock")

                if (quote_recorder is not None
                        and quote_recorder.is_due_now(quote_recorder.MARKET_STOCKHOLM, now=now)
                        and state.get("last_quote_recorder_stockholm_date") != today):
                    attempts = state.get("quote_recorder_stockholm_attempts", {})
                    n_today = attempts.get(today, 0)
                    if n_today < _DAILY_JOB_RETRY_CAP:
                        if _acquire_job_lock("quote_recorder_stockholm", log):
                            try:
                                state = _load_state()
                                state["quote_recorder_stockholm_attempts"] = {today: n_today + 1}
                                _save_state(state)
                                log(f"[scheduler] starting Stockholm quote recorder "
                                    f"[attempt {n_today + 1}/{_DAILY_JOB_RETRY_CAP} today]")
                                _record_job("quote_recorder_stockholm", log, _run_quote_recorder_stockholm,
                                            log_error=_log_error)
                                state = _load_state()
                                state["last_quote_recorder_stockholm_date"] = today
                                _save_state(state)
                            except Exception as e:
                                _log_error(f"[scheduler] Stockholm quote recorder failed: {e}")
                            finally:
                                _release_job_lock("quote_recorder_stockholm")
                        else:
                            log("[scheduler] Stockholm quote recorder skipped - another process "
                                "already holds the lock")

                # TASK 93 (Director-directed, 4 Dec 2026): Oslo Børs -
                # same per-market due-check/job-lock/attempts shape as
                # every other quote recorder block above.
                if (quote_recorder is not None
                        and quote_recorder.is_due_now(quote_recorder.MARKET_OSLO, now=now)
                        and state.get("last_quote_recorder_oslo_date") != today):
                    attempts = state.get("quote_recorder_oslo_attempts", {})
                    n_today = attempts.get(today, 0)
                    if n_today < _DAILY_JOB_RETRY_CAP:
                        if _acquire_job_lock("quote_recorder_oslo", log):
                            try:
                                state = _load_state()
                                state["quote_recorder_oslo_attempts"] = {today: n_today + 1}
                                _save_state(state)
                                log(f"[scheduler] starting Oslo quote recorder "
                                    f"[attempt {n_today + 1}/{_DAILY_JOB_RETRY_CAP} today]")
                                _record_job("quote_recorder_oslo", log, _run_quote_recorder_oslo,
                                            log_error=_log_error)
                                state = _load_state()
                                state["last_quote_recorder_oslo_date"] = today
                                _save_state(state)
                            except Exception as e:
                                _log_error(f"[scheduler] Oslo quote recorder failed: {e}")
                            finally:
                                _release_job_lock("quote_recorder_oslo")
                        else:
                            log("[scheduler] Oslo quote recorder skipped - another process "
                                "already holds the lock")

                # Mega-batch Part 10: nightly off-site DB backup - same
                # one-calendar-day-per-run guard as the watchdog above,
                # deliberately its own hour (after both the scan and
                # watchdog hours - see BACKUP_UTC_HOUR's own docstring).
                #
                # 18 Sep 2026 retry fix (mirroring the nightly scan's own
                # 17 Sep restart-resilience fix): last_backup_date used to
                # persist BEFORE the job ran, so a failed or killed backup
                # was marked "done" for the day and never retried until
                # tomorrow night - the exact failure mode a nightly
                # off-site backup can least afford. Now persists ONLY
                # once _run_backup returns without raising (it no longer
                # swallows its own failure - see its own docstring), with
                # a persisted _DAILY_JOB_RETRY_CAP-attempts-per-day cap
                # (backup_attempts, same state file/shape as the nightly
                # scan's own scan_attempts) so a genuinely broken
                # Mailgun/backup night retries once next tick rather than
                # hammering the lock forever. The attempt is only counted
                # once the lock is actually acquired - a lock-contention
                # skip doesn't burn budget, same reasoning as the nightly
                # scan's own attempt counter.
                if (now.hour >= cfg["backup_hour"]
                        and state.get("last_backup_date") != today):
                    attempts = state.get("backup_attempts", {})
                    n_today = attempts.get(today, 0)
                    if n_today < _DAILY_JOB_RETRY_CAP:
                        if _acquire_job_lock("backup", log):
                            try:
                                state = _load_state()
                                state["backup_attempts"] = {today: n_today + 1}
                                _save_state(state)
                                log(f"[scheduler] starting off-site DB backup "
                                    f"[attempt {n_today + 1}/{_DAILY_JOB_RETRY_CAP} today]")
                                _record_job("backup", log, _run_backup, log_error=_log_error)
                                state = _load_state()
                                state["last_backup_date"] = today
                                _save_state(state)
                            except Exception as e:
                                _log_error(f"[scheduler] db backup failed: {e}")
                            finally:
                                _release_job_lock("backup")
                        else:
                            log("[scheduler] DB backup skipped - another process "
                                "already holds the lock")

                # Mega-batch Part 16: nightly Volume usage check +
                # retention prune - same one-calendar-day-per-run guard,
                # its own hour/lock so it never collides with the backup
                # job above even though they default to the same hour.
                if (now.hour >= cfg["volume_check_hour"]
                        and state.get("last_volume_check_date") != today):
                    state = _load_state()
                    state["last_volume_check_date"] = today
                    _save_state(state)
                    if _acquire_job_lock("volume_check", log):
                        try:
                            log("[scheduler] starting volume usage check + retention prune")
                            _record_job("volume_check", log, _run_volume_check, log_error=_log_error)
                        finally:
                            _release_job_lock("volume_check")
                    else:
                        log("[scheduler] volume check skipped - another process "
                            "already holds the lock")

                # TASK 121A (Director-directed, urgent, 27 Dec 2026,
                # PART A1/A8; restart-safety fix same day): nightly
                # signal record - own hour/own lock, never chained off
                # top100's own pending_for (see signal_record_job.py's
                # own module docstring for why 03:00 UTC is the safe
                # point) - see _run_signal_record_job_if_due()'s own
                # docstring for the attempts-cap/safe-marking-order
                # shape (identical to _run_commodities_job_if_due()).
                _run_signal_record_job_if_due(state, now, cfg, log, log_error=_log_error)

                # TASK 121D (Director-directed, owner-approved, 30 Dec
                # 2026): the Signal scorecard's own nightly update -
                # called RIGHT AFTER signal_record above (same hour,
                # same tick) so it always reads tonight's freshly-
                # written signal_record rows, own lock, same restart-
                # safe shape.
                _run_signal_scorecard_job_if_due(state, now, cfg, log, log_error=_log_error)

                # TASK 121A2 (Director-directed, urgent, 27 Dec 2026,
                # PART A4): monthly cohort results - own hour (1h
                # after signal_record_hour so tonight's own rows are
                # already saved), own lock, same restart-safe shape.
                _run_signal_cohort_job_if_due(state, now, cfg, log, log_error=_log_error)

                # TASK 130 PART 1 (Director-directed, owner-approved,
                # 30 Dec 2026): nightly safety-net re-run of the
                # insider 10%-holder backfill - own hour, own lock,
                # same restart-safe shape, a no-op once the backlog is
                # genuinely exhausted.
                _run_insider_backfill_job_if_due(state, now, cfg, log, log_error=_log_error)

                # Top 100 tab, Commit 1: nightly selection + AI-scoring
                # batch poll/submit - one-calendar-scan-day-per-run
                # guard, its own lock (never colliding with backup/
                # volume_check above, each job has its own lock).
                #
                # Top 100 trigger window fix (owner-approved, 30 Sep
                # 2026, from instruction_top100_trigger_window.md):
                # REPLACES the old plain `now.hour >= cfg["top100_hour"]
                # and state.get("last_top100_date") != today` test - see
                # _top100_trigger_due()'s own docstring for the overrun-
                # past-midnight bug this closes and the exact window
                # math. See _run_top100_job_if_due()'s own docstring
                # for the B2/T5/T6 fix (deferred persist + attempts cap
                # + scan-night-keyed scan_day threading) this now
                # carries, extracted into its own function purely so
                # it's directly testable without driving this while
                # loop - no behaviour change from the extraction itself.
                _run_top100_job_if_due(state, now, cfg, log, log_error=_log_error)

                # TASK 90 (Director-directed, owner-approved 3 Dec
                # 2026) - "Top 20 Rising Stars": own hour/lock/attempts
                # cap, never colliding with top100/backup/volume_check
                # above - see _run_rising_stars_job_if_due()'s own
                # docstring.
                _run_rising_stars_job_if_due(state, now, cfg, log, log_error=_log_error)

                # TASK 138 PART A (Director-directed, owner-approved,
                # 31 Dec 2026) - Card extras nightly refresh: own hour/
                # lock/attempts cap, never colliding with top100/
                # rising_stars above - see _run_card_extras_job_if_
                # due()'s own docstring.
                _run_card_extras_job_if_due(state, now, cfg, log, log_error=_log_error)

                # TASK 105 (Director-directed, 18 Dec 2026) - the
                # Commodities tab's own nightly price fetch + weekly AI
                # refresh check: a standalone daily job, own lock, no
                # dependency on the main scan - see _run_commodities_
                # job_if_due()'s own docstring.
                _run_commodities_job_if_due(state, now, log, log_error=_log_error)

                # TASK 107 (Director-directed, 19 Dec 2026) - the
                # Industries tab's own weekly fixed-rule label job +
                # USA fund cross-check: own lock, own Saturday 23:00
                # UTC checkpoint, no dependency on the main scan - see
                # _run_industries_job_if_due()'s own docstring.
                _run_industries_job_if_due(state, now, log, log_error=_log_error)

                # TASK 107 sections 4/5 (Director-directed, 19 Dec
                # 2026) - the Industries AI explanation pipeline's own
                # DAILY poll/submit tick (never the weekly label
                # checkpoint above) - see _run_industries_ai_job_
                # if_due()'s own docstring.
                _run_industries_ai_job_if_due(state, now, log, log_error=_log_error)

                # TASK 108B (Director-directed) - the Temporary Setback
                # tab/card box's own Step 1 (six checks, nightly, after
                # the Top 200/Rising Stars lists are saved) and Step 2
                # (weekly AI cause-explanation Batches API poll/submit,
                # own daily tick) - see _run_temp_setback_job_if_due()'s
                # and _run_temp_setback_ai_job_if_due()'s own docstrings.
                _run_temp_setback_job_if_due(state, now, log, log_error=_log_error)
                _run_temp_setback_ai_job_if_due(state, now, log, log_error=_log_error)
                # TASK 116 (Director-directed, 26 Dec 2026) - see
                # _run_cyclical_gems_job_if_due()'s and _run_cyclical_
                # gems_ai_job_if_due()'s own docstrings.
                _run_cyclical_gems_job_if_due(state, now, log, log_error=_log_error)
                _run_cyclical_gems_ai_job_if_due(state, now, log, log_error=_log_error)

                # Director fix round (28 Dec 2026), TASK 121B PART B4/B5
                # - the only thing that can catch the weekly dependency-
                # check workflow going silent entirely (nothing else
                # ever calls dependency_check_store.maybe_push_alert()
                # in that case) - see _run_deps_alert_check_if_due()'s
                # own docstring.
                _run_deps_alert_check_if_due(state, now, log, log_error=_log_error)

                # TASK 115B (Director-directed, 25 Dec 2026, Part B) -
                # "Temporary setback V2"'s own nightly AI job - see
                # _run_temp_setback_v2_ai_job_if_due()'s own docstring.
                # A no-op end to end while TEMP_SETBACK_V2_LIVE is off.
                _run_temp_setback_v2_ai_job_if_due(state, now, log, log_error=_log_error)

                # Top 100 Commit 2 (25 Sep 2026, owner-reported): hourly
                # poll for a pending AI-scoring batch, independent of
                # the once-a-day job above - see _run_top100_poll's own
                # docstring for why (a batch otherwise sits un-ingested
                # for up to 24h, and blocks the next night's submission
                # the whole time it does). Cheap when nothing is pending
                # at all - top100_store.get_batch_state() is a single
                # sqlite read, checked BEFORE taking any lock, so an
                # idle Top 100 pipeline (the common case once the
                # backlog is cleared) never even attempts the lock.
                # Uses the SAME "top100" lock as the nightly job above
                # (deliberately NOT a separate lock name) - both jobs
                # read/write the identical top100_batch_state row and
                # the identical in-flight Anthropic batch, and letting
                # them run concurrently could race: the nightly job's
                # own submit_nightly_batch() writing a brand-new batch
                # row while this poll is mid-ingest on the OLD batch
                # could end with this poll's own clear_batch_state()
                # deleting the new row it never saw. Sharing the lock
                # makes that impossible by construction. _record_job()
                # itself still uses the distinct "top100_poll" name
                # (own hard-timeout ceiling, own Admin Dashboard row) so
                # this frequent, usually-uneventful poll never overwrites
                # the nightly job's own last-run status - lock_name=
                # "top100" is passed explicitly (URGENT Commit 3) so its
                # own periodic heartbeat refresh keeps touching the lock
                # ACTUALLY held ("top100"), not a phantom "top100_poll"
                # lock file nothing else ever checks.
                #
                # URGENT (25 Sep 2026, owner-reported): the original
                # "has the wall-clock hour STRING changed since the last
                # successful poll" gate never fired once in production
                # across a stable 3+ hour window despite a genuinely
                # pending batch and an otherwise healthy scheduler (the
                # ASX quote recorder ran normally in that same window).
                # A clean multi-hour simulation of the OLD condition in
                # isolation fires correctly every hour, so no reproducible
                # logic bug was found by tracing it alone - but the
                # design itself has two real weaknesses regardless of
                # the exact production mechanism: (1) it only advances
                # by comparing to the LAST SUCCESSFUL poll, so any
                # single tick where _record_job() raised/timed out (or
                # never even ran, e.g. a lock held by a long-running
                # nightly job blocking this SAME thread for a while)
                # left no record that an ATTEMPT happened, and (2) nothing
                # about it ever forces an IMMEDIATE check right after a
                # fresh boot - recovery after a deploy could always be
                # gated behind however much of the current hour had
                # already elapsed. Replaced with two independent checks,
                # either of which is enough to poll:
                #   - _top100_poll_due(): >=_TOP100_POLL_MIN_INTERVAL_
                #     SECONDS (60min) since the last poll ATTEMPT
                #     (successful or not - the timestamp is persisted
                #     BEFORE _record_job runs, not after, so a failed/
                #     timed-out attempt still counts and the interval
                #     still advances rather than hammering every tick),
                #     stored in scheduler_state.json so it survives a
                #     restart (never reset by boot, per the task's own
                #     explicit requirement).
                #   - `not _top100_boot_poll_attempted` (a plain, non-
                #     persisted module global - see its own docstring):
                #     True until THIS process's own _loop() has made one
                #     attempt, so a fresh boot/deploy always gets an
                #     immediate shot at a pending batch within the next
                #     tick (<=60s), regardless of how recently a
                #     PREVIOUS boot happened to poll - exactly what
                #     collects the currently-pending batch right after
                #     this fix deploys, without waiting on the 60-minute
                #     interval or any wall-clock alignment at all.
                _last_top100_poll_attempt = state.get("last_top100_poll_attempt_at")
                _top100_poll_due = (
                    _last_top100_poll_attempt is None
                    or (time.time() - _last_top100_poll_attempt) >= _TOP100_POLL_MIN_INTERVAL_SECONDS
                    or not _top100_boot_poll_attempted
                )
                if (top100_store is not None
                        and _top100_poll_due
                        and _top100_pending_batch_id() is not None):
                    if _acquire_job_lock("top100", log):
                        try:
                            _top100_boot_poll_attempted = True
                            state = _load_state()
                            state["last_top100_poll_attempt_at"] = time.time()
                            _save_state(state)
                            log("[scheduler] starting hourly Top 100 batch poll")
                            _record_job("top100_poll", log, _run_top100_poll, lock_name="top100",
                                        log_error=_log_error)
                        except Exception as e:
                            _log_error(f"[scheduler] hourly Top 100 batch poll failed: {e}")
                        finally:
                            _release_job_lock("top100")
                    else:
                        log("[scheduler] hourly Top 100 batch poll skipped - another "
                            "process already holds the lock")

                # Services batch, Part 4: earnings-calendar refresh -
                # WEEKLY, same one-day-per-run-per-weekday guard as the
                # digest below, deliberately on its own weekday/hour so
                # the two weekly jobs never compete for the same lock.
                if (now.weekday() == cfg["earnings_refresh_weekday"]
                        and now.hour >= cfg["earnings_refresh_hour"]
                        and state.get("last_earnings_refresh_date") != today):
                    state = _load_state()
                    state["last_earnings_refresh_date"] = today
                    _save_state(state)
                    if _acquire_job_lock("earnings_refresh", log):
                        try:
                            log("[scheduler] starting earnings calendar refresh")
                            _record_job("earnings_refresh", log, _run_earnings_refresh,
                                        log_error=_log_error)
                        finally:
                            _release_job_lock("earnings_refresh")
                    else:
                        log("[scheduler] earnings calendar refresh skipped - another "
                            "process already holds the lock")

                # DIGEST_FORCE: set this variable to any NEW value (e.g.
                # "test1") to send the digest immediately, once per value -
                # the easy way to test a layout change without touching the
                # weekday/hour variables. Delete it (or leave it; it only
                # fires again when the value CHANGES) afterwards.
                force = os.environ.get("DIGEST_FORCE", "").strip()
                if force and state.get("digest_force_done") != force:
                    state["digest_force_done"] = force
                    _save_state(state)
                    if _acquire_job_lock("digest", log):
                        try:
                            log(f"[scheduler] starting weekly digest (forced: {force})")
                            _record_job("digest", log, _run_digest, log_error=_log_error)
                        finally:
                            _release_job_lock("digest")
                    else:
                        log("[scheduler] forced digest skipped - another process "
                            "already holds the lock")
                elif (now.weekday() == cfg["digest_weekday"]
                        and now.hour >= cfg["digest_hour"]
                        and state.get("last_digest_date") != today):
                    state = _load_state()
                    state["last_digest_date"] = today
                    _save_state(state)
                    if _acquire_job_lock("digest", log):
                        try:
                            log("[scheduler] starting weekly digest")
                            _record_job("digest", log, _run_digest, log_error=_log_error)
                        finally:
                            _release_job_lock("digest")
                    else:
                        log("[scheduler] weekly digest skipped - another process "
                            "already holds the lock")
        except BaseException as e:
            # CRITICAL (25 Sep 2026, owner-reported): BaseException, not
            # Exception - this tick's try block calls out to real
            # network clients (poll_and_ingest_batch's Anthropic client
            # among them) whose async internals can raise
            # asyncio.CancelledError, which has inherited directly from
            # BaseException (not Exception) since Python 3.8 and would
            # otherwise slip straight past this handler and kill this
            # daemon thread on the spot - silently, since a background
            # thread's default uncaught-exception behavior is a stderr
            # traceback with no "[scheduler]" prefix, easy to miss in a
            # log search for that prefix (exactly what this task
            # reported: 80+ minutes, zero scheduler/poll/job lines).
            # Safe to catch this broadly here specifically because this
            # is a daemon thread (see start()'s Thread(..., daemon=True))
            # - the only two BaseException subclasses that would ever
            # legitimately want to end this loop, SystemExit and
            # KeyboardInterrupt, are raised by the interpreter in the
            # MAIN thread during shutdown, never delivered into this
            # thread's own call stack, so there is nothing here that
            # SHOULD end the loop early; process exit already kills a
            # daemon thread regardless of what it's doing. Full
            # traceback, not just str(e), so the next incident's actual
            # exception type/site is visible without needing to
            # reproduce it - str(e) alone was already useless for this
            # exact incident when the user asked "what was the tick-1
            # exception": this log line had never once fired.
            _log_error(f"[scheduler] loop error (tick continues): {e!r}\n"
                       f"{traceback.format_exc()}")
        time.sleep(_CHECK_EVERY_SECONDS)


_scheduler_thread = None
_scheduler_start_lock = threading.Lock()


def start(log=print):
    """Start the scheduler daemon thread. Idempotent PER PROCESS - guarded
    by a module-level thread handle + lock, not just app.py's
    st.cache_resource.

    18 Sep 2026 boot-time fix: server.py's FastAPI startup (lifespan())
    now also calls this directly, at container boot, well before any
    Streamlit session exists - see that call site's own comment for the
    production incident this closes (missed 23:00 backups three nights
    running; the lock-fix deploy this same week sat idle for its first
    ~15 minutes until a human happened to open a page - the Streamlit
    subprocess server.py launches doesn't actually execute app.py's
    script, including its own call to this function, until a browser
    session connects). st.cache_resource only wraps app.py's OWN call
    site - it has no idea server.py might already have started the
    scheduler in this same process (or that app.py's own call could fire
    again later if Streamlit re-executes the script after that cache is
    ever cleared) - so this function guards itself instead of relying on
    either caller to know about the other. Whichever call happens first
    wins; every later call in the SAME process is a no-op that returns
    that same thread.

    This can't (and doesn't need to) stop server.py's process and the
    separate Streamlit subprocess process from each independently
    running their own scheduler thread once a session does eventually
    open - those are two different OS processes, so no in-process flag
    reaches across them. That's already safe: every actual job
    (nightly/watchdog/backup/etc.) is additionally gated by the existing
    cross-process _acquire_job_lock()/_release_job_lock() file locks on
    the shared Railway Volume, the same mechanism that already lets more
    than one process tick this same loop without double-running a job."""
    global _scheduler_thread
    with _scheduler_start_lock:
        if _scheduler_thread is not None and _scheduler_thread.is_alive():
            return _scheduler_thread
        # TASK 121B PART B6 (Director-directed, urgent, 27 Dec 2026):
        # streamlit.runtime.caching.cache_data_api logs "No runtime
        # found, using MemoryCacheStorageManager" at WARNING every time
        # an @st.cache_data-decorated function is called with no
        # ScriptRunContext - which is every single call this background
        # thread (_loop, started below) ever makes, by construction (a
        # background thread never has one, in either process this
        # function is called from - see this function's own docstring).
        # Measured at ~47 of these per start (~1,178/week) with nothing
        # actually wrong - raising just this one logger's level (same
        # "logging.getLogger(name).setLevel(...)" convention server.py's
        # own httpx-silencing fix already uses) drops them before they
        # ever reach a handler, same scope as that fix: ONE named
        # logger, nothing else - every other log line (incl. the app's
        # own, and Streamlit's own OTHER framework messages) is
        # unaffected. logging.Logger.setLevel() is process-wide, not
        # per-thread, but that's exactly right here: a REAL Streamlit
        # script run (which DOES have a ScriptRunContext) never hits
        # this warning in the first place, so raising the level can
        # never hide a genuine one.
        logging.getLogger("streamlit.runtime.caching.cache_data_api").setLevel(logging.ERROR)
        _scheduler_thread = threading.Thread(
            target=_loop, args=(log,), daemon=True, name="sdd-scheduler")
        _scheduler_thread.start()
        # TASK 129 PART D4 (Director-directed, 30 Dec 2026), TASK 130
        # PART 1 (Director-directed, owner-approved, 30 Dec 2026): one-
        # off, safe-to-re-run backfill for stored SEC Form 4 rows
        # missing the is_ten_percent_owner flag TASK 127 PART D4 added
        # (see insider_engine.run_full_backfill_ten_percent_owner_
        # flags()'s own docstring for the full root cause/design -
        # TASK 130 PART 1 replaced the single-batch call here with the
        # keep-going-until-done one, since live confirmed the single-
        # batch version hit its own cap and left most of the backlog
        # waiting for a future deploy). Runs in its OWN daemon thread,
        # entirely separate from _loop above - a one-off SEC-fetch pass
        # has nothing to do with the recurring job loop's own lock/
        # heartbeat machinery, and must never be able to block or delay
        # it starting. Wrapped in its own try/except so a failure here
        # (a network hiccup, an unexpected SEC response shape) can
        # never affect the scheduler thread this same guarded block
        # just started - this call only ever fires once per process
        # (guarded by the SAME `with _scheduler_start_lock` + early-
        # return above this function already uses), which in practice
        # means once per deploy (a fresh process on every deploy); the
        # new nightly job below (_run_insider_backfill_job_if_due()) is
        # this run's own safety net for whatever's still stuck (a
        # permanently-unparseable filing) or new (a filing fetched
        # since). Gated by SCHEDULER_ENABLED the SAME way _loop()'s own
        # real job execution already is (never by whether THIS
        # function's own thread-creation succeeds, which is
        # unconditional) - a plain import of this module during a test
        # run must never make a real SEC network attempt, exactly the
        # same reasoning TASK 128 already established for the recurring
        # job loop.
        if os.environ.get("SCHEDULER_ENABLED", "true").strip().lower() not in ("false", "0", "no"):
            def _run_insider_ten_percent_backfill():
                # TASK 130 PART 1 FIX (Director-directed, owner-approved,
                # 30 Dec 2026, confirmed live): the SAME "insider_backfill"
                # cross-process job lock _run_insider_backfill_job_if_due()
                # already uses - this deploy-time thread fires in BOTH of
                # start()'s own real call sites (server.py's FastAPI
                # lifespan AND app.py's own Streamlit script execution,
                # per this function's own docstring - two SEPARATE OS
                # processes), and nothing previously stopped both from
                # racing the SAME batch of NULL rows at the SAME time.
                # Confirmed live: both processes' own per-row SEC
                # fetches interleaved, roughly DOUBLING the real request
                # rate this module's own 0.11s/request pacing is tuned
                # for (SEC's <=10 req/s guidance) - SEC answered every
                # request with 429, which run_full_backfill_ten_percent_
                # owner_flags() correctly read as "a whole batch made
                # zero progress" and reported "stalled", when the real
                # cause was this unprotected race, not a genuinely
                # unparseable filing. Acquiring the lock here means only
                # ONE of the two processes ever runs a given attempt;
                # the other skips it this time (same "another process
                # already holds the lock" shape every other job already
                # has) rather than doubling up and tripping SEC's own
                # rate limiter.
                try:
                    import insider_engine
                    if not _acquire_job_lock("insider_backfill", log):
                        log("[scheduler_engine] insider 10%-owner backfill (deploy-time) "
                            "skipped - another process already holds the lock")
                        return
                    try:
                        # TASK 137 PART A2 (Director-directed, owner-
                        # approved, 31 Dec 2026): the one-off 10% flag
                        # re-check (resets every False/0 row to NULL
                        # so the fixed parser re-processes it) runs
                        # INSIDE this same lock, right before the
                        # ordinary backfill - a no-op after its own
                        # first real run (insider_store.ten_percent_
                        # flag_recheck_done() guards it), so this
                        # never doubles the reset even with both of
                        # start()'s own call sites racing for the lock.
                        insider_engine.reset_ten_percent_owner_flags_for_recheck_once(log=log)
                        insider_engine.run_full_backfill_ten_percent_owner_flags(log=log)
                    finally:
                        _release_job_lock("insider_backfill")
                except Exception as e:
                    log(f"[scheduler_engine] insider 10%-owner backfill failed: {e}")
            threading.Thread(target=_run_insider_ten_percent_backfill, daemon=True,
                              name="sdd-insider-backfill").start()
        return _scheduler_thread


def start_with_retry(log=print, initial_delay_seconds=5, max_delay_seconds=300):
    """Like start(), but for the two real call sites (server.py's
    FastAPI lifespan, app.py's own Streamlit script execution) that
    used to guard this call with `with suppress(Exception):` /
    `except Exception: return None` - CRITICAL (25 Sep 2026,
    owner-reported): either pattern means a `start()` failure (thread
    creation itself raising, not a tick inside the thread - this
    function's job lock/state file open, thread-count exhaustion, etc.)
    produces ZERO trace anywhere: no exception, no log line, nothing -
    completely indistinguishable from a healthy, idle scheduler. This
    is the single most likely place for "the scheduler isn't running"
    to happen invisibly, since it's the one call in the whole chain
    that ran with NO logging at all on failure, in either process.

    Retries start() with exponential backoff (capped at
    max_delay_seconds) on a short-lived daemon thread of its own -
    separate from the actual scheduler "sdd-scheduler" thread start()
    itself creates - so the caller (server.py's async lifespan, which
    must not block other startup steps; app.py's own script execution,
    which must not block page load for every session) is never blocked
    waiting on it. Logs every single failed attempt loudly, with a full
    traceback, before retrying - never silently gives up. Once start()
    succeeds this thread's job is done and it exits; start() itself is
    still the one guarding against starting a second "sdd-scheduler"
    thread in the same process (see its own docstring)."""
    def _attempt():
        delay = initial_delay_seconds
        attempt = 0
        while True:
            attempt += 1
            try:
                start(log=log)
                return
            except Exception:
                log(f"[scheduler] start() failed (attempt {attempt}), "
                    f"retrying in {delay}s:\n{traceback.format_exc()}")
                time.sleep(delay)
                delay = min(delay * 2, max_delay_seconds)

    threading.Thread(target=_attempt, daemon=True, name="sdd-scheduler-starter").start()
