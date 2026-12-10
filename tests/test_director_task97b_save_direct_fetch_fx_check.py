"""
TASK 97b (Director-directed, owner-approved, 10 Dec 2026) - apply
fcf_valuation_engine.verify_statement_currency() to financials_income_
store._save_direct_fetch(), the 5th site that used to gate a statement
conversion on bare fin_ccy != listing_ccy alone (same VALE-shaped
double-conversion bug TASK 97 fixed at the other 4 sites -
fundamentals_data.get_bundle(), auto_compounder_engine._run_dcf()/
_run_canonical_dcf()'s manual_fcf blocks, fcf_valuation_engine.
dcf_intrinsic_value()).

Same test pattern as tests/test_director_task97_double_fx_conversion.py:
a VALE-shaped bundle (statements already in listing currency despite a
misleading financialCurrency -> "skip", never convert) and a TSM-shaped
one (statements genuinely in financialCurrency -> "convert", unchanged
from before this task).

Run: python3 tests/test_director_task97b_save_direct_fetch_fx_check.py
"""
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task97b_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import pandas as pd

import fcf_valuation_engine as fve
import financials_income_store as fis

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


def _mk_income_df(revenue, ocf=1000.0):
    """A two-row income-shaped statement - 'Total Revenue' is all
    verify_statement_currency() needs; the second monetary row lets a
    conversion's actual effect be checked."""
    return pd.DataFrame({"2025-12-31": [revenue, ocf]}, index=["Total Revenue", "Net Income"])


# ======================================================================
# PART 1 - VALE-shaped: info["totalRevenue"] is in BRL (financialCurrency)
# but the statement's own "Total Revenue" is ALREADY in USD (listing
# currency) - verify_statement_currency() must decide "skip", and
# _save_direct_fetch() must store the income_df COMPLETELY UNCONVERTED,
# currency_converted=True (it's already correct, not merely unconverted).
# ======================================================================
_VALE_TOTAL_REVENUE_BRL = 200_000_000_000.0
_VALE_FX_BRL_USD = 0.18
_vale_income = _mk_income_df(_VALE_TOTAL_REVENUE_BRL * _VALE_FX_BRL_USD, ocf=8_801_000_000.0)
_vale_bundle = {"info": {
    "financialCurrency": "BRL", "currency": "USD", "totalRevenue": _VALE_TOTAL_REVENUE_BRL,
}}
with mock.patch.object(fve, "fx_rate", return_value=(_VALE_FX_BRL_USD, "live")):
    _vale_result = fis._save_direct_fetch("VALE", _vale_income, _vale_bundle, "yfinance")
    check("[1a] verify_statement_currency() decided 'skip' for this VALE-shaped "
          "fixture (sanity check the fixture itself is VALE-shaped)",
          fve.verify_statement_currency(
              "VALE", _vale_bundle["info"], _vale_income, "BRL", "USD", log=None
          )["decision"] == "skip")
_vale_stored = fis.get("VALE")
check("[1b] the returned frame's own OCF-equivalent row is the REAL, "
      "unconverted $8.8B figure - never multiplied by the BRL->USD rate",
      float(_vale_result.loc["Net Income"].iloc[0]) == 8_801_000_000.0)
check("[1c] the stored entry's income table matches - unconverted",
      float(_vale_stored["income"].loc["Net Income"].iloc[0]) == 8_801_000_000.0)
check("[1d] currency_converted=True (it's already correct, not merely "
      "'not converted') - same semantic TASK 97 uses at the other 4 sites",
      _vale_stored["currency_converted"] is True)
check("[1e] currency recorded as the listing currency (USD)",
      _vale_stored["currency"] == "USD")
check("[1f] source is the plain source string - no '_unconverted' suffix "
      "(that suffix means 'no currency info to decide at all', a "
      "different case from a verified skip)",
      _vale_stored["source"] == "yfinance")


# ======================================================================
# PART 2 - TSM-shaped: statements genuinely in TWD (financialCurrency) -
# converts exactly as before this task (regression).
# ======================================================================
_TSM_REVENUE_TWD = 1_000_000_000.0
_TSM_FX_TWD_USD = 0.031
_TSM_NET_INCOME_TWD = 500_000_000.0
_tsm_income = _mk_income_df(_TSM_REVENUE_TWD, ocf=_TSM_NET_INCOME_TWD)
_tsm_bundle = {"info": {
    "financialCurrency": "TWD", "currency": "USD", "totalRevenue": _TSM_REVENUE_TWD,
}}
with mock.patch.object(fve, "fx_rate", return_value=(_TSM_FX_TWD_USD, "live")):
    _tsm_result = fis._save_direct_fetch("TSM", _tsm_income, _tsm_bundle, "yfinance")
    check("[2a] verify_statement_currency() decided 'convert' for this TSM-shaped "
          "fixture (sanity check)",
          fve.verify_statement_currency(
              "TSM", _tsm_bundle["info"], _tsm_income, "TWD", "USD", log=None
          )["decision"] == "convert")
_tsm_stored = fis.get("TSM")
check("[2b] the returned frame's Net Income was actually converted (TWD * fx)",
      abs(float(_tsm_result.loc["Net Income"].iloc[0]) - _TSM_NET_INCOME_TWD * _TSM_FX_TWD_USD) < 1e-6)
check("[2c] the stored entry agrees - converted",
      abs(float(_tsm_stored["income"].loc["Net Income"].iloc[0])
          - _TSM_NET_INCOME_TWD * _TSM_FX_TWD_USD) < 1e-6)
check("[2d] currency_converted=True, currency=USD",
      _tsm_stored["currency_converted"] is True and _tsm_stored["currency"] == "USD")


# ======================================================================
# PART 3 - fin_ccy == listing_ccy: no currency check even attempted -
# verify_statement_currency() must never be called when there's nothing
# to verify (same-currency statements need no decision at all).
# ======================================================================
_same_ccy_income = _mk_income_df(1_000_000.0, ocf=250_000.0)
_same_ccy_bundle = {"info": {"financialCurrency": "USD", "currency": "USD", "totalRevenue": 1_000_000.0}}
with mock.patch.object(fve, "verify_statement_currency",
                        side_effect=AssertionError("verify_statement_currency() should never be "
                                                    "called when fin_ccy == listing_ccy")):
    _same_result = fis._save_direct_fetch("SAMECCY", _same_ccy_income, _same_ccy_bundle, "yfinance")
_same_stored = fis.get("SAMECCY")
check("[3a] same financial/listing currency -> runs to completion without "
      "ever calling verify_statement_currency()",
      float(_same_result.loc["Net Income"].iloc[0]) == 250_000.0)
check("[3b] stored unconverted (nothing to convert), currency_converted=True",
      _same_stored["currency_converted"] is True
      and float(_same_stored["income"].loc["Net Income"].iloc[0]) == 250_000.0)


# ======================================================================
# PART 4 - no bundle/info at all -> the pre-existing "no currency info to
# decide" fallback (source suffixed "_unconverted", currency_converted=
# False) is completely unaffected by this task (regression).
# ======================================================================
_no_info_income = _mk_income_df(1_000_000.0, ocf=999.0)
_no_info_result = fis._save_direct_fetch("NOINFO", _no_info_income, {}, "yfinance")
_no_info_stored = fis.get("NOINFO")
check("[4a] no bundle/info at all -> stored unconverted with the "
      "'_unconverted' source suffix (unchanged pre-existing fallback)",
      _no_info_stored["source"] == "yfinance_unconverted"
      and _no_info_stored["currency_converted"] is False
      and _no_info_stored["currency"] is None)
check("[4b] the returned frame is the original, untouched income_df",
      float(_no_info_result.loc["Net Income"].iloc[0]) == 999.0)


print(f"\nTASK 97b RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 97b (_save_direct_fetch FX CHECK) FIXTURES PASSED")
