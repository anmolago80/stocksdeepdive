"""
TASK 97c (Director-directed, 12 Dec 2026) - regression from TASK 97.

Verified live 12 Dec 02:37 UTC:
[fx_check] CSL.AX fin_ccy=USD list_ccy=AUD info_totalRevenue=15797000192
stmt_revenue=22808910633 ratio=1.4439 decision=skip -> [dcf_diag] CSL.AX
path=deepdive fcf_base=2232000000 (USD, unconverted) fx=None iv=132.68,
while path=fairvalue fcf_base=3243055709 (AUD) iv=192.78.

ROOT CAUSE (confirmed via fixture, not just inferred): fcf_valuation_
engine.dcf_intrinsic_value()'s own internal currency-verification block
called verify_statement_currency() on `income_df` whenever the caller's
own income_df_currency_converted flag happened to be False for that
specific call - but a caller's income_df can ALREADY be converted
(fundamentals_data.get_bundle(), a financials_income_store entry, ...)
even when that flag is wrongly False for it (a missed "currency_skip_
verified"/"currency_conversion_partial" flag check, or any other gap in
how a specific caller derives the flag). Comparing an ALREADY-CONVERTED
income_df's revenue against info["totalRevenue"] (still in
financialCurrency) naturally lands the ratio near the real fx rate,
which verify_statement_currency() then reads as "statements already in
listing currency" -> "skip" -> the (never pre-converted) cashflow_df-
based FCF is left unconverted, exactly reproducing the "deepdive"
symptom above.

FIX: fcf_valuation_engine.dcf_intrinsic_value() gets a new `fx_decision`
parameter - the ONE verify_statement_currency() decision already made,
once, on RAW statements, by whichever caller has a fundamentals_data.
get_bundle()-style bundle (bundle["meta"]["fx_check"]["decision"]) or a
financials_income_store entry recording one. When given, dcf_intrinsic_
value() NEVER calls verify_statement_currency() itself - it trusts the
decision outright. When None, it falls back to self-verifying, but ONLY
when income_df_currency_converted is False (never on a table the caller
says is already converted) - defaulting to the same safe "convert"
behaviour every pre-TASK-97 caller always had otherwise.

Every caller now threads this decision through: resolver_engine.
resolve_intrinsic_value(), auto_compounder_engine._run_dcf()/_run_
canonical_dcf() (from bundle["meta"]["fx_check"]), deep_dive_engine.
analyze() (from whichever bundle/financials_income_store entry its own
income_df came from), nightly_scan.analyze_ticker_lite() (same, plus
threaded into its own reverse_dcf_engine.compute() call),
financials_income_store.py (save()/_save_direct_fetch()/run_nightly_
prepass() now also record/pass the decision alongside currency_
converted), financials_dry_run.compute_shadow_row(), reverse_dcf_
engine.compute() (new passthrough params, default None/unchanged for
every pre-existing caller).

ALL FIXTURES IN THIS FILE ARE SYNTHETIC - this sandbox has no outbound
network access (per this session's established precedent, e.g.
test_director_task35_moat_blend_and_dcf_currency.py's own note) - fx
rates are mocked for determinism rather than relying on whichever
static fallback pairs happen to exist. A live-data sweep across the
owner's own named tickers (CSL.AX, RMD.AX, JHX, TSM, VALE, KCC.OL,
SHOP.TO, PBR, ITUB, NVO, ASML, BABA, SAP, BP, SHEL, AZN, BHP, RIO) is
reported separately - not reproducible from this sandbox.

Tests: CSL-shaped (statements genuinely USD, listing AUD, income
pre-converted) -> FCF converted once, deepdive IV == fairvalue IV, even
when deep_dive_engine's own income_df_currency_converted flag detection
is wrong for this bundle (the exact regression); VALE-shaped
(statements already USD despite fin_ccy BRL) -> skip on every path;
TSM-shaped -> convert once on every path; no path ever converts twice
or zero times.

Run: python3 tests/test_director_task97c_fx_decision_reuse.py
"""
import datetime
import inspect
import io
import os
import sys
import tempfile
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task97c_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import pandas as pd

import auto_compounder_engine as ace
import deep_dive_engine
import financials_dry_run
import financials_income_store as fis
import fcf_valuation_engine as fve
import fundamentals_data
import nightly_scan as ns
import resolver_engine
import reverse_dcf_engine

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


_COMMON = dict(discount_rate=0.09, perpetual_rate=0.025, growth_rate=0.08)


def _mk_income_df(revenue):
    return pd.DataFrame({"2025-12-31": [revenue]}, index=["Total Revenue"])


# ======================================================================
# PART 1: fcf_valuation_engine.dcf_intrinsic_value()'s own fx_decision
# parameter, unit-level.
# ======================================================================
print("PART 1: dcf_intrinsic_value()'s fx_decision parameter")

_info_usd_aud = {
    "financialCurrency": "USD", "currency": "AUD",
    "sharesOutstanding": 500_000_000.0, "marketCap": 100_000_000_000.0,
    "totalRevenue": 1_000_000_000.0,
}
_cf_raw = pd.DataFrame(
    {"2025-06-30": [100_000_000.0, -10_000_000.0]},
    index=["Operating Cash Flow", "Capital Expenditure"],
)

# [1a] fx_decision="skip" bypasses self-verify entirely, even with an
# income_df that would self-verify as "convert" (a revenue row that
# matches info["totalRevenue"] almost exactly, the "convert" signature).
_income_matches_info = _mk_income_df(1_000_000_000.0)
with mock.patch.object(fve, "verify_statement_currency",
                        side_effect=AssertionError(
                            "verify_statement_currency() must never be called when "
                            "fx_decision is given")):
    _, _, _meta_1a = fve.dcf_intrinsic_value(
        "T1A", info=_info_usd_aud, cashflow_df=_cf_raw, income_df=_income_matches_info,
        currency="AUD", fx_decision="skip", **_COMMON,
    )
check("[1a] fx_decision='skip' never calls verify_statement_currency() at all - trusts "
      "the given decision outright",
      _meta_1a.get("fx_converted") is None and _meta_1a.get("fx_converted_upstream") == "USD->AUD"
      and _meta_1a.get("fx_check_skip_verified") is True)

# [1b] fx_decision="convert" forces conversion even when income_df_
# currency_converted=True and the fcf source isn't net_income_
# financials/ebitda_bridge - the EXACT CSL.AX regression shape: a
# caller's income_df is already converted (so, if self-verified
# against it, would land on a false "skip"), but passing fx_decision
# directly sidesteps that self-verify altogether.
# TASK 103 (16 Dec 2026): a genuinely-already-converted statement, the
# product of multiplying by a real (many-decimal) fx rate, naturally
# carries a fractional remainder - the ".37" here is exactly that
# remainder, restoring this fixture's own "looks already converted"
# premise under verify_statement_currency()'s new near-1-fx fractional-
# evidence gate (a round-number revenue, with none, would now
# correctly land on "convert_ambiguous" instead of the "skip" this
# setup check needs to reproduce).
_income_already_converted = _mk_income_df(1_480_000_000.37)  # ~ratio 1.48, looks like "skip" if self-verified
with mock.patch.object(fve, "fx_rate", return_value=(1.48, "live")):
    _, _, _meta_1b_buggy_flag = fve.dcf_intrinsic_value(
        "T1B", info=_info_usd_aud, cashflow_df=_cf_raw, income_df=_income_already_converted,
        currency="AUD", income_df_currency_converted=False, **_COMMON,
    )
    _, _, _meta_1b_fixed = fve.dcf_intrinsic_value(
        "T1B", info=_info_usd_aud, cashflow_df=_cf_raw, income_df=_income_already_converted,
        currency="AUD", income_df_currency_converted=False, fx_decision="convert", **_COMMON,
    )
check("[1b setup] without fx_decision, self-verifying against the already-converted "
      "income_df wrongly concludes 'skip' (the bug) - fcf stays unconverted",
      _meta_1b_buggy_flag.get("fx_converted") is None
      and _meta_1b_buggy_flag.get("fx_check_skip_verified") is True)
check("[1b] passing fx_decision='convert' directly closes the bug - fcf IS converted, "
      "regardless of what self-verifying against the (already-converted) income_df "
      "would have concluded",
      _meta_1b_fixed.get("fx_converted") == "USD->AUD"
      and _meta_1b_fixed.get("fx_check_skip_verified") is not True)

# [1c] fx_decision=None AND income_df_currency_converted=True (the safe
# default for a caller with NO fx_decision available at all) - never
# self-verifies, falls through to "convert_unverified" (still converts -
# the same safe default every pre-TASK-97 caller always had).
with mock.patch.object(fve, "verify_statement_currency",
                        side_effect=AssertionError(
                            "verify_statement_currency() must never be called when "
                            "income_df_currency_converted is True and no fx_decision "
                            "is given")), \
     mock.patch.object(fve, "fx_rate", return_value=(1.5, "live")):
    _, _, _meta_1c = fve.dcf_intrinsic_value(
        "T1C", info=_info_usd_aud, cashflow_df=_cf_raw, income_df=_income_already_converted,
        currency="AUD", income_df_currency_converted=True, **_COMMON,
    )
check("[1c] income_df_currency_converted=True, no fx_decision -> never self-verifies, "
      "defaults to 'convert_unverified' (still converts, flagged unverified)",
      _meta_1c.get("fx_converted") == "USD->AUD" and _meta_1c.get("fx_unverified") is True)

# [1d] regression: fx_decision=None AND income_df_currency_converted=
# False still self-verifies exactly as TASK 97 shipped it (VALE-shaped
# skip, TSM-shaped convert via a genuinely raw income_df).
_vale_income_already_usd = _mk_income_df(500_000_000.0)  # looks like listing-ccy already
_info_vale = {"financialCurrency": "BRL", "currency": "USD",
              "sharesOutstanding": 100_000_000.0, "marketCap": 5_000_000_000.0,
              "totalRevenue": 2_700_000_000.0}  # BRL units
with mock.patch.object(fve, "fx_rate", return_value=(0.185, "live")):
    _, _, _meta_1d_vale = fve.dcf_intrinsic_value(
        "T1D_VALE", info=_info_vale, cashflow_df=_cf_raw, income_df=_vale_income_already_usd,
        currency="USD", **_COMMON,
    )
check("[1d regression] no fx_decision, no income_df_currency_converted claim -> still "
      "self-verifies exactly as before (VALE-shaped ratio near fx rate -> 'skip')",
      _meta_1d_vale.get("fx_check_skip_verified") is True and _meta_1d_vale.get("fx_converted") is None)

# [1e] _already_converted (net_income_financials/ebitda_bridge) takes
# priority over fx_decision - this fcf came FROM income_df itself, so
# its already-converted state is settled regardless of what fx_decision
# says about the (unrelated) cashflow_df.
_ni_income = pd.DataFrame(
    {"2025-12-31": [100.0], "2024-12-31": [95.0], "2023-12-31": [90.0]},
    index=["Net Income"],
)
_ni_info = {"sector": "Financial Services", "industry": "Insurance",
            "financialCurrency": "USD", "currency": "AUD",
            "sharesOutstanding": 100.0, "marketCap": 2_000_000_000.0}
_, _, _meta_1e = fve.dcf_intrinsic_value(
    "T1E", info=_ni_info, cashflow_df=pd.DataFrame(), income_df=_ni_income,
    currency="AUD", income_df_currency_converted=True, fx_decision="convert", **_COMMON,
)
check("[1e] _already_converted (net_income_financials path) wins over fx_decision='convert' - "
      "never multiplies the income_df-sourced fcf a second time",
      _meta_1e.get("fcf_source") == "net_income_financials"
      and _meta_1e.get("fx_converted") is None
      and _meta_1e.get("fx_converted_upstream") == "USD->AUD")


# ======================================================================
# PART 2: path agreement - fairvalue (bundle-based _run_canonical_dcf)
# vs deepdive (resolver_engine.resolve_intrinsic_value with the exact
# shape deep_dive_engine.py's own non-financials-mode branches compute:
# a RAW cashflow_df - deep_dive_engine.py never sources cashflow_df from
# a bundle - plus the bundle's own income_df/income_df_currency_
# converted/fx_decision).
# ======================================================================
print("PART 2: fairvalue vs deepdive path agreement (CSL/VALE/TSM-shaped)")

_YEARS = ["2026-06-30", "2025-06-30", "2024-06-30", "2023-06-30", "2022-06-30"]


def _mk_cf(ocf, capex):
    return pd.DataFrame({y: [ocf, capex] for y in _YEARS},
                         index=["Operating Cash Flow", "Capital Expenditure"])


# --- CSL-shaped: statements genuinely in USD, lists in AUD, decision
# "convert" - bundle's income/cashflow ARE converted (flags has
# "currency_converted", fx_check decision "convert").
_CSL_RAW_OCF, _CSL_RAW_CAPEX = 2_332_000_000.0, -100_000_000.0
_CSL_FX = 1.52
_csl_info = {"financialCurrency": "USD", "currency": "AUD",
             "sharesOutstanding": 452_000_000.0, "marketCap": 452_000_000.0 * 300.0,
             "totalRevenue": 15_797_000_192.0}
_csl_raw_cf = _mk_cf(_CSL_RAW_OCF, _CSL_RAW_CAPEX)
_csl_converted_cf = _mk_cf(_CSL_RAW_OCF * _CSL_FX, _CSL_RAW_CAPEX * _CSL_FX)
_csl_raw_income = _mk_income_df(15_797_000_192.0)  # matches info totalRevenue (USD, raw)
_csl_converted_income = _mk_income_df(15_797_000_192.0 * _CSL_FX)  # converted to AUD

with mock.patch.object(fve, "fx_rate", return_value=(_CSL_FX, "live")):
    # fairvalue: bundle carries the ALREADY-converted income/cashflow,
    # genuinely flagged "currency_converted", fx_check decision "convert".
    _csl_bundle = {
        "info": dict(_csl_info), "cashflow": _csl_converted_cf, "income": _csl_converted_income,
        "meta": {"flags": ["currency_converted"], "fx_check": {"decision": "convert"}},
    }
    _csl_fv = ace._run_canonical_dcf(_csl_bundle, "CSL97C", **_COMMON)

    # deepdive (fixed): the bundle's OWN converted income_df, correctly
    # flagged converted, AND the bundle's own fx_decision reused.
    _csl_dd_fixed, _, _, _csl_dd_fixed_meta = resolver_engine.resolve_intrinsic_value(
        "CSL97C", None, info=dict(_csl_info), cashflow_df=_csl_raw_cf, currency="AUD",
        income_df=_csl_converted_income, income_df_currency_converted=True,
        fx_decision="convert", **_COMMON,
    )

    # deepdive (the EXACT pre-fix regression shape): the SAME already-
    # converted income_df, but income_df_currency_converted WRONGLY
    # False (the missed-flag-check gap) and NO fx_decision at all -
    # self-verifies against the already-converted income_df and lands
    # on the false "skip".
    _csl_dd_buggy, _, _, _csl_dd_buggy_meta = resolver_engine.resolve_intrinsic_value(
        "CSL97C", None, info=dict(_csl_info), cashflow_df=_csl_raw_cf, currency="AUD",
        income_df=_csl_converted_income, income_df_currency_converted=False, **_COMMON,
    )

check("[2a] CSL-shaped: fairvalue (bundle-sourced) and deepdive (fixed, fx_decision "
      "reused) agree EXACTLY", _csl_fv is not None and abs(_csl_fv["value"] - _csl_dd_fixed) < 1e-6)
check("[2b] CSL-shaped regression reproduction: WITHOUT fx_decision, deepdive's own "
      "self-verify against the already-converted income_df reproduces the exact live "
      "bug (false 'skip', FCF left unconverted, IV far below fairvalue's)",
      _csl_dd_buggy_meta.get("fx_converted") is None
      and _csl_dd_buggy < _csl_dd_fixed * 0.9)
print(f"[task97c_2a_csl_agreement] fairvalue={_csl_fv['value']:.4f} == deepdive(fixed)="
      f"{_csl_dd_fixed:.4f}; deepdive(pre-fix regression shape)={_csl_dd_buggy:.4f} "
      f"(the live bug, reproduced and now closed by passing fx_decision) OK")

# --- VALE-shaped: statements already in USD despite fin_ccy BRL -
# decision "skip" - bundle's income/cashflow are left RAW (get_bundle()
# never touches them on "skip").
_VALE_OCF, _VALE_CAPEX = 8_800_000_000.0, -1_500_000_000.0
_vale_info = {"financialCurrency": "BRL", "currency": "USD",
              "sharesOutstanding": 5_000_000_000.0, "marketCap": 5_000_000_000.0 * 15.0,
              "totalRevenue": 1_500_000_000.0}  # BRL units - naturally near the fx ratio to USD stmt revenue
_vale_raw_cf = _mk_cf(_VALE_OCF, _VALE_CAPEX)
_vale_raw_income = _mk_income_df(8_000_000_000.0)  # genuinely already-USD revenue

with mock.patch.object(fve, "fx_rate", return_value=(0.185, "live")):
    _vale_bundle = {
        "info": dict(_vale_info), "cashflow": _vale_raw_cf, "income": _vale_raw_income,
        "meta": {"flags": ["currency_skip_verified"], "fx_check": {"decision": "skip"}},
    }
    _vale_fv = ace._run_canonical_dcf(_vale_bundle, "VALE97C", **_COMMON)

    # deepdive (fixed): income_df_currency_converted missed (flags has
    # "currency_skip_verified", not "currency_converted" - the exact
    # gap deep_dive_engine.py's own flag check has), but fx_decision
    # correctly reused from the bundle's own fx_check.
    _vale_dd_fixed, _, _, _vale_dd_fixed_meta = resolver_engine.resolve_intrinsic_value(
        "VALE97C", None, info=dict(_vale_info), cashflow_df=_vale_raw_cf, currency="USD",
        income_df=_vale_raw_income, income_df_currency_converted=False,
        fx_decision="skip", **_COMMON,
    )

check("[2c] VALE-shaped: fairvalue and deepdive (fx_decision='skip' reused) agree "
      "EXACTLY - fcf stays unconverted on every path",
      _vale_fv is not None and abs(_vale_fv["value"] - _vale_dd_fixed) < 1e-6
      and _vale_dd_fixed_meta.get("fx_converted") is None)
print(f"[task97c_2c_vale_agreement] fairvalue={_vale_fv['value']:.4f} == "
      f"deepdive={_vale_dd_fixed:.4f} - skip respected on both paths OK")

# --- TSM-shaped: statements genuinely in TWD, lists in USD - decision
# "convert" (genuine, non-ambiguous foreign-currency case).
_TSM_OCF, _TSM_CAPEX = 900_000_000_000.0, -400_000_000_000.0
_TSM_FX = 0.031
_tsm_info = {"financialCurrency": "TWD", "currency": "USD",
             "sharesOutstanding": 5_000_000_000.0, "marketCap": 5_000_000_000.0 * 180.0,
             "totalRevenue": 800_000_000_000.0}
_tsm_raw_cf = _mk_cf(_TSM_OCF, _TSM_CAPEX)
_tsm_converted_income = _mk_income_df(800_000_000_000.0 * _TSM_FX)

with mock.patch.object(fve, "fx_rate", return_value=(_TSM_FX, "live")):
    _tsm_bundle = {
        "info": dict(_tsm_info), "cashflow": _mk_cf(_TSM_OCF * _TSM_FX, _TSM_CAPEX * _TSM_FX),
        "income": _tsm_converted_income,
        "meta": {"flags": ["currency_converted"], "fx_check": {"decision": "convert"}},
    }
    _tsm_fv = ace._run_canonical_dcf(_tsm_bundle, "TSM97C", **_COMMON)
    _tsm_dd_fixed, _, _, _tsm_dd_fixed_meta = resolver_engine.resolve_intrinsic_value(
        "TSM97C", None, info=dict(_tsm_info), cashflow_df=_tsm_raw_cf, currency="USD",
        income_df=_tsm_converted_income, income_df_currency_converted=True,
        fx_decision="convert", **_COMMON,
    )
check("[2d] TSM-shaped: fairvalue and deepdive agree EXACTLY - fcf converted exactly "
      "once on both paths",
      _tsm_fv is not None and abs(_tsm_fv["value"] - _tsm_dd_fixed) < 1e-6
      and _tsm_dd_fixed_meta.get("fx_converted") == "TWD->USD")
print(f"[task97c_2d_tsm_agreement] fairvalue={_tsm_fv['value']:.4f} == "
      f"deepdive={_tsm_dd_fixed:.4f} - converted exactly once on both paths OK")


# ======================================================================
# PART 2b (urgent addition, owner-verified 12 Dec): 26 live "[fx_check]
# ... decision=skip" log lines since 10 Dec were audited - only VALE's
# is genuine (statements truly already in listing currency). Every
# other one ran on an ALREADY-CONVERTED statement via the SAME
# mechanism as the CSL.AX regression above, including the NIGHTLY
# scan path itself (not just Deep Dive) - meaning these tickers' own
# nightly MOS/Value Score/Top 200 selection have been WRONG since
# TASK 97 shipped. Each ratio below is the exact one from that live
# audit; the correct decision for every one of them is "convert" (a
# genuine foreign-currency statement), never "skip".
# ======================================================================
print("PART 2b: the 20 live-confirmed mis-'skip'ped tickers - sweep table")

_LIVE_MISSKIPPED = [
    ("EQNR.OL", 8.77), ("YAR.OL", 9.30), ("HAFNI.OL", 8.28), ("WWI.OL", 9.82),
    ("BWO.OL", 8.57), ("MPCC.OL", 10.94), ("PEN.OL", 9.71), ("PLSV.OL", 10.05),
    ("SOFF.OL", 8.06), ("SWON.OL", 10.02), ("TEKNA.OL", 5.95), ("ARCH.OL", 10.88),
    ("BEWI.OL", 10.80), ("BAKKA.OL", 1.48), ("CSL.AX", 1.44), ("JD", 0.14),
    ("TSM", 0.025), ("XRO.AX", 0.69), ("RYM.AX", 0.79), ("6269.T", 146.2),
]

_sweep_table_rows = []
for _ticker, _ratio in _LIVE_MISSKIPPED:
    _info_sweep = {
        "financialCurrency": "FOREIGN", "currency": "LISTING",
        "sharesOutstanding": 1_000_000.0, "marketCap": 1_000_000.0 * 100.0,
        "totalRevenue": 1_000_000_000.0,
    }
    # The income_df a caller ALREADY converted upstream - its own
    # revenue, divided by info["totalRevenue"] (still in
    # financialCurrency), reproduces this ticker's EXACT live ratio.
    # TASK 103 (16 Dec 2026): "+ 0.37" is the fractional remainder a
    # REAL already-converted statement would carry (multiplying by a
    # real, many-decimal fx rate essentially never leaves a round
    # number) - restores this fixture's own premise under verify_
    # statement_currency()'s new near-1-fx fractional-evidence gate,
    # for the handful of these 20 ratios that fall inside it
    # (BAKKA.OL/CSL.AX/XRO.AX/RYM.AX); negligible on `ratio` itself
    # (~1e-10 relative) so every other check here is unaffected.
    _income_already_converted_sweep = _mk_income_df(1_000_000_000.0 * _ratio + 0.37)
    _cf_sweep = _mk_cf(50_000_000.0, -5_000_000.0)

    with mock.patch.object(fve, "fx_rate", return_value=(_ratio, "live")):
        # Buggy reproduction: no fx_decision, income_df_currency_
        # converted wrongly False (the live regression's own shape) -
        # self-verifies against the already-converted income_df.
        _buggy_iv, _, _buggy_meta = fve.dcf_intrinsic_value(
            _ticker, info=_info_sweep, cashflow_df=_cf_sweep,
            income_df=_income_already_converted_sweep,
            currency="LISTING", **_COMMON,
        )
        # Fixed: fx_decision="convert" (what get_bundle()'s OWN raw-
        # statement check - the ONE check that runs before anything is
        # ever converted - would correctly have found for every one of
        # these except VALE, per the owner's own live audit).
        _fixed_iv, _, _fixed_meta = fve.dcf_intrinsic_value(
            _ticker, info=_info_sweep, cashflow_df=_cf_sweep,
            income_df=_income_already_converted_sweep,
            currency="LISTING", fx_decision="convert", **_COMMON,
        )
    check(f"[2b-{_ticker}] buggy self-verify (ratio {_ratio}) wrongly concludes 'skip' - "
          f"the exact live regression shape",
          _buggy_meta.get("fx_converted") is None)
    check(f"[2b-{_ticker}] fixed (fx_decision='convert' reused) correctly converts - "
          f"fcf multiplied by the real fx rate exactly once",
          _fixed_meta.get("fx_converted") == "FOREIGN->LISTING"
          and _fixed_meta.get("fx_rate_used") == round(_ratio, 4))
    _sweep_table_rows.append((_ticker, _ratio, _buggy_iv, _fixed_iv))

print("\n  sweep table: ticker | ratio | buggy IV (pre-fix, wrongly skipped) | "
      "fixed IV (fx_decision reused)")
for _t, _r, _bi, _fi in _sweep_table_rows:
    print(f"    {_t:10s} | {_r:7.3f} | {_bi:14.4f} | {_fi:14.4f}")
print(f"[task97c_2b_live_misskipped_sweep] all {len(_LIVE_MISSKIPPED)} live-confirmed "
      f"tickers (every 'skip' line since 10 Dec except VALE's genuine one) now "
      f"correctly resolve to 'convert' when their caller reuses the bundle's own "
      f"raw-statement fx_decision OK")


# ======================================================================
# PART 3: nightly_scan.analyze_ticker_lite()'s own one-off-check branch
# now threads fx_decision too (source-inspection, same pattern this
# session's own C1 test uses for its "V2 wiring" proof).
# ======================================================================
print("PART 3: wiring proof - every caller now passes fx_decision through")

_ns_src = inspect.getsource(ns.analyze_ticker_lite)
check("nightly_scan.py: the one-off-check branch reads a _fx_decision from a "
      "peek_cached_bundle() read of the fetched bundle",
      "_fx_decision = ((_oneoff_bundle.get(\"meta\")" in _ns_src)
check("nightly_scan.py: resolve_intrinsic_value() is called with fx_decision=_fx_decision",
      "fx_decision=_fx_decision" in _ns_src)
check("nightly_scan.py: reverse_dcf_engine.compute() is ALSO called with fx_decision="
      "_fx_decision (kept consistent with the same row's own Intrinsic Value/MOS)",
      _ns_src.count("fx_decision=_fx_decision") >= 2)

_dd_src = inspect.getsource(deep_dive_engine.analyze)
check("deep_dive_engine.py: resolve_intrinsic_value() is called with fx_decision=_fx_decision",
      "fx_decision=_fx_decision" in _dd_src)
check("deep_dive_engine.py: the financials_income_store branch reads fx_decision "
      "from the store entry itself",
      '_fx_decision = _fin_entry.get("fx_decision")' in _dd_src)
# TASK 97d (12 Dec 2026, Director/owner-directed): the old peek_cached_
# bundle()/get_bundle() two-branch split this check originally counted
# (one occurrence each) was replaced by ONE unconditional get_bundle()
# call - see tests/test_director_task97d_dcf_path_parity.py for the
# fuller wiring/parity proof. Still exactly one occurrence, reading the
# SAME bundle's own fx_check.
check("deep_dive_engine.py: the (now single) bundle branch reads "
      "fx_decision from the bundle's own fx_check",
      _dd_src.count('.get("fx_check") or {}).get("decision")') == 1)

_ace_run_dcf_src = inspect.getsource(ace._run_dcf)
_ace_run_canon_src = inspect.getsource(ace._run_canonical_dcf)
check("auto_compounder_engine._run_dcf(): passes fx_decision from the bundle's own "
      "fx_check to dcf_intrinsic_value()",
      "fx_decision=((bundle.get(\"meta\")" in _ace_run_dcf_src)
check("auto_compounder_engine._run_canonical_dcf(): passes fx_decision from the "
      "bundle's own fx_check to resolve_intrinsic_value()",
      "fx_decision=((bundle.get(\"meta\")" in _ace_run_canon_src)

_fis_src = inspect.getsource(fis._save_direct_fetch)
check("financials_income_store._save_direct_fetch(): records fx_decision alongside "
      "currency_converted in both the skip and convert save() calls",
      _fis_src.count("fx_decision=") == 2)

_fdr_src = inspect.getsource(financials_dry_run.compute_shadow_row)
check("financials_dry_run.compute_shadow_row(): reads fx_decision from the store "
      "entry and passes it through",
      'entry.get("fx_decision")' in _fdr_src and "fx_decision=_fx_decision" in _fdr_src)

_rdcf_sig = inspect.signature(reverse_dcf_engine.compute)
check("reverse_dcf_engine.compute(): now accepts income_df/income_df_currency_"
      "converted/fx_decision as passthrough parameters",
      {"income_df", "income_df_currency_converted", "fx_decision"} <= set(_rdcf_sig.parameters))


# ======================================================================
# PART 4: version bump.
# ======================================================================
print("PART 4: version bump")

check("ENGINE_VERSION >= 62 (bumped from 61 - a real FCF/EPS/PE/Fair Value/MOS "
      "change for any genuinely-foreign-currency ticker whose Deep Dive/nightly-scan "
      "path previously under-converted it)",
      ace.ENGINE_VERSION >= 62)


print(f"\nTASK 97c RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 97c (FX_DECISION REUSE) FIXTURES PASSED")
