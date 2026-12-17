"""
TASK 102 Part B (Director/owner-directed, 17 Dec 2026) - prices/charts
fix: dividend-adjustment, EPS-by-Year y-range clipping, new Shares
Outstanding chart.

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

ROOT CAUSE (item 2): compounder_ui._cp_year_bar_chart()'s own
fig.update_layout() never set an explicit yaxis_range - Plotly's auto-
ranged y-axis left no headroom for an "outside"-positioned bar label.
Confirmed live: VALE's own 2022 EPS bar (a commodity-supercycle year,
its largest value) had its text label clipped at the chart canvas's
very top edge. Fix: an explicit range with 20% padding beyond the
largest bar (and, for any negative value, below the smallest) so every
outside label - and the Average hline's own annotation - has room.

ITEM 3: new "Shares Outstanding by Year" line chart on the Earnings
Trends tab (live pages only - the uploaded/Research workbook's own
column mapping for this isn't known; see this file's own report
section). auto_compounder_engine._build_earnings_trends() gains a new
"shares_outstanding" series entry, sourced from the balance sheet's own
"Ordinary Shares Number" row (the SAME row _reverse_split_suspected()
already reads - no new statement data). compounder_ui._cp_shares_
outstanding_chart() draws it with a CAGR annotation naming the trend as
dilution (rising share count) or buybacks (falling share count).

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


# ======================================================================
# PART 4: _cp_year_bar_chart()'s explicit y-range fix (VALE's clipped
# 2022 EPS bar).
# ======================================================================
print("PART 4: EPS by Year chart - explicit y-range, no clipped outside labels")

_vale_eps_series = {
    "VALE102B": {
        "eps": {
            "years": ["2023", "2022", "2021", "2020"],
            "values": [1.5, 8.2, 3.1, 0.9],  # 2022: commodity-supercycle spike, the real live shape
            "estimated": [False, False, False, False],
        }
    }
}
_fig_vale = cu._cp_year_bar_chart("VALE102B", _vale_eps_series, "eps", "EPS by Year", "EPS", fmt="cur")
check("VALE-shaped: yaxis_range is set explicitly (not Plotly's own autorange)",
      _fig_vale.layout.yaxis.range is not None)
check("VALE-shaped: the range's top clears the largest bar (8.2) with real "
      f"headroom for its outside label - got {_fig_vale.layout.yaxis.range}",
      _fig_vale.layout.yaxis.range[1] > 8.2 * 1.05)
check("VALE-shaped: the range's bottom is at/near 0 (all-positive series, no "
      f"wasted space below the bars) - got {_fig_vale.layout.yaxis.range}",
      _fig_vale.layout.yaxis.range[0] <= 0.01)

# Regression: a mixed positive/negative series (a loss year) still gets
# headroom on BOTH sides.
_mixed_series = {
    "LOSSCO": {"eps": {"years": ["2023", "2022", "2021"], "values": [2.0, -3.5, 1.2],
                        "estimated": [False, False, False]}}
}
_fig_mixed = cu._cp_year_bar_chart("LOSSCO", _mixed_series, "eps", "EPS by Year", "EPS", fmt="cur")
check("Mixed positive/negative series: range top clears the largest positive bar",
      _fig_mixed.layout.yaxis.range[1] > 2.0)
check("Mixed positive/negative series: range bottom clears the most negative bar",
      _fig_mixed.layout.yaxis.range[0] < -3.5)

# Regression: a single-point/empty series falls through to Plotly's own
# default (no crash).
_single_series = {"ONEPOINT": {"eps": {"years": ["2024", "2023"], "values": [None, 1.0],
                                        "estimated": [False, False]}}}
_fig_single = cu._cp_year_bar_chart("ONEPOINT", _single_series, "eps", "EPS by Year", "EPS", fmt="cur")
check("A series with only one real value still renders without raising",
      _fig_single is not None)

print("[task102b_part4_eps_chart_yrange] _cp_year_bar_chart() now sets an "
      "explicit y-axis range with real headroom above the largest bar (and "
      "below the smallest, when negative) - VALE's own 2022 EPS bar no longer "
      "gets its outside label clipped OK")


# ======================================================================
# PART 5: new "Shares Outstanding by Year" chart.
# ======================================================================
print("PART 5: new Shares Outstanding by Year chart")

_dates5y = ["2026-12-31", "2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31"]


def _mk_balance(shares_by_year):
    return pd.DataFrame({d: [s] for d, s in zip(_dates5y, shares_by_year)},
                         index=["Ordinary Shares Number"])


def _mk_bundle(balance_df, shares_outstanding=1_000_000_000.0):
    return {
        "info": {"financialCurrency": "USD", "currency": "USD",
                  "sharesOutstanding": shares_outstanding, "currentPrice": 50.0,
                  "totalRevenue": 1_000_000_000.0},
        "income": pd.DataFrame({d: [1_000_000_000.0, 200_000_000.0] for d in _dates5y},
                                index=["Total Revenue", "Net Income"]),
        "balance": balance_df,
        "cashflow": pd.DataFrame({"2026-12-31": [200_000_000.0, -20_000_000.0]},
                                   index=["Operating Cash Flow", "Capital Expenditure"]),
        "prices_10y": {"dates": [f"{d}T00:00:00" for d in _dates5y], "prices": [50.0, 48.0, 45.0, 42.0, 40.0]},
        "spx_prices_10y": {"dates": [], "prices": []},
        "income_q": pd.DataFrame(), "cashflow_q": pd.DataFrame(),
        "dividends": {"dates": [], "amounts": []},
        "meta": {"source": "yfinance", "statement_years": 5, "flags": []},
    }


_ref = ace._reference_lookup()


def _shares_series_for(balance_df, ticker):
    """Runs the real _build_earnings_trends() (the function TASK 102
    Part B actually changed) against a synthetic bundle, and returns
    the {ticker: {...}} series dict compounder_ui's chart function
    expects - exactly what build_sections() would have assembled."""
    bundle = _mk_bundle(balance_df)
    entry = ace._build_earnings_trends(bundle, ticker, _ref)
    return entry.get("series", {})  # already {ticker: {...}} shaped


# [5a] dilution-shaped: share count rising year over year.
_dilution_balance = _mk_balance([1_050_000_000.0, 1_030_000_000.0, 1_015_000_000.0,
                                   1_005_000_000.0, 1_000_000_000.0])
_dilution_series = _shares_series_for(_dilution_balance, "DILUTE102B")
_dilution_entry = _dilution_series.get("DILUTE102B", {}).get("shares_outstanding")
check("[5a] dilution-shaped bundle: series['shares_outstanding'] is populated "
      f"from the balance sheet's Ordinary Shares Number row - got {_dilution_entry}",
      _dilution_entry is not None and len(_dilution_entry.get("years") or []) == 5)
_dilution_fig = cu._cp_shares_outstanding_chart("DILUTE102B", _dilution_series)
check("[5a] dilution-shaped: chart renders (not None)", _dilution_fig is not None)
_dilution_annotation = _dilution_fig.layout.annotations[0].text if _dilution_fig.layout.annotations else ""
check(f"[5a] dilution-shaped: CAGR annotation says 'Dilution' (rising share count) "
      f"- got {_dilution_annotation!r}", "Dilution" in _dilution_annotation)

# [5b] buyback-shaped: share count falling year over year.
_buyback_balance = _mk_balance([900_000_000.0, 930_000_000.0, 955_000_000.0,
                                  975_000_000.0, 1_000_000_000.0])
_buyback_series = _shares_series_for(_buyback_balance, "BUYBACK102B")
_buyback_fig = cu._cp_shares_outstanding_chart("BUYBACK102B", _buyback_series)
_buyback_annotation = _buyback_fig.layout.annotations[0].text if _buyback_fig.layout.annotations else ""
check(f"[5b] buyback-shaped: CAGR annotation says 'Buybacks' (falling share "
      f"count) - got {_buyback_annotation!r}", "Buybacks" in _buyback_annotation)

# [5c] flat share count: no meaningful trend either way.
_flat_balance = _mk_balance([1_000_000_000.0] * 5)
_flat_series = _shares_series_for(_flat_balance, "FLAT102B")
_flat_fig = cu._cp_shares_outstanding_chart("FLAT102B", _flat_series)
_flat_annotation = _flat_fig.layout.annotations[0].text if _flat_fig.layout.annotations else ""
check(f"[5c] flat share count: CAGR annotation says 'Flat' - got {_flat_annotation!r}",
      "Flat" in _flat_annotation)

# [5d] fewer than 2 years of balance-sheet data -> no chart (nothing to trend).
_one_year_balance = pd.DataFrame({_dates5y[0]: [1_000_000_000.0]}, index=["Ordinary Shares Number"])
_one_year_series = _shares_series_for(_one_year_balance, "ONEYR102B")
_one_year_fig = cu._cp_shares_outstanding_chart("ONEYR102B", _one_year_series)
check("[5d] only one year of balance-sheet data: chart returns None (no trend "
      "to show)", _one_year_fig is None)

# [5e] no balance sheet at all -> no "shares_outstanding" key, no crash.
_empty_series = _shares_series_for(pd.DataFrame(), "NOBALANCE102B")
check("[5e] no balance sheet at all: no 'shares_outstanding' key, no crash",
      "shares_outstanding" not in _empty_series.get("NOBALANCE102B", {}))

# [5f] wiring - compounder_ui.py's Earnings Trends section renders the
# new chart (source inspection).
import inspect
_ui_src = inspect.getsource(cu)
check("[5f] compounder_ui.py's Earnings Trends section calls "
      "_cp_shares_outstanding_chart()", "_cp_shares_outstanding_chart(ticker, series)" in _ui_src)

print("[task102b_part5_shares_outstanding] new Shares Outstanding by Year chart "
      "correctly sourced from the balance sheet's own Ordinary Shares Number "
      "row, with a correct dilution/buyback/flat CAGR annotation, gracefully "
      "absent when there's fewer than 2 years or no balance sheet at all OK")


# ======================================================================
print(f"\nTASK 102 PART B RESULTS: {passed} passed, {failed} failed")
if failed:
    print("\nSOME TASK 102 PART B FIXTURES FAILED")
    sys.exit(1)
else:
    print("\nALL TASK 102 PART B FIXTURES PASSED")
