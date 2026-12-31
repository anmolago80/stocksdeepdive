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
  - Capital to grow (TASK 123B, Director-directed, owner-approved,
    28 Dec 2026 - full spec, REPLACES all earlier same-day text):
    Buffett's See's Candy test - how much new capital each extra $1 of
    sales needed. Net tangible operating assets (NTA) = net PP&E -
    construction in progress (CIP, when reported; missing CIP is NOT
    a not-measurable reason - treated as 0, recorded separately) +
    inventory + accounts receivable - accounts payable (excludes cash,
    goodwill, intangibles, investments, debt). Reuses auto_compounder_
    engine.series_by_date() (the SAME {date: value} statement-row
    lookup Cyclical gems' own check_operating_leverage() already calls
    via auto_compounder_engine.series_by_date(income, "revenue") one
    function away) for "revenue"/"net_ppe"/"inventory"/"goodwill_and_
    intangibles"/"operating_income"/"capex" - all already registered
    in that module's own _ROW_ALIASES - and the SAME function for
    accounts receivable/payable, construction in progress, and
    depreciation (cash flow statement), none of which are registered
    there (this codebase has never read any of the three before TASK
    123B): _series_by_date_any() below tries each of several literal
    candidate row names in turn through that one public function,
    relying entirely on its own existing exact-then-fuzzy-substring
    row-name matching (auto_compounder_engine._find_row()) for
    resilience - no private alias table duplicated or added to auto_
    compounder_engine.py itself. UNVERIFIED (disclosed, not silently
    assumed): this session's sandbox cannot reach Yahoo live (network-
    blocked), so these candidate names are yfinance's well-established
    standardized row names, not confirmed against a live fetch this
    session - see the Stage 1 report. Bank/insurer detection reuses
    financials_classifier.is_financials() unchanged - the SAME shared
    classifier moat_engine.py's own financial mode already uses, per
    the Director's own explicit instruction.
  - Payback (TASK 123B Part B): payback years = (NTA latest - NTA
    earliest) / (operating profit latest - operating profit earliest),
    using the SAME earliest/latest FY as capital to grow - never
    cyclical_gems_engine.check_operating_leverage()'s own low/high-
    REVENUE year selection, which can legitimately differ; that
    function is untouched.
  - Growth investment underway (TASK 123B Part C): a flag, not a
    separate band - ON when EITHER capex/depreciation >=2.0x in each
    of the latest 2 fiscal years with both reported (cash flow
    statement), OR construction in progress at the latest FY exceeds
    10% of net PP&E at the latest FY. When ON, overrides payback's own
    DISPLAYED band/reason (never its stored `years` figure, which
    stays the raw calculation) to "Too early - investment not yet
    producing" for an otherwise Slow/Poor/Not-paying-back payback, or
    appends " - more investment underway" to an otherwise Very fast/
    Fast/Moderate payback's own reason (band unchanged in that case).
    Capital to grow's own band is NEVER changed by this flag - only
    its reason gets " - growth investment underway" appended.

Stage 1 is read-only/check-only: this module makes ZERO changes to
any existing card, scoring, scheduler, or Deep Dive code. It is
called ONLY from the new owner-only "Card extras check" admin panel
(app.py, Code verification -> Feature tests) and from card_extras_
store.py's own persistence of that panel's last full-check run.

TASK 127 PART D (Director-directed, 30 Dec 2026) - 5 fixes to the
above, from the owner's own 226-company export:
  D1. Missing inventory (software/services companies - ADBE/NOW/UBER/
      INTU/PEGA et al.) is no longer "not measurable": treated as 0
      for every fiscal year when net PP&E/receivables/payables ARE all
      present, tracked via `inventory_reported` - a missing net PP&E/
      receivables/payables still is.
  D2. A figure (main or either half) computed off revenue growth under
      10% is "Not measurable - sales barely grew" rather than an
      absurd cents/$1 or payback-years number - a tiny denominator
      (MGX.AX/GWA.AX/PBYI/NCK.AX/KGN.AX/TDW/PNR) was the whole cause;
      payback cascades the same way it already does for every other
      "capital to grow isn't measurable" path.
  D3. _fixed_costs_label()'s own display mapping (cyclical_gems_
      engine.check_operating_leverage() itself untouched): a NEGATIVE
      incremental margin is its own "Profit fell as sales rose" band,
      never "Low".
  D4. check_insider_activity()'s US/Form-4 path now separates
      directors/officers (the main direction/count/value) from a
      reporting owner who is ONLY a 10% holder (BLKB/SLDE/ACT) -
      insider_store.py's new is_ten_percent_owner column, populated by
      insider_engine.py's _parse_form4() reading Form 4's own
      reportingOwnerRelationship flags; surfaced as a separate `ten_
      percent_holder` dict, never folded into the main figure. ASX
      Appendix 3Y is unaffected (already directors-only by definition).
  D5. A US-listed foreign private issuer (ABEV/BBVA/GSK/NVO/INFY et
      al. - 20-F/40-F filers, no Form 3/4/5 obligation) gets NO
      insider line at all (None, like an unsupported market), detected
      via insider_engine.is_foreign_private_issuer_sec() (TASK 129
      PART D5, Director-directed, 30 Dec 2026) - SEC filing TYPE
      (20-F/40-F annual report), cached per ticker. Replaces this
      module's own original listing-currency-USD/statement-currency-
      not-USD heuristic (the SAME signal auto_compounder_engine.
      _adr_share_factor() uses to detect a US-listed ADR), which
      wrongly cleared INFY - a genuine 20-F filer that nonetheless
      reports in USD, so that signal never fired for it.
"""
import datetime
import os
from datetime import timedelta, timezone

import auto_compounder_engine as ace
import cyclical_gems_config as cgc
import cyclical_gems_engine
import financials_classifier
import fundamentals_data
import insider_engine
import insider_store
import top100_store

INSIDER_WINDOW_DAYS = 90


def card_extras_live():
    """TASK 138 PART B (Director-directed, owner-approved, 31 Dec
    2026) - off/unset (default): card extras (the Top 200 card chip
    row and the Deep Dive "Growth economics" section) show to the
    owner only. "1" (same {"1","true","yes","on"} truthy convention
    every other *_LIVE/*_PUBLIC switch on this site already uses):
    everyone. Read fresh on every call (cheap - one env var lookup),
    same "takes effect on the next request without a redeploy"
    convention as every sibling switch."""
    return (os.environ.get("CARD_EXTRAS_LIVE") or "").strip().lower() in ("1", "true", "yes", "on")

FIXED_COSTS_HIGH = "High"
FIXED_COSTS_MEDIUM = "Medium"
FIXED_COSTS_LOW = "Low"
# TASK 127 PART D3 (Director-directed, 30 Dec 2026): a NEGATIVE
# incremental margin (profit fell between the low- and high-revenue
# year, even though revenue itself rose) is its own red band, never
# "Low" - "Low" means profit still rose, just by a small amount per
# extra $1 of sales. check_operating_leverage() itself (cyclical_gems_
# engine.py) is unchanged; this is a display-mapping-only fix.
FIXED_COSTS_PROFIT_FELL = "Profit fell as sales rose"
FIXED_COSTS_NOT_MEASURABLE = "Not measurable"

CAPITAL_VERY_LOW = "Very low"
CAPITAL_LOW = "Low"
CAPITAL_MEDIUM = "Medium"
CAPITAL_HIGH = "High"
CAPITAL_NOT_MEASURABLE = "Not measurable"

PAYBACK_VERY_FAST = "Very fast"
PAYBACK_FAST = "Fast"
PAYBACK_MODERATE = "Moderate"
PAYBACK_SLOW = "Slow"
PAYBACK_POOR = "Poor"
PAYBACK_NOT_PAYING_BACK = "Not paying back"
PAYBACK_TOO_EARLY = "Too early"
PAYBACK_NOT_MEASURABLE = "Not measurable"

# TASK 123B: the main figure's own band boundaries, in cents-per-$1 of
# revenue growth - half-open on the lower bound of each band (exactly
# 15c is Low, exactly 50c is Medium, exactly 100c/$1.00 is High), the
# same half-open convention TASK 123's own fixed-costs bands already
# use (see _fixed_costs_label()'s own ">= 15" test above).
_CAPITAL_BAND_ORDER = {CAPITAL_VERY_LOW: 0, CAPITAL_LOW: 1, CAPITAL_MEDIUM: 2, CAPITAL_HIGH: 3}

CAPITAL_TO_GROW_LOOKBACK_YEARS = 5
CAPITAL_TO_GROW_MIN_YEARS_APART = 3
# TASK 127 PART D2 (Director-directed, 30 Dec 2026): a figure (the main
# capital-to-grow cents/$1, or either half) computed off a revenue
# change smaller than this fraction of the starting year's revenue is
# "Not measurable - sales barely grew" rather than a real number - a
# tiny denominator (e.g. MGX.AX/GWA.AX/PBYI/NCK.AX/KGN.AX/TDW/PNR, all
# live cases the Director named) turns an ordinary-sized NTA change
# into an absurd cents/$1 or payback-years figure despite there being
# no real "extra $1 of sales" to measure against.
CAPITAL_TO_GROW_MIN_REVENUE_GROWTH_PCT = 0.10
# Acquisitions-distort-the-numbers flag: goodwill+intangibles growth
# exceeding this fraction of the revenue increase over the same period.
CAPITAL_ACQUISITION_GOODWILL_PCT_OF_REVENUE_DELTA = 0.20

# yfinance's own standardized balance-sheet row names for accounts
# receivable/payable - NOT registered in auto_compounder_engine.
# _ROW_ALIASES (never read anywhere in this codebase before TASK
# 123B). Tried in order via _series_by_date_any() below.
_ACCOUNTS_RECEIVABLE_CANDIDATES = ["Accounts Receivable", "Receivables"]
_ACCOUNTS_PAYABLE_CANDIDATES = ["Accounts Payable", "Payables And Accrued Expenses", "Payables"]
_CIP_CANDIDATES = ["Construction In Progress", "Construction in Progress"]
# Depreciation on the CASH FLOW statement specifically (Part C's own
# capex/depreciation ratio is defined there) - NOT the income
# statement's "reconciled_depreciation" _ROW_ALIASES entry, which this
# module never reads for this purpose.
_DEPRECIATION_CASHFLOW_CANDIDATES = [
    "Depreciation And Amortization", "Depreciation Amortization Depletion",
    "Reconciled Depreciation", "Depreciation",
]

# TASK 123B Part C - growth investment underway.
GROWTH_CAPEX_TO_DEPRECIATION_MIN = 2.0
GROWTH_CIP_PCT_OF_NET_PPE_MIN = 0.10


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


def _summarize_insider_rows(rows, source_label):
    """{"direction", "count", "total_value", "most_recent_date",
    "source"} for a (possibly empty) list of qualifying filing rows -
    shared by check_insider_activity()'s own main directors/officers
    aggregate and its separate 10%-holder-only aggregate (TASK 127
    PART D4), so the two can never compute "count"/"total_value"/
    direction two different ways."""
    if not rows:
        return {"direction": "None", "count": 0, "total_value": 0.0,
                "most_recent_date": None, "source": source_label}
    has_buy = any(r["action"] == "BUY" for r in rows)
    has_sell = any(r["action"] == "SELL" for r in rows)
    if has_buy and has_sell:
        direction = "Mixed"
    elif has_buy:
        direction = "Buying"
    else:
        direction = "Selling"
    total_value = 0.0
    for r in rows:
        if r.get("quantity") is not None and r.get("price") is not None:
            v = r["quantity"] * r["price"]
            total_value += v if r["action"] == "BUY" else -v
    persons = {r["person"] for r in rows if r.get("person")}
    count = len(persons) if persons else len(rows)
    most_recent_date = max(r["filed_at"][:10] for r in rows)
    return {
        "direction": direction, "count": count,
        "total_value": round(total_value, 2),
        "most_recent_date": most_recent_date, "source": source_label,
    }


def check_insider_activity(ticker, market=None, info=None, bundle=None):
    """{"direction": "Buying"/"Selling"/"Mixed"/"None", "count": int,
    "total_value": float, "most_recent_date": str|None, "source": str,
    "ten_percent_holder": dict|None} for a market _market_for_ticker()
    (or the caller's own already-known `market`) positively identifies
    as ASX or US - None for every other market, AND for a US ticker
    insider_engine.is_foreign_private_issuer_sec() identifies as a
    20-F/40-F filer (show nothing, never guess). `count` is the number
    of DISTINCT insiders who filed within the window (falling back to
    the number of qualifying filings when `person` wasn't parseable on
    any of them); `total_value` is net BUY value minus SELL value, in
    the ticker's own reporting currency (same convention as insider_
    store.net_insider_value_12m()).

    `info`/`bundle` are accepted but unused here as of TASK 129 PART
    D5 (Director-directed, 30 Dec 2026) - kept for backward
    compatibility with existing callers (never removed from a public
    function's signature just because its own body no longer reads
    them). TASK 127 PART D5's own currency-mismatch heuristic
    (_is_foreign_private_issuer(), which `info` fed) wrongly cleared
    INFY - a genuine 20-F foreign private issuer that nonetheless
    REPORTS in USD, so that signal never fired for it. Replaced with
    SEC-filing-type detection instead (see insider_engine.is_foreign_
    private_issuer_sec()'s own docstring for the full root cause and
    design) - a company-level, cached fact that needs no per-call
    `info`/`bundle` at all.

    TASK 127 PART D4 (Director-directed, 30 Dec 2026): the main
    direction/count/value above covers ONLY directors and officers
    (US Form 4's own reportingOwnerRelationship flags, parsed by
    insider_engine.py's _parse_form4() - see insider_store.py's own
    is_ten_percent_owner column comment) - a reporting owner who is
    ONLY a 10% holder (never also a director/officer) is excluded from
    it and surfaced instead as `ten_percent_holder`, a _summarize_
    insider_rows()-shaped dict or None when there were none, so a
    passive index fund's trade (BLKB/SLDE/ACT, the Director's own live
    cases) never inflates the main company-insider figure. Every ASX
    3Y filing is already a director disclosure by definition (this
    module's own docstring), so `ten_percent_holder` is always None
    for market == "ASX" - the is_ten_percent_owner column is US/Form-4
    only, set by insider_engine.py's own parser."""
    market = market or _market_for_ticker(ticker)
    if market not in ("ASX", "US"):
        return None
    if market == "US" and insider_engine.is_foreign_private_issuer_sec(ticker):
        return None
    rows = insider_store.filings_for(ticker, months=4)
    cutoff = (datetime.datetime.now(timezone.utc) - timedelta(days=INSIDER_WINDOW_DAYS)).strftime("%Y-%m-%d")
    source_label = "ASX Appendix 3Y" if market == "ASX" else "US SEC Form 4"

    qualifying = []
    ten_pct_only = []
    for r in rows:
        if r.get("filed_at") is None or r["filed_at"][:10] < cutoff:
            continue
        if market == "ASX" and r.get("filing_type") != "3Y":
            continue
        if market == "US" and r.get("source") != "sec":
            continue
        if r.get("action") not in ("BUY", "SELL"):
            continue
        if market == "US" and r.get("is_ten_percent_owner"):
            ten_pct_only.append(r)
            continue
        qualifying.append(r)

    result = _summarize_insider_rows(qualifying, source_label)
    result["ten_percent_holder"] = (
        _summarize_insider_rows(ten_pct_only, source_label) if ten_pct_only else None)
    return result


def _fixed_costs_label(result):
    """Maps cyclical_gems_engine.check_operating_leverage()'s own
    returned dict to the Director's 4-band label - reads ONLY that
    function's own returned fields, never re-deriving or re-checking
    its internal avg_margin/pass logic a second way (its own "ok"
    gate already folds in the avg_margin > 0 guard, which a naive
    standalone incremental-margin-pct check would miss). Returns
    (label, reason, incremental_margin_cents) - the third value is
    None for FIXED_COSTS_NOT_MEASURABLE (there's no cents figure to
    show), and the SAME signed number already embedded in `reason`'s
    own prose otherwise (negative for FIXED_COSTS_PROFIT_FELL) - TASK
    138 PART C's own card chip ("Fixed costs: <band> (<N>c per $1)")
    reads this field directly rather than parsing it back out of the
    reason string."""
    if not result["measurable"]:
        return FIXED_COSTS_NOT_MEASURABLE, result["detail"], None
    incr = result["incremental_operating_margin_pct"]
    if result["pass"]:
        return FIXED_COSTS_HIGH, (
            f"High fixed costs - each extra $1 of sales added "
            f"~{incr:.0f}c of profit"), incr
    if incr < 0:
        return FIXED_COSTS_PROFIT_FELL, (
            f"Profit fell as sales rose - each extra $1 of sales "
            f"REDUCED profit by ~{abs(incr):.0f}c"), incr
    if incr >= 15:
        return FIXED_COSTS_MEDIUM, (
            f"Medium fixed costs - each extra $1 of sales added "
            f"~{incr:.0f}c of profit"), incr
    return FIXED_COSTS_LOW, (
        f"Low fixed costs - each extra $1 of sales added ~{incr:.0f}c of profit"), incr


def check_fixed_costs(ticker, as_of_date=None, bundle=None):
    """{"label", "reason", "incremental_margin_cents"} - label is one
    of FIXED_COSTS_HIGH/MEDIUM/LOW/PROFIT_FELL/NOT_MEASURABLE, reason
    is the Director's own plain-English one-liner, incremental_margin_
    cents (TASK 138 PART C, additive) is the SAME signed cents-per-$1
    figure `reason` already states in prose, as a plain number (None
    when NOT_MEASURABLE) - so a display caller never needs to regex-
    parse `reason` to get the number back out. `bundle` lets a caller
    that already fetched the fundamentals bundle (e.g. the batch admin
    check, avoiding one fetch per ticker twice) pass it straight in;
    otherwise this fetches it itself via fundamentals_data.get_bundle()
    (24h-cached, so this is cheap for a ticker the nightly scan already
    covers)."""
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
                "reason": f"Not measurable - error: {e}",
                "incremental_margin_cents": None}
    label, reason, cents = _fixed_costs_label(result)
    return {"label": label, "reason": reason, "incremental_margin_cents": cents}


def _series_by_date_any(df, candidates):
    """Like auto_compounder_engine.series_by_date(df, key), but tries
    each name in `candidates` in turn and returns the first non-empty
    result - for a row (accounts receivable/payable) that has no
    registered _ROW_ALIASES entry, so no literal key alone is
    guaranteed to match. Each candidate still goes through that one
    shared function's own existing exact-then-fuzzy-substring row
    matching - nothing new is added to auto_compounder_engine.py."""
    for name in candidates:
        result = ace.series_by_date(df, name)
        if result:
            return result
    return {}


# TASK 138 PART D (Director-directed, owner-approved, 31 Dec 2026):
# named so the Deep Dive's own scales note (card_extras_render.
# growth_economics_scales_note_html()) can read the SAME boundaries
# _capital_band_for_cents()/_payback_band_for_years() below actually
# use, rather than a second, hardcoded copy that could silently drift
# from these if either ever changes.
CAPITAL_BAND_LOW_MIN_CENTS = 15
CAPITAL_BAND_MEDIUM_MIN_CENTS = 50
CAPITAL_BAND_HIGH_MIN_CENTS = 100
PAYBACK_BAND_FAST_MIN_YEARS = 1
PAYBACK_BAND_MODERATE_MIN_YEARS = 3
PAYBACK_BAND_SLOW_MIN_YEARS = 5
PAYBACK_BAND_POOR_MIN_YEARS = 10


def _capital_band_for_cents(cents):
    """Very low/Low/Medium/High for a cents-per-$1 figure - half-open
    on the lower bound of each band, the Director's own stated
    boundaries (<15c / 15-50c / 50c-$1.00 / >$1.00)."""
    if cents < CAPITAL_BAND_LOW_MIN_CENTS:
        return CAPITAL_VERY_LOW
    if cents < CAPITAL_BAND_MEDIUM_MIN_CENTS:
        return CAPITAL_LOW
    if cents < CAPITAL_BAND_HIGH_MIN_CENTS:
        return CAPITAL_MEDIUM
    return CAPITAL_HIGH


def _capital_to_grow_reason(band, cents, released_capital):
    """The Director's own card-text pattern - the "(See's ~10c)" note
    is stated ONLY for the plain Very low case, never for the
    "growth released capital" special case (which has its own,
    different wording and shows the actual, possibly negative,
    figure instead)."""
    if released_capital:
        sign = "-" if cents < 0 else ""
        return f"Very low - growth released capital (~{sign}{abs(round(cents))}c)"
    if band == CAPITAL_VERY_LOW:
        return (f"Very low - each extra $1 of sales needed ~{round(cents)}c "
                f"of new capital (See's ~10c)")
    return f"{band} - each extra $1 of sales needed ~{round(cents)}c of new capital"


def _payback_band_for_years(years):
    """Very fast/Fast/Moderate/Slow/Poor - half-open on the lower bound
    of each band (<1yr / 1-3 / 3-5 / 5-10 / >10), the same half-open
    convention _capital_band_for_cents() already uses."""
    if years < PAYBACK_BAND_FAST_MIN_YEARS:
        return PAYBACK_VERY_FAST
    if years < PAYBACK_BAND_MODERATE_MIN_YEARS:
        return PAYBACK_FAST
    if years < PAYBACK_BAND_SLOW_MIN_YEARS:
        return PAYBACK_MODERATE
    if years < PAYBACK_BAND_POOR_MIN_YEARS:
        return PAYBACK_SLOW
    return PAYBACK_POOR


def _payback_reason(band, years, released_capital, not_paying_back):
    """TASK 123B Part B's own card-text pattern. `not_paying_back` and
    `released_capital` each carry their own fixed, literal wording per
    the Director's own spec - neither takes a numeric figure, unlike
    the plain-band case below."""
    if not_paying_back:
        return "Not paying back"
    if released_capital:
        return "Very fast - growth released capital"
    return f"{band} - growth paid back its capital in ~{years:.1f} years"


def _cascaded_not_measurable_payback(capital_reason):
    """A payback sub-dict for every "capital to grow isn't measurable"
    early-return path above (Payback needs the SAME earliest/latest FY
    NTA figures Part A computes, so it can never be measurable when
    Part A isn't)."""
    return {"years": None, "band": PAYBACK_NOT_MEASURABLE,
            "reason": f"Not measurable - capital to grow is not measurable ({capital_reason})"}


def _cascaded_not_measurable_extras(capital_reason):
    """{"payback", "growth", "cip_reported"} for every early-return
    "not measurable" path - Part C's own growth-investment flag needs
    the same earliest/latest FY data Part A computes, so it cascades
    the same way Payback already does."""
    return {
        "payback": _cascaded_not_measurable_payback(capital_reason),
        "growth": {"flag": False, "evidence": None},
        "cip_reported": False,
        "inventory_reported": False,
    }


def _fmt_millions(value):
    """"$400m" style - the Director's own evidence-text convention."""
    return f"${value / 1e6:.0f}m"


def _growth_investment_flag(capex_by_date, dep_by_date, cip_latest, net_ppe_latest):
    """TASK 123B Part C - (flag, evidence_or_None). Route 1: capex/
    depreciation >=2.0x in EACH of the latest 2 fiscal years that
    report BOTH (cash flow statement) - a single qualifying year is
    not enough, per the Director's own "in each of the latest 2
    fiscal years" wording. Route 2: construction in progress at the
    latest FY exceeds 10% of net PP&E at the latest FY. Either route
    alone sets the flag; evidence lists whichever route(s) actually
    fired, in that order, comma-joined. Never raises - absent/empty
    inputs simply mean that route doesn't fire."""
    evidence_parts = []

    cf_dates = sorted(
        d for d in capex_by_date
        if d in dep_by_date and capex_by_date[d] is not None and dep_by_date[d] is not None
    )
    latest_two = cf_dates[-2:]
    capex_route = False
    if len(latest_two) == 2:
        ratios = []
        for d in latest_two:
            dep = dep_by_date[d]
            if not dep:
                ratios = []
                break
            ratios.append(abs(capex_by_date[d]) / abs(dep))
        if ratios and all(r >= GROWTH_CAPEX_TO_DEPRECIATION_MIN for r in ratios):
            capex_route = True
            evidence_parts.append(f"capex {ratios[-1]:.1f}x depreciation")

    cip_route = False
    if net_ppe_latest:
        cip_pct = (cip_latest or 0.0) / net_ppe_latest
        if cip_pct > GROWTH_CIP_PCT_OF_NET_PPE_MIN:
            cip_route = True
            evidence_parts.append(f"{_fmt_millions(cip_latest)} being built")

    flag = capex_route or cip_route
    evidence = ", ".join(evidence_parts) if evidence_parts else None
    return flag, evidence


_PAYBACK_TOO_EARLY_BANDS = (PAYBACK_SLOW, PAYBACK_POOR, PAYBACK_NOT_PAYING_BACK)


def _apply_growth_flag_to_payback(raw_band, raw_reason, growth_flag):
    """TASK 123B Part C's own override of Payback's DISPLAYED band/
    reason - never its stored `years` figure, which the caller keeps
    unchanged regardless. Only applies to a MEASURABLE payback (never
    touches "Not measurable")."""
    if not growth_flag or raw_band == PAYBACK_NOT_MEASURABLE:
        return raw_band, raw_reason
    if raw_band in _PAYBACK_TOO_EARLY_BANDS:
        return PAYBACK_TOO_EARLY, "Too early - investment not yet producing"
    return raw_band, raw_reason + " - more investment underway"


def check_capital_to_grow(ticker, as_of_date=None, bundle=None):
    """TASK 123B Stage 1 - {"main_cents", "band", "reason",
    "first_half_cents", "second_half_cents", "trend", "acquisitions",
    "years", "payback"} on success. `payback` ({"years", "band",
    "reason"}) is ALWAYS present, even when the main capital-to-grow
    figure itself is Not measurable (Part B's own "payback" sub-dict
    then cascades to Not measurable too, via _cascaded_not_measurable_
    payback() - it needs the exact same earliest/latest FY NTA figures
    Part A computes, so it can never be measurable when Part A isn't).
    `years` is every common fiscal year's own {date, revenue,
    operating_profit, net_ppe, inventory, accounts_receivable,
    accounts_payable, nta} row, earliest first - kept for Stage 2's
    own Deep Dive table, unused by Stage 1's admin check itself.
    Never raises."""
    as_of_date = as_of_date or datetime.date.today()
    if isinstance(as_of_date, datetime.datetime):
        as_of_date = as_of_date.date()
    try:
        if bundle is None:
            bundle = fundamentals_data.get_bundle(ticker)
        as_of_bundle = cyclical_gems_engine._as_of_bundle(bundle, as_of_date)
        income, balance, info = (
            as_of_bundle.get("income"), as_of_bundle.get("balance"), as_of_bundle.get("info") or {})
        cashflow = as_of_bundle.get("cashflow")
        if income is None or balance is None or getattr(income, "empty", True) or getattr(balance, "empty", True):
            _reason = "Not measurable - insufficient statement data"
            return {"band": CAPITAL_NOT_MEASURABLE, "reason": _reason,
                    **_cascaded_not_measurable_extras(_reason)}

        if financials_classifier.is_financials(info, ticker=ticker):
            _reason = "Not measurable - bank/insurer"
            return {"band": CAPITAL_NOT_MEASURABLE, "reason": _reason,
                    **_cascaded_not_measurable_extras(_reason)}

        revenue_by_date = ace.series_by_date(income, "revenue")
        operating_income_by_date = ace.series_by_date(income, "operating_income")
        net_ppe_by_date = ace.series_by_date(balance, "net_ppe")
        inventory_by_date = ace.series_by_date(balance, "inventory")
        ar_by_date = _series_by_date_any(balance, _ACCOUNTS_RECEIVABLE_CANDIDATES)
        ap_by_date = _series_by_date_any(balance, _ACCOUNTS_PAYABLE_CANDIDATES)
        gwi_by_date = ace.series_by_date(balance, "goodwill_and_intangibles")
        # TASK 123B full spec - construction in progress (CIP) excluded
        # from NTA (not yet producing sales); a MISSING CIP row is NOT
        # a not-measurable reason, unlike the 4 required items below -
        # it's simply treated as 0 for every year, tracked separately
        # via `cip_reported` at the end.
        cip_by_date = _series_by_date_any(balance, _CIP_CANDIDATES)
        capex_by_date = ace.series_by_date(cashflow, "capex") if cashflow is not None else {}
        dep_by_date = (
            _series_by_date_any(cashflow, _DEPRECIATION_CASHFLOW_CANDIDATES) if cashflow is not None else {}
        )

        # TASK 127 PART D1 (Director-directed, 30 Dec 2026): a company
        # that reports no inventory AT ALL (software/service companies
        # such as ADBE/NOW/UBER/INTU/PEGA, per the Director's own 226-
        # company export) is not "not measurable" for lacking one -
        # inventory becomes 0 for every fiscal year, same treatment as
        # a missing construction-in-progress row above, tracked
        # separately via `inventory_reported`. Net PP&E/receivables/
        # payables are still REQUIRED - a company missing any of those
        # three stays not measurable, unchanged.
        inventory_reported = bool(inventory_by_date)

        for name, series in (
            ("net PP&E", net_ppe_by_date),
            ("accounts receivable", ar_by_date), ("accounts payable", ap_by_date),
        ):
            if not series:
                _reason = f"Not measurable - missing {name}"
                return {"band": CAPITAL_NOT_MEASURABLE, "reason": _reason,
                        **_cascaded_not_measurable_extras(_reason)}

        common_dates = sorted(
            d for d in revenue_by_date
            if d in net_ppe_by_date and d in ar_by_date and d in ap_by_date
            and (not inventory_reported or d in inventory_by_date)
            and revenue_by_date[d] is not None and net_ppe_by_date[d] is not None
            and (not inventory_reported or inventory_by_date[d] is not None)
            and ar_by_date[d] is not None and ap_by_date[d] is not None
        )
        common_dates = common_dates[-CAPITAL_TO_GROW_LOOKBACK_YEARS:]
        if len(common_dates) < 2:
            _reason = "Not measurable - fewer than 2 fiscal years on file with all required balance-sheet items"
            return {"band": CAPITAL_NOT_MEASURABLE, "reason": _reason,
                    **_cascaded_not_measurable_extras(_reason)}

        def cip(d):
            v = cip_by_date.get(d)
            return v if v is not None else 0.0

        def inventory(d):
            if not inventory_reported:
                return 0.0
            v = inventory_by_date.get(d)
            return v if v is not None else 0.0

        def nta(d):
            return net_ppe_by_date[d] - cip(d) + inventory(d) + ar_by_date[d] - ap_by_date[d]

        earliest, latest = common_dates[0], common_dates[-1]
        if (latest.year - earliest.year) < CAPITAL_TO_GROW_MIN_YEARS_APART:
            _reason = (f"Not measurable - fewer than {CAPITAL_TO_GROW_MIN_YEARS_APART} years apart "
                       f"({earliest.isoformat()} to {latest.isoformat()})")
            return {"band": CAPITAL_NOT_MEASURABLE, "reason": _reason,
                    **_cascaded_not_measurable_extras(_reason)}

        rev_earliest, rev_latest = revenue_by_date[earliest], revenue_by_date[latest]
        # TASK 127 PART D2 (Director-directed, 30 Dec 2026): a tiny
        # revenue change is a tiny denominator, which turns an
        # ordinary-sized NTA change into an absurd cents/$1 figure
        # (MGX.AX/GWA.AX/PBYI/NCK.AX/KGN.AX/TDW, all live cases the
        # Director named) - revenue growth under 10% of the starting
        # year is "Not measurable - sales barely grew", not a number,
        # whatever its own sign. This replaces the old "revenue flat or
        # down" check entirely - growth under 10% already covers flat
        # (0%) and down (negative) as its own subset.
        if rev_earliest <= 0 or (rev_latest - rev_earliest) < CAPITAL_TO_GROW_MIN_REVENUE_GROWTH_PCT * rev_earliest:
            _reason = "Not measurable - sales barely grew"
            return {"band": CAPITAL_NOT_MEASURABLE, "reason": _reason,
                    **_cascaded_not_measurable_extras(_reason)}

        main_ratio = (nta(latest) - nta(earliest)) / (rev_latest - rev_earliest)
        main_cents = main_ratio * 100
        released_capital = main_cents < 0
        band = CAPITAL_VERY_LOW if released_capital else _capital_band_for_cents(main_cents)
        reason = _capital_to_grow_reason(band, main_cents, released_capital)
        if not inventory_reported:
            reason += " - no inventory reported"

        mid_index = len(common_dates) // 2
        middle = common_dates[mid_index]

        def half_cents(d_from, d_to):
            # TASK 127 PART D2: a half whose own revenue grew less than
            # 10% shows "n/a" (None), same reasoning as the main figure
            # above - never a figure computed off a near-zero denominator.
            rev_from, rev_to = revenue_by_date[d_from], revenue_by_date[d_to]
            if rev_from <= 0 or (rev_to - rev_from) < CAPITAL_TO_GROW_MIN_REVENUE_GROWTH_PCT * rev_from:
                return None
            return ((nta(d_to) - nta(d_from)) / (rev_to - rev_from)) * 100

        first_half_cents = half_cents(earliest, middle) if middle != earliest else None
        second_half_cents = half_cents(middle, latest) if middle != latest else None

        trend = None
        if first_half_cents is not None and second_half_cents is not None:
            band1 = _capital_band_for_cents(first_half_cents) if first_half_cents >= 0 else CAPITAL_VERY_LOW
            band2 = _capital_band_for_cents(second_half_cents) if second_half_cents >= 0 else CAPITAL_VERY_LOW
            order1, order2 = _CAPITAL_BAND_ORDER[band1], _CAPITAL_BAND_ORDER[band2]
            if order2 > order1:
                trend = "getting heavier"
            elif order2 < order1:
                trend = "getting lighter"

        acquisitions = False
        if earliest in gwi_by_date and latest in gwi_by_date \
                and gwi_by_date[earliest] is not None and gwi_by_date[latest] is not None:
            gwi_delta = gwi_by_date[latest] - gwi_by_date[earliest]
            rev_delta = rev_latest - rev_earliest
            if rev_delta > 0 and gwi_delta > CAPITAL_ACQUISITION_GOODWILL_PCT_OF_REVENUE_DELTA * rev_delta:
                acquisitions = True

        # TASK 123B Part C - growth investment underway, computed
        # BEFORE Payback below so its override can be applied there.
        cip_reported = latest in cip_by_date and cip_by_date[latest] is not None
        growth_flag, growth_evidence = _growth_investment_flag(
            capex_by_date, dep_by_date, cip_by_date.get(latest), net_ppe_by_date[latest])
        if growth_flag:
            reason += " - growth investment underway"

        # TASK 123B Part B - Payback, using the SAME earliest/latest FY
        # as Part A above (never check_operating_leverage()'s own low/
        # high-REVENUE year selection, which can legitimately differ
        # from the earliest/latest chronological FY - that function is
        # left entirely unchanged by this task).
        op_earliest = operating_income_by_date.get(earliest)
        op_latest = operating_income_by_date.get(latest)
        if op_earliest is None or op_latest is None:
            payback = {"years": None, "band": PAYBACK_NOT_MEASURABLE,
                       "reason": "Not measurable - missing operating profit"}
        elif op_latest <= op_earliest:
            _band, _reason2 = _apply_growth_flag_to_payback(PAYBACK_NOT_PAYING_BACK, "Not paying back", growth_flag)
            payback = {"years": None, "band": _band, "reason": _reason2}
        else:
            payback_years = (nta(latest) - nta(earliest)) / (op_latest - op_earliest)
            payback_released_capital = payback_years < 0
            raw_band = PAYBACK_VERY_FAST if payback_released_capital else _payback_band_for_years(payback_years)
            raw_reason = _payback_reason(raw_band, payback_years, payback_released_capital, False)
            _band, _reason2 = _apply_growth_flag_to_payback(raw_band, raw_reason, growth_flag)
            payback = {"years": round(payback_years, 1), "band": _band, "reason": _reason2}

        years = [
            {"date": d.isoformat(), "revenue": revenue_by_date[d],
             "operating_profit": operating_income_by_date.get(d), "net_ppe": net_ppe_by_date[d],
             "construction_in_progress": cip_by_date.get(d),
             "inventory": inventory_by_date.get(d) if inventory_reported else 0.0,
             "accounts_receivable": ar_by_date[d], "accounts_payable": ap_by_date[d], "nta": nta(d),
             "capex": capex_by_date.get(d), "depreciation": dep_by_date.get(d)}
            for d in common_dates
        ]

        return {
            "main_cents": round(main_cents, 1), "band": band, "reason": reason,
            "first_half_cents": round(first_half_cents, 1) if first_half_cents is not None else None,
            "second_half_cents": round(second_half_cents, 1) if second_half_cents is not None else None,
            "trend": trend, "acquisitions": acquisitions, "years": years, "payback": payback,
            "growth": {"flag": growth_flag, "evidence": growth_evidence}, "cip_reported": cip_reported,
            "inventory_reported": inventory_reported,
        }
    except Exception as e:
        _reason = f"Not measurable - error: {e}"
        return {"band": CAPITAL_NOT_MEASURABLE, "reason": _reason,
                **_cascaded_not_measurable_extras(_reason)}


def check_company(ticker, market=None, as_of_date=None, bundle=None):
    """{"ticker", "insider", "fixed_costs", "capital_to_grow", "error"} -
    the combined Stage 1 check for one company. `insider` is check_
    insider_activity()'s own dict or None (unsupported market);
    `fixed_costs` is check_fixed_costs()'s own dict; `capital_to_grow`
    is check_capital_to_grow()'s own dict (TASK 123B); `error` is a
    string if the WHOLE check for this ticker failed outright (never
    raises - a bad ticker must never abort the admin panel's own
    full-roster loop)."""
    try:
        insider = check_insider_activity(ticker, market=market, bundle=bundle)
    except Exception as e:
        insider = None
        insider_error = str(e)
    else:
        insider_error = None
    fixed_costs = check_fixed_costs(ticker, as_of_date=as_of_date, bundle=bundle)
    capital_to_grow = check_capital_to_grow(ticker, as_of_date=as_of_date, bundle=bundle)
    error = insider_error
    return {
        "ticker": ticker, "insider": insider, "fixed_costs": fixed_costs,
        "capital_to_grow": capital_to_grow, "error": error,
    }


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
    "fixed_costs_measurable", "fixed_costs_not_measurable",
    "capital_very_low", "capital_low", "capital_medium", "capital_high",
    "capital_not_measurable", "capital_getting_heavier",
    "capital_getting_lighter", "capital_acquisitions",
    "payback_very_fast", "payback_fast", "payback_moderate",
    "payback_slow", "payback_poor", "payback_not_paying_back",
    "payback_too_early", "payback_not_measurable",
    "growth_flag", "cip_reported", "errors"} for the panel's own
    counts row. Never raises for a single ticker's own failure -
    check_company() already isolates that per-ticker, this function's
    own per-row save is wrapped too so one bad row (e.g. a DB hiccup)
    can't abort the whole run."""
    import card_extras_store
    roster = current_top200_roster()
    card_extras_store.clear_all()
    counts = {
        "total": len(roster), "insider_found": 0, "insider_not_applicable": 0,
        # TASK 127 PART D4/D5 (Director-directed, 30 Dec 2026).
        "insider_ten_percent_holder_only": 0,
        "fixed_costs_measurable": 0, "fixed_costs_not_measurable": 0,
        # TASK 127 PART D3.
        "fixed_costs_profit_fell": 0,
        "capital_very_low": 0, "capital_low": 0, "capital_medium": 0, "capital_high": 0,
        "capital_not_measurable": 0, "capital_getting_heavier": 0, "capital_getting_lighter": 0,
        "capital_acquisitions": 0,
        # TASK 127 PART D1.
        "capital_inventory_not_reported": 0,
        "payback_very_fast": 0, "payback_fast": 0, "payback_moderate": 0, "payback_slow": 0,
        "payback_poor": 0, "payback_not_paying_back": 0, "payback_too_early": 0,
        "payback_not_measurable": 0,
        "growth_flag": 0, "cip_reported": 0,
        "errors": 0,
    }
    _capital_band_count_key = {
        CAPITAL_VERY_LOW: "capital_very_low", CAPITAL_LOW: "capital_low",
        CAPITAL_MEDIUM: "capital_medium", CAPITAL_HIGH: "capital_high",
    }
    _payback_band_count_key = {
        PAYBACK_VERY_FAST: "payback_very_fast", PAYBACK_FAST: "payback_fast",
        PAYBACK_MODERATE: "payback_moderate", PAYBACK_SLOW: "payback_slow",
        PAYBACK_POOR: "payback_poor", PAYBACK_NOT_PAYING_BACK: "payback_not_paying_back",
        PAYBACK_TOO_EARLY: "payback_too_early",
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
        else:
            if result["insider"]["direction"] != "None":
                counts["insider_found"] += 1
            if result["insider"].get("ten_percent_holder"):
                counts["insider_ten_percent_holder_only"] += 1
        if result["fixed_costs"]["label"] == FIXED_COSTS_NOT_MEASURABLE:
            counts["fixed_costs_not_measurable"] += 1
        else:
            counts["fixed_costs_measurable"] += 1
            if result["fixed_costs"]["label"] == FIXED_COSTS_PROFIT_FELL:
                counts["fixed_costs_profit_fell"] += 1
        ctg = result["capital_to_grow"]
        if ctg["band"] == CAPITAL_NOT_MEASURABLE:
            counts["capital_not_measurable"] += 1
        else:
            counts[_capital_band_count_key[ctg["band"]]] += 1
            if ctg.get("trend") == "getting heavier":
                counts["capital_getting_heavier"] += 1
            elif ctg.get("trend") == "getting lighter":
                counts["capital_getting_lighter"] += 1
            if ctg.get("acquisitions"):
                counts["capital_acquisitions"] += 1
            if not ctg.get("inventory_reported"):
                counts["capital_inventory_not_reported"] += 1
        payback = ctg.get("payback") or {}
        if payback.get("band") == PAYBACK_NOT_MEASURABLE:
            counts["payback_not_measurable"] += 1
        else:
            counts[_payback_band_count_key[payback["band"]]] += 1
        if (ctg.get("growth") or {}).get("flag"):
            counts["growth_flag"] += 1
        if ctg.get("cip_reported"):
            counts["cip_reported"] += 1
    return counts


def run_nightly_check(bundles_by_ticker=None, log=print):
    """TASK 138 PART A (Director-directed, owner-approved, 31 Dec
    2026) - the nightly refresh, called once per night by the nightly
    scheduler's own card_extras job AFTER that night's Top 200 pool has
    been saved. Unlike run_full_check() (the owner's own "run now"
    admin button, which always fetches a fresh bundle per ticker via
    fundamentals_data.get_bundle() - a LIVE Yahoo price overlay on
    every single call, cached statements or not - and clears every
    stored row first), this NEVER makes an unconditional Yahoo call,
    per the Director's own 27 Sep 2026 nightly rule:

    `bundles_by_ticker` is {ticker: bundle} for every ticker this SAME
    night's nightly scan already has a statement bundle cached for -
    the caller builds this via fundamentals_data._read_cache(ticker)
    (a pure disk-cache read, zero network) for every current Top 200
    roster ticker, never fundamentals_data.get_bundle() itself. A
    ticker missing from `bundles_by_ticker`
    (this scan night never cached one, or it's already past the 24h
    TTL by the time this job runs) is left COMPLETELY UNTOUCHED - this
    function never calls check_company() for it at all, so its last
    stored result (however old) stays exactly as it was; it is never
    cleared (unlike run_full_check()'s own clear_all()).

    Insider activity is always re-checked for EVERY roster ticker
    regardless of bundle availability - check_insider_activity() reads
    insider_store.py directly (populated by insider_engine.py's own
    existing nightly SEC/ASX refresh elsewhere in the scheduler), never
    Yahoo, so there is no "no bundle" case for it to skip on; it is
    simply part of check_company()'s own combined result for whichever
    tickers DO have a bundle tonight.

    Returns {"total", "checked", "skipped"} - `checked` is how many
    tickers this run actually re-saved a result for, `skipped` is how
    many were left untouched for lack of a cached bundle. Never raises
    for a single ticker's own failure (check_company()/save_result()
    already isolate that, same as run_full_check() above)."""
    import card_extras_store
    bundles_by_ticker = bundles_by_ticker or {}
    roster = current_top200_roster()
    checked, skipped = 0, 0
    for row in roster:
        ticker = row.get("ticker")
        if not ticker:
            continue
        bundle = bundles_by_ticker.get(ticker)
        if bundle is None:
            skipped += 1
            continue
        result = check_company(ticker, bundle=bundle)
        try:
            card_extras_store.save_result(ticker, result)
        except Exception as e:
            log(f"[card_extras_engine] nightly: save_result failed for {ticker}: {e}")
            continue
        checked += 1
    log(f"[card_extras_engine] nightly check: {checked} checked, {skipped} skipped "
        f"(no cached bundle), {len(roster)} total")
    return {"total": len(roster), "checked": checked, "skipped": skipped}
