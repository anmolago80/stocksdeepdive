"""
fundamentals_data.py

Source-switchable statement bundle for the auto Compounder View (see
auto_compounder_engine.py, which consumes this). Fetches one ticker's
financial statements, price history, dividends and the S&P 500's own price
history from the web, normalises them into ONE shape regardless of which
upstream source actually supplied the statements, and caches the result on
the persisted volume so the same ticker isn't re-fetched on every page
view.

get_bundle(ticker) -> {
    "info": dict,                      # yfinance .info, or {} if unavailable
    "income": DataFrame,               # annual income statement, newest column first
    "balance": DataFrame,              # annual balance sheet, newest column first
    "cashflow": DataFrame,             # annual cash flow statement, newest column first
    "income_q": DataFrame,             # quarterly income statement, yfinance-only, newest first
    "cashflow_q": DataFrame,           # quarterly cash flow statement, yfinance-only, newest first
    "prices_10y": {"dates": [...], "prices": [...]},       # ~10y monthly closes
    "dividends": {"dates": [...], "amounts": [...]},       # full dividend history
    "spx_prices_10y": {"dates": [...], "prices": [...]},   # S&P 500, same shape - for the
                                                             # Fundamentals covariance/correlation metric
    "meta": {"source": "yfinance"|"eodhd", "statement_years": int,
              "fetched_at": iso-8601 str, "flags": [str, ...]},
}

Source A (default): yfinance - .income_stmt / .balance_sheet / .cashflow /
.history() / .dividends. Annual statement depth is whatever Yahoo exposes
through yfinance - typically 4-5 years.

Source B: EODHD, used automatically when the EODHD_API_KEY environment
variable is set - GET /api/fundamentals/{SYMBOL} (".AX" tickers map to
".AU", bare US tickers map to ".US"), up to ~10 annual years, normalised
into the SAME DataFrame shape Source A produces (columns = year-end date
strings, newest first; index = line-item names) so auto_compounder_engine
never has to know which source ran. EODHD is only used when it actually
returns MORE statement years than yfinance did - a flaky or partial EODHD
response can never make the bundle worse than the yfinance-only fallback.
Prices/dividends always come from yfinance regardless of which statement
source is in use.

This module has not been exercised against live data from the sandbox this
was written in (no outbound network access there - see the module's own
test notes in the repo). Every network call is wrapped in try/except so a
partial failure degrades (fewer years, an empty DataFrame, a missing info
key) rather than raising - one flaky feed can never kill the whole bundle -
but the EODHD field-name mapping in particular should be spot-checked
against a real EODHD response the first time EODHD_API_KEY is set.
"""

import calendar
import datetime
import json
import math
import os
import tempfile
import time
import urllib.error
import urllib.request

import pandas as pd
import yfinance as yf

import currency_risk_engine
import fcf_valuation_engine

# -----------------------------------
# Persistence - same resolution rule as every other persisted file in this
# app (see watchlist_store.py / build_compounder_data._cp_data_dir):
# prefers the attached Railway Volume, falls back to this file's own
# directory for local runs.
# -----------------------------------

_CACHE_DIR_NAME = "auto_cv_cache"
_CACHE_TTL_SECONDS = 24 * 3600

# Bumped whenever get_bundle()'s output shape/content changes in a way that
# would make an old cached bundle wrong to keep serving (e.g. the Part 6a
# currency-conversion fix below) - mirrors auto_compounder_engine's own
# ENGINE_VERSION cache-busting pattern. A cached bundle written under an
# older version is treated as a miss, same as an expired one.
#
# 5->6 (2026-08-31): the sharesOutstanding-fallback fix in
# _overlay_fresh_price()/_shares_outstanding_fallback() (CPRT's 8 vanished
# Fundamentals ratios). Confirmed live that skipping this bump means the
# fix ships invisibly: CPRT's Compounder View is cached per-ticker on the
# Railway Volume by auto_compounder_engine.py's own section cache, which
# only calls get_bundle() again (and so only re-runs this fix) once its
# stored bundle_version stops matching this constant - otherwise it keeps
# serving the pre-fix cached section for up to 24h, exactly matching
# Andrew's "still showing the same indicators, nothing changed" even
# though the deploy itself succeeded. See auto_compounder_engine.py's own
# _read_cache() comment (audit fixes 2.1/2.2) for the full mechanism this
# bump exists to trigger.
# 6->7 (3 Nov 2026, TASK 29, Director-directed, real incident - BCG.L):
# the pence-history-repair fix above (repair_mixed_unit_price_series()/
# repair_mixed_unit_price_dataframe(), replacing the old blanket "/100
# every point" rule) - see the module comment above _PENCE_HISTORY_
# REPAIR_RATIO_RANGE for the full writeup. Bumped so every cached .L
# bundle (and, via auto_compounder_engine.py's own bundle_version check,
# every cached Compounder section built from one) is treated as stale
# and rebuilt with the repaired series, rather than keeping the pre-fix
# bundle for up to 24h - same mechanism/reasoning as the 5->6 bump
# above.
# 7->8 (3 Nov 2026, TASK 29b, Director-directed, real incident - BCG.L,
# repeat): TASK 29's own repair above never actually ran for BCG.L -
# it was gated on price_quote_unit == "GBp", and BCG.L's own info
# currency isn't GBp/GBX (verified live, still broken after the 6->7
# deploy). Now widened to repair every ".L" ticker regardless of its
# price_quote_unit flag (see the elif site's own TASK 29b comment).
# Bumped again for the same reason as 6->7 - every cached .L bundle/
# Compounder section built before this fix lands must rebuild.
# 8->9 (4 Nov 2026, TASK 29c, Director-directed, real incident -
# HSBA.L): the reference-to-current-price check above only catches a
# pence segment whose ratio to TODAY's price still falls in the ~100x
# band - HSBA.L's own price has risen enough since its mid-2020 pence
# segment (~300-370p, only ~24-29x today's ~GBP 12.7) that it slipped
# through both the 6->7 and 7->8 deploys untouched (still showing a
# false spike and a "10y Average GBP 23.73" live). Fixed with a
# second, neighbour-jump-based detection pass - see the module comment
# above _PENCE_HISTORY_NEIGHBOUR_JUMP_RATIO_RANGE for the full
# writeup. Bumped again for the same reason as every prior bump here -
# every cached .L bundle/Compounder section must rebuild.
# 9->10 (TASK 40 item 5, Director-directed, 8 Nov 2026, ELS.AX live
# case): flags=["currency_converted"] used to be appended unconditionally
# once _convert_statement_currency() had been called on all four
# statements, with no check that the conversion actually succeeded for
# every one of them - see that function's own docstring and get_bundle()'s
# call site comment for the full writeup. A bundle cached under the OLD
# logic may be carrying a false "currency_converted" flag (and therefore
# a still-raw, unconverted cashflow_df) for any dual-currency ticker
# whose conversion silently partially failed - bumped so every such
# cached bundle rebuilds under the honest flag immediately, rather than
# waiting up to 24h for its own cache TTL.
# 10->11 (TASK 68, Director-directed, owner-approved, 20 Nov 2026): the
# bundle now carries cashflow_q (quarterly cash-flow statement, same
# fetch/cache/currency-conversion treatment as income_q) so auto_
# compounder_engine._fcf_ttm() can sum a genuine trailing-12-month Free
# Cash Flow from real quarters instead of relabeling the latest fiscal
# year's FCF as "TTM" - see that function's own docstring for the full
# WMS-driven root cause. Bumped so every cached bundle refetches with
# the new field present, rather than silently reading cashflow_q as
# permanently empty (and therefore permanently falling back to the old
# latest-FY convention) for up to 24h.
#
# TASK 97 (10 Dec 2026, Director-directed, VALE live case): bumped again
# so every disk-cached bundle refetches under the new verify_statement_
# currency() gate - a bundle cached under the OLD unconditional-convert
# logic (e.g. VALE, with its statements wrongly shrunk ~5x) would
# otherwise keep serving that wrong figure for up to 24h even after this
# fix deploys.
#
# TASK 103 (16 Dec 2026, Director/owner-directed, live FRES.L/ATG.L/
# HOC.L/RPI.L/VOF.L/RYM.AX/VUL.AX false positives): bumped again so
# every disk-cached bundle rebuilds under verify_statement_currency()'s
# new near-1-fx fractional-evidence gate - a bundle cached under the
# OLD band-only rule for one of these tickers would otherwise keep
# serving a wrongly "skip"-decided (20-29% too high IV) cashflow for up
# to 24h even after this fix deploys.
#
# TASK 102 Part B (17 Dec 2026, Director/owner-directed): bumped again
# so every disk-cached bundle refetches prices_10y/spx_prices_10y under
# the new explicit auto_adjust=False - a bundle cached under the OLD
# (unspecified, defaulted-True) dividend-adjusted series would otherwise
# keep serving a wrongly-shrunk historical price (and therefore a wrong
# PE-by-year/Fair-Value-PE/Value-Created/WACC-by-year/Price History/
# Share Price Growth/Covariance-Correlation/IV-BV-vs-Price figure) for
# up to 24h even after this fix deploys. This same version number also
# now carries the new "splits" field (item 3 of the Director's review
# of this task, 18 Dec 2026) - this whole BUNDLE_VERSION hasn't shipped
# to production yet (still on its own review branch), so no separate
# bump is needed for an addition that ships in the same release.
BUNDLE_VERSION = 14


def _data_dir():
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


def _cache_dir():
    path = os.path.join(_data_dir(), _CACHE_DIR_NAME)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    return path


def _cache_path(ticker):
    safe = "".join(c if (c.isalnum() or c in "._-") else "-" for c in ticker.upper())
    return os.path.join(_cache_dir(), f"{safe}.json")


def _df_to_json(df):
    """Annual statement DataFrame -> JSON-safe dict. NaN/None become null;
    non-numeric cells are passed through as strings."""
    if df is None or df.empty:
        return None
    cols = [str(c) for c in df.columns]
    idx = [str(i) for i in df.index]
    rows = []
    for _, row in df.iterrows():
        cells = []
        for v in row.tolist():
            if v is None:
                cells.append(None)
            elif isinstance(v, float) and v != v:  # NaN
                cells.append(None)
            elif isinstance(v, (int, float)):
                cells.append(float(v))
            else:
                cells.append(str(v))
        rows.append(cells)
    return {"columns": cols, "index": idx, "data": rows}


def _df_from_json(obj):
    if not obj:
        return pd.DataFrame()
    try:
        return pd.DataFrame(obj["data"], index=obj["index"], columns=obj["columns"])
    except Exception:
        return pd.DataFrame()


def _bundle_to_cache(bundle):
    return {
        "info": bundle.get("info") or {},
        "income": _df_to_json(bundle.get("income")),
        "balance": _df_to_json(bundle.get("balance")),
        "cashflow": _df_to_json(bundle.get("cashflow")),
        "income_q": _df_to_json(bundle.get("income_q")),
        "cashflow_q": _df_to_json(bundle.get("cashflow_q")),
        "prices_10y": bundle.get("prices_10y"),
        "dividends": bundle.get("dividends"),
        "spx_prices_10y": bundle.get("spx_prices_10y"),
        "splits": bundle.get("splits"),
        "meta": bundle.get("meta"),
    }


def _bundle_from_cache(obj):
    return {
        "info": obj.get("info") or {},
        "income": _df_from_json(obj.get("income")),
        "balance": _df_from_json(obj.get("balance")),
        "cashflow": _df_from_json(obj.get("cashflow")),
        # income_q/cashflow_q are newer fields than some still-live cache
        # entries - .get(...) already tolerates that (None -> empty
        # DataFrame via _df_from_json), but BUNDLE_VERSION is bumped
        # alongside each anyway so old entries miss the cache and
        # refetch with it present.
        "income_q": _df_from_json(obj.get("income_q")),
        "cashflow_q": _df_from_json(obj.get("cashflow_q")),
        "prices_10y": obj.get("prices_10y") or {"dates": [], "prices": []},
        "dividends": obj.get("dividends") or {"dates": [], "amounts": []},
        "spx_prices_10y": obj.get("spx_prices_10y") or {"dates": [], "prices": []},
        # "splits" is a newer field than some still-live cache entries -
        # TASK 102 Part B item 3 (18 Dec 2026) - .get(...) tolerates
        # that the same way income_q/cashflow_q do above.
        "splits": obj.get("splits") or {"dates": [], "ratios": []},
        "meta": obj.get("meta") or {},
    }


def _read_cache(ticker):
    """Returns the cached bundle if present and younger than the 24h TTL,
    else None (including on any parse/IO error - fails through to a live
    fetch rather than raising)."""
    path = _cache_path(ticker)
    try:
        if not os.path.exists(path):
            return None
        with open(path) as f:
            obj = json.load(f)
        cache_meta = obj.get("meta") or {}
        fetched_at = cache_meta.get("fetched_at")
        if not fetched_at:
            return None
        if cache_meta.get("bundle_version") != BUNDLE_VERSION:
            return None
        age = (
            datetime.datetime.now(datetime.timezone.utc)
            - datetime.datetime.fromisoformat(fetched_at)
        ).total_seconds()
        if age > _CACHE_TTL_SECONDS or age < 0:
            return None
        return _bundle_from_cache(obj)
    except Exception:
        return None


def peek_cached_market_cap(ticker):
    """Services batch 2, Part 2 (2026-09-01): read-only, NO-FETCH peek at a
    ticker's market cap from whatever fundamentals bundle already happens
    to be cached for it on disk - used by peer_context.py, which must
    never make a live network call (it runs on every Deep Dive view).
    Unlike get_bundle()/_read_cache(), this ignores the 24h TTL and
    BUNDLE_VERSION entirely: a slightly-stale market cap is still exactly
    as useful for "which peer is closest in size", so there's no reason
    to discard a working cache entry just because the Compounder View's
    own freshness bar wouldn't accept it for real financial figures.
    Returns None if this ticker has never had a bundle cached at all, or
    the cached info has no marketCap - NEVER triggers a fetch of its own."""
    path = _cache_path(ticker)
    try:
        if not os.path.exists(path):
            return None
        with open(path) as f:
            obj = json.load(f)
        cap = (obj.get("info") or {}).get("marketCap")
        return float(cap) if cap else None
    except Exception:
        return None


def peek_cached_bundle(ticker):
    """Read-only, NO-FETCH peek at whatever fundamentals bundle already
    happens to be cached for this ticker on disk - Commit S (21 Sep
    2026, owner-reported): the Admin Dashboard's operating-income audit
    must never make a live yfinance/EODHD call (auditing 2,000+ tickers
    live would be far too slow, and would hammer external services for
    a read-only diagnostic tool that already has no business fetching
    anything).

    Unlike get_bundle()/_read_cache(), this ignores the 24h TTL - a
    slightly stale cached bundle is still exactly as useful for
    comparing EBIT formulas against, same reasoning as peek_cached_
    market_cap() above. It still checks BUNDLE_VERSION, though (unlike
    that function): a bundle cached under an old schema could be
    missing rows or shaped differently, which is a real risk of
    silently wrong output for a numeric reconciliation tool like this
    one - not just a single scalar market-cap read.

    Returns None if this ticker has never had a bundle cached at all,
    its cache file is corrupt, or it was cached under a different
    BUNDLE_VERSION - NEVER triggers a fetch of its own. Callers (the
    audit tool) should treat None as "skip this ticker, list it as
    having no cache" rather than falling back to get_bundle()."""
    path = _cache_path(ticker)
    try:
        if not os.path.exists(path):
            return None
        with open(path) as f:
            obj = json.load(f)
        cache_meta = obj.get("meta") or {}
        if cache_meta.get("bundle_version") != BUNDLE_VERSION:
            return None
        return _bundle_from_cache(obj)
    except Exception:
        return None


def _write_cache(ticker, bundle):
    """Atomic write (tmp file + os.replace) so a crash mid-write never
    leaves a corrupt cache file behind. Best-effort - a write failure just
    means the next view re-fetches, same as a cold cache."""
    path = _cache_path(ticker)
    try:
        fd, tmp_path = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp_", suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump(_bundle_to_cache(bundle), f)
        os.replace(tmp_path, path)
    except OSError:
        pass


# Row-label substrings for the two NON-monetary row types a yfinance
# income/balance/cashflow statement can actually contain - a share count
# ("Basic Average Shares", "Diluted Average Shares", "Shares Outstanding")
# and a tax rate ("Tax Rate For Calcs"). Multiplying either by an FX rate
# would corrupt it, since neither is a dollar figure. Everything else in
# these statements (revenue, income, assets, EPS, etc.) genuinely is a
# dollar amount in the statement's own currency and does need converting.
_NON_MONETARY_ROW_PATTERNS = ("shares", "tax rate")


def _is_non_monetary_row(label):
    l = str(label).lower()
    return any(p in l for p in _NON_MONETARY_ROW_PATTERNS)


def _convert_statement_currency(df, from_ccy, to_ccy):
    """Multiply every MONETARY cell of a statement DataFrame by an fx
    rate, coercing anything non-numeric to NaN first so a stray
    string/None cell can never raise - same best-effort spirit as the
    rest of this module. Returns the input unchanged if it's empty or
    the conversion fails outright.

    Audit fix 1.7: this used to blanket-multiply the WHOLE DataFrame by
    `rate`, which would corrupt a share-count or tax-rate row if one were
    ever read from it - nothing downstream currently reads such a row
    through this path, so this was a landmine for the next metric added
    rather than a live bug (see _NON_MONETARY_ROW_PATTERNS above). Rows
    matching that list are coerced to numeric but left unconverted;
    everything else converts as before.

    B2.1 fix (27 Sep 2026, owner-directed): this used to take a single
    flat `rate` (TODAY's fx rate) and apply it to every COLUMN (fiscal
    year/quarter) alike - a statement column from 3 years ago got
    converted at today's rate, not that year's own rate. Every metric
    built from more than the newest column (historic P/E, the IV/BV
    series, Retained Earnings' multi-year windows, ...) was silently
    wrong for every year except the most recent whenever the fx rate
    had moved since. Now converts EACH column at that column's own
    period-end date, via currency_risk_engine.historical_fx_rate() -
    the same cached daily-close series the Currency Risk page already
    maintains, never a second live fetch per column.

    TASK 40 item 5 (Director-directed, 8 Nov 2026, ELS.AX live case):
    now returns (converted_df, converted_ok) instead of just
    converted_df. converted_ok is True only when there was nothing to
    convert (df is None/empty - trivially nothing to get wrong) or
    EVERY column's rate actually resolved; False whenever the `except`
    fallback below fired (returning `df` UNCONVERTED) or even ONE
    column's rate came back None - see historical_fx_rate()'s own
    comment on why that can still happen in a rare edge case. This
    function's one caller (get_bundle(), below) used to append
    flags=["currency_converted"] UNCONDITIONALLY once it had called
    this for all four statements, with no check that any of the four
    calls actually succeeded - a silently-swallowed exception (or a
    single column's rate lookup quietly falling through to None)
    left that ONE statement's DataFrame fully or partly UNCONVERTED
    while the flag still claimed full success. _dcf_info_with_
    verified_currency_override() (auto_compounder_engine.py, TASK 35
    item B) trusts that flag to skip re-converting cashflow_df itself
    - so a false "currency_converted" meant the Fair Value DCF path
    used ELS.AX's still-raw USD cashflow as if it were already AUD
    (understating intrinsic value by the USD/AUD fx rate), while the
    Deep Dive DCF path - which never reads this flag at all, see that
    module's own [dcf_diag] line - independently fetches a raw
    cashflow and converts it itself, landing on the correct, larger
    IV. Returning an honest ok=False here means get_bundle() can stop
    claiming "currency_converted" for a bundle it didn't actually
    fully convert, so the Fair Value path falls through to the DCF
    engine's own internal conversion instead - the same one Deep Dive
    already uses - rather than skipping it on a false promise."""
    if df is None or df.empty:
        return df, True
    try:
        numeric = df.apply(pd.to_numeric, errors="coerce")
        converted = numeric.copy()
        ok = True
        for col in numeric.columns:
            rate, _source = currency_risk_engine.historical_fx_rate(from_ccy, to_ccy, col)
            # Exchange-rate fallback-of-1 fix (3 Oct 2026, Director-
            # directed, Commit 6): get_bundle()'s own up-front gate
            # should already have skipped calling this function at all
            # for a pair with no basis for a rate - this is a defensive
            # backstop only (see historical_fx_rate()'s own comment on
            # why rate can still be None here in a rare edge case).
            # NaN, never a silent 1.0/None-multiply crash, for that one
            # column - same "fails soft, flags rather than invents"
            # philosophy as every other guard in this module. Also
            # marks the whole conversion not-fully-ok (TASK 40 item 5)
            # since at least one column is now NaN rather than genuinely
            # converted - a caller that only checks "did this raise"
            # would otherwise miss a partial conversion like this one.
            if rate is None:
                converted[col] = float("nan")
                ok = False
                continue
            converted[col] = numeric[col] * rate
        non_monetary = [label for label in numeric.index if _is_non_monetary_row(label)]
        if non_monetary:
            converted.loc[non_monetary] = numeric.loc[non_monetary]
        return converted, ok
    except Exception:
        return df, False


# -----------------------------------
# Price / dividend series (yfinance, both sources)
# -----------------------------------

def _monthly_series(hist_df):
    """yfinance history DataFrame -> ~10y of monthly closes (the LAST
    trading close of each month, labeled at that CALENDAR month's own
    last day), same "one point per month" shape the hand-built
    workbook's own price_history series uses.

    Audit fix B2.6 (27 Sep 2026, owner-directed, CONFIRMED BUG): this used
    to be `resample("MS").first()` - the FIRST trading close of each
    month, dated to that month's start. auto_compounder_engine.
    _year_end_prices() matches each fiscal year-end to the latest point
    "on or before" that end date, so for a fiscal year ending, say,
    2024-06-30, it would land on the close from the FIRST trading day of
    June (as early as 1 Jun) rather than the close nearest the real
    30 June year-end - up to a month of price drift feeding into every
    year's PE Ratio, Fair Value's PE-based method, Retained Earnings'
    Value Created chart, and Cost of Capital's WACC-by-year, all of which
    price a fiscal year's own EPS/equity against a stale month-open quote
    instead of the closing quote that fiscal year actually ended on.
    Grouping by (year, month) and keeping each group's LAST real trading
    close (not a resample bucket's first value) fixes this without
    changing the "one point per month" granularity the rest of this
    module and _year_end_prices() rely on.

    The DATE label for that price is the calendar month's own LAST day
    (e.g. "2024-06-30"), not the real trading date the close happened on
    (which could be a few days earlier around a weekend/holiday) -
    deliberately, so a stock's monthly grid and spx_prices_10y's monthly
    grid land on IDENTICAL date strings for the same (year, month) even
    when the two exchanges' actual last trading day of that month
    differs (different public holidays). Using the true trading date as
    the label instead would silently break _cov_corr()'s date-string join
    between a stock and the S&P 500 exactly whenever their calendars
    happened to diverge - the same class of join bug the tz-strip fix
    below was already written to prevent. This still fixes the pricing
    bug above (the VALUE is always the real last trading day's close,
    never a first-of-month or interpolated one) while keeping the join
    exchange-independent.

    (Historical note this fix also resolves as a side effect: yfinance's
    `.history()` index is tz-AWARE, localized to that ticker's own
    exchange - a plain `Timestamp.isoformat()` on a tz-aware value used
    to include that offset, so the SAME calendar month produced two
    different-looking date strings depending on which exchange the
    series came from, and _cov_corr()'s date-string join between a
    stock's prices_10y and spx_prices_10y silently found zero common
    keys for every non-US ticker. Labeling by (year, month) -> calendar
    month-end directly, rather than by the tz-aware Timestamp itself,
    means every ticker's dates land on one naive, exchange-independent
    grid with no tz-stripping step needed at all.)"""
    if hist_df is None or hist_df.empty or "Close" not in hist_df.columns:
        return {"dates": [], "prices": []}
    try:
        closes = hist_df["Close"].dropna().sort_index()
        if closes.empty:
            return {"dates": [], "prices": []}
        dates, prices = [], []
        for (y, m), group in closes.groupby([closes.index.year, closes.index.month]):
            month_end = datetime.date(int(y), int(m), calendar.monthrange(int(y), int(m))[1])
            dates.append(f"{month_end.isoformat()}T00:00:00")
            prices.append(round(float(group.iloc[-1]), 4))
        return {"dates": dates, "prices": prices}
    except Exception:
        return {"dates": [], "prices": []}


def _extract_splits(hist_df):
    """{"dates": [...], "ratios": [...]} for every non-zero "Stock
    Splits" event in an ALREADY-fetched yfinance history DataFrame -
    TASK 102 Part B item 3 (18 Dec 2026, Director-directed review
    fix): the new Shares Outstanding chart needs to tell a genuine
    stock split (the balance sheet's own "Ordinary Shares Number"
    jumping to reflect it) apart from an unrelated large share-count
    change (a merger, listing, or capital raise). "Stock Splits" is
    already a column on the SAME `hist` DataFrame prices_10y is built
    from (passed in here as `hist_df`) - no new Yahoo call. A ratio is
    yfinance's own convention: 2.0 for a 2-for-1 forward split, 0.5 for
    a 1-for-2 reverse split."""
    if hist_df is None or hist_df.empty or "Stock Splits" not in hist_df.columns:
        return {"dates": [], "ratios": []}
    try:
        col = hist_df["Stock Splits"].dropna().sort_index()
        col = col[col != 0]
        if col.empty:
            return {"dates": [], "ratios": []}
        return {
            "dates": [d.isoformat() for d in col.index.to_pydatetime()],
            "ratios": [float(v) for v in col.values],
        }
    except Exception:
        return {"dates": [], "ratios": []}


# -----------------------------------
# Source A: yfinance statements
# -----------------------------------

def _fetch_yfinance_statements(tk):
    income = balance = cashflow = pd.DataFrame()
    try:
        income = tk.income_stmt
    except Exception:
        pass
    try:
        balance = tk.balance_sheet
    except Exception:
        pass
    try:
        cashflow = tk.cashflow
    except Exception:
        pass
    return (
        income if isinstance(income, pd.DataFrame) else pd.DataFrame(),
        balance if isinstance(balance, pd.DataFrame) else pd.DataFrame(),
        cashflow if isinstance(cashflow, pd.DataFrame) else pd.DataFrame(),
    )


def _fetch_yfinance_quarterly_income(tk):
    """Quarterly income statement, same shape as the annual one (columns =
    quarter-end dates, newest first) - used ONLY to build a genuine
    trailing-twelve-month figure (sum of the last 4 quarters) for line
    items where "the latest annual column" is a bad stand-in for TTM,
    e.g. interest expense right after a company takes on new debt
    mid-fiscal-year: the annual column still reflects the old, mostly
    debt-free year, while the real run-rate has already jumped. Every
    other "TTM" figure in this app still means "latest annual column" -
    this is intentionally narrow, not a wholesale TTM redefinition."""
    try:
        q = tk.quarterly_income_stmt
        return q if isinstance(q, pd.DataFrame) else pd.DataFrame()
    except Exception:
        return pd.DataFrame()


def _fetch_yfinance_quarterly_cashflow(tk):
    """Quarterly cash-flow statement, same shape/convention as
    _fetch_yfinance_quarterly_income() above (columns = quarter-end
    dates, newest first) - added for TASK 68 (Director-directed, owner-
    approved, 20 Nov 2026) so auto_compounder_engine._fcf_ttm() can sum
    a genuine trailing-twelve-month Free Cash Flow from the last 4 real
    quarters, instead of relabeling the latest FISCAL YEAR's FCF as
    "TTM" (confirmed wrong live on WMS: FY Mar-2026 and the old "TTM"
    point both read 9.82x, while the owner's workbook's real TTM FCF
    gives 7.4x). yfinance-only, same as income_q - EODHD (the fallback
    annual source) has no quarterly endpoint this module uses, so a
    ticker on that source simply gets no real TTM here and falls back
    to the existing latest-FY convention, same as income_q's own
    EODHD-ticker behaviour today."""
    try:
        q = tk.quarterly_cashflow
        return q if isinstance(q, pd.DataFrame) else pd.DataFrame()
    except Exception:
        return pd.DataFrame()


# -----------------------------------
# Source B: EODHD statements (used only when EODHD_API_KEY is set, and only
# kept if it beats yfinance's own depth for this ticker)
# -----------------------------------

def _eodhd_symbol(ticker):
    t = ticker.upper()
    if t.endswith(".AX"):
        return t[:-3] + ".AU"
    if "." not in t:
        return t + ".US"
    return t


def _eodhd_statement_to_df(payload, section):
    """EODHD's Financials.<Statement>.yearly is {date_str: {field: value,
    ...}, ...} - transpose into a DataFrame shaped like yfinance's own
    (fields as the index, up to 10 most recent year-end dates as columns,
    newest first)."""
    try:
        yearly = (((payload.get("Financials") or {}).get(section) or {}).get("yearly") or {})
        if not yearly:
            return pd.DataFrame()
        dates = sorted(yearly.keys(), reverse=True)[:10]
        skip = {"date", "filing_date", "currency_symbol"}
        fields = set()
        for d in dates:
            fields.update((yearly.get(d) or {}).keys())
        fields -= skip
        data = {}
        for d in dates:
            row = yearly.get(d) or {}
            col = {}
            for f in fields:
                v = row.get(f)
                try:
                    col[f] = float(v) if v not in (None, "") else None
                except (TypeError, ValueError):
                    col[f] = None
            data[d] = col
        return pd.DataFrame(data)
    except Exception:
        return pd.DataFrame()


def _fetch_eodhd_statements(ticker, api_key):
    """Returns (income, balance, cashflow, years_found). Any piece that
    can't be parsed comes back as an empty DataFrame rather than raising."""
    symbol = _eodhd_symbol(ticker)
    url = f"https://eodhd.com/api/fundamentals/{symbol}?api_token={api_key}&fmt=json"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "stocksdeepdive/1.0"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), 0

    income = _eodhd_statement_to_df(payload, "Income_Statement")
    balance = _eodhd_statement_to_df(payload, "Balance_Sheet")
    cashflow = _eodhd_statement_to_df(payload, "Cash_Flow")
    years_found = max(
        len(income.columns) if not income.empty else 0,
        len(balance.columns) if not balance.empty else 0,
        len(cashflow.columns) if not cashflow.empty else 0,
    )
    return income, balance, cashflow, years_found


# -----------------------------------
# Public entry point
# -----------------------------------

# Audit fix 2.7: unlike every other feed in this module, this is
# deliberately called on EVERY get_bundle() invocation AND on every
# build_sections() cache-hit check (get_live_price(), added for fix 2.1) -
# "always live" is the whole point (see the docstring below), so it can't
# use the normal 24h/section-level caching. But that also means it was an
# unthrottled synchronous Yahoo call with no backoff on any cold-cache
# path or warm-cache staleness check. A short TTL, keyed by ticker, is
# long enough to collapse a burst of concurrent renders for the same
# ticker (several visitors hitting the same popular stock within a few
# seconds) down to one live fetch, but short enough to still catch a real
# intraday move almost immediately - the exact tradeoff this whole
# mechanism exists for.
_FRESH_PRICE_CACHE = {}
_FRESH_PRICE_TTL_SECONDS = 90


def _fetch_fresh_price(tk, known_pence_quoted=None):
    """A live-ish current price via yfinance's fast_info, which is backed by
    a lighter/faster-updating Yahoo endpoint than .info's own quoteSummary
    - unlike the rest of this bundle, this is deliberately called on EVERY
    get_bundle() invocation, cache hit or not, and patched over whatever
    price .info carries. Reason: the bundle (including .info, hence its
    price fields) is cached for 24h, and on a day with a large intraday
    move that leaves every price-derived Compounder View metric (PE-style
    ratios, market-cap-based WACC, Value vs Book) silently priced off a
    stale pre-move quote for up to 24h - confirmed live on OCL.AX, which
    dropped ~17% intraday while the cached bundle's .info still carried the
    prior close. fast_info's own several small internal requests are cheap
    enough to run unconditionally. Returns None on any failure (missing
    ticker, network hiccup, unexpected fast_info shape) - callers must
    treat that as "keep whatever price was already in info", not as a
    reason to fail the whole bundle.

    Cached for _FRESH_PRICE_TTL_SECONDS (see the constants above this
    function - audit fix 2.7) so a burst of concurrent requests for the
    same ticker collapses to one live fast_info call.

    Proposal 3 of the Director's PART 3 numbered fix-proposal round (8 Oct
    2026): Yahoo's fast_info quote for a GBp/GBX-quoted LSE ticker is
    returned in PENCE regardless of any normalisation already applied
    elsewhere - this function used to return that raw pence figure
    unconditionally, which _overlay_fresh_price() corrected for its own
    callers (see that function's own docstring) but get_live_price()'s
    callers never did, comparing a pounds-scale cached price against a
    pence-scale "fresh" one 100x too large.

    `known_pence_quoted`: True/False when the caller already knows this
    ticker's pence-quoted status from its own bundle's authoritative
    info["_price_quote_unit"] marker (from a full .info fetch) -
    _overlay_fresh_price() passes this explicitly, never None, so its own
    behaviour is unchanged by this fix. None (the default): this
    function's own best-effort fallback for a caller with no bundle info
    at all (get_live_price()) - checks fast_info's OWN "currency" field
    (the only GBp/GBX signal available without a full .info fetch) via
    _is_pence_quoted().

    The RAW (un-divided) price and raw currency are what's cached, not
    the normalised result - the /100 correction is re-applied AFTER
    every cache lookup, cache hit or miss, using THIS call's own
    known_pence_quoted/fast_info signal. This matters because two
    different callers can share one cache entry within the same 90s
    window: caching a pre-divided value would let whichever caller
    fetched first (right or wrong about the unit) silently dictate the
    unit for every other caller reading the same cached entry."""
    symbol = getattr(tk, "ticker", None)
    now = time.time()
    raw_price, raw_currency = None, None
    cached = _FRESH_PRICE_CACHE.get(symbol) if symbol else None
    if cached is not None and now - cached[2] < _FRESH_PRICE_TTL_SECONDS:
        raw_price, raw_currency, _ = cached
    else:
        try:
            fi = tk.fast_info
            for key in ("last_price", "lastPrice", "regularMarketPrice"):
                val = None
                try:
                    val = fi[key]
                except Exception:
                    pass
                if val is None:
                    val = getattr(fi, key, None)
                if isinstance(val, (int, float)) and val > 0:
                    raw_price = float(val)
                    break
            for key in ("currency", "Currency"):
                val = None
                try:
                    val = fi[key]
                except Exception:
                    pass
                if val is None:
                    val = getattr(fi, key, None)
                if val:
                    raw_currency = val
                    break
        except Exception:
            raw_price, raw_currency = None, None
        if symbol:
            _FRESH_PRICE_CACHE[symbol] = (raw_price, raw_currency, now)

    if raw_price is None:
        return None
    is_pence = known_pence_quoted if known_pence_quoted is not None else _is_pence_quoted(raw_currency)
    return raw_price / 100.0 if is_pence else raw_price


def get_live_price(ticker):
    """Public, cheap wrapper around _fetch_fresh_price() for callers that
    need to know "has this ticker moved" WITHOUT paying for a full
    get_bundle() call (statements, dividends, 10y monthly history, ...).

    Added for auto_compounder_engine.build_sections()'s cache-hit path: its
    24h section cache was found to short-circuit BEFORE get_bundle() is
    ever called (see build_sections()'s own comment), which meant the
    "always overlay a fresh price, cache hit or not" mechanism this module
    was built around (see _fetch_fresh_price's docstring - the OCL.AX
    incident) never actually ran for a returning visitor within that 24h
    window. build_sections() now uses this to cheaply check the live price
    against the price its cached section was built against, and forces a
    rebuild when they've diverged meaningfully - same intent as
    _fetch_fresh_price, reachable from a warm cache instead of only a cold
    one. Returns None on any failure, same fail-open contract as
    _fetch_fresh_price itself.

    Proposal 3 (8 Oct 2026): has no bundle info of its own, so this
    caller leaves known_pence_quoted at its default (None) -
    _fetch_fresh_price()'s own best-effort fast_info-currency check is
    the only GBp/GBX signal available here; see that function's own
    docstring for why this is safe to rely on (never a double-division,
    never a stale wrong-unit cache poisoning a more authoritative
    caller)."""
    try:
        return _fetch_fresh_price(yf.Ticker(ticker))
    except Exception:
        return None


def _shares_outstanding_fallback(info, income):
    """Best-effort share count for the handful of tickers where Yahoo's
    .info blob doesn't carry sharesOutstanding at all - root-caused live
    on CPRT (2026-08-31): its info blob had no sharesOutstanding, which
    silently broke far more than just the field itself. _overlay_fresh_price
    below, unable to recompute marketCap without a share count, was
    POPPING it - which cascaded into 6 Fundamentals ratios vanishing
    outright (add() drops a metric entirely when its value is None, same
    "missing" symptom the OCL.AX/CapEx-to-OCF incident hit): Price to
    Sales ratio, Market Cap/Tangible Asset Value, EV To Free Cash Flow,
    Free Cash Flow Yield, PFCF Ratio and Price to Equity Ratio all divide
    by (or build) mcap. Separately, auto_compounder_engine._bvps() reads
    info.get("sharesOutstanding") directly for Book Value Per Share/
    1.5xBV, so those two vanished too - 8 missing metrics from one absent
    upstream field, confirmed by diffing CPRT's live Fundamentals grid
    against OCL.AX's (which has the field and shows all of them).

    Two independent, already-available sources are tried before giving
    up: Yahoo's own impliedSharesOutstanding field (a separate
    quoteSummary field that's sometimes populated when sharesOutstanding
    isn't), then the income statement's own Diluted/Basic Average Shares
    row - the company's own filed share count, already trusted elsewhere
    in this codebase for the dual-class market-cap correction (see
    auto_compounder_engine.py's dual_class_mcap_fix, which reads the same
    row). Returns None (not a guess) if neither source has anything
    usable - callers keep today's existing no-marketCap fail-open
    behaviour in that case."""
    shares = info.get("sharesOutstanding")
    if isinstance(shares, (int, float)) and shares > 0:
        return shares
    implied = info.get("impliedSharesOutstanding")
    if isinstance(implied, (int, float)) and implied > 0:
        return implied
    if income is not None and not income.empty:
        for key in ("Diluted Average Shares", "Basic Average Shares"):
            if key in income.index:
                try:
                    row = income.loc[key].dropna()
                    if not row.empty:
                        val = float(row.iloc[0])
                        if val > 0:
                            return val
                except Exception:
                    pass
    return None


def _overlay_fresh_price(info, tk, income=None):
    """Patches info["currentPrice"] with a fresh fast_info quote (see
    _fetch_fresh_price) and RECOMPUTES info["marketCap"] from that fresh
    price x sharesOutstanding, rather than leaving Yahoo's own (possibly
    stale, pre-move) cached marketCap in place. Confirmed live on OCL.AX:
    after an earlier version of this fix that only patched currentPrice,
    Market Cap/TAV and Price to Equity Ratio still worked out to the old
    ~$7.46 close, because they were routing through this untouched cached
    field the whole time.

    An even earlier version of this fix just POPPED marketCap instead of
    recomputing it, on the theory that _basics() in
    auto_compounder_engine.py already recomputes price*shares itself when
    marketCap is missing - true, but that recomputed value only lives
    inside _basics()'s own returned dict, never written back into `info`.
    fcf_valuation_engine.growth_ceiling_for(info, ...) reads
    info.get("marketCap") directly (it has no such fallback), so popping
    the key meant it silently saw "no market cap" on EVERY ticker whenever
    a fresh price was available - which is essentially always, since
    fast_info rarely fails - and fell back to the flat 20% small-cap
    growth ceiling regardless of the company's actual size. Confirmed on
    CPU.AX: a large-cap (ASX-listed, market cap well over the USD $10B
    large-cap threshold) that should get the ~12% ceiling instead got 20%,
    which is why its Compounder View DCF/PE Forward/Rational Compounder
    Method/IV-BV all ran high versus the main site's own Intrinsic Value
    (which fetches `info` fresh via a separate, unmodified yf.Ticker(...).
    info call in app.py's get_ticker_info() and so was never affected).

    Recomputing (instead of popping) keeps both consumers correct: a
    stale cached marketCap is still never used, but a real, current one
    is always available.

    Stage 1a (3 Oct 2026, Director-directed, UK/Canada data layer): when
    `info["_price_quote_unit"] == "GBp"` (set by _normalize_pence_price_
    fields() when this bundle was first built - see that function's own
    docstring), the FRESH fast_info quote gets the same /100 treatment
    the rest of this ticker's price fields already got, since Yahoo's
    live feed itself is untouched by that normalisation - it still
    returns this ticker's price in pence on every call, cached bundle or
    not. Runs on EVERY call (this function's own "deliberately called
    unconditionally" contract, unchanged), including a cache-hit replay,
    which is exactly why the marker has to survive the cache round-trip
    on `info` itself rather than living only in the bundle's separate
    `meta` dict (this function never sees `meta`).

    Proposal 3 (8 Oct 2026): the /100 division itself now happens INSIDE
    _fetch_fresh_price(), passed this marker explicitly as `known_pence_
    quoted` - this function no longer divides a second time itself (that
    would have under-corrected a pence price to 1/100th of its already-
    normalised value once _fetch_fresh_price() started normalising on
    its own). Behaviour here is otherwise unchanged: this call always
    supplies a definite True/False (never None), so it never falls back
    to _fetch_fresh_price()'s own best-effort fast_info-currency guess -
    the bundle's own confirmed marker always wins over that guess.

    `income` (optional, the bundle's annual income-statement DataFrame):
    passed through to _shares_outstanding_fallback() so a ticker whose
    .info blob is simply missing sharesOutstanding (confirmed live on
    CPRT - see that function's own docstring) still gets a real,
    non-estimated share count instead of losing marketCap entirely. The
    backfilled share count is also written back into
    info["sharesOutstanding"] itself, so every other direct
    info.get("sharesOutstanding") reader downstream (auto_compounder_
    engine.py's _basics()/_bvps()) benefits from the same fallback
    without needing its own copy of this logic. Falls back to popping
    marketCap only when no share count can be found anywhere, matching
    the original fail-safe intent. Mutates and returns info; a no-op
    (returns info unchanged) if no fresh price is available."""
    fresh_price = _fetch_fresh_price(tk, known_pence_quoted=(info.get("_price_quote_unit") == "GBp"))
    if fresh_price is not None:
        info["currentPrice"] = fresh_price
        shares = _shares_outstanding_fallback(info, income)
        if isinstance(shares, (int, float)) and shares > 0:
            info["marketCap"] = fresh_price * shares
            info["sharesOutstanding"] = shares
        else:
            info.pop("marketCap", None)
    return info


# =====================================================================
# Stage 1a (3 Oct 2026, Director-directed, UK/Canada data layer): Yahoo
# quotes most London Stock Exchange prices in PENCE, with currency ==
# "GBp" (occasionally "GBX") - detected by that EXACT currency code
# only, NEVER by magnitude (a handful of LSE names, e.g. some
# investment trusts, genuinely quote in whole pounds with currency ==
# "GBP" and must pass through untouched). Normalised ONCE, here, where
# Yahoo data enters the app - see get_bundle()'s own call site for
# exactly where in its pipeline this runs (after the fresh-price
# overlay, before the financial/listing-currency statement conversion
# that already existed).
#
# Every consumer elsewhere in this app (fcf_valuation_engine.py/
# capm_engine.py/auto_compounder_engine.py/...) already uppercases
# info.get("currency") before using it as a dict key ("GBp".upper() ==
# "GBP"), which accidentally already masks the CURRENCY-CODE half of
# this bug - a GBp ticker already gets treated as "GBP" for FX/risk-
# free/perpetual-rate lookup purposes even without this fix. The
# actual, un-masked bug is the PRICE VALUE itself: nothing anywhere
# divided by 100, so every per-share price/ratio for a GBp ticker was
# exactly 100x too high.
# =====================================================================

_PENCE_CURRENCY_CODES = ("GBp", "GBX")

# Every info-blob field that is a PRICE (per-share, in the quote
# currency) - divided by 100 for a pence-quoted ticker. Explicitly NOT
# included: marketCap, enterpriseValue, sharesOutstanding (never per-
# share prices), and anything from the financial statements (handled by
# the pre-existing _convert_statement_currency() instead - statements
# are never denominated in pence regardless of the LISTING currency's
# own pence/pounds convention). trailingEps/forwardEps/bookValue/
# dividendRate/trailingAnnualDividendRate are handled separately below
# (their unit on a GBp ticker isn't confirmed to follow this same
# plain-pence convention).
_PENCE_PRICE_INFO_FIELDS = (
    "currentPrice", "regularMarketPrice", "previousClose",
    "regularMarketPreviousClose", "open", "regularMarketOpen",
    "dayHigh", "regularMarketDayHigh", "dayLow", "regularMarketDayLow",
    "fiftyTwoWeekHigh", "fiftyTwoWeekLow", "fiftyDayAverage",
    "twoHundredDayAverage", "bid", "ask",
    "targetMeanPrice", "targetHighPrice", "targetLowPrice", "targetMedianPrice",
)

# dividendRate/trailingAnnualDividendRate: same plain per-share-in-
# quote-currency convention as the price fields above (Yahoo's own
# stats page always pairs these directly against the price) - so these
# DO get the same divide-by-100 treatment, unlike trailingEps/
# forwardEps/bookValue just below, whose unit isn't confirmed to follow
# that same convention.
_PENCE_DIVIDEND_INFO_FIELDS = ("dividendRate", "trailingAnnualDividendRate")

# Per-share fundamentals whose unit on a GBp ticker is NOT confirmed -
# the Director's own explicit instruction: "do not assume". Dropped
# (never left in place carrying an unconfirmed unit) rather than
# divided. trailingEps/bookValue are then re-derived from this
# ticker's own statements by _derive_eps_bookvalue_from_statements()
# below (see get_bundle()'s own call site for where); forwardEps has no
# statement-derived substitute (no forecast line in a financial
# statement) and is simply left dropped.
_PENCE_UNCONFIRMED_UNIT_INFO_FIELDS = ("trailingEps", "forwardEps", "bookValue")


def _is_pence_quoted(raw_currency):
    """True iff `raw_currency` (info.get("currency"), READ BEFORE anyone
    has upper()-cased it) is EXACTLY "GBp" or "GBX" - never a magnitude
    guess. Some LSE names genuinely quote in whole pounds (currency ==
    "GBP") and must return False here."""
    return raw_currency in _PENCE_CURRENCY_CODES


# TASK 29 (Director-directed, 3 Nov 2026, real incident - BCG.L): the
# pre-existing GBp->GBP fix above (and its two history-series siblings
# below) was all-or-nothing - "ticker flagged GBp -> divide EVERY
# point/row in its price history by 100". That's correct for a
# CONSISTENTLY pence-quoted series, but Yahoo's own monthly/6-month
# history for some .L tickers switches units MID-SERIES (older months
# in pence, newer months already in pounds, for the SAME ticker) -
# verified live on BCG.L: current price GBP 2.30 (correct), but the
# 10y monthly chart read ~100-360 for most of the history then
# collapsed to ~2 from mid-2026 on, a "99% crash" that never happened.
# PE Ratio by Year (3,431x/3,516x/3,616x/1,779x vs a real TTM of
# 25.56x), PE Trailing's intrinsic value, and Retained Earnings' value-
# created-per-$ figure were all downstream of the same corrupted
# series. Why Yahoo's own series switches units mid-history was never
# verified - this fix doesn't depend on knowing why.
#
# Fix: per-POINT (or per-ROW, for an OHLC frame) repair instead of a
# blanket divide - compare EACH point against a known-good REFERENCE
# price (the ticker's own current price, already normalised to GBP)
# and only divide a point by 100 if its ratio to that reference falls
# in this range (~100x, with margin for real day-to-day price
# movement) - never touching a point that already agrees with the
# reference. A CONSISTENTLY pence-quoted ticker's history still gets
# every point divided (every point's ratio is ~100x) - same practical
# outcome as the old blanket rule for that case - but a MIXED series
# now repairs correctly, and a series that's already all in the
# reference's own unit is never touched at all.
_PENCE_HISTORY_REPAIR_RATIO_RANGE = (30.0, 300.0)

# TASK 29c (Director-directed, 4 Nov 2026, real incident - HSBA.L): the
# ratio-to-CURRENT-price check above only catches a pence segment
# whose ratio to TODAY's price still falls in the ~100x band - but a
# ticker whose price has risen a lot since that pence segment (HSBA.L:
# ~GBP 5-13 historically, now ~GBP 12.7; its mid-2020 pence closes
# ~300-370p are only ~24-29x today's price - UNDER the 30x floor
# above) slips through untouched, so the "repaired" series still shows
# a false ~30x spike and a 10y average pulled far above reality (GBP
# 23.73 live, "should be ~6-8"). Every .L ticker whose price has moved
# enough since a pence segment has the same gap - this isn't HSBA.L-
# specific.
#
# Fix: a SECOND, complementary detection signal, additive to the
# reference-price check above (never replacing it - that check still
# catches a CONSISTENTLY pence-quoted ticker and a BCG.L-shaped recent
# segment on its own). Yahoo's own pence<->pounds unit switch is a
# flat x100 data artifact, not a real trading event, so two ADJACENT
# trading days straddling the switch have nearly identical REAL
# prices - their ratio lands close to literally 100x regardless of
# how far either side has since drifted from today's price. Walking
# the series for a consecutive-pair ratio in this band - with margin
# either side of 100x for ordinary same-day price noise, never wide
# enough to also match a genuine single-day move - finds the switch
# boundary no matter what today's own price has done since.
_PENCE_HISTORY_NEIGHBOUR_JUMP_RATIO_RANGE = (50.0, 200.0)


def _neighbour_jump_segments(values):
    """[(start, end), ...] (end exclusive) - splits `values` at every
    index i where the consecutive VALID (finite, positive, numeric)
    points values[i-1]/values[i] differ by a ratio inside _PENCE_
    HISTORY_NEIGHBOUR_JUMP_RATIO_RANGE (~100x, with margin) - the
    signature of a pence<->pounds unit switch between two adjacent
    trading days, as opposed to a genuine price move (a real stock,
    even in a sharp crash or rally, never moves anywhere near
    50x-200x between two consecutive trading days).

    Returns [] - NOT one segment covering the whole range - when no
    jump is found anywhere in the series: with no detected switch
    boundary at all, there is no signal to act on, and this function's
    only caller (the pence-repair pass below) must stay a complete
    no-op for that series rather than judging the WHOLE thing as one
    segment against the reference price - a single all-encompassing
    segment's own median can easily sit on the "divide" side of a
    border-case value purely by chance (confirmed by this module's own
    ratio-boundary regression test), which would re-touch a point the
    reference-price pass (PASS 1) deliberately left alone as a genuine
    price, not a unit bug. A None/non-numeric/non-positive point never
    itself starts or ends a comparison (skipped when looking for the
    previous valid point to compare against), so a gap in the data can
    never be mistaken for a unit switch."""
    lo, hi = _PENCE_HISTORY_NEIGHBOUR_JUMP_RATIO_RANGE
    boundaries = []
    prev_valid = None
    for i, v in enumerate(values):
        if isinstance(v, (int, float)) and v == v and v > 0:
            if prev_valid is not None:
                ratio = max(v, prev_valid) / min(v, prev_valid)
                if lo <= ratio <= hi:
                    boundaries.append(i)
            prev_valid = v
    if not boundaries:
        return []
    segments = []
    start = 0
    for b in boundaries:
        segments.append((start, b))
        start = b
    segments.append((start, len(values)))
    return segments


def _segment_needs_divide(values, start, end, reference_price):
    """True if THIS segment's own representative value (the median of
    its valid numeric points) sits closer to `reference_price`, in
    log-space, after dividing by 100 than before - "which side of a
    detected jump is the pence side", decided purely by distance to
    the known-good reference price, never by which segment happens to
    be longer or come first/last in the series. False (never divide)
    for a segment with no usable value at all."""
    vals = sorted(v for v in values[start:end]
                   if isinstance(v, (int, float)) and v == v and v > 0)
    if not vals:
        return False
    n = len(vals)
    representative = vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2.0
    dist_raw = abs(math.log(representative / reference_price))
    dist_divided = abs(math.log((representative / 100.0) / reference_price))
    return dist_divided < dist_raw


def repair_mixed_unit_price_series(prices, reference_price, ticker=None, log=print,
                                    fallback_divide_all=True):
    """Per-point pence->GBP repair for a plain list of prices (get_
    bundle()'s own prices_10y["prices"], or a close-price series
    flattened to a list by a caller like nightly_scan._reprice_row())
    - see the module comment above _PENCE_HISTORY_REPAIR_RATIO_RANGE
    for the original incident/fix writeup, and the one above _PENCE_
    HISTORY_NEIGHBOUR_JUMP_RATIO_RANGE (TASK 29c) for the second,
    complementary pass this function now also runs.

    `reference_price` is this ticker's own CURRENT (or otherwise
    known-good) price, already normalised to the SAME unit the
    returned series should end up in - never the raw, possibly-still-
    pence info["currentPrice"]; normalisation must already have run
    before this is called. Every call site in this codebase only ever
    calls this once it already knows (from the ticker's own currency
    code, never a magnitude guess) that the series is nominally pence-
    quoted - so when `reference_price` itself isn't a usable positive
    number (no reference to repair against), `fallback_divide_all=True`
    (the default) falls back to the OLD blanket "/100 every point"
    behaviour rather than leaving a known-pence series completely
    unrepaired; passing False instead leaves `prices` completely
    unchanged in that case (the neighbour-jump pass below never runs
    either, in that case - it needs the same reference price the first
    pass does).

    PASS 1 (TASK 29/29b): a point whose ratio to `reference_price`
    falls in _PENCE_HISTORY_REPAIR_RATIO_RANGE is divided by 100.
    PASS 2 (TASK 29c): every point PASS 1 left untouched is then
    checked again via _neighbour_jump_segments()/_segment_needs_
    divide() above - a segment bordered by a ~100x neighbour-to-
    neighbour jump, whose own representative value sits closer to
    `reference_price` once divided, is divided as a WHOLE segment
    (never one point at a time, so a segment can't be split by its
    own internal day-to-day noise). A point PASS 1 already divided is
    never reconsidered or divided again.

    Logs one line - "[units] <TICKER> history repaired: N of M points
    rescaled pence->GBP" - only when N > 0 and `ticker` is given (N
    counting points from EITHER pass), so a log search for "[units]"
    shows exactly which tickers were actually affected; a point that
    already agrees with `reference_price` (and its own neighbours) is
    never counted or touched."""
    if prices is None:
        return prices
    prices = list(prices)
    if not prices:
        return prices
    if (not isinstance(reference_price, (int, float))
            or reference_price != reference_price or reference_price <= 0):
        if not fallback_divide_all:
            return prices
        repaired = [p / 100.0 if isinstance(p, (int, float)) and p == p else p for p in prices]
        if ticker:
            log(f"[units] {ticker} history repaired: {len(prices)} of "
                f"{len(prices)} points rescaled pence->GBP (no reference price - "
                f"fell back to rescaling the whole series)")
        return repaired
    lo, hi = _PENCE_HISTORY_REPAIR_RATIO_RANGE
    repaired = []
    rescaled = []
    for p in prices:
        if isinstance(p, (int, float)) and p == p and p > 0:
            ratio = p / reference_price
            if lo <= ratio <= hi:
                repaired.append(p / 100.0)
                rescaled.append(True)
                continue
        repaired.append(p)
        rescaled.append(False)

    for start, end in _neighbour_jump_segments(repaired):
        if _segment_needs_divide(repaired, start, end, reference_price):
            for i in range(start, end):
                if not rescaled[i] and isinstance(repaired[i], (int, float)) and repaired[i] == repaired[i]:
                    repaired[i] = repaired[i] / 100.0
                    rescaled[i] = True

    n_rescaled = sum(rescaled)
    if n_rescaled and ticker:
        log(f"[units] {ticker} history repaired: {n_rescaled} of "
            f"{len(prices)} points rescaled pence->GBP")
    return repaired


def repair_mixed_unit_price_dataframe(history_df, reference_price, ticker=None, log=print,
                                       fallback_divide_all=True):
    """Same two-pass per-row repair as repair_mixed_unit_price_series()
    above, for an OHLC(V) DataFrame (normalize_pence_quote()'s own
    `history_df`) - the "Close" column decides whether a given ROW is
    pence-shaped (PASS 1: its ratio to `reference_price`; PASS 2,
    TASK 29c: its own neighbour-jump segment membership - see that
    function's own docstring for both passes in full), then that SAME
    per-row decision is applied to every other OHLC column present, so
    one row's Open/High/Low/Close always move together rather than
    each column being judged independently (which could split a single
    day's own OHLC across two different units on a borderline ratio).
    Returns a COPY only if at least one row needed repair (from either
    pass); `history_df` itself is never mutated. None in, None out;
    unchanged if "Close" isn't a column.

    Every call site here only calls this once it already knows (from
    the ticker's own currency code) the frame is nominally pence-
    quoted, so when `reference_price` isn't a usable positive number,
    `fallback_divide_all=True` (the default) falls back to the OLD
    blanket "/100 every row" behaviour rather than leaving a known-
    pence frame completely unrepaired; False instead leaves
    `history_df` completely unchanged in that case (PASS 2 never runs
    either - it needs the same reference price PASS 1 does)."""
    if history_df is None or history_df.empty or "Close" not in history_df.columns:
        return history_df
    if (not isinstance(reference_price, (int, float))
            or reference_price != reference_price or reference_price <= 0):
        if not fallback_divide_all:
            return history_df
        history_df = history_df.copy()
        for col in ("Open", "High", "Low", "Close", "Adj Close"):
            if col in history_df.columns:
                history_df[col] = history_df[col] / 100.0
        if ticker:
            log(f"[units] {ticker} history repaired: {len(history_df)} of "
                f"{len(history_df)} points rescaled pence->GBP (no reference "
                f"price - fell back to rescaling the whole series)")
        return history_df
    lo, hi = _PENCE_HISTORY_REPAIR_RATIO_RANGE
    closes = history_df["Close"]
    ratios = closes / reference_price
    rescaled_mask = (closes.notna() & (ratios >= lo) & (ratios <= hi)).tolist()

    # PASS 2 (TASK 29c): the same neighbour-jump segment detection
    # repair_mixed_unit_price_series() runs, against the Close column
    # AFTER PASS 1's own divide - exactly the "run pass 2 on top of
    # pass 1's result, skip any point pass 1 already fixed" order that
    # function uses, so the two stay in lockstep.
    closes_after_pass1 = [
        (c / 100.0 if rescaled_mask[i] else c) for i, c in enumerate(closes.tolist())
    ]
    for start, end in _neighbour_jump_segments(closes_after_pass1):
        if _segment_needs_divide(closes_after_pass1, start, end, reference_price):
            for i in range(start, end):
                if not rescaled_mask[i]:
                    v = closes_after_pass1[i]
                    if isinstance(v, (int, float)) and v == v:
                        rescaled_mask[i] = True

    n_rescaled = sum(rescaled_mask)
    if n_rescaled == 0:
        return history_df
    history_df = history_df.copy()
    mask = pd.Series(rescaled_mask, index=history_df.index)
    for col in ("Open", "High", "Low", "Close", "Adj Close"):
        if col in history_df.columns:
            history_df.loc[mask, col] = history_df.loc[mask, col] / 100.0
    if ticker:
        log(f"[units] {ticker} history repaired: {n_rescaled} of "
            f"{len(history_df)} points rescaled pence->GBP")
    return history_df


def _normalize_pence_price_fields(info):
    """Stage 1a GBp->GBP normalisation, price-field half. Mutates and
    returns (info, price_quote_unit) where price_quote_unit is "GBp" or
    None. A no-op (info unchanged, None returned) when info["currency"]
    isn't exactly "GBp"/"GBX" - see _is_pence_quoted()'s own docstring -
    so every existing USD/AUD ticker's info is completely untouched by
    this function (T7's own regression requirement).

    Divides every field in _PENCE_PRICE_INFO_FIELDS/_PENCE_DIVIDEND_
    INFO_FIELDS by 100 (only the ones actually present - a missing
    field stays missing, never fabricated), rewrites info["currency"]
    to "GBP", and sets info["_price_quote_unit"] = "GBp" - an INTERNAL
    marker (not part of this module's own public bundle shape) that
    _overlay_fresh_price() reads on every subsequent call (including a
    cache-hit replay, since `info` - and this marker with it - round-
    trips through the JSON cache file faithfully) so a fresh fast_info
    quote, which Yahoo still returns in pence regardless of this
    normalisation, gets the same /100 treatment every time."""
    raw_ccy = info.get("currency")
    if not _is_pence_quoted(raw_ccy):
        return info, None
    for field in _PENCE_PRICE_INFO_FIELDS + _PENCE_DIVIDEND_INFO_FIELDS:
        val = info.get(field)
        if isinstance(val, (int, float)) and val == val:   # not NaN
            info[field] = val / 100.0
    # Lists & display Commit 4 (3 Oct 2026, Director-directed): forwardEps
    # is about to be popped below for the same "unit not confirmed" reason
    # as trailingEps/bookValue - stashed first as an internal marker so
    # _resolve_forward_eps_unit() (called later in get_bundle(), AFTER
    # trailingEps has been re-derived in pounds from this ticker's own
    # statements) has the raw value to resolve against. Never left in
    # `info`'s own public shape under its real name until resolved.
    _raw_forward_eps = info.get("forwardEps")
    if isinstance(_raw_forward_eps, (int, float)) and _raw_forward_eps == _raw_forward_eps:
        info["_raw_forward_eps_unconfirmed"] = _raw_forward_eps
    for field in _PENCE_UNCONFIRMED_UNIT_INFO_FIELDS:
        info.pop(field, None)
    info["currency"] = "GBP"
    info["_price_quote_unit"] = "GBp"
    return info, "GBp"


def _latest_statement_row_value(df, label_hints, exclude_hints=()):
    """Tolerant substring match on a statement DataFrame's own row
    labels (same "don't know the exact label in advance" convention
    capm_engine's own RBA/BoE column-finders use) - the latest (first)
    column's value of the first row whose lowercased label contains any
    of `label_hints` and none of `exclude_hints`. None if no matching
    row has a usable (non-NaN) value in its latest column."""
    if df is None or df.empty:
        return None
    for row_label in df.index:
        label = str(row_label).lower()
        if any(h in label for h in label_hints) and not any(e in label for e in exclude_hints):
            try:
                series = df.loc[row_label].dropna()
                if not series.empty:
                    return float(series.iloc[0])
            except Exception:
                continue
    return None


def _derive_eps_bookvalue_from_statements(info, income, balance):
    """Stage 1a (3 Oct 2026, Director-directed): for a GBp-normalised
    ticker, trailingEps/bookValue were just POPPED from `info` (see
    _normalize_pence_price_fields() above) because their unit on a GBp
    ticker isn't confirmed - re-derives both directly from this
    ticker's own statements instead of trusting the raw info field.
    Mutates and returns `info`. A no-op for any ticker without
    info["_price_quote_unit"] == "GBp" - every existing USD/AUD
    ticker's info is untouched (T7's own regression requirement).

    Must run AFTER the pre-existing financial-currency->listing-
    currency statement conversion (get_bundle()'s own call site order),
    so `income`/`balance` are already in the same GBP listing currency
    _normalize_pence_price_fields() just normalised the price to.

    trailingEps: latest column's Net Income / info["sharesOutstanding"]
    - a plain basic-EPS approximation, not Yahoo's own (possibly non-
    GAAP-adjusted) trailingEps, but genuinely sourced from this
    ticker's own statements rather than an unconfirmed-unit guess.
    bookValue: latest column's Stockholders Equity / sharesOutstanding,
    same convention. Leaves a field simply absent (never fabricates a
    number) when the needed row or a usable share count can't be found
    - same fail-safe philosophy as every other derived field in this
    module."""
    if info.get("_price_quote_unit") != "GBp":
        return info
    shares = info.get("sharesOutstanding")
    if not isinstance(shares, (int, float)) or shares <= 0:
        return info

    net_income = _latest_statement_row_value(
        income, ("net income",), exclude_hints=("discontinued", "noncontrolling", "minority")
    )
    if net_income is not None:
        info["trailingEps"] = net_income / shares

    equity = _latest_statement_row_value(
        balance, ("stockholders equity", "total equity", "common stock equity")
    )
    if equity is not None:
        info["bookValue"] = equity / shares

    return info


# Lists & display Commit 4 (3 Oct 2026, Director-directed): Stage 1a
# dropped forwardEps on every GBp ticker because its unit was unconfirmed
# (same "do not assume" rule as trailingEps/bookValue), leaving PE Forward
# blank for most London stocks. Resolved here against a figure whose unit
# IS known - the statement-derived trailing EPS in pounds _derive_eps_
# bookvalue_from_statements() just computed - rather than against the
# raw, still-GBp info["trailingEps"] (which was already popped and never
# trusted in the first place).
_FWD_EPS_POUNDS_RATIO_BAND = (0.2, 5.0)
_FWD_EPS_PENCE_RATIO_BAND = (20.0, 500.0)


def _resolve_forward_eps_unit(ticker, info, log=print):
    """Resolves info["_raw_forward_eps_unconfirmed"] (stashed by
    _normalize_pence_price_fields() before the real forwardEps field was
    popped) against info["trailingEps"] - MUST run after _derive_eps_
    bookvalue_from_statements() so that figure is already the statement-
    derived, pounds-denominated one (get_bundle()'s own call order).

    r = raw forwardEps / trailing EPS (pounds):
      0.2 <= r <= 5   -> forwardEps is already in pounds, used as-is.
      20 <= r <= 500  -> forwardEps is in pence, divided by 100.
      otherwise (including a zero/negative/missing trailing EPS) ->
        forwardEps left unset (n/a) - no confident unit, no guess.

    Sets info["forwardEps"] only when confidently resolved (absent
    otherwise - never a fabricated placeholder), and always removes the
    internal "_raw_forward_eps_unconfirmed" marker either way. Logs
    exactly one "[units] <ticker> forwardEps raw=... trailing_gbp=...
    ratio=... unit=... used=..." line per call (per this task's own
    specified format) whenever there was a raw value to resolve at all -
    even on the "unknown" branch, so a future ambiguous reading is
    self-diagnosing without a follow-up investigation, same philosophy
    as _check_price_unit_guard()'s own log line.

    A no-op (info unchanged, returns (info, None)) for any ticker with no
    stashed raw forwardEps at all - every non-GBp ticker, and a GBp
    ticker whose raw info never had a forwardEps to begin with. The pre-
    existing GBp PRICE rule (currency code only, never magnitude) is
    untouched - this only ever touches forwardEps.

    Returns (info, forward_eps_unit) where forward_eps_unit is
    "pounds"|"pence"|"unknown"|None (None = nothing to resolve)."""
    raw = info.pop("_raw_forward_eps_unconfirmed", None)
    if raw is None:
        return info, None

    trailing = info.get("trailingEps")
    ratio = None
    unit = "unknown"
    used = None
    if isinstance(trailing, (int, float)) and trailing > 0:
        ratio = raw / trailing
        lo, hi = _FWD_EPS_POUNDS_RATIO_BAND
        plo, phi = _FWD_EPS_PENCE_RATIO_BAND
        if lo <= ratio <= hi:
            unit = "pounds"
            used = raw
        elif plo <= ratio <= phi:
            unit = "pence"
            used = raw / 100.0

    if used is not None:
        info["forwardEps"] = used
    if log is not None:
        _trailing_str = f"{trailing:.4g}" if isinstance(trailing, (int, float)) else "n/a"
        _ratio_str = f"{ratio:.4g}" if ratio is not None else "n/a"
        _used_str = f"{used:.4g}" if used is not None else "n/a"
        log(
            f"[units] {ticker} forwardEps raw={raw:.4g} trailing_gbp={_trailing_str} "
            f"ratio={_ratio_str} unit={unit} used={_used_str}"
        )
    return info, unit


# Director addendum 2 (3 Oct 2026), Part 1, item B: live evidence found
# ~56 of 350 London companies had their dividends wrongly blanked -
# Yahoo's own dividendYield is a percent NUMBER for some tickers and a
# decimal fraction for others, and the old single-guess magnitude
# heuristic (">=1.5 -> percent, else fraction") picked the wrong one
# for any genuine yield between roughly 0% and 1.5% read as a fraction
# (e.g. Yahoo's 0.7000 for a 0.70%-yielding stock was kept AS a 70%
# fraction instead of divided to 0.0070, which then "disagreed" with
# the correctly-computed 0.0070 implied yield by 99% - entirely an
# artefact of guessing the wrong one of the two readings, not a real
# unit mismatch). Logged once per ticker (module-level set below) -
# the old code could run this check twice for the same ticker in one
# pipeline (normalize_pence_quote() AND get_bundle() each call it
# separately for the same GBp ticker) and logged twice.
_DIVIDEND_SUSPECT_LOGGED_TICKERS = set()


def _normalize_and_validate_pence_dividends(dividends, info, ticker=None, log=print):
    """Stage 1a (3 Oct 2026, Director-directed), revised by Director
    addendum 2 Part 1 item B (3 Oct 2026): for a GBp-normalised ticker,
    `dividends` (the per-event history series, fetched in the quote
    currency - pence, same as the raw price fields) gets the same /100
    treatment, THEN validated: the trailing-12-month total (from the
    now-pounds amounts) implies a dividend yield against
    info["currentPrice"] (already normalised to pounds by this point).

    Yahoo's own info["dividendYield"] is checked against BOTH of its two
    possible readings - as a decimal fraction (0.034) and as a bare
    percent number divided by 100 (3.4 -> 0.034) - and treated as
    agreeing if EITHER reading is within 20% relative of the implied
    yield (addendum 2's own instruction: "Treat the two as agreeing when
    Yahoo's figure matches ours within 20% EITHER as a fraction OR as a
    percent"). Only flagged (dividend_unit_suspect=True, dividends/
    dividendRate/trailingAnnualDividendRate all cleared to "n/a" by the
    caller - see get_bundle()'s own call site for exactly where that
    happens) when NEITHER reading agrees.

    A no-op (dividends unchanged, dividend_unit_suspect=False) for any
    non-GBp ticker, a GBp ticker with no dividend history at all
    (nothing to validate), or one with no info["dividendYield"]/price to
    compare against (can't validate either way - left as the plain
    /100-normalised amounts, not flagged, since "can't confirm" isn't
    the same claim as "confirmed wrong").

    Returns (dividends, dividend_unit_suspect)."""
    if info.get("_price_quote_unit") != "GBp":
        return dividends, False
    amounts = dividends.get("amounts") or []
    dates = dividends.get("dates") or []
    if not amounts:
        return dividends, False

    pence_amounts = [a / 100.0 for a in amounts]
    normalised = {"dates": dates, "amounts": pence_amounts}

    price = info.get("currentPrice")
    y_yield = info.get("dividendYield")
    if not (isinstance(price, (int, float)) and price > 0
            and isinstance(y_yield, (int, float)) and y_yield > 0):
        return normalised, False

    try:
        cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=366)
        ttm_total = sum(
            amt for d, amt in zip(dates, pence_amounts)
            if datetime.datetime.fromisoformat(d) >= cutoff
        )
    except Exception:
        return normalised, False
    if ttm_total <= 0:
        return normalised, False

    implied_yield = ttm_total / price

    # Two candidate readings of Yahoo's own number - fraction as-is, or
    # as a bare percent (divide by 100) - either one agreeing within 20%
    # relative is enough; only flag when NEITHER does.
    frac_candidate = y_yield
    pct_candidate = y_yield / 100.0
    agree_as_fraction = abs(implied_yield - frac_candidate) / frac_candidate <= 0.20
    agree_as_percent = abs(implied_yield - pct_candidate) / pct_candidate <= 0.20
    if agree_as_fraction or agree_as_percent:
        return normalised, False

    _t = ticker or "?"
    if _t not in _DIVIDEND_SUSPECT_LOGGED_TICKERS:
        _DIVIDEND_SUSPECT_LOGGED_TICKERS.add(_t)
        log(
            f"[units] {_t} dividend_unit_suspect: implied yield {implied_yield:.4f} vs "
            f"Yahoo dividendYield as fraction={frac_candidate:.4f} as percent={pct_candidate:.4f} "
            "- neither agrees within 20%"
        )
    return {"dates": [], "amounts": []}, True


def price_unit_guard_live():
    """TOP200_PRICE_GUARD_LIVE gate (TASK 42 item 1 follow-up,
    Director-directed, 11 Nov 2026): _check_price_unit_guard() itself
    was widened to run for EVERY ticker, not just GBp (TASK 42 item 1)
    - but the Director's own review found that flag is read by several
    downstream consumers (nightly_scan.py/deep_dive_engine.py zeroing
    Intrinsic Value, auto_compounder_engine.build_sections() returning
    None entirely, top100_engine.py's pre-scoring eligibility checks)
    that WITHHOLD a real, visible number or change selection - not
    merely log/flag. This gate decides whether the WIDENED part of
    that flag (a non-GBp ticker) is allowed to do any of that:

      unset/"0" (tonight's default): only a GBp ticker's own suspect
        flag withholds anything - BYTE-IDENTICAL to this guard's pre-
        TASK-42 behaviour. A non-GBp ticker still gets flagged/logged/
        counted (see price_unit_suspect_effective's own docstring
        below) but nothing it touches changes.
      "1": every ticker's suspect flag withholds, matching the widened
        guard 1:1.

    _check_price_unit_guard() itself is NEVER gated by this - it keeps
    running, flagging and logging for every ticker regardless, so the
    Director's own "how many tickers get flagged" count is real and
    immediate tonight. The Director flips this on Railway by hand
    after reviewing that count - this task never sets it."""
    return os.environ.get("TOP200_PRICE_GUARD_LIVE", "0").strip() == "1"


def _check_price_unit_guard(ticker, info, raw_price_before_divide, price_quote_unit=None, log=print):
    """Stage 1a (3 Oct 2026, Director-directed) runtime guard -
    VALIDATION, not detection (detection is the exact "GBp"/"GBX"
    currency-code check in _is_pence_quoted() above; this never decides
    WHETHER to normalise, only whether the result makes sense). For a
    ticker _normalize_pence_price_fields() just normalised, cross-checks
    price (now in pounds) x sharesOutstanding against marketCap - if
    they disagree by more than 5%, something about this normalisation
    can't be trusted, so the caller (get_bundle()) flags the whole
    bundle rather than let a silently-wrong IV/MOS compute on top of it.

    Stage 1a-fix (3 Oct 2026, Director-directed, F2): the log line now
    also carries shares/mcap/ratio, not just the (price*shares)/mcap
    ratio under the name "mcap_check" - the live SHEL.L/TSCO.L SUSPECT
    readings (ratio 0.01, not ~1.00 as expected for a ticker whose own
    marketCap is already pounds-denominated) needed those raw figures
    to actually confirm the root cause: get_bundle()'s own call site
    used to run _overlay_fresh_price() BEFORE this ticker's "_price_
    quote_unit" marker was set (see get_bundle()'s own comment at its
    call site), so on a ticker's first-ever fetch the fresh fast_info
    quote was still in pence when it got multiplied into marketCap,
    corrupting it to a 100x-too-large pence-scale figure that this
    guard's OWN price (already correctly divided by then) could never
    agree with. Fixed by reordering that call site; this log line's
    extra fields are kept so the next live SUSPECT reading (if any)
    is self-diagnosing without a follow-up investigation.

    Logs exactly one line per checked ticker, success or failure. TASK
    102 Part C (18 Dec 2026, Director/owner-directed, live .OL case):
    this guard runs for EVERY ticker regardless of currency (TASK 42
    item 1, above), but the log line's own wording used to say
    "GBp->GBP" unconditionally, nonsensical for a non-GBp ticker (e.g.
    a Norwegian .OL/NOK name). `price_quote_unit` (optional - None
    behaves exactly like before for any caller that omits it, i.e.
    every call site this guard already had before this fix) decides
    the wording: "[units] <TICKER> GBp->GBP raw=<raw> price=<normalised>
    ..." only when `price_quote_unit == "GBp"` (a genuine pence-
    quoted ticker); otherwise "[units] <TICKER> price=<normalised> ...".
    `raw` is the PRE-divide price (what Yahoo actually returned),
    `price` the post-divide figure, `ratio` = (price * shares) /
    marketCap (1.00 == perfect agreement).

    Returns (price_unit_suspect: bool, reason: str or None). A no-op
    (False, None, nothing logged) when marketCap or sharesOutstanding
    isn't available at all - nothing to cross-check against, same
    "missing data never blocks a valuation on its own" philosophy as
    the rest of this app; this guard can only ever ADD a red flag,
    never silently clear one."""
    price = info.get("currentPrice")
    shares = info.get("sharesOutstanding")
    market_cap = info.get("marketCap")
    if not (isinstance(price, (int, float)) and isinstance(shares, (int, float))
            and isinstance(market_cap, (int, float)) and market_cap > 0 and shares > 0):
        return False, None
    ratio = (price * shares) / market_cap
    suspect = abs(ratio - 1.0) > 0.05
    _unit_label = "GBp->GBP " if price_quote_unit == "GBp" else ""
    log(
        f"[units] {ticker} {_unit_label}raw={raw_price_before_divide} price={price:.2f} "
        f"shares={shares:.0f} mcap={market_cap:.0f} ratio={ratio:.2f} "
        f"{'SUSPECT' if suspect else 'ok'}"
    )
    if suspect:
        return True, "price unit could not be confirmed"
    return False, None


def normalize_pence_quote(ticker, info, history_df=None, dividends=None, log=print):
    """Stage 1a-fix (3 Oct 2026, Director-directed, F1): the SAME GBp->
    GBP pence normalisation get_bundle() applies inline to its own
    bundle (see that function's own call site), exposed here as a
    public, no-fetch, pure-mutation entry point for every OTHER path in
    this codebase that reads a raw Yahoo info/.history()/.dividends()
    quote OUTSIDE get_bundle()'s own pipeline - confirmed live on
    SHEL.L/TSCO.L: the Deep Dive headline (deep_dive_engine.analyze(),
    via app.py's get_ticker_info()/get_price_history() - a raw,
    uncached-by-this-module yfinance fetch, a DIFFERENT path from
    fundamentals_data.get_bundle()'s own bundle) and nightly_scan.
    analyze_ticker_lite() (its own standalone tk.info/tk.history() fetch,
    duplicated rather than imported from app.py - see that function's
    own docstring) both showed a pence price next to a genuinely-pounds
    Intrinsic Value, because Stage 1a's own pence fix only ever reached
    get_bundle()'s bundle, never these two callers' raw fetches. Both
    now call this immediately after their own raw fetch, before any
    price/currency-derived computation (current_price, MOS, fear/greed,
    dividend_ttm, reverse DCF, ...) runs on top of it - see this fix
    commit's own report for the exact call sites.

    Mutates and returns (info, history_df, dividends, meta):
      - info: the same mutation _normalize_pence_price_fields()/_check_
        price_unit_guard() apply inside get_bundle() - price fields
        /100, currency rewritten to "GBP", trailingEps/forwardEps/
        bookValue dropped (no statement re-derivation here - unlike
        get_bundle(), these callers' own cashflow_df-based DCF already
        converts a GBp ticker's FCF correctly via fcf_valuation_
        engine's own financialCurrency->trading-currency fx_rate() call,
        independent of this function; EPS/book value are display-only
        fields on these two pages, left dropped rather than guessed,
        same "do not assume" rule as get_bundle()'s own fields).
      - history_df: a COPY with Open/High/Low/Close/Adj Close divided
        by 100 (whichever columns are actually present) - same price
        convention as the plain info fields. None in, None out.
      - dividends: a COPY of a raw yfinance dividends Series, divided
        by 100 and validated against info["dividendYield"] the same way
        _normalize_and_validate_pence_dividends() validates get_
        bundle()'s own dividend series - cleared to an empty Series on
        disagreement (dividend_unit_suspect=True). None in, None out.
      - meta: {"price_quote_unit", "price_unit_suspect",
        "price_unit_suspect_reason", "dividend_unit_suspect"} - same
        shape as get_bundle()'s own bundle["meta"].

    A no-op (info/history_df/dividends unchanged, every meta flag
    False/None) for any ticker whose raw info["currency"] isn't exactly
    "GBp"/"GBX" - see _is_pence_quoted()'s own docstring - so every
    existing USD/AUD ticker's Deep Dive headline/nightly scan row is
    completely unaffected by this function. Never raises - every step
    already fails safe on missing/malformed data, same philosophy as
    every other function in this module."""
    raw_price_for_guard = info.get("currentPrice")
    info, price_quote_unit = _normalize_pence_price_fields(info)

    meta = {
        "price_quote_unit": price_quote_unit,
        "price_unit_suspect": False,
        "price_unit_suspect_reason": None,
        "dividend_unit_suspect": False,
    }
    _is_london_ticker = isinstance(ticker, str) and ticker.upper().endswith(".L")
    if price_quote_unit != "GBp":
        # TASK 29b (Director-directed, 3 Nov 2026, real incident -
        # BCG.L, repeat): this used to bail out here completely for
        # any non-GBp-flagged ticker - correct for a genuinely plain-
        # GBP ticker (nothing to normalise), but BCG.L proved two
        # separate things wrong with that assumption for a ".L"
        # ticker specifically:
        #   (a) its raw history_df can still switch pence/pounds mid-
        #       series even when its own info["currency"] isn't GBp/
        #       GBX - repaired below, fallback_divide_all=False (never
        #       blanket-divide a series this function has no pence-
        #       currency-code confirmation for - that safety net stays
        #       reserved for a GBp-flagged ticker below).
        #   (b) Yahoo's own info["currency"] for BCG.L is "EUR" - its
        #       FINANCIAL REPORTING currency, not its LSE LISTING
        #       currency - and every caller of this function (deep_
        #       dive_engine.py's own `"currency": info.get("currency")`
        #       headline field, api_v1.py, portfolio_charts_engine.py,
        #       portfolio_health_engine.py) treats info["currency"] as
        #       the display/listing currency, so the Deep Dive price
        #       chart's own y-axis showed "EUR" next to a GBP price.
        #       The LSE's own primary listing currency for a ".L"
        #       ticker is always GBP (or GBp pence, already normalised
        #       to GBP above) regardless of what currency the company
        #       REPORTS its financials in - forced here, once, for
        #       every ".L" ticker, rather than trusting Yahoo's
        #       info["currency"] field to mean "listing currency" (it
        #       doesn't always). Scoped to display only - this never
        #       touches financialCurrency-driven statement conversion
        #       elsewhere (get_bundle()'s own separate fin_ccy/list_ccy
        #       logic, untouched by this function).
        if _is_london_ticker:
            info["currency"] = "GBP"
            if history_df is not None and not history_df.empty:
                history_df = repair_mixed_unit_price_dataframe(
                    history_df, info.get("currentPrice"), ticker=ticker, log=log,
                    fallback_divide_all=False,
                )
        return info, history_df, dividends, meta

    suspect, reason = _check_price_unit_guard(ticker, info, raw_price_for_guard,
                                               price_quote_unit=price_quote_unit, log=log)
    meta["price_unit_suspect"] = suspect
    meta["price_unit_suspect_reason"] = reason

    if history_df is not None and not history_df.empty:
        # TASK 29 (Director-directed, 3 Nov 2026, real incident -
        # BCG.L): per-row repair instead of a blanket "/100 every row"
        # - see the module comment above _PENCE_HISTORY_REPAIR_RATIO_
        # RANGE for why. `info["currentPrice"]` is already normalised
        # to GBP by _normalize_pence_price_fields() above.
        history_df = repair_mixed_unit_price_dataframe(
            history_df, info.get("currentPrice"), ticker=ticker, log=log
        )

    if dividends is not None and not dividends.empty:
        divs_dict = {
            "dates": [d.isoformat() for d in dividends.index.to_pydatetime()],
            "amounts": [float(v) for v in dividends.values],
        }
        _normalised_dict, dividend_unit_suspect = _normalize_and_validate_pence_dividends(
            divs_dict, info, ticker=ticker, log=log
        )
        meta["dividend_unit_suspect"] = dividend_unit_suspect
        if dividend_unit_suspect:
            dividends = dividends.iloc[0:0]
            info.pop("dividendRate", None)
            info.pop("trailingAnnualDividendRate", None)
        else:
            dividends = dividends / 100.0

    return info, history_df, dividends, meta


# TASK 92b (Director-directed, 4 Dec 2026) - EPS row labels local to this
# diagnostic only, mirroring auto_compounder_engine._ROW_ALIASES["basic_eps"]/
# ["net_income"] exactly (never imported - auto_compounder_engine imports
# THIS module, so the reverse import would be circular; same "mirror, don't
# cross-import" convention every row-alias list in this codebase follows).
_EPS_DIAG_EPS_LABELS = ("Basic EPS", "Diluted EPS")
_EPS_DIAG_NET_INCOME_LABELS = (
    "Net Income", "Net Income Common Stockholders", "Net Income Continuous Operations", "netIncome",
)


_EPS_DIAG_DILUTED_AVG_SHARES_LABEL = "Diluted Average Shares"
_EPS_DIAG_BASIC_AVG_SHARES_LABEL = "Basic Average Shares"
# TASK 94c (4 Dec 2026) - mirrors auto_compounder_engine._ROW_ALIASES
# ["ordinary_shares_number"] exactly, same "mirror, don't cross-import"
# convention every label constant in this diagnostic already follows.
_EPS_DIAG_ORDINARY_SHARES_LABEL = "Ordinary Shares Number"
# TASK 94d (4 Dec 2026) - short codes for _resolve_eps_at_col()'s own
# method strings, for the new fy_methods= log field below (one FY
# column's own resolver tier can differ from another's - eps_method
# alone only ever showed the LATEST column's).
_EPS_DIAG_METHOD_ABBR = {
    "reported": "rep", "computed_avg_shares": "avg",
    "computed_period_end_shares": "pe", "computed_current_shares": "cur",
    "none": "non",
}


# TASK 94b-diag (4 Dec 2026, now REMOVED by TASK 94c): a temporary raw-
# payload diagnostic (direct Yahoo fundamentals-timeseries GETs,
# logged as "[eps_raw]"/"[eps_raw_full]") confirmed the root cause live
# on MCD: Railway's own request gets http=200 with ONLY annualTotal
# Revenue back (has_BasicEPS=False, has_DilutedAverageShares=False);
# the identical request from a residential browser returns them. Yahoo
# withholds per-share series from Railway's server IP specifically -
# not fixable on our side. Diagnostic done, so the two GETs/helpers
# that made it are removed here along with their own tests; see TASK
# 94c's own _resolve_eps_at_col() tier below for the fix this evidence
# led to.


def _log_eps_diag(ticker, bundle):
    """ONE log line per ticker per process, called once get_bundle()'s own
    bundle is finished being built (after the source - yfinance or EODHD -
    is chosen) - see this module's TASK 92 report: Earnings Trends shows
    only the TTM EPS bar for every company, and this sandbox cannot reach
    Yahoo to confirm why live. This line answers it from a real production
    page load: the live yfinance version, the actual annual column dates,
    and whether the Basic/Diluted EPS row is present and non-empty.

    TASK 94 (4 Dec 2026): extended with the shared EPS resolver's own
    diagnosis - has_diluted_avg_shares/has_basic_avg_shares (whether the
    tier-2 computation has what it needs), eps_method/q_eps_method (what
    the resolver actually did for the latest annual/quarterly column -
    "reported"|"computed_avg_shares"|"computed_period_end_shares"|
    "computed_current_shares"|"none"), and basis_check (the share-class/
    ADR guard's own verdict - "ok"|"mismatch"|"skipped" when trailingEps
    is missing). Takes the whole `bundle` now (was `income, source,
    statement_years`) so it can reach auto_compounder_engine's resolver/
    guard functions and `income_q`/`info` - imported LOCALLY here (never
    at module level: auto_compounder_engine imports this module, so a
    module-level import back would be circular; a deferred import inside
    this function is safe, since by the time get_bundle() actually runs,
    both modules are already fully loaded).

    TASK 94c (4 Dec 2026): has_ord_shares_annual/has_ord_shares_q - does
    the balance sheet carry an "Ordinary Shares Number" row the new
    tier-3 resolver (NI / period-end shares) can use. This codebase
    fetches only the ANNUAL balance sheet (bundle["balance"]) - no
    quarterly one, anywhere - so has_ord_shares_q reads bundle.get(
    "balance_q"), which is always None today and so always logs False;
    it stays here, honestly reflecting that real gap, so it starts
    reflecting real data the moment (if ever) a future task adds a
    quarterly balance fetch, with zero further change to this function.

    TASK 94d (4 Dec 2026, log-only add-on): fy_methods - the resolver's
    own method for EVERY annual column, newest first, abbreviated
    (rep=reported, avg=computed_avg_shares, pe=computed_period_end_
    shares, cur=computed_current_shares, non=none) - eps_method above
    only ever showed the LATEST column's own method, so a company
    whose tier varies year to year (e.g. a recent IPO with no prior-
    year average-share row) was invisible until now.

    TASK 94d (4 Dec 2026, item 2/5, log-only add-on): share_factor -
    the ADR share-count correction auto_compounder_engine._adr_share_
    factor() computed for this ticker (1.0000 for everyone except a
    US-listed ADR - see that function's own docstring), threaded into
    this diagnostic's own resolver calls above so eps_method/q_eps_
    method/fy_methods reflect the SAME tier-3 divisor the real EPS
    resolution now uses.

    NEVER changes behaviour - no change to _eps_series()/_eps_ttm(),
    _ROW_ALIASES, caching, or source selection; this function only reads
    bundle fields already chosen for the bundle and prints lines.
    Wrapped in try/except by its own caller, so any failure here (an
    unexpected income shape, a missing yfinance attribute) can never break
    the page - the diagnostic itself must never become a new liability on
    the read path it is trying to explain."""
    income = bundle.get("income")
    income_q = bundle.get("income_q")
    info = bundle.get("info") or {}
    meta = bundle.get("meta") or {}
    source = meta.get("source")
    statement_years = meta.get("statement_years")

    idx = [] if income is None or income.empty else list(income.index)
    cols = []
    if income is not None and not income.empty:
        for c in income.columns:
            try:
                cols.append(c.date().isoformat())
            except Exception:
                cols.append(str(c))
    has_basic_eps = "Basic EPS" in idx
    has_diluted_eps = "Diluted EPS" in idx
    eps_row = next((lbl for lbl in _EPS_DIAG_EPS_LABELS if lbl in idx), None)
    eps_nonnull = int(income.loc[eps_row].notna().sum()) if eps_row is not None else 0
    has_net_income = any(lbl in idx for lbl in _EPS_DIAG_NET_INCOME_LABELS)
    has_diluted_avg_shares = _EPS_DIAG_DILUTED_AVG_SHARES_LABEL in idx
    has_basic_avg_shares = _EPS_DIAG_BASIC_AVG_SHARES_LABEL in idx

    balance = bundle.get("balance")
    balance_idx = [] if balance is None or getattr(balance, "empty", True) else list(balance.index)
    has_ord_shares_annual = _EPS_DIAG_ORDINARY_SHARES_LABEL in balance_idx
    balance_q = bundle.get("balance_q")
    balance_q_idx = [] if balance_q is None or getattr(balance_q, "empty", True) else list(balance_q.index)
    has_ord_shares_q = _EPS_DIAG_ORDINARY_SHARES_LABEL in balance_q_idx

    import auto_compounder_engine as _ace

    shares = info.get("sharesOutstanding")
    # TASK 94d (4 Dec 2026, item 5) - the same ADR share-count
    # correction _eps_series_detailed()/_eps_ttm_core() now apply
    # (item 2), threaded here too so this diagnostic's own eps_method/
    # q_eps_method/fy_methods reflect the SAME resolver calls those
    # functions actually make, not an unconnected tier-3 divisor.
    share_factor = _ace._adr_share_factor(ticker, info, balance)
    eps_method = "none"
    fy_methods = []
    if income is not None and not income.empty:
        _, eps_method = _ace._resolve_eps_at_col(income, income.columns[0], current_shares=shares,
                                                  balance_df=balance, share_factor=share_factor)
        for c in income.columns:
            _, _fy_m = _ace._resolve_eps_at_col(income, c, current_shares=shares, balance_df=balance,
                                                 share_factor=share_factor)
            fy_methods.append(_EPS_DIAG_METHOD_ABBR.get(_fy_m, _fy_m))
    q_eps_method = "none"
    if income_q is not None and not income_q.empty:
        _, q_eps_method = _ace._resolve_eps_at_col(
            income_q, income_q.columns[0], current_shares=shares, balance_df=balance, share_factor=share_factor)

    # TASK 96 item 6 (10 Dec 2026, log-only add-on) - which tier-3 sub-
    # choice (_period_end_shares_divisor(), item 1/2) the LATEST annual
    # column actually used, mirroring eps_method's own "latest column
    # only" scope; "current" when the latest column fell all the way
    # to tier 4 instead (no period-end shares at all). None whenever
    # neither tier fired (reported/avg-shares/no-data).
    eps_divisor = None
    if income is not None and not income.empty:
        if eps_method == "computed_period_end_shares":
            _, eps_divisor = _ace._period_end_shares_divisor(balance, income.columns[0], share_factor)
        elif eps_method == "computed_current_shares":
            eps_divisor = "current"

    trailing_eps = info.get("trailingEps")
    if not trailing_eps:
        basis_check = "skipped"
    else:
        ttm_value, _ttm_flagged = _ace._eps_ttm(bundle, ticker=ticker)
        basis_check = "ok" if ttm_value is None else (
            "mismatch" if _ace._eps_basis_mismatch(ttm_value, trailing_eps, ticker=ticker) else "ok"
        )

    # TASK 96 item 5 (10 Dec 2026, INVESTIGATE FIRST, log-only) - the
    # Director's own WMS live report (TTM shows 5.64 vs TradingView
    # 5.26, q_eps_method=computed_current_shares, basis_check=ok, yet
    # TASK 94d's trailingEps-display substitution did not apply) asked
    # for used_reported_ttm/the flag reasons/trailingEps's own value,
    # plus which net-income row the quarterly TTM sum actually used
    # (the Director's own hint: "looks like continuing ops 435.75M vs
    # NI 405.49M"). This sandbox has no live network access to confirm
    # against real WMS data, so these are logged for the Director's own
    # next live run to read directly, rather than guessed at here.
    # used_reported_ttm True would mean the DISPLAYED TTM figure IS
    # trailingEps itself (so a 5.64-vs-5.26 gap would be a cross-vendor
    # difference, not a bug here); False means 5.64 is the genuinely
    # COMPUTED quarterly sum - and q_ni_row naming a continuing-
    # operations-style label (rather than the plain "Net Income" row)
    # for the latest quarter would confirm _EPS_NUMERATOR_LABELS'
    # substring fallback picked the wrong row for this ticker's own
    # quarterly statement (the exact ambiguity fcf_valuation_engine.
    # _row_with_label()'s own docstring, Addendum 2 item 7, already
    # flags as a risk for this fallback pattern).
    _, _, _ttm_basis_mismatch_diag, used_reported_ttm = _ace._eps_ttm_core(bundle, ticker=ticker)
    q_ni_row = None
    q_ni_value = None
    if income_q is not None and not income_q.empty:
        q_ni_row = _ace._find_row(income_q, _ace._EPS_NUMERATOR_LABELS)
        if q_ni_row is not None:
            try:
                q_ni_value = float(income_q.loc[q_ni_row][income_q.columns[0]])
            except Exception:
                q_ni_value = None

    # Space-free for every token (same convention this whole log line
    # already follows, e.g. annual_cols=[...] is the one deliberate
    # exception the test's own parser special-cases) - a raw repr of a
    # row LABEL like "Net Income Continuous Operations" would otherwise
    # embed spaces and corrupt the simple space-split key=value parser.
    q_ni_row_token = q_ni_row.replace(" ", "_") if q_ni_row else None

    print(
        f"[eps_diag] {ticker} source={source} statement_years={statement_years} "
        f"yfinance={getattr(yf, '__version__', 'unknown')} annual_cols={cols} "
        f"has_basic_eps={has_basic_eps} has_diluted_eps={has_diluted_eps} "
        f"eps_nonnull={eps_nonnull} has_net_income={has_net_income} n_income_rows={len(idx)} "
        f"has_diluted_avg_shares={has_diluted_avg_shares} has_basic_avg_shares={has_basic_avg_shares} "
        f"has_ord_shares_annual={has_ord_shares_annual} has_ord_shares_q={has_ord_shares_q} "
        f"eps_method={eps_method} q_eps_method={q_eps_method} basis_check={basis_check} "
        f"fy_methods={','.join(fy_methods)} share_factor={share_factor:.4f} "
        f"eps_divisor={eps_divisor} used_reported_ttm={used_reported_ttm} trailing_eps={trailing_eps} "
        f"q_ni_row={q_ni_row_token} q_ni_value={q_ni_value}"
    )


def get_bundle(ticker, force_refresh=False):
    """The statement/price/dividend bundle for one ticker - see the module
    docstring for the exact shape. Cached 24h on the persisted volume;
    pass force_refresh=True to bypass the cache (e.g. an admin rebuild
    action, mirroring compounder_data.json's own rebuild pattern).

    The price fields inside the (potentially 24h-stale) cached bundle are
    always overlaid with a fresh fast_info quote before returning - see
    _fetch_fresh_price's docstring. This runs on every call, cached or not,
    so it takes effect immediately on deploy without waiting for any cache
    to expire and without needing a BUNDLE_VERSION bump."""
    ticker = (ticker or "").strip().upper()
    if not ticker:
        return None

    if not force_refresh:
        cached = _read_cache(ticker)
        if cached is not None:
            cached["info"] = _overlay_fresh_price(
                cached.get("info") or {}, yf.Ticker(ticker), income=cached.get("income")
            )
            return cached

    flags = []
    tk = yf.Ticker(ticker)

    try:
        info = tk.info or {}
        if not isinstance(info, dict):
            info = {}
    except Exception:
        info = {}
        flags.append("info_unavailable")

    income, balance, cashflow = _fetch_yfinance_statements(tk)
    statement_years = max(
        len(income.columns) if not income.empty else 0,
        len(balance.columns) if not balance.empty else 0,
        len(cashflow.columns) if not cashflow.empty else 0,
    )
    source = "yfinance"

    # TASK 42 item 2 (Director-directed, 8 Nov 2026, ELS.AX live case):
    # this ticker genuinely reports in a different financialCurrency
    # than its listing currency (confirmed: deep_dive_engine.py's own
    # SEPARATE, independent tk.info fetch - app.get_ticker_info(), a
    # different yf.Ticker() instance/HTTP call - reliably returns
    # financialCurrency="USD" for ELS.AX), but THIS bundle's own `info`
    # (fetched just above) came back with financialCurrency missing on
    # a fresh, live, post-TASK-40 production fetch (confirmed via a
    # [dcf_diag] line pulled minutes after that deploy: fcf_base was
    # still the RAW, unconverted 11,079,942 figure on a bundle whose own
    # cache_age was 0.19s - genuinely freshly built, not a stale cache
    # artifact). Two independent live yfinance .info calls for the SAME
    # ticker, seconds apart, disagreeing on field completeness is a
    # known Yahoo-backend quirk (a degraded/partial quoteSummary
    # response on one specific request) - not something TASK 40's own
    # fix (which only addresses a conversion that silently FAILED, not
    # a conversion that correctly saw "nothing to convert" because the
    # one field it needs was simply missing from this fetch) could ever
    # catch, since get_bundle()'s own currency-conversion gate
    # (`if fin_ccy and list_ccy and fin_ccy != list_ccy:` a few lines
    # below) never even runs when fin_ccy is empty - there's genuinely
    # nothing to convert from THIS fetch's point of view.
    #
    # Retry ONCE, narrowly: only when this ticker clearly HAS real
    # statement history (statement_years > 0 - an ETF/fund with no
    # financials genuinely has no financialCurrency to report, and
    # retrying for every such ticker on every scan would double a live
    # call for no benefit) and `info` otherwise looks like a real,
    # populated quote (`currency` present - a `financialCurrency` gap
    # alongside an EMPTY info dict entirely is the pre-existing
    # "info_unavailable" case above, not this one) but is specifically
    # missing financialCurrency. A fresh yf.Ticker(ticker) instance (not
    # the SAME `tk` object, in case any client-side caching lives on the
    # instance itself) - logged once either way so a still-missing
    # field after the retry is visible rather than silently accepted.
    if (statement_years > 0 and info.get("currency") and not info.get("financialCurrency")):
        try:
            _retry_info = yf.Ticker(ticker).info or {}
        except Exception:
            _retry_info = {}
        _retry_fin_ccy = _retry_info.get("financialCurrency") if isinstance(_retry_info, dict) else None
        if _retry_fin_ccy:
            info["financialCurrency"] = _retry_fin_ccy
            flags.append("financial_currency_retry_recovered")
            print(f"[fin_ccy_retry] {ticker}: financialCurrency missing on first .info fetch, "
                  f"recovered '{_retry_fin_ccy}' on retry")
        else:
            flags.append("financial_currency_missing")
            print(f"[fin_ccy_retry] {ticker}: financialCurrency still missing after retry "
                  f"(currency={info.get('currency')!r}) - treated as genuinely unavailable")

    api_key = os.environ.get("EODHD_API_KEY")
    if api_key:
        e_income, e_balance, e_cashflow, e_years = _fetch_eodhd_statements(ticker, api_key)
        if e_years > statement_years:
            income, balance, cashflow, statement_years = e_income, e_balance, e_cashflow, e_years
            source = "eodhd"
        elif e_years == 0:
            flags.append("eodhd_unavailable")

    if statement_years == 0:
        flags.append("no_statements")

    # Stage 1a-fix (3 Oct 2026, Director-directed, F2): GBp->GBP pence
    # normalisation now runs BEFORE the fresh-price overlay just below -
    # reordered from Stage 1a's own original sequence (overlay, then
    # normalise), which is what produced the live SHEL.L/TSCO.L
    # mcap_check=0.01 bug. Root cause: _overlay_fresh_price() recomputes
    # info["marketCap"] = fresh_price * shares on EVERY call, and only
    # divides fresh_price by 100 first when info["_price_quote_unit"]
    # == "GBp" is ALREADY set - a marker _normalize_pence_price_fields()
    # itself sets. On a ticker's first-ever fetch (this cold-fetch path,
    # not the cache-hit path above, which already has the marker from a
    # prior run), the marker didn't exist yet when the overlay used to
    # run first, so the overlay multiplied the still-in-pence fresh
    # quote straight into marketCap - corrupting it to a 100x-too-large
    # pence-scale figure. The later currentPrice/100 division (old
    # order: normalise ran AFTER the overlay) fixed the price but never
    # touched that already-corrupted marketCap (by design - marketCap
    # is never itself divided, see _PENCE_PRICE_INFO_FIELDS's own
    # exclusion list), so _check_price_unit_guard()'s price*shares/
    # marketCap cross-check came out at price/raw_price = 1/100 = 0.01
    # instead of ~1.00. Normalising FIRST means the marker is already
    # set by the time the overlay runs, so its own fresh_price/100
    # branch fires and marketCap gets recomputed from the CORRECT,
    # already-divided price - exactly as today's T1-T3 fixtures already
    # expect (those fixtures' own fast_info raises AttributeError, so
    # _fetch_fresh_price returns None and the overlay never exercises
    # this path at all - which is why this ordering bug shipped past
    # Stage 1a's own test suite and only showed up against a real,
    # live fast_info quote). `raw_price_for_guard` is the PRE-divide
    # price - .info's own currentPrice, captured before either step
    # touches it - for the runtime guard's own log line below.
    raw_price_for_guard = info.get("currentPrice")
    info, price_quote_unit = _normalize_pence_price_fields(info)

    # Same fresh-quote overlay as the cache-hit path above (see
    # _overlay_fresh_price's docstring) - .info's own price/marketCap
    # fields can lag even on a live fetch, so this isn't just a
    # cache-staleness patch. Runs AFTER the statements fetch (so
    # _shares_outstanding_fallback() has this ticker's own income
    # statement on hand - see that function's own docstring, the CPRT
    # incident) and AFTER pence normalisation (see this block's own
    # comment just above - the F2 fix).
    info = _overlay_fresh_price(info, tk, income=income)

    # TASK 42 item 1 (Director-directed, 8 Nov 2026, GQG.AX live case,
    # approved): this guard used to run only for a GBp-detected ticker -
    # a price*shares-vs-marketCap mismatch for ANY OTHER currency went
    # completely unchecked. GQG.AX's own live price (0.94) is close to
    # its real AUD price (~1.42) divided by a plausible AUD/USD rate -
    # exhaustively searched (get_bundle()'s own price/overlay/fresh-
    # price code, app.py's SEPARATE get_price_history()/get_ticker_
    # info() fetches, nightly_scan.py's own price derivation, top100_
    # engine's cross-listing traded-value calc) and found NO fx_rate()/
    # static-fallback call anywhere in a PRICE computation - every one
    # of those sites converts a STATEMENT or DCF cash-flow figure, never
    # a quote price. The leading remaining explanation is a genuine
    # Yahoo-side data inconsistency for this specific ticker (its own
    # quoteSummary price module serving a USD-looking figure while
    # marketCap/other modules may still reflect the real AUD one) - not
    # a conversion bug in this codebase to "undo". This guard already
    # catches exactly that SHAPE of problem (an independent price vs.
    # marketCap disagreement) regardless of currency or root cause, so
    # it now runs for every ticker - flag-only, same as before: it can
    # only ever ADD "price_unit_suspect" (withholding IV/MOS, per
    # build_sections()'s own existing contract), never silently clear
    # one. The log line's own "GBp->GBP" wording is now conditional on
    # price_quote_unit=="GBp" (TASK 102 Part C, 18 Dec 2026, Director/
    # owner-directed review fix - live .OL case: this guard's own
    # ungated run for every ticker used to carry that wording
    # unconditionally too, nonsensical for a non-GBp ticker) - see that
    # function's own docstring. The guard's own SUSPECT gating is
    # unchanged - still ungated, exactly as TASK 42 item 1 intended.
    price_unit_suspect, price_unit_suspect_reason = _check_price_unit_guard(
        ticker, info, raw_price_for_guard, price_quote_unit=price_quote_unit
    )
    if price_unit_suspect:
        flags.append("price_unit_suspect")

    # income_q: quarterly income statement, yfinance-only regardless of
    # which annual source won above (EODHD has no quarterly endpoint this
    # module uses) - see _fetch_yfinance_quarterly_income's docstring for
    # why this exists (a real trailing-4-quarter sum for the handful of
    # line items where the latest annual column is a bad TTM stand-in).
    # Best-effort: an empty result here degrades those specific metrics
    # back to the annual-column convention, same as before this existed.
    income_q = _fetch_yfinance_quarterly_income(tk)
    if income_q.empty:
        flags.append("quarterly_income_unavailable")

    # cashflow_q: quarterly cash-flow statement - TASK 68 (Director-
    # directed, owner-approved, 20 Nov 2026). Same "yfinance-only,
    # best-effort, an empty result just degrades back to the existing
    # latest-FY convention" treatment as income_q just above - see
    # _fetch_yfinance_quarterly_cashflow()'s own docstring.
    cashflow_q = _fetch_yfinance_quarterly_cashflow(tk)
    if cashflow_q.empty:
        flags.append("quarterly_cashflow_unavailable")

    # Currency fix: statement line items (the income/balance/cashflow/
    # income_q DataFrames) are reported in the company's financialCurrency,
    # but price/market-cap-derived figures elsewhere in the app are in its
    # listing currency - for a handful of ASX-listed, USD-reporting names
    # (CSL.AX, RMD.AX, CPU.AX, ...) those two diverge, and mixing raw
    # statement rows with the listing-currency price without conversion
    # silently produces ratios off by the fx rate. Convert every statement
    # DataFrame into the listing currency here, once, so nothing downstream
    # has to know this ever happened.
    #
    # Bug fix: this used to ALSO multiply info["trailingEps"]/["forwardEps"]
    # by the same fx rate, on the assumption that yfinance reports those two
    # quote-level fields in financialCurrency too, same as the statements.
    # Root-caused via a live production diagnostic on CPU.AX (2026-08-29):
    # its quarterly income statement was unavailable that day (a routine
    # yfinance gap - see _eps_ttm), so the app fell back to this now-doubly
    # -converted trailingEps, landing on $2.06 - a ~40% overstatement
    # against TradingView's own $1.57 AUD "Basic EPS (TTM)" figure and,
    # independently, Yahoo Finance's own Statistics page for CPU.AX, which
    # shows "Diluted EPS (ttm): 1.48" - almost exactly the PRE-multiply raw
    # value (2.0553 / 1.40 = 1.468). Both external sources display their
    # EPS figure paired directly against the AUD price, confirming
    # trailingEps/forwardEps come back from yfinance already in the
    # LISTING currency (same as currentPrice), not financialCurrency - so,
    # unlike the statement DataFrames, they must NOT be converted again
    # here. (info["currentPrice"]/["regularMarketPrice"] were never
    # converted either, for the same reason - this brings trailingEps/
    # forwardEps into line with that existing, correct assumption.)
    fin_ccy = (info.get("financialCurrency") or "").upper()
    list_ccy = (info.get("currency") or "").upper()
    fx_unavailable, fx_unavailable_reason = (False, None)
    fx_check_result = None
    if fin_ccy and list_ccy and fin_ccy != list_ccy:
        # TASK 97 (10 Dec 2026, Director-directed, VALE live case):
        # verify, against the statements' OWN revenue, that fin_ccy is
        # actually trustworthy for this ticker before converting at all -
        # see fcf_valuation_engine.verify_statement_currency()'s own
        # docstring (VALE's cash-flow is already "Currency in USD" even
        # though financialCurrency reads BRL; the old unconditional
        # conversion below shrank its OCF/FCF/EPS/PE/Fair Value ~5x).
        # Must run on `income` BEFORE _convert_statement_currency() ever
        # touches it - the comparison is only valid against the raw,
        # not-yet-converted statement.
        fx_check_result = fcf_valuation_engine.verify_statement_currency(
            ticker, info, income, fin_ccy, list_ccy
        )
    if fx_check_result is not None and fx_check_result["decision"] == "skip":
        # Statements are already in listing currency - never convert
        # them (that would be the exact VALE-shaped double-conversion
        # bug this task fixes). All five DataFrames are left exactly as
        # fetched.
        flags.append("currency_skip_verified")
    elif fin_ccy and list_ccy and fin_ccy != list_ccy:
        # Exchange-rate fallback-of-1 fix (3 Oct 2026, Director-directed,
        # Commit 6): confirm this fin_ccy->list_ccy pair can actually be
        # converted at all (live, static, or cross-rate-via-USD) BEFORE
        # converting every statement DataFrame - live evidence: "[fx]
        # GEL->GBP fallback 1 (live fetch failed)", a FTSE 100 company
        # reporting in Georgian lari valued as if 1 GEL = 1 GBP. Checked
        # once here, up front, rather than inside _convert_statement_
        # currency()'s own per-column historical_fx_rate() calls - a
        # pair unresolvable today is unresolvable for every column
        # regardless of that column's own period-end date
        # (unresolvability is a property of the currency pair, not the
        # date - the live/static/cross-rate checks fx_rate() runs are
        # all date-independent).
        _fx_check, _ = fcf_valuation_engine.fx_rate(fin_ccy, list_ccy)
        if _fx_check is None:
            fx_unavailable = True
            fx_unavailable_reason = f"no exchange rate for {fin_ccy}"
            flags.append("fx_unavailable")
        else:
            # B2.1 fix: each column now fetches ITS OWN period-end rate
            # inside _convert_statement_currency() - no single up-front
            # `fx` value to gate on any more (see that function's own
            # docstring for why a flat rate here was the bug).
            #
            # TASK 40 item 5 (Director-directed, 8 Nov 2026, ELS.AX live
            # case): _convert_statement_currency() now reports whether
            # it actually converted each statement (see its own
            # docstring) - this is now the ONLY call site, so changing
            # its return shape to (df, ok) is safe. flags only gets
            # "currency_converted" when ALL FOUR genuinely converted;
            # otherwise "currency_conversion_partial", so a downstream
            # consumer of this flag (auto_compounder_engine._dcf_info_
            # with_verified_currency_override(), TASK 35 item B) can no
            # longer be told a statement was converted when it wasn't -
            # a false "currency_converted" is exactly what made the
            # Fair Value DCF path use ELS.AX's still-raw USD cashflow as
            # if it were already AUD, understating its intrinsic value
            # against the Deep Dive page's own (correct) figure.
            income, _income_ok = _convert_statement_currency(income, fin_ccy, list_ccy)
            balance, _balance_ok = _convert_statement_currency(balance, fin_ccy, list_ccy)
            cashflow, _cashflow_ok = _convert_statement_currency(cashflow, fin_ccy, list_ccy)
            income_q, _income_q_ok = _convert_statement_currency(income_q, fin_ccy, list_ccy)
            cashflow_q, _cashflow_q_ok = _convert_statement_currency(cashflow_q, fin_ccy, list_ccy)
            if _income_ok and _balance_ok and _cashflow_ok and _income_q_ok and _cashflow_q_ok:
                flags.append("currency_converted")
            else:
                flags.append("currency_conversion_partial")
            # TASK 97: disclose when the conversion above ran WITHOUT
            # verified evidence (missing totalRevenue/income_df, or a
            # ratio that matched neither the "genuinely financialCurrency"
            # nor the "already listing currency" band) - converts exactly
            # as before either way, this is informational only.
            if fx_check_result is not None:
                if fx_check_result["decision"] == "convert_unverified":
                    flags.append("fx_unverified")
                elif fx_check_result["decision"] == "convert_ambiguous":
                    flags.append("fx_ambiguous")

    # Stage 1a (3 Oct 2026, Director-directed): trailingEps/bookValue
    # re-derivation for a GBp-normalised ticker - see _derive_eps_
    # bookvalue_from_statements()'s own docstring. Must run AFTER the
    # financial/listing-currency conversion just above, so `income`/
    # `balance` are already in the same GBP listing currency the price
    # was just normalised to. A no-op for every non-GBp ticker.
    info = _derive_eps_bookvalue_from_statements(info, income, balance)

    # Lists & display Commit 4 (3 Oct 2026, Director-directed): forward
    # P/E resolution for pence-quoted London tickers - must run AFTER the
    # trailingEps re-derivation just above (resolved against that, not
    # the raw GBp-unit info field). A no-op for every non-GBp ticker.
    info, forward_eps_unit = _resolve_forward_eps_unit(ticker, info)

    try:
        # TASK 102 Part B (17 Dec 2026, Director/owner-directed): yfinance's
        # own .history() defaults to auto_adjust=True (the dividend-AND-
        # split-backward-adjusted close) when this kwarg is left
        # unspecified - wrong for every consumer of prices_10y below
        # (_year_end_prices()'s own PE-by-year/PE-average/Fair-Value-PE-
        # method/Value-Created/WACC-by-year, the Price History chart,
        # Share Price Growth, Covariance/Correlation vs S&P 500, and the
        # IV/BV-vs-Price chart) - every one of them needs the price a
        # holder actually paid/received AT THAT POINT IN TIME, not a
        # value backward-shifted to account for dividends not yet paid.
        # Confirmed live-shaped: a high-dividend payer (KO/VALE-style)
        # shows a materially LOWER adjusted close than its real historical
        # quote the further back the monthly point is from today, wrongly
        # shrinking every one of those historical PE/price comparisons.
        # auto_adjust=False explicitly requests the RAW (unadjusted) close
        # instead - splits still apply (correctly - a 2:1 split really did
        # halve the per-share price), only the dividend-backward-adjustment
        # component is removed.
        hist = tk.history(period="10y", interval="1mo", auto_adjust=False)
    except Exception:
        hist = None
        flags.append("price_history_unavailable")
    prices_10y = _monthly_series(hist)
    # TASK 102 Part B item 3 (18 Dec 2026, Director-directed review
    # fix): capture any real split events from the SAME `hist` just
    # fetched above - no new Yahoo call. auto_compounder_engine's new
    # Shares Outstanding chart uses this to tell a genuine, Yahoo-
    # unadjusted split apart from an unrelated large share-count
    # change - see _extract_splits()'s own docstring.
    splits = _extract_splits(hist)
    _is_london_ticker = isinstance(ticker, str) and ticker.upper().endswith(".L")
    if not prices_10y["dates"]:
        flags.append("price_history_unavailable")
    elif price_quote_unit == "GBp" or _is_london_ticker:
        # TASK 29 (Director-directed, 3 Nov 2026, real incident -
        # BCG.L): this used to be a blanket "/100 every point" - see
        # the module comment above _PENCE_HISTORY_REPAIR_RATIO_RANGE
        # for why that's wrong whenever Yahoo's own series switches
        # units mid-history. Per-point repair instead, against this
        # ticker's own current price (info["currentPrice"] - already
        # normalised to GBP by _normalize_pence_price_fields() above).
        #
        # TASK 29b (Director-directed, 3 Nov 2026, real incident -
        # BCG.L, repeat): the repair above never ran at all for
        # BCG.L, because its own info["currency"] is a plain "GBP"
        # (never GBp/GBX) even though its Yahoo history series still
        # switches pence/pounds mid-history - gating this repair on
        # price_quote_unit == "GBp" assumed the currency CODE always
        # agrees with what the HISTORY series actually does, which
        # Yahoo's own data doesn't guarantee. Every ".L" ticker now
        # gets the same per-point repair regardless of its info
        # currency; fallback_divide_all stays False for a ticker that
        # was never pence-CONFIRMED (never blanket-divide a series
        # that might genuinely already be all in GBP) - only a GBp-
        # flagged ticker keeps the old safety-net fallback.
        prices_10y = {
            "dates": prices_10y["dates"],
            "prices": repair_mixed_unit_price_series(
                prices_10y["prices"], info.get("currentPrice"), ticker=ticker,
                fallback_divide_all=(price_quote_unit == "GBp"),
            ),
        }

    try:
        div = tk.dividends
        if div is not None and not div.empty:
            dividends = {
                "dates": [d.isoformat() for d in div.index.to_pydatetime()],
                "amounts": [round(float(v), 6) for v in div.values],
            }
        else:
            dividends = {"dates": [], "amounts": []}
    except Exception:
        dividends = {"dates": [], "amounts": []}
        flags.append("dividends_unavailable")

    # Stage 1a (3 Oct 2026, Director-directed): dividend pence
    # normalisation + validation against info["dividendYield"] - see
    # _normalize_and_validate_pence_dividends()'s own docstring. On
    # disagreement, the dividend SERIES is cleared to n/a by that
    # function itself; dividendRate/trailingAnnualDividendRate (already
    # /100-divided by _normalize_pence_price_fields() above, on the
    # SAME unconfirmed assumption the series validation just rejected)
    # are cleared here too, for the same reason.
    dividend_unit_suspect = False
    if price_quote_unit == "GBp":
        dividends, dividend_unit_suspect = _normalize_and_validate_pence_dividends(
            dividends, info, ticker=ticker
        )
        if dividend_unit_suspect:
            info.pop("dividendRate", None)
            info.pop("trailingAnnualDividendRate", None)
            flags.append("dividend_unit_suspect")

    try:
        # TASK 102 Part B: same explicit auto_adjust=False as the
        # ticker's own prices_10y above, for consistency - an index has
        # no dividends/splits of its own to adjust for, so this is a
        # no-op in practice, but relying on that silently (rather than
        # stating the same intent explicitly on both calls) would be
        # the wrong kind of coincidence to depend on.
        spx_hist = yf.Ticker("^GSPC").history(period="10y", interval="1mo", auto_adjust=False)
        spx_prices_10y = _monthly_series(spx_hist)
    except Exception:
        spx_prices_10y = {"dates": [], "prices": []}
        flags.append("spx_history_unavailable")

    bundle = {
        "info": info,
        "income": income,
        "balance": balance,
        "cashflow": cashflow,
        "income_q": income_q,
        "cashflow_q": cashflow_q,
        "prices_10y": prices_10y,
        "dividends": dividends,
        "spx_prices_10y": spx_prices_10y,
        "splits": splits,
        "meta": {
            "source": source,
            "statement_years": statement_years,
            "fetched_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "flags": flags,
            "bundle_version": BUNDLE_VERSION,
            # Stage 1a (3 Oct 2026, Director-directed, UK/Canada data
            # layer) - see _normalize_pence_price_fields()/_check_price_
            # unit_guard()/_normalize_and_validate_pence_dividends()'s
            # own docstrings. price_quote_unit is "GBp" or None (never a
            # non-None value for a non-GBp ticker); price_unit_suspect/
            # price_unit_suspect_reason let a consumer withhold IV/MOS
            # for a ticker whose pence normalisation didn't cross-check
            # against marketCap; dividend_unit_suspect marks the
            # dividend series/rate as not-trusted-as-pence after all.
            "price_quote_unit": price_quote_unit,
            "price_unit_suspect": price_unit_suspect,
            "price_unit_suspect_reason": price_unit_suspect_reason,
            # TASK 42 item 1 follow-up (Director-directed, 11 Nov
            # 2026): the GATED version of price_unit_suspect above -
            # True only when a GBp ticker's own flag fired (the pre-
            # TASK-42 behaviour, always in effect) OR TOP200_PRICE_
            # GUARD_LIVE is on. Every consumer that WITHHOLDS a real
            # number (nightly_scan.py/deep_dive_engine.py zeroing
            # Intrinsic Value, auto_compounder_engine.build_sections()
            # returning None, top100_engine.py's pre-scoring
            # eligibility) reads THIS field, never the raw one above -
            # price_unit_suspect itself stays the raw, ungated
            # diagnostic (display/counting only: market_readiness_
            # engine.price_guard_flags(), snapshot_render.py's hint
            # text, the admin panel's own count).
            "price_unit_suspect_effective": bool(
                price_unit_suspect and (price_quote_unit == "GBp" or price_unit_guard_live())
            ),
            "dividend_unit_suspect": dividend_unit_suspect,
            # Lists & display Commit 4 (3 Oct 2026, Director-directed):
            # "pounds"|"pence"|"unknown"|None (None = not a GBp ticker) -
            # see _resolve_forward_eps_unit()'s own docstring.
            "forward_eps_unit": forward_eps_unit,
            # Exchange-rate fallback-of-1 fix (3 Oct 2026, Director-
            # directed, Commit 6) - same "withhold IV/MOS for this
            # ticker" contract as price_unit_suspect above: auto_
            # compounder_engine.build_sections() checks this flag the
            # same way it already checks price_unit_suspect and returns
            # None (no Fair Value tab / Compounder View at all) when set,
            # since every monetary figure that page shows is built from
            # these now-unconverted (or inconvertible) statements.
            "fx_unavailable": fx_unavailable,
            "fx_unavailable_reason": fx_unavailable_reason,
            # TASK 97 (10 Dec 2026, Director-directed): the verify_
            # statement_currency() decision for this bundle, when the
            # check ran at all (fin_ccy != list_ccy) - None otherwise.
            # Purely additive/informational: _dcf_info_with_verified_
            # currency_override() reads the "currency_converted"/
            # "currency_skip_verified" flags above, not this dict;
            # this is for reporting/debugging only.
            "fx_check": fx_check_result,
        },
    }
    try:
        _log_eps_diag(ticker, bundle)
    except Exception:
        pass
    _write_cache(ticker, bundle)
    return bundle
