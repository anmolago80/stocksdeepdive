"""
TASK 102 Part C (Director/owner-directed, 18 Dec 2026) - 6 data-quality
fixes: OUTLT.OL-class all-zero quality inputs wrongly not defaulted,
VALE EPS basis_mismatch 3.44/TTM EPS $0.16, the FY-vs-trailing EPS
guard's threshold + NOK currency labels, WWI.OL/WWIB.OL + CADLR.OL/
CDLR.OL Oslo universe duplicates, admin_data_audit.py/app.py's
fx_decision passthrough, and the "[units]" log line's "GBp->GBP"
mislabel for a non-GBp (e.g. .OL) ticker.

LIVE EVIDENCE (Railway production logs, 16-18 Dec 2026, via railql-
query - real, not guessed): confirmed OUTLT.OL itself is NOT currently
a full all-zero case (its own live quality_diag line shows
revenueGrowth=0.164, earningsGrowth=0.126, debtToEquity=87.722 - all
genuinely non-zero; only roic/roe/profitMargins/fcf read 0), so its
own `defaulted` stays correctly False under BOTH the old and the new
check - that specific example does not reproduce the bug as literally
named. The underlying logic flaw is real, however, and 13 OTHER live
tickers over just a 2-day window show the full all-zero shape with
defaulted=False: FISV, WLE.AX, SGH.AX, QRI.AX, PGF.AX, NWSLV.AX,
MXT.AX, GCI.AX, NIQ, IVV.AX, GOLD.AX, LION, ML.PA (mostly ETFs/funds/
trusts with no operating-company fundamentals at all) - this file's
own FIXTURES reproduce that exact confirmed shape.

Live logs also confirm: the WWI.OL/WWIB.OL and CADLR.OL/CDLR.OL
duplicates fire the "[top100] same company name, NOT in SHARE_CLASS_
PAIRS" warning every single night (15-17 Dec 2026); HEDER.OL and
CDLR.OL/CADLR.OL genuinely show "0 weekly bar(s)" in support_levels
every night (a real Yahoo data gap for the weekly-history feed
specifically); AHTS.OL, by contrast, DOES have real weekly data (an
88% peak-to-current drawdown, correctly tracked by peak_scope_audit) -
it does NOT currently show the "no Yahoo data" symptom named in the
task, a correction worth reporting. Oslo All Share's own last FULL
scan (11 Dec 2026) logged "0 with no Yahoo price at all" across all
195 tickers - the no-Yahoo-data symptom is real for the WEEKLY
support-levels feed, not (as of that scan) the general nightly price/
info fetch.

Run: python3 tests/test_director_task102c_data_quality_fixes.py
"""
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd

import admin_data_audit
import auto_compounder_engine as ace
import auto_quality_engine
import currency_format
import fcf_valuation_engine
import fundamentals_data
import scanner_engine
import share_class_engine

passed = 0
failed = 0


def check(label, condition):
    global passed, failed
    if condition:
        passed += 1
        print(f"  OK: {label}")
    else:
        failed += 1
        print(f"  FAIL: {label}")


# ======================================================================
# PART 1: OUTLT.OL-class all-zero quality inputs incorrectly not
# defaulted.
# ======================================================================
print("PART 1: all-zero quality inputs now correctly set defaulted=True")

# Director review (18 Dec 2026): the first version of this fixture set
# marketCap (along with priceToBook/totalDebt) to 0 too, which hid the
# real live bug - IVV.AX/GOLD.AX-shaped ETFs/funds genuinely DO have a
# real, nonzero marketCap/priceToBook/totalDebt; only the fundamentals-
# proper fields (ROE, margins, growth, FCF, net income) read 0 for
# them. marketCap/priceToBook/totalDebt are now EXCLUDED from the
# nonzero check entirely (not just debtToEquity) - only these six
# fields decide "real data":
_FUNDAMENTALS_PROPER_KEYS = (
    "returnOnEquity", "profitMargins", "revenueGrowth", "earningsGrowth",
    "freeCashflow", "netIncomeToCommon",
)

# [1a] FIXTURE (Director-specified): the real IVV.AX/GOLD.AX/FISV shape
# - every fundamentals-proper field at 0, but a REAL, nonzero
# marketCap/priceToBook/totalDebt/debtToEquity (a fund/ETF genuinely
# has a market value even with no operating fundamentals at all).
_all_zero_info = {k: 0 for k in _FUNDAMENTALS_PROPER_KEYS}
_all_zero_info.update({
    "debtToEquity": 0, "marketCap": 5_000_000_000.0, "priceToBook": 1.02,
    "totalDebt": 1_200_000_000.0,
})
_score, _defaulted = auto_quality_engine.get_quality_score(None, info=_all_zero_info)
check(f"[1a] all-zero fundamentals WITH a real marketCap/priceToBook/"
      f"totalDebt (the live IVV.AX/GOLD.AX/FISV shape): defaulted is "
      f"True - got score={_score}, defaulted={_defaulted}",
      _defaulted is True)

# [1b] (Director-specified): a real company with ONLY revenueGrowth
# nonzero (everything else, including marketCap/priceToBook/totalDebt/
# debtToEquity, at 0) -> NOT defaulted - one real fundamentals-proper
# field is enough.
_only_revenue_growth_info = {k: 0 for k in _FUNDAMENTALS_PROPER_KEYS}
_only_revenue_growth_info["revenueGrowth"] = 0.12
_only_revenue_growth_info.update({"debtToEquity": 0, "marketCap": 0, "priceToBook": 0, "totalDebt": 0})
_, _only_rg_defaulted = auto_quality_engine.get_quality_score(None, info=_only_revenue_growth_info)
check(f"[1b] a real company with only revenueGrowth nonzero is NOT "
      f"defaulted - got defaulted={_only_rg_defaulted}", _only_rg_defaulted is False)

# [1c] (Director-specified): a genuinely debt-free company (debtToEquity
# =0 is plausible) but WITH real data elsewhere must NOT be flagged -
# unchanged by this review round.
_debt_free_info = {k: 0 for k in _FUNDAMENTALS_PROPER_KEYS}
_debt_free_info.update({
    "returnOnEquity": 0.22, "profitMargins": 0.18, "netIncomeToCommon": 500_000_000.0,
    "debtToEquity": 0, "marketCap": 5_000_000_000.0, "priceToBook": 3.0, "totalDebt": 0,
})
_, _debt_free_defaulted = auto_quality_engine.get_quality_score(None, info=_debt_free_info)
check(f"[1c] a genuinely debt-free, otherwise-real-data company is NOT "
      f"defaulted (unchanged) - got defaulted={_debt_free_defaulted}", _debt_free_defaulted is False)

# [1d] (Director-specified): a genuinely EMPTY info dict still defaults
# - unchanged by this review round.
_empty_score, _empty_defaulted = auto_quality_engine.get_quality_score(None, info={})
check(f"[1d] a genuinely empty info dict still defaults (unchanged) - "
      f"got defaulted={_empty_defaulted}", _empty_defaulted is True)

# [1e] regression: debtToEquity/marketCap/priceToBook/totalDebt ALL
# being real/nonzero must NOT exempt an otherwise-all-zero-fundamentals
# ticker from being flagged - none of those four fields counts toward
# "real data" any more.
_debt_only_info = dict(_all_zero_info)
_debt_only_info["debtToEquity"] = 45.0
_, _debt_only_defaulted = auto_quality_engine.get_quality_score(None, info=_debt_only_info)
check(f"[1e] debtToEquity/marketCap/priceToBook/totalDebt all nonzero, "
      f"every fundamentals-proper field at zero: still defaulted - got "
      f"defaulted={_debt_only_defaulted}", _debt_only_defaulted is True)

# [1f] OUTLT.OL's OWN live shape (Railway log, 11 Dec 2026, 08:03:03 UTC)
# - roic/roe/profitMargins/fcf are 0, but revenueGrowth/earningsGrowth/
# debtToEquity are genuinely non-zero. Confirms this specific, Director-
# named example does NOT exhibit the full all-zero symptom - its own
# `defaulted` is correctly False under every version of this check,
# since real fundamentals-proper data genuinely exists for it
# (revenueGrowth/earningsGrowth).
_outlt_live_info = {
    "returnOnEquity": 0, "profitMargins": 0, "revenueGrowth": 0.164,
    "earningsGrowth": 0.126, "debtToEquity": 87.722, "freeCashflow": 0,
    "netIncomeToCommon": 0, "marketCap": 4_674_008_478.0, "priceToBook": 0,
    "totalDebt": 0,
}
_outlt_score, _outlt_defaulted = auto_quality_engine.get_quality_score(None, info=_outlt_live_info)
check(f"[1f] OUTLT.OL's own live info shape (real revenueGrowth/"
      f"earningsGrowth) is correctly NOT defaulted - got "
      f"score={_outlt_score}, defaulted={_outlt_defaulted} (matches live "
      f"score=50 defaulted=False)",
      _outlt_defaulted is False and _outlt_score == 50)

# [1g]/[1h]: every place that reads get_quality_score()'s own
# `defaulted` flag, and what this review round's fix changes there.
# resolver_engine.resolve_quality_score() forwards get_quality_score()'s
# real `defaulted` value unchanged (score, "auto", defaulted) - this is
# the ONE real call site whose behaviour actually moves: nightly_scan.py
# (1123/1541/1700, "Quality Default" column), deep_dive_engine.py
# (287/537/951, dd["quality_default"]) and app.py (every dd.get(
# "quality_default") read: 1997/6147/9174/9487/10048/12118/12848/17425,
# including the ", estimated - no reported figure" caption and the
# Scanner's own "_flag_quality") now correctly flip to True for an
# IVV.AX/GOLD.AX/FISV-shaped all-zero-fundamentals ticker, where they
# previously stayed False.
import inspect
_resolver_src = inspect.getsource(__import__("resolver_engine").resolve_quality_score)
check("[1g] resolver_engine.resolve_quality_score() forwards get_quality_score()'s "
      "own real `defaulted` value unchanged - the one call site this fix actually moves",
      "_auto_quality(ticker, info=info)" in _resolver_src and "defaulted" in _resolver_src)

# quality_v2_engine._fallback_only_score() calls get_quality_score() too,
# but DISCARDS its real `defaulted` return value and hardcodes
# "defaulted": True in the meta dict regardless - this review round's
# fix changes NOTHING at that call site (confirmed by source read, not
# behaviour - a real network call would be needed to exercise it).
_qv2_fallback_src = inspect.getsource(__import__("quality_v2_engine")._fallback_only_score)
check("[1h] quality_v2_engine._fallback_only_score() discards get_quality_score()'s "
      "real `defaulted` value and hardcodes True regardless - unaffected by this fix",
      '"defaulted": True' in _qv2_fallback_src and "score, defaulted = _v1" in _qv2_fallback_src)

print("[task102c_part1_quality_all_zero] get_quality_score()'s own "
      "'defaulted' check now excludes marketCap/priceToBook/totalDebt "
      "(not just debtToEquity) from the nonzero test - confirmed against "
      "the live IVV.AX/GOLD.AX/FISV shape (a real market value but "
      "all-zero fundamentals, now correctly defaulted=True), a real "
      "company with only revenueGrowth (still NOT defaulted), a "
      "genuinely debt-free real company and empty dict (both unchanged), "
      "and OUTLT.OL's own actual live shape (correctly still NOT "
      "defaulted) - plus every real downstream reader of this flag "
      "(resolver_engine forwards it; quality_v2_engine's fallback path "
      "discards it) OK")


# ======================================================================
# PART 2: VALE EPS basis_mismatch / _adr_share_factor fx_decision
# awareness.
# ======================================================================
print("PART 2: _adr_share_factor() respects fx_decision='skip' (VALE)")

_vale_balance = pd.DataFrame(
    {"2024-12-31": [12_000_000_000.0]}, index=["Ordinary Shares Number"],
)
_vale_info = {"currency": "USD", "financialCurrency": "BRL", "sharesOutstanding": 4_468_000_000.0}

# [2a] VALE shape, fx_decision="skip" (TASK 97's own established
# decision - statements already in USD despite the BRL label): the
# bogus ~3.44x ADR ratio must NOT be applied.
_vale_factor_skip = ace._adr_share_factor("VALE", _vale_info, _vale_balance, fx_decision="skip")
check(f"[2a] VALE shape with fx_decision='skip': factor is 1.0 (no bogus "
      f"ADR correction) - got {_vale_factor_skip}", _vale_factor_skip == 1.0)

# [2b] same VALE shape, fx_decision=None (unknown/not computed - every
# existing caller before this fix): unchanged old behaviour, the ratio
# is still applied (this fix is additive, not a silent behaviour
# change for a caller that can't supply fx_decision).
_vale_factor_none = ace._adr_share_factor("VALE", _vale_info, _vale_balance, fx_decision=None)
check(f"[2b] VALE shape with fx_decision=None: old behaviour preserved "
      f"(the bogus ratio, ~3.44x in this fixture) - got {_vale_factor_none:.4f}",
      abs(_vale_factor_none - (4_468_000_000.0 / 12_000_000_000.0)) < 1e-6)

# [2c] TSM shape (a GENUINE ADR, fx_decision="convert" - a real cross-
# currency statement conversion): the real ADR ratio must still apply,
# fx_decision="skip" must never be assumed/forced for a genuine case.
_tsm_balance = pd.DataFrame(
    {"2024-12-31": [25_900_000_000.0]}, index=["Ordinary Shares Number"],
)
_tsm_info = {"currency": "USD", "financialCurrency": "TWD", "sharesOutstanding": 5_186_472_994.0}
_tsm_factor_convert = ace._adr_share_factor("TSM", _tsm_info, _tsm_balance, fx_decision="convert")
check(f"[2c] TSM shape (genuine ADR, fx_decision='convert'): the real "
      f"ratio still applies - got {_tsm_factor_convert:.4f}",
      abs(_tsm_factor_convert - (5_186_472_994.0 / 25_900_000_000.0)) < 1e-6)

# [2d] wiring - both _eps_series_detailed()/_eps_ttm_core() and the
# Shares Outstanding chart's own display series pass fx_decision
# through (source inspection).
import inspect
_ace_src = inspect.getsource(ace)
check("[2d] _eps_series_detailed() passes fx_decision to _adr_share_factor()",
      _ace_src.count('_adr_share_factor(ticker, info, balance, fx_decision=fx_decision)') >= 1)
check("[2d] _eps_ttm_core() passes fx_decision to _adr_share_factor()",
      'share_factor = _adr_share_factor(ticker, info, balance, fx_decision=fx_decision)' in _ace_src)
check("[2d] _shares_outstanding_display_series() also passes fx_decision",
      '_adr_share_factor(ticker, info, bundle.get("balance"), fx_decision=fx_decision)' in _ace_src)

print("[task102c_part2_vale_adr_fx_decision] _adr_share_factor() no "
      "longer applies a bogus ADR ratio for a ticker TASK 97's own "
      "fx_decision_store already confirmed is a Yahoo currency-label "
      "mistake (VALE), while a genuine ADR (TSM) is unaffected, and "
      "every caller that doesn't supply fx_decision keeps its old "
      "behaviour unchanged OK")


# ======================================================================
# PART 3: FY-vs-trailing EPS guard threshold + earningsGrowth exemption,
# and NOK currency labels.
# ======================================================================
print("PART 3: EPS guard threshold [0.33, 3.0] + earningsGrowth exemption")

# [3a] a ratio of 2.5 - OUTSIDE the old [0.67, 1.5] band but INSIDE the
# new [0.33, 3.0] one - no longer flagged.
check("[3a] ratio 2.5 (outside the old narrow band, inside the new one): "
      "no longer flagged",
      ace._eps_basis_mismatch(2.5, 1.0, ticker="T102C") is False)

# [3b] a ratio of 4.0, explained by earningsGrowth=3.0 (expected ratio
# 1+3.0=4.0, an exact match): not flagged.
check("[3b] ratio 4.0 explained by earningsGrowth=3.0: not flagged",
      ace._eps_basis_mismatch(4.0, 1.0, ticker="T102C", earnings_growth=3.0) is False)

# [3c] the SAME ratio 4.0 with no earningsGrowth to explain it: flagged.
check("[3c] ratio 4.0 with no earningsGrowth to explain it: flagged",
      ace._eps_basis_mismatch(4.0, 1.0, ticker="T102C", earnings_growth=None) is True)

# [3d] a ratio of 0.2 - outside the new band on the low side, not
# explained by any plausible earningsGrowth: still flagged.
check("[3d] ratio 0.2 (outside the new band, low side): flagged",
      ace._eps_basis_mismatch(0.2, 1.0, ticker="T102C", earnings_growth=0.05) is True)

# [3e] within-band ratios are never flagged regardless of earningsGrowth.
check("[3e] ratio 1.0 (perfectly in-band): never flagged",
      ace._eps_basis_mismatch(1.0, 1.0, ticker="T102C", earnings_growth=5.0) is False)

print("PART 3b: NOK currency labels (not hardcoded '$')")

# [3f] a .OL (NOK) ticker's formatted money string uses "NOK ", not "$".
with mock.patch.object(fcf_valuation_engine, "trading_currency_for", return_value="NOK"):
    _nok_formatted = currency_format.format_money(123.45, "EQNR.OL")
check(f"[3f] a NOK ticker's formatted money string says 'NOK', not '$' - "
      f"got {_nok_formatted!r}", _nok_formatted is not None and "NOK" in _nok_formatted
      and not _nok_formatted.startswith("$"))

# [3g] existing GBP/CAD/JPY/USD behaviour is unchanged by adding NOK.
with mock.patch.object(fcf_valuation_engine, "trading_currency_for", return_value="GBP"):
    _gbp_formatted = currency_format.format_money(50.0, "SHEL.L")
check(f"[3g] GBP formatting is unchanged - got {_gbp_formatted!r}",
      _gbp_formatted == "£50.00")
with mock.patch.object(fcf_valuation_engine, "trading_currency_for", return_value="USD"):
    _usd_formatted = currency_format.format_money(50.0, "AAPL")
check(f"[3g] USD formatting (default symbol) is unchanged - got {_usd_formatted!r}",
      _usd_formatted == "$50.00")

print("[task102c_part3_eps_guard_and_nok] the FY-vs-trailing EPS guard "
      "now uses [0.33, 3.0] and is never flagged when the ratio is "
      "explained by info['earningsGrowth']; a .OL (NOK) ticker's "
      "formatted money string now correctly says 'NOK', not '$' OK")


# ======================================================================
# PART 4: WWI.OL/WWIB.OL + CADLR.OL/CDLR.OL duplicates.
# ======================================================================
print("PART 4: Oslo duplicate dedup (WWI/WWIB share class, CADLR/CDLR rename)")

# [4a] WWI.OL/WWIB.OL (Wallenius Wilhelmsen's two classes, confirmed
# live every night via the "[top100] same company name, NOT in
# SHARE_CLASS_PAIRS" warning) is now a recognised pair.
check("[4a] WWI.OL/WWIB.OL is now in SHARE_CLASS_PAIRS",
      frozenset({"WWI.OL", "WWIB.OL"}) in share_class_engine.SHARE_CLASS_PAIRS)

# [4b] the CADLR.OL -> CDLR.OL rename map exists and is applied before
# the Oslo universe's own dedup.
check("[4b] CADLR -> CDLR is in scanner_engine's own ticker-rename map",
      scanner_engine._OSEAX_TICKER_RENAMES.get("CADLR") == "CDLR")

# [4c] FIXTURES: a synthetic Euronext-shaped raw frame carrying BOTH
# the old (CADLR) and new (CDLR) symbol as separate rows (the exact
# live shape confirmed nightly) collapses to a single Ticker via the
# SAME "keep the higher-Turnover row" mechanism a literally-repeated
# symbol already used, rather than a second, separate dedup path.
_raw_symbol = pd.Series(["CADLR", "CDLR", "EQNR"]).astype(str).str.strip()
_raw_turnover = pd.Series([10_000.0, 50_000.0, 1_000_000.0])
_raw_df = pd.DataFrame({"Symbol": _raw_symbol, "Turnover": _raw_turnover})
_raw_df = _raw_df.sort_values("Turnover", ascending=False)
_raw_df["Symbol"] = _raw_df["Symbol"].astype(str).str.strip().replace(scanner_engine._OSEAX_TICKER_RENAMES)
_deduped = _raw_df.drop_duplicates(subset=["Symbol"], keep="first")
check(f"[4c] CADLR+CDLR rows collapse to one Symbol ('CDLR', the "
      f"higher-Turnover row) via the existing dedup mechanism - got "
      f"{sorted(_deduped['Symbol'].tolist())}",
      sorted(_deduped["Symbol"].tolist()) == ["CDLR", "EQNR"])

print("[task102c_part4_oslo_dedup] WWI.OL/WWIB.OL (a genuine dual share "
      "class) is now in SHARE_CLASS_PAIRS (Top 100/200 pool dedup + "
      "valuation share-count correction); CADLR.OL's own renamed symbol "
      "(now CDLR.OL) is excluded from the Oslo universe table itself via "
      "a new explicit rename map, reusing the SAME 'higher Turnover wins' "
      "mechanism a literally-repeated symbol already used OK\n"
      "  NOTE (no code fix - a live data-availability finding, not a bug "
      "in this codebase): Railway logs confirm HEDER.OL/CADLR.OL/CDLR.OL "
      "genuinely return 0 weekly bars to support_levels every night "
      "('likely a genuine new listing, delisting, or persistent download "
      "failure') - a real Yahoo gap for the WEEKLY feed specifically, not "
      "a bug to fix in code. AHTS.OL, by contrast, DOES have real weekly "
      "data (an 88% peak-to-current drawdown, correctly tracked) - it "
      "does NOT currently show the 'no Yahoo data' symptom.")


# ======================================================================
# PART 5: admin_data_audit.py / app.py fx_decision passthrough.
# ======================================================================
print("PART 5: fx_decision passthrough in admin_data_audit.py / app.py")

_fx_decision_bundle = {
    "info": {"currency": "USD", "currentPrice": 50.0},
    "cashflow": pd.DataFrame({"2024-12-31": [100.0]}, index=["Operating Cash Flow"]),
    "meta": {"fx_check": {"decision": "skip"}},
}

with mock.patch.object(admin_data_audit.fundamentals_data, "get_bundle",
                        return_value=_fx_decision_bundle):
    with mock.patch.object(admin_data_audit.fcf_valuation_engine, "dcf_intrinsic_value",
                            return_value=(60.0, 0.08, {"discount_rate_used": 0.09, "discount_source": "auto"})) as _mock_dcf:
        admin_data_audit.check_a1_before_after(tickers=["T102C_FX"])
        _a1_kwargs = _mock_dcf.call_args.kwargs
check(f"[5a] check_a1_before_after() passes fx_decision='skip' through to "
      f"dcf_intrinsic_value() - got kwargs={_a1_kwargs}",
      _a1_kwargs.get("fx_decision") == "skip")

with mock.patch.object(admin_data_audit.fundamentals_data, "get_bundle",
                        return_value=_fx_decision_bundle):
    with mock.patch.object(admin_data_audit.capm_engine, "resolve_discount_rate_by_market_cap",
                            return_value=(0.10, {"tier": "large"})):
        with mock.patch.object(admin_data_audit.fcf_valuation_engine, "dcf_intrinsic_value",
                                return_value=(60.0, 0.08, {"discount_rate_used": 0.09, "discount_source": "auto"})) as _mock_dcf6:
            admin_data_audit.check_a6_discount_tiers(tickers=["T102C_FX"])
            _a6_calls = _mock_dcf6.call_args_list
check(f"[5b] check_a6_discount_tiers() passes fx_decision='skip' through "
      f"on BOTH dcf_intrinsic_value() calls (old-tier and new-tier) - got "
      f"{[c.kwargs.get('fx_decision') for c in _a6_calls]}",
      len(_a6_calls) == 2 and all(c.kwargs.get("fx_decision") == "skip" for c in _a6_calls))

_app_src_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")
with open(_app_src_path, encoding="utf-8") as _f:
    _app_src = _f.read()
check("[5c] app.py's own admin-dashboard A6 tool reads the bundle's own "
      "fx_check decision", "_fx_decision = (((_bundle or {}).get(\"meta\") or {}).get(\"fx_check\") or {}).get(\"decision\")" in _app_src)
check("[5c] app.py's own admin-dashboard A6 tool passes fx_decision to "
      "BOTH dcf_intrinsic_value() calls",
      _app_src.count("fx_decision=_fx_decision") == 2)

print("[task102c_part5_fx_decision_passthrough] admin_data_audit.py's "
      "check_a1_before_after()/check_a6_discount_tiers() and app.py's own "
      "admin-dashboard A6 tool now reuse the bundle's own already-"
      "computed fx decision instead of letting dcf_intrinsic_value() "
      "silently re-derive a fresh (and potentially different) one OK")


# ======================================================================
# PART 6: "[units]" log line's "GBp->GBP" mislabel.
# ======================================================================
print("PART 6: '[units]' log line no longer mislabels a non-GBp ticker")

_log_lines = []
_fake_log = lambda msg: _log_lines.append(msg)

_guard_info = {"currentPrice": 41.90, "sharesOutstanding": 111_551_515, "marketCap": 4_674_008_478.0}

# [6a] a non-GBp ticker (e.g. OUTLT.OL/.OL, matching the live log shape)
# - price_quote_unit=None (the default every pre-existing non-GBp caller
# already passes implicitly) - no "GBp->GBP" wording.
_log_lines.clear()
fundamentals_data._check_price_unit_guard("OUTLT.OL", _guard_info, 41.9, log=_fake_log)
check(f"[6a] a non-GBp ticker's own log line does NOT say 'GBp->GBP' - "
      f"got {_log_lines[0]!r}", "GBp->GBP" not in _log_lines[0])
check("[6a] the SUSPECT/ok gating itself is unaffected (still ungated, "
      "TASK 42's own intent) - a clean ratio still logs 'ok'",
      "ok" in _log_lines[0])

# [6b] a genuine GBp (London) ticker - the wording is unchanged.
_log_lines.clear()
fundamentals_data._check_price_unit_guard("SHEL.L", _guard_info, 4190.0,
                                           price_quote_unit="GBp", log=_fake_log)
check(f"[6b] a genuine GBp ticker's own log line still says 'GBp->GBP' - "
      f"got {_log_lines[0]!r}", "GBp->GBP" in _log_lines[0])

# [6c] a SUSPECT reading still fires regardless of price_quote_unit -
# the gating is untouched by this fix.
_log_lines.clear()
_suspect_info = {"currentPrice": 41.90, "sharesOutstanding": 111_551_515, "marketCap": 1.0}
suspect, reason = fundamentals_data._check_price_unit_guard(
    "OUTLT.OL", _suspect_info, 41.9, log=_fake_log,
)
check(f"[6c] a genuine price/marketCap mismatch is still flagged SUSPECT "
      f"for a non-GBp ticker (gating unchanged) - got suspect={suspect}, "
      f"log={_log_lines[0]!r}", suspect is True and "SUSPECT" in _log_lines[0]
      and "GBp->GBP" not in _log_lines[0])

print("[task102c_part6_units_log_mislabel] the '[units]' log line's own "
      "'GBp->GBP' wording is now conditional on price_quote_unit=='GBp' - "
      "a non-GBp ticker (e.g. OUTLT.OL) no longer shows the nonsensical "
      "wording, a genuine London ticker is unchanged, and the SUSPECT "
      "gating itself (TASK 42's own 'runs for every ticker' intent) is "
      "completely untouched OK")


# ======================================================================
print(f"\nTASK 102 PART C RESULTS: {passed} passed, {failed} failed")
if failed:
    print("\nSOME TASK 102 PART C FIXTURES FAILED")
    sys.exit(1)
else:
    print("\nALL TASK 102 PART C FIXTURES PASSED")
