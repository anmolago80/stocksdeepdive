"""
industries_engine.py - TASK 107 (Industries, 19 Dec 2026): pure
functions for industry/universe classification and the fixed-rule
(NO AI) weekly bull/bear label. Section 4/5's AI-owned drivers and
explanations live elsewhere (reusing driver_engine.py as-is) - this
module is only sections 1-3 of the spec: "AI NEVER sets/changes a
label" is enforced structurally by this module having no AI call at
all, not by a runtime check.

Same convention as support_levels_engine.py: every function here is
pure (no I/O, no yfinance, no pandas, no Streamlit) - takes/returns
plain lists/dicts the caller builds from whatever store it uses, so
it is unit-testable directly against hand-built fixtures.

ALGORITHM (section 3 of the spec):
  1. build_industry_line(): per-company weekly returns, each capped to
     +-WEEKLY_RETURN_CAP, equal-weight-averaged across whichever
     companies have a return that week, into a single cumulative
     index ("the line"). The line starts at the first week with
     MIN_COMPANIES or more contributing a return - weeks before that
     don't exist on the line at all.
  2. compute_weekly_states(): a MA_WINDOW-week trailing average of the
     line, and the raw weekly Up/Down/Neutral signal (line above/below
     its own moving average, AND that average itself sloping the same
     way by more than MA_SLOPE_THRESHOLD over MA_SLOPE_LOOKBACK weeks).
  3. derive_phases(): turns the raw weekly signal into a stable PHASE -
     a new direction needs STATE_CONFIRM_WEEKS in a row before it's
     confirmed (start date = the FIRST of those weeks); a phase that
     dips into Neutral for at most MAX_NEUTRAL_PAUSE_WEEKS and then
     resumes the SAME direction is the same phase (start date
     unchanged); a longer pause, or a flip to the OPPOSITE direction,
     ends it.
  4. label_for_phase(): Long/Short bull/bear (duration > LONG_PHASE_
     WEEKS = Long) or Neutral, plus the "approx"/"since_data_start"
     flag for a phase that was already running when the data window
     itself starts (true start date unknown - shown as "at least N
     months" by the render layer, not by this module).

compute_industry_label() is the single entry point a caller needs.
"""

import datetime

import peer_context
import industries_config as ic

MIN_COMPANIES = 5
MIN_WEEKS_HISTORY = 60
WEEKLY_RETURN_CAP = 0.30
MA_WINDOW = 40
MA_SLOPE_LOOKBACK = 4
MA_SLOPE_THRESHOLD = 0.002  # 0.2%
STATE_CONFIRM_WEEKS = 4
MAX_NEUTRAL_PAUSE_WEEKS = 13
LONG_PHASE_WEEKS = 52


# ----------------------------------------------------------------------
# Classification (section 1/2 of the spec).
# ----------------------------------------------------------------------

def classify_industry(ticker, yahoo_industry):
    """Returns one of industries_config.INDUSTRIES' own "key" values,
    or None if unmapped (the caller logs this as a gap-check entry - a
    new/renamed Yahoo string, or a company with no stored Yahoo
    industry yet). A FIXED ticker list always wins over the Yahoo
    name (see industries_config.py's own docstring for why); otherwise
    an exact Yahoo name match, then a prefix-family match."""
    t = (ticker or "").strip().upper()
    if t in ic.TICKER_TO_FIXED_INDUSTRY:
        return ic.TICKER_TO_FIXED_INDUSTRY[t]
    name = (yahoo_industry or "").strip()
    if not name:
        return None
    if name in ic.YAHOO_NAME_TO_INDUSTRY:
        return ic.YAHOO_NAME_TO_INDUSTRY[name]
    for prefix, key in ic.YAHOO_PREFIX_TO_INDUSTRY:
        if name.startswith(prefix):
            return key
    return None


_MARKET_FOR_TO_UNIVERSE = {
    "USA": "usa", "Australia": "australia", "United Kingdom": "uk", "Canada": "canada",
}


def classify_universe(ticker, is_foreign_us_listed_member=False):
    """Returns one of industries_config.UNIVERSES, or None (Japan, and
    anything else peer_context.market_for() doesn't name, is left out
    - matching the spec's "leave out Japan and funds"; "Is Fund" has
    no signal of its own here, the caller filters that before ever
    calling this). `is_foreign_us_listed_member`: True when the
    caller's own "Foreign US-listed" scan membership check says so
    (NOT a ticker-suffix test) - this overrides the default USA
    classification a no-suffix ticker would otherwise get, per the
    spec's "Foreign US-listed companies go only in their own group,
    not USA." The 6 European countries peer_context.market_for() names
    individually are combined into one "europe" universe here."""
    if is_foreign_us_listed_member:
        return "foreign_us_listed"
    market = peer_context.market_for(ticker)
    if market in ic.EUROPE_MARKET_FOR_VALUES:
        return "europe"
    return _MARKET_FOR_TO_UNIVERSE.get(market)


# ----------------------------------------------------------------------
# The industry line (section 3, step 1).
# ----------------------------------------------------------------------

def _capped_weekly_returns(closes):
    """closes: one company's own [(date, price), ...], sorted ascending.
    Returns [(date, capped_return), ...] for every week FROM ITS SECOND
    available week onward (its first week has nothing to compare
    against) - "a company counts from its first available week" means
    its first week of PRICE data starts the clock, not that its first
    week itself produces a return."""
    out = []
    for i in range(1, len(closes)):
        prev_price = closes[i - 1][1]
        date, price = closes[i]
        if not prev_price or prev_price <= 0 or price is None:
            continue
        r = price / prev_price - 1.0
        r = max(-WEEKLY_RETURN_CAP, min(WEEKLY_RETURN_CAP, r))
        out.append((date, r))
    return out


def build_industry_line(company_weekly_closes):
    """company_weekly_closes: {ticker: [(date, price), ...]} - every
    company's own 5-year weekly closes, each in its OWN trading
    currency (never converted - the spec's own "each in own trading
    currency" instruction; a currency-mixed average would be wrong,
    but an equal-weight average of PERCENTAGE RETURNS is currency-
    agnostic by construction, so no FX conversion is needed or done
    here). Dates are assumed to share the same week-ending grid across
    companies (the caller's own resampling - support_levels_job's).

    Returns a list of {"date", "n_companies", "avg_return", "level"}
    dicts, ascending by date, starting at the FIRST week with
    MIN_COMPANIES or more companies contributing a return that week -
    every earlier week is left off the line entirely. `level` is a
    plain cumulative index (100.0 is the line's own implicit starting
    point, the week BEFORE its first entry; the first entry already
    has that week's own return applied)."""
    by_date = {}
    for closes in (company_weekly_closes or {}).values():
        for date, ret in _capped_weekly_returns(sorted(closes)):
            by_date.setdefault(date, []).append(ret)

    line = []
    level = 100.0
    started = False
    for date in sorted(by_date.keys()):
        rets = by_date[date]
        n = len(rets)
        if not started:
            if n < MIN_COMPANIES:
                continue
            started = True
        avg_return = sum(rets) / n
        level = level * (1.0 + avg_return)
        line.append({"date": date, "n_companies": n, "avg_return": avg_return, "level": level})
    return line


# ----------------------------------------------------------------------
# Weekly Up/Down/Neutral signal (section 3, step 2).
# ----------------------------------------------------------------------

def compute_weekly_states(line):
    """line: build_industry_line()'s own output. Returns a list of
    {"date", "level", "ma40", "state"} dicts for every week that has a
    FULL MA_WINDOW-week trailing average available (so this list is
    shorter than `line` by up to MA_WINDOW-1 entries at the front).
    `state` is the RAW, unconfirmed weekly signal - "up" when the line
    is above its own MA_WINDOW-week average AND that average itself is
    more than MA_SLOPE_THRESHOLD higher than it was MA_SLOPE_LOOKBACK
    weeks earlier; "down" the symmetric case; otherwise "neutral"."""
    levels = [p["level"] for p in line]
    out = []
    for i in range(MA_WINDOW - 1, len(levels)):
        ma = sum(levels[i - MA_WINDOW + 1: i + 1]) / MA_WINDOW
        prior_end = i - MA_SLOPE_LOOKBACK
        if prior_end - MA_WINDOW + 1 < 0:
            prior_ma = None
        else:
            prior_ma = sum(levels[prior_end - MA_WINDOW + 1: prior_end + 1]) / MA_WINDOW
        level = levels[i]
        if prior_ma is None:
            state = "neutral"
        elif level > ma and ma > prior_ma * (1 + MA_SLOPE_THRESHOLD):
            state = "up"
        elif level < ma and ma < prior_ma * (1 - MA_SLOPE_THRESHOLD):
            state = "down"
        else:
            state = "neutral"
        out.append({"date": line[i]["date"], "level": level, "ma40": ma, "state": state})
    return out


# ----------------------------------------------------------------------
# Phase derivation (section 3, step 3).
# ----------------------------------------------------------------------

def derive_phases(weekly_states):
    """weekly_states: compute_weekly_states()'s own output, ascending
    by date. Returns (current_phase, events).

    current_phase is None (no bull/bear phase running right now,
    whatever the raw state of the latest week) or:
      {"direction": "up"/"down", "start_date": date, "since_data_start": bool}
    since_data_start is True only when the phase was ALREADY running
    at weekly_states[0] - its true start predates the data this
    function was given, so the caller/render layer shows "at least N
    months" rather than a calendar date (see label_for_phase()).

    events is an ordered list of {"type": "start"/"end", "date",
    "direction"} - every point a phase began or ended, for the
    caller's own permanent label-change log and for detecting "the
    direction changed this week" (the AI explanation refresh rule)."""
    events = []
    if not weekly_states:
        return None, events

    phase = None
    pending = None
    neutral_run = 0

    first = weekly_states[0]
    if first["state"] in ("up", "down"):
        phase = {"direction": first["state"], "start_date": first["date"], "since_data_start": True}
        events.append({"type": "start", "date": first["date"], "direction": first["state"]})

    for w in weekly_states[1:]:
        state = w["state"]
        if phase is not None:
            if state == phase["direction"]:
                neutral_run = 0
                continue
            if state == "neutral":
                neutral_run += 1
                if neutral_run > MAX_NEUTRAL_PAUSE_WEEKS:
                    events.append({"type": "end", "date": w["date"], "direction": phase["direction"]})
                    phase = None
                    neutral_run = 0
                continue
            # opposite direction: the phase ends this week, and this
            # same week starts a fresh pending run the other way.
            events.append({"type": "end", "date": w["date"], "direction": phase["direction"]})
            phase = None
            neutral_run = 0
            pending = {"direction": state, "start_date": w["date"], "run_len": 1}
            continue

        # No phase currently running - building (or resetting) a
        # pending run toward the next confirmed phase.
        if state == "neutral":
            pending = None
            continue
        if pending and pending["direction"] == state:
            pending["run_len"] += 1
        else:
            pending = {"direction": state, "start_date": w["date"], "run_len": 1}
        if pending["run_len"] >= STATE_CONFIRM_WEEKS:
            phase = {"direction": pending["direction"], "start_date": pending["start_date"], "since_data_start": False}
            events.append({"type": "start", "date": pending["start_date"], "direction": pending["direction"]})
            pending = None
            neutral_run = 0

    return phase, events


def _weeks_between(later, earlier):
    return max(0, (later - earlier).days // 7)


def label_direction(label):
    """"bull"/"bear"/"neutral" for any label string this module or
    compute_fund_trend_label() ever produces ("Short bull"/"Long
    bull"/"Short bear"/"Long bear"/"Neutral"), or None itself ->
    "neutral" (no label at all is treated the same as an explicit
    Neutral for direction-comparison purposes - the AI refresh-cadence
    rule "direction changed, not Long vs Short" never cares which of
    the two it was, only bull vs bear vs neither)."""
    if not label:
        return "neutral"
    low = label.lower()
    if "bull" in low:
        return "bull"
    if "bear" in low:
        return "bear"
    return "neutral"


def label_for_phase(phase, as_of_date):
    """phase: derive_phases()'s own current_phase (or None). as_of_date:
    the latest week's own date. Returns {"label", "start_date",
    "approx", "weeks"}. "approx" is True only for the "phase already
    running when the data starts" case - the render layer shows "at
    least N months" using `weeks` as that lower bound, never a
    calendar start date, when approx is True."""
    if phase is None:
        return {"label": "Neutral", "start_date": None, "approx": False, "weeks": 0}
    weeks = _weeks_between(as_of_date, phase["start_date"])
    base = "bull" if phase["direction"] == "up" else "bear"
    label = ("Long " if weeks > LONG_PHASE_WEEKS else "Short ") + base
    return {"label": label, "start_date": phase["start_date"], "approx": phase["since_data_start"], "weeks": weeks}


# ----------------------------------------------------------------------
# Per-company uptrend % (section 3's own "% of companies in an
# uptrend" save-field - no AI, no slope-magnitude threshold given for
# this one, unlike the industry line's own 0.2%/4-week check).
# ----------------------------------------------------------------------

def _completed_weeks(closes, as_of_date):
    """closes: [(date, price), ...] where `date` is a weekly bar's own
    week_ending (the pandas "W" convention's Sunday). Keeps only the
    ones whose own Saturday (week_ending minus 1 day - the day that
    week's own trading actually finishes) is on or before
    `as_of_date` - section 3's own "completed weeks only" rule.
    Without this, a catch-up run on a weekday, or the admin "Calculate
    labels now" button, would include the current, still-running week
    and could start or end a phase early. `as_of_date` is REQUIRED
    (never an implicit "today") so every label computation is anchored
    to an explicit date the caller supplies - the real weekly job and
    the admin test both already resolve "now" before calling in.
    Returns an ASCENDING-by-date list, same convention every other
    function in this module expects its own `closes` input in."""
    return sorted(
        (d, p) for d, p in (closes or [])
        if d is not None and (d - datetime.timedelta(days=1)) <= as_of_date
    )


def pct_companies_uptrend(company_weekly_closes, as_of_date):
    """% of the GIVEN companies (current membership) whose own price
    MA_WINDOW-week moving average is higher now than it was
    MA_SLOPE_LOOKBACK weeks ago. A company with fewer than MA_WINDOW +
    MA_SLOPE_LOOKBACK COMPLETED weeks of its own price history (see
    _completed_weeks() - a week whose own Saturday is still in the
    future relative to `as_of_date` is dropped before anything else
    runs, same rule compute_industry_label() applies to the line
    itself) is left out of both the numerator and denominator (too
    short a history to judge, not counted as flat). Returns None if
    no company is eligible."""
    eligible = 0
    rising = 0
    for closes in (company_weekly_closes or {}).values():
        prices = [p for _, p in _completed_weeks(closes, as_of_date)]
        if len(prices) < MA_WINDOW + MA_SLOPE_LOOKBACK:
            continue
        eligible += 1
        ma_now = sum(prices[-MA_WINDOW:]) / MA_WINDOW
        prior_slice = prices[-(MA_WINDOW + MA_SLOPE_LOOKBACK):-MA_SLOPE_LOOKBACK]
        ma_prior = sum(prior_slice) / MA_WINDOW
        if ma_now > ma_prior:
            rising += 1
    if eligible == 0:
        return None
    return round(100.0 * rising / eligible, 1)


# ----------------------------------------------------------------------
# Single entry point.
# ----------------------------------------------------------------------

def _build_single_asset_line(weekly_closes):
    """One ticker's OWN weekly closes (not an industry basket) turned
    into the same cumulative-index shape build_industry_line() builds,
    skipping the >=MIN_COMPANIES gate entirely - used only for the USA
    fund cross-check (compute_fund_trend_label() below), never for a
    real industry label."""
    line = []
    level = 100.0
    for date, ret in _capped_weekly_returns(sorted(weekly_closes or [])):
        level = level * (1.0 + ret)
        line.append({"date": date, "n_companies": 1, "avg_return": ret, "level": level})
    return line


def _label_from_line(line, as_of_date=None):
    """Shared post-line-building pipeline (weekly states -> phase ->
    label -> annotated line) - the common tail of compute_industry_
    label() and compute_fund_trend_label() below, which differ only in
    how they BUILD and GATE the line itself. Returns everything except
    "reason"/"n_companies", which mean different things to each caller
    and are added by them."""
    weekly_states = compute_weekly_states(line)
    phase, events = derive_phases(weekly_states)
    as_of = as_of_date or line[-1]["date"]
    result = label_for_phase(phase, as_of)

    pct_change_since_began = None
    if phase is not None:
        start_level = next((p["level"] for p in line if p["date"] >= phase["start_date"]), line[0]["level"])
        pct_change_since_began = round((line[-1]["level"] / start_level - 1.0) * 100.0, 1)

    annotated_line = [dict(p, state=None) for p in line]
    offset = len(line) - len(weekly_states)
    for i, w in enumerate(weekly_states):
        annotated_line[offset + i]["state"] = w["state"]

    result["pct_change_since_began"] = pct_change_since_began
    result["events"] = events
    result["line"] = annotated_line
    return result


def compute_industry_label(company_weekly_closes, as_of_date):
    """The one function a caller (the weekly scheduler job, the admin
    test panel) needs for a real industry/universe label. `as_of_date`
    is REQUIRED - every company's own weekly closes are first reduced
    to COMPLETED weeks only (_completed_weeks() - section 3's own
    rule: a week whose own Saturday is still in the future relative
    to `as_of_date` is dropped before the line is even built, so a
    catch-up run on a weekday, or the admin "Calculate labels now"
    button, can never start or end a phase from a part week).

    Returns a dict always carrying "label" (a string, or None when
    there's no label yet) and "reason" (None when there IS a label;
    "too_few_companies" or "not_enough_history" otherwise - the
    spec's own "Too few companies"/"Not enough history" wording is the
    render layer's job, not this module's). When a label exists, also
    carries "start_date", "approx", "weeks", "n_companies",
    "pct_change_since_began", "events" (phase start/end events this
    call's own data implies - for the caller's permanent label-change
    log and the AI refresh-rule "direction changed" check) and "line"
    - the FULL line, each point additionally carrying its own "state"
    ("up"/"down"/"neutral", or None for the first MA_WINDOW-1 weeks
    that have no state yet) - the caller's own chart/line-history
    persistence reads this instead of re-deriving it a second time."""
    completed = {t: _completed_weeks(closes, as_of_date) for t, closes in (company_weekly_closes or {}).items()}
    line = build_industry_line(completed)
    if not line or line[-1]["n_companies"] < MIN_COMPANIES:
        return {"label": None, "reason": "too_few_companies",
                "n_companies": line[-1]["n_companies"] if line else 0}
    if len(line) < MIN_WEEKS_HISTORY:
        return {"label": None, "reason": "not_enough_history", "n_weeks": len(line)}
    result = _label_from_line(line, as_of_date)
    result["reason"] = None
    result["n_companies"] = line[-1]["n_companies"]
    return result


def compute_fund_trend_label(weekly_closes, as_of_date):
    """The USA-only fund cross-check (section 3): one NAMED fund's own
    weekly closes (a single ticker, not an industry basket - skips the
    >=MIN_COMPANIES gate entirely) run through the SAME state-machine
    pipeline as a real industry line, so "does the fund agree with the
    industry's own label" is always an apples-to-apples comparison.
    `as_of_date` is REQUIRED - the SAME completed-weeks-only filter
    compute_industry_label() applies is applied here first, so the
    fund's own line is always built from the same set of weeks the
    industry label it's compared against uses.
    Returns {"label", "reason", ...same extra fields as compute_
    industry_label() when a label exists}. "reason" is "not_enough_
    history" when under MIN_WEEKS_HISTORY weeks - never "too_few_
    companies", which is meaningless for a single ticker."""
    line = _build_single_asset_line(_completed_weeks(weekly_closes, as_of_date))
    if len(line) < MIN_WEEKS_HISTORY:
        return {"label": None, "reason": "not_enough_history", "n_weeks": len(line)}
    result = _label_from_line(line, as_of_date)
    result["reason"] = None
    return result
