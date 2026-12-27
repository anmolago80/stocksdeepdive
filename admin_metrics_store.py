"""
admin_metrics_store.py

Mega-batch Part 35.1: aggregate-only "site pulse" counters for the new
owner Admin Dashboard - a SEPARATE layer from metrics_store.py's existing
per-render page-view counter (that one is Streamlit-side, bumped from
app.py's own page renders; this one also covers server.py's HTTP-level
request counting, which sees traffic metrics_store never does - the very
first HTTP request of a browser session, before Streamlit's own websocket
takes over in-session navigation - see server.py's module docstring for
that proxy/websocket split).

HARD PRIVACY RULE (Part 35 instruction, verbatim): "count events, never
people - no IPs stored, no per-visitor identifiers, no browsing trails;
only aggregate daily counters." Concretely, in this module:
  - No IP address is ever stored anywhere in this file.
  - No raw email, name, or other visitor identifier is ever stored.
  - The one place this module comes close to an "identifier" is the
    daily-unique-signed-in-accounts count (the dashboard's "Sign-ins 87 /
    31 unique" tile) - answering that honestly needs SOME way to tell two
    sign-ins on the same day apart from the same account signing in
    twice. This is done with a SALTED, DAY-ROTATED hash
    (sha256(email|day|secret)) stored only in that day's own bucket:
    because the day is baked into the hash input, the SAME account gets
    a DIFFERENT hash every day, so two days' hash tables can never be
    joined to build a trail for one person - only "how many distinct
    hashes appeared today" is ever read back, and the table is pruned
    (prune_old_signin_hashes, called from the nightly volume-check job)
    well before any admin tile would read further back than 7 days.
  - Every other counter here is a plain (day, key) -> integer tally,
    exactly metrics_store.py's own pattern - see that module's docstring
    for why a per-day UPSERT keeps this table small forever rather than
    growing one row per event.

Same SQLite file / volume-resolution / WAL convention as every other
*_store.py in this codebase.

PART 53.3 EXCEPTION TO THE "EVENTS, NEVER PEOPLE" RULE (16 Sep 2026,
owner-approved, Option A of mocks/admin_weekly_additions_mock.html): the
`signin_accounts` table below is a DELIBERATE departure from the hard
privacy rule quoted above - it stores a real (email, day) row, not a
salted hash. This is scoped as tightly as the owner's own instruction:
  - It names accounts from the site's OWN auth database (email_auth.py) -
    nothing pulled from anywhere else.
  - It is read ONLY by the owner-gated Admin Dashboard render
    (app.py's page_admin_dashboard(), behind ai_gate.is_owner() - never
    visible to a key-based co-admin, who only holds full_view_unlocked,
    a separate and much weaker grant - see that page's own docstring).
  - It is exposed on no API route, no snapshot page, no export, and no
    signed-out surface anywhere in this codebase - grep the codebase for
    `signin_accounts`/`signins_by_account` to confirm the only caller
    outside this module is that one gated render.
  - It is pruned at 90 days, same PRUNE_AFTER_DAYS retention as every
    other table here (prune_old_account_signins, called from the same
    nightly volume-check job as the two prunes below).
The EXISTING anonymous counters above (`pulse_counters['signins']`,
`daily_signin_hashes`) are completely unchanged by this - record_signin()
still writes both exactly as before; the new table is one additional,
isolated write (its own connection/transaction, its own try/except) so a
failure writing the identifiable table can never roll back or block the
anonymous ones. See record_signin()'s own docstring for the call site.
"""

import hashlib
import os
import sqlite3
from datetime import datetime, timedelta, timezone


def _data_dir():
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


DB_PATH = os.path.join(_data_dir(), "stocksdeepdive.db")

# Part 35 instruction, verbatim: counters are "kept 90 days (prune on
# write; tiny rows)", and the signed-in-account hash set is "pruned with
# the same 90-day retention". Applied here as a nightly sweep (see
# prune_old_counters/prune_old_signin_hashes, both called from
# scheduler_engine's volume-check job) rather than a delete on every
# write - a nightly sweep gives the exact same 90-day retention with no
# extra work on the hot request/sign-in path.
PRUNE_AFTER_DAYS = 90

# Bounds unbounded cardinality growth from a free-text `src=` query
# string: once a UTC day has already seen this many DISTINCT src tags,
# server.py's counting middleware folds any further never-seen-before tag
# that day into a fixed "other" bucket instead of creating a new row (see
# server.py's own _pulse_src_key - the cap is enforced there, in memory,
# before anything ever reaches this module, so it costs zero DB reads on
# the request path). 50 is generous headroom over the handful of real
# campaign tags this site has ever actually used (metrics_store's own
# admin "top src" table has never shown more than a dozen).
MAX_NEW_SRC_TAGS_PER_DAY = 50

# Admin Dashboard Analytics: "the panel" (26 Sep 2026) - same cap shape
# as MAX_NEW_SRC_TAGS_PER_DAY above, applied to the new "top pages by
# HUMAN traffic" breakdown (see server.py's own _pulse_human_page_key).
# A page path is visitor-influenced (e.g. /s/<ticker> takes an arbitrary
# ticker segment), so without a cap a scripted enumeration of fake paths
# could inflate this day's distinct-key count the same way an
# uncapped src= tag could - folded into "human_page:other" past this
# many distinct real pages in one UTC day, well above this site's actual
# page count.
MAX_NEW_HUMAN_PAGES_PER_DAY = 50


def _conn():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS pulse_counters (
            day TEXT NOT NULL,
            key TEXT NOT NULL,
            count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (day, key)
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS daily_signin_hashes (
            day TEXT NOT NULL,
            acct_hash TEXT NOT NULL,
            PRIMARY KEY (day, acct_hash)
        )"""
    )
    # Admin Dashboard Analytics Commit 3 (26 Sep 2026) - the EXACT same
    # shape as daily_signin_hashes above, reused verbatim for visitor
    # IPs instead of sign-in emails: see _visitor_hash()/record_visitor()
    # below for the construction (identical to _acct_hash()/
    # record_signin(), same day-baked-into-the-hash design, same
    # PRIMARY KEY-as-dedup mechanism - one row per (day, distinct hash),
    # never one row per request).
    conn.execute(
        """CREATE TABLE IF NOT EXISTS daily_visitor_hashes (
            day TEXT NOT NULL,
            visitor_hash TEXT NOT NULL,
            PRIMARY KEY (day, visitor_hash)
        )"""
    )
    # Admin Dashboard Analytics Commit 4 (26 Sep 2026) - same shape again,
    # this time holding only the SUBSET of daily_visitor_hashes' rows
    # that server.py's asset-fetch heuristic has positively promoted to
    # "human" (a page view AND a manifest/icon/service-worker/blog-image
    # fetch seen from the same hash, same day) - see
    # record_human_hashes()/unique_human_sessions_for_day() below and
    # visitor_classify.is_asset_fetch_path()'s own docstring for the
    # full design. Rows here are a subset of daily_visitor_hashes by
    # construction, never a superset - promotion only ever adds a hash
    # here, never removes one from the other table.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS daily_human_hashes (
            day TEXT NOT NULL,
            visitor_hash TEXT NOT NULL,
            PRIMARY KEY (day, visitor_hash)
        )"""
    )
    # TASK 30 (Director-directed, 4 Nov 2026, Part B, test stage) -
    # returning-visitor measurement. SAME (day, visitor_hash) shape as
    # daily_visitor_hashes above, but the hash itself is built by
    # _visitor_hash_30d() (a 30-day ROTATING salt, not a per-day one) -
    # see that function's own docstring for why this is a SEPARATE
    # table rather than a new column on daily_visitor_hashes: the two
    # hash constructions answer different questions ("how many
    # visitors today" vs "is this the SAME visitor as N days ago") and
    # must never be confused or joined against each other.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS visitor_hashes_30d (
            day TEXT NOT NULL,
            visitor_hash TEXT NOT NULL,
            PRIMARY KEY (day, visitor_hash)
        )"""
    )
    # TASK 30, Part B2: a signed-in owner session's OWN 30-day-rotating
    # hash (recorded from app.py, where ai_gate.is_owner() can actually
    # be checked - server.py's own OWNER_TRAFFIC_IPS exclusion runs at
    # the raw HTTP layer, before any Streamlit session/sign-in exists
    # to check against, and already keeps a KNOWN owner IP's traffic
    # out of visitor_hashes_30d entirely; this second, independent
    # exclusion catches the owner on any OTHER device/network, by
    # identity rather than address). Read-side queries subtract any
    # hash found here from the returning-visitor figures - never
    # deleted from visitor_hashes_30d itself, so the raw counters this
    # table doesn't touch (unique_visitors_for_day() etc.) are
    # completely unaffected by this exclusion.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS owner_visitor_hashes_30d (
            day TEXT NOT NULL,
            visitor_hash TEXT NOT NULL,
            PRIMARY KEY (day, visitor_hash)
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS job_status (
            job TEXT PRIMARY KEY,
            last_run_at TEXT NOT NULL,
            result TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            duration_seconds REAL
        )"""
    )
    # TASK 120 (Director-directed, 27 Dec 2026) PART A3: Support levels,
    # Quality on sale, Near cutoff and the ASX extension all run INSIDE
    # the "top100" job (scheduler_engine._run_top100()) and had no row
    # or result of their own on the Admin Dashboard - same shape as
    # job_status above, keyed by a sub-step name instead of a job name,
    # for exactly those four (plus the main "top200_pool" count).
    conn.execute(
        """CREATE TABLE IF NOT EXISTS top100_substep_status (
            step TEXT PRIMARY KEY,
            last_run_at TEXT NOT NULL,
            status TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            count INTEGER
        )"""
    )
    # Part 53.3 - see this module's own docstring ("PART 53.3 EXCEPTION...")
    # for why this one table is allowed to name a real account.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS signin_accounts (
            email TEXT NOT NULL,
            day TEXT NOT NULL,
            count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (email, day)
        )"""
    )
    return conn


def _today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _day_n_ago(n):
    return (datetime.now(timezone.utc) - timedelta(days=n)).strftime("%Y-%m-%d")


def bump(key, n=1):
    """UPSERT count+n for today (UTC) under this key. Callers wrap this in
    try/except - a counting failure must never break the request/render
    it's measuring (same fail-open convention server.py's middleware
    itself follows - see that module's own docstring)."""
    if not key or not n:
        return
    day = _today()
    with _conn() as conn:
        conn.execute(
            """INSERT INTO pulse_counters (day, key, count) VALUES (?, ?, ?)
               ON CONFLICT(day, key) DO UPDATE SET count = count + excluded.count""",
            (day, key, int(n)),
        )


def bump_many(counts):
    """counts: {key: n}. One transaction for a batch flush (server.py's
    periodic in-memory-accumulator flush) instead of one commit per key -
    see server.py's _pulse_flush_once."""
    if not counts:
        return
    day = _today()
    with _conn() as conn:
        for key, n in counts.items():
            if not key or not n:
                continue
            conn.execute(
                """INSERT INTO pulse_counters (day, key, count) VALUES (?, ?, ?)
                   ON CONFLICT(day, key) DO UPDATE SET count = count + excluded.count""",
                (day, key, int(n)),
            )


def bump_scan_calendar(universe, kind, day=None):
    """Part 53.1: one tiny per-night marker (universe, day, kind) for the
    Admin Dashboard's weekly scan calendar - deliberately reuses
    pulse_counters (day, key, count) above rather than a new table, keyed
    as 'scancal:{kind}:{universe}'. This gets the same 90-day prune for
    free (prune_old_counters already deletes every pulse_counters row by
    day regardless of key, so no new pruning code is needed). `kind` is
    'scan' (nightly_scan just SAVED a full scan for this universe - see
    run_universe_scan()'s own call site) or 'reprice' (the reprice pass
    just refreshed it in place - see reprice_universe()'s own call
    site). Callers wrap this in try/except, same convention as every
    other counting call site in nightly_scan.py - a metrics write must
    never take a real scan down.

    `day` (Commit H, 20 Sep 2026): the 'YYYY-MM-DD' UTC date this marker
    is credited to - defaults to _today() (the moment this call
    executes) for back-compat, but a caller that knows which SCHEDULED
    NIGHT the scan belongs to (nightly_scan.run_universe_scan()'s/
    reprice_universe()'s own `run_night`, threaded from scheduler_
    engine._run_nightly()) should always pass it explicitly. A scan that
    crosses UTC midnight and only calls this function AFTER midnight
    must still land on the night it was scheduled for, not the night it
    happened to finish on - the exact bug that had every weekday-pinned
    universe (the largest ones, scanned last) showing as missing all
    week on the admin calendar even on nights they genuinely ran. Does
    its own direct UPSERT (the same pulse_counters statement bump()
    uses) rather than calling bump() itself, since bump() always writes
    under _today() and has plenty of unrelated callers elsewhere in the
    codebase that must keep doing exactly that - this function is the
    only one that ever needs a backdated/forward-dated day."""
    if not universe or kind not in ("scan", "reprice"):
        return
    key = f"scancal:{kind}:{universe}"
    day = day or _today()
    with _conn() as conn:
        conn.execute(
            """INSERT INTO pulse_counters (day, key, count) VALUES (?, ?, 1)
               ON CONFLICT(day, key) DO UPDATE SET count = count + 1""",
            (day, key),
        )


def scan_calendar_grid(days=7):
    """{universe: {day: 'scan'|'reprice'}} for the last `days` UTC days
    (today inclusive) - the Admin Dashboard's weekly scan calendar (Part
    53.1) reads this straight into its grid. 'scan' wins over 'reprice'
    if a universe somehow recorded both markers on the same UTC day (a
    full scan supersedes a same-night reprice-only mark). Only fills from
    whatever day this feature shipped forward - there's no back-dated
    history in pulse_counters for nights before bump_scan_calendar()
    existed, so an older day simply has no row for any universe. Never
    raises - returns {} on any read error, since this is a diagnostics
    grid, not load-bearing."""
    since = _day_n_ago(days - 1)
    out = {}
    try:
        with _conn() as conn:
            rows = conn.execute(
                "SELECT day, key FROM pulse_counters WHERE key LIKE 'scancal:%' "
                "AND day >= ?",
                (since,),
            ).fetchall()
        for day, key in rows:
            try:
                _, kind, universe = key.split(":", 2)
            except ValueError:
                continue
            day_map = out.setdefault(universe, {})
            if kind == "scan" or day not in day_map:
                day_map[day] = kind
        return out
    except Exception:
        return {}


def _acct_hash(email, day):
    # AUTH_COOKIE_SECRET is already a Railway-configured secret used
    # nowhere else this module can leak into - reusing it (rather than
    # inventing a second secret env var) keeps this to zero new required
    # config. Falls back to a fixed string in local dev only (no secret
    # configured there); production always has AUTH_COOKIE_SECRET set for
    # sign-in to work at all.
    secret = os.environ.get("AUTH_COOKIE_SECRET", "") or "sdd-pulse-fallback"
    raw = f"{email.strip().lower()}|{day}|{secret}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def record_signin(email):
    """One sign-in EVENT (bumps the 'signins' counter) plus this
    account's day-rotated hash (for the 'unique accounts' figure) - see
    module docstring for why the hash can never be linked across days or
    back to an email. Callers wrap this in try/except - see
    paywall_engine.restore_email_session(), the one call site, which
    already gates this behind its own once-per-session
    "_signup_recorded" flag, making this naturally rerun-safe (fires
    once per browser session, covering both the Google and email-code
    sign-in methods that flow through that same function).

    Part 53.3: also records this sign-in against the real per-account
    table (record_account_signin) - deliberately a SEPARATE connection/
    transaction and its own try/except below, not folded into the
    `with _conn()` block above, so a failure writing the new
    identifiable table can never roll back or block the two anonymous
    writes above. See module docstring ("PART 53.3 EXCEPTION...") for
    why that table is allowed to exist at all."""
    if not email:
        return
    day = _today()
    h = _acct_hash(email, day)
    with _conn() as conn:
        conn.execute(
            """INSERT INTO pulse_counters (day, key, count) VALUES (?, 'signins', 1)
               ON CONFLICT(day, key) DO UPDATE SET count = count + 1""",
            (day,),
        )
        conn.execute(
            "INSERT OR IGNORE INTO daily_signin_hashes (day, acct_hash) VALUES (?, ?)",
            (day, h),
        )
    try:
        record_account_signin(email)
    except Exception:
        pass


def record_account_signin(email):
    """UPSERT count+1 for (email, today) in signin_accounts - Part 53.3's
    real per-account daily counter. Called from record_signin() above, in
    its own isolated try/except, so it always fires on the same "one
    sign-in EVENT per browser session" trigger those anonymous counters
    use, with no separate guard flag needed. Not itself wrapped in
    try/except - record_signin() wraps this call, and any other caller
    must do the same, matching every other write in this module."""
    if not email:
        return
    day = _today()
    em = email.strip().lower()
    with _conn() as conn:
        conn.execute(
            """INSERT INTO signin_accounts (email, day, count) VALUES (?, ?, 1)
               ON CONFLICT(email, day) DO UPDATE SET count = count + excluded.count""",
            (em, day),
        )


def prune_old_signin_hashes(log=print):
    """Deletes signed-in-account hash rows older than PRUNE_AFTER_DAYS
    (90, per the instruction) - called from scheduler_engine's nightly
    volume-check job, alongside its own retention pruning, so this table
    never grows unbounded and no hash outlives the window any admin tile
    actually reads. Never raises."""
    cutoff = _day_n_ago(PRUNE_AFTER_DAYS)
    try:
        with _conn() as conn:
            cur = conn.execute("DELETE FROM daily_signin_hashes WHERE day < ?", (cutoff,))
            n = max(cur.rowcount, 0)
        if n:
            log(f"[admin_metrics_store] pruned {n} old signed-in-account hash row(s)")
        return n
    except Exception as e:
        log(f"[admin_metrics_store] prune failed: {e}")
        return 0


def _visitor_hash(ip, ua, day):
    """Day-rotated visitor hash for Admin Dashboard Analytics Commit 3
    (26 Sep 2026, revised same-day per owner follow-up) - the EXACT SAME
    construction as _acct_hash() above (sha256(value|day|secret), same
    AUTH_COOKIE_SECRET, same fallback), reused verbatim per the owner's
    own instruction ("reuse the exact pattern"), but hashing IP + UA
    TOGETHER rather than IP alone. Why: an IP is not an identity the way
    an email is - a household/office/carrier NAT collapses several real
    people behind one address (undercounting), while a mobile connection
    that rotates its address inflates one person into several
    (overcounting). Hashing IP+UA together is standard practice in
    privacy-preserving analytics for exactly this reason: it separates
    distinct devices sharing one address without making the record any
    MORE identifiable than IP alone would - the UA never appears
    anywhere except as an input to this one-way digest, is never itself
    stored, and (like the IP) cannot be recovered from the hash. This
    does NOT eliminate the NAT/rotation error - a shared address still
    undercounts distinct people behind the SAME device+browser
    combination, and IP rotation still overcounts across days for a
    hash that's day-scoped anyway - it narrows the specific NAT failure
    mode (multiple PEOPLE on one address, each with a different device)
    without adding any new identifiability. Whatever error remains is a
    property of this method, not a bug - see the eventual panel's own
    caption for how this is disclosed to the reader, not just to this
    docstring.

    Because `day` is baked into the hash input exactly as it is in
    _acct_hash(), the SAME (ip, ua) pair gets a DIFFERENT hash every
    day - two days' daily_visitor_hashes rows can never be joined into
    a per-visitor trail, and the salt (AUTH_COOKIE_SECRET) is never
    itself written anywhere this function's output ends up. See
    _acct_hash()'s own comment and the module docstring's privacy rule
    for the reasoning, unchanged here."""
    secret = os.environ.get("AUTH_COOKIE_SECRET", "") or "sdd-pulse-fallback"
    raw = f"{ip.strip()}|{ua.strip()}|{day}|{secret}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def record_visitor(ip, ua):
    """One request's day-rotated visitor hash (Commit 3), written
    immediately, synchronously - see _visitor_hash() above for the
    construction (IP + UA together, not IP alone - see that function's
    own docstring for why). NOT what server.py's request-serving
    middleware actually calls (that path uses the batched
    record_visitor_hashes() below instead, to keep per-request work off
    the hot disk-I/O path - see that function's own docstring for why).
    This single-row form exists for any lower-frequency caller that
    wants the exact same one-line-and-done shape record_signin() already
    has - e.g. a script, a one-off admin action, or a future low-volume
    call site - without needing to build a batch of one.

    INSERT OR IGNORE against the (day, visitor_hash) PRIMARY KEY means
    calling this any number of times for the SAME (ip, ua) pair on the
    SAME day writes exactly one row, ever - the hash-based
    de-duplication IS the "unique" in unique visitors; no separate
    per-visitor tracking structure is needed, mirroring exactly how
    record_signin()'s daily_signin_hashes insert already collapses
    repeat sign-ins into one row. Callers wrap this in try/except, same
    convention as every other write in this module."""
    if not ip or not ua:
        return
    day = _today()
    h = _visitor_hash(ip, ua, day)
    with _conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO daily_visitor_hashes (day, visitor_hash) VALUES (?, ?)",
            (day, h),
        )


def record_visitor_hashes(day_hash_pairs):
    """Batch counterpart to record_visitor() above - one connection, one
    transaction, many (day, visitor_hash) rows via executemany(), each
    still going through the same INSERT OR IGNORE de-duplication a
    single-row insert would. This is what server.py's middleware
    actually calls: it accumulates (day, hash) pairs in memory per
    request (a sha256 call plus a set.add() - no I/O) and flushes them
    here on the SAME periodic interval _pulse_flush_once() already uses
    for the "requests"/"req_class:*"/"page_views" pulse counters, via
    admin_metrics_store.bump_many() - so per-request work stays
    in-memory-only and this write, like every pulse-counter write, never
    happens on the request/response path itself. A deliberate
    adaptation of record_signin()'s otherwise-identical synchronous
    per-event pattern: sign-ins are rare enough that a write-per-event
    is fine there, but this hash is written on a much higher fraction of
    all traffic, so it gets the SAME batching bump_many() already gives
    the "requests" counter, not a new I/O shape. The hash CONSTRUCTION
    (_visitor_hash(), reused verbatim by the caller) and table shape are
    unchanged - only how often a connection gets opened differs.
    Callers wrap this in try/except, same convention as bump_many()."""
    pairs = list(day_hash_pairs)
    if not pairs:
        return
    with _conn() as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO daily_visitor_hashes (day, visitor_hash) VALUES (?, ?)",
            pairs,
        )


def prune_old_visitor_hashes(log=print):
    """Deletes visitor-hash rows older than PRUNE_AFTER_DAYS (90) - same
    retention and reasoning as prune_old_signin_hashes() above, applied
    to daily_visitor_hashes. Called from scheduler_engine's nightly
    volume-check job, same slot as every other prune here, so per-day
    hashes are actually discarded on rollover rather than merely
    described as such - see this project's own report for direct
    confirmation this call is wired in, not just documented. Never
    raises."""
    cutoff = _day_n_ago(PRUNE_AFTER_DAYS)
    try:
        with _conn() as conn:
            cur = conn.execute("DELETE FROM daily_visitor_hashes WHERE day < ?", (cutoff,))
            n = max(cur.rowcount, 0)
        if n:
            log(f"[admin_metrics_store] pruned {n} old visitor-hash row(s)")
        return n
    except Exception as e:
        log(f"[admin_metrics_store] prune failed: {e}")
        return 0


def unique_visitors_for_day(day=None):
    """COUNT(DISTINCT visitor_hash) for one UTC day (default: today) -
    the read-side counterpart to record_visitor() above, same query
    shape as pulse_7d()'s own "SELECT COUNT(DISTINCT acct_hash)..."
    for signed-in uniqueness. Called directly by visitor_panel_for_day()
    below (the Admin Dashboard's Visitor analytics panel) - kept as its
    own function rather than inlined there since it also has a
    demonstrable, testable read path of its own, independent of that
    panel. Never raises - returns 0 on any read error."""
    day = day or _today()
    try:
        with _conn() as conn:
            row = conn.execute(
                "SELECT COUNT(DISTINCT visitor_hash) FROM daily_visitor_hashes WHERE day = ?",
                (day,),
            ).fetchone()
            return row[0] if row else 0
    except Exception:
        return 0


def record_human_hashes(day_hash_pairs):
    """Batch write for Admin Dashboard Analytics Commit 4 (26 Sep 2026):
    persists (day, visitor_hash) rows for sessions server.py's
    asset-fetch heuristic has positively promoted to "human" this
    interval - same batched-flush treatment record_visitor_hashes()
    already gets, called from the exact same _pulse_flush_once() cycle,
    for the exact same reason (no synchronous disk I/O on the request
    path). A hash written here is ALWAYS a hash already written to
    daily_visitor_hashes too (server.py only ever promotes a hash it
    has already recorded as a plain visitor) - this table is a subset,
    never populated independently. INSERT OR IGNORE against the same
    (day, visitor_hash) PRIMARY KEY shape as every hash table here -
    calling this for a hash already promoted today is a safe no-op."""
    pairs = list(day_hash_pairs)
    if not pairs:
        return
    with _conn() as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO daily_human_hashes (day, visitor_hash) VALUES (?, ?)",
            pairs,
        )


def prune_old_human_hashes(log=print):
    """Deletes human-session hash rows older than PRUNE_AFTER_DAYS (90)
    - same retention and reasoning as prune_old_visitor_hashes() above,
    applied to daily_human_hashes. Called from scheduler_engine's
    nightly volume-check job, same slot as every other prune here.
    Never raises."""
    cutoff = _day_n_ago(PRUNE_AFTER_DAYS)
    try:
        with _conn() as conn:
            cur = conn.execute("DELETE FROM daily_human_hashes WHERE day < ?", (cutoff,))
            n = max(cur.rowcount, 0)
        if n:
            log(f"[admin_metrics_store] pruned {n} old human-session hash row(s)")
        return n
    except Exception as e:
        log(f"[admin_metrics_store] prune failed: {e}")
        return 0


def unique_human_sessions_for_day(day=None):
    """COUNT(DISTINCT visitor_hash) for one UTC day (default: today) in
    daily_human_hashes - the read-side counterpart to
    record_human_hashes() above, same query shape as
    unique_visitors_for_day(). Called directly by visitor_panel_for_day()
    below - see that function's own docstring for the panel this feeds.
    Never raises - returns 0 on any read error."""
    day = day or _today()
    try:
        with _conn() as conn:
            row = conn.execute(
                "SELECT COUNT(DISTINCT visitor_hash) FROM daily_human_hashes WHERE day = ?",
                (day,),
            ).fetchone()
            return row[0] if row else 0
    except Exception:
        return 0


# TASK 30 (Director-directed, 4 Nov 2026, Part B, test stage) -
# returning-visitor measurement. _visitor_hash() above (and the existing
# daily_visitor_hashes/unique_visitors_for_day figures it feeds) is
# DAY-rotated by design - the module docstring's "events, never people"
# rule and that function's own docstring explain why: two days' rows can
# never be joined into a trail. That is exactly why "did the same person
# come back" is unanswerable today (TASK 30's own finding). The
# functions below add a SEPARATE, independent hash rotated every 30
# days instead of every day, so the SAME (ip, ua) pair produces the
# SAME hash across a bounded ~30-day window (enough to answer "did this
# visitor come back") while still rotating (so it can never become a
# permanent, indefinite tracking identifier) - a deliberate privacy
# middle ground, still no raw IP/UA stored anywhere, same AUTH_COOKIE_
# SECRET source as every other hash in this module. This NEVER touches
# daily_visitor_hashes, daily_human_hashes, or any figure already read
# from them (unique_visitors_for_day(), visitor_panel_for_day(), etc.) -
# those are a completely separate table/code path, unchanged by this.

_ROTATION_EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc).date()


def _rotation_window_id(day):
    """Integer id of the ~30-day window `day` (a "YYYY-MM-DD" string)
    falls in, counting from a fixed epoch. Two days in the same window
    get the same id; a day 30+ apart always gets a different one - this
    IS the "rotation" in _visitor_hash_30d() below."""
    d = datetime.strptime(day, "%Y-%m-%d").date()
    return (d - _ROTATION_EPOCH).days // 30


def _visitor_hash_30d(ip, ua, day):
    """Like _visitor_hash() above (same secret source, same IP+UA-
    together reasoning - see that function's own docstring), but keyed
    on the 30-day rotation window instead of the calendar day, so the
    SAME (ip, ua) pair hashes to the SAME value for ~30 days, then to a
    a new, unrelated value. Never stores or logs the raw ip/ua - only
    this one-way digest is ever written anywhere."""
    secret = os.environ.get("AUTH_COOKIE_SECRET", "") or "sdd-pulse-fallback"
    window = _rotation_window_id(day)
    raw = f"{ip.strip()}|{ua.strip()}|{window}|{secret}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def record_visitor_hashes_30d(day_hash_pairs):
    """Batch write into visitor_hashes_30d - same INSERT OR IGNORE/
    executemany shape as record_visitor_hashes() above, called from the
    same server.py middleware flush, with the SAME already-computed ip/
    ua and the SAME owner-IP-exclusion gate that record_visitor_hashes()
    already uses - so OWNER_TRAFFIC_IPS traffic is excluded from this
    table too, for free, in addition to the independent ai_gate-based
    exclusion in record_owner_visitor_hash() below. Callers wrap this in
    try/except, same convention as every other batch write here."""
    pairs = list(day_hash_pairs)
    if not pairs:
        return
    with _conn() as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO visitor_hashes_30d (day, visitor_hash) VALUES (?, ?)",
            pairs,
        )


def prune_old_visitor_hashes_30d(log=print):
    """Deletes visitor_hashes_30d rows older than PRUNE_AFTER_DAYS (90) -
    same retention/reasoning as prune_old_visitor_hashes() above. Called
    from scheduler_engine's nightly volume-check job, same slot as every
    other prune here. Never raises."""
    cutoff = _day_n_ago(PRUNE_AFTER_DAYS)
    try:
        with _conn() as conn:
            cur = conn.execute("DELETE FROM visitor_hashes_30d WHERE day < ?", (cutoff,))
            n = max(cur.rowcount, 0)
        if n:
            log(f"[admin_metrics_store] pruned {n} old 30d-visitor-hash row(s)")
        return n
    except Exception as e:
        log(f"[admin_metrics_store] prune failed: {e}")
        return 0


def record_owner_visitor_hash(visitor_hash, day=None):
    """TASK 30 Part B2: records the signed-in owner's OWN 30-day hash,
    called from app.py (where ai_gate.is_owner() can actually be
    checked - server.py's middleware runs at the raw HTTP layer, before
    any Streamlit session/sign-in exists to check against, which is
    exactly why that layer only has the IP-based OWNER_TRAFFIC_IPS
    exclusion). This is independent of and in addition to that IP-based
    exclusion - it catches the owner on any OTHER device/network too,
    by identity rather than address. Writes ONLY the hash (never the
    raw ip/ua that produced it) into owner_visitor_hashes_30d; never
    deletes anything from visitor_hashes_30d itself - the exclusion is
    applied at read time, in returning_visitor_stats() below, not by
    mutating the raw counters. Never raises."""
    if not visitor_hash:
        return
    day = day or _today()
    try:
        with _conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO owner_visitor_hashes_30d (day, visitor_hash) VALUES (?, ?)",
                (day, visitor_hash),
            )
    except Exception:
        pass


def prune_old_owner_visitor_hashes_30d(log=print):
    """Deletes owner_visitor_hashes_30d rows older than PRUNE_AFTER_DAYS
    (90) - same retention/reasoning as every other prune here. Called
    from scheduler_engine's nightly volume-check job. Never raises."""
    cutoff = _day_n_ago(PRUNE_AFTER_DAYS)
    try:
        with _conn() as conn:
            cur = conn.execute("DELETE FROM owner_visitor_hashes_30d WHERE day < ?", (cutoff,))
            n = max(cur.rowcount, 0)
        if n:
            log(f"[admin_metrics_store] pruned {n} old owner-visitor-hash row(s)")
        return n
    except Exception as e:
        log(f"[admin_metrics_store] prune failed: {e}")
        return 0


def returning_visitor_stats():
    """TASK 30 Part B1/B2 - the Admin Dashboard's returning-visitor read.
    Reads visitor_hashes_30d (the 30-day-rotating hash above) and
    EXCLUDES any hash recorded in owner_visitor_hashes_30d (Part B2).
    Never touches daily_visitor_hashes/daily_human_hashes or any figure
    already read from them - a completely separate table/code path (see
    the block comment above this section, and B3).

    Returns {
      "unique_visitors_7d": int,
      "unique_visitors_30d": int,
      "returning_2plus_days": int,  # distinct hashes seen on 2+ distinct
                                     # days within the last 30 days
      "daily": [{"day": "YYYY-MM-DD", "new": int, "returning": int}, ...]
                                     # oldest -> newest, last 30 days;
                                     # "new" = this hash's earliest row
                                     # on record (bounded by the 90-day
                                     # prune retention) falls on that
                                     # day; "returning" = it had already
                                     # appeared on an earlier day
    }
    Never raises - returns an all-zero/empty shape on any read error."""
    empty = {
        "unique_visitors_7d": 0,
        "unique_visitors_30d": 0,
        "returning_2plus_days": 0,
        "daily": [],
    }
    try:
        cutoff7 = _day_n_ago(6)
        cutoff30 = _day_n_ago(29)
        with _conn() as conn:
            owner_hashes = {
                r[0]
                for r in conn.execute(
                    "SELECT DISTINCT visitor_hash FROM owner_visitor_hashes_30d"
                ).fetchall()
            }
            rows = conn.execute(
                "SELECT day, visitor_hash FROM visitor_hashes_30d WHERE day >= ?",
                (cutoff30,),
            ).fetchall()
            hashes_in_window = {h for _, h in rows if h not in owner_hashes}
            first_seen = {}
            if hashes_in_window:
                placeholders = ",".join("?" * len(hashes_in_window))
                for h, d in conn.execute(
                    f"SELECT visitor_hash, MIN(day) FROM visitor_hashes_30d "
                    f"WHERE visitor_hash IN ({placeholders}) GROUP BY visitor_hash",
                    tuple(hashes_in_window),
                ).fetchall():
                    first_seen[h] = d

        by_day = {}
        hashes_7d = set()
        hashes_30d = set()
        days_by_hash = {}
        for day, h in rows:
            if h in owner_hashes:
                continue
            hashes_30d.add(h)
            if day >= cutoff7:
                hashes_7d.add(h)
            days_by_hash.setdefault(h, set()).add(day)
            bucket = by_day.setdefault(day, {"new": set(), "returning": set()})
            if first_seen.get(h) == day:
                bucket["new"].add(h)
            else:
                bucket["returning"].add(h)

        returning_2plus = sum(1 for ds in days_by_hash.values() if len(ds) >= 2)

        daily = []
        d = datetime.strptime(cutoff30, "%Y-%m-%d").date()
        today_d = datetime.strptime(_today(), "%Y-%m-%d").date()
        while d <= today_d:
            key = d.strftime("%Y-%m-%d")
            bucket = by_day.get(key, {"new": set(), "returning": set()})
            daily.append(
                {"day": key, "new": len(bucket["new"]), "returning": len(bucket["returning"])}
            )
            d += timedelta(days=1)

        return {
            "unique_visitors_7d": len(hashes_7d),
            "unique_visitors_30d": len(hashes_30d),
            "returning_2plus_days": returning_2plus,
            "daily": daily,
        }
    except Exception:
        return empty


_REFERRER_BUCKETS_FOR_PANEL = ("x", "google", "reddit", "linkedin", "direct", "other")


def visitor_panel_for_day(day=None):
    """Everything the Admin Dashboard's "Visitor analytics" panel (Admin
    Dashboard Analytics Commits 1-6, 26 Sep 2026 - "the panel" the whole
    project's final deliverable) needs for one UTC day (default: today),
    in one call - same one-big-read-per-section shape pulse_7d() already
    uses for the SITE PULSE row, applied here instead of making the panel
    call five or six separate read functions per render.

    Returns:
      {
        "unique_visitors": int,       # unique_visitors_for_day() - Commit 3:
                                       # every hash seen today that isn't a
                                       # known_crawler/vuln_scanner request
                                       # (and, per Commit 6, isn't the owner's
                                       # own IP while OWNER_TRAFFIC_EXCLUDE is
                                       # on - that exclusion happens upstream,
                                       # in server.py's middleware, before a
                                       # hash is ever added to this table, so
                                       # this figure is ALREADY owner-excluded
                                       # by construction, not filtered here).
        "human_visitors": int,        # unique_human_sessions_for_day() -
                                       # Commit 4's positively-promoted subset
                                       # of the above (same owner-exclusion
                                       # applies, same reason).
        "req_class": {"known_crawler": int, "vuln_scanner": int,
                      "automated_unknown": int},   # Commit 1/2's per-request
                                       # classification tallies (raw request
                                       # counts, NOT deduplicated by hash -
                                       # these are hits, not visitors).
        "owner_requests": int,        # Commit 6's always-on tally of
                                       # requests from an IP in
                                       # OWNER_TRAFFIC_IPS - a raw REQUEST
                                       # count (see its own key's docstring
                                       # in server.py), not a session count;
                                       # there is no owner-session hash table
                                       # to count distinct owner sessions from,
                                       # by the same design that keeps the
                                       # owner's browsing out of the two
                                       # figures above.
        "referrer": {"x": int, "google": int, "reddit": int,
                     "linkedin": int, "direct": int, "other": int},
                                       # Commit 5's bucketed referrer tallies -
                                       # every request regardless of label,
                                       # per that commit's own documented
                                       # judgment call (not filtered to human
                                       # traffic here).
        "top_human_pages": [{"page": str, "count": int}, ...],
                                       # up to 10 rows, highest count first -
                                       # server.py's "human_page:<path>"
                                       # counter (see that key's own comment
                                       # for exactly when it's bumped: a page
                                       # view from a hash ALREADY promoted to
                                       # human as of that same request).
      }
    Never raises - returns an all-zero/empty version of the same shape on
    any read error, since this is a diagnostics panel, not a load-bearing
    one."""
    day = day or _today()
    empty = {
        "unique_visitors": 0,
        "human_visitors": 0,
        "req_class": {"known_crawler": 0, "vuln_scanner": 0, "automated_unknown": 0},
        "owner_requests": 0,
        "referrer": {b: 0 for b in _REFERRER_BUCKETS_FOR_PANEL},
        "top_human_pages": [],
    }
    try:
        out = {
            "unique_visitors": unique_visitors_for_day(day),
            "human_visitors": unique_human_sessions_for_day(day),
            "req_class": dict(empty["req_class"]),
            "owner_requests": 0,
            "referrer": dict(empty["referrer"]),
            "top_human_pages": [],
        }
        with _conn() as conn:
            for label in out["req_class"]:
                row = conn.execute(
                    "SELECT count FROM pulse_counters WHERE day = ? AND key = ?",
                    (day, f"req_class:{label}"),
                ).fetchone()
                out["req_class"][label] = row[0] if row else 0
            owner_row = conn.execute(
                "SELECT count FROM pulse_counters WHERE day = ? AND key = 'owner_requests'",
                (day,),
            ).fetchone()
            out["owner_requests"] = owner_row[0] if owner_row else 0
            for bucket in out["referrer"]:
                row = conn.execute(
                    "SELECT count FROM pulse_counters WHERE day = ? AND key = ?",
                    (day, f"referrer:{bucket}"),
                ).fetchone()
                out["referrer"][bucket] = row[0] if row else 0
            pages = conn.execute(
                "SELECT key, count FROM pulse_counters WHERE day = ? AND key LIKE 'human_page:%' "
                "ORDER BY count DESC LIMIT 10",
                (day,),
            ).fetchall()
            out["top_human_pages"] = [
                {"page": k[len("human_page:"):], "count": c} for k, c in pages
            ]
        return out
    except Exception:
        return empty


def prune_old_account_signins(log=print):
    """Deletes signin_accounts rows older than PRUNE_AFTER_DAYS (90) -
    same 90-day retention the module docstring's Part 53.3 exception
    promises for this table specifically. Called from scheduler_engine's
    nightly volume-check job, alongside prune_old_signin_hashes/
    prune_old_counters above. Never raises."""
    cutoff = _day_n_ago(PRUNE_AFTER_DAYS)
    try:
        with _conn() as conn:
            cur = conn.execute("DELETE FROM signin_accounts WHERE day < ?", (cutoff,))
            n = max(cur.rowcount, 0)
        if n:
            log(f"[admin_metrics_store] pruned {n} old signin_accounts row(s)")
        return n
    except Exception as e:
        log(f"[admin_metrics_store] prune failed: {e}")
        return 0


def prune_old_counters(log=print):
    """Deletes pulse_counters rows older than PRUNE_AFTER_DAYS (90) -
    the instruction's own "kept 90 days (prune on write; tiny rows)"
    rule, applied as a nightly sweep (same call site as
    prune_old_signin_hashes above) rather than a delete on every write,
    which would add cost to the hot request/tool-open/sign-in paths for
    no benefit - the retention window is the same either way. Never
    raises."""
    cutoff = _day_n_ago(PRUNE_AFTER_DAYS)
    try:
        with _conn() as conn:
            cur = conn.execute("DELETE FROM pulse_counters WHERE day < ?", (cutoff,))
            n = max(cur.rowcount, 0)
        if n:
            log(f"[admin_metrics_store] pruned {n} old pulse-counter row(s)")
        return n
    except Exception as e:
        log(f"[admin_metrics_store] prune failed: {e}")
        return 0


def _sum_since(conn, key, since_day):
    row = conn.execute(
        "SELECT COALESCE(SUM(count), 0) FROM pulse_counters WHERE key = ? AND day >= ?",
        (key, since_day),
    ).fetchone()
    return row[0] if row else 0


def _sum_between_or_none(conn, key, start_day, end_day_exclusive):
    """Like _sum_since's COALESCE'd sum, but returns None (not 0) when
    NO ROW AT ALL falls in this window - the dashboard's own "—" delta
    rule ("deltas render '-' when no prior-week data exists yet") needs
    to tell "this counter genuinely recorded zero that week" apart from
    "this counter didn't exist yet that week" (e.g. the very first weeks
    after Part 35 ships, when server.py's request middleware simply
    wasn't running yet to record anything for the PRIOR window) - a
    plain COALESCE(SUM(...),0) can't distinguish those two cases."""
    row = conn.execute(
        "SELECT SUM(count) FROM pulse_counters WHERE key = ? AND day >= ? AND day < ?",
        (key, start_day, end_day_exclusive),
    ).fetchone()
    return row[0] if row and row[0] is not None else None


def pulse_7d():
    """Everything the Admin Dashboard's SITE PULSE row + tool-opens/src
    cards need, in one call: this-7d vs previous-7d for each headline
    counter, the 7-day unique-signed-in-accounts count, ranked tool
    opens, and ranked src tags. Never raises - returns zeroed figures on
    any read error, since this is a diagnostics page, not a load-bearing
    one."""
    since7 = _day_n_ago(6)   # today + previous 6 days = 7 days inclusive
    prev_start = _day_n_ago(13)
    prev_end = since7  # exclusive
    empty = {
        "requests": {"current": 0, "previous": 0},
        "requests_5xx": {"current": 0, "previous": 0},
        "signins": {"current": 0, "previous": 0},
        "signins_unique": 0,
        "bill_checks_energy": 0,
        "bill_checks_insurance": 0,
        "tool_opens": {},
        "src_tags": {},
    }
    try:
        out = {}
        with _conn() as conn:
            for key in ("requests", "requests_5xx", "signins"):
                cur = _sum_since(conn, key, since7)
                prev = _sum_between_or_none(conn, key, prev_start, prev_end)
                out[key] = {"current": cur, "previous": prev}
            uniq = conn.execute(
                "SELECT COUNT(DISTINCT acct_hash) FROM daily_signin_hashes WHERE day >= ?",
                (since7,),
            ).fetchone()
            out["signins_unique"] = uniq[0] if uniq else 0
            out["bill_checks_energy"] = _sum_since(conn, "bill_check_energy", since7)
            out["bill_checks_insurance"] = _sum_since(conn, "bill_check_insurance", since7)
            out["tool_opens"] = {}
            for k, v in conn.execute(
                "SELECT key, SUM(count) FROM pulse_counters WHERE key LIKE 'tool_open:%' "
                "AND day >= ? GROUP BY key ORDER BY 2 DESC",
                (since7,),
            ).fetchall():
                out["tool_opens"][k[len("tool_open:"):]] = v
            out["src_tags"] = {}
            for k, v in conn.execute(
                "SELECT key, SUM(count) FROM pulse_counters WHERE key LIKE 'src:%' "
                "AND day >= ? GROUP BY key ORDER BY 2 DESC LIMIT 10",
                (since7,),
            ).fetchall():
                out["src_tags"][k[len("src:"):]] = v
        return out
    except Exception:
        return empty


def signins_by_account(limit=50):
    """([{'email','count_7d','last_seen'}, ...], total_accounts) - the
    Admin Dashboard's Sign-ins by account table (Part 53.3), sorted by
    count_7d desc and capped at `limit` (the caller renders a "+N more"
    caption from total_accounts - len(returned list)). Scoped to accounts
    with at least one sign-in in the last 7 days (matching the table's
    own "(7 days)" heading), so last_seen is always inside that same
    window - an account with zero sign-ins this week simply doesn't
    appear, it isn't shown with a stale last_seen from further back.
    Never raises - returns ([], 0) on any read error. See this module's
    own docstring for why this one table is allowed to read back a real
    email address."""
    since7 = _day_n_ago(6)
    try:
        with _conn() as conn:
            rows = conn.execute(
                "SELECT email, SUM(count), MAX(day) FROM signin_accounts "
                "WHERE day >= ? GROUP BY email ORDER BY 2 DESC",
                (since7,),
            ).fetchall()
        total = len(rows)
        out = [{"email": e, "count_7d": c, "last_seen": d} for e, c, d in rows[:limit]]
        return out, total
    except Exception:
        return [], 0


def record_job_result(job, result, detail="", duration_seconds=None):
    """result: 'ok' | 'warn' | 'error' | 'timeout' (URGENT Commit 3, 24
    Sep 2026 - a job that exceeded its hard per-job-type ceiling, see
    scheduler_engine._JOB_HARD_TIMEOUT_SECONDS). Called from scheduler_
    engine.py right after each nightly/weekly job finishes (see that
    module's _record_job wrapper). Callers wrap this in try/except - a
    metrics write must never take a real job down."""
    with _conn() as conn:
        conn.execute(
            """INSERT INTO job_status (job, last_run_at, result, detail, duration_seconds)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(job) DO UPDATE SET
                 last_run_at = excluded.last_run_at,
                 result = excluded.result,
                 detail = excluded.detail,
                 duration_seconds = excluded.duration_seconds""",
            (job, datetime.now(timezone.utc).isoformat(), result, detail or "",
             duration_seconds),
        )


def all_job_statuses():
    """[{'job','last_run_at','result','detail','duration_seconds'}, ...]
    ordered by job name - the Admin Dashboard's NIGHTLY JOBS table.
    Never raises - returns [] on any read error."""
    try:
        with _conn() as conn:
            rows = conn.execute(
                "SELECT job, last_run_at, result, detail, duration_seconds "
                "FROM job_status ORDER BY job"
            ).fetchall()
        return [
            {"job": r[0], "last_run_at": r[1], "result": r[2], "detail": r[3],
             "duration_seconds": r[4]}
            for r in rows
        ]
    except Exception:
        return []


def record_sub_step_result(step, status, detail="", count=None):
    """TASK 120 (Director-directed, 27 Dec 2026) PART A3 - same shape
    and same "a metrics write must never take a real job down" contract
    as record_job_result() above, for a sub-step that runs INSIDE a
    job (e.g. "support_levels"/"quality_on_sale"/"near_cutoff"/
    "asx_extension", all inside the "top100" job) rather than being its
    own _record_job()-wrapped job. `status`: 'ok' | 'error' (a sub-step
    has no 'warn'/'timeout' bucket of its own - it either produced a
    count or it didn't). Callers wrap this in try/except, same as every
    other admin_metrics_store writer."""
    with _conn() as conn:
        conn.execute(
            """INSERT INTO top100_substep_status (step, last_run_at, status, detail, count)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(step) DO UPDATE SET
                 last_run_at = excluded.last_run_at,
                 status = excluded.status,
                 detail = excluded.detail,
                 count = excluded.count""",
            (step, datetime.now(timezone.utc).isoformat(), status, detail or "", count),
        )


def all_sub_step_results():
    """[{'step','last_run_at','status','detail','count'}, ...] ordered
    by step name - PART A3's own addition to the NIGHTLY JOBS table.
    Never raises - returns [] on any read error."""
    try:
        with _conn() as conn:
            rows = conn.execute(
                "SELECT step, last_run_at, status, detail, count "
                "FROM top100_substep_status ORDER BY step"
            ).fetchall()
        return [
            {"step": r[0], "last_run_at": r[1], "status": r[2], "detail": r[3], "count": r[4]}
            for r in rows
        ]
    except Exception:
        return []
