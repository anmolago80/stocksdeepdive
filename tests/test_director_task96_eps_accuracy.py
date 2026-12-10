"""
TASK 96 (Director-directed, 10 Dec 2026) - EPS accuracy when Yahoo
withholds EPS (built on top of TASK 97's currency fix).

Verified (Director's own live evidence): WMS [eps_diag] 7-8 Dec shows
fy_methods=pe,pe,pe,pe (every fiscal year falls to the computed_period_
end_shares tier, TASK 94c). Yahoo's own reported basic EPS FY Mar23-26
= 6.16/6.52/5.81/5.48; the site showed 6.42/6.58/5.80/5.53 - closing
(year-end) shares alone understate the true weighted-average share
count for a steady-buyback company, overstating EPS.

Fixes:
  1. _period_end_shares_divisor() (new): the computed_period_end_shares
     tier's divisor is now the average of OPENING (the prior fiscal
     year's own closing balance) and CLOSING (this column's own
     period-end) "Ordinary Shares Number", when both are available -
     closing alone when opening is missing. Wired into _resolve_eps_
     at_col() without changing that function's own (value, method)
     return shape (every existing caller/test keeps working
     unmodified) - the divisor tag itself is exposed separately, for
     [eps_diag] logging only (item 6).
  2. Safeguard: a closing/opening ratio outside [0.67, 1.5] (reusing
     the SAME band the share-class/ADR guard already uses) means a
     split, merger or big one-off issuance happened during the year -
     averaging would misstate both halves, so this falls back to
     closing alone, tagged "close_jump".
  3. _normalized_eps()'s own median is now a TRUE median - an EVEN
     count of clean years averages the two middle values (WMS's own
     illustrative numbers: (5.80+6.42)/2 = 6.11, not the old code's
     6.42, which always picked the UPPER of the two middle values on
     an even count). Odd counts are unchanged (the exact middle value,
     same as before).
  4. Bug (verified live TSM 9 Dec 21:26 UTC): "[forward_eps] TSM
     rejected forwardEps=23.42 vs normalised EPS=1.36 (17.2x)" while
     [eps_diag] showed TSM's own share_factor=0.2000 - _normalized_
     eps() called _eps_series(bundle) with NO ticker, so the ADR
     share-count correction (TASK 94d) never applied to it, and
     _build_fair_value()'s PE Trailing/PE Forward/Equity 10y all drew
     on that uncorrected figure. `ticker` is now threaded through
     _normalized_eps() and every remaining caller of _eps_series()
     that wasn't already ticker-aware: _avg_pe_4pt(), _pe_avg_3y_by_
     eps(), and the two live call sites that previously omitted it
     (app.py's scanner EPS Base Source column, _build_fair_value()'s
     own trailing_eps/avg_pe/normalized_eps calls). Full grep of every
     _eps_series()/_eps_series_detailed() call site, reported here:
       - auto_compounder_engine._eps_series() itself (now ticker-aware,
         thin wrapper over _eps_series_detailed()).
       - auto_compounder_engine._eps_series_estimated() - ALREADY
         ticker-aware (TASK 94d), unchanged.
       - auto_compounder_engine._normalized_eps() - FIXED (this task).
       - auto_compounder_engine._eps_ttm_core()'s own comparison_basis
         fallback - ALREADY ticker-aware (TASK 94d), unchanged.
       - auto_compounder_engine._avg_pe_4pt() - FIXED (this task; also
         threads into its own _eps_ttm() call).
       - auto_compounder_engine._pe_avg_3y_by_eps() - FIXED (this task;
         also threads into its own _eps_ttm() call).
       - auto_compounder_engine._build_fair_value()'s own direct _eps_
         ttm()/_avg_pe_4pt()/_normalized_eps() calls - FIXED (this
         task; ticker was already a parameter of this function, simply
         never passed through to these three calls).
       - auto_compounder_engine._build_earnings_trends()'s own _avg_
         pe_4pt()/_pe_avg_3y_by_eps() calls - FIXED (this task; ticker
         was already a parameter of this function too).
       - app.py's scanner "EPS Base Source" column
         (auto_compounder_engine._normalized_eps(_scan_bundle)) - FIXED
         (this task; `ticker` is the scanner's own loop variable).
     fundamentals_data._log_eps_diag()'s own diagnostic calls to
     _resolve_eps_at_col()/_eps_ttm()/_eps_ttm_core() were ALREADY
     ticker-aware (TASK 94d) - unaffected by this task.
  5. INVESTIGATE FIRST (reported before fixing, per the Director's own
     instruction - see the session's report for the full write-up):
     WMS's TTM EPS (5.64 vs TradingView's 5.26) with q_eps_method=
     computed_current_shares and basis_check=ok. Code-level hypothesis
     (NOT verified against live data - this sandbox has no outbound
     network access to Yahoo): if TASK 94d's used_reported_ttm
     substitution did not fire, the displayed 5.64 is the genuinely
     COMPUTED quarterly sum, not trailingEps itself - and _EPS_
     NUMERATOR_LABELS = ("Net Income Common Stockholders", "Net
     Income")'s own fuzzy substring fallback (_find_row()) could, for
     a quarter missing both exact labels, match a "Net Income
     Continuous/Continuing Operations"-style row ahead of the true
     bottom-line "Net Income" row if it happens to sort earlier in
     that quarter's own index - inflating the EPS numerator (the
     Director's own hint: "continuing ops 435.75M vs NI 405.49M").
     This is the EXACT ambiguity fcf_valuation_engine._row_with_
     label()'s own docstring (Addendum 2 item 7) already flags as a
     risk for this same fallback pattern. No code fix applied for this
     item in this task - new [eps_diag] fields (used_reported_ttm,
     trailing_eps, q_ni_row, q_ni_value) let the Director confirm or
     rule this out against live WMS data directly.
  6. Log only: [eps_diag] gains eps_divisor=open_close_avg|close|
     close_jump|current (the latest annual column's own tier-3 sub-
     choice, mirroring eps_method's own "latest column" scope) plus
     the item-5 investigation fields (used_reported_ttm, trailing_eps,
     q_ni_row, q_ni_value) - never changes behaviour, print()-only.
ENGINE_VERSION 60 -> 61.

Covers:
  PART 1: _period_end_shares_divisor() - opening+closing average;
          missing opening -> closing alone; close/open ratio outside
          [0.67, 1.5] (both directions) -> close_jump safeguard; no
          closing figure at all -> (None, None).
  PART 2: _resolve_eps_at_col() integration - the tier-3 divisor fix
          flows through to the real EPS value (WMS-shaped synthetic
          fixture, not real WMS data - this sandbox can't fetch that).
  PART 3: _normalized_eps() TRUE median - WMS's own exact even-count
          numbers (6.11, not 6.42); an odd count is unchanged.
  PART 4: ticker threading - TSM-shaped fixture (share_factor=0.2,
          matching the Director's own live share_factor report):
          _normalized_eps(bundle) (no ticker) gives the old, wrong,
          per-local-share figure (1.36); _normalized_eps(bundle,
          ticker="TSM") gives the ADR-corrected ~6.8; a plausible
          forward EPS is wrongly rejected against the uncorrected
          figure and correctly accepted against the corrected one.
          _avg_pe_4pt()/_pe_avg_3y_by_eps() also ADR-correct when given
          a ticker.
  PART 5: [eps_diag] eps_divisor field (log-only).
  PART 6: no-buyback (stable shares, opening == closing) -> the new
          averaging is a no-op - EPS unchanged within 0.5% of the old
          closing-only figure (this is automatic: averaging two equal
          numbers returns that same number - not special-cased).
  PART 7: ENGINE_VERSION >= 61.

Full suite, 0 failures required alongside this file; re-run task94/
94a/94c/94d and task97 per the Director's own instruction.

Run: python3 tests/test_director_task96_eps_accuracy.py
"""
import io
import os
import sys
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd

import auto_compounder_engine as ace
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


def _balance_with_shares(pairs):
    """pairs: [(date_str, shares), ...]. One 'Ordinary Shares Number' row."""
    cols = {d: [v] for d, v in pairs}
    return pd.DataFrame(cols, index=["Ordinary Shares Number"])


# ======================================================================
# PART 1: _period_end_shares_divisor()
# ======================================================================
print("PART 1: _period_end_shares_divisor()")

# Opening (one year before the column's own date) and closing both
# present, no structural jump -> true average.
_bal_normal = _balance_with_shares([("2026-03-31", 90.0), ("2025-03-31", 100.0)])
d, tag = ace._period_end_shares_divisor(_bal_normal, "2026-03-31")
check("1a: opening+closing average = (100+90)/2 = 95.0", d == 95.0)
check("1a: tag is 'open_close_avg'", tag == "open_close_avg")

# Missing opening (no balance column one year prior) -> closing alone.
_bal_no_opening = _balance_with_shares([("2026-03-31", 90.0)])
d2, tag2 = ace._period_end_shares_divisor(_bal_no_opening, "2026-03-31")
check("1b: no opening available -> divisor is closing alone (90.0)", d2 == 90.0)
check("1b: tag is 'close'", tag2 == "close")

# Split-shaped: opening is 2x closing (ratio 0.5 < 0.67) -> close_jump,
# closing alone, NOT averaged.
_bal_split = _balance_with_shares([("2026-03-31", 100.0), ("2025-03-31", 200.0)])
d3, tag3 = ace._period_end_shares_divisor(_bal_split, "2026-03-31")
check("1c: split-shaped (opening 2x closing) -> divisor is closing alone (100.0)", d3 == 100.0)
check("1c: tag is 'close_jump'", tag3 == "close_jump")

# Big issuance: closing is 2x opening (ratio 2.0 > 1.5) -> close_jump too.
_bal_issue = _balance_with_shares([("2026-03-31", 100.0), ("2025-03-31", 50.0)])
d4, tag4 = ace._period_end_shares_divisor(_bal_issue, "2026-03-31")
check("1d: big issuance (closing 2x opening) -> divisor is closing alone (100.0)", d4 == 100.0)
check("1d: tag is 'close_jump'", tag4 == "close_jump")

# share_factor applied to the FINAL divisor (opening/closing average
# case), not before - ratio check is unaffected by a constant factor.
d5, tag5 = ace._period_end_shares_divisor(_bal_normal, "2026-03-31", share_factor=0.5)
check("1e: share_factor applied to the averaged divisor (95.0 * 0.5 = 47.5)", d5 == 47.5)
check("1e: tag unaffected by share_factor", tag5 == "open_close_avg")

# No closing figure at all -> (None, None), tier doesn't fire.
d6, tag6 = ace._period_end_shares_divisor(None, "2026-03-31")
check("1f: no balance_df at all -> (None, None)", d6 is None and tag6 is None)
d7, tag7 = ace._period_end_shares_divisor(_balance_with_shares([("2099-01-01", 5.0)]), "2026-03-31")
check("1g: no balance column within the match window -> (None, None)", d7 is None and tag7 is None)

print("[task96_part1_period_end_shares_divisor] opening/closing averaging, the missing-"
      "opening fallback, and the close_jump safeguard (both directions) all behave exactly "
      "per the Director's own spec OK")


# ======================================================================
# PART 2: _resolve_eps_at_col() integration (WMS-shaped synthetic -
# this sandbox has no live network access to fetch real WMS data).
# ======================================================================
print("PART 2: _resolve_eps_at_col() integration")

_wms_income = pd.DataFrame({"2026-03-31": [950.0]}, index=["Net Income"])
_wms_balance = _balance_with_shares([("2026-03-31", 90.0), ("2025-03-31", 100.0)])
v, m = ace._resolve_eps_at_col(_wms_income, "2026-03-31", current_shares=500.0, balance_df=_wms_balance)
check("2a: EPS = NI / averaged divisor = 950 / 95 = 10.0 (method computed_period_end_shares)",
      v == 10.0 and m == "computed_period_end_shares")
_old_closing_only = 950.0 / 90.0
check(f"2b: the OLD closing-only figure ({_old_closing_only:.4f}) would have OVERSTATED EPS "
      f"vs the new, correctly-averaged 10.0 - exactly the WMS-shaped overstatement pattern",
      v < _old_closing_only)

# Missing opening -> same as the pre-TASK-96 behaviour (closing alone).
_wms_balance_no_open = _balance_with_shares([("2026-03-31", 90.0)])
v2, m2 = ace._resolve_eps_at_col(_wms_income, "2026-03-31", current_shares=500.0, balance_df=_wms_balance_no_open)
check("2c: missing opening -> EPS = 950/90 (closing alone), method unchanged",
      abs(v2 - _old_closing_only) < 1e-9 and m2 == "computed_period_end_shares")

# Split-shaped -> closing alone (not averaged).
_wms_balance_split = _balance_with_shares([("2026-03-31", 90.0), ("2025-03-31", 300.0)])
v3, m3 = ace._resolve_eps_at_col(_wms_income, "2026-03-31", current_shares=500.0, balance_df=_wms_balance_split)
check("2d: split-shaped balance -> EPS = 950/90 (closing alone, NOT averaged with the "
      "distorted opening figure)", abs(v3 - _old_closing_only) < 1e-9)

print("[task96_part2_resolve_eps_at_col_integration] the tier-3 divisor fix flows through "
      "_resolve_eps_at_col()'s own real EPS computation exactly as designed OK")


# ======================================================================
# PART 3: _normalized_eps() TRUE median
# ======================================================================
print("PART 3: _normalized_eps() TRUE median")


def _mk_reported_income(eps_values):
    """A reported-EPS income statement, most-recent-first columns, with
    FLAT Operating Income/D&A (no one-off distortion ever detected) -
    same convention as tests/test_eps_oneoff_normalisation.py's own
    _mk_income_df()."""
    n = len(eps_values)
    cols = {}
    for i in range(n):
        cols[f"202{6 - i}-06-30"] = [eps_values[i], 500.0, 50.0]
    return pd.DataFrame(cols, index=["Diluted EPS", "Operating Income", "Reconciled Depreciation"])


# WMS's own exact illustrative numbers - an EVEN count (4) of clean years.
_wms_median_income = _mk_reported_income([6.42, 6.58, 5.80, 5.53])
_wms_normalized = ace._normalized_eps({"income": _wms_median_income, "info": {}, "income_q": None})
check("3a: TRUE median of [5.53, 5.80, 6.42, 6.58] = (5.80+6.42)/2 = 6.11, NOT 6.42",
      abs(_wms_normalized["value"] - 6.11) < 1e-9)
check("3a: source is median5_clean", _wms_normalized["source"] == "median5_clean")

# Odd count (3) is completely unchanged - the exact middle value.
_odd_income = _mk_reported_income([6.42, 6.58, 5.80])
_odd_normalized = ace._normalized_eps({"income": _odd_income, "info": {}, "income_q": None})
check("3b: ODD count median of [5.80, 6.42, 6.58] is the middle value 6.42 - unchanged "
      "behaviour for an odd count", _odd_normalized["value"] == 6.42)

print("[task96_part3_true_median] _normalized_eps() now computes a TRUE median on an even "
      "count of clean years, while an odd count is completely unaffected OK")


# ======================================================================
# PART 4: ticker threading (TSM-shaped, share_factor=0.2 matching the
# Director's own live [eps_diag] report)
# ======================================================================
print("PART 4: ticker threading - TSM-shaped ADR correction")

_TSM_LOCAL_SHARES = 5000.0   # Taiwan-listed share count (balance sheet)
_TSM_ADR_SHARES = 1000.0     # info["sharesOutstanding"] - the ADR-equivalent count
_TSM_NI = 6800.0
# 3 identical fiscal years (flat NI/shares, no one-off distortion) so
# _normalized_eps() has enough clean years (>= EPS_ONEOFF_MIN_CLEAN_
# YEARS) to produce a "median5_clean" value rather than falling
# through to the (here, absent) TTM fallback - each year's own date
# matches its own balance-sheet column, so all 3 genuinely resolve via
# tier 3 with the SAME divisor.
_tsm_income = pd.DataFrame(
    {"2026-12-31": [_TSM_NI], "2025-12-31": [_TSM_NI], "2024-12-31": [_TSM_NI]},
    index=["Net Income"],
)
_tsm_balance = _balance_with_shares([
    ("2026-12-31", _TSM_LOCAL_SHARES), ("2025-12-31", _TSM_LOCAL_SHARES), ("2024-12-31", _TSM_LOCAL_SHARES),
])
_tsm_bundle = {
    "income": _tsm_income, "income_q": None, "balance": _tsm_balance,
    "info": {
        "currency": "USD", "financialCurrency": "TWD",
        "sharesOutstanding": _TSM_ADR_SHARES, "currentPrice": 180.0,
    },
}

_tsm_factor = ace._adr_share_factor("TSM", _tsm_bundle["info"], _tsm_balance)
check("4a: fixture sanity - _adr_share_factor() = 1000/5000 = 0.2000 (matches the "
      f"Director's own live share_factor=0.2000 report, got {_tsm_factor:.4f})",
      abs(_tsm_factor - 0.2) < 1e-9)

_tsm_normalized_no_ticker = ace._normalized_eps(_tsm_bundle)
_tsm_normalized_with_ticker = ace._normalized_eps(_tsm_bundle, ticker="TSM")
check("4b: WITHOUT ticker (the bug) - normalised EPS is the uncorrected, per-local-share "
      f"figure 6800/5000 = 1.36, got {_tsm_normalized_no_ticker['value']}",
      abs(_tsm_normalized_no_ticker["value"] - 1.36) < 1e-9)
check("4c: WITH ticker='TSM' (the fix) - normalised EPS is ADR-corrected, "
      f"6800/(5000*0.2) = 6.8, got {_tsm_normalized_with_ticker['value']}",
      abs(_tsm_normalized_with_ticker["value"] - 6.8) < 1e-9)

# A plausible forward EPS (close to the TRUE ~6.8 figure) is wrongly
# rejected against the uncorrected 1.36, and correctly accepted against
# the ADR-corrected 6.8 - implausible_forward_eps_ratio() directly.
_plausible_forward_eps = 7.5
check("4d: a plausible forwardEps=7.5 is WRONGLY flagged implausible against the "
      "uncorrected base_eps=1.36 (the bug)",
      ace.implausible_forward_eps_ratio(_plausible_forward_eps, _tsm_normalized_no_ticker["value"]))
check("4e: the SAME forwardEps=7.5 is CORRECTLY accepted against the ADR-corrected "
      "base_eps=6.8 (the fix)",
      not ace.implausible_forward_eps_ratio(_plausible_forward_eps, _tsm_normalized_with_ticker["value"]))

# _eps_series()/_avg_pe_4pt()/_pe_avg_3y_by_eps() all ADR-correct too.
_tsm_series_no_ticker = ace._eps_series(_tsm_bundle)
_tsm_series_with_ticker = ace._eps_series(_tsm_bundle, ticker="TSM")
check("4f: _eps_series() without ticker stays uncorrected (1.36)",
      abs(_tsm_series_no_ticker[0][1] - 1.36) < 1e-9)
check("4g: _eps_series() with ticker is ADR-corrected (6.8)",
      abs(_tsm_series_with_ticker[0][1] - 6.8) < 1e-9)

_tsm_bundle_for_pe = dict(_tsm_bundle)
# No trailingEps in info (so _avg_pe_4pt()'s own TTM leg - unaffected
# by the ADR correction either way, since trailingEps is already
# quote-level/ADR-share-based - is skipped, isolating this check to
# the 3 fiscal-year legs this task actually changes). A flat monthly
# price series spanning all 3 fiscal years lets _year_end_prices()
# resolve each fiscal year's own label to a price.
_tsm_bundle_for_pe["prices_10y"] = {
    "dates": ["2023-06-30", "2024-06-30", "2024-12-31", "2025-06-30", "2025-12-31", "2026-06-30", "2026-12-31"],
    "prices": [180.0] * 7,
}
_avg_pe_no_ticker = ace._avg_pe_4pt(_tsm_bundle_for_pe)
_avg_pe_with_ticker = ace._avg_pe_4pt(_tsm_bundle_for_pe, ticker="TSM")
check("4h: _avg_pe_4pt() resolves to a real number both with and without ticker",
      _avg_pe_no_ticker is not None and _avg_pe_with_ticker is not None)
check("4h2: _avg_pe_4pt() PE is 5x LOWER with ticker (ADR-corrected EPS is 5x the "
      "uncorrected figure, same price - PE = price/EPS moves inversely)",
      abs(_avg_pe_no_ticker / _avg_pe_with_ticker - 5.0) < 1e-6)

_pe3y_no_ticker = ace._pe_avg_3y_by_eps(_tsm_bundle_for_pe)
_pe3y_with_ticker = ace._pe_avg_3y_by_eps(_tsm_bundle_for_pe, ticker="TSM")
check("4i: _pe_avg_3y_by_eps() resolves both with and without ticker, no crash",
      _pe3y_no_ticker is not None and _pe3y_with_ticker is not None)
check("4j: _pe_avg_3y_by_eps() differs with vs without ticker (ADR correction applied)",
      _pe3y_no_ticker != _pe3y_with_ticker)

print("[task96_part4_ticker_threading] _normalized_eps()/_eps_series()/_avg_pe_4pt()/"
      "_pe_avg_3y_by_eps() all correctly apply the ADR share-count correction once given "
      "a ticker, matching the Director's own live TSM evidence (share_factor=0.2000, "
      "1.36 -> 6.8) exactly, and a plausible forward EPS is no longer wrongly rejected OK")


# ======================================================================
# PART 5: [eps_diag] eps_divisor field (log-only)
# ======================================================================
print("PART 5: [eps_diag] eps_divisor field")


def _diag_bundle(income, balance=None, income_q=None, info=None):
    return {
        "income": income, "income_q": income_q, "balance": balance,
        "info": info or {}, "meta": {"source": "yfinance", "statement_years": 1},
    }


_buf = io.StringIO()
with redirect_stdout(_buf):
    fd._log_eps_diag("WMSDIAGTEST", _diag_bundle(_wms_income, _wms_balance))
_line = next(l for l in _buf.getvalue().splitlines() if l.startswith("[eps_diag] WMSDIAGTEST"))
check("5a: eps_divisor=open_close_avg for the WMS-shaped opening+closing fixture",
      "eps_divisor=open_close_avg" in _line)
check("5a: eps_method=computed_period_end_shares (sanity)", "eps_method=computed_period_end_shares" in _line)

_buf2 = io.StringIO()
with redirect_stdout(_buf2):
    fd._log_eps_diag("WMSDIAGTEST2", _diag_bundle(_wms_income, _wms_balance_no_open))
_line2 = next(l for l in _buf2.getvalue().splitlines() if l.startswith("[eps_diag] WMSDIAGTEST2"))
check("5b: eps_divisor=close when opening is missing", "eps_divisor=close" in _line2)

_buf3 = io.StringIO()
with redirect_stdout(_buf3):
    fd._log_eps_diag("WMSDIAGTEST3", _diag_bundle(_wms_income, _wms_balance_split))
_line3 = next(l for l in _buf3.getvalue().splitlines() if l.startswith("[eps_diag] WMSDIAGTEST3"))
check("5c: eps_divisor=close_jump for the split-shaped balance", "eps_divisor=close_jump" in _line3)

# current_shares-only tier (no balance at all) -> eps_divisor=current.
_buf4 = io.StringIO()
with redirect_stdout(_buf4):
    fd._log_eps_diag("WMSDIAGTEST4", _diag_bundle(_wms_income, None, info={"sharesOutstanding": 500.0}))
_line4 = next(l for l in _buf4.getvalue().splitlines() if l.startswith("[eps_diag] WMSDIAGTEST4"))
check("5d: eps_divisor=current when the latest column falls to tier 4 (no period-end shares)",
      "eps_divisor=current" in _line4)
check("5d: eps_method=computed_current_shares (sanity)", "eps_method=computed_current_shares" in _line4)

# A reported-EPS fixture (no tier-3/4 at all) -> eps_divisor=None.
_reported_income = pd.DataFrame({"2026-12-31": [5.0]}, index=["Diluted EPS"])
_buf5 = io.StringIO()
with redirect_stdout(_buf5):
    fd._log_eps_diag("WMSDIAGTEST5", _diag_bundle(_reported_income))
_line5 = next(l for l in _buf5.getvalue().splitlines() if l.startswith("[eps_diag] WMSDIAGTEST5"))
check("5e: eps_divisor=None for a reported-EPS fixture (neither tier fired)",
      "eps_divisor=None" in _line5)

# The item-5 investigation fields are present and space-free (never
# corrupt the existing simple key=value space-split parser).
check("5f: used_reported_ttm= field present", "used_reported_ttm=" in _line)
check("5f: trailing_eps= field present", "trailing_eps=" in _line)
check("5f: q_ni_row= field present", "q_ni_row=" in _line)
check("5f: q_ni_value= field present", "q_ni_value=" in _line)
for _tok in _line.split(" ")[2:]:  # skip the "[eps_diag]" tag and the bare ticker token
    check(f"5g: every eps_diag token is a clean key=value pair ('{_tok}')", "=" in _tok)

# q_ni_row names the row _EPS_NUMERATOR_LABELS actually resolved to,
# with spaces replaced by underscores (never raw spaces, which would
# corrupt the parser) - item 5's own diagnostic purpose.
_q_income = pd.DataFrame({"2026-09-30": [405.49]}, index=["Net Income"])
_buf6 = io.StringIO()
with redirect_stdout(_buf6):
    fd._log_eps_diag("QNITEST", _diag_bundle(_wms_income, _wms_balance, income_q=_q_income))
_line6 = next(l for l in _buf6.getvalue().splitlines() if l.startswith("[eps_diag] QNITEST"))
check("5h: q_ni_row=Net_Income (spaces replaced with underscores, no raw space)",
      "q_ni_row=Net_Income " in _line6)
check("5i: q_ni_value=405.49 (the real resolved row's own value)", "q_ni_value=405.49" in _line6)

print("[task96_part5_eps_diag_divisor_field] [eps_diag] correctly logs eps_divisor for "
      "every tier-3 sub-choice plus tier 4 and the no-tier-3/4 case, and the new item-5 "
      "investigation fields are present and parser-safe OK")


# ======================================================================
# PART 6: no-buyback company (stable shares) -> unchanged within 0.5%
# ======================================================================
print("PART 6: no-buyback company (stable shares) regression")

_stable_balance = _balance_with_shares([("2026-03-31", 100.0), ("2025-03-31", 100.0)])
v_stable, m_stable = ace._resolve_eps_at_col(
    pd.DataFrame({"2026-03-31": [1000.0]}, index=["Net Income"]),
    "2026-03-31", current_shares=500.0, balance_df=_stable_balance,
)
_old_stable = 1000.0 / 100.0
check("6a: opening == closing (no buyback/issuance) -> averaging is a no-op, EPS "
      "unchanged (10.0 either way)", abs(v_stable - _old_stable) / _old_stable < 0.005)
check("6a: method is computed_period_end_shares (sanity)", m_stable == "computed_period_end_shares")

print("[task96_part6_no_buyback_regression] a company with genuinely stable shares "
      "outstanding sees its EPS unchanged within 0.5% - the averaging fix is a pure no-op "
      "when opening and closing happen to match OK")


# ======================================================================
# PART 7: ENGINE_VERSION bump
# ======================================================================
print("PART 7: ENGINE_VERSION bump")

check("7: ENGINE_VERSION >= 61 (bumped from 60 for TASK 96's divisor/median/ADR fixes)",
      ace.ENGINE_VERSION >= 61)


print(f"\n{passed} passed, {failed} failed")
sys.exit(0 if failed == 0 else 1)
