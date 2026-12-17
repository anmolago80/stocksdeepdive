"""
financials_income_store.py

Commit 2 of instruction_financials_income_store_and_top200_guard.md
(4 Oct 2026, Director-directed). One small JSON file per ticker on the
volume, holding the WHOLE annual income statement (every row, every
period) for a financials-mode ticker - not just the net income row,
since fcf_valuation_engine._financials_base_and_series() also feeds the
same table to _oneoff_metric_series()/_detect_distorted_years() for the
distorted-year cross-check; a store holding only net income would
silently switch that check off.

The table is always stored in the SAME currency state fundamentals_data.
get_bundle()'s own "income" table is in after its statement-to-listing-
currency conversion (see that module's own _convert_statement_currency
call site) - `currency_converted` records whether that conversion was
actually applied before this entry was written.

Three ways an entry gets filled, in cost order (see each write site's
own comment for exactly where it lives):
  1. Free - nightly_scan.analyze_ticker_lite()'s existing Step 4 one-off
     check already fetched a full bundle (and therefore its income
     table) for this exact ticker tonight; write it, no new call.
  2. Free - fundamentals_data.peek_cached_bundle(ticker) already holds a
     yfinance-sourced income table no older than tonight's own cash-flow
     statement; write it, no new call.
  3. Paid - this module's own run_nightly_prepass(), a budgeted pre-pass
     scheduler_engine._run_nightly() runs once per night (inside the
     run's own lock, before the per-universe loop) over EVERY saved
     universe's financials-mode tickers, for whichever of ways 1/2 won't
     apply tonight (a ticker not otherwise touched, e.g. a weekly-cadence
     universe not due tonight).

With this commit alone NOTHING reads this store to value anything -
see this module's own save()/get() round trip and the per-universe
"[scan] financials income: N fetched, M from store, K budget-deferred"
log line (run_nightly_prepass()'s own) for what's actually exercised.
"""

import datetime
import json
import os
import tempfile

import fcf_valuation_engine
import fundamentals_data
import scan_store
import financials_classifier

# Director's own instruction, Commit 2: "a constant,
# FINANCIALS_INCOME_FETCH_BUDGET = 150, per nightly run in total (a
# manual 'Rescan now' run gets the same budget)." Counts PAID fetches
# only (way 3 above) - ways 1/2 are free and never count against it.
FINANCIALS_INCOME_FETCH_BUDGET = 150

_STORE_DIR_NAME = "financials_income"


def _data_dir():
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


def _store_dir():
    path = os.path.join(_data_dir(), _STORE_DIR_NAME)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    return path


def _safe_name(ticker):
    return "".join(c if (c.isalnum() or c in "._-") else "-" for c in (ticker or "").upper())


def _path(ticker):
    return os.path.join(_store_dir(), f"{_safe_name(ticker)}.json")


def _atomic_write(path, obj):
    """Same atomic-write pattern as fundamentals_data._write_cache() -
    tmp file + os.replace() so a crash mid-write never leaves a corrupt
    entry behind. Best-effort: a write failure just means this ticker
    stays exactly as it was (missing, or the previous entry)."""
    try:
        fd, tmp_path = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp_", suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump(obj, f)
        os.replace(tmp_path, path)
    except OSError:
        pass


def save(ticker, income_df, currency=None, source="yfinance", latest_cf_period=None,
         currency_converted=True, fetched_at=None, fx_decision=None):
    """Writes (or overwrites) this ticker's entry. `income_df` is stored
    via the SAME serialisation fundamentals_data.get_bundle()'s own cache
    uses (_df_to_json/_df_from_json), per this task's own requirement -
    one shared format, not a second copy of the same logic. A fresh
    save() always clears any prior `stale` flag - this IS the refresh
    landing (see refresh_if_newer()'s own docstring).

    fx_decision (TASK 97c, 12 Dec 2026, Director-directed): the
    verify_statement_currency() decision this entry's `income` was
    saved under ("convert"/"skip"/"convert_unverified"/
    "convert_ambiguous"), when the caller computed one - see
    _save_direct_fetch()'s own docstring. None (the default) for a
    caller that reused an already-resolved bundle without its own fresh
    check (same "fx_decision not available -> safe default" contract
    fcf_valuation_engine.dcf_intrinsic_value()'s own fx_decision
    parameter documents)."""
    if income_df is None or getattr(income_df, "empty", True):
        return
    payload = {
        "ticker": ticker,
        "income": fundamentals_data._df_to_json(income_df),
        "currency": currency,
        "currency_converted": bool(currency_converted),
        "fx_decision": fx_decision,
        "source": source,
        "latest_cf_period": latest_cf_period,
        "fetched_at": fetched_at or datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "stale": False,
    }
    _atomic_write(_path(ticker), payload)


def _recheck_skip_entry(ticker, obj, info):
    """TASK 103 item 4 (16 Dec 2026, Director-directed): a stored entry
    whose fx_decision is "skip" was decided under whatever rule was
    live at the time it was saved - possibly the OLD band-only rule,
    which could be one of the near-1-fx false-positive shapes TASK
    103's fractional-evidence gate now catches (FRES.L/ATG.L/HOC.L/
    RPI.L/VOF.L/RYM.AX/VUL.AX-shaped). Re-verifies against the CURRENT
    rule here, at first use, with the caller's live `info` for
    financialCurrency/currency/totalRevenue - no new Yahoo fetch,
    since a "skip" entry's own stored `income` is already the raw
    (unconverted) statement fcf_valuation_engine.verify_statement_
    currency() needs as input.

    Three outcomes:
      - still "skip" under the current rule (this naturally covers
        VALE/TSM/JD-shaped entries too, whose fx sits outside the
        near-1 band the new rule gates on - no special-casing needed,
        the band-exemption clause in verify_statement_currency() is
        unconditional) -> entry is fine as-is, returned unchanged.
      - no longer "skip" (now "convert" or "convert_ambiguous") -> the
        stored raw income table was never actually converted (that's
        what "skip" meant) - converts it now via fundamentals_data.
        _convert_statement_currency() and re-saves under the new
        decision, so this is a ONE-TIME re-conversion per ticker, not
        a re-check on every call (the re-saved entry's own fx_decision
        is no longer "skip", so get() won't re-check it again).
      - `info` lacks a usable currency pair at all -> "do not value
        from that entry" - returns None rather than risk serving an
        unverifiable decision.
      - both currencies ARE known but `info` lacks totalRevenue (TASK
        103 Director review fix, 16 Dec 2026): totalRevenue going
        missing on this one call must never throw away a correct
        far-from-1 skip (VALE-shaped) - the band exemption needs only
        the fx rate itself, no revenue evidence. fx_rate(fin_ccy,
        listing_ccy) outside [_FX_SKIP_BAND_LOW, _FX_SKIP_BAND_HIGH] ->
        keep the entry unchanged (the band exemption is unconditional
        either way). fx inside that band, or unavailable at all -> same
        "do not value from an unverifiable entry" as above - a near-1
        skip genuinely needs re-evidencing, and can't be told apart
        from a false positive without it."""
    fin_ccy = ((info.get("financialCurrency") or info.get("currency") or "")).upper()
    listing_ccy = (info.get("currency") or "").upper()
    if not fin_ccy or not listing_ccy:
        return None
    if not info.get("totalRevenue"):
        _fx, _ = fcf_valuation_engine.fx_rate(fin_ccy, listing_ccy, log=None)
        if _fx and _fx > 0 and not (
            fcf_valuation_engine._FX_SKIP_BAND_LOW <= _fx <= fcf_valuation_engine._FX_SKIP_BAND_HIGH
        ):
            return obj
        return None
    income_df = obj.get("income")
    recheck = fcf_valuation_engine.verify_statement_currency(
        ticker, info, income_df, fin_ccy, listing_ccy
    )
    if recheck["decision"] == "skip":
        return obj
    if fin_ccy != listing_ccy:
        converted, converted_ok = fundamentals_data._convert_statement_currency(
            income_df, fin_ccy, listing_ccy
        )
    else:
        converted, converted_ok = income_df, True
    save(ticker, converted, currency=listing_ccy, source=obj.get("source"),
         currency_converted=converted_ok, fx_decision=recheck["decision"],
         latest_cf_period=obj.get("latest_cf_period"))
    return get(ticker)


def get(ticker, info=None):
    """Returns the stored entry (income_df reconstructed as a DataFrame)
    or None if there's no entry at all, or it's corrupt. Never raises.

    TASK 103 item 4 (16 Dec 2026, Director-directed): `info` (optional,
    default None - every pre-existing call site is unaffected) lets a
    caller holding a FRESH `info` lazily re-verify a stored "skip"
    decision against the CURRENT currency rule before this entry is
    used to value anything - see _recheck_skip_entry()'s own docstring
    for the three outcomes. An entry that isn't "skip" (or a "skip"
    entry the current rule still confirms) is returned exactly as
    read, `info` or not."""
    path = _path(ticker)
    try:
        if not os.path.exists(path):
            return None
        with open(path) as f:
            obj = json.load(f)
        obj["income"] = fundamentals_data._df_from_json(obj.get("income"))
    except Exception:
        return None
    if info is not None and obj.get("fx_decision") == "skip":
        return _recheck_skip_entry(ticker, obj, info)
    return obj


def mark_stale(ticker):
    """Flags an EXISTING entry stale in place, without touching its data
    - "a stale series is still used until its refresh lands" (this
    task's own rule). No-op (returns False) when there's no entry to
    flag at all; a ticker with no entry is "missing", not "stale"."""
    path = _path(ticker)
    try:
        if not os.path.exists(path):
            return False
        with open(path) as f:
            obj = json.load(f)
        if not obj.get("stale"):
            obj["stale"] = True
            _atomic_write(path, obj)
        return True
    except Exception:
        return False


def latest_statement_period(df):
    """The latest period-end column label on a yfinance-shaped
    statement DataFrame (income, cashflow, ...) - columns are most-
    recent-first, the same convention every caller in this codebase
    already uses (e.g. nightly_scan.py's own cashflow_df.columns[0]
    derivation). None for a None/empty frame, or if the columns can't
    be read.

    Shared helper (Addendum 2 item 6, 5 Oct 2026, Director-directed)
    so refresh_if_newer() below, run_nightly_prepass()'s own Way 2
    acceptance gate, and financials_dry_run.py's new "latest period"
    display column all read the identical notion of "latest period"
    directly off a statement's own data, rather than a separately
    recorded field that may or may not have been set."""
    if df is None or getattr(df, "empty", True):
        return None
    try:
        return str(df.columns[0])
    except Exception:
        return None


def refresh_if_newer(ticker, latest_cf_period):
    """Called from the main per-ticker scan loop, which has a FRESH
    cash-flow statement in hand tonight: flags this ticker's stored
    entry stale when the latest period end IN ITS OWN STORED INCOME
    TABLE is older than `latest_cf_period` (Addendum 2 item 6, 5 Oct
    2026, Director-directed) - picked up by run_nightly_prepass() as a
    priority-1 candidate on a FUTURE night ("at most one refresh
    attempt per ticker per night" holds because there is only one
    pre-pass per night and it already ran before this loop started
    tonight). A no-op when there's nothing to compare (no latest_cf_
    period given, no existing entry, or its income table is empty/
    unreadable).

    Deliberately does NOT read the entry's own `latest_cf_period`
    field any more (that field is still recorded by save(), but is no
    longer load-bearing for staleness) - item 4's own finding was that
    run_nightly_prepass()'s Way 2 fill never set it, so every entry
    saved that way (229 of 229 live entries as of 4-5 Oct 2026) could
    never be marked stale under the old field-comparison rule,
    however old its income table got. Comparing the table's OWN
    latest period instead makes staleness detection independent of
    how (or whether) an entry recorded that field, and automatically
    covers every existing entry - no migration step, since the fix is
    in how staleness is CHECKED, not in what's stored."""
    if not latest_cf_period:
        return
    existing = get(ticker)
    if existing is None:
        return
    stored_latest = latest_statement_period(existing.get("income"))
    if stored_latest and str(latest_cf_period) > str(stored_latest):
        mark_stale(ticker)


def is_stale_or_missing(ticker):
    """True when this ticker has no entry at all, or its entry is
    flagged stale - the "worth trying ways 1/2/3 for" test every write
    site (the main loop's free writes, and run_nightly_prepass()'s own
    candidate loop) checks before doing any work."""
    entry = get(ticker)
    return entry is None or bool(entry.get("stale"))


def _attempt_path(ticker):
    return os.path.join(_store_dir(), f"{_safe_name(ticker)}.deepdive_attempt.json")


def record_deep_dive_attempt(ticker, success, attempted_at=None):
    """Commit 4 of instruction_financials_income_store_and_top200_
    guard.md (4 Oct 2026, Director-directed): records a Deep Dive on-
    view fetch attempt - success OR failure - in a file SEPARATE from
    the income entry itself (a failed attempt has no income table to
    hold this timestamp in). "Deep Dive pages and /api/v1/deep-dive/
    {ticker} are hit by crawlers; without this limit every crawler
    visit to a financial with no stored table would cost a Yahoo
    call" - see deep_dive_attempted_recently()."""
    _atomic_write(_attempt_path(ticker), {
        "ticker": ticker, "success": bool(success),
        "attempted_at": attempted_at or datetime.datetime.now(datetime.timezone.utc).isoformat(),
    })


def deep_dive_attempted_recently(ticker, within_hours=24):
    """True when record_deep_dive_attempt() ran for this ticker less
    than `within_hours` ago, success or failure alike - "at most one
    [on-view] attempt per ticker per 24 hours" (this task's own rule).
    False (never blocks) on any missing/corrupt/malformed record -
    same fail-open philosophy as the rest of this module."""
    path = _attempt_path(ticker)
    try:
        if not os.path.exists(path):
            return False
        with open(path) as f:
            obj = json.load(f)
        attempted_at = obj.get("attempted_at")
        if not attempted_at:
            return False
        age = (datetime.datetime.now(datetime.timezone.utc)
               - datetime.datetime.fromisoformat(attempted_at)).total_seconds()
        return 0 <= age < within_hours * 3600
    except Exception:
        return False


def last_deep_dive_attempt(ticker):
    """Commit 5 of instruction_financials_income_store_and_top200_
    guard.md (4 Oct 2026, Director-directed): financials_dry_run.py's
    own read of record_deep_dive_attempt()'s last recorded attempt
    (success or failure) for this ticker, regardless of age - used
    only to tell a dry-run "fetch_failed" status apart from
    "awaiting_income_fetch" (no attempt recorded at all, or the only
    one recorded succeeded). Returns the stored dict ({"ticker",
    "success", "attempted_at"}) or None if there's no record. Never
    raises."""
    path = _attempt_path(ticker)
    try:
        if not os.path.exists(path):
            return None
        with open(path) as f:
            return json.load(f)
    except Exception:
        return None


def _save_direct_fetch(ticker, income_df, bundle, source):
    """Shared by run_nightly_prepass()'s way 3 and fetch_for_deep_dive():
    converts a RAW (statement-currency) direct yfinance fetch to
    listing currency using whatever fundamentals bundle already
    happens to be cached for this ticker (even a stale one - only its
    `info`'s currency fields are read, and a currency code essentially
    never changes), then saves. A ticker with no cached bundle at all
    is stored UNCONVERTED (currency_converted=False, source suffixed
    "_unconverted") - self-heals the next time this ticker is normally
    scanned (way 1, which always has a fresh `info` fetch).

    Audit fix C3 / Fable finding V3 (10 Oct 2026, instruction_combined_
    10oct.md PART C): returns whichever frame was actually saved
    (`converted`, or the original `income_df` on the unconverted
    branch) - see fetch_for_deep_dive()'s own comment for the caller
    that needs this instead of its own raw `income_df`. run_nightly_
    prepass()'s own call site ignores the return value, unaffected.

    TASK 40 item 5 (Director-directed, 8 Nov 2026, ELS.AX live case):
    fundamentals_data._convert_statement_currency() now returns
    (df, ok) - see that function's own docstring for why "ok" matters
    (the same silently-swallowed-exception/unresolved-rate class of
    bug this task fixed in fundamentals_data.get_bundle()'s own call
    site). currency_converted is now only ever recorded True when the
    conversion actually succeeded, same honesty fix applied there -
    a store entry this function itself marked "converted" must never
    disagree with what its own income table actually holds.

    TASK 97b (Director-directed, owner-approved, 10 Dec 2026): this is
    the 5th site that used to gate a statement conversion on bare
    fin_ccy != listing_ccy alone - the exact VALE-shaped bug TASK 97
    fixed at the other four (fundamentals_data.get_bundle(), auto_
    compounder_engine._run_dcf()/_run_canonical_dcf()'s manual_fcf
    blocks, fcf_valuation_engine.dcf_intrinsic_value()). Now calls
    fcf_valuation_engine.verify_statement_currency() first, on the RAW
    `income_df` (before any conversion ever touches it, same rule every
    other site follows) - a "skip" decision (statements already in
    listing currency despite a misleading financialCurrency) stores
    `income_df` completely unconverted, currency_converted=True (it's
    already correct, not merely "not converted"); every other decision
    converts exactly as before."""
    info = (bundle or {}).get("info") or {}
    fin_ccy = (info.get("financialCurrency") or info.get("currency") or "").upper()
    listing_ccy = (info.get("currency") or "").upper()
    fx_check_result = None
    if fin_ccy and listing_ccy and fin_ccy != listing_ccy:
        fx_check_result = fcf_valuation_engine.verify_statement_currency(
            ticker, info, income_df, fin_ccy, listing_ccy
        )
    if fx_check_result is not None and fx_check_result["decision"] == "skip":
        save(ticker, income_df, currency=listing_ccy, source=source, currency_converted=True,
             fx_decision="skip")
        return income_df
    if fin_ccy and listing_ccy:
        if fin_ccy != listing_ccy:
            converted, converted_ok = fundamentals_data._convert_statement_currency(
                income_df, fin_ccy, listing_ccy
            )
        else:
            converted, converted_ok = income_df, True
        save(ticker, converted, currency=listing_ccy, source=source, currency_converted=converted_ok,
             fx_decision=(fx_check_result["decision"] if fx_check_result is not None else None))
        return converted
    save(ticker, income_df, currency=None, source=f"{source}_unconverted",
         currency_converted=False)
    return income_df


def fetch_for_deep_dive(ticker):
    """Commit 4's own Deep Dive on-view fetch - ONE ticker, ONE call
    (yf.Ticker(ticker).income_stmt, never the whole get_bundle()),
    distinct from run_nightly_prepass()'s budgeted/circuit-broken batch
    fetch (way 3): a single Deep Dive view never needs that machinery,
    only record_deep_dive_attempt()'s 24h limit. Writes the entry on
    success (currency-resolved via _save_direct_fetch(), above);
    records the attempt either way. Returns the income DataFrame on
    success, None on failure - never raises.

    Audit fix C3 / Fable finding V3 (10 Oct 2026, instruction_combined_
    10oct.md PART C): this used to return the RAW, unconverted
    `income_df` it fetched directly, while _save_direct_fetch() saved
    a CONVERTED copy to the store - deep_dive_engine.py's own caller
    reads income_df_currency_converted straight off that store entry
    (get(ticker)["currency_converted"]) and threads it into dcf_
    intrinsic_value(), which then correctly skips re-converting... a
    frame that, in fact, was NEVER converted at all (the raw one this
    function handed back). The opposite of C1's double-conversion bug:
    a conversion silently skipped entirely. Now returns whichever
    frame _save_direct_fetch() actually saved - the same object the
    store entry's own currency_converted flag describes, so the two
    can never disagree again."""
    import yfinance as yf

    try:
        income_df = yf.Ticker(ticker).income_stmt
    except Exception:
        income_df = None
    success = income_df is not None and not income_df.empty
    record_deep_dive_attempt(ticker, success)
    if not success:
        return None
    bundle = fundamentals_data.peek_cached_bundle(ticker)
    return _save_direct_fetch(ticker, income_df, bundle, source="yfinance_deepdive")


# ======================================================================
# Candidate selection + the paid pre-pass (way 3).
# ======================================================================

def _candidate_rows(due_universes):
    """Every (ticker, universe, Long Score, due-tonight?, private?) row
    across EVERY saved universe (not only tonight's due ones - a weekly-
    cadence universe would otherwise take weeks to fill) whose "Moat
    Mode" is "financials" - moat_engine.compute_moat() sets that field
    from this exact same financials_classifier.is_financials() decision
    (see that module's own docstring on why the two valuation paths
    share one classifier), so this is precisely "tickers financials_
    classifier.is_financials() would say yes to today", read entirely
    from data already on disk - zero new calls."""
    due_set = set(due_universes or [])
    rows = []
    for universe in scan_store.list_saved_universes(include_private=True):
        payload = scan_store.load_scan_raw(universe, allow_private=True)
        if not payload:
            continue
        is_priv = scan_store.is_private_universe(universe)
        is_due = universe in due_set
        for row in payload.get("rows", []):
            ticker = (row.get("Ticker") or "").strip()
            if not ticker or row.get("Moat Mode") != "financials":
                continue
            rows.append({
                "ticker": ticker, "universe": universe,
                "score": row.get("Long Score") or 0,
                "is_due": is_due, "is_private": is_priv,
            })
    return rows


def _priority_group(entry, stale_tickers):
    """Director's own ordering: (1) stale series; (2) no series, PUBLIC,
    due tonight; (3) no series, other PUBLIC; (4) private. Lower number
    = higher priority."""
    if entry["ticker"] in stale_tickers:
        return 0
    if entry["is_private"]:
        return 3
    return 1 if entry["is_due"] else 2


def select_candidates(due_universes):
    """Returns (ticker_list, universes_by_ticker) - ticker_list is every
    distinct financials-mode ticker across every saved universe, ordered
    by the priority groups above and, within a group, by Long Score
    descending (Director's own "highest first" rule - this app's own
    overall ranking score; there is no separate field literally named
    "Value Score" in a saved scan row). A ticker in several universes
    (e.g. a dual-listed name, or one in both a weekly and a daily
    universe) is fetched once - the entry with the HIGHEST Long Score
    decides its priority/sort position. universes_by_ticker maps each
    ticker to the set of universes it appears in, for the per-universe
    log line in run_nightly_prepass()."""
    rows = _candidate_rows(due_universes)
    universes_by_ticker = {}
    best_by_ticker = {}
    stale_tickers = set()
    for row in rows:
        universes_by_ticker.setdefault(row["ticker"], set()).add(row["universe"])
        if row["ticker"] not in stale_tickers:
            existing_entry = get(row["ticker"])
            if existing_entry is not None and existing_entry.get("stale"):
                stale_tickers.add(row["ticker"])
        prev = best_by_ticker.get(row["ticker"])
        if prev is None or row["score"] > prev["score"]:
            best_by_ticker[row["ticker"]] = row
    ordered = sorted(
        best_by_ticker.values(),
        key=lambda e: (_priority_group(e, stale_tickers), -e["score"]),
    )
    return [e["ticker"] for e in ordered], universes_by_ticker


def run_nightly_prepass(due_universes, log=print, budget=None):
    """The paid pre-pass (way 3) - run ONCE per nightly run (a manual
    "Rescan now" gets the same budget, per this task's own rule), inside
    the caller's own job lock, BEFORE the per-universe scan loop (see
    scheduler_engine._run_nightly()'s own call site and its comment on
    why: so the SAME night's scan can already compute shadow values -
    deferred to a later commit, but this ordering is what makes that
    possible without a second pass over every universe).

    For every candidate (select_candidates(), above) already holding a
    FRESH entry: counts as "from store", no work. Otherwise tries way 2
    (fundamentals_data.peek_cached_bundle() - free) before spending any
    of `budget` on way 3 (a direct yf.Ticker(t).income_stmt fetch,
    through nightly_scan's own _yf_call_with_retry()/crumb-reset
    machinery - imported locally here, not at module level, since
    nightly_scan imports THIS module at its own top level for ways 1/2
    and a module-level import here would be circular).

    Currency: way 3's raw fetch is converted to listing currency using
    whatever fundamentals bundle already happens to be cached for this
    ticker (even a STALE one - only its `info`'s currency fields are
    used, and a currency code essentially never changes) - zero extra
    network calls. A ticker with NO cached bundle at all (never seen by
    the Compounder View) is stored UNCONVERTED, source="yfinance_direct_
    unconverted", currency_converted=False - self-heals the next time
    this ticker is normally scanned (way 1, which always has a fresh
    `info` fetch and so a known currency) on its own due night.

    Circuit breaker: stops spending the paid budget (not the free ways)
    after RATE_LIMIT_CONSECUTIVE_ABORT_THRESHOLD consecutive rate-
    limited failures - same constant and meaning as nightly_scan's own
    per-universe breaker, reused rather than re-invented.

    Logs one line per universe in `due_universes`:
    "[scan] financials income: N fetched, M from store, K budget-deferred"
    (counting a ticker once for every universe it appears in - the
    Director's own exact wording, "per universe").

    Returns {"fetched": int, "from_store": int, "budget_deferred": int,
    "breaker_tripped": bool}."""
    import yfinance as yf
    import nightly_scan

    budget = FINANCIALS_INCOME_FETCH_BUDGET if budget is None else budget
    candidates, universes_by_ticker = select_candidates(due_universes)

    outcome_by_ticker = {}
    fetched = from_store = budget_deferred = 0
    consecutive_rate_limited = 0
    breaker_tripped = False

    for ticker in candidates:
        if not is_stale_or_missing(ticker):
            outcome_by_ticker[ticker] = "from_store"
            from_store += 1
            continue

        # Way 2 (free): a cached bundle may already have a usable table.
        bundle = fundamentals_data.peek_cached_bundle(ticker)
        if bundle is not None:
            cached_income = bundle.get("income")
            cached_meta = bundle.get("meta") or {}
            if (cached_income is not None and not cached_income.empty
                    and cached_meta.get("source") == "yfinance"):
                # Addendum 2 item 6 (5 Oct 2026, Director-directed):
                # don't accept a cached income table that's already
                # known, right here, to be older than this SAME cached
                # bundle's own cash-flow statement - that would just
                # save an already-stale entry outright. When the
                # bundle's cashflow is missing/empty (not known at
                # pre-pass time - no fresh cash-flow statement is
                # fetched here at all, only whatever's already
                # cached), accept the income table anyway and let
                # refresh_if_newer()'s own check at scan time catch it
                # later if it turns out to be wrong.
                _cached_cf_latest = latest_statement_period(bundle.get("cashflow"))
                _cached_income_latest = latest_statement_period(cached_income)
                _known_stale = (
                    _cached_cf_latest is not None and _cached_income_latest is not None
                    and str(_cached_income_latest) < str(_cached_cf_latest)
                )
                if not _known_stale:
                    save(ticker, cached_income, currency=(bundle.get("info") or {}).get("currency"),
                         source="yfinance_bundle_cached", currency_converted=True,
                         # TASK 97c (12 Dec 2026, Director-directed): the
                         # SAME bundle's own raw-statement decision -
                         # this cached income table was converted (or
                         # left raw) by get_bundle() under that exact
                         # decision, so it's the correct one to store
                         # alongside it.
                         fx_decision=((bundle.get("meta") or {}).get("fx_check") or {}).get("decision"))
                    outcome_by_ticker[ticker] = "from_store"
                    from_store += 1
                    continue

        if breaker_tripped or fetched >= budget:
            outcome_by_ticker[ticker] = "budget_deferred"
            budget_deferred += 1
            continue

        rate_limited_out = [False]
        income_df = nightly_scan._yf_call_with_retry(
            lambda: yf.Ticker(ticker).income_stmt, log, ticker,
            "financials income store fetch", rate_limited_out=rate_limited_out,
        )
        if income_df is None or income_df.empty:
            # Fetch failure leaves the store untouched (no entry written,
            # no existing entry touched) - counted as deferred, not fetched.
            outcome_by_ticker[ticker] = "budget_deferred"
            budget_deferred += 1
            if rate_limited_out[0]:
                consecutive_rate_limited += 1
                if consecutive_rate_limited >= nightly_scan.RATE_LIMIT_CONSECUTIVE_ABORT_THRESHOLD:
                    log("[scan] financials income: circuit breaker tripped "
                        f"({consecutive_rate_limited} consecutive rate-limited fetches) - "
                        "stopping fetches for tonight")
                    breaker_tripped = True
            else:
                consecutive_rate_limited = 0
            continue

        consecutive_rate_limited = 0
        _save_direct_fetch(ticker, income_df, bundle, source="yfinance_direct")
        outcome_by_ticker[ticker] = "fetched"
        fetched += 1

    for universe in (due_universes or []):
        tickers_here = [t for t, unis in universes_by_ticker.items() if universe in unis]
        n = sum(1 for t in tickers_here if outcome_by_ticker.get(t) == "fetched")
        m = sum(1 for t in tickers_here if outcome_by_ticker.get(t) == "from_store")
        k = sum(1 for t in tickers_here if outcome_by_ticker.get(t) == "budget_deferred")
        log(f"[scan] financials income: {n} fetched, {m} from store, {k} budget-deferred")

    return {"fetched": fetched, "from_store": from_store,
            "budget_deferred": budget_deferred, "breaker_tripped": breaker_tripped}
