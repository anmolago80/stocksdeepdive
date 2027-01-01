"""
signal_record_engine.py

TASK 121A (Director-directed, urgent, 27 Dec 2026, PART A1/A6) - pure
functions that gather one scan night's worth of signal_record rows
from the EXISTING stores/engines (never re-deriving a score or
ranking of its own - this module reads what the real Top 200/Rising
Stars/Temp setback/Cyclical gems/support-level/industries pipelines
already computed tonight, exactly as a visitor would see it at this
moment).

Design: every per-ticker lookup needed (pool membership, market Top
20 rank, Rising Stars rank, Quality/Moat, AI dimension scores,
support level, industry tailwind/headwind, temp setback/cyclical
gems pass+colour) is built ONCE for the whole night as a {ticker:
...} dict by build_nightly_lookups(), then build_signal_row() is a
pure function over those dicts - so calling it for hundreds of
tickers never re-queries a store per ticker.

KNOWN SCOPE GAP (flagged for Director review, not guessed at): the
Top 200 page's own "Mixed" and "Foreign US-listed" Top 20 tabs mix
several of peer_context.market_for()'s own country buckets together
(and "Foreign US-listed" is a USA-exchange-listed-but-foreign-
domiciled split this module doesn't yet have a confirmed data source
for). A1's "which Top 20 tab(s) + rank" field only records the
PER-COUNTRY tabs this module can derive unambiguously via peer_
context.market_for() (Australia/USA/United Kingdom/Canada/Japan/
Europe - EU countries collapsed into "Europe", same convention top100_
render.py's own tab-building uses) - "Mixed" and "Foreign US-listed"
membership/rank are NOT recorded yet. Signal record rows are
otherwise complete and correct; this is a scope note, not a bug.
"""

import calendar
import concurrent.futures
import time
from datetime import datetime

import yfinance as yf

import peer_context
import top100_engine
import top100_store
import industries_job
import industries_store
import rising_stars_store
import temp_setback_store
import cyclical_gems_store
import support_levels_store
import cyclical_gems_config as cgc

# TASK 121A PART A3 (Director-directed, urgent, 27 Dec 2026): estimate
# revisions. Confirmed by reading the installed yfinance source
# directly (yfinance/scrapers/analysis.py, Analysis._fetch_earnings_
# trend()): Ticker.get_eps_trend()/get_earnings_estimate()/get_
# revenue_estimate() all share ONE cached HTTP request per Ticker
# object (quoteSummary?modules=earningsTrend) - calling all three on
# the SAME yf.Ticker() instance costs exactly the "at most one extra
# light call per company" the spec's own A3(a)/A3(b) gate requires,
# never three. get_eps_trend()'s own DataFrame is indexed by period
# ("0q"/"+1q"/"0y"/"+1y") with columns "current"/"7daysAgo"/
# "30daysAgo"/"60daysAgo"/"90daysAgo" - the exact 90-day-ago figure
# the spec names. Same bounded-worker/shared-deadline architecture as
# commodities_engine.py's own headline fetch (TASK 124 PART C) /
# industries_ai_engine.py's own (TASK 122) - never a fresh per-ticker
# budget, one shared deadline for the whole batch.
MAX_ESTIMATE_REVISION_FETCH_WORKERS = 12
ESTIMATE_REVISION_BATCH_DEADLINE_SECONDS = 300
ESTIMATE_REVISION_FLAT_BAND_PCT = 1.0

# TASK 141 (Director-directed, owner-approved, 1 Jan 2027) item 2 -
# the bounded live-price fallback for tickers shown ONLY via a tab
# with no usable price of its own (Quality on sale/Near the cut-off/
# Rising Stars, when that tab's own candidate carries no price field
# either) - same bounded-worker/shared-deadline shape as the estimate
# revision fetch above, never a per-ticker unbounded budget.
MAX_PRICE_FALLBACK_FETCH_WORKERS = 12
PRICE_FALLBACK_BATCH_DEADLINE_SECONDS = 300

# TASK 121A A1: EU country names peer_context.market_for() returns
# that top100_render.py's own tab-building collapses into one
# "Europe" tab - kept here as its own constant (not imported from
# top100_render.py, an engine module must never depend on a render
# module) so this list has one documented home if a new European
# universe is ever added.
_EUROPE_COUNTRIES = {"Germany", "France", "Netherlands", "Switzerland", "Sweden", "Norway"}

RUBRIC_VERSION = top100_engine.RUBRIC_VERSION
MODEL_TOP100 = top100_engine.MODEL_TOP100


def _tab_market(ticker):
    """Collapses peer_context.market_for()'s own country name into
    the per-country Top 20 tab name this module records (see this
    module's own docstring KNOWN SCOPE GAP)."""
    country = peer_context.market_for(ticker)
    return "Europe" if country in _EUROPE_COUNTRIES else country


def build_nightly_lookups(log=print):
    """Builds every {ticker: ...} lookup dict A1 needs, ONCE, from
    already-computed tonight's-pool/tonight's-saved-run data - never
    re-scores or re-ranks anything. Returns a dict of dicts:

      "pool_rows": {ticker: pool_row} - top100_store.current_pool() +
          current_asx_extension(), keyed by ticker (ASX extension rows
          win on a ticker collision, since they're the ones actually
          shown on the ASX tab in that case).
      "top200_rank": {ticker: 1-based rank} within current_pool() only
          (the ASX extension is a SEPARATE guaranteed-20, never part
          of the real Top 200 membership/rank - same distinction
          top100_store.current_asx_extension()'s own docstring draws).
      "top20_tabs": {ticker: [{"tab": market_name, "rank": 1-based}]}
          - per-country Top 20 (see _tab_market()), computed from the
          SAME combined pool+extension rows, sorted by value_score
          descending within each market.
      "quality_on_sale": {ticker: True} for every quality-on-sale
          candidate (absence means False, never None - this tab's own
          candidate set is itself a complete, same-night computation).
      "near_cutoff": {ticker: gap_to_cutoff} for near-the-cut-off
          candidates (non-members only, by construction).
      "rising_stars": {ticker: rank} from rising_stars_store.get_
          saved_run()'s own last saved rows ([] if no run saved yet).
      "temp_setback": {ticker: check_result_dict or None}.
      "temp_setback_v2": {ticker: explanation_dict or None} - colour/
          verdict source (see this module's own docstring: V1 has no
          colour of its own, only V2 does - confirmed against temp_
          setback_render.py's own live card display).
      "cyclical_gems": {ticker: check_result_dict or None}.
      "quality_moat": {ticker: {"quality", "quality_v2", "moat"}} from
          top100_engine.quality_moat_by_ticker() - the SAME source
          top100_render.py's own card display reads from.
      "dims": {ticker: dims_dict} from top100_store.latest_scores_
          for_model(MODEL_TOP100, RUBRIC_VERSION)[ticker]["dims"].
      "industry": {ticker: {"industry_key", "universe"}} from
          industries_job.classified_companies().
      "industry_explanation": {industry_key: {"card_tailwind",
          "card_headwind"}} from industries_store.get_explanation().
      "support": {ticker: {"has_support", "pct_above_support"}} from
          support_levels_store.get().
    """
    pool = top100_store.current_pool()
    extension = top100_store.current_asx_extension()
    pool_rows = {row["ticker"]: row for row in pool}
    for row in extension:
        pool_rows[row["ticker"]] = row

    top200_rank = {row["ticker"]: i for i, row in enumerate(pool, start=1)}

    all_rows = pool + extension
    by_market = {}
    for row in all_rows:
        by_market.setdefault(_tab_market(row["ticker"]), []).append(row)
    top20_tabs = {}
    for market, rows in by_market.items():
        ranked = sorted(rows, key=lambda r: r.get("value_score") or 0, reverse=True)[:20]
        for i, row in enumerate(ranked, start=1):
            top20_tabs.setdefault(row["ticker"], []).append({"tab": market, "rank": i})

    try:
        qos = top100_engine.quality_on_sale_candidates(log=log)
        qos_candidates = qos.get("candidates") or []
        quality_on_sale = {c["ticker"]: True for c in qos_candidates}
        # TASK 141 item 1 (Director-directed, owner-approved, 1 Jan
        # 2027): the FULL candidate dict, kept alongside (never
        # replacing) quality_on_sale above - build_signal_row() reads
        # this for a ticker shown ONLY via this tab (no pool_rows
        # entry at all), whose price would otherwise always be None.
        # Never refetched - these are the SAME already-computed
        # candidates quality_on_sale above was built from.
        quality_on_sale_rows = {c["ticker"]: c for c in qos_candidates}
    except Exception as e:
        log(f"[signal_record_engine] quality_on_sale_candidates() failed: {e}")
        quality_on_sale, quality_on_sale_rows = {}, {}

    try:
        nc = top100_engine.near_cutoff_candidates(log=log)
        nc_candidates = nc.get("candidates") or []
        near_cutoff = {c["ticker"]: c.get("gap_to_cutoff") for c in nc_candidates}
        near_cutoff_rows = {c["ticker"]: c for c in nc_candidates}
    except Exception as e:
        log(f"[signal_record_engine] near_cutoff_candidates() failed: {e}")
        near_cutoff, near_cutoff_rows = {}, {}

    try:
        saved_run = rising_stars_store.get_saved_run()
        rs_rows = (saved_run or {}).get("rows") or []
        rising_stars = {r["ticker"]: r["rank"] for r in rs_rows}
        rising_stars_rows = {r["ticker"]: r for r in rs_rows}
    except Exception as e:
        log(f"[signal_record_engine] rising_stars saved run read failed: {e}")
        rising_stars, rising_stars_rows = {}, {}

    tickers = set(pool_rows) | set(rising_stars)
    temp_setback = {t: temp_setback_store.get_check_result(t) for t in tickers}
    temp_setback_v2 = {t: temp_setback_store.get_v2_explanation(t) for t in tickers}
    cyclical_gems = {t: cyclical_gems_store.get_check_result(t) for t in tickers}
    support = {t: support_levels_store.get(t) for t in tickers}

    try:
        quality_moat = top100_engine.quality_moat_by_ticker(log=log)
    except Exception as e:
        log(f"[signal_record_engine] quality_moat_by_ticker() failed: {e}")
        quality_moat = {}

    try:
        scores = top100_store.latest_scores_for_model(MODEL_TOP100, RUBRIC_VERSION)
        dims = {t: s.get("dims") for t, s in scores.items()}
    except Exception as e:
        log(f"[signal_record_engine] latest_scores_for_model() failed: {e}")
        dims = {}

    try:
        industry = industries_job.classified_companies()
    except Exception as e:
        log(f"[signal_record_engine] classified_companies() failed: {e}")
        industry = {}
    industry_explanation = {}
    for info in industry.values():
        key = info.get("industry_key")
        if key and key not in industry_explanation:
            try:
                industry_explanation[key] = industries_store.get_explanation(key)
            except Exception as e:
                log(f"[signal_record_engine] get_explanation({key!r}) failed: {e}")
                industry_explanation[key] = None

    return {
        "pool_rows": pool_rows, "top200_rank": top200_rank, "top20_tabs": top20_tabs,
        "quality_on_sale": quality_on_sale, "near_cutoff": near_cutoff,
        "rising_stars": rising_stars, "temp_setback": temp_setback,
        "temp_setback_v2": temp_setback_v2, "cyclical_gems": cyclical_gems,
        "quality_moat": quality_moat, "dims": dims, "industry": industry,
        "industry_explanation": industry_explanation, "support": support,
        "quality_on_sale_rows": quality_on_sale_rows, "near_cutoff_rows": near_cutoff_rows,
        "rising_stars_rows": rising_stars_rows,
    }


def tonight_shown_tickers(lookups):
    """Every ticker shown on the Top 200 page in ANY tab tonight (A1's
    own "whoever is on the page that night" universe) - the union of
    pool membership, every Top 20 tab, Quality on sale, Near the cut-
    off, Rising Stars. Temp setback/Cyclical gems candidates are NOT
    unioned in on their own (per A1's own tab list, they only ever
    show a company that's ALREADY on the page via some other tab -
    confirmed by this task's own PART C/F fixes never introducing a
    ticker the pool itself didn't already carry)."""
    shown = set(lookups["pool_rows"]) | set(lookups["top20_tabs"])
    shown |= set(lookups["quality_on_sale"]) | set(lookups["near_cutoff"]) | set(lookups["rising_stars"])
    return shown


def _tab_entry_price(ticker, lookups):
    """TASK 141 item 1 (Director-directed, owner-approved, 1 Jan
    2027) - price/currency from that ticker's OWN tab entry (the
    Quality on sale/Near the cut-off candidate dict, or the Rising
    Stars saved-run row), if it has them. Of the three, only Quality
    on sale's own candidate carries a price field today ("current_
    price", from drop_chip_store's own 3-year-peak tracking - see
    top100_engine.quality_on_sale_candidates()'s own candidate
    construction); Near the cut-off/Rising Stars candidates carry no
    price field at all as of this task - checked here anyway (in that
    priority order) so a future field addition to either is picked up
    for free, with no change needed here. Currency is resolved via
    fcf_valuation_engine.trading_currency_for() (the ONE shared,
    pure/no-network currency-decision helper top100_engine.py's own
    rows already use - reused, not re-derived) since none of these
    three candidate dicts carries its own currency field. Returns
    (price, currency) or None - never raises, never refetches."""
    for rows_key, price_key in (
        ("quality_on_sale_rows", "current_price"),
        ("near_cutoff_rows", "price"),
        ("rising_stars_rows", "price"),
    ):
        entry = (lookups.get(rows_key) or {}).get(ticker)
        if entry and entry.get(price_key) is not None:
            import fcf_valuation_engine
            return float(entry[price_key]), fcf_valuation_engine.trading_currency_for(ticker)
    return None


def tickers_needing_price_fallback(tickers, lookups):
    """TASK 141 item 2 - which of `tickers` will need the bounded
    live-price fallback (no usable price from pool_rows and no usable
    price from any tab entry either) - computed BEFORE build_signal_
    row() so the caller can run exactly ONE parallel fetch for this
    set, never a per-ticker network call inside that pure function."""
    needing = []
    for ticker in tickers:
        row = lookups["pool_rows"].get(ticker) or {}
        if row.get("price") is not None:
            continue
        if _tab_entry_price(ticker, lookups) is not None:
            continue
        needing.append(ticker)
    return needing


def _fetch_one_fallback_price(ticker, log=print):
    try:
        import fundamentals_data
        price = fundamentals_data.get_live_price(ticker)
    except Exception as e:
        log(f"[signal_record] fallback price lookup failed for {ticker}: {e}")
        price = None
    if price is None:
        return None
    import fcf_valuation_engine
    return float(price), fcf_valuation_engine.trading_currency_for(ticker)


def fetch_fallback_prices_parallel(tickers, log=print):
    """TASK 141 item 2 - one bounded-parallel live-price fetch for the
    WHOLE set of tickers tickers_needing_price_fallback() names (same
    bounded-worker/shared-deadline architecture as fetch_estimate_
    revisions_parallel() below - never a per-ticker unbounded budget).
    Reuses fundamentals_data.get_live_price() (signal_record_job.py's
    own existing ex-member price-only branch already calls this exact
    function for the same purpose) for price, fcf_valuation_engine.
    trading_currency_for() for currency - no second copy of either.
    Returns {ticker: (price, currency)_or_None}."""
    tickers = list(dict.fromkeys(t for t in (tickers or []) if t))
    if not tickers:
        return {}
    deadline = time.monotonic() + PRICE_FALLBACK_BATCH_DEADLINE_SECONDS
    results = {}
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=MAX_PRICE_FALLBACK_FETCH_WORKERS)
    try:
        futures = {}
        for ticker in tickers:
            if time.monotonic() > deadline:
                log(f"[signal_record] fallback price batch deadline reached - "
                    f"{len(tickers) - len(futures)} ticker(s) left with no result")
                break
            futures[pool.submit(_fetch_one_fallback_price, ticker, log)] = ticker
        for future in concurrent.futures.as_completed(futures):
            ticker = futures[future]
            try:
                results[ticker] = future.result()
            except Exception as e:
                log(f"[signal_record] fallback price worker failed for {ticker}: {e}")
                results[ticker] = None
    finally:
        pool.shutdown(wait=False)
    for ticker in tickers:
        results.setdefault(ticker, None)
    return results


def build_signal_row(ticker, lookups, estimate_revisions=None, price_fallback=None):
    """Pure function: one ticker's `fields` dict for signal_record_
    store.save_signal_record() (row_type="full"). Every field this
    module can't determine (a tab's own job hasn't run yet tonight, or
    the ticker genuinely doesn't qualify for a check at all) is left
    out entirely (None) with its own entry in "missing_reason" - never
    guessed, never defaulted to a false/0 value, per A1's own
    instruction. `estimate_revisions` (PART A3): {ticker: revision_
    dict_or_None} from fetch_estimate_revisions_parallel() - optional,
    since that fetch is a real network call the caller makes ONCE for
    the whole batch, never inside this pure function.

    TASK 141 (Director-directed, owner-approved, 1 Jan 2027):
    `price_fallback` - {ticker: (price, currency)_or_None} from
    fetch_fallback_prices_parallel() above, same "caller fetches once
    for the whole batch" split as `estimate_revisions`. Price/currency
    now come from the first of three sources that has them - pool_
    rows (a real Top 200/ASX-extension member - UNCHANGED, still
    today's real pool price), this ticker's own tab entry (_tab_
    entry_price() above - Quality on sale/Near the cut-off/Rising
    Stars, whichever applies), or `price_fallback`. Root cause this
    fixes: a ticker shown ONLY via one of those three tabs (never a
    pool member) used to always get price=None here - signal_
    scorecard_job.create_new_positions() then skips it forever (its
    own "retry on a later night" comment can never actually succeed,
    since every later night hits the exact same gap). "price_source"
    names which of the three actually supplied it ("pool"/"tab_entry"/
    "fallback"), or is None when all three failed (missing_reason
    ["price"] is then set instead - never a guessed price)."""
    row = lookups["pool_rows"].get(ticker) or {}
    missing_reason = {}

    price, currency, price_source = row.get("price"), row.get("currency"), None
    if price is not None:
        price_source = "pool"
    else:
        tab_price = _tab_entry_price(ticker, lookups)
        if tab_price is not None:
            price, currency = tab_price
            price_source = "tab_entry"
        else:
            fallback_hit = (price_fallback or {}).get(ticker)
            if fallback_hit is not None:
                price, currency = fallback_hit
                price_source = "fallback"
            else:
                missing_reason["price"] = "no price available from the pool, this ticker's own tab entry, or the live fallback"

    revision = (estimate_revisions or {}).get(ticker)
    if revision is None:
        missing_reason["estimate_revision"] = "no analyst estimate data available for this ticker"

    top200_rank = lookups["top200_rank"].get(ticker)
    top200_member = ticker in lookups["top200_rank"] if lookups["top200_rank"] else None

    temp_setback_result = lookups["temp_setback"].get(ticker)
    if temp_setback_result is None:
        missing_reason["temp_setback"] = "not in tonight's assessed universe, or Step 1 hasn't run yet"
        temp_setback_pass = None
    else:
        temp_setback_pass = temp_setback_result.get("overall") == "pass"

    v2 = lookups["temp_setback_v2"].get(ticker)
    if v2 is None:
        missing_reason["temp_setback_ai"] = "AI verdict not yet generated for this ticker"
    temp_setback_colour = v2.get("colour") if v2 else None
    temp_setback_verdict = v2.get("verdict") if v2 else None

    industry_info = lookups["industry"].get(ticker) or {}
    industry_key = industry_info.get("industry_key")
    is_cyclical = industry_key in cgc.CYCLICAL_INDUSTRY_KEYS if industry_key else False
    cg_result = lookups["cyclical_gems"].get(ticker)
    if not is_cyclical:
        missing_reason["cyclical_gems"] = "not a cyclical company"
        cyclical_gems_pass, cyclical_gems_colour = None, None
    elif cg_result is None:
        missing_reason["cyclical_gems"] = "checked job hasn't run for this ticker yet"
        cyclical_gems_pass, cyclical_gems_colour = None, None
    else:
        cyclical_gems_pass = cg_result.get("overall") == "pass"
        cyclical_gems_colour = cg_result.get("colour")

    qm = lookups["quality_moat"].get(ticker) or {}
    dims = lookups["dims"].get(ticker)
    if dims is None:
        missing_reason["dimension_scores"] = "Top 200 AI scoring hasn't run for this ticker this quarter yet"

    support = lookups["support"].get(ticker)
    if support is None:
        missing_reason["support_level"] = "support level hasn't been computed for this ticker yet"
        support_near, support_distance_pct = None, None
    else:
        support_distance_pct = support.get("pct_above_support")
        support_near = (support.get("has_support") and support_distance_pct is not None
                         and support_distance_pct <= top100_engine.NEAR_CUTOFF_POINTS
                         if hasattr(top100_engine, "NEAR_CUTOFF_POINTS") else support.get("has_support"))

    industry_explanation = lookups["industry_explanation"].get(industry_key) if industry_key else None
    if industry_key and industry_explanation is None:
        missing_reason["industry_tailwind_headwind"] = "no AI explanation generated for this industry yet"

    rr_business_risk = None
    rr_upside_pct = None
    if dims is not None:
        try:
            score_row = {"dims": dims, "inversion_severity": (industry_explanation or {}).get(
                "inversion_severity")}
            rr_business_risk = top100_engine.business_risk(score_row)
        except Exception:
            rr_business_risk = None
    try:
        rr_upside_pct = top100_engine.risk_reward_upside_pct(row)
    except Exception:
        rr_upside_pct = None

    return {
        "currency": currency,
        "price": price,
        "price_source": price_source,
        "top200_member": top200_member,
        "top200_rank": top200_rank,
        "top20_tabs": lookups["top20_tabs"].get(ticker) or [],
        "quality_on_sale": ticker in lookups["quality_on_sale"],
        "near_cutoff": ticker in lookups["near_cutoff"],
        "near_cutoff_gap": lookups["near_cutoff"].get(ticker),
        "risk_reward_business_risk": rr_business_risk,
        "risk_reward_upside_pct": rr_upside_pct,
        "rising_stars": ticker in lookups["rising_stars"],
        "rising_stars_rank": lookups["rising_stars"].get(ticker),
        "temp_setback_pass": temp_setback_pass,
        "temp_setback_colour": temp_setback_colour,
        "temp_setback_verdict": temp_setback_verdict,
        "cyclical_gems_pass": cyclical_gems_pass,
        "cyclical_gems_colour": cyclical_gems_colour,
        "value_score": row.get("value_score"),
        "quality_score": qm.get("quality_v2") if qm.get("quality_v2") is not None else qm.get("quality"),
        "moat_label": qm.get("moat"),
        "dimension_scores": dims,
        "support_near": support_near,
        "support_distance_pct": support_distance_pct,
        "next_year_eps": (revision or {}).get("next_year_eps"),
        "next_year_revenue": (revision or {}).get("next_year_revenue"),
        "estimate_revision_90d_pct": (revision or {}).get("eps_90d_change_pct"),
        "estimate_revision_direction": (revision or {}).get("direction"),
        "industry_label": industry_key,
        "industry_tailwind_headwind": (industry_explanation or {}).get("card_tailwind")
        or (industry_explanation or {}).get("card_headwind"),
        "missing_reason": missing_reason or None,
    }


def market_for_ticker(ticker):
    """Public passthrough - A1's own "market" field for a signal_
    record row, and A4/TASK 121D's own per-market cohort grouping -
    always _tab_market(), never the raw ungrouped peer_context.
    market_for() value, so a signal_record row's "market" always
    matches one of its own "top20_tabs" entries exactly."""
    return _tab_market(ticker)


def _fetch_one_estimate_revision(ticker, log=print):
    """TASK 121A PART A3: one ticker's own next-year EPS/revenue
    consensus + 90-day EPS-estimate change, from ONE yf.Ticker()
    instance (see this module's own top-of-file comment for why this
    is a single real HTTP request, not three). Returns {"next_year_
    eps", "next_year_revenue", "eps_90d_change_pct", "direction"} or
    None on any failure (missing data, no analyst coverage, a Yahoo
    error) - fail-open, same contract as every other per-ticker fetch
    in this codebase. "direction" is "up"/"flat"/"down" per the
    spec's own exact ±1% flat band."""
    try:
        t = yf.Ticker(ticker)
        eps_trend = t.get_eps_trend()
        earnings_estimate = t.get_earnings_estimate()
        revenue_estimate = t.get_revenue_estimate()
    except Exception as e:
        log(f"[signal_record] estimate revision fetch failed for {ticker}: {e}")
        return None
    if eps_trend is None or eps_trend.empty or "+1y" not in eps_trend.index:
        return None
    row = eps_trend.loc["+1y"]
    current = row.get("current")
    ago_90 = row.get("90daysAgo")
    if current is None or ago_90 is None or ago_90 == 0:
        return None
    change_pct = (current - ago_90) / abs(ago_90) * 100.0
    if change_pct > ESTIMATE_REVISION_FLAT_BAND_PCT:
        direction = "up"
    elif change_pct < -ESTIMATE_REVISION_FLAT_BAND_PCT:
        direction = "down"
    else:
        direction = "flat"
    next_year_eps = None
    if earnings_estimate is not None and not earnings_estimate.empty and "+1y" in earnings_estimate.index:
        next_year_eps = earnings_estimate.loc["+1y"].get("avg")
    next_year_revenue = None
    if revenue_estimate is not None and not revenue_estimate.empty and "+1y" in revenue_estimate.index:
        next_year_revenue = revenue_estimate.loc["+1y"].get("avg")
    return {
        "next_year_eps": next_year_eps, "next_year_revenue": next_year_revenue,
        "eps_90d_change_pct": change_pct, "direction": direction,
    }


def fetch_estimate_revisions_parallel(tickers, log=print):
    """TASK 121A PART A3's own batch-wide parallel fetch - same
    bounded-worker/shared-deadline architecture as commodities_
    engine._fetch_commodities_headlines_parallel()/industries_ai_
    engine._fetch_industry_headlines_parallel() (TASK 122/TASK 124
    PART C): every ticker gets a result (None on failure, never
    dropped), one shared deadline for the whole batch, never a fresh
    per-ticker budget. Returns {ticker: revision_dict_or_None}."""
    tickers = list(dict.fromkeys(t for t in (tickers or []) if t))
    if not tickers:
        return {}
    deadline = time.monotonic() + ESTIMATE_REVISION_BATCH_DEADLINE_SECONDS
    results = {}
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=MAX_ESTIMATE_REVISION_FETCH_WORKERS)
    try:
        futures = {}
        for ticker in tickers:
            if time.monotonic() > deadline:
                log(f"[signal_record] estimate revision batch deadline reached - "
                    f"{len(tickers) - len(futures)} ticker(s) left with no result")
                break
            futures[pool.submit(_fetch_one_estimate_revision, ticker, log)] = ticker
        for future in concurrent.futures.as_completed(futures):
            ticker = futures[future]
            try:
                results[ticker] = future.result()
            except Exception as e:
                log(f"[signal_record] estimate revision worker failed for {ticker}: {e}")
                results[ticker] = None
    finally:
        pool.shutdown(wait=False)
    for ticker in tickers:
        results.setdefault(ticker, None)
    return results


# TASK 121A2 (Director-directed, urgent, 27 Dec 2026) - PART A4:
# monthly cohort results (1/3/6/12-month windows), populated from the
# signal_record rows this module already builds. Every function below
# is a PURE function over already-fetched data (a full_row dict, a
# [(date, close), ...] price series) - never calls yfinance itself;
# signal_record_job.py's own job does the real fetching and calls
# these to turn that data into a signal_cohort_result row.
COHORT_WINDOW_MONTHS = (1, 3, 6, 12)

# How many calendar days a series' own last data point may lag behind
# the window's own end date and still count as "covers the window"
# (weekends + a holiday or two near month-end) - see _price_on_or_
# before()'s own docstring for why this guard exists.
_END_PRICE_MAX_LAG_DAYS = 10


def signals_for_row(row):
    """Which of `row`'s own signal fields fired that night - the
    cohort's own "which list(s) earned this ticker a spot" breakdown.
    A row with none of these set (e.g. a price_only row) has no
    signals at all - never guessed as "top200" by default."""
    signals = []
    if row.get("top200_member"):
        signals.append("top200")
    for tab in (row.get("top20_tabs") or []):
        signals.append(f"top20_{tab}")
    if row.get("quality_on_sale"):
        signals.append("quality_on_sale")
    if row.get("near_cutoff"):
        signals.append("near_cutoff")
    if row.get("rising_stars"):
        signals.append("rising_stars")
    if row.get("temp_setback_pass"):
        signals.append("temp_setback")
    if row.get("cyclical_gems_pass"):
        signals.append("cyclical_gems")
    return signals


def _add_months(date_str, months):
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    total_month = dt.month - 1 + months
    year = dt.year + total_month // 12
    month = total_month % 12 + 1
    day = min(dt.day, calendar.monthrange(year, month)[1])
    return dt.replace(year=year, month=month, day=day).strftime("%Y-%m-%d")


def _price_on_or_before(series, date_str, max_lag_days=None):
    """`series` is [(date_str, value), ...] in ANY order - the latest
    value at or before `date_str` (a cohort's start/end date is rarely
    itself a trading day), or None when every entry in `series` is
    after `date_str` (not enough history yet - fail open, never
    guessed/interpolated).

    `max_lag_days`, when given, additionally requires the matched date
    to be within that many calendar days of `date_str` - without this,
    a series that simply stops partway through the window (the window
    hasn't finished being fetched/elapsed yet) would silently return
    its own LAST real price as if it were the window's end price,
    understating/fabricating a return instead of correctly reporting
    "not enough data yet". The start-of-window lookup never needs this
    (cohort_date is always inside the series the caller fetched for
    it); only the end-of-window lookup passes it."""
    candidates = [(d, v) for d, v in series if d <= date_str and v is not None]
    if not candidates:
        return None
    matched_date, value = max(candidates, key=lambda pair: pair[0])
    if max_lag_days is not None:
        lag = (datetime.strptime(date_str, "%Y-%m-%d")
               - datetime.strptime(matched_date, "%Y-%m-%d")).days
        if lag > max_lag_days:
            return None
    return value


def compute_cohort_result(cohort_date, window_months, ticker, market, full_row,
                           daily_prices, index_closes):
    """One signal_cohort_result row for (cohort_date, window_months,
    ticker) - a dict with "signals"/"signal_count"/"return_pct"/
    "index_return_pct"/"worst_drawdown_pct" - or None when `full_row`
    had no signals that night, or there isn't enough price history to
    cover the window yet (fail open: the caller simply doesn't save a
    row rather than saving a guessed one).

    `daily_prices`/`index_closes`: [(date_str, close), ...] covering
    at least cohort_date through cohort_date + window_months - the
    caller's own historical fetch (this function never calls
    yfinance). `index_return_pct` is None (not the whole result) when
    the index series doesn't cover the window - a ticker's own return
    is never withheld just because the benchmark side is incomplete."""
    signals = signals_for_row(full_row)
    if not signals:
        return None
    end_date = _add_months(cohort_date, window_months)
    start_price = _price_on_or_before(daily_prices, cohort_date)
    end_price = _price_on_or_before(daily_prices, end_date, max_lag_days=_END_PRICE_MAX_LAG_DAYS)
    if start_price is None or end_price is None or start_price == 0:
        return None
    return_pct = (end_price / start_price - 1.0) * 100.0
    window_prices = [v for d, v in daily_prices if cohort_date <= d <= end_date and v is not None]
    worst_drawdown_pct = 0.0
    if window_prices:
        peak = window_prices[0]
        for price in window_prices:
            peak = max(peak, price)
            if peak:
                worst_drawdown_pct = min(worst_drawdown_pct, (price / peak - 1.0) * 100.0)
    start_index = _price_on_or_before(index_closes, cohort_date)
    end_index = _price_on_or_before(index_closes, end_date, max_lag_days=_END_PRICE_MAX_LAG_DAYS)
    index_return_pct = (
        (end_index / start_index - 1.0) * 100.0
        if start_index and end_index else None
    )
    return {
        "signals": signals, "signal_count": len(signals),
        "return_pct": return_pct, "index_return_pct": index_return_pct,
        "worst_drawdown_pct": worst_drawdown_pct,
    }
