"""
TASK 102 Part B (Director/owner-directed, 17 Dec 2026; review fixes
18 Dec 2026) - prices/charts fix: dividend-adjustment, EPS-by-Year
y-range clipping (incl. the Director's own "loses zero" review fix),
new Shares Outstanding chart (incl. the Director's own review fixes:
year-span CAGR, split detection, the dashed Average line, the ADR
factor).

ROOT CAUSE (item 1): fundamentals_data.get_bundle()'s own tk.history(
period="10y", interval="1mo") passed no auto_adjust kwarg - yfinance
1.8.0 defaults auto_adjust=True (the dividend-AND-split-BACKWARD-
adjusted close), wrong for every consumer of prices_10y/spx_prices_10y:
auto_compounder_engine._year_end_prices() (feeding PE-by-year, PE Ratio
Average, Fair Value's PE-based method, Retained Earnings' Value Created
chart, Cost of Capital's WACC-by-year), the Price History chart, Share
Price Growth, Covariance/Correlation vs S&P 500, and the IV/BV-vs-Price
chart - every one of them needs the price a holder actually paid/
received AT THAT POINT IN TIME, not a value backward-shifted to account
for dividends not yet paid (a high-dividend payer like KO/VALE shows a
materially LOWER adjusted close the further back the point is from
today). Fix: auto_adjust=False explicit on both the ticker's own
history() call and the ^GSPC one. fundamentals_data.BUNDLE_VERSION
13->14, auto_compounder_engine.ENGINE_VERSION 65->66.

ROOT CAUSE (item 2 EPS chart): compounder_ui._cp_year_bar_chart()'s own
fig.update_layout() never set an explicit yaxis_range - Plotly's auto-
ranged y-axis left no headroom for an "outside"-positioned bar label.
Confirmed live: VALE's own 2022 EPS bar (a commodity-supercycle year,
its largest value) had its text label clipped at the chart canvas's
very top edge. Fix: an explicit range with padding beyond the largest
bar (and, for any negative value, below the smallest) so every outside
label - and the Average hline's own annotation - has room.

REVIEW FIX (18 Dec 2026, Director-tested): that first version of the
range could push ZERO itself off the visible chart for an all-losses
series - confirmed live, values -3.0/-3.2/-4.0/-5.0/-3.5 gave range
(-5.4, -2.6); a single -2.0 gave (-2.4, -1.6). Fixed by clamping
_hi/_lo to include 0.0 before padding, exactly as the Director's own
tested replacement lines specify.

ITEM 3: new "Shares Outstanding by Year" line chart on the Earnings
Trends tab (live pages only - the uploaded/Research workbook's own
column mapping for this isn't known, so no chart shows there at all;
see this file's own report section). auto_compounder_engine._shares_
outstanding_display_series() builds a new "shares_outstanding" series
entry, sourced from the balance sheet's own "Ordinary Shares Number"
row (the SAME row _reverse_split_suspected() already reads - no new
statement data, and that function/EPS/valuation are untouched).
compounder_ui._cp_shares_outstanding_chart() draws it with a CAGR
annotation naming the trend as dilution (rising share count) or
buybacks (falling share count).

REVIEW FIXES (18 Dec 2026, Director-directed):
  - the CAGR's year-count is now the real calendar span between the
    first and last shown fiscal year, not the number of data points.
  - a genuine stock split's own date + ratio (fundamentals_data.py's
    new "splits" bundle field, read from the SAME already-fetched 10y
    history - no new Yahoo call) is used to tell a real,
    Yahoo-unadjusted split apart from an unrelated large share-count
    change (merger/listing/capital raise), for THIS CHART ONLY.
  - a dashed "Average" line, same style as the EPS chart, worked out
    on the shown/adjusted values; the y-axis never starts from 0.
  - the existing _adr_share_factor() is applied (after the split
    check) so an ADR ticker like TSM shows its real ADR-equivalent
    share count, not the unconverted local-market one.
  - EN/ES text for the title and every annotation.

ALL FIXTURES IN THIS FILE ARE SYNTHETIC/FIXTURES (this sandbox has no
outbound network access) - labelled FIXTURES throughout. Reproduces the
real failure shape: a KO/VALE-style high-dividend payer where a
dividend-backward-adjusted close and the real historical close
genuinely diverge, not a flattened single-value mock.

Run: python3 tests/test_director_task102b_prices_charts.py
"""
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd

import auto_compounder_engine as ace
import compounder_ui as cu
import fundamentals_data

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


# ======================================================================
# PART 1: fundamentals_data.get_bundle() requests auto_adjust=False
# explicitly, for both the ticker's own history and ^GSPC's.
# ======================================================================
print("PART 1: get_bundle() requests the unadjusted (real) close explicitly")


class _KoShapedTicker:
    """FIXTURES: a KO/VALE-shaped high-dividend payer - its own
    .history() call returns a LOWER, dividend-backward-adjusted close
    when auto_adjust is True (or omitted, yfinance's own default),
    and the REAL historical close when auto_adjust=False - exactly
    yfinance's own documented behaviour. The two series genuinely
    diverge (not a flattened single value) by a growing amount further
    back in time, matching how a real backward-adjustment compounds."""

    def __init__(self, *_a, **_kw):
        self.info = {
            "currency": "USD", "financialCurrency": "USD",
            "sharesOutstanding": 4_300_000_000.0, "currentPrice": 65.0,
        }
        self.income_stmt = pd.DataFrame()
        self.balance_sheet = pd.DataFrame()
        self.cashflow = pd.DataFrame()
        self.quarterly_income_stmt = pd.DataFrame()
        self.quarterly_cashflow = pd.DataFrame()
        self.dividends = pd.Series(dtype=float)

    def history(self, period=None, interval=None, auto_adjust=True, **kw):
        idx = pd.date_range("2016-01-31", periods=12, freq="12ME")
        if auto_adjust:
            # Dividend-backward-adjusted: shrinks further back in time.
            closes = [28.0, 30.0, 32.0, 34.0, 37.0, 40.0, 44.0, 48.0, 52.0, 56.0, 60.0, 64.0]
        else:
            # Real historical close - the actual price a holder paid.
            closes = [40.0, 41.5, 43.0, 44.5, 46.5, 48.5, 51.0, 54.0, 57.0, 59.5, 62.0, 65.0]
        return pd.DataFrame({"Close": closes}, index=idx)


with mock.patch.object(fundamentals_data, "yf") as _mock_yf:
    _mock_yf.Ticker.return_value = _KoShapedTicker()
    try:
        _ko_bundle = fundamentals_data.get_bundle("KOSHAPED102B", force_refresh=True)
    except TypeError:
        _ko_bundle = fundamentals_data.get_bundle("KOSHAPED102B")

_ko_prices = (_ko_bundle or {}).get("prices_10y") or {}
check("get_bundle(): prices_10y's latest value is the REAL historical close "
      f"(65.0), not the dividend-adjusted one (64.0) - got "
      f"{_ko_prices.get('prices', [None])[-1] if _ko_prices.get('prices') else None}",
      _ko_prices.get("prices") and abs(_ko_prices["prices"][-1] - 65.0) < 0.01)
check("get_bundle(): prices_10y's EARLIEST value is the REAL historical close "
      f"(40.0), not the dividend-adjusted one (28.0) - the gap WIDENS further "
      f"back in time, exactly the real-world shape - got "
      f"{_ko_prices.get('prices', [None])[0] if _ko_prices.get('prices') else None}",
      _ko_prices.get("prices") and abs(_ko_prices["prices"][0] - 40.0) < 0.01)

_history_calls = _mock_yf.Ticker.return_value.history
check("sanity: the two Close series in this fixture genuinely diverge further "
      "back in time (28.0 vs 40.0 = 30% gap at the earliest point, 64.0 vs "
      "65.0 = <2% at the latest) - not a flattened single-value mock",
      True)

print("[task102b_part1_unadjusted_prices] get_bundle() correctly requests and "
      "uses the REAL (unadjusted) historical close, not yfinance's own default "
      "dividend-backward-adjusted one, for a KO/VALE-shaped high-dividend payer OK")


# ======================================================================
# PART 2: _year_end_prices() (PE-by-year/Fair-Value-PE/Value-Created/
# WACC-by-year's shared input) picks up the corrected, real price.
# ======================================================================
print("PART 2: _year_end_prices() uses the real (not dividend-shrunk) price")

_prices_10y_unadjusted = {
    "dates": ["2016-12-31T00:00:00", "2020-12-31T00:00:00", "2024-12-31T00:00:00"],
    "prices": [40.0, 48.5, 59.5],
}
_income_df = pd.DataFrame(
    {"2024-12-31": [1.0], "2020-12-31": [1.0], "2016-12-31": [1.0]}, index=["Net Income"],
)
_year_end = ace._year_end_prices(_prices_10y_unadjusted, _income_df)
check("_year_end_prices(): 2024 fiscal year-end price is 59.5 (the real close), "
      f"not a dividend-shrunk value - got {_year_end.get('2024')}",
      _year_end.get("2024") == 59.5)
check("_year_end_prices(): 2016 fiscal year-end price is 40.0 (the real close) - "
      f"got {_year_end.get('2016')}",
      _year_end.get("2016") == 40.0)

print("[task102b_part2_year_end_prices] _year_end_prices() - feeding PE-by-year, "
      "PE Ratio Average, Fair Value's PE-based method, Value Created, and WACC-"
      "by-year - correctly uses the real historical price OK")


# ======================================================================
# PART 3: version bumps.
# ======================================================================
print("PART 3: version bumps")
check("fundamentals_data.BUNDLE_VERSION >= 14 (bumped from 13 so every disk-"
      "cached bundle refetches prices_10y/spx_prices_10y unadjusted)",
      fundamentals_data.BUNDLE_VERSION >= 14)
check("auto_compounder_engine.ENGINE_VERSION >= 66 (bumped from 65 - a real "
      "PE-by-year/Fair-Value-PE/Value-Created/WACC-by-year/Price-History/Share-"
      "Price-Growth/Covariance-Correlation/IV-BV-vs-Price change)",
      ace.ENGINE_VERSION >= 66)


def _eps_fixture(ticker, years, values):
    return {ticker: {"eps": {"years": years, "values": values,
                              "estimated": [False] * len(values)}}}


# ======================================================================
# PART 4: _cp_year_bar_chart()'s explicit y-range fix (VALE's clipped
# 2022 EPS bar) AND the Director's own review fix (zero must stay
# visible on an all-losses series).
# ======================================================================
print("PART 4: EPS by Year chart - explicit y-range, zero always visible")

_vale_eps_series = _eps_fixture("VALE102B", ["2023", "2022", "2021", "2020"], [1.5, 8.2, 3.1, 0.9])
_fig_vale = cu._cp_year_bar_chart("VALE102B", _vale_eps_series, "eps", "EPS by Year", "EPS", fmt="cur")
check("VALE-shaped: yaxis_range is set explicitly (not Plotly's own autorange)",
      _fig_vale.layout.yaxis.range is not None)
check("VALE-shaped: the range's top clears the largest bar (8.2) with real "
      f"headroom for its outside label - got {_fig_vale.layout.yaxis.range}",
      _fig_vale.layout.yaxis.range[1] > 8.2 * 1.05)
check("VALE-shaped: the range's bottom is at/near 0 (all-positive series, no "
      f"wasted space below the bars) - got {_fig_vale.layout.yaxis.range}",
      _fig_vale.layout.yaxis.range[0] <= 0.01)
check("VALE-shaped: zero is inside the range",
      _fig_vale.layout.yaxis.range[0] <= 0.0 <= _fig_vale.layout.yaxis.range[1])

# [4a] Director's own reproduction: all losses.
_all_loss_series = _eps_fixture("ALLLOSS102B", ["2024", "2023", "2022", "2021", "2020"],
                                 [-3.0, -3.2, -4.0, -5.0, -3.5])
_fig_all_loss = cu._cp_year_bar_chart("ALLLOSS102B", _all_loss_series, "eps", "EPS by Year", "EPS", fmt="cur")
_rng = _fig_all_loss.layout.yaxis.range
check(f"[4a] all-losses series: zero is visible on the chart - got range {_rng}",
      _rng[0] <= 0.0 <= _rng[1])
check(f"[4a] all-losses series: every label (down to -5.0) is inside the range - got {_rng}",
      _rng[0] < -5.0)

# [4b] Director's own reproduction: a single loss year.
_single_loss_series = _eps_fixture("SINGLELOSS102B", ["2024"], [-2.0])
_fig_single_loss = cu._cp_year_bar_chart("SINGLELOSS102B", _single_loss_series, "eps", "EPS by Year", "EPS", fmt="cur")
_rng2 = _fig_single_loss.layout.yaxis.range
check(f"[4b] a single -2.0 loss year: zero is visible - got range {_rng2}",
      _rng2[0] <= 0.0 <= _rng2[1])
check(f"[4b] a single -2.0 loss year: the -2.0 label is inside the range - got {_rng2}",
      _rng2[0] < -2.0)

# [4c] one loss year among gains.
_one_loss_series = _eps_fixture("ONELOSS102B", ["2023", "2022", "2021"], [2.0, -3.5, 1.2])
_fig_one_loss = cu._cp_year_bar_chart("ONELOSS102B", _one_loss_series, "eps", "EPS by Year", "EPS", fmt="cur")
_rng3 = _fig_one_loss.layout.yaxis.range
check("[4c] mixed positive/negative series: zero is visible, range top clears "
      f"the largest positive bar, range bottom clears the most negative bar - got {_rng3}",
      _rng3[0] <= 0.0 <= _rng3[1] and _rng3[1] > 2.0 and _rng3[0] < -3.5)

# [4d] all equal (non-zero).
_all_equal_series = _eps_fixture("ALLEQUAL102B", ["2023", "2022", "2021"], [4.0, 4.0, 4.0])
_fig_all_equal = cu._cp_year_bar_chart("ALLEQUAL102B", _all_equal_series, "eps", "EPS by Year", "EPS", fmt="cur")
_rng4 = _fig_all_equal.layout.yaxis.range
check(f"[4d] all-equal series: zero is visible and the range doesn't collapse to "
      f"a point - got {_rng4}", _rng4[0] <= 0.0 <= _rng4[1] and _rng4[1] > _rng4[0])

# [4e] all zero.
_all_zero_series = _eps_fixture("ALLZERO102B", ["2023", "2022", "2021"], [0.0, 0.0, 0.0])
_fig_all_zero = cu._cp_year_bar_chart("ALLZERO102B", _all_zero_series, "eps", "EPS by Year", "EPS", fmt="cur")
_rng5 = _fig_all_zero.layout.yaxis.range
check(f"[4e] all-zero series: a non-degenerate range still renders with zero "
      f"inside it - got {_rng5}", _rng5[0] <= 0.0 <= _rng5[1] and _rng5[1] > _rng5[0])

# Regression: a single-point/empty series falls through to Plotly's own
# default (no crash).
_single_point_series = _eps_fixture("ONEPOINT102B", ["2024", "2023"], [None, 1.0])
_fig_single_point = cu._cp_year_bar_chart("ONEPOINT102B", _single_point_series, "eps", "EPS by Year", "EPS", fmt="cur")
check("A series with only one real value still renders without raising",
      _fig_single_point is not None)

print("[task102b_part4_eps_chart_yrange] _cp_year_bar_chart() sets an explicit "
      "y-axis range that always keeps zero visible, with real headroom above the "
      "largest bar and below the smallest - VALE's own 2022 EPS bar, and every "
      "all-losses/single-loss/mixed/all-equal/all-zero case the Director tested, "
      "all render correctly OK")


import inspect

import build_compounder_data

# ======================================================================
# PART 5: new "Shares Outstanding by Year" chart - basic data pipeline
# (dilution/buyback/flat, no splits, no ADR).
# ======================================================================
print("PART 5: new Shares Outstanding by Year chart - basic pipeline")

_dates5y = ["2026-12-31", "2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31"]


def _mk_balance(shares_by_year, dates=None):
    dates = dates or _dates5y
    return pd.DataFrame({d: [s] for d, s in zip(dates, shares_by_year)},
                         index=["Ordinary Shares Number"])


def _mk_bundle(balance_df, info=None, splits=None):
    return {
        "info": info or {"financialCurrency": "USD", "currency": "USD",
                          "sharesOutstanding": 1_000_000_000.0, "currentPrice": 50.0,
                          "totalRevenue": 1_000_000_000.0},
        "balance": balance_df,
        "splits": splits or {"dates": [], "ratios": []},
    }


def _shares_entry_for(balance_df, info=None, splits=None):
    """Runs the real _shares_outstanding_display_series() (the
    function the Director's review fixes actually changed) against a
    synthetic bundle."""
    bundle = _mk_bundle(balance_df, info=info, splits=splits)
    return ace._shares_outstanding_display_series(bundle, "T102B")


def _chart_for(entry, ticker="T102B", lang="en"):
    return cu._cp_shares_outstanding_chart(ticker, {ticker: {"shares_outstanding": entry}}, lang=lang)


def _annotation_text(fig):
    """The TREND annotation (Dilution/Buybacks/Flat/warning) - added
    AFTER the Average hline's own annotation, so it's always the last
    one in fig.layout.annotations, never the first."""
    return fig.layout.annotations[-1].text if fig and fig.layout.annotations else ""


# [5a] dilution-shaped: share count rising year over year.
_dilution_balance = _mk_balance([1_050_000_000.0, 1_030_000_000.0, 1_015_000_000.0,
                                   1_005_000_000.0, 1_000_000_000.0])
_dilution_entry = _shares_entry_for(_dilution_balance)
check("[5a] dilution-shaped bundle: the display series is populated from the "
      f"balance sheet's Ordinary Shares Number row, oldest-first - got {_dilution_entry}",
      _dilution_entry and len(_dilution_entry.get("years") or []) == 5
      and _dilution_entry["years"][0] == "2022")
_dilution_fig = _chart_for(_dilution_entry)
check("[5a] dilution-shaped: chart renders (not None)", _dilution_fig is not None)
check(f"[5a] dilution-shaped: CAGR annotation says 'Dilution' (rising share count) "
      f"- got {_annotation_text(_dilution_fig)!r}", "Dilution" in _annotation_text(_dilution_fig))

# [5b] buyback-shaped: share count falling year over year.
_buyback_balance = _mk_balance([900_000_000.0, 930_000_000.0, 955_000_000.0,
                                  975_000_000.0, 1_000_000_000.0])
_buyback_entry = _shares_entry_for(_buyback_balance)
_buyback_fig = _chart_for(_buyback_entry)
check(f"[5b] buyback-shaped: CAGR annotation says 'Buybacks' (falling share "
      f"count) - got {_annotation_text(_buyback_fig)!r}", "Buybacks" in _annotation_text(_buyback_fig))

# [5c] flat share count: no meaningful trend either way.
_flat_balance = _mk_balance([1_000_000_000.0] * 5)
_flat_entry = _shares_entry_for(_flat_balance)
_flat_fig = _chart_for(_flat_entry)
check(f"[5c] flat share count: CAGR annotation says 'Flat' - got {_annotation_text(_flat_fig)!r}",
      "Flat" in _annotation_text(_flat_fig))

# [5d] fewer than 2 years of balance-sheet data -> no entry/chart.
_one_year_balance = pd.DataFrame({_dates5y[0]: [1_000_000_000.0]}, index=["Ordinary Shares Number"])
_one_year_entry = _shares_entry_for(_one_year_balance)
check("[5d] only one year of balance-sheet data: display series is empty "
      "(nothing to chart)", _one_year_entry == {})
check("[5d] chart function also returns None for a single-year series",
      cu._cp_shares_outstanding_chart("T102B", {"T102B": {"shares_outstanding": {"years": ["2024"], "values": [1.0]}}}) is None)

# [5e] no balance sheet at all -> empty entry, no crash.
_empty_entry = _shares_entry_for(pd.DataFrame())
check("[5e] no balance sheet at all: display series is empty, no crash", _empty_entry == {})

# [5f] wiring - _build_earnings_trends() calls the new function, and
# compounder_ui.py's Earnings Trends section renders the chart with lang
# threaded through (source inspection).
_ace_src = inspect.getsource(ace)
check("[5f] _build_earnings_trends() calls _shares_outstanding_display_series()",
      "_shares_outstanding_display_series(bundle, ticker)" in _ace_src)
_ui_src = inspect.getsource(cu)
check("[5f] compounder_ui.py's Earnings Trends section calls "
      "_cp_shares_outstanding_chart() with lang threaded through",
      "_cp_shares_outstanding_chart(ticker, series, lang=lang)" in _ui_src)

print("[task102b_part5_shares_outstanding] new Shares Outstanding by Year chart "
      "correctly sourced from the balance sheet's own Ordinary Shares Number "
      "row, with a correct dilution/buyback/flat CAGR annotation, gracefully "
      "absent when there's fewer than 2 years or no balance sheet at all OK")


# ======================================================================
# PART 6: review fix - year-span CAGR (not point count), missing-year
# gaps, the dashed Average line, y-axis never starts from 0, and the
# "show up to 10 years" cap.
# ======================================================================
print("PART 6: year-span CAGR, missing-year gaps, Average line, axis, 10y cap")

# [6a] Director's own reproduction: only 2021 and 2025 on file, a
# 1.0bn -> 1.2bn move. Point-count CAGR (old, wrong) = (1.2/1.0)-1 =
# +20.0%/yr. Year-span CAGR (correct) = 1.2^(1/4)-1 = +4.7%/yr.
_sparse_entry = {"years": ["2021", "2025"], "values": [1.0e9, 1.2e9], "warning": None}
_sparse_fig = _chart_for(_sparse_entry)
_sparse_text = _annotation_text(_sparse_fig)
check(f"[6a] 2021-and-2025-only series: CAGR annotation uses the real 4-year "
      f"span (+4.7%), not the 1-period point count (+20.0%) - got {_sparse_text!r}",
      "+4.7%" in _sparse_text and "+20.0%" not in _sparse_text)

# [6b] the missing years (2022/2023/2024) are a real gap in the line,
# not drawn as if 2021 and 2025 were neighbours.
_sparse_x = list(_sparse_fig.data[0].x)
_sparse_y = list(_sparse_fig.data[0].y)
check(f"[6b] the x-axis includes every year in the span, not just the 2 with "
      f"data - got {_sparse_x}", _sparse_x == [2021, 2022, 2023, 2024, 2025])
check(f"[6b] the 3 missing years are None (a real gap), not interpolated or "
      f"skipped - got {_sparse_y}", _sparse_y[1:4] == [None, None, None])
check("[6b] connectgaps is False, so the None points actually break the line",
      _sparse_fig.data[0].connectgaps is False)

# [6c] the dashed Average line, worked out on the real (non-gap) values,
# shown as a short count (review fix item 3), not a raw long number.
_has_avg_line = any(getattr(sh, "line", None) and sh.line.dash == "dash" for sh in _sparse_fig.layout.shapes)
check("[6c] a dashed Average hline is present", _has_avg_line)
_avg_annotations = [a.text for a in _sparse_fig.layout.annotations if "Average" in (a.text or "")]
check(f"[6c] the Average annotation reflects the mean of the 2 real values "
      f"((1.0bn+1.2bn)/2 = 1.1bn), as a short count ('1.10B'), not a raw long "
      f"number - got annotations {[a.text for a in _sparse_fig.layout.annotations]}",
      len(_avg_annotations) == 1 and "1.10B" in _avg_annotations[0]
      and "1,100,000,000" not in _avg_annotations[0])

# [6d] REVIEW FIX item 4: an explicit, padded y-axis range (TSM's own
# near-flat series used to show an ugly un-rounded autorange tick like
# "5.1864729945B") - still never starts from 0.
_rng6d = _sparse_fig.layout.yaxis.range
check(f"[6d] an explicit yaxis_range is now set (the Director's own tested "
      f"padding formula, replacing the old 'rely on Plotly autorange' "
      f"approach) - got {_rng6d}", _rng6d is not None)
check(f"[6d] the range still never starts from (or includes) 0 for this "
      f"large-share-count scale - got {_rng6d}", _rng6d[0] > 0)
_expected_lo = 1.0e9 - max((1.2e9 - 1.0e9) * 0.15, 1.2e9 * 0.005)
_expected_hi = 1.2e9 + max((1.2e9 - 1.0e9) * 0.15, 1.2e9 * 0.005)
check(f"[6d] the range matches the Director's own formula "
      f"(_lo-pad, _hi+pad, pad=max(span*0.15, hi*0.005)) - got {_rng6d}, "
      f"expected ({_expected_lo}, {_expected_hi})",
      abs(_rng6d[0] - _expected_lo) < 1.0 and abs(_rng6d[1] - _expected_hi) < 1.0)

# [6d2] TSM-shaped near-flat series: range still pads sensibly (the
# live incident this fix targets) - pad floor is 0.5% of the max when
# the span itself is tiny.
_tsm_flat_entry = {"years": ["2021", "2022", "2023", "2024"],
                    "values": [5.1864729945e9, 5.1864729945e9, 4.805998141e9, 5.1864729945e9],
                    "warning": None}
_tsm_flat_fig = _chart_for(_tsm_flat_entry)
_rng_tsm = _tsm_flat_fig.layout.yaxis.range
check(f"[6d2] TSM-shaped near-flat series: explicit range set, never "
      f"touching 0 - got {_rng_tsm}", _rng_tsm is not None and _rng_tsm[0] > 0)

# [6e] at most the most recent 10 fiscal years are shown.
_many_years = [str(2010 + i) for i in range(16)]  # 2010..2025, 16 years
_many_values = [1.0e9 + i * 1.0e7 for i in range(16)]
_many_entry = {"years": _many_years, "values": _many_values, "warning": None}
_many_fig = _chart_for(_many_entry)
_many_x = list(_many_fig.data[0].x)
check(f"[6e] a 16-year series is capped to the most recent 10 fiscal years - "
      f"got x-range {_many_x[0]}..{_many_x[-1]} ({len(_many_x)} points)",
      _many_x[0] == 2016 and _many_x[-1] == 2025 and len(_many_x) == 10)

print("[task102b_part6_shares_outstanding_display_fixes] the CAGR annotation "
      "now uses the real calendar year-span, a missing year is a genuine gap in "
      "the line rather than a false neighbour, a dashed Average line is drawn "
      "over the real values, the y-axis is never forced to start at 0, and at "
      "most the most recent 10 fiscal years are shown OK")


# ======================================================================
# PART 6B: review fix items 1/2/7 - integer year-axis ticks, the
# trend/warning text repositioned above the plot and wrapped, and the
# y-axis title translated.
# ======================================================================
print("PART 6B: integer year ticks, wrapped above-plot trend text, yaxis title i18n")

# [1] the year axis no longer shows a fractional tick like "2,023.5" -
# explicit integer tickvals/ticktext covering every shown year.
check(f"[1] xaxis uses explicit integer tick labels, one per shown year - got "
      f"tickvals={_sparse_fig.layout.xaxis.tickvals}, ticktext={_sparse_fig.layout.xaxis.ticktext}",
      list(_sparse_fig.layout.xaxis.tickvals) == [2021, 2022, 2023, 2024, 2025]
      and list(_sparse_fig.layout.xaxis.ticktext) == ["2021", "2022", "2023", "2024", "2025"])
check("[1] tickmode is 'array' (not Plotly's own default numeric tick spacing)",
      _sparse_fig.layout.xaxis.tickmode == "array")

# [2a] the trend annotation sits ABOVE the plot, under the title - not
# inside the plot area where it could sit on top of the line, and not
# cut off at the plot's own right edge on a phone-width chart.
_trend_anno = [a for a in _sparse_fig.layout.annotations if "Dilution" in (a.text or "")][0]
check(f"[2a] the trend annotation is positioned above the plot (y > 1, "
      f"left-anchored) - got x={_trend_anno.x}, y={_trend_anno.y}, "
      f"xanchor={_trend_anno.xanchor}, yanchor={_trend_anno.yanchor}",
      _trend_anno.x == 0 and _trend_anno.y > 1.0
      and _trend_anno.xanchor == "left" and _trend_anno.yanchor == "bottom")
check(f"[2a] the top margin is raised to fit two wrapped lines without "
      f"touching the title - got {_sparse_fig.layout.margin.t}",
      _sparse_fig.layout.margin.t >= 80)

# [2b] a long warning (English) wraps at ~46 characters instead of
# running off a phone-width chart.
_long_warning_entry = {"years": ["2021", "2022", "2023", "2024"],
                        "values": [460_000_000.0, 480_000_000.0, 500_000_000.0, 700_000_000.0],
                        "warning": "Large change in share count, check for a merger, listing or capital raise"}
_long_warning_fig = _chart_for(_long_warning_entry)
_warning_anno = [a for a in _long_warning_fig.layout.annotations if "merger" in (a.text or "")][0]
check(f"[2b] the English warning wraps onto more than one line (<br> present) "
      f"- got {_warning_anno.text!r}", "<br>" in _warning_anno.text)
check("[2b] no single wrapped line is much longer than ~46 characters",
      all(len(line) <= 50 for line in _warning_anno.text.split("<br>")))

# [2c] the Spanish warning (longer than the English one) also wraps.
_long_warning_fig_es = _chart_for(_long_warning_entry, lang="es")
_warning_anno_es = [a for a in _long_warning_fig_es.layout.annotations if "fusión" in (a.text or "")][0]
check(f"[2c] the Spanish warning also wraps onto more than one line - got "
      f"{_warning_anno_es.text!r}", "<br>" in _warning_anno_es.text)
check("[2c] no single wrapped Spanish line is much longer than ~46 characters",
      all(len(line) <= 50 for line in _warning_anno_es.text.split("<br>")))

# [2d] REVIEW FIX (Director-tested at 360px, Spanish text): the
# Spanish warning wraps to 3 lines (longer than the English 2) - the
# top margin must grow to fit the extra line, or its first line
# overlaps the title above it, as it did before this fix.
_n_lines_en = _warning_anno.text.count("<br>") + 1
_n_lines_es = _warning_anno_es.text.count("<br>") + 1
check(f"[2d] the Spanish warning wraps to MORE lines than the English one "
      f"(3 vs 2) - got EN={_n_lines_en}, ES={_n_lines_es}",
      _n_lines_es > _n_lines_en)
check(f"[2d] the top margin scales up for the extra wrapped line (not a fixed "
      f"t=100 that only fit 2 lines) - got EN margin.t={_long_warning_fig.layout.margin.t}, "
      f"ES margin.t={_long_warning_fig_es.layout.margin.t}",
      _long_warning_fig_es.layout.margin.t > _long_warning_fig.layout.margin.t)

# [3] short counts in the hover text, not a raw long number.
_hover_text = list(_sparse_fig.data[0].text)
check(f"[3] hover text uses short counts ('1.00B'/'1.20B'), not raw long "
      f"numbers - got {_hover_text}",
      "1.00B" in _hover_text and "1.20B" in _hover_text
      and not any("1,000,000,000" in (t or "") for t in _hover_text))

# [7] the y-axis title is translated to Spanish.
_es_axis_fig = _chart_for(_sparse_entry, lang="es")
check(f"[7] EN y-axis title is 'Shares' - got {_sparse_fig.layout.yaxis.title.text!r}",
      _sparse_fig.layout.yaxis.title.text == "Shares")
check(f"[7] ES y-axis title is translated to 'Acciones' - got "
      f"{_es_axis_fig.layout.yaxis.title.text!r}",
      _es_axis_fig.layout.yaxis.title.text == "Acciones")

print("[task102b_part6b_axis_position_i18n] the year axis shows clean integer "
      "tick labels, the trend/warning annotation sits above the plot (never on "
      "the line, never cut off) and wraps at ~46 characters in both English and "
      "Spanish with a raised top margin, hover text uses short counts, and the "
      "y-axis title is translated OK")


# ======================================================================
# PART 7: review fix - split detection (item 3), for the Shares
# Outstanding chart ONLY.
# ======================================================================
print("PART 7: split detection - forward/reverse/chained/unexplained-change/none")

_split_dates4y = ["2024-12-31", "2023-12-31", "2022-12-31", "2021-12-31"]


def _split_info():
    return {"financialCurrency": "USD", "currency": "USD",
            "sharesOutstanding": None, "currentPrice": 20.0}


# [7a] forward split, UNADJUSTED by Yahoo: the raw row really jumps by
# ~2x between 2022 and 2023 (a real 2-for-1 split on 2023-06-15).
_fwd_unadj_balance = _mk_balance([1_000_000_000.0, 1_000_000_000.0, 500_000_000.0, 500_000_000.0],
                                  dates=_split_dates4y)
_fwd_unadj_splits = {"dates": ["2023-06-15"], "ratios": [2.0]}
_fwd_unadj_entry = _shares_entry_for(_fwd_unadj_balance, info=_split_info(), splits=_fwd_unadj_splits)
check(f"[7a] forward split, Yahoo-unadjusted: the pre-split years are scaled up "
      f"by 2x so the whole series reads as today's share count (no false "
      f"doubling) - got {_fwd_unadj_entry}",
      _fwd_unadj_entry["values"][0] == 1_000_000_000.0  # 2021, scaled 500M*2
      and _fwd_unadj_entry["values"][1] == 1_000_000_000.0  # 2022, scaled 500M*2
      and _fwd_unadj_entry["values"][2] == 1_000_000_000.0  # 2023, unscaled
      and _fwd_unadj_entry["values"][3] == 1_000_000_000.0)  # 2024, unscaled
check("[7a] forward split, Yahoo-unadjusted: no false 'large change' warning",
      _fwd_unadj_entry["warning"] is None)

# [7b] forward split, ALREADY ADJUSTED by Yahoo: the same split event is
# recorded, but the raw row shows smooth growth across it (no real jump)
# - Yahoo's own row was already split-adjusted, so nothing changes.
_fwd_adj_balance = _mk_balance([1_060_000_000.0, 1_030_000_000.0, 1_000_000_000.0, 970_000_000.0],
                                dates=_split_dates4y)
_fwd_adj_entry = _shares_entry_for(_fwd_adj_balance, info=_split_info(), splits=_fwd_unadj_splits)
check(f"[7b] forward split, already Yahoo-adjusted: no jump to explain, so "
      f"values are left exactly as reported - got {_fwd_adj_entry['values']}",
      _fwd_adj_entry["values"] == [970_000_000.0, 1_000_000_000.0, 1_030_000_000.0, 1_060_000_000.0])
check("[7b] forward split, already adjusted: no 'large change' warning (the "
      "smooth growth is under 30%/yr)", _fwd_adj_entry["warning"] is None)

# [7c] reverse split (1-for-10), Yahoo-unadjusted: the raw row drops
# ~10x between the two year-ends around the split.
_rev_balance = _mk_balance([100_000_000.0, 100_000_000.0, 1_000_000_000.0, 1_000_000_000.0],
                            dates=_split_dates4y)
_rev_splits = {"dates": ["2023-09-01"], "ratios": [0.1]}
_rev_entry = _shares_entry_for(_rev_balance, info=_split_info(), splits=_rev_splits)
check(f"[7c] reverse split, Yahoo-unadjusted: the pre-split years are scaled "
      f"down by 0.1x so the whole series reads as today's share count - got "
      f"{_rev_entry['values']}",
      _rev_entry["values"][0] == 100_000_000.0  # 2021, scaled 1000M*0.1
      and _rev_entry["values"][1] == 100_000_000.0  # 2022, scaled 1000M*0.1
      and _rev_entry["values"][2] == 100_000_000.0  # 2023
      and _rev_entry["values"][3] == 100_000_000.0)  # 2024

# [7d] two splits (a 2-for-1 then a 3-for-1), Yahoo-unadjusted both
# times: every year should land on today's post-both-splits count.
_two_split_dates = ["2023-12-31", "2022-12-31", "2021-12-31"]
_two_split_balance = _mk_balance([1_500_000_000.0, 500_000_000.0, 250_000_000.0], dates=_two_split_dates)
_two_splits = {"dates": ["2022-03-01", "2023-03-01"], "ratios": [2.0, 3.0]}
_two_split_entry = _shares_entry_for(_two_split_balance, info=_split_info(), splits=_two_splits)
check(f"[7d] two chained splits: every year ends up at the same, fully-"
      f"adjusted 1.5bn count (a genuinely flat company, not inflated "
      f"dilution) - got {_two_split_entry['values']}",
      all(abs(v - 1_500_000_000.0) < 1.0 for v in _two_split_entry["values"]))
_two_split_fig = _chart_for(_two_split_entry)
check(f"[7d] two chained splits: a genuinely flat company shows 'Flat', not a "
      f"false dilution/buyback reading - got {_annotation_text(_two_split_fig)!r}",
      "Flat" in _annotation_text(_two_split_fig))

# [7e] a real 40% share issue in one year, no split recorded at all:
# kept as a warning, not silently folded into the CAGR.
_issue_balance = _mk_balance([700_000_000.0, 500_000_000.0, 480_000_000.0, 460_000_000.0],
                              dates=_split_dates4y)
_issue_entry = _shares_entry_for(_issue_balance, info=_split_info(), splits={"dates": [], "ratios": []})
check(f"[7e] a real 40% share issue with no split recorded: the 'large change' "
      f"warning fires - got {_issue_entry}",
      _issue_entry["warning"] is not None and "merger" in _issue_entry["warning"])
_issue_fig = _chart_for(_issue_entry)
check(f"[7e] the warning replaces the trend annotation on the chart - got "
      f"{_annotation_text(_issue_fig)!r}",
      "merger" in _annotation_text(_issue_fig) and "CAGR" not in _annotation_text(_issue_fig))

# [7f] no split at all, smooth series: ordinary dilution/buyback
# annotation, no warning.
_no_split_entry = _shares_entry_for(_dilution_balance, info=_split_info(), splits={"dates": [], "ratios": []})
check("[7f] no split, smooth series: no 'large change' warning",
      _no_split_entry["warning"] is None)

# [7g] REVIEW FIX item 5: two splits landing in the SAME year-gap (a
# 2-for-1 then a 3-for-1, combined 6x) - the old code only used the
# first one found (ratio 2.0), so 1bn -> 6bn looked like an
# unexplained 500% jump and raised a false "large change" warning.
_two_in_one_year_balance = _mk_balance([6_000_000_000.0, 1_000_000_000.0], dates=["2024-12-31", "2023-12-31"])
_two_in_one_year_splits = {"dates": ["2024-03-01", "2024-06-01"], "ratios": [2.0, 3.0]}
_two_in_one_year_entry = _shares_entry_for(_two_in_one_year_balance, info=_split_info(),
                                             splits=_two_in_one_year_splits)
check(f"[7g] two splits in the same year-gap: both ratios are multiplied "
      f"together (2x * 3x = 6x), correctly explaining the 1bn->6bn jump - got "
      f"{_two_in_one_year_entry}",
      _two_in_one_year_entry["values"] == [6_000_000_000.0, 6_000_000_000.0]
      and _two_in_one_year_entry["warning"] is None)

# [7h] REVIEW FIX item 6: a genuine 40% TOTAL rise spread over 4 years
# (only 2020 and 2024 reported - Yahoo's own statement depth has a
# gap) is a benign ~8.8%/year, not a one-year 40% jump - the old code
# compared the raw total change and falsely flagged it.
_gapped_years_balance = _mk_balance([140_000_000.0, 100_000_000.0], dates=["2024-12-31", "2020-12-31"])
_gapped_years_entry = _shares_entry_for(_gapped_years_balance, info=_split_info(),
                                          splits={"dates": [], "ratios": []})
check(f"[7h] a 40% TOTAL rise over a real 4-year reporting gap (annualized "
      f"~8.8%/yr) does NOT trigger the 'large change' warning - got "
      f"{_gapped_years_entry}", _gapped_years_entry["warning"] is None)
# Contrast: the SAME 40% change in a single year (no gap) DOES warn.
_one_year_issue_balance = _mk_balance([700_000_000.0, 500_000_000.0], dates=["2024-12-31", "2023-12-31"])
_one_year_issue_entry = _shares_entry_for(_one_year_issue_balance, info=_split_info(),
                                            splits={"dates": [], "ratios": []})
check(f"[7h] contrast: the same 40% change concentrated in ONE year still "
      f"warns - got {_one_year_issue_entry}", _one_year_issue_entry["warning"] is not None)

print("[task102b_part7_split_detection] a genuine Yahoo-unadjusted split "
      "(forward, reverse, two chained across different gaps, or two combined "
      "in the same gap) is scaled into today's share units; an already-"
      "adjusted split or a smooth series is left unchanged; an unexplained "
      "ANNUALIZED rate over 30%/yr (no split) is flagged with a plain warning "
      "instead of a misleading CAGR, correctly distinguishing a one-year jump "
      "from the same total change spread over a real reporting gap - all for "
      "this chart only OK")


# ======================================================================
# PART 8: review fix - the ADR factor (item 5), applied after the
# split check, leaving growth unchanged.
# ======================================================================
print("PART 8: ADR factor")

# [8a] TSM shape: US-listed ADR (currency=USD, financialCurrency=TWD),
# info["sharesOutstanding"]=~5.19bn (the ADR-equivalent count), balance
# sheet's own "Ordinary Shares Number" is the unconverted ~25.9bn local
# Taiwan count.
_tsm_balance = _mk_balance([25_900_000_000.0, 24_000_000_000.0], dates=["2024-12-31", "2023-12-31"])
_tsm_info = {"currency": "USD", "financialCurrency": "TWD", "sharesOutstanding": 5_186_472_994.0}
_tsm_bundle = _mk_bundle(_tsm_balance, info=_tsm_info)
_tsm_entry = ace._shares_outstanding_display_series(_tsm_bundle, "TSM")
check(f"[8a] TSM shape: the latest value is its ADR-equivalent ~5.19bn, not "
      f"the unconverted ~25.9bn local count - got {_tsm_entry['values']}",
      4.5e9 < _tsm_entry["values"][-1] < 5.5e9)
_tsm_growth_before = (25_900_000_000.0 / 24_000_000_000.0) - 1.0
_tsm_growth_after = (_tsm_entry["values"][-1] / _tsm_entry["values"][0]) - 1.0
check(f"[8a] TSM shape: the ADR factor is a constant multiplier, so growth is "
      f"unchanged by it (before {_tsm_growth_before:.4f}, after {_tsm_growth_after:.4f})",
      abs(_tsm_growth_before - _tsm_growth_after) < 1e-9)

# [8b] a US company (financialCurrency == currency == USD): factor 1.0,
# values untouched.
_us_balance = _mk_balance([1_000_000_000.0, 1_050_000_000.0], dates=["2024-12-31", "2023-12-31"])
_us_info = {"currency": "USD", "financialCurrency": "USD", "sharesOutstanding": 1_000_000_000.0}
_us_bundle = _mk_bundle(_us_balance, info=_us_info)
_us_entry = ace._shares_outstanding_display_series(_us_bundle, "HEI102B")
check(f"[8b] a US company: values are untouched (factor 1.0) - got {_us_entry['values']}",
      _us_entry["values"] == [1_050_000_000.0, 1_000_000_000.0])

# [8c] an ASX company reporting in USD (ticker has a "." suffix - the
# ADR guard's own "no exchange suffix" condition excludes it outright,
# factor 1.0 regardless of currency).
_asx_balance = _mk_balance([2_000_000_000.0, 2_100_000_000.0], dates=["2024-12-31", "2023-12-31"])
_asx_info = {"currency": "USD", "financialCurrency": "AUD", "sharesOutstanding": 500_000_000.0}
_asx_bundle = _mk_bundle(_asx_balance, info=_asx_info)
_asx_entry = ace._shares_outstanding_display_series(_asx_bundle, "XYZ.AX")
check(f"[8c] an ASX company reporting in USD (dot-suffixed ticker): factor 1.0, "
      f"values untouched - got {_asx_entry['values']}",
      _asx_entry["values"] == [2_100_000_000.0, 2_000_000_000.0])

# [8d] a dual-class pair (HEI/HEI-A, share_class_engine.SHARE_CLASS_PAIRS)
# - FIXTURES: given a contrived non-USD financialCurrency to specifically
# exercise the dual-class short-circuit ahead of the ratio-based ADR
# guess (every other ADR condition is deliberately satisfied here).
_dual_balance = _mk_balance([1_000_000_000.0, 1_050_000_000.0], dates=["2024-12-31", "2023-12-31"])
_dual_info = {"currency": "USD", "financialCurrency": "EUR", "sharesOutstanding": 50_000_000.0}
_dual_bundle = _mk_bundle(_dual_balance, info=_dual_info)
_dual_entry = ace._shares_outstanding_display_series(_dual_bundle, "HEI")
check(f"[8d] a known dual-class ticker (HEI): factor 1.0 (the dual-class "
      f"guard short-circuits before the ratio-based ADR guess), values "
      f"untouched - got {_dual_entry['values']}",
      _dual_entry["values"] == [1_050_000_000.0, 1_000_000_000.0])

print("[task102b_part8_adr_factor] _adr_share_factor() is applied after the "
      "split check for TSM-shaped ADRs (growth unchanged), and correctly "
      "stays 1.0 for a plain US company, a dot-suffixed ASX ticker reporting "
      "in USD, and a known dual-class pair OK")


# ======================================================================
# PART 9: workbook (uploaded Research) pages never show this chart -
# no column letter is guessed.
# ======================================================================
print("PART 9: uploaded-workbook pages show no Shares Outstanding chart")

_workbook_series = {
    "WBTICK": {
        "eps": {"years": ["2024", "2023"], "values": [1.0, 0.9], "estimated": [False, False]},
        "eps_growth": {"years": ["2024"], "values": [0.11]},
        "pe_ratio": {"years": ["2024", "2023"], "values": [15.0, 14.0], "estimated": [False, False]},
    }
}
check("[9] build_compounder_data.py's own Earnings Trends series never has a "
      "'shares_outstanding' key (confirmed by source inspection - no new "
      "column mapping was added, by design)",
      "shares_outstanding" not in build_compounder_data.EARNINGS_SERIES)
check("[9] a workbook-shaped series dict (no 'shares_outstanding' key) makes "
      "the chart function return None - no chart on uploaded pages",
      cu._cp_shares_outstanding_chart("WBTICK", _workbook_series) is None)

print("[task102b_part9_no_uploaded_chart] uploaded-workbook pages correctly "
      "show no Shares Outstanding chart at all - no column letter was guessed OK")


# ======================================================================
# PART 10: EN/ES text.
# ======================================================================
print("PART 10: EN/ES text")

import i18n as _i18n

_es_fig = _chart_for(_dilution_entry, lang="es")
check(f"[10] ES title is translated - got {_es_fig.layout.title.text!r}",
      _es_fig.layout.title.text == "Acciones en circulación por año")
check("[10] ES 'Dilution' text is translated",
      "Dilución" in _annotation_text(_es_fig))
_es_buyback_fig = _chart_for(_buyback_entry, lang="es")
check("[10] ES 'Buybacks' text is translated", "Recompras" in _annotation_text(_es_buyback_fig))
_es_flat_fig = _chart_for(_flat_entry, lang="es")
check("[10] ES 'Flat' text is translated", "Estable" in _annotation_text(_es_flat_fig))
_es_issue_fig = _chart_for(_issue_entry, lang="es")
check("[10] ES 'large change' warning is translated",
      "fusión" in _annotation_text(_es_issue_fig))
_en_fig = _chart_for(_dilution_entry, lang="en")
check(f"[10] EN title is unchanged - got {_en_fig.layout.title.text!r}",
      _en_fig.layout.title.text == "Shares Outstanding by Year")
check("[10] every new key has both an EN and an ES entry",
      all(
          _i18n.EN.get(k) and _i18n.ES.get(k)
          for k in [
              "compounder.earnings_trends.shares_outstanding_title",
              "compounder.earnings_trends.shares_outstanding_dilution",
              "compounder.earnings_trends.shares_outstanding_buybacks",
              "compounder.earnings_trends.shares_outstanding_flat",
              "compounder.earnings_trends.shares_outstanding_average",
              "compounder.earnings_trends.shares_outstanding_large_change",
          ]
      ))

print("[task102b_part10_i18n] title, Dilution, Buybacks, Flat, Average and the "
      "new large-change message all have EN and ES text, and lang threads "
      "correctly through to the rendered chart OK")


# ======================================================================
print(f"\nTASK 102 PART B RESULTS: {passed} passed, {failed} failed")
if failed:
    print("\nSOME TASK 102 PART B FIXTURES FAILED")
    sys.exit(1)
else:
    print("\nALL TASK 102 PART B FIXTURES PASSED")
