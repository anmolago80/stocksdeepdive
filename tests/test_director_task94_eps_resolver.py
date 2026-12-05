"""
TASK 94 (Director-directed, owner-approved, 4 Dec 2026) - Compute EPS when
Yahoo omits the EPS rows (annual + quarterly), with a share-class/ADR guard.

ROOT CAUSE (confirmed live on KO via TASK 92b's own [eps_diag] log):
source=yfinance, 5 annual columns, 55 income rows, has_net_income=True,
but has_basic_eps=False and has_diluted_eps=False - Yahoo's income
statements no longer carry Basic/Diluted EPS rows for most yfinance
tickers. Every EPS reader in auto_compounder_engine.py that read that row
directly got nothing:
  - _eps_series() returned [] -> Earnings Trends/Retained Earnings by
    year/PE by year + PE averages/Value vs Book's own IV/BV all showed
    TTM only (or nothing);
  - the quarterly basic_eps reads inside _half_year_cumulative_ttm()/
    _eps_ttm() (_q_row_value/_sum_q_row keyed "basic_eps") failed too ->
    TTM EPS/Ratio P/(E-D)/Retained Earnings (TTM) fell back to info[
    "trailingEps"], flagged red *.

FIX: one shared per-column resolver (_resolve_eps_at_col/_resolve_eps_
sum), used by every annual AND quarterly basic_eps reader:
  1. The reported Basic EPS/Diluted EPS row at that column, if present
     and numeric - unchanged.
  2. Else Net Income Common Stockholders (fallback Net Income) /
     Diluted Average Shares (fallback Basic Average Shares), from the
     SAME column - NOT flagged.
  3. Else Net Income / today's sharesOutstanding - FLAGGED estimated
     (the same approximation this module's old EODHD-only branch used,
     now applied uniformly regardless of source).
  4. Missing net income (or, for tier 3, missing current shares) at a
     column -> (None, "none") - never guessed.
  5. TTM EPS = sum of the resolver's own per-quarter value over the
     last 4 (or 2 half-yearly) columns - flagged only if any quarter
     used tier 3.

EVERY basic_eps READER CHANGED (grep-confirmed, auto_compounder_engine.py):
  - _eps_series_detailed()/_eps_series() (NEW/rewritten) - annual,
    fiscal-years-only series. Every one of its ~10 existing callers
    (_normalized_eps, _avg_pe_4pt, _pe_avg_3y_by_eps, _value_created,
    _ten_year_retained, _build_earnings_trends) keeps working
    unmodified - _eps_series() kept its exact 2-tuple return shape.
  - _half_year_cumulative_ttm() (rewritten) - ASX-style half-yearly
    quarterly TTM reconstruction; now returns (value, flagged).
  - _eps_ttm() (rewritten) - the shared (value, flagged) TTM EPS every
    TTM-consuming metric uses (Retained Earnings TTM/Ratio P/(E-D)/
    Earning Yield/PE averages/Fair Value's PE-based methods) - also
    runs the new share-class/ADR guard here.
  - _metric() - new additive `extra_note` parameter (unused by any
    existing call site - zero behaviour change there).

SECTIONS THAT PREVIOUSLY SHOWED TTM-ONLY (empty _eps_series()) OR A RED
"*" ESTIMATE (eps_ttm_flagged) FOR A YFINANCE TICKER MISSING THE EPS ROW,
NOW FIXED: Earnings Trends (EPS by Year/EPS Growth by Year/PE Ratio by
Year, plus every "Ny Average Earnings"/"EPS SD"/Max/Min Earnings card),
Retained Earnings (EPS (TTM), Ratio P/(E-D), 10Y/2Y/5Y/TTM Retained
Earnings by year via _value_created()/_ten_year_retained()), PE Ratio
Average and PE Ratio Average 3 Years (_avg_pe_4pt()/_pe_avg_3y_by_eps()),
and (via _eps_ttm() feeding Fair Value's PE-based methods, and via IV/BV
depending on the site DCF) Value vs Book's own IV/BV metric and chart.
NO CHANGE to Value Score, DCF's own cash-flow-based method, quality,
scoring, rubric, cache keys, Top 200, or Rising Stars - none of those
read _eps_series()/_eps_ttm() at all.

Covers:
  PART 1: _resolve_eps_at_col() - reported row wins; tier-2 computed
          from avg shares (not flagged); only Basic Average Shares
          present (still used); no share rows at all -> tier-3 current
          shares (flagged); missing net income -> None; missing
          current shares with no avg-shares row -> None.
  PART 2: _resolve_eps_sum() - TTM = sum of 4 resolved quarters; flagged
          only when at least one quarter used tier 3; None when any
          quarter can't resolve at all.
  PART 3: KO-shaped end-to-end fixture (5 annual years, no EPS rows,
          Net Income Common Stockholders + Diluted Average Shares; 4
          discrete quarters, same shape) - _eps_series() returns 5
          real, unflagged years; _eps_ttm() = sum of the 4 quarters,
          NOT flagged; _avg_pe_4pt()/_pe_avg_3y_by_eps() populate (not
          None/not the bare trailingPE fallback); _build_retained_
          earnings()'s EPS (TTM)/Ratio P/(E-D) are correct and NOT
          flagged; _build_earnings_trends()'s series populate.
  PART 4: _half_year_cumulative_ttm() (ASX-style) through the resolver -
          tier-2 reconstruction, not flagged; tier-3 fallback, flagged.
  PART 5: share-class/ADR guard (_eps_basis_mismatch) - GOOGL-shaped
          (ratio ~1, not flagged), BRK-B-shaped (ratio ~1500, flagged),
          TSM-shaped ADR (ratio ~5, flagged), no trailingEps -> no
          guard at all (never divides by a missing value).
  PART 6: every other basic_eps reader still works against the KO-
          shaped fixture - _normalized_eps(), _value_created(),
          _ten_year_retained() all run without exception and use the
          real computed series (not an empty one).
  PART 7: _metric()'s new extra_note parameter is purely additive -
          every existing call shape (no extra_note passed) is
          unaffected; passing it appends to whatever comment resolves.

Full suite, 0 failures required alongside this file. Also re-verified:
tests/test_director_task92b_eps_diag_log.py (updated for the new
_log_eps_diag(ticker, bundle) signature) and the 10 other existing test
files that already exercise these functions (_eps_ttm/_eps_series/
_avg_pe_4pt/_pe_avg_3y_by_eps/_normalized_eps/_value_created) all still
pass unmodified.

Run: python3 tests/test_director_task94_eps_resolver.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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


import pandas as pd

import auto_compounder_engine as ace

# ======================================================================
# PART 1: _resolve_eps_at_col()
# ======================================================================
print("PART 1: _resolve_eps_at_col()")

_col = pd.Timestamp("2026-06-30")

# 1a: reported row wins even when avg-shares data is also present.
income_reported = pd.DataFrame(
    {_col: [1000.0, 400.0, 3.33]},
    index=["Net Income Common Stockholders", "Diluted Average Shares", "Basic EPS"],
)
v, m = ace._resolve_eps_at_col(income_reported, _col, current_shares=500.0)
check("1a: reported row wins", v == 3.33 and m == "reported")

# 1b: tier 2 - computed from diluted average shares, NOT flagged.
income_tier2 = pd.DataFrame(
    {_col: [1000.0, 400.0]}, index=["Net Income Common Stockholders", "Diluted Average Shares"],
)
v, m = ace._resolve_eps_at_col(income_tier2, _col, current_shares=500.0)
check("1b: tier 2 computed from diluted avg shares", abs(v - 2.5) < 1e-9 and m == "computed_avg_shares")

# 1c: falls back to plain "Net Income" when "Net Income Common
# Stockholders" isn't present.
income_tier2b = pd.DataFrame({_col: [1000.0, 400.0]}, index=["Net Income", "Diluted Average Shares"])
v, m = ace._resolve_eps_at_col(income_tier2b, _col, current_shares=500.0)
check("1c: falls back to plain Net Income", abs(v - 2.5) < 1e-9 and m == "computed_avg_shares")

# 1d: only Basic Average Shares present (no Diluted) - still used.
income_basic_only = pd.DataFrame({_col: [1000.0, 500.0]}, index=["Net Income", "Basic Average Shares"])
v, m = ace._resolve_eps_at_col(income_basic_only, _col, current_shares=999.0)
check("1d: Basic Average Shares used when Diluted is absent",
      abs(v - 2.0) < 1e-9 and m == "computed_avg_shares")

# 1e: no share rows at all -> tier 3, current shares, FLAGGED.
income_tier3 = pd.DataFrame({_col: [1000.0]}, index=["Net Income"])
v, m = ace._resolve_eps_at_col(income_tier3, _col, current_shares=500.0)
check("1e: tier 3 (current shares) when no avg-shares row exists",
      abs(v - 2.0) < 1e-9 and m == "computed_current_shares")

# 1f: missing net income -> None.
income_no_ni = pd.DataFrame({_col: [400.0]}, index=["Diluted Average Shares"])
v, m = ace._resolve_eps_at_col(income_no_ni, _col, current_shares=500.0)
check("1f: missing net income -> (None, 'none')", v is None and m == "none")

# 1g: no avg-shares row AND no current_shares passed -> None (never a
# guessed/zero value).
v, m = ace._resolve_eps_at_col(income_tier3, _col, current_shares=None)
check("1g: no avg shares, no current shares -> (None, 'none')", v is None and m == "none")

# 1h: missing column -> None.
v, m = ace._resolve_eps_at_col(income_tier2, pd.Timestamp("2099-01-01"), current_shares=500.0)
check("1h: missing column -> (None, 'none')", v is None and m == "none")

# 1i: empty/None income -> None, never raises.
v, m = ace._resolve_eps_at_col(pd.DataFrame(), _col, current_shares=500.0)
check("1i: empty income -> (None, 'none')", v is None and m == "none")
v, m = ace._resolve_eps_at_col(None, _col, current_shares=500.0)
check("1i: None income -> (None, 'none')", v is None and m == "none")

# ======================================================================
# PART 2: _resolve_eps_sum()
# ======================================================================
print("PART 2: _resolve_eps_sum()")

q1, q2, q3, q4 = (pd.Timestamp(d) for d in
                  ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31"])
income_q_tier2 = pd.DataFrame(
    {q1: [250.0, 100.0], q2: [260.0, 100.0], q3: [240.0, 100.0], q4: [250.0, 100.0]},
    index=["Net Income", "Diluted Average Shares"],
)
cols4 = [(q1, None), (q2, None), (q3, None), (q4, None)]
s, flagged = ace._resolve_eps_sum(income_q_tier2, cols4, current_shares=900.0)
check("2a: TTM sum = sum of 4 resolved quarters (2.5+2.6+2.4+2.5=10.0)",
      abs(s - 10.0) < 1e-9)
check("2b: not flagged when every quarter used tier 2", flagged is False)

income_q_mixed = pd.DataFrame(
    {q1: [250.0], q2: [260.0], q3: [240.0], q4: [250.0]}, index=["Net Income"],
)
s2, flagged2 = ace._resolve_eps_sum(income_q_mixed, cols4, current_shares=100.0)
check("2c: sum via tier 3 when no avg-shares row at all (4x2.5=10.0)", abs(s2 - 10.0) < 1e-9)
check("2d: flagged when quarters used tier 3", flagged2 is True)

income_q_partial = pd.DataFrame({q1: [250.0, 100.0], q2: [260.0, 100.0]}, index=["Net Income", "Diluted Average Shares"])
s3, flagged3 = ace._resolve_eps_sum(income_q_partial, cols4, current_shares=900.0)
check("2e: None when any quarter in the window can't resolve at all (missing q3/q4 columns)",
      s3 is None and flagged3 is False)

# ======================================================================
# PART 3: KO-shaped end-to-end fixture.
# ======================================================================
print("PART 3: KO-shaped end-to-end fixture")

_a_cols = [pd.Timestamp(d) for d in
           ["2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31", "2021-12-31"]]
_ko_income = pd.DataFrame(
    {
        _a_cols[0]: [1000.0, 400.0], _a_cols[1]: [900.0, 410.0], _a_cols[2]: [800.0, 420.0],
        _a_cols[3]: [700.0, 430.0], _a_cols[4]: [600.0, 440.0],
    },
    index=["Net Income Common Stockholders", "Diluted Average Shares"],
)
_q_cols = [pd.Timestamp(d) for d in ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31"]]
_ko_income_q = pd.DataFrame(
    {c: [250.0, 100.0] for c in _q_cols}, index=["Net Income Common Stockholders", "Diluted Average Shares"],
)
_ko_bundle = {
    "income": _ko_income, "income_q": _ko_income_q, "balance": pd.DataFrame(), "cashflow": pd.DataFrame(),
    "cashflow_q": pd.DataFrame(),
    "info": {"sharesOutstanding": 390.0, "currentPrice": 50.0},
    "prices_10y": {"dates": [], "prices": []}, "dividends": {"dates": [], "amounts": []},
    "meta": {"source": "yfinance", "statement_years": 5},
}

_ko_eps_series = ace._eps_series(_ko_bundle)
check("3a: _eps_series() returns 5 real fiscal years (not [])", len(_ko_eps_series) == 5)
check("3b: _eps_series() year-0 EPS = 1000/400 = 2.5",
      abs(_ko_eps_series[0][1] - 2.5) < 1e-9)
check("3c: _eps_series() every year has a real (non-None) value",
      all(v is not None for _, v in _ko_eps_series))

_ko_eps_series_detailed = ace._eps_series_detailed(_ko_bundle)
check("3d: every year used computed_avg_shares (tier 2), none reported/tier3",
      all(m == "computed_avg_shares" for _, _, m in _ko_eps_series_detailed))

_ko_ttm, _ko_ttm_flagged = ace._eps_ttm(_ko_bundle, ticker="KOFIX")
check("3e: TTM EPS = sum of the 4 quarters (4 x 2.5 = 10.0)", abs(_ko_ttm - 10.0) < 1e-9)
check("3f: TTM EPS is NOT flagged (every quarter used tier 2)", _ko_ttm_flagged is False)

check("3g: PE Ratio Average populates (not the bare trailingPE/None fallback)",
      ace._avg_pe_4pt(_ko_bundle) is not None)
check("3h: PE Ratio Average 3 Years populates", ace._pe_avg_3y_by_eps(_ko_bundle) is not None)

_ref = {}
_re_result = ace._build_retained_earnings(_ko_bundle, "KOFIX", _ref)
_re_by_label = {m["label"]: m for m in _re_result["metrics"]}
check("3i: Retained Earnings' EPS (TTM) = 10.0, NOT flagged",
      abs(_re_by_label["EPS (TTM)"]["values"]["KOFIX"] - 10.0) < 1e-9
      and _re_by_label["EPS (TTM)"]["flagged"] is False)
check("3j: Retained Earnings' Ratio P/(E-D) populates and is NOT flagged "
      "(EPS (TTM) and Dividend (TTM)=0 both real)",
      _re_by_label["Ratio P/(E-D)"]["values"]["KOFIX"] is not None
      and _re_by_label["Ratio P/(E-D)"]["flagged"] is False)

_et_result = ace._build_earnings_trends(_ko_bundle, "KOFIX", _ref)
_et_series = _et_result["series"].get("KOFIX", {})
check("3k: Earnings Trends' eps series populates with more than just TTM (6 points: TTM + 5 FY)",
      len(_et_series.get("eps", {}).get("values", [])) == 6)
check("3l: Earnings Trends' pe_ratio series populates too (at least the TTM point)",
      len(_et_series.get("pe_ratio", {}).get("values", [])) >= 1)

# ======================================================================
# PART 4: _half_year_cumulative_ttm() (ASX-style half-yearly reporter).
# ======================================================================
print("PART 4: _half_year_cumulative_ttm()")

_h_newest, _h_prior = pd.Timestamp("2026-06-30"), pd.Timestamp("2025-12-31")
_h_q_cols = [(_h_newest, _h_newest.date()), (_h_prior, _h_prior.date())]
_h_last_annual_end = pd.Timestamp("2025-06-30").date()  # ~365 days before newest -> full-year case

_h_income_tier2 = pd.DataFrame(
    {_h_newest: [500.0, 100.0], _h_prior: [480.0, 100.0]},
    index=["Net Income", "Diluted Average Shares"],
)
hv, hf = ace._half_year_cumulative_ttm(_h_income_tier2, _h_q_cols, _h_last_annual_end, current_shares=900.0)
check("4a: half-year cumulative TTM via tier 2 = newest column's own resolved value (5.0)",
      hv is not None and abs(hv - 5.0) < 1e-9)
check("4b: not flagged (both relevant columns used tier 2)", hf is False)

_h_income_tier3 = pd.DataFrame({_h_newest: [500.0], _h_prior: [480.0]}, index=["Net Income"])
hv2, hf2 = ace._half_year_cumulative_ttm(_h_income_tier3, _h_q_cols, _h_last_annual_end, current_shares=100.0)
check("4c: half-year cumulative TTM via tier 3 still resolves (5.0)",
      hv2 is not None and abs(hv2 - 5.0) < 1e-9)
check("4d: flagged when tier 3 was used", hf2 is True)

# ======================================================================
# PART 5: share-class/ADR guard (_eps_basis_mismatch).
# ======================================================================
print("PART 5: share-class/ADR guard")

check("5a: GOOGL-shaped (ratio ~1) -> not flagged", ace._eps_basis_mismatch(5.80, 5.75, ticker="GOOGL") is False)
check("5b: BRK-B-shaped (ratio ~1500) -> flagged", ace._eps_basis_mismatch(45000.0, 30.0, ticker="BRKB") is True)
check("5c: TSM-shaped ADR (ratio ~5 after FX) -> flagged",
      ace._eps_basis_mismatch(10.0, 2.0, ticker="TSM") is True)
check("5d: ratio exactly at the high boundary (1.5) is NOT a mismatch (strict >)",
      ace._eps_basis_mismatch(3.0, 2.0, ticker="X") is False)
check("5e: ratio exactly at the low boundary (0.67) is NOT a mismatch (strict <)",
      ace._eps_basis_mismatch(1.34, 2.0, ticker="X") is False)
check("5f: no trailingEps -> no guard at all (never divides by a missing value)",
      ace._eps_basis_mismatch(10.0, None, ticker="X") is False
      and ace._eps_basis_mismatch(10.0, 0, ticker="X") is False)
check("5g: no computed EPS -> no guard", ace._eps_basis_mismatch(None, 2.0, ticker="X") is False)

# _eps_ttm() end-to-end wiring of the guard: build a bundle whose TTM
# comes out computed, then give it a wildly mismatched trailingEps.
_adr_income = pd.DataFrame(
    {pd.Timestamp("2025-12-31"): [1000.0, 400.0]}, index=["Net Income", "Diluted Average Shares"],
)
_adr_income_q = pd.DataFrame(
    {c: [250.0, 100.0] for c in _q_cols}, index=["Net Income", "Diluted Average Shares"],
)
_adr_bundle = {
    "income": _adr_income, "income_q": _adr_income_q,
    "info": {"sharesOutstanding": 100.0, "trailingEps": 2.0},  # TTM will compute to 10.0 -> ratio 5.0
}
_adr_ttm, _adr_flagged = ace._eps_ttm(_adr_bundle, ticker="TSMFIX")
check("5h: _eps_ttm() still returns the computed TTM value unchanged (never rescaled)",
      abs(_adr_ttm - 10.0) < 1e-9)
check("5i: _eps_ttm() flags the result when the guard fires", _adr_flagged is True)

# ======================================================================
# PART 6: every other basic_eps reader still works against the
# KO-shaped fixture.
# ======================================================================
print("PART 6: every other basic_eps reader")

_norm = ace._normalized_eps(_ko_bundle)
check("6a: _normalized_eps() runs without exception and returns a dict", isinstance(_norm, dict))
check("6b: _normalized_eps()'s own value is a real number (not None)", _norm.get("value") is not None)

_vc = ace._value_created(_ko_bundle, retained_ttm=_ko_ttm, price_now=50.0)
check("6c: _value_created() runs without exception", _vc is None or isinstance(_vc, dict))

_tyr, _tyr_n, _tyr_estimated = ace._ten_year_retained(_ko_bundle)
check("6d: _ten_year_retained() uses the real 5-year series (n=5, not 0)", _tyr_n == 5)
check("6e: _ten_year_retained()'s value is real (not None)", _tyr is not None)

# ======================================================================
# PART 7: _metric()'s new extra_note is purely additive.
# ======================================================================
print("PART 7: _metric() extra_note is additive")

_m_no_note = ace._metric({}, "Retained Earnings", "EPS (TTM)", "X", 10.0, "cur", fallback_comment="base comment")
check("7a: no extra_note -> comment is unchanged", _m_no_note["comment"] == "base comment")

_m_with_note = ace._metric({}, "Retained Earnings", "EPS (TTM)", "X", 10.0, "cur",
                            fallback_comment="base comment", extra_note="extra fact.")
check("7b: extra_note is appended to the comment", _m_with_note["comment"] == "base comment extra fact.")

_m_note_only = ace._metric({}, "Retained Earnings", "EPS (TTM)", "X", 10.0, "cur", extra_note="only note.")
check("7c: extra_note alone (no base comment) becomes the whole comment",
      _m_note_only["comment"] == "only note.")

# ======================================================================
print(f"\n{passed} passed, {failed} failed")
if failed:
    sys.exit(1)
