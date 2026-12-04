"""
capm_engine  -  market-cap-tiered cost of equity (discount rate) and a
currency-based terminal growth rate.

Discount rate (cost of equity), A6 design (owner-approved LIVE, 28 Sep
2026), replacing beta-based CAPM entirely:
    discount_rate = risk_free_rate + market_cap_tier_premium

    risk_free_rate       - the 10-year government bond yield for the
        STOCK'S OWN currency (USD -> US 10Y via yfinance "^TNX", AUD -> the
        RBA's own published 10-year series), fetched live. Falls back to a
        fixed, occasionally-updated constant per currency if the live fetch
        fails - flagged as a default.
    market_cap_tier_premium - a premium over the risk-free rate set by
        which market-cap tier the stock's own market cap falls into (mega/
        large/mid/small/micro) - see MARKET_CAP_DISCOUNT_TIERS below for
        the exact table. Floored at MIN_DISCOUNT_RATE (7.5%); no ceiling -
        see MARKET_CAP_DISCOUNT_TIERS' own comment for why.

    Beta is not read anywhere in this formula. Pre-A6 history: this used to
    be rf + beta * EQUITY_RISK_PREMIUM (a single global 5% ERP constant), a
    formula this module still fetches the same risk-free rate for - only
    the RISK premium changed, from a noisy, easily-gamed per-stock
    statistic (a measured beta over a short or unusually defensive lookback
    window - see MARKET_CAP_DISCOUNT_TIERS' own comment for a worked
    example of exactly that failure mode) to a plain, auditable fact
    (market cap) that already tracks the same "how risky is this business"
    judgment beta was a noisy proxy for. See git history (pre-28-Sep-2026)
    for the retired beta formula, and resolve_discount_rate()'s own
    docstring for how this swap was made.

Terminal / perpetual growth rate: tied to the stock's OWN CURRENCY (roughly
that economy's long-run inflation target) rather than calculated per-stock -
no company can out-grow its own economy forever in a Gordon-growth model.
See PERPETUAL_GROWTH_BY_CCY.

This app has no shared "data_engine" module (each engine calls yfinance
directly), so the risk-free-rate fetch lives here rather than in a separate
data layer - kept consistent with fcf_valuation_engine.py's own style.

Both outputs are clamped to a defensible band so a missing market cap or a
bond-yield fetch glitch can't produce a nonsense valuation.
"""

import csv
import logging
import math
import time
from datetime import datetime, timezone

import requests
import streamlit as st
import yfinance as yf

# Growth-estimate-fetch resilience fix (owner-directed, 28 Sep 2026):
# real WARNING-level visibility for the yfinance calls in this module
# (previously bare `except: pass`, so a rate-limited or poisoned-crumb
# fetch failure - see nightly_scan.py's own module comment above
# _YF_RETRY_ATTEMPTS for the root cause - left no trace anywhere in the
# logs). Named "sdd.growth", following this codebase's established
# per-module logger convention (sdd.fetch/sdd.tools/sdd.scanner/...).
_growth_logger = logging.getLogger("sdd.growth")

DISCOUNT_CEIL = 0.15

# DCF-fix constants: a listed equity's cost of capital below ~7.5% is not
# defensible for valuation purposes - the Gordon-growth terminal value is
# extremely sensitive to (discount_rate - perpetual_rate), and a discount
# rate sitting only a couple of points above terminal growth can blow the
# whole DCF up by an order of magnitude even with otherwise-sane inputs
# (this is exactly what happened for CSL.AX under the old beta-based
# formula: a live beta near 0.2 pushed the CAPM rate down to a level only
# 2.5pp above AUD terminal growth). Still the effective floor under the
# A6 market-cap-tiered formula below - MARKET_CAP_DISCOUNT_TIERS' own
# comment explains why the top (mega-cap) tier is EXPECTED to floor here
# at today's rates.
MIN_DISCOUNT_RATE = 0.075

# Terminal growth by the stock's OWN currency - roughly that economy's
# long-run inflation target / nominal trend growth, not the stock's own
# growth. Unknown currencies fall back to DEFAULT_PERPETUAL_GROWTH.
#
# Stage 1a (3 Oct 2026, Director-directed, UK/Canada data layer): GBP/CAD
# added at 2.0% - same figure as USD's own long-run-inflation-target
# rationale (both the BoE and the BoC target ~2% CPI inflation), per the
# Director's own instruction ("GBP 2.0%, CAD 2.0%"). AUD's own 2.5% is
# untouched.
PERPETUAL_GROWTH_BY_CCY = {
    "AUD": 0.025,
    "USD": 0.020,
    "GBP": 0.020,
    "CAD": 0.020,
    # Stage 1 Japan (3 Oct 2026, Director-directed, owner decision):
    # 1.0% - deliberately lower than every other currency here, Japan's
    # own long-run near-zero-inflation/nominal-growth history, not a
    # typo or a rounding of the others' 2.0%/2.5%.
    "JPY": 0.010,
    # Audit fix B4 / Fable finding V11 (10 Oct 2026, instruction_
    # combined_10oct.md PART B, European/private markets only - no S&P
    # 500/ASX 200 ticker trades in EUR or SEK): cited to each currency's
    # own central bank mandate, same style as GBP/CAD's 2.0% above.
    #   EUR 2.0% - European Central Bank's symmetric 2% medium-term
    #   HICP inflation target (reaffirmed in the ECB's July 2021
    #   monetary policy strategy review).
    #   SEK 2.0% - Sveriges Riksbank's inflation target of 2% per year,
    #   Sweden's monetary policy target since 1993 (specified in CPIF -
    #   fixed-interest-rate CPI - terms since September 2017).
    "EUR": 0.020,
    "SEK": 0.020,
    # TASK 93 (Director-directed, 4 Dec 2026): NOK 2.0% - Norges Bank's
    # (Norway's central bank) own monetary policy target of annual
    # consumer price inflation of 2% over time, the same single-point-
    # target citation style as EUR/GBP/CAD/SEK above (not a model
    # estimate - a documented institutional mandate, same justification
    # class as those four).
    "NOK": 0.020,
    # CHF deliberately NOT added here (still falls back to DEFAULT_
    # PERPETUAL_GROWTH below) - the Swiss National Bank's own price-
    # stability definition is an explicit CEILING ("a rise in the
    # national consumer price index of less than 2% per annum"), not a
    # single point target like the ECB/Fed/BoE/BoC/Riksbank entries
    # above. Picking a specific number below that ceiling (e.g. 1.0%,
    # by analogy with JPY's own near-zero history) would be exactly the
    # kind of model estimate this task's own instruction says not to
    # use without a citable source - reported instead of guessed, per
    # that instruction's own "leave the value out and report it."
}
DEFAULT_PERPETUAL_GROWTH = 0.025

# 10-year government bond yield proxies used as the CAPM risk-free rate.
# "^TNX" (US 10Y Treasury Note yield) is a well-established yfinance ticker,
# quoted as a plain percentage (Yahoo's own ^TNX history shows ~5.16 for a
# 5.16% yield, not 51.6 - there is no separate x10 convention on this
# ticker). The AU equivalent is best-effort - Yahoo's coverage of non-US
# government bond yields is patchy, so this degrades to the fallback
# constant below (like every other optional feed in this app) when it
# can't be fetched.
_RISK_FREE_TICKERS = {"USD": "^TNX", "AUD": "AU10Y=RR"}
# Data-correctness audit A1 (27 Sep 2026, owner-reported): Audit fix 1.1
# (28 Aug 2026, bec711b) divided ^TNX by 1000 on the mistaken assumption
# that it's quoted as yield*10 - it isn't; Yahoo already quotes it as the
# plain percentage. Dividing a real ~5.16 reading by 1000 gave 0.00516 (a
# 0.52% "risk-free rate"), which is inside the old 0.0-0.20 sanity band
# and so was silently accepted and labelled "live" instead of being caught
# as garbage - the exact failure mode that band exists to prevent, just
# from the opposite direction (too low, not too high). Both tickers here
# are already plain-percentage quotes, so both use the same /100 divisor
# (a 5.16 reading -> 0.0516, the actual decimal fraction).
_RISK_FREE_DIVISOR = {"^TNX": 100.0, "AU10Y=RR": 100.0}

# Sanity band a live-fetched rate must clear to be trusted (rejects a
# fetch/divisor error in EITHER direction, not just implausibly high).
# Tightened from 0.0-0.20 by audit A1. 1% is a deliberately tighter floor
# than "any yield ever printed" (US 10Y briefly touched ~0.5% in 2020) -
# chosen specifically because it's ABOVE what an accidental extra /10 on
# a normal, current 3-8% yield would produce (0.03%-0.8%), so THIS class
# of divisor bug is actually rejected rather than merely discouraged; a
# genuine sub-1% yield environment would fall back to the (occasionally-
# updated) fallback constant below instead of a live read, which is an
# acceptable trade for making a repeat of this exact bug loud instead of
# silent. 15% remains comfortably above any developed-market 10-year
# print.
RISK_FREE_MIN = 0.01
RISK_FREE_MAX = 0.15

# Fallback risk-free rates (approximate 10-year yields), used only when the
# live bond-yield fetch fails or returns something outside a sane band.
# Update occasionally to keep these roughly current. Audit A1 (27 Sep
# 2026): the previous USD figure (0.042) was set when 10-year yields were
# meaningfully lower and was stale against a live ~5.16% US 10-year read
# the owner reported that day - moved to 0.050, a round, conservative
# approximation rather than pinning to one day's exact reading.
#
# AUD amended same audit, owner-supplied (27 Sep 2026): moved to 0.053,
# citing the AU 10-year yield at 5.3850% on 26 Sep 2026 (Trading
# Economics) and 5.16% on 1 Sep 2026 (ABC News) - AU10Y=RR's own live
# fetch currently 404s on every call (see get_risk_free_rate's
# docstring), so this fallback is the ONLY rate AUD stocks actually get.
# Still flagged as a defaulted (non-live) rate wherever it's used - a
# real AU 10-year source should still be found and swapped in once one
# is confirmed live (see A1 point 4 in the audit).
RISK_FREE_FALLBACK = {"USD": 0.050, "AUD": 0.053}
DEFAULT_RISK_FREE_FALLBACK = 0.04

# Stage 1a (3 Oct 2026, Director-directed, UK/Canada data layer): GBP/CAD
# fallback 10-year yields - same "approximate, occasionally-updated"
# status as every other fallback constant above, never pinned to one
# day's exact reading. Kept in their OWN dict (not merged into RISK_FREE_
# FALLBACK) only because the live-fetch functions below (get_uk_risk_
# free_rate_live()/get_ca_risk_free_rate_live()) use a DIFFERENT sanity
# band than get_risk_free_rate()'s own RISK_FREE_MIN/RISK_FREE_MAX (see
# UK_CA_RISK_FREE_MIN/MAX below) - the Director's own instruction gives
# GBP/CAD a tighter 0.5%-12% band, not the existing USD/AUD 1%-15% one -
# so keeping the two fallback dicts separate makes each sanity band's own
# matching fallback dict obvious at the call site, rather than silently
# sharing one dict across two different bands.
GBP_CAD_RISK_FREE_FALLBACK = {"GBP": 0.045, "CAD": 0.035}

# Sanity band for the live UK/Canada fetches below - deliberately
# DIFFERENT from RISK_FREE_MIN/RISK_FREE_MAX (1%-15%, USD/AUD's own
# band): the Director's own instruction specifies 0.5%-12% for these two
# new sources, and widening/narrowing USD/AUD's existing band to match
# would be an unrequested, untested change to currencies this commit must
# leave byte-identical (see this module's own test suite's T7 regression
# requirement).
UK_CA_RISK_FREE_MIN = 0.005
UK_CA_RISK_FREE_MAX = 0.12


#  TASK 21 (Director-directed, 25 Oct 2026, memory): keyed by `currency` -
# a small, fixed set of real-world currency codes this app ever passes
# (AUD/USD/GBP/CAD/JPY/EUR/CHF/SEK/...) - max_entries=20 comfortably covers
# every one with room to spare, never evicting a currency still in use.
@st.cache_data(ttl=10800, show_spinner=False, max_entries=20)
def get_risk_free_rate(currency):
    """Live 10-year government bond yield for a currency, for use as the
    CAPM risk-free rate. Returns (rate, source) where source is "live" or
    "default" (the fallback constant above).

    Audit A1 (27 Sep 2026): "AU10Y=RR" was reported returning 404 on
    every call, meaning AUD currently ALWAYS uses RISK_FREE_FALLBACK, not
    a live read. Could not verify a working replacement ticker in this
    session (no live network access here to test candidates against
    yfinance) - the owner's own next step, with real access, should be to
    try yfinance-known alternates for the AU 10-year (candidates worth
    testing: "AU10YT=RR", "AU10Y.SG", or pulling the RBA's own published
    series if yfinance genuinely has no coverage) and swap
    _RISK_FREE_TICKERS["AUD"] once one is confirmed live. Left as the
    flagged fallback until then, per that audit's own "if not, say so"
    instruction.

    Cached (keyed only on `currency` - there are only ever a couple of
    these in practice, USD/AUD) at a longer 3-hour TTL than the per-ticker
    feeds elsewhere in this app: a 10-year bond yield doesn't meaningfully
    move within a few hours, and EVERY stock's discount rate calls this, so
    without caching, a burst of concurrent visitors (e.g. after a big
    traffic spike) would otherwise refetch the SAME bond yield from Yahoo
    Finance once per ticker per visitor. Caching collapses that down to
    effectively one live fetch per currency per 3 hours, no matter how many
    people are browsing Deep Dive/Comparison at once - and Streamlit's
    cache_data locks per cache key, so concurrent first-time requests for
    the same currency wait on one fetch rather than all firing at once.

    Growth-estimate-fetch resilience fix (owner-directed, 28 Sep 2026):
    this fetch used to be a bare try/except with no retry and no crumb-
    reset, so a poisoned yfinance crumb (see nightly_scan.py's own module
    comment above _YF_RETRY_ATTEMPTS) silently pinned this at the fallback
    constant for the rest of the process's life, with nothing logged.
    Reuses nightly_scan.py's own _yf_call_with_retry()/_reset_poisoned_
    yf_crumb() - the SAME helper the rest of this codebase's yfinance call
    sites already use for exactly this failure mode - rather than a new,
    third copy of the same retry/backoff/crumb-reset logic. Imported
    lazily (inside the function, not at module level): nightly_scan.py
    transitively imports capm_engine.py at ITS OWN module load time (via
    auto_compounder_engine/fcf_valuation_engine/resolver_engine), so a
    module-level `import nightly_scan` here would be circular; deferring
    it to call time is safe because every module in that chain, including
    this one, has already finished loading by the time any function here
    is actually invoked."""
    ccy = (currency or "").upper()
    ticker = _RISK_FREE_TICKERS.get(ccy)
    fallback_rate = RISK_FREE_FALLBACK.get(ccy, DEFAULT_RISK_FREE_FALLBACK)
    # Push 2 Part 2b (owner-directed, 30 Sep 2026): a USD large-cap Deep
    # Dive showed an implied risk-free rate identical to RISK_FREE_
    # FALLBACK["AUD"] (5.3%), raising the question of whether the live
    # ^TNX fetch is silently failing the same way the AU RBA fetch was
    # (see get_au_risk_free_rate_live()'s own Part 2 logging below). This
    # reason string is surfaced only for "^TNX" (the USD ticker) - the
    # "[capm] US 10y risk-free: live/FALLBACK" line settles it either
    # way from the next real production fetch's logs.
    fallback_reason = "no ticker configured"
    if ticker:
        import nightly_scan

        _last_exc = [None]

        def _fetch_hist():
            try:
                return yf.Ticker(ticker).history(period="5d")
            except Exception as e:
                _last_exc[0] = e
                raise

        hist = nightly_scan._yf_call_with_retry(
            _fetch_hist, log=lambda msg: None, ticker=ticker, label="risk_free_rate",
        )
        # hist is None only when EVERY retry attempt raised (see get_
        # growth_estimates_5y()'s own comment on this same pattern for
        # why the None check has to come before reading _last_exc[0] -
        # a later attempt succeeding after an earlier one raised must
        # not be logged as a failure).
        if hist is None and _last_exc[0] is not None:
            _growth_logger.warning(
                "get_risk_free_rate(%s): %s fetch failed after retries - %s: %s",
                ccy, ticker, type(_last_exc[0]).__name__, _last_exc[0],
            )
            fallback_reason = f"{type(_last_exc[0]).__name__}: {_last_exc[0]}"
        elif hist is None:
            fallback_reason = "empty fetch result"
        else:
            fallback_reason = "empty history" if hist.empty else "out of sanity band"
        try:
            if hist is not None and not hist.empty:
                raw = float(hist["Close"].iloc[-1])
                rate = raw / _RISK_FREE_DIVISOR.get(ticker, 100.0)
                if RISK_FREE_MIN < rate < RISK_FREE_MAX:   # sanity band - reject garbage
                    if ticker == "^TNX":
                        as_of = str(hist.index[-1].date()) if len(hist.index) else "unknown date"
                        _growth_logger.warning(
                            "[capm] US 10y risk-free: live %.2f%% (^TNX, as at %s)",
                            rate * 100, as_of,
                        )
                    return rate, "live"
        except Exception as e:
            fallback_reason = f"{type(e).__name__}: {e}"
    if ticker == "^TNX":
        _growth_logger.warning(
            "[capm] US 10y risk-free: FALLBACK %.2f%% - %s",
            fallback_rate * 100, fallback_reason,
        )
    return fallback_rate, "default"


def resolve_discount_rate(info, currency):
    """
    Cost of equity for one stock - A6 market-cap-tiered design, owner-
    approved LIVE 28 Sep 2026. Returns (discount_rate, meta).

    This is now a thin wrapper around resolve_discount_rate_by_market_cap()
    below (see that function's own docstring for the tier table, the
    floor/no-ceiling design, and the AU risk-free source) - the swap the
    A6 module comment above MARKET_CAP_DISCOUNT_TIERS anticipated: every
    existing caller of THIS function (fcf_valuation_engine.
    dcf_intrinsic_value(), moat_engine.py's cost-of-equity/WACC call
    sites, auto_compounder_engine._build_cost_of_capital()) now gets the
    tiered rate automatically, with zero changes needed at any of those
    call sites. Beta is not read anywhere in this call chain any more.

    meta keeps the same "defaulted"/"rf_source"/"discount_floored"/
    "floored" shape every existing caller already reads (beta_source/
    beta_floored are gone - nothing outside this module ever read them),
    plus tier_label/premium_used/market_cap_missing for a caller that
    wants to disclose which tier a stock landed in (see deep_dive_engine.
    py/auto_compounder_engine.py's Fair Value section for where those are
    now surfaced), plus risk_free_used/market_cap_usd (Push 2, 30 Sep
    2026 - continuous size premium) so a caller can render the full
    "discount = risk-free + size premium" breakdown instead of just the
    combined rate.
    """
    rate, tiered_meta = resolve_discount_rate_by_market_cap(info, currency)
    meta = {
        "rf_source": tiered_meta.get("rf_source"),
        "defaulted": tiered_meta.get("defaulted", False),
        "discount_floored": tiered_meta.get("discount_floored", False),
        "floored": tiered_meta.get("discount_floored", False),
        "tier_label": tiered_meta.get("tier_label"),
        "premium_used": tiered_meta.get("premium_used"),
        "market_cap_missing": tiered_meta.get("market_cap_missing", False),
        "risk_free_used": tiered_meta.get("risk_free_used"),
        "market_cap_usd": tiered_meta.get("market_cap_usd"),
    }
    return rate, meta


def resolve_perpetual_rate(currency, discount_rate=None):
    """Currency-based terminal growth rate, kept strictly below the discount
    rate (Gordon growth is undefined/negative otherwise)."""
    rate = PERPETUAL_GROWTH_BY_CCY.get((currency or "").upper(), DEFAULT_PERPETUAL_GROWTH)
    if discount_rate is not None and rate >= discount_rate:
        rate = max(0.0, discount_rate - 0.01)
    return round(rate, 4)


# =====================================================================
# A6 (27 Sep 2026, owner-directed, FINAL SPEC; owner-approved LIVE 28 Sep
# 2026): market-cap-tiered discount rate, replacing beta.
#
# resolve_discount_rate() above now calls resolve_discount_rate_by_
# market_cap() below directly - every live valuation on the site
# (fcf_valuation_engine.dcf_intrinsic_value(), moat_engine.py's cost-of-
# equity/WACC helpers, auto_compounder_engine._build_cost_of_capital())
# goes through resolve_discount_rate(), so the swap took effect for all
# of them at once, with no call-site changes needed anywhere else - this
# function was written in its final shape from the start specifically so
# that swap would be small and mechanical. admin_data_audit.check_a6_
# discount_tiers() and app.py's bulk saved-universe A6 audit panel still
# call this function directly too, for the same side-by-side comparison
# view - now comparing the live rate against itself, which is expected
# and harmless (not worth removing a working diagnostic panel over).
# =====================================================================

# Same static USD-bucketing FX snapshot fcf_valuation_engine.py's own
# growth ceiling/end-rate interpolation (GROWTH_CEILING_ANCHORS_USD /
# GROWTH_END_RATE_ANCHORS_USD) uses (see that module for the full
# rationale) - duplicated here as a small local constant rather than
# imported, the same precedent fcf_valuation_engine.py itself already
# set for _FCF_LABELS/_OCF_LABELS/_CAPEX_LABELS: fcf_valuation_engine
# imports capm_engine at module level, so importing fcf_valuation_
# engine back from here would be circular.
_DISCOUNT_TIER_FX_TO_USD_APPROX = {
    "USD": 1.0,
    "AUD": 0.65,
    # Stage 1a (3 Oct 2026, Director-directed): "GBP and CAD go through
    # the same conversion AUD uses today" - a pure static multiplier,
    # never a live fetch (see this dict's own module comment above for
    # why; same approximate/unverified status as AUD's own 0.65). Used
    # identically to how AUD is used today inside this function's own
    # `market_cap_usd = market_cap * _DISCOUNT_TIER_FX_TO_USD_APPROX.
    # get(ccy, 1.0)` line just below - no behaviour change to that line
    # itself, only two new dict entries.
    # Stage 1b (3 Oct 2026, Director-directed): recalibrated from the
    # live USD->GBP/USD->CAD rates actually logged in production
    # (0.7553 / 1.4247) - see fcf_valuation_engine.FX_TO_USD_APPROX's
    # own comment for the exact arithmetic. Was 1.33/0.72 (Stage 1a's
    # own initial estimate).
    "GBP": 1.32,
    "CAD": 0.70,
    # Stage 1 Japan (3 Oct 2026, Director-directed): same static,
    # bucketing-only status as every other entry - Director-supplied
    # JPY->USD 0.0067, matching fcf_valuation_engine.FX_TO_USD_APPROX's
    # own JPY entry (kept in sync by hand, same precedent GBP/CAD above
    # already set).
    "JPY": 0.0067,
    # Director's PART 3 numbered fix-proposal round, next batch (8 Oct
    # 2026, item 1): EUR/CHF/SEK, kept in sync by hand with fcf_
    # valuation_engine.FX_TO_USD_APPROX's own entries (same comment
    # there explains each value's own provenance). EUR was previously
    # absent from THIS table specifically (fcf_valuation_engine's own
    # copy already had it) - a Eurozone ticker's size premium fell
    # through to the missing-currency path below, same consequence as
    # CHF/SEK.
    "EUR": 1.15,
    "CHF": 1.15,
    "SEK": 0.105,
    # TASK 93 (Director-directed, 4 Dec 2026): NOK, kept in sync by
    # hand with fcf_valuation_engine.FX_TO_USD_APPROX's own NOK entry
    # (same provenance comment there - 0.095, 1 USD roughly NOK 10.5).
    "NOK": 0.095,
}

# Premiums are RELATIVE TO THE RISK-FREE RATE (not a flat add-on), so
# every band's discount rate tracks interest rates the same way the
# risk-free rate itself does - the owner's own explicit design goal.
# MIN_DISCOUNT_RATE (7.5%) still applies as a floor below - the owner
# has explicitly confirmed the top band (rf + 2%, ~7.2% for USD at
# today's rate) is EXPECTED to sit below it and floor there on
# purpose. DISCOUNT_CEIL (15%) does NOT apply to this path - the
# sub-US$300M band (rf + 6%, ~11.3% today) is the effective ceiling by
# design, so a separate flat ceiling above it would be redundant.
#
# Push 2 (owner-directed, 30 Sep 2026): the step table above used to
# jump straight from "small-cap (US$2B-10B)" to "micro-cap (< US$2B)"
# at a hard US$2B cliff, so a US$1.99B company got the harshest premium
# (+6%) and a US$2.01B company - economically identical - got +5%, a
# full percentage point of discount-rate (and therefore intrinsic-
# value) difference for a rounding error in market cap. Live symptom:
# OCL.AX (~US$0.9B, an established mid-sized industrial, not a genuine
# micro-cap) landed in the bottom tier and got the same premium as a
# speculative sub-US$300M name. Replaced with log-linear interpolation
# between these five FIXED anchor points (the exact same five values
# the old step table used, so any company sitting exactly on an old
# threshold gets the same number as before - see _interpolate_size_
# premium()'s own docstring for the boundary-exactness guarantee) on
# log10(market_cap_usd): a smooth curve with no cliffs anywhere, while
# every anchor value itself is unchanged from the owner's original A6
# design. (cap_usd, premium_over_risk_free) pairs, largest cap first.
SIZE_PREMIUM_ANCHORS_USD = [
    (200_000_000_000, 0.02),
    (50_000_000_000,  0.03),
    (10_000_000_000,  0.04),
    (2_000_000_000,   0.05),
    (300_000_000,     0.06),
]

# Display-only band names (Push 2) - a 6-way split of the old 5-tier
# label set, adding a "small-mid-cap (US$2B-10B)"/"small-cap (US$300M-
# 2B)" distinction in place of the old single "small-cap (US$2B-10B)"/
# "micro-cap (< US$2B)" pair, so a label like "small-cap (US$0.9B)"
# never implies a stock sits in the same bucket as a genuine sub-
# US$300M micro-cap. Labels only - the premium itself comes from
# _interpolate_size_premium() above, not from this table; kept
# separate so relabeling never risks touching the number.
_SIZE_BAND_LABELS = [
    (200_000_000_000, "mega-cap (>= US$200B)"),
    (50_000_000_000,  "large-cap (US$50B-200B)"),
    (10_000_000_000,  "mid-cap (US$10B-50B)"),
    (2_000_000_000,   "small-mid-cap (US$2B-10B)"),
    (300_000_000,     "small-cap (US$300M-2B)"),
    (0,               "micro-cap (< US$300M)"),
]


def _interpolate_size_premium(market_cap_usd):
    """Log-linear interpolation of the size premium (over risk-free)
    between the fixed anchors in SIZE_PREMIUM_ANCHORS_USD, on
    log10(market_cap_usd) - Push 2 (owner-directed, 30 Sep 2026). Above
    the top anchor (US$200B) the premium is flat at 2.0%; below the
    bottom anchor (US$300M, including a missing/zero market cap) it's
    flat at 6.0%; between two anchors it's a straight line in LOG-cap
    space, so a company halfway (in orders of magnitude) between two
    anchors gets a premium halfway between their two premiums.

    Boundary-exactness: at any of the five anchor values THEMSELVES,
    this returns that anchor's exact premium (frac lands on exactly 0.0
    or 1.0 - no floating-point step-function surprise) - so a company
    sitting exactly on an old step-table threshold gets the identical
    number it got before this change, only the values BETWEEN anchors
    changed (from a step to a slope)."""
    anchors = SIZE_PREMIUM_ANCHORS_USD   # descending by cap
    if market_cap_usd <= 0:
        return anchors[-1][1]
    if market_cap_usd >= anchors[0][0]:
        return anchors[0][1]
    if market_cap_usd <= anchors[-1][0]:
        return anchors[-1][1]
    log_cap = math.log10(market_cap_usd)
    for i in range(len(anchors) - 1):
        hi_cap, hi_prem = anchors[i]
        lo_cap, lo_prem = anchors[i + 1]
        if lo_cap <= market_cap_usd <= hi_cap:
            frac = (log_cap - math.log10(lo_cap)) / (math.log10(hi_cap) - math.log10(lo_cap))
            return lo_prem + frac * (hi_prem - lo_prem)
    return anchors[-1][1]   # unreachable given the short-circuits above; defensive only


def _size_band_label(market_cap_usd):
    """Display-only band name for market_cap_usd - see _SIZE_BAND_
    LABELS' own comment. Independent of _interpolate_size_premium():
    the label just names which band a company's cap falls in, the
    premium is always the smooth interpolated value, never the band's
    own old step value."""
    for threshold, label in _SIZE_BAND_LABELS:
        if market_cap_usd >= threshold:
            return label
    return _SIZE_BAND_LABELS[-1][1]


# =====================================================================
# Director's round 2 fix (16 Oct 2026, "staleness guard + log the real
# cause on failure"), shared by every live risk-free fetch below (AUD/
# EUR/CHF/SEK) - never a per-currency copy.
#
# Staleness guard: a live fetch can succeed at the HTTP level and parse
# a real, in-band number, yet still be WRONG if the series behind it
# has stopped updating (exactly what happened to CHF - see that
# section's own comment on the frozen "rendoblid" cube) - a "live"
# result that's actually a many-month-old number is worse than no
# result at all, since it looks current. Rejected (treated as a
# failure, same as "no in-band value") if its own reported date is
# unparseable OR more than _RISK_FREE_MAX_STALENESS_DAYS days before
# `as_of` (default: now, UTC) - an unparseable date can never be
# proven fresh, so it's rejected too, same "when in doubt, don't trust
# it" stance every other guard in this module already takes.
# =====================================================================
_RISK_FREE_MAX_STALENESS_DAYS = 45


def _parse_risk_free_date_loosely(date_str):
    """Best-effort date parse for the formats this module's own
    risk-free fetchers see in practice (ISO YYYY-MM-DD; ISO YYYY-MM
    for the ECB's monthly EUR series; Swiss/European dd.mm.yyyy;
    RBA's own dd-Mon-yyyy, e.g. "15-Oct-2026") - returns a date
    object, or None if it can't be parsed at all (never raises)."""
    if not date_str:
        return None
    s = date_str.strip()
    for fmt in ("%Y-%m-%d", "%Y-%m", "%d.%m.%Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _risk_free_value_is_stale(date_str, as_of=None):
    """True (reject this value) if date_str is unparseable or older
    than _RISK_FREE_MAX_STALENESS_DAYS days versus `as_of` (default
    now, UTC) - see this section's own module comment above."""
    parsed = _parse_risk_free_date_loosely(date_str)
    if parsed is None:
        return True
    now = (as_of or datetime.now(timezone.utc)).date()
    return (now - parsed).days > _RISK_FREE_MAX_STALENESS_DAYS


def _log_risk_free_fetch_failure(currency, url, reason, response_text=None):
    """Director's round 2 fix: "on any failure, log the exact URL
    requested and the first 300 characters of the response body" - so
    production logs show the REAL cause (a 404, a changed response
    shape, a different host's error page) instead of just a bare
    reason string. Called from inside each currency's own _fetch_*_
    once() at every one of its failure points, in ADDITION to (never
    instead of) that function's own existing (rate, date, reason,
    transient) return contract - the retry wrapper's own "attempt N/M"
    logging above this is unchanged."""
    snippet = ""
    if response_text:
        snippet = f" - response body (first 300 chars): {response_text[:300]!r}"
    _growth_logger.warning(
        "[capm] %s risk-free fetch failed - url=%s - %s%s",
        currency, url, reason, snippet,
    )


# A6 addition (27 Sep 2026, owner-directed): with beta removed, the
# risk-free rate becomes the main driver of every discount rate, so the
# AU 10-year can no longer stay a hand-set constant the way it can
# today (where it's just one input among several, dampened by beta).
# Live source: the RBA's own published daily yields, statistical table
# F2 "Capital Market Yields - Government Bonds - Daily". Fetched at
# most once a day (cached below) and falling back to the flagged
# RISK_FREE_FALLBACK["AUD"] constant on ANY failure - same degrade-
# gracefully philosophy as every other optional feed in this app.
#
# STILL UNVERIFIED FROM ANY SANDBOX THIS SESSION HAS HAD (28 Sep 2026,
# live-swap commit): no session working on this repo has had live
# network access to test the exact CSV URL/column layout below against
# the real RBA site (confirmed EGRESS_BLOCKED against www.rba.gov.au on
# a direct check, same as the finance.yahoo.com/stocksdeepdive.com
# checks this whole codebase's audit history already documents). Written
# defensively for the wide (column-per-series) layout RBA's statistical
# tables are published in (short timeout, tolerant column-label
# matching, the SAME RISK_FREE_MIN/RISK_FREE_MAX sanity band as
# get_risk_free_rate() above, and a hard fallback to the flagged
# constant on ANY failure) so a wrong guess degrades to "flagged as
# defaulted" rather than ever corrupting a rate - but this now runs on
# EVERY AUD discount-rate resolution in production (owner-approved live,
# 28 Sep 2026 - see resolve_discount_rate_by_market_cap()'s own
# docstring), not just an admin dry-run panel, so a first real-server
# check of this URL/parsing (Railway logs will show "live" vs "default"
# in meta["rf_source"] for the first AUD ticker resolved after this
# deploy) matters more now than before, not less.
# Director's URL fix (16 Oct 2026, verified in production logs 16 Oct
# 03:39-03:45 UTC rescan): the old "f02d-data.csv" table returns HTTP
# 404 on every scan - RBA statistical tables now follow the "<table>-
# data.csv" naming pattern. Tried in order: "f2.1-data.csv" (F2.1,
# daily government bond yields - the table this fetch actually wants)
# first, then "f2-data.csv" (F2, the monthly table, same column
# layout/10-year hints) as a second candidate if the first 404s or
# otherwise fails. Not independently confirmed with a live call from
# this sandbox (network policy blocks www.rba.gov.au, same as every
# other host this round's own live-verification step tried) - built
# from the Director's own named table/naming-pattern fix.
_RBA_F2_CSV_URLS = (
    "https://www.rba.gov.au/statistics/tables/csv/f2.1-data.csv",
    "https://www.rba.gov.au/statistics/tables/csv/f2-data.csv",
)
_RBA_TIMEOUT_SECONDS = 6
_RBA_10Y_COLUMN_HINTS = ("10-year", "10 year", "10yr")

# Push 2 Part 2 (owner-directed, 30 Sep 2026): the RBA fetch's bare
# `except Exception: pass` meant NOTHING was ever logged for this
# function, on either the live or the fallback path - so an ASX Deep
# Dive showing exactly RISK_FREE_FALLBACK["AUD"] (5.3%) as its
# discount-rate risk-free component could mean "the live fetch is
# genuinely failing" or "5.3% happens to be the real current yield too"
# and neither this session nor the owner could tell which from the
# code alone. Logged once per real fetch (this function is cache_data-
# decorated, so the body - and therefore this log line - only runs on
# a cache miss, never on a cache hit) at WARNING (see _log_growth_
# estimate_labels_once()'s own docstring for why WARNING, not INFO, is
# the level that actually reaches the Railway logs from this process).
_au_risk_free_metadata_logged = False


def _log_au_risk_free_metadata_rows_once(rows):
    """One-time (per process) dump of the first 3 metadata rows' cell
    texts when the 10-year column can't be found at all - Push 2 Part 2
    (owner-directed, 30 Sep 2026): the FALLBACK log line alone says
    "column not found" but not what the CSV actually contained, so a
    next fix would still be guessing at the real column layout. This
    gives the next session real evidence instead."""
    global _au_risk_free_metadata_logged
    if _au_risk_free_metadata_logged:
        return
    _au_risk_free_metadata_logged = True
    try:
        _growth_logger.warning(
            "[capm] AU 10y risk-free: 10-year column not found - first 3 metadata "
            "rows: %r", [row[:8] for row in rows[:3]],
        )
    except Exception:
        pass


@st.cache_data(ttl=86400, show_spinner=False, max_entries=4)
def get_au_risk_free_rate_live():
    """Best-effort live AU 10-year government bond yield from the RBA's
    own published table F2, cached once a day (a daily series - no
    point refetching more often, and this keeps the site polite to the
    RBA's own servers). Returns (rate, source) in the same shape as
    get_risk_free_rate() - "live" or "default" (the flagged
    RISK_FREE_FALLBACK["AUD"] constant).

    A6, owner-approved LIVE 28 Sep 2026: called from resolve_discount_
    rate_by_market_cap() for every AUD stock's discount rate now - not
    just the admin dry-run panel any more. See the module comment above
    this section for the still-unverified-against-the-real-RBA-server
    caveat, which applies with more weight now that this reaches
    production traffic. Once genuinely confirmed live on the real
    server, this could in principle replace AU10Y=RR inside
    get_risk_free_rate() itself too (the beta-CAPM formula's own AUD
    risk-free source, still used nowhere in the live discount rate any
    more, but retained for any other caller) - not done here, out of
    this change's scope.

    Push 2 Part 2 (owner-directed, 30 Sep 2026): now logs the outcome
    of EVERY real fetch at WARNING - `[capm] AU 10y risk-free: live
    X.XX% (RBA F2, as at <date>)` on success, or `[capm] AU 10y risk-
    free: FALLBACK 5.30% - <reason>` on failure, with `<reason>` one of
    "HTTP <status>", the exception's own type+message, "10-year column
    not found", "no in-band value", or "stale value" - see this
    section's own module comment for why this visibility matters now
    more than when this was an admin-only diagnostic.

    Director's round 2 fix (16 Oct 2026): tries each URL in _RBA_F2_
    CSV_URLS in order (f2.1-data.csv first, then f2-data.csv), same
    10-year-column matching and 5.30% last-resort fallback as before -
    the URL list is the only thing that changed. A value whose own
    reported date fails the shared staleness guard (_risk_free_value_
    is_stale()) is treated exactly like "no in-band value" - rejected,
    tries the next URL, falls back if none work. Every failure (per
    URL, not just the final one) is also logged via _log_risk_free_
    fetch_failure() with the exact URL and the first 300 characters of
    the response body."""
    fallback_rate = RISK_FREE_FALLBACK.get("AUD", DEFAULT_RISK_FREE_FALLBACK)
    last_reason = None
    for url in _RBA_F2_CSV_URLS:
        reason = None
        response_text = None
        try:
            resp = requests.get(url, timeout=_RBA_TIMEOUT_SECONDS)
            response_text = resp.text
            if resp.status_code != 200:
                reason = f"HTTP {resp.status_code}"
            else:
                rows = list(csv.reader(resp.text.splitlines()))
                # RBA statistical-table CSVs are WIDE: one column per bond
                # series (2-year, 3-year, 5-year, 10-year, ...), several
                # metadata rows (title, series ID, units, description) at
                # the top carrying each column's description, then one row
                # per date below. Find the 10-year column by a tolerant
                # substring match on ANY metadata-row cell (mirrors auto_
                # compounder_engine._find_row()'s own substring-match
                # tolerance for exactly this "don't know the exact label in
                # advance" situation) rather than assuming a label and its
                # value share one row - they don't, in this layout.
                target_col = None
                for row in rows:
                    for i, cell in enumerate(row):
                        if any(hint in (cell or "").lower() for hint in _RBA_10Y_COLUMN_HINTS):
                            target_col = i
                            break
                    if target_col is not None:
                        break
                if target_col is None:
                    _log_au_risk_free_metadata_rows_once(rows)
                    reason = "10-year column not found"
                else:
                    # Scan from the LAST row upward (most recent date first -
                    # RBA's date rows run oldest-to-newest, top-to-bottom)
                    # for the first row with a usable numeric value in that
                    # column. A blank cell (public holiday / no quote that
                    # day) is skipped, not treated as a failure; a real-but-
                    # out-of-band value stops the scan rather than reaching
                    # further back into older, unrelated figures - same
                    # "reject garbage in either direction" stance get_risk_
                    # free_rate() already takes.
                    found_value = False
                    for row in reversed(rows):
                        if len(row) <= target_col:
                            continue
                        cell = row[target_col]
                        try:
                            raw = float(cell)
                        except (TypeError, ValueError):
                            continue
                        found_value = True
                        rate = raw / 100.0
                        if not (RISK_FREE_MIN < rate < RISK_FREE_MAX):  # same sanity band as get_risk_free_rate
                            reason = "no in-band value"
                            break
                        as_of = row[0] if row else None
                        if _risk_free_value_is_stale(as_of):
                            reason = f"stale value (as at {as_of!r})"
                            break
                        _growth_logger.warning(
                            "[capm] AU 10y risk-free: live %.2f%% (RBA F2, as at %s)",
                            rate * 100, as_of,
                        )
                        return rate, "live"
                    if reason is None:
                        reason = "no in-band value" if found_value else "10-year column not found"
        except Exception as e:
            reason = f"{type(e).__name__}: {e}"

        _log_risk_free_fetch_failure("AUD", url, reason, response_text)
        last_reason = reason

    _growth_logger.warning(
        "[capm] AU 10y risk-free: FALLBACK %.2f%% - %s",
        fallback_rate * 100, last_reason or "unknown error",
    )
    return fallback_rate, "default"


# =====================================================================
# Stage 1a (3 Oct 2026, Director-directed, UK/Canada data layer): GBP/CAD
# risk-free rates. Same shape as get_au_risk_free_rate_live() just above
# (live fetch, cached once a day, fail-soft to a flagged fallback
# constant, logged on every real fetch) - no paid dependency, per the
# Director's own instruction. Both sources are the Director's own
# SUGGESTION, explicitly flagged as "not verifiable from your sandbox" -
# this sandbox has no outbound network access (same EGRESS_BLOCKED
# constraint the RBA fetch above already documents), so neither URL/
# response shape below has been exercised against the real service; the
# first real Railway log line after deploy ("[capm] GBP risk-free ..."/
# "[capm] CAD risk-free ...") is what actually confirms it, exactly as
# the Director's own section 10 calls for. Written defensively (tolerant
# parsing, short timeout, hard fallback on ANY failure) so a wrong guess
# at either response shape degrades to "flagged as defaulted" rather
# than ever corrupting a rate - same posture as every other live feed in
# this module.
# =====================================================================

# Bank of England Interactive Database (IADB), series IUDMNZC - the
# Director's own suggested 10-year nominal zero-coupon gilt yield series.
# IADB's CSV export endpoint returns a narrow (date, value) table: a
# header row, then one row per date, oldest first - unlike the RBA's own
# wide one-column-per-series layout, so this parses it directly by
# column position (date in column 0, the series value in column 1)
# rather than needing the RBA parser's own metadata-row substring scan.
_BOE_IADB_CSV_URL = (
    "https://www.bankofengland.co.uk/boeapps/iadb/fromshowcolumns.asp"
    "?csv.x=yes&Datefrom=01/Jan/2020&Dateto=now&SeriesCodes=IUDMNZC"
    "&CSVF=TN&UsingCodes=Y&VPD=Y&VFD=N"
)
_BOE_TIMEOUT_SECONDS = 6

# Stage 1a-fix (3 Oct 2026, Director-directed, F4): live evidence showed
# "[capm] GBP risk-free 4.50% (fallback - HTTP 403)" - the Bank of
# England's own IADB endpoint rejects a request with no User-Agent/
# Accept header (requests' own bare default, "python-requests/x.x",
# reads as a bot to a lot of ordinary web servers, the BoE's own
# apparently included), same class of fix as any other "worked in a
# browser, 403'd from a bare script" case. A normal desktop-browser
# User-Agent + Accept is enough; the fallback (0.045) and this
# function's own log line format are both unchanged.
_BOE_REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/csv,text/plain,*/*",
}


@st.cache_data(ttl=86400, show_spinner=False, max_entries=4)
def get_uk_risk_free_rate_live():
    """Best-effort live UK 10-year gilt yield from the Bank of England's
    own IADB CSV export (series IUDMNZC), cached once a day (a daily
    series - no point refetching more often). Returns (rate, source) in
    the same shape as get_au_risk_free_rate_live() - "live" or "default"
    (the flagged GBP_CAD_RISK_FREE_FALLBACK["GBP"] constant).

    Sanity band: UK_CA_RISK_FREE_MIN/MAX (0.5%-12%), the Director's own
    instruction - deliberately NOT the same RISK_FREE_MIN/MAX band
    get_risk_free_rate()/get_au_risk_free_rate_live() use for USD/AUD
    (see UK_CA_RISK_FREE_MIN's own module comment for why the two bands
    are kept separate).

    Logs the outcome of EVERY real fetch (this function is cache_data-
    decorated, so the body only runs on a cache miss) at WARNING, same
    "[capm] <CCY> risk-free X.XX% (<source>)"/"(fallback)" format the
    Director's own instruction specifies - see this section's own module
    comment for the as-yet-unverified-from-any-sandbox caveat."""
    fallback_rate = GBP_CAD_RISK_FREE_FALLBACK.get("GBP", DEFAULT_RISK_FREE_FALLBACK)
    reason = None
    try:
        resp = requests.get(
            _BOE_IADB_CSV_URL, timeout=_BOE_TIMEOUT_SECONDS, headers=_BOE_REQUEST_HEADERS
        )
        if resp.status_code != 200:
            reason = f"HTTP {resp.status_code}"
        else:
            rows = [r for r in csv.reader(resp.text.splitlines()) if r]
            found_value = False
            # IADB's own date rows run oldest-to-newest, top-to-bottom -
            # scan from the last row upward for the first usable numeric
            # value, same "skip a blank/non-numeric row, stop (don't dig
            # further back) on a real but out-of-band value" stance the
            # RBA parser above already takes.
            for row in reversed(rows):
                if len(row) < 2:
                    continue
                try:
                    raw = float(row[1])
                except (TypeError, ValueError):
                    continue
                found_value = True
                rate = raw / 100.0
                if UK_CA_RISK_FREE_MIN < rate < UK_CA_RISK_FREE_MAX:
                    _growth_logger.warning(
                        "[capm] GBP risk-free %.2f%% (BoE IADB IUDMNZC, as at %s)",
                        rate * 100, row[0],
                    )
                    return rate, "live"
                break
            reason = "no in-band value" if found_value else "no usable row found"
    except Exception as e:
        reason = f"{type(e).__name__}: {e}"

    _growth_logger.warning(
        "[capm] GBP risk-free %.2f%% (fallback - %s)",
        fallback_rate * 100, reason or "unknown error",
    )
    return fallback_rate, "default"


# Bank of Canada Valet API, series BD.CDN.10YR.DQ.YLD - the Director's
# own suggested 10-year Government of Canada bond yield series. Returns
# JSON: {"observations": [{"d": "YYYY-MM-DD", "BD.CDN.10YR.DQ.YLD":
# {"v": "3.25"}}, ...]} - ?recent=5 keeps the response tiny (5 most
# recent observations) while still tolerating the odd published gap (a
# holiday with no observation that day).
#
# Stage 1a-fix (3 Oct 2026, Director-directed, F5): get_ca_risk_free_
# rate_live() below used to ASSUME this array comes back oldest-first
# and just take observations[-1] (via reversed()'s first element) -
# live evidence showed a 9-day-old reading being used on 3 Oct (the
# log line dated 2026-09-24), meaning that assumption was wrong for
# the real Valet response. Fixed to pick by each observation's own "d"
# date field instead of by array position - correct regardless of
# which order Valet actually returns them in.
_BOC_VALET_URL = (
    "https://www.bankofcanada.ca/valet/observations/BD.CDN.10YR.DQ.YLD/json?recent=5"
)
_BOC_SERIES_KEY = "BD.CDN.10YR.DQ.YLD"
_BOC_TIMEOUT_SECONDS = 6

# Proposal 3 of the Director's numbered fix-proposal round (8 Oct 2026,
# CANADA ONLY - the USD/AUD risk-free functions, get_risk_free_rate(),
# are untouched, and so are the UK/JP live fetches above/below): the
# single try/except this fetch used to be had no retry at all, so one
# transient blip (a dropped connection, a slow response past the 6s
# timeout, a momentary non-200) pinned CAD at the fallback constant for
# the rest of that day's 86400s cache TTL. 3 attempts, exponential
# backoff (2s/4s) - same shape as nightly_scan.py's own yfinance retry
# loop, but this is a plain HTTP GET to a government REST API, not a
# yfinance call, so it does NOT reuse _yf_call_with_retry() (that
# helper's own crumb-reset/rate-limit detection is yfinance-specific
# and doesn't apply here).
_BOC_RETRY_ATTEMPTS = 3
_BOC_RETRY_BASE_DELAY_SECONDS = 2


def _fetch_boc_valet_once():
    """One single attempt at the Bank of Canada Valet fetch - no retry,
    no caching, no logging (the caller does both). Returns (rate,
    date, reason, transient):
      - success: (rate, date_str, None, False).
      - a network-level problem (non-200, connection error, timeout,
        unparseable JSON) worth RETRYING: (None, None, reason, True).
      - a clean 200 response with no usable/in-band data - a DATA
        problem a retry can't fix (NOT transient): (None, None,
        reason, False)."""
    try:
        resp = requests.get(_BOC_VALET_URL, timeout=_BOC_TIMEOUT_SECONDS)
    except Exception as e:
        return None, None, f"{type(e).__name__}: {e}", True
    if resp.status_code != 200:
        return None, None, f"HTTP {resp.status_code}", True
    try:
        data = resp.json()
    except Exception as e:
        return None, None, f"unparseable JSON ({type(e).__name__}: {e})", True
    observations = data.get("observations") or []
    # Find the observation with the LATEST "d" date that also carries a
    # usable numeric value - date-based, never position-based (see this
    # section's own module comment for why).
    best_date, best_rate = None, None
    for obs in observations:
        date_str = obs.get("d")
        cell = (obs.get(_BOC_SERIES_KEY) or {}).get("v")
        try:
            raw = float(cell)
        except (TypeError, ValueError):
            continue
        if not date_str:
            continue
        if best_date is None or date_str > best_date:
            best_date, best_rate = date_str, raw / 100.0
    if best_rate is None:
        return None, None, "no usable observation found", False
    if not (UK_CA_RISK_FREE_MIN < best_rate < UK_CA_RISK_FREE_MAX):
        return None, None, "no in-band value", False
    return best_rate, best_date, None, False


@st.cache_data(ttl=86400, show_spinner=False, max_entries=4)
def get_ca_risk_free_rate_live():
    """Best-effort live Canada 10-year government bond yield from the
    Bank of Canada's own Valet API (series BD.CDN.10YR.DQ.YLD), cached
    once a day. Returns (rate, source) in the same shape as the UK/AU
    live-fetch functions above - "live" or "default" (the flagged
    GBP_CAD_RISK_FREE_FALLBACK["CAD"] constant).

    Stage 1a-fix (3 Oct 2026, Director-directed, F5): picks the
    chronologically MOST RECENT observation by its own "d" date field,
    never by array position - see _fetch_boc_valet_once()'s own
    docstring/this section's module comment for why the old position-
    based pick (reversed()[0], i.e. observations[-1]) was wrong.

    Proposal 3 (8 Oct 2026, Director-directed, CANADA ONLY): retries
    _fetch_boc_valet_once() up to _BOC_RETRY_ATTEMPTS times with
    exponential backoff, but ONLY on a transient (network-level)
    failure - a clean response with no usable/in-band data stops
    immediately, since a retry can't fix a data problem. "One rate per
    scan run": this function's own @st.cache_data(ttl=86400) already
    guarantees at most one real fetch (retries included) per day,
    however many times a nightly scan calls it for however many CAD
    tickers - this proposal doesn't need to add anything new for that
    half, it was already true before this change; see tests/
    test_fixproposal3_boc_retry_backoff.py's own cache-hit check for
    the proof."""
    fallback_rate = GBP_CAD_RISK_FREE_FALLBACK.get("CAD", DEFAULT_RISK_FREE_FALLBACK)
    reason = None
    for attempt in range(_BOC_RETRY_ATTEMPTS):
        rate, date_str, reason, transient = _fetch_boc_valet_once()
        if rate is not None:
            _growth_logger.warning(
                "[capm] CAD risk-free %.2f%% (BoC Valet %s, as at %s%s)",
                rate * 100, _BOC_SERIES_KEY, date_str,
                f", attempt {attempt + 1}/{_BOC_RETRY_ATTEMPTS}" if attempt else "",
            )
            return rate, "live"
        if not transient:
            break
        if attempt < _BOC_RETRY_ATTEMPTS - 1:
            delay = _BOC_RETRY_BASE_DELAY_SECONDS * (2 ** attempt)
            _growth_logger.warning(
                "[capm] CAD risk-free fetch failed (attempt %d/%d) - %s - retrying in %ds",
                attempt + 1, _BOC_RETRY_ATTEMPTS, reason, delay,
            )
            time.sleep(delay)

    _growth_logger.warning(
        "[capm] CAD risk-free %.2f%% (fallback - %s)",
        fallback_rate * 100, reason or "unknown error",
    )
    return fallback_rate, "default"


# Proposal 5 of the Director's PART 3 numbered fix-proposal round (8 Oct
# 2026, CANADA ONLY): "one Bank of Canada rate per scan run - fetched
# once at the start of a run, reused for every ticker in it." A SECOND,
# run-scoped cache layer in front of get_ca_risk_free_rate_live()'s own
# @st.cache_data(ttl=86400) - that 24h cache already made repeat calls
# within the same day cheap, but it's an INCIDENTAL guarantee (a side
# effect of a cache built for a different reason, with a 24h window
# that outlives any one run); this makes "one fetch per run" an
# explicit, engineered one, independent of that cache's own TTL/
# eviction behaviour. A plain module-level dict, not @st.cache_data -
# this needs to be reset exactly once per run, not time-based.
_CA_RISK_FREE_RUN_CACHE = {"value": None}


def reset_ca_risk_free_run_cache():
    """Clears the per-scan-run Bank of Canada rate cache - called once,
    at the very top of nightly_scan.run_universe_scan(), so every CAD
    ticker in a universe's own scan shares one (rate, source) answer,
    and the NEXT run (the next universe, or tonight's other CAD
    universe) fetches fresh rather than silently reusing a run from
    hours ago. Does NOT touch get_ca_risk_free_rate_live()'s own 24h
    cache - that cache still exists underneath and still helps across
    separate runs within the same day."""
    _CA_RISK_FREE_RUN_CACHE["value"] = None


def get_ca_risk_free_rate_for_run():
    """The one function every CAD ticker's own discount-rate resolution
    (resolve_discount_rate_by_market_cap()'s CAD branch, below) calls -
    never get_ca_risk_free_rate_live() directly. The FIRST call within
    a run actually fetches (via get_ca_risk_free_rate_live(), with its
    own retry/backoff - Proposal 3); every other ticker in the SAME run
    gets the exact same (rate, source) tuple back with zero further
    calls, deliberately - not merely because the underlying 24h cache
    happens to still be warm."""
    if _CA_RISK_FREE_RUN_CACHE["value"] is None:
        _CA_RISK_FREE_RUN_CACHE["value"] = get_ca_risk_free_rate_live()
    return _CA_RISK_FREE_RUN_CACHE["value"]


# =====================================================================
# Stage 1 Japan (3 Oct 2026, Director-directed): JGB 10-year yield from
# the Ministry of Finance's own published CSV - the Director's own
# SUGGESTION, explicitly flagged as "not verifiable from your sandbox"
# (same EGRESS_BLOCKED constraint the RBA/BoE/BoC fetches above already
# document - the first real Railway log line after deploy is what
# actually confirms the URL/response shape). Written defensively: a
# tolerant header-cell substring scan for the 10-year column (same
# technique get_au_risk_free_rate_live() already uses, since this
# format is unverified and may not put it at a fixed column index),
# and a DATE-based pick of the most recent row - never a position-based
# pick (reversed()[0]) - per this task's own instruction and the exact
# lesson of this module's own BoC fix (Stage 1a-fix F5: see get_ca_
# risk_free_rate_live()'s own docstring for the live 9-day-stale bug a
# position-based pick caused there).
# =====================================================================
_MOF_JGB_CSV_URL = "https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/jgbcme.csv"
_MOF_TIMEOUT_SECONDS = 6
_MOF_10Y_COLUMN_HINTS = ("10y", "10-year", "10 year")

# Sanity band (Director's own instruction): deliberately NOT UK_CA_RISK_
# FREE_MIN/MAX (0.5%-12%) - Japanese 10-year yields have spent long
# periods near or below the UK/Canada band's own 0.5% floor, so reusing
# that band would reject a genuine low-but-positive live JGB reading as
# "out of band" and silently mask it behind the fallback. 0.1%-8% is
# its own, JPY-only band - never applied to any other currency.
JP_RISK_FREE_MIN = 0.001
JP_RISK_FREE_MAX = 0.08

# Fallback 10-year JGB yield (Director-supplied, approximate - same
# "occasionally-updated, never pinned to one day's exact reading"
# status as every other currency's own fallback constant above).
JP_RISK_FREE_FALLBACK = {"JPY": 0.017}


@st.cache_data(ttl=86400, show_spinner=False, max_entries=4)
def get_jp_risk_free_rate_live():
    """Best-effort live Japan 10-year government bond yield from the
    Ministry of Finance's own published JGB CSV, cached once a day (a
    daily series - no point refetching more often). Returns (rate,
    source) in the same shape as the other live-fetch functions above -
    "live" or "default" (the flagged JP_RISK_FREE_FALLBACK["JPY"]
    constant).

    Sanity band: JP_RISK_FREE_MIN/MAX (0.1%-8%) - see that pair's own
    module comment for why this is deliberately its own band, not UK_
    CA_RISK_FREE_MIN/MAX. Picks the row with the latest date that also
    carries a usable numeric 10-year value - date-based, never
    position-based (see this section's own module comment).

    Logs the outcome of EVERY real fetch (this function is cache_data-
    decorated, so the body only runs on a cache miss) at WARNING, same
    "[capm] JPY risk-free X.XX% (MOF JGB CSV, as at ...)"/"(fallback -
    ...)" format every other currency's own live-fetch function here
    already uses."""
    fallback_rate = JP_RISK_FREE_FALLBACK.get("JPY", DEFAULT_RISK_FREE_FALLBACK)
    reason = None
    try:
        resp = requests.get(
            _MOF_JGB_CSV_URL, timeout=_MOF_TIMEOUT_SECONDS, headers=_BOE_REQUEST_HEADERS
        )
        if resp.status_code != 200:
            reason = f"HTTP {resp.status_code}"
        else:
            rows = [r for r in csv.reader(resp.text.splitlines()) if r]
            # Tolerant header-cell scan for the 10-year column, same
            # technique get_au_risk_free_rate_live() uses - this format
            # is unverified, so the column's exact index/label can't be
            # assumed in advance.
            target_col = None
            for row in rows:
                for i, cell in enumerate(row):
                    if any(hint in (cell or "").lower() for hint in _MOF_10Y_COLUMN_HINTS):
                        target_col = i
                        break
                if target_col is not None:
                    break
            if target_col is None:
                reason = "10-year column not found"
            else:
                # Latest-date pick, never position-based - see this
                # section's own module comment. A row whose first cell
                # doesn't look like a date (the header row itself, or a
                # stray metadata row) is skipped by requiring it to
                # start with a digit.
                best_date, best_rate = None, None
                for row in rows:
                    if len(row) <= target_col:
                        continue
                    date_str = row[0].strip() if row[0] else ""
                    if not date_str or not date_str[0].isdigit():
                        continue
                    try:
                        raw = float(row[target_col])
                    except (TypeError, ValueError):
                        continue
                    if best_date is None or date_str > best_date:
                        best_date, best_rate = date_str, raw / 100.0
                if best_rate is None:
                    reason = "no usable row found"
                elif JP_RISK_FREE_MIN < best_rate < JP_RISK_FREE_MAX:
                    _growth_logger.warning(
                        "[capm] JPY risk-free %.2f%% (MOF JGB CSV, as at %s)",
                        best_rate * 100, best_date,
                    )
                    return best_rate, "live"
                else:
                    reason = "no in-band value"
    except Exception as e:
        reason = f"{type(e).__name__}: {e}"

    _growth_logger.warning(
        "[capm] JPY risk-free %.2f%% (fallback - %s)",
        fallback_rate * 100, reason or "unknown error",
    )
    return fallback_rate, "default"


# =====================================================================
# Director's next round, item 2 (8 Oct 2026, instruction_health_fixes_
# chart_and_new_markets.md): risk-free rate for EUR, CHF, SEK. Report
# (this module's own PR/commit message carries the full text) named
# ECB/SNB/Riksbank as the three official sources and assessed their
# reliability; EUR (the ECB's own Statistical Data Warehouse, a long-
# standing, extensively-documented public REST API, comparable in
# maturity to the UK's BoE IADB already live above) was judged
# confident enough to build a live fetch in the first pass.
#
# Director's correction 2 (9 Oct 2026): CHF (SNB) and SEK (Riksbank)
# now get live fetches too, on the same ECB/retry/one-rate-per-run
# pattern - data.snb.ch for the Swiss 10-year Confederation bond yield,
# api.riksbank.se for the Swedish 10-year government bond yield. Same
# UNVERIFIED-from-this-sandbox disclosure as every other fetch in this
# module (no outbound network access here to confirm either exact
# endpoint/series shape against a live response) - written defensively
# for exactly that reason: tolerant parsing (column/key lookup by name,
# never a fixed position), date-based pick of the most recent
# observation, and a failed fetch (wrong endpoint shape included)
# degrades safely to the existing dated, logged fallback rather than
# breaking a scan - see _fetch_snb_chf_once()/_fetch_riksbank_sek_
# once()'s own docstrings for the exact URL/series each one uses and
# this round's own report for the full reasoning. The Director
# confirms in the Railway log after the next European scan whether
# each live fetch actually worked; CHF_SEK_RISK_FREE_FALLBACK below
# stays in place as the failure-mode backstop either way - never a
# bare, untraceable number
# (see CHF_SEK_RISK_FREE_FALLBACK_AS_OF/get_chf_sek_risk_free_rate()
# below) - never a bare number with no date and no log line, per this
# item's own explicit instruction - until the Director supplies a
# confirmed source for either.
#
# ECB SDW ("Long-term interest rate for convergence purposes", the
# standard Maastricht-criterion euro-area 10-year government bond
# yield proxy every EU institution already uses) - tolerant CSV
# column-header scan (never a fixed index), date-based pick of the
# most recent observation (never position-based - the same BoC Stage
# 1a-fix F5 lesson this module's own Canada section above already
# learned the hard way).
#
# Director's host fix (16 Oct 2026, verified in production logs 13-15
# Oct): sdw-wsrest.ecb.europa.eu no longer resolves (NameResolutionError
# on every attempt) - the ECB retired its old "Statistical Data
# Warehouse" web-service host and moved the same SDMX REST API to the
# ECB Data Portal at data-api.ecb.europa.eu, same dataflow/series key
# and query string, just a new host. Not independently confirmed with
# a live call from this sandbox (this session's own network policy
# blocks data-api.ecb.europa.eu - and every other external host tried,
# including example.com - so no outbound call to ANY internet host
# succeeds here; this is a sandbox network-policy block, not a code
# problem). The CSV-parsing logic below is unchanged either way.
#
# Director's round 2 fix (16 Oct 2026, verified in production logs 16
# Oct 03:39-03:45 UTC rescan): the host now resolves, but the I8 series
# key 404s - "I8" is the pre-Croatia euro area (19 members); Croatia
# joined 1 Jan 2023, so the ECB now publishes the aggregate under "I9"
# (the 20-member euro area). Tried in order: I9 first, then I8 as a
# fallback for any mirror/cache still serving the old aggregate. Same
# "not independently confirmed from this sandbox" caveat as the host
# fix above - this is well-documented ECB dataflow convention, not a
# live-verified response.
# =====================================================================
_ECB_SDW_URLS = (
    "https://data-api.ecb.europa.eu/service/data/IRS/"
    "M.I9.L.L40.CI.0000.EUR.N.Z?lastNObservations=6&format=csvdata",
    "https://data-api.ecb.europa.eu/service/data/IRS/"
    "M.I8.L.L40.CI.0000.EUR.N.Z?lastNObservations=6&format=csvdata",
)
_ECB_TIMEOUT_SECONDS = 6
_ECB_RETRY_ATTEMPTS = 3
_ECB_RETRY_BASE_DELAY_SECONDS = 2

# Same band as UK/Canada (0.5%-12%) - euro-area 10-year yields have sat
# comfortably inside this range for the period this snapshot covers;
# revisit if a genuine near-zero/negative reading needs its own band,
# the same way JPY needed one.
EUR_RISK_FREE_FALLBACK = {"EUR": 0.028}

# Director's PART 3 numbered fix-proposal round "never a hard-coded
# number without a date" rule, applied retroactively to this round's
# own new fallbacks: every one below carries the date it was set, and
# every log line that actually USES a fallback value prints that date
# alongside it - never a bare, undated number.
EUR_RISK_FREE_FALLBACK_AS_OF = "2026-10-08"


def _fetch_ecb_eur_once(url=None):
    """One single attempt at the ECB SDW fetch - no retry, no caching,
    no logging (the caller does both). `url` defaults to the first
    candidate in _ECB_SDW_URLS (I9); the caller loops over every
    candidate itself, passing each one explicitly. Returns (rate,
    date, reason, transient, response_text) - response_text is the
    raw body (or None if no response was ever received), included so
    a failure can be logged with the real cause (Director's round 2
    "log the exact URL and the first 300 characters of the response
    body" requirement) rather than just a bare reason string. A value
    whose own date fails the shared staleness guard (_risk_free_value_
    is_stale()) is rejected here too, same as "no in-band value"."""
    if url is None:
        url = _ECB_SDW_URLS[0]
    try:
        resp = requests.get(url, timeout=_ECB_TIMEOUT_SECONDS)
    except Exception as e:
        return None, None, f"{type(e).__name__}: {e}", True, None
    response_text = resp.text
    if resp.status_code != 200:
        return None, None, f"HTTP {resp.status_code}", True, response_text
    try:
        lines = [ln for ln in resp.text.splitlines() if ln.strip()]
    except Exception as e:
        return None, None, f"unparseable response ({type(e).__name__}: {e})", True, response_text
    if len(lines) < 2:
        return None, None, "no usable row found", False, response_text
    header = [h.strip().upper() for h in lines[0].split(",")]
    try:
        time_col = header.index("TIME_PERIOD")
        value_col = header.index("OBS_VALUE")
    except ValueError:
        return None, None, f"unexpected CSV header shape: {header}", True, response_text
    best_date, best_rate = None, None
    for line in lines[1:]:
        cells = line.split(",")
        if len(cells) <= max(time_col, value_col):
            continue
        date_str = cells[time_col].strip()
        try:
            raw = float(cells[value_col])
        except (TypeError, ValueError):
            continue
        if not date_str:
            continue
        if best_date is None or date_str > best_date:
            best_date, best_rate = date_str, raw / 100.0
    if best_rate is None:
        return None, None, "no usable observation found", False, response_text
    if not (UK_CA_RISK_FREE_MIN < best_rate < UK_CA_RISK_FREE_MAX):
        return None, None, "no in-band value", False, response_text
    if _risk_free_value_is_stale(best_date):
        return None, None, f"stale value (as at {best_date!r})", False, response_text
    return best_rate, best_date, None, False, response_text


_EU_RISK_FREE_RUN_CACHE = {"value": None}


def reset_eu_risk_free_run_cache():
    """Same per-scan-run cache pattern as reset_ca_risk_free_run_
    cache() (PART 3 Proposal 5) - cleared once, at the very top of
    nightly_scan.run_universe_scan(), so every EUR ticker in a
    universe's own scan shares one (rate, source) answer per run."""
    _EU_RISK_FREE_RUN_CACHE["value"] = None


@st.cache_data(ttl=86400, show_spinner=False, max_entries=4)
def get_eu_risk_free_rate_live():
    """Best-effort live euro-area 10-year government bond yield proxy
    from the ECB's own SDW (see this section's own module comment for
    the exact series/UNVERIFIED-from-sandbox caveat), cached once a
    day. Returns (rate, source) - "live" or "default" (EUR_RISK_FREE_
    FALLBACK["EUR"], dated EUR_RISK_FREE_FALLBACK_AS_OF).

    Director's round 2 fix (16 Oct 2026): tries each dataflow key in
    _ECB_SDW_URLS in turn (I9 - the post-Croatia euro area - first,
    then I8 as a fallback), each with its own full _ECB_RETRY_ATTEMPTS
    retry/backoff pass against _fetch_ecb_eur_once(url), exactly like
    get_au_risk_free_rate_live()'s own URL-candidate loop. ONLY a
    transient (network-level) failure is retried within one URL's own
    attempts - a clean response with no usable/in-band/fresh data
    moves straight to the next URL candidate. Every per-URL failure
    (not just the final one) is logged via _log_risk_free_fetch_
    failure() with the exact URL and the first 300 characters of the
    response body."""
    last_reason = None
    for url in _ECB_SDW_URLS:
        reason = None
        response_text = None
        for attempt in range(_ECB_RETRY_ATTEMPTS):
            rate, date_str, reason, transient, response_text = _fetch_ecb_eur_once(url)
            if rate is not None:
                _growth_logger.warning(
                    "[capm] EUR risk-free %.2f%% (ECB SDW, as at %s%s)",
                    rate * 100, date_str,
                    f", attempt {attempt + 1}/{_ECB_RETRY_ATTEMPTS}" if attempt else "",
                )
                return rate, "live"
            if not transient:
                break
            if attempt < _ECB_RETRY_ATTEMPTS - 1:
                delay = _ECB_RETRY_BASE_DELAY_SECONDS * (2 ** attempt)
                _growth_logger.warning(
                    "[capm] EUR risk-free fetch failed (attempt %d/%d) - %s - retrying in %ds",
                    attempt + 1, _ECB_RETRY_ATTEMPTS, reason, delay,
                )
                time.sleep(delay)
        _log_risk_free_fetch_failure("EUR", url, reason, response_text)
        last_reason = reason

    _growth_logger.warning(
        "[capm] EUR risk-free %.2f%% (fallback as of %s - %s)",
        EUR_RISK_FREE_FALLBACK["EUR"] * 100, EUR_RISK_FREE_FALLBACK_AS_OF,
        last_reason or "unknown error",
    )
    return EUR_RISK_FREE_FALLBACK["EUR"], "default"


def get_eu_risk_free_rate_for_run():
    """The one function every EUR ticker's own discount-rate
    resolution calls - never get_eu_risk_free_rate_live() directly.
    Same "one rate per scan run" contract as get_ca_risk_free_rate_
    for_run() (PART 3 Proposal 5) - see that function's own docstring."""
    if _EU_RISK_FREE_RUN_CACHE["value"] is None:
        _EU_RISK_FREE_RUN_CACHE["value"] = get_eu_risk_free_rate_live()
    return _EU_RISK_FREE_RUN_CACHE["value"]


# CHF (SNB)/SEK (Riksbank): the dated, logged static fallback - the
# failure-mode BACKSTOP now, not the primary path (see this section's
# own module comment for correction 2, 9 Oct 2026) - never a bare,
# untraceable number. Approximate recent 10-year government bond
# yields: Switzerland's has sat persistently low (long stretches near/
# below 1%, a genuinely different regime from every other currency
# here - NOT the UK/Canada/EUR 0.5%-12% band's own territory);
# Sweden's sits closer to the euro area's own level.
CHF_SEK_RISK_FREE_FALLBACK = {"CHF": 0.004, "SEK": 0.020}
CHF_SEK_RISK_FREE_FALLBACK_AS_OF = "2026-10-08"


def get_chf_sek_risk_free_rate(ccy):
    """The dated, logged fallback for CHF/SEK - used by get_chf_risk_
    free_rate_live()/get_sek_risk_free_rate_live() below ONLY when
    their own live fetch fails (see each one's own docstring), never
    called directly by resolve_discount_rate_by_market_cap() any more.
    Returns (rate, source) in the same (rate, "default") shape as
    every live-fetch function in this module. Raises KeyError for any
    other currency - this function is never meant to be a generic
    fallback lookup, only CHF/SEK's own named one."""
    rate = CHF_SEK_RISK_FREE_FALLBACK[ccy]
    _growth_logger.warning(
        "[capm] %s risk-free %.2f%% (fallback as of %s - live fetch failed, see "
        "the preceding warning for why)",
        ccy, rate * 100, CHF_SEK_RISK_FREE_FALLBACK_AS_OF,
    )
    return rate, "default"


# ---------------------------------------------------------------------
# SNB (CHF) - correction 2 (9 Oct 2026). data.snb.ch's documented cube
# REST API (GET /api/cube/{cubeId}/data/csv/{lang}) - cube "rendoblid"
# ("Renditen eidgenössischer Obligationen" / yields on Swiss
# Confederation bonds), 10-year maturity. Tolerant column-header scan
# by name (never a fixed index), date-based pick of the most recent
# observation. Swiss 10-year yields have gone negative in real history
# (a genuinely different regime from every other currency here), so
# this band is wider than UK/Canada/EUR's, and allows a negative
# reading rather than rejecting it as out-of-band.
#
# Director's parser fix (16 Oct 2026, verified in production logs 13-
# 15 Oct): the real response is NOT plain comma-CSV with "Date"/"Value"
# as its own first row, as originally assumed - it starts with a UTF-8
# BOM, several metadata lines (the real header seen in production:
# '﻿"CUBEID";"RENDOBLID"'), and is semicolon-delimited with every
# cell double-quoted. _parse_snb_chf_csv() below (split out of the
# fetch itself, so this test-only sample-data proof doesn't need a
# live call) strips the BOM, splits each line on ";", strips the
# surrounding quotes from every cell, and skips every line until the
# one whose own (quote-stripped) cells contain both "Date" and "Value"
# by name - that row becomes the header, exactly like every other
# fetch in this module's own "never a fixed index/position" rule.
#
# Director's round 2 fix (16 Oct 2026, verified in production logs 16
# Oct 03:39-03:45 UTC rescan): the "rendoblid" cube above is FROZEN -
# live fetches were returning a real, in-band, correctly-parsed value
# that was nonetheless -0.10% "as at 2025-07-31", a 14-month-old
# number (this round's own shared staleness guard, _risk_free_value_
# is_stale(), now catches exactly this case - see that section's
# module comment). Researched replacement (not independently
# confirmed with a live call from this sandbox, same network-policy
# block as every other host this task tried): the SNB discontinued
# "rendoblid" and now publishes the same Swiss Confederation bond
# yield series under cube "rendeiduebd". That cube covers several
# maturities at once (confirmed dimension/query-parameter convention:
# D0=currency selector e.g. "CHF", D1=maturity tenor e.g. "2J" for
# 2-year - "J" for the German "Jahre"/years) - but the EXACT D1 code
# for the 10-year tenor was NOT found in any source searched; "10J" is
# a plausible extrapolation of the confirmed 2-year convention, never
# independently verified, so it is deliberately NOT hard-coded into
# the request. Instead: request the cube for CHF only (the confirmed
# D0 dimension), with no maturity filter, and let _parse_snb_chf_csv()
# below filter client-side by tolerant substring match against
# whichever maturity/tenor column the real response actually carries -
# same "tolerant, never a fixed/guessed code" rule as every other
# parser in this module (e.g. get_au_risk_free_rate_live()'s own
# column-hint matching). If the response has no such column at all,
# the whole response is treated as already being the desired series
# (the pre-migration cube's own shape). If a maturity column IS found
# but nothing matches a 10-year hint, the failure reason reports every
# maturity value actually seen, via _log_risk_free_fetch_failure() - so
# production logs give the Director (not a guess) the real 10-year
# code to hard-code once confirmed, per this task's own "if the
# 10-year series isn't in this cube, report which SNB cube has it"
# instruction (answered: it is in rendeiduebd; the maturity code
# within it is the still-open question).
# ---------------------------------------------------------------------
_SNB_CHF_URL = "https://data.snb.ch/api/cube/rendeiduebd/data/csv/en?D0=CHF"
_SNB_CHF_MATURITY_COLUMN_HINTS = ("d1", "maturity", "tenor", "laufzeit")
_SNB_CHF_10Y_MATURITY_HINTS = ("10j", "10 jahre", "10-year", "10 year", "10y")
_SNB_TIMEOUT_SECONDS = 6
_SNB_RETRY_ATTEMPTS = 3
_SNB_RETRY_BASE_DELAY_SECONDS = 2
CHF_RISK_FREE_MIN = -0.02
CHF_RISK_FREE_MAX = 0.12


def _parse_snb_chf_csv(text):
    """Parses the SNB cube CSV's actual shape (BOM + semicolon-
    delimited, quoted cells, metadata lines before the real header) -
    split out of _fetch_snb_chf_once() so a test can exercise it
    directly against a recorded sample response, with no network call.
    Returns (best_date, best_rate_as_fraction, error_reason) - error_
    reason is None on success. Never raises on malformed input - every
    row that doesn't parse as a date+float pair is skipped, same
    "tolerant, skip what doesn't fit" rule as every other fetch here."""
    text = text.lstrip("﻿")  # strip the UTF-8 BOM if present
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return None, None, "no usable row found"

    def _cells(line):
        return [c.strip().strip('"') for c in line.split(";")]

    header = None
    header_idx = None
    for i, line in enumerate(lines):
        candidate = [c.strip().upper() for c in _cells(line)]
        if "DATE" in candidate and "VALUE" in candidate:
            header = candidate
            header_idx = i
            break
    if header is None:
        return None, None, f"no header row with Date+Value found (saw {len(lines)} line(s))"
    date_col = header.index("DATE")
    value_col = header.index("VALUE")

    # rendeiduebd cube (round 2 fix): the response may carry several
    # maturities at once - if the header has a column matching one of
    # _SNB_CHF_MATURITY_COLUMN_HINTS, filter rows to the 10-year tenor
    # by tolerant substring match (never a hard-coded dimension code -
    # see this section's own module comment). No such column at all
    # means the response is already maturity-specific (the pre-
    # migration cube's own shape) - nothing to filter.
    maturity_col = None
    for i, h in enumerate(header):
        if any(hint in h.lower() for hint in _SNB_CHF_MATURITY_COLUMN_HINTS):
            maturity_col = i
            break

    best_date, best_rate = None, None
    seen_maturities = set()
    for line in lines[header_idx + 1:]:
        cells = _cells(line)
        if len(cells) <= max(date_col, value_col):
            continue
        if maturity_col is not None and len(cells) > maturity_col:
            maturity_val = cells[maturity_col].strip()
            seen_maturities.add(maturity_val)
            if not any(hint in maturity_val.lower() for hint in _SNB_CHF_10Y_MATURITY_HINTS):
                continue
        date_str = cells[date_col].strip()
        try:
            raw = float(cells[value_col])
        except (TypeError, ValueError):
            continue
        if not date_str:
            continue
        if best_date is None or date_str > best_date:
            best_date, best_rate = date_str, raw / 100.0
    if best_rate is None:
        if maturity_col is not None and seen_maturities:
            return None, None, (
                "no 10-year maturity row found in rendeiduebd cube - "
                f"saw maturity values: {sorted(seen_maturities)}"
            )
        return None, None, "no usable observation found"
    return best_date, best_rate, None


def _fetch_snb_chf_once():
    """One single attempt at the SNB data-portal fetch - no retry, no
    caching, no logging (the caller does both). Returns (rate, date,
    reason, transient, response_text) - response_text is the raw body
    (or None if no response was ever received), so a failure can be
    logged with the real cause (Director's round 2 "log the exact URL
    and the first 300 characters of the response body" requirement).
    A value whose own date fails the shared staleness guard (_risk_
    free_value_is_stale()) is rejected here too - exactly the frozen-
    cube symptom this round's fix is for (see this section's own
    module comment)."""
    try:
        resp = requests.get(_SNB_CHF_URL, timeout=_SNB_TIMEOUT_SECONDS)
    except Exception as e:
        return None, None, f"{type(e).__name__}: {e}", True, None
    response_text = resp.text
    if resp.status_code != 200:
        return None, None, f"HTTP {resp.status_code}", True, response_text
    try:
        best_date, best_rate, reason = _parse_snb_chf_csv(resp.text)
    except Exception as e:
        return None, None, f"unparseable response ({type(e).__name__}: {e})", True, response_text
    if best_rate is None:
        # A missing/unrecognized header row (never seen a Date+Value
        # row at all) is treated as transient (worth retrying), same as
        # every other "unexpected shape" case in this module - a
        # genuinely empty/no-observation response (including "no 10-
        # year maturity row found") is not.
        return None, None, reason, bool(reason and "header row" in reason), response_text
    if not (CHF_RISK_FREE_MIN < best_rate < CHF_RISK_FREE_MAX):
        return None, None, "no in-band value", False, response_text
    if _risk_free_value_is_stale(best_date):
        return None, None, f"stale value (as at {best_date!r})", False, response_text
    return best_rate, best_date, None, False, response_text


_CHF_RISK_FREE_RUN_CACHE = {"value": None}


def reset_chf_risk_free_run_cache():
    """Same per-scan-run cache pattern as reset_eu_risk_free_run_
    cache() - cleared once, at the very top of nightly_scan.run_
    universe_scan(), so every CHF ticker in a universe's own scan
    shares one (rate, source) answer per run."""
    _CHF_RISK_FREE_RUN_CACHE["value"] = None


@st.cache_data(ttl=86400, show_spinner=False, max_entries=4)
def get_chf_risk_free_rate_live():
    """Best-effort live Swiss 10-year Confederation bond yield from
    the SNB data portal (see this section's own module comment for
    the exact series/UNVERIFIED-from-sandbox caveat), cached once a
    day. Returns (rate, source) - "live" or "default" (the dated,
    logged CHF_SEK_RISK_FREE_FALLBACK["CHF"] backstop via get_chf_sek_
    risk_free_rate(), used only when every retry below fails).

    Retries _fetch_snb_chf_once() up to _SNB_RETRY_ATTEMPTS times with
    exponential backoff, but ONLY on a transient (network-level)
    failure - same shape as get_eu_risk_free_rate_live() above - a
    clean response with no usable/in-band/fresh data stops immediately.
    Director's round 2 fix (16 Oct 2026): the failure (including a
    stale-value rejection) is also logged via _log_risk_free_fetch_
    failure() with the exact URL and the first 300 characters of the
    response body."""
    reason = None
    response_text = None
    for attempt in range(_SNB_RETRY_ATTEMPTS):
        rate, date_str, reason, transient, response_text = _fetch_snb_chf_once()
        if rate is not None:
            _growth_logger.warning(
                "[capm] CHF risk-free %.2f%% (SNB data portal, as at %s%s)",
                rate * 100, date_str,
                f", attempt {attempt + 1}/{_SNB_RETRY_ATTEMPTS}" if attempt else "",
            )
            return rate, "live"
        if not transient:
            break
        if attempt < _SNB_RETRY_ATTEMPTS - 1:
            delay = _SNB_RETRY_BASE_DELAY_SECONDS * (2 ** attempt)
            _growth_logger.warning(
                "[capm] CHF risk-free fetch failed (attempt %d/%d) - %s - retrying in %ds",
                attempt + 1, _SNB_RETRY_ATTEMPTS, reason, delay,
            )
            time.sleep(delay)

    _log_risk_free_fetch_failure("CHF", _SNB_CHF_URL, reason, response_text)
    _growth_logger.warning(
        "[capm] CHF risk-free live fetch failed - %s - falling back",
        reason or "unknown error",
    )
    return get_chf_sek_risk_free_rate("CHF")


def get_chf_risk_free_rate_for_run():
    """The one function every CHF ticker's own discount-rate
    resolution calls - never get_chf_risk_free_rate_live() directly.
    Same "one rate per scan run" contract as get_eu_risk_free_rate_
    for_run() above."""
    if _CHF_RISK_FREE_RUN_CACHE["value"] is None:
        _CHF_RISK_FREE_RUN_CACHE["value"] = get_chf_risk_free_rate_live()
    return _CHF_RISK_FREE_RUN_CACHE["value"]


# ---------------------------------------------------------------------
# Riksbank (SEK) - correction 2 (9 Oct 2026). api.riksbank.se's "SWEA"
# REST API (GET /swea/v1/Observations/{seriesId}?from=...&to=...),
# JSON observations. Key lookup by name (never a fixed position),
# date-based pick of the most recent observation in a rolling 30-day
# request window (the API takes an explicit from/to range, not a
# "last N" shortcut).
#
# Director's series-id fix (16 Oct 2026, verified in production logs
# 13-15 Oct): the old value, "SE0001030583", is a bond ISIN (a specific
# bond instrument identifier), not a SWEA series id - the SWEA
# Observations endpoint has no such series and returns HTTP 404 for
# it. Corrected to "SEGVB10YC" ("Swedish Government Bond, maturity 10
# years"), the Riksbank's own SWEA series id for this exact series -
# sourced from the Riksbank's own published series catalogue ("Series
# for the API", riksbank.se/en-gb/statistics/interest-rates-and-
# exchange-rates/retrieving-interest-rates-and-exchange-rates-via-api/
# series-for-the-api/, which lists it under GroupId 7 with data from 2
# Jan 1987, alongside its SEGVB2YC/5YC/7YC siblings), independently
# corroborated by a second, third-party source describing the same id
# for the same series. NOT independently confirmed with a live call
# from this sandbox - this session's own network policy blocks
# api.riksbank.se entirely (same as every other host this task's own
# live-verification step tried), so this is the best available
# researched evidence, not a live-confirmed response; the Director's
# own next nightly SEK scan is the first real confirmation.
#
# Director's round 2 fix (16 Oct 2026, verified in production logs 16
# Oct 03:39-03:45 UTC rescan): the from/to Observations endpoint 404s
# on this series id. Switched to the SWEA API's "latest value" form,
# GET /swea/v1/Observations/Latest/{seriesId} - no date range needed.
# Not independently confirmed with a live call from this sandbox (same
# network-policy block as above), so the exact response SHAPE of the
# Latest endpoint is also unconfirmed - it may return a single
# observation object rather than a list of them. _fetch_riksbank_sek_
# once() below accepts either shape tolerantly (never assumes one),
# same "don't guess the shape, parse what's there" rule as every other
# fetch in this module. If the series id itself is still the problem,
# the failure is logged with the exact URL (which embeds the id) and
# the real response body, per this round's own "log the real cause"
# requirement.
# ---------------------------------------------------------------------
_RIKSBANK_SEK_SERIES_ID = "SEGVB10YC"
_RIKSBANK_SEK_URL = f"https://api.riksbank.se/swea/v1/Observations/Latest/{_RIKSBANK_SEK_SERIES_ID}"
_RIKSBANK_TIMEOUT_SECONDS = 6
_RIKSBANK_RETRY_ATTEMPTS = 3
_RIKSBANK_RETRY_BASE_DELAY_SECONDS = 2
SEK_RISK_FREE_MIN = 0.005
SEK_RISK_FREE_MAX = 0.12


def _fetch_riksbank_sek_once():
    """One single attempt at the Riksbank SWEA "latest value" fetch -
    no retry, no caching, no logging (the caller does both). Returns
    (rate, date, reason, transient, response_text) - response_text is
    the raw body (or None if no response was ever received), so a
    failure can be logged with the real cause (Director's round 2
    requirement). The Latest endpoint's own response shape is not
    independently confirmed from this sandbox - accepts either a
    single observation object or a list of them, never assumes one
    (see this section's own module comment). A value whose own date
    fails the shared staleness guard (_risk_free_value_is_stale()) is
    rejected here too, same as "no in-band value"."""
    try:
        resp = requests.get(_RIKSBANK_SEK_URL, timeout=_RIKSBANK_TIMEOUT_SECONDS)
    except Exception as e:
        return None, None, f"{type(e).__name__}: {e}", True, None
    response_text = resp.text
    if resp.status_code != 200:
        return None, None, f"HTTP {resp.status_code}", True, response_text
    try:
        payload = resp.json()
    except Exception as e:
        return None, None, f"unparseable response ({type(e).__name__}: {e})", True, response_text
    if isinstance(payload, list):
        observations = payload
    elif isinstance(payload, dict):
        observations = [payload]
    else:
        observations = None
    if not observations:
        return None, None, "no usable row found", False, response_text
    best_date, best_rate = None, None
    for obs in observations:
        if not isinstance(obs, dict):
            continue
        date_str = str(obs.get("date") or "").strip()
        try:
            raw = float(obs.get("value"))
        except (TypeError, ValueError):
            continue
        if not date_str:
            continue
        if best_date is None or date_str > best_date:
            best_date, best_rate = date_str, raw / 100.0
    if best_rate is None:
        return None, None, "no usable observation found", False, response_text
    if not (SEK_RISK_FREE_MIN < best_rate < SEK_RISK_FREE_MAX):
        return None, None, "no in-band value", False, response_text
    if _risk_free_value_is_stale(best_date):
        return None, None, f"stale value (as at {best_date!r})", False, response_text
    return best_rate, best_date, None, False, response_text


_SEK_RISK_FREE_RUN_CACHE = {"value": None}


def reset_sek_risk_free_run_cache():
    """Same per-scan-run cache pattern as reset_chf_risk_free_run_
    cache() just above - cleared once, at the very top of nightly_
    scan.run_universe_scan(), so every SEK ticker in a universe's own
    scan shares one (rate, source) answer per run."""
    _SEK_RISK_FREE_RUN_CACHE["value"] = None


@st.cache_data(ttl=86400, show_spinner=False, max_entries=4)
def get_sek_risk_free_rate_live():
    """Best-effort live Swedish 10-year government bond yield from the
    Riksbank's own SWEA API (see this section's own module comment for
    the exact series/UNVERIFIED-from-sandbox caveat), cached once a
    day. Returns (rate, source) - "live" or "default" (the dated,
    logged CHF_SEK_RISK_FREE_FALLBACK["SEK"] backstop via get_chf_sek_
    risk_free_rate(), used only when every retry below fails).

    Retries _fetch_riksbank_sek_once() up to _RIKSBANK_RETRY_ATTEMPTS
    times with exponential backoff, but ONLY on a transient (network-
    level) failure - same shape as every other live fetch above.
    Director's round 2 fix (16 Oct 2026): the failure (including a
    stale-value rejection) is also logged via _log_risk_free_fetch_
    failure() with the exact URL and the first 300 characters of the
    response body."""
    reason = None
    response_text = None
    for attempt in range(_RIKSBANK_RETRY_ATTEMPTS):
        rate, date_str, reason, transient, response_text = _fetch_riksbank_sek_once()
        if rate is not None:
            _growth_logger.warning(
                "[capm] SEK risk-free %.2f%% (Riksbank SWEA, as at %s%s)",
                rate * 100, date_str,
                f", attempt {attempt + 1}/{_RIKSBANK_RETRY_ATTEMPTS}" if attempt else "",
            )
            return rate, "live"
        if not transient:
            break
        if attempt < _RIKSBANK_RETRY_ATTEMPTS - 1:
            delay = _RIKSBANK_RETRY_BASE_DELAY_SECONDS * (2 ** attempt)
            _growth_logger.warning(
                "[capm] SEK risk-free fetch failed (attempt %d/%d) - %s - retrying in %ds",
                attempt + 1, _RIKSBANK_RETRY_ATTEMPTS, reason, delay,
            )
            time.sleep(delay)

    _log_risk_free_fetch_failure("SEK", _RIKSBANK_SEK_URL, reason, response_text)
    _growth_logger.warning(
        "[capm] SEK risk-free live fetch failed - %s - falling back",
        reason or "unknown error",
    )
    return get_chf_sek_risk_free_rate("SEK")


def get_sek_risk_free_rate_for_run():
    """The one function every SEK ticker's own discount-rate
    resolution calls - never get_sek_risk_free_rate_live() directly.
    Same "one rate per scan run" contract as get_chf_risk_free_rate_
    for_run() just above."""
    if _SEK_RISK_FREE_RUN_CACHE["value"] is None:
        _SEK_RISK_FREE_RUN_CACHE["value"] = get_sek_risk_free_rate_live()
    return _SEK_RISK_FREE_RUN_CACHE["value"]


def resolve_discount_rate_by_market_cap(info, currency):
    """A6, owner-approved LIVE 28 Sep 2026: market-cap-tiered cost of
    equity - no beta anywhere in this formula. This IS the live
    discount-rate formula now - resolve_discount_rate() above simply
    calls this and adapts the meta shape for its existing callers.
    Returns (discount_rate, meta), meta in a shape a caller can display
    (rf_source, defaulted) plus tier_label. MIN_DISCOUNT_RATE still
    applies as a floor; there is deliberately no ceiling clamp - see
    MARKET_CAP_DISCOUNT_TIERS' own comment above.

    Uses get_au_risk_free_rate_live() for AUD (not get_risk_free_rate())
    - see that function's own docstring for its own still-unverified-
    from-a-sandbox caveat. USD keeps using get_risk_free_rate() (^TNX) -
    already a live, working source; the owner's own instruction only
    asked for AUD to stop being a hand-set constant and for "any future
    market" to eventually get its own real source, not to touch a
    currency that already has one."""
    info = info or {}
    ccy = (currency or info.get("currency") or "USD").upper()
    meta = {"rf_source": None, "defaulted": False, "tier_label": None,
            "market_cap_missing": False, "discount_floored": False}

    if ccy == "AUD":
        rf, rf_src = get_au_risk_free_rate_live()
    elif ccy == "GBP":
        # Stage 1a (3 Oct 2026, Director-directed) - see get_uk_risk_
        # free_rate_live()'s own docstring.
        rf, rf_src = get_uk_risk_free_rate_live()
    elif ccy == "CAD":
        # Stage 1a (3 Oct 2026, Director-directed) - see get_ca_risk_
        # free_rate_live()'s own docstring. Proposal 5 (8 Oct 2026):
        # routed through the per-scan-run cache, never the live fetch
        # directly, so every CAD ticker in one scan run shares one
        # answer - see get_ca_risk_free_rate_for_run()'s own docstring.
        rf, rf_src = get_ca_risk_free_rate_for_run()
    elif ccy == "JPY":
        # Stage 1 Japan (3 Oct 2026, Director-directed) - see get_jp_
        # risk_free_rate_live()'s own docstring.
        rf, rf_src = get_jp_risk_free_rate_live()
    elif ccy == "EUR":
        # Director's next round, item 2 (8 Oct 2026) - see get_eu_
        # risk_free_rate_for_run()'s own docstring. Same per-scan-run
        # cache contract as CAD.
        rf, rf_src = get_eu_risk_free_rate_for_run()
    elif ccy == "CHF":
        # Director's correction 2 (9 Oct 2026): routed through the
        # per-scan-run cache, same contract as EUR/CAD - see get_chf_
        # risk_free_rate_for_run()'s own docstring.
        rf, rf_src = get_chf_risk_free_rate_for_run()
    elif ccy == "SEK":
        # Director's correction 2 (9 Oct 2026): routed through the
        # per-scan-run cache, same contract as EUR/CAD - see get_sek_
        # risk_free_rate_for_run()'s own docstring.
        rf, rf_src = get_sek_risk_free_rate_for_run()
    # TASK 93 (Director-directed, 4 Dec 2026): NOK deliberately has NO
    # elif branch here, unlike CHF/SEK above - this task's own explicit
    # "do not guess; if unclear, stop and report" instruction applies
    # squarely to a market-level number like a 10-year NOK government
    # bond yield, and this session has no confident, citable, current
    # figure to put in a NOK_RISK_FREE_FALLBACK-style constant (unlike
    # PERPETUAL_GROWTH_BY_CCY["NOK"] above, which cites a documented
    # institutional mandate, not a market estimate). A NOK ticker falls
    # through to the `else` branch below, exactly the same honest,
    # logged "default"/estimated-inputs degradation every OTHER
    # currency already gets when ITS OWN live fetch fails - never a
    # silently wrong number, just a less precise one than a NOK-specific
    # fallback would give. Reported to the Director rather than guessed;
    # a sourced NOK 10-year yield (or a live Norges Bank fetch, same
    # shape as get_sek_risk_free_rate_live()'s own Riksbank fetch) is a
    # follow-up, same as how CHF/SEK's own live fetches were themselves
    # added on top of an initially-static fallback.
    else:
        rf, rf_src = get_risk_free_rate(ccy)
    meta["rf_source"] = rf_src
    if rf_src == "default":
        meta["defaulted"] = True

    market_cap = info.get("marketCap")
    if not market_cap or market_cap <= 0:
        meta["market_cap_missing"] = True
        # Audit fixes Commit 4 (30 Sep 2026, owner-directed): market_cap_
        # missing already meant the tier below silently defaults to the
        # micro-cap premium (the LAST/smallest tier in MARKET_CAP_
        # DISCOUNT_TIERS - see the loop just below) purely because
        # market_cap_usd falls through every real threshold at 0 - but
        # `defaulted` was never set for this case (only for a risk-free-
        # rate fallback), so nothing downstream ever knew the discount
        # rate itself rested on an assumption. Setting it here is what
        # lets the caller (fcf_valuation_engine.dcf_intrinsic_value())
        # fire the red "estimated inputs" treatment for this case too.
        meta["defaulted"] = True
        market_cap = 0
    elif ccy not in _DISCOUNT_TIER_FX_TO_USD_APPROX:
        # Director's PART 3 numbered fix-proposal round, next batch
        # (8 Oct 2026, item 1): "no silent .get(ccy, 1.0) fallback (log
        # and withhold instead)" - a missing rate used to default to
        # 1.0, silently treating a non-USD market cap as if it were
        # already in USD (a SEK 630bn company read as a USD 630bn one -
        # a mega-cap, not the ~$66B large-cap it actually is). Treated
        # exactly like the market-cap-missing case just above (same
        # `market_cap_missing`/`defaulted` flags, same micro-cap-tier
        # fallback via market_cap=0) - a withheld size premium, never a
        # silently wrong one; logged once per call so a genuinely new,
        # unmapped trading currency shows up rather than mis-sizing
        # every company that uses it.
        _growth_logger.warning(
            "[capm] resolve_discount_rate_by_market_cap: no _DISCOUNT_TIER_FX_TO_USD_"
            "APPROX rate for currency %r - withholding the market-cap-aware size "
            "premium, falling back to the micro-cap tier", ccy,
        )
        meta["market_cap_missing"] = True
        meta["defaulted"] = True
        market_cap = 0
    market_cap_usd = market_cap * _DISCOUNT_TIER_FX_TO_USD_APPROX.get(ccy, 1.0)

    # Push 2 (owner-directed, 30 Sep 2026): continuous log-linear
    # interpolation replaces the old step table - see SIZE_PREMIUM_
    # ANCHORS_USD's own comment. tier_label is now a band NAME (display
    # only, from _size_band_label()) rather than the premium's own
    # source - the premium always comes from the interpolation, never
    # from a table lookup keyed on the same threshold.
    premium = _interpolate_size_premium(market_cap_usd)
    tier_label = _size_band_label(market_cap_usd)
    meta["tier_label"] = tier_label
    meta["premium_used"] = premium
    meta["risk_free_used"] = rf
    meta["market_cap_usd"] = market_cap_usd

    rate = rf + premium
    if rate < MIN_DISCOUNT_RATE:
        meta["discount_floored"] = True
    rate = max(MIN_DISCOUNT_RATE, rate)
    return round(rate, 4), meta


def _normalize_yahoo_growth_estimate(v):
    """Growth-rewrite fix (owner-directed, 28 Sep 2026): yfinance's
    growth_estimates table has been observed returning this figure in
    BOTH shapes - a decimal fraction (0.12 meaning 12%) and a bare
    percentage number (12 meaning 12%) - depending on yfinance version/
    data source, with nothing in the table itself saying which. Handled
    explicitly here instead of trusting whichever shape happens to come
    back raw (the previous behaviour): abs(v) >= 1.5 is treated as a
    percentage-point figure and divided by 100; anything smaller is
    already a decimal fraction. 1.5 (150% growth as a RAW fraction) is
    implausible enough as a genuine analyst estimate, and immediately
    re-clamped to the market-cap growth ceiling (GROWTH_CEIL, 20% at
    most) by estimate_growth() regardless of which way a misread would
    go, that this threshold can't quietly misfire on a real high-growth
    name either way."""
    if v is None:
        return None
    return v / 100.0 if abs(v) >= 1.5 else v


# Growth-estimate-fetch resilience fix (owner-directed, 28 Sep 2026): log
# the growth_estimates DataFrame's own index labels ONCE per process (the
# first ticker that returns a real DataFrame, whichever one that is), so
# the actual "+5y"-shaped row name Yahoo returns is visible in the logs
# instead of only inferred from the matching code below. A plain module-
# level flag, not per-ticker - this is a one-time "does the +5y row
# genuinely exist in the shape this code expects" sanity check, not a
# per-fetch diagnostic (get_growth_estimates_5y's own WARNING on an
# actual failure already covers that).
_growth_estimate_labels_logged = False


def _log_growth_estimate_labels_once(df):
    """WARNING, not INFO (30 Sep 2026, owner-directed, urgent fix): this
    used to log at INFO, which is silent by default - server.py is the
    ONLY process in this app that calls logging.basicConfig(level=INFO);
    the Streamlit subprocess, where "Rescan now" actually runs, never
    configures a handler at all, so Python's default root logger level
    (WARNING) dropped every one of these records with no trace anywhere.
    That's why this line "never appeared" for the owner despite the
    growth-never-zero rewrite explicitly depending on it - not because
    the code path wasn't hit, but because nothing was listening. All
    three growth_estimates diagnostics in this module are WARNING now
    for exactly this reason."""
    global _growth_estimate_labels_logged
    if _growth_estimate_labels_logged:
        return
    _growth_estimate_labels_logged = True
    try:
        _growth_logger.warning(
            "get_growth_estimates_5y: yfinance growth_estimates index labels (first "
            "ticker seen this process): %s", [str(i) for i in df.index],
        )
    except Exception:
        pass


# Cache-safety fix (owner-reported, 28 Sep 2026): a "fetch_failed" result
# must NOT sit at the same 30-minute TTL as a genuine "ok"/"no_coverage"
# one - a transient failure (a rate limit, a still-recovering poisoned
# crumb) should be retried again soon, not treated as settled for half
# an hour. st.cache_data's ttl is fixed per DECORATED FUNCTION, not per
# RETURN VALUE, so there is no way to give one outcome a shorter TTL
# than another while still using that decorator - this uses a manual
# per-ticker memo instead, same (result, fetched_at)-tuple/manual-expiry
# pattern as fcf_valuation_engine.fx_rate()'s own _fx_cache.
_growth_estimate_cache = {}
_GROWTH_ESTIMATE_SUCCESS_TTL_SECONDS = 1800   # 30 min - "ok"/"no_coverage" (a settled data fact)
_GROWTH_ESTIMATE_FAILURE_TTL_SECONDS = 300    # 5 min - "fetch_failed" (retry soon, not settled)


def get_growth_estimates_5y(ticker):
    """
    Analyst consensus 'Next 5 Years (per annum)' EPS growth estimate for the
    stock itself (not the industry-average column), from yfinance's
    growth_estimates table.

    Returns (value, status):
        value  - a decimal rate (e.g. 0.12 for 12%, unit-normalized by
                 _normalize_yahoo_growth_estimate() above - see its own
                 docstring), or None.
        status - "ok"           - value is a genuine, positive Yahoo
                                  estimate.
                 "non_positive" - a genuine Yahoo estimate (LTG/+5y) was
                                  found, but it's <=0 - a real DATA fact
                                  (Yahoo's own analysts expect a decline
                                  or flat growth), not a failure, but not
                                  usable as a stage-1 growth signal -
                                  see estimate_growth()'s own priority-1
                                  handling. Added 30 Sep 2026, growth-
                                  never-zero rewrite.
                 "ok_1y"        - LTG/+5y matched a row but every
                                  candidate column in it was NaN (Yahoo
                                  isn't populating long-term growth for
                                  this name - confirmed real, 30 Sep 2026,
                                  from a Dow 30/RMD.AX frame dump: the LTG
                                  row existed, stockTrend matched, value
                                  was NaN), so this falls back to the
                                  SAME account's own +1y (next fiscal
                                  year), then 0y (current fiscal year)
                                  row instead - see _fetch_growth_
                                  estimates_5y_uncached()'s own fallback
                                  comment. Same tier cap and same >0 rule
                                  as "ok" (estimate_growth()'s priority-1
                                  branch only looks at the raw value, not
                                  this status), just a shorter-horizon
                                  Yahoo figure - kept distinct so the
                                  label can honestly read "Yahoo analyst
                                  (next year)" rather than implying a
                                  genuine 5-year LTG figure was found.
                 "no_coverage"  - the fetch itself succeeded, but Yahoo
                                  has no LTG/+5y (or +1y/0y fallback)
                                  analyst estimate for this name (or the
                                  table isn't shaped as expected) - a
                                  real DATA fact, not a failure.
                 "fetch_failed" - the fetch raised (network error, rate
                                  limit, a poisoned yfinance crumb - see
                                  nightly_scan.py's own module comment
                                  above _YF_RETRY_ATTEMPTS) even after
                                  retrying - Yahoo's actual coverage for
                                  this name is UNKNOWN, not "no
                                  coverage". Callers that fall back to
                                  historical growth on a None value
                                  should show this distinction rather
                                  than silently implying "Yahoo has
                                  nothing on this stock" when the truth
                                  is "we couldn't ask Yahoo" - see
                                  fcf_valuation_engine.dcf_intrinsic_
                                  value()'s meta["yahoo_estimate_status"].

    Growth-estimate-fetch resilience fix (owner-directed, 28 Sep 2026):
    this used to be a bare try/except with no retry, so ANY transient
    failure (or a process-wide poisoned crumb caused by a COMPLETELY
    different ticker's fetch elsewhere in the app) silently and
    permanently (until this cache entry expired) fell back to "no
    coverage" - materially different from today's growth-rewrite
    behaviour (0d7ee0b/cc06b75), where Yahoo's estimate, when available,
    is now the SOLE determinant of growth rather than one input blended
    with history. Reuses nightly_scan.py's own _yf_call_with_retry()/
    _reset_poisoned_yf_crumb() (imported lazily - see get_risk_free_
    rate()'s own docstring for why a module-level import would be
    circular here) rather than a third copy of the same retry logic.

    Cached per-ticker, with a two-tier TTL - see _growth_estimate_cache's
    own comment just above for why a manual memo instead of the usual
    @st.cache_data(ttl=1800) every other per-ticker feed in this app
    uses: 30 minutes for a genuine "ok"/"no_coverage" result, only 5 for
    "fetch_failed" (so a transient failure self-heals within one page
    view or two, rather than pinning a stock to the history fallback for
    the same half hour a real data fact would earn).
    """
    cached = _growth_estimate_cache.get(ticker)
    if cached is not None:
        cached_value, cached_status, fetched_at = cached
        ttl = (
            _GROWTH_ESTIMATE_FAILURE_TTL_SECONDS if cached_status == "fetch_failed"
            else _GROWTH_ESTIMATE_SUCCESS_TTL_SECONDS
        )
        if time.time() - fetched_at < ttl:
            return cached_value, cached_status

    value, status = _fetch_growth_estimates_5y_uncached(ticker)
    _growth_estimate_cache[ticker] = (value, status, time.time())
    return value, status


def _row_value(row, columns):
    """First non-NaN value found across `columns` (in priority order) in
    a growth_estimates row, or None."""
    for col in columns:
        if col in row.index:
            v = row[col]
            if v is not None and v == v:   # not NaN
                return float(v)
    return None


# Growth-never-zero rewrite (owner-directed, 30 Sep 2026): Yahoo has
# switched the "Next 5 Years (per annum)" row's own label from "+5y"/"5y"
# to "LTG" (Long-Term Growth) - confirmed live 29 Sep 2026 (the module's
# own _log_growth_estimate_labels_once() logged the new index shape:
# ['0q','+1q','0y','+1y','LTG']). estimate_growth() and every nightly
# scan since then read NOTHING here (every universe logged "growth
# source - Yahoo 5y 0"), silently falling through to history/reported/
# default for every ticker. LTG is now tried FIRST (Yahoo's own current
# label for this exact metric); the old +5y/5y/5year labels are kept as
# a fallback in case Yahoo reverts or a different account/version still
# serves the old shape.
_LTG_LABEL_KEY = "ltg"
_FIVE_YEAR_LABEL_SUBSTR = "5year"
_FIVE_YEAR_LABEL_EXACT = ("+5y", "5y")

# LTG-fallback fix (owner-directed, 30 Sep 2026, from a Dow 30 rescan's
# RMD.AX frame dump at 09:25 UTC): confirmed NOT a parse bug - the LTG
# row exists, stockTrend is the correctly-matched column, but Yahoo
# itself returned NaN for that ticker's own long-term-growth figure
# (only indexTrend, the benchmark column, had a value). Rather than
# falling all the way through to history/reported/default (estimate_
# growth()'s priorities 2-4) whenever this happens, _fetch_growth_
# estimates_5y_uncached() below now tries this SAME account's own
# shorter-horizon analyst rows next - "+1y" (next fiscal year) first,
# then "0y" (current fiscal year) - in that priority order.
_ONE_YEAR_LABEL_EXACT = ("+1y", "0y")

# Column lookup: "stockTrend" added (30 Sep 2026) alongside the existing
# "Stock Trend" - a camelCase variant seen on some yfinance versions/
# data sources; tried before the positional df.columns[0] fallback so a
# genuinely-present, correctly-named column always wins over "whichever
# column happens to be first".
_GROWTH_ESTIMATE_VALUE_COLUMNS = ("stock", "Stock", "Stock Trend", "stockTrend")

_growth_estimate_raw_value_logged = False


def _log_growth_estimate_raw_value_once(label, raw_value):
    """One-time (per process) log of the ACTUAL raw value found for the
    first ticker that returns a usable LTG/+5y figure - unlike _log_
    growth_estimate_labels_once() (which only logs the row LABELS), this
    is what lets the owner confirm on the next real nightly run whether
    Yahoo's LTG value is a decimal fraction (0.103) or a percent number
    (10.3) - see estimate_growth() 1.1's own instruction: this sandbox
    has no network access to run that live verification script itself,
    so this log line is the mechanism that surfaces the real answer on
    the next production nightly scan instead.

    WARNING, not INFO (30 Sep 2026, owner-directed, urgent fix) - same
    reason as _log_growth_estimate_labels_once()'s own docstring: INFO
    is silently dropped outside server.py's own process, which is why
    this "never appeared" despite the underlying fetch code running
    fine."""
    global _growth_estimate_raw_value_logged
    if _growth_estimate_raw_value_logged:
        return
    _growth_estimate_raw_value_logged = True
    try:
        _growth_logger.warning(
            "get_growth_estimates_5y: raw value for label %r (first ticker seen this "
            "process): %r - confirms live LTG units (see estimate_growth() 1.1's own "
            "verification note)", label, raw_value,
        )
    except Exception:
        pass


def _infer_yahoo_growth_scale(df, columns):
    """Frame-level percent-vs-decimal scale decision (owner-directed, 30
    Sep 2026) - replaces the old PER-VALUE abs(v)>=1.5 heuristic
    (_normalize_yahoo_growth_estimate() below) for the three metrics most
    likely to sit in the SAME growth_estimates row/table as LTG: 0y, +1y,
    LTG itself. A per-value threshold can misclassify one genuinely low-
    single-digit growth figure (e.g. LTG=1.2, ambiguous on its own)
    even when its sibling metrics in the SAME table are unambiguously in
    percent units (e.g. +1y=8.4) - this looks at all three together and
    applies ONE scale decision to the whole table: if ANY of them has
    abs(value) >= 1.5, the table is in percent units (divide by 100);
    otherwise it's already a decimal fraction. Returns 100.0 (percent) or
    1.0 (decimal), or None if none of the three rows exist at all (the
    caller then falls back to the old per-value heuristic on whichever
    single value it did find)."""
    for key in ("0y", "+1y", _LTG_LABEL_KEY):
        for lbl in df.index:
            if str(lbl).lower().replace(" ", "") == key:
                v = _row_value(df.loc[lbl], columns)
                if v is not None and abs(v) >= 1.5:
                    return 100.0
    return None


_growth_estimate_raw_frame_logged = False


def _log_growth_estimate_raw_frame_once(ticker, df, ltg_labels, five_year_labels, scale, value, status):
    """One-time (per process) FULL dump of the growth_estimates frame for
    the first ticker fetched this process, plus the complete parse
    outcome - added 30 Sep 2026 (owner-directed, urgent) after a Dow 30
    rescan logged "growth source - Yahoo 5y 0" identical to the pre-fix
    29 Sep behaviour, AND neither of the two existing narrower
    diagnostics (_log_growth_estimate_labels_once/_log_growth_estimate_
    raw_value_once) appeared in the logs at all - both were INFO-level,
    silently dropped by the Streamlit subprocess's unconfigured root
    logger (see either of those functions' own docstrings for the full
    story; both are WARNING now for the same reason this one is).
    Deliberately NOT guessing at a fix beyond that logging-level bug
    until this dump shows the actual frame shape Yahoo is serving in
    production - logs repr(df) (the full frame, not just the labels),
    dtypes, columns and index together with what the parse loop below
    actually matched/inferred/returned, so the next real rescan's logs
    are enough on their own to diagnose whatever the real problem is
    (wrong column names, an unexpected frame shape, a still-poisoned
    crumb serving stale/empty data, etc.) without another round trip."""
    global _growth_estimate_raw_frame_logged
    if _growth_estimate_raw_frame_logged:
        return
    _growth_estimate_raw_frame_logged = True
    try:
        _growth_logger.warning(
            "get_growth_estimates_5y(%s): RAW FRAME DUMP (first ticker seen this "
            "process) - repr=%r dtypes=%r columns=%r index=%r || parse outcome: "
            "ltg_labels=%r five_year_labels=%r scale=%r value=%r status=%r",
            ticker, df,
            dict(df.dtypes) if hasattr(df, "dtypes") else None,
            list(df.columns) if hasattr(df, "columns") else None,
            [str(i) for i in df.index] if hasattr(df, "index") else None,
            ltg_labels, five_year_labels, scale, value, status,
        )
    except Exception:
        pass


_growth_estimate_null_row_logged = False


def _log_growth_estimate_null_row_once(ticker, label, row):
    """One-time PER UNIVERSE (changed from per-process 30 Sep 2026,
    LTG-fallback fix, owner-directed) WARNING when a matched label
    (LTG/+5y/...) has NO usable value across every candidate column in
    _GROWTH_ESTIMATE_VALUE_COLUMNS - added 30 Sep 2026 (owner-directed,
    urgent). If Yahoo's row label matching is fine but every candidate
    column name is wrong/missing for the shape this account's yfinance
    is actually serving (or, as confirmed live by the RMD.AX frame dump,
    Yahoo genuinely isn't populating the figure for that name), this is
    the ONLY diagnostic that shows that - the raw-value diagnostic never
    fires in that case, since _row_value() returned None and the loop
    just moves on to the next candidate label with no trace otherwise.
    Always includes the ticker (the %s below), so a universe-level log
    still identifies which name tripped it.

    Was a plain per-process once-flag (fired for at most one ticker in
    the entire process's lifetime, silently going quiet for every
    universe scanned after whichever one hit it first). nightly_scan.
    run_universe_scan() now calls reset_growth_null_row_log() once at
    the start of each universe's own scan, so this fires again for the
    first ticker in EACH universe that needs it - real per-universe
    coverage visibility instead of a single process-wide sample."""
    global _growth_estimate_null_row_logged
    if _growth_estimate_null_row_logged:
        return
    _growth_estimate_null_row_logged = True
    try:
        _growth_logger.warning(
            "get_growth_estimates_5y(%s): matched label %r but _row_value() found no "
            "usable value across columns %r - row repr: %r",
            ticker, label, _GROWTH_ESTIMATE_VALUE_COLUMNS, row,
        )
    except Exception:
        pass


def reset_growth_null_row_log():
    """Reset the per-universe 'matched label but NaN' one-time diagnostic
    (see _log_growth_estimate_null_row_once's own docstring) - called by
    nightly_scan.run_universe_scan() once at the start of each universe's
    own scan (LTG-fallback fix, owner-directed, 30 Sep 2026), so it fires
    at most once per universe instead of once per process."""
    global _growth_estimate_null_row_logged
    _growth_estimate_null_row_logged = False


def _fetch_growth_estimates_5y_uncached(ticker):
    """The actual yfinance fetch + retry + parsing for get_growth_
    estimates_5y() above - split out so that function's own docstring
    stays the one place callers read, and so this can be called on
    every cache miss without duplicating the memo logic inline."""
    import nightly_scan

    _last_exc = [None]

    def _fetch():
        try:
            return yf.Ticker(ticker).growth_estimates
        except Exception as e:
            _last_exc[0] = e
            raise

    df = nightly_scan._yf_call_with_retry(
        _fetch, log=lambda msg: None, ticker=ticker, label="growth_estimates_5y",
    )
    # df is None either because EVERY retry attempt raised (a genuine
    # fetch failure - _last_exc[0] is set, since _fetch() always records
    # it before re-raising) or because some attempt cleanly returned None
    # with no exception at all (_last_exc[0] stays None - a real "Yahoo
    # returned nothing" case). A non-None df here means SOME attempt
    # succeeded, even if an EARLIER one raised (and left a stale
    # _last_exc[0] behind) - that's a genuine "ok"/"no_coverage" case,
    # not a failure, so this checks df first rather than _last_exc[0].
    if df is None:
        if _last_exc[0] is not None:
            _growth_logger.warning(
                "get_growth_estimates_5y(%s): fetch failed after retries - %s: %s",
                ticker, type(_last_exc[0]).__name__, _last_exc[0],
            )
            return None, "fetch_failed"
        return None, "no_coverage"
    if getattr(df, "empty", True):
        _log_growth_estimate_raw_frame_once(ticker, df, [], [], None, None, "no_coverage")
        return None, "no_coverage"

    _log_growth_estimate_labels_once(df)

    try:
        labels = [str(i) for i in df.index]
        # Priority: LTG first (Yahoo's current label), then +5y/5y/5year
        # (the old shape). Collect ALL matching labels in each tier -
        # iterate every candidate rather than stopping at the first
        # label MATCH regardless of whether it had a usable value (the
        # OLD code's unconditional `break` after the first match: a
        # label that matched but whose row was all-NaN silently returned
        # "no_coverage" instead of trying the next candidate).
        ltg_labels = [lbl for lbl in labels if lbl.lower().replace(" ", "") == _LTG_LABEL_KEY]
        five_year_labels = [
            lbl for lbl in labels
            if _FIVE_YEAR_LABEL_SUBSTR in lbl.lower().replace(" ", "")
            or lbl.lower().replace(" ", "") in _FIVE_YEAR_LABEL_EXACT
        ]
        scale = _infer_yahoo_growth_scale(df, _GROWTH_ESTIMATE_VALUE_COLUMNS)
        result = None
        for lbl in ltg_labels + five_year_labels:
            v = _row_value(df.loc[lbl], _GROWTH_ESTIMATE_VALUE_COLUMNS)
            if v is None:
                _log_growth_estimate_null_row_once(ticker, lbl, df.loc[lbl])
                continue
            _log_growth_estimate_raw_value_once(lbl, v)
            normalized = (v / scale) if scale is not None else _normalize_yahoo_growth_estimate(v)
            # Growth-never-zero rewrite (30 Sep 2026): a real value that's
            # <=0 is a genuine DATA FACT (Yahoo's own analysts expect a
            # decline or flat growth), not a fetch problem - distinct
            # from "no_coverage" (nothing found at all). estimate_
            # growth()'s own priority 1 falls through to the next source
            # on a non-positive value, same as it always has for a plain
            # None - this status just tells the CALLER (and the nightly
            # summary line / Deep Dive caption) WHY it fell through.
            result = (normalized, "ok" if normalized > 0 else "non_positive")
            break

        # LTG fallback (owner-directed, 30 Sep 2026, from the RMD.AX
        # 09:25 UTC frame dump - see _ONE_YEAR_LABEL_EXACT's own comment
        # above). Only tried when an LTG/+5y label genuinely MATCHED
        # (ltg_labels or five_year_labels non-empty) but every one of
        # those rows was NaN across every candidate column (result is
        # still None) - the exact RMD.AX shape: the label exists, the
        # column is right, the value just isn't populated. Deliberately
        # NOT tried when NEITHER label ever matched at all (both empty) -
        # that's a genuinely different case ("Yahoo doesn't cover a 5y
        # estimate for this name at all", pre-existing "no_coverage"
        # behaviour, unchanged by this fix - see test_growth_estimate_
        # fetch_resilience.py's own "no_five_year_row_is_no_coverage"
        # check, which a broader trigger here would have silently
        # broken). A genuine non-positive LTG/+5y value already broke
        # out of the loop above as real, confirmed data - this fallback
        # never overrides that either, it only covers "Yahoo matched the
        # label but left it empty".
        if result is None and (ltg_labels or five_year_labels):
            one_year_labels = sorted(
                (lbl for lbl in labels if lbl.lower().replace(" ", "") in _ONE_YEAR_LABEL_EXACT),
                key=lambda lbl: _ONE_YEAR_LABEL_EXACT.index(lbl.lower().replace(" ", "")),
            )
            for lbl in one_year_labels:
                v = _row_value(df.loc[lbl], _GROWTH_ESTIMATE_VALUE_COLUMNS)
                if v is None:
                    continue
                normalized = (v / scale) if scale is not None else _normalize_yahoo_growth_estimate(v)
                # Same >0 rule as the LTG/+5y tier - a non-positive +1y/0y
                # figure isn't a usable stage-1 growth signal either, so
                # keep trying the next fallback label rather than
                # accepting it.
                if normalized > 0:
                    result = (normalized, "ok_1y")
                    break

        _log_growth_estimate_raw_frame_once(
            ticker, df, ltg_labels, five_year_labels, scale,
            result[0] if result else None, result[1] if result else "no_coverage",
        )
        if result is not None:
            return result
    except Exception:
        pass
    return None, "no_coverage"
