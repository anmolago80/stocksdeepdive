"""
TASK 97 (Director-directed, 10 Dec 2026) - fix the double-currency-
conversion bug that hits EVERY company whose Yahoo statements are
already in the listing currency despite a misleading info[
"financialCurrency"].

ROOT CAUSE (Director-verified, live): Yahoo's own VALE statements are
already USD ("Currency in USD" header, OCF 2025 8,801,000K), but
fundamentals_data.get_bundle() converted ALL FIVE statement DataFrames
whenever info["financialCurrency"] != info["currency"], with NO check
that the statements were actually reported in financialCurrency rather
than already in the listing currency. VALE: OCF $8.8B x BRL->USD
(~0.18) = the site's wrongly-shrunk $1.6B; FCF, EPS, PE, Fair Value all
shrank ~5x the same way. TSM is the OPPOSITE, correct case - its
statements really are in TWD, so they genuinely need converting.

FIX: one shared helper, fcf_valuation_engine.verify_statement_
currency(ticker, info, income_df, fin_ccy, listing_ccy) - see that
function's own docstring for the exact ratio-based decision logic
(convert / skip / convert_unverified / convert_ambiguous) and the
"[fx_check]" log line. Called from every site that used to gate a
conversion purely on fin_ccy != listing_ccy:
  1. fundamentals_data.get_bundle() - the statement-DataFrame gate.
     "skip" -> none of income/balance/cashflow/income_q/cashflow_q are
     converted; flags gets "currency_skip_verified" instead of
     "currency_converted". BUNDLE_VERSION 11 -> 12 (every disk-cached
     bundle refetches under the new gate).
  2. auto_compounder_engine._run_dcf()/_run_canonical_dcf()'s own
     manual_fcf conversion blocks - reuse the SAME decision get_
     bundle() already made for this ticker (bundle["meta"]["fx_check"]
     ["decision"]) rather than recomputing from bundle["income"], which
     may already be converted (or deliberately left unconverted) -
     recomputing against that would compare it to info["totalRevenue"]
     on the wrong basis. Absent fx_check (old cached bundle, or
     fin_ccy == listing_ccy) defaults to "convert", i.e. unchanged
     pre-TASK-97 behaviour.
  3. fcf_valuation_engine.dcf_intrinsic_value()'s own internal
     conversion block - calls verify_statement_currency() directly
     against its own income_df parameter (the only option for a direct
     caller like deep_dive_engine.py that has no "bundle" at all).
  4. auto_compounder_engine._dcf_info_with_verified_currency_override()
     now also treats the "currency_skip_verified" flag the same way it
     already treats "currency_converted" - both mean "cashflow_df/
     income_df need no further fx handling downstream", just reached
     for opposite reasons (one WAS converted, one correctly wasn't).
ENGINE_VERSION 59 -> 60 (a real OCF/FCF/EPS/PE/Fair Value change for
every affected ticker).

Covers:
  PART 1: verify_statement_currency() decision logic - VALE-shaped
          (statements already USD, fin_ccy BRL) -> "skip"; TSM-shaped
          (statements genuinely TWD) -> "convert"; info["totalRevenue"]
          missing -> "convert_unverified"; a ratio that matches neither
          band -> "convert_ambiguous"; the "[fx_check]" log line names
          every field plus the decision.
  PART 2: fundamentals_data.get_bundle() integration - VALE-shaped:
          none of the 5 statement DataFrames are converted, flags has
          "currency_skip_verified" (not "currency_converted"/
          "currency_conversion_partial"), bundle["meta"]["fx_check"]
          ["decision"] == "skip", OCF stays the real $8.8B. TSM-shaped:
          converts exactly as before ("currency_converted" flag,
          values actually multiplied by the fx rate).
  PART 3: _dcf_info_with_verified_currency_override() treats
          "currency_skip_verified" the same as "currency_converted".
  PART 4: auto_compounder_engine._run_dcf()/_run_canonical_dcf()'s
          manual_fcf blocks - a bundle whose fx_check says "skip" never
          converts manual_fcf either (the DCF/FCF path never converts
          a skipped bundle); a bundle with no fx_check recorded
          defaults to "convert" (regression - unchanged pre-TASK-97
          behaviour for an old disk-cached bundle).
  PART 5: fcf_valuation_engine.dcf_intrinsic_value()'s own internal
          block, called directly (no bundle) - VALE-shaped income_df
          gives the IDENTICAL intrinsic value as a same-currency
          control run (proving fcf was never multiplied); TSM-shaped
          income_df gives the IDENTICAL value as a control run where
          the fx multiplication was done by hand (proving it WAS
          converted, exactly once).
  PART 6: BUNDLE_VERSION >= 12, ENGINE_VERSION >= 60.

Run: python3 tests/test_director_task97_double_fx_conversion.py
"""
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task97_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import pandas as pd

import auto_compounder_engine as ace
import fcf_valuation_engine as fve
import fundamentals_data as fd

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
    """A one-column income statement with just a 'Total Revenue' row -
    all verify_statement_currency() needs from it."""
    return pd.DataFrame({"2025-12-31": [revenue]}, index=["Total Revenue"])


# ======================================================================
# PART 1: verify_statement_currency() decision logic
# ======================================================================
print("PART 1: verify_statement_currency() decision logic")

# VALE-shaped: info["totalRevenue"] is in BRL (financialCurrency), but
# the statement's own "Total Revenue" is ALREADY in USD (listing
# currency) - its ratio to the BRL totalRevenue lands on the fx rate
# itself, not on 1.0.
_VALE_INFO_TOTAL_REVENUE_BRL = 200_000_000_000.0
_VALE_FX_BRL_USD = 0.18
_vale_income = _mk_income_df(_VALE_INFO_TOTAL_REVENUE_BRL * _VALE_FX_BRL_USD)
with mock.patch.object(fve, "fx_rate", return_value=(_VALE_FX_BRL_USD, "live")):
    _vale_check = fve.verify_statement_currency(
        "VALE", {"totalRevenue": _VALE_INFO_TOTAL_REVENUE_BRL}, _vale_income, "BRL", "USD"
    )
check("VALE-shaped: decision is 'skip' (statements already in listing currency)",
      _vale_check["decision"] == "skip")
check("VALE-shaped: ratio matches the fx rate, not 1.0",
      abs(_vale_check["ratio"] - _VALE_FX_BRL_USD) < 1e-9)

# TSM-shaped: statement revenue genuinely matches info["totalRevenue"]
# (both in TWD, financialCurrency) - ratio ~1.0 -> "convert".
_tsm_income = _mk_income_df(1_000_000_000.0)
with mock.patch.object(fve, "fx_rate", return_value=(0.031, "live")):
    _tsm_check = fve.verify_statement_currency(
        "TSM", {"totalRevenue": 1_000_000_000.0}, _tsm_income, "TWD", "USD"
    )
check("TSM-shaped: decision is 'convert' (statements genuinely in financialCurrency)",
      _tsm_check["decision"] == "convert")
check("TSM-shaped: ratio is ~1.0", abs(_tsm_check["ratio"] - 1.0) < 1e-9)

# info["totalRevenue"] missing entirely -> no evidence -> "convert_unverified".
with mock.patch.object(fve, "fx_rate", return_value=(0.18, "live")):
    _unverified_check = fve.verify_statement_currency(
        "NOREV", {}, _mk_income_df(500_000.0), "BRL", "USD"
    )
check("info['totalRevenue'] missing -> decision is 'convert_unverified'",
      _unverified_check["decision"] == "convert_unverified")
check("info['totalRevenue'] missing -> ratio is None (nothing to divide)",
      _unverified_check["ratio"] is None)

# A ratio that matches NEITHER the ~1.0 band NOR the fx-rate band ->
# "convert_ambiguous" (figures marked estimated, still converts).
with mock.patch.object(fve, "fx_rate", return_value=(0.18, "live")):
    _ambiguous_check = fve.verify_statement_currency(
        "AMBIG", {"totalRevenue": 1_000_000.0}, _mk_income_df(500_000.0), "BRL", "USD"
    )
check("ratio (0.5) matching neither the convert nor skip band -> 'convert_ambiguous'",
      _ambiguous_check["decision"] == "convert_ambiguous")

# "Never skip conversion without evidence" - missing income_df (no stmt
# revenue at all) must NEVER return "skip".
with mock.patch.object(fve, "fx_rate", return_value=(0.18, "live")):
    _no_income_check = fve.verify_statement_currency(
        "NOINCOME", {"totalRevenue": 1_000_000.0}, None, "BRL", "USD"
    )
check("no income_df at all -> 'convert_unverified', NEVER 'skip' without evidence",
      _no_income_check["decision"] == "convert_unverified")

# The [fx_check] log line names every field plus the decision.
_logged = []
with mock.patch.object(fve, "fx_rate", return_value=(_VALE_FX_BRL_USD, "live")):
    fve.verify_statement_currency(
        "VALE", {"totalRevenue": _VALE_INFO_TOTAL_REVENUE_BRL}, _vale_income, "BRL", "USD",
        log=_logged.append,
    )
check("[fx_check] log line is emitted, starts with the ticker",
      len(_logged) == 1 and _logged[0].startswith("[fx_check] VALE "))
for _field in ("fin_ccy=BRL", "list_ccy=USD", "info_totalRevenue=", "stmt_revenue=",
               "ratio=", "decision="):
    check(f"[fx_check] line contains '{_field}'", _field in _logged[0])
print("[task97_part1_decision_logic] verify_statement_currency() correctly distinguishes "
      "VALE-shaped (skip), TSM-shaped (convert), missing-evidence (convert_unverified) and "
      "ambiguous (convert_ambiguous) cases, and never skips without evidence OK")


# ======================================================================
# PART 2: fundamentals_data.get_bundle() integration
# ======================================================================
print("PART 2: fundamentals_data.get_bundle() integration")

_VALE_OCF_USD = 8_801_000_000.0  # the real, reported, already-USD OCF
_vale_fd_info = {
    "currency": "USD", "financialCurrency": "BRL",
    "totalRevenue": _VALE_INFO_TOTAL_REVENUE_BRL,
    "currentPrice": 10.0, "regularMarketPrice": 10.0,
    "sharesOutstanding": 5_000_000_000.0, "marketCap": 50_000_000_000.0,
}
_vale_fd_income = _mk_income_df(_VALE_INFO_TOTAL_REVENUE_BRL * _VALE_FX_BRL_USD)
_vale_fd_cashflow = pd.DataFrame({"2025-12-31": [_VALE_OCF_USD]}, index=["Operating Cash Flow"])
_vale_fd_balance = pd.DataFrame({"2025-12-31": [1.0]}, index=["Total Stockholders Equity"])


class _VALEFakeTicker:
    def __init__(self, *_a, **_k):
        self.info = dict(_vale_fd_info)
        self.income_stmt = _vale_fd_income
        self.balance_sheet = _vale_fd_balance
        self.cashflow = _vale_fd_cashflow
        self.quarterly_income_stmt = pd.DataFrame()
        self.quarterly_cashflow = pd.DataFrame()
        self.dividends = pd.Series(dtype=float)

    @property
    def fast_info(self):
        raise AttributeError

    def history(self, *a, **k):
        return pd.DataFrame()


with mock.patch.object(fd, "yf") as _myf, \
     mock.patch.object(fd.fcf_valuation_engine, "fx_rate", return_value=(_VALE_FX_BRL_USD, "live")):
    _myf.Ticker.side_effect = _VALEFakeTicker
    _vale_bundle = fd.get_bundle("VALETEST", force_refresh=True)

check("VALE-shaped get_bundle(): flags has 'currency_skip_verified'",
      "currency_skip_verified" in _vale_bundle["meta"]["flags"])
check("VALE-shaped get_bundle(): flags does NOT have 'currency_converted'",
      "currency_converted" not in _vale_bundle["meta"]["flags"])
check("VALE-shaped get_bundle(): flags does NOT have 'currency_conversion_partial'",
      "currency_conversion_partial" not in _vale_bundle["meta"]["flags"])
check("VALE-shaped get_bundle(): bundle meta fx_check decision is 'skip'",
      _vale_bundle["meta"]["fx_check"]["decision"] == "skip")
_vale_bundle_ocf = float(_vale_bundle["cashflow"].loc["Operating Cash Flow"].iloc[0])
check(f"VALE-shaped get_bundle(): OCF stays the real ${_VALE_OCF_USD/1e9:.3f}B, "
      f"NOT shrunk ~5x by a wrongful BRL->USD conversion (got ${_vale_bundle_ocf/1e9:.3f}B)",
      abs(_vale_bundle_ocf - _VALE_OCF_USD) < 1.0)
print(f"[task97_part2a_vale_skip] VALE-shaped bundle correctly SKIPS conversion - OCF "
      f"stays ${_vale_bundle_ocf/1e9:.3f}B, matching the real reported figure, instead of "
      f"being wrongly shrunk to ~${_vale_bundle_ocf * _VALE_FX_BRL_USD / 1e9:.3f}B OK")

# TSM-shaped: statements genuinely in TWD - must still convert exactly
# as before this task.
_TSM_REVENUE_TWD = 1_000_000_000.0
_TSM_FX_TWD_USD = 0.031
_tsm_fd_info = {
    "currency": "USD", "financialCurrency": "TWD",
    "totalRevenue": _TSM_REVENUE_TWD,
    "currentPrice": 180.0, "regularMarketPrice": 180.0,
    "sharesOutstanding": 5_000_000_000.0, "marketCap": 900_000_000_000.0,
}
_tsm_fd_income = _mk_income_df(_TSM_REVENUE_TWD)
_TSM_OCF_TWD = 500_000_000.0
_tsm_fd_cashflow = pd.DataFrame({"2025-12-31": [_TSM_OCF_TWD]}, index=["Operating Cash Flow"])
_tsm_fd_balance = pd.DataFrame({"2025-12-31": [1.0]}, index=["Total Stockholders Equity"])


class _TSMFakeTicker:
    def __init__(self, *_a, **_k):
        self.info = dict(_tsm_fd_info)
        self.income_stmt = _tsm_fd_income
        self.balance_sheet = _tsm_fd_balance
        self.cashflow = _tsm_fd_cashflow
        self.quarterly_income_stmt = pd.DataFrame()
        self.quarterly_cashflow = pd.DataFrame()
        self.dividends = pd.Series(dtype=float)

    @property
    def fast_info(self):
        raise AttributeError

    def history(self, *a, **k):
        return pd.DataFrame()


with mock.patch.object(fd, "yf") as _myf2, \
     mock.patch.object(fd.fcf_valuation_engine, "fx_rate", return_value=(_TSM_FX_TWD_USD, "live")), \
     mock.patch.object(fd.currency_risk_engine, "historical_fx_rate", return_value=(_TSM_FX_TWD_USD, "historical")):
    _myf2.Ticker.side_effect = _TSMFakeTicker
    _tsm_bundle = fd.get_bundle("TSMTEST", force_refresh=True)

check("TSM-shaped get_bundle(): flags has 'currency_converted' (unchanged behaviour)",
      "currency_converted" in _tsm_bundle["meta"]["flags"])
check("TSM-shaped get_bundle(): bundle meta fx_check decision is 'convert'",
      _tsm_bundle["meta"]["fx_check"]["decision"] == "convert")
_tsm_bundle_ocf = float(_tsm_bundle["cashflow"].loc["Operating Cash Flow"].iloc[0])
_expected_tsm_ocf_usd = _TSM_OCF_TWD * _TSM_FX_TWD_USD
check(f"TSM-shaped get_bundle(): OCF IS converted TWD->USD (got ${_tsm_bundle_ocf:,.0f}, "
      f"expected ${_expected_tsm_ocf_usd:,.0f})",
      abs(_tsm_bundle_ocf - _expected_tsm_ocf_usd) < 1.0)
print("[task97_part2b_tsm_convert] TSM-shaped bundle still converts exactly as before "
      "this task - genuinely-foreign-currency statements are unaffected by the fix OK")

# Missing totalRevenue -> still converts, but flagged fx_unverified.
_unver_fd_info = dict(_tsm_fd_info)
del _unver_fd_info["totalRevenue"]


class _UnverFakeTicker(_TSMFakeTicker):
    def __init__(self, *_a, **_k):
        super().__init__(*_a, **_k)
        self.info = dict(_unver_fd_info)


with mock.patch.object(fd, "yf") as _myf3, \
     mock.patch.object(fd.fcf_valuation_engine, "fx_rate", return_value=(_TSM_FX_TWD_USD, "live")), \
     mock.patch.object(fd.currency_risk_engine, "historical_fx_rate", return_value=(_TSM_FX_TWD_USD, "historical")):
    _myf3.Ticker.side_effect = _UnverFakeTicker
    _unver_bundle = fd.get_bundle("UNVERTEST", force_refresh=True)
check("missing totalRevenue get_bundle(): still converts ('currency_converted')",
      "currency_converted" in _unver_bundle["meta"]["flags"])
check("missing totalRevenue get_bundle(): flagged 'fx_unverified'",
      "fx_unverified" in _unver_bundle["meta"]["flags"])
print("[task97_part2c_unverified] a bundle with no info['totalRevenue'] still converts "
      "exactly as before this task, just discloses the decision was never actually "
      "verified against real data OK")


# ======================================================================
# PART 3: _dcf_info_with_verified_currency_override()
# ======================================================================
print("PART 3: _dcf_info_with_verified_currency_override()")

_skip_bundle = {
    "info": {"financialCurrency": "BRL", "currency": "USD"},
    "meta": {"flags": ["currency_skip_verified"]},
}
_skip_dcf_info, _skip_converted_flag = ace._dcf_info_with_verified_currency_override(
    _skip_bundle, "USD"
)
check("'currency_skip_verified' flag -> financialCurrency overridden to listing currency "
      "(same treatment as 'currency_converted')",
      _skip_dcf_info.get("financialCurrency") == "USD")
check("'currency_skip_verified' flag -> income_df_currency_converted is True",
      _skip_converted_flag is True)
print("[task97_part3_override_treats_skip_like_converted] _dcf_info_with_verified_"
      "currency_override() correctly treats 'currency_skip_verified' the same way as "
      "'currency_converted' - both mean no further fx handling is needed downstream OK")


# ======================================================================
# PART 4: auto_compounder_engine._run_dcf()/_run_canonical_dcf() manual_fcf
# ======================================================================
print("PART 4: _run_dcf()/_run_canonical_dcf() manual_fcf blocks never convert a skipped bundle")

_MANUAL_FCF_RAW = 200_000.0
_FX_RATE_FOR_B27 = 1.5


def _run_dcf_capture(bundle, manual_fcf):
    captured = {}

    def _fake_dcf(*args, **kwargs):
        captured["manual_fcf"] = kwargs.get("manual_fcf")
        return (999.0, 0.05, {"perpetual_rate_used": 0.02, "discount_rate_used": 0.1})

    with mock.patch.object(ace, "_whole_company_shares", return_value=(1_000_000.0, False)), \
         mock.patch.object(fve, "dcf_intrinsic_value", side_effect=_fake_dcf), \
         mock.patch.object(fve, "fx_rate", return_value=(_FX_RATE_FOR_B27, "live")):
        ace._run_dcf(bundle, "TASK97SKIP.AX", manual_fcf=manual_fcf)
    return captured


def _run_canonical_dcf_capture(bundle, manual_fcf):
    captured = {}

    def _fake_resolve(*args, **kwargs):
        captured["manual_fcf"] = kwargs.get("manual_fcf")
        return None

    with mock.patch.object(ace, "_whole_company_shares", return_value=(1_000_000.0, False)), \
         mock.patch("resolver_engine.resolve_intrinsic_value", side_effect=_fake_resolve), \
         mock.patch.object(fve, "fx_rate", return_value=(_FX_RATE_FOR_B27, "live")):
        ace._run_canonical_dcf(bundle, "TASK97SKIP.AX", manual_fcf=manual_fcf)
    return captured


_SKIP_BUNDLE_FOR_DCF = {
    "info": {"currency": "AUD", "financialCurrency": "USD", "sharesOutstanding": 1_000_000.0},
    "cashflow": object(),
    "income": object(),
    "meta": {"flags": ["currency_skip_verified"], "fx_check": {"decision": "skip"}},
}
_captured_skip = _run_dcf_capture(_SKIP_BUNDLE_FOR_DCF, _MANUAL_FCF_RAW)
check("_run_dcf(): bundle fx_check decision 'skip' -> manual_fcf is NEVER converted "
      "(stays the raw, unconverted figure)",
      _captured_skip["manual_fcf"] == _MANUAL_FCF_RAW)
print("[task97_part4a_run_dcf_never_converts_skip] _run_dcf()'s manual_fcf block respects "
      "the SAME verified decision get_bundle() already made - a skipped bundle's manual "
      "override is never converted either OK")

_captured_skip_canon = _run_canonical_dcf_capture(_SKIP_BUNDLE_FOR_DCF, _MANUAL_FCF_RAW)
check("_run_canonical_dcf(): bundle fx_check decision 'skip' -> manual_fcf is NEVER converted",
      _captured_skip_canon["manual_fcf"] == _MANUAL_FCF_RAW)
print("[task97_part4b_run_canonical_dcf_never_converts_skip] same fix applied to "
      "_run_canonical_dcf()'s own manual_fcf block OK")

# Regression: a bundle with NO fx_check recorded at all (old disk-cached
# bundle, predating this task) still converts exactly as before.
_NO_FX_CHECK_BUNDLE = {
    "info": {"currency": "AUD", "financialCurrency": "USD", "sharesOutstanding": 1_000_000.0},
    "cashflow": object(),
    "income": object(),
    "meta": {"flags": ["currency_converted"]},  # no "fx_check" key at all
}
_captured_no_fx_check = _run_dcf_capture(_NO_FX_CHECK_BUNDLE, _MANUAL_FCF_RAW)
check("_run_dcf(): a bundle with no recorded fx_check (old cached bundle) still converts "
      "manual_fcf exactly as before this task (default 'convert')",
      _captured_no_fx_check["manual_fcf"] == _MANUAL_FCF_RAW * _FX_RATE_FOR_B27)
print("[task97_part4c_regression_old_cached_bundle] a bundle predating this task's "
      "fx_check field keeps the exact pre-TASK-97 convert behaviour - no regression for "
      "stale disk-cached bundles OK")


# ======================================================================
# PART 5: fcf_valuation_engine.dcf_intrinsic_value()'s own internal block
# ======================================================================
print("PART 5: dcf_intrinsic_value()'s own internal conversion block")

_COMMON_DCF = dict(discount_rate=0.10, perpetual_rate=0.02, growth_rate=0.05)

# VALE-shaped: called DIRECTLY (no bundle at all, like deep_dive_engine.py
# would), with the raw income_df - must detect "skip" itself and leave
# manual_fcf completely unconverted.
_vale_info_direct = {
    "sharesOutstanding": 5_000_000_000.0, "currency": "USD",
    "financialCurrency": "BRL", "totalRevenue": _VALE_INFO_TOTAL_REVENUE_BRL,
    "currentPrice": 10.0,
}
with mock.patch.object(fve, "fx_rate", return_value=(_VALE_FX_BRL_USD, "live")):
    _iv_vale_skip, _, _meta_vale_skip = fve.dcf_intrinsic_value(
        "VALEDIRECT", info=_vale_info_direct, cashflow_df=None, income_df=_vale_income,
        currency="USD", manual_fcf=_VALE_OCF_USD, **_COMMON_DCF,
    )
# Control: same-currency run (nothing to ever convert) with the same
# manual_fcf - must give the EXACT SAME intrinsic value if "skip" truly
# never multiplied fcf by anything.
_vale_info_control = dict(_vale_info_direct)
_vale_info_control["financialCurrency"] = "USD"
_iv_vale_control, _, _ = fve.dcf_intrinsic_value(
    "VALECONTROL", info=_vale_info_control, cashflow_df=None, income_df=_vale_income,
    currency="USD", manual_fcf=_VALE_OCF_USD, **_COMMON_DCF,
)
check("VALE-shaped dcf_intrinsic_value(): meta flags the skip (fx_check_skip_verified)",
      _meta_vale_skip.get("fx_check_skip_verified") is True)
check("VALE-shaped dcf_intrinsic_value(): meta has fx_converted_upstream, NOT fx_converted",
      _meta_vale_skip.get("fx_converted") is None
      and _meta_vale_skip.get("fx_converted_upstream") == "BRL->USD")
check("VALE-shaped dcf_intrinsic_value(): intrinsic value IDENTICAL to the same-currency "
      "control run - fcf was never multiplied by the BRL->USD rate",
      _iv_vale_skip == _iv_vale_control)
print(f"[task97_part5a_dcf_skip_never_converts] dcf_intrinsic_value() called directly "
      f"(VALE-shaped, no bundle) correctly skips conversion - IV={_iv_vale_skip:.4f}, "
      f"identical to the same-currency control OK")

# TSM-shaped: called directly, must still convert exactly as before -
# compare against a control run where the multiplication was done by hand.
_TSM_MANUAL_FCF_TWD = 100_000_000.0
_tsm_info_direct = {
    "sharesOutstanding": 5_000_000_000.0, "currency": "USD",
    "financialCurrency": "TWD", "totalRevenue": _TSM_REVENUE_TWD,
    "currentPrice": 180.0,
}
with mock.patch.object(fve, "fx_rate", return_value=(_TSM_FX_TWD_USD, "live")):
    _iv_tsm_convert, _, _meta_tsm_convert = fve.dcf_intrinsic_value(
        "TSMDIRECT", info=_tsm_info_direct, cashflow_df=None, income_df=_tsm_income,
        currency="USD", manual_fcf=_TSM_MANUAL_FCF_TWD, **_COMMON_DCF,
    )
_tsm_info_control = dict(_tsm_info_direct)
_tsm_info_control["financialCurrency"] = "USD"
_iv_tsm_control, _, _ = fve.dcf_intrinsic_value(
    "TSMCONTROL", info=_tsm_info_control, cashflow_df=None, income_df=_tsm_income,
    currency="USD", manual_fcf=_TSM_MANUAL_FCF_TWD * _TSM_FX_TWD_USD, **_COMMON_DCF,
)
check("TSM-shaped dcf_intrinsic_value(): meta has fx_converted (genuinely converted)",
      _meta_tsm_convert.get("fx_converted") == "TWD->USD")
check("TSM-shaped dcf_intrinsic_value(): IV matches the hand-converted control run - "
      "fcf WAS converted, exactly once",
      abs(_iv_tsm_convert - _iv_tsm_control) < 1e-6)
print(f"[task97_part5b_dcf_convert_unchanged] dcf_intrinsic_value() called directly "
      f"(TSM-shaped) still converts exactly as before this task - IV={_iv_tsm_convert:.4f} "
      f"matches the hand-converted control OK")

# A caller that never passes income_df at all (every pre-TASK-97 caller)
# still converts exactly as before - "convert_unverified" is a no-op on
# behaviour, purely informational.
with mock.patch.object(fve, "fx_rate", return_value=(_TSM_FX_TWD_USD, "live")):
    _iv_no_income, _, _meta_no_income = fve.dcf_intrinsic_value(
        "NOINCOMEDIRECT", info=_tsm_info_direct, cashflow_df=None, income_df=None,
        currency="USD", manual_fcf=_TSM_MANUAL_FCF_TWD, **_COMMON_DCF,
    )
check("no income_df passed at all: still converts (fx_converted set) - unchanged "
      "pre-TASK-97 behaviour for every existing caller that never passes income_df",
      _meta_no_income.get("fx_converted") == "TWD->USD")
check("no income_df passed at all: value matches the hand-converted control exactly",
      abs(_iv_no_income - _iv_tsm_control) < 1e-6)
print("[task97_part5c_no_income_df_unaffected] a caller passing no income_df at all "
      "(every pre-TASK-97 caller) keeps converting exactly as before - this fix is "
      "purely additive for them OK")


# ======================================================================
# PART 6: version bumps
# ======================================================================
print("PART 6: version bumps")

check("BUNDLE_VERSION >= 12 (bumped from 11 so every disk-cached bundle refetches "
      "under the new verify_statement_currency() gate)",
      fd.BUNDLE_VERSION >= 12)
check("ENGINE_VERSION >= 60 (bumped from 59 - a real OCF/FCF/EPS/PE/Fair Value "
      "change for every affected ticker)",
      ace.ENGINE_VERSION >= 60)


print(f"\n{passed} passed, {failed} failed")
sys.exit(0 if failed == 0 else 1)
