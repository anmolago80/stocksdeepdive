"""
top100_engine.py

Top 100 tab: pure selection/scoring logic. quote_recorder.py's own
zero-Streamlit-dependency split (an "*_engine.py owns the logic, a
*_store.py owns persistence, app.py owns rendering" convention already
used across this codebase - trading_cost_engine.py/quote_snapshot_
store.py is the closest sibling) applies here too: this module never
touches Streamlit, and its only I/O is the Anthropic SDK call itself
(everything else - reading the nightly scans, reading/writing the
pool and score cache - goes through scan_store.py/top100_store.py,
passed in or read directly, matching quote_recorder.py's own precedent
of a nightly-job engine reading its own store modules directly).

THREE STAGES, each independently runnable and independently safe to
fail (a broken stage never corrupts data an earlier stage already
wrote):

  1. SELECTION (select_top100_pool) - merges every ELIGIBLE saved
     universe's scan rows (scan_store.list_saved_universes(), minus
     "imported", derived, orphaned and degraded files - see
     _eligible_scan_payloads()'s own docstring - and any currently-
     flagged/non-trading ticker), de-duplicates by ticker keeping each
     ticker's FRESHEST candidate (newest generated_at, tie-broken by
     Long Score - selection freshness fix, 30 Sep 2026, replacing the
     old "keep the MAXIMUM Long Score across every file" rule, which
     let a stale valuation win indefinitely - see POOL_MAX_FULL_SCAN_
     AGE_DAYS's own comment), recomputes its Value Score ("Long Score" -
     see snapshot_store.py's own _PUBLIC_FIELD_MAP for why that's the
     same number the rest of the site calls "Value Score") with one
     consistent formula for every ticker, keeps the top 100, and
     persists via top100_store.save_pool().

  2. SCORING (submit_nightly_batch / poll_and_ingest_batch) - a TWO-
     PHASE Batch API flow, not a single blocking call: the Batches API
     can take up to 24h to complete (most within 1h), and a nightly
     scheduler job must never block a scheduler thread anywhere near
     that long (every _run_* job in scheduler_engine.py is expected to
     return in seconds to minutes). So:
       - submit_nightly_batch(): called when there's no batch already
         in flight (top100_store.get_batch_state() is None) - selects
         up to MAX_NIGHTLY_SCORES entrants that need scoring (results-
         driven Top 100 refresh, 27 Sep 2026: a company whose most
         recently reported period has changed since its last score, a
         genuine newcomer/rubric-bump orphan, or an age-based safety
         net - see _unscored_tickers()'s own docstring for the exact
         rule), submits ONE Batches API call for all of them, and
         persists the batch id + custom_id->entrant map (each entrant's
         own score key, computed at submission time - see submit_
         nightly_batch()'s own docstring), then returns immediately. No
         scores are written yet.
       - poll_and_ingest_batch(): called first, every night, BEFORE
         submit_nightly_batch() - if a batch is in flight and its
         processing_status is "ended", parses every result, writes
         each ticker's score via top100_store.save_score(), and clears
         the batch-state row. If still processing, logs and returns
         without touching anything - tonight's run simply checks again
         tomorrow. A batch that errored/expired is logged and its
         state cleared (so a fresh batch gets submitted the next
         night) WITHOUT touching any previously cached score - "any
         failure leaves prior scores intact" is the task's own
         explicit guardrail.
     Together: night 1 polls (nothing pending) then submits; night 2
     polls (usually "ended" by now, since Batches "most complete
     within 1 hour") and ingests, then submits again if more entrants
     remain unscored.

  3. COMPOSITE (composite_score) - pure Python arithmetic over an
     already-scored ticker's ten AI dimension scores plus the pool's
     own MOS%, computed fresh every time it's read (never cached) -
     the task's own explicit instruction: "computed in Python, never
     by the model", so re-tuning WEIGHTS never needs a re-score.
"""

import json
import os
import time
from datetime import datetime, timedelta, timezone

import yfinance as yf

import ai_auth_state
import deep_dive_engine
import drop_chip_engine
import drop_chip_store
import fcf_valuation_engine
import financials_classifier
import fundamentals_data
import market_readiness_engine
import moat_engine
import nightly_scan
import peer_context
import ranking_engine
import resolver_engine
import rising_stars_store
import scan_store
import scanner_engine
import scheduler_engine
import sector_cache_store
from share_class_engine import SHARE_CLASS_PAIRS
import top100_store

# Commit 1 (24 Sep 2026, owner-reported): first 5 errored batch results
# per ingest run get their real Anthropic error logged verbatim (type +
# message, never the request content); the rest are counted by error
# type in one summary line - see poll_and_ingest_batch()'s own comment.
_ERRORED_DETAIL_LIMIT = 5

# Commit 1 follow-up (24 Sep 2026, owner-reported): the boot diagnostic
# printed "error #1: error: " (blank) - result.result.error is an
# ErrorResponse WRAPPER whose own .type is always the literal "error"
# and which has no top-level .message at all; the real type/message
# live on its INNER .error object, which the original attribute-
# picking code never reached. _ERROR_LOG_CHAR_LIMIT bounds the full
# serialized error payload logged per result (see
# _serialize_batch_result_error() below) - generous enough to carry
# a real Anthropic error body, bounded so one pathological result
# can't flood the log.
_ERROR_LOG_CHAR_LIMIT = 500

# -----------------------------------------------------------------
# Universe selection.
# -----------------------------------------------------------------

# nightly_scan.py's own name for the TradingView-CSV import queue "virtual
# universe" - never merged into the Top 100 pool (the task's own explicit
# "imported stays excluded" instruction). Duplicated here rather than
# imported from nightly_scan.py (a heavy module with its own live-scan
# side effects at import time in some paths) - a one-line string constant
# is not worth that coupling; nightly_scan.py's own IMPORTED_UNIVERSE
# constant is the source of truth this is kept in sync with by hand.
IMPORTED_UNIVERSE = "imported"

# Pool expansion (1 Oct 2026, owner decision, Commit 5 of instruction_
# dcf_unreliable_pool_step4_nightly.md): 100 -> 200. The old cut-off sat
# near Value Score 50 and systematically excluded fairly-priced
# compounders (CPRT at 45.5 was the live case); at 200 the cut-off is
# ~40 and the Research Score, not MOS, decides where a company ranks
# within the pool. "Top 100" display text (page titles/nav/headings/
# captions/methodology, i18n.py + site_content.py) was updated to "Top
# 200" alongside this bump - no module, function, env var (TOP100_*),
# store table, key or test name was renamed.
POOL_SIZE = 200

# Top 20 Australia guaranteed-twenty (25 Sep 2026, owner-approved mock,
# "top20_australia_extended_mock.html") - the ASX EXTENSION's own target
# count. select_top100_pool() tops up rated Australians to this many
# whenever the global pool alone has fewer.
#
# Pool expansion (1 Oct 2026, owner decision): doubled 20 -> 40 alongside
# POOL_SIZE's own 100 -> 200 bump, so the ASX extension's own target stays
# proportional to the (now doubled) global pool.
TOP20_AU_TARGET = 40

# TASK 48 (Director-directed, 12 Nov 2026) - sticky buffer for
# incumbents, behind TOP200_STICKY_BUFFER_LIVE (default off, the
# Director's own switch). An incumbent (a ticker in last night's
# current_pool()/current_asx_extension()) keeps its place in tonight's
# selection unless its Value Score falls more than this many points
# below the naive top-N cut-off; a non-incumbent gets no such
# allowance - it must score AT OR ABOVE the cut-off to enter, same as
# today. Applied identically to the main 200 and the ASX extension
# (see _apply_sticky_buffer()'s own docstring) - never to the backfill
# path (is_backfill_live()), which the Director's own instruction
# never asked to combine with this feature and which already has its
# own, unrelated standin/set-aside mechanics.
STICKY_BUFFER_POINTS = 2.0


def top200_sticky_buffer_live():
    """The switch - same unset/""/0/off=OFF, 1/on=ON pattern as every
    other TOP200_*_LIVE gate in this module. Re-read on every call,
    never cached, so a changed Railway variable takes effect on the
    very next selection run without a redeploy. Claude Code never sets
    this - the Director does, on Railway, only after reviewing the
    preview this task adds."""
    raw = (os.environ.get("TOP200_STICKY_BUFFER_LIVE") or "").strip().lower()
    return raw in ("1", "on")


# -----------------------------------------------------------------
# TASK 85 (Director-directed, 1 Dec 2026) - "Risk vs reward" tab.
# Display/analytics only: every field this reads (price, intrinsic_
# value, a score_row's own already-stored 1-5 dimension ratings) is
# already on disk from the ordinary nightly scan/scoring pass - no new
# Claude API call, no scoring/selection/rubric change. Behind TOP200_
# RISK_REWARD_LIVE (default off, same unset/""/0/off=OFF, 1/on=ON
# pattern as top200_sticky_buffer_live() above) - owner-only (via
# top100_render._is_owner_for_refresh()) until the owner turns it on.
# -----------------------------------------------------------------

# Business Risk's own 7 inputs, each Claude's existing 1-5 rating on a
# score_row already stored for Top 200 scoring - weights sum to
# exactly 1.0 (asserted below), in ONE place so the owner can retune
# them later without touching the formula itself. "inversion_severity"
# is a top-level score_row field (not inside "dims" - see save_score()/
# _parse_score_response()'s own inversion_scenario/inversion_severity
# handling), already on a 1-5 scale where 5 is the WORST (most severe
# identified headwind) - the opposite direction from every other key
# here, where 5 is the model's BEST rating. _risk_reward_dim_risk()
# below is the one place that distinction is ever applied.
RISK_REWARD_WEIGHTS = {
    "balance_sheet_fixed_charges": 0.25,
    "inversion_severity": 0.20,
    "competitive_position": 0.15,
    "customer_concentration": 0.10,
    "pricing_power": 0.10,
    "accounting_quality": 0.10,
    "regulatory_legal": 0.10,
}
assert abs(sum(RISK_REWARD_WEIGHTS.values()) - 1.0) < 1e-9

# The chart's own y-axis (% upside to intrinsic value) cap - a value
# above this is still correctly classified above/below the hurdle line
# (risk_reward_points()'s own "above_line" always uses the REAL,
# uncapped upside), only its PLOTTED position is clamped, so one
# extreme outlier can never squash every other company's dot onto a
# single pixel row.
RISK_REWARD_UPSIDE_CAP_PCT = 200.0


def top200_risk_reward_live():
    """The switch - same unset/""/0/off=OFF, 1/on=ON pattern as every
    other TOP200_*_LIVE gate in this module. Re-read on every call,
    never cached. Claude Code never sets this - the owner does, on
    Railway, only after the Director's review and the owner's own
    approval of the preview this task adds."""
    raw = (os.environ.get("TOP200_RISK_REWARD_LIVE") or "").strip().lower()
    return raw in ("1", "on")


def _risk_reward_dim_raw(score_row, key):
    """The RAW 1-5 rating behind one of RISK_REWARD_WEIGHTS' own keys -
    None if the model never rated it (score_row is missing the key
    entirely, or its own "score" is null). Used for the chart's own
    hover text (the task's own "each of the 7 risk inputs (1-5)") -
    never the 0-100 risk conversion, which is _risk_reward_dim_risk()
    below."""
    if key == "inversion_severity":
        return score_row.get("inversion_severity")
    dim = (score_row.get("dims") or {}).get(key) or {}
    return dim.get("score")


def _risk_reward_dim_risk(score_row, key):
    """0-100 RISK reading for one of RISK_REWARD_WEIGHTS' own keys -
    None if the model never rated it. Every key except "inversion_
    severity" is a normal "5=best" dimension, so its risk reading
    INVERTS the raw rating: (5 - score) / 4 * 100 (a worst rating of 1
    -> 100 risk, a best rating of 5 -> 0 risk - the exact mirror of
    composite_score()'s own (score - 1) / 4 reward mapping).
    "inversion_severity" is already "5=worst" on its own 1-5 scale (an
    identified headwind's own severity), so it maps DIRECTLY, never
    inverted: (severity - 1) / 4 * 100 (severity 1 -> 0 risk, severity
    5 -> 100 risk) - the task's own exact two formulas."""
    raw = _risk_reward_dim_raw(score_row, key)
    if raw is None:
        return None
    if key == "inversion_severity":
        return (raw - 1) / 4.0 * 100.0
    return (5 - raw) / 4.0 * 100.0


def business_risk(score_row):
    """0-100 Business Risk score (TASK 85) - a weighted blend of
    RISK_REWARD_WEIGHTS' own 7 dimension risk readings (_risk_reward_
    dim_risk() above). Same leave-out-and-rescale convention composite_
    score()/_composite_score_from_dims() already use for a partially-
    scored row: a dimension with no rating at all (None - including
    "inversion_severity" when no headwind was ever identified, which
    is the common case, not an error) is excluded from BOTH the
    weighted sum and the total weight, then the result is rescaled by
    100/available_weight so every INCLUDED dimension keeps its exact
    relative proportion of the total. None only when score_row is None
    or EVERY one of the 7 inputs is missing (nothing at all to compute
    a risk reading from) - the caller (risk_reward_points() below)
    treats that the same as a NOT RATED row: excluded from the chart,
    never plotted at a fabricated risk of 0."""
    if score_row is None:
        return None
    available_weight = 0.0
    risk_component = 0.0
    for key, weight in RISK_REWARD_WEIGHTS.items():
        risk = _risk_reward_dim_risk(score_row, key)
        if risk is None:
            continue
        available_weight += weight
        risk_component += weight * risk
    if available_weight <= 0:
        return None
    return round(risk_component * (1.0 / available_weight), 2)


def risk_reward_upside_pct(row):
    """(intrinsic_value / price - 1) x 100 - the task's own reward-axis
    formula, read straight off a pool row's own already-stored "price"/
    "intrinsic_value" fields (never refetched/recomputed). None when
    either is missing, or price isn't a usable positive number."""
    price = row.get("price")
    iv = row.get("intrinsic_value")
    if not price or price <= 0 or iv is None:
        return None
    return (iv / price - 1.0) * 100.0


def risk_reward_points(enriched, slope=1.0, floor=0.0):
    """TASK 85/86 (Director-directed, 1 Dec 2026) - "Risk vs reward"
    tab's own data. `enriched` is top100_render._enriched_pool()'s own
    list (current_pool() only - the ASX extension is never included,
    per the task's own instruction) or an equivalent test fixture.

    `slope`/`floor` (TASK 86 added `floor`, default 0.0 - every TASK
    85 caller that never passes it keeps the exact old hurdle = slope
    * risk formula unchanged): the hurdle line is hurdle = floor +
    slope * risk - a flat MINIMUM required upside (the tab's own live
    "Minimum upside" st.slider, 0-40%) PLUS a risk-proportional
    component (the tab's own "slope" st.slider, unchanged from TASK
    85) - both live sliders, defaults 20 and 1.0.

    Returns {"plotted": [...], "excluded": [...]}.

    Each plotted point: {"ticker", "company_name", "risk" (business_
    risk()), "upside_pct" (risk_reward_upside_pct(), the REAL,
    uncapped value), "upside_pct_capped" (min(upside_pct, RISK_REWARD_
    UPSIDE_CAP_PCT) - what the chart actually plots on the y-axis),
    "capped" (True when upside_pct exceeds the cap - the chart's own
    "shown at the cap with a marker" case), "price", "intrinsic_
    value", "currency", "composite" (the row's own already-computed
    Research Score), "value_score" (the row's own already-computed
    Value Score - TASK 87's own ranked-table column, never recomputed
    here), "hurdle" (floor + slope * risk - this exact
    point's own required upside), "above_by" (upside_pct - hurdle,
    the ranked table's own sort key - positive means above the line,
    negative means short of it by that many points), "above_line"
    (upside_pct >= hurdle, i.e. above_by >= 0 - ALWAYS computed from
    the real, uncapped upside, so a company is never wrongly
    misclassified purely because its marker is drawn at the cap),
    "dims" ({key: raw 1-5 rating or None}, one entry per RISK_REWARD_
    WEIGHTS key, for the chart's own hover text), "current_headwind"
    (score_row's own one-line string, or None - TASK 86's own hover
    addition, shown only when present)}.

    Each excluded row: {"ticker", "company_name", "reason_kind"} - one
    of "missing_data" (no usable price/intrinsic_value to compute
    EITHER axis from at all), "dcf_unreliable" (resolver_engine.
    dcf_looks_unreliable(intrinsic_value, price) - the EXACT SAME >3x
    sanity check select_top100_pool() itself already uses to keep a
    stale valuation out of the pool in the first place; also covers a
    quality_exception_admitted row the selection pass let in despite
    that same flag, and a row that's become unreliable by TODAY's
    price since last night's selection - the task's own single
    "DCF-unreliable or quality-exception" bucket), "not_scored" (score_
    row is None - never scored under the current rubric at all) or
    "not_rated" (score_row exists but the model declined to score it -
    >= NOT_RATED_MIN_NULLS null dimensions - OR, the rare case, it HAS
    a real score_row but happens to carry no rating at all on any of
    the 7 risk inputs specifically). Checked in this order, first
    match wins - missing data (can't plot either axis) before DCF-
    unreliable (a valuation sanity problem, not a rating-availability
    one) before rating status.

    No new Claude API call, no scoring/selection/rubric/cache-key
    change - every field read here is already stored on `enriched`'s
    own rows (top100_render._enriched_pool()'s own enrichment, which
    every other Top 200 tab already reads from)."""
    plotted, excluded = [], []
    for row in enriched:
        ticker = row["ticker"]
        company_name = row.get("company_name")
        price = row.get("price")
        iv = row.get("intrinsic_value")
        if not price or price <= 0 or iv is None:
            excluded.append({"ticker": ticker, "company_name": company_name, "reason_kind": "missing_data"})
            continue
        if resolver_engine.dcf_looks_unreliable(iv, price):
            excluded.append({"ticker": ticker, "company_name": company_name, "reason_kind": "dcf_unreliable"})
            continue
        score_row = row.get("score_row")
        if score_row is None:
            excluded.append({"ticker": ticker, "company_name": company_name, "reason_kind": "not_scored"})
            continue
        if score_row.get("not_rated"):
            excluded.append({"ticker": ticker, "company_name": company_name, "reason_kind": "not_rated"})
            continue
        risk = business_risk(score_row)
        if risk is None:
            excluded.append({"ticker": ticker, "company_name": company_name, "reason_kind": "not_rated"})
            continue
        upside_pct = risk_reward_upside_pct(row)
        if upside_pct is None:
            excluded.append({"ticker": ticker, "company_name": company_name, "reason_kind": "missing_data"})
            continue
        hurdle = floor + slope * risk
        above_by = upside_pct - hurdle
        plotted.append({
            "ticker": ticker, "company_name": company_name,
            "risk": risk, "upside_pct": upside_pct,
            "upside_pct_capped": min(upside_pct, RISK_REWARD_UPSIDE_CAP_PCT),
            "capped": upside_pct > RISK_REWARD_UPSIDE_CAP_PCT,
            "price": price, "intrinsic_value": iv, "currency": row.get("currency"),
            "composite": row.get("composite"), "value_score": row.get("value_score"),
            "hurdle": hurdle, "above_by": above_by,
            "above_line": above_by >= 0,
            "dims": {key: _risk_reward_dim_raw(score_row, key) for key in RISK_REWARD_WEIGHTS},
            "current_headwind": score_row.get("current_headwind"),
        })
    return {"plotted": plotted, "excluded": excluded}


def _apply_sticky_buffer(merit_ordered, n, incumbent_tickers, score_key=None, log=print):
    """TASK 48 (Director-directed, 12 Nov 2026) - the shared sticky-
    buffer cut, used by BOTH select_top100_pool()'s real main-200/ASX-
    extension cuts and _simulate_pool_generic()'s shadow-preview
    equivalent, so the real selection and every preview can never
    disagree on this rule. `merit_ordered` is a FULL candidate list
    already sorted by `score_key` descending (same convention every
    caller already follows); `n` is the naive top-N size (POOL_SIZE or
    the ASX extension's own `needed`); `score_key` defaults to
    `lambda r: r["value_score"]` (today's plain formula) - a caller
    using a shadow Value Score variant (v2/moat/v2_moat/...) passes
    its own sort key, the exact same one it already uses to build
    `merit_ordered` itself, so the buffer is always evaluated against
    whichever Value Score variant is actually active - this is what
    makes the rule work correctly under every combination of
    TOP200_QUALITY_V2_LIVE/TOP200_MOAT_BLEND_LIVE/TOP200_QUALITY_
    EXCEPTION_LIVE (each of those only ever changes WHICH score this
    function is handed, never this function's own buffer logic).

    Rule: the naive top-`n` slice is `merit_ordered[:n]`, with
    `naive_cutoff` = the n-th row's own score. Any INCUMBENT (ticker
    in `incumbent_tickers`) ranked BELOW that cut, whose own score is
    still >= naive_cutoff - STICKY_BUFFER_POINTS, is kept anyway - a
    non-incumbent at the exact same score gets no such allowance (it
    simply isn't in `incumbent_tickers`). The pool stays EXACTLY size
    `n` (or fewer only if `merit_ordered` itself has fewer than `n`
    candidates total - same edge case the un-buffered cut already
    has): for every incumbent kept this way, the LOWEST-scoring NON-
    incumbent already inside the naive top-`n` is displaced instead -
    "the lowest-scoring would-be entrants are held out, not the
    incumbents," the Director's own exact wording. If more incumbents
    qualify for the buffer than there are non-incumbent (entrant)
    slots to displace (a degenerate, tightly-clustered-scores case),
    the HIGHEST-scoring qualifying incumbents are kept first (closest
    to the cut-off, the Director's own "within 2.0 points" framing
    read as a priority order) and the rest simply don't fit - the
    pool's exact size is never violated either way.

    Returns (selected_rows, naive_cutoff) - `selected_rows` re-sorted
    by `score_key` descending (the same order every caller's own un-
    buffered cut already produces), `naive_cutoff` unaffected by the
    buffer itself (it's always the real top-`n` cut-off - exactly
    the figure "Near the cut-off"/the admin preview need to measure
    distance against). `naive_cutoff` is None when `merit_ordered` is
    empty."""
    if score_key is None:
        score_key = lambda r: r["value_score"]
    if n <= 0 or not merit_ordered:
        return [], None
    naive_pool = merit_ordered[:n]
    naive_cutoff = score_key(naive_pool[-1])
    if len(naive_pool) < n:
        # Fewer candidates than the target size at all - nothing below
        # the cut to buffer in, the un-buffered cut already keeps
        # everyone there is.
        return naive_pool, naive_cutoff

    rest = merit_ordered[n:]
    buffered_candidates = sorted(
        (r for r in rest
         if r["ticker"] in incumbent_tickers and score_key(r) >= naive_cutoff - STICKY_BUFFER_POINTS),
        key=score_key, reverse=True,
    )
    if not buffered_candidates:
        return naive_pool, naive_cutoff

    entrant_slots = sorted(
        (r for r in naive_pool if r["ticker"] not in incumbent_tickers),
        key=score_key,
    )
    n_buffer = min(len(buffered_candidates), len(entrant_slots))
    if n_buffer == 0:
        log(f"[top100] sticky buffer: {len(buffered_candidates)} incumbent(s) qualified "
            f"but 0 entrant slots available to displace - no room, pool size unaffected")
        return naive_pool, naive_cutoff

    kept_buffered = buffered_candidates[:n_buffer]
    displaced_tickers = {r["ticker"] for r in entrant_slots[:n_buffer]}
    final_pool = [r for r in naive_pool if r["ticker"] not in displaced_tickers] + kept_buffered
    final_pool.sort(key=score_key, reverse=True)
    log(f"[top100] sticky buffer: kept {n_buffer} incumbent(s) within "
        f"{STICKY_BUFFER_POINTS} pts of the cut-off ({', '.join(sorted(r['ticker'] for r in kept_buffered))}), "
        f"displaced {n_buffer} lowest-scoring entrant(s) "
        f"({', '.join(sorted(displaced_tickers))}) to keep the count at {n}")
    return final_pool, naive_cutoff

# Top 100 selection freshness fix (30 Sep 2026, owner-directed). Root
# cause of the reported bug ("Top 100 still shows the old list"):
# select_top100_pool() used to keep each ticker's MAX Long Score across
# every saved universe file with no freshness check at all - a weekday-
# pinned universe (Aristocrats, S&P 600) that only gets nightly-repriced
# (never a real full rescan - reprice recomputes from the STORED
# Intrinsic Value, never a fresh DCF) kept serving a stale valuation
# indefinitely, while looking fresh because ITS OWN file's repriced_at
# kept advancing. Fixed by picking, per ticker, the candidate row with
# the NEWEST generated_at (the last full fundamentals scan) - never the
# highest Long Score alone - among ELIGIBLE candidate files only (see
# select_top100_pool()'s own docstring for exactly what "eligible"
# excludes).
#
# A row whose winning candidate is older than this many days is still
# used (there is nothing fresher to prefer), but flagged stale_
# valuation=1 so the page can disclose it rather than silently serving
# it as if it were current.
POOL_MAX_FULL_SCAN_AGE_DAYS = 10

# Tag stored on every pool row (top100_pool.pool_selection_rule) - lets
# top100_render.py's changes strip detect a selection-RULE change (as
# opposed to an ordinary night-to-night pool change) between current_
# pool() and previous_pool(), and suppress the New/Dropped/Awaiting
# diff for the one night that comparison would otherwise be artificial
# (comparing pools chosen under two different rules). Bump this string
# again if this selection rule itself changes in the future.
POOL_SELECTION_RULE = "freshest_v1"

# Top 100 Commit 3 (27 Sep 2026, owner-reported): explicit share-class
# pairs - the SAME underlying company listed under two tickers. GOOG and
# GOOGL both appeared in the 27 Sep Top 100, each fully AI-scored, because
# select_top100_pool()'s own dedupe (below) is by TICKER, and the S&P 500/
# Nasdaq 100 lists legitimately carry both classes as separate index
# members - that's correct for the Scanner/every other page, but wrong for
# a "Top 100 distinct companies" shortlist. _dedupe_share_classes() below
# collapses each pair to whichever ticker has the higher average traded
# volume BEFORE scoring, so the loser's slot goes to the next real
# candidate and the pair never both reach the AI batch.
#
# Deliberately an explicit, hand-maintained set, never inferred from
# company-name similarity (see _report_undocumented_same_name_duplicates()
# below, which only ever REPORTS a same-name pair outside this set - it
# never merges one). A ticker not listed here is never touched by the
# dedupe, however similar its company name looks to another row's.
#
# Data-correctness audit A3b (27 Sep 2026): moved to share_class_engine.py
# (imported at the top of this file) so it's the single source of truth
# for every valuation path that needs to know "is this ticker part of a
# known multi-class company" (that module's own whole_company_shares()
# reuses it too) - same name, so nothing else in this file had to change.


def _is_flagged_stale(row):
    """True if this raw scan row is the "not currently trading" ghost-
    price flag (nightly_scan.analyze_ticker_lite()'s own guard,
    "Trading Status" == "stale") - excluded from the Top 100 pool for
    the same reason every other ranking on this site already excludes
    it (Scanner/Top5/ValueMap/standout/alerts - see snapshot_store.
    flagged_stale_tickers()'s own docstring): a flagged ticker's own
    Value Score/price/MOS are exactly the numbers this guard exists to
    distrust."""
    return row.get("Trading Status") == "stale"


def _is_dcf_unreliable(row):
    """DCF-unreliable pool exclusion (1 Oct 2026, owner-directed, Part
    B finding): True when nightly_scan.py's own "DCF Unreliable" field
    (resolver_engine.dcf_looks_unreliable() - intrinsic value more than
    DCF_SANITY_MULTIPLE=3.0x the price, i.e. MOS > 66.7%) is truthy on
    this raw scan row. Excluded from the Top 100 pool for the same
    reason _is_flagged_stale() excludes a stale-price row: the Value
    Score's MOS component is clamped at 50, so a 97% MOS row collects
    the full MOS points and gets pushed into the pool purely on a model
    artefact, costing an Opus call that returns NOT RATED (8 of the 12
    names on the reported shelf were already flagged this way). Display/
    scoring-only fields (Value Score weights, MOS clamp, calculate_long_
    score(), stored scores) are untouched - this is pool ELIGIBILITY
    only, same class of rule as _is_flagged_stale()."""
    return bool(row.get("DCF Unreliable"))


def top200_quality_exception_live():
    """TASK 37 (Director-directed, 6 Nov 2026, ADBE case): the switch
    admitting a DCF-unreliable (>DCF_SANITY_MULTIPLE price) row into
    the Top 200 pool's own eligibility check when it is a genuinely
    high-quality, well-moated business that the 3x rule would
    otherwise eject purely for a big price fall (ADBE, 5 Nov 2026
    S&P 500 scan: price 246.44, intrinsic value 750.64 = 3.05x, MOS
    67.2%, Quality 87, Moat 95 - Top 200 score would be 62.8, well
    inside the pool, but DCF Unreliable=True excludes it today). MOS
    is already CLAMPED at 50 in the Value Score (ranking_engine.
    MOS_CLAMP), so admitting such a row can never inflate its score
    beyond what any normal row could already reach - the exception
    only lets a genuinely strong business back IN, it never rewards
    the inflated multiple itself.

    Re-read on every call (same unset/""/0/off=OFF, 1/on=ON pattern as
    ranking_engine.top200_moat_blend_live()) so the Director can flip
    it live after reviewing the 12 Nov preview, without a redeploy.
    Claude Code never sets this - the Director does, on Railway, only
    after that review."""
    raw = (os.environ.get("TOP200_QUALITY_EXCEPTION_LIVE") or "").strip().lower()
    return raw in ("1", "on")


# TASK 37's own eligibility thresholds - named constants per the
# Director's own explicit instruction ("Constants named").
QUALITY_EXCEPTION_MIN_MOAT = 80.0
QUALITY_EXCEPTION_MIN_QUALITY = 70.0
# TASK 41 item 4 (Director-approved design change, 8 Nov 2026, GQG.AX
# live case): an UPPER cap on the exception itself - GQG.AX (iv/price
# 7.41-7.88x across different runs) passed every other condition
# (Quality 100, Moat 90.9) and was being admitted, but a multiple this
# extreme is past the point where "high-quality company, model looks
# unreliable because of a big price fall" (the ADBE case this
# exception exists for, 3.05x) is still the most likely explanation -
# it starts to look more like the model (or an input feeding it) being
# wrong outright. Gated the same way as the exception itself
# (TOP200_QUALITY_EXCEPTION_LIVE) - never a second, separate switch.
QUALITY_EXCEPTION_MAX_MULTIPLE = 4.0
# fcf_valuation_engine.py's own three non-statement-derived fcf_source
# values (see normalized_base_and_series()/_ocf_based_base_and_series()'s
# own docstrings) - every OTHER value ("ocf-normcapex", "fcf-median",
# "net_income_financials", "ocf_fallback_financials") IS real
# statement-derived history, which is what the Director's own "FCF
# source is real statement history (not 'info'/'none'/manual)"
# condition means.
_QUALITY_EXCEPTION_NON_STATEMENT_FCF_SOURCES = ("info", "none", "manual", None)

# TASK 45 item 5 (Director-directed, 12 Nov 2026, 12 Nov live preview
# review): cyclicals excluded from the high-quality exception entirely
# - a cyclical business's Moat/Quality readings are typically measuring
# earnings at (or near) the TOP of its cycle, exactly where a DCF is
# most likely to overshoot - LTM (LATAM Airlines, 3.67x) and HMY
# (Harmony Gold, 3.20x) both passed every other condition in today's
# preview. The exception is built for a genuinely durable business
# having one bad DCF input (the ADBE case), never for a cyclical
# business whose "quality" is itself cycle-dependent. Matched against
# the row's own stored "Sector" (Yahoo's own broad sector string,
# lowercased) - Energy and Basic Materials (which already covers gold/
# metals mining; Yahoo classifies a gold miner like HMY under "Basic
# Materials") are both caught this way. Airlines is NOT its own Yahoo
# sector (airlines sit under "Industrials", shared with many non-
# cyclical names) - see _quality_exception_excluded_airline() below for
# that separate, industry-level check.
QUALITY_EXCEPTION_EXCLUDED_SECTORS = frozenset({"energy", "basic materials"})


def _quality_exception_excluded_airline(ticker, log=print):
    """TASK 45 item 5 (Director-directed, 12 Nov 2026): Airlines is a
    Yahoo .info["industry"] value, not a .info["sector"] one (Yahoo
    puts airlines under sector "Industrials") - and only "Sector" is
    stored on the scan row at all (see nightly_scan.py's own row-
    building), so this needs its own fresh look-up rather than a row-
    level check like QUALITY_EXCEPTION_EXCLUDED_SECTORS above.

    Reads fundamentals_data.get_bundle(ticker)'s own already-cached
    info dict - the SAME bundle quality_v2_engine.py/moat_engine.py
    already fetched moments earlier in this same nightly pass (a cache
    hit for every ticker that reaches here), identical "zero extra
    network cost" precedent as deep_dive_engine.py's own Quality v2
    Deep Dive line look-up. Called only for a row that's ALREADY DCF-
    unreliable and has ALREADY passed every other _quality_exception_
    admits() condition (a small minority of rows per night), never for
    every row in the universe.

    Never raises - a lookup failure is logged and returns False (this
    EXTRA check simply can't rule the ticker out that night; every
    other _quality_exception_admits() condition still applies as
    normal, same fail-open-on-the-new-check-only posture as every other
    defensive per-ticker guard in this function)."""
    try:
        info = (fundamentals_data.get_bundle(ticker) or {}).get("info") or {}
    except Exception as e:
        log(f"[top100] quality exception: {ticker} airline-industry lookup failed "
            f"(non-fatal, exception admission proceeds on its other criteria): {e}")
        return False
    return "airline" in (info.get("industry") or "").lower()


def _quality_exception_admits(row):
    """TASK 37's own eligibility test for the high-quality exception to
    the 3x DCF-unreliable exclusion. Independent of the env gate
    (top200_quality_exception_live()) - callers check the gate
    separately, same split moat_blend keeps between its own gate and
    the pure math. Admits a row ONLY when ALL of:
      - Moat >= QUALITY_EXCEPTION_MIN_MOAT (row's own stored "Moat")
      - Quality >= QUALITY_EXCEPTION_MIN_QUALITY (row's own "Quality" -
        the SAME v1 input ranking_engine.recompute_value_score()/
        calculate_long_score() read for the active Top 200 formula
        today; Quality V2 is not wired into that formula at all yet -
        see ranking_engine.recompute_value_score()'s own docstring -
        so there is nothing else to read here. If/when Quality V2 ever
        becomes the active formula input, THIS must be updated to read
        whichever input is active then, per the Director's own "v1
        today, Quality v2 if/when that goes live" instruction.)
      - "Share Count Flagged" is not truthy (nightly_scan.py's own
        fcf_valuation_engine share-count-estimation disclosure flag)
      - "FCF Source" is real statement history, not one of
        _QUALITY_EXCEPTION_NON_STATEMENT_FCF_SOURCES
      - not _is_flagged_stale(row) (Trading Status != "stale")
      - "Intrinsic Source" == "dcf" (a pe-blend/none valuation was
        never a real DCF to begin with - the 3x sanity check doesn't
        meaningfully apply there, and admitting it would be reasoning
        from a number this exception isn't built to evaluate)
      - Intrinsic Value / Price <= QUALITY_EXCEPTION_MAX_MULTIPLE (4.0)
        (TASK 41 item 4, Director-approved design change, 8 Nov 2026,
        GQG.AX live case: a multiple past this point is no longer the
        "good company, big price fall" shape this exception is built
        for - a missing/zero Price or Intrinsic Value fails this
        condition too, same "never defaults to admit" rule as every
        other check here)
      - row's own "Sector" is not one of QUALITY_EXCEPTION_EXCLUDED_
        SECTORS (TASK 45 item 5, Director-directed, 12 Nov 2026,
        12 Nov live preview review: Energy, Basic Materials - which
        already covers gold/metals mining - are excluded; a cyclical's
        high Moat/Quality readings typically reflect cyclical-PEAK
        earnings, exactly where a DCF overshoots). Airlines - not its
        own Yahoo sector - is checked SEPARATELY by the caller via
        _quality_exception_excluded_airline() (needs a fresh info
        look-up this pure, row-only function doesn't make).
    Never raises - a missing/None field on ANY of these simply fails
    that one condition (never defaults to "admit")."""
    moat = row.get("Moat")
    quality = row.get("Quality")
    if moat is None or quality is None:
        return False
    if moat < QUALITY_EXCEPTION_MIN_MOAT or quality < QUALITY_EXCEPTION_MIN_QUALITY:
        return False
    if row.get("Share Count Flagged"):
        return False
    if row.get("FCF Source") in _QUALITY_EXCEPTION_NON_STATEMENT_FCF_SOURCES:
        return False
    if _is_flagged_stale(row):
        return False
    if row.get("Intrinsic Source") != "dcf":
        return False
    iv, price = row.get("Intrinsic Value"), row.get("Price")
    if not iv or not price or price <= 0 or (iv / price) > QUALITY_EXCEPTION_MAX_MULTIPLE:
        return False
    if (row.get("Sector") or "").strip().lower() in QUALITY_EXCEPTION_EXCLUDED_SECTORS:
        return False
    return True


def quality_exception_admitted_rows(rows):
    """TASK 37's own report helper - the subset of a simulate_pool_*
    result's "rows"/"rows_v2" dict that the high-quality DCF-unreliable
    exception actually admitted (row["quality_exception_admitted"] is
    only ever True when _build_best_by_ticker() ran with the exception
    forced/switched on AND the row itself was DCF-unreliable AND
    passed _quality_exception_admits() - see that function's own
    docstring). Each entry already carries ticker/company_name/price/
    intrinsic_value/quality/moat/value_score (and, on the combined-
    setup simulation, value_score_v2_moat) - a caller wanting "the
    multiple" computes intrinsic_value/price itself, never stored as
    its own field (trivially derived, never worth letting go stale)."""
    return [r for r in (rows or {}).values() if r.get("quality_exception_admitted")]


def _is_fallback_financials(row):
    """Commit 4 of instruction_financials_income_store_and_top200_
    guard.md (4 Oct 2026, Director-directed), switch-gated: True when
    this row's "FCF Source" is "ocf_fallback_financials" - a
    financials-mode ticker (bank/insurer/...) whose DCF ended up on
    the OCF path anyway (no financials_income_store entry, or fewer
    than two usable positive net-income years - see fcf_valuation_
    engine.normalized_base_and_series()'s own fallback). Excluded from
    the Top 100 pool the same way a DCF-unreliable row is: operating
    cash flow for a financial includes float/deposit flows that aren't
    shareholder cash, so a fallback value is a worse base to rank/score
    from, not a genuine net-income-based valuation.

    ONLY called when financials_classifier.is_financials_store_live()
    is True (see this function's own call site) - with the switch OFF,
    "ocf_fallback_financials" is a pre-existing tag nightly_scan.py
    already produced before this instruction existed (fewer than two
    positive net-income years happens independently of the switch), so
    this exclusion must never fire then: select_top100_pool()'s output
    stays byte-identical with the switch off, fallback rows in the
    fixture or not, exactly as before this instruction."""
    return row.get("FCF Source") == "ocf_fallback_financials"


def _financials_pool_ineligible(row):
    """COMMIT B1 of instruction_top200_blank_replies_and_financials_gap.md
    (5 Oct 2026, Director-directed), switch-gated: True when this row's
    net-income path was abandoned - "FCF Source" is anything other than
    "net_income_financials" - for a FINANCIALS-MODE row. Supersedes
    _is_fallback_financials() above, which only caught the single
    source "ocf_fallback_financials" and missed "info" (the Director's
    own reported example, IVZ) and "none" (a financials-mode DCF with
    no usable base at all): the same OCF/float-pollution problem that
    motivated excluding "ocf_fallback_financials" in Commit 4 applies
    just as much to a financials-mode row that fell all the way through
    to info["freeCashflow"] or to no base at all - it is still not a
    genuine net-income-based valuation.

    "ocf_fallback_financials" is itself mode-exclusive (no standard-mode
    path ever produces it - see fcf_valuation_engine.normalized_base_
    and_series()'s own fallback), so it is excluded unconditionally,
    same as _is_fallback_financials() always did - this keeps pre-B1
    fixtures that never set "Is Financials Mode" working unchanged.
    "info" and "none" ARE shared with standard mode (an ordinary OCF-
    unavailable fallback), so for those two this only excludes the row
    when nightly_scan.py's new "Is Financials Mode" field (this
    instruction's own addition, sourced from fcf_valuation_engine.
    dcf_intrinsic_value()'s "is_financials_mode" meta) is explicitly
    True.

    ONLY called when financials_classifier.is_financials_store_live()
    is True (see this function's own call site) - with the switch OFF,
    select_top100_pool()'s output stays byte-identical, exactly as
    _is_fallback_financials() already guaranteed."""
    source = row.get("FCF Source")
    if source == "ocf_fallback_financials":
        return True
    if source in ("info", "none"):
        return bool(row.get("Is Financials Mode"))
    return False


def _dedupe_share_classes(best_by_ticker, log=print):
    """Top 100 Commit 3 (27 Sep 2026, owner-reported): collapses every
    SHARE_CLASS_PAIRS pair BOTH of whose tickers are still in
    `best_by_ticker` (mutated in place, called BEFORE pool = sorted(...)
    [:POOL_SIZE] and therefore before any scoring) down to ONE -
    whichever has the higher "avg_volume" (nightly_scan.py's own
    "Average Volume", off the already-fetched .info - see that field's
    own comment there). A None avg_volume never wins over a real
    number; if BOTH sides are unknown, falls back to the higher
    value_score (the same ordering the pool itself sorts by, so the
    tiebreak is at least consistent with how the rest of selection
    already ranks these two rows). Deleting the loser here is what
    frees its slot for the next real candidate and keeps it out of the
    AI batch entirely - nothing downstream ever sees it. Never touches
    a ticker outside SHARE_CLASS_PAIRS. Sets "also_trades_as" on the
    surviving row (the OTHER ticker it collapsed) so the page can show
    it (top100_render.py's own row header, "also trades as {ticker}") -
    absent/None on every row that isn't the winner of a real pair."""
    for pair in SHARE_CLASS_PAIRS:
        present = [t for t in pair if t in best_by_ticker]
        if len(present) < 2:
            continue

        def _volume_then_value_key(t):
            row = best_by_ticker[t]
            vol = row.get("avg_volume")
            return (vol if isinstance(vol, (int, float)) else -1, row.get("value_score") or 0)

        present.sort(key=_volume_then_value_key, reverse=True)
        winner, *losers = present
        for loser in losers:
            log(f"[top100] share-class dedupe: kept {winner} (avg vol "
                f"{best_by_ticker[winner].get('avg_volume')!r}) over {loser} (avg vol "
                f"{best_by_ticker[loser].get('avg_volume')!r}) - same company, per "
                f"SHARE_CLASS_PAIRS")
            del best_by_ticker[loser]
        best_by_ticker[winner]["also_trades_as"] = losers[0]


# Director: next batch, TASK A (14 Oct 2026, "Cross-listed companies -
# correcting your TASK 4 finding"). Evidence from production logs (the
# 2026-10-14 23:00 UTC selection's own "[top100] same company name,
# NOT in SHARE_CLASS_PAIRS" lines): real cross-market pairs (QSR/
# QSR.TO, GFL/GFL.TO, CS.TO/CSC.AX, NWS.AX/NWSA, and more) both compete
# for the pool today, since SHARE_CLASS_PAIRS only covers a SAME-
# exchange different-share-class pair, never a cross-exchange same-
# company one. Normalized company names a human has reviewed by hand
# and found to be a FALSE match (two unrelated companies that happen
# to share an identical company_name string) go here - never auto-
# populated, empty until a real one is found.
CROSS_LISTED_EXCLUDE = frozenset()

# TASK 14 (18 Oct 2026, Director-directed, owner decision): the
# audience is Australian - when a cross-listed group has an ASX
# listing whose own daily traded value clears this floor, it's kept
# over a higher-traded-value foreign listing (RIO.L kept over RIO.AX
# today, etc. - see _dedupe_cross_listings()'s own TASK 14 docstring
# for the full rule order). Below this floor, an ASX listing that's
# genuinely illiquid falls back to today's rule rather than being
# preferred on name alone.
ASX_PREFERENCE_MIN_TRADED_VALUE_USD = 1_000_000


def _cross_listing_traded_value_usd(row):
    """avg_volume x price, converted to USD via fcf_valuation_engine.
    fx_rate() - the SAME existing FX conversion function every other
    currency-aware valuation path in this codebase already uses, never
    a second one. None if avg_volume/price is missing, or fx_rate()
    itself has no basis for a rate ("unavailable" - never invented).
    trading_currency_for(ticker, info=None) - no live info blob at
    this point in selection, same "no per-ticker network call at THIS
    point" rule _build_best_by_ticker()'s own sector-fallback comment
    already documents - falls back to the ticker's own suffix, exactly
    like peer_context.market_for()'s own country lookup already does
    for the SAME ticker."""
    avg_volume = row.get("avg_volume")
    price = row.get("price")
    if not isinstance(avg_volume, (int, float)) or not isinstance(price, (int, float)):
        return None
    currency = fcf_valuation_engine.trading_currency_for(row["ticker"], info=None)
    if currency == "USD":
        rate = 1.0
    else:
        rate, _source = fcf_valuation_engine.fx_rate(currency, "USD")
        if rate is None:
            return None
    return avg_volume * price * rate


def _dedupe_cross_listings(best_by_ticker, log=print):
    """Director: next batch, TASK A. Groups best_by_ticker by the SAME
    normalized company_name match _report_undocumented_same_name_
    duplicates() below already uses (.strip().lower(), never a second
    matcher) - but, unlike that function, ACTS on a group once at
    least two of its tickers map to DIFFERENT countries via peer_
    context.market_for() (the SAME function the Top 200 preview
    already uses). A same-country same-name duplicate is left
    completely alone here - it stays exactly as today, reported-only
    by _report_undocumented_same_name_duplicates() below, never auto-
    merged (that function's own "never merge on company-name
    similarity alone" rule still applies in full to anything this
    function doesn't touch).

    Called right after _dedupe_share_classes() (same call site, same
    "mutated in place, before scoring" contract) - a SHARE_CLASS_PAIRS
    pair is already collapsed to one ticker before this function ever
    groups by name, so the two mechanisms never fight over the same
    pair.

    Winner: higher traded value in a common currency (_cross_listing_
    traded_value_usd() above - avg_volume x price, converted to USD).
    If EITHER side's traded value can't be computed (missing avg_
    volume/price, or fx_rate() has no rate at all), falls back to the
    higher recomputed Value Score for the WHOLE comparison - never a
    half-traded-value, half-Value-Score mix, and never a 1.0 FX
    assumption standing in for a missing rate. Deletes every loser,
    exactly like _dedupe_share_classes() (frees its pool slot, keeps
    it out of the AI batch). Sets "also_trades_as" on the survivor,
    reusing the SAME display field _dedupe_share_classes() already
    sets and top100_render.py already renders - never a second,
    parallel badge - but only when the survivor doesn't already carry
    one (a ticker that already won a SHARE_CLASS_PAIRS merge keeps
    THAT relationship shown; this function's own merge still removes
    the cross-listed loser from the pool either way).

    CROSS_LISTED_EXCLUDE above is checked first, by normalized name -
    a name on that list is never grouped for this function at all.

    TASK 14 (18 Oct 2026, Director-directed, owner decision - "the
    audience is Australian"): an ASX listing is now preferred over a
    higher-traded-value foreign listing, checked BEFORE the traded-
    value rule above, in this order:
      1. If the group has one or more ASX listings (peer_context.
         market_for() == "Australia"), pick the best ASX candidate
         among them using TODAY's own rule (traded value, Value Score
         fallback) - scoped to just the ASX tickers, so a group with
         several ASX listings still picks exactly one before this
         step goes any further.
      2. If that ASX candidate's own traded value is >=
         ASX_PREFERENCE_MIN_TRADED_VALUE_USD, it wins the WHOLE group
         outright, regardless of a foreign listing's traded value.
      3. Otherwise (no ASX listing in the group at all, or the ASX
         candidate's traded value is below the floor - including
         "unavailable", never treated as meeting a floor), falls
         through to today's rule UNCHANGED, over the full group (the
         ASX ticker stays a candidate there too - it can still win on
         an ordinary traded-value/Value-Score basis even when it
         doesn't clear the ASX-preference floor)."""
    by_name = {}
    for ticker, row in best_by_ticker.items():
        name = (row.get("company_name") or "").strip().lower()
        if not name or name in CROSS_LISTED_EXCLUDE:
            continue
        by_name.setdefault(name, []).append(ticker)

    for name, tickers in by_name.items():
        if len(tickers) < 2:
            continue
        countries = {t: peer_context.market_for(t) for t in tickers}
        if len(set(countries.values())) < 2:
            continue  # every ticker in this name group is the SAME country - leave alone

        traded_values = {t: _cross_listing_traded_value_usd(best_by_ticker[t]) for t in tickers}

        winner = None
        rule = None  # "asx_preference" | "traded_value" | "value_score"
        asx_tickers = [t for t in tickers if countries[t] == "Australia"]
        if asx_tickers:
            if any(traded_values[t] is None for t in asx_tickers):
                asx_candidate = max(
                    asx_tickers, key=lambda t: best_by_ticker[t].get("value_score") or 0)
            else:
                asx_candidate = max(asx_tickers, key=lambda t: traded_values[t])
            _asx_traded_value = traded_values[asx_candidate]
            if (_asx_traded_value is not None
                    and _asx_traded_value >= ASX_PREFERENCE_MIN_TRADED_VALUE_USD):
                winner, rule = asx_candidate, "asx_preference"

        if winner is None:
            if any(v is None for v in traded_values.values()):
                ranked = sorted(tickers, key=lambda t: best_by_ticker[t].get("value_score") or 0,
                                 reverse=True)
                rule = "value_score"
            else:
                ranked = sorted(tickers, key=lambda t: traded_values[t], reverse=True)
                rule = "traded_value"
            winner = ranked[0]

        losers = [t for t in tickers if t != winner]
        for loser in losers:
            _loser_tv = traded_values[loser]
            _loser_tv_str = f"${_loser_tv:,.0f}" if _loser_tv is not None else "unavailable"
            if rule == "asx_preference":
                log(f"[top100] cross-listing dedupe: kept {winner} (ASX listing, "
                    f"traded value ${traded_values[winner]:,.0f}/day, at/above the "
                    f"${ASX_PREFERENCE_MIN_TRADED_VALUE_USD:,.0f} ASX-preference floor) "
                    f"over {loser} (traded value {_loser_tv_str}) - same company "
                    f"({name!r}), {countries[winner]} vs {countries[loser]}, ASX "
                    f"preference, not in SHARE_CLASS_PAIRS")
            elif rule == "traded_value":
                log(f"[top100] cross-listing dedupe: kept {winner} (traded value "
                    f"${traded_values[winner]:,.0f}) over {loser} (traded value "
                    f"{_loser_tv_str}) - same company ({name!r}), "
                    f"{countries[winner]} vs {countries[loser]}, traded value, "
                    f"not in SHARE_CLASS_PAIRS")
            else:
                log(f"[top100] cross-listing dedupe: kept {winner} (Value Score "
                    f"{best_by_ticker[winner].get('value_score') or 0:.1f}) over {loser} "
                    f"(Value Score {best_by_ticker[loser].get('value_score') or 0:.1f}) - same "
                    f"company ({name!r}), {countries[winner]} vs {countries[loser]}, traded "
                    f"value unavailable for at least one side, not in SHARE_CLASS_PAIRS")
            del best_by_ticker[loser]
        if not best_by_ticker[winner].get("also_trades_as"):
            # Director PART 2 review (3-ticker News Corp group,
            # NWS.AX/NWSA/NWSLV.AX): a group of more than 2 tickers has
            # more than one loser - record ALL of them (comma-joined
            # into the same single TEXT field/i18n "{ticker}" slot
            # top100_store.py's also_trades_as column and top100_
            # render.py's chip already use), never just losers[0],
            # which silently dropped the third ticker's identity from
            # the display badge while still correctly excluding it from
            # scoring/the pool either way.
            best_by_ticker[winner]["also_trades_as"] = ", ".join(losers)


def _report_undocumented_same_name_duplicates(best_by_ticker, log=print):
    """Top 100 Commit 3 (27 Sep 2026, owner-reported): after
    _dedupe_share_classes() above has already collapsed every
    DOCUMENTED pair down to one ticker, groups whatever tickers remain
    by normalized company name - any group still holding more than one
    ticker is a same-name duplicate SHARE_CLASS_PAIRS doesn't cover.
    Report-only, exact-name match (deliberately never fuzzy - "never
    merge on company-name similarity alone" applies doubly to even
    DETECTING a merge candidate this way): logs once per group, never
    removes or merges anything itself. Reviewed by hand; a genuine pair
    gets added to SHARE_CLASS_PAIRS explicitly, never auto-added here."""
    by_name = {}
    for ticker, row in best_by_ticker.items():
        name = (row.get("company_name") or "").strip().lower()
        if not name:
            continue
        by_name.setdefault(name, []).append(ticker)
    for name, tickers in by_name.items():
        if len(tickers) > 1:
            log(f"[top100] same company name, NOT in SHARE_CLASS_PAIRS - review and add "
                f"by hand if genuine: {sorted(tickers)} all show company_name={name!r}")


# TASK 22 (Director-directed, 27 Oct 2026): "Foreign US-listed" is a
# scanner_engine.USA_UNIVERSES member (country USA, for scan-table/
# currency purposes - see that list's own comment), so is_top200_
# excluded()'s derived "non-US, non-Australian" default below would
# NOT exclude it on its own - it needs its own explicit extra entry
# here, UNLIKE Nikkei 225/the five European markets (none of which are
# in AUSTRALIA_UNIVERSES or USA_UNIVERSES at all, so the derived rule
# already covers them). TEST STAGE ONLY, per this task's own item 3;
# removing this entry is a one-line code change, but going live is
# meant to be an ENV-VAR-ONLY change instead - see is_top200_excluded()
# itself for why this set is only even consulted when TOP200_EXCLUDED_
# UNIVERSES is unset.
_TOP200_EXTRA_EXCLUDED_WHEN_UNSET = frozenset({"Foreign US-listed"})


def is_top200_excluded(universe):
    """Director's next round, item 3 (8 Oct 2026, instruction_health_
    fixes_chart_and_new_markets.md): "a Top 200 exclusion separate
    from privacy: a list of universes that may be public on the
    Scanner but are kept out of the Top 200." A universe's PRIVACY
    (scan_store.is_private_universe() - whether its rows are visible
    to anyone but the owner at all) and its TOP 200 ELIGIBILITY
    (this function) are two independent levers: making TSX 60 public
    on the Scanner must never, by itself, let it start winning Top
    200 slots - that needs its OWN, separate go-ahead.

    TOP200_EXCLUDED_UNIVERSES env var (comma-separated), re-read on
    every call (same convention as every other switch in this
    module), overrides the code default entirely when SET (even to
    an empty string - "nothing is excluded" is a valid explicit
    choice) - including _TOP200_EXTRA_EXCLUDED_WHEN_UNSET above: a set
    env var that omits "Foreign US-listed" means it is NOT excluded,
    full stop, exactly like any other universe. Unset: the code
    default is DERIVED, not a hand-maintained name list - "every non-
    US, non-Australian universe" (the Director's own words), i.e. not
    in scanner_engine.AUSTRALIA_UNIVERSES or scanner_engine.
    USA_UNIVERSES - PLUS _TOP200_EXTRA_EXCLUDED_WHEN_UNSET above (TASK
    22's own one addition to an otherwise still-fully-derived rule).
    Deriving the non-US/non-AU half this way (rather than hand-listing
    FTSE 100/TSX 60/.../DAX/...) means a BRAND NEW non-US/non-AU
    universe a future part adds is automatically Top-200-excluded from
    day one, with no name to remember to add anywhere."""
    raw = os.environ.get("TOP200_EXCLUDED_UNIVERSES")
    if raw is not None:
        excluded = {u.strip() for u in raw.split(",") if u.strip()}
        return universe in excluded
    if universe in _TOP200_EXTRA_EXCLUDED_WHEN_UNSET:
        return True
    return universe not in scanner_engine.AUSTRALIA_UNIVERSES and universe not in scanner_engine.USA_UNIVERSES


def _eligible_scan_payloads(log=print):
    """Top 100 selection freshness fix (30 Sep 2026, owner-directed):
    {universe: payload} for every saved universe file that's actually
    ELIGIBLE to win a ticker's pool slot - loaded via scan_store.
    load_scan_raw() ONCE per file (never re-opened), so the caller can
    read generated_at/repriced_at/attention_lite/degraded straight off
    the same payload dict it already has, with no second read.

    Excluded, each logged once with a reason:
      - "imported" (unchanged - never part of Top 100 at all).
      - DERIVED universes (scheduler_engine._DERIVED_UNIVERSE_PARENTS) -
        a derived file (e.g. "ASX 100") is itself just a filtered VIEW
        of its parent(s)' own rows (e.g. "ASX 200"/"ASX 300"), rebuilt
        from whatever the parents' OWN generated_at already is - letting
        it win a ticker slot in its own right would only ever duplicate
        or shadow the parent's own freshness, never add real information.
      - PRIVATE universes (scan_store.is_private_universe()).
      - TOP-200-EXCLUDED universes (is_top200_excluded(), above) - a
        SEPARATE lever from privacy, next round item 3: a universe can
        be public on the Scanner and still never compete for a Top 200
        slot.
      - ORPHANED universes - a saved file whose universe name isn't in
        today's live NIGHTLY_UNIVERSES cadence map at all (renamed or
        retired since that file was written) is no longer maintained by
        anything; its rows can silently age forever with nothing to ever
        refresh them, so they're excluded from winning outright rather
        than competing on a frozen "freshness" that will never improve.
      - `degraded` files (scan_store.save_scan()'s own flag - completed
        for fewer tickers than its own completeness threshold, kept only
        because no better prior scan existed) - a partial scan is exactly
        the kind of lower-confidence data this fix exists to stop from
        silently winning a slot over a complete, if slightly older, one.
    """
    cadence_map = scheduler_engine.nightly_universe_cadence()
    out = {}
    # Stage 1b (3 Oct 2026, Director-directed): list_saved_universes()'s
    # own default (include_private=False) already excludes a private
    # universe silently - include_private=True here instead, so this
    # function can log the skip explicitly (same visibility as the
    # "orphaned" skip just below) rather than the candidate simply never
    # appearing with no trace of why.
    for universe in scan_store.list_saved_universes(include_private=True):
        if universe == IMPORTED_UNIVERSE:
            continue
        if universe in scheduler_engine._DERIVED_UNIVERSE_PARENTS:
            continue
        if scan_store.is_private_universe(universe):
            log(f"[top100] skipped private universe {universe!r}")
            continue
        if is_top200_excluded(universe):
            log(f"[top100] skipped universe {universe!r} - excluded from the Top "
                f"200 (TOP200_EXCLUDED_UNIVERSES; separate from its privacy status)")
            continue
        if universe not in cadence_map:
            log(f"[top100] selection: skipping {universe!r} - orphaned "
                f"(not in the current NIGHTLY_UNIVERSES cadence map)")
            continue
        payload = scan_store.load_scan_raw(universe)
        if not payload:
            continue
        if payload.get("degraded"):
            log(f"[top100] selection: skipping {universe!r} - degraded scan")
            continue
        out[universe] = payload
    return out


def moat_coverage(log=print):
    """TASK 35 item A5 (6 Nov 2026, Director-directed): "confirm every
    scan row carries a Moat score... report coverage %; rows without a
    moat must not be unfairly penalised." Reads the SAME eligible scan
    payloads _build_best_by_ticker()/select_top100_pool() themselves
    read (_eligible_scan_payloads() - never a second, independently-
    resolved universe list), one pass over every row in every eligible
    universe's own saved file - read-only, no network, no write.

    The "not unfairly penalised" half of A5 is a code-level guarantee,
    not a number this function reports: recompute_value_score()'s
    moat_blend=True path always passes moat_score=row.get("Moat") (None
    for a row with no stored Moat) straight into calculate_long_score(),
    whose own moat_blend branch falls through to its existing missing-
    moat reweighting whenever moat_score is None (see that function's
    own docstring) - a row with no Moat is reweighted across its OTHER
    four components, never scored as if Moat were zero.

    Returns {"overall": {"with_moat": int, "total": int, "pct": float},
    "by_universe": {universe: {"with_moat", "total", "pct"}}} - `pct`
    is None for a universe with zero rows (nothing to divide by)."""
    payloads = _eligible_scan_payloads(log=log)
    by_universe = {}
    overall_with_moat = 0
    overall_total = 0
    for universe, payload in payloads.items():
        rows = payload.get("rows") or []
        total = len(rows)
        with_moat = sum(1 for r in rows if r.get("Moat") is not None)
        by_universe[universe] = {
            "with_moat": with_moat, "total": total,
            "pct": (with_moat / total * 100.0) if total else None,
        }
        overall_with_moat += with_moat
        overall_total += total
    return {
        "overall": {
            "with_moat": overall_with_moat, "total": overall_total,
            "pct": (overall_with_moat / overall_total * 100.0) if overall_total else None,
        },
        "by_universe": by_universe,
    }


def _recompute_value_score(row):
    """Top 100 selection freshness fix, 2.2 (30 Sep 2026, owner-
    directed): "one ranking rule" - Long Score recomputed from the
    chosen row's own stored components with discovery_measured=False
    for EVERY ticker, the only rule available for every universe (a
    lite-scanned universe's own stored Long Score never had a real
    Discovery signal to measure in the first place - see ranking_
    engine.calculate_long_score()'s own discovery_measured docstring -
    while a full-attention universe's stored Long Score DID use a real
    one; blending the two AS STORED would rank a lite row and a full
    row for the same company under two different formulas). Never
    raises - a row missing Quality/MOS entirely (shouldn't happen for
    anything that reached this far) resolves via calculate_long_score's
    own None-tolerant clamping, same as every other caller.

    TASK 35 item A1 (6 Nov 2026, Director-directed, BKNG live case): a
    thin wrapper around ranking_engine.recompute_value_score() (the ONE
    shared "what does the Top 200 rank this row on" formula - see that
    function's own docstring) - moat_blend only when BOTH
    TOP200_MOAT_BLEND_LIVE (re-read every call) AND moat_engine.MOAT_
    IN_VALUE_SCORE are on. Neither is ever set by Claude Code - the
    Director flips TOP200_MOAT_BLEND_LIVE on Railway only after
    reviewing the 12 Nov shadow preview (simulate_pool_moat()/
    simulate_pool_v2_moat() below). With it unset (the default), this
    function's return value is byte-identical to before this task -
    every one of this function's 3 existing call sites (selection,
    preview_candidates_by_country(), _prescore_candidates()) is
    unaffected until the Director flips the switch.

    TASK 43 (11 Nov 2026, Director-directed): ALSO swaps the Quality
    INPUT to Quality V2 - falling back to the live Quality (v1) when
    this row has no Quality V2 at all, the SAME fallback _recompute_
    value_score_v2()/_recompute_value_score_v2_moat() already use for
    their own shadow fields - when ranking_engine.top200_quality_v2_
    live() is on. With BOTH that switch and TOP200_MOAT_BLEND_LIVE on
    (and moat_engine.MOAT_IN_VALUE_SCORE), this function's return
    value is then byte-identical to _recompute_value_score_v2_moat(row)
    - no second, diverging formula for the Director's own "must match
    the preview's 'Quality v2 + Moat blend' option exactly" requirement.
    With TOP200_QUALITY_V2_LIVE unset (the default), the Quality input
    is completely untouched - byte-identical to before this task."""
    if ranking_engine.top200_quality_v2_live():
        quality_v2 = row.get("Quality V2")
        quality = quality_v2 if quality_v2 is not None else row.get("Quality")
        row = dict(row)
        row["Quality"] = quality
    return ranking_engine.recompute_value_score(
        row, moat_blend=ranking_engine.top200_moat_blend_live() and moat_engine.MOAT_IN_VALUE_SCORE,
    )


def _recompute_value_score_v2(row):
    """TASK 32 (Director-directed, owner request, 5 Nov 2026) - SHADOW
    MODE / TEST ONLY: the exact same recompute as _recompute_value_
    score() above, but with the row's "Quality V2" shadow score
    (quality_v2_engine.py's "through-the-cycle", one-off-excluded
    Quality - see that module's own docstring) in place of the live
    "Quality". Everything else (MOS %, Psychology, Discovery (lite),
    discovery_measured=False) is identical to the live recompute - only
    the Quality input differs.

    TASK 40 (Director-directed, 8 Nov 2026, review finding): FALLS
    BACK to the row's live "Quality" (v1) when "Quality V2" is missing
    - an older scan file saved before TASK 32, or a ticker this run's
    shadow computation hasn't reached yet - rather than returning
    None. This previously made a row with no v2 look like it had
    dropped out of the v2 preview entirely (None sorts fine via
    _value_score_v2_sort_key()'s own separate fallback to "value_
    score", but every DISPLAY table that reads "value_score_v2"
    directly - the diff tables, the quality-exception admitted-rows
    list - showed a blank). The fallback here produces the EXACT SAME
    NUMBER _value_score_v2_sort_key() already substitutes (mode=
    "current" on the live Quality), so there is no second, diverging
    source of truth - this just stops hiding it. best_by_ticker's own
    "quality_v2_missing" flag (set alongside this field, see that call
    site's own comment) is what a caller checks to tell "this IS v2"
    apart from "this fell back to v1" - never silently assumed. Still
    None when this row has no "Quality" at all either (should not
    happen for a real scanned row - defensive only). Never read by
    select_top100_pool()'s own sort/slice (which only ever reads
    "value_score") - shadow/display only, consumed by simulate_pool_v2()
    below for the owner's "Quality v2 preview" admin panel."""
    quality_v2 = row.get("Quality V2")
    quality = quality_v2 if quality_v2 is not None else row.get("Quality")
    if quality is None:
        return None
    return ranking_engine.calculate_long_score(
        quality, row.get("MOS %") or 0.0, row.get("Psychology"),
        row.get("Discovery (lite)") or 0, discovery_measured=False,
    )


def _recompute_value_score_moat(row):
    """TASK 35 item A3 (6 Nov 2026, Director-directed) - SHADOW MODE /
    TEST ONLY: the live Quality, blended with this row's stored "Moat"
    score (mode="moat_blend"), computed UNCONDITIONALLY regardless of
    TOP200_MOAT_BLEND_LIVE/moat_engine.MOAT_IN_VALUE_SCORE - same "always
    compute the shadow field, only the live selection itself is gated"
    pattern as "quality_v2"/"value_score_v2" above. A row with no stored
    Moat score (missing from this universe's own nightly scan - see A5's
    coverage check) falls through to calculate_long_score()'s own
    missing-moat reweighting (moat_score=None), same as the live gated
    path would. Never read by select_top100_pool()'s own sort/slice -
    consumed solely by simulate_pool_moat() below for the owner's "Moat
    blend preview" admin panel."""
    return ranking_engine.recompute_value_score(row, moat_blend=True)


def _recompute_value_score_v2_moat_peak_fear(ticker, row):
    """TASK 42 item 6a (Director-directed, 8 Nov 2026, CSL.AX case) -
    SHADOW MODE / TEST ONLY: the COMBINED v2_moat scenario
    (_recompute_value_score_v2_moat() above) with ONE more swap - the
    Psychology input's fear term replaced by drop_chip_engine.fear_
    from_peak() (the SAME 3-year-peak math the live drop chip/replay
    tool use), greed/fomo left exactly as nightly_scan.py computed
    them tonight - matching the Director's own root-cause finding
    ("fear uses a 63-day window... while greed/FOMO penalise the
    bounce above MA50"), never a wholesale re-derivation of all three.

    FALLS BACK to _recompute_value_score_v2_moat(row) (the real,
    unmodified v2_moat score - a documented no-op, never a crash or a
    guessed number) whenever any input this swap needs is missing:
      - row["Fear"]/row["Greed"]/row["Fomo"] (TASK 42 item 6a's own
        new additive nightly_scan.py fields) - None for EVERY row
        scanned before tonight's first run with this task's own change
        deployed, so this function is a documented no-op until the
        next nightly scan populates them for real.
      - drop_chip_store.get(ticker) (TASK 39's own nightly job) - None
        for a ticker that isn't currently a pool/extension member (the
        only scope drop_chip_store covers at all) or whose tonight's
        drop-chip computation failed/was skipped.
      - fear_from_peak() returning None (no peak price on record).

    This fallback-not-crash design means simulate_pool_v2_moat_peak_
    fear() below is always callable, even on today's already-cached
    scan data - it just reports "identical to the real v2_moat preview
    for every row" until BOTH this task's nightly_scan.py change and a
    fresh scan have actually run, which this sandbox cannot do itself
    (no network access) - see the TASK 42 report for this disclosure."""
    fallback = _recompute_value_score_v2_moat(row)
    fear_old, greed, fomo = row.get("Fear"), row.get("Greed"), row.get("Fomo")
    if fear_old is None or greed is None or fomo is None:
        return fallback

    drop_entry = drop_chip_store.get(ticker)
    if not drop_entry:
        return fallback
    # TASK 53 (Director-directed, 13 Nov 2026, RR.L live case): the
    # SAME "peak many multiples of current price is still-unrepaired
    # pence data, not a real reading" guard compute_peak_and_drop()
    # itself already applies to drop_pct/chip_shown - fear_from_peak()
    # reads peak_price/current_price directly, bypassing both, so it
    # needs its own check against the same "peak_implausible" flag
    # rather than trusting an implausible peak here too.
    if drop_entry.get("peak_implausible"):
        return fallback
    peak_fear = drop_chip_engine.fear_from_peak(drop_entry.get("current_price"), drop_entry.get("peak_price"))
    if peak_fear is None:
        return fallback

    quality_v2 = row.get("Quality V2")
    quality = quality_v2 if quality_v2 is not None else row.get("Quality")
    if quality is None:
        return None
    row_with_peak_fear = dict(row)
    row_with_peak_fear["Quality"] = quality
    row_with_peak_fear["Psychology"] = peak_fear - greed - fomo
    return ranking_engine.recompute_value_score(row_with_peak_fear, moat_blend=True)


def _recompute_value_score_v2_moat(row):
    """TASK 35 item A3 (6 Nov 2026, Director-directed) - SHADOW MODE /
    TEST ONLY: the COMBINED scenario - "Quality V2" (quality_v2_
    engine.py's through-the-cycle score) blended with this row's stored
    "Moat" score, both at once.

    TASK 40 (Director-directed, 8 Nov 2026, review finding): FALLS
    BACK to the live "Quality" when "Quality V2" is missing - same
    fallback, same "stops hiding a value the sort key already
    substitutes" reasoning as _recompute_value_score_v2() above (this
    fallback produces the exact same number _recompute_value_score_
    moat() already computes). A missing Moat score alone never
    withholds this either way (falls through to calculate_long_
    score()'s own missing-moat reweighting, same as _recompute_value_
    score_moat() above). None only when this row has no "Quality" at
    all (defensive only)."""
    quality_v2 = row.get("Quality V2")
    quality = quality_v2 if quality_v2 is not None else row.get("Quality")
    if quality is None:
        return None
    row_with_quality = dict(row)
    row_with_quality["Quality"] = quality
    return ranking_engine.recompute_value_score(row_with_quality, moat_blend=True)


def _build_best_by_ticker(log=print, quality_exception_override=None,
                           watch_tickers=None, watch_diag=None, excluded_diag=None):
    """`excluded_diag` (TASK 83, Director-directed, 28 Nov 2026 - CIG
    case): OPTIONAL out-parameter, same zero-cost-when-None convention
    as `watch_diag` just below - None (every existing caller except
    select_top100_pool()'s own new use) pays nothing extra. When given
    (an ordinary dict the caller owns), MUTATED in place with {ticker:
    first reason this ticker was ever skipped a row for} for EVERY
    ticker any per-row rule skips tonight (not just the fixed watch
    set `watch_diag` is scoped to) - "stale"/"dcf_unreliable"/"fund"/
    "fallback_financials" from the per-row checks below, "dedupe" from
    the share-class/cross-listing loss captured the same way watch_
    diag's own dedupe case already is. A ticker that reaches best_by_
    ticker anyway (a different universe's clean row, or simply never
    hit a skip at all) still ends up with an entry here if it was EVER
    skipped once - exactly like watch_diag's "a reason this ticker got
    skipped at least once" semantics - so the caller must check
    membership in the final best_by_ticker return value before trusting
    an entry here as "this ticker never became a candidate," same
    caveat watch_diag's own docstring already states.

    `quality_exception_override` (TASK 37, 6 Nov 2026, Director-
    directed): None (every existing caller, unchanged) reads the real
    env gate (top200_quality_exception_live()) - today's live
    behaviour, switch off. True/False lets a shadow-preview simulation
    force the exception on/off WITHOUT touching the env var itself
    (simulate_pool_quality_exception()/simulate_pool_v2_moat_and_
    exception() below pass True) - no env mutation, so nothing here
    ever risks leaving TOP200_QUALITY_EXCEPTION_LIVE set from a
    preview run.

    `watch_tickers`/`watch_diag` (TASK 65, Director-directed, 15 Nov
    2026, NU case): OPTIONAL out-parameter bookkeeping for select_
    top100_pool()'s own "[top100_watch]" diagnostic log - every
    existing caller (None/None, unchanged) pays nothing extra beyond
    one cheap `is not None` check per row and gets byte-identical
    behaviour. When BOTH are given, `watch_diag` (an ordinary dict the
    caller owns) is MUTATED in place - never returned, so this
    function's own 2-tuple return shape every caller already unpacks
    is completely unaffected - recording, for every ticker in
    `watch_tickers` seen in at least one eligible row this run,
    {"seen": True, "exclude_reason": <first reason this ticker was
    ever skipped a row for, or None>}. A ticker that reaches best_by_
    ticker through a DIFFERENT universe's clean row after being
    skipped in an earlier one still ends up in the real return value
    as normal - `exclude_reason` here is purely informational "a
    reason this ticker got skipped at least once," read by the
    caller's own log line ONLY for a ticker that is NOT in the final
    best_by_ticker (a ticker that did make it never needs a reason).
    The dedupe-removal case (a watched ticker's winning row entered
    best_by_ticker but was then dropped by _dedupe_share_classes()/
    _dedupe_cross_listings() below) is captured separately, right
    after those two calls, since that's the only point a ticker can
    disappear AFTER already being a clean, eligible candidate.

    The deduped, eligibility-filtered candidate pool select_top100_
    pool() builds every call - extracted into its own function (COMMIT
    3 of instruction_top200_unrated_and_blank_replies_combined.md, 5
    Oct 2026) purely so backfill_preview() can read the SAME merit-
    ordered candidate universe select_top100_pool() itself would use
    tonight, without duplicating a single line of this logic. No
    behaviour change versus the inline version this replaced - same
    eligible-universe read, same per-row DCF-unreliable/fallback-
    financials exclusion, same freshest-row-wins/Long-Score-tiebreak
    best_candidate selection, same recomputed Value Score, same share-
    class dedupe and same-name-duplicate report. Read-only: reads
    already-saved scan files (scan_store, via _eligible_scan_payloads())
    and the financials-mode switch, writes nothing, calls no network -
    identical safety profile to select_top100_pool() itself before its
    own first write."""
    eligible = _eligible_scan_payloads(log=log)
    now = datetime.now(timezone.utc)

    # ticker -> the winning candidate's (generated_at datetime, row's own
    # stored Long Score, row dict, universe name, generated_at raw string)
    # - kept as a single running "best so far" per ticker (freshest first,
    # Long Score tie-break) rather than a list of every candidate, since
    # nothing downstream needs the losing candidates.
    best_candidate = {}
    # DCF-unreliable pool exclusion (1 Oct 2026, owner-directed; extended
    # 2 Oct 2026 after the 23:00 UTC crash - see the now-removed assert
    # near the end of this function for what broke). A row is excluded
    # here if EITHER nightly_scan.py's stored "DCF Unreliable" flag is
    # truthy (scan-time price) OR resolver_engine.dcf_looks_unreliable()
    # is true against the row's CURRENT raw Intrinsic Value/Price (which
    # can differ from scan time - nightly repricing runs between scan-
    # save and this selection). Checking both here, before best_candidate
    # is ever built, means a row can never reach the pool on a stale
    # "looked fine at scan time" flag - closing the staleness race that
    # let 'CARG' through the old per-row skip and into the (now deleted)
    # end-of-function assert, crashing the whole job with no pool saved.
    # Counts both reasons separately for the summary log line below; the
    # distinct excluded tickers (insertion order, capped at 20 for the
    # log line) are shared across both reasons, same cap the old single-
    # reason line already used. A ticker excluded here from ONE
    # universe's row can still enter the pool via a different universe's
    # clean row for the same ticker, same as any other per-row skip.
    dcf_unreliable_excluded_count = 0
    dcf_unreliable_excluded_tickers = []
    dcf_unreliable_by_stored_flag = 0
    dcf_unreliable_by_current_price = 0
    # TASK 37 (6 Nov 2026, Director-directed, ADBE case): resolved ONCE
    # per call (quality_exception_override lets a shadow preview force
    # it without touching the env var - see this function's own
    # docstring). quality_exception_shadow_tickers tracks every row
    # that WOULD pass _quality_exception_admits() regardless of
    # whether the gate actually admitted it - this is what the preview
    # simulations (always called with override=True) surface; with
    # the gate OFF (today's live state) nothing here changes which
    # rows reach best_candidate, only this shadow bookkeeping.
    quality_exception_live = (
        top200_quality_exception_live() if quality_exception_override is None
        else quality_exception_override
    )
    quality_exception_admitted_count = 0
    quality_exception_shadow_tickers = []
    # TASK 4 (Director, 16 Oct 2026, "keep funds/investment trusts out
    # of the Top 200"): nightly_scan.py already sets row["Is Fund"] for
    # a non-US/non-AU row whose Sector matches _FUND_SECTOR_NAMES (its
    # own "no company valuation for a fund" guard - Intrinsic Value/
    # MOS % are already None for these rows), and the pre-score step
    # already honours it - but this selection loop never checked it,
    # so a fund row with a surviving Long Score (from before its
    # valuation fields were nulled, or from a stale/legacy scan) could
    # still win a pool slot. Checked here, same per-row "continue"
    # pattern as the DCF-unreliable/stale checks above/below.
    fund_excluded_count = 0
    fund_excluded_tickers = []
    # Commit 4 of instruction_financials_income_store_and_top200_
    # guard.md: read ONCE per call, not per row - is_financials_store_
    # live() is a cheap env lookup but there's no reason to repeat it
    # for every row in every universe.
    _financials_store_live = financials_classifier.is_financials_store_live()
    fallback_financials_excluded_count = 0
    fallback_financials_excluded_tickers = []
    # TASK 65 (Director-directed, 15 Nov 2026, NU case): the watch set
    # itself, as a real set (never re-hashed per row) - `watch_diag` is
    # left completely untouched (not even an empty dict) when either
    # argument is missing, so a caller's own `if watch_diag is not
    # None:` checks downstream never need an extra guard.
    _watch = frozenset(watch_tickers) if (watch_tickers and watch_diag is not None) else frozenset()

    def _watch_seen(ticker):
        if ticker in _watch:
            watch_diag.setdefault(ticker, {"seen": True, "exclude_reason": None})["seen"] = True

    def _watch_excluded(ticker, reason):
        if ticker in _watch:
            entry = watch_diag.setdefault(ticker, {"seen": True, "exclude_reason": None})
            if entry.get("exclude_reason") is None:
                entry["exclude_reason"] = reason

    def _record_excluded(ticker, reason):
        if excluded_diag is not None and ticker not in excluded_diag:
            excluded_diag[ticker] = reason

    for universe, payload in eligible.items():
        gen_raw = payload.get("generated_at")
        try:
            gen_dt = datetime.fromisoformat(gen_raw) if gen_raw else None
        except ValueError:
            gen_dt = None
        if gen_dt is None:
            # No usable timestamp at all (shouldn't happen for a file
            # save_scan() itself wrote) - treat as "as old as possible"
            # so a ticker with any other timestamped candidate always
            # prefers it, never this one.
            gen_dt = datetime.min.replace(tzinfo=timezone.utc)
        for row in payload.get("rows") or []:
            # Defensive per-row guard (2 Oct 2026, owner-directed): the
            # Top 100 job must never crash on one bad row's data - any
            # exception evaluating a single row's eligibility is logged
            # and that row is skipped, not raised, so one malformed
            # candidate can never take down the entire nightly selection
            # the way the old end-of-function assert did.
            try:
                ticker = (row.get("Ticker") or "").strip().upper()
                row_long_score = row.get("Long Score")
                if not ticker or row_long_score is None:
                    continue
                _watch_seen(ticker)
                if _is_flagged_stale(row):
                    _watch_excluded(ticker, "stale")
                    _record_excluded(ticker, "stale")
                    continue
                stored_unreliable = _is_dcf_unreliable(row)
                current_unreliable = resolver_engine.dcf_looks_unreliable(
                    row.get("Intrinsic Value"), row.get("Price"))
                # TASK 41 item 2 (Director-directed, 8 Nov 2026, STJ.L
                # live case): `stored_unreliable or current_unreliable`
                # was a one-directional staleness guard - it caught a row
                # that looked fine at scan time but has since become
                # unreliable as price moved (current_unreliable turning
                # True), but never the OPPOSITE direction: a row flagged
                # unreliable at SCAN time (stored_unreliable=True, an
                # older price/IV pair) whose CURRENT repriced ratio has
                # since fallen back under the sanity multiple. STJ.L's
                # live case: current iv/price=2.80 (genuinely under 3x,
                # so dcf_looks_unreliable() on today's own Intrinsic
                # Value/Price returns False) still routed through this
                # branch - and needed the TASK 37 quality exception to be
                # admitted at all - purely because its stale scan-time
                # flag was still True. dcf_looks_unreliable() itself
                # returns False both when the ratio is genuinely fine AND
                # when IV/Price are missing/invalid (it has no separate
                # "not computable" signal - see its own docstring), so
                # "computable" is checked explicitly here: when today's
                # Intrinsic Value/Price are both present and Price > 0,
                # current_unreliable is the one true signal (it already
                # reflects today's own numbers, in both directions);
                # stored_unreliable is used only as a fallback when
                # today's ratio genuinely can't be computed at all (a
                # missing/zero price or IV on this row).
                _current_ratio_computable = bool(row.get("Intrinsic Value")) and bool(row.get("Price")) \
                    and (row.get("Price") or 0) > 0
                effective_unreliable = current_unreliable if _current_ratio_computable else stored_unreliable
                exception_admitted_row = False
                if effective_unreliable:
                    # TASK 37 (6 Nov 2026, Director-directed): the
                    # high-quality exception - checked BEFORE this row
                    # is excluded, never after (there's no "after" for
                    # a `continue`d row). _quality_exception_admits()
                    # is evaluated regardless of the gate so the
                    # shadow bookkeeping below always reflects "would
                    # this row pass", even with the gate off; only
                    # exception_admitted_row (gate AND eligible) ever
                    # lets the row fall through to normal eligibility
                    # instead of being excluded.
                    # TASK 45 item 5 (Director-directed, 12 Nov 2026):
                    # the airline check only ever runs for a row that's
                    # ALREADY passed every other criterion (Python's
                    # `and` short-circuits) - a fresh bundle look-up,
                    # but only for the small minority of rows that
                    # reach this point, and a cache hit for all of them.
                    exception_eligible = (
                        _quality_exception_admits(row)
                        and not _quality_exception_excluded_airline(ticker, log=log)
                    )
                    if exception_eligible and ticker not in quality_exception_shadow_tickers:
                        quality_exception_shadow_tickers.append(ticker)
                    if quality_exception_live and exception_eligible:
                        exception_admitted_row = True
                        quality_exception_admitted_count += 1
                        _iv, _price = row.get("Intrinsic Value"), row.get("Price")
                        _mult = (_iv / _price) if (_iv and _price) else None
                        _mult_str = f"{_mult:.2f}" if _mult is not None else "n/a"
                        log(f"[top100] quality exception: {ticker} iv/price={_mult_str} "
                            f"quality={row.get('Quality')} moat={row.get('Moat')}")
                    else:
                        dcf_unreliable_excluded_count += 1
                        # TASK 41 item 2: this split now follows which
                        # signal `effective_unreliable` actually came
                        # from (today's own ratio when computable, the
                        # scan-time flag only as a fallback) rather than
                        # `stored_unreliable` directly - see that
                        # variable's own comment above.
                        if _current_ratio_computable:
                            dcf_unreliable_by_current_price += 1
                        else:
                            dcf_unreliable_by_stored_flag += 1
                        if ticker not in dcf_unreliable_excluded_tickers:
                            dcf_unreliable_excluded_tickers.append(ticker)
                        _watch_excluded(ticker, "DCF-unreliable")
                        _record_excluded(ticker, "dcf_unreliable")
                        continue
                if row.get("Is Fund"):
                    fund_excluded_count += 1
                    if ticker not in fund_excluded_tickers:
                        fund_excluded_tickers.append(ticker)
                    _watch_excluded(ticker, "fund")
                    _record_excluded(ticker, "fund")
                    continue
                if _financials_store_live and _financials_pool_ineligible(row):
                    fallback_financials_excluded_count += 1
                    if ticker not in fallback_financials_excluded_tickers:
                        fallback_financials_excluded_tickers.append(ticker)
                    _watch_excluded(ticker, "fallback-financials")
                    _record_excluded(ticker, "fallback_financials")
                    continue
                prev = best_candidate.get(ticker)
                key = (gen_dt, row_long_score)
                if prev is None or key > (prev[0], prev[1]):
                    best_candidate[ticker] = (gen_dt, row_long_score, row, universe, gen_raw, exception_admitted_row)
            except Exception as e:
                log(f"[top100] selection: skipping row with eligibility-check "
                    f"error ({row.get('Ticker', '?')!r} in {universe}): {e}")
                continue

    if dcf_unreliable_excluded_count:
        _shown = dcf_unreliable_excluded_tickers[:20]
        _more = f" (+{len(dcf_unreliable_excluded_tickers) - 20} more)" if len(dcf_unreliable_excluded_tickers) > 20 else ""
        log(f"[top100] selection: excluded {dcf_unreliable_excluded_count} "
            f"DCF-unreliable row(s) ({dcf_unreliable_by_stored_flag} by stored flag, "
            f"{dcf_unreliable_by_current_price} by current price): {', '.join(_shown)}{_more}")

    if quality_exception_admitted_count:
        log(f"[top100] quality exception: admitted {quality_exception_admitted_count} "
            f"otherwise-DCF-unreliable row(s) tonight")

    if fund_excluded_count:
        _fund_shown = fund_excluded_tickers[:20]
        _fund_more = (f" (+{len(fund_excluded_tickers) - 20} more)"
                      if len(fund_excluded_tickers) > 20 else "")
        log(f"[top100] selection: excluded {fund_excluded_count} "
            f"fund row(s): {', '.join(_fund_shown)}{_fund_more}")

    if fallback_financials_excluded_count:
        _fshown = fallback_financials_excluded_tickers[:20]
        _fmore = (f" (+{len(fallback_financials_excluded_tickers) - 20} more)"
                  if len(fallback_financials_excluded_tickers) > 20 else "")
        log(f"[top100] selection: excluded {fallback_financials_excluded_count} "
            f"fallback-financials row(s): {', '.join(_fshown)}{_fmore}")

    best_by_ticker = {}
    for ticker, (gen_dt, row_long_score, row, universe, gen_raw, exception_admitted_row) in best_candidate.items():
        age_days = (now - gen_dt).total_seconds() / 86400.0
        stale_valuation = age_days > POOL_MAX_FULL_SCAN_AGE_DAYS
        recomputed_value_score = _recompute_value_score(row)
        best_by_ticker[ticker] = {
                    "ticker": ticker,
                    "company_name": row.get("Company Name"),
                    "universe": universe,
                    "value_score": recomputed_value_score,
                    # Audit trail (2.2): the winning row's own stored
                    # Long Score, BEFORE the discovery_measured=False
                    # recompute above - never read by any sort/
                    # selection/composite_score(), display/debugging
                    # only.
                    "value_score_source_row": row_long_score,
                    # Freshness fields (this fix's own load-bearing
                    # addition) - generated_at is the winning candidate's
                    # own file timestamp; source_universe_generated_at is
                    # kept identical to it today (there is only ever one
                    # source per selection), added as its own column so
                    # a future selection rule that draws a row's display
                    # fields and its generated_at from two DIFFERENT
                    # places has somewhere to record that divergence
                    # without another schema change.
                    "generated_at": gen_raw,
                    "source_universe_generated_at": gen_raw,
                    "stale_valuation": stale_valuation,
                    "pool_selection_rule": POOL_SELECTION_RULE,
                    "mos_pct": row.get("MOS %"),
                    "price": row.get("Price"),
                    "intrinsic_value": row.get("Intrinsic Value"),
                    # TASK 13 (18 Oct 2026, Director-directed, URGENT):
                    # was "AUD" if ticker.endswith(".AX") else "USD" -
                    # written back when the pool was ASX+US only, so
                    # every .L/.TO (and, from 19 Oct, European) member
                    # was stored as USD regardless of its real listing
                    # currency. No live Yahoo `info` blob is available
                    # at this point in selection, so info=None - the
                    # exact same calling convention
                    # _cross_listing_traded_value_usd() and
                    # preview_candidates_by_country() already use for
                    # this same reason. No second rule.
                    "currency": fcf_valuation_engine.trading_currency_for(ticker, info=None),
                    # v2 amendment: the raw scan row's own "Psychology"
                    # number (nightly_scan.py's fear-greed-fomo score,
                    # same field snapshot_store._PUBLIC_FIELD_MAP already
                    # exposes publicly) - carried through so the page can
                    # show a free, NEVER-SCORED sentiment chip (fearful/
                    # neutral/greedy) without re-deriving or re-fetching
                    # anything. Never fed into composite_score() - purely
                    # a display read, same "display flag only" status as
                    # the tradability chip's own spread%.
                    "psychology": row.get("Psychology"),
                    # Top 100 Commit 5 (25 Sep 2026, owner-reported,
                    # industry mock): the sector tag, same "carried
                    # through for a display-only tag, never fed into
                    # composite_score()" status as psychology just above
                    # - the page refines it with the Deep Dive's own
                    # finer industry string where cached (top100_render.
                    # _finer_industry_by_ticker()).
                    #
                    # Sector fallback (27 Sep 2026, owner-reported):
                    # scanner_engine.sector_for_ticker(ticker, scan_row=
                    # row) instead of the bare row.get("Sector") this
                    # used to be - identical result for every ticker
                    # whose WINNING row already carries a "Sector" (the
                    # common case, unchanged), but for a ticker whose
                    # winning row came from a sector-less universe (e.g.
                    # Nasdaq 100 via the Invesco CSV/static fallback,
                    # Russell lists - see nightly_scan.run_universe_
                    # scan()'s own _sector_by_ticker comment) this falls
                    # through to the site's own persistent sector_cache_
                    # store (written through by every OTHER universe's
                    # scan that DOES carry a sector for the same ticker),
                    # then the ASX static map - so an S&P 500 member that
                    # also happens to be a Nasdaq 100 constituent no
                    # longer loses its sector just because the Nasdaq 100
                    # row happened to win on Value Score. company_info is
                    # deliberately omitted here (no per-ticker network
                    # call at THIS point in selection) - a ticker still
                    # blank after this falls to the bounded one-shot
                    # yfinance fill below (_fill_missing_sectors()).
                    "sector": scanner_engine.sector_for_ticker(ticker, scan_row=row),
                    # Dividend yield display (26 Sep 2026, owner-approved
                    # mock): the raw scan row's own "Dividend Yield %"
                    # (nightly_scan.py's Dividend TTM / Price), same
                    # "carried through for display only, never fed into
                    # composite_score() or any sort/selection" status as
                    # psychology/sector above.
                    "dividend_yield_pct": row.get("Dividend Yield %"),
                    # Results-driven Top 100 refresh (27 Sep 2026,
                    # owner-directed): the raw scan row's own "Most
                    # Recent Quarter" (nightly_scan.py's ISO-date read of
                    # yfinance's mostRecentQuarter), same "carried
                    # through" status as dividend_yield_pct above - but
                    # unlike every prior carried-through field, this one
                    # is NOT display-only: top100_engine._unscored_
                    # tickers() reads it to decide whether a pooled
                    # company needs a fresh AI score. Still never fed
                    # into composite_score()/any sort/selection here.
                    "most_recent_quarter": row.get("Most Recent Quarter"),
                    # Top 100 Commit 3 (27 Sep 2026, owner-reported): the
                    # raw scan row's own "Average Volume" - dedupe input
                    # only (_dedupe_share_classes() below), never fed
                    # into composite_score()/any sort/selection here.
                    "avg_volume": row.get("Average Volume"),
                    # TASK 32 (Director-directed, owner request, 5 Nov
                    # 2026) - SHADOW MODE / TEST ONLY: the winning row's
                    # live Quality (display/debug only - the REAL
                    # Quality input select_top100_pool() already scored
                    # this row with is "value_score_source_row"/the
                    # stored Long Score above, not this field) plus the
                    # "through-the-cycle" shadow fields (quality_v2_
                    # engine.py) - "quality_v2"/"quality_v2_meta" (None
                    # if this scan row predates TASK 32 or the shadow
                    # computation hasn't reached this ticker yet) and
                    # "value_score_v2" (_recompute_value_score_v2()
                    # above - the SAME MOS %/Psychology/Discovery as
                    # "value_score", only the Quality input swapped).
                    # NEVER read by the sort/slice two lines below this
                    # function's own caller uses ("value_score" only) -
                    # consumed solely by simulate_pool_v2() for the
                    # owner's "Quality v2 preview" admin panel.
                    "quality": row.get("Quality"),
                    "quality_v2": row.get("Quality V2"),
                    "quality_v2_meta": row.get("Quality V2 Meta"),
                    # TASK 40 (Director-directed, 8 Nov 2026, review
                    # finding): True whenever this row has no "Quality
                    # V2" at all - the flag a caller checks to tell
                    # "value_score_v2 is a REAL v2 figure" apart from
                    # "value_score_v2 fell back to live Quality" (see
                    # _recompute_value_score_v2()'s own docstring for
                    # why that fallback exists now rather than None).
                    "quality_v2_missing": row.get("Quality V2") is None,
                    "value_score_v2": _recompute_value_score_v2(row),
                    # TASK 35 item A3 (6 Nov 2026, Director-directed) -
                    # SHADOW MODE / TEST ONLY: same "always compute the
                    # shadow fields, only live selection is gated"
                    # pattern as quality_v2/value_score_v2 just above -
                    # "moat" (display/debug only, None if this scan row
                    # has no stored Moat score - see _attach_moat()'s
                    # own docstring), "value_score_moat" (live Quality +
                    # Moat blend) and "value_score_v2_moat" (Quality V2
                    # + Moat blend, the combined scenario). NEVER read
                    # by the sort/slice two lines below this function's
                    # own caller uses ("value_score" only) - consumed
                    # solely by simulate_pool_moat()/simulate_pool_v2_
                    # moat() below for the owner's shadow preview panel.
                    "moat": row.get("Moat"),
                    "value_score_moat": _recompute_value_score_moat(row),
                    "value_score_v2_moat": _recompute_value_score_v2_moat(row),
                    # TASK 42 item 6a (8 Nov 2026, Director-directed) -
                    # SHADOW MODE / TEST ONLY: same "always compute the
                    # shadow field" pattern as every sibling above, but
                    # see _recompute_value_score_v2_moat_peak_fear()'s
                    # own docstring for the documented no-op-until-next-
                    # scan caveat (today's cached rows have no stored
                    # "Fear"/"Greed"/"Fomo" yet). Never read by select_
                    # top100_pool()'s own sort/slice - consumed solely
                    # by simulate_pool_v2_moat_peak_fear() below for the
                    # owner's shadow preview panel.
                    "value_score_v2_moat_peak_fear": _recompute_value_score_v2_moat_peak_fear(ticker, row),
                    # TASK 37 (6 Nov 2026, Director-directed, ADBE
                    # case): True only when THIS winning row was
                    # DCF-unreliable AND the quality exception's gate
                    # was on (real or forced via quality_exception_
                    # override) AND it passed _quality_exception_
                    # admits() - set in the per-row loop above, never
                    # re-derived here. Display only (top100_render.py's
                    # own "Admitted: ..." chip) - never read by the
                    # sort/slice this function's own caller uses.
                    "quality_exception_admitted": exception_admitted_row,
                }

    # TASK 65 (Director-directed, 15 Nov 2026): a watched ticker that
    # made it this far (a clean, eligible candidate) can still be
    # removed by either dedupe pass below (its own pair partner winning
    # the slot) - the ONLY point in this function a ticker disappears
    # AFTER already being otherwise eligible, so it's captured here by
    # a straight before/after membership diff rather than threading a
    # reason through either dedupe function.
    _watch_before_dedupe = set(best_by_ticker) & _watch
    # TASK 83 (Director-directed, 28 Nov 2026): the SAME before/after
    # membership diff as _watch_before_dedupe just above, but
    # unconditional (every ticker, not just the fixed watch set) -
    # excluded_diag's own "every pre-ranking rule" promise (its own
    # docstring above) needs the dedupe loss recorded for ANY ticker,
    # not only the handful on nightly_scan.QUALITY_V2_DIAGNOSTIC_
    # WATCHLIST. A no-op allocation when excluded_diag is None (the
    # set comprehension is cheap - one pass over best_by_ticker's own
    # current keys, already being iterated for _watch_before_dedupe).
    _all_before_dedupe = set(best_by_ticker) if excluded_diag is not None else frozenset()
    _dedupe_share_classes(best_by_ticker, log=log)
    _dedupe_cross_listings(best_by_ticker, log=log)
    for _lost_ticker in _watch_before_dedupe - best_by_ticker.keys():
        _watch_excluded(_lost_ticker, "dedupe")
    for _lost_ticker in _all_before_dedupe - best_by_ticker.keys():
        _record_excluded(_lost_ticker, "dedupe")
    _report_undocumented_same_name_duplicates(best_by_ticker, log=log)
    return best_by_ticker, len(eligible)


def _value_score_v2_sort_key(row):
    """row["value_score_v2"] when this row's shadow Quality V2 score
    has actually been computed, else row["value_score"] (the live
    score) - so a ticker scan_v2 hasn't reached yet (an older scan
    file, or a brand-new ticker whose shadow computation hasn't run)
    still has a sane place in the v2 merit order instead of sorting as
    the lowest possible value or crashing the sort on a None."""
    v2 = row.get("value_score_v2")
    return v2 if v2 is not None else row["value_score"]


def _value_score_moat_sort_key(row):
    """TASK 35 item A3 - same "fall back to the live value_score when
    the shadow figure isn't set" pattern as _value_score_v2_sort_key()
    above, for the moat-blend-only scenario. value_score_moat() is
    never actually None in practice (missing-moat reweighting always
    produces a value, even with no stored Moat score at all), but the
    same fallback is kept for symmetry/defensiveness with its sibling."""
    vm = row.get("value_score_moat")
    return vm if vm is not None else row["value_score"]


def _value_score_v2_moat_sort_key(row):
    """TASK 35 item A3 - the combined (Quality V2 + Moat) scenario's own
    sort key, same fallback pattern as _value_score_v2_sort_key()/
    _value_score_moat_sort_key() above."""
    v2m = row.get("value_score_v2_moat")
    return v2m if v2m is not None else row["value_score"]


def _value_score_v2_moat_peak_fear_sort_key(row):
    """TASK 42 item 6a (8 Nov 2026, Director-directed) - the peak-fear
    shadow variant's own sort key, same fallback pattern as every
    sibling sort key above."""
    v2mpf = row.get("value_score_v2_moat_peak_fear")
    return v2mpf if v2mpf is not None else row["value_score"]


def simulate_pool_v2(log=print):
    """TASK 32 (Director-directed, owner request, 5 Nov 2026) - SHADOW
    MODE / TEST ONLY: a SIMULATED Top 200 (+ the Top 20 Australia ASX
    extension top-up) built from quality_v2_engine.py's "through-the-
    cycle" Quality score instead of the live one, for the owner's
    "Quality v2 preview" admin panel (app.py). Built on
    _build_best_by_ticker() - the EXACT SAME eligibility filtering
    (DCF-unreliable/fund/fallback-financials exclusions), freshest-
    row-wins candidate selection, and share-class/cross-listing dedupe
    select_top100_pool() itself uses tonight, so this simulation's
    candidate universe can never drift from the real one. Read-only:
    never calls save_pool()/update_pool_presence() or writes anything
    at all - identical safety profile to backfill_preview(). Does not
    change, and is never read by, select_top100_pool() itself.

    NOT simulated: TOP200_BACKFILL_LIVE's own standin/set-aside
    mechanics (select_top100_pool()'s own is_backfill_live() branch) -
    this always uses the plain top-N-by-Value-Score-v2 cut, even when
    the LIVE pool is currently built with backfill on. The returned
    "backfill_live" flag lets the caller disclose that explicitly - a
    deliberate, documented scope limit for a preview tool (never a
    correctness bug, since nothing here is live-effecting).

    Returns {
      "eligible_count": int,         # same meaning as select_top100_
                                      # pool()'s own return
      "backfill_live": bool,
      "rows_v2": {ticker: row},      # every candidate row _build_
                                      # best_by_ticker() produced,
                                      # keyed by ticker - "quality",
                                      # "quality_v2", "value_score"
                                      # and "value_score_v2" all live
                                      # on each row (see that
                                      # function's own docstring)
      "pool_v2_tickers": set,        # the simulated Top 200 under v2
      "extension_v2_tickers": set,   # the simulated ASX extension
                                      # top-up under v2
      "cutoff_v2": float or None,    # the simulated pool's own 200th
                                      # member's Value Score v2 (or
                                      # live Value Score, for a member
                                      # with no v2 score yet)
    }"""
    best_by_ticker, eligible_count = _build_best_by_ticker(log=log)

    merit_ordered_v2 = sorted(best_by_ticker.values(), key=_value_score_v2_sort_key, reverse=True)
    pool_v2_rows = merit_ordered_v2[:POOL_SIZE]
    pool_v2_tickers = {r["ticker"] for r in pool_v2_rows}
    cutoff_v2 = _value_score_v2_sort_key(pool_v2_rows[-1]) if pool_v2_rows else None

    au_in_pool_v2 = sum(1 for t in pool_v2_tickers if t.endswith(".AX"))
    extension_v2_tickers = set()
    if au_in_pool_v2 < TOP20_AU_TARGET:
        needed = TOP20_AU_TARGET - au_in_pool_v2
        au_candidates_v2 = sorted(
            (r for t, r in best_by_ticker.items() if t.endswith(".AX") and t not in pool_v2_tickers),
            key=_value_score_v2_sort_key, reverse=True,
        )[:needed]
        extension_v2_tickers = {r["ticker"] for r in au_candidates_v2}

    return {
        "eligible_count": eligible_count,
        "backfill_live": is_backfill_live(),
        "rows_v2": best_by_ticker,
        "pool_v2_tickers": pool_v2_tickers,
        "extension_v2_tickers": extension_v2_tickers,
        "cutoff_v2": cutoff_v2,
    }


# TASK 32 Part 4: which single formula term swung a row's quality_v2
# vs its live quality the most - {label: (quality_v2_meta key, weight)}
# for the 5 weighted terms that have a direct v1/v2 counterpart (FCF
# and Debt are handled separately just below, since v1 never names
# them the same way deep_dive_engine._quality_breakdown() does).
_QUALITY_TERM_WEIGHTS = {
    "ROIC": ("roic", 0.25, "ROIC"),
    "ROE": ("roe", 0.20, "ROE"),
    "Net Margin": ("net_margin", 0.15, "Profit Margin"),
    "Revenue Growth": ("revenue_growth", 0.15, "Revenue Growth"),
    "Earnings Growth": ("earnings_growth", 0.15, "Earnings Growth"),
}


def _quality_v2_main_driver(ticker, row, log=print):
    """Which single term (ROIC/ROE/Net Margin/Revenue Growth/Earnings
    Growth/Free Cash Flow/Debt) contributed most to this row's
    quality_v2-vs-quality swing - the term whose v2 weighted
    contribution (read straight from "quality_v2_meta", quality_v2_
    engine.py's own stored per-input values) differs most from the
    SAME term's v1 weighted contribution. v1's own individual terms
    aren't stored anywhere (get_quality_score() only ever returns the
    final score - see deep_dive_engine.py's own docstring on this exact
    point), so they're read via deep_dive_engine._quality_breakdown()
    - the existing display-only mirror of that formula - fed the row's
    own cached fundamentals_data.get_bundle()["info"] (a 24h cache hit,
    the SAME bundle quality_v2 itself was computed from tonight - no
    new network call here). None on any lookup failure or when this
    row carries no quality_v2_meta at all - the caller simply shows no
    driver for that row, never drops it from the risers/fallers list."""
    try:
        meta = row.get("quality_v2_meta") or {}
        if not meta:
            return None
        bundle = fundamentals_data.get_bundle(ticker)
        info = (bundle or {}).get("info") or {}
        v1_terms = deep_dive_engine._quality_breakdown(info)

        deltas = {}
        for label, (meta_key, weight, v1_label) in _QUALITY_TERM_WEIGHTS.items():
            v2_val = meta.get(meta_key)
            if v2_val is None:
                continue
            deltas[label] = (v2_val * 100 * weight) - v1_terms.get(v1_label, 0.0)

        fcf_v2 = meta.get("fcf_positive")
        if fcf_v2 is not None:
            v2_fcf_term = 10.0 if fcf_v2 else -5.0
            deltas["Free Cash Flow"] = v2_fcf_term - v1_terms.get("Free Cash Flow", 0.0)

        debt_eq_v2 = meta.get("debt_to_equity")
        if debt_eq_v2 is not None:
            v2_debt_term = -min(debt_eq_v2 * 0.05, 15)
            deltas["Debt"] = v2_debt_term - v1_terms.get("Debt Penalty", 0.0)

        if not deltas:
            return None
        return max(deltas.items(), key=lambda kv: abs(kv[1]))[0]
    except Exception as e:
        log(f"[top100] quality_v2 main-driver lookup failed for {ticker}: {e}")
        return None


def _simulate_pool_generic(sort_key, log=print, quality_exception_override=None, sticky_buffer=False):
    """TASK 35 item A3 (6 Nov 2026, Director-directed): the shared body
    simulate_pool_v2()/simulate_pool_moat()/simulate_pool_v2_moat() all
    use - built on _build_best_by_ticker() (the EXACT SAME eligibility
    filtering/dedupe select_top100_pool() itself uses tonight, so none
    of these simulations' candidate universe can ever drift from the
    real one), differing only in which sort key ranks the candidates.
    Read-only: never writes anything, same safety profile as every
    other simulate_pool_* function. Returns {"eligible_count",
    "backfill_live", "rows", "pool_tickers", "extension_tickers",
    "cutoff"} - see simulate_pool_v2()'s own docstring for what each
    key means (unchanged shape, just generic names).

    `quality_exception_override` (TASK 37, 6 Nov 2026, Director-
    directed): passed straight through to _build_best_by_ticker() -
    None (every pre-TASK-37 caller) reads the real env gate; simulate_
    pool_quality_exception()/simulate_pool_v2_moat_and_exception()
    below pass True to force the high-quality exception on for this
    simulation only, without touching TOP200_QUALITY_EXCEPTION_LIVE.

    `sticky_buffer` (TASK 48, 12 Nov 2026, Director-directed): False
    (every pre-TASK-48 caller - byte-identical to before this param
    existed) never applies the sticky buffer, regardless of TOP200_
    STICKY_BUFFER_LIVE's own real env state - this lets a caller
    preview "what the buffer WOULD do" without that preview depending
    on (or being confused with) the live switch. True (simulate_pool_
    v2_moat_and_exception_with_buffer() below) applies the IDENTICAL
    _apply_sticky_buffer() cut select_top100_pool()'s own real
    selection uses - same incumbent set (today's live pool/extension),
    same STICKY_BUFFER_POINTS - against `sort_key`'s own scores, so
    the buffer is correctly evaluated against whichever Value Score
    variant THIS simulation is itself previewing."""
    best_by_ticker, eligible_count = _build_best_by_ticker(
        log=log, quality_exception_override=quality_exception_override)

    merit_ordered = sorted(best_by_ticker.values(), key=sort_key, reverse=True)
    if sticky_buffer:
        _incumbent_tickers = (
            {r["ticker"] for r in top100_store.current_pool()} |
            {r["ticker"] for r in top100_store.current_asx_extension()}
        )
        pool_rows, cutoff = _apply_sticky_buffer(merit_ordered, POOL_SIZE, _incumbent_tickers,
                                                  score_key=sort_key, log=log)
    else:
        pool_rows = merit_ordered[:POOL_SIZE]
        cutoff = sort_key(pool_rows[-1]) if pool_rows else None
    pool_tickers = {r["ticker"] for r in pool_rows}

    au_in_pool = sum(1 for t in pool_tickers if t.endswith(".AX"))
    extension_tickers = set()
    if au_in_pool < TOP20_AU_TARGET:
        needed = TOP20_AU_TARGET - au_in_pool
        au_sorted_candidates = sorted(
            (r for t, r in best_by_ticker.items() if t.endswith(".AX") and t not in pool_tickers),
            key=sort_key, reverse=True,
        )
        if sticky_buffer:
            au_candidates, _ = _apply_sticky_buffer(au_sorted_candidates, needed, _incumbent_tickers,
                                                      score_key=sort_key, log=log)
        else:
            au_candidates = au_sorted_candidates[:needed]
        extension_tickers = {r["ticker"] for r in au_candidates}

    return {
        "eligible_count": eligible_count,
        "backfill_live": is_backfill_live(),
        "rows": best_by_ticker,
        "pool_tickers": pool_tickers,
        "extension_tickers": extension_tickers,
        "cutoff": cutoff,
    }


def simulate_pool_moat(log=print):
    """TASK 35 item A3 (6 Nov 2026, Director-directed) - SHADOW MODE /
    TEST ONLY: a SIMULATED Top 200 (+ Top 20 Australia ASX extension
    top-up) built from "value_score_moat" (live Quality blended with
    each row's stored Moat score, mode="moat_blend") instead of today's
    plain Value Score - the "moat blend" half of the owner's 12 Nov
    shadow-preview review (the other half is simulate_pool_v2() above;
    simulate_pool_v2_moat() below is the combined scenario). NOT
    simulated: TOP200_BACKFILL_LIVE's own standin/set-aside mechanics -
    same documented scope limit as simulate_pool_v2()'s own docstring.
    Read-only, never writes, never read by select_top100_pool() itself.
    See _simulate_pool_generic()'s own docstring for the returned
    shape."""
    return _simulate_pool_generic(_value_score_moat_sort_key, log=log)


def simulate_pool_v2_moat(log=print):
    """TASK 35 item A3 (6 Nov 2026, Director-directed) - SHADOW MODE /
    TEST ONLY: the COMBINED scenario - a SIMULATED Top 200 built from
    "value_score_v2_moat" (Quality V2 blended with each row's stored
    Moat score, both at once). Same scope limits/safety profile as
    simulate_pool_moat()/simulate_pool_v2() above - see those functions'
    own docstrings."""
    return _simulate_pool_generic(_value_score_v2_moat_sort_key, log=log)


def simulate_pool_v2_moat_peak_fear(log=print):
    """TASK 42 item 6a (8 Nov 2026, Director-directed, CSL.AX case) -
    SHADOW MODE / TEST ONLY: the combined Quality V2 + Moat scenario
    with the peak-fear swap on top (_recompute_value_score_v2_moat_
    peak_fear() above). Same scope limits/safety profile as every
    other simulate_pool_* function - read-only, never writes, never
    read by select_top100_pool() itself.

    DOCUMENTED NO-OP ON TODAY'S CACHED DATA: until a scan has run with
    this task's own nightly_scan.py "Fear"/"Greed"/"Fomo" fields
    present, every row's own value_score_v2_moat_peak_fear falls back
    to the real value_score_v2_moat (see that function's own
    docstring) - so pool_tickers/cutoff here will be IDENTICAL to
    simulate_pool_v2_moat()'s own result until the next nightly scan
    actually runs with this change deployed. The caller (admin preview
    panel) is expected to disclose this, not hide it."""
    return _simulate_pool_generic(_value_score_v2_moat_peak_fear_sort_key, log=log)


def simulate_pool_quality_exception(log=print):
    """TASK 37 (Director-directed, 6 Nov 2026, ADBE case) - SHADOW MODE
    / TEST ONLY: a SIMULATED Top 200 with the high-quality DCF-
    unreliable exception FORCED ON (quality_exception_override=True),
    today's plain Value Score formula otherwise completely unchanged -
    the "current setup" half of the owner's 12 Nov review (the final
    combined scenario is simulate_pool_v2_moat_and_exception() below).
    Read-only, never writes, never read by select_top100_pool() itself.
    Every row in this result's "rows" with row["quality_exception_
    admitted"]==True is one the exception actually let back in versus
    today's real exclusion - see quality_exception_admitted_rows()."""
    return _simulate_pool_generic(lambda r: r["value_score"], log=log, quality_exception_override=True)


def simulate_pool_v2_moat_and_exception(log=print):
    """TASK 37 (Director-directed, 6 Nov 2026) - SHADOW MODE / TEST
    ONLY: the FINAL COMBINED scenario the owner's 12 Nov review covers
    - Quality V2 + Moat blend + the high-quality DCF-unreliable
    exception, all three at once (quality_exception_override=True on
    top of _value_score_v2_moat_sort_key). Same scope limits/safety
    profile as every other simulate_pool_* function above."""
    return _simulate_pool_generic(_value_score_v2_moat_sort_key, log=log, quality_exception_override=True)


def simulate_pool_v2_moat_and_exception_with_buffer(log=print):
    """TASK 48C (Director-directed, 12 Nov 2026) - SHADOW MODE / TEST
    ONLY: simulate_pool_v2_moat_and_exception()'s own final-combined
    scenario, PLUS the sticky buffer (sticky_buffer=True) - lets the
    admin preview show turnover/kept-dropouts/held-out-entrants for
    "the final combined setup, with the buffer" without TOP200_STICKY_
    BUFFER_LIVE needing to be on at all (same "preview never depends
    on the live switch" reasoning as every other shadow-preview
    scenario in this module)."""
    return _simulate_pool_generic(_value_score_v2_moat_sort_key, log=log,
                                   quality_exception_override=True, sticky_buffer=True)


# TASK 42 item 6b (Director-directed, 8 Nov 2026, "build together" with
# TASK 39): the "Quality on sale" tab's own Quality floor - Quality v2
# when a row has one, v1 FLAGGED as a fallback otherwise (never silently
# treated as if it were v2 - see quality_on_sale_candidates()'s own
# "quality_used_source" field). Deliberately stricter than the plain
# Top 200 cut (that's a relative rank; this is an absolute floor).
QUALITY_ON_SALE_MIN_QUALITY = 65.0


QUALITY_ON_SALE_MAX_CANDIDATES = 100


def quality_on_sale_candidates(log=print, max_candidates=QUALITY_ON_SALE_MAX_CANDIDATES):
    """TASK 42 item 6b + TASK 44 (Director-directed, 8/11 Nov 2026,
    CSL/OCL "good company, fallen a long way" case) - SHADOW MODE /
    TEST ONLY until TOP200_QUALITY_ON_SALE_LIVE is flipped on: the new
    "Quality on sale" tab's own candidate list.

    TASK 44 item 1 (Director-directed, 11 Nov 2026, coverage finding):
    the candidate universe is now EVERY ticker in _build_best_by_
    ticker()'s own full eligible set - every universe the Top 200
    itself draws from, not only the 200 (+ ASX extension) members
    actually selected tonight. This was the original design's own
    documented limitation (a company that fell OUT of the 200 on price
    alone - the exact CSL/OCL case this feature exists to catch -
    could never appear) - fixed here together with support_levels_
    job.py's own matching widening of its ticker scope (see that
    module's own TASK 44 item 1 comment - drop_chip_store now has a
    3-year-peak entry for this SAME full universe, not just pool/
    extension, so no second data source is needed here).

    Three rules, the Director's own exact wording (unchanged from TASK
    42 item 6b):
      1. Quality v2 >= QUALITY_ON_SALE_MIN_QUALITY (65), v1 used as a
         FLAGGED fallback when this row has no v2 score at all.
      2. >= 40% below the 3-year weekly-close peak - drop_chip_engine.
         passes_quality_on_sale_drop_rule() against drop_chip_store's
         OWN already-computed "drop_pct".
      3. "clean data (not DCF-unreliable unless the exception
         applies)" - still free via quality_exception_override=True on
         _build_best_by_ticker() - see that call's own unchanged
         reasoning below.

    TASK 44 item 9 (Director-approved, 11 Nov 2026): ranked by Research
    Score (top100_store.latest_score_for_ticker()'s own composite_
    score() - the SAME number every other tab ranks its own Top 20
    sub-tabs on), highest first - NEVER by drop depth (drop % stays on
    the card as its own chip, computed and rendered exactly as before).
    A qualifier with NO stored research score yet ranks AFTER every
    scored one (its own group, sorted by drop depth as a stable tie-
    break - the Director named no ordering within the unscored group).
    Capped at `max_candidates` (100, up from TASK 42's own 20) - "if
    more than 100 qualify, report the count" is satisfied by this
    function's own "total_qualifying" return key, read before the cap.

    Read-only, same safety profile as every simulate_pool_* function
    above - never writes anything, never read by select_top100_pool()/
    the real pool selection itself.

    Returns {
      "eligible_count": int,       # same meaning as simulate_pool_v2()'s own
      "total_qualifying": int,     # how many passed all 3 rules, BEFORE the cap
      "candidates": [
        {"ticker", "quality_used", "quality_used_source" ("v2"|"v1"),
         "drop_pct", "peak_date", "peak_price", "current_price",
         "quality_exception_admitted", "in_top_200" (bool - a current
         top100_store.current_pool() member; an ASX-extension-only
         member reads False, matching "in Top 200 too?"'s own literal
         wording - the extension exists precisely BECAUSE those rows
         are NOT in the 200), "research_score" (float|None - composite_
         score(), None = not yet scored), "research_score_stale_rubric"
         (bool - True when research_score came from a PREVIOUS rubric
         version, not the current one - TASK 46 addendum, 12 Nov 2026)},
        ...
      ],  # scored candidates first (Research Score descending), then
          # unscored (drop-depth order) - already capped
    }"""
    best_by_ticker, eligible_count = _build_best_by_ticker(log=log, quality_exception_override=True)
    pool_tickers = {r["ticker"] for r in top100_store.current_pool()}

    candidates = []
    for ticker, row in best_by_ticker.items():
        quality_v2 = row.get("quality_v2")
        quality_v1 = row.get("quality")
        if quality_v2 is not None:
            quality_used, quality_used_source = quality_v2, "v2"
        elif quality_v1 is not None:
            quality_used, quality_used_source = quality_v1, "v1"
        else:
            continue
        if quality_used < QUALITY_ON_SALE_MIN_QUALITY:
            continue

        drop_entry = drop_chip_store.get(ticker)
        drop_pct = drop_entry.get("drop_pct") if drop_entry else None
        if not drop_chip_engine.passes_quality_on_sale_drop_rule(drop_pct):
            continue

        try:
            _score_row = top100_store.latest_score_for_ticker(ticker, MODEL_TOP100)
        except Exception as e:
            log(f"[quality_on_sale] {ticker}: research score lookup failed: {e}")
            _score_row = None
        research_score = composite_score(_score_row) if _score_row else None
        # TASK 46 addendum (Director-directed, 12 Nov 2026, CPRT case -
        # "scored 27 Sep, missing the Munger-quality and Big-wave
        # verdicts"): latest_score_for_ticker() reads across ALL rubric
        # versions, so a stale-rubric row still produces a real
        # research_score here - this flag is what lets _select_quality_
        # on_sale_entrants() tell "genuinely unscored" apart from
        # "scored, but under a retired rubric" (same "previous rubric"
        # concept top100_render._score_row_with_fallback()'s own
        # is_fallback_score already uses for card display).
        research_score_stale_rubric = bool(_score_row) and _score_row.get("rubric_version") != RUBRIC_VERSION

        candidates.append({
            "ticker": ticker,
            "company_name": row.get("company_name"), "sector": row.get("sector"),
            "most_recent_quarter": row.get("most_recent_quarter"),
            "quality_used": quality_used, "quality_used_source": quality_used_source,
            "drop_pct": drop_pct,
            "peak_date": drop_entry.get("peak_date") if drop_entry else None,
            "peak_price": drop_entry.get("peak_price") if drop_entry else None,
            "current_price": drop_entry.get("current_price") if drop_entry else None,
            "quality_exception_admitted": bool(row.get("quality_exception_admitted")),
            "in_top_200": ticker in pool_tickers,
            "research_score": research_score,
            "research_score_stale_rubric": research_score_stale_rubric,
            # TASK 44 item 7 (Director-directed, 11 Nov 2026, "report
            # only, no change to the live rule" moat-floor test): the
            # row's own already-computed Moat score (None if this
            # universe's own nightly scan has no stored Moat for it -
            # see _attach_moat()'s own coverage docstring) - never a
            # rule input here, display/reporting only.
            "moat": row.get("moat"),
        })

    total_qualifying = len(candidates)
    scored = sorted(
        (c for c in candidates if c["research_score"] is not None),
        key=lambda c: c["research_score"], reverse=True,
    )
    unscored = sorted(
        (c for c in candidates if c["research_score"] is None),
        key=lambda c: c["drop_pct"] if c["drop_pct"] is not None else 0.0,
    )
    ordered = scored + unscored
    return {
        "eligible_count": eligible_count,
        "total_qualifying": total_qualifying,
        "candidates": ordered[:max_candidates],
    }


def _select_quality_on_sale_entrants(prior_entrant_count, daily_entrants_so_far, today, log=print,
                                      max_new_scores=QUALITY_ON_SALE_MAX_CANDIDATES):
    """TASK 44 item 2/9 + TASK 46 (Director-directed, 11/12 Nov 2026):
    candidate selection AND submission - any "Quality on sale" qualifier
    with no stored research score under the CURRENT rubric (genuinely
    unscored, OR scored only under a retired rubric - TASK 46 addendum,
    the CPRT case, "scored 27 Sep, missing the Munger-quality and Big-
    wave verdicts" - see quality_on_sale_candidates()'s own "research_
    score_stale_rubric" field), in the SAME [(row, reason), ...] shape
    _select_prescore_entrants() returns, packed and submitted via
    submit_nightly_batch()'s own packing/custom_id_map/ingest-cost-
    attribution code - see that function's own "quality_on_sale_packs"
    comment and poll_and_ingest_batch()'s own "is_quality_on_sale_pack"
    branches for the third, fully independent pack category the
    Director chose (option (b) of this function's own prior decision
    point - never commingled with the prescore budget tracker).

    `prior_entrant_count`: however many slots tonight's NORMAL entrants
    plus prescore entrants already claim (submit_nightly_batch() passes
    len(entrants) + len(prescore_entrants)) - "normal nightly newcomers
    always go first, prescore next, quality-on-sale last" is enforced
    simply by this function never being consulted until both those
    counts are already fixed, same capacity discipline _select_
    prescore_entrants() already applies (batch-level MAX_NIGHTLY_SCORES
    AND daily-level TOP100_MAX_ENTRANTS_PER_UTC_DAY, whichever is
    tighter), on top of `max_new_scores` (100/night) itself.

    A ticker never re-scored once it has a CURRENT-rubric score - the
    stale-rubric case is picked up exactly once, the same night its own
    rubric becomes current (or whenever capacity allows), and never
    returns here again afterward since research_score_stale_rubric then
    reads False.

    Returns [(row_dict, "quality_on_sale"), ...] - row_dict shaped
    exactly like _select_prescore_entrants()'s own entrant rows
    ("ticker"/"company_name"/"sector"/"most_recent_quarter")."""
    try:
        result = quality_on_sale_candidates(log=log)
        needing_scoring = [
            c for c in result["candidates"]
            if c["research_score"] is None or c.get("research_score_stale_rubric")
        ]
        batch_room = MAX_NIGHTLY_SCORES - prior_entrant_count
        daily_room = TOP100_MAX_ENTRANTS_PER_UTC_DAY - daily_entrants_so_far - prior_entrant_count
        room = max(0, min(max_new_scores, batch_room, daily_room))
        if room <= 0:
            log("[quality_on_sale] 0 new scores queued - no room left under tonight's batch/daily caps")
            return []
        needing_scoring = needing_scoring[:room]
        if not needing_scoring:
            log("[quality_on_sale] 0 new scores queued - every qualifier is already scored "
                "under the current rubric")
            return []
        entrants = [
            (
                {"ticker": c["ticker"], "company_name": c.get("company_name"),
                 "sector": c.get("sector"), "most_recent_quarter": c.get("most_recent_quarter")},
                "quality_on_sale",
            )
            for c in needing_scoring
        ]
        _new_count = sum(1 for c in needing_scoring if c["research_score"] is None)
        _stale_count = len(needing_scoring) - _new_count
        est_cost = estimate_degenerate_resend_cost_usd([e[0] for e in entrants])
        log(f"[quality_on_sale] {len(entrants)} candidates queued for scoring tonight "
            f"({_new_count} never scored, {_stale_count} previous-rubric; of "
            f"{len(result['candidates'])} qualifying, {result['total_qualifying']} total "
            f"before the cap), est ${est_cost:.4f}")
        return entrants
    except Exception as e:
        log(f"[quality_on_sale] entrant selection failed (non-fatal): {e}")
        return []


def quality_on_sale_moat_floor_report(min_moat=40.0, log=print):
    """TASK 44 item 7 (Director-directed, 11 Nov 2026) - REPORT ONLY,
    NO CHANGE to the live "Quality on sale" rule: calls quality_on_
    sale_candidates() ONCE (never a second, independently-filtered
    candidate build) and reports which of today's candidates a Moat
    >= `min_moat` floor WOULD remove, alongside their own moat scores
    - exactly the two-way "(a) current rules, (b) current rules +
    Moat >= 40" comparison the Director asked for, without touching
    quality_on_sale_candidates()'s own three rules at all.

    A candidate with no stored Moat score at all (row.get("moat") is
    None - this universe's own nightly scan may not cover Moat yet,
    see _attach_moat()'s own coverage docstring) is treated as FAILING
    the floor (removed) - "moat not known" is never silently treated
    as "moat is fine".

    Returns {
      "current_rules_count": int,       # len(candidates) under (a)
      "with_moat_floor_count": int,     # len(candidates) under (b)
      "removed": [{"ticker", "moat", "drop_pct", "research_score"}, ...],
      # every candidate (b) would drop, in the SAME order they
      # appeared under (a) - never re-sorted
    }"""
    result = quality_on_sale_candidates(log=log)
    candidates = result.get("candidates") or []
    removed = [
        {"ticker": c["ticker"], "moat": c.get("moat"), "drop_pct": c.get("drop_pct"),
         "research_score": c.get("research_score")}
        for c in candidates
        if c.get("moat") is None or c["moat"] < min_moat
    ]
    with_floor_count = len(candidates) - len(removed)
    log(f"[quality_on_sale] moat-floor report (Moat >= {min_moat}, report only): "
        f"{len(candidates)} under current rules, {with_floor_count} would remain, "
        f"{len(removed)} removed: {', '.join(r['ticker'] for r in removed) or '(none)'}")
    return {
        "current_rules_count": len(candidates),
        "with_moat_floor_count": with_floor_count,
        "removed": removed,
    }


def log_quality_on_sale_nightly_summary(log=print):
    """TASK 44 item 1 follow-up (Director-directed, 12 Nov 2026): one
    explicit "[quality_on_sale] ..." nightly log summary, same "named
    evidence, explicit log line" precedent support_levels_job.py's own
    nightly block already uses - called from scheduler_engine._run_
    top100() right after the support-levels job, in that SAME non-
    fatal try/except (display/reporting only, a failure here must
    never take down the real Top 200 selection). Calls quality_on_
    sale_candidates() exactly once - never a second, independently-
    filtered pass over the same data.

    "needing scoring" counts a candidate as unscored when it has no
    research_score at ALL, OR its only score is from a PREVIOUS rubric
    (TASK 46 addendum, the CPRT case - see quality_on_sale_candidates()'s
    own "research_score_stale_rubric" field). This function is purely a
    SELECTION-TIME snapshot (called once per night, right after tonight's
    Top 200 selection, before submit_nightly_batch() has even run yet) -
    it never knows how many of tonight's candidates actually got scored,
    since that depends on submit_nightly_batch()'s own capacity math
    (normal entrants + prescore entrants claim room first - see _select_
    quality_on_sale_entrants()'s own docstring) and the Batch API's own
    turnaround (often not ingested until a LATER poll, possibly the next
    night). The real scored count + actual ingest-time cost is logged
    separately by poll_and_ingest_batch() ("[quality_on_sale] scored N,
    cost $X") once a batch carrying quality-on-sale packs is actually
    ingested - never duplicated or re-derived here. The "est $X if the
    full needing-scoring group were queued tonight" figure below is the
    SAME estimate_degenerate_resend_cost_usd() order-of-magnitude
    estimate _select_quality_on_sale_entrants() itself logs, computed
    here purely for visibility (this function never queues/submits
    anything, and the real queued group may be smaller once capacity is
    applied there)."""
    # TASK 120 (Director-directed, 27 Dec 2026) PART A3: returns a
    # summary dict now (was implicitly None) PURELY so the caller
    # (scheduler_engine._run_top100()) can record this sub-step's own
    # result for the Admin Dashboard - every existing log line/return
    # path below is completely unchanged; this only EXPOSES numbers
    # the function already computes, never recomputes anything new.
    try:
        result = quality_on_sale_candidates(log=log)
    except Exception as e:
        log(f"[quality_on_sale] nightly summary failed (non-fatal): {e}")
        return {"ok": False, "error": str(e)}
    candidates = result.get("candidates") or []
    total_qualifying = result.get("total_qualifying", len(candidates))
    needs_scoring_rows = [
        c for c in candidates
        if c.get("research_score") is None or c.get("research_score_stale_rubric")
    ]
    needing_scoring = len(needs_scoring_rows)
    also_in_top_200 = sum(1 for c in candidates if c.get("in_top_200"))
    try:
        est_cost = estimate_degenerate_resend_cost_usd([
            {"ticker": c["ticker"], "company_name": c.get("company_name"),
             "sector": c.get("sector"), "most_recent_quarter": c.get("most_recent_quarter")}
            for c in needs_scoring_rows
        ]) if needs_scoring_rows else 0.0
    except Exception as e:
        log(f"[quality_on_sale] nightly summary: cost estimate failed (non-fatal): {e}")
        est_cost = None
    _cost_str = f"${est_cost:.4f}" if est_cost is not None else "n/a"
    log(f"[quality_on_sale] {total_qualifying} total qualifiers tonight "
        f"({len(candidates)} shown after the {QUALITY_ON_SALE_MAX_CANDIDATES}-cap), "
        f"{needing_scoring} needing scoring (unscored or previous-rubric) - selection "
        f"snapshot only, est {_cost_str} if all of them were queued tonight (actual "
        f"submission/capacity/cost logged separately once submitted and ingested), "
        f"{also_in_top_200} of {len(candidates)} shown also in the Top 200")
    top20 = candidates[:20]
    if top20:
        _tickers_str = ", ".join(
            f"{i}.{c['ticker']}" + ("*" if c.get("in_top_200") else "")
            for i, c in enumerate(top20, start=1)
        )
        log(f"[quality_on_sale] top {len(top20)} by rank (* = also in Top 200): {_tickers_str}")
    return {"ok": True, "shown": len(candidates), "total_qualifying": total_qualifying,
            "needing_scoring": needing_scoring, "also_in_top_200": also_in_top_200}


# TASK 48 part B (Director-directed, 12 Nov 2026) - the "Near the
# cut-off" tab's own thresholds, each its own named constant even
# though NEAR_CUTOFF_POINTS currently equals STICKY_BUFFER_POINTS -
# conceptually a separate knob (what the TAB shows vs what the
# SELECTION buffers), kept independently adjustable.
NEAR_CUTOFF_POINTS = 2.0
NEAR_CUTOFF_MAX_CANDIDATES = 30
NEAR_CUTOFF_MAX_NEW_SCORES = 30


def near_cutoff_candidates(log=print, max_candidates=NEAR_CUTOFF_MAX_CANDIDATES,
                            sim_result=None, score_key=None):
    """TASK 48 part B (Director-directed, 12 Nov 2026) - the "Near the
    cut-off" tab's own candidate list: non-members of today's real
    Top 200 (+ ASX extension) whose Value Score sits within NEAR_
    CUTOFF_POINTS (2.0) below the real selection's own NAIVE cut-off -
    the exact same reference line _apply_sticky_buffer() itself
    measures against (see that function's own docstring), so this
    tab's own meaning of "near the cut-off" never shifts depending on
    whether TOP200_STICKY_BUFFER_LIVE is actually on. Built on _build_
    best_by_ticker() with the REAL env gates (no override) - the
    exact candidate universe/eligibility select_top100_pool() itself
    uses tonight, so a ticker can never appear here that the real
    selection wouldn't even consider.

    `sim_result`/`score_key` (TASK 48C, Director-directed, 12 Nov
    2026): None (every pre-existing caller, incl. the real "Near the
    cut-off" tab itself) computes fresh against the REAL env gates and
    the REAL live pool - "today's actual near-the-cut-off list". The
    admin preview passes one of simulate_pool_v2_moat_and_exception()/
    _with_buffer()'s own return dict plus the matching score_key (the
    SAME sort key that scenario's own cutoff was computed with)
    instead, for "what the Near the cut-off tab WOULD show under this
    scenario" - every field (candidate universe/incumbent set/cutoff)
    is then read from `sim_result` itself rather than recomputed, so
    the preview can never drift from the exact scenario the rest of
    that admin option already shows.

    Returns {"cutoff": float|None, "candidates": [...]} - "candidates"
    sorted by Value Score descending, capped at `max_candidates` (30).
    Each candidate: {"ticker", "company_name", "sector", "most_recent_
    quarter", "value_score", "gap_to_cutoff" (cutoff - value_score,
    always in [0, NEAR_CUTOFF_POINTS] by construction), "research_
    score" (float|None), "research_score_stale_rubric" (bool - same
    meaning as quality_on_sale_candidates()'s own field, TASK 46
    addendum's stale-rubric concept)}. `cutoff` is None only when
    there are fewer eligible candidates than exist at all (empty
    universe) - never a signal to the caller that "nothing qualifies"
    (that's simply an empty "candidates" list with a real cutoff -
    the "No companies within 2 points of the cut-off today" message
    is the CALLER's own empty-list case, not a special return value
    here)."""
    if score_key is None:
        score_key = lambda r: r["value_score"]
    if sim_result is not None:
        best_by_ticker = sim_result.get("rows") or {}
        incumbent_tickers = (sim_result.get("pool_tickers") or set()) | (sim_result.get("extension_tickers") or set())
        cutoff = sim_result.get("cutoff")
    else:
        best_by_ticker, eligible_count = _build_best_by_ticker(log=log)
        incumbent_tickers = (
            {r["ticker"] for r in top100_store.current_pool()} |
            {r["ticker"] for r in top100_store.current_asx_extension()}
        )
        merit_ordered = sorted(best_by_ticker.values(), key=score_key, reverse=True)
        cutoff = score_key(merit_ordered[min(POOL_SIZE, len(merit_ordered)) - 1]) if merit_ordered else None
    if cutoff is None or not best_by_ticker:
        return {"cutoff": cutoff, "candidates": []}

    candidates = []
    for ticker, row in best_by_ticker.items():
        if ticker in incumbent_tickers:
            continue
        vs = score_key(row)
        if vs is None:
            continue
        gap = cutoff - vs
        if gap < 0 or gap > NEAR_CUTOFF_POINTS:
            continue
        try:
            _score_row = top100_store.latest_score_for_ticker(ticker, MODEL_TOP100)
        except Exception as e:
            log(f"[near_cutoff] {ticker}: research score lookup failed: {e}")
            _score_row = None
        research_score = composite_score(_score_row) if _score_row else None
        research_score_stale_rubric = bool(_score_row) and _score_row.get("rubric_version") != RUBRIC_VERSION
        candidates.append({
            "ticker": ticker,
            "company_name": row.get("company_name"), "sector": row.get("sector"),
            "most_recent_quarter": row.get("most_recent_quarter"),
            "value_score": vs, "gap_to_cutoff": round(gap, 2),
            "research_score": research_score,
            "research_score_stale_rubric": research_score_stale_rubric,
        })
    candidates.sort(key=lambda c: c["value_score"], reverse=True)
    return {"cutoff": cutoff, "candidates": candidates[:max_candidates]}


def log_near_cutoff_nightly_summary(log=print):
    """TASK 120 (Director-directed, 27 Dec 2026) PART A3 - one explicit
    "[near_cutoff] ..." nightly log summary, same precedent as log_
    quality_on_sale_nightly_summary() right above (called from
    scheduler_engine._run_top100() in that same non-fatal try/except -
    display/reporting only, a failure here must never take down the
    real Top 200 selection). Calls near_cutoff_candidates() exactly
    once - never a second, independently-filtered pass over the same
    data. Returns a summary dict so the caller can record this
    sub-step's own result for the Admin Dashboard; this is purely a
    SELECTION-TIME snapshot, same "never knows the eventual scored
    count" caveat as quality_on_sale's own summary - see that
    function's own docstring."""
    try:
        result = near_cutoff_candidates(log=log)
    except Exception as e:
        log(f"[near_cutoff] nightly summary failed (non-fatal): {e}")
        return {"ok": False, "error": str(e)}
    candidates = result.get("candidates") or []
    cutoff = result.get("cutoff")
    _cutoff_str = f"{cutoff:.2f}" if cutoff is not None else "n/a"
    log(f"[near_cutoff] {len(candidates)} candidate(s) within {NEAR_CUTOFF_POINTS} points "
        f"of tonight's cutoff ({_cutoff_str}) - selection snapshot only (actual scoring, if "
        f"any were queued, is logged separately once a batch carrying them is ingested)")
    return {"ok": True, "shown": len(candidates), "cutoff": cutoff}


def _select_near_cutoff_entrants(prior_entrant_count, daily_entrants_so_far, today, log=print,
                                  max_new_scores=NEAR_CUTOFF_MAX_NEW_SCORES):
    """TASK 48 part B (Director-directed, 12 Nov 2026) - candidate
    selection AND submission for the "Near the cut-off" tab's own
    scoring, mirroring _select_quality_on_sale_entrants()'s exact
    design (TASK 46) as its own, FOURTH fully independent category -
    never the is_prescore/is_quality_on_sale buckets, never commingled
    with either of their own budget/cost bookkeeping. Same stale-
    rubric broadening ("needing scoring" = unscored OR scored only
    under a retired rubric - see near_cutoff_candidates()'s own
    "research_score_stale_rubric" field), same capacity discipline
    (batch_room/daily_room/max_new_scores, whichever is tightest),
    consulted LAST of all four categories - after normal entrants,
    prescore entrants, AND quality-on-sale entrants have already
    claimed their own capacity (`prior_entrant_count` = the sum of all
    three, passed by submit_nightly_batch() below).

    Returns [(row_dict, "near_cutoff"), ...] - row_dict shaped exactly
    like every sibling entrant-selection function's own rows."""
    try:
        result = near_cutoff_candidates(log=log)
        needing_scoring = [
            c for c in result["candidates"]
            if c["research_score"] is None or c.get("research_score_stale_rubric")
        ]
        batch_room = MAX_NIGHTLY_SCORES - prior_entrant_count
        daily_room = TOP100_MAX_ENTRANTS_PER_UTC_DAY - daily_entrants_so_far - prior_entrant_count
        room = max(0, min(max_new_scores, batch_room, daily_room))
        if room <= 0:
            log("[near_cutoff] 0 new scores queued - no room left under tonight's batch/daily caps")
            return []
        needing_scoring = needing_scoring[:room]
        if not needing_scoring:
            log("[near_cutoff] 0 new scores queued - every near-the-cut-off candidate is "
                "already scored under the current rubric")
            return []
        entrants = [
            (
                {"ticker": c["ticker"], "company_name": c.get("company_name"),
                 "sector": c.get("sector"), "most_recent_quarter": c.get("most_recent_quarter")},
                "near_cutoff",
            )
            for c in needing_scoring
        ]
        _new_count = sum(1 for c in needing_scoring if c["research_score"] is None)
        _stale_count = len(needing_scoring) - _new_count
        est_cost = estimate_degenerate_resend_cost_usd([e[0] for e in entrants])
        log(f"[near_cutoff] {len(entrants)} candidates queued for scoring tonight "
            f"({_new_count} never scored, {_stale_count} previous-rubric; of "
            f"{len(result['candidates'])} near the cut-off), est ${est_cost:.4f}")
        return entrants
    except Exception as e:
        log(f"[near_cutoff] entrant selection failed (non-fatal): {e}")
        return []


def quality_v2_movers(rows_v2, min_delta=10, top_n=20, log=print):
    """TASK 32 Part 4 (Director-directed, owner request, 5 Nov 2026):
    how many of `rows_v2` (simulate_pool_v2()'s own "rows_v2" - every
    candidate the real nightly selection drew from tonight, live
    Quality AND shadow Quality V2 both present) move more than
    `min_delta` Quality points, plus the `top_n` biggest risers and
    `top_n` biggest fallers, each with its own main driver (see
    _quality_v2_main_driver() above). Read-only, never raises.

    Returns {
      "moved_over_threshold": int,
      "risers": [{"ticker", "quality", "quality_v2", "delta", "driver"}, ...],
      "fallers": [...],   # same shape, delta <= -min_delta is NOT a
                           # requirement for inclusion here - every
                           # negative-delta row is a candidate, same
                           # as risers; only "moved_over_threshold"
                           # itself applies the min_delta cut.
    }
    """
    movers = []
    for ticker, row in (rows_v2 or {}).items():
        q1, q2 = row.get("quality"), row.get("quality_v2")
        if q1 is None or q2 is None:
            continue
        movers.append({"ticker": ticker, "quality": q1, "quality_v2": q2, "delta": q2 - q1})

    moved_over_threshold = sum(1 for m in movers if abs(m["delta"]) > min_delta)
    risers = sorted((m for m in movers if m["delta"] > 0), key=lambda m: m["delta"], reverse=True)[:top_n]
    fallers = sorted((m for m in movers if m["delta"] < 0), key=lambda m: m["delta"])[:top_n]

    for m in risers + fallers:
        m["driver"] = _quality_v2_main_driver(m["ticker"], rows_v2[m["ticker"]], log=log)

    return {"moved_over_threshold": moved_over_threshold, "risers": risers, "fallers": fallers}


def _naive_cutoff_for(merit_ordered, n):
    """TASK 65 (Director-directed, 15 Nov 2026, NU case): the EXACT same
    naive-cutoff formula _apply_sticky_buffer() computes internally
    (`merit_ordered[:n][-1]`'s own score) - duplicated as a tiny, pure,
    read-only helper rather than calling that function a second time
    (which would also re-run/re-log its own "kept N incumbent(s)..."
    line) purely so the "[top100_watch]" diagnostic log below can
    always report a real naive_cutoff/buffer_floor, even on a night
    TOP200_STICKY_BUFFER_LIVE is off and the real selection never calls
    _apply_sticky_buffer() at all. None only when `merit_ordered` is
    completely empty."""
    sliced = merit_ordered[:n]
    if not sliced:
        return None
    return sliced[-1]["value_score"]


def _watch_quality_used(row):
    """(quality_value, "v2"|"v1") - the SAME Quality V2 swap/fallback
    _recompute_value_score() itself applies (see that function's own
    TASK 43 docstring) when ranking_engine.top200_quality_v2_live() is
    on, read directly off best_by_ticker's own existing "quality"/
    "quality_v2" fields - never a second, independently-derived swap."""
    if ranking_engine.top200_quality_v2_live():
        v2 = row.get("quality_v2")
        if v2 is not None:
            return v2, "v2"
    return row.get("quality"), "v1"


def _log_top100_watch_row(log, ticker, row, incumbent_tickers, naive_cutoff, result):
    """TASK 65 (Director-directed, 15 Nov 2026, NU case) - one
    "[top100_watch]" line for a ticker that WAS a candidate tonight
    (a row in best_by_ticker), in the Director's own exact format.
    `naive_cutoff`/`result` are pre-resolved by the caller (select_
    top100_pool(), which alone knows whether this ticker's candidacy
    was evaluated against the main 200 cut or the ASX extension's own
    cut) - this function only ever formats and logs, never decides."""
    quality_used, quality_src = _watch_quality_used(row)
    buffer_floor = None if naive_cutoff is None else round(naive_cutoff - STICKY_BUFFER_POINTS, 2)
    log(
        f"[top100_watch] {ticker} score={row.get('value_score')} "
        f"(quality_used={quality_used} {quality_src}, mos={row.get('mos_pct')}, "
        f"psy={row.get('psychology')}, moat={row.get('moat')}) "
        f"row_date={row.get('generated_at')} row_universe={row.get('universe')} "
        f"price_used={row.get('price')} "
        f"incumbent={'yes' if ticker in incumbent_tickers else 'no'} "
        f"naive_cutoff={naive_cutoff} buffer_floor={buffer_floor} "
        f"result={result}"
    )


def _log_top100_watch_excluded(log, ticker, incumbent_tickers, watch_diag):
    """TASK 65 - one "[top100_watch]" line for a watched ticker that was
    NOT a candidate at all tonight (absent from best_by_ticker) - "not
    scanned" when _build_best_by_ticker() never even saw a row for it
    in any eligible universe, else the first per-row exclusion reason
    it recorded (see that function's own watch_tickers/watch_diag
    docstring): "stale" / "DCF-unreliable" / "fund" /
    "fallback-financials" / "dedupe"."""
    diag = (watch_diag or {}).get(ticker) or {}
    if not diag.get("seen"):
        log(f"[top100_watch] {ticker} incumbent={'yes' if ticker in incumbent_tickers else 'no'} "
            f"result=not scanned")
        return
    reason = diag.get("exclude_reason") or "unknown"
    log(f"[top100_watch] {ticker} incumbent={'yes' if ticker in incumbent_tickers else 'no'} "
        f"result=excluded:{reason}")


def _log_top100_watch(log, watch_tickers, watch_diag, best_by_ticker, pool_tickers,
                       main_naive_cutoff, extension_tickers, au_naive_cutoff,
                       incumbent_tickers):
    """TASK 65 (Director-directed, 15 Nov 2026, NU case) - the full
    per-night "[top100_watch]" report for every ticker in
    nightly_scan.QUALITY_V2_DIAGNOSTIC_WATCHLIST, called once from
    select_top100_pool() after the real selection (main pool + ASX
    extension) is fully resolved. Logging only - reads the already-
    decided `pool`/`extension`, never re-runs or influences selection.

    Each watched ticker gets EXACTLY one line: evaluated against the
    main 200 cut if it's in the main pool, or (for a .AX ticker that
    isn't) against the ASX extension's own cut when one was computed
    tonight - the one mechanism that actually decided its fate -
    falling back to the main cut for a non-.AX ticker that simply
    didn't make the pool. A ticker absent from best_by_ticker entirely
    gets the "not a candidate" line instead (_log_top100_watch_
    excluded())."""
    for ticker in sorted(watch_tickers):
        row = best_by_ticker.get(ticker)
        if row is None:
            _log_top100_watch_excluded(log, ticker, incumbent_tickers, watch_diag)
            continue
        if ticker in pool_tickers:
            cutoff = main_naive_cutoff
            result = (
                "selected" if cutoff is None or row.get("value_score", 0) >= cutoff
                else "kept by buffer"
            )
        elif ticker.endswith(".AX") and au_naive_cutoff is not None:
            cutoff = au_naive_cutoff
            if ticker in extension_tickers:
                result = "selected" if row.get("value_score", 0) >= cutoff else "kept by buffer"
            else:
                result = "dropped"
        else:
            cutoff = main_naive_cutoff
            result = "dropped"
        _log_top100_watch_row(log, ticker, row, incumbent_tickers, cutoff, result)


def select_top100_pool(log=print, scan_day=None):
    """`scan_day` (audit fix B2 / Fable finding T6, 10 Oct 2026): the
    scheduler's own logical scan night for this Top 100 run (state
    ["top100_pending_for"] - see scheduler_engine._mark_top100_pending
    ()'s own docstring), threaded straight through to save_pool()/
    update_pool_presence()/seed_pool_presence() as `as_of` INSTEAD OF
    a fresh datetime.now(timezone.utc) read here - the exact same
    "Commit H" fix nightly_scan.run_universe_scan() already got for
    its own run_night parameter (see that function's own docstring):
    a Top 100 job that starts before midnight UTC but is still running
    when this function is reached would otherwise read tomorrow's
    date here, saving the pool and crediting pool_presence's
    consecutive-night streaks under the WRONG calendar day relative to
    the scan night the scheduler actually triggered this run for.
    Defaults to None (falls back to wall-clock "now", unchanged
    behaviour) for every direct/manual/test call that has no scheduler
    scan_day to pass - only scheduler_engine._run_top100() ever
    supplies one.

    Merges every ELIGIBLE saved universe's scan rows (see
    _eligible_scan_payloads() above for exactly what's excluded and
    why), de-duplicates by ticker, excludes any currently-flagged/non-
    trading row, keeps the top POOL_SIZE by (recomputed) Value Score,
    and persists the result via top100_store.save_pool(as_of=today's
    UTC date). Returns the saved GLOBAL pool only (unchanged contract -
    the ASX extension below is never part of this return value) -
    [{"ticker","company_name","universe","value_score","mos_pct",
    "price","intrinsic_value","currency","psychology","sector",
    "dividend_yield_pct","most_recent_quarter","generated_at",
    "stale_valuation"}, ...], Value Score descending. Never raises -
    a single bad universe file is skipped (scan_store.load_scan_raw()
    itself already returns None on any read error), and an empty
    result (no saved scans yet) simply persists/returns an empty pool
    rather than crashing.

    Top 100 selection freshness fix (30 Sep 2026, owner-directed):
    per ticker, picks the candidate row with the NEWEST generated_at
    (the last full fundamentals scan) among every eligible file that
    carries this ticker - NEVER the highest Long Score alone, which is
    what let a stale valuation win indefinitely (see this module's own
    POOL_MAX_FULL_SCAN_AGE_DAYS comment for the full root cause). Ties
    on generated_at (same file, or two files scanned in the same
    second) break on the row's own stored Long Score. A ticker whose
    every candidate is older than POOL_MAX_FULL_SCAN_AGE_DAYS still
    gets its freshest available candidate (there is nothing better to
    prefer) - flagged stale_valuation=1 so the page can disclose it,
    the row is never dropped or hidden for this alone. Value Score
    itself is then RECOMPUTED (see _recompute_value_score() above) -
    the winning row's own original stored Long Score is kept alongside
    as value_score_source_row, for audit.

    ASX EXTENSION (Top 20 Australia guaranteed-twenty, 25 Sep 2026,
    owner-approved mock): the global pool/selection above is otherwise
    completely untouched - pure global merit, exactly as before. After
    it's computed, if the pool's own .AX members fall short of
    TOP20_AU_TARGET, the next-best ASX companies by Value Score (same
    dedupe/exclusion rules, drawn from the same `best_by_ticker`
    candidate set, excluding anything already in the pool) are
    persisted ALONGSIDE it with asx_extension=True - a purely additive
    top100_pool column (top100_store's own guarded-ALTER-TABLE
    convention, same as psychology/sector). top100_store.current_pool()/
    previous_pool() both filter asx_extension out unconditionally, so
    every existing reader (Full 100, Mixed, USA, the homepage teaser,
    the changes strip, any exactly-100 assertion) is unaffected by its
    existence - only top100_store.current_asx_extension() and
    top100_render.py's own Australia-tab code ever read it."""
    # Pool expansion one-off persistence seed (1 Oct 2026, owner decision,
    # Commit 5): captured BEFORE anything below mutates top100_pool - at
    # this point top100_store.current_pool()/current_asx_extension() are
    # still LAST NIGHT's saved selection (today's save_pool() call, later
    # in this function, hasn't run yet) - see _seed_pool_expansion_once()
    # below for what this baseline is used for and why it's marker-
    # guarded to fire exactly once (the first run under the 100->200
    # bump), not every night.
    _pool_expansion_pending = not os.path.exists(_pool_expansion_v200_marker_path())
    _pool_expansion_baseline = (
        {r["ticker"] for r in top100_store.current_pool()} |
        {r["ticker"] for r in top100_store.current_asx_extension()}
        if _pool_expansion_pending else set()
    )

    # TASK 48 (Director-directed, 12 Nov 2026) - the sticky buffer's own
    # incumbent set, captured here UNCONDITIONALLY for the same reason
    # as _pool_expansion_baseline just above: this is still LAST
    # NIGHT's saved selection, before anything below mutates top100_
    # pool. Covers both the main pool and the ASX extension - "same
    # rule applies to the ASX extension" per the Director's own
    # instruction, and an extension-only incumbent is still an
    # incumbent for this purpose.
    _incumbent_tickers = (
        {r["ticker"] for r in top100_store.current_pool()} |
        {r["ticker"] for r in top100_store.current_asx_extension()}
    )

    # TASK 65 (Director-directed, 15 Nov 2026, NU case) - the watch
    # bookkeeping out-dict `_build_best_by_ticker()` mutates in place
    # (see that function's own watch_tickers/watch_diag docstring);
    # `_watch_tickers` is read straight off nightly_scan's own
    # QUALITY_V2_DIAGNOSTIC_WATCHLIST so this list never needs a second,
    # independently-maintained copy.
    _watch_tickers = nightly_scan.QUALITY_V2_DIAGNOSTIC_WATCHLIST
    _watch_diag = {}
    # TASK 83 (Director-directed, 28 Nov 2026, CIG case) - every ticker
    # any pre-ranking rule skips tonight, not just the fixed watchlist
    # (see _build_best_by_ticker()'s own excluded_diag docstring).
    _excluded_diag = {}
    best_by_ticker, eligible_count = _build_best_by_ticker(
        log=log, watch_tickers=_watch_tickers, watch_diag=_watch_diag,
        excluded_diag=_excluded_diag)

    # COMMIT 3 of instruction_top200_unrated_and_blank_replies_combined.md
    # (5 Oct 2026, Director-directed, owner-approved for build+push-on-
    # go, switch OFF by default): `_merit_ordered` is EXACTLY today's
    # pre-slice list - with the switch OFF, `pool` below is sliced from
    # it identically to before this commit (byte-identical to 007d669).
    # With the switch ON, _apply_backfill() walks the SAME list and
    # swaps in the next-in-line candidate for any UNRATED_MODEL/
    # UNRATED_FAILED one, within TOP200_BACKFILL_MAX positions beyond
    # POOL_SIZE. Either way the dry-run computation below (switch OFF)
    # uses the identical _apply_backfill()/_backfill_summary() pair the
    # live switch-ON path would use, so the owner preview and the real
    # thing can never disagree.
    _merit_ordered = sorted(best_by_ticker.values(), key=lambda r: r["value_score"], reverse=True)
    _set_aside_rows = []
    if is_backfill_live():
        _backfill = _apply_backfill(_merit_ordered, model=MODEL_TOP100)
        # A3 amendment of instruction_top200_amendments_and_currency_
        # view.md (5 Oct 2026, Director-directed): standins are merged
        # straight into `pool` - ordinary pool members from here on
        # (no new column, no special flag), so they're saved via the
        # same save_pool() call below, picked up by update_pool_
        # presence()'s own re-score-trigger bookkeeping automatically,
        # and rendered by the UNCHANGED public page exactly like any
        # other RATED row: current_pool() includes them, _sort_and_
        # gate_rated() sorts every RATED row (standin or not) by
        # composite together, and a WAITING row's own composite is
        # already None so it's already excluded from that same sort -
        # no new rendering code needed for the ranked list itself.
        pool = _backfill["counted"] + _backfill["standins"]
        for _row, _status in _backfill["set_aside"]:
            _row["backfill_set_aside"] = True
            _row["backfill_set_aside_status"] = _status
            _set_aside_rows.append(_row)
        _summary = _backfill_summary(_merit_ordered, _backfill, model=MODEL_TOP100)
        if _backfill["short"]:
            log(f"[top100] backfill WARNING: only {len(_backfill['counted'])} of {POOL_SIZE} "
                f"places filled within {POOL_SIZE + TOP200_BACKFILL_MAX} candidates")
        log(f"[top100] backfill: set aside {len(_summary['set_aside_model']) + len(_summary['set_aside_failed'])} "
            f"(model {len(_summary['set_aside_model'])}, failed {len(_summary['set_aside_failed'])}): "
            f"{', '.join(sorted(_summary['set_aside_model'] + _summary['set_aside_failed']))}; "
            f"pulled in {len(_summary['pulled_in'])}: {', '.join(_summary['pulled_in'])}; "
            f"new to score {_summary['new_to_score']}; "
            f"public list {_summary['public_list_count']} of {POOL_SIZE} "
            f"(scored-set rated {_summary['scored_set_rated']} + stand-ins {len(_summary['standin_tickers'])}); "
            f"waiting {_summary['scored_set_waiting']}; "
            f"set aside {len(_summary['set_aside_model']) + len(_summary['set_aside_failed'])}")
    else:
        # TASK 48 (Director-directed, 12 Nov 2026) - the sticky buffer
        # is never combined with the backfill path above (the
        # Director's own instruction never asked for that combination,
        # and backfill already has its own unrelated standin/set-aside
        # mechanics) - only reached here, is_backfill_live() already
        # False. _apply_sticky_buffer()'s own `score_key` default
        # (row["value_score"]) is exactly right here: "value_score" IS
        # whichever formula is currently live (today's plain formula,
        # or Quality v2/moat-blended, depending on TOP200_QUALITY_V2_
        # LIVE/TOP200_MOAT_BLEND_LIVE - see _recompute_value_score()'s
        # own docstring) - so the buffer always applies against
        # whatever score variant is actually selecting the real pool.
        if top200_sticky_buffer_live():
            pool, _ = _apply_sticky_buffer(_merit_ordered, POOL_SIZE, _incumbent_tickers, log=log)
        else:
            pool = _merit_ordered[:POOL_SIZE]
        try:
            _dry_backfill = _apply_backfill(_merit_ordered, model=MODEL_TOP100)
            _dry_summary = _backfill_summary(_merit_ordered, _dry_backfill, model=MODEL_TOP100)
            log(f"[top100] backfill dry run: would set aside "
                f"{len(_dry_summary['set_aside_model']) + len(_dry_summary['set_aside_failed'])} "
                f"(model {len(_dry_summary['set_aside_model'])}, failed {len(_dry_summary['set_aside_failed'])}): "
                f"{', '.join(sorted(_dry_summary['set_aside_model'] + _dry_summary['set_aside_failed']))}; "
                f"would pull in {len(_dry_summary['pulled_in'])}: {', '.join(_dry_summary['pulled_in'])}; "
                f"new to score {_dry_summary['new_to_score']}, est. cost ${_dry_summary['est_cost_usd']:.4f}; "
                f"public list would show {_dry_summary['public_list_count']} of {POOL_SIZE} "
                f"(scored-set rated {_dry_summary['scored_set_rated']} + "
                f"stand-ins {len(_dry_summary['standin_tickers'])}); "
                f"waiting {_dry_summary['scored_set_waiting']}; "
                f"set aside {len(_dry_summary['set_aside_model']) + len(_dry_summary['set_aside_failed'])}")
        except Exception as e:
            log(f"[top100] backfill dry run failed (non-fatal): {e}")
    as_of = scan_day or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    # COMMIT 3: backfill_set_aside is deliberately NEVER set explicitly
    # on `pool`/`extension` rows here (save_pool() already defaults it
    # to False via r.get("backfill_set_aside") when the key is absent)
    # - adding the key to these dicts would change select_top100_
    # pool()'s own JSON return value even with the switch OFF, breaking
    # the task's own "byte-identical to 007d669" requirement for a key
    # that every caller already treats as falsy by its absence.
    pool_tickers = {r["ticker"] for r in pool}
    for row in pool:
        row["asx_extension"] = False

    # COMMIT 3: a set-aside (UNRATED_MODEL/UNRATED_FAILED) ticker is
    # excluded from ASX-extension eligibility too ("same principle: an
    # unrated company never takes one of the 20 places" - the task's
    # own wording for the Top 20 tabs) - this is the one unambiguous
    # part of that principle to apply here; walking further down the
    # merit order to BACKFILL a replacement for the extension's own 40
    # target is left unchanged (ambiguous - see the report's own Top 20
    # tabs section for the two options). Without this exclusion the
    # same row object could end up claimed by both `extension` and
    # `_set_aside_rows`, producing two conflicting save_pool() upserts
    # for the same (as_of, ticker).
    _set_aside_tickers = {r["ticker"] for r in _set_aside_rows}
    au_in_pool = sum(1 for t in pool_tickers if t.endswith(".AX"))
    extension = []
    if au_in_pool < TOP20_AU_TARGET:
        needed = TOP20_AU_TARGET - au_in_pool
        _au_sorted_candidates = sorted(
            (r for t, r in best_by_ticker.items()
             if t.endswith(".AX") and t not in pool_tickers and t not in _set_aside_tickers),
            key=lambda r: r["value_score"], reverse=True,
        )
        # TASK 48 (Director-directed, 12 Nov 2026) - "same rule applies
        # to the ASX extension": the identical sticky-buffer cut as the
        # main pool above, same incumbent set, never combined with the
        # backfill path (is_backfill_live() - its own standin logic
        # just below is untouched either way).
        if top200_sticky_buffer_live() and not is_backfill_live():
            au_candidates, _ = _apply_sticky_buffer(_au_sorted_candidates, needed, _incumbent_tickers, log=log)
        else:
            au_candidates = _au_sorted_candidates[:needed]
        # A3 amendment of instruction_top200_amendments_and_currency_
        # view.md (5 Oct 2026, Director-directed, "the same rule
        # applies to the Top 20 tabs and the ASX extension") - the
        # SAME stand-in rule as the main 200: if the extension's own
        # `needed` slots contain WAITING members, walk further down
        # the SAME AU-only merit order for up to that many further
        # RATED-only AU standins, so the Top 20 Australia tab can
        # still show its own guaranteed 40 wherever enough RATED AU
        # candidates exist. Only when the switch is actually live -
        # with it OFF there are no set-aside tickers to exclude in the
        # first place, and this must never fire for the switch-OFF
        # byte-identical-to-007d669 guarantee.
        if is_backfill_live():
            _au_latest = top100_store.latest_scores_for_model(MODEL_TOP100, RUBRIC_VERSION)
            _au_failures = top100_store.score_failures_for_model(MODEL_TOP100, RUBRIC_VERSION)
            _au_waiting_count = sum(
                1 for row in au_candidates
                if company_status(_au_latest.get(row["ticker"]), _au_failures.get(row["ticker"])) == "waiting"
            )
            _au_already = {r["ticker"] for r in au_candidates}
            _au_standins = _standins_from_remaining(
                _au_sorted_candidates[needed:], _au_already, _set_aside_tickers,
                _au_waiting_count, model=MODEL_TOP100)
            au_candidates = au_candidates + _au_standins
        for row in au_candidates:
            row["asx_extension"] = True
        extension = au_candidates

    for _row in _set_aside_rows:
        _row["asx_extension"] = False

    # TASK 65 (Director-directed, 15 Nov 2026, NU case) - the full
    # "[top100_watch]" diagnostic report, logged once pool/extension are
    # both fully resolved. `au_naive_cutoff` is None whenever the ASX
    # extension didn't even run tonight (au_in_pool already >=
    # TOP20_AU_TARGET) - exactly the condition under which `_au_sorted_
    # candidates`/`needed` themselves don't exist, so _log_top100_watch()
    # falls every .AX watched ticker back to the main cut in that case,
    # same as any non-.AX ticker. Logging only - never influences
    # selection, computed entirely from values the real selection above
    # already decided.
    _log_top100_watch(
        log, _watch_tickers, _watch_diag, best_by_ticker, pool_tickers,
        _naive_cutoff_for(_merit_ordered, POOL_SIZE),
        {r["ticker"] for r in extension},
        _naive_cutoff_for(_au_sorted_candidates, needed) if au_in_pool < TOP20_AU_TARGET else None,
        _incumbent_tickers,
    )

    # (1 Oct 2026 owner-directed defensive assert removed 2 Oct 2026: it
    # re-derived this same dcf_looks_unreliable() check from the curated
    # intrinsic_value/price pair and raised if it ever fired, on the
    # premise that the per-row skip above made it unreachable. It
    # wasn't - the per-row skip only checked the scan-time "DCF
    # Unreliable" flag, and a row's price can be repriced between scan-
    # save and this function running, so a row could legitimately
    # become unreliable-by-current-price after the old skip ran but
    # before this assert, crashing the whole nightly job (no pool
    # saved) on 'CARG' at 23:00 UTC on 1 Oct. The fix is upstream, not
    # here: the per-row loop above now also checks current price, so a
    # row like that is excluded before best_candidate is ever built and
    # never reaches this point - no assert needed, and a hard crash is
    # never an acceptable outcome for a data-staleness condition.)

    # TASK 83 (Director-directed, 28 Nov 2026, CIG case) - the #200/
    # #201 cut-off record: `_merit_ordered` is the pre-slice, pre-
    # backfill/sticky-buffer merit order (computed near the top of
    # this function, untouched by anything below), so this reads the
    # exact same "naive" rank-200 line _naive_cutoff_for()/_apply_
    # sticky_buffer() already measure against - never a second,
    # independently-derived cutoff. #201 is simply the next entry in
    # that same order; both are None only when `_merit_ordered` has
    # fewer than 200/201 entries (an empty or very thin universe).
    # Logged + persisted on every row of tonight's save (pool,
    # extension and set-asides alike) via 4 new, purely additive
    # top100_pool columns - same guarded-ALTER-TABLE/denormalized-
    # selection-fact convention pool_selection_rule already uses - so
    # top100_render.pool_changes() can read "tonight's cut-off" straight
    # off current_pool()'s own rows with no second table lookup.
    _cutoff_score = _naive_cutoff_for(_merit_ordered, POOL_SIZE)
    _cutoff_ticker = (
        _merit_ordered[POOL_SIZE - 1]["ticker"] if len(_merit_ordered) >= POOL_SIZE else None
    )
    _next_entry = _merit_ordered[POOL_SIZE] if len(_merit_ordered) > POOL_SIZE else None
    _next_score = _next_entry["value_score"] if _next_entry else None
    _next_ticker = _next_entry["ticker"] if _next_entry else None
    if _cutoff_score is not None:
        _next_str = (
            f"; #201={_next_score} (ticker {_next_ticker})" if _next_entry else "; #201=n/a (fewer than 201 candidates)"
        )
        log(f"[top100] cut-off {as_of}: #200 Value Score={_cutoff_score} "
            f"(ticker {_cutoff_ticker}){_next_str}")
    for _row in pool + extension + _set_aside_rows:
        _row["cutoff_value_score"] = _cutoff_score
        _row["cutoff_ticker"] = _cutoff_ticker
        _row["next_excluded_value_score"] = _next_score
        _row["next_excluded_ticker"] = _next_ticker

    # TASK 83 item 2 - per-excluded-ticker rule, persisted for pool_
    # changes()'s own dropped-reason text. `_excluded_diag` (mutated
    # in place by _build_best_by_ticker() above) still carries an
    # entry for a ticker that was skipped in ONE universe's row but
    # then became a real candidate via a different, clean one - only
    # entries for tickers NOT in the final best_by_ticker are real
    # exclusions, exactly like watch_diag's own "a reason this ticker
    # got skipped at least once" caveat (see that function's own
    # docstring). Non-fatal: a failure here must never fail pool
    # selection itself over a display-only diagnostic table.
    try:
        top100_store.save_selection_diag(
            {t: r["value_score"] for t, r in best_by_ticker.items()},
            {t: r for t, r in _excluded_diag.items() if t not in best_by_ticker},
            as_of,
        )
    except Exception as e:
        log(f"[top100] could not save selection diagnostics: {e}")

    _fill_missing_sectors(pool + extension + _set_aside_rows, log=log)
    top100_store.save_pool(pool + extension + _set_aside_rows, as_of)

    # TASK 61 (Director-directed, 15 Nov 2026): Quality on sale gets its
    # own "Recently added" streak history, separate from Top 200 pool
    # membership above - same as_of as tonight's pool snapshot, same
    # capped ticker list the tab itself shows (quality_on_sale_
    # candidates() is already ranked + capped to QUALITY_ON_SALE_MAX_
    # CANDIDATES, so no second filter/cap is applied here).
    try:
        _qos_result = quality_on_sale_candidates(log=log)
        top100_store.save_quality_on_sale_pool(
            [c["ticker"] for c in _qos_result.get("candidates", [])], as_of
        )
    except Exception as _qos_exc:
        log(f"TASK 61: Quality on sale snapshot save failed (non-fatal): {_qos_exc}")

    if _pool_expansion_pending:
        # Pool expansion one-off persistence seed (1 Oct 2026, owner
        # decision, Commit 5): every ticker in TONIGHT's selection that
        # wasn't in the baseline captured above (last night's saved 100/
        # ASX-20 pool) is a brand-new entrant purely because the pool
        # grew 100->200 - seeded straight to consecutive_nights=
        # NEWCOMER_PERSISTENCE_NIGHTS (read live below, not hard-coded
        # here) so the newcomer-persistence-filter gate doesn't defer
        # scoring the whole expansion by that many nights, same marker-
        # guarded one-off pattern as seed_pool_presence_for_v6_once()
        # above. Called BEFORE update_pool_presence() below (not after):
        # top100_store.seed_pool_presence() is an INSERT OR IGNORE, so
        # once it writes last_seen_utc_date=as_of/consecutive_nights=
        # NEWCOMER_PERSISTENCE_NIGHTS for an expansion ticker, update_pool_
        # presence()'s own "last_seen_utc_date IS utc_date already -> left
        # unchanged" rule leaves that 3 untouched a moment later - doing
        # it the other way around would let update_pool_presence() write
        # consecutive_nights=1 FIRST (no prior row), and then this seed's
        # own INSERT OR IGNORE would no-op against that existing row,
        # leaving the expansion gated exactly as this seed exists to
        # prevent. Genuine churn from tomorrow night onward is gated as
        # normal - this block never fires again once its marker exists.
        try:
            tonight_tickers = {r["ticker"] for r in pool} | {r["ticker"] for r in extension}
            expansion_tickers = sorted(tonight_tickers - _pool_expansion_baseline)
            if expansion_tickers:
                top100_store.seed_pool_presence(
                    {t: NEWCOMER_PERSISTENCE_NIGHTS for t in expansion_tickers}, as_of,
                )
            log(f"[top100] pool expansion: seeded {len(expansion_tickers)} "
                f"expansion tickers past the persistence gate")
        except Exception as e:
            log(f"[top100] pool expansion seeding failed: {e}")
        finally:
            try:
                with open(_pool_expansion_v200_marker_path(), "w") as f:
                    f.write(datetime.now(timezone.utc).isoformat())
            except OSError as e:
                log(f"[top100] pool expansion seeding: could not write marker file: {e}")

    try:
        # Newcomer persistence filter (1 Oct 2026, owner decision): every
        # ticker in TONIGHT's selection (pool + extension) gets its
        # pool_presence streak updated here, right after the selection
        # itself is persisted - see top100_store.update_pool_presence()'s
        # own docstring for the increment/reset rule. Wrapped in its own
        # try/except: a failure here must never fail pool selection
        # itself over a display/gating-only side table.
        top100_store.update_pool_presence([r["ticker"] for r in pool + extension], as_of)
    except Exception as e:
        log(f"[top100] could not update pool presence: {e}")
    stale_count = sum(1 for r in pool if r.get("stale_valuation"))
    log(f"[top100] selected {len(pool)} companies for {as_of} "
        f"(from {len(best_by_ticker)} deduped candidates across "
        f"{eligible_count} eligible universes, freshest-row-wins); "
        f"stale valuations (>{POOL_MAX_FULL_SCAN_AGE_DAYS}d, no fresher candidate): {stale_count}; "
        f"ASX extension: {len(extension)} added ({au_in_pool} pool Australians -> "
        f"{au_in_pool + len(extension)} total for Top 20 Australia)")
    # COMMIT 1 of instruction_top200_unrated_and_blank_replies_combined.md
    # (5 Oct 2026, Director-directed): "after every selection" half of
    # the task's own coverage log line - read-only, no effect on the
    # pool just saved above.
    _log_coverage(pool + extension, log=log)
    # PART 5 STEP 5.2 (8 Oct 2026, Director-directed): the preview
    # cost-estimate log line - advisory only, read-only, unconditional
    # (fires whether or not TOP200_PREVIEW_UNIVERSES is set) - see
    # _log_preview_universe_cost_estimate()'s own docstring.
    _log_preview_universe_cost_estimate(log=log)
    # TASK 22 (Director-directed, 27 Oct 2026): item 7's own exact
    # "N candidates would enter, M would be displaced, cutoff X -> Y"
    # log line, one per universe actually in TOP200_PREVIEW_UNIVERSES -
    # see _log_preview_country_summary()'s own docstring. A no-op when
    # that env var is unset/empty, same as the cost-estimate line
    # above being a no-op for every non-private universe.
    _log_preview_country_summary(log=log)
    return pool


_SECTOR_FILL_MAX_PER_NIGHT = 40


def _fill_missing_sectors(rows, log=print):
    """Sector fallback Part 2 (27 Sep 2026, owner-reported): a bounded,
    one-shot yfinance fallback for whichever `rows` (pool + extension,
    mutated in place) still have no sector after Part 1's scan-row ->
    sector_cache_store -> ASX static map chain (scanner_engine.sector_
    for_ticker(), called while best_by_ticker is built above) - tickers
    like MELI/CARG/WDFC that have never been scanned under ANY sector-
    carrying universe at all, so no cache/static-map answer exists yet
    either. Capped at _SECTOR_FILL_MAX_PER_NIGHT fetches a night so a
    large blank backlog can never turn one pool selection into a
    hundreds-of-tickers fetch storm; every ticker this learns a sector
    for is written into sector_cache_store (source="top100_info") and
    therefore never fetched again by ANYTHING in this codebase, so the
    steady state (after the first night or two) is zero fetches - only
    a genuinely new, never-before-seen pool entrant costs one more call.

    Reuses nightly_scan._yf_call_with_retry() - the same crumb-
    poisoning/429-retry helper nightly_scan.py's own per-ticker fetch
    loop already uses - rather than writing a second retry loop, and
    nightly_scan.PER_TICKER_SLEEP between calls, same Yahoo-etiquette
    pacing every other per-ticker yfinance loop in this app already
    follows. Never raises, and a fetch failure or a ticker with
    genuinely no sector on Yahoo is simply left blank - this must never
    fail pool selection over a display-only field. Logs
    "[top100] sector fill: N fetched, M learned, K still blank" every
    run (even when N is 0) so the Railway log shows the one-off cost on
    a night with backlog and the steady-state zero afterwards."""
    missing = [r for r in rows if not (r.get("sector") or "").strip()]
    fetched = learned = 0
    for row in missing[:_SECTOR_FILL_MAX_PER_NIGHT]:
        ticker = row["ticker"]
        info = nightly_scan._yf_call_with_retry(
            lambda: yf.Ticker(ticker).info, log, ticker, "sector fill",
        ) or {}
        fetched += 1
        sector = info.get("sector")
        if isinstance(sector, str) and sector.strip():
            sector = sector.strip()
            sector_cache_store.learn(ticker, sector, source="top100_info")
            row["sector"] = sector
            learned += 1
        time.sleep(nightly_scan.PER_TICKER_SLEEP)
    still_blank = sum(1 for r in rows if not (r.get("sector") or "").strip())
    log(f"[top100] sector fill: {fetched} fetched, {learned} learned, {still_blank} still blank")


def pool_changes(current=None, previous=None, excluded=None, candidates=None):
    """{"new": [{"ticker", "value_score", "cutoff"}, ...], "dropped":
    [{"ticker", "reason_kind", ...}, ...]} - the page's own "changes
    strip". `current`/`previous` default to top100_store.current_
    pool()/previous_pool() when omitted (tests pass their own
    fixtures instead).

    TASK 89 (Director-directed, Director-verified, 2 Dec 2026): "new"
    used to be a bare list of ticker strings, so _changes_strip()
    could give a dropped chip a reason (TASK 83) but never a new chip
    any tooltip at all. Each entry is now {"ticker", "value_score",
    "cutoff"} read straight off that ticker's OWN row in `current`
    (every real pool row already carries both "value_score" and
    "cutoff_value_score" - TASK 83 item 1's own denormalized-
    selection-fact convention) - "value_score"/"cutoff" are both None
    when either is missing on that row (a test fixture that only sets
    one, or neither), never fabricated.

    TASK 83 (Director-directed, 28 Nov 2026 - CIG case, CONFIRMED
    BUG): every dropped ticker used to get the SAME generic text
    ("still scanned, but its Value Score fell outside the top 200")
    even when a pre-ranking rule (DCF-unreliable, fund, fallback-
    financials, share-class/cross-listing dedupe) removed it before
    ranking ever happened - CIG's own real reason (Top 200 score 47.8
    on 27 Nov) couldn't be told apart from genuine cutoff churn. Each
    dropped ticker's dict is now one of three shapes, picked in this
    order:
      1. {"ticker", "reason_kind": "delisted"} - not in ANY scanned
         universe tonight at all (unchanged meaning).
      2. {"ticker", "reason_kind": "excluded_rule", "rule"} - still
         scanned, but a pre-ranking rule removed it before it ever
         became a ranked candidate. `rule` is one of "stale"/
         "dcf_unreliable"/"fund"/"fallback_financials"/"dedupe" -
         top100_render._dropped_reason_text() turns this into plain
         English/Spanish.
      3. {"ticker", "reason_kind": "below_cutoff", "value_score",
         "cutoff"} - a real ranked candidate tonight, just below the
         real #200 line.
      4. {"ticker", "reason_kind": "below_cutoff_unknown"} - still
         scanned, not a known exclusion, but no diagnostic score/
         cutoff data is available to say more (e.g. a fresh DB with
         no selection_diag ever saved, or a current_pool() fixture
         that never set cutoff_value_score) - falls back to the OLD
         generic wording rather than fabricating a number.

    `excluded` ({ticker: rule}) and `candidates` ({ticker: value_score})
    default to top100_store.selection_diag_latest()'s own two maps for
    the most recent night a selection ran - "at least for the latest
    night" per the task's own item 2, so an OLDER dropped ticker (one
    that left the pool more than one selection cycle ago) may fall
    through to case 4 above once that night's own diagnostic has aged
    out, rather than ever showing a stale or wrong reason. `cutoff` (the
    real #200 Value Score) is read straight off `current`'s own rows
    (every real pool row carries "cutoff_value_score" - TASK 83 item 1,
    the same denormalized-selection-fact convention pool_selection_rule
    already uses) - never a fourth parameter, so a test fixture only
    has to set that one key on its own `current` rows to exercise case 3."""
    current = top100_store.current_pool() if current is None else current
    previous = top100_store.previous_pool() if previous is None else previous
    if excluded is None or candidates is None:
        _diag = top100_store.selection_diag_latest() or {}
        if excluded is None:
            excluded = _diag.get("excluded") or {}
        if candidates is None:
            candidates = _diag.get("candidates") or {}
    cutoff = next((r.get("cutoff_value_score") for r in current if r.get("cutoff_value_score") is not None), None)

    current_tickers = {r["ticker"] for r in current}
    previous_tickers = {r["ticker"] for r in previous}
    current_by_ticker = {r["ticker"]: r for r in current}

    new = [
        {
            "ticker": ticker,
            "value_score": current_by_ticker[ticker].get("value_score"),
            "cutoff": current_by_ticker[ticker].get("cutoff_value_score"),
        }
        for ticker in sorted(current_tickers - previous_tickers)
    ]

    current_universe_tickers = set()
    for universe in scan_store.list_saved_universes():
        if universe == IMPORTED_UNIVERSE:
            continue
        payload = scan_store.load_scan_raw(universe)
        if not payload:
            continue
        current_universe_tickers |= {
            (r.get("Ticker") or "").strip().upper() for r in payload.get("rows") or []
        }

    dropped = []
    for ticker in sorted(previous_tickers - current_tickers):
        if ticker not in current_universe_tickers:
            dropped.append({"ticker": ticker, "reason_kind": "delisted"})
        elif ticker in excluded:
            dropped.append({"ticker": ticker, "reason_kind": "excluded_rule", "rule": excluded[ticker]})
        elif ticker in candidates and cutoff is not None:
            dropped.append({
                "ticker": ticker, "reason_kind": "below_cutoff",
                "value_score": candidates[ticker], "cutoff": cutoff,
            })
        else:
            dropped.append({"ticker": ticker, "reason_kind": "below_cutoff_unknown"})

    return {"new": new, "dropped": dropped}


def qos_changes(current_tickers=None, previous_tickers=None, as_of=None):
    """TASK 99 (Director-directed, owner-approved, 10 Dec 2026) - the
    Quality on sale tab's own "what changed" box. {"new": [{"ticker",
    "date_joined"}, ...], "dropped": [{"ticker", "reason"}, ...]} -
    same new/dropped SHAPE as pool_changes() above, but diffs
    top100_store's own stored top100_qos_pool snapshots (current_qos_
    pool_tickers()/previous_qos_pool_tickers()) rather than recomputing
    quality_on_sale_candidates() live - cheap, and independent of
    whether the Quality on sale TAB itself is even rendered this page
    view.

    `current_tickers`/`previous_tickers`/`as_of` default to top100_
    store's own current_qos_pool_tickers()/previous_qos_pool_tickers()/
    latest_qos_as_of() when omitted (tests pass their own fixtures
    instead).

    Unlike pool_changes()'s own selection_diag-backed reasons,
    top100_qos_pool stores ONLY (as_of, ticker) - no per-ticker
    exclusion diagnostic exists for Quality on sale, so a dropped
    entry's own "reason" is always None here (never a guessed one) -
    "with reason where known" degrades honestly to "not known" rather
    than inventing a diagnostic this store doesn't have."""
    current_tickers = (
        top100_store.current_qos_pool_tickers() if current_tickers is None else current_tickers
    )
    previous_tickers = (
        top100_store.previous_qos_pool_tickers() if previous_tickers is None else previous_tickers
    )
    as_of = top100_store.latest_qos_as_of() if as_of is None else as_of

    new = [
        {"ticker": ticker, "date_joined": as_of}
        for ticker in sorted(current_tickers - previous_tickers)
    ]
    dropped = [
        {"ticker": ticker, "reason": None}
        for ticker in sorted(previous_tickers - current_tickers)
    ]
    return {"new": new, "dropped": dropped}


# -----------------------------------------------------------------
# AI scoring: dimensions, weights, prompt.
# -----------------------------------------------------------------

# (key, label, weight) - the ten AI-SCORED dimensions (v2 rubric). The
# eleventh composite component, "return", is Python-computed (see
# composite_score() below, publicly labelled "Research Score" on the
# page) and carries WEIGHT_RETURN, not a model-scored dimension - kept
# in this same block purely so every weight lives in ONE place, per
# the task's own "all weights in one constants block for easy tuning"
# instruction.
#
# v2 amendment (Top 100 amendment v2, Sep 2026) replaced v1's 18+10
# scheme (moat/regulatory/balance_sheet_resilience/inflation_exposure,
# WEIGHT_RETURN=18) with this 17+83 one: "moat" -> "competitive
# position" (profitability re-scoring explicitly forbidden - the
# site's own numeric Quality factor already measures it, see the
# DE-CIRCULARISATION PRINCIPLE in _SYSTEM_PROMPT below and this
# commit's own report for the exact Quality-factor input list),
# "regulatory" -> "regulatory & legal" (litigation folded in),
# "balance_sheet_resilience" -> "balance_sheet_fixed_charges"
# (operating fixed-cost rigidity folded in, not just financial
# leverage), "inflation_exposure" DROPPED as a standalone dimension
# (folded into pricing_power, now "pricing power & cost pass-
# through"), and "management" ADDED (new - integrity/candour/
# execution record, distinct from deal outcomes). See RUBRIC_VERSION
# below for why this is a cache-invalidating change, not an in-place
# edit.
WEIGHT_RETURN = 17
DIMENSIONS = [
    ("ai_exposure", "AI exposure", 12),
    ("competitive_position", "Competitive position", 10),
    ("regulatory_legal", "Regulatory & legal", 10),
    ("customer_concentration", "Customer concentration", 10),
    ("pricing_power", "Pricing power & cost pass-through", 10),
    ("accounting_quality", "Accounting quality", 8),
    ("balance_sheet_fixed_charges", "Balance sheet & fixed charges", 8),
    ("management", "Management quality", 6),
    ("capital_allocation", "Capital allocation", 5),
    ("reinvestment_runway", "Reinvestment runway", 4),
]
assert WEIGHT_RETURN + sum(w for _k, _l, w in DIMENSIONS) == 100

DIMENSION_KEYS = [k for k, _l, _w in DIMENSIONS]
DIMENSION_WEIGHT = {k: w for k, _l, w in DIMENSIONS}
DIMENSION_LABEL = {k: l for k, l, _w in DIMENSIONS}

# Top 100 Research Score rework (25 Sep 2026, owner-approved mock): the
# ten AI dimensions' own weights (83 today, since WEIGHT_RETURN=17 and
# the two sum to 100 per the assert above) - the denominator composite_
# score() rescales a fully-scored company's analytical total against,
# and the same number top100_render.py's methodology panel divides by
# to display each dimension's weight rescaled onto a 0-100 feel. A
# derived constant, not a new tunable - DIMENSIONS itself is untouched.
DIMENSION_WEIGHT_TOTAL = sum(w for _k, _l, w in DIMENSIONS)

# >= this many null dimensions (out of ten) -> NOT RATED. The task's
# own rule, named here rather than an inline "3" so it reads the same
# in the prompt text, the scoring parser, and the page.
NOT_RATED_MIN_NULLS = 3

# Cache-key version tag for the SCORING RUBRIC (dimension set, weights,
# anchors, prompt wording - not the Claude model, which already has
# its own cache-key component). Bumped whenever the rubric itself
# changes meaning, so old scores under a retired rubric are never
# silently read back as if they answered the new questions - see
# top100_store.save_score()/get_score()/scores_for_quarter_model()'s
# own rubric_version parameter and _migrate_scores_schema_v2()'s
# migration docstring for the mechanics. "v1" is the implicit,
# unversioned scheme every score was cached under before this constant
# existed - the migration backfills exactly that label for old rows,
# it is never written by new code.
#
# v2 -> v3 (25 Sep 2026, owner-approved mock, "headwind_and_currency_
# risk_mock.html"): current_headwind added to the response schema (see
# _response_schema()'s own comment) - a new question the model answers,
# so every pooled company is "unscored" under v3 until the next nightly
# run re-scores it. This IS the delivery mechanism, not a side effect:
# no schema migration needed (rubric_version was already part of the
# top100_scores PK, exactly for this kind of bump - see
# _migrate_scores_schema_v2()'s own docstring), the current_headwind
# column is a purely additive ALTER TABLE (top100_store.py), and v2
# rows stay preserved under their own key, untouched. Weights,
# DIMENSIONS, max_tokens and the cache-key STRUCTURE are all otherwise
# unchanged by this bump - see composite_score()'s own docstring for
# why a headwind, like the inversion synthesis, has zero effect on any
# score or ranking (display-only, same status as the inversion line).
#
# v3 -> v4 (26 Sep 2026, owner-approved mock, "top100_v4_market_
# structure_onefoot_mock.html"): two more questions added to the
# response schema - market_structure/market_structure_comment (the
# competitive structure of the company's PRIMARY profit pool) and
# one_foot_hurdle/one_foot_comment (Buffett's one-foot-bar test) - see
# _response_schema()'s own comment for the exact fields. Same delivery
# mechanism as v2->v3: every pooled company is "unscored" under v4
# until the next nightly run, the four new columns are a purely
# additive ALTER TABLE (top100_store.py), no rubric_version PK/schema
# migration needed, and v3 (and earlier) rows stay preserved under
# their own key untouched. KNOWN GAP this bump reopens (already
# fixed once, for the v2->v3 bump): every pooled company reads as
# unscored under "v4" until the next nightly run completes, which
# would blank the page/AWAITING-shelve every company for up to a day -
# see top100_render._enriched_pool()'s own "previous rubric" fallback,
# shipped ALONGSIDE this bump specifically so that gap never recurs.
# v4 -> v5 (30 Sep 2026, owner-approved mock, "mock_top100_v5_munger_
# line.html"): two more questions added to the response schema -
# munger_quality/munger_comment (Munger's "great business at a fair
# price" quality test - distinct from one_foot_hurdle, which is about
# the DECISION at today's price, not the business itself) and
# big_wave/big_wave_comment (Munger's "big wave to ride" - is there a
# secular market tailwind carrying the business regardless of its own
# execution) - see _response_schema()'s own comment for the exact
# fields. Same delivery mechanism as v3->v4: every pooled company is
# "unscored" under v5 until the next nightly run, the four new columns
# are a purely additive ALTER TABLE (top100_store.py), no rubric_
# version PK/schema migration needed, and v4 (and earlier) rows stay
# preserved under their own key untouched. The v3->v4 "previous rubric"
# fallback (top100_render._score_row_with_fallback()) already covers
# this transition too - it keys off rubric_version generically, not a
# hardcoded "v4" literal. Weights, DIMENSIONS, max_tokens and the
# cache-key STRUCTURE are all otherwise unchanged - both new question
# pairs are display-only, same zero-effect-on-scoring status as every
# other synthesis field here (see composite_score()'s own docstring -
# it is never touched by this bump).
#
# v5 -> v6 (1 Oct 2026, owner-directed, "shorter rubric + packed
# requests" cost task): NOT a new question - every dimension, label
# vocabulary, sentinel convention and output field is byte-for-byte
# identical to v5. This bump exists because the WIRE SHAPE of the
# request/response changed: up to TOP100_COMPANIES_PER_REQUEST
# companies are now packed into one request (see that constant's own
# comment), the response schema is wrapped in a top-level {"companies":
# [...]} array with a "ticker" field added to each item so results can
# be matched regardless of order (see _response_schema()'s own
# comment), and _SYSTEM_PROMPT itself was trimmed (repeated phrasing +
# the four worked-example "Calibration:" lines cut, every rule/
# criterion/sentinel kept - see _SYSTEM_PROMPT's own comment for the
# exact diff). None of that changes what the model is actually asked
# to judge, but it DOES change what a v5-cached score is an answer to
# (a single-company prompt, not a 5-packed one) - rubric_version is
# already part of the cache key for exactly this kind of "the
# questions are the same but how they were asked changed" bump (same
# reasoning as every prior version here), so this follows the same
# delivery mechanism as v2->v3/v3->v4/v4->v5: every pooled company is
# "unscored" under v6 until the next nightly run (one full re-score,
# ~115 names, budget ~$2.5 under the new packed shape), the previous-
# rubric fallback covers the gap exactly as before, and v5 (and
# earlier) rows stay preserved under their own key untouched.
RUBRIC_VERSION = "v6"

# TASK 66 (Director-directed, owner-approved, 16 Nov 2026): NOT bumped
# for the Recent-news-block / current_headwind prompt change. Unlike
# the v2-v6 bumps above, this one changes the TEXT the model is shown
# (a per-company "Recent news" block, plus one added sentence in
# CURRENT HEADWIND's own instructions) without changing the response
# SCHEMA at all - current_headwind is already a plain string field, no
# new property, no vocabulary change. Bumping rubric_version here would
# mark every one of tonight's ~200 already-current-rubric rows
# "unscored" again (the same mechanism v2->v6 deliberately used to
# force a full re-score each time), which the task's own instruction
# explicitly forbids ("if a bump would trigger rescoring of the whole
# pool tonight, DON'T bump"). Instead, top100_scores gets a new,
# purely-additive `headwind_news` column (see top100_store.save_score()
# -> _migrate_scores_schema_v2()'s own ALTER TABLE comment) recording
# whether THIS row's own current_headwind answer had a Recent news
# block to work from - every existing row simply reads NULL/unknown,
# and every ticker picks up the news-grounded prompt the next time it's
# naturally rescored anyway (a new entrant, a new reported period, or
# the 200-day age ceiling - see _unscored_tickers()'s own docstring),
# exactly the gradual rollout the task asked for.


# v6 packed requests (1 Oct 2026, owner-directed): how many companies'
# worth of scoring one Batches API request now carries. Before this,
# every request's own ~10k-token system+schema prefix was paid once PER
# COMPANY; packing N companies into one request still pays that prefix
# only once per REQUEST, so the real saving scales with this constant,
# not with a shorter rubric alone (see _SYSTEM_PROMPT's own trim for
# that separate, smaller saving). Each request's own max_tokens scales
# with however many entrants IT actually carries (see _request_params()
# below) - the last request of a night, when the unscored count doesn't
# divide evenly by this constant, simply packs fewer and gets a
# proportionally smaller budget, never a wasted full-size one.
TOP100_COMPANIES_PER_REQUEST = 5

MODEL_TOP100 = "claude-opus-5-5"

# Anthropic's published per-million-token pricing for this model
# (anthropic.com/claude pricing page, checked Sep 2026) - Batch API
# pricing is 50% of standard, applied in estimate_batch_cost_usd()
# below. Same "hardcoded constant, occasionally rechecked" convention
# ai_client.py's own pricing constants already use, for the same
# reason (no live pricing lookup, one more network call with its own
# failure modes, for a number that changes rarely).
TOP100_INPUT_USD_PER_MTOK = 4.00
TOP100_OUTPUT_USD_PER_MTOK = 20.00

# Honest cost accounting (1 Oct 2026, owner-directed). Root cause of the
# Console-vs-site-log gap this fixes: poll_and_ingest_batch() used to sum
# only usage.input_tokens, which EXCLUDES usage.cache_creation_input_
# tokens/cache_read_input_tokens - separate fields on the same usage
# object. With cache_control still on _request_params()'s system block
# (dropped below, this same push - see that function's own comment) and
# every batch request executing in PARALLEL, most requests miss the
# cache and the ~10k-token system+schema prefix was billed as a cache
# WRITE (1.25x input) on nearly every one of the 108 nightly requests,
# never once counted. Per Anthropic's published pricing: a cache write
# costs 1.25x the standard input rate, a cache read 0.10x - applied in
# estimate_batch_cost_usd() below, alongside the plain input/output
# terms it already had.
CACHE_WRITE_MULTIPLIER = 1.25
CACHE_READ_MULTIPLIER = 0.10
BATCH_DISCOUNT = 0.5

# Pool expansion (1 Oct 2026, owner decision): doubled 120 -> 240
# alongside POOL_SIZE's own 100 -> 200 bump - the per-UTC-day cap of 2
# batches / TOP100_MAX_ENTRANTS_PER_UTC_DAY (= 2 * this constant, see
# below) stays unchanged in SHAPE, so a 215-name expansion night (the
# first night this ships: ~115 names needing a v6 re-score + ~100 new
# expansion entrants) still fits inside one UTC day's two-batch cap.
MAX_NIGHTLY_SCORES = 240

# Results-driven Top 100 refresh (27 Sep 2026, owner-directed): the
# age-based safety net for _unscored_tickers()'s rule (c) - two half-
# year reporting cycles, so a normally-reporting company (US quarterly,
# ASX/LSE half-yearly) always hits rule (b) (its most_recent_quarter
# actually changing) well before it ever reaches this fallback. Only a
# company whose results signal is missing or stuck re-scores on age
# alone.
RESCORE_MAX_AGE_DAYS = 200

# Newcomer persistence filter (1 Oct 2026, owner decision): a ticker
# entering the Top 100 pool for the first time (no score under ANY
# rubric version, and not in the pool the previous night) is not
# submitted until it has appeared in the pool on this many CONSECUTIVE
# nightly selections - see _true_newcomer_gated()'s own docstring.
# Rationale (owner's own words): churn at the pool boundary (positions
# ~90-100) was the main driver of daily submissions; a name that holds
# its place this many nights is far more likely to stay, so the
# ~$0.05-0.10 cost per company is spent once instead of on names that
# fall out the next day. Applies ONLY to never-scored newcomers -
# results-driven re-scores, the RESCORE_MAX_AGE_DAYS safety net,
# rubric-version re-scores (including this v6 bump's own full re-
# score) and the previous-rubric fallback are all unaffected.
NEWCOMER_PERSISTENCE_NIGHTS = 5

# Audit fixes, Commit 1 (30 Sep 2026, owner-directed, "close the no-
# resubmit-loop door"): scheduler_engine._run_top100_poll used to
# resubmit whenever poll_and_ingest_batch() returned non-None and
# nothing was pending - a batch ending 0 scored / N failed still
# returns a dict, so the SAME failed tickers got resubmitted every
# hourly poll, forever, with the failure never recorded anywhere for
# _unscored_tickers() to see. Two independent guards close this:
#
# 1. Per-ticker failure memory (top100_store.top100_score_failures,
#    record_score_failure()/clear_score_failure()/score_failures_for_
#    model()): a ticker whose latest failure under the CURRENT rubric
#    is younger than TOP100_FAILURE_RETRY_HOURS is skipped by
#    _unscored_tickers() until that window passes; once its attempts
#    reach TOP100_FAILURE_MAX_ATTEMPTS it is skipped permanently for
#    this rubric (the row shows "scoring failed - will retry after the
#    next rubric change" on the AWAITING shelf instead of silently
#    retrying forever) - a rubric bump is a new PK row here (rubric_
#    version is part of the key, same convention as top100_scores), so
#    attempts naturally reset to 0 the moment RUBRIC_VERSION changes.
# 2. A hard daily spend cap (top100_store.top100_daily_submissions,
#    record_daily_submission()/get_daily_submission_state(), keyed by
#    UTC date): submit_nightly_batch() refuses beyond either
#    TOP100_MAX_SUBMISSIONS_PER_UTC_DAY batches or TOP100_MAX_ENTRANTS_
#    PER_UTC_DAY entrants for the day - refresh_all()'s force=True path
#    may bypass the BATCH-COUNT cap (an owner-initiated refresh is
#    allowed its own submission even if the automatic nightly job
#    already used its 2) but never the ENTRANT cap (240 = 2 x
#    MAX_NIGHTLY_SCORES - the actual spend ceiling this guard exists
#    to protect).
TOP100_FAILURE_RETRY_HOURS = 20  # audit fix B2 / Fable finding T11 (10 Oct 2026)
TOP100_FAILURE_MAX_ATTEMPTS = 3
TOP100_MAX_SUBMISSIONS_PER_UTC_DAY = 2
TOP100_MAX_ENTRANTS_PER_UTC_DAY = 2 * MAX_NIGHTLY_SCORES

# Degenerate-response guard (3 Oct 2026, owner-directed, live evidence:
# msgbatch_01Jbz1uEmi1zesnrEbVHtchE's t100-3/t100-17 - sentinel-filled
# templates, not real judgements, saved as NOT RATED). A degenerate
# item is never saved on its FIRST attempt (recorded as a "degenerate_
# response" failure instead, retried at the next batch like any other
# failure); TOP100_DEGENERATE_ACCEPT_ATTEMPTS (2) names the point at
# which _save_degenerate_as_not_rated() accepts it anyway rather than
# retrying forever - checked as "the STORED failure reason coming into
# this run was already degenerate_response" (poll_and_ingest_batch()'s
# own per-ticker branch), not a raw attempts-count compare, since
# `attempts` itself counts every failure reason, not this one
# specifically.
TOP100_DEGENERATE_ACCEPT_ATTEMPTS = 2

# A blank request is not a strike against its companies (5 Oct 2026,
# owner-directed, live evidence: about one request in three comes back
# wholly blank regardless of which companies are inside it - see
# _whole_response_is_degenerate()'s own docstring for the condition.
# Before this, a whole-blank request fed the SAME "degenerate_response"
# failure reason as a genuine per-item degenerate, so two unlucky blank
# requests could get a perfectly good, well-known company (CL, WDAY,
# PIC.AX on 5 Oct) accepted as NOT RATED by chance. "request_blank" is
# a separate failure reason that NEVER feeds TOP100_DEGENERATE_ACCEPT_
# ATTEMPTS's NOT-RATED path - see poll_and_ingest_batch()'s own branch
# order. It gets more retries than an ordinary failure (this constant,
# not TOP100_FAILURE_MAX_ATTEMPTS) because the fault is almost
# certainly the request, not the company, and a retry after one is
# sent solo (one company per request, see submit_nightly_batch()) to
# test that theory.
TOP100_REQUEST_BLANK_MAX_RETRIES = 5

# Rough pre-submission cost estimate ONLY (the real, billed cost is
# logged after ingest from poll_and_ingest_batch()'s own actual token
# counts - see estimate_batch_cost_usd()'s own docstring). ~4 chars/
# token is a standard English-text rule of thumb; the output-token
# figure is a conservative per-company average from this prompt's own
# shape (ten ~25-word justifications plus the synthesis fields) rather
# than a measured constant - this exists purely so the owner sees an
# order-of-magnitude cost BEFORE a batch goes out, not to be billing-
# accurate.
_CHARS_PER_TOKEN_ESTIMATE = 4
_ESTIMATED_OUTPUT_TOKENS_PER_ENTRANT = 1200


def _estimate_request_tokens(entrants):
    """Honest cost accounting (1 Oct 2026, owner-directed): previously
    summed only the system prompt + user message, silently treating
    the structured-output response SCHEMA (_response_schema(), itself
    roughly as large as the system prompt once every dimension's
    description text is serialized) as free - the other half of why
    the old pre-submission estimate undershot the real billed cost.
    Both are now counted, and _request_params() no longer marks the
    system block cacheable (see that function's own comment) - so
    every one of these tokens is billed as plain input, not a cache
    write/read, on the real request too; this estimate's own caller
    (submit_nightly_batch()) prices it at the plain input rate for
    exactly that reason, no CACHE_WRITE_MULTIPLIER needed here.

    v6 packed requests (1 Oct 2026, owner-directed): `entrants` is now
    one PACKED REQUEST's worth (up to TOP100_COMPANIES_PER_REQUEST
    rows), not one company - the system prompt and schema are counted
    ONCE for the whole group here, exactly as they are on the real
    request, which is the actual saving mechanism of the pack (see
    TOP100_COMPANIES_PER_REQUEST's own comment): submit_nightly_batch()
    calls this once per packed group and sums across groups, rather
    than once per company as it did pre-v6."""
    params = _request_params(entrants)
    system_text = params["system"][0]["text"]
    user_text = params["messages"][0]["content"]
    schema_text = json.dumps(params["output_config"]["format"]["schema"])
    return max(1, (len(system_text) + len(schema_text) + len(user_text)) // _CHARS_PER_TOKEN_ESTIMATE)


_SYSTEM_PROMPT = """You are screening publicly-listed companies for a factual, descriptive "Top 100" quality shortlist on an investing research site. You are given a short list of companies (ticker, name, sector). Score EACH ONE independently, purely on its own facts, on TEN qualitative dimensions, each as an integer from 1 to 5 - 5 is ALWAYS the good outcome for a long-term holder of the stock, 1 is ALWAYS the bad outcome, on every dimension, no exceptions. Your response format has NO null/blank values anywhere - every field below names the exact SENTINEL value that stands in for "no value" wherever one is needed.

For each dimension also give a ONE-LINE justification, AT MOST ABOUT 25 WORDS, naming the specific source period it is based on (e.g. "FY25 annual report", "Q2 2026 investor call", "the company's own FY24 10-K risk factors section") - or an empty string "" for source_period if the dimension's score is 0 (see the honesty rule).

HONESTY RULE, the single most important instruction in this prompt: output 0 for a dimension's score (not a number 1-5, and never a middle value like 3 to "play it safe") for ANY dimension you do not have confident, specific, public-record knowledge of for THIS company. 0 is not a real score - it is the sentinel meaning "cannot score honestly". Guessing a plausible-sounding score is worse than admitting you don't know - a 0 is the honest answer, a fabricated 3 is not. If three or more of your ten scores end up 0, that is expected and correct for a company with a thin public record - do not distort your other scores to avoid it. This applies especially to MANAGEMENT QUALITY (dimension 8 below): score it 0 freely whenever the people running the company aren't publicly well known - most companies have no public record of their management's integrity, candour or execution track record, and that is the honest, expected answer, not a failure. The `ticker` field is an EXACT echo of the ticker you were given for that company - copy it verbatim, never leave it empty and never apply the empty-string sentinel to it, including for a NOT RATED company.

DE-CIRCULARISATION PRINCIPLE - read this before scoring anything: this site separately computes a purely NUMERIC "Quality" factor straight from public financial-statement data (return on equity, net profit margin, return on invested capital, revenue growth, earnings growth, free cash flow sign, and the debt-to-equity ratio). Your job is to add judgment that numeric pipeline CANNOT see - never to restate what it already measures. Concretely, for five of the ten dimensions below:
  - Competitive position: do NOT score whether the company is currently profitable or how profitable it is (the numeric pipeline already has that) - score only the DURABILITY of its edge relative to named peers.
  - Pricing power & cost pass-through: do NOT score today's margin level (already measured) - score the forward-looking ability to raise prices or pass through cost increases without losing volume.
  - Balance sheet & fixed charges: do NOT score the raw debt-to-equity ratio alone (already measured) - score net debt/EBITDA, interest coverage, the maturity wall, and fixed operating-cost rigidity, none of which the numeric pipeline sees.
  - Capital allocation: do NOT score the company's current return-on-invested-capital LEVEL (already measured) - score the quality of its INCREMENTAL capital-deployment decisions: recent M&A returns, and buybacks versus stock-based-compensation dilution.
  - Reinvestment runway: do NOT score the recent growth RATE (already measured) - score how much runway remains for capital to keep compounding at high returns going FORWARD.
The other five dimensions (AI exposure, regulatory & legal, customer concentration, accounting quality, management quality) aren't touched by the numeric pipeline at all - score those fully on their own terms.

THE TEN DIMENSIONS AND THEIR ANCHORS (1 = worst for a holder, 5 = best for a holder):

1. AI EXPOSURE - substitution risk vs strengthening.
   5: immune to AI disruption, or a clear beneficiary - AI increases demand for what it sells, or the company's own use of AI is a structural cost or product advantage.
   1: the core product or service is directly substitutable by an AI tool at a fraction of the cost.

2. COMPETITIVE POSITION - advantage versus 2-3 NAMED direct competitors: the profitability GAP and its DURABILITY (see the de-circularisation principle above - never re-score absolute profitability itself).
   5: structurally more profitable than its named peers for a durable reason (network effects, high switching costs, a regulatory licence, genuine brand/scale pricing power) with clear multi-year evidence it has persisted.
   1: undifferentiated among stronger rivals - no discernible edge, competing purely on price.
   REQUIRED justification format: "vs {named peers}: {comparison}, {durability reason}".

3. REGULATORY & LEGAL - regulation AND litigation exposure together.
   5: regulation is a tailwind that compels purchase of the company's product, or forms a protective moat around it.
   1: an existential political or procurement risk, or a major litigation overhang - a plausible single regulatory/policy change or court outcome could eliminate a large share of revenue.

4. CUSTOMER CONCENTRATION.
   5: thousands of small, individually-replaceable customers; no single customer is material to revenue.
   1: one customer is more than roughly 30% of revenue, or a small handful of customers collectively dominate it.

5. PRICING POWER & COST PASS-THROUGH (absorbs inflation exposure - see the de-circularisation principle above, never re-score today's margin level).
   5: has repeatedly raised prices above inflation without losing meaningful volume, and can pass through cost increases (including inflationary ones) quickly.
   1: a pure price-taker in a commoditised market with no pass-through mechanism - margins erode directly as costs or inflation rise.

6. ACCOUNTING QUALITY (capitalisation rate + cash conversion).
   5: free cash flow conversion of roughly 80-120% of net income, with minimal capitalisation of what are effectively normal operating costs (e.g. R&D, software development) onto the balance sheet.
   1: aggressive capitalisation of operating-like costs materially inflates reported free cash flow; cash conversion sits far below net income.

7. BALANCE SHEET & FIXED CHARGES - financial AND operating rigidity together (see the de-circularisation principle above, never re-score the raw debt-to-equity ratio alone).
   5: net cash or low net debt/EBITDA, high interest coverage, no concentrated near-term refinancing wall, and a flexible (largely variable) cost structure that can flex down in a downturn.
   1: high leverage, thin interest coverage, a concentrated debt maturity wall in the next 1-2 years, and/or a heavy fixed-cost base that cannot flex down when revenue falls.

8. MANAGEMENT QUALITY - the integrity, candour and execution record of the PEOPLE running the company, distinct from the outcome of any one deal. Score 0 freely where the record isn't publicly known (see the honesty rule above) - most companies have no such record.
   5: a long public record of doing what they said they would do - candid in setbacks, disciplined in guidance, no credibility problems.
   1: a credibility problem - a pattern of over-promising, evasive communication, or conduct that has damaged investor trust.

9. CAPITAL ALLOCATION - incremental ROIC on recent major deployments; buybacks vs SBC dilution (see the de-circularisation principle above, never re-score the company's current ROIC level).
   5: a disciplined, accretive incremental-ROIC record on recent major deployments (M&A, capex); buybacks genuinely reduce the share count net of stock-based-compensation dilution; no pattern of value-destroying write-downs.
   1: a pattern of value-destroying acquisitions or repeated impairments, or buybacks that merely offset SBC dilution without shrinking the real share count.

10. REINVESTMENT RUNWAY - can incremental capital still deploy at current returns (see the de-circularisation principle above, never re-score the recent growth rate).
    5: a long runway of high-return reinvestment opportunities still ahead (an expanding or under-penetrated market) at returns well above the cost of capital.
    1: a mature, saturated market with few remaining high-return reinvestment options - excess cash is likely to be misallocated, or simply returned because there is nowhere better to put it.

INVERSION SYNTHESIS - after scoring all ten dimensions, write ONE sentence naming the single most plausible scenario that could seriously damage this company, plus a severity from 1 (minor) to 5 (plausibly breaks the company). This is a separate analytical synthesis, not a dimension score - it has ZERO effect on any of the ten scores above, on this company's ranking, or on its Top-20 eligibility. If three or more of your ten dimension scores are 0 (this company will be marked NOT RATED), output the sentinel values instead - an empty string "" for the inversion scenario and 0 for its severity - do not invent a damaging scenario for a company you don't know well enough to score in the first place.

CURRENT HEADWIND - a separate field from the inversion above, and easy to confuse with it, so read this carefully: the inversion is HYPOTHETICAL (the worst plausible future scenario); the headwind is ACTUAL and PRESENT (why the market is discounting this company right now, as of your knowledge). In at most 40 words, state the actual, present reason the market is discounting this company - the standing headwind (demand, margins, competition, regulation, sentiment), as of your knowledge. This is what IS weighing on the stock, distinct from the inversion's hypothetical worst case. Base this on the Recent news block below this company's own entry where it explains the share price fall; cite the specific event (e.g. downgrade, contract loss, guidance cut). If the news doesn't explain it and you don't know, output an empty string "" - never invent one. Same honesty rule as everywhere else in this prompt: a company you don't know a specific, current headwind for gets the empty-string sentinel, not a guessed one. NOT RATED companies (three or more null dimensions) get the empty-string sentinel here too, same as the inversion fields. The Recent news block is context ONLY for this field - it must never change any of the ten dimension scores above or any other field's own rules.

MARKET STRUCTURE (RUBRIC_VERSION v4) - classify the competitive structure of this company's PRIMARY PROFIT POOL: the specific market segment that actually generates the bulk of its profit, NOT the broadest possible industry definition (e.g. a payments network's primary profit pool is card-network processing, not "financial services" broadly). Output exactly one of "monopoly", "duopoly", "oligopoly", "competitive". If you don't have confident, specific knowledge of the competitive landscape, output the sentinel empty string "" - never guess a label you can't justify. Then, in at most 25 words, name the actual competitors/players that justify the label (empty string "" if you declined the label itself).

ONE-FOOT HURDLE (RUBRIC_VERSION v4) - Buffett's "one-foot bar" test: would a well-informed investor consider this an EASY, OBVIOUS investment decision that requires no heroic assumptions about the future? Output exactly "yes" only if the case is genuinely easy and obvious; "no" if the thesis depends on hard-to-predict outcomes, however attractively priced the stock may be. If you don't have enough confident knowledge of the company to judge, output the sentinel empty string "" - never guess. Then, in at most 25 words, explain the verdict (empty string "" if you declined the verdict itself).

MUNGER-QUALITY BUSINESS (RUBRIC_VERSION v5) - would Charlie Munger classify this as a great business worth owning for decades at a fair price, judged on the BUSINESS, not today's price: (1) simple enough to understand and predict, (2) a durable competitive advantage that widens rather than erodes, (3) high returns on capital with room to reinvest at similar returns, (4) able, honest management that thinks like owners, (5) no need for heroic assumptions. Output exactly "yes" only if all five hold clearly; "no" if any one clearly fails; the sentinel empty string "" if you cannot judge - never guess. This is distinct from the one-foot hurdle above, which asks whether the investment DECISION at today's price is easy - a Munger-quality business can fail the one-foot hurdle on price, and a cheap stock can pass the hurdle without being Munger-quality. Then, in at most 25 words, name which of the five criteria decided the verdict (empty string "" if you declined the verdict itself).

BIG WAVE TO RIDE (RUBRIC_VERSION v5) - Munger's "big wave to ride": is there a SECULAR, multi-year trend in the company's primary market that carries the business regardless of its own execution? Output exactly "tailwind" for a structural trend (penetration still early, a demographic or regulatory shift, technology adoption) that should keep growing the market for 5+ years; "headwind" when the market or channel is structurally shrinking or being rerouted (substitution, disintermediation, regulation) - not a cyclical dip; "flat" for a mature, stable market with neither. Judge the market, not the company's share of it - a share gainer in a shrinking market is "headwind". The sentinel empty string "" if you cannot judge - never guess. Then, in at most 25 words, name the specific trend, or its absence (empty string "" if you declined the verdict itself)."""


# TASK 66 (Director-directed, owner-approved, 16 Nov 2026,
# instruction_current_headwind_news.md): "Current headwind" uses recent
# news. PROBLEM: the batch scoring prompt built by _user_prompt() below
# gave the model NO news/web context at all - current_headwind's own
# honesty rule correctly returns "" whenever the model has no confident
# knowledge of a specific present-day reason for a fall, and a recent,
# sharp fall (OCL.AX: -69% from its Aug 2025 peak, the fall itself
# happening ~Aug 2026 - after this model's training knowledge for a
# small/mid cap) is exactly the case that rule was designed to decline
# honestly rather than guess at. FIX: fetch each company's own recent
# headlines (reusing portfolio_news_engine.analyze_holding_news() - the
# SAME News Intelligence feeds/cache the Deep Dive News tab's own
# compounder_ui._news_tab_fetch() already reads, called directly here
# rather than through that function's @st.cache_data wrapper, which
# needs a Streamlit script-run context this batch-submission code never
# has - no new provider) and hand the model a short "Recent news" block
# per company, used ONLY to ground current_headwind - see _SYSTEM_
# PROMPT's own CURRENT HEADWIND paragraph for the exact added
# instruction. Every other field, every other dimension's rules, and
# the de-circularisation principle are completely untouched by this.
_HEADWIND_NEWS_WINDOW_DAYS = 90
_HEADWIND_NEWS_MAX_HEADLINES = 15
# ~600 added tokens/company (the task's own cap) - enforced in
# _format_news_block() below by DROPPING the oldest (last, since
# headlines arrive newest-first) headlines once the budget's spent,
# never by truncating a kept headline's own text mid-sentence.
_HEADWIND_NEWS_MAX_TOKENS_PER_COMPANY = 600


def _fetch_recent_news_for_entrant(ticker, name=None, now=None):
    """Up to _HEADWIND_NEWS_MAX_HEADLINES headlines for `ticker`, newest
    first, restricted to headlines portfolio_news_engine.analyze_
    holding_news() judged RELEVANT to this company and dated within the
    last _HEADWIND_NEWS_WINDOW_DAYS days - same relevance classifier,
    same shared SQLite fetch+cache (REFETCH_STALE_HOURS=6, keyed on
    ticker alone, so a ticker already fetched today via the News tab or
    Portfolio Health for ANY user is a cache hit here too) the Deep
    Dive News tab reads, just called directly (no Streamlit cache
    layer, no Streamlit context required - this runs from the nightly
    scheduler, never from a page render).

    Returns [{"date" (a naive datetime or None), "title", "publisher"},
    ...]. Never raises - any failure (missing dependency, feed error,
    bad data) returns [], which _format_news_block() below renders as
    the honest "Recent news: none found" line (fix #5) rather than
    breaking a night's submission over one ticker's news fetch."""
    try:
        import portfolio_news_engine
    except Exception:
        return []
    now = now or datetime.utcnow()
    buy_date = (now - timedelta(days=_HEADWIND_NEWS_WINDOW_DAYS + 3)).strftime("%Y-%m-%d")
    try:
        result = portfolio_news_engine.analyze_holding_news(
            ticker, name=name, buy_date=buy_date, now=now,
        )
    except Exception:
        return []
    events = (result or {}).get("timeline") or []
    cutoff = now - timedelta(days=_HEADWIND_NEWS_WINDOW_DAYS)
    out = []
    for e in events:
        if not e.get("relevant"):
            continue
        d = e.get("date")
        if d is not None and d < cutoff:
            continue
        out.append({
            "date": d, "title": (e.get("title") or "").strip(),
            "publisher": e.get("publisher") or e.get("source") or "",
        })
    out.sort(key=lambda e: e["date"] or datetime.min, reverse=True)
    return out[:_HEADWIND_NEWS_MAX_HEADLINES]


def _format_news_block(headlines):
    """Formats up to _HEADWIND_NEWS_MAX_HEADLINES headlines (as
    _fetch_recent_news_for_entrant() returns them) into the "Recent
    news" text appended under one company's own entry in the user
    prompt - date + source + title only, no article bodies, no
    internal severity label (an implementation detail the model
    doesn't need). Caps the block at _HEADWIND_NEWS_MAX_TOKENS_PER_
    COMPANY estimated tokens (the same chars/_CHARS_PER_TOKEN_ESTIMATE
    rule _estimate_request_tokens() uses elsewhere in this module) by
    dropping the OLDEST remaining headlines first (headlines arrive
    newest-first, so this keeps the most current ones) - a kept
    headline's own text is never truncated mid-sentence, since a cut
    title could reverse its meaning. Returns the literal "Recent news:
    none found" (fix #5 of the task) when `headlines` is empty - the
    honest, explicit case current_headwind's own prompt instruction
    below treats identically to "news exists but doesn't explain the
    fall"."""
    if not headlines:
        return "  Recent news: none found"
    header = f"  Recent news (last {_HEADWIND_NEWS_WINDOW_DAYS} days):"
    lines = [header]
    budget_chars = _HEADWIND_NEWS_MAX_TOKENS_PER_COMPANY * _CHARS_PER_TOKEN_ESTIMATE
    used_chars = len(header)
    for h in headlines:
        date_label = h["date"].strftime("%Y-%m-%d") if h.get("date") else "undated"
        publisher = h.get("publisher") or "unknown source"
        title = h.get("title") or ""
        line = f"  - {date_label} ({publisher}): {title}"
        if len(lines) > 1 and used_chars + len(line) + 1 > budget_chars:
            break
        lines.append(line)
        used_chars += len(line) + 1
    return "\n".join(lines)


def _news_fields_for_entrant(ticker, company_name=None, now=None):
    """One call doing every part of the news-context lookup for one
    entrant - the formatted "Recent news" block text to splice into its
    own entry in the user prompt, whether any news was actually found
    (the `headwind_news` flag persisted on its score row - see
    top100_store.save_score()'s own docstring for why this is a plain
    per-row flag rather than a RUBRIC_VERSION bump), and how many
    headlines made it into the block (submit_nightly_batch()'s own
    per-batch news/cost log line - fix #6 of the task). Both call sites
    that build an entrant for _request_params() (submit_nightly_
    batch()'s packing loop, run_single_test_call()) call this once per
    entrant and reuse all three, rather than re-deriving any of them.

    Returns (news_block, headwind_news, headline_count)."""
    headlines = _fetch_recent_news_for_entrant(ticker, name=company_name, now=now)
    return _format_news_block(headlines), bool(headlines), len(headlines)


def _user_prompt(entrants):
    """v6 packed requests (1 Oct 2026, owner-directed): one user message
    listing every entrant in this request (up to TOP100_COMPANIES_PER_
    REQUEST, usually fewer for the night's last, partial group) by
    ticker/company name/sector, instead of the old one-company-per-
    message form. `entrants`: [{"ticker", "company_name", "sector",
    "news_block"}, ...] - run_single_test_call() passes a single-item
    list so the one request/response/parse path is shared by every
    caller, batched or not.

    TASK 66 (16 Nov 2026): `news_block` is the already-formatted
    "Recent news" text for this entrant (see _news_fields_for_entrant()
    above) - fetched ONCE by the caller (so the same text that was
    counted toward the pre-submission cost estimate is exactly what's
    sent, and so the caller can also record whether news was found for
    the headwind_news flag) rather than fetched here. Missing entirely
    (a caller that hasn't been updated) reads as "Recent news: none
    found", same as a real empty result - this function never fetches
    news itself."""
    lines = [
        f"Score EACH of the following {len(entrants)} companies "
        "independently - judge each purely on its own facts, never let "
        "one company's score or justification influence another's. For "
        "every company, give all ten dimension scores, the one-sentence "
        "inversion synthesis (scenario + severity), the current headwind "
        "(at most 40 words, or an empty string), the market structure of "
        "its primary profit pool (plus a short comment naming the "
        "competitors that justify it), the one-foot-hurdle verdict (plus "
        "a short comment explaining it), the Munger-quality verdict "
        "(plus a short comment naming the deciding criterion), and the "
        "big-wave-to-ride verdict (plus a short comment naming the trend "
        "or its absence). Echo each company's own ticker back in your "
        "response so results can be matched regardless of order. Each "
        "company's own \"Recent news\" block (TASK 66, 16 Nov 2026) is "
        "context ONLY for the current_headwind field below - it never "
        "changes any of the ten dimension scores or any other field's "
        "own rules.\n",
    ]
    for e in entrants:
        ticker = e["ticker"]
        name = e.get("company_name") or ticker
        sector = (e.get("sector") or "").strip() or "unknown sector"
        lines.append(f"- {ticker}: {name} ({sector})")
        lines.append(e.get("news_block") or "  Recent news: none found")
    return "\n".join(lines)


def _dimension_schema():
    # v3 (25 Sep 2026, owner-reported, root cause confirmed from
    # production logs): every batch request was STILL rejected after
    # the v2 fix, now with "Schemas contains too many parameters with
    # union types (22 parameters with type arrays or anyOf)...limit:
    # 16" - Claude's structured-outputs schema caps how many
    # properties across the WHOLE schema may use a union type (type as
    # an array, or anyOf/oneOf), and v2's ten {"score","source_period"}
    # nullable pairs plus the two top-level inversion fields added up
    # to exactly 22 (10*2 + 2). Every field is now a PLAIN type with a
    # SENTINEL standing in for "no value" instead of a nullable type:
    # score 0 = "cannot score honestly" (the honesty rule's own null
    # case - real scores are always 1-5), source_period "" = no
    # specific source cited. Both sentinels are mapped back to Python
    # None in _parse_response_json() below, so every consumer
    # downstream of that function (composite_score(), the >=3-nulls
    # NOT RATED rule, the page's own rendering) sees exactly the same
    # values it always did - only the WIRE shape changed, never the
    # meaning. _SYSTEM_PROMPT's own honesty-rule wording is updated to
    # name these sentinels explicitly (below).
    return {
        "type": "object",
        "properties": {
            "score": {"type": "integer",
                      "description": "Integer 1-5 (5=best for a holder, 1=worst), or 0 if not confidently known - see the honesty rule. 0 is NOT a real score; it means \"cannot score honestly\"."},
            "justification": {"type": "string"},
            "source_period": {"type": "string",
                               "description": "The specific source period this score is based on (e.g. \"FY25 annual report\"), or an empty string \"\" if score is 0 (no source applies to a score you didn't give)."},
        },
        "required": ["score", "justification", "source_period"],
        "additionalProperties": False,
    }


def _company_item_schema(schema_mode="legacy"):
    """v2: the ten dimension objects plus the inversion synthesis pair
    (inversion_scenario/inversion_severity) at the top level - no more
    "summary" (v1's "strongest dimension + what to check" note), since
    the page now shows the inversion line in its place (Commit 2's own
    "replacing the what to check note" instruction) and all ten
    justifications directly (the tap-expand detail), leaving no reader
    of the response who still needs a separate summary field.

    COMMIT 4 of instruction_top200_unrated_and_blank_replies_combined.md
    (5 Oct 2026, Director-directed, switch TOP200_SCHEMA_MODE, unset by
    default = "legacy"): when schema_mode == "ticker_first", "ticker"'s
    own entry in the `properties` dict below moves to FIRST (inserted
    before the DIMENSION_KEYS loop instead of after it) - this is the
    ONLY difference the two modes produce anywhere in this schema.
    `required`'s own list order is untouched in both modes (it already
    puts "ticker" first, see the return below) - only the `properties`
    dict's own key order, and therefore its JSON serialization order,
    moves. No field's type/description/content changes in either mode.

    v3 (25 Sep 2026): see _dimension_schema()'s own comment - every
    property here is a plain type with a sentinel, zero union types
    anywhere in this schema (the whole point of this rewrite).

    RUBRIC_VERSION v3 (25 Sep 2026, owner-approved mock, "headwind_
    and_currency_risk_mock.html"): added current_headwind, a PLAIN
    string (no union type, no minLength/maxLength - both unsupported
    by structured outputs, same constraint every other field here
    already respects) with the SAME "" -> null sentinel convention as
    inversion_scenario just above - "no clearly identifiable headwind"
    is a permitted, honest answer, never guessed.

    RUBRIC_VERSION v4 (26 Sep 2026, owner-approved mock, "top100_v4_
    market_structure_onefoot_mock.html"): added market_structure/
    market_structure_comment and one_foot_hurdle/one_foot_comment -
    four more PLAIN strings, same "" -> None sentinel convention, same
    zero-union-type/zero-min-max discipline. market_structure and
    one_foot_hurdle each have a small fixed vocabulary of allowed
    values ("monopoly"/"duopoly"/"oligopoly"/"competitive" and
    "yes"/"no" respectively) but are declared as plain "string" here,
    NOT as an enum-constrained/union type - structured outputs doesn't
    support enum validation any more than it supports min/max (same
    constraint that forced the sentinel rewrite in the first place);
    the allowed-value check is enforced server-side in
    _parse_response_json() below instead, exactly like every other
    range/vocabulary constraint in this schema.

    RUBRIC_VERSION v5 (30 Sep 2026, owner-approved mock, "mock_top100_
    v5_munger_line.html"): added munger_quality/munger_comment and
    big_wave/big_wave_comment - four more PLAIN strings, same ""->None
    sentinel convention, same zero-union-type/zero-min-max discipline,
    same small-fixed-vocabulary-enforced-server-side pattern as market_
    structure/one_foot_hurdle just above ("yes"/"no" and "tailwind"/
    "flat"/"headwind" respectively).

    RUBRIC_VERSION v6 (1 Oct 2026, owner-directed, packed requests):
    this is now the PER-COMPANY ITEM schema - _response_schema() below
    wraps an array of these inside a top-level {"companies": [...]}
    object, so up to TOP100_COMPANIES_PER_REQUEST of them travel in one
    request/response. The only field added here for that purpose is
    "ticker" (a plain string, required) so poll_and_ingest_batch() can
    match each item back to the entrant it answers for regardless of
    the order the model returns them in. Every dimension/field below
    this point is otherwise byte-for-byte identical to v5 - diffed by
    hand against the v5 schema as part of this bump, zero wording
    changes."""
    _ticker_prop = {
        "type": "string",
        "description": "The exact ticker of the company this item answers for, copied verbatim from the list in the user message - used to match this result back to its entrant regardless of response order.",
    }
    props = {}
    if schema_mode == "ticker_first":
        props["ticker"] = _ticker_prop
    for key in DIMENSION_KEYS:
        props[key] = _dimension_schema()
    if schema_mode != "ticker_first":
        props["ticker"] = _ticker_prop
    props["inversion_scenario"] = {
        "type": "string",
        "description": "One-sentence inversion scenario, or an empty string \"\" if this company is NOT RATED (see the honesty rule) - never invent a scenario for a company you don't know well enough to score.",
    }
    props["inversion_severity"] = {
        "type": "integer",
        "description": "Severity 1 (minor) to 5 (plausibly breaks the company), or 0 if this company is NOT RATED. 0 is NOT a real severity.",
    }
    props["current_headwind"] = {
        "type": "string",
        "description": "At most 40 words: the actual, present reason the market is discounting this company - distinct from the hypothetical inversion scenario above. An empty string \"\" if no clearly identifiable headwind exists, or if this company is NOT RATED - never invent one.",
    }
    props["market_structure"] = {
        "type": "string",
        "description": "The competitive structure of this company's PRIMARY profit pool - exactly one of \"monopoly\", \"duopoly\", \"oligopoly\", \"competitive\", or an empty string \"\" if you don't have confident, specific knowledge of the competitive landscape. Never guess a label you can't justify.",
    }
    props["market_structure_comment"] = {
        "type": "string",
        "description": "At most 25 words naming the actual competitors/players that justify the market_structure label above. An empty string \"\" if market_structure is \"\".",
    }
    props["one_foot_hurdle"] = {
        "type": "string",
        "description": "Buffett's one-foot-bar test - exactly \"yes\" only if this is an easy, obvious investment decision requiring no heroic assumptions about the future; \"no\" if the thesis depends on hard-to-predict outcomes, however attractive the price. An empty string \"\" if you don't have enough confident knowledge to judge - never guess.",
    }
    props["one_foot_comment"] = {
        "type": "string",
        "description": "At most 25 words explaining the one_foot_hurdle verdict above. An empty string \"\" if one_foot_hurdle is \"\".",
    }
    props["munger_quality"] = {
        "type": "string",
        "description": "Would Charlie Munger classify this as a great business worth owning for decades at a fair price, judged on the BUSINESS, not today's price - simple to understand, a durable widening advantage, high returns on capital with reinvestment room, able and honest owner-minded management, no heroic assumptions needed. Exactly \"yes\" only if all five hold clearly; \"no\" if any one clearly fails; an empty string \"\" if you cannot judge - never guess. Distinct from one_foot_hurdle, which is about the DECISION at today's price, not the business itself.",
    }
    props["munger_comment"] = {
        "type": "string",
        "description": "At most 25 words naming which of the five criteria decided the munger_quality verdict above. An empty string \"\" if munger_quality is \"\".",
    }
    props["big_wave"] = {
        "type": "string",
        "description": "Munger's 'big wave to ride' - is there a SECULAR, multi-year trend in the company's primary market that carries the business regardless of its own execution? Exactly \"tailwind\" for a structural trend still early enough to keep growing the market for 5+ years; \"headwind\" when the market or channel is structurally shrinking or being rerouted, not a cyclical dip; \"flat\" for a mature, stable market with neither. Judge the market, not the company's share of it. An empty string \"\" if you cannot judge - never guess.",
    }
    props["big_wave_comment"] = {
        "type": "string",
        "description": "At most 25 words naming the specific trend behind the big_wave verdict above, or its absence. An empty string \"\" if big_wave is \"\".",
    }
    return {
        "type": "object",
        "properties": props,
        "required": ["ticker"] + DIMENSION_KEYS + [
            "inversion_scenario", "inversion_severity", "current_headwind",
            "market_structure", "market_structure_comment",
            "one_foot_hurdle", "one_foot_comment",
            "munger_quality", "munger_comment",
            "big_wave", "big_wave_comment",
        ],
        "additionalProperties": False,
    }


def _response_schema(schema_mode="legacy"):
    """v6 packed requests (1 Oct 2026, owner-directed): the top-level
    wrapper - a single "companies" array holding one _company_item_
    schema() per entrant in this request. An array-of-objects wrapper
    is NOT a union type (confirmed against the task's own schema dry-
    check rule) - it carries zero union types and no min/max/minLength/
    maxLength/minItems/maxItems anywhere, same zero-union-type/zero-
    min-max discipline the per-item schema itself has kept since v3
    (see _company_item_schema()'s own docstring, formerly this
    function's own docstring before the v6 wrap).

    `schema_mode` (COMMIT 4, 5 Oct 2026) is passed straight through to
    _company_item_schema() - see its own docstring for the only thing
    it changes."""
    return {
        "type": "object",
        "properties": {
            "companies": {
                "type": "array",
                "items": _company_item_schema(schema_mode=schema_mode),
            },
        },
        "required": ["companies"],
        "additionalProperties": False,
    }


def _request_params(entrants, schema_mode="legacy"):
    """The exact MessageCreateParamsNonStreaming-shaped dict for one
    REQUEST - `entrants`: [{"ticker", "company_name", "sector"}, ...],
    up to TOP100_COMPANIES_PER_REQUEST of them (run_single_test_call()
    passes a single-item list) - shared by submit_nightly_batch()
    (wrapped in a Batches Request, one per packed group) and run_
    single_test_call() (sent directly, for the task's own one real API
    test call).

    `schema_mode` (COMMIT 4 of instruction_top200_unrated_and_blank_
    replies_combined.md, 5 Oct 2026) is passed straight through to
    _response_schema() - "legacy" (the default) reproduces today's
    exact request byte-for-byte; "ticker_first" changes only where
    "ticker" sits in the per-company properties object.

    v6 packed requests (1 Oct 2026, owner-directed): max_tokens now
    scales with len(entrants) - 4000 tokens per company (the same per-
    company budget this constant has had since 25 Sep 2026, see its
    own comment below) times however many companies THIS request
    actually carries, so a full TOP100_COMPANIES_PER_REQUEST-sized
    request gets 4000*5=20000 and the night's final, smaller group
    gets proportionally less, never a wasted full-size budget. Well
    under Claude Opus 5.5's own 128k-token standard max-output ceiling
    (platform.claude.com/docs/en/models/opus-5-5/overview, checked 1
    Oct 2026) - no output-300k-2026-03-24 beta header needed.

    Honest cost accounting (1 Oct 2026, owner-directed): the system
    block's own "cache_control": {"type": "ephemeral"} is REMOVED here.
    Verified against the Anthropic Console for 30 Sep 2026: 1,511,091
    total tokens / $4.66 billed, versus 269k tokens / $2.47 this
    module's own (pre-fix) ingest log showed for that day's two
    batches - the gap is the ~10k-token system+schema prefix, sent
    with every one of the 108 requests, counted as a cache WRITE
    (1.25x input) on nearly all of them: the Batches API runs every
    request in PARALLEL, so one request's cache write is rarely still
    warm by the time a sibling request needs to read it - a cache hit
    would need the opposite, sequential execution, to be the common
    case. No usage/cache-hit-ratio history is persisted anywhere in
    this codebase (top100_scores stores the prompt/response TEXT, never
    the usage object - see top100_store.save_score()'s own docstring),
    so there is no evidence this ever paid for itself; dropped rather
    than kept on an unverified hope of a hit. If a future measurement
    (via top100_store.ingest_cost_last_n_days()'s own cache-write/
    cache-read breakdown, now recorded going forward) ever shows reads
    outweighing writes, this is the one line to restore."""
    return {
        "model": MODEL_TOP100,
        # SMALL FIX (25 Sep 2026, owner-reported): was 2000 - 19/100
        # batch results failed with JSON parse errors ("Unterminated
        # string" around char 2500-3400), i.e. the response was cut off
        # by max_tokens mid-object before the JSON could close. Ten
        # dimensions' worth of {score, justification, source_period}
        # plus the two inversion fields, all inside one structured-
        # outputs JSON object, doesn't reliably fit in 2000 output
        # tokens - raised to 4000 (2x) to comfortably fit all ten
        # justifications + the inversion synthesis even before
        # _SYSTEM_PROMPT's own new ~25-word-per-justification cap
        # (added the same day) further reduces the typical case. v6
        # packed requests (1 Oct 2026): now 4000 PER ENTRANT in this
        # request (see this function's own docstring).
        "max_tokens": 4000 * len(entrants),
        "system": [{"type": "text", "text": _SYSTEM_PROMPT}],
        "messages": [{"role": "user", "content": _user_prompt(entrants)}],
        "output_config": {"format": {"type": "json_schema", "schema": _response_schema(schema_mode=schema_mode)}},
    }


def current_quarter(today=None):
    """"2026Q3"-style calendar-quarter label.

    Results-driven Top 100 refresh (27 Sep 2026, owner-directed): this is
    NO LONGER the score cache/cadence key - see _unscored_tickers()/
    _score_key_for_entrant()'s own docstrings for the key that replaced
    it ("RP<date>"/"D<date>", results-event-driven, not calendar-driven).
    Nothing in the scoring-decision path or the render path calls this
    any more. Kept only as a plain label generator - existing fixtures
    that seed a literal "2026Q3"-style legacy row still use it for
    exactly that, and every pre-27-Sep-2026 row in top100_scores really
    does carry one of these as its (now-frozen, never-recomputed) key."""
    d = today or datetime.now(timezone.utc).date()
    return f"{d.year}Q{(d.month - 1) // 3 + 1}"


_ALLOWED_MARKET_STRUCTURES = ("monopoly", "duopoly", "oligopoly", "competitive")
_ALLOWED_ONE_FOOT_HURDLE = ("yes", "no")
_ALLOWED_MUNGER_QUALITY = ("yes", "no")
_ALLOWED_BIG_WAVE = ("tailwind", "flat", "headwind")
# Safety net only - the prompt's own target is ~25 words per comment;
# this just bounds the worst case (a model ignoring that guidance)
# rather than enforcing the target itself.
_COMMENT_MAX_WORDS = 40


def _truncate_words(text, max_words=_COMMENT_MAX_WORDS):
    """Hard word-count truncation - never raises, never fails a result
    over an overlong comment (task's own explicit rule). "" / None
    pass through unchanged."""
    if not text:
        return text
    words = text.split()
    if len(words) <= max_words:
        return text
    return " ".join(words[:max_words])


def _parse_one_company(data):
    """Parses one company's own ALREADY-EXTRACTED item dict (one entry
    of the packed response's "companies" array) into (dims_dict,
    not_rated, inversion_scenario, inversion_severity, current_
    headwind, market_structure, market_structure_comment, one_foot_
    hurdle, one_foot_comment, munger_quality, munger_comment, big_wave,
    big_wave_comment). `dims_dict`: {key: {"score", "justification",
    "source_period"}, ...} for all ten keys. Raises ValueError on a
    missing dimension - the caller (_parse_response_json below) treats
    that as THIS ITEM's own failure only, never the other items in the
    same packed response.

    v6 packed requests (1 Oct 2026, owner-directed): this is the exact
    per-company parsing body RUBRIC_VERSION v2-v5 already had, moved
    unchanged into its own function so _parse_response_json() below
    can apply it to each item of the packed "companies" array
    independently - one malformed company must never cost the other
    (up to) TOP100_COMPANIES_PER_REQUEST-1 companies in the same
    request their own, perfectly good results. The ticker-matching
    itself (reading/validating each item's own "ticker" field) lives
    in _parse_response_json(), not here - this function only ever sees
    the dimension/synthesis fields of one already-identified item.

    munger_quality/big_wave (RUBRIC_VERSION v5, 30 Sep 2026, owner-
    approved mock): same belt-and-braces vocabulary enforcement, same
    label-decided-comment-nulled rule, and same hard-truncation via
    _truncate_words() as market_structure/one_foot_hurdle just below -
    copied exactly, not reinvented. Like those two, neither is a NOT-
    RATED-forced-null field (this box is never rendered for a NOT RATED
    company in the first place, so there is nothing for a stray value
    to leak into) and neither ever reaches composite_score() or any
    sort/selection path - display-only, same status as every other
    synthesis field this function returns.

    munger_quality/big_wave (RUBRIC_VERSION v5, 30 Sep 2026, owner-
    approved mock): same belt-and-braces vocabulary enforcement, same
    label-decided-comment-nulled rule, and same hard-truncation via
    _truncate_words() as market_structure/one_foot_hurdle just below -
    copied exactly, not reinvented. Like those two, neither is a NOT-
    RATED-forced-null field (this box is never rendered for a NOT RATED
    company in the first place, so there is nothing for a stray value
    to leak into) and neither ever reaches composite_score() or any
    sort/selection path - display-only, same status as every other
    synthesis field this function returns.

    market_structure/one_foot_hurdle (RUBRIC_VERSION v4, 26 Sep 2026,
    owner-approved mock): each has a small fixed vocabulary the wire
    schema can't itself enforce (structured outputs supports neither
    enums nor min/max - see _company_item_schema()'s own comment), so it's
    enforced HERE, server-side, the same belt-and-braces spot every
    other range/vocabulary rule in this function already lives: a
    value outside the allowed set is treated as a decline (None), same
    as the model outputting the "" sentinel itself. The matching
    comment is forced to None whenever its own label is None too, even
    if the model didn't null it - a comment justifying a label that
    was just discarded as invalid would be an orphaned artefact, not a
    real answer, so it never survives to be stored or shown. Neither
    field is a NOT-RATED-forced-null like inversion_scenario/
    current_headwind below - unlike those, this never reaches the page
    for a NOT RATED company anyway (top100_render._render_row() is
    never called for one; NOT RATED companies render from the bottom
    shelf, which never shows this box), so there is nothing for a
    stray value to leak into. Comments are also hard-truncated
    (_truncate_words()) as the task's own safety net against an
    overlong response - never a failure, just a trim.

    current_headwind (RUBRIC_VERSION v3, 25 Sep 2026, owner-approved
    mock): the model's one-line, present-tense "why is the market
    discounting this company right now" answer - same "" -> None
    sentinel mapping and same NOT-RATED force-null belt-and-braces
    layer as inversion_scenario/inversion_severity below, added in the
    SAME spot for the SAME reason (never trust the model alone to null
    it for a NOT RATED company).

    Belt-and-braces honesty enforcement (task's own explicit rule,
    "NOT-RATED rows: no inversion line, nothing invented"): a NOT
    RATED result has its inversion fields forced to None here,
    server-side, regardless of what the model actually returned - the
    _SYSTEM_PROMPT already instructs the model to null them itself for
    a NOT RATED company, but this is the second, code-enforced layer
    that can't be defeated by the model simply not following that
    instruction.

    Range enforcement (24 Sep 2026, owner-reported): the structured-
    outputs schema (_dimension_schema()/_company_item_schema() above)
    can no longer declare "1-5" via minimum/maximum - Claude's structured-
    outputs JSON Schema subset doesn't support numerical constraints on
    ANY type - so the 1-5 range is enforced HERE instead, server-side,
    the same "belt and braces, code-enforced, can't be defeated by the
    model not following the prompt" layer as the NOT-RATED inversion
    scrub just above. A dimension score outside 1-5 is treated exactly
    like a null score (honesty-rule violation, not a crash) - it counts
    toward the >=NOT_RATED_MIN_NULLS NOT RATED rule same as a genuine
    null. inversion_severity outside 1-5 is CLAMPED to the nearest
    bound instead (1 or 5) - it's a synthesis severity rating, not a
    per-dimension honesty signal, so an out-of-range value is far more
    likely to be an off-by-one from the model than evidence the whole
    synthesis should be discarded.

    Sentinel mapping (25 Sep 2026, owner-reported, v3 schema): the wire
    schema no longer has nullable fields at all (see _dimension_
    schema()'s own comment - a union-type parameter cap forced this).
    Score 0 and inversion_severity 0 both mean the same thing the old
    None did ("cannot score honestly" / "NOT RATED") and are mapped to
    None right here, in the SAME spot the old out-of-range check
    already lived - every line below this comment, and everything that
    reads dims_dict/not_rated/inversion_* afterward, is unchanged."""
    dims = {}
    null_count = 0
    for key in DIMENSION_KEYS:
        d = data.get(key)
        if not isinstance(d, dict):
            raise ValueError(f"missing dimension {key!r}")
        score = d.get("score")
        if score is not None and not isinstance(score, int):
            score = int(score)
        if score == 0:
            score = None
        elif score is not None and not (1 <= score <= 5):
            score = None
        if score is None:
            null_count += 1
        source_period = d.get("source_period")
        if source_period == "":
            source_period = None
        dims[key] = {
            "score": score,
            "justification": d.get("justification") or "",
            "source_period": source_period,
        }
    not_rated = null_count >= NOT_RATED_MIN_NULLS

    inversion_scenario = data.get("inversion_scenario")
    if inversion_scenario == "":
        inversion_scenario = None
    inversion_severity = data.get("inversion_severity")
    if inversion_severity is not None and not isinstance(inversion_severity, int):
        inversion_severity = int(inversion_severity)
    if inversion_severity == 0:
        inversion_severity = None
    elif inversion_severity is not None:
        inversion_severity = max(1, min(5, inversion_severity))
    current_headwind = data.get("current_headwind")
    if current_headwind == "":
        current_headwind = None

    if not_rated:
        inversion_scenario = None
        inversion_severity = None
        current_headwind = None

    market_structure = data.get("market_structure")
    if isinstance(market_structure, str):
        market_structure = market_structure.strip().lower()
    if market_structure not in _ALLOWED_MARKET_STRUCTURES:
        market_structure = None
    market_structure_comment = data.get("market_structure_comment") or None
    if market_structure is None:
        market_structure_comment = None
    else:
        market_structure_comment = _truncate_words(market_structure_comment)

    one_foot_hurdle = data.get("one_foot_hurdle")
    if isinstance(one_foot_hurdle, str):
        one_foot_hurdle = one_foot_hurdle.strip().lower()
    if one_foot_hurdle not in _ALLOWED_ONE_FOOT_HURDLE:
        one_foot_hurdle = None
    one_foot_comment = data.get("one_foot_comment") or None
    if one_foot_hurdle is None:
        one_foot_comment = None
    else:
        one_foot_comment = _truncate_words(one_foot_comment)

    munger_quality = data.get("munger_quality")
    if isinstance(munger_quality, str):
        munger_quality = munger_quality.strip().lower()
    if munger_quality not in _ALLOWED_MUNGER_QUALITY:
        munger_quality = None
    munger_comment = data.get("munger_comment") or None
    if munger_quality is None:
        munger_comment = None
    else:
        munger_comment = _truncate_words(munger_comment)

    big_wave = data.get("big_wave")
    if isinstance(big_wave, str):
        big_wave = big_wave.strip().lower()
    if big_wave not in _ALLOWED_BIG_WAVE:
        big_wave = None
    big_wave_comment = data.get("big_wave_comment") or None
    if big_wave is None:
        big_wave_comment = None
    else:
        big_wave_comment = _truncate_words(big_wave_comment)

    return (dims, not_rated, inversion_scenario, inversion_severity, current_headwind,
            market_structure, market_structure_comment, one_foot_hurdle, one_foot_comment,
            munger_quality, munger_comment, big_wave, big_wave_comment)


def _normalize_echoed_ticker(raw_ticker, expected_tickers=None):
    """Ticker-echo normalisation (3 Oct 2026, owner-directed, batch
    inspector finding on msgbatch_01Jbz1uEmi1zesnrEbVHtchE): the model
    sometimes echoes a ticker under a different STRING than the one it
    was given - a dash/dot variant ("BRK-B" for "BRK.B"), or the bare
    stem with an exchange suffix dropped ("RG1" for "RG1.AX"). Resolves
    `raw_ticker` (already stripped/uppercased) against `expected_
    tickers` (this request's own entrant list) when given: tries the
    dash<->dot swap first, then a stem match (everything before the
    first "."), but ONLY ever substitutes when EXACTLY ONE expected
    ticker matches - an ambiguous match (more than one candidate, or
    none) is left as the model's own literal string rather than
    guessed. Returns raw_ticker unchanged when expected_tickers isn't
    given, or when raw_ticker already matches one of them exactly."""
    t = raw_ticker.strip().upper()
    if not expected_tickers or t in expected_tickers:
        return t
    variants = {t, t.replace("-", "."), t.replace(".", "-")}
    exact = [e for e in expected_tickers if e in variants]
    if len(exact) == 1:
        return exact[0]
    stem = t.split(".")[0]
    stem_matches = [e for e in expected_tickers if e.split(".")[0] == stem]
    if len(stem_matches) == 1:
        return stem_matches[0]
    return t


_DEGENERATE_FREE_TEXT_FIELDS = (
    "inversion_scenario", "current_headwind", "market_structure_comment",
    "one_foot_comment", "munger_comment", "big_wave_comment",
)


def _is_degenerate_item(item):
    """True when `item` (one raw company object straight off the wire,
    BEFORE _parse_one_company()'s own sentinel-mapping/normalisation)
    is a sentinel-filled TEMPLATE, not an actual judgement (3 Oct 2026,
    owner-directed, live evidence from msgbatch_01Jbz1uEmi1zesnrEbVHtchE:
    t100-3 - 5 items, every one of the ten dimension scores 0, every
    free-text field "" - and t100-17, the identical shape with every
    score 1 instead): (a) all TEN dimension scores are IDENTICAL (all
    0, all 1, ...) AND (b) every free-text field - the ten per-
    dimension justifications, plus inversion_scenario/current_headwind/
    market_structure_comment/one_foot_comment/munger_comment/big_wave_
    comment - is empty.

    A legitimate NOT RATED response (>= 3 zero dimensions, but at
    least one dimension scored differently, or carrying a real
    justification) fails condition (a) or (b) and is NOT degenerate -
    this only catches the exact all-identical/all-blank shape, never a
    genuine decline. A malformed item (missing a dimension key, a
    non-integer score) returns False here too - that is _parse_one_
    company()'s own failure to raise on, not this guard's job."""
    scores = []
    for key in DIMENSION_KEYS:
        dim = item.get(key)
        if not isinstance(dim, dict):
            return False
        try:
            score = int(dim.get("score"))
        except (TypeError, ValueError):
            return False
        scores.append(score)
        if str(dim.get("justification") or "").strip():
            return False
    if len(set(scores)) != 1:
        return False
    for field in _DEGENERATE_FREE_TEXT_FIELDS:
        if str(item.get(field) or "").strip():
            return False
    return True


def _item_free_text_all_empty(item):
    """Same free-text surface _is_degenerate_item() checks (the ten
    per-dimension justifications, plus _DEGENERATE_FREE_TEXT_FIELDS),
    without that function's own "all ten scores identical" requirement.
    Used only by _parse_response_json()'s whole-response-degenerate
    check below (condition B: too few items AND every field blank) -
    never to decide a single item's own fate, which stays
    _is_degenerate_item()'s job alone."""
    for key in DIMENSION_KEYS:
        dim = item.get(key)
        if isinstance(dim, dict) and str(dim.get("justification") or "").strip():
            return False
    for field in _DEGENERATE_FREE_TEXT_FIELDS:
        if str(item.get(field) or "").strip():
            return False
    return True


def _whole_response_is_degenerate(companies, expected_tickers):
    """Commit 1 (4 Oct 2026, owner-directed - "a wholly blank packed
    response fails every company in it the same way"): True when a
    packed request's ENTIRE response is a failure, not just some of
    its own items - live evidence: request t100-0 (batch
    msgbatch_01CZd7EPW99kfK1SNqaFUEfG), 3 entrants (APAM/ASIC/HIPO),
    one blank-shaped item returned. Under the per-item logic alone,
    APAM (the one item present, degenerate-shaped, explicit ticker)
    was correctly recorded "degenerate_response", but ASIC/HIPO (no
    item at all) fell through to "missing_from_response" - two
    different failure reasons for what is really one broken request.

    True under EITHER:
      (a) `companies` is non-empty, every entry is a dict, and every
          one is degenerate per _is_degenerate_item() (the model
          returned only sentinel-filled templates); or
      (b) `companies` has FEWER entries than `expected_tickers` (the
          model stopped early / returned nothing for some entrants)
          AND every entry that IS present is a dict with every free-
          text field blank (_item_free_text_all_empty()) - a looser
          check than (a) since a short response's few real items
          needn't share one identical score to still be worthless
          templates. An empty `companies` list satisfies this
          vacuously (0 items, nothing to violate "every field blank").

    False whenever at least one returned item carries a real
    judgement (a non-empty justification or comment anywhere) - that
    keeps today's per-item behaviour (one bad entrant never costs its
    packmates their own good scores) exactly as before this commit.
    `expected_tickers` is required (no entrant list, no "too few
    items" comparison possible) - always False when it's None."""
    if expected_tickers is None:
        return False
    if companies and all(isinstance(item, dict) for item in companies) \
            and all(_is_degenerate_item(item) for item in companies):
        return True  # condition (a)
    if len(companies) < len(expected_tickers):
        return all(  # condition (b) - vacuously True for an empty list
            isinstance(item, dict) and _item_free_text_all_empty(item)
            for item in companies
        )
    return False


def _log_request_diagnostic(log, custom_id, tickers_in_order, items_returned,
                             stop_reason, output_tokens, blank):
    """A3 (5 Oct 2026, owner-directed, diagnostics only - "make the
    blank replies readable for Andrew and the Director"): ONE log line
    per request, emitted by poll_and_ingest_batch() for EVERY result
    regardless of outcome (succeeded, errored, or any other non-
    succeeded status) - custom id, entrant tickers in order, items
    returned, stop reason, output tokens, blank yes/no. Changes
    nothing about what is sent to the model or how a response is
    parsed/scored - purely an additional, separate log line alongside
    the existing per-ticker/per-batch ones. `log` may be None (no-op)
    for a caller that doesn't want this line."""
    if log is None:
        return
    log(f"[top100] diag request {custom_id}: tickers={tickers_in_order} "
        f"items={items_returned} stop_reason={stop_reason} "
        f"output_tokens={output_tokens} blank={'yes' if blank else 'no'}")


def _parse_response_json(text, expected_tickers=None, log=None, degenerate_out=None,
                          matched_by_out=None, request_label=None,
                          request_blank_out=None, existing_failures=None):
    """v6 packed requests (1 Oct 2026, owner-directed): parses the
    whole packed response text into {ticker: (the same 13-tuple
    _parse_one_company() above returns), ...} - one entry per item in
    the response's top-level "companies" array whose own "ticker"
    field is a non-empty string AND whose dimension/synthesis fields
    parse cleanly via _parse_one_company(). ticker matching is by
    exact string (uppercased/stripped, then _normalize_echoed_ticker()'s
    dash/dot/stem resolution when `expected_tickers` is given) -
    order-independent for a company that DID echo a usable ticker,
    since the model is free to return the packed companies in any
    order.

    Positional fallback (3 Oct 2026, owner-directed, batch inspector
    finding): a company with a BLANK/missing "ticker" field (the model
    applied the honesty rule's "" sentinel convention to the echo
    field itself, mostly on an all-zero NOT RATED company) is matched
    by its POSITION in the response against `expected_tickers`' own
    position - items are returned in the request's own input order, so
    the i-th item answers for the i-th entrant. Only attempted when
    `expected_tickers` is given AND len(companies) == len(expected_
    tickers) - a count mismatch means position no longer reliably maps
    to entrant, so a blank-ticker item is left unmatched rather than
    guessed (the caller then records its entrant as missing, exactly
    as before this fix). Never overwrites an entrant already matched
    by an explicit ticker string. `log`, when given, is called once per
    positional match (for the caller's own log stream) - this function
    stays silent (and side-effect-free beyond that) otherwise.

    Degenerate-response guard (3 Oct 2026, owner-directed): an item
    for which _is_degenerate_item() is True - whether matched by an
    explicit ticker string or by position - is never added to the
    returned dict and is instead recorded into `degenerate_out` (a
    set, when given) under its resolved ticker, so the caller can
    treat it as its own distinct failure reason ("degenerate_response")
    rather than either a saved score or a plain "missing" one.

    Per-item failure isolation (the task's own explicit requirement):
    a single malformed item (not a dict, or a missing dimension inside
    it) is simply left OUT of the returned dict rather than raising -
    it never prevents any other item in the same response from being
    parsed and returned. The caller (poll_and_ingest_batch) is
    responsible for comparing this dict's keys against the request's
    own expected ticker list and recording a per-ticker "missing_from_
    response" failure for anything this request was supposed to answer
    for but didn't.

    Raises ValueError only when the response ITSELF is unparseable
    JSON, or has no top-level "companies" list at all - a REQUEST-
    level failure (the whole structured-output call came back
    malformed), which the caller treats as every entrant THIS request
    carried having failed, not a single ticker's problem.

    `matched_by_out` (stored score viewer, 3 Oct 2026, owner-directed):
    a dict, when given, mutated to record HOW each resolved ticker
    (saved score or degenerate) was matched - "ticker" for an explicit
    echoed ticker string, "position" for the blank-ticker positional
    fallback - so the caller can persist it onto the saved score row
    for the admin Stored score viewer panel. Purely an out-parameter,
    same pattern as `degenerate_out`; never changes this function's
    return shape.

    Whole-response-blank guard (Commit 1, 4 Oct 2026; reclassified to
    its own failure reason, Commit A1, 5 Oct 2026, owner-directed -
    "a blank request is not a strike against its companies"): checked
    BEFORE any per-item parsing, via _whole_response_is_degenerate()
    (see its own docstring) - when the packed response is degenerate
    AS A WHOLE, every one of `expected_tickers` is recorded into
    `request_blank_out` (a SEPARATE set from `degenerate_out` - a
    whole-blank request says nothing about any one entrant, so it must
    never feed TOP100_DEGENERATE_ACCEPT_ATTEMPTS's NOT-RATED path the
    way a genuine per-item degenerate does), not just whichever items
    happened to carry an explicit/positional ticker, and this function
    returns {} immediately, so every entrant of this request gets the
    SAME failure reason ("request_blank") rather than some getting
    "missing_from_response" for what is really one broken response.
    Falls back to `degenerate_out` when `request_blank_out` is not
    given (back-compat for a caller that hasn't adopted the new
    reason). `existing_failures` ({ticker: {"reason", "attempts", ...}},
    from top100_store.score_failures_for_model()), when given, is used
    only to compute the "attempt A/N" figure in the log line below -
    the stored attempts count for a ticker already carrying a
    "request_blank" failure, plus one for this one; a packed (multi-
    entrant) request only ever contains entrants with NO existing
    request_blank failure (such a ticker is retried solo - see
    submit_nightly_batch()'s own packing), so this is 1 for a packed
    request and the stored count + 1 for a solo retry. `request_label`
    (the request's own custom_id, e.g. "t100-0"), when given, names the
    request in the one log line this emits for it. Never fires when
    `expected_tickers` is None (no entrant list to compare against or
    record)."""
    data = json.loads(text)
    companies = data.get("companies")
    if not isinstance(companies, list):
        raise ValueError("response has no top-level \"companies\" array")
    if expected_tickers is not None and _whole_response_is_degenerate(companies, expected_tickers):
        # A1 (5 Oct 2026, owner-directed): "whole response degenerate"
        # is a vacuous concept for a SOLO (one-entrant) request that
        # was never itself a request_blank retry - there, "the whole
        # response is bad" and "this one company's own item is bad"
        # are the exact same fact, which is the pre-existing per-item
        # degenerate guard's job (test_top100_degenerate_guard.py's own
        # ZERO1/ONE1 checks), not this new reason. Routed as request_
        # blank only when either (a) this is a genuinely PACKED request
        # (more than one entrant - packing is the thing being blamed),
        # or (b) at least one entrant is ALREADY mid a request_blank
        # retry chain (a solo retry that comes back blank again must
        # keep accumulating under request_blank, per TOP100_REQUEST_
        # BLANK_MAX_RETRIES - it must never fall back to the two-strike
        # degenerate_response path just because it happens to be solo).
        _route_as_request_blank = request_blank_out is not None and (
            len(expected_tickers) > 1
            or any((existing_failures or {}).get(t, {}).get("reason") == "request_blank"
                   for t in expected_tickers)
        )
        if _route_as_request_blank:
            if request_blank_out is not None:
                request_blank_out.update(expected_tickers)
            if matched_by_out is not None:
                for t in expected_tickers:
                    matched_by_out.setdefault(t, "whole_response")
            if log is not None:
                attempt = 1
                if existing_failures:
                    attempts_seen = [
                        (existing_failures.get(t) or {}).get("attempts", 0) + 1
                        for t in expected_tickers
                        if (existing_failures.get(t) or {}).get("reason") == "request_blank"
                    ]
                    if attempts_seen:
                        attempt = max(attempts_seen)
                log(f"[top100] request {request_label or '?'}: blank "
                    f"({len(companies)} items for {len(expected_tickers)} entrants) - "
                    f"{len(expected_tickers)} recorded as request_blank, "
                    f"attempt {attempt}/{TOP100_REQUEST_BLANK_MAX_RETRIES}")
        else:
            if degenerate_out is not None:
                degenerate_out.update(expected_tickers)
            if matched_by_out is not None:
                for t in expected_tickers:
                    matched_by_out.setdefault(t, "whole_response")
            if log is not None:
                log(f"[top100] request {request_label or '?'}: whole response degenerate "
                    f"({len(companies)} items for {len(expected_tickers)} entrants) - "
                    f"all {len(expected_tickers)} recorded as degenerate_response")
        return {}
    out = {}
    blank_items = []  # [(index, item), ...] - tried again below, positionally
    for idx, item in enumerate(companies):
        if not isinstance(item, dict):
            continue
        ticker = item.get("ticker")
        if not isinstance(ticker, str) or not ticker.strip():
            blank_items.append((idx, item))
            continue
        ticker = _normalize_echoed_ticker(ticker, expected_tickers)
        if _is_degenerate_item(item):
            if degenerate_out is not None:
                degenerate_out.add(ticker)
            if matched_by_out is not None:
                matched_by_out[ticker] = "ticker"
            continue
        try:
            out[ticker] = _parse_one_company(item)
        except Exception:
            continue
        if matched_by_out is not None:
            matched_by_out[ticker] = "ticker"
    count_mismatch = expected_tickers is not None and len(companies) != len(expected_tickers)
    if blank_items and expected_tickers is not None and not count_mismatch:
        for idx, item in blank_items:
            candidate = expected_tickers[idx]
            if candidate in out or (degenerate_out is not None and candidate in degenerate_out):
                continue
            if _is_degenerate_item(item):
                if degenerate_out is not None:
                    degenerate_out.add(candidate)
                if matched_by_out is not None:
                    matched_by_out[candidate] = "position"
                if log is not None:
                    log(f"[top100] {candidate}: degenerate response, blank ticker - "
                        f"matched by position (item {idx + 1} of {len(companies)})")
                continue
            try:
                parsed = _parse_one_company(item)
            except Exception:
                continue
            out[candidate] = parsed
            if matched_by_out is not None:
                matched_by_out[candidate] = "position"
            if log is not None:
                log(f"[top100] {candidate}: ticker field blank in response - "
                    f"matched by position (item {idx + 1} of {len(companies)})")
    return out


# -----------------------------------------------------------------
# Batch submit / poll (two-phase, non-blocking).
# -----------------------------------------------------------------

def _true_newcomer_gated(ticker, model, presence_map):
    """Newcomer persistence filter (1 Oct 2026, owner decision): True
    when `ticker` should be HELD BACK from tonight's "new_or_rubric"
    bucket because it's a genuinely never-scored newcomer that hasn't
    yet held its pool slot for NEWCOMER_PERSISTENCE_NIGHTS consecutive
    nightly selections.

    Applies ONLY to a true newcomer - a ticker that already carries a
    score under ANY OTHER rubric version (top100_store.
    latest_score_previous_rubric() returns non-None) is a rubric-bump
    entrant, not a newcomer, and is NEVER gated here: it has already
    proven it belongs in the pool, and the v6 full re-score (this same
    bump) must not be held back waiting on a presence streak that has
    nothing to do with it. `presence_map` - from top100_store.
    pool_presence_map() - is read once per _unscored_tickers() call and
    passed in, not re-queried per ticker. A ticker absent from
    presence_map (never seen by update_pool_presence()/seed_pool_
    presence() at all) reads as 0 consecutive nights - fully gated,
    same as a ticker on its own very first night."""
    if top100_store.latest_score_previous_rubric(ticker, model, RUBRIC_VERSION) is not None:
        return False
    return presence_map.get(ticker, 0) < NEWCOMER_PERSISTENCE_NIGHTS


def _failure_exhausted(failure):
    """A1 (5 Oct 2026, owner-directed): reason-aware replacement for a
    flat `attempts >= TOP100_FAILURE_MAX_ATTEMPTS` compare - a
    "request_blank" failure (the request itself was blank, not a
    strike against this ticker) gets TOP100_REQUEST_BLANK_MAX_RETRIES
    (5) attempts before it's permanently skipped for this rubric;
    every other reason keeps the existing TOP100_FAILURE_MAX_ATTEMPTS
    (3). `failure` is one score_failures_for_model() entry ({"reason",
    "attempts", ...}), or None (never exhausted - nothing recorded)."""
    if not failure:
        return False
    attempts = failure.get("attempts") or 0
    limit = (TOP100_REQUEST_BLANK_MAX_RETRIES if failure.get("reason") == "request_blank"
             else TOP100_FAILURE_MAX_ATTEMPTS)
    return attempts >= limit


def _unscored_tickers(pool, model):
    """Results-driven Top 100 refresh (27 Sep 2026, owner-directed):
    which pooled rows need an API call tonight, and WHY. Returns
    [(row, reason), ...] - `reason` is one of:
      - "new_or_rubric": no score exists for this ticker under the
        CURRENT RUBRIC_VERSION/model at all (unchanged behaviour: a
        genuinely new pool entrant, OR every pooled ticker right after
        a rubric bump, until the nightly run catches up - the fallback
        render path covers the gap in the meantime, see top100_render.
        _score_row_with_fallback()). Newcomer persistence filter (1 Oct
        2026, owner decision): a TRUE newcomer (no score under ANY
        rubric at all - see _true_newcomer_gated()'s own docstring for
        how that's distinguished from a rubric-bump entrant) is simply
        left OUT of this list entirely while _true_newcomer_gated()
        returns True for it - it never gets a "deferred" reason tuple,
        since this function's own [(row, reason), ...] contract has no
        slot for "not submitting yet" - see submit_nightly_batch()'s
        own _count_persistence_deferred() for how the deferred count
        is reported separately, for logging/the admin panel only.
      - "new_results": the pool row's own most_recent_quarter and the
        latest current-rubric score's stored most_recent_quarter are
        BOTH non-null and DIFFER - the company has published a new
        reported period since it was last read. A null on either side
        is NEVER a trigger here - Yahoo intermittently returns null for
        this field, and a null-to-null or null-to-value transition on
        its own must not cause a rescore (that would be a data blip, not
        a results event); rule "age" below is what actually catches a
        ticker whose results signal is genuinely missing or stuck.
      - "age": the latest current-rubric score is older than
        RESCORE_MAX_AGE_DAYS (200 days - two half-year reporting
        cycles), regardless of most_recent_quarter - the safety net for
        a company that never triggers "new_results" (a missing/garbled
        signal, or one that has genuinely gone quiet). A missing or
        unparseable scored_at on the existing score is treated as
        maximally stale (this reason fires) rather than as "never
        rescore" - the failure mode of treating a bad timestamp as
        "recent" (a company silently never re-read again) is worse than
        the failure mode of rescoring a company slightly early.
    Every pooled row appears at most once, with its FIRST matching
    reason in the (a, b, c) order above - a brand-new entrant is
    reported as "new_or_rubric" even though it would also trivially
    satisfy "age". latest_scores_for_model() (not scores_for_quarter_
    model()) is the read here specifically because it looks past the
    calendar-quarter-era score key entirely and finds each ticker's
    single newest current-rubric row regardless of what string is in
    its `quarter` column.

    Audit fixes, Commit 1 (30 Sep 2026, owner-directed): a ticker that
    otherwise matches (a)/(b)/(c) above is EXCLUDED from the result
    (never resubmitted) when top100_store.score_failures_for_model()
    shows a failure row for it under this exact (model, RUBRIC_
    VERSION) whose attempts have already reached TOP100_FAILURE_MAX_
    ATTEMPTS (permanent skip for this rubric - see top100_render.py's
    own "scoring failed" shelf caption for how that's surfaced), or
    whose failed_at is younger than TOP100_FAILURE_RETRY_HOURS (a
    temporary skip - eligible again once the window passes). This is
    the fix for the resubmit loop: without it, a batch that ended 0
    scored / N failed left every one of those N tickers looking
    exactly as "unscored" as before, so the next hourly poll
    resubmitted the identical batch forever."""
    latest = top100_store.latest_scores_for_model(model, RUBRIC_VERSION)
    failures = top100_store.score_failures_for_model(model, RUBRIC_VERSION)
    presence_map = top100_store.pool_presence_map([row["ticker"] for row in pool])
    now = datetime.now(timezone.utc)

    def _failure_reentry_reason(ticker, row):
        """COMMIT 2 of instruction_top200_unrated_and_blank_replies_
        combined.md (5 Oct 2026, Director-directed, "a failed company
        is never stuck for good") - for an EXHAUSTED failure only:
        "new_results" or "age" if this ticker should become eligible
        again, else None (stays permanently skipped for this rubric,
        exactly as before this commit). Mirrors the score-row new_
        results/age triggers in the main loop below bit for bit, using
        the failure row's own most_recent_quarter/failed_at as the
        baseline - a failure has no score row to read these from (see
        top100_store.record_score_failure()'s own most_recent_quarter
        param). A failure that predates this commit (most_recent_
        quarter NULL) falls straight through to the age check, same as
        a score row with an unknown most_recent_quarter already does."""
        failure = failures.get(ticker)
        if failure is None or not _failure_exhausted(failure):
            return None
        row_mrq = row.get("most_recent_quarter")
        failure_mrq = failure.get("most_recent_quarter")
        # Audit fix A2 / Fable finding T3 (10 Oct 2026): STRICTLY
        # newer only (row_mrq > failure_mrq), not merely different -
        # most_recent_quarter is an ISO date string (YYYY-MM-DD), so
        # a live read that comes back OLDER than what's already on
        # record (a transient data-source regression, never a real
        # new reporting period) must not trigger a re-entry.
        if row_mrq and failure_mrq and row_mrq > failure_mrq:
            return "new_results"
        failed_at = failure.get("failed_at")
        age_days = None
        if failed_at:
            try:
                failed_dt = datetime.fromisoformat(failed_at)
                if failed_dt.tzinfo is None:
                    failed_dt = failed_dt.replace(tzinfo=timezone.utc)
                age_days = (now - failed_dt).days
            except Exception:
                age_days = None
        if age_days is None or age_days > RESCORE_MAX_AGE_DAYS:
            return "age"
        return None

    def _failure_blocks(ticker, row):
        failure = failures.get(ticker)
        if failure is None:
            return False
        if _failure_exhausted(failure):
            return _failure_reentry_reason(ticker, row) is None
        failed_at = failure.get("failed_at")
        if not failed_at:
            return False
        try:
            failed_dt = datetime.fromisoformat(failed_at)
            if failed_dt.tzinfo is None:
                failed_dt = failed_dt.replace(tzinfo=timezone.utc)
        except Exception:
            return False
        return (now - failed_dt).total_seconds() < TOP100_FAILURE_RETRY_HOURS * 3600

    out = []
    for row in pool:
        if _failure_blocks(row["ticker"], row):
            continue
        score = latest.get(row["ticker"])
        if score is None:
            # COMMIT 2: a previously-exhausted failure that just passed
            # _failure_blocks() above did so ONLY because _failure_
            # reentry_reason() fired - report that reason (never
            # newcomer-gated: this ticker has already been attempted
            # before, it is by definition not a true newcomer).
            _reentry_reason = _failure_reentry_reason(row["ticker"], row)
            if _reentry_reason is not None:
                out.append((row, _reentry_reason))
                continue
            if _true_newcomer_gated(row["ticker"], model, presence_map):
                continue
            out.append((row, "new_or_rubric"))
            continue
        row_mrq = row.get("most_recent_quarter")
        score_mrq = score.get("most_recent_quarter")
        # Audit fix A2 / Fable finding T3 (10 Oct 2026): STRICTLY
        # newer only (row_mrq > score_mrq), not merely different -
        # see _failure_reentry_reason()'s own mirror of this same fix
        # for the full rationale.
        if row_mrq and score_mrq and row_mrq > score_mrq:
            out.append((row, "new_results"))
            continue
        age_days = None
        scored_at = score.get("scored_at")
        if scored_at:
            try:
                scored_dt = datetime.fromisoformat(scored_at)
                if scored_dt.tzinfo is None:
                    scored_dt = scored_dt.replace(tzinfo=timezone.utc)
                age_days = (now - scored_dt).days
            except Exception:
                age_days = None
        if age_days is None or age_days > RESCORE_MAX_AGE_DAYS:
            out.append((row, "age"))
    return out


def _count_persistence_deferred(pool, model):
    """Newcomer persistence filter (1 Oct 2026, owner decision): how
    many pooled tickers are CURRENTLY true newcomers held back by
    _true_newcomer_gated() - computed independently of _unscored_
    tickers() (which already silently leaves them out of its own
    result - see that function's own docstring) purely for submit_
    nightly_batch()'s own nightly log line and the Admin Dashboard's
    "deferred" count. Deliberately excludes a ticker that's also
    excluded for an unrelated reason (a recent/permanent scoring
    failure) - those are not "deferred by persistence", they're
    excluded for a different, pre-existing reason, so counting them
    here would double up with the failure-retry machinery's own
    "N failed" telemetry."""
    latest = top100_store.latest_scores_for_model(model, RUBRIC_VERSION)
    failures = top100_store.score_failures_for_model(model, RUBRIC_VERSION)
    presence_map = top100_store.pool_presence_map([row["ticker"] for row in pool])
    now = datetime.now(timezone.utc)
    count = 0
    for row in pool:
        ticker = row["ticker"]
        if ticker in failures:
            failure = failures[ticker]
            if _failure_exhausted(failure):
                continue
            failed_at = failure.get("failed_at")
            if failed_at:
                try:
                    failed_dt = datetime.fromisoformat(failed_at)
                    if failed_dt.tzinfo is None:
                        failed_dt = failed_dt.replace(tzinfo=timezone.utc)
                    if (now - failed_dt).total_seconds() < TOP100_FAILURE_RETRY_HOURS * 3600:
                        continue
                except Exception:
                    pass
        if latest.get(ticker) is not None:
            continue
        if _true_newcomer_gated(ticker, model, presence_map):
            count += 1
    return count


def _score_key_for_entrant(row, reason, today=None):
    """Results-driven Top 100 refresh (27 Sep 2026): the score key
    (goes in top100_scores' own `quarter` column) for one entrant being
    submitted tonight, given the reason _unscored_tickers() returned it
    for. "RP<row's most_recent_quarter>" whenever that's known;
    "D<today>" when it isn't. reason == "age" ALWAYS forces "D<today>",
    even when most_recent_quarter is known and unchanged - a rule-(c)
    entrant by definition has an UNCHANGED most_recent_quarter versus
    its existing score, so deriving "RP<mrq>" here would reproduce that
    score's own existing key exactly and upsert-overwrite it, destroying
    the prior row's history for no reason other than it being old.
    "new_or_rubric"/"new_results" entrants never have this collision
    risk by construction (a genuinely new PK either way - a fresh
    ticker/rubric, or a changed most_recent_quarter), so they get the
    natural RP/D derivation."""
    d = today or datetime.now(timezone.utc).date()
    if reason == "age":
        return f"D{d.isoformat()}"
    return _natural_score_key(row, d)


def _natural_score_key(row, today=None):
    """The plain RP<most_recent_quarter>/D<today> derivation with no
    reason-based override - used by the force=True path (refresh_all()'s
    own sole caller, see submit_nightly_batch()'s docstring) and by
    run_single_test_call(), where reproducing (and upsert-overwriting) an
    existing key for an unchanged ticker is the explicitly accepted
    behaviour for an explicit, owner/diagnostic-initiated call - unlike
    the automatic nightly path, which never overwrites a rule-(c) entrant
    (see _score_key_for_entrant() above)."""
    d = today or datetime.now(timezone.utc).date()
    mrq = row.get("most_recent_quarter")
    return f"RP{mrq}" if mrq else f"D{d.isoformat()}"


def _serialize_batch_result_error(result_error):
    """Full serialized payload for one errored batch result's
    result.result.error, truncated to _ERROR_LOG_CHAR_LIMIT chars -
    fixes the blank "error: " log line: that field is an ErrorResponse
    WRAPPER (its own .type is always the literal "error", and it has
    no top-level .message at all) whose INNER .error object carries
    the real Anthropic type/message. Rather than keep picking specific
    attributes (the exact bug here - the previous code picked the
    WRONG level), this logs the whole thing: model_dump_json() first
    (pydantic's own serialization, matches the SDK's real wire shape
    byte for byte), falling back to json.dumps(..., default=str) for
    anything that isn't a pydantic model. Never raises - a serialization
    failure itself becomes the logged string, never a lost result."""
    if result_error is None:
        return "null"
    try:
        return result_error.model_dump_json()[:_ERROR_LOG_CHAR_LIMIT]
    except Exception:
        pass
    try:
        return json.dumps(result_error, default=str)[:_ERROR_LOG_CHAR_LIMIT]
    except Exception:
        pass
    try:
        return repr(result_error)[:_ERROR_LOG_CHAR_LIMIT]
    except Exception:
        return "<unserializable batch result error>"


def _batch_result_error_type(result_error):
    """Best-effort error TYPE for the by-type summary count only (the
    full detail is _serialize_batch_result_error() above) -
    result_error's own INNER .error.type when present (the real
    Anthropic error type, e.g. "invalid_request_error",
    "overloaded_error"), falling back to the outer wrapper's own
    .type ("error", literal - see _serialize_batch_result_error()'s
    own docstring for why that's not the real type) only when the
    inner object is missing entirely."""
    if result_error is None:
        return "unknown"
    inner = getattr(result_error, "error", None)
    inner_type = getattr(inner, "type", None) if inner is not None else None
    return inner_type or getattr(result_error, "type", "unknown")


def _save_degenerate_as_not_rated(ticker, entrant_info, state, prompt_params, raw_text,
                                   matched_by=None, schema_mode=None, log=print):
    """Degenerate-response guard (3 Oct 2026, owner-directed): accepts
    `ticker` as NOT RATED after TOP100_DEGENERATE_ACCEPT_ATTEMPTS (2)
    consecutive degenerate-response attempts, rather than retrying it
    forever. Saves a SYNTHETIC all-null dims dict (never the model's
    own degenerate scores/text, which carry no real judgement
    regardless of which sentinel value - 0s, 1s, ... - they happened
    to repeat) with every synthesis field None and degenerate_
    accepted=True, so top100_render.py's bottom-shelf row can show a
    distinct "degenerate x2" caption rather than looking like an
    ordinary NOT RATED decline. The raw response text is still stored
    (for audit, same as every other save_score() call) even though its
    content wasn't trusted. Clears the ticker's failure row - it's
    been resolved one way or another, not left pending another
    retry."""
    synthetic_dims = {
        key: {"score": None, "justification": "", "source_period": None}
        for key in DIMENSION_KEYS
    }
    top100_store.save_score(
        ticker=ticker, quarter=entrant_info.get("score_key"), model=state["model"],
        rubric_version=RUBRIC_VERSION, dims=synthetic_dims, not_rated=True,
        most_recent_quarter=entrant_info.get("most_recent_quarter"),
        inversion_scenario=None, inversion_severity=None, current_headwind=None,
        market_structure=None, market_structure_comment=None,
        one_foot_hurdle=None, one_foot_comment=None,
        munger_quality=None, munger_comment=None, big_wave=None, big_wave_comment=None,
        degenerate_accepted=True, matched_by=matched_by,
        prompt=json.dumps(prompt_params), raw_response=raw_text,
        schema_mode=schema_mode,
    )
    top100_store.clear_score_failure(ticker, state["model"], RUBRIC_VERSION)
    log(f"[top100] {ticker}: degenerate response x2 - accepted as NOT RATED (flagged degenerate x2)")


def poll_and_ingest_batch(log=print):
    """Phase 1 of every nightly run: if a batch is in flight (top100_
    store.get_batch_state() is not None), checks its status.
      - "ended": parses every result via _parse_response_json(), saves
        each ticker's score (top100_store.save_score()), clears the
        batch-state row, logs a cost-telemetry line (real token counts
        from the batch results, summed), and returns a summary dict.
      - anything else (still processing): logs and returns None -
        untouched, tries again next night.
      - the retrieve() call itself raising, or the batch itself having
        errored/expired: logged, batch-state cleared (so a fresh batch
        can be submitted next run), NO score is touched either way -
        "any failure leaves prior scores intact", the task's own
        guardrail.

    Results-driven Top 100 refresh (27 Sep 2026): each result is saved
    under its OWN per-entrant score key/most_recent_quarter (computed by
    submit_nightly_batch() at submission time, carried through custom_
    id_map - see that function's own docstring for why key computation
    happens there and not here), never one batch-wide `state["quarter"]`
    value for every ticker. custom_id_map entries from a batch submitted
    BEFORE this change shipped are a flat {custom_id: ticker} string map
    with no per-entrant key - handled defensively below by falling back
    to state["quarter"] as that legacy batch's one shared key, so a
    batch already in flight across this deploy still ingests correctly
    instead of crashing.

    v6 packed requests (1 Oct 2026, owner-directed): one Batches API
    RESULT now corresponds to one REQUEST carrying up to TOP100_
    COMPANIES_PER_REQUEST entrants, not one entrant - custom_id_map's
    own per-custom_id value is now {"entrants": {ticker: {"score_key",
    "most_recent_quarter"}, ...}} (a dict of up to 5 tickers), not a
    single ticker's info. A result's own usage (input/output/cache
    tokens) is counted ONCE per result here, exactly as it's billed -
    this is the real saving the pack exists for. _parse_response_json()
    returns {ticker: (13-tuple), ...} for whichever of this request's
    entrants parsed cleanly; each of THIS request's own expected
    tickers that isn't a key of that dict (a genuinely missing item, OR
    the whole request-level parse failing) gets its own "missing_from_
    response"/"parse_error" failure recorded - one bad company, or one
    malformed item, never costs the other (up to) 4 entrants in the
    same request their own perfectly good scores. A batch already in
    flight across this deploy, submitted under the pre-v6 single-
    entrant custom_id_map shape, is still handled (the "ticker" dict
    branch below) - though no Top 100 batch was in flight when this
    bump shipped (confirmed via the scheduler's own idle heartbeat), so
    this is a defensive fallback, not a tested live transition.

    Audit fixes, Commit 1 (30 Sep 2026, owner-directed): every FAILED
    result (errored, non-"succeeded" status, or a JSON parse failure)
    now records a top100_store.record_score_failure() row for its
    ticker with a short reason string, and every SUCCEEDED result
    clears any prior failure row for its ticker (top100_store.clear_
    score_failure()) - a ticker that fails once and later succeeds
    isn't left permanently shadowed by a stale failure count. This is
    what lets _unscored_tickers() stop re-selecting a ticker that just
    failed (the resubmit-loop fix - see that function's own docstring).
    When the batch ends with scored == 0 (nothing at all succeeded),
    this logs "0 scored, N failed - NOT resubmitting" with a short
    sample of the actual failure reasons, so scheduler_engine._run_
    top100_poll's own "only resubmit if scored > 0" check (see that
    function's own docstring) has a clear log trail explaining why it
    didn't fire.

    Returns None if there was nothing to poll, or a summary dict
    {"saved"/"scored", "failed", "input_tokens", "cache_creation_
    tokens", "cache_read_tokens", "output_tokens", "cost_usd"} -
    "saved" is kept alongside "scored" (same value) so no existing
    caller of this function's return dict breaks. The ingest line is
    also persisted via top100_store.record_ingest_cost() so the Admin
    Dashboard's own last-7-days cost panel has something to read."""
    state = top100_store.get_batch_state()
    if state is None:
        return None
    try:
        import anthropic
        client = anthropic.Anthropic()
        batch = client.messages.batches.retrieve(state["batch_id"])
    except Exception as e:
        # TASK 80 (Director-directed, owner-approved, 27 Nov 2026): a
        # 401/403 here is a rejected key, not a transient Anthropic-side
        # hiccup - see ai_auth_state.py's own module docstring for the
        # incident (6 nights of silent "401 invalid x-api-key" failures
        # with no alert) this closes.
        status = ai_auth_state.auth_error_status(e)
        if status is not None:
            ai_auth_state.record_failure("top100_reconcile", status, log=log)
        log(f"[top100] batch status check failed, will retry next run: {e}")
        return None
    ai_auth_state.record_success(log=log)

    if batch.processing_status != "ended":
        log(f"[top100] batch {state['batch_id']} still {batch.processing_status} - checking again next run")
        return None

    custom_id_map = state["custom_id_map"]
    saved, failed = 0, 0
    total_input_tokens, total_output_tokens = 0, 0
    total_cache_creation_tokens, total_cache_read_tokens = 0, 0
    errored_count = 0
    errored_rest_type_counts = {}
    failure_reasons = []  # [(ticker, reason), ...] - audit fixes Commit 1
    # A1 (5 Oct 2026, owner-directed): per-batch request/blank tally for
    # the new aggregate log line below - R counts every request this
    # batch carried (whatever its own outcome), B/blank_request_ids
    # only the ones _parse_response_json() found wholly blank.
    total_requests = 0
    blank_request_ids = []
    # Degenerate-response guard (3 Oct 2026, owner-directed): read ONCE,
    # before the per-result loop, so each degenerate ticker can be
    # checked against whatever it already recorded BEFORE this run -
    # "the SECOND consecutive degenerate attempt" means the stored
    # reason was already "degenerate_response" coming into this run,
    # not merely "this ticker has failed twice for any reason".
    _existing_failures = top100_store.score_failures_for_model(state["model"], RUBRIC_VERSION)
    # Top 200 pre-scoring promo (11 Oct 2026, Director-directed,
    # Andrew's go, instruction_prescoring_promo.md): parallel
    # accounting, scoped to whatever packs submit_nightly_batch()
    # itself tagged "is_prescore" (never mixed with a normal entrant in
    # the same pack - see that function's own comment on why). Every
    # increment below sits immediately beside the matching normal-
    # entrant counter it mirrors, so nothing about the existing
    # saved/failed/token bookkeeping is touched.
    prescore_saved, prescore_failed = 0, 0
    prescore_input_tokens, prescore_output_tokens = 0, 0
    prescore_cache_creation_tokens, prescore_cache_read_tokens = 0, 0
    # TASK 46 (Director-directed, 12 Nov 2026): parallel accounting for
    # quality-on-sale-tagged packs - the Director's own chosen "third,
    # fully independent pack category" (never the is_prescore bucket,
    # never the prescore $-budget tracker). Same "every increment sits
    # immediately beside the matching normal/prescore counter it
    # mirrors" convention as the prescore block above.
    qos_saved, qos_failed = 0, 0
    qos_input_tokens, qos_output_tokens = 0, 0
    qos_cache_creation_tokens, qos_cache_read_tokens = 0, 0
    # TASK 48 part B (Director-directed, 12 Nov 2026): parallel
    # accounting for near-cut-off-tagged packs - the FOURTH fully
    # independent pack category, same "every increment sits
    # immediately beside the matching counter it mirrors" convention
    # as the prescore/quality-on-sale blocks above.
    ncu_saved, ncu_failed = 0, 0
    ncu_input_tokens, ncu_output_tokens = 0, 0
    ncu_cache_creation_tokens, ncu_cache_read_tokens = 0, 0
    try:
        for result in client.messages.batches.results(state["batch_id"]):
            entry = custom_id_map.get(result.custom_id)
            if not entry:
                continue
            # v6 packed requests (1 Oct 2026): entrants_map is always
            # {ticker: {"score_key", "most_recent_quarter"}, ...} for
            # whichever ticker(s) THIS request carried - one entry for
            # the common case, up to TOP100_COMPANIES_PER_REQUEST.
            if isinstance(entry, dict) and "entrants" in entry:
                entrants_map = entry["entrants"]
            elif isinstance(entry, dict) and "ticker" in entry:
                # Legacy in-flight batch, pre-v6 single-entrant shape -
                # see this function's own docstring above.
                entrants_map = {entry["ticker"]: {
                    "score_key": entry.get("score_key"),
                    "most_recent_quarter": entry.get("most_recent_quarter"),
                }}
            elif isinstance(entry, str) and entry:
                # Even older legacy in-flight batch (pre-27 Sep 2026) -
                # a flat {custom_id: ticker} string map.
                entrants_map = {entry: {"score_key": state.get("quarter"), "most_recent_quarter": None}}
            else:
                continue
            # COMMIT 4 of instruction_top200_unrated_and_blank_replies_
            # combined.md (5 Oct 2026, Director-directed): read THIS
            # pack's schema_mode back from custom_id_map exactly as
            # submit_nightly_batch() stored it - never re-read fresh
            # from the env var here, since the switch could have
            # changed between submission and ingest (see top200_
            # schema_mode()'s own docstring). Missing entirely (any
            # batch submitted before this commit shipped) reads as
            # "legacy", same convention as top100_store.schema_mode_
            # for_batch().
            pack_schema_mode = entry.get("schema_mode", "legacy") if isinstance(entry, dict) else "legacy"
            is_prescore_pack = isinstance(entry, dict) and bool(entry.get("is_prescore"))
            is_qos_pack = isinstance(entry, dict) and bool(entry.get("is_quality_on_sale"))
            is_ncu_pack = isinstance(entry, dict) and bool(entry.get("is_near_cutoff"))
            if not entrants_map:
                continue
            total_requests += 1
            if result.result.type == "errored":
                # Commit 1 (24 Sep 2026, owner-reported): the real
                # Anthropic error was never logged before this - only
                # "errored, skipped", which made tonight's 100%-errored
                # batch unexplainable from the logs. Commit 1 follow-up
                # (same day): that first fix itself logged a BLANK
                # error ("error: ") - result.result.error is an
                # ErrorResponse wrapper, not the error itself; see
                # _serialize_batch_result_error()'s own docstring. Now
                # logs the FULL serialized error (truncated) for the
                # first _ERRORED_DETAIL_LIMIT results, then one summary
                # line for the rest, counted by (inner) error type. v6
                # packed requests: the WHOLE request errored, so every
                # one of its own entrants is a failure, not just one.
                err = getattr(result.result, "error", None)
                err_type = _batch_result_error_type(err)
                for ticker in entrants_map:
                    failed += 1
                    if is_prescore_pack:
                        prescore_failed += 1
                    if is_qos_pack:
                        qos_failed += 1
                    if is_ncu_pack:
                        ncu_failed += 1
                    errored_count += 1
                    failure_reasons.append((ticker, err_type, entrants_map[ticker].get("most_recent_quarter"), pack_schema_mode))
                    if errored_count <= _ERRORED_DETAIL_LIMIT:
                        detail = _serialize_batch_result_error(err)
                        log(f"[top100] {ticker}: batch result errored #{errored_count} - {detail}")
                    else:
                        errored_rest_type_counts[err_type] = errored_rest_type_counts.get(err_type, 0) + 1
                _log_request_diagnostic(log, result.custom_id, list(entrants_map.keys()),
                                         items_returned=0, stop_reason=None,
                                         output_tokens=None, blank=False)
                continue
            if result.result.type != "succeeded":
                for ticker in entrants_map:
                    failed += 1
                    if is_prescore_pack:
                        prescore_failed += 1
                    if is_qos_pack:
                        qos_failed += 1
                    if is_ncu_pack:
                        ncu_failed += 1
                    failure_reasons.append((ticker, result.result.type, entrants_map[ticker].get("most_recent_quarter"), pack_schema_mode))
                    log(f"[top100] {ticker}: batch result {result.result.type}, skipped")
                _log_request_diagnostic(log, result.custom_id, list(entrants_map.keys()),
                                         items_returned=0, stop_reason=None,
                                         output_tokens=None, blank=False)
                continue
            msg = result.result.message
            text = next((b.text for b in msg.content if b.type == "text"), "")
            # v6 packed requests: usage is counted ONCE per RESULT
            # (i.e. once per up-to-5-company request) regardless of how
            # many of its own entrants actually parsed below - this is
            # exactly how it's billed, and the real saving mechanism of
            # the pack (see TOP100_COMPANIES_PER_REQUEST's own comment).
            total_input_tokens += getattr(msg.usage, "input_tokens", 0) or 0
            total_output_tokens += getattr(msg.usage, "output_tokens", 0) or 0
            # Honest cost accounting (1 Oct 2026, owner-directed): these
            # two were never read before this - see CACHE_WRITE_
            # MULTIPLIER's own module-level comment for the root cause
            # this fixes.
            total_cache_creation_tokens += getattr(msg.usage, "cache_creation_input_tokens", 0) or 0
            total_cache_read_tokens += getattr(msg.usage, "cache_read_input_tokens", 0) or 0
            if is_prescore_pack:
                prescore_input_tokens += getattr(msg.usage, "input_tokens", 0) or 0
                prescore_output_tokens += getattr(msg.usage, "output_tokens", 0) or 0
                prescore_cache_creation_tokens += getattr(msg.usage, "cache_creation_input_tokens", 0) or 0
                prescore_cache_read_tokens += getattr(msg.usage, "cache_read_input_tokens", 0) or 0
            if is_qos_pack:
                qos_input_tokens += getattr(msg.usage, "input_tokens", 0) or 0
                qos_output_tokens += getattr(msg.usage, "output_tokens", 0) or 0
                qos_cache_creation_tokens += getattr(msg.usage, "cache_creation_input_tokens", 0) or 0
                qos_cache_read_tokens += getattr(msg.usage, "cache_read_input_tokens", 0) or 0
            if is_ncu_pack:
                ncu_input_tokens += getattr(msg.usage, "input_tokens", 0) or 0
                ncu_output_tokens += getattr(msg.usage, "output_tokens", 0) or 0
                ncu_cache_creation_tokens += getattr(msg.usage, "cache_creation_input_tokens", 0) or 0
                ncu_cache_read_tokens += getattr(msg.usage, "cache_read_input_tokens", 0) or 0
            _degenerate_tickers = set()
            _request_blank_tickers = set()
            _matched_by = {}
            try:
                parsed_by_ticker = _parse_response_json(
                    text, expected_tickers=list(entrants_map.keys()), log=log,
                    degenerate_out=_degenerate_tickers, matched_by_out=_matched_by,
                    request_label=result.custom_id,
                    request_blank_out=_request_blank_tickers,
                    existing_failures=_existing_failures)
            except Exception as e:
                # Request-level parse failure (malformed/missing
                # "companies" array) - every entrant THIS request
                # carried failed, not just one.
                for ticker in entrants_map:
                    failed += 1
                    if is_prescore_pack:
                        prescore_failed += 1
                    if is_qos_pack:
                        qos_failed += 1
                    if is_ncu_pack:
                        ncu_failed += 1
                    failure_reasons.append((ticker, f"parse_error: {e}", entrants_map[ticker].get("most_recent_quarter"), pack_schema_mode))
                log(f"[top100] batch result for {sorted(entrants_map)}: could not parse, skipped ({e})")
                continue
            if _request_blank_tickers:
                blank_request_ids.append(result.custom_id)
            try:
                _raw_companies = json.loads(text).get("companies")
            except Exception:
                _raw_companies = None
            _log_request_diagnostic(
                log, result.custom_id, list(entrants_map.keys()),
                items_returned=len(_raw_companies) if isinstance(_raw_companies, list) else 0,
                stop_reason=getattr(msg, "stop_reason", None),
                output_tokens=getattr(msg.usage, "output_tokens", None),
                blank=bool(_request_blank_tickers) or (
                    isinstance(_raw_companies, list)
                    and _whole_response_is_degenerate(_raw_companies, list(entrants_map.keys()))
                ),
            )
            prompt_params = _request_params([
                {"ticker": t, "company_name": t, "sector": None} for t in entrants_map
            ], schema_mode=pack_schema_mode)
            for ticker, entrant_info in entrants_map.items():
                if ticker in _request_blank_tickers:
                    # A1 (5 Oct 2026, owner-directed): a whole-blank
                    # request is never a strike against the companies
                    # inside it - always recorded as its own "request_
                    # blank" failure reason, NEVER fed to _save_
                    # degenerate_as_not_rated() regardless of how many
                    # consecutive request_blank attempts this ticker
                    # already carries (that NOT-RATED path is
                    # TOP100_DEGENERATE_ACCEPT_ATTEMPTS's alone, for the
                    # genuine per-item degenerate case below). _unscored_
                    # tickers()'s own _failure_exhausted() helper is what
                    # eventually stops retrying after TOP100_REQUEST_
                    # BLANK_MAX_RETRIES - this function only records the
                    # failure, it never stops retrying by itself.
                    failed += 1
                    if is_prescore_pack:
                        prescore_failed += 1
                    if is_qos_pack:
                        qos_failed += 1
                    if is_ncu_pack:
                        ncu_failed += 1
                    failure_reasons.append((ticker, "request_blank", entrant_info.get("most_recent_quarter"), pack_schema_mode))
                    continue
                if ticker in _degenerate_tickers:
                    # Degenerate-response guard (3 Oct 2026, owner-
                    # directed): a sentinel-filled template (all ten
                    # dimension scores identical, every free-text field
                    # empty), not a real judgement - never saved as a
                    # score. Accepted as NOT RATED only on the SECOND
                    # consecutive degenerate attempt (the stored failure
                    # reason was already "degenerate_response" coming
                    # into this run); otherwise recorded as a failure
                    # and retried next batch, same retry window as every
                    # other failure reason.
                    _prior = _existing_failures.get(ticker)
                    if _prior and _prior.get("reason") == "degenerate_response":
                        _save_degenerate_as_not_rated(
                            ticker, entrant_info, state, prompt_params, text,
                            matched_by=_matched_by.get(ticker), schema_mode=pack_schema_mode, log=log)
                        saved += 1
                        if is_prescore_pack:
                            prescore_saved += 1
                        if is_qos_pack:
                            qos_saved += 1
                        if is_ncu_pack:
                            ncu_saved += 1
                    else:
                        failed += 1
                        if is_prescore_pack:
                            prescore_failed += 1
                        if is_qos_pack:
                            qos_failed += 1
                        if is_ncu_pack:
                            ncu_failed += 1
                        failure_reasons.append((ticker, "degenerate_response", entrant_info.get("most_recent_quarter"), pack_schema_mode))
                        log(f"[top100] {ticker}: degenerate response (sentinel-filled template) - "
                            "not saved, will retry")
                    continue
                if ticker not in parsed_by_ticker:
                    # Per-ticker failure isolation (the task's own
                    # explicit requirement): this one entrant's own item
                    # was missing from (or malformed within) the packed
                    # response - the other entrants in the same request,
                    # already in parsed_by_ticker, are saved below exactly
                    # as if nothing had gone wrong.
                    failed += 1
                    if is_prescore_pack:
                        prescore_failed += 1
                    if is_qos_pack:
                        qos_failed += 1
                    if is_ncu_pack:
                        ncu_failed += 1
                    failure_reasons.append((ticker, "missing_from_response", entrant_info.get("most_recent_quarter"), pack_schema_mode))
                    log(f"[top100] {ticker}: missing from packed batch response, skipped")
                    continue
                (dims, not_rated, inversion_scenario, inversion_severity, current_headwind,
                 market_structure, market_structure_comment,
                 one_foot_hurdle, one_foot_comment,
                 munger_quality, munger_comment, big_wave, big_wave_comment) = parsed_by_ticker[ticker]
                top100_store.save_score(
                    ticker=ticker, quarter=entrant_info.get("score_key"), model=state["model"],
                    rubric_version=RUBRIC_VERSION, dims=dims, not_rated=not_rated,
                    most_recent_quarter=entrant_info.get("most_recent_quarter"),
                    inversion_scenario=inversion_scenario, inversion_severity=inversion_severity,
                    current_headwind=current_headwind,
                    market_structure=market_structure, market_structure_comment=market_structure_comment,
                    one_foot_hurdle=one_foot_hurdle, one_foot_comment=one_foot_comment,
                    munger_quality=munger_quality, munger_comment=munger_comment,
                    big_wave=big_wave, big_wave_comment=big_wave_comment,
                    matched_by=_matched_by.get(ticker),
                    prompt=json.dumps(prompt_params), raw_response=text,
                    schema_mode=pack_schema_mode,
                    headwind_news=entrant_info.get("headwind_news"),
                )
                top100_store.clear_score_failure(ticker, state["model"], RUBRIC_VERSION)
                saved += 1
                if is_prescore_pack:
                    prescore_saved += 1
                if is_qos_pack:
                    qos_saved += 1
                if is_ncu_pack:
                    ncu_saved += 1
    except Exception as e:
        # Audit fix A1 / Fable finding T1 (10 Oct 2026): a stream
        # exception (e.g. a dropped connection partway through
        # client.messages.batches.results()) must be treated like a
        # retrieve() failure - log and return, never fall through to
        # record_score_failure()/clear_batch_state() below. Falling
        # through would wrongly mark whatever tickers happened to be
        # mid-loop as failed, AND discard the in-flight batch's own
        # custom_id_map entirely, leaving nothing for a re-poll to
        # retry for every entrant the stream never reached - while any
        # ticker that WAS fully parsed before the interruption already
        # had its real score saved above and is untouched by this
        # early return.
        log(f"[top100] batch result retrieval failed partway through: {e}")
        return None

    for ticker, reason, mrq, _sm in failure_reasons:
        top100_store.record_score_failure(ticker, state["model"], RUBRIC_VERSION, reason, most_recent_quarter=mrq, schema_mode=_sm)

    if errored_rest_type_counts:
        breakdown = ", ".join(f"{t}: {c}" for t, c in sorted(errored_rest_type_counts.items()))
        log(
            f"[top100] {sum(errored_rest_type_counts.values())} more errored result(s) "
            f"beyond the first {_ERRORED_DETAIL_LIMIT} shown above, by error type - {breakdown}"
        )

    top100_store.clear_batch_state()
    cost = estimate_batch_cost_usd(
        total_input_tokens, total_output_tokens,
        total_cache_creation_tokens, total_cache_read_tokens,
    )
    log(f"[top100] batch {state['batch_id']} ingested: {saved} scored, {failed} failed - "
        f"in {total_input_tokens:,} / cache-write {total_cache_creation_tokens:,} / "
        f"cache-read {total_cache_read_tokens:,} / out {total_output_tokens:,} tokens, "
        f"est. ${cost:.4f} (batch-priced)")
    log(f"[top100] batch {state['batch_id']}: {total_requests} requests, "
        f"{len(blank_request_ids)} blank (ids {', '.join(blank_request_ids)}), "
        f"{saved} scored, {failed} failed")

    # Top 200 pre-scoring promo (11 Oct 2026, Director-directed,
    # Andrew's go, instruction_prescoring_promo.md): fires only when
    # THIS batch actually carried at least one pre-score-tagged pack
    # (prescore_saved/prescore_failed are both 0 on every ordinary
    # night, so this is a no-op then). The real, ingest-time cost of
    # exactly those packs - never the pre-submission estimate, never
    # anything from a normal entrant's own pack - is persisted via
    # top100_store.add_prescore_actual_cost() (the store, not memory,
    # per the instruction's own explicit rule) BEFORE being read back
    # for the cumulative total this line reports, so the figure shown
    # already includes tonight's own spend.
    if prescore_saved or prescore_failed:
        prescore_cost = estimate_batch_cost_usd(
            prescore_input_tokens, prescore_output_tokens,
            prescore_cache_creation_tokens, prescore_cache_read_tokens,
        )
        top100_store.add_prescore_actual_cost(prescore_cost)
        _prescore_cumulative = top100_store.get_prescore_cumulative_cost()
        _prescore_budget = prescore_budget_usd() or 0.0
        log(f"[prescore] ingested: {prescore_saved} scored, {prescore_failed} failed, "
            f"actual ${prescore_cost:.2f}; cumulative ${_prescore_cumulative:.2f} "
            f"of ${_prescore_budget:.2f}")

    # TASK 46 (Director-directed, 12 Nov 2026): fires only when THIS
    # batch actually carried at least one quality-on-sale-tagged pack
    # (qos_saved/qos_failed are both 0 on every night with nothing
    # queued for this feature). The real, ingest-time cost of exactly
    # those packs - never the pre-submission estimate - per the
    # Director's own exact requested format: "scored N, cost $X". No
    # cumulative/budget tracker, unlike prescore above - the Director's
    # own explicit choice was NOT to commingle this with that separate
    # $-budget feature, and never asked for one of its own here either.
    if qos_saved or qos_failed:
        qos_cost = estimate_batch_cost_usd(
            qos_input_tokens, qos_output_tokens,
            qos_cache_creation_tokens, qos_cache_read_tokens,
        )
        log(f"[quality_on_sale] scored {qos_saved}, cost ${qos_cost:.2f} "
            f"({qos_failed} failed)")

    # TASK 48 part B (Director-directed, 12 Nov 2026): fires only when
    # THIS batch actually carried at least one near-cut-off-tagged pack
    # (ncu_saved/ncu_failed are both 0 on every night with nothing
    # queued for this feature) - same "real ingest-time cost, no
    # cumulative/budget tracker" convention as quality-on-sale above.
    if ncu_saved or ncu_failed:
        ncu_cost = estimate_batch_cost_usd(
            ncu_input_tokens, ncu_output_tokens,
            ncu_cache_creation_tokens, ncu_cache_read_tokens,
        )
        log(f"[near_cutoff] scored {ncu_saved}, cost ${ncu_cost:.2f} "
            f"({ncu_failed} failed)")

    # COMMIT 4 of instruction_top200_unrated_and_blank_replies_combined.md
    # (5 Oct 2026, Director-directed): schema_mode + packed/solo split
    # for THIS batch, derived straight from custom_id_map (not from the
    # per-result loop above, so it's unaffected by any result that
    # errored or was skipped before reaching that loop's own counters).
    _schema_mode_counts = {}
    _packed_packs, _solo_packs = 0, 0
    for _entry in custom_id_map.values():
        if not isinstance(_entry, dict):
            continue
        _sm = _entry.get("schema_mode", "legacy")
        _schema_mode_counts[_sm] = _schema_mode_counts.get(_sm, 0) + 1
        _pack_entrants = _entry.get("entrants") or {}
        if len(_pack_entrants) == 1:
            _solo_packs += 1
        elif len(_pack_entrants) > 1:
            _packed_packs += 1
    log(f"[top100] batch {state['batch_id']}: schema_mode "
        f"{', '.join(f'{m}: {c}' for m, c in sorted(_schema_mode_counts.items()))} "
        f"({_packed_packs} packed request(s), {_solo_packs} solo request(s))")
    try:
        top100_store.record_ingest_cost(
            batch_id=state["batch_id"], scored=saved, failed=failed,
            input_tokens=total_input_tokens, cache_creation_tokens=total_cache_creation_tokens,
            cache_read_tokens=total_cache_read_tokens, output_tokens=total_output_tokens,
            cost_usd=cost, custom_id_map=custom_id_map,
        )
    except Exception as e:
        log(f"[top100] could not record ingest cost log: {e}")
    if saved == 0 and failed > 0:
        # Audit fixes, Commit 1 (30 Sep 2026, owner-directed): the
        # resubmit-loop fix's own log line - _run_top100_poll (scheduler_
        # engine.py) reads "saved"/"scored" == 0 from this function's
        # return value to decide NOT to resubmit; this line explains why,
        # right where the ingest summary above it already is.
        sample = ", ".join(f"{t}: {r}" for t, r, _mrq, _sm in failure_reasons[:3])
        log(f"[top100] batch {state['batch_id']}: 0 scored, {failed} failed - "
            f"NOT resubmitting (reason sample: {sample})")
    # COMMIT 1 of instruction_top200_unrated_and_blank_replies_combined.md
    # (5 Oct 2026, Director-directed): "after every ingest" half of the
    # task's own coverage log line, plus the zeros breakdown (ingest-
    # only, since dimension zero-counts only change when scores change).
    # Against the CURRENT pool+extension (not just tonight's entrants) -
    # the task's own "for the current selection" framing.
    _coverage_rows = top100_store.current_pool() + top100_store.current_asx_extension()
    _log_coverage(_coverage_rows, log=log)
    _log_zeros_breakdown(_coverage_rows, log=log)
    # COMMIT 5 of instruction_top200_unrated_and_blank_replies_combined.md
    # (5 Oct 2026, Director-directed): the dry run's own one log line,
    # "after each ingest" - see _log_partial_rating_dry_run()'s own
    # docstring. Read-only, no write, never raises.
    _log_partial_rating_dry_run(log=log)
    return {"saved": saved, "scored": saved, "failed": failed,
            "input_tokens": total_input_tokens, "output_tokens": total_output_tokens,
            "cache_creation_tokens": total_cache_creation_tokens,
            "cache_read_tokens": total_cache_read_tokens,
            "cost_usd": cost}


# -----------------------------------------------------------------
# Resubmission pause (3 Oct 2026, owner-directed, resubmission-loop
# investigation): the 2 Oct 23:00 UTC run packed 215 companies into 43
# requests and came back with 146 scored / 69 "missing from packed
# batch response" - 146 ~ 29*5 suggests whole REQUESTS (not individual
# tickers) came back empty, a pattern _unscored_tickers()'s own 24h/3-
# attempt failure memory (TOP100_FAILURE_RETRY_HOURS/_MAX_ATTEMPTS)
# doesn't fully protect against: those 69 tickers have only ONE failure
# attempt recorded, so a nightly run roughly 24h later would become
# eligible to resubmit them again automatically, before the root cause
# is understood. This is a SEPARATE, explicit, admin-togglable hold -
# a marker file on the same Railway volume every other one-off/
# singleton marker in this module already lives on (see _batch_01xa_
# diagnostic_marker_path()/_pool_expansion_v200_marker_path() just
# below for the identical pattern) - rather than an env var, so the
# owner can flip it from the Admin Dashboard without a redeploy.
# -----------------------------------------------------------------

def _resubmit_pause_marker_path():
    base = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)
    return os.path.join(base, ".top100_resubmit_paused")


def is_resubmit_paused():
    """Default OFF (no marker file) - see set_resubmit_paused()."""
    return os.path.exists(_resubmit_pause_marker_path())


def _resubmit_pause_v1_set_marker_path():
    base = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)
    return os.path.join(base, ".top100_resubmit_pause_v1_set_done")


def set_resubmit_pause_on_this_deploy_once(log=print):
    """One-off, marker-guarded boot action (3 Oct 2026, owner-directed) -
    same "never allowed to stop the site serving" pattern every other
    one-off cleanup in this module already uses (see diagnose_batch_
    01xa_once()/seed_pool_presence_for_v6_once() just below). Owner's
    own explicit instruction: "SET IT ON in this commit's deploy (via
    the marker, not an env var)" - this is the ONE time the pause marker
    gets written automatically rather than by an owner click. Guarded by
    its OWN marker (distinct from is_resubmit_paused()'s own marker) so
    it fires exactly once, on the first boot after THIS deploy, and
    never re-enables the pause on a later boot even after the owner has
    since turned it back off via the Admin Dashboard toggle."""
    marker = _resubmit_pause_v1_set_marker_path()
    if os.path.exists(marker):
        return
    set_resubmit_paused(True, log=log)
    try:
        with open(marker, "w") as f:
            f.write(datetime.now(timezone.utc).isoformat())
    except OSError as e:
        log(f"[top100] could not write resubmit-pause-v1-set marker: {e}")


def set_resubmit_paused(paused, log=print):
    """Admin Dashboard toggle. Writing the marker (paused=True) holds
    back ONLY the resubmission case described in submit_nightly_batch()
    - newcomers and results-driven re-scores (_unscored_tickers()'s own
    "new_results"/"age" reasons that AREN'T also shadowed by a failure
    record) are never affected, regardless of this flag."""
    marker = _resubmit_pause_marker_path()
    try:
        if paused:
            with open(marker, "w") as f:
                f.write(datetime.now(timezone.utc).isoformat())
        else:
            if os.path.exists(marker):
                os.remove(marker)
    except OSError as e:
        log(f"[top100] could not {'set' if paused else 'clear'} resubmission pause marker: {e}")
        raise
    log(f"[top100] resubmission pause {'ENABLED' if paused else 'disabled'} by owner")


def _resubmit_pause_v2_release_marker_path():
    base = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)
    return os.path.join(base, ".top100_resubmit_pause_v2_release_done")


def release_resubmit_pause_on_this_deploy_once(log=print):
    """One-off, marker-guarded boot action (3 Oct 2026, owner-directed,
    degenerate-response guard task item 6) - mirrors set_resubmit_
    pause_on_this_deploy_once() above, in reverse: that hook turned the
    pause ON for the ticker-echo-fix deploy so no bad retries went out
    while the parsing fix landed; the degenerate-response guard +
    retroactive sweep in THIS deploy is the owner-approved release
    point, so this hook turns the pause back OFF automatically - the
    owner doesn't have to touch the Admin Dashboard toggle to let
    tonight's cleared/unmatched tickers go back out.

    Guarded by its OWN marker (distinct from both is_resubmit_paused()'s
    own marker and set_resubmit_pause_on_this_deploy_once()'s "v1"
    marker) so it fires exactly once, on the first boot after THIS
    deploy, and is NEVER re-applied on a later boot - if the owner
    re-pauses resubmission later for their own reasons, this hook must
    never silently clear that pause again."""
    marker = _resubmit_pause_v2_release_marker_path()
    if os.path.exists(marker):
        return
    set_resubmit_paused(False, log=log)
    log("[top100] resubmission pause: OFF (owner-approved release of retries)")
    try:
        with open(marker, "w") as f:
            f.write(datetime.now(timezone.utc).isoformat())
    except OSError as e:
        log(f"[top100] could not write resubmit-pause-v2-release marker: {e}")


# -----------------------------------------------------------------
# Degenerate-response sweep (3 Oct 2026, owner-directed) - retroactive,
# one-off, marker-guarded clean-up of v6 rows already saved from a
# sentinel-filled template (see _is_degenerate_item()'s own docstring
# for the live evidence) - CL/WDAY/DUOL/RRL.AX are expected among the
# tickers it clears. Same "one file per one-off, never allowed to stop
# the site serving" convention as every other boot-time one-off in
# this module (set_resubmit_pause_on_this_deploy_once()/seed_pool_
# presence_for_v6_once() elsewhere here) - fires once, ever, never
# again on a later deploy (unlike the resubmit-pause marker, this is a
# one-time data clean-up, not a per-deploy policy switch).
# -----------------------------------------------------------------

def _is_degenerate_stored_row(score_row):
    """Same test as _is_degenerate_item() (see that function's own
    docstring), reapplied to an ALREADY-STORED score_row (top100_
    store.get_score()/latest_scores_for_model()'s own shape - `dims`
    a dict, score already sentinel-mapped to None for the wire's 0) -
    for the retroactive sweep, which has no raw wire item to re-parse,
    only what was actually persisted."""
    dims = score_row.get("dims") or {}
    if set(dims.keys()) != set(DIMENSION_KEYS):
        return False
    scores = [(dims.get(k) or {}).get("score") for k in DIMENSION_KEYS]
    if len(set(scores)) != 1:
        return False
    if any(str((dims.get(k) or {}).get("justification") or "").strip() for k in DIMENSION_KEYS):
        return False
    for field in _DEGENERATE_FREE_TEXT_FIELDS:
        if str(score_row.get(field) or "").strip():
            return False
    return True


def _degenerate_sweep_marker_path():
    base = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)
    return os.path.join(base, ".top100_degenerate_sweep_v1_done")


def run_degenerate_sweep_once(model=MODEL_TOP100, log=print):
    """One-off, marker-guarded boot action: scans every stored v6 score
    row (top100_store.latest_scores_for_model()) for the degenerate
    pattern (_is_degenerate_stored_row()) and, for each match, deletes
    the row (top100_store.delete_score()) and records a "degenerate_
    response" failure for it (top100_store.record_score_failure()) so
    it's picked up and re-sent by _unscored_tickers() in the next
    batch, alongside the 69 unmatched tickers from the same incident.
    Idempotent by construction - run twice with nothing new matching
    (either because the first run already cleared everything, or
    because the marker already short-circuits it), logs "found 0
    matching rows" rather than re-clearing anything. Never raises -
    any failure here is logged and otherwise swallowed, same as every
    other one-off boot hook in this module (this must never be allowed
    to stop the site serving)."""
    marker = _degenerate_sweep_marker_path()
    if os.path.exists(marker):
        return
    cleared = []
    try:
        rows = top100_store.latest_scores_for_model(model, RUBRIC_VERSION)
        for ticker, row in rows.items():
            if _is_degenerate_stored_row(row):
                top100_store.delete_score(ticker, row["quarter"], model, RUBRIC_VERSION)
                top100_store.record_score_failure(
                    ticker, model, RUBRIC_VERSION, "degenerate_response",
                    most_recent_quarter=row.get("most_recent_quarter"))
                cleared.append(ticker)
    except Exception as e:
        log(f"[top100] degenerate sweep failed, will not retry automatically: {e}")
        return
    try:
        with open(marker, "w") as f:
            f.write(datetime.now(timezone.utc).isoformat())
    except OSError as e:
        log(f"[top100] could not write degenerate-sweep marker: {e}")
    if cleared:
        log(f"[top100] degenerate sweep: cleared {len(cleared)} v6 rows: {', '.join(sorted(cleared))}")
    else:
        log("[top100] degenerate sweep: found 0 matching v6 rows")


def _request_blank_strike_conversion_marker_path():
    base = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)
    return os.path.join(base, ".top100_request_blank_strike_conversion_v1_done")


def run_request_blank_strike_conversion_once(model=MODEL_TOP100, log=print):
    """One-off, marker-guarded boot action (A1, 5 Oct 2026, owner-
    directed): converts every CURRENTLY-STORED "degenerate_response"
    failure row under (model, RUBRIC_VERSION) to the new "request_
    blank" reason (top100_store.convert_score_failure_reason()), so a
    ticker that already carries one such strike from a whole-blank
    request (the ~23 from 4 Oct) cannot be pushed to NOT RATED by a
    second blank request tonight - TOP100_DEGENERATE_ACCEPT_ATTEMPTS's
    own NOT-RATED path only ever fires for the "degenerate_response"
    reason now (see poll_and_ingest_batch()'s own branch order), so
    converting the stored reason is what actually defuses it.

    Identification method (see this commit's own report for the full
    disclosure): top100_store's score_failures table has no per-
    request/matched_by metadata - it cannot tell a strike that came
    from a genuine per-item degenerate response apart from one that
    came from a whole-blank request by ticker name alone. This sweep
    is therefore BLANKET, not surgical: every stored "degenerate_
    response" row is converted, not just the ~23 from 4 Oct. This is
    safe in only one direction - it can only ever grant a ticker MORE
    retries before any acceptance decision, never fewer, and never
    turns a ticker that would NOT have been accepted into one that
    would - so a row that happened to be a genuine per-item degenerate
    strike simply gets one extra retry cycle under its new reason
    rather than being accepted on its very next consecutive failure,
    which is strictly more lenient, never less safe, for the owner's
    own stated risk preference in this instruction's evidence section.

    Idempotent by construction (same pattern as run_degenerate_sweep_
    once() right above) - run twice with nothing left to convert, logs
    "found 0 matching rows". Never raises - any failure here is logged
    and otherwise swallowed, same as every other one-off boot hook in
    this module."""
    marker = _request_blank_strike_conversion_marker_path()
    if os.path.exists(marker):
        return
    converted = []
    try:
        converted = top100_store.convert_score_failure_reason(
            model, RUBRIC_VERSION, "degenerate_response", "request_blank")
    except Exception as e:
        log(f"[top100] request_blank strike conversion failed, will not retry automatically: {e}")
        return
    try:
        with open(marker, "w") as f:
            f.write(datetime.now(timezone.utc).isoformat())
    except OSError as e:
        log(f"[top100] could not write request-blank-strike-conversion marker: {e}")
    if converted:
        log(f"[top100] request_blank strike conversion: converted {len(converted)} "
            f"degenerate_response row(s) to request_blank: {', '.join(sorted(converted))}")
    else:
        log("[top100] request_blank strike conversion: found 0 matching rows")


# Audit fix B1 / Fable finding T4 (10 Oct 2026): how long after a
# submitting-marker's own `attempted_at` timestamp a batch found by
# batches.list() can still count as "the one that attempt created" -
# a small backward tolerance for clock skew between this process and
# Anthropic's own server, never a real window a GENUINE later batch
# could fall inside (batches.create() calls from this codebase are
# always for a single process at a time, one in-flight batch).
_SUBMIT_RECONCILE_SKEW_SECONDS = 5


def _batch_request_total(batch):
    """Sum of a MessageBatch's own request_counts fields (processing/
    succeeded/errored/canceled/expired) - the anthropic SDK's
    MessageBatchRequestCounts has no literal `.total` attribute, but
    its own docstring guarantees "the sum of all values always matches
    the total number of requests in the batch." Used by _reconcile_
    submitting_marker()'s own request-count corroboration (audit fix
    B1 follow-up / Director-directed, 10 Oct 2026) - see that
    function's own docstring. getattr(..., 0) so an SDK field rename
    degrades to "doesn't match" (never adopts) rather than raising."""
    rc = getattr(batch, "request_counts", None)
    if rc is None:
        return 0
    return sum(getattr(rc, field, 0) or 0 for field in
               ("processing", "succeeded", "errored", "canceled", "expired"))


def _reconcile_submitting_marker(marker, log=print):
    """Resolves a submitting-marker left behind by a create() call
    whose outcome was never learned (B1/T4 - see submit_nightly_
    batch()'s own comment at its create() call). Lists recent batches
    and looks for one created at/after the marker's own attempted_at
    timestamp (minus a small clock-skew tolerance) - max_retries=0
    means at most one real attempt was ever made, so a batch found
    there IS the one that attempt created, and is adopted as this
    process's own in-flight batch rather than risking a duplicate
    submission. Returns the adopted batch's id, or None if no
    matching batch was found (the earlier create() call never reached
    the server at all) - in that case the marker is cleared and it is
    safe for the caller to submit fresh. On its OWN failure (batches.
    list() itself unreachable), the marker is left untouched and None
    is returned - never guess, try reconciling again next time.

    Director-directed follow-up (10 Oct 2026): the time-window test
    alone can't rule out a DIFFERENT batch (e.g. a manually-submitted
    one, or an unrelated process's own batch landing in the same
    20-row listing) that merely happens to have been created at/after
    attempted_at - unlikely with one process at a time, but not
    provably impossible. Now ALSO requires the candidate batch's own
    request count (_batch_request_total()) to equal len(marker[
    "custom_id_map"]) - the exact number of requests THIS attempt's
    own create() call would have submitted - before adopting it. A
    time-window match whose count disagrees is treated as no match at
    all (kept searching the rest of the list, never adopted)."""
    try:
        import anthropic
        client = anthropic.Anthropic()
        recent = client.messages.batches.list(limit=20)
    except Exception as e:
        # TASK 80 (27 Nov 2026) - see ai_auth_state.py's own docstring.
        status = ai_auth_state.auth_error_status(e)
        if status is not None:
            ai_auth_state.record_failure("top100_reconcile", status, log=log)
        log(f"[top100] could not reconcile a pending batch submission ({e}) - "
            f"leaving the marker in place, will retry reconciling next time")
        return None
    ai_auth_state.record_success(log=log)
    try:
        attempted_at = datetime.fromisoformat(marker["attempted_at"])
    except Exception:
        attempted_at = None
    expected_count = len(marker.get("custom_id_map") or {})
    if attempted_at is not None:
        cutoff = attempted_at - timedelta(seconds=_SUBMIT_RECONCILE_SKEW_SECONDS)
        for batch in recent:
            if batch.created_at < cutoff:
                continue
            actual_count = _batch_request_total(batch)
            if actual_count != expected_count:
                log(f"[top100] candidate batch {batch.id} is in the right time window "
                    f"but its request count ({actual_count}) doesn't match this attempt's "
                    f"own ({expected_count}) - not a match, still searching")
                continue
            top100_store.save_batch_state(batch.id, marker["quarter"], marker["model"], marker["custom_id_map"])
            top100_store.clear_submitting_marker()
            log(f"[top100] reconciled a pending submission - batch {batch.id} from an "
                f"earlier attempt was found and adopted (never duplicated)")
            return batch.id
    top100_store.clear_submitting_marker()
    log("[top100] pending submission marker cleared - no matching batch ever reached "
        "the server, safe to submit")
    return None


def submit_nightly_batch(pool=None, model=MODEL_TOP100, log=print, force=False):
    """Phase 2 of every nightly run, called only when poll_and_ingest_
    batch() found nothing in flight (never both submit AND have a
    batch pending - one in-flight batch at a time, top100_store's own
    singleton row) - and, as of audit fixes Commit 2, also self-checks
    top100_store.get_batch_state() right at the top of this function
    (see that check's own comment below) so a caller that reaches here
    WITHOUT going through poll_and_ingest_batch() first - refresh_all()
    - can't bypass the guarantee either. Selects up to MAX_NIGHTLY_SCORES entrants that need
    scoring from `pool` (defaults to top100_store.current_pool() +
    current_asx_extension()), submits ONE Batches API request covering
    all of them, and persists the batch id + custom_id->entrant map.
    Returns None if there was nothing to submit, or the submitted
    batch's id.

    Results-driven Top 100 refresh (27 Sep 2026, owner-directed): this
    used to select entrants by "unscored for the current calendar
    quarter" and save every result under that one shared `quarter`
    string. Both are gone. Entrants now come from _unscored_tickers(),
    which returns [(row, reason), ...] where reason in ("new_or_rubric",
    "new_results", "age") - see that function's own docstring for the
    exact rule. Each entrant gets its OWN score key, computed HERE at
    submission time (via _score_key_for_entrant(), reason-aware - see
    its own docstring for why rule "age" must NEVER reuse the entrant's
    existing key) rather than at ingest time in poll_and_ingest_batch():
    the a/b/c reason is only available here, right after _unscored_
    tickers() computed it: poll_and_ingest_batch() runs later, possibly
    a full night later, against whatever the POOL looks like THEN, which
    may no longer match the reason this entrant was actually submitted
    for. The score key + most_recent_quarter travel from here to save
    time via custom_id_map (now {custom_id: {"ticker", "score_key",
    "most_recent_quarter"}} - see save_batch_state()'s own docstring for
    why its `quarter` column is now label-only), applied verbatim by
    poll_and_ingest_batch() when it calls save_score() - never
    recomputed there. Logs the reason-mix breakdown BEFORE submitting,
    every night (skipped for force=True - see below - since "every
    pooled company" has no a/b/c breakdown to report):
    "[top100] N to score tonight — new/rubric: a, new results: b,
    age>200d: c".

    force=True (SMALL FIX, 25 Sep 2026, owner-reported, extended 27 Sep
    2026 - refresh_all()'s own sole caller): submits the WHOLE pool
    regardless of whether a current-rubric score already exists,
    skipping the _unscored_tickers() filter entirely. Each entrant still
    gets its own score key, but via the NATURAL derivation only
    (_natural_score_key() - "RP<most_recent_quarter>"/"D<today>", no
    rule-(c)-style forcing) - an unchanged ticker naturally reproduces
    its existing key and upsert-overwrites it, which is the explicitly
    accepted behaviour for an EXPLICIT owner-initiated refresh (unlike
    the automatic nightly path, which must never silently overwrite a
    rule-(c) entrant's history - see _score_key_for_entrant()'s own
    docstring). save_score()'s own per-ticker UPSERT already only ever
    touches a ticker that actually SUCCEEDED in the batch (a failed/
    errored per-ticker result is simply never written - see poll_and_
    ingest_batch()'s own per-result branches), so this loses no failure-
    safety versus the old suffix-key trick this function's git history
    once used for the same purpose - that protection came from save_
    score()'s own gating, not from a separate cache key.

    ASX extension (Top 20 Australia guaranteed-twenty, 25 Sep 2026):
    when `pool` isn't explicitly passed, the default now ALSO includes
    top100_store.current_asx_extension() - so an ordinary nightly run
    (run_nightly() calls this with no `pool` arg) scores extension
    members exactly like pool members, same rubric/cache-key rules, no
    special-casing anywhere below this line. A caller that passes its
    own `pool` (refresh_all() does) controls this explicitly instead.

    Rising Stars queue (TASK 98, 10 Dec 2026): a ticker queued via
    rising_stars_store.queue_research_rescore() is injected as its own
    entrant (reason "rising_stars_queued") AFTER the one-off queue
    above - see that block's own comment for the full mechanism and why
    it needs its own queue rather than reusing top100_oneoff_queue.

    Audit fixes, Commit 1 (30 Sep 2026, owner-directed): a hard daily
    spend cap, checked right after `entrants` is known (so a batch that
    would push the day over either limit is refused before any request
    is built or sent) - TOP100_MAX_SUBMISSIONS_PER_UTC_DAY batches and
    TOP100_MAX_ENTRANTS_PER_UTC_DAY entrants, tracked in top100_store's
    top100_daily_submissions table, keyed by UTC date (so the cap
    resets cleanly at day rollover with no extra bookkeeping). force=
    True (refresh_all()'s owner button) bypasses the BATCH-COUNT check
    only - the ENTRANT check still applies even to a forced refresh,
    since that's the actual spend ceiling this guard exists to
    protect, not a "how many times a night" throttle. A rough pre-
    submission cost estimate (see _estimate_request_tokens()'s own
    docstring for why it's an estimate, not the billed figure) is
    logged right before the real submit call, regardless of force.

    v6 packed requests (1 Oct 2026, owner-directed): tonight's
    entrants are grouped into packs of up to TOP100_COMPANIES_PER_
    REQUEST before any request is built - see the packing block's own
    comment below for exactly how. custom_id_map's own per-custom_id
    value is now {"entrants": {ticker: {"score_key", "most_recent_
    quarter"}, ...}}, one dict per PACK rather than per company (see
    poll_and_ingest_batch()'s own docstring for how that's read back).

    Resubmission pause (3 Oct 2026, owner-directed): when is_resubmit_
    paused() is True, any entrant whose ONLY reason to appear in
    _unscored_tickers()'s own output is a prior failure now eligible to
    retry is held back here, before packing - see is_resubmit_paused()'s
    own module-level comment for why. force=True is unaffected (an
    explicit owner-initiated refresh)."""
    # Audit fixes, Commit 2 (30 Sep 2026, owner-directed, tonight_sequence_
    # v2 addendum): the "never both submit AND have a batch pending"
    # guarantee described above only holds when every caller reaches this
    # function through poll_and_ingest_batch()'s own "nothing in flight"
    # check - refresh_all() (the owner's "Refresh all" button) calls this
    # directly and never went through that check, so a Refresh-all fired
    # while the 23:00 UTC nightly's own batch was still in_progress could
    # double-submit: the first batch's custom_id_map gets overwritten by
    # save_batch_state()'s own singleton-row UPSERT, orphaning it - paid
    # for, but never ingested, since poll_and_ingest_batch() only ever
    # tracks the ONE row top100_batch_state holds. Checked here, inside
    # this function itself, so no caller (present or future) can bypass
    # it by skipping poll_and_ingest_batch() - force=True is NOT exempt:
    # the whole point is that a forced refresh is exactly the case that
    # was slipping past the old caller-side-only guarantee.
    in_flight = top100_store.get_batch_state()
    if in_flight is not None:
        log(f"[top100] batch {in_flight['batch_id']} still in progress - not submitting another")
        return None
    # Audit fix B1 / Fable finding T4 (10 Oct 2026): a prior call may
    # have attempted batches.create() and never learned the outcome
    # (process killed, network cut after the request reached the
    # server but before the response did) - its own "submitting"
    # marker (written just before ITS create() call, below) would
    # still be here. Reconcile against batches.list() before doing any
    # of THIS call's own work, so a real prior submission is adopted
    # rather than silently duplicated.
    _marker = top100_store.get_submitting_marker()
    if _marker is not None:
        _reconciled = _reconcile_submitting_marker(_marker, log=log)
        if _reconciled is not None:
            return _reconciled
        # else: confirmed no matching batch exists - the marker is
        # already cleared, safe to fall through and submit fresh.
    pool = (top100_store.current_pool() + top100_store.current_asx_extension()) if pool is None else pool
    if not pool:
        return None
    today = datetime.now(timezone.utc).date()
    if force:
        entrants = [(row, "forced") for row in pool][:MAX_NIGHTLY_SCORES]
    else:
        entrants = _unscored_tickers(pool, model)
        # Resubmission pause (3 Oct 2026, owner-directed) - see
        # is_resubmit_paused()'s own module-level comment. Holds back
        # ONLY an entrant whose reason is "new_or_rubric" (no score at
        # all under the current rubric) AND which also has a failure
        # row on file - i.e. its ONLY reason for appearing here is a
        # prior attempt that failed and is now eligible to retry
        # (either the 24h window passed, or it hasn't hit 3 attempts
        # yet - see _unscored_tickers()/_failure_blocks() above). A
        # genuinely brand-new entrant (no failure row at all - e.g.
        # every pooled ticker right after a rubric bump) is NEVER held
        # back by this, and neither is "new_results"/"age" (those have
        # a real existing score driving the resubmission, not a bare
        # retry).
        if is_resubmit_paused():
            failures = top100_store.score_failures_for_model(model, RUBRIC_VERSION)
            held = [
                (row, reason) for row, reason in entrants
                if reason == "new_or_rubric" and failures.get(row["ticker"]) is not None
            ]
            if held:
                held_tickers = {row["ticker"] for row, _ in held}
                entrants = [e for e in entrants if e[0]["ticker"] not in held_tickers]
                log(f"[top100] resubmission paused by owner: {len(held)} held "
                    f"({', '.join(sorted(held_tickers)[:10])}"
                    f"{', ...' if len(held_tickers) > 10 else ''})")
        entrants = entrants[:MAX_NIGHTLY_SCORES]
        # COMMIT 2 of instruction_top200_unrated_and_blank_replies_
        # combined.md (5 Oct 2026, Director-directed, "a failed company
        # is never stuck for good") - attempts reset the moment a
        # previously-exhausted failure becomes eligible again (an entry
        # in `entrants` can only exist for an exhausted ticker if
        # _unscored_tickers()'s own _failure_reentry_reason() just
        # fired for it - see that function's own docstring). Without
        # this, the very next failure would push attempts straight back
        # past the ticker's own exhaustion ceiling, re-exhausting it
        # immediately and defeating the whole point of re-entry.
        _failures_for_reset = top100_store.score_failures_for_model(model, RUBRIC_VERSION)
        _reentered_tickers = sorted(
            row["ticker"] for row, _reason in entrants
            if _failures_for_reset.get(row["ticker"]) is not None
            and _failure_exhausted(_failures_for_reset[row["ticker"]])
        )
        for _ticker in _reentered_tickers:
            top100_store.clear_score_failure(_ticker, model, RUBRIC_VERSION)
        if _reentered_tickers:
            log(f"[top100] re-entry: {len(_reentered_tickers)} previously exhausted "
                f"ticker(s) eligible again, attempts reset: {', '.join(_reentered_tickers)}")
    # TASK 66 (Director-directed, owner-approved, 16 Nov 2026): one-off
    # queued rescores (top100_store.queue_oneoff_rescore()) - a ticker
    # explicitly queued for tonight's batch regardless of its own
    # normal/age/rubric eligibility (e.g. OCL.AX, queued so the owner
    # can check its headwind-news-grounded result tomorrow - see
    # queue_ocl_ax_oneoff_rescore_once() below). Injected here, AFTER
    # the normal/force selection above and BEFORE the "nothing to
    # submit" early-return just below, so a queue-only night still
    # submits. Reuses the SAME `pool` rows (this function's own default
    # or an explicit caller-supplied pool) for ticker/sector/company_
    # name - a queued ticker outside tonight's pool is logged and
    # dropped rather than guessed at from any other source. A ticker
    # already present in `entrants` for its own normal reason is left
    # alone (not duplicated, not reason-overwritten) - the queue's only
    # job is to ADD a ticker that wouldn't otherwise be picked. The
    # queue is popped (claimed + cleared) unconditionally, even on a
    # force=True refresh, so a stale queued ticker never lingers across
    # nights once this function has had a chance to act on it.
    _oneoff_tickers = top100_store.pop_oneoff_queue()
    if _oneoff_tickers:
        _pool_by_ticker = {row["ticker"]: row for row in pool}
        _already_entrant_tickers = {row["ticker"] for row, _reason in entrants}
        _oneoff_added = []
        for _ticker in _oneoff_tickers:
            if _ticker in _already_entrant_tickers:
                continue
            _row = _pool_by_ticker.get(_ticker)
            if _row is None:
                log(f"[top100] one-off queue: {_ticker} not in tonight's pool - skipped")
                continue
            entrants.append((_row, "oneoff_queued"))
            _oneoff_added.append(_ticker)
        if _oneoff_added:
            log(f"[top100] one-off queue: {', '.join(_oneoff_added)} added to tonight's batch")
    # TASK 98 (Director-directed, 10 Dec 2026): the Rising Stars top-20
    # research-scoring queue (rising_stars_store.queue_research_
    # rescore(), populated by nightly_scan.run_rising_stars_job()'s own
    # item-1 block). A SEPARATE queue from the one-off queue just above
    # (not a reuse of top100_oneoff_queue) because a Rising Stars
    # entrant is typically OUTSIDE tonight's `pool` entirely (it's a
    # smaller/emerging name, not a Top 200 constituent) - this queue
    # carries its own company_name rather than requiring a `pool` row
    # to exist, so it's never silently dropped the way an out-of-pool
    # one-off ticker would be. Reuses the exact same "ADD a ticker that
    # wouldn't otherwise be picked, never duplicate, always pop-and-
    # clear" shape as the one-off queue above. Top 200's own normal/
    # force selection above this block is completely untouched - this
    # only ever ADDS entrants, never removes or reorders any.
    _rs_queued = rising_stars_store.pop_research_rescore_queue()
    if _rs_queued:
        _already_entrant_tickers = {row["ticker"] for row, _reason in entrants}
        _rs_added = []
        for _rs_entry in _rs_queued:
            _ticker = _rs_entry["ticker"]
            if _ticker in _already_entrant_tickers:
                continue
            _rs_row = {"ticker": _ticker, "company_name": _rs_entry.get("company_name"), "sector": None}
            entrants.append((_rs_row, "rising_stars_queued"))
            _rs_added.append(_ticker)
        if _rs_added:
            log(f"[top100] rising stars queue: {', '.join(_rs_added)} added to tonight's batch")
    if not entrants:
        log(f"[top100] every pooled company already scored under the current rubric for {model} "
            "- nothing to submit")
        return None

    daily = top100_store.get_daily_submission_state(today.isoformat())
    batches_over_cap = (not force) and daily["batches"] >= TOP100_MAX_SUBMISSIONS_PER_UTC_DAY
    entrants_over_cap = (daily["entrants"] + len(entrants)) > TOP100_MAX_ENTRANTS_PER_UTC_DAY
    if batches_over_cap or entrants_over_cap:
        log(f"[top100] daily submission cap reached ({daily['batches']}/{TOP100_MAX_SUBMISSIONS_PER_UTC_DAY} "
            f"batches, {daily['entrants']}/{TOP100_MAX_ENTRANTS_PER_UTC_DAY} entrants) - skipping")
        return None

    if not force:
        # TASK 66 (16 Nov 2026): counts.setdefault() rather than a fixed
        # 3-key dict, since `entrants` can now also carry an
        # "oneoff_queued" reason (the one-off queue block above) that
        # this breakdown was never meant to need its own bucket for -
        # it's folded into neither re-score nor newcomers below, just
        # counted toward the total.
        counts = {"new_or_rubric": 0, "new_results": 0, "age": 0}
        for _, reason in entrants:
            counts.setdefault(reason, 0)
            counts[reason] += 1
        # Newcomer persistence filter (1 Oct 2026, owner decision): the
        # deferred count is computed separately from `entrants` itself -
        # _unscored_tickers() already left these tickers out entirely
        # (see its own docstring), so this re-derives just the count,
        # for the log line and the Admin Dashboard panel only.
        deferred = _count_persistence_deferred(pool, model)
        log(f"[top100] {len(entrants)} to score tonight (re-score {counts['new_results'] + counts['age']}, "
            f"newcomers {counts['new_or_rubric']}, deferred (persistence) {deferred})")

    # Top 200 pre-scoring promo (11 Oct 2026, Director-directed,
    # Andrew's go, instruction_prescoring_promo.md): consulted ONLY on
    # the normal (not force=True) path - a forced manual refresh (the
    # owner's "Refresh all" button) is an explicit, owner-initiated
    # action that must never silently also spend promo budget. "Normal
    # nightly newcomers always go first" (the instruction's own
    # capacity rule) holds simply because `entrants` is already fully
    # resolved and capped by this point - prescore_entrants only ever
    # fills whatever capacity/budget room is left after that. See
    # _select_prescore_entrants()'s own docstring for the full rule
    # set; it never raises and returns [] whenever the feature is off,
    # so this line is a no-op (byte-identical to before this feature
    # existed) on every night it isn't configured.
    prescore_entrants = [] if force else _select_prescore_entrants(
        len(entrants), daily["entrants"], today, log=log)

    # TASK 46 (Director-directed, 12 Nov 2026): "Quality on sale"
    # scoring - its own independent category, consulted LAST (after
    # both normal entrants and prescore entrants have already claimed
    # their own capacity) - never on the force=True path (an explicit
    # owner-initiated refresh never also spends on this feature). See
    # _select_quality_on_sale_entrants()'s own docstring for the full
    # capacity/rubric-staleness rule; it never raises and returns []
    # whenever nothing qualifies or no room is left, so this line is a
    # no-op (byte-identical to today) on a night with nothing to queue.
    quality_on_sale_entrants = [] if force else _select_quality_on_sale_entrants(
        len(entrants) + len(prescore_entrants), daily["entrants"], today, log=log)

    # TASK 48 part B (Director-directed, 12 Nov 2026): "Near the cut-
    # off" scoring - its own, FOURTH independent category, consulted
    # LAST of all four (after normal, prescore, AND quality-on-sale
    # entrants have already claimed their own capacity) - never on the
    # force=True path. See _select_near_cutoff_entrants()'s own
    # docstring for the full capacity/rubric-staleness rule; it never
    # raises and returns [] whenever nothing qualifies or no room is
    # left, so this line is a no-op (byte-identical to today) on a
    # night with nothing to queue.
    near_cutoff_entrants = [] if force else _select_near_cutoff_entrants(
        len(entrants) + len(prescore_entrants) + len(quality_on_sale_entrants), daily["entrants"], today, log=log)

    # v6 packed requests (1 Oct 2026, owner-directed): group tonight's
    # entrants into packs of up to TOP100_COMPANIES_PER_REQUEST - one
    # Batches API Request per pack, not per company (the actual saving
    # mechanism - see that constant's own comment). The night's final
    # pack is simply smaller when len(entrants) doesn't divide evenly -
    # never padded with a dummy entrant, never dropped.
    #
    # A1 solo retry (5 Oct 2026, owner-directed): an entrant whose
    # CURRENT stored failure reason is "request_blank" is packed ALONE
    # (its own one-company request), never grouped with any other
    # entrant - this isolates the retry from whatever made the earlier
    # packed request come back blank, and tells us whether a single-
    # company request also comes back blank. Every other entrant is
    # packed exactly as before this commit.
    _failures_for_packing = top100_store.score_failures_for_model(model, RUBRIC_VERSION)
    _solo_tickers = {
        row["ticker"] for row, _reason in entrants
        if (_failures_for_packing.get(row["ticker"]) or {}).get("reason") == "request_blank"
    }
    solo_entrants = [e for e in entrants if e[0]["ticker"] in _solo_tickers]
    normal_entrants = [e for e in entrants if e[0]["ticker"] not in _solo_tickers]
    packs = [[e] for e in solo_entrants] + [
        normal_entrants[i:i + TOP100_COMPANIES_PER_REQUEST]
        for i in range(0, len(normal_entrants), TOP100_COMPANIES_PER_REQUEST)
    ]
    n_solo_packs = len(solo_entrants)
    n_packed_packs = len(packs) - n_solo_packs

    # Top 200 pre-scoring promo (11 Oct 2026): prescore_entrants get
    # their OWN, separate packs here - NEVER merged into `packs` above
    # - so every pack is either 100% normal or 100% pre-score. This is
    # what lets poll_and_ingest_batch() attribute a batch result's real
    # (ingest-time) token usage cleanly to one side or the other for
    # the promo budget, with no proportional-split guesswork; it does
    # NOT change each company's own request content at all - the exact
    # same TOP100_COMPANIES_PER_REQUEST pack size and solo-retry-for-
    # request_blank rule apply to both groups. custom_id_map tags each
    # pack with "is_prescore" below so poll_and_ingest_batch() can tell
    # them apart at ingest time.
    _prescore_solo_tickers = {
        row["ticker"] for row, _reason in prescore_entrants
        if (_failures_for_packing.get(row["ticker"]) or {}).get("reason") == "request_blank"
    }
    _prescore_solo = [e for e in prescore_entrants if e[0]["ticker"] in _prescore_solo_tickers]
    _prescore_normal = [e for e in prescore_entrants if e[0]["ticker"] not in _prescore_solo_tickers]
    prescore_packs = [[e] for e in _prescore_solo] + [
        _prescore_normal[i:i + TOP100_COMPANIES_PER_REQUEST]
        for i in range(0, len(_prescore_normal), TOP100_COMPANIES_PER_REQUEST)
    ]

    # TASK 46 (Director-directed, 12 Nov 2026): quality-on-sale entrants
    # get their OWN, separate packs too - a THIRD, fully independent
    # category, same "never merged into `packs`/prescore_packs, same
    # pack size/solo-retry rule" reasoning as the prescore block above.
    # custom_id_map tags each pack with "is_quality_on_sale" below so
    # poll_and_ingest_batch() can tell these apart from both normal AND
    # prescore packs at ingest time - never commingled with the
    # prescore $-budget tracker (the Director's own explicit choice).
    _qos_solo_tickers = {
        row["ticker"] for row, _reason in quality_on_sale_entrants
        if (_failures_for_packing.get(row["ticker"]) or {}).get("reason") == "request_blank"
    }
    _qos_solo = [e for e in quality_on_sale_entrants if e[0]["ticker"] in _qos_solo_tickers]
    _qos_normal = [e for e in quality_on_sale_entrants if e[0]["ticker"] not in _qos_solo_tickers]
    quality_on_sale_packs = [[e] for e in _qos_solo] + [
        _qos_normal[i:i + TOP100_COMPANIES_PER_REQUEST]
        for i in range(0, len(_qos_normal), TOP100_COMPANIES_PER_REQUEST)
    ]

    # TASK 48 part B (Director-directed, 12 Nov 2026): near-cut-off
    # entrants get their OWN, separate packs too - a FOURTH, fully
    # independent category, same "never merged into any other pack
    # group, same pack size/solo-retry rule" reasoning as the prescore/
    # quality-on-sale blocks above. custom_id_map tags each pack with
    # "is_near_cutoff" below so poll_and_ingest_batch() can tell these
    # apart from every other category at ingest time.
    _ncu_solo_tickers = {
        row["ticker"] for row, _reason in near_cutoff_entrants
        if (_failures_for_packing.get(row["ticker"]) or {}).get("reason") == "request_blank"
    }
    _ncu_solo = [e for e in near_cutoff_entrants if e[0]["ticker"] in _ncu_solo_tickers]
    _ncu_normal = [e for e in near_cutoff_entrants if e[0]["ticker"] not in _ncu_solo_tickers]
    near_cutoff_packs = [[e] for e in _ncu_solo] + [
        _ncu_normal[i:i + TOP100_COMPANIES_PER_REQUEST]
        for i in range(0, len(_ncu_normal), TOP100_COMPANIES_PER_REQUEST)
    ]

    # COMMIT 4 of instruction_top200_unrated_and_blank_replies_combined.md
    # (5 Oct 2026, Director-directed): read the switch ONCE for this
    # whole submission (not per-pack) - see top200_schema_mode()'s own
    # docstring for why it must not be re-read at ingest time.
    schema_mode = top200_schema_mode(log=log)

    est_input_tokens = sum(
        _estimate_request_tokens([
            {"ticker": row["ticker"], "company_name": row.get("company_name"), "sector": row.get("sector")}
            for row, _reason in pack
        ])
        for pack in packs
    )
    est_output_tokens = len(entrants) * _ESTIMATED_OUTPUT_TOKENS_PER_ENTRANT
    est_cost = estimate_batch_cost_usd(est_input_tokens, est_output_tokens)
    log(f"[top100] estimated cost for tonight's {len(entrants)}-company batch "
        f"({len(packs)} packed request{'s' if len(packs) != 1 else ''}): ${est_cost:.4f} "
        f"(batch-priced, rough pre-submission estimate - real cost logged after ingest)")

    try:
        import anthropic
        from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
        from anthropic.types.messages.batch_create_params import Request
    except ImportError:
        log("[top100] anthropic package not available - skipping tonight's batch")
        return None

    # Pre-score packs are appended AFTER every normal pack, quality-on-
    # sale packs after those, near-cut-off packs after those - custom_id
    # numbering just continues the same sequence, nothing special about
    # where any boundary falls.
    all_packs = packs + prescore_packs + quality_on_sale_packs + near_cutoff_packs
    pack_is_prescore = (
        [False] * len(packs) + [True] * len(prescore_packs)
        + [False] * len(quality_on_sale_packs) + [False] * len(near_cutoff_packs)
    )
    pack_is_quality_on_sale = (
        [False] * len(packs) + [False] * len(prescore_packs)
        + [True] * len(quality_on_sale_packs) + [False] * len(near_cutoff_packs)
    )
    pack_is_near_cutoff = (
        [False] * len(packs) + [False] * len(prescore_packs)
        + [False] * len(quality_on_sale_packs) + [True] * len(near_cutoff_packs)
    )

    # TASK 66 (16 Nov 2026): per-batch news stats for the log line below
    # (fix #6) - every entrant across EVERY pack category (normal,
    # prescore, quality-on-sale, near-cut-off) is counted here, once,
    # as its own news lookup actually happens in the loop below.
    _news_entrants_total = 0
    _news_entrants_with_news = 0
    _news_headlines_total = 0
    _news_extra_chars_total = 0

    custom_id_map = {}
    requests = []
    for i, pack in enumerate(all_packs):
        custom_id = f"t100-{i}"
        pack_entrants_meta = {}
        pack_request_entrants = []
        for row, reason in pack:
            ticker = row["ticker"]
            score_key = _natural_score_key(row, today) if force else _score_key_for_entrant(row, reason, today)
            # TASK 66 (Director-directed, owner-approved, 16 Nov 2026):
            # fetched HERE, at batch-submission time (the task's own
            # explicit instruction #1) - once per entrant, reused for
            # both the prompt text (news_block, below) and the
            # headwind_news flag persisted on this entrant's eventual
            # score row (carried through custom_id_map to poll_and_
            # ingest_batch(), same way score_key/most_recent_quarter
            # already travel - see that function's own docstring).
            _news_block, _headwind_news, _headline_count = _news_fields_for_entrant(
                ticker, company_name=row.get("company_name"))
            _news_entrants_total += 1
            if _headwind_news:
                _news_entrants_with_news += 1
                _news_headlines_total += _headline_count
                _news_extra_chars_total += len(_news_block)
            pack_entrants_meta[ticker] = {
                "score_key": score_key,
                "most_recent_quarter": row.get("most_recent_quarter"),
                "headwind_news": _headwind_news,
            }
            pack_request_entrants.append({
                "ticker": ticker, "company_name": row.get("company_name"), "sector": row.get("sector"),
                "news_block": _news_block,
            })
        custom_id_map[custom_id] = {
            "entrants": pack_entrants_meta, "schema_mode": schema_mode,
            "is_prescore": pack_is_prescore[i],
            "is_quality_on_sale": pack_is_quality_on_sale[i],
            "is_near_cutoff": pack_is_near_cutoff[i],
        }
        requests.append(Request(
            custom_id=custom_id,
            params=MessageCreateParamsNonStreaming(
                **_request_params(pack_request_entrants, schema_mode=schema_mode)),
        ))

    # TASK 66 fix #6: how many companies had news, average headlines per
    # company (across only the companies that had any - "average
    # headlines per company" over the whole batch would be misleading
    # when most nights most companies have none), and a rough extra-
    # cost estimate from the actual news text added (same batch-priced,
    # input-only accounting _estimate_request_tokens()'s own caller
    # uses elsewhere in this function - the news block is pure input,
    # it doesn't change the model's own output length budget).
    if _news_entrants_total:
        _news_avg_headlines = (
            _news_headlines_total / _news_entrants_with_news if _news_entrants_with_news else 0.0
        )
        _news_extra_tokens = _news_extra_chars_total // _CHARS_PER_TOKEN_ESTIMATE
        _news_extra_cost = estimate_batch_cost_usd(_news_extra_tokens, 0)
        log(f"[top100] headwind news: {_news_entrants_with_news}/{_news_entrants_total} "
            f"compan{'y' if _news_entrants_total == 1 else 'ies'} had news "
            f"({_news_avg_headlines:.1f} headlines/company avg among those), "
            f"~${_news_extra_cost:.4f} extra est. cost")

    # Audit fix B1 / Fable finding T4 (10 Oct 2026): batches.create()
    # is NOT idempotent - if the request reaches the server and a real
    # batch is created, but this process never sees the response (a
    # network cut, the process killed mid-call), an auto-retry would
    # submit a SECOND real batch with no application-level awareness,
    # since only one batch.id is ever returned. max_retries=0 means
    # the SDK itself never retries; the marker written just below lets
    # the NEXT submit_nightly_batch() call reconcile this attempt's
    # real outcome (see _reconcile_submitting_marker()) instead.
    top100_store.save_submitting_marker(today.isoformat(), model, custom_id_map)
    try:
        client = anthropic.Anthropic()
        batch = client.with_options(max_retries=0).messages.batches.create(requests=requests)
    except Exception as e:
        # TASK 80 (27 Nov 2026) - see ai_auth_state.py's own docstring
        # for the incident (6 nights of silent "401 invalid x-api-key"
        # submission failures) this closes. The submitting marker above
        # is deliberately left in place either way - a real key fix
        # still reconciles cleanly against batches.list() next time
        # (see _reconcile_submitting_marker()'s own docstring), auth
        # failure or not.
        status = ai_auth_state.auth_error_status(e)
        if status is not None:
            ai_auth_state.record_failure("top100_submit", status, log=log)
        log(f"[top100] batch submission failed (outcome unknown - will reconcile against "
            f"batches.list() on the next attempt before submitting again): {e}")
        return None
    ai_auth_state.record_success(log=log)

    top100_store.clear_submitting_marker()
    top100_store.save_batch_state(batch.id, today.isoformat(), model, custom_id_map)
    # Pre-score, quality-on-sale, AND near-cut-off entrants count
    # toward the SAME daily entrant total as every normal entrant (the
    # instruction's own "never raise those caps" rule) - this is what
    # makes tomorrow night's own capacity check correctly see tonight's
    # real combined total. TASK 46 (12 Nov 2026) caught quality_on_
    # sale_entrants missing from this call entirely; TASK 48 (12 Nov
    # 2026) adds near_cutoff_entrants here from the start, for the
    # exact same reason - never let a fourth category silently escape
    # this count the way the third one originally did.
    top100_store.record_daily_submission(
        today.isoformat(),
        len(entrants) + len(prescore_entrants) + len(quality_on_sale_entrants) + len(near_cutoff_entrants))
    log(f"[top100] submitted batch {batch.id}: {len(entrants)} compan{'y' if len(entrants) == 1 else 'ies'} "
        f"in {len(packs)} packed request{'s' if len(packs) != 1 else ''} "
        f"({n_packed_packs} packed, {n_solo_packs} solo) for {model}, schema_mode={schema_mode}"
        + (f"; plus {len(prescore_entrants)} pre-score compan{'y' if len(prescore_entrants) == 1 else 'ies'} "
           f"in {len(prescore_packs)} more request{'s' if len(prescore_packs) != 1 else ''}"
           if prescore_entrants else "")
        + (f"; plus {len(quality_on_sale_entrants)} quality-on-sale compan"
           f"{'y' if len(quality_on_sale_entrants) == 1 else 'ies'} in {len(quality_on_sale_packs)} "
           f"more request{'s' if len(quality_on_sale_packs) != 1 else ''}"
           if quality_on_sale_entrants else "")
        + (f"; plus {len(near_cutoff_entrants)} near-cut-off compan"
           f"{'y' if len(near_cutoff_entrants) == 1 else 'ies'} in {len(near_cutoff_packs)} "
           f"more request{'s' if len(near_cutoff_packs) != 1 else ''}"
           if near_cutoff_entrants else ""))
    return batch.id


_BATCH_01XA_DIAGNOSTIC_TARGET = "msgbatch_01XA46gE4evNBqLnZdy2EACR"


def _batch_01xa_diagnostic_marker_path():
    # v2 (24 Sep 2026, owner-reported): the v1 diagnostic's own marker
    # name, bumped so this re-runs once more on the next boot even
    # though a v1 marker is already on disk from the earlier deploy -
    # v1 logged the error WRAPPER, not the error itself (blank "error:
    # " - see _serialize_batch_result_error()'s own docstring), so its
    # run didn't actually get the real cause into the logs. A distinct
    # marker filename, not deleting/rewriting the v1 one, keeps this
    # the same "one-off, never re-run once its own marker exists"
    # pattern for THIS (v2) diagnostic specifically.
    base = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)
    return os.path.join(base, ".top100_batch_01xa_diagnostic_v2_done")


def diagnose_batch_01xa_once(log=print):
    """One-off, marker-guarded boot diagnostic (24 Sep 2026, owner-
    reported): tonight's first real Top 100 batch
    (msgbatch_01XA46gE4evNBqLnZdy2EACR) came back 100% errored, and
    poll_and_ingest_batch()'s own per-ticker log line never carried the
    actual error - only "errored, skipped" - so the root cause was
    invisible in production. Anthropic stores batch results for 29 days
    (see the Batches API's own "Key Facts"), so this retrieves that
    SPECIFIC batch directly, logs the first 3 errored results' errors
    (the FULL serialized error, truncated - never the request content),
    then writes the v2 marker so this never runs again. Same marker-
    guarded, read-the-marker-first, "never allowed to stop the site
    serving" pattern as nightly_scan.py's own one-off cleanup functions
    (see server.py's lifespan() for where this is wired in) - this gets
    the real cause into Railway logs on the very next deploy, instead of
    waiting a full night for a fresh batch to error the same way.

    v2 (same day): v1 of this diagnostic logged result.result.error's
    own .type/.message directly and printed a BLANK error ("error: ")
    for every result - result.result.error is an ErrorResponse wrapper
    (its own .type is always the literal "error", no top-level
    .message at all); the real detail lives on its INNER .error object.
    See _serialize_batch_result_error()'s own docstring. This version
    logs the whole serialized error object instead of picking
    attributes, and runs under a NEW marker file so it fires again on
    the next boot even though v1 already wrote its own marker."""
    marker = _batch_01xa_diagnostic_marker_path()
    if os.path.exists(marker):
        return
    try:
        import anthropic
        client = anthropic.Anthropic()
        shown = 0
        for result in client.messages.batches.results(_BATCH_01XA_DIAGNOSTIC_TARGET):
            if result.result.type != "errored":
                continue
            err = getattr(result.result, "error", None)
            detail = _serialize_batch_result_error(err)
            log(f"[top100] one-off diagnostic {_BATCH_01XA_DIAGNOSTIC_TARGET} "
                f"error #{shown + 1}: {detail}")
            shown += 1
            if shown >= 3:
                break
        if shown == 0:
            log(f"[top100] one-off diagnostic {_BATCH_01XA_DIAGNOSTIC_TARGET}: "
                f"no errored results found (results may have expired past Anthropic's "
                f"29-day retention, or this batch didn't actually error)")
    except Exception as e:
        log(f"[top100] one-off diagnostic {_BATCH_01XA_DIAGNOSTIC_TARGET} failed: {e}")

    try:
        with open(marker, "w") as f:
            f.write(datetime.now(timezone.utc).isoformat())
    except OSError as e:
        log(f"[top100] one-off diagnostic: could not write marker file: {e}")


_OCL_AX_ONEOFF_QUEUE_TICKER = "OCL.AX"


def _ocl_ax_oneoff_queue_marker_path():
    base = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)
    return os.path.join(base, ".top100_task66_ocl_ax_oneoff_queued_once")


def queue_ocl_ax_oneoff_rescore_once(log=print):
    """One-off, marker-guarded boot action (TASK 66, Director-directed,
    owner-approved, 16 Nov 2026): queues OCL.AX (top100_store.queue_
    oneoff_rescore()) exactly once, on the first boot after this
    deploy, so the very next submit_nightly_batch() call picks it up
    regardless of its own normal eligibility (see that function's own
    "one-off queue" block) - the owner's whole reason for this task:
    OCL.AX's -69% fall showed no "Current headwind" because the
    scoring prompt carried no news context at all (see _fetch_recent_
    news_for_entrant()'s own docstring), and the owner wants to check
    tomorrow whether a news-grounded rescore now identifies one. Same
    marker-guarded, read-the-marker-first, "never allowed to stop the
    site serving" pattern as diagnose_batch_01xa_once() just above -
    queuing happens at most once across this deploy, so a redeploy or
    worker restart later tonight never re-queues OCL.AX a second time
    just because its own marker file lives on ephemeral/volume
    storage."""
    marker = _ocl_ax_oneoff_queue_marker_path()
    if os.path.exists(marker):
        return
    try:
        top100_store.queue_oneoff_rescore(_OCL_AX_ONEOFF_QUEUE_TICKER)
        log(f"[top100] TASK 66 one-off: {_OCL_AX_ONEOFF_QUEUE_TICKER} queued for "
            "tonight's batch")
    except Exception as e:
        log(f"[top100] TASK 66 one-off queue for {_OCL_AX_ONEOFF_QUEUE_TICKER} failed: {e}")

    try:
        with open(marker, "w") as f:
            f.write(datetime.now(timezone.utc).isoformat())
    except OSError as e:
        log(f"[top100] TASK 66 one-off queue: could not write marker file: {e}")


_BATCH_INSPECTOR_EXCERPT_CHARS = 600


def inspect_batch_results(results, expected_map=None, schema_mode_map=None):
    """Pure parsing logic for the Admin Dashboard's Batch inspector
    panel - no network, no Anthropic client. `results` is a list of
    plain dicts, one per Batches API result, already pulled off the
    real SDK object by run_batch_inspector() below: {"custom_id",
    "type" ("succeeded"|"errored"|"canceled"|"expired"), "stop_reason"
    (succeeded only), "input_tokens"/"output_tokens" (succeeded only),
    "text" (succeeded only - the raw response text), "error_detail"
    (non-succeeded only - _serialize_batch_result_error()'s own
    output)}. `expected_map` is {custom_id: [ticker, ...], ...} from
    top100_store.expected_tickers_for_batch() - None/missing entries
    mean "not available for this batch" (see that function's own
    docstring).

    Returns (rows, summary). Each row: {"custom_id", "type",
    "stop_reason", "input_tokens", "output_tokens", "expected_tickers"
    (list or None - entrant tickers IN ORDER, the request's own input
    order), "tickers_echoed" (list, the ticker strings the response
    ACTUALLY used as companies[] keys - a ticker echoed as "RG1"
    instead of the expected "RG1.AX" shows up here under its own,
    different string), "items_count", "excerpt" (first
    _BATCH_INSPECTOR_EXCERPT_CHARS chars of the raw text/error, or None
    when the request fully matched its expected tickers), "full_text"
    (the COMPLETE raw text/error detail, untruncated, for EVERY
    request regardless of match status - stored score viewer's own
    ticker-search box, 3 Oct 2026, owner-directed, reads this so the
    owner can see a fully-matched request's own raw response too, not
    only a non-matching one's excerpt), "blank" (bool - A3, 5 Oct 2026,
    "make the blank replies readable": True exactly when top100_
    engine._whole_response_is_degenerate() would classify this
    request's response as the whole-blank shape - i.e. the SAME test
    poll_and_ingest_batch() itself uses to record "request_blank",
    reproduced here read-only against the already-fetched text/
    expected tickers, never re-parsing anything differently; always
    False for a non-succeeded result or when expected tickers aren't
    known for this batch), "schema_mode" (COMMIT 4 of instruction_
    top200_unrated_and_blank_replies_combined.md, 5 Oct 2026 - "legacy"/
    "ticker_first" from `schema_mode_map`, or None when that map itself
    is None - i.e. not available for this batch, same convention as
    "expected_tickers"), "packed_or_solo" ("packed"/"solo"/None - derived
    from `expected`'s own entrant count when known, else from items_
    count; None when neither tells us anything, e.g. a fully errored
    request with no expected map)}.

    summary = {"total", "fully_matched", "partially_matched", "empty",
    "errored"} - mutually exclusive, sums to total. A request is
    "errored" whenever result.type != "succeeded" (covers errored/
    canceled/expired alike); "empty" when it succeeded but its own
    companies[] array parsed to zero items; "partially_matched" when
    expected tickers are known and at least one of them is missing from
    tickers_echoed BY STRING (catches both a genuinely dropped item and
    a mismatched-ticker-string echo); "fully_matched" otherwise (every
    expected ticker's own exact string was found, or expected tickers
    simply aren't known for this batch and at least one item parsed)."""
    expected_map = expected_map or {}
    rows = []
    fully_matched = partially_matched = empty = errored = 0
    for r in results:
        custom_id = r.get("custom_id")
        rtype = r.get("type")
        expected = expected_map.get(custom_id)
        row = {
            "custom_id": custom_id,
            "type": rtype,
            "stop_reason": r.get("stop_reason"),
            "input_tokens": r.get("input_tokens"),
            "output_tokens": r.get("output_tokens"),
            "expected_tickers": list(expected) if expected is not None else None,
            "blank": False,
            "schema_mode": (schema_mode_map.get(custom_id, "legacy") if schema_mode_map is not None else None),
        }
        if rtype != "succeeded":
            row["tickers_echoed"] = []
            row["items_count"] = 0
            detail = r.get("error_detail") or ""
            row["excerpt"] = detail[:_BATCH_INSPECTOR_EXCERPT_CHARS] or None
            row["full_text"] = detail
            errored += 1
            row["packed_or_solo"] = (
                ("solo" if len(expected) == 1 else "packed") if expected else None
            )
            rows.append(row)
            continue
        text = r.get("text") or ""
        row["full_text"] = text
        try:
            parsed = _parse_response_json(text, expected_tickers=expected)
        except Exception:
            parsed = {}
        echoed = sorted(parsed.keys())
        row["tickers_echoed"] = echoed
        row["items_count"] = len(echoed)
        if expected:
            row["packed_or_solo"] = "solo" if len(expected) == 1 else "packed"
        elif echoed:
            row["packed_or_solo"] = "solo" if len(echoed) == 1 else "packed"
        else:
            row["packed_or_solo"] = None
        if expected is not None:
            try:
                _companies = json.loads(text).get("companies")
                if isinstance(_companies, list):
                    row["blank"] = _whole_response_is_degenerate(_companies, expected)
            except Exception:
                pass
        # Classification is always by ticker STRING match when the
        # expected map exists (expected_tickers_for_batch() backfills it
        # for every batch submitted from now on - see that function's
        # own docstring) - row["match_basis"] names explicitly which
        # basis this particular row used, so a batch ingested before
        # that column existed never silently looks "fully matched" on
        # nothing more than "at least one item parsed".
        row["match_basis"] = (
            "ticker string match" if expected is not None
            else "count match only - expected map unavailable"
        )
        missing = (set(expected) - set(echoed)) if expected is not None else set()
        if not echoed:
            row["excerpt"] = text[:_BATCH_INSPECTOR_EXCERPT_CHARS] or None
            empty += 1
        elif missing:
            row["excerpt"] = text[:_BATCH_INSPECTOR_EXCERPT_CHARS] or None
            partially_matched += 1
        else:
            row["excerpt"] = None
            fully_matched += 1
        rows.append(row)
    summary = {
        "total": len(results), "fully_matched": fully_matched,
        "partially_matched": partially_matched, "empty": empty, "errored": errored,
    }
    return rows, summary


def run_batch_inspector(batch_id, log=print):
    """Live wrapper - fetches `batch_id`'s results from the Anthropic
    Batches API (retrievable for 29 days after the batch ended, same
    retention diagnose_batch_01xa_once() above already relies on; this
    works for an ALREADY-INGESTED batch exactly like that one-off does,
    since poll_and_ingest_batch() only ever deletes its OWN top100_
    batch_state row, never anything on Anthropic's side) and runs
    inspect_batch_results() against the real data. expected_map comes
    from top100_store.expected_tickers_for_batch(batch_id) - None/
    missing for a batch ingested before that column existed.
    schema_mode_map (COMMIT 4 of instruction_top200_unrated_and_blank_
    replies_combined.md, 5 Oct 2026) comes from top100_store.schema_
    mode_for_batch(batch_id) the same way.

    Returns (rows, summary), or (None, None) if the fetch itself
    failed (network/SDK/bad batch id - the caller shows the exception
    message). Logs exactly one "[batch_inspector]" summary line on
    success, so the owner can read the same figures from the Railway
    log without opening the page."""
    try:
        import anthropic
        client = anthropic.Anthropic()
        raw_results = []
        for result in client.messages.batches.results(batch_id):
            rtype = result.result.type
            if rtype == "succeeded":
                msg = result.result.message
                text = next((b.text for b in msg.content if b.type == "text"), "")
                raw_results.append({
                    "custom_id": result.custom_id, "type": rtype,
                    "stop_reason": getattr(msg, "stop_reason", None),
                    "input_tokens": getattr(msg.usage, "input_tokens", None),
                    "output_tokens": getattr(msg.usage, "output_tokens", None),
                    "text": text,
                })
            else:
                err = getattr(result.result, "error", None)
                raw_results.append({
                    "custom_id": result.custom_id, "type": rtype,
                    "error_detail": _serialize_batch_result_error(err),
                })
    except Exception as e:
        log(f"[batch_inspector] batch {batch_id}: fetch failed - {e}")
        return None, None

    expected_map = top100_store.expected_tickers_for_batch(batch_id)
    schema_mode_map = top100_store.schema_mode_for_batch(batch_id)
    rows, summary = inspect_batch_results(raw_results, expected_map, schema_mode_map)
    log(f"[batch_inspector] batch {batch_id}: {summary['total']} requests - "
        f"fully matched {summary['fully_matched']}, partially matched {summary['partially_matched']}, "
        f"empty {summary['empty']}, errored {summary['errored']}"
        + (" (expected tickers not available for this batch)" if expected_map is None else ""))
    return rows, summary


def batch_inspector_csv(rows):
    """A3 (5 Oct 2026, owner-directed, diagnostics only - "make the
    blank replies readable for Andrew and the Director"): `rows` (run_
    batch_inspector()'s own output) rendered as CSV text, one row per
    request - custom id, entrant tickers IN ORDER (expected_tickers,
    semicolon-joined so a single CSV cell survives the comma-delimited
    format), entrant count, items returned, tickers echoed (same join
    convention), stop reason, input tokens, output tokens, blank yes/
    no, schema_mode, packed_or_solo (COMMIT 4 of instruction_top200_
    unrated_and_blank_replies_combined.md, 5 Oct 2026 - blank string
    when not available for this batch/row). Pure formatting - no
    network, no parsing beyond what rows already carries. Returns the
    CSV text (str); the caller (the Admin Batch inspector panel) hands
    it to st.download_button."""
    import csv
    import io
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "custom_id", "entrant_tickers", "entrant_count", "items_returned",
        "tickers_echoed", "stop_reason", "input_tokens", "output_tokens", "blank",
        "schema_mode", "packed_or_solo",
    ])
    for row in rows:
        expected = row.get("expected_tickers")
        writer.writerow([
            row.get("custom_id"),
            ";".join(expected) if expected is not None else "",
            len(expected) if expected is not None else "",
            row.get("items_count"),
            ";".join(row.get("tickers_echoed") or []),
            row.get("stop_reason") or "",
            row.get("input_tokens") if row.get("input_tokens") is not None else "",
            row.get("output_tokens") if row.get("output_tokens") is not None else "",
            "yes" if row.get("blank") else "no",
            row.get("schema_mode") or "",
            row.get("packed_or_solo") or "",
        ])
    return buf.getvalue()


def _pool_expansion_v200_marker_path():
    """Pool expansion one-off persistence seed (1 Oct 2026, owner
    decision, Commit 5 of instruction_dcf_unreliable_pool_step4_
    nightly.md) - marker file guarding select_top100_pool()'s own one-
    time expansion-persistence seeding (see that function's own comment
    at the seeding call site) to fire exactly once, the first nightly
    run under the POOL_SIZE 100->200 bump, never again afterward. Same
    "one file per one-off" convention as _pool_presence_v6_seed_marker_
    path() above."""
    base = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)
    return os.path.join(base, ".top100_pool_expansion_v200_seed_done")


def _pool_presence_v6_seed_marker_path():
    base = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.path.dirname(__file__)
    return os.path.join(base, ".top100_pool_presence_v6_seed_done")


def seed_pool_presence_for_v6_once(log=print):
    """One-off, marker-guarded boot seeding (1 Oct 2026, owner decision,
    newcomer persistence filter): the v5->v6 RUBRIC_VERSION bump is the
    first night _true_newcomer_gated() is active at all - without this,
    every ticker ALREADY in the pool before this shipped would read as
    a brand-new, zero-night newcomer (no pool_presence row yet) and get
    wrongly deferred, even though many have been in the pool and scored
    for months. Seeds top100_store.pool_presence for every ticker in
    the latest pool snapshot (current_pool() + current_asx_extension())
    with consecutive_nights=3 (exempt from the gate immediately) if the
    ticker already carries a score under ANY PREVIOUS rubric (top100_
    store.latest_score_previous_rubric() - a v4/v5 score proves it has
    been in the pool and scored before, so the v6 full re-score itself
    must never be held back by this unrelated filter), else consecutive_
    nights=1 (a genuinely never-scored newcomer starts its real 3-night
    count from today, exactly as if it had just entered the pool for
    the first time). Uses top100_store.seed_pool_presence()'s own
    INSERT OR IGNORE, so this is safe even if update_pool_presence()
    (the ordinary nightly writer) somehow already ran first for a given
    ticker. Same marker-guarded, "never allowed to stop the site
    serving" pattern as diagnose_batch_01xa_once() above - see that
    function's own docstring; wired into server.py's lifespan() the
    same way."""
    marker = _pool_presence_v6_seed_marker_path()
    if os.path.exists(marker):
        return
    try:
        pool = top100_store.current_pool() + top100_store.current_asx_extension()
        today = datetime.now(timezone.utc).date().isoformat()
        presence = {}
        seeded_3 = seeded_1 = 0
        for row in pool:
            ticker = row["ticker"]
            if top100_store.latest_score_previous_rubric(ticker, MODEL_TOP100, RUBRIC_VERSION) is not None:
                presence[ticker] = 3
                seeded_3 += 1
            else:
                presence[ticker] = 1
                seeded_1 += 1
        top100_store.seed_pool_presence(presence, today)
        log(f"[top100] pool presence seeded for RUBRIC_VERSION {RUBRIC_VERSION}: "
            f"{seeded_3} ticker(s) set to 3 (prior-rubric history), "
            f"{seeded_1} ticker(s) set to 1 (true newcomers)")
    except Exception as e:
        log(f"[top100] pool presence seeding failed: {e}")

    try:
        with open(marker, "w") as f:
            f.write(datetime.now(timezone.utc).isoformat())
    except OSError as e:
        log(f"[top100] pool presence seeding: could not write marker file: {e}")


def run_nightly(log=print, scan_day=None):
    """The scheduler's own entry point (scheduler_engine._run_top100 -
    same "let it raise, retry-cap sees a real failure" contract as
    quote_recorder's own run_*_recorder()): re-selects the pool, then
    polls any in-flight batch before submitting a new one - see this
    module's own docstring for why poll-then-submit, never both at
    once.

    `scan_day` (audit fix B2 / Fable finding T6, 10 Oct 2026): passed
    straight through to select_top100_pool() - see that function's
    own docstring for why this must be the scheduler's own logical
    scan night, never a fresh wall-clock read taken this deep into
    the call.

    TASK 12 Part B item 1 (18 Oct 2026, Director-directed, measurement
    logging only): a [mem] bracket around select_top100_pool() alone -
    the same _log_mem/_malloc_trim_and_log pair scheduler_engine's own
    _run_nightly()/_run_top100_poll() already use around a universe
    scan / a Top 200 batch ingest, reused directly here (top100_engine
    already imports scheduler_engine at module level - see that
    module's own nightly_universe_cadence()/_DERIVED_UNIVERSE_PARENTS
    call sites above). TASK 11 Part B's own investigation found this
    step - the 23:00 sector-backfill loop, NOT the lighter poll/submit
    stages below - as the likely source of the Top 200 path's retained
    memory, with no [mem] line anywhere around it to confirm or size
    it; this brackets it on BOTH sides (not just "after", like the
    existing call sites) so the reading is unambiguously about THIS
    stage, not inherited from whatever ran immediately before it."""
    scheduler_engine._log_mem(log, "before Top 200 pool selection")
    select_top100_pool(log=log, scan_day=scan_day)
    scheduler_engine._log_mem(log, "after Top 200 pool selection")
    scheduler_engine._malloc_trim_and_log(log, "after Top 200 pool selection")
    poll_and_ingest_batch(log=log)
    submit_nightly_batch(log=log)


def run_single_test_call(ticker, company_name=None):
    """ONE real, non-batched API call for a single company - the
    task's own "make ONE real single-company API test call" ask.
    Never touches the batch-state row or the pool (a standalone
    diagnostic, not part of the nightly flow) - does persist the score
    via top100_store.save_score(), same as a real batch result would,
    so the test call's own result is immediately visible on the page
    rather than thrown away.

    Results-driven Top 100 refresh (27 Sep 2026): the score key is now
    the natural RP/D derivation (_natural_score_key(), same as the
    force=True path - see submit_nightly_batch()'s own docstring for why
    that's the right choice for an explicit, standalone call), looking
    up this ticker's own most_recent_quarter from the current pool
    (current_pool() + current_asx_extension()) if it's in there, else
    None for a ticker outside the pool entirely (this call's whole
    point is to test-score an arbitrary ticker, pooled or not). Returns
    {"ticker","dims","not_rated","inversion_scenario","inversion_
    severity","current_headwind","market_structure","market_structure_
    comment","one_foot_hurdle","one_foot_comment","munger_quality",
    "munger_comment","big_wave","big_wave_comment","input_tokens",
    "output_tokens","cost_usd"} - standard, non-batch pricing (this
    call does not go through the Batches API), reported honestly as
    such.

    v6 packed requests (1 Oct 2026, owner-directed): internally routed
    through the same list-based _request_params()/_parse_response_
    json() path submit_nightly_batch() uses, with a one-entrant list -
    this function's own external contract (arguments, return shape) is
    completely unchanged; only the internal plumbing is shared now."""
    import anthropic
    client = anthropic.Anthropic()
    pool_row = next(
        (r for r in top100_store.current_pool() + top100_store.current_asx_extension()
         if r["ticker"] == ticker),
        None,
    )
    _entrant_company_name = company_name or (pool_row.get("company_name") if pool_row else None)
    # TASK 66 (16 Nov 2026): same per-entrant news lookup submit_
    # nightly_batch() does - this diagnostic call shares the exact same
    # _request_params()/_user_prompt() path, so it must carry the same
    # Recent news block (and the same headwind_news flag on save) for
    # its own result to be a faithful preview of what tonight's real
    # batch would produce for this ticker.
    _news_block, _headwind_news, _ = _news_fields_for_entrant(ticker, company_name=_entrant_company_name)
    entrants = [{
        "ticker": ticker,
        "company_name": _entrant_company_name,
        "sector": pool_row.get("sector") if pool_row else None,
        "news_block": _news_block,
    }]
    params = _request_params(entrants)
    resp = client.messages.create(**params)
    text = next((b.text for b in resp.content if b.type == "text"), "")
    _matched_by = {}
    parsed_by_ticker = _parse_response_json(text, expected_tickers=[ticker], matched_by_out=_matched_by)
    if ticker not in parsed_by_ticker:
        raise ValueError(f"{ticker} missing from the model's own response")
    (dims, not_rated, inversion_scenario, inversion_severity, current_headwind,
     market_structure, market_structure_comment,
     one_foot_hurdle, one_foot_comment,
     munger_quality, munger_comment, big_wave, big_wave_comment) = parsed_by_ticker[ticker]
    input_tokens = getattr(resp.usage, "input_tokens", 0) or 0
    output_tokens = getattr(resp.usage, "output_tokens", 0) or 0
    cost = (input_tokens / 1_000_000) * TOP100_INPUT_USD_PER_MTOK + \
        (output_tokens / 1_000_000) * TOP100_OUTPUT_USD_PER_MTOK
    most_recent_quarter = pool_row.get("most_recent_quarter") if pool_row else None
    score_key = _natural_score_key({"most_recent_quarter": most_recent_quarter})
    top100_store.save_score(
        ticker=ticker, quarter=score_key, model=MODEL_TOP100, rubric_version=RUBRIC_VERSION,
        dims=dims, not_rated=not_rated,
        most_recent_quarter=most_recent_quarter,
        inversion_scenario=inversion_scenario, inversion_severity=inversion_severity,
        current_headwind=current_headwind,
        market_structure=market_structure, market_structure_comment=market_structure_comment,
        one_foot_hurdle=one_foot_hurdle, one_foot_comment=one_foot_comment,
        munger_quality=munger_quality, munger_comment=munger_comment,
        big_wave=big_wave, big_wave_comment=big_wave_comment,
        matched_by=_matched_by.get(ticker),
        prompt=json.dumps(params), raw_response=text,
        headwind_news=_headwind_news,
    )
    return {
        "ticker": ticker, "dims": dims, "not_rated": not_rated,
        "inversion_scenario": inversion_scenario, "inversion_severity": inversion_severity,
        "current_headwind": current_headwind,
        "market_structure": market_structure, "market_structure_comment": market_structure_comment,
        "one_foot_hurdle": one_foot_hurdle, "one_foot_comment": one_foot_comment,
        "munger_quality": munger_quality, "munger_comment": munger_comment,
        "big_wave": big_wave, "big_wave_comment": big_wave_comment,
        "input_tokens": input_tokens, "output_tokens": output_tokens, "cost_usd": cost,
        "headwind_news": _headwind_news,
    }


def estimate_batch_cost_usd(input_tokens, output_tokens,
                             cache_creation_input_tokens=0, cache_read_input_tokens=0):
    """Batch API pricing (BATCH_DISCOUNT, 50% of standard) applied to
    real token counts - the nightly log's own cost-telemetry line, and
    poll_and_ingest_batch()'s own summary.

    Honest cost accounting (1 Oct 2026, owner-directed): `input_tokens`
    is priced at the plain standard rate; `cache_creation_input_tokens`
    (a cache MISS - the content had to be written to the cache) at
    CACHE_WRITE_MULTIPLIER x that rate; `cache_read_input_tokens` (a
    cache HIT) at CACHE_READ_MULTIPLIER x - all three, plus output
    tokens, THEN get the batch discount, same as before. The two new
    params default to 0 so every existing caller (admin_data_audit's
    own worst-case estimate in app.py, run_single_test_call's non-batch
    cost line) that only ever passes plain input/output tokens is
    unaffected."""
    standard = (
        (input_tokens / 1_000_000) * TOP100_INPUT_USD_PER_MTOK
        + (cache_creation_input_tokens / 1_000_000) * TOP100_INPUT_USD_PER_MTOK * CACHE_WRITE_MULTIPLIER
        + (cache_read_input_tokens / 1_000_000) * TOP100_INPUT_USD_PER_MTOK * CACHE_READ_MULTIPLIER
        + (output_tokens / 1_000_000) * TOP100_OUTPUT_USD_PER_MTOK
    )
    return standard * BATCH_DISCOUNT


def degenerate_accepted_rows(model=MODEL_TOP100):
    """A2 (5 Oct 2026, owner-directed, "owner button to re-send the
    companies already locked out"): every stored score row with
    degenerate_accepted=True under the CURRENT rubric for `model` -
    {"ticker", "company_name", "quarter", "scored_at"}, one dict per
    row, sorted by ticker. Built on top100_store.latest_scores_for_
    model() (already read-only, one row per ticker) rather than a new
    query - a genuine NOT RATED (three or more zero dimensions with
    real justifications, degenerate_accepted False) is never included,
    by construction: this filters on exactly the column _save_
    degenerate_as_not_rated() sets, nothing else. `company_name` comes
    from the current pool/ASX extension when the ticker is still
    pooled, else falls back to the ticker itself (a company that has
    since dropped out of the pool but still carries an old degenerate-
    accepted row shouldn't disappear from this list silently)."""
    latest = top100_store.latest_scores_for_model(model, RUBRIC_VERSION)
    pool_by_ticker = {
        row["ticker"]: row
        for row in (top100_store.current_pool() + top100_store.current_asx_extension())
    }
    out = []
    for ticker, row in latest.items():
        if not row.get("degenerate_accepted"):
            continue
        out.append({
            "ticker": ticker,
            "company_name": (pool_by_ticker.get(ticker) or {}).get("company_name") or ticker,
            "quarter": row.get("quarter"),
            "scored_at": row.get("scored_at"),
        })
    out.sort(key=lambda r: r["ticker"])
    return out


def pool_change_impact_and_cost(sim_result, log=print):
    """TASK 35 item A4 (6 Nov 2026, Director-directed): the "impact +
    cost" row for ONE shadow-preview option (Quality v2, moat blend, or
    the combined scenario) - `sim_result` is simulate_pool_v2()/
    simulate_pool_moat()/simulate_pool_v2_moat()'s own return dict
    (whichever "rows"/"rows_v2" key it carries - both are read
    tolerantly below), compared against the LIVE pool (top100_store.
    current_pool()).

    Returns {
      "entrants": int, "dropouts": int, "changed_count": int,
      "changed_pct_of_200": float,         # (entrants + dropouts) / 200 * 100
      "entrants_unscored": [ticker, ...],  # entrants with NO stored
                                            # Claude research score yet,
                                            # under ANY rubric version -
                                            # top100_store.latest_score_
                                            # for_ticker() is None
      "estimated_scoring_cost_usd": float, # same packed-request
                                            # estimate submit_nightly_
                                            # batch() itself logs as
                                            # "[top100] estimated cost
                                            # for tonight's batch" -
                                            # estimate_degenerate_
                                            # resend_cost_usd()'s own
                                            # reusable pattern, applied
                                            # to entrants_unscored
    }
    Nothing here writes anything or touches the live pool/selection -
    read-only, same safety profile as every simulate_pool_* function."""
    rows = sim_result.get("rows") or sim_result.get("rows_v2") or {}
    new_pool_tickers = (
        sim_result.get("pool_tickers") or sim_result.get("pool_v2_tickers") or set()
    )
    live_pool_tickers = {r["ticker"] for r in top100_store.current_pool()}
    dropouts = live_pool_tickers - new_pool_tickers
    entrants = new_pool_tickers - live_pool_tickers
    changed_count = len(entrants) + len(dropouts)

    entrants_unscored = []
    for t in sorted(entrants):
        try:
            if top100_store.latest_score_for_ticker(t, MODEL_TOP100) is None:
                entrants_unscored.append(t)
        except Exception as e:
            log(f"[top100] pool_change_impact_and_cost: score lookup failed for {t}: {e}")
            entrants_unscored.append(t)

    unscored_rows = [
        {"ticker": t, "company_name": (rows.get(t) or {}).get("company_name") or t}
        for t in entrants_unscored
    ]
    estimated_scoring_cost_usd = estimate_degenerate_resend_cost_usd(unscored_rows)

    return {
        "entrants": len(entrants),
        "dropouts": len(dropouts),
        "changed_count": changed_count,
        "changed_pct_of_200": round(changed_count / POOL_SIZE * 100.0, 1),
        "entrants_unscored": entrants_unscored,
        "estimated_scoring_cost_usd": round(estimated_scoring_cost_usd, 2),
    }


def sticky_buffer_impact(sim_result_no_buffer, sim_result_with_buffer, score_key=None, log=print):
    """TASK 48C (Director-directed, 12 Nov 2026) - "which drop-outs
    the buffer keeps (score + gap to cut-off), which entrants it holds
    out" for the admin preview's own "final combined + buffer" option.
    `sim_result_no_buffer`/`sim_result_with_buffer` are the SAME
    scenario's own simulate_pool_v2_moat_and_exception()/_with_buffer()
    return dicts (one without the buffer, one with) - comparing the
    two tells exactly what the buffer itself changed, independent of
    pool_change_impact_and_cost()'s own separate "vs the live pool"
    comparison (turnover).

    `score_key` defaults to `lambda r: r["value_score"]`, matching
    near_cutoff_candidates()'s own default - pass the SAME sort key
    the scenario itself was built with (e.g. _value_score_v2_moat_
    sort_key) so each row's own reported score matches what that
    scenario actually ranked it on.

    "Kept drop-outs": every ticker in the naive (no-buffer) scenario's
    own OUTSIDE set (not in pool_tickers|extension_tickers) that IS in
    the buffered scenario's own set - the buffer's own real-world
    effect, "incumbents the buffer pulled back in". "Held-out
    entrants": every ticker in the naive scenario's own INSIDE set
    that is NOT in the buffered scenario's own set - "the lowest-
    scoring would-be entrants the buffer displaced instead", the
    Director's own exact wording from TASK 48's spec.

    Returns {"kept_dropouts": [{"ticker", "company_name", "value_
    score", "gap_to_cutoff"}, ...], "held_out_entrants": [{"ticker",
    "company_name", "value_score"}, ...]} - both sorted by Value Score
    descending. Read-only, same safety profile as every other
    simulate_pool_*/*_impact_and_cost function - never writes
    anything, never touches the live pool/selection."""
    if score_key is None:
        score_key = lambda r: r["value_score"]
    naive_rows = sim_result_no_buffer.get("rows") or {}
    naive_tickers = (
        (sim_result_no_buffer.get("pool_tickers") or set())
        | (sim_result_no_buffer.get("extension_tickers") or set())
    )
    buffered_rows = sim_result_with_buffer.get("rows") or {}
    buffered_tickers = (
        (sim_result_with_buffer.get("pool_tickers") or set())
        | (sim_result_with_buffer.get("extension_tickers") or set())
    )
    naive_cutoff = sim_result_no_buffer.get("cutoff")

    kept_dropout_tickers = buffered_tickers - naive_tickers
    held_out_entrant_tickers = naive_tickers - buffered_tickers

    kept_dropouts = []
    for t in sorted(kept_dropout_tickers):
        row = buffered_rows.get(t) or naive_rows.get(t) or {}
        vs = score_key(row) if row else None
        kept_dropouts.append({
            "ticker": t, "company_name": row.get("company_name") or t,
            "value_score": vs,
            "gap_to_cutoff": round(naive_cutoff - vs, 2) if (naive_cutoff is not None and vs is not None) else None,
        })
    kept_dropouts.sort(key=lambda r: (r["value_score"] is None, -(r["value_score"] or 0.0)))

    held_out_entrants = []
    for t in sorted(held_out_entrant_tickers):
        row = naive_rows.get(t) or {}
        vs = score_key(row) if row else None
        held_out_entrants.append({
            "ticker": t, "company_name": row.get("company_name") or t, "value_score": vs,
        })
    held_out_entrants.sort(key=lambda r: (r["value_score"] is None, -(r["value_score"] or 0.0)))

    return {"kept_dropouts": kept_dropouts, "held_out_entrants": held_out_entrants}


# TASK 47 (Director-directed, 12 Nov 2026, "good companies being
# dropped" check ahead of the Director's own review of the final
# combined option) - the exact thresholds the Director's own
# instruction gave, each its own named constant rather than a bare
# literal in the filter below.
QUALITY_REVIEW_MOAT_FLOOR = 70.0
QUALITY_REVIEW_RESEARCH_SCORE_FLOOR = 70.0
QUALITY_REVIEW_QUALITY_V1_FLOOR = 80.0
QUALITY_REVIEW_STRUCTURE_FLAGS = frozenset({"monopoly", "duopoly", "oligopoly"})
QUALITY_REVIEW_ENTRANT_RESEARCH_SCORE_CEILING = 50.0
QUALITY_REVIEW_ENTRANT_MOAT_CEILING = 30.0

_VALUE_SCORE_COMPONENT_LABELS = {"quality": "Quality", "moat": "Moat", "mos": "MOS", "psy": "Psychology"}


def _value_score_component_contributions(quality, mos_pct, psychology, moat=None, moat_blend=False):
    """TASK 47 (Director-directed, 12 Nov 2026) - the per-component
    weighted contribution to one Value Score calculation, reusing
    ranking_engine's OWN weight tables/_drop_and_reweight() helper
    (never a second, hand-derived copy of the weighting math) so this
    can never silently drift from calculate_long_score()'s own real
    formula. Always computed with discovery_measured=False - the one
    rule every top100_engine.py caller of calculate_long_score()
    already shares (see _recompute_value_score()'s own docstring) -
    so Discovery's weight is always dropped/redistributed here too,
    same as the real selection formula.

    moat_blend=False: today's plain formula (mode="current") - returns
    {"quality", "mos", "psy"} (no "moat" key at all - that component
    simply doesn't exist in this formula).
    moat_blend=True: mode="moat_blend" - returns {"quality", "moat",
    "mos", "psy"}; `moat` may be None (dropped + reweighted across the
    other three, ranking_engine.recompute_value_score()'s own existing
    convention for a missing Moat score - never scored as 0).

    Report-only - never called by select_top100_pool()/any live sort
    or selection, purely the debugging aid _value_score_main_driver()
    below uses."""
    mos_c = ranking_engine._clamp(mos_pct or 0.0, -ranking_engine.MOS_CLAMP, ranking_engine.MOS_CLAMP)
    psy_c = ranking_engine._clamp(psychology if psychology is not None else 0.0,
                                   -ranking_engine.PSY_CLAMP, ranking_engine.PSY_CLAMP)
    q = quality or 0.0
    if not moat_blend:
        w = ranking_engine._drop_and_reweight(
            {"quality": 0.35, "mos": 0.25, "psy": 0.20, "disc": 0.20}, "disc")
        return {"quality": q * w["quality"], "mos": mos_c * w["mos"], "psy": psy_c * w["psy"]}
    w = dict(ranking_engine.MOAT_BLEND_WEIGHTS)
    if moat is None:
        moat_w = w.pop("moat")
        remaining = sum(w.values())
        w = {k: v + v * (moat_w / remaining) for k, v in w.items()}
        w = ranking_engine._drop_and_reweight(w, "disc")
        return {"quality": q * w["quality"], "mos": mos_c * w["mos"], "psy": psy_c * w["psy"]}
    w = ranking_engine._drop_and_reweight(w, "disc")
    return {"quality": q * w["quality"], "moat": moat * w["moat"],
            "mos": mos_c * w["mos"], "psy": psy_c * w["psy"]}


def _value_score_main_driver(row):
    """TASK 47 (Director-directed, 12 Nov 2026) - which single Value
    Score component ("Quality"/"Moat"/"MOS"/"Psychology") changed the
    most between TODAY'S plain formula (live Quality v1, no moat) and
    the final-combined setup (Quality v2 - falling back to v1 when
    missing, the SAME fallback _recompute_value_score_v2_moat() itself
    uses - blended with this row's own stored Moat score) - `row` is
    one top100_engine._build_best_by_ticker() row (needs "quality"/
    "quality_v2"/"mos_pct"/"psychology"/"moat"). None when neither
    formula produces any contribution change at all (defensive only -
    every real pool row has at least a Quality score, so this is
    normally only reachable for a degenerate all-zero row)."""
    quality_v1 = row.get("quality")
    quality_v2 = row.get("quality_v2")
    quality_new = quality_v2 if quality_v2 is not None else quality_v1
    old = _value_score_component_contributions(
        quality_v1, row.get("mos_pct"), row.get("psychology"), moat=None, moat_blend=False)
    new = _value_score_component_contributions(
        quality_new, row.get("mos_pct"), row.get("psychology"), moat=row.get("moat"), moat_blend=True)
    deltas = {comp: new.get(comp, 0.0) - old.get(comp, 0.0) for comp in ("quality", "moat", "mos", "psy")}
    if not any(deltas.values()):
        return None
    biggest = max(deltas.items(), key=lambda kv: abs(kv[1]))[0]
    return _VALUE_SCORE_COMPONENT_LABELS[biggest]


def quality_moat_by_ticker(log=print):
    """TASK 50 (Director-directed, 12 Nov 2026) - {ticker: {"quality":
    v1, "quality_v2": v2, "moat": moat}} for the owner-only Top 200
    Excel export's own Quality (v1)/Quality v2/Moat columns.

    Quality v1/v2/Moat are never stored on a top100_store pool row
    itself (save_pool()'s own column list has no such fields - see
    that function's own docstring) - they live only on each night's
    already-scanned universe rows, the exact same place quality_
    review_tables()/quality_on_sale_candidates() already read them
    from. Reusing _build_best_by_ticker(quality_exception_override=
    True) here (same override quality_on_sale_candidates() uses, so a
    ticker already admitted into the real Top 200 or a scoring
    candidate tab is never missing here for a reason unrelated to its
    own quality/moat data) is a plain re-read of already-saved scan
    JSON - no new network call, no new AI score, same cost class as
    the _build_best_by_ticker() call quality_on_sale_candidates()
    already pays. The export button is itself owner-only, so this
    extra pass is never charged to an ordinary visitor."""
    best_by_ticker, _ = _build_best_by_ticker(log=log, quality_exception_override=True)
    return {
        ticker: {"quality": row.get("quality"), "quality_v2": row.get("quality_v2"),
                 "moat": row.get("moat")}
        for ticker, row in best_by_ticker.items()
    }


def _dropout_review_flagged(moat, research_score, munger_quality, market_structure, quality_v1):
    """TASK 47's own "ANY of" rule for the Drop-outs to review table -
    the Director's own exact thresholds, one `if` per criterion so each
    reads back to its own named constant above."""
    if moat is not None and moat >= QUALITY_REVIEW_MOAT_FLOOR:
        return True
    if research_score is not None and research_score >= QUALITY_REVIEW_RESEARCH_SCORE_FLOOR:
        return True
    if munger_quality == "yes":
        return True
    if market_structure in QUALITY_REVIEW_STRUCTURE_FLAGS:
        return True
    if quality_v1 is not None and quality_v1 >= QUALITY_REVIEW_QUALITY_V1_FLOOR:
        return True
    return False


def _entrant_review_flagged(moat, research_score):
    """TASK 47's own entrant-review rule - Research Score < 50 OR Moat
    < 30. A ticker with NEITHER signal available (both None) is never
    flagged - "weak" can't be read off data that doesn't exist."""
    if research_score is not None and research_score < QUALITY_REVIEW_ENTRANT_RESEARCH_SCORE_CEILING:
        return True
    if moat is not None and moat < QUALITY_REVIEW_ENTRANT_MOAT_CEILING:
        return True
    return False


def quality_review_tables(sim_result, log=print):
    """TASK 47 (Director-directed, 12 Nov 2026, "needed for the
    Director's review tomorrow morning") - REPORT ONLY, no change to
    the live ranking, to `sim_result`'s own rows/cutoff, or to
    pool_change_impact_and_cost()'s own entrant/dropout counts:
    `sim_result` is simulate_pool_v2_moat_and_exception()'s own return
    dict (the "final combined" scenario - Quality v2 + Moat blend +
    the quality exception, all at once), compared against the LIVE
    pool (top100_store.current_pool()) - the exact same comparison
    pool_change_impact_and_cost() itself uses.

    "Drop-outs to review": every drop-out (in the live pool, not in
    `sim_result`'s own new pool) that meets ANY of the Director's own
    four criteria (see _dropout_review_flagged()'s own constants) -
    i.e. a company that still looks strong on at least one independent
    signal despite dropping out under the new setup.

    "Entrants to review": every entrant (in `sim_result`'s own new
    pool, not in the live pool) with Research Score < 50 OR Moat < 30
    - a company that looks weak on at least one independent signal
    despite being newly admitted.

    Both sorted by Research Score, descending - a ticker with no
    stored score yet sorts LAST (unknown, never treated as zero).

    Returns {"dropouts_to_review": [...], "entrants_to_review": [...]}
    - each row: ticker, company_name, sector, quality (v1), quality_v2,
    moat, research_score, munger_quality, market_structure, value_
    score_now (today's real, live-formula Value Score), value_score_
    new (this scenario's own value_score_v2_moat), below_cutoff (drop-
    outs only - `sim_result`'s own cutoff minus value_score_new,
    rounded to 1dp; None for an entrant, or when either figure is
    unavailable - e.g. this ticker is no longer eligible under the new
    setup at all, not merely out-ranked), main_driver (drop-outs only -
    the Value Score component whose weighted contribution changed most
    between today's formula and the new one, via _value_score_main_
    driver(); None for an entrant, or for a drop-out that's no longer
    eligible under the new setup at all - there's no "new formula" row
    to compare against in that case).

    A drop-out no longer eligible AT ALL under the new setup (not in
    `sim_result`'s own "rows" - e.g. it fails even with the quality
    exception forced on) still gets its own row here, built from the
    LIVE pool's own stored fields where the simulated row can't supply
    them (company_name/sector/value_score_now) - Quality v2/Moat/
    value_score_new/below_cutoff/main_driver simply read None/None for
    that row, same "never crash, show what's known" convention as
    every other report-only function in this module."""
    rows = sim_result.get("rows") or sim_result.get("rows_v2") or {}
    new_pool_tickers = sim_result.get("pool_tickers") or sim_result.get("pool_v2_tickers") or set()
    cutoff = sim_result.get("cutoff", sim_result.get("cutoff_v2"))
    live_pool_by_ticker = {r["ticker"]: r for r in top100_store.current_pool()}
    live_pool_tickers = set(live_pool_by_ticker.keys())

    dropout_tickers = sorted(live_pool_tickers - new_pool_tickers)
    entrant_tickers = sorted(new_pool_tickers - live_pool_tickers)

    def _row_for(ticker, is_dropout):
        sim_row = rows.get(ticker)
        live_row = live_pool_by_ticker.get(ticker)
        try:
            score_row = top100_store.latest_score_for_ticker(ticker, MODEL_TOP100)
        except Exception as e:
            log(f"[top100] quality_review_tables: score lookup failed for {ticker}: {e}")
            score_row = None
        research_score = composite_score(score_row) if score_row else None
        value_score_now = (sim_row or {}).get("value_score")
        if value_score_now is None and live_row is not None:
            value_score_now = live_row.get("value_score")
        value_score_new = (sim_row or {}).get("value_score_v2_moat")
        below_cutoff = None
        main_driver = None
        if is_dropout:
            if cutoff is not None and value_score_new is not None:
                below_cutoff = round(cutoff - value_score_new, 1)
            if sim_row is not None:
                main_driver = _value_score_main_driver(sim_row)
        return {
            "ticker": ticker,
            "company_name": (sim_row or {}).get("company_name") or (live_row or {}).get("company_name") or ticker,
            "sector": (sim_row or {}).get("sector") or (live_row or {}).get("sector"),
            "quality": (sim_row or {}).get("quality"),
            "quality_v2": (sim_row or {}).get("quality_v2"),
            "moat": (sim_row or {}).get("moat"),
            "research_score": research_score,
            "munger_quality": score_row.get("munger_quality") if score_row else None,
            "market_structure": score_row.get("market_structure") if score_row else None,
            "value_score_now": value_score_now,
            "value_score_new": value_score_new,
            "below_cutoff": below_cutoff,
            "main_driver": main_driver,
        }

    dropouts_to_review = [
        r for t in dropout_tickers
        for r in [_row_for(t, is_dropout=True)]
        if _dropout_review_flagged(r["moat"], r["research_score"], r["munger_quality"],
                                    r["market_structure"], r["quality"])
    ]
    entrants_to_review = [
        r for t in entrant_tickers
        for r in [_row_for(t, is_dropout=False)]
        if _entrant_review_flagged(r["moat"], r["research_score"])
    ]

    def _by_research_score_desc(r):
        rs = r["research_score"]
        return (rs is None, -(rs or 0.0))

    dropouts_to_review.sort(key=_by_research_score_desc)
    entrants_to_review.sort(key=_by_research_score_desc)

    return {"dropouts_to_review": dropouts_to_review, "entrants_to_review": entrants_to_review}


def estimate_degenerate_resend_cost_usd(rows):
    """Rough pre-action cost estimate for A2's "Clear and re-send"
    button - same packed-request estimate submit_nightly_batch() itself
    logs before submitting (_estimate_request_tokens()/_ESTIMATED_
    OUTPUT_TOKENS_PER_ENTRANT, packed up to TOP100_COMPANIES_PER_
    REQUEST at a time), applied to `rows` (degenerate_accepted_rows()'
    own output) as if they were tonight's only entrants. An order-of-
    magnitude figure for the owner to see BEFORE clicking the button,
    not a billing-accurate one - same caveat as every other pre-
    submission estimate in this module."""
    if not rows:
        return 0.0
    entrants = [{"ticker": r["ticker"], "company_name": r["company_name"], "sector": None} for r in rows]
    packs = [entrants[i:i + TOP100_COMPANIES_PER_REQUEST]
             for i in range(0, len(entrants), TOP100_COMPANIES_PER_REQUEST)]
    est_input_tokens = sum(_estimate_request_tokens(pack) for pack in packs)
    est_output_tokens = len(entrants) * _ESTIMATED_OUTPUT_TOKENS_PER_ENTRANT
    return estimate_batch_cost_usd(est_input_tokens, est_output_tokens)


def clear_degenerate_accepted_rows(rows, model=MODEL_TOP100, log=print):
    """A2's "Clear and re-send" action: deletes each of `rows`
    (degenerate_accepted_rows()' own output - never re-queried here,
    so the button deletes EXACTLY what the panel displayed, not
    whatever matches the filter at click time) via top100_store.
    delete_score() - the same path the 3 Oct retroactive sweep
    (run_degenerate_sweep_once()) used - so the normal nightly
    _unscored_tickers() picks them up and re-sends them like any other
    never-scored entrant. Triggers no batch itself; nothing happens
    until the next scheduled or owner-initiated submission. Logs the
    exact owner-specified line. Returns the list of tickers cleared."""
    cleared = []
    for row in rows:
        top100_store.delete_score(row["ticker"], row["quarter"], model, RUBRIC_VERSION)
        cleared.append(row["ticker"])
    if cleared:
        log(f"[top100] owner cleared {len(cleared)} degenerate-accepted row(s): "
            f"{', '.join(sorted(cleared))}")
    return cleared


def exhausted_failure_rows(model=MODEL_TOP100):
    """COMMIT 2 of instruction_top200_unrated_and_blank_replies_combined.md
    (5 Oct 2026, Director-directed, "A2's panel extended to list+clear
    exhausted-attempt companies too") - every stored FAILURE under the
    current rubric whose attempts have reached its own exhaustion
    ceiling (_failure_exhausted() - 5 for request_blank, 3 for every
    other reason), i.e. every UNRATED_FAILED ticker that is NOT also
    degenerate_accepted (that case already has its own list via
    degenerate_accepted_rows() - a ticker can only ever be in one of
    the two: a failure row and a score row are mutually exclusive per
    (ticker, model, rubric_version)). {"ticker", "company_name",
    "reason", "attempts", "failed_at"}, sorted by ticker. A NOT RATED-
    by-model row (score_row.not_rated True, degenerate_accepted False)
    has no failure row at all and can never appear here - by
    construction, since this reads top100_store.score_failures_for_
    model() alone, never top100_scores."""
    failures = top100_store.score_failures_for_model(model, RUBRIC_VERSION)
    pool_by_ticker = {
        row["ticker"]: row
        for row in (top100_store.current_pool() + top100_store.current_asx_extension())
    }
    out = []
    for ticker, failure in failures.items():
        if not _failure_exhausted(failure):
            continue
        out.append({
            "ticker": ticker,
            "company_name": (pool_by_ticker.get(ticker) or {}).get("company_name") or ticker,
            "reason": failure.get("reason"),
            "attempts": failure.get("attempts"),
            "failed_at": failure.get("failed_at"),
        })
    out.sort(key=lambda r: r["ticker"])
    return out


def clear_exhausted_failure_rows(rows, model=MODEL_TOP100, log=print):
    """COMMIT 2's own "Clear and re-send" action for exhausted_failure_
    rows()' output - deletes each failure row via top100_store.clear_
    score_failure() (exactly what `rows` was given, never re-queried
    here, same as clear_degenerate_accepted_rows()' own contract) so
    the normal nightly _unscored_tickers() treats this ticker as a
    brand-new entrant again, attempts reset to 0. Triggers no batch
    itself. Logs the exact owner-specified line. Returns the list of
    tickers cleared."""
    cleared = []
    for row in rows:
        top100_store.clear_score_failure(row["ticker"], model, RUBRIC_VERSION)
        cleared.append(row["ticker"])
    if cleared:
        log(f"[top100] owner cleared {len(cleared)} exhausted-failure row(s): "
            f"{', '.join(sorted(cleared))}")
    return cleared


# -----------------------------------------------------------------
# COMMIT 1 of instruction_top200_unrated_and_blank_replies_combined.md
# (5 Oct 2026, Director-directed): automatic per-market coverage count
# - no change to selection, to the public page, or to any request.
# -----------------------------------------------------------------

# Task's own threshold: a market needs at least this many RESOLVED
# (rated + unrated_model + unrated_failed - waiting companies excluded,
# since they haven't resolved to anything yet) companies before the
# unrated-share warning is meaningful at all, and fires only once the
# unrated share of those resolved companies exceeds this percent.
UNRATED_SHARE_WARNING_MIN_RESOLVED = 10
UNRATED_SHARE_WARNING_PCT = 10

# "Addition" (same commit): a large, well-known company ending up
# UNRATED_FAILED is itself a signal something's wrong - these are the
# seven index universes the task names, read from whatever each has
# saved (no network call - scan_store.load_scan_raw() is a disk read,
# and a universe with nothing saved/stale contributes no tickers,
# never raises).
LARGE_COMPANY_UNIVERSES = (
    "S&P 500", "Nasdaq 100", "Dow Jones 30",
    "ASX 200", "FTSE 100", "TSX 60", "Nikkei 225",
)


def _large_company_tickers():
    """Ticker set across every LARGE_COMPANY_UNIVERSES' own last saved
    scan (scan_store.load_scan_raw(), same default allow_private=False
    every other caller in this module uses - none of these seven index
    universes is ever privacy-gated in practice, but this keeps the
    convention uniform). Used only to flag an UNRATED_FAILED company
    worth a second look in Admin - never read by selection/scoring/
    ranking."""
    tickers = set()
    for universe in LARGE_COMPANY_UNIVERSES:
        try:
            payload = scan_store.load_scan_raw(universe)
        except Exception:
            payload = None
        if not payload:
            continue
        for row in payload.get("rows") or []:
            t = (row.get("Ticker") or "").strip().upper()
            if t:
                tickers.add(t)
    return tickers


def company_status(score_row, failure):
    """One of "rated"/"unrated_model"/"unrated_failed"/"waiting" - the
    task's own STEP A0 terms, worked out from stored data alone (no
    network call):
      - RATED: score_row exists, not_rated is falsy.
      - UNRATED_MODEL: score_row exists, not_rated is true,
        degenerate_accepted is falsy (the model's own judgement).
      - UNRATED_FAILED: EITHER score_row exists with not_rated AND
        degenerate_accepted true (the 2-consecutive-degenerate accept
        path), OR there is no score_row at all but `failure` has
        reached _failure_exhausted() under the current rubric (a
        request_blank/parse_error/missing_from_response/errored
        ticker that will never be retried again for this rubric).
      - WAITING: everything else - no score_row, and either no
        failure recorded at all, or one that hasn't exhausted its
        retries yet (still eligible for a future attempt)."""
    if score_row is not None:
        if score_row.get("not_rated"):
            return "unrated_failed" if score_row.get("degenerate_accepted") else "unrated_model"
        return "rated"
    if failure is not None and _failure_exhausted(failure):
        return "unrated_failed"
    return "waiting"


# -----------------------------------------------------------------
# COMMIT 3 of instruction_top200_unrated_and_blank_replies_combined.md
# (5 Oct 2026, Director-directed, owner-approved for build+push-on-go,
# switch OFF by default): unrated companies never hold one of the 200
# places - the next candidate in line on merit takes it instead.
# -----------------------------------------------------------------

# Never walk past this many positions beyond POOL_SIZE in the merit
# order looking for 200 RATED/WAITING candidates - the task's own cap,
# so a market flooded with unrated candidates can't make selection
# walk the entire merit-ordered list.
TOP200_BACKFILL_MAX = 60


def is_backfill_live():
    """The switch - same unset/""/0/off=OFF, 1/on=ON pattern as
    financials_classifier.is_financials_store_live()/scan_store.
    is_private_universe(). Re-read on every call (cheap - one env var
    lookup), never cached, so a changed Railway variable takes effect
    on the next request without a redeploy. Claude Code never sets
    this - the Director does, on Railway, after Andrew has read the
    dry run (COMMIT 3's own owner preview) and said yes."""
    raw = (os.environ.get("TOP200_BACKFILL_LIVE") or "").strip().lower()
    return raw in ("1", "on")


def preview_universes():
    """PART 5 STEP 5.2 of instruction_health_fixes_chart_and_new_
    markets.md (8 Oct 2026, Director-directed): TOP200_PREVIEW_
    UNIVERSES - comma-separated universe names (e.g. "FTSE 100, DAX"),
    re-split and re-read on every call, same unset/empty="nothing
    reads this list" pattern as every other switch in this module.
    Unset/empty -> [] - the owner preview panel (app.py) and this
    module's own cost-estimate log line are the ONLY two readers;
    _eligible_scan_payloads()/select_top100_pool()/save_pool() never
    read this at all, so an empty list changes nothing about which
    universes are eligible for the real, public pool."""
    raw = os.environ.get("TOP200_PREVIEW_UNIVERSES") or ""
    return [u.strip() for u in raw.split(",") if u.strip()]


def _log_preview_universe_cost_estimate(log=print):
    """PART 5 STEP 5.2 (8 Oct 2026, Director-directed): one
    informational log line per PRIVATE universe with a saved scan -
    reusing market_readiness_engine.top200_dry_run()'s own {candidate_
    count, no_stored_score_count, estimated_cost_usd} (the exact
    number the owner-only Market readiness panel already shows per
    universe - see app._render_market_readiness_panel()'s own "Top 200
    effect, dry run" section) so Andrew can see the one-time cost of
    adding any private market to TOP200_PREVIEW_UNIVERSES before ever
    setting it. Fires every run regardless of TOP200_PREVIEW_
    UNIVERSES's own value - purely advisory, nothing selected, nothing
    scored, no network call (scan_store.load_scan_raw() is a disk
    read), never raises - a reporting side effect, same posture as
    _log_coverage()."""
    try:
        for universe in scan_store.list_saved_universes(include_private=True):
            if not scan_store.is_private_universe(universe):
                continue
            payload = scan_store.load_scan_raw(universe, allow_private=True)
            rows = (payload or {}).get("rows") or []
            if not rows:
                continue
            dry = market_readiness_engine.top200_dry_run(rows)
            log(f"[top200-preview] {universe!r}: {dry['candidate_count']} candidate(s), "
                f"{dry['no_stored_score_count']} with no stored score yet, "
                f"est. one-time cost ${dry['estimated_cost_usd']:.2f}")
    except Exception as e:
        log(f"[top200-preview] cost-estimate logging failed (non-fatal): {e}")


def _log_preview_country_summary(log=print):
    """TASK 22 (Director-directed, 27 Oct 2026, "Foreign US-listed"),
    item 7's own exact log format: "[top200-preview] '<universe>': N
    candidates would enter, M would be displaced, cutoff X -> Y, est.
    one-time cost $Z" - one line per universe ACTUALLY named in
    preview_universes() (TOP200_PREVIEW_UNIVERSES), unlike _log_
    preview_universe_cost_estimate() above, which logs every private
    universe with a saved scan regardless of whether it's previewed at
    all. Calls preview_candidates_by_country() ONCE (never a second,
    independent computation of "would enter"/"would displace" - this
    reuses exactly what the owner-only preview panel itself already
    shows) plus market_readiness_engine.top200_dry_run() for the same
    cost figure _log_preview_universe_cost_estimate() already uses.

    N: entrant rows (this universe's own "universe" field, "enters_
    pool" True) across every market bucket that universe's rows landed
    in (ordinarily exactly one - peer_context.market_for() on a plain
    US ticker always resolves to "USA" - but this stays general rather
    than assuming "Foreign US-listed" specifically).

    M ("would be displaced"): would_displace[market] for every market
    bucket this universe's entrants appeared in, summed - would_
    displace is itself a PER-MARKET scenario (every candidate from
    that market bucket that clears the cutoff, not just this one
    universe's own), so M can overcount if another universe is ALSO
    being previewed into the SAME market bucket at the same time; this
    is disclosed in the log line itself via "(market: <bucket>)" so
    the Director can tell a mixed scenario apart from a clean one.

    Y ("new cutoff"): an APPROXIMATION, not a true re-ranked pool
    simulation (which would mean actually rebuilding the pool) - the
    LOWEST recomputed_value_score among this universe's own entrants,
    i.e. the weakest accepted newcomer becomes the new effective floor
    IF exactly its own entrants filled the vacated slots one-for-one.
    Unchanged (== the current cutoff X) when N is 0. Labelled "approx."
    in the log line itself so this is never mistaken for an exact
    figure.

    Never raises - a reporting side effect, same posture as _log_
    preview_universe_cost_estimate() above; any failure degrades to
    one "(non-fatal)" log line, never breaks the nightly selection this
    rides on."""
    try:
        universes = preview_universes()
        if not universes:
            return
        preview = preview_candidates_by_country()
        by_country = preview.get("by_country") or {}
        would_displace = preview.get("would_displace") or {}
        cutoff = preview.get("pool_cutoff")
        for universe in universes:
            entrants = []
            markets_touched = set()
            for market, rows in by_country.items():
                for r in rows:
                    if r.get("universe") == universe:
                        markets_touched.add(market)
                        if r.get("enters_pool"):
                            entrants.append(r)
            n_enter = len(entrants)
            m_displaced = sum(len(would_displace.get(m) or []) for m in markets_touched)
            new_cutoff_scores = [
                r["recomputed_value_score"] for r in entrants
                if r.get("recomputed_value_score") is not None
            ]
            new_cutoff = min(new_cutoff_scores) if new_cutoff_scores else cutoff
            payload = scan_store.load_scan_raw(universe, allow_private=True)
            rows = (payload or {}).get("rows") or []
            dry = market_readiness_engine.top200_dry_run(rows) if rows else {"estimated_cost_usd": 0.0}
            _cutoff_str = (
                f"{cutoff:.1f} -> {new_cutoff:.1f} (approx.)" if cutoff is not None and new_cutoff is not None
                else "no pool yet"
            )
            _market_str = ", ".join(sorted(markets_touched)) or "n/a"
            log(f"[top200-preview] {universe!r}: {n_enter} candidate(s) would enter, "
                f"{m_displaced} would be displaced (market: {_market_str}), "
                f"cutoff {_cutoff_str}, est. one-time cost ${dry['estimated_cost_usd']:.2f}")
    except Exception as e:
        log(f"[top200-preview] country-summary logging failed (non-fatal): {e}")


def preview_candidates_by_country():
    """PART 5 STEP 5.2, reworked by the Director's work queue TASK 1
    (13 Oct 2026, "make it a real would-be view"): {"by_country":
    {country: [row, ...]}, "excluded": [row, ...]} across every
    universe named in preview_universes(), each universe's rows read
    DIRECTLY via scan_store.load_scan_raw(universe, allow_private=True)
    - the exact same direct read market_readiness_engine.universe_
    readiness() already uses (PART 3) - never through _eligible_scan_
    payloads()/_build_best_by_ticker()/select_top100_pool(). This
    function is never called by, and never calls, any of those three
    - it cannot affect, and is never affected by, the real public
    pool's own selection.

    TASK 1a: every row is now filtered through _prescore_row_eligible()
    - the SAME per-row eligibility the real pool/pre-scoring already
    use (never a third, independently-derived copy) - before it can
    reach "by_country" at all. A row that fails goes into "excluded"
    instead, carrying "reason" (_prescore_exclusion_reason()'s own
    plain label: "fund"/"no value"/"price unit suspect"/"stale"/"model
    unreliable"/"fallback financials") and "universe" - never silently
    dropped. "excluded" is NOT deduped across universes - the same
    ticker excluded from two previewed universes for two different
    reasons shows both, since each is a genuine, independent exclusion
    the owner may want to see.

    TASK 1b: ELIGIBLE rows ARE deduped by ticker across every previewed
    universe - freshest payload generated_at wins, stored Long Score as
    tiebreak (a missing Long Score never wins over a real one) - the
    same "freshest row wins" philosophy _build_best_by_ticker() uses
    for the real pool (just simpler: no DCF-unreliable/fallback-
    financials exclusion needed here, TASK 1a's eligibility filter
    above already removed those rows). Each surviving row carries
    "universes" - every previewed universe this ticker was found
    ELIGIBLE in, sorted, always including the winning one - so the
    panel can show "also in: CAC 40" for a ticker previewed from more
    than one universe.

    TASK 1c: each eligible row also carries "composite" (top100_engine.
    composite_score() off this ticker's own current-rubric score, via
    top100_store.latest_scores_for_model() - None if never scored under
    the current rubric) and "pool_rank_if_added" (_preview_rank_
    against_pool(): the 1-based rank that composite would take against
    the CURRENT pool's own rated scores, via _current_pool_rated_
    composites() - None whenever composite is None, so the panel shows
    WAITING rather than a fabricated rank for an unscored candidate,
    exactly like a real unscored pool member).

    TASK 1d: "market" grouping is peer_context.market_for(ticker) -
    already recognises the five European suffixes (.DE/.PA/.AS/.SW/
    .ST) as of commit 6ffa7de (Proposal 4 of the 8 Oct fix-proposal
    round) - the "flagged, not fixed" gap this docstring used to
    describe is CLOSED, not reopened here; no change needed in
    peer_context.py for this task.

    Director's follow-up queue, TASK 2 (14 Oct 2026, "show who would
    actually enter"): root cause the Director named - select_top100_
    pool() keeps the top POOL_SIZE rows by RECOMPUTED Value Score
    (_recompute_value_score()), while "composite"/"pool_rank_if_added"
    above rank by Claude Research Score instead, so they can't show
    which candidates would actually enter the real pool. Each eligible
    row now also carries "recomputed_value_score" (_recompute_value_
    score(r) off the SAME raw row _build_best_by_ticker() would score -
    not a second formula) and "enters_pool" (True/False once a pool
    exists, else None - never a fabricated verdict against a pool that
    doesn't exist yet). The return value also carries three new keys:
    "pool_cutoff" (pool_value_score_cutoff(): the current pool's own
    200th member's Value Score, None if no pool yet), "would_enter_
    counts" ({country: N} - how many of that country's eligible rows
    have "enters_pool" True), and "would_displace" ({country: [...],
    ..., "all": [...]} - overnight queue TASK 3, 14 Oct 2026: ONE
    scenario per ACTUAL previewed country, keyed by that country's own
    name (never a hand-maintained list - any previewed country is
    covered automatically), plus the fixed "all" catch-all - each
    _pool_lowest_members() for that scenario's own would-enter count,
    each entry {"ticker", "country", "value_score"} for the CURRENT
    pool's own bottom N members that scenario's new entrants would
    push out).

    Row shape otherwise still matches market_readiness_engine.top20_
    by_value_score()'s own per-row dict (ticker/name/currency/price/
    intrinsic_value/mos_pct/growth_used/data_path/dividend_yield_pct/
    value_score), plus the TASK 1c/TASK 2 additions above. Sorted
    within each country by value_score descending, rows with no stored
    Long Score at all last (never dropped - same "never show nothing"
    rule top20_by_value_score() itself already follows). Returns
    {"by_country": {}, "excluded": []} if preview_universes() is empty -
    the one and only condition under which this returns nothing,
    matching every other switch's "unset = nothing" contract in this
    module (deliberately NOT given the three TASK 2 keys either - that
    shape is unchanged from before TASK 2 so a caller gating purely on
    "is this switch on" sees no difference)."""
    universes = preview_universes()
    if not universes:
        return {"by_country": {}, "excluded": []}

    financials_store_live = financials_classifier.is_financials_store_live()
    excluded = []
    # ticker -> (gen_dt, tie_break_score, row dict, winning universe, every
    # eligible universe seen for this ticker so far)
    best_by_ticker = {}
    for universe in universes:
        payload = scan_store.load_scan_raw(universe, allow_private=True)
        rows = (payload or {}).get("rows") or []
        gen_raw = (payload or {}).get("generated_at")
        try:
            gen_dt = datetime.fromisoformat(gen_raw) if gen_raw else None
        except ValueError:
            gen_dt = None
        if gen_dt is None:
            gen_dt = datetime.min.replace(tzinfo=timezone.utc)
        for r in rows:
            ticker = r.get("Ticker")
            if not ticker:
                continue
            if not _prescore_row_eligible(r, financials_store_live):
                excluded.append({
                    "ticker": ticker, "name": r.get("Company Name"),
                    "universe": universe,
                    "reason": _prescore_exclusion_reason(r, financials_store_live),
                })
                continue
            long_score = r.get("Long Score")
            tie_break = (long_score is not None, long_score if long_score is not None else 0)
            prev = best_by_ticker.get(ticker)
            if prev is None:
                best_by_ticker[ticker] = (gen_dt, tie_break, r, universe, {universe})
                continue
            prev[4].add(universe)
            if (gen_dt, tie_break) > (prev[0], prev[1]):
                best_by_ticker[ticker] = (gen_dt, tie_break, r, universe, prev[4])

    scores = top100_store.latest_scores_for_model(MODEL_TOP100, RUBRIC_VERSION)
    rated_composites = _current_pool_rated_composites()
    cutoff = pool_value_score_cutoff()
    by_country = {}
    for ticker, (gen_dt, tie_break, r, universe, seen_universes) in best_by_ticker.items():
        market = peer_context.market_for(ticker)
        composite = composite_score(scores.get(ticker))
        recomputed_value_score = _recompute_value_score(r)
        by_country.setdefault(market, []).append({
            "ticker": ticker, "name": r.get("Company Name"),
            "currency": fcf_valuation_engine.trading_currency_for(ticker, info=None),
            "price": r.get("Price"), "intrinsic_value": r.get("Intrinsic Value"),
            "mos_pct": r.get("MOS %"), "growth_used": r.get("Growth Used"),
            "data_path": r.get("FCF Source"), "dividend_yield_pct": r.get("Dividend Yield %"),
            "value_score": r.get("Long Score"), "universe": universe,
            "universes": sorted(seen_universes),
            "composite": composite,
            "pool_rank_if_added": _preview_rank_against_pool(composite, rated_composites),
            "recomputed_value_score": recomputed_value_score,
            "enters_pool": (recomputed_value_score > cutoff) if cutoff is not None else None,
            # TASK 22 (Director-directed, 27 Oct 2026, "Foreign US-
            # listed"): "market" above (peer_context.market_for()) is
            # the Top 200 BUCKET a ticker competes in (plain-ticker ->
            # "USA", same bucket as any domestic US stock) - a company
            # incorporated abroad but listed on NYSE/Nasdaq needs its
            # OWN home country shown too, so the owner isn't misled
            # into thinking a Brazilian bank is a US company. r.get()
            # (not a KeyError) so every OTHER universe's row - which
            # never carries "Home Country" at all - gets None here,
            # never a fabricated "USA".
            "home_country": r.get("Home Country"),
        })
    for market, rows in by_country.items():
        rows.sort(key=lambda r: (r["value_score"] is None, -(r["value_score"] or 0)))

    # Director's follow-up queue, TASK 2b/2c (14 Oct 2026): "would
    # enter" per country is a count of this SAME "enters_pool" flag
    # (None never counts as entering - no live pool, nothing to
    # compare against); "would displace" is the CURRENT pool's own
    # bottom N members (_pool_lowest_members(), N's own count, never a
    # second formula).
    #
    # Overnight queue TASK 3 (14 Oct 2026, "per-country displacement"):
    # generalized from the original two hand-picked scenarios (Canada
    # alone, every previewed country together) to ONE scenario per
    # ACTUAL previewed country, keyed by that country's own name - the
    # same key would_enter_counts already uses, never a hand-maintained
    # list of country names (so a newly previewed country - UK, France,
    # Germany, Netherlands, Sweden, Switzerland, or any future one - is
    # covered automatically, with no second place to remember to add
    # it). "all" stays as the fixed catch-all scenario alongside every
    # individual country's own.
    would_enter_counts = {
        market: sum(1 for row in rows if row["enters_pool"]) for market, rows in by_country.items()
    }
    all_would_enter = sum(would_enter_counts.values())
    would_displace = {
        market: _pool_lowest_members(count) for market, count in would_enter_counts.items()
    }
    would_displace["all"] = _pool_lowest_members(all_would_enter)
    return {
        "by_country": by_country, "excluded": excluded,
        "pool_cutoff": cutoff,
        "would_enter_counts": would_enter_counts,
        "would_displace": would_displace,
    }


# -----------------------------------------------------------------
# Top 200 pre-scoring promo (11 Oct 2026, Director-directed, Andrew's
# go, instruction_prescoring_promo.md) - "use part of Andrew's $100
# Anthropic promotional credit, hard cap $60, to pre-score the new-
# market companies most likely to enter the Top 200 once their
# country is added, so their analysis is already stored and they can
# join at no further cost." All THREE switches below must be validly
# set for this to do anything at all - unset/invalid on ANY of them
# (the default, every night outside 12/13 Oct) means submit_nightly_
# batch() never even calls _select_prescore_entrants()'s own candidate
# path, reproducing today's batch entrants byte-for-byte. The live
# Top 200 pool (select_top100_pool()/_build_best_by_ticker()/
# _eligible_scan_payloads()) is never touched by anything below -
# every function here is new and standalone, never shared with that
# selection path, so nothing here can change what it returns.
# -----------------------------------------------------------------

def prescore_universes():
    """TOP200_PRESCORE_UNIVERSES - comma-separated universe names
    (e.g. "TSX Composite, FTSE 100"), re-split and re-read on every
    call, same pattern as preview_universes() above. Unset/empty ->
    []."""
    raw = os.environ.get("TOP200_PRESCORE_UNIVERSES") or ""
    return [u.strip() for u in raw.split(",") if u.strip()]


def prescore_budget_usd():
    """TOP200_PRESCORE_BUDGET_USD - the TOTAL actual-spend cap across
    every night this feature runs. Missing or invalid (not a positive
    number) -> None, this switch's own "off" value - the instruction's
    own explicit rule ("a missing or invalid value means off")."""
    raw = os.environ.get("TOP200_PRESCORE_BUDGET_USD")
    if raw is None or not raw.strip():
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if value > 0 else None


def prescore_until():
    """TOP200_PRESCORE_UNTIL - the last UTC date this feature may run
    (e.g. "2026-10-13"). Missing or unparseable -> None - treated as
    this switch's own "off" value too, same as the other two, so the
    feature can never run with no end date by accident (the
    instruction's own "all unset = feature off" framing applied to
    each switch individually)."""
    raw = os.environ.get("TOP200_PRESCORE_UNTIL")
    if not raw or not raw.strip():
        return None
    try:
        return datetime.fromisoformat(raw.strip()).date()
    except ValueError:
        return None


def is_prescore_active(today=None):
    """(bool, reason) - all-unset-or-invalid = off ("switch unset").
    `reason` is None when active, else one of "switch unset" / "past
    UNTIL" / "budget reached" - the exact three tokens the
    instruction's own Logging section names. `today` is injectable
    for tests; defaults to a fresh UTC read."""
    universes = prescore_universes()
    budget = prescore_budget_usd()
    until = prescore_until()
    if not universes or budget is None or until is None:
        return False, "switch unset"
    today = today or datetime.now(timezone.utc).date()
    if today > until:
        return False, "past UNTIL"
    if top100_store.get_prescore_cumulative_cost() >= budget:
        return False, "budget reached"
    return True, None


def _prescore_failure_blocks(ticker, failures, now):
    """The instruction's own, deliberately simpler, failure exclusion
    for pre-scoring: "exclude tickers that already have a score... or
    a failure still inside its retry window" - nothing about
    TOP100_FAILURE_MAX_ATTEMPTS/exhaustion, unlike _unscored_tickers()'s
    own _failure_blocks() closure (the normal nightly path), which
    permanently skips an exhausted ticker. Pre-scoring is a one-time
    opportunistic shot across two nights, not a forever-retrying
    nightly job - once a failure's own TOP100_FAILURE_RETRY_HOURS
    window has passed, this ticker is eligible for pre-scoring again
    regardless of its past attempt count, exactly matching the
    instruction's own literal wording (it names only the retry
    window, never an attempts ceiling)."""
    failure = failures.get(ticker)
    if failure is None:
        return False
    failed_at = failure.get("failed_at")
    if not failed_at:
        return False
    try:
        failed_dt = datetime.fromisoformat(failed_at)
        if failed_dt.tzinfo is None:
            failed_dt = failed_dt.replace(tzinfo=timezone.utc)
    except Exception:
        return False
    return (now - failed_dt).total_seconds() < TOP100_FAILURE_RETRY_HOURS * 3600


def _prescore_row_eligible(row, financials_store_live):
    """Per-row "normal pool eligibility filters" (the instruction's
    own wording) for a pre-score candidate - mirrors _build_best_by_
    ticker()'s own per-row checks (stale / DCF-unreliable / fallback-
    financials - see _is_flagged_stale()/_is_dcf_unreliable()/
    _financials_pool_ineligible()'s own docstrings), PLUS the two
    extra exclusions the instruction lists BY NAME that the normal
    pool doesn't check directly (funds, no Intrinsic Value - see
    _build_best_by_ticker()'s own docstring: it only checks "Long
    Score is None", not these two).

    Deliberately does NOT call is_top200_excluded() or scan_store.
    is_private_universe() - eligibility here is ROW-level only, never
    a universe-level gate, so it makes no difference whether a listed
    TOP200_PRESCORE_UNIVERSES entry is private (e.g. Nikkei 225,
    DAX - not yet public on the Scanner at all) or merely Top-200-
    excluded while already PUBLIC (e.g. FTSE 100/FTSE 250/TSX
    Composite since push 2, 5711c3c, or TSX 60 since 641a2a6/53d7e55
    - visible on the Scanner but still excluded from the live Top 200
    by is_top200_excluded()'s own default derivation) - both are
    candidate sources pre-scoring exists to help: a country whose
    data is visible but hasn't yet been given a Top 200 slot. Director
    follow-up (11 Oct 2026, tests/test_prescore_public_top200_
    excluded_universes.py) confirmed this directly: no code change
    was needed here, only this comment, which previously (wrongly)
    assumed every configured entry would always be private. This
    function, and every other one in this pre-scoring section, is
    intentionally standalone - never a shared call into select_
    top100_pool()'s own private closures - so nothing about this
    feature can ever change the live pool's own output, regardless of
    which universes are listed."""
    if row.get("Is Fund"):
        return False
    if row.get("Intrinsic Value") is None:
        return False
    if row.get("price_unit_suspect"):
        return False
    if _is_flagged_stale(row):
        return False
    if _is_dcf_unreliable(row) or resolver_engine.dcf_looks_unreliable(
        row.get("Intrinsic Value"), row.get("Price")
    ):
        return False
    if financials_store_live and _financials_pool_ineligible(row):
        return False
    return True


def _prescore_exclusion_reason(row, financials_store_live):
    """Director's work queue, TASK 1a (13 Oct 2026): a plain, named
    reason a row is NOT eligible, for the Top 200 preview panel's own
    collapsed "excluded" section - never a silent drop. The actual
    eligible/excluded SPLIT always comes from calling _prescore_row_
    eligible() itself (that function is never reimplemented here,
    per the task's own "do not write a third copy" instruction) - this
    is called only AFTER that check has already returned False, purely
    to label WHICH of its own named checks fired, by calling those
    SAME helpers again (_is_flagged_stale()/_is_dcf_unreliable()/
    resolver_engine.dcf_looks_unreliable()/_financials_pool_ineligible())
    in the same order. None if somehow none of them explain it (should
    not happen if _prescore_row_eligible() already said False) - never
    guesses a reason it can't support from the row's own stored data."""
    if row.get("Is Fund"):
        return "fund"
    if row.get("Intrinsic Value") is None:
        return "no value"
    if row.get("price_unit_suspect"):
        return "price unit suspect"
    if _is_flagged_stale(row):
        return "stale"
    if _is_dcf_unreliable(row) or resolver_engine.dcf_looks_unreliable(
        row.get("Intrinsic Value"), row.get("Price")
    ):
        return "model unreliable"
    if financials_store_live and _financials_pool_ineligible(row):
        return "fallback financials"
    return None


def _current_pool_rated_composites():
    """Director's work queue, TASK 1c (13 Oct 2026): descending list of
    composite_score() for every current_pool() ticker that has a
    CURRENT-rubric score and isn't NOT RATED (composite is not None) -
    the same "rated" definition top100_render._sort_and_gate_rated()
    uses. Reads the exact same top100_store primitives top100_render.
    _enriched_pool() does (current_pool()/latest_scores_for_model()) -
    not reimplemented here, just assembled in this module instead of
    that one, because top100_render.py already imports top100_engine.py
    (this module importing it back would be circular). Deliberately
    skips _enriched_pool()'s own previous-rubric fallback - a
    presentation nicety for the real page, irrelevant here since an
    unscored preview candidate already shows WAITING via _preview_
    rank_against_pool() returning None, never a stale-rubric composite
    standing in for a real current-rubric one."""
    pool = top100_store.current_pool()
    scores = top100_store.latest_scores_for_model(MODEL_TOP100, RUBRIC_VERSION)
    composites = []
    for row in pool:
        composite = composite_score(scores.get(row["ticker"]))
        if composite is not None:
            composites.append(composite)
    composites.sort(reverse=True)
    return composites


def _preview_rank_against_pool(composite, rated_composites):
    """Director's work queue, TASK 1c: the 1-based rank `composite`
    would take if inserted into `rated_composites` (already sorted
    descending, from _current_pool_rated_composites()) - 1 plus however
    many pool rows strictly outscore it. None in, None out - a
    candidate with no stored composite never gets a fabricated rank;
    the caller shows WAITING for that case instead, exactly like a real
    unscored pool member."""
    if composite is None:
        return None
    return 1 + sum(1 for c in rated_composites if c > composite)


def pool_value_score_cutoff():
    """Director's follow-up queue, TASK 2a (14 Oct 2026): the recomputed
    Value Score of the CURRENT pool's own 200th (lowest-scoring) member -
    the exact threshold select_top100_pool() cuts its merit-ordered list
    at (pool = _merit_ordered[:POOL_SIZE] in the non-backfill path; the
    backfill-adjusted pool when TOP200_BACKFILL_LIVE is on). Not
    recomputed here - top100_store.current_pool()'s own stored
    "value_score" column IS the recomputed Value Score _build_best_by_
    ticker() already wrote for every row at selection time (see its own
    "recomputed_value_score = _recompute_value_score(row)" line above),
    so the saved pool's own lowest value is that same number, never a
    second formula. current_pool() is already Value Score descending,
    so the lowest is simply its own last row. None if no selection has
    ever run (empty pool)."""
    pool = top100_store.current_pool()
    if not pool:
        return None
    return pool[-1]["value_score"]


def _pool_lowest_members(n):
    """Director's follow-up queue, TASK 2c ("would displace"): the
    bottom `n` CURRENT pool members by their own already-stored
    (recomputed) Value Score - ticker/country/value_score only.
    top100_store.current_pool() is already Value Score descending, so
    this is simply its own last `n` rows, read back - no second sort,
    no second formula. [] for n <= 0 or a pool with fewer than `n`
    members (nothing meaningful to show rather than a partial list)."""
    if n <= 0:
        return []
    pool = top100_store.current_pool()
    if n > len(pool):
        return []
    return [
        {"ticker": row["ticker"], "country": peer_context.market_for(row["ticker"]),
         "value_score": row["value_score"]}
        for row in pool[-n:]
    ]


def _prescore_candidates(model, log=print):
    """Ranked, eligible, not-yet-scored pre-score candidates across
    every universe named in prescore_universes() - the instruction's
    own candidate-selection steps 1-3. Each row's own shape matches
    submit_nightly_batch()'s own entrant shape ({"ticker",
    "company_name", "sector", "most_recent_quarter"}, plus an internal
    "_universe" key stripped before that function ever builds a
    request from it) so it can be appended straight into that
    function's own packing/custom_id_map logic with no further
    conversion.

    Ranked by the SAME field pool selection itself uses
    (_recompute_value_score() - "Value Score"), descending, across
    ALL listed universes TOGETHER (the instruction's own wording) - a
    ticker appearing in more than one listed universe keeps only its
    highest-value_score row (same "best row wins" philosophy as
    _build_best_by_ticker()'s own per-ticker dedupe, just keyed on
    value_score alone here since there is no score yet to prefer
    freshness by).

    Returns the full ranked list - callers are responsible for their
    own capacity/budget slicing (this function has no opinion on how
    many of its own candidates actually get queued tonight)."""
    universes = prescore_universes()
    if not universes:
        return []
    latest = top100_store.latest_scores_for_model(model, RUBRIC_VERSION)
    failures = top100_store.score_failures_for_model(model, RUBRIC_VERSION)
    financials_store_live = financials_classifier.is_financials_store_live()
    now = datetime.now(timezone.utc)
    best_by_ticker = {}
    for universe in universes:
        payload = scan_store.load_scan_raw(universe, allow_private=True)
        # Director's overnight queue, TASK 4 (12 Oct 2026): a listed
        # pre-score universe with no saved scan, or a degraded one, was
        # silently skipped - no log line named it or explained why
        # (the finding from the earlier TASK 2 commit's own test).
        # Logging only - the skip itself (and therefore every candidate
        # this function returns) is completely unchanged.
        if not payload:
            log(f"[prescore] skipped {universe!r} - no saved scan on disk")
            continue
        if payload.get("degraded"):
            log(f"[prescore] skipped {universe!r} - degraded scan")
            continue
        for row in payload.get("rows") or []:
            try:
                ticker = (row.get("Ticker") or "").strip().upper()
                if not ticker:
                    continue
                if not _prescore_row_eligible(row, financials_store_live):
                    continue
                if latest.get(ticker) is not None:
                    continue
                if _prescore_failure_blocks(ticker, failures, now):
                    continue
                value_score = _recompute_value_score(row)
                prev = best_by_ticker.get(ticker)
                if prev is not None and (prev["value_score"] or 0) >= (value_score or 0):
                    continue
                best_by_ticker[ticker] = {
                    "ticker": ticker,
                    "company_name": row.get("Company Name"),
                    "sector": scanner_engine.sector_for_ticker(ticker, scan_row=row),
                    "most_recent_quarter": row.get("Most Recent Quarter"),
                    "value_score": value_score,
                    "_universe": universe,
                }
            except Exception as e:
                log(f"[prescore] skipping row with eligibility-check error "
                    f"({row.get('Ticker', '?')!r} in {universe}): {e}")
                continue
    return sorted(best_by_ticker.values(), key=lambda r: r["value_score"] or 0, reverse=True)


def _trim_prescore_to_budget(candidates, cumulative_actual, budget):
    """The instruction's own budget rule: "trim the pre-score list so
    that cumulative actual spend plus tonight's estimate stays <=
    BUDGET." `candidates` is expected to already be capacity-trimmed
    (whatever room is left in tonight's batch/daily caps) before this
    is called. Binary search on count - estimate_degenerate_resend_
    cost_usd() (the existing estimator this reuses - same packed-
    request token estimate submit_nightly_batch() itself logs before
    submitting) is monotonically non-decreasing in len(rows) (more
    rows never means fewer packed requests), so the largest count that
    fits under budget is well-defined. Returns (kept, est_cost_for_
    kept) - kept is always a PREFIX of `candidates` (the top-ranked
    ones), never a different subset, so "take from the top" (the
    instruction's own wording) holds even after this trims for
    budget."""
    if not candidates:
        return [], 0.0
    lo, hi = 0, len(candidates)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        est = estimate_degenerate_resend_cost_usd(candidates[:mid]) if mid else 0.0
        if cumulative_actual + est <= budget:
            lo = mid
        else:
            hi = mid - 1
    kept = candidates[:lo]
    return kept, (estimate_degenerate_resend_cost_usd(kept) if kept else 0.0)


def _select_prescore_entrants(normal_entrant_count, daily_entrants_so_far, today, log=print):
    """Called only from submit_nightly_batch()'s own "not force" path,
    AFTER the normal entrants list is already finalized and capped -
    "normal nightly newcomers always go first" (the instruction's own
    capacity rule) is enforced simply by this function never being
    consulted until that count is already fixed. Returns [(row,
    "prescore"), ...], already trimmed to whatever capacity AND budget
    room is left tonight - [] (with an explanatory log line) when the
    feature is off, or when no room/budget is left. Never raises - any
    error here must never break the normal nightly submission it rides
    along with."""
    try:
        active, reason = is_prescore_active(today=today)
        if not active:
            if prescore_universes() or prescore_budget_usd() is not None or prescore_until() is not None:
                # At least one switch is set but the feature still
                # isn't fully active - surface why, so a half-
                # configured set of switches is never silently a no-
                # op. When EVERY switch is unset (the default, every
                # night outside 12/13 Oct), log nothing at all - byte-
                # identical to before this feature existed, per the
                # instruction's own test requirement.
                log(f"[prescore] off - {reason}")
            return []
        batch_room = MAX_NIGHTLY_SCORES - normal_entrant_count
        daily_room = TOP100_MAX_ENTRANTS_PER_UTC_DAY - daily_entrants_so_far - normal_entrant_count
        room = max(0, min(batch_room, daily_room))
        if room <= 0:
            log("[prescore] 0 candidates queued - no room left under tonight's batch/daily caps")
            return []
        candidates = _prescore_candidates(MODEL_TOP100, log=log)[:room]
        if not candidates:
            log("[prescore] 0 candidates queued - every eligible row is already scored or blocked")
            return []
        budget = prescore_budget_usd()
        cumulative_actual = top100_store.get_prescore_cumulative_cost()
        kept, est_cost = _trim_prescore_to_budget(candidates, cumulative_actual, budget)
        if not kept:
            log(f"[prescore] 0 candidates queued - budget reached (cumulative actual "
                f"${cumulative_actual:.2f} of ${budget:.2f}, nothing more fits tonight)")
            return []
        kept_universe_counts = {}
        for c in kept:
            kept_universe_counts[c["_universe"]] = kept_universe_counts.get(c["_universe"], 0) + 1
        breakdown = ", ".join(
            f"{u} {kept_universe_counts[u]}" for u in prescore_universes() if u in kept_universe_counts
        )
        log(f"[prescore] night {today.isoformat()}: {len(kept)} candidates queued "
            f"({breakdown}), est ${est_cost:.2f}; cumulative actual ${cumulative_actual:.2f} "
            f"of ${budget:.2f}")
        return [
            ({"ticker": c["ticker"], "company_name": c["company_name"],
              "sector": c["sector"], "most_recent_quarter": c["most_recent_quarter"]},
             "prescore")
            for c in kept
        ]
    except Exception as e:
        log(f"[prescore] selection failed (non-fatal, tonight's normal entrants are unaffected): {e}")
        return []


def _apply_backfill(merit_ordered, model=MODEL_TOP100):
    """Pure function, no store write, no log call - the one computation
    shared by the switch-ON selection path, the switch-OFF dry-run log
    line, and the owner preview panel, so all three can never disagree
    with each other. `merit_ordered`: the FULL value_score-descending
    candidate list exactly as select_top100_pool() builds it today
    (sorted(best_by_ticker.values(), key=value_score, reverse=True)),
    not yet sliced to POOL_SIZE.

    Walks `merit_ordered` in order, classifying each candidate via
    company_status(). A candidate that is "unrated_model" or
    "unrated_failed" is set aside and does not count; RATED or WAITING
    counts. Stops counting at POOL_SIZE, and never looks past position
    POOL_SIZE + TOP200_BACKFILL_MAX regardless.

    A3 amendment of instruction_top200_amendments_and_currency_view.md
    (5 Oct 2026, Director-directed, "the public list is filled to 200
    with rated companies"): once the scored set above is built, if W of
    its own "counted" rows are WAITING, the SAME walk continues (same
    merit order, same POOL_SIZE + TOP200_BACKFILL_MAX ceiling, picking
    up exactly where the scored-set walk left off) for up to W further
    candidates that are ALREADY RATED - every UNRATED_MODEL/UNRATED_
    FAILED/WAITING candidate encountered along the way is skipped
    (never added to `set_aside` a second time, never counted) - these
    are "standins": never newly scored (a standin always already has a
    current-rubric score), present purely so the public ranked list
    can still show up to 200 RATED companies when the scored set itself
    contains WAITING rows. A WAITING candidate itself is NEVER a
    standin - only "rated" candidates qualify.

    Returns {"counted": [row, ...], "set_aside": [(row, status), ...],
    "standins": [row, ...], "short": bool}. "counted" is Value Score
    descending (merit_ordered's own order, filtered) - a WAITING
    candidate counts and keeps its place exactly where it already sat
    in merit order, so no replacement is ever pulled into THE SCORED
    SET for it (standins are a separate, additional set, never a
    replacement inside `counted` itself). "short" is True when fewer
    than POOL_SIZE candidates were counted within the walked window -
    the caller logs the WARNING line for that case; "short" is about
    the SCORED SET only and is never affected by how many standins
    were found (a standin can never make up for an unfilled scored-set
    slot - that would mean scoring something, which standins never
    do)."""
    latest = top100_store.latest_scores_for_model(model, RUBRIC_VERSION)
    failures = top100_store.score_failures_for_model(model, RUBRIC_VERSION)
    counted = []
    set_aside = []
    limit = POOL_SIZE + TOP200_BACKFILL_MAX
    walked = 0
    for row in merit_ordered[:limit]:
        walked += 1
        status = company_status(latest.get(row["ticker"]), failures.get(row["ticker"]))
        if status in ("unrated_model", "unrated_failed"):
            set_aside.append((row, status))
            continue
        counted.append(row)
        if len(counted) >= POOL_SIZE:
            break

    waiting_count = sum(
        1 for row in counted
        if company_status(latest.get(row["ticker"]), failures.get(row["ticker"])) == "waiting"
    )
    counted_tickers = {r["ticker"] for r in counted}
    set_aside_tickers = {r["ticker"] for r, _status in set_aside}
    standins = _standins_from_remaining(
        merit_ordered[walked:limit], counted_tickers, set_aside_tickers, waiting_count, model=model)
    return {
        "counted": counted, "set_aside": set_aside, "standins": standins,
        "short": len(counted) < POOL_SIZE,
    }


def _standins_from_remaining(remaining_candidates, already_tickers, set_aside_tickers, waiting_count,
                              model=MODEL_TOP100):
    """A3 amendment of instruction_top200_amendments_and_currency_view.md
    (5 Oct 2026, Director-directed) - the shared stand-in walk, used by
    _apply_backfill() for the main 200 AND, identically, by select_
    top100_pool()'s own ASX-extension block ("the same rule applies to
    the Top 20 tabs and the ASX extension"). Walks `remaining_
    candidates` (already in the right merit order - the tail of
    whatever list the caller was walking) and returns up to
    `waiting_count` rows that are ALREADY RATED, skipping any ticker
    already in `already_tickers`/`set_aside_tickers` and any candidate
    that is UNRATED_MODEL/UNRATED_FAILED/WAITING - a standin is never
    newly scored, never a WAITING candidate, and never re-adds anyone
    to the caller's own set-aside bookkeeping (that stays the caller's
    responsibility, recorded once, during its own primary walk)."""
    if waiting_count <= 0:
        return []
    latest = top100_store.latest_scores_for_model(model, RUBRIC_VERSION)
    failures = top100_store.score_failures_for_model(model, RUBRIC_VERSION)
    standins = []
    for row in remaining_candidates:
        if len(standins) >= waiting_count:
            break
        ticker = row["ticker"]
        if ticker in already_tickers or ticker in set_aside_tickers:
            continue
        if company_status(latest.get(ticker), failures.get(ticker)) == "rated":
            standins.append(row)
    return standins


def _backfill_summary(merit_ordered, backfill, model=MODEL_TOP100):
    """Shared by the live backfill log line, the switch-OFF dry-run
    line, and the owner preview panel - {"set_aside_model": [...],
    "set_aside_failed": [...], "pulled_in": [...], "new_to_score": int,
    "est_cost_usd": float, "standin_tickers": [...], "scored_set_rated":
    int, "scored_set_waiting": int, "public_list_count": int}.
    "pulled_in": tickers in backfill["counted"] that were NOT among
    the first POOL_SIZE positions of `merit_ordered` (i.e. genuinely
    brought in to fill a gap left by a set-aside candidate).
    "new_to_score": how many of those pulled-in tickers are WAITING
    (never scored at all yet under this rubric - the ones a future
    batch will actually have to pay for); est_cost_usd estimates
    scoring exactly those at the current per-company batch rate.

    A3 amendment of instruction_top200_amendments_and_currency_view.md
    (5 Oct 2026, Director-directed): "standin_tickers" is backfill[
    "standins"]'s own tickers, sorted; "scored_set_rated"/"scored_set_
    waiting" are R/W from the task's own "public list would show P of
    200 (scored-set rated R + stand-ins S)" wording; "public_list_
    count" is R + len(standins) - the actual number of RATED companies
    the public page would show (never more than POOL_SIZE, since
    R <= POOL_SIZE - waiting_count and standins is capped at exactly
    waiting_count by _apply_backfill() itself)."""
    baseline_tickers = {r["ticker"] for r in merit_ordered[:POOL_SIZE]}
    counted_tickers = {r["ticker"] for r in backfill["counted"]}
    pulled_in = sorted(counted_tickers - baseline_tickers)
    set_aside_model = sorted(row["ticker"] for row, status in backfill["set_aside"] if status == "unrated_model")
    set_aside_failed = sorted(row["ticker"] for row, status in backfill["set_aside"] if status == "unrated_failed")
    latest = top100_store.latest_scores_for_model(model, RUBRIC_VERSION)
    failures = top100_store.score_failures_for_model(model, RUBRIC_VERSION)
    pulled_in_rows_by_ticker = {r["ticker"]: r for r in backfill["counted"] if r["ticker"] in pulled_in}
    new_to_score = [
        t for t in pulled_in
        if company_status(latest.get(t), failures.get(t)) == "waiting"
    ]
    new_to_score_rows = [pulled_in_rows_by_ticker[t] for t in new_to_score]
    est_cost_usd = estimate_degenerate_resend_cost_usd(new_to_score_rows) if new_to_score_rows else 0.0

    scored_set_waiting = sum(
        1 for row in backfill["counted"]
        if company_status(latest.get(row["ticker"]), failures.get(row["ticker"])) == "waiting"
    )
    scored_set_rated = len(backfill["counted"]) - scored_set_waiting
    standin_tickers = sorted(r["ticker"] for r in backfill["standins"])
    return {
        "set_aside_model": set_aside_model, "set_aside_failed": set_aside_failed,
        "pulled_in": pulled_in, "new_to_score": len(new_to_score), "est_cost_usd": est_cost_usd,
        "standin_tickers": standin_tickers,
        "scored_set_rated": scored_set_rated, "scored_set_waiting": scored_set_waiting,
        "public_list_count": scored_set_rated + len(standin_tickers),
    }


def backfill_preview(log=print, model=MODEL_TOP100):
    """COMMIT 3's own "Top 200 backfill preview" (owner-only Admin
    panel, work with the switch OFF) - computes EXACTLY what tonight's
    selection would look like with TOP200_BACKFILL_LIVE=1, from the
    SAME merit-ordered candidate list select_top100_pool() itself
    would build (_build_best_by_ticker(), read-only - reads already-
    saved scan files, no network call), WITHOUT ever calling top100_
    store.save_pool()/update_pool_presence()/_fill_missing_sectors() -
    no write, no live yfinance call, no batch triggered. Ignores the
    actual env var entirely (this is a preview of the ON state,
    regardless of which state is really active) - top100_render.py's
    preview button is the only caller.

    Returns {"pool": [...], "extension": [...], "set_aside": [...],
    "summary": {...}}. "pool"/"extension"/"set_aside" rows are each
    pre-enriched with "score_row"/"composite"/"score_failure" (shaped
    exactly like top100_render._enrich_rows()' own output, minus the
    previous-rubric fallback that function also applies - a minor,
    display-only simplification: right after a rubric bump every
    pooled row already shows the AWAITING/fallback chip via the real
    page regardless) so the Admin panel can feed them straight into
    the same row-rendering functions the real public page uses, with
    no duplicated rendering logic. "extension" mirrors today's ASX-
    extension rule unchanged (never backfilled itself - see COMMIT 3's
    own "Top 20 tabs" report section for why), filtered to exclude any
    ticker this preview set aside."""
    best_by_ticker, _eligible_count = _build_best_by_ticker(log=log)
    merit_ordered = sorted(best_by_ticker.values(), key=lambda r: r["value_score"], reverse=True)
    backfill = _apply_backfill(merit_ordered, model=model)
    summary = _backfill_summary(merit_ordered, backfill, model=model)
    # A3 amendment of instruction_top200_amendments_and_currency_view.md
    # (5 Oct 2026, Director-directed): standins are ordinary pool
    # members in the preview too, exactly mirroring select_top100_
    # pool()'s own switch-ON branch, so the Admin preview can never
    # disagree with what the live switch would actually produce.
    pool = backfill["counted"] + backfill["standins"]
    pool_tickers = {r["ticker"] for r in pool}
    set_aside_rows = []
    for row, status in backfill["set_aside"]:
        row["backfill_set_aside_status"] = status
        set_aside_rows.append(row)
    set_aside_tickers = {r["ticker"] for r in set_aside_rows}

    au_in_pool = sum(1 for t in pool_tickers if t.endswith(".AX"))
    extension = []
    if au_in_pool < TOP20_AU_TARGET:
        needed = TOP20_AU_TARGET - au_in_pool
        _au_sorted_candidates = sorted(
            (r for t, r in best_by_ticker.items()
             if t.endswith(".AX") and t not in pool_tickers and t not in set_aside_tickers),
            key=lambda r: r["value_score"], reverse=True,
        )
        extension = _au_sorted_candidates[:needed]
        # A3 amendment: the same stand-in rule as the ASX extension
        # block in select_top100_pool() itself.
        _preview_latest = top100_store.latest_scores_for_model(model, RUBRIC_VERSION)
        _preview_failures = top100_store.score_failures_for_model(model, RUBRIC_VERSION)
        _au_waiting_count = sum(
            1 for row in extension
            if company_status(_preview_latest.get(row["ticker"]), _preview_failures.get(row["ticker"])) == "waiting"
        )
        _au_already = {r["ticker"] for r in extension}
        extension = extension + _standins_from_remaining(
            _au_sorted_candidates[needed:], _au_already, set_aside_tickers, _au_waiting_count, model=model)

    latest = top100_store.latest_scores_for_model(model, RUBRIC_VERSION)
    failures = top100_store.score_failures_for_model(model, RUBRIC_VERSION)

    def _enrich(row):
        score_row = latest.get(row["ticker"])
        return {**row, "score_row": score_row, "composite": composite_score(score_row),
                "is_fallback_score": False, "score_failure": failures.get(row["ticker"])}

    return {
        "pool": [_enrich(r) for r in pool],
        "extension": [_enrich(r) for r in extension],
        "set_aside": set_aside_rows,
        "summary": summary,
    }


# -----------------------------------------------------------------
# COMMIT 4 of instruction_top200_unrated_and_blank_replies_combined.md
# (5 Oct 2026, Director-directed, switch TOP200_SCHEMA_MODE, unset by
# default = "legacy"): "ticker"'s own position in the per-company
# request schema moves to first when the switch is set to
# "ticker_first" - nothing else about the schema, prompt, model, or
# request shape changes. See _company_item_schema()'s own docstring
# for the one-line diff this produces.
# -----------------------------------------------------------------

_SCHEMA_MODE_WARNED_VALUES = set()


def top200_schema_mode(log=print):
    """"legacy" (the default) or "ticker_first". Same unset/""=legacy
    convention as every other switch in this module, but unlike is_
    backfill_live()'s plain on/off this one reads a STRING value with
    a third case: any value that is neither "" (unset) nor
    "ticker_first" is treated as "legacy" (the safe fallback) and
    logged as a WARNING exactly once per distinct unrecognized value
    for the life of this process - not re-logged on every call, since
    this is read once per batch submission and re-logging on every one
    of a night's several submit calls would spam the Railway log for a
    single typo that only needs reporting once.

    Re-read fresh from the environment on every call (same as every
    other switch here) - EXCEPT at the two points that must not drift
    mid-batch: submit_nightly_batch() reads it once per submission and
    stores the result per-pack in custom_id_map; poll_and_ingest_
    batch() reads it back from that stored value at ingest time rather
    than calling this function again, so a batch already in flight
    always ingests under the mode it was actually submitted with, even
    if Andrew flips the switch before that batch is polled. Claude Code
    never sets this env var - the Director does, on Railway."""
    raw = (os.environ.get("TOP200_SCHEMA_MODE") or "").strip()
    if raw in ("", "ticker_first"):
        return raw or "legacy"
    if raw not in _SCHEMA_MODE_WARNED_VALUES:
        _SCHEMA_MODE_WARNED_VALUES.add(raw)
        log(f"WARNING: TOP200_SCHEMA_MODE={raw!r} not recognized (expected unset or "
            f"\"ticker_first\") - treating as \"legacy\" for this and all further calls "
            f"with this value.")
    return "legacy"


def schema_mode_breakdown(model=MODEL_TOP100):
    """Admin Dashboard, display only (COMMIT 4 of instruction_top200_
    unrated_and_blank_replies_combined.md, 5 Oct 2026): {schema_mode:
    {"count", "not_rated_share", "mean_composite"}, ...} over every
    CURRENTLY STORED score row under (model, RUBRIC_VERSION) - a row
    saved before this commit shipped has schema_mode None, grouped
    here under "legacy" (same convention as top100_store.schema_mode_
    for_batch()). "mean_composite" reuses composite_score() (the same
    0-100 Research Score the public page shows) averaged over the
    group's RATED rows only (None for a group with zero rated rows);
    "not_rated_share" is a 0.0-1.0 fraction of the WHOLE group. Pure
    read, no network, no write - purely informational grouping, never
    read by scoring/sorting/selection."""
    latest = top100_store.latest_scores_for_model(model, RUBRIC_VERSION)
    groups = {}
    for row in latest.values():
        mode = row.get("schema_mode") or "legacy"
        groups.setdefault(mode, []).append(row)
    out = {}
    for mode, rows in groups.items():
        composites = [c for c in (composite_score(r) for r in rows) if c is not None]
        not_rated_count = sum(1 for r in rows if r.get("not_rated"))
        out[mode] = {
            "count": len(rows),
            "not_rated_share": (not_rated_count / len(rows)) if rows else 0.0,
            "mean_composite": (sum(composites) / len(composites)) if composites else None,
        }
    return out


# -----------------------------------------------------------------
# COMMIT 5 of instruction_top200_unrated_and_blank_replies_combined.md
# (5 Oct 2026, Director-directed, PART C - "rating on what is known")
# - owner-only, read-only dry run. From stored data only: no network
# call, no new scoring, no write to any score row, no change to
# anything the public sees. Confirmed as buildable per STEP C0.2
# (stored NOT RATED rows DO keep the real dimension scores/
# justifications the model gave for whichever of the ten it actually
# scored - see composite_score()'s own docstring/_parse_one_company()
# for where this is proven).
# -----------------------------------------------------------------

def _k_scored(score_row):
    """Number of dimensions (0-10) with a real (non-null) score on a
    stored row - "10 minus the zeros" in the task's own words."""
    dims = score_row.get("dims") or {}
    return sum(1 for key in DIMENSION_KEYS if (dims.get(key) or {}).get("score") is not None)


def _unscored_dimension_keys(score_row):
    """The dimension keys with no real score on a stored row - for
    Table 3's "which dimensions are unscored" column."""
    dims = score_row.get("dims") or {}
    return [key for key in DIMENSION_KEYS if (dims.get(key) or {}).get("score") is None]


def _composite_score_gap_as_middle(dims, gap_score=3):
    """Method 2 ("gap counted as the middle score", COMMIT 5's own
    task wording): each dimension with no real score is counted as 3
    (the middle of the 1-5 scale) instead of being left out and the
    remaining weight rescaled (Method 1 - see _composite_score_from_
    dims()). Always returns a 0-100 number (every dimension counts
    toward the full DIMENSION_WEIGHT_TOTAL regardless of how many were
    actually scored) - never None, unlike Method 1."""
    total = 0.0
    for key in DIMENSION_KEYS:
        score = (dims.get(key) or {}).get("score")
        if score is None:
            score = gap_score
        weight = DIMENSION_WEIGHT[key]
        total += weight * (score - 1) / 4.0
    return round(total * (100.0 / DIMENSION_WEIGHT_TOTAL), 2)


def _partial_rating_company_name_map(model=MODEL_TOP100):
    """ticker -> company_name from the CURRENT pool + ASX extension
    only (the one place this engine module already has that string) -
    a ticker scored in the past that has since left the pool entirely
    simply has no name available here; callers fall back to the
    ticker itself in that case. Read-only, no network call."""
    rows = top100_store.current_pool() + top100_store.current_asx_extension()
    return {r["ticker"]: r.get("company_name") for r in rows if r.get("company_name")}


def _partial_rating_top20_tab_membership(model=MODEL_TOP100):
    """{"mixed": [score_row, ...], "au": [...], "us": [...]} - today's
    ACTUAL membership of the three Top 20-shaped tabs (Full 100/200 is
    deliberately excluded - the task's own "Top 20 tabs" wording),
    reproduced via the SAME private render functions the real page
    itself calls (top100_render._enriched_pool()/_enriched_asx_
    extension()/_sort_and_gate_rated()) rather than re-deriving the
    ranking/gating logic a second time - this codebase's own
    precedent for reusing a private-by-convention function from
    outside its module (see CLAUDE.md's own note on api_v1._resolve_
    universe(), and COMMIT 3's backfill_preview()/app.py's own preview
    panel doing the same). Ordered by SORT_RESEARCH (the page's own
    default/first sort option) - sort mode changes ORDER, not which
    rows are RATED, so this is a stable choice of "today's" view for
    a display-only table. Deferred import (function-local, not at
    module level) avoids the circular import: top100_render.py
    already imports this module at ITS own top level."""
    import top100_render
    enriched = top100_render._enriched_pool()
    extension = top100_render._enriched_asx_extension()
    mixed = top100_render._sort_and_gate_rated(enriched, top100_render.SORT_RESEARCH)[:20]
    us = top100_render._sort_and_gate_rated(
        [r for r in enriched if r["currency"] == "USD"], top100_render.SORT_RESEARCH)[:20]
    pool_au = [r for r in enriched if r["currency"] == "AUD"]
    au = top100_render._sort_and_gate_rated(pool_au + extension, top100_render.SORT_RESEARCH)
    return {
        "mixed": [r["score_row"] for r in mixed if r.get("score_row")],
        "us": [r["score_row"] for r in us if r.get("score_row")],
        "au": [r["score_row"] for r in au if r.get("score_row")],
    }


def partial_rating_dry_run(model=MODEL_TOP100):
    """The owner-only "Rating on what is known" dry run - Admin
    Dashboard, read-only, from stored data only. No network call, no
    new scoring, no write to any score row (nothing in this function
    calls any top100_store.save_* function), no change to selection,
    the public page, or the prompt. Every company considered is one
    with a stored row under (model, RUBRIC_VERSION) - top100_store.
    latest_scores_for_model()'s own return value, the exact same read
    _unscored_tickers()/_enriched_pool() already use elsewhere in this
    module, so this dry run can never disagree with them about what
    is currently stored.

    Returns a dict with five tables (named exactly as in the task) plus
    a "summary" for the one log line poll_and_ingest_batch() prints
    after every ingest:

    "table1_by_k": {market: {k: count}} for k in 0..7 - UNRATED_MODEL
    companies only (company_status() == "unrated_model"; UNRATED_
    FAILED is a different end-state, never counted here), by how many
    of their ten dimensions carry a real score.

    "table2_lower_bar": {min_k: {market: {"would_be_rated", "stays_
    unrated"}}} for min_k in (7, 6, 5) - of today's UNRATED_MODEL
    companies, how many would cross a lower k-threshold.

    "table3_landing": one row per UNRATED_MODEL company with k >= 6
    (the task's own "at a minimum of 6" threshold for this table) -
    ticker, company, market, k, unscored_dimensions (keys), method1_
    score/method1_rank, method2_score/method2_rank (rank = place among
    TODAY'S rated companies' own scores under that method, 1 = best),
    lands_top50_method1/lands_top50_method2 (bool), and empty_fields -
    always ["inversion_scenario", "inversion_severity", "current_
    headwind"] for every row here, since _parse_one_company() forces
    exactly those three to None, unconditionally, for every NOT RATED
    row regardless of k (see that function's own docstring) - market_
    structure/one_foot_hurdle/munger_quality/big_wave are NOT forced
    and may well be filled (STEP C0.4), so they are never listed here.

    "table4_existing_gaps": one row per RATED company with exactly 1 or
    2 null dimensions today - ticker, company, market, gaps (1 or 2),
    today_rank (under Method 1 - i.e. its real, already-stored
    composite_score()), method2_rank, and the change (today_rank minus
    method2_rank; positive means Method 2 would move it UP the
    ranking). Andrew needs this because switching everyone to Method 2
    would also move companies that are already rated today, not only
    the newly-rated ones in Table 3.

    "table5_top20_tabs": {"mixed"/"au"/"us": {"members", "below_8"}} -
    of each Top 20-shaped tab's own CURRENT, real membership (see
    _partial_rating_top20_tab_membership()), how many have fewer than
    8 scored dimensions. The Full 100/200 tab is deliberately excluded
    - the task's own "Top 20 tabs" wording."""
    latest = top100_store.latest_scores_for_model(model, RUBRIC_VERSION)
    failures = top100_store.score_failures_for_model(model, RUBRIC_VERSION)
    name_map = _partial_rating_company_name_map(model)

    # Fix (Director, 6 Oct 2026, instruction_portfolio_scoring_and_
    # currency_table.md, PART D STEP D1): this used to iterate over
    # EVERY row latest_scores_for_model() has ever stored, with no join
    # to today's pool - silently including tickers that have since left
    # the Top 200 (and its Australia extension). The owner's own report:
    # the coverage panel (app.py's _render_top200_coverage_panel(),
    # which joins top100_engine.coverage_for_rows() against exactly
    # top100_store.current_pool() + current_asx_extension()) showed 24
    # UNRATED_MODEL (Australia 9, USA 15); this dry run showed 27
    # (10/17) - the 3 extra were aged-out tickers. _pool_tickers below
    # is the SAME join coverage_for_rows() already does, reused here
    # rather than re-derived, so the two panels can never disagree about
    # POPULATION again (they can still legitimately disagree about
    # TIMING if the pool changes between one render and the next, since
    # each is read fresh - see the "Coverage panel unrated: N. This
    # panel: N." line this step adds at the top of the panel itself).
    _pool_tickers = ({row["ticker"] for row in top100_store.current_pool()}
                      | {row["ticker"] for row in top100_store.current_asx_extension()})

    unrated_model_rows = [
        row for row in latest.values()
        if row["ticker"] in _pool_tickers
        and company_status(row, failures.get(row["ticker"])) == "unrated_model"
    ]
    rated_rows = [
        row for row in latest.values()
        if row["ticker"] in _pool_tickers and not row.get("not_rated")
    ]

    # Table 1 - how thin are the unrated.
    table1 = {}
    for row in unrated_model_rows:
        market = peer_context.market_for(row["ticker"])
        k = _k_scored(row)
        table1.setdefault(market, {}).setdefault(k, 0)
        table1[market][k] += 1

    # Table 2 - what a lower bar would do.
    table2 = {}
    for min_k in (7, 6, 5):
        by_market = {}
        for row in unrated_model_rows:
            market = peer_context.market_for(row["ticker"])
            bucket = by_market.setdefault(market, {"would_be_rated": 0, "stays_unrated": 0})
            if _k_scored(row) >= min_k:
                bucket["would_be_rated"] += 1
            else:
                bucket["stays_unrated"] += 1
        table2[min_k] = by_market

    # Baseline for "place among today's rated companies": today's
    # RATED companies' own scores under each method - Method 1 is
    # simply their real, already-stored composite_score(); Method 2 is
    # recomputed for every one of them too (a RATED company can itself
    # have 1-2 gaps, which Method 2 treats differently from Method 1 -
    # see Table 4).
    rated_method1 = [composite_score(row) for row in rated_rows]
    rated_method1 = [c for c in rated_method1 if c is not None]
    rated_method2 = [_composite_score_gap_as_middle(row["dims"]) for row in rated_rows]

    def _rank_among_rated(candidate_score, rated_scores):
        return 1 + sum(1 for s in rated_scores if s > candidate_score)

    # Table 3 - where they would rank (minimum of 6 scored dimensions).
    table3 = []
    for row in unrated_model_rows:
        k = _k_scored(row)
        if k < 6:
            continue
        ticker = row["ticker"]
        method1_score = _composite_score_from_dims(row["dims"])
        method2_score = _composite_score_gap_as_middle(row["dims"])
        method1_rank = _rank_among_rated(method1_score, rated_method1) if method1_score is not None else None
        method2_rank = _rank_among_rated(method2_score, rated_method2)
        table3.append({
            "ticker": ticker,
            "company": name_map.get(ticker, ticker),
            "market": peer_context.market_for(ticker),
            "k": k,
            "unscored_dimensions": _unscored_dimension_keys(row),
            "method1_score": method1_score, "method1_rank": method1_rank,
            "method2_score": method2_score, "method2_rank": method2_rank,
            "lands_top50_method1": method1_rank is not None and method1_rank <= 50,
            "lands_top50_method2": method2_rank <= 50,
            "empty_fields": ["inversion_scenario", "inversion_severity", "current_headwind"],
        })

    # Table 4 - effect on companies already rated (1 or 2 gaps today).
    table4 = []
    for row in rated_rows:
        k = _k_scored(row)
        gaps = 10 - k
        if gaps not in (1, 2):
            continue
        ticker = row["ticker"]
        today_score = composite_score(row)
        method2_score = _composite_score_gap_as_middle(row["dims"])
        today_rank = _rank_among_rated(today_score, rated_method1)
        method2_rank = _rank_among_rated(method2_score, rated_method2)
        table4.append({
            "ticker": ticker,
            "company": name_map.get(ticker, ticker),
            "market": peer_context.market_for(ticker),
            "gaps": gaps,
            "today_rank": today_rank, "method2_rank": method2_rank,
            "change": today_rank - method2_rank,
        })

    # Table 5 - Top 20 tabs.
    table5 = {}
    for tab_name, members in _partial_rating_top20_tab_membership(model).items():
        table5[tab_name] = {
            "members": len(members),
            "below_8": sum(1 for row in members if _k_scored(row) < 8),
        }

    summary = {
        "unrated_model": len(unrated_model_rows),
        "would_be_rated_min7": sum(b["would_be_rated"] for b in table2[7].values()),
        "would_be_rated_min6": sum(b["would_be_rated"] for b in table2[6].values()),
        "would_be_rated_min5": sum(b["would_be_rated"] for b in table2[5].values()),
        "landing_top50_min6_method1": sum(1 for r in table3 if r["lands_top50_method1"]),
        "landing_top50_min6_method2": sum(1 for r in table3 if r["lands_top50_method2"]),
    }
    return {
        "table1_by_k": table1, "table2_lower_bar": table2, "table3_landing": table3,
        "table4_existing_gaps": table4, "table5_top20_tabs": table5, "summary": summary,
    }


def _log_partial_rating_dry_run(log=print, model=MODEL_TOP100):
    """The task's own one log line, called after every ingest (COMMIT
    5's own requirement) - never raises (same "must never stop the
    site serving" discipline as every other post-ingest log call in
    poll_and_ingest_batch())."""
    try:
        result = partial_rating_dry_run(model=model)
    except Exception as e:
        log(f"[top100] partial-rating dry run failed, skipping: {e}")
        return
    s = result["summary"]
    log(f"[top100] partial-rating dry run: unrated_model {s['unrated_model']} | "
        f"would be rated at min 7: {s['would_be_rated_min7']} | "
        f"min 6: {s['would_be_rated_min6']} | min 5: {s['would_be_rated_min5']} | "
        f"landing in top 50 at min 6: method1 {s['landing_top50_min6_method1']}, "
        f"method2 {s['landing_top50_min6_method2']}")


def coverage_for_rows(rows, model=MODEL_TOP100):
    """The status + market of every row in `rows` (pool + ASX
    extension, or whatever selection the caller wants a coverage
    picture of) - {"per_ticker": {ticker: {"market", "status"}},
    "by_market": {market: {"rated", "unrated_model", "unrated_failed",
    "waiting"}}}. Pure/read-only - one bulk read of latest_scores_for_
    model()/score_failures_for_model(), no per-ticker query, no
    network call, same shape of read top100_render._enriched_pool()
    already does."""
    latest = top100_store.latest_scores_for_model(model, RUBRIC_VERSION)
    failures = top100_store.score_failures_for_model(model, RUBRIC_VERSION)
    per_ticker = {}
    by_market = {}
    for row in rows:
        ticker = row["ticker"]
        market = peer_context.market_for(ticker)
        status = company_status(latest.get(ticker), failures.get(ticker))
        per_ticker[ticker] = {"market": market, "status": status}
        bucket = by_market.setdefault(
            market, {"rated": 0, "unrated_model": 0, "unrated_failed": 0, "waiting": 0})
        bucket[status] += 1
    return {"per_ticker": per_ticker, "by_market": by_market}


def _log_coverage(rows, log=print, model=MODEL_TOP100):
    """The task's own two log lines, called after every selection and
    after every ingest. Never raises - coverage is a reporting side
    effect, not a gate on selection/scoring succeeding."""
    try:
        coverage = coverage_for_rows(rows, model=model)
        by_market = coverage["by_market"]
        total_rated = sum(b["rated"] for b in by_market.values())
        total_unrated_model = sum(b["unrated_model"] for b in by_market.values())
        total_unrated_failed = sum(b["unrated_failed"] for b in by_market.values())
        total_waiting = sum(b["waiting"] for b in by_market.values())
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        per_market_bits = " | ".join(
            f"{market} {b['rated']}/{b['unrated_model']}/{b['unrated_failed']}/{b['waiting']}"
            for market, b in sorted(by_market.items())
        )
        # TASK 80 (27 Nov 2026, item 4): ai_auth_ok names whether the
        # LAST Anthropic auth attempt (submit/reconcile) succeeded -
        # see ai_auth_state.py's own docstring. A False here on a night
        # that also shows waiting > 0 is the exact signature of the
        # 6-night "401 invalid x-api-key" incident this task closes.
        log(f"[top100] coverage {today}: selected {len(rows)} | rated {total_rated} | "
            f"unrated_model {total_unrated_model} | unrated_failed {total_unrated_failed} | "
            f"waiting {total_waiting} | ai_auth_ok={ai_auth_state.ai_auth_ok()} || {per_market_bits}")
        for market, b in sorted(by_market.items()):
            resolved = b["rated"] + b["unrated_model"] + b["unrated_failed"]
            if resolved < UNRATED_SHARE_WARNING_MIN_RESOLVED:
                continue
            unrated_share = 100.0 * (b["unrated_model"] + b["unrated_failed"]) / resolved
            if unrated_share > UNRATED_SHARE_WARNING_PCT:
                log(f"[top100] coverage WARNING: {market} unrated share "
                    f"{unrated_share:.1f}% ({b['unrated_model'] + b['unrated_failed']} "
                    f"of {resolved} resolved)")
        return coverage
    except Exception as e:
        log(f"[top100] coverage logging failed (non-fatal): {e}")
        return None


def zeros_breakdown_for_rows(rows, model=MODEL_TOP100):
    """The "Addition" from the same commit - how many of UNRATED_MODEL's
    own zero dimensions land on each of the ten DIMENSION_KEYS, per
    market; and, among RATED companies, how many carry exactly one or
    exactly two zero dimensions (one and two are counted separately -
    "one or two further gaps" is the owner's own point, and a RATED
    company can never have three or more, by the NOT RATED rule
    itself). {"by_market": {market: {"unrated_model_by_dimension":
    {dim_key: count}, "rated_with_1_zero": N, "rated_with_2_zeros":
    N}}}."""
    latest = top100_store.latest_scores_for_model(model, RUBRIC_VERSION)
    failures = top100_store.score_failures_for_model(model, RUBRIC_VERSION)
    by_market = {}
    for row in rows:
        ticker = row["ticker"]
        score_row = latest.get(ticker)
        status = company_status(score_row, failures.get(ticker))
        if status not in ("unrated_model", "rated"):
            continue
        market = peer_context.market_for(ticker)
        bucket = by_market.setdefault(market, {
            "unrated_model_by_dimension": {k: 0 for k in DIMENSION_KEYS},
            "rated_with_1_zero": 0, "rated_with_2_zeros": 0,
        })
        zero_keys = [k for k in DIMENSION_KEYS if (score_row["dims"].get(k) or {}).get("score") is None]
        if status == "unrated_model":
            for k in zero_keys:
                bucket["unrated_model_by_dimension"][k] += 1
        else:  # rated
            if len(zero_keys) == 1:
                bucket["rated_with_1_zero"] += 1
            elif len(zero_keys) == 2:
                bucket["rated_with_2_zeros"] += 1
    return {"by_market": by_market}


def _log_zeros_breakdown(rows, log=print, model=MODEL_TOP100):
    """The task's own zeros log line, called after each ingest only.
    Never raises - same non-fatal reporting status as _log_coverage()."""
    try:
        breakdown = zeros_breakdown_for_rows(rows, model=model)
        totals = {k: 0 for k in DIMENSION_KEYS}
        for b in breakdown["by_market"].values():
            for k, c in b["unrated_model_by_dimension"].items():
                totals[k] += c
        coverage = coverage_for_rows(rows, model=model)
        unrated_model_total = sum(
            b["unrated_model"] for b in coverage["by_market"].values())
        by_dim_bits = ", ".join(f"{k} {totals[k]}" for k in DIMENSION_KEYS)
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        log(f"[top100] zeros {today}: unrated_model {unrated_model_total} | "
            f"by dimension: {by_dim_bits}")
        return breakdown
    except Exception as e:
        log(f"[top100] zeros logging failed (non-fatal): {e}")
        return None


def _pending_batch_tickers():
    """Tickers currently packed into the one in-flight Batch API
    submission (top100_store.get_batch_state()), or an empty set if no
    batch is pending. custom_id_map is keyed by per-pack custom_id, each
    holding an "entrants" dict keyed by ticker (see submit_nightly_
    batch()'s own custom_id_map construction) - this flattens that
    structure for a single ticker membership check."""
    state = top100_store.get_batch_state()
    if not state:
        return set()
    tickers = set()
    for pack in (state.get("custom_id_map") or {}).values():
        tickers.update((pack.get("entrants") or {}).keys())
    return tickers


def waiting_detail_for_rows(rows, model=MODEL_TOP100):
    """COMMIT 1 of instruction_top200_unrated_and_blank_replies_combined.md
    - Admin-only detail for every WAITING ticker among `rows` (per
    company_status()'s own WAITING case: no score row, and either no
    failure on record or a failure that isn't yet exhausted per
    _failure_exhausted()). One dict per waiting ticker:
      {"ticker", "market", "reason", "attempts", "next_attempt_at"}
    `reason` is the first of, in this order:
      - "pending batch": the ticker is packed into the one currently
        in-flight Batch API submission (get_batch_state()).
      - "retrying": a failure row exists for this (ticker, model,
        RUBRIC_VERSION) and isn't exhausted yet - attempts/next_attempt_at
        come from that row's own attempts/failed_at + TOP100_FAILURE_
        RETRY_HOURS.
      - "deferred (newcomer)": _true_newcomer_gated() holds - a true
        newcomer that hasn't yet held its pool slot for NEWCOMER_
        PERSISTENCE_NIGHTS consecutive nightly selections.
      - "awaiting first score": none of the above - a genuinely new or
        rubric-bumped entrant that the next submission will pick up.
    attempts/next_attempt_at are 0/None unless the "retrying" reason
    applies. Read-only - no network call, no write."""
    latest = top100_store.latest_scores_for_model(model, RUBRIC_VERSION)
    failures = top100_store.score_failures_for_model(model, RUBRIC_VERSION)
    waiting_rows = [
        row for row in rows
        if company_status(latest.get(row["ticker"]), failures.get(row["ticker"])) == "waiting"
    ]
    pending_batch_tickers = _pending_batch_tickers()
    presence_map = top100_store.pool_presence_map([row["ticker"] for row in waiting_rows])
    out = []
    for row in waiting_rows:
        ticker = row["ticker"]
        market = peer_context.market_for(ticker)
        failure = failures.get(ticker)
        attempts = 0
        next_attempt_at = None
        if ticker in pending_batch_tickers:
            reason = "pending batch"
        elif failure is not None:
            reason = "retrying"
            attempts = failure.get("attempts") or 0
            failed_at = failure.get("failed_at")
            if failed_at:
                try:
                    failed_dt = datetime.fromisoformat(failed_at)
                    if failed_dt.tzinfo is None:
                        failed_dt = failed_dt.replace(tzinfo=timezone.utc)
                    next_attempt_at = (
                        failed_dt + timedelta(hours=TOP100_FAILURE_RETRY_HOURS)
                    ).isoformat()
                except Exception:
                    next_attempt_at = None
        elif _true_newcomer_gated(ticker, model, presence_map):
            reason = "deferred (newcomer)"
        else:
            reason = "awaiting first score"
        out.append({
            "ticker": ticker, "market": market, "reason": reason,
            "attempts": attempts, "next_attempt_at": next_attempt_at,
        })
    return out


def unrated_failed_detail_for_rows(rows, model=MODEL_TOP100):
    """COMMIT 1 of instruction_top200_unrated_and_blank_replies_combined.md
    - Admin-only detail for every UNRATED_FAILED ticker among `rows`:
    {"ticker", "market", "large_company"}, where large_company is True
    when the ticker is a member of any LARGE_COMPANY_UNIVERSES universe
    (per the task's own "large well-known company under 'Could not be
    rated' is flagged to Andrew in Admin" rule). Read-only."""
    latest = top100_store.latest_scores_for_model(model, RUBRIC_VERSION)
    failures = top100_store.score_failures_for_model(model, RUBRIC_VERSION)
    large_tickers = _large_company_tickers()
    out = []
    for row in rows:
        ticker = row["ticker"]
        status = company_status(latest.get(ticker), failures.get(ticker))
        if status != "unrated_failed":
            continue
        out.append({
            "ticker": ticker,
            "market": peer_context.market_for(ticker),
            "large_company": ticker in large_tickers,
        })
    return out


def refresh_all(log=print):
    """Owner-only "refresh all" button - re-selects the pool, then
    submits EVERY pooled company (not just entrants _unscored_tickers()
    would flag) via submit_nightly_batch(force=True).

    Results-driven Top 100 refresh (27 Sep 2026): each entrant now gets
    its own natural score key (RP<most_recent_quarter>/D<today>, see
    submit_nightly_batch()'s own force= docstring), computed there - this
    function no longer passes a `quarter` at all (submit_nightly_batch()
    dropped that parameter). An unchanged ticker naturally reproduces its
    existing key and upsert-overwrites it, which is the explicitly
    accepted behaviour for this EXPLICIT owner-initiated action (unlike
    the automatic nightly path, which never does this for a rule-(c)
    entrant). save_score()'s own per-ticker UPSERT already only ever
    touches a ticker that actually SUCCEEDED in the batch, so this loses
    no failure-safety. Returns the submitted batch id, or None.

    ASX extension (Top 20 Australia guaranteed-twenty, 25 Sep 2026):
    re-selecting also re-selects the extension (select_top100_pool()'s
    own job), so this explicitly folds top100_store.current_asx_
    extension() into the submitted pool too - "Refresh all" refreshes
    Australia's guaranteed twenty exactly as thoroughly as the global
    100, not just the tickers that happen to already be in the 100."""
    pool = select_top100_pool(log=log)
    extension = top100_store.current_asx_extension()
    return submit_nightly_batch(pool=pool + extension, model=MODEL_TOP100, log=log, force=True)


# -----------------------------------------------------------------
# Composite (Python-computed, never by the model).
# -----------------------------------------------------------------

def composite_score(score_row):
    """The 0-100 "Research Score" (the page's own public name for this
    number) for one company - None for a NOT RATED company (score_row
    is None, or score_row["not_rated"] is True).

    Top 100 Research Score rework (25 Sep 2026, owner-approved mock,
    "top100_research_ranking_mock_2.html"): PURE Claude analytical
    judgment now - no margin-of-safety component. Previously this
    function also blended WEIGHT_RETURN% (17) of MOS, normalised
    across the pool, into the total; that's removed. MOS already
    selects which 100 companies are even in the pool (via the Value
    Score), so pricing it into the Research Score a second time
    double-counted valuation and let day-to-day price wobble distort
    what was meant to be a pure analytical ranking. MOS stays
    displayed on every row as information, and is now its own sort
    option (top100_render.py's four-way sort bar, "Best value today")
    rather than a scoring input. WEIGHT_RETURN itself is untouched
    (still asserted to sum with DIMENSIONS to 100 above) - it's simply
    no longer read by this function.

    composite = sum over each NON-NULL AI dimension of
                weight_i * (score_i - 1) / 4
              RESCALED (x 100 / available_weight) so the total sits on
              a 0-100 scale while every dimension's weight keeps its
              exact relative proportion - a fully-scored company (all
              ten dimensions non-null, available_weight ==
              DIMENSION_WEIGHT_TOTAL == 83) is exactly the task's own
              "multiply the analytical total by 100/83" instruction; a
              company with 1-2 null dimensions (not yet NOT RATED,
              which requires >= NOT_RATED_MIN_NULLS null) keeps the
              same "rescale to fill the full weight" treatment this
              formula always gave a partially-scored company, now
              carried through to the 100-point scale instead of
              stopping at 83.

    (score - 1) / 4 maps the 1-5 scale onto 0..1 linearly (1 -> 0.0,
    5 -> 1.0) - a true fraction-of-the-dimension's-own-weight, not the
    score/5 a first glance might suggest (which would map a 1 to 20%
    of the weight rather than 0%, silently rewarding the worst
    possible reading on a dimension).

    COMMIT 5 of instruction_top200_unrated_and_blank_replies_combined.md
    (5 Oct 2026, Director-directed, STEP C0.1): the actual rescale
    arithmetic now lives in _composite_score_from_dims() below - this
    function is unchanged for every existing caller (same not_rated
    short-circuit, same return value), it just delegates the number-
    crunching so the owner-only dry run can apply the IDENTICAL
    formula ("Method 1, today's method extended") to a stored NOT
    RATED row's own dims, which this function itself always refuses."""
    if score_row is None or score_row.get("not_rated"):
        return None
    return _composite_score_from_dims(score_row["dims"])


def _composite_score_from_dims(dims):
    """The leave-out-and-rescale arithmetic composite_score() itself
    applies, extracted so COMMIT 5's dry run ("Method 1 - today's
    method extended") can run the exact same formula on a stored NOT
    RATED row's own dims - something composite_score() itself always
    refuses (see its own not_rated short-circuit). None when zero
    dimensions are scored (nothing to rescale)."""
    available_weight = 0.0
    ai_component = 0.0
    for key in DIMENSION_KEYS:
        dim = dims.get(key) or {}
        score = dim.get("score")
        if score is None:
            continue
        weight = DIMENSION_WEIGHT[key]
        available_weight += weight
        ai_component += weight * (score - 1) / 4.0
    if available_weight <= 0:
        return None
    return round(ai_component * (100.0 / available_weight), 2)
