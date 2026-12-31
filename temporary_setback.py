"""
temporary_setback.py

TASK 108A (Director-directed): an owner-only, read-only screen for "is this
a temporarily out-of-favour, otherwise-sound business, or something
structurally worse?" - six checks, ALL of which must pass. Pure/read-mostly,
same convention as support_levels_engine.py: the one public entry point,
check(ticker, as_of=None), never writes anything and never calls the AI.

The six checks (ALL must pass for an overall "pass"):
  1. price fall      - (latest close >=30% below its own 3-year high, OR
                        >=25% below its own 1-year high, OR >=20% below
                        its own 3-month/63-trading-day high) AND the
                        fall is still live - latest close is still
                        >=15% below its own 1-year high (TASK 108E,
                        25 Dec 2026: a fall that has already recovered,
                        e.g. EVO.ST/CHA/BOUV.OL on the owner's own 25 Dec
                        admin run, must never pass just because it was
                        deep enough at SOME point in the lookback window -
                        see _check_price_fall()'s own docstring for the
                        full rule).
  2. still profitable - operating income TTM > 0, AND free cash flow
                        positive in >=2 of the last 3 fiscal years.
  3. good growth     - revenue 3-year CAGR >=5%/year, AND the latest
                        fiscal year's revenue is not >3% below the prior
                        year's.
  4. margins intact  - latest fiscal year's operating margin is >=70% of
                        its own trailing-up-to-5-year average (needs
                        >=3 fiscal years on file to compute the average).
  5. sound finances  - net debt / EBITDA < 3, or net cash outright; AND
                        operating income / interest expense >= 4 (a
                        ticker with no interest expense passes this half
                        automatically).
  6. enough history  - >=3 fiscal years of statements on file.

Excluded as "not applicable" (no checks run, no pass/fail at all):
  - banks/insurers (financials_classifier.is_financials()) - a bank's
    balance sheet IS the business; "net debt/EBITDA" and "price fall
    from high" don't mean the same thing for a lender.
  - funds/ETFs (moat_engine._is_fund()) - a basket of companies has no
    operating statements of its own to run checks 2-6 against.

AS-OF-A-PAST-DATE (the owner's own admin tool can ask "would this have
passed on <some past date>", not just today):
  - A fiscal year counts only if its period end is >=75 days before
    as_of (SEC/ASX/LSE filing-lag convention already used elsewhere in
    this codebase - annual results aren't public the day the fiscal
    year ends).
  - A quarterly figure counts only if its period end is >=45 days
    before as_of (same reasoning, shorter lag for a quarterly report).
  - Prices are used only up to and including as_of - never a day after.
  - If the data source (Yahoo/EODHD, via fundamentals_data.get_bundle())
    no longer holds a fiscal year that WOULD have been public as of
    as_of (it typically keeps only ~4-5 trailing years from TODAY, not
    from as_of), this is stated in the result's own "notes" rather than
    silently computed on whatever's left as if nothing were missing.

Reuses, never re-derives:
  - fundamentals_data.get_bundle() - the same currency-converted
    statement bundle Deep Dive/Compounder read.
  - auto_compounder_engine.py's own private row-lookup helpers
    (_ROW_ALIASES, series_by_date(), _statement_col_dates(), ebit_ttm())
    - private-by-convention, but this codebase's own precedent (e.g.
    server.py importing api_v1._resolve_universe()) is to import and
    reuse exactly this logic rather than keep a second copy.
  - financials_classifier.is_financials() / moat_engine._is_fund() for
    the two "not applicable" exclusions.
  - score_history.series() for daily closes where its own history
    (nightly since 2026-08-31 - see score_history.py's own module
    docstring/comments; NOT "Oct 2026" as an earlier draft of this
    task's spec said - flagged to the Director in TASK 108A's own
    report) covers the needed 3-year lookback; one yfinance daily-
    history call per ticker otherwise (auto_adjust=False, pence-
    repaired for ".L" via fundamentals_data.repair_mixed_unit_price_
    dataframe() - support_levels_job.py's own established convention
    for that repair).
"""

import datetime

import yfinance as yf

import auto_compounder_engine as ace
import financials_classifier
import fundamentals_data
import moat_engine
import score_history

ENGINE_VERSION = 1

FY_PUBLICATION_LAG_DAYS = 75
QUARTERLY_PUBLICATION_LAG_DAYS = 45

MIN_FISCAL_YEARS = 3
PRICE_FALL_3Y_PCT = 30.0
PRICE_FALL_1Y_PCT = 25.0
# TASK 108E (Director-directed, urgent, 25 Dec 2026): owner's own 25 Dec
# admin run found two live problems - (1) a sharp recent fall that
# hadn't yet cleared the slower 3y/25%-1y thresholds was missed (fast-
# drop route C below), and (2) EVO.ST/CHA/BOUV.OL all passed on an OLD
# fall from months ago despite having already recovered to at or near
# their own 1-year high by the time Step 1 actually ran - route D below
# requires the fall to still be live, not just to have happened at some
# point in the lookback window. See _check_price_fall()'s own docstring
# for the exact combined rule.
PRICE_FALL_FAST_DROP_PCT = 20.0
PRICE_FALL_FAST_DROP_DAYS = 63
PRICE_FALL_STILL_BELOW_1Y_PCT = 15.0
# TASK 108E item 2 (event-driven AI refresh, replacing a fixed weekly
# cadence): a ticker passing Step 1 for the first time, or again after
# this many or more days off the passing list, is treated as "new" by
# the Step 2 batch's own trigger (a) - top priority in the next
# overnight run, temp_setback_ai_engine.py's own _refresh_
# classification(). Lives here (not in the AI module, the only
# consumer) because this module stays the one place that never
# imports a persistence/write module (PART 8's own "pure read/compute"
# invariant below) - Step 1's own nightly loop is what actually tracks
# the pass streak, in its own persistence layer, using this same
# threshold.
RELIST_AFTER_DAYS = 30
GROWTH_CAGR_MIN_PCT = 5.0
GROWTH_YOY_MAX_FALL_PCT = 3.0
# TASK 108D (Director-directed, 24 Dec 2026): two more routes to a
# "good growth" pass, tried after the original 3y-CAGR route fails -
# see _check_good_growth()'s own docstring for the full rule.
GROWTH_RECOVERY_YOY_MIN_PCT = 4.0
GROWTH_RECOVERY_CAGR_FLOOR_PCT = -2.0
# How many days before the latest interim column's own period end
# counts as "the same period one year earlier" - tolerant of ordinary
# reporting-date drift, same convention auto_compounder_engine.py's
# own _half_year_cumulative_ttm() already uses for its own ~12-month
# calendar-position matching.
_INTERIM_YEAR_AGO_MIN_DAYS = 330
_INTERIM_YEAR_AGO_MAX_DAYS = 400
# A "quarterly" (as opposed to half-yearly/annual-only) interim
# cadence is detected by the gap between consecutive income_q columns
# landing in this window - used only to decide whether route (c) may
# attempt the TTM-vs-prior-TTM comparison at all (8+ genuinely
# discrete quarterly columns), never for a half-yearly reporter's
# cumulative columns, which this window correctly excludes.
_QUARTERLY_GAP_MIN_DAYS = 60
_QUARTERLY_GAP_MAX_DAYS = 120
MARGIN_INTACT_MIN_RATIO = 0.70
MARGIN_INTACT_MIN_YEARS = 3
# TASK 135 Step 2C (Director-directed, owner-approved, 31 Dec 2026) -
# second pass route for _check_margins_intact(): a real but shallow
# margin dip is still allowed through when the trailing average margin
# is itself genuinely strong (>=15%) AND growth is intact - checked
# only when the stricter 70%-of-average route above has already
# failed.
MARGIN_INTACT_DIP_MIN_AVG_PCT = 0.15
NET_DEBT_TO_EBITDA_MAX = 3.0
INTEREST_COVERAGE_MIN = 4.0

# yfinance/EODHD, per fundamentals_data.py's own module docstring, typically
# keeps only ~4-5 trailing annual years FROM TODAY - an as_of this many years
# in the past risks a fiscal year that WAS public then having since aged out
# of what the source returns today.
_TYPICAL_STATEMENT_DEPTH_YEARS = 5

# One real daily-history call's own lookback window (3 years + a buffer for
# weekends/holidays landing exactly on the window edge).
_PRICE_LOOKBACK_YEARS = 3
_SCORE_HISTORY_LOOKBACK_DAYS = 4000  # ~11y - comfortably covers every ticker
                                      # score_history has ever recorded.


def _today():
    return datetime.date.today()


def _as_of_bundle(bundle, as_of_date):
    """Copy of `bundle` with income/balance/cashflow truncated to the
    fiscal-year columns whose period end is >=FY_PUBLICATION_LAG_DAYS
    before as_of_date, and income_q/cashflow_q truncated the same way at
    >=QUARTERLY_PUBLICATION_LAG_DAYS - the AS-OF-A-PAST-DATE rule, applied
    once at the data layer so every check below (and every reused
    auto_compounder_engine helper) sees only figures that were actually
    public by as_of_date. Column order (newest-first) is preserved;
    everything else in the bundle (info, prices, dividends, meta) is
    unchanged - price history has its own, separate as-of handling."""
    out = dict(bundle)
    for key, lag_days in (
        ("income", FY_PUBLICATION_LAG_DAYS),
        ("balance", FY_PUBLICATION_LAG_DAYS),
        ("cashflow", FY_PUBLICATION_LAG_DAYS),
        ("income_q", QUARTERLY_PUBLICATION_LAG_DAYS),
        ("cashflow_q", QUARTERLY_PUBLICATION_LAG_DAYS),
    ):
        df = bundle.get(key)
        if df is None or getattr(df, "empty", True):
            continue
        cutoff = as_of_date - datetime.timedelta(days=lag_days)
        keep = [c for c, d in ace._statement_col_dates(df) if d <= cutoff]
        out[key] = df.loc[:, keep] if keep else df.iloc[:, 0:0]
    return out


def _eligible_fy_count(bundle):
    """Number of as-of-eligible annual columns on file - checks 3/4/6's
    own "how many fiscal years do we actually have" figure. Reads
    "income" since every other annual statement is expected to carry the
    same column set; falls back to "cashflow" if income is missing."""
    df = bundle.get("income")
    if df is None or getattr(df, "empty", True):
        df = bundle.get("cashflow")
    return 0 if df is None else len(df.columns)


def _missing_old_year_note(as_of_date, eligible_count):
    """None, or a plain-English note for the "Yahoo no longer holds a
    year that was public then" rule - triggered only when as_of is old
    enough that the data source's own ~5-trailing-year-from-TODAY window
    could plausibly have aged a once-public year out, AND we're actually
    short of the minimum years this check needs (a genuinely young
    company with real 3 years on file and an old as_of gets no false
    warning)."""
    years_ago = (_today() - as_of_date).days / 365.25
    if years_ago > (_TYPICAL_STATEMENT_DEPTH_YEARS - 1) and eligible_count < MIN_FISCAL_YEARS:
        return (
            f"as_of is {years_ago:.1f} years ago; the data source typically keeps "
            f"only the trailing ~{_TYPICAL_STATEMENT_DEPTH_YEARS} fiscal years from "
            f"today, so a fiscal year that was public as of {as_of_date.isoformat()} "
            f"may no longer be available - this result uses only the {eligible_count} "
            f"year(s) still on file rather than guess at what is missing."
        )
    return None


def latest_known_period_end(ticker, as_of=None):
    """The most recent fiscal-year OR interim (quarterly) period end
    that was PUBLICLY known as of `as_of` (today, if omitted) - the
    SAME publication-lag truncation _as_of_bundle() applies to every
    check here, reused for the Step 2 AI pipeline's own "new published
    results" refresh trigger (TASK 108E, 25 Dec 2026). An isoformat
    date string, or None if there is no statement data cached for this
    ticker at all. Never writes anything - same pure read/compute
    contract as check() itself.

    Deliberately reads fundamentals_data.peek_cached_bundle() - a NO-
    FETCH, TTL-ignoring disk-cache peek (the same one the Admin
    Dashboard's own operating-income audit uses to avoid hammering
    Yahoo across 2,000+ tickers) - rather than get_bundle(), which
    ALWAYS makes a live quote call on every single invocation, cached
    bundle or not (see its own docstring). This trigger runs over
    EVERY currently-passing ticker just to classify it, before any cap
    is applied - a live call per ticker there would turn one nightly
    classification pass into a wall of Yahoo requests for no reason: a
    statement's own period end does not change within a day, so a
    slightly-stale cached bundle is exactly as useful here as a fresh
    one (same reasoning peek_cached_bundle()'s own docstring gives)."""
    as_of_date = as_of or _today()
    if isinstance(as_of_date, datetime.datetime):
        as_of_date = as_of_date.date()
    bundle = fundamentals_data.peek_cached_bundle(ticker) or {}
    as_of_bundle = _as_of_bundle(bundle, as_of_date)
    dates = []
    for key in ("income", "income_q"):
        df = as_of_bundle.get(key)
        if df is not None and not getattr(df, "empty", True):
            dates.extend(d for _, d in ace._statement_col_dates(df))
    return max(dates).isoformat() if dates else None


# -----------------------------------
# Check 1: price fall
# -----------------------------------

def _score_history_closes(ticker, as_of_date):
    """Ascending [(day_str, price), ...] from score_history, up to and
    including as_of_date. score_history.series() windows relative to
    NOW, not as_of, so this asks for its full available history (the
    table is tiny per ticker) and filters to as_of itself here."""
    rows = score_history.series(ticker, limit_days=_SCORE_HISTORY_LOOKBACK_DAYS)
    as_of_str = as_of_date.isoformat()
    return [
        (r["day"], r["price"]) for r in rows
        if r.get("day") and r.get("price") is not None and r["day"] <= as_of_str
    ]


def _yahoo_daily_closes(ticker, as_of_date, log=print):
    """One yfinance daily-history call per ticker, auto_adjust=False (as
    the Director's own spec directs), covering _PRICE_LOOKBACK_YEARS back
    from as_of_date, pence-repaired for ".L" tickers via fundamentals_
    data.repair_mixed_unit_price_dataframe() - support_levels_job.py's
    own established convention for that repair, applied unconditionally
    to every ".L" ticker the same way it is there. Ascending
    [(day_str, price), ...], up to and including as_of_date. Never
    raises - an empty list on any fetch failure."""
    end = as_of_date + datetime.timedelta(days=1)  # yfinance end is exclusive
    start = as_of_date - datetime.timedelta(days=365 * _PRICE_LOOKBACK_YEARS + 10)
    try:
        hist = yf.Ticker(ticker).history(
            start=start.isoformat(), end=end.isoformat(), auto_adjust=False,
        )
    except Exception:
        return []
    if hist is None or getattr(hist, "empty", True) or "Close" not in hist.columns:
        return []
    if isinstance(ticker, str) and ticker.upper().endswith(".L"):
        try:
            ref_price = float(hist["Close"].dropna().iloc[-1])
            hist = fundamentals_data.repair_mixed_unit_price_dataframe(
                hist, ref_price, ticker=ticker, log=log,
            )
        except Exception:
            pass
    out = []
    for idx, row in hist.iterrows():
        try:
            c = float(row.get("Close"))
        except (TypeError, ValueError):
            continue
        if c != c:
            continue
        d = idx.date() if hasattr(idx, "date") else idx
        day_str = d.isoformat() if hasattr(d, "isoformat") else str(d)
        if day_str <= as_of_date.isoformat():
            out.append((day_str, c))
    out.sort(key=lambda t: t[0])
    return out


def _daily_closes_for_check(ticker, as_of_date, log=print):
    """(rows, source) - rows = ascending [(day_str, price), ...] up to
    as_of_date, source = "score_history" or "yahoo". Uses score_history
    only when its own earliest recorded row already reaches back far
    enough to cover the full 3-year lookback window this check needs -
    otherwise one Yahoo call covers both the 3-year and 1-year sub-checks
    from a single fetch."""
    need_start = (as_of_date - datetime.timedelta(days=365 * _PRICE_LOOKBACK_YEARS)).isoformat()
    sh_rows = _score_history_closes(ticker, as_of_date)
    if sh_rows and sh_rows[0][0] <= need_start:
        return sh_rows, "score_history"
    return _yahoo_daily_closes(ticker, as_of_date, log=log), "yahoo"


def _check_price_fall(ticker, as_of_date, log=print, price_rows=None):
    """TASK 108B (Director-directed): `price_rows` (optional, ascending
    rows) lets a caller supply its own already-fetched price series
    instead of this function's own score_history/Yahoo lookup - the
    nightly Temporary Setback job passes support_levels_job's own
    weekly RAW (un-adjusted) last/highest closes (saved nightly,
    read back via the engine module's own getter) here instead of
    making a per-ticker Yahoo call, per the Director's own "use the 5-year
    weekly closes... not per-ticker Yahoo calls" instruction. `None`
    (every TASK 108A caller - the admin test panel's own "as of" check,
    unchanged) keeps the exact original score_history-then-Yahoo-
    fallback behaviour via _daily_closes_for_check() below.

    Each row is EITHER `(day_str, close)` - every existing score_
    history/Yahoo/admin-path caller, where that single close also
    doubles as its own high-water-mark candidate (unchanged semantics,
    byte-identical to before this parameter existed) - OR `(day_str,
    close, period_high)` - TASK 108B's dividend-adjustment fix (23 Dec
    2026): the nightly weekly-raw path, where `close` is used ONLY for
    `latest_close` (the most recent row) and `period_high` (that row's
    own highest RAW daily close, which can exceed `close` within the
    same week) feeds `three_year_high`/`one_year_high` instead - a
    dividend-adjusted close understates a real price fall, so the
    nightly path's own high-water mark must come from RAW closes, not
    the single RAW close a week happened to end on.

    TASK 108E (Director-directed, urgent, 25 Dec 2026): passes now if
    (A or B or C) AND D:
      A. >=PRICE_FALL_3Y_PCT below the 3-year high (existing).
      B. >=PRICE_FALL_1Y_PCT below the 1-year high (existing).
      C. >=PRICE_FALL_FAST_DROP_PCT below the PRICE_FALL_FAST_DROP_DAYS-
         day ("3-month") high - a sharp recent fall that hasn't yet
         cleared the slower A/B thresholds.
      D. the fall is still LIVE - latest close is still >=PRICE_FALL_
         STILL_BELOW_1Y_PCT below the 1-year high. Without D, a company
         that fell hard at some point in the lookback window but has
         since recovered to at or near its own 1-year high (the owner's
         own 25 Dec admin run: EVO.ST 0.0% below its 1y high, CHA 2.5%,
         BOUV.OL 9.1% - all old, already-recovered falls) would still
         pass on the OLD fall alone. D reuses fall_1y_pct - it's the
         SAME figure as route B, just checked against a lower bar and
         in an AND position rather than an OR, so a company can clear
         B outright (fall_1y_pct >= 25%, which is also >= 15%) or clear
         only A/C while D still requires at least a 15%-below-1y-high
         live cushion."""
    if price_rows is not None:
        rows, source = price_rows, "temp_setback_weekly_raw"
    else:
        rows, source = _daily_closes_for_check(ticker, as_of_date, log=log)
    if not rows:
        return {
            "pass": False, "no_data": True, "price_source": source,
            "detail": "No daily price history available up to this date.",
        }
    dates = [r[0] for r in rows]
    closes = [r[1] for r in rows]
    highs = [r[2] if len(r) > 2 else r[1] for r in rows]
    latest_close = closes[-1]
    one_year_cutoff = (as_of_date - datetime.timedelta(days=365)).isoformat()
    one_year_highs = [h for d, h in zip(dates, highs) if d >= one_year_cutoff]
    three_year_high = max(highs)
    one_year_high = max(one_year_highs) if one_year_highs else None
    fast_drop_cutoff = (as_of_date - datetime.timedelta(days=PRICE_FALL_FAST_DROP_DAYS)).isoformat()
    fast_drop_highs = [h for d, h in zip(dates, highs) if d >= fast_drop_cutoff]
    three_month_high = max(fast_drop_highs) if fast_drop_highs else None

    fall_3y_pct = (1 - latest_close / three_year_high) * 100 if three_year_high else None
    fall_1y_pct = (1 - latest_close / one_year_high) * 100 if one_year_high else None
    fall_3m_pct = (1 - latest_close / three_month_high) * 100 if three_month_high else None

    ok_3y = fall_3y_pct is not None and fall_3y_pct >= PRICE_FALL_3Y_PCT
    ok_1y = fall_1y_pct is not None and fall_1y_pct >= PRICE_FALL_1Y_PCT
    ok_fast_drop = fall_3m_pct is not None and fall_3m_pct >= PRICE_FALL_FAST_DROP_PCT
    ok_still_live = fall_1y_pct is not None and fall_1y_pct >= PRICE_FALL_STILL_BELOW_1Y_PCT
    any_route = ok_3y or ok_1y or ok_fast_drop
    overall_pass = bool(any_route and ok_still_live)

    if ok_3y:
        route = "3y"
    elif ok_1y:
        route = "1y"
    elif ok_fast_drop:
        route = "fast_drop"
    else:
        route = None

    if fall_3y_pct is None or fall_1y_pct is None:
        detail = "insufficient price history"
    else:
        _3m_text = f"{fall_3m_pct:.1f}% below 3-month high ({three_month_high:.2f})" \
            if fall_3m_pct is not None else "3-month high: insufficient history"
        _figures = (
            f"{fall_3y_pct:.1f}% below 3y high ({three_year_high:.2f}), "
            f"{fall_1y_pct:.1f}% below 1y high ({one_year_high:.2f}), "
            f"{_3m_text} as of {rows[-1][0]}"
        )
        if not any_route:
            detail = f"{_figures} - no route passed"
        elif not ok_still_live:
            detail = f"{_figures} - fall is old - only {fall_1y_pct:.1f}% below 1y high"
        else:
            _route_label = {"3y": "3y", "1y": "1y", "fast_drop": "fast-drop (3-month)"}[route]
            detail = f"{_figures} - passed via {_route_label} route, still {fall_1y_pct:.1f}% below 1y high"

    return {
        "pass": overall_pass,
        "price_source": source,
        "price_date": rows[-1][0],
        "latest_close": latest_close,
        "three_year_high": three_year_high,
        "one_year_high": one_year_high,
        "three_month_high": three_month_high,
        "fall_from_3y_high_pct": fall_3y_pct,
        "fall_from_1y_high_pct": fall_1y_pct,
        "fall_from_3m_high_pct": fall_3m_pct,
        "route_passed": route,
        "detail": detail,
    }


# -----------------------------------
# Check 2: still profitable
# -----------------------------------

def _per_year_fcf(cashflow_df):
    """{date: fcf_value} newest-first-insertion, from the statement's own
    "Free Cash Flow" row where present, else OCF - abs(capex) per year -
    the same fallback auto_compounder_engine._fcf_ttm() already uses for
    a single TTM figure, applied here per fiscal year instead."""
    fcf = ace.series_by_date(cashflow_df, "free_cash_flow")
    if fcf:
        return fcf
    ocf = ace.series_by_date(cashflow_df, "operating_cash_flow")
    capex = ace.series_by_date(cashflow_df, "capex")
    return {
        d: ocf[d] - abs(capex[d]) for d in ocf
        if d in capex and ocf[d] is not None and capex[d] is not None
    }


def _check_still_profitable(as_of_bundle):
    income = as_of_bundle.get("income")
    cashflow = as_of_bundle.get("cashflow")
    oi_ttm, oi_estimated = ace.ebit_ttm(as_of_bundle, False)
    fcf_by_year = _per_year_fcf(cashflow) if cashflow is not None else {}
    last3_dates = sorted(fcf_by_year.keys(), reverse=True)[:3]
    fcf_last3 = [fcf_by_year[d] for d in last3_dates]
    fcf_positive_count = sum(1 for v in fcf_last3 if v is not None and v > 0)
    ok_oi = oi_ttm is not None and oi_ttm > 0
    ok_fcf = len(last3_dates) >= 2 and fcf_positive_count >= 2
    return {
        "pass": bool(ok_oi and ok_fcf),
        "operating_income_ttm": oi_ttm,
        "operating_income_estimated": oi_estimated,
        "fcf_last_3_years": [
            {"period_end": d.isoformat(), "fcf": v}
            for d, v in zip(last3_dates, fcf_last3)
        ],
        "fcf_positive_count": fcf_positive_count,
        "detail": (
            f"operating income TTM {oi_ttm:,.0f}, FCF positive in "
            f"{fcf_positive_count} of last {len(last3_dates)} fiscal year(s) on file"
        ) if oi_ttm is not None else "operating income unavailable",
    }


# -----------------------------------
# Check 3: good growth
# -----------------------------------

def _clean_annual_revenue(income):
    """[(date, value), ...] newest-first, dropping any fiscal year whose
    revenue is None/NaN (Yahoo often leaves its oldest statement column
    blank). TASK 108D fix: the old code picked the CAGR base column by
    raw position (dates[min(3, len-1)]) even when that exact column's
    own revenue was missing - filtering FIRST, before any index math,
    means "3 fiscal years back" always lands on a real value."""
    revenue = ace.series_by_date(income, "revenue") if income is not None else {}
    dates = sorted(
        (d for d, v in revenue.items() if v is not None and v == v),
        reverse=True,
    )
    return [(d, revenue[d]) for d in dates]


def _interim_revenue_growth(income_q, log=print):
    """TASK 108D (Director-directed): route (c)'s own interim (quarterly,
    or half-year for a half-yearly reporter like most ASX companies)
    YoY revenue growth. `income_q` is already truncated to as-of-eligible
    columns by _as_of_bundle() before this is ever called, so there is no
    separate look-ahead check needed here - see that function's own
    docstring.

    Two bases, tried in order:
      1. TTM vs prior TTM - only when there are >=8 columns AND
         consecutive columns are genuinely discrete quarters (gaps of
         _QUARTERLY_GAP_MIN_DAYS-_QUARTERLY_GAP_MAX_DAYS) - never
         attempted for a half-yearly reporter's cumulative-since-
         fiscal-year-start columns (summing those would double-count,
         the exact trap auto_compounder_engine._half_year_cumulative_
         ttm() exists to avoid for EPS; revenue has the same shape).
      2. The latest column's own revenue vs whichever OTHER column's
         period end falls _INTERIM_YEAR_AGO_MIN_DAYS-_INTERIM_YEAR_AGO_
         MAX_DAYS before it - "the same period one year earlier",
         whatever the reporting cadence actually is. None (route (c)
         "not available") if no such column exists, the latest column's
         revenue is missing, or the matched column's revenue is missing
         or zero.

    Returns None ("not available") or {"basis", "growth_pct",
    "period_end", "detail"}."""
    q_cols = ace._statement_col_dates(income_q) if income_q is not None else []
    if not q_cols:
        return None

    if len(q_cols) >= 8:
        gaps = [(q_cols[i][1] - q_cols[i + 1][1]).days for i in range(7)]
        if all(_QUARTERLY_GAP_MIN_DAYS <= g <= _QUARTERLY_GAP_MAX_DAYS for g in gaps):
            ttm_rev = ace._sum_q_row(income_q, "revenue", q_cols[:4])
            prior_ttm_rev = ace._sum_q_row(income_q, "revenue", q_cols[4:8])
            if ttm_rev is not None and prior_ttm_rev:
                growth_pct = (ttm_rev / prior_ttm_rev - 1) * 100
                return {
                    "basis": "ttm_vs_prior_ttm",
                    "growth_pct": growth_pct,
                    "period_end": q_cols[0][1].isoformat(),
                    "detail": f"TTM revenue {ttm_rev:,.0f} vs prior TTM {prior_ttm_rev:,.0f} ({growth_pct:+.1f}%)",
                }

    newest_col, newest_end = q_cols[0]
    newest_rev = ace._q_row_value(income_q, "revenue", newest_col)
    if newest_rev is None:
        return None
    match = next(
        (
            (c, d) for c, d in q_cols[1:]
            if _INTERIM_YEAR_AGO_MIN_DAYS <= (newest_end - d).days <= _INTERIM_YEAR_AGO_MAX_DAYS
        ),
        None,
    )
    if match is None:
        return None
    prior_rev = ace._q_row_value(income_q, "revenue", match[0])
    if not prior_rev:
        return None
    growth_pct = (newest_rev / prior_rev - 1) * 100
    return {
        "basis": "latest_period_vs_year_ago",
        "growth_pct": growth_pct,
        "period_end": newest_end.isoformat(),
        "detail": f"latest interim revenue {newest_rev:,.0f} vs same period a year ago "
                  f"{prior_rev:,.0f} ({growth_pct:+.1f}%)",
    }


def _check_good_growth(as_of_bundle):
    """TASK 108D (Director-directed, 24 Dec 2026): the owner's own admin
    test (real data) showed this check wrongly failing two of his three
    reference cases. Two fixes, routes (a)/(b)/(c) ANY of which passes:

      (a) 3y revenue CAGR >=GROWTH_CAGR_MIN_PCT AND latest FY not more
          than GROWTH_YOY_MAX_FALL_PCT below prior FY - the ORIGINAL
          rule, now fed by _clean_annual_revenue()'s NaN-filtered series
          so a blank oldest column no longer corrupts the CAGR base
          (the OCL.AX bug: enough_history passed on the raw column
          count while this check reported "insufficient revenue
          history" because its own unfiltered base column happened to
          be the blank one).
      (b) latest FY revenue growth >=GROWTH_RECOVERY_YOY_MIN_PCT AND 3y
          CAGR >=GROWTH_RECOVERY_CAGR_FLOOR_PCT (a real but shallow
          decline, not a currently-strong multi-year trend) AND the
          same latest-vs-prior-FY fall guard as (a) - a business
          recovering into growth after a soft patch.
      (c) the latest reported INTERIM period's revenue (quarter, or
          half-year for a half-yearly reporter) is
          >=GROWTH_RECOVERY_YOY_MIN_PCT above the SAME period one year
          earlier, AND 3y CAGR >=GROWTH_RECOVERY_CAGR_FLOOR_PCT - the
          most RECENT evidence of a turn, even before it shows up in a
          full fiscal year. The latest-FY 3% fall guard does NOT apply
          to this route (its own test is the interim figure, not the
          FY one) - see _interim_revenue_growth()'s own docstring for
          how the interim figure itself is found/computed.

    `detail` names which route passed with its own numbers on a pass,
    or every route's own numbers (whichever could be computed) on a
    fail - never just the single route that happened to be checked
    first."""
    income = as_of_bundle.get("income")
    annual = _clean_annual_revenue(income)
    if len(annual) < 2:
        return {"pass": False, "detail": "fewer than 2 fiscal years of revenue on file"}

    latest_date, latest_rev = annual[0]
    prior_date, prior_rev = annual[1]
    latest_fy_growth_pct = (latest_rev / prior_rev - 1) * 100 if prior_rev else None
    fall_guard_ok = prior_rev and latest_rev >= prior_rev * (1 - GROWTH_YOY_MAX_FALL_PCT / 100.0)

    # 3-year CAGR: latest vs the oldest year within the last 3 fiscal
    # years before it (degrades to whatever's on file when fewer than
    # 4 clean years exist), provided that base year is genuinely
    # >=2.0 years before latest - guards against a thin history (e.g.
    # only 2 clean years on file) producing a noisy near-1-year "CAGR".
    base_idx = min(3, len(annual) - 1)
    base_date, base_rev = annual[base_idx]
    cagr_years = (latest_date - base_date).days / 365.25
    cagr_pct = None
    if base_idx > 0 and cagr_years >= 2.0 and base_rev > 0:
        cagr_pct = ((latest_rev / base_rev) ** (1.0 / cagr_years) - 1) * 100

    route_a_ok = cagr_pct is not None and cagr_pct >= GROWTH_CAGR_MIN_PCT and fall_guard_ok
    route_b_ok = (
        latest_fy_growth_pct is not None and latest_fy_growth_pct >= GROWTH_RECOVERY_YOY_MIN_PCT
        and cagr_pct is not None and cagr_pct >= GROWTH_RECOVERY_CAGR_FLOOR_PCT
        and fall_guard_ok
    )
    interim = _interim_revenue_growth(as_of_bundle.get("income_q"))
    route_c_ok = (
        interim is not None and interim["growth_pct"] >= GROWTH_RECOVERY_YOY_MIN_PCT
        and cagr_pct is not None and cagr_pct >= GROWTH_RECOVERY_CAGR_FLOOR_PCT
    )

    route_a_detail = (
        f"(a) 3y CAGR {cagr_pct:.1f}%/yr over {cagr_years:.1f}y, "
        f"latest FY {latest_rev:,.0f} vs prior FY {prior_rev:,.0f}"
    ) if cagr_pct is not None else f"(a) 3y CAGR not available over {cagr_years:.1f}y"
    route_b_detail = (
        f"(b) latest FY growth {latest_fy_growth_pct:+.1f}%, 3y CAGR "
        f"{cagr_pct:.1f}%/yr" if latest_fy_growth_pct is not None and cagr_pct is not None
        else "(b) latest FY growth or 3y CAGR not available"
    )
    route_c_detail = f"(c) {interim['detail']}" if interim is not None else "(c) no matching interim period available"

    if route_a_ok:
        passed_route, detail = "a", route_a_detail
    elif route_b_ok:
        passed_route, detail = "b", route_b_detail
    elif route_c_ok:
        passed_route, detail = "c", route_c_detail
    else:
        passed_route, detail = None, "; ".join((route_a_detail, route_b_detail, route_c_detail))

    return {
        "pass": bool(route_a_ok or route_b_ok or route_c_ok),
        "route_passed": passed_route,
        "revenue_cagr_pct": cagr_pct,
        "cagr_years": cagr_years if base_idx > 0 else None,
        "latest_fy_revenue": latest_rev,
        "prior_fy_revenue": prior_rev,
        "latest_fy_growth_pct": latest_fy_growth_pct,
        "interim_growth": interim,
        "detail": detail,
    }


# -----------------------------------
# Check 4: margins intact
# -----------------------------------

def _check_margins_intact(as_of_bundle):
    income = as_of_bundle.get("income")
    if income is None or getattr(income, "empty", True):
        return {"pass": False, "detail": "no income statement on file"}
    oi_by_year = ace.series_by_date(income, "operating_income")
    rev_by_year = ace.series_by_date(income, "revenue")
    dates = sorted(oi_by_year.keys(), reverse=True)
    margins = []
    for d in dates[:5]:
        oi, rev = oi_by_year.get(d), rev_by_year.get(d)
        if oi is not None and rev:
            margins.append((d, oi / rev))
    if len(margins) < MARGIN_INTACT_MIN_YEARS:
        return {
            "pass": False,
            "years_used": len(margins),
            "detail": f"only {len(margins)} year(s) with a usable margin on file "
                      f"(need >={MARGIN_INTACT_MIN_YEARS})",
        }
    latest_margin = margins[0][1]
    avg_margin = sum(m for _, m in margins) / len(margins)
    route_a_ok = avg_margin > 0 and latest_margin >= MARGIN_INTACT_MIN_RATIO * avg_margin
    # TASK 135 Step 2C: route B only needs checking when route A itself
    # already failed - route A is always at least as permissive for a
    # case route B would also pass (whenever avg_margin > 0, 0.70*avg
    # <= avg, so a latest_margin that clears route A's own bar would
    # have cleared "> 0" too) - this also avoids an unnecessary extra
    # _check_good_growth() call (its own income-statement read) on the
    # common case where route A alone already passes.
    route_b_ok = False
    if not route_a_ok:
        route_b_ok = (latest_margin > 0 and avg_margin >= MARGIN_INTACT_DIP_MIN_AVG_PCT
                      and bool(_check_good_growth(as_of_bundle).get("pass")))
    ok = route_a_ok or route_b_ok
    if route_b_ok:
        detail = (f"margin dip allowed: strong {len(margins)}-yr average "
                  f"{avg_margin * 100:.1f}%, growth intact")
    else:
        detail = (
            f"latest margin {latest_margin * 100:.1f}% vs "
            f"{len(margins)}-year average {avg_margin * 100:.1f}%"
        )
    return {
        "pass": bool(ok),
        "latest_operating_margin_pct": latest_margin * 100,
        "trailing_avg_operating_margin_pct": avg_margin * 100,
        "years_used": len(margins),
        "route_passed": "margin_dip_allowed" if route_b_ok else ("strict" if route_a_ok else None),
        "detail": detail,
    }


# -----------------------------------
# Check 5: sound finances
# -----------------------------------

def _check_sound_finances(as_of_bundle):
    income = as_of_bundle.get("income")
    balance = as_of_bundle.get("balance")
    if income is None or balance is None or getattr(income, "empty", True) or getattr(balance, "empty", True):
        return {"pass": False, "detail": "income statement or balance sheet unavailable"}
    oi = ace._latest(income, "operating_income")
    da = ace._latest(income, "reconciled_depreciation")
    interest_expense = ace._latest(income, "interest_expense")
    total_debt = ace._latest(balance, "total_debt")
    cash = ace._latest(balance, "cash")

    ebitda = (oi + da) if (oi is not None and da is not None) else None
    net_debt = (total_debt - cash) if (total_debt is not None and cash is not None) else None

    if net_debt is not None and net_debt <= 0:
        leverage_ok, net_debt_to_ebitda = True, None
    elif net_debt is not None and ebitda is not None and ebitda > 0:
        net_debt_to_ebitda = net_debt / ebitda
        leverage_ok = net_debt_to_ebitda < NET_DEBT_TO_EBITDA_MAX
    else:
        net_debt_to_ebitda = None
        leverage_ok = False

    if not interest_expense:
        coverage_ok, interest_coverage = True, None
    elif oi is not None:
        interest_coverage = oi / abs(interest_expense)
        coverage_ok = interest_coverage >= INTEREST_COVERAGE_MIN
    else:
        interest_coverage = None
        coverage_ok = False

    return {
        "pass": bool(leverage_ok and coverage_ok),
        "net_debt": net_debt,
        "ebitda": ebitda,
        "net_debt_to_ebitda": net_debt_to_ebitda,
        "interest_expense": interest_expense,
        "operating_income": oi,
        "interest_coverage": interest_coverage,
        "detail": (
            ("net cash" if net_debt is not None and net_debt <= 0 else
             f"net debt/EBITDA {net_debt_to_ebitda:.1f}x" if net_debt_to_ebitda is not None else
             "leverage unavailable")
            + ", " +
            ("no interest expense" if not interest_expense else
             f"interest coverage {interest_coverage:.1f}x" if interest_coverage is not None else
             "coverage unavailable")
        ),
    }


# -----------------------------------
# Check 6: enough history
# -----------------------------------

def _check_enough_history(as_of_bundle):
    years = _eligible_fy_count(as_of_bundle)
    return {
        "pass": years >= MIN_FISCAL_YEARS,
        "fiscal_years_on_file": years,
        "detail": f"{years} fiscal year(s) on file (need >={MIN_FISCAL_YEARS})",
    }


# -----------------------------------
# Exclusions
# -----------------------------------

def _not_applicable_reason(info, ticker=None):
    if financials_classifier.is_financials(info or {}, ticker):
        return "bank_insurer"
    if moat_engine._is_fund(info or {}):
        return "fund_etf"
    return None


# -----------------------------------
# Public entry point
# -----------------------------------

CHECK_ORDER = (
    "price_fall", "still_profitable", "good_growth",
    "margins_intact", "sound_finances", "enough_history",
)


def check(ticker, as_of=None, log=print, price_rows=None):
    """Run all 6 temporary-setback checks for `ticker` as of `as_of`
    (a datetime.date; defaults to today). Returns:

    {"ticker", "as_of", "applicable": bool, "not_applicable_reason": None|
     "bank_insurer"|"fund_etf", "overall": None|"pass"|"fail",
     "checks": {<name>: {"pass": bool, ...figures, "detail": str}, ...},
     "notes": [str, ...], "no_statements_as_of": bool}

    Never raises on a missing/thin bundle - a check with insufficient
    data simply reads "pass": False with its own "detail" saying why,
    same as every other state here.

    "no_statements_as_of" (TASK 119, Director-directed, urgent, 26 Dec
    2026): True when there are ZERO as-of-eligible fiscal years on file
    at all (eligible_years == 0 - as opposed to some data existing but
    a company genuinely failing a check on its merits) - distinct from
    "notes"' own _missing_old_year_note(), which still fires on a THIN
    (but non-empty) history. The admin "as of" test panels (both this
    pipeline's own and temp_setback_v2's, which reuses this exact
    check() call as its Step 1) read this field to show "no financial
    statements on file for this date" instead of a plain fail for the
    statement-dependent checks - this field alone never changes
    "overall"/any individual check's own "pass" value.

    `price_rows` (TASK 108B, optional) - forwarded straight to _check_
    price_fall()'s own same-named parameter; see that function's own
    docstring. `None` (every TASK 108A caller) is byte-identical to
    before this parameter existed."""
    as_of_date = as_of or _today()
    if isinstance(as_of_date, datetime.datetime):
        as_of_date = as_of_date.date()

    bundle = fundamentals_data.get_bundle(ticker) or {}
    info = bundle.get("info") or {}

    na_reason = _not_applicable_reason(info, ticker)
    if na_reason:
        return {
            "ticker": ticker, "as_of": as_of_date.isoformat(),
            "applicable": False, "not_applicable_reason": na_reason,
            "overall": None, "checks": {}, "notes": [],
        }

    as_of_bundle = _as_of_bundle(bundle, as_of_date)
    eligible_years = _eligible_fy_count(as_of_bundle)

    checks = {
        "price_fall": _check_price_fall(ticker, as_of_date, log=log, price_rows=price_rows),
        "still_profitable": _check_still_profitable(as_of_bundle),
        "good_growth": _check_good_growth(as_of_bundle),
        "margins_intact": _check_margins_intact(as_of_bundle),
        "sound_finances": _check_sound_finances(as_of_bundle),
        "enough_history": _check_enough_history(as_of_bundle),
    }
    overall = "pass" if all(checks[c]["pass"] for c in CHECK_ORDER) else "fail"

    notes = []
    missing_note = _missing_old_year_note(as_of_date, eligible_years)
    if missing_note:
        notes.append(missing_note)

    return {
        "ticker": ticker, "as_of": as_of_date.isoformat(),
        "applicable": True, "not_applicable_reason": None,
        "overall": overall, "checks": checks, "notes": notes,
        "fiscal_years_used": eligible_years,
        "no_statements_as_of": eligible_years == 0,
    }


def near_miss(result):
    """For a failing, applicable result: ("<check_name>", "<how close>")
    if EXACTLY ONE of the 6 checks failed (the admin "Run for all Top
    200" scan's own "near-miss" definition), else None. A result that
    passed outright, or is not applicable, or failed more than one
    check, is never a near-miss."""
    if not result.get("applicable") or result.get("overall") != "fail":
        return None
    failed = [c for c in CHECK_ORDER if not result["checks"][c]["pass"]]
    if len(failed) != 1:
        return None
    name = failed[0]
    return name, result["checks"][name].get("detail", "")
