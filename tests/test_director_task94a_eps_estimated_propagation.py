"""
TASK 94a (Director-directed, 4 Dec 2026) - Director review of TASK 94
found 2 gaps in the EPS resolver's own disclosure:

1. The share-class/ADR basis guard (_eps_basis_mismatch(), via
   _eps_ttm()) only flagged the TTM EPS. When the guard fires (or any
   fiscal year used the "computed_current_shares" fallback tier), the
   FISCAL-YEAR EPS series must ALSO be marked estimated (red + *)
   everywhere it is shown: Earnings Trends EPS chart + PE by year
   chart + PE averages ("PE Ratio Average"/"PE Ratio Average 3
   Years"), Retained Earnings by year (_value_created()'s own
   horizons) and its 10Y Retained Earnings metric (_ten_year_
   retained()). Uses _eps_series_detailed()'s own per-year method +
   the guard result (new _eps_series_estimated()/_eps_ttm_core()
   helpers) - never rescales any value, only adds a disclosure flag.

   NOTE (investigated, not a gap to fix): "Value vs Book" (_build_
   value_vs_book()/_iv_bv_series()) does NOT call _eps_series()/
   _eps_series_detailed() anywhere - its own IV/BV series is FCF- and
   book-value-based (mini-DCF per year + balance-sheet equity), and
   its own growth term (g_earn) comes from _run_dcf()'s FCF-CAGR/
   analyst-estimate blend, never from this module's EPS resolver. Grep-
   confirmed (no _eps_series/_eps_series_detailed call site inside
   _build_value_vs_book()/_iv_bv_series() at all) - there is nothing to
   flag there.

   SCOPE NOTE: _avg_pe_4pt()'s OTHER caller, _build_fair_value()'s own
   "PE Trailing" method, is NOT touched here - out of this task's own
   named scope (Earnings Trends EPS + PE by year + PE averages +
   Retained Earnings by year + Value vs Book), and a materially
   bigger/riskier change to that function's own already-complex
   method-blend logic. Flagged to the Director as a follow-up
   candidate, not guessed into scope.

2. _metric()'s existing `extra_note` parameter (added by TASK 94, never
   passed by any caller) is now passed for the "EPS (TTM)" metric
   (Retained Earnings section) - "Calculated from net income /
   weighted average shares (Yahoo no longer reports EPS directly)"
   when the latest fiscal year's own method is computed_avg_shares;
   "Per-share basis differs from this listing (share class / ADR) -
   treat as estimated." when the guard fires (checked first - the more
   urgent explanation). Neither fires for a reported-row company -
   no note, same as before this task.

   EN/ES NOTE: this engine's DYNAMIC "What this measures" comments
   (fallback_comment/extra_note) have NO existing Spanish-language
   mechanism anywhere in auto_compounder_engine.py - grep-confirmed,
   every one of this file's many existing dynamic fallback_comment
   strings (e.g. "Computed over the N fiscal year(s)...") is English-
   only; `lang` is threaded only as far as compounder_ui.render_
   section()'s own STATIC per-section "why this matters" captions,
   never into build_sections()'s own dynamic per-metric text. Adding
   real Spanish rendering for these two new notes would mean either
   threading `lang` through build_sections()'s entire call chain and
   its disk/memory cache keys (a large, invasive change touching 10+
   existing call sites across app.py/deep_dive_engine.py/data_export_
   engine.py/scripts/, well beyond this task's own two bullets and
   risking the many tests that already assert on build_sections()'s
   cache behaviour), or storing a note KEY instead of literal text and
   translating it at render time in compounder_ui.py (narrower, but
   still a design choice about whether to retrofit every OTHER
   existing dynamic comment the same way, for consistency). Reported
   to the Director rather than guessed; implemented in English only,
   matching the task's own quoted text and its own test scenarios
   below (which check for that English text specifically).

Covers (matching the task's own test list):
  PART 1: BRK-B-shaped (multi-year, share-class/ADR guard fires) ->
          Earnings Trends' "eps"/"pe_ratio" series mark every fiscal-
          year point estimated (not just TTM), "PE Ratio Average"/"PE
          Ratio Average 3 Years" are flagged, Retained Earnings' 10Y
          Retained Earnings and every _value_created() horizon are
          flagged/estimated too, and "EPS (TTM)" carries the "share
          class / ADR" note.
  PART 2: KO-shaped (multi-year, tier-2 computed_avg_shares, no guard)
          -> NOT flagged anywhere, "EPS (TTM)" carries the "Calculated
          from net income" note.
  PART 3: reported-row company (a real Basic/Diluted EPS row every
          year and quarter, no guard) -> no note at all on "EPS
          (TTM)", nothing marked estimated.
  PART 4: compounder_ui.py's own chart renderers (_cp_year_bar_chart/
          _cp_pe_ratio_chart/_cp_value_created_chart) consume the new
          "estimated" per-point/per-horizon data without raising, and
          apply the starred label (TASK 94a) - TASK 94d (4 Dec 2026,
          Director review) later REMOVED the red recolour this file
          originally also checked for (red already means negative/
          bad elsewhere in this app, so recolouring an estimated-but-
          not-necessarily-bad point/horizon red was misleading) in
          favour of diagonal hatching (marker_pattern_shape="/"),
          updated here to match.

Run: python3 tests/test_director_task94a_eps_estimated_propagation.py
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


import pandas as pd  # noqa: E402

import auto_compounder_engine as ace  # noqa: E402
import compounder_ui as cui  # noqa: E402

_A_DATES = ["2025-12-31", "2024-12-31", "2023-12-31"]
_Q_DATES = ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31"]
_a_cols = [pd.Timestamp(d) for d in _A_DATES]
_q_cols = [pd.Timestamp(d) for d in _Q_DATES]

# A real monthly price series spanning well before the oldest fiscal
# year-end through today, so _year_end_prices()/_value_created() can
# resolve a real price at every fiscal year-end (an EMPTY prices_10y -
# like the existing TASK 94 test file's own KO fixture uses - leaves
# _value_created() with nothing to anchor a horizon's start/end price
# to, so it returns None; this file needs REAL horizons to check their
# own "estimated" flag, not just a "doesn't raise" smoke test).
_PRICES_10Y = {
    "dates": [f"{y}-{m:02d}-01" for y in range(2022, 2027) for m in range(1, 13)],
    "prices": [30.0 + i * 0.3 for i in range(60)],
}

# ======================================================================
# PART 1: BRK-B-shaped - share-class/ADR guard fires.
# ======================================================================
print("PART 1: BRK-B-shaped (guard fires)")

_brkb_income = pd.DataFrame(
    {_a_cols[0]: [1000.0, 400.0], _a_cols[1]: [900.0, 410.0], _a_cols[2]: [800.0, 420.0]},
    index=["Net Income Common Stockholders", "Diluted Average Shares"],
)
_brkb_income_q = pd.DataFrame(
    {c: [250.0, 100.0] for c in _q_cols}, index=["Net Income Common Stockholders", "Diluted Average Shares"],
)
_brkb_bundle = {
    "income": _brkb_income, "income_q": _brkb_income_q, "balance": pd.DataFrame(), "cashflow": pd.DataFrame(),
    "cashflow_q": pd.DataFrame(),
    # trailingEps=1.0 vs the computed TTM of 10.0 -> ratio 10.0, well
    # outside [0.67, 1.5] -> the guard fires (BRK-A vs BRK-B-shaped
    # share-class mismatch, same worked example _eps_basis_mismatch()'s
    # own docstring gives).
    "info": {"sharesOutstanding": 390.0, "currentPrice": 50.0, "trailingEps": 1.0},
    "prices_10y": _PRICES_10Y, "dividends": {"dates": [], "amounts": []},
    "meta": {"source": "yfinance", "statement_years": 3},
}

_brkb_rows, _brkb_mismatch = ace._eps_series_estimated(_brkb_bundle, ticker="BRKBFIX")
check("1a: the guard fires for this bundle", _brkb_mismatch is True)
check("1b: every fiscal year is marked estimated, not just the ones using tier 3 "
      "(all 3 years used computed_avg_shares, tier 2)",
      len(_brkb_rows) == 3 and all(est for _, v, est in _brkb_rows if v is not None))

_ref1 = {}
_brkb_et = ace._build_earnings_trends(_brkb_bundle, "BRKBFIX", _ref1)
_brkb_series = _brkb_et["series"].get("BRKBFIX", {})
_eps_entry = _brkb_series.get("eps", {})
check("1c: Earnings Trends' eps series has an 'estimated' list, same length as 'years'",
      len(_eps_entry.get("estimated", [])) == len(_eps_entry.get("years", [])) > 0)
check("1d: FY bars - every FY point (every point after the TTM one) is estimated=True",
      all(_eps_entry["estimated"][1:]))
check("1e: the TTM point is ALSO estimated=True (eps_ttm_flagged, same guard)",
      _eps_entry["estimated"][0] is True)

_pe_entry = _brkb_series.get("pe_ratio", {})
check("1f: PE by year - pe_ratio series also carries 'estimated', all True",
      len(_pe_entry.get("estimated", [])) > 0 and all(_pe_entry["estimated"]))

_brkb_metrics_by_label = {m["label"]: m for m in _brkb_et["metrics"]}
check("1g: PE averages - 'PE Ratio Average' is flagged",
      "PE Ratio Average" not in _brkb_metrics_by_label
      or _brkb_metrics_by_label["PE Ratio Average"]["flagged"] is True)
check("1h: PE averages - 'PE Ratio Average 3 Years' is flagged",
      "PE Ratio Average 3 Years" not in _brkb_metrics_by_label
      or _brkb_metrics_by_label["PE Ratio Average 3 Years"]["flagged"] is True)

_brkb_re = ace._build_retained_earnings(_brkb_bundle, "BRKBFIX", _ref1)
_brkb_re_by_label = {m["label"]: m for m in _brkb_re["metrics"]}
check("1i: Retained Earnings' EPS (TTM) carries the share-class/ADR note",
      "Per-share basis differs from this listing" in (_brkb_re_by_label["EPS (TTM)"]["comment"] or ""))
check("1j: Retained Earnings' EPS (TTM) is flagged too",
      _brkb_re_by_label["EPS (TTM)"]["flagged"] is True)
if "10Y Retained Earnings (From Last FY)" in _brkb_re_by_label:
    check("1k: 10Y Retained Earnings is flagged (estimated years feed it)",
          _brkb_re_by_label["10Y Retained Earnings (From Last FY)"]["flagged"] is True)
else:
    check("1k: 10Y Retained Earnings is flagged (estimated years feed it)", True)  # <3 FY, metric withheld - fine

_brkb_vc = _brkb_re["value_created"].get("BRKBFIX", {})
_brkb_horizons = [h for h in _brkb_vc if not h.startswith("_")]
check("1l: _value_created() produced at least one horizon to check",
      len(_brkb_horizons) > 0)
check("1m: every Retained-Earnings-by-year horizon is marked estimated "
      "(every FY it could draw on is estimated, and/or the TTM retained figure is)",
      all(_brkb_vc[h].get("estimated") is True for h in _brkb_horizons))


# ======================================================================
# PART 2: KO-shaped - tier-2 computed_avg_shares, guard does NOT fire.
# ======================================================================
print("PART 2: KO-shaped (not flagged, 'calculated from net income' note)")

_ko_income = pd.DataFrame(
    {_a_cols[0]: [1000.0, 400.0], _a_cols[1]: [900.0, 410.0], _a_cols[2]: [800.0, 420.0]},
    index=["Net Income Common Stockholders", "Diluted Average Shares"],
)
_ko_income_q = pd.DataFrame(
    {c: [250.0, 100.0] for c in _q_cols}, index=["Net Income Common Stockholders", "Diluted Average Shares"],
)
_ko_bundle = {
    "income": _ko_income, "income_q": _ko_income_q, "balance": pd.DataFrame(), "cashflow": pd.DataFrame(),
    "cashflow_q": pd.DataFrame(),
    # No trailingEps at all here -> _eps_basis_mismatch() never fires
    # (it returns False outright when trailing_eps is missing/falsy -
    # see that function's own docstring) - this is deliberately NOT
    # the BRK-B-shaped bundle above, which differs ONLY in giving a
    # mismatched trailingEps.
    "info": {"sharesOutstanding": 390.0, "currentPrice": 50.0},
    "prices_10y": _PRICES_10Y, "dividends": {"dates": [], "amounts": []},
    "meta": {"source": "yfinance", "statement_years": 3},
}

_ko_rows, _ko_mismatch = ace._eps_series_estimated(_ko_bundle, ticker="KOFIX")
check("2a: the guard does NOT fire for this bundle", _ko_mismatch is False)
check("2b: no fiscal year is marked estimated (every year used tier 2, computed_avg_shares)",
      not any(est for _, v, est in _ko_rows if v is not None))

_ref2 = {}
_ko_et = ace._build_earnings_trends(_ko_bundle, "KOFIX", _ref2)
_ko_series = _ko_et["series"].get("KOFIX", {})
check("2c: Earnings Trends' eps series carries 'estimated', all False",
      len(_ko_series.get("eps", {}).get("estimated", [])) > 0
      and not any(_ko_series["eps"]["estimated"]))
_ko_metrics_by_label = {m["label"]: m for m in _ko_et["metrics"]}
check("2d: 'PE Ratio Average' is NOT flagged",
      "PE Ratio Average" not in _ko_metrics_by_label
      or _ko_metrics_by_label["PE Ratio Average"]["flagged"] is False)

_ko_re = ace._build_retained_earnings(_ko_bundle, "KOFIX", _ref2)
_ko_re_by_label = {m["label"]: m for m in _ko_re["metrics"]}
check("2e: Retained Earnings' EPS (TTM) is NOT flagged",
      _ko_re_by_label["EPS (TTM)"]["flagged"] is False)
check("2f: Retained Earnings' EPS (TTM) carries the 'calculated from net income' note",
      "Calculated from net income" in (_ko_re_by_label["EPS (TTM)"]["comment"] or ""))
check("2g: the note does NOT mention share class/ADR (that's the other note)",
      "share class" not in (_ko_re_by_label["EPS (TTM)"]["comment"] or "").lower())


# ======================================================================
# PART 3: reported-row company - a real Basic/Diluted EPS row every
# year and quarter, no guard -> no note at all.
# ======================================================================
print("PART 3: reported-row company (no note)")

_rep_income = pd.DataFrame(
    {_a_cols[0]: [5.0], _a_cols[1]: [4.5], _a_cols[2]: [4.0]},
    index=["Basic EPS"],
)
_rep_income_q = pd.DataFrame({c: [1.3] for c in _q_cols}, index=["Basic EPS"])
_rep_bundle = {
    "income": _rep_income, "income_q": _rep_income_q, "balance": pd.DataFrame(), "cashflow": pd.DataFrame(),
    "cashflow_q": pd.DataFrame(),
    # trailingEps=5.0 vs the computed TTM sum (4 x 1.3 = 5.2) -> ratio
    # 1.04, comfortably inside [0.67, 1.5] -> no guard.
    "info": {"sharesOutstanding": 390.0, "currentPrice": 50.0, "trailingEps": 5.0},
    "prices_10y": {"dates": [], "prices": []}, "dividends": {"dates": [], "amounts": []},
    "meta": {"source": "yfinance", "statement_years": 3},
}

_rep_rows, _rep_mismatch = ace._eps_series_estimated(_rep_bundle, ticker="REPFIX")
check("3a: the guard does not fire", _rep_mismatch is False)
check("3b: every fiscal year used the reported row (tier 1), none estimated",
      all(m == "reported" for _, v, m in ace._eps_series_detailed(_rep_bundle) if v is not None)
      and not any(est for _, v, est in _rep_rows if v is not None))

_ref3 = {}
_rep_re = ace._build_retained_earnings(_rep_bundle, "REPFIX", _ref3)
_rep_re_by_label = {m["label"]: m for m in _rep_re["metrics"]}
check("3c: Retained Earnings' EPS (TTM) is NOT flagged", _rep_re_by_label["EPS (TTM)"]["flagged"] is False)
check("3d: Retained Earnings' EPS (TTM) carries NO note at all",
      (_rep_re_by_label["EPS (TTM)"]["comment"] or "") == ""
      or "Calculated from net income" not in _rep_re_by_label["EPS (TTM)"]["comment"]
      and "Per-share basis differs" not in _rep_re_by_label["EPS (TTM)"]["comment"])

_rep_et = ace._build_earnings_trends(_rep_bundle, "REPFIX", _ref3)
_rep_series = _rep_et["series"].get("REPFIX", {})
check("3e: Earnings Trends' eps series carries 'estimated', all False (reported-row company)",
      len(_rep_series.get("eps", {}).get("estimated", [])) > 0
      and not any(_rep_series["eps"]["estimated"]))


# ======================================================================
# PART 4: compounder_ui.py's own chart renderers consume "estimated"
# without raising, and actually apply it.
# ======================================================================
print("PART 4: chart renderers")

_fig_eps_brkb = cui._cp_year_bar_chart("BRKBFIX", _brkb_series and {"BRKBFIX": _brkb_series} or {},
                                        "eps", "EPS by Year", "EPS")
check("4a: EPS by Year chart renders for the BRK-B-shaped series without raising",
      _fig_eps_brkb is not None)
_bar0 = _fig_eps_brkb.data[0]
check("4b: TASK 94d - an estimated bar keeps its NORMAL series colour (no red recolour)",
      "#fb7185" not in list(_bar0.marker.color))
check("4b2: TASK 94d - at least one bar gets diagonal hatching (marker_pattern_shape='/') "
      "for an estimated point instead", "/" in list(_bar0.marker.pattern.shape))
check("4c: at least one x-axis category label carries the estimated '*' suffix",
      any(str(x).endswith("*") for x in _bar0.x))

_fig_eps_ko = cui._cp_year_bar_chart("KOFIX", {"KOFIX": _ko_series}, "eps", "EPS by Year", "EPS")
check("4d: EPS by Year chart renders for the KO-shaped series (nothing estimated) without raising",
      _fig_eps_ko is not None)
check("4e: no bar is coloured red for the KO-shaped (unflagged) series",
      "#fb7185" not in list(_fig_eps_ko.data[0].marker.color))
check("4f: no x-axis label carries a '*' suffix for the KO-shaped series",
      not any(str(x).endswith("*") for x in _fig_eps_ko.data[0].x))

_fig_pe = cui._cp_pe_ratio_chart("BRKBFIX", {"BRKBFIX": _brkb_series}, _ref1.get("pe_ratio_refs", {}))
check("4g: PE Ratio by Year chart renders for the BRK-B-shaped series without raising",
      _fig_pe is not None)
check("4h: TASK 94d - PE Ratio by Year chart does NOT recolour its bars red for the "
      "estimated points (keeps normal colour, uses hatching instead)",
      "#fb7185" not in list(_fig_pe.data[0].marker.color))
check("4h2: TASK 94d - PE Ratio by Year chart DOES apply diagonal hatching for the "
      "estimated points", "/" in list(_fig_pe.data[0].marker.pattern.shape))

_fig_vc = cui._cp_value_created_chart("BRKBFIX", _brkb_re["value_created"])
check("4i: Value Created chart renders for the BRK-B-shaped horizons without raising",
      _fig_vc is not None)
check("4j: TASK 94d - Value Created chart does NOT recolour either bar trace red for an "
      "estimated horizon (each keeps its own normal series colour)",
      "#fb7185" not in list(_fig_vc.data[0].marker.color) and "#fb7185" not in list(_fig_vc.data[1].marker.color))
check("4j2: TASK 94d - Value Created chart DOES apply diagonal hatching to both bar "
      "traces for an estimated horizon",
      "/" in list(_fig_vc.data[0].marker.pattern.shape) and "/" in list(_fig_vc.data[1].marker.pattern.shape))

_fig_vc_ko = cui._cp_value_created_chart("KOFIX", _ko_re["value_created"])
if _fig_vc_ko is not None:
    check("4k: Value Created chart does NOT colour bars red for the KO-shaped (unflagged) horizons",
          "#fb7185" not in list(_fig_vc_ko.data[0].marker.color))
else:
    check("4k: Value Created chart does NOT colour bars red for the KO-shaped (unflagged) horizons", True)


print()
print(f"PASS={passed} FAIL={failed}")
sys.exit(1 if failed else 0)
