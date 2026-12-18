"""
auto_compounder_engine.py

Computes the Rational Compounder Research page's six DATA sections
(Fundamentals, Value vs Book, Retained Earnings, Earnings Trends, Cost of
Capital, Fair Value) LIVE, for any ticker, from fundamentals_data.py's
statement/price/dividend bundle - so the Deep Dive page's "Compounder View
(auto)" section can show the same kind of research compounder_data.json
gives the hand-covered tickers, for every other ticker on the site.

"Company Potential" (the author's own written judgment) is NOT computed
here - there is no live-data equivalent of a personal investment
thesis, and the spec this module was built from explicitly excludes it.

build_sections(ticker) -> {
    "Fundamentals": {"metrics": [...], "price_history": {ticker: {...}},
                      "share_price_growth": {ticker: {...}}},
    "Value vs Book": {"metrics": [...], "iv_bv_bar": {ticker: {...}},
                       "iv_bv_series": {ticker: {...}},
                       "iv_bv_vs_price": {ticker: {...}},
                       "fcf_growth": {ticker: {...}},
                       "book_value_growth": {ticker: {...}}},
    "Retained Earnings": {"metrics": [...], "value_created": {ticker: {...}}},
    "Earnings Trends": {"metrics": [...], "series": {ticker: {...}},
                         "pe_ratio_refs": {ticker: {...}}},
    "Cost of Capital": {"metrics": [...], "wacc_roic_series": {ticker: {...}}},
    "Fair Value": {"metrics": [], "valuation_methods": {ticker: {...}},
                    "valuation_inputs": {ticker: {...}}},
    "_meta": {"generated_at", "statement_years", "source", "flags",
              "engine_version"},
}

Each top-level section dict is shaped EXACTLY like the corresponding
section in compounder_data.json (see build_compounder_data.py) so
compounder_ui.render_section() renders it with zero changes - the whole
point of this module is that its output is indistinguishable, structurally,
from a slice of the hand-built workbook data. ("Fair Value"'s "metrics" is
always [] because compounder_ui.render_section() never reads it for that
section either - see that module.)

Every metric is looked up by LABEL against the live compounder_data.json
for its threshold bands and comment text (never invented) - a metric whose
label isn't in the hand-built workbook renders as a plain (uncoloured)
number with a short neutral definition instead. Every metric computation
is isolated (one bad input can drop that one metric, never the section),
and any value that rests on an assumption/estimate/fallback is marked
"flagged" so compounder_ui.band_gauge() shows it in red with a red asterisk
on its label, the same convention every other estimated figure on this
site already uses.

Cost of equity comes from the site's own capm_engine (unmodified); the DCF
comes from the site's own fcf_valuation_engine (unmodified) - per the
ground rule that existing scoring engines are never touched, only called.

Cached as JSON on the persisted volume (auto_cv_sections/<ticker>.json,
24h TTL) - the whole return value is plain JSON-safe data, no DataFrames.

FORMULA SOURCE (2025 revision): every formula in this module below the
"decoded from the workbook" comments was transcribed directly from the real
Excel cells of Andrew's source workbook ("Shares - Invested and
Investigation" - sheets Valuation, IV2BV, Dividend Ratio, Earnings
Analysis, Cost of Capital Analysis, Stock Analysis), not reverse-engineered
or guessed. Where a formula still has no decoded workbook source (e.g. some
edge-case fallbacks), it remains a documented best-effort reconstruction
and is flagged accordingly.
"""

import datetime
import glob
import hashlib
import json
import math
import os
import re
import tempfile
import time

from dateutil.relativedelta import relativedelta

import build_compounder_data
import capm_engine
import currency_format
import fcf_valuation_engine
import financials_classifier
import fundamentals_data
import resolver_engine
import share_class_engine

_CACHE_DIR_NAME = "auto_cv_sections"
_CACHE_TTL_SECONDS = 24 * 3600

# Bumped whenever a formula in this module changes - a cached section whose
# "_meta.engine_version" doesn't match is treated as expired, so a formula
# fix doesn't sit invisible behind a stale 24h cache entry (or worse, a
# stale Railway Volume file from before a redeploy).
#
# Also bumped for the [NETINCOME-DEBUG] diagnostic print added to
# _build_fundamentals (commit c93dae2): that commit deliberately did NOT
# bump this, reasoned as "ships in the same deploy as the 31->32 bump, so
# HEI's cache is already fresh under 32" - wrong. HEI's Fundamentals had
# ALREADY been computed and cached under version 32 during this session's
# own earlier verification (legend-star/dyn-relabel checks), on the same
# persistent Railway Volume this cache lives on (build_sections()'s
# _read_cache, not an in-memory st.cache_data - a redeploy does NOT clear
# it). So the very next HEI page load hit that warm cache and returned
# straight from _read_cache() without ever calling _build_fundamentals()
# again - the print never ran, [NETINCOME-DEBUG] never appeared in the
# logs, and nothing on the page changed, exactly matching Andrew's "still
# the same, none of the updates went through". Any change meant to
# observably re-run this module's builders - a real formula fix or a
# diagnostic print - needs its own version bump, no exceptions.
# 39->40 (2026-08-30): Capital Intensity Ratio's top band split in two
# (0.40x-1.00x "Capital-heavy" / 1.00x+ "Very capital-heavy") - see that
# metric's own comment in _build_fundamentals for why.
# 40->41 (Commit O, 2026-09-21): _build_fundamentals/_build_cost_of_capital
# now read operating income through ebit_ttm()/ebit_series() instead of a
# raw statement-row lookup - see those functions' own comments. Output is
# unchanged while EBIT_FROM_PRETAX is unset (the default), but the
# version bump exists so that flipping the switch on later invalidates
# this cache immediately rather than waiting up to 24h for a stale entry
# to expire.
# 41->42 (A6/growth-rewrite, 28 Sep 2026, owner-directed): A6 market-cap
# discount tiers went live (beta/CAPM removed), growth selection was
# rewritten (Yahoo-alone, new history formula), and the Fair Value tab's
# DCF row switched to the SAME canonical resolver_engine.resolve_
# intrinsic_value() value Deep Dive/Scanner/Top 100 use - see fcf_
# valuation_engine.py and resolver_engine.py for the formulas themselves.
# 42->43 (growth-path option E, 28 Sep 2026, owner-directed follow-up):
# years 6-10 of the growth path now fade toward a market-cap-tiered END
# RATE (floored at the currency perpetual rate via max()), not straight to
# the perpetual rate itself - see fcf_valuation_engine.growth_end_rate_
# for()/dcf_intrinsic_value()'s stage-1 loop. Terminal value still uses
# the perpetual rate, unchanged.
# 43->44 (cache-safety fix, 28 Sep 2026, owner-reported): the growth-
# estimate-fetch resilience fix (4a1a000) changed fcf_valuation_engine.py/
# capm_engine.py/resolver_engine.py WITHOUT bumping this constant - the
# exact "easy to forget" failure this comment already warned about,
# confirmed live: the Fair Value tab kept serving a pre-fix ADP result
# from the disk cache for hours after that deploy. See VALUATION_SOURCE_
# HASH just below for the structural fix (this bump is the immediate,
# belt-and-suspenders one - the hash alone would already have caught
# this specific incident, since it changes on ANY edit to those three
# files, bump or no bump).
# 44->45 (bad-data outlier guards, 28 Sep 2026, owner-directed, TOYO false
# positive): three guards in fcf_valuation_engine.py/resolver_engine.py -
# (1) REPORTED_GROWTH_CAP holds the "info" (single-period reported
# earningsGrowth/revenueGrowth) growth fallback to 8% regardless of
# market-cap tier; (2) normalized_base_and_series() subtracts the midpoint
# of (latest capex, average capex) from latest OCF, instead of the
# average, when latest capex is more than 1.5x average - recorded as
# meta["capex_basis"]; (3) resolver_engine.dcf_looks_unreliable() is a
# DISPLAY-ONLY sanity flag when intrinsic value exceeds 3x current price -
# never feeds Top 100 selection/scoring. VALUATION_SOURCE_HASH already
# invalidates the disk cache automatically (fcf_valuation_engine.py and
# resolver_engine.py both changed), same belt-and-suspenders bump as
# 43->44.
# 45->46 (growth-never-zero rewrite, 30 Sep 2026, owner-directed): Yahoo's
# growth_estimates table now reads the "LTG" row label (Yahoo dropped
# "+5y"/"5y" around late Sep 2026) as well as the old labels, and no
# longer stops at the first-seen label (the old unconditional break()
# silently dropped a valid fallback when the first match was NaN).
# estimate_growth() (fcf_valuation_engine.py) never returns a flat 0%/
# DEFAULT_GROWTH any more - REPORTED_GROWTH_CAP_FRACTION/HISTORY_
# VOLATILE_CAP_FRACTION (both 0.5, tier-relative) replace the old flat
# REPORTED_GROWTH_CAP=8%, and the absolute floor is now this stock's own
# tiered end_rate instead of a flat DEFAULT_GROWTH=5%. New yahoo_
# estimate_status "non_positive" and growth_source "history_volatile"
# values, plus new meta keys growth_raw/fcf_reason, threaded through
# fcf_valuation_engine.py/capm_engine.py/resolver_engine.py - all three
# already covered by VALUATION_SOURCE_HASH below (belt-and-suspenders
# bump, same as 43->44/44->45). app.py's/this file's own growth-source
# label dicts and yahoo-status-suffix captions were relabelled to match -
# not covered by VALUATION_SOURCE_HASH (labels only, no valuation-hash
# impact), which is acceptable per this task's own spec.
# 46->47 (audit fixes Commit 4, 30 Sep 2026, owner-directed): dual-class
# share-count ratio ceiling + corroboration (share_class_engine.py),
# the capex midpoint-vs-median consistency fix and missing-marketCap
# defaulted flag (fcf_valuation_engine.py/capm_engine.py, already
# covered by VALUATION_SOURCE_HASH) - but share_class_engine.py itself
# was NOT in that hash's own file list despite directly changing every
# per-share figure this module computes via _whole_company_shares()
# (BVPS, the Equity Method 10y, the IV/BV series, the WACC equity
# weight) - added below, closing that gap. Belt-and-suspenders bump,
# same reasoning as every prior ENGINE_VERSION bump above.
# 47->48 (Step 1d, 30 Sep 2026, owner-directed): the governed next-
# year-analyst growth tier (fcf_valuation_engine.estimate_growth()'s
# new "analyst_1y" source/"Cap1y" governor, capm_engine's own "ok_1y"
# status threaded in as a new parameter) directly changes the DCF
# growth rate for every ticker whose Yahoo coverage is a next-year (not
# 5-year) analyst figure - both fcf_valuation_engine.py and capm_
# engine.py are already covered by VALUATION_SOURCE_HASH below (no new
# file needed in that hash's own list this time). Belt-and-suspenders
# bump, same reasoning as every prior ENGINE_VERSION bump above.
# 48->49 (Step 4, 30 Sep 2026, owner-directed, KO fix): FCF one-off
# normalisation (fcf_valuation_engine.normalized_base_and_series()'s new
# income_df-driven distorted-year detection/EBITDA bridge) changes the
# DCF's base free cash flow - and therefore the intrinsic value - for
# any ticker whose cached fundamentals bundle has a warm income
# statement AND shows a genuine one-off cash distortion in the last 5
# years. fcf_valuation_engine.py is already covered by VALUATION_
# SOURCE_HASH below. Belt-and-suspenders bump, same reasoning as every
# prior ENGINE_VERSION bump above.
# 49->50 (owner decision, 30 Sep 2026 20:55 AEST): the Cap1y governor/
# fractional cap/history-corroboration branch the 47->48 bump added for
# the next-year-analyst tier ("analyst_1y") is REMOVED - that tier is
# now governed by the plain market-cap tier ceiling alone, same as a
# genuine LTG value (the owner's own reasoning: the tier ceiling is
# already the safety limit built for exactly this; a second per-source
# cap under it added a rule without adding safety). Directly changes
# the DCF growth rate for every ticker whose Yahoo coverage is a next-
# year analyst figure that the old Cap1y cap would have bound tighter
# than the plain ceiling. fcf_valuation_engine.py is already covered by
# VALUATION_SOURCE_HASH below. Belt-and-suspenders bump, same reasoning
# as every prior ENGINE_VERSION bump above.
# 50->51 (Push 2, owner-directed, 30 Sep 2026): capm_engine.py's market-
# cap discount-rate premium is now a continuous log-linear interpolation
# (SIZE_PREMIUM_ANCHORS_USD) instead of a 5-tier step table - directly
# changes the discount rate (and therefore every DCF intrinsic value)
# for any company NOT sitting exactly on one of the five old tier
# thresholds. Also adds WARNING-level live/fallback logging for both
# risk-free sources and a US$300M split to fcf_valuation_engine.py's
# growth ceiling/end-rate tables (labels only, same numeric values on
# both sides of the new split). capm_engine.py and fcf_valuation_
# engine.py are already covered by VALUATION_SOURCE_HASH below - belt-
# and-suspenders bump, same reasoning as every prior ENGINE_VERSION
# bump above.
# 51->52 (Push 3, owner-directed, 30 Sep 2026): earnings one-off
# normalisation - the EPS-side twin of Step 4's FCF mechanism. PE
# Trailing now multiplies a NORMALISED EPS (median of the last 5 clean
# fiscal years, one-off years excluded via _normalized_eps(), reusing
# fcf_valuation_engine's own retrofitted distorted-year detection)
# instead of raw trailing EPS; PE Forward now prefers Yahoo's own
# analyst forward EPS estimate over trailing-EPS-compounded-at-g_earn,
# and falls back to the SAME normalised EPS rather than the raw figure;
# the Rational Compounder/Equity 10y method's net_income input is
# likewise swapped for the normalised-EPS-derived figure. Any method
# whose EPS input is <=0 after normalisation is withheld entirely
# ("negative_earnings"/"no_analyst_forecast" reason) rather than
# producing a nonsense negative "intrinsic value" - directly changes
# PE Trailing/PE Forward/Equity 10y for every ticker with a genuine
# one-off EPS distortion in its last 5 fiscal years (the CSL live
# symptom: PE Trailing -$182.58, Rational Compounder -$42.28, four-
# method average -$21.99, PE Forward missing entirely - all from one
# write-down year). fcf_valuation_engine.py's own retrofitted _oneoff_
# metric_series()/_detect_distorted_years() (Push 3 point 7, the same
# stability-signal fix applied to the already-shipped FCF mechanism)
# is already covered by VALUATION_SOURCE_HASH below. Belt-and-
# suspenders bump, same reasoning as every prior ENGINE_VERSION bump
# above.
# 52->53 (owner-directed, 2 Oct 2026, VERSION A): financials-mode DCF -
# a bank/insurer's DCF now runs on net income instead of OCF-minus-
# capex (financials_classifier.is_financials(), fcf_valuation_engine's
# new _financials_base_and_series()/normalized_base_and_series()
# dispatcher) - directly changes every financial's "dcf" row/Margin of
# Safety/Value Score at the next nightly (the KNSL live case: OCF-based
# DCF ~US$930/share vs net-income-based ~US$378/share, in line with
# PE Forward/PE Trailing/Rational Compounder's own US$340-410 cluster).
# fcf_valuation_engine.py's own change is covered by VALUATION_SOURCE_
# HASH below; belt-and-suspenders bump, same reasoning as every prior
# ENGINE_VERSION bump above.
# 53->54 (Director-directed, owner-approved, 22 Nov 2026, TASK 74/75):
# _avg_pe_3pt -> _avg_pe_4pt (PE Ratio Average now TTM + last 3 FY P/Es,
# matching the workbook's own AU = AVERAGE(AQ:AT), not the previous
# TTM + last 2 FY) directly changes "PE Ratio Average" and PE Trailing's
# Fair Value method for every ticker - NOT covered by VALUATION_SOURCE_
# HASH (that hash only covers fcf_valuation_engine.py/capm_engine.py/
# resolver_engine.py/share_class_engine.py, never this file itself).
# Also: _iv_bv_series() now returns a new "prices" key (per-year price
# for the new "IV/BV vs Share Price, indexed" chart) - a cached section
# written before this bump never has that key, so the chart would
# silently show no price line for an already-cached ticker without this
# bump. No mass refresh - every page simply recomputes, and re-caches
# under the new version, the next time it's viewed.
# 54->55 (Director-directed, owner-approved, 23 Nov 2026, TASK 76):
# _iv_bv_series()'s TASK 75 "prices" field is gone (superseded, see its
# own docstring); _build_value_vs_book() now carries a new "iv_bv_vs_
# price" key instead (_iv_bv_vs_price_periods() - reporting-period-
# averaged prices + each fiscal year's own end date, Auto pages only).
# A section cached before this bump has neither the old "prices" field
# nor the new "iv_bv_vs_price" key, so the new chart would silently not
# render for an already-cached ticker without this bump (compounder_ui.
# _cp_iv_bv_vs_price_chart() reads the new key only - no crash either
# way, just quietly stale for up to 24h). No mass refresh - every page
# simply recomputes, and re-caches under the new version, next viewed.
# 55->56 (Director-directed, owner-approved, 23 Nov 2026, TASK 76a
# URGENT HOTFIX, live crash since deploy 36e7d19c/commit 089b2a7): TASK
# 76's own "iv_bv_vs_price" key held raw datetime.date objects in fy_
# points[].date/periods[].start/.end, which _write_cache() below can't
# json.dump() - every uncached Auto Deep Dive view crashed with
# "TypeError: Object of type date is not JSON serializable" until this
# fix. _iv_bv_vs_price_periods() now returns ISO "YYYY-MM-DD" strings
# there instead (see its own docstring) - this bump forces any half-
# built/crashed-before-write cache state to be recomputed rather than
# ever served, same reasoning as every prior ENGINE_VERSION bump above.
# 56->57 (Director-directed, 4 Dec 2026, TASK 94/94a EPS resolver never
# bumped): TASK 94 (EPS resolver for Yahoo's missing Basic/Diluted EPS
# rows + ADR guard) and TASK 94a (propagate the estimated/basis-mismatch
# flag beyond TTM) both changed this module's own output shape -
# _eps_ttm()/_eps_series_estimated()/_build_earnings_trends()/_build_
# retained_earnings()'s values, flags and new "estimated" series keys -
# without bumping ENGINE_VERSION, so the 24h persistent-volume auto_cv_
# sections cache kept serving pre-TASK-94 (TTM-only) pages for already-
# cached tickers (owner saw WMS unchanged after both tasks shipped).
# Rule going forward: any output change to this file bumps ENGINE_
# VERSION, same as every prior bump above.
# 57->58 (Director-directed, 4 Dec 2026, TASK 94c): new "computed_
# period_end_shares" EPS-resolver tier (NI / balance-sheet "Ordinary
# Shares Number" at the matching period end) changes _resolve_eps_at_
# col()'s own output for any ticker Yahoo withholds per-share rows
# from (confirmed live, MCD - a residential browser gets them, Railway
# doesn't) - a real value/flag/note change for those tickers, so the
# cache must invalidate for them exactly like every prior bump above.
# 58->59 (Director-directed, owner priority, 4 Dec 2026, TASK 94d -
# three fixes, one bump for the whole task):
#   1. _eps_ttm_core() no longer flags/current-shares-approximates a
#      TTM figure SOLELY because a quarter fell to the current-shares
#      tier (no quarterly balance sheet to try first) - it now
#      displays Yahoo's own trailingEps unflagged for that reason
#      alone, with a new 4th return value (used_reported_ttm) and a
#      new "EPS (TTM)" note.
#   2. _value_created()'s shallow-depth "NY*" cumulative bar summed
#      every available FY (including the oldest) but anchored its own
#      price window one year short of that - fixed to exclude the
#      oldest FY from the sum, relabelled "{n_avail-1}Y*".
#   3. compounder_ui.py's estimated-point convention no longer
#      recolours a bar red (misleading - red already means negative/
#      bad elsewhere in this app); it keeps its own series colour plus
#      diagonal hatching instead (no change to this file, but its own
#      "estimated" per-point values feeding that UI are unaffected -
#      listed here since it ships in the same task/bump).
#   4. New _adr_share_factor(): corrects tier 3's own period-end-shares
#      divisor for a US-listed ADR whose balance sheet still reports
#      the LOCAL market's own share count (TSM confirmed live) - a
#      real value/flag change for every affected ADR ticker's fiscal-
#      year EPS, TTM EPS, and every series/metric built from them.
#      Also adds a companion basis check (item 2c): the share-class/
#      ADR guard now also compares the latest fiscal year's own
#      resolved EPS against trailingEps (not only the TTM figure), so
#      an ADR mismatch confined to the annual data (rather than the
#      TTM) is no longer missed.
# A real value/flag/note change for every affected ticker, so the
# cache must invalidate for them exactly like every prior bump above.
#
# TASK 97 (10 Dec 2026, Director-directed, VALE live case): fixed the
# double-currency-conversion bug - fundamentals_data.get_bundle() and
# every DCF/FCF conversion path (this module's _run_dcf()/_run_
# canonical_dcf() manual_fcf blocks, fcf_valuation_engine.dcf_
# intrinsic_value()'s own conversion block) now call fcf_valuation_
# engine.verify_statement_currency() before converting - a ticker whose
# statements are ALREADY in listing currency despite a misleading
# info["financialCurrency"] (confirmed live: VALE) is no longer
# converted at all; every genuinely-foreign-currency ticker (e.g. TSM)
# converts exactly as before. A real OCF/FCF/EPS/PE/Fair Value change
# for every affected ticker, so the cache must invalidate.
#
# TASK 96 (10 Dec 2026, Director-directed, WMS/TSM live cases): item 1 -
# the computed_period_end_shares tier's own divisor is now an opening/
# closing average (closing alone when opening is missing, or when a
# closing/opening jump looks structural - item 2's own close_jump
# safeguard); item 3 - _normalized_eps()'s median is now a TRUE median
# (averages the two middle clean values on an even count, instead of
# always picking the upper one); item 4 - ticker is now threaded through
# _normalized_eps()/_avg_pe_4pt()/_pe_avg_3y_by_eps() (every remaining
# caller of _eps_series()/_eps_ttm() that wasn't already ticker-aware),
# so the ADR share-count correction actually applies to them (TSM live
# bug: these previously computed per-local-share, not per-ADR-share). A
# real EPS/PE/Fair Value change for any ticker whose tier-3 divisor,
# median parity, or ADR correction was affected, so the cache must
# invalidate.
#
# TASK 97c (12 Dec 2026, Director-directed, CSL.AX regression): TASK
# 97's own fix had a gap - fcf_valuation_engine.dcf_intrinsic_value()
# could still call verify_statement_currency() on an income_df a
# caller had ALREADY converted upstream (get_bundle(), a financials_
# income_store entry, ...), comparing an already-converted revenue
# against info["totalRevenue"] (still in financialCurrency) - the
# ratio naturally lands near the fx rate and is wrongly read as
# "already in listing currency", silently un-converting the (never
# pre-converted) cashflow-based FCF. New fx_decision parameter on
# dcf_intrinsic_value()/resolve_intrinsic_value(): the ONE decision
# get_bundle()/financials_income_store already made on raw statements,
# threaded through every caller (auto_compounder_engine, deep_dive_
# engine, nightly_scan, financials_dry_run, reverse_dcf_engine) instead
# of ever re-derived from a possibly-already-converted table. A real
# FCF/EPS/PE/Fair Value/MOS change for any ticker whose statements are
# genuinely foreign-currency (CSL.AX/RMD.AX-style) and whose Deep
# Dive/nightly-scan path previously under-converted them, so the cache
# must invalidate.
#
# TASK 97d (12 Dec 2026, Director/owner-directed, URGENT - VALE/CSL.AX/
# EQNR.OL live disagreement): deep_dive_engine.analyze() no longer
# sources cashflow_df/income_df from a separately-fetched, never-pre-
# converted get_cashflow_df() plus a peek_cached_bundle()/needs_oneoff_
# check()-gated income fetch - it now reads fundamentals_data.get_
# bundle() unconditionally for a non-financials-mode ticker, the exact
# same bundle (and the exact same _dcf_info_with_verified_currency_
# override()-driven conversion-suppression gate) the Fair Value tab's
# own _run_dcf()/_run_canonical_dcf() already use, so the two pages'
# own cashflow is converted the SAME way (per-period, at each column's
# own historical fx rate) instead of Deep Dive applying a second, spot-
# rate conversion on top. nightly_scan.analyze_ticker_lite() backstops
# its own fx_decision from the SAME bundle (free - already fetched/
# cached by _attach_moat() for virtually every ticker scanned tonight)
# whenever its own income-fetch logic didn't otherwise resolve one. A
# real FCF/IV/MOS change for every foreign-currency-reporting ticker
# whose Deep Dive and/or nightly-scan figure previously disagreed with
# its Fair Value tab figure, so the cache must invalidate again.
# TASK 102a (16 Dec 2026, Director/owner-directed, PART A, URGENT -
# CSL.AX/JD/ASML live disagreement surviving TASK 97d): nightly_scan.
# analyze_ticker_lite() still sourced cashflow_df from its OWN separate
# tk.cashflow fetch, converted (when needed) at TODAY's spot fx rate -
# TASK 97d's own fx_decision backstop fixed the DECISION (skip/convert)
# but not the fact that nightly's cashflow was still a genuinely
# different SOURCE, converted by a genuinely different METHOD, than
# the bundle's own (historical, per-period) cashflow Deep Dive/Fair
# Value now both use. run_universe_scan()/run_imported_scan() now pass
# use_bundle_fundamentals=True, sourcing cashflow_df/income_df/dcf_info
# from fundamentals_data.get_bundle() exactly like Deep Dive/Fair
# Value (zero added Yahoo calls - see that param's own docstring).
# Also closes a related gap in deep_dive_engine.analyze() itself: a
# bundle whose OWN cashflow came back empty used to still apply that
# SAME bundle's currency-conversion-confirmed flags to the unrelated
# raw get_cashflow_df() fallback, wrongly suppressing dcf_intrinsic_
# value()'s own conversion of a cashflow that was never actually
# converted. A real FCF/IV/MOS change for every ticker the nightly
# scan's own Top 200/Rising Stars selection and stored scores see,
# whenever its reporting currency differs from its listing currency -
# so the cache must invalidate again.
# TASK 103 (16 Dec 2026, Director/owner-directed, live FRES.L/ATG.L/
# HOC.L/RPI.L/VOF.L/RYM.AX/VUL.AX false positives): fcf_valuation_
# engine.verify_statement_currency()'s near-1-fx "skip" branch now also
# needs fractional-evidence confirmation (see that function's own
# docstring) - a real FCF/IV/MOS change (lower, correctly, by 20-29%)
# for every ticker previously wrongly reaching "skip" under the old
# band-only rule whose fx rate happens to sit near 1 (USD/GBP, NZD/AUD,
# EUR/AUD-reporting tickers chief among them) with ordinary, not
# currency-pre-converted, statements - XRO.AX (genuinely pre-converted,
# confirmed by its own fractional statement values) and VALE/TSM/JD-
# shaped tickers (fx far enough from 1 to be exempt from this gate)
# are unaffected. Cache must invalidate again for every downstream
# consumer of fx_decision (Deep Dive, Fair Value, nightly scan).
#
# TASK 102 Part B (17 Dec 2026, Director/owner-directed): fundamentals_
# data.py's own prices_10y/spx_prices_10y now fetch the RAW (unadjusted)
# close instead of yfinance's default dividend-backward-adjusted one -
# a real, generally-higher historical price for any dividend payer, the
# further back the point, changing every consumer: _year_end_prices()'s
# own PE-by-year/PE-ratio-average/Fair-Value-PE-method/Value-Created/
# WACC-by-year, the Price History chart, Share Price Growth, Covariance/
# Correlation vs S&P 500, and the IV/BV-vs-Price chart. _build_earnings_
# trends() also gained a new "shares_outstanding" series entry (the new
# Shares Outstanding by Year chart) - a new, additive field, not a
# changed one, but bumped together since both ship in the same task.
ENGINE_VERSION = 66


def _valuation_source_hash():
    """Hash of the combined raw source of fcf_valuation_engine.py,
    capm_engine.py, resolver_engine.py, and (audit fixes Commit 4,
    30 Sep 2026, owner-directed) share_class_engine.py - the modules the
    DCF's actual math (and, for share_class_engine.py, the whole-
    company share count every per-share figure in THIS module also
    divides by - see _whole_company_shares() above) lives in. Included
    in _read_cache()'s own validity check
    (VALUATION_SOURCE_HASH below, computed once at import time) so ANY
    edit to the valuation formula invalidates every disk-cached Fair
    Value section automatically, closing the "forgot to bump ENGINE_
    VERSION" gap structurally instead of relying on remembering to bump
    a constant by hand on every valuation-code change (see 43->44's own
    comment above for the incident this fixes). Reads the files' raw
    bytes directly (not inspect.getsource(), which depends on each
    function's __code__ still pointing at a readable source line and
    can raise for oddly-loaded modules) - the plainest, hardest-to-break
    way to answer "did any of these three files change on disk".
    Returns None (never raises) if the files can't be read for any
    reason - _read_cache() then simply can't validate against it, same
    fail-open posture as a missing/old cache entry elsewhere in this
    module."""
    _dir = os.path.dirname(os.path.abspath(__file__))
    h = hashlib.sha1()
    try:
        for _fname in ("fcf_valuation_engine.py", "capm_engine.py", "resolver_engine.py",
                        "share_class_engine.py"):
            with open(os.path.join(_dir, _fname), "rb") as f:
                h.update(f.read())
        return h.hexdigest()[:12]
    except OSError:
        return None


# Computed once at import time (a deploy always restarts the process, so
# this reflects the source on disk for this process's entire lifetime -
# no benefit to recomputing per cache read, only wasted file I/O on
# every single page view). Public (no leading underscore) so other
# modules with their own st.cache_data caches over valuation output -
# see app.py's _featured_analysis()/portfolio_health_engine.fetch_
# snapshot() - can key on the SAME hash rather than each computing (and
# potentially drifting from) their own.
VALUATION_SOURCE_HASH = _valuation_source_hash()


# -----------------------------------
# Persistence (same pattern as fundamentals_data.py / watchlist_store.py)
# -----------------------------------

def _data_dir():
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


def _cache_dir():
    path = os.path.join(_data_dir(), _CACHE_DIR_NAME)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    return path


def _overrides_signature(overrides):
    """Short stable suffix for the cache filename when non-default DCF
    overrides are in play - '' for the common case (pure auto, no
    overrides), so existing cache entries for that case keep working
    unchanged. A ticker viewed with two different override combinations
    (e.g. Auto vs a manual discount rate) needs two separate cache
    entries, since the resulting Fair Value numbers genuinely differ -
    a single per-ticker cache key would silently serve one caller's
    settings to another."""
    if not any(v is not None for v in overrides):
        return ""
    raw = json.dumps(overrides, sort_keys=True, default=str)
    return "_" + hashlib.sha1(raw.encode()).hexdigest()[:10]


def _cache_path(ticker, overrides=()):
    safe = "".join(c if (c.isalnum() or c in "._-") else "-" for c in ticker.upper())
    return os.path.join(_cache_dir(), f"{safe}{_overrides_signature(overrides)}.json")


def _read_cache(ticker, overrides=()):
    path = _cache_path(ticker, overrides)
    try:
        if not os.path.exists(path):
            return None
        with open(path) as f:
            obj = json.load(f)
        meta = obj.get("_meta") or {}
        if meta.get("engine_version") != ENGINE_VERSION:
            return None
        # Audit fix (2.2): a bundle-format/logic change in fundamentals_data.py
        # bumps BUNDLE_VERSION, but this section cache previously had no idea
        # that number existed - a bundle fix with no ACCOMPANYING
        # ENGINE_VERSION bump (easy to forget; nothing enforced doing both)
        # meant every already-cached section kept serving results computed
        # from the OLD, broken bundle for up to 24h, since build_sections()
        # never even calls get_bundle() on a cache hit (see build_sections()'s
        # own comment) to notice anything changed. Tying BUNDLE_VERSION into
        # this cache's own validity check closes that gap structurally,
        # instead of relying on remembering to bump two constants by hand
        # every time. Old cache entries written before this field existed
        # (bundle_version missing) are correctly treated as stale - fetching
        # them once to fill in the size is the honest choice.
        if meta.get("bundle_version") != fundamentals_data.BUNDLE_VERSION:
            return None
        # Cache-safety fix (28 Sep 2026, owner-reported): the structural
        # fix for the SAME "forgot to bump ENGINE_VERSION" failure class
        # as the bundle_version check just above, but for the valuation
        # CODE itself rather than the fundamentals bundle shape - see
        # VALUATION_SOURCE_HASH's own comment. A None hash (the source
        # files couldn't be read for some reason) never matches a real
        # cached hash, so this fails safe (treats the entry as stale)
        # rather than silently skipping the check.
        if meta.get("valuation_source_hash") != VALUATION_SOURCE_HASH:
            return None
        fetched_at = meta.get("generated_at")
        if not fetched_at:
            return None
        age = (
            datetime.datetime.now(datetime.timezone.utc)
            - datetime.datetime.fromisoformat(fetched_at)
        ).total_seconds()
        if age > _CACHE_TTL_SECONDS or age < 0:
            return None
        return obj
    except Exception:
        return None


_STALE_TMP_CACHE_AGE_SECONDS = 3600


def _clean_stale_tmp_cache_files(cache_dir):
    """One-off sweep (called from _write_cache() below, so it runs on
    the next write rather than needing its own startup hook) for leaked
    `.tmp_*.json` files - normally _write_cache()'s own os.replace()
    removes the temp file as it renames it into place, but a crash
    between mkstemp() and os.replace() (e.g. the exact "Object of type
    date is not JSON serializable" TypeError this hotfix fixes - raised
    mid json.dump(), before os.replace() ever runs) left one behind
    forever. Only removes files older than _STALE_TMP_CACHE_AGE_SECONDS
    so it never races a write that's genuinely in flight right now.
    Best-effort - a file that disappears between the glob and the
    os.remove() (e.g. another process's write finishing normally) is not
    an error."""
    try:
        cutoff = time.time() - _STALE_TMP_CACHE_AGE_SECONDS
        for stale_path in glob.glob(os.path.join(cache_dir, ".tmp_*.json")):
            try:
                if os.path.getmtime(stale_path) < cutoff:
                    os.remove(stale_path)
            except OSError:
                pass
    except OSError:
        pass


def _write_cache(ticker, sections, overrides=()):
    """Disk-persists `sections` (build_sections()'s own return value) as
    this ticker's cache entry. TASK 76a (Director-directed, owner-
    approved, 23 Nov 2026, urgent hotfix): must never crash the caller
    (build_sections() is called synchronously from every Auto Deep Dive
    page render) and must never leave a `.tmp_*.json` temp file behind -
    the ORIGINAL bug here was a bare `except OSError` that didn't catch
    the TypeError json.dump() raises for a non-serializable value (see
    ENGINE_VERSION's 55->56 comment above), so the exception propagated
    uncaught (crashing the page) AND skipped the os.replace() that would
    have cleaned up the temp file - this broader except plus the
    explicit tmp_path cleanup in the except block closes both halves."""
    path = _cache_path(ticker, overrides)
    cache_dir = os.path.dirname(path)
    _clean_stale_tmp_cache_files(cache_dir)
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(dir=cache_dir, prefix=".tmp_", suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump(sections, f)
        os.replace(tmp_path, path)
        tmp_path = None
    except Exception as e:
        print(f"[compounder_cache] write failed {ticker}: {e}")
    finally:
        if tmp_path is not None:
            try:
                os.remove(tmp_path)
            except OSError:
                pass


# -----------------------------------
# Threshold/comment lookup - by metric LABEL, against the live hand-built
# data, never invented.
# -----------------------------------

def _reference_lookup():
    """{section_label: {metric_label: {"thresholds":..., "comment":...}}}
    read straight from the live compounder_data.json (whatever
    build_compounder_data._cp_data_dir() resolves to - the same Railway
    Volume the Research page itself reads). Returns {} on any error - a
    missing/corrupt reference file just means every metric renders
    uncoloured, not a crash."""
    try:
        build_compounder_data._cp_seed_from_repo_if_missing("compounder_data.json")
        path = os.path.join(build_compounder_data._cp_data_dir(), "compounder_data.json")
        with open(path) as f:
            data = json.load(f)
    except Exception:
        return {}
    lookup = {}
    for sec_label, sec in (data.get("sections") or {}).items():
        d = {}
        for m in sec.get("metrics", []):
            d[m["label"]] = {"thresholds": m.get("thresholds"), "comment": m.get("comment")}
        lookup[sec_label] = d
    return lookup


def _metric(ref, section, label, ticker, value, fmt, key=None, flagged=False, fallback_comment="",
            thresholds=None, extra_note="", misleading=False, feature_switch=None):
    """thresholds: normally left None, in which case this pulls the
    workbook's own thresholds for `label` (if any) - pass an explicit list
    of (lo, hi, color, band_label) tuples here only for a metric that has
    no hand-built workbook equivalent at all (e.g. "EBIT to FCF
    Conversion" in _build_fundamentals), where there's no workbook
    convention to transcribe and Andrew's own bands are used instead.

    extra_note (TASK 94, 4 Dec 2026): a dynamic, data-dependent sentence
    ALWAYS appended to whatever "What this measures" text this metric
    ends up with (the workbook's own reference comment when one exists,
    else fallback_comment) - unlike fallback_comment, which is only used
    when the reference has nothing at all. Added so a per-instance fact
    (e.g. "per-share basis differs from this listing") can be surfaced
    even on a metric whose workbook reference already has its own,
    unrelated static comment. Empty by default - every existing caller
    is unaffected.

    misleading (TASK 104, 18 Dec 2026): render_section()/band_gauge()'s
    OWN grey, no-colour display for a metric whose VALUE is real but
    whose interpretation can't be trusted right now (e.g. Incremental
    Operating Margin against a barely-changed revenue base) - distinct
    from `flagged`, which means "estimated/a fallback assumption" and
    renders red. False by default; every existing caller is
    unaffected.

    feature_switch (TASK 104, 18 Dec 2026; replaces an earlier
    owner_only=bool design per Director review): the NAME of an
    env-var switch (e.g. "INCREMENTAL_MARGIN_LIVE") gating public
    visibility of this metric, or None for an ungated metric (the
    default - every existing caller is unaffected). Deliberately NOT
    resolved to a bool here: build_sections() is cached per-ticker for
    24h, so baking in "is the switch on" at BUILD time would mean
    flipping the switch has no visible effect until the next cache
    rebuild, and this is cached independently of who's viewing, so a
    boolean decided once could leak to the public or hide from the
    owner depending on who happened to trigger that build. The tag
    travels with the metric; every actual reader calls this module's
    own visible_metrics(metrics, is_owner) at DISPLAY time instead,
    which reads the named env var live."""
    r = (ref.get(section) or {}).get(label)
    if thresholds is None:
        thresholds = r["thresholds"] if r else None
    comment = (r["comment"] if r and r.get("comment") else None) or fallback_comment
    if extra_note:
        comment = f"{comment} {extra_note}".strip() if comment else extra_note
    return {
        "key": key or label,
        "label": label,
        "comment": comment,
        "format": fmt,
        "thresholds": thresholds,
        "values": {ticker: value},
        "flagged": bool(flagged),
        "misleading": bool(misleading),
        "feature_switch": feature_switch,
    }


def visible_metrics(metrics, is_owner):
    """Filters `metrics` (any build_sections()/compounder_data.json
    section's own "metrics" list) for DISPLAY - TASK 104 Director
    review (18 Dec 2026). A metric tagged with feature_switch=<ENV
    VAR name> (see _metric()'s own docstring for why that tag, not a
    precomputed bool, is what gets cached) is shown only when that
    env var reads "1" right now, OR `is_owner` is True - read HERE,
    every time this is called, never cached. A metric with no
    feature_switch at all (every pre-existing metric) always passes
    through unchanged.

    EVERY reader that shows a build_sections()-shaped section's
    metrics to anyone - a page, a spreadsheet/CSV export, a public
    snapshot, or text handed to an AI model - must call this before
    using that list, or an owner-only metric can leak to the public
    (and conversely, flipping the switch on would have no visible
    effect anywhere that instead baked in a stale decision). See
    TASK 104's own report for the full audit of every such reader in
    this codebase."""
    if not metrics:
        return metrics
    out = []
    for m in metrics:
        switch = m.get("feature_switch")
        if switch and not (is_owner or os.environ.get(switch, "0").strip() == "1"):
            continue
        out.append(m)
    return out


def _safe(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception:
        return None


# -----------------------------------
# Statement row lookup - tolerant of the handful of label spellings
# yfinance/EODHD actually use.
# -----------------------------------

_ROW_ALIASES = {
    "revenue": ["Total Revenue", "Revenue", "Operating Revenue", "totalRevenue"],
    "net_income": ["Net Income", "Net Income Common Stockholders", "Net Income Continuous Operations", "netIncome"],
    # Company-filed total diluted share count - the same denominator the
    # company itself used to compute reported (whole-company) EPS. Used
    # only to detect/correct a dual-class market cap mismatch - see
    # _build_fundamentals's own comment above its mcap correction.
    "diluted_average_shares": ["Diluted Average Shares", "Basic Average Shares"],
    "operating_income": ["Operating Income", "Total Operating Income As Reported"],
    "pretax_income": ["Pretax Income", "Income Before Tax", "incomeBeforeTax"],
    "tax_provision": ["Tax Provision", "Income Tax Expense", "incomeTaxExpense"],
    "interest_expense": ["Interest Expense", "Interest Expense Non Operating", "interestExpense"],
    # EBIT reconstruction (Commit O) - see ebit_year_rows() below for why
    # these are read instead of trusting the "Operating Income" row alone.
    "net_non_operating_interest": ["Net Non Operating Interest Income Expense"],
    "other_income_expense": ["Other Income Expense"],
    "total_unusual_items": ["Total Unusual Items", "Total Unusual Items Excluding Goodwill"],
    "reconciled_depreciation": ["Reconciled Depreciation"],
    "basic_eps": ["Basic EPS", "Diluted EPS"],
    "total_assets": ["Total Assets", "totalAssets"],
    "current_assets": ["Current Assets", "Total Current Assets", "totalCurrentAssets"],
    "current_liabilities": ["Current Liabilities", "Total Current Liabilities", "totalCurrentLiabilities"],
    "inventory": ["Inventory", "inventory"],
    "cash": ["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments", "cash"],
    "total_debt": ["Total Debt", "shortLongTermDebtTotal"],
    "long_term_debt": ["Long Term Debt", "Long Term Debt And Capital Lease Obligation", "longTermDebt"],
    "total_liabilities": ["Total Liabilities Net Minority Interest", "Total Liab", "totalLiab"],
    "stockholders_equity": ["Stockholders Equity", "Common Stock Equity", "Total Equity Gross Minority Interest", "totalStockholderEquity"],
    # B2.4 (27 Sep 2026, owner-directed): each fiscal year's OWN share
    # count, for per-share equity growth - see _equity_growth_rate()'s
    # own comment for why today's constant sharesOutstanding was wrong
    # to divide every historical year by.
    "ordinary_shares_number": ["Ordinary Shares Number"],
    "goodwill_and_intangibles": ["Goodwill And Other Intangible Assets", "goodWill", "intangibleAssets"],
    "net_ppe": ["Net PPE", "Property Plant Equipment Net", "netPPE"],
    "working_capital": ["Working Capital", "netWorkingCapital"],
    # "Cash Flowsfromusedin Operating Activities Direct" (yfinance's own
    # mangled spacing) is the total operating cash flow row for a company
    # that reports its cash flow statement under the DIRECT method (line
    # items like "Receipts from Customers"/"Payments to Suppliers") rather
    # than the usual indirect-method summary. Root-caused live on OCL.AX
    # ([OCL-DEBUG]): its cashflow statement has no "Operating Cash Flow"/
    # "Cash Flow From Continuing Operating Activities" row at all - only
    # this direct-method total - so ocf came back None, silently dropping
    # "CapEx to Operating Cash Flow" (needs both capex AND ocf) even
    # though capex itself and a directly-reported "Free Cash Flow" row
    # were both present (which is why FCF Yield/EBIT-to-FCF/PFCF all
    # rendered fine - none of them need ocf specifically).
    "operating_cash_flow": ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities", "totalCashFromOperatingActivities", "Cash Flowsfromusedin Operating Activities Direct"],
    "capex": ["Capital Expenditure", "Purchase Of PPE", "capitalExpenditures"],
    "free_cash_flow": ["Free Cash Flow", "freeCashFlow"],
    # TASK 16c (22 Oct 2026, Director-directed, portfolio_health_engine.
    # evolution_fundamentals()): additive keys only - no existing caller
    # requests these, so nothing already using this dict's other keys is
    # affected. "Normalized Income"/"Normalized EBITDA"/"EBITDA" are
    # yfinance's own standard row names (one-off-items excluded), never
    # looked up anywhere else in this codebase before now.
    "normalized_income": ["Normalized Income"],
    "normalized_ebitda": ["Normalized EBITDA"],
    "ebitda": ["EBITDA"],
}


def _find_row(df, aliases):
    if df is None or df.empty:
        return None
    for name in aliases:
        if name in df.index:
            return name
    lower_idx = {str(i).lower(): i for i in df.index}
    for name in aliases:
        nl = name.lower()
        for li, orig in lower_idx.items():
            if nl in li or li in nl:
                return orig
    return None


def _statement_years(df):
    """Column labels -> year strings, newest first, tolerant of either a
    '2024-12-31 00:00:00'-style label (yfinance) or a plain '2024-12-31'
    (EODHD)."""
    years = []
    for c in df.columns:
        s = str(c)
        m = re.search(r"(19|20)\d{2}", s)
        years.append(m.group(0) if m else s)
    return years


def _series(df, key):
    """[(year_label, value_or_None), ...] newest-first for a mapped row.
    `key` may be a registered _ROW_ALIASES key, or any literal row-name
    string (falls back to searching for that literal name, with the same
    exact-then-fuzzy-substring matching _find_row always does)."""
    row_name = _find_row(df, _ROW_ALIASES.get(key, [key]))
    if row_name is None:
        return []
    years = _statement_years(df)
    try:
        row = df.loc[row_name]
        out = []
        for c, y in zip(df.columns, years):
            v = row[c]
            if v is None or (isinstance(v, float) and v != v):
                out.append((y, None))
            else:
                out.append((y, float(v)))
        return out
    except Exception:
        return []


def _series_with_dates(df, key):
    """[(date_or_None, value_or_None), ...] newest-first for a mapped row -
    like _series() above, but pairs each value with its OWN column's real
    period-end date (the same date parsing _statement_col_dates() uses)
    instead of a bare year label. Built in ONE pass over df.columns, the
    same loop _series() itself uses, so the two can never drift out of
    positional alignment with each other or with the source columns -
    added for B2.4 (27 Sep 2026, owner-directed), which needs the real
    calendar date behind each column, not just its label."""
    row_name = _find_row(df, _ROW_ALIASES.get(key, [key]))
    if row_name is None:
        return []
    try:
        row = df.loc[row_name]
        out = []
        for c in df.columns:
            v = row[c]
            v = None if (v is None or (isinstance(v, float) and v != v)) else float(v)
            m = re.search(r"((?:19|20)\d{2})-(\d{2})-(\d{2})", str(c))
            d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None
            out.append((d, v))
        return out
    except Exception:
        return []


def series_by_date(df, key):
    """{date: value} for a statement row, keyed by its REAL period-end
    date rather than column position - the same {date: value} shape
    portfolio_health_engine.py's Evolution engine already builds for
    itself (previously as its own private _evolution_series_by_date()),
    promoted here so nightly_scan.py's quality_v2 (TASK 32) can share
    the identical date-keyed lookup instead of a second copy. Just
    _series_with_dates() above with the None-date rows dropped."""
    return {d: v for d, v in _series_with_dates(df, key) if d is not None}


def normalized_income_for_fy(income, fy):
    """(normalized_income, source, total_unusual_items) for one fiscal-
    year column of an income statement. "Normalized Income" row
    directly when present ("normalized" source - the one-off items are
    already excluded by the data provider); otherwise Net Income -
    Total Unusual Items * (1 - effective tax rate) ("fallback" source).

    TASK 16c's original fix (portfolio_health_engine.py's Evolution
    engine, 22 Oct 2026): this is what keeps a one-off impairment/
    restructuring year from reading as a margin/ROIC/growth collapse.
    Promoted here (from that module's own private _evolution_
    normalized_income()) for TASK 32 (5 Nov 2026): nightly_scan.py's
    quality_v2 shadow score needs the SAME one-off exclusion, and the
    Director's own instruction is explicit - "no second normalisation
    method" - so this is now the ONE real implementation; both callers
    delegate to it rather than each keeping their own copy."""
    norm = series_by_date(income, "normalized_income").get(fy)
    unusual = series_by_date(income, "total_unusual_items").get(fy)
    if norm is not None:
        return norm, "normalized", unusual
    net_income = series_by_date(income, "net_income").get(fy)
    if net_income is None or unusual is None:
        return None, "unavailable", unusual
    tax_provision = series_by_date(income, "tax_provision").get(fy)
    pretax_income = series_by_date(income, "pretax_income").get(fy)
    tax_rate = effective_tax_rate(tax_provision, pretax_income)
    return net_income - unusual * (1.0 - tax_rate), "fallback", unusual


def _latest(df, key):
    for _, v in _series(df, key):
        if v is not None:
            return v
    return None


# -----------------------------------
# TASK 94 (Director-directed, owner-approved, 4 Dec 2026) - shared EPS
# resolver, used by EVERY annual and quarterly "basic_eps" reader in
# this module (and the sole data authority _eps_diag's extended
# fields read, via fundamentals_data._log_eps_diag()).
#
# ROOT CAUSE: Yahoo's income statements no longer carry Basic EPS/
# Diluted EPS rows at all for most yfinance tickers (confirmed live on
# KO via TASK 92b's own [eps_diag] log: source=yfinance, 5 annual
# columns, 55 income rows, has_net_income=True, has_basic_eps=False,
# has_diluted_eps=False) - so every reader that read that row directly
# got nothing: _eps_series() returned [] (Earnings Trends/Retained
# Earnings by year/PE by year+averages/Value vs Book's own IV/BV, all
# TTM-only), and the quarterly basic_eps reads inside _half_year_
# cumulative_ttm()/_eps_ttm() failed too (TTM EPS/P-(E-D)/Retained
# Earnings (TTM) fell back to info["trailingEps"], flagged red *).
#
# FIX: one shared per-column resolver, with a strict priority:
#   1. The reported Basic EPS/Diluted EPS row at this column, if
#      present and numeric - unchanged, Yahoo's own figure.
#   2. Else Net Income Common Stockholders (fallback Net Income) /
#      Diluted Average Shares (fallback Basic Average Shares), from
#      the SAME column - NOT flagged: a real, column-matched weighted-
#      average share count, the same basis Yahoo's own EPS row would
#      have used.
#   3. (TASK 94c, 4 Dec 2026) Else Net Income / the balance sheet's
#      own "Ordinary Shares Number" at the closest period end within
#      _PERIOD_END_SHARES_MAX_DAYS of this column's own date - NOT
#      flagged: a real, dated share count, just not the SAME statement
#      a weighted-average row would have come from. Root cause (live,
#      MCD, 4 Dec 2026, [eps_raw]/[eps_raw_full]): Yahoo's own
#      timeseries endpoint withholds annualBasicEPS/DilutedEPS/
#      DilutedAverageShares from Railway's server IP specifically (a
#      residential browser gets them for the same ticker) - not
#      fixable on our side, so this tier exists for every ticker
#      Yahoo does this to, not just a statement-shape edge case.
#   4. Else (no average-share row, no dated balance-sheet share count)
#      Net Income / today's sharesOutstanding (passed in by the
#      caller) - FLAGGED estimated, same approximation this module's
#      old EODHD-only branch already used (now applied uniformly,
#      regardless of source).
# Missing net income (or, for tier 4, missing current shares) at a
# column -> (None, "none") - never a guessed or zeroed value.
# -----------------------------------

# "Net Income Common Stockholders" tried FIRST (excludes minority
# interest/preferred dividends - the correct numerator for per-common-
# share EPS, the same basis Yahoo's own Basic/Diluted EPS row used),
# falling back to plain "Net Income" - deliberately NOT _ROW_ALIASES
# ["net_income"] (which tries "Net Income" first) - this ordering is
# specific to EPS reconstruction, every other net-income reader in
# this module keeps its own existing precedence unchanged.
_EPS_NUMERATOR_LABELS = ("Net Income Common Stockholders", "Net Income")

# TASK 94c (4 Dec 2026) - a balance-sheet column counts as "the same
# period end" as an income-statement column when their own dates are
# within this many days of each other (annual statements occasionally
# carry a few days' drift in their own reported period-end date across
# a company's different filings/sources).
_PERIOD_END_SHARES_MAX_DAYS = 10


def _ordinary_shares_near(balance_df, col):
    """TASK 94c (4 Dec 2026) - the balance sheet's own "Ordinary Shares
    Number" value at whichever of `balance_df`'s own columns has a
    period-end date CLOSEST to `col`'s own date (an income-statement
    column), and within _PERIOD_END_SHARES_MAX_DAYS of it. None when
    `balance_df` is missing/empty, `col`'s own date can't be parsed
    (same YYYY-MM-DD regex _statement_col_dates() uses), there's no
    "Ordinary Shares Number" row at all, or no balance-sheet column
    falls within the match window - never a guessed value from the
    wrong period."""
    if balance_df is None or getattr(balance_df, "empty", True):
        return None
    m = re.search(r"((?:19|20)\d{2})-(\d{2})-(\d{2})", str(col))
    if not m:
        return None
    col_date = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    row_name = _find_row(balance_df, _ROW_ALIASES["ordinary_shares_number"])
    if row_name is None:
        return None
    best_value, best_gap = None, None
    for bcol, bdate in _statement_col_dates(balance_df):
        gap = abs((bdate - col_date).days)
        if gap > _PERIOD_END_SHARES_MAX_DAYS:
            continue
        if best_gap is not None and gap >= best_gap:
            continue
        try:
            v = balance_df.loc[row_name][bcol]
        except Exception:
            continue
        if v is None or (isinstance(v, float) and v != v):
            continue
        best_value, best_gap = float(v), gap
    return best_value


# TASK 94d (4 Dec 2026, item 2): a US-listed ADR's balance sheet still
# reports the LOCAL market's own "Ordinary Shares Number" (e.g. TSM's
# Taiwan-listed count, ~25.9B) while info["sharesOutstanding"] already
# reflects the ADR-equivalent count (e.g. ~5.19B, 1 ADR = 5 ordinary
# shares) - tier 3's own period-end-shares divisor (TASK 94c) needs
# correcting by that ratio or it understates EPS by the same factor.
# A ratio near 1.0 is ordinary buyback/issuance drift between the two
# figures' own as-of dates, not a real ADR ratio - only something
# outside this band is treated as one.
_ADR_SHARE_FACTOR_MIN = 0.9
_ADR_SHARE_FACTOR_MAX = 1.1


def _adr_share_factor(ticker, info, balance_df, fx_decision=None):
    """1.0 (no correction) unless `ticker` is a US-listed ADR whose
    balance-sheet "Ordinary Shares Number" is in the LOCAL market's own
    share count, not the ADR-equivalent one info["sharesOutstanding"]
    already uses - see _ADR_SHARE_FACTOR_MIN/_MAX's own comment above.

    Verified live TSM 4 Dec 2026 ~18:03 UTC: currency=USD (its ADR
    listing), financialCurrency=TWD (its statements), sharesOutstanding
    =5,186,472,994, latest annual "Ordinary Shares Number" ~25.9B -
    tier 3 divided Net Income by the unconverted Taiwan count, giving
    yearly EPS ~5x too low and unflagged (the existing share-class/ADR
    basis guard only ever compared the TTM figure against trailingEps,
    never each fiscal year's own value - see item 2c in
    _eps_series_estimated()'s own docstring for the companion fix).

    TASK 102 Part C (18 Dec 2026, Director/owner-directed, live VALE
    case - basis_mismatch ratio 3.44, TTM EPS $0.16, PE ~60x): VALE's
    own info also shows currency=USD/financialCurrency=BRL, satisfying
    every condition below exactly like a genuine ADR (TSM) would - but
    TASK 97 already established that VALE's statements are a Yahoo
    CURRENCY-LABEL mistake, not a real BRL-to-USD translation: they are
    ALREADY in USD despite financialCurrency saying BRL (see
    fx_decision_store.py/verify_statement_currency()'s own "skip"
    decision for VALE). Since there's no genuine cross-currency
    statement conversion here, there's also no real ADR share-ratio
    structure to correct for - applying one anyway treated VALE's own
    "Ordinary Shares Number" (actually usable as-is) as if it needed
    the TSM-style local-count translation, shrinking the EPS divisor
    by a bogus ~3.44x. `fx_decision` (optional - every existing caller
    that omits it keeps today's behaviour unchanged) is the bundle's
    own already-computed ((bundle.get("meta") or {}).get("fx_check") or
    {}).get("decision") - when it's "skip", this returns 1.0
    immediately, the same way a plain USD/USD company already does.

    Applies ONLY when ALL of:
      * `ticker` has no exchange suffix - this codebase's own "US-
        listed" convention (see alpaca_quotes.py's own comment: every
        non-US exchange here uses a dot-suffixed ticker, so "." not in
        ticker needs no separate per-exchange list to keep in sync).
      * info["currency"] (the listing's own quote currency) is USD.
      * info["financialCurrency"] (the statements' own currency) is NOT
        USD - a USD/USD US company (HEI, GOOGL, BRK-B, ...) is never an
        ADR, whatever its own share count looks like.
      * `fx_decision` isn't "skip" - a statement already confirmed to
        be in the listing's own currency despite its label, same
        reasoning as the USD/USD guard just above.
      * `ticker` isn't one half of a known dual-class pair (share_
        class_engine.SHARE_CLASS_PAIRS) - that's a SEPARATE, already-
        handled same-currency mechanism, never an ADR ratio.
      * sharesOutstanding and the latest annual "Ordinary Shares Number"
        are both available and their ratio falls OUTSIDE [_ADR_SHARE_
        FACTOR_MIN, _ADR_SHARE_FACTOR_MAX].
    Any missing/unparseable data along the way returns 1.0 - never
    guesses."""
    if not ticker or "." in ticker:
        return 1.0
    if (info.get("currency") or "").upper() != "USD":
        return 1.0
    if (info.get("financialCurrency") or "").upper() == "USD":
        return 1.0
    if fx_decision == "skip":
        return 1.0
    if any(ticker in pair for pair in share_class_engine.SHARE_CLASS_PAIRS):
        return 1.0
    shares_outstanding = info.get("sharesOutstanding")
    if not shares_outstanding:
        return 1.0
    if balance_df is None or getattr(balance_df, "empty", True):
        return 1.0
    row_name = _find_row(balance_df, _ROW_ALIASES["ordinary_shares_number"])
    if row_name is None:
        return 1.0
    cols = _statement_col_dates(balance_df)
    if not cols:
        return 1.0
    try:
        latest_ordinary_shares = balance_df.loc[row_name][cols[0][0]]
    except Exception:
        return 1.0
    if (latest_ordinary_shares is None
            or (isinstance(latest_ordinary_shares, float) and latest_ordinary_shares != latest_ordinary_shares)
            or not latest_ordinary_shares):
        return 1.0
    ratio = shares_outstanding / latest_ordinary_shares
    if _ADR_SHARE_FACTOR_MIN <= ratio <= _ADR_SHARE_FACTOR_MAX:
        return 1.0
    return ratio


# TASK 96 item 2's own closing/opening share-count jump safeguard
# band, used ONLY by _period_end_shares_divisor() below to detect a
# split/merger/issuance during a fiscal year. Kept separate from
# _EPS_TRAILING_MISMATCH_HIGH/_LOW (TASK 102C's wider band for the
# unrelated EPS-vs-trailingEps share-class/ADR guard) - these two
# mechanisms used to share one constant pair by coincidence, which
# meant widening one for TASK 102C would have silently widened the
# other too, so they are now two distinct pairs.
_EPS_BASIS_MISMATCH_HIGH = 1.5
_EPS_BASIS_MISMATCH_LOW = 0.67


def _period_end_shares_divisor(balance_df, col, share_factor=1.0):
    """(divisor_or_None, eps_divisor_tag) for the computed_period_end_
    shares tier - tag is "open_close_avg"|"close"|"close_jump"|None
    (None only when there's no closing figure at all, i.e. the tier
    itself can't fire).

    TASK 96 item 1 (Director-directed, 10 Dec 2026, WMS live case):
    _ordinary_shares_near()'s single CLOSING (this column's own fiscal-
    year-end) share count understates the true weighted-average shares
    outstanding for a steady-buyback company - WMS: Yahoo's own reported
    basic EPS FY Mar23-Mar26 = 6.16/6.52/5.81/5.48, but dividing by the
    closing count alone gave 6.42/6.58/5.80/5.53 (closing shares are
    LOWER than the year's own average once buybacks have been running
    all year, understating the divisor and so overstating EPS).
    Averaging OPENING (the prior fiscal year's own closing balance -
    i.e. the share count at the START of this fiscal year) with this
    column's own CLOSING balance approximates the weighted average much
    more closely, without needing monthly share-count data this
    codebase doesn't have. Opening is looked up via _ordinary_shares_
    near() too, against the date exactly one year before `col`'s own
    date - the same balance sheet, just matched against a different
    target date.

    Item 2 safeguard: a closing/opening ratio outside [_EPS_BASIS_
    MISMATCH_LOW, _EPS_BASIS_MISMATCH_HIGH] (its own 0.67/1.5 band,
    kept separate since TASK 102C from the share-class/ADR guard's own
    wider _EPS_TRAILING_MISMATCH_LOW/_HIGH band - see that pair's own
    comment) means a split, merger or a big one-off share issuance
    happened during the year - averaging would badly misstate BOTH
    halves of that year, so this falls back to closing alone instead
    ("close_jump").

    No opening figure at all (first reported year, or the prior year's
    own balance-sheet column isn't within _PERIOD_END_SHARES_MAX_DAYS of
    the target date) -> closing alone ("close"), the exact TASK 94c
    behaviour this task extends, unchanged.

    `share_factor` (TASK 94d's ADR correction) is applied to the FINAL
    divisor, after averaging/the safeguard - never to opening/closing
    individually before the ratio check, so the close/open RATIO itself
    (which drives the close_jump safeguard) is never distorted by a
    constant multiplicative factor that cancels out in that ratio
    anyway."""
    closing = _ordinary_shares_near(balance_df, col)
    if not closing:
        return None, None
    opening = None
    m = re.search(r"((?:19|20)\d{2})-(\d{2})-(\d{2})", str(col))
    if m:
        try:
            prior_year_date = datetime.date(int(m.group(1)) - 1, int(m.group(2)), int(m.group(3)))
        except ValueError:
            prior_year_date = None
        if prior_year_date is not None:
            opening = _ordinary_shares_near(balance_df, prior_year_date.isoformat())
    if opening:
        ratio = closing / opening
        if ratio > _EPS_BASIS_MISMATCH_HIGH or ratio < _EPS_BASIS_MISMATCH_LOW:
            return closing * share_factor, "close_jump"
        return ((opening + closing) / 2.0) * share_factor, "open_close_avg"
    return closing * share_factor, "close"


def _resolve_eps_at_col(income_df, col, current_shares=None, balance_df=None, share_factor=1.0):
    """(value_or_None, method) for ONE column (a fiscal year or a
    quarter) of `income_df` - method is "reported"|"computed_avg_
    shares"|"computed_period_end_shares"|"computed_current_shares"|
    "none". See this section's own module comment above for the
    priority order. `balance_df` (TASK 94c): the balance sheet to
    check for tier 3's own "Ordinary Shares Number" - this codebase
    fetches only the ANNUAL balance sheet (no quarterly one, anywhere -
    "no new Yahoo calls" per this task's own instruction), so callers
    pass the same annual balance sheet for both annual and quarterly/
    TTM columns; the ±_PERIOD_END_SHARES_MAX_DAYS window means this
    tier naturally never fires for a quarterly column whose own date
    doesn't happen to land on (or very near) the annual balance's own
    date - it simply falls through to tier 4, exactly as if no
    balance_df had been passed at all. `share_factor` (TASK 94d, item
    2): the ADR correction _adr_share_factor() computes once per
    bundle - multiplies tier 3's own period-end-shares divisor ONLY
    (1.0 is a no-op, so every existing caller that doesn't pass it is
    unaffected).

    TASK 96 item 1 (10 Dec 2026): tier 3's own divisor now comes from
    _period_end_shares_divisor() above - an opening/closing average
    when both are available (closing alone otherwise, or when a
    close/open jump looks structural) - see that function's own
    docstring for the full WMS-driven reasoning. Transparent to this
    function's own return shape (still (value, method), never a
    3-tuple)."""
    if income_df is None or getattr(income_df, "empty", True):
        return None, "none"

    def _cell(row_name):
        try:
            v = income_df.loc[row_name][col]
        except Exception:
            return None
        return None if (v is None or (isinstance(v, float) and v != v)) else float(v)

    reported_row = _find_row(income_df, _ROW_ALIASES["basic_eps"])
    if reported_row is not None:
        v = _cell(reported_row)
        if v is not None:
            return v, "reported"

    ni_row = _find_row(income_df, _EPS_NUMERATOR_LABELS)
    ni = _cell(ni_row) if ni_row is not None else None
    if ni is not None:
        shares_row = _find_row(income_df, _ROW_ALIASES["diluted_average_shares"])
        shares = _cell(shares_row) if shares_row is not None else None
        if shares:
            return ni / shares, "computed_avg_shares"
        period_end_divisor, _eps_divisor_tag = _period_end_shares_divisor(balance_df, col, share_factor)
        if period_end_divisor:
            return ni / period_end_divisor, "computed_period_end_shares"
        if current_shares:
            return ni / current_shares, "computed_current_shares"
    return None, "none"


def _resolve_eps_sum(income_q, cols, current_shares=None, balance_df=None, share_factor=1.0):
    """(sum_or_None, any_flagged) - the TTM sum: each quarterly column
    in `cols` ([(col, date), ...], _statement_col_dates()'s own shape)
    is resolved independently via _resolve_eps_at_col(), then summed.
    None if ANY column resolves to None (a partial sum would silently
    understate TTM, same rule _sum_q_row() already follows).
    any_flagged is True iff any column used the "computed_current_
    shares" tier (item 5's own "flagged only if any quarter used rule
    3") - "computed_period_end_shares" (TASK 94c) is never flagged,
    same as "computed_avg_shares". `share_factor` (TASK 94d, item 2):
    threaded straight through to _resolve_eps_at_col() - see that
    function's own docstring."""
    total = 0.0
    any_flagged = False
    for c, _ in cols:
        v, method = _resolve_eps_at_col(income_q, c, current_shares=current_shares, balance_df=balance_df,
                                         share_factor=share_factor)
        if v is None:
            return None, False
        total += v
        if method == "computed_current_shares":
            any_flagged = True
    return total, any_flagged


# Share-class/ADR guard thresholds (item 6) - ratio of our resolved EPS
# vs info["trailingEps"] outside this band means the per-share basis
# likely differs from THIS listing: a different share class (e.g.
# BRK-A vs BRK-B) or an ADR with a ratio != 1 (e.g. TSM 1:5, BP 1:6).
# This codebase has no ADR-ratio handling anywhere (a pre-existing
# gap - deliberately NOT built here, per the task's own instruction) -
# so a mismatch is flagged, never silently rescaled.
#
# TASK 102 Part C (18 Dec 2026, Director/owner-directed): this is now
# its OWN pair of constants, separate from _EPS_BASIS_MISMATCH_LOW/
# HIGH (0.67/1.5, defined earlier in this file) - those are _period_end_shares_divisor()'s
# CLOSING-vs-OPENING SHARE COUNT jump safeguard, a different mechanism
# that happens to reuse the same 0.67/1.5 numbers for its own "a
# split/merger/issuance happened" reasoning. Widening THIS guard's own
# band (to catch only a genuine basis error, not ordinary earnings
# growth) must never also widen that unrelated share-count safeguard.
_EPS_TRAILING_MISMATCH_HIGH = 3.0
_EPS_TRAILING_MISMATCH_LOW = 0.33
# How far the ratio may sit from (1 + earningsGrowth) and still count
# as "explained by legitimate growth, not a basis error" - generous
# because earningsGrowth is a rough YoY figure that doesn't necessarily
# align exactly with the two periods computed_eps/trailing_eps cover.
_EPS_TRAILING_MISMATCH_GROWTH_TOLERANCE = 0.20


def _eps_basis_mismatch(computed_eps, trailing_eps, ticker=None, earnings_growth=None):
    """True iff `computed_eps` / `trailing_eps` falls outside
    [_EPS_TRAILING_MISMATCH_LOW, _EPS_TRAILING_MISMATCH_HIGH] (18 Dec
    2026, Director-directed review fix: widened from a too-tight
    [0.67, 1.5] - a Norwegian OUTLT.OL-class ticker's own genuine
    fiscal-year-over-fiscal-year earnings swing could cross that old,
    narrow band without any real share-basis problem) AND isn't
    explained by `earnings_growth` (info["earningsGrowth"] - when the
    ratio sits within _EPS_TRAILING_MISMATCH_GROWTH_TOLERANCE of
    (1 + earnings_growth), the divergence is ordinary YoY earnings
    growth, not a share-class/ADR basis error, so no flag). Logs
    "[eps_diag] <ticker> basis_mismatch ratio=<x>" when it fires. No
    guard (always False) when either value is missing or trailing_eps
    is falsy (never divide by zero, never guess)."""
    if computed_eps is None or not trailing_eps:
        return False
    ratio = computed_eps / trailing_eps
    if _EPS_TRAILING_MISMATCH_LOW <= ratio <= _EPS_TRAILING_MISMATCH_HIGH:
        return False
    if earnings_growth is not None:
        expected_ratio = 1.0 + earnings_growth
        if abs(ratio - expected_ratio) < _EPS_TRAILING_MISMATCH_GROWTH_TOLERANCE:
            return False
    print(f"[eps_diag] {ticker or '?'} basis_mismatch ratio={ratio:.4f}")
    return True


def _eps_series_detailed(bundle, ticker=None):
    """[(year, eps_or_None, method), ...] newest-first, FISCAL YEARS
    ONLY (never TTM) - _eps_series() below is a thin 2-tuple wrapper
    over this, for the many existing callers that only need (year,
    value); _build_earnings_trends() uses this directly for its own
    per-year "was this estimated" display. `ticker` (TASK 94d, item 2,
    optional - every caller that omits it keeps factor=1.0, unchanged
    behaviour): computes the ADR share-count correction via
    _adr_share_factor() and threads it into tier 3's own divisor."""
    income = bundle.get("income")
    if income is None or getattr(income, "empty", True):
        return []
    years = _statement_years(income)
    info = bundle.get("info") or {}
    shares = info.get("sharesOutstanding")
    balance = bundle.get("balance")
    fx_decision = ((bundle.get("meta") or {}).get("fx_check") or {}).get("decision")
    share_factor = _adr_share_factor(ticker, info, balance, fx_decision=fx_decision)
    out = []
    for c, y in zip(income.columns, years):
        v, method = _resolve_eps_at_col(income, c, current_shares=shares, balance_df=balance,
                                         share_factor=share_factor)
        out.append((y, v, method))
    return out


def _eps_series(bundle, ticker=None):
    """[(year, eps_or_None), ...] newest-first, FISCAL YEARS ONLY (never
    TTM - that's layered on separately by every caller that needs it).
    Thin 2-tuple wrapper over _eps_series_detailed() - see that
    function's own docstring, and this section's module comment above,
    for the shared resolver this now goes through (TASK 94). Every
    existing caller keeps working unmodified; EODHD's own old "no EPS
    row at all" branch is now just the generic tier-2/tier-3 path
    (unconditional on source, an improvement rather than a behaviour
    change - EODHD gets the SAME tier-2 avg-shares computation, not
    just tier-3, whenever its statements carry avg-shares rows).

    `ticker` (TASK 96 item 4, 10 Dec 2026): threaded straight through to
    _eps_series_detailed() so the ADR share-count correction applies -
    None (the default, unchanged for every caller that omits it) keeps
    factor=1.0 exactly as before this task."""
    return [(y, v) for y, v, _method in _eps_series_detailed(bundle, ticker=ticker)]


def _eps_series_estimated(bundle, ticker=None):
    """(rows, basis_mismatch) - TASK 94a (Director review, 4 Dec 2026,
    item 1): Director review of TASK 94 found the share-class/ADR
    basis guard only flagged the TTM EPS - every FISCAL-YEAR reader of
    _eps_series()/_eps_series_detailed() (Earnings Trends EPS + PE by
    year + PE averages, Retained Earnings by year, and any other
    caller) showed its figures unflagged even when the guard had
    already found the per-share basis itself suspect, or even when a
    given year's own EPS had to fall back to today's current share
    count (no average-share row at all).

    `rows` is [(year, eps_or_None, estimated), ...] newest-first, the
    exact same values _eps_series_detailed() already returns, with one
    extra boolean alongside each: True when EITHER this year's own
    method was "computed_current_shares" (tier 3 - no average-share
    row, approximated from today's share count) OR `basis_mismatch`
    itself is True - once the guard fires, the WHOLE per-share basis
    is suspect, not just the one tier/year that happened to trip it,
    so every fiscal year is marked, not only the ones using tier 3.

    `basis_mismatch` is also returned on its own (the same result
    _eps_ttm_core()'s own 3rd return value gives), for a caller that
    needs the bundle-wide guard result without re-deriving it from
    `rows` itself (e.g. to also flag a scalar PE-average metric or a
    Retained-Earnings horizon that draws on several of these years at
    once). Never rescales anything - purely an extra disclosure flag
    alongside values this module already computed.

    TASK 94d (4 Dec 2026, item 2c): the guard above only ever compares
    _eps_ttm_core()'s own TTM-basis figure against trailingEps - a
    ticker whose QUARTERLY data resolves cleanly (e.g. via a different
    tier) while its ANNUAL data specifically suffers an uncorrected
    ADR mismatch would never trip that check. So this also runs the
    SAME guard (_eps_basis_mismatch()) directly against the latest
    fiscal year's own resolved value - if THAT fires, every fiscal
    year here is marked estimated too, same as the existing TTM-based
    guard already does."""
    _, _, basis_mismatch, _ = _eps_ttm_core(bundle, ticker=ticker)
    detailed = _eps_series_detailed(bundle, ticker=ticker)
    info = bundle.get("info") or {}
    fallback = info.get("trailingEps")
    latest_fy_value = detailed[0][1] if detailed else None
    if _eps_basis_mismatch(latest_fy_value, fallback, ticker=ticker,
                           earnings_growth=info.get("earningsGrowth")):
        basis_mismatch = True
    rows = [
        (y, v, basis_mismatch or method == "computed_current_shares")
        for y, v, method in detailed
    ]
    return rows, basis_mismatch


# Push 3 (owner-directed, 30 Sep 2026): earnings one-off normalisation -
# the EPS-side twin of fcf_valuation_engine.py's Step 4 FCF mechanism.
# Live symptom: CSL.AX Fair Value tab - trailing EPS -$7.51 (a one-off
# write-down) x average P/E 24.31 = PE Trailing "intrinsic value"
# -$182.58; Rational Compounder -$42.28 with Equity Growth 0.0%; the
# four-method average -$21.99; PE Forward missing entirely. A negative
# EPS is not a low valuation, it is no valuation.
#
# Reuses fcf_valuation_engine._oneoff_metric_series()/_detect_distorted_
# years() directly (both generalised by the same Push 3 point 7
# retrofit that fixed the FCF mechanism's own stability signal) rather
# than a second copy of the distorted-year algorithm - this codebase's
# own established precedent for reusing a private-by-convention
# function across modules (e.g. server.py importing api_v1._resolve_
# universe()).
EPS_ONEOFF_DROP = 0.40
EPS_ONEOFF_EBITDA_TOLERANCE = 0.10
EPS_ONEOFF_TWO_YEAR_THRESHOLD = 0.30
EPS_ONEOFF_WINDOW_YEARS = 5
EPS_ONEOFF_MIN_CLEAN_YEARS = 3


def _normalized_eps(bundle, ticker=None):
    """Push 3 (owner-directed, 30 Sep 2026): normalised diluted EPS - the
    median of the last EPS_ONEOFF_WINDOW_YEARS (5) fiscal years' diluted
    EPS, EXCLUDING years flagged as a one-off distortion (net income/
    diluted EPS fell more than EPS_ONEOFF_DROP (40%) - or is itself
    negative - vs the prior year while the SAME EBITDA/revenue+gross-
    profit/operating-income stability signal fcf_valuation_engine's
    Step 4 uses held up; a year already flagged is extended to the next
    one if it's still more than EPS_ONEOFF_TWO_YEAR_THRESHOLD (30%)
    below the last clean year - same two-year-shape rule as the FCF
    mechanism). Requires >= EPS_ONEOFF_MIN_CLEAN_YEARS (3) clean years
    in the window; falls back to the TTM figure when the window can't
    produce one AND the TTM figure isn't itself negative; else no
    normalised figure at all.

    Returns a dict:
      "value"           : float | None - the normalised EPS a caller
                           actually values off (median5_clean, ttm, or
                           None).
      "raw"              : float | None - the latest fiscal year's own
                           (un-adjusted) diluted EPS, for the "using $X
                           (raw $Y)" caption.
      "distorted_years"  : list[int] - 0-indexed positions (0 = latest)
                           flagged within the 5-year window.
      "source"           : "median5_clean" | "ttm" | "none".
      "growth_series"    : [(year, eps), ...] newest-first, fiscal years
                           only, with distorted years dropped - the same
                           shape _eps_series() returns, for any caller
                           building an EPS growth trend off this.

    Does NOT fire on a genuine decline: when EPS and the stability
    metric both fell together (a real operating deterioration), nothing
    is marked distorted and this simply reflects the (correctly low, or
    itself None-guarded downstream by the negative-earnings check) raw
    figures - same "purely additive, never masks a real decline"
    philosophy as the FCF mechanism.

    `ticker` (TASK 96 item 4, 10 Dec 2026, TSM live bug): threaded into
    _eps_series() below so the ADR share-count correction (_adr_share_
    factor(), TASK 94d) actually applies here - this call used to pass
    NO ticker at all, so an ADR's own fiscal-year EPS values (and
    therefore this normalised figure, and the forward-EPS sanity check
    that compares against it) were computed per-LOCAL-share rather than
    per-ADR-share. Verified live TSM 9 Dec 21:26 UTC: "[forward_eps] TSM
    rejected forwardEps=23.42 vs normalised EPS=1.36 (17.2x)" while
    [eps_diag] showed TSM's own share_factor=0.2000 - the 17.2x gap is
    almost exactly 1/0.2, i.e. this function's own normalised EPS was
    off by the ADR ratio. None (the default, unchanged for any caller
    that omits it) keeps factor=1.0 exactly as before this task.

    TASK 96 item 3 (10 Dec 2026, WMS live case): the median below is now
    a TRUE median - for an EVEN count of clean years, the average of
    the two middle values (WMS: (5.80+6.42)/2 = 6.11, not the old code's
    6.42 - sorted_clean[len//2] always picked the UPPER of the two
    middle values on an even count, silently biasing high). Odd counts
    are completely unchanged (the single middle value, same as before)."""
    eps_series = _eps_series(bundle, ticker=ticker)  # [(year, eps_or_None), ...] newest-first, fiscal years only
    values = [v for _, v in eps_series]
    raw = values[0] if values and values[0] is not None else None

    distorted_positions = set()
    income_df = bundle.get("income")
    if income_df is not None and len(values) >= 2:
        metric_series, secondary_series, _tier = fcf_valuation_engine._oneoff_metric_series(income_df)
        if metric_series is not None:
            distorted = fcf_valuation_engine._detect_distorted_years(
                values, metric_series, secondary_metric_series=secondary_series,
                primary_drop_threshold=EPS_ONEOFF_DROP,
                metric_tolerance=EPS_ONEOFF_EBITDA_TOLERANCE,
                two_year_threshold=EPS_ONEOFF_TWO_YEAR_THRESHOLD,
                treat_negative_as_distorted=True,
            )
            distorted_positions = {i for i, d in enumerate(distorted) if d}

    window = values[:EPS_ONEOFF_WINDOW_YEARS]
    window_distorted = {p for p in distorted_positions if p < len(window)}
    clean_values = [v for i, v in enumerate(window) if v is not None and i not in window_distorted]

    if len(clean_values) >= EPS_ONEOFF_MIN_CLEAN_YEARS:
        sorted_clean = sorted(clean_values)
        n_clean = len(sorted_clean)
        if n_clean % 2 == 0:
            median_value = (sorted_clean[n_clean // 2 - 1] + sorted_clean[n_clean // 2]) / 2.0
        else:
            median_value = sorted_clean[n_clean // 2]
        growth_series = [
            (y, v) for i, (y, v) in enumerate(eps_series)
            if v is not None and i not in window_distorted
        ]
        return {
            "value": median_value, "raw": raw,
            "distorted_years": sorted(window_distorted),
            "source": "median5_clean", "growth_series": growth_series,
        }

    ttm_value, _ttm_flagged = _eps_ttm(bundle, ticker=ticker)
    if ttm_value is not None and ttm_value > 0:
        return {
            "value": ttm_value, "raw": raw,
            "distorted_years": sorted(window_distorted),
            "source": "ttm",
            "growth_series": [(y, v) for y, v in eps_series if v is not None],
        }

    return {
        "value": None, "raw": raw,
        "distorted_years": sorted(window_distorted),
        "source": "none", "growth_series": [],
    }


def _year_end_prices(prices_10y, statement_df=None):
    """{fiscal_year_label: price as of (on or just before) that fiscal
    year's own real period-end date}.

    Bug fixed here: the previous version bucketed monthly closes by
    CALENDAR year and took the last one seen ("2024" -> the December 2024
    close) - correct only for a December-fiscal-year-end company. Every
    _eps_series()/_series() year label in this module comes from the
    statement column's own end-of-period date (e.g. "2024" from a
    "2024-06-30" column), so for any company with a non-calendar fiscal
    year - a 30 June year end is the norm for ASX-listed companies,
    Objective Corporation (OCL.AX) included - the old lookup paired a
    fiscal year's EPS with a closing price up to ~6 months after that
    fiscal year actually ended, producing a materially wrong PE (and
    everything downstream of it: PE Ratio Average, Fair Value's PE-based
    method, Retained Earnings' Value Created chart, Cost of Capital's
    WACC by year). Confirmed live: OCL.AX's "2024 PE" was computed from a
    December-2024 close against FY2024 (ended June 2024) EPS.

    When `statement_df` is given, each fiscal year label is instead
    matched to the nearest available monthly close ON OR BEFORE that
    column's own real end date (falling back to the earliest available
    price only if the series starts after the fiscal year-end). Without
    a statement_df, falls back to the old calendar-year bucketing -
    still needed by callers that only have year labels, not statement
    dates, in scope."""
    dates = prices_10y.get("dates") or []
    prices = prices_10y.get("prices") or []

    if statement_df is not None and not statement_df.empty:
        price_points = []
        for d, p in zip(dates, prices):
            try:
                price_points.append((datetime.date.fromisoformat(d[:10]), p))
            except (ValueError, TypeError):
                continue
        price_points.sort(key=lambda t: t[0])
        out = {}
        for c in statement_df.columns:
            m = re.search(r"(19|20)\d{2}-\d{2}-\d{2}", str(c))
            if not m:
                continue
            try:
                end_date = datetime.date.fromisoformat(m.group(0))
            except ValueError:
                continue
            on_or_before = [p for d, p in price_points if d <= end_date]
            candidate = on_or_before[-1] if on_or_before else (
                price_points[0][1] if price_points else None
            )
            if candidate is not None:
                out[str(end_date.year)] = candidate
        if out:
            return out

    # Fallback: old calendar-year-end bucketing (no statement dates given,
    # or none of them parsed) - the monthly series is chronological
    # ascending, so the last month seen per calendar year is that year's
    # most recent available close.
    out = {}
    for d, p in zip(dates, prices):
        out[d[:4]] = p
    return out


# Data-correctness audit A4a (27 Sep 2026, owner-reported): shared by
# every cost-of-capital consumer in this module AND moat_engine.py (via
# effective_tax_rate() below) - see that function's own docstring.
TAX_RATE_DEFAULT = 0.25
MAX_TAX_RATE = 0.40


def effective_tax_rate(tax_provision, pretax_income):
    """tax_provision / pretax_income is unbounded whenever pretax_income
    is small or negative - a loss year (pretax_income < 0) can pair
    with a tax provision of either sign and produce a deceptively
    "normal"-looking rate or a wildly negative one; a thin positive
    pretax_income (e.g. $5 against a $10 tax provision) gives 200%+.
    Both silently distort every downstream cost-of-capital figure this
    feeds - NOPAT/ROIC here (_build_fundamentals, _build_cost_of_
    capital) and WACC's cost-of-debt leg in moat_engine.py (_ttm_wacc,
    _year_cost_of_capital_series - both now call this same function
    instead of computing the ratio locally, so the two engines can't
    independently drift on this).

    Returns TAX_RATE_DEFAULT (25%, the same constant every consumer
    here already used as its own missing-data fallback) whenever
    pretax_income isn't a genuine positive number; otherwise clamps the
    computed rate to [0%, MAX_TAX_RATE] (40% - comfortably above the US
    federal+state blended corporate rate and most developed-market
    statutory rates, so this only ever bites an actual one-off-item-
    driven outlier ratio, never a normal reported tax rate). Does NOT
    touch _build_fundamentals's own separate "% Income Paid on Taxes"
    display metric, which is a factual "what did the company report"
    figure, not a modeling input - that one stays exactly as reported,
    unbounded, since clamping a DISPLAY of an unusual-but-real effective
    tax rate would hide a genuine fact rather than fix a modeling bug."""
    if tax_provision is None or pretax_income is None or pretax_income <= 0:
        return TAX_RATE_DEFAULT
    return max(0.0, min(tax_provision / pretax_income, MAX_TAX_RATE))


def _whole_company_shares(bundle):
    """Data-correctness audit A3 (27 Sep 2026, owner-reported), extended
    by A3b (27 Sep 2026): a dual-class company's info["sharesOutstanding"]
    can reflect only ONE listed class - see _build_fundamentals's own
    HEI/HEICO root-cause comment below for the full story (Common "HEI"
    shows 55,235,561 shares against a real whole-company diluted total
    around 122M across both classes). Every per-share figure in this
    module (BVPS, the Equity Method 10y, the IV/BV series, and - via
    _basics()'s market cap - the WACC equity weight in moat_engine.
    _ttm_wacc) used to read info["sharesOutstanding"] directly (or a
    market cap built from it) and inherited the same understatement.

    A3b moved the actual resolution logic (the "1.3x diluted-shares"
    test) into share_class_engine.whole_company_shares() - the ONE
    implementation now shared with nightly_scan/deep_dive_engine's own
    DCF path (via fcf_valuation_engine.dcf_intrinsic_value), so the two
    paths can't independently drift. This function is a thin wrapper:
    this module always has a full fundamentals bundle (including the
    income statement) already fetched, so it passes bundle["income"]
    straight through - the cheapest of that module's three resolution
    tiers, no network call either way. Returns (shares, flagged).

    Reverse-split guard (audit fixes Commit 4, 30 Sep 2026, owner-
    directed): the 1.3x test compares the income statement's OWN
    "Diluted Average Shares" row (a figure from a past reporting
    period) against today's live info["sharesOutstanding"] snapshot -
    if the company did a reverse split (or a large forward split)
    BETWEEN that reporting period and today, the resulting ratio can
    clear 1.3x purely from the split, not a genuine second share
    class. Guarded by _reverse_split_suspected() below: when the two
    most recent balance-sheet "Ordinary Shares Number" columns moved by
    more than 30% against each other, the whole test is skipped for
    this ticker and plain sharesOutstanding is used instead - a split
    that recent would already show up as exactly this kind of jump
    inside the balance sheet's own two most recent columns."""
    info = bundle.get("info") or {}
    if _reverse_split_suspected(bundle):
        return info.get("sharesOutstanding") or 0, False
    shares, flagged, _source, _note = share_class_engine.whole_company_shares(
        info, income_df=bundle.get("income"),
    )
    return shares, flagged


def _reverse_split_suspected(bundle):
    """True if the two most recent "Ordinary Shares Number" balance-
    sheet columns differ by more than 30% from each other - see
    _whole_company_shares()'s own docstring for why this guards the
    1.3x dual-class test against a genuine stock split being
    misread as a second share class. False (never suspected) when
    fewer than two non-None values are available - the guard only
    fires on evidence, it never blocks the test by default."""
    values = [v for _, v in _series(bundle.get("balance"), "ordinary_shares_number") if v]
    if len(values) < 2:
        return False
    newest, prior = values[0], values[1]
    if not prior:
        return False
    return abs(newest - prior) / prior > 0.30


def _bvps(bundle):
    equity = _latest(bundle["balance"], "stockholders_equity")
    shares, _ = _whole_company_shares(bundle)
    if equity is not None and shares:
        return equity / shares
    return None


def _basics(bundle):
    info = bundle.get("info") or {}
    price = info.get("currentPrice") or info.get("regularMarketPrice") or info.get("previousClose")
    shares, dual_class_flagged = _whole_company_shares(bundle)
    # Audit A3: Yahoo's own info["marketCap"] is built from the SAME
    # single-class share count as sharesOutstanding for a dual-class
    # ticker (it's literally price x that class's shares), so it's
    # rebuilt from the corrected share count, overriding Yahoo's figure
    # rather than only filling a gap - matching _build_fundamentals's
    # own pre-existing (now centralized here) correction exactly.
    if dual_class_flagged and price is not None and shares:
        market_cap = price * shares
    else:
        market_cap = info.get("marketCap")
        if market_cap is None and price is not None and shares:
            market_cap = price * shares
    # Stage 1a (3 Oct 2026, Director-directed): trading_currency_for()
    # adds the .L/.TO suffix fallback this bare info.get() chain never
    # had - a no-op whenever info["currency"] is already populated (the
    # overwhelming majority of tickers). No `ticker` parameter reaches
    # this helper - info.get("symbol") (yfinance's own info blob
    # convention) is the best available proxy for the rare case where
    # info["currency"] is ALSO missing.
    currency = fcf_valuation_engine.trading_currency_for(info.get("symbol"), info)
    return {
        "price": price, "shares": shares, "market_cap": market_cap,
        "currency": currency, "info": info, "dual_class_flagged": dual_class_flagged,
    }


def _dividend_ttm_window(dividends):
    """Trailing-365-day sum of individual dividend payments - only used as
    a fallback now (see _dividend_ttm) when the data provider's own TTM
    dividend rate isn't available, since a rolling payment-date window can
    over/under-count by one payment depending on exactly where "today"
    falls relative to the company's payment cadence."""
    dates, amounts = dividends.get("dates") or [], dividends.get("amounts") or []
    if not dates:
        return None
    try:
        now = datetime.datetime.now(datetime.timezone.utc)
        cutoff = now - datetime.timedelta(days=365)
        total, found = 0.0, False
        for d, a in zip(dates, amounts):
            dt = datetime.datetime.fromisoformat(d)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            if cutoff <= dt <= now:
                total += a
                found = True
        return total if found else None
    except Exception:
        return None


def _dividend_ttm(bundle):
    """(div_ttm, flagged). Primary source: the data provider's own TTM
    dividend-per-share figure (info["trailingAnnualDividendRate"]) - this
    is what the workbook itself is built on. Only falls back to summing
    the raw payment history over a trailing 365-day window when that
    field is missing (flagged, since a rolling window is a payment-date
    fluke risk); a ticker with literally no dividend history at all gets
    a plain, unflagged 0.0 - that's a real fact about the company, not an
    assumption, and previously caused Retained Earnings (TTM), Ratio
    P/(E-D) and the whole value_created chart to vanish for every
    non-payer."""
    info = bundle.get("info") or {}
    dividends = bundle.get("dividends") or {}
    provider_rate = info.get("trailingAnnualDividendRate")
    if provider_rate is not None:
        return float(provider_rate), False
    if not (dividends.get("dates") or []):
        return 0.0, False
    window_total = _dividend_ttm_window(dividends)
    if window_total is not None:
        return window_total, True
    return 0.0, True


def _plausible_interest_for_debt(candidate, debt):
    """(value, estimated) - a real-world interest expense lands within
    roughly 0.5%-30% of the debt that generates it (implied_rate =
    interest / debt). Used both for the TTM interest figure
    (_interest_expense_ttm below) and per-year in the Cost of Capital
    WACC loop, where each historical year's own reported interest
    expense is checked against that same year's own debt.

    yfinance's raw "Interest Expense" row is, for some tickers (OCL.AX
    confirmed), off from the company's real finance costs by 1-2 orders
    of magnitude - REGARDLESS of which row it's read from (annual or
    quarterly). No amount of row-picking rescues a bad source value, so
    when the candidate fails this plausibility window (or is simply
    missing) this falls back to a flat 6%-of-debt estimate - a
    conservative placeholder borrowing cost, always marked estimated so
    callers can flag/red it - rather than propagate a number that's
    wrong by 100x+ into Interest Coverage and WACC.

    No debt to check against (0/None) -> the candidate is returned
    as-is, unestimated (there's nothing to gate it against; callers that
    need "no debt" to mean "omit this metric" handle that themselves -
    see _interest_expense_ttm)."""
    if not debt:
        return candidate, False
    if candidate is not None:
        implied_rate = abs(candidate) / debt
        if 0.005 <= implied_rate <= 0.30:
            return candidate, False
    return debt * 0.06, True


def _plausible_operating_income(candidate, revenue, info):
    """(value, estimated) - cross-checks the income-statement-row-derived
    operating income against operatingMargins, a ratio yfinance's `info`
    dict reports directly (not read off a row in the statement table), the
    same "second, independent source + plausibility band, fall back and
    flag" pattern _plausible_interest_for_debt already uses for interest
    expense.

    Confirmed necessary on FID.AX (Fiducian Group): the statement-row
    lookup returned an operating income implying a ~2% margin, while three
    independent sources (TradingView, stockanalysis.com, Stockopedia) all
    put this company's real operating margin at roughly 30%, and yfinance's
    own operatingMargins agreed with that - so the statement ROW was the
    bad value, not the company's actual reported data. Same failure mode
    as OCL.AX's interest expense (see _plausible_interest_for_debt), just
    showing up in a different row/ticker.

    No revenue, or operatingMargins missing from info -> candidate is
    returned as-is, unestimated (nothing independent to check it
    against)."""
    margin = (info or {}).get("operatingMargins")
    if not revenue or margin is None:
        return candidate, False
    expected = margin * revenue
    if candidate is not None:
        implied_margin = candidate / revenue
        margin_close = abs(implied_margin - margin) <= 0.25
        ratio_close = expected != 0 and 0.5 <= (candidate / expected) <= 2.0
        if margin_close or ratio_close:
            return candidate, False
    return expected, True


# -----------------------------------
# EBIT reconstruction (Commit O, 21 Sep 2026; replaced by Commit Q, 21 Sep
# 2026, owner-reported, after the dry-run audit tool Commit O itself
# shipped was run against real production data).
#
# Commit O's original formula (EBIT = Pretax - Net Non Operating Interest
# Income Expense - Other Income Expense - Total Unusual Items) was
# confirmed correct on SUL.AX/JBH.AX but proved UNSAFE at scale once
# audited against real tickers: one-off items leaked straight into
# "EBIT" (ECHO -91m -> 17.4bn; ORA.AX 63m -> 1.0bn; KHC 4.6bn -> 14.0bn;
# CNC -312m -> 5.4bn), plausible-looking US names moved even though their
# Operating Income was already correct (JNJ, DAL, SPG, WDC), and some
# results were outright impossible (CSL.AX 4.35bn -> 16.7bn; LITE ROIC
# 159%). Working theory: yfinance's "Other Income Expense" row can
# already CONTAIN "Total Unusual Items" for some filers, so subtracting
# both independently double-counted a write-down/one-off, inflating the
# "derived" figure by exactly that amount.
#
# Commit Q's fix: never subtract Total Unusual Items at all, and never
# trust the Pretax-based arithmetic as EBIT directly - use it only to
# VERIFY which of two independently-reported figures (yfinance's own
# Operating Income, or that + Reconciled Depreciation) is the real one,
# then use THAT reported figure as EBIT. Per ticker-year:
#   P = Pretax Income - Net Non Operating Interest Income Expense -
#       Other Income Expense   (a TEST value only under Commit Q - never
#       used as EBIT itself there, which is exactly what let one-off
#       items leak into Commit O's numbers; Commit 2 below changes this)
#   OI = yfinance's own "Operating Income" row
#   DA = "Reconciled Depreciation" row
#   - |P - OI| <= 3% of |P| -> no bug this year -> EBIT = OI.
#   - |P - (OI + DA)| <= 3% of |P| -> the D&A double-count is confirmed
#     for this year -> EBIT = OI + DA. OI and DA are both themselves
#     operating figures with no one-off/asset-sale/write-down content,
#     so a P-vs-(OI+DA) match can't be produced by a one-off leaking in
#     the way P-vs-OI-alone could - the reconciliation TEST catches the
#     real bug (SUL.AX FY23: 93.0+329.4=422.4, JBH.AX FY23:
#     543.5+222.3=765.8) without ever adopting P's own arithmetic
#     (which is what let ECHO/ORA/KHC/CNC's one-offs through under
#     Commit O).
#   - Neither -> EBIT = OI unchanged, flagged "operating income
#     unverified - no correction applied" - this is the honest,
#     conservative default for a year Commit Q can't explain, rather
#     than guessing.
#
# Commit Q's own ticker-level gate (owner-reported, 23 Sep 2026, REMOVED
# by Commit 2 - see ebit_year_rows()'s own docstring for the replacement
# per-year rule): Commit Q only ever applied the OI+DA correction to a
# ticker if the match held for BOTH the newest year AND at least 2
# other years, on the theory that a single matching year could be
# coincidence. That bar is exactly what rejected XRO.AX: yfinance only
# begins reporting Cost of Revenue for XRO from FY2025, so the
# statement's own SHAPE changes mid-history and the OI+DA identity can
# only ever appear in the years AFTER that change (FY2026/FY2025) - two
# years, not three, so Commit Q's gate kept XRO's whole series on raw
# OI, including FY2026's OI of -15.39m for a company that actually
# earned ~304m at the operating line (P = 283.30+55.96-35.46=303.80,
# matching FY2026's own OI+DA of 303.80 exactly) - driving XRO's ROIC to
# -0.2% and its Moat score to 0.
#
# Commit 2's fix: move the decision from per-TICKER to per-YEAR. Every
# year stands on its own reconciliation test again its OWN pretax
# income - a year that matches EITHER identity uses P directly as EBIT
# (not OI or OI+DA separately - a match means P, OI and OI+DA are all
# within 3% of each other by construction, so there is nothing left to
# choose between; P is simply the actual reconciled figure). A year
# that matches neither still uses raw OI, unchanged, exactly as Commit Q
# already did - the honest, conservative default for a year this can't
# explain. Commit P's original "never mix a verified figure with a raw
# one within the same ticker" principle still holds exactly as written -
# an unverified year is NEVER promoted to use P, whatever its neighbours
# did - but the corollary Commit Q layered on top of it (a ticker must
# clear a 3-year bar before ANY year gets to use its own verified
# figure) is gone: mixing two VERIFIED years that happened to match
# DIFFERENT identities (one year via matches_oi, another via matches_
# oi_plus_da) is safe, because each was independently reconciled against
# its own year's pretax income - it was never the kind of verified/raw
# mixing Commit P's rule was written to prevent. XRO's four years now
# read: FY2026 matches_oi_plus_da (P=303.80), FY2025 matches_oi_plus_da
# (P=325.92), FY2024 matches_oi (P=237.32, ~= OI 237.31), FY2023
# matches_oi (P=74.36, ~= OI 74.37) - all four verify, on two different
# identities, and Commit 2's per-year rule lets every one of them use
# its own reconciled P.
#
# yfinance's own "EBIT" row is still not a substitute for OI+DA: it's
# Pretax + "Interest Expense", and that "Interest Expense" row excludes
# lease interest (SUL.AX: 4.2 vs a real net interest figure of 43.2) -
# inconsistent with invested capital elsewhere in this codebase, which
# already includes lease liabilities.
#
# Financials mode (banks/insurers) is excluded from this formula
# entirely - interest income/expense IS a bank's business, not a
# non-operating add-back. Callers pass is_financials=True to always get
# the raw yfinance Operating Income back, regardless of the switch below.
#
# Switched by a Railway env var rather than a code change, so it can be
# turned on/off without a redeploy - default OFF (unset), so nothing on
# the live site changes until this is explicitly flipped. See this
# module's own ENGINE_VERSION and moat_engine.MOAT_ENGINE_VERSION for the
# cache-invalidation side, and nightly_scan.py's
# check_ebit_switch_flip() for the "takes effect same night" mechanics.
# -----------------------------------

EBIT_FROM_PRETAX = os.environ.get("EBIT_FROM_PRETAX") == "1"

# 3% of |P| - see the module comment above. Applied identically to both
# the "matches OI" and "matches OI+DA" comparisons.
_EBIT_VERIFY_TOLERANCE_PCT = 0.03

# Commit 2: a separate, TIGHTER bar than the 3% verify tolerance above -
# used only to derive ticker_corrected (see ebit_year_rows()'s own
# docstring), which answers "did the correction move a real number",
# not "did a year verify at all" (a year can verify via matches_oi
# while already numerically equal to OI, in which case nothing actually
# changed for it and it shouldn't count as "corrected").
_EBIT_MATERIALITY_TOLERANCE_PCT = 0.01


def _ac_is_financials(info, ticker=None):
    """Addendum 2 item 2 (5 Oct 2026, Director-directed): routed through
    financials_classifier.is_financials() - the ONE classifier Commit 3
    of instruction_financials_income_store_and_top200_guard.md already
    made moat_engine._is_financials() and fcf_valuation_engine use, so
    the Compounder View now agrees with the Scanner and Deep Dive for
    an overridden ticker (e.g. V, in financials_classifier.py's own
    _OVERRIDE_OUT_TICKERS) in both switch states, instead of silently
    keeping its own stale copy of the sector/industry rule.

    `ticker`: optional, passed straight through to financials_
    classifier.is_financials() for its switch-gated override table -
    None (a call site with no ticker handy) means the override table
    never applies even with the switch on, same as every other caller
    of that function. financials_classifier.py has zero project
    imports, so this import can never be circular (unlike importing
    moat_engine, which already imports this module as `_ace`)."""
    return financials_classifier.is_financials(info, ticker=ticker)


def _matches_within_tolerance(p_test, candidate):
    """True if |p_test - candidate| <= _EBIT_VERIFY_TOLERANCE_PCT * |p_test|.
    Tolerance is always relative to p_test's own magnitude (the TEST
    anchor), per Commit Q's spec, on both the "matches OI" and "matches
    OI+DA" comparisons. False (never a match) if either side is None, or
    if p_test is 0 (a 3%-of-zero tolerance can only ever match candidate
    exactly, which is a fine, unsurprising outcome to fall out of the
    same formula rather than a special case worth branching on)."""
    if p_test is None or candidate is None:
        return False
    return abs(p_test - candidate) <= _EBIT_VERIFY_TOLERANCE_PCT * abs(p_test)


def ebit_year_rows(bundle, is_financials, force_switch=None, flags=None):
    """{year_label: {...}} for every year the income statement has a
    Pretax Income figure for, newest-first insertion order. Always
    computed in full (even when the EBIT_FROM_PRETAX switch is off, or
    is_financials=True) so the moat diagnostics panel and the Admin
    Dashboard audit tool can show old-vs-new for every ticker regardless
    of the switch's current state - only the "ebit" field (the value that
    actually feeds the rest of the site) depends on switch/mode.

    `force_switch`: None (default) reads the live EBIT_FROM_PRETAX env
    flag, exactly like every real site call path. True/False overrides it
    for this call ONLY, without touching the module-level global - this
    is what lets the Admin Dashboard's dry-run audit compute an "as if
    switch were ON" result side-by-side with the real "as if switch were
    OFF" result, safely, even while other concurrent Streamlit sessions
    (this is a live multi-user site) are being served by this same
    module's functions reading the real, unmutated global.

    `flags`: None (default) - no side effects, safe for any caller that
    doesn't keep a free-text flags list (this module's own
    _build_fundamentals/_build_cost_of_capital, for instance). Pass a
    list (e.g. moat_engine.py's own `flags` accumulator) to have a
    human-readable line appended for every year whose own P-vs-OI and
    P-vs-(OI+DA) tests both miss ("unverified") - the caller decides
    whether that's worth surfacing, this function never assumes.

    Fields per year (see the module comment above for the full formula
    and its Commit O -> Commit Q -> Commit 2 history):
      pretax_income, net_interest, other_income - the test formula's own
        inputs, read as yfinance reports them (sign convention as filed
        - net_interest is typically negative when it's a net expense).
      total_unusual_items - diagnostic only, NOT used anywhere in the
        formula since Commit Q (the working theory for Commit O's false
        positives was exactly that this row's content can already be
        embedded in other_income for some filers - subtracting it a
        second time is what leaked one-offs into "EBIT"). Kept here only
        so the owner can still eyeball it against a flagged/unverified
        year in the diagnostics panel.
      reconciled_depreciation - the D&A add-back; part of the OI+DA
        candidate this year's own p_test is checked against (see below).
      operating_income_yf - yfinance's own "Operating Income" row,
        unmodified.
      p_test - pretax_income - net_interest - other_income. The RECONCILED
        figure once a year's own test confirms it (see "ebit" below) -
        "p_test" (not renamed to something like "reconciled_ebit") purely
        so every earlier commit's own comments referencing this field by
        name stay accurate. None when pretax_income is missing for that
        year.
      oi_plus_da - operating_income_yf + reconciled_depreciation, or
        None if either is unavailable that year.
      year_status - "matches_oi" (p_test agrees with operating_income_yf
        within 3% - no bug this year), "matches_oi_plus_da" (p_test
        agrees with oi_plus_da within 3% - the D&A double-count is
        confirmed for this specific year), "unverified" (p_test could be
        computed but matches neither - flagged, EBIT stays at OI for
        this year), or "no_data" (p_test itself couldn't be computed -
        no Pretax Income on file for this year; EBIT also stays at OI,
        same as "unverified" - there's simply nothing to test it with).
      ticker_corrected - Commit 2 (23 Sep 2026, owner-reported): DERIVED,
        for reporting only - it no longer gates anything (see below for
        why the ticker-level gate itself is gone). The SAME value on
        every year's row for this ticker: True when at least one year
        verified (year_status is "matches_oi" or "matches_oi_plus_da")
        AND at least one of those verified years' own ebit differs from
        its own operating_income_yf by more than 1% - i.e. the
        correction actually moved a real number, not just "a year
        happened to verify while already agreeing with OI to begin
        with". Kept under this field name (not renamed) so the Admin
        Dashboard audit and the moat diagnostics panel, both built
        against Commit Q's shape, keep reading it unchanged.
      ebit - the value callers should actually use, decided PER YEAR
        (Commit 2 - see the module comment above for why Commit Q's own
        ticker-level "3 years must match" gate is gone):
          - year_status is "matches_oi" or "matches_oi_plus_da" -> ebit
            = p_test. Both branches assign the SAME expression
            (p_test), not operating_income_yf/oi_plus_da separately -
            by construction, a match means p_test is already within 3%
            of whichever one it matched, so there is nothing left to
            choose between; p_test is simply the actual reconciled
            figure for that year.
          - year_status is "unverified" or "no_data" -> ebit =
            operating_income_yf, unchanged (None if that row itself
            isn't on file for this year - dropped, never guessed).
        Verification is only ever applied when the switch is genuinely
        enabled (EBIT_FROM_PRETAX on and not is_financials); with it
        off, every year's ebit is operating_income_yf regardless of
        year_status - byte-identical to pre-Commit-O behaviour, exactly
        as when the switch was off under Commit Q."""
    income = bundle.get("income")
    if income is None or getattr(income, "empty", True):
        return {}

    op_yf_s = dict(_series(income, "operating_income"))
    pretax_s = dict(_series(income, "pretax_income"))
    interest_s = dict(_series(income, "net_non_operating_interest"))
    other_s = dict(_series(income, "other_income_expense"))
    unusual_s = dict(_series(income, "total_unusual_items"))
    depr_s = dict(_series(income, "reconciled_depreciation"))

    years = [y for y, _ in _series(income, "pretax_income")]
    if not years:
        years = [y for y, _ in _series(income, "operating_income")]

    switch_on = EBIT_FROM_PRETAX if force_switch is None else force_switch
    verify_enabled = bool(switch_on) and not is_financials

    out = {}
    for y in years:
        pretax = pretax_s.get(y)
        op_yf = op_yf_s.get(y)
        net_interest = interest_s.get(y)
        other_income = other_s.get(y)
        da = depr_s.get(y)

        p_test = None
        if pretax is not None:
            p_test = pretax - (net_interest or 0.0) - (other_income or 0.0)

        oi_plus_da = (op_yf + da) if (op_yf is not None and da is not None) else None

        if p_test is None:
            year_status = "no_data"
        elif _matches_within_tolerance(p_test, op_yf):
            year_status = "matches_oi"
        elif _matches_within_tolerance(p_test, oi_plus_da):
            year_status = "matches_oi_plus_da"
        else:
            year_status = "unverified"

        # Commit 2: per-YEAR decision - both matching statuses use
        # p_test (identical by construction, see the docstring above);
        # an unverified/no_data year keeps raw OI, exactly as Commit Q
        # already did for any year it couldn't explain.
        if verify_enabled and year_status in ("matches_oi", "matches_oi_plus_da"):
            ebit = p_test
        else:
            ebit = op_yf
            if verify_enabled and year_status == "unverified" and flags is not None:
                flags.append(
                    f"EBIT: {y} operating income unverified - no correction applied "
                    f"(matches neither yfinance's Operating Income nor Operating Income + "
                    f"Reconciled Depreciation within {_EBIT_VERIFY_TOLERANCE_PCT:.0%} of the "
                    f"Pretax-based test value)"
                )

        out[y] = {
            "pretax_income": pretax,
            "net_interest": net_interest,
            "other_income": other_income,
            "total_unusual_items": unusual_s.get(y),
            "reconciled_depreciation": da,
            "operating_income_yf": op_yf,
            "p_test": p_test,
            "oi_plus_da": oi_plus_da,
            "year_status": year_status,
            "ebit": ebit,
        }

    # Commit 2: ticker_corrected is now DERIVED for reporting only (see
    # the docstring above) - at least one year verified, AND at least
    # one of those verified years' ebit materially differs (>1%) from
    # its own raw operating_income_yf. 1% here is deliberately tighter
    # than the 3% VERIFY tolerance above - this is answering "did the
    # correction move a real number", not "did a year verify at all"
    # (a year can verify via matches_oi while already equal to OI, in
    # which case nothing actually changed for it).
    ticker_corrected = False
    if verify_enabled:
        for y in years:
            r = out[y]
            if r["year_status"] not in ("matches_oi", "matches_oi_plus_da"):
                continue
            oi, ebit = r["operating_income_yf"], r["ebit"]
            if oi is None or ebit is None:
                continue
            differs = (ebit != 0) if oi == 0 else (abs(ebit - oi) > _EBIT_MATERIALITY_TOLERANCE_PCT * abs(oi))
            if differs:
                ticker_corrected = True
                break

    for y in years:
        out[y]["ticker_corrected"] = ticker_corrected

    return out


def ebit_series(bundle, is_financials, force_switch=None, flags=None):
    """[(year_label, ebit_or_None), ...] newest-first - drop-in
    replacement for `_series(income, "operating_income")` at every NOPAT/
    ROIC/margin call site in this module and moat_engine.py. Thin
    wrapper over ebit_year_rows() returning just the "ebit" field.
    `force_switch`/`flags`: see ebit_year_rows()."""
    return [(y, r["ebit"]) for y, r in ebit_year_rows(bundle, is_financials, force_switch=force_switch, flags=flags).items()]


def ebit_ttm(bundle, is_financials, revenue=None, info=None, force_switch=None, flags=None):
    """(ebit_value_or_None, estimated) - the TTM figure every caller that
    used to do `_plausible_operating_income(_latest(income,
    "operating_income"), revenue, info)` should call instead.

    Walks ebit_year_rows()'s per-year "ebit" field newest-first and
    returns the first non-None value (estimated=False). Since Commit 2
    decides ebit per YEAR (see ebit_year_rows()), the newest year almost
    always has a usable ebit - a verified year's ebit is p_test, which
    can only be None if pretax_income itself is missing (year_status
    "no_data"), and an unverified/no_data year's ebit is raw
    operating_income_yf, which is None only when that row itself isn't
    on file. So this only ever needs to skip forward past a newest year
    whose OWN raw inputs are missing, exactly as before Commit 2. If the
    picked year isn't the newest, `flags` (if given) gets a line naming
    which year TTM actually came from and why - Commit 2 additionally
    names the newest year's own year_status when it's "unverified" or
    "no_data" (the situation that actually forces this fallback under
    the new per-year rule - a verified newest year's ebit is never None
    in the first place), so the reader isn't left thinking a year that
    genuinely reconciled somehow still went missing.

    If no year has a usable "ebit" at all (no income statement, or the
    raw Operating Income row is missing for every year on file), falls
    through to the exact same _latest(income,"operating_income") +
    _plausible_operating_income() path this module used before the
    EBIT_FROM_PRETAX feature existed at all.
    `force_switch`/`flags`: see ebit_year_rows()."""
    income = bundle.get("income")
    rows = ebit_year_rows(bundle, is_financials, force_switch=force_switch, flags=flags)
    years_desc = list(rows.keys())  # newest-first, insertion order matches ebit_year_rows()
    for y in years_desc:
        if rows[y]["ebit"] is not None:
            if y != years_desc[0] and flags is not None:
                # Commit 2: under the per-year rule, a VERIFIED year's
                # ebit is p_test, which is only None when pretax_income
                # itself is missing - but that's exactly year_status
                # "no_data", not "matches_oi"/"matches_oi_plus_da". So
                # the newest year is skipped here ONLY when it's
                # unverified/no_data AND its own raw Operating Income is
                # ALSO missing - a verified newest year's ebit can never
                # be None in the first place. Named explicitly so the
                # reader isn't left thinking a year that genuinely
                # reconciled somehow still went missing.
                newest = years_desc[0]
                status_note = (
                    "is unverified - matches neither identity"
                    if rows[newest]["year_status"] == "unverified"
                    else "has no Pretax Income on file to test against"
                )
                flags.append(
                    f"EBIT: TTM figure taken from {y}, not the newest year {newest} - "
                    f"{newest} {status_note}, and its own Operating Income figure is "
                    f"also missing"
                )
            return rows[y]["ebit"], False
    raw = _latest(income, "operating_income")
    if revenue is None:
        revenue = _latest(income, "revenue")
    if info is None:
        info = bundle.get("info")
    return _plausible_operating_income(raw, revenue, info)


# TASK 34 (Director-directed, owner-reported, 5 Nov 2026, MFF.AX live
# case): a Listed Investment Company (and, in principle, any ticker
# whose statements genuinely carry near-zero EBIT) reports almost no
# "Operating Income" - profit flows through net income/investment
# gains instead. A near-zero EBIT divided into anything (NOPAT/
# invested capital for ROIC, EBIT itself for Operating Income Ratio,
# FCF/EBIT for EBIT to FCF Conversion) produces a 0.0%/absurd-percent
# reading that looks like a real measurement but isn't one - confirmed
# on MFF.AX: ROIC 0.0%, Operating Income Ratio 0.0%, EBIT to FCF
# Conversion 89,368%, all three following directly from one near-zero
# EBIT input. "Near zero" is relative to revenue (1% - comfortably
# below even a genuinely thin-margin operating company's real EBIT
# margin) when revenue is on file; an absolute near-exact-zero floor
# otherwise (an LIC's own "revenue" row can be as sparse as its EBIT
# row), so a real, if unusually thin, operating margin is never
# mistaken for "no EBIT at all".
_EBIT_NEAR_ZERO_REVENUE_PCT = 0.01
_EBIT_NEAR_ZERO_ABS_FLOOR = 1e-6


def _ebit_near_zero(operating_income, revenue):
    if operating_income is None:
        return False
    if revenue:
        return abs(operating_income) < _EBIT_NEAR_ZERO_REVENUE_PCT * abs(revenue)
    return abs(operating_income) < _EBIT_NEAR_ZERO_ABS_FLOOR


# TASK 104 (Director-directed, 18 Dec 2026) - Incremental Operating
# Margin (IOM): how much of each extra dollar of sales became extra
# operating profit, over a 3-fiscal-year window (2 if only 3 annual
# columns exist; no value with fewer). ONE shared calculation,
# consumed by Deep Dive's Fundamentals section, a Rising Stars card
# stat, and the Admin Dashboard's own test section - never a second,
# independently re-derived copy.
#
# "Revenue changed by less than 5% of the earlier revenue" is checked
# first (the most unstable case - near-zero/near-zero), then "sales
# fell" (any OTHER negative revenue change), then operating-income
# estimated/one-off, then a >30% share-count change - first match wins,
# matching the Director's own spec order.
_IOM_REVENUE_BARELY_CHANGED_PCT = 0.05
_IOM_SHARE_COUNT_CHANGE_PCT = 0.30
# Director review (18 Dec 2026): a year's total_unusual_items is
# "one-off" only when it's LARGE relative to that year's own
# operating income - not merely nonzero (see _year_has_large_
# unusual_items()'s own comment for the full root cause).
_IOM_UNUSUAL_ITEMS_PCT = 0.10


def incremental_operating_margin(bundle, ticker=None):
    """{"value": float_or_None, "color": "red"/"amber"/"green"/None,
    "current_margin": float_or_None, "misleading": bool,
    "note": str_or_None, "years_used": (latest_year, compare_year)_or_
    None, "financials_mode": bool, "inputs": {...}} - ALWAYS a dict
    (never None), so every caller can uniformly check result["value"]
    is None to mean "hide/no card" (financials-mode, fewer than 3
    annual columns, a missing figure for either year, or a zero
    revenue delta that would divide by zero).

    value = (operating income latest FY - operating income N FY
    earlier) / (revenue latest FY - revenue N FY earlier), N=3 when at
    least 4 annual columns exist, N=2 when exactly 3 do. Operating
    income/revenue are read from the bundle's OWN (already currency-
    converted) income statement - the SAME _ROW_ALIASES "operating_
    income"/"revenue" rows every other Fundamentals metric in this
    file reads, via _series() - no new Yahoo call.

    `color` (current_margin's own sign decides which rule applies,
    per the Director's own spec):
      current_margin > 0 (profitable): green if value >= current_margin
        (new sales more profitable, margins widening), amber if
        0 <= value < current_margin, red if value < 0.
      current_margin <= 0 (loss-making, or revenue_latest is 0 so
        current_margin can't be computed at all -> None): green if
        value > 0 (losses shrink as it grows), red if value <= 0.
    `color` is always the UNFLAGGED verdict a reader would get from
    the value alone - `misleading`/`note` are reported separately so
    a caller (the Admin Dashboard test in particular) can see both;
    the public-facing Deep Dive/Rising Stars renderers are the ones
    that choose to show grey+asterisk+note INSTEAD of `color` when
    `misleading` is True, never this function itself.

    `financials_mode` is True for a bank/insurer (financials_
    classifier.is_financials(), the SAME existing financials-path
    check every other financials-gated Fundamentals metric in this
    file already uses) - `value` is always None in that case, so the
    indicator is hidden exactly like those other metrics."""
    info = bundle.get("info") or {}
    is_financials = _ac_is_financials(info, ticker=ticker)
    _none_result = {
        "value": None, "color": None, "current_margin": None, "misleading": False,
        "note": None, "years_used": None, "financials_mode": is_financials, "inputs": {},
    }
    if is_financials:
        return _none_result

    income = bundle.get("income")
    if income is None or getattr(income, "empty", True):
        return _none_result

    years = _statement_years(income)
    n_years = len(years)
    if n_years < 3:
        return _none_result
    compare_idx = 3 if n_years >= 4 else 2

    oi_by_year = dict(_series(income, "operating_income"))
    rev_by_year = dict(_series(income, "revenue"))
    latest_year, compare_year = years[0], years[compare_idx]

    oi_latest = oi_by_year.get(latest_year)
    oi_compare = oi_by_year.get(compare_year)
    rev_latest = rev_by_year.get(latest_year)
    rev_compare = rev_by_year.get(compare_year)
    if None in (oi_latest, oi_compare, rev_latest, rev_compare):
        return _none_result

    delta_rev = rev_latest - rev_compare
    delta_oi = oi_latest - oi_compare
    if delta_rev == 0:
        return _none_result

    value = delta_oi / delta_rev
    current_margin = (oi_latest / rev_latest) if rev_latest else None

    if current_margin is None:
        color = None
    elif current_margin > 0:
        color = "red" if value < 0 else ("amber" if value < current_margin else "green")
    else:
        color = "green" if value > 0 else "red"

    misleading, note = False, None
    if abs(delta_rev) < _IOM_REVENUE_BARELY_CHANGED_PCT * abs(rev_compare):
        misleading, note = True, "Sales barely changed, so this ratio is unstable."
    elif delta_rev < 0:
        misleading, note = True, "Sales fell; read as profit lost per dollar of sales lost."
    else:
        year_rows = ebit_year_rows(bundle, is_financials)

        def _year_has_large_unusual_items(year_label, oi_value):
            # Director review (18 Dec 2026): "unverified"/"no_data"
            # mean the pretax reconciliation couldn't run or didn't
            # match - NOT that this year's operating income is a
            # one-off/estimate (ebit_year_rows()'s own docstring says
            # total_unusual_items is diagnostic only). Most real
            # companies report SOME small unusual item, so the
            # original "any nonzero total_unusual_items" check fired
            # for almost everyone. Now flags only when the unusual
            # item is itself LARGE relative to that year's own
            # operating income (>10%) - year_status is never
            # consulted at all any more.
            row = year_rows.get(year_label) or {}
            unusual = row.get("total_unusual_items")
            if not unusual or not oi_value:
                return False
            return abs(unusual) > _IOM_UNUSUAL_ITEMS_PCT * abs(oi_value)

        if _year_has_large_unusual_items(latest_year, oi_latest) or _year_has_large_unusual_items(compare_year, oi_compare):
            misleading, note = True, "Operating profit includes one-off items."
        else:
            balance = bundle.get("balance")
            shares_by_year = dict(_series(balance, "ordinary_shares_number")) if balance is not None else {}
            shares_latest = shares_by_year.get(latest_year)
            shares_compare = shares_by_year.get(compare_year)
            if shares_latest and shares_compare:
                if abs(shares_latest / shares_compare - 1.0) > _IOM_SHARE_COUNT_CHANGE_PCT:
                    misleading, note = True, "Company size changed a lot, possibly through a merger."

    return {
        "value": value, "color": color, "current_margin": current_margin,
        "misleading": misleading, "note": note, "years_used": (latest_year, compare_year),
        "financials_mode": False,
        "inputs": {
            "operating_income_latest": oi_latest, "operating_income_compare": oi_compare,
            "revenue_latest": rev_latest, "revenue_compare": rev_compare,
        },
    }


def _statement_col_dates(df):
    """[(column_label, datetime.date), ...] for statement columns whose
    label carries a parseable YYYY-MM-DD end date, newest first. Column
    labels look like '2026-06-30 00:00:00' (yfinance) or '2026-06-30'
    (EODHD/cache round-trip)."""
    out = []
    if df is None or getattr(df, "empty", True):
        return out
    for c in df.columns:
        m = re.search(r"((?:19|20)\d{2})-(\d{2})-(\d{2})", str(c))
        if not m:
            continue
        try:
            out.append((c, datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))))
        except ValueError:
            continue
    out.sort(key=lambda t: t[1], reverse=True)
    return out


def _sum_q_row(income_q, key, cols):
    """Sum a mapped row over the given quarterly columns; None if the row
    is missing or any cell in the window is missing (a partial sum would
    silently understate a trailing-twelve-month figure)."""
    row = _find_row(income_q, _ROW_ALIASES.get(key, [key]))
    if row is None:
        return None
    total = 0.0
    for c, _ in cols:
        try:
            v = income_q.loc[row][c]
        except Exception:
            return None
        if v is None or (isinstance(v, float) and v != v):
            return None
        total += float(v)
    return total


def _q_row_value(income_q, key, col):
    """Single cell of a mapped row at one quarterly column; None if the
    row or cell is missing."""
    row = _find_row(income_q, _ROW_ALIASES.get(key, [key]))
    if row is None:
        return None
    try:
        v = income_q.loc[row][col]
    except Exception:
        return None
    if v is None or (isinstance(v, float) and v != v):
        return None
    return float(v)


def _half_year_cumulative_ttm(income_q, q_cols, last_annual_end=None, current_shares=None, balance_df=None,
                               share_factor=1.0):
    """TTM basic EPS for a half-yearly (ASX-style) reporter, reconstructed
    correctly from CUMULATIVE columns - or None when there isn't enough
    to work with (see _eps_ttm: for this reporting cadence, unlike a true
    discrete-quarter reporter, there is no safe fallback when this
    returns None - every column here is cumulative, so naively summing
    two of them is never correct, only sometimes wrong by more).

    yfinance's "quarterly" statement for a half-yearly reporter isn't
    made of independent discrete slices: each column is cumulative SINCE
    THAT FISCAL YEAR'S START - a 6-month total at the interim mark, a
    12-month total at the full-year close. (An earlier pass here cited
    specific CPU.AX column values as "confirmed" - a live diagnostic run
    on 2026-08-29 found CPU.AX's quarterly income statement actually came
    back EMPTY that day (q_cols=[], meta flag "quarterly_income_unavailable"),
    so this function was never even reached for CPU.AX and those numbers
    were never verified against real data. CPU.AX's actual TTM EPS bug
    turned out to be unrelated to this function entirely - see
    fundamentals_data.get_bundle()'s currency-conversion fix. This
    function's calendar-based classification is left in place as
    correct, defensive handling for the tickers where quarterly data IS
    available - it just wasn't CPU.AX's bug.)

    Bug fix: this used to classify the newest column by the RATIO of its
    value against the column before it (~1.5x-3.0x of its predecessor ->
    a full-year total; otherwise -> a fresh interim). That band is an
    assumption about a company's own H1-vs-H2 (or FY-vs-H1) split, and
    ordinary business reality - an uneven half, a one-off item, a weak
    or strong period on either side - can push the ratio outside it for
    reasons that have nothing to do with which case actually applies.
    When that happened, the function returned None and the caller fell
    straight through into the exact double-counting sum-of-both-columns
    bug this function exists to prevent (confirmed: CPU.AX's own ratio
    landed just above the 3.0x ceiling and hit this path).

    Classification is now by CALENDAR POSITION against the last ANNUAL
    column on file (`last_annual_end`), which is deterministic rather
    than sensitive to how the two halves happened to compare in size:
      * the newest column's period-end is ~12 months (330-400 days,
        tolerant of reporting-date drift) after the last annual column's
        end date -> the newest column is itself a new full fiscal year's
        cumulative total (its predecessor is that same year's own first
        half) -> TTM is that column's value ALONE, no summing.
      * ~6 months (150-215 days) after it -> the newest column is a
        fresh interim for a year that hasn't closed yet, and the
        predecessor is LAST year's full cumulative total -> TTM = newest
        interim + (last year's total - last year's own interim), i.e.
        this half plus the discrete other half of the trailing year
        (needs a 3rd column for that last term).
      * a gap in neither window -> don't guess, return None.
    Only when there's no annual column at all to anchor on
    (`last_annual_end` is None) does this fall back to the old
    value-ratio heuristic as a last resort, rather than as the primary
    signal.

    TASK 94 (4 Dec 2026): every quarterly EPS read here now goes
    through _resolve_eps_at_col() (the shared resolver - see this
    module's own TASK 94 comment above _eps_series_detailed()) instead
    of reading the "Basic EPS" row directly, so a half-yearly reporter
    whose quarterly statement has no reported EPS row still gets a
    real TTM reconstruction. Returns (value_or_None, flagged): flagged
    is True iff any column this function actually used had to fall
    through to the resolver's current-shares tier. `share_factor`
    (TASK 94d, item 2): threaded straight through to every
    _resolve_eps_at_col() call below - see that function's own
    docstring."""
    if len(q_cols) < 2:
        return None, False
    newest, prior = q_cols[0], q_cols[1]
    v_newest, m_newest = _resolve_eps_at_col(income_q, newest[0], current_shares=current_shares,
                                              balance_df=balance_df, share_factor=share_factor)
    v_prior, m_prior = _resolve_eps_at_col(income_q, prior[0], current_shares=current_shares,
                                            balance_df=balance_df, share_factor=share_factor)
    if v_newest is None or v_prior is None:
        return None, False
    flagged = m_newest == "computed_current_shares" or m_prior == "computed_current_shares"

    def _reconstruct_interim():
        nonlocal flagged
        if len(q_cols) < 3:
            return None
        v_prior_prior, m_prior_prior = _resolve_eps_at_col(
            income_q, q_cols[2][0], current_shares=current_shares, balance_df=balance_df, share_factor=share_factor)
        if v_prior_prior is None:
            return None
        if m_prior_prior == "computed_current_shares":
            flagged = True
        return v_newest + (v_prior - v_prior_prior)

    if last_annual_end is not None:
        gap = (newest[1] - last_annual_end).days
        if 330 <= gap <= 400:
            return v_newest, flagged
        if 150 <= gap <= 215:
            return _reconstruct_interim(), flagged
        # Doesn't match either recognizable shape against the known
        # annual close - don't guess, let the caller fall back.
        return None, False

    if v_prior == 0:
        return None, False
    ratio = v_newest / v_prior
    if 1.5 <= ratio <= 3.0:
        return v_newest, flagged
    if ratio < 0 or ratio > 3.0:
        # Doesn't match either recognizable shape (e.g. a loss period
        # flipping the sign) - don't guess, let the caller fall back.
        return None, False
    return _reconstruct_interim(), flagged


def _ttm_overlaps_latest_fy(bundle):
    """True when this bundle's TTM figures aren't built from genuinely
    fresher quarterly data than the latest annual column - the SAME
    "no fresher quarter than the newest annual column" condition _eps_
    ttm() itself already checks (see that function's own docstring):
    no quarterly columns at all, or the newest quarterly column isn't
    actually newer than the newest annual one. In that case, whatever
    _eps_ttm()/_dividend_ttm() return is a fallback read of the SAME
    period the latest fiscal-year column already covers, not a
    genuinely distinct trailing-twelve-month window.

    B2.2/B2.3 fix (27 Sep 2026, owner-directed): a caller building a
    multi-period series from both a "TTM" figure and a sum over fiscal
    years (Retained Earnings' Value Created windows, EPS growth
    averages) must check this before treating both as independent data
    points, or it silently double-counts one real year of reported
    earnings as if it were two. Shared here (rather than re-derived in
    each caller) so both fixes stay consistent with each other and
    with _eps_ttm()'s own fallback condition."""
    income_q = bundle.get("income_q")
    q_cols = _statement_col_dates(income_q)
    a_cols = _statement_col_dates(bundle.get("income"))
    return (not q_cols) or (bool(a_cols) and q_cols[0][1] <= a_cols[0][1])


def _eps_ttm(bundle, ticker=None):
    """(value, flagged). Thin wrapper over _eps_ttm_core() below - see
    that function's own docstring for the full TTM-resolution logic.
    Kept at this same 2-tuple signature (TASK 94a, Director review, 4
    Dec 2026) so every existing caller - there are several, across
    this module, fundamentals_data.py and app.py - keeps working
    completely unchanged; a caller that also needs the share-class/
    ADR basis-mismatch result (or TASK 94d's own "displayed Yahoo's
    reported trailing EPS" reason) on its own (not folded into
    `flagged`) calls _eps_ttm_core() directly instead."""
    value, flagged, _basis_mismatch, _used_reported_ttm = _eps_ttm_core(bundle, ticker=ticker)
    return value, flagged


def _eps_ttm_core(bundle, ticker=None):
    """(value, flagged, basis_mismatch, used_reported_ttm). The TTM EPS
    every TTM-consuming metric uses - the real implementation; _eps_
    ttm() above is a thin 2-tuple wrapper over this for backward
    compatibility.

    TASK 94d (Director-directed, owner priority, 4 Dec 2026):
    `used_reported_ttm` is True when the quarterly sum/half-year
    reconstruction was flagged ONLY because a quarter fell to the
    "computed_current_shares" tier (never because of a short window or
    stale annual data) AND info["trailingEps"] is present - this
    codebase has no quarterly balance sheet, so a quarter with no
    reported EPS/avg-shares row and no matching period-end balance
    date ALWAYS falls to that tier, which previously flagged every
    such TTM bar red even though Yahoo's own trailingEps (unlike the
    withheld per-share statement rows - see TASK 94c) IS available to
    Railway. When this fires, `value` is trailingEps itself (not the
    current-shares approximation) and `flagged` is False for this
    reason alone - but the basis-mismatch guard below still compares
    the GENUINELY COMPUTED quarterly sum against trailingEps (never
    trailingEps against itself), so a real share-class/ADR mismatch
    still flags red exactly as before.

    TASK 94a (Director review, 4 Dec 2026): `basis_mismatch` is the
    share-class/ADR guard's own result ON ITS OWN, separate from
    `flagged` (which also folds in every OTHER reason this TTM figure
    might be flagged - stale annual data, a short quarterly window,
    etc.). Factored out so a caller that needs to know SPECIFICALLY
    whether the per-share basis itself is suspect (to also mark the
    fiscal-year EPS series/averages/Retained-Earnings horizons as
    estimated wherever they're shown - see _eps_series_estimated()
    below) doesn't have to re-derive this same comparison a second
    time, nor guess at it from `flagged` alone (which doesn't
    distinguish WHY it fired).

    `ticker` is accepted (and otherwise unused) only as a ready hook for a
    future ticker-gated diagnostic print, the way CPU.AX's TTM EPS bug was
    root-caused on 2026-08-29 - see fundamentals_data.get_bundle()'s
    currency-conversion comment for what that investigation actually
    found (info["trailingEps"] was being converted twice, not a bug in
    this function's own classification logic).

    Yahoo's info["trailingEps"] can lag a just-reported fiscal year by
    weeks. Verified on OCL.AX (30 June FY end, FY26 reported ~Aug 2026):
    the workbook's Wise TTM EPS already showed $0.29 while trailingEps
    still said $0.38 - which made Retained Earnings (TTM) read $0.12
    against the workbook's $0.03 even though the EPS-minus-dividend
    subtraction itself was right.

    So: when the QUARTERLY income statement has columns ending AFTER the
    newest annual column, a genuine trailing-12-month EPS is summed from
    it instead - the last 4 quarterly or last 2 semiannual columns
    (ASX names report half-yearly; detected from the column spacing).
    Falls back to net-income-per-share over the same window when the
    quarterly statement carries no EPS row (flagged - today's share
    count), and to info["trailingEps"] when there is no fresher
    quarterly data at all (e.g. its own quarterly statement is
    unavailable that day - a routine yfinance gap, flagged
    "quarterly_income_unavailable" in the bundle's meta).

    TASK 94 (4 Dec 2026): both the discrete-quarter sum and the half-
    yearly reconstruction now go through the shared resolver (see this
    module's own TASK 94 comment above _eps_series_detailed()) instead
    of reading the "Basic EPS" row directly - a quarterly statement
    with no reported EPS row no longer silently loses this figure.
    Also runs the share-class/ADR guard (item 6): compares the latest
    COMPUTED EPS (this TTM figure when one was genuinely computed here,
    else the latest fiscal year from _eps_series()) against info[
    "trailingEps"] - a ratio outside [_EPS_TRAILING_MISMATCH_LOW,
    _EPS_TRAILING_MISMATCH_HIGH] (TASK 102 Part C review, 18 Dec 2026:
    widened to [0.33, 3.0], and no longer flagged when the ratio is
    explained by info["earningsGrowth"] - see _eps_basis_mismatch()'s
    own docstring) means the per-share basis likely differs from this
    listing (a different share class or an ADR whose ratio isn't 1:1 -
    this codebase has no ADR-ratio handling, a pre-existing gap, not
    built here) and flags the result rather than silently rescaling
    it. Never runs when trailingEps is missing - this NEVER changes
    which value is returned, only whether it's flagged."""
    info = bundle.get("info") or {}
    fallback = info.get("trailingEps")
    income_q = bundle.get("income_q")
    q_cols = _statement_col_dates(income_q)
    a_cols = _statement_col_dates(bundle.get("income"))
    shares = info.get("sharesOutstanding")
    balance = bundle.get("balance")
    fx_decision = ((bundle.get("meta") or {}).get("fx_check") or {}).get("decision")
    # TASK 94d (item 2): the ADR share-count correction - 1.0 (no-op)
    # for every ticker except a US-listed ADR (see _adr_share_factor()'s
    # own docstring). Threaded into the quarterly/half-year resolvers
    # below so a genuinely-computed TTM for an ADR isn't itself wrong
    # by the same factor its fiscal-year figures were.
    share_factor = _adr_share_factor(ticker, info, balance, fx_decision=fx_decision)
    # trailingEps is only as fresh as the statements behind it - when the
    # newest ANNUAL column is over a year old (a full new fiscal year has
    # ended and Yahoo hasn't ingested it yet - OCL.AX right after its Aug
    # 2026 FY26 release is the verified case: Yahoo's own quote page
    # still showed the FY25-based 0.38 while the market was already
    # trading the new numbers), the fallback figure is flagged red as a
    # stale estimate rather than presented as current.
    stale_annual = bool(a_cols) and (datetime.date.today() - a_cols[0][1]).days > 365

    value, flagged, computed = None, False, False
    # TASK 94d: the genuinely-computed quarterly/half-year sum, kept
    # separate from `value` - rule 1 below can swap the DISPLAYED
    # figure to trailingEps without ever losing the real computed
    # number the basis-mismatch guard still needs to compare against.
    computed_basis = None
    used_reported_ttm = False
    if not q_cols or (a_cols and q_cols[0][1] <= a_cols[0][1]):
        value, flagged = fallback, stale_annual
    else:
        gap_days = (q_cols[0][1] - q_cols[1][1]).days if len(q_cols) >= 2 else None
        n_needed = 2 if (gap_days is not None and gap_days > 135) else 4
        take = q_cols[:n_needed]
        period_days = gap_days if gap_days is not None else 90
        window_days = ((take[0][1] - take[-1][1]).days + period_days) if take else 0
        short_window = window_days < 330 or len(take) < n_needed

        if n_needed == 2:
            last_annual_end = a_cols[0][1] if a_cols else None
            cumulative_ttm, half_flagged = _half_year_cumulative_ttm(
                income_q, q_cols, last_annual_end, current_shares=shares, balance_df=balance,
                share_factor=share_factor)
            if cumulative_ttm is not None:
                computed_basis = cumulative_ttm
                if half_flagged and not short_window and fallback is not None:
                    # TASK 94d (4 Dec 2026): flagged ONLY because a
                    # half-year column fell to computed_current_shares
                    # (not a short window) - Yahoo's own trailingEps
                    # IS available to Railway, so show that instead of
                    # the current-shares approximation, unflagged for
                    # this reason. The guard below still checks the
                    # REAL computed figure (computed_basis), never
                    # trailingEps against itself.
                    value, flagged, computed = fallback, False, False
                    used_reported_ttm = True
                else:
                    # Every column in a half-yearly reporter's
                    # quarterly statement is CUMULATIVE (see _half_
                    # year_cumulative_ttm's own docstring) - there is
                    # no safe naive-sum fallback the way there is for
                    # a genuine discrete-quarter reporter below:
                    # summing two cumulative columns always double-
                    # counts the first half, regardless of which case
                    # actually applies.
                    value, flagged, computed = cumulative_ttm, (short_window or half_flagged), True
            else:
                # Falling back to the flagged annual figure is honest
                # about not having a reliable fresh number, rather
                # than guessing wrong.
                value, flagged = fallback, True
        else:
            eps_sum, sum_flagged = _resolve_eps_sum(income_q, take, current_shares=shares, balance_df=balance,
                                                     share_factor=share_factor)
            if eps_sum is not None:
                computed_basis = eps_sum
                if sum_flagged and not short_window and fallback is not None:
                    # TASK 94d (4 Dec 2026): same rule as the half-year
                    # branch above - flagged ONLY because a quarter
                    # fell to computed_current_shares, not a short
                    # window. This codebase has no quarterly balance
                    # sheet (TASK 94c), so a quarter with no reported
                    # EPS/avg-shares row and no matching period-end
                    # balance date ALWAYS lands here - previously
                    # flagging red even though Yahoo's own trailingEps
                    # is available to Railway (unlike the withheld
                    # per-share statement rows this whole chain exists
                    # to work around).
                    value, flagged, computed = fallback, False, False
                    used_reported_ttm = True
                else:
                    value, flagged, computed = eps_sum, (short_window or sum_flagged), True
            else:
                value, flagged = fallback, stale_annual

    comparison_basis = computed_basis if computed_basis is not None else (value if computed else None)
    if comparison_basis is None:
        # TASK 94d (item 2): ticker-aware (_eps_series_detailed(), not
        # the plain _eps_series() wrapper) so a ticker with NO fresher
        # quarterly data at all (q_cols empty - this whole TTM branch
        # never ran) still compares the CORRECTED latest FY value
        # (ADR share factor applied) against trailingEps, not the
        # unconverted one - otherwise an ADR with no quarterly
        # statement would always trip a false mismatch here.
        fy = _eps_series_detailed(bundle, ticker=ticker)
        comparison_basis = fy[0][1] if fy and fy[0][1] is not None else None
    basis_mismatch = _eps_basis_mismatch(comparison_basis, fallback, ticker=ticker,
                                          earnings_growth=info.get("earningsGrowth"))
    if basis_mismatch:
        flagged = True

    return value, flagged, basis_mismatch, used_reported_ttm


def _interest_expense_ttm(bundle):
    """(value, flagged, estimated). Two layers of defense against a bad
    interest-expense figure:

    1) WHICH statement row: a genuine trailing-4-quarter sum, not "the
       latest annual column" (every other TTM figure in this app's
       convention) - interest expense specifically breaks that
       convention badly right after a company takes on new debt
       mid-fiscal-year, when the last completed annual report can still
       predate the debt (near-zero interest expense) while the real
       run-rate has already jumped. Falls back (flagged) to the annual
       column when quarterly data isn't available at all.

    2) WHETHER the resulting value is even plausible against the
       company's total debt (see _plausible_interest_for_debt) - added
       because step 1 alone did NOT rescue OCL.AX: its quarterly income
       statement has no usable interest row, so it fell back to the
       same bad annual column (~$15K, vs real finance costs of roughly
       $1-2M), producing an Interest Coverage of ~2,024x. The problem
       was the source VALUE, not which row it came from.

    No total debt on the balance sheet at all -> (None, True, False):
    there's nothing to estimate a borrowing cost against, so
    interest-based metrics are simply omitted by their callers.

    Data-correctness audit A4b: this used to always sum the newest 4
    quarterly columns - a genuine trailing 12 months for a quarterly
    reporter, but TWO YEARS of columns for a half-yearly ASX reporter
    (gap between the two newest columns over ~135 days), roughly
    doubling "TTM" interest expense for those tickers. Reuses _eps_ttm's
    own cadence detection (same 135-day threshold) so only 2 columns are
    summed for a half-yearly reporter. This does NOT address whether
    ASX half-year statement columns are themselves cumulative (see A5,
    unverified in this audit) - if they are, summing 2 raw columns could
    still overstate the window; that's a separate, still-open question,
    not resolved by this cadence fix."""
    income_q = bundle.get("income_q")
    candidate, candidate_flagged = None, True
    if income_q is not None and not income_q.empty:
        q_cols = _statement_col_dates(income_q)
        gap_days = (q_cols[0][1] - q_cols[1][1]).days if len(q_cols) >= 2 else None
        n_needed = 2 if (gap_days is not None and gap_days > 135) else 4
        q_series = [(y, v) for y, v in _series(income_q, "interest_expense") if v is not None]
        if q_series:
            take = q_series[:n_needed]
            candidate = sum(abs(v) for _, v in take)
            candidate_flagged = len(take) < n_needed
    if candidate is None:
        annual = _latest(bundle["income"], "interest_expense")
        if annual is not None:
            candidate = annual
            candidate_flagged = True

    total_debt = _latest(bundle["balance"], "total_debt")
    if not total_debt:
        return None, True, False

    value, estimated = _plausible_interest_for_debt(candidate, total_debt)
    return value, (candidate_flagged or estimated), estimated


def _fcf_ttm(bundle):
    """(value, is_real_ttm). TASK 68 (Director-directed, owner-approved,
    20 Nov 2026): a genuine trailing-twelve-month Free Cash Flow - the
    sum of the last 4 real quarterly columns (the statement's own "Free
    Cash Flow" row, or OCF minus CapEx per quarter when no such row
    exists) - used wherever this app shows a figure labeled "TTM" that
    used to simply relabel the latest FISCAL YEAR's own FCF as "TTM".
    Confirmed wrong live on WMS: FY Mar-2026 and the old "TTM" point on
    the IV/BV chart both read 9.82x, while the owner's workbook's real
    TTM FCF (US$529.95M, vs the FY's own $569.29M) gives 7.4x.

    Real TTM is used only when BOTH:
      1) all 4 of the newest quarterly columns have a usable FCF figure
         (a partial sum would silently understate a trailing-twelve-
         month total - the same "all or nothing" rule _sum_q_row()
         already enforces for every other quarterly TTM sum in this
         module), and
      2) the newest quarterly column's own period-end date is STRICTLY
         NEWER than the latest annual column's own period-end date -
         otherwise the 4 quarters on file are simply last fiscal year's
         own 4 quarters already baked into that latest annual figure,
         not a rolling window past it (the guard against silently
         double-counting a fiscal year that hasn't actually rolled
         forward since the last annual report).
    Falls back to the existing "latest annual column's FCF, or OCF
    minus CapEx when no FCF row" convention otherwise, with is_real_ttm
    False - every caller uses that to label/flag the figure as "really
    just latest FY" rather than silently presenting it as equivalent to
    a genuine trailing-twelve-month number."""
    cashflow = bundle["cashflow"]
    cashflow_q = bundle.get("cashflow_q")
    if cashflow_q is not None and not cashflow_q.empty:
        q_cols = _statement_col_dates(cashflow_q)
        fy_cols = _statement_col_dates(cashflow)
        newest_fy_end = fy_cols[0][1] if fy_cols else None
        if len(q_cols) >= 4 and (newest_fy_end is None or q_cols[0][1] > newest_fy_end):
            take = q_cols[:4]
            fcf_ttm = _sum_q_row(cashflow_q, "free_cash_flow", take)
            if fcf_ttm is None:
                ocf_qs = [_q_row_value(cashflow_q, "operating_cash_flow", c) for c, _ in take]
                capex_qs = [_q_row_value(cashflow_q, "capex", c) for c, _ in take]
                if all(v is not None for v in ocf_qs) and all(v is not None for v in capex_qs):
                    fcf_ttm = sum(o - abs(c) for o, c in zip(ocf_qs, capex_qs))
            if fcf_ttm is not None:
                return fcf_ttm, True

    fcf = _latest(cashflow, "free_cash_flow")
    if fcf is None:
        ocf = _latest(cashflow, "operating_cash_flow")
        capex = _latest(cashflow, "capex")
        if ocf is not None and capex is not None:
            fcf = ocf - abs(capex)
    return fcf, False


def _dividends_per_share_by_year(dividends):
    out = {}
    for d, a in zip(dividends.get("dates") or [], dividends.get("amounts") or []):
        y = d[:4]
        out[y] = out.get(y, 0.0) + a
    return out


# -----------------------------------
# Cross-series stats (price history vs S&P 500, share price growth)
# -----------------------------------

def _price_history_entry(prices_10y):
    dates, prices = prices_10y.get("dates") or [], prices_10y.get("prices") or []
    if not dates:
        return None
    return {"dates": dates, "prices": prices, "avg_10y": sum(prices) / len(prices)}


def _share_price_growth_entry(prices_10y):
    """{"years": [...], "values": [...]} - EVERY year's bar, including
    the current/latest one, is (avg price that year - avg price the
    year before) / avg price the year before, matching the hand-built
    workbook's own convention exactly (confirmed against real workbook
    output - AUB.AX/CSL.AX/RMD.AX all show this same average-vs-average
    shape, including a large swing on their own still-in-progress year).
    When the latest year is still in progress (fewer than 12 monthly
    points), its own average is simply the average of whichever monthly
    closes have occurred so far that year - no different a calculation
    from a completed year, just fewer points feeding the same average -
    and its label in `years` gets " (to date)" appended (e.g.
    "2026 (to date)") so the chart makes clear that bar isn't a full
    year yet.

    Owner decision (17 Nov 2026, TASK 67 Part A, Director-directed):
    REPLACES an earlier (Aug 2026) CPU.AX-driven exception that is now
    removed. That exception used a plain start-of-year-close vs latest-
    close return for the one still-open year instead - added because
    averaging a partial year against a full prior year let whichever
    months happened to occur so far (e.g. an early-year slump) dominate
    the whole bar even while the stock had since recovered (CPU.AX's
    2026 bar read -7.7% average-vs-average, dragged down by a Jan-Mar
    trough, while the actual price was +17-22% since the 2025 close/
    2026 open by August). The owner's own explicit call, after seeing
    that exception live, is that CONSISTENCY matters more here than
    smoothing out one ticker's mid-year dip: every year, including the
    current one, uses the same average-vs-average formula - no more
    second calculation method, no more "ytd_year" field (the chart's
    own "(to date)" label on the current year's bar is now the only
    thing marking it as partial)."""
    dates, prices = prices_10y.get("dates") or [], prices_10y.get("prices") or []
    if len(dates) < 24:
        return None
    by_year = {}
    for d, p in zip(dates, prices):
        by_year.setdefault(d[:4], []).append(p)
    years_sorted = sorted(by_year)
    avgs = {y: sum(v) / len(v) for y, v in by_year.items()}
    latest_year = years_sorted[-1]
    latest_is_partial = len(by_year[latest_year]) < 12
    out_years, out_values = [], []
    for i in range(1, len(years_sorted)):
        y0, y1 = years_sorted[i - 1], years_sorted[i]
        if not avgs[y0]:
            continue
        label = f"{y1} (to date)" if (y1 == latest_year and latest_is_partial) else y1
        out_years.append(label)
        out_values.append((avgs[y1] - avgs[y0]) / avgs[y0])
    if not out_years:
        return None
    return {
        "years": list(reversed(out_years)),
        "values": list(reversed(out_values)),
    }


def _cov_corr(a_series, b_series):
    """(cov, corr, var_a) - covariance, correlation and variance of `a`'s
    (the stock's) raw monthly closing PRICES against `b`'s (the S&P
    500's) - i.e. Excel's COVARIANCE.S(priceRange, priceRange) / CORREL /
    VAR.S applied directly to the two price series, NOT to returns.

    This used to run on month-over-month % returns instead, which is the
    more standard finance-textbook definition - but it doesn't match this
    site's own reference: the hand-built workbook's real output (Andrew's
    own numbers, in compounder_data.json) shows Covariance (SP500) values
    of 11,112 / 22,311 / 13,261 for AUB.AX / CSL.AX / RMD.AX - three and
    four DIGITS, only possible when both series are raw price LEVELS
    (a stock trading in the hundreds against an index in the thousands).
    A returns-based covariance is a small fraction (typically
    0.0001-0.01) and would round to "0.00" on every single ticker - which
    is exactly the bug reported (0.00 / 0.36x / 0.01 shown for a live
    ticker, when the workbook's own real tickers all read in the
    thousands and the correlations spread from ~0.2 to ~0.9). Switched
    to price levels to match; Variance (the stock's own var_a) follows
    the same basis so Correlation = Cov / sqrt(Var_a * Var_b) stays
    internally consistent."""
    a_by_date = dict(zip(a_series.get("dates") or [], a_series.get("prices") or []))
    b_by_date = dict(zip(b_series.get("dates") or [], b_series.get("prices") or []))
    common = sorted(set(a_by_date) & set(b_by_date))
    if len(common) < 4:
        return None, None, None
    a_vals = [a_by_date[d] for d in common]
    b_vals = [b_by_date[d] for d in common]
    n = len(a_vals)
    mean_a, mean_b = sum(a_vals) / n, sum(b_vals) / n
    cov = sum((a_vals[i] - mean_a) * (b_vals[i] - mean_b) for i in range(n)) / (n - 1)
    var_a = sum((x - mean_a) ** 2 for x in a_vals) / (n - 1)
    var_b = sum((x - mean_b) ** 2 for x in b_vals) / (n - 1)
    corr = cov / math.sqrt(var_a * var_b) if var_a > 0 and var_b > 0 else None
    return cov, corr, var_a


def _avg_pe_4pt(bundle, ticker=None):
    """"PE Ratio Average": the workbook's real AU = AVERAGE(AQ:AT), i.e.
    AVERAGE(PE_TTM, PE_lastFY, PE_prevFY, PE_prevFY2) - the 4 most recent
    P/E points only (TTM + the last 3 fiscal years), NOT an all-years
    average. The previous all-years average badly inflated high-multiple
    stocks (the primary cause of Fair Value being reported as
    unreasonably large before that original fix).

    TASK 74 (Director-directed, owner-approved, 22 Nov 2026): widened
    from 3 points (TTM + last 2 FY) to 4 (TTM + last 3 FY) to match the
    workbook's own AU formula exactly - AU = AVERAGE(AQ:AT) is 4 cells,
    not 3; the prior version here was one fiscal year short. Renamed
    from _avg_pe_3pt to _avg_pe_4pt to match. Still skips non-positive-
    EPS years/TTM; still falls back to info["trailingPE"] only if
    nothing is computable.

    `ticker` (TASK 96 item 4, 10 Dec 2026): threaded into _eps_ttm()/
    _eps_series() so an ADR's own PE points use the ADR-corrected EPS,
    not the per-local-share figure - None (unchanged for every caller
    that omits it) keeps the old, pre-TASK-96 behaviour."""
    info = bundle.get("info") or {}
    price_now = info.get("currentPrice") or info.get("regularMarketPrice")
    trailing_eps, _ = _eps_ttm(bundle, ticker=ticker)
    year_end_prices = _year_end_prices(bundle["prices_10y"], bundle["income"])
    pes = []
    if price_now and trailing_eps and trailing_eps > 0:
        pes.append(price_now / trailing_eps)
    for y, eps in _eps_series(bundle, ticker=ticker)[:3]:
        if eps is not None and eps > 0:
            p = year_end_prices.get(y)
            if p is not None:
                pes.append(p / eps)
    if pes:
        return sum(pes) / len(pes)
    return info.get("trailingPE")


def _pe_avg_3y_by_eps(bundle, ticker=None):
    """"PE Ratio Average 3 Years": current price divided by the AVERAGE OF
    THE 3 MOST RECENT EPS VALUES (EPS_TTM, EPS_lastFY, EPS_prevFY) - a
    different figure from _avg_pe_4pt ("PE Ratio Average", an average of 4
    separate P/E ratios: TTM + the last 3 fiscal years). Both are real,
    distinct workbook metrics - this one is NOT affected by TASK 74's
    3pt->4pt widening of _avg_pe_4pt.

    `ticker` (TASK 96 item 4, 10 Dec 2026): same ADR-correction
    threading as _avg_pe_4pt() above."""
    info = bundle.get("info") or {}
    price_now = info.get("currentPrice") or info.get("regularMarketPrice")
    trailing_eps, _ = _eps_ttm(bundle, ticker=ticker)
    eps_points = [trailing_eps] if trailing_eps is not None else []
    eps_points += [v for _, v in _eps_series(bundle, ticker=ticker)[:2] if v is not None]
    if not price_now or not eps_points:
        return None
    avg_eps = sum(eps_points) / len(eps_points)
    if not avg_eps:
        return None
    return price_now / avg_eps


# -----------------------------------
# DCF (existing engine - called, never modified)
# -----------------------------------

def _dcf_info_with_verified_currency_override(bundle, currency):
    """TASK 35 item B (6 Nov 2026, Director-directed, ELS.AX live case):
    _run_dcf()/_run_canonical_dcf() both used to override dcf_info[
    "financialCurrency"] = currency UNCONDITIONALLY whenever it differed
    from the listing currency, to stop dcf_intrinsic_value()'s own
    internal fin_ccy-vs-listing_ccy conversion block from double-
    converting this bundle's ALREADY fx-converted cashflow_df (see
    fundamentals_data.get_bundle()'s own "_convert_statement_currency"
    conversion). That assumption was never actually VERIFIED against
    this specific bundle - confirmed via fixture (a bundle whose
    cashflow is genuinely still in financialCurrency, info[
    "financialCurrency"]="USD"/currency="AUD", reproduces the live
    ELS.AX symptom EXACTLY: deepdive iv/fairvalue iv ratio == the real
    USD->AUD fx_rate(), because the blind override suppressed dcf_
    intrinsic_value()'s own conversion while the cashflow numbers
    themselves were never actually converted).

    Returns (dcf_info, income_df_currency_converted): dcf_info has
    financialCurrency overridden to `currency` ONLY when this bundle's
    own meta.flags confirms get_bundle() actually ran its currency
    conversion ("currency_converted" - see that function's own flags.
    append() call) - never assumed. When NOT confirmed (the flag is
    absent and the two currencies genuinely differ), dcf_info is
    returned UNMODIFIED, so dcf_intrinsic_value()'s own internal
    conversion block runs and converts the (still-unconverted)
    cashflow_df itself - the exact same outcome deep_dive_engine.py's
    own raw (never pre-converted) cashflow fetch already gets. Same
    currency (or either missing) -> no override needed either way,
    dcf_info returned unmodified, income_df_currency_converted=False
    (nothing to flag - the pre-existing, non-currency-dependent
    behaviour for every ticker that reports in its own listing
    currency, the overwhelming majority, is completely unchanged)."""
    info = bundle.get("info") or {}
    fin_ccy = (info.get("financialCurrency") or "").upper()
    listing_ccy = (currency or "").upper()
    if not fin_ccy or not listing_ccy or fin_ccy == listing_ccy:
        return info, False
    # TASK 97 (10 Dec 2026, Director-directed, VALE live case):
    # "currency_skip_verified" means get_bundle() verified this
    # ticker's statements are ALREADY in listing currency (fin_ccy was
    # simply wrong for it) and deliberately did NOT convert them - the
    # exact same "no further conversion needed" outcome as
    # "currency_converted" (which means it WAS converted), just reached
    # for the opposite reason. Either flag means cashflow_df/income_df
    # need no more fx handling downstream, so both are treated the same
    # way here - the override that makes dcf_intrinsic_value()'s own
    # internal conversion gate a no-op.
    _flags = (bundle.get("meta") or {}).get("flags") or []
    _converted = "currency_converted" in _flags or "currency_skip_verified" in _flags
    if not _converted:
        return info, False
    dcf_info = dict(info)
    dcf_info["financialCurrency"] = currency
    return dcf_info, True


def _run_dcf(bundle, ticker, discount_rate=None, perpetual_rate=None, growth_rate=None, manual_fcf=None):
    """Runs the SAME dcf_intrinsic_value() the main site's Deep Dive page
    uses for its own headline Intrinsic Value/Margin of Safety - not a
    separate valuation model. Left with every override at None (the
    default), this auto-resolves exactly like the main site's Deep Dive
    page does whenever ITS Auto mode is on and no per-ticker override is
    set: CAPM discount rate, min(analyst 5y estimate, historical FCF
    CAGR) growth, market-cap-tiered ceiling.

    When a caller passes the same discount_rate/perpetual_rate/
    growth_rate/manual_fcf the main site is currently using for this
    ticker (its global Valuation & FCF Inputs settings, resolved against
    any per-ticker override - see app.py's _dcf_overrides_for()), the
    resulting Fair Value DCF genuinely matches the main site's own
    number for the same ticker, rather than the two silently diverging
    whenever the main site's Auto mode is off or a manual override is in
    play. g_earn used by PE Forward, the Rational Compounder Method's
    earnings term, and the Value vs Book IV/BV series all come from this
    same result (see _build_fair_value/_build_value_vs_book), so this
    one change is what keeps every growth-driven auto figure aligned
    with whichever settings actually produced it."""
    info = bundle.get("info") or {}
    # Stage 1a (3 Oct 2026, Director-directed): trading_currency_for()
    # adds the .L/.TO suffix fallback - a no-op whenever info["currency"]
    # is already populated (the overwhelming majority of tickers).
    currency = fcf_valuation_engine.trading_currency_for(ticker, info)

    # Double-FX-conversion fix: fundamentals_data.get_bundle() converts
    # every statement DataFrame in this bundle (including "cashflow")
    # from the company's reporting currency to its listing currency
    # whenever they differ - e.g. CSL.AX/RMD.AX-style ASX names that
    # report in USD despite trading in AUD (see
    # _convert_statement_currency in fundamentals_data.py). That's
    # correct for every OTHER section built from this bundle
    # (Fundamentals, Retained Earnings, the IV/BV series's own TTM FCF
    # point, etc.), which read the DataFrame directly and have no FX
    # logic of their own.
    #
    # dcf_intrinsic_value() is different: it does its OWN
    # financialCurrency-vs-currency conversion internally (designed for
    # the main site's caller, which always passes a RAW, un-converted
    # cashflow_df). TASK 35 item B (6 Nov 2026, ELS.AX live case):
    # _dcf_info_with_verified_currency_override() (above) only tells it
    # "already converted, skip it" when this bundle's own meta
    # genuinely confirms that conversion ran - rather than assuming it
    # always did, which silently under/over-valued a ticker whenever
    # that assumption didn't hold (see that helper's own docstring for
    # the confirmed fixture reproduction).
    dcf_info, _income_df_currency_converted = _dcf_info_with_verified_currency_override(bundle, currency)

    # Audit fix B2.7 (27 Sep 2026, owner-directed, CONFIRMED BUG): manual_fcf
    # is a raw, user-typed number - unlike bundle["cashflow"], it is NEVER
    # pre-converted by fundamentals_data.get_bundle() (that module only
    # touches statement DataFrames). The dcf_info override just above
    # exists specifically to stop dcf_intrinsic_value() from double-
    # converting the ALREADY-converted cashflow_df - but dcf_intrinsic_
    # value() decides whether to convert its chosen FCF (auto-derived OR
    # manual override - "Applied to whichever fcf was just chosen above,
    # manual override included", per that function's own comment) by
    # comparing dcf_info's financialCurrency against currency, and the
    # override above always makes those equal. So a manual override
    # silently skipped the ONE conversion it still genuinely needed,
    # unlike calling dcf_intrinsic_value() directly (the main site's Deep
    # Dive page), which passes the real, unmodified financialCurrency and
    # converts a manual override correctly. Convert manual_fcf ourselves,
    # with the same fx_rate() lookup dcf_intrinsic_value's own internal
    # block would have used, before dcf_info's override makes that
    # internal conversion a no-op.
    _dcf_manual_fcf = manual_fcf
    if manual_fcf is not None and manual_fcf > 0:
        _fin_ccy = (info.get("financialCurrency") or currency or "").upper()
        _listing_ccy = currency.upper()
        # TASK 97 (10 Dec 2026, Director-directed, VALE live case): this
        # block used to convert manual_fcf whenever fin_ccy != listing_ccy,
        # unconditionally - the exact same unverified assumption that
        # shrank VALE's statements, now applied to a user-typed override
        # too (manual_fcf is treated as "in financialCurrency", per the
        # comment above this function). Reuse the SAME decision get_
        # bundle() already made for this ticker's statements (bundle[
        # "meta"]["fx_check"]) rather than recomputing from bundle[
        # "income"], which may already have been converted (or
        # deliberately left unconverted) by that earlier call - recomputing
        # against a possibly-already-converted income_df would compare it
        # to info["totalRevenue"] on the wrong basis. A bundle with no
        # fx_check recorded (disk-cached from before this task, or the
        # fin_ccy==listing_ccy case where get_bundle() never ran the
        # check) defaults to "convert", i.e. unchanged pre-TASK-97
        # behaviour.
        _fx_check_decision = ((bundle.get("meta") or {}).get("fx_check") or {}).get("decision") or "convert"
        if _fin_ccy and _listing_ccy and _fin_ccy != _listing_ccy and _fx_check_decision == "skip":
            pass  # statements verified already in listing currency - never convert manual_fcf either
        elif _fin_ccy and _listing_ccy and _fin_ccy != _listing_ccy:
            _fx, _ = fcf_valuation_engine.fx_rate(_fin_ccy, _listing_ccy)
            if _fx is None:
                # Exchange-rate fallback-of-1 fix (3 Oct 2026, Director-
                # directed, Commit 6): no basis for a number for this
                # pair (see fcf_valuation_engine.fx_rate()'s own
                # docstring) - multiplying by None would crash, and the
                # bundle-level gate in fundamentals_data.get_bundle()
                # should already have caught this same pair before this
                # function ever ran; this is a defensive backstop, not
                # the primary fix. No usable DCF value for this ticker.
                return {
                    "value": None, "growth": None, "perpetual_rate": None, "discount_rate": None,
                    "discount_tier_label": None, "growth_source": None, "growth_path": None,
                    "growth_end_rate": None, "yahoo_estimate_status": None, "capex_basis": None,
                    "growth_raw": None,
                    "risk_free_used": None, "risk_free_source": None,
                    "market_cap_usd": None, "premium_used": None,
                    "fcf_base_source": None, "fcf_distorted_years": [], "fcf_base_raw_per_share": None,
                    "fcf_per_share_used": None, "fcf_base_capped_by_uplift": False,
                    "is_financials_mode": False,
                    "flagged": True,
                    "fx_unavailable": True,
                    "fx_reason": f"no exchange rate for {_fin_ccy}",
                    # TASK 70b (21 Nov 2026) - same None/False defaults as
                    # every other no-value key above, for the fields
                    # resolver_engine.dcf_starting_fcf_lines() reads (see
                    # resolver_engine.DCF_STARTING_FCF_FIELDS) - no DCF
                    # ran here, so dcf_starting_fcf_lines() must see
                    # fcf_used=None and return (None, None), same as
                    # every other "no usable DCF" case.
                    "fcf_used": None, "fcf_source": None, "fcf_base_raw": None,
                    "fcf_base_normalized": False, "fcf_base_median_years": None,
                    "fcf_base_ocf_used": None, "fcf_base_capex_used": None,
                    "fcf_base_capex_years": None, "fx_converted": None,
                }
            _dcf_manual_fcf = manual_fcf * _fx

    # Audit A3 (27 Sep 2026): this DCF's per-share value used to divide
    # by info["sharesOutstanding"] directly, inheriting the same dual-
    # class understatement _whole_company_shares() exists to fix -
    # this caller already has a full bundle on hand, so it passes the
    # already-corrected share count straight through rather than
    # leaving fcf_valuation_engine to guess at it.
    _dcf_shares, _ = _whole_company_shares(bundle)
    result = _safe(
        fcf_valuation_engine.dcf_intrinsic_value,
        ticker, info=dcf_info, cashflow_df=bundle.get("cashflow"), currency=currency,
        discount_rate=discount_rate, perpetual_rate=perpetual_rate,
        growth_rate=growth_rate, manual_fcf=_dcf_manual_fcf,
        diluted_shares_override=_dcf_shares,
        # Step 4 (30 Sep 2026, owner-directed, KO fix): this caller
        # already has the FULL fundamentals bundle on hand (unlike the
        # main site's own Deep Dive page, which fetches only cashflow_df
        # directly and has to opportunistically peek a cache for this -
        # see deep_dive_engine.py's own comment) - zero added cost to
        # pass bundle["income"] straight through for the distorted-year
        # cross-check. See fcf_valuation_engine.normalized_base_and_
        # series()'s own docstring.
        income_df=bundle.get("income"),
        # TASK 35 item B (6 Nov 2026): the SAME verified flag _dcf_
        # info_with_verified_currency_override() just confirmed for
        # cashflow_df applies equally to this bundle's income_df (both
        # statements are converted together, in the same get_bundle()
        # call, by the same _convert_statement_currency() calls) -
        # passed through so the financials-mode/EBITDA-bridge income_df
        # -based FCF paths don't double-convert either.
        income_df_currency_converted=_income_df_currency_converted,
        # TASK 97c (12 Dec 2026, Director-directed, CSL.AX regression):
        # the ONE decision get_bundle() already made on this ticker's
        # RAW statements - reused here instead of letting dcf_intrinsic_
        # value() re-derive it from bundle["income"] (which may already
        # be converted, or partially converted, in ways income_df_
        # currency_converted's own flag check doesn't always catch - see
        # that parameter's own docstring for the CSL.AX root cause).
        fx_decision=((bundle.get("meta") or {}).get("fx_check") or {}).get("decision"),
    )
    if not result:
        return {
            "value": None, "growth": None, "perpetual_rate": None, "discount_rate": None,
            "discount_tier_label": None, "growth_source": None, "growth_path": None,
            "growth_end_rate": None, "yahoo_estimate_status": None, "capex_basis": None,
            "growth_raw": None,
            "risk_free_used": None, "risk_free_source": None,
            "market_cap_usd": None, "premium_used": None,
            "fcf_base_source": None, "fcf_distorted_years": [], "fcf_base_raw_per_share": None,
            "fcf_per_share_used": None, "fcf_base_capped_by_uplift": False,
            "is_financials_mode": False,
            "flagged": True,
            # TASK 70b (21 Nov 2026) - same defaults as the FX-unavailable
            # branch just above.
            "fcf_used": None, "fcf_source": None, "fcf_base_raw": None,
            "fcf_base_normalized": False, "fcf_base_median_years": None,
            "fcf_base_ocf_used": None, "fcf_base_capex_used": None,
            "fcf_base_capex_years": None, "fx_converted": None,
        }
    value, growth_used, meta = result
    _dcf_result = {
        "value": value if value and value > 0 else None,
        "growth": growth_used,
        "perpetual_rate": meta.get("perpetual_rate_used"),
        "discount_rate": meta.get("discount_rate_used"),
        # A6/growth-rewrite (28 Sep 2026, owner-directed): "one value
        # everywhere" needs the SOURCE of each auto-resolved input, not
        # just the number - see _build_fair_value()'s own display of
        # these two.
        "discount_tier_label": meta.get("discount_tier_label"),
        # Push 2 (30 Sep 2026, owner-directed): size-premium breakdown -
        # see _build_fair_value()'s "Size premium" row (was "Discount
        # Tier") for where these are displayed.
        "risk_free_used": meta.get("risk_free_used"),
        "risk_free_source": meta.get("risk_free_source"),
        "market_cap_usd": meta.get("market_cap_usd"),
        "premium_used": meta.get("premium_used"),
        "growth_source": meta.get("growth_source"),
        "growth_path": meta.get("growth_path"),
        # Growth-rewrite (29 Sep 2026, owner-directed): pre-cap growth figure,
        # for the raw-vs-capped display - see _dcf_valuation_and_inputs().
        "growth_raw": meta.get("growth_raw"),
        # Growth-path option E (28 Sep 2026, owner-directed follow-up): the
        # fade's own end rate (tiered, floored at perpetual_rate) - see
        # _build_fair_value()'s display line for why this replaced
        # perpetual_rate there.
        "growth_end_rate": meta.get("growth_end_rate_used"),
        # Growth-estimate-fetch resilience fix (28 Sep 2026, owner-
        # directed): "ok"/"no_coverage"/"fetch_failed"/None - see
        # _build_fair_value()'s Growth Source display for why this
        # replaced a blanket "historical avg" reading.
        "yahoo_estimate_status": meta.get("yahoo_estimate_status"),
        # Outlier-guard fix (28 Sep 2026, owner-directed, TOYO false
        # positive): "average"|"midpoint (capex rising)"|None - see
        # _build_fair_value()'s own display of this key.
        "capex_basis": meta.get("capex_basis"),
        # Step 4 (30 Sep 2026, owner-directed, KO fix) - see
        # fcf_valuation_engine.normalized_base_and_series()'s own
        # docstring for what these mean.
        "fcf_base_source": meta.get("fcf_base_source"),
        "fcf_distorted_years": meta.get("fcf_distorted_years") or [],
        "fcf_base_raw_per_share": meta.get("fcf_base_raw_per_share"),
        "fcf_per_share_used": meta.get("fcf_per_share_used"),
        # Step 4 uplift safety valve (2 Oct 2026, owner decision) - same
        # passthrough pattern as every other *_source key above.
        "fcf_base_capped_by_uplift": meta.get("fcf_base_capped_by_uplift", False),
        # Financials mode (2 Oct 2026, owner-directed) - see
        # fcf_valuation_engine.normalized_base_and_series()'s own
        # docstring and _dcf_valuation_and_inputs()'s financials-mode
        # caption for where this is displayed.
        "is_financials_mode": bool(meta.get("is_financials_mode")),
        "flagged": bool(meta.get("defaulted") or meta.get("growth_default")),
    }
    # TASK 70b (Director-directed, owner-approved, 21 Nov 2026, WMS live
    # case): fills in whichever of resolver_engine.DCF_STARTING_FCF_
    # FIELDS this dict doesn't already carry explicitly above (fcf_used,
    # fcf_source, fcf_base_raw, fcf_base_normalized, fcf_base_median_
    # years, fcf_base_ocf_used, fcf_base_capex_used, fcf_base_capex_
    # years, fx_converted) - `if k not in _dcf_result` means this never
    # overrides fcf_distorted_years/fcf_base_capped_by_uplift's own
    # explicit "or []"/"False" defaults just above. TASK 70 shipped
    # without this: dcf_starting_fcf_lines() got a dict with no
    # "fcf_used" key at all, read it as None, and silently omitted the
    # Fair Value tab's "Starting FCF"/"FCF Build" rows even though the
    # function itself worked correctly - this is what actually fixes
    # that, generically, so a future field added to that function's own
    # needs is never again forgotten in just one of its two callers.
    for _k in resolver_engine.DCF_STARTING_FCF_FIELDS:
        if _k not in _dcf_result:
            _dcf_result[_k] = meta.get(_k)
    return _dcf_result


def _run_canonical_dcf(bundle, ticker, discount_rate=None, perpetual_rate=None,
                        growth_rate=None, manual_fcf=None):
    """Change 3 (owner-directed, 28 Sep 2026), "one value everywhere": the
    Fair Value tab's own "dcf" row must show the SAME canonical intrinsic
    value Deep Dive/Scanner/Top 100 use - resolver_engine.
    resolve_intrinsic_value(), the exact function nightly_scan.py and
    deep_dive_engine.py both call - not a second, separately-computed
    number. _run_dcf() above still runs too (PE Forward's discounting and
    the Value vs Book chart's g_earn both depend on it) - this is an
    ADDITIONAL call, not a replacement of that one.

    Deliberately does NOT pass diluted_shares_override (unlike _run_dcf()
    above): Deep Dive/Scanner/Top 100 never pass it either (resolve_
    intrinsic_value()'s own signature has no such parameter) - matching
    that exactly, not this bundle's own pre-corrected share count, is
    what makes this genuinely the SAME value as those pages for the same
    ticker/overrides, not just a similar one. Same verified FX double-
    conversion guard as _run_dcf() (see _dcf_info_with_verified_currency_
    override()'s own docstring - TASK 35 item B, 6 Nov 2026, ELS.AX live
    case: this bundle's cashflow_df is normally already FX-converted,
    but that is now CONFIRMED via this bundle's own meta flags rather
    than assumed); a manual override needs converting here for the same
    reason - see _run_dcf()'s own docstring for the full mechanism.

    Returns None when DCF isn't a usable method for this name (P/E-blend
    fallback fired instead, or no value at all) - the caller then simply
    doesn't show a "dcf" row, same as _run_dcf() returning no value
    today. quality_score is passed as None: it is read only by resolve_
    intrinsic_value()'s P/E-blend FALLBACK path, never by the DCF branch
    this function actually returns - a ticker where the fallback fires
    has no usable "dcf" row to show either way, so a placeholder
    quality_score here can never reach anything this page displays."""
    info = bundle.get("info") or {}
    # Stage 1a (3 Oct 2026, Director-directed): same trading_currency_
    # for() swap as _run_dcf() above.
    currency = fcf_valuation_engine.trading_currency_for(ticker, info)

    dcf_info, _income_df_currency_converted = _dcf_info_with_verified_currency_override(bundle, currency)

    _dcf_manual_fcf = manual_fcf
    if manual_fcf is not None and manual_fcf > 0:
        _fin_ccy = (info.get("financialCurrency") or currency or "").upper()
        _listing_ccy = currency.upper()
        # TASK 97 (10 Dec 2026, Director-directed, VALE live case): same
        # reused-decision fix as _run_dcf()'s own manual_fcf block above
        # - see that function's own comment for the full reasoning.
        _fx_check_decision = ((bundle.get("meta") or {}).get("fx_check") or {}).get("decision") or "convert"
        if _fin_ccy and _listing_ccy and _fin_ccy != _listing_ccy and _fx_check_decision == "skip":
            pass  # statements verified already in listing currency - never convert manual_fcf either
        elif _fin_ccy and _listing_ccy and _fin_ccy != _listing_ccy:
            _fx, _ = fcf_valuation_engine.fx_rate(_fin_ccy, _listing_ccy)
            if _fx is None:
                # Exchange-rate fallback-of-1 fix (3 Oct 2026, Director-
                # directed, Commit 6): same defensive backstop as
                # _run_dcf()'s own guard above - multiplying by None
                # would crash, and the bundle-level gate in fundamentals_
                # data.get_bundle() should already have caught this pair.
                # No usable "dcf" row for this ticker, same contract this
                # function's own "if source != 'dcf' ..." check below
                # already uses for every other no-value case.
                return None
            _dcf_manual_fcf = manual_fcf * _fx

    result = _safe(
        resolver_engine.resolve_intrinsic_value,
        ticker, None, info=dcf_info, cashflow_df=bundle.get("cashflow"), currency=currency,
        discount_rate=discount_rate, perpetual_rate=perpetual_rate,
        growth_rate=growth_rate, manual_fcf=_dcf_manual_fcf,
        # Step 4 (30 Sep 2026, owner-directed, KO fix): this caller already
        # has the full fundamentals bundle on hand (same reasoning as
        # _run_dcf()'s own income_df passthrough above) - zero added cost,
        # and needed here too since _build_fair_value()'s "dcf" row and
        # "FCF Basis" row are built from THIS function's result, not
        # _run_dcf()'s (see this function's own docstring, "one value
        # everywhere").
        income_df=bundle.get("income"),
        income_df_currency_converted=_income_df_currency_converted,
        # TASK 97c (12 Dec 2026, Director-directed, CSL.AX regression):
        # same reused-decision fix as _run_dcf() above - see that
        # function's own comment for the full reasoning.
        fx_decision=((bundle.get("meta") or {}).get("fx_check") or {}).get("decision"),
    )
    if not result:
        return None
    value, source, growth_used, meta = result
    if source != "dcf" or not value or value <= 0:
        return None
    # TASK 34 item 2 (5 Nov 2026, ELS.AX live case, Director-approved:
    # "diagnostic logging only, no behaviour change"): prints one line
    # per Fair Value DCF computation so this path's inputs can be
    # compared against deep_dive_engine.py's own [dcf_diag] line for
    # the same ticker - Deep Dive and the Fair Value tab are documented
    # as calling the same resolve_intrinsic_value(), but were seen to
    # disagree live (ELS.AX), and this is the evidence-gathering step
    # before any fix. Nothing below this is changed or removed by this
    # log line - same `result`/`meta`/return value as before.
    #
    # TASK 35 item B (6 Nov 2026, Director-directed follow-up): the
    # [dcf_diag] line's own "fcf_base" field used meta.get("fcf_base_
    # used")/"fcf_base_raw" - both None whenever the one-off-detection/
    # normalization branch never fired (the common case), making the
    # exact ELS.AX-style mismatch invisible in the log. meta["fcf_used"]
    # is the one key dcf_intrinsic_value() ALWAYS sets once a DCF value
    # is produced ("the actual base FCF (listing currency, post-FX) fed
    # into the model" - see that function's own meta docstring) - used
    # here instead. fin_ccy/listing_ccy/fx now logged too, so a USD-
    # reports/AUD-trades mismatch like ELS.AX's is visible directly in
    # the log rather than only inferable from the ratio between two
    # separate lines.
    _dcf_diag_price = _basics(bundle)["price"]
    _dcf_diag_shares = _basics(bundle)["shares"]
    _dcf_diag_cache_age = None
    _dcf_diag_fetched_at = (bundle.get("meta") or {}).get("fetched_at")
    if _dcf_diag_fetched_at:
        try:
            _dcf_diag_cache_age = (
                datetime.datetime.now(datetime.timezone.utc)
                - datetime.datetime.fromisoformat(_dcf_diag_fetched_at)
            ).total_seconds()
        except Exception:
            _dcf_diag_cache_age = None
    _dcf_diag_fin_ccy = (dcf_info.get("financialCurrency") or currency or "").upper()
    # TASK 54 fix (Director-directed, 13 Nov 2026, NVO live case): `shares`
    # here was always _basics(bundle)["shares"] - the CORRECTED, bundle-
    # resolved total this function's caller uses for market cap/BVPS/WACC
    # elsewhere - never what resolve_intrinsic_value() itself resolved and
    # used two lines above for the `value`/`iv` this very log line reports
    # (deliberately: see this function's own docstring, "Deliberately does
    # NOT pass diluted_shares_override... matching Deep Dive exactly").
    # Kept for continuity, but shares_used/share_source (meta's own fields,
    # now populated by fcf_valuation_engine.dcf_intrinsic_value() itself)
    # are what the IV math actually used - compare those against deep_
    # dive_engine.py's own [dcf_diag] line for the same ticker, not this
    # `shares` field.
    print(
        f"[dcf_diag] {ticker} path=fairvalue price={_dcf_diag_price} iv={value} "
        f"growth={growth_used} growth_source={meta.get('growth_source')} "
        f"discount={meta.get('discount_rate_used')} "
        f"fcf_base={meta.get('fcf_used')} "
        f"shares={_dcf_diag_shares} shares_used={meta.get('shares_used')} "
        f"share_source={meta.get('share_count_source')} cache_age={_dcf_diag_cache_age} "
        f"fin_ccy={_dcf_diag_fin_ccy} listing_ccy={currency} fx={meta.get('fx_rate_used')}"
    )
    _canonical_result = {
        "value": value,
        "growth": growth_used,
        "perpetual_rate": meta.get("perpetual_rate_used"),
        "discount_rate": meta.get("discount_rate_used"),
        "discount_tier_label": meta.get("discount_tier_label"),
        # Push 2 (30 Sep 2026, owner-directed): same passthrough as
        # _run_dcf() above.
        "risk_free_used": meta.get("risk_free_used"),
        "risk_free_source": meta.get("risk_free_source"),
        "market_cap_usd": meta.get("market_cap_usd"),
        "premium_used": meta.get("premium_used"),
        "growth_source": meta.get("growth_source"),
        # Growth 1y-blend fix (1 Oct 2026, owner-directed, KNSL live
        # case): the two raw inputs behind "analyst_1y"/"analyst_1y_
        # blend", plus the governor string itself - see
        # fcf_valuation_engine.estimate_growth()'s own docstring and
        # _dcf_valuation_and_inputs()'s own "Growth Source" row for
        # where these are displayed. governor is needed there to tell
        # "analyst_1y" (capped) from "analyst_1y" (uncapped), same as
        # app.py's Deep Dive caption already does for this source.
        "growth_governor": meta.get("growth_governor"),
        "growth_1y_consensus": meta.get("growth_1y_consensus"),
        "growth_history_capped": meta.get("growth_history_capped"),
        # Continuous growth ceiling/end rate (1 Oct 2026, owner-directed):
        # the market-cap-interpolated ceiling actually applied (fcf_
        # valuation_engine.growth_ceiling_for()) - see _dcf_valuation_
        # and_inputs()'s own "Growth Source" row, where the analyst_1y_
        # blend text now names this number instead of the bare words
        # "tier ceiling".
        "growth_ceiling_used": meta.get("growth_ceiling_used"),
        # Growth-rewrite (29 Sep 2026, owner-directed): same passthrough as
        # _run_dcf() above - see that function's comment.
        "growth_raw": meta.get("growth_raw"),
        # Growth-path option E (28 Sep 2026, owner-directed follow-up): same
        # passthrough as _run_dcf() above - see that function's comment.
        "growth_end_rate": meta.get("growth_end_rate_used"),
        # Growth-estimate-fetch resilience fix (28 Sep 2026, owner-
        # directed): same passthrough as _run_dcf() above.
        "yahoo_estimate_status": meta.get("yahoo_estimate_status"),
        # Outlier-guard fix (28 Sep 2026, owner-directed): same passthrough
        # as _run_dcf() above - see _build_fair_value()'s own display.
        "capex_basis": meta.get("capex_basis"),
        # Step 4 (30 Sep 2026, owner-directed, KO fix): passthrough for the
        # Fair Value tab's "FCF Basis" row - see _dcf_valuation_and_inputs().
        "fcf_base_source": meta.get("fcf_base_source"),
        "fcf_distorted_years": meta.get("fcf_distorted_years") or [],
        "fcf_base_raw_per_share": meta.get("fcf_base_raw_per_share"),
        # Step 4 uplift safety valve (2 Oct 2026, owner decision) - same
        # passthrough pattern as the three fields just above.
        "fcf_base_capped_by_uplift": meta.get("fcf_base_capped_by_uplift", False),
        # Financials mode (2 Oct 2026, owner-directed) - see _run_dcf()'s
        # own comment and _dcf_valuation_and_inputs()'s financials-mode
        # caption for where this is displayed.
        "is_financials_mode": bool(meta.get("is_financials_mode")),
    }
    # TASK 70b (Director-directed, owner-approved, 21 Nov 2026, WMS live
    # case) - same generic fill-missing-fields fix as _run_dcf()'s own
    # matching comment above: this is the result _dcf_valuation_and_
    # inputs() actually calls resolver_engine.dcf_starting_fcf_lines()
    # with (not _run_dcf()'s), so this is where TASK 70's own bug (the
    # Fair Value tab's "Starting FCF"/"FCF Build" rows silently missing
    # because fcf_used was never carried through) actually lived.
    for _k in resolver_engine.DCF_STARTING_FCF_FIELDS:
        if _k not in _canonical_result:
            _canonical_result[_k] = meta.get(_k)
    return _canonical_result


# -----------------------------------
# Fundamentals
# -----------------------------------

def _build_fundamentals(bundle, ticker, ref):
    b = _basics(bundle)
    price, shares, mcap = b["price"], b["shares"], b["market_cap"]
    income, balance, cashflow = bundle["income"], bundle["balance"], bundle["cashflow"]

    net_income = _latest(income, "net_income")
    revenue = _latest(income, "revenue")

    # Whole-company vs single-class market cap correction (dual-class
    # tickers). Follow-up to the Earning Yield fix above: Andrew flagged
    # PFCF Ratio still reading 21.58x for HEI three separate times after
    # that fix, since PFCF divides by this same single-class mcap - this
    # widens the fix to every ratio below that divides a WHOLE-COMPANY
    # figure (revenue, tangible book value, enterprise value, free cash
    # flow, stockholders' equity) by mcap: Price to Sales, Market
    # Cap/Tangible Asset Value, EV To Free Cash Flow, Free Cash Flow
    # Yield, Price to Equity Ratio, PFCF Ratio. Every one of them
    # understates for a true dual-class ticker the same way Earning Yield
    # did, for the identical reason (see that fix's own comment for the
    # full HEI/HEICO root cause).
    #
    # Correction: the income statement's own "Diluted Average Shares" row
    # is the TOTAL share count the company itself used to compute its
    # reported (whole-company) EPS - already correct for a dual-class
    # company the same way trailing_eps already is. When that figure is
    # meaningfully larger than the single-class sharesOutstanding Yahoo
    # reports (>30% higher - comfortably past ordinary buyback/issuance
    # drift over a fiscal year, which is usually single-digit-to-low-
    # teens percent, but catches a genuine second share class like
    # HEI/HEI.A's ~2.2x gap), rebuild mcap from price x that filed share
    # count instead of Yahoo's single-class figure. Deliberately
    # conservative: for the vast majority of ordinary single-class
    # tickers this never triggers and mcap stays exactly what it always
    # was - every metric below is flagged (red asterisk) only on the
    # tickers where the correction actually fires, disclosing that mcap
    # was rebuilt rather than taken from Yahoo directly.
    #
    # Data-correctness audit A3 (27 Sep 2026): this correction (and
    # `shares`/`mcap` above) now come from _basics() -> _whole_company_
    # shares(), the ONE place this test runs - previously duplicated
    # here as its own local re-derivation, which is exactly how
    # _bvps/_equity_10y_method/_iv_bv_series/moat_engine's WACC equity
    # weight ended up NOT getting this same correction (they each read
    # info["sharesOutstanding"] straight, never this function's local
    # fix). See _whole_company_shares()'s own docstring for the full
    # HEI/HEICO root cause this test exists for.
    dual_class_mcap_fix = bool(b.get("dual_class_flagged"))

    is_financials = _ac_is_financials(bundle.get("info") or {}, ticker=ticker)
    operating_income, operating_income_estimated = ebit_ttm(bundle, is_financials, revenue, bundle.get("info"))
    pretax_income = _latest(income, "pretax_income")
    tax_provision = _latest(income, "tax_provision")
    interest_expense, interest_expense_flagged, interest_expense_estimated = _interest_expense_ttm(bundle)

    total_assets = _latest(balance, "total_assets")
    current_assets = _latest(balance, "current_assets")
    current_liabilities = _latest(balance, "current_liabilities")
    inventory = _latest(balance, "inventory")
    cash = _latest(balance, "cash")
    total_debt = _latest(balance, "total_debt")
    long_term_debt = _latest(balance, "long_term_debt")
    total_liabilities = _latest(balance, "total_liabilities")
    equity = _latest(balance, "stockholders_equity")
    goodwill_intangibles = _latest(balance, "goodwill_and_intangibles")
    net_ppe = _latest(balance, "net_ppe")
    working_capital = _latest(balance, "working_capital")
    if working_capital is None and current_assets is not None and current_liabilities is not None:
        working_capital = current_assets - current_liabilities

    ocf = _latest(cashflow, "operating_cash_flow")
    capex = _latest(cashflow, "capex")
    # TASK 68 (Director-directed, owner-approved, 20 Nov 2026): fcf is
    # now a genuine trailing-twelve-month figure whenever real quarterly
    # cash-flow data supports it (see _fcf_ttm()'s own docstring) -
    # feeds every FCF-derived metric below (EV To Free Cash Flow, Free
    # Cash Flow Yield, EBIT to FCF Conversion, PFCF Ratio) consistently.
    # ocf/capex themselves are UNCHANGED (still the latest annual
    # column) - they also feed CapEx to OCF below, a ratio the task
    # doesn't touch. None of this function's own FCF-derived metrics
    # are literally labeled "TTM" (the one card that is, "Free Cash
    # Flow (TTM)", lives in _build_value_vs_book below), so there's no
    # separate fallback label/flag to carry here - only the corrected
    # VALUE, which every metric below already shares from one variable.
    fcf, _ = _fcf_ttm(bundle)

    tangible_book_value = (equity - goodwill_intangibles) if (equity is not None and goodwill_intangibles is not None) else equity

    tax_rate = (tax_provision / pretax_income) if (tax_provision is not None and pretax_income) else None

    metrics = []

    def add(label, value, fmt, key=None, flagged=False, fallback="", thresholds=None,
             extra_note="", misleading=False, feature_switch=None):
        if value is None:
            return
        metrics.append(_metric(ref, "Fundamentals", label, ticker, value, fmt, key=key, flagged=flagged,
                                fallback_comment=fallback, thresholds=thresholds,
                                extra_note=extra_note, misleading=misleading, feature_switch=feature_switch))

    # Earning Yield: trailing_eps/price rather than net_income/mcap.
    #
    # Root-caused on HEI (HEICO Corporation, [NETINCOME-DEBUG] diagnostic,
    # commit c93dae2): net_income/mcap looked wrong (implied a ~27x P/E
    # against a real EPS-based P/E of 59.46x, a ~2.2x gap) but net_income
    # itself was confirmed correct - 'Net Income' and 'Net Income Common
    # Stockholders' are identical for HEI ($690,385,000 both), so this was
    # never a _ROW_ALIASES row-selection bug.
    #
    # The actual cause: HEICO trades as two share classes (Common "HEI" +
    # Class A Common "HEI.A"). Yahoo's sharesOutstanding/marketCap for the
    # ticker "HEI" reflect ONLY the Common class (55,235,561 shares /
    # $18.59B) while net_income is the whole-company GAAP figure (both
    # classes combined) - net_income/trailing_eps implies a real total
    # diluted share count around 122M, roughly double the single-class
    # count mcap is built from. Dividing a whole-company number by a
    # single-class mcap understates earning yield's implied P/E for any
    # true dual-class ticker.
    #
    # trailing_eps sidesteps this entirely: _eps_ttm sums the company's own
    # reported quarterly EPS rows (already correctly divided by whichever
    # total diluted share count the company itself used to report EPS),
    # so trailing_eps/price is share-class-proof the same way the site's
    # own "PE Ratio by Year" chart (price/trailing_eps) already is -
    # mathematically the same E/P ratio net_income/mcap was trying to be,
    # just computed on a basis that doesn't require mcap to already have a
    # correct whole-company share count behind it.
    #
    # Every ratio below that also divides by mcap now uses the corrected
    # value from the dual-class mcap fix above (when it fired) - Price to
    # Sales, EV To Free Cash Flow, Free Cash Flow Yield, Market
    # Cap/Tangible Asset Value, Price to Equity Ratio, and PFCF Ratio.
    trailing_eps_for_ey, trailing_eps_for_ey_flagged = _eps_ttm(bundle, ticker=ticker)
    add("Earning Yield", (trailing_eps_for_ey / price) if (trailing_eps_for_ey is not None and price) else None, "pct",
        flagged=bool(trailing_eps_for_ey_flagged),
        fallback="Trailing-twelve-month EPS divided by price - equivalent to net income divided by "
                  "market cap when share count is well-defined, computed this way instead so it stays "
                  "correct for dual-class companies (e.g. HEICO's HEI/HEI.A) where market cap for one "
                  "listed class understates the whole company.")
    add("Price to Sales ratio", (mcap / revenue) if (mcap and revenue) else None, "x",
        flagged=dual_class_mcap_fix,
        fallback="Market cap divided by revenue.")
    add("Total Current Assets", current_assets, "cur")
    add("Inventory", inventory, "cur")
    add("Working Capital", working_capital, "cur", fallback="Current assets minus current liabilities.")
    add("Tangible Asset Value", tangible_book_value, "cur",
        fallback="Shareholders' equity minus goodwill and other intangible assets.",
        flagged=goodwill_intangibles is None)

    # Root-caused live on OCL.AX: the workbook's own thresholds for this
    # metric are CLOSED-ended - [0.5,1.5) Low, [1.5,3.0) Medium, [3.0,6.0)
    # High, [6.0,15.0) Very High - with no band covering below 0.5x or at
    #/above 15.0x. OCL.AX's real value (16.72x) falls one band above the
    # top edge, so _metric()'s band lookup matches nothing and the page
    # renders the number with no colour/classification text at all -
    # not a missing-data bug, a too-narrow band table. The workbook's own
    # comment for this metric even cites "biotech like CSL" as a "Very
    # High" example, and CSL.AX itself routinely prices above 15x NTA -
    # so the table was already at risk of clipping its own example.
    #
    # Fix: pass the same cutoffs/labels explicitly instead of relying on
    # the workbook lookup, with both ends opened up (None instead of 0.5
    # and 15.0) so a genuinely very cheap (<0.5x) or very expensive
    # (>15x) company still gets classified instead of falling through.
    #
    # Second fix, surfaced live on HEI right after the dual-class mcap
    # widening: HEI's tangible_book_value (equity minus goodwill/
    # intangibles) is itself negative - a heavy-M&A-history balance sheet
    # where accumulated goodwill exceeds total equity, unrelated to the
    # mcap correction (mcap is always positive, so a negative ratio only
    # happens when tangible_book_value < 0). The old bottom band
    # ([None, 1.5)) swallowed that case too and labelled it "Near/below
    # tangible backing", which is wrong: a negative ratio doesn't mean
    # "priced near tangible value", it means there IS no positive
    # tangible value to be near - a fundamentally different, worse
    # signal. Split out a dedicated band for it, and flag it (red
    # asterisk) independent of the dual-class mcap fix, since a negative
    # denominator is itself worth disclosing.
    mcap_tangible = (mcap / tangible_book_value) if (mcap and tangible_book_value not in (None, 0)) else None
    negative_tangible_equity = tangible_book_value is not None and tangible_book_value < 0
    add("Market Cap/Tangible Asset Value", mcap_tangible, "x",
        flagged=bool(dual_class_mcap_fix or negative_tangible_equity),
        thresholds=[
            [None, 0, "red", "Negative tangible equity - goodwill/intangibles exceed book value"],
            [0, 1.5, "red", "Near/below tangible backing"],
            [1.5, 3.0, "amber", "Fairly valued, stable"],
            [3.0, 6.0, "green", "Premium, high quality"],
            [6.0, None, "blue", "Very high (IP-driven / growth)"],
        ])
    # TASK 104 (Director-directed, 18 Dec 2026): Incremental Operating
    # Margin - see incremental_operating_margin()'s own docstring for
    # the full formula/colour/misleading-note logic (ONE shared
    # calculation, also consumed by the Rising Stars card stat and the
    # Admin Dashboard test section). INCREMENTAL_MARGIN_LIVE (owner-
    # only by default, same convention as TOP200_RECENT_BADGE_LIVE)
    # gates PUBLIC visibility only - the value is always computed here
    # so an owner viewing with the switch off still sees it.
    #
    # Director review (18 Dec 2026): the switch is NEVER read here any
    # more - build_sections() is cached per-ticker for 24h, so deciding
    # "is the switch on" at BUILD time meant flipping it had no visible
    # effect until the next cache rebuild (and whoever happened to
    # trigger that rebuild decided visibility for every OTHER viewer
    # too). The metric is now tagged with feature_switch= (see
    # _metric()'s own docstring) and every real reader calls this
    # module's own visible_metrics(metrics, is_owner) at DISPLAY time
    # instead, which reads the env var live.
    _iom = incremental_operating_margin(bundle, ticker=ticker)
    if _iom["value"] is not None:
        _iom_cm = _iom["current_margin"]
        if _iom_cm is not None and _iom_cm > 0:
            _iom_thresholds = [
                [None, 0, "red", "Margins falling as it grows"],
                [0, _iom_cm, "amber", "Diluting current margins"],
                [_iom_cm, None, "green", "Margins widening"],
            ]
        elif _iom_cm is not None:
            # Loss-making (current_margin <= 0): half-open bands can't
            # include the boundary value 0.0 on their upper edge, so
            # the red band's own hi bound uses a tiny epsilon just
            # above 0 - a real dollar-ratio essentially never lands on
            # exactly 1e-9, so "0 or below is red" (the Director's own
            # spec) holds in practice.
            _iom_thresholds = [
                [None, 1e-9, "red", "Losses persist or worsen"],
                [1e-9, None, "green", "Losses shrinking"],
            ]
        else:
            _iom_thresholds = None
        add("Incremental Operating Margin", _iom["value"], "pct",
            thresholds=_iom_thresholds,
            misleading=_iom["misleading"],
            extra_note=(_iom["note"] or ""),
            feature_switch="INCREMENTAL_MARGIN_LIVE",
            fallback="How much of each extra dollar of sales became extra operating profit, "
                      f"from FY{_iom['years_used'][1]} to FY{_iom['years_used'][0]}.")
    add("Income Tax Expense", tax_provision, "cur")
    add("% Income Paid on Taxes", tax_rate, "pct")

    bvps = _bvps(bundle)
    add("Book Value Per Share", bvps, "cur")
    add("1.5xBV", (bvps * 1.5) if bvps is not None else None, "cur")

    interest_coverage = (operating_income / abs(interest_expense)) if (operating_income is not None and interest_expense) else None
    add("Interest Coverage", interest_coverage, "x",
        flagged=(interest_expense is None or interest_expense_flagged or interest_expense_estimated
                 or operating_income_estimated),
        fallback="Operating income divided by a trailing-4-quarter interest expense; when either "
                  "figure is implausible against total debt or the company's own reported margin, "
                  "it's estimated from a second, independent source and shown in red.")

    # Workbook divides by Long Term Debt (V4/W4), not Total Debt - falls
    # back (flagged) to Total Debt only when the balance sheet doesn't
    # break the two out separately.
    ltd_for_wc = long_term_debt if long_term_debt is not None else total_debt
    wc_debt = (working_capital / ltd_for_wc) if (working_capital is not None and ltd_for_wc) else None
    add("Working Capital  to Debt", wc_debt, "x", flagged=(long_term_debt is None))

    ev = (mcap + (total_debt or 0) - (cash or 0)) if mcap is not None else None
    add("EV To Free Cash Flow", (ev / fcf) if (ev is not None and fcf) else None, "x",
        flagged=dual_class_mcap_fix)

    add("Net Income Ratio", (net_income / revenue) if (net_income is not None and revenue) else None, "pct")
    add("Free Cash Flow Yield", (fcf / mcap) if (fcf is not None and mcap) else None, "pct",
        flagged=dual_class_mcap_fix)

    # EBIT to FCF Conversion: how much of operating earnings actually
    # shows up as free cash flow - Andrew's own formula/bands (no workbook
    # equivalent exists for this one, so there's no cell to transcribe;
    # confirmed via compounder_data.json - nothing under this or a similar
    # label anywhere in the hand-built data). FCF uses the same
    # OCF-minus-CapEx-or-statement-row convention as every other FCF
    # figure already on this page (Free Cash Flow (TTM), Free Cash Flow
    # Yield, PFCF Ratio) rather than a second definition.
    #
    # Flagged when EBIT is zero/negative or itself estimated
    # (operating_income_estimated) - the ratio flips sign/meaning in a
    # misleading way once the denominator goes negative (e.g. a small
    # negative FCF over a small negative EBIT can read as a big *positive*
    # percentage that says nothing about cash-conversion quality), so it's
    # shown with the same red-asterisk "don't take this number at face
    # value" treatment as every other fragile ratio on this page rather
    # than silently presented as a normal band.
    #
    # TASK 34 (5 Nov 2026, MFF.AX live case): a near-zero but POSITIVE
    # EBIT was never caught by the <=0 check above - dividing FCF by a
    # near-zero denominator still produces a huge, meaningless
    # percentage (MFF.AX: 89,368%) that reads as a real cash-conversion
    # figure. Shown as the literal text "not meaningful" instead,
    # applied for EVERY ticker (not just financials-mode) - the guard
    # is about the DENOMINATOR's own magnitude, not what kind of
    # business this is.
    ebit_fcf_conversion = (fcf / operating_income) if (fcf is not None and operating_income) else None
    _ebit_fcf_near_zero = fcf is not None and _ebit_near_zero(operating_income, revenue)
    if _ebit_fcf_near_zero:
        add("EBIT to FCF Conversion", "not meaningful - EBIT is near zero", "raw", flagged=True,
            fallback="Free Cash Flow divided by Operating Income (EBIT) - not shown as a number "
                      "because EBIT is near zero for this company (common for investment companies/"
                      "funds, whose profit flows through net income rather than a traditional "
                      "operating-income line); dividing by a near-zero figure produces a meaningless "
                      "ratio rather than a real cash-conversion read.")
    else:
        add("EBIT to FCF Conversion", ebit_fcf_conversion, "pct",
            flagged=bool(operating_income_estimated or (operating_income is not None and operating_income <= 0)),
            fallback="Free Cash Flow divided by Operating Income (EBIT). Above 80% = exceptional cash "
                      "conversion, very low capital intensity. 50-80% = normal - some earnings absorbed by "
                      "working capital or capex. Below 50% = weak - earnings aren't converting well to cash.",
            thresholds=[
                [None, 0.50, "red", "Weak - earnings heavily tied up in working capital or capex"],
            [0.50, 0.80, "amber", "Average - normal operating cash generation"],
            [0.80, None, "green", "Exceptional - converts almost all EBIT into cash"],
        ])
    # Capital Intensity Ratio (Andrew's own formula/bands, REDEFINED - see
    # below): originally Total Assets/Revenue. Root-caused live on
    # OCL.AX: that version read 1.51x ("Capital-heavy") for a software
    # company, and the calc was confirmed correct (total_assets
    # $172,898,000 / revenue $114,804,000 = 1.506x, no currency
    # mismatch) - the DEFINITION was the problem, not a bug. Total Assets
    # counts goodwill from acquisitions and cash sitting on the balance
    # sheet exactly the same as physical plant/equipment, so any company
    # that has grown by M&A or simply holds a lot of cash reads as
    # "capital-heavy" regardless of how little physical infrastructure it
    # actually needs to run - Andrew's own read: "I don't think that
    # ratio is giving us anything meaningful."
    #
    # Redefined to Net PP&E / Revenue - property, plant and equipment
    # only, which isolates genuine PHYSICAL capital intensity (factories,
    # machinery, real estate, network infrastructure) from goodwill/cash.
    # Thresholds rescaled accordingly - PP&E/Revenue runs far lower than
    # Total Assets/Revenue for nearly every business (a services or
    # software company's PP&E is often just office fit-out and computers,
    # a few percent of revenue at most), so the old 0.50x/1.00x cutoffs
    # would have called almost everything "capital-light" under the new
    # numerator. New bands follow the same green/amber/red "capital-light
    # is the more favourable compounder trait" lens as before, just
    # calibrated to PP&E-only ratios: under ~0.15x is typical of
    # asset-light software/services/consulting; 0.15x-0.40x covers most
    # retail/distribution/light manufacturing; above 0.40x is where real
    # heavy-plant businesses (utilities, telecom, mining, heavy
    # industrials) actually sit.
    # Top band split 2026-08-30: the old single "0.40x = capital-heavy,
    # no ceiling" band lumped an ordinary heavy manufacturer (~0.45x)
    # together with genuine infrastructure operators (utilities/telecom/
    # pipelines, often 1.0x-3.0x+) in the exact same bucket - and because
    # band_gauge()'s axis auto-extends to fit whatever value is passed,
    # an unbounded top band made any outlier reading (e.g. 0.80x) pin the
    # marker to the far edge of the gauge, visually reading as "maxed
    # out" even though it wasn't close to the real high end for that
    # band. Split at 1.00x - a clean round number that keeps ordinary
    # heavy industrials/manufacturers (0.40x-1.00x) as "Capital-heavy"
    # and gives true infrastructure-scale operators their own band.
    add("Capital Intensity Ratio", (net_ppe / revenue) if (net_ppe is not None and revenue) else None, "x",
        fallback="Net Property, Plant & Equipment divided by Total Revenue - how much PHYSICAL plant "
                  "and equipment (not goodwill, not cash) is needed to generate a dollar of revenue. "
                  "Below 0.15x = capital-light - common in software, consulting, asset-light services. "
                  "0.15x-0.40x = moderate - typical retail, distribution, light manufacturing. "
                  "0.40x-1.00x = capital-heavy - real physical infrastructure, common in heavy "
                  "industrials and manufacturers. 1.00x and above = very capital-heavy - "
                  "infrastructure-scale plant, common in utilities, telecom networks, pipelines, mining.",
        thresholds=[
            [None, 0.15, "green", "Capital-light - minimal physical plant"],
            [0.15, 0.40, "amber", "Moderate physical capital intensity"],
            [0.40, 1.00, "red", "Capital-heavy - substantial plant/equipment"],
            [1.00, None, "blue", "Very capital-heavy - infrastructure-scale plant"],
        ])

    # CapEx-to-Operating Cash Flow Ratio (Andrew's own formula/bands): how
    # much of operating cash flow is continuously reinvested into capex vs
    # available to flow through to FCF. capex is stored as a negative
    # (outflow) figure by convention throughout this module (see the
    # ocf - abs(capex) pattern used for the FCF fallback everywhere else),
    # hence the abs() here too.
    capex_to_ocf = (abs(capex) / ocf) if (capex is not None and ocf) else None
    add("CapEx to Operating Cash Flow", capex_to_ocf, "pct",
        fallback="CapEx divided by Operating Cash Flow. Below 20% = capital-light - over 80% of "
                  "OCF flows through to Free Cash Flow. 20%-50% = moderate reinvestment - a healthy "
                  "balance between maintaining/expanding assets and cash available for distribution "
                  "or debt paydown. Above 50% = capital-heavy - over half of OCF is continuously tied "
                  "up in physical asset replacement, machinery, property, or store build-outs.",
        thresholds=[
            [None, 0.20, "green", "Capital-light - high cash conversion"],
            [0.20, 0.50, "amber", "Moderate reinvestment"],
            [0.50, None, "red", "Capital-heavy - high cash drain"],
        ])

    add("Intangibles To Total Assets", (goodwill_intangibles / total_assets) if (goodwill_intangibles is not None and total_assets) else None, "pct")
    add("Price to Equity Ratio", (mcap / equity) if (mcap and equity) else None, "x",
        flagged=dual_class_mcap_fix)

    rota = (net_income / (total_assets - (goodwill_intangibles or 0))) if (net_income is not None and total_assets is not None) else None
    add("Return on Tangible Assets", rota, "pct")
    add("ROE", (net_income / equity) if (net_income is not None and equity) else None, "pct")
    # TASK 34 (5 Nov 2026, MFF.AX live case, Director-approved): scoped
    # to financials-mode tickers only - the Director's own instruction
    # names the universal (every-ticker) near-zero guard for EBIT to
    # FCF Conversion specifically, not this metric. For a genuine
    # operating company a thin-but-real EBIT margin is still a
    # meaningful (if unflattering) number; for a financials-mode
    # ticker (bank/insurer/investment company/fund) EBIT itself isn't a
    # meaningful figure to divide revenue by in the first place.
    if is_financials and _ebit_near_zero(operating_income, revenue):
        add("Operating Income Ratio", "not meaningful - EBIT is near zero", "raw", flagged=True,
            fallback="Operating income divided by revenue - not shown as a number because EBIT is "
                      "near zero for this company (common for investment companies/funds).")
    else:
        add("Operating Income Ratio", (operating_income / revenue) if (operating_income is not None and revenue) else None, "pct",
            flagged=operating_income_estimated,
            fallback="Operating income divided by revenue; when the statement figure is implausible "
                      "against the company's own reported operating margin, it's estimated from that "
                      "margin instead and shown in red.")
    add("PFCF Ratio", (mcap / fcf) if (mcap and fcf) else None, "x",
        flagged=dual_class_mcap_fix)

    # Invested Capital = Equity + Total Debt (capital employed) - NOT
    # net of cash. An earlier version of this subtracted cash too, which
    # is fine for a normally-levered company but blows up into a
    # meaningless 100%+ ROIC for a cash-rich, low-debt name where cash
    # roughly offsets equity+debt (confirmed on OCL.AX: subtracting cash
    # gave ~250% here vs TradingView/the user's own spreadsheet showing
    # ~25-40%, while dropping the cash subtraction lands in that same
    # band - cross-checked against real numbers, not a guess).
    invested_capital = (equity + (total_debt or 0)) if equity is not None else None
    # Data-correctness audit A4a: NOPAT's own tax rate is clamped/
    # defaulted via effective_tax_rate() (a loss year or a near-zero
    # pretax income made the raw tax_provision/pretax_income ratio
    # unbounded, inflating ROIC below) - deliberately a SEPARATE value
    # from `tax_rate` above, which stays the raw, unclamped figure for
    # the "% Income Paid on Taxes" display metric (see effective_tax_
    # rate()'s own docstring for why that one is left alone).
    nopat = (operating_income * (1 - effective_tax_rate(tax_provision, pretax_income))) if operating_income is not None else None
    # TASK 34 (5 Nov 2026, MFF.AX live case, Director-approved): for a
    # financials-mode ticker (bank/insurer/investment company), EBIT-
    # based NOPAT/invested-capital ROIC is structurally unreliable -
    # same reasoning moat_engine.py's _year_return_series() already
    # applies to its own ROE-for-ROIC substitution ("a bank/insurer's
    # balance sheet IS the business"). Reusing that exact formula here
    # rather than re-deriving it, per the Director's explicit
    # instruction ("as moat_engine.py does").
    roic_value = (net_income / equity) if (is_financials and equity and net_income is not None) \
        else ((nopat / invested_capital) if (nopat is not None and invested_capital) else None)
    add("ROIC", roic_value, "pct",
        flagged=True,
        fallback="Return on equity (net income divided by equity), used in place of NOPAT/invested "
                  "capital for a financial-services or investment company, whose EBIT-based figure "
                  "isn't meaningful." if is_financials else
                  "NOPAT (operating income after an estimated tax rate) divided by invested capital (equity + total debt).")

    add("Debt to Assets", (total_debt / total_assets) if (total_debt is not None and total_assets) else None, "pct")
    add("Quick Ratio", ((current_assets - (inventory or 0)) / current_liabilities) if (current_assets is not None and current_liabilities) else None, "x")
    add("Current Ratio", (current_assets / current_liabilities) if (current_assets is not None and current_liabilities) else None, "x")
    add("Debt to Equity", (total_debt / equity) if (total_debt is not None and equity) else None, "x")

    cov, corr, var_a = _cov_corr(bundle["prices_10y"], bundle["spx_prices_10y"])
    # Audit fix 1.6: this fallback text said "monthly returns", but
    # _cov_corr() deliberately computes on raw monthly price LEVELS (see
    # its own docstring for why - matches the reference workbook). The
    # code was already correct; only this caption was describing the
    # opposite of what it actually shows.
    add("Covariance (SP500)", cov, "num", fallback="Covariance of monthly closing price levels vs the S&P 500 over the available price history.")
    add("Correlation (SP500)", corr, "x", fallback="Correlation of monthly closing price levels vs the S&P 500 over the available price history.")
    add("Variance", var_a, "num", fallback="Variance of the stock's own monthly closing price levels over the same price history used for "
                                            "Covariance and Correlation above.")

    return {
        "metrics": metrics,
        "price_history": {ticker: _price_history_entry(bundle["prices_10y"])} if bundle["prices_10y"].get("dates") else {},
        "share_price_growth": {ticker: e} if (e := _share_price_growth_entry(bundle["prices_10y"])) else {},
    }


# -----------------------------------
# Value vs Book
# -----------------------------------

def _mini_dcf_iv(fcf_base, g_earn, d_dcf, p, shares):
    """One year's per-share intrinsic value from the workbook's own IV2BV
    mini-DCF (decoded from the real cell formula): 9 explicit years of
    growth at g_earn discounted at d_dcf, then a Gordon terminal value
    applied to the (already-discounted) year-9 flow - that reuse of the
    discounted year-9 term, rather than an undiscounted one, is a real
    quirk of the workbook's own formula, transcribed faithfully rather
    than "corrected"."""
    if not fcf_base or g_earn is None or d_dcf is None or not shares or d_dcf <= p:
        return None
    pv_explicit = sum(
        fcf_base * ((1 + g_earn) ** k) / ((1 + d_dcf) ** k) for k in range(1, 10)
    )
    year9_discounted = fcf_base * ((1 + g_earn) ** 9) / ((1 + d_dcf) ** 9)
    terminal = year9_discounted * (1 + p) / (d_dcf - p)
    return (pv_explicit + terminal) / shares


def _iv_bv_series(bundle, dcf_result, bvps_ttm):
    """Per-year IV/BV using the workbook's real per-year IV formula (a
    mini-DCF on that year's own Free Cash Flow - see _mini_dcf_iv), not
    EPS x average P/E (the old approach here, now removed). Uses the SAME
    growth/discount/perpetual-rate the site's own DCF used for this
    ticker, so the series stays internally consistent with the DCF the
    site actually shows. BVPS_y uses TODAY's share count for every
    historical year (historical share counts aren't available).

    TASK 75 added a "prices" field here for the new "IV/BV vs Share
    Price, indexed" chart; TASK 76 (Director-directed, owner-approved,
    23 Nov 2026) replaced that single year-end-snapshot price with a
    richer, reporting-period-averaged price series - see
    _iv_bv_vs_price_periods() below, which calls this function for its
    own years/ratios but builds pricing separately. No "prices" field
    here any more - nothing else in this codebase ever read it."""
    g_earn = dcf_result.get("growth")
    d_dcf = dcf_result.get("discount_rate")
    p = dcf_result.get("perpetual_rate")
    if p is None:
        p = 0.03
    shares, _ = _whole_company_shares(bundle)  # audit A3

    years, ratios = [], []
    if g_earn is not None and d_dcf is not None and shares and d_dcf > p:
        fcf_series = [(y, v) for y, v in _series(bundle["cashflow"], "free_cash_flow") if v is not None]
        if not fcf_series:
            ocf_s = dict(_series(bundle["cashflow"], "operating_cash_flow"))
            capex_s = dict(_series(bundle["cashflow"], "capex"))
            fcf_series = [
                (y, ocf_s[y] - abs(capex_s[y]))
                for y in ocf_s
                if y in capex_s and ocf_s[y] is not None and capex_s[y] is not None
            ]
        equity_series = dict(_series(bundle["balance"], "stockholders_equity"))
        for y, fcf_y in fcf_series:
            eq_y = equity_series.get(y)
            if eq_y is None:
                continue
            bvps_y = eq_y / shares
            if not bvps_y:
                continue
            iv_y = _mini_dcf_iv(fcf_y, g_earn, d_dcf, p, shares)
            if iv_y is None:
                continue
            years.append(y)
            ratios.append(iv_y / bvps_y)

        # TTM point: TTM FCF from the SAME source/convention as the
        # "Free Cash Flow (TTM)" metric card shown right next to it -
        # never info["freeCashflow"]. That info-blob field was tried
        # first here previously; for some tickers (MKTX confirmed) it
        # disagrees badly with the statement figure - almost certainly a
        # different convention (Yahoo's "freeCashflow" reads as a
        # levered figure, after financing activity, vs the unlevered
        # OCF-minus-capex convention used everywhere else in this app).
        # Fed through this mini-DCF's 9-year growth compounding plus a
        # Gordon terminal value, that mismatch didn't just nudge the TTM
        # point, it produced a wildly negative "intrinsic value" for TTM
        # alone while every FY bar (which never used info["freeCashflow"])
        # looked normal. MKTX's real TTM free cash flow was, per outside
        # sources, a healthy positive figure - down sharply from the
        # prior year, but nowhere near negative.
        #
        # TASK 68 (Director-directed, owner-approved, 20 Nov 2026):
        # fcf_ttm is now a GENUINE trailing-twelve-month figure (sum of
        # the last 4 real quarters) whenever that data is available -
        # see _fcf_ttm()'s own docstring for the full WMS-driven root
        # cause this replaces (the old code here just relabeled the
        # latest FISCAL YEAR's own FCF as "TTM", which is why a still-
        # open fiscal year's own bar and the "TTM" bar were always
        # identical). When real TTM isn't available (fewer than 4
        # quarterly columns on file, or the latest quarter isn't newer
        # than the latest annual column), fcf_ttm_is_real is False and
        # the bar's own label gets " (= latest FY)" appended so it never
        # silently duplicates a FY bar while LOOKING like a distinct,
        # genuine TTM figure.
        fcf_ttm, fcf_ttm_is_real = _fcf_ttm(bundle)
        iv_ttm_point = _mini_dcf_iv(fcf_ttm, g_earn, d_dcf, p, shares) if fcf_ttm else None
        if iv_ttm_point is not None and bvps_ttm:
            ttm_label = "TTM" if fcf_ttm_is_real else "TTM (= latest FY)"
            years = [ttm_label] + years
            ratios = [iv_ttm_point / bvps_ttm] + ratios

    if not years:
        return None
    return {"years": years, "ratios": ratios}


_IVBV_HALF_YEARLY_SUFFIXES = (".AX", ".NZ", ".L")


def _log_ivbv_cadence(ticker, cadence, source, cols, df):
    """TASK 79 (Director-directed, owner-approved, 24 Nov 2026, Part C -
    diagnose only, no detection-rule change): one log line every time
    _iv_bv_vs_price_reporting_cadence() below decides a cadence, so the
    Director can see WHY a ticker like WMS.AX (a known half-yearly
    reporter) is coming back "quarterly" - e.g. a stale/placeholder
    quarterly column with no real revenue on it would shrink the
    median gap between real columns without this line making that
    visible. `cols` is the exact [(column_label, date), ...] list the
    gap computation used (empty for the "suffix" fallback, which never
    read a dataframe at all); `df` is whichever of income_q/cashflow_q
    those columns came from (None for the fallback)."""
    cols_str = ",".join(d.isoformat() for _c, d in cols)
    if df is not None and not getattr(df, "empty", True):
        row_name = _find_row(df, _ROW_ALIASES.get("revenue", ["revenue"]))
        nonnull = []
        for c, _d in cols:
            if row_name is None:
                nonnull.append("?")
                continue
            v = df.loc[row_name, c]
            nonnull.append(str(not (v is None or (isinstance(v, float) and v != v))))
        nonnull_str = ",".join(nonnull)
    else:
        nonnull_str = ""
    print(f"[ivbv_cadence] {ticker} cadence={cadence} source={source} "
          f"cols={cols_str} nonnull_revenue={nonnull_str}")


def _iv_bv_vs_price_reporting_cadence(bundle, ticker):
    """"quarterly" or "half-yearly" (TASK 76, Director-directed, owner-
    approved, 23 Nov 2026) - from the median gap between this ticker's
    own quarterly income_q (else cashflow_q) column dates: a gap of
    ~4 months (<=135 days - the SAME half/quarter threshold _eps_ttm()
    already uses for its own half-yearly-vs-quarterly split) or less is
    a quarterly reporter; wider is half-yearly. Falls back to the
    ticker's own suffix when no quarterly statement is on file at all:
    .AX/.NZ/.L (ASX/NZX/LSE) report half-yearly; everything else (the
    US norm, and this codebase's default elsewhere) reports quarterly.

    TASK 79 Part C (24 Nov 2026, diagnose only - the detection rule
    itself is UNCHANGED in this task): logs a "[ivbv_cadence]" line via
    _log_ivbv_cadence() every time this function runs, naming which
    statement (income_q/cashflow_q/the suffix fallback) decided the
    cadence and the exact column dates + per-column non-null-revenue
    flags behind that decision - WMS.AX plotting ~3-monthly points
    despite being a known half-yearly reporter is the reason this
    exists; the Director reviews these lines before deciding whether
    the rule itself needs to change."""
    for key in ("income_q", "cashflow_q"):
        df = bundle.get(key)
        cols = _statement_col_dates(df)
        if len(cols) >= 2:
            gaps = sorted((cols[i][1] - cols[i + 1][1]).days for i in range(len(cols) - 1))
            median_gap = gaps[len(gaps) // 2]
            cadence = "quarterly" if median_gap <= 135 else "half-yearly"
            _log_ivbv_cadence(ticker, cadence, key, cols, df)
            return cadence
    cadence = "half-yearly" if (ticker or "").upper().endswith(_IVBV_HALF_YEARLY_SUFFIXES) else "quarterly"
    _log_ivbv_cadence(ticker, cadence, "suffix", [], None)
    return cadence


def _iv_bv_vs_price_avg(monthly_dates, monthly_prices, start, end):
    """Average of the monthly closes with start < date <= end (one
    reporting period's own window) - None (never a fabricated value)
    when no monthly close falls inside it."""
    vals = [p for d, p in zip(monthly_dates, monthly_prices)
            if start < d <= end and p is not None]
    return sum(vals) / len(vals) if vals else None


def _iv_bv_vs_price_core(fy_points, ttm_ratio, anchor, cadence, monthly_dates, monthly_prices):
    """Shared period-generation/averaging/labeling/serialisation core
    for the "IV/BV vs Share Price, indexed" chart (TASK 78, Director-
    directed, owner-approved, 23 Nov 2026 - factored out of this
    function's own pre-TASK-78 body so Auto and uploaded Research pages
    share exactly ONE implementation of this logic, never two copies
    that could drift apart). Used by _iv_bv_vs_price_periods() below
    (Auto - fy_points come from the bundle's own real per-FY statement
    dates) and by build_compounder_data._iv_bv_vs_price_for_upload()
    (uploaded - fy_points are synthesised from each sheet year label
    plus the ticker's cached fundamentals bundle's own FY-end month/day,
    since an uploaded ticker has no per-FY statement dates of its own
    to read).

    fy_points: ascending-by-date list of {"date": a real datetime.date,
        "label": str, "ratio": float} - fiscal years only (never TTM).
    ttm_ratio: float | None - passed straight through to the output.
    anchor: any real datetime.date whose month/day match this company's
        own fiscal year end - every period boundary below is computed
        relative to it via month-count offsets, so it does NOT need to
        be the most recent such date on file; any one of them anchors
        the math identically (callers pass whichever they have on
        hand - Auto passes the bundle's own newest statement date,
        uploaded pages pass a synthetic one built from the cached
        bundle's FY-end month/day alone).
    cadence: "quarterly" | "half-yearly".
    monthly_dates/monthly_prices: parallel ascending lists of real
        datetime.date / float monthly closes to average per period.

    Returns None when `fy_points` is empty or not one reporting period
    has any monthly price to average; otherwise the same ISO-string
    {"fy_points", "ttm_ratio", "periods", "cadence"} shape
    _iv_bv_vs_price_periods()'s own docstring describes (TASK 76a: every
    date serialised to a plain ISO "YYYY-MM-DD" string, never a raw
    datetime.date - see that task's own docstring note for why)."""
    if not fy_points:
        return None
    earliest = fy_points[0]["date"]
    today = datetime.date.today()
    step = 3 if cadence == "quarterly" else 6
    periods_per_fy = 4 if cadence == "quarterly" else 2
    letter = "Q" if cadence == "quarterly" else "H"

    # Find the smallest (most future-pointing) step_index whose nominal
    # end date is still in the future - that one is the current,
    # possibly-partial period. step_index counts `step`-month hops back
    # from `anchor`; negative values point forward past it.
    step_index = 0
    while anchor + relativedelta(months=-step_index * step) <= today:
        step_index -= 1

    periods = []
    while True:
        end_date = anchor + relativedelta(months=-step_index * step)
        if end_date < earliest:
            break
        start_date = anchor + relativedelta(months=-(step_index + 1) * step)
        is_partial = end_date > today
        avg_price = _iv_bv_vs_price_avg(
            monthly_dates, monthly_prices, start_date, today if is_partial else end_date,
        )
        if avg_price is not None:
            fy_offset = step_index // periods_per_fy
            position_from_end = step_index % periods_per_fy
            fy_year = anchor.year - fy_offset
            period_index = periods_per_fy - position_from_end
            label = f"{letter}{period_index} FY{str(fy_year)[-2:]}"
            if is_partial:
                label += " (to date)"
            periods.append({
                "start": start_date, "end": end_date, "label": label,
                "avg_price": avg_price, "is_partial": is_partial,
            })
        step_index += 1

    if not periods:
        return None
    periods.sort(key=lambda pr: pr["end"])

    # TASK 76a: serialise to ISO strings only now, after every date
    # comparison/sort above is done - see this function's own
    # docstring note for why (json.dump() can't serialise a raw
    # datetime.date; compounder_ui parses these back).
    json_fy_points = [
        {"date": pt["date"].isoformat(), "label": pt["label"], "ratio": pt["ratio"]}
        for pt in fy_points
    ]
    json_periods = [
        {
            "start": pr["start"].isoformat(), "end": pr["end"].isoformat(),
            "label": pr["label"], "avg_price": pr["avg_price"], "is_partial": pr["is_partial"],
        }
        for pr in periods
    ]
    return {"fy_points": json_fy_points, "ttm_ratio": ttm_ratio, "periods": json_periods, "cadence": cadence}


def _iv_bv_vs_price_periods(bundle, dcf_result, bvps_ttm, ticker):
    """Data behind compounder_ui's "IV/BV vs Share Price, indexed" chart
    (TASK 76, Director-directed, owner-approved, 23 Nov 2026 - replacing
    TASK 75's simpler year-end-snapshot "prices" field on _iv_bv_series()
    above). AUTO side of this chart (TASK 78, Director-directed, owner-
    approved, 23 Nov 2026, extended the chart to uploaded Research pages
    too - see build_compounder_data._iv_bv_vs_price_for_upload() for
    that side; both now share _iv_bv_vs_price_core() above for every bit
    of period-generation/averaging/labeling logic).

    Reuses _iv_bv_series()'s own years/ratios UNCHANGED - this never
    recomputes the IV/BV side, only attaches each fiscal year's real
    end date to it and builds a SEPARATE, reporting-period-averaged
    price series alongside it. Returns:

      "fy_points": [{"date": "2024-03-31", "label": "FY2024", "ratio": 1.9}, ...]
          ascending by date, fiscal years only (TTM excluded here -
          see "ttm_ratio").
      "ttm_ratio": float | None - today's IV/BV, if _iv_bv_series() has
          one.
      "periods": [{"start": "2025-09-30", "end": "2026-03-31",
          "label": "H1 FY26", "avg_price": 58.0, "is_partial": False},
          ...] ascending by end date - one entry per reporting period
          from the earliest fiscal year on file through today. The
          LAST entry may be the current, still-open period
          (is_partial=True, its own label carrying a "(to date)"
          suffix, its average taken only up to today rather than its
          nominal end date). A period with no monthly close on file at
          all is skipped entirely (never a fabricated average - same
          "skip, don't invent" rule TASK 75 already established for
          this chart).
      "cadence": "quarterly" | "half-yearly".

    TASK 76a (Director-directed, owner-approved, 23 Nov 2026, urgent
    hotfix - live crash since deploy 36e7d19c/commit 089b2a7):
    "date"/"start"/"end" are plain ISO "YYYY-MM-DD" STRINGS, not
    datetime.date objects - this dict goes straight into build_
    sections()'s own return value, which _write_cache() below
    json.dump()s verbatim; a raw date object there raised an uncaught
    TypeError ("Object of type date is not JSON serializable") on
    every uncached ticker. compounder_ui._cp_iv_bv_vs_price_chart()
    parses these back into real dates for the chart's date x-axis -
    see its own docstring.

    Periods are aligned to the company's OWN fiscal year end (from
    bundle["income"]'s own newest column date - the same per-FY-end
    convention _year_end_prices()/_avg_pe_4pt() already use elsewhere
    in this module), never a calendar quarter/half - e.g. WMS (FY ends
    31 March) gets half-years ending September and March, never
    June/December.

    Returns None when _iv_bv_series() itself has nothing to show, when
    no fiscal year's own end date can be resolved from the income
    statement at all, or when not one reporting period has any monthly
    price data to average."""
    iv_bv = _iv_bv_series(bundle, dcf_result, bvps_ttm)
    if not iv_bv:
        return None
    years, ratios = iv_bv["years"], iv_bv["ratios"]

    income_dates = _statement_col_dates(bundle.get("income"))
    if not income_dates:
        return None
    year_to_date = {}
    for _col, _d in income_dates:
        year_to_date.setdefault(str(_d.year), _d)

    fy_points = []
    ttm_ratio = None
    for y, r in zip(years, ratios):
        if y.startswith("TTM"):
            ttm_ratio = r
            continue
        d = year_to_date.get(y)
        if d is not None:
            fy_points.append({"date": d, "label": f"FY{y}", "ratio": r})
    fy_points.sort(key=lambda pt: pt["date"])
    if not fy_points:
        return None

    anchor = income_dates[0][1]  # the latest fiscal year end on file
    cadence = _iv_bv_vs_price_reporting_cadence(bundle, ticker)

    prices_10y = bundle.get("prices_10y") or {}
    monthly_dates, monthly_prices = [], []
    for _s, _p in zip(prices_10y.get("dates") or [], prices_10y.get("prices") or []):
        try:
            monthly_dates.append(datetime.date.fromisoformat(_s[:10]))
            monthly_prices.append(_p)
        except (ValueError, TypeError):
            continue

    return _iv_bv_vs_price_core(fy_points, ttm_ratio, anchor, cadence, monthly_dates, monthly_prices)


def _fcf_growth_entry(bundle):
    """{"years": [...], "values": [...]} newest-first - year-over-year Free
    Cash Flow growth, one bar per pair of consecutive fiscal years, over
    up to the most recent 10 fiscal years of statement data (same "as much
    history as the statements have, capped at 10" convention as
    _ten_year_retained and every other "10y ..." metric in this module -
    a ticker with only 4-5 years of statements on file correctly gets 3-4
    growth bars, not a padded or fabricated 10). Same (v - v0) / abs(v0)
    year-over-year convention as the Earnings Trends tab's own "EPS Growth
    by Year" chart, just for FCF instead of EPS - and the same
    FCF-row-or-OCF-minus-CapEx fallback used everywhere else FCF is read
    in this module (_iv_bv_series, _build_fundamentals, _build_value_vs_book).

    Deliberately NO TTM point here, unlike EPS Growth - tried and reverted
    (confirmed live on HSN.AX), and still correct after TASK 68 added a
    genuine quarterly cash-flow statement (cashflow_q) to the bundle: a
    "growth" chart needs TWO TTM-shaped points (this TTM vs a year-ago
    TTM) to mean anything, and this app only ever sums ONE trailing
    window (today's), never a rolling one a year back - see _fcf_ttm()'s
    own docstring for that function (used by _iv_bv_series/_build_
    fundamentals/_build_value_vs_book instead, where a single TTM point
    stands on its own rather than needing a second one to diff against).
    Before TASK 68, this bundle carried no quarterly cash flow statement
    at all, so the "TTM" FCF used elsewhere on this page was really just
    the latest fiscal year's reported FCF relabeled "TTM" (confirmed live
    on HSN.AX: its IV/BV chart showed 2026 and TTM bars as identical,
    17.73x both) - growth from "latest FY" to that same number, relabeled,
    was mathematically guaranteed to be exactly 0.0% for every ticker,
    every time, so it was dropped rather than shown as a misleadingly
    precise "+0.0%" bar. That specific 0.0%-every-time failure mode is
    gone now that fcf_ttm can be a genuine trailing figure - but adding a
    real TTM-vs-TTM-a-year-ago growth bar here would still need a second,
    year-ago trailing window this module has never computed, so it
    remains out of this task's own scope (TASK 68 instruction #6: no
    change to the per-year bars)."""
    fcf_series = [(y, v) for y, v in _series(bundle["cashflow"], "free_cash_flow") if v is not None]
    if not fcf_series:
        ocf_s = dict(_series(bundle["cashflow"], "operating_cash_flow"))
        capex_s = dict(_series(bundle["cashflow"], "capex"))
        fcf_series = [
            (y, ocf_s[y] - abs(capex_s[y]))
            for y in ocf_s
            if y in capex_s and ocf_s[y] is not None and capex_s[y] is not None
        ]
    fcf_series = fcf_series[:10]

    out_years, out_values = [], []
    for i in range(len(fcf_series) - 1):
        y, v = fcf_series[i]
        _, v0 = fcf_series[i + 1]
        if v0:
            out_years.append(y)
            out_values.append((v - v0) / abs(v0))
    if not out_years:
        return None
    return {"years": out_years, "values": out_values}


def _book_value_growth_entry(bundle):
    """{"years": [...], "values": [...]} newest-first - year-over-year Book
    Value (stockholders' equity, on a per-share basis - see below) growth,
    one bar per pair of consecutive fiscal years, over up to the most
    recent 10 fiscal years of statement data. Same (v - v0) / abs(v0)
    year-over-year convention and up-to-10/9-bars cap as _fcf_growth_entry.

    No separate TTM point here, unlike _fcf_growth_entry/eps_growth: this
    bundle only ever carries an ANNUAL balance sheet (see fundamentals_
    data.py's own bundle-shape comment - there's no quarterly balance
    sheet to derive a true trailing-twelve-month figure from, the way
    income/cashflow's TTM is summed from real quarterly statements). The
    newest annual column already IS the most current equity snapshot this
    bundle has - the same "latest" value _bvps() itself uses for the
    Fundamentals tab's own "Book Value Per Share" card - so it's already
    the first (newest) point in equity_series below, not a value distinct
    from it worth listing twice.

    Computed on raw stockholders' equity rather than per-share BVPS
    explicitly - immaterial to the output, not a simplification: BVPS_y =
    equity_y / shares uses TODAY's constant share count for every
    historical year (historical share counts aren't available - same
    convention _iv_bv_series/_eps_series already use), so that constant
    shares term cancels out of the (v - v0) / abs(v0) growth ratio
    exactly, whether v/v0 are raw equity or equity/shares. Left as raw
    equity so this reads directly off the balance sheet with no shares
    lookup that could itself be missing and silently drop the whole
    series."""
    equity_series = [(y, v) for y, v in _series(bundle["balance"], "stockholders_equity") if v is not None]
    equity_series = equity_series[:10]

    out_years, out_values = [], []
    for i in range(len(equity_series) - 1):
        y, v = equity_series[i]
        _, v0 = equity_series[i + 1]
        if v0:
            out_years.append(y)
            out_values.append((v - v0) / abs(v0))
    if not out_years:
        return None
    return {"years": out_years, "values": out_values}


def _build_value_vs_book(bundle, ticker, ref, dcf_result):
    b = _basics(bundle)
    price, info = b["price"], b["info"]
    # TASK 68 (Director-directed, owner-approved, 20 Nov 2026): a
    # genuine trailing-twelve-month figure whenever real quarterly
    # cash-flow data supports it - see _fcf_ttm()'s own docstring.
    fcf, fcf_is_real_ttm = _fcf_ttm(bundle)

    metrics = []

    def add(label, value, fmt, flagged=False, fallback=""):
        if value is None:
            return
        metrics.append(_metric(ref, "Value vs Book", label, ticker, value, fmt, flagged=flagged,
                                fallback_comment=fallback))

    add("Share Price", price, "cur")
    add("52 Week High", info.get("fiftyTwoWeekHigh"), "cur")
    add("52 Week Low", info.get("fiftyTwoWeekLow"), "cur")
    add("Free Cash Flow (TTM)", fcf, "cur", flagged=not fcf_is_real_ttm,
        fallback="A genuine trailing-twelve-month figure (sum of the last 4 real "
                  "quarters) needs quarterly cash-flow data this company doesn't have "
                  "on file - this is the latest fiscal year's own Free Cash Flow instead.")

    # Headline IV/BV metric stays the site DCF's own value ÷ current BVPS
    # (the site DCF is the normalised version of the same model) -
    # unrelated to the per-year mini-DCF series below.
    iv = dcf_result.get("value")
    bvps = _bvps(bundle)
    add("IV/BV", (iv / bvps) if (iv is not None and bvps) else None, "x", flagged=dcf_result.get("flagged", False))

    iv_bv_bar = {"price": price, "iv": iv, "bv": bvps} if (price is not None and iv is not None and bvps is not None) else None
    iv_bv_series = _iv_bv_series(bundle, dcf_result, bvps)
    # TASK 76 (Director-directed, owner-approved, 23 Nov 2026): Auto-only
    # data for the "IV/BV vs Share Price, indexed" chart - see
    # _iv_bv_vs_price_periods()'s own docstring. Uploaded Research data
    # never sets this key, which is exactly how compounder_ui's render_
    # section() knows not to render the chart there (is_auto gate).
    iv_bv_vs_price = _iv_bv_vs_price_periods(bundle, dcf_result, bvps, ticker)
    fcf_growth = _fcf_growth_entry(bundle)
    book_value_growth = _book_value_growth_entry(bundle)

    return {
        "metrics": metrics,
        "iv_bv_bar": {ticker: iv_bv_bar} if iv_bv_bar else {},
        "iv_bv_series": {ticker: iv_bv_series} if iv_bv_series else {},
        "iv_bv_vs_price": {ticker: iv_bv_vs_price} if iv_bv_vs_price else {},
        "fcf_growth": {ticker: fcf_growth} if fcf_growth else {},
        "book_value_growth": {ticker: book_value_growth} if book_value_growth else {},
    }


# -----------------------------------
# Retained Earnings
# -----------------------------------

def _value_created(bundle, retained_ttm, price_now, retained_ttm_estimated=False, ticker=None):
    """Value Created per $ Retained, at 2Y/5Y/10Y/TTM horizons - decoded
    from the workbook (Dividend Ratio!CB:CM). Each horizon's "retained"
    figure is a sum of (EPS_y - DPS_y) over FISCAL YEARS ONLY (never
    TTM) - except the "TTM" horizon itself, which the workbook actually
    calls "11Y ... (From TTM)": TTM's own retained earnings PLUS the last
    10 FYs. The market-value change is the year-end share-price
    difference between the horizon's start and end years (a mcap change
    ÷ today's share count collapses to a plain price difference since
    the same share count cancels on both sides).

    With FULL statement depth (>= 10 FYs) the four workbook horizons
    render under their own labels, exactly as the hand-built data does.

    With SHALLOW depth (yfinance's usual 4-5 years) the horizons the data
    can't cover aren't faked and aren't hidden - per the owner's own
    choice ("we can only do 4y, 2y and 1y for this one"): the chart
    switches to the honest windows the data DOES support:
      "1Y"  - the TTM year alone: TTM retained earnings vs the price
              change since the last fiscal year-end.
      "2Y"  - the true 2-FY window (same formula as the workbook's 2Y).
      "NY*" - one cumulative max-available bar (e.g. "3Y*" when 4 FYs
              are on file): TTM retained plus every available FY
              EXCEPT the oldest (TASK 94d fix, 4 Dec 2026 - see that
              branch's own comment for why the oldest is excluded),
              price change from the oldest FY's own year-end to today
              - starred, with "_years_available" carried so the UI
              caption can spell the span out. Skipped when it would
              duplicate 2Y (n_avail <= 3).
    A negative value on a covered window is real data and still renders -
    the workbook allows it too.

    `retained_ttm_estimated` (TASK 94a, Director review, 4 Dec 2026):
    whether the CALLER's own retained_ttm figure (built from EPS (TTM)
    - Dividend (TTM), outside this function) is itself an estimate -
    threaded in because this function has no other way to know that
    about a value it's simply handed. Each horizon dict below now
    carries its own "estimated" bool: True when retained_ttm_estimated
    (for any horizon that includes the TTM point) OR any FISCAL YEAR
    the horizon sums used an estimated EPS (see _eps_series_estimated()
    - a per-year "computed_current_shares" fallback, or the share-
    class/ADR basis guard firing for this bundle as a whole). Never
    rescales anything - purely an extra disclosure flag.

    `ticker` (TASK 94d, item 2, optional - omitted, every caller keeps
    the unaffected factor=1.0 behaviour) is threaded straight through
    to _eps_series_estimated() below, for the ADR share-count
    correction."""
    _eps_rows, _ = _eps_series_estimated(bundle, ticker=ticker)
    eps_series = [(y, v) for y, v, _est in _eps_rows if v is not None]
    estimated_by_year = {y: est for y, v, est in _eps_rows if v is not None}
    dps_by_year = _dividends_per_share_by_year(bundle.get("dividends") or {})
    year_end_prices = _year_end_prices(bundle["prices_10y"], bundle["income"])
    n_avail = len(eps_series)

    # Fiscal-year-end dates by year label, for the "measured from -> to"
    # annotation each horizon carries (rendered as a caption under the
    # chart by compounder_ui) - so a bar anchored at "Jun 2025 -> today"
    # can never be mistaken for a calendar-year window.
    fy_dates = {}
    for c, d in _statement_col_dates(bundle.get("income")):
        m = re.search(r"(19|20)\d{2}", str(c))
        if m and m.group(0) not in fy_dates:
            fy_dates[m.group(0)] = d

    def _fy_end(y):
        d = fy_dates.get(y)
        return d.strftime("%b %Y") if d else f"FY{y} end"

    def _fy_window(n_years, key):
        """Workbook-style fixed-FY horizon (2Y/5Y/10Y formula).

        B2.2 fix (27 Sep 2026, owner-directed, CONFIRMED BUG): retained
        earnings sums n_years of EPS-DPS - from the START of the
        oldest included fiscal year to the END of the newest - so the
        price used to measure "value created" must span the SAME
        n_years: starting at the year-end BEFORE the oldest included
        year, not that year's own year-end. The old code anchored
        start_price at the oldest included year's OWN year-end, which
        only captures the price change within the newest of those
        years - one year short of what the retained-earnings sum
        actually covers (e.g. a "2Y" bar was really measuring a
        1-year price change against 2 years of retained earnings).
        Returns None (same "don't fake a window the data can't
        support" discipline the shallow-depth branches below already
        follow) when there's no year-end available before the window -
        i.e. exactly n_years of statement history and no more."""
        slice_ = eps_series[:n_years]
        if len(slice_) < n_years or len(eps_series) <= n_years:
            return None
        re_val = sum(eps - dps_by_year.get(y, 0.0) for y, eps in slice_)
        end_price = year_end_prices.get(slice_[0][0])
        anchor_year = eps_series[n_years][0]  # the fiscal year BEFORE the oldest year in the window
        start_price = year_end_prices.get(anchor_year)
        if re_val in (None, 0) or end_price is None or start_price is None:
            return None
        return {
            "retained_earnings": re_val,
            "value_created": (end_price - start_price) / re_val,
            "window": f"{_fy_end(anchor_year)} \u2192 {_fy_end(slice_[0][0])}",
            "estimated": any(estimated_by_year.get(y, False) for y, _ in slice_),
        }

    out = {}

    if n_avail >= 10:
        # Full workbook horizons, exactly as the hand-built data.
        for label, n_years in (("2Y", 2), ("5Y", 5), ("10Y", 10)):
            entry = _fy_window(n_years, label)
            if entry:
                out[label] = entry
        # TTM = the workbook's "11Y (From TTM)": TTM retained plus the
        # last 10 FYs, price change from that window's oldest year-end
        # to today.
        #
        # B2.2 fix (27 Sep 2026, owner-directed, CONFIRMED BUG): two
        # separate mismatches, same as _fy_window() above -
        #   1. start_price used to anchor at ttm_slice's OWN oldest
        #      year-end, one year short of the 10-FY-plus-TTM span the
        #      retained-earnings sum actually covers - now anchored at
        #      the year BEFORE that (eps_series[10]), same fix as
        #      _fy_window().
        #   2. retained_ttm was always ADDED on top of ttm_slice's own
        #      sum, even when _ttm_overlaps_latest_fy(bundle) is True -
        #      in that case retained_ttm is a fallback read of the SAME
        #      period ttm_slice[0] (the newest FY) already covers, so
        #      adding it double-counts one real year of earnings as two.
        ttm_slice = eps_series[:10]
        if retained_ttm is not None and len(eps_series) > 10:
            fy_sum = sum(eps - dps_by_year.get(y, 0.0) for y, eps in ttm_slice)
            re_val = fy_sum if _ttm_overlaps_latest_fy(bundle) else (retained_ttm + fy_sum)
            anchor_year = eps_series[10][0]  # the fiscal year BEFORE ttm_slice's own oldest year
            start_price = year_end_prices.get(anchor_year)
            if re_val not in (None, 0) and start_price is not None and price_now is not None:
                out["TTM"] = {
                    "retained_earnings": re_val,
                    "value_created": (price_now - start_price) / re_val,
                    "window": f"{_fy_end(anchor_year)} \u2192 today",
                    "estimated": retained_ttm_estimated or any(
                        estimated_by_year.get(y, False) for y, _ in ttm_slice),
                }
    else:
        # Shallow depth: 1Y / 2Y / max-available cumulative.
        if retained_ttm not in (None, 0) and eps_series and price_now is not None:
            last_fy_price = year_end_prices.get(eps_series[0][0])
            if last_fy_price is not None:
                out["1Y"] = {
                    "retained_earnings": retained_ttm,
                    "value_created": (price_now - last_fy_price) / retained_ttm,
                    "window": f"{_fy_end(eps_series[0][0])} \u2192 today",
                    "estimated": retained_ttm_estimated,
                }
        entry = _fy_window(2, "2Y")
        if entry:
            out["2Y"] = entry
        if n_avail > 3 and retained_ttm is not None and price_now is not None:
            # TASK 94d fix (Director review, 4 Dec 2026, CONFIRMED BUG -
            # same mismatch class B2.2 already fixed in _fy_window()
            # above): the retained-earnings sum used to include EVERY
            # available FY, including the OLDEST one (eps_series[-1]),
            # while start_price anchored at that SAME oldest FY's OWN
            # year-end - one year short of what the sum actually
            # covered (verified live on WMS: the old "4Y*" summed
            # FY2023 into retained earnings, but the window's own price
            # span started AT FY2023's end, so FY2023's contribution to
            # the sum had no matching price movement behind it at all).
            #
            # Fix: exclude the oldest FY from the sum (fy_only =
            # eps_series[:-1]) - start_price stays exactly where it
            # was, at eps_series[-1]'s own year-end, which is now
            # correctly "the year just before the oldest FY the sum
            # actually includes", the same anchor-one-year-earlier
            # pattern _fy_window() already uses. The label drops from
            # "{n_avail}Y*" to "{n_avail-1}Y*" to match what the sum
            # now genuinely covers (that many FYs, plus TTM); when
            # n_avail is exactly 4, that's "3Y*" - skipped entirely
            # when n_avail is 3 (new label would be "2Y*", a confusing
            # near-duplicate of the already-separate "2Y" bar's own
            # 2-FY window) via the n_avail > 3 guard above, replacing
            # the old n_avail > 2 guard.
            fy_only = eps_series[:-1]
            fy_sum = sum(eps - dps_by_year.get(y, 0.0) for y, eps in fy_only)
            re_val = fy_sum if _ttm_overlaps_latest_fy(bundle) else (retained_ttm + fy_sum)
            start_price = year_end_prices.get(eps_series[-1][0])
            if re_val not in (None, 0) and start_price is not None:
                out[f"{n_avail - 1}Y*"] = {
                    "retained_earnings": re_val,
                    "value_created": (price_now - start_price) / re_val,
                    "window": f"{_fy_end(eps_series[-1][0])} \u2192 today",
                    "estimated": retained_ttm_estimated or any(
                        estimated_by_year.get(y, False) for y, _ in fy_only),
                }

    if not out:
        return None
    # TASK 94d: when the NY* bar exists, it now sums n_avail-1 FYs (the
    # oldest is excluded - see that branch's own fix comment above),
    # so the UI's own "* cumulative over N year(s) of statement
    # history available" caption (compounder_ui.py, reads this exact
    # field) must say n_avail-1 too, or it would contradict the bar's
    # own corrected label/sum. No other horizon ever ends in "*", so
    # this never fires outside that one branch.
    out["_years_available"] = n_avail - 1 if any(h.endswith("*") for h in out) else n_avail
    return out


def _ten_year_retained(bundle, ticker=None):
    """(value, years_used, estimated). Sum of (EPS_y - DPS_y) over up to
    10 fiscal years, excluding TTM. `estimated` (TASK 94a, Director
    review, 4 Dec 2026) is True if ANY of the fiscal years summed used
    an estimated EPS - either that specific year's own "computed_
    current_shares" fallback tier, or the share-class/ADR basis guard
    firing for this bundle as a whole (see _eps_series_estimated()'s
    own docstring). `ticker` (TASK 94d, item 2, optional) threads
    through to _eps_series_estimated() for the ADR share-count
    correction."""
    rows = [(y, v, est) for y, v, est in _eps_series_estimated(bundle, ticker=ticker)[0] if v is not None][:10]
    if not rows:
        return None, 0, False
    dps_by_year = _dividends_per_share_by_year(bundle.get("dividends") or {})
    total = sum(v - dps_by_year.get(y, 0.0) for y, v, _ in rows)
    estimated = any(est for _, _, est in rows)
    return total, len(rows), estimated


def _build_retained_earnings(bundle, ticker, ref):
    b = _basics(bundle)
    info, price, mcap = b["info"], b["price"], b["market_cap"]
    trailing_eps, eps_ttm_flagged = _eps_ttm(bundle, ticker=ticker)
    div_ttm, div_ttm_flagged = _dividend_ttm(bundle)

    ratio_p_ed = None
    if price is not None and trailing_eps is not None and div_ttm is not None:
        denom = trailing_eps - div_ttm
        if denom:
            ratio_p_ed = price / denom

    retained_ttm = (trailing_eps - div_ttm) if (trailing_eps is not None and div_ttm is not None) else None

    metrics = []

    def add(label, value, fmt, flagged=False, extra_note=""):
        if value is None:
            return
        metrics.append(_metric(ref, "Retained Earnings", label, ticker, value, fmt, flagged=flagged,
                                extra_note=extra_note))

    # TASK 94a (Director review, 4 Dec 2026, item 2): "What this
    # measures" note for the EPS (TTM) figure itself - which of the
    # reasons (if any) this figure isn't a plainly-reported Basic/
    # Diluted EPS row. Guard-fired takes priority (the more urgent
    # explanation - the whole per-share basis may not even match this
    # listing) over every other note; neither fires for a reported-row
    # company, which gets no note at all, same as before this task.
    _, _, _eps_basis_mismatch_now, _used_reported_ttm_now = _eps_ttm_core(bundle, ticker=ticker)
    _fy_detailed_now = _eps_series_detailed(bundle, ticker=ticker)
    _latest_eps_method = _fy_detailed_now[0][2] if _fy_detailed_now else None
    if _eps_basis_mismatch_now:
        eps_ttm_note = ("Per-share basis differs from this listing (share class / ADR) - "
                         "treat as estimated.")
    elif _used_reported_ttm_now:
        # TASK 94d (4 Dec 2026): the quarterly sum was flagged ONLY
        # because a quarter fell to the current-shares tier (no
        # quarterly balance sheet to try the period-end tier against -
        # see TASK 94c) - Yahoo's own trailingEps IS available to
        # Railway, so this figure is that reported value, not a
        # current-shares approximation.
        eps_ttm_note = "Yahoo's reported trailing EPS."
    elif _latest_eps_method == "computed_avg_shares":
        eps_ttm_note = ("Calculated from net income / weighted average shares (Yahoo no "
                         "longer reports EPS directly).")
    elif _latest_eps_method == "computed_period_end_shares":
        # TASK 94c (4 Dec 2026): Yahoo withholds the per-share rows from
        # Railway's own server IP specifically (confirmed live via
        # [eps_raw]/[eps_raw_full] on MCD - a residential browser gets
        # them for the same ticker) - not fixable on our side.
        eps_ttm_note = ("Calculated from net income / period-end shares (Yahoo does not "
                         "supply EPS to our server).")
    else:
        eps_ttm_note = ""

    add("Share Price", price, "cur")
    add("52 Week High", info.get("fiftyTwoWeekHigh"), "cur")
    add("52 Week Low", info.get("fiftyTwoWeekLow"), "cur")
    add("Market Cap (TTM)", mcap, "cur")
    add("EPS (TTM)", trailing_eps, "cur", flagged=eps_ttm_flagged, extra_note=eps_ttm_note)
    add("Dividend (TTM)", div_ttm, "cur", flagged=div_ttm_flagged)
    add("Ratio P/(E-D)", ratio_p_ed, "x", flagged=div_ttm_flagged or eps_ttm_flagged)
    add("Dividend Yield (TTM)", (div_ttm / price) if (div_ttm is not None and price) else None, "pct", flagged=div_ttm_flagged)
    # "Retained Earnings (TTM)" is the raw per-share dollar figure (EPS
    # minus Dividend) - format "cur", NOT "pct". The workbook's own BQ
    # cell (Dividend Ratio sheet) is genuinely currency-formatted
    # ($0.00); the "pct" tag on this metric was an importer mistake
    # (PLAIN_EXTRA["Dividend Ratio"] had ("BQ", "pct")) that this engine
    # inherited without re-checking the workbook's actual cell format. A
    # round-1 comment here claimed the pct formatter was "confirmed
    # against a covered ticker" - only the VALUE matched (AUB.AX:
    # 1.62 - 0.93 = 0.69), the format never did. A negative value here is
    # a real, possible result (trailing payout > 100%), not a bug.
    add("Retained Earnings (TTM)", retained_ttm, "cur", flagged=True)
    ten_yr_re, ten_yr_n, ten_yr_estimated = _ten_year_retained(bundle, ticker=ticker)
    add("10Y Retained Earnings (From Last FY)", ten_yr_re, "cur",
        flagged=(ten_yr_n < 10) or ten_yr_estimated)

    value_created = _value_created(bundle, retained_ttm, price, retained_ttm_estimated=eps_ttm_flagged, ticker=ticker)
    return {"metrics": metrics, "value_created": {ticker: value_created} if value_created else {}}


# -----------------------------------
# Earnings Trends
# -----------------------------------

def _shares_outstanding_split_adjust(dated, splits):
    """(adjusted_values, warning) for the Shares Outstanding chart ONLY
    (TASK 102 Part B item 3, 18 Dec 2026, Director-directed review
    fix) - never touches _reverse_split_suspected(), EPS or any
    valuation figure, which all read the same raw balance-sheet row
    independently and are unaffected by this function.

    `dated` is [(date, value), ...] oldest-first, every value already
    non-None (the caller filters). `splits` is [(date, ratio), ...]
    from the bundle's own "splits" field (fundamentals_data.py's
    _extract_splits() - already-fetched 10y history, no new Yahoo
    call), parsed into date objects.

    Whether Yahoo's own "Ordinary Shares Number" row is itself split-
    adjusted historically isn't confirmed, so this handles both
    shapes: for each consecutive pair of fiscal year-ends, every real
    split event that falls between them is multiplied together into
    one combined ratio (review fix, 18 Dec 2026, Director-directed:
    two splits landing in the same year-gap - e.g. a 2-for-1 then a
    3-for-1 - used to only use the first one found, leaving a false
    "large change" warning for the other). If the OLDER year's raw
    count times that combined ratio lands within 15% of the NEWER
    year's raw count, the row was NOT pre-adjusted for those splits -
    every year strictly before the boundary is scaled up by the
    combined ratio so the whole series is comparable in today's share
    units. If that check doesn't match, Yahoo's row is assumed already
    adjusted for those splits and nothing changes for this pair.
    Chained splits across DIFFERENT gaps (more than one in the
    history) compound correctly because later gaps are checked against
    the UNADJUSTED values at each boundary, and each explained gap only
    ever scales the years strictly before its own boundary.

    A change that no split explains sets `warning` (the first one
    found) instead of leaving it to silently distort the CAGR
    annotation - a merger, new listing or capital raise moves the
    count for a reason that isn't dilution or buybacks. Review fix
    (18 Dec 2026, Director-directed): the threshold is the ANNUALIZED
    rate between the two year-ends, not the raw total change - two
    fiscal years reported 4 years apart with a genuine 40% TOTAL rise
    (a benign ~8.8%/year) used to be flagged as if that whole 40% had
    happened in one year."""
    values = [v for _, v in dated]
    adjusted = list(values)
    warning = None
    for i in range(len(dated) - 1):
        older_date, older_val = dated[i]
        newer_date, _ = dated[i + 1]
        newer_val = values[i + 1]
        ratio = 1.0
        found_split = False
        for sd, sr in splits:
            if sr and sr != 1.0 and older_date < sd <= newer_date:
                ratio *= sr
                found_split = True
        explained = False
        if found_split and older_val:
            expected = older_val * ratio
            if expected and abs(newer_val - expected) / abs(expected) <= 0.15:
                for j in range(i + 1):
                    adjusted[j] *= ratio
                explained = True
        if not explained and older_val and newer_val and warning is None:
            years_between = max(1, newer_date.year - older_date.year)
            annual_rate = abs((newer_val / older_val) ** (1.0 / years_between) - 1.0)
            if annual_rate > 0.30:
                warning = (
                    "Large change in share count, check for a merger, "
                    "listing or capital raise"
                )
    return adjusted, warning


def _shares_outstanding_display_series(bundle, ticker):
    """{"years": [...], "values": [...], "warning": str_or_None},
    oldest-first, for the Shares Outstanding by Year chart ONLY (TASK
    102 Part B items 2/3/5, 18 Dec 2026, Director-directed review
    fixes) - {} when there are fewer than 2 fiscal years with a real
    count on file (nothing to chart). Split-adjusts (see
    _shares_outstanding_split_adjust()'s own docstring) then ADR-scales
    (the existing _adr_share_factor() - a constant multiplier, applied
    AFTER the split check, so it changes every value by the same ratio
    and leaves the CAGR/growth annotation untouched - e.g. TSM's own
    ~25.9B local "Ordinary Shares Number" count becomes its ~5.19B ADR-
    equivalent share count) the balance sheet's own "Ordinary Shares
    Number" row. Display-only: never touches _reverse_split_suspected(),
    EPS or any valuation figure, which all read the same raw row
    independently via _series()/_whole_company_shares()."""
    dated = [
        (d, v) for d, v in _series_with_dates(bundle.get("balance"), "ordinary_shares_number")
        if v and d
    ]
    if len(dated) < 2:
        return {}
    dated.sort(key=lambda p: p[0])  # oldest first

    splits = []
    for sd, sr in zip(
        (bundle.get("splits") or {}).get("dates") or [],
        (bundle.get("splits") or {}).get("ratios") or [],
    ):
        try:
            splits.append((datetime.date.fromisoformat(str(sd)[:10]), float(sr)))
        except (ValueError, TypeError):
            continue

    adjusted, warning = _shares_outstanding_split_adjust(dated, splits)

    info = bundle.get("info") or {}
    fx_decision = ((bundle.get("meta") or {}).get("fx_check") or {}).get("decision")
    adr_factor = _adr_share_factor(ticker, info, bundle.get("balance"), fx_decision=fx_decision)
    if adr_factor != 1.0:
        adjusted = [v * adr_factor for v in adjusted]

    years = [str(d.year) for d, _ in dated]
    return {"years": years, "values": adjusted, "warning": warning}


def _build_earnings_trends(bundle, ticker, ref):
    info = bundle.get("info") or {}
    # TASK 94a (Director review, 4 Dec 2026, item 1): fy_estimated_by_
    # year carries, per fiscal year, whether that year's own EPS used
    # the no-average-shares fallback tier OR the share-class/ADR basis
    # guard fires for this bundle as a whole (basis_mismatch - once it
    # fires, every fiscal year is marked, not just the one that tripped
    # it) - see _eps_series_estimated()'s own docstring. Used below to
    # mark the "EPS by Year"/"PE Ratio by Year" chart bars AND the "PE
    # Ratio Average"/"PE Ratio Average 3 Years" metrics, wherever a
    # point/figure actually draws on an estimated year.
    _fy_rows, basis_mismatch = _eps_series_estimated(bundle, ticker=ticker)
    fy_eps = [(y, v) for y, v, _est in _fy_rows if v is not None]  # fiscal years only, no TTM
    fy_estimated_by_year = {y: est for y, v, est in _fy_rows if v is not None}
    trailing_eps, eps_ttm_flagged = _eps_ttm(bundle, ticker=ticker)
    full_eps = ([("TTM", trailing_eps)] if trailing_eps is not None else []) + fy_eps
    full_estimated = ([eps_ttm_flagged] if trailing_eps is not None else []) + [
        fy_estimated_by_year.get(y, False) for y, _ in fy_eps
    ]
    year_end_prices = _year_end_prices(bundle["prices_10y"], bundle["income"])
    price_now = info.get("currentPrice") or info.get("regularMarketPrice")

    # B2.3 fix (27 Sep 2026, owner-directed, CONFIRMED BUG): when _ttm_
    # overlaps_latest_fy(bundle) is True, trailing_eps is a fallback
    # read of the SAME period fy_eps[0] (the latest fiscal year) already
    # covers, not a genuinely fresher trailing-twelve-month figure (see
    # that helper's own docstring). full_eps above still carries the TTM
    # point (kept for the "EPS"/"P/E" display series - still informative
    # to show, even when it just repeats the latest FY), but every
    # GROWTH-derived figure must use a version WITHOUT it, or the
    # "TTM-vs-lastFY" comparison silently double-counts one real
    # fiscal year of earnings as two consecutive, near-identical
    # points - dragging any average of the growth series toward zero
    # and inflating its own reported sample depth by one.
    full_eps_for_growth = fy_eps if _ttm_overlaps_latest_fy(bundle) else full_eps

    eps_growth = []
    for i in range(len(full_eps_for_growth) - 1):
        y, v = full_eps_for_growth[i]
        _, v0 = full_eps_for_growth[i + 1]
        if v is not None and v0:
            eps_growth.append((y, (v - v0) / abs(v0)))

    pe_series = []
    pe_estimated = []
    for idx, (y, eps) in enumerate(full_eps):
        p = price_now if y == "TTM" else year_end_prices.get(y)
        if p is not None and eps:
            pe_series.append((y, p / eps))
            pe_estimated.append(full_estimated[idx])

    series = {}
    if full_eps:
        # TASK 94a: "estimated" is a per-point bool list, same order as
        # "years"/"values" - a point whose own EPS was estimated (see
        # full_estimated's own construction above).
        series["eps"] = {"years": [y for y, _ in full_eps], "values": [v for _, v in full_eps],
                          "estimated": full_estimated}
    if eps_growth:
        series["eps_growth"] = {"years": [y for y, _ in eps_growth], "values": [v for _, v in eps_growth]}
    if pe_series:
        series["pe_ratio"] = {"years": [y for y, _ in pe_series], "values": [v for _, v in pe_series],
                               "estimated": pe_estimated}

    # TASK 102 Part B (17 Dec 2026, Director/owner-directed; review
    # fixes 18 Dec 2026): new "Shares Outstanding" line chart - the
    # balance sheet's own "Ordinary Shares Number" row, oldest-first -
    # the SAME row _reverse_split_suspected() above already reads, so
    # this adds no new statement data, just surfaces what's already
    # fetched, split-adjusted and ADR-scaled FOR THIS CHART ONLY (see
    # _shares_outstanding_display_series()'s own docstring - never
    # touches _reverse_split_suspected(), EPS or any valuation figure,
    # all of which read the same raw row independently). No "TTM"/
    # current point (unlike EPS) - a fiscal-year-end count is the
    # natural, unambiguous grain for a dilution/buyback trend; the
    # viewer's own "Shares Outstanding" metric elsewhere on the page
    # already shows today's live figure.
    shares_outstanding_entry = _shares_outstanding_display_series(bundle, ticker)
    if shares_outstanding_entry:
        series["shares_outstanding"] = shares_outstanding_entry

    fy_vals = [v for _, v in fy_eps]
    n_fy = len(fy_vals)
    all_vals = [v for _, v in full_eps if v is not None]  # Max/Min DO include TTM - workbook's own K:U range

    metrics = []

    def add(label, value, fmt, flagged=False, fallback=""):
        if value is None:
            return
        metrics.append(_metric(ref, "Earnings Trends", label, ticker, value, fmt, flagged=flagged, fallback_comment=fallback))

    ten_avg = sum(fy_vals) / n_fy if n_fy else None
    four_avg = sum(fy_vals[:4]) / min(4, n_fy) if n_fy else None
    four_y_flag = n_fy < 4
    four_y_fallback = f"Computed over the {min(4, n_fy)} fiscal year(s) of statements available (excludes TTM), not the full 4."

    def dyn_10y_label(literal_10y_label, depth):
        """(label, flagged) for a metric that's conceptually a "10y"
        figure but only ever covers `depth` REAL fiscal years - this never
        invents extra history to fill the gap to 10, it relabels instead.
        Andrew's own call after seeing this live on CPU.AX and HEI (both
        stuck at a real depth of 4, "10y EPS SD"/"4y EPS SD" byte-
        identical, both $0.91) and AAPL (a real depth of 5, per that
        page's own "statement history: 5 year(s)" footer) - this data
        source generally caps out well short of 10 years for most/every
        auto-scanned ticker right now (a paid EODHD_API_KEY, not
        currently configured, is what the page's own footer says would
        unlock the full 10y depth), so this isn't a rare edge case, it's
        closer to the norm. The number itself was never fabricated - it's
        a genuine average/SD/etc over whatever real years exist - only
        the LABEL was overclaiming a 10-year window it didn't have. Fix:
        state the real window in the label instead of flagging a
        mismatch. depth >= 10 keeps the literal "10y"/"10 Year" wording
        (true) and unflagged - same as before. Otherwise the leading
        "10y"/"10 Year" token is replaced with the real depth (e.g. "10y
        EPS SD" -> "7y EPS SD", "Average 10 Year Growth" -> "Average 7
        Year Growth") and ALSO unflagged - once a label states its real
        window, there's nothing left to flag as a mismatch (same
        principle the "4y ..." metrics already use below: four_y_flag =
        n_fy < 4, flagged only when even THAT smaller claim isn't met -
        a dynamically-relabeled figure is by construction never short of
        what it now claims)."""
        if depth >= 10:
            return literal_10y_label, False
        if "10y" in literal_10y_label:
            return literal_10y_label.replace("10y", f"{depth}y", 1), False
        if "10 Year" in literal_10y_label:
            return literal_10y_label.replace("10 Year", f"{depth} Year", 1), False
        return literal_10y_label, False

    # When statement depth is <= 4 fiscal years, the dynamically-relabeled
    # "Ny Average Earnings"/"Ny EPS SD"/"Ny AVG+SD" would land on N==4 -
    # literally the same years AND same label as the "4y ..." cards below
    # (four_vals == fy_vals exactly; confirmed live on CPU.AX and HEI:
    # "10y EPS SD" and "4y EPS SD" both $0.91). Rather than show that
    # exact card twice under the same name, skip the dynamic version here
    # and let the purpose-built "4y ..." card be the single copy.
    skip_dup_of_4y = n_fy <= 4
    if not skip_dup_of_4y:
        lbl, flg = dyn_10y_label("10y Average Earnings", n_fy)
        add(lbl, ten_avg, "cur", flagged=flg,
            fallback=f"Average EPS over the {n_fy} fiscal year(s) of statements available (excludes TTM).")
    add("4y Average Earnings", four_avg, "cur", flagged=four_y_flag, fallback=four_y_fallback)
    if all_vals:
        add("Max Earnings", max(all_vals), "cur")
        add("Min Earnings", min(all_vals), "cur")

    if n_fy >= 2:
        variance = sum((v - ten_avg) ** 2 for v in fy_vals) / n_fy
        sd = math.sqrt(variance)
        var_fallback = f"Population variance of EPS over the {n_fy} fiscal year(s) of statements available (excludes TTM)."
        sd_fallback = f"Standard deviation of EPS over the {n_fy} fiscal year(s) of statements available (excludes TTM)."
        # The hand-built workbook's own "10y EPS Variance" is the raw
        # population variance itself (confirmed against a covered ticker),
        # run through the site's "pct" formatter (value*100 with a % sign)
        # rather than "cur"/"num". No "4y EPS Variance" card exists to
        # duplicate, so this always shows (dynamically relabeled, same as
        # Average Earnings/EPS SD above).
        lbl, flg = dyn_10y_label("10y EPS  Variance", n_fy)
        add(lbl, variance, "pct", flagged=flg, fallback=var_fallback)
        if not skip_dup_of_4y:
            lbl, flg = dyn_10y_label("10y EPS SD", n_fy)
            add(lbl, sd, "cur", flagged=flg, fallback=sd_fallback)
            lbl, flg = dyn_10y_label("10y AVG+SD", n_fy)
            add(lbl, ten_avg + sd, "x", flagged=flg, fallback=sd_fallback)
        four_vals = fy_vals[:4]
        if len(four_vals) >= 2:
            four_var = sum((v - four_avg) ** 2 for v in four_vals) / len(four_vals)
            four_sd = math.sqrt(four_var)
            add("4y EPS SD", four_sd, "cur", flagged=four_y_flag, fallback=four_y_fallback)
            add("4y AVG+SD", four_avg + four_sd, "x", flagged=four_y_flag, fallback=four_y_fallback)

    # "Average 10 Year Growth" = the arithmetic MEAN of the year-over-year
    # EPS growth series above - NOT a CAGR. Decoded from the workbook's
    # own AVERAGEIF(AE:AN). Depth here is len(growth_vals) (the real
    # count of YoY comparisons - matches the "EPS Growth by Year"
    # chart's own bar count), not n_fy directly, since a genuinely
    # fresh TTM point adds one more real comparison point on top of
    # the fiscal years - B2.3 fix (27 Sep 2026, owner-directed): it
    # does so ONLY when _ttm_overlaps_latest_fy(bundle) is False (see
    # full_eps_for_growth above); when TTM just repeats the latest FY,
    # counting a "TTM-vs-lastFY" comparison here would double-count
    # that one real year as two near-identical points and drag the
    # average toward zero.
    if eps_growth:
        growth_vals = [g for _, g in eps_growth]
        lbl, flg = dyn_10y_label("Average 10 Year Growth", len(growth_vals))
        add(lbl, sum(growth_vals) / len(growth_vals), "pct", flagged=flg)

    # "10Y Growth (3Y AVG)" = TOTAL (not annualised) growth between the
    # newest-3 average and the oldest-3 average - uses full_eps_for_
    # growth (B2.3 fix, same reasoning as eps_growth above), not
    # full_eps, so a TTM point that duplicates the latest FY can't
    # count fy_eps[0] twice inside "newest3".
    if len(full_eps_for_growth) >= 4:
        newest3 = [v for _, v in full_eps_for_growth[:3] if v is not None]
        oldest3 = [v for _, v in full_eps_for_growth[-3:] if v is not None]
        overlap = len(full_eps_for_growth) < 6  # newest-3 and oldest-3 share points below 6 total
        if newest3 and oldest3:
            mean_new = sum(newest3) / len(newest3)
            mean_old = sum(oldest3) / len(oldest3)
            if mean_old:
                add("10Y Growth (3Y AVG)", (mean_new - mean_old) / abs(mean_old), "pct", flagged=overlap)

    avg_pe = _avg_pe_4pt(bundle, ticker=ticker)
    pe_avg_3y_by_eps = _pe_avg_3y_by_eps(bundle, ticker=ticker)
    # TASK 94a (Director review, 4 Dec 2026, item 1): "PE Ratio Average"
    # draws on TTM + the first 3 FY points (_avg_pe_4pt's own "last 4
    # points" window); "PE Ratio Average 3 Years" on TTM + the first 2
    # (_pe_avg_3y_by_eps's own window) - flagged when the TTM point or
    # any FY point actually within that window was estimated. fy_eps is
    # already filtered to non-None values, the same near-exact window
    # both functions themselves draw from in the overwhelmingly common
    # case (no gaps in the fiscal-year series) - a reasonable approx
    # for a disclosure flag, never changing either VALUE.
    avg_pe_flagged = eps_ttm_flagged or any(
        fy_estimated_by_year.get(y, False) for y, _ in fy_eps[:3])
    pe_avg_3y_flagged = eps_ttm_flagged or any(
        fy_estimated_by_year.get(y, False) for y, _ in fy_eps[:2])
    add("PE Ratio Average", avg_pe, "x", flagged=avg_pe_flagged)
    add("PE Ratio Average 3 Years", pe_avg_3y_by_eps, "x", flagged=pe_avg_3y_flagged)

    pe_ratio_refs = None
    if pe_avg_3y_by_eps is not None or avg_pe is not None:
        pe_ratio_refs = {"avg_3y": pe_avg_3y_by_eps, "overall_avg": avg_pe}

    # "ETP% Vs AA Bond" is simply the 3-year-average earnings yield - the
    # AA-bond figure is only the threshold/comment COMPARISON baseline
    # (already attached via the label lookup against compounder_data.json);
    # the metric's VALUE never subtracts it. No FRED fetch needed here at
    # all any more.
    if pe_avg_3y_by_eps:
        add("ETP% Vs AA Bond", 1 / pe_avg_3y_by_eps, "pct")

    bvps = _bvps(bundle)
    if pe_avg_3y_by_eps is not None and bvps and price_now:
        ptb = price_now / bvps
        add("AVG PE 3Y*PTB Ratio", pe_avg_3y_by_eps * ptb, "num", flagged=True,
            fallback="3-year average P/E multiplied by price-to-book.")

    return {
        "metrics": metrics,
        "series": {ticker: series} if series else {},
        "pe_ratio_refs": {ticker: pe_ratio_refs} if pe_ratio_refs else {},
    }


# -----------------------------------
# Cost of Capital
# -----------------------------------

def _year_points():
    """['TTM', 'YYYY', 'YYYY', 'YYYY'] for current_year-2, -4, -5 -
    computed from the current date (never hardcoded).

    compounder_data.json's real hand-built periods are TTM/2025/2021/2016
    (i.e. -1/-5/-10 relative to when that workbook was generated) - a
    prior version of this function matched that spacing exactly. But that
    workbook is built on a paid data source with 10+ years of statement
    history; this app's free yfinance feed typically only has ~4 years on
    file, so -1 collides with the latest fiscal year (skipped by the
    duplicate-period guard below) and -5/-10 fall outside the data
    entirely - every computed year got skipped, leaving only the TTM bar
    on the WACC vs ROIC chart for every free-tier ticker.

    Andrew (the site owner) explicitly chose -2/-4/-5 instead, specifically
    because it fits within the free feed's real depth (confirmed: OCL.AX's
    2022-2025 statements yield TTM + 2024 + 2022 bars, with 2021 appearing
    once a 5th year of data exists). This is a deliberate product decision
    for the auto (free-tier) view, not a formula-accuracy bug to be
    "corrected" back to the workbook's own spacing - do not revert this."""
    y = datetime.datetime.now(datetime.timezone.utc).year
    return ["TTM", str(y - 2), str(y - 4), str(y - 5)]


def _avg_invested_capital_for_year(equity_by_year, debt_by_year, cash_by_year, years_desc, target_year):
    """Average (equity + total debt) for target_year and the year
    immediately prior in the statement's own year list - the standard
    ROIC "average capital employed over the period" convention,
    generalised to any statement year (not just the latest two).

    Deliberately NOT net of cash (cash_by_year is accepted but unused -
    kept in the signature so both call sites don't need touching again).
    Subtracting cash here matched the hand-covered tickers (AUB/CSL/RMD,
    all normally levered) but breaks down for a cash-rich, low-debt name:
    on OCL.AX, subtracting cash left an invested-capital base of ~$10-14M
    against ~$25M of NOPAT - a ~250% ROIC - while TradingView and the
    user's own spreadsheet both show ~25-40% for the same ticker, which
    is what (equity + debt) with no cash netting reproduces."""
    if target_year not in years_desc:
        return None
    idx = years_desc.index(target_year)
    points = []
    for y in years_desc[idx:idx + 2]:
        eq = equity_by_year.get(y)
        if eq is None:
            continue
        points.append(eq + (debt_by_year.get(y) or 0))
    if not points:
        return None
    return sum(points) / len(points)


def _avg_invested_capital(bundle):
    """TTM-point convenience wrapper around
    _avg_invested_capital_for_year, using the newest statement year and
    the one before it."""
    equity_s = _series(bundle["balance"], "stockholders_equity")
    if not equity_s:
        return None
    years_desc = [y for y, _ in equity_s]
    equity_by_year = dict(equity_s)
    debt_by_year = dict(_series(bundle["balance"], "total_debt"))
    cash_by_year = dict(_series(bundle["balance"], "cash"))
    return _avg_invested_capital_for_year(equity_by_year, debt_by_year, cash_by_year, years_desc, years_desc[0])


def _total_investments(balance_df):
    """"Total Investments (TTM)": a real balance-sheet investments line in
    the workbook, NOT total debt (a crude placeholder used before this
    fix). Summed across whichever of these rows the statement actually
    has; None (metric dropped, not shown as total debt) if none exist."""
    names = ["Investments And Advances", "Other Short Term Investments", "Long Term Equity Investment"]
    total, found = 0.0, False
    for name in names:
        v = _latest(balance_df, name)
        if v is not None:
            total += v
            found = True
    return total if found else None


def _build_cost_of_capital(bundle, ticker, ref):
    b = _basics(bundle)
    info, mcap, ccy = b["info"], b["market_cap"], b["currency"]
    shares = b["shares"]
    total_debt = _latest(bundle["balance"], "total_debt")
    long_term_debt = _latest(bundle["balance"], "long_term_debt")
    interest_expense, interest_expense_flagged, interest_expense_estimated = _interest_expense_ttm(bundle)
    pretax_income = _latest(bundle["income"], "pretax_income")
    tax_provision = _latest(bundle["income"], "tax_provision")
    revenue = _latest(bundle["income"], "revenue")
    is_financials = _ac_is_financials(info, ticker=ticker)
    operating_income, _operating_income_estimated = ebit_ttm(bundle, is_financials, revenue, info)
    equity = _latest(bundle["balance"], "stockholders_equity")
    cash = _latest(bundle["balance"], "cash")
    # Data-correctness audit A4a: same unbounded-ratio bug as _build_
    # fundamentals's NOPAT line above - a loss year or near-zero pretax
    # income made this ratio swing arbitrarily (even negative), which
    # both _wacc_for's cost-of-debt/NOPAT and _roic_for's NOPAT below
    # would otherwise inherit uncorrected. Clamped via the shared helper.
    tax_ttm = effective_tax_rate(tax_provision, pretax_income)

    ev = (mcap + (total_debt or 0) - (cash or 0)) if mcap is not None else None

    # Cost of equity is ONE constant across every year - the workbook does
    # exactly this (a single hand-set cost-of-equity cell feeds every
    # period), so this is computed once here, not per-year.
    ce_result = _safe(capm_engine.resolve_discount_rate, info, ccy)
    cost_of_equity, ce_meta = ce_result if ce_result else (None, {})
    ce_flagged = bool((ce_meta or {}).get("defaulted"))

    equity_by_year = dict(_series(bundle["balance"], "stockholders_equity"))
    debt_by_year = dict(_series(bundle["balance"], "total_debt"))
    ltd_by_year = dict(_series(bundle["balance"], "long_term_debt"))
    cash_by_year = dict(_series(bundle["balance"], "cash"))
    interest_by_year = dict(_series(bundle["income"], "interest_expense"))
    op_income_by_year = dict(ebit_series(bundle, is_financials))
    # TASK 34 (5 Nov 2026, MFF.AX live case, Director-approved): only
    # read when is_financials - same ROE-for-ROIC substitution
    # precedent as moat_engine.py's _year_return_series().
    net_income_by_year = dict(_series(bundle["income"], "net_income"))
    years_desc = [y for y, _ in _series(bundle["balance"], "stockholders_equity")]
    year_end_prices = _year_end_prices(bundle["prices_10y"], bundle["income"])

    def _wacc_for(e_val, ltd_val, int_val, ltd_flagged):
        """WACC_Y = E/(E+LTD)*CoE + LTD/(E+LTD)*(Int/LTD)*(1-tax_ttm) -
        decoded from Cost of Capital Analysis. LTD 0/None -> 100% equity
        weight (flagged)."""
        if cost_of_equity is None or e_val is None:
            return None, False
        if not ltd_val:
            return cost_of_equity, True
        weight_e = e_val / (e_val + ltd_val)
        weight_d = ltd_val / (e_val + ltd_val)
        cost_of_debt = (abs(int_val) / ltd_val) * (1 - tax_ttm) if int_val is not None else 0.0
        return weight_e * cost_of_equity + weight_d * cost_of_debt, (ltd_flagged or int_val is None)

    def _roic_for(year):
        # TASK 34 (5 Nov 2026, MFF.AX live case, Director-approved): for
        # a financials-mode ticker, substitute ROE (net income / equity)
        # for the EBIT-based NOPAT/invested-capital formula below - same
        # precedent as moat_engine.py's _year_return_series() reuses for
        # its own ROE-for-ROIC substitution.
        if is_financials:
            ni = net_income_by_year.get(year)
            eq = equity_by_year.get(year)
            return (ni / eq) if (eq and ni is not None) else None
        op_inc = op_income_by_year.get(year)
        if op_inc is None:
            return None
        nopat = op_inc * (1 - tax_ttm)
        ic = _avg_invested_capital_for_year(equity_by_year, debt_by_year, cash_by_year, years_desc, year)
        if not ic:
            return None
        return nopat / ic

    periods, wacc_vals, roic_vals = [], [], []

    # TTM point
    ltd_ttm = long_term_debt if long_term_debt is not None else total_debt
    ltd_ttm_flagged = long_term_debt is None
    wacc_ttm, wacc_ttm_flagged = _wacc_for(
        mcap, ltd_ttm, interest_expense,
        ltd_ttm_flagged or interest_expense_flagged or interest_expense_estimated,
    )
    roic_ttm = _roic_for(years_desc[0]) if years_desc else None
    if roic_ttm is None and years_desc and is_financials:
        # TASK 34 (5 Nov 2026): same year-label-mismatch recovery as the
        # non-financials branch below, but via the ROE substitution -
        # falling through to the EBIT-based recovery there would defeat
        # the whole point of the financials-mode substitution above.
        ni_ttm = net_income_by_year.get(years_desc[0])
        eq_ttm = equity_by_year.get(years_desc[0])
        if eq_ttm and ni_ttm is not None:
            roic_ttm = ni_ttm / eq_ttm
    elif roic_ttm is None and operating_income is not None and years_desc:
        # _roic_for() looks operating income up by the BALANCE SHEET's own
        # newest year label, in a dict keyed by the INCOME STATEMENT's own
        # year labels - normally the same year, but when the two
        # statements' fiscal year-end dates land in different calendar
        # years (seen on FID.AX) that lookup misses and silently returns
        # None, taking the whole TTM bar (and often the whole chart, if
        # every historical year has the same mismatch) down with it - not
        # a bad VALUE this time, a lookup that finds nothing. Recover
        # using the plausibility-checked operating_income above (same
        # value/fallback the Fundamentals tab's ROIC now uses) paired with
        # the TTM invested capital, rather than leave the TTM point
        # missing whenever the two statements' years don't line up.
        ic_ttm = _avg_invested_capital_for_year(
            equity_by_year, debt_by_year, cash_by_year, years_desc, years_desc[0]
        )
        if ic_ttm:
            roic_ttm = (operating_income * (1 - tax_ttm)) / ic_ttm
    # Per the owner's choice: a period only renders when BOTH bars can be
    # computed - a WACC-only (or ROIC-only) bar reads as a rendering
    # glitch rather than a real, deliberate data gap. Same rule applied
    # to the historical-year loop below, for the identical reason.
    if wacc_ttm is not None and roic_ttm is not None:
        periods.append("TTM")
        wacc_vals.append(wacc_ttm)
        roic_vals.append(roic_ttm)

    # current_year-2, -4, -5 points - only years the statements actually
    # cover; with yfinance's usual 4-yr depth, -5 (and often -4) will
    # simply be missing, which is fine.
    for target_year in _year_points()[1:]:
        if target_year not in years_desc:
            continue
        if years_desc and target_year == years_desc[0]:
            # y-2/-4/-5 is relative to TODAY's calendar year, but the TTM
            # point above is really "the latest fiscal year on file" - for
            # a ticker whose most recent filed FY is already 2 (or more)
            # years behind today (a common lag, not just a stale-data
            # edge case), one of those computed years can land on the
            # exact same fiscal year as TTM. ROIC would then be a bit-for-
            # bit duplicate of the TTM bar (it doesn't use market price at
            # all), which reads as a rendering glitch rather than real
            # data - skip it rather than show the same year twice.
            continue
        e_y = None
        py = year_end_prices.get(target_year)
        if py is not None and shares:
            e_y = py * shares  # flagged implicitly - today's share count on a historical year
        ltd_y = ltd_by_year.get(target_year)
        ltd_y_flagged = ltd_y is None
        if ltd_y is None:
            ltd_y = debt_by_year.get(target_year)
        # Same plausibility gate as the TTM figure (_plausible_interest_
        # for_debt), applied per-year: that year's own reported interest
        # expense checked against that year's own debt, estimated at 6%
        # of debt when it fails the window.
        int_y, int_y_estimated = _plausible_interest_for_debt(interest_by_year.get(target_year), ltd_y)
        wacc_y, wacc_y_flagged = _wacc_for(e_y, ltd_y, int_y, ltd_y_flagged or int_y_estimated)
        roic_y = _roic_for(target_year)
        # Confirmed on a real ticker (YELP, 2021): WACC can compute for a
        # year (it only needs price/shares/debt/interest) while ROIC
        # can't (a specific year's Operating Income cell is missing from
        # the statement, even though the column itself exists) - leaving
        # a WACC bar with no ROIC partner, which reads as a chart bug
        # rather than the real data gap it is. Skip the whole period
        # unless BOTH compute, so every bar shown always has its pair.
        if wacc_y is None or roic_y is None:
            continue
        periods.append(target_year)
        wacc_vals.append(wacc_y)
        roic_vals.append(roic_y)

    metrics = []

    def add(label, value, fmt, flagged=False):
        if value is None:
            return
        metrics.append(_metric(ref, "Cost of Capital", label, ticker, value, fmt, flagged=flagged))

    add("Market Cap (TTM)", mcap, "cur")
    add("Enterprise Value (TTM)", ev, "cur")
    add("Long Term Debt (TTM)", ltd_ttm, "cur", flagged=ltd_ttm_flagged)
    add("Interest Expense (TTM)", interest_expense, "cur",
        flagged=interest_expense_flagged or interest_expense_estimated)
    add("ROIC (TTM)", roic_ttm, "pct", flagged=True)
    add("Income Before Tax (TTM)", pretax_income, "cur")
    add("WACC", wacc_ttm, "pct", flagged=wacc_ttm_flagged or ce_flagged)
    add("Total Investments (TTM)", _total_investments(bundle["balance"]), "cur", flagged=True)

    wacc_roic_series = None
    if any(v is not None for v in wacc_vals) or any(v is not None for v in roic_vals):
        wacc_roic_series = {
            "wacc": {"periods": periods, "values": wacc_vals},
            "roic": {"periods": periods, "values": roic_vals},
        }

    return {"metrics": metrics, "wacc_roic_series": {ticker: wacc_roic_series} if wacc_roic_series else {}}


# -----------------------------------
# Fair Value
# -----------------------------------

def _equity_growth_rate(bundle):
    """Historical per-share stockholders'-equity CAGR, gated the same way
    fcf_valuation_engine.estimate_growth() gates the DCF's own growth rate -
    the raw endpoint-to-endpoint CAGR alone let a thin, noisy equity base on
    a micro-cap compound into a fantasy valuation (84%+ raw on a name like
    ETST).

    Two backstops, applied independently:
      - CLEAN check: trusted only when the per-share series isn't too
        volatile (coefficient of variation <= 0.60, same threshold and same
        helper the DCF's own historical-CAGR trust check uses). A noisy
        series (a capital raise, an impairment) makes the CAGR endpoints
        meaningless regardless of sign, so an unclean series returns
        unavailable entirely (None) rather than a number - equity growth
        has no second source to fall back to the way the DCF does, and this
        method already degrades gracefully to "not shown" for missing
        balance-sheet data, so that's the natural failure mode here too.
      - FLOOR/CEILING: a clean rate is then clamped to [0, ceiling], where
        ceiling is the SAME market-cap-tiered ceiling the DCF uses
        (fcf_valuation_engine.growth_ceiling_for - 8%/12%/16%/20% by size)
        rather than a second, separately-tuned number. The floor stops a
        shrinking-equity name from producing a negative fair value; the
        ceiling stops a hot-but-clean CAGR from compounding into the same
        kind of fantasy number for 10 years.

    Returns (growth_rate, capped) - capped is True only when the ceiling
    actually bound (mirrors the DCF's own governor="Cap"), so callers can
    flag the number as an estimate the same way the DCF does. Returns
    (None, False) whenever the series isn't usable at all.

    B2.4 fix (27 Sep 2026, owner-directed, CONFIRMED BUG): two separate
    mismatches in how this per-share series was built.
      1. Every year's equity used TODAY's constant sharesOutstanding as
         the denominator - a company that issued or bought back shares
         over the window gets a per-share series that's wrong for every
         year except the newest, silently misstating the whole CAGR
         (unlike _book_value_growth_entry() elsewhere in this module,
         where a constant share count algebraically CANCELS out of a
         single-year (v-v0)/abs(v0) ratio - it does NOT cancel here,
         since per_share feeds a multi-year (newest/oldest)^(1/n)
         formula). Fixed: each year's OWN "Ordinary Shares Number"
         balance-sheet row, falling back to today's count only for a
         year that row doesn't cover (never fabricated further back).
      2. n (elapsed years) was the column COUNT, not the real calendar
         span - a gap in the statement history (a missing year) would
         understate elapsed time and overstate the CAGR. Fixed: n comes
         from the actual dates of the oldest and newest columns used,
         falling back to the column count only when a date can't be
         read at all (same "don't fake it" discipline the DCF's own
         growth gating already follows elsewhere).

    Owner decision (3 Oct 2026): the earnings-shaped growth_ceiling_for()
    cap (and the GROWTH_FLOOR floor) are REMOVED from this function -
    both now belong to the three-way governor _equity_10y_method()
    applies (history vs ROE x retention vs earnings growth + 10 points),
    not to this function alone. Returns (raw_cagr, None) - raw_cagr is
    the clean per-share CAGR, UNCLAMPED (it can be negative), whenever
    the CoV <= 0.60 gate passes; (None, None) whenever the series isn't
    usable at all (same gating as before: fewer than 2 dated equity
    figures, no today's share count, a non-positive oldest figure, zero
    elapsed time, or a CoV > 0.60 series too volatile to trust). The
    second element is kept (always None) only so existing callers'
    `g_eq, _ = _equity_growth_rate(bundle)`-shaped unpacking keeps
    working unchanged."""
    equity_dated = [(d, v) for d, v in _series_with_dates(bundle["balance"], "stockholders_equity") if v]
    shares_by_date = {
        d: v for d, v in _series_with_dates(bundle["balance"], "ordinary_shares_number") if v and d
    }
    info = bundle.get("info") or {}
    today_shares = info.get("sharesOutstanding")
    if len(equity_dated) < 2 or not today_shares:
        return None, None
    per_share = []
    for d, v in equity_dated:
        shares_y = shares_by_date.get(d) or today_shares
        per_share.append(v / shares_y)
    newest, oldest = per_share[0], per_share[-1]
    newest_date, oldest_date = equity_dated[0][0], equity_dated[-1][0]
    if newest_date and oldest_date and newest_date != oldest_date:
        n = (newest_date - oldest_date).days / 365.25
    else:
        n = len(equity_dated) - 1
    if oldest <= 0 or n <= 0:
        return None, None
    try:
        raw = (newest / oldest) ** (1 / n) - 1
    except (ValueError, ZeroDivisionError):
        return None, None
    if fcf_valuation_engine._coeff_of_variation(per_share) > 0.60:
        return None, None  # too volatile to trust the CAGR at all
    return raw, None


# Owner decision (3 Oct 2026): the book side's growth rate is now the
# LOWEST of three caps (see _equity_10y_method() below) rather than the
# historical CAGR alone capped at an earnings-shaped ceiling - a cap
# designed for earnings, not book. EQUITY_RETENTION_WINDOW_YEARS (5) is
# the window the ROE x retention cap's own payout-ratio average uses.
EQUITY_RETENTION_WINDOW_YEARS = 5


def _avg_payout_ratio_5y(bundle, normalized_eps):
    """The 5-year average payout ratio (dividend-per-share / that same
    fiscal year's normalised diluted EPS, paired by the same year-label
    convention _value_created() already pairs _dividends_per_share_
    by_year() against _eps_series()'s own fiscal-year labels) - the
    input the new ROE x retention cap's "retention = 1 - avg payout"
    needs. A year with no EPS (<=0, or missing from the window) is
    skipped; a year with no dividend payment at all counts as a
    genuine 0% payout that year (not skipped), UNLESS the ticker has no
    dividend history whatsoever, in which case this returns None so the
    caller can default retention to 1.0 rather than fabricate a 0%
    payout for a stock that has simply never paid one."""
    dividends = bundle.get("dividends") or {}
    if not (dividends.get("dates") or dividends.get("amounts")):
        return None
    growth_series = (normalized_eps or {}).get("growth_series") or []
    dps_by_year = _dividends_per_share_by_year(dividends)
    ratios = []
    for year, eps in growth_series[:EQUITY_RETENTION_WINDOW_YEARS]:
        if eps is None or eps <= 0:
            continue
        ratios.append(dps_by_year.get(year, 0.0) / eps)
    if not ratios:
        return None
    return sum(ratios) / len(ratios)


def _earnings_power_multiple(g_earn):
    """The ten-year earnings-sum multiple the Rational Compounder's
    "Earnings power" line shows: ((1+g_earn)^10 - 1) / g_earn - the FV
    factor of a $1/yr growing annuity, i.e. how many times today's
    earnings the next 10 years of (undiscounted) earnings sum to. The
    g_earn -> 0 limit of that formula is 10 (ten flat $1 payments)."""
    if abs(g_earn) < 1e-9:
        return 10.0
    return (((1 + g_earn) ** 10) - 1) / g_earn


def _equity_10y_method(bundle, g_earn, normalized_eps=None):
    """The workbook's real "Equity Method 10y" (Valuation!U = DE x fx,
    decoded from the actual cell): equity net of this year's earnings,
    compounded at the BOOK growth rate for 10 years, PLUS net income
    projected as a growing annuity over 10 years at the OWNER-EARNINGS
    growth rate the site's own DCF used for this ticker - both
    discounted at a flat 3% ("inflation for this calc only", matching
    the workbook's own CT cell and the hand-built data's displayed 3.0%
    discount rate) - per share.

        equity_10y = ( (E - NI) * (1+g_eq)^10 / (1.03)^10
                     +  NI * ((1+g_earn)^10 - 1) / g_earn / (1.03)^10
                     ) / shares

    g_earn is dcf_result["growth"] - the workbook feeds the same "Owner
    Earnings Growth Rate" cell into both the DCF and this method, so the
    method is dropped entirely if the DCF has no growth figure to share.
    (E - NI) is deliberately NOT clamped at zero - it can legitimately go
    negative for a high-ROE company, and the workbook doesn't clamp it
    either.

    Owner decision (3 Oct 2026): g_eq (the book side's growth rate) used
    to be the historical per-share equity CAGR capped at an EARNINGS-
    shaped ceiling (fcf_valuation_engine.growth_ceiling_for) - a cap
    designed for earnings, not book; equity legitimately grows faster
    than earnings for a high-ROE retainer (ROE x retention). That cap is
    removed (growth_ceiling_for is no longer used here). g_eq is now the
    LOWEST of three candidates, floored at 0:

        g_eq = max(0, min(hist_equity_cagr, roe x retention, g_earn + 0.10))

      - hist_equity_cagr: the existing clean per-share equity CAGR (same
        CoV <= 0.60 gate as before, via _equity_growth_rate() - an
        unclean series still drops the method entirely, as today).
      - roe x retention: info["returnOnEquity"] (trailing) x retention,
        where retention = 1 - the 5-year average payout ratio (see
        _avg_payout_ratio_5y(); no dividend history -> retention 1.0).
        Skipped entirely (not a candidate) when returnOnEquity is
        missing.
      - g_earn + 10 points: the same owner-earnings growth rate this
        method's earnings annuity already uses, plus a flat 10-point
        allowance for book to run ahead of earnings.

    Which candidate bound is recorded as `governor` - one of "history",
    "roe_x_retention", "earnings_plus10", or "floor" (the min of the
    three was itself negative, floored to 0) - alongside the three
    candidate values themselves (`candidates`, a dict; "roe_x_retention"
    is None when that cap was skipped), both returned for display.

    Push 3 (owner-directed, 30 Sep 2026): `normalized_eps` (see
    _normalized_eps()'s own docstring), when given, REPLACES the raw
    net_income this formula compounds - a one-off write-down that
    collapses a single year's net income shouldn't drag a 10-year
    projection negative any more than it should PE Trailing's headline
    value (the CSL live symptom: "Rational Compounder -$42.28 with
    Equity Growth 0.0%" was exactly this - the raw net_income input
    itself was the write-down-depressed figure). Converted back to a
    total-dollar figure (normalized_eps["value"] * shares) so the rest
    of the formula (which works in total-equity/total-NI dollars, not
    per-share, until the final /shares) is unchanged.

    Returns a 7-tuple now (was 5): (value, g_eq, discount,
    g_eq_flagged, reason, governor, candidates) - g_eq_flagged is True
    whenever something other than the plain historical rate governed
    (i.e. governor != "history"), same "estimate, shown in red"
    convention as before. reason is None when a value was produced,
    else "negative_earnings" (normalized_eps was given but has no
    usable value) so the caller can show why the method is withheld
    instead of silently omitting it."""
    if g_earn is None:
        return None
    equity = _latest(bundle["balance"], "stockholders_equity")
    net_income = _latest(bundle["income"], "net_income")
    shares, _ = _whole_company_shares(bundle)  # audit A3
    hist_equity_cagr, _ = _equity_growth_rate(bundle)
    if equity is None or net_income is None or not shares or hist_equity_cagr is None:
        return None
    if normalized_eps is not None:
        _neps = normalized_eps.get("value")
        if _neps is None or _neps <= 0:
            return None, None, None, None, "negative_earnings", None, None
        net_income = _neps * shares

    info = bundle.get("info") or {}
    roe = info.get("returnOnEquity")
    avg_payout = _avg_payout_ratio_5y(bundle, normalized_eps)
    retention = 1.0 if avg_payout is None else max(0.0, min(1.0, 1.0 - avg_payout))
    roe_x_retention = (roe * retention) if roe is not None else None
    earnings_plus10 = g_earn + 0.10

    candidates = {
        "history": hist_equity_cagr, "roe_x_retention": roe_x_retention,
        "earnings_plus10": earnings_plus10,
    }
    _available = {k: v for k, v in candidates.items() if v is not None}
    _governor, _min_value = min(_available.items(), key=lambda kv: kv[1])
    if _min_value < 0:
        g_eq, governor = 0.0, "floor"
    else:
        g_eq, governor = _min_value, _governor
    g_eq_flagged = governor != "history"

    discount = 0.03
    disc10 = (1 + discount) ** 10
    equity_term = (equity - net_income) * ((1 + g_eq) ** 10) / disc10
    if abs(g_earn) < 1e-9:
        # Limit of the growing-annuity FV formula as g -> 0.
        annuity_fv = net_income * 10
    else:
        annuity_fv = net_income * (((1 + g_earn) ** 10) - 1) / g_earn
    earnings_term = annuity_fv / disc10
    value_per_share = (equity_term + earnings_term) / shares
    return value_per_share, g_eq, discount, g_eq_flagged, None, governor, candidates


# Owner decision (3 Oct 2026): PE Forward's multiplier is now the median
# of the last PE_FORWARD_5Y_WINDOW (5) fiscal-year P/Es, not today's
# single-day multiple - a de-rating or a spike should not carry straight
# into a five-year forecast. PE_FORWARD_5Y_MIN_YEARS (3) usable years are
# required before the median is trusted; below that, the method falls
# back to today's P/E (flagged). PE_FORWARD_5Y_FLOOR/_CEIL clamp the
# multiple actually applied either way, so one extreme year (a near-zero
# EPS, a deep de-rating) can't send a 5-year-out forecast off a cliff.
PE_FORWARD_5Y_WINDOW = 5
PE_FORWARD_5Y_MIN_YEARS = 3
PE_FORWARD_5Y_FLOOR = 5.0
PE_FORWARD_5Y_CEIL = 40.0

# TASK 33 (Director-directed, owner-reported, 5 Nov 2026): Yahoo's
# info["forwardEps"] is taken at face value with no plausibility check
# against the stock's own normalised EPS - COKE live case: forwardEps
# $38.94 vs normalised (diluted) EPS $6.82, a 5.7x ratio, driving PE
# Forward to $836 (COKE's 10-for-1 split, effective 27 May 2025, is a
# likely but NOT verified explanation - a stale/mis-scaled Yahoo
# estimate carried at the pre-split share count). forward_eps is
# rejected (falls back to the existing trailing-EPS-compounded-at-
# g_earn path) whenever forward_eps / normalised_eps falls outside
# this window - named constants, not magic numbers, so every other
# forwardEps use site this task's own report lists can share them.
FORWARD_EPS_PLAUSIBILITY_MIN_RATIO = 0.5
FORWARD_EPS_PLAUSIBILITY_MAX_RATIO = 2.0


def implausible_forward_eps_ratio(forward_eps, normalized_eps_value):
    """True when forward_eps isn't within [FORWARD_EPS_PLAUSIBILITY_
    MIN_RATIO, FORWARD_EPS_PLAUSIBILITY_MAX_RATIO] of normalized_eps_
    value - shared by every forwardEps use site this task's own report
    lists, so the plausibility rule can never drift between them. False
    (never implausible) when normalized_eps_value isn't itself a usable
    positive number - there's nothing to check the ratio against, and
    each caller already has its own handling for a missing/negative
    normalised EPS."""
    if forward_eps is None or normalized_eps_value is None or normalized_eps_value <= 0:
        return False
    ratio = forward_eps / normalized_eps_value
    return ratio < FORWARD_EPS_PLAUSIBILITY_MIN_RATIO or ratio > FORWARD_EPS_PLAUSIBILITY_MAX_RATIO


def _fair_pe_5y(bundle, normalized_eps):
    """The "5-yr average P/E" PE Forward now applies: the MEDIAN of up to
    PE_FORWARD_5Y_WINDOW (5) fiscal-year P/Es, each = that fiscal year's
    own period-end price (via _year_end_prices(), matched to the
    statement's real end date, never a calendar-year bucket) divided by
    that year's normalised diluted EPS (normalized_eps()'s own
    "growth_series" - the same newest-first fiscal-year series
    _eps_series() returns, but with one-off-distorted years already
    excluded - see that function's own docstring). A year is skipped
    when its EPS is <= 0 or no matched year-end price exists.

    Median rather than mean so one odd year (a single de-rating, a
    single spike) can't dominate the 5-year read the way a mean would.

    Returns (fair_pe, reason): reason is None when the median was
    computed from >= PE_FORWARD_5Y_MIN_YEARS (3) usable years; the
    median itself is NOT clamped here (the caller clamps the multiple
    it actually applies, whichever source it came from - see
    _pe_forward_method()). Returns (None, "insufficient_history") when
    fewer than 3 years are usable - nothing in that window differs
    enough from "today's P/E" to be trusted as a 5-year average, so the
    caller falls back to today's multiple instead."""
    growth_series = (normalized_eps or {}).get("growth_series") or []
    prices_by_year = _year_end_prices(bundle.get("prices_10y") or {}, bundle.get("income"))
    pes = []
    for year, eps in growth_series[:PE_FORWARD_5Y_WINDOW]:
        if eps is None or eps <= 0:
            continue
        price = prices_by_year.get(year)
        if price is None:
            continue
        pes.append(price / eps)
    if len(pes) < PE_FORWARD_5Y_MIN_YEARS:
        return None, "insufficient_history"
    sorted_pes = sorted(pes)
    n = len(sorted_pes)
    median_pe = (
        sorted_pes[n // 2] if n % 2 == 1
        else (sorted_pes[n // 2 - 1] + sorted_pes[n // 2]) / 2
    )
    return median_pe, None


def _pe_forward_method(bundle, g_earn, discount_rate, normalized_eps=None):
    """Workbook's real pe_forward (Valuation!J = Forecast EPS(5y) x Actual
    P/E x fx): Forecast EPS(5y) = eps_ttm x (1+g_earn)^5 (net income
    compounded 5y / shares, i.e. trailing EPS grown at the DCF's own
    owner-earnings growth rate); Actual P/E = price / eps_ttm (today's
    actual multiple, NOT an average).

    Owner-reported bug fix (28 Sep 2026): forecast_eps_5y x actual_pe is
    a YEAR-5 price estimate (what the stock might trade at in 5 years,
    at today's multiple) - it was being shown as today's Intrinsic
    Value with no discounting at all (e.g. a reported $429.88 "IV" for
    a stock whose actual present value, discounted at its own 9.3% DCF
    discount rate, is ~$276). Now discounted back 5 years at the SAME
    discount_rate the DCF box (dcf_result["discount_rate"]) already
    uses, so it's a genuine present value comparable to the other
    methods on this chart, not a future price.

    Push 3 (owner-directed, 30 Sep 2026): Forecast EPS(5y) now prefers
    Yahoo's own analyst forward EPS estimate (info["forwardEps"]) when
    present - a genuine forward-looking consensus figure, unaffected by
    a past one-off write-down the way trailing EPS is - over trailing-
    EPS-compounded-at-g_earn. The CSL live symptom ("PE Forward is
    missing entirely") was this method's OWN trailing-EPS guard
    correctly refusing a negative trailing EPS, but with no fallback to
    a forecast Yahoo already had on hand. `normalized_eps` (see
    _normalized_eps()'s own docstring) replaces the raw trailing EPS
    for the "today's P/E" multiple (price / EPS) and for the
    compounding fallback when Yahoo has no forward estimate - same
    one-off-resistant figure PE Trailing now uses, so the multiple this
    method applies isn't itself poisoned by the same write-down.

    Bug fix (1 Oct 2026, owner-directed, KNSL/Kinsale Capital live
    case): info["forwardEps"] is Yahoo's NEXT-FISCAL-YEAR consensus,
    not a year-5 figure - Push 3 above used it directly as
    forecast_eps_5y with no further compounding, then discounted it
    back 5 years, undervaluing every covered company by ~35-40% on
    this method. Now compounded the remaining 4 years at the DCF's own
    g_earn (forward_eps is already "1 year out"; the trailing-EPS
    fallback just below needs all 5 years since it starts from TODAY's
    EPS). Discounting (5 years at discount_rate) and the "today's P/E"
    multiple are both unchanged.

    Owner decision (3 Oct 2026): the YEAR-5 PRICE this method builds
    (forecast_eps_5y x multiple) now multiplies by fair_pe_5y - the
    median of the last 5 fiscal-year P/Es (see _fair_pe_5y() above),
    clamped to [PE_FORWARD_5Y_FLOOR, PE_FORWARD_5Y_CEIL] - not by
    today's single-day multiple, which carries short-term noise (a
    de-rating or a spike) straight into a five-year forecast. today's
    multiple (now `today_pe`, was `actual_pe`) is still computed and
    still returned, for display alongside fair_pe_5y, but no longer
    drives the valuation itself. When fewer than
    PE_FORWARD_5Y_MIN_YEARS (3) fiscal years are usable, fair_pe_5y
    falls back to today's own multiple (still clamped), tagged via
    pe_forward_multiple_source = "current (insufficient history)" so
    the caller can say so.

    Returns an 8-tuple now (was 6): (value, forecast_eps_5y,
    fair_pe_5y, today_pe, year5_price_undiscounted, reason,
    forward_eps_used, pe_forward_multiple_source, forward_eps_rejected_note) -
    reason is None when a value was produced, "no_analyst_forecast"
    when Yahoo has no forward EPS AND the normalised EPS isn't usable
    either (nothing to compound from), "negative_earnings" when a
    forward EPS exists but there's no usable EPS to build today's P/E
    multiple from. forward_eps_used is Yahoo's own raw next-FY figure,
    set only when that branch actually fired (None on the trailing-EPS-
    compounded fallback, which has no separate "next FY" figure to
    show) - lets the caller display both "Forward EPS (next FY)" and
    "Forecast EPS (yr 5)" side by side instead of implying forwardEps
    itself already was the year-5 number. value is None (method not
    offered) when g_earn/price/discount_rate aren't all available - a
    year-5 estimate with no discount rate to bring it back to today
    isn't a usable Intrinsic Value, so it's withheld rather than shown
    undiscounted again.

    TASK 33 (Director-directed, owner-reported, 5 Nov 2026, COKE live
    case): forward_eps is rejected - the trailing-EPS-compounded
    fallback is used instead, exactly as if Yahoo had given no forward
    EPS at all - whenever implausible_forward_eps_ratio() says it's
    more than FORWARD_EPS_PLAUSIBILITY_MAX_RATIO (2.0x) above or below
    FORWARD_EPS_PLAUSIBILITY_MIN_RATIO (0.5x) the normalised EPS this
    same method already uses for its "today's P/E" multiple - COKE's
    $38.94 forwardEps against a $6.82 normalised EPS (5.7x) is exactly
    this case (likely, but NOT verified, explained by COKE's 10-for-1
    split effective 27 May 2025 - a stale/mis-scaled Yahoo estimate
    carried at the pre-split share count). forward_eps_rejected_note is
    None unless this fired, in which case it's the exact reader-facing
    string ("analyst forward EPS rejected: {ratio:.1f}x normalised
    EPS") the caller shows in the PE Forward detail text - and one
    "[forward_eps] <TICKER> rejected ..." line is logged via print()
    (this module has no logger of its own; every other per-ticker
    rejection/fallback decision in this codebase that needs a Railway-
    visible trace uses this same bare print() convention)."""
    if g_earn is None or discount_rate is None or discount_rate <= -1:
        return None
    info = bundle.get("info") or {}
    price_now = info.get("currentPrice") or info.get("regularMarketPrice")
    if not price_now:
        return None
    base_eps = normalized_eps.get("value") if normalized_eps is not None else None
    forward_eps = info.get("forwardEps")
    forward_eps_used = None
    forward_eps_rejected_note = None
    if forward_eps is not None and forward_eps > 0 and implausible_forward_eps_ratio(forward_eps, base_eps):
        ratio = forward_eps / base_eps
        ticker = info.get("symbol") or "?"
        print(f"[forward_eps] {ticker} rejected forwardEps={forward_eps:.2f} "
              f"vs normalised EPS={base_eps:.2f} (ratio {ratio:.1f}x)")
        forward_eps_rejected_note = f"analyst forward EPS rejected: {ratio:.1f}x normalised EPS"
        forward_eps = None
    if forward_eps is not None and forward_eps > 0:
        forecast_eps_5y = forward_eps * ((1 + g_earn) ** 4)
        forward_eps_used = forward_eps
    elif base_eps is not None and base_eps > 0:
        forecast_eps_5y = base_eps * ((1 + g_earn) ** 5)
    else:
        return None, None, None, None, None, "no_analyst_forecast", None, None, forward_eps_rejected_note
    if base_eps is None or base_eps <= 0:
        return None, None, None, None, None, "negative_earnings", None, None, forward_eps_rejected_note
    today_pe = price_now / base_eps
    fair_pe_5y, _ = _fair_pe_5y(bundle, normalized_eps)
    if fair_pe_5y is None:
        fair_pe_5y = today_pe
        pe_forward_multiple_source = "current (insufficient history)"
    else:
        pe_forward_multiple_source = "5yr_average"
    fair_pe_5y = max(PE_FORWARD_5Y_FLOOR, min(PE_FORWARD_5Y_CEIL, fair_pe_5y))
    year5_price = forecast_eps_5y * fair_pe_5y
    value = year5_price / ((1 + discount_rate) ** 5)
    return (
        value, forecast_eps_5y, fair_pe_5y, today_pe, year5_price, None,
        forward_eps_used, pe_forward_multiple_source, forward_eps_rejected_note,
    )


def _dcf_valuation_and_inputs(info, price, canonical_dcf_result, ticker=None):
    """The Fair Value tab's "dcf" row - value plus every input shown
    alongside it (perpetual/discount/growth/tier/source/capex basis/
    sanity flag) - factored out of _build_fair_value() (28 Sep 2026,
    owner-directed, "always-live DCF row" fix) so build_sections()'s
    cache-hit path (see its own comment) can recompute JUST this one row
    with a FRESH canonical_dcf_result on every call, without touching
    the other three valuation methods (PE Forward/PE Trailing/Equity
    10y/Rational Compounder), which stay served from the 24h section
    cache unchanged - the owner's explicit instruction: the DCF row must
    always show the live resolver_engine.resolve_intrinsic_value() value
    (same call the Deep Dive gauge makes), the other methods can stay
    cached.

    Pure - no I/O, no caching of its own. Returns (None, None) when
    canonical_dcf_result has no usable value, so the caller omits the
    row entirely - identical to the row simply never having existed,
    matching this function's own prior inline behavior."""
    canonical_dcf_result = canonical_dcf_result or {}
    dcf_value = canonical_dcf_result.get("value")
    if dcf_value is None:
        return None, None

    # Owner-reported (28 Sep 2026): the Perpetual Rate is resolved
    # from the stock's OWN currency (capm_engine.PERPETUAL_GROWTH_
    # BY_CCY - AUD 2.5% / USD 2.0%), so a bare "2.0%" invited the
    # question "does this match the 2.5% used elsewhere?" - it's
    # not supposed to for a USD stock. Naming the currency inline
    # answers that on sight instead of requiring a code dig.
    _dcf_ccy = (info.get("currency") or "").upper()
    _perp_label = f"Perpetual Rate ({_dcf_ccy})" if _dcf_ccy else "Perpetual Rate"
    # Growth-path option E (owner-directed follow-up to 0d7ee0b, 28 Sep
    # 2026): growth is flat for years 1-5, then fades to a market-cap-
    # tiered end rate (floored at the currency perpetual rate) by year
    # 10 - see fcf_valuation_engine.dcf_intrinsic_value()'s own stage-1
    # loop comment. Terminal value after year 10 still uses the
    # currency perpetual rate, unchanged - that's why this uses
    # growth_end_rate, not perpetual_rate. Shown as "X% for 5 yrs, then
    # fades to Y% by yr 10" (format="raw" - a display-ready string, not
    # a number _cp_format() should try to reformat) so this row doesn't
    # read as "a flat X% for all 10 years", which it no longer is.
    _dcf_growth = canonical_dcf_result.get("growth")
    _dcf_end_rate = canonical_dcf_result.get("growth_end_rate")
    if _dcf_growth is not None and _dcf_end_rate is not None:
        _growth_display = f"{_dcf_growth * 100:.1f}% for 5 yrs, then fades to {_dcf_end_rate * 100:.1f}% by yr 10"
        _growth_fmt = "raw"
    else:
        _growth_display = _dcf_growth
        _growth_fmt = "pct"
    # A6/growth-rewrite (28 Sep 2026, owner-directed), relabelled by the
    # growth-never-zero rewrite (30 Sep 2026, owner-directed) to match
    # app.py's Deep Dive caption exactly (_dd_growth_source_labels) -
    # "one value everywhere" needs the SAME source label everywhere too,
    # not just the same number. Growth NEVER resolves to a flat 0%/
    # "default assumption" any more, it resolves to this stock's own
    # tier end rate.
    _growth_source_labels = {
        "analyst": "Yahoo 5y analyst", "history": "historical avg",
        "history_volatile": "historical avg (volatile, capped)",
        "info": "reported growth (single period, capped)", "manual": "manual override",
        "default": "no growth signal - tier end rate",
    }
    _growth_source_display = _growth_source_labels.get(canonical_dcf_result.get("growth_source"))
    # Step 1d (owner-directed, 30 Sep 2026): "analyst_1y" is a distinct
    # source from plain "analyst" (reads "Yahoo analyst (next year)"
    # instead of implying a 5-year figure) but has no entry in
    # _growth_source_labels above - mirrors app.py's Deep Dive caption
    # (_dd_growth_source_labels / _dd_gsrc) in substance, same reasoning,
    # but hardcoded English (not i18n.t()) since this whole Fair Value
    # tab has no i18n layer at all - see _cp_render_valuation_inputs(),
    # every label here is plain hardcoded English, and this module does
    # not import i18n.
    if canonical_dcf_result.get("growth_source") == "analyst_1y":
        _growth_source_display = (
            "Yahoo analyst (next year, capped)"
            if canonical_dcf_result.get("growth_governor") == "Cap"
            else "Yahoo analyst (next year)"
        )
    # Growth 1y-blend fix (1 Oct 2026, owner-directed, KNSL/Kinsale
    # Capital live case): same reasoning as app.py's Deep Dive caption -
    # this source always needs the two numbers interpolated, never a
    # bare label, so it's handled here rather than in
    # _growth_source_labels above. English-only text for the same
    # no-i18n-layer reason given above.
    elif canonical_dcf_result.get("growth_source") == "analyst_1y_blend":
        _1y = canonical_dcf_result.get("growth_1y_consensus")
        _hist = canonical_dcf_result.get("growth_history_capped")
        _ceil = canonical_dcf_result.get("growth_ceiling_used")
        # Continuous growth ceiling (1 Oct 2026, owner-directed): the
        # bare words "tier ceiling" named a step-table concept that no
        # longer exists - this now names the actual interpolated number
        # (e.g. "ceiling 13.5%"), one decimal, same as every other
        # percentage in this row. Falls back to the old bare phrasing
        # only if growth_ceiling_used is somehow unavailable (shouldn't
        # happen - dcf_intrinsic_value() always sets it - but a missing
        # number should never blank this row).
        _ceil_phrase = f"capped at ceiling {_ceil * 100:.1f}%" if _ceil is not None else "capped at tier ceiling"
        if _1y is not None and _hist is not None:
            _growth_source_display = (
                f"Analyst next-year consensus ({_1y * 100:.1f}%) blended "
                f"with FCF history ({_hist * 100:.1f}%, {_ceil_phrase})"
            )
    # Growth-estimate-fetch resilience fix (28 Sep 2026, owner-directed),
    # extended by the growth-never-zero rewrite (30 Sep 2026, "non_
    # positive" status): "historical avg"/"reported growth"/"no growth
    # signal" alone reads as "Yahoo has no coverage for this stock" -
    # true when yahoo_estimate_status is "no_coverage", but NOT true
    # when it's "fetch_failed" (the fetch itself broke, even after
    # retrying - Yahoo's actual coverage is unknown) or "non_positive"
    # (a REAL Yahoo estimate was found, it was just <=0 - never label
    # that "no Yahoo estimate", it genuinely has one). Applies whenever
    # something OTHER than Yahoo's own positive estimate actually drove
    # the number - see app.py's matching Deep Dive caption logic (same
    # distinction, same reasoning) and capm_engine.get_growth_
    # estimates_5y()'s own docstring.
    if canonical_dcf_result.get("growth_source") in ("history", "history_volatile", "info", "default"):
        _yahoo_status = canonical_dcf_result.get("yahoo_estimate_status")
        if _yahoo_status == "fetch_failed":
            _growth_source_display = f"{_growth_source_display} (Yahoo fetch failed)"
        elif _yahoo_status == "no_coverage":
            _growth_source_display = f"{_growth_source_display} (no Yahoo estimate)"
        elif _yahoo_status == "non_positive":
            _growth_source_display = f"{_growth_source_display} (Yahoo estimate was non-positive)"

    dcf_inputs = []
    # TASK 70 (Director-directed, owner-approved, 20 Nov 2026): the DCF's
    # actual starting FCF, plus how it was built - shown first, since
    # growth/discount/perpetual below all compound FROM this figure.
    # resolver_engine.dcf_starting_fcf_lines() is the SAME function Deep
    # Dive's own explanation calls (deep_dive_engine.py), so the two
    # screens never drift onto different wording for the same ticker.
    _dcf_starting_fcf, _dcf_starting_fcf_breakdown = resolver_engine.dcf_starting_fcf_lines(
        canonical_dcf_result, ticker=ticker
    )
    if _dcf_starting_fcf:
        dcf_inputs.append({"label": "Starting FCF", "value": _dcf_starting_fcf, "format": "raw"})
    if _dcf_starting_fcf_breakdown:
        dcf_inputs.append({"label": "FCF Build", "value": _dcf_starting_fcf_breakdown, "format": "raw"})
    dcf_inputs += [
        {"label": _perp_label, "value": canonical_dcf_result.get("perpetual_rate"), "format": "pct"},
        {
            "label": "Discount Rate", "value": canonical_dcf_result.get("discount_rate"), "format": "pct",
        },
        {"label": "Base Case Growth", "value": _growth_display, "format": _growth_fmt},
    ]
    # Push 2 (owner-directed, 30 Sep 2026): "Discount Tier" (a step-table
    # tier name) relabelled "Size premium" with the same risk-free +
    # premium breakdown text app.py's Deep Dive caption now shows - see
    # capm_engine.py's SIZE_PREMIUM_ANCHORS_USD comment for why the old
    # tier lookup became a continuous interpolation.
    _cdr_rf = canonical_dcf_result.get("risk_free_used")
    _cdr_premium = canonical_dcf_result.get("premium_used")
    _cdr_cap_usd = canonical_dcf_result.get("market_cap_usd")
    _cdr_tier = canonical_dcf_result.get("discount_tier_label")
    _cdr_rate = canonical_dcf_result.get("discount_rate")
    if _cdr_tier and _cdr_rf is not None and _cdr_premium is not None and _cdr_cap_usd is not None:
        if _cdr_cap_usd >= 1_000_000_000:
            _cdr_cap_txt = f"US${_cdr_cap_usd / 1_000_000_000:.1f}B"
        elif _cdr_cap_usd >= 1_000_000:
            _cdr_cap_txt = f"US${_cdr_cap_usd / 1_000_000:.0f}M"
        else:
            _cdr_cap_txt = f"US${_cdr_cap_usd:,.0f}"
        _cdr_note = "live" if canonical_dcf_result.get("risk_free_source") == "live" else "fallback"
        _size_premium_text = (
            f"Discount {_cdr_rate * 100:.1f}% = {_cdr_rf * 100:.1f}% risk-free ({_cdr_note}) + "
            f"{_cdr_premium * 100:.1f}% size premium ({_cdr_tier}, {_cdr_cap_txt})"
            if _cdr_rate is not None else
            f"{_cdr_rf * 100:.1f}% risk-free ({_cdr_note}) + {_cdr_premium * 100:.1f}% size "
            f"premium ({_cdr_tier}, {_cdr_cap_txt})"
        )
        dcf_inputs.append({"label": "Size premium", "value": _size_premium_text, "format": "raw"})
    elif _cdr_tier:
        dcf_inputs.append({"label": "Size premium", "value": _cdr_tier, "format": "raw"})
    if _growth_source_display:
        dcf_inputs.append(
            {"label": "Growth Source", "value": _growth_source_display, "format": "raw"})
    # Growth-never-zero rewrite (30 Sep 2026, owner-directed): same raw-
    # vs-capped disclosure as app.py's Deep Dive caption - only shown
    # when a cap actually moved the number (>=0.05pp, same rounding-
    # noise threshold as app.py's, converted to this function's fraction
    # units), so an uncapped/barely-rounded match never shows a spurious
    # "raw vs capped" row for a source that wasn't actually capped.
    _dcf_growth_raw = canonical_dcf_result.get("growth_raw")
    if (
        _dcf_growth_raw is not None and _dcf_growth is not None
        and abs(_dcf_growth_raw - _dcf_growth) >= 0.0005
    ):
        dcf_inputs.append({
            "label": "Raw Growth Signal",
            "value": f"{_dcf_growth_raw * 100:.1f}% (model uses {_dcf_growth * 100:.1f}%, capped)",
            "format": "raw",
        })
    # Outlier-guard fix (28 Sep 2026, owner-directed, TOYO false
    # positive): show it whenever the rising-capex guard actually
    # fired - same non-default-only pattern as Discount Tier/Growth
    # Source above. See fcf_valuation_engine.normalized_base_and_
    # series()'s own docstring for the mechanism.
    if canonical_dcf_result.get("capex_basis") == "midpoint (capex rising)":
        dcf_inputs.append(
            {"label": "Capex Basis", "value": "midpoint (capex rising)", "format": "raw"})
    # Step 4 (30 Sep 2026, owner-directed, KO fix): FCF one-off
    # normalization row - shown only when the mechanism actually fired
    # (fcf_valuation_engine.normalized_base_and_series()'s own docstring
    # has the full detection rule). Same non-default-only pattern as
    # Capex Basis/Growth Source above.
    _dcf_fcf_base_source = canonical_dcf_result.get("fcf_base_source")
    if _dcf_fcf_base_source in ("median5_clean", "ebitda_bridge"):
        _dcf_fcf_basis_label = (
            "Normalized (one-off years excluded)" if _dcf_fcf_base_source == "median5_clean"
            else "EBITDA bridge (insufficient clean history)"
        )
        # Step 4 uplift safety valve (2 Oct 2026, owner decision): flag
        # it on screen whenever the substituted base got capped at
        # FCF_ONEOFF_UPLIFT_CAP_MULTIPLE (3.0x) times the raw latest-
        # year figure - see fcf_valuation_engine.normalized_base_and_
        # series()'s own docstring.
        if canonical_dcf_result.get("fcf_base_capped_by_uplift"):
            _dcf_fcf_basis_label += " (uplift capped)"
        dcf_inputs.append(
            {"label": "FCF Basis", "value": _dcf_fcf_basis_label, "format": "raw"})
    # Financials mode (2 Oct 2026, owner-directed, VERSION A): disclose
    # whenever this ticker's DCF ran on net income instead of free cash
    # flow - see financials_classifier.is_financials()'s own docstring
    # and fcf_valuation_engine.normalized_base_and_series()'s. Plain
    # hardcoded English, same as every other row in this function (this
    # tab has no i18n layer - see this function's own docstring); the
    # i18n'd EN/ES equivalent is app.py's Deep Dive intrinsic-value
    # caption, not this Fair Value tab row.
    if canonical_dcf_result.get("is_financials_mode"):
        dcf_inputs.append({
            "label": "Financials Mode",
            "value": "Net income used in place of free cash flow (premium/float/deposit "
                      "flows are not shareholder cash)",
            "format": "raw",
        })
        # Display-only retention line (2 Oct 2026, owner-directed): g/ROE
        # is the share of earnings a bank/insurer must retain (rather
        # than pay out) to fund its OWN modelled growth rate at its
        # current ROE - sourced from Yahoo's own info["returnOnEquity"]
        # at display time only, never a new engine computation (this
        # task's own instruction: "display only, no effect on the
        # value"). Shown only when roe > g > 0 - a near-term growth rate
        # above ROE, or a non-positive ROE/growth, would require
        # retaining more than 100% of earnings (or isn't a meaningful
        # retention ratio at all), so the line is simply omitted rather
        # than showing a nonsensical percentage.
        _fm_roe = info.get("returnOnEquity")
        _fm_g = canonical_dcf_result.get("growth")
        if _fm_roe is not None and _fm_g is not None and _fm_roe > _fm_g > 0:
            _fm_retain_pct = (_fm_g / _fm_roe) * 100.0
            dcf_inputs.append({
                "label": "Retention",
                "value": f"Retains ~{_fm_retain_pct:.0f}% of earnings to fund "
                         f"{_fm_g * 100:.1f}% growth at {_fm_roe * 100:.1f}% ROE",
                "format": "raw",
            })
    # Same fix: DISPLAY-ONLY sanity flag - reuses the existing
    # flagged-line red-text convention (_cp_render_valuation_inputs
    # above), never feeds Top 100 selection/scoring. See resolver_
    # engine.dcf_looks_unreliable()'s own comment for why 3x is the
    # bar.
    if price is not None and resolver_engine.dcf_looks_unreliable(dcf_value, price):
        dcf_inputs.append(
            {"label": "Model Reliability", "value": "Model unreliable - check manually",
             "format": "raw", "flagged": True})

    return dcf_value, dcf_inputs


def _build_fair_value(bundle, ticker, dcf_result, canonical_dcf_result=None):
    """canonical_dcf_result (Change 3, owner-directed, 28 Sep 2026, "one
    value everywhere" - see _run_canonical_dcf()'s own docstring): the
    "dcf" method's headline value AND every input shown alongside it
    (perpetual/discount/growth/tier/source) now come from THIS, resolver_
    engine.resolve_intrinsic_value()'s own result, matching Deep Dive/
    Scanner/Top 100 exactly - not dcf_result (this function's other
    parameter), which is _run_dcf()'s own, separately-computed result and
    keeps driving every OTHER thing it always has: PE Forward's g_earn/
    discount-rate inputs, PE Trailing, and Equity 10y - none of those
    three change here. None (the default) - the ticker had no usable
    canonical DCF (P/E-blend fallback fired instead) - simply omits the
    "dcf" row, same as dcf_result.get("value") being None always has."""
    b = _basics(bundle)
    info, price = b["info"], b["price"]
    trailing_eps, _ = _eps_ttm(bundle, ticker=ticker)
    g_earn = dcf_result.get("growth")
    avg_pe = _avg_pe_4pt(bundle, ticker=ticker)

    # Push 3 (owner-directed, 30 Sep 2026): computed ONCE, shared by all
    # three EPS-driven methods below (PE Forward/PE Trailing/Equity 10y)
    # - see _normalized_eps()'s own docstring. TASK 96 item 4 (10 Dec
    # 2026, TSM live bug): ticker threaded through so the ADR share-
    # count correction applies here too - this is the exact call site
    # the Director's own live evidence named ("[forward_eps] TSM
    # rejected forwardEps=23.42 vs normalised EPS=1.36 (17.2x)").
    normalized_eps = _normalized_eps(bundle, ticker=ticker)
    method_reasons = {}

    pe_forward_result = _safe(
        _pe_forward_method, bundle, g_earn, dcf_result.get("discount_rate"), normalized_eps)
    (pe_forward_value, forecast_eps_5y, pe_forward_fair_pe_5y, pe_forward_today_pe,
     pe_forward_year5_price, pe_forward_reason, pe_forward_eps_next_fy,
     pe_forward_multiple_source, pe_forward_eps_rejected_note) = (
        pe_forward_result if pe_forward_result else (None, None, None, None, None, None, None, None, None)
    )
    if pe_forward_value is None and pe_forward_reason:
        method_reasons["pe_forward"] = pe_forward_reason

    # Push 3: PE Trailing now multiplies the NORMALISED EPS (median of
    # the last 5 clean fiscal years, one-off years excluded), not the
    # raw trailing EPS - the CSL live symptom (trailing EPS -$7.51 x
    # avg P/E 24.31 = -$182.58 "intrinsic value") was exactly this raw
    # multiplication; a negative EPS is not a low valuation, it's no
    # valuation at all (point 3, below).
    _neps_value = normalized_eps.get("value")
    if _neps_value is None or _neps_value <= 0:
        pe_trailing_value = None
        method_reasons["pe_trailing"] = "negative_earnings"
    elif avg_pe is None:
        pe_trailing_value = None
    else:
        pe_trailing_value = _neps_value * avg_pe
    dcf_value, dcf_inputs = _dcf_valuation_and_inputs(info, price, canonical_dcf_result, ticker=ticker)

    equity_10y_result = _safe(_equity_10y_method, bundle, g_earn, normalized_eps)
    (equity_10y_value, equity_growth, equity_discount, equity_growth_capped, equity_10y_reason,
     equity_growth_governor, equity_growth_candidates) = (
        equity_10y_result if equity_10y_result else (None, None, None, False, None, None, None)
    )
    if equity_10y_value is None and equity_10y_reason:
        method_reasons["equity_10y"] = equity_10y_reason

    valuation_methods = {}
    if price is not None:
        valuation_methods["price"] = price
    if pe_forward_value is not None:
        valuation_methods["pe_forward"] = pe_forward_value
    if pe_trailing_value is not None:
        valuation_methods["pe_trailing"] = pe_trailing_value
    if dcf_value is not None:
        valuation_methods["dcf"] = dcf_value
    if equity_10y_value is not None:
        valuation_methods["equity_10y"] = equity_10y_value

    valuation_inputs = {}
    if "pe_forward" in valuation_methods:
        # Bug fix (1 Oct 2026, owner-directed, KNSL/Kinsale Capital live
        # case): forecast_eps_5y is now forward_eps compounded 4 more
        # years (see _pe_forward_method()'s own docstring), never just
        # Yahoo's bare next-FY figure - showing BOTH numbers here, not
        # only the compounded one, so the reader sees the next-FY
        # consensus this is actually built from. Only set when the
        # forward_eps branch fired; the trailing-EPS-compounded
        # fallback keeps the single-figure row it always had.
        if pe_forward_eps_next_fy is not None:
            _pe_forward_eps_value = (
                f"Forward EPS (next FY): ${pe_forward_eps_next_fy:.2f} → "
                f"Forecast EPS (yr 5): ${forecast_eps_5y:.2f}"
            )
            _pe_forward_eps_fmt = "raw"
        else:
            _pe_forward_eps_value = forecast_eps_5y
            _pe_forward_eps_fmt = "cur"
        # Owner decision (3 Oct 2026): the multiple this method actually
        # applies is now fair_pe_5y (median of the last 5 fiscal-year
        # P/Es, see _fair_pe_5y()), not today's single-day multiple -
        # shown alongside today's own P/E so both are visible. Flagged
        # (shown red) when there weren't enough usable fiscal years and
        # the method fell back to today's P/E instead.
        _pe_forward_multiple_value = (
            f"{pe_forward_fair_pe_5y:.1f}x (today {pe_forward_today_pe:.1f}x)"
            if pe_forward_fair_pe_5y is not None and pe_forward_today_pe is not None
            else pe_forward_fair_pe_5y
        )
        valuation_inputs["pe_forward"] = [
            {"label": "Forecast EPS (yr 5)", "value": _pe_forward_eps_value, "format": _pe_forward_eps_fmt},
            {
                "label": "5-yr average P/E", "value": _pe_forward_multiple_value, "format": "raw",
                "flagged": pe_forward_multiple_source == "current (insufficient history)",
            },
            {"label": "Year 5 Price (undiscounted)", "value": pe_forward_year5_price, "format": "cur"},
            {"label": "Discount Rate (this calc)", "value": dcf_result.get("discount_rate"), "format": "pct"},
        ]
        # TASK 33 (Director-directed, owner-reported, 5 Nov 2026, COKE
        # live case) - same "append an explanatory note row" pattern
        # pe_trailing's own "EPS Basis" row below already uses: shown
        # only when _pe_forward_method() actually rejected Yahoo's
        # forwardEps as implausible (more than 2x/less than 0.5x the
        # normalised EPS this same method already uses), so the reader
        # sees WHY the forecast fell back to the trailing-EPS-
        # compounded path instead of showing an inflated forwardEps-
        # driven figure with no explanation.
        if pe_forward_eps_rejected_note:
            valuation_inputs["pe_forward"].append({
                "label": "Forward EPS", "value": pe_forward_eps_rejected_note, "format": "raw",
                "flagged": True,
            })
    if "pe_trailing" in valuation_methods:
        valuation_inputs["pe_trailing"] = [
            {"label": "EPS (Normalised/Diluted)", "value": _neps_value, "format": "cur"},
            {"label": "Average P/E", "value": avg_pe, "format": "x"},
        ]
        # Push 3 point 4 (owner-directed, 30 Sep 2026): same one-line
        # caption pattern Step 4 uses for "FCF Basis" above - only shown
        # when the normalisation actually fired (median5_clean).
        if normalized_eps.get("source") == "median5_clean" and normalized_eps.get("distorted_years"):
            _years_n = len(normalized_eps["distorted_years"])
            _raw_txt = (
                currency_format.format_money(normalized_eps["raw"], ticker, decimals=2)
                if normalized_eps.get("raw") is not None else "n/a"
            )
            _used_txt = currency_format.format_money(_neps_value, ticker, decimals=2)
            valuation_inputs["pe_trailing"].append({
                "label": "EPS Basis",
                "value": (
                    f"Normalised - {_years_n} year{'s' if _years_n != 1 else ''} distorted by "
                    f"one-off items; using {_used_txt} (raw {_raw_txt})"
                ),
                "format": "raw",
            })
    if "dcf" in valuation_methods:
        valuation_inputs["dcf"] = dcf_inputs
    if "equity_10y" in valuation_methods:
        # No "Average P/E" here - matches the hand-built workbook's own
        # equity_10y inputs (Equity Growth + Discount Rate only), and the
        # real formula (see _equity_10y_method) never uses it either.
        valuation_inputs["equity_10y"] = [
            {
                "label": "Equity Growth", "value": equity_growth, "format": "pct",
                "flagged": equity_growth_capped,
            },
            {"label": "Discount Rate (this calc)", "value": equity_discount, "format": "pct"},
        ]
        # Owner decision (3 Oct 2026): the book side's growth rate is the
        # lowest of three caps (see _equity_10y_method()'s own
        # docstring) - this row says WHICH one governed and shows the
        # other candidates for context, not just the single number
        # above. The earnings side is a separate, unrelated figure (the
        # ten-year earnings-sum multiple) - shown on its own line so the
        # two growth concepts (book vs earnings) are never conflated.
        if equity_growth_governor is not None and equity_growth_candidates is not None:
            _governor_phrase = {
                "history": "at its own historical rate",
                "roe_x_retention": "capped by ROE×retention",
                "earnings_plus10": "capped by earnings +10 pts",
                "floor": "floored at 0% (history is negative)",
            }.get(equity_growth_governor, equity_growth_governor)
            _candidate_labels = {
                "history": "history", "roe_x_retention": "ROE×retention",
                "earnings_plus10": "earnings+10pts",
            }
            _other_bits = [
                f"{_candidate_labels[k]} {v * 100:.1f}%"
                for k, v in equity_growth_candidates.items()
                if v is not None and k != equity_growth_governor
            ]
            _book_growth_value = f"Book growth {equity_growth * 100:.1f}%/yr ({_governor_phrase}"
            if _other_bits:
                _book_growth_value += "; " + ", ".join(_other_bits)
            _book_growth_value += ")"
            valuation_inputs["equity_10y"].append({
                "label": "Book Growth Governor", "value": _book_growth_value, "format": "raw",
            })
        valuation_inputs["equity_10y"].append({
            "label": "Earnings Power",
            "value": (
                f"Earnings power: 10-yr earnings sum ≈ "
                f"{_earnings_power_multiple(g_earn):.1f}× today's earnings"
            ),
            "format": "raw",
        })

    return {
        "metrics": [],
        "valuation_methods": {ticker: valuation_methods} if valuation_methods else {},
        "valuation_inputs": {ticker: valuation_inputs} if valuation_inputs else {},
        # Push 3 point 3/4 (owner-directed, 30 Sep 2026): why a method
        # with no bar is missing - "negative_earnings" (its EPS input
        # was <=0 after normalisation) or "no_analyst_forecast" (PE
        # Forward specifically: no Yahoo forward estimate AND no usable
        # normalised EPS to compound from either) - so a caller can show
        # "not meaningful - negative earnings"/"not available - no
        # analyst forecast" instead of the bar simply not existing with
        # no explanation.
        "valuation_method_reasons": {ticker: method_reasons} if method_reasons else {},
        # Push 3 point 4: eps_base_source/eps_distorted_years/eps_base_raw
        # - same pure-provenance shape as Step 4's fcf_base_source/fcf_
        # distorted_years/fcf_base_raw - for a Scanner "EPS Base Source"
        # column and any other caller that wants the raw provenance
        # rather than just the display caption above.
        "eps_meta": {
            ticker: {
                "eps_base_source": normalized_eps.get("source"),
                "eps_distorted_years": normalized_eps.get("distorted_years") or [],
                "eps_base_raw": normalized_eps.get("raw"),
            }
        },
    }


# -----------------------------------
# Public entry point
# -----------------------------------

_SECTION_BUILDERS = [
    "Fundamentals", "Value vs Book", "Retained Earnings",
    "Earnings Trends", "Cost of Capital", "Fair Value",
]


def _refresh_live_dcf_in_cached_sections(cached, ticker, discount_rate, perpetual_rate,
                                          growth_rate, manual_fcf):
    """Splices a FRESH canonical DCF value/inputs into an already-cached
    `sections` dict's "Fair Value" section, in place - owner-directed
    (28 Sep 2026): the Fair Value tab's DCF row must always show the
    LIVE resolver_engine.resolve_intrinsic_value() value (the same call
    the Deep Dive gauge makes on every render), never a value served
    from this module's 24h section cache - while the OTHER three
    valuation methods (PE Forward, PE Trailing, Rational Compounder/
    Equity 10y) keep coming from the cache unchanged, per the owner's
    own instruction that those can stay cached.

    Only re-fetches the bundle (itself already 24h-cached with a fresh
    live-price overlay on every call - see fundamentals_data.
    get_bundle()'s own docstring) and re-runs _run_canonical_dcf() - it
    does NOT rebuild the other five sections or the other three Fair
    Value methods, so this stays cheap relative to a full build_
    sections() rebuild, and it never writes back to the section cache
    (the DCF row is meant to be recomputed on every read, not cached at
    all - writing a "fresher" value back in would just reintroduce a
    shorter-lived version of the same staleness bug).

    Mutates and returns `cached`. Fails open: if the bundle fetch or the
    DCF computation raises or comes back empty, `cached` is returned
    completely unchanged (the previously-cached dcf row, stale but
    present) rather than blanking the row out or letting an exception
    take down an otherwise-working cached page render."""
    bundle = _safe(fundamentals_data.get_bundle, ticker)
    if not bundle:
        return cached
    canonical_dcf_result = _safe(
        _run_canonical_dcf, bundle, ticker,
        discount_rate=discount_rate, perpetual_rate=perpetual_rate,
        growth_rate=growth_rate, manual_fcf=manual_fcf,
    )
    b = _basics(bundle)
    dcf_value, dcf_inputs = _dcf_valuation_and_inputs(b["info"], b["price"], canonical_dcf_result, ticker=ticker)

    fair_value = cached.setdefault("Fair Value", {"metrics": []})
    ticker_methods = fair_value.setdefault("valuation_methods", {}).setdefault(ticker, {})
    ticker_inputs = fair_value.setdefault("valuation_inputs", {}).setdefault(ticker, {})
    if dcf_value is not None:
        ticker_methods["dcf"] = dcf_value
        ticker_inputs["dcf"] = dcf_inputs
    else:
        ticker_methods.pop("dcf", None)
        ticker_inputs.pop("dcf", None)
    return cached


def build_sections(ticker, force_refresh=False, discount_rate=None,
                    perpetual_rate=None, growth_rate=None, manual_fcf=None):
    """The six computed Research sections for `ticker`, shaped exactly
    like compounder_data.json's own "sections" dict (see module docstring)
    - ready to pass straight into compounder_ui.render_section()/
    render_tabs(). Returns None if the underlying fundamentals bundle
    can't be fetched at all (e.g. an invalid ticker). A "_meta" key carries
    provenance (source, statement year depth, fetch time, engine version,
    flags) for the Deep Dive page's disclosure caption and for cache
    invalidation - render_tabs() simply never looks at that key, so its
    presence is harmless.

    discount_rate/perpetual_rate/growth_rate/manual_fcf: passed straight
    through to the DCF (see _run_dcf) - leave all None for the default
    pure-auto behaviour every caller used before this parameter existed.
    A caller that wants this section's Fair Value numbers to actually
    MATCH the main site's own Intrinsic Value for the same ticker should
    pass the same resolved values the main site is using (see app.py's
    _dcf_overrides_for()). Cached per (ticker, these override values) -
    see _overrides_signature() - so two different override combinations
    for the same ticker never collide in the cache."""
    ticker = (ticker or "").strip().upper()
    if not ticker:
        return None

    overrides = (discount_rate, perpetual_rate, growth_rate, manual_fcf)

    if not force_refresh:
        cached = _read_cache(ticker, overrides)
        if cached is not None:
            # Audit fix (2.1): a cache hit here used to return immediately,
            # WITHOUT ever calling fundamentals_data.get_bundle() - which is
            # the only place a fresh price gets overlaid on every call (see
            # its own docstring, written specifically so a large intraday
            # move like OCL.AX's -17% doesn't sit stale for up to 24h). That
            # meant the mechanism this cache was explicitly designed to
            # cooperate with never actually fired on a warm cache - exactly
            # the scenario it exists for. Rather than paying full
            # recomputation cost on every hit (which would defeat the point
            # of caching at all), do one cheap live-price check and only
            # fall through to a real rebuild when the price has genuinely
            # moved - same "OCL.AX" trigger condition, reachable now from a
            # warm cache instead of only a cold one.
            price_then = (cached.get("_meta") or {}).get("price_at_build")
            if price_then:
                price_now = fundamentals_data.get_live_price(ticker)
                if price_now and abs(price_now - price_then) / price_then <= 0.03:
                    return _refresh_live_dcf_in_cached_sections(
                        cached, ticker, discount_rate, perpetual_rate, growth_rate, manual_fcf)
                # else: no live price available (fail open - serve the
                # cache rather than block on a flaky quote), or it moved
                # >3% - fall through to a real rebuild either way below.
            else:
                # pre-fix cache entry with no baseline price recorded -
                # nothing to compare against, serve the rest of it as-is,
                # but the DCF row is still always refreshed live (see
                # _refresh_live_dcf_in_cached_sections's own docstring).
                return _refresh_live_dcf_in_cached_sections(
                    cached, ticker, discount_rate, perpetual_rate, growth_rate, manual_fcf)

    bundle = fundamentals_data.get_bundle(ticker, force_refresh=force_refresh)
    if not bundle:
        return None

    # Stage 1a (3 Oct 2026, Director-directed, UK/Canada data layer):
    # price_unit_suspect (fundamentals_data._check_price_unit_guard()'s
    # own runtime guard - see that function's own docstring) means this
    # ticker's GBp->GBP pence normalisation didn't cross-check cleanly
    # against marketCap, so price x shares, and therefore every per-
    # share ratio/IV/MOS this module would otherwise compute, can't be
    # trusted. Returns None exactly like "bundle fetch failed entirely"
    # just above - every existing caller already treats that as "no
    # Compounder View data for this ticker" (app.py's own `(sections or
    # {})`/`if sections is None` call sites), so this is the Director's
    # own "return no intrinsic value / MOS for that ticker with reason
    # 'price unit could not be confirmed'" - no new return shape, no
    # caller change needed. The [units] log line explaining WHY was
    # already printed once, at bundle-build time, by _check_price_unit_
    # guard() itself.
    # TASK 42 item 1 follow-up (Director-directed, 11 Nov 2026): reads
    # the GATED "price_unit_suspect_effective" (TOP200_PRICE_GUARD_
    # LIVE, default off) - same reasoning as nightly_scan.py's own
    # identical change (see that module's own comment at this exact
    # point in its own IV-zeroing logic).
    if (bundle.get("meta") or {}).get("price_unit_suspect_effective"):
        return None

    # Exchange-rate fallback-of-1 fix (3 Oct 2026, Director-directed,
    # Commit 6): fundamentals_data.get_bundle() already checked whether
    # this ticker's financialCurrency->listing-currency pair can be
    # converted at all before returning this bundle - see that
    # function's own "fx_unavailable" gate. Same "return no intrinsic
    # value/MOS for that ticker" contract as price_unit_suspect just
    # above: every monetary figure this page shows is built from these
    # statements, so there is no usable Fair Value tab for this ticker
    # either way, not just no usable DCF row.
    if (bundle.get("meta") or {}).get("fx_unavailable"):
        return None

    ref = _reference_lookup()
    dcf_result = _safe(
        _run_dcf, bundle, ticker,
        discount_rate=discount_rate, perpetual_rate=perpetual_rate,
        growth_rate=growth_rate, manual_fcf=manual_fcf,
    ) or {
        "value": None, "growth": None, "perpetual_rate": None, "discount_rate": None, "flagged": True,
    }
    # Change 3 (owner-directed, 28 Sep 2026), "one value everywhere": a
    # SEPARATE call for the Fair Value tab's own "dcf" row - see
    # _run_canonical_dcf()'s own docstring for why this isn't just
    # dcf_result reused. dcf_result above still feeds PE Forward/Value vs
    # Book exactly as before - untouched.
    canonical_dcf_result = _safe(
        _run_canonical_dcf, bundle, ticker,
        discount_rate=discount_rate, perpetual_rate=perpetual_rate,
        growth_rate=growth_rate, manual_fcf=manual_fcf,
    )

    builders = {
        "Fundamentals": lambda: _build_fundamentals(bundle, ticker, ref),
        "Value vs Book": lambda: _build_value_vs_book(bundle, ticker, ref, dcf_result),
        "Retained Earnings": lambda: _build_retained_earnings(bundle, ticker, ref),
        "Earnings Trends": lambda: _build_earnings_trends(bundle, ticker, ref),
        "Cost of Capital": lambda: _build_cost_of_capital(bundle, ticker, ref),
        "Fair Value": lambda: _build_fair_value(bundle, ticker, dcf_result, canonical_dcf_result),
    }

    sections = {}
    for label in _SECTION_BUILDERS:
        result = _safe(builders[label])
        sections[label] = result if result is not None else {"metrics": []}

    bundle_meta = bundle.get("meta") or {}
    sections["_meta"] = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "statement_years": bundle_meta.get("statement_years"),
        "source": bundle_meta.get("source"),
        "flags": bundle_meta.get("flags"),
        "engine_version": ENGINE_VERSION,
        # Audit fixes (2.1/2.2): bundle_version ties this section cache's
        # validity to fundamentals_data.BUNDLE_VERSION (see _read_cache) so
        # a bundle-format fix there can't silently keep serving sections
        # built from the old bundle; price_at_build is the price this
        # section's numbers were actually computed against, checked on a
        # cache hit against a fresh live quote (see build_sections()'s
        # cache-hit branch above) so a big intraday move still gets picked
        # up on a warm cache, not just a cold one.
        "bundle_version": fundamentals_data.BUNDLE_VERSION,
        "price_at_build": _basics(bundle).get("price"),
        # Cache-safety fix (28 Sep 2026, owner-reported) - see
        # VALUATION_SOURCE_HASH's own comment and _read_cache()'s
        # matching check.
        "valuation_source_hash": VALUATION_SOURCE_HASH,
    }

    _write_cache(ticker, sections, overrides)
    return sections
