"""
TASK 94d (Director-directed, owner priority, 4 Dec 2026 - this is the
message that REPLACED all earlier TASK 94d messages/add-ons a SECOND
time, adding item 2/ADR and expanding item 5's logging on top of the
three fixes below) - against the live-verified TASK 94c evidence
(period-end shares works on home listings RY.TO/BHP.AX/SAN.PA/ULVR.L/
7203.T/SAP.DE/WMS):

PROBLEM 1 - TTM EPS still red: _eps_ttm_core() sums quarters via the
shared EPS resolver (TASK 94). This codebase has no quarterly balance
sheet (TASK 94c), so a quarter with no reported EPS/avg-shares row and
no matching period-end balance date ALWAYS falls to "computed_current_
shares" - which flagged the whole TTM figure red even though Railway
DOES receive info["trailingEps"] from Yahoo (unlike the withheld
per-share statement rows TASK 94c's own [eps_raw]/[eps_raw_full]
evidence covers).

PROBLEM 2 - Retained Earnings "NY*" bar wrong (CONFIRMED BUG, verified
on WMS): _value_created()'s shallow-depth cumulative bar summed EVERY
available FY, including the OLDEST one, but anchored its own price
window at that SAME oldest FY's own year-end - one year short of what
the sum actually covered (the same mismatch class B2.2 already fixed
in _fy_window()). WMS: old "4Y*" summed FY2023 (Apr22-Mar23) into
retained earnings (~26.3) while the window caption said "Mar 2023 ->
today" - FY2023's own contribution to the sum had no price movement
behind it at all. Correct retained = 20.4, value created ~1.75 (the
site showed ~1.4).

PROBLEM 3 - red is the wrong signal for "estimated": red already means
negative/bad throughout this app (EPS Growth/FCF Growth/Book Value
Growth's own diverging red/green bars, band_gauge()'s own scalar
flag). TASK 94a's own red recolour for an "estimated" (not necessarily
bad) point was misleading, and on the Value Created chart it could
turn BOTH bar traces red regardless of either one's own sign (visible
on WMS's Retained Earnings tab).

FIX 1 (_eps_ttm_core(), auto_compounder_engine.py):
  1. If the quarterly sum (or half-year reconstruction) is flagged
     ONLY because a quarter used "computed_current_shares" (NOT a
     short window, NOT stale annual data) and info["trailingEps"] is
     present, DISPLAY trailingEps instead of the current-shares sum,
     and do NOT flag it for that reason. New 4th return value
     `used_reported_ttm` (was a 3-tuple, now 4) signals this to
     _build_retained_earnings()'s own note logic; _eps_ttm() (the
     2-tuple wrapper) is unchanged - it just discards the new value.
  2. The share-class/ADR basis-mismatch guard still compares the
     GENUINELY COMPUTED quarterly sum (`computed_basis`, tracked
     separately from the now-possibly-overridden `value`) against
     trailingEps - never trailingEps against itself. A real mismatch
     (e.g. BRK-B-shaped, computed sum ~1/1500 of trailingEps) still
     flags red exactly as before.
  3. Unchanged: a short window or stale annual data still flags red,
     even when the only alternative path would have been this new
     rule; a quarter resolved via the reported/avg-shares/period-end
     tiers is summed as before (this rule only ever fires when at
     least one quarter fell all the way to tier 4); the half-yearly
     (ASX-style) reconstruction path gets the identical rule.
  4. _build_retained_earnings()'s "EPS (TTM)" note: "Yahoo's reported
     trailing EPS." when rule 1 applies (and the basis-mismatch note
     doesn't already take priority).
FIX 1b/ITEM 2 (ADR share factor - regression from TASK 94c, verified
live TSM 4 Dec 2026 ~18:03 UTC): a US-listed ADR's balance sheet still
reports the LOCAL market's own "Ordinary Shares Number" (TSM: Taiwan,
~25.9B) while info["sharesOutstanding"] already reflects the ADR-
equivalent count (~5.19B, 1 ADR = 5 ordinary shares) - tier 3's own
divisor (TASK 94c) needs correcting by that ratio or every affected
ADR's yearly EPS (and any TTM/half-year figure that falls through the
same tier) comes out ~5x too low, unflagged. New _adr_share_factor(
ticker, info, balance_df): 1.0 (no-op) unless ALL of - no exchange
suffix (US-listed), info["currency"]=="USD", info["financialCurrency"]
!="USD", ticker not in share_class_engine.SHARE_CLASS_PAIRS (that's a
SEPARATE, already-handled same-currency mechanism, never an ADR
ratio), and sharesOutstanding/latest-annual-Ordinary-Shares-Number
falls outside [0.9, 1.1] (near 1.0 is ordinary drift, not an ADR).
Threaded into _resolve_eps_at_col()'s tier-3 divisor, and through
every caller that reaches it (_resolve_eps_sum, _half_year_cumulative_
ttm, _eps_series_detailed, _eps_ttm_core) - every one keeps its
existing 2-arg call sites working via a default share_factor=1.0.
ITEM 2c: the existing share-class/ADR basis guard only ever compared
_eps_ttm_core()'s own TTM-basis figure against trailingEps - a ticker
whose quarterly data resolves cleanly while its annual data ALONE is
mismatched would never trip it. _eps_series_estimated() now ALSO runs
the same guard directly against the latest fiscal year's own resolved
value; if THAT fires, every fiscal year is marked estimated too.
FIX 2 (_value_created(), auto_compounder_engine.py, shallow-depth
branch): sum eps_series[:-1] (every FY except the oldest) + TTM, per
the existing _ttm_overlaps_latest_fy rule - start_price stays at
eps_series[-1]'s own year-end (unchanged - it was always the right
anchor, just paired with the wrong sum), label "{n_avail-1}Y*", guard
changed from "n_avail > 2" to "n_avail > 3" so it's skipped outright
when the new label would be "2Y*" (a confusing near-duplicate of the
already-separate "2Y" bar). "_years_available" (the UI's own "*
cumulative over N years..." caption) now reports n_avail-1 to match.
1Y, 2Y, _fy_window(), and the >=10-year branch are completely
untouched. Window caption text itself is unchanged (same anchor).

FIX 3 (compounder_ui.py - _cp_starred_labels_and_colors/_cp_year_bar_
chart/_cp_pe_ratio_chart/_cp_value_created_chart): an estimated bar
keeps its own series' NORMAL colour (retained #94a3b8, value created
#2dd4bf, EPS #2dd4bf, PE its normal colour) and instead gets marker_
pattern_shape="/" (diagonal hatching), plus the existing "*" label -
never recoloured. Legend shows normal colours. band_gauge's own
scalar red/asterisk convention is completely untouched.

ENGINE_VERSION 58 -> 59 (ONE bump for the whole task - a real value/
flag/note/colour change for every affected ticker).

Covers:
  PART 1: MCD-shaped (no quarterly EPS/avg-shares row, trailingEps
          present) -> TTM = trailingEps, NOT flagged, used_reported_
          ttm=True.
  PART 2: trailingEps missing -> falls back to the current-shares sum,
          flagged red, exactly as before this task.
  PART 3: BRK-B-shaped (computed sum ~1/1500 of trailingEps) -> TTM
          displayed = trailingEps, but basis_mismatch=True (compares
          the REAL computed sum, not trailingEps against itself) and
          flagged red.
  PART 4: short_window still flags red even with trailingEps present
          (rule 1 never overrides a short window).
  PART 5: stale_annual path (no quarterly data at all, or quarterly
          not fresher than annual) is completely untouched by this
          task - still flags via stale_annual, not rule 1.
  PART 6: the half-yearly (ASX-style) reconstruction path gets the
          identical rule 1/2 treatment.
  PART 7: _build_retained_earnings()'s "EPS (TTM)" note reads "Yahoo's
          reported trailing EPS." when rule 1 applies, and the basis-
          mismatch note still takes priority over it when both could
          apply.
  PART 8: ENGINE_VERSION bumped to >= 59.
  PART 9: _eps_ttm() (the 2-tuple wrapper) still returns exactly
          (value, flagged) - callers across app.py/fundamentals_data.py
          are unaffected by the new 4-tuple.
  PART 10: _value_created()'s "NY*" fix - a WMS-shaped fixture (Mar
          year-end) reproducing the Director's own verified numbers
          exactly (retained=20.4, value_created=1.75, label "3Y*",
          window "Mar 2023 -> today"); a PEP-shaped fixture (Dec year-
          end) and an ASX-shaped fixture (Jun year-end) proving the
          fix generalises across fiscal year-end months; the n_avail
          <= 3 "skip if it duplicates 2Y" guard; 1Y/2Y values
          unchanged by this fix.
  PART 11: colours/patterns - an estimated bar keeps its own series'
          normal colour and gets marker_pattern_shape="/" (never red);
          a non-estimated bar is completely unaffected (normal colour,
          no pattern).
  PART 12: [eps_diag]'s new fy_methods= field (log-only add-on, 4 Dec
          2026) - the resolver's own method for EVERY annual column,
          newest first, abbreviated (rep/avg/pe/cur/non) - reproduces
          the Director's own example shape "pe,pe,pe,cur" exactly.
  PART 13: ADR share-count correction (item 2) - TSM-shaped (US-listed
          ADR, TWD financials) corrects tier 3's own divisor so FY EPS
          is no longer ~5x too low and is NOT flagged; HEI-shaped
          (USD/USD) and SHOP.TO-shaped (dot-suffixed listing) and a
          normal home listing all stay at factor=1, unchanged; missing
          sharesOutstanding and a known dual-class pair (BRK-B) also
          stay at factor=1. Item 2c: a mismatch confined to the latest
          fiscal year's own value (not the TTM figure) - which the
          pre-existing TTM-based guard alone does not catch - is
          caught by the new latest-FY-vs-trailingEps check, marking
          every fiscal year estimated once it fires.

Full suite, 0 failures required alongside this file, and
test_director_task92b_eps_diag_log.py/test_director_task94_eps_
resolver.py/test_director_task94a_eps_estimated_propagation.py/
test_director_task94c_eps_period_end_shares.py/test_b2_2_value_
created_periods.py/test_b2_3_ttm_growth_dedup.py and every ENGINE_
VERSION-asserting test file must still pass.

Run: python3 tests/test_director_task94d_trailing_eps_display.py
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

_MCD_ANNUAL_INCOME = pd.DataFrame(
    {
        pd.Timestamp("2022-12-31"): [8000.0],
        pd.Timestamp("2021-12-31"): [7500.0],
    },
    index=["Net Income"],
)
_MCD_Q_NO_EPS = pd.DataFrame(
    {
        pd.Timestamp("2023-09-30"): [1900.0], pd.Timestamp("2023-06-30"): [2000.0],
        pd.Timestamp("2023-03-31"): [1850.0], pd.Timestamp("2022-12-31"): [1950.0],
    },
    index=["Net Income"],
)


def _bundle(trailing_eps=None, shares=742.0, income=None, income_q=None, balance=None):
    info = {"currentPrice": 300.0, "sharesOutstanding": shares}
    if trailing_eps is not None:
        info["trailingEps"] = trailing_eps
    return {
        "income": income if income is not None else _MCD_ANNUAL_INCOME,
        "income_q": income_q if income_q is not None else _MCD_Q_NO_EPS,
        "balance": balance, "dividends": {"dates": [], "amounts": []}, "prices_10y": {},
        "info": info,
    }


# ======================================================================
# PART 1: MCD-shaped - trailingEps present, quarters have no EPS/avg-
# shares row and no matching balance -> TTM = trailingEps, NOT flagged.
# ======================================================================
print("PART 1: MCD-shaped - trailingEps displayed, not flagged")

# The quarterly NI sum (1900+2000+1850+1950)/742 shares = ~10.38 - a
# trailingEps genuinely close to that (10.0, ratio ~1.04) so the
# basis-mismatch guard stays quiet and rule 1's own "not flagged"
# behaviour is isolated cleanly (a mismatched trailingEps is PART 3's
# own, separate scenario).
_mcd_bundle = _bundle(trailing_eps=10.0)
value, flagged, basis_mismatch, used_reported_ttm = ace._eps_ttm_core(_mcd_bundle, ticker="MCD")
check("1a: TTM value is trailingEps itself (10.0), not the current-shares sum",
      value == 10.0)
check("1b: NOT flagged (rule 1 suppresses the current-shares-only flag)", flagged is False)
check("1c: used_reported_ttm=True", used_reported_ttm is True)
check("1d: basis_mismatch is False (trailingEps 10.0 is reasonably close to the real computed sum)",
      basis_mismatch is False)

# ======================================================================
# PART 2: trailingEps missing -> falls back to the current-shares sum, flagged.
# ======================================================================
print("PART 2: trailingEps missing - current-shares sum, flagged (unchanged)")

_no_trailing_bundle = _bundle(trailing_eps=None)
value2, flagged2, basis_mismatch2, used_reported_ttm2 = ace._eps_ttm_core(_no_trailing_bundle, ticker="MCD")
check("2a: TTM value is the current-shares sum (not None, not trailingEps - there is none)",
      value2 is not None)
check("2b: flagged=True (no trailingEps available to substitute)", flagged2 is True)
check("2c: used_reported_ttm=False (rule 1 never applied - no trailingEps)", used_reported_ttm2 is False)

# ======================================================================
# PART 3: BRK-B-shaped - computed sum wildly different from trailingEps
# -> TTM displayed = trailingEps, but basis_mismatch=True, flagged red.
# ======================================================================
print("PART 3: BRK-B-shaped - basis-mismatch guard still fires")

_brkb_q = pd.DataFrame(
    {
        pd.Timestamp("2023-09-30"): [3.0], pd.Timestamp("2023-06-30"): [2.8],
        pd.Timestamp("2023-03-31"): [2.9], pd.Timestamp("2022-12-31"): [2.7],
    },
    index=["Net Income"],
)
_brkb_annual = pd.DataFrame(
    {pd.Timestamp("2022-12-31"): [10.0], pd.Timestamp("2021-12-31"): [9.5]}, index=["Net Income"],
)
# shares=0.9 (BRK-A-shaped tiny share count) -> computed sum = (3.0+2.8+2.9+2.7)/0.9 = ~12.67,
# wildly different from a BRK-B-shaped trailingEps of 4.0 (ratio ~3.17). TASK 102C widened
# this guard's own band to [0.33, 3.0] (separate from _period_end_shares_divisor()'s own
# unrelated 0.67/1.5 share-count-jump band) - this fixture's ratio must stay outside the NEW,
# wider band for this check to still exercise a genuine basis mismatch.
_brkb_bundle = _bundle(trailing_eps=4.0, shares=0.9, income=_brkb_annual, income_q=_brkb_q)
value3, flagged3, basis_mismatch3, used_reported_ttm3 = ace._eps_ttm_core(_brkb_bundle, ticker="BRKB")
check("3a: TTM displayed value is trailingEps (4.0), not the mismatched computed sum",
      value3 == 4.0)
check("3b: basis_mismatch=True (the guard compared the REAL computed sum, not trailingEps "
      "against itself - a sum of ~12.67 vs trailingEps 4.0, ratio ~3.17, is outside the "
      "widened [0.33, 3.0] band)",
      basis_mismatch3 is True)
check("3c: flagged=True (the basis-mismatch guard still flags red on top of rule 1)",
      flagged3 is True)

# ======================================================================
# PART 4: short_window still flags red even with trailingEps present.
# ======================================================================
print("PART 4: short_window still flags red (rule 1 never overrides it)")

_short_q = pd.DataFrame(
    {pd.Timestamp("2023-09-30"): [1900.0], pd.Timestamp("2023-06-30"): [2000.0]}, index=["Net Income"],
)
_short_bundle = _bundle(trailing_eps=4.5, income_q=_short_q)
value4, flagged4, basis_mismatch4, used_reported_ttm4 = ace._eps_ttm_core(_short_bundle, ticker="MCD")
check("4a: a short window (only 2 of 4 needed quarters) still flags red",
      flagged4 is True)
check("4b: used_reported_ttm=False (rule 1 does not apply when the window is short)",
      used_reported_ttm4 is False)

# ======================================================================
# PART 5: stale_annual / no-fresher-quarterly-data path untouched.
# ======================================================================
print("PART 5: stale_annual path untouched by this task")

_stale_bundle = _bundle(trailing_eps=4.5, income_q=pd.DataFrame())
value5, flagged5, basis_mismatch5, used_reported_ttm5 = ace._eps_ttm_core(_stale_bundle, ticker="MCD")
check("5a: no quarterly data at all -> falls straight to the fallback/stale_annual path",
      value5 == 4.5)
check("5b: used_reported_ttm=False (this is the pre-existing stale_annual path, not rule 1)",
      used_reported_ttm5 is False)
# a_cols newest date (2022-12-31) is well over 365 days before "today" in this sandbox
# (running in 2026) -> stale_annual=True -> flagged=True.
check("5c: flagged reflects stale_annual (True - the annual data itself is old), untouched by rule 1",
      flagged5 is True)

# ======================================================================
# PART 6: half-yearly (ASX-style) reconstruction gets the identical rule.
# ======================================================================
print("PART 6: half-yearly (ASX-style) path gets the identical rule 1/2")

_half_annual = pd.DataFrame(
    {pd.Timestamp("2022-12-31"): [8000.0], pd.Timestamp("2021-12-31"): [7500.0]}, index=["Net Income"],
)
# Newest half-year column ~181 days after the last annual close (2022-12-31 + ~181d =
# 2023-07-01-ish) -> the "fresh interim, not yet closed" branch - needs a 3rd column for
# _reconstruct_interim(). No EPS/avg-shares row anywhere -> every column falls to current
# shares (no balance_df at all in this bundle).
_half_q = pd.DataFrame(
    {
        pd.Timestamp("2023-06-30"): [4200.0], pd.Timestamp("2022-12-31"): [8000.0],
        pd.Timestamp("2022-06-30"): [3900.0],
    },
    index=["Net Income"],
)
# The reconstructed interim (v_newest + (v_prior - v_prior_prior), all
# /742 shares) comes to ~11.19 - trailingEps close to that (11.0, ratio
# ~1.017) so the basis-mismatch guard stays quiet here too, isolating
# rule 1's own behaviour (same reasoning as PART 1's own trailingEps).
_half_bundle = _bundle(trailing_eps=11.0, income=_half_annual, income_q=_half_q)
value6, flagged6, basis_mismatch6, used_reported_ttm6 = ace._eps_ttm_core(_half_bundle, ticker="ASXCO")
check("6a: half-yearly reconstruction with trailingEps present -> displays trailingEps",
      value6 == 11.0)
check("6b: NOT flagged for the current-shares-only reason", flagged6 is False)
check("6c: used_reported_ttm=True", used_reported_ttm6 is True)

# ======================================================================
# PART 7: _build_retained_earnings()'s "EPS (TTM)" note.
# ======================================================================
print("PART 7: _build_retained_earnings() EPS (TTM) note")

_sections = ace._build_retained_earnings(_mcd_bundle, "MCD", ref={})
_eps_ttm_metric = next(m for m in _sections["metrics"] if m["label"] == "EPS (TTM)")
check("7a: EPS (TTM)'s own comment is the rule-1 note",
      _eps_ttm_metric["comment"] == "Yahoo's reported trailing EPS.")
check("7b: EPS (TTM) is not flagged red", _eps_ttm_metric["flagged"] is False)

_sections_mismatch = ace._build_retained_earnings(_brkb_bundle, "BRKB", ref={})
_eps_ttm_metric_mismatch = next(m for m in _sections_mismatch["metrics"] if m["label"] == "EPS (TTM)")
check("7c: when the basis-mismatch guard ALSO fires, its own note takes priority over rule 1's",
      _eps_ttm_metric_mismatch["comment"] == "Per-share basis differs from this listing "
                                              "(share class / ADR) - treat as estimated.")
check("7d: EPS (TTM) IS flagged red in the basis-mismatch case", _eps_ttm_metric_mismatch["flagged"] is True)

# ======================================================================
# PART 8: ENGINE_VERSION bump.
# ======================================================================
print("PART 8: ENGINE_VERSION bump")

check("8: ENGINE_VERSION is >= 59 (bumped from 58 for TASK 94d's own value/flag/note change)",
      ace.ENGINE_VERSION >= 59)

# ======================================================================
# PART 9: _eps_ttm() 2-tuple wrapper unaffected.
# ======================================================================
print("PART 9: _eps_ttm() still returns a plain (value, flagged) 2-tuple")

_result = ace._eps_ttm(_mcd_bundle, ticker="MCD")
check("9a: _eps_ttm() returns exactly 2 values", len(_result) == 2)
check("9b: those 2 values match _eps_ttm_core()'s own first two", _result == (value, flagged))

# ======================================================================
# PART 10: _value_created() "NY*" fix.
# ======================================================================
print("PART 10: _value_created() NY* fix")


def _build_vc_bundle(fy_end_dates, eps_values, price_points, income_q_date=None):
    """fy_end_dates/eps_values: newest-first, same length. price_points:
    {year_label: (iso_date, price)} - one monthly close on/before each
    FY's own end date, enough to resolve every start_price this test
    needs. income_q_date: one quarterly column AFTER the newest annual
    column, so _ttm_overlaps_latest_fy() is False (TTM genuinely adds
    on top of the FY sum, not a duplicate read of the latest FY) -
    None leaves income_q empty (overlap=True, TTM never added - not
    used by this PART's own fixtures, all of which want TTM added)."""
    income = pd.DataFrame(
        {pd.Timestamp(d): [v] for d, v in zip(fy_end_dates, eps_values)}, index=["Basic EPS"],
    )
    income_q = (pd.DataFrame({pd.Timestamp(income_q_date): [1.0]}, index=["Net Income"])
                if income_q_date else pd.DataFrame())
    dates, prices = [], []
    for d, p in price_points.values():
        dates.append(d)
        prices.append(p)
    return {
        "income": income, "income_q": income_q, "balance": None,
        "dividends": {"dates": [], "amounts": []},
        "prices_10y": {"dates": dates, "prices": prices}, "info": {},
    }


# 10a: WMS-shaped (Mar year-end) - reproduces the Director's own
# verified numbers exactly. 4 FYs on file (FY2023..FY2026); the oldest
# (FY2023, retained 6.3) must be EXCLUDED from the sum - only FY2024+
# FY2025+FY2026 (5.0+5.0+6.0=16.0) + TTM (4.4) = 20.4.
_wms_bundle = _build_vc_bundle(
    fy_end_dates=["2026-03-31", "2025-03-31", "2024-03-31", "2023-03-31"],
    eps_values=[6.0, 5.0, 5.0, 6.3],
    price_points={
        "2026": ("2026-03-01", 65.0), "2025": ("2025-03-01", 60.0),
        "2024": ("2024-03-01", 55.0), "2023": ("2023-03-01", 50.0),
    },
    income_q_date="2026-06-30",
)
_wms_vc = ace._value_created(_wms_bundle, retained_ttm=4.4, price_now=85.7)
check("10a: WMS-shaped - label is '3Y*' (n_avail=4, oldest FY excluded -> 3 FYs + TTM)",
      "3Y*" in _wms_vc)
check("10a: WMS-shaped - '4Y*' (the old, buggy label) is NOT present", "4Y*" not in _wms_vc)
_wms_3y = _wms_vc["3Y*"]
check(f"10a: WMS-shaped retained_earnings = 20.4 (Director's own verified 'Correct' figure) - "
      f"got {_wms_3y['retained_earnings']}", abs(_wms_3y["retained_earnings"] - 20.4) < 1e-9)
check(f"10a: WMS-shaped value_created = ~1.75 (Director's own verified figure) - "
      f"got {_wms_3y['value_created']:.4f}", abs(_wms_3y["value_created"] - 1.75) < 1e-9)
check("10a: WMS-shaped window caption is UNCHANGED ('Mar 2023 -> today' - same anchor as before "
      "the fix, only the SUM changed)", _wms_3y["window"] == "Mar 2023 → today")
check("10a: _years_available now reports 3 (n_avail-1), matching what the '*' bar actually sums",
      _wms_vc["_years_available"] == 3)
print(f"  [WMS-shaped 3Y* result] retained_earnings={_wms_3y['retained_earnings']:.4f} "
      f"value_created={_wms_3y['value_created']:.4f} window='{_wms_3y['window']}'")

# 10b: PEP-shaped (Dec year-end) - same mechanism, different FY-end
# month - proves the fix isn't Mar-specific. 4 FYs; oldest (FY2022,
# retained 3.0) excluded; sum = 4.0+4.5+5.0=13.5 + TTM 2.0 = 15.5.
_pep_bundle = _build_vc_bundle(
    fy_end_dates=["2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31"],
    eps_values=[5.0, 4.5, 4.0, 3.0],
    price_points={
        "2025": ("2025-12-01", 180.0), "2024": ("2024-12-01", 170.0),
        "2023": ("2023-12-01", 160.0), "2022": ("2022-12-01", 150.0),
    },
    income_q_date="2026-03-31",
)
_pep_vc = ace._value_created(_pep_bundle, retained_ttm=2.0, price_now=200.0)
check("10b: PEP-shaped (Dec year-end) - label is '3Y*'", "3Y*" in _pep_vc)
_pep_3y = _pep_vc["3Y*"]
check("10b: PEP-shaped retained_earnings = 15.5 (4.0+4.5+5.0 + TTM 2.0, oldest FY2022 excluded)",
      abs(_pep_3y["retained_earnings"] - 15.5) < 1e-9)
check("10b: PEP-shaped window anchors at the oldest FY's own year-end (Dec 2022), unchanged",
      _pep_3y["window"] == "Dec 2022 → today")
_pep_naive_sum = 5.0 + 4.5 + 4.0 + 3.0 + 2.0  # the OLD, buggy sum (every FY + TTM)
check("10b: the fixed sum is NOT the old naive (every-FY-included) sum",
      abs(_pep_3y["retained_earnings"] - _pep_naive_sum) > 1e-9)

# 10c: ASX-shaped (Jun year-end, half-yearly reporter) - same
# mechanism again. 4 FYs; oldest (FY2023, retained 2.0) excluded;
# sum = 3.0+3.2+3.5=9.7 + TTM 1.0 = 10.7.
_asx_bundle = _build_vc_bundle(
    fy_end_dates=["2026-06-30", "2025-06-30", "2024-06-30", "2023-06-30"],
    eps_values=[3.5, 3.2, 3.0, 2.0],
    price_points={
        "2026": ("2026-06-01", 40.0), "2025": ("2025-06-01", 38.0),
        "2024": ("2024-06-01", 35.0), "2023": ("2023-06-01", 30.0),
    },
    income_q_date="2026-12-31",
)
_asx_vc = ace._value_created(_asx_bundle, retained_ttm=1.0, price_now=45.0)
check("10c: ASX-shaped (Jun year-end) - label is '3Y*'", "3Y*" in _asx_vc)
_asx_3y = _asx_vc["3Y*"]
check("10c: ASX-shaped retained_earnings = 10.7 (3.0+3.2+3.5 + TTM 1.0, oldest FY2023 excluded)",
      abs(_asx_3y["retained_earnings"] - 10.7) < 1e-9)
check("10c: ASX-shaped window anchors at the oldest FY's own year-end (Jun 2023), unchanged",
      _asx_3y["window"] == "Jun 2023 → today")

# 10d: n_avail == 3 - the new label would be "2Y*", a near-duplicate of
# the already-separate "2Y" bar - skipped entirely (guard changed from
# "n_avail > 2" to "n_avail > 3").
_skip_bundle = _build_vc_bundle(
    fy_end_dates=["2026-03-31", "2025-03-31", "2024-03-31"],
    eps_values=[6.0, 5.0, 5.0],
    price_points={
        "2026": ("2026-03-01", 65.0), "2025": ("2025-03-01", 60.0), "2024": ("2024-03-01", 55.0),
    },
    income_q_date="2026-06-30",
)
_skip_vc = ace._value_created(_skip_bundle, retained_ttm=4.4, price_now=85.7)
check("10d: n_avail==3 -> no '2Y*' bar is created (would duplicate the separate '2Y' bar)",
      _skip_vc is None or not any(h.endswith("*") for h in _skip_vc))
if _skip_vc:
    check("10d: the real '2Y' bar (unstarred) is still present and unaffected",
          "2Y" in _skip_vc)

# 10e: 1Y/2Y values are unaffected by this fix (same fixture as 10a) -
# cross-checked directly against _fy_window()'s own, untouched formula.
check("10e: '1Y' is still present in the WMS-shaped result (unaffected by the NY* fix)",
      "1Y" in _wms_vc)
check("10e: '2Y' is still present and uses the SAME 2-FY formula as before "
      "(5.0+6.0=11.0 over FY2025/FY2026, anchored at FY2024's own year-end)",
      "2Y" in _wms_vc and abs(_wms_vc["2Y"]["retained_earnings"] - 11.0) < 1e-9)

# ======================================================================
# PART 11: colours/patterns - estimated bars keep normal colour + hatching.
# ======================================================================
print("PART 11: colours/patterns (never red for 'estimated')")

import compounder_ui as cui

_labels, _colors, _patterns = cui._cp_starred_labels_and_colors(
    ["2024", "2025", "2026"], [False, True, False], "#2dd4bf")
check("11a: a non-estimated point keeps the base colour", _colors[0] == "#2dd4bf" and _colors[2] == "#2dd4bf")
check("11b: an ESTIMATED point ALSO keeps the base colour (never recoloured red)",
      _colors[1] == "#2dd4bf" and "#fb7185" not in _colors)
check("11c: only the estimated point gets the diagonal-hatch pattern", _patterns == ["", "/", ""])
check("11d: only the estimated point's label gets a trailing '*'", _labels == ["2024", "2025*", "2026"])

_labels_none, _colors_none, _patterns_none = cui._cp_starred_labels_and_colors(
    ["2024", "2025"], None, "#8aa0b8")
check("11e: no 'estimated' list at all -> every point keeps the base colour, no patterns, no stars",
      _colors_none == ["#8aa0b8", "#8aa0b8"] and _patterns_none == ["", ""]
      and _labels_none == ["2024", "2025"])

# ======================================================================
# PART 12: [eps_diag]'s new fy_methods= field (log-only add-on).
# ======================================================================
print("PART 12: _log_eps_diag() fy_methods= field")

import contextlib
import io

import fundamentals_data as fd

# 3 newest FYs resolve via the period-end-shares tier (balance has a
# matching date for each); the oldest FY has no matching balance
# column at all -> falls to current_shares. Reproduces the Director's
# own example shape exactly: "pe,pe,pe,cur".
_fym_income = pd.DataFrame(
    {
        pd.Timestamp("2026-03-31"): [600.0], pd.Timestamp("2025-03-31"): [500.0],
        pd.Timestamp("2024-03-31"): [500.0], pd.Timestamp("2023-03-31"): [630.0],
    },
    index=["Net Income"],
)
_fym_balance = pd.DataFrame(
    {
        pd.Timestamp("2026-03-31"): [100.0], pd.Timestamp("2025-03-31"): [100.0],
        pd.Timestamp("2024-03-31"): [100.0],
    },
    index=["Ordinary Shares Number"],
)
_buf12 = io.StringIO()
with contextlib.redirect_stdout(_buf12):
    fd._log_eps_diag("FYMETH", {
        "income": _fym_income, "income_q": pd.DataFrame(), "balance": _fym_balance,
        "info": {"sharesOutstanding": 95.0}, "meta": {"source": "yfinance", "statement_years": 4},
    })
_line12 = next(l for l in _buf12.getvalue().splitlines() if l.startswith("[eps_diag] FYMETH"))
check("12a: fy_methods= is present and matches the Director's own example shape 'pe,pe,pe,cur'",
      "fy_methods=pe,pe,pe,cur" in _line12)
check("12b: fy_methods is newest-first, same order as annual_cols", "annual_cols=['2026-03-31'" in _line12)

# ======================================================================
# PART 13: _adr_share_factor() - ADR share-count correction (TASK 94d,
# item 2, regression from TASK 94c - verified live TSM 4 Dec 2026).
# ======================================================================
print("PART 13: ADR share-count correction")

import share_class_engine

# TSM-shaped: US-listed ADR (currency=USD listing, financialCurrency=
# TWD statements), sharesOutstanding=5,186,472,994 (the Director's own
# live-verified figure), latest annual "Ordinary Shares Number"
# =25,900,000,000 (Taiwan-listed count). Net Income chosen so the
# CORRECTED FY EPS is a clean 6.00 (31,118,837,964 / 5,186,472,994).
_tsm_annual = pd.DataFrame(
    {pd.Timestamp("2022-12-31"): [31118837964.0], pd.Timestamp("2021-12-31"): [29000000000.0]},
    index=["Net Income"],
)
_tsm_balance = pd.DataFrame(
    {pd.Timestamp("2022-12-31"): [25900000000.0]},
    index=["Ordinary Shares Number"],
)
_tsm_bundle = {
    "income": _tsm_annual, "income_q": pd.DataFrame(), "balance": _tsm_balance,
    "dividends": {"dates": [], "amounts": []}, "prices_10y": {},
    "info": {
        "currentPrice": 150.0, "sharesOutstanding": 5186472994.0, "trailingEps": 6.0,
        "currency": "USD", "financialCurrency": "TWD",
    },
}
_tsm_factor = ace._adr_share_factor("TSM", _tsm_bundle["info"], _tsm_bundle["balance"])
check("13a: TSM factor = sharesOutstanding / latest annual Ordinary Shares Number (~0.2002)",
      abs(_tsm_factor - (5186472994.0 / 25900000000.0)) < 1e-9)

_tsm_detailed_corrected = ace._eps_series_detailed(_tsm_bundle, ticker="TSM")
_tsm_detailed_uncorrected = ace._eps_series_detailed(_tsm_bundle, ticker=None)
_tsm_fy_eps_corrected = _tsm_detailed_corrected[0][1]
_tsm_fy_eps_uncorrected = _tsm_detailed_uncorrected[0][1]
print(f"  TSM-shaped FY EPS: corrected={_tsm_fy_eps_corrected:.4f} "
      f"uncorrected(pre-fix)={_tsm_fy_eps_uncorrected:.4f}")
check("13b: corrected FY EPS = NI / sharesOutstanding (the ADR-equivalent count) = 6.00",
      abs(_tsm_fy_eps_corrected - 6.0) < 1e-9)
check("13c: uncorrected (no ticker passed - every existing caller unaffected) divides by the "
      "unconverted LOCAL share count, ~5x too low (~1.20)",
      abs(_tsm_fy_eps_uncorrected - (31118837964.0 / 25900000000.0)) < 1e-9)
check("13d: corrected value still resolves via computed_period_end_shares (never current_shares, "
      "never flagged by THAT tier)", _tsm_detailed_corrected[0][2] == "computed_period_end_shares")

_tsm_rows, _tsm_basis_mismatch = ace._eps_series_estimated(_tsm_bundle, ticker="TSM")
check("13e: TSM-shaped -> FY EPS per ADR, NOT flagged as estimated (corrected value matches "
      "trailingEps=6.0)", _tsm_basis_mismatch is False and _tsm_rows[0][2] is False)

# HEI-shaped: USD/USD (not a foreign-currency reporter) -> factor=1,
# unchanged, even though the raw sharesOutstanding/ordinary-shares
# ratio (55M/122M ~= 0.45) would itself be outside the ADR band - the
# currency check alone must already rule this out (HEICO's own dual-
# class mechanism, HEI/HEI-A, is a SEPARATE, already-handled system).
_hei_balance = pd.DataFrame({pd.Timestamp("2022-12-31"): [122000000.0]}, index=["Ordinary Shares Number"])
_hei_info = {"currency": "USD", "financialCurrency": "USD", "sharesOutstanding": 55000000.0}
check("13f: HEI-shaped (USD/USD) -> factor=1 (not an ADR, whatever the raw share-count ratio is)",
      ace._adr_share_factor("HEI", _hei_info, _hei_balance) == 1.0)
_hei_bundle = {
    "income": pd.DataFrame({pd.Timestamp("2022-12-31"): [100.0]}, index=["Net Income"]),
    "income_q": pd.DataFrame(), "balance": _hei_balance,
    "dividends": {"dates": [], "amounts": []}, "prices_10y": {}, "info": _hei_info,
}
_hei_detailed = ace._eps_series_detailed(_hei_bundle, ticker="HEI")
check("13g: HEI-shaped FY EPS unchanged (NI / raw ordinary shares, no correction applied)",
      abs(_hei_detailed[0][1] - (100.0 / 122000000.0)) < 1e-9)

# SHOP.TO-shaped: USD-reporting financials but a dot-suffixed (CAD)
# listing - the "." not in ticker US-listed heuristic must skip this
# regardless of the currency fields.
check("13h: SHOP.TO-shaped (dot-suffixed, non-US listing) -> factor=1, never applied",
      ace._adr_share_factor("SHOP.TO", {"currency": "USD", "financialCurrency": "USD",
                                         "sharesOutstanding": 1.0}, _hei_balance) == 1.0)

# Normal home listing (dot-suffixed, local currency throughout) -> unchanged.
check("13i: normal home listing (e.g. RY.TO) -> factor=1, unchanged",
      ace._adr_share_factor("RY.TO", {"currency": "CAD", "financialCurrency": "CAD",
                                       "sharesOutstanding": 1.0}, _hei_balance) == 1.0)

# Missing sharesOutstanding -> factor=1 (never guesses).
check("13j: missing sharesOutstanding -> factor=1",
      ace._adr_share_factor("TSM", {"currency": "USD", "financialCurrency": "TWD"}, _tsm_balance) == 1.0)

# Known dual-class pair (share_class_engine.SHARE_CLASS_PAIRS) is
# excluded even when the currency fields alone would otherwise qualify
# (a contrived check - real dual-class pairs are same-currency, but
# this proves the exclusion is checked independently of the currency
# gate, not merely redundant with it).
check("13k: a known dual-class ticker (BRK-B) is always skipped, whatever its currency fields say",
      ace._adr_share_factor("BRK-B", {"currency": "USD", "financialCurrency": "EUR",
                                       "sharesOutstanding": 100.0}, _tsm_balance) == 1.0)
check("13l: BRK-B/HEI really are in share_class_engine.SHARE_CLASS_PAIRS (sanity check on the "
      "fixture itself)",
      any("BRK-B" in pair for pair in share_class_engine.SHARE_CLASS_PAIRS)
      and any("HEI" in pair for pair in share_class_engine.SHARE_CLASS_PAIRS))

# Item 2c: the basis guard must ALSO check the latest FY's own resolved
# EPS against trailingEps (not only the TTM figure) - a ticker whose
# QUARTERLY data resolves cleanly (reported Basic EPS, matching
# trailingEps) while its ANNUAL data alone is badly mismatched (here,
# a tier-3 divisor the ADR-factor heuristic doesn't correct - e.g. a
# genuine non-ADR data-quality mismatch) would never trip the existing
# TTM-based guard; the new FY-vs-trailingEps check must catch it, and
# once it fires every fiscal year is marked estimated, same as the
# existing TTM-based guard already does.
_adrx_q = pd.DataFrame(
    {
        pd.Timestamp("2023-09-30"): [1.5], pd.Timestamp("2023-06-30"): [1.5],
        pd.Timestamp("2023-03-31"): [1.5], pd.Timestamp("2022-12-31"): [1.5],
    },
    index=["Basic EPS"],
)
_adrx_annual = pd.DataFrame(
    {pd.Timestamp("2022-12-31"): [600.0], pd.Timestamp("2021-12-31"): [550.0]}, index=["Net Income"],
)
_adrx_balance = pd.DataFrame(
    {pd.Timestamp("2022-12-31"): [10.0], pd.Timestamp("2021-12-31"): [10.0]}, index=["Ordinary Shares Number"],
)
_adrx_bundle = _bundle(trailing_eps=6.0, income=_adrx_annual, income_q=_adrx_q, balance=_adrx_balance)
_, _, _adrx_ttm_basis_mismatch, _ = ace._eps_ttm_core(_adrx_bundle, ticker="ADRX")
check("13m: the EXISTING TTM-based guard alone does NOT catch an annual-only mismatch "
      "(quarterly resolves cleanly via reported EPS, matching trailingEps)",
      _adrx_ttm_basis_mismatch is False)
_adrx_rows, _adrx_basis_mismatch = ace._eps_series_estimated(_adrx_bundle, ticker="ADRX")
check("13n: item 2c's new latest-FY-vs-trailingEps check DOES catch it "
      "(latest FY EPS 60.0 vs trailingEps 6.0 is a 10x mismatch)",
      _adrx_basis_mismatch is True)
check("13o: once it fires, every fiscal year is marked estimated (same rule the existing "
      "TTM-based guard already follows)",
      all(est for _, v, est in _adrx_rows if v is not None))

# ======================================================================
print(f"\n{passed} passed, {failed} failed")
if failed:
    sys.exit(1)
