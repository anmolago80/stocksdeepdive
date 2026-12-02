"""
TASK 87 (Director-directed, 2 Dec 2026) - Risk vs reward ranked table:
sortable, add Value Score and Research Score.

Display-only on top of TASK 85/86. No new Claude API calls; no change
to scoring, selection, rubric, formulas, RISK_REWARD_WEIGHTS, filters,
sliders, chart or gate. TASK 87 replaces top100_render._risk_reward_
table_html() (an HTML table capped at the top 20 + a "rest" expander)
with ONE st.dataframe (top100_render._risk_reward_dataframe() +
_risk_reward_column_config()) holding every plotted row, sortable by
clicking any column header (Streamlit's own native st.dataframe
behaviour - not re-tested here, since it is Streamlit's mechanism, not
this codebase's).

Covers:
  1. The dataframe holds EVERY plotted row, not just the top 20.
  2. Column set with and without a logged-in user (Tag column).
  3. Value Score/Research Score values match the source pool rows.
  4. Numeric dtypes for every number column (so a header-click sort is
     numeric, never lexicographic), even with some rows missing a
     score.
  5. Default row order = above-by descending; a missing Value/
     Research Score is blank (NaN), never 0.
  6. Market/sector filters still narrow the table end to end.
  7. Zero Anthropic calls.
  8. EN/ES column labels, including the one genuinely new key (Rank).

Run: python3 tests/test_director_task87_sortable_table.py
"""
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TESTVOL = tempfile.mkdtemp(prefix="task87_test_")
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


import pandas as pd

import i18n
import top100_engine as te
import top100_render as tr

if os.path.exists(te.top100_store.DB_PATH):
    os.remove(te.top100_store.DB_PATH)


def _mk_score(**dims_1to5):
    dims = {k: {"score": v} for k, v in dims_1to5.items()}
    return {"dims": dims, "inversion_severity": None, "not_rated": False, "current_headwind": None}


_SCORE_MED = _mk_score(balance_sheet_fixed_charges=3, competitive_position=3,
                        customer_concentration=3, pricing_power=3,
                        accounting_quality=3, regulatory_legal=3)  # risk = 50


def _mk_row(ticker, price=10.0, iv=15.0, value_score=70.0, composite=55.0,
            score_row=None, sector="Technology"):
    return {
        "ticker": ticker, "company_name": f"{ticker} Co",
        "price": price, "intrinsic_value": iv, "currency": "USD",
        "composite": composite, "value_score": value_score,
        "score_row": score_row or _SCORE_MED, "sector": sector,
    }


# ======================================================================
# PART 1 (item 1): the dataframe holds EVERY plotted row, not just 20.
# ======================================================================
_many_rows = [_mk_row(f"T{i}", value_score=float(i), composite=float(100 - i)) for i in range(30)]
_result_many = te.risk_reward_points(_many_rows, slope=1.0, floor=0.0)
check("[1-sanity] fixture produces 30 plotted points (one per row, all scored/priced)",
      len(_result_many["plotted"]) == 30)
_ranked_many = sorted(_result_many["plotted"], key=lambda p: p["above_by"], reverse=True)
_df_many = tr._risk_reward_dataframe(_ranked_many, "en")
check("[1a] the dataframe holds all 30 plotted rows, not capped at 20",
      len(_df_many) == 30)


# ======================================================================
# PART 2 (item 2): column set, with and without a logged-in user.
# ======================================================================
_df_no_login = tr._risk_reward_dataframe(_ranked_many, "en", show_tag=False)
check("[2a] logged-out: no 'tag' column at all", "tag" not in _df_no_login.columns)
_expected_cols = {"rank", "ticker", "company_name", "value_score", "composite",
                   "risk", "upside_pct", "hurdle", "above_by"}
check("[2b] logged-out column set matches exactly (no Tag)",
      set(_df_no_login.columns) == _expected_cols)

_df_login = tr._risk_reward_dataframe(_ranked_many, "en", show_tag=True,
                                       holdings_set={"T0"}, watchlist_set={"T1"})
check("[2c] logged-in: 'tag' column is present", "tag" in _df_login.columns)
check("[2d] logged-in column set = logged-out set + Tag",
      set(_df_login.columns) == _expected_cols | {"tag"})
check("[2e] T0 (a holding) reads 'Holding' in the Tag column",
      _df_login[_df_login["ticker"] == "T0"].iloc[0]["tag"] == "Holding")
check("[2f] T1 (a watchlist ticker) reads 'Watchlist' in the Tag column",
      _df_login[_df_login["ticker"] == "T1"].iloc[0]["tag"] == "Watchlist")
check("[2g] a ticker in neither set gets an empty tag, not missing/NaN",
      _df_login[_df_login["ticker"] == "T2"].iloc[0]["tag"] == "")

_cfg_no_tag = tr._risk_reward_column_config("en", show_tag=False)
check("[2h] column_config (logged-out) has no 'tag' entry", "tag" not in _cfg_no_tag)
_cfg_tag = tr._risk_reward_column_config("en", show_tag=True)
check("[2i] column_config (logged-in) has a 'tag' entry", "tag" in _cfg_tag)
check("[2j] every other column_config key is unchanged by show_tag",
      set(_cfg_no_tag.keys()) == set(_cfg_tag.keys()) - {"tag"})


# ======================================================================
# PART 3 (item 2): Value Score/Research Score values match the source
# pool rows, both on the engine's own point dicts and on the frame.
# ======================================================================
for _i in (0, 7, 29):
    _row_match = next(r for r in _many_rows if r["ticker"] == f"T{_i}")
    _pt_match = next(p for p in _ranked_many if p["ticker"] == f"T{_i}")
    check(f"[3a-{_i}] risk_reward_points()'s own point carries the source row's value_score/"
          f"composite unchanged for T{_i}",
          _pt_match["value_score"] == _row_match["value_score"]
          and _pt_match["composite"] == _row_match["composite"])
for _i in (0, 7, 29):
    _row_match = next(r for r in _many_rows if r["ticker"] == f"T{_i}")
    _df_row = _df_many[_df_many["ticker"] == f"T{_i}"].iloc[0]
    check(f"[3b-{_i}] the dataframe's Value Score/Research Score for T{_i} match the source row",
          _df_row["value_score"] == _row_match["value_score"]
          and _df_row["composite"] == _row_match["composite"])


# ======================================================================
# PART 4 (item 3): numeric dtypes for every number column, including
# when some rows are missing a score (never falls back to an object
# dtype that would make Streamlit's native sort lexicographic).
# ======================================================================
_numeric_cols = ("rank", "value_score", "composite", "risk", "upside_pct", "hurdle", "above_by")
check("[4a] every number column has a numeric dtype on the full (no gaps) fixture",
      all(pd.api.types.is_numeric_dtype(_df_many[c]) for c in _numeric_cols))

_rows_with_gap = [
    _mk_row("HASBOTH", value_score=80.0, composite=60.0),
    _mk_row("NOVALUE", value_score=None, composite=60.0),
    _mk_row("NORESEARCH", value_score=80.0, composite=None),
    _mk_row("NEITHER", value_score=None, composite=None),
]
_result_gap = te.risk_reward_points(_rows_with_gap, slope=1.0, floor=0.0)
check("[4-sanity] all 4 gap-fixture rows are plotted (missing value_score/composite is never "
      "itself an exclusion reason)", len(_result_gap["plotted"]) == 4)
_ranked_gap = sorted(_result_gap["plotted"], key=lambda p: p["above_by"], reverse=True)
_df_gap = tr._risk_reward_dataframe(_ranked_gap, "en")
check("[4b] value_score/composite stay a numeric dtype even with some rows missing a score "
      "(NaN, not an object/mixed column)",
      all(pd.api.types.is_numeric_dtype(_df_gap[c]) for c in ("value_score", "composite")))


# ======================================================================
# PART 5 (items 3-4): default order = above-by descending; a missing
# Value/Research Score is blank (NaN), never 0.
# ======================================================================
check("[5a] the ranked list itself (the caller's own order, unchanged by TASK 87) is sorted "
      "by above_by descending",
      all(_ranked_gap[i]["above_by"] >= _ranked_gap[i + 1]["above_by"]
          for i in range(len(_ranked_gap) - 1)))
check("[5b] the dataframe's row order matches that same above-by-descending order",
      list(_df_gap["ticker"]) == [p["ticker"] for p in _ranked_gap])
check("[5c] rank is 1..N in that fixed order", list(_df_gap["rank"]) == list(range(1, len(_ranked_gap) + 1)))

_novalue_row = _df_gap[_df_gap["ticker"] == "NOVALUE"].iloc[0]
check("[5d] NOVALUE's missing Value Score is blank (NaN), never 0",
      pd.isna(_novalue_row["value_score"]))
_noresearch_row = _df_gap[_df_gap["ticker"] == "NORESEARCH"].iloc[0]
check("[5e] NORESEARCH's missing Research Score is blank (NaN), never 0",
      pd.isna(_noresearch_row["composite"]))
_neither_row = _df_gap[_df_gap["ticker"] == "NEITHER"].iloc[0]
check("[5f] NEITHER's both scores are blank",
      pd.isna(_neither_row["value_score"]) and pd.isna(_neither_row["composite"]))
_hasboth_row = _df_gap[_df_gap["ticker"] == "HASBOTH"].iloc[0]
check("[5g] HASBOTH keeps its own real, non-blank scores",
      _hasboth_row["value_score"] == 80.0 and _hasboth_row["composite"] == 60.0)


# ======================================================================
# PART 6 (unchanged TASK 86 behaviour): market/sector filters still
# narrow the table end to end, through a real _render_risk_reward_tab()
# call with Streamlit mocked out.
# ======================================================================
_us_row = _mk_row("USROW", sector="Technology")
_au_row = _mk_row("AUROW.AX", sector="Health Care")
_filter_enriched = [_us_row, _au_row]
_captured_dataframes = []
with mock.patch.object(tr, "st") as _fake_st:
    _fake_st.slider.return_value = 1.0
    _fake_st.columns.side_effect = lambda n: tuple(mock.MagicMock() for _ in range(n))
    _fake_st.multiselect.side_effect = (
        lambda label, options=None, default=None, **kw:
        ["USA"] if "Market" in label or "Mercado" in label else default
    )
    _fake_st.checkbox.side_effect = lambda label, value=False, **kw: value
    _fake_st.dataframe.side_effect = lambda df, **kw: _captured_dataframes.append(df)
    with mock.patch.object(tr.compounder_ui, "sdd_plotly_chart"):
        tr._render_risk_reward_tab(_filter_enriched, "en")
check("[6a] the table's dataframe was passed to st.dataframe exactly once", len(_captured_dataframes) == 1)
check("[6b] with the market filter narrowed to USA only, the table holds just USROW - "
      "AUROW.AX (Australia) is excluded by the filter",
      list(_captured_dataframes[0]["ticker"]) == ["USROW"])


# ======================================================================
# PART 7 (item 8 of the task's own test list): zero Anthropic calls.
# ======================================================================
import anthropic

with mock.patch.object(anthropic, "Anthropic") as _mock_anthropic:
    _ = te.risk_reward_points(_many_rows, slope=1.0, floor=20.0)
    _ = tr._risk_reward_dataframe(_ranked_many, "en", show_tag=True,
                                   holdings_set={"T0"}, watchlist_set={"T1"})
    _ = tr._risk_reward_column_config("en", show_tag=True)
    with mock.patch.object(tr, "st") as _fake_st7:
        _fake_st7.slider.return_value = 1.0
        _fake_st7.columns.side_effect = lambda n: tuple(mock.MagicMock() for _ in range(n))
        _fake_st7.multiselect.side_effect = lambda label, options=None, default=None, **kw: default
        _fake_st7.checkbox.side_effect = lambda label, value=False, **kw: value
        with mock.patch.object(tr.compounder_ui, "sdd_plotly_chart"):
            tr._render_risk_reward_tab(_many_rows, "en")
check("[7a] anthropic.Anthropic was never constructed across the full TASK 87 code path",
      _mock_anthropic.call_count == 0)
check("[7b] ...and never called at all", _mock_anthropic.return_value.messages.create.call_count == 0)


# ======================================================================
# PART 8 (EN/ES column labels, including the one genuinely new key).
# ======================================================================
for _lang, _rank_text in [("en", "Rank"), ("es", "Puesto")]:
    check(f"[8a-{_lang}] the new Rank column label resolves to the expected text",
          tr._t("risk_reward_col_rank", _lang) == _rank_text)
    check(f"[8b-{_lang}] every other column label (all reused from TASK 85/86) is real, "
          "non-empty text",
          all(len(tr._t(k, _lang)) > 1 for k in
              ("col_ticker", "col_company", "col_value_score", "col_research_score",
               "risk_reward_x_axis_short", "risk_reward_col_upside",
               "risk_reward_col_hurdle", "risk_reward_col_above_by",
               "risk_reward_col_membership")))
check("[8c] EN and ES Rank labels differ", tr._t("risk_reward_col_rank", "en") != tr._t("risk_reward_col_rank", "es"))


print(f"\nTASK 87 RESULTS: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
print("\nALL TASK 87 (RISK VS REWARD SORTABLE TABLE) FIXTURES PASSED")
