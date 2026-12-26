"""
temp_setback_engine.py

TASK 108B (Director-directed) - Step 0 (who is assessed) and Step 1 (the
six temporary_setback.py checks) for the "Temporary setback" tab/card box.
Pure/engine-level - no Streamlit import, so the nightly scheduler job can
run it with no UI dependency, same split as industries_engine.py/
industries_job.py.

WHO IS ASSESSED (the Director's own exact rule): every company shown on
ANY tab of the Top 200 page - built from the SAME saved data each tab
renders from, never a copy of a tab's own selection rules:
  - "top_200"        - top100_store.current_pool() + current_asx_
                        extension() - covers Mixed/Australia/USA/Foreign
                        US-listed/every per-market tab/Full 200, which
                        are all views over this one same list, never a
                        distinct membership of their own.
  - "quality_on_sale" - top100_engine.quality_on_sale_candidates()
                        ["candidates"] - can include tickers OUTSIDE the
                        pool (the full eligible universe).
  - "near_cutoff"    - top100_engine.near_cutoff_candidates()
                        ["candidates"] - by definition non-members of
                        the pool.
  - "rising_stars"   - rising_stars_store.get_saved_run()["rows"] - its
                        own separate, already-capped-at-20 universe.
  - "not_rated"      - added alongside whichever tab(s) above apply,
                        for a company with no AI score anywhere today
                        (score_row/research_score None on every
                        appearance) - the Director's own "or 'not
                        rated'" alternative to naming a tab.
Risk vs reward is deliberately NOT a separate source here - DRAFT
interpretation (flagged for Director review, same precedent as every
other draft decision in this codebase): that tab has no per-company
CARD at all (a scatter chart only, see top100_render._render_risk_
reward_tab()), and every ticker it plots is already a member of
"top_200" above (top100_engine.risk_reward_points() takes the exact
same `enriched`/current_pool() rows every other main tab reads) - so it
never introduces a ticker this union would otherwise miss, and there is
no card to attach a "which tab" label to on that tab specifically.

Duplicate dedup: every one of the four source lists above is built on
top100_engine._build_best_by_ticker()'s own already-deduped-by-share-
class/cross-listing eligible set (see that function's own dedupe pass,
run once upstream of every one of these four callers) - so the SAME
canonical ticker wins consistently across all four, and a plain union-
by-ticker here never needs to re-run that dedupe a second time.
"""
import datetime

import rising_stars_store
import temp_setback_store
import temporary_setback
import top100_engine
import top100_store


def _pool_and_extension_rows():
    return top100_store.current_pool() + top100_store.current_asx_extension()


def _cyclical_high_exposure_tickers(log=print):
    """TASK 116 (Director-directed, 26 Dec 2026, item 1's own last
    sentence: "Cyclical companies are NEVER assessed by Temporary
    setback - remove them from its universe"). Computed LIVE (not from
    cyclical_gems_store's own saved Step 0 snapshot) so this exclusion
    is correct from the very first night this code deploys, with no
    dependency on Cyclical gems' own nightly job having already run
    once tonight/ever - see cyclical_gems_engine.build_high_exposure_
    tickers()'s own docstring for what this actually computes (one
    commodities_engine.resolve_exposure() call per configured
    commodity - the SAME cost assessed_universe() already pays calling
    quality_on_sale_candidates()/near_cutoff_candidates() above).
    Never raises - a failure here is logged and treated as "nothing is
    cyclical today" (fails OPEN, not closed): a bug in Cyclical gems'
    own code must never be able to silently blank out Temporary
    setback's whole universe."""
    try:
        import cyclical_gems_engine
        return cyclical_gems_engine.build_high_exposure_tickers(log=log)
    except Exception as e:
        log(f"[temp_setback] cyclical-exclusion high-exposure lookup failed (excluding nothing): {e}")
        return set()


def assessed_universe(log=print):
    """{ticker: {"company_name", "source_tabs": set(...)}} - the full
    Step 0 union, built straight from the same four saved-data sources
    every Top 200 page tab itself reads (see this module's own
    docstring). Never raises - any one source failing is logged and
    simply contributes nothing, so a bug in one candidate list can
    never blank out the other three.

    TASK 116 (Director-directed, 26 Dec 2026): a ticker cyclical_gems_
    engine.is_cyclical_ticker() says is cyclical (metals & mining, oil &
    gas, chemicals, agricultural inputs, building materials, lumber,
    marine shipping, trucking, railroads, integrated freight &
    logistics, airlines, OR rated "high" on some commodity exposure -
    see cyclical_gems_config.py's own module docstring for the exact
    rule) is NEVER added here at all - it is assessed by Cyclical gems
    instead, a separate pipeline with its own, different six checks.
    This is the Director's own named, single exclusion point (item 1's
    last sentence) - never a second one anywhere else in this file."""
    try:
        import cyclical_gems_engine
    except Exception as e:
        log(f"[temp_setback] cyclical_gems_engine import failed (excluding nothing): {e}")
        cyclical_gems_engine = None
    high_exposure = _cyclical_high_exposure_tickers(log=log)
    out = {}

    def _is_cyclical(ticker):
        if cyclical_gems_engine is None:
            return False
        try:
            return cyclical_gems_engine.is_cyclical_ticker(ticker, high_exposure_tickers=high_exposure, log=log)
        except Exception as e:
            log(f"[temp_setback] is_cyclical_ticker({ticker}) failed (treating as not cyclical): {e}")
            return False

    def _add(ticker, company_name, tab, not_rated):
        if not ticker:
            return
        if _is_cyclical(ticker):
            return
        entry = out.setdefault(ticker, {"company_name": company_name, "source_tabs": set()})
        if company_name and not entry.get("company_name"):
            entry["company_name"] = company_name
        entry["source_tabs"].add(tab)
        if not_rated:
            entry["source_tabs"].add("not_rated")

    try:
        pool_tickers = [r["ticker"] for r in _pool_and_extension_rows()]
        scores = top100_store.latest_scores_for_model(top100_engine.MODEL_TOP100, top100_engine.RUBRIC_VERSION)
        failures = top100_store.score_failures_for_model(top100_engine.MODEL_TOP100, top100_engine.RUBRIC_VERSION)
        for row in _pool_and_extension_rows():
            ticker = row["ticker"]
            score_row = scores.get(ticker)
            rated = score_row is not None and top100_engine.composite_score(score_row) is not None
            _add(ticker, row.get("company_name"), "top_200", not_rated=not rated)
    except Exception as e:
        log(f"[temp_setback] assessed_universe: top_200 source failed: {e}")

    try:
        qos = top100_engine.quality_on_sale_candidates(log=log)
        for c in qos.get("candidates") or []:
            _add(c["ticker"], c.get("company_name"), "quality_on_sale", not_rated=c.get("research_score") is None)
    except Exception as e:
        log(f"[temp_setback] assessed_universe: quality_on_sale source failed: {e}")

    try:
        nc = top100_engine.near_cutoff_candidates(log=log)
        for c in nc.get("candidates") or []:
            _add(c["ticker"], c.get("company_name"), "near_cutoff", not_rated=c.get("research_score") is None)
    except Exception as e:
        log(f"[temp_setback] assessed_universe: near_cutoff source failed: {e}")

    try:
        saved = rising_stars_store.get_saved_run()
        for r in (saved or {}).get("rows") or []:
            ticker = r.get("ticker")
            # Rated/waiting split exactly matches top100_render.
            # _rising_stars_score_row()'s own definition - a Rising
            # Stars entrant with no AI score (or one the model declined
            # to rate) at all is "not_rated" here too, even though it
            # has its own (non-AI) Rising Stars growth score.
            try:
                score_row = top100_store.latest_score_for_ticker(ticker, top100_engine.MODEL_TOP100)
            except Exception:
                score_row = None
            rated = score_row is not None and not score_row.get("not_rated")
            _add(ticker, r.get("company_name"), "rising_stars", not_rated=not rated)
    except Exception as e:
        log(f"[temp_setback] assessed_universe: rising_stars source failed: {e}")

    return out


def assessed_universe_v2(log=print):
    """TASK 115B (Director-directed, 25 Dec 2026, Part B item 1) -
    "Temporary setback V2"'s own universe: the SAME assessed_
    universe() union above ("everything else on the Top 200 tabs
    stays"), MINUS a Top 200 newcomer still in its own "waiting
    period" - a TRUE newcomer (never scored under ANY rubric version
    at all - top100_engine._true_newcomer_gated()'s own distinction
    from a rubric-bump entrant) that hasn't yet held its pool slot for
    NEWCOMER_PERSISTENCE_NIGHTS consecutive nightly selections (the
    EXACT mechanism top100_render._shelf_status() already calls this
    a newcomer "awaiting its first score" for - reused directly, not
    re-derived).

    Judgment call (documented, pinned by tests): this exclusion is
    applied ONLY to a ticker whose SOLE reason for being in the
    universe is pool membership (source_tabs is a subset of {"top_200",
    "not_rated"} - a true newcomer in the pool is, by construction,
    always "not_rated" too, since it has no score yet). A newcomer
    that ALSO independently qualifies via quality_on_sale/near_cutoff/
    rising_stars is kept, unaffected - those are each their own
    separate eligibility route, with no newcomer-persistence concept
    of their own, and the Director's own instruction is specifically
    about "Top 200 newcomers", not about removing a ticker another
    route already surfaces on its own merits. "Assess them once
    through it": once a newcomer's own presence streak clears (or it
    gets a rubric-bump score under any OTHER rubric), it simply stops
    being gated here and is swept into the universe like any other
    ticker on the very next nightly run - no separate "catch-up" logic
    is needed beyond that, since nothing about its own eligibility
    changes other than this one gate clearing."""
    universe = assessed_universe(log=log)
    try:
        model = top100_engine.MODEL_TOP100
        presence_map = top100_store.pool_presence_map(list(universe.keys()))
    except Exception as e:
        log(f"[temp_setback_v2] assessed_universe_v2: presence lookup failed, "
            f"no newcomer exclusion applied this run: {e}")
        return universe

    gated = set()
    for ticker in universe:
        try:
            if top100_engine._true_newcomer_gated(ticker, model, presence_map):
                gated.add(ticker)
        except Exception:
            continue

    out = {}
    skipped = []
    for ticker, entry in universe.items():
        if ticker in gated and set(entry["source_tabs"]) <= {"top_200", "not_rated"}:
            skipped.append(ticker)
            continue
        out[ticker] = entry
    if skipped:
        log(f"[temp_setback_v2] assessed_universe_v2: {len(skipped)} Top 200 newcomer(s) "
            f"still in their waiting period skipped: {', '.join(sorted(skipped))}")
    return out


def _weekly_raw_closes_as_price_rows(weekly_raw_closes):
    """TASK 108B Director fix (23 Dec 2026): temp_setback_store.
    get_weekly_raw_closes_many()'s own ascending [(week_ending_date,
    raw_last_close, raw_highest_close), ...] -> temporary_setback.
    check()'s own `price_rows` shape (ascending [(day_str, close,
    period_high), ...]), dropping any row with no raw_last_close (a
    missing raw_highest_close falls back to raw_last_close inside
    _check_price_fall() itself, same as any 2-tuple row). Replaces the
    old _weekly_closes_as_price_rows() (which read industries_store's
    own ADJUSTED weekly closes - a dividend-adjusted close understated
    a real price fall, which this fix corrects)."""
    return [
        (d.isoformat(), last, high)
        for d, last, high in weekly_raw_closes if d is not None and last is not None
    ]


def price_rows_for(tickers):
    """{ticker: price_rows or None} - each ticker's own Step 1 price
    rows, built from temp_setback_store's own stored RAW weekly closes
    only (get_weekly_raw_closes_many() + _weekly_raw_closes_as_price_
    rows() above) - never a live call of any kind. A ticker with
    nothing stored gets None, meaning "no cached rows - the caller's
    own Yahoo-fallback loop (exactly like run_step1_nightly()'s below,
    with its own cap) decides what happens next"; this function never
    makes that decision itself, so a caller with a different cap (the
    admin "both steps" panel's own 50, vs the nightly job's own
    NIGHTLY_YAHOO_FALLBACK_CAP) can reuse it unchanged.

    TASK 108F (25 Dec 2026): factored out of run_step1_nightly() below
    so the nightly job and app.py's own "Temporary setback - both steps"
    admin test panel build Step 1's price rows through the exact same
    path and can never drift apart again - the live bug this fixes was
    that admin panel calling a renamed function under its OLD name,
    which read ADJUSTED weekly closes from industries_store instead of
    RAW ones from here."""
    weekly_raw_closes_by_ticker = temp_setback_store.get_weekly_raw_closes_many(tickers)
    return {
        t: (_weekly_raw_closes_as_price_rows(weekly_raw_closes_by_ticker[t])
            if weekly_raw_closes_by_ticker.get(t) else None)
        for t in tickers
    }


# No admin-style cap on how many nightly Step 1 runs are allowed in total
# (the Director's own "no 50-call admin cap in the nightly job" instruction
# - that cap is the ADMIN test panel's own safety limit, see app.py's
# _TEMPORARY_SETBACK_ADMIN_MAX_YAHOO_CALLS). This caps only the Yahoo
# FALLBACK calls actually made tonight (a company with no stored weekly
# closes AND no score_history depth) - every ticker covered by stored
# weekly closes or score_history makes no live call at all and never
# counts against this.
NIGHTLY_YAHOO_FALLBACK_CAP = 30


def run_step1_nightly(now=None, log=print):
    """TASK 108B Step 1 - runs temporary_setback.check() for every
    ticker in assessed_universe(), saves Step 0 (temp_setback_store.
    save_universe()) and Step 1 (temp_setback_store.save_check_result())
    results, and prunes stale Step 1 rows for tickers no longer
    assessed. PRICES (TASK 108B Director fix, 23 Dec 2026): temp_
    setback_store.get_weekly_raw_closes_many() (the SAME 5-year RAW,
    un-adjusted weekly closes support_levels_job.py already captures
    each night - replacing industries_store's own ADJUSTED weekly
    closes, which understated a real price fall for a dividend payer)
    first - when present, check() never makes a score_history read or
    a Yahoo call at all. A ticker with no stored weekly closes falls
    through to check()'s own existing score_history-then-Yahoo logic
    (byte-identical to TASK 108A), capped at NIGHTLY_YAHOO_FALLBACK_CAP
    actual Yahoo calls per run - every call made is logged (temp_
    setback_store.log_yahoo_fallback()), and every ticker the cap stops
    short of simply keeps whatever Step 1 result it had before (never
    silently dropped from the universe).

    Returns {"assessed": int, "checked": int, "passed": int,
    "yahoo_fallback_calls": int, "yahoo_fallback_skipped": [ticker, ...]}.

    TASK 119: only ever called from the real nightly job (always
    `now=None` or a real datetime - no admin "as of" path reaches this
    function), but `now` is normalized the same defensive way as every
    other function this task touched, in case that ever changes."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    as_of = now.date() if hasattr(now, "date") else now
    universe = assessed_universe(log=log)
    temp_setback_store.save_universe([
        {"ticker": t, "company_name": e.get("company_name"), "source_tabs": sorted(e["source_tabs"])}
        for t, e in universe.items()
    ])
    tickers = list(universe.keys())
    temp_setback_store.prune_checks_not_in(tickers)
    if not tickers:
        log("[temp_setback] Step 1: nothing assessed tonight")
        return {"assessed": 0, "checked": 0, "passed": 0, "yahoo_fallback_calls": 0, "yahoo_fallback_skipped": []}

    price_rows_by_ticker = price_rows_for(tickers)
    yahoo_fallback_calls_already = temp_setback_store.yahoo_fallback_count_today()
    checked, passed, yahoo_calls, yahoo_skipped = 0, 0, 0, []
    new_passers = []

    for ticker in tickers:
        price_rows = price_rows_by_ticker.get(ticker)
        if price_rows is None and (yahoo_fallback_calls_already + yahoo_calls) >= NIGHTLY_YAHOO_FALLBACK_CAP:
            yahoo_skipped.append(ticker)
            continue
        try:
            result = temporary_setback.check(ticker, as_of=as_of, log=log, price_rows=price_rows)
        except Exception as e:
            log(f"[temp_setback] {ticker}: Step 1 check failed: {e}")
            continue
        checked += 1
        price_source = (result.get("checks") or {}).get("price_fall", {}).get("price_source")
        if price_rows is None and price_source == "yahoo":
            yahoo_calls += 1
            temp_setback_store.log_yahoo_fallback(ticker, "no stored weekly closes")
        # TASK 108E (25 Dec 2026): new_passer_gap_days turns this save
        # into a pass-streak update too (temp_setback_store.save_check_
        # result()'s own docstring) - its return tells us whether TODAY
        # is a new streak start for this ticker, which temp_setback_ai_
        # engine.py's own event-driven Step 2 batch (run later, possibly
        # in a different scheduler tick) independently re-derives via
        # temp_setback_store.new_passer_tickers_on() rather than relying
        # on this in-memory list surviving across ticks - collected here
        # anyway so Step 1's own return/log can report it directly.
        is_new = temp_setback_store.save_check_result(
            ticker, result, new_passer_gap_days=temporary_setback.RELIST_AFTER_DAYS)
        if result.get("overall") == "pass":
            passed += 1
            if is_new:
                new_passers.append(ticker)

    log(f"[temp_setback] Step 1: {checked}/{len(tickers)} checked, {passed} passed "
        f"({len(new_passers)} new), {yahoo_calls} Yahoo fallback call(s), "
        f"{len(yahoo_skipped)} skipped (cap reached)")
    return {"assessed": len(tickers), "checked": checked, "passed": passed,
            "new_passers": new_passers,
            "yahoo_fallback_calls": yahoo_calls, "yahoo_fallback_skipped": yahoo_skipped}
