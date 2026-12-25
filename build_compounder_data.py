"""
Builds compounder_data.json from the source research workbook.

This can be run either way: as a standalone offline script (see the
command below), or live from the app's admin-only refresh panel, which
calls build() directly against an uploaded workbook. If a Railway Volume
is attached to the service (see _cp_data_dir() below), the rebuilt files
are written straight to it and survive redeploys/restarts on their own --
no further action needed. Without a volume, Railway's filesystem is
ephemeral, so whoever triggers a rebuild needs to download the resulting
compounder_data.json and commit/redeploy it for the update to survive the
app's next restart - see the admin panel's own docstring in app.py for
that flow.

    python3 build_compounder_data.py [path-to-xlsx]

Only the seven "Stock name in the watchlist" sheets between Stock Analysis
and Company Potential are read. For every metric column in those sheets
that Andrew himself attached an explanatory comment to in Excel, this
pulls: the header text, his comment, the cached value for every ticker
that has real data, and - where his comment actually spells out red/amber/
green style interpretation bands - a curated set of colour thresholds so
the app can colour-code the same way he does by eye in the spreadsheet.

Columns whose comment is purely explanatory (no numeric bands) are still
included so the app can show them as plain (uncoloured) numbers - nothing
gets invented that Andrew didn't already write down himself.
"""

import copy
import hashlib
import json
import os
import re
import sys
import threading
import uuid
from datetime import date, datetime, timezone

import openpyxl
from openpyxl.utils import get_column_letter, column_index_from_string

# TASK 78 (Director-directed, owner-approved, 23 Nov 2026): both module-
# level imports only - every real use is inside a function body below
# (never at module/import time), the same pattern auto_compounder_
# engine.py's own "import build_compounder_data" already uses, so the
# two modules importing each other never deadlocks regardless of which
# one a caller happens to import first.
import auto_compounder_engine
import exit_points
import fundamentals_data

DEFAULT_PATH = (
    "/mnt/user-data/uploads/Blogs and Dashboard Investment/"
    "Shares - Invested and Investigation - Rev 3 - SMSF.xlsx"
)
OUT_PATH = "compounder_data.json"


def _cp_data_dir():
    """Directory where the two persisted Rational Compounder files
    (compounder_data.json, company_potential_corrections.json) actually
    live at runtime. Prefers a Railway Volume if one is attached to this
    service -- Railway auto-sets RAILWAY_VOLUME_MOUNT_PATH the moment a
    volume is mounted, no code-side coordination needed -- so admin-panel
    rebuilds persist across redeploys/restarts on their own. Falls back to
    this file's own directory (the git-tracked copies) for local runs, the
    CLI usage below, or before a volume is attached."""
    return os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)


def _cp_seed_from_repo_if_missing(filename):
    """Mega-batch Part 9: neutralised - deliberately a no-op now.

    This used to copy a git-tracked seed copy of `filename` (living next
    to this script) onto a freshly-attached, empty volume, so the site
    didn't show blank data until the first rebuild. Owner decision: that
    seed was frozen mid-August and pre-dates real workbook corrections,
    so an empty volume seeding from it was WORSE than showing nothing -
    it silently presented stale numbers as current. The seed files
    themselves (compounder_data.json, company_potential_corrections.json)
    are deleted from the repo as part of this same change; every reader
    of either file (_load_compounder_data() below, auto_compounder_
    engine._reference_lookup(), blog_render._covered_tickers(),
    blog_store._covered_ticker_symbols(), server.py's _coverage()) already
    treats a missing file as "no data yet" and degrades to an empty/None
    result rather than crashing - see each of their own docstrings.

    Kept as a callable (rather than deleted outright) purely so every
    existing call site keeps working unchanged; it now does nothing at
    all. The admin rebuild/upload flow is completely unaffected - a
    rebuild writes a fresh file to the volume regardless of whether this
    function ever ran."""
    return

# Ticker column per sheet, and which rows currently hold real (non-error)
# stock data. Rows are 4, 5, 6, ... - extend this list as Andrew finishes
# researching more names; anything past the workbook's real rows is just
# skipped (formula errors / blanks) rather than erroring out.
TICKER_COL = {
    "Stock Analysis": 4,
    "IV2BV": 4,
    "Dividend Ratio": 4,
    "Earnings Analysis": 4,
    "Cost of Capital Analysis": 4,
    "Valuation": 5,
    "Company Potential": 2,
}
MAX_DATA_ROWS = 200  # scan this many rows per sheet looking for real tickers
HEADER_ROWS = {
    "Stock Analysis": [3],
    "IV2BV": [3],
    "Dividend Ratio": [3],
    "Earnings Analysis": [3],
    "Cost of Capital Analysis": [1, 3],
    "Valuation": [3],
    "Company Potential": [1, 2, 3],
}

# Section order + display names (dropdown 2), decided with Andrew - raw
# sheet names kept only as the internal lookup key.
SECTIONS = [
    ("Fundamentals", "Stock Analysis"),
    ("Value vs Book", "IV2BV"),
    ("Retained Earnings", "Dividend Ratio"),
    ("Earnings Trends", "Earnings Analysis"),
    ("Cost of Capital", "Cost of Capital Analysis"),
    ("Fair Value", "Valuation"),
    ("Company Potential", "Company Potential"),
]

# format: how to display the raw number
#   pct  -> value * 100, one decimal, "%"
#   x    -> two decimals, "x" suffix
#   num  -> plain number, comma thousands
#   cur  -> "$" + comma thousands (0 decimals if large, else 2)
#
# thresholds: list of (lo, hi, color, band_label) using the RAW value (same
# units as the sheet, e.g. 0.06 not 6). lo/hi = None means open-ended.
# color in {"red", "amber", "green", "blue"} - blue = the extra "very
# high / special" 4th tier a few of Andrew's comments use (Market Cap/NTA,
# Interest Coverage, Earning Yield, EV/FCF).
#
# Every band below is taken directly from the header comment Andrew wrote
# on that column - nothing here is an invented cutoff.
METRIC_META = {
    ("Stock Analysis", "O"): dict(format="pct", thresholds=[
        (None, 0.04, "red", "Expensive"),
        (0.04, 0.06, "amber", "Fair value"),
        (0.06, 0.08, "green", "Reasonably attractive"),
        (0.08, None, "blue", "Cheap (or risky)"),
    ]),
    ("Stock Analysis", "P"): dict(format="x", thresholds=[
        (None, 1, "amber", "Very cheap (or troubled)"),
        (1, 3, "green", "Reasonable / fair"),
        (3, 6, "amber", "Growth premium"),
        (6, None, "red", "Expensive"),
    ]),
    ("Stock Analysis", "R"): dict(format="cur"),
    ("Stock Analysis", "U"): dict(format="cur"),
    ("Stock Analysis", "V"): dict(format="cur"),
    ("Stock Analysis", "Z"): dict(format="cur"),
    ("Stock Analysis", "AA"): dict(format="x", thresholds=[
        (0.5, 1.5, "red", "Near/below tangible backing"),
        (1.5, 3.0, "amber", "Fairly valued, stable"),
        (3.0, 6.0, "green", "Premium, high quality"),
        (6.0, 15.0, "blue", "Very high (IP-driven / growth)"),
    ]),
    ("Stock Analysis", "AG"): dict(format="cur"),
    ("Stock Analysis", "AH"): dict(format="cur"),
    ("Stock Analysis", "AI"): dict(format="x", thresholds=[
        (None, 1.0, "red", "Extreme risk"),
        (1.0, 1.5, "red", "High risk"),
        (1.5, 3.0, "amber", "Thin buffer"),
        (3.0, 5.0, "green", "Comfortable coverage"),
        (5.0, None, "blue", "Very strong buffer"),
    ]),
    ("Stock Analysis", "AS"): dict(format="x", thresholds=[
        (0.5, None, "green", "Strong ability to cover debt"),
        (0.2, 0.5, "amber", "Moderate coverage"),
        (None, 0.2, "red", "Weak, higher risk"),
    ]),
    ("Stock Analysis", "AT"): dict(format="x", thresholds=[
        (None, 10, "blue", "Very cheap"),
        (10, 15, "green", "Attractive / good value"),
        (15, 20, "amber", "Fair / market level"),
        (20, None, "red", "Expensive"),
    ]),
    ("Stock Analysis", "AX"): dict(format="pct"),
    ("Stock Analysis", "AY"): dict(format="pct", thresholds=[
        (None, 0.03, "red", "Expensive, weak cash return"),
        (0.03, 0.06, "amber", "Fair value"),
        (0.06, None, "green", "Attractive, strong cash return"),
    ]),
    ("Stock Analysis", "AZ"): dict(format="pct", thresholds=[
        (None, 0.20, "green", "Stronger, tangible balance sheet"),
        (0.20, 0.50, "amber", "Balanced mix"),
        (0.50, None, "red", "Heavy reliance on intangibles"),
    ]),
    ("Stock Analysis", "BA"): dict(format="x", thresholds=[
        (None, 1.0, "green", "Undervalued"),
        (1.0, 2.0, "amber", "Fair value"),
        (2.0, None, "red", "Expensive"),
    ]),
    ("Stock Analysis", "BB"): dict(format="pct", thresholds=[
        (None, 0.05, "red", "Weak profitability"),
        (0.05, 0.10, "amber", "Moderate efficiency"),
        (0.10, None, "green", "Strong, high quality"),
    ]),
    ("Stock Analysis", "BC"): dict(format="pct", thresholds=[
        (None, 0.10, "red", "Weak / poor capital use"),
        (0.10, 0.15, "amber", "Decent"),
        (0.15, None, "green", "Strong shareholder returns"),
    ]),
    ("Stock Analysis", "BD"): dict(format="pct", thresholds=[
        (None, 0.10, "red", "Weak cost control"),
        (0.10, 0.15, "amber", "Healthy, not exceptional"),
        (0.15, None, "green", "Strong pricing power"),
    ]),
    ("Stock Analysis", "BE"): dict(format="x", thresholds=[
        (None, 15, "green", "Attractive"),
        (15, 25, "amber", "Fair valuation"),
        (25, None, "red", "Expensive"),
    ]),
    ("Stock Analysis", "BF"): dict(format="pct", thresholds=[
        (None, 0.10, "red", "Weak capital efficiency"),
        (0.10, 0.15, "amber", "Acceptable"),
        (0.15, None, "green", "Excellent capital allocation"),
    ]),
    ("Stock Analysis", "BG"): dict(format="pct", thresholds=[
        (None, 0.40, "green", "Low financial risk"),
        (0.40, 0.60, "amber", "Moderate leverage"),
        (0.60, None, "red", "High reliance on debt"),
    ]),
    ("Stock Analysis", "BH"): dict(format="x", thresholds=[
        (None, 0.7, "red", "Potential short-term cash risk"),
        (0.7, 1.0, "amber", "Acceptable but tight"),
        (1.0, None, "green", "Strong immediate liquidity"),
    ]),
    ("Stock Analysis", "BI"): dict(format="x", thresholds=[
        (None, 1.0, "red", "Liquidity risk"),
        (1.0, 1.5, "amber", "Adequate"),
        (1.5, None, "green", "Good liquidity"),
    ]),
    ("Stock Analysis", "BJ"): dict(format="x", thresholds=[
        (None, 1.0, "green", "Conservative financing"),
        (1.0, 1.5, "amber", "Balanced"),
        (1.5, None, "red", "Aggressive leverage"),
    ]),
    ("Stock Analysis", "CG"): dict(format="num"),
    # CH "Variance and Standard Deviation" intentionally dropped (Andrew's
    # call - the column mixes two stats into one text-ish cell and isn't
    # useful as a card); see EXCLUDE_COLUMNS below. TASK 100 (10 Dec
    # 2026, FIX - owner's header export): this entry used to exist here
    # (format="x") AND the sheet was also excluded at "CJ" - two
    # different, both-wrong column letters, caused by the exact same
    # kind of drift SHARE_PRICE_GROWTH_COLS had. The real "Variance and
    # Standard Deviation" header is at CH, which is now excluded below
    # instead of formatted here (CJ doesn't exist in the current sheet -
    # excluding it was always a no-op).

    ("IV2BV", "AP"): dict(format="x", thresholds=[
        (None, 1.5, "red", "Weak value creation"),
        (1.5, 3.0, "amber", "Moderate value creation"),
        (3.0, None, "green", "Strong economic value"),
    ]),

    ("Dividend Ratio", "AU"): dict(format="x"),
    ("Dividend Ratio", "CB"): dict(format="cur"),

    ("Earnings Analysis", "Z"): dict(format="pct"),
    ("Earnings Analysis", "AC"): dict(format="x"),
    ("Earnings Analysis", "AD"): dict(format="x"),
    ("Earnings Analysis", "AV"): dict(format="x"),
    ("Earnings Analysis", "AW"): dict(format="pct"),
    ("Earnings Analysis", "AX"): dict(format="num", thresholds=[
        (None, 20, "green", "Cheap on both earnings & assets"),
        (20, 60, "amber", "Normal / fair valuation"),
        (60, None, "red", "Expensive (double premium)"),
    ]),

    ("Cost of Capital Analysis", "AF"): dict(format="pct"),

    ("Valuation", "Q"): dict(format="x"),
    ("Valuation", "Z"): dict(format="cur"),
    ("Valuation", "AA"): dict(format="cur"),
    ("Valuation", "AB"): dict(format="pct"),
    ("Valuation", "AO"): dict(format="x"),
    ("Valuation", "BK"): dict(format="pct"),
    ("Valuation", "BP"): dict(format="pct"),
    ("Valuation", "DE"): dict(format="cur"),
}

# Company Potential is Munger/Buffett-style qualitative judgment (free text
# + a handful of Low/Medium/High ratings), not chartable market data - kept
# in the dropdown per Andrew's instruction, content is a later batch.

# Columns that DO have an Excel comment (so they'd normally be picked up
# automatically) but that Andrew asked to drop from the app entirely.
EXCLUDE_COLUMNS = {
    ("Stock Analysis", "CH"),  # "Variance and Standard Deviation" - not useful as a card
    # Workbook schema update (owner, 8 Sep): Cost of Capital Analysis's
    # new AK-AP columns (Market, Risk Free Rate, Country Risk Premium,
    # Beta, Cost of Equity CAPM, After-Tax Cost of Debt) get their OWN
    # dedicated "WACC build-up" pill-row (see WACC_BUILDUP_COLS and the
    # extraction further down in build()) rather than also appearing as
    # six more generic metric cards in the ordinary colour-coded/plain
    # grid - excluded here the same way CJ above is, so they render
    # exactly once, in the purpose-built block, not twice.
    ("Cost of Capital Analysis", "AK"), ("Cost of Capital Analysis", "AL"),
    ("Cost of Capital Analysis", "AM"), ("Cost of Capital Analysis", "AN"),
    ("Cost of Capital Analysis", "AO"), ("Cost of Capital Analysis", "AP"),
    # Part 31 (owner-reported, 1-line fix): AQ1 is the single min-
    # discount-rate-floor assumption constant (8%, one cell, not a
    # per-ticker column) - already read separately via
    # WACC_BUILDUP_ASSUMPTION_CELLS["min_discount_rate_floor"] = "AQ1"
    # and shown in the WACC assumptions caption. Its Excel comment on
    # AQ1 was otherwise still picked up by the generic commented-column
    # card scan, producing an empty "0.08 / N/A" card since the column
    # has no real per-row data - excluded here the same way AK-AP are.
    ("Cost of Capital Analysis", "AQ"),
}

# Andrew's follow-up: for the three "thin" sheets that only had 1-2
# commented columns (Value vs Book, Retained Earnings, Cost of Capital), also show
# the sheet's other headline numbers as plain (uncoloured) cards - he never
# wrote a comment/threshold on these, but they're clearly main data (share
# price, market cap, WACC's building blocks, etc.), not incidental. Where a
# header repeats across several years (Andrew keeps TTM + a few historical
# years side by side), only the first/most-recent (TTM) column is used here
# - the historical repeats feed the dedicated charts below instead.
#
# Stock Analysis (Fundamentals) follow-up: Andrew asked for Income Tax
# Expense and % Income Paid on Taxes to be added here too - neither had an
# Excel comment, but they're clearly main data alongside the rest of the
# "Other metrics" grid.
PLAIN_EXTRA = {
    "Stock Analysis": [
        ("AE", "cur"), ("AF", "pct"),
    ],
    "IV2BV": [
        ("F", "cur"), ("G", "cur"), ("H", "cur"), ("I", "cur"),
    ],
    "Dividend Ratio": [
        ("F", "cur"), ("G", "cur"), ("H", "cur"), ("I", "cur"),
        # BQ ("Retained Earnings (TTM)" = EPS - Dividend) is genuinely
        # currency-formatted ($0.00) in the workbook, not a percent - it
        # was mistagged "pct" here (importer error, not a workbook fact),
        # which the auto engine then inherited unquestioned. Fixed to
        # "cur" so future workbook rebuilds import it correctly.
        ("Y", "cur"), ("AJ", "cur"), ("BF", "pct"), ("BQ", "cur"),
    ],
    "Cost of Capital Analysis": [
        ("I", "cur"), ("M", "cur"), ("Q", "cur"), ("U", "cur"),
        ("Y", "pct"), ("AC", "cur"), ("AJ", "cur"),
        # Workbook schema update (owner, 8 Sep) threaded-comment guard
        # side effect: AF's header (row 1 AND row 3) carries a genuine
        # Excel "threaded" comment, which _is_threaded_comment_junk()
        # below now correctly treats as no comment at all (its raw text
        # is boilerplate, not Andrew's own words - see that function's
        # own docstring). AF already had its own METRIC_META entry
        # (format="pct") and already fed WACC_ROIC_COLS, so it was only
        # ever included in the metrics grid because of that now-filtered
        # comment - added here so the fix removes the garbage text
        # without also silently dropping the WACC card that was already
        # showing (the AF metrics tuple's own "pct" is redundant with
        # METRIC_META, which takes priority - kept for readability).
        ("AF", "pct"),
    ],
}

# Fundamentals follow-up: Andrew asked for a share price growth chart. The
# workbook already computes this itself (Stock Analysis, "Share Price
# Growth" row-2 category, one column per year) as (this year's avg price -
# last year's avg price) / last year's avg price - reusing it rather than
# deriving our own growth figure from the monthly Price Calc series.
#
# TASK 100 (Director-directed, owner-approved, 10 Dec 2026, FIX - owner-
# verified against the real workbook): this used to be a fixed BV..CE
# letter range (10 columns). The real sheet's "Share Price Growth" block
# starts at BU (row-2 label) with 9 year columns (2026 down to 2018, row
# 3), followed immediately by "10y Average"/"Covariance (SP500)" (CD/CE -
# neither a year) - the fixed range both MISSED 2026 (BU) and plotted CD/
# CE as if they were years, producing an absurd aggregate (owner-reported:
# "+6,361,560%" on the chart). _share_price_growth_columns() below finds
# the block by its own row-2 label instead, so it can never drift this
# way again even if the block moves or resizes.
def _share_price_growth_columns(ws_v, warnings):
    """Locates the Stock Analysis sheet's "Share Price Growth" block by
    its row-2 category label (never a fixed letter range or column
    count): the FIRST column whose row-2 text is "Share Price Growth",
    then every column to its right whose row-3 header is a 4-digit year,
    stopping at the first one that isn't (today that's CD, "10y
    Average" - but this never hardcodes that letter either, so a future
    resize/reorder of the block is handled automatically).

    Returns [] (and logs a warning) if the row-2 label can't be found at
    all, rather than silently building Share Price Growth data from the
    wrong columns."""
    start_col = None
    for c in range(1, ws_v.max_column + 1):
        v = ws_v.cell(row=2, column=c).value
        if isinstance(v, str) and v.strip() == "Share Price Growth":
            start_col = c
            break
    if start_col is None:
        warnings.append(
            "Stock Analysis 'Share Price Growth': couldn't find that row-2 category "
            "label anywhere in the sheet - no Share Price Growth chart data was built "
            "this run. If the label was renamed, this needs fixing in code to match."
        )
        return []
    cols = []
    c = start_col
    while True:
        v = ws_v.cell(row=3, column=c).value
        if not (isinstance(v, (str, int, float)) and re.fullmatch(r"\d{4}", str(v).strip())):
            break
        cols.append(get_column_letter(c))
        c += 1
    return cols

# Earnings Trends follow-up: two more reference lines for the PE Ratio by
# Year chart - "PE ratio (Current price to 3y average EPS)" (AV, already a
# plain card too) and the plain "PE Ratio Average" (AU, which had no Excel
# comment so was never shown anywhere before).
PE_RATIO_REF_COLS = {"avg_3y": "AV", "overall_avg": "AU"}

# Cost of Capital follow-up: WACC vs ROIC per period. Andrew's workbook
# tracks both across the same 4 periods (TTM, and 3 prior years) side by
# side - reusing those columns rather than inventing a different year set.
WACC_ROIC_COLS = {
    "wacc": ["AF", "AG", "AH", "AI"],
    "roic": ["Y", "Z", "AA", "AB"],
}

# Workbook schema update (owner, 8 Sep): Cost of Capital Analysis's new
# columns at the end - the per-company WACC build-up inputs, one column
# each, in the order Andrew described them. AK ("Market") is text (e.g.
# "US"/"AU"); AL-AP are numeric.
WACC_BUILDUP_COLS = {
    "market": "AK",
    "risk_free_rate": "AL",
    "country_risk_premium": "AM",
    "beta": "AN",
    "cost_of_equity_capm": "AO",
    "after_tax_cost_of_debt": "AP",
}

# The three single-cell (row-1-only, not per-company) assumption constants
# from the same schema update - read live every rebuild, never hardcoded,
# per the instruction's own explicit rule. AL1 is a FALLBACK (the per-row
# AL column above holds each company's own actual risk-free rate; AL1 is
# only what's used when a market isn't in the General!P11:S21 country
# table) - two different things sharing a column letter by coincidence of
# where Andrew put the constant, not a typo here.
WACC_BUILDUP_ASSUMPTION_CELLS = {
    "fallback_risk_free_rate": "AL1",
    "base_equity_risk_premium": "AO1",
    "min_discount_rate_floor": "AQ1",
}

# Fair Value follow-up: the key inputs behind each valuation method, shown
# under its bar. Traced from the same formulas as VALUATION_METHOD_COLS
# above (see that comment for the full derivation):
#   - PE Forward (J) = AA (Forecast EPS 5y) x AP (Actual P/E)
#   - PE Trailing (K) = AQ (EPS Diluted, i.e. trailing EPS) x AO (Average P/E)
#   - DCF (P) uses BO (Perpetual Rate) and BP (Owner Earnings Growth Rate,
#     i.e. the base-case growth assumption fed into the 10y FCF projection)
#   - Rational Compounder Method 10y (U, renamed from "Equity Method 10y"
#     per Andrew's request) uses CR (Equity Growth) and CT (the discount
#     rate used specifically in this calc, separate from BK's DCF discount
#     rate)
VALUATION_INPUT_COLS = {
    "pe_forward": [("Forecast EPS (5y)", "AA", "cur"), ("Actual P/E", "AP", "x")],
    "pe_trailing": [("EPS (Trailing/Diluted)", "AQ", "cur"), ("Average P/E", "AO", "x")],
    "dcf": [("Discount Rate", "BK", "pct"), ("Perpetual Rate", "BO", "pct"),
            ("Base Case Growth", "BP", "pct")],
    "equity_10y": [("Equity Growth", "CR", "pct"), ("Discount Rate (this calc)", "CT", "pct")],
}

# Company Potential follow-up: Andrew's free-text answers, grammar/spelling
# corrected while keeping his own writing voice (no rewrites, no content
# changes - see company_potential_corrections_log.txt for the original
# one-off pass). Keyed the same way as the workbook: {ticker: {column:
# {label, source_hash, text}}}. source_hash is a hash of the RAW text this
# correction was made from -- lets a later build tell "still the same
# answer, reuse the cached correction for free" apart from "Andrew edited
# this cell, needs a fresh AI pass" without re-billing for unchanged text
# every single rebuild. Entries from before this hash existed (the
# original AUB.AX/CSL.AX pass) are grandfathered in as trusted rather than
# re-corrected once, then get a hash stamped on first use so staleness
# detection works from then on.
CP_CORRECTIONS_PATH = os.path.join(_cp_data_dir(), "company_potential_corrections.json")

_CP_CORRECTION_MODEL = "claude-haiku-4-5"
_CP_CORRECTION_SYSTEM_PROMPT = (
    "You are a careful copy editor reviewing an individual investor's own "
    "private research notes on a stock. For each item in the JSON array "
    "below, fix ONLY clear spelling and grammar mistakes. Do NOT rewrite, "
    "rephrase, restructure, summarize, or change the meaning, opinions, "
    "conclusions, tone, or personal writing voice -- preserve the "
    "author's own style exactly, including any informal phrasing, as "
    "long as it's grammatically valid. If an item already has no errors, "
    "return it completely unchanged, word for word. Never add "
    "commentary, disclaimers, or anything not in the original text.\n\n"
    "Return ONLY a JSON array, the same length and order as the input, "
    "where each element is {\"key\": <key>, \"text\": <corrected text>}. "
    "No markdown code fences, no text before or after the JSON."
)


def _cp_text_hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _cp_load_corrections_cache():
    _cp_seed_from_repo_if_missing("company_potential_corrections.json")
    if not os.path.exists(CP_CORRECTIONS_PATH):
        return {}
    with open(CP_CORRECTIONS_PATH) as f:
        return json.load(f)


def _cp_save_corrections_cache(cache):
    with open(CP_CORRECTIONS_PATH, "w") as f:
        json.dump(cache, f, indent=1)


def _cp_correct_batch_via_ai(items, api_key, ticker, warnings):
    """items: [{"key", "label", "text"}, ...] for ONE ticker's free-text
    answers that need a fresh check (new or edited since the last cached
    correction). One API call per ticker, not per paragraph, to keep this
    cheap. Returns {key: corrected_text} -- falls back to each item's own
    raw text (never crashes the whole rebuild) if the package is missing,
    the call fails, or the model's response doesn't parse cleanly."""
    fallback = {it["key"]: it["text"] for it in items}
    try:
        import anthropic
    except ImportError:
        warnings.append(
            "Grammar check skipped: the 'anthropic' package isn't installed "
            "(add it to requirements.txt) - showing raw text instead."
        )
        return fallback
    try:
        client = anthropic.Anthropic(api_key=api_key)
        payload = [{"key": it["key"], "text": it["text"]} for it in items]
        resp = client.messages.create(
            model=_CP_CORRECTION_MODEL,
            max_tokens=8192,
            system=_CP_CORRECTION_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": json.dumps(payload)}],
        )
        raw = "".join(
            block.text for block in resp.content if getattr(block, "type", None) == "text"
        ).strip()
        if raw.startswith("```"):
            raw = raw.strip("`")
            if raw.lower().startswith("json"):
                raw = raw[4:]
            raw = raw.strip()
        parsed = json.loads(raw)
        result = dict(fallback)
        for entry in parsed:
            key = entry.get("key") if isinstance(entry, dict) else None
            text = entry.get("text") if isinstance(entry, dict) else None
            if key in result and isinstance(text, str) and text.strip():
                result[key] = text
        return result
    except Exception as exc:
        warnings.append(
            f"Grammar check failed for {ticker} ({exc}) - showing raw text instead."
        )
        return fallback


def _cp_apply_corrections(tkr, raw_items, cache, api_key, warnings):
    """raw_items: this ticker's free-text answers for the CURRENT build.
    Returns {key: text_to_use}, reusing a cached correction whenever the
    raw text's hash still matches what that correction was made from, and
    only calling the AI (one batched call) for genuinely new/changed text.
    With no api_key configured, new/changed text is left exactly as typed
    -- this feature is fully opt-in, same as the rest of the app's
    optional integrations."""
    ticker_cache = cache.get(tkr, {})
    result = {}
    to_correct = []
    for it in raw_items:
        h = _cp_text_hash(it["text"])
        cached_entry = ticker_cache.get(it["key"])
        if cached_entry and cached_entry.get("source_hash") == h:
            result[it["key"]] = cached_entry["text"]
        elif cached_entry and "source_hash" not in cached_entry:
            result[it["key"]] = cached_entry["text"]
            ticker_cache[it["key"]] = {
                "label": it["label"], "source_hash": h, "text": cached_entry["text"],
            }
        else:
            to_correct.append(it)

    if to_correct:
        if not api_key:
            for it in to_correct:
                result[it["key"]] = it["text"]
        else:
            corrected = _cp_correct_batch_via_ai(to_correct, api_key, tkr, warnings)
            for it in to_correct:
                text = corrected.get(it["key"], it["text"])
                result[it["key"]] = text
                ticker_cache[it["key"]] = {
                    "label": it["label"], "source_hash": _cp_text_hash(it["text"]), "text": text,
                }

    if ticker_cache:
        cache[tkr] = ticker_cache
    return result


# Value vs Book: Andrew asked for Intrinsic Value vs Book Value shown as an
# actual bar comparison (replacing the single IV/BV ratio gauge) so the
# value-creation gap is visible, not just a compressed multiple. TTM columns.
IV_BV_BAR_COLS = {"price": "F", "iv": "T", "bv": "AE"}

# Andrew's follow-up: IV/BV as a proper X=year, Y=IV/BV chart across every
# year he's modelled (AP=TTM down to AZ=2016), not just the current ratio.
IV_BV_SERIES_COLS = [
    "AP", "AQ", "AR", "AS", "AT", "AU", "AV", "AW", "AX", "AY", "AZ",
]

# Earnings Trends follow-up: three more year-series charts (EPS itself,
# EPS growth, and PE Ratio), plus a batch of plain summary figures that
# never had a comment but are clearly "main data" (10y/4y average earnings,
# max/min earnings, the SD figures, the two growth-rate summaries, and the
# plain PE Ratio Average). AC/AD (10y/4y AVG+SD) and AV/AW/AX stay handled
# by METRIC_META above as before.
EARNINGS_SERIES = {
    "eps": [get_column_letter(c) for c in range(11, 22)],       # K..U
    "eps_growth": [get_column_letter(c) for c in range(31, 41)],  # AE..AN
    "pe_ratio": [get_column_letter(c) for c in range(43, 47)],    # AQ..AT
}
EARNINGS_PLAIN_EXTRA = [
    ("V", "cur"), ("W", "cur"), ("X", "cur"), ("Y", "cur"),
    ("Z", "num"), ("AA", "cur"), ("AB", "cur"),
    ("AO", "pct"), ("AP", "pct"), ("AU", "x"),
]
PLAIN_EXTRA["Earnings Analysis"] = EARNINGS_PLAIN_EXTRA

# Fair Value follow-up: Andrew wants ONLY these four intrinsic-value methods
# (replacing the previous general metrics grid), compared against current
# price. None of the four have a comment in Excel, so column identity was
# worked out from the formulas themselves:
#   - PE Method (Forward) / (Trailing): J / K, direct EPS x multiple.
#   - "DCF": P "Buffet Share Price" - traced its formula back through CB
#     "Share Price Terminal" = SUM of BQ:CA (10 years of discounted Free
#     Cash Flow, columns "Discount Value Year 1..10", plus a terminal
#     value) / shares outstanding - a genuine discounted-cash-flow model.
#     (DE "Share Price 10Y" looked like a DCF candidate at first, but its
#     formula turned out to be the SAME calculation as U below, just before
#     currency conversion - not a distinct 4th method, so it's not used
#     here.)
#   - "My equity method 10y": U "Equity Method 10y" - a separate model
#     based on projected equity + earnings growth (see its own comment on
#     DE, which U is currency-converted from).
VALUATION_METHOD_COLS = {
    "price": "H", "pe_forward": "J", "pe_trailing": "K",
    "dcf": "P", "equity_10y": "U",
}

# Retained Earnings: Andrew's own workbook already computes a genuine "Value
# Created" test (Ben Graham/Buffett style: for every $1 of earnings
# retained, how much market cap value did that create) at four horizons.
# Never had a comment on it, but it's exactly the "value created" chart he
# asked for - surface it as a grouped bar (retained-earnings put in vs
# value created) rather than a plain metric card.
VALUE_CREATED_HORIZONS = [
    ("2Y", "CH", "CJ"),
    ("5Y", "CE", "CG"),
    ("10Y", "CB", "CD"),
    ("TTM", "CK", "CM"),
]

# ---- Company Potential follow-up ----
# Andrew: "the cells that have a drop down selection of high medium or low
# to be called directly" - these are the columns whose intended values are
# literally Low/Medium/High. "polarity" is only used to pick a colour and
# is a judgment call (documented in the README, not something Andrew
# specified per-column): good_high = High is green/good, good_low = Low is
# green/good, neutral = shown as a plain badge, no red/green judgment.
#
# Every entry is (fallback_letter, raw_header_text, display_label, ...).
# raw_header_text is the actual current header text from Andrew's sheet
# (typos and all) -- at build time this is used to FIND the column by its
# header, wherever it currently sits, so inserting/reordering columns
# doesn't silently misattribute data the way a bare fixed-letter lookup
# would. fallback_letter (today's known position) is only used if that
# header text can't be found, or matches more than one column -- see
# _cp_resolve_column(). display_label is what the app actually shows.
COMPANY_POTENTIAL_HML = [
    ("O", "Management Reputation", "Management Reputation", "good_high"),
    ("P", "Debt  Exposure", "Debt Exposure", "good_low"),
    ("Q", "Legal Exposure", "Legal Exposure", "good_low"),
    ("R", "Inflation Exposure", "Inflation Exposure", "good_low"),
    ("S", "Business Understanding", "Business Understanding", "good_high"),
    ("T", "Value Prospect", "Value Prospect", "good_high"),
    ("U", "Progress Prospect", "Progress Prospect", "good_high"),
    ("V", "Weath Prospect", "Wealth Prospect", "good_high"),
    ("AE", "Market Sentiment", "Market Sentiment", "neutral"),
    ("AK", "Risk", "Risk", "good_low"),
    ("AL", "Insights", "Insights", "good_high"),
    ("BC", "Stability of the Compnay within Industry. Quantity Vs Qualitative",
     "Stability within Industry", "good_high"),
    ("BL", "Do they have the ability to change product price without losing clients?",
     "Ability to Change Pricing", "good_high"),
    ("BP", "Market Activity", "Market Activity", "good_high"),
]

# Short Yes/No (or similarly terse) checks - kept separate from the H/M/L
# ratings above (different vocabulary) and from the long free-text answers
# below (these are one to few words, not paragraphs).
COMPANY_POTENTIAL_YESNO = [
    ("Y", "Is there public interest?", "Public interest?"),
    ("AC", "Ok when Inverted?", "OK when inverted?"),
    ("BB", "Great Company on a fair price", "Great company at a fair price?"),
    ("BF", "Any Shares Buyback/Shares Dilution?", "Any share buybacks?"),
    ("BH", "True Earnings?", "True earnings?"),
    ("BK", "Are fixed charges (i.e cost of production, bonds, preferred shares etc) "
     "high so it will magnify the earnings when increasing?", "High fixed charges?"),
    ("BM", "Will I Hold the Stock Through Bear Market", "Would hold through a bear market?"),
    ("BN", "Are the forecasted earnings possible, plausible and probable?",
     "Forecasted earnings possible/plausible/probable?"),
]

# "the wants with text to be merge in a few text boxes with the title and
# content that you see fit for the grouping" - Andrew's own column headers
# grouped into a handful of themed sections (my grouping call, not his).
# NOTE: AZ and BA are both literally headed "Tendencies Company 2" in the
# source sheet (Andrew's own duplicate, not a typo on my end) - header text
# alone can't tell them apart, so both fall back to their fixed letters and
# _cp_resolve_column() logs a warning about it rather than guessing.
COMPANY_POTENTIAL_TEXT_GROUPS = [
    ("The Business & Its Moat", [
        ("AG", "Market Reality", "Market Reality"),
        ("AH", "Challenges", "Challenges"),
        ("AP", "Tradeamrk Product", "Trademark Product / Differentiator"),
        ("AR", "Advanatge of Scale with no Burocracy and momentum?", "Advantage of Scale"),
        ("AS", "Is it specialised within its ecosystem? Does it have a good "
         "reputation in this secialization? Is it a predator?",
         "Specialised Within Its Ecosystem"),
        ("AT", "Circle of Competence", "Circle of Competence"),
        ("AW", "Big Wave to Ride", "Big Wave to Ride"),
        ("BO", "Source of Income?", "Source of Income"),
        ("BR", "Small and Promising or large and ordinary?",
         "Small & Promising, or Large & Ordinary"),
    ]),
    ("Risk & Inversion", [
        ("AB", "Invertion Angle", "Inversion Angle"),
        ("AF", "Breakeven Price", "Breakeven Price"),
        ("AI", "No Brainer Question for this Company?", "No Brainer Question"),
        ("AJ", "1 Foot Fence With Big Rewards on the other side?",
         "1 Foot Fence, Big Reward the Other Side"),
        ("AU", "Probability and decision investment trees", "Probability & Decision Trees"),
    ]),
    ("Psychology & Munger Tendencies", [
        ("AM", "Sauerkaraut effect?", "Sauerkraut Effect"),
        ("AN", "Lollapalooza effect?", "Lollapalooza Effect"),
        ("AO", "Ideology affected?", "Ideology Affected"),
        ("AQ", "What is Multidisciplinary Approach for this Company?ID the "
         "Disciplines that particpate in this business and its impact.",
         "Multidisciplinary Approach"),
        ("AV", "First Principles", "First Principles"),
        ("AX", "Tendencies Market/Product 1", "Tendencies - Market/Product 1"),
        ("AY", "Tendencies Market/Product 2", "Tendencies - Market/Product 2"),
        ("AZ", "Tendencies Company 2", "Tendencies - Company 1"),
        ("BA", "Tendencies Company 2", "Tendencies - Company 2"),
    ]),
    ("The Investment Case", [
        ("BD", "Why is a Good Investment? What is advantage over the others?",
         "Why Is This a Good Investment?"),
        ("BX", "Buffet Tenets", "Buffett Tenets"),
        ("BY", "Stock Vs Bond Comparison", "Stock vs Bond Comparison"),
        ("CA", "Which famous investor have invested in this stock?",
         "Which Famous Investors Hold This?"),
        ("BZ", "Have you done a chart analysis to determine entry and exit?", "Chart Analysis"),
        ("BV", "Investment Recommendation", "Investment Recommendation"),
        ("BS", "Speculation/Investment", "Speculation / Investment Type"),
        ("BQ", "Popular?", "Popular?"),
    ]),
    ("Financial Diligence", [
        ("BE", "Have you Checked the Taxes? Do they make sense?", "Have You Checked the Taxes?"),
        ("BJ", "Earning Forecast", "Earning Forecast"),
        ("BG", "If it were a Private Business How Will I Measure it?",
         "If a Private Business, How Would I Measure It?"),
    ]),
    ("Management & Context", [
        ("W", "CEO Time with Company", "CEO Time With Company"),
        ("X", "How old is the Business?", "How Old Is the Business?"),
        ("Z", "Competitors Analysis 1", "Competitors Analysis 1"),
        ("AA", "Competitors Analysis 2", "Competitors Analysis 2"),
        ("BW", "Empoyees", "Employees"),
    ]),
]


import re as _cp_re


def _cp_normalize_header(text):
    """Loose match: ignores case, whitespace and punctuation, so re-typing
    a header with different spacing or a trailing '?' still matches. NOT
    typo-tolerant on purpose -- a genuine rewording still falls through to
    the fallback-letter + warning path below rather than guessing."""
    return _cp_re.sub(r"[^a-z0-9]+", "", text.lower())


EXIT_GRADE_HEADER = "Exit grade"


def _is_exit_grade_header(sheet_name, header_text):
    return (sheet_name == "Company Potential"
            and _cp_normalize_header(header_text) == _cp_normalize_header(EXIT_GRADE_HEADER))


def _cp_header_letter_map(ws_c, sheet_name="Company Potential"):
    """Scan `sheet_name`'s own header rows (HEADER_ROWS[sheet_name]) once
    per build and return {normalized_header_text: [column_letters]} so
    columns below can be resolved by their actual current header text
    rather than assuming a fixed letter forever. A header can map to more
    than one letter (some sheets have a genuine duplicate) - callers
    decide what to do with that via _cp_resolve_column().

    TASK 100 (10 Dec 2026): generalized from Company-Potential-only (the
    `sheet_name` param, defaulting to "Company Potential", keeps every
    existing call site working unchanged) so the same header-driven
    lookup can be reused for Stock Analysis's own avg_10y column -
    see _share_price_growth_columns() just above for why fixed letters on
    that sheet specifically can't be trusted."""
    header_map = {}
    for c in range(1, ws_c.max_column + 1):
        letter = get_column_letter(c)
        header_text = None
        for hr in HEADER_ROWS[sheet_name]:
            v = ws_c.cell(row=hr, column=c).value
            if v not in (None, ""):
                header_text = str(v).strip()
        if header_text:
            header_map.setdefault(_cp_normalize_header(header_text), []).append(letter)
    return header_map


def _cp_resolve_column(header_map, fallback_letter, raw_header_text, field_label,
                        warnings, occurrence_index=0, sheet_name="Company Potential"):
    """Find `raw_header_text` in the CURRENT sheet and return whichever
    column it's in now (works even if columns were inserted/reordered
    since raw_header_text was last recorded).

    When the header text is genuinely duplicated (two+ columns share the
    exact same text -- e.g. "Tendencies Company 2" appearing twice),
    `occurrence_index` picks the Nth match left-to-right instead of
    blindly trusting a fixed fallback letter, which goes stale (and can
    point at a totally unrelated column) the moment columns shift.
    `occurrence_index` is each field's position among the OTHER
    same-titled fields in config declaration order, which matches how
    those duplicate headers are laid out left-to-right in the sheet.
    Still logs a warning either way, since a rename to make the headers
    unique is the only way to remove the guesswork entirely.

    Falls back to the last-known fixed letter -- and appends a
    human-readable warning -- when the header can't be found at all, so a
    genuine rename/deletion surfaces instead of silently reading the
    wrong (or now-missing) column.

    TASK 100 (10 Dec 2026): generalized from Company-Potential-only - the
    `sheet_name` param (default "Company Potential", so every existing
    call site's warnings read exactly as before) now names whichever
    sheet's own warnings these are, since this is reused for Stock
    Analysis's avg_10y too."""
    matches = header_map.get(_cp_normalize_header(raw_header_text), [])
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        if occurrence_index < len(matches):
            resolved = matches[occurrence_index]
            warnings.append(
                f"{sheet_name} '{field_label}': header text matches {len(matches)} "
                f"columns ({', '.join(matches)}) - used column {resolved} (position "
                f"{occurrence_index + 1} of {len(matches)} duplicates, left to right). "
                f"Give one of the duplicate headers a unique name to remove the "
                f"guesswork."
            )
            return resolved
        warnings.append(
            f"{sheet_name} '{field_label}': header text matches {len(matches)} "
            f"columns ({', '.join(matches)}) - used the last-known column "
            f"{fallback_letter}. Give one of the duplicate headers a unique name "
            f"to fix this."
        )
        return fallback_letter
    warnings.append(
        f"{sheet_name} '{field_label}': couldn't find its header "
        f"({raw_header_text!r}) anywhere in the sheet - used the last-known column "
        f"{fallback_letter} instead. If that header was renamed or the column was "
        f"deleted, this may now be reading the wrong data - worth checking."
    )
    return fallback_letter


# ---- Value vs Book follow-up (TASK 101, Director-directed, owner-
# approved, 10 Dec 2026) - FCF Growth and Book Value Growth by year,
# sourced from the owner's own IV2BV sheet instead of a fixed letter
# range, same "no fixed letters" discipline as the Stock Analysis fix
# this task's own spec references ("same approach as TASK 100"),
# implemented independently here since this task's own review branch
# doesn't carry TASK 100's not-yet-merged generalized helpers.
def _value_vs_book_growth_columns(ws_v, header_text, warnings):
    """Locates every IV2BV column whose row-3 header matches
    `header_text` ("Free Cash Flow" or "Book Value Per Share" - both
    repeat across all 11 of the sheet's TTM/2025..2016 columns, with
    row 2 carrying the varying period label - a DIFFERENT shape than
    Stock Analysis's own Share Price Growth block, where the row-2
    label is constant and row-3 varies by year).

    Returns [(period_label, column_letter), ...] in sheet order (left
    to right - TTM first, then descending years, matching how Andrew
    lays the block out). TASK 101b (11 Dec 2026, FIX): TTM is no
    longer dropped here - _value_vs_book_yoy_growth()'s own
    consecutive-pair loop already diffs each column against the NEXT
    one in this list, so leaving TTM in as the first entry makes that
    loop build a "TTM" bar (TTM vs the latest FY) for free, under the
    exact same skip rule as every other pair, with zero change to
    that function itself. Logs a warning (and returns []) if the
    header text isn't found on the sheet at all, rather than silently
    building growth data from the wrong columns."""
    target = _cp_normalize_header(header_text)
    out = []
    for c in range(1, ws_v.max_column + 1):
        header = None
        for hr in HEADER_ROWS["IV2BV"]:
            v = ws_v.cell(row=hr, column=c).value
            if v not in (None, ""):
                header = str(v).strip()
        if header is None or _cp_normalize_header(header) != target:
            continue
        period = ws_v.cell(row=2, column=c).value
        if period in (None, ""):
            continue
        out.append((str(period).strip(), get_column_letter(c)))
    if not out:
        warnings.append(
            f"IV2BV '{header_text}': couldn't find that header anywhere in the sheet - "
            f"no FCF/Book Value Growth chart data was built for it this run."
        )
    return out


def _value_vs_book_yoy_growth(ws_v, r, period_cols):
    """Builds year-over-year growth bars from `period_cols` ([(period_
    label, column_letter), ...], newest-first) - (v - v0) / abs(v0)
    for each consecutive pair, labeled by the NEWER item of the pair,
    same convention and {"years", "values"} newest-first output SHAPE
    as auto_compounder_engine._fcf_growth_entry()/_book_value_growth_
    entry() (the live-bundle version of this same chart), so
    compounder_ui._cp_fcf_growth_chart()/_cp_book_value_growth_chart()
    render either source unchanged, with no code change of their own.

    TASK 101b (11 Dec 2026, FIX): `period_cols` now carries TTM as its
    own first entry (_value_vs_book_growth_columns() no longer drops
    it) - this loop's own pair (TTM, latest FY) therefore builds a
    "TTM" bar (growth from the latest FY to the TTM column) under the
    exact same rule as every other pair below, with no special-casing
    needed here at all. A TTM period present in `period_cols` but with
    no actual value on this ticker's own row (the owner's workbook
    carries the column but left this cell blank) naturally produces no
    TTM bar either - v is None for that pair, same as any other missing
    value.

    TASK 101's own explicit rule (stricter than the live version's bare
    "if v0:" zero-only guard): skips a pair outright when either value
    is missing OR the EARLIER one is <= 0 - never guesses a growth
    direction off a missing/non-positive base year. Reused unchanged
    here for the TTM pair too: no TTM bar if the TTM value itself is
    missing, or if the latest FY's own value is missing or <= 0."""
    values = [_clean_num(ws_v.cell(row=r, column=column_index_from_string(c)).value)
              for _, c in period_cols]
    labels = [p for p, _ in period_cols]
    out_years, out_values = [], []
    for i in range(len(values) - 1):
        v, v0 = values[i], values[i + 1]
        if v is None or v0 is None or v0 <= 0:
            continue
        out_years.append(labels[i])
        out_values.append((v - v0) / abs(v0))
    if not out_years:
        return None
    return {"years": out_years, "values": out_values}


def _clean_num(v):
    if isinstance(v, (int, float)):
        return float(v)
    return None


def _clean_text(v):
    """Same "blank or Excel error string -> None, never invented" rule
    as _clean_num above, for the one new WACC build-up field (AK,
    "Market") that's text rather than a number - openpyxl's data_only
    cache returns an errored formula cell as the literal error string
    itself (e.g. "#NAME?", "#REF!", "#N/A"), always starting with "#",
    so that's the one thing this needs to additionally guard against
    that a genuine blank (None) doesn't already rule out."""
    if isinstance(v, str):
        s = v.strip()
        if s and not s.startswith("#"):
            return s
    return None


def _extract_comment_text(raw):
    """Mega-batch Part 31 fix (fundamentals cards all missing after Rev 3
    upload): this REPLACES the old _is_threaded_comment_junk(), which
    discarded EVERY threaded comment outright - including Andrew's own
    header comments, which is what made every comment-driven fundamentals
    card vanish after the 8 Sep workbook schema update. This is the ONE
    place in this file that reads cell.comment.text (see its call site in
    build() below, inside the loop that already runs over every column of
    every sheet in SECTIONS), so this is a global, all-sheets fix by
    construction - not something that needs repeating per sheet.

    Excel's newer "threaded" comments (as opposed to the older legacy Note
    type) come back from openpyxl as boilerplate wrapping whatever Andrew
    actually typed, confirmed verbatim against Andrew's real Rev 3
    workbook (mega-batch Part 31 Step 1, run before this function was
    written - never guessed):

        "[Threaded comment]\\n\\nYour version of Excel allows you to read
        this threaded comment; however, any edits to it will get removed
        if the file is opened in a newer version of Excel. Learn more:
        https://go.microsoft.com/fwlink/?linkid=870924\\n\\nComment:\\n
        " + <Andrew's own comment, exactly as typed> + optionally
        "\\nReply:\\n    " + <a reply thread - sometimes several,
        stacked - that is NOT Andrew's own header comment>.

    So: a raw comment with neither "[Threaded comment]" nor "Your version
    of Excel" in it carries no wrapper at all - it's an older legacy-style
    comment (Andrew's own workbook has these too, e.g. "ANDRES MORENO
    LARA:\\n..." on the Cost of Capital assumption cells) and is returned
    completely unchanged, exactly as before this guard ever existed.

    For a genuine threaded wrapper, Andrew's own words are the text
    between the "Comment:\\n    " marker and the first "Reply:" section
    (if any) - every Reply: section is dropped entirely, never risking
    misattributing someone else's reply as Andrew's own comment. The
    leading 4-space indentation Excel puts under "Comment:" is stripped;
    nothing else about Andrew's text is touched (case, punctuation,
    em-dashes, curly quotes, arrows, non-breaking spaces - all preserved
    byte-for-byte, never reworded or normalized).

    Returns None only when the wrapper is present but nothing usable can
    be found inside it (never fabricated, never guessed)."""
    if "[Threaded comment]" not in raw and "Your version of Excel" not in raw:
        return raw  # legacy-style comment - no wrapper, pass through unchanged
    marker = "Comment:\n"
    idx = raw.find(marker)
    if idx == -1:
        return None  # wrapper present but not in the shape we know how to parse
    body = raw[idx + len(marker):]
    if body.startswith("    "):
        body = body[4:]
    reply_idx = body.find("\nReply:")
    if reply_idx != -1:
        body = body[:reply_idx]
    body = body.rstrip("\n").rstrip()
    return body or None


def _iv_bv_vs_price_for_upload(ticker, years, ratios, price_history_entry):
    """Uploaded-page data for the "IV/BV vs Share Price, indexed" chart
    (TASK 78, Director-directed, owner-approved, 23 Nov 2026 - "the
    owner changed his mind: he wants it on every uploaded company too",
    extending TASK 76's Auto-only chart). Reuses auto_compounder_
    engine._iv_bv_vs_price_core() - the SAME period-generation/
    averaging/labeling/serialisation logic Auto pages use for this
    chart, never a second copy - built from different inputs than Auto:

      - IV/BV per fiscal year: `years`/`ratios`, the SAME IV2BV-sheet
        series already read into iv_bv_series above (sheet year label
        Y = the fiscal year ENDING in calendar year Y - matches auto_
        compounder_engine's own year-keying convention exactly). No
        recalculation.
      - Share price per reporting period: `price_history_entry` (the
        SAME Fundamentals price_history dict already loaded per ticker
        above, {"dates": [...monthly ISO strings...], "prices": [...]})
        - never Yahoo's prices_10y. A reporting period with no monthly
          price in the SHEET'S OWN history is skipped entirely, exactly
          like Auto's "skip, don't invent" rule - never filled from
          Yahoo or any other source.
      - FY end month/day + reporting cadence, and ONLY those two facts
        (no other bundle data - no Yahoo prices, no Yahoo IV/BV, on
        this page), read from this ticker's CACHED fundamentals bundle
        (fundamentals_data.get_bundle(), 24h-cached - a plain network
        fetch only on a true cache miss) via the exact same auto_
        compounder_engine._statement_col_dates()/_iv_bv_vs_price_
        reporting_cadence() calls (and the SAME .AX/.NZ/.L-vs-other
        fallback) the Auto side itself uses. Applied to EVERY sheet
        year label - the sheet can (and often does) cover years
        Yahoo's own statement history doesn't reach at all; that is
        the whole point of offering this chart on uploaded pages too.

    Returns {"no_chart_reason": "FY end date not available for this
    ticker"} when this ticker's bundle can't be fetched at all, or its
    income statement has no resolvable fiscal year end whatsoever (item
    2d of the Director's own instruction) - compounder_ui._cp_iv_bv_vs_
    price_chart() shows that exact one-line caption. Returns None (no
    chart, no caption - nothing to show) when there's no usable fiscal-
    year point at all, or when auto_compounder_engine._iv_bv_vs_price_
    core() itself has nothing to show (e.g. no reporting period has any
    monthly price to average)."""
    bundle = fundamentals_data.get_bundle(ticker)
    income_dates = auto_compounder_engine._statement_col_dates(
        (bundle or {}).get("income")) if bundle else []
    if not bundle or not income_dates:
        return {"no_chart_reason": "FY end date not available for this ticker"}

    anchor = income_dates[0][1]
    cadence = auto_compounder_engine._iv_bv_vs_price_reporting_cadence(bundle, ticker)

    fy_points = []
    ttm_ratio = None
    for y, r in zip(years, ratios):
        if y.upper().startswith("TTM"):
            ttm_ratio = r
            continue
        try:
            fy_date = date(int(y), anchor.month, anchor.day)
        except (TypeError, ValueError):
            continue  # unparseable year label, or an unresolvable FY-end
            # calendar date for it (e.g. 29 Feb in a non-leap year) -
            # skipped, never a fabricated/clamped date.
        fy_points.append({"date": fy_date, "label": f"FY{y}", "ratio": r})
    fy_points.sort(key=lambda pt: pt["date"])
    if not fy_points:
        return None

    monthly_dates, monthly_prices = [], []
    for _s, _p in zip(
        (price_history_entry or {}).get("dates") or [],
        (price_history_entry or {}).get("prices") or [],
    ):
        try:
            monthly_dates.append(date.fromisoformat(_s[:10]))
            monthly_prices.append(_p)
        except (ValueError, TypeError):
            continue

    return auto_compounder_engine._iv_bv_vs_price_core(
        fy_points, ttm_ratio, anchor, cadence, monthly_dates, monthly_prices)


def build(path, anthropic_api_key=None):
    """anthropic_api_key: enables the live Company Potential grammar/wording
    check (see _cp_correct_batch_via_ai) when set, either passed explicitly
    or via the ANTHROPIC_API_KEY environment variable. Entirely optional --
    with no key available (the default for a plain `python3
    build_compounder_data.py` run, or before it's configured on Railway),
    Company Potential text is shown exactly as typed, same as every other
    optional integration in this app (NewsAPI, Wisesheets, etc.)."""
    anthropic_api_key = (anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY", "")).strip() or None
    wb_c = openpyxl.load_workbook(path, data_only=False)  # comments
    wb_v = openpyxl.load_workbook(path, data_only=True)   # cached values

    out = {"generated_at": datetime.now(timezone.utc).isoformat(), "tickers": {}, "sections": {}}
    # TASK 100/101 (10 Dec 2026): moved up from just before Company
    # Potential's own header resolution so Stock Analysis's header-driven
    # lookups (avg_10y, Share Price Growth - TASK 100) and the Value vs
    # Book growth charts' own header-driven lookup (below - TASK 101) can
    # both log into the SAME list.
    build_warnings = out.setdefault("build_warnings", [])

    # Ticker universe + basic identity, from Stock Analysis (widest sheet).
    ws_c = wb_c["Stock Analysis"]
    ws_v = wb_v["Stock Analysis"]
    tickers = []
    for r in range(4, min(ws_v.max_row, MAX_DATA_ROWS) + 1):
        tkr = ws_v.cell(row=r, column=4).value
        if isinstance(tkr, str) and tkr.strip() and "VALUE" not in tkr and "#" not in tkr:
            industry = ws_v.cell(row=r, column=5).value
            ceo = ws_v.cell(row=r, column=6).value
            out["tickers"][tkr] = {
                "industry": industry if isinstance(industry, str) else None,
                "ceo": ceo if isinstance(ceo, str) else None,
                "row": r,
            }
            tickers.append(tkr)

    row_for_ticker_by_sheet = {}  # cached for the price/IV-BV/value-created extras below

    for section_label, sheet_name in SECTIONS:
        wsc = wb_c[sheet_name]
        wsv = wb_v[sheet_name]
        tcol = TICKER_COL[sheet_name]
        # map ticker -> row within THIS sheet (rows line up 1:1 with Stock
        # Analysis for every sheet in this workbook, but look it up fresh
        # in case a sheet is missing a row for some ticker).
        row_for_ticker = {}
        for r in range(4, min(wsv.max_row, MAX_DATA_ROWS) + 1):
            tkr = wsv.cell(row=r, column=tcol).value
            if isinstance(tkr, str) and tkr in out["tickers"]:
                row_for_ticker[tkr] = r
        row_for_ticker_by_sheet[sheet_name] = row_for_ticker

        plain_extra_cols = {col: fmt for col, fmt in PLAIN_EXTRA.get(sheet_name, [])}

        metrics = []
        max_col = wsc.max_column
        for c in range(1, max_col + 1):
            letter = get_column_letter(c)
            if (sheet_name, letter) in EXCLUDE_COLUMNS:
                continue
            header_text, comment_text = None, None
            for hr in HEADER_ROWS[sheet_name]:
                cell = wsc.cell(row=hr, column=c)
                if cell.value not in (None, ""):
                    header_text = str(cell.value).strip()
                if cell.comment is not None:
                    _raw_comment = cell.comment.text.strip()
                    # Mega-batch Part 31 fix: extract Andrew's own text
                    # from Excel's threaded-comment wrapper (or pass a
                    # legacy-style comment through unchanged) rather than
                    # discarding every threaded comment outright - see
                    # _extract_comment_text()'s own docstring. A None
                    # result (nothing extractable) on one header row is
                    # simply skipped (never assigned to comment_text)
                    # rather than overwriting whatever a DIFFERENT header
                    # row for this same column already set - so a genuine
                    # comment on one row survives even if another row for
                    # the same column has no usable comment. Applies on
                    # every sheet (this loop already runs over all of
                    # them, not just Cost of Capital Analysis).
                    _extracted = _extract_comment_text(_raw_comment)
                    if _extracted is not None:
                        comment_text = _extracted
            is_plain_extra = letter in plain_extra_cols
            if comment_text is None and not is_plain_extra:
                continue  # only the columns Andrew himself annotated (+ curated extras)
            if header_text is None:
                continue
            if c == tcol:
                continue  # skip the ticker column itself
            if _is_exit_grade_header(sheet_name, header_text):
                continue  # owner-only (TASK 112) - never an ordinary metric

            meta = METRIC_META.get((sheet_name, letter))
            if sheet_name == "Company Potential":
                fmt = "text"
                thresholds = None
            elif meta is not None:
                fmt = meta.get("format", "num")
                thresholds = meta.get("thresholds")
            elif is_plain_extra:
                fmt, thresholds = plain_extra_cols[letter], None
                # disambiguate repeated headers (e.g. 4 "Market Cap" columns)
                # with the period row Andrew put above the header (TTM, 2025...)
                period = wsv.cell(row=2, column=c).value
                if period not in (None, ""):
                    header_text = f"{header_text} ({period})"
            else:
                fmt, thresholds = "num", None

            values = {}
            for tkr, r in row_for_ticker.items():
                raw = wsv.cell(row=r, column=c).value
                if fmt == "text":
                    values[tkr] = raw if isinstance(raw, str) and raw.strip() else None
                else:
                    values[tkr] = _clean_num(raw)

            metrics.append({
                "key": letter,
                "label": header_text,
                "comment": comment_text or "",
                "format": fmt,
                "thresholds": thresholds,
                "values": values,
            })

        out["sections"][section_label] = {"sheet": sheet_name, "metrics": metrics}

    # ---- Fundamentals: price history + Andrew's own "10y Average" line ----
    # TASK 100 (10 Dec 2026, FIX): avg_10y used to read a fixed "CF" -
    # that's "Correlation (SP500)" in the real sheet, not "10y Average"
    # (the fixed-letter assumption drifted - see _share_price_growth_
    # columns()'s own docstring above for the matching Share Price Growth
    # bug). Resolved by header text instead, via the same mechanism
    # Company Potential already uses - falls back to "CD" (today's real
    # column) with a logged warning if the header can't be found at all,
    # never silently misreading a different column again.
    sa_header_map = _cp_header_letter_map(ws_v, sheet_name="Stock Analysis")
    avg_10y_col = _cp_resolve_column(
        sa_header_map, "CD", "10y Average", "avg_10y", build_warnings,
        sheet_name="Stock Analysis")
    avg_10y_col_idx = column_index_from_string(avg_10y_col)

    sa_rows = row_for_ticker_by_sheet["Stock Analysis"]
    ws_price = wb_v["Price Calc"]
    price_history = {}
    for tkr, sa_row in sa_rows.items():
        pc_row = sa_row - 1  # Price Calc rows are Stock Analysis rows, offset by 1
        dates, prices = [], []
        for c in range(2, 123):  # B..DR - the monthly price columns
            d = ws_price.cell(row=2, column=c).value
            p = ws_price.cell(row=pc_row, column=c).value
            p = _clean_num(p)
            if d is not None and p is not None:
                dates.append(d.isoformat() if hasattr(d, "isoformat") else str(d))
                prices.append(p)
        avg_10y = _clean_num(ws_v.cell(row=sa_row, column=avg_10y_col_idx).value)
        if dates:
            price_history[tkr] = {"dates": dates, "prices": prices, "avg_10y": avg_10y}
    out["sections"]["Fundamentals"]["price_history"] = price_history

    # ---- Fundamentals follow-up: Share Price Growth by year ----
    share_price_growth_cols = _share_price_growth_columns(ws_v, build_warnings)
    share_price_growth = {}
    for tkr, sa_row in sa_rows.items():
        years, values_ = [], []
        for col in share_price_growth_cols:
            c = column_index_from_string(col)
            period = ws_v.cell(row=3, column=c).value
            val = _clean_num(ws_v.cell(row=sa_row, column=c).value)
            if period not in (None, "") and val is not None:
                years.append(str(period))
                values_.append(val)
        if years:
            share_price_growth[tkr] = {"years": years, "values": values_}
    out["sections"]["Fundamentals"]["share_price_growth"] = share_price_growth

    # ---- Value vs Book: IV vs BV vs current price, as an actual comparison
    # (Andrew asked for this to replace the single IV/BV ratio gauge) ----
    iv2bv_rows = row_for_ticker_by_sheet.get("IV2BV", {})
    ws_iv2bv = wb_v["IV2BV"]
    iv_bv_bar = {}
    for tkr, r in iv2bv_rows.items():
        entry = {}
        for key, col in IV_BV_BAR_COLS.items():
            entry[key] = _clean_num(ws_iv2bv.cell(row=r, column=column_index_from_string(col)).value)
        if any(v is not None for v in entry.values()):
            iv_bv_bar[tkr] = entry
    out["sections"]["Value vs Book"]["iv_bv_bar"] = iv_bv_bar

    # ---- Value vs Book follow-up: IV/BV across every modelled year
    # (X=year, Y=IV/BV), not just the current ratio ----
    iv_bv_series = {}
    iv_bv_vs_price = {}
    for tkr, r in iv2bv_rows.items():
        years, ratios = [], []
        for col in IV_BV_SERIES_COLS:
            c = column_index_from_string(col)
            period = ws_iv2bv.cell(row=2, column=c).value
            ratio = _clean_num(ws_iv2bv.cell(row=r, column=c).value)
            if period not in (None, "") and ratio is not None:
                years.append(str(period))
                ratios.append(ratio)
        if years:
            iv_bv_series[tkr] = {"years": years, "ratios": ratios}
            # TASK 78 (Director-directed, owner-approved, 23 Nov 2026):
            # "IV/BV vs Share Price, indexed" chart data for THIS
            # uploaded ticker - see _iv_bv_vs_price_for_upload()'s own
            # docstring for exactly what it does and doesn't read.
            _ivbv_price = _iv_bv_vs_price_for_upload(tkr, years, ratios, price_history.get(tkr))
            if _ivbv_price:
                iv_bv_vs_price[tkr] = _ivbv_price
    out["sections"]["Value vs Book"]["iv_bv_series"] = iv_bv_series
    out["sections"]["Value vs Book"]["iv_bv_vs_price"] = iv_bv_vs_price

    # ---- Value vs Book follow-up (TASK 101, 10 Dec 2026): FCF Growth and
    # Book Value Growth by year - the SAME charts/colours/captions the
    # live (auto) pages already show for these two (compounder_ui.
    # _cp_fcf_growth_chart()/_cp_book_value_growth_chart(), fed by auto_
    # compounder_engine._fcf_growth_entry()/_book_value_growth_entry()
    # there), now also built for uploaded Research tickers from the
    # owner's own workbook instead of a live Yahoo bundle. ----
    fcf_period_cols = _value_vs_book_growth_columns(ws_iv2bv, "Free Cash Flow", build_warnings)
    bvps_period_cols = _value_vs_book_growth_columns(ws_iv2bv, "Book Value Per Share", build_warnings)
    fcf_growth = {}
    book_value_growth = {}
    for tkr, r in iv2bv_rows.items():
        entry = _value_vs_book_yoy_growth(ws_iv2bv, r, fcf_period_cols)
        if entry:
            fcf_growth[tkr] = entry
        entry = _value_vs_book_yoy_growth(ws_iv2bv, r, bvps_period_cols)
        if entry:
            book_value_growth[tkr] = entry
    out["sections"]["Value vs Book"]["fcf_growth"] = fcf_growth
    out["sections"]["Value vs Book"]["book_value_growth"] = book_value_growth

    # ---- Earnings Trends follow-up: EPS, EPS Growth, and PE Ratio across
    # every modelled year ----
    ea_rows = row_for_ticker_by_sheet.get("Earnings Analysis", {})
    ws_ea = wb_v["Earnings Analysis"]
    earnings_series = {}
    for tkr, r in ea_rows.items():
        series_out = {}
        for series_key, cols in EARNINGS_SERIES.items():
            years, values_ = [], []
            for col in cols:
                c = column_index_from_string(col)
                period = ws_ea.cell(row=2, column=c).value
                val = _clean_num(ws_ea.cell(row=r, column=c).value)
                if period not in (None, "") and val is not None:
                    years.append(str(period))
                    values_.append(val)
            if years:
                series_out[series_key] = {"years": years, "values": values_}
        if series_out:
            earnings_series[tkr] = series_out
    out["sections"]["Earnings Trends"]["series"] = earnings_series

    # ---- Earnings Trends follow-up: PE ratio reference lines (current
    # price / 3y average EPS, and the plain PE Ratio Average) for the PE
    # Ratio by Year chart ----
    pe_ratio_refs = {}
    for tkr, r in ea_rows.items():
        entry = {}
        for key, col in PE_RATIO_REF_COLS.items():
            entry[key] = _clean_num(ws_ea.cell(row=r, column=column_index_from_string(col)).value)
        if any(v is not None for v in entry.values()):
            pe_ratio_refs[tkr] = entry
    out["sections"]["Earnings Trends"]["pe_ratio_refs"] = pe_ratio_refs

    # ---- Fair Value follow-up: ONLY the 4 intrinsic-value methods Andrew
    # asked for, compared against current price ----
    val_rows = row_for_ticker_by_sheet.get("Valuation", {})
    ws_val = wb_v["Valuation"]
    valuation_methods = {}
    for tkr, r in val_rows.items():
        entry = {}
        for key, col in VALUATION_METHOD_COLS.items():
            entry[key] = _clean_num(ws_val.cell(row=r, column=column_index_from_string(col)).value)
        if any(v is not None for v in entry.values()):
            valuation_methods[tkr] = entry
    out["sections"]["Fair Value"]["valuation_methods"] = valuation_methods

    # ---- Fair Value follow-up: the key inputs behind each method, to show
    # under its bar (see VALUATION_INPUT_COLS above for the derivation) ----
    valuation_inputs = {}
    for tkr, r in val_rows.items():
        entry = {}
        for method_key, inputs in VALUATION_INPUT_COLS.items():
            items = []
            for label, col, fmt in inputs:
                val = _clean_num(ws_val.cell(row=r, column=column_index_from_string(col)).value)
                if val is not None:
                    items.append({"label": label, "value": val, "format": fmt})
            if items:
                entry[method_key] = items
        if entry:
            valuation_inputs[tkr] = entry
    out["sections"]["Fair Value"]["valuation_inputs"] = valuation_inputs

    # ---- Cost of Capital follow-up: WACC vs ROIC per period, as a grouped
    # bar chart ----
    coc_rows = row_for_ticker_by_sheet.get("Cost of Capital Analysis", {})
    ws_coc = wb_v["Cost of Capital Analysis"]
    wacc_roic_series = {}
    for tkr, r in coc_rows.items():
        series_out = {}
        for series_key, cols in WACC_ROIC_COLS.items():
            periods, values_ = [], []
            for col in cols:
                c = column_index_from_string(col)
                period = ws_coc.cell(row=2, column=c).value
                val = _clean_num(ws_coc.cell(row=r, column=c).value)
                if period not in (None, "") and val is not None:
                    periods.append(str(period))
                    values_.append(val)
            if periods:
                series_out[series_key] = {"periods": periods, "values": values_}
        if series_out:
            wacc_roic_series[tkr] = series_out
    out["sections"]["Cost of Capital"]["wacc_roic_series"] = wacc_roic_series

    # ---- Workbook schema update (owner, 8 Sep): the WACC build-up block
    # - one row of per-company inputs (columns AK-AP) rendered under the
    # WACC vs ROIC chart above by compounder_ui.py, plus the three
    # single-cell assumption constants (AL1/AO1/AQ1) as one caption under
    # that. Every field is read straight from the cell and passed through
    # _clean_num/_clean_text (blank cells and Excel error strings -> None,
    # never invented, per the instruction's own rule); a ticker with
    # NOTHING usable across all six fields is left out of wacc_buildup
    # entirely rather than rendering an empty pill-row.
    #
    # As of this rebuild, columns AK-AQ are still blank in the source
    # workbook this ran against (its own max_column stops at AJ) - this
    # extraction is written and unit-tested to activate automatically the
    # moment Andrew populates them; nothing here was verified against
    # real numbers for those specific columns since none exist yet (see
    # the engagement report for the honest caveat on this one item).
    wacc_buildup = {}
    for tkr, r in coc_rows.items():
        entry = {}
        for field, col in WACC_BUILDUP_COLS.items():
            c = column_index_from_string(col)
            raw = ws_coc.cell(row=r, column=c).value
            entry[field] = _clean_text(raw) if field == "market" else _clean_num(raw)
        if any(v is not None for v in entry.values()):
            wacc_buildup[tkr] = entry
    out["sections"]["Cost of Capital"]["wacc_buildup"] = wacc_buildup

    out["sections"]["Cost of Capital"]["wacc_buildup_assumptions"] = {
        key: _clean_num(ws_coc[cell_ref].value)
        for key, cell_ref in WACC_BUILDUP_ASSUMPTION_CELLS.items()
    }

    # ---- Company Potential follow-up: H/M/L ratings called out directly,
    # short Yes/No checks, and the long free-text answers merged into a
    # handful of themed groups ----
    cp_rows = row_for_ticker_by_sheet.get("Company Potential", {})
    ws_cp = wb_v["Company Potential"]
    ws_cp_c = wb_c["Company Potential"]

    # Excel error strings as openpyxl (data_only) returns them - the ONLY
    # things this guard should skip. The old check ('"VALUE" not in v')
    # silently discarded any answer CONTAINING the word VALUE anywhere -
    # e.g. AUB's Challenges cell, which has an all-caps note ending in
    # "...LIMIT VALUE IS 8.5" and therefore never imported.
    _XL_ERRORS = ("#VALUE!", "#REF!", "#DIV/0!", "#N/A", "#NAME?", "#NULL!", "#NUM!")

    def _cp_cell_text(r, col):
        v = ws_cp.cell(row=r, column=column_index_from_string(col)).value
        if isinstance(v, str):
            t = v.strip()
            if t and t not in _XL_ERRORS:
                return t
        return None

    def _cp_text(r, col):
        # A field whose header has gone missing falls back to a fixed
        # column letter, which could be where the owner's private "Exit
        # grade" column now sits - never read it as a public answer.
        return None if col in exit_grade_cols else _cp_cell_text(r, col)

    # Resolve every configured field to its CURRENT column once per build
    # (header text -> letter, falling back to the last-known letter with a
    # warning - see _cp_resolve_column) rather than trusting the fixed
    # letters blindly. This is what makes the sheet tolerant of Andrew
    # inserting/reordering columns in Company Potential: as long as a
    # field's header text is still somewhere in the sheet, its answers keep
    # showing up under the right label even if it moved. (build_warnings
    # itself is set up near the top of build() now - TASK 100/101.)
    header_map = _cp_header_letter_map(ws_cp_c)

    # TASK 112: the owner's own quality grade, found by header text only
    # (no fallback letter). Kept outside "sections" under its own private
    # key, which only exit_inputs() below reads. No column, or no valid
    # grade -> no entry at all.
    exit_grade_cols = header_map.get(_cp_normalize_header(EXIT_GRADE_HEADER), [])
    if exit_grade_cols:
        if len(exit_grade_cols) > 1:
            build_warnings.append(
                f"Company Potential has {len(exit_grade_cols)} '{EXIT_GRADE_HEADER}' columns "
                f"({', '.join(exit_grade_cols)}) - used {exit_grade_cols[0]}.")
        exit_grades = {
            tkr: grade for tkr, r in cp_rows.items()
            if (grade := exit_points.normalize_grade(_cp_cell_text(r, exit_grade_cols[0])))}
        if exit_grades:
            out["owner_only"] = {"exit_grade": exit_grades}

    # Shared across all three tables (in declaration order) so that if the
    # same header text is duplicated, each field gets a distinct position
    # among the duplicates -- see _cp_resolve_column's occurrence_index.
    _cp_occurrence_counts = {}

    def _cp_next_occurrence(raw_header_text):
        key = _cp_normalize_header(raw_header_text)
        idx = _cp_occurrence_counts.get(key, 0)
        _cp_occurrence_counts[key] = idx + 1
        return idx

    hml_resolved = [
        (_cp_resolve_column(header_map, letter, header_text, label, build_warnings,
                             _cp_next_occurrence(header_text)), label, polarity)
        for letter, header_text, label, polarity in COMPANY_POTENTIAL_HML
    ]
    yesno_resolved = [
        (_cp_resolve_column(header_map, letter, header_text, label, build_warnings,
                             _cp_next_occurrence(header_text)), label)
        for letter, header_text, label in COMPANY_POTENTIAL_YESNO
    ]
    text_groups_resolved = [
        (group_title, [
            (_cp_resolve_column(header_map, letter, header_text, label, build_warnings,
                                 _cp_next_occurrence(header_text)), label)
            for letter, header_text, label in cols
        ])
        for group_title, cols in COMPANY_POTENTIAL_TEXT_GROUPS
    ]

    hml_ratings = {}
    for tkr, r in cp_rows.items():
        ratings = []
        for col, label, polarity in hml_resolved:
            val = _cp_text(r, col)
            if val:
                ratings.append({"key": col, "label": label, "value": val, "polarity": polarity})
        if ratings:
            hml_ratings[tkr] = ratings
    out["sections"]["Company Potential"]["hml_ratings"] = hml_ratings

    yesno_checks = {}
    for tkr, r in cp_rows.items():
        checks = []
        for col, label in yesno_resolved:
            val = _cp_text(r, col)
            if val:
                checks.append({"key": col, "label": label, "value": val})
        if checks:
            yesno_checks[tkr] = checks
    out["sections"]["Company Potential"]["yesno_checks"] = yesno_checks

    # Grammar/wording correction (spelling + grammar only, voice/content
    # untouched - see _cp_correct_batch_via_ai's system prompt) runs here,
    # ONE batched AI call per ticker covering every free-text answer that's
    # new or has changed since the last build; anything unchanged reuses
    # its cached correction for free. See company_potential_corrections_log.txt
    # for the original one-off pass this cache started from.
    cp_corrections_cache = _cp_load_corrections_cache()
    text_groups = {}
    for tkr, r in cp_rows.items():
        raw_by_col = {}
        for group_title, cols in text_groups_resolved:
            for col, label in cols:
                val = _cp_text(r, col)
                if val:
                    raw_by_col[col] = {"key": col, "label": label, "text": val}
        if not raw_by_col:
            continue
        corrected_by_col = _cp_apply_corrections(
            tkr, list(raw_by_col.values()), cp_corrections_cache,
            anthropic_api_key, build_warnings,
        )
        groups = []
        for group_title, cols in text_groups_resolved:
            items = []
            for col, label in cols:
                if col in raw_by_col:
                    text = corrected_by_col.get(col, raw_by_col[col]["text"])
                    items.append({"key": col, "label": label, "text": text})
            if items:
                groups.append({"title": group_title, "items": items})
        if groups:
            text_groups[tkr] = groups
    _cp_save_corrections_cache(cp_corrections_cache)
    out["sections"]["Company Potential"]["text_groups"] = text_groups

    # ---- Retained Earnings: Andrew's own "Value Created" retained-earnings
    # test, at 2Y/5Y/10Y/TTM horizons - never had a comment, but it's
    # exactly the "value created" chart he asked for. ----
    div_rows = row_for_ticker_by_sheet.get("Dividend Ratio", {})
    ws_div = wb_v["Dividend Ratio"]
    value_created = {}
    for tkr, r in div_rows.items():
        horizons = {}
        for label, retained_col, created_col in VALUE_CREATED_HORIZONS:
            retained = _clean_num(ws_div.cell(row=r, column=column_index_from_string(retained_col)).value)
            created = _clean_num(ws_div.cell(row=r, column=column_index_from_string(created_col)).value)
            if retained is not None or created is not None:
                horizons[label] = {"retained_earnings": retained, "value_created": created}
        if horizons:
            value_created[tkr] = horizons
    out["sections"]["Retained Earnings"]["value_created"] = value_created

    return out


# ---- Per-company replace on re-upload (TASK 113, 25 Dec 2026) ----
#
# Owner's rule: "Research data is a long-term record kept for years. An
# upload must NEVER delete a company."
#
# History: the original merge_compounder_data() merged cell by cell, so a
# cell the owner deliberately CLEARED kept resurrecting from old data
# (audit fix 2.11). It was replaced with a full replace, which instead
# made every company NOT in the uploaded workbook vanish. This is the
# third version and it works per COMPANY: a company in the upload is
# replaced outright (nothing of its old data survives, so a cleared cell
# stays cleared); a company not in the upload is not touched at all.
#
# The merge walks whatever structure build() returned rather than a
# hand-kept list of field names, so a per-company map added to build()
# later is handled without touching this code. Anywhere in the tree, a
# dict key that is a known ticker is one company's entry.

# The dicts in build()'s output that are workbook-wide, not per company.
WORKBOOK_LEVEL_KEYS = frozenset({"wacc_buildup_assumptions"})


class ResearchDataError(RuntimeError):
    """A change to the live research data was refused. The live file is
    always exactly as it was before the attempt when this is raised."""


def _tickers_of(data):
    return set(((data or {}).get("tickers") or {}).keys())


def _normalise_legacy_schema(data):
    """In-place equivalent of the two one-time migrations in app.py's
    _load_compounder_data(), so an old archive (or a live file nobody has
    opened since) lines up with today's section names before merging."""
    sections = data.get("sections")
    if isinstance(sections, dict):
        if "Dividends" in sections and "Retained Earnings" not in sections:
            sections["Retained Earnings"] = sections.pop("Dividends")
        for m in (sections.get("Retained Earnings") or {}).get("metrics") or []:
            if (m.get("key") == "BQ" and m.get("label") == "Retained Earnings (TTM)"
                    and m.get("format") == "pct"):
                m["format"] = "cur"
    return data


def _is_metric_list(node):
    """A list shaped like a section's "metrics": [{"label", "values":
    {ticker: value}, ...}, ...]."""
    return isinstance(node, list) and any(
        isinstance(m, dict) and isinstance(m.get("values"), dict) for m in node)


def _pair_metrics(old_metrics, new_metrics):
    """{index in new_metrics: index in old_metrics} for the metrics that
    are the same workbook column. Matched on the header LABEL - never on
    "key", the column letter, which moves whenever a column is inserted.
    A label repeated within one section is paired in sheet order when both
    sides have the same number of them; otherwise only on an identical
    letter AND comment. Anything ambiguous is left unpaired: keeping two
    columns is safe, mixing two different columns' numbers is not."""
    by_label_old, by_label_new = {}, {}
    for i, m in enumerate(old_metrics):
        by_label_old.setdefault(m.get("label"), []).append(i)
    for i, m in enumerate(new_metrics):
        by_label_new.setdefault(m.get("label"), []).append(i)
    pairs = {}
    for label, new_idx in by_label_new.items():
        old_idx = by_label_old.get(label, [])
        if len(old_idx) == len(new_idx):
            pairs.update(zip(new_idx, old_idx))
            continue
        free = list(old_idx)
        for n in new_idx:
            for o in free:
                if all(old_metrics[o].get(f) == new_metrics[n].get(f) for f in ("key", "comment")):
                    pairs[n] = o
                    free.remove(o)
                    break
    return pairs


def _merge_metric_lists(old_metrics, new_metrics, replace, incoming_is_latest):
    def values_for(metric, wanted):
        return {t: v for t, v in (metric.get("values") or {}).items() if wanted(t)}

    old_metrics = [dict(m, values=values_for(m, lambda t: t not in replace)) for m in old_metrics]
    new_metrics = [dict(m, values=values_for(m, lambda t: t in replace)) for m in new_metrics]
    pairs = _pair_metrics(old_metrics, new_metrics)
    if incoming_is_latest:
        # Follow the new workbook's own column order and descriptions,
        # then the older columns that only kept companies still have. An
        # older column nobody has a value in any more is dropped: it holds
        # no data, and would add an "N/A" tile to every company's page.
        out = []
        for n, m in enumerate(new_metrics):
            if n in pairs:
                m = dict(m, values={**old_metrics[pairs[n]]["values"], **m["values"]})
            out.append(m)
        used = set(pairs.values())
        return out + [m for o, m in enumerate(old_metrics) if o not in used and m["values"]]
    out = list(old_metrics)
    for n, m in enumerate(new_metrics):
        if n in pairs:
            o = pairs[n]
            out[o] = dict(out[o], values={**out[o]["values"], **m["values"]})
        elif m["values"]:
            out.append(m)
    return out


def _merge_node(old, new, replace, known, incoming_is_latest):
    """Merge two dicts at the same place in the data. `replace`: the
    companies whose entries come from `new` (or disappear when `new` has
    none). Every other company's entry comes from `old`, untouched."""
    out = {}
    for key in list(old) + [k for k in new if k not in old]:
        if key in known:
            source = new if key in replace else old
            if key in source:
                out[key] = source[key]
            continue
        in_old, in_new = key in old, key in new
        o, n = old.get(key), new.get(key)
        if key in WORKBOOK_LEVEL_KEYS:
            out[key] = n if in_new and (incoming_is_latest or not in_old) else o
        elif _is_metric_list(o) or _is_metric_list(n):
            out[key] = _merge_metric_lists(
                o if _is_metric_list(o) else [], n if _is_metric_list(n) else [],
                replace, incoming_is_latest)
        elif isinstance(o, dict) or isinstance(n, dict):
            out[key] = _merge_node(
                o if isinstance(o, dict) else {}, n if isinstance(n, dict) else {},
                replace, known, incoming_is_latest)
        else:
            out[key] = n if in_new and (incoming_is_latest or not in_old) else o
    return out


def _merge_companies(base, incoming, replace, incoming_is_latest):
    base = _normalise_legacy_schema(copy.deepcopy(base or {}))
    incoming = _normalise_legacy_schema(copy.deepcopy(incoming or {}))
    replace = set(replace)
    known = _tickers_of(base) | _tickers_of(incoming) | replace
    merged = _merge_node(base, incoming, replace, known, incoming_is_latest)
    merged.setdefault("tickers", {})
    merged.setdefault("sections", {})
    _assert_untouched(base, merged, _tickers_of(base) - replace, known)
    return merged


def company_records(data, ticker, known=None):
    """Everything `data` holds on one company, wherever it sits: a sorted
    list of (path, JSON value). Two datasets hold identical data on a
    company exactly when these lists are equal."""
    known = known if known is not None else _tickers_of(data) | {ticker}
    found = []

    def walk(node, path):
        if _is_metric_list(node):
            for m in node:
                if ticker in (m.get("values") or {}):
                    found.append((f"{path}/{m.get('label')}",
                                  json.dumps(m["values"][ticker], sort_keys=True)))
        elif isinstance(node, dict):
            for key, child in node.items():
                if key == ticker:
                    found.append((path, json.dumps(child, sort_keys=True)))
                elif key not in known:
                    walk(child, f"{path}/{key}")

    walk(data or {}, "")
    return sorted(found)


def _assert_untouched(before, after, tickers, known):
    """The owner's rule, enforced on every write path rather than trusted:
    raises before anything is saved if any of `tickers` would lose or
    change a single value."""
    damaged = [t for t in sorted(tickers)
               if t not in _tickers_of(after)
               or company_records(before, t, known) != company_records(after, t, known)]
    if damaged:
        raise ResearchDataError(
            "Stopped before saving: this change would have altered companies it "
            f"should not touch ({', '.join(damaged)}). Nothing was changed.")


def merge_per_ticker_rebuild(old_data, fresh_data, source_file=None,
                             uploaded_at=None, upload_id=None):
    """The dataset after uploading a workbook: `old_data` with every
    company in `fresh_data` replaced outright by its fresh version, and
    every other company exactly as it was. Workbook-level values
    (generated_at, build_warnings, sheet names, column descriptions, WACC
    assumptions) come from `fresh_data`. Neither argument is modified.

    When `upload_id` is given, each uploaded company also gets a
    company_meta entry saying which file it came from. Owner-only: nothing
    public reads company_meta."""
    new_tickers = _tickers_of(fresh_data)
    merged = _merge_companies(old_data, fresh_data, new_tickers, incoming_is_latest=True)
    merged["generated_at"] = (fresh_data or {}).get("generated_at")
    merged["build_warnings"] = list((fresh_data or {}).get("build_warnings") or [])
    meta = merged.setdefault("company_meta", {})
    if upload_id:
        for tkr in new_tickers:
            meta[tkr] = {"source_file": source_file, "uploaded_at": uploaded_at,
                         "upload_id": upload_id}
    return merged


def strip_company(data, ticker):
    """`data` without one company; every other company exactly as it was."""
    return _merge_companies(data, {}, {ticker}, incoming_is_latest=False)


def merge_restored_companies(live_data, snapshot, tickers):
    """`live_data` plus `tickers` copied back from an archived snapshot,
    including their company_meta when the snapshot has it. Only companies
    missing from the live data can be restored, so this can never
    overwrite newer research with older."""
    tickers = set(tickers)
    absent = tickers - _tickers_of(snapshot)
    if absent:
        raise ResearchDataError(f"Not in that archive: {', '.join(sorted(absent))}.")
    already = tickers & _tickers_of(live_data)
    if already:
        raise ResearchDataError(f"Already in the live data: {', '.join(sorted(already))}.")
    return _merge_companies(live_data, snapshot, tickers, incoming_is_latest=False)


def companies_missing_from_live(snapshot, live_data):
    return sorted(_tickers_of(snapshot) - _tickers_of(live_data))


COMPANY_META_UNKNOWN = "unknown - predates upload tracking"


def company_last_updated_label(data, ticker):
    """Owner-only "<file> on <date>" text for one company, or
    COMPANY_META_UNKNOWN - never a guessed date."""
    entries = (data or {}).get("company_meta")
    meta = entries.get(ticker) if isinstance(entries, dict) else None
    try:
        when = datetime.fromisoformat(meta["uploaded_at"])
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        when = when.astimezone(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
    except (TypeError, KeyError, ValueError):
        return COMPANY_META_UNKNOWN
    return f"{meta.get('source_file') or 'unnamed file'} on {when}"


# ---- Exit points (TASK 112) ----

def exit_inputs(data, ticker):
    """What one company's exit point is worked out from, out of whichever
    dataset is passed in (live or an archived snapshot). Owner-only: the
    one reader of the private grade, for callers that have already
    checked the owner is looking.

    "workbook_price" (TASK 112 Director fix, 25 Dec 2026): the same
    column H the workbook's own "price" valuation method already reads
    (VALUATION_METHOD_COLS["price"]) - exit_points.normalize_price_
    unit()'s own reference point for detecting a pence/pounds mismatch
    between the fetched price and this company's DCF (column P), both
    typed in whatever unit the workbook used."""
    data = data or {}
    grades = (data.get("owner_only") or {}).get("exit_grade") or {}
    methods = ((data.get("sections") or {}).get("Fair Value") or {}).get("valuation_methods") or {}
    meta = (data.get("company_meta") or {}).get(ticker) or {}
    return {
        "grade": grades.get(ticker),
        "dcf": (methods.get(ticker) or {}).get("dcf"),
        "workbook_price": (methods.get(ticker) or {}).get("price"),
        "uploaded_at": meta.get("uploaded_at"),
        "source_file": meta.get("source_file"),
    }


def without_owner_only(data):
    """`data` as it may leave the site in a download."""
    return {k: v for k, v in (data or {}).items() if k != "owner_only"}


ARCHIVE_DIR_NAME = "compounder_archive"


def _cp_archive_dir():
    path = os.path.join(_cp_data_dir(), ARCHIVE_DIR_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def _write_json_atomic(path, data):
    """Write to a temp file and swap it in, so a crash or a full disk
    midway can never leave a truncated file where good data was."""
    tmp = f"{path}.{uuid.uuid4().hex}.tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(data, f, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def archive_current_snapshot():
    """Copy the live compounder_data.json into the archive folder, named
    by its own generated_at timestamp - called right before anything
    changes the live data, so every previous dataset stays viewable on
    the Research page's snapshot picker. Re-archiving identical data
    reuses the existing file. An existing archive is never overwritten
    with DIFFERENT data (TASK 113: removing a company changes the live
    data without changing its generated_at, so the same name can come up
    twice) - a _02, _03... suffix is added instead.
    Returns the archive path, or None if there was nothing to archive."""
    current_path = _live_data_path()
    if not os.path.exists(current_path):
        return None
    try:
        with open(current_path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    gen = str(data.get("generated_at") or "unknown")
    safe = "".join(c if (c.isalnum() or c in "T-") else "-" for c in gen)[:19] or "unknown"
    n = 1
    while True:
        suffix = "" if n == 1 else f"_{n:02d}"
        dest = os.path.join(_cp_archive_dir(), f"compounder_data_{safe}{suffix}.json")
        if not os.path.exists(dest):
            break
        if load_snapshot(dest) == data:
            return dest
        n += 1
    try:
        _write_json_atomic(dest, data)
    except OSError:
        return None
    return dest


def list_archived_snapshots():
    """Archived datasets, newest first: [{'path', 'generated_at',
    'label', 'n_tickers'}]. Labels are human-readable ('11 Aug 2026,
    03:58 UTC - 3 companies') for the Research page's snapshot picker."""
    from datetime import datetime as _dt, timezone as _tz
    out = []
    try:
        files = sorted(os.listdir(_cp_archive_dir()), reverse=True)
    except OSError:
        return out
    for fn in files:
        if not (fn.startswith("compounder_data_") and fn.endswith(".json")):
            continue
        path = os.path.join(_cp_archive_dir(), fn)
        try:
            with open(path) as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        gen = data.get("generated_at")
        try:
            dt = _dt.fromisoformat(gen)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=_tz.utc)
            when = dt.astimezone(_tz.utc).strftime("%d %b %Y, %H:%M UTC")
        except (TypeError, ValueError):
            when = "unknown date"
        n = len(data.get("tickers", {}))
        # Several archives of one rebuild (see archive_current_snapshot())
        # need distinct labels - the snapshot picker looks them up by label.
        version = re.search(r"_(\d{2,})\.json$", fn)
        version = f" (version {int(version.group(1))})" if version else ""
        out.append({
            "path": path, "generated_at": gen,
            "label": f"{when} - {n} companies{version}", "n_tickers": n,
        })
    out.sort(key=lambda s: s.get("generated_at") or "", reverse=True)
    return out


def load_snapshot(path):
    """One archived dataset, or None if unreadable."""
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# ---- Changing the live data (TASK 113) ----
#
# Every admin action that changes compounder_data.json goes through one of
# the three functions below. Each one: reads the live file from disk,
# archives it, works out the new dataset, checks no other company was
# touched, swaps the new file in, then logs the change. If any step before
# the swap fails, the live file is left exactly as it was.

UPLOAD_HISTORY_FILE = "research_upload_history.json"
_LIVE_DATA_LOCK = threading.RLock()


def _live_data_path():
    return os.path.join(_cp_data_dir(), "compounder_data.json")


def load_live_data():
    """The live dataset straight from disk ({} when there is none yet).
    Raises rather than returning {} when the file exists but can't be
    read: treating a damaged file as "no data yet" and saving over it
    would delete every company not in the current upload."""
    path = _live_data_path()
    if not os.path.exists(path):
        return {}
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        raise ResearchDataError(
            f"The current research data file could not be read ({exc}). Nothing was "
            "changed, so no company is lost - it needs repairing first.") from exc
    if not isinstance(data, dict):
        raise ResearchDataError(
            "The current research data file is not in the expected format. "
            "Nothing was changed.")
    return data


def write_live_data(data):
    _write_json_atomic(_live_data_path(), data)


def _archive_or_refuse():
    """Archiving is not optional: no archive, no change."""
    path = archive_current_snapshot()
    if path is None and os.path.exists(_live_data_path()):
        raise ResearchDataError(
            "The current data could not be archived first, so nothing was changed.")
    return path


def _upload_history_path():
    return os.path.join(_cp_data_dir(), UPLOAD_HISTORY_FILE)


def list_upload_history():
    """Every upload, removal and restore, newest first."""
    try:
        with open(_upload_history_path()) as f:
            entries = json.load(f)
    except (OSError, ValueError):
        return []
    return list(reversed(entries)) if isinstance(entries, list) else []


def append_upload_history_entry(entry):
    """Append-only. An unreadable log is moved aside, never overwritten."""
    path = _upload_history_path()
    with _LIVE_DATA_LOCK:
        entries = []
        if os.path.exists(path):
            try:
                with open(path) as f:
                    entries = json.load(f)
                if not isinstance(entries, list):
                    raise ValueError("not a list")
            except ValueError:
                os.replace(path, f"{path}.unreadable-{uuid.uuid4().hex[:8]}")
                entries = []
        _write_json_atomic(path, entries + [entry])


def _log_change(action, archive_path, **fields):
    """(entry, error text or None). The data change has already been saved
    by now, so a log that can't be written is reported, not raised."""
    entry = {
        "upload_id": str(uuid.uuid4()), "action": action,
        "uploaded_at": datetime.now(timezone.utc).isoformat(), "file_name": None,
        "added": [], "refreshed": [], "kept_unchanged": 0,
        "archive_path": archive_path,
    }
    entry.update(fields)
    try:
        append_upload_history_entry(entry)
    except OSError as exc:
        return entry, str(exc)
    return entry, None


def apply_rebuild(fresh_data, file_name, workbook_bytes):
    """Make a freshly built workbook live. Returns {"data", "added",
    "refreshed", "kept_unchanged", "entry", "history_error"}.

    "added"/"refreshed" are worked out from the companies in THIS upload,
    never from the merged dataset, which also holds every kept company -
    so a company that was merely kept is never announced as updated."""
    new_tickers = _tickers_of(fresh_data)
    if not new_tickers:
        raise ResearchDataError(
            "No companies were found in the Stock Analysis sheet of that workbook. "
            "Nothing was changed.")
    with _LIVE_DATA_LOCK:
        old_data = load_live_data()
        old_tickers = _tickers_of(old_data)
        upload_id = str(uuid.uuid4())
        uploaded_at = datetime.now(timezone.utc).isoformat()
        merged = merge_per_ticker_rebuild(
            old_data, fresh_data, source_file=file_name,
            uploaded_at=uploaded_at, upload_id=upload_id)
        archive_path = _archive_or_refuse()
        # The workbook itself, kept next to the archives. The name must not
        # start with "compounder_data_" (the snapshot list and the
        # retention prune both go by that prefix).
        workbook_path = os.path.join(
            _cp_archive_dir(),
            f"upload_{uploaded_at[:19].replace(':', '-')}_{upload_id}.xlsx")
        with open(workbook_path, "wb") as f:
            f.write(workbook_bytes)
        write_live_data(merged)
        added = sorted(new_tickers - old_tickers)
        refreshed = sorted(new_tickers & old_tickers)
        kept = len(old_tickers - new_tickers)
        entry, history_error = _log_change(
            "upload", archive_path, upload_id=upload_id, uploaded_at=uploaded_at,
            file_name=file_name, added=added, refreshed=refreshed,
            kept_unchanged=kept, workbook_path=workbook_path)
    return {"data": merged, "added": added, "refreshed": refreshed,
            "kept_unchanged": kept, "entry": entry, "history_error": history_error}


def remove_company(ticker):
    """Take one company off the live Research data, after archiving it."""
    with _LIVE_DATA_LOCK:
        live = load_live_data()
        if ticker not in _tickers_of(live):
            raise ResearchDataError(f"{ticker} is not in the live data.")
        remaining = strip_company(live, ticker)
        archive_path = _archive_or_refuse()
        write_live_data(remaining)
        entry, history_error = _log_change(
            "remove", archive_path, removed=[ticker],
            kept_unchanged=len(_tickers_of(remaining)))
    return {"data": remaining, "entry": entry, "history_error": history_error}


def restore_companies(snapshot_path, tickers):
    """Bring companies missing from the live data back from an archive."""
    tickers = sorted(set(tickers))
    if not tickers:
        raise ResearchDataError("No companies were selected to restore.")
    with _LIVE_DATA_LOCK:
        live = load_live_data()
        snapshot = load_snapshot(snapshot_path)
        if not isinstance(snapshot, dict):
            raise ResearchDataError("That archive could not be read. Nothing was changed.")
        restored = merge_restored_companies(live, snapshot, tickers)
        archive_path = _archive_or_refuse()
        write_live_data(restored)
        entry, history_error = _log_change(
            "restore", archive_path, restored=tickers, restored_from=snapshot_path,
            kept_unchanged=len(_tickers_of(live)))
    return {"data": restored, "entry": entry, "history_error": history_error}


def archives_safe_to_prune(candidates, kept):
    """Which of the `candidates` archive paths (newest first) can go
    without losing a company: an archive holding a company found neither
    in the live data nor in any archive being kept is its last copy, and
    stays. Nothing is prunable while the live data can't be read."""
    try:
        covered = _tickers_of(load_live_data())
    except ResearchDataError:
        return []
    for path in kept:
        covered |= _tickers_of(load_snapshot(path))
    safe = []
    for path in candidates:
        snapshot = load_snapshot(path)
        if snapshot is None:
            continue  # can't tell what is in it
        only_here = _tickers_of(snapshot) - covered
        if only_here:
            covered |= only_here
        else:
            safe.append(path)
    return safe


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_PATH
    data = build(path)
    if os.path.exists(OUT_PATH):  # same per-company replace as the admin panel
        with open(OUT_PATH) as f:
            data = merge_per_ticker_rebuild(json.load(f), data)
    _write_json_atomic(OUT_PATH, data)
    n_tickers = len(data["tickers"])
    n_metrics = sum(len(s["metrics"]) for s in data["sections"].values())
    print(f"Wrote {OUT_PATH}: {n_tickers} tickers, {n_metrics} metrics across {len(data['sections'])} sections.")
