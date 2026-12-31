"""
signal_scorecard_render.py

TASK 121D (Director-directed, owner-approved, 30 Dec 2026) - the
Signal scorecard page's own markup: a period selector (1m/3m/6m/1y/2y/
5y/10y) and the 7 breakdown tables, each as a sortable st.dataframe
(same TASK 87 precedent as top100_render's own ranked table), plus one
expander listing every individual position eligible for the chosen
period.

app.py holds only the page function (page_signal_scorecard()) and its
owner-only gate - same "*_render.py owns markup, app.py owns the page
function/gate" split as industries_render.py/temp_setback_render.py.

Never calls yfinance/fundamentals_data - every number here comes from
signal_scorecard_store.py (already-computed, already-saved by the
nightly job) via signal_scorecard_engine.py's own pure math.

SIGNAL_SCORECARD_PUBLIC - unset/false (default): owner-only, same
truthy convention as INDUSTRIES_PUBLIC/COMMODITIES_PUBLIC.
"""
import os
from datetime import datetime

import pandas as pd
import streamlit as st

import signal_scorecard_engine as sse
import signal_scorecard_store as sss


def _truthy(v):
    return (v or "").strip().lower() in ("1", "true", "yes", "on")


SIGNAL_SCORECARD_PUBLIC = _truthy(os.environ.get("SIGNAL_SCORECARD_PUBLIC"))

PERIOD_LABELS = {
    "1m": "1 month", "3m": "3 months", "6m": "6 months", "1y": "1 year",
    "2y": "2 years", "5y": "5 years", "10y": "10 years",
}

_TOO_FEW_MSG = f"Too few positions to judge (fewer than {sse.MIN_POSITIONS_FOR_TABLE})"


def _fmt_pct(v):
    return "-" if v is None else f"{v:+.1f}%"


def _fmt_pct_plain(v):
    return "-" if v is None else f"{v:.1f}%"


def _row_to_display(label, agg):
    return {
        "": label,
        "Companies": agg["companies"],
        "Avg return": _fmt_pct(agg["avg_return_pct"]),
        "vs index": _fmt_pct(agg["vs_index_pct"]),
        "% beat index": _fmt_pct_plain(agg["pct_beat_index"]),
        "Worst": _fmt_pct(agg["worst_pct"]),
        "Volatility": _fmt_pct_plain(agg["volatility_pct"]),
        "% lost >20%": _fmt_pct_plain(agg["pct_lost_20"]),
        "Note": _TOO_FEW_MSG if agg["too_few"] else "",
    }


def build_enriched_positions(period, as_of_date):
    """[{"position", "return_pct", "index_return_pct", "worst_
    drawdown_pct"}, ...] for every position eligible for `period` as
    of `as_of_date` - the single pass every one of the 7 tables below
    is built from. A position not yet period_eligible, or whose own
    price history doesn't cover the period yet, is simply absent -
    never a guessed/partial row."""
    out = []
    for pos in sss.all_positions():
        if not sse.period_eligible(pos["entry_date"], as_of_date, period):
            continue
        prices = sss.price_series(pos["ticker"])
        ret = sse.compute_position_period_return(pos["entry_price"], prices, pos["entry_date"], period)
        if ret is None:
            continue
        idx_prices = sss.index_price_series(pos["entry_market"]) if pos.get("entry_market") else []
        idx_ret = sse.compute_index_period_return(idx_prices, pos["entry_date"], period) if idx_prices else None
        out.append({"position": pos, "return_pct": ret["return_pct"],
                     "index_return_pct": idx_ret, "worst_drawdown_pct": ret["worst_drawdown_pct"]})
    return out


_TABLE_COLUMNS = ["", "Companies", "Avg return", "vs index", "% beat index",
                  "Worst", "Volatility", "% lost >20%", "Note"]


def _fmt_first_results(date_str):
    """"28 Jan 2027" from an ISO "YYYY-MM-DD" string."""
    return datetime.strptime(date_str, "%Y-%m-%d").strftime("%d %b %Y")


def _render_table(title, rows_dict, help_text=None):
    """TASK 133 PART A2 (Director-directed, owner-approved, 31 Dec
    2026) - always renders the table's own heading and columns, even
    with zero rows (an explicit pd.DataFrame(columns=...) so Streamlit
    shows the column headers rather than a blank, schema-less box)."""
    st.markdown(f"#### {title}")
    if help_text:
        st.caption(help_text)
    display_rows = [_row_to_display(label, agg) for label, agg in rows_dict.items()]
    df = pd.DataFrame(display_rows, columns=_TABLE_COLUMNS)
    st.dataframe(df, width='stretch', hide_index=True)


def render_scorecard_page(as_of_date, lang="en"):
    """The page's own body - a period selector then the 7 tables, each
    built from ONE pass over all_positions() for that period
    (build_enriched_positions())."""
    st.markdown("### Signal scorecard")
    st.caption(
        "An independent, buy-and-hold track record: each company is 'bought' once, "
        "on the first night it ever appears in the Top 200, held forever (even after "
        "it drops out). Not shown on cards or in Top 200 tabs - this is a separate "
        "measure of how well the shortlisting itself performs."
    )

    period_keys = list(sse.PERIOD_ORDER)
    period_labels = [PERIOD_LABELS[k] for k in period_keys]
    default_idx = period_keys.index(sse.DEFAULT_PERIOD)
    chosen_label = st.radio("Period", period_labels, index=default_idx, horizontal=True,
                             key="signal_scorecard_period")
    period = period_keys[period_labels.index(chosen_label)]

    enriched = build_enriched_positions(period, as_of_date)
    all_positions = sss.all_positions()
    total_positions = len(all_positions)
    st.caption(f"{len(enriched)} of {total_positions} position(s) are eligible for the "
               f"{PERIOD_LABELS[period]} period as of {as_of_date}.")

    # TASK 133 PART A2 (Director-directed, owner-approved, 31 Dec
    # 2026) - always render all 7 tables (empty or partially filled),
    # never a single "no positions yet" line in their place. When
    # there's at least one position, show the date this period's
    # own tables first become eligible for ANY of them (earliest
    # entry_date + the period length) - a date in the future when
    # no position has held long enough yet, in the past once some do.
    if all_positions:
        earliest_entry = min(p["entry_date"] for p in all_positions)
        first_results = sse.first_results_date(earliest_entry, period)
        st.caption(f"First results: {_fmt_first_results(first_results)}")

    _render_table("1. By how many of the 6 signals agreed at entry",
                  sse.table_by_signal_count_buckets(enriched))
    _render_table("2. Each signal on its own", sse.table_by_individual_signal(enriched))
    _render_table("3. By Top 20 tab at entry (vs that tab's own index)",
                  sse.table_by_top20_tab(enriched))
    _render_table("4. By market at entry (vs that market's own index)",
                  sse.table_by_market(enriched))
    _render_table("5. By entry year", sse.table_by_entry_year(enriched))
    _render_table("6. Still in the Top 200 today vs dropped out",
                  sse.table_by_still_in_top200(enriched))
    _render_table("7. By analyst estimate direction at entry",
                  sse.table_by_estimate_direction(enriched))

    with st.expander("Every position in this period"):
        if not enriched:
            st.caption("No positions are eligible for this period yet.")
        for item in sorted(enriched, key=lambda p: p["position"]["ticker"]):
            pos = item["position"]
            st.write(
                f"**{pos['ticker']}** - entered {pos['entry_date']} at "
                f"{pos['entry_price']:.2f} {pos.get('entry_currency') or ''} "
                f"({pos['signal_count']}/6 signals) - return {_fmt_pct(item['return_pct'])}, "
                f"worst {_fmt_pct(item['worst_drawdown_pct'])}, "
                f"{'still in Top 200' if pos['still_in_top200'] else 'dropped out'}"
            )
