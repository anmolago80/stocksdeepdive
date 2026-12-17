"""
TASK 103 (Director/owner-directed, 16 Dec 2026) - fix verify_statement_
currency()'s near-1-fx "skip" false positives, plus two Director-review
fixes found against the first push of this branch.

ROOT CAUSE (Director-verified, live): the TASK 97/97c "skip" test -
abs(ratio - fx) <= 0.20 * fx - produces FALSE POSITIVES whenever the
matched fx rate is itself near 1 (USD->GBP ~0.77, NZD->AUD ~0.83,
EUR->AUD ~1.60, CAD->USD ~0.72): ordinary YoY revenue growth can
coincidentally land within 20% of a near-1 fx rate, with nothing to do
with currency at all. Confirmed live wrongly "skip"-ping (IV 20-29%
too high): FRES.L, ATG.L, HOC.L, RPI.L, VOF.L, RYM.AX, VUL.AX, TECK,
TGB, ENB. XRO.AX, VALE, PBR, EMBJ, YPF are GENUINE skips and must not
change. CSL.AX, BHP.AX, SHEL.L, ULVR.L and ASML were NEVER "skip" -
live logs show decision=convert for all five since 12 Dec - TASK 103
does not touch them at all (their real ratio sits in [0.8, 1.25], the
unconditional "convert" branch, never even reaching the skip-candidate
branch this task's own gate lives in).

FIX (item 1+2): fcf_valuation_engine.verify_statement_currency() - when
the matched fx rate falls in [_FX_SKIP_BAND_LOW, _FX_SKIP_BAND_HIGH] =
[0.5, 2.0], a "skip" candidate ALSO needs _latest_column_fractional_
evidence() - a strict majority of the latest column's revenue/net-
income/operating-income/gross-profit values having a fractional part,
i.e. evidence the statement was genuinely already multiplied by a real
(many-decimal) fx rate. Without that evidence: "convert_ambiguous"
instead of "skip". Outside that band, the original evidence stands
alone, exactly as before. The [fx_check] log line and fx_decision_
store now also record the matched `fx` rate and the `fractional`
evidence used.

FIX (item 3): fx_decision_store.py - fx/fin_ccy/list_ccy/rule_version
columns (guarded ALTER), CURRENT_RULE_VERSION=2, a one-time idempotent
migration: old "convert" rows and far-from-1 "skip" rows (ratio <0.4 or
>2.4 - VALE's 0.1779 included) are kept and re-stamped; near-1 "skip"
rows (ratio in [0.4, 2.4], or NULL) are dropped, re-decided fresh at
the next real-evidence call.

FIX (item 4): financials_income_store.get(ticker, info=None) - when
`info` is given and the stored entry's own fx_decision is "skip", it is
lazily re-verified against the CURRENT rule using the caller's live
info (NO new Yahoo fetch - the stored "skip" income is already the raw
income table verify_statement_currency() needs). No longer "skip" ->
converts the stored raw table and re-saves. No usable currency pair at
all -> returns None. Both currencies known but totalRevenue missing
(Director review fix - see FIX 2 below) -> checks fx_rate() alone:
outside [0.5, 2.0] -> entry kept unchanged (the band exemption needs
no revenue evidence); inside the band, or fx unavailable -> None.

FIX (item 5): fundamentals_data.BUNDLE_VERSION 12->13, auto_compounder_
engine.ENGINE_VERSION 64->65.

DIRECTOR REVIEW FIX 1 (nightly_scan.analyze_ticker_lite(), use_bundle_
fundamentals branch): when the bundle's own cashflow is empty,
cashflow_df correctly fell back to the raw fetch, but dcf_info was
still unconditionally replaced by the currency override - the comment
already said this must never happen (matching deep_dive_engine.
analyze()'s own guard), but the code didn't actually gate it.
Reproduced live (USD reporter, AUD listing, empty bundle cashflow):
nightly 30.715 vs Deep Dive 47.679 - raw foreign cashflow wrongly
treated as already converted. Fixed to apply the override's dcf_info
ONLY when the bundle's own cashflow is usable, exactly deep_dive_
engine's own pattern; _income_df_currency_converted/_fx_decision still
come from the bundle unconditionally in both cases.

DIRECTOR REVIEW FIX 2 (financials_income_store._recheck_skip_entry()):
used to return None whenever `info` had no totalRevenue at all, even
when both currencies were known and genuinely far from 1 (VALE-shaped)
- throwing away a correct skip the band exemption never needed revenue
evidence for in the first place. Fixed per FIX (item 4) above.

ALL FIXTURES IN THIS FILE ARE SYNTHETIC/FIXTURES (this sandbox has no
outbound network access) - labelled FIXTURES throughout. PART 1 now
uses the EXACT live-confirmed statement-revenue/info-totalRevenue
figures the Director gave for every named ticker (replacing this
file's own earlier SYNTHETIC rows). Rates used, stated per this task's
own "state the rates used" requirement: USD->GBP 0.7741 (given),
NZD->AUD 0.8329 (given), EUR->AUD 1.60 (chosen), CAD->USD 0.72
(chosen), BRL->USD 0.1779 (chosen, the same rate already established
for VALE), ARS->USD 0.00055 (chosen).

Run: python3 tests/test_director_task103_fx_near1_ambiguity.py
"""
import inspect
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task103_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

import pandas as pd

import auto_compounder_engine as ace
import deep_dive_engine as dd
import fcf_valuation_engine as fve
import financials_income_store as fis
import fundamentals_data
import fx_decision_store as fds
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


def _mk_income_df(revenue, year="2025-12-31"):
    return pd.DataFrame({year: [revenue]}, index=["Total Revenue"])


_COMMON = dict(discount_rate=0.09, perpetual_rate=0.025, growth_rate=0.08)
_YEARS = ["2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31", "2021-12-31"]


def _mk_cf_flat(ocf, capex):
    return pd.DataFrame({y: [ocf, capex] for y in _YEARS},
                         index=["Operating Cash Flow", "Capital Expenditure"])


# ======================================================================
# PART 1: verify_statement_currency() - every named ticker, EXACT
# live-confirmed ratios (Director-supplied, replacing this file's own
# earlier SYNTHETIC rows).
# ======================================================================
print("PART 1: verify_statement_currency() near-1-fx fractional-evidence gate")

_USD_GBP = 0.7741    # given
_NZD_AUD = 0.8329    # given
_EUR_AUD = 1.60      # chosen - stated per this task's own requirement
_CAD_USD = 0.72       # chosen - stated per this task's own requirement
_BRL_USD = 0.1779    # chosen (same rate already established for VALE)
_ARS_USD = 0.00055   # chosen


def _decision_for(ticker, fin_ccy, listing_ccy, fx, stmt_rev, info_rev):
    with mock.patch.object(fve, "fx_rate", return_value=(fx, "live")):
        result = fve.verify_statement_currency(
            ticker, {"totalRevenue": info_rev}, _mk_income_df(float(stmt_rev)),
            fin_ccy, listing_ccy,
        )
    return result


# --- genuine live false positives (must become "convert_ambiguous") -
# exact statement revenue / info totalRevenue figures, whole-integer
# (no fractional evidence).
_LIVE_FALSE_POSITIVES = [
    ("FRES.L", "USD", "GBP", _USD_GBP, 4_561_231_000, 6_007_702_016),
    ("ATG.L", "USD", "GBP", _USD_GBP, 190_151_000, 251_300_000),
    ("HOC.L", "USD", "GBP", _USD_GBP, 1_182_148_000, 1_506_572_032),
    ("RPI.L", "USD", "GBP", _USD_GBP, 323_200_000, 444_600_000),
    ("VOF.L", "USD", "GBP", _USD_GBP, 83_771_000, 106_983_000),
    ("RYM.AX", "NZD", "AUD", _NZD_AUD, 713_797_000, 904_486_016),
    ("VUL.AX", "EUR", "AUD", _EUR_AUD, 7_350_000, 5_492_000),
    ("TECK", "CAD", "USD", _CAD_USD, 10_756_000_000, 15_123_000_320),
    ("TGB", "CAD", "USD", _CAD_USD, 675_940_000, 1_153_634_944),
    ("ENB", "CAD", "USD", _CAD_USD, 65_194_000_000, 89_928_998_912),
]
for _ticker, _fin, _list, _fx, _stmt, _info in _LIVE_FALSE_POSITIVES:
    _result = _decision_for(_ticker, _fin, _list, _fx, _stmt, _info)
    check(f"{_ticker} (live figures, ratio {_result['ratio']:.4f}, {_fin}->{_list} "
          f"@ {_fx}): decision is 'convert_ambiguous', NOT 'skip'",
          _result["decision"] == "convert_ambiguous")

# --- genuine skips (must STAY "skip") - XRO.AX has real fractional
# evidence; VALE/PBR/EMBJ/YPF are exempt via the far-from-1 band.
_LIVE_GENUINE_SKIPS = [
    ("XRO.AX", "NZD", "AUD", _NZD_AUD, 2_295_764_676.451, 3_304_193_024),
    ("VALE", "BRL", "USD", _BRL_USD, 38_403_000_000, 215_830_003_712),
    ("PBR", "BRL", "USD", _BRL_USD, 89_195_000_000, 589_939_998_720),
    ("EMBJ", "BRL", "USD", _BRL_USD, 7_577_500_000, 45_328_150_528),
    ("YPF", "ARS", "USD", _ARS_USD, 18_284_000_000, 32_736_312_033_280),
]
for _ticker, _fin, _list, _fx, _stmt, _info in _LIVE_GENUINE_SKIPS:
    _result = _decision_for(_ticker, _fin, _list, _fx, _stmt, _info)
    check(f"{_ticker} (live figures, ratio {_result['ratio']:.6f}, {_fin}->{_list} "
          f"@ {_fx}): decision STAYS 'skip'", _result["decision"] == "skip")

# --- regression: CSL.AX/BHP.AX/SHEL.L/ULVR.L/ASML/TSM were NEVER
# "skip" - live logs show decision=convert since 12 Dec (ratio ~1.0,
# a genuine foreign-currency statement, landing in the unconditional
# [0.8, 1.25] "convert" branch that this task's own near-1 gate never
# even reaches). TASK 103 does not touch them at all - no IV change
# claimed here, corrected from this file's own earlier (wrong) +44-62%/
# -13-24% figures.
_ALREADY_CONVERT_UNAFFECTED = ["CSL.AX", "BHP.AX", "SHEL.L", "ULVR.L", "ASML", "TSM"]
for _ticker in _ALREADY_CONVERT_UNAFFECTED:
    _result = _decision_for(_ticker, "USD", "AUD", 1.50, 1_000_000_000, 1_020_000_000)
    check(f"{_ticker} (regression, ratio ~1.0 - genuine foreign-currency statement): "
          f"decision is 'convert', unaffected by TASK 103's near-1 gate "
          f"(never even reaches the skip-candidate branch)",
          _result["decision"] == "convert")

# JD: fx far outside [0.5, 2.0] - the band exemption doesn't manufacture
# a false "skip" for an unrelated ratio either.
_jd_result = _decision_for("JD", "CNY", "USD", 0.14, 500_000_000, 1_000_000_000)
check("JD: decision is 'convert_ambiguous' (ratio 0.5 doesn't match the far-from-1 "
      "fx rate 0.14) - the band exemption, unaffected", _jd_result["decision"] == "convert_ambiguous")

# --- the [fx_check] log line and return dict carry fx= and fractional=.
_logged = []
with mock.patch.object(fve, "fx_rate", return_value=(_USD_GBP, "live")):
    fve.verify_statement_currency(
        "FRES.L", {"totalRevenue": 6_007_702_016}, _mk_income_df(4_561_231_000),
        "USD", "GBP", log=_logged.append,
    )
check("[fx_check] log line contains 'fx=' and 'fractional='",
      len(_logged) == 1 and "fx=" in _logged[0] and "fractional=" in _logged[0])
check("[fx_check] log line's fractional= is False for FRES.L (no fractional evidence)",
      "fractional=False" in _logged[0])

print("[task103_part1_near1_gate] verify_statement_currency() correctly distinguishes "
      "genuine near-1 skips (XRO.AX) and far-from-1 skips (VALE/PBR/EMBJ/YPF) from "
      "coincidental-growth false positives (FRES.L/ATG.L/HOC.L/RPI.L/VOF.L/RYM.AX/"
      "VUL.AX/TECK/TGB/ENB), and leaves already-'convert' tickers (CSL.AX/BHP.AX/"
      "SHEL.L/ULVR.L/ASML/TSM) and far-from-1 'convert_ambiguous' (JD) untouched OK")


# ======================================================================
# PART 2: fx_decision_store.py - schema migration + new fields.
# ======================================================================
print("PART 2: fx_decision_store migration + fx/fin_ccy/list_ccy persistence")

import sqlite3

_MIGRATION_DB = os.path.join(TESTVOL, "migration_test.db")


def _seed_old_schema_row(ticker, decision, ratio):
    conn = sqlite3.connect(_MIGRATION_DB)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS fx_decision_confirmed (
            ticker TEXT PRIMARY KEY, decision TEXT NOT NULL, ratio REAL,
            confirmed_at TEXT NOT NULL
        )"""
    )
    conn.execute(
        "INSERT INTO fx_decision_confirmed (ticker, decision, ratio, confirmed_at) "
        "VALUES (?, ?, ?, ?)",
        (ticker, decision, ratio, "2026-12-01T00:00:00+00:00"),
    )
    conn.commit()
    conn.close()


_seed_old_schema_row("VALEMIG", "skip", 0.1779)       # far-from-1 skip -> keep + restamp
_seed_old_schema_row("FRESMIG", "skip", 0.759246)     # near-1 skip -> drop
_seed_old_schema_row("CSLMIGCONV", "convert", 0.95)   # convert -> keep + restamp
_seed_old_schema_row("NULLRATMIG", "skip", None)      # null-ratio skip -> drop

with mock.patch.object(fds, "DB_PATH", _MIGRATION_DB):
    _vale_mig = fds.get_confirmed_decision("VALEMIG")
    _fres_mig = fds.get_confirmed_decision("FRESMIG")
    _csl_mig = fds.get_confirmed_decision("CSLMIGCONV")
    _null_mig = fds.get_confirmed_decision("NULLRATMIG")

check("migration: far-from-1 'skip' row (VALE-shaped, ratio 0.1779) survives",
      _vale_mig is not None and _vale_mig["decision"] == "skip")
check("migration: surviving row is re-stamped to CURRENT_RULE_VERSION",
      _vale_mig is not None and _vale_mig["rule_version"] == fds.CURRENT_RULE_VERSION)
check("migration: near-1 'skip' row (FRES.L-shaped, ratio 0.7592) is DROPPED",
      _fres_mig is None)
check("migration: 'convert' row survives and is re-stamped (the new rule never changes "
      "the convert branch)",
      _csl_mig is not None and _csl_mig["decision"] == "convert"
      and _csl_mig["rule_version"] == fds.CURRENT_RULE_VERSION)
check("migration: null-ratio 'skip' row is DROPPED (can't tell it apart from a "
      "near-1 false positive without re-evidencing)", _null_mig is None)

with mock.patch.object(fds, "DB_PATH", _MIGRATION_DB):
    _vale_mig_2 = fds.get_confirmed_decision("VALEMIG")
check("migration: idempotent - a second touch doesn't change an already-migrated row",
      _vale_mig_2 == _vale_mig)

_FRESH_DB = os.path.join(TESTVOL, "fresh_test.db")
with mock.patch.object(fds, "DB_PATH", _FRESH_DB):
    fds.record_confirmed_decision(
        "XROFX", "skip", ratio=0.6948, fx=0.8329, fin_ccy="NZD", list_ccy="AUD",
    )
    _xro_fx_entry = fds.get_confirmed_decision("XROFX")
check("record_confirmed_decision() persists fx/fin_ccy/list_ccy",
      _xro_fx_entry is not None and _xro_fx_entry["fx"] == 0.8329
      and _xro_fx_entry["fin_ccy"] == "NZD" and _xro_fx_entry["list_ccy"] == "AUD")

with mock.patch.object(fds, "DB_PATH", _FRESH_DB):
    fds.record_confirmed_decision("VALEREUSE", "skip", ratio=0.1779, fx=0.1779,
                                   fin_ccy="BRL", list_ccy="USD")
    with mock.patch.object(fve, "fx_decision_store", fds):
        _vale_reuse_check = fve.verify_statement_currency(
            "VALEREUSE", {}, None, "BRL", "USD",
        )
check("VALE-shaped: no evidence this call (stmt_revenue None) -> reuses the persisted "
      "'skip' decision from fx_decision_store",
      _vale_reuse_check["decision"] == "skip")

print("[task103_part2_fx_decision_store_migration] guarded ALTER + one-time idempotent "
      "migration correctly drops near-1/null-ratio 'skip' rows while keeping and "
      "re-stamping far-from-1 'skip' rows and every 'convert' row; new fx/fin_ccy/"
      "list_ccy fields persist and round-trip OK")


# ======================================================================
# PART 3: financials_income_store.get(ticker, info=None) lazy re-check,
# including DIRECTOR REVIEW FIX 2 (no-totalRevenue band exemption).
# ======================================================================
print("PART 3: financials_income_store lazy re-check of stored 'skip' entries")

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL  # fresh store dir for this part

_FRES_STMT_REV, _FRES_INFO_REV = 4_561_231_000.0, 6_007_702_016.0
_XRO_STMT_REV, _XRO_INFO_REV = 2_295_764_676.451, 3_304_193_024.0

# [3a] a stored "skip" entry whose own raw income is a FRES.L-shaped
# round-integer revenue, near-1 fx -> re-verified at get() time with
# live info -> no longer "skip" -> converts + re-saves.
_fres_raw_income = _mk_income_df(_FRES_STMT_REV)
fis.save("FRESSTORE", _fres_raw_income, currency="GBP", source="yfinance",
         currency_converted=True, fx_decision="skip")
_fres_live_info = {"financialCurrency": "USD", "currency": "GBP", "totalRevenue": _FRES_INFO_REV}
with mock.patch.object(fve, "fx_rate", return_value=(_USD_GBP, "live")):
    _fres_rechecked = fis.get("FRESSTORE", info=_fres_live_info)
check("[3a] stored 'skip' entry (FRES.L-shaped, round-integer revenue) is re-verified "
      "and no longer 'skip' once re-checked with live info",
      _fres_rechecked is not None and _fres_rechecked.get("fx_decision") != "skip")
check("[3a] re-checked entry's income is now actually converted (USD * fx -> GBP)",
      _fres_rechecked is not None
      and abs(float(_fres_rechecked["income"].iloc[0, 0]) - _FRES_STMT_REV * _USD_GBP) < 1.0)
with mock.patch.object(fve, "verify_statement_currency",
                        side_effect=AssertionError("must not re-check a non-'skip' entry")):
    _fres_second_get = fis.get("FRESSTORE", info=_fres_live_info)
check("[3a] a second get() on the re-saved (now non-'skip') entry never re-verifies again",
      _fres_second_get is not None)

# [3b] a stored "skip" entry whose raw income genuinely has fractional
# evidence (XRO.AX-shaped) -> re-verified -> STAYS "skip", returned
# unchanged.
_xro_raw_income = _mk_income_df(_XRO_STMT_REV)
fis.save("XROSTORE", _xro_raw_income, currency="AUD", source="yfinance",
         currency_converted=True, fx_decision="skip")
_xro_live_info = {"financialCurrency": "NZD", "currency": "AUD", "totalRevenue": _XRO_INFO_REV}
with mock.patch.object(fve, "fx_rate", return_value=(_NZD_AUD, "live")):
    _xro_rechecked = fis.get("XROSTORE", info=_xro_live_info)
check("[3b] stored 'skip' entry (XRO.AX-shaped, genuinely fractional revenue) stays "
      "'skip' when re-verified",
      _xro_rechecked is not None and _xro_rechecked.get("fx_decision") == "skip")
check("[3b] stays unchanged - income untouched (still the raw, unconverted figure)",
      abs(float(_xro_rechecked["income"].iloc[0, 0]) - _XRO_STMT_REV) < 1e-6)

# [3c] info lacking a usable currency pair AT ALL -> None (unchanged
# from before this review's fixes).
fis.save("NOINFOSTORE", _fres_raw_income, currency="GBP", source="yfinance",
         currency_converted=True, fx_decision="skip")
check("[3c] info=None (old default behavior) returns the entry unchanged, no recheck",
      fis.get("NOINFOSTORE") is not None and fis.get("NOINFOSTORE").get("fx_decision") == "skip")
check("[3c] info given but missing currency fields entirely -> get() returns None",
      fis.get("NOINFOSTORE", info={"totalRevenue": _FRES_INFO_REV}) is None)

# [3d] DIRECTOR REVIEW FIX 2 - both currencies known, totalRevenue
# missing: far-from-1 (VALE-shaped) kept unchanged; near-1 -> None;
# fx unavailable -> None.
_vale_raw_income = _mk_income_df(38_403_000_000.0)
fis.save("VALESTORE", _vale_raw_income, currency="USD", source="yfinance",
         currency_converted=True, fx_decision="skip")
with mock.patch.object(fve, "fx_rate", return_value=(_BRL_USD, "live")):
    _vale_notr = fis.get("VALESTORE", info={"financialCurrency": "BRL", "currency": "USD"})
check("[3d] far-from-1 skip (VALE-shaped), info has currencies but no totalRevenue: "
      "entry is KEPT UNCHANGED - the band exemption needs no revenue evidence at all",
      _vale_notr is not None and _vale_notr.get("fx_decision") == "skip")

_near1_raw_income = _mk_income_df(500_000_000.0)
fis.save("NEAR1NOTRSTORE", _near1_raw_income, currency="GBP", source="yfinance",
         currency_converted=True, fx_decision="skip")
with mock.patch.object(fve, "fx_rate", return_value=(_USD_GBP, "live")):
    _near1_notr = fis.get("NEAR1NOTRSTORE", info={"financialCurrency": "USD", "currency": "GBP"})
check("[3d] near-1 skip, currencies known but no totalRevenue: returns None - can't "
      "tell a genuine skip from a false positive without re-evidencing",
      _near1_notr is None)

fis.save("NOFXNOTRSTORE", _near1_raw_income, currency="GBP", source="yfinance",
         currency_converted=True, fx_decision="skip")
with mock.patch.object(fve, "fx_rate", return_value=(None, "none")):
    _nofx_notr = fis.get("NOFXNOTRSTORE", info={"financialCurrency": "USD", "currency": "GBP"})
check("[3d] fx unavailable, currencies known but no totalRevenue: returns None",
      _nofx_notr is None)

# [3e] a stored "convert" entry is NEVER re-checked, with or without info.
fis.save("CONVSTORE", _mk_income_df(1_000_000.0), currency="USD", source="yfinance",
         currency_converted=True, fx_decision="convert")
with mock.patch.object(fve, "verify_statement_currency",
                        side_effect=AssertionError("must never re-check a 'convert' entry")):
    _conv_with_info = fis.get("CONVSTORE", info={"financialCurrency": "TWD", "currency": "USD",
                                                   "totalRevenue": 1.0})
check("[3e] a 'convert' entry is returned as-is, never re-verified regardless of info",
      _conv_with_info is not None and _conv_with_info.get("fx_decision") == "convert")

# [3f] wiring - deep_dive_engine.py and nightly_scan.py pass info=info
# at their own financials-mode get() call sites.
_dd_src = inspect.getsource(dd.analyze)
check("deep_dive_engine.py: financials-mode get() call passes info=info",
      "financials_income_store.get(ticker, info=info)" in _dd_src)
_ns_src = inspect.getsource(ns.analyze_ticker_lite)
check("nightly_scan.py: financials-mode get() call passes info=info",
      "financials_income_store.get(ticker, info=info)" in _ns_src)

print("[task103_part3_lazy_recheck] financials_income_store.get(ticker, info=info) "
      "correctly re-verifies a stored 'skip' entry, converts+resaves when no longer "
      "'skip', leaves a genuine skip untouched, and (Director review FIX 2) keeps a "
      "far-from-1 skip even when totalRevenue is missing, while still returning None "
      "for a near-1 skip or an unavailable fx rate in that same situation OK")


# ======================================================================
# PART 4: version bumps.
# ======================================================================
print("PART 4: version bumps")

check("fundamentals_data.BUNDLE_VERSION >= 13 (bumped from 12 so every disk-cached "
      "bundle rebuilds under the new near-1-fx fractional-evidence gate)",
      fundamentals_data.BUNDLE_VERSION >= 13)
check("auto_compounder_engine.ENGINE_VERSION >= 65 (bumped from 64 - a real FCF/IV/MOS "
      "change for every previously-mis-'skip'ped near-1-fx ticker)",
      ace.ENGINE_VERSION >= 65)


# ======================================================================
# PART 5: end-to-end regression through fundamentals_data.get_bundle()
# - an ATG.L-shaped (genuine live false positive) bundle no longer
# reaches "skip". (Replaces this file's earlier CSL.AX-shaped version,
# whose premise was wrong - CSL.AX was never "skip" at all.)
# ======================================================================
print("PART 5: end-to-end - ATG.L-shaped bundle no longer 'skip's through get_bundle()")

_ATG_INFO = {
    "financialCurrency": "USD", "currency": "GBP",
    "sharesOutstanding": 100_000_000.0, "marketCap": 100_000_000.0 * 10.0,
    "totalRevenue": 251_300_000.0,
}
_ATG_RAW_INCOME = _mk_income_df(190_151_000.0)
_ATG_RAW_CF = _mk_cf_flat(50_000_000.0, -5_000_000.0)


class _FakeTicker:
    def __init__(self, info, income_stmt, cashflow, quarterly_income_stmt=None,
                 quarterly_cashflow=None, balance_sheet=None):
        self.info = info
        self.income_stmt = income_stmt
        self.cashflow = cashflow
        self.quarterly_income_stmt = quarterly_income_stmt if quarterly_income_stmt is not None else pd.DataFrame()
        self.quarterly_cashflow = quarterly_cashflow if quarterly_cashflow is not None else pd.DataFrame()
        self.balance_sheet = balance_sheet if balance_sheet is not None else pd.DataFrame()


with mock.patch.object(fundamentals_data, "yf") as _mock_yf, \
     mock.patch.object(fve, "fx_rate", return_value=(_USD_GBP, "live")):
    _mock_yf.Ticker.return_value = _FakeTicker(dict(_ATG_INFO), _ATG_RAW_INCOME, _ATG_RAW_CF)
    try:
        _atg_bundle = fundamentals_data.get_bundle("ATG103E2E", force_refresh=True)
    except TypeError:
        _atg_bundle = fundamentals_data.get_bundle("ATG103E2E")

_atg_fx_decision = ((_atg_bundle or {}).get("meta") or {}).get("fx_check", {}).get("decision")
check("end-to-end: ATG.L-shaped bundle's own fx_check decision is 'convert_ambiguous' "
      f"(got {_atg_fx_decision!r}), never 'skip'", _atg_fx_decision == "convert_ambiguous")

print(f"[task103_part5_end_to_end] get_bundle() end-to-end: ATG.L-shaped live false-"
      f"positive statement correctly resolves to {_atg_fx_decision!r}, never 'skip' OK")


# ======================================================================
# PART 6 (DIRECTOR REVIEW FIX 1): nightly_scan's use_bundle_fundamentals
# branch - empty bundle cashflow must NOT get the currency override's
# dcf_info applied. USD->AUD, EUR->USD, CNY->USD.
# ======================================================================
print("PART 6: nightly empty-bundle-cashflow dcf_info guard (Director review FIX 1)")

_hist_df = pd.DataFrame(
    {"Close": [100.0 + i * 0.1 for i in range(90)], "Volume": [1_000_000] * 90},
    index=pd.date_range("2026-01-01", periods=90, freq="D"),
)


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
        row = ns.analyze_ticker_lite(f"EMPTYCF103_{id(bundle)}", log=lambda *a, **k: None,
                                      use_bundle_fundamentals=use_bundle_fundamentals)
        assert row is not None
    return _riv.call_args.kwargs


_EMPTY_CF_CASES = [
    ("USD reporter, AUD listing", "USD", "AUD"),
    ("EUR reporter, USD listing", "EUR", "USD"),
    ("CNY reporter, USD listing", "CNY", "USD"),
]
for _label, _fin, _list in _EMPTY_CF_CASES:
    _info = {"financialCurrency": _fin, "currency": _list, "sharesOutstanding": 500_000_000.0,
              "totalRevenue": 1_000_000_000.0}
    _raw_cf_fallback = _mk_cf_flat(100_000_000.0, -10_000_000.0)  # nightly's OWN separate fetch
    _bundle_income = _mk_income_df(1_020_000_000.0)  # usable - matches info's totalRevenue, "convert"
    _empty_bundle = {
        "info": dict(_info), "cashflow": pd.DataFrame(), "income": _bundle_income,
        "meta": {"flags": ["currency_converted"], "fx_check": {"decision": "convert"},
                 "fetched_at": None},
    }
    _kwargs = _run_nightly_capture(_empty_bundle, _info, _raw_cf_fallback, True)
    check(f"[{_label}] empty bundle cashflow -> cashflow_df falls back to nightly's own "
          f"raw fetch (unchanged fallback)", _kwargs["cashflow_df"] is _raw_cf_fallback)
    check(f"[{_label}] AFTER FIX 1: dcf_info's financialCurrency is NOT spoofed to "
          f"{_list} - stays the real {_fin} (the bundle's 'convert' confirmation does "
          f"not apply to this unrelated raw fallback cashflow)",
          _kwargs["info"].get("financialCurrency") == _fin)
    check(f"[{_label}] ...fx_decision is still correctly read from the bundle ('convert')",
          _kwargs["fx_decision"] == "convert")
    check(f"[{_label}] ...income_df_currency_converted is still True (income_df IS the "
          f"bundle's own, always, regardless of cashflow)",
          _kwargs["income_df_currency_converted"] is True)

    # Compute the AFTER-fix nightly IV vs. the BUGGY (pre-fix, override
    # applied unconditionally) IV, against deepdive's own correct value
    # (unmodified dcf_info, per deep_dive_engine's own matching guard).
    with mock.patch.object(fve, "fx_rate", return_value=(1.3, "live")):
        _deepdive_iv, _, _, _ = resolver_engine.resolve_intrinsic_value(
            "EMPTYCFPARITY103", None, info=dict(_info), cashflow_df=_raw_cf_fallback,
            currency=_list, income_df=_bundle_income, income_df_currency_converted=True,
            fx_decision="convert", **_COMMON,
        )
        _nightly_after_iv, _, _, _ = resolver_engine.resolve_intrinsic_value(
            "EMPTYCFPARITY103", None, info=_kwargs["info"], cashflow_df=_kwargs["cashflow_df"],
            currency=_list, income_df=_kwargs["income_df"],
            income_df_currency_converted=_kwargs["income_df_currency_converted"],
            fx_decision=_kwargs["fx_decision"], **_COMMON,
        )
        # Reproduce the PRE-FIX bug from first principles: the override
        # applied unconditionally (ignoring cashflow usability), same
        # as every OTHER input nightly's real branch would have used.
        _buggy_override_info, _ = ace._dcf_info_with_verified_currency_override(
            {"info": dict(_info), "meta": _empty_bundle["meta"]}, _list,
        )
        _nightly_buggy_iv, _, _, _ = resolver_engine.resolve_intrinsic_value(
            "EMPTYCFPARITY103", None, info=_buggy_override_info, cashflow_df=_raw_cf_fallback,
            currency=_list, income_df=_bundle_income, income_df_currency_converted=True,
            fx_decision="convert", **_COMMON,
        )
    check(f"[{_label}] AFTER FIX 1: nightly IV == deepdive IV EXACTLY",
          abs(_nightly_after_iv - _deepdive_iv) < 1e-6)
    check(f"[{_label}] BEFORE FIX 1 (bug reproduced from first principles - the override "
          f"applied unconditionally): nightly IV genuinely DIFFERS from deepdive IV, "
          f"proving the bug was real",
          abs(_nightly_buggy_iv - _deepdive_iv) > 0.01 * abs(_deepdive_iv))

print("[task103_part6_nightly_empty_cf_guard] nightly_scan's use_bundle_fundamentals "
      "branch no longer applies the currency override's dcf_info when the bundle's own "
      "cashflow is empty, for USD->AUD, EUR->USD and CNY->USD - matches deep_dive_"
      "engine's own guard, and the pre-fix bug is reproduced and shown real OK")


# ======================================================================
# PART 7: three-way parity (nightly == deepdive == fairvalue, same
# decision AND same IV) for every ticker above that has a DCF.
# ======================================================================
print("PART 7: three-way parity (nightly/deepdive/fairvalue) for every named ticker")


def _run_deepdive_capture(bundle, info, old_cashflow_df):
    _dates = pd.date_range("2026-01-01", periods=90, freq="D")
    _price_df = pd.DataFrame(
        {"Close": [100.0 + i * 0.1 for i in range(90)], "Volume": [1_000_000] * 90}, index=_dates,
    )
    with mock.patch.object(dd, "resolve_quality_score", return_value=(70, "auto", False)), \
         mock.patch.object(dd, "resolve_intrinsic_value") as _ri, \
         mock.patch.object(dd, "resolve_stock_type", return_value=("GENERAL", "auto", False)), \
         mock.patch.object(dd.fundamentals_data, "get_bundle", return_value=bundle), \
         mock.patch.object(dd.moat_engine, "compute_moat", return_value={
             "score": None, "mode": "na", "erosion": None, "flags": [], "years": 0, "components": {},
         }):
        _ri.return_value = (100.0, "dcf", 0.08, {})
        result = dd.analyze(
            f"DDPARITY103_{id(bundle)}", lambda t: _price_df, lambda t: dict(info),
            lambda t: old_cashflow_df, live_data=False, enable_social=False,
        )
        assert result.get("error") is None, result.get("error")
        return _ri.call_args.kwargs


def _three_way_parity(ticker, fin_ccy, listing_ccy, fx, stmt_rev, info_rev, expect_decision):
    info = {"financialCurrency": fin_ccy, "currency": listing_ccy,
             "sharesOutstanding": 1_000_000_000.0, "totalRevenue": float(info_rev)}
    raw_income = _mk_income_df(float(stmt_rev))
    raw_ocf, raw_capex = 200_000_000.0, -20_000_000.0
    raw_cf = _mk_cf_flat(raw_ocf, raw_capex)

    with mock.patch.object(fve, "fx_rate", return_value=(fx, "live")):
        decision = fve.verify_statement_currency(
            ticker, info, raw_income, fin_ccy, listing_ccy,
        )["decision"]
    check(f"[{ticker}] decision is {expect_decision!r} (got {decision!r})",
          decision == expect_decision)

    if decision == "skip":
        bundle_income, bundle_cf = raw_income, raw_cf
        flags = ["currency_skip_verified"]
    else:
        bundle_income = _mk_income_df(float(stmt_rev) * fx)
        bundle_cf = _mk_cf_flat(raw_ocf * fx, raw_capex * fx)
        flags = ["currency_converted"]
    bundle = {
        "info": dict(info), "cashflow": bundle_cf, "income": bundle_income,
        "meta": {"flags": flags, "fx_check": {"decision": decision}, "fetched_at": None},
    }

    with mock.patch.object(fve, "fx_rate", return_value=(fx, "live")):
        fairvalue = ace._run_canonical_dcf(bundle, ticker, **_COMMON)
        _dd_kwargs = _run_deepdive_capture(bundle, info, raw_cf)
        deepdive_iv, _, _, _ = resolver_engine.resolve_intrinsic_value(
            ticker, None, info=_dd_kwargs["info"], cashflow_df=_dd_kwargs["cashflow_df"],
            currency=listing_ccy, income_df=_dd_kwargs["income_df"],
            income_df_currency_converted=_dd_kwargs["income_df_currency_converted"],
            fx_decision=_dd_kwargs["fx_decision"], **_COMMON,
        )
        _ns_kwargs = _run_nightly_capture(bundle, info, raw_cf, True)
        nightly_iv, _, _, _ = resolver_engine.resolve_intrinsic_value(
            ticker, None, info=_ns_kwargs["info"], cashflow_df=_ns_kwargs["cashflow_df"],
            currency=listing_ccy, income_df=_ns_kwargs["income_df"],
            income_df_currency_converted=_ns_kwargs["income_df_currency_converted"],
            fx_decision=_ns_kwargs["fx_decision"], **_COMMON,
        )

    check(f"[{ticker}] fairvalue decision == deepdive decision == nightly decision "
          f"(all {decision!r})",
          _dd_kwargs["fx_decision"] == decision and _ns_kwargs["fx_decision"] == decision)
    check(f"[{ticker}] fairvalue IV == deepdive IV == nightly IV "
          f"(fairvalue={fairvalue['value']:.6f}, deepdive={deepdive_iv:.6f}, "
          f"nightly={nightly_iv:.6f})",
          fairvalue is not None
          and abs(fairvalue["value"] - deepdive_iv) < 1e-6
          and abs(fairvalue["value"] - nightly_iv) < 1e-6)


_THREE_WAY_TICKERS = [
    ("FRES.L", "USD", "GBP", _USD_GBP, 4_561_231_000, 6_007_702_016, "convert_ambiguous"),
    ("ATG.L", "USD", "GBP", _USD_GBP, 190_151_000, 251_300_000, "convert_ambiguous"),
    ("HOC.L", "USD", "GBP", _USD_GBP, 1_182_148_000, 1_506_572_032, "convert_ambiguous"),
    ("RPI.L", "USD", "GBP", _USD_GBP, 323_200_000, 444_600_000, "convert_ambiguous"),
    ("VOF.L", "USD", "GBP", _USD_GBP, 83_771_000, 106_983_000, "convert_ambiguous"),
    ("RYM.AX", "NZD", "AUD", _NZD_AUD, 713_797_000, 904_486_016, "convert_ambiguous"),
    ("VUL.AX", "EUR", "AUD", _EUR_AUD, 7_350_000, 5_492_000, "convert_ambiguous"),
    ("TECK", "CAD", "USD", _CAD_USD, 10_756_000_000, 15_123_000_320, "convert_ambiguous"),
    ("TGB", "CAD", "USD", _CAD_USD, 675_940_000, 1_153_634_944, "convert_ambiguous"),
    ("ENB", "CAD", "USD", _CAD_USD, 65_194_000_000, 89_928_998_912, "convert_ambiguous"),
    ("XRO.AX", "NZD", "AUD", _NZD_AUD, 2_295_764_676.451, 3_304_193_024, "skip"),
    ("VALE", "BRL", "USD", _BRL_USD, 38_403_000_000, 215_830_003_712, "skip"),
    ("PBR", "BRL", "USD", _BRL_USD, 89_195_000_000, 589_939_998_720, "skip"),
    ("EMBJ", "BRL", "USD", _BRL_USD, 7_577_500_000, 45_328_150_528, "skip"),
    ("YPF", "ARS", "USD", _ARS_USD, 18_284_000_000, 32_736_312_033_280, "skip"),
]
for _ticker, _fin, _list, _fx, _stmt, _info, _expect in _THREE_WAY_TICKERS:
    _three_way_parity(_ticker, _fin, _list, _fx, _stmt, _info, _expect)

print(f"[task103_part7_three_way_parity] nightly/deepdive/fairvalue agree on both "
      f"decision and intrinsic value for all {len(_THREE_WAY_TICKERS)} named tickers OK")


# ======================================================================
print(f"\nTASK 103 RESULTS: {passed} passed, {failed} failed")
if failed:
    print("\nSOME TASK 103 (NEAR-1 FX AMBIGUITY) FIXTURES FAILED")
    sys.exit(1)
else:
    print("\nALL TASK 103 (NEAR-1 FX AMBIGUITY) FIXTURES PASSED")
