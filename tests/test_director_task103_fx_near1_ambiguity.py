"""
TASK 103 (Director/owner-directed, 16 Dec 2026) - fix verify_statement_
currency()'s near-1-fx "skip" false positives.

ROOT CAUSE (Director-verified, live): the TASK 97/97c "skip" test -
abs(ratio - fx) <= 0.20 * fx - produces FALSE POSITIVES whenever the
matched fx rate is itself near 1 (USD->GBP ~0.77, NZD->AUD ~0.83,
EUR->AUD ~1.60): ordinary YoY revenue growth can coincidentally land
within 20% of a near-1 fx rate, with nothing to do with currency at
all. Confirmed live wrongly "skip"-ping (IV 20-29% too high):
FRES.L, ATG.L, HOC.L, RPI.L, VOF.L, RYM.AX, VUL.AX. XRO.AX is a
GENUINE skip (its own statement revenue is already in listing
currency) and must not change. VALE/TSM/JD (fx far from 1) are
unaffected - the original band-only rule still catches them correctly.

FIX (item 1+2): fcf_valuation_engine.verify_statement_currency() - when
the matched fx rate falls in [_FX_SKIP_BAND_LOW, _FX_SKIP_BAND_HIGH] =
[0.5, 2.0], a "skip" candidate ALSO needs _latest_column_fractional_
evidence(income_df) - a strict majority of the latest column's revenue/
net-income/operating-income/gross-profit values having a fractional
part, i.e. evidence the statement was genuinely already multiplied by
a real (many-decimal) fx rate. Without that evidence: "convert_
ambiguous" instead of "skip" (still converts, just flagged uncertain).
Outside that band, the original evidence stands alone, exactly as
before. The [fx_check] log line and fx_decision_store now also record
the matched `fx` rate and the `fractional` evidence used.

FIX (item 3): fx_decision_store.py - fx/fin_ccy/list_ccy/rule_version
columns (guarded ALTER), CURRENT_RULE_VERSION=2, a one-time idempotent
migration: old "convert" rows and far-from-1 "skip" rows (ratio <0.4 or
>2.4 - VALE's 0.1779 included) are kept and re-stamped; near-1 "skip"
rows (ratio in [0.4, 2.4], or NULL) are dropped, re-decided fresh at
the next real-evidence call. The migration band is deliberately WIDER
than the live decision band (0.5-2.0) as a safety margin.

FIX (item 4): financials_income_store.get(ticker, info=None) - when
`info` is given and the stored entry's own fx_decision is "skip", it is
lazily re-verified against the CURRENT rule using the caller's live
info (NO new Yahoo fetch - the stored "skip" income is already the raw
income table verify_statement_currency() needs). No longer "skip" ->
converts the stored raw table and re-saves under the new decision. No
usable currency pair/totalRevenue in `info` -> returns None ("do not
value from an unverifiable entry"). deep_dive_engine.py/nightly_scan.py
now pass info=info at their own financials-mode get() call sites.

FIX (item 5): fundamentals_data.BUNDLE_VERSION 12->13, auto_compounder_
engine.ENGINE_VERSION 64->65.

ALL FIXTURES IN THIS FILE ARE SYNTHETIC/FIXTURES (this sandbox has no
outbound network access) - labelled FIXTURES throughout. PART 1 uses
the exact live-confirmed revenue/totalRevenue figures given for
FRES.L, XRO.AX and VUL.AX (and the given USD->GBP/NZD->AUD rates);
ATG.L/HOC.L/RPI.L/VOF.L/RYM.AX and the "must stay convert/convert_
ambiguous" tickers (CSL.AX, BHP.AX, SHEL.L, ULVR.L) are reproduced as
SYNTHETIC fixtures carrying the identical FAILURE SHAPE - a whole-
integer statement revenue whose ratio to info["totalRevenue"] lands,
by ordinary growth coincidence, within 20% of a chosen near-1 fx rate -
since the exact live revenue figures for those tickers were not
preserved verbatim from the original live-log audit this task was
directed from. The EUR->AUD rate used below is 1.60; the BRL->USD rate
used for VALE is 0.1779 (both chosen as reasonable live-shaped rates,
per this task's own "state the rates used" requirement).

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


# ======================================================================
# PART 1: verify_statement_currency() - every named ticker, exact
# live-shaped ratios.
# ======================================================================
print("PART 1: verify_statement_currency() near-1-fx fractional-evidence gate")

_USD_GBP = 0.7741   # given
_NZD_AUD = 0.8329   # given
_EUR_AUD = 1.60      # chosen - stated per this task's own requirement
_BRL_USD = 0.1779    # chosen - stated per this task's own requirement

# --- FRES.L (real given figures): stmt_revenue=4561231000,
# info_totalRevenue=6007702016 -> ratio 0.759246, a whole-integer
# statement revenue (no fractional evidence) -> must become
# "convert_ambiguous", NEVER "skip".
_FRES_STMT_REV = 4_561_231_000.0
_FRES_INFO_REV = 6_007_702_016.0
with mock.patch.object(fve, "fx_rate", return_value=(_USD_GBP, "live")):
    _fres_check = fve.verify_statement_currency(
        "FRES.L", {"totalRevenue": _FRES_INFO_REV}, _mk_income_df(_FRES_STMT_REV),
        "USD", "GBP",
    )
check("FRES.L (real figures, ratio 0.7592): decision is 'convert_ambiguous', NOT 'skip'",
      _fres_check["decision"] == "convert_ambiguous")
check("FRES.L: ratio is within 20% of the USD->GBP fx rate (0.7741) - the coincidence "
      "this task closes", abs(_fres_check["ratio"] - _USD_GBP) <= 0.20 * _USD_GBP)

# --- XRO.AX (real given figures): stmt_revenue=2295764676.451
# (explicitly fractional - genuine evidence of real pre-conversion),
# info_totalRevenue=3304193024 -> ratio 0.694805, NZD->AUD fx 0.8329 ->
# must STAY "skip".
_XRO_STMT_REV = 2_295_764_676.451
_XRO_INFO_REV = 3_304_193_024.0
with mock.patch.object(fve, "fx_rate", return_value=(_NZD_AUD, "live")):
    _xro_check = fve.verify_statement_currency(
        "XRO.AX", {"totalRevenue": _XRO_INFO_REV}, _mk_income_df(_XRO_STMT_REV),
        "NZD", "AUD",
    )
check("XRO.AX (real figures, fractional revenue): decision STAYS 'skip' (genuinely "
      "already in listing currency)", _xro_check["decision"] == "skip")

# --- VUL.AX (real given figures): stmt_revenue=7350000,
# info_totalRevenue=5492000 -> ratio 1.33828, a whole-integer revenue
# (no fractional evidence) -> must become "convert_ambiguous".
_VUL_STMT_REV = 7_350_000.0
_VUL_INFO_REV = 5_492_000.0
# VUL.AX's own ratio (1.338) doesn't correspond to a literal USD/GBP or
# NZD/AUD rate in this fixture set - mock fx_rate directly to 1.338 to
# reproduce the exact coincidental-match shape at this ratio.
with mock.patch.object(fve, "fx_rate", return_value=(1.338, "live")):
    _vul_check = fve.verify_statement_currency(
        "VUL.AX", {"totalRevenue": _VUL_INFO_REV}, _mk_income_df(_VUL_STMT_REV),
        "USD", "AUD",
    )
check("VUL.AX (real figures, ratio 1.3383): decision is 'convert_ambiguous', NOT 'skip'",
      _vul_check["decision"] == "convert_ambiguous")

# --- VALE (real given figures, band-exemption regression): fx 0.1779
# is far outside [0.5, 2.0] - the fractional-evidence gate must NEVER
# apply here; "skip" stands on the original band-only evidence alone,
# unconditionally, exactly as TASK 97 shipped it.
_VALE_STMT_REV = 38_403_000_000.0
_VALE_INFO_REV = 215_830_003_712.0
with mock.patch.object(fve, "fx_rate", return_value=(_BRL_USD, "live")):
    _vale_check = fve.verify_statement_currency(
        "VALE", {"totalRevenue": _VALE_INFO_REV}, _mk_income_df(_VALE_STMT_REV),
        "BRL", "USD",
    )
check("VALE (real figures, ratio 0.1779, fx far from 1): decision STAYS 'skip' - the "
      "band exemption, unaffected by the new fractional-evidence gate",
      _vale_check["decision"] == "skip")
check("VALE: fx is outside [_FX_SKIP_BAND_LOW, _FX_SKIP_BAND_HIGH]",
      not (fve._FX_SKIP_BAND_LOW <= _BRL_USD <= fve._FX_SKIP_BAND_HIGH))

# --- TSM/JD (band-exemption regression, "convert"/"convert_ambiguous"
# unaffected since neither is a "skip" candidate at all).
with mock.patch.object(fve, "fx_rate", return_value=(0.031, "live")):
    _tsm_check = fve.verify_statement_currency(
        "TSM", {"totalRevenue": 1_000_000_000.0}, _mk_income_df(1_000_000_000.0), "TWD", "USD",
    )
check("TSM: decision STAYS 'convert' (ratio ~1.0, genuine foreign-currency statement)",
      _tsm_check["decision"] == "convert")
with mock.patch.object(fve, "fx_rate", return_value=(0.14, "live")):
    _jd_check = fve.verify_statement_currency(
        "JD", {"totalRevenue": 1_000_000_000.0}, _mk_income_df(500_000_000.0), "CNY", "USD",
    )
check("JD: decision STAYS 'convert_ambiguous' (ratio 0.5 doesn't match the far-from-1 "
      "fx rate 0.14 either - the band exemption doesn't manufacture a false 'skip' "
      "any more than the old rule would have)", _jd_check["decision"] == "convert_ambiguous")

# --- SYNTHETIC reproductions of the same FAILURE SHAPE for ATG.L/
# HOC.L/RPI.L/VOF.L/RYM.AX - exact live revenue figures for these
# weren't preserved verbatim from the original live-log audit; each
# below is a whole-integer statement revenue whose ratio lands, by
# ordinary growth coincidence, within 20% of a near-1 fx rate.
_SYNTHETIC_FALSE_POSITIVES = [
    # Each multiplier keeps ratio = (info_rev * fx * multiplier) / info_rev within 20%
    # of fx (the skip-candidate test) while staying OUTSIDE [0.8, 1.25] (the unconditional
    # "convert" band genuine foreign-currency statements land in) - the exact near-1
    # false-positive shape this task closes.
    ("ATG.L", "USD", "GBP", _USD_GBP, 1_000_000_000.0, int(1_000_000_000.0 * _USD_GBP * 0.90)),
    ("HOC.L", "USD", "GBP", _USD_GBP, 500_000_000.0, int(500_000_000.0 * _USD_GBP * 0.95)),
    ("RPI.L", "USD", "GBP", _USD_GBP, 2_000_000_000.0, int(2_000_000_000.0 * _USD_GBP * 1.03)),
    ("VOF.L", "USD", "GBP", _USD_GBP, 750_000_000.0, int(750_000_000.0 * _USD_GBP * 0.92)),
    ("RYM.AX", "NZD", "AUD", _NZD_AUD, 900_000_000.0, int(900_000_000.0 * _NZD_AUD * 0.90)),
]
for _ticker, _fin, _list, _fx, _info_rev, _stmt_rev in _SYNTHETIC_FALSE_POSITIVES:
    with mock.patch.object(fve, "fx_rate", return_value=(_fx, "live")):
        _check = fve.verify_statement_currency(
            _ticker, {"totalRevenue": _info_rev}, _mk_income_df(float(_stmt_rev)), _fin, _list,
        )
    check(f"{_ticker} (SYNTHETIC, same failure shape, ratio {_check['ratio']:.4f}): "
          f"decision is 'convert_ambiguous', NOT 'skip'",
          _check["decision"] == "convert_ambiguous")

# --- SYNTHETIC reproductions of the "must stay convert/convert_
# ambiguous, never skip" tickers (CSL.AX/BHP.AX/SHEL.L/ULVR.L) -
# previously "skip" under the OLD band-only rule; real reported
# financials are virtually always round integers, so the new gate
# correctly reclassifies every one of them.
_SYNTHETIC_MUST_NOT_SKIP = [
    ("CSL.AX", "USD", "AUD", 1.44, 15_797_000_192.0, int(15_797_000_192.0 * 1.44)),
    ("BHP.AX", "USD", "AUD", 1.52, 25_000_000_000.0, int(25_000_000_000.0 * 1.52)),
    ("SHEL.L", "USD", "GBP", 0.78, 300_000_000_000.0, int(300_000_000_000.0 * 0.78)),
    ("ULVR.L", "USD", "GBP", 0.76, 60_000_000_000.0, int(60_000_000_000.0 * 0.76)),
]
for _ticker, _fin, _list, _fx, _info_rev, _stmt_rev in _SYNTHETIC_MUST_NOT_SKIP:
    with mock.patch.object(fve, "fx_rate", return_value=(_fx, "live")):
        _check = fve.verify_statement_currency(
            _ticker, {"totalRevenue": _info_rev}, _mk_income_df(float(_stmt_rev)), _fin, _list,
        )
    check(f"{_ticker} (SYNTHETIC, round-integer revenue): decision is NOT 'skip' "
          f"(got {_check['decision']!r})", _check["decision"] != "skip")

# --- the [fx_check] log line and return dict carry fx= and fractional=.
_logged = []
with mock.patch.object(fve, "fx_rate", return_value=(_USD_GBP, "live")):
    fve.verify_statement_currency(
        "FRES.L", {"totalRevenue": _FRES_INFO_REV}, _mk_income_df(_FRES_STMT_REV),
        "USD", "GBP", log=_logged.append,
    )
check("[fx_check] log line contains 'fx=' and 'fractional='",
      len(_logged) == 1 and "fx=" in _logged[0] and "fractional=" in _logged[0])
check("[fx_check] log line's fractional= is False for FRES.L (no fractional evidence)",
      "fractional=False" in _logged[0])

print("[task103_part1_near1_gate] verify_statement_currency() correctly distinguishes "
      "genuine near-1 skips (XRO.AX) from coincidental-growth false positives "
      "(FRES.L/ATG.L/HOC.L/RPI.L/VOF.L/RYM.AX/VUL.AX), leaves far-from-1 decisions "
      "(VALE/TSM/JD) untouched, and never skips CSL.AX/BHP.AX/SHEL.L/ULVR.L-shaped "
      "round-integer statements OK")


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

# Idempotency: re-touching the store again doesn't error or re-drop.
with mock.patch.object(fds, "DB_PATH", _MIGRATION_DB):
    _vale_mig_2 = fds.get_confirmed_decision("VALEMIG")
check("migration: idempotent - a second touch doesn't change an already-migrated row",
      _vale_mig_2 == _vale_mig)

# record_confirmed_decision() now persists fx/fin_ccy/list_ccy too.
_FRESH_DB = os.path.join(TESTVOL, "fresh_test.db")
with mock.patch.object(fds, "DB_PATH", _FRESH_DB):
    fds.record_confirmed_decision(
        "XROFX", "skip", ratio=0.6948, fx=0.8329, fin_ccy="NZD", list_ccy="AUD",
    )
    _xro_fx_entry = fds.get_confirmed_decision("XROFX")
check("record_confirmed_decision() persists fx/fin_ccy/list_ccy",
      _xro_fx_entry is not None and _xro_fx_entry["fx"] == 0.8329
      and _xro_fx_entry["fin_ccy"] == "NZD" and _xro_fx_entry["list_ccy"] == "AUD")

# VALE must still get reused_persisted=True post-migration when
# stmt_revenue is None (ratio None -> no evidence this call).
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
# PART 3: financials_income_store.get(ticker, info=None) lazy re-check.
# ======================================================================
print("PART 3: financials_income_store lazy re-check of stored 'skip' entries")

os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL  # fresh store dir for this part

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
# A second get() call must NOT re-trigger the recheck (the re-saved
# entry's own fx_decision is no longer "skip").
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

# [3c] info lacking usable currency/totalRevenue -> "do not value from
# that entry" - get() returns None.
fis.save("NOINFOSTORE", _fres_raw_income, currency="GBP", source="yfinance",
         currency_converted=True, fx_decision="skip")
check("[3c] info=None (old default behavior) returns the entry unchanged, no recheck",
      fis.get("NOINFOSTORE") is not None and fis.get("NOINFOSTORE").get("fx_decision") == "skip")
check("[3c] info given but missing totalRevenue -> get() returns None (unverifiable)",
      fis.get("NOINFOSTORE", info={"financialCurrency": "USD", "currency": "GBP"}) is None)
check("[3c] info given but missing currency fields entirely -> get() returns None",
      fis.get("NOINFOSTORE", info={"totalRevenue": _FRES_INFO_REV}) is None)

# [3d] a stored "convert" entry is NEVER re-checked, with or without info.
fis.save("CONVSTORE", _mk_income_df(1_000_000.0), currency="USD", source="yfinance",
         currency_converted=True, fx_decision="convert")
with mock.patch.object(fve, "verify_statement_currency",
                        side_effect=AssertionError("must never re-check a 'convert' entry")):
    _conv_with_info = fis.get("CONVSTORE", info={"financialCurrency": "TWD", "currency": "USD",
                                                   "totalRevenue": 1.0})
check("[3d] a 'convert' entry is returned as-is, never re-verified regardless of info",
      _conv_with_info is not None and _conv_with_info.get("fx_decision") == "convert")

# [3e] wiring - deep_dive_engine.py and nightly_scan.py now pass
# info=info at their own financials-mode get() call sites.
_dd_src = inspect.getsource(dd.analyze)
check("deep_dive_engine.py: financials-mode get() call passes info=info",
      "financials_income_store.get(ticker, info=info)" in _dd_src)
_ns_src = inspect.getsource(ns.analyze_ticker_lite)
check("nightly_scan.py: financials-mode get() call passes info=info",
      "financials_income_store.get(ticker, info=info)" in _ns_src)

print("[task103_part3_lazy_recheck] financials_income_store.get(ticker, info=info) "
      "correctly re-verifies a stored 'skip' entry against the current rule with no "
      "new fetch, converts+resaves when no longer 'skip', leaves a genuine skip (or a "
      "non-'skip' entry) untouched, and returns None when info can't support a "
      "re-check; both real call sites now pass info=info OK")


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
# PART 5: end-to-end regression - a CSL.AX-shaped bundle no longer
# reaches "skip" through the full fundamentals_data.get_bundle() ->
# auto_compounder_engine pipeline (confirms the new rule is wired all
# the way through, not just reachable at the unit level).
# ======================================================================
print("PART 5: end-to-end - CSL.AX-shaped bundle no longer 'skip's through get_bundle()")

_CSL_INFO = {
    "financialCurrency": "USD", "currency": "AUD",
    "sharesOutstanding": 452_000_000.0, "marketCap": 452_000_000.0 * 300.0,
    "totalRevenue": 15_797_000_192.0,
}
_CSL_RAW_INCOME = _mk_income_df(float(int(15_797_000_192.0 * 1.44)))  # round-integer
_CSL_RAW_CF = pd.DataFrame(
    {"2025-06-30": [2_332_000_000.0, -100_000_000.0]},
    index=["Operating Cash Flow", "Capital Expenditure"],
)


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
     mock.patch.object(fve, "fx_rate", return_value=(1.44, "live")):
    _mock_yf.Ticker.return_value = _FakeTicker(dict(_CSL_INFO), _CSL_RAW_INCOME, _CSL_RAW_CF)
    try:
        _csl_bundle = fundamentals_data.get_bundle("CSL103E2E", force_refresh=True)
    except TypeError:
        _csl_bundle = fundamentals_data.get_bundle("CSL103E2E")

_csl_fx_decision = ((_csl_bundle or {}).get("meta") or {}).get("fx_check", {}).get("decision")
check("end-to-end: CSL.AX-shaped bundle's own fx_check decision is NOT 'skip' "
      f"(got {_csl_fx_decision!r})", _csl_fx_decision != "skip")

print(f"[task103_part5_end_to_end] get_bundle() end-to-end: CSL.AX-shaped round-integer "
      f"statement correctly resolves to {_csl_fx_decision!r}, never 'skip' OK")


# ======================================================================
print(f"\nTASK 103 RESULTS: {passed} passed, {failed} failed")
if failed:
    print("\nSOME TASK 103 (NEAR-1 FX AMBIGUITY) FIXTURES FAILED")
    sys.exit(1)
else:
    print("\nALL TASK 103 (NEAR-1 FX AMBIGUITY) FIXTURES PASSED")
