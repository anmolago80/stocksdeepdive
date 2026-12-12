"""
rising_stars_engine.py

TASK 90 (Director-directed, owner-approved 3 Dec 2026) - "Top 20
Rising Stars" tab: fast-growing companies with real unit economics
whose current FCF/profit is depressed by growth spending.

STRICTLY ADDITIVE - no change to Value Score, Research Score, deep-
dive scoring, rubric, Top 200/Quality on sale selection, cache keys,
or the main nightly scan's Yahoo calls. No new Claude API calls.

Three data sources, two of them free (already fetched by the main
nightly scan - see nightly_scan.py's own rising_stars_raw_capture()
docstring), one deliberately capped and conditional:
  1. rising_stars_store.rising_stars_snapshot - `info`/`cashflow_df`
     fields the main scan fetches for every ticker anyway. Free.
  2. top100_engine._eligible_scan_payloads()/_build_best_by_ticker() -
     the SAME universes/fund/dedupe exclusions the Top 200 already
     uses. Free (pure read of data the Top 200 selection already
     builds every night).
  3. rising_stars_store.rising_stars_income_cache - income-statement
     fields (Total Revenue, Gross Profit, Operating Income, Research
     And Development, Diluted Average Shares annual history), fetched
     ONLY for pre-filter survivors, by the SEPARATE, capped job in
     nightly_scan.run_rising_stars_job() - see that function's own
     docstring for the "no unconditional new Yahoo call per ticker per
     night" rule this respects. TASK 90f (10 Dec 2026): "Diluted
     Average Shares" is now sourced from this SAME job's own balance-
     sheet fetch (the "Ordinary Shares Number" row) whenever income_
     stmt itself doesn't carry it (the common case) - see extract_
     balance_sheet_shares_annual()'s own docstring below.

All 7 gates in GATE evaluate_gates() read ONLY these three sources -
never a fresh fetch of their own.

TASK 90b (Director-directed, owner-approved, 3 Dec 2026): added Gate
3b, "capex scaling" - gate 3 (owner earnings before growth) is kept
exactly as built; 3b is a SEPARATE check so a capex-heavy grower whose
operating cash flow is still negative (and so never reaches gate 3's
own "owner earnings before growth > 0" branch) is still assessed on
whether its capex is scaling sensibly against revenue, rather than
being judged only on gate 3's own narrower OCF-based test. See gate_
capex_scaling()'s own docstring below for the exact pass rule. Gate
order (and therefore the funnel/near-miss order) is now 1, 2, 3, 3b,
4, 5, 6 - GATE_FUNCTIONS below is the single source of truth for that
order, read automatically by top100_render.py's own gate_order.

TASK 90e (Director-directed, owner-approved, 5 Dec 2026, CRASH FIX -
verified live 5 Dec 00:36 UTC, the whole nightly run lost to "'>=' not
supported between instances of 'complex' and 'float'"): three fixes,
no gate thresholds/scoring/scheduler-time change.
  1. gate_revenue_growth(): a negative revenue_annual[0] or [3] used
     to produce a complex number (a negative base to a fractional
     power) - now "no_data" instead, same as every other missing-
     input case.
  2. ranked_rising_stars(): each ticker's gate evaluation now runs
     inside its own try/except - one ticker's error can never again
     take down the whole run. Logged as "[rising_stars] <ticker> gate
     error: ..." and counted in the new "errors" return field (also
     surfaced in run_rising_stars_job()'s own summary log line).
  3. gate_dilution(): Yahoo no longer sends diluted_average_shares_
     annual to Railway at all (every non-IPO ticker would otherwise
     fail "no_data") - falls back to the balance sheet's own
     "Ordinary Shares Number" annual series (same row TASK 94c's EPS
     resolver uses), read ONLY from fundamentals_data.peek_cached_
     bundle()'s NO-FETCH disk-cache peek - no new Yahoo call. See
     _diluted_shares_fallback_annual()'s own docstring.
"""

import datetime
import math
import os

RISING_STARS_GATES = {
    # Gate 1 - revenue growth.
    "revenue_growth_3yr_cagr_min": 0.25,
    "revenue_growth_recent_ipo_ttm_min": 0.25,
    "revenue_growth_ttm_min_always": 0.15,
    # Gate 2 - gross margin.
    "gross_margin_high": 0.40,
    "gross_margin_low": 0.25,
    # Gate 3b (TASK 90b) - capex scaling.
    "capex_growth_multiple": 2.0,
    "capex_asset_light_threshold": 0.01,
    # Gate 5 - cash runway.
    "runway_min_years": 3.0,
    # Gate 6 - dilution.
    "dilution_max_cagr": 0.06,
    "dilution_max_history_years": 3,
    # Prefilter (free, snapshot-only) - the conditional income-fetch
    # job's own candidate list, BEFORE any of the 6 real gates run.
    "prefilter_revenue_growth_min": 0.25,
    "prefilter_gross_margin_min": 0.25,
    # Ranking top-N.
    "top_n": 20,
    # Score weights (must sum to 1.0 - asserted below).
    "score_weight_growth": 0.30,
    "score_weight_gross_margin": 0.20,
    "score_weight_operating_leverage": 0.20,
    "score_weight_capital_efficiency": 0.15,
    "score_weight_low_dilution": 0.15,
}
assert abs(sum(
    RISING_STARS_GATES[k] for k in RISING_STARS_GATES if k.startswith("score_weight_")
) - 1.0) < 1e-9, "RISING_STARS_GATES score weights must sum to 1.0"

# Conditional income-fetch job constants (nightly_scan.run_rising_
# stars_job()'s own caps) - kept here, alongside the gates, so every
# owner-tunable Rising Stars number lives in one file.
RISING_STARS_MAX_FETCHES_PER_NIGHT = 60
RISING_STARS_FETCH_SPACING_SECONDS = 3.0
RISING_STARS_INCOME_CACHE_MAX_AGE_DAYS = 90
RISING_STARS_JOB_HARD_STOP_HOUR_UTC = 1
RISING_STARS_JOB_HARD_STOP_MINUTE_UTC = 15
# TASK 90g (12 Dec 2026, owner-directed): the old rule stopped the
# WHOLE night's fetch loop on the very first failed/empty income_stmt
# response - one ticker Yahoo has no data for (AHTS.OL: "0 weekly
# bar(s)") was silently killing every other candidate's fetch that
# night. Now a single failure only skips THAT ticker; the loop stops
# early only after this many CONSECUTIVE failures in a row (the real
# "Yahoo is throttling us" signal - a success anywhere resets the
# streak to 0, same convention as nightly_scan.RATE_LIMIT_CONSECUTIVE_
# ABORT_THRESHOLD above it in that file).
RISING_STARS_INCOME_FETCH_CONSECUTIVE_ABORT_THRESHOLD = 5
# A ticker whose income_stmt fetch came back empty/None is remembered
# (rising_stars_store.record_income_fetch_failure()) and skipped on
# sight for this many days, rather than re-trying (and burning a slot
# in the nightly cap) on a ticker that's already shown Yahoo simply
# has nothing for it.
RISING_STARS_EMPTY_FETCH_SKIP_DAYS = 7


def top200_rising_stars_live():
    """The switch - same unset/""/0/off=OFF, 1/on=ON pattern as every
    other TOP200_*_LIVE gate (e.g. top100_engine.top200_risk_reward_
    live()). Re-read on every call, never cached. Claude Code never
    sets this - the owner does, on Railway, only after the Director's
    review and the owner's own approval of the preview this task
    adds."""
    raw = (os.environ.get("TOP200_RISING_STARS_LIVE") or "").strip().lower()
    return raw in ("1", "on")


# -----------------------------------------------------------------
# PART 1 - raw capture (called from nightly_scan.analyze_ticker_
# lite(), zero new Yahoo call - `info`/`cashflow_df` are already in
# that function's own hands when this runs).
# -----------------------------------------------------------------

# Cash-flow-statement row labels for the 5 annual arrays the snapshot
# keeps - local copies, not an import of fcf_valuation_engine's/auto_
# compounder_engine's own label tuples, same "mirror, don't cross-
# import" convention every row-alias list in this codebase already
# follows (each one spelled to match yfinance's own row names).
_OCF_LABELS = (
    "Operating Cash Flow", "Cash Flow From Continuing Operating Activities",
    "totalCashFromOperatingActivities", "Cash Flowsfromusedin Operating Activities Direct",
)
_CAPEX_LABELS = ("Capital Expenditure", "Purchase Of PPE", "capitalExpenditures")
_FCF_LABELS = ("Free Cash Flow", "FreeCashFlow", "Free cash flow", "freeCashFlow")
_DA_LABELS = ("Depreciation And Amortization", "Reconciled Depreciation", "Depreciation")
_SBC_LABELS = ("Stock Based Compensation", "stockBasedCompensation")

_SNAPSHOT_ANNUAL_LABELS = {
    "ocf_annual": _OCF_LABELS, "capex_annual": _CAPEX_LABELS, "fcf_annual": _FCF_LABELS,
    "da_annual": _DA_LABELS, "sbc_annual": _SBC_LABELS,
}

# Latest 4 years where present - the task's own item 1 cap, mirrored
# for the income cache (PART 2 below) so a 3-yr CAGR (needs a value 3
# years back, index 3 in a most-recent-first list) is always
# computable whenever that much history genuinely exists.
_MAX_ANNUAL_YEARS = 4


def _annual_fiscal_years(df):
    """TASK 90c (Director-directed, 4 Dec 2026, fiscal-year alignment
    fix) - the ISO "YYYY-MM-DD" date each of `df`'s own columns
    actually carries, most-recent-first (the SAME order/length
    fcf_valuation_engine._row()'s own values list is in, since both
    walk df.columns in the same order), capped at _MAX_ANNUAL_YEARS so
    a (values, years) pair built from the same df is always the same
    length. None for a missing/empty df - mirrors _row()'s own
    "nothing to capture" contract, and _align_common_fiscal_years()
    below treats a missing years list as "can't verify alignment"."""
    if df is None or getattr(df, "empty", True):
        return None
    out = []
    for c in list(df.columns)[:_MAX_ANNUAL_YEARS]:
        try:
            out.append(c.date().isoformat())
        except Exception:
            out.append(str(c))
    return out or None


def _align_common_fiscal_years(*series):
    """TASK 90c (Director-directed, 4 Dec 2026) - Director review:
    rising_stars_snapshot (cashflow_df, captured every night) and
    rising_stars_income_cache (income_stmt, fetched conditionally and
    cached up to RISING_STARS_INCOME_CACHE_MAX_AGE_DAYS) are refreshed
    on INDEPENDENT schedules. A gate/scoring function that zips two
    annual arrays from different sources index-by-index (index 0 =
    "now", index 2 = "2 years ago") silently assumes both arrays'
    index 0 is the SAME fiscal year - but if one statement rolls
    forward a year before the other is refreshed, that's false, and
    every ratio/CAGR computed from the pair is comparing two different
    fiscal years without anyone knowing.

    `series`: value_list_1, years_list_1, value_list_2, years_list_2,
    [...] - each (values, years) pair already length-matched to each
    other (as this module's own capture functions always build them -
    _annual_fiscal_years() above walks the SAME df.columns _row() own
    values came from). Realigns every series to ONLY the fiscal years
    present in ALL of them, most-recent-first (the latest common year
    becomes index 0 of every returned list - never a raw, possibly-
    mismatched array position; a 2-years-back lookup against the
    realigned lists then falls back the same way _historical_index()
    already does whenever history is short, exactly as before this
    task - only WHICH year "index 0"/"index 2" mean has changed).

    Returns a tuple of aligned value lists, one per input series - all
    of them empty if any input is missing/empty or there is no fiscal
    year common to every series at all, which every caller already
    reads the same way a missing/empty annual array reads: "no_data"."""
    pairs = [(series[i], series[i + 1]) for i in range(0, len(series), 2)]
    if any(not values or not years for values, years in pairs):
        return tuple([] for _ in pairs)
    common = set(pairs[0][1])
    for _, years in pairs[1:]:
        common &= set(years)
    if not common:
        return tuple([] for _ in pairs)
    ordered_common = [y for y in pairs[0][1] if y in common]
    aligned = []
    for values, years in pairs:
        idx_by_year = {y: i for i, y in enumerate(years)}
        aligned.append([values[idx_by_year[y]] for y in ordered_common])
    return tuple(aligned)


def rising_stars_raw_capture(info, cashflow_df, most_recent_quarter):
    """nightly_scan.analyze_ticker_lite()'s own `info`/`cashflow_df`
    (already fetched for every scanned ticker, no new call) plus its
    own already-computed `most_recent_quarter` (same ISO-date value
    the row's own "Most Recent Quarter" field gets, so there is never
    a second, diverging computation of it) -> a dict matching rising_
    stars_store.save_snapshot()'s own row shape (missing "ticker" -
    the caller already has that). A field this ticker's `info`/
    `cashflow_df` doesn't carry is None (NULL once stored) - never a
    fabricated 0."""
    import datetime

    import fcf_valuation_engine

    def _annual(labels):
        values = fcf_valuation_engine._row(cashflow_df, labels)
        return values[:_MAX_ANNUAL_YEARS] if values else None

    # TASK 90d (4 Dec 2026): the IPO-aware dilution gate's own listing-
    # date input - info["firstTradeDateEpochUtc"] is the SAME free
    # `info` object already in hand, no new call. Stored as a plain
    # "YYYY-MM-DD" string (never a fabricated date when the field is
    # missing/malformed).
    first_trade_date = None
    _ftd_epoch = info.get("firstTradeDateEpochUtc")
    if isinstance(_ftd_epoch, (int, float)):
        try:
            first_trade_date = datetime.datetime.fromtimestamp(
                _ftd_epoch, tz=datetime.timezone.utc).date().isoformat()
        except (ValueError, OSError, OverflowError):
            first_trade_date = None

    out = {
        "total_revenue": info.get("totalRevenue"),
        "revenue_growth": info.get("revenueGrowth"),
        "gross_margins": info.get("grossMargins"),
        "operating_margins": info.get("operatingMargins"),
        "total_cash": info.get("totalCash"),
        "shares_outstanding": info.get("sharesOutstanding"),
        "operating_cashflow": info.get("operatingCashflow"),
        "free_cashflow": info.get("freeCashflow"),
        "most_recent_quarter": most_recent_quarter,
        "company_name": info.get("longName") or info.get("shortName") or None,
        "first_trade_date": first_trade_date,
    }
    for field, labels in _SNAPSHOT_ANNUAL_LABELS.items():
        out[field] = _annual(labels)
    # TASK 90c (4 Dec 2026): all 5 annual arrays above come from this
    # SAME cashflow_df, so one shared fiscal-year label list (its own
    # columns) covers every one of them - see _annual_fiscal_years()'s
    # own docstring for why this is captured at all.
    out["snapshot_fiscal_years"] = _annual_fiscal_years(cashflow_df)
    return out


# -----------------------------------------------------------------
# PART 2 - prefilter (free, snapshot-only) + eligibility (same
# universes/fund/dedupe exclusions as the Top 200).
# -----------------------------------------------------------------

def eligible_candidates(log=print):
    """{ticker: row} for every ticker that would be eligible to win a
    Top 200 slot tonight - reused wholesale from top100_engine.
    _build_best_by_ticker() (itself built from _eligible_scan_
    payloads()'s own universe list) rather than re-deriving the
    universe/fund/duplicate-listing rules a second time - this
    task's own item 7/PART 2's own "same universes... same fund/
    duplicate-listing exclusions as the Top 200" requirement, and
    this codebase's own established "reuse, don't re-derive"
    precedent (see top100_render.py importing top100_engine.
    _resolve_universe() for the same reasoning). Pure read - never
    writes to top100_store, never affects Top 200 selection itself
    (top100_engine.select_top100_pool() builds its own, SEPARATE
    call of this same function, exactly as every existing shadow-
    simulation caller already does)."""
    import top100_engine

    best_by_ticker, _ = top100_engine._build_best_by_ticker(log=log)
    return best_by_ticker


def prefilter_survivors(log=print):
    """Tickers from eligible_candidates() whose rising_stars_snapshot
    passes the FREE prefilter (item 2's own "Pre-filter (free, from
    the snapshot)" rule): revenueGrowth >= RISING_STARS_GATES[
    "prefilter_revenue_growth_min"] AND grossMargins >= RISING_
    STARS_GATES["prefilter_gross_margin_min"]. A ticker with no
    snapshot at all, or a missing revenue_growth/gross_margins field
    on it, never passes (never guessed) - the task's own "missing
    data = fail" rule applies here too, even though this prefilter
    isn't one of the 6 numbered gates. Returns a sorted list of
    tickers (sorted for determinism - a nightly fetch order that
    never silently varies run to run)."""
    import rising_stars_store

    candidates = eligible_candidates(log=log)
    snapshots = rising_stars_store.all_snapshots()
    out = []
    for ticker in candidates:
        snap = snapshots.get(ticker)
        if not snap:
            continue
        rg, gm = snap.get("revenue_growth"), snap.get("gross_margins")
        if rg is None or gm is None:
            continue
        if rg >= RISING_STARS_GATES["prefilter_revenue_growth_min"] \
                and gm >= RISING_STARS_GATES["prefilter_gross_margin_min"]:
            out.append(ticker)
    return sorted(out)


def income_cache_needs_refresh(cache_entry, current_most_recent_quarter, now_iso=None):
    """True when `cache_entry` (rising_stars_store.get_income_cache()'s
    own dict, or None) should be (re)fetched tonight: never cached at
    all, the cache is older than RISING_STARS_INCOME_CACHE_MAX_AGE_
    DAYS, or the company has reported a newer quarter since the cache
    was built (current_most_recent_quarter, from tonight's own
    snapshot, is a later date than the cache's own most_recent_
    quarter_at_fetch) - item 2's own 3 staleness conditions, each
    checked independently (any one true triggers a refetch).

    `now_iso`: test seam - defaults to the real current UTC time."""
    from datetime import datetime, timedelta, timezone

    if cache_entry is None:
        return True
    now = datetime.fromisoformat(now_iso) if now_iso else datetime.now(timezone.utc)
    fetched_at = cache_entry.get("fetched_at")
    try:
        fetched_dt = datetime.fromisoformat(fetched_at) if fetched_at else None
    except ValueError:
        fetched_dt = None
    if fetched_dt is None or (now - fetched_dt) > timedelta(days=RISING_STARS_INCOME_CACHE_MAX_AGE_DAYS):
        return True
    cached_mrq = cache_entry.get("most_recent_quarter_at_fetch")
    if current_most_recent_quarter and cached_mrq and current_most_recent_quarter > cached_mrq:
        return True
    return False


def income_fetch_recently_failed(failure_entry, now_iso=None):
    """TASK 90g (12 Dec 2026): True when `failure_entry` (rising_stars_
    store.get_income_fetch_failure()'s own dict, or None) records a
    failed/empty income_stmt fetch within the last RISING_STARS_EMPTY_
    FETCH_SKIP_DAYS days - the nightly job's own signal to skip this
    ticker on sight tonight rather than re-trying (and burning a fetch
    slot) on a ticker that already came back empty recently. A None
    entry (never failed, or the 7 days have passed since the entry
    was last recorded) returns False, same "fail open to re-try"
    convention as income_cache_needs_refresh() above.

    `now_iso`: test seam - defaults to the real current UTC time."""
    from datetime import datetime, timedelta, timezone

    if failure_entry is None:
        return False
    now = datetime.fromisoformat(now_iso) if now_iso else datetime.now(timezone.utc)
    failed_at = failure_entry.get("failed_at")
    try:
        failed_dt = datetime.fromisoformat(failed_at) if failed_at else None
    except ValueError:
        failed_dt = None
    if failed_dt is None:
        return False
    return (now - failed_dt) <= timedelta(days=RISING_STARS_EMPTY_FETCH_SKIP_DAYS)


# Income-statement row labels for the conditional fetch job's own 5
# cached arrays - _REVENUE_LABELS/_OPERATING_INCOME_LABELS/_GROSS_
# PROFIT_LABELS mirror fcf_valuation_engine.py's own tuples exactly
# (same "mirror, don't cross-import" convention); _RD_LABELS/_DILUTED_
# SHARES_LABELS are new (R&D/Diluted Average Shares have no existing
# alias list anywhere in this codebase - auto_compounder_engine.
# _ROW_ALIASES's own "diluted_average_shares" entry is mirrored here).
_REVENUE_LABELS = ("Total Revenue", "Revenue", "Operating Revenue", "totalRevenue")
_OPERATING_INCOME_LABELS = ("Operating Income", "Total Operating Income As Reported")
_GROSS_PROFIT_LABELS = ("Gross Profit", "grossProfit")
_RD_LABELS = ("Research And Development", "Research Development")
_DILUTED_SHARES_LABELS = ("Diluted Average Shares", "Basic Average Shares")

_INCOME_CACHE_ANNUAL_LABELS = {
    "total_revenue_annual": _REVENUE_LABELS, "gross_profit_annual": _GROSS_PROFIT_LABELS,
    "operating_income_annual": _OPERATING_INCOME_LABELS,
    "research_and_development_annual": _RD_LABELS,
    "diluted_average_shares_annual": _DILUTED_SHARES_LABELS,
}


def extract_income_annual_fields(income_df):
    """nightly_scan.run_rising_stars_job()'s own fetched `income_df`
    (tk.income_stmt, for a pre-filter survivor whose cache needed
    refreshing) -> a dict matching rising_stars_store.save_income_
    cache()'s own `fields` shape - the 5 annual arrays (latest 4
    years where present), None for any row this statement doesn't
    carry (never fabricated)."""
    import fcf_valuation_engine

    out = {}
    for field, labels in _INCOME_CACHE_ANNUAL_LABELS.items():
        values = fcf_valuation_engine._row(income_df, labels)
        out[field] = values[:_MAX_ANNUAL_YEARS] if values else None
    # TASK 90c (4 Dec 2026): all 5 annual arrays above come from this
    # SAME income_df, so one shared fiscal-year label list covers
    # every one of them - see _annual_fiscal_years()'s own docstring.
    out["income_fiscal_years"] = _annual_fiscal_years(income_df)
    return out


def extract_balance_sheet_shares_annual(balance_df):
    """TASK 90f (Director-directed, owner-approved, 10 Dec 2026, FIX -
    live-verified 10 Dec: the Rising Stars tab went empty right after
    TASK 97's fundamentals_data.BUNDLE_VERSION 11->12 bump, because
    gate_dilution()'s own TASK 90e fallback (_diluted_shares_fallback_
    annual(), below) depended on fundamentals_data.peek_cached_
    bundle() - a disk cache the version bump silently invalidated for
    every ticker at once): nightly_scan.run_rising_stars_job() now
    fetches tk.balance_sheet itself, in the SAME capped per-ticker
    loop it already uses for tk.income_stmt, and extracts this exact
    "Ordinary Shares Number" annual series (the same row auto_
    compounder_engine._ROW_ALIASES["ordinary_shares_number"]/_diluted_
    shares_fallback_annual() already know how to read, just from a
    statement this module fetches and caches itself now, instead of
    reaching into whatever bundle happens to be sitting in another
    module's disk cache). The result is stored under the income
    cache's own existing "diluted_average_shares_annual" column (see
    rising_stars_store._INCOME_CACHE_ANNUAL_FIELDS) - gate_dilution()
    already prefers that key over the fallback (its own line 1
    `_annual_or_none(data, "diluted_average_shares_annual")`), so no
    gate code changes at all; this fix only ever changes WHERE that
    key's value comes from.

    Returns None (never an empty list) when the statement carries no
    usable "Ordinary Shares Number" row at all."""
    import auto_compounder_engine

    series = auto_compounder_engine._series(balance_df, "ordinary_shares_number")
    if not series:
        return None
    values = [v for _, v in series][:_MAX_ANNUAL_YEARS]
    return values if any(v for v in values) else None


def build_ranked_rows(ranked, all_data):
    """TASK 90f: pre-evaluates each `ranked` entry's own gate values
    (rising_stars_engine.ranked_rising_stars()'s own top-N list) into
    one flat, JSON-serializable row per ticker - called ONCE, at
    nightly-job time (nightly_scan.run_rising_stars_job()), so the
    saved run (rising_stars_store.save_ranked_run()) carries
    everything top100_render._rising_stars_dataframe() needs without
    ever calling evaluate_gates() again at render time. Gate-value
    dicts that still need per-language formatting at render time
    (op_margin_value/runway_value) are kept RAW here, not pre-
    formatted - i18n text stays a render-time concern (EN/ES), never
    baked into the saved row. Same column shape/derivation top100_
    render._rising_stars_dataframe() used to compute inline before
    this task."""
    rows = []
    for i, r in enumerate(ranked, start=1):
        ticker = r["ticker"]
        data = all_data.get(ticker, {})
        gates = evaluate_gates(data)["gates"]
        owner_earnings_value = gates["owner_earnings_before_growth"]["value"]
        owner_earnings = owner_earnings_value["owner_earnings"][0] if owner_earnings_value else None
        rows.append({
            "rank": i,
            "ticker": ticker,
            "company_name": data.get("company_name") or "",
            "score": r["score"],
            "revenue_growth": (data.get("revenue_growth") * 100) if data.get("revenue_growth") is not None else None,
            "gross_margin": (data.get("gross_margins") * 100) if data.get("gross_margins") is not None else None,
            "owner_earnings": owner_earnings,
            "op_margin_value": gates["operating_margin_improvement"]["value"],
            "runway_value": gates["cash_runway"]["value"],
            "dilution_pct": (
                gates["dilution"]["value"].get("dilution_cagr") * 100
                if gates["dilution"]["value"] and gates["dilution"]["value"].get("dilution_cagr") is not None
                else None
            ),
        })
    return rows


def rising_stars_changes(current=None, previous=None):
    """TASK 99 (Director-directed, owner-approved, 10 Dec 2026) - the
    Rising Stars tab's own "what changed" box. {"new": [{"ticker"},
    ...], "dropped": [{"ticker"}, ...]} - diffs the CURRENT saved
    Rising Stars run's own top-N tickers against the PREVIOUS one
    (rising_stars_store.get_saved_run()/get_previous_saved_run(),
    extended by this same task to keep 2 runs instead of 1 - see that
    module's own docstring).

    `current`/`previous` default to those two store reads when
    omitted (tests pass their own fixtures instead). {"new": [],
    "dropped": []} whenever either run is missing (fewer than two
    nights' worth of saved runs yet) - never a guessed diff against a
    run that doesn't exist."""
    import rising_stars_store

    current = rising_stars_store.get_saved_run() if current is None else current
    previous = rising_stars_store.get_previous_saved_run() if previous is None else previous
    if not current or not previous:
        return {"new": [], "dropped": []}

    current_tickers = {r["ticker"] for r in (current.get("rows") or [])}
    previous_tickers = {r["ticker"] for r in (previous.get("rows") or [])}
    new = [{"ticker": t} for t in sorted(current_tickers - previous_tickers)]
    dropped = [{"ticker": t} for t in sorted(previous_tickers - current_tickers)]
    return {"new": new, "dropped": dropped}


# -----------------------------------------------------------------
# PART 3 - the 6 gates. Each takes one merged `data` dict (a
# snapshot dict, optionally updated with an income_cache dict's own
# fields under their OWN keys, plus the pre-computed "shares_now"
# convenience alias - see evaluate_gates() below for how the two are
# merged) and returns {"passed": bool, "reason": str, "value": ...}.
# "reason" is always one of "no_data"/"ok"/"below_threshold" - "no_
# data" whenever a required input is missing, per the task's own
# explicit rule (a gate with missing data fails, it never guesses).
# -----------------------------------------------------------------

def _annual_or_none(data, key):
    v = data.get(key)
    return v if isinstance(v, list) and v else None


def _historical_index(n_years_available, years_back):
    """"2 years ago" (or any fixed years_back), falling back to the
    EARLIEST available year when the series is shorter than that -
    items 2/4's own "earliest year if newer" rule. None if there is
    no history at all (n_years_available == 0)."""
    if n_years_available <= 0:
        return None
    return min(years_back, n_years_available - 1)


def gate_revenue_growth(data):
    """TASK 90e (Director-directed, owner-approved, 5 Dec 2026, CRASH
    FIX - verified live 5 Dec 00:36 UTC: "'>=' not supported between
    instances of 'complex' and 'float'", the whole nightly run lost):
    revenue_annual[0]/revenue_annual[3] raised to a fractional power
    (1/3) returns a COMPLEX number whenever the ratio is negative -
    i.e. whenever exactly one of the two years is a loss/negative-
    revenue figure (the other positive). A negative revenue_annual[3]
    alone used to slip past the old guard (which only ever checked
    "not in (None, 0)" - True for a negative value too). Both years
    must now be POSITIVE (not just non-zero) before the power is
    taken - "no_data" otherwise, same as every other gate's own
    missing-input rule; never guessed, never silently coerced to a
    real number (e.g. via abs())."""
    g = RISING_STARS_GATES
    revenue_annual = _annual_or_none(data, "total_revenue_annual")
    ttm_growth = data.get("revenue_growth")
    has_3y_history = revenue_annual is not None and len(revenue_annual) >= 4 \
        and revenue_annual[3] not in (None, 0)
    if has_3y_history:
        if revenue_annual[0] is None or revenue_annual[0] <= 0 or revenue_annual[3] <= 0:
            return {"passed": False, "reason": "no_data", "value": None}
        cagr_3y = (revenue_annual[0] / revenue_annual[3]) ** (1 / 3) - 1
        if ttm_growth is None:
            return {"passed": False, "reason": "no_data", "value": None}
        passed = cagr_3y >= g["revenue_growth_3yr_cagr_min"] \
            and ttm_growth >= g["revenue_growth_ttm_min_always"]
        return {"passed": passed, "reason": "ok" if passed else "below_threshold",
                "value": {"cagr_3y": cagr_3y, "ttm_growth": ttm_growth}}
    # Recent-IPO fallback: no 3-year revenue history on file.
    if ttm_growth is None:
        return {"passed": False, "reason": "no_data", "value": None}
    passed = ttm_growth >= g["revenue_growth_recent_ipo_ttm_min"]
    return {"passed": passed, "reason": "ok" if passed else "below_threshold",
            "value": {"ttm_growth": ttm_growth, "recent_ipo_fallback": True}}


def gate_gross_margin(data):
    g = RISING_STARS_GATES
    gm_now = data.get("gross_margins")
    if gm_now is None:
        return {"passed": False, "reason": "no_data", "value": None}
    if gm_now >= g["gross_margin_high"]:
        return {"passed": True, "reason": "ok", "value": {"gross_margin_now": gm_now}}
    gp_annual = _annual_or_none(data, "gross_profit_annual")
    rev_annual = _annual_or_none(data, "total_revenue_annual")
    if gm_now >= g["gross_margin_low"] and gp_annual and rev_annual:
        idx = _historical_index(min(len(gp_annual), len(rev_annual)), 2)
        if idx is not None and rev_annual[idx]:
            gm_past = gp_annual[idx] / rev_annual[idx]
            passed = gm_now > gm_past
            return {"passed": passed, "reason": "ok" if passed else "below_threshold",
                    "value": {"gross_margin_now": gm_now, "gross_margin_past": gm_past}}
    return {"passed": False, "reason": "no_data" if gm_now < g["gross_margin_low"] else "below_threshold",
            "value": {"gross_margin_now": gm_now}}


def gate_owner_earnings_before_growth(data):
    """TASK 90d (Director-directed, owner-approved, 4 Dec 2026, "R&D
    trap" fix - owner's gate funnel showed 152 -> 13 at this gate,
    almost entirely a MISSING R&D series, not a real failure): a
    missing R&D series (research_and_development_annual is None - many
    companies, especially non-tech ones, simply carry no R&D line item
    at all) is treated as R&D = 0 for every year, NOT "no_data" - R&D
    is added back ON TOP of OCF, so its absence means "nothing to add
    back", never "nothing to compute". OCF or D&A missing is still
    "no_data" - those are the genuinely required inputs this gate can't
    run without. "no_data"'s own value names which one is missing, for
    the near-miss list's own display (TASK 90d item 3).

    TASK 90c (4 Dec 2026): ocf_annual/da_annual always come from the
    SAME snapshot fetch (cashflow_df), so they're always mutually
    aligned already - only rd_annual (income-cache-sourced, refreshed
    on an independent schedule) can be a fiscal year out of step with
    them. When both sources' own fiscal-year label lists are on file,
    rd is realigned to the years actually common to both statements
    before being zipped against ocf/da; no common year at all falls
    back to treating R&D as absent (this gate's own existing "missing
    R&D = 0" rule), rather than failing the gate over an optional
    input two out-of-step fetch nights happen to share no overlap for.
    Missing fiscal-year labels on one/both sources (an older snapshot/
    cache row captured before this task) falls back to the original,
    purely positional combination - unchanged until that row's own
    next refresh backfills the labels."""
    ocf_annual = _annual_or_none(data, "ocf_annual")
    da_annual = _annual_or_none(data, "da_annual")
    if not ocf_annual:
        return {"passed": False, "reason": "no_data", "value": {"missing": "OCF"}}
    if not da_annual:
        return {"passed": False, "reason": "no_data", "value": {"missing": "D&A"}}
    rd_annual = _annual_or_none(data, "research_and_development_annual")

    aligned_ocf, aligned_da, aligned_rd = ocf_annual, da_annual, rd_annual
    if rd_annual is not None:
        snap_years = data.get("snapshot_fiscal_years")
        income_years = data.get("income_fiscal_years")
        if snap_years and income_years:
            a_ocf, a_da, a_rd = _align_common_fiscal_years(
                ocf_annual, snap_years, da_annual, snap_years, rd_annual, income_years)
            if a_ocf:
                aligned_ocf, aligned_da, aligned_rd = a_ocf, a_da, a_rd
            else:
                aligned_rd = None

    n = min(len(aligned_ocf), len(aligned_da), len(aligned_rd)) if aligned_rd is not None \
        else min(len(aligned_ocf), len(aligned_da))
    series = [aligned_ocf[i] + (aligned_rd[i] if aligned_rd is not None else 0.0) - aligned_da[i]
              for i in range(n)]
    if series[0] > 0:
        return {"passed": True, "reason": "ok", "value": {"owner_earnings": series}}
    if n >= 3 and series[0] > series[1] > series[2]:
        return {"passed": True, "reason": "ok", "value": {"owner_earnings": series}}
    return {"passed": False, "reason": "below_threshold", "value": {"owner_earnings": series}}


def gate_capex_scaling(data):
    """Gate 3b (TASK 90b, Director-directed, owner-approved, 3 Dec
    2026) - run AFTER gate 3 (gate_owner_earnings_before_growth,
    unchanged), as a SEPARATE check: a capex-heavy grower whose OCF
    never turns positive and whose owner-earnings series isn't
    monotonically improving (so it never passes gate 3 either branch)
    can still be assessed on whether its capex is scaling sensibly
    against revenue, rather than being judged only on gate 3's own
    narrower OCF-based test.

    Reads `capex_annual` (snapshot, from cashflow_df - free, already
    captured) and `total_revenue_annual` (income_cache), same "latest
    4 years where present, most-recent-first" shape every other 2-
    years-back gate already reads; aligned POSITIONALLY (index i =
    the same fiscal year across both statements), same convention
    gate_operating_margin_improvement()/gate_owner_earnings_before_
    growth() already use when combining an income-cache field with a
    snapshot field - there is no literal per-value fiscal-year date to
    cross-check against, only each statement's own most-recent-first
    annual order.

    PASSES if EITHER:
      a) capex intensity (|capex| / revenue) is LOWER now than 2 years
         ago (or the earliest available year, same _historical_index()
         fallback every other 2-years-back gate uses) - Yahoo's own
         capex figure is a cash OUTFLOW (negative), so abs() is used
         throughout, never the raw signed value;
      b) revenue growth over the same 2 years is at least
         capex_growth_multiple x capex growth over the same 2 years
         (both computed from abs(capex), same reasoning).
    Also PASSES (nothing to scale) when capex intensity is below
    capex_asset_light_threshold in BOTH years (asset-light company).
    Missing capex_annual/total_revenue_annual, or a usable value within
    them (None/zero revenue, zero capex in the historical year with a
    non-asset-light later year, which would require dividing by zero
    capex growth), FAILS with reason "no_data" - never guessed, same
    rule as every other gate.

    TASK 90c (4 Dec 2026): capex_annual (snapshot) and total_revenue_
    annual (income cache) are refreshed on independent schedules, so
    - unlike this docstring's own older note above about "no literal
    per-value fiscal-year date to cross-check against" - they now DO
    each carry one (snapshot_fiscal_years/income_fiscal_years). When
    both are on file, "now"/"2 years ago" are resolved by the fiscal
    year actually common to both statements, never a raw array
    position; no common year at all is "no_data", same as a missing
    array. Missing fiscal-year labels on one/both sources (an older
    snapshot/cache row from before this task) falls back to the
    original positional combination - unchanged until that row's own
    next refresh backfills the labels."""
    g = RISING_STARS_GATES
    capex_annual = _annual_or_none(data, "capex_annual")
    rev_annual = _annual_or_none(data, "total_revenue_annual")
    if not capex_annual or not rev_annual:
        return {"passed": False, "reason": "no_data", "value": None}

    snap_years = data.get("snapshot_fiscal_years")
    income_years = data.get("income_fiscal_years")
    if snap_years and income_years:
        aligned_capex, aligned_rev = _align_common_fiscal_years(
            capex_annual, snap_years, rev_annual, income_years)
        if not aligned_capex:
            return {"passed": False, "reason": "no_data", "value": None}
    else:
        aligned_capex, aligned_rev = capex_annual, rev_annual

    idx = _historical_index(min(len(aligned_capex), len(aligned_rev)), 2)
    if idx is None:
        return {"passed": False, "reason": "no_data", "value": None}
    capex_now, capex_past = aligned_capex[0], aligned_capex[idx]
    rev_now, rev_past = aligned_rev[0], aligned_rev[idx]
    if capex_now is None or capex_past is None or not rev_now or not rev_past:
        return {"passed": False, "reason": "no_data", "value": None}

    intensity_now = abs(capex_now) / rev_now
    intensity_past = abs(capex_past) / rev_past
    value = {"capex_intensity_now": intensity_now, "capex_intensity_past": intensity_past}

    if intensity_now < g["capex_asset_light_threshold"] and intensity_past < g["capex_asset_light_threshold"]:
        value["asset_light"] = True
        return {"passed": True, "reason": "ok", "value": value}

    if intensity_now < intensity_past:
        return {"passed": True, "reason": "ok", "value": value}

    if not capex_past:
        return {"passed": False, "reason": "no_data", "value": value}
    revenue_growth_2y = rev_now / rev_past - 1
    capex_growth_2y = abs(capex_now) / abs(capex_past) - 1
    value["revenue_growth_2y"] = revenue_growth_2y
    value["capex_growth_2y"] = capex_growth_2y
    passed = revenue_growth_2y >= g["capex_growth_multiple"] * capex_growth_2y
    return {"passed": passed, "reason": "ok" if passed else "below_threshold", "value": value}


def gate_operating_margin_improvement(data):
    om_now = data.get("operating_margins")
    oi_annual = _annual_or_none(data, "operating_income_annual")
    rev_annual = _annual_or_none(data, "total_revenue_annual")
    if om_now is None or not oi_annual or not rev_annual:
        return {"passed": False, "reason": "no_data", "value": None}
    idx = _historical_index(min(len(oi_annual), len(rev_annual)), 2)
    if idx is None or not rev_annual[idx]:
        return {"passed": False, "reason": "no_data", "value": None}
    om_past = oi_annual[idx] / rev_annual[idx]
    passed = om_now > om_past
    return {"passed": passed, "reason": "ok" if passed else "below_threshold",
            "value": {"operating_margin_now": om_now, "operating_margin_past": om_past}}


def gate_cash_runway(data):
    g = RISING_STARS_GATES
    fcf = data.get("free_cashflow")
    cash = data.get("total_cash")
    if fcf is None:
        return {"passed": False, "reason": "no_data", "value": None}
    if fcf >= 0:
        return {"passed": True, "reason": "ok", "value": {"fcf": fcf, "runway_years": None}}
    if cash is None:
        return {"passed": False, "reason": "no_data", "value": {"fcf": fcf}}
    runway_years = cash / (-fcf)
    passed = runway_years >= g["runway_min_years"]
    return {"passed": passed, "reason": "ok" if passed else "below_threshold",
            "value": {"fcf": fcf, "runway_years": runway_years}}


def _years_since_listing(data):
    """Years between `first_trade_date` and `most_recent_quarter` (the
    company-specific "as of" reference every 2-years-back gate in this
    module already treats as "now") - None when either date is
    missing/unparseable, so the IPO-aware dilution fix below falls
    straight through to its original, unrestricted behaviour."""
    first_trade_date = data.get("first_trade_date")
    as_of = data.get("most_recent_quarter")
    if not first_trade_date or not as_of:
        return None
    try:
        listed = datetime.date.fromisoformat(str(first_trade_date)[:10])
        now = datetime.date.fromisoformat(str(as_of)[:10])
    except ValueError:
        return None
    return (now - listed).days / 365.25


def _diluted_shares_fallback_annual(data):
    """TASK 90e (Director-directed, owner-approved, 5 Dec 2026):
    Yahoo no longer sends diluted_average_shares_annual to Railway at
    all (verified live - [eps_diag] has_diluted_avg_shares=False on
    every ticker), so gate_dilution() below would fail "no_data" for
    every non-IPO company even without the gate_revenue_growth crash.
    Falls back to the balance sheet's own "Ordinary Shares Number"
    annual series - the SAME row TASK 94c's EPS resolver already uses
    (auto_compounder_engine._ROW_ALIASES["ordinary_shares_number"]).

    NO NEW YAHOO CALL: `data["ticker"]` (every snapshot dict carries
    one - rising_stars_store._snapshot_row_to_dict()'s own shape) is
    looked up ONLY via fundamentals_data.peek_cached_bundle() - a
    read-only, NO-FETCH peek at whatever fundamentals bundle already
    happens to be cached on disk for that ticker (e.g. from a user
    having viewed its Deep Dive page), NEVER a live fetch of its own -
    the exact same convention the Admin Dashboard's operating-income
    audit already relies on. Imported locally (not at module level)
    to keep this module's own "pure, 3-source-only" contract visibly
    scoped to this one deliberate exception, same reasoning
    fundamentals_data._log_eps_diag()'s own local auto_compounder_
    engine import already follows.

    Returns None (no fallback available) when there's no ticker on
    `data`, no cached bundle for it at all, or that bundle's balance
    sheet carries no "Ordinary Shares Number" row with any non-null
    value - gate_dilution() then falls through to its original "no_
    data" behaviour, exactly as before this task."""
    ticker = data.get("ticker")
    if not ticker:
        return None
    import fundamentals_data
    bundle = fundamentals_data.peek_cached_bundle(ticker)
    if not bundle:
        return None
    import auto_compounder_engine
    series = auto_compounder_engine._series(bundle.get("balance"), "ordinary_shares_number")
    if not series:
        return None
    values = [v for _, v in series][:_MAX_ANNUAL_YEARS]
    return values if any(v for v in values) else None


def gate_dilution(data):
    """TASK 90d (Director-directed, owner-approved, 4 Dec 2026, "IPO
    dilution artifact" fix - owner's gate funnel showed 4 -> 0 at this
    gate, every near miss a recent IPO whose pre-listing share count
    was tiny next to its post-listing one): never count a recent IPO's
    OWN share-count jump as dilution.

    When `_years_since_listing()` is available and LESS than
    dilution_max_history_years, the lookback is restricted to AT MOST
    the number of years actually elapsed since listing - never reaching
    back into a pre-IPO annual column, whose share count reflects the
    company's PRE-listing cap table, not genuine post-IPO dilution:
      - listed < 1 year ago (no annual column is safely ALL post-
        listing) -> compare shares_now directly against the single most
        recent annual column (no exponent - a sub-1-year span would
        make any annualised rate wildly unstable) - "sharesOutstanding
        now vs the first post-listing annual figure".
      - listed >= 1 year ago -> the normal annualised CAGR formula,
        with the lookback capped at floor(years_since_listing).
      - no usable post-listing comparison at all (no annual data, or a
        zero/negative share count) -> PASSES with reason "recent_ipo" -
        shown as such in the funnel/near-miss list, never counted as a
        dilution failure.
    Unchanged (no first_trade_date/most_recent_quarter on file, or
    listed >= dilution_max_history_years ago - e.g. a long-listed heavy
    diluter) -> the original, unrestricted behaviour.

    TASK 90e (5 Dec 2026): when diluted_average_shares_annual is
    missing (now the common case - see _diluted_shares_fallback_
    annual()'s own docstring), falls back to the balance-sheet
    "Ordinary Shares Number" annual series. Every branch below reads
    `diluted_annual` the same way regardless of which source it came
    from - no other change to this gate's own logic."""
    g = RISING_STARS_GATES
    shares_now = data.get("shares_outstanding")
    diluted_annual = _annual_or_none(data, "diluted_average_shares_annual")
    if not diluted_annual:
        diluted_annual = _diluted_shares_fallback_annual(data)
    if shares_now is None:
        return {"passed": False, "reason": "no_data", "value": {"missing": "shares_outstanding"}}

    years_since_listing = _years_since_listing(data)
    if years_since_listing is not None and years_since_listing < g["dilution_max_history_years"]:
        if years_since_listing < 1:
            if diluted_annual and diluted_annual[0] and diluted_annual[0] > 0 and shares_now > 0:
                cagr = shares_now / diluted_annual[0] - 1
                passed = cagr <= g["dilution_max_cagr"]
                return {"passed": passed, "reason": "ok" if passed else "below_threshold",
                        "value": {"dilution_cagr": cagr, "years": 1, "recent_ipo": True}}
            return {"passed": True, "reason": "recent_ipo", "value": {"recent_ipo": True}}
        n = min(len(diluted_annual), g["dilution_max_history_years"], math.floor(years_since_listing)) \
            if diluted_annual else 0
        if n < 1:
            return {"passed": True, "reason": "recent_ipo", "value": {"recent_ipo": True}}
        shares_past = diluted_annual[n - 1]
        if not shares_past or shares_past <= 0 or shares_now <= 0:
            return {"passed": True, "reason": "recent_ipo", "value": {"recent_ipo": True}}
        cagr = (shares_now / shares_past) ** (1 / n) - 1
        passed = cagr <= g["dilution_max_cagr"]
        return {"passed": passed, "reason": "ok" if passed else "below_threshold",
                "value": {"dilution_cagr": cagr, "years": n, "recent_ipo": True}}

    if not diluted_annual:
        return {"passed": False, "reason": "no_data", "value": {"missing": "diluted_average_shares"}}
    n = min(len(diluted_annual), g["dilution_max_history_years"])
    shares_past = diluted_annual[n - 1]
    if not shares_past or shares_past <= 0 or shares_now <= 0:
        return {"passed": False, "reason": "no_data", "value": {"missing": "diluted_average_shares"}}
    cagr = (shares_now / shares_past) ** (1 / n) - 1
    passed = cagr <= g["dilution_max_cagr"]
    return {"passed": passed, "reason": "ok" if passed else "below_threshold",
            "value": {"dilution_cagr": cagr, "years": n}}


# Order matters - this is the funnel's own "in order" sequence (item
# 3's own "Owner-only 'Gate funnel' expander: count passing each gate
# in order"). A near-miss (failed exactly one gate) is identified by
# running EVERY gate regardless of an earlier failure - never short-
# circuiting - so "which one" is always knowable.
GATE_FUNCTIONS = [
    ("revenue_growth", gate_revenue_growth),
    ("gross_margin", gate_gross_margin),
    ("owner_earnings_before_growth", gate_owner_earnings_before_growth),
    ("capex_scaling", gate_capex_scaling),
    ("operating_margin_improvement", gate_operating_margin_improvement),
    ("cash_runway", gate_cash_runway),
    ("dilution", gate_dilution),
]


def evaluate_gates(snapshot, income_cache=None):
    """Merges `snapshot` (rising_stars_store.get_snapshot()'s own
    dict) with `income_cache` (rising_stars_store.get_income_cache()'s
    own dict, or None for a ticker never fetched) and runs every gate
    in GATE_FUNCTIONS, in order, without short-circuiting. Returns
    {"gates": {name: gate_result, ...}, "passed_all": bool, "failed_
    gates": [names...]}."""
    data = dict(snapshot or {})
    if income_cache:
        for k, v in income_cache.items():
            if k not in ("ticker",):
                data[k] = v
    results = {}
    failed = []
    for name, fn in GATE_FUNCTIONS:
        r = fn(data)
        results[name] = r
        if not r["passed"]:
            failed.append(name)
    return {"gates": results, "passed_all": not failed, "failed_gates": failed}


# -----------------------------------------------------------------
# PART 4 - ranking (percentile within survivors).
# -----------------------------------------------------------------

def _percentile_rank(values, value, higher_is_better=True):
    """0-100 percentile of `value` within `values` (a list, `value`
    included) - the fraction of the OTHER values it's >= (or <=, when
    higher_is_better is False), scaled to 0-100. A single-survivor
    list always returns 100.0 (nothing to rank against)."""
    n = len(values)
    if n <= 1:
        return 100.0
    if higher_is_better:
        rank = sum(1 for v in values if value >= v)
    else:
        rank = sum(1 for v in values if value <= v)
    return 100.0 * (rank - 1) / (n - 1)


def rising_stars_score(survivor_data):
    """`survivor_data`: {ticker: merged gate-input dict (same shape
    evaluate_gates() builds)} for every ticker that passed ALL 6
    gates. Returns {ticker: {"score": 0-100, "inputs": {...}}},
    percentile-ranked within survivors on 5 inputs (item 4's own
    weights, RISING_STARS_GATES["score_weight_*"]):
      - growth: revenue_growth (TTM, higher better).
      - gross margin level+trend (TASK 90b Addition B, 3 Dec 2026):
        0.5 x percentile(gross margin now) + 0.5 x percentile(gross
        margin now - 2 years ago) - when the 2-years-ago margin isn't
        available, the level percentile alone is used (no trend
        penalty for missing history, unlike capital efficiency below).
      - operating-margin improvement: operating_margins - the 2-
        years-ago (or earliest) figure gate_operating_margin_
        improvement() already computed (higher better).
      - capital efficiency: revenue added over 2y / (R&D + abs(capex)
        - D&A) over 2y (higher better) - abs(capex) (TASK 90b Addition
        A fix, 3 Dec 2026): Yahoo's own capex figure is a cash OUTFLOW
        (negative), so using it unsigned here SUBTRACTED capex instead
        of adding it, giving capex-heavy growers an understated (often
        <= 0, so excluded) spend figure. None (excluded from ranking,
        treated as the WORST percentile for that input) when either
        side can't be computed.
      - low dilution: the dilution CAGR gate_dilution() already
        computed (LOWER is better - higher_is_better=False).
    A single survivor always scores 100 (nothing to out-rank)."""
    g = RISING_STARS_GATES
    tickers = sorted(survivor_data.keys())

    def _capital_efficiency(data):
        # TASK 90d (4 Dec 2026): same "missing R&D series = R&D of 0"
        # rule gate_owner_earnings_before_growth() now uses - rd_annual
        # is NOT in the required-fields check below, and defaults to 0
        # per year when absent.
        rev_annual = _annual_or_none(data, "total_revenue_annual")
        ocf_annual, rd_annual, capex_annual, da_annual = (
            _annual_or_none(data, "ocf_annual"), _annual_or_none(data, "research_and_development_annual"),
            _annual_or_none(data, "capex_annual"), _annual_or_none(data, "da_annual"),
        )
        if not (rev_annual and len(rev_annual) >= 3 and ocf_annual and capex_annual and da_annual):
            return None

        # TASK 90c (4 Dec 2026): revenue_added/spend_2y mix a snapshot-
        # sourced pair (capex/da) with an income-cache-sourced pair
        # (revenue, optionally R&D), refreshed on independent
        # schedules - realign all of them to the fiscal years actually
        # common to both statements before indexing "now"/"1 year
        # ago"/"2 years ago", same fix as gate_capex_scaling()'s own
        # docstring explains. Missing fiscal-year labels on one/both
        # sources (an older snapshot/cache row from before this task)
        # falls back to the original positional combination.
        snap_years = data.get("snapshot_fiscal_years")
        income_years = data.get("income_fiscal_years")
        if snap_years and income_years:
            if rd_annual is not None:
                aligned_capex, aligned_da, aligned_rev, aligned_rd = _align_common_fiscal_years(
                    capex_annual, snap_years, da_annual, snap_years,
                    rev_annual, income_years, rd_annual, income_years)
            else:
                aligned_capex, aligned_da, aligned_rev = _align_common_fiscal_years(
                    capex_annual, snap_years, da_annual, snap_years, rev_annual, income_years)
                aligned_rd = None
            if not aligned_capex:
                return None
        else:
            aligned_capex, aligned_da, aligned_rev, aligned_rd = capex_annual, da_annual, rev_annual, rd_annual

        n = min(len(aligned_capex), len(aligned_da), len(aligned_rev))
        if aligned_rd is not None:
            n = min(n, len(aligned_rd))
        if n < 3:
            return None
        revenue_added = aligned_rev[0] - aligned_rev[2]
        spend_2y = sum(
            (aligned_rd[i] if aligned_rd is not None else 0.0) + abs(aligned_capex[i]) - aligned_da[i]
            for i in (0, 1)
        )
        if spend_2y <= 0:
            return None
        return revenue_added / spend_2y

    def _gross_margin_past(data):
        gp_annual = _annual_or_none(data, "gross_profit_annual")
        rev_annual = _annual_or_none(data, "total_revenue_annual")
        if not gp_annual or not rev_annual:
            return None
        idx = _historical_index(min(len(gp_annual), len(rev_annual)), 2)
        if idx is None or not rev_annual[idx]:
            return None
        return gp_annual[idx] / rev_annual[idx]

    growth_vals, gm_vals, om_vals, capeff_vals, dilution_vals = [], [], [], [], []
    rows = {}
    for t in tickers:
        d = survivor_data[t]
        growth = d.get("revenue_growth")
        gm = d.get("gross_margins")
        gm_past = _gross_margin_past(d)
        gm_trend = (gm - gm_past) if (gm is not None and gm_past is not None) else None
        om_result = gate_operating_margin_improvement(d)
        om_improvement = None
        if om_result["value"]:
            om_improvement = om_result["value"]["operating_margin_now"] - om_result["value"]["operating_margin_past"]
        cap_eff = _capital_efficiency(d)
        dilution_result = gate_dilution(d)
        # TASK 90d (4 Dec 2026): a "recent_ipo" pass can carry a value
        # dict with no "dilution_cagr" key at all (nothing measurable) -
        # .get(), not direct indexing, so that still scores as "no
        # data" (the worst percentile for this input, same as before)
        # instead of raising.
        dilution_cagr = dilution_result["value"].get("dilution_cagr") if dilution_result["value"] else None
        rows[t] = {
            "growth": growth, "gross_margin": gm, "gross_margin_trend": gm_trend,
            "operating_margin_improvement": om_improvement,
            "capital_efficiency": cap_eff, "dilution_cagr": dilution_cagr,
        }
        growth_vals.append(growth if growth is not None else float("-inf"))
        gm_vals.append(gm if gm is not None else float("-inf"))
        om_vals.append(om_improvement if om_improvement is not None else float("-inf"))
        capeff_vals.append(cap_eff if cap_eff is not None else float("-inf"))
        dilution_vals.append(dilution_cagr if dilution_cagr is not None else float("inf"))

    # Trend population = only the survivors who actually HAVE a 2-
    # years-ago gross margin to compare against - a survivor missing
    # it gets no trend component at all (falls back to the level
    # percentile alone), rather than being penalized as a "worst"
    # trend the way capital efficiency/dilution treat missing data.
    gm_trend_vals = [rows[t]["gross_margin_trend"] for t in tickers if rows[t]["gross_margin_trend"] is not None]

    out = {}
    for t in tickers:
        r = rows[t]
        p_growth = _percentile_rank(growth_vals, r["growth"] if r["growth"] is not None else float("-inf"))
        p_gm_level = _percentile_rank(gm_vals, r["gross_margin"] if r["gross_margin"] is not None else float("-inf"))
        if r["gross_margin_trend"] is not None and gm_trend_vals:
            p_gm_trend = _percentile_rank(gm_trend_vals, r["gross_margin_trend"])
            p_gm = 0.5 * p_gm_level + 0.5 * p_gm_trend
        else:
            p_gm = p_gm_level
        p_om = _percentile_rank(om_vals, r["operating_margin_improvement"] if r["operating_margin_improvement"] is not None else float("-inf"))
        p_capeff = _percentile_rank(capeff_vals, r["capital_efficiency"] if r["capital_efficiency"] is not None else float("-inf"))
        p_dilution = _percentile_rank(dilution_vals, r["dilution_cagr"] if r["dilution_cagr"] is not None else float("inf"), higher_is_better=False)
        score = (
            g["score_weight_growth"] * p_growth
            + g["score_weight_gross_margin"] * p_gm
            + g["score_weight_operating_leverage"] * p_om
            + g["score_weight_capital_efficiency"] * p_capeff
            + g["score_weight_low_dilution"] * p_dilution
        )
        out[t] = {"score": score, "inputs": r}
    return out


def ranked_rising_stars(all_tickers_data, log=print):
    """`all_tickers_data`: {ticker: merged gate-input dict} for EVERY
    prefilter-survivor-with-income-cache ticker (gate_* functions
    themselves decide pass/fail, including "no_data"). Returns
    (ranked: [{"ticker", "score", ...}] for survivors, sorted score
    descending, capped at RISING_STARS_GATES["top_n"], "funnel":
    {gate_name: count_passed_through_this_gate_in_order}, "no_data_by_
    gate" (TASK 90d, 4 Dec 2026): {gate_name: count_of_tickers_whose_
    reason_was_no_data_at_that_gate} - every gate a "no_data" reason
    fired at is counted, not just the first (a ticker can be no_data at
    more than one gate), so the owner can see WHERE data gaps actually
    concentrate rather than one combined total, "near_misses": [{
    "ticker", "failed_gate", "value"} - value is the failed gate's own
    result["value"] dict (e.g. {"dilution_cagr": ...} or {"missing":
    "OCF"}), for a ticker that failed EXACTLY one gate), "errors": the
    count of tickers whose gate evaluation itself raised (TASK 90e
    below).

    TASK 90e (Director-directed, owner-approved, 5 Dec 2026, CRASH FIX
    - verified live 5 Dec 00:36 UTC, the whole nightly run lost to one
    ticker's gate_revenue_growth complex-number error): each ticker's
    evaluate_gates() call is now wrapped in its own try/except - ONE
    ticker can never again kill the whole run. On error, logs
    "[rising_stars] <ticker> gate error: <type>: <msg>" (`log`,
    default print, matching every other function in this module),
    counts it in the returned "errors" total, and moves on to the next
    ticker - that ticker contributes to NEITHER the funnel/no_data_by_
    gate counts NOR survivors/near_misses (its gate results are
    unknown, not "failed"), same as if it had simply not been in
    `all_tickers_data` at all."""
    gate_names = [name for name, _ in GATE_FUNCTIONS]
    funnel = {name: 0 for name in gate_names}
    no_data_by_gate = {name: 0 for name in gate_names}
    survivors = {}
    near_misses = []
    errors = 0
    for ticker, data in all_tickers_data.items():
        try:
            result = evaluate_gates(data)
        except Exception as e:
            log(f"[rising_stars] {ticker} gate error: {type(e).__name__}: {e}")
            errors += 1
            continue
        # Funnel counts, IN GATE ORDER - cumulative "still alive after
        # this gate" counts (so the owner can see exactly where
        # candidates fall off), never short-circuited (every gate ran).
        still_alive = True
        for name in gate_names:
            if still_alive and not result["gates"][name]["passed"]:
                still_alive = False
            if still_alive:
                funnel[name] += 1
            if result["gates"][name]["reason"] == "no_data":
                no_data_by_gate[name] += 1
        if result["passed_all"]:
            survivors[ticker] = data
        elif len(result["failed_gates"]) == 1:
            failed_gate = result["failed_gates"][0]
            near_misses.append({
                "ticker": ticker, "failed_gate": failed_gate,
                "value": result["gates"][failed_gate]["value"],
            })
    scored = rising_stars_score(survivors)
    ranked = sorted(
        ({"ticker": t, "score": v["score"], "inputs": v["inputs"]} for t, v in scored.items()),
        key=lambda r: r["score"], reverse=True,
    )
    top_n = RISING_STARS_GATES["top_n"]
    return {
        "ranked": ranked[:top_n], "funnel": funnel, "no_data_by_gate": no_data_by_gate,
        "near_misses": near_misses, "passed_all_count": len(survivors), "errors": errors,
    }
