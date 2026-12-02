"""
TASK 86 (Director-directed, 1 Dec 2026) - Risk vs reward tab: hurdle
floor, ranked table, jitter, holdings, headwind, filters, ticker
labels.

All display-only on the TASK 85 tab. No new Claude API calls; no
change to scoring, selection, rubric, cache keys, RISK_REWARD_WEIGHTS
or the risk/upside formulas.

Covers:
  1. Hurdle = floor + slope x risk (top100_engine.risk_reward_points()'s
     new `floor` param) at floor 0/20/40 and slope 0.5/1/2.
  2. The ranked table (top100_render._risk_reward_dataframe(), TASK 87
     replaced the HTML table with an st.dataframe) - order by above-by
     descending, exact column values on a fixture.
  3. Jitter (_risk_reward_jitter()) - deterministic, within +/-1.5,
     hover/table still show the real "risk" field.
  4. Holdings/watchlist membership + marker/tag for a logged-in
     fixture user, none for logged-out - both as pure functions and
     end to end via Streamlit's own AppTest harness.
  5. Headwind hover line shown only when score_row carries one.
  6. Market + sector filters applied to chart/tiles/table.
  7. Ticker labels: default = top 20 by above-by + holdings/watchlist;
     "Show all tickers" on = every plotted dot.
  8. Zero Anthropic calls.
  9. EN + ES labels.

Run: python3 tests/test_director_task86_risk_reward_enhancements.py
"""
import inspect
import os
import sys
import tempfile
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task86_test_")
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = TESTVOL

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


import i18n
import portfolio_store
import top100_engine as te
import top100_render as tr
import watchlist_store

if os.path.exists(te.top100_store.DB_PATH):
    os.remove(te.top100_store.DB_PATH)


def _mk_score(not_rated=False, current_headwind=None, **dims_1to5):
    severity = dims_1to5.pop("inversion_severity", "__unset__")
    dims = {k: {"score": v} for k, v in dims_1to5.items()}
    return {
        "dims": dims,
        "inversion_severity": None if severity == "__unset__" else severity,
        "not_rated": not_rated,
        "current_headwind": current_headwind,
    }


def _mk_row(ticker, price=10.0, iv=15.0, score_row="__unset__", composite=50.0,
            company_name=None, currency="USD", sector="Technology"):
    if score_row == "__unset__":
        score_row = _mk_score(balance_sheet_fixed_charges=4, competitive_position=4,
                               customer_concentration=4, pricing_power=4,
                               accounting_quality=4, regulatory_legal=4)
    return {
        "ticker": ticker, "company_name": company_name or f"{ticker} Co",
        "price": price, "intrinsic_value": iv, "currency": currency,
        "composite": composite, "score_row": score_row, "sector": sector,
    }


# ======================================================================
# PART 1 (item 1): hurdle = floor + slope x risk, at floor 0/20/40 and
# slope 0.5/1/2 - 9 combinations on one fixed risk/upside fixture.
# ======================================================================
_score_r40 = _mk_score(balance_sheet_fixed_charges=3, competitive_position=3,
                        customer_concentration=3, pricing_power=3,
                        accounting_quality=3, regulatory_legal=3)  # risk = 50
_fixed_row = _mk_row("FIXEDCO", price=10.0, iv=13.0, score_row=_score_r40)  # upside 30%
check("[1-sanity] FIXEDCO's own risk is exactly 50.0 (hand-built fixture)",
      te.business_risk(_score_r40) == 50.0)

for _floor, _slope, _expected_hurdle in [
    (0, 0.5, 25.0), (0, 1.0, 50.0), (0, 2.0, 100.0),
    (20, 0.5, 45.0), (20, 1.0, 70.0), (20, 2.0, 120.0),
    (40, 0.5, 65.0), (40, 1.0, 90.0), (40, 2.0, 140.0),
]:
    _r = te.risk_reward_points([_fixed_row], slope=_slope, floor=float(_floor))
    _p = _r["plotted"][0]
    check(f"[1] floor={_floor} slope={_slope}: hurdle = floor + slope*50 = {_expected_hurdle}",
          _p["hurdle"] == _expected_hurdle)
    check(f"[1] floor={_floor} slope={_slope}: above_by = upside(30) - hurdle",
          abs(_p["above_by"] - (30.0 - _expected_hurdle)) < 1e-6)
    check(f"[1] floor={_floor} slope={_slope}: above_line matches above_by >= 0",
          _p["above_line"] == (30.0 - _expected_hurdle >= 0))

check("[1b] floor=0.0 (TASK 85's own default) reproduces the exact pre-TASK-86 hurdle=slope*risk",
      te.risk_reward_points([_fixed_row], slope=1.0, floor=0.0)["plotted"][0]["hurdle"] == 50.0)


# ======================================================================
# PART 2 (item 2, TASK 87): the ranked table - now a pandas DataFrame
# (st.dataframe), order + exact column values + numeric dtypes.
# ======================================================================
import pandas as pd

_points_for_table = [
    {"ticker": "HIGH", "company_name": "High Co", "risk": 20.0, "upside_pct": 60.0,
     "hurdle": 20.0, "above_by": 40.0, "above_line": True, "value_score": 90.0, "composite": 70.0},
    {"ticker": "LOW", "company_name": "Low Co", "risk": 80.0, "upside_pct": 10.0,
     "hurdle": 80.0, "above_by": -70.0, "above_line": False, "value_score": 40.0, "composite": 30.0},
    {"ticker": "MID", "company_name": "Mid Co", "risk": 50.0, "upside_pct": 55.0,
     "hurdle": 50.0, "above_by": 5.0, "above_line": True, "value_score": None, "composite": 55.0},
]
_ranked = sorted(_points_for_table, key=lambda p: p["above_by"], reverse=True)
check("[2a] ranked order is HIGH, MID, LOW (above-by descending: 40, 5, -70)",
      [p["ticker"] for p in _ranked] == ["HIGH", "MID", "LOW"])
_table_df = tr._risk_reward_dataframe(_ranked, "en")
check("[2b] the dataframe holds exactly one row per plotted point (3)", len(_table_df) == 3)
check("[2c] default row order matches the caller's own above-by-descending order",
      list(_table_df["ticker"]) == ["HIGH", "MID", "LOW"])
check("[2d] rank is a fixed 1/2/3 position (TASK 87 - never renumbered by a later re-sort)",
      list(_table_df["rank"]) == [1, 2, 3])
_high_row = _table_df.iloc[0]
check("[2e] HIGH's exact risk (20.0), upside (60.0), hurdle (20.0), above-by (40.0)",
      _high_row["risk"] == 20.0 and _high_row["upside_pct"] == 60.0
      and _high_row["hurdle"] == 20.0 and _high_row["above_by"] == 40.0)
check("[2f] LOW's exact negative above-by (-70.0)", _table_df.iloc[2]["above_by"] == -70.0)
check("[2g] HIGH's Value Score (90.0) and Research Score/composite (70.0) match the source point",
      _high_row["value_score"] == 90.0 and _high_row["composite"] == 70.0)
check("[2h] MID's missing value_score shows blank (NaN), never 0",
      pd.isna(_table_df.iloc[1]["value_score"]))
check("[2i] every numeric column has a numeric dtype (so Streamlit's native sort is numeric)",
      all(pd.api.types.is_numeric_dtype(_table_df[c])
          for c in ("rank", "risk", "upside_pct", "hurdle", "above_by", "value_score", "composite")))
check("[2j] with show_tag=False (default), no 'tag' column is present at all",
      "tag" not in _table_df.columns)
_cfg_no_tag = tr._risk_reward_column_config("en")
check("[2k] column_config has no 'tag' entry when show_tag is False", "tag" not in _cfg_no_tag)
_cfg_tag = tr._risk_reward_column_config("en", show_tag=True)
check("[2l] column_config includes a 'tag' entry when show_tag is True", "tag" in _cfg_tag)


# ======================================================================
# PART 3 (item 3): jitter - deterministic, within +/-1.5, hover/table
# use the real "risk" field (never the jittered chart position).
# ======================================================================
_j1 = tr._risk_reward_jitter("AAPL")
_j2 = tr._risk_reward_jitter("AAPL")
check("[3a] jitter is deterministic across calls for the same ticker (same rerun, same position)",
      _j1 == _j2)
check("[3b] jitter stays within [-1.5, 1.5]", -1.5 <= _j1 <= 1.5)
_jitters = {t: tr._risk_reward_jitter(t) for t in ("AAPL", "MSFT", "GOOG", "AMZN", "META")}
check("[3c] different tickers get different jitter values (not a constant offset)",
      len(set(_jitters.values())) > 1)
check("[3d] every one of 5 different tickers' jitter stays within +/-1.5",
      all(-1.5 <= v <= 1.5 for v in _jitters.values()))

_point_for_jitter = {"ticker": "AAPL", "company_name": "Apple", "risk": 42.0, "upside_pct": 50.0,
                     "upside_pct_capped": 50.0, "capped": False, "price": 10.0, "intrinsic_value": 15.0,
                     "currency": "USD", "composite": 60.0, "above_line": True,
                     "dims": {k: 4 for k in te.RISK_REWARD_WEIGHTS}}
_jitter_fig = tr._risk_reward_figure([_point_for_jitter], 0.0, 1.0, "en")
_jitter_trace = next(t for t in _jitter_fig.data if t.mode == "markers+text")
check("[3e] the chart's own x-position is risk + jitter, NOT the bare risk (42.0)",
      _jitter_trace.x[0] != 42.0 and abs(_jitter_trace.x[0] - 42.0) <= 1.5)
check("[3f] the hover text still shows the real, un-jittered risk (42.0)",
      "42.0" in _jitter_trace.hovertext[0])
_table_for_jitter = tr._risk_reward_dataframe(
    [dict(_point_for_jitter, hurdle=42.0, above_by=8.0)], "en")
check("[3g] the ranked table also shows the real, un-jittered risk (42.0), never a jittered one",
      _table_for_jitter.iloc[0]["risk"] == 42.0)


# ======================================================================
# PART 4 (item 4): holdings/watchlist - pure-function membership +
# marker/tag, for a logged-in fixture user, none for logged-out; then
# end to end via AppTest.
# ======================================================================
HOLDER_EMAIL = "rr-holder@example.com"
portfolio_store.add_holding(HOLDER_EMAIL, "Main", "AAPL", name="Apple")
watchlist_store.add(HOLDER_EMAIL, "MSFT")

_holdings, _watchlist = tr._risk_reward_membership(HOLDER_EMAIL)
check("[4a] AAPL (a real added holding) is in the holdings set", "AAPL" in _holdings)
check("[4b] MSFT (a real added watchlist ticker) is in the watchlist set", "MSFT" in _watchlist)
check("[4c] a logged-out viewer (no email) gets two empty sets",
      tr._risk_reward_membership(None) == (set(), set()))
check("[4d] _risk_reward_membership_text names AAPL as a holding",
      tr._risk_reward_membership_text("AAPL", _holdings, _watchlist, "en") == "Holding")
check("[4e] _risk_reward_membership_text names MSFT as a watchlist ticker",
      tr._risk_reward_membership_text("MSFT", _holdings, _watchlist, "en") == "Watchlist")
check("[4f] a ticker in neither set gets an empty tag",
      tr._risk_reward_membership_text("GOOG", _holdings, _watchlist, "en") == "")

_holding_point = dict(_point_for_jitter, ticker="AAPL", hurdle=42.0, above_by=8.0)
_below_point = dict(_point_for_jitter, ticker="MSFT", above_line=False, hurdle=60.0, above_by=-10.0)
_member_fig = tr._risk_reward_figure(
    [_holding_point, _below_point], 0.0, 1.0, "en",
    holdings_set=_holdings, watchlist_set=_watchlist, highlight=True)
_member_trace_names = {t.name for t in _member_fig.data}
check("[4g] with highlight=True, AAPL/MSFT (holding+watchlist) land in the SAME 'My holdings/"
      "watchlist' trace, overriding the ordinary above/below shape", "My holdings/watchlist" in _member_trace_names)
_member_trace = next(t for t in _member_fig.data if t.name == "My holdings/watchlist")
check("[4h] the member trace uses the purple diamond (shape AND colour)",
      _member_trace.marker.symbol == "diamond" and _member_trace.marker.color == "#a78bfa")
check("[4i] both AAPL and MSFT (one above-line, one below) are in that one member trace",
      len(_member_trace.x) == 2)

_no_highlight_fig = tr._risk_reward_figure(
    [_holding_point, _below_point], 0.0, 1.0, "en",
    holdings_set=_holdings, watchlist_set=_watchlist, highlight=False)
check("[4j] with highlight=False, no 'My holdings/watchlist' trace exists at all - "
      "ordinary above/below shape applies even to a real holding",
      "My holdings/watchlist" not in {t.name for t in _no_highlight_fig.data})

_table_with_membership = tr._risk_reward_dataframe(
    [_holding_point], "en", show_tag=True, holdings_set=_holdings, watchlist_set=_watchlist)
check("[4k] the ranked table shows AAPL's 'Holding' tag when show_tag=True",
      _table_with_membership.iloc[0]["tag"] == "Holding")
_table_no_membership = tr._risk_reward_dataframe([_holding_point], "en")
check("[4l] the ranked table has NO tag column at all when show_tag is False "
      "(logged-out convention)", "tag" not in _table_no_membership.columns)


# ======================================================================
# PART 5 (item 5) - SUPERSEDED by TASK 88 (2 Dec 2026, owner feedback:
# hover box too big): the headwind hover line this part originally
# tested for was itself REMOVED from the hover by TASK 88 (it stayed
# available via the market/sector row data - never deleted - just no
# longer repeated in the hover). This now checks the opposite of what
# it originally did: a current_headwind on the point never appears in
# the hover text at all, regardless of language, even though
# _risk_reward_hover_text() itself still accepts (and ignores) that
# field on the point dict.
# ======================================================================
_point_with_headwind = dict(_point_for_jitter, current_headwind="Rising input costs")
for _lang in ("en", "es"):
    _hover_with = tr._risk_reward_hover_text(_point_with_headwind, _lang)
    check(f"[5a-{_lang}] TASK 88: a current_headwind on the point never appears in the hover "
          "text (removed to shrink the box)", "Rising input costs" not in _hover_with)
    _t_headwind = i18n.t("top100.risk_reward_headwind_label", _lang)
    check(f"[5b-{_lang}] TASK 88: the Headwind label itself never appears in the hover either",
          _t_headwind not in _hover_with)


# ======================================================================
# PART 6 (item 6): market + sector filters.
# ======================================================================
check("[6a] market grouping: AAPL -> USA, CSL.AX -> Australia, SAP.DE -> Europe, RY.TO -> Canada",
      tr._risk_reward_market_group("AAPL") == "USA"
      and tr._risk_reward_market_group("CSL.AX") == "Australia"
      and tr._risk_reward_market_group("SAP.DE") == "Europe"
      and tr._risk_reward_market_group("RY.TO") == "Canada")

_filter_by_ticker = {
    "USCO": {"ticker": "USCO", "sector": "Technology"},
    "AUCO": {"ticker": "AUCO", "sector": "Health Care"},
    "EUCO": {"ticker": "EUCO", "sector": "Technology"},
}
_filter_rows = [
    {"ticker": "USCO"}, {"ticker": "AUCO.AX"}, {"ticker": "EUCO.DE"},
]
_by_ticker_for_filter = {
    "USCO": {"sector": "Technology"}, "AUCO.AX": {"sector": "Health Care"},
    "EUCO.DE": {"sector": "Technology"},
}
check("[6b] USCO passes a USA+Technology filter", tr._risk_reward_passes_filters(
    "USCO", _by_ticker_for_filter, {"USA"}, {"Technology"}))
check("[6c] USCO fails an Australia-only market filter", not tr._risk_reward_passes_filters(
    "USCO", _by_ticker_for_filter, {"Australia"}, {"Technology"}))
check("[6d] AUCO.AX fails a Technology-only sector filter (its sector is Health Care)",
      not tr._risk_reward_passes_filters("AUCO.AX", _by_ticker_for_filter, {"Australia"}, {"Technology"}))
check("[6e] a ticker with no sector on file always passes the sector half of the filter",
      tr._risk_reward_passes_filters("NOSECTOR", {"NOSECTOR": {"sector": None}}, {"USA"}, {"Technology"}))

# End to end: filters applied inside a real render pass (mocked
# Streamlit) change the plotted/tile/table set exactly as expected.
_us_row = _mk_row("USFILT", sector="Technology")
_au_row = _mk_row("AUFILT.AX", sector="Health Care")
_filter_enriched = [_us_row, _au_row]
_captured_metrics = []
with mock.patch.object(tr, "st") as _fake_st_filter:
    _fake_st_filter.slider.return_value = 1.0
    _fake_st_filter.columns.side_effect = lambda n: tuple(mock.MagicMock() for _ in range(n))
    _fake_st_filter.multiselect.side_effect = (
        lambda label, options=None, default=None, **kw:
        ["USA"] if "Market" in label or "Mercado" in label else default
    )
    _fake_st_filter.checkbox.side_effect = lambda label, value=False, **kw: value

    def _capture_metric(label, value, **kw):
        _captured_metrics.append((label, value))

    _fake_st_filter.columns.side_effect = lambda n: tuple(
        mock.MagicMock(**{"metric.side_effect": _capture_metric}) for _ in range(n))
    with mock.patch.object(tr.compounder_ui, "sdd_plotly_chart"):
        tr._render_risk_reward_tab(_filter_enriched, "en")
_above_tile = next((v for lbl, v in _captured_metrics if lbl == "Above the line"), None)
check("[6f] with the market filter narrowed to USA only, the 'above the line' tile reflects "
      "just USFILT (1), excluding AUFILT.AX", _above_tile == 1)


# ======================================================================
# PART 7 (item 7): ticker labels - default top 20 + holdings/watchlist;
# 'Show all tickers' labels every plotted dot.
# ======================================================================
_many_points = [
    dict(_point_for_jitter, ticker=f"T{i}", above_by=float(30 - i), hurdle=50.0 - float(30 - i))
    for i in range(25)
]
_ranked_many = sorted(_many_points, key=lambda p: p["above_by"], reverse=True)
_default_labels = {p["ticker"] for p in _ranked_many[:20]}
check("[7a] by construction, the top-20-by-above-by set has exactly 20 tickers",
      len(_default_labels) == 20)

_fig_default_labels = tr._risk_reward_figure(_many_points, 0.0, 1.0, "en", labeled_tickers=_default_labels)
_all_texts_default = [t for trace in _fig_default_labels.data for t in (trace.text or ())]
_nonempty_default = {t for t in _all_texts_default if t}
check("[7b] with the default label set, exactly 20 dots carry a visible on-chart ticker label",
      len(_nonempty_default) == 20 and _nonempty_default == _default_labels)

_fig_show_all = tr._risk_reward_figure(
    _many_points, 0.0, 1.0, "en", labeled_tickers={p["ticker"] for p in _many_points})
_all_texts_all = [t for trace in _fig_show_all.data for t in (trace.text or ())]
_nonempty_all = {t for t in _all_texts_all if t}
check("[7c] with 'Show all tickers' (every plotted ticker in labeled_tickers), all 25 dots carry a label",
      len(_nonempty_all) == 25)

# End-to-end label-set computation inside _render_risk_reward_tab()
# itself (not just the figure builder) - a holding outside the top 20
# still gets labelled by default; "Show all tickers" overrides to all.
_extra_holder_row = _mk_row("HOLDLOWRANK", price=10.0, iv=10.5,
                             score_row=_mk_score(balance_sheet_fixed_charges=1, competitive_position=1,
                                                  customer_concentration=1, pricing_power=1,
                                                  accounting_quality=1, regulatory_legal=1))
_many_rows = [_mk_row(f"ROW{i}", price=10.0, iv=10.0 + (30 - i) / 10.0) for i in range(25)]
_label_enriched = _many_rows + [_extra_holder_row]
with mock.patch.object(tr, "_risk_reward_current_user_email", return_value=HOLDER_EMAIL), \
     mock.patch.object(portfolio_store, "get_holdings_all",
                        return_value=[{"ticker": "HOLDLOWRANK"}]), \
     mock.patch.object(watchlist_store, "get_watchlist", return_value=[]):
    with mock.patch.object(tr, "st") as _fake_st_labels:
        _fake_st_labels.slider.return_value = 1.0
        _fake_st_labels.columns.side_effect = lambda n: tuple(mock.MagicMock() for _ in range(n))
        _all_sectors_opts = sorted({r.get("sector") for r in _label_enriched if r.get("sector")})
        _all_markets_opts = sorted({tr._risk_reward_market_group(r["ticker"]) for r in _label_enriched})
        _fake_st_labels.multiselect.side_effect = (
            lambda label, options=None, default=None, **kw: default)
        _fake_st_labels.checkbox.side_effect = lambda label, value=False, **kw: value
        _captured_figs = []
        with mock.patch.object(tr.compounder_ui, "sdd_plotly_chart",
                                side_effect=lambda fig, **kw: _captured_figs.append(fig)), \
             mock.patch.object(tr, "_risk_reward_figure", side_effect=tr._risk_reward_figure) as _spy_fig:
            tr._render_risk_reward_tab(_label_enriched, "en")
_label_call_kwargs = _spy_fig.call_args.kwargs
check("[7d] HOLDLOWRANK (a real holding, ranked far outside the top 20 by construction) is "
      "still in the computed labeled_tickers set by default",
      "HOLDLOWRANK" in _label_call_kwargs.get("labeled_tickers", set()))
check("[7e] exactly 21 tickers are labeled by default on this 26-row fixture (top 20 + 1 holding "
      "outside the top 20)", len(_label_call_kwargs.get("labeled_tickers", set())) == 21)


# ======================================================================
# PART 8 (item 4, end to end): AppTest - the checkbox/highlighting
# really appears for a logged-in holder and never for a logged-out
# visitor, driving render_top100_page() for real.
# ======================================================================
from streamlit.testing.v1 import AppTest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

te.top100_store.save_pool(
    [{"ticker": "AAPL", "company_name": "Apple", "universe": "S&P 500", "value_score": 80.0,
      "mos_pct": 20.0, "price": 180.0, "intrinsic_value": 210.0, "currency": "USD",
      "psychology": 5.0, "sector": "Technology", "dividend_yield_pct": 0.5}],
    as_of=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
)
_dims_all_scored = {k: {"score": 4, "justification": "j", "source_period": "FY25"} for k in te.DIMENSION_KEYS}
te.top100_store.save_score(
    ticker="AAPL", quarter="RP2026-09-30-AAPL", model=te.MODEL_TOP100,
    rubric_version=te.RUBRIC_VERSION, dims=_dims_all_scored, not_rated=False,
    inversion_scenario=None, inversion_severity=None, prompt="{}", raw_response="{}",
)
portfolio_store.add_holding(HOLDER_EMAIL, "Main", "AAPL", name="Apple")


def _run_page_for_task86(email):
    script = f"""
import os, sys
sys.path.insert(0, {REPO_ROOT!r})
os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = {TESTVOL!r}
os.environ["TOP200_RISK_REWARD_LIVE"] = "1"
import top100_render
import paywall_engine as pw
pw.current_user_email = lambda: {email!r}
top100_render.render_top100_page(lang="en")
"""
    at = AppTest.from_string(script)
    at.run(timeout=30)
    assert not at.exception, f"render_top100_page() raised: {at.exception}"
    return at


_at_holder = _run_page_for_task86(HOLDER_EMAIL)
_checkbox_labels_holder = [cb.label for cb in _at_holder.checkbox]
check("[8a] a logged-in holder sees the 'Highlight my holdings and watchlist' checkbox",
      "Highlight my holdings and watchlist" in _checkbox_labels_holder)

_at_logged_out = _run_page_for_task86(None)
_checkbox_labels_out = [cb.label for cb in _at_logged_out.checkbox]
check("[8b] a logged-out visitor never sees that checkbox at all (item 4's own 'no checkbox, "
      "no change' rule)",
      "Highlight my holdings and watchlist" not in _checkbox_labels_out)
check("[8c] a logged-out visitor still sees the 'Show all tickers' checkbox (unrelated to login)",
      "Show all tickers" in _checkbox_labels_out)

os.environ.pop("TOP200_RISK_REWARD_LIVE", None)


# ======================================================================
# PART 9 (item 8): zero Anthropic calls.
# ======================================================================
import anthropic

with mock.patch.object(anthropic, "Anthropic") as _mock_anthropic:
    _ = te.risk_reward_points(_label_enriched, slope=1.0, floor=20.0)
    _ = tr._risk_reward_membership(HOLDER_EMAIL)
    _ = tr._risk_reward_dataframe(_ranked_many[:5], "en")
    with mock.patch.object(tr, "st") as _fake_st9:
        _fake_st9.slider.return_value = 1.0
        _fake_st9.columns.side_effect = lambda n: tuple(mock.MagicMock() for _ in range(n))
        _fake_st9.multiselect.side_effect = lambda label, options=None, default=None, **kw: default
        _fake_st9.checkbox.side_effect = lambda label, value=False, **kw: value
        with mock.patch.object(tr.compounder_ui, "sdd_plotly_chart"), \
             mock.patch.object(tr, "_risk_reward_current_user_email", return_value=HOLDER_EMAIL):
            tr._render_risk_reward_tab(_label_enriched, "en")
check("[9a] anthropic.Anthropic was never constructed across the full TASK 86 code path "
      "(formula, membership, table, full tab render with a logged-in holder)",
      _mock_anthropic.call_count == 0)
check("[9b] ...and never called at all", _mock_anthropic.return_value.messages.create.call_count == 0)


# ======================================================================
# PART 10 (item 9): EN/ES labels.
# ======================================================================
for _lang, _floor_contains, _highlight_contains, _show_all_contains in [
    ("en", "Minimum upside", "Highlight", "Show all"),
    ("es", "Retorno mínimo", "Resaltar", "todos los tickers"),
]:
    check(f"[10a-{_lang}] floor slider label", _floor_contains in tr._t("risk_reward_floor_label", _lang))
    check(f"[10b-{_lang}] highlight checkbox label", _highlight_contains in tr._t("risk_reward_highlight_label", _lang))
    check(f"[10c-{_lang}] show-all-tickers checkbox label",
          _show_all_contains in tr._t("risk_reward_show_all_tickers_label", _lang))
    check(f"[10d-{_lang}] market/sector filter labels are real, non-empty text",
          len(tr._t("risk_reward_market_filter_label", _lang)) > 2
          and len(tr._t("risk_reward_sector_filter_label", _lang)) > 2)
    check(f"[10e-{_lang}] ranked table heading + column labels resolve to real text",
          all(len(tr._t(k, _lang)) > 2 for k in
              ("risk_reward_table_heading", "risk_reward_col_upside",
               "risk_reward_col_hurdle", "risk_reward_col_above_by")))
    check(f"[10f-{_lang}] holding/watchlist tag text differs between the two",
          tr._t("risk_reward_tag_holding", _lang) != tr._t("risk_reward_tag_watchlist", _lang))


print(f"\nTASK 86 RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 86 (RISK VS REWARD ENHANCEMENTS) FIXTURES PASSED")
