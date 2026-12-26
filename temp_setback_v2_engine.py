"""
temp_setback_v2_engine.py

TASK 115B (Director-directed, 25 Dec 2026, Part B) - "Temporary setback
V2": deeper, wider analysis + an opportunity colour, computed by CODE
from the AI's own fields plus numbers this module computes (the AI is
given these numbers and must use them, never invent its own - same
"no invented numbers" posture as every other AI pipeline on this site).

Pure/engine-level - no Streamlit import, no AI call of its own (that
lives in temp_setback_v2_ai_engine.py, same split as temp_setback_
engine.py/temp_setback_ai_engine.py for V1). Behind TEMP_SETBACK_V2_
LIVE (read by temp_setback_v2_ai_engine.py, not here) - this module's
own functions are pure computation, so they're always SAFE to import
and call (e.g. from an admin "as of" test) regardless of the switch;
the switch only ever gates the real scheduled AI call.

Never touches a V1 table, a V1 function's own behaviour, or any Top
200 rule/score/ranking/selection - every lookup below is READ-ONLY
reuse of data another module already computes and stores.
"""
import datetime

import industries_config as ic
import industries_engine as ie
import industries_job
import industries_store
import industry_store
import temp_setback_store
import temporary_setback
import top100_engine
import top100_store

try:
    import fundamentals_data
except Exception:  # pragma: no cover - defensive only
    fundamentals_data = None


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


# ----------------------------------------------------------------------
# Step 0 (shared with temp_setback_engine.assessed_universe_v2()) -
# V2's own eligible-ticker list: in the V2 universe AND currently
# passing Step 1 (V1's own six checks, reused verbatim - V2 never
# re-runs Step 1 with a different universe, it only gates which
# ALREADY-passing companies get a V2 write-up).
# ----------------------------------------------------------------------

def v2_eligible_tickers(log=print):
    """sorted[ticker, ...] - temp_setback_engine.assessed_universe_v2()
    (Part B item 1's own universe) intersected with temp_setback_
    store.passed_step1_tickers() (the SAME Step 1 pass/fail state V1
    already computes nightly)."""
    import temp_setback_engine
    v2_universe = set(temp_setback_engine.assessed_universe_v2(log=log).keys())
    passed = set(temp_setback_store.passed_step1_tickers())
    return sorted(v2_universe & passed)


# ----------------------------------------------------------------------
# Opportunity colour - Part B item 5: "constants in one place, tunable".
# ----------------------------------------------------------------------

COLOUR_RULES = {
    "green": {"min_fall_pct": 30.0, "damage_allowed": ("none", "minor"),
              "confidence_allowed": ("high", "medium"), "min_moat_score": 70.0},
    "light_green": {"min_fall_pct": 20.0, "damage_allowed": ("minor", "moderate")},
}

COLOUR_LABELS = {
    "green": "Big opportunity", "light_green": "Opportunity",
    "amber": "Watch", "red": "Probably lasting",
}

# Tab sort order - green -> light green -> amber -> red (Part B item 5).
COLOUR_SORT_ORDER = {"green": 0, "light_green": 1, "amber": 2, "red": 3}


def compute_colour(fall_pct, damage, verdict, confidence, moat_score):
    """(colour_key, colour_label) - computed entirely by CODE from the
    AI's own `damage`/`verdict`/`confidence` fields plus the numbers-
    block's own `fall_pct`/`moat_score`, never by the AI itself.

    Judgment call (priority order, documented/pinned by tests): the
    Director's own 4 bullets are read as checked in THIS order, not as
    independent/overlapping possibilities - RED's "damage major"
    clause would otherwise silently compete with GREEN/LIGHT GREEN for
    a "lasting" company with a deep fall, and AMBER's own explicit
    "damage moderate with low confidence" clause would otherwise
    silently lose to LIGHT GREEN's "damage minor/moderate" clause
    (LIGHT GREEN's own bullet lists no confidence requirement at all,
    so the two bullets genuinely overlap on that one combination -
    AMBER's own callout of exactly that combination reads as a
    deliberate downgrade from "opportunity" to "watch" for a low-
    confidence moderate-damage call, so it is checked BEFORE light
    green, not after):
      1. RED: verdict == "lasting" OR damage == "major".
      2. AMBER (explicit low-confidence override): verdict == "unclear"
         OR (damage == "moderate" AND confidence == "low").
      3. GREEN: fall_pct >= 30, damage in {none, minor}, verdict ==
         "temporary", confidence in {high, medium}, moat_score >= 70.
      4. LIGHT GREEN: fall_pct >= 20, damage in {minor, moderate},
         verdict == "temporary".
      5. AMBER (catch-all): anything else."""
    fall_pct = abs(fall_pct) if fall_pct is not None else 0.0
    moat_score = moat_score if moat_score is not None else 0.0

    if verdict == "lasting" or damage == "major":
        return "red", COLOUR_LABELS["red"]
    if verdict == "unclear" or (damage == "moderate" and confidence == "low"):
        return "amber", COLOUR_LABELS["amber"]

    g = COLOUR_RULES["green"]
    if (verdict == "temporary" and damage in g["damage_allowed"] and confidence in g["confidence_allowed"]
            and fall_pct >= g["min_fall_pct"] and moat_score >= g["min_moat_score"]):
        return "green", COLOUR_LABELS["green"]

    lg = COLOUR_RULES["light_green"]
    if verdict == "temporary" and damage in lg["damage_allowed"] and fall_pct >= lg["min_fall_pct"]:
        return "light_green", COLOUR_LABELS["light_green"]

    return "amber", COLOUR_LABELS["amber"]


# ----------------------------------------------------------------------
# Numbers block (Part B item 3) - computed by code, given to the AI.
# ----------------------------------------------------------------------

# Approximation (documented judgment call): temporary_setback.py's own
# price-fall check stores the 3y/1y/3-month HIGH value it fell from,
# but never that high's own DATE - so the "same period" window used to
# compare the company's fall against its industry/peers/market is
# approximated as the lookback window of whichever route actually
# passed (3y/1y/the fast-drop window), ending on the check's own
# price_date. This is the best a reader of check()'s own existing
# output can do without re-deriving price history a second time.
_ROUTE_WINDOW_DAYS = {
    "3y": 365 * 3, "1y": 365, "fast_drop": temporary_setback.PRICE_FALL_FAST_DROP_DAYS,
}


def _fall_window(price_fall_check, as_of):
    route = price_fall_check.get("route_passed")
    window_days = _ROUTE_WINDOW_DAYS.get(route, 365)
    price_date_str = price_fall_check.get("price_date")
    end_date = datetime.date.fromisoformat(price_date_str) if price_date_str else as_of
    start_date = end_date - datetime.timedelta(days=window_days)
    return start_date, end_date, window_days, route


def _pct_move(series, start_date, end_date):
    """% move between the closest available points at/just-before
    start_date and end_date in an ascending [(date, close), ...]
    series (industries_store.get_weekly_closes_many()'s own shape) -
    None if either side has no usable point."""
    before_start = [c for d, c in series if d is not None and c is not None and d <= start_date]
    before_end = [c for d, c in series if d is not None and c is not None and d <= end_date]
    if not before_start or not before_end:
        return None
    start_close, end_close = before_start[-1], before_end[-1]
    if not start_close:
        return None
    return (end_close / start_close - 1) * 100


def peer_move_pct(ticker, industry_key, universe_classified, start_date, end_date, max_peers=25):
    """Median % move of up to `max_peers` OTHER companies on the site
    sharing `industry_key` (industries_job.classified_companies()'s
    own ticker->industry_key map, the SAME classification the
    Industries page itself uses), over the SAME window, from already-
    captured weekly closes (industries_store.get_weekly_closes_many() -
    support_levels_job's own nightly download, never a new live call
    per peer)."""
    peers = sorted(t for t, info in universe_classified.items()
                    if info.get("industry_key") == industry_key and t != ticker)[:max_peers]
    if not peers:
        return None, []
    closes_by_ticker = industries_store.get_weekly_closes_many(peers)
    moves = []
    for peer in peers:
        series = closes_by_ticker.get(peer) or []
        move = _pct_move(series, start_date, end_date)
        if move is not None:
            moves.append(move)
    if not moves:
        return None, peers
    moves.sort()
    mid = len(moves) // 2
    median = moves[mid] if len(moves) % 2 else (moves[mid - 1] + moves[mid]) / 2
    return median, peers


def home_index_move_pct(ticker, start_date, end_date, log=print):
    """% move of the company's own home-market benchmark (^AXJO for an
    ASX listing, ^GSPC otherwise - portfolio_charts_engine._benchmark_
    for()'s own existing AU/US split, reused directly, same mapping
    the Swing scanner's market-regime check already uses) over the
    SAME window - ONE live Yahoo history call via portfolio_charts_
    engine.fetch_history_from(), the same general-purpose price-
    history fetcher that module already uses for this exact purpose.
    None if the fetch fails or returns nothing usable - never a
    fabricated figure."""
    import portfolio_charts_engine as pce
    bench_ticker, bench_label = pce._benchmark_for(ticker, None)
    try:
        hist = pce.fetch_history_from(bench_ticker, start_date.isoformat())
    except Exception as e:
        log(f"[temp_setback_v2] {ticker}: home index ({bench_ticker}) fetch failed: {e}")
        return None, bench_ticker, bench_label
    if hist is None or getattr(hist, "empty", True) or "Close" not in getattr(hist, "columns", []):
        return None, bench_ticker, bench_label
    series = [(d.date() if hasattr(d, "date") else d, float(c)) for d, c in zip(hist.index, hist["Close"])]
    return _pct_move(series, start_date, end_date), bench_ticker, bench_label


def industry_fund_move_pct(industry_key, start_date, end_date, log=print):
    """% move of the industry's own reference fund (industries_config.
    py's own "fund" field) over the SAME window, via the SAME fetch_
    history_from() helper as home_index_move_pct() - None (with the
    fund ticker still returned where one exists) for an industry with
    no reference fund, or on a fetch failure."""
    industry = ic.INDUSTRIES_BY_KEY.get(industry_key) or {}
    fund = industry.get("fund")
    if not fund:
        return None, None
    import portfolio_charts_engine as pce
    try:
        hist = pce.fetch_history_from(fund, start_date.isoformat())
    except Exception as e:
        log(f"[temp_setback_v2] industry {industry_key}: fund {fund} fetch failed: {e}")
        return None, fund
    if hist is None or getattr(hist, "empty", True) or "Close" not in getattr(hist, "columns", []):
        return None, fund
    series = [(d.date() if hasattr(d, "date") else d, float(c)) for d, c in zip(hist.index, hist["Close"])]
    return _pct_move(series, start_date, end_date), fund


def company_commodity_exposure(ticker):
    """{commodity_key: {"level", "side", "reason"}} for every commodity
    this ticker is named/industry-exposed to - found by inverting
    commodities_engine.resolve_exposure() per commodity (there are
    only ~34 commodities, so iterating all of them for one company's
    own lookup is cheap) rather than writing a second, reverse-index
    version of that function."""
    import commodities_config as cc
    import commodities_engine as ce
    out = {}
    for commodity in cc.COMMODITIES:
        key = commodity["key"]
        try:
            exposure = ce.resolve_exposure(key)
        except Exception:
            continue
        for side in ("helps", "hurts"):
            for e in exposure.get(side) or []:
                if e["ticker"] == ticker:
                    out[key] = {"level": e["level"], "side": side, "reason": e["reason"]}
    return out


def commodity_moves(exposure_by_key, now=None):
    """{commodity_key: {"level", "side", "move_pct"}} - exposure_by_
    key's own level/side plus that commodity's OWN recent move
    (commodities_engine.price_stats()'s own weekly-vs-latest m1_pct,
    already computed/stored by the real nightly commodities job -
    never a new fetch here)."""
    import commodities_engine as ce
    out = {}
    for key, info in exposure_by_key.items():
        try:
            stats = ce.price_stats(key, now=now)
        except Exception:
            stats = {"available": False}
        out[key] = {**info, "move_pct": stats.get("m1_pct") if stats.get("available") else None}
    return out


def top200_card_text(ticker):
    """The EXACT Top 200 card text fields Part B item 3 says must be
    marked "already known to the reader" for the AI - the ten
    dimension justifications, current_headwind, and the inversion
    synthesis (scenario + severity) - straight from top100_store.
    latest_score_for_ticker(), the SAME row top100_render.py's own
    card already reads these from. {} for an unrated/never-scored
    ticker (nothing to avoid repeating)."""
    try:
        score_row = top100_store.latest_score_for_ticker(ticker, top100_engine.MODEL_TOP100)
    except Exception:
        score_row = None
    if not score_row:
        return {}
    dims = score_row.get("dims") or {}
    dimension_notes = {
        name: d.get("justification") for name, d in dims.items()
        if isinstance(d, dict) and d.get("justification")
    }
    return {
        "dimension_notes": dimension_notes,
        "current_headwind": score_row.get("current_headwind") or "",
        "inversion_scenario": score_row.get("inversion_scenario") or "",
        "inversion_severity": score_row.get("inversion_severity"),
    }


def top200_score_and_moat(ticker):
    """(composite_score_or_None, moat_score_or_None) - reused straight
    from top100_engine's own existing lookups (quality_moat_by_ticker()
    for moat, latest_score_for_ticker()+composite_score() for the
    Top 200 score itself) - never recomputed here."""
    moat = None
    try:
        moat = (top100_engine.quality_moat_by_ticker().get(ticker) or {}).get("moat")
    except Exception:
        pass
    composite = None
    try:
        score_row = top100_store.latest_score_for_ticker(ticker, top100_engine.MODEL_TOP100)
        if score_row:
            composite = top100_engine.composite_score(score_row)
    except Exception:
        pass
    return composite, moat


def business_block(check_result):
    """The six check figures (check_result["checks"] itself, reused
    verbatim - never re-derived) plus the "latest results" figures
    Part B item 3 asks for that those checks already carry: revenue
    growth (good_growth's own revenue_cagr_pct/latest_fy_growth_pct),
    operating income TTM and FCF by year (still_profitable), net debt/
    EBITDA and interest cover (sound_finances).

    Judgment call: "guidance if available" is NOT populated here -
    none of Step 1's own six checks carries a guidance figure, and
    adding a new fundamentals fetch/field just for this one context
    field would be a second, independent data path for something the
    AI can already read straight from the dated headlines given to it
    (a guidance cut/raise is exactly the kind of event a headline
    reports) - so `guidance` is always None here, documented as such,
    rather than fabricated or fetched via a brand-new pipeline."""
    checks = check_result.get("checks") or {}
    still_profitable = checks.get("still_profitable") or {}
    good_growth = checks.get("good_growth") or {}
    sound_finances = checks.get("sound_finances") or {}
    return {
        "checks": checks,
        "operating_income_ttm": still_profitable.get("operating_income_ttm"),
        "fcf_last_3_years": still_profitable.get("fcf_last_3_years"),
        "revenue_cagr_pct": good_growth.get("revenue_cagr_pct"),
        "latest_fy_growth_pct": good_growth.get("latest_fy_growth_pct"),
        "net_debt_to_ebitda": sound_finances.get("net_debt_to_ebitda"),
        "interest_coverage": sound_finances.get("interest_coverage"),
        "guidance": None,
    }


def market_value_lost(ticker, price_fall_check):
    """shares_outstanding x (peak price - latest price), from the
    SAME cached fundamentals bundle fundamentals_data.peek_cached_
    bundle() already holds (Yahoo's own "sharesOutstanding" info
    field) - zero new Yahoo calls, same "read the cache, never force
    a live call just for one extra figure" posture as commodities_
    engine.producers_basket_series(). None if shares outstanding
    isn't cached, or either price is missing."""
    if fundamentals_data is None:
        return None
    try:
        bundle = fundamentals_data.peek_cached_bundle(ticker)
    except Exception:
        bundle = None
    shares = ((bundle or {}).get("info") or {}).get("sharesOutstanding")
    latest = price_fall_check.get("latest_close")
    peak = (price_fall_check.get("one_year_high") or price_fall_check.get("three_year_high"))
    if not shares or latest is None or peak is None:
        return None
    return shares * (peak - latest)


def build_numbers_block(ticker, company_name, check_result, industry_classified=None, now=None, log=print):
    """Everything Part B item 3 asks the AI be GIVEN (never asked to
    invent) for one company, as one dict:
      fall, business, commodity, market_value_lost, do_not_repeat.
    `industry_classified`: industries_job.classified_companies()'s own
    result, computed ONCE per batch run by the caller and passed in
    here (never re-computed per company - that function scans every
    saved scan, expensive to call once per ticker).

    TASK 119 (Director-directed, urgent, 26 Dec 2026): `now` must
    accept EITHER a datetime.date or a datetime.datetime - the admin
    "as of" test (run_as_of_test_v2()) passes a plain date (straight
    from st.date_input()), while the real nightly job passes a
    datetime. Normalized ONCE, here, at the very top, before anything
    else (including `now` itself, still passed on to commodity_moves()
    below) ever reads it - same "accepts either, normalize once" fix
    applied throughout this task; see commodities_engine.price_age_
    days()'s own matching fix for the one place downstream that still
    needed its own guard."""
    now = now or _now()
    as_of = now.date() if hasattr(now, "date") else now
    price_fall = (check_result.get("checks") or {}).get("price_fall") or {}
    start_date, end_date, window_days, route = _fall_window(price_fall, as_of)

    classified = industry_classified if industry_classified is not None else industries_job.classified_companies()
    company_info = classified.get(ticker) or {}
    industry_key = company_info.get("industry_key")

    peers_move, peer_tickers = (None, [])
    industry_label = None
    industry_fund_move, industry_fund = (None, None)
    if industry_key:
        peers_move, peer_tickers = peer_move_pct(ticker, industry_key, classified, start_date, end_date)
        try:
            usa_result = industries_store.get_industry_result(industry_key, "usa")
            industry_label = (usa_result or {}).get("label")
        except Exception:
            industry_label = None
        industry_fund_move, industry_fund = industry_fund_move_pct(industry_key, start_date, end_date, log=log)

    home_move, home_ticker, home_label = home_index_move_pct(ticker, start_date, end_date, log=log)

    exposure = company_commodity_exposure(ticker)
    commodity_block = commodity_moves(exposure, now=now)

    composite_score, moat_score = top200_score_and_moat(ticker)

    return {
        "fall": {
            "fall_from_3y_high_pct": price_fall.get("fall_from_3y_high_pct"),
            "fall_from_1y_high_pct": price_fall.get("fall_from_1y_high_pct"),
            "fall_from_3m_high_pct": price_fall.get("fall_from_3m_high_pct"),
            "route_passed": route, "price_date": price_fall.get("price_date"),
            "window_start": start_date.isoformat(), "window_end": end_date.isoformat(),
            "window_days": window_days,
            "industry_key": industry_key, "industry_label": industry_label,
            "industry_fund": industry_fund, "industry_fund_move_pct": industry_fund_move,
            "peers_median_move_pct": peers_move, "peer_count": len(peer_tickers),
            "home_index_ticker": home_ticker, "home_index_label": home_label,
            "home_index_move_pct": home_move,
        },
        "business": business_block(check_result),
        "commodity": commodity_block,
        "market_value_lost": market_value_lost(ticker, price_fall),
        "do_not_repeat": top200_card_text(ticker),
        "top200_score": composite_score, "moat_score": moat_score,
    }


# ----------------------------------------------------------------------
# Refresh classification (Part B item 2: "same refresh triggers as
# TASK 108E") - SAME four triggers/priority order as temp_setback_ai_
# engine._refresh_classification(), applied to V2's OWN eligible-
# ticker list and V2's OWN explanation/refresh-run store. A parallel
# function, not a shared one: the two pipelines read/write completely
# different store tables (temp_setback_v2_* vs temp_setback_*), so
# parametrizing the V1 function to cover both would risk destabilizing
# its own already-tested behaviour for a one-off reuse.
# ----------------------------------------------------------------------

REFRESH_FURTHER_FALL_PCT = 10.0
REFRESH_SAFETY_NET_DAYS = 30
RELIST_AFTER_DAYS = temporary_setback.RELIST_AFTER_DAYS


def refresh_classification_v2(now=None, log=print):
    """Same {"new", "further_fall", "new_results", "safety_net",
    "skipped"} shape as temp_setback_ai_engine._refresh_classification(),
    over v2_eligible_tickers() and temp_setback_store's own V2
    explanation/refresh-run accessors.

    TASK 119: only ever called from submit_temp_setback_v2_batch()
    (the real nightly job, always `now=None` or a real datetime - no
    admin "as of" path reaches this function), but `now` is normalized
    the same defensive way as build_numbers_block() above for
    consistency, in case that ever changes."""
    now = now or _now()
    today_iso = (now.date() if hasattr(now, "date") else now).isoformat()
    new_today = set(temp_setback_store.new_passer_tickers_on(today_iso))
    groups = {"new": [], "further_fall": [], "new_results": [], "safety_net": [], "skipped": []}
    explanations = {}
    for ticker in v2_eligible_tickers(log=log):
        explanation = temp_setback_store.get_v2_explanation(ticker)
        explanations[ticker] = explanation
        if ticker in new_today:
            groups["new"].append(ticker)
            continue

        last_good_at = (explanation or {}).get("last_good_at")
        price_at_refresh = (explanation or {}).get("price_at_refresh")
        period_end_used = (explanation or {}).get("period_end_used")
        matched = False

        if price_at_refresh:
            check_result = temp_setback_store.get_check_result(ticker) or {}
            current_price = (check_result.get("checks") or {}).get("price_fall", {}).get("latest_close")
            if current_price is not None and price_at_refresh > 0:
                fall_since_pct = (1 - current_price / price_at_refresh) * 100
                if fall_since_pct >= REFRESH_FURTHER_FALL_PCT:
                    groups["further_fall"].append(ticker)
                    matched = True

        if not matched:
            try:
                latest_period_end = temporary_setback.latest_known_period_end(ticker, as_of=now)
            except Exception as e:
                log(f"[temp_setback_v2] {ticker}: latest_known_period_end() failed: {e}")
                latest_period_end = None
            if latest_period_end is not None and (period_end_used is None or latest_period_end > period_end_used):
                groups["new_results"].append(ticker)
                matched = True

        if not matched:
            if last_good_at is None:
                groups["safety_net"].append(ticker)
                matched = True
            else:
                last_good_dt = datetime.datetime.fromisoformat(last_good_at)
                if last_good_dt.tzinfo is None:
                    last_good_dt = last_good_dt.replace(tzinfo=datetime.timezone.utc)
                if (now - last_good_dt).days >= REFRESH_SAFETY_NET_DAYS:
                    groups["safety_net"].append(ticker)
                    matched = True

        if not matched:
            groups["skipped"].append(ticker)

    def _oldest_first(tickers):
        def _key(t):
            last_good_at = (explanations.get(t) or {}).get("last_good_at")
            return (last_good_at is not None, last_good_at or "")
        return sorted(tickers, key=_key)

    for key in ("new", "further_fall", "new_results", "safety_net"):
        groups[key] = _oldest_first(groups[key])
    return groups
