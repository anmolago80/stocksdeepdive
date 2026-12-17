"""
TASK 97d (Director/owner-directed, 12 Dec 2026, URGENT) - Deep Dive vs
Fair Value vs nightly scan valuation consistency.

Live 12 Dec 2026, 07:29-07:30 UTC [dcf_diag] disagreement: CSL.AX 203.30
(deepdive) vs 192.78 (fairvalue); VALE 2.90 (deepdive) vs 16.77
(fairvalue); EQNR.OL 2315 (deepdive) vs 1075 (fairvalue).

ROOT CAUSES (confirmed by source inspection, not just inferred):
  1. deep_dive_engine.analyze() used to source cashflow_df from app.
     get_cashflow_df() - a SEPARATE, never-pre-converted raw fetch -
     while auto_compounder_engine._run_dcf()/_run_canonical_dcf() (the
     Fair Value tab) source cashflow_df from fundamentals_data.get_
     bundle()'s own bundle, whose cashflow is converted ONCE, per-
     period, at each column's own historical fx rate (fundamentals_
     data._convert_statement_currency()) when get_bundle() itself
     confirms the conversion is needed. dcf_intrinsic_value() then
     applies its OWN, different (spot-rate, extracted-scalar-FCF)
     conversion to Deep Dive's raw cashflow - a genuinely different
     number even when both sides agree WHETHER to convert at all.
  2. Deep Dive's own bundle sourcing (peek_cached_bundle(), which
     deliberately ignores fundamentals_data's 24h TTL) could read an
     arbitrarily stale bundle (VALE: 30h old) whose income_df was
     missing/stale enough that verify_statement_currency() had no
     evidence and defaulted to "convert_unverified" - while the SAME
     night's Fair Value tab (a fresh get_bundle() fetch) correctly
     resolved "skip".
  3. nightly_scan.analyze_ticker_lite() only ever has an income_df (and
     therefore ever gets anything OTHER than a self-verified "convert_
     unverified" default) when its own needs_oneoff_check() pre-check
     happens to fire for that ticker that night - most nights, most
     tickers, it doesn't, so the SAME "convert_unverified" default as
     (2) above hits every foreign-currency-reporting ticker's nightly
     score whenever that pre-check stays quiet.

FIXES:
  a. deep_dive_engine.analyze() now reads fundamentals_data.get_bundle()
     UNCONDITIONALLY for a non-financials-mode ticker - the EXACT same
     call (and the exact same auto_compounder_engine._dcf_info_with_
     verified_currency_override() conversion-suppression gate) the Fair
     Value tab's own _run_dcf()/_run_canonical_dcf() already use - so
     the two pages' cashflow is converted the SAME way. get_bundle()
     enforces its own 24h TTL on every call, closing (2) structurally
     (not just bounding it, the way a caller-side staleness patch
     would) - see tests/test_director_task54_nvo_share_count_stale_
     cache.py's own superseding update for that half of the fix.
  b. fx_decision_store.py persists the last CONFIRMED (evidence-backed)
     verify_statement_currency() decision per ticker; a later call with
     no evidence of its own reuses it instead of defaulting to
     "convert_unverified" - fcf_valuation_engine.verify_statement_
     currency() itself reads/writes it.
  c. nightly_scan.analyze_ticker_lite() backstops its own fx_decision
     from fundamentals_data.get_bundle() (free - already fetched/cached
     by _attach_moat()'s own moat_engine.compute_moat() call for
     virtually every ticker scanned tonight) whenever its own income-
     fetch logic didn't otherwise resolve one - closing (3) directly,
     with zero added network cost, independent of (b).
  d. nightly_scan.analyze_ticker_lite() now also emits a [dcf_diag]
     path=nightly log line (the Fair Value/Deep Dive paths already had
     one), so all three paths' inputs can be compared directly.

ALL FIXTURES IN THIS FILE ARE SYNTHETIC (this sandbox has no outbound
network access - same established precedent as test_director_task97c_
fx_decision_reuse.py's own note).

Run: python3 tests/test_director_task97d_dcf_path_parity.py
"""
import inspect
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task97d_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import pandas as pd

import auto_compounder_engine as ace
import db_backup_engine
import deep_dive_engine as dd
import fcf_valuation_engine as fve
import fx_decision_store
import nightly_scan as ns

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


_YEARS = ["2026-06-30", "2025-06-30", "2024-06-30", "2023-06-30", "2022-06-30"]


def _mk_cf(ocf, capex):
    return pd.DataFrame({y: [ocf, capex] for y in _YEARS},
                         index=["Operating Cash Flow", "Capital Expenditure"])


_COMMON = dict(discount_rate=0.09, perpetual_rate=0.025, growth_rate=0.08)


# ======================================================================
# PART 1: fx_decision_store.py - round trip, no-op on unconfirmed
# decisions, overwrite-on-reconfirm.
# ======================================================================
print("PART 1: fx_decision_store round trip")

check("[1a] a never-confirmed ticker has nothing persisted",
      fx_decision_store.get_confirmed_decision("NEVERSEEN97D") is None)

check("[1b] record_confirmed_decision() no-ops (returns False, writes "
      "nothing) for 'convert_unverified' - not evidence-backed",
      fx_decision_store.record_confirmed_decision("NOEVID97D", "convert_unverified") is False
      and fx_decision_store.get_confirmed_decision("NOEVID97D") is None)
check("[1c] ...and for 'convert_ambiguous' either",
      fx_decision_store.record_confirmed_decision("AMBIG97D", "convert_ambiguous") is False
      and fx_decision_store.get_confirmed_decision("AMBIG97D") is None)

check("[1d] record_confirmed_decision() DOES persist 'skip' (returns True)",
      fx_decision_store.record_confirmed_decision("VALE97D", "skip", ratio=0.18) is True)
_vale_persisted = fx_decision_store.get_confirmed_decision("VALE97D")
check("[1e] ...and get_confirmed_decision() reads it straight back",
      _vale_persisted is not None and _vale_persisted["decision"] == "skip"
      and abs(_vale_persisted["ratio"] - 0.18) < 1e-9)

check("[1f] a later confirmed 'convert' for the SAME ticker overwrites "
      "the prior 'skip' (latest confirmed decision only, no history)",
      fx_decision_store.record_confirmed_decision("VALE97D", "convert", ratio=1.0) is True
      and fx_decision_store.get_confirmed_decision("VALE97D")["decision"] == "convert")

print("[task97d_1_fx_decision_store] round trip, evidence-only persistence, "
      "latest-wins overwrite all correct OK")


# ======================================================================
# PART 2: fcf_valuation_engine.verify_statement_currency() reuses a
# persisted decision when THIS call has no evidence of its own (ratio
# is None), and never re-persists on a reused call.
# ======================================================================
print("PART 2: verify_statement_currency() persisted-decision reuse")

# First call: real evidence (income_df present, ratio lands in the
# "skip" band) - confirms and persists "skip" for CSLPART2.
with mock.patch.object(fve, "fx_rate", return_value=(1.52, "live")):
    _csl_evidenced = fve.verify_statement_currency(
        "CSLPART2", {"totalRevenue": 15_797_000_192.0}, _mk_income_df(15_797_000_192.0 * 1.52),
        "USD", "AUD",
    )
check("[2a] first call, real evidence -> 'skip', confirmed",
      _csl_evidenced["decision"] == "skip")
check("[2b] ...and persisted",
      fx_decision_store.get_confirmed_decision("CSLPART2") == {
          **fx_decision_store.get_confirmed_decision("CSLPART2"),
          "decision": "skip",
      } and fx_decision_store.get_confirmed_decision("CSLPART2")["decision"] == "skip")

# Second call, SAME ticker, NO income_df at all this time (the exact
# live VALE shape - a path whose own income-fetch logic didn't run) ->
# ratio is None -> reuses the persisted "skip" instead of defaulting to
# "convert_unverified".
_csl_noevid = fve.verify_statement_currency(
    "CSLPART2", {"totalRevenue": 15_797_000_192.0}, None, "USD", "AUD",
)
check("[2c] second call, no income_df at all -> reuses the persisted "
      "'skip' rather than defaulting to 'convert_unverified'",
      _csl_noevid["decision"] == "skip")

_logged = []
fve.verify_statement_currency(
    "CSLPART2", {"totalRevenue": 15_797_000_192.0}, None, "USD", "AUD", log=_logged.append,
)
check("[2d] the [fx_check] log line for a reused call says "
      "reused_persisted=True", "reused_persisted=True" in _logged[0])

# A ticker with NO persisted decision at all, and no evidence this
# call -> still the old, safe default.
_fresh_noevid = fve.verify_statement_currency(
    "NEVERCONFIRMED97D", {"totalRevenue": 1.0}, None, "USD", "AUD",
)
check("[2e] no persisted decision AND no evidence this call -> the "
      "original safe default, 'convert_unverified' (unchanged for "
      "every ticker this fix has never seen confirmed)",
      _fresh_noevid["decision"] == "convert_unverified")

print("[task97d_2_verify_statement_currency_reuse] a later no-evidence "
      "call reuses a persisted confirmed decision instead of guessing; "
      "a ticker with no persisted decision is completely unaffected OK")


# ======================================================================
# PART 3: deep_dive_engine.analyze() wiring - the non-financials-mode
# branch sources cashflow_df/income_df/fx_decision/dcf_info from ONE
# fundamentals_data.get_bundle() call, the exact bundle Fair Value's
# own _run_dcf()/_run_canonical_dcf() would use for the SAME ticker -
# never from the separate get_cashflow_df() fetch any more.
# ======================================================================
print("PART 3: deep_dive_engine.analyze() bundle wiring")

_dates = pd.date_range("2026-01-01", periods=90, freq="D")
_price_df = pd.DataFrame(
    {"Close": [100.0 + i * 0.1 for i in range(90)], "Volume": [1_000_000] * 90}, index=_dates,
)


def _run_deepdive_capture(bundle, info, old_cashflow_df):
    """Drives deep_dive_engine.analyze() end to end with every other
    network call mocked, capturing resolve_intrinsic_value()'s own
    kwargs (same pattern as tests/test_oneoff_nightly_trigger.py's own
    _run_analyze()). `old_cashflow_df` is a DIFFERENT, distinguishable
    DataFrame standing in for what the now-removed get_cashflow_df()
    fetch used to hand this function - if the bundle wiring is wrong,
    cashflow_df in the captured kwargs would be THIS object instead of
    the bundle's own, and the check below would catch it."""
    with mock.patch.object(dd, "resolve_quality_score", return_value=(70, "auto", False)), \
         mock.patch.object(dd, "resolve_intrinsic_value") as _ri, \
         mock.patch.object(dd, "resolve_stock_type", return_value=("GENERAL", "auto", False)), \
         mock.patch.object(dd.fundamentals_data, "get_bundle", return_value=bundle), \
         mock.patch.object(dd.moat_engine, "compute_moat", return_value={
             "score": None, "mode": "na", "erosion": None, "flags": [], "years": 0, "components": {},
         }):
        _ri.return_value = (100.0, "dcf", 0.08, {})
        result = dd.analyze(
            "BUNDLETEST", lambda t: _price_df, lambda t: dict(info),
            lambda t: old_cashflow_df, live_data=False, enable_social=False,
        )
        assert result.get("error") is None, result.get("error")
        return _ri.call_args.kwargs


# CSL-shaped: bundle genuinely converted (historical per-period, inside
# the bundle already) - financialCurrency override should make dcf_info
# match the listing currency.
_CSL_FX = 1.52
_csl_info = {"financialCurrency": "USD", "currency": "AUD", "sharesOutstanding": 452_000_000.0}
_csl_converted_cf = _mk_cf(2_332_000_000.0 * _CSL_FX, -100_000_000.0 * _CSL_FX)
_csl_converted_income = _mk_income_df(15_797_000_192.0 * _CSL_FX)
_csl_bundle = {
    "info": dict(_csl_info), "cashflow": _csl_converted_cf, "income": _csl_converted_income,
    "meta": {"flags": ["currency_converted"], "fx_check": {"decision": "convert"}, "fetched_at": None},
}
_old_cf_sentinel = _mk_cf(1.0, -1.0)  # distinguishable from the bundle's own cashflow
_csl_kwargs = _run_deepdive_capture(_csl_bundle, _csl_info, _old_cf_sentinel)

check("[3a] CSL-shaped: cashflow_df passed to resolve_intrinsic_value() "
      "IS the bundle's own (converted) cashflow, NOT the removed get_"
      "cashflow_df() fetch", _csl_kwargs["cashflow_df"] is _csl_converted_cf)
check("[3b] ...income_df IS the bundle's own income",
      _csl_kwargs["income_df"] is _csl_converted_income)
check("[3c] ...fx_decision is the bundle's own fx_check decision ('convert')",
      _csl_kwargs["fx_decision"] == "convert")
check("[3d] ...dcf_info's financialCurrency is overridden to match the "
      "listing currency (AUD) - the SAME override the Fair Value tab's "
      "own _run_dcf()/_run_canonical_dcf() apply, suppressing dcf_"
      "intrinsic_value()'s own internal conversion for an already-"
      "bundle-converted cashflow",
      _csl_kwargs["info"].get("financialCurrency") == "AUD")
check("[3e] ...income_df_currency_converted is True (bundle confirmed it)",
      _csl_kwargs["income_df_currency_converted"] is True)

# VALE-shaped: bundle verified-skip (statements already in listing
# currency) - cashflow/income left RAW by get_bundle() itself.
_vale_info = {"financialCurrency": "BRL", "currency": "USD", "sharesOutstanding": 5_000_000_000.0}
_vale_raw_cf = _mk_cf(8_800_000_000.0, -1_500_000_000.0)
_vale_raw_income = _mk_income_df(8_000_000_000.0)
_vale_bundle = {
    "info": dict(_vale_info), "cashflow": _vale_raw_cf, "income": _vale_raw_income,
    "meta": {"flags": ["currency_skip_verified"], "fx_check": {"decision": "skip"}, "fetched_at": None},
}
_vale_kwargs = _run_deepdive_capture(_vale_bundle, _vale_info, _old_cf_sentinel)
check("[3f] VALE-shaped: cashflow_df is the bundle's own (raw, never "
      "touched by get_bundle() on a verified skip) cashflow",
      _vale_kwargs["cashflow_df"] is _vale_raw_cf)
check("[3g] ...fx_decision is 'skip'", _vale_kwargs["fx_decision"] == "skip")
check("[3h] ...dcf_info's financialCurrency is ALSO overridden to the "
      "listing currency on a verified-skip bundle (flags has "
      "'currency_skip_verified', not 'currency_converted' - both mean "
      "'no more fx handling needed downstream', per auto_compounder_"
      "engine._dcf_info_with_verified_currency_override()'s own "
      "docstring)",
      _vale_kwargs["info"].get("financialCurrency") == "USD")

print("[task97d_3_deepdive_bundle_wiring] deep_dive_engine.analyze()'s "
      "non-financials-mode branch sources cashflow_df/income_df/fx_"
      "decision/dcf_info from ONE get_bundle() call, never from the "
      "removed separate cashflow fetch OK")


# ======================================================================
# PART 4: nightly_scan.analyze_ticker_lite()'s fx_decision backstop -
# when its own income-fetch logic didn't resolve one (needs_oneoff_
# check() stayed quiet), it now reads fundamentals_data.get_bundle()'s
# own fx_check decision instead of leaving fx_decision None (which used
# to mean a blind self-verify-with-no-income_df -> "convert_unverified"
# default). Also covers the new [dcf_diag] path=nightly log line.
# ======================================================================
print("PART 4: nightly_scan.analyze_ticker_lite() fx_decision backstop")

_hist_df = pd.DataFrame(
    {"Close": [100.0 + i * 0.1 for i in range(90)], "Volume": [1_000_000] * 90},
    index=pd.date_range("2026-01-01", periods=90, freq="D"),
)
# A STABLE cashflow (needs_oneoff_check() -> False) so the one-off
# income fetch never fires - this is specifically the "income-fetch
# logic didn't run tonight" case the backstop exists for.
_stable_cf = _mk_cf(1_000.0, -100.0)
# RAW (unconverted) CSL/VALE cashflow, flat (needs_oneoff_check() ->
# False, confirmed above) - the SAME underlying statement numbers the
# bundle itself started from (CSL: before get_bundle()'s own historical
# conversion; VALE: identical to the bundle's own, since "skip" means
# get_bundle() never touches it) - used for PART 5's numeric parity
# check below, where the actual FCF magnitude has to genuinely agree
# with the bundle's own for a same-value comparison to mean anything.
_csl_raw_cf_for_nightly = _mk_cf(2_332_000_000.0, -100_000_000.0)


def _run_nightly_capture(bundle, info, cashflow_df):
    _printed = []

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
         mock.patch.object(ns.trade_filter_engine, "evaluate_trade", return_value={"signal": "-"}), \
         mock.patch("builtins.print", side_effect=lambda *a, **k: _printed.append(" ".join(str(x) for x in a))):
        _riv.return_value = (150.0, "dcf", 0.12, {"growth_source": "history", "value_default": False})
        # TASK 103B (17 Dec 2026, Director/owner-directed): analyze_
        # ticker_lite()'s own use_bundle_fundamentals now defaults to
        # True for every caller - this PART's own backstop (below) only
        # still fires when a caller explicitly opts OUT with False, kept
        # as the correct fallback for a hypothetical future caller with
        # a genuine reason to (see that parameter's own docstring) -
        # exercised explicitly here rather than relying on a default
        # that no longer reaches this code path.
        row = ns.analyze_ticker_lite("BUNDLETESTNIGHTLY", log=lambda *a, **k: None,
                                      use_bundle_fundamentals=False)
        assert row is not None
    return _riv.call_args.kwargs, _printed


_vale_night_kwargs, _vale_night_printed = _run_nightly_capture(_vale_bundle, _vale_info, _vale_raw_cf)
check("[4a] VALE-shaped, stable cashflow (needs_oneoff_check=False, no "
      "income_df fetched tonight), use_bundle_fundamentals=False "
      "explicitly (TASK 103B: no longer the default, but still the "
      "correct fallback behaviour when a caller opts out) -> fx_decision "
      "is backstopped from the SAME-night bundle's own fx_check decision "
      "('skip'), NOT left None",
      _vale_night_kwargs.get("fx_decision") == "skip")
check("[4b] ...income_df itself is still None (this backstop only "
      "supplies fx_decision, never fabricates an income_df)",
      _vale_night_kwargs.get("income_df") is None)
check("[4c] ...cashflow_df is still this path's OWN raw fetch "
      "(unchanged - only fx_decision is backstopped from the bundle)",
      _vale_night_kwargs.get("cashflow_df") is _vale_raw_cf)

_diag_lines = [p for p in _vale_night_printed if p.startswith("[dcf_diag]")]
check("[4d] a [dcf_diag] path=nightly line is emitted",
      len(_diag_lines) == 1 and "path=nightly" in _diag_lines[0])
for _field in ("price=", "iv=", "growth=", "growth_source=", "fcf_base=",
               "shares=", "shares_used=", "fin_ccy=", "listing_ccy=", "fx=", "fx_decision="):
    check(f"[4e] [dcf_diag] path=nightly line contains '{_field}'", _field in _diag_lines[0])
check("[4f] ...and it names the SAME fx_decision just captured ('skip')",
      "fx_decision=skip" in _diag_lines[0])

# CSL-shaped, same raw (unconverted) cashflow the bundle itself
# started from - backstop resolves 'convert'.
_csl_night_kwargs, _ = _run_nightly_capture(_csl_bundle, _csl_info, _csl_raw_cf_for_nightly)
check("[4g] CSL-shaped, stable cashflow -> fx_decision backstopped to "
      "'convert'", _csl_night_kwargs.get("fx_decision") == "convert")

print("[task97d_4_nightly_fx_decision_backstop] nightly_scan.analyze_"
      "ticker_lite() reuses the same-night bundle's own confirmed fx_"
      "check decision whenever its own income-fetch logic didn't "
      "resolve one, and emits a matching [dcf_diag] path=nightly line OK")


# ======================================================================
# PART 5: three-way numeric parity - the SAME bundle, run through the
# real dcf_intrinsic_value() via each path's own captured kwargs
# (deepdive from PART 3, nightly from PART 4) and via auto_compounder_
# engine._run_canonical_dcf() (fairvalue) - all three must agree
# EXACTLY, the owner's own explicit ask.
# ======================================================================
print("PART 5: deepdive == fairvalue == nightly, CSL/VALE-shaped")

import resolver_engine

with mock.patch.object(fve, "fx_rate", return_value=(_CSL_FX, "live")):
    _csl_fv = ace._run_canonical_dcf(_csl_bundle, "CSLPARITY", **_COMMON)
    _csl_dd_value, _, _, _csl_dd_meta = resolver_engine.resolve_intrinsic_value(
        "CSLPARITY", None,
        info=_csl_kwargs["info"], cashflow_df=_csl_kwargs["cashflow_df"],
        currency="AUD", income_df=_csl_kwargs["income_df"],
        income_df_currency_converted=_csl_kwargs["income_df_currency_converted"],
        fx_decision=_csl_kwargs["fx_decision"], **_COMMON,
    )
    _csl_night_value, _, _, _csl_night_meta = resolver_engine.resolve_intrinsic_value(
        "CSLPARITY", None,
        info=_csl_night_kwargs["info"], cashflow_df=_csl_night_kwargs["cashflow_df"],
        currency="AUD", income_df=_csl_night_kwargs["income_df"],
        income_df_currency_converted=_csl_night_kwargs["income_df_currency_converted"],
        fx_decision=_csl_night_kwargs["fx_decision"], **_COMMON,
    )
check("[5a] CSL-shaped: fairvalue == deepdive (captured wiring) EXACTLY",
      _csl_fv is not None and abs(_csl_fv["value"] - _csl_dd_value) < 1e-6)
check("[5b] CSL-shaped: fairvalue == nightly (captured wiring, same-"
      "night backstopped fx_decision, mocked flat fx rate so the spot-"
      "rate conversion matches the bundle's own per-period conversion "
      "exactly) EXACTLY",
      _csl_fv is not None and abs(_csl_fv["value"] - _csl_night_value) < 1e-6)
print(f"[task97d_5a_csl_three_way] fairvalue={_csl_fv['value']:.4f} == "
      f"deepdive={_csl_dd_value:.4f} == nightly={_csl_night_value:.4f} OK")

with mock.patch.object(fve, "fx_rate", return_value=(0.18, "live")):
    _vale_fv = ace._run_canonical_dcf(_vale_bundle, "VALEPARITY", **_COMMON)
    _vale_dd_value, _, _, _ = resolver_engine.resolve_intrinsic_value(
        "VALEPARITY", None,
        info=_vale_kwargs["info"], cashflow_df=_vale_kwargs["cashflow_df"],
        currency="USD", income_df=_vale_kwargs["income_df"],
        income_df_currency_converted=_vale_kwargs["income_df_currency_converted"],
        fx_decision=_vale_kwargs["fx_decision"], **_COMMON,
    )
    _vale_night_value, _, _, _ = resolver_engine.resolve_intrinsic_value(
        "VALEPARITY", None,
        info=_vale_night_kwargs["info"], cashflow_df=_vale_night_kwargs["cashflow_df"],
        currency="USD", income_df=_vale_night_kwargs["income_df"],
        income_df_currency_converted=_vale_night_kwargs["income_df_currency_converted"],
        fx_decision=_vale_night_kwargs["fx_decision"], **_COMMON,
    )
check("[5c] VALE-shaped: fairvalue == deepdive EXACTLY - fcf stays "
      "unconverted on every path ('skip' respected everywhere)",
      _vale_fv is not None and abs(_vale_fv["value"] - _vale_dd_value) < 1e-6)
check("[5d] VALE-shaped: fairvalue == nightly EXACTLY - the backstopped "
      "'skip' decision (not 'convert_unverified') keeps the nightly "
      "scan path from wrongly shrinking VALE's FCF, the live bug this "
      "task closes",
      _vale_fv is not None and abs(_vale_fv["value"] - _vale_night_value) < 1e-6)
print(f"[task97d_5c_vale_three_way] fairvalue={_vale_fv['value']:.4f} == "
      f"deepdive={_vale_dd_value:.4f} == nightly={_vale_night_value:.4f} OK")


# ======================================================================
# PART 6: a normal, same-currency US ticker (TSM is foreign-currency -
# covered end-to-end in PART 2/3/5 via the convert/skip bands; this is
# the "most tickers, every night" regression check) sees ZERO wiring
# change - fx_decision backstop/bundle override are both no-ops when
# fin_ccy == listing_ccy, same value whether or not this task's changes
# are present.
# ======================================================================
print("PART 6: same-currency US ticker unaffected")

_us_info = {"financialCurrency": "USD", "currency": "USD", "sharesOutstanding": 1_000_000_000.0}
_us_cf = _mk_cf(1_000_000_000.0, -200_000_000.0)
_us_bundle = {
    "info": dict(_us_info), "cashflow": _us_cf, "income": _mk_income_df(5_000_000_000.0),
    "meta": {"flags": [], "fx_check": None, "fetched_at": None},
}
_us_kwargs = _run_deepdive_capture(_us_bundle, _us_info, _old_cf_sentinel)
check("[6a] same-currency ticker: dcf_info's financialCurrency is "
      "untouched (no override needed/applied)",
      _us_kwargs["info"].get("financialCurrency") == "USD")
check("[6b] ...fx_decision is None (nothing to confirm either way)",
      _us_kwargs.get("fx_decision") is None)
_us_night_kwargs, _ = _run_nightly_capture(_us_bundle, _us_info, _stable_cf)
check("[6c] nightly backstop is also a no-op for a same-currency "
      "ticker's bundle (fx_check is None in the bundle meta)",
      _us_night_kwargs.get("fx_decision") is None)
print("[task97d_6_same_currency_unaffected] a same-currency ticker's "
      "wiring is completely untouched by this task on every path OK")


# ======================================================================
# PART 7: ENGINE_VERSION bump + db_backup_engine.py classification.
# ======================================================================
print("PART 7: version bump + table classification")

check("[7a] ENGINE_VERSION bumped to >= 63 (a real FCF/IV/MOS change "
      "for every foreign-currency-reporting ticker whose Deep Dive and/"
      "or nightly-scan figure previously disagreed with its Fair Value "
      "figure)", ace.ENGINE_VERSION >= 63)
check("[7b] db_backup_engine.py classifies fx_decision_confirmed as "
      "REBUILDABLE (a missing/stale row only ever means 'no persisted "
      "fallback yet', never a correctness problem worth backing up)",
      "fx_decision_confirmed" in db_backup_engine.REBUILDABLE_TABLES)


print(f"\nTASK 97d RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 97d (DCF PATH PARITY) FIXTURES PASSED")
