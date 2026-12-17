"""
TASK 102 PART A (Director/owner-directed, 16 Dec 2026, URGENT) -
nightly_scan.analyze_ticker_lite() must agree with Deep Dive/Fair Value.

Live 13 Dec 2026 [dcf_diag] disagreement, surviving TASK 97d's own fx_
decision backstop: CSL.AX 203.38 (nightly) vs 192.78 (page); JD 139.75
vs 126.13; ASML 795.57 vs 656.70.

ROOT CAUSE this closes: TASK 97d gave nightly the CORRECT fx_decision
(skip/convert), but nightly's own cashflow_df was still a SEPARATELY-
fetched, never-pre-converted raw statement, converted (when needed) at
TODAY's flat SPOT fx rate inside dcf_intrinsic_value() - a genuinely
different number from the bundle's own cashflow (historically
converted ONCE, per period, at EACH COLUMN'S OWN rate, by fundamentals_
data._convert_statement_currency()) that Deep Dive/Fair Value both use.
Same correct DECISION, different SOURCE and different CONVERSION
METHOD - still two numbers.

FIX (item 1): run_universe_scan()/run_imported_scan() now pass
analyze_ticker_lite(..., use_bundle_fundamentals=True), which sources
cashflow_df/income_df/dcf_info from fundamentals_data.get_bundle() -
the exact bundle, and the exact auto_compounder_engine._dcf_info_with_
verified_currency_override() conversion-suppression gate, Deep Dive/
Fair Value already use. Every OTHER caller (digest_engine,
portfolio_health_engine, every pre-existing test) leaves this False
and is completely unaffected.

FIX (item 2): deep_dive_engine.analyze() no longer applies a bundle's
OWN currency-conversion-confirmed flags to an UNRELATED raw get_
cashflow_df() fallback when that SAME bundle's own cashflow came back
empty (a fetch gap, not a currency decision) - that used to silently
suppress dcf_intrinsic_value()'s own conversion of a cashflow that was
never actually converted.

ALL FIXTURES IN THIS FILE ARE SYNTHETIC/FIXTURES (this sandbox has no
outbound network access) - labelled FIXTURES throughout per the
Director's own instruction. Reproduces the real failure shapes, not
flattened ones: DIFFERENT per-year historical fx rates vs one flat
spot rate (no flat-rate mock covers both sides at once), and a US-
reporting control ticker that must show NO change.

Run: python3 tests/test_director_task102a_nightly_bundle_parity.py
"""
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task102a_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import pandas as pd

import auto_compounder_engine as ace
import deep_dive_engine as dd
import fcf_valuation_engine as fve
import fundamentals_data
import nightly_scan as ns
import resolver_engine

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


def _mk_income_df(revenue):
    return pd.DataFrame({"2026-06-30": [revenue]}, index=["Total Revenue"])


_COMMON = dict(discount_rate=0.09, perpetual_rate=0.025, growth_rate=0.08)
_YEARS = ["2026-06-30", "2025-06-30", "2024-06-30", "2023-06-30", "2022-06-30"]
# TASK 102a's own explicit ask: DIFFERENT per-year historical rates,
# not one flat mock - CSL.AX-shaped USD->AUD rates that genuinely moved
# year to year (no two the same), vs today's SPOT rate (none of the 5).
_CSL_HIST_RATES = [1.55, 1.52, 1.58, 1.49, 1.51]  # newest first, matches _YEARS order
_CSL_SPOT_RATE = 1.62  # today's rate - what the OLD spot-conversion path used


def _mk_cf_flat(ocf, capex):
    return pd.DataFrame({y: [ocf, capex] for y in _YEARS},
                         index=["Operating Cash Flow", "Capital Expenditure"])


def _mk_cf_per_year(ocf, capex, rates):
    return pd.DataFrame({y: [ocf * r, capex * r] for y, r in zip(_YEARS, rates)},
                         index=["Operating Cash Flow", "Capital Expenditure"])


# ======================================================================
# PART 1 (FIXTURES) - CSL-shaped: bundle cashflow historically
# converted at 5 DIFFERENT per-year rates; OLD nightly path (raw
# cashflow + flat spot-rate conversion) genuinely disagrees with the
# bundle; NEW nightly path (use_bundle_fundamentals=True) agrees with
# fairvalue/deepdive EXACTLY.
# ======================================================================
print("PART 1 (FIXTURES): CSL-shaped, different per-year historical rates vs spot")

_CSL_RAW_OCF, _CSL_RAW_CAPEX = 2_332_000_000.0, -100_000_000.0
_csl_info = {"financialCurrency": "USD", "currency": "AUD", "sharesOutstanding": 452_000_000.0}
_csl_raw_cf = _mk_cf_flat(_CSL_RAW_OCF, _CSL_RAW_CAPEX)
_csl_bundle_cf = _mk_cf_per_year(_CSL_RAW_OCF, _CSL_RAW_CAPEX, _CSL_HIST_RATES)
_csl_bundle_income = _mk_income_df(15_797_000_192.0 * _CSL_HIST_RATES[0])
_csl_bundle = {
    "info": dict(_csl_info), "cashflow": _csl_bundle_cf, "income": _csl_bundle_income,
    "meta": {"flags": ["currency_converted"], "fx_check": {"decision": "convert"}, "fetched_at": None},
}

_hist_df = pd.DataFrame(
    {"Close": [100.0 + i * 0.1 for i in range(90)], "Volume": [1_000_000] * 90},
    index=pd.date_range("2026-01-01", periods=90, freq="D"),
)
# A STABLE raw cashflow shape (needs_oneoff_check() -> False), same
# raw numbers the bundle itself started from, for the pre-fix path.
_csl_raw_cf_stable = _mk_cf_flat(_CSL_RAW_OCF, _CSL_RAW_CAPEX)


def _run_nightly_capture(bundle, info, cashflow_df, use_bundle_fundamentals):
    def _ytw_side_effect(fn, log, ticker, label, **kw):
        if label == "history":
            return _hist_df
        if label == "info":
            return dict(info)
        if label == "cashflow":
            return cashflow_df
        return None

    with mock.patch.object(ns, "_yf_call_with_retry", side_effect=_ytw_side_effect), \
         mock.patch.object(ns, "resolve_quality_score", return_value=(70, "auto", False)), \
         mock.patch.object(ns, "resolve_intrinsic_value") as _riv, \
         mock.patch.object(ns, "resolve_stock_type", return_value=("GENERAL", "auto", False)), \
         mock.patch.object(ns.fundamentals_data, "get_bundle", return_value=bundle), \
         mock.patch.object(ns.reverse_dcf_engine, "compute", return_value={"ok": False}), \
         mock.patch.object(ns.trade_filter_engine, "calc_support_resistance",
                            return_value={"support20": 90, "resistance20": 110,
                                          "support60": 85, "resistance60": 115}), \
         mock.patch.object(ns.indicators_engine, "compute_indicators", return_value={"trend": "up"}), \
         mock.patch.object(ns.trade_filter_engine, "evaluate_trade", return_value={"signal": "-"}):
        _riv.return_value = (150.0, "dcf", 0.12, {"growth_source": "history", "value_default": False})
        row = ns.analyze_ticker_lite("BUNDLETESTNIGHTLY102A", log=lambda *a, **k: None,
                                      use_bundle_fundamentals=use_bundle_fundamentals)
        assert row is not None
    return _riv.call_args.kwargs


_csl_night_new_kwargs = _run_nightly_capture(_csl_bundle, _csl_info, _csl_raw_cf_stable, True)
_csl_night_old_kwargs = _run_nightly_capture(_csl_bundle, _csl_info, _csl_raw_cf_stable, False)

check("[1a] use_bundle_fundamentals=True: cashflow_df passed to "
      "resolve_intrinsic_value() IS the bundle's own (historically, "
      "per-year, differently converted) cashflow, NOT nightly's own "
      "raw fetch", _csl_night_new_kwargs["cashflow_df"] is _csl_bundle_cf)
check("[1b] use_bundle_fundamentals=True: dcf_info's financialCurrency "
      "is overridden to AUD (bundle confirmed the conversion)",
      _csl_night_new_kwargs["info"].get("financialCurrency") == "AUD")
check("[1c] use_bundle_fundamentals=False (every other caller, "
      "unchanged): cashflow_df is still this path's OWN raw fetch",
      _csl_night_old_kwargs["cashflow_df"] is _csl_raw_cf_stable)
check("[1d] use_bundle_fundamentals=False: dcf_info is unmodified "
      "(info's own financialCurrency, USD, untouched)",
      _csl_night_old_kwargs["info"].get("financialCurrency") == "USD")

# Now run the REAL dcf_intrinsic_value() through each captured kwargs
# set, with fx_rate mocked to the SPOT rate (what the OLD path used) -
# the bundle's own cashflow needs NO fx_rate() call at all, since its
# dcf_info override already tells dcf_intrinsic_value() it's already in
# listing currency.
with mock.patch.object(fve, "fx_rate", return_value=(_CSL_SPOT_RATE, "live")):
    _csl_fv = ace._run_canonical_dcf(_csl_bundle, "CSLPARITY102A", **_COMMON)
    _csl_night_new_value, _, _, _ = resolver_engine.resolve_intrinsic_value(
        "CSLPARITY102A", None,
        info=_csl_night_new_kwargs["info"], cashflow_df=_csl_night_new_kwargs["cashflow_df"],
        currency="AUD", income_df=_csl_night_new_kwargs["income_df"],
        income_df_currency_converted=_csl_night_new_kwargs["income_df_currency_converted"],
        fx_decision=_csl_night_new_kwargs["fx_decision"], **_COMMON,
    )
    _csl_night_old_value, _, _, _ = resolver_engine.resolve_intrinsic_value(
        "CSLPARITY102A", None,
        info=_csl_night_old_kwargs["info"], cashflow_df=_csl_night_old_kwargs["cashflow_df"],
        currency="AUD", income_df=_csl_night_old_kwargs["income_df"],
        income_df_currency_converted=_csl_night_old_kwargs["income_df_currency_converted"],
        fx_decision=_csl_night_old_kwargs["fx_decision"], **_COMMON,
    )

check("[1e] AFTER (use_bundle_fundamentals=True): nightly == fairvalue "
      "EXACTLY - the live bug this task closes",
      _csl_fv is not None and abs(_csl_fv["value"] - _csl_night_new_value) < 1e-6)
check("[1f] BEFORE (use_bundle_fundamentals=False, the OLD/every-other-"
      "caller behaviour): nightly genuinely DIFFERS from fairvalue - "
      "proves the bug was real, reproduced from first principles (a "
      "flat spot rate applied to raw cashflow vs 5 different per-year "
      "historical rates applied inside the bundle)",
      abs(_csl_fv["value"] - _csl_night_old_value) > 0.01 * abs(_csl_fv["value"]))
print(f"[task102a_1_csl_per_year_rates] BEFORE (old path)={_csl_night_old_value:.4f} != "
      f"fairvalue={_csl_fv['value']:.4f}; AFTER (new path)={_csl_night_new_value:.4f} == "
      f"fairvalue EXACTLY OK")


# ======================================================================
# PART 2 (FIXTURES) - US-reporting control (AAPL/WMS-shaped): same-
# currency ticker must show ZERO change whether use_bundle_fundamentals
# is True or False.
# ======================================================================
print("PART 2 (FIXTURES): US-reporting control ticker unaffected")

_us_info = {"financialCurrency": "USD", "currency": "USD", "sharesOutstanding": 1_000_000_000.0}
_us_cf = _mk_cf_flat(1_000_000_000.0, -200_000_000.0)
_us_bundle = {
    "info": dict(_us_info), "cashflow": _us_cf, "income": _mk_income_df(5_000_000_000.0),
    "meta": {"flags": [], "fx_check": None, "fetched_at": None},
}
_us_new_kwargs = _run_nightly_capture(_us_bundle, _us_info, _us_cf, True)
_us_old_kwargs = _run_nightly_capture(_us_bundle, _us_info, _us_cf, False)
check("[2a] US-reporting ticker: dcf_info's financialCurrency is "
      "identical (USD, unmodified) whether use_bundle_fundamentals is "
      "True or False", _us_new_kwargs["info"].get("financialCurrency")
      == _us_old_kwargs["info"].get("financialCurrency") == "USD")
check("[2b] ...fx_decision is None either way (nothing to confirm)",
      _us_new_kwargs.get("fx_decision") is None and _us_old_kwargs.get("fx_decision") is None)
_us_new_value, _, _, _ = resolver_engine.resolve_intrinsic_value(
    "USPARITY102A", None, info=_us_new_kwargs["info"], cashflow_df=_us_new_kwargs["cashflow_df"],
    currency="USD", income_df=_us_new_kwargs["income_df"],
    income_df_currency_converted=_us_new_kwargs["income_df_currency_converted"],
    fx_decision=_us_new_kwargs["fx_decision"], **_COMMON,
)
_us_old_value, _, _, _ = resolver_engine.resolve_intrinsic_value(
    "USPARITY102A", None, info=_us_old_kwargs["info"], cashflow_df=_us_old_kwargs["cashflow_df"],
    currency="USD", income_df=_us_old_kwargs["income_df"],
    income_df_currency_converted=_us_old_kwargs["income_df_currency_converted"],
    fx_decision=_us_old_kwargs["fx_decision"], **_COMMON,
)
check("[2c] US-reporting ticker's intrinsic value is BYTE-IDENTICAL "
      "before vs after this task (no behaviour change for a same-"
      "currency ticker)", abs(_us_new_value - _us_old_value) < 1e-9)
print(f"[task102a_2_us_control_unaffected] BEFORE={_us_old_value:.6f} == "
      f"AFTER={_us_new_value:.6f} (byte-identical) OK")


# ======================================================================
# PART 3 (FIXTURES) - deep_dive_engine.analyze() item 2: a bundle whose
# OWN cashflow came back empty must NOT have this SAME bundle's
# currency-conversion-confirmed flags applied to the unrelated raw get_
# cashflow_df() fallback.
# ======================================================================
print("PART 3 (FIXTURES): deep_dive_engine empty-bundle-cashflow guard")

_dates = pd.date_range("2026-01-01", periods=90, freq="D")
_price_df = pd.DataFrame(
    {"Close": [100.0 + i * 0.1 for i in range(90)], "Volume": [1_000_000] * 90}, index=_dates,
)


def _run_deepdive_capture(bundle, info, old_cashflow_df):
    with mock.patch.object(dd, "resolve_quality_score", return_value=(70, "auto", False)), \
         mock.patch.object(dd, "resolve_intrinsic_value") as _ri, \
         mock.patch.object(dd, "resolve_stock_type", return_value=("GENERAL", "auto", False)), \
         mock.patch.object(dd.fundamentals_data, "get_bundle", return_value=bundle), \
         mock.patch.object(dd.moat_engine, "compute_moat", return_value={
             "score": None, "mode": "na", "erosion": None, "flags": [], "years": 0, "components": {},
         }):
        _ri.return_value = (100.0, "dcf", 0.08, {})
        result = dd.analyze(
            "EMPTYBUNDLETEST102A", lambda t: _price_df, lambda t: dict(info),
            lambda t: old_cashflow_df, live_data=False, enable_social=False,
        )
        assert result.get("error") is None, result.get("error")
        return _ri.call_args.kwargs


# A bundle that CONFIRMS "currency_converted" but whose own cashflow
# table came back genuinely EMPTY (a fetch gap) - the exact shape item
# 2 fixes. income_df is still usable (non-empty), only cashflow is empty.
_gap_info = {"financialCurrency": "USD", "currency": "AUD", "sharesOutstanding": 452_000_000.0}
_gap_raw_cf_fallback = _mk_cf_flat(2_332_000_000.0, -100_000_000.0)  # the OLD get_cashflow_df() fetch
_gap_bundle = {
    "info": dict(_gap_info), "cashflow": pd.DataFrame(), "income": _mk_income_df(15_797_000_192.0 * 1.52),
    "meta": {"flags": ["currency_converted"], "fx_check": {"decision": "convert"}, "fetched_at": None},
}
_gap_kwargs = _run_deepdive_capture(_gap_bundle, _gap_info, _gap_raw_cf_fallback)
check("[3a] bundle cashflow empty -> cashflow_df falls back to the "
      "OLD get_cashflow_df() fetch (unchanged fallback)",
      _gap_kwargs["cashflow_df"] is _gap_raw_cf_fallback)
check("[3b] ...dcf_info's financialCurrency is NOT spoofed to AUD - "
      "stays the real USD, since the bundle's 'currency_converted' "
      "confirmation does NOT apply to this unrelated raw fallback "
      "cashflow (the bug this item fixes)",
      _gap_kwargs["info"].get("financialCurrency") == "USD")
check("[3c] ...fx_decision is still correctly read from the bundle "
      "('convert') - a fact about the ticker, independent of which "
      "cashflow fetch is in play",
      _gap_kwargs["fx_decision"] == "convert")
check("[3d] ...income_df_currency_converted is still True (income_df "
      "itself IS the bundle's own, always, regardless of cashflow)",
      _gap_kwargs["income_df_currency_converted"] is True)

# Regression: the SAME bundle, but with a USABLE cashflow - confirms
# the override still applies normally when there's no gap.
_full_bundle = dict(_gap_bundle, cashflow=_mk_cf_flat(2_332_000_000.0 * 1.52, -100_000_000.0 * 1.52))
_full_kwargs = _run_deepdive_capture(_full_bundle, _gap_info, _gap_raw_cf_fallback)
check("[3e] regression: a USABLE bundle cashflow still gets the "
      "financialCurrency override applied (AUD) - this fix only "
      "changes the EMPTY-cashflow case",
      _full_kwargs["info"].get("financialCurrency") == "AUD")
check("[3f] ...and cashflow_df is the bundle's own in that normal case",
      _full_kwargs["cashflow_df"] is _full_bundle["cashflow"])

print("[task102a_3_deepdive_empty_bundle_cashflow_guard] an empty bundle "
      "cashflow no longer gets this bundle's OWN currency flags applied "
      "to the unrelated raw fallback - a normal, usable bundle cashflow "
      "is unaffected OK")


# ======================================================================
# PART 4: digest_engine/portfolio_health_engine/run_universe_scan - no
# caller explicitly suppresses the bundle path.
#
# TASK 103B (17 Dec 2026, Director/owner-directed, URGENT - CORRECTION):
# this PART used to assert digest_engine/portfolio_health_engine "never
# opt in" to use_bundle_fundamentals and are therefore "unaffected" -
# that rule was WRONG. Both callers already paid for the exact same
# fundamentals_data.get_bundle() fetch via the TASK 97d fx_decision
# backstop and then discarded its cashflow/income/dcf_info, using a
# genuinely different (spot-rate-converted) cashflow instead - exactly
# the CSL.AX Portfolio-page-vs-Deep-Dive disagreement (207.32 vs
# 192.78) TASK 103B closes by flipping analyze_ticker_lite()'s own
# use_bundle_fundamentals default to True. Neither caller needs to
# (and still does not) pass the parameter explicitly any more - they
# get the corrected bundle path through the new default - so the only
# thing still worth checking here is that neither one passes an
# explicit False that would opt back OUT of it.
# ======================================================================
print("PART 4: no caller explicitly opts OUT of the bundle path")

import inspect
_digest_src = inspect.getsource(sys.modules.get("digest_engine")) if "digest_engine" in sys.modules else None
if _digest_src is None:
    import digest_engine
    _digest_src = inspect.getsource(digest_engine)
check("[4a] digest_engine.py never passes use_bundle_fundamentals=False "
      "(relies on the new default=True instead)",
      "use_bundle_fundamentals=False" not in _digest_src)

import portfolio_health_engine
_phe_src = inspect.getsource(portfolio_health_engine)
check("[4b] portfolio_health_engine.py never passes "
      "use_bundle_fundamentals=False (relies on the new default=True instead)",
      "use_bundle_fundamentals=False" not in _phe_src)

_ns_src = inspect.getsource(ns)
check("[4c] run_universe_scan()'s own analyze_ticker_lite() call still "
      "passes use_bundle_fundamentals=True explicitly (harmless now "
      "it's also the default, kept for clarity at that call site)",
      _ns_src.count("use_bundle_fundamentals=True") >= 2)
print("[task102a_4_callers_corrected] digest_engine/portfolio_health_engine "
      "no longer opt OUT - see tests/test_director_task103b_default_bundle_"
      "fundamentals.py for the full per-caller IV-parity proof OK")


# ======================================================================
# PART 5: ENGINE_VERSION bump.
# ======================================================================
print("PART 5: version bump")
check("[5a] ENGINE_VERSION bumped to >= 64",
      ace.ENGINE_VERSION >= 64)


print(f"\nTASK 102a RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 102a (NIGHTLY BUNDLE PARITY, PART A) FIXTURES PASSED")
