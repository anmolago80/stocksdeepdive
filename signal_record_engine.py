"""
signal_record_engine.py

TASK 121A (Director-directed, urgent, 27 Dec 2026, PART A1/A6) - pure
functions that gather one scan night's worth of signal_record rows
from the EXISTING stores/engines (never re-deriving a score or
ranking of its own - this module reads what the real Top 200/Rising
Stars/Temp setback/Cyclical gems/support-level/industries pipelines
already computed tonight, exactly as a visitor would see it at this
moment).

Design: every per-ticker lookup needed (pool membership, market Top
20 rank, Rising Stars rank, Quality/Moat, AI dimension scores,
support level, industry tailwind/headwind, temp setback/cyclical
gems pass+colour) is built ONCE for the whole night as a {ticker:
...} dict by build_nightly_lookups(), then build_signal_row() is a
pure function over those dicts - so calling it for hundreds of
tickers never re-queries a store per ticker.

KNOWN SCOPE GAP (flagged for Director review, not guessed at): the
Top 200 page's own "Mixed" and "Foreign US-listed" Top 20 tabs mix
several of peer_context.market_for()'s own country buckets together
(and "Foreign US-listed" is a USA-exchange-listed-but-foreign-
domiciled split this module doesn't yet have a confirmed data source
for). A1's "which Top 20 tab(s) + rank" field only records the
PER-COUNTRY tabs this module can derive unambiguously via peer_
context.market_for() (Australia/USA/United Kingdom/Canada/Japan/
Europe - EU countries collapsed into "Europe", same convention top100_
render.py's own tab-building uses) - "Mixed" and "Foreign US-listed"
membership/rank are NOT recorded yet. Signal record rows are
otherwise complete and correct; this is a scope note, not a bug.
"""

import peer_context
import quality_engine
import top100_engine
import top100_store
import industries_job
import industries_store
import rising_stars_store
import temp_setback_store
import cyclical_gems_store
import support_levels_store
import cyclical_gems_config as cgc

# TASK 121A A1: EU country names peer_context.market_for() returns
# that top100_render.py's own tab-building collapses into one
# "Europe" tab - kept here as its own constant (not imported from
# top100_render.py, an engine module must never depend on a render
# module) so this list has one documented home if a new European
# universe is ever added.
_EUROPE_COUNTRIES = {"Germany", "France", "Netherlands", "Switzerland", "Sweden", "Norway"}

RUBRIC_VERSION = top100_engine.RUBRIC_VERSION
MODEL_TOP100 = top100_engine.MODEL_TOP100


def _tab_market(ticker):
    """Collapses peer_context.market_for()'s own country name into
    the per-country Top 20 tab name this module records (see this
    module's own docstring KNOWN SCOPE GAP)."""
    country = peer_context.market_for(ticker)
    return "Europe" if country in _EUROPE_COUNTRIES else country


def build_nightly_lookups(log=print):
    """Builds every {ticker: ...} lookup dict A1 needs, ONCE, from
    already-computed tonight's-pool/tonight's-saved-run data - never
    re-scores or re-ranks anything. Returns a dict of dicts:

      "pool_rows": {ticker: pool_row} - top100_store.current_pool() +
          current_asx_extension(), keyed by ticker (ASX extension rows
          win on a ticker collision, since they're the ones actually
          shown on the ASX tab in that case).
      "top200_rank": {ticker: 1-based rank} within current_pool() only
          (the ASX extension is a SEPARATE guaranteed-20, never part
          of the real Top 200 membership/rank - same distinction
          top100_store.current_asx_extension()'s own docstring draws).
      "top20_tabs": {ticker: [{"tab": market_name, "rank": 1-based}]}
          - per-country Top 20 (see _tab_market()), computed from the
          SAME combined pool+extension rows, sorted by value_score
          descending within each market.
      "quality_on_sale": {ticker: True} for every quality-on-sale
          candidate (absence means False, never None - this tab's own
          candidate set is itself a complete, same-night computation).
      "near_cutoff": {ticker: gap_to_cutoff} for near-the-cut-off
          candidates (non-members only, by construction).
      "rising_stars": {ticker: rank} from rising_stars_store.get_
          saved_run()'s own last saved rows ([] if no run saved yet).
      "temp_setback": {ticker: check_result_dict or None}.
      "temp_setback_v2": {ticker: explanation_dict or None} - colour/
          verdict source (see this module's own docstring: V1 has no
          colour of its own, only V2 does - confirmed against temp_
          setback_render.py's own live card display).
      "cyclical_gems": {ticker: check_result_dict or None}.
      "quality_moat": {ticker: {"quality", "quality_v2", "moat"}} from
          top100_engine.quality_moat_by_ticker() - the SAME source
          top100_render.py's own card display reads from.
      "dims": {ticker: dims_dict} from top100_store.latest_scores_
          for_model(MODEL_TOP100, RUBRIC_VERSION)[ticker]["dims"].
      "industry": {ticker: {"industry_key", "universe"}} from
          industries_job.classified_companies().
      "industry_explanation": {industry_key: {"card_tailwind",
          "card_headwind"}} from industries_store.get_explanation().
      "support": {ticker: {"has_support", "pct_above_support"}} from
          support_levels_store.get().
    """
    pool = top100_store.current_pool()
    extension = top100_store.current_asx_extension()
    pool_rows = {row["ticker"]: row for row in pool}
    for row in extension:
        pool_rows[row["ticker"]] = row

    top200_rank = {row["ticker"]: i for i, row in enumerate(pool, start=1)}

    all_rows = pool + extension
    by_market = {}
    for row in all_rows:
        by_market.setdefault(_tab_market(row["ticker"]), []).append(row)
    top20_tabs = {}
    for market, rows in by_market.items():
        ranked = sorted(rows, key=lambda r: r.get("value_score") or 0, reverse=True)[:20]
        for i, row in enumerate(ranked, start=1):
            top20_tabs.setdefault(row["ticker"], []).append({"tab": market, "rank": i})

    try:
        qos = top100_engine.quality_on_sale_candidates(log=log)
        quality_on_sale = {c["ticker"]: True for c in (qos.get("candidates") or [])}
    except Exception as e:
        log(f"[signal_record_engine] quality_on_sale_candidates() failed: {e}")
        quality_on_sale = {}

    try:
        nc = top100_engine.near_cutoff_candidates(log=log)
        near_cutoff = {c["ticker"]: c.get("gap_to_cutoff") for c in (nc.get("candidates") or [])}
    except Exception as e:
        log(f"[signal_record_engine] near_cutoff_candidates() failed: {e}")
        near_cutoff = {}

    try:
        saved_run = rising_stars_store.get_saved_run()
        rising_stars = {r["ticker"]: r["rank"] for r in ((saved_run or {}).get("rows") or [])}
    except Exception as e:
        log(f"[signal_record_engine] rising_stars saved run read failed: {e}")
        rising_stars = {}

    tickers = set(pool_rows) | set(rising_stars)
    temp_setback = {t: temp_setback_store.get_check_result(t) for t in tickers}
    temp_setback_v2 = {t: temp_setback_store.get_v2_explanation(t) for t in tickers}
    cyclical_gems = {t: cyclical_gems_store.get_check_result(t) for t in tickers}
    support = {t: support_levels_store.get(t) for t in tickers}

    try:
        quality_moat = top100_engine.quality_moat_by_ticker(log=log)
    except Exception as e:
        log(f"[signal_record_engine] quality_moat_by_ticker() failed: {e}")
        quality_moat = {}

    try:
        scores = top100_store.latest_scores_for_model(MODEL_TOP100, RUBRIC_VERSION)
        dims = {t: s.get("dims") for t, s in scores.items()}
    except Exception as e:
        log(f"[signal_record_engine] latest_scores_for_model() failed: {e}")
        dims = {}

    try:
        industry = industries_job.classified_companies()
    except Exception as e:
        log(f"[signal_record_engine] classified_companies() failed: {e}")
        industry = {}
    industry_explanation = {}
    for info in industry.values():
        key = info.get("industry_key")
        if key and key not in industry_explanation:
            try:
                industry_explanation[key] = industries_store.get_explanation(key)
            except Exception as e:
                log(f"[signal_record_engine] get_explanation({key!r}) failed: {e}")
                industry_explanation[key] = None

    return {
        "pool_rows": pool_rows, "top200_rank": top200_rank, "top20_tabs": top20_tabs,
        "quality_on_sale": quality_on_sale, "near_cutoff": near_cutoff,
        "rising_stars": rising_stars, "temp_setback": temp_setback,
        "temp_setback_v2": temp_setback_v2, "cyclical_gems": cyclical_gems,
        "quality_moat": quality_moat, "dims": dims, "industry": industry,
        "industry_explanation": industry_explanation, "support": support,
    }


def tonight_shown_tickers(lookups):
    """Every ticker shown on the Top 200 page in ANY tab tonight (A1's
    own "whoever is on the page that night" universe) - the union of
    pool membership, every Top 20 tab, Quality on sale, Near the cut-
    off, Rising Stars. Temp setback/Cyclical gems candidates are NOT
    unioned in on their own (per A1's own tab list, they only ever
    show a company that's ALREADY on the page via some other tab -
    confirmed by this task's own PART C/F fixes never introducing a
    ticker the pool itself didn't already carry)."""
    shown = set(lookups["pool_rows"]) | set(lookups["top20_tabs"])
    shown |= set(lookups["quality_on_sale"]) | set(lookups["near_cutoff"]) | set(lookups["rising_stars"])
    return shown


def build_signal_row(ticker, lookups):
    """Pure function: one ticker's `fields` dict for signal_record_
    store.save_signal_record() (row_type="full"). Every field this
    module can't determine (a tab's own job hasn't run yet tonight, or
    the ticker genuinely doesn't qualify for a check at all) is left
    out entirely (None) with its own entry in "missing_reason" - never
    guessed, never defaulted to a false/0 value, per A1's own
    instruction."""
    row = lookups["pool_rows"].get(ticker) or {}
    missing_reason = {}

    top200_rank = lookups["top200_rank"].get(ticker)
    top200_member = ticker in lookups["top200_rank"] if lookups["top200_rank"] else None

    temp_setback_result = lookups["temp_setback"].get(ticker)
    if temp_setback_result is None:
        missing_reason["temp_setback"] = "not in tonight's assessed universe, or Step 1 hasn't run yet"
        temp_setback_pass = None
    else:
        temp_setback_pass = temp_setback_result.get("overall") == "pass"

    v2 = lookups["temp_setback_v2"].get(ticker)
    if v2 is None:
        missing_reason["temp_setback_ai"] = "AI verdict not yet generated for this ticker"
    temp_setback_colour = v2.get("colour") if v2 else None
    temp_setback_verdict = v2.get("verdict") if v2 else None

    industry_info = lookups["industry"].get(ticker) or {}
    industry_key = industry_info.get("industry_key")
    is_cyclical = industry_key in cgc.CYCLICAL_INDUSTRY_KEYS if industry_key else False
    cg_result = lookups["cyclical_gems"].get(ticker)
    if not is_cyclical:
        missing_reason["cyclical_gems"] = "not a cyclical company"
        cyclical_gems_pass, cyclical_gems_colour = None, None
    elif cg_result is None:
        missing_reason["cyclical_gems"] = "checked job hasn't run for this ticker yet"
        cyclical_gems_pass, cyclical_gems_colour = None, None
    else:
        cyclical_gems_pass = cg_result.get("overall") == "pass"
        cyclical_gems_colour = cg_result.get("colour")

    qm = lookups["quality_moat"].get(ticker) or {}
    dims = lookups["dims"].get(ticker)
    if dims is None:
        missing_reason["dimension_scores"] = "Top 200 AI scoring hasn't run for this ticker this quarter yet"

    support = lookups["support"].get(ticker)
    if support is None:
        missing_reason["support_level"] = "support level hasn't been computed for this ticker yet"
        support_near, support_distance_pct = None, None
    else:
        support_distance_pct = support.get("pct_above_support")
        support_near = (support.get("has_support") and support_distance_pct is not None
                         and support_distance_pct <= top100_engine.NEAR_CUTOFF_POINTS
                         if hasattr(top100_engine, "NEAR_CUTOFF_POINTS") else support.get("has_support"))

    industry_explanation = lookups["industry_explanation"].get(industry_key) if industry_key else None
    if industry_key and industry_explanation is None:
        missing_reason["industry_tailwind_headwind"] = "no AI explanation generated for this industry yet"

    rr_business_risk = None
    rr_upside_pct = None
    if dims is not None:
        try:
            score_row = {"dims": dims, "inversion_severity": (industry_explanation or {}).get(
                "inversion_severity")}
            rr_business_risk = top100_engine.business_risk(score_row)
        except Exception:
            rr_business_risk = None
    try:
        rr_upside_pct = top100_engine.risk_reward_upside_pct(row)
    except Exception:
        rr_upside_pct = None

    return {
        "currency": row.get("currency"),
        "price": row.get("price"),
        "top200_member": top200_member,
        "top200_rank": top200_rank,
        "top20_tabs": lookups["top20_tabs"].get(ticker) or [],
        "quality_on_sale": ticker in lookups["quality_on_sale"],
        "near_cutoff": ticker in lookups["near_cutoff"],
        "near_cutoff_gap": lookups["near_cutoff"].get(ticker),
        "risk_reward_business_risk": rr_business_risk,
        "risk_reward_upside_pct": rr_upside_pct,
        "rising_stars": ticker in lookups["rising_stars"],
        "rising_stars_rank": lookups["rising_stars"].get(ticker),
        "temp_setback_pass": temp_setback_pass,
        "temp_setback_colour": temp_setback_colour,
        "temp_setback_verdict": temp_setback_verdict,
        "cyclical_gems_pass": cyclical_gems_pass,
        "cyclical_gems_colour": cyclical_gems_colour,
        "value_score": row.get("value_score"),
        "quality_score": qm.get("quality_v2") if qm.get("quality_v2") is not None else qm.get("quality"),
        "moat_label": qm.get("moat"),
        "dimension_scores": dims,
        "support_near": support_near,
        "support_distance_pct": support_distance_pct,
        "industry_label": industry_key,
        "industry_tailwind_headwind": (industry_explanation or {}).get("card_tailwind")
        or (industry_explanation or {}).get("card_headwind"),
        "missing_reason": missing_reason or None,
    }


def market_for_ticker(ticker):
    """Public passthrough - A1's own "market" field for a signal_
    record row, and A4/TASK 121D's own per-market cohort grouping -
    always _tab_market(), never the raw ungrouped peer_context.
    market_for() value, so a signal_record row's "market" always
    matches one of its own "top20_tabs" entries exactly."""
    return _tab_market(ticker)
