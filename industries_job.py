"""
industries_job.py

TASK 107 (Director-directed, 19 Dec 2026) - the weekly orchestration
for the new Industries tab: classifies every scanned company into one
of this file's own industries (now about 150 - see industries_
config.py's own docstring for TASK 107B's rebuild) and one of the 6
universes (industries_engine.py's
own pure functions), computes each industry/universe's own fixed-rule
bull/bear label from whatever weekly closes support_levels_job.py has
already captured into industries_store.py (NO download of its own
here - see that module's own hook), and runs the USA-only fund cross-
check, which is the ONE new Yahoo call anywhere in this whole task (a
single weekly batch download of the named funds). industries_render.py/
app.py never call Yahoo, a news fetcher or the AI directly - every
live call this task makes lives here or in the AI pipeline, same
"engine/job owns every live call" convention commodities_engine.py
already established.

Runs once a week, gated by scheduler_engine._industries_trigger_due()
(same Saturday 23:00 UTC checkpoint shape as commodities_engine.
_most_recent_saturday_2300_utc(), reused directly rather than
re-derived here).
"""
import datetime

import industries_config as ic
import industries_engine as ie
import industries_store
import industry_store
import scan_store

FUND_HISTORY_PERIOD = "3y"
LOG_PREFIX = "[industries]"

# TASK 119 (Director-directed, urgent, 26 Dec 2026, item 7) - a ticker
# marked "no industry on Yahoo" (fill_industry_names_from_yahoo()) is
# excluded from the next lookup pass for this many days, then becomes
# eligible again (a company's own listing status / Yahoo's own data
# can change, so "no industry" is never treated as permanent).
NO_INDUSTRY_COOLDOWN_DAYS = 30


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


# ----------------------------------------------------------------------
# Classification (sections 1/2 of the spec) - no network call of its
# own, reads whatever nightly_scan.py/industry_store.py have already
# learned.
# ----------------------------------------------------------------------

def _foreign_us_listed_tickers():
    """set() of every ticker in the "Foreign US-listed" scan's own
    latest saved rows - the same scan_store.load_scan_raw() read
    top100_render._foreign_us_listed_home_country_by_ticker() already
    uses, just the bare ticker set (no home-country detail needed
    here, only "is this ticker a member at all")."""
    payload = scan_store.load_scan_raw("Foreign US-listed", allow_private=True)
    if not payload:
        return set()
    return {
        (row.get("Ticker") or "").strip().upper()
        for row in (payload.get("rows") or [])
        if row.get("Ticker")
    }


def classified_companies():
    """{ticker: {"company_name", "industry_key", "universe", "quality",
    "mos_pct"}} across EVERY saved scan, public and private
    (allow_private=True/include_private=True - this classification
    needs to see every scanned company, same posture support_levels_
    job's own pool read uses for its different purpose). A fund ("Is
    Fund"), a Japan-suffixed ticker, or anything classify_universe()/
    classify_industry() can't place is left out entirely - never a
    placeholder row (see gap_report() below for surfacing the industry
    misses specifically).

    First-seen-wins across universes for a given ticker - same dedup
    convention as scan_store.all_scanned_companies()."""
    foreign = _foreign_us_listed_tickers()
    out = {}
    for universe_name in scan_store.list_saved_universes(include_private=True):
        payload = scan_store.load_scan_raw(universe_name, allow_private=True)
        if not payload:
            continue
        for row in payload.get("rows") or []:
            t = (row.get("Ticker") or "").strip().upper()
            if not t or t in out or row.get("Is Fund"):
                continue
            universe = ie.classify_universe(t, is_foreign_us_listed_member=t in foreign)
            if universe is None:
                continue
            industry_key = ie.classify_industry(t, industry_store.get(t))
            if industry_key is None:
                continue
            out[t] = {
                "company_name": row.get("Company Name") or t,
                "industry_key": industry_key, "universe": universe,
                "quality": row.get("Quality"), "mos_pct": row.get("MOS %"),
            }
    return out


def gap_report():
    """{yahoo_industry_or_"(none)": {universe: count}} - every
    UNCLASSIFIED (no fixed-ticker entry, no exact/prefix Yahoo-name
    match) company that DID resolve to a real universe, counted by its
    own stored Yahoo industry string. The Director's own "log every
    unmapped Yahoo industry with company counts by universe" gap
    check - the admin panel additionally flags any entry with >=5
    companies in one universe (the Director's own "list ... any with
    5 or more companies in one universe" instruction) since that's
    the render layer's job, not this function's.

    Counts raw scanned rows, not deduped tickers - a company scanned
    under more than one universe this week is counted once per
    universe it actually appears in, which is what "company counts BY
    UNIVERSE" means here."""
    foreign = _foreign_us_listed_tickers()
    out = {}
    for universe_name in scan_store.list_saved_universes(include_private=True):
        payload = scan_store.load_scan_raw(universe_name, allow_private=True)
        if not payload:
            continue
        for row in payload.get("rows") or []:
            t = (row.get("Ticker") or "").strip().upper()
            if not t or row.get("Is Fund"):
                continue
            universe = ie.classify_universe(t, is_foreign_us_listed_member=t in foreign)
            if universe is None:
                continue
            yahoo_industry = industry_store.get(t)
            if ie.classify_industry(t, yahoo_industry) is not None:
                continue
            key = (yahoo_industry or "").strip() or "(none)"
            out.setdefault(key, {})
            out[key][universe] = out[key].get(universe, 0) + 1
    return out


# ----------------------------------------------------------------------
# TASK 109 (Director-directed, 24 Dec 2026) - on-demand industry-name
# fill for the Admin Dashboard's "Fill industry names now" button, so
# industry_store doesn't have to wait for the nightly scan's own ~week-
# long cadence (see that module's own docstring) to fill in. Two passes,
# disk-only first (zero Yahoo calls), then a capped Yahoo pass for
# whatever's still missing - same "free data first, paid/live calls only
# for what's left" shape every other on-demand admin action here follows.
# ----------------------------------------------------------------------

def _every_company_ticker():
    """set() of every ticker that resolves to a real Industries universe
    across every saved scan - the SAME population classified_companies()/
    gap_report() already iterate, except industry_key is deliberately
    NOT required here (unlike those two) - a ticker Yahoo hasn't been
    classified into one of this site's own industries yet is exactly what this
    whole feature exists to fill in, so classify_industry() never
    filters it out the way it does there."""
    foreign = _foreign_us_listed_tickers()
    out = set()
    for universe_name in scan_store.list_saved_universes(include_private=True):
        payload = scan_store.load_scan_raw(universe_name, allow_private=True)
        if not payload:
            continue
        for row in payload.get("rows") or []:
            t = (row.get("Ticker") or "").strip().upper()
            if not t or row.get("Is Fund"):
                continue
            if ie.classify_universe(t, is_foreign_us_listed_member=t in foreign) is None:
                continue
            out.add(t)
    return out


def industry_name_coverage():
    """{universe: {"known": int, "total": int}} - how many companies in
    each Industries universe already have a real industry_store entry,
    right now, with no fetch of any kind. Counts raw scanned rows, not
    deduped tickers (same "by universe means by universe" convention
    gap_report() already uses) - a company scanned under more than one
    universe is counted once per universe it actually appears in."""
    foreign = _foreign_us_listed_tickers()
    out = {u: {"known": 0, "total": 0} for u in ic.UNIVERSES}
    for universe_name in scan_store.list_saved_universes(include_private=True):
        payload = scan_store.load_scan_raw(universe_name, allow_private=True)
        if not payload:
            continue
        for row in payload.get("rows") or []:
            t = (row.get("Ticker") or "").strip().upper()
            if not t or row.get("Is Fund"):
                continue
            universe = ie.classify_universe(t, is_foreign_us_listed_member=t in foreign)
            if universe is None:
                continue
            out[universe]["total"] += 1
            if industry_store.get(t):
                out[universe]["known"] += 1
    return out


def fill_industry_names_from_disk(log=print):
    """Fills industry_store for every ticker across every Industries
    universe that doesn't already have an entry, using ONLY data
    already on disk - zero Yahoo calls. Source: the ticker's own cached
    fundamentals bundle (fundamentals_data.peek_cached_bundle(ticker)
    ["info"]["industry"] - the same raw Yahoo .info field nightly_
    scan.py's own per-ticker fetch already reads this from, just off
    whatever bundle Deep Dive/Compounder/the producers-basket chart/etc.
    already cached, never a fresh fetch of its own). snapshot_store.py's
    own saved per-ticker rows were checked and carry no industry/info
    field at all - confirmed by reading that module, not assumed - so
    this pass has exactly the one real disk source right now.
    industry_store.learn() is the one place that refuses a blank/None
    value or ever overwrites a known one; this function never bypasses
    that, it only ever calls learn() with a real resolved string.

    Returns {"checked": int, "filled": int, "coverage_before": {...},
    "coverage_after": {...}} (industry_name_coverage()'s own shape, read
    before and after so the caller can show the real before/after
    delta)."""
    import fundamentals_data

    coverage_before = industry_name_coverage()
    tickers = sorted(_every_company_ticker())
    checked = 0
    filled = 0
    for t in tickers:
        if industry_store.get(t):
            continue
        checked += 1
        try:
            bundle = fundamentals_data.peek_cached_bundle(t)
        except Exception:
            bundle = None
        industry = ((bundle or {}).get("info") or {}).get("industry")
        if isinstance(industry, str) and industry.strip():
            industry_store.learn(t, industry)
            filled += 1
    coverage_after = industry_name_coverage()
    log(f"{LOG_PREFIX} fill-from-disk: {filled}/{checked} tickers with no prior "
        f"entry filled from cached bundles")
    return {"checked": checked, "filled": filled,
            "coverage_before": coverage_before, "coverage_after": coverage_after}


def fill_industry_names_from_yahoo(cap=300, log=print):
    """Continues where fill_industry_names_from_disk() leaves off: for
    tickers STILL missing an industry_store entry, makes up to `cap`
    real Yahoo .info calls (yf.Ticker(t).info - the same per-ticker
    .info fetch nightly_scan.py's own analyze_ticker_lite() already
    makes for this exact field, just on demand instead of waiting for
    that ticker's own once-a-week scan slot). One call per missing
    ticker, stops at `cap` - pressing the button again picks up
    wherever this run left off, since it only ever looks at tickers
    STILL missing an entry. A failed/blocked Yahoo call for one ticker
    is logged and skipped, never raises, never blocks the rest.

    The caller owns checking the nightly-scan lock BEFORE calling this
    (same convention as every other on-demand admin action in this
    codebase - app.py's own refusal-reason helpers already do this
    check) - this function makes no lock check of its own.

    TASK 119 (Director-directed, urgent, 26 Dec 2026, item 7): a ticker
    whose Yahoo .info genuinely has no "industry" field (a fund/ETF, a
    delisted/thinly-traded share) is marked via industry_store.mark_
    no_industry_on_yahoo() and excluded from `missing` for NO_INDUSTRY_
    COOLDOWN_DAYS - without this, that same unmappable ticker was
    retried on EVERY press of "Continue with Yahoo lookups", wasting
    part of each `cap`-sized budget on tickers that can never resolve
    (the owner's own live evidence: 289/300, 293/300, 295/300 filled
    across presses). Re-checked periodically (not forever) since a
    company's own listing status or Yahoo's own data can change.

    Returns {"attempted": int, "filled": int, "no_industry_on_yahoo":
    int, "remaining": int} - "remaining" is "still to look up" (never
    attempted yet and not on cooldown), NOT a raw total-missing count."""
    import yfinance as yf

    since = (_now() - datetime.timedelta(days=NO_INDUSTRY_COOLDOWN_DAYS)).isoformat()
    on_cooldown = industry_store.no_industry_on_yahoo_since(since)

    tickers = sorted(_every_company_ticker())
    missing = [t for t in tickers if not industry_store.get(t) and t not in on_cooldown]
    attempted = 0
    filled = 0
    no_industry = 0
    for t in missing[:max(0, int(cap or 0))]:
        attempted += 1
        try:
            info = yf.Ticker(t).info
        except Exception as e:
            log(f"{LOG_PREFIX} {t}: Yahoo info fetch failed: {e}")
            continue
        industry = (info or {}).get("industry")
        if isinstance(industry, str) and industry.strip():
            industry_store.learn(t, industry)
            filled += 1
        else:
            industry_store.mark_no_industry_on_yahoo(t)
            no_industry += 1
            log(f"{LOG_PREFIX} {t}: Yahoo info has no industry field - "
                f"skipping for {NO_INDUSTRY_COOLDOWN_DAYS} days")
    on_cooldown_after = industry_store.no_industry_on_yahoo_since(since)
    remaining = sum(1 for t in tickers if not industry_store.get(t) and t not in on_cooldown_after)
    log(f"{LOG_PREFIX} fill-from-yahoo: {filled} filled, {no_industry} no industry on Yahoo, "
        f"{remaining} still to look up")
    return {"attempted": attempted, "filled": filled, "no_industry_on_yahoo": no_industry,
            "remaining": remaining}


# ----------------------------------------------------------------------
# The weekly fixed-rule label job (section 3).
# ----------------------------------------------------------------------

def company_counts_by_industry(companies=None):
    """{industry_key: total_companies}, across every universe combined
    (classified_companies()'s own dedup already gives one row per
    ticker) - every key in industries_config.INDUSTRIES_BY_KEY is
    present, even at 0, so a count is never missing just because an
    industry currently has no classified companies at all. `companies`
    lets a caller that already has classified_companies()'s own result
    reuse it instead of recomputing (run_weekly_label_job() does)."""
    companies = classified_companies() if companies is None else companies
    counts = {key: 0 for key in ic.INDUSTRIES_BY_KEY}
    for info in companies.values():
        key = info["industry_key"]
        counts[key] = counts.get(key, 0) + 1
    return counts


def dropped_industries_report(counts=None, min_companies=None):
    """The Director's own drop rule: "keep an industry only if it has
    at least 5 companies on the site across all markets (USA,
    Australia, UK, Europe, Canada, Foreign US-listed)". Returns a list
    of {"key", "name", "count"} for every industry BELOW that
    threshold, sorted by count ascending then name - the admin panel's
    own "Dropped industries" list. `min_companies` defaults to
    industries_engine.MIN_COMPANIES (5) - the SAME "at least 5" number
    a real label itself requires, reused rather than re-declared."""
    min_companies = ie.MIN_COMPANIES if min_companies is None else min_companies
    counts = company_counts_by_industry() if counts is None else counts
    dropped = [
        {"key": key, "name": ic.INDUSTRIES_BY_KEY[key]["name"], "count": counts.get(key, 0)}
        for key in ic.INDUSTRIES_BY_KEY if counts.get(key, 0) < min_companies
    ]
    dropped.sort(key=lambda r: (r["count"], r["name"]))
    return dropped


def run_weekly_label_job(now=None, log=print):
    """Computes and saves EVERY (industry, universe) cell - every
    industry x 6 universes, always, even when a cell has zero
    classified companies right now (compute_industry_label({}) then
    correctly saves a fresh "too_few_companies" row rather than
    leaving a stale one from a prior week) - matching the spec's own
    "show all industries in every view" (before the drop rule hides a
    <5-company one from the PUBLIC page - industries_render.py's own
    concern, reading industries_store.get_company_counts() below;
    this function still computes and saves every cell regardless, so
    the admin panel always sees the real numbers).

    Also computes and persists each industry's own total company count
    across every universe (industries_store.save_company_counts() -
    company_counts_by_industry() above) and logs the Director's own
    drop-rule report (dropped_industries_report()) - "Log and list
    dropped ones with their counts".

    One cell's own failure (a crash building its line) is caught and
    logged, never blocking the rest - same per-item isolation every
    other nightly/weekly job in this codebase uses. Log format (the
    Director's own, verbatim): "[industries] <Universe>/<Industry>
    label=<label> since=<date> companies=<n> uptrend=<pct> change=<pct>".

    Returns {"cells": int, "labeled": int, "failed": int}."""
    now = now or _now()
    as_of = now.date() if hasattr(now, "date") else now
    companies = classified_companies()
    groups = {}
    for ticker, info in companies.items():
        groups.setdefault((info["industry_key"], info["universe"]), []).append(ticker)

    labeled = 0
    failed = 0
    for industry_key, industry in ic.INDUSTRIES_BY_KEY.items():
        for universe in ic.UNIVERSES:
            tickers = groups.get((industry_key, universe), [])
            universe_label = ic.UNIVERSE_LABELS.get(universe, universe)
            try:
                closes = industries_store.get_weekly_closes_many(tickers) if tickers else {}
                result = ie.compute_industry_label(closes, as_of_date=as_of)
                pct_uptrend = ie.pct_companies_uptrend(closes, as_of) if tickers else None
                industries_store.save_industry_result(
                    industry_key, universe, result, pct_uptrend=pct_uptrend, now=now.isoformat(),
                )
                if result.get("line"):
                    industries_store.save_line_history(industry_key, universe, result["line"])
                industries_store.save_membership(
                    industry_key, universe,
                    {t: companies[t] for t in tickers if t in companies},
                )
                if result.get("label"):
                    labeled += 1
                log(f"{LOG_PREFIX} {universe_label}/{industry['name']} label={result.get('label')} "
                    f"since={result.get('start_date')} companies={result.get('n_companies')} "
                    f"uptrend={pct_uptrend} change={result.get('pct_change_since_began')}")
            except Exception as e:
                failed += 1
                log(f"{LOG_PREFIX} {universe_label}/{industry['name']} failed: {e}")

    # TASK 107B (25 Dec 2026) - drop rule: persist each industry's own
    # total company count (industries_render.py reads this back to
    # decide what the PUBLIC page shows) and log every dropped one with
    # its count, same per-run visibility as every other admin-surfaced
    # report in this job.
    counts = company_counts_by_industry(companies)
    industries_store.save_company_counts(counts, now=now.isoformat())
    dropped = dropped_industries_report(counts)
    if dropped:
        log(f"{LOG_PREFIX} drop rule: {len(dropped)} industries below "
            f"{ie.MIN_COMPANIES} companies across all markets: "
            + ", ".join(f"{r['name']} ({r['count']})" for r in dropped))
    else:
        log(f"{LOG_PREFIX} drop rule: no industries dropped this run")

    return {"cells": len(ic.INDUSTRIES_BY_KEY) * len(ic.UNIVERSES), "labeled": labeled, "failed": failed,
            "dropped": dropped}


# ----------------------------------------------------------------------
# USA fund cross-check (section 3's own named-fund block).
# ----------------------------------------------------------------------

def _download_fund_chunk(tickers):
    """One yf.download() call for every named fund, returning
    {ticker: DataFrame} - the SAME batch-download shape/column-
    handling support_levels_job._download_chunk()/nightly_scan.
    _reprice_download_chunk() already use, just weekly bars directly
    (interval="1wk") instead of daily-then-resample, since a fund's
    own Yahoo history needs no pence-repair or peak-sanity handling.
    Never raises - a failed call just yields no history for any
    fund, which the caller logs and skips per-fund."""
    import yfinance as yf

    out = {}
    try:
        data = yf.download(
            list(tickers), period=FUND_HISTORY_PERIOD, interval="1wk", progress=False,
            group_by="ticker", threads=True, auto_adjust=True,
        )
    except Exception:
        return out
    if data is None or len(data) == 0:
        return out
    single = len(tickers) == 1
    for t in tickers:
        try:
            out[t] = data if single else data[t]
        except Exception:
            pass
    return out


def _closes_from_fund_df(df):
    """[(date, close), ...] ascending - one fund's own slice of the
    batch download above."""
    if df is None or getattr(df, "empty", True) or "Close" not in df.columns:
        return []
    dropped = df.dropna(subset=["Close"])
    return [(d.date() if hasattr(d, "date") else d, float(c)) for d, c in zip(dropped.index, dropped["Close"])]


def run_fund_cross_check(now=None, log=print):
    """The USA-only cross-check: one weekly batch download of every
    named fund (industries_config.py's own "fund" field - 32 funds;
    the 5 "no fund" industries are simply absent from this result,
    never a fabricated entry). For each fund with good data, compares
    its OWN trend (industries_engine.compute_fund_trend_label() - the
    SAME state-machine pipeline as a real industry line, skipping the
    company-count gate) against that industry's own CURRENT USA label
    (industries_store.get_industry_result(key, "usa")) on DIRECTION
    only (bull/bear/neutral - Long vs Short never matters for
    "agrees", matching the spec's own "US fund agrees"/"US fund shows
    <label>" wording, never a label of its own).

    Returns {industry_key: {"fund", "fund_label", "fund_reason",
    "agrees", "fund_price_level"}} - "agrees" is None when either side
    has no label yet to compare. "fund_price_level" (TASK 115A) is the
    fund's own latest weekly close, persisted so industries_ai_engine.
    refresh_trigger()'s own big-move trigger (b) can compare it against
    the level stored at the industry's last write-up. NEVER writes to
    industries_current - a fund's own
    trend never sets or changes a real label, only cross-checks one.
    A fund with no good data (download failure, too little history)
    is logged and simply absent from the result - the render layer
    shows "no good data" for it, never a fabricated agreement."""
    now = now or _now()
    as_of = now.date() if hasattr(now, "date") else now
    fund_tickers = sorted({i["fund"] for i in ic.INDUSTRIES if i.get("fund")})
    if not fund_tickers:
        return {}

    by_ticker = _download_fund_chunk(fund_tickers)
    out = {}
    for industry in ic.INDUSTRIES:
        fund = industry.get("fund")
        if not fund:
            continue
        try:
            closes = _closes_from_fund_df(by_ticker.get(fund))
            if not closes:
                log(f"{LOG_PREFIX} fund {fund} ({industry['name']}): no good data this week - skipped")
                continue
            fund_result = ie.compute_fund_trend_label(closes, as_of_date=as_of)
            usa_result = industries_store.get_industry_result(industry["key"], "usa")
            agrees = None
            if fund_result.get("label") and usa_result and usa_result.get("label"):
                agrees = ie.label_direction(fund_result["label"]) == ie.label_direction(usa_result["label"])
            fund_price_level = closes[-1][1]
            out[industry["key"]] = {
                "fund": fund, "fund_label": fund_result.get("label"),
                "fund_reason": fund_result.get("reason"), "agrees": agrees,
                "fund_price_level": fund_price_level,
            }
            industries_store.save_fund_check(
                industry["key"], fund, fund_result.get("label"), fund_result.get("reason"), agrees,
                fund_price_level=fund_price_level,
            )
            log(f"{LOG_PREFIX} fund check {fund} ({industry['name']}): fund_label="
                f"{fund_result.get('label')} usa_label={usa_result.get('label') if usa_result else None} "
                f"agrees={agrees}")
        except Exception as e:
            log(f"{LOG_PREFIX} fund {fund} ({industry['name']}) cross-check failed: {e}")
    return out


def run_nightly_job(now=None, log=print):
    """The single entry point scheduler_engine's own weekly trigger
    calls - the weekly label job, then the fund cross-check (USA
    labels must already be saved for this week before the cross-check
    can compare against them, hence the order). Either half's own
    failure is isolated internally already; this wrapper adds nothing
    beyond calling both in the right order."""
    label_summary = run_weekly_label_job(now=now, log=log)
    fund_summary = run_fund_cross_check(now=now, log=log)
    return {"labels": label_summary, "fund_cross_check": fund_summary}
