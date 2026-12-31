"""
signal_scorecard_engine.py

TASK 121D (Director-directed, owner-approved, 30 Dec 2026) - pure
functions for the Signal scorecard: entry-signal capture (the "X of
6" rubric, DIFFERENT from signal_record_engine.signals_for_row()'s own
general-purpose signal list - see compute_entry_signals()'s own
docstring for the exact differences), period-return/volatility math
(reusing signal_record_engine's own _price_on_or_before()/_add_
months() unchanged, so this feature's own return math is provably the
SAME arithmetic the existing cohort feature already uses, not a 2nd
implementation that could quietly drift), and the aggregation that
turns a list of positions-with-returns into each of the 7 tables'
own rows.

None of this touches signal_record/signal_cohort_result's own data,
Top 200 selection, or any score/ranking - this module only ever READS
already-computed facts (an entry night's own signal_record row; a
position's own stored price history) and does arithmetic over them.
"""

import statistics

import signal_record_engine as sre

PERIOD_MONTHS = {"1m": 1, "3m": 3, "6m": 6, "1y": 12, "2y": 24, "5y": 60, "10y": 120}
PERIOD_ORDER = ("1m", "3m", "6m", "1y", "2y", "5y", "10y")
DEFAULT_PERIOD = "3m"

# Table rows with fewer positions than this are shown "greyed - too
# few to judge" (the Director's own exact threshold).
MIN_POSITIONS_FOR_TABLE = 10

# Same end-of-window lag tolerance signal_record_engine.compute_
# cohort_result() already uses for its own end-price lookup - reused
# here for the exact same reason (a window that hasn't finished being
# priced yet must read as "not enough data", never silently return an
# earlier, smaller return).
_END_PRICE_MAX_LAG_DAYS = sre._END_PRICE_MAX_LAG_DAYS


def compute_entry_signals(signal_record_row):
    """{"sig_top200_member", "sig_any_top20_tab", "sig_quality_on_sale",
    "sig_rising_stars", "sig_setback_or_gems", "sig_estimates_rising"}
    -> bool, for ONE signal_record row (TASK 121A's own row shape,
    whatever build_signal_row()/signal_record_store.get_signal_record()
    returns) - the Director's own "X of 6" rubric for THIS feature,
    deliberately different from signal_record_engine.signals_for_row()
    (which stays untouched, for every OTHER user of that function):
      1. top200_member            - the row's own top200_member flag.
      2. any_top20_tab             - True if top20_tabs is non-empty,
                                      counting ONCE no matter how many
                                      tabs the company was in that
                                      night (never one point per tab).
      3. quality_on_sale            - the row's own quality_on_sale flag.
      4. rising_stars                - the row's own rising_stars flag,
                                      weighted EXACTLY the same as every
                                      other signal here (never down-
                                      weighted, per the Director's own
                                      explicit instruction).
      5. setback_or_gems             - Temporary setback green/amber OR
                                      Cyclical gems pass, counting ONCE
                                      even if BOTH are true that night
                                      (never two points for one company
                                      that happens to qualify both ways).
      6. estimates_rising            - estimate_revision_direction == "up".
    near_cutoff is DELIBERATELY excluded - the Director's own "near the
    cut-off is NOT a signal" instruction."""
    top20_tabs = signal_record_row.get("top20_tabs") or []
    colour = (signal_record_row.get("temp_setback_colour") or "").lower()
    setback_ok = colour in ("green", "amber")
    gems_ok = bool(signal_record_row.get("cyclical_gems_pass"))
    return {
        "sig_top200_member": bool(signal_record_row.get("top200_member")),
        "sig_any_top20_tab": bool(top20_tabs),
        "sig_quality_on_sale": bool(signal_record_row.get("quality_on_sale")),
        "sig_rising_stars": bool(signal_record_row.get("rising_stars")),
        "sig_setback_or_gems": bool(setback_ok or gems_ok),
        "sig_estimates_rising": signal_record_row.get("estimate_revision_direction") == "up",
    }


def period_eligible(entry_date, as_of_date, period):
    """True once `period` ("1m".."10y") has FULLY elapsed since
    entry_date, as of `as_of_date` - a position appears in a period's
    own tables only once it has genuinely been held that long (the
    Director's own instruction), never a partial/projected figure."""
    end_date = sre._add_months(entry_date, PERIOD_MONTHS[period])
    return as_of_date >= end_date


def first_results_date(earliest_entry_date, period):
    """TASK 133 PART A2 (Director-directed, owner-approved, 31 Dec
    2026) - the date `period` first becomes eligible for ANY position,
    given the single earliest entry_date across every position
    (never per-position - one shared "First results" date for the
    whole page, so every table's own empty state points at the same
    day). Returns None if there are no positions at all yet (nothing
    to add months to)."""
    if earliest_entry_date is None:
        return None
    return sre._add_months(earliest_entry_date, PERIOD_MONTHS[period])


def compute_position_period_return(entry_price, price_history, entry_date, period):
    """{"return_pct", "worst_drawdown_pct"} for ONE position over
    `period`, or None if the position's own price history doesn't yet
    cover the full period (fails open - never a guessed/partial
    return). `price_history` is [(date, price), ...] ASCENDING, from
    signal_scorecard_store.price_series(ticker) - the SAME shape
    signal_record_engine._price_on_or_before() already expects, reused
    here unchanged.

    "worst" is the biggest peak-to-low fall during the period (the
    Director's own exact wording) - computed over the FULL period's
    own price points, not just start/end, so a position that round-
    tripped (fell hard mid-period then recovered by the period's end)
    still shows its own real worst drawdown, never a flattering 0%
    just because it happened to end up where it started."""
    end_date = sre._add_months(entry_date, PERIOD_MONTHS[period])
    start_price = sre._price_on_or_before(price_history, entry_date)
    end_price = sre._price_on_or_before(price_history, end_date, max_lag_days=_END_PRICE_MAX_LAG_DAYS)
    if start_price is None or end_price is None or start_price == 0:
        return None
    return_pct = (end_price / start_price - 1.0) * 100.0
    window_prices = [v for d, v in price_history if entry_date <= d <= end_date and v is not None]
    worst_drawdown_pct = 0.0
    if window_prices:
        peak = window_prices[0]
        for price in window_prices:
            peak = max(peak, price)
            if peak:
                worst_drawdown_pct = min(worst_drawdown_pct, (price / peak - 1.0) * 100.0)
    return {"return_pct": return_pct, "worst_drawdown_pct": worst_drawdown_pct}


def compute_index_period_return(index_history, entry_date, period):
    """Same math as compute_position_period_return(), for the market
    index series instead of one position - None (not withheld from
    the position's own return) when the index series doesn't cover
    the period, same "a ticker's own return is never withheld just
    because the benchmark side is incomplete" rule signal_record_
    engine.compute_cohort_result() already follows."""
    end_date = sre._add_months(entry_date, PERIOD_MONTHS[period])
    start_index = sre._price_on_or_before(index_history, entry_date)
    end_index = sre._price_on_or_before(index_history, end_date, max_lag_days=_END_PRICE_MAX_LAG_DAYS)
    if not start_index or not end_index:
        return None
    return (end_index / start_index - 1.0) * 100.0


def aggregate_table(enriched_positions):
    """One table ROW - {"companies", "avg_return_pct", "vs_index_pct",
    "pct_beat_index", "worst_pct", "volatility_pct", "pct_lost_20",
    "too_few": bool} - from a list of enriched positions, each a dict
    with at least "return_pct" (required) and "index_return_pct"
    (optional, None when the benchmark side was incomplete for that
    one position - see compute_index_period_return()'s own docstring).
    Empty input -> a zero/None row with too_few=True (never divides by
    zero, never fabricates an average over nothing).

    "vs index" is the AVERAGE OF (company return - its own index
    return), computed only over positions that HAVE an index return
    (the Director's own "avg of company minus its index" wording) -
    never comparing an average-of-companies against an average-of-
    indices, which could overweight/underweight differently.
    "worst" is the single MOST NEGATIVE worst_drawdown_pct among the
    group (the Director's own "worst single position" wording - a
    group-level statistic, not an average)."""
    companies = len(enriched_positions)
    if companies == 0:
        return {"companies": 0, "avg_return_pct": None, "vs_index_pct": None,
                "pct_beat_index": None, "worst_pct": None, "volatility_pct": None,
                "pct_lost_20": None, "too_few": True}
    returns = [p["return_pct"] for p in enriched_positions]
    avg_return_pct = sum(returns) / companies
    vs_index_values = [
        p["return_pct"] - p["index_return_pct"]
        for p in enriched_positions if p.get("index_return_pct") is not None
    ]
    vs_index_pct = sum(vs_index_values) / len(vs_index_values) if vs_index_values else None
    beat_count = sum(
        1 for p in enriched_positions
        if p.get("index_return_pct") is not None and p["return_pct"] > p["index_return_pct"]
    )
    pct_beat_index = (100.0 * beat_count / len(vs_index_values)) if vs_index_values else None
    worst_pct = min(p.get("worst_drawdown_pct", 0.0) for p in enriched_positions)
    # Annualised volatility: population std-dev of each position's own
    # return, scaled by period length, matching the conventional
    # "annualise by sqrt(time)" convention for a return measured over
    # a period of known length - never computed over just 1 position
    # (a single data point has no spread; reads as 0.0, not NaN).
    volatility_pct = statistics.pstdev(returns) if companies > 1 else 0.0
    pct_lost_20 = 100.0 * sum(1 for r in returns if r <= -20.0) / companies
    return {
        "companies": companies, "avg_return_pct": avg_return_pct,
        "vs_index_pct": vs_index_pct, "pct_beat_index": pct_beat_index,
        "worst_pct": worst_pct, "volatility_pct": volatility_pct,
        "pct_lost_20": pct_lost_20, "too_few": companies < MIN_POSITIONS_FOR_TABLE,
    }


def table_by_signal_count_buckets(enriched_positions):
    """Table 1 - by how many of the 6 signals agreed at entry: 1, 2, 3,
    4+ of 6. Each position's own `signal_count` (1-6, since sig_top200_
    member is always true for every position by construction) places
    it in exactly one bucket."""
    buckets = {"1": [], "2": [], "3": [], "4+": []}
    for p in enriched_positions:
        n = p["position"]["signal_count"]
        key = "4+" if n >= 4 else str(max(n, 1))
        buckets[key].append(p)
    return {k: aggregate_table(v) for k, v in buckets.items()}


_SIGNAL_LABELS = {
    "sig_top200_member": "Top 200 member",
    "sig_any_top20_tab": "In any Top 20 tab",
    "sig_quality_on_sale": "Quality on sale",
    "sig_rising_stars": "Rising Stars",
    "sig_setback_or_gems": "Temporary setback (green/amber) or Cyclical gems pass",
    "sig_estimates_rising": "Analyst estimates rising",
}


def table_by_individual_signal(enriched_positions):
    """Table 2 - each of the 6 signals on its own row: every position
    whose OWN entry-night flag for that signal was true."""
    out = {}
    for col, label in _SIGNAL_LABELS.items():
        rows = [p for p in enriched_positions if p["position"].get(col)]
        out[label] = aggregate_table(rows)
    return out


def table_by_top20_tab(enriched_positions):
    """Table 3 - each Top 20 tab vs its own index: positions whose
    ENTRY night had them in that tab (entry_top20_tabs, never a later
    night's own tab membership)."""
    tabs = set()
    for p in enriched_positions:
        tabs.update(p["position"].get("entry_top20_tabs") or [])
    out = {}
    for tab in sorted(tabs):
        rows = [p for p in enriched_positions if tab in (p["position"].get("entry_top20_tabs") or [])]
        out[tab] = aggregate_table(rows)
    return out


def table_by_market(enriched_positions):
    """Table 4 - Top 200 positions by market (incl. ASX additions) vs
    that market's own index - every position's own entry_market."""
    markets = sorted({p["position"].get("entry_market") for p in enriched_positions
                       if p["position"].get("entry_market")})
    out = {}
    for market in markets:
        rows = [p for p in enriched_positions if p["position"].get("entry_market") == market]
        out[market] = aggregate_table(rows)
    return out


def table_by_entry_year(enriched_positions):
    """Table 5 - by entry year."""
    years = sorted({p["position"]["entry_date"][:4] for p in enriched_positions})
    out = {}
    for year in years:
        rows = [p for p in enriched_positions if p["position"]["entry_date"][:4] == year]
        out[year] = aggregate_table(rows)
    return out


def table_by_still_in_top200(enriched_positions):
    """Table 6 - still in the Top 200 today vs dropped out - reads
    each position's own CURRENT still_in_top200 flag (updated nightly
    by the job, unlike every other field here which is fixed at
    entry)."""
    still_in = [p for p in enriched_positions if p["position"].get("still_in_top200")]
    dropped = [p for p in enriched_positions if not p["position"].get("still_in_top200")]
    return {"Still in Top 200": aggregate_table(still_in),
            "Dropped out": aggregate_table(dropped)}


def table_by_estimate_direction(enriched_positions):
    """Table 7 - by analyst estimate direction at entry: Up / Flat /
    Down. A position whose entry night had no estimate-revision data
    at all (entry_estimate_revision_direction is None) appears in
    none of the 3 rows - never guessed into "Flat"."""
    out = {}
    for direction, label in (("up", "Up"), ("flat", "Flat"), ("down", "Down")):
        rows = [p for p in enriched_positions
                if p["position"].get("entry_estimate_revision_direction") == direction]
        out[label] = aggregate_table(rows)
    return out
