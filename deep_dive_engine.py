"""
deep_dive_engine  -  single-ticker analysis for the "Stock Deep Dive" tab.

Reuses the EXACT SAME resolver/scoring functions as the main scan
(resolver_engine, ranking_engine.calculate_long_score, indicators_engine,
trade_filter_engine) so a ticker analyzed here always agrees with what the
Stock Scanner / Stock Comparison tabs would compute for it - same DCF
model, same Long Score formula, same trade filter, nothing bespoke.

One deliberate difference from the main scan: this tab always shows a
single BASE-CASE DCF (fully auto - CAPM discount, analyst-consensus-or-
history growth, currency-based terminal growth) - no bear/bull scenarios
and no per-ticker override plumbing, since this tab is a fresh, always-live
look at one name rather than part of a saved scan.

The Trade Setup section uses trade_filter_engine.evaluate_trade() - the
SAME long-term entry/stop/target model the app's Trade Filter table uses
(entry near support/MA50, stop = Support20 x 0.97, targets = Resistance20/
60[/60x1.10]) - deliberately NOT the separate Swing-mode ATR setup, since
this tab is about the long-term investment picture. evaluate_trade() itself
only returns a verdict (BUY/WATCHLIST/AVOID) plus the gate booleans that
drove it, not a continuous score, so trade_setup_contributions below just
WEIGHTS those SAME already-computed gate booleans into a 0-100 chart - it
never re-derives or re-implements the gate logic itself (only the trend/
psychology/discount/MA50 gate checks are mirrored, straight from this
module's own docstring, since evaluate_trade() doesn't return each one
individually - only the combined `passes_gate`).

The Quality breakdown is the one true formula mirror: auto_quality_engine.
get_quality_score() doesn't expose its individual weighted terms, so
_quality_breakdown() below mirrors that formula for DISPLAY only (the
actual quality_score used everywhere, including this tab's own gauge,
still comes from resolve_quality_score()). If that formula ever changes,
this mirror needs updating too - see the comment on _quality_breakdown().
"""

import datetime

import pandas as pd

from resolver_engine import (
    resolve_quality_score, resolve_intrinsic_value, resolve_stock_type,
    dcf_looks_unreliable, dcf_starting_fcf_lines,
)
import ranking_engine
from ranking_engine import calculate_long_score, MOS_CLAMP, PSY_CLAMP, DISCOVERY_CAP
from trends_engine import get_trend_score
from news_engine import get_news_score, get_yahoo_news_score
import auto_quality_engine
import fcf_valuation_engine
import financials_classifier
import financials_income_store
import moat_engine
import quality_v2_engine
import social_engine
import indicators_engine
import trade_filter_engine
import fundamentals_data


def _quality_breakdown(info):
    """
    Mirrors auto_quality_engine.get_quality_score()'s formula (base 50 +
    weighted ROE/margin/growth terms +/- FCF +/- debt penalty) so the
    "what's driving Quality" chart can show the individual terms - that
    function itself only returns the final (score, defaulted) pair, not the
    breakdown. Deliberately NOT capped by the profitability gate here (the
    gate is a display-time note on the caller's side); this only recomputes
    the additive terms that sum to the PRE-gate score.
    """
    GROWTH_CLAMP = 0.50

    roe = info.get("returnOnEquity", 0) or 0
    profit_margin = info.get("profitMargins", 0) or 0
    revenue_growth = info.get("revenueGrowth", 0) or 0
    earnings_growth = info.get("earningsGrowth", 0) or 0
    debt_to_equity = info.get("debtToEquity", 0) or 0
    free_cash_flow = info.get("freeCashflow", 0) or 0

    revenue_growth = max(-GROWTH_CLAMP, min(revenue_growth, GROWTH_CLAMP))
    earnings_growth = max(-GROWTH_CLAMP, min(earnings_growth, GROWTH_CLAMP))

    # ROIC derived the same way auto_quality_engine does it: book equity =
    # marketCap / priceToBook, ROIC ~= net income / (equity + debt).
    net_income = info.get("netIncomeToCommon", 0) or 0
    market_cap = info.get("marketCap", 0) or 0
    price_to_book = info.get("priceToBook", 0) or 0
    total_debt = info.get("totalDebt", 0) or 0
    roic = 0.0
    if market_cap > 0 and price_to_book > 0:
        book_equity = market_cap / price_to_book
        invested_capital = book_equity + total_debt
        if invested_capital > 0:
            roic = max(-1.0, min(net_income / invested_capital, 1.0))

    return {
        "Base": 50.0,
        "ROIC": round(roic * 100 * 0.25, 2),
        "ROE": round(roe * 100 * 0.20, 2),
        "Profit Margin": round(profit_margin * 100 * 0.15, 2),
        "Revenue Growth": round(revenue_growth * 100 * 0.15, 2),
        "Earnings Growth": round(earnings_growth * 100 * 0.15, 2),
        "Free Cash Flow": 10.0 if free_cash_flow > 0 else (-5.0 if free_cash_flow < 0 else 0.0),
        "Debt Penalty": -round(min(debt_to_equity * 0.05, 15), 2),
    }


def analyze(ticker, get_price_history, get_ticker_info, get_cashflow_df,
            news_api_key=None, live_data=True, enable_social=True,
            discount_rate=None, perpetual_rate=None, growth_rate=None,
            manual_fcf=None, get_price_history_failure_kind=None,
            get_ticker_info_failure_kind=None):
    """
    Run a full single-ticker analysis and return a dict of everything the
    Deep Dive tab needs to render (metrics + chart data), or
    {"error": "..."} (with every other key None/0) if the ticker couldn't be
    analyzed at all (bad symbol, no price history).

    `get_price_history_failure_kind` (Commit 2, 27 Sep 2026, owner-
    reported): an optional callable, `app.get_price_history_failure_
    kind`, taking the same `ticker` - reports WHY get_price_history()
    came back empty, when it did: None means genuinely no data for this
    ticker (a bad symbol - the existing "check the ticker symbol"
    error), "rate_limited"/"network" means the live fetch itself failed
    (Yahoo throttled, or a network/timeout problem) - a completely
    different situation that must never be reported as "check the
    ticker symbol" with "Did you mean" chips, since the symbol was
    never actually the problem. Sets `error_kind` on the returned dict
    ("not_found" or "fetch_failed") so the render layer (app.py) can
    choose - and localize - the right message; `error` itself stays a
    plain-English fallback for any caller that doesn't branch on
    error_kind. Left None (the default) for a caller with no access to
    that side-channel - degrades to today's exact "not_found" behaviour,
    unchanged.

    `get_ticker_info_failure_kind` (incident fix, 10 Oct 2026 - Yahoo
    quoteSummary 401s 12:38-12:42 UTC, Andrew-reported): same contract
    and reasoning as `get_price_history_failure_kind` above, for
    get_ticker_info() instead. Before this, a provider failure that hit
    ONLY the quoteSummary (.info) endpoint while price HISTORY kept
    working (exactly this incident - price history is a different
    Yahoo endpoint) skipped the df.empty check above entirely and fell
    straight through to computing a headline from an empty `info` dict
    - no company name, every info-dependent figure (shares outstanding,
    financials) silently N/A, with no "temporarily unavailable" message
    at all. Now checked right after get_ticker_info() is called, same
    "fetch_failed" error_kind and message as the price-history case.
    Left None (the default) for a caller with no access to that side-
    channel - degrades to today's behaviour, unchanged.

    get_price_history / get_ticker_info / get_cashflow_df are passed in as
    callables (rather than imported directly) so this module reuses the
    SAME st.cache_data-wrapped fetchers app.py already defines - one fetch
    per ticker per session, not a second uncached copy of the same calls.

    discount_rate/perpetual_rate/growth_rate/manual_fcf: audit fix (5.1) -
    passed straight through to resolve_intrinsic_value(). Before this,
    this page's own headline Intrinsic Value/Margin of Safety gauges were
    hardcoded to fully-auto regardless of the viewer's Valuation & FCF
    Inputs settings, while the Compounder View "Rational Compounder
    Analysis (Auto)" section further down this SAME page for the SAME
    ticker already respected them (see app.py's _dcf_overrides_for()) -
    two different intrinsic values on one page with no explanation. Leave
    all four at None for the original fully-auto behaviour (used by the
    landing-page featured-card caller, which has no per-user settings to
    apply); a caller with access to the viewer's settings should pass
    _dcf_overrides_for(ticker)'s result through, the same pattern already
    used at the Compounder View/Scanner/Portfolio call sites.
    """
    ticker = (ticker or "").strip().upper()
    if not ticker:
        return {"error": "Enter a ticker symbol.", "error_kind": "not_found"}

    df = get_price_history(ticker)
    if df is None or df.empty:
        _failure_kind = get_price_history_failure_kind(ticker) if get_price_history_failure_kind else None
        if _failure_kind in ("rate_limited", "network"):
            return {
                "error": "Market data is temporarily unavailable - please try again shortly.",
                "error_kind": "fetch_failed",
            }
        return {
            "error": f"No price history found for '{ticker}' - check the ticker symbol "
                      f"(e.g. CSL.AX for the ASX, AAPL for the US).",
            "error_kind": "not_found",
        }

    info = get_ticker_info(ticker)
    if not info or len(info) < 5:
        # Incident fix (10 Oct 2026): the SAME "fetch_failed" treatment
        # as the price-history check above, for a provider failure that
        # hit only the quoteSummary (.info) endpoint - see this
        # function's own docstring at get_ticker_info_failure_kind.
        _info_failure_kind = get_ticker_info_failure_kind(ticker) if get_ticker_info_failure_kind else None
        if _info_failure_kind in ("rate_limited", "network"):
            return {
                "error": "Market data is temporarily unavailable - please try again shortly.",
                "error_kind": "fetch_failed",
            }
        # Genuinely no info for this ticker (not a fetch failure) -
        # fall through exactly as before this fix: every downstream
        # computation already treats a missing/sparse `info` dict as
        # "no positive EPS/FCF"/defaulted inputs, same as today.

    # Stage 1a-fix (3 Oct 2026, Director-directed, F1): get_ticker_info()/
    # get_price_history() are a raw, uncached-by-fundamentals_data
    # yfinance fetch (app.py's own @st.cache_data wrappers around
    # yf.Ticker(...).info/.history()) - a COMPLETELY SEPARATE path from
    # fundamentals_data.get_bundle()'s own bundle, which is the only
    # place Stage 1a's GBp->GBP pence fix actually landed. Confirmed
    # live on SHEL.L/TSCO.L: this headline kept showing a raw pence
    # price (e.g. 3,589.00) next to a genuinely-pounds Intrinsic Value
    # (75.97), because nothing on THIS path was ever normalised.
    # fundamentals_data.normalize_pence_quote() applies the SAME GBp->
    # GBP normalisation get_bundle() uses, in place, right here, before
    # current_price/fear/greed/MOS/reverse-DCF are computed from `info`/
    # `df` - see that function's own docstring. A complete no-op for any
    # non-GBp ticker (every existing USD/AUD Deep Dive view is
    # unaffected).
    info, df, _unused_dividends, price_unit_meta = fundamentals_data.normalize_pence_quote(
        ticker, info, history_df=df
    )

    # Fear/Greed/Activity/Volume Ratio/MA50 - same 3-month-window formulas
    # as the main scan (see app.py's per-ticker loop for the identical
    # logic). This same ma50 also feeds the Trade Filter below, exactly as
    # it does in the main scan.
    window_3mo = df.tail(63)
    _close_series = window_3mo["Close"].dropna()
    if _close_series.empty:
        return {"error": f"No usable price data for {ticker}.", "error_kind": "not_found"}
    current_price = float(_close_series.iloc[-1])
    high_price = float(_close_series.max())
    fear_score = ((high_price - current_price) / high_price) * 100 if high_price else 0

    # Rolling mean runs over _close_series (the de-NaN'd close history), NOT
    # the raw window_3mo["Close"] - confirmed via a live Railway diagnostic
    # (2026-08-29) that yfinance routinely returns the most recent trading
    # day's Close as NaN (that day's bar not yet finalized upstream when
    # the 30-min-cached history pull ran) on ordinary, highly liquid names
    # (reproduced live on CPRT, AAPL, and MSFT simultaneously - one NaN row
    # each, always the newest). rolling(50) requires 50 non-null values in
    # its window by default; with a raw trailing NaN, the last window is
    # one short (49 valid) and the whole calculation silently comes back
    # NaN, wrongly triggering the ma50_defaulted fallback below on totally
    # ordinary stocks with abundant real history. Using the same
    # already-cleaned _close_series that current_price/fear_score use
    # (same fix already applied for current_price after an earlier NaN-row
    # sighting on NYSE:NU - see app.py's matching comment) removes that
    # single bad row from the window instead of leaving a gap in it, so a
    # real 50-day average still comes back whenever 50 real closes exist.
    ma50_raw = _close_series.rolling(50).mean().iloc[-1]
    # Real gap this masked: when there isn't 50 valid trading days in the
    # window (sparse history, a long trading halt, a recent listing), the
    # rolling average comes back NaN and this silently falls back to
    # ma50 = current_price - which forces Greed to EXACTLY 0 (price can
    # never differ from itself) whether or not the stock's real price is
    # actually above its real 50-day average. That's indistinguishable in
    # the UI from a genuine "price is at/below its 50-day average" zero,
    # unless the caller is told which case happened - see ma50_defaulted
    # in the returned dict below.
    ma50_defaulted = bool(pd.isna(ma50_raw) or ma50_raw == 0)
    ma50 = current_price if ma50_defaulted else ma50_raw
    greed_score = max(((current_price - ma50) / ma50) * 100, 0)

    keyword = ticker.split(".")[0]
    if live_data:
        trend_score, trend_score_failed = get_trend_score(keyword, api_key=news_api_key or None)
        news_score = get_news_score(keyword, api_key=news_api_key or None) + get_yahoo_news_score(ticker)
    else:
        trend_score = 0
        news_score = 0
        trend_score_failed = False

    if enable_social:
        social_score, social_detail = social_engine.get_social_score(ticker)
    else:
        social_score, social_detail = 0, {"message_count": 0, "bullish": 0,
                                          "bearish": 0, "net_sentiment": 0,
                                          "provider": "off"}

    # --- Fundamentals / DCF (respects the viewer's own settings - see
    # discount_rate/perpetual_rate/growth_rate/manual_fcf in this
    # function's own docstring; all None = fully auto, unchanged from
    # before) --------------------
    quality_score, quality_src, quality_default = resolve_quality_score(ticker, info=info)

    cashflow_df = get_cashflow_df(ticker)
    # Step 4 (owner-directed, 30 Sep 2026, KO fix): opportunistically
    # supply an income statement for the distorted-year cross-check
    # (see fcf_valuation_engine.normalized_base_and_series()'s own
    # docstring) whenever this ticker's compounder-page fundamentals
    # bundle is ALREADY warm in the 24h cache - peek_cached_bundle()
    # is cache-only (never triggers a fetch), so this adds ZERO cost to
    # a Deep Dive view: a cold cache simply means income_df stays None
    # and the mechanism doesn't fire (identical to today's behaviour),
    # same fail-open philosophy as every other opportunistic-only data
    # source in this app.
    # Commit 4 of instruction_financials_income_store_and_top200_
    # guard.md (4 Oct 2026, Director-directed): with the switch ON, a
    # financials-mode ticker reads the SAME financials_income_store
    # the nightly scan fills, instead of this pre-existing cached-
    # bundle/one-off-check path below. No store entry at all -> may
    # fetch the income statement ONLY for this one ticker (one call,
    # at most once per 24h regardless of outcome - see financials_
    # income_store.fetch_for_deep_dive()'s own docstring for why: this
    # page and /api/v1/deep-dive/{ticker} are hit by crawlers). A
    # fetch failure falls through with income_df left None - resolve_
    # intrinsic_value()'s own existing OCF fallback (tagged
    # "ocf_fallback_financials") still produces a value; the caption
    # below is what tells the reader why. With the switch OFF, this
    # branch is never taken and every financials-mode ticker goes
    # through the exact same pre-existing path as before this
    # instruction.
    _financials_mode_live = (
        financials_classifier.is_financials_store_live()
        and financials_classifier.is_financials(info, ticker=ticker)
    )
    # Addendum 2 item 1 (5 Oct 2026, Director-directed): read per-entry,
    # same reasoning as nightly_scan.py's own _income_df_currency_
    # converted - a Way-3/Deep-Dive direct fetch with no cached bundle
    # to resolve currency from saves UNCONVERTED, so this is never
    # assumed True just because the table came from the store.
    _income_df_currency_converted = False
    # TASK 97c (12 Dec 2026, Director-directed, CSL.AX regression): the
    # ONE verify_statement_currency() decision already made, once, on
    # this ticker's RAW statements - reused here instead of letting
    # dcf_intrinsic_value() re-derive it from whichever income_df this
    # branch below happens to hand it (which may already be converted,
    # or partially converted, in ways _income_df_currency_converted's
    # own flag check above doesn't always catch - see that root cause
    # in fcf_valuation_engine.dcf_intrinsic_value()'s own fx_decision
    # docstring). None (unset) whenever no bundle/store entry with a
    # recorded decision is available on this path - dcf_intrinsic_
    # value() then falls back to its own pre-existing behaviour.
    _fx_decision = None
    # TASK 34 item 2 (5 Nov 2026, ELS.AX live case): best-effort cache-
    # age proxy for the [dcf_diag] log below - only set when a cached
    # fundamentals bundle happens to be read on this path anyway (the
    # peek_cached_bundle() branch below); None otherwise, since this
    # path's own info/df fetch (see this function's docstring on the
    # "COMPLETELY SEPARATE path") carries no fetched-at timestamp of
    # its own to read.
    _dcf_diag_cache_age = None
    if _financials_mode_live:
        _fin_entry = financials_income_store.get(ticker)
        if _fin_entry is not None:
            income_df = _fin_entry["income"]
            _income_df_currency_converted = bool(_fin_entry.get("currency_converted"))
            _fx_decision = _fin_entry.get("fx_decision")
        elif not financials_income_store.deep_dive_attempted_recently(ticker):
            income_df = financials_income_store.fetch_for_deep_dive(ticker)
            if income_df is not None:
                _fetched_entry = financials_income_store.get(ticker)
                _income_df_currency_converted = (
                    bool(_fetched_entry.get("currency_converted")) if _fetched_entry is not None else False
                )
                _fx_decision = _fetched_entry.get("fx_decision") if _fetched_entry is not None else None
        else:
            income_df = None
    else:
        _bundle = fundamentals_data.peek_cached_bundle(ticker)
        if _bundle:
            _dcf_diag_fetched_at = (_bundle.get("meta") or {}).get("fetched_at")
            if _dcf_diag_fetched_at:
                try:
                    _dcf_diag_cache_age = (
                        datetime.datetime.now(datetime.timezone.utc)
                        - datetime.datetime.fromisoformat(_dcf_diag_fetched_at)
                    ).total_seconds()
                except Exception:
                    _dcf_diag_cache_age = None
            # TASK 54 fix (Director-directed, 13 Nov 2026, NVO live case):
            # peek_cached_bundle() deliberately ignores the 24h TTL (see its
            # own docstring - built for an admin audit tool where staleness
            # doesn't matter). Feeding this path's own DCF inputs from an
            # arbitrarily old bundle is a different story: the live NVO
            # report showed this branch reading a 36h-old bundle while the
            # SAME ticker's Fair Value tab (auto_compounder_engine.py, via
            # fundamentals_data.get_bundle(), which DOES enforce the 24h
            # TTL) read a fresh one in the SAME page view - diverging
            # income_df (and, via normalized_base_and_series()'s own cross-
            # check, fcf_base/growth) between the two paths for no reason
            # other than which one happened to re-fetch first. Bound this
            # peek to the exact same staleness bar get_bundle() already
            # enforces everywhere else (reusing fundamentals_data's own TTL
            # constant, not inventing a second threshold) - past it, treat
            # as if nothing were cached at all: falls through to the
            # existing needs_oneoff_check()/None branches below, unchanged,
            # never a new network call of its own.
            if (
                _dcf_diag_cache_age is not None
                and _dcf_diag_cache_age > fundamentals_data._CACHE_TTL_SECONDS
            ):
                _bundle = None
        if _bundle:
            income_df = _bundle.get("income")
            # Audit fix C1 / Fable finding V2 (10 Oct 2026, instruction_
            # combined_10oct.md PART C): fundamentals_data.get_bundle()'s
            # own income table (peek_cached_bundle() is a cache-only read
            # of the SAME bundle) is already converted to listing
            # currency - same fact nightly_scan.py's own matching branch
            # relies on. Previously left this at its init default of
            # False, so dcf_intrinsic_value() converted it a SECOND time
            # for every Deep Dive view that happened to hit a warm
            # compounder-page cache.
            #
            # TASK 42 item 1 (Director-directed, 8 Nov 2026, "same honest-
            # flag pattern as TASK 40"): this used to set True
            # UNCONDITIONALLY whenever income_df was non-empty, never
            # actually checking whether get_bundle() itself confirmed the
            # conversion succeeded - the exact dishonesty TASK 40 fixed on
            # auto_compounder_engine._dcf_info_with_verified_currency_
            # override()'s own (fairvalue-path) side, left unfixed here.
            # It never bit live (ELS.AX/GQG.AX's own currency mismatches
            # happened to not go through this specific code path), but is
            # unverified and could silently double-convert (if the bundle
            # actually wasn't converted) or skip a needed conversion -
            # now reads the SAME "currency_converted" flag get_bundle()
            # itself sets, honestly, instead of assuming.
            if income_df is not None and not income_df.empty:
                _income_df_currency_converted = "currency_converted" in (
                    (_bundle.get("meta") or {}).get("flags") or []
                )
                # TASK 97c (12 Dec 2026, Director-directed, CSL.AX
                # regression): the bundle's own raw-statement decision,
                # reused directly rather than re-derived from this
                # (possibly already-converted) income_df - see this
                # function's own _fx_decision comment above.
                _fx_decision = ((_bundle.get("meta") or {}).get("fx_check") or {}).get("decision")
        elif fcf_valuation_engine.needs_oneoff_check(cashflow_df):
            # Step 4 one-off detection, Deep Dive path (Commit 2 of
            # instruction_dcf_unreliable_pool_step4_nightly.md, owner-
            # directed, 1 Oct 2026): a cold compounder-page cache used to
            # mean this mechanism never fired for a cold-cache Deep Dive
            # view at all. Deep Dive is one ticker, so paying for one real
            # fetch on the minority of tickers whose cash-flow-only pre-
            # check actually flags something is a cost of one extra call,
            # not a per-scan multiplier the way it would be in nightly_scan.
            # Any fetch failure -> income_df stays None, identical to today.
            _oneoff_bundle = fundamentals_data.get_bundle(ticker)
            income_df = _oneoff_bundle.get("income")
            # Audit fix C1 / Fable finding V2: same reasoning as the
            # peek_cached_bundle() branch just above - get_bundle()'s own
            # income table is already converted.
            #
            # TASK 42 item 1: same honest-flag fix as the branch above,
            # reading this freshly-fetched bundle's own flags instead of
            # assuming every non-empty income table was converted.
            if income_df is not None and not income_df.empty:
                _income_df_currency_converted = "currency_converted" in (
                    (_oneoff_bundle.get("meta") or {}).get("flags") or []
                )
                # TASK 97c (12 Dec 2026, Director-directed, CSL.AX
                # regression): same reused-decision fix as the
                # peek_cached_bundle() branch above.
                _fx_decision = ((_oneoff_bundle.get("meta") or {}).get("fx_check") or {}).get("decision")
        else:
            income_df = None
    # Stage 1a (3 Oct 2026, Director-directed): trading_currency_for()
    # adds the .L/.TO suffix fallback this bare info.get() never had -
    # a no-op whenever info["currency"] is populated. Computed once
    # (was inline below) so the [dcf_diag] log line below can log the
    # exact same listing currency the DCF call itself used.
    _dcf_diag_listing_ccy = fcf_valuation_engine.trading_currency_for(ticker, info)
    intrinsic_value, intrinsic_src, dcf_growth, iv_meta = resolve_intrinsic_value(
        ticker, quality_score, info=info, cashflow_df=cashflow_df,
        currency=_dcf_diag_listing_ccy,
        discount_rate=discount_rate, perpetual_rate=perpetual_rate,
        growth_rate=growth_rate, manual_fcf=manual_fcf,
        income_df=income_df,
        income_df_currency_converted=_income_df_currency_converted,
        fx_decision=_fx_decision,
    )

    # TASK 34 item 2 (5 Nov 2026, ELS.AX live case, Director-approved:
    # "diagnostic logging only, no behaviour change"): prints one line
    # per Deep Dive DCF computation so this path's inputs can be
    # compared against auto_compounder_engine.py's own [dcf_diag] line
    # for the same ticker - both are documented as calling the same
    # resolve_intrinsic_value(), but were seen to disagree live
    # (ELS.AX), and this is the evidence-gathering step before any fix.
    # Nothing below this is changed or removed by this log line.
    #
    # TASK 35 item B (6 Nov 2026, Director-directed follow-up): same
    # fix as auto_compounder_engine._run_canonical_dcf()'s own matching
    # [dcf_diag] line - iv_meta["fcf_used"] (always set once a DCF
    # value is produced) replaces fcf_base_used/fcf_base_raw (often
    # both None), and fin_ccy/listing_ccy/fx are now logged directly.
    print(
        f"[dcf_diag] {ticker} path=deepdive price={current_price} "
        f"iv={intrinsic_value} growth={dcf_growth} growth_source={iv_meta.get('growth_source')} "
        f"discount={iv_meta.get('discount_rate_used')} "
        f"fcf_base={iv_meta.get('fcf_used')} "
        # TASK 54 fix (13 Nov 2026): shares_used/share_source are the
        # figures dcf_intrinsic_value() actually resolved and used - info.
        # get('sharesOutstanding') (kept alongside, not replaced) is the
        # raw, un-dual-class-corrected field and was never what the DCF
        # math itself used, on this path or the Fair Value one.
        f"shares={info.get('sharesOutstanding')} shares_used={iv_meta.get('shares_used')} "
        f"share_source={iv_meta.get('share_count_source')} cache_age={_dcf_diag_cache_age} "
        f"fin_ccy={(info.get('financialCurrency') or _dcf_diag_listing_ccy or '').upper()} "
        f"listing_ccy={_dcf_diag_listing_ccy} fx={iv_meta.get('fx_rate_used')}"
    )

    # Stage 1b (3 Oct 2026, Director-directed, section 6 carry-over):
    # the price_unit_suspect guard already withholds IV/MOS on the Fair
    # Value tab (auto_compounder_engine.build_sections() returning None
    # - see that function's own comment) but NOT here, on the Deep Dive
    # headline, where price_unit_meta was only ever surfaced as a
    # diagnostic passthrough (see "price_unit_suspect"/"price_unit_
    # suspect_reason" in this function's own return dict below). Forcing
    # intrinsic_value to 0 here reuses the SAME "no usable IV" contract
    # every other zero-FCF/no-data case on this page already has -
    # "intrinsic_value"/"mos" below both already read `if intrinsic_
    # value > 0 else None`, and `valuation` already reads "N/A" for
    # intrinsic_value <= 0 - no new branch needed, no new return shape.
    if price_unit_meta.get("price_unit_suspect"):
        intrinsic_value = 0

    stock_type, stock_type_src, type_default = resolve_stock_type(ticker, info=info)

    if intrinsic_value > 0:
        margin_of_safety = ((intrinsic_value - current_price) / intrinsic_value) * 100
    else:
        margin_of_safety = 0

    if len(_close_series) >= 6 and _close_series.iloc[-6] != 0:
        weekly_change = ((current_price - _close_series.iloc[-6]) / _close_series.iloc[-6]) * 100
    else:
        weekly_change = 0

    fomo_score = max(greed_score + max(weekly_change, 0), 0)
    psychology_score = fear_score - greed_score - fomo_score
    activity_score = abs(weekly_change)

    # TASK 34 item 1 (5 Nov 2026, BKNG live case, Director-approved:
    # "diagnostic logging only, no behaviour change"): the Director
    # verified BKNG's stored S&P 500/Nasdaq 100 scan rows both used
    # Quality 65-66.5, below the Top 200 cut-off - correct selection -
    # while this Deep Dive view's own live "Scanner & Top 200 score"
    # implies Quality ~85, via the SAME resolve_quality_score() call.
    # This line lets the live Quality/psychology inputs here be
    # compared directly against the nightly scan path's own matching
    # line (nightly_scan.py's analyze_ticker_lite()) for the same
    # ticker - no label or value change.
    _quality_diag_inputs = auto_quality_engine.quality_score_inputs(info)
    print(
        f"[quality_diag] {ticker} path=deepdive quality={quality_score} "
        f"defaulted={quality_default} inputs={_quality_diag_inputs} "
        f"psychology={psychology_score} fear={fear_score} greed={greed_score} "
        f"fomo={fomo_score}"
    )

    avg_volume = window_3mo["Volume"].mean()
    _vol_series = window_3mo["Volume"].dropna()
    latest_volume = float(_vol_series.iloc[-1]) if len(_vol_series) else 0.0
    volume_ratio = (latest_volume / avg_volume) if avg_volume > 0 else 0

    discovery_score = (
        activity_score
        + (volume_ratio * 10)
        + trend_score
        + news_score
        + social_score
    )

    # --- Moat Score (Phase 1 - display only, NOT part of Value Score/
    # Long Score by default - see moat_engine.py's own module docstring
    # for the full pillar breakdown and MOAT_IN_VALUE_SCORE, the Phase-2
    # switch that's built but left off). Own 24h cache keyed off the
    # ticker's fundamentals bundle, so a repeat Deep Dive view within a
    # day doesn't recompute it. Computed here (before long_score) so
    # Phase 2, when enabled, can fold its score straight into the blend
    # below - moved up from its previous spot further down this
    # function. -------------------------------------
    _moat = moat_engine.compute_moat(ticker)
    moat_band = moat_engine.moat_band(_moat["score"])

    # Deep Dive/Scanner Value Score line (1 Oct 2026, owner-directed:
    # "Deep Dive keeps its own live score as the headline; the Scanner/
    # Top 100 number is shown directly beneath it"). `long_score`
    # (measured, live attention) is completely UNCHANGED - still the
    # headline `dd["long_score"]`, still what feeds Trade Setup's gate
    # evaluation below, still its own direct calculate_long_score() call
    # (discovery_measured=True, moat-blended whenever MOAT_IN_VALUE_SCORE
    # is on) - A2 below only touches the SUBLINE, never the headline.
    if moat_engine.MOAT_IN_VALUE_SCORE:
        long_score = calculate_long_score(
            quality_score, margin_of_safety, psychology_score, discovery_score,
            mode="moat_blend", moat_score=_moat["score"],
        )
    else:
        long_score = calculate_long_score(
            quality_score, margin_of_safety, psychology_score, discovery_score
        )

    # TASK 35 item A2 (6 Nov 2026, Director-directed, BKNG live case):
    # `long_score_lite` ("Scanner & Top 200 score", the subline) used
    # to recompute calculate_long_score() a SECOND time here, with its
    # own independent moat_blend branch gated only on MOAT_IN_VALUE_
    # SCORE - the exact mechanism behind the live BKNG mismatch TASK 34
    # found (this subline showed a moat-blended figure the Top 200's
    # own selection, which never applied moat_blend at all, didn't
    # actually rank on). Now calls ranking_engine.recompute_value_
    # score() - the SAME shared function top100_engine._recompute_
    # value_score() calls - on a row shaped from this view's own live
    # Quality/MOS/Psychology/Moat, so this line always shows EXACTLY
    # what the Top 200 ranks on, never a parallel formula.
    # TASK 43 (11 Nov 2026, Director-directed): swap the Quality INPUT
    # to Quality V2 - falling back to the live Quality (v1) when this
    # ticker has no stored Quality V2 at all - whenever ranking_engine.
    # top200_quality_v2_live() is on, so this line ALWAYS shows exactly
    # what the Top 200 selection itself ranks on (top100_engine._
    # recompute_value_score() makes the SAME swap - see that
    # function's own TASK 43 comment; never a second, diverging
    # formula). A dedicated fundamentals_data.get_bundle(ticker) call
    # here (not the _bundle/_oneoff_bundle variables above, which only
    # exist on the non-financials-store-live branch) - that function's
    # own 24h cache makes this a cache HIT in the overwhelming majority
    # of views (this ticker's bundle was almost always already fetched
    # moments earlier in this same function), and it only runs at all
    # once the Director flips the switch on - zero cost today. Fails
    # open to the live Quality on any lookup error, same philosophy as
    # every other opportunistic-only data source on this page.
    _quality_for_dd_line = quality_score
    if ranking_engine.top200_quality_v2_live():
        try:
            _dd_v2_bundle = fundamentals_data.get_bundle(ticker)
            _quality_v2_for_dd, _ = quality_v2_engine.get_quality_score_v2(ticker, _dd_v2_bundle, info=info)
            if _quality_v2_for_dd is not None:
                _quality_for_dd_line = _quality_v2_for_dd
        except Exception as e:
            print(f"[quality_v2_diag] {ticker}: Deep Dive Quality V2 lookup for the "
                  f"Scanner & Top 200 score line failed, falling back to live Quality: {e}")

    _dd_value_score_row = {
        "Quality": _quality_for_dd_line, "MOS %": margin_of_safety,
        "Psychology": psychology_score, "Discovery (lite)": 0,
        "Moat": _moat["score"],
    }
    _dd_moat_blend_live = ranking_engine.top200_moat_blend_live() and moat_engine.MOAT_IN_VALUE_SCORE
    long_score_lite = ranking_engine.recompute_value_score(_dd_value_score_row, moat_blend=_dd_moat_blend_live)
    # Director's own explicit A2 instruction: while TOP200_MOAT_BLEND_
    # LIVE is OFF (the Top 200 isn't ranking on the moat yet), ALSO
    # show what this same row's score WOULD be once the switch flips -
    # labelled distinctly ("with moat (pending Top 200 switch)") by
    # app.py's own render, never conflated with the line above. None
    # while the switch is already on (long_score_lite above already IS
    # that figure - nothing extra to show).
    long_score_lite_moat_pending = (
        None if _dd_moat_blend_live
        else ranking_engine.recompute_value_score(_dd_value_score_row, moat_blend=True)
    )

    if intrinsic_value <= 0:
        valuation = "N/A"
    elif margin_of_safety >= 25:
        valuation = "UNDERVALUED"
    elif margin_of_safety < 0:
        valuation = "EXPENSIVE"
    else:
        valuation = "FAIR"

    # Same clamps ranking_engine applies internally, surfaced here so the
    # chart can show exactly what each factor CONTRIBUTED (in points) to the
    # final Long Score - not just its raw, differently-scaled value.
    mos_c = max(-MOS_CLAMP, min(margin_of_safety, MOS_CLAMP))
    psy_c = max(-PSY_CLAMP, min(psychology_score, PSY_CLAMP))
    disc_c = max(0.0, min(discovery_score, DISCOVERY_CAP))

    # --- Quality breakdown (display-only mirror - see module docstring) -----
    if quality_src == "manual":
        quality_components = None
    else:
        quality_components = _quality_breakdown(info)

    if quality_score >= 80:
        quality_label = "EXCELLENT"
    elif quality_score >= 60:
        quality_label = "GOOD"
    elif quality_score >= 40:
        quality_label = "FAIR"
    else:
        quality_label = "WEAK"

    # --- Psychology: same sentiment bands app.py's main scan uses -----------
    if psychology_score > 20:
        psychology_sentiment = "FEARFUL"
    elif psychology_score > 5:
        psychology_sentiment = "CALM"
    elif psychology_score < -20:
        psychology_sentiment = "OVERHEATED"
    elif psychology_score < -5:
        psychology_sentiment = "GREEDY"
    else:
        psychology_sentiment = "NEUTRAL"

    # 0-100 gauge value (50 + clamped score).
    psychology_gauge = round(50 + psy_c, 2)
    # Signed so the chart shows how each term actually combines
    # (fear - greed - fomo = psychology_score, exactly).
    psychology_contributions = {
        "Fear": round(fear_score, 2),
        "Greed": round(-greed_score, 2),
        "FOMO": round(-fomo_score, 2),
    }

    # --- Discovery: 0-100 gauge (clamped) + labelled band --------------------
    if disc_c >= 75:
        discovery_label = "HOT"
    elif disc_c >= 50:
        discovery_label = "ACTIVE"
    elif disc_c >= 25:
        discovery_label = "BUILDING"
    else:
        discovery_label = "QUIET"

    discovery_contributions = {
        "Activity": round(activity_score, 2),
        "Volume Ratio x10": round(volume_ratio * 10, 2),
        "Trend": round(trend_score, 2),
        "News": round(news_score, 2),
        "Social": round(social_score, 2),
    }

    # --- Trade Setup (Trade Filter Engine - entry / stop / targets) ---------
    sr = trade_filter_engine.calc_support_resistance(df["Close"])
    ind = indicators_engine.compute_indicators(df)

    trade_result = trade_filter_engine.evaluate_trade(
        current_price=current_price,
        ma50=ma50,
        support20=sr["support20"],
        resistance20=sr["resistance20"],
        support60=sr["support60"],
        resistance60=sr["resistance60"],
        long_score=long_score,
        psychology_score=psychology_score,
        discovery_score=discovery_score,
        fomo_score=fomo_score,
        greed_score=greed_score,
        trend=ind["trend"],
    )

    # Trade Setup Score (0-100) - shared with the main scan's "Trade Setup"
    # table (app.py) via trade_filter_engine.score_trade_setup(), so both
    # places compute this identically instead of maintaining two copies of
    # the same weighting.
    trade_setup_score, trade_setup_contributions = trade_filter_engine.score_trade_setup(
        trade_result, psychology_score, discovery_score, ma50, current_price,
    )

    # TASK 70 (Director-directed, owner-approved, 20 Nov 2026) - see this
    # function's own "dcf_starting_fcf"/"dcf_starting_fcf_breakdown"
    # comment below for why this calls the same shared helper the Fair
    # Value tab does.
    _dcf_starting_fcf, _dcf_starting_fcf_breakdown = dcf_starting_fcf_lines(iv_meta, ticker=ticker)

    return {
        "error": None,
        "ticker": ticker,
        "name": info.get("longName") or info.get("shortName") or ticker,
        "currency": info.get("currency") or "-",
        "price": round(current_price, 2),
        # Stage 1a-fix (3 Oct 2026, Director-directed, F1): pure
        # passthrough of fundamentals_data.normalize_pence_quote()'s own
        # meta - diagnostic only, same "list it, don't gate on it"
        # treatment this fix gives Deep Dive/nightly_scan (unlike the
        # Compounder View's build_sections(), which already withholds
        # IV/MOS on this flag - see auto_compounder_engine.py).
        "price_unit_suspect": bool(price_unit_meta.get("price_unit_suspect")),
        "price_unit_suspect_reason": price_unit_meta.get("price_unit_suspect_reason"),

        "intrinsic_value": round(intrinsic_value, 2) if intrinsic_value > 0 else None,
        "intrinsic_source": intrinsic_src,
        "mos": round(margin_of_safety, 2) if intrinsic_value > 0 else None,
        "valuation": valuation,
        "dcf_growth": round(dcf_growth * 100, 1) if dcf_growth is not None else None,
        "dcf_discount": (
            round(iv_meta.get("discount_rate_used") * 100, 1)
            if iv_meta.get("discount_rate_used") is not None else None
        ),
        "dcf_perpetual": (
            round(iv_meta.get("perpetual_rate_used") * 100, 1)
            if iv_meta.get("perpetual_rate_used") is not None else None
        ),
        "growth_governor": iv_meta.get("growth_governor") or "-",
        "value_default": bool(iv_meta.get("value_default")),
        # Task 10: pure passthrough of resolver_engine's own provenance
        # flag (itself a passthrough of fcf_valuation_engine's) - no scoring
        # logic added or changed here, purely so the Deep Dive page can flag
        # it on screen next to Intrinsic Value.
        "dcf_base_normalized": bool(iv_meta.get("fcf_base_normalized")),
        "dcf_base_raw": iv_meta.get("fcf_base_raw"),
        "dcf_base_used": iv_meta.get("fcf_base_used"),
        # Step 4 (30 Sep 2026, KO fix): same pure passthrough pattern as
        # the Task-10 fields just above - see fcf_valuation_engine.
        # normalized_base_and_series()'s own docstring for what these
        # mean. dcf_fcf_distorted_years is only ever non-empty when
        # dcf_fcf_base_source is "median5_clean"/"ebitda_bridge".
        "dcf_fcf_base_source": iv_meta.get("fcf_base_source"),
        "dcf_fcf_distorted_years": iv_meta.get("fcf_distorted_years") or [],
        "dcf_fcf_base_raw_per_share": iv_meta.get("fcf_base_raw_per_share"),
        "dcf_fcf_per_share_used": iv_meta.get("fcf_per_share_used"),
        # TASK 70 (Director-directed, owner-approved, 20 Nov 2026): the
        # DCF's own starting FCF ("$X.XXM") plus a one-line method
        # breakdown - resolver_engine.dcf_starting_fcf_lines() is the
        # SAME function auto_compounder_engine._dcf_valuation_and_
        # inputs() calls for the Fair Value tab's matching row, so this
        # page and that one always show the same figure/wording for a
        # given ticker. Both None when no DCF ever produced a base FCF.
        "dcf_starting_fcf": _dcf_starting_fcf,
        "dcf_starting_fcf_breakdown": _dcf_starting_fcf_breakdown,
        # Step 4 uplift safety valve (2 Oct 2026, owner decision) - same
        # pure passthrough pattern as the four fields just above.
        "dcf_fcf_base_capped_by_uplift": bool(iv_meta.get("fcf_base_capped_by_uplift")),
        # DCF fixes: same pure passthrough, no scoring logic touched - see
        # resolver_engine.py's identical comment on these same keys.
        "dcf_discount_floored": bool(iv_meta.get("discount_floored")),
        # Data-correctness audit A1 (27 Sep 2026): capm_engine.resolve_
        # discount_rate() already records "tiered-default" on resolver_
        # engine's discount_source whenever the market-cap tier's risk-free
        # rate had to fall back to a default - nothing downstream ever read
        # it before this, so it never reached the screen. Same pure-
        # passthrough pattern as every other flag on this page.
        "dcf_discount_defaulted": iv_meta.get("discount_source") == "tiered-default",
        "dcf_discount_manual_clamped": bool(iv_meta.get("discount_manual_clamped")),
        "dcf_perpetual_manual_clamped": bool(iv_meta.get("perpetual_manual_clamped")),
        "dcf_fx_converted": iv_meta.get("fx_converted"),
        "dcf_fx_rate_used": iv_meta.get("fx_rate_used"),
        "dcf_fx_fallback": bool(iv_meta.get("fx_fallback")),
        # Growth-rewrite / A6 (28 Sep 2026, owner-directed): "one value
        # everywhere" needs the SOURCE of each auto-resolved input on
        # screen too, not just the number - see app.py's Deep Dive
        # rendering for where these two land.
        "dcf_discount_tier": iv_meta.get("discount_tier_label"),
        # Push 2 (30 Sep 2026, owner-directed): the size-premium
        # breakdown behind dcf_discount_rate - app.py's Deep Dive
        # caption uses these to render "Discount X% = Y% risk-free +
        # Z% size premium (band, US$capB)" instead of just the tier
        # label and the combined rate.
        "dcf_risk_free_used": iv_meta.get("risk_free_used"),
        "dcf_risk_free_source": iv_meta.get("risk_free_source"),
        "dcf_market_cap_usd": iv_meta.get("market_cap_usd"),
        "dcf_premium_used": iv_meta.get("premium_used"),
        "dcf_growth_source": iv_meta.get("growth_source"),
        # Growth 1y-blend fix (1 Oct 2026, owner-directed, KNSL live
        # case): the two raw inputs behind "analyst_1y"/"analyst_1y_
        # blend" - see fcf_valuation_engine.estimate_growth()'s own
        # docstring - for app.py's Deep Dive tooltip. Percent-scaled
        # the same way dcf_growth_raw just below is; None/None for
        # every other growth_source.
        "dcf_growth_1y_consensus": (
            round(iv_meta.get("growth_1y_consensus") * 100, 1)
            if iv_meta.get("growth_1y_consensus") is not None else None
        ),
        "dcf_growth_history_capped": (
            round(iv_meta.get("growth_history_capped") * 100, 1)
            if iv_meta.get("growth_history_capped") is not None else None
        ),
        # Growth-path option E (28 Sep 2026, owner-directed follow-up to
        # 0d7ee0b): the fade's own end rate (tiered, floored at the
        # currency perpetual rate) - app.py's caption needs this instead
        # of dcf_perpetual now that the fade target is no longer the
        # terminal growth rate.
        "dcf_growth_end_rate": (
            round(iv_meta.get("growth_end_rate_used") * 100, 1)
            if iv_meta.get("growth_end_rate_used") is not None else None
        ),
        # Growth-estimate-fetch resilience fix (28 Sep 2026, owner-
        # directed): "ok"/"no_coverage"/"fetch_failed"/None - lets app.py
        # distinguish "Yahoo genuinely has no 5y estimate for this stock"
        # from "we couldn't reach Yahoo" when growth_source ends up
        # "history", instead of always implying the former - see capm_
        # engine.get_growth_estimates_5y()'s own docstring.
        "dcf_yahoo_estimate_status": iv_meta.get("yahoo_estimate_status"),
        # Outlier-guard fix (28 Sep 2026, owner-directed, TOYO false
        # positive): "average"|"midpoint (capex rising)"|None - pure
        # passthrough, see fcf_valuation_engine.normalized_base_and_series()
        # and resolver_engine.py's identical comment on this same key.
        "dcf_capex_basis": iv_meta.get("capex_basis"),
        # Same fix: DISPLAY-ONLY sanity flag - never feeds quality/scoring,
        # only tells the page to show "Model unreliable - check manually"
        # next to the Intrinsic Value figure. See resolver_engine.
        # dcf_looks_unreliable()'s own comment for why 3x is the bar.
        "dcf_unreliable": dcf_looks_unreliable(intrinsic_value, current_price),
        # Symmetric variant (TASK B, MOS% display rule) of the same
        # flag above - also catches the low-side artifact case, same
        # as nightly_scan.py's "DCF Unreliable (Symmetric)" and
        # snapshot_store.py's public "dcf_unreliable_symmetric" field.
        # Display-only, like the flag above: never feeds quality/
        # scoring, only tells display_mos_pct() to show "Model
        # unreliable" instead of a margin-of-safety percentage.
        "dcf_unreliable_symmetric": dcf_looks_unreliable(
            intrinsic_value, current_price, symmetric=True
        ),
        # Commit 4 of instruction_financials_income_store_and_top200_
        # guard.md (4 Oct 2026, Director-directed): DISPLAY-ONLY, never
        # feeds quality/scoring - tells the page to show "fallback:
        # cash-flow basis - float not removed" next to the Intrinsic
        # Value figure. True only when this ticker is financials-mode
        # with the switch ON AND the DCF still ended up on the OCF
        # path (no store entry/fetch, or fewer than two positive net-
        # income years) - never true with the switch off.
        #
        # B1 (5 Oct 2026, Director-directed, instruction_top200_blank_
        # replies_and_financials_gap.md): extended to the info["free
        # Cashflow"] fallback too (fcf_source "info" - IVZ's own live
        # example, shadow value 75.74 at price 30.66) - that fallback
        # is the SAME cash-flow basis the OCF path already discloses
        # here, just reached via a different branch of dcf_intrinsic_
        # value() (see that function's own fcf_source assignment). The
        # caption's own wording ("cash-flow basis - float not removed")
        # already covers this case correctly without any change.
        "fallback_financials_caption": bool(
            _financials_mode_live
            and iv_meta.get("fcf_source") in ("ocf_fallback_financials", "info")
        ),
        # Growth-never-zero rewrite (30 Sep 2026, owner-directed): the
        # PRE-CAP growth figure, alongside dcf_growth (the number the
        # model actually compounds from) - see fcf_valuation_engine.
        # estimate_growth()'s own "raw_rate" return value and app.py's
        # Deep Dive caption for where this is shown ("reported 40% YoY
        # - model uses 10%"-style wording).
        "dcf_growth_raw": (
            round(iv_meta.get("growth_raw") * 100, 1)
            if iv_meta.get("growth_raw") is not None else None
        ),
        # Same rewrite: why the DCF itself was abandoned (only ever set
        # when intrinsic_value has no usable DCF-based figure at all -
        # see resolver_engine.resolve_intrinsic_value()'s pe-blend
        # branch) - "negative_normalised_fcf"|"negative_fcf"|None.
        "dcf_fcf_reason": iv_meta.get("fcf_reason"),
        # Audit fixes Commit 4 (30 Sep 2026, owner-directed): pure
        # passthrough of share_class_engine.whole_company_shares()'s own
        # (flagged, source, note) via fcf_valuation_engine.dcf_intrinsic_
        # value()'s meta - see that function's own docstring. flagged=True
        # means the DCF's per-share figures used a whole-company share
        # count above plain sharesOutstanding (a dual-class override was
        # applied); a set note means a candidate was found but REJECTED
        # (ratio above the sanity ceiling, or uncorroborated) - app.py's
        # Deep Dive rendering shows a small caption in either case, next
        # to Intrinsic Value and the Fair Value panel's own Shares row.
        "dcf_share_count_flagged": bool(iv_meta.get("share_count_flagged")),
        "dcf_share_count_source": iv_meta.get("share_count_source"),
        "dcf_share_count_note": iv_meta.get("share_count_note"),
        # Audit fixes Commit 4 (30 Sep 2026, owner-directed): pure
        # passthrough of capm_engine's own market_cap_missing flag (via
        # fcf_valuation_engine/resolver_engine) - app.py shows a caption
        # when set, same pattern as every other flag above.
        "dcf_market_cap_missing": bool(iv_meta.get("market_cap_missing")),
        # Financials mode (2 Oct 2026, owner-directed, VERSION A): pure
        # passthrough of financials_classifier.is_financials() via
        # fcf_valuation_engine/resolver_engine - app.py's Deep Dive
        # intrinsic-value caption shows the financials-mode line and
        # retention/ROE line when set. dcf_roe is read directly from
        # Yahoo's own info["returnOnEquity"] for app.py's retention-line
        # display only - it is NOT used anywhere in the DCF's own math.
        "dcf_is_financials_mode": bool(iv_meta.get("is_financials_mode")),
        "dcf_roe": info.get("returnOnEquity"),

        "quality_score": quality_score,
        "quality_default": bool(quality_default),
        "quality_label": quality_label,
        "quality_components": quality_components,
        "stock_type": stock_type,

        "fear": round(fear_score, 2),
        "greed": round(greed_score, 2),
        "ma50": round(ma50, 2),
        "ma50_defaulted": ma50_defaulted,
        "fomo": round(fomo_score, 2),
        "psychology": round(psychology_score, 2),
        "psychology_sentiment": psychology_sentiment,
        "psychology_gauge": psychology_gauge,
        "psychology_contributions": psychology_contributions,

        "activity": round(activity_score, 2),
        "volume_ratio": round(volume_ratio, 2),
        "trend_score": round(trend_score, 2),
        # True only when Trend Score's own fetch actually raised (Google
        # Trends and/or NewsAPI) and silently fell back to 0 - see
        # trends_engine.get_trend_score's docstring for the CPRT
        # root-cause writeup. Lets the page disclose "this may be
        # understated" instead of presenting a fetch failure as a
        # confirmed zero-attention reading.
        "trend_score_failed": trend_score_failed,
        "news_score": round(news_score, 2),
        "social_score": round(social_score, 2),
        "discovery": round(discovery_score, 2),
        "discovery_gauge": round(disc_c, 2),
        "discovery_label": discovery_label,
        "discovery_contributions": discovery_contributions,

        # Moat Score (Phase 1, display-only - see moat_engine.py). "moat"
        # is None for a fund/ETF or under-2-year ticker (rendered
        # "N/A"); "moat_gauge" is always a plotted number (0 when None,
        # same convention the gauge helper expects) so the chart never
        # errors on a missing score.
        "moat": _moat["score"],
        "moat_gauge": _moat["score"] if _moat["score"] is not None else 0,
        "moat_mode": _moat["mode"],
        "moat_erosion": _moat["erosion"],
        "moat_flags": _moat["flags"],
        "moat_years": _moat["years"],
        "moat_contributions": moat_engine.moat_contributions(_moat["components"]),
        # Commit 3 (2 Oct 2026, owner-directed): how many of the 4
        # possible pillars actually got computed for this ticker (a
        # dropped pillar is simply absent from _moat["components"] -
        # see moat_engine._compute_moat_from_bundle()'s own comment) -
        # pure passthrough, no new computation, for app.py's "{measured}
        # of 4 pillars measured" caption next to the Moat gauge.
        "moat_pillars_measured": len(_moat["components"]),
        "moat_band_color": moat_band[0] if moat_band else None,
        "moat_band_label": moat_band[1] if moat_band else ("N/A (fund)" if _moat["mode"] == "na" else "N/A"),

        "long_score": round(long_score, 2),

        # Deep Dive/Scanner Value Score line (1 Oct 2026, owner-directed):
        # the identical discovery_measured=False figure top100_engine.
        # _recompute_value_score() and nightly_scan.py's attention_lite
        # path compute for this same company - a new, purely additional
        # field. "long_score" above (the headline, Trade Setup's own
        # input) is completely unchanged; nothing reads "long_score_lite"
        # except app.py's new blue sub-line beneath the Value Score tile.
        "long_score_lite": round(long_score_lite, 2),
        # TASK 35 item A2 (6 Nov 2026, Director-directed): the
        # hypothetical moat-blended figure for this SAME row, shown
        # alongside "long_score_lite" labelled "with moat (pending Top
        # 200 switch)" ONLY while TOP200_MOAT_BLEND_LIVE is off (None
        # here otherwise - "long_score_lite" above already IS that
        # figure once the switch is on, nothing extra to show).
        "long_score_lite_moat_pending": (
            round(long_score_lite_moat_pending, 2) if long_score_lite_moat_pending is not None else None
        ),

        # Points each factor actually contributed to the final Long Score
        # (clamped value x its weight) - the bars sum to long_score.
        # Phase 2 (MOAT_IN_VALUE_SCORE): gains a Moat bar and re-weights
        # the other four to ranking_engine's own MOAT_BLEND_WEIGHTS -
        # see calculate_long_score's "moat_blend" mode for the exact
        # weights (including the reweight-when-None case, mirrored here
        # so the chart always sums to long_score).
        "contributions": (
            {
                "Quality": round(quality_score * 0.35, 2),
                "Valuation (MOS)": round(mos_c * 0.25, 2),
                "Psychology": round(psy_c * 0.20, 2),
                "Discovery": round(disc_c * 0.20, 2),
            }
            if not moat_engine.MOAT_IN_VALUE_SCORE
            else (
                {
                    "Quality": round(quality_score * 0.25, 2),
                    "Moat": round(_moat["score"] * 0.15, 2),
                    "Valuation (MOS)": round(mos_c * 0.30, 2),
                    "Psychology": round(psy_c * 0.15, 2),
                    "Discovery": round(disc_c * 0.15, 2),
                }
                if _moat["score"] is not None
                else {
                    "Quality": round(quality_score * (0.25 + 0.25 * (0.15 / 0.85)), 2),
                    "Valuation (MOS)": round(mos_c * (0.30 + 0.30 * (0.15 / 0.85)), 2),
                    "Psychology": round(psy_c * (0.15 + 0.15 * (0.15 / 0.85)), 2),
                    "Discovery": round(disc_c * (0.15 + 0.15 * (0.15 / 0.85)), 2),
                }
            )
        ),

        "trade_setup_signal": trade_result["signal"],
        "trade_setup_score": trade_setup_score,
        "trade_setup_contributions": trade_setup_contributions,
        # "entry_zone" = max(Support20, MA50) - the discounted buy-zone price
        # the Trade Filter engine's own gate ("near_entry_zone") checks price
        # against, and the same field the main scan's "Trade Setup (Top 10)"
        # table's "Entry Zone" column uses. Deliberately NOT entry_result's
        # "entry_price", which trade_filter_engine.py sets to today's current
        # price (used only internally for the Risk/RR math) - showing that
        # here under an "Entry" label was misleading, since it made the bar
        # chart look like it always sat right on today's price even when
        # "Near Entry Zone" was failing.
        "trade_setup_entry": trade_result["entry_zone"],
        "trade_setup_current_price": trade_result["entry_price"],
        "trade_setup_stop": trade_result["stop_loss"],
        "trade_setup_target1": trade_result["target1"],
        "trade_setup_target2": trade_result["target2"],
        "trade_setup_target3": trade_result["target3"],
        "trade_setup_rr1": trade_result["rr1"],
        "trade_setup_rr2": trade_result["rr2"],
        "trade_setup_rr3": trade_result["rr3"],
        "trade_setup_risk": trade_result["risk"],
        "trade_setup_near_entry": trade_result["near_entry_zone"],
        "trade_setup_passes_gate": trade_result["passes_gate"],
    }
