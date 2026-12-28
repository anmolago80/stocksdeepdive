"""
card_extras_engine.py

TASK 123 Stage 1 (Director-directed, urgent, 28 Dec 2026) - CHECK-ONLY
standalone module computing two "card extras" for a Top 200 company:
insider buying/selling activity and a fixed-costs ("operating
leverage") label. Reuses two EXISTING data sources unchanged - never
a second insider fetch/parse path, never a re-derivation of
cyclical_gems_engine's own operating-leverage math.

  - Insider: insider_store.filings_for(ticker, months=...) - the SAME
    function app.py's Deep Dive insider panel already calls
    (_render_insider_panel()). Narrowed here to ASX Appendix 3Y only
    (filing_type == "3Y") and US SEC Form 4 only (source == "sec"),
    per the Director's own "never guess" instruction: a market this
    module can't positively identify as ASX or US (via _market_for_
    ticker()'s own ticker-suffix rule - the SAME discriminator
    insider_engine.py's own refresh_asx()/refresh_sec() already use
    internally) returns None - the caller shows NO line at all, never
    a guessed/empty "None" that could be misread as "checked, found
    nothing". Option exercises/grants are already excluded by
    insider_engine.py's own Form 4 parser (_parse_form4() only ever
    sets `action` for transaction codes "P"/"S" - every other code,
    including exercises ("M"), grants ("A"), tax withholding ("F"),
    and gifts ("G"), leaves `action=None`, so those rows are dropped
    below without this module parsing any SEC XML itself). KNOWN GAP
    (disclosed, not silently worked around): nothing in insider_
    engine.py reads a Rule 10b5-1 automatic-trading-plan footnote
    from the Form 4 XML, so a plan sale (transaction code "S") is
    indistinguishable here from a discretionary open-market sale.
  - Fixed costs: cyclical_gems_engine.check_operating_leverage(),
    called via fundamentals_data.get_bundle() + cyclical_gems_engine.
    _as_of_bundle() - the exact same two-call path cyclical_gems_
    engine.check()'s own entry point uses internally to build this
    function's own required input, unchanged.

Stage 1 is read-only/check-only: this module makes ZERO changes to
any existing card, scoring, scheduler, or Deep Dive code. It is
called ONLY from the new owner-only "Card extras check" admin panel
(app.py, Code verification -> Feature tests) and from card_extras_
store.py's own persistence of that panel's last full-check run.
"""
import datetime
from datetime import timedelta, timezone

import cyclical_gems_config as cgc
import cyclical_gems_engine
import fundamentals_data
import insider_store
import top100_store

INSIDER_WINDOW_DAYS = 90

FIXED_COSTS_HIGH = "High"
FIXED_COSTS_MEDIUM = "Medium"
FIXED_COSTS_LOW = "Low"
FIXED_COSTS_NOT_MEASURABLE = "Not measurable"


def _market_for_ticker(ticker):
    """"ASX", "US", or None (unsupported market - show nothing, never
    guess) - based on Yahoo's own ticker-suffix convention, the SAME
    discriminator insider_engine.py's own refresh_asx()/refresh_sec()
    already use internally (a literal "." in the ticker denotes a
    non-US exchange suffix; Yahoo represents a US class-share ticker
    like "BRK-B" with a HYPHEN, never a dot, so this never
    misclassifies one of those as non-US)."""
    if not ticker:
        return None
    t = ticker.strip().upper()
    if t.endswith(".AX"):
        return "ASX"
    if "." not in t:
        return "US"
    return None


def check_insider_activity(ticker, market=None):
    """{"direction": "Buying"/"Selling"/"Mixed"/"None", "count": int,
    "total_value": float, "most_recent_date": str|None, "source": str}
    for a market _market_for_ticker() (or the caller's own already-
    known `market`) positively identifies as ASX or US - None for
    every other market (show nothing, never guess). `count` is the
    number of DISTINCT insiders who filed within the window (falling
    back to the number of qualifying filings when `person` wasn't
    parseable on any of them); `total_value` is net BUY value minus
    SELL value, in the ticker's own reporting currency (same
    convention as insider_store.net_insider_value_12m())."""
    market = market or _market_for_ticker(ticker)
    if market not in ("ASX", "US"):
        return None
    rows = insider_store.filings_for(ticker, months=4)
    cutoff = (datetime.datetime.now(timezone.utc) - timedelta(days=INSIDER_WINDOW_DAYS)).strftime("%Y-%m-%d")
    source_label = "ASX Appendix 3Y" if market == "ASX" else "US SEC Form 4"

    qualifying = []
    for r in rows:
        if r.get("filed_at") is None or r["filed_at"][:10] < cutoff:
            continue
        if market == "ASX" and r.get("filing_type") != "3Y":
            continue
        if market == "US" and r.get("source") != "sec":
            continue
        if r.get("action") not in ("BUY", "SELL"):
            continue
        qualifying.append(r)

    if not qualifying:
        return {"direction": "None", "count": 0, "total_value": 0.0,
                "most_recent_date": None, "source": source_label}

    has_buy = any(r["action"] == "BUY" for r in qualifying)
    has_sell = any(r["action"] == "SELL" for r in qualifying)
    if has_buy and has_sell:
        direction = "Mixed"
    elif has_buy:
        direction = "Buying"
    else:
        direction = "Selling"

    total_value = 0.0
    for r in qualifying:
        if r.get("quantity") is not None and r.get("price") is not None:
            v = r["quantity"] * r["price"]
            total_value += v if r["action"] == "BUY" else -v

    persons = {r["person"] for r in qualifying if r.get("person")}
    count = len(persons) if persons else len(qualifying)
    most_recent_date = max(r["filed_at"][:10] for r in qualifying)

    return {
        "direction": direction, "count": count,
        "total_value": round(total_value, 2),
        "most_recent_date": most_recent_date, "source": source_label,
    }


def _fixed_costs_label(result):
    """Maps cyclical_gems_engine.check_operating_leverage()'s own
    returned dict to the Director's 4-band label - reads ONLY that
    function's own returned fields, never re-deriving or re-checking
    its internal avg_margin/pass logic a second way (its own "ok"
    gate already folds in the avg_margin > 0 guard, which a naive
    standalone incremental-margin-pct check would miss)."""
    if not result["measurable"]:
        return FIXED_COSTS_NOT_MEASURABLE, result["detail"]
    if result["pass"]:
        incr = result["incremental_operating_margin_pct"]
        return FIXED_COSTS_HIGH, (
            f"High fixed costs - each extra $1 of sales added "
            f"~{incr:.0f}c of profit")
    incr = result["incremental_operating_margin_pct"]
    if incr >= 15:
        return FIXED_COSTS_MEDIUM, (
            f"Medium fixed costs - each extra $1 of sales added "
            f"~{incr:.0f}c of profit")
    return FIXED_COSTS_LOW, (
        f"Low fixed costs - each extra $1 of sales added ~{incr:.0f}c of profit")


def check_fixed_costs(ticker, as_of_date=None, bundle=None):
    """{"label", "reason"} - label is one of FIXED_COSTS_HIGH/MEDIUM/
    LOW/NOT_MEASURABLE, reason is the Director's own plain-English
    one-liner. `bundle` lets a caller that already fetched the
    fundamentals bundle (e.g. the batch admin check, avoiding one
    fetch per ticker twice) pass it straight in; otherwise this
    fetches it itself via fundamentals_data.get_bundle() (24h-cached,
    so this is cheap for a ticker the nightly scan already covers)."""
    as_of_date = as_of_date or datetime.date.today()
    if isinstance(as_of_date, datetime.datetime):
        as_of_date = as_of_date.date()
    try:
        if bundle is None:
            bundle = fundamentals_data.get_bundle(ticker)
        as_of_bundle = cyclical_gems_engine._as_of_bundle(bundle, as_of_date)
        result = cyclical_gems_engine.check_operating_leverage(as_of_bundle)
    except Exception as e:
        return {"label": FIXED_COSTS_NOT_MEASURABLE,
                "reason": f"Not measurable - error: {e}"}
    label, reason = _fixed_costs_label(result)
    return {"label": label, "reason": reason}


def check_company(ticker, market=None, as_of_date=None, bundle=None):
    """{"ticker", "insider", "fixed_costs", "error"} - the combined
    Stage 1 check for one company. `insider` is check_insider_
    activity()'s own dict or None (unsupported market); `fixed_costs`
    is check_fixed_costs()'s own dict; `error` is a string if the
    WHOLE check for this ticker failed outright (never raises - a
    bad ticker must never abort the admin panel's own full-roster
    loop)."""
    try:
        insider = check_insider_activity(ticker, market=market)
    except Exception as e:
        insider = None
        insider_error = str(e)
    else:
        insider_error = None
    fixed_costs = check_fixed_costs(ticker, as_of_date=as_of_date, bundle=bundle)
    error = insider_error
    return {"ticker": ticker, "insider": insider, "fixed_costs": fixed_costs, "error": error}


def current_top200_roster():
    """Every current Top 200 company, across every tab, INCLUDING the
    ASX extension rows - top100_store.current_pool() +
    top100_store.current_asx_extension() (the exact union the
    Director's own spec asks for; both return the identical row
    shape). De-duplicated by ticker (current_asx_extension() rows are
    a DIFFERENT set from current_pool()'s own rows by construction -
    see that function's own docstring - but de-duping here is a free,
    harmless safety net against a future change to either function)."""
    seen = set()
    out = []
    for row in top100_store.current_pool() + top100_store.current_asx_extension():
        t = row.get("ticker")
        if not t or t in seen:
            continue
        seen.add(t)
        out.append(row)
    return out


def run_full_check(log=print):
    """Stage 1's own "run the check now" entry point - called ONLY
    from the owner-only "Card extras check" admin panel. Runs
    check_company() for every CURRENT Top 200 company (current_top200_
    roster()), saves each result via card_extras_store.save_result(),
    and returns {"total", "insider_found", "insider_not_applicable",
    "fixed_costs_measurable", "fixed_costs_not_measurable", "errors"}
    for the panel's own counts row. Never raises for a single ticker's
    own failure - check_company() already isolates that per-ticker,
    this function's own per-row save is wrapped too so one bad row
    (e.g. a DB hiccup) can't abort the whole run."""
    import card_extras_store
    roster = current_top200_roster()
    card_extras_store.clear_all()
    counts = {
        "total": len(roster), "insider_found": 0, "insider_not_applicable": 0,
        "fixed_costs_measurable": 0, "fixed_costs_not_measurable": 0, "errors": 0,
    }
    for row in roster:
        ticker = row.get("ticker")
        result = check_company(ticker)
        try:
            card_extras_store.save_result(ticker, result)
        except Exception as e:
            log(f"[card_extras_engine] save_result failed for {ticker}: {e}")
        if result["error"]:
            counts["errors"] += 1
        if result["insider"] is None:
            counts["insider_not_applicable"] += 1
        elif result["insider"]["direction"] != "None":
            counts["insider_found"] += 1
        if result["fixed_costs"]["label"] == FIXED_COSTS_NOT_MEASURABLE:
            counts["fixed_costs_not_measurable"] += 1
        else:
            counts["fixed_costs_measurable"] += 1
    return counts
